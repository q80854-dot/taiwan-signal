"""12/27 站主決定 C1：重大操作兩步驟驗證（後台密碼＋6 位數）。每一條對應一個攻擊情境或站主會遇到的狀況。"""
import threading
import time
import uuid

import pytest

import admin_auth
import app as app_module
import members
import owner_audit
import protect
import security_center
import stepup as su
import trading_auth as ta

SUB, PW = "209876543210987654321", "admin-password-for-test"
H = {"X-TS": "1", "Origin": "https://localhost"}
ACT = "/api/admin/security/act"
P = "/api/admin/stepup/"


@pytest.fixture()
def env(monkeypatch):
    for k, v in {"GOOGLE_CLIENT_ID": "cid", "GOOGLE_CLIENT_SECRET": "sec", "OWNER_EMAILS": "owner@example.com", "ADMIN_PASSWORD": PW,
                 "STEPUP_ENABLED": "1", "STEPUP_SECRET_KEY": "k" * 20 + uuid.uuid4().hex, "STEPUP_ENROLL": "1"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("STEPUP_RESET", raising=False)
    monkeypatch.setattr(admin_auth, "REQUIRED", True)
    sent = []
    monkeypatch.setattr(su, "_notify", lambda msg, key="": sent.append(msg))
    monkeypatch.setattr(security_center, "_notify", lambda t: None)
    protect.STRICT["until"] = 0.0
    protect.clear_bans()
    members._ready["ok"] = False
    app_module.app.config["TESTING"] = True
    app_module._RATE.clear()
    with su._conn() as c:
        for t in ("stepup_mfa", "stepup_recovery", "stepup_pass"):
            c.execute(f"DELETE FROM {t}")
    admin_auth.clear_locks()
    yield sent
    admin_auth.clear_locks()
    protect.STRICT["until"] = 0.0
    protect.clear_bans()
    security_center._store().set_meta(security_center._META_STRICT, {"until": 0})


def _client(admin=True):
    c = app_module.app.test_client()
    members.upsert_member(SUB, "owner@example.com", "站主")
    c.set_cookie(members.COOKIE, members.sign({"sub": SUB, "exp": int(time.time()) + 3600, "r": uuid.uuid4().hex}), domain="localhost")
    if admin:
        c.set_cookie(admin_auth.COOKIE, admin_auth.issue(), domain="localhost")
    return c


def _post(c, path, body=None, headers=None):
    return c.post(path, json=body or {}, headers=H if headers is None else headers, base_url="https://localhost")


def _get(c, path):
    return c.get(path, base_url="https://localhost", headers={"X-TS": "1"})


def _enroll(c):
    r = _post(c, P + "enroll/start", {"password": PW})
    assert r.status_code == 200, r.get_json()
    assert "no-store" in r.headers["Cache-Control"]
    seed = r.get_json()["secret"].replace(" ", "")
    assert f"secret={seed}&" in r.get_json()["uri"] and len(r.get_json()["uri"]) <= 106, "QR 固定用第 6 版，最多 106 字元"
    r = _post(c, P + "enroll/confirm", {"code": ta.totp_now(seed), "eid": r.get_json()["eid"]})
    assert r.status_code == 200, r.get_json()
    with su._conn() as x:            # 測試不等 30 秒：把「上次用過的時間步」往回撥
        x.execute("UPDATE stepup_mfa SET last_step=0")
    return seed, r.get_json()["recovery_codes"]


def _fresh():
    with su._conn() as x:
        x.execute("UPDATE stepup_mfa SET last_step=0")


def test_off_by_default_changes_nothing(env, monkeypatch):
    monkeypatch.delenv("STEPUP_ENABLED")
    c = _client()
    assert _post(c, ACT, {"action": "clear_bans"}).status_code == 200
    assert _get(c, P + "status").get_json() == {"on": False}
    assert su.control()["status"] == "off"


def test_on_but_not_ready_blocks_instead_of_letting_through(env, monkeypatch):
    c = _client()
    r = _post(c, ACT, {"action": "clear_bans"})
    assert r.status_code == 403 and r.get_json()["code"] == "stepup_setup"
    monkeypatch.setenv("STEPUP_SECRET_KEY", "short")
    r = _post(c, ACT, {"action": "clear_bans"})
    assert r.status_code == 403 and "STEPUP_SECRET_KEY" in r.get_json()["error"] and su.control()["status"] == "off"
    monkeypatch.setenv("STEPUP_SECRET_KEY", "x" * 40)
    monkeypatch.setattr(su, "_conn", lambda: (_ for _ in ()).throw(RuntimeError("db down")))
    r = _post(c, ACT, {"action": "clear_bans"})
    assert r.status_code == 503 and r.get_json()["code"] == "stepup_unavailable", "資料庫無法讀取也不放行"


def test_password_and_code_then_ten_minutes(env, monkeypatch):
    c = _client()
    seed, _ = _enroll(c)
    r = _post(c, ACT, {"action": "clear_bans"})
    assert r.status_code == 403 and r.get_json()["code"] == "stepup_required" and r.get_json()["action"] == "解除所有暫時封鎖"
    before = len(env)
    code = ta.totp_now(seed)
    r = _post(c, P + "verify", {"password": PW, "code": code})
    assert r.status_code == 200 and r.get_json()["pass_left"] == 600
    assert len(env) == before, "成功不另外通知"
    assert _post(c, ACT, {"action": "clear_bans"}).status_code == 200
    assert _post(c, P + "verify", {"password": PW, "code": code}).status_code == 400, "同一組 6 位數不能再用"
    with su._conn() as x:
        exp = int(dict(x.execute("SELECT exp FROM stepup_pass").fetchone())["exp"])
    monkeypatch.setattr(su, "_t", lambda now=None: exp)               # 10 分鐘到
    assert _post(c, ACT, {"action": "clear_bans"}).get_json()["code"] == "stepup_required"


def test_tightening_never_needs_the_phone(env):
    c = _client()
    _enroll(c)
    assert _post(c, ACT, {"action": "strict_on", "hours": 1}).status_code == 200
    assert _post(c, ACT, {"action": "strict_off"}).status_code == 403
    assert _post(c, ACT, {"action": "revoke_admin"}).status_code == 200


def test_pass_is_tied_to_this_login(env):
    """偷到別台瀏覽器的 cookie 沒有用：通行證綁這一次的 Google 登入與後台登入。"""
    c, other = _client(), _client()
    seed, _ = _enroll(c)
    assert _post(c, P + "verify", {"password": PW, "code": ta.totp_now(seed)}).status_code == 200
    assert _get(c, P + "status").get_json()["pass_left"] > 590
    assert _post(other, ACT, {"action": "clear_bans"}).status_code == 403 and _get(other, P + "status").get_json()["pass_left"] == 0
    c.set_cookie(admin_auth.COOKIE, admin_auth.issue(), domain="localhost")          # 重新登入後台
    assert _post(c, ACT, {"action": "clear_bans"}).status_code == 403


def test_forged_pass_row_is_rejected(env):
    """只能寫資料庫、沒有金鑰的人，改到期時間或自己插一列都無效。"""
    c = _client()
    seed, _ = _enroll(c)
    _post(c, P + "verify", {"password": PW, "code": ta.totp_now(seed)})
    with su._conn() as x:
        x.execute("UPDATE stepup_pass SET exp=exp+1")
    assert _post(c, ACT, {"action": "clear_bans"}).status_code == 403


def test_wrong_password_or_code_same_answer_and_code_not_burned(env):
    c = _client()
    seed, rec = _enroll(c)
    a = _post(c, P + "verify", {"password": "nope", "code": ta.totp_now(seed)})
    b = _post(c, P + "verify", {"password": PW, "code": "000000" if ta.totp_now(seed) != "000000" else "111111"})
    assert a.status_code == b.status_code == 400 and a.get_json() == b.get_json(), "看不出是哪一樣錯"
    assert _post(c, P + "verify", {"password": "nope", "recovery": rec[0]}).status_code == 400
    assert _post(c, P + "verify", {"password": PW, "code": ta.totp_now(seed)}).status_code == 200, "密碼錯時沒有用掉驗證碼"
    assert su.recovery_left(SUB) == 10 and any("輸錯" in m for m in env)
    assert {"stepup_verify_fail", "stepup_verify", "stepup_enroll"} <= {r["action"] for r in owner_audit.recent(20)}


def test_locks_after_five_doubles_and_hard_lock(env, monkeypatch):
    c = _client()
    seed, rec = _enroll(c)
    _post(c, P + "verify", {"password": PW, "code": ta.totp_now(seed)})
    bad = "000000" if ta.totp_now(seed) != "000000" else "111111"
    for _ in range(5):
        assert _post(c, P + "verify", {"password": PW, "code": bad}).status_code == 400
    _fresh()
    r = _post(c, P + "verify", {"password": PW, "code": ta.totp_now(seed)})
    assert r.status_code == 429 and r.get_json()["wait"] > 14 * 60
    assert _post(c, ACT, {"action": "clear_bans"}).status_code == 403, "鎖定時已通過的也作廢"
    assert _post(c, P + "verify", {"password": PW, "recovery": "AAAAA-AAAAA"}).status_code == 400, "亂填的備援碼不放行，也不會讓鎖定變久"
    assert su.lock_state(su._row(SUB))["locked"]
    now = int(time.time())
    for lvl in (1, 2, 3):
        with su._conn() as x:
            x.execute("UPDATE stepup_mfa SET locked_until=0")
        for _ in range(5):
            with pytest.raises(su.Denied):
                with app_module.app.test_request_context(base_url="https://localhost"):
                    su.verify(SUB, "b", PW, bad, now=now)
        assert int(su._row(SUB)["locked_until"]) == now + 900 * 2 ** lvl
    assert _post(c, P + "verify", {"password": PW, "code": ta.totp_now(seed)}).status_code == 423
    assert _post(c, P + "reset", {"password": PW, "recovery": rec[0]}).status_code == 423
    monkeypatch.setenv("STEPUP_RESET", "word-" + uuid.uuid4().hex)
    assert _get(c, P + "status").get_json()["enrolled"] is False
    _enroll(c)
    assert _get(c, P + "status").get_json()["enrolled"] is True, "同一個重設字只生效一次"


def test_password_guessing_shares_login_limit(env):
    """這裡不能變成多猜幾次後台密碼的入口。"""
    c = _client()
    seed, _ = _enroll(c)
    for _ in range(3):
        _post(c, P + "verify", {"password": "nope", "code": "1"})
    assert admin_auth.fail_summary()["recent"] == 3
    for _ in range(2):
        admin_auth._record_fail("127.0.0.1")
    assert _post(c, P + "verify", {"password": PW, "code": ta.totp_now(seed)}).status_code == 429


def test_same_code_twice_at_once_only_one_passes(env):
    c = _client()
    seed, _ = _enroll(c)
    code, out = ta.totp_now(seed), []

    def go(i):
        with app_module.app.test_request_context(base_url="https://localhost"):
            try:
                out.append(su.verify(SUB, f"bind{i}", PW, code))
            except su.Denied as e:
                out.append(e.code)
    ts = [threading.Thread(target=go, args=(i,)) for i in range(4)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert sorted(map(str, out)) == ["600", "code_used", "code_used", "code_used"]


def test_recovery_code_once_and_change_phone(env, monkeypatch):
    c = _client()
    _, rec = _enroll(c)
    assert len(set(rec)) == 10
    assert _post(c, P + "verify", {"password": PW, "recovery": rec[0].lower().replace("-", " ")}).status_code == 200
    assert _post(c, ACT, {"action": "clear_bans"}).status_code == 200
    assert _post(c, P + "verify", {"password": PW, "recovery": rec[0]}).status_code == 400 and su.recovery_left(SUB) == 9
    assert any("備援碼" in m for m in env)
    assert _post(c, P + "enroll/start", {"password": PW}).status_code == 409, "已綁定時不能直接換成別支手機"
    assert _post(c, P + "reset", {"password": PW, "recovery": rec[1]}).status_code == 200
    assert _post(c, ACT, {"action": "clear_bans"}).get_json()["code"] == "stepup_setup"
    monkeypatch.delenv("STEPUP_ENROLL")
    assert _post(c, P + "enroll/start", {"password": PW}).status_code == 403, "沒有 Render 權限就綁不了新手機"


def test_enroll_needs_password_and_expires(env, monkeypatch):
    c = _client()
    assert _post(c, P + "enroll/start", {"password": "nope"}).status_code == 400
    j = _post(c, P + "enroll/start", {"password": PW}).get_json()
    seed = j["secret"].replace(" ", "")
    assert seed not in str(su._row(SUB)), "資料庫只有加密後的種子"
    with su._conn() as x:
        x.execute("UPDATE stepup_mfa SET created_at=created_at-601")
    assert _post(c, P + "enroll/confirm", {"code": ta.totp_now(seed), "eid": j["eid"]}).get_json()["code"] == "enroll_expired"


def test_second_tab_replaces_first_enrolment_without_counting_failures(env):
    c = _client()
    a = _post(c, P + "enroll/start", {"password": PW}).get_json()
    b = _post(c, P + "enroll/start", {"password": PW}).get_json()
    r = _post(c, P + "enroll/confirm", {"code": ta.totp_now(a["secret"].replace(" ", "")), "eid": a["eid"]})
    assert r.status_code == 409 and r.get_json()["code"] == "enroll_replaced" and int(su._row(SUB)["fails"]) == 0
    assert _post(c, P + "enroll/confirm", {"code": ta.totp_now(b["secret"].replace(" ", "")), "eid": b["eid"]}).status_code == 200


def test_used_code_is_explained_not_punished(env):
    """剛綁定完馬上操作，手機上還是同一組數字：請站主等下一組，不算輸錯、不通知，也不放行。"""
    c = _client()
    j = _post(c, P + "enroll/start", {"password": PW}).get_json()
    seed = j["secret"].replace(" ", "")
    code = ta.totp_now(seed)
    assert _post(c, P + "enroll/confirm", {"code": code, "eid": j["eid"]}).status_code == 200
    n = len(env)
    r = _post(c, P + "verify", {"password": PW, "code": code})
    assert r.status_code == 400 and r.get_json()["code"] == "code_used" and int(su._row(SUB)["fails"]) == 0 and len(env) == n
    assert _post(c, P + "verify", {"password": "nope", "code": code}).get_json()["code"] == "bad_code", "密碼錯時看不出數字用過"
    assert _post(c, ACT, {"action": "clear_bans"}).status_code == 403


def test_recovery_code_survives_when_locked_midway(env, monkeypatch):
    """初次檢查之後才被另一個請求鎖住：6 位數不放行。"""
    c = _client()
    seed, _ = _enroll(c)
    with su._conn() as x:
        x.execute("UPDATE stepup_mfa SET locked_until=?", (int(time.time()) + 900,))
    monkeypatch.setattr(su, "_check_lock", lambda row, now: None)
    assert _post(c, P + "verify", {"password": PW, "code": ta.totp_now(seed)}).status_code == 400
    assert _post(c, ACT, {"action": "clear_bans"}).status_code == 403


@pytest.mark.parametrize("hard", [0, 1])
def test_owner_is_never_locked_out_by_someone_guessing(env, hard):
    """12/31 站主要求：別人把 6 位數猜到鎖住（含完全鎖住），站主本人用一組備援碼就進得來，並且一起解鎖。"""
    c = _client()
    seed, rec = _enroll(c)
    with su._conn() as x:
        x.execute("UPDATE stepup_mfa SET locked_until=?, hard_locked=?, fails_day=20, lock_level=4", (int(time.time()) + 86000, hard))
    with app_module.app.test_request_context(base_url="https://localhost"):
        with pytest.raises(su.Denied) as e:
            su.login(SUB, ta.totp_now(seed))
        assert e.value.status == (423 if hard else 429) and "備援碼" in e.value.msg
        for _ in range(30):                        # 亂填備援碼不會多鎖，也不會放行
            with pytest.raises(su.Denied):
                su.login(SUB, recovery="AAAAA-AAAAA")
        su.login(SUB, recovery=rec[0])
        with pytest.raises(su.Denied):
            su.login(SUB, recovery=rec[0])          # 每一組只能用一次
        assert not su.lock_state(su._row(SUB))["locked"]
        su.login(SUB, ta.totp_now(seed))            # 之後 6 位數恢復可用


def test_only_one_pass_at_a_time(env):
    a, b = _client(), _client()
    seed, rec = _enroll(a)
    assert _post(a, P + "verify", {"password": PW, "code": ta.totp_now(seed)}).status_code == 200
    assert _post(b, P + "verify", {"password": PW, "recovery": rec[0]}).status_code == 200
    assert _post(b, ACT, {"action": "clear_bans"}).status_code == 200 and _post(a, ACT, {"action": "clear_bans"}).status_code == 403


def test_cross_site_and_non_owner_refused(env):
    c = _client()
    seed, _ = _enroll(c)
    body = {"password": PW, "code": ta.totp_now(seed)}
    for h in ({"X-TS": "1"}, {"Origin": "https://localhost"}, {"X-TS": "1", "Origin": "https://evil.example"},
              {**H, "Sec-Fetch-Site": "cross-site"}):
        assert _post(c, P + "verify", body, headers=h).status_code == 403
    assert _post(_client(admin=False), P + "verify", body).status_code == 401
    m, sub = app_module.app.test_client(), "su-" + uuid.uuid4().hex[:6]
    members.upsert_member(sub, sub + "@example.com", "會員")
    m.set_cookie(members.COOKIE, members.sign({"sub": sub, "exp": int(time.time()) + 3600}), domain="localhost")
    assert _post(m, P + "verify", body).status_code in (401, 403) and _get(m, P + "status").status_code in (401, 403)


def test_no_pass_when_audit_cannot_be_written(env, monkeypatch):
    c = _client()
    seed, rec = _enroll(c)
    monkeypatch.setattr(owner_audit, "write", lambda *a, **k: False)
    r = _post(c, P + "verify", {"password": PW, "code": ta.totp_now(seed)})
    assert r.status_code == 503 and r.get_json()["code"] == "audit_failed"
    assert _post(c, P + "verify", {"password": PW, "recovery": rec[0]}).status_code == 503 and su.recovery_left(SUB) == 10, "備援碼沒有白白用掉"
    assert _post(c, ACT, {"action": "clear_bans"}).status_code == 403


# 站主 12/27 核准的清單：每一個都真的擋得下來（不只是掛了裝飾器）
OPS = [("POST", ACT, {"action": a}) for a in sorted(security_center.TWO_STEP)] + [
    ("POST", "/api/admin/members/status", {"sub": "x", "disabled": True}), ("POST", "/api/admin/members/status", {"sub": "x"}),
    ("POST", "/api/admin/members/suspend", {"sub": "x", "days": 1}), ("POST", "/api/admin/members/logout", {"sub": "x"}),
    ("POST", "/api/admin/members/delete", {"sub": "x"}), ("POST", "/api/admin/notify_prefs", {}),
    ("POST", "/api/learning/promote", {"config_id": "a", "evaluation_id": "b"}),
    ("POST", "/api/admin/crawler/decide", {"id": "a1", "status": "approved"}),
    ("POST", "/api/admin/crawler/tune", {"mode": "auto"}),
    ("GET", "/api/admin/challenger/export.csv", None), ("GET", "/api/admin/shadow/export.csv", None), ("POST", "/api/learning/backup", {})]


def test_every_listed_operation_is_blocked_without_the_phone(env):
    c = _client()
    _enroll(c)
    for m, url, body in OPS:
        r = _get(c, url) if m == "GET" else _post(c, url, body)
        assert r.status_code == 403 and r.get_json()["code"] == "stepup_required" and r.get_json()["action"], (url, body, r.get_json())
    assert protect.guard_stats()["watching"] == 0, "被請去輸入 6 位數不算可疑的大量被拒，不會把自己封鎖"
    assert set(security_center.ACTIONS) - security_center.TWO_STEP == {"strict_on", "revoke_admin", "confirm_test"}


def test_daily_work_does_not_ask(env):
    c = _client()
    _enroll(c)
    assert _get(c, "/api/admin/notify_prefs").status_code == 200
    for url, body in (("/api/admin/crawler/decide", {"id": "zz", "status": "rejected"}), ("/api/admin/crawler/tune", {"mode": "x"}), ("/api/admin/manual_import", {})):
        assert (_post(c, url, body).get_json() or {}).get("code") != "stepup_required"


def test_panel_shows_state(env):
    assert su.control()["status"] == "off" and "還沒綁定" in su.control()["how"]
    _enroll(_client())
    assert su.control()["status"] == "on"
    assert any(x["key"] == "stepup" for x in security_center._controls())
    assert {"stepup_verify", "stepup_verify_fail", "stepup_lock", "stepup_recovery", "stepup_enroll", "stepup_reset"} <= set(owner_audit.NAMES)
