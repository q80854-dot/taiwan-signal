"""OPS-1227-DATA-QUALITY：資料品質紀錄與顯示口徑。全部離線，不改選股輸入。"""
import json
import types
from datetime import date, datetime, timedelta, timezone

import pytest

import data_fetcher as df
import inst_dealer
from state_store import store

TPE = timezone(timedelta(hours=8))


# ── 4. 自營商買賣超：全站同一個算法 ──
def _t86_row(code, foreign, trust, dealer):
    r = ["0"] * 19
    r[0], r[1], r[4], r[10], r[18] = code, "測試", f"{foreign:,}", f"{trust:,}", f"{foreign + trust + dealer:,}"
    return r


@pytest.fixture
def inst_db():
    with store._conn() as c:
        c.execute("DELETE FROM inst_daily")
    yield store
    with store._conn() as c:
        c.execute("DELETE FROM inst_daily")


def test_dealer_from_shares_and_from_row():
    # 外資 1,400、投信 1,400、自營 600 股：合計 3,400 → 3 張；用張數相減是 3−1−1＝1，用股數是 0.6 張 → 1
    assert inst_dealer.from_shares(3400, 1400, 1400) == 1
    # 外資 1,400、投信 1,400、自營 200：合計 3,000 → 3 張；張數相減得 1，實際 0.2 張 → 0
    assert inst_dealer.from_shares(3000, 1400, 1400) == 0
    assert inst_dealer.from_shares(-500, 0, 0) == -1 and inst_dealer.from_shares(None, 0, 0) is None
    row = {"foreign_net": 1, "trust_net": 1, "total_net": 3}
    assert inst_dealer.of(dict(row, dealer_net=0)) == 0 and not inst_dealer.derived(dict(row, dealer_net=0))
    assert inst_dealer.of(row) == 1 and inst_dealer.derived(row)
    assert inst_dealer.of(dict(row, trust_net=None)) is None


def test_every_dealer_display_agrees_with_rank(inst_db):
    parsed = df._t86_parse([_t86_row("2330", 1400, 1400, 200), _t86_row("2317", -2600, 0, 200)])
    want = {c: v["dealer_net"] for c, v in parsed.items()}                 # 排行用的數字
    assert want == {"2330": 0, "2317": 0}
    assert inst_db.upsert_inst_daily("2026-12-24", parsed) == 2
    assert {c: inst_dealer.of(v) for c, v in inst_db.get_inst_day("2026-12-24").items()} == want
    assert {r["code"]: inst_dealer.of(r) for r in inst_db.get_inst_since("2026-12-24")} == want
    assert {r["code"]: int(r["d"]) for r in inst_db.get_inst_sums(["2026-12-24"])} == want
    assert inst_db.get_market_inst_flow(5)[0]["dealer"] == 0
    assert inst_db.get_inst_raw_debug(5)["agg"]["dealer"] == 0
    assert df._inst_from_db("20261224")["2330"]["dealer_net"] == 0          # 資料庫備援也帶得到


def test_dealer_missing_column_value_falls_back_and_correction_clears_it(inst_db):
    inst_db.upsert_inst_daily("2026-12-23", {"2330": {"name": "x", "foreign_net": 1, "trust_net": 1, "total_net": 3, "dealer_net": 0}})
    inst_db.upsert_inst_daily("2026-12-23", {"2330": {"name": "x", "foreign_net": 1, "trust_net": 1, "total_net": 5}})
    v = inst_db.get_inst_day("2026-12-23")["2330"]
    assert v["dealer_net"] is None and inst_dealer.of(v) == 3              # 更正後不留舊的自營商
    assert int(inst_db.get_inst_sums(["2026-12-23"])[0]["d"]) == 3


def test_selection_modules_do_not_use_dealer():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    for f in ("scanner.py", "signal_engine.py", "risk_manager.py", "fund_score.py", "regime.py"):
        t = (root / f).read_text(encoding="utf-8")
        assert "dealer" not in t and "inst_dealer" not in t, f


# ── 5. Yahoo：空表其實是連不上時，健康紀錄要寫對；回傳值與熔斷預設不變 ──
class _Resp:
    def __init__(self, code):
        self.status_code, self.text = code, "x"

    def json(self):
        if self.status_code == 404:
            return {"chart": {"result": None, "error": {"code": "Not Found", "description": "No data found, symbol may be delisted"}}}
        return {"chart": {"result": None, "error": {"code": "Unauthorized", "description": "Invalid Crumb"}}}


@pytest.fixture
def yahoo(monkeypatch):
    pytest.importorskip("yfinance")
    from yfinance.data import YfData
    import source_health
    rec = []
    monkeypatch.setattr(source_health, "record", lambda url, ok, ms, code=None, err=None, hint=None: rec.append((ok, str(err or ""))))
    monkeypatch.delenv("YF_TRIP_ON_EMPTY", raising=False)
    # yfinance 每個程序頭兩次查不到時區時會多問一次個股資料，那條路會直接丟例外；設成已用完，結果才不看這項測試排第幾個跑
    monkeypatch.setattr("yfinance.base._tz_info_fetch_ctr", 2, raising=False)
    df._YF_CB.update(fails=0, until=0.0)

    def run(result, n=5):
        def get(self, *a, **k):
            if isinstance(result, Exception):
                raise result
            return _Resp(result)
        monkeypatch.setattr(YfData, "get", get)
        monkeypatch.setattr(YfData, "cache_get", get)
        out = []
        for _ in range(n):
            out.append(df._yf_history("2330.TW", period="5d", interval="1d"))
        return out, rec
    yield run
    df._YF_CB.update(fails=0, until=0.0)


