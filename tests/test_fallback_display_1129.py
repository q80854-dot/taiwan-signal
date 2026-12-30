"""2026-11-29 資料源備援總檢查 A 類（二）：顯示正確性（不動訊號）回歸測試。"""
import time
import types

import pytest


# ── A7：資料庫讀取失敗時 /api/state 要回 db_ok=False（前端顯示「暫時無法讀取」而不是把 0 當真） ──
def test_api_state_flags_db_read_failure(monkeypatch):
    import app as app_module
    from state_store import store
    import data_fetcher
    monkeypatch.setenv("REQUIRE_LOGIN", "0")
    monkeypatch.setattr(data_fetcher, "fetch_market_overview", lambda *a, **k: {"can_trade": True})
    c = app_module.app.test_client()
    j = c.get("/api/state").get_json()
    assert j.get("db_ok") is True
    orig = store.get_performance_summary

    def broken():
        store._read_failed()
        return {"db_error": True, "total": 0}
    monkeypatch.setattr(store, "get_performance_summary", broken)
    import protect
    protect.clear_cache()
    app_module._RESP_CACHE.clear()        # 2026-12-04：/api/state 同時請求共用 5 秒結果，測試要看重算後的值
    app_module._PERF_CACHE.update(t=0.0, v=None)   # 2026-12-09：勝率統計快取 60 秒，測試要讓它重查資料庫
    j = c.get("/api/state").get_json()
    assert j.get("db_ok") is False


def test_dashboard_has_db_warning_banner():
    s = open(__import__("app").TEMPLATE_DIR + "/dashboard.html", encoding="utf-8").read()
    assert "function dbWarn(" in s and "dbWarn(d.db_ok===false||d.partial_numbers===true)" in s


# ── A8：監看清單公告回傳來源狀態 ──
def test_news_watch_returns_source_status(monkeypatch):
    import app as app_module
    from state_store import store
    monkeypatch.setenv("REQUIRE_LOGIN", "0")
    old = store.get_meta("material_news_last_poll")
    store.set_meta("material_news_last_poll", None)            # 還沒讀到任何一個市場
    try:
        j = app_module.app.test_client().get("/api/news/watch").get_json()
    finally:
        store.set_meta("material_news_last_poll", old)
    assert j["source_ok"] is False and j["down"] == ["上市", "上櫃"]


# ── A9：公司概況失敗時保留舊資料與原取得時間，並提早重試（不再被當成新的用 12 小時） ──
def test_company_info_failure_keeps_fetch_time_and_retries(monkeypatch):
    import company_info as ci
    ci._cache.clear()
    calls = []

    def ok():
        calls.append("ok"); return {"x": 1}
    assert ci._cached("t_a9", ok) == {"x": 1}
    t0 = ci._cache["t_a9"]["fetched_at"]
    ci._cache["t_a9"]["at"] -= ci._TTL + 1                    # 讓它過期
    assert ci._cached("t_a9", lambda: (_ for _ in ()).throw(RuntimeError("down"))) == {"x": 1}
    ent = ci._cache["t_a9"]
    assert ent["fetched_at"] == t0                             # 取得時間沒被改成「現在」
    assert time.time() - ent["at"] > ci._TTL - 200             # 約 2 分鐘後就會重試


def test_revenue_state_not_overwritten_on_failure(monkeypatch):
    import fundamentals as f
    f._cache.pop("monthly_revenue", None)
    f._rev_state.update({"n_total": 1800, "fetched_at": 123.0})
    monkeypatch.setattr(f, "_fetch_twse_monthly_revenue", lambda: {})
    monkeypatch.setattr(f, "_fetch_tpex_monthly_revenue", lambda: {})
    monkeypatch.setattr(f, "_fetch_mops_period", lambda per: {})
    f.fetch_monthly_revenue_map(force=True)
    assert f._rev_state["n_total"] == 1800 and f._rev_state["fetched_at"] == 123.0
    assert f._rev_state.get("last_error")


# ── A11：AI 報告第一家失敗改試下一家；被截斷視為失敗；規則版不印 None% ──
def test_llm_falls_back_to_next_provider(monkeypatch):
    import llm
    for k in ("LLM_PROVIDER", "GEMINI_API_KEY", "GOOGLE_API_KEY", "GROQ_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", "g")
    monkeypatch.setenv("GROQ_API_KEY", "q")
    monkeypatch.setattr(llm, "_gemini", lambda *a: None)
    monkeypatch.setattr(llm, "_groq", lambda *a: "groq 報告")
    assert llm.complete("s", "u") == "groq 報告"


def test_gemini_truncated_output_is_failure(monkeypatch):
    import llm, requests
    resp = types.SimpleNamespace(status_code=200, text="", json=lambda: {
        "candidates": [{"finishReason": "MAX_TOKENS", "content": {"parts": [{"text": "半篇"}]}}]})
    monkeypatch.setattr(requests, "post", lambda *a, **k: resp)
    assert llm._gemini_once("m", "s", "u", 10, 5)[0] is None


def test_rule_report_formats_missing_as_dash():
    import reports
    assert reports._pct_plain(None) == "—" and reports._pct_plain(45.1) == "45.1%"
    assert reports._pct(None) == "—" and reports._num(None) == "—"      # 原有格式函式缺值也顯示「—」


# ── A12：市場總覽拋出非逾時例外時，掃描 fail-closed 而不是整次中斷；/api/state 不整頁 500 ──
def test_api_state_survives_overview_exception(monkeypatch):
    import app as app_module, data_fetcher, protect
    monkeypatch.setenv("REQUIRE_LOGIN", "0")
    protect.clear_cache()

    def boom(*a, **k):
        raise ValueError("bad json")
    monkeypatch.setattr(data_fetcher, "fetch_market_overview", boom)
    monkeypatch.setattr(data_fetcher, "_cache", {k: v for k, v in data_fetcher._cache.items() if k != "market_overview"})   # 別的測試留下的總覽
    r = app_module.app.test_client().get("/api/state")
    assert r.status_code == 200
    assert r.get_json()["market_overview"]["market_status"] == "data_error"


def test_overview_timeout_returns_data_error():
    import app as app_module
    out = app_module._overview_with_timeout(lambda: time.sleep(2) or {"ok": 1}, timeout=0.2)
    assert out["market_status"] == "data_error" and out["can_trade"] is False


def test_scan_overview_exception_is_fail_closed():
    src = open(__import__("scanner").__file__, encoding="utf-8").read()
    i = src.index("Step 1/5")
    assert "fetch_market_overview_error:" in src[i:i + 2500]
