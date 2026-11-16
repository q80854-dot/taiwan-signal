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
import paths, locks, pathsafe

DRIVE = os.environ.get("TS_DRIVE", r"G:\我的雲端硬碟\Taiwan Signal 研究資料庫")
DEST = os.path.join(DRIVE, "02_每日增量備份")
BK = os.path.join(paths.DATA, "_backup")
LEDGER = os.path.join(BK, "ledger.json")
BATCHES = os.path.join(BK, "batches.jsonl")
SKIP = {"_restore", "_backup", "qc"}   # qc/ 是可重算的檢查報告，不備份（還原、演練同一規則；Codex 第 5 輪 #2）
TPE = datetime.timezone(datetime.timedelta(hours=8))


def sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def walk(only=None):
    """only：只走這些頂層資料夾（延後的資料夾在讀取前就排除，Codex 第 4 輪 #6）；頂層散檔一律納入。"""
    for root, dirs, files in os.walk(paths.DATA):
        if os.path.relpath(root, paths.DATA) == ".":
            dirs[:] = [d for d in dirs if d not in SKIP and not d.startswith(".tmp.drive") and (only is None or d in only)]
        for n in files:
            if n.endswith(".part") or n == ".lock" or n.startswith(".lock."):   # 鎖檔（含 .lock.recover、.lock.stale_*）不是資料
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