@pytest.mark.parametrize("failure", [TimeoutError("Operation timed out"), ConnectionError("connection refused"), 401, 503])
def test_yahoo_empty_because_of_connection_is_recorded_down(yahoo, failure):
    out, rec = yahoo(failure)
    assert rec and all(not ok for ok, _ in rec) and rec[0][1]
    assert all(h is not None and h.empty for h in out)                     # 回傳值與修正前相同：空表，不是 None
    assert not df.yahoo_circuit_open() and df._YF_CB["fails"] == 0         # 預設不提早跳閘（會改變掃描讀到的 K 線）


def test_yahoo_unknown_symbol_is_still_reachable(yahoo):
    out, rec = yahoo(404)
    assert rec and all(ok for ok, _ in rec) and not df.yahoo_circuit_open()


def test_yahoo_trip_on_empty_only_when_switched_on(yahoo, monkeypatch):
    monkeypatch.setenv("YF_TRIP_ON_EMPTY", "1")
    out, _ = yahoo(TimeoutError("Operation timed out"))
    assert df.yahoo_circuit_open() and out[-1] is None


# ── 1. 官方末棒 vs 覆蓋它的來源 ──
NOW = datetime(2026, 12, 25, 7, 27, tzinfo=TPE)


def _quote(code, o, h, lo, c, shares, day="1151224"):
    return {"Date": day, "Code": code, "Name": code, "TradeVolume": str(shares), "OpeningPrice": str(o), "HighestPrice": str(h),
            "LowestPrice": str(lo), "ClosingPrice": str(c), "Change": "0", "Transaction": "1"}


def _bar(o, h, lo, c, v, src="yfinance", day="2026-12-24"):
    return {"date": day, "open": o, "high": h, "low": lo, "close": c, "volume": v, "is_final": 1, "session": "regular",
            "source": src, "source_time": "2026-12-25T06:01:00+08:00"}


@pytest.fixture
def engine_db():
    from engine import bardiff, store as es
    es.ensure()

    def wipe():
        with store._conn() as c:
            for t in ("engine_raw", "engine_capture", "engine_day", "engine_change", "engine_bar_diff", "ohlcv_bars"):
                c.execute(f"DELETE FROM {t}")
        store.set_meta(bardiff.KEY, [])
    wipe()
    yield es
    wipe()


def _save_quotes(rows, monkeypatch, at=datetime(2026, 12, 24, 22, 50, tzinfo=TPE)):
    from engine import catalog, observe, transport
    monkeypatch.setattr(observe, "is_trading", lambda d: d.weekday() < 5)
    body = json.dumps(rows, ensure_ascii=False).encode()
    return observe.capture(catalog.get("tse_quote"), date(2026, 12, 24), "2250", at,
                           lambda name, url: transport.Response(body, 200, url, 5, name, {}))


def test_bar_diff_records_what_replaced_the_official_bar(engine_db, monkeypatch):
    from engine import bardiff, report
    monkeypatch.setattr(bardiff, "_ex_codes", lambda d, t: {"9999"})
    _save_quotes([_quote("1101", 105, 106, 104, 105.8, 5_001_000), _quote("1102", 50, 51, 49, 50, 1_000_000),
                  _quote("1103", 100, 102, 99, 101, 1_000_000), _quote("9999", 10, 10, 10, 10, 1000),
                  _quote("1104", 20, 21, 19, 20, 3_000_000), _quote("1105", 30, 30, 30, 30, 9000)], monkeypatch)
    before = {"1101.TW": _bar(105, 106, 104, 105.91, 5000), "1102.TW": _bar(50, 51, 49, 50, 900),
              "1103.TW": _bar(95, 96.9, 94.05, 95.95, 1000), "9999.TW": _bar(9, 9, 9, 9, 1),
              "1104.TW": _bar(20, 21, 19, 20, 3000, "TWSE_OPENAPI"), "1105.TW": _bar(30, 30, 30, 30, 9), "1106.TW": _bar(1, 1, 1, 1, 1)}
    for t, b in before.items():
        store.upsert_ohlcv_bars(t, "daily", [b])
    bars0 = {t: store.get_cached_ohlcv_bars(t, "daily") for t in before}
    y = bardiff.run(NOW)[0]["by_source"]["yfinance"]
    assert {k: y[k] for k in ("n", "same", "price", "volume", "scaled", "ex", "no_official")} == \
        {"n": 6, "same": 1, "price": 1, "volume": 1, "scaled": 1, "ex": 1, "no_official": 1}
    assert y["close_max_pct"] == round(0.11 / 105.8 * 100, 3)
    assert {t: store.get_cached_ohlcv_bars(t, "daily") for t in before} == bars0          # 只記錄，K 線不變
    s = report.summary()["bar_diff"]
    assert [(r["ticker"], r["official_close"], r["stored_close"], r["official_volume"], r["stored_volume"]) for r in s["top"]] == \
        [("1101.TW", 105.8, 105.91, 5001, 5000)]
    assert s["days"][0]["by_source"]["TWSE_OPENAPI"]["same"] == 1
    bardiff.run(NOW + timedelta(hours=1))                                                 # 重跑不重複、保留第一次看到的時間
    with store._conn() as c:
        r = [dict(x) for x in c.execute("SELECT * FROM engine_bar_diff ORDER BY ticker").fetchall()]
    assert [x["ticker"] for x in r] == ["1101.TW", "1102.TW", "1103.TW"] and r[0]["first_seen"] < r[0]["last_seen"]
    bardiff.run(NOW + timedelta(days=bardiff.KEEP_DAYS + 5))                              # 過保留期限就清掉
    with store._conn() as c:
        assert c.execute("SELECT COUNT(*) AS n FROM engine_bar_diff").fetchone()["n"] == 0


