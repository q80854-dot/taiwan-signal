"""抓取成功率與正確率（2027-01-01，總帳 245、246）：換年度、假日、盤中重試、櫃買指數、期貨、準時率、每日正確率。全部不連外。"""
import json
from datetime import date, datetime, timedelta, timezone

import pytest
import requests

import data_fetcher as df
import macro_official as mo
import realtime as rt
from engine import accuracy, catalog, observe, parse
from engine import store as es
from state_store import store

TPE = timezone(timedelta(hours=8))


# ── 美債：一年一份檔 ──
def _ust(monkeypatch, today, files, have=True):
    asked = []

    def get(url, *a, **k):
        y = int(url.split("=")[-1][:4]) if url[-4:].isdigit() else next(y for y in range(2015, 2040) if str(y) in url)
        asked.append(y)
        if y not in files:
            raise mo.SourceError(files.get("err", "HTTP 404"))
        return str(y)
    monkeypatch.setattr(mo, "_today", lambda: today)
    monkeypatch.setattr(mo, "_get", get)
    monkeypatch.setattr(mo, "parse_ust", lambda b: {"ust_10y": [[f"{b}-12-31", 4.1]]})
    monkeypatch.setattr(mo, "_have", lambda s, k: [[f"{y}-06-01", 4.0] for y in range(2018, today.year)] if have else [])
    monkeypatch.setattr(mo.time, "sleep", lambda s: None)
    return asked


@pytest.mark.parametrize("day,ok", [("2027-01-01", False), ("2027-01-04", False), ("2027-01-05", True), ("2028-01-03", False), ("2028-01-04", True),
                                    ("2023-01-03", False), ("2023-01-04", True), ("2027-07-01", True)])
def test_new_year_file_is_only_asked_after_first_us_trading_day(day, ok):
    assert mo._ust_year_open(date.fromisoformat(day)) is ok


def test_last_year_kept_when_new_year_file_not_there(monkeypatch):
    asked = _ust(monkeypatch, date(2027, 1, 1), {2026: 1})
    assert mo._fetch_ust() == {"ust_10y": [["2026-12-31", 4.1]]} and asked == [2026]
    asked = _ust(monkeypatch, date(2027, 1, 5), {2026: 1})                       # 該有了還是 404：先用去年的，不整批丟掉
    assert mo._fetch_ust()["ust_10y"] == [["2026-12-31", 4.1]] and asked == [2026, 2027]
    _ust(monkeypatch, date(2027, 1, 20), {2026: 1})                              # 到了月中還沒有：不再當成正常
    with pytest.raises(mo.SourceError):
        mo._fetch_ust()


def test_other_failures_still_count_as_failures(monkeypatch):
    _ust(monkeypatch, date(2027, 1, 5), {2026: 1, "err": "HTTP 503"})
    with pytest.raises(mo.SourceError):
        mo._fetch_ust()
    _ust(monkeypatch, date(2027, 3, 5), {})
    with pytest.raises(mo.SourceError):
        mo._fetch_ust()


# ── 巡查：美國假日 ──
@pytest.mark.parametrize("now,ready,back,want", [
    ("2027-01-02T07:00", 18.0, 0, "2026-12-31"),        # 元旦休市：最新就是 12/31，不再每小時問
    ("2027-01-05T07:30", 18.0, 0, "2027-01-04"),
    ("2027-10-12T07:30", 18.0, 0, "2027-10-08"),        # 哥倫布日：股市開、債市休
    ("2027-11-12T07:30", 18.0, 0, "2027-11-10"),        # 退伍軍人節
    ("2027-01-05T22:45", 9.5, 1, "2027-01-04"),
])
def test_us_day_knows_holidays(now, ready, back, want):
    from crawler import arrivals
    assert arrivals._us_day(ready, back)(datetime.fromisoformat(now).replace(tzinfo=TPE)) == want


def test_fed_rate_has_a_value_on_good_friday():
    from crawler import arrivals
    now = datetime(2027, 3, 29, 23, tzinfo=TPE)                                # 3/26 耶穌受難日
    assert arrivals._us_day(9.5, 1, fed=True)(now) == "2027-03-26" and arrivals._us_day(9.5, 1)(now) == "2027-03-25"


