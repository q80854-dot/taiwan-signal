"""FinMind 補抓資料完整性 QC（2026-11-16 建立；2026-11-17 依 Codex 第 2 輪 R04 重寫）。只讀不改、無副作用（只 import spec，不 import 抓取程式）。
用法：python fm_completeness_qc.py fm_more|fm_gap
應有清單（分母）全部來自 spec.FINMIND[群組]：主檔、逐日（起始日～END_HISTORY 的每個交易日）、逐檔（母體快照的每個代號）。
每個應有請求給一個終態：
  validated        檔案＋manifest ok＋SHA-256＋內容驗證通過，且有資料
  empty_unresolved 同上但 0 列（原樣保存；不等於確認無資料；除非列在 <群組>/confirmed_no_data.json，含理由與證據）
  empty_confirmed  0 列且列在 confirmed_no_data.json
  missing          沒有檔案（含 manifest 最後一筆 failed／pending_empty／quarantined）
  invalid          有檔但 manifest 不是 ok、SHA-256 不符或內容驗證失敗
另列：有檔但不在應有清單（extra）、有檔沒 manifest、各資料集的逐年列數與首末有資料日。
通過條件（否則非零結束碼）：無 missing、無 invalid、無 extra 未說明、母體快照存在；empty_unresolved 不擋 A 階段，但在報告中逐筆列出，
  並分「資料集首個有資料日之前」（可能尚未開始）與「之後」（必須在 B 階段逐日說明原因）。"""
import os, sys, json, gzip, hashlib, collections
BASE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, BASE)
os.environ["TS_CAL_OFFLINE"] = "1"                 # QC 不連網、不改日曆快取（只讀）
import paths, spec, cal_util, store
DATA = paths.DATA
G = sys.argv[1]; SP = spec.FINMIND[G]
D = os.path.join(DATA, G); RAW = os.path.join(D, "raw")
man = store.Manifest(os.path.join(D, "manifest.jsonl"))
TD = [d for d in cal_util.trading_days() if "2008-01-02" <= d <= spec.END_HISTORY]
conf_p = os.path.join(D, "confirmed_no_data.json")
CONF = {}
if os.path.exists(conf_p):        # 格式：{名稱: {"reason":…, "evidence":…, "approved_by":…, "approved_at":…}}，四欄缺一即不採用
    for k, v in json.load(open(conf_p, encoding="utf-8")).items():
        if isinstance(v, dict) and all(str(v.get(f) or "").strip() for f in ("reason", "evidence", "approved_by", "approved_at")):
            CONF[k] = v
        else:
            print("confirmed_no_data 項目缺理由／證據／核准，不採用：", k)

expected = []        # (資料集鍵, 名稱, 驗證用日期或 None)
for name, ds, did, q in SP["master"]:
    expected.append((name, name, None))
for ds, did, start in SP["by_date"]:
    for d in TD:
        if d >= start:
            expected.append((spec.by_date_key(ds, did), spec.by_date_name(ds, did, d), d))
uid = None
if SP["by_id"]:
    cur = os.path.join(DATA, "universe", "CURRENT.txt")
    if not os.path.exists(cur):
        print("失敗：沒有母體快照（universe/CURRENT.txt），逐檔資料沒有分母"); sys.exit(1)
    runs = sorted(os.listdir(os.path.join(D, "runs"))) if os.path.isdir(os.path.join(D, "runs")) else []
    uid = os.environ.get("TS_UNIVERSE") or (json.loads(open(os.path.join(D, "runs", runs[-1]), encoding="utf-8").readline()).get("universe_id") if runs else None)
    if not uid:
        print("失敗：找不到本次抓取工作使用的母體快照 ID（runs/），不能用其他快照當分母"); sys.exit(1)
    tick = sorted(json.load(open(os.path.join(DATA, "universe", f"universe_{uid}.json"), encoding="utf-8"))["tickers"])
    for ds in SP["by_id"]:
        for c in tick:
            expected.append((ds, f"{ds}__{c}", None))