def test_bar_diff_without_official_file_does_nothing(engine_db):
    from engine import bardiff
    store.upsert_ohlcv_bars("1101.TW", "daily", [_bar(1, 1, 1, 1, 1)])
    assert bardiff.run(NOW) == [] and bardiff.snapshot()["days"] == []


def test_bar_diff_reads_ex_dates_from_archive():
    import base64
    import gzip
    import research_archive as ra
    from engine import bardiff
    ra.ensure_table()
    body = json.dumps([{"Date": "1151225", "Code": "1101"}, {"Date": "1160107", "Code": "1102"}, {"Date": "1151224", "Code": "1103"}])
    with store._conn() as c:
        c.execute("DELETE FROM research_snapshots WHERE source='twse_exright_preview'")
    assert bardiff._ex_codes("2026-12-24", "2026-12-26") == set()
    with store._conn() as c:
        c.execute("INSERT INTO research_snapshots(snap_date,source,status,content_gz_b64,fetched_at) VALUES(?,?,?,?,?)",
                  ("2026-12-23", "twse_exright_preview", "ok", base64.b64encode(gzip.compress(body.encode())).decode(), "2026-12-23T18:40:00"))
    try:
        assert bardiff._ex_codes("2026-12-24", "2026-12-26") == {"1101"}      # 只算資料日之後、到今天為止已除權息的
    finally:
        with store._conn() as c:
            c.execute("DELETE FROM research_snapshots WHERE source='twse_exright_preview'")


# ── 2. 第二層規則：內容合不合理（只記錄）。欄位名取自 2026-12-24 官方回應 ──
def _P(rows):
    from engine import parse
    return parse.Parsed("2026-12-24", rows, len(rows), 0, None)


def test_blank_prices_are_flagged_but_normal_no_trade_is_not():
    from engine import expect, rules
    rows = {str(i): {"ClosingPrice": "10", "TradeVolume": "5000"} for i in range(1000, 1050)}
    rows["1000"] = {"ClosingPrice": "", "TradeVolume": ""}
    v = rules.values_ok(expect.Verdict("complete"), _P(rows), "ClosingPrice", "TradeVolume")
    assert v.status == "complete" and v.explained == {"當日沒有收盤價": ["1000"]}
    for i in range(1001, 1011):
        rows[str(i)]["ClosingPrice"] = "----"
    v = rules.values_ok(expect.Verdict("complete"), _P(rows), "ClosingPrice", "TradeVolume")
    assert v.status == "partial" and len(v.explained["有整張成交量卻沒有收盤價"]) == 10


def test_revenue_blank_is_missing_but_zero_is_a_value():
    from engine import rules
    f = "營業收入-當月營收"
    rows = {str(i): {f: "5"} for i in range(100)}
    rows["1"][f] = "0"
    assert rules.content_checks("revenue_tse", _P(rows), list)["status"] == "complete"
    rows["2"][f] = ""
    r = rules.content_checks("revenue_tse", _P(rows), list)
    assert r["status"] == "gaps" and r["missing"] == ["2"]


def test_truncated_otc_inst_is_partial():
    from engine import rules
    p = _P({str(i): {} for i in range(436)})
    assert rules.content_checks("inst_otc", p, lambda: [872, 870, 880])["status"] == "partial"
    assert rules.content_checks("inst_otc", p, lambda: [440, 430, 450])["status"] == "complete"
    assert rules.content_checks("inst_otc", p, lambda: [872])["status"] == "unverified"


