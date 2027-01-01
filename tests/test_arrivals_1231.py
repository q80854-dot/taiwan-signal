"""公布巡查：官方公布後馬上去問，拿到就停，不亂敲、不和掃描搶（2026-12-31）。"""
import time
from datetime import datetime

import pytest

import company_info as ci
import data_fetcher as df
import fundamentals as fu
from zoneinfo import ZoneInfo
from crawler import arrivals as ar

TZ_TAIPEI = ZoneInfo("Asia/Taipei")


def at(y, m, d, hh, mm=0):
    return datetime(y, m, d, hh, mm, tzinfo=TZ_TAIPEI)


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    from crawler import ledger
    monkeypatch.setattr(ledger, "event", lambda *a: None)
    ar.reset()


def one(monkeypatch, have, fetch, key="valuation_otc", window=("15:30", "23:59"), gap=10, cap=24, want="2026-12-30"):
    monkeypatch.setattr(ar, "ITEMS", [(key, "測試項目", lambda now: want, (have, fetch), window, gap, cap)])


def test_asks_until_published_then_stops(monkeypatch):
    box, asked = {"d": "2026-12-29"}, []

    def fetch():
        asked.append(1)
        if len(asked) == 2:
            box["d"] = "2026-12-30"
    one(monkeypatch, lambda: box["d"], fetch)
    now = at(2026, 12, 30, 16)
    assert ar.tick(now) == {"valuation_otc": "還沒公布或沒拿到"}
    assert ar.tick(now) == {} and len(asked) == 1                 # 10 分鐘內不重問
    ar._state["valuation_otc"]["at"] -= 600
    assert ar.tick(now) == {"valuation_otc": "2026-12-30"}
    ar._state["valuation_otc"]["at"] -= 9999
    assert ar.tick(now) == {} and len(asked) == 2                 # 拿到就停


