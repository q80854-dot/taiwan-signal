"""F26-P2 evidence_tier 離線測試（docs/research/F26_P2_RULES_20261118.md §11；第 2 版依 Codex 程式審查第 1 輪補強）。
以暫存資料夾構造 A2、F6、ISIN、停牌原始檔與交易日曆；不讀真實資料、不連網。
用法：python tests/evidence_tier_check.py"""
import os, sys, csv, gzip, json, hashlib, tempfile, shutil, collections
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, HERE)
import evidence_tier as E

FAILS = []
def check(c, label):
    print(("PASS " if c else "FAIL ") + label); (None if c else FAILS.append(label))


def sha(p):
    return hashlib.sha256(open(p, "rb").read()).hexdigest()


CAL = ["2011-09-30", "2011-10-03", "2011-10-04", "2011-10-05", "2026-11-11", "2026-11-12", "2026-11-13"]
A2B = E.A2_BUILD


def wgz_csv(p, header, rows):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with gzip.open(p, "wt", encoding="utf-8", newline="") as f:
        w = csv.writer(f); w.writerow(header); w.writerows(rows)


def wgz_jsonl(p, objs):
    with gzip.open(p, "wt", encoding="utf-8") as f:
        for o in objs:
            f.write(json.dumps(o, ensure_ascii=False) + "\n")


def paths_of(D):
    a2 = os.path.join(D, "derived", "security_master", A2B); f6 = os.path.join(D, "derived", "price_check", E.F6_BUILD)
    m = {"a2/" + n: os.path.join(a2, n) for n in ("MANIFEST.json", "daily_view.csv.gz", "quote_observation.csv.gz",
                                                  "observation_segments.jsonl.gz", "events.jsonl.gz", "halt_coverage.jsonl.gz")}
    m.update({"f6/" + n: os.path.join(f6, n) for n in ("MANIFEST.json", "official_read_status.csv.gz", "official_price_panel.csv.gz")})
    m["isin_classification.csv.gz"] = os.path.join(D, "derived", "isin_classify", E.ISIN_BUILD, "isin_classification.csv.gz")
    return m


