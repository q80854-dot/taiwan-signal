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