def test_margin_balance_equation_both_markets():
    from engine import catalog, parse, rules
    names = ["代號", "名稱", "買進", "賣出", "現金償還", "前日餘額", "今日餘額", "次一營業日限額", "買進", "賣出", "現券償還", "前日餘額",
             "今日餘額", "次一營業日限額", "資券互抵", "註記"]
    row = ["00400A", "主動國泰動能高息", "617", "139", "0", "13,041", "13,519", "623,035", "0", "0", "0", "7", "7", "623,035", "3", " "]
    body = lambda r: json.dumps({"stat": "OK", "date": "20261224", "tables": [{}, {"fields": names, "data": [r]}]}, ensure_ascii=False).encode()
    ck = lambda r: rules.content_checks("margin_tse", parse.parse(catalog.get("margin_tse"), body(r)), list)
    assert ck(row)["status"] == "complete"
    assert ck(row[:12] + ["9"] + row[13:])["explained"]["融券餘額等式不成立"]["codes"] == ["00400A"]
    otc = {"Date": "1151224", "SecuritiesCompanyCode": "00411A", "MarginPurchaseBalancePreviousDay": "26165", "MarginPurchase": "80",
           "MarginSales": "42", "CashRedemption": "0", "MarginPurchaseBalance": "26203", "ShortSaleBalancePreviousDay": "1", "ShortSale": "20",
           "ShortConvering": "0", "StockRedemption": "0", "ShortSaleBalance": "21"}
    co = lambda r: rules.content_checks("margin_otc", parse.parse(catalog.get("margin_otc"), json.dumps([r]).encode()), list)["status"]
    assert co(otc) == "complete" and co(dict(otc, MarginPurchaseBalance="26303")) == "partial"
    assert co({k: v for k, v in otc.items() if k != "CashRedemption"}) == "unverified"      # 欄位改名：不當成成立


def test_ladder():
    from engine import rules
    g = {str(i): 10 for i in range(1, 16)}
    g.update({"16": 5, "17": 145})
    assert rules.judge_ladder({"2330": g}, {"2330"}).status == "complete"
    assert rules.judge_ladder({"2330": g}, {"2330", "2317"}).missing == ["2317"]
    assert rules.judge_ladder({"2330": dict(g, **{"17": 140})}, {"2330"}).status == "partial"
    assert rules.judge_ladder({"2330": {k: v for k, v in g.items() if k != "9"}}, {"2330"}).status == "partial"
    assert rules.judge_ladder({"2330": g}, None).status == "unverified" and rules.judge_ladder({}, {"2330"}).status == "partial"


def test_statement_missing_table_and_deadline():
    from engine import expect, rules
    wk = lambda d: d.weekday() < 5
    assert rules.statement_deadline(2026, 3, wk) == date(2026, 11, 16) and rules.statement_deadline(2026, 4, wk) == date(2027, 3, 31)
    co = [expect.Company("1101", "1962-02-09"), expect.Company("2801", None), expect.Company("9105", None), expect.Company("7000", "2026-12-01")]
    a = (("ci", "basi"), co, date(2026, 12, 27), date(2026, 11, 16), "2026-09-30")
    v = rules.judge_statement({"ci": {"1101"}, "basi": {"2801"}}, *a)
    assert v.status == "complete" and v.explained == {"存託憑證": ["9105"], "季底後才上市（櫃）": ["7000"]}
    assert rules.judge_statement({"ci": {"1101"}}, *a).status == "partial"                       # 沒抓到的表
    assert rules.judge_statement({"ci": {"1101"}, "basi": set()}, *a).missing == ["2801"]
    assert rules.judge_statement({"ci": {"1101"}, "basi": set()}, a[0], co, date(2026, 11, 1), a[3], a[4]).status == "collecting"
    assert rules.judge_statement({"ci": set()}, a[0], [], *a[2:]).status == "unverified"


def test_events_placeholder_empty_failed_and_vanished():
    from engine import parse, rules
    f = lambda rows, prev=None, tbd=None: rules.judge_events(rows, "Code", "Date", parse.to_date, "2026-12-24", prev, tbd)
    ph = [{"Number": "0", "Code": "", "Name": "", "Date": ""}]
    assert f(ph).status == "complete" and "沒有事件" in f(ph).notes[0]
    assert f([]).status == "unverified" and f(None).status == "unverified" and f([{"X": 1}]).status == "partial"
    a, b, c = ({"Code": "1101", "Date": "1160107"}, {"Code": "1102", "Date": "1151223"}, {"Code": "1103", "Date": "1160105"})
    assert f([c], [a, b, c]).missing == ["1101|2027-01-07"]                                       # 已過期的消失不算
    from engine.checks import _cash_tbd
    v = f([dict(a, Exdividend="息", CashDividend=""), dict(c, Exdividend="權", CashDividend="")], None, _cash_tbd)
    assert v.status == "complete" and v.explained["金額待公告"] == ["1101"]                        # 純除權沒有現金股利，不算待公告