# ── 期貨先問 1mo ──
@pytest.mark.parametrize("sym,first", [("GC=F", "1mo"), ("BZ=F", "1mo"), ("^VIX", "5d")])
def test_futures_ask_long_period_first(monkeypatch, sym, first):
    import pandas as pd
    asked = []

    class T:
        def __init__(self, s): pass

        def history(self, period, **k):
            asked.append(period)
            return pd.DataFrame({"Close": [100.0, 101.0]}, index=pd.to_datetime(["2026-12-30", "2026-12-31"]))
    monkeypatch.setattr(df, "YFINANCE_OK", True)
    monkeypatch.setattr(df, "_YF_LONG", {})
    monkeypatch.setattr(df.yf, "Ticker", T)
    assert df._fetch_yf_single(sym)["asof"] == "2026-12-31" and asked == [first]


# ── 櫃買指數 ──
class _J:
    status_code, text = 200, "[]"

    def json(self):
        return [{"Date": "20261230", "Close": "250"}, {"Date": "20261231", "Close": "255"}]


def test_tpex_index_retries_once_in_background_only(monkeypatch):
    import req_budget
    urls = []

    def get(url, **k):
        urls.append(url)
        if len(urls) == 1:
            raise requests.ConnectTimeout("x")
        return _J()
    monkeypatch.setattr(df.requests, "get", get)
    monkeypatch.setattr(df.time, "sleep", lambda s: None)
    monkeypatch.setattr(req_budget, "in_request", lambda: False)
    assert df._fetch_tpex_uncached()["date"] == "2026-12-31" and len(urls) == 2
    urls.clear()
    monkeypatch.setattr(req_budget, "in_request", lambda: True)
    monkeypatch.delenv("TPEX_WEB_FALLBACK", raising=False)
    assert df._fetch_tpex_uncached() is None
    assert len(urls) == 1 and "openapi" in urls[0]                            # 網頁請求只問一次，也不再碰網站報表


def test_tpex_latest_only_on_closed_days(monkeypatch):
    class D(datetime):
        now_ = datetime(2027, 1, 2, 3, 0, tzinfo=timezone.utc)

        @classmethod
        def now(cls, tz=None): return cls.now_
    monkeypatch.setattr(df, "datetime", D)
    monkeypatch.setattr(df, "prev_trading_day", lambda n: "2026-12-31")
    monkeypatch.setattr(df, "_is_national_holiday", lambda n: False)
    assert df._tpex_latest("2026-12-31") and not df._tpex_latest("2026-12-30") and not df._tpex_latest(None)
    D.now_ = datetime(2027, 1, 4, 9, 0, tzinfo=timezone.utc)                  # 交易日：照舊 15 分鐘後再問
    assert not df._tpex_latest("2026-12-31")


# ── 盤中報價 ──
def test_mis_uses_new_connection_after_idle(monkeypatch):
    class S:
        closed = 0

        def close(self): self.closed += 1
    s, t = S(), {"v": 1000.0}
    monkeypatch.setattr(rt.time, "time", lambda: t["v"])
    monkeypatch.setattr(rt, "_mis_sent_at", {"t": 0.0})
    assert rt._mis_fresh_conn(s) is None and s.closed == 0
    t["v"] += 15
    assert rt._mis_fresh_conn(s) == 15 and s.closed == 0
    t["v"] += 300
    assert rt._mis_fresh_conn(s) == 300 and s.closed == 1


def test_short_reply_is_logged_but_long_tokens_are_masked():
    assert rt._mis_short('{"rtcode":"5001"}') == '「{"rtcode":"5001"}」'
    assert "abcdefghijklmnop" not in rt._mis_short("k=abcdefghijklmnop123")
    assert rt._mis_short("x" * 41) == "" and rt._mis_short(None) == "" and rt._mis_short("  ") == ""
    assert "2330" not in rt._mis_short("2330 not found", ["tse_2330.tw"])      # 會員查過的代號不進日誌