def setup(variant=None):
    D = tempfile.mkdtemp(prefix="etdata_")
    a2 = os.path.join(D, "derived", "security_master", A2B); os.makedirs(a2)
    f6 = os.path.join(D, "derived", "price_check", E.F6_BUILD); os.makedirs(f6)
    # 區段：(segment_id, code, first, last)
    segs = [("twse:1101:obs1", "1101", "2011-09-30", "2026-11-13"),
            ("twse:1102:obs1", "1102", "2011-09-30", "2026-11-13"),
            ("twse:1103:obs1", "1103", "2011-09-30", "2026-11-13"),
            ("twse:1104:obs1", "1104", "2011-10-03", "2011-10-04"),
            ("twse:1105:obs1", "1105", "2011-10-03", "2011-10-04"),
            ("twse:1107:obs1", "1107", "2011-10-03", "2011-10-05"),
            ("twse:1108:obs1", "1108", "2011-10-03", "2011-10-04"),
            ("twse:1109:obs1", "1109", "2011-09-30", "2011-10-03"),
            ("twse:1109:obs2", "1109", "2026-11-11", "2026-11-13"),
            ("twse:1110:obs1", "1110", "2011-10-03", "2011-10-04"),
            ("twse:1112:obs1", "1112", "2011-10-03", "2011-10-04"), ("twse:1112:obs2", "1112", "2011-10-03", "2011-10-04"),
            ("twse:1113:obs1", "1113", "2011-10-03", "2011-10-04"), ("twse:1113:obs2", "1113", "2011-10-04", "2011-10-04"),
            ("twse:1114:obs1", "1114", "2011-09-30", "2026-11-12"),
            ("twse:0050:obs1", "0050", "2011-09-30", "2026-11-13"),
            ("twse:1115:obs1", "1115", "2011-09-30", "2026-11-13"),
            ("twse:1116:obs1", "1116", "2011-09-30", "2026-11-13"),   # 2026-11-14 官方終止（last_seen 與快照日之間）
            ("twse:1117:obs1", "1117", "2011-09-30", "2026-11-13"),   # 代號變更 + 快照旗標非 ok → link_broken 優先
            ("twse:1118:obs1", "1118", "2011-09-30", "2011-10-05"),   # 官方終止 2011-10-04 但仍在表內
            ("twse:1119:obs1", "1119", "2011-09-30", "2026-11-13"),   # 轉出至上櫃（代理日 2026-11-11）
            ("twse:1120:obs1", "1120", "2011-10-03", "2026-11-13"),   # 自上櫃轉入（代理日＝本區段起點）
            ("twse:1121:obs1", "1121", "2011-09-30", "2026-11-13"),   # 市場未定的 link_conflict 終止
            ("twse:1122:obs1", "1122", "2011-09-30", "2026-11-13"),   # 帶日期的轉出恰在 first_seen（代理日在快照日後）
            ("twse:1123:obs1", "1123", "2011-09-30", "2026-11-13"),   # market=twse 的 link_conflict 終止 → 不納入
            ("twse:1124:obs1", "1124", "2011-10-03", "2026-11-13"),   # 帶日期轉入恰在起點 → 仍算衝突
            ("twse:1125:obs1", "1125", "2011-09-30", "2026-11-13")]   # link_conflict 命中但無 ISIN 快照 → 不計失連
    seg_objs = [{"segment_id": s, "market": "twse", "code": c, "first_seen": a, "last_seen": b, "long_absence_alerts": []} for s, c, a, b in segs]
    seg_objs += [{"segment_id": "tpex:1119:obs1", "market": "tpex", "code": "1119", "first_seen": "2026-11-11", "last_seen": "2026-11-13", "long_absence_alerts": []},
                 {"segment_id": "tpex:1120:obs1", "market": "tpex", "code": "1120", "first_seen": "2008-01-02", "last_seen": "2011-09-30", "long_absence_alerts": []},
                 {"segment_id": "tpex:1122:obs1", "market": "tpex", "code": "1122", "first_seen": "2026-11-20", "last_seen": "2026-11-25", "long_absence_alerts": []},
                 {"segment_id": "tpex:1124:obs1", "market": "tpex", "code": "1124", "first_seen": "2008-01-02", "last_seen": "2011-09-30", "long_absence_alerts": []}]
    if variant == "dv_fk":
        seg_objs[0]["code"] = "9999"
    wgz_jsonl(os.path.join(a2, "observation_segments.jsonl.gz"), seg_objs)
    names = {"1101": "台泥", "1102": "某公司乙", "1103": "某公司", "1104": "", "1105": "國喬特", "1107": "停牌股", "1108": "下市股", "1109": "重用股",
             "1110": "價重複", "1111": "無區段", "0052": "無區段ETF", "1112": "雙段", "1113": "多段t", "1114": "原因不明", "0050": "元大台灣50", "1115": "台積",
             "1116": "快照前終止", "1117": "變更待確認", "1118": "表內終止", "1119": "轉上櫃", "1120": "轉上市", "1121": "衝突終止", "1122": "帶日轉出", "1123": "已知市場衝突", "1124": "帶日轉入", "1125": "無快照衝突"}
    dv, qo = [], []
    halt = {("twse:1107:obs1", "2011-10-04"): "halt_event_on_date", ("twse:1110:obs1", "2011-10-03"): "halted_full_day_confirmed",
            ("twse:1105:obs1", "2011-10-03"): "halt_end_unknown", ("twse:1113:obs2", "2011-10-04"): "halt_event_on_date"}
    if variant == "bad_halt":
        halt[("twse:1101:obs1", "2011-10-03")] = "halt_maybe"
    conflict = {("twse:1102:obs1", "2011-10-04"): "identity_link_unconfirmed"}
    exr_override = {("twse:1102:obs1", "2011-10-03"): "HALT_COVERAGE_UNKNOWN"}   # 型別已知 → S2 可為 1
    for s, c, a, b in segs:
        for d in CAL:
            if a <= d <= b:
                exr = exr_override.get((s, d), "HALT_COVERAGE_UNKNOWN;TYPE_UNKNOWN_ON_DATE")
                dv.append([d, "twse", c, s, "1", "none", "volume_positive", halt.get((s, d), "coverage_unknown"), "", conflict.get((s, d), ""), "unknown", exr, "0"])
    dv.append(["2011-10-05", "twse", "1108", "twse:1108:obs1", "0", "official_terminated", "n/a", "coverage_unknown", "", "", "unknown", "", "0"])
    dv.append(["2011-10-03", "tpex", "1120", "tpex:1120:obs1", "1", "none", "volume_positive", "weird_tpex_value", "", "", "unknown", "", "0"])  # 上櫃列不檢
    qd = collections.defaultdict(set)
    for r in dv:
        if r[4] == "1" and r[1] == "twse":
            qd[(r[0], r[2])].add(1)
    for (d, c) in sorted(qd):
        qo.append([d, "twse", c, names.get(c, ""), "positive", "positive", f"twse_pc\\pit_raw\\mi_{d}.json", "h" * 64, "t"])
    for d in ("2011-10-03",):
        qo.append([d, "twse", "1111", names["1111"], "positive", "positive", "x", "h" * 64, "t"])
        qo.append([d, "twse", "0052", names["0052"], "positive", "positive", "x", "h" * 64, "t"])
    if variant == "dup_dv":
        dv.append(dv[0])
    if variant == "empty_day":
        dv = [r for r in dv if r[0] != "2026-11-11"]
    wgz_csv(os.path.join(a2, "daily_view.csv.gz"), ["date", "market", "code", "segment_id", "in_table", "termination_evidence", "trade_evidence",
                                                     "halt_status", "halt_event_ids", "conflict_flags", "security_type_on_date", "excluded_reasons", "possible_trade_day"], dv)
    wgz_csv(os.path.join(a2, "quote_observation.csv.gz"), ["date", "market", "code", "name_on_date", "volume_state", "close_state", "source_file", "source_sha256", "table_title"], qo)
    ev = [{"type": "termination", "market": "twse", "evidence_level": "OFFICIAL", "segment_id": "twse:1108:obs1", "link": "after_last_seen", "code": "1108", "effective_date": "2011-10-05", "event_id": "E1"},
          {"type": "termination", "market": "twse", "evidence_level": "OFFICIAL", "segment_id": "twse:1109:obs1", "link": "after_last_seen", "code": "1109", "effective_date": "2011-10-04", "event_id": "E2"},
          {"type": "termination", "market": "twse", "evidence_level": "OFFICIAL", "segment_id": None, "link": "no_segment", "code": "1114", "effective_date": "2011-10-04", "event_id": "E3"},
          {"type": "code_change", "market": "twse", "code": "1103", "effective_date": "2015-01-05", "event_id": "E4"},
          {"type": "termination", "market": "twse", "evidence_level": "OFFICIAL", "segment_id": "twse:1116:obs1", "link": "after_last_seen", "code": "1116", "effective_date": "2026-11-14", "event_id": "E5"},
          {"type": "code_change", "market": "twse", "code": "1117", "effective_date": "2016-01-05", "event_id": "E6"},
          {"type": "termination", "market": "twse", "evidence_level": "OFFICIAL", "segment_id": "twse:1118:obs1", "link": "in_segment", "code": "1118", "effective_date": "2011-10-04", "event_id": "E7"},
          {"type": "transfer_candidate", "evidence_level": "CANDIDATE", "code": "1119", "from_segment": "twse:1119:obs1", "to_segment": "tpex:1119:obs1", "gap": None, "event_id": "E8"},
          {"type": "transfer_candidate", "evidence_level": "CANDIDATE", "code": "1120", "from_segment": "tpex:1120:obs1", "to_segment": "twse:1120:obs1", "gap": None, "event_id": "E9"},
          {"type": "identity_candidate", "evidence_level": "CANDIDATE", "code": "1120", "reason": "cross_market_sequential", "segments": ["tpex:1120:obs1", "twse:1120:obs1"], "event_id": "E10"},
          {"type": "termination", "market": None, "evidence_level": "OFFICIAL", "segment_id": None, "link": "link_conflict", "code": "1121", "effective_date": "2015-03-02", "event_id": "E11"},
          {"type": "halt", "market": "twse", "segment_id": None, "link": "no_segment", "code": "9998", "event_id": "E12"},
          {"type": "termination", "market": None, "evidence_level": "VENDOR", "segment_id": "twse:1114:obs1", "link": "after_last_seen|market_inferred", "code": "1114", "effective_date": "2026-11-13", "event_id": "E13"},
          {"type": "termination", "market": None, "evidence_level": "OFFICIAL", "segment_id": None, "link": "link_conflict", "code": "1120", "effective_date": "2026-12-01", "event_id": "E14"},
          {"type": "transfer_candidate", "evidence_level": "CANDIDATE", "code": "1122", "from_segment": "twse:1122:obs1", "to_segment": "tpex:1122:obs1", "effective_date": "2011-09-30", "event_id": "E15"},
          {"type": "termination", "market": "twse", "evidence_level": "OFFICIAL", "segment_id": None, "link": "link_conflict", "code": "1123", "effective_date": "2015-03-02", "event_id": "E16"},
          {"type": "transfer_candidate", "evidence_level": "CANDIDATE", "code": "1124", "from_segment": "tpex:1124:obs1", "to_segment": "twse:1124:obs1", "effective_date": "2011-10-03", "event_id": "E17"},
          {"type": "termination", "market": None, "evidence_level": "OFFICIAL", "segment_id": None, "link": "link_conflict", "code": "1125", "effective_date": "2015-03-02", "event_id": "E18"}]
    if variant == "no_official":
        ev = [dict(e, evidence_level="VENDOR") if e["type"] == "termination" else e for e in ev]
    if variant == "halt_seg_dangling":
        ev[11]["segment_id"] = "twse:9998:obs1"
    if variant == "ev_noid":
        del ev[0]["event_id"]
    if variant == "ev_dangling":
        ev[7]["to_segment"] = "tpex:1119:obs9"
    if variant == "ev_linked_noseg":
        ev[6]["segment_id"] = None
    wgz_jsonl(os.path.join(a2, "events.jsonl.gz"), ev)
    wgz_jsonl(os.path.join(a2, "halt_coverage.jsonl.gz"), [{"market": "twse", "year": y, "coverage": "none" if y < 2011 else "partial_or_unverified"} for y in range(2008, 2027)])
    # 停牌原始檔
    hraw = os.path.join(D, "twse_pc", "twse_raw"); os.makedirs(hraw)
    inputs = []
    for y in E.HALT_YEARS:
        p = os.path.join(hraw, f"halt_{y}.json")
        body = json.dumps({"stat": "OK", "data": []})
        if variant == "halt_parse" and y == 2025:
            body = "{bad json"
        if variant == "halt_parse" and y == 2024:
            body = "null"
        open(p, "w").write(body)
        h = sha(p) if y != 2026 else "0" * 64   # 2026：A2 記錄的雜湊不同 → halt_source_ok=0
        inputs.append([f"twse_pc\\twse_raw\\halt_{y}.json", h])
    # 交易日曆快取
    os.makedirs(os.path.join(D, "cal"))
    calp = os.path.join(D, "cal", "trading_dates.json")
    json.dump({"fetched_utc": "x", "dates": CAL}, open(calp, "w"))
    cal_short = sha(calp)[:12]
    json.dump({"params": {"calendar": cal_short}, "inputs": inputs}, open(os.path.join(a2, "MANIFEST.json"), "w"))
    # F6
    st = [[d, "twse", "ok", "ok", "absent", "", "", "", "", "match"] for d in CAL if d != "2011-10-05"]
    st = [r if r[0] != "2026-11-12" else [r[0], "twse", "parse_error:X", "parse_error:X", "absent", "", "", "", "", ""] for r in st]
    wgz_csv(os.path.join(f6, "official_read_status.csv.gz"), ["date", "market", "status", "status_json", "status_gz", "used_file", "sha_json", "sha_gz", "a2_sha", "sha_state"], st)
    pan = []
    for r in dv:
        if r[4] == "1" and r[1] == "twse":
            pan.append([r[0], "twse", r[2], "0" if (r[0], r[2]) == ("2011-10-04", "1103") else "1"])
    pan.append(["2011-10-04", "twse", "1110", "1"])   # 1110 於 2011-10-04 官方重複列
    wgz_csv(os.path.join(f6, "official_price_panel.csv.gz"), ["date", "market", "code", "price_fields_ok"], pan)
    # ISIN
    isin = os.path.join(D, "derived", "isin_classify", E.ISIN_BUILD, "isin_classification.csv.gz")
    ok_common = lambda c, n: ["twse", c, n, "", "", "", "", "ESVUFR", "股票", "普通股", "true", "ok"]
    rows = [ok_common("1101", "台泥"),
            ["twse", "1102", "某特", "", "", "", "", "EPNRAR", "特別股", "特別股", "false", "ok"],
            ["twse", "1103", "某公司", "", "", "", "", "EPNRAR", "特別股", "特別股", "false", "ok"],
            ["twse", "0050", "元大台灣50", "", "", "", "", "CEOGEU", "ETF", "ETF", "false", "ok"],
            ["twse", "1115", "台積", "", "", "", "", "", "股票", "待確認", "unknown", "cfi_empty"],
            ["twse", "1117", "變更待確認", "", "", "", "", "", "股票", "待確認", "unknown", "cfi_empty"],
            ok_common("1105", "國喬特"), ok_common("1116", "快照前終止"), ok_common("1119", "轉上櫃"), ok_common("1120", "轉上市"),
            ok_common("1121", "衝突終止"), ok_common("1118", "表內終止"), ok_common("1122", "帶日轉出"), ok_common("1123", "已知市場衝突"), ok_common("1124", "帶日轉入")]
    if variant == "swap_snapshot":
        rows = [["twse", "1101", "台泥", "", "", "", "", "EPNRAR", "特別股", "特別股", "false", "ok"]] + rows[1:]
    wgz_csv(isin, ["market", "code", "name", "isin", "list_date", "market_label", "industry", "cfi", "section", "sec_type", "is_common", "flag"], rows)
    # F6 MANIFEST（交叉參照）
    P = paths_of(D)
    f6man = {"a2_manifest_sha256": sha(P["a2/MANIFEST.json"]),
             "direct_inputs": {k: sha(P[k]) for k in ("a2/daily_view.csv.gz", "a2/quote_observation.csv.gz")},
             "outputs": {n: sha(P["f6/" + n]) for n in ("official_read_status.csv.gz", "official_price_panel.csv.gz")}}
    if variant == "f6_xref":
        f6man["direct_inputs"]["a2/daily_view.csv.gz"] = "1" * 64
    if variant == "f6_xref_a2man":
        f6man["a2_manifest_sha256"] = "2" * 64
    if variant == "f6_xref_out":
        f6man["outputs"]["official_price_panel.csv.gz"] = "3" * 64
    json.dump(f6man, open(P["f6/MANIFEST.json"], "w"))
    return D