def test_series_gap_and_overdue():
    from engine import rules
    from engine.checks import _gap_ok
    m = _gap_ok("M")
    assert rules.judge_series(["2026-09", "2026-10", "2026-11"], None, date(2026, 12, 27), m).status == "complete"
    assert rules.judge_series(["2025-11", "2025-12", "2026-01"], None, date(2026, 12, 27), m).status == "complete"
    v = rules.judge_series(["2026-08", "2026-10"], None, date(2026, 12, 27), m)
    assert v.status == "gaps" and v.missing == ["2026-08→2026-10"]
    assert rules.judge_series(["2026-09"], date(2026, 12, 10), date(2026, 12, 10), m).status == "complete"
    assert rules.judge_series(["2026-09"], date(2026, 12, 10), date(2026, 12, 11), m).status == "gaps"
    assert rules.judge_series([], None, date(2026, 12, 27), m).status == "unverified"
    v = rules.judge_series(["2025-09", "2025-11", "2025-12"], None, date(2026, 12, 27), m, ("2025-10",))
    assert v.status == "complete" and not v.missing and v.explained == {"官方沒有公布": ["2025-10"]}
    v = rules.judge_series(["2025-08", "2025-11"], None, date(2026, 12, 27), m, ("2025-10",))      # 9 月是真的漏
    assert v.status == "gaps" and v.missing == ["2025-08→2025-11"] and not v.explained
    assert _gap_ok("D")("2026-02-13", "2026-02-23") and not _gap_ok("D")("2026-02-01", "2026-02-20")


def test_log_line_says_why():
    from engine.observe import _why
    assert _why({"status": "error", "error": "http: HTTP 503"}) == "［http: HTTP 503］"
    assert _why({"status": "gaps", "missing": 1, "persistent": 1, "codes": ["1111", "2222"]}) == " 缺2（1111、2222）"
    assert _why({"status": "complete", "missing": 0, "persistent": 0, "codes": []}) == ""


def test_index_members_and_values():
    from engine import rules
    pts, chg = {"發行量加權股價指數": 41540.04, "水泥類指數": 150.0, "電子類兩倍槓桿指數": 9.0}, {"電子類兩倍槓桿指數": 18.0}
    assert rules.judge_index(pts, set(pts), chg).status == "complete"
    assert rules.judge_index(pts, None, chg).status == "unverified"
    assert rules.judge_index({k: v for k, v in pts.items() if k != "水泥類指數"}, set(pts), chg).missing == ["水泥類指數"]
    assert rules.judge_index(dict(pts, 水泥類指數=0), set(pts), chg).status == "partial"
    assert rules.judge_index(pts, set(pts), dict(chg, 水泥類指數=-11.0)).explained == {"數值異常": ["水泥類指數"]}


def test_rounds_uses_full_list_as_denominator():
    from engine import rules
    r = rules.judge_rounds({"a": 0, "b": 420, "c": 421, "d": None}, 420)
    assert r == {"n": 4, "in_time": 2, "rate": 0.5, "none": ["d"]}
    assert rules.judge_rounds({}, 420)["rate"] is None


def test_corporate_action_and_quality():
    from engine import rules
    f = rules.corporate_action
    assert f(100, 300, False, True).startswith("可能是減資") and f(100, 95, True, False) == "除權息"
    assert f(100, 100, False, False) is None and f(None, 100, False, True) is None and "原因不明" in f(100, 97, False, False)
    q = rules.quality
    assert [q("complete", True, False, False), q("complete", False, False, False), q("complete", True, False, True), q("gaps", True, False, False),
            q("not_published", False, True, False), q("not_published", False, False, False), q("error", False, False, False)] == \
        ["available", "pending", "degraded", "degraded", "pending", "missing", "missing"]


def test_capture_keeps_status_and_records_content_check(engine_db, monkeypatch):
    from engine import report
    _save_quotes([dict(_quote(str(1000 + i), 1, 1, 1, 1, 1000), ClosingPrice="" if i < 5 else "1") for i in range(20)], monkeypatch)
    d = engine_db.day("tse_quote", "2026-12-24")
    assert d["status"] == "unverified" and d["detail"]["rules"]["status"] == "partial"             # 原判定不變，內容問題另外記
    x = next(x for x in report.datasets() if x["key"] == "tse_quote")["last"]
    assert x["rules"]["status"] == "partial" and x["quality"] == "degraded"


@pytest.fixture
def checks_db(engine_db, monkeypatch):
    import research_archive as ra
    from engine import checks, observe
    monkeypatch.setenv("DATA_ENGINE_OBSERVE", "1")
    monkeypatch.setattr(observe, "is_trading", lambda d: d.weekday() < 5)
    ra.ensure_table()

    def wipe():
        with store._conn() as c:
            c.execute("DELETE FROM research_snapshots")
        for k in (checks.KEY, checks.KEY_FIN, checks.KEY_IDX, checks.KEY_ROUNDS):
            store.set_meta(k, {})
        checks._seen.update(day=None, at={})

    def save(source, body, day="2026-12-24", status="ok"):
        import base64
        import gzip
        raw = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode()
        with store._conn() as c:
            c.execute("INSERT INTO research_snapshots(snap_date,source,status,content_gz_b64,fetched_at) VALUES(?,?,?,?,?)",
                      (day, source, status, base64.b64encode(gzip.compress(raw)).decode() if status == "ok" else None, day))
    wipe()
    yield checks, save
    wipe()


