"""增量備份到雲端硬碟同步資料夾（2026-11-16，交接說明 §2）。

python backup.py run    掃描 TS_DATA（略過 _restore、_backup），把「新增或變更」的檔案打包成 .tar.xz，
                        逐檔解壓比對 SHA-256（確認可還原），複製到
                        <雲端硬碟>/02_每日增量備份/<YYYYMMDD_HHMM>_pc/，再核對複本 SHA-256，最後才更新帳本。
python backup.py seed   把目前 TS_DATA 內的檔案記為「已備份」（只用在剛從雲端硬碟還原、內容與備份相同時）。
python backup.py status 本機檔數、帳本涵蓋數、未備份數。
python backup.py confirm <批次> <bytes>   雲端工作階段用雲端硬碟 API 確認該批次檔案已上傳且大小相符後，記為「遠端已確認」。
帳本：<TS_DATA>/_backup/ledger.json（路徑 → [大小, mtime_ns, sha256, 備份批次]）。
批次紀錄：<TS_DATA>/_backup/batches.jsonl（批次、封存 SHA-256、大小、狀態：copied_to_sync_folder → remote_confirmed）。
不刪除任何檔案；本機封存永久保留在 _backup/archives/（遠端確認前它是唯一確定存在的副本，2026-11-16 Codex 審查 B10）。
批次名含秒與隨機碼，已存在就停止，絕不覆寫已發布的備份（B09）。雲端硬碟不分卷（由電腦版自動上傳）。
"""
import datetime, hashlib, json, os, shutil, sys, tarfile
BASE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, BASE)
import paths

DRIVE = os.environ.get("TS_DRIVE", r"G:\我的雲端硬碟\Taiwan Signal 研究資料庫")
DEST = os.path.join(DRIVE, "02_每日增量備份")
BK = os.path.join(paths.DATA, "_backup")
LEDGER = os.path.join(BK, "ledger.json")
SKIP = {"_restore", "_backup"}
TPE = datetime.timezone(datetime.timedelta(hours=8))


def sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def walk():
    for root, dirs, files in os.walk(paths.DATA):
        if os.path.relpath(root, paths.DATA) == ".":
            # .tmp.driveupload：Google 雲端硬碟電腦版的上傳暫存（資料夾被雲端硬碟同步時才會出現），不是研究資料
            dirs[:] = [d for d in dirs if d not in SKIP and not d.startswith(".tmp.drive")]
        for n in files:
            if n.endswith(".part"):
                continue
            p = os.path.join(root, n)
            yield os.path.relpath(p, paths.DATA).replace("\\", "/"), p


def load():
    return json.load(open(LEDGER, encoding="utf-8")) if os.path.exists(LEDGER) else {}


def save(led):
    os.makedirs(BK, exist_ok=True)
    tmp = LEDGER + ".part"
    json.dump(led, open(tmp, "w", encoding="utf-8"), ensure_ascii=False)
    os.replace(tmp, LEDGER)


def changed(led):
    out = []
    for rel, p in walk():
        st = os.stat(p)
        e = led.get(rel)
        if e and e[0] == st.st_size and e[1] == st.st_mtime_ns:
            continue
        s = sha(p)
        if e and e[2] == s:
            e[1] = st.st_mtime_ns
            continue
        out.append((rel, p, st.st_size, st.st_mtime_ns, s))
    return out


def seed(exclude=()):
    """把「與已驗證還原樹（_restore/tree，來自 SHA-256 相符的雲端封存）逐位元組相同」的檔案記為已備份。
    還原樹中找不到或內容不同的檔案一律不記（之後由 run 真的備份）。exclude：不記的相對路徑前綴。"""
    tree = os.path.join(paths.DATA, "_restore", "tree")
    if not os.path.isdir(tree):
        raise SystemExit("找不到已驗證的還原樹 _restore/tree；不能未經比對就宣告已備份（Codex 審查 B10）。")
    led = load(); n = skipped = 0
    for rel, p, size, mt, s in changed(led):
        if any(rel.startswith(x.rstrip("/") + "/") for x in exclude):
            continue
        src = os.path.join(tree, rel)
        if not os.path.exists(src) or sha(src) != s:
            skipped += 1; continue
        led[rel] = [size, mt, s, "restored_from_drive"]; n += 1
    save(led); print(f"已記為已備份：{n} 檔（與還原樹相同）；未記 {skipped} 檔（需真的備份）；帳本共 {len(led)} 檔")


BATCHES = os.path.join(BK, "batches.jsonl")


