"""從雲端硬碟（電腦版同步資料夾）還原研究資料到 TS_DATA（2026-11-16）。

步驟（依交接說明 §3）：
  merge   每組分卷依「編號數字」排序串接（p12_0、p12_1 視為 p12 的前後半；三位數編號以數字排序），
          檢查編號連續、無重複，核對 README 記的完整檔 SHA-256，存到 <TS_DATA>/_restore/archives/。
  list    列出各封存的頂層目錄與檔數（不解開）。
  extract 依時間順序解開：11/13 初版 → 11/14 完整 → 增量 1213 → 2337 → 0104（後者覆蓋前者），
          解到 <TS_DATA>/_restore/tree/（不直接動 TS_DATA 正式目錄，核對後再搬）。
任何缺卷、編號不連續、SHA-256 不符 → 記錄並停止該組，不拼湊。
用法：python restore_from_drive.py merge|list|extract
"""
import hashlib, json, os, re, sys, tarfile, datetime
BASE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, BASE)
import paths

DRIVE = os.environ.get("TS_DRIVE", r"G:\我的雲端硬碟\Taiwan Signal 研究資料庫")
OUT = os.path.join(paths.DATA, "_restore")
ARC = os.path.join(OUT, "archives")
TREE = os.path.join(OUT, "tree")
LOG = os.path.join(OUT, "restore_log.jsonl")

# 依套用順序排列
SETS = [
    ("01_完整備份/備份_20261113_初版", "research_data_20261113.tar.gz", "r:gz"),
    ("01_完整備份/備份_20261114_抓取中途", "research_data_20261114.tar.xz", "r:xz"),
    ("02_每日增量備份/20261114_1213", "incr_20261114_1213.tar.xz", "r:xz"),
    ("02_每日增量備份/20261114_2337", "incr_20261114_2337.tar.xz", "r:xz"),
    ("02_每日增量備份/20261116_0104", "incr_20261116_0104.tar.xz", "r:xz"),
    ("02_每日增量備份/20261116_2337", "fm_daily_20261116.tar.xz", "r:xz"),   # 雲端重開後的 11/16 每日資料（fm_daily/）
]
FAILED = []   # 任何一步失敗都記在這裡，程式最後以非零結束碼結束（2026-11-16 Codex 審查 B08）
PART = re.compile(r"\.p(\d+)(?:_(\d+))?$")


