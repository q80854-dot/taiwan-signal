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
    _wipe()
    return sent


def _unlock(conn, if_exists=""):
    """拆掉稽核表的「只能新增」觸發器（測試清資料、模擬攻擊者用）；兩種資料庫都能跑。"""
    from state_store import USE_PG
    names = ("trading_audit_no_change", "trading_audit_no_truncate") if USE_PG else ("trading_audit_no_update", "trading_audit_no_delete")
    for n in names:
        conn.execute(f"DROP TRIGGER {if_exists} {n}" + (" ON trading_audit" if USE_PG else ""))


def _wipe():
    ta._ready.update(ok=False, ro=False, ro_try=0.0)
    ta._VERIFY_CACHE.clear()
    assert ta.ensure_tables()
    with ta._store()._conn() as conn:
        _unlock(conn, "IF EXISTS")
        for t in ("trading_mfa", "trading_recovery", "trading_sessions", "trading_audit"):
            conn.execute(f"DELETE FROM {t}")
    ta._store().delete_meta(ta._HEAD_KEY)
    ta._ready.update(ok=False, ro=False, ro_try=0.0)
    assert ta.ensure_tables()


def _client(sub=OWNER_SUB, email="owner@example.com", admin=True):
    c = app_module.app.test_client()
    members.upsert_member(sub, email, "站主")
    c.set_cookie(members.COOKIE, members.sign({"sub": sub, "exp": int(time.time()) + 3600}), domain="localhost")
    if admin:
        c.set_cookie(admin_auth.COOKIE, admin_auth.issue(), domain="localhost")
    return c


def _tk(c):
    """解鎖時拿到的頁面鑰匙，和真的頁面一樣每個請求都帶。"""
    return {"X-TK": c._tk} if getattr(c, "_tk", "") else {}


def _get(c, path):
    return c.get(path, headers=_tk(c), base_url="https://localhost")


def _post(c, path, body=None, headers=None):
    r = c.post(path, json=body or {}, headers={**H, **_tk(c)} if headers is None else headers, base_url="https://localhost")
    if path == "/api/trading/unlock" and r.status_code == 200:
        c._tk = r.get_json()["key"]
    return r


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
    atok = c.get_cookie(admin_auth.COOKIE, domain="localhost").value
    c.post("/auth/logout", headers={"X-TS": "1"}, base_url="https://localhost")
    with ta._store()._conn() as conn:
        assert conn.execute("SELECT COUNT(*) AS n FROM trading_sessions").fetchone()["n"] == 0
    c.set_cookie(members.COOKIE, mtok, domain="localhost")       # 攻擊者留了一份舊會員 cookie
    r = _get(c, "/api/trading/status")
    # 12/24 PR-B：單次登出後舊會員 cookie 在伺服器端也作廢 → 連會員身分都不成立（不再只是交易沒解鎖）
    assert r.status_code in (401, 403, 404) or not r.get_json()["unlocked"]
    assert members._is_revoked(mtok)
    # 12/26：Google 登出時這個瀏覽器的後台登入一起作廢（cookie 刪掉、伺服器端撤銷），不必另外登出後台
    assert c.get_cookie(admin_auth.COOKIE, domain="localhost") is None
    c.set_cookie(admin_auth.COOKIE, atok, domain="localhost")    # 攻擊者也留了一份舊的後台 cookie
    assert _get(c, "/api/trading/status").status_code in (401, 403, 404)


def test_idle_and_absolute_expiry(env):
    ta._exec("INSERT INTO trading_mfa (sub, seed_enc, state, created_at, last_step, fails, fails_day, day_start, "
             "locked_until, lock_level, hard_locked) VALUES (?, 'x', 'active', 0, 0, 0, 0, 0, 0, 0, 0)", (OWNER_SUB,))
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
    for sql in ("UPDATE trading_audit SET detail='x' WHERE n=2", "DELETE FROM trading_audit WHERE n=2"):
        with pytest.raises(Exception):                 # 資料庫層：只能新增
            with ta._store()._conn() as conn:
                conn.execute(sql)
    with ta._store()._conn() as conn:                  # 假設攻擊者能拆掉觸發器：竄改仍被雜湊鏈抓到
        _unlock(conn)
        conn.execute("UPDATE trading_audit SET detail=? WHERE n=2", ('{"result":"tampered"}',))
    assert ta.audit_verify() == {"ok": False, "rows": len(rows), "broken_at": 2}
    assert _get(c, "/api/trading/status").get_json()["audit_ok"] is False