def batch_log(rec):
    rec["utc"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
    with open(BATCHES, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def confirm(tag, nbytes):
    recs = [json.loads(l) for l in open(BATCHES, encoding="utf-8")] if os.path.exists(BATCHES) else []
    mine = [r for r in recs if r.get("tag") == tag]
    if not mine:
        raise SystemExit(f"沒有批次 {tag}")
    if int(nbytes) != mine[0]["bytes"]:
        raise SystemExit(f"遠端大小 {nbytes} ≠ 本機 {mine[0]['bytes']}，不確認")
    batch_log({"tag": tag, "state": "remote_confirmed", "bytes": int(nbytes), "sha256": mine[0]["sha256"]})
    print(f"{tag} 已記為遠端已確認")


def lock():
    """同時只跑一個備份（多條抓取線各自呼叫時排隊）。"""
    import time
    os.makedirs(BK, exist_ok=True)
    p = os.path.join(BK, "lock")
    for _ in range(720):
        try:
            fd = os.open(p, os.O_CREAT | os.O_EXCL | os.O_WRONLY); os.write(fd, str(os.getpid()).encode()); os.close(fd)
            return p
        except FileExistsError:
            if time.time() - os.path.getmtime(p) > 6 * 3600:   # 超過 6 小時視為殘留
                os.remove(p); continue
            time.sleep(10)
    raise SystemExit("等不到備份鎖")


def run():
    lk = lock()
    try:
        _run()
    finally:
        os.remove(lk)


def _run():
    led = load()
    todo = changed(led)
    if not todo:
        print("沒有新增或變更的檔案，不需備份。"); return
    tag = datetime.datetime.now(TPE).strftime("%Y%m%d_%H%M%S") + "_" + os.urandom(2).hex() + "_pc"
    arcdir = os.path.join(BK, "archives"); os.makedirs(arcdir, exist_ok=True)
    local = os.path.join(arcdir, f"incr_{tag}.tar.xz")
    if os.path.exists(local):
        raise SystemExit(f"批次 {tag} 已存在，停止（不覆寫）")
    # 抓取進行中 manifest.jsonl 會持續追加：每檔只讀一次，用「實際打包的位元組」計算 SHA-256 與大小，
    # 封存內容與帳本永遠一致；打包後檔案又變動的，下次備份會因 SHA-256 不同再收一次。
    import io
    packed = []
    with tarfile.open(local, "w:xz", preset=6) as t:
        for rel, p, size, mt, _ in todo:
            b = open(p, "rb").read()
            ti = tarfile.TarInfo(rel); ti.size = len(b); ti.mtime = mt / 1e9
            t.addfile(ti, io.BytesIO(b))
            same = len(b) == size and os.stat(p).st_mtime_ns == mt
            packed.append((rel, p, len(b), mt if same else 0, hashlib.sha256(b).hexdigest()))
    todo = packed
    # 確認可還原：逐檔解壓比對 SHA-256
    want = {rel: s for rel, _, _, _, s in todo}
    seen = 0
    with tarfile.open(local, "r:xz") as t:
        for m in t:
            if not m.isfile():
                continue
            h = hashlib.sha256()
            f = t.extractfile(m)
            for b in iter(lambda: f.read(1 << 20), b""):
                h.update(b)
            if want.get(m.name) != h.hexdigest():
                raise SystemExit(f"備份驗證失敗：{m.name} 解壓後 SHA-256 不符，未上傳、帳本未更新。")
            seen += 1
    if seen != len(todo):
        raise SystemExit(f"備份驗證失敗：封存內 {seen} 檔，應為 {len(todo)} 檔。")
    arc_sha = sha(local); size = os.path.getsize(local)
    dst_dir = os.path.join(DEST, tag); os.makedirs(dst_dir, exist_ok=False)   # 已存在就丟例外，不覆寫
    dst = os.path.join(dst_dir, os.path.basename(local))
    shutil.copyfile(local, dst)
    if sha(dst) != arc_sha:
        raise SystemExit("複製到雲端硬碟同步資料夾後 SHA-256 不符，帳本未更新。")
    mts = [x[3] for x in todo if x[3]] or [os.stat(todo[0][1]).st_mtime_ns]
    first = datetime.datetime.fromtimestamp(min(mts) / 1e9, TPE)
    last = datetime.datetime.fromtimestamp(max(mts) / 1e9, TPE)
    with open(os.path.join(dst_dir, f"README_incr_{tag}.txt"), "w", encoding="utf-8") as f:
        f.write(f"增量備份 {tag}（台北時間，使用者電腦）\n"
                f"內容：TS_DATA 內新增或變更的檔案 {len(todo)} 個（修改時間 {first:%Y-%m-%d %H:%M} ～ {last:%Y-%m-%d %H:%M}），路徑相對於 TS_DATA。\n"
                f"大小 {size:,} bytes，sha256 {arc_sha}\n"
                f"已逐檔解壓比對 SHA-256（{seen} 檔全部一致）。\n"
                f"還原：tar -xJf incr_{tag}.tar.xz -C <TS_DATA>；各批依時間順序解開（後面覆蓋前面）。\n")
    for rel, p, sz, mt, s in todo:
        led[rel] = [sz, mt, s, tag]
    save(led)
    batch_log({"tag": tag, "state": "copied_to_sync_folder", "files": len(todo), "bytes": size, "sha256": arc_sha,
               "local": local, "sync_copy": dst})
    print(f"備份完成：{tag}，{len(todo)} 檔，{size:,} bytes，sha256 {arc_sha}，已驗證可還原；本機封存保留於 {local}；"
          f"狀態＝已放入同步資料夾（遠端尚待確認）；帳本共 {len(led)} 檔")


def status():
    led = load(); n = 0; pend = 0
    for rel, p in walk():
        n += 1
        e = led.get(rel); st = os.stat(p)
        if not e or e[0] != st.st_size or e[1] != st.st_mtime_ns:
            pend += 1
    st = {}
    if os.path.exists(BATCHES):
        for l in open(BATCHES, encoding="utf-8"):
            r = json.loads(l); st[r["tag"]] = r["state"]
    unconf = sorted(t for t, v in st.items() if v != "remote_confirmed")
    print(f"本機檔數 {n}；帳本涵蓋 {len(led)}；疑似未備份 {pend}；批次 {len(st)}，遠端未確認 {len(unconf)}：{unconf[-10:]}")


if __name__ == "__main__":
    if sys.argv[1] == "seed":
        seed(sys.argv[2:])
    elif sys.argv[1] == "confirm":
        confirm(sys.argv[2], sys.argv[3])
    else:
        {"run": run, "status": status}[sys.argv[1]]()
