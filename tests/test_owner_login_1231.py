"""12/31 站主要求：站主每次登入都要動態密碼。每一條對應一個攻擊情境，或站主可能把自己鎖在外面的狀況。"""
import time

import pytest

import members
import owner_login as ol
import stepup as su
import trading_auth as ta
from tests.test_stepup_1227 import H, PW, SUB, P, _client, _enroll, _post, env  # noqa: F401

PAGE = "/auth/owner-code"
OR = {"Origin": "https://localhost"}


@pytest.fixture()
def seed(env, monkeypatch):  # noqa: F811
    """已綁好手機、綁定開關已關、登入動態密碼已打開。"""
    s = _enroll(_client())
    s = s if isinstance(s, str) else s[0]
    monkeypatch.setenv("STEPUP_ENROLL", "")
    monkeypatch.setenv("OWNER_LOGIN_TOTP", "1")
    monkeypatch.setattr("login_watch.on_login", lambda *a, **k: None)
    env.clear()
    return s


def _wait(c, **over):
    m, st = members.get_member(SUB), members.status_of(SUB)
    p = {"sub": SUB, "ver": int(st.get("sess_ver") or 0), "gen": members._gen(m), **over}
    c.set_cookie(ol.COOKIE, ol.wait_token(p["sub"], p["ver"], p["gen"]), domain="localhost")
    return c


def _new():
    import app
    return app.app.test_client()


def _send(c, headers=OR, **form):
    return c.post(PAGE, data=form, headers=headers, base_url="https://localhost")


def _me(c):
    return c.get("/api/me", base_url="https://localhost").get_json()["user"]


def _rewind():
    with su._conn() as x:
        x.execute("UPDATE stepup_mfa SET last_step=0")


def test_off_by_default_changes_nothing(env):  # noqa: F811
    assert ol.need(SUB) == "" and _me(_client())["owner"] is True


def test_old_owner_cookie_stops_working_once_enabled(seed):
    assert _me(_client()) is None, "開關打開前發的登入（或只過 Google 的）不能繼續用"


def test_other_members_are_not_affected(seed):
    members.upsert_member("111", "someone@example.com", "甲")
    c = _new()
    c.set_cookie(members.COOKIE, members.sign({"sub": "111", "exp": int(time.time()) + 600}), domain="localhost")
    assert _me(c)["owner"] is False


def test_wait_cookie_is_not_a_login(seed):
    c = _wait(_new())
    assert _me(c) is None
    c.set_cookie(members.COOKIE, ol.wait_token(SUB, 0, "x"), domain="localhost")
    assert _me(c) is None, "等待憑證搬去當登入 cookie 也不行"
    assert ol.waiting(members.sign({"sub": SUB, "w2": SUB, "exp": int(time.time()) + 60})) is None


def test_right_code_logs_in_and_cannot_be_reused(seed):
    c = _wait(_new())
    r = c.get(PAGE, base_url="https://localhost")
    assert r.status_code == 200 and "script" not in r.get_data(as_text=True) and "no-store" in r.headers["Cache-Control"]
    code = ta.totp_now(seed)
    r = _send(c, code=code)
    assert r.status_code == 302 and "login=ok" in r.headers["Location"] and _me(c)["owner"] is True
    c2 = _wait(_new())
    assert _send(c2, code=code).status_code == 400 and _me(c2) is None, "同一組 6 位數被偷看到也不能再用"


def test_wrong_codes_lock_and_notify(seed, env):  # noqa: F811
    c = _wait(_new())
    for _ in range(ta.LOCK_AFTER):
        assert _send(c, code="000000").status_code == 400
    assert _send(c, code=ta.totp_now(seed)).status_code == 429, "鎖住後，對的也不行"
    assert any("第二關輸錯" in x for x in env) and _me(c) is None


