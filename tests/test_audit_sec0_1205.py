"""2026-12-05 全系統稽核第 0 批「隱私資安」：
NEW-01 會員從質檢流動性反推站主本金；NEW-02 scrub_private 出錯時放行；SEC-03 登入牆關閉時站主讀取／寫入對外開放；
SEC-11 站主寫入動作缺 X-TS；NEW-03 額度降級的個股回應寫進角色共用快取。"""
import json
import time
import uuid

import pytest

import members
import app as app_module


@pytest.fixture()
def cl(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "cid.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "secret-for-test")
    monkeypatch.setenv("OWNER_EMAILS", "boss@example.com")
    members._ready["ok"] = False
    app_module.app.config["TESTING"] = True
    app_module._RATE.clear()
    import protect
    protect.clear_cache()
    yield app_module.app.test_client()
    protect.clear_cache()


def _as(c, sub, email):
    members.upsert_member(sub, email, "測試者")
    c.set_cookie(members.COOKIE, members.sign({"sub": sub, "exp": int(time.time()) + 3600}))


def _member(c):
    s = "m-" + uuid.uuid4().hex[:8]
    _as(c, s, s + "@example.com")
    return s


def _stub_check_signal_deps(monkeypatch):
    import state_store, stock_universe, data_fetcher, fundamentals, fund_score, market_extras
    sig = {"code": "2330", "ticker": "2330.TW", "name": "台積電", "direction": "buy", "status": "active",
           "result": "pending", "generated_at": "2026-12-04T08:20:00+08:00", "entry_price": 1000.0,
           "stop_loss": 950.0, "rr1": 2.0, "suggested_shares": 6000, "chase_level": "low"}
    monkeypatch.setattr(state_store.store, "get_recent_signals", lambda **k: [sig])
    monkeypatch.setattr(stock_universe, "get_stock_info_any", lambda tk: {"close": 1000.0, "volume_lots": 300})
    monkeypatch.setattr(data_fetcher, "fetch_ohlcv", lambda *a, **k: None)
    monkeypatch.setattr(fundamentals, "fetch_material_news_risk_map", lambda: {})
    monkeypatch.setattr(fund_score, "build_fundamental_profile", lambda c: {"score": None})

    def _boom(*a, **k):
        raise RuntimeError("stub")
    monkeypatch.setattr(market_extras, "stock_flags", _boom)
    monkeypatch.setattr(data_fetcher, "fetch_market_overview", _boom)


def test_member_check_signal_has_no_position_based_liquidity(monkeypatch):
    import health
    _stub_check_signal_deps(monkeypatch)
    own = health.check_signal("2330", owner=True)
    liq = next(i for i in own["checks"] if i["name"] == "流動性")
    assert liq["status"] == "warn" and "占當日成交" in liq["detail"]          # 6 張／300 張 = 2% → 站主版照舊
    mem = health.check_signal("2330", owner=False)
    s = json.dumps(mem, ensure_ascii=False)
    assert "占當日成交" not in s and "建議約" not in s
    liq = next(i for i in mem["checks"] if i["name"] == "流動性")
    assert liq["status"] == "info" and "300 張" in liq["detail"]              # 只給公開成交量
    assert mem["warn"] == own["warn"] - 1                                      # 判級不再透露部位大小


def test_scrub_private_fails_closed_for_members(cl, monkeypatch):
    from state_store import store
    perf = {"total": 1, "total_pnl": 36000, "equity_curve": [{"date": "起始", "balance": 500000}],
            "recent_trades": [{"code": "2330", "suggested_shares": 200, "pnl_twd": 12000}]}
    monkeypatch.setattr(store, "get_performance_summary", lambda *a, **k: json.loads(json.dumps(perf)))
    _member(cl)
    monkeypatch.setattr(members, "_strip", lambda d: (_ for _ in ()).throw(RuntimeError("boom")))
    r = cl.get("/api/performance")                         # 私有、且在回應快取清單內的路徑
    body = r.get_data(as_text=True)
    assert r.status_code == 500 and "500000" not in body and "36000" not in body
    assert r.headers.get("Cache-Control") == "no-store"
    assert r.headers.get("X-Content-Type-Options") == "nosniff"   # 原地改寫，保留全站安全標頭
    import protect
    assert not any(k[1] == "/api/performance" for k in protect._cache)


def test_member_state_has_no_breakeven_pct():
    out = members._strip({"active_signals": [{"code": "2330", "breakeven_pct": 0.585, "risk_pct": 1.0}]})
    assert "breakeven_pct" not in json.dumps(out) and out["active_signals"][0]["risk_pct"] == 1.0


def test_login_off_in_production_keeps_owner_paths_closed(cl, monkeypatch):
    """12/26 起正式環境不接受 REQUIRE_LOGIN=0／OWNER_FAIL_OPEN=1：設了也照樣要用 Google 登入。
    （12/05 當時：登入牆關閉、一般讀取全開，只擋站主專屬路徑。）"""
    monkeypatch.setenv("RENDER", "true")
    monkeypatch.setenv("REQUIRE_LOGIN", "0")
    monkeypatch.setenv("OWNER_FAIL_OPEN", "1")
    for path in ("/api/settings", "/api/watchlist"):
        r = cl.get(path)
        assert r.status_code == 401 and r.get_json().get("login_required") is True, path
    assert cl.post("/api/scan/force", headers={"X-TS": "1"}).status_code == 401
    with app_module.app.test_request_context("/api/market", method="GET"):
        assert members.gate().status_code == 401                               # 一般讀取也要先登入
        assert members.viewer_is_owner() is False                              # 沒登入就不是站主，開關救不了
    _as(cl, "boss", "boss@example.com")                                        # 以 Google 登入的站主照常使用
    assert cl.get("/api/watchlist").status_code != 403
    assert cl.get("/api/settings").status_code == 200                          # 登入牆與 owner_required 同一判定
    ran = []
    monkeypatch.setattr(app_module, "job_daily_scan", lambda **k: ran.append(k))  # 不真的掃描
    r = cl.post("/api/scan/force", headers={"X-TS": "1"})
    assert r.status_code == 200                                                # 完整路由（含 @owner_required）放行站主
    _member(cl)
    assert cl.get("/api/watchlist").status_code == 403                         # 一般會員仍擋


def test_owner_action_requires_x_ts(cl, monkeypatch):
    monkeypatch.setattr(members, "owner_required", lambda f: f)                # 只驗 X-TS 這一層
    called = []

    @app_module.owner_action("t")
    def _act():
        called.append(1)
        return "ok"
    with app_module.app.test_request_context("/x", method="POST"):
        r = _act()
        assert r[1] == 403 and not called
    with app_module.app.test_request_context("/x", method="POST", headers={"X-TS": "1"}):
        assert _act() == "ok" and called


def test_degraded_member_research_response_not_shared_cached(cl, monkeypatch):
    import finmind_data
    _member(cl)
    monkeypatch.setattr(app_module, "_member_fm_cache_only", lambda code: True)
    monkeypatch.setattr(finmind_data, "public_pack", lambda code: {"code": code, "degraded": True})   # 12/27：會員版只用官方資料
    r = cl.get("/api/finmind/stock/2330")
    assert r.status_code == 200
    import protect
    assert not any(k[1] == "/api/finmind/stock/2330" for k in protect._cache)   # 降級版不寫進共用快取
    monkeypatch.setattr(app_module, "_member_fm_cache_only", lambda code: False)
    cl.get("/api/finmind/stock/2330")
    assert any(k[1] == "/api/finmind/stock/2330" for k in protect._cache)       # 正常回應照常快取