def expected_of(D):
    return {k: sha(p) for k, p in paths_of(D).items()}


def cal_args(D):
    calp = os.path.join(D, "cal", "trading_dates.json")
    return {"cal_path": calp, "cal_short": sha(calp)[:12]}


def load(D, **kw):
    a = dict(expected=expected_of(D), **cal_args(D)); a.update(kw)
    return E.load_inputs(D, **a)


def build(D):
    return E.build(D, os.path.join(D, "derived", "evidence_tier"), inp=load(D))


def fails(fn):
    try:
        fn(); return False
    except E.BuildError:
        return True


def rdcsv(out, name):
    with gzip.open(os.path.join(out, name), "rt", encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


D = setup()
out, res = build(D)
dev = rdcsv(out, "dev_eligibility.csv.gz"); dec = rdcsv(out, "decision_eligibility.csv.gz"); days = rdcsv(out, "decision_days.csv.gz")
DV = {(r["date"], r["code"], r["segment_id"]): r for r in dev}
DC = collections.defaultdict(list)
for r in dec:
    DC[(r["t"], r["code"])].append(r)
dc = lambda t, c: DC[(t, c)][0]
DAYS = {r["t"]: r for r in days}
LOSS = res["loss"]

# 快照與身分
check(DV[("2011-10-03", "1101", "twse:1101:obs1")]["snapshot_state"] == "linked_common", "快照連結成立 → linked_common")
check(DV[("2011-10-03", "1102", "twse:1102:obs1")]["snapshot_state"] == "linked_noncommon", "快照非普通股、連結成立 → linked_noncommon")
check(DV[("2011-10-03", "1103", "twse:1103:obs1")]["snapshot_state"] == "link_broken", "區段內代號變更事件 → link_broken")
check(DV[("2011-10-03", "1115", "twse:1115:obs1")]["snapshot_state"] == "snapshot_pending", "連結成立但旗標非 ok → snapshot_pending")
check(DV[("2011-10-03", "1117", "twse:1117:obs1")]["snapshot_state"] == "link_broken", "旗標非 ok 但區段內有代號變更 → link_broken 優先於 pending")
check(DV[("2011-10-03", "1104", "twse:1104:obs1")]["snapshot_state"] == "snapshot_absent", "快照無此碼 → snapshot_absent")
check(DV[("2011-10-03", "1114", "twse:1114:obs1")]["snapshot_state"] == "snapshot_absent", "last_seen 早於末日且快照無此碼 → absent（先於連結判定）")
check(DV[("2011-10-04", "1105", "twse:1105:obs1")]["snapshot_state"] == "link_broken", "快照有此碼但 last_seen≠2026-11-13 → link_broken")
check(DV[("2011-10-03", "1116", "twse:1116:obs1")]["snapshot_state"] == "link_broken", "last_seen 與快照日之間有終止事件 → link_broken")
check(DV[("2011-10-03", "1116", "twse:1116:obs1")]["identity_ok"] == "1", "終止生效日晚於 last_seen → 不算身分問題")
check(DV[("2011-10-03", "1119", "twse:1119:obs1")]["snapshot_state"] == "link_broken" and DV[("2011-10-03", "1119", "twse:1119:obs1")]["lifecycle"] == "transferred_out",
      "轉出（無日期，以轉入區段起點為代理日）→ link_broken、transferred_out")
check(DV[("2011-10-03", "1120", "twse:1120:obs1")]["snapshot_state"] == "linked_common", "轉入本區段（代理日＝本區段起點）不算區段內事件")
check(DV[("2011-10-03", "1121", "twse:1121:obs1")]["snapshot_state"] == "link_broken", "市場未定的 link_conflict 終止 → 保守視為快照衝突")
SF, _ = E.segment_facts(load(D))
check(DV[("2011-10-03", "1122", "twse:1122:obs1")]["snapshot_state"] == "link_broken" and DV[("2011-10-03", "1122", "twse:1122:obs1")]["identity_ok"] == "1"
      and SF["twse:1122:obs1"]["event_conflict"] == ["transfer:E15"],
      "帶日期轉出恰在 first_seen（代理日在快照日後）→ 以生效日判定為衝突、非身分問題")
check(SF["twse:1124:obs1"]["event_conflict"] == ["transfer:E17"] and DV[("2011-10-03", "1124", "twse:1124:obs1")]["snapshot_state"] == "link_broken",
      "帶日期轉入恰在本區段起點 → 仍算衝突（例外只限無日期轉入）")
check(SF["twse:1120:obs1"]["event_conflict"] == [], "無日期轉入本區段 → 不算衝突")
check(DV[("2011-10-03", "1123", "twse:1123:obs1")]["snapshot_state"] == "linked_common" and SF["twse:1123:obs1"]["event_conflict"] == [],
      "market=twse 的 link_conflict 終止 → 不納入快照衝突（只納入市場未定者）")
ev_st = LOSS["events"]
check(ev_st["segments_hit_by_link_conflict_terminations"] == 2 and ev_st["segments_snapshot_link_lost_only_by_link_conflict"] == 1
      and ev_st["link_conflict_terminations_market_unknown"] == 3,
      "link_conflict 終止：窗口內命中 1121、1125，窗口外（1120）不阻斷；1125 無快照 → 不計入快照失連數")
check(SF["twse:1125:obs1"]["event_conflict"] == ["termination:E18"] and SF["twse:1125:obs1"]["identity_reasons"] == []
      and DV[("2011-10-03", "1125", "twse:1125:obs1")]["snapshot_state"] == "snapshot_absent",
      "1125：唯一區段、末日 2026-11-13、身分成立、有 link_conflict 衝突但無快照 → snapshot_absent")
check(DV[("2011-09-30", "1109", "twse:1109:obs1")]["identity_ok"] == "0" and "code_multi_segment" in DV[("2011-09-30", "1109", "twse:1109:obs1")]["identity_reasons"], "代號重用（多段）→ identity_ok=0")
check(DV[("2011-10-03", "1112", "twse:1112:obs1")]["identity_ok"] == "0", "同日雙段 → identity_ok=0")
check(DV[("2011-10-04", "1118", "twse:1118:obs1")]["identity_ok"] == "0" and "terminated_on_or_before_last_seen" in DV[("2011-10-04", "1118", "twse:1118:obs1")]["identity_reasons"],
      "終止生效日 ≤ last_seen → 身分問題")
r_a, r_b = DV[("2011-10-03", "1102", "twse:1102:obs1")], DV[("2011-10-04", "1102", "twse:1102:obs1")]
check(r_a["identity_ok"] == "1" and r_b["identity_ok"] == "0" and "row_identity_link_unconfirmed" in r_b["identity_reasons"] and r_b["snapshot_state"] == "link_broken",
      "identity_link_unconfirmed 逐列判定：只影響該列")
check(E.snapshot_class({"section": "股票", "cfi": "ESVUFR"}) == "linked_common" and E.snapshot_class({"section": "股票", "cfi": ""}) == "snapshot_pending"
      and E.snapshot_class({"section": "其他", "cfi": "ESVUFR"}) == "snapshot_pending" and E.snapshot_class({"section": "股票", "cfi": "EPNRAR"}) == "linked_noncommon"
      and E.snapshot_class({"section": "ETF", "cfi": ""}) == "linked_noncommon", "快照分類：普通股需股票＋ES；非普通股明確；其餘 pending")

# 格式
check(DV[("2011-10-03", "0050", "twse:0050:obs1")]["code_format_reason"] == "code_00", "00 開頭 → 格式不合格")
check(DV[("2011-10-03", "1104", "twse:1104:obs1")]["code_format_reason"] == "name_empty", "空名稱 → name_empty")
check(DV[("2011-10-03", "1105", "twse:1105:obs1")]["code_format_reason"].startswith("name_contains_特"), "名稱含「特」→ 不合格")
check(all(r["code_format_strength"] == E.CODE_FORMAT_STRENGTH for r in dev) and all(r["code_format_strength"] == E.CODE_FORMAT_STRENGTH for r in dec), "格式證據強度欄＝格式推定（弱）")
for code, name, exp in [("9105", "泰金寶", "code_91"), ("2330A", "台積", "code_not_4digit"), ("23301", "x", "code_not_4digit"),
                        ("2330", "泰金寶-DR", "name_contains_DR"), ("2330", "某ＥＴＦ", "name_contains_ETF"), ("2330", "　台 積 電　", "ok"), ("2330", "某ETN", "name_contains_ETN")]:
    check(E.code_format(code, name)[1] == exp, f"格式規則：{code}／{name} → {exp}")

# 停牌與變體
r = DV[("2011-10-04", "1107", "twse:1107:obs1")]
check(r["halt_state"] == "known_halt" and r["S3"] == "0" and r["S4"] == "0", "已知停牌 halt_event_on_date → known_halt、S3／S4 排除")
check(DV[("2011-10-03", "1110", "twse:1110:obs1")]["halt_state"] == "known_halt", "halted_full_day_confirmed → known_halt")
check(DV[("2011-10-03", "1105", "twse:1105:obs1")]["halt_state"] == "known_halt", "halt_end_unknown → known_halt")
check(E.known_halt("no_official_record_in_verified_scope") is False, "no_official_record_in_verified_scope 不算已知停牌")
check(DV[("2011-09-30", "1101", "twse:1101:obs1")]["halt_state"] == "unknown", "2011-10-03 之前 → halt unknown")
r26 = DV[("2026-11-12", "1101", "twse:1101:obs1")]
check(r26["halt_state"] == "unknown" and r26["halt_source_ok"] == "0" and r26["a2_halt_status"] == "coverage_unknown" and r26["S3"] == "0",
      "原無停牌標記但該年停牌原檔雜湊不符 → 建置不失敗、unknown、S3 排除")
r1 = DV[("2011-10-03", "1101", "twse:1101:obs1")]
check(r1["S0"] == "0" and r1["S1"] == "0" and r1["S2"] == "0" and r1["S3"] == "1" and r1["S4"] == "1" and r1["S5"] == "1", "正常股：S0–S2=0、S3–S5=1")
r2 = DV[("2011-10-03", "1102", "twse:1102:obs1")]
check(r2["S3"] == "0" and r2["S4"] == "1" and r2["S5"] == "0", "快照非普通股且格式合格 → S3 排除、S4 納入")
check(r2["S2"] == "1", "S2 不讀快照：快照非普通股但 A2 型別已知、無已知停牌 → S2=1")

# 決策格
check(DAYS["2011-10-03"]["decision_state"] == "ok" and DAYS["2011-10-04"]["decision_state"] == "ok", "t−1 讀取 ok → decision_state ok")
check(DAYS["2026-11-11"]["decision_state"] == "f6_status_missing" and DAYS["2026-11-11"]["candidates"] == "0", "t−1 在 F6 無狀態列 → f6_status_missing、無候選")
check(DAYS["2026-11-13"]["decision_state"] == "no_decision_table_missing" and DAYS["2026-11-13"]["candidates"] == "0", "t−1 讀取失敗 → no_decision_table_missing、不改用更早的表")
check(all(r["assumption"] == E.ASSUMPTION and r["pit_level"] == "assumed" for r in dec), "所有決策列保留假設代碼與 PIT 等級 assumed")
x = dc("2011-10-04", "1101")
check(x["D4"] == "1" and x["t_tradeable_evidence"] == "1", "正常候選 → D4=1、可成交 1")
x = dc("2011-10-04", "1107")
check(x["D4"] == "1" and x["t_known_halt"] == "1" and x["t_tradeable_evidence"] == "0" and "t_known_halt" in x["t_reasons"], "t 日已知停牌 → D4 仍保留、可成交 0")
x = dc("2011-10-05", "1108")
check(x["D4"] == "1" and x["t_terminated"] == "1" and x["t_in_table"] == "0" and x["t_tradeable_evidence"] == "0", "t 日官方終止生效 → D4 保留、t_terminated=1、可成交 0")
x = dc("2011-10-05", "1118")
check(x["t_in_table"] == "1" and x["t_price_ok"] == "1" and x["t_known_halt"] == "0" and x["t_terminated"] == "1" and x["t_tradeable_evidence"] == "0"
      and x["t_reasons"] == "t_terminated", "只因終止而不可成交（t 在表內、價格 ok）")
x = dc("2011-10-04", "1110")
check(x["t_price_ok"] == "0" and "official_duplicate" in x["t_reasons"] and x["t_tradeable_evidence"] == "0", "t 日官方重複列 → t_price_ok=0、可成交 0")
x = dc("2011-10-04", "1103")
check(x["t_price_ok"] == "0" and "price_fields_not_ok" in x["t_reasons"] and x["t_tradeable_evidence"] == "0", "t 日單列 price_fields_ok=0 → t_price_ok=0、可成交 0")
x = dc("2011-10-04", "1104")
check(x["D4"] == "0", "空名稱候選 → D4=0")
x = dc("2011-10-04", "1111")
check(x["lifecycle"] == "unmapped" and x["D4"] == "1" and x["D3_retro"] == "unknown" and x["t_tradeable_evidence"] == "0" and "segment_unresolved" in x["t_reasons"],
      "無區段候選 → unmapped、D4 照常 1、D3_retro unknown、可成交 0")
x = dc("2011-10-04", "0052")
check(x["lifecycle"] == "unmapped" and x["D4"] == "0", "無區段且格式不合格 → unmapped、D4=0")
x = dc("2011-10-04", "1112")
check(x["lifecycle"] == "ambiguous_segment" and x["D3_retro"] == "unknown", "同日雙段候選 → ambiguous_segment")
check(DAYS["2011-10-04"]["D4"] == str(sum(int(r["D4"]) for r in dec if r["t"] == "2011-10-04")), "decision_days 的 D4 數＝逐列加總（含 unmapped 的 D4=1）")
check(int(DAYS["2011-10-04"]["unmapped"]) == 2 and int(DAYS["2011-10-04"]["ambiguous_segment"]) == 1, "decision_days 記錄 unmapped 與 ambiguous 數")
x = dc("2011-10-04", "1102")
check(x["D4"] == "1" and x["D3_retro"] == "0", "快照非普通股、連結成立 → D3_retro=0、D4=1")
x = dc("2011-10-05", "1102")
check(x["D4"] == "1" and x["D3_retro"] == "1", "D3_retro 用 t−1 列：t−1 列身分未確認 → link_broken → D3_retro=1")
x = dc("2011-10-04", "1103")
check(x["D4"] == "1" and x["D3_retro"] == "1", "同為非普通股但區段內有代號變更 → link_broken → D3_retro=1、D4=1")
x = dc("2026-11-12", "1109")
check(x["segment_t1"] == "twse:1109:obs2" and x["t_terminated"] == "0", "代號重用：新區段候選不受舊區段終止事件影響")
x = dc("2011-10-04", "1109") if DC.get(("2011-10-04", "1109")) else None
check(x is not None and x["segment_t1"] == "twse:1109:obs1" and x["t_terminated"] == "1", "代號重用：舊區段候選在終止生效後 t_terminated=1")
x = dc("2011-10-04", "1114")
check(x["t_terminated"] == "0", "no_segment 終止事件不連結任何候選")
x = dc("2011-10-04", "1113")
check(x["segment_t1"] == "twse:1113:obs1" and x["t_in_table"] == "1" and x["t_known_halt"] == "0", "t 日多區段列 → 只取候選所屬區段；另一區段的停牌不套用")
check(E.t_lookup([{"segment_id": "s1", "in_table": "1", "halt_status": "coverage_unknown"},
                  {"segment_id": "s1", "in_table": "1", "halt_status": "halt_event_on_date"}], "s1") == ("unknown", "unknown", "t_ambiguous"),
      "t_ambiguous 防禦分支（單元測試）")
check(E.t_lookup([{"segment_id": "s2", "in_table": "1", "halt_status": "halt_event_on_date"}], "s1") == (0, 0, "t_row_missing"),
      "t 日無候選區段列 → t_row_missing，另一區段停牌不套用")
for args, exp in [((1, 1, 0, 0), 1), ((0, 1, 0, 0), 0), ((1, 0, 0, 0), 0), ((1, 1, 1, 0), 0), ((1, 1, 0, 1), 0), (("unknown", 1, 0, 0), 0), ((1, 1, "unknown", 0), 0)]:
    check(E.tradeable(*args) == exp, f"可成交判定 {args} → {exp}")

# 生命週期
check(DV[("2011-10-03", "1108", "twse:1108:obs1")]["lifecycle"] == "terminated", "官方終止連結區段 → terminated")
check(DV[("2026-11-12", "1114", "twse:1114:obs1")]["lifecycle"] == "ended_unknown", "last_seen=2026-11-12、只有供應商終止 → 仍為 ended_unknown（不改生命週期）")
x = dc("2011-10-04", "1114")
check(x["t_terminated"] == "0", "供應商終止事件不設 t_terminated")
_nv = sum(1 for r in dec if DAYS[r["t"]]["decision_state"] == "ok" and r["code"] == "1114" and r["lifecycle"] == "ended_unknown")
check(_nv > 0 and res["threshold_result"]["t3"]["counts"]["c_vendor_ref"] == _nv and 0 == sum(1 for r in dec if DAYS[r["t"]]["decision_state"] == "ok" and r["code"] == "1114" and r["lifecycle"] != "ended_unknown"),
      "供應商終止參考數只計連結區段的候選列")
check(DV[("2026-11-13", "1101", "twse:1101:obs1")]["lifecycle"] == "surviving", "last_seen=2026-11-13 → surviving")

# 門檻函式
c = lambda dd, dn, cd, cn: {"d4_del": dd, "d4_den": dn, "c_del": cd, "c_den": cn}
check(E.eval_t3(c(14, 100, 10, 100))["status"] == "fail", "下市占比 D4 高 4pp → fail")
check(E.eval_t3(c(6, 100, 10, 100))["status"] == "fail", "下市占比 D4 低 4pp → fail")
check(E.eval_t3(c(12, 100, 10, 100))["status"] == "pass", "下市占比差 2pp → pass")
check(E.eval_t3(c(1, 12, 4, 75))["status"] == "pass", "下市占比差恰好 3pp（1/12 對 4/75）→ pass（整數判定）")
check(E.eval_t3(c(1, 12, 3, 75))["status"] == "fail", "下市占比差略超過 3pp → fail")
check(E.eval_t3(c(0, 0, 10, 100))["status"] == "not_computable", "D4 為 0 → not_computable")
x3 = E.eval_t3(dict(c(0, 100, 0, 100), d4_vendor_ref=5, c_vendor_ref=8))
check(x3["status"] == "not_computable" and x3["reason"] == "no_official_delisted_in_candidates" and x3["vendor_reference"]["candidate_vendor_terminated_pct"]["value"] == 8.0
      and x3["other_groups_pct"]["candidate_ended_unknown"]["zero_denominator"] is False,
      "候選側官方已下市為 0 → not_computable（無檢定力）；供應商占比只報告")
check(E.day_diff(set(), set()) == (0.0, 1.0) and E.day_diff({"a"}, set()) == (1.0, 0.0), "差異率與 Jaccard：皆空 (0,1)、一方空 (1,0)")
check(E.eval_t2({}, {}, [])["status"] == "not_computable", "無觀測日 → not_computable")
t2m = E.eval_t2({"d1": {"a"}, "d3": {"a", "b"}}, {"d1": {"a"}, "d2": {"x"}, "d3": {"a", "b"}}, ["d1", "d2", "d3", "d4"])
check(t2m["day_emptiness"] == {"both_empty": 1, "one_empty": 1, "both_nonempty": 2} and t2m["diff_rate_day_share"] == 0.75 and t2m["status"] == "fail",
      "T2 空日與非空日混合：分別計數，皆空日照規則計為一致")
check(E.eval_t1({})["status"] == "not_computable", "無有效決策日 → not_computable")
full = {f"{y}-06-01": 600 for y in E.FULL_YEARS}
check(E.eval_t1(full)["status"] == "pass", "每年 600 → pass")
check(E.eval_t1(dict(full, **{"2015-06-01": 300}))["status"] == "fail", "某完整年度 300 → fail")
check(E.eval_t1({k: v for k, v in full.items() if not k.startswith("2015")})["status"] == "not_computable", "某完整年度無有效日 → not_computable")
tr = res["threshold_result"]
check(tr["dev_trial_allowed"] is False and all(tr[k]["status"] in ("pass", "fail", "not_computable") for k in ("t1", "t2", "t3")), "門檻未全過 → 不進行開發試驗")
check(tr["t3"]["counts"]["c_den"] == sum(1 for r in dec if DAYS[r["t"]]["decision_state"] == "ok" and r["lifecycle"] not in ("unmapped", "ambiguous_segment")),
      "下市占比分母排除 unmapped／ambiguous")
check(set(tr["t3"].get("other_groups_pct", {})) == {"d4_transferred_out", "d4_ended_unknown", "candidate_transferred_out", "candidate_ended_unknown"},
      "T3 另報兩側轉出與原因不明占比")
check(os.path.exists(os.path.join(out, "thresholds.json")) and tr["thresholds_sha256"] == sha(os.path.join(out, "thresholds.json")), "thresholds.json 建置開始時寫入、雜湊記錄")

# 報告欄位對照獨立計算
devd = [r for r in dev if r["date"] >= E.DEV_START]
check(all(LOSS["observation"]["variant_rows"][f"{v}:dev"] == sum(r[v] == "1" for r in devd) for v in E.VARIANTS), "報告：各變體開發期列數與逐列加總一致")
ok_mean = True
for v in E.VARIANTS:
    for y in ("2011", "2026"):
        dd = [d for d in CAL if d >= E.DEV_START and d[:4] == y]
        exp = round(sum(len({r["code"] for r in devd if r["date"] == d and r[v] == "1"}) for d in dd) / len(dd), 3) if dd else None
        ok_mean &= LOSS["observation"]["variant_mean_daily_codes_by_year"][f"{v}:{y}"] == exp
check(ok_mean, "報告：各變體每日不重複代號數年平均與獨立計算一致")
vdc = LOSS["observation"]["variant_daily_codes"]["days"]
check(sorted(vdc) == [d for d in CAL if d >= E.DEV_START] and all(vdc[d] == [len({r["code"] for r in devd if r["date"] == d and r[v] == "1"}) for v in E.VARIANTS] for d in vdc),
      "報告：S0–S5 逐日納入代號數與獨立計算一致")
ib = LOSS["observation"]["variant_included_rows_by_evidence_dev"]
check(all(sum(n for k, n in ib.items() if k.startswith(f"{v}|snapshot_state_desc=")) == sum(r[v] == "1" for r in devd) for v in E.VARIANTS)
      and ib.get("S4|snapshot_state_desc=linked_noncommon", 0) == sum(r["S4"] == "1" and r["snapshot_state"] == "linked_noncommon" for r in devd),
      "報告：快照狀態描述欄的納入列數加總一致")
def exp_tp(v, r):
    return {"S0": "a2_possible_trade_day", "S2": "a2_type_known", "S4": "identity_and_code_format", "S5": "snapshot_common"}.get(
        v, "snapshot_common" if r["snapshot_state"] == "linked_common" else "identity_and_code_format")
exp_ib = collections.Counter()
for r in devd:
    for v in E.VARIANTS:
        if r[v] == "1":
            exp_ib[f"{v}|type_path={exp_tp(v, r)}"] += 1
exp_hp = collections.Counter()
for r in devd:
    for v in E.VARIANTS:
        if r[v] == "1":
            exp_hp[f"{v}|halt_path=" + {"S0": "a2_possible_trade_day", "S1": "a2_halt_ok"}.get(v, "no_known_halt_in_source")] += 1
check({k: n for k, n in ib.items() if "|halt_path=" in k} == dict(exp_hp) and all(r["halt_state"] == "no_known_halt_in_source" for r in devd if r["S2"] == "1" or r["S3"] == "1"),
      "報告：各變體停牌證據路徑依實際判定式統計")
check({k: n for k, n in ib.items() if "|type_path=" in k} == dict(exp_ib) and ib.get("S2|type_path=a2_type_known", 0) > 0
      and "S4|type_path=snapshot_common" not in ib and "S2|type_path=snapshot_common" not in ib,
      "報告：各變體類型證據路徑依實際判定式統計（S2 為 A2 型別、S4 為身分＋格式）")
sets = {v: collections.defaultdict(set) for v in ("S3", "S4", "S5")}
for r in devd:
    for v in sets:
        if r[v] == "1":
            sets[v][r["date"]].add(r["code"])
tw = LOSS["observation"]["two_way_code_days"]
check(all(tw[f"{a}_minus_{b}"] == sum(len(sets[a][d] - sets[b][d]) for d in set(sets[a]) | set(sets[b])) for a, b in
          (("S3", "S4"), ("S4", "S3"), ("S4", "S5"), ("S5", "S4"), ("S3", "S5"), ("S5", "S3"))), "報告：S3／S4／S5 雙向差異與獨立計算一致")
dsc = collections.Counter(r["decision_state"] for r in days)
check(LOSS["decision"]["day_states"] == {k: dsc.get(k, 0) for k in ("ok", "no_decision_table_missing", "f6_status_missing")}
      and LOSS["decision"]["day_state_dates"]["no_decision_table_missing"] == ["2026-11-13"], "報告：決策日狀態數與日期與逐日檔一致")
check(LOSS["decision"]["d4_rows"] == sum(r["D4"] == "1" for r in dec) and LOSS["decision"]["candidate_rows"] == len(dec), "報告：D4 列數與候選列數一致")
lr = LOSS["observation"]["lifecycle_retention_dev"]
ok_lr = True
for g in E.LIFECYCLE:
    den = sum(r["lifecycle"] == g for r in devd)
    for v in E.VARIANTS:
        num = sum(r["lifecycle"] == g and r[v] == "1" for r in devd)
        ok_lr &= lr[g][v] == ({"value": round(num / den, 6), "zero_denominator": False} if den else {"value": None, "zero_denominator": True})
check(ok_lr, "報告：生命週期保留率（含零分母標記）與獨立計算一致")
check(LOSS["decision"]["d4_retention_by_year"]["2015"] == {"value": None, "zero_denominator": True}, "報告：無候選年度標 zero_denominator")
check(LOSS["decision"]["d3_retro_unknown"] == sum(r["D3_retro"] == "unknown" for r in dec), "報告：D3_retro unknown 數一致")

# 換快照：S2、S4、D4 不變
D2 = setup("swap_snapshot"); out2, _ = build(D2)
dev2 = rdcsv(out2, "dev_eligibility.csv.gz"); dec2 = rdcsv(out2, "decision_eligibility.csv.gz")
check([r["S4"] for r in dev] == [r["S4"] for r in dev2] and [r["D4"] for r in dec] == [r["D4"] for r in dec2], "更換快照：S4 與 D4 完全不變")
check([r["S2"] for r in dev] == [r["S2"] for r in dev2], "更換快照：S2 完全不變")
check(any(a["S3"] != b["S3"] for a, b in zip(dev, dev2)), "更換快照：S3 會改變（快照有作用）")
shutil.rmtree(D2, ignore_errors=True)

# 輸入驗證 → 建置失敗
for v, label in [("dup_dv", "daily_view 重複鍵"), ("dv_fk", "daily_view 區段的代號與列不符"), ("bad_halt", "停牌狀態不在值域"),
                 ("ev_noid", "事件缺 event_id"), ("ev_dangling", "轉板事件區段外鍵懸空"), ("ev_linked_noseg", "已連結終止事件缺 segment_id"),
                 ("f6_xref", "F6 MANIFEST direct_inputs 與 A2 實檔不符"), ("f6_xref_a2man", "F6 MANIFEST 記錄的 A2 MANIFEST 雜湊不符"),
                 ("f6_xref_out", "F6 MANIFEST outputs 與 F6 產物不符"), ("halt_seg_dangling", "停牌事件區段外鍵懸空")]:
    Dv = setup(v)
    check(fails(lambda: load(Dv)), f"{label} → 建置失敗")
    shutil.rmtree(Dv, ignore_errors=True)
exp_t = expected_of(D); exp_t["a2/events.jsonl.gz"] = "f" * 64
check(fails(lambda: load(D, expected=exp_t)), "輸入雜湊與鎖定值不符 → 建置失敗")
check(fails(lambda: load(D, cal_short="000000000000")), "日曆快取指紋與 A2 記錄不符 → 建置失敗")
check(os.environ.get("TS_CAL_OFFLINE") == "1" and load(D)["hashes"]["calendar_cache"] == sha(os.path.join(D, "cal", "trading_dates.json")),
      "日曆只讀本機快取（離線）、完整雜湊與讀取位元組一致")

# 停牌原檔：雜湊相同但 JSON 解析失敗 → 降級、不失敗
Dh = setup("halt_parse")
ih = load(Dh)
check(ih["halt_src"][2025][0] == 0 and ih["halt_src"][2025][1].startswith("parse_error"), "停牌原檔雜湊相符但解析失敗 → halt_source_ok=0、不失敗")
check(ih["halt_src"][2024][:2] == (0, "json_not_object"), "停牌原檔為合法 JSON 但非物件（null）→ halt_source_ok=0、不失敗")
shutil.rmtree(Dh, ignore_errors=True)

# 端到端：候選側無官方下市
Dn = setup("no_official")
o1, o2 = E.eval_t1, E.eval_t2
E.eval_t1 = lambda *a: {"status": "pass", "forced_by_test": True}
E.eval_t2 = lambda *a: {"status": "pass", "forced_by_test": True}
try:
    _, rn = build(Dn)
finally:
    E.eval_t1, E.eval_t2 = o1, o2
t3n = rn["threshold_result"]["t3"]
check(t3n["status"] == "not_computable" and t3n["reason"] == "no_official_delisted_in_candidates" and rn["threshold_result"]["dev_trial_allowed"] is False
      and all(t3n["other_groups_pct"][k]["value"] is not None for k in ("d4_transferred_out", "d4_ended_unknown", "candidate_transferred_out", "candidate_ended_unknown"))
      and t3n["vendor_reference"]["candidate_vendor_terminated_pct"]["value"] > 0,
      "端到端（T1、T2 強制通過以隔離 T3）：無官方下市 → T3 not_computable（原因碼）、四組占比與供應商參考皆有值、禁止試驗")
check(E.trial_gate({"status": "pass"}, {"status": "pass"}, {"status": "pass"}) is True
      and E.trial_gate({"status": "pass"}, {"status": "pass"}, {"status": "not_computable"}) is False
      and E.trial_gate({"status": "pass"}, {"status": "fail"}, {"status": "pass"}) is False, "試驗閘門：三項皆 pass 才允許")
shutil.rmtree(Dn, ignore_errors=True)

# 端到端：日曆交易日無任何觀測列 → 每日數記 0、年平均以日曆日計
De = setup("empty_day"); oute, re_ = build(De)
deve = rdcsv(oute, "dev_eligibility.csv.gz")
vde = re_["loss"]["observation"]["variant_daily_codes"]["days"]
days26 = [d for d in CAL if d[:4] == "2026"]
exp26 = round(sum(len({r["code"] for r in deve if r["date"] == d and r["S4"] == "1"}) for d in days26) / len(days26), 3)
check(vde["2026-11-11"] == [0] * 6 and sorted(vde) == [d for d in CAL if d >= E.DEV_START]
      and re_["loss"]["observation"]["variant_mean_daily_codes_by_year"]["S4:2026"] == exp26,
      "端到端：無觀測列的交易日記 0，年平均以日曆交易日為分母")
shutil.rmtree(De, ignore_errors=True)

# 預設日曆路徑（cal_util.CACHE）
import cal_util
orig_cache = cal_util.CACHE
cal_util.CACHE = os.path.join(D, "cal", "trading_dates.json")
try:
    inp_def = E.load_inputs(D, expected=expected_of(D), cal_short=cal_args(D)["cal_short"])
    ok_def = inp_def["calendar"] == [d for d in CAL if d <= E.LAST]
except Exception as e_:
    ok_def = False
finally:
    cal_util.CACHE = orig_cache
check(ok_def, "未指定 cal_path → 讀 cal_util.CACHE（離線）並解析成功")

# git status 失敗 → 記錄 git_error
orig = E.subprocess.run
class _R:
    def __init__(self, rc, out, err):
        self.returncode, self.stdout, self.stderr = rc, out, err
def fake(args, **k):
    return _R(0, "abc123\n", "") if "rev-parse" in args else _R(128, "", "fatal: status broken")
E.subprocess.run = fake
try:
    outs, _ = build(D)
finally:
    E.subprocess.run = orig
ms = json.load(open(os.path.join(outs, "MANIFEST.json"), encoding="utf-8"))
check(ms["git_commit"] == "abc123" and ms["evidence_tier_uncommitted"] is None and "status broken" in (ms["git_error"] or ""), "git status 失敗 → 記錄 git_error、未提交狀態為 null")

# git 失敗 → MANIFEST 記錄 git_error
orig = E.subprocess.run
def boom(*a, **k):
    raise FileNotFoundError("git missing")
E.subprocess.run = boom
try:
    outg, _ = build(D)
finally:
    E.subprocess.run = orig
mg = json.load(open(os.path.join(outg, "MANIFEST.json"), encoding="utf-8"))
check(mg["git_commit"] is None and "git missing" in (mg["git_error"] or ""), "git 不可用 → git_commit=None、記錄 git_error")

# 可重現
out3, _ = build(D)
same = all(sha(os.path.join(out, f)) == sha(os.path.join(out3, f)) for f in os.listdir(out) if f != "MANIFEST.json")
m1 = json.load(open(os.path.join(out, "MANIFEST.json"), encoding="utf-8")); m3 = json.load(open(os.path.join(out3, "MANIFEST.json"), encoding="utf-8"))
strip = lambda m: {k: v for k, v in m.items() if k not in ("build_time_utc", "build_dir")}
check(same and strip(m1) == strip(m3), "同輸入兩次建置：輸出與 MANIFEST（排除時間與目錄）完全相同")

shutil.rmtree(D, ignore_errors=True)
print(f"\n{'全部通過' if not FAILS else f'失敗 {len(FAILS)} 項'}")
sys.exit(1 if FAILS else 0)
