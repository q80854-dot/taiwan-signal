"""2026-12-24 資安 PR-B：既有網站的剩餘缺口。只用合成身分與假金鑰，不讀出任何真實資料。
- 會改資料的端點補自訂標頭檢查（站主自選股寫入、後台心跳、後台登出）
- 會員單次登出：伺服器端作廢這張 cookie（複製走的副本也失效）
- Telegram /fill：只收站主本人的私訊（群組裡別人下的不算）
- 網站錯誤告警：送 Telegram 前遮蔽金鑰
- 後台密碼輸錯、交易解鎖成功：通知站主
"""
import time
import uuid

import pytest

import app as A
import members
import protect

H = {"X-TS": "1", "Origin": "http://localhost"}


@pytest.fixture()
def cl(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "cid.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "secret-for-test")
    monkeypatch.setenv("OWNER_EMAILS", "boss@example.com")
    monkeypatch.setenv("REQUIRE_LOGIN", "1")
    monkeypatch.setitem(members._ready, "ok", False)
    monkeypatch.setitem(A.app.config, "TESTING", True)
    monkeypatch.setattr(protect, "RATE_LIMIT", 10 ** 6)
    monkeypatch.setattr(protect, "HEAVY_LIMIT", 10 ** 6)
    monkeypatch.setattr(protect, "BAN_DENIES", 10 ** 6)
    protect.clear_cache()
    yield A.app.test_client()
    protect.clear_cache()


def _as(c, sub, email):
    members.upsert_member(sub, email, "測試者")
    tok = members.sign({"sub": sub, "exp": int(time.time()) + 3600, "j": uuid.uuid4().hex[:16]})
    c.set_cookie(members.COOKIE, tok)
    return tok


# ═══════════════ 自訂標頭 ═══════════════
def test_owner_watchlist_write_requires_custom_header(cl):
    _as(cl, "boss-b1224", "boss@example.com")
    body = {"ticker": "2330.TW", "code": "2330", "name": "台積電"}
    assert cl.post("/api/watchlist", json=body, headers={"Origin": "http://localhost"}).status_code == 403
    assert cl.delete("/api/watchlist?ticker=2330.TW").status_code == 403
    assert cl.post("/api/watchlist", json=body, headers=H).status_code == 200
    assert cl.get("/api/watchlist").status_code == 200                       # 讀取不受影響


def test_admin_ping_and_logout_require_custom_header(monkeypatch):
    import admin_auth as AA
    monkeypatch.setattr(AA, "REQUIRED", True)
    monkeypatch.setenv("ADMIN_PASSWORD", "b1224-strong-password")
    AA._fails.clear(); AA._gfails.clear()
    c = A.app.test_client()
    assert c.post("/api/admin/login", json={"password": "b1224-strong-password"}).status_code == 200
    tok = c.get_cookie(AA.COOKIE).value
    assert c.post("/api/admin/ping").status_code == 403
    assert c.post("/api/admin/logout").status_code == 403
    assert AA.valid(tok), "沒帶標頭的跨站請求不可把站主登出"
    assert c.post("/api/admin/ping", headers={"X-TS": "1"}).status_code == 200
    assert c.post("/api/admin/logout", headers={"X-TS": "1"}).status_code == 200
    assert not AA.valid(tok)


def test_frontend_sends_custom_header_on_these_calls():
    from tests._appsrc import dashboard_part
    js = dashboard_part("36-market-overview.js") + dashboard_part("38-misc-fundamentals.js")
    for frag in ("fetch('/api/watchlist',{method:'POST',headers:{'Content-Type':'application/json','X-TS':'1'}",
                 "{method:'DELETE',headers:{'X-TS':'1'}}",
                 "fetch('/api/admin/ping',{method:'POST',cache:'no-store',headers:{'X-TS':'1'}})",
                 "keepalive:!!keep,cache:'no-store',headers:{'X-TS':'1'}"):
        assert frag in js, frag
    assert "sendBeacon('/api/admin/logout')" not in js          # sendBeacon 帶不了自訂標頭


# ═══════════════ 會員單次登出 ═══════════════
def test_login_cookie_is_unique_per_login():
    src = open(members.__file__, encoding="utf-8").read()
    assert '"j": secrets.token_hex(8)' in src


def test_member_single_logout_revokes_copied_cookie(cl):
    tok = _as(cl, "m-b1224-a", "a-b1224@example.com")
    assert cl.get("/api/me").get_json().get("user")
    assert cl.post("/auth/logout", headers=H).status_code == 200
    thief = A.app.test_client()
    thief.set_cookie(members.COOKIE, tok)
    me = thief.get("/api/me").get_json()
    assert not me.get("user"), "登出後，被複製走的舊 cookie 必須失效"
    # 作廢名單寫進資料庫：重新部署（記憶體清空）後一樣有效
    members._REVOKED.update(loaded=False, h={}, **{"try": 0.0})
    assert not thief.get("/api/me").get_json().get("user")
    # 同一個帳號重新登入拿到的新 cookie 照常可用
    _as(cl, "m-b1224-a", "a-b1224@example.com")
    time.sleep(0)
    assert cl.get("/api/me").get_json().get("user")


def test_revoked_list_load_failure_is_unavailable_not_pass(cl, monkeypatch):
    """12/27 改規則：作廢名單讀不到＝無法確認身分 → 503（可重試），不再先放行（原本資料庫不通時，已登出的 cookie 又能用）。
    資料庫恢復後下一個請求就正常，不必等 30 秒。"""
    _as(cl, "m-b1224-b", "b-b1224@example.com")
    members._REVOKED.update(loaded=False, h={}, **{"try": 0.0})
    real = members._store

    class Boom:
        def _conn(self):
            raise RuntimeError("db down")
    monkeypatch.setattr(members, "_store", lambda: Boom())
    with pytest.raises(members.AuthUnavailable):
        members._is_revoked("whatever")
    r = cl.get("/api/me")
    assert r.status_code == 503 and r.get_json()["code"] == "auth_unavailable" and r.headers["Retry-After"]
    assert cl.get("/api/my/watchlist").status_code == 503
    monkeypatch.setattr(members, "_store", real)
    assert members._is_revoked("whatever") is False and members._REVOKED["loaded"] is True
    assert cl.get("/api/me").get_json()["user"]


# ═══════════════ Telegram /fill ═══════════════
def _fill_env(monkeypatch):
    import telegram_bot as tb
    import state_store
    monkeypatch.setattr(tb, "_load_subscribers", lambda: {"admin": ["111"], "free": [], "paid": []})
    wrote = []
    monkeypatch.setattr(state_store.store, "record_actual_fill", lambda i, p: wrote.append((i, p)) or True)
    monkeypatch.setattr(state_store.store, "get_pending_signals",
                        lambda: [{"id": 7, "code": "2330", "ticker": "2330.TW", "entry_price": 50, "direction": "buy"}])
    return tb, wrote


def test_fill_only_from_owner_private_chat(monkeypatch):
    tb, wrote = _fill_env(monkeypatch)
    # 站主若把 Bot 加進群組，群組的 chat.id 不會是站主；但要防的是 chat.id 剛好等於站主、發訊人卻是別人
    for msg in ({"chat": {"id": 111, "type": "group"}, "from": {"id": 111}},
                {"chat": {"id": 111, "type": "private"}, "from": {"id": 222}},
                {"chat": {"id": 111, "type": "private"}},
                {"chat": {"id": 111}, "from": {"id": 111}}):
        out = tb.handle_update({"message": dict(msg, text="/fill 2330 51")})
        assert "只開放站主" in out
    assert wrote == []
    out = tb.handle_update({"message": {"chat": {"id": 111, "type": "private"}, "from": {"id": 111},
                                        "text": "/fill 2330 51"}})
    assert "已記錄" in out and wrote == [(7, 51.0)]


# ═══════════════ 錯誤告警遮蔽金鑰 ═══════════════
def test_redact_hides_secrets_in_error_text(monkeypatch):
    monkeypatch.setenv("FAKE_API_KEY", "sk-test-0123456789abcdef")
    s = A._redact("boom sk-test-0123456789abcdef postgres://user:pa55w0rd@db.example:5432/x "
                  "url?token=abc123&x=1 bot 123456789:AAbbCCddEEffGGhhIIjjKKllMMnnOOppQQr")
    assert "sk-test-0123456789abcdef" not in s and "pa55w0rd" not in s and "abc123" not in s
    assert "AAbbCCddEEffGGhhIIjjKKllMMnnOOppQQr" not in s
    assert "boom" in s and "db.example" in s                       # 其餘診斷資訊保留


def test_unhandled_error_alert_is_redacted(monkeypatch):
    monkeypatch.setenv("FAKE_DB_PASSWORD", "hunter2-very-secret")
    sent = []
    import telegram_bot
    monkeypatch.setattr(telegram_bot, "send_alert", lambda m, lvl="info", **k: sent.append(m) or True)

    class T:
        def __init__(self, target=None, **k):
            self.t = target

        def start(self):
            self.t()
    monkeypatch.setattr(A.threading, "Thread", T)
    A._ERR_ALERT.clear()
    with A.app.test_request_context("/api/x", method="GET"):
        A._unhandled(RuntimeError("connect failed password=hunter2-very-secret"))
    assert sent and "hunter2-very-secret" not in sent[0]


# ═══════════════ 通知站主 ═══════════════
def test_admin_wrong_password_notifies_owner(monkeypatch):
    import admin_auth as AA
    import scheduled_jobs
    monkeypatch.setattr(AA, "REQUIRED", True)
    monkeypatch.setenv("ADMIN_PASSWORD", "b1224-strong-password")
    monkeypatch.setattr(AA.time, "sleep", lambda s: None)
    AA._fails.clear(); AA._gfails.clear()
    got = []
    monkeypatch.setattr(scheduled_jobs, "_alert_once", lambda key, msg, *a, **k: got.append((key, msg, k)) or True)
    monkeypatch.setattr(AA, "_bg", lambda fn: fn())
    c = A.app.test_client()
    assert c.post("/api/admin/login", json={"password": "wrong-password-x"}).status_code == 401
    assert got and got[0][0] == "admin_login_fail" and got[0][2].get("private") is True
    assert "wrong-password-x" not in got[0][1]                       # 不送出輸入內容
    got.clear()
    assert c.post("/api/admin/login", json={"password": "b1224-strong-password"}).status_code == 200
    assert got == []


def test_trading_unlock_notifies_owner():
    import inspect
    from routes import trading as RT
    src = inspect.getsource(RT)
    i = src.index("ta.open_session(sub, mtok, asid)")
    assert "ta._notify(" in src[i:i + 400]
