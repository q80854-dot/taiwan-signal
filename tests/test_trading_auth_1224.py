"""交易安全中心 S 階段（2026-12-24）：每一條測試對應一個攻擊情境（白帽角度）。

不下單、不連券商；驗證「交易身分」這道關卡：Google sub＋站主 email＋後台密碼登入＋6 位數滾動碼。
"""
import threading
import time
import uuid

import pytest

import admin_auth
import members
import trading_auth as ta
import app as app_module

OWNER_SUB = "109876543210987654321"
H = {"X-TS": "1", "Origin": "https://localhost"}


@pytest.fixture()
def env(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "cid.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "secret-for-test")
    monkeypatch.setenv("OWNER_EMAILS", "owner@example.com")
    monkeypatch.setenv("ADMIN_PASSWORD", "admin-password-for-test")
    monkeypatch.setattr(admin_auth, "REQUIRED", True)
    monkeypatch.setenv("TRADING_ENABLED", "1")
    monkeypatch.setenv("TRADING_OWNER_SUB", OWNER_SUB)
    monkeypatch.setenv("TRADING_SECRET_KEY", "k" * 20 + uuid.uuid4().hex)
    monkeypatch.setenv("TRADING_ENROLL", "1")
    sent = []
    monkeypatch.setattr(ta, "_notify", lambda msg: sent.append(msg))
    members._ready["ok"] = False
    app_module.app.config["TESTING"] = True
    app_module._RATE.clear()
    assert ta.ensure_tables()
    with ta._store()._conn() as conn:
        for t in ("trading_mfa", "trading_recovery", "trading_sessions", "trading_audit"):
            conn.execute(f"DELETE FROM {t}")
    return sent


def _client(sub=OWNER_SUB, email="owner@example.com", admin=True):
    c = app_module.app.test_client()
    members.upsert_member(sub, email, "站主")
    c.set_cookie(members.COOKIE, members.sign({"sub": sub, "exp": int(time.time()) + 3600}), domain="localhost")
    if admin:
        c.set_cookie(admin_auth.COOKIE, admin_auth.issue(), domain="localhost")
    return c


def _get(c, path):
    return c.get(path, base_url="https://localhost")


def _post(c, path, body=None, headers=None):
    return c.post(path, json=body or {}, headers=H if headers is None else headers, base_url="https://localhost")


def _enroll(c):
    r = _post(c, "/api/trading/enroll/start")
    assert r.status_code == 200, r.get_json()
    seed = r.get_json()["secret"].replace(" ", "")
    r = _post(c, "/api/trading/enroll/confirm", {"code": ta.totp_now(seed)})
    assert r.status_code == 200, r.get_json()
    return seed, r.get_json()["recovery_codes"]


def _next_code(seed):
    """拿到「下一個時間步」的碼（模擬手機上換新的一組）。"""
    return ta.hotp(ta._seed_bytes(seed), int(time.time() // ta.STEP) + 1)


# ── TOTP 本身 ──

def test_totp_matches_rfc6238_vectors():
    key = b"12345678901234567890"
    for t, want in ((59, "94287082"), (1111111109, "07081804"), (1111111111, "14050471"), (1234567890, "89005924"),
                    (2000000000, "69279037")):
        assert ta.hotp(key, t // 30, 8) == want
        assert ta.hotp(key, t // 30) == want[-6:]


def test_only_adjacent_steps_accepted():
    seed = ta.new_seed()
    now = 1_800_000_000
    k = ta._seed_bytes(seed)
    for d, ok in ((-2, False), (-1, True), (0, True), (1, True), (2, False)):
        code = ta.hotp(k, now // 30 + d)
        assert (ta.match_step(seed, code, now) is not None) is ok
    assert ta.match_step(seed, "12345", now) is None and ta.match_step(seed, "abcdef", now) is None


# ── 身分：不符一律 404 ──

def test_everything_404_when_not_configured(env, monkeypatch):
    c = _client()
    for k in ("TRADING_ENABLED", "TRADING_OWNER_SUB", "TRADING_SECRET_KEY"):
        monkeypatch.delenv(k)
        assert _get(c, "/trading").status_code == 404
        assert _get(c, "/api/trading/status").status_code == 404
        monkeypatch.setenv(k, {"TRADING_ENABLED": "1", "TRADING_OWNER_SUB": OWNER_SUB,
                               "TRADING_SECRET_KEY": "s" * 40}[k])
    monkeypatch.setattr(admin_auth, "REQUIRED", False)          # 後台密碼沒開 → 交易關閉
    assert _get(c, "/trading").status_code == 404


def test_same_email_other_google_account_is_not_owner(env):
    """攻擊：用和站主 email 相同的另一個 Google 帳號（sub 不同）。"""
    c = _client(sub="111111111111111111111")
    assert _get(c, "/trading").status_code == 404
    assert _post(c, "/api/trading/enroll/start").status_code in (403, 404)


def test_member_and_anonymous_get_nothing(env):
    m = _client(sub="222222222222222222222", email="member@example.com", admin=False)
    anon = app_module.app.test_client()
    for c in (m, anon):
        r = _get(c, "/trading")
        assert r.status_code == 404 and "交易" not in r.get_data(as_text=True)
        assert _get(c, "/api/trading/status").status_code in (401, 403, 404)
        assert _post(c, "/api/trading/unlock", {"code": "123456"}).status_code in (401, 403, 404)


def test_owner_without_admin_login_is_404(env):
    """攻擊：偷到站主的 Google 登入 cookie，但沒有後台密碼。"""
    c = _client(admin=False)
    assert _get(c, "/trading").status_code == 404
    assert _get(c, "/api/trading/status").status_code == 404


def test_trading_page_headers(env):
    c = _client()
    r = _get(c, "/trading")
    assert r.status_code == 200
    csp = r.headers["Content-Security-Policy"]
    assert "unsafe-inline" not in csp and "unsafe-eval" not in csp
    assert "frame-ancestors 'none'" in csp and "script-src 'nonce-" in csp
    assert r.headers["X-Frame-Options"] == "DENY"
    assert "no-store" in r.headers["Cache-Control"]
    html = r.get_data(as_text=True)
    nonce = csp.split("'nonce-")[1].split("'")[0]
    assert html.count(f'nonce="{nonce}"') == 2
    assert "innerHTML" not in html and "eval(" not in html
    assert _get(c, "/trading").headers["Content-Security-Policy"] != csp      # 每次都換 nonce


# ── 跨站請求 ──

def test_writes_need_xts_and_same_origin(env):
    c = _client()
    assert _post(c, "/api/trading/enroll/start", headers={"Origin": "https://localhost"}).status_code == 403
    assert _post(c, "/api/trading/enroll/start", headers={"X-TS": "1"}).status_code == 403          # 沒有 Origin
    assert _post(c, "/api/trading/enroll/start", headers={"X-TS": "1", "Origin": "https://evil.example"}).status_code == 403
    assert _post(c, "/api/trading/enroll/start", headers=dict(H, **{"Sec-Fetch-Site": "same-site"})).status_code == 403
    r = c.post("/api/trading/enroll/start", data="x", headers=H, base_url="https://localhost")      # 不是 JSON
    assert r.status_code == 403
    assert ta.mfa_row(OWNER_SUB) is None


# ── 綁定 ──

def test_enroll_flow_and_seed_never_stored_or_returned_again(env):
    c = _client()
    _post(c, "/api/trading/enroll/start")
    seed, codes = _enroll(c)
    assert len(codes) == 10 and len(set(codes)) == 10
    row = ta.mfa_row(OWNER_SUB)
    assert row["state"] == "active" and seed not in str(row) and seed.lower() not in str(row).lower()
    with ta._store()._conn() as conn:
        rec = [dict(r) for r in conn.execute("SELECT * FROM trading_recovery").fetchall()]
    assert len(rec) == 10 and not any(code.replace("-", "") in str(rec) for code in codes)
    s = _get(c, "/api/trading/status").get_json()
    assert s["enrolled"] and not s["unlocked"] and s["recovery_left"] == 10 and "secret" not in s
    r = _post(c, "/api/trading/enroll/start")
    assert r.status_code == 409 and "secret" not in r.get_json()
    assert any("綁定" in m for m in env)


def test_enroll_closed_without_render_switch(env, monkeypatch):
    monkeypatch.delenv("TRADING_ENROLL")
    c = _client()
    r = _post(c, "/api/trading/enroll/start")
    assert r.status_code == 403 and r.get_json()["code"] == "enroll_closed"


def test_seed_ciphertext_bound_to_account(env):
    """攻擊：把自己帳號的加密種子複製到別的帳號列（密文互換）→ 解不開。"""
    blob = ta._enc("JBSWY3DPEHPK3PXP", OWNER_SUB)
    assert ta._dec(blob, OWNER_SUB) == "JBSWY3DPEHPK3PXP"
    with pytest.raises(Exception):
        ta._dec(blob, "123456789012")


# ── 解鎖、重放 ──

def test_unlock_and_replay_rejected(env):
    c = _client()
    seed, _ = _enroll(c)
    code = _next_code(seed)
    r = _post(c, "/api/trading/unlock", {"code": code})
    assert r.status_code == 200
    assert ta.COOKIE in r.headers.get("Set-Cookie", "") and "HttpOnly" in r.headers["Set-Cookie"]
    assert "SameSite=Strict" in r.headers["Set-Cookie"] and "Secure" in r.headers["Set-Cookie"]
    assert _get(c, "/api/trading/status").get_json()["unlocked"]
    r = _post(c, "/api/trading/unlock", {"code": code})          # 攻擊：偷看到同一組碼再用一次
    assert r.status_code == 401 and r.get_json()["code"] == "replay"


def test_concurrent_same_code_only_one_wins(env):
    c = _client()
    seed, _ = _enroll(c)
    code = _next_code(seed)
    out = []

    def go():
        try:
            ta.verify_code(OWNER_SUB, code)
            out.append("ok")
        except ta.Denied as e:
            out.append(e.code)
    ts = [threading.Thread(target=go) for _ in range(6)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert out.count("ok") == 1


# ── 暴力破解 ──

def test_lockout_after_five_and_escalates(env):
    c = _client()
    seed, _ = _enroll(c)
    for i in range(5):
        r = _post(c, "/api/trading/unlock", {"code": "000000" if ta.totp_now(seed) != "000000" else "111111"})
        assert r.status_code == 401
    r = _post(c, "/api/trading/unlock", {"code": _next_code(seed)})      # 鎖定期間連正確碼也不收
    assert r.status_code == 429 and r.get_json()["code"] == "locked"
    assert any("鎖定 15 分鐘" in m for m in env)
    row = ta.mfa_row(OWNER_SUB)
    now = int(row["locked_until"]) + 1
    for _ in range(5):
        with pytest.raises(ta.Denied):
            ta.verify_code(OWNER_SUB, "999999", now=now)
    row = ta.mfa_row(OWNER_SUB)
    assert int(row["locked_until"]) - now == 30 * 60                     # 第二次鎖 30 分鐘


def test_hard_lock_after_twenty_in_a_day(env):
    c = _client()
    seed, _ = _enroll(c)
    now = int(time.time())
    for i in range(ta.HARD_LOCK_AFTER):
        row = ta.mfa_row(OWNER_SUB)
        now = max(now, int(row["locked_until"]) + 1)
        with pytest.raises(ta.Denied):
            ta.verify_code(OWNER_SUB, "999999" if ta.totp_now(seed, now) != "999999" else "888888", now=now)
    row = ta.mfa_row(OWNER_SUB)
    assert int(row["hard_locked"]) == 1
    with pytest.raises(ta.Denied) as e:
        ta.verify_code(OWNER_SUB, ta.totp_now(seed, now + 10_000), now=now + 10_000)
    assert e.value.code == "hard_locked"
    assert any("硬鎖" in m for m in env)


def test_restarting_enrollment_does_not_reset_fail_counter(env):
    """攻擊：綁定中一直重新開始，想把錯誤次數歸零。"""
    c = _client()
    _post(c, "/api/trading/enroll/start")
    for _ in range(3):
        _post(c, "/api/trading/enroll/confirm", {"code": "000001"})
    _post(c, "/api/trading/enroll/start")
    for _ in range(2):
        _post(c, "/api/trading/enroll/confirm", {"code": "000001"})
    assert ta.lock_state(ta.mfa_row(OWNER_SUB))["locked"]


# ── 交易登入的綁定與失效 ──

def test_stolen_trading_cookie_useless_elsewhere(env):
    """攻擊：把交易 cookie 複製到另一個瀏覽器（自己的會員登入、自己的後台登入）。"""
    c = _client()
    seed, _ = _enroll(c)
    _post(c, "/api/trading/unlock", {"code": _next_code(seed)})
    tok = c.get_cookie(ta.COOKIE, domain="localhost").value
    other = _client()                                   # 同一個站主帳號，但另一次登入
    other.set_cookie(ta.COOKIE, tok, domain="localhost")
    assert not _get(other, "/api/trading/status").get_json()["unlocked"]


def test_admin_logout_and_member_logout_kill_trading(env):
    c = _client()
    seed, _ = _enroll(c)
    _post(c, "/api/trading/unlock", {"code": _next_code(seed)})
    mtok = c.get_cookie(members.COOKIE, domain="localhost").value
    c.post("/auth/logout", headers={"X-TS": "1"}, base_url="https://localhost")
    with ta._store()._conn() as conn:
        assert conn.execute("SELECT COUNT(*) AS n FROM trading_sessions").fetchone()["n"] == 0
    c.set_cookie(members.COOKIE, mtok, domain="localhost")       # 攻擊者留了一份舊會員 cookie
    assert not _get(c, "/api/trading/status").get_json()["unlocked"]
    admin_auth.revoke(c.get_cookie(admin_auth.COOKIE, domain="localhost").value)
    assert _get(c, "/api/trading/status").status_code == 404


def test_idle_and_absolute_expiry(env):
    sid = ta.open_session(OWNER_SUB, "m", "a", now=1000)
    assert ta.check_session(sid, OWNER_SUB, "m", "a", now=1000 + ta.IDLE_TTL - 1)
    assert ta.check_session(sid, OWNER_SUB, "m", "a", now=1000 + 2 * ta.IDLE_TTL - 2)
    assert not ta.check_session(sid, OWNER_SUB, "m", "a", now=1000 + 3 * ta.IDLE_TTL)      # 閒置過久
    sid = ta.open_session(OWNER_SUB, "m", "a", now=5000)
    for t in range(5000, 5000 + ta.ABS_TTL, 200):
        ta.check_session(sid, OWNER_SUB, "m", "a", now=t)
    assert not ta.check_session(sid, OWNER_SUB, "m", "a", now=5000 + ta.ABS_TTL)         # 一直有動作也有上限
    assert not ta.check_session(sid, OWNER_SUB, "m2", "a", now=5001)
    assert not ta.check_session(sid, OWNER_SUB, "m", "a2", now=5001)


def test_lock_button_revokes_server_side(env):
    c = _client()
    seed, _ = _enroll(c)
    _post(c, "/api/trading/unlock", {"code": _next_code(seed)})
    tok = c.get_cookie(ta.COOKIE, domain="localhost").value
    assert _post(c, "/api/trading/lock").status_code == 200
    c.set_cookie(ta.COOKIE, tok, domain="localhost")                 # 留一份舊 cookie 也沒用
    assert not _get(c, "/api/trading/status").get_json()["unlocked"]


# ── 備援碼 ──

def test_recovery_code_single_use_and_resets(env, monkeypatch):
    c = _client()
    seed, codes = _enroll(c)
    _post(c, "/api/trading/unlock", {"code": _next_code(seed)})
    assert _post(c, "/api/trading/recover", {"code": "AAAAA-BBBBB"}).status_code == 401
    assert _post(c, "/api/trading/recover", {"code": codes[0].lower()}).status_code == 200
    s = _get(c, "/api/trading/status").get_json()
    assert not s["enrolled"] and not s["unlocked"]
    assert ta.mfa_row(OWNER_SUB) is None
    monkeypatch.delenv("TRADING_ENROLL")                # 攻擊者拿到備援碼也無法自己重新綁定
    assert _post(c, "/api/trading/enroll/start").status_code == 403
    monkeypatch.setenv("TRADING_ENROLL", "1")
    _post(c, "/api/trading/enroll/start")
    seed2, _ = _enroll(c)
    assert _post(c, "/api/trading/recover", {"code": codes[1]}).status_code == 401     # 舊備援碼全部作廢
    assert any("備援碼" in m for m in env)


# ── 稽核 ──

def test_audit_chain_detects_tampering_and_holds_no_secrets(env):
    c = _client()
    seed, codes = _enroll(c)
    code = _next_code(seed)
    _post(c, "/api/trading/unlock", {"code": code})
    _post(c, "/api/trading/unlock", {"code": "000000"})
    v = ta.audit_verify()
    assert v["ok"] and v["rows"] >= 4
    with ta._store()._conn() as conn:
        rows = [dict(r) for r in conn.execute("SELECT * FROM trading_audit").fetchall()]
    blob = str(rows)
    assert code not in blob and seed not in blob and codes[0] not in blob and OWNER_SUB not in blob
    with ta._store()._conn() as conn:
        conn.execute("UPDATE trading_audit SET detail=? WHERE n=2", ('{"result":"tampered"}',))
    assert ta.audit_verify() == {"ok": False, "rows": len(rows), "broken_at": 2}


def test_audit_failure_blocks_unlock(env, monkeypatch):
    c = _client()
    seed, _ = _enroll(c)
    monkeypatch.setattr(ta, "audit", lambda *a, **k: False)
    r = _post(c, "/api/trading/unlock", {"code": _next_code(seed)})
    assert r.status_code == 503 and ta.COOKIE not in r.headers.get("Set-Cookie", "")
