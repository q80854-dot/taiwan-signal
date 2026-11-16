"""補抓資料完整性檢查（2026-11-16）。用法：python -I fm_completeness_qc.py fm_more|fm_gap
對每個資料集：
  - 應有檔（逐日：起始日～END 每個交易日；逐檔：每個代號）vs 實有檔；manifest 每個名稱「最後一次」結果（失敗未補者列出）。
  - 重新打開每個檔：status=200、逐日檔每列 date＝檔名日期、逐檔檔每列代號＝檔名代號且日期在範圍內。
  - 重複列（完全相同）、逐年列數、空檔日：分「首次有資料以前」（資料集尚未開始）與「之後」（需解釋）。
只讀不改；結果寫 <dir>/completeness_qc.json。2026-11-16 雲端結果見交接說明第 5 節，補抓後數字應一致。"""
import os, sys, json, gzip, collections, hashlib
BASE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, BASE)
import paths
DATA = paths.DATA                           # 資料根目錄（環境變數 TS_DATA），不寫進程式庫
import cal_util
import fm_more, fm_gap                       # 應抓清單（獨立規格）來自抓取程式的資料集定義，不從實有檔案推導（Codex 審查 B11）
SPEC_DATE = {ds: "2008-01-02" for ds in fm_more.BY_DATE}
SPEC_DATE.update({(f"{ds}__{did}" if did else ds): start for ds, did, start in fm_gap.BY_DATE})
SPEC_ID = set(fm_more.BY_ID)
D = os.path.join(DATA, sys.argv[1]); RAW = os.path.join(D, "raw"); END = "2026-11-13"
TD = [d for d in cal_util.trading_days() if "2008-01-02" <= d <= END]; TDS = set(TD)
last = {}
for l in open(os.path.join(D, "manifest.jsonl"), encoding="utf-8"):
    r = json.loads(l); last[r["name"]] = r
files = {f[:-8] for f in os.listdir(RAW) if f.endswith(".json.gz")}
groups = collections.defaultdict(list)
for n in files | set(last):
    parts = n.split("__")
    if parts[-1].startswith("D") and len(parts[-1]) == 11:
        groups[("by_date", "__".join(parts[:-1]))].append(n)
    elif parts[-1] == "ALL" or n.endswith("__TXO"):
        groups[("master", n)].append(n)
    else:
        groups[("by_id", parts[0])].append(n)
uni = os.path.join(DATA, "fm_more", "universe.json")
EXP_IDS = set(json.load(open(uni, encoding="utf-8"))["tickers"]) if os.path.exists(uni) else None
MINE = {"fm_more": set(fm_more.BY_DATE) | SPEC_ID, "fm_gap": {k for k in SPEC_DATE if k.split("__")[0] not in fm_more.BY_DATE}}.get(sys.argv[1], set())
for k in MINE:                                # 規格有、但一個檔案都沒有的資料集也要列出
    kind = "by_id" if k in SPEC_ID else "by_date"
    groups.setdefault((kind, k), [])
out = {}
for (kind, key), names in sorted(groups.items()):
    R = {"kind": kind, "files": 0, "manifest_last_fail": [], "missing_file": [], "bad_status": [], "bad_rows": 0, "bad_examples": [],
         "rows": 0, "dup_rows": 0, "rows_by_year": collections.Counter(), "empty": []}
    for n in sorted(names):
        m = last.get(n)
        if m and not m.get("ok"):
            R["manifest_last_fail"].append([n, m.get("msg")])
        p = os.path.join(RAW, n + ".json.gz")
        if not os.path.exists(p):
            R["missing_file"].append(n); continue
        R["files"] += 1
        js = json.load(gzip.open(p)); rows = js.get("data") or []
        if js.get("status") != 200:
            R["bad_status"].append(n)
        if m and m.get("rows") is not None and m["rows"] != len(rows):
            R["bad_examples"].append([n, f"manifest rows {m['rows']} != {len(rows)}"])
        R["rows"] += len(rows)
        seen = set(); dup = 0
        for r in rows:
            h = hashlib.md5(json.dumps(r, sort_keys=True).encode()).digest()
            dup += h in seen; seen.add(h)
            R["rows_by_year"][str(r.get("date"))[:4]] += 1
        R["dup_rows"] += dup
        if kind == "by_date":
            want = n.split("__")[-1][1:]
            bad = [r.get("date") for r in rows if str(r.get("date"))[:10] != want]
            if bad:
                R["bad_rows"] += len(bad); R["bad_examples"].append([n, bad[0]])
            if not rows:
                R["empty"].append(want)
        elif kind == "by_id":
            c = n.split("__", 1)[1]
            for r in rows:
                dd = str(r.get("date"))[:10]
                sid = r.get("stock_id", r.get("data_id"))
                if (sid is not None and str(sid) != c) or not ("2008-01-01" <= dd <= END):
                    R["bad_rows"] += 1
                    if len(R["bad_examples"]) < 5: R["bad_examples"].append([n, dd, sid])
            if not rows:
                R["empty"].append(c)
    if kind == "by_date":
        have = sorted(n.split("__")[-1][1:] for n in names if os.path.exists(os.path.join(RAW, n + ".json.gz")))
        start = SPEC_DATE.get(key)
        if start is None:
            R["not_in_spec"] = True; start = have[0] if have else None
        R["expected_days"] = len([d for d in TD if start and d >= start])
        R["missing_days"] = [d for d in TD if start and d >= start and d not in set(have)]
        ne = sorted(set(have) - set(R["empty"]))
        R["first_nonempty"] = ne[0] if ne else None; R["last_nonempty"] = ne[-1] if ne else None
        R["empty_before_first"] = sum(1 for d in R["empty"] if ne and d < ne[0])
        R["empty_after_first"] = sorted(d for d in R["empty"] if ne and d > ne[0])
        R["non_trading_day_files"] = [d for d in have if d not in TDS]
        del R["empty"]
    elif kind == "by_id":
        R["empty_ids"] = len(R["empty"]); R["empty"] = R["empty"][:20]
        got = {n.split("__", 1)[1] for n in names if os.path.exists(os.path.join(RAW, n + ".json.gz"))}
        if EXP_IDS is None:
            R["expected_ids"] = "未知：缺 fm_more/universe.json"
        else:
            R["expected_ids"] = len(EXP_IDS); R["missing_ids"] = sorted(EXP_IDS - got); R["extra_ids"] = sorted(got - EXP_IDS)
    R["rows_by_year"] = dict(sorted(R["rows_by_year"].items()))
    out[key] = R
json.dump(out, open(os.path.join(D, "completeness_qc.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
for k, R in out.items():
    s = {x: (len(v) if isinstance(v, list) else v) for x, v in R.items() if x not in ("rows_by_year",)}
    print(k, json.dumps(s, ensure_ascii=False))