# ── 上市日行情：晚上改看當天的收盤報表 ──
def _mi(day, rows=2, title="115年12月31日每日收盤行情(全部(不含權證、牛熊證))"):
    f = ["證券代號", "證券名稱", "成交股數"]
    return json.dumps({"stat": "OK", "date": day, "tables": [{"title": "大盤統計資訊", "fields": ["a"], "data": [["b"]]},
                      {"title": title, "fields": f, "data": [[str(1101 + i), "測試股", "1,000"] for i in range(rows)]}, {}]}).encode()


def test_same_day_report_is_parsed_by_title():
    ds = catalog.get("tse_quote_web")
    p = parse.parse(ds, _mi("20261231"))
    assert p.data_date == "2026-12-31" and set(p.rows) == {"1101", "1102"}
    with pytest.raises(parse.ParseError):
        parse.parse(ds, _mi("20261231", title="別的表"))
    assert catalog.SLOT_SETTLE not in ds.slots and ds.rule == "present"        # 不重複算進到齊率


def test_ontime_counts_the_same_data_once(monkeypatch):
    import acceptance
    import freshness
    es.ensure()
    with store._conn() as c:
        c.execute("DELETE FROM engine_day")
    monkeypatch.setattr(freshness, "is_trading_day", lambda d: d.weekday() < 5)
    es.set_day("tse_quote", "2031-03-05", status="complete", first_seen_at="2031-03-06T07:20:00+08:00", checked_at="x")
    now = datetime(2031, 3, 6, 9, tzinfo=TPE)
    r0 = acceptance.ontime(now)
    es.set_day("tse_quote_web", "2031-03-05", status="complete", first_seen_at="2031-03-05T22:57:00+08:00", checked_at="x")
    r1 = acceptance.ontime(now)
    with store._conn() as c:
        c.execute("DELETE FROM engine_day")
    assert "（0／1）" in str(r0) and "（1／1）" in str(r1)


# ── 正確率 ──
def test_compare_counts_each_number_and_lists_missing():
    off = {"1101": (1000, -5, 995), "1102": (1, 2, 3), "1103": (1, 1, 2), "2887E": (1, 1, 1)}
    r = accuracy.compare({"1101": (1000, -5, 995), "1102": (1, 2, 4)}, off, ("外資", "投信", "合計"), 0)
    assert (r["rows"], r["n"], r["bad"], r["miss"], r["miss_codes"]) == (2, 6, 1, 1, ["1103"])
    assert r["samples"] == ["1102 合計：存檔 4，官方 3"]


def test_compare_treats_blank_and_zero_valuation_as_same_but_not_lost_numbers():
    f = lambda o, m: accuracy.compare({"1101": m}, {"1101": o}, ("本益比", "殖利率", "淨值比"), 0.005)
    assert f((None, None, 1.2), (None, 0.0, 1.2))["bad"] == 0
    assert f((10.5, 3.1, 1.2), (None, 3.1, 1.2))["bad"] == 1


def test_lots_rounding_matches_the_site():
    from official_pack import _lots_half_up
    for v in (0, 499, 500, -500, -1499, -1500, 21838869):
        assert accuracy._lots(f"{v:,}") == df._lots(v) == _lots_half_up(v)


def test_summary_needs_every_item_to_reach_target():
    big, small = {"n": 100000, "bad": 0, "skip": ""}, {"n": 300, "bad": 30, "skip": ""}
    assert accuracy.summary({"a": big})["ok"]
    s = accuracy.summary({"a": big, "b": small, "c": {"skip": "沒有跑完"}})
    assert not s["ok"] and s["low"] == ["b"] and (s["done"], s["all"]) == (2, 3)
    assert accuracy.summary({"c": {"skip": "x"}})["pct"] is None and not accuracy.summary({})["ok"]