def log(rec):
    if rec.get("ok") is False:
        FAILED.append(f"{rec.get('step')} {rec.get('set')}")
    rec["utc"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
    os.makedirs(OUT, exist_ok=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    print(json.dumps(rec, ensure_ascii=False), flush=True)


def expected_sha(folder):
    for n in os.listdir(folder):
        if n.lower().endswith(".txt") and n.startswith("README"):
            m = re.findall(r"\b[0-9a-f]{64}\b", open(os.path.join(folder, n), encoding="utf-8").read())
            if m:
                return m[0], n
    return None, None


def ordered_parts(folder, stem):
    parts, problems = [], []
    for n in os.listdir(folder):
        if not n.startswith(stem + ".p"):
            continue
        m = PART.search(n)
        if not m or n != stem + m.group(0):
            problems.append(f"無法辨識的分卷檔名：{n}")
            continue
        parts.append(((int(m.group(1)), -1 if m.group(2) is None else int(m.group(2))), n))
    parts.sort()
    if not parts:
        problems.append(f"找不到任何分卷：{stem}.p*")
        return [], problems
    mains = sorted({k[0] for k, _ in parts})
    if mains != list(range(len(mains))):
        problems.append(f"主編號不連續：缺 {sorted(set(range(max(mains) + 1)) - set(mains)) if mains else '全部'}")
    for mnum in mains:
        subs = [k[1] for k, _ in parts if k[0] == mnum]
        if subs != [-1] and subs != list(range(len(subs))):
            problems.append(f"p{mnum} 的子分卷不正確：{subs}")
    return [n for _, n in parts], problems


def merge():
    os.makedirs(ARC, exist_ok=True)
    for rel, stem, _ in SETS:
        folder = os.path.join(DRIVE, rel)
        want, readme = expected_sha(folder)
        names, problems = ordered_parts(folder, stem)
        if problems:
            log({"step": "merge", "set": rel, "ok": False, "problems": problems})
            continue
        dst = os.path.join(ARC, stem); tmp = dst + ".part"
        h = hashlib.sha256(); size = 0
        with open(tmp, "wb") as out:
            for n in names:
                with open(os.path.join(folder, n), "rb") as f:
                    while True:
                        b = f.read(1 << 20)
                        if not b:
                            break
                        h.update(b); out.write(b); size += len(b)
        got = h.hexdigest()
        ok = want is not None and got == want
        if ok:
            os.replace(tmp, dst)                      # 只有 SHA-256 與 README 相符才成為正式封存
        else:
            os.replace(tmp, dst + ".UNVERIFIED")      # 不相符：留作調查，不得解壓（尾卷缺失也會在這裡被抓到）
            if os.path.exists(dst):
                os.remove(dst)                        # 舊的正式檔若存在也撤下，避免 extract 用到過期檔
        log({"step": "merge", "set": rel, "parts": len(names), "first": names[0], "last": names[-1],
             "bytes": size, "sha256": got, "expected": want, "readme": readme, "ok": ok})


def listing():
    for rel, stem, mode in SETS:
        p = os.path.join(ARC, stem)
        tops, files, size = {}, 0, 0
        with tarfile.open(p, mode) as t:
            for m in t:
                parts_ = m.name.split("/")
                key = "/".join(parts_[:2]) if len(parts_) > 2 else parts_[0]
                if m.isfile():
                    files += 1; size += m.size; tops[key] = tops.get(key, 0) + 1
        log({"step": "list", "set": rel, "files": files, "bytes": size, "top": dict(sorted(tops.items()))})


def file_sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def extract():
    """解壓前重新核對每個封存的完整 SHA-256（與雲端硬碟 README 比對）；不符或缺檔就停止，不解後面的增量（順序不可跳）。"""
    os.makedirs(TREE, exist_ok=True)
    for rel, stem, mode in SETS:
        p = os.path.join(ARC, stem)
        want, _ = expected_sha(os.path.join(DRIVE, rel))
        got = file_sha(p) if os.path.exists(p) else None
        if want is None or got != want:
            log({"step": "extract", "set": rel, "ok": False, "sha256": got, "expected": want,
                 "msg": "封存不存在或 SHA-256 不符，停止解壓（後續增量不能跳過前面的版本）"})
            break
        n = 0
        with tarfile.open(p, mode) as t:
            for m in t:
                t.extract(m, TREE, filter="data")
                n += m.isfile()
        log({"step": "extract", "set": rel, "files": n, "to": TREE, "ok": True})


def pc():
    """電腦抓的證交所資料：pit_parts（逐卷 SHA-256＋完整檔 SHA-256，見 parts_sha256.txt）與 twse_raw 分卷 zip。
    解到 <TS_DATA>/twse_pc/pit、<TS_DATA>/twse_pc/twse_raw。"""
    import zipfile
    cands = [os.path.join(DRIVE, "03_電腦抓取_官方資料", "pit_parts_2008起_20261115"), os.path.join(DRIVE, "pit_parts_2008起_20261115")]
    folder = next((c for c in cands if os.path.isdir(c)), None)
    if folder is None:
        log({"step": "pc_merge", "set": "pit_parts", "ok": False, "msg": "找不到 pit_parts 資料夾"}); return
    want = {}
    for l in open(os.path.join(folder, "parts_sha256.txt"), encoding="utf-8"):
        f = l.split()
        if len(f) == 3:
            want[f[0]] = (int(f[1]), f[2])
        elif len(f) == 4 and f[0] == "WHOLE":       # WHOLE pit_upload.zip <bytes> <sha256>
            want["WHOLE"] = (int(f[2]), f[3])
    names, problems = ordered_parts(folder, "pit_upload.zip")
    bad = []
    dst = os.path.join(ARC, "pit_upload.zip"); h = hashlib.sha256()
    with open(dst + ".part", "wb") as out:
        for n in names:
            b = open(os.path.join(folder, n), "rb").read()
            if want.get(n) != (len(b), hashlib.sha256(b).hexdigest()):
                bad.append(n)
            h.update(b); out.write(b)
    whole_ok = want.get("WHOLE") == (os.path.getsize(dst + ".part"), h.hexdigest())
    ok = not problems and not bad and whole_ok and len(names) == len(want) - 1
    os.replace(dst + ".part", dst if ok else dst + ".UNVERIFIED")
    log({"step": "pc_merge", "set": os.path.relpath(folder, DRIVE), "parts": len(names), "bad_parts": bad, "problems": problems,
         "sha256": h.hexdigest(), "expected": want.get("WHOLE", (None, None))[1], "ok": ok})
    if ok:
        to = os.path.join(paths.DATA, "twse_pc", "pit")
        with zipfile.ZipFile(dst) as z:
            z.extractall(to); n = len([i for i in z.infolist() if not i.is_dir()])
        log({"step": "pc_extract", "set": "pit_upload.zip", "files": n, "to": to, "ok": True})
    tw = os.path.join(DRIVE, "03_電腦抓取_官方資料", "twse_raw_2008起_分卷_20261114")
    to = os.path.join(paths.DATA, "twse_pc", "twse_raw"); total = 0
    for n in sorted(os.listdir(tw)):
        if n.lower().endswith(".zip"):
            with zipfile.ZipFile(os.path.join(tw, n)) as z:
                badf = z.testzip()
                z.extractall(to); k = len([i for i in z.infolist() if not i.is_dir()]); total += k
            log({"step": "pc_extract", "set": n, "files": k, "crc_bad": badf, "ok": badf is None})
    log({"step": "pc_extract", "set": "twse_raw_all", "files": total, "to": to})
    isin = os.path.join(DRIVE, "03_電腦抓取_官方資料", "isin_raw.zip")
    with zipfile.ZipFile(isin) as z:
        badf = z.testzip(); z.extractall(os.path.join(paths.DATA, "twse_pc", "isin_raw"))
        log({"step": "pc_extract", "set": "isin_raw.zip", "files": len([i for i in z.infolist() if not i.is_dir()]), "crc_bad": badf, "ok": badf is None})


if __name__ == "__main__":
    {"merge": merge, "list": listing, "extract": extract, "pc": pc}[sys.argv[1]]()
    if FAILED:
        print("失敗：", FAILED, flush=True)
        sys.exit(1)
