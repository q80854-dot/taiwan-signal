"""櫃買官方逐日資料完整性 QC（2026-11-17，Codex 第 3 輪 #7）。只讀、無副作用（日曆離線）。
用法：python tpex_completeness_qc.py [截止日，預設＝離線日曆的最新已收盤交易日（與抓取程式相同）]
截止日之後的檔案另列 after_end（不算多餘檔）。
分母：spec.TPEX 各類（tpex_extra：fix／odd／block；tpex_chips：insti／margin／sbl）與 tpex_daily（otc，2008-01-02 起）
      從起始日到截止日的每個交易日。終態同 fm_completeness_qc：validated／layout_review（新版面，待審，不算可用）／
      empty_unresolved／missing／invalid（manifest 非 ok、SHA-256 不符、或依 tpex_fetch.check 重新驗證失敗）。
通過條件：無 missing、無 invalid、無 layout_review、無多餘或無 manifest 的檔；否則非零結束碼。"""
import os, sys, json, hashlib, collections
os.environ["TS_CAL_OFFLINE"] = "1"
BASE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, BASE)
import paths, spec, cal_util, store, tpex_fetch
DATA = paths.DATA
END = sys.argv[1] if len(sys.argv) > 1 else cal_util.last_closed_day()
TD = [d for d in cal_util.trading_days() if "2008-01-02" <= d <= END]
GROUPS = {"tpex_extra": spec.TPEX["tpex_extra"], "tpex_chips": spec.TPEX["tpex_chips"], "tpex_daily": {"otc": "2008-01-02"}}
fail = False; report = {"spec_version": spec.SPEC_VERSION, "end": END, "calendar": cal_util.snapshot_id(), "groups": {}}
for g, kinds in GROUPS.items():
    raw = os.path.join(DATA, g, "raw"); man = store.Manifest(os.path.join(DATA, g, "manifest.jsonl"))
    exp = set(); G = {}
    for k, start in kinds.items():
        R = {"expected": 0, "states": collections.Counter(), "missing": [], "invalid": [], "layout_review": [],
             "empty_dates": [], "first_nonempty": None, "rows": 0}
        for d in TD:
            if d < start:
                continue
            name = f"{k}_{d}"; exp.add(name); R["expected"] += 1
            cands = [p for p in (os.path.join(raw, name + ".json.gz"), os.path.join(raw, name + ".json")) if os.path.exists(p)]
            rec = man.last.get(name)
            if not cands:
                R["states"]["missing"] += 1; R["missing"].append([d, (rec or {}).get("state"), (rec or {}).get("msg")]); continue
            why, info = None, {}
            for p in cands:
                body = store.read_bytes(p)
                if not rec or not rec.get("ok") or hashlib.sha256(body).hexdigest() != rec.get("sha256"):
                    why = "manifest 非 ok 或 SHA-256 不符"; break
                why, info = tpex_fetch.check(k, d, body)
                if why:
                    break
            if why:
                R["states"]["invalid"] += 1; R["invalid"].append([d, why]); continue
            if not info.get("rows"):
                R["states"]["empty_unresolved"] += 1; R["empty_dates"].append(d)
            elif info.get("layout_new"):
                R["states"]["layout_review"] += 1; R["layout_review"].append([d, info.get("nfields")])
            else:
                R["states"]["validated"] += 1; R["rows"] += info["rows"]
                R["first_nonempty"] = R["first_nonempty"] or d
        R["empty_before_first"] = [d for d in R["empty_dates"] if R["first_nonempty"] and d < R["first_nonempty"]]
        R["empty_after_first"] = [d for d in R["empty_dates"] if not R["first_nonempty"] or d >= R["first_nonempty"]]
        del R["empty_dates"]; R["states"] = dict(R["states"])
        if R["missing"] or R["invalid"] or R["layout_review"]:
            fail = True
        G[k] = R
        print(g, k, json.dumps({x: (len(v) if isinstance(v, list) else v) for x, v in R.items()}, ensure_ascii=False), flush=True)
    present = {n[:-8] if n.endswith(".json.gz") else n[:-5] for n in os.listdir(raw) if n.endswith((".json.gz", ".json"))} if os.path.isdir(raw) else set()
    import re as _re
    rest = [n for n in present - exp if not (n.startswith("delist_") or n in spec.DERIVED_NAMES or n.startswith(spec.DERIVED_PREFIXES))]
    after = sorted(n for n in rest if (_m := _re.search(r"_(\d{4}-\d{2}-\d{2})$", n)) and _m.group(1) > END)
    extra = sorted(set(rest) - set(after))
    G["_extra_files"] = extra; G["_after_end"] = len(after)
    if extra:
        fail = True
    report["groups"][g] = G
os.makedirs(os.path.join(DATA, "qc"), exist_ok=True)
tmp = os.path.join(DATA, "qc", "tpex_completeness_qc.json.part")
json.dump(report, open(tmp, "w", encoding="utf-8"), ensure_ascii=False, indent=1); os.replace(tmp, tmp[:-5])
print("未通過" if fail else "通過（empty_unresolved 另列，B 階段須逐日說明）", flush=True)
sys.exit(1 if fail else 0)