def _seed(day, n=400, wrong=0):
    """官方 T86 原始檔＋網站存檔 n 檔，其中 wrong 檔的外資存錯。"""
    ds = catalog.get("inst_tse")
    rows = [[str(1101 + i), "測試股", *["0"] * 2, f"{(i + 1) * 1000:,}", *["0"] * 5, "2,000", *["0"] * 7, f"{(i + 3) * 1000:,}"] for i in range(n)]
    body = json.dumps({"stat": "OK", "date": day.replace("-", ""), "fields": [f"f{i}" for i in range(19)], "data": rows, "total": n}).encode()
    from engine.transport import Response
    import inspect
    a = {"status": 200, "body": body, "headers": {}, "url": "https://example.test", "ms": 1, "transport": "http", "final_url": "https://example.test", "content_type": "application/json"}
    resp = Response(**{k: a[k] for k in inspect.signature(Response).parameters if k in a})
    observe.capture(ds, date.fromisoformat(day), "0720", datetime(2031, 3, 6, 7, 20, tzinfo=TPE), lambda *_: resp)
    with store._conn() as c:
        c.execute("DELETE FROM inst_daily")
    store.upsert_inst_daily(day, {str(1101 + i): {"name": "測試股", "foreign_net": i + 1 + (1 if i < wrong else 0), "trust_net": 2, "total_net": i + 3} for i in range(n)})


@pytest.fixture
def clean():
    es.ensure()

    def wipe():
        with store._conn() as c:
            for t in ("engine_raw", "engine_capture", "engine_day", "engine_change", "inst_daily"):
                c.execute(f"DELETE FROM {t}")
        store.set_meta(accuracy.KEY, None)
    wipe()
    yield
    wipe()


def test_daily_run_compares_site_numbers_with_official_file(clean, monkeypatch):
    now = datetime(2031, 3, 6, 7, 27, tzinfo=TPE)
    monkeypatch.setattr(df, "prev_trading_day", lambda n: "2031-03-05")
    _seed("2031-03-05")
    assert accuracy.run(now) is None
    v = accuracy.view()
    it = {x["key"]: x for x in v["items"]}
    assert it["inst_tse"]["n"] == 1200 and it["inst_tse"]["bad"] == 0 and it["inst_tse"]["pct"] == 100.0
    assert it["margin_tse"]["skip"] and it["margin_tse"]["pct"] is None               # 沒有官方檔：寫沒有比，不算通過
    _seed("2031-03-05", wrong=10)
    t = accuracy.run(now)
    assert "目標 100%" in t and "正確率 99.16%" in t and "10 個和官方不同" in t and "1101 外資：存檔 2，官方 1" in t
    assert accuracy.run(now) is None                                                  # 同一天同一項只通知一次
    assert not accuracy.view()["ok"] and len(accuracy.view()["days"]) == 1
    monkeypatch.setattr(df, "prev_trading_day", lambda n: "2031-03-06")                # 隔天缺官方檔：寫沒有比，不拿前一天頂替
    assert accuracy.run(now + timedelta(days=1)) is None
    it = {x["key"]: x for x in accuracy.view()["items"]}["inst_tse"]
    assert it["skip"] and it["day"] == "2031-03-06" and it["pct"] is None and len(accuracy.view()["days"]) == 2


def test_price_and_volume_are_counted_separately(clean):
    from engine import bardiff
    old = store.get_meta(bardiff.KEY)
    try:
        store.set_meta(bardiff.KEY, [{"date": "2031-03-05", "by_source": {"yahoo": {"same": 100, "price": 250, "volume": 50}}}])
        o = accuracy._others("2031-03-05")
        assert (o["price"]["n"], o["price"]["bad"], o["price"]["skip"]) == (400, 250, "")
        assert (o["volume"]["n"], o["volume"]["bad"]) == (150, 50) and o["volume"]["skip"]       # 檔數不夠：不下結論
        assert accuracy._others("2031-03-06")["price"]["skip"] == "還沒有官方原始檔"
    finally:
        store.set_meta(bardiff.KEY, old)


def test_scan_and_member_code_do_not_read_accuracy():
    import re
    import subprocess
    out = subprocess.run(["git", "grep", "-lE", r"engine import .*accuracy|engine\.accuracy|from \. import .*accuracy"], capture_output=True, text=True).stdout.split()
    assert {f for f in out if f.endswith(".py") and not f.startswith("tests/")} <= {"scheduled_jobs.py", "engine/report.py"}
    assert re.search(r"不改任何數值", accuracy.__doc__)
