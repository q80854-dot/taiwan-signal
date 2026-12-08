"""2026-12-09 記憶體／效能計畫 Step 2：個股頁全市場表預熱（到期前提前換新）＋/api/state 勝率統計 60 秒快取。"""
import time

import calendar_events as ce
import fundamentals as fu
import scheduled_jobs as sj
import app as appmod


def test_cached_force_refetches_and_keeps_good_on_failure():
    ce._cache.pop("t_k", None)
    calls = []
    good = {"items": [1], "errors": []}
    assert ce._cached("t_k", 3600, lambda: calls.append(1) or good) is good
    assert ce._cached("t_k", 3600, lambda: calls.append(2) or {"items": [2]}) is good   # 未到期：不重抓
    assert calls == [1]
    # force：重抓；完全失敗（error）不覆蓋
    ce._cached("t_k", 3600, lambda: {"error": "x", "errors": ["x"]}, force=True)
    assert ce._cache["t_k"][1] is good
    # force：只拿到部分市場 → 保留原本完整的
    assert ce._cached("t_k", 3600, lambda: {"items": [3], "errors": ["上櫃: x"]}, force=True) is good
    # force：成功 → 換新
    new = {"items": [4], "errors": []}
    assert ce._cached("t_k", 3600, lambda: new, force=True) is new and ce._cache["t_k"][1] is new
    ce._cache.pop("t_k", None)


def test_margin_display_force_keeps_complete_on_partial(monkeypatch):
    fu._cache.pop("margin_short_map_disp", None)
    monkeypatch.setattr(fu, "_fetch_twse_margin_short_web", lambda: {"2330": {"d": 1}})
    monkeypatch.setattr(fu, "_fetch_twse_margin_short", lambda: {})
    monkeypatch.setattr(fu, "_fetch_tpex_margin_short", lambda tries=1: {"6488": {"d": 1}})
    full = fu.fetch_margin_short_map_display()
    assert set(full) == {"2330", "6488"}
    monkeypatch.setattr(fu, "_fetch_tpex_margin_short", lambda tries=1: {})
    assert fu.fetch_margin_short_map_display(force=True) is full     # 部分失敗：保留完整
    monkeypatch.setattr(fu, "_fetch_tpex_margin_short", lambda tries=1: {"6488": {"d": 2}})
    newer = fu.fetch_margin_short_map_display(force=True)
    assert newer["6488"] == {"d": 2}
    fu._cache.pop("margin_short_map_disp", None)


def test_warm_job_only_refreshes_near_expiry(monkeypatch):
    calls = []
    monkeypatch.setattr(ce, "get_ex_dividend", lambda days=21, force=False: calls.append(("ex", days, force)))
    monkeypatch.setattr(fu, "fetch_margin_short_map_display", lambda force=False: calls.append(("mg", force)))
    # 沒有快取 → 一般抓
    monkeypatch.setattr(ce, "cache_age", lambda k: (None, None))
    monkeypatch.setattr(fu, "cache_age", lambda k: (None, 1800))
    sj.job_warm_research_maps()
    assert calls == [("ex", 60, False), ("mg", False)]
    # 還很新 → 不動
    calls.clear()
    monkeypatch.setattr(ce, "cache_age", lambda k: (100, 3600))
    monkeypatch.setattr(fu, "cache_age", lambda k: (100, 1800))
    sj.job_warm_research_maps()
    assert calls == []
    # 剩不到 12 分鐘 → 提前重抓（force）
    monkeypatch.setattr(ce, "cache_age", lambda k: (3000, 3600))
    monkeypatch.setattr(fu, "cache_age", lambda k: (1200, 1800))
    sj.job_warm_research_maps()
    assert calls == [("ex", 60, True), ("mg", True)]


def test_cache_age_helpers():
    ce._cache["t_age"] = (time.time() - 50, {}, 3600)
    age, ttl = ce.cache_age("t_age")
    assert 49 <= age <= 52 and ttl == 3600
    assert ce.cache_age("nope_x") == (None, None)
    ce._cache.pop("t_age", None)
    fu._cache.pop("margin_short_map_disp", None)
    assert fu.cache_age("margin_short_map_disp") == (None, fu._TTL_OVERRIDE["margin_short_map_disp"])


class _Store:
    def __init__(self):
        self.n = 0
        self.last_read_error_at = 0.0

    def get_performance_summary(self):
        self.n += 1
        return {"n": self.n}


def test_perf_summary_cached_60s(monkeypatch):
    appmod._PERF_CACHE.update(t=0.0, v=None)
    st = _Store()
    assert appmod._perf_summary_cached(st) == {"n": 1}
    assert appmod._perf_summary_cached(st) == {"n": 1} and st.n == 1
    appmod._PERF_CACHE["t"] -= 61
    assert appmod._perf_summary_cached(st) == {"n": 2}
    appmod._PERF_CACHE.update(t=0.0, v=None)


def test_perf_summary_not_cached_on_db_error():
    appmod._PERF_CACHE.update(t=0.0, v=None)
    st = _Store()

    def bad():
        st.last_read_error_at = time.time() + 1
        return {"n": "err"}
    st.get_performance_summary = bad
    appmod._perf_summary_cached(st)
    assert appmod._PERF_CACHE["v"] is None
