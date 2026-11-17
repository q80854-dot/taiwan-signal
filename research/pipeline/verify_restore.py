"""逐檔核對 manifest（2026-11-16 建立；2026-11-17 依 Codex 第 2 輪 R03 重寫）。只讀不改。

每個 manifest.jsonl 獨立核對（不合併不同 manifest）；它對應的檔案夾＝manifest 所在夾的 raw/（若存在且 raw 內沒有自己的 manifest），否則就是所在夾。
每個名稱取最後一筆紀錄。未通過的項目（任何一項非空就以非零結束碼結束）：
  sha_mismatch           檔案內容（.gz 先解壓）SHA-256 ≠ 紀錄（同名多格式每一份都驗）
  read_error             讀檔失敗
  ok_without_sha         紀錄 ok 但沒有 sha256
  ok_but_missing_file    紀錄 ok 但找不到檔
  file_but_last_not_ok   有檔但最後一筆不是 ok
  last_not_ok_no_file    最後一筆不是 ok 且沒有檔（failed、pending_empty、quarantined…）→ 請求尚未完成
  file_without_manifest  有原始檔但 manifest 沒有紀錄（衍生產物與報告除外，見 spec.DERIVED_*）
  manifest_lines_unmapped manifest 列無法對應到檔名
  empty                  manifest 與檔案都是空的
  missing_manifest       必要資料夾（REQUIRED）沒有 manifest
另列（不算失敗）：derived_files（衍生產物）、same_name_multiple_formats（邏輯名稱數與實體檔數分開報告）、states（各狀態計數）。
名稱對應：紀錄有 name → 檔名；corp_actions → dataset__ticker；fm（主歷史）→ 用 qc_v3.expected() 的「檔名 ↔ 網址」對應。
輸出 <TS_DATA>/qc/restore_verify.json。用法：python verify_restore.py [manifest 相對路徑 …]（不給＝全部自動發現＋必要清單）"""
import gzip, hashlib, json, os, sys, collections
from concurrent.futures import ProcessPoolExecutor
BASE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, BASE)
import paths, spec
DATA = paths.DATA
EXTS = (".json.gz", ".json", ".csv.gz", ".csv", ".html")
SKIP_TOP = {"_restore", "_backup", "qc"}
REQUIRED = ["fm", "fm/market", "corp_actions", "tpex", "tpex_daily", "tpex_extra", "tpex_chips", "twse_dl",
            "fm_more", "fm_gap", "fm_daily", "universe"]
PROBLEMS = ("sha_mismatch", "read_error", "ok_without_sha", "ok_but_missing_file", "file_but_last_not_ok", "last_not_ok_no_file",
            "pending_invalid_or_expired", "file_without_manifest", "manifest_lines_unmapped", "empty", "missing_manifest",
            "official_pc_mismatch")
PENDING_MAX_DAYS = 21     # pending_empty 的證據最多保留這麼多天仍算「待查中」；逾期就是未完成（Codex 第 3 輪 #6）


def request_matches(name, q, url):
    """以解析後的網址參數嚴格核對請求身分（Codex 第 6 輪 #3）：名稱格式 <資料集>__D<日期> 或 <資料集>__<代號>__D<日期>；
    網址的 dataset、start_date 各恰一個且相等；名稱有代號 ⇔ 網址有恰一個相等的 data_id；end_date 若存在必須等於查詢日；不得有其他未知參數。"""
    import re as _re
    from urllib.parse import urlsplit, parse_qs
    mm = _re.fullmatch(r"([A-Za-z0-9]+)(?:__([^_]+(?:_[^_]+)*))?__D(\d{4}-\d{2}-\d{2})", name)
    if not mm or mm.group(3) != q:
        return False
    ds, did = mm.group(1), mm.group(2)
    qs = parse_qs(urlsplit(url).query, keep_blank_values=True)
    if any(len(v) != 1 for v in qs.values()) or set(qs) - {"dataset", "data_id", "start_date", "end_date"}:
        return False
    if qs.get("dataset") != [ds] or qs.get("start_date") != [q]:
        return False
    if (did is None) != ("data_id" not in qs) or (did is not None and qs["data_id"] != [did]):
        return False
    if "end_date" in qs and qs["end_date"] != [q]:
        return False
    return True


