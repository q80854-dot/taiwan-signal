"""2026-12-03（第三方複測 M1）：市場總覽「近 5 日」法人合計，累積不足 5 個交易日或中間缺日時留空，不把 2 天加總標成 5 日。"""
import os


def _flow(monkeypatch, days):
    import app as A
    import data_fetcher
    from state_store import store
    monkeypatch.setattr(store, "get_market_inst_flow", lambda limit=60: days)
    monkeypatch.setattr(data_fetcher, "fetch_foreign_total_flow", lambda *a, **k: {})
    monkeypatch.setenv("REQUIRE_LOGIN", "0")
    A._INST_FLOW_CACHE.update(t=0, v=None)
    import random
    return A.app.test_client().get(f"/api/market/inst-flow?t={random.random()}").get_json()


def _d(date, f):
    return {"date": date, "foreign": f, "trust": 1, "dealer": 1, "total": f + 2, "n": 900}


def test_two_days_no_five_day_sum(monkeypatch):
    j = _flow(monkeypatch, [_d("2026-11-27", 100), _d("2026-11-26", 50)])
    h = j["headline"]["foreign"]
    assert h["d1"] == 100 and h["sum5"] is None and h["sum20"] is None


def test_five_consecutive_days_summed(monkeypatch):
    ds = ["2026-11-27", "2026-11-26", "2026-11-25", "2026-11-24", "2026-11-23"]
    j = _flow(monkeypatch, [_d(x, 10) for x in ds])
    assert j["headline"]["foreign"]["sum5"] == 50 and j["headline"]["total"]["sum5"] == 60


def test_gap_in_five_days_not_summed(monkeypatch):
    ds = ["2026-11-27", "2026-11-26", "2026-11-25", "2026-11-24", "2026-11-20"]   # 缺 11/23
    j = _flow(monkeypatch, [_d(x, 10) for x in ds])
    assert j["headline"]["foreign"]["sum5"] is None


def test_empty_days_not_zero(monkeypatch):
    j = _flow(monkeypatch, [])
    assert j["headline"]["foreign"]["d1"] is None and j["headline"]["foreign"]["sum5"] is None


def test_overview_amount_label_has_date():
    p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "templates", "dashboard.html")
    s = open(p, encoding="utf-8").read()
    assert "外資今日金額" not in s and "外資${fa.date?' '+v5E(x6Md(fa.date)):''} 金額" in s


def test_overview_climate_does_not_treat_missing_total_as_selling():
    p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "templates", "dashboard.html")
    s = open(p, encoding="utf-8").read()
    assert "(t5==null?0:t5>0?15:-15)" in s and "(t5>0?15:-15)" not in s
