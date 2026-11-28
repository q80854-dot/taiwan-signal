"""F26-P2：分級證據開發清單（docs/research/F26_P2_RULES_20261118.md 第 11 版；第 10 版經 Codex 判定可實作，第 11 版修正 §9 第 3 點）。
第 2 版：依 Codex 程式審查第 1 輪（codex/codex_20261118_f26p2_code_v1_*）修正。
不修改 A2 原判定；只讀本機、不連網。產物：TS_DATA/derived/evidence_tier/<UTC>_<隨機碼>/。
用法：python evidence_tier.py"""
import os, sys, re, csv, gzip, io, json, hashlib, datetime, unicodedata, collections, subprocess
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ["TS_CAL_OFFLINE"] = "1"   # §2：交易日曆只讀本機快取、不連網
import locks

RULES_VERSION = "F26-P2 v11"
CODE_VERSION = "evidence_tier v2"
A2_BUILD = "20261117T152140Z_9b16"
F6_BUILD = "20261117T190612Z_9fc5"
ISIN_BUILD = "20261117T150858Z"
CAL_SHORT = "fe2d3ba3fbc8"
# 預期輸入指紋（2026-11-18 審查時鎖定；A2 的 daily_view／quote_observation 另與 F6 MANIFEST direct_inputs 交叉核對，
# F6 兩個產物另與 F6 MANIFEST outputs 交叉核對，A2 MANIFEST 另與 F6 MANIFEST a2_manifest_sha256 交叉核對）
EXPECTED = {
    "a2/MANIFEST.json": "4772b8232c7cebb672ecba99c9d4746cf2bbde2e1730d3d03bbff9ce23fdaaf5",
    "a2/daily_view.csv.gz": "a693e3487f74933a79640443e09db7b162ba0d2ff76cac683d27628510fae530",
    "a2/quote_observation.csv.gz": "2efd10c73c9dce2cff88db9a782e5effd071e63e66c7a7660e0cb720b45358d9",
    "a2/observation_segments.jsonl.gz": "7e8a2952b4017d344379e6e4e350c6cc5ad63b7f5f8d292651d76b0546c4a028",
    "a2/events.jsonl.gz": "86fa250809825fbe795bb4ef011a77a2d954a55c1b4b99dd4b6268957a8b0e66",
    "a2/halt_coverage.jsonl.gz": "7762da967bcfca9f32c8f5cb8dd696ce7874f889a6da8f574f558fb871a669dc",
    "f6/MANIFEST.json": "002c628e05976e2e89e2bb077044c17c03e93bf3a6f09ad36ca1eb14abdb0a29",
    "f6/official_read_status.csv.gz": "e094b6d9801547a04ece5d8bf811cf9e930350335e5dc4356eb9fec505649422",
    "f6/official_price_panel.csv.gz": "88761aba1ffb4a9e3a5639bb8f830825daf18ba2d08a67f3eb06bcbad3659888",
    "isin_classification.csv.gz": "aff69b27cdba63454a6b9d4232eb44a1c250f2de7118febe5db53e32e7477e40",
}
MKT = "twse"
LAST = "2026-11-13"            # A2 上市 market_end
SNAP_DATE = "2026-11-14"
DEV_START = "2011-10-03"
FULL_YEARS = [str(y) for y in range(2012, 2026)]
DEV_YEARS = [str(y) for y in range(2011, 2027)]
HALT_YEARS = list(range(2011, 2027))
NONCOMMON_SECTIONS = ("特別股", "ETF", "ETN", "受益證券", "存託憑證", "創新板")
NAME_BAN = ("DR", "特", "ETF", "ETN")
UNLINKED_TERM = {"no_segment", "link_conflict"}   # A2 中允許無 segment_id 的終止事件連結狀態
KNOWN_HALT = {"halt_event_on_date", "halt_end_unknown", "halted_full_day_confirmed"}
NOT_HALT = {"coverage_unknown", "no_official_record_in_verified_scope"}
ASSUMPTION = "quote_table_available_by_next_open"
PIT_LEVEL = "assumed"
CODE_FORMAT_STRENGTH = "格式推定（弱）"
LIFECYCLE = ("terminated", "transferred_out", "ended_unknown", "surviving")
VARIANTS = ("S0", "S1", "S2", "S3", "S4", "S5")
THRESHOLDS = {
    "rules_version": RULES_VERSION,
    "calendar_range": [DEV_START, LAST], "full_years": [FULL_YEARS[0], FULL_YEARS[-1]],
    "t1_sample_size": {"table": "decision_eligibility D4", "days": "decision_state=ok", "mean_daily_min": 500, "full_year_mean_daily_min": 400},
    "t2_snapshot_sensitivity": {"grid": "observation S3 vs S4", "days": "twse official table read ok", "price_ok_applied": False,
                                "diff_rate_max": 0.05, "diff_rate_day_share_min": 0.95, "jaccard_min": 0.90, "jaccard_day_share_min": 0.95,
                                "both_zero_diff": 0, "one_zero_diff": 1, "both_empty_jaccard": 1, "one_empty_jaccard": 0},
    "t3_delisted_share": {"delisted": "lifecycle terminated", "exclude": ["unmapped", "ambiguous_segment"], "abs_diff_max_pp": 3,
                          "method": "整數交叉相乘：|a·d − c·b|·100 ≤ 3·b·d（a/b＝D4 已下市／D4 列，c/d＝候選已下市／候選列）",
                          "not_computable_if": ["D4 列為 0", "候選列為 0", "候選側官方已下市列為 0（門檻無檢定力）"],
                          "vendor_reference": "供應商終止事件占比只報告、不參與判定"},
    "rule": "任一門檻 fail 或 not_computable → 不進行開發試驗",
}


class BuildError(Exception):
    pass


# ---------------- 共用 ----------------
def sha_bytes(b):
    return hashlib.sha256(b).hexdigest()


def sha_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for c in iter(lambda: f.read(1 << 20), b""):
            h.update(c)
    return h.hexdigest()


def gz_writer(p):
    raw = open(p, "wb")
    gz = gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0)
    tw = io.TextIOWrapper(gz, encoding="utf-8", newline="")
    tw._h = (gz, raw)
    return tw


def gz_close(tw):
    tw.flush(); tw.close(); tw._h[1].close()