def test_gives_up_after_cap_and_slows_down(monkeypatch):
    asked = []
    one(monkeypatch, lambda: "2026-12-29", lambda: asked.append(1), cap=8)
    now, t = at(2026, 12, 30, 16), time.time()
    times = []
    for i in range(24 * 60 // 5):
        if ar.due(now, t + i * 300):
            st = ar._state["valuation_otc"]
            st["n"] += 1; st["at"] = t + i * 300
            times.append(i * 5)
    assert times == [0, 10, 20, 30, 40, 50, 70, 90]              # 前 6 次隔 10 分鐘，之後加倍；最多 8 次
    one(monkeypatch, lambda: "2026-12-30", lambda: asked.append(1), cap=8, want="2026-12-31")
    assert ar.due(at(2026, 12, 31, 16), t + 86400)                # 新的一期重新開始


def test_refused_waits_two_hours(monkeypatch):
    def refused():
        raise RuntimeError("HTTP 403")
    one(monkeypatch, lambda: "2026-12-29", refused)
    now = at(2026, 12, 30, 16)
    ar.tick(now)
    t = ar._state["valuation_otc"]["at"]
    assert not ar.due(now, t + 3600) and ar.due(now, t + 7200)
    one(monkeypatch, lambda: "2026-12-29", lambda: {"ust": "SourceError: HTTP 429"}, key="macro_ust")
    ar.tick(now)
    assert ar._state["macro_ust"]["refused"]


def test_outside_hours_and_during_scan_nothing_is_asked(monkeypatch):
    asked = []
    one(monkeypatch, lambda: "2026-12-29", lambda: asked.append(1))
    ar.tick(at(2026, 12, 30, 15, 29))
    ar.tick(at(2026, 12, 30, 16, 30), busy=lambda: True)
    assert asked == []


def test_two_per_round_longest_wait_first(monkeypatch):
    asked = []
    mk = lambda k: (k, k, lambda now: "2026-12-30", (lambda: "2026-12-29", lambda: asked.append(k)), ("00:00", "23:59"), 10, 9)
    monkeypatch.setattr(ar, "ITEMS", [mk("a"), mk("b"), mk("c")])
    now = at(2026, 12, 30, 16)
    ar.tick(now); ar.tick(now)
    assert asked == ["a", "b", "c"]


def test_expected_periods():
    want = {i[0]: i[2] for i in ar.ITEMS}
    assert want["valuation"](at(2026, 12, 30, 14, 59)) == "2026-12-29" and want["valuation"](at(2026, 12, 30, 15)) == "2026-12-30"
    assert want["valuation"](at(2026, 12, 20, 18)) == "2026-12-18"      # 週日看週五
    assert want["macro_ust"](at(2026, 12, 31, 7, 30)) == "2026-12-30"  # 美東 12/30 18:30
    assert want["macro_fed"](at(2026, 12, 30, 23)) == "2026-12-29"
    assert want["macro_fed"](at(2026, 12, 28, 23)) == "2026-12-24"      # 12/25 聖誕節美國休市（1/1 起扣掉美國例行假日）
    assert want["macro_tw_cpi"](at(2027, 1, 4, 17)) == "2026-11" and want["macro_tw_cpi"](at(2027, 1, 5, 17)) == "2026-12"
    # 週五休市的那週，集保的資料日是當週最後一個交易日（正式環境 12/26 拿到的是 12/24，12/25 休市）
    assert want["tdcc"](at(2027, 1, 1, 9)) == "2026-12-24" and want["tdcc"](at(2027, 1, 2, 9)) == "2026-12-31"
    assert not ar._behind("2026-12", "2026-12-30") and ar._behind(None, "2026-12") and ar._behind("2026-11-30", "2026-12")


def test_every_item_is_monitored_and_reads_held_date():
    from crawler import registry
    for key, _n, _w, (have, _f), _win, _g, _c in ar.ITEMS:
        assert registry.get(key), key
        assert have() is None or len(have()) >= 7


def _val(src, d, pe):
    return {"pe": pe, "yield_pct": 1.0, "pb": 1.0, "source": src, "date": d}


def test_valuation_updates_only_that_market(monkeypatch):
    monkeypatch.setattr(fu, "_history_save", lambda *a: None)
    monkeypatch.setattr(fu, "_valuation_keep", lambda *a: None)
    old = {"1101": _val("twse_openapi", "2026-12-29", 10.0), "6488": _val("tpex_openapi", "2026-12-29", 20.0)}
    fu._cache["valuation_map"] = {"data": old, "ts": 123.0, "failed": []}
    try:
        monkeypatch.setattr(fu, "_fetch_twse_valuation_web", lambda: {"1101": _val("twse_web", "2026-12-30", 11.0)})
        assert fu.refresh_valuation("TSE") == "2026-12-30"
        e = fu._cache["valuation_map"]
        assert e["data"]["1101"]["pe"] == 11.0 and e["data"]["6488"]["pe"] == 20.0 and e["ts"] == 123.0
        assert old["1101"]["pe"] == 10.0                          # 正在用舊表的人不受影響
        monkeypatch.setattr(fu, "_fetch_tpex_valuation", lambda: {"6488": _val("tpex_openapi", "2026-12-29", 99.0)})
        assert fu.refresh_valuation("OTC") == "2026-12-29" and fu._cache["valuation_map"]["data"]["6488"]["pe"] == 20.0
        monkeypatch.setattr(fu, "_fetch_tpex_valuation", lambda: {})
        assert fu.refresh_valuation("OTC") == "2026-12-29" and fu._cache["valuation_map"]["data"]["6488"]["pe"] == 20.0
    finally:
        fu._cache.pop("valuation_map", None)


def test_otc_holding_catches_up_without_waiting_12_hours(monkeypatch):
    row = lambda mk, d, r, src="x": {"ratio": r, "ceiling": 100.0, "held_shares": 1.0, "date": d, "source": src, "market": mk}
    ci._cache["qfiis"] = {"at": time.time(), "data": {"2330": row("TSE", "20261230", 70.0), "6488": row("OTC", "20261229", 5.0)},
                          "retry_at": None, "fetched_at": 1.0}
    try:
        new = {"6488": {k: v for k, v in row("OTC", "20261230", 6.0).items() if k != "market"}, "2330": row("OTC", "20261230", 1.0)}
        monkeypatch.setattr(ci, "_build_tpex_foreign_map", lambda: new)
        assert ci.holding_date("OTC") == "2026-12-29"
        assert ci.refresh_otc_holding() == "2026-12-30"
        d = ci._cache["qfiis"]["data"]
        assert d["6488"]["ratio"] == 6.0 and d["2330"]["ratio"] == 70.0 and ci.holding_date("TSE") == "2026-12-30"
    finally:
        ci._cache.pop("qfiis", None)


def test_yahoo_remembers_which_period_answers(monkeypatch):
    import pandas as pd
    asked = []

    class T:
        def __init__(self, sym): pass

        def history(self, period, **k):
            asked.append(period)
            return pd.DataFrame() if period == "5d" else pd.DataFrame(
                {"Close": [10.0, 11.0]}, index=pd.to_datetime(["2026-12-29", "2026-12-30"]))
    monkeypatch.setattr(df, "YFINANCE_OK", True)
    monkeypatch.setattr(df.yf, "Ticker", T)
    monkeypatch.setattr(df, "_YF_LONG", {})
    assert df._fetch_yf_single("TEST.X")["price"] == 11.0 and df._fetch_yf_single("TEST.X")["price"] == 11.0
    assert asked == ["5d", "1mo", "1mo"]


def test_patrol_backs_off_when_the_fetcher_swallows_a_refusal(monkeypatch):
    import source_health

    def fetch():
        source_health.record("https://openapi.example.test/x", False, 1.0, 403)
    monkeypatch.setattr(ar, "due", lambda now=None: [("k", "測試", None, (lambda: None, fetch), None, 60, 9)])
    ar._state["k"] = {"want": "2027-01-04", "n": 0, "at": 0.0}
    ar.tick(at(2027, 1, 4, 18))
    assert ar._state["k"]["refused"] is True
    monkeypatch.setattr(ar, "due", lambda now=None: [("k", "測試", None, (lambda: None, lambda: None), None, 60, 9)])
    ar.tick(at(2027, 1, 4, 19))
    assert ar._state["k"]["refused"] is False
    ar.reset()


# ── 上櫃三大法人：官方公布後自己去拿 ──
def _otc(day, n=450):
    return {str(1101 + i): {"date": day, "foreign": 1, "trust": 2, "dealer": 3, "total": 6} for i in range(n)}


def test_otc_institutional_is_fetched_and_saved_after_publication(monkeypatch):
    import market_history as mh
    import official_pack as op
    from state_store import store
    mh.ensure_tables()
    with store._conn() as c:
        c.execute("DELETE FROM inst_daily_otc")
    monkeypatch.setattr(mh, "writable_day", lambda d: True)
    monkeypatch.setattr(mh, "_done", {})
    monkeypatch.setattr(mh, "_retry_at", {})
    monkeypatch.setattr(op, "_cache", {})
    day = {"d": "2026-12-29"}
    monkeypatch.setattr(op, "_tpex_inst_rows", lambda: _otc(day["d"]))
    monkeypatch.setattr(ar, "ITEMS", [x for x in ar.ITEMS if x[1] == "三大法人買賣超（上櫃）"])
    assert len(ar.ITEMS) == 1
    now = datetime(2026, 12, 30, 17, 30, tzinfo=TZ_TAIPEI)
    assert ar.tick(now) == {"inst": "2026-12-29"}                 # 官方還停在前一天：存前一天，稍後再問
    assert mh.otc_inst_date() == "2026-12-29"
    day["d"] = "2026-12-30"
    ar._state["inst"]["at"] -= 700
    assert ar.tick(now) == {"inst": "2026-12-30"} and mh.otc_inst_date() == "2026-12-30"
    assert op._cache["tpex_inst"]["data"]["1101"]["date"] == "2026-12-30"
    ar._state["inst"]["at"] -= 99999
    assert ar.tick(now) == {}                                     # 拿到就停
    day["d"] = "2026-12-28"
    op.refresh_otc_inst()
    assert op._cache["tpex_inst"]["data"]["1101"]["date"] == "2026-12-30"      # 較舊的不蓋掉手上的
    with store._conn() as c:
        c.execute("DELETE FROM inst_daily_otc")


def test_one_broken_item_does_not_stop_the_round(monkeypatch):
    """1/1 審查：某一項讀不到手上的日期時，只跳過它，不算問過，其他項照問。"""
    got = {"b": "2026-12-30"}

    def broken():
        raise RuntimeError("db")
    items = [("a", "甲", None, (broken, lambda: None), None, 1, 9),
             ("b", "乙", None, (lambda: got["b"], lambda: got.update(b="2026-12-31")), None, 1, 9)]
    monkeypatch.setattr(ar, "due", lambda now, t=None: items)
    monkeypatch.setattr(ar, "_state", {k: {"want": "x", "n": 0, "at": 0.0} for k in "ab"})
    assert ar.tick(datetime(2026, 12, 31, 18)) == {"b": "2026-12-31"} and ar._state["a"]["n"] == 0