def test_audit_tail_truncation_detected(env):
    """攻擊：刪掉最後幾列（或整表清空）掩蓋痕跡，剩下的列彼此仍連得起來。"""
    for i in range(4):
        assert ta.audit("lock", OWNER_SUB, result="ok")
    assert ta.audit_verify()["ok"]
    with ta._store()._conn() as conn:
        _unlock(conn)
        conn.execute("DELETE FROM trading_audit WHERE n >= 3")
    v = ta.audit_verify()
    assert not v["ok"] and v["broken_at"] == 3
    with ta._store()._conn() as conn:
        conn.execute("DELETE FROM trading_audit")
    assert not ta.audit_verify()["ok"]


def test_audit_failure_blocks_unlock(env, monkeypatch):
    c = _client()
    seed, _ = _enroll(c)
    monkeypatch.setattr(ta, "audit", lambda *a, **k: False)
    r = _post(c, "/api/trading/unlock", {"code": _next_code(seed)})
    assert r.status_code == 503 and ta.COOKIE not in r.headers.get("Set-Cookie", "")


# ── 白帽審查（12/24）補的情境 ──

def test_pending_enrollment_never_hard_locks(env):
    """站主手機時間不準、綁定時一直輸錯：不能把自己永久鎖死（計時鎖仍有效）。"""
    c = _client()
    _post(c, "/api/trading/enroll/start")
    now = int(time.time())
    for i in range(ta.HARD_LOCK_AFTER + 5):
        row = ta.mfa_row(OWNER_SUB)
        now = max(now, int(row["locked_until"]) + 1)
        with pytest.raises(ta.Denied):
            ta.enroll_confirm(OWNER_SUB, "000000", now=now) if ta.mfa_row(OWNER_SUB)["created_at"] else None
        ta._exec("UPDATE trading_mfa SET created_at=? WHERE sub=?", (now, OWNER_SUB))
    assert int(ta.mfa_row(OWNER_SUB)["hard_locked"]) == 0


def test_break_glass_reset_once_per_value(env, monkeypatch):
    c = _client()
    seed, _ = _enroll(c)
    _post(c, "/api/trading/unlock", {"code": _next_code(seed)})
    monkeypatch.setenv("TRADING_RESET", "999:x")                       # 別人的 sub → 不動作
    assert _get(c, "/api/trading/status").get_json()["enrolled"]
    monkeypatch.setenv("TRADING_RESET", OWNER_SUB + ":first")
    s = _get(c, "/api/trading/status").get_json()
    assert not s["enrolled"] and not s["unlocked"]
    _enroll(c)
    assert _get(c, "/api/trading/status").get_json()["enrolled"]        # 同一個值不會再重設一次
    assert any("TRADING_RESET" in m for m in env)


def test_rotated_secret_key_is_503_not_500(env, monkeypatch):
    c = _client()
    seed, _ = _enroll(c)
    monkeypatch.setenv("TRADING_SECRET_KEY", "z" * 48)
    c.set_cookie(admin_auth.COOKIE, admin_auth.issue(), domain="localhost")
    r = _post(c, "/api/trading/unlock", {"code": _next_code(seed)})
    assert r.status_code == 503 and r.get_json().get("code") == "seed_unreadable", r.get_json()


def test_every_wrong_code_notifies_and_success_does_not_reset_day_count(env):
    c = _client()
    seed, _ = _enroll(c)
    env.clear()
    _post(c, "/api/trading/unlock", {"code": "000000" if ta.totp_now(seed) != "000000" else "111111"})
    assert any("輸入錯誤" in m for m in env)
    assert _post(c, "/api/trading/unlock", {"code": _next_code(seed)}).status_code == 200
    row = ta.mfa_row(OWNER_SUB)
    assert int(row["fails"]) == 0 and int(row["fails_day"]) == 1