def pending_ok(fdir, r, name):
    """近期 0 列待查（Codex 第 4 輪 #5）：證據以相對路徑在本資料根目錄下解析；SHA-256＝紀錄；status 200 且 data 為空陣列；
    查詢日＝名稱中的日期且位於最近 10 個已收盤交易日（離線日曆）；自第一次待查起不超過 21 天。"""
    import datetime as _dt, re as _re
    ev = r.get("evidence") or ""
    if not ev or os.path.isabs(ev) or ".." in ev.replace("\\", "/").split("/"):
        return False
    p = os.path.realpath(os.path.join(fdir, ev))
    if os.path.commonpath([p, os.path.realpath(fdir)]) != os.path.realpath(fdir) or not os.path.exists(p):
        return False
    try:
        b = gzip.decompress(open(p, "rb").read()); js = json.loads(b)
        if hashlib.sha256(b).hexdigest() != r.get("sha256") or js.get("status") != 200 or js.get("data") != []:
            return False
        m = _re.search(r"__D(\d{4}-\d{2}-\d{2})$", name)
        if not m or r.get("query_date") != m.group(1) or r.get("name") != name:
            return False
        if not request_matches(name, m.group(1), r.get("url") or ""):
            return False
        import cal_util
        os.environ["TS_CAL_OFFLINE"] = "1"
        days = [d for d in cal_util.trading_days() if d <= cal_util.last_closed_day()]
        if m.group(1) not in days[-10:]:
            return False
        age = _dt.datetime.now(_dt.timezone.utc) - _dt.datetime.fromisoformat(r.get("first_pending_utc") or r["fetched_utc"])
        return _dt.timedelta(0) <= age <= _dt.timedelta(days=PENDING_MAX_DAYS)
    except Exception:
        return False


def sha_of(p):
    """檔案內容 SHA-256；.gz 先解壓（manifest 記的是原始回應）。"""
    b = open(p, "rb").read()
    return hashlib.sha256(gzip.decompress(b) if p.endswith(".gz") else b).hexdigest()