def test_recovery_code_works_once(env, monkeypatch):  # noqa: F811
    c = _client()
    r = _post(c, P + "enroll/start", {"password": PW}).get_json()
    codes = _post(c, P + "enroll/confirm", {"code": ta.totp_now(r["secret"].replace(" ", "")), "eid": r["eid"]}).get_json()["recovery_codes"]
    monkeypatch.setenv("STEPUP_ENROLL", "")
    monkeypatch.setenv("OWNER_LOGIN_TOTP", "1")
    a, b = _wait(_new()), _wait(_new())
    assert _send(a, recovery=codes[0]).status_code == 302 and _me(a)["owner"]
    assert _send(b, recovery=codes[0]).status_code == 400 and _me(b) is None


@pytest.mark.parametrize("over", [{"ver": 99}, {"gen": "old"}, {"sub": "nobody"}])
def test_stale_wait_cookie_is_refused(seed, over):
    c = _wait(_new(), **over)
    r = _send(c, code=ta.totp_now(seed))
    assert "code_expired" in r.headers.get("Location", "") and _me(c) is None


def test_other_site_cannot_submit(seed):
    c = _wait(_new())
    assert _send(c, headers={"Origin": "https://evil.example"}, code=ta.totp_now(seed)).status_code == 403
    assert _send(c, headers={}, code=ta.totp_now(seed)).status_code == 403


def test_page_needs_google_first(seed):
    assert _new().get(PAGE, base_url="https://localhost").headers["Location"].endswith("/")
    assert _send(_new(), code=ta.totp_now(seed)).status_code == 302


def test_not_bound_yet_only_render_holder_gets_in(env, monkeypatch):  # noqa: F811
    monkeypatch.setenv("OWNER_LOGIN_TOTP", "1")
    assert ol.need(SUB) == "" and _me(_client())["owner"] is True          # STEPUP_ENROLL=1：進去綁手機
    monkeypatch.setenv("STEPUP_ENROLL", "")
    assert ol.need(SUB) == "blocked" and _me(_client()) is None
    monkeypatch.setenv("STEPUP_SECRET_KEY", "short")
    assert ol.need(SUB) == "blocked", "設定不全一律從嚴"


def test_enrolling_does_not_log_the_owner_out(env, monkeypatch):  # noqa: F811
    """邊綁邊開：綁定成功的那一刻，抄備援碼的畫面不能因為登入失效而消失。"""
    monkeypatch.setenv("OWNER_LOGIN_TOTP", "1")
    c = _client()
    _enroll(c)
    assert _me(c)["owner"] is True and _me(_client()) is None


def test_db_down_never_lets_the_owner_in(seed, monkeypatch):
    def boom(sub):
        raise RuntimeError("db")
    monkeypatch.setattr(su, "_row", boom)
    monkeypatch.setenv("STEPUP_ENROLL", "1")
    c = _client()
    assert c.get("/api/me", base_url="https://localhost").status_code == 503


def test_callback_stops_before_login(seed, monkeypatch, env):  # noqa: F811
    monkeypatch.setattr(members.requests, "post", lambda *a, **k: type("R", (), {"status_code": 200, "json": lambda s: {"id_token": "x"}})())
    monkeypatch.setattr(members, "verify_id_token", lambda t, n: {"sub": SUB, "email": "owner@example.com", "name": "站主"})
    c = _new()
    c.set_cookie(members.OAUTH_COOKIE, members.sign({"s": "s1", "n": "n", "c": members.TERMS_VERSION, "exp": int(time.time()) + 60}), domain="localhost")
    r = c.get("/auth/google/callback?state=s1&code=c", base_url="https://localhost")
    assert r.headers["Location"].endswith(PAGE) and not any(x.startswith(members.COOKIE + "=") for x in r.headers.getlist("Set-Cookie"))
    assert any("沒見過的裝置" in x for x in env)
    assert _me(c) is None
    assert "login=ok" in _send(c, code=ta.totp_now(seed)).headers["Location"] and _me(c)["owner"]