def test_lockout_revokes_open_trading_session(env):
    c = _client()
    seed, _ = _enroll(c)
    _post(c, "/api/trading/unlock", {"code": _next_code(seed)})
    assert _get(c, "/api/trading/status").get_json()["unlocked"]
    for _ in range(ta.LOCK_AFTER):
        try:
            ta.verify_code(OWNER_SUB, "000000" if ta.totp_now(seed) != "000000" else "111111")
        except ta.Denied:
            pass
    assert not _get(c, "/api/trading/status").get_json()["unlocked"]


def test_db_only_attacker_cannot_mint_session(env):
    """攻擊：只能寫資料庫（沒有 TRADING_SECRET_KEY），自己插一列交易登入。"""
    import hashlib
    c = _client()
    _enroll(c)
    mtok = c.get_cookie(members.COOKIE, domain="localhost").value
    asid = admin_auth._parse(c.get_cookie(admin_auth.COOKIE, domain="localhost").value)[0]
    plain = lambda v: hashlib.sha256(("ts-trade|" + v).encode()).hexdigest()
    now = int(time.time())
    ta._exec("INSERT INTO trading_sessions VALUES (?, ?, ?, ?, ?, ?, ?)",
             (plain("forged"), OWNER_SUB, plain(mtok), plain(asid), now, now, now + 900))
    c.set_cookie(ta.COOKIE, "forged", domain="localhost")
    assert not _get(c, "/api/trading/status").get_json()["unlocked"]


def test_recovery_reset_kills_session_even_if_cookie_kept(env):
    c = _client()
    seed, codes = _enroll(c)
    _post(c, "/api/trading/unlock", {"code": _next_code(seed)})
    tok = c.get_cookie(ta.COOKIE, domain="localhost").value
    assert _post(c, "/api/trading/recover", {"code": codes[0]}).status_code == 200
    c.set_cookie(ta.COOKIE, tok, domain="localhost")
    assert not _get(c, "/api/trading/status").get_json()["unlocked"]


def test_recovery_guessing_is_rate_limited_even_when_hard_locked(env):
    c = _client()
    _enroll(c)
    ta._exec("UPDATE trading_mfa SET hard_locked=1 WHERE sub=?", (OWNER_SUB,))
    for _ in range(ta.LOCK_AFTER):
        assert _post(c, "/api/trading/recover", {"code": "AAAAA-AAAAA"}).status_code == 401
    assert _post(c, "/api/trading/recover", {"code": "AAAAA-AAAAA"}).status_code == 429


def test_non_object_json_and_lock_spam(env):
    c = _client()
    seed, _ = _enroll(c)
    r = c.post("/api/trading/unlock", json=[1, 2], headers=H, base_url="https://localhost")
    assert r.status_code == 401
    n0 = ta.audit_verify()["rows"]
    for _ in range(5):
        assert _post(c, "/api/trading/lock").status_code == 200
    assert ta.audit_verify()["rows"] == n0                  # 沒有交易登入可關 → 不寫稽核


# ── 第二輪審查（代理＋Codex，12/24）：競態、邊界、出錯時的處理 ──

def test_status_poll_does_not_extend_admin_login(env):
    """交易頁每 30 秒查一次狀態：不可順延後台登入（否則開著頁面沒人操作，後台登入永遠不過期）。"""
    c = _client()
    r = _get(c, "/api/trading/status")
    assert r.status_code == 200
    assert not any(admin_auth.COOKIE in h for h in r.headers.getlist("Set-Cookie"))
    r = _post(c, "/api/trading/lock")                  # 按鈕操作（POST）照樣順延
    assert any(admin_auth.COOKIE in h for h in r.headers.getlist("Set-Cookie"))


