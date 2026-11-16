"""增量備份到雲端硬碟同步資料夾（2026-11-16，交接說明 §2）。

python backup.py run    掃描 TS_DATA（略過 _restore、_backup），把「新增或變更」的檔案打包成 .tar.xz，
                        逐檔解壓比對 SHA-256（確認可還原），複製到
                        <雲端硬碟>/02_每日增量備份/<YYYYMMDD_HHMM>_pc/，再核對複本 SHA-256，最後才更新帳本。
python backup.py seed   把目前 TS_DATA 內的檔案記為「已備份」（只用在剛從雲端硬碟還原、內容與備份相同時）。
python backup.py status 本機檔數、帳本涵蓋數、未備份數。
帳本：<TS_DATA>/_backup/ledger.json（路徑 → [大小, mtime_ns, sha256, 備份批次]）。
不刪除任何檔案；雲端硬碟不分卷（由電腦版自動上傳）。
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
    """exclude：不記為已備份的相對路徑前綴（例：twse_pc/pit_raw 是電腦原檔，雲端只有 CSV 版，需真的備份）。"""
    led = load(); n = 0
    for rel, p, size, mt, s in changed(led):
        if any(rel.startswith(x.rstrip("/") + "/") for x in exclude):
            continue
        led[rel] = [size, mt, s, "restored_from_drive"]; n += 1
    save(led); print(f"已記為已備份：{n} 檔；帳本共 {len(led)} 檔")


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
    tag = datetime.datetime.now(TPE).strftime("%Y%m%d_%H%M") + "_pc"
    os.makedirs(BK, exist_ok=True)
    local = os.path.join(BK, f"incr_{tag}.tar.xz")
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
    dst_dir = os.path.join(DEST, tag); os.makedirs(dst_dir, exist_ok=True)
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
    os.remove(local)
    print(f"備份完成：{tag}，{len(todo)} 檔，{size:,} bytes，sha256 {arc_sha}，已驗證可還原；帳本共 {len(led)} 檔")


def status():
    led = load(); n = 0; pend = 0
    for rel, p in walk():
        n += 1
        e = led.get(rel); st = os.stat(p)
        if not e or e[0] != st.st_size or e[1] != st.st_mtime_ns:
            pend += 1
    print(f"本機檔數 {n}；帳本涵蓋 {len(led)}；疑似未備份 {pend}")


if __name__ == "__main__":
    if sys.argv[1] == "seed":
        seed(sys.argv[2:])
    else:
        {"run": run, "status": status}[sys.argv[1]]()
