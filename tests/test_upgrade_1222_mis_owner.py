"""2026-12-22 OWNER-1222-MIS-OWNER-ONLY：取得證交所授權前，盤中即時資料（MIS 快照與其衍生值）只給站主。
會員與訪客拿到「僅站主可見」＋證交所基本市況報導連結；排程與掃描照舊；內容依身分不同的快取分開存。"""
import time

import pytest

import intraday_access
import members
import req_budget


@pytest.fixture
def mk_client(monkeypatch):
    import app as app_module

    def _mk(owner):
        app_module.app.config["TESTING"] = True
        app_module._RATE.clear()
        monkeypatch.setattr(members, "viewer_is_owner", lambda: owner)
        monkeypatch.setattr(app_module, "_viewer_is_owner", lambda: owner, raising=False)
        return app_module.app.test_client()
    return _mk


def test_scheduler_context_is_always_allowed(monkeypatch):
    monkeypatch.setattr(members, "viewer_is_owner", lambda: False)
    assert req_budget.in_request() is False
    assert intraday_access.allowed() is True            # 排程、掃描不受影響
    tok = intraday_access._LIVE.set(False)               # 執行緒上殘留的綁定值也不影響排程
    try:
        assert intraday_access.allowed() is True
    finally:
        intraday_access._LIVE.reset(tok)


def test_background_web_job_keeps_request_binding(monkeypatch):
    monkeypatch.setattr(members, "viewer_is_owner", lambda: (_ for _ in ()).throw(RuntimeError("背景不可重判")))
    tok = intraday_access._LIVE.set(True)
    try:
        job = req_budget.web_job(intraday_access.allowed)
    finally:
        intraday_access._LIVE.reset(tok)
    assert job() is True                                  # 背景沿用請求當下的值，不在背景執行緒重新判斷身分
    tok = intraday_access._LIVE.set(False)
    try:
        job = req_budget.web_job(intraday_access.allowed)
    finally:
        intraday_access._LIVE.reset(tok)
    assert job() is False


@pytest.mark.parametrize("path", ["/api/quote/2330", "/api/intraday/overview", "/api/intraday/series"])
def test_member_endpoints_restricted(mk_client, path):
    j = mk_client(False).get(path).get_json()
    assert j["ok"] is False and j["restricted"] is True and j["link"] == intraday_access.MIS_PAGE
    assert "price" not in j and "indices" not in j and "series" not in j


def test_member_live_quotes_restricted(mk_client):
    j = mk_client(False).get("/api/quotes/live", headers={"X-LQ-Codes": "2330"}).get_json()
    assert j["restricted"] is True and j["quotes"] == {}


def test_member_kline_restricted_but_keeps_market_notices(mk_client, monkeypatch):
    import data_fetcher
    import intraday_kline as ik
    monkeypatch.setattr(data_fetcher, "get_market_session", lambda: {"session": "open"})
    monkeypatch.setattr(data_fetcher, "prev_trading_day", lambda now: "2031-03-03")
    monkeypatch.setattr(ik, "build", lambda *a, **k: (_ for _ in ()).throw(AssertionError("會員不可組 K 線")))
    j = mk_client(False).get("/api/intraday/kline").get_json()
    assert j["restricted"] is True and "bars" not in j and isinstance(j["notices"], list)


def test_owner_series_not_restricted(mk_client, monkeypatch):
    from state_store import store
    monkeypatch.setattr(store, "read_meta", lambda k: ("missing", None))
    j = mk_client(True).get("/api/intraday/series").get_json()
    assert j["ok"] is True and not j.get("restricted")


def test_live_universe_hides_mis_rows_for_members(monkeypatch):
    import stock_universe as su
    base = [{"code": "1101", "close": 40.0, "change_pct": 1.0, "quote_date": "2031-03-04"},
            {"code": "2330", "close": 900.0, "change_pct": 2.0, "intraday_base": True},
            {"code": "2317", "close": 100.0, "change_pct": 0.5, "live": True}]
    monkeypatch.setattr(su, "build_full_universe", lambda *a, **k: [dict(r) for r in base])
    monkeypatch.setattr(su, "_get_live_snapshot", lambda: (_ for _ in ()).throw(AssertionError("會員不可讀快照")))
    monkeypatch.setattr(intraday_access, "allowed", lambda: False)
    u = {r["code"]: r for r in su.build_live_universe(include_backup=True)}
    assert u["1101"]["close"] == 40.0                     # 官方日行情照常
    assert u["2330"]["close"] is None and u["2330"]["change_pct"] is None and u["2330"]["live_hidden"]
    assert u["2317"]["close"] is None


def test_live_snapshot_gate(monkeypatch):
    import stock_universe as su
    monkeypatch.setitem(su._live_cache, "ts", time.time())
    monkeypatch.setitem(su._live_cache, "snap", {"at": time.time(), "quotes": {}})
    monkeypatch.setattr(intraday_access, "allowed", lambda: False)
    assert su._get_live_snapshot() is None
    monkeypatch.setattr(intraday_access, "allowed", lambda: True)
    assert su._get_live_snapshot() is not None


def test_shared_cache_key_split_by_role(monkeypatch):
    import app as app_module
    calls = []

    @app_module._shared_cache(60)
    def _probe_1222():
        calls.append(intraday_access.role_tag())
        return calls[-1]
    with app_module.app.test_request_context("/x"):
        monkeypatch.setattr(intraday_access, "allowed", lambda: True)
        body = lambda r: r.get_data(as_text=True) if hasattr(r, "get_data") else r
        assert body(_probe_1222()) == "o"
        monkeypatch.setattr(intraday_access, "allowed", lambda: False)
        assert body(_probe_1222()) == "m"                 # 站主版不會被會員拿到
        assert body(_probe_1222()) == "m" and calls == ["o", "m"]


def test_public_pulse_member_gets_official_close_only(mk_client, monkeypatch):
    import data_fetcher
    from state_store import store
    snap = {"at": time.time(), "indices": {"TAIEX": {"price": 30000.0, "prev_close": 29900.0, "date": "2031-03-04",
                                                       "time": "10:15:00"}}}
    monkeypatch.setattr(store, "get_meta", lambda k, *a: {"intraday_snapshot": snap,
                                                           "index_intraday": {"date": "2031-03-04",
                                                                              "series": {"TAIEX": [["09:01", 29950.0]]}}}.get(k))
    monkeypatch.setattr(data_fetcher, "twse_index_history_web",
                        lambda n: ([("2031-03-03", 0, 0, 0, 29800.0), ("2031-03-04", 0, 0, 0, 29900.0)],))
    j = mk_client(False).get("/api/public/pulse").get_json()
    assert j["price"] == 29900.0 and j["price_type"] == "official_close" and j["date"] == "2031-03-04"
    assert j["series"] == [] and j["live_restricted"] is True
    assert j["ok"] is True                                # 首頁只在 ok 時顯示指數（正式環境 12/22 14:36 回 ok:false）


def test_frontend_handles_restricted():
    from tests._appsrc import dashboard_part
    core = dashboard_part("30-core.js")
    assert "function iaRestricted" in core and "mis.twse.com.tw" in core
    for part in ("34-radar-market.js", "41-overview.js", "44-intraday-kline.js"):
        assert ".restricted)" in dashboard_part(part), part   # 各段自己判斷（分段單獨執行的測試沒有 30-core 的小工具）
    assert "/api/intraday/" not in dashboard_part("36-market-overview.js")   # 12/27：舊的盤中列移除，這一段不再讀盤中資料