def test_enroll_start_cannot_overwrite_active_even_with_stale_read(env, monkeypatch):
    """讀到「還沒啟用」之後、寫入之前，另一個請求剛好完成啟用：寫入那一句 SQL 自己會擋。"""
    c = _client()
    _enroll(c)
    before = ta.mfa_row(OWNER_SUB)
    real = ta.mfa_row
    monkeypatch.setattr(ta, "mfa_row", lambda sub: {**real(sub), "state": "pending"})
    with pytest.raises(ta.Denied) as e:
        ta.enroll_start(OWNER_SUB)
    assert e.value.code == "already_enrolled"
    after = real(OWNER_SUB)
    assert after["state"] == "active" and after["seed_enc"] == before["seed_enc"]


def test_confirm_rejects_seed_replaced_in_same_second(env, monkeypatch):
    """同一秒內重新開始綁定（created_at 一樣、種子不同）：確認不可啟用新種子。"""
    now = int(time.time())
    first = ta.enroll_start(OWNER_SUB, now=now)["secret"].replace(" ", "")
    stale = ta.mfa_row(OWNER_SUB)
    ta.enroll_start(OWNER_SUB, now=now)                 # 換成新種子
    monkeypatch.setattr(ta, "mfa_row", lambda sub: dict(stale))
    with pytest.raises(ta.Denied) as e:
        ta.enroll_confirm(OWNER_SUB, ta.totp_now(first, now), now=now)
    assert e.value.code == "no_pending"


def test_pending_failures_do_not_count_toward_hard_lock(env):
    c = _client()
    _post(c, "/api/trading/enroll/start")
    for _ in range(3):
        assert _post(c, "/api/trading/enroll/confirm", {"code": "000000"}).status_code == 401
    row = ta.mfa_row(OWNER_SUB)
    assert int(row["fails_day"]) == 0 and int(row["fails"]) == 3


def test_day_window_resets_at_exactly_24h(env):
    c = _client()
    _enroll(c)
    now = int(time.time())
    ta._exec("UPDATE trading_mfa SET fails_day=10, lock_level=2, day_start=? WHERE sub=?", (now - 86400, OWNER_SUB))
    ta._register_fail(OWNER_SUB, "totp", now)
    row = ta.mfa_row(OWNER_SUB)
    assert int(row["fails_day"]) == 1 and int(row["lock_level"]) == 0 and int(row["day_start"]) == now