out = collections.OrderedDict(); exp_names = set()
for key, name, want in expected:
    exp_names.add(name)
    R = out.setdefault(key, {"expected": 0, "states": collections.Counter(), "rows": 0, "rows_by_year": collections.Counter(),
                             "missing": [], "invalid": [], "empty": [], "nonempty_days": []})
    R["expected"] += 1
    cands = [q for q in (os.path.join(RAW, name + ".json.gz"), os.path.join(RAW, name + ".json")) if os.path.exists(q)]
    rec = man.last.get(name)
    if not cands:
        R["states"]["missing"] += 1; R["missing"].append([name, (rec or {}).get("state"), (rec or {}).get("msg")]); continue
    why = None
    if not rec or not rec.get("ok"):
        why = "manifest 最後一筆不是 ok"
    else:
        for q in cands:                                    # 同名各種格式都要驗
            body = store.read_bytes(q)
            if hashlib.sha256(body).hexdigest() != rec.get("sha256"):
                why = f"SHA-256 不符（{os.path.basename(q)}）"; break
            kind_id = name.split("__", 1)[1] if key in SP["by_id"] else None
            why = store.finmind_validator(want, kind_id, ("2008-01-01", spec.END_HISTORY) if kind_id else None,
                                          require_date=not any(name == m[0] for m in SP["master"]))(body)
            if why:
                break
    if why:
        R["states"]["invalid"] += 1; R["invalid"].append([name, why]); continue
    rows = json.loads(body)["data"]
    if rows:
        R["states"]["validated"] += 1; R["rows"] += len(rows)
        for r in rows:
            R["rows_by_year"][str(r.get("date"))[:4]] += 1
        if want:
            R["nonempty_days"].append(want)
    else:
        st = "empty_confirmed" if name in CONF else "empty_unresolved"
        R["states"][st] += 1
        if st == "empty_unresolved":
            R["empty"].append(want or name)

present = {n[:-8] if n.endswith(".json.gz") else n[:-5] for n in os.listdir(RAW) if n.endswith((".json.gz", ".json"))} if os.path.isdir(RAW) else set()
extra = sorted(n for n in present - exp_names if not (n in spec.DERIVED_NAMES or n.startswith(spec.DERIVED_PREFIXES)))
no_man = sorted(n for n in present if n not in man.last and not (n in spec.DERIVED_NAMES or n.startswith(spec.DERIVED_PREFIXES)))
fail = False
report = {"spec_version": spec.SPEC_VERSION, "group": G, "universe_id": uid, "calendar": cal_util.snapshot_id(), "extra_files": extra, "files_without_manifest": no_man, "datasets": {}}
for key, R in out.items():
    ne = sorted(R.pop("nonempty_days"))
    first = ne[0] if ne else None
    emp = R.pop("empty")
    R["first_nonempty"] = first; R["last_nonempty"] = ne[-1] if ne else None
    R["empty_before_first"] = sorted(e for e in emp if first and e < first)
    R["empty_after_first"] = sorted(e for e in emp if not first or e >= first)
    R["states"] = dict(R["states"]); R["rows_by_year"] = dict(sorted(R["rows_by_year"].items()))
    report["datasets"][key] = R
    if R["missing"] or R["invalid"]:
        fail = True
    print(key, json.dumps({k: (len(v) if isinstance(v, list) else v) for k, v in R.items() if k != "rows_by_year"}, ensure_ascii=False), flush=True)
if extra or no_man:
    fail = True
print("不在應有清單的檔案", len(extra), "；沒有 manifest 的檔案", len(no_man), flush=True)
tmp = os.path.join(D, "completeness_qc.json.part")
json.dump(report, open(tmp, "w", encoding="utf-8"), ensure_ascii=False, indent=1); os.replace(tmp, tmp[:-5])
print("未通過" if fail else "通過（empty_unresolved 另列，B 階段須逐日說明）", flush=True)
sys.exit(1 if fail else 0)