def jdump(obj, p):
    with open(p, "w", encoding="utf-8", newline="\n") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1, sort_keys=True)


def norm_name(s):
    return "".join(unicodedata.normalize("NFKC", s or "").split())


def code_format(code, name):
    """§3.3。回傳 (ok, 原因)。"""
    if not re.fullmatch(r"[0-9]{4}", code or ""):
        return 0, "code_not_4digit"
    if code.startswith("00"):
        return 0, "code_00"
    if code.startswith("91"):
        return 0, "code_91"
    n = norm_name(name)
    if not n:
        return 0, "name_empty"
    up = n.upper()
    for w in NAME_BAN:
        if w in up:
            return 0, f"name_contains_{w}"
    return 1, "ok"


def known_halt(halt_status):
    """§4：明列的已知停牌狀態；輸入值域已於載入時驗證。"""
    return halt_status in KNOWN_HALT


def ratio(num, den):
    return {"value": round(num / den, 6), "zero_denominator": False} if den else {"value": None, "zero_denominator": True}


# ---------------- 輸入 ----------------
def load_inputs(DATA, a2_dir=None, f6_dir=None, isin_csv=None, cal_path=None, expected=None, cal_short=None):
    expected = EXPECTED if expected is None else expected
    cal_short = CAL_SHORT if cal_short is None else cal_short
    a2_dir = a2_dir or os.path.join(DATA, "derived", "security_master", A2_BUILD)
    f6_dir = f6_dir or os.path.join(DATA, "derived", "price_check", F6_BUILD)
    isin_csv = isin_csv or os.path.join(DATA, "derived", "isin_classify", ISIN_BUILD, "isin_classification.csv.gz")
    inp = {"hashes": {}}
    paths_ = {"a2/" + n: os.path.join(a2_dir, n) for n in ("MANIFEST.json", "daily_view.csv.gz", "quote_observation.csv.gz",
                                                          "observation_segments.jsonl.gz", "events.jsonl.gz", "halt_coverage.jsonl.gz")}
    paths_.update({"f6/" + n: os.path.join(f6_dir, n) for n in ("MANIFEST.json", "official_read_status.csv.gz", "official_price_panel.csv.gz")})
    paths_["isin_classification.csv.gz"] = isin_csv
    for k, p in paths_.items():
        if not os.path.exists(p):
            raise BuildError(f"輸入缺檔：{k}")
        h = sha_file(p); inp["hashes"][k] = h
        if expected.get(k) != h:
            raise BuildError(f"輸入雜湊不符：{k}（實際 {h}，預期 {expected.get(k)}）")
    a2man = json.load(open(paths_["a2/MANIFEST.json"], encoding="utf-8"))
    f6man = json.load(open(paths_["f6/MANIFEST.json"], encoding="utf-8"))
    # 交叉核對
    if f6man.get("a2_manifest_sha256") != inp["hashes"]["a2/MANIFEST.json"]:
        raise BuildError("F6 MANIFEST 記錄的 A2 MANIFEST 雜湊與實際不符")
    for k in ("a2/daily_view.csv.gz", "a2/quote_observation.csv.gz"):
        if (f6man.get("direct_inputs") or {}).get(k) != inp["hashes"][k]:
            raise BuildError(f"F6 MANIFEST direct_inputs 的 {k} 雜湊與實際不符")
    for n in ("official_read_status.csv.gz", "official_price_panel.csv.gz"):
        if (f6man.get("outputs") or {}).get(n) != inp["hashes"]["f6/" + n]:
            raise BuildError(f"F6 MANIFEST outputs 的 {n} 雜湊與實際不符")
    inp["a2_manifest"] = a2man
    # 交易日曆：同一份位元組完成指紋、解析、完整雜湊
    if cal_path is None:
        import cal_util
        cal_path = cal_util.CACHE
    if not os.path.exists(cal_path):
        raise BuildError("交易日曆快取不存在")
    cb = open(cal_path, "rb").read()
    if sha_bytes(cb)[:12] != cal_short or (a2man.get("params") or {}).get("calendar") != cal_short:
        raise BuildError(f"交易日曆快取指紋 {sha_bytes(cb)[:12]} 與 A2 記錄 {cal_short} 不符")
    dates = json.loads(cb)["dates"]
    if len(dates) != len(set(dates)) or dates != sorted(dates):
        raise BuildError("交易日曆快取有重複或未排序")
    inp["calendar"] = [d for d in dates if "2008-01-02" <= d <= LAST]
    inp["hashes"]["calendar_cache"] = sha_bytes(cb)
    # 區段（先載入，供外鍵驗證）
    segs = {}
    for l in gzip.open(paths_["a2/observation_segments.jsonl.gz"], "rt", encoding="utf-8"):
        j = json.loads(l)
        if j["segment_id"] in segs:
            raise BuildError(f"segment 重複 {j['segment_id']}")
        segs[j["segment_id"]] = j
    inp["segs"] = segs
    # daily_view（上市全部列，含 in_table=0）
    dv = collections.defaultdict(list)
    seen = set()
    with gzip.open(paths_["a2/daily_view.csv.gz"], "rt", encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            if r["market"] != MKT:
                continue
            k = (r["date"], r["market"], r["code"], r["segment_id"])
            if k in seen:
                raise BuildError(f"daily_view 重複鍵 {k}")
            seen.add(k)
            s = segs.get(r["segment_id"])
            if s is None or s.get("market") != r["market"] or s.get("code") != r["code"]:
                raise BuildError(f"daily_view 區段外鍵不符 {k}")
            if r["halt_status"] not in KNOWN_HALT | NOT_HALT:
                raise BuildError(f"daily_view 停牌狀態不在值域 {k}：{r['halt_status']!r}")
            dv[(r["date"], r["code"])].append({"segment_id": r["segment_id"], "in_table": r["in_table"], "halt_status": r["halt_status"],
                                              "excluded": r["excluded_reasons"], "conflict": r["conflict_flags"],
                                              "possible_trade_day": r["possible_trade_day"]})
    del seen
    inp["dv"] = dv
    # quote_observation（上市）
    qo = {}
    with gzip.open(paths_["a2/quote_observation.csv.gz"], "rt", encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            if r["market"] != MKT:
                continue
            k = (r["date"], r["code"])
            if k in qo:
                raise BuildError(f"quote_observation 重複鍵 {k}")
            qo[k] = (r["name_on_date"], r["source_file"], r["source_sha256"])
    inp["qo"] = qo
    qbd = collections.defaultdict(list)
    for (d, c) in qo:
        qbd[d].append(c)
    inp["qo_by_date"] = {d: sorted(v) for d, v in qbd.items()}
    # 事件（缺 event_id 或外鍵懸空 → 建置失敗）
    ev = {}
    for l in gzip.open(paths_["a2/events.jsonl.gz"], "rt", encoding="utf-8"):
        j = json.loads(l)
        eid = j.get("event_id")
        if not eid:
            raise BuildError(f"事件缺 event_id：{json.dumps(j, ensure_ascii=False)[:200]}")
        if eid in ev:
            raise BuildError(f"事件重複 {eid}")
        t = j.get("type")
        refs = []
        if t in ("termination", "halt") and j.get("segment_id"):
            refs.append(j["segment_id"])
        if t == "termination" and not j.get("segment_id") and j.get("link") not in UNLINKED_TERM:
            raise BuildError(f"終止事件 {eid} 的連結狀態 {j.get('link')!r} 需有 segment_id 卻缺")
        if t == "transfer_candidate":
            refs += [j.get("from_segment"), j.get("to_segment")]
        if t == "identity_candidate":
            refs += list(j.get("segments") or [])
        for s in refs:
            if not s or s not in segs:
                raise BuildError(f"事件 {eid} 的區段外鍵懸空：{s!r}")
        ev[eid] = j
    inp["events"] = ev
    # 停牌涵蓋
    hc = {}
    for l in gzip.open(paths_["a2/halt_coverage.jsonl.gz"], "rt", encoding="utf-8"):
        j = json.loads(l)
        k = (j["market"], int(j["year"]))
        if k in hc:
            raise BuildError(f"halt_coverage 重複 {k}")
        hc[k] = j["coverage"]
    inp["halt_cov"] = hc
    # ISIN 快照
    isin = {}
    with gzip.open(isin_csv, "rt", encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            if r["market"] != MKT:
                continue
            if r["code"] in isin:
                raise BuildError(f"ISIN 上市代號重複 {r['code']}")
            isin[r["code"]] = r
    inp["isin"] = isin
    # F6
    st = {}
    with gzip.open(paths_["f6/official_read_status.csv.gz"], "rt", encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            if r["market"] != MKT:
                continue
            if r["date"] in st:
                raise BuildError(f"F6 讀取狀態重複 {r['date']}")
            st[r["date"]] = r["status"]
    inp["f6_status"] = st
    pan = collections.defaultdict(list)
    with gzip.open(paths_["f6/official_price_panel.csv.gz"], "rt", encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            if r["market"] == MKT:
                pan[(r["date"], r["code"])].append(r["price_fields_ok"])
    inp["panel"] = pan
    # 停牌原始檔（§2 例外：不符只降級）
    a2_inputs = {p.replace("/", "\\"): h for p, h in (a2man.get("inputs") or [])}
    hso = {}
    for y in HALT_YEARS:
        rel = os.path.join("twse_pc", "twse_raw", f"halt_{y}.json")
        p = os.path.join(DATA, rel)
        want = a2_inputs.get(rel.replace("/", "\\"))
        if not os.path.exists(p):
            hso[y] = (0, "file_missing", None); continue
        b = open(p, "rb").read(); h = sha_bytes(b)
        if want is None or h != want:
            hso[y] = (0, "sha_mismatch_with_a2", h); continue
        try:
            j = json.loads(b)
        except Exception as e:
            hso[y] = (0, f"parse_error:{type(e).__name__}", h); continue
        if not isinstance(j, dict):
            hso[y] = (0, "json_not_object", h); continue
        hso[y] = (1, "ok", h) if str(j.get("stat", "")).strip().lower() == "ok" else (0, "stat_not_ok", h)
    inp["halt_src"] = hso
    return inp


def price_ok(inp, d, code):
    v = inp["panel"].get((d, code), [])
    if not v:
        return 0, "price_row_missing"
    if len(v) > 1:
        return 0, "official_duplicate"
    return (1, "ok") if v[0] == "1" else (0, "price_fields_not_ok")


def halt_source_ok(inp, d):
    return inp["halt_src"].get(int(d[:4]), (0, "no_source_year", None))[0]


# ---------------- 區段層 ----------------
def snapshot_class(r):
    """快照分類（旗標 ok 時）：正向條件判普通股；明確非普通股；其餘無法分類 → pending。"""
    sec = r.get("section", "") or ""; cfi = r.get("cfi", "") or ""
    if any(w in sec for w in NONCOMMON_SECTIONS) or (cfi and not cfi.startswith("ES")):
        return "linked_noncommon"
    if sec == "股票" and cfi.startswith("ES"):
        return "linked_common"
    return "snapshot_pending"


def segment_facts(inp):
    """每個上市區段：全期身分原因、快照連結（區段層）、生命週期。全部屬回顧性。"""
    segs = {k: v for k, v in inp["segs"].items() if v.get("market") == MKT}
    by_code = collections.defaultdict(list)
    for sid, s in segs.items():
        by_code[s["code"]].append(sid)
    term_official = collections.defaultdict(list)   # 生命週期與 t_terminated：官方、連結該區段
    term_vendor = set()                             # 只供 §9 第 3 點參考報告：供應商終止、連結該區段
    term_window = collections.defaultdict(list)     # 快照衝突：同代號、任何證據等級、連到該代號上市區段或上市 no_segment
    xfer_by_code = collections.defaultdict(list)
    xfer_from = collections.defaultdict(list)
    codechg = collections.defaultdict(list)
    no_segment_terms = link_conflict_terms = 0
    for e in inp["events"].values():
        t = e.get("type")
        if t == "termination":
            sid = e.get("segment_id")
            if sid and e.get("link") != "no_segment" and sid in segs:
                if e.get("effective_date"):
                    term_window[segs[sid]["code"]].append(e)
                if e.get("evidence_level") == "OFFICIAL":
                    term_official[sid].append(e)
                elif e.get("evidence_level") == "VENDOR":
                    term_vendor.add(sid)
            elif not sid and e.get("link") == "no_segment" and e.get("market") == MKT:
                no_segment_terms += 1
                if e.get("effective_date"):
                    term_window[e.get("code")].append(e)
            elif not sid and e.get("link") == "link_conflict" and e.get("market") is None:
                link_conflict_terms += 1                    # 市場未定的連結衝突終止：保守計入同代號快照衝突
                if e.get("effective_date"):
                    term_window[e.get("code")].append(e)
        elif t == "transfer_candidate":
            fs, ts = e.get("from_segment"), e.get("to_segment")
            if fs in segs:
                xfer_from[fs].append(e)
            # 有 effective_date 用之；無日期的轉板候選以轉入區段 first_seen 為代理日期
            dated = bool(e.get("effective_date"))
            when = e["effective_date"] if dated else inp["segs"][ts]["first_seen"]
            for sid in (fs, ts):
                if sid in segs:
                    xfer_by_code[segs[sid]["code"]].append((when, dated, e))
        elif t == "code_change" and e.get("market") in (MKT, None):
            codechg[e.get("code")].append(e)
    seg_term_conflict = set(); lc_hit = set()
    for (d, c), rows in inp["dv"].items():
        for x in rows:
            if "TERMINATION_CONFLICT" in (x["excluded"] or ""):
                seg_term_conflict.add(x["segment_id"])
    out = {}
    for sid, s in segs.items():
        code = s["code"]
        idr = []
        if s.get("long_absence_alerts"):
            idr.append("long_absence")
        if len(by_code[code]) > 1:
            idr.append("code_multi_segment")
        if sid in seg_term_conflict:
            idr.append("termination_conflict")
        for e in term_official.get(sid, []):
            if e["effective_date"] <= s["last_seen"]:      # A2 以 d ≥ 生效日判衝突，含等號
                idr.append("terminated_on_or_before_last_seen")
        for e in xfer_from.get(sid, []):
            to = inp["segs"].get(e.get("to_segment") or "")
            if to and to.get("first_seen", "9999") <= s["last_seen"]:
                idr.append("transfer_overlap")
        conflict = []
        for e in term_window.get(code, []):
            if s["first_seen"] <= e["effective_date"] <= SNAP_DATE:
                conflict.append(f"termination:{e['event_id']}")
                if not e.get("segment_id") and e.get("link") == "link_conflict":
                    lc_hit.add(sid)
        for when, dated, e in xfer_by_code.get(code, []):
            if not dated and e.get("to_segment") == sid:   # 唯一例外：無日期且轉入本區段（代理日即本區段起點）
                continue
            if s["first_seen"] <= when <= SNAP_DATE:
                conflict.append(f"transfer:{e['event_id']}")
        for e in codechg.get(code, []):
            dd = e.get("effective_date") or e.get("date")
            if dd and s["first_seen"] <= dd <= SNAP_DATE:
                conflict.append(f"code_change:{e['event_id']}")
        if term_official.get(sid):
            life = "terminated"
        elif xfer_from.get(sid):
            life = "transferred_out"
        elif s["last_seen"] < LAST:
            life = "ended_unknown"
        else:
            life = "surviving"
        link_seg = (len(by_code[code]) == 1 and s["last_seen"] == LAST and not idr and not conflict)
        r = inp["isin"].get(code)
        out[sid] = {"code": code, "identity_reasons": idr, "event_conflict": conflict, "lifecycle": life,
                    "link_seg_ok": int(link_seg), "isin": r,
                    "terms": sorted(e["effective_date"] for e in term_official.get(sid, [])),
                    "vendor_term_ref": int(sid in term_vendor and not term_official.get(sid))}
    def lc_only(sid):
        f = out[sid]
        return (all(c_.startswith("termination:") and not inp["events"][c_.split(":", 1)[1]].get("segment_id")
                    and inp["events"][c_.split(":", 1)[1]].get("link") == "link_conflict" for c_ in f["event_conflict"])
                and not f["identity_reasons"] and len(by_code[f["code"]]) == 1 and segs[sid]["last_seen"] == LAST
                and f["isin"] is not None)
    return out, {"no_segment_terminations_twse": no_segment_terms, "link_conflict_terminations_market_unknown": link_conflict_terms,
                 "segments_hit_by_link_conflict_terminations": len(lc_hit),
                 "segments_snapshot_link_lost_only_by_link_conflict": sum(1 for sid in lc_hit if lc_only(sid)),
                 "segments_snapshot_link_lost_only_by_link_conflict_note": "區段層：快照有此碼、其餘區段連結條件皆成立，唯一衝突為 market 未定的 link_conflict 終止；逐列身分另計",
                 "segments_with_event_conflict": sum(1 for f in out.values() if f["event_conflict"])}


def row_snapshot(f, row_identity_ok):
    """§3.2 逐列快照狀態（優先序：absent → link_broken → pending → common／noncommon）。"""
    r = f["isin"]
    if r is None:
        return "snapshot_absent", 0
    link = int(f["link_seg_ok"] == 1 and row_identity_ok)
    if not link:
        return "link_broken", 0
    if r.get("flag") != "ok":
        return "snapshot_pending", 1
    return snapshot_class(r), 1


def t_lookup(rows_t, seg):
    """§7 t 日查找：rows_t＝daily_view (t, twse, code) 的列；回傳 (t_in_table, t_known_halt, 原因)。"""
    m = [x for x in rows_t if x["segment_id"] == seg]
    if len(m) == 1:
        return int(m[0]["in_table"] == "1"), int(known_halt(m[0]["halt_status"])), ""
    if not m:
        return 0, 0, "t_row_missing"
    return "unknown", "unknown", "t_ambiguous"


def tradeable(t_in, t_pok, t_halt, t_term):
    return int(t_in == 1 and t_pok == 1 and t_halt == 0 and t_term == 0)


# ---------------- 門檻函式（§9） ----------------
def eval_t1(d4_daily):
    okdays = sorted(d4_daily)
    if not okdays:
        return {"status": "not_computable", "reason": "no decision_state=ok day"}
    mean_all = sum(d4_daily.values()) / len(okdays)
    years, any_fail, any_nc = {}, False, False
    for y in FULL_YEARS:
        ds_ = [d4_daily[d] for d in okdays if d[:4] == y]
        if not ds_:
            years[y] = {"status": "not_computable"}; any_nc = True
        else:
            m = sum(ds_) / len(ds_); st_ = "pass" if m >= 400 else "fail"
            years[y] = {"status": st_, "mean_daily": round(m, 3), "days": len(ds_)}
            any_fail = any_fail or st_ == "fail"
    st1 = "fail" if (mean_all < 500 or any_fail) else ("not_computable" if any_nc else "pass")
    part = {}
    for y in ("2011", "2026"):
        ds_ = [d4_daily[d] for d in okdays if d[:4] == y]
        part[y] = round(sum(ds_) / len(ds_), 3) if ds_ else None
    return {"status": st1, "mean_daily_all": round(mean_all, 3), "ok_days": len(okdays), "years": years, "partial_years_report": part}


def day_diff(a, b):
    n3, n4 = len(a), len(b)
    dr = 0.0 if (n3 == 0 and n4 == 0) else (1.0 if (n3 == 0 or n4 == 0) else abs(n3 - n4) / max(n3, n4))
    jac = 1.0 if (not a and not b) else (0.0 if (not a or not b) else len(a & b) / len(a | b))
    return dr, jac


def eval_t2(s3, s4, obs_days):
    if not obs_days:
        return {"status": "not_computable", "reason": "no observation day"}
    good_d = good_j = 0; rows = []; emp = collections.Counter()
    for d in obs_days:
        a, b = s3.get(d, set()), s4.get(d, set())
        emp["both_empty" if not a and not b else ("one_empty" if not a or not b else "both_nonempty")] += 1
        dr, jac = day_diff(a, b)
        good_d += dr <= 0.05; good_j += jac >= 0.90
        rows.append((d, len(a), len(b), round(dr, 6), round(jac, 6)))
    sd, sj = good_d / len(obs_days), good_j / len(obs_days)
    return {"status": "pass" if (sd >= 0.95 and sj >= 0.95) else "fail", "days": len(obs_days),
            "diff_rate_day_share": round(sd, 6), "jaccard_day_share": round(sj, 6),
            "day_emptiness": {k: emp[k] for k in ("both_empty", "one_empty", "both_nonempty")},
            "worst_days": sorted(rows, key=lambda z: (z[4], -z[3]))[:20]}


def eval_t3(c):
    a, b, cc, d = c["d4_del"], c["d4_den"], c["c_del"], c["c_den"]
    share = lambda n, den: {"value": round(100.0 * n / den, 4), "zero_denominator": False} if den else {"value": None, "zero_denominator": True}
    base = {"counts": dict(c), "d4_share_pct": share(a, b), "candidate_share_pct": share(cc, d),
            "other_groups_pct": {"d4_transferred_out": share(c.get("d4_xfer", 0), b), "d4_ended_unknown": share(c.get("d4_unk", 0), b),
                                 "candidate_transferred_out": share(c.get("c_xfer", 0), d), "candidate_ended_unknown": share(c.get("c_unk", 0), d)},
            "vendor_reference": {"d4_vendor_terminated_pct": share(c.get("d4_vendor_ref", 0), b),
                                 "candidate_vendor_terminated_pct": share(c.get("c_vendor_ref", 0), d),
                                 "note": "供應商（非官方）終止事件連結之區段占比，只報告，不參與門檻判定"}}
    if b == 0 or d == 0:
        return {"status": "not_computable", "reason": "zero_denominator"} | base
    if cc == 0:
        return {"status": "not_computable", "reason": "no_official_delisted_in_candidates"} | base
    ok = abs(a * d - cc * b) * 100 <= 3 * b * d                 # 整數判定，避免浮點誤差
    return {"status": "pass" if ok else "fail", "abs_diff_pp_display": round(abs(100.0 * a / b - 100.0 * cc / d), 4)} | base


# ---------------- 建置 ----------------
DEV_COLS = ["date", "code", "segment_id", "a2_possible_trade_day", "a2_excluded_reasons", "a2_halt_status", "name_on_date",
            "identity_ok", "identity_reasons", "snapshot_state", "snapshot_link_ok", "snapshot_flag", "snapshot_cfi", "snapshot_section",
            "code_format_ok", "code_format_reason", "code_format_strength", "halt_state", "halt_source_ok", "halt_coverage",
            "hard_block_reasons", "S0", "S1", "S2", "S3", "S4", "S5", "price_ok", "price_ok_reason", "lifecycle", "rules_version", "retrospective_only"]
DEC_COLS = ["t", "t_minus_1", "code", "t1_source_file", "t1_source_sha256", "name_t1", "code_format_ok", "code_format_reason", "code_format_strength",
            "D4", "D3_retro", "assumption", "pit_level", "segment_t1", "lifecycle", "t_in_table", "t_price_ok", "t_known_halt", "t_terminated",
            "t_tradeable_evidence", "t_reasons", "retrospective_only", "rules_version"]
DAY_COLS = ["t", "t_minus_1", "decision_state", "t1_read_status", "candidates", "D4", "unmapped", "ambiguous_segment"]


def build(DATA, out_root, inp=None, now=None):
    stamp = (now or datetime.datetime.now(datetime.timezone.utc)).strftime("%Y%m%dT%H%M%SZ")
    out = os.path.join(out_root, f"{stamp}_{os.urandom(2).hex()}")
    os.makedirs(out_root, exist_ok=True)
    with locks.held(locks.dir_lock(out_root), wait_seconds=0):
        os.makedirs(out, exist_ok=False)
        jdump(THRESHOLDS, os.path.join(out, "thresholds.json"))   # §9：建置開始時鎖定
        th_sha = sha_file(os.path.join(out, "thresholds.json"))
        inp = inp or load_inputs(DATA)
        res = _build(DATA, out, inp, th_sha)
    return out, res


def observe_row(inp, sf, d, code, x):
    """觀測格單列判定（§3–§6）。"""
    seg = x["segment_id"]; f = sf[seg]
    name = (inp["qo"].get((d, code)) or ("", "", ""))[0]
    idr = list(f["identity_reasons"])
    if "identity_link_unconfirmed" in (x["conflict"] or ""):
        idr.append("row_identity_link_unconfirmed")
    identity_ok = int(not idr)
    snap, link = row_snapshot(f, identity_ok)
    fmt, fmt_r = code_format(code, name)
    hso = halt_source_ok(inp, d)
    cov = inp["halt_cov"].get((MKT, int(d[:4])), "none")
    if known_halt(x["halt_status"]):
        hs = "known_halt"
    elif d >= DEV_START and x["halt_status"] == "coverage_unknown" and hso == 1 and cov != "none":
        hs = "no_known_halt_in_source"
    else:
        hs = "unknown"
    exr = set((x["excluded"] or "").split(";")) - {""}
    hb = [r for r in ("EVENT_LINK_UNRESOLVED", "TERMINATION_CONFLICT", "HALT_END_UNKNOWN") if r in exr]
    if hs == "known_halt":
        hb.append("known_halt")
    hard_ok_p = not hb                                   # S2、S4（不讀快照）
    hard_ok = hard_ok_p and snap != "linked_noncommon"   # S1、S3、S5（§3.4 僅適用於使用快照者）
    a2_type_ok = "TYPE_UNKNOWN_ON_DATE" not in exr
    a2_halt_ok = "HALT_COVERAGE_UNKNOWN" not in exr and hs != "known_halt"
    relaxed_type = snap == "linked_common" or (identity_ok and fmt == 1)
    S = {"S0": int(x["possible_trade_day"] == "1"),
         "S1": int(hard_ok and a2_halt_ok and relaxed_type),
         "S2": int(hard_ok_p and a2_type_ok and hs == "no_known_halt_in_source"),
         "S3": int(hard_ok and hs == "no_known_halt_in_source" and relaxed_type),
         "S4": int(hard_ok_p and hs == "no_known_halt_in_source" and identity_ok and fmt == 1),
         "S5": int(hard_ok and hs == "no_known_halt_in_source" and snap == "linked_common")}
    r = f["isin"] or {}
    return {"name": name, "identity_ok": identity_ok, "idr": idr, "snap": snap, "link": link, "fmt": fmt, "fmt_r": fmt_r, "hso": hso,
            "cov": cov, "hs": hs, "hb": hb + (["snapshot_noncommon(S1/S3/S5)"] if snap == "linked_noncommon" else []), "S": S,
            "flag": r.get("flag", ""), "cfi": r.get("cfi", ""), "section": r.get("section", ""), "life": f["lifecycle"]}


def trial_gate(t1, t2, t3):
    """§9 第 5 點：三項皆 pass 才允許開發試驗。"""
    return all(t["status"] == "pass" for t in (t1, t2, t3))


def inclusion_path(v, o):
    """各變體實際使用的類型與停牌證據路徑（§6 判定式）。"""
    if v == "S0":
        return "a2_possible_trade_day", "a2_possible_trade_day"
    if v in ("S1", "S3"):
        tp = "snapshot_common" if o["snap"] == "linked_common" else "identity_and_code_format"
        return tp, ("a2_halt_ok" if v == "S1" else "no_known_halt_in_source")
    if v == "S2":
        return "a2_type_known", "no_known_halt_in_source"
    if v == "S4":
        return "identity_and_code_format", "no_known_halt_in_source"
    return "snapshot_common", "no_known_halt_in_source"


def _build(DATA, out, inp, th_sha):
    cal = inp["calendar"]
    calidx = {d: i for i, d in enumerate(cal)}
    sf, ev_stats = segment_facts(inp)
    dv, qo = inp["dv"], inp["qo"]
    # ---------- 觀測格 ----------
    w_dev = gz_writer(os.path.join(out, "dev_eligibility.csv.gz")); c_dev = csv.writer(w_dev); c_dev.writerow(DEV_COLS)
    obs_sets = {v: collections.defaultdict(set) for v in ("S3", "S4", "S5")}
    var_rows = collections.Counter(); var_year = collections.Counter(); reason_ct = collections.Counter()
    var_daily = collections.defaultdict(list)   # (變體, 年) -> [每日納入代號數]
    daily_codes = {}                             # 日 -> [S0..S5 每日納入不重複代號數]（開發期）
    incl_by = collections.Counter()              # (變體, 證據路徑) -> 開發期納入列數
    life_den = collections.Counter(); life_num = collections.Counter()
    life_den_all = collections.Counter(); life_num_all = collections.Counter()
    mis_num = mis_den = fmt_rows = 0; mis_codes_num = set(); mis_codes_den = set()
    in_rows = sorted(((d, c, x) for (d, c), rows in dv.items() for x in rows if x["in_table"] == "1"), key=lambda z: (z[0], z[1], z[2]["segment_id"]))
    cur_day, day_codes = None, None

    def flush_day(day, codes):
        if day is not None and day >= DEV_START:
            for v in VARIANTS:
                var_daily[(v, day[:4])].append(len(codes[v]))
            daily_codes[day] = [len(codes[v]) for v in VARIANTS]
    for d, code, x in in_rows:
        if d != cur_day:
            flush_day(cur_day, day_codes); cur_day, day_codes = d, {v: set() for v in VARIANTS}
        o = observe_row(inp, sf, d, code, x)
        S = o["S"]
        pok, pr = price_ok(inp, d, code)
        c_dev.writerow([d, code, x["segment_id"], x["possible_trade_day"], x["excluded"], x["halt_status"], o["name"], o["identity_ok"], ";".join(o["idr"]),
                        o["snap"], o["link"], o["flag"], o["cfi"], o["section"], o["fmt"], o["fmt_r"], CODE_FORMAT_STRENGTH, o["hs"], o["hso"], o["cov"],
                        ";".join(o["hb"]), S["S0"], S["S1"], S["S2"], S["S3"], S["S4"], S["S5"], pok, pr, o["life"], RULES_VERSION, 1])
        for v, val in S.items():
            if val:
                day_codes[v].add(code)
                var_rows[(v, "all")] += 1
                if d >= DEV_START:
                    var_rows[(v, "dev")] += 1; var_year[(v, d[:4])] += 1
        if d >= DEV_START:
            for v in ("S3", "S4", "S5"):
                if S[v]:
                    obs_sets[v][d].add(code)
            life_den[o["life"]] += 1
            for v, val in S.items():
                if val:
                    life_num[(v, o["life"])] += 1
                    incl_by[(v, "snapshot_state_desc=" + o["snap"])] += 1
                    tp, hp = inclusion_path(v, o)
                    incl_by[(v, "type_path=" + tp)] += 1; incl_by[(v, "halt_path=" + hp)] += 1
            for r_ in o["hb"]:
                reason_ct[f"hard_block={r_}"] += 1
            reason_ct[f"halt_state={o['hs']}"] += 1; reason_ct[f"snapshot_state={o['snap']}"] += 1; reason_ct[f"code_format={o['fmt_r']}"] += 1
            if not o["identity_ok"]:
                reason_ct["identity_not_ok"] += 1
        life_den_all[o["life"]] += 1
        for v, val in S.items():
            if val:
                life_num_all[(v, o["life"])] += 1
        if o["fmt"] == 1:
            fmt_rows += 1
            if o["snap"] in ("linked_common", "linked_noncommon"):
                mis_den += 1; mis_codes_den.add(code)
                if o["snap"] == "linked_noncommon":
                    mis_num += 1; mis_codes_num.add(code)
    flush_day(cur_day, day_codes)
    for day in cal:                                   # §8 日曆口徑：無觀測列的交易日記 0
        if day >= DEV_START and day not in daily_codes:
            for v in VARIANTS:
                var_daily[(v, day[:4])].append(0)
            daily_codes[day] = [0] * len(VARIANTS)
    gz_close(w_dev)
    # ---------- 決策格 ----------
    w_dec = gz_writer(os.path.join(out, "decision_eligibility.csv.gz")); c_dec = csv.writer(w_dec); c_dec.writerow(DEC_COLS)
    w_day = gz_writer(os.path.join(out, "decision_days.csv.gz")); c_day = csv.writer(w_day); c_day.writerow(DAY_COLS)
    day_state = collections.Counter(); day_state_dates = collections.defaultdict(list)
    d4_daily = {}; cand_rows = d4_rows = 0
    d4_year = collections.defaultdict(lambda: [0, 0]); d4_life = collections.defaultdict(lambda: [0, 0])
    unm = amb = d3_unknown = 0
    t3 = {"d4_del": 0, "d4_den": 0, "c_del": 0, "c_den": 0, "d4_xfer": 0, "d4_unk": 0, "c_xfer": 0, "c_unk": 0, "d4_vendor_ref": 0, "c_vendor_ref": 0}
    tr_ct = collections.Counter()
    for t in cal:
        if t < DEV_START:
            continue
        i = calidx[t]
        if i == 0:
            continue
        t1 = cal[i - 1]
        stt = inp["f6_status"].get(t1)
        ds = "f6_status_missing" if stt is None else ("no_decision_table_missing" if stt != "ok" else "ok")
        day_state[ds] += 1; day_state_dates[ds].append(t)
        if ds != "ok":
            c_day.writerow([t, t1, ds, stt if stt is not None else "", 0, 0, 0, 0]); continue
        n_c = n_d4 = n_un = n_amb = 0
        for code in inp["qo_by_date"].get(t1, []):
            name, src, ssha = qo[(t1, code)]
            fmt, fmt_r = code_format(code, name)
            D4 = fmt
            rows1 = dv.get((t1, code), [])
            if len(rows1) == 1:
                seg = rows1[0]["segment_id"]; life = sf[seg]["lifecycle"]
            else:
                seg = ""; life = "unmapped" if not rows1 else "ambiguous_segment"
            if seg:
                o1 = observe_row(inp, sf, t1, code, rows1[0])
                D3 = int(D4 == 1 and o1["snap"] != "linked_noncommon")
                tin, thalt, tr = t_lookup(dv.get((t, code), []), seg)
                tterm = int(any(e <= t for e in sf[seg]["terms"]))
                pk, prr = price_ok(inp, t, code)
                tpok = pk if tin == 1 else 0
                reasons = [r for r in [tr] if r]
                if tin == 0 and not tr:
                    reasons.append("t_not_in_table")
                if tin == 1 and tpok == 0:
                    reasons.append("t_price_not_ok:" + prr)
                if thalt == 1:
                    reasons.append("t_known_halt")
                if tterm == 1:
                    reasons.append("t_terminated")
            else:
                D3 = "unknown"; tin = thalt = tterm = "unknown"; tpok = 0; reasons = ["segment_unresolved"]
            ttr = tradeable(tin, tpok, thalt, tterm)
            if life == "unmapped":
                unm += 1; n_un += 1
            elif life == "ambiguous_segment":
                amb += 1; n_amb += 1
            if D3 == "unknown":
                d3_unknown += 1
            c_dec.writerow([t, t1, code, src, ssha, name, fmt, fmt_r, CODE_FORMAT_STRENGTH, D4, D3, ASSUMPTION, PIT_LEVEL, seg, life,
                            tin, tpok, thalt, tterm, ttr, ";".join(reasons), 1, RULES_VERSION])
            n_c += 1; n_d4 += D4
            d4_year[t[:4]][0] += D4; d4_year[t[:4]][1] += 1
            if life not in ("unmapped", "ambiguous_segment"):
                d4_life[life][0] += D4; d4_life[life][1] += 1
                t3["c_den"] += 1; t3["c_del"] += int(life == "terminated")
                t3["c_xfer"] += int(life == "transferred_out"); t3["c_unk"] += int(life == "ended_unknown")
                vref = sf[seg]["vendor_term_ref"]; t3["c_vendor_ref"] += vref
                if D4:
                    t3["d4_den"] += 1; t3["d4_del"] += int(life == "terminated")
                    t3["d4_xfer"] += int(life == "transferred_out"); t3["d4_unk"] += int(life == "ended_unknown"); t3["d4_vendor_ref"] += vref
            if D4:
                tr_ct["tradeable" if ttr else "not_tradeable"] += 1
        d4_daily[t] = n_d4; cand_rows += n_c; d4_rows += n_d4
        c_day.writerow([t, t1, ds, stt, n_c, n_d4, n_un, n_amb])
    gz_close(w_dec); gz_close(w_day)
    # ---------- 門檻（§9） ----------
    tres = {"thresholds_sha256": th_sha}
    tres["t1"] = eval_t1(d4_daily)
    obs_days = [d for d in cal if d >= DEV_START and inp["f6_status"].get(d) == "ok"]
    tres["t2"] = eval_t2(obs_sets["S3"], obs_sets["S4"], obs_days)
    tres["t3"] = eval_t3(t3) | {"excluded_unmapped": unm, "excluded_ambiguous": amb}
    tres["dev_trial_allowed"] = trial_gate(tres["t1"], tres["t2"], tres["t3"])
    jdump(tres, os.path.join(out, "threshold_result.json"))
    # ---------- 報告（§8） ----------
    two_way = {}
    for a_, b_ in (("S3", "S4"), ("S3", "S5"), ("S4", "S5")):
        more = less = 0
        for d in set(obs_sets[a_]) | set(obs_sets[b_]):
            A, B = obs_sets[a_].get(d, set()), obs_sets[b_].get(d, set())
            more += len(A - B); less += len(B - A)
        two_way[f"{a_}_minus_{b_}"] = more; two_way[f"{b_}_minus_{a_}"] = less

    def ret(num, den):
        return {g: {v: ratio(num[(v, g)], den[g]) for v in VARIANTS} | {"denominator_rows": den[g]} for g in LIFECYCLE}
    loss = {
        "rules_version": RULES_VERSION, "code_version": CODE_VERSION, "dev_period": [DEV_START, LAST],
        "observation": {"rows_in_table_all": len(in_rows), "rows_in_table_dev": sum(life_den.values()),
                        "variant_rows": {f"{v}:{p}": var_rows[(v, p)] for v in VARIANTS for p in ("all", "dev")},
                        "variant_rows_by_year": {f"{v}:{y}": var_year[(v, y)] for v in VARIANTS for y in DEV_YEARS},
                        "variant_mean_daily_codes_by_year": {f"{v}:{y}": (round(sum(var_daily[(v, y)]) / len(var_daily[(v, y)]), 3) if var_daily[(v, y)] else None)
                                                             for v in VARIANTS for y in DEV_YEARS},
                        "reasons_dev": dict(sorted(reason_ct.items())), "two_way_code_days": two_way,
                        "variant_daily_codes": {"columns": list(VARIANTS), "days": dict(sorted(daily_codes.items()))},
                        "variant_included_rows_by_evidence_dev": {f"{v}|{k}": n for (v, k), n in sorted(incl_by.items())},
                        "lifecycle_retention_dev": ret(life_num, life_den), "lifecycle_retention_all": ret(life_num_all, life_den_all)},
        "decision": {"day_states": {k: day_state[k] for k in ("ok", "no_decision_table_missing", "f6_status_missing")},
                     "day_state_dates": {k: day_state_dates[k] for k in ("ok", "no_decision_table_missing", "f6_status_missing")},
                     "candidate_rows": cand_rows, "d4_rows": d4_rows, "d4_retention_overall": ratio(d4_rows, cand_rows),
                     "d4_retention_by_year": {y: ratio(d4_year[y][0], d4_year[y][1]) for y in DEV_YEARS},
                     "d4_retention_by_lifecycle": {g: ratio(d4_life[g][0], d4_life[g][1]) for g in LIFECYCLE},
                     "unmapped": unm, "ambiguous_segment": amb, "d3_retro_unknown": d3_unknown, "d4_handoff_tradeable": dict(tr_ct)},
        "code_format_misinclusion": {"rows_numerator": mis_num, "rows_denominator": mis_den, "rate_rows": ratio(mis_num, mis_den),
                                     "codes_numerator": len(mis_codes_num), "codes_denominator": len(mis_codes_den),
                                     "verifiable_coverage_rows": ratio(mis_den, fmt_rows), "strength": CODE_FORMAT_STRENGTH,
                                     "note": "只代表可核對子集，不能代表整個 D4 的誤納率"},
        "halt_source": {str(y): {"ok": v[0], "reason": v[1], "sha256": v[2]} for y, v in sorted(inp["halt_src"].items())},
        "events": ev_stats,
        "lifecycle_segments": dict(sorted(collections.Counter(f["lifecycle"] for f in sf.values()).items())),
    }
    jdump(loss, os.path.join(out, "loss_report.json"))
    # ---------- MANIFEST ----------
    here = os.path.dirname(os.path.abspath(__file__))
    git, git_err, dirty = None, None, None
    try:
        p = subprocess.run(["git", "-C", here, "rev-parse", "HEAD"], capture_output=True, text=True)
        if p.returncode != 0 or not p.stdout.strip():
            git_err = (p.stderr or "rev-parse 失敗").strip()[:300]
        else:
            git = p.stdout.strip()
        q = subprocess.run(["git", "-C", here, "status", "--porcelain", "--", "evidence_tier.py"], capture_output=True, text=True)
        if q.returncode == 0:
            dirty = bool(q.stdout.strip())
        else:
            git_err = ((git_err + "；") if git_err else "") + "status: " + ((q.stderr or "git status 失敗").strip()[:300])
    except Exception as e:
        git_err = f"{type(e).__name__}: {e}"
    man = {"build_time_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(), "build_dir": os.path.basename(out),
           "rules": "docs/research/F26_P2_RULES_20261118.md v11", "rules_version": RULES_VERSION, "code_version": CODE_VERSION,
           "a2_build": A2_BUILD, "f6_build": F6_BUILD, "isin_build": ISIN_BUILD, "calendar_short": CAL_SHORT,
           "inputs_sha256": inp["hashes"], "halt_source_sha256": {str(y): v[2] for y, v in sorted(inp["halt_src"].items())},
           "thresholds_sha256": th_sha, "code_sha256": {f: sha_file(os.path.join(here, f)) for f in ("evidence_tier.py", "locks.py", "cal_util.py")},
           "git_commit": git, "git_error": git_err, "evidence_tier_uncommitted": dirty,
           "outputs": {f: sha_file(os.path.join(out, f)) for f in sorted(os.listdir(out))}}
    jdump(man, os.path.join(out, "MANIFEST.json"))
    return {"threshold_result": tres, "loss": loss}


def main():
    import paths
    out, res = build(paths.DATA, os.path.join(paths.DATA, "derived", "evidence_tier"))
    print("建置完成：", out)
    print(json.dumps({k: (res["threshold_result"][k].get("status") if isinstance(res["threshold_result"][k], dict) else res["threshold_result"][k])
                      for k in ("t1", "t2", "t3", "dev_trial_allowed")}, ensure_ascii=False))


if __name__ == "__main__":
    main()
