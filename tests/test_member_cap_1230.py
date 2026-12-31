"""會員最多 30 位（站主 12/31；12/30 原訂 15 位）：額滿後新帳號不能加入，既有會員與站主不受影響。"""
import pathlib
import re
import threading
import time
import uuid

import pytest

import app as A
import members

SRC = pathlib.Path(members.__file__).read_text(encoding="utf-8")


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    A.app.config["TESTING"] = True
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "cid.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "secret-for-test")
    monkeypatch.setattr(members, "auth_rate_ok", lambda: True)

    class R:
        status_code = 200

        def json(self):
            return {"id_token": "x"}
    monkeypatch.setattr(members.requests, "post", lambda *a, **k: R())


def _new():
    u = "cap" + uuid.uuid4().hex[:10]
    return u, u + "@example.test"


def _login(monkeypatch, sub, email):
    monkeypatch.setattr(members, "verify_id_token", lambda *a, **k: {"sub": sub, "email": email, "name": "u"})
    return _callback()


def _callback():
    c = A.app.test_client()
    c.set_cookie(members.OAUTH_COOKIE, members.sign({"s": "st", "n": "n", "c": members.TERMS_VERSION, "exp": int(time.time()) + 300}))
    r = c.get("/auth/google/callback?state=st&code=abc")
    return r.headers["Location"], any(h.startswith(members.COOKIE + "=") for h in r.headers.getlist("Set-Cookie"))


def test_cap_is_thirty():
    import site_settings
    assert site_settings.ITEMS["cap"][4]() == 30


def test_last_seat_then_full_then_freed(monkeypatch):
    a, b = _new(), _new()
    monkeypatch.setattr(members, "member_cap", lambda n=members.seats_used() + 1: n)
    assert _login(monkeypatch, *a) == ("/?login=ok", True)
    assert _login(monkeypatch, *b) == ("/?login=full", False) and members.get_member(b[0]) is None
    assert _login(monkeypatch, *a)[0] == "/?login=ok"                  # 額滿時既有會員照常登入
    members.delete_member_data(a[0])
    assert _login(monkeypatch, *b)[0] == "/?login=ok"                  # 刪除會員後名額空出來
    members.delete_member_data(b[0])


def test_owner_takes_no_seat_and_is_never_blocked(monkeypatch):
    o = _new()
    monkeypatch.setattr(members, "member_cap", lambda n=0: n)
    monkeypatch.setattr(members, "is_owner", lambda m: (m or {}).get("email") == o[1])
    n = members.seats_used()                 # 換好站主判斷後再數：其他測試留下的站主帳號在前後兩次才會算法一致
    assert members.seats_full(*o) is False and members.seats_full(*_new()) is True
    members.upsert_member(*o, "u")
    assert members.seats_used() == n
    members.delete_member_data(o[0])


def test_database_error_never_lets_a_new_account_in(monkeypatch):
    s = _new()

    def boom():
        raise RuntimeError("db")
    monkeypatch.setattr(members, "seats_used", boom)
    assert _login(monkeypatch, *s) == ("/?login=failed", False) and members.get_member(s[0]) is None


def test_database_check_holds_without_the_process_lock(monkeypatch):
    """部署交接時有兩個實例，程序內的鎖管不到對方：寫入那筆交易自己也要數一次。"""
    a, b = _new(), _new()
    monkeypatch.setattr(members, "member_cap", lambda n=members.seats_used() + 1: n)
    monkeypatch.setattr(members, "seats_full", lambda *x: False)
    assert _login(monkeypatch, *a)[0] == "/?login=ok"
    assert _login(monkeypatch, *b) == ("/?login=full", False) and members.get_member(b[0]) is None
    assert _login(monkeypatch, *a)[0] == "/?login=ok"
    members.delete_member_data(a[0])


def test_owner_is_told_only_the_count_when_someone_joins(monkeypatch):
    import scheduled_jobs
    seen, done = [], threading.Event()
    monkeypatch.setattr(scheduled_jobs, "_notify_owner", lambda m, *a, **k: (seen.append((m, k.get("private"))), done.set()))
    a = _new()
    monkeypatch.setattr(members, "member_cap", lambda n=members.seats_used() + 1: n)
    assert _login(monkeypatch, *a)[0] == "/?login=ok" and done.wait(5)
    assert _login(monkeypatch, *a)[0] == "/?login=ok"
    time.sleep(0.2)
    assert len(seen) == 1 and seen[0][1] is True and a[1] not in seen[0][0] and a[0] not in seen[0][0]
    members.delete_member_data(a[0])


def test_two_new_accounts_at_once_share_one_seat(monkeypatch):
    who = threading.local()
    monkeypatch.setattr(members, "verify_id_token", lambda *a, **k: {"sub": who.s[0], "email": who.s[1], "name": "u"})
    monkeypatch.setattr(members, "member_cap", lambda n=members.seats_used() + 1: n)
    P, out, gate = [_new() for _ in range(4)], [], threading.Barrier(4)

    def go(s):
        who.s = s
        gate.wait(10)
        out.append(_callback()[0])
    T = [threading.Thread(target=go, args=(s,)) for s in P]
    [t.start() for t in T]
    [t.join(30) for t in T]
    assert sum(members.get_member(s[0]) is not None for s in P) == 1 and out.count("/?login=ok") == 1
    [members.delete_member_data(s[0]) for s in P]


def test_wording():
    from tests._appsrc import dashboard_part
    js = dashboard_part("37-members-watchlist.js")
    assert "full:'會員名額已滿" in js and "會員最多 30 位" in js and "邀請名單" not in js
