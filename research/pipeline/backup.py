"""增量備份到雲端硬碟同步資料夾（2026-11-16 建立；2026-11-17 依 Codex 第 2 輪 R08／I03／I04 重寫）。

python backup.py run                 把 TS_DATA 內新增或變更的檔案打包成 .tar.xz（串流、每檔只讀一次、以實際打包的位元組算 SHA-256），
                                     逐檔解壓比對，放進 <雲端硬碟>/02_每日增量備份/<批次>/，並附 files.jsonl（逐檔清單）與 batch.json
                                     （批次、父批次、封存雜湊、逐檔清單雜湊），核對複本後才更新帳本。
python backup.py seed                把「與目前還原憑證（restore_from_drive.py run 產生）逐檔雜湊相同」的檔案記為已備份；沒有憑證就停止。
python backup.py confirm <批次> <遠端檔案ID> <遠端大小> <核對者>
                                     登記遠端證據（雲端工作階段用雲端硬碟 API 查到的檔案 ID 與大小）；狀態名 remote_size_confirmed
                                     （只核對了大小，名稱照實寫，不宣稱已驗雜湊）。
python backup.py status              本機檔數、帳本涵蓋、未備份數、遠端未確認的批次。
規則：本機封存永久保留在 _backup/archives/（遠端確認前它是唯一確定存在的副本）；批次名含秒＋隨機碼、已存在就停止、絕不覆寫；
      鎖記錄擁有者與程序編號，只有在擁有者程序已不存在時才視為殘留；空間不足（剩餘 < 封存估計 ×2 ＋ 5GB）就停止。"""
import datetime, hashlib, json, os, shutil, sys, tarfile
BASE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, BASE)
import paths

DRIVE = os.environ.get("TS_DRIVE", r"G:\我的雲端硬碟\Taiwan Signal 研究資料庫")
DEST = os.path.join(DRIVE, "02_每日增量備份")
BK = os.path.join(paths.DATA, "_backup")
LEDGER = os.path.join(BK, "ledger.json")
BATCHES = os.path.join(BK, "batches.jsonl")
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


def batches():
    return [json.loads(l) for l in open(BATCHES, encoding="utf-8")] if os.path.exists(BATCHES) else []