def test_checks_run_on_saved_files_without_network(checks_db, monkeypatch):
    import requests
    checks, save = checks_db
    monkeypatch.setattr(requests, "get", lambda *a, **k: pytest.fail("不可連外"))
    save("twse_notice", [{"Number": "0", "Code": "", "Date": ""}])
    save("tpex_notice", [{"Date": "1151224", "SecuritiesCompanyCode": "3081"}])
    save("tpex_notice", b"", status="error")
    save("twse_exright_preview", [{"Date": "1160107", "Code": "1101", "Exdividend": "息", "CashDividend": "1"}], day="2026-12-23")
    save("twse_exright_preview", [{"Date": "1160108", "Code": "1102", "Exdividend": "息", "CashDividend": ""}])
    ex = lambda c, d, cash: {"ExRrightsExDividendDate": d, "SecuritiesCompanyCode": c, "ExRrightsExDividend": "除息", "CashDividend": cash}
    save("tpex_exright_preview", [ex("6101", "1160107", "1"), ex("6102", "1151222", "1")], day="2026-12-23")
    save("tpex_exright_preview", [ex("6103", "1160108", "")])
    save("twse_company", [{"公司代號": "1101", "上市日期": "19620209"}])
    save("tpex_company", [{"SecuritiesCompanyCode": "1240", "DateOfListing": "20150101"}])
    lines = "".join(f"20261224,{c}  ,{i},1,{10 if i < 16 else 0 if i == 16 else 150},0\r\n" for c in ("1101", "1240") for i in range(1, 18))
    save("tdcc_holding_dist", ("\ufeff資料日期,證券代號,持股分級,人數,股數,占集保庫存數比例%\r\n" + lines).encode())
    r = checks.run("2026-12-24", datetime(2026, 12, 25, 7, 20, tzinfo=TPE))
    it = r["items"]
    assert it["twse_notice"]["status"] == "complete" and it["tpex_notice"]["status"] == "unverified"
    assert it["twse_exright_preview"]["status"] == "gaps" and it["twse_exright_preview"]["missing"] == ["1101|2027-01-07"]
    assert it["twse_exright_preview"]["explained"]["金額待公告"]["codes"] == ["1102"]
    assert it["tpex_exright_preview"]["missing"] == ["6101|2027-01-07"]          # 日期已過的 6102 不算消失
    assert it["tpex_exright_preview"]["explained"]["金額待公告"]["codes"] == ["6103"]
    assert it["tdcc"]["status"] == "complete" and it["tdcc"]["data_date"] == "2026-12-24"
    assert not [k for k in it if k.startswith("error_")]
    assert checks.snapshot()["last"]["history"]["2026-12-25"]["tdcc"] == "complete"
    monkeypatch.setattr(checks.rules, "judge_ladder", lambda *a: pytest.fail("同一份原檔不重算"))
    assert checks.run("2026-12-24", datetime(2026, 12, 26, 7, 20, tzinfo=TPE))["items"]["tdcc"]["status"] == "complete"


def test_checks_corp_action_from_saved_quotes(checks_db, monkeypatch):
    checks, _ = checks_db
    q = lambda close, chg: {"ClosingPrice": str(close), "Change": str(chg)}
    days = {"2026-12-24": {"1101": q(31, 1), "1102": q(19, 0), "1103": q(303, 3), "1104": q(10, "")},
            "2026-12-23": {"1101": q(30, 0), "1102": q(20, 0), "1103": q("", "0.0000"), "1104": q(5, 0)}, "2026-12-22": {"1103": q(100, 0)}}
    monkeypatch.setattr(checks.observe, "rows_as_of", lambda ds, d, as_of=None: days.get(d) if ds == "tse_quote" else None)
    monkeypatch.setattr(checks.es, "days", lambda n, ds: [{"data_date": d, "content_hash": "x"} for d in sorted(days, reverse=True)])
    monkeypatch.setattr(checks.bardiff, "_ex_codes", lambda a, b: {"1102"})
    r = checks.corp_actions("2026-12-24")
    e = r["corp_action_tse"]["explained"]
    assert e["除權息"]["codes"] == ["1102"] and [v["codes"] for k, v in e.items() if "減資" in k] == [["1103"]] and len(e) == 2
    assert r["corp_action_otc"]["status"] == "unverified"


def test_notes_from_fetchers_only_when_engine_on(checks_db, monkeypatch):
    checks, save = checks_db
    rows = {"1101": {"_market": "L", "_kind": "ci", "年度": "115", "季別": "3"}, "2801": {"_market": "L", "_kind": "basi", "年度": "115", "季別": "3"},
            "1240": {"_market": "O", "_kind": "ci", "Year": "115", "Season": "3"}}
    monkeypatch.setenv("DATA_ENGINE_OBSERVE", "0")
    checks.note_statement(rows, set())
    assert not store.get_meta(checks.KEY_FIN, None)
    monkeypatch.setenv("DATA_ENGINE_OBSERVE", "1")
    checks.note_statement(rows, {("L", "fh")})
    save("twse_company", [{"公司代號": "1101", "上市日期": "19620209"}, {"公司代號": "2801", "上市日期": ""}])
    save("tpex_company", [{"SecuritiesCompanyCode": "1240", "DateOfListing": "20150101"}])
    s = checks.statement(date(2026, 12, 27))
    assert s["income_tse"]["status"] == "partial" and "fh" in s["income_tse"]["notes"][0] and s["income_otc"]["status"] == "complete"
    ix = lambda day, *n: [{"日期": day, "指數": x, "收盤指數": "100.5", "漲跌": "+", "漲跌點數": "1", "漲跌百分比": "1.0"} for x in n]
    checks.note_index(ix("1151223", "發行量加權股價指數", "水泥類指數"))
    checks.note_index(ix("1151224", "發行量加權股價指數"))
    assert store.get_meta(checks.KEY_IDX)["result"]["missing"] == ["水泥類指數"]
    checks.note_index([{"Index": "x"}])
    m = store.get_meta(checks.KEY_IDX)
    assert "找不到欄位" in m["error"] and "水泥類指數" in m["members"]            # 記下錯誤，先前的成員清單還在


