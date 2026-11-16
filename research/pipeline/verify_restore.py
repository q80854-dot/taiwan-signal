"""還原後逐檔核對 manifest（2026-11-16，交接說明 §3-3）。只讀不改。
對每個含 manifest.jsonl 的資料夾：
  - 每個名稱取「最後一筆」紀錄；ok 的應有檔案，且檔案內容（.gz 先解壓）的 SHA-256 ＝ manifest 記錄。
  - 列出：manifest ok 數、實際檔數、相符數、SHA-256 不符、manifest ok 但缺檔、有檔但最後一筆不是 ok、有檔但 manifest 沒記錄。
名稱對應：紀錄有 name → 檔名 name；corp_actions → dataset__ticker；fm（主歷史）→ 用 qc_v3.expected() 的「檔名 ↔ 網址」對應。
輸出 <TS_DATA>/qc/restore_verify.json；任何不一致都列出，不忽略。
用法：python verify_restore.py [資料夾相對路徑 …]（不給＝全部）"""
import gzip, hashlib, json, os, sys, collections
from concurrent.futures import ProcessPoolExecutor
BASE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, BASE)
import paths
DATA = paths.DATA
EXTS = (".json.gz", ".json", ".csv", ".html", ".csv.gz")


def sha_of(p):
    b = open(p, "rb").read()
    if p.endswith(".gz"):
        b = gzip.decompress(b)
    return hashlib.sha256(b).hexdigest()


def job(a):
    name, p, want = a
    try:
        return name, sha_of(p) == want, None
    except Exception as e:
        return name, False, str(e)[:120]


def index_files(d):
    out = {}
    for sub in (d, os.path.join(d, "raw")):
        if not os.path.isdir(sub):
            continue
        for n in os.listdir(sub):
            p = os.path.join(sub, n)
            if not os.path.isfile(p) or n in ("manifest.jsonl",) or n.endswith((".part", ".log", ".txt", ".md")):
                continue
            for e in EXTS:
                if n.endswith(e):
                    out.setdefault(n[: -len(e)], []).append(p)   # 同名不同格式（.json.gz 與 .json）全部都驗，不任意擇一
                    break
    return out


def fm_url_map():
    sys.path.insert(0, DATA)
    import qc_v3                                     # 從備份還原的 v3 檢查程式，定義應抓清單
    exp, _ = qc_v3.expected()
    return {v[3]: k[:-5] for k, v in exp.items()}   # 網址 → 檔名（去掉 .json）


def check(rel, pool):
    d = os.path.join(DATA, rel)
    man = os.path.join(d, "manifest.jsonl")
    if not os.path.exists(man):
        man = os.path.join(d, "raw", "manifest.jsonl")
    urlmap = fm_url_map() if rel == "fm" else None
    last, unmapped = {}, 0
    for l in open(man, encoding="utf-8-sig"):
        l = l.strip()
        if not l:
            continue
        r = json.loads(l)
        if r.get("name"):
            k = r["name"]
        elif rel == "corp_actions":
            k = f"{r['dataset']}__{r['ticker']}"
        elif urlmap is not None:
            k = urlmap.get(r.get("url"))
            if k is None:
                unmapped += 1; continue
        else:
            unmapped += 1; continue
        last[k] = r
    files = index_files(d)
    ok_names = {k for k, r in last.items() if r.get("ok")}
    todo = [(k, p, last[k]["sha256"]) for k in ok_names if k in files and last[k].get("sha256") for p in files[k]]
    multi = sorted(k for k, v in files.items() if len(v) > 1)
    no_sha = sorted(k for k in ok_names if k in files and not last[k].get("sha256"))
    bad, err = [], []
    for name, good, e in pool.map(job, todo, chunksize=64):
        if not good:
            (err if e else bad).append([name, e] if e else name)
    R = {"manifest_records_unique": len(last), "manifest_ok": len(ok_names), "files": len(files),
         "sha_checked": len(todo), "sha_match": len(todo) - len(bad) - len(err), "sha_mismatch": sorted(bad), "read_error": err,
         "ok_without_sha": no_sha, "ok_but_missing_file": sorted(ok_names - set(files)),
         "file_but_last_not_ok": sorted(k for k in files if k in last and not last[k].get("ok")),
         "file_without_manifest": sorted(set(files) - set(last)), "manifest_lines_unmapped": unmapped,
         "same_name_multiple_formats": multi}
    return R


PROBLEM_KEYS = ("sha_mismatch", "read_error", "ok_without_sha", "ok_but_missing_file", "file_but_last_not_ok",
                "file_without_manifest", "manifest_lines_unmapped", "missing_dir")


def discover():
    """自動找出 TS_DATA 內所有含 manifest.jsonl 的資料夾（略過 _restore、_backup），避免固定清單漏掉（Codex 審查 B12）。"""
    found = set()
    for root, dirs, files in os.walk(DATA):
        rel = os.path.relpath(root, DATA).replace("\\", "/")
        if rel.split("/")[0] in ("_restore", "_backup", "qc"):
            dirs[:] = []; continue
        if "manifest.jsonl" in files:
            found.add(rel[:-4] if rel.endswith("/raw") else rel)
    return found


def main():
    required = ["fm", "fm/market", "fm/backer_market", "corp_actions", "tpex", "tpex_daily", "tpex_extra", "twse_dl/raw",
                            "pc_in/p01", "pc_in/p15", "pc_in/isin_dl/x", "twse_pc/twse_raw", "twse_pc/pit_raw",
                            "fm_more", "fm_gap", "tpex_chips", "fm_daily"]
    rels = sys.argv[1:] or sorted(set(required) | discover())
    out = {}
    with ProcessPoolExecutor() as pool:
        for rel in rels:
            if not os.path.isdir(os.path.join(DATA, rel)):
                out[rel] = {"missing_dir": True}; print(rel, "資料夾不存在", flush=True); continue
            R = check(rel, pool); out[rel] = R
            print(rel, json.dumps({k: (len(v) if isinstance(v, list) else v) for k, v in R.items()}, ensure_ascii=False), flush=True)
    os.makedirs(os.path.join(DATA, "qc"), exist_ok=True)
    json.dump(out, open(os.path.join(DATA, "qc", "restore_verify.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    bad = {rel: [k for k in PROBLEM_KEYS if R.get(k)] for rel, R in out.items()}
    bad = {k: v for k, v in bad.items() if v}
    if bad:
        print("未通過：", json.dumps(bad, ensure_ascii=False), flush=True)
        sys.exit(1)                                   # 任何不一致都以非零結束碼結束，執行器據此停止後續步驟
    print("全部通過", flush=True)


if __name__ == "__main__":
    main()
