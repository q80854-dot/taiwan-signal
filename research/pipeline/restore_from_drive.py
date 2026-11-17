"""從雲端硬碟（電腦版同步資料夾）還原研究資料到 TS_DATA（2026-11-16 建立；2026-11-17 依 Codex 第 2 輪 R01／R02／R08 重寫）。

python restore_from_drive.py run       完整還原到「全新空暫存區」，全部驗證通過才產生還原憑證並發布為 _restore/tree_<ID>
python restore_from_drive.py publish   把已發布還原樹的檔案搬進 TS_DATA（目標已存在且內容相同→略過；內容不同→列衝突、不覆寫、非零結束）
python restore_from_drive.py list      列出預期封存與遠端狀態（不寫檔）

規則：
  1. 預期封存清單（名稱、完整 SHA-256、套用順序）寫死在 CLOUD_SETS（來自各 README，已人工核對）；同時讀雲端硬碟 README，
     與程式內的雜湊不一致就失敗（綁定檔名，不再取「任一 README 的第一個雜湊」）。
     之後的電腦端 _pc 增量批次自動發現：每批資料夾內 README 的 sha256＋files.jsonl（逐檔清單）＋parent；依批次時間排序。
  2. 分卷依編號數字排序串接；完整檔 SHA-256 必須相符（尾卷缺失也會在此被抓到）。驗證過的封存放 _restore/archives/<名稱>，
     已存在且雜湊相符就不重做；新的一次合併失敗只另存 .UNVERIFIED_<時間>，**不刪除既有有效封存**。
  3. 每次 run 都用全新空暫存區 _restore/staging_<ID>/，依順序解開全部封存（後者覆蓋前者）：雲端完整／增量 → 電腦抓的證交所資料底稿 → 電腦端 _pc 增量批次（2026-11-17 改順序）。底稿
     （pit_upload 用 parts_sha256.txt、twse_raw 用 TWSE_RAW_EXPECTED 的檔名與大小、isin 用預期大小；先驗證、再解壓）。
     任何一步失敗：暫存區寫 FAILED.txt、保留供調查、非零結束；**失敗的暫存區不得用於 seed 或 publish**。
  4. 全部成功：逐檔計算 SHA-256 寫進 RESTORE_CERT.json（封存鏈、每個封存的雜湊與分卷數、逐檔清單），
     再把暫存區改名為 _restore/tree_<ID>，CURRENT_TREE.txt 指向它。backup.py seed 只認這份憑證。"""
import hashlib, json, os, re, sys, tarfile, datetime, zipfile, shutil
BASE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, BASE)
import paths, pathsafe

DRIVE = os.environ.get("TS_DRIVE", r"G:\我的雲端硬碟\Taiwan Signal 研究資料庫")
OUT = os.path.join(paths.DATA, "_restore")
ARC = os.path.join(OUT, "archives")
LOG = os.path.join(OUT, "restore_log.jsonl")
PART = re.compile(r"\.p(\d+)(?:_(\d+))?$")
# (雲端硬碟相對資料夾, 封存檔名, tar 模式, 完整檔 SHA-256)；依套用順序
CLOUD_SETS = [
    ("01_完整備份/備份_20261113_初版", "research_data_20261113.tar.gz", "r:gz", "5f63c5035a05055b3f729b0001b7718b7b5e5d569c0e5489e1db383c1958c5e2"),
    ("01_完整備份/備份_20261114_抓取中途", "research_data_20261114.tar.xz", "r:xz", "f9c6807c5e1e6c39716aa717e6b462a5c87584490a6af1ef6e3552b7ceb1ede9"),
    ("02_每日增量備份/20261114_1213", "incr_20261114_1213.tar.xz", "r:xz", "a818e01b17eb47b675d16c79db09aba8437b94f40cb976e0c73e0e4ed164393e"),
    ("02_每日增量備份/20261114_2337", "incr_20261114_2337.tar.xz", "r:xz", "6fa009ec966bfde85cdcdfd20ad3f2ece33c2abbca321907c2be5e3ada8f162f"),
    ("02_每日增量備份/20261116_0104", "incr_20261116_0104.tar.xz", "r:xz", "f48b7bafe4e6f10ec6e7ea53ddfdf54afe1b36727de64953bf57586a640bd0c6"),
    ("02_每日增量備份/20261116_2337", "fm_daily_20261116.tar.xz", "r:xz", "369f085667dff258d471c7940d2ccde3abb3f9251c3aaf3a0b8452ba1f362b3b"),
]
TWSE_RAW_DIR = "03_電腦抓取_官方資料/twse_raw_2008起_分卷_20261114"
TWSE_RAW_EXPECTED = {   # 檔名 → 位元組數（2026-11-17 由雲端硬碟清單取得）
    "twse_raw_part01_停牌減資除權息處置注意_2008-2026.zip": 3052323, "twse_raw_part02_零股_2020H2.zip": 1701355,
    "twse_raw_part03_零股_2021H1.zip": 4327656, "twse_raw_part04_零股_2021H2.zip": 4856788,
    "twse_raw_part05_零股_2022H1.zip": 4580077, "twse_raw_part06_零股_2022H2.zip": 5081214,
    "twse_raw_part07_零股_2023H1.zip": 4665947, "twse_raw_part08_零股_2023H2.zip": 5321506,
    "twse_raw_part09_零股_2024H1.zip": 5155187, "twse_raw_part10_零股_2024H2.zip": 5621211,
    "twse_raw_part11_零股_2025H1.zip": 5403517, "twse_raw_part12_零股_2025H2.zip": 6096365,
    "twse_raw_part13_零股_2026H1.zip": 5902311, "twse_raw_part14_零股_2026H2.zip": 4741879,
    "twse_raw_part15_期交所三大法人_202312-202610.zip": 518158,
}
ISIN = ("03_電腦抓取_官方資料/isin_raw.zip", 793291)
PIT_DIRS = ["03_電腦抓取_官方資料/pit_parts_2008起_20261115", "pit_parts_2008起_20261115"]


