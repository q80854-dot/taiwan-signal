"""封閉邀請制與 15 人上限（站主 12/30）。"""
import time
import uuid

import pytest

import app as A
import invites
import members
from tests.test_kline_drawings_1226 import H, two  # noqa: F401


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    members.ensure_tables()
    with members._store()._conn() as c:
        c.execute("DELETE FROM member_invites")
        base = c.execute("SELECT COUNT(*) AS n FROM members").fetchone()["n"]
    monkeypatch.setattr(invites, "CAP", base + 3)      # 測試資料庫共用：以現有會員數為底，留 3 個名額
    A.app.config["TESTING"] = True
    yield
    with members._store()._conn() as c:
        c.execute("DELETE FROM member_invites")


def _add(*emails):
    with members._store()._conn() as c:
        for e in emails:
            c.execute("INSERT INTO member_invites (email, at) VALUES (?, ?)", (e, members._now()))


def _login(monkeypatch, sub, email):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "cid.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "secret-for-test")
    monkeypatch.setattr(members, "auth_rate_ok", lambda: True)

    class R:
        status_code = 200

        def json(self):
            return {"id_token": "x"}
    monkeypatch.setattr(members.requests, "post", lambda *a, **k: R())
    monkeypatch.setattr(members, "verify_id_token", lambda *a, **k: {"sub": sub, "email": email, "name": "u"})
    c = A.app.test_client()
    c.set_cookie(members.OAUTH_COOKIE, members.sign({"s": "st", "n": "n", "c": members.TERMS_VERSION, "exp": int(time.time()) + 300}))
    r = c.get("/auth/google/callback?state=st&code=abc")
    return r.headers["Location"], any(h.startswith(members.COOKIE + "=") for h in r.headers.getlist("Set-Cookie"))


def _new():
    u = "iv" + uuid.uuid4().hex[:10]
    return u, u + "@example.test"


def test_cap_is_fifteen():
    import importlib.util
    spec = importlib.util.find_spec("invites")
    assert "\nCAP = 15\n" in open(spec.origin, encoding="utf8").read()


def test_uninvited_account_cannot_log_in_and_leaves_no_member(monkeypatch):
    sub, em = _new()
    assert _login(monkeypatch, sub, em) == ("/?login=invite", False)
    assert members.get_member(sub) is None


def test_invited_account_logs_in_once_and_then_stays(monkeypatch):
    sub, em = _new()
    _add(em)
    assert _login(monkeypatch, sub, em.upper()) == ("/?login=ok", True)        # 大小寫不影響
    assert em not in {i["email"] for i in invites.seats()["invites"]}
    with members._store()._conn() as c:
        assert not c.execute("SELECT 1 FROM member_invites WHERE email=?", (em,)).fetchone()
    assert _login(monkeypatch, sub, em)[0] == "/?login=ok"                     # 之後不用再邀請
    members.delete_member_data(sub)
    assert _login(monkeypatch, sub, em) == ("/?login=invite", False)           # 刪除後要重新邀請


def test_existing_member_kept_even_when_full(monkeypatch):
    sub, em = _new()
    members.upsert_member(sub, em, "u")
    monkeypatch.setattr(invites, "CAP", 0)
    assert _login(monkeypatch, sub, em)[0] == "/?login=ok"
    members.delete_member_data(sub)


def test_full_blocks_even_invited(monkeypatch):
    sub, em = _new()
    _add(em)
    monkeypatch.setattr(invites, "CAP", 0)
    assert _login(monkeypatch, sub, em)[0] == "/?login=invite"


def test_database_error_never_lets_a_stranger_in(monkeypatch):
    sub, em = _new()

    def boom():
        raise RuntimeError("db")
    monkeypatch.setattr(invites, "seats", boom)
    assert _login(monkeypatch, sub, em) == ("/?login=failed", False)
    assert members.get_member(sub) is None


def test_owner_is_never_blocked_and_takes_no_seat(monkeypatch):
    monkeypatch.setattr(members, "is_owner", lambda m: (m or {}).get("email") == "boss@example.test")
    monkeypatch.setattr(invites, "CAP", 0)
    assert invites.blocked("new-owner", "boss@example.test") is False


def test_api_owner_only_cap_and_validation(two, monkeypatch):  # noqa: F811
    a = two[0][1] if isinstance(two[0], tuple) else two[0]
    u = "/api/admin/members/invite"
    monkeypatch.setattr(members, "is_owner", lambda m: False)
    assert a.post(u, json={"email": "x@example.test"}, headers=H).status_code in (401, 403)
    monkeypatch.setattr(members, "is_owner", lambda m: bool(m) and m.get("sub") == "boss")
    monkeypatch.setattr(members, "current_member", lambda: {"sub": "boss", "email": "boss@example.test"})
    with A.app.test_request_context(u, method="POST", json={"email": "bad"}, headers=H):
        f = invites.admin_invite.__wrapped__.__wrapped__
        assert f()[1] == 400

    def post(**d):
        with A.app.test_request_context(u, method="POST", json=d, headers=H):
            r = f()
            return (r[1], r[0].get_json()) if isinstance(r, tuple) else (200, r.get_json())
    left = invites.CAP - invites.seats()["used"]
    ems = [_new()[1] for _ in range(left + 1)]
    for e in ems[:left]:
        assert post(email=e)[0] == 200
    assert post(email=ems[0])[0] == 200                                         # 重複加入不多佔名額
    code, j = post(email=ems[-1])
    assert code == 409 and "名額已滿" in j["error"]
    if ems[:left]:
        assert post(email=ems[0], remove=True)[0] == 200
        assert post(email=ems[-1])[0] == 200
    assert post(email="nobody@example.test", remove=True)[0] == 404
    with A.app.test_request_context(u, method="POST", json={"email": ems[0]}):
        assert f()[1] == 403                                                    # 沒帶自家標頭


def test_member_pages_and_landing_wording():
    from tests._appsrc import dashboard_part
    js = dashboard_part("37-members-watchlist.js")
    assert "invite:'這個網站採邀請制" in js and "受邀的 Google 帳號才能登入" in js and "不開放自由註冊" in js
