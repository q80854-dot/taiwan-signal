import base64
import json
import time

import pytest

import members
import app as app_module


@pytest.fixture()
def cl(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "cid.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "secret-for-test")
    members._ready["ok"] = False
    app_module.app.config["TESTING"] = True
    app_module._RATE.clear()
    import stock_universe as su
    uni = [{"code": "2330", "name": "台積電", "market": "TSE", "close": 1000.0, "change_pct": 1.0, "volume_lots": 5000, "sector": "半導體業"},
           {"code": "6488", "name": "環球晶", "market": "OTC", "close": 500.0, "change_pct": -2.0, "volume_lots": 800, "sector": "半導體業"}]
    monkeypatch.setattr(su, "build_full_universe", lambda force_refresh=False: uni)
    monkeypatch.setattr(su, "build_live_universe", lambda force_refresh=False: uni)
    return app_module.app.test_client()


def login(c, sub=None):
    import uuid
    sub = sub or "g-" + uuid.uuid4().hex[:10]       # 每次用新會員，避免本機資料庫殘留影響
    members.upsert_member(sub, f"{sub}@example.com", "測試者")
    c.set_cookie(members.COOKIE, members.sign({"sub": sub, "exp": int(time.time()) + 3600}))


H = {"X-TS": "1"}


def test_disabled_without_env(monkeypatch):
    monkeypatch.delenv("GOOGLE_CLIENT_ID", raising=False)
    monkeypatch.delenv("GOOGLE_CLIENT_SECRET", raising=False)
    c = app_module.app.test_client()
    assert c.get("/api/me").get_json() == {"login_enabled": False, "user": None, "live": ""}
    assert c.get("/api/my/watchlist").status_code == 503
    assert c.get("/auth/google").headers["Location"].endswith("login=disabled")


def test_me_and_login_redirect(cl):
    assert cl.get("/api/me").get_json()["user"] is None
    # 12/26：要先在未登入頁勾選同意（連結帶目前的條款版本）才會前往 Google；沒帶、帶舊版本都送回未登入頁
    for bad in ("/auth/google", "/auth/google?consent=1", "/auth/google?consent=2026-12-03"):
        r = cl.get(bad)
        assert r.status_code == 302 and r.headers["Location"].endswith("/?login=consent"), bad
        assert "ts_oauth" not in r.headers.get("Set-Cookie", ""), bad
    assert cl.get("/api/me").get_json()["terms_version"] == members.TERMS_VERSION
    r = cl.get("/auth/google?consent=" + members.TERMS_VERSION)
    loc = r.headers["Location"]
    assert loc.startswith("https://accounts.google.com/") and "client_id=cid" in loc and "state=" in loc
    assert "ts_oauth" in r.headers.get("Set-Cookie", "")
    login(cl)
    assert cl.get("/api/me").get_json()["user"]["name"] == "測試者"


def test_watchlist_requires_login_and_header(cl):
    assert cl.get("/api/my/watchlist").status_code == 401
    login(cl)
    assert cl.post("/api/my/watchlist", json={"code": "2330"}).status_code == 403      # 缺 X-TS
    assert cl.post("/api/my/watchlist", json={"code": "2330"}, headers=H).status_code == 200


def test_watchlist_crud_and_rows(cl):
    login(cl)
    assert cl.post("/api/my/watchlist", json={"code": "2330"}, headers=H).status_code == 200
    assert cl.post("/api/my/watchlist", json={"code": "6488"}, headers=H).status_code == 200
    assert cl.post("/api/my/watchlist", json={"code": "9999"}, headers=H).status_code == 404
    assert cl.post("/api/my/watchlist", json={"code": "ab"}, headers=H).status_code == 400
    d = cl.get("/api/my/watchlist").get_json()
    assert d["grp"] == "自選股" and d["groups"][0]["count"] == 2
    row = {r["code"]: r for r in d["items"]}["2330"]
    assert row["price"] == 1000.0 and row["change"] == 9.9 and row["change_pct"] == 1.0
    assert cl.delete("/api/my/watchlist?code=2330", headers=H).status_code == 200
    assert [r["code"] for r in cl.get("/api/my/watchlist").get_json()["items"]] == ["6488"]


def test_members_are_isolated(cl):
    login(cl, "a-" + __import__("uuid").uuid4().hex[:6])
    cl.post("/api/my/watchlist", json={"code": "2330"}, headers=H)
    cl.delete_cookie(members.COOKIE)
    login(cl, "b-" + __import__("uuid").uuid4().hex[:6])
    assert cl.get("/api/my/watchlist").get_json()["items"] == []


def test_watchlist_views(cl, monkeypatch):
    # 看盤樣式：預設 quote 不抓額外資料；basic 帶本益比/殖利率；chips 帶今日法人（張）
    login(cl)
    cl.post("/api/my/watchlist", json={"code": "2330"}, headers=H)
    import fundamentals as fd
    import data_fetcher as df
    val_calls = {"n": 0}
    def fake_val():
        val_calls["n"] += 1
        return {"2330": {"pe": 20.1, "yield_pct": 1.8, "pb": 5.2}}
    monkeypatch.setattr(fd, "fetch_valuation_map", fake_val)
    monkeypatch.setattr(df, "fetch_institutional_flow", lambda date_str=None: {"2330": {"foreign_net": 1234, "trust_net": -56, "total_net": 1100}})
    monkeypatch.setattr(df, "_inst_cache_pair", lambda key: None)       # 前面的測試可能留下還新鮮的法人快取，會蓋過上面的替身
    # 預設 quote：不含 pe，且沒呼叫估值表
    q = cl.get("/api/my/watchlist").get_json()
    assert q["view"] == "quote" and "pe" not in q["items"][0] and val_calls["n"] == 0
    # basic：帶 pe / 殖利率 / 淨值比
    b = cl.get("/api/my/watchlist?view=basic").get_json()
    row = b["items"][0]
    assert b["view"] == "basic" and row["pe"] == 20.1 and row["yield_pct"] == 1.8 and row["pb"] == 5.2
    # chips：帶今日三大法人（張）
    c = cl.get("/api/my/watchlist?view=chips").get_json()
    row = c["items"][0]
    assert c["view"] == "chips" and row["inst_foreign"] == 1234 and row["inst_total"] == 1100
    # 不合法的 view 退回 quote
    assert cl.get("/api/my/watchlist?view=xxx").get_json()["view"] == "quote"


def test_groups(cl):
    login(cl)
    assert cl.post("/api/my/groups", json={"name": "短線"}, headers=H).status_code == 200
    assert cl.post("/api/my/groups", json={"name": "短線"}, headers=H).status_code == 400     # 同名
    cl.post("/api/my/watchlist", json={"code": "2330", "grp": "短線"}, headers=H)
    d = cl.get("/api/my/watchlist?grp=短線").get_json()
    assert d["grp"] == "短線" and len(d["items"]) == 1
    assert cl.delete("/api/my/groups?name=短線", headers=H).status_code == 200
    assert cl.delete("/api/my/groups?name=自選股", headers=H).status_code == 400              # 最後一個不能刪
    assert cl.post("/api/my/watchlist", json={"code": "2330", "grp": "不存在"}, headers=H).status_code == 404


def _idt(claims):
    b = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip("=")
    return b({"alg": "RS256"}) + "." + b(claims) + ".sig"


def test_verify_id_token(cl):
    ok = {"iss": "https://accounts.google.com", "aud": "cid.apps.googleusercontent.com", "exp": time.time() + 100,
          "nonce": "n1", "sub": "123", "email_verified": True}
    assert members.verify_id_token(_idt(ok), "n1")["sub"] == "123"
    assert members.verify_id_token(_idt(dict(ok, aud="other")), "n1") is None
    assert members.verify_id_token(_idt(dict(ok, exp=1)), "n1") is None
    assert members.verify_id_token(_idt(dict(ok, iss="evil.com")), "n1") is None
    assert members.verify_id_token(_idt(ok), "wrong") is None
    assert members.verify_id_token(_idt(dict(ok, email_verified=False)), "n1") is None
    no_ev = {k: v for k, v in ok.items() if k != "email_verified"}
    assert members.verify_id_token(_idt(no_ev), "n1") is None            # 2026-12-03：欄位缺少也不放行
    assert members.verify_id_token(_idt(dict(ok, email_verified="true")), "n1")["sub"] == "123"


def test_cookie_tamper_and_callback_state(cl):
    tok = members.sign({"sub": "x", "exp": int(time.time()) + 10})
    assert members.unsign(tok)["sub"] == "x"
    # 竄改簽章最後一碼：原本用固定補 "00"，當真實簽章剛好以 "00" 結尾時（約 1/256）會與原 token
    # 相同而造成偽陽性 CI 失敗。改成翻成「保證不同」的字元，使竄改一定改變簽章。
    tampered = tok[:-1] + ("1" if tok[-1] != "1" else "2")
    assert members.unsign(tampered) is None
    assert members.unsign(members.sign({"sub": "x", "exp": 1})) is None
    r = cl.get("/auth/google/callback?code=abc&state=bad")
    assert r.headers["Location"].endswith("login=failed")


def test_group_name_sanitized(cl):
    login(cl)
    cl.post("/api/my/groups", json={"name": "<b>\"短'線\">"}, headers=H)
    names = [g["name"] for g in cl.get("/api/my/watchlist").get_json()["groups"]]
    assert "b短線" in names and not any(c in n for n in names for c in "<>\"'&")


def test_login_wall(cl, monkeypatch):
    r = cl.get("/api/state")
    assert r.status_code == 401 and r.get_json()["login_required"] is True
    assert cl.get("/api/me").status_code == 200 and cl.get("/healthz").status_code == 200
    login(cl)
    assert cl.get("/api/state").status_code != 401
    monkeypatch.setenv("REQUIRE_LOGIN", "0")
    cl.delete_cookie(members.COOKIE)
    assert cl.get("/api/state").status_code != 401


def test_login_wall_off_when_disabled(monkeypatch):
    monkeypatch.delenv("GOOGLE_CLIENT_ID", raising=False)
    monkeypatch.delenv("GOOGLE_CLIENT_SECRET", raising=False)
    assert app_module.app.test_client().get("/api/state").status_code != 401


def test_high_conf_exception():
    import risk_manager as rm
    win = [{"pnl_pct": 3.0}] * 40
    assert rm.high_conf_record(win)["perfect"] is True
    assert rm.high_conf_record(win[:29])["perfect"] is False            # 樣本不足
    assert rm.high_conf_record(win + [{"pnl_pct": -1.0}])["perfect"] is False   # 有一筆虧損就不成立
    rec = rm.high_conf_record(win)
    assert rm.high_conf_ok({"score": 95, "direction": "buy"}, rec)
    assert not rm.high_conf_ok({"score": 85, "direction": "buy"}, rec)
    assert not rm.high_conf_ok({"score": 99, "direction": "buy"}, rm.high_conf_record([]))


def test_member_roles(cl):
    import uuid
    login(cl)                                         # 一般會員（非站主）
    assert cl.get("/api/me").get_json()["user"]["owner"] is False
    for path in ("/api/scan/force", "/api/test/telegram", "/api/backfill/run", "/api/watchlist"):
        assert cl.post(path, json={}, headers=H).status_code == 403
    assert cl.get("/api/settings").status_code == 403
    assert cl.get("/api/state").status_code != 403
    assert cl.post("/api/my/watchlist", json={"code": "2330"}, headers=H).status_code == 200
    sub = "own-" + uuid.uuid4().hex[:6]               # 站主
    members.upsert_member(sub, "owner-default@example.test", "站主")
    cl.set_cookie(members.COOKIE, members.sign({"sub": sub, "exp": int(time.time()) + 3600}))
    assert cl.get("/api/me").get_json()["user"]["owner"] is True
    assert cl.get("/api/settings").status_code != 403


def test_public_pulse_and_headers(cl):
    r = cl.get("/api/public/pulse")
    assert r.status_code == 200 and "ok" in r.get_json()          # 未登入也能看（只有加權指數）
    assert cl.get("/api/state").status_code == 401                 # 其他仍要登入
    h = cl.get("/api/me").headers
    assert h["Cache-Control"] == "no-store" and "includeSubDomains" in h["Strict-Transport-Security"]
    assert h["Cross-Origin-Opener-Policy"] == "same-origin"
    big = cl.post("/api/my/watchlist", data=b"x" * (300 * 1024), headers=H)
    assert big.status_code in (401, 413)


def _owner_login(c):
    import uuid
    sub = "own-" + uuid.uuid4().hex[:6]
    members.upsert_member(sub, "owner-default@example.test", "站主")
    c.set_cookie(members.COOKIE, members.sign({"sub": sub, "exp": int(time.time()) + 3600}))
    return sub


def test_admin_member_stats_owner_only(cl):
    login(cl)
    assert cl.get("/api/admin/members").status_code == 403           # 一般會員看不到
    _owner_login(cl)
    d = cl.get("/api/admin/members").get_json()
    assert d["total"] >= 2 and len(d["series"]) == 60 and "members" in d and "events" in d
    assert d["active_today"] >= 1 and d["new_today"] >= 1
    # 新增的統計面向都在，且型別正確
    assert len(d["login_hours"]) == 24
    assert "popular_watch" not in d          # 2026-12-03 自選股隱私：不列出各股被多少會員加入（使用者要求）
    assert "watch_users" not in d and "watch_avg" not in d and "groups_total" not in d   # 整體自選股統計也不列（可推回個人）
    assert isinstance(d["devices"], dict) and "mobile" in d["devices"]
    assert all("new" in s for s in d["series"])


def test_disable_member_and_logout_all(cl):
    import uuid
    sub = "u-" + uuid.uuid4().hex[:8]
    login(cl, sub)
    assert cl.get("/api/me").get_json()["user"] is not None
    # 登出所有裝置：舊 cookie 立刻失效
    old = members.sign({"sub": sub, "exp": int(time.time()) + 3600})
    assert cl.post("/auth/logout_all", headers=H).status_code == 200
    cl.set_cookie(members.COOKIE, old)
    assert cl.get("/api/me").get_json()["user"] is None
    # 停權
    cl.set_cookie(members.COOKIE, members.sign({"sub": sub, "exp": int(time.time()) + 3600, "v": 1}))
    assert cl.get("/api/me").get_json()["user"] is not None
    _owner_login(cl)
    assert cl.post("/api/admin/members/status", json={"sub": sub, "disabled": True}, headers=H).status_code == 200
    cl.set_cookie(members.COOKIE, members.sign({"sub": sub, "exp": int(time.time()) + 3600, "v": 1}))
    assert cl.get("/api/me").get_json()["user"] is None
    owner_sub = _owner_login(cl)
    assert cl.post("/api/admin/members/status", json={"sub": owner_sub, "disabled": True}, headers=H).status_code == 400


def test_member_suspend_logout_delete(cl):
    import uuid
    sub = "u-" + uuid.uuid4().hex[:8]
    login(cl, sub)
    assert cl.get("/api/me").get_json()["user"] is not None
    _owner_login(cl)
    # 暫時停權 7 天：期間內無法登入
    assert cl.post("/api/admin/members/suspend", json={"sub": sub, "days": 7}, headers=H).status_code == 200
    assert cl.post("/api/admin/members/suspend", json={"sub": sub, "days": 0}, headers=H).status_code == 400   # 天數需 1~365
    cl.set_cookie(members.COOKIE, members.sign({"sub": sub, "exp": int(time.time()) + 3600, "v": 0}))
    assert cl.get("/api/me").get_json()["user"] is None
    # 到期自動恢復：把 disabled_until 設為過去，應視為未停權
    assert members.effective_disabled({"disabled": 0, "disabled_until": "2000-01-01T00:00:00+00:00"}) is False
    assert members.effective_disabled({"disabled": 0, "disabled_until": "2999-01-01T00:00:00+00:00"}) is True
    # 恢復：清掉暫時停權
    _owner_login(cl)
    assert cl.post("/api/admin/members/status", json={"sub": sub, "disabled": False}, headers=H).status_code == 200
    # 2026-12-06：停權會作廢停權前的登入，解除後舊 cookie（v=0）不會自動恢復，要重新登入
    cl.set_cookie(members.COOKIE, members.sign({"sub": sub, "exp": int(time.time()) + 3600, "v": 0}))
    assert cl.get("/api/me").get_json()["user"] is None
    ver = int(members.status_of(sub).get("sess_ver") or 0)
    assert ver >= 1
    cl.set_cookie(members.COOKIE, members.sign({"sub": sub, "exp": int(time.time()) + 3600, "v": ver}))   # 重新登入
    assert cl.get("/api/me").get_json()["user"] is not None
    # 強制登出（不封鎖）：sess_ver +1 → 舊 cookie 失效、帳號仍在
    _owner_login(cl)
    assert cl.post("/api/admin/members/logout", json={"sub": sub}, headers=H).status_code == 200
    cl.set_cookie(members.COOKIE, members.sign({"sub": sub, "exp": int(time.time()) + 3600, "v": ver}))
    assert cl.get("/api/me").get_json()["user"] is None
    assert members.get_member(sub) is not None
    # 永久刪除：會員與資料消失
    _owner_login(cl)
    cl.post("/api/my/watchlist", json={"code": "2330"}, headers=H)   # 站主自己的，不影響；確保端點可用
    assert cl.post("/api/admin/members/delete", json={"sub": sub}, headers=H).status_code == 200
    assert members.get_member(sub) is None


def test_member_control_owner_only_and_owner_protected(cl):
    login(cl)
    # 一般會員不能用任何管控端點
    for p in ("suspend", "logout", "delete"):
        assert cl.post("/api/admin/members/" + p, json={"sub": "x"}, headers=H).status_code == 403
    owner_sub = _owner_login(cl)
    # 站主帳號不可暫停或刪除
    assert cl.post("/api/admin/members/suspend", json={"sub": owner_sub, "days": 3}, headers=H).status_code == 400
    assert cl.post("/api/admin/members/delete", json={"sub": owner_sub}, headers=H).status_code == 400


def test_cross_origin_post_blocked(cl):
    login(cl)
    r = cl.post("/api/my/watchlist", json={"code": "2330"}, headers=dict(H, Origin="https://evil.example"))
    assert r.status_code == 403
    r = cl.post("/api/my/watchlist", json={"code": "2330"}, headers=dict(H, Origin="http://localhost"))
    assert r.status_code == 200


def test_auth_rate_limit(cl):
    members._AUTH_RATE.clear()
    codes = [cl.get("/auth/google").status_code for _ in range(32)]
    assert codes[0] == 302 and "login=busy" in cl.get("/auth/google").headers["Location"]
    members._AUTH_RATE.clear()


def test_premarket_mode_flag(monkeypatch):
    from scanner import scanner
    seen = {}
    monkeypatch.setattr(scanner, "_run_daily_scan_impl", lambda: seen.setdefault("m", scanner._mode))
    scanner.run_daily_scan(mode="premarket")
    assert seen["m"] == "premarket" and scanner._mode == "close"
    scanner.run_daily_scan(mode="weird")
    assert scanner._mode == "close"


# ───────── protect.py：湧入防護 ─────────
def test_protect_param_checks_and_cache(cl, monkeypatch):
    import protect
    login(cl)
    protect._rate.clear(); protect._heavy_rate.clear(); protect.clear_cache()
    assert cl.get("/api/instruments/..%2Fetc").status_code in (400, 404)
    assert cl.get("/api/instruments/AB%20CD").status_code == 400
    # 2026-12-06 隱私方案 B：今日訊號只給站主，一般會員 403；參數格式錯誤在前一層先擋成 400，兩者都拿不到內容
    assert cl.get("/api/signals?limit=5").status_code == 403
    assert cl.get("/api/signals?limit=abc").status_code in (400, 403)
    monkeypatch.setenv("OWNER_EMAILS", "boss@example.com")
    members.upsert_member("boss", "boss@example.com", "站主")
    cl.set_cookie(members.COOKIE, members.sign({"sub": "boss", "exp": int(time.time()) + 3600}))
    assert cl.get("/api/signals?limit=abc").status_code == 400
    assert cl.get("/api/signals?limit=99999").status_code == 400
    r1 = cl.get("/api/signals?limit=5")
    r2 = cl.get("/api/signals?limit=5")
    assert r1.status_code == 200 and r2.headers.get("X-Cache") == "HIT" and r1.get_data() == r2.get_data()
    # 個人資料絕不快取
    cl.get("/api/my/watchlist"); assert cl.get("/api/my/watchlist").headers.get("X-Cache") is None


def test_protect_rate_limit_before_login():
    import protect
    from app import app
    c = app.test_client()
    protect._rate.clear()
    codes = [c.get("/api/signals").status_code for _ in range(protect.RATE_LIMIT + 5)]
    assert codes[-1] == 429                           # 未登入、登入牆有沒有開，都會被限流
    protect._rate.clear()


def test_protect_5xx_sanitized():
    from app import app
    from flask import jsonify
    import protect
    with app.test_request_context("/api/whatever"):
        r = jsonify({"error": "secret db password xyz"})
        r.status_code = 500
        out = protect.after(r)
        assert out.status_code == 500 and "secret" not in out.get_data(as_text=True)


def test_dashboard_style_tags_balanced():
    import os
    s = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "templates", "dashboard.html"), encoding="utf-8").read()
    assert s.count("<style") == s.count("</style>")
    assert 'id="tabbar"' in s and 'id="acct-menu"' in s