class Fail(Exception):
    pass


CONTROL_TOP = {"_restore", "_backup", "qc"}


def is_control(path):
    return pathsafe.is_control(path)


def safe_rel(path):
    """共用 pathsafe 規則（Codex 第 7 輪）；不安全就 Fail。控制目錄由呼叫端（解壓）先行略過。"""
    try:
        return pathsafe.check(path)
    except pathsafe.Unsafe as e:
        raise Fail(str(e))


def inside(stage, rel):
    q = os.path.realpath(os.path.join(stage, rel)); base = os.path.realpath(stage)
    if os.path.commonpath([q, base]) != base:
        raise Fail(f"路徑離開暫存區：{rel}")
    return q


def log(rec):
    rec["utc"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
    os.makedirs(OUT, exist_ok=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    print(json.dumps(rec, ensure_ascii=False), flush=True)


def file_sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def readme_shas(folder):
    out = set()
    for n in os.listdir(folder):
        if n.lower().endswith(".txt") and n.startswith("README"):
            out |= set(re.findall(r"\b[0-9a-f]{64}\b", open(os.path.join(folder, n), encoding="utf-8").read()))
    return out


def ordered_parts(folder, stem):
    parts, problems = [], []
    for n in os.listdir(folder):
        if not n.startswith(stem + ".p"):
            continue
        m = PART.search(n)
        if not m or n != stem + m.group(0):
            problems.append(f"無法辨識的分卷檔名：{n}"); continue
        parts.append(((int(m.group(1)), -1 if m.group(2) is None else int(m.group(2))), n))
    parts.sort()
    if not parts:
        return [], [f"找不到任何分卷：{stem}.p*"]
    mains = sorted({k[0] for k, _ in parts})
    if mains != list(range(len(mains))):
        problems.append(f"主編號不連續：缺 {sorted(set(range(max(mains) + 1)) - set(mains))}")
    for mnum in mains:
        subs = [k[1] for k, _ in parts if k[0] == mnum]
        if subs != [-1] and subs != list(range(len(subs))):
            problems.append(f"p{mnum} 的子分卷不正確：{subs}")
    return [n for _, n in parts], problems


OLD_PC = re.compile(r"^\d{8}_\d{4}_pc$")            # 舊版批次（2026-11-16，無 batch.json）
NEW_PC = re.compile(r"^\d{8}_\d{6}_[0-9a-f]{4}_pc$")   # 新版批次


def pc_batches():
    """電腦端備份批次。回傳 (資料夾, 封存名, 模式, 雜湊, files.jsonl 或 None, 移除清單)；順序：舊版（依名稱）→ 新版（依父批次鏈）。
    新版規則（Codex 第 3 輪 #3）：batch.json 是完成標記（最後寫入）；沒有 batch.json 的新版資料夾＝未完成，忽略並記錄；
    合法起點＝parent 為 "restore:<還原憑證ID>"；其餘 parent 必須存在；不得分叉；必須走到 PC_HEAD.json 指定的最新批次；
    有 batch.json 卻不在「起點→HEAD」鏈上的批次一律視為錯誤。"""
    root = os.path.join(DRIVE, "02_每日增量備份")
    old, new, incomplete = [], {}, []
    for d in sorted(os.listdir(root)) if os.path.isdir(root) else []:
        folder = os.path.join(root, d)
        if OLD_PC.match(d):
            shas = readme_shas(folder)
            if len(shas) != 1:
                raise Fail(f"{d}：README 雜湊數 {len(shas)}（應為 1）")
            old.append((f"02_每日增量備份/{d}", f"incr_{d}.tar.xz", "r:xz", shas.pop(), None, []))
        elif NEW_PC.match(d):
            bj = os.path.join(folder, "batch.json")
            if not os.path.exists(bj):
                incomplete.append(d); continue
            m = json.load(open(bj, encoding="utf-8"))
            fj = os.path.join(folder, "files.jsonl")
            if m.get("tag") != d or not os.path.exists(fj) or file_sha(fj) != m.get("files_jsonl_sha256"):
                raise Fail(f"{d}：batch.json 的 tag 不符，或 files.jsonl 缺少／雜湊不符")
            new[d] = (m, fj)
    if incomplete:
        log({"step": "pc_batches", "ok": True, "ignored_incomplete": incomplete})
    order = []
    hp = os.path.join(root, "PC_HEAD.json")
    if new and not os.path.exists(hp):
        raise Fail("有新版電腦端批次但沒有 PC_HEAD.json（無法確認最新批次是否已同步）")
    if os.environ.get("TS_EXPECT_HEAD") and not os.path.exists(hp):
        raise Fail("指定了預期 HEAD，但雲端硬碟同步資料夾沒有 PC_HEAD.json（同步缺失）")
    if os.path.exists(hp):                              # HEAD 存在就一定要驗（Codex 第 4 輪 #3）
        hj = json.load(open(hp, encoding="utf-8")); head = hj["head"]
        exp_head = os.environ.get("TS_EXPECT_HEAD")       # 第 4 步以雲端核對結果固定的預期 HEAD（有給就必須相同）
        if exp_head and exp_head != head:
            raise Fail(f"PC_HEAD 是 {head}，與預期 {exp_head} 不同（同步落後或被改）")
        if head not in new:
            raise Fail(f"PC_HEAD 指向的批次 {head} 不存在或未完成（同步未完成？）")
        if new[head][0].get("archive_sha256") != hj.get("archive_sha256"):
            raise Fail("PC_HEAD 記的封存雜湊與該批 batch.json 不符")
        path, cur = [], head
        while True:
            m, fj = new[cur]
            path.append(cur)
            par = m.get("parent") or ""
            if par.startswith("restore:"):
                base = m.get("base") or {}
                if base.get("restore_id") != par[len("restore:"):] or not base.get("chain_sha256"):
                    raise Fail(f"{cur} 的基底資訊不完整（需 restore_id 與 chain_sha256）")
                root_base = base
                break
            if par not in new:
                raise Fail(f"{cur} 的父批次 {par} 不存在（鏈斷裂）")
            if par in path:
                raise Fail("批次鏈有循環")
            cur = par
        path.reverse()
        stray = sorted(set(new) - set(path))
        if stray:
            raise Fail(f"有已完成的批次不在起點→HEAD 的鏈上：{stray}")
        # 基底驗證：根批次記錄的基底封存鏈（雜湊序列）必須等於本次要先套用的雲端封存＋舊版批次
        expect_chain = [x[3] for x in CLOUD_SETS] + [x[3] for x in old]
        if root_base["chain_sha256"] != expect_chain:
            raise Fail("電腦端批次鏈的基底與目前雲端封存鏈不一致（基底被改或缺封存）")
        for t in path:
            m, fj = new[t]
            order.append((f"02_每日增量備份/{t}", m["archive"], "r:xz", m["archive_sha256"], fj, m.get("deleted") or []))
    return old + order


def merge_one(rel, stem, want):
    folder = os.path.join(DRIVE, rel)
    if not os.path.isdir(folder):
        raise Fail(f"{rel}：雲端硬碟資料夾不存在（同步未完成？）")
    if rel.startswith("01_") or not rel.endswith("_pc"):
        rs = readme_shas(folder)
        if want not in rs:
            raise Fail(f"{rel}：README 的雜湊 {sorted(rs)} 不含程式預期的 {want}")
    dst = os.path.join(ARC, stem)
    if os.path.exists(dst) and file_sha(dst) == want:
        log({"step": "merge", "set": rel, "ok": True, "reused": True, "sha256": want}); return dst
    os.makedirs(ARC, exist_ok=True)
    single = os.path.join(folder, stem)
    names, problems = ([stem], []) if os.path.exists(single) else ordered_parts(folder, stem)
    if problems:
        raise Fail(f"{rel}：{problems}")
    tmp = dst + ".part"; h = hashlib.sha256(); size = 0
    with open(tmp, "wb") as out:
        for n in names:
            with open(os.path.join(folder, n), "rb") as f:
                for b in iter(lambda: f.read(1 << 20), b""):
                    h.update(b); out.write(b); size += len(b)
    got = h.hexdigest()
    if got != want:
        bad = dst + ".UNVERIFIED_" + datetime.datetime.now().strftime("%Y%m%d%H%M%S")
        os.replace(tmp, bad)
        raise Fail(f"{rel}：合併後 SHA-256 {got} ≠ 預期 {want}（{len(names)} 卷、{size} bytes；存為 {os.path.basename(bad)}）")
    os.replace(tmp, dst)
    log({"step": "merge", "set": rel, "ok": True, "parts": len(names), "bytes": size, "sha256": got})
    return dst


def stage_pc(stage):
    """電腦抓的證交所資料：先驗證全部，再解壓到暫存區 twse_pc/。"""
    folder = next((os.path.join(DRIVE, c) for c in PIT_DIRS if os.path.isdir(os.path.join(DRIVE, c))), None)
    if folder is None:
        raise Fail("找不到 pit_parts 資料夾")
    want = {}
    for l in open(os.path.join(folder, "parts_sha256.txt"), encoding="utf-8"):
        f = l.split()
        if len(f) == 3:
            want[f[0]] = (int(f[1]), f[2])
        elif len(f) == 4 and f[0] == "WHOLE":
            want["WHOLE"] = (int(f[2]), f[3])
    if "WHOLE" not in want:
        raise Fail("parts_sha256.txt 沒有 WHOLE 列")
    names, problems = ordered_parts(folder, "pit_upload.zip")
    if problems or sorted(names) != sorted(k for k in want if k != "WHOLE"):
        raise Fail(f"pit 分卷與清單不一致：{problems}；實有 {len(names)}、清單 {len(want) - 1}")
    os.makedirs(ARC, exist_ok=True)
    dst = os.path.join(ARC, "pit_upload.zip"); h = hashlib.sha256(); bad = []
    with open(dst + ".part", "wb") as out:
        for n in names:
            b = open(os.path.join(folder, n), "rb").read()
            if want[n] != (len(b), hashlib.sha256(b).hexdigest()):
                bad.append(n)
            h.update(b); out.write(b)
    if bad or want["WHOLE"] != (os.path.getsize(dst + ".part"), h.hexdigest()):
        os.replace(dst + ".part", dst + ".UNVERIFIED")
        raise Fail(f"pit_upload 驗證失敗：壞卷 {bad}，完整檔 {h.hexdigest()}")
    os.replace(dst + ".part", dst)
    zips = [(dst, "twse_pc/pit")]
    tw = os.path.join(DRIVE, TWSE_RAW_DIR)
    have = {n for n in os.listdir(tw) if n.lower().endswith(".zip")}
    if have != set(TWSE_RAW_EXPECTED):
        raise Fail(f"twse_raw ZIP 與預期清單不一致：缺 {sorted(set(TWSE_RAW_EXPECTED) - have)}、多 {sorted(have - set(TWSE_RAW_EXPECTED))}")
    for n, size in TWSE_RAW_EXPECTED.items():
        p = os.path.join(tw, n)
        if os.path.getsize(p) != size:
            raise Fail(f"{n} 大小 {os.path.getsize(p)} ≠ 預期 {size}")
        zips.append((p, "twse_pc/twse_raw"))
    isin = os.path.join(DRIVE, ISIN[0])
    if os.path.getsize(isin) != ISIN[1]:
        raise Fail(f"isin_raw.zip 大小 {os.path.getsize(isin)} ≠ 預期 {ISIN[1]}")
    zips.append((isin, "twse_pc/isin_raw"))
    for p, _ in zips:                                    # 先全部驗 CRC，再解壓
        with zipfile.ZipFile(p) as z:
            b = z.testzip()
            if b is not None:
                raise Fail(f"{os.path.basename(p)} CRC 錯誤：{b}")
    for p, to in zips:
        with zipfile.ZipFile(p) as z:
            pre = [i.filename for i in z.infolist() if not i.is_dir() and os.path.exists(os.path.join(stage, to, i.filename))]
            z.extractall(os.path.join(stage, to))
            log({"step": "pc_extract", "set": os.path.basename(p), "files": sum(not i.is_dir() for i in z.infolist()), "to": to, "ok": True,
                 "overwrote_existing": len(pre), "overwrote_examples": pre[:5]})   # 底稿在 _pc 批次之前，正常應為 0


def run():
    rid = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "_" + os.urandom(2).hex()
    stage = os.path.join(OUT, f"staging_{rid}")
    os.makedirs(stage, exist_ok=False)
    chain = []; skipped_control = []
    try:
        # 2026-11-17 還原演練發現（CODEX_REVIEW_REQUEST_20261117_restore_order.md）：電腦端 zip 底稿原本在所有批次之後才解壓，
        # 舊 twse_raw manifest 蓋掉 _pc 增量批次的新版。改為：雲端完整／增量 → 電腦端 zip 底稿 → _pc 增量批次（後者覆蓋前者）。
        pcb = pc_batches()
        sets = [x + (None, []) for x in CLOUD_SETS] + [None] + pcb   # None＝在此解壓電腦端 zip 底稿
        for s in sets:
            if s is None:
                stage_pc(stage)
                continue
            rel, stem, mode, want, fj, deleted = s
            p = merge_one(rel, stem, want)
            if file_sha(p) != want:                       # 解壓前再驗一次
                raise Fail(f"{stem} 解壓前 SHA-256 不符")
            n = 0; names = set()
            with tarfile.open(p, mode) as t:
                for m in t:
                    if m.isdir():
                        continue
                    if not m.isfile():
                        raise Fail(f"{stem}：封存內有非一般檔案 {m.name}")
                    if is_control(m.name):
                        skipped_control.append(m.name); continue
                    nm = safe_rel(m.name); inside(stage, nm)
                    if nm in names:
                        raise Fail(f"{stem}：封存內路徑重複 {nm}")
                    t.extract(m, stage, filter="data"); n += 1; names.add(nm)
            if fj:                                        # 新版批次：封存與 files.jsonl 雙向一致＋逐檔雜湊
                listed = {}
                for l in open(fj, encoding="utf-8"):
                    e = json.loads(l); pth = safe_rel(e["path"])
                    if pth in listed:
                        raise Fail(f"{rel}：files.jsonl 路徑重複 {pth}")
                    listed[pth] = e["sha256"]
                if set(listed) != names:
                    raise Fail(f"{rel}：封存與 files.jsonl 不一致（只在封存 {len(names - set(listed))}、只在清單 {len(set(listed) - names)}）")
                for path, want_sha in listed.items():
                    if file_sha(os.path.join(stage, path)) != want_sha:
                        raise Fail(f"{rel}：{path} 與 files.jsonl 不符")
            dl = [safe_rel(x) for x in deleted]           # 先全部驗證，再套用本批的移除（只在暫存區內、只刪一般檔案）
            if len(set(dl)) != len(dl) or set(dl) & names:
                raise Fail(f"{rel}：移除清單重複，或與本批新增檔案衝突")
            for path in dl:
                q = inside(stage, path)
                if os.path.isfile(q) and not os.path.islink(q):
                    os.remove(q)
                elif os.path.exists(q):
                    raise Fail(f"{rel}：移除目標不是一般檔案 {path}")
            chain.append({"set": rel, "archive": stem, "sha256": want, "files": n, "files_jsonl": bool(fj), "deleted": len(deleted)})
            log({"step": "extract", "set": rel, "files": n, "ok": True})
        files = {}
        for root, _, fs in os.walk(stage):
            for f in fs:
                p = os.path.join(root, f); files[os.path.relpath(p, stage).replace("\\", "/")] = [os.path.getsize(p), file_sha(p)]
        cert = {"restore_id": rid, "created_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(), "chain": chain,
                "chain_sha256": [c["sha256"] for c in chain], "skipped_control_paths": skipped_control[:1000],
                "pc_sources": {"pit": "parts_sha256.txt", "twse_raw": TWSE_RAW_EXPECTED, "isin": ISIN}, "file_count": len(files), "files": files}
        json.dump(cert, open(os.path.join(stage, "RESTORE_CERT.json"), "w", encoding="utf-8"), ensure_ascii=False)
        tree = os.path.join(OUT, f"tree_{rid}")
        os.replace(stage, tree)
        cur = os.path.join(OUT, "CURRENT_TREE.txt"); open(cur + ".part", "w").write(rid); os.replace(cur + ".part", cur)
        log({"step": "certified", "restore_id": rid, "files": len(files), "sets": len(chain), "ok": True})
    except Exception as e:
        open(os.path.join(stage, "FAILED.txt"), "w", encoding="utf-8").write(f"{type(e).__name__}: {e}\n")
        log({"step": "run", "ok": False, "restore_id": rid, "error": f"{type(e).__name__}: {e}", "staging": stage})
        sys.exit(1)


def current_tree():
    rid = open(os.path.join(OUT, "CURRENT_TREE.txt")).read().strip()
    tree = os.path.join(OUT, f"tree_{rid}")
    cert = json.load(open(os.path.join(tree, "RESTORE_CERT.json"), encoding="utf-8"))
    return rid, tree, cert


def publish():
    """先完整預檢，再複製（保留還原樹作為可重驗副本），最後逐檔重驗並寫 PUBLISHED.json（Codex 第 3 輪 #4）。
    預檢結果：copy（目標不存在）、same（目標已相同）、manifest_extended（目標是 manifest.jsonl 且以還原版內容為開頭＝之後新增的紀錄，保留目標）、
    conflict（目標內容不同）、missing_both（還原樹與目標都沒有＝失敗）。有 conflict 或 missing_both 就完全不動正式資料夾。"""
    rid, tree, cert = current_tree()
    plan = {"copy": [], "same": [], "manifest_extended": [], "conflict": [], "missing_both": []}
    for rel, (size, sha) in cert["files"].items():
        src = os.path.join(tree, rel); dst = os.path.join(paths.DATA, rel)
        if os.path.exists(dst):
            if file_sha(dst) == sha:
                plan["same"].append(rel)
            elif rel.endswith("manifest.jsonl") and os.path.exists(src) and open(dst, "rb").read(size) == open(src, "rb").read() \
                    and os.path.getsize(dst) > size:
                plan["manifest_extended"].append(rel)
            else:
                plan["conflict"].append(rel)
        elif os.path.exists(src) and file_sha(src) == sha:
            plan["copy"].append(rel)
        else:
            plan["missing_both"].append(rel)
    summary = {k: len(v) for k, v in plan.items()}
    if plan["conflict"] or plan["missing_both"]:
        log({"step": "publish_precheck", "restore_id": rid, "ok": False, **summary,
             "conflict_examples": plan["conflict"][:20], "missing_examples": plan["missing_both"][:20],
             "msg": "未變更正式資料夾。衝突須人工判斷（保留兩份、查來源），不可直接覆寫"})
        sys.exit(1)
    for rel in plan["copy"]:
        dst = os.path.join(paths.DATA, rel); os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copyfile(os.path.join(tree, rel), dst + ".part"); os.replace(dst + ".part", dst)
    bad = [rel for rel in plan["copy"] + plan["same"] if file_sha(os.path.join(paths.DATA, rel)) != cert["files"][rel][1]]
    if bad:
        log({"step": "publish_verify", "restore_id": rid, "ok": False, "bad": bad[:20]}); sys.exit(1)
    json.dump({"restore_id": rid, "published_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(), **summary},
              open(os.path.join(tree, "PUBLISHED.json"), "w", encoding="utf-8"), ensure_ascii=False)
    log({"step": "publish", "restore_id": rid, "ok": True, **summary})


def listing():
    for rel, stem, mode, want, _, _ in [x + (None, []) for x in CLOUD_SETS] + pc_batches():
        folder = os.path.join(DRIVE, rel)
        names, problems = ordered_parts(folder, stem) if os.path.isdir(folder) and not os.path.exists(os.path.join(folder, stem)) else ([stem], [])
        print(rel, stem, len(names), "卷", problems or "", flush=True)


if __name__ == "__main__":
    try:
        {"run": run, "publish": publish, "list": listing}[sys.argv[1]]()
    except Fail as e:
        log({"step": sys.argv[1], "ok": False, "error": str(e)}); sys.exit(1)
