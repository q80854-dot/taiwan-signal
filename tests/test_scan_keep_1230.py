"""12/30 斷線演練：剛重啟、來源又全掛時，掃描的本業衰退檢查與除權息擋單仍然有效（沿用最近一次成功的官方資料）。"""
import datetime as dt

import pytest

import calendar_events as ce
import fundamentals as fu
from state_store import store


@pytest.fixture
def rev(monkeypatch):
    monkeypatch.setattr(fu, "_cache", {})
    monkeypatch.setattr(fu, "_REV_FAIL_UNTIL", [0])
    monkeypatch.setattr(fu, "_rev_state", {})
    monkeypatch.setattr(fu, "_history_save", lambda *a, **k: None)
    monkeypatch.setattr(fu, "_fetch_mops_period", lambda p: {})
    monkeypatch.setattr(fu, "expected_revenue_period", lambda now=None: "11511")
    monkeypatch.setattr(fu, "_taipei_now", lambda: dt.datetime(2026, 12, 30, 16, 30))
    store.set_meta(fu._REV_LAST_KEY, None)
    yield monkeypatch
    store.set_meta(fu._REV_LAST_KEY, None)


def _src(mp, tw, tp):
    mp.setattr(fu, "_fetch_twse_monthly_revenue", lambda: tw)
    mp.setattr(fu, "_fetch_tpex_monthly_revenue", lambda: tp)


def _r(yoy, period="11511", src="twse_openapi"):
    return {"yoy_pct": yoy, "mom_pct": 0.0, "revenue": 100, "period": period, "source": src, "name": "測試", "sector_name": ""}


def test_declining_company_is_still_blocked_after_restart(rev):
    _src(rev, {"9001": _r(-50.0)}, {"9002": _r(5.0, src="tpex_openapi")})
    fu.fetch_monthly_revenue_map()
    assert fu.check_fundamental_hard_filter("9001")["blocked"] is True
    fu._cache.clear(); fu._rev_state.clear()
    _src(rev, {}, {})
    r = fu.check_fundamental_hard_filter("9001")
    assert r["blocked"] is True and fu.check_fundamental_hard_filter("9002")["blocked"] is False
    m = fu.fetch_monthly_revenue_map()
    assert m["9001"]["period"] == "11511" and m["9001"]["stale"] is True and "fetched_at" not in fu._rev_state


def test_only_the_missing_market_is_filled_and_old_periods_are_not_used(rev):
    store.set_meta(fu._REV_LAST_KEY, {"9001": _r(-50.0), "9003": _r(-60.0, "11509"), "9002": _r(1.0, "11510", "tpex_openapi")})
    _src(rev, {"9009": _r(3.0)}, {})
    m = fu.fetch_monthly_revenue_map()
    assert set(m) == {"9009", "9001", "9002"} and m["9002"]["period"] == "11510"     # 1/2 站主核准：上市那份缺的 9001 沿用；11509 的 9003 太舊不用
    assert m["9001"]["stale"] is True and "stale" not in m["9009"]
    fu._cache.clear()
    _src(rev, {}, {})
    assert set(fu.fetch_monthly_revenue_map()) == {"9001", "9002"}       # 11509 太舊，不用


def test_partial_result_never_overwrites_the_stored_copy(rev):
    store.set_meta(fu._REV_LAST_KEY, {"9002": _r(1.0, "11511", "tpex_openapi")})
    _src(rev, {"9001": _r(2.0)}, {})
    fu.fetch_monthly_revenue_map()
    assert set(store.get_meta(fu._REV_LAST_KEY)) == {"9002"}


def _exdiv(monkeypatch, tw, last):
    today = ce._tw_taipei_today()
    d = lambda n: (today + dt.timedelta(days=n)).isoformat()
    monkeypatch.setattr(ce, "_cache", {})
    monkeypatch.setattr(ce, "_fetch_ex", lambda url, m, meta=None: (tw if m == "上市" else [{"date": d(3), "code": "9002", "market": m}], None))
    monkeypatch.setattr(ce, "_save_last_good", lambda *a: None)
    monkeypatch.setattr(ce, "_load_last_good", lambda m, t: ([{"date": d(last), "code": "9001", "market": m}], d(-1)))
    return ce.get_ex_dividend()


def test_empty_official_list_does_not_erase_announced_ex_dividends(monkeypatch):
    r = _exdiv(monkeypatch, [], 1)
    assert {x["code"] for x in r["items"]} == {"9001", "9002"}
    assert r["stale_markets"] and r["errors"] and not r["unavailable_markets"]


def test_empty_list_is_accepted_once_the_old_ones_have_passed(monkeypatch):
    r = _exdiv(monkeypatch, [], -1)
    assert [x["code"] for x in r["items"]] == ["9002"] and not r["errors"] and not r["stale_markets"]