def test_member_cannot_see_capital_fields_but_owner_can(cl, monkeypatch):
    import protect
    from state_store import store
    rows = [{"id": 1, "ticker": "2330.TW", "code": "2330", "name": "台積電", "direction": "buy", "result": "pending",
             "status": "active", "entry_price": 100, "stop_loss": 95, "suggested_lots": 7, "risk_twd": 35000,
             "risk_pct": 1.0, "pnl_twd": 1234, "generated_at": "2026-10-08T08:30:00"}]
    monkeypatch.setattr(store, "get_recent_signals", lambda limit=60, days_back=30, strict=False: rows)
    monkeypatch.setattr(store, "get_open_signals", lambda limit=200, strict=False: rows)   # 2026-12-03：未平倉改用不設日期窗的查詢
    monkeypatch.setattr(app_module, "_bars_since", lambda t, g: ({}, []))
    login(cl)
    # 2026-12-06 隱私方案 B：持倉只給站主，一般會員 403，回應裡不得有任何持倉內容
    r = cl.get("/api/positions")
    s = r.get_data(as_text=True)
    assert r.status_code == 403 and "2330" not in s and "35000" not in s and "risk_pct" not in s
    # 站主（同一路徑剛被會員請求過）仍拿到完整欄位
    monkeypatch.setenv("OWNER_EMAILS", "boss@example.com")
    members.upsert_member("boss", "boss@example.com", "站主")
    cl.set_cookie(members.COOKIE, members.sign({"sub": "boss", "exp": int(time.time()) + 3600}))
    p2 = cl.get("/api/positions").get_json()["open"][0]
    assert p2["risk_twd"] == 35000 and p2["shares"] == 7 and p2["lots"] == 0.007
    protect.clear_cache()


def test_probing_ip_gets_temporarily_banned(cl, monkeypatch):
    import protect
    monkeypatch.setattr(protect, "BAN_DENIES", 5)
    h = {"CF-Connecting-IP": "203.0.113.9"}
    for _ in range(10):
        assert cl.get("/api/me", headers=h).status_code == 200      # 正常請求不計
    for _ in range(6):
        cl.get("/api/instruments/<script>", headers=h)               # 代號格式錯誤 → 400
    assert cl.get("/api/me", headers=h).status_code == 429           # 已封鎖
    assert cl.get("/api/me", headers={"CF-Connecting-IP": "198.51.100.1"}).status_code == 200   # 其他人不受影響
    for _ in range(20):
        cl.get("/api/state", headers={"CF-Connecting-IP": "198.51.100.2"})                       # 未登入 401 不會被封
    assert cl.get("/api/me", headers={"CF-Connecting-IP": "198.51.100.2"}).status_code == 200