def test_round_coverage_accumulates(checks_db):
    checks, _ = checks_db
    t = datetime(2026, 12, 24, 10, 0, tzinfo=TPE)
    q = lambda *c: {"quotes": {x: [1, 1, 1, "10:00:00", "2026-12-24"] for x in c}, "quotes_yahoo": {"old": [1, 1, 1, "13:30:00", "2026-12-23"]}}
    checks.note_round({"a", "b", "old"}, q("a", "b"), t)
    checks.note_round({"a", "b", "old"}, q("a"), t + timedelta(minutes=5))      # b 5 分鐘前拿到過，仍在時限內
    checks.note_round({"a", "b", "old"}, q("a"), t + timedelta(minutes=10))
    r = checks.snapshot()["rounds"][0]
    assert r["rounds"] == 3 and r["min"] == round(1 / 3, 4) and r["min_at"] == "10:10" and r["never_codes"] == ["old"]


# ── 3. 沒有逐次紀錄的來源：從共用計時點補上 ──
@pytest.fixture
def led(monkeypatch):
    from crawler import history, ledger, tally
    ledger.reset()
    history.reset()
    t = {"v": 1_798_000_000.0}
    monkeypatch.setattr(tally, "_now", lambda: t["v"])
    yield ledger, tally, t
    ledger.reset()
    history.reset()


class _R:
    def __init__(self, body, code=200):
        self.content, self.status_code, self.ok, self.headers = body, code, code < 400, {"Content-Type": "application/json"}


def _ring(ledger, item, src):
    return ledger.snapshot()["rings"].get(f"{item}|{src}") or []


def test_every_item_without_own_record_is_covered_by_the_shared_point():
    from crawler import registry, speed, tally
    srcs = {(i, s) for _h, _p, i, s in speed._RULES} | set(speed._FINMIND.values()) | set(speed._YAHOO.values()) | {("ohlcv", "yahoo_ohlcv")}
    assert len(tally.ITEMS) == 19 and tally.ITEMS <= {i["key"] for i in registry.ITEMS}
    miss = {(i, s["id"]) for i in tally.ITEMS for s in registry.get(i)["sources"]} - srcs
    assert miss == {("tse_quote", "twse_mis"), ("ohlcv", "db_cache"), ("holidays", "static_holiday")}     # 補價併在即時報價；另兩個不連外


def test_requests_wrapper_leaves_a_record_with_date(led, monkeypatch):
    import requests
    import source_health
    ledger, tally, t = led
    calls = []
    res = {"v": _R(b'[{"Date":"1151224","Code":"1101"}]')}
    monkeypatch.setattr(requests, "get", lambda url, *a, **k: calls.append(url) or res["v"])
    monkeypatch.setattr(requests, "post", requests.post)                   # install() 會換掉，測完要還原
    monkeypatch.setattr(requests, "_sh_installed", False, raising=False)
    monkeypatch.setattr(source_health, "_installed", False)
    source_health.install()
    u = "https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL"
    assert requests.get(u) is res["v"] and calls == [u]                    # 不多打請求、回應原樣
    r = _ring(ledger, "tse_quote", "twse_openapi")
    assert [(x["status"], x["as_of"]) for x in r] == [("ok", "2026-12-24")]
    t["v"] += 61
    res["v"] = _R(b"", 403)
    requests.get(u)
    assert _ring(ledger, "tse_quote", "twse_openapi")[-1]["status"] == "blocked"
    res["v"] = _R('{"stat":"很抱歉，沒有符合條件的資料!"}'.encode())
    requests.get("https://www.twse.com.tw/rwd/zh/fund/T86?date=20261227&response=json")
    assert _ring(ledger, "inst", "twse_t86")[-1]["status"] == "empty"      # 官方說沒有資料，不算失敗也不算成功
    res["v"] = _R(b"{}")
    requests.get("https://api.finmindtrade.com/api/v4/data", params={"dataset": "TaiwanStockInstitutionalInvestorsBuySell", "data_id": "2330"})
    assert not _ring(ledger, "inst", "finmind_inst")                       # 逐檔查詢不是全市場法人的抓取


