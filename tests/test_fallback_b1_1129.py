"""2026-11-29 資料源備援 B 類第一批（異常時保守處理，正常日不變）回歸測試。"""
from datetime import date, timedelta

import pytest


# ── B4：月營收 ──
@pytest.fixture()
def rev(monkeypatch):
    import fundamentals as f
    f._cache.pop("monthly_revenue", None)
    f._REV_FAIL_UNTIL[0] = 0.0
    monkeypatch.setattr(f, "_fetch_mops_period", lambda per: {})
    return f


def test_revenue_one_side_failure_keeps_other_side(monkeypatch, rev):
    f = rev
    tse = {"2330": {"yoy_pct": 10, "period": "11510", "source": "twse_openapi"}}
    otc = {"6488": {"yoy_pct": 5, "period": "11510", "source": "tpex_openapi"}}
    monkeypatch.setattr(f, "_fetch_twse_monthly_revenue", lambda: tse)
    monkeypatch.setattr(f, "_fetch_tpex_monthly_revenue", lambda: otc)
    assert set(f.fetch_monthly_revenue_map(force=True)) == {"2330", "6488"}
    monkeypatch.setattr(f, "_fetch_twse_monthly_revenue", lambda: {})       # 上市這次失敗
    out = f.fetch_monthly_revenue_map(force=True)
    assert "2330" in out and "6488" in out                                  # 上市沿用舊資料，不被整份覆蓋
    assert not f._rev_cache_fresh() or (f._cache["monthly_revenue"]["ts"] < __import__("time").time() - 60)


def test_revenue_cold_start_failure_not_cached_as_fresh(monkeypatch, rev):
    f = rev
    calls = []
    monkeypatch.setattr(f, "_fetch_twse_monthly_revenue", lambda: calls.append(1) or {})
    monkeypatch.setattr(f, "_fetch_tpex_monthly_revenue", lambda: {})
    assert f.fetch_monthly_revenue_map() == {}
    assert "monthly_revenue" not in f._cache                                # 沒把空資料存成新鮮快取
    assert f.fetch_monthly_revenue_map() == {} and len(calls) == 1          # 2 分鐘內不重打


def test_revenue_cold_start_uses_mops(monkeypatch, rev):
    f = rev
    monkeypatch.setattr(f, "_fetch_twse_monthly_revenue", lambda: {})
    monkeypatch.setattr(f, "_fetch_tpex_monthly_revenue", lambda: {})
    monkeypatch.setattr(f, "_fetch_mops_period",
                        lambda per: {"2330": {"yoy_pct": 9, "period": per, "source": "mops_sii"}})
    assert f.fetch_monthly_revenue_map(force=True)["2330"]["source"] == "mops_sii"


# ── B3：除權息預告表 ──
def test_exdiv_failure_uses_last_good_and_flags(monkeypatch):
    import calendar_events as ce, event_filter as ef
    today = ce._tw_taipei_today()
    soon = (today + timedelta(days=1)).isoformat()
    good = {"上市": ([{"date": soon, "code": "2330", "name": "台積電", "type": "息", "cash": "", "market": "上市"}], None),
            "上櫃": ([], None)}
    monkeypatch.setattr(ce, "_fetch_ex", lambda url, m, *a: good[m])
    ce._cache.clear(); ef._cache.clear()
    assert "2330" in ef.imminent_exdiv_codes(2) and ef.exdiv_status(2) == "ok"
    # 上市來源失敗 → 沿用資料庫最後一份成功的預告表，仍擋住 2330，狀態標 stale
    monkeypatch.setattr(ce, "_fetch_ex", lambda url, m, *a: ([], "上市 HTTP 503") if m == "上市" else ([], None))
    ce._cache.clear(); ef._cache.clear()
    try:
        assert "2330" in ef.imminent_exdiv_codes(2) and ef.exdiv_status(2) == "stale"
    finally:
        from state_store import store
        for m in ("上市", "上櫃"):
            store.set_meta(f"exdiv_last_good:{m}", {})
        ce._cache.clear(); ef._cache.clear()


def test_exdiv_no_data_is_unavailable(monkeypatch):
    import calendar_events as ce, event_filter as ef
    from state_store import store
    for m in ("上市", "上櫃"):
        store.set_meta(f"exdiv_last_good:{m}", {})
    monkeypatch.setattr(ce, "_fetch_ex", lambda url, m, *a: ([], f"{m} HTTP 503"))
    ce._cache.clear(); ef._cache.clear()
    ef.imminent_exdiv_codes(2)
    assert ef.exdiv_status(2) == "unavailable"


def test_exdiv_partial_failure_short_cache(monkeypatch):
    import calendar_events as ce
    soon = (ce._tw_taipei_today() + timedelta(days=1)).isoformat()
    row = [{"date": soon, "code": "2330", "name": "", "type": "", "cash": "", "market": "上市"}]
    monkeypatch.setattr(ce, "_fetch_ex", lambda url, m, *a: ([], "x") if m == "上櫃" else (row, None))
    ce._cache.clear()
    ce.get_ex_dividend(days=3)
    assert ce._cache["ex3"][2] == 120                                        # 部分失敗只快取 2 分鐘


