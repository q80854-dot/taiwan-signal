"""2026-12-28 收盤行情提早更新：14:40 起先看證交所報表，日期是今天才更新；15:30 後一定再抓一次定案。"""
from datetime import datetime

import pytest

import freshness
import stock_universe as su

DAY = "2026-12-28"


def _n(h, m, d=28):
    return datetime(2026, 12, d, h, m, tzinfo=freshness.TZ_TPE)


@pytest.fixture
def env(monkeypatch):
    c = {"build": 0, "report": 0, "date": DAY}

    def report():
        c["report"] += 1
        return [{"code": "2330", "market": "TSE", "quote_date": c["date"], "close": 1.0}]

    def build(force_refresh=False):
        c["build"] += 1
        c["seen"] = dict(su._early_tse)
        return []
    monkeypatch.setattr(su, "_twse_list_from_report", report)
    monkeypatch.setattr(su, "build_universe", build)
    monkeypatch.setattr(su, "_raw_mem_cache", {"tse_quote_date": "2026-12-24", "otc_quote_date": "2026-12-24", "fetched_at": 0})
    monkeypatch.setattr(su, "_early_tse", {"day": None, "rows": None, "tried": 0.0})
    monkeypatch.setattr(freshness, "is_trading_day", lambda d, holiday=None: d.day != 25)
    return c


def test_only_updates_when_report_is_today(env):
    env["date"] = "2026-12-24"
    assert not su.early_refresh(_n(14, 40)) and env["build"] == 0 and env["report"] == 1
    assert not su.early_refresh(_n(14, 41)) and env["report"] == 1               # 冷卻中不重複問
    su._early_tse["tried"] = 0.0
    env["date"] = DAY
    assert su.early_refresh(_n(14, 45)) and env["build"] == 1 and env["seen"]["day"] == DAY
    assert su._early_tse["rows"] is None                                         # 用完就清掉，不影響之後的下載


def test_window_holiday_and_already_today(env, monkeypatch):
    for h, m in ((14, 39), (15, 30), (9, 0)):
        assert not su.early_refresh(_n(h, m))
    assert not su.early_refresh(_n(14, 45, 25)) and env["report"] == 0           # 休市日
    monkeypatch.setattr(su, "_raw_mem_cache", {"tse_quote_date": DAY})
    assert not su.early_refresh(_n(14, 45)) and env["report"] == 0