def batch_log(rec):
    os.makedirs(BK, exist_ok=True)
    rec["utc"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
    with open(BATCHES, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def seed():
    out = os.path.join(paths.DATA, "_restore")
    cur = os.path.join(out, "CURRENT_TREE.txt")
    if not os.path.exists(cur):
        raise SystemExit("沒有還原憑證（_restore/CURRENT_TREE.txt）；不能未經比對就宣告已備份。")
    rid = open(cur).read().strip()
    cert = json.load(open(os.path.join(out, f"tree_{rid}", "RESTORE_CERT.json"), encoding="utf-8"))
    led = load(); n = skipped = 0
    for rel, p, size, mt, s in changed(led):
        e = cert["files"].get(rel)
        if not e or e[1] != s:
            skipped += 1; continue
        led[rel] = [size, mt, s, f"restore:{rid}"]; n += 1
    save(led); print(f"已記為已備份：{n} 檔（與還原憑證 {rid} 相同）；未記 {skipped} 檔（需真的備份）；帳本共 {len(led)} 檔")


def confirm(tag, remote_id, nbytes, who):
    mine = [r for r in batches() if r.get("tag") == tag and r.get("state") == "copied_to_sync_folder"]
    if not mine:
        raise SystemExit(f"沒有批次 {tag}")
    if int(nbytes) != mine[-1]["bytes"]:
        raise SystemExit(f"遠端大小 {nbytes} ≠ 本機 {mine[-1]['bytes']}，不確認")
    batch_log({"tag": tag, "state": "remote_size_confirmed", "remote_file_id": remote_id, "bytes": int(nbytes),
               "sha256": mine[-1]["sha256"], "checked_by": who})
    print(f"{tag} 已登記遠端大小確認（檔案 ID {remote_id}）")


def pid_alive(pid):
    if os.name == "nt":
        import ctypes
        k = ctypes.windll.kernel32
        h = k.OpenProcess(0x1000, False, pid)            # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = ctypes.c_ulong()
        k.GetExitCodeProcess(h, ctypes.byref(code)); k.CloseHandle(h)
        return code.value == 259                          # STILL_ACTIVE
    try:
        os.kill(pid, 0); return True
    except OSError:
        return False


def lock():
    import time
    os.makedirs(BK, exist_ok=True)
    p = os.path.join(BK, "lock"); token = f"{os.getpid()}:{os.urandom(4).hex()}"
    for _ in range(2160):                                 # 最多等 6 小時
        try:
            fd = os.open(p, os.O_CREAT | os.O_EXCL | os.O_WRONLY); os.write(fd, token.encode()); os.close(fd)
            return p, token
        except FileExistsError:
            try:
                owner = int(open(p).read().split(":")[0])
            except Exception:
                owner = None
            if owner is not None and not pid_alive(owner):
                os.replace(p, p + f".stale_{owner}")      # 擁有者程序已不存在才視為殘留（保留證據）
                continue
            time.sleep(10)
    raise SystemExit("等不到備份鎖（另一個備份仍在執行）")


def run():
    p, token = lock()
    try:
        _run()
    finally:
        if os.path.exists(p) and open(p).read() == token:   # 只刪自己的鎖
            os.remove(p)


class HashReader:
    def __init__(self, f):
        self.f, self.h, self.n = f, hashlib.sha256(), 0

    def read(self, k=-1):
        b = self.f.read(k); self.h.update(b); self.n += len(b); return b


def _run():
    led = load()
    todo = changed(led)
    if not todo:
        print("沒有新增或變更的檔案，不需備份。"); return
    est = sum(x[2] for x in todo)
    free = shutil.disk_usage(paths.DATA).free
    if free < est * 2 + 5 * 2 ** 30:
        raise SystemExit(f"磁碟空間不足：剩 {free / 2**30:.1f} GB，本批原始大小 {est / 2**30:.1f} GB；未備份。")
    prev = [r for r in batches() if r.get("state") == "copied_to_sync_folder"]
    parent = prev[-1]["tag"] if prev else None
    tag = datetime.datetime.now(TPE).strftime("%Y%m%d_%H%M%S") + "_" + os.urandom(2).hex() + "_pc"
    arcdir = os.path.join(BK, "archives"); os.makedirs(arcdir, exist_ok=True)
    local = os.path.join(arcdir, f"incr_{tag}.tar.xz")
    if os.path.exists(local):
        raise SystemExit(f"批次 {tag} 已存在，停止（不覆寫）")
    packed = []
    with tarfile.open(local + ".part", "w:xz", preset=6) as t:
        for rel, p, size, mt, _ in todo:
            with open(p, "rb") as f:
                n = os.fstat(f.fileno()).st_size              # 以開檔當下大小為準；之後追加的內容下次再收
                ti = tarfile.TarInfo(rel); ti.size = n; ti.mtime = mt / 1e9
                hr = HashReader(f); t.addfile(ti, hr)
            same = n == size and os.stat(p).st_mtime_ns == mt
            packed.append((rel, n, mt if same else 0, hr.h.hexdigest()))
    os.replace(local + ".part", local)
    want = {rel: s for rel, _, _, s in packed}; seen = 0
    with tarfile.open(local, "r:xz") as t:
        for m in t:
            if not m.isfile():
                continue
            h = hashlib.sha256(); f = t.extractfile(m)
            for b in iter(lambda: f.read(1 << 20), b""):
                h.update(b)
            if want.get(m.name) != h.hexdigest():
                raise SystemExit(f"備份驗證失敗：{m.name} 解壓後 SHA-256 不符，未上傳、帳本未更新。")
            seen += 1
    if seen != len(packed):
        raise SystemExit(f"備份驗證失敗：封存內 {seen} 檔，應為 {len(packed)} 檔。")
    arc_sha = sha(local); size = os.path.getsize(local)
    files_jsonl = "".join(json.dumps({"path": rel, "bytes": n, "sha256": s}, ensure_ascii=False) + "\n" for rel, n, _, s in packed).encode("utf-8")
    meta = {"tag": tag, "parent": parent, "archive": os.path.basename(local), "archive_sha256": arc_sha, "bytes": size,
            "file_count": len(packed), "files_jsonl_sha256": hashlib.sha256(files_jsonl).hexdigest(),
            "restore": "依 parent 鏈的時間順序在 restore_from_drive.py run 中套用（後者覆蓋前者），路徑相對於 TS_DATA"}
    dst_dir = os.path.join(DEST, tag); os.makedirs(dst_dir, exist_ok=False)
    dst = os.path.join(dst_dir, os.path.basename(local))
    shutil.copyfile(local, dst)
    open(os.path.join(dst_dir, "files.jsonl"), "wb").write(files_jsonl)
    json.dump(meta, open(os.path.join(dst_dir, "batch.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    with open(os.path.join(dst_dir, f"README_incr_{tag}.txt"), "w", encoding="utf-8") as f:
        f.write(f"增量備份 {tag}（使用者電腦）。父批次：{parent}。檔案 {len(packed)} 個，{size:,} bytes。\n"
                f"封存 sha256 {arc_sha}\n已逐檔解壓比對（{seen} 檔一致）。逐檔清單見 files.jsonl，機器可讀資訊見 batch.json。\n")
    if sha(dst) != arc_sha or sha(os.path.join(dst_dir, "files.jsonl")) != meta["files_jsonl_sha256"]:
        raise SystemExit("複製到雲端硬碟同步資料夾後 SHA-256 不符，帳本未更新。")
    for rel, n, mt, s in packed:
        led[rel] = [n, mt, s, tag]
    save(led)
    batch_log({"tag": tag, "state": "copied_to_sync_folder", "parent": parent, "files": len(packed), "bytes": size,
               "sha256": arc_sha, "local": local, "sync_copy": dst})
    print(f"備份完成：{tag}（父 {parent}），{len(packed)} 檔，{size:,} bytes，sha256 {arc_sha}；本機封存保留；遠端尚待確認；帳本共 {len(led)} 檔")


def status():
    led = load(); n = pend = 0
    for rel, p in walk():
        n += 1
        e = led.get(rel); st = os.stat(p)
        if not e or e[0] != st.st_size or e[1] != st.st_mtime_ns:
            pend += 1
    st = {}
    for r in batches():
        st[r["tag"]] = r["state"]
    unconf = sorted(t for t, v in st.items() if v != "remote_size_confirmed")
    print(f"本機檔數 {n}；帳本涵蓋 {len(led)}；疑似未備份 {pend}；批次 {len(st)}，遠端未確認 {len(unconf)}：{unconf}")


if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "confirm":
        confirm(*sys.argv[2:6])
    else:
        {"run": run, "seed": seed, "status": status}[cmd]()