# ── B2：寫入資料庫失敗的訊號不推播，並告警 ──
def test_unsaved_signals_not_pushed(monkeypatch):
    import telegram_bot as tb
    from state_store import store
    from scanner import TWScanEngine
    alerts = []
    monkeypatch.setattr(tb, "send_alert", lambda m, lvl="info", **k: alerts.append(m))   # 2026-12-06：入帳失敗告警改帶 private=True
    monkeypatch.setattr(store, "save_signal", lambda sig: sig["code"] != "2330")
    monkeypatch.setattr(store, "add_event", lambda *a, **k: None)
    eng = TWScanEngine()
    sigs = [{"code": "2330", "name": "台積電"}, {"code": "2317", "name": "鴻海"}]
    eng.signals_today = list(sigs)
    out = eng._persist_final_signals(sigs)
    assert [x["code"] for x in out] == ["2317"]
    assert [x["code"] for x in eng.signals_today] == ["2317"]
    assert alerts and "台積電" in alerts[0]


# ── B7：融資抓不到時留空並標為未知（數值效果不變：不扣分） ──
def test_margin_failure_is_unknown_not_zero():
    import data_fetcher, risk_manager
    m = data_fetcher._margin_fail("http_503")
    assert m["chg_pct"] is None
    r = risk_manager.check_margin_change({"margin": m})
    assert r.get("data_available") is False and not r.get("triggered")


# ── B8：加權指數 FMNAV 沒有昨收，不能當成「漲跌 0」 ──
def test_twii_fmnav_without_prev_is_not_used(monkeypatch):
    import types
    import data_fetcher as df
    monkeypatch.setattr(df, "_fetch_fugle_index", lambda sym: None)
    monkeypatch.setattr(df, "YFINANCE_OK", False)

    def get(url, **k):
        if "FMNAV" in url:
            return types.SimpleNamespace(status_code=200, json=lambda: {"data": [["115/11/27", "23,456.78"]]})
        return types.SimpleNamespace(status_code=503, json=lambda: {})
    monkeypatch.setattr(df.requests, "get", get)
    out = df._fetch_twii()
    assert out["source"] == "error"                 # 全部失敗 → data_error（不再回 chg=0 的「持平」）


# ── B11：所有來源與前次清單都拿不到時，不用捏造的備用清單 ──
def test_fallback_universe_is_empty_not_fake(monkeypatch):
    import stock_universe as su, telegram_bot as tb
    sent = []
    monkeypatch.setattr(tb, "send_alert", lambda m, lvl="info": sent.append(m))
    assert su._get_fallback_universe() == []


# ── B12：處置／注意名單部分失敗時沿用上一份，不讓處置股被放回掃描池 ──
def test_market_flags_partial_failure_unions_previous():
    import market_extras as me
    prev = {"halt": {"1111": {}}, "altered": ["2222"], "otc_disposal": {"3333": {}}, "otc_attention": {},
            "margin_stop": {"4444": {}}, "errors": []}
    now = {"halt": {}, "altered": [], "otc_disposal": {}, "otc_attention": {"5555": {}},
           "margin_stop": {}, "errors": ["上櫃處置注意: timeout", "停資停券: timeout"]}
    out = me._merge_prev(now, prev)
    assert "3333" in out["otc_disposal"] and "5555" in out["otc_attention"]
    # 12/26：暫停交易、變更交易的來源這次都成功 → 以這次為準（已解除的不再留在名單上）
    assert "1111" not in out["halt"] and "2222" not in out["altered"]
    assert "4444" in out["margin_stop"]                       # 失敗來源的資訊欄位沿用上一份
    assert out["stale_sources"]


def test_market_flags_merge_only_failed_source_fields_1226():
    import market_extras as me
    prev = {"halt": {"1111": {}}, "altered": ["2222"], "otc_disposal": {"3333": {}}, "otc_attention": {"6666": {}},
            "twse_disposal": {"7777": {}}, "twse_attention": {}, "errors": []}
    now = {"halt": {"9999": {}}, "altered": [], "otc_disposal": {}, "otc_attention": {}, "twse_disposal": {},
           "twse_attention": {}, "errors": ["上櫃變更交易: timeout"]}
    out = me._merge_prev(now, prev)
    assert set(out["halt"]) == {"1111", "9999"} and out["altered"] == ["2222"]   # 上櫃變更交易也寫 halt、altered
    assert out["otc_disposal"] == {} and out["twse_disposal"] == {}               # 處置注意來源成功：已解除的移除
    out = me._merge_prev(dict(now, errors=["上市處置注意: HTTP 500"]), prev)
    assert "7777" in out["twse_disposal"] and "1111" not in out["halt"]
    assert me._failed_names({"errors": ["上櫃變更交易: x"]}) == {"上櫃變更交易"}


def test_twse_disposal_list_uses_last_good(monkeypatch):
    import types
    import stock_universe as su, market_extras
    monkeypatch.setattr(market_extras, "hard_exclude_codes", lambda: set())
    monkeypatch.setattr(market_extras, "otc_watch_codes", lambda: set())
    ok = types.SimpleNamespace(status_code=200, json=lambda: {"stat": "OK", "fields": ["證券代號"], "data": [["2330"]]})
    monkeypatch.setattr(su.requests, "get", lambda *a, **k: ok)
    assert "2330" in su._fetch_disposal_and_attention_codes()
    bad = types.SimpleNamespace(status_code=503, json=lambda: {})
    monkeypatch.setattr(su.requests, "get", lambda *a, **k: bad)
    try:
        assert "2330" in su._fetch_disposal_and_attention_codes()   # 抓不到時沿用上一份
    finally:
        from state_store import store                               # 測試共用資料庫：不留下名單，避免污染其他測試
        for label in ("處置", "注意"):
            store.set_meta(f"blacklist_last_good:{label}", {})