def changed(led, only=None):
    out = []
    for rel, p in walk(only):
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
    """讀批次紀錄。最後一列不完整（寫到一半中斷）：先把整個檔另存證據（.corrupt_<時間>），再改寫成去掉該列的版本，之後才可追加；
    中間列損壞則停止（需人工處理）。（Codex 第 5 輪 #3）"""
    if not os.path.exists(BATCHES):
        return []
    raw = open(BATCHES, encoding="utf-8").read()
    lines = raw.split("\n")
    out, bad_tail = [], False
    for i, l in enumerate(lines):
        if not l.strip():
            continue
        try:
            out.append(json.loads(l))
        except json.JSONDecodeError:
            if all(not x.strip() for x in lines[i + 1:]):
                bad_tail = True; continue
            raise SystemExit(f"batches.jsonl 第 {i + 1} 列損壞，需人工處理")
    if bad_tail:
        ev = BATCHES + ".corrupt_" + datetime.datetime.now().strftime("%Y%m%d%H%M%S")
        shutil.copyfile(BATCHES, ev)
        tmp = BATCHES + ".part"
        open(tmp, "w", encoding="utf-8").write("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in out)); os.replace(tmp, BATCHES)
        print(f"警告：batches.jsonl 最後一列不完整，已另存證據 {os.path.basename(ev)} 並修復", flush=True)
    return out


def batch_log(rec):
    batches()                                              # 先修復可能的破損尾列，再追加
    os.makedirs(BK, exist_ok=True)
    rec["utc"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
    with open(BATCHES, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


CHAIN_STATES = ("copied_to_sync_folder", "base_from_restore", "continue_from_head")
import re as _re
NEW_PC = _re.compile(r"^\d{8}_\d{6}_[0-9a-f]{4}_pc$")


def drive_batches():
    """雲端硬碟同步資料夾中「已完成」（有 batch.json）的新版批次：tag → batch.json 內容。"""
    out = {}
    for d in sorted(os.listdir(DEST)) if os.path.isdir(DEST) else []:
        bj = os.path.join(DEST, d, "batch.json")
        if NEW_PC.match(d) and os.path.exists(bj):
            out[d] = json.load(open(bj, encoding="utf-8"))
    return out


def write_head(tag, arc_sha):
    head = os.path.join(DEST, "PC_HEAD.json")
    json.dump({"head": tag, "archive_sha256": arc_sha, "updated_utc": datetime.datetime.now(datetime.timezone.utc).isoformat()},
              open(head + ".part", "w", encoding="utf-8"), ensure_ascii=False); os.replace(head + ".part", head)


APPLIED = "__applied__"     # ledger 內的中繼欄位：ledger 已套用到哪一個鏈節點（Codex 第 6 輪 #1）


def files_of(led):
    return {k: v for k, v in led.items() if not k.startswith("__")}


def verify_batch(t, m):
    """恢復前完整驗證一個已完成批次：名稱＝tag、封存與清單雜湊、封存成員與清單雙向一致且逐檔雜湊相符、路徑安全、移除清單無衝突。"""
    folder = os.path.join(DEST, t)
    if m.get("tag") != t:
        raise SystemExit(f"批次資料夾 {t} 的 batch.json tag 為 {m.get('tag')}")
    arc = os.path.join(folder, m["archive"])
    if os.path.basename(m["archive"]) != m["archive"] or os.path.getsize(arc) != m.get("bytes"):
        raise SystemExit(f"批次 {t} 的封存名稱不安全或大小 ≠ batch.json 記錄")
    if sha(arc) != m["archive_sha256"] or sha(os.path.join(folder, "files.jsonl")) != m["files_jsonl_sha256"]:
        raise SystemExit(f"批次 {t} 的封存或清單雜湊不符")
    try:
        listed = {}
        for l in open(os.path.join(folder, "files.jsonl"), encoding="utf-8"):
            e = json.loads(l); pth = pathsafe.check(e["path"])
            if pth in listed:
                raise SystemExit(f"批次 {t} 的清單路徑重複：{pth}")
            listed[pth] = e
        got = {}
        with tarfile.open(arc, "r:xz") as tf:
            for mm in tf:
                nm = pathsafe.check(mm.name)
                if not mm.isfile() or nm in got:
                    raise SystemExit(f"批次 {t} 的封存有非一般檔案或重複路徑：{mm.name}")
                h = hashlib.sha256(); f = tf.extractfile(mm); n = 0
                for blk in iter(lambda: f.read(1 << 20), b""):
                    h.update(blk); n += len(blk)
                got[nm] = (h.hexdigest(), n)
        dl = [pathsafe.check(x) for x in (m.get("deleted") or [])]
    except pathsafe.Unsafe as ex:
        raise SystemExit(f"批次 {t}：{ex}")
    if set(got) != set(listed) or any(got[k] != (listed[k]["sha256"], listed[k]["bytes"]) for k in got):
        raise SystemExit(f"批次 {t} 的封存與清單不一致（路徑、雜湊或大小）")
    if len(set(dl)) != len(dl) or set(dl) & set(listed) or m.get("file_count") != len(listed):
        raise SystemExit(f"批次 {t} 的移除清單或計數有誤")
    return listed, dl


def check_drive_chain(drv):
    """雲端硬碟上全部已完成批次必須是一條鏈：恰一個根（parent 為 restore:），父批次都存在、不分叉、無循環、全部可由根走到。"""
    if not drv:
        return []
    roots = [t for t, m in drv.items() if str(m.get("parent")).startswith("restore:")]
    kids = {}
    for t, m in drv.items():
        if not str(m.get("parent")).startswith("restore:") and m.get("parent") not in drv:
            raise SystemExit(f"批次 {t} 的父批次 {m.get('parent')} 不存在（斷鏈）")
        kids.setdefault(m.get("parent"), []).append(t)
    if len(roots) != 1 or any(len(v) > 1 for v in kids.values()):
        raise SystemExit(f"雲端硬碟上的批次不是單一鏈（根 {roots}、分叉 { {k: v for k, v in kids.items() if len(v) > 1} }），需人工處理")
    order, cur = [], roots[0]
    while cur:
        if cur in order:
            raise SystemExit("批次鏈有循環")
        order.append(cur); cur = (kids.get(cur) or [None])[0]
    if len(order) != len(drv):
        raise SystemExit(f"有批次不在鏈上：{sorted(set(drv) - set(order))}")
    return order


def reconcile():
    """提交中斷恢復（Codex 第 4～6 輪）：
    1) 驗證雲端硬碟上全部已完成批次構成單一鏈；
    2) 重播：ledger 記的「已套用節點」之後、本機 log 已記錄的批次，依序把清單與移除套回 ledger（log 已寫、ledger 未寫的中斷）；
    3) 補記：沿著鏈把本機 log 最後節點之後的已完成批次補進 log 與 ledger（batch.json 已寫、log 未寫的中斷）；
    4) PC_HEAD 校正為鏈末端。每一步前都完整驗證批次內容。"""
    hist = batches()
    chain = [r for r in hist if r.get("state") in CHAIN_STATES]
    if not chain:
        return
    drv = drive_batches()
    order = check_drive_chain(drv)
    led = load(); tags = [r["tag"] for r in chain]
    applied = led.get(APPLIED)
    ahead = None                                              # ledger 比 log 新（例：log 檔被回復）：該節點之前的補記不再重套 ledger
    if applied is None:
        start = 0
    elif applied in tags:
        start = tags.index(applied) + 1
    elif applied in drv and tags[-1] in ([drv[order[0]].get("parent")] + order) and \
            order.index(applied) > (order.index(tags[-1]) if tags[-1] in order else -1):
        start, ahead = len(chain), applied
    else:
        raise SystemExit(f"ledger 記錄已套用到 {applied}，但本機 log 與雲端鏈都無法對上；需人工處理")
    for r in chain[start:]:
        if r["state"] == "copied_to_sync_folder":
            listed, dl = verify_batch(r["tag"], drv[r["tag"]])
            for pth, e in listed.items():
                led[pth] = [e["bytes"], 0, e["sha256"], r["tag"]]
            for pth in dl:
                led.pop(pth, None)
            print(f"已重播 ledger：{r['tag']}", flush=True)
        led[APPLIED] = r["tag"]
    save(led)
    cur = tags[-1]
    if cur in drv:
        idx = order.index(cur)
    elif not order or str(drv[order[0]].get("parent")) == cur:
        idx = -1                                              # 本機最後節點是基底，鏈從它開始
    else:
        raise SystemExit(f"本機 log 最後節點 {cur} 不在雲端硬碟的批次鏈上；需人工處理")
    for t in order[idx + 1:]:
        m = drv[t]
        if m.get("parent") != cur:
            raise SystemExit(f"批次 {t} 的父批次 {m.get('parent')} ≠ {cur}")
        listed, dl = verify_batch(t, m)
        batch_log({"tag": t, "state": "copied_to_sync_folder", "parent": m["parent"], "files": m["file_count"],
                   "bytes": m["bytes"], "sha256": m["archive_sha256"], "recovered": True})
        if ahead is None:
            for pth, e in listed.items():
                led[pth] = [e["bytes"], 0, e["sha256"], t]
            for pth in dl:
                led.pop(pth, None)
            led[APPLIED] = t; save(led)
        elif t == ahead:
            ahead = None                                      # 之後的節點恢復正常重套
        print(f"已補記中斷的批次 {t}", flush=True)
        cur = t
    hp = os.path.join(DEST, "PC_HEAD.json")
    if order and (not os.path.exists(hp) or json.load(open(hp, encoding="utf-8")).get("head") != order[-1]):
        write_head(order[-1], drv[order[-1]]["archive_sha256"]); print(f"PC_HEAD 已校正為 {order[-1]}", flush=True)


def seed():
    with locks.held(BK_LOCK, wait_seconds=600):
        _seed()


def _seed():
    """先判斷這份還原憑證能否接續目前的備份鏈，**可以才**修改 ledger 與鏈狀態；被拒絕時 ledger 完全不動（Codex 第 7 輪 #2）。"""
    out = os.path.join(paths.DATA, "_restore")
    cur = os.path.join(out, "CURRENT_TREE.txt")
    if not os.path.exists(cur):
        raise SystemExit("沒有還原憑證（_restore/CURRENT_TREE.txt）；不能未經比對就宣告已備份。")
    rid = open(cur).read().strip()
    cert = json.load(open(os.path.join(out, f"tree_{rid}", "RESTORE_CERT.json"), encoding="utf-8"))
    # 1) 判斷資格（不寫任何東西）
    import re as _re2
    newpc = [c["set"].rsplit("/", 1)[1] for c in cert["chain"] if _re2.search(r"/\d{8}_\d{6}_[0-9a-f]{4}_pc$", c["set"])]
    last = next((r for r in reversed(batches()) if r.get("state") in CHAIN_STATES), None)
    target = ("continue_from_head", newpc[-1]) if newpc else ("base_from_restore", f"restore:{rid}")
    if last is None:
        action = "new"
    elif last["tag"] == target[1]:
        action = "same"
    elif last["tag"] in newpc:
        action = "advance"
    else:
        raise SystemExit(f"本機備份鏈已到 {last['tag']}，比這份還原憑證（{rid}）新；不改基底、ledger 未變動。請用最新的還原結果再 seed。")
    # 2) 提交
    led = load(); n = skipped = 0
    for rel, p, size, mt, s in changed(led):
        e = cert["files"].get(rel)
        if not e or e[1] != s:
            skipped += 1; continue
        led[rel] = [size, mt, s, f"restore:{rid}"]; n += 1
    if action in ("new", "advance"):
        rec = {"tag": target[1], "state": target[0], "restore_id": rid}
        if target[0] == "base_from_restore":
            rec["chain_sha256"] = cert["chain_sha256"]
        batch_log(rec)
        led[APPLIED] = target[1]
    save(led)
    print(f"已記為已備份：{n} 檔（與還原憑證 {rid} 相同）；未記 {skipped} 檔（需真的備份）；鏈：{action}；帳本共 {len(files_of(led))} 檔")


def confirm(tag, remote_id, nbytes, who):
    with locks.held(BK_LOCK, wait_seconds=600):
        _confirm(tag, remote_id, nbytes, who)


def _confirm(tag, remote_id, nbytes, who):
    mine = [r for r in batches() if r.get("tag") == tag and r.get("state") == "copied_to_sync_folder"]
    if not mine:
        raise SystemExit(f"沒有批次 {tag}")
    if int(nbytes) != mine[-1]["bytes"]:
        raise SystemExit(f"遠端大小 {nbytes} ≠ 本機 {mine[-1]['bytes']}，不確認")
    batch_log({"tag": tag, "state": "remote_size_confirmed", "remote_file_id": remote_id, "bytes": int(nbytes),
               "sha256": mine[-1]["sha256"], "checked_by": who})
    print(f"{tag} 已登記遠端大小確認（檔案 ID {remote_id}）")


BK_LOCK = os.path.join(BK, "lock")


def run():
    with locks.held(BK_LOCK, wait_seconds=6 * 3600):
        _run()


class HashReader:
    def __init__(self, f):
        self.f, self.h, self.n = f, hashlib.sha256(), 0

    def read(self, k=-1):
        b = self.f.read(k); self.h.update(b); self.n += len(b); return b


def top_dirs():
    return sorted(d for d in os.listdir(paths.DATA) if os.path.isdir(os.path.join(paths.DATA, d)) and d not in SKIP and not d.startswith("."))


def _run():
    led = load()
    # 一致切點（Codex 第 3 輪 #5）：逐一拿頂層資料夾的寫入鎖；拿不到（有程式正在寫）就整個資料夾延到下次，記在 deferred
    held, deferred = {}, []
    for d in top_dirs():
        p = locks.dir_lock(os.path.join(paths.DATA, d))
        tok = locks.try_acquire(p)
        if tok:
            held[d] = (p, tok)
        else:
            deferred.append(d)
    try:
        reconcile()
        led = load()
        _pack(led, set(held), deferred)
    finally:
        for p, tok in held.values():
            locks.release(p, tok)


def _pack(led, ok_dirs, deferred):
    def mine(rel):
        return rel.split("/")[0] in ok_dirs or "/" not in rel
    todo = changed(led, only=ok_dirs)
    present = {rel for rel, _ in walk(only=ok_dirs)}
    deleted = sorted(rel for rel in files_of(led) if mine(rel) and rel not in present)   # 隔離搬走或刪除的檔：還原時要從暫存區移除（Codex 第 3 輪 #2）
    if not todo and not deleted:
        print("沒有新增、變更或移除的檔案，不需備份。", "延後：" + "、".join(deferred) if deferred else ""); return
    est = sum(x[2] for x in todo)
    free = shutil.disk_usage(paths.DATA).free
    if free < est * 2 + 5 * 2 ** 30:
        raise SystemExit(f"磁碟空間不足：剩 {free / 2**30:.1f} GB，本批原始大小 {est / 2**30:.1f} GB；未備份。")
    if os.path.isdir(DRIVE) and shutil.disk_usage(DRIVE).free < est + 2 * 2 ** 30:
        raise SystemExit("雲端硬碟同步資料夾所在磁碟空間不足；未備份。")
    hist = batches()
    chain = [r for r in hist if r.get("state") in CHAIN_STATES]
    if not chain:
        raise SystemExit("沒有基底：請先完成還原並執行 backup.py seed（第一批必須綁定還原憑證）。")
    parent = chain[-1]["tag"]
    base = {"restore_id": chain[-1]["restore_id"], "chain_sha256": chain[-1]["chain_sha256"]} if chain[-1]["state"] == "base_from_restore" else None
    tag = datetime.datetime.now(TPE).strftime("%Y%m%d_%H%M%S") + "_" + os.urandom(2).hex() + "_pc"
    arcdir = os.path.join(BK, "archives"); os.makedirs(arcdir, exist_ok=True)
    local = os.path.join(arcdir, f"incr_{tag}.tar.xz")
    if os.path.exists(local):
        raise SystemExit(f"批次 {tag} 已存在，停止（不覆寫）")
    packed = []
    with tarfile.open(local + ".part", "w:xz", preset=6) as t:
        for rel, p, size, mt, _ in todo:
            with open(p, "rb") as f:
                n = os.fstat(f.fileno()).st_size
                ti = tarfile.TarInfo(rel); ti.size = n; ti.mtime = mt / 1e9
                hr = HashReader(f); t.addfile(ti, hr)
            same = n == size and os.stat(p).st_mtime_ns == mt
            packed.append((rel, n, mt if same else 0, hr.h.hexdigest()))
    os.replace(local + ".part", local)
    want = {rel: s for rel, _, _, s in packed}; seen = set()
    with tarfile.open(local, "r:xz") as t:
        for m in t:
            if not m.isfile():
                raise SystemExit(f"備份驗證失敗：封存內有非一般檔案 {m.name}")
            h = hashlib.sha256(); f = t.extractfile(m)
            for b in iter(lambda: f.read(1 << 20), b""):
                h.update(b)
            if want.get(m.name) != h.hexdigest() or m.name in seen:
                raise SystemExit(f"備份驗證失敗：{m.name} 解壓後 SHA-256 不符或重複，未上傳、帳本未更新。")
            seen.add(m.name)
    if seen != set(want):
        raise SystemExit(f"備份驗證失敗：封存與清單不一致（封存 {len(seen)}、清單 {len(want)}）。")
    arc_sha = sha(local); size = os.path.getsize(local)
    files_jsonl = "".join(json.dumps({"path": rel, "bytes": n, "sha256": s}, ensure_ascii=False) + "\n" for rel, n, _, s in packed).encode("utf-8")
    meta = {"tag": tag, "parent": parent, "archive": os.path.basename(local), "archive_sha256": arc_sha, "bytes": size,
            "file_count": len(packed), "files_jsonl_sha256": hashlib.sha256(files_jsonl).hexdigest(),
            "deleted": deleted, "deferred_dirs": deferred, "base": base,
            "restore": "依 parent 鏈在 restore_from_drive.py run 中套用：先解開本批，再刪除 deleted 列出的路徑；路徑相對於 TS_DATA"}
    dst_dir = os.path.join(DEST, tag); os.makedirs(dst_dir, exist_ok=False)
    dst = os.path.join(dst_dir, os.path.basename(local))
    shutil.copyfile(local, dst)
    open(os.path.join(dst_dir, "files.jsonl"), "wb").write(files_jsonl)
    with open(os.path.join(dst_dir, f"README_incr_{tag}.txt"), "w", encoding="utf-8") as f:
        f.write(f"增量備份 {tag}（使用者電腦）。父批次：{parent}。檔案 {len(packed)} 個、移除 {len(deleted)} 個，{size:,} bytes。\n"
                f"封存 sha256 {arc_sha}\n已逐檔解壓比對。逐檔清單 files.jsonl；機器可讀資訊 batch.json（最後寫入＝本批完整）。\n")
    if sha(dst) != arc_sha or sha(os.path.join(dst_dir, "files.jsonl")) != meta["files_jsonl_sha256"]:
        raise SystemExit("複製到雲端硬碟同步資料夾後 SHA-256 不符，帳本未更新。")
    bj = os.path.join(dst_dir, "batch.json")                 # 完成標記：最後才寫
    json.dump(meta, open(bj + ".part", "w", encoding="utf-8"), ensure_ascii=False, indent=1); os.replace(bj + ".part", bj)
    write_head(tag, arc_sha)                                  # 還原時的預期最新批次（可信 head）
    batch_log({"tag": tag, "state": "copied_to_sync_folder", "parent": parent, "files": len(packed), "deleted": len(deleted),
               "deferred": deferred, "bytes": size, "sha256": arc_sha, "local": local, "sync_copy": dst})
    for rel, n, mt, s in packed:                               # 帳本最後才更新：之前中斷時，下次會重新打包（不會漏）
        led[rel] = [n, mt, s, tag]
    for rel in deleted:
        led.pop(rel, None)
    led[APPLIED] = tag
    save(led)
    print(f"備份完成：{tag}（父 {parent}），{len(packed)} 檔、移除 {len(deleted)}，{size:,} bytes；延後 {deferred}；本機封存保留；遠端尚待確認")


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
    print(f"本機檔數 {n}；帳本涵蓋 {len(files_of(led))}；疑似未備份 {pend}；批次 {len(st)}，遠端未確認 {len(unconf)}：{unconf}")


if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "confirm":
        confirm(*sys.argv[2:6])
    else:
        {"run": run, "seed": seed, "status": status}[cmd]()