def sha_of_plain(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def job(a):
    name, p, want = a
    try:
        return name, p, sha_of(p) == want, None
    except Exception as e:
        return name, p, False, str(e)[:120]


def is_derived(stem):
    return stem in spec.DERIVED_NAMES or stem.startswith(spec.DERIVED_PREFIXES)


def files_dir(man_path):
    d = os.path.dirname(man_path)
    r = os.path.join(d, "raw")
    if os.path.basename(d) != "raw" and os.path.isdir(r) and not os.path.exists(os.path.join(r, "manifest.jsonl")):
        return r
    return d


def index_files(d):
    out = collections.defaultdict(list)
    for n in os.listdir(d):
        p = os.path.join(d, n)
        if not os.path.isfile(p) or n == "manifest.jsonl" or n.endswith((".part", ".log", ".txt", ".md")):
            continue
        for e in EXTS:
            if n.endswith(e):
                out[n[: -len(e)]].append(p); break
    return out


def fm_url_map():
    sys.path.insert(0, DATA)
    import qc_v3                                     # 從備份還原的 v3 檢查程式，定義 fm 主歷史的應抓清單
    exp, _ = qc_v3.expected()
    return {v[3]: k[:-5] for k, v in exp.items()}


def check(man_rel, pool):
    man = os.path.join(DATA, man_rel)
    owner = os.path.dirname(man_rel).replace("\\", "/")
    owner = owner[:-4] if owner.endswith("/raw") else owner
    urlmap = fm_url_map() if owner == "fm" else None
    last, unmapped, states = {}, 0, collections.Counter()
    for l in open(man, encoding="utf-8-sig"):
        l = l.strip()
        if not l:
            continue
        r = json.loads(l)
        if r.get("name"):
            k = r["name"]
        elif owner == "corp_actions":
            k = f"{r['dataset']}__{r['ticker']}"
        elif urlmap is not None:
            k = urlmap.get(r.get("url"))
            if k is None:
                unmapped += 1; continue
        else:
            unmapped += 1; continue
        last[k] = r
    for r in last.values():
        states[r.get("state") or ("ok" if r.get("ok") else "not_ok")] += 1
    fdir = files_dir(man)
    allf = index_files(fdir)
    derived = sorted(k for k in allf if is_derived(k) and k not in last)
    files = {k: v for k, v in allf.items() if k not in derived}
    ok_names = {k for k, r in last.items() if r.get("ok")}
    todo = [(k, p, last[k]["sha256"]) for k in ok_names if k in files and last[k].get("sha256") for p in files[k]]
    bad, err = [], []
    for name, p, good, e in pool.map(job, todo, chunksize=64):
        if not good:
            (err if e else bad).append([os.path.relpath(p, DATA), e] if e else os.path.relpath(p, DATA))
    R = {"manifest": man_rel, "files_dir": os.path.relpath(fdir, DATA), "names_in_manifest": len(last), "manifest_ok": len(ok_names),
         "logical_files": len(files), "physical_files": sum(len(v) for v in files.values()), "sha_checked": len(todo),
         "sha_match": len(todo) - len(bad) - len(err), "states": dict(states),
         "sha_mismatch": sorted(bad), "read_error": err,
         "ok_without_sha": sorted(k for k in ok_names if k in files and not last[k].get("sha256")),
         "ok_but_missing_file": sorted(ok_names - set(files)),
         "file_but_last_not_ok": sorted(k for k in files if k in last and not last[k].get("ok")),
         "pending_ok": sorted(k for k, r in last.items() if r.get("state") == "pending_empty" and k not in files and pending_ok(fdir, r, k)),
         "pending_invalid_or_expired": sorted(k for k, r in last.items() if r.get("state") == "pending_empty" and k not in files and not pending_ok(fdir, r, k)),
         "last_not_ok_no_file": sorted(k for k, r in last.items() if not r.get("ok") and k not in files and r.get("state") != "pending_empty"),
         "file_without_manifest": sorted(set(files) - set(last)), "manifest_lines_unmapped": unmapped,
         "empty": (not last and not files), "derived_files": derived,
         "same_name_multiple_formats": sorted(k for k, v in files.items() if len(v) > 1)}
    return R


def discover():
    found = []
    for root, dirs, fs in os.walk(DATA):
        rel = os.path.relpath(root, DATA).replace("\\", "/")
        if rel.split("/")[0] in SKIP_TOP:
            dirs[:] = []; continue
        dirs[:] = [d for d in dirs if d not in ("_quarantine", "_pending")]
        if "manifest.jsonl" in fs:
            found.append(os.path.join(rel, "manifest.jsonl") if rel != "." else "manifest.jsonl")
    return sorted(found)


def main():
    mans = sys.argv[1:] or discover()
    out = {}
    if not sys.argv[1:]:
        ms = [m.replace("\\", "/") for m in mans]   # Windows：discover() 回傳的路徑含反斜線，統一成 / 再比對（2026-11-17 電腦端實測）
        have = {m.rsplit("/", 1)[0][:-4] if m.rsplit("/", 1)[0].endswith("/raw") else m.rsplit("/", 1)[0] for m in ms}
        for req in REQUIRED:
            if req not in have:
                out[req] = {"missing_manifest": True}
                print(req, "必要資料夾沒有 manifest", flush=True)
    cur = os.path.join(DATA, "_restore", "CURRENT_TREE.txt")      # 證交所電腦端資料沒有 manifest：對照還原憑證逐檔核對
    if os.path.exists(cur):
        rid = open(cur).read().strip()
        cert = json.load(open(os.path.join(DATA, "_restore", f"tree_{rid}", "RESTORE_CERT.json"), encoding="utf-8"))
        offi = {k: v for k, v in cert["files"].items() if k.startswith("twse_pc/")}
        bad = sorted(k for k, (sz, sh) in offi.items() if not os.path.exists(os.path.join(DATA, k)) or sha_of_plain(os.path.join(DATA, k)) != sh)
        out["twse_pc（對照還原憑證）"] = {"restore_id": rid, "files": len(offi), "official_pc_mismatch": bad}
        print("twse_pc", len(offi), "檔，不符", len(bad), flush=True)
    elif not sys.argv[1:]:
        out["twse_pc（對照還原憑證）"] = {"official_pc_mismatch": ["沒有還原憑證，無法核對"]}
    with ProcessPoolExecutor() as pool:
        for m in mans:
            try:
                R = check(m, pool)
            except Exception as e:
                R = {"read_error": [[m, str(e)[:200]]]}
            out[m] = R
            print(m, json.dumps({k: (len(v) if isinstance(v, list) else v) for k, v in R.items() if k not in ("manifest",)}, ensure_ascii=False), flush=True)
    os.makedirs(os.path.join(DATA, "qc"), exist_ok=True)
    tmp = os.path.join(DATA, "qc", "restore_verify.json.part")
    json.dump(out, open(tmp, "w", encoding="utf-8"), ensure_ascii=False, indent=1); os.replace(tmp, tmp[:-5])
    bad = {k: [p for p in PROBLEMS if R.get(p)] for k, R in out.items()}
    bad = {k: v for k, v in bad.items() if v}
    if bad:
        print("未通過：", json.dumps(bad, ensure_ascii=False), flush=True)
        sys.exit(1)
    print("全部通過", flush=True)


if __name__ == "__main__":
    main()