def test_hot_sources_are_summarised(led):
    ledger, tally, t = led
    y = "https://query1.finance.yahoo.com/"
    for i in range(300):
        tally.seen(y, i % 3 != 0, 100.0, None, "Operation timed out" if i % 3 == 0 else None, "2330.TW")
        t["v"] += 1
    r = _ring(ledger, "ohlcv", "yahoo_ohlcv")
    assert len(r) <= 6                                                      # 5 分鐘 300 次請求，只留幾筆
    n0 = len(r)
    t["v"] += 700
    ledger.flush()                                                          # 之後沒有新請求，最後一批也寫得出來
    r = _ring(ledger, "ohlcv", "yahoo_ohlcv")
    assert len(r) == n0 + 1 and r[-1]["status"] == "ok" and "次失敗" in r[-1]["err"] and r[-1]["ms"] == 100.0
    t["v"] += 700
    for _ in range(3):
        tally.seen(y, False, 100.0, None, "Operation timed out", "2330.TW")
    t["v"] += 700
    ledger.flush()
    assert _ring(ledger, "ohlcv", "yahoo_ohlcv")[-1]["status"] == "error"


def test_record_text_has_no_stock_code(led):
    ledger, tally, _ = led
    tally.seen("https://query1.finance.yahoo.com/", False, 9.0, None, "$2330.TW: Operation timed out", "2330.TW")
    tally.seen("https://api.fugle.tw/marketdata/v1.0/stock/intraday/quote/2330", False, 9.0, None,
               "HTTPSConnectionPool(host='api.fugle.tw', port=443): Max retries exceeded with url: /marketdata/v1.0/stock/intraday/quote/2330")
    rows = _ring(ledger, "ohlcv", "yahoo_ohlcv") + _ring(ledger, "intraday", "fugle_rt")
    assert len(rows) == 2 and all("2330" not in x["err"] for x in rows)


def test_mark_bad_content_becomes_a_failure(led):
    import source_health
    ledger, tally, t = led
    u = "https://www.twse.com.tw/rwd/zh/fund/BFI82U?type=day"
    source_health.record(u, True, 50.0, 200)
    source_health.mark_bad_content(u, "回傳 HTML")
    assert [x["status"] for x in _ring(ledger, "foreign", "twse_bfi82u")] == ["ok", "bad"]


def test_items_with_their_own_records_are_not_counted_twice(led):
    import source_health
    ledger, _, _ = led
    source_health.record("https://openapi.twse.com.tw/v1/opendata/t187ap04_L", True, 50.0, 200)
    assert not ledger.snapshot()["rings"]


def test_inst_daily_works_without_dealer_column(tmp_path, monkeypatch):
    """12/28：加欄位失敗時，法人資料照舊能寫能讀（自營商改用張數相減），欄位補上後自動改用股數算法。"""
    import state_store as ss
    monkeypatch.setattr(ss, "USE_PG", False)
    monkeypatch.setattr(ss, "DB_PATH", str(tmp_path / "t.db"))
    real = ss.StateStore._migrate_add_column
    monkeypatch.setattr(ss.StateStore, "_migrate_add_column",
                        lambda self, tb, c, ty: None if c == "dealer_net" else real(self, tb, c, ty))
    st = ss.StateStore()
    row = {"2330": {"name": "甲", "foreign_net": 1, "trust_net": 1, "total_net": 3, "dealer_net": 2}}
    assert st.upsert_inst_daily("20261224", row) == 1
    assert st.get_inst_day("20261224")["2330"]["dealer_net"] is None
    assert st.get_inst_sums(["20261224"])[0]["d"] == 1 and st.get_market_inst_flow(5)[0]["dealer"] == 1
    assert st.get_inst_since("20261201", "2330")[0]["dealer_net"] is None and st.get_inst_raw_debug()["agg"]["dealer"] == 1
    monkeypatch.setattr(ss.StateStore, "_migrate_add_column", real)
    st._inst_dealer_at = -1e9                       # 等同過了 10 分鐘
    assert st.upsert_inst_daily("20261224", row) == 1 and st.get_inst_day("20261224")["2330"]["dealer_net"] == 2


def test_index_check_failure_does_not_drop_index(monkeypatch):
    """類股指數檢查只是記錄：它出錯時，加權指數照樣要拿得到。"""
    import index_contrib
    from engine import checks

    class R:
        status_code = 200

        def json(self):
            return [{"x": 1}]

    def boom(rows):
        raise RuntimeError("db")

    monkeypatch.setattr(index_contrib, "_get", lambda *a, **k: R())
    monkeypatch.setattr(index_contrib, "_index_openapi", lambda rows: {"ok": len(rows)})
    monkeypatch.setattr(checks, "note_index", boom)
    assert index_contrib._fetch_index("openapi") == {"ok": 1}


def test_bar_diff_log_line_has_counts_only():
    from engine import bardiff
    s = {"n": 10, "same": 7, "price": 1, "volume": 2, "scaled": 0, "ex": 0, "no_official": 0, "close_max_pct": 0.5, "volume_median_pct": None}
    assert bardiff._line({"測試來源": s}) == ("測試來源 10 檔（相同 7、價格不同 1、只有成交量不同 2、還原價 0、除權息 0、官方沒有 0；"
                                         "收盤最多差 0.5%、成交量中位差 —）")