def test_concurrent_failures_lock_exactly_once(env):
    c = _client()
    _enroll(c)
    out, errs = [], []

    def worker():
        try:
            out.append(ta._register_fail(OWNER_SUB, "totp"))
        except Exception as e:          # pragma: no cover
            errs.append(e)
    ts = [threading.Thread(target=worker) for _ in range(ta.LOCK_AFTER)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert not errs
    assert sum(1 for o in out if o["locked_sec"]) == 1
    assert ta.lock_state(ta.mfa_row(OWNER_SUB))["locked"]


def test_open_session_rechecks_lock_and_keeps_one_per_sub(env):
    c = _client()
    _enroll(c)
    a = ta.open_session(OWNER_SUB, "m1", "a1")
    b = ta.open_session(OWNER_SUB, "m2", "a2")
    assert a != b
    r = ta._one("SELECT COUNT(*) AS n FROM trading_sessions WHERE sub=?", (OWNER_SUB,))
    assert int(r["n"]) == 1
    assert ta.check_session(a, OWNER_SUB, "m1", "a1") is None and ta.check_session(b, OWNER_SUB, "m2", "a2")
    # 驗證碼通過後、建立交易登入前被鎖住：不可發出交易登入
    ta._exec("UPDATE trading_mfa SET locked_until=? WHERE sub=?", (int(time.time()) + 600, OWNER_SUB))
    with pytest.raises(ta.Denied) as e:
        ta.open_session(OWNER_SUB, "m3", "a3")
    assert e.value.code == "state_changed"


def test_idle_boundary_and_remaining_idle(env):
    c = _client()
    _enroll(c)
    now = int(time.time())
    sid = ta.open_session(OWNER_SUB, "m", "a", now=now)
    left = ta.check_session(sid, OWNER_SUB, "m", "a", touch=False, now=now + 100)
    assert left["expires_in"] == ta.IDLE_TTL - 100          # 狀態查詢顯示「還剩多少」，不是固定 5 分鐘
    assert ta.check_session(sid, OWNER_SUB, "m", "a", touch=False, now=now + ta.IDLE_TTL) is None   # 剛好滿 5 分鐘就失效


def test_lock_button_reports_failure_when_db_write_fails(env, monkeypatch):
    c = _client()
    seed, _ = _enroll(c)
    _post(c, "/api/trading/unlock", {"code": _next_code(seed)})
    real = ta._exec

    def boom(sql, params=()):
        if sql.startswith("DELETE FROM trading_sessions WHERE sid_hash"):
            raise RuntimeError("db down")
        return real(sql, params)
    monkeypatch.setattr(ta, "_exec", boom)
    r = _post(c, "/api/trading/lock")
    assert r.status_code == 503 and r.get_json()["code"] == "revoke_failed"


def test_break_glass_marker_rolls_back_when_delete_fails(env, monkeypatch):
    """緊急重設刪除失敗：「已用過」標記要一起回滾，下次請求再試，不能白白用掉這個值。"""
    import contextlib
    c = _client()
    _enroll(c)
    monkeypatch.setenv("TRADING_RESET", f"{OWNER_SUB}:rollback-{uuid.uuid4().hex[:6]}")
    st = ta._store()._st
    real = st._conn

    @contextlib.contextmanager
    def flaky():
        with real() as conn:
            class W:
                def execute(self, sql, params=()):
                    if sql.startswith("DELETE FROM trading_recovery"):
                        raise RuntimeError("db down")
                    return conn.execute(sql, params)
            yield W()
    monkeypatch.setattr(st, "_conn", flaky)
    with pytest.raises(RuntimeError):
        ta.break_glass(OWNER_SUB)
    monkeypatch.setattr(st, "_conn", real)
    assert ta.mfa_row(OWNER_SUB)["state"] == "active"
    assert ta.break_glass(OWNER_SUB) is True                 # 同一個值仍可用
    assert ta.mfa_row(OWNER_SUB) is None
    assert ta.break_glass(OWNER_SUB) is False                # 用過就不再重設


def test_logout_does_not_touch_db_when_disabled(env, monkeypatch):
    monkeypatch.delenv("TRADING_ENABLED")
    called = []
    monkeypatch.setattr(ta, "ensure_tables", lambda: called.append(1) or True)
    ta.revoke_member_bind("some-member-token")
    assert not called


def test_post_requires_https_origin(env):
    c = _client()
    r = _post(c, "/api/trading/enroll/start", headers={"X-TS": "1", "Origin": "http://localhost"})
    assert r.status_code == 403 and r.get_json()["code"] == "bad_origin"


def test_anchor_never_moves_backwards(env):
    ta._anchor(5, "h5")
    ta._anchor(3, "h3")
    assert ta.head().startswith("#5-")


def test_time_zero_and_minute_rounding():
    assert ta._t(0) == 0
    assert ta.lock_state({"locked_until": 100, "hard_locked": 0}, now=0) == {"locked": True, "hard": False, "wait": 100}
    assert ta._mins(900) == 15 and ta._mins(1) == 1 and ta._mins(61) == 2


def test_readonly_triggers_retried_after_failure(env, monkeypatch):
    ta._ready.update(ro=False, ro_try=0.0)
    calls = []
    real = ta._store()._st._conn
    import contextlib

    @contextlib.contextmanager
    def fail_once():
        if not calls:
            calls.append(1)
            raise RuntimeError("busy")
        with real() as conn:
            yield conn
    monkeypatch.setattr(ta._store()._st, "_conn", fail_once)
    assert ta.ensure_tables() and not ta._ready["ro"]
    ta._ready["ro_try"] = 0.0                           # 模擬 5 分鐘後
    assert ta.ensure_tables() and ta._ready["ro"]
