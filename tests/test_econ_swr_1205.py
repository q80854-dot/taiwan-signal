"""2026-12-05：財經日曆快取過期時不讓會員當場等外部 API（FMP＋FRED 3～5 秒）。"""
import threading
import time

import econ_calendar as ec


def _fake_fetch(calls, delay=0.0):
    def f(days_back, days_ahead):
        calls.append((days_back, days_ahead))
        time.sleep(delay)
        out = {"events": [{"zh": f"v{len(calls)}"}], "status": "ok", "sources": {"fmp": True}, "at": time.time()}
        ec._cache["econ"] = (time.time(), out)
        return out
    return f


def test_recently_expired_cache_is_served_while_refreshing(monkeypatch):
    calls = []
    monkeypatch.setattr(ec, "_fetch_fresh", _fake_fetch(calls, delay=1.5))
    monkeypatch.setattr(ec, "_hot_window", lambda now_utc=None: False)
    old = {"events": [{"zh": "old"}], "status": "ok"}
    monkeypatch.setitem(ec._cache, "econ", (time.time() - ec._TTL - 5, old))
    t0 = time.time()
    assert ec.fetch_economic_calendar() is old                 # 立即回上一份，不等外部 API
    assert ec.fetch_economic_calendar() is old                 # 背景更新中再來一次也不重複抓
    assert time.time() - t0 < 1.0                                # 背景抓取刻意延遲 1.5 秒；回應不等它
    for _ in range(250):
        if ec._cache["econ"][1] is not old and not ec._fetch_lock.locked():
            break
        time.sleep(0.02)
    assert len(calls) == 1
    assert ec.fetch_economic_calendar()["events"][0]["zh"] == "v1"


def test_long_expired_cache_is_refetched_synchronously(monkeypatch):
    calls = []
    monkeypatch.setattr(ec, "_fetch_fresh", _fake_fetch(calls))
    monkeypatch.setattr(ec, "_hot_window", lambda now_utc=None: False)
    monkeypatch.setitem(ec._cache, "econ", (time.time() - ec._TTL - ec._SWR_GRACE - 5,
                                            {"events": [], "status": "ok"}))
    assert ec.fetch_economic_calendar()["events"][0]["zh"] == "v1" and len(calls) == 1


def test_failed_cache_is_not_served_stale(monkeypatch):
    calls = []
    monkeypatch.setattr(ec, "_fetch_fresh", _fake_fetch(calls))
    monkeypatch.setitem(ec._cache, "econ", (time.time() - ec._FAIL_TTL - 5,
                                            {"events": [], "status": "no_source"}))
    assert ec.fetch_economic_calendar()["status"] == "ok" and len(calls) == 1


def test_concurrent_cold_requests_fetch_once(monkeypatch):
    calls = []
    monkeypatch.setattr(ec, "_fetch_fresh", _fake_fetch(calls, delay=0.2))
    monkeypatch.delitem(ec._cache, "econ", raising=False)
    res = []
    ts = [threading.Thread(target=lambda: res.append(ec.fetch_economic_calendar())) for _ in range(5)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len(calls) == 1 and len(res) == 5


def test_force_always_fetches(monkeypatch):
    calls = []
    monkeypatch.setattr(ec, "_fetch_fresh", _fake_fetch(calls))
    monkeypatch.setitem(ec._cache, "econ", (time.time(), {"events": [], "status": "ok"}))
    ec.fetch_economic_calendar(force=True)
    assert len(calls) == 1


def test_hot_window_never_serves_expired_values(monkeypatch):
    """美國數據公布時段：公布值與初值校正正在變動，過期就當場抓，不先回舊資料。"""
    calls = []
    monkeypatch.setattr(ec, "_fetch_fresh", _fake_fetch(calls))
    monkeypatch.setattr(ec, "_hot_window", lambda now_utc=None: True)
    old = {"events": [{"zh": "old"}], "status": "ok"}
    monkeypatch.setitem(ec._cache, "econ", (time.time() - 95, old))
    out = ec.fetch_economic_calendar()
    assert out is not old and out["events"][0]["zh"] == "v1" and len(calls) == 1


def test_background_refresh_skips_when_cache_already_fresh(monkeypatch):
    calls = []
    monkeypatch.setattr(ec, "_fetch_fresh", _fake_fetch(calls))
    monkeypatch.setattr(ec, "_hot_window", lambda now_utc=None: False)
    monkeypatch.setitem(ec._cache, "econ", (time.time(), {"events": [], "status": "ok"}))
    ec._refresh_in_background(1, 14)
    for _ in range(50):
        if not ec._fetch_lock.locked():
            break
        time.sleep(0.02)
    assert calls == []
