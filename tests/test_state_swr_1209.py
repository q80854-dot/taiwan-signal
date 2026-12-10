"""2026-12-09 記憶體／效能計畫 Step 2a：/api/state 背景刷新（stale-while-revalidate）。

驗證：
- 市場總覽快取新鮮 → 直接回，不排背景工作。
- 過期但在 2 倍 TTL 內 → 回上一次的資料（保留它自己的 fetched_at，另加 stale_sec），背景單飛重抓。
- 超過 2 倍 TTL 或沒有資料 → 照舊同步抓。
- 重大訊息：最近一次抓取失敗時不沿用舊結果（照實回報失敗）。
"""
import threading
import time

import app as appmod
import data_fetcher as df
import fundamentals as fu


class _Gate:
    """讓背景工作卡住，好檢查「同一時間只排一個」。"""
    def __init__(self):
        self.ev = threading.Event()
        self.calls = 0

    def fn(self):
        self.calls += 1
        self.ev.wait(5)
        return {"fetched_at": "new"}


def _put_overview(age_sec, data=None):
    df._cache["market_overview"] = {"data": data or {"fetched_at": "2026-12-09T01:00:00+00:00", "market_status": "normal"},
                                    "ts": time.time() - age_sec}


def test_fresh_overview_no_background(monkeypatch):
    monkeypatch.setattr(df, "_overview_ttl", lambda: 300)
    _put_overview(10)
    called = []
    monkeypatch.setattr(appmod, "_swr_refresh", lambda *a: called.append(a) or True)
    out = appmod._overview_for_state()
    assert out["market_status"] == "normal" and "stale_sec" not in out
    assert called == []
    df._cache.pop("market_overview", None)


def test_stale_overview_returns_old_with_age_and_single_flight(monkeypatch):
    monkeypatch.setattr(df, "_overview_ttl", lambda: 300)
    _put_overview(400)
    g = _Gate()
    monkeypatch.setattr(df, "fetch_market_overview", g.fn)
    try:
        a = appmod._overview_for_state()
        b = appmod._overview_for_state()
        assert a["fetched_at"] == "2026-12-09T01:00:00+00:00"   # 沿用的資料保留自己的取得時間
        assert 399 <= a["stale_sec"] <= 402 and b["stale_sec"] >= 399
        time.sleep(0.2)
        assert g.calls == 1                                       # 背景只排一次
        assert "market_overview" in appmod._SWR_RUNNING
    finally:
        g.ev.set()
        for _ in range(50):
            if "market_overview" not in appmod._SWR_RUNNING:
                break
            time.sleep(0.05)
        df._cache.pop("market_overview", None)
    assert "market_overview" not in appmod._SWR_RUNNING


def test_too_old_or_missing_overview_fetches_sync(monkeypatch):
    monkeypatch.setattr(df, "_overview_ttl", lambda: 300)
    monkeypatch.setattr(df, "fetch_market_overview", lambda: {"fetched_at": "sync"})
    called = []
    monkeypatch.setattr(appmod, "_swr_refresh", lambda *a: called.append(a) or True)
    _put_overview(700)                       # 超過 2 倍 TTL
    assert appmod._overview_for_state() == {"fetched_at": "sync"}
    df._cache.pop("market_overview", None)   # 沒資料（開機、掃描開始清快取）
    assert appmod._overview_for_state() == {"fetched_at": "sync"}
    assert called == []


def test_background_failure_releases_flag(monkeypatch):
    def boom():
        raise RuntimeError("x")
    assert appmod._swr_refresh("t_boom", boom) is True
    for _ in range(50):
        if "t_boom" not in appmod._SWR_RUNNING:
            break
        time.sleep(0.05)
    assert "t_boom" not in appmod._SWR_RUNNING


def _news_setup(age_sec, last_ok):
    fu._cache["material_news_risk_map"] = {"data": {"2330": [{"subject": "x"}]}, "ts": time.time() - age_sec}
    fu._cache["material_news_fetch_ok"] = {"data": last_ok, "ts": time.time() - age_sec}
    fu._cache.pop("material_news_recent_fail", None)


def _news_clear():
    for k in ("material_news_risk_map", "material_news_fetch_ok", "material_news_recent_fail"):
        fu._cache.pop(k, None)


def test_material_news_stale_uses_last_success(monkeypatch):
    ttl = fu._TTL_OVERRIDE["material_news_risk_map"]
    _news_setup(ttl + 30, True)
    called = []
    monkeypatch.setattr(appmod, "_swr_refresh", lambda *a: called.append(a[0]) or True)
    try:
        m, ok, stale = appmod._material_news_for_state()
        assert m == {"2330": [{"subject": "x"}]} and ok is True and stale >= ttl + 29
        assert called == ["material_news_risk_map"]
    finally:
        _news_clear()


def test_material_news_last_failed_goes_sync(monkeypatch):
    ttl = fu._TTL_OVERRIDE["material_news_risk_map"]
    _news_setup(ttl + 30, False)
    called = []
    monkeypatch.setattr(appmod, "_swr_refresh", lambda *a: called.append(a[0]) or True)
    monkeypatch.setattr(fu, "_fetch_material_news_map", lambda: ({}, False))
    try:
        m, ok, stale = appmod._material_news_for_state()
        assert m == {} and ok is False and stale is None   # 最近一次失敗：不拿舊結果冒充成功
        assert called == []
    finally:
        _news_clear()


def test_api_state_exposes_news_stale_field():
    from tests._appsrc import app_source
    src = app_source()
    assert '"material_news_stale_sec": news_stale' in src
    assert "market   = _overview_for_state()" in src