def test_failed_build_clears_state(env, monkeypatch):
    monkeypatch.setattr(su, "build_universe", lambda force_refresh=False: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        su.early_refresh(_n(14, 45))
    assert su._early_tse["rows"] is None


def test_early_copy_is_refetched_after_1530(monkeypatch):
    raw = {"tse_quote_date": DAY, "otc_quote_date": DAY, "fetched_at": 0, "early": DAY}
    monkeypatch.setattr(freshness, "is_trading_day", lambda d, holiday=None: d.weekday() < 5)
    assert not su._date_stale(raw, _n(15, 0)) and su._date_stale(raw, _n(15, 30))
    assert not su._date_stale({**raw, "early": None}, _n(15, 30))                # 定案後不再重抓


def test_poll_calls_early_then_final(monkeypatch):
    calls = []
    monkeypatch.setattr(su, "early_refresh", lambda now: calls.append("early") or True)
    monkeypatch.setattr(su, "refresh_if_date_stale", lambda: calls.append("final") or True)
    monkeypatch.setattr(freshness, "status", lambda now=None: {"items": [], "calendar": "ok"})
    monkeypatch.setattr(freshness, "_last_try", {k: 9e12 for k in ("taifex", "inst", "foreign", "margin", "foreign_holding", "tse_quote", "otc_quote")})
    for h, m, want in ((14, 30, []), (14, 45, ["early"]), (15, 35, ["final"]), (16, 30, [])):
        calls.clear()
        monkeypatch.setattr(freshness, "now_tpe", lambda h=h, m=m: _n(h, m))
        freshness.job_poll()
        assert calls == want, (h, m)


# ── 公布時間附近的加密試抓 ──
@pytest.fixture
def quick(monkeypatch):
    from crawler import planner
    seen, dates = [], {"inst": "2026-12-24", "foreign": "2026-12-24", "taifex": "2026-12-24"}
    monkeypatch.setattr(planner, "_load", lambda: {k: [[f"2026-12-{d}", 16 * 60 + 5] for d in (21, 22, 23, 24)] for k in ("t86", "inst", "bfi82u", "foreign_total")} | {
        it["key"]: [[f"2026-12-{d}", 16 * 60 + 5] for d in (21, 22, 23, 24)] for it in planner.registry.ITEMS if it.get("freshness") == "inst"})
    monkeypatch.setattr(freshness, "is_trading_day", lambda d, holiday=None: d.day != 25)
    monkeypatch.setattr(freshness, "_last_try", {})
    monkeypatch.setattr(freshness, "status", lambda now=None: {"items": [{"key": k, "date": v, "expected": "2026-12-24", "status": "ok"} for k, v in dates.items()]})
    monkeypatch.setattr(freshness, "job_poll", lambda quick=None: seen.append(quick) or {})
    return seen, dates


def test_quick_only_near_learned_time(quick, monkeypatch):
    seen, dates = quick
    for h, m, hit in ((15, 30, False), (15, 55, True), (16, 25, True), (16, 40, False)):
        freshness._last_try.clear()
        monkeypatch.setattr(freshness, "now_tpe", lambda h=h, m=m: _n(h, m))
        assert (freshness.job_quick() == ["inst"]) is hit, (h, m)
    n = len(seen)
    monkeypatch.setattr(freshness, "now_tpe", lambda: _n(16, 5))
    freshness._last_try["inst"] = __import__("time").time()                      # 剛試過
    assert freshness.job_quick() == [] and len(seen) == n
    freshness._last_try.clear()
    dates["inst"] = DAY                                                          # 今天的已到
    assert freshness.job_quick() == []
    dates["inst"] = "2026-12-24"
    monkeypatch.setattr(freshness, "now_tpe", lambda: _n(16, 5, 25))             # 休市日
    assert freshness.job_quick() == []


def test_learns_real_arrival_before_listed_time(monkeypatch):
    """表列 16:30、實際 16:05 就到：要記 16:05，不是 16:30。"""
    from crawler import planner
    monkeypatch.setattr(planner, "_learn_mem", {"loaded": True, "v": {}})
    it = next(x for x in planner.registry.ITEMS if x.get("freshness") == "inst")
    planner.learn_from_freshness({"items": [{"key": "inst", "status": "ok", "date": "2026-12-24", "expected": "2026-12-24"}]}, _n(16, 0), tried={"inst"})
    got = planner.learn_from_freshness({"items": [{"key": "inst", "status": "ok", "date": DAY, "expected": "2026-12-24"}]}, _n(16, 5))
    assert got == [it["key"]] and planner._load()[it["key"]][-1] == [DAY, 965, 960, 960, 1]


def test_quick_poll_fetches_only_that_item(monkeypatch):
    import data_fetcher
    calls = []
    monkeypatch.setattr(freshness, "now_tpe", lambda: _n(16, 5))
    monkeypatch.setattr(freshness, "_last_try", {})
    monkeypatch.setattr(freshness, "status", lambda now=None: {"calendar": "ok", "items": [
        {"key": k, "date": "2026-12-24", "expected": "2026-12-24", "status": "late"} for k in ("inst", "margin", "taifex", "tse_quote")]})
    monkeypatch.setattr(data_fetcher, "collect_inst_daily", lambda d, s: calls.append(d) or (0, "empty"))
    assert freshness.job_poll(quick={"inst"})["did"] == ["inst(0)"] and calls == ["20261228"]
