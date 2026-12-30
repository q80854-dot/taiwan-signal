"""登入中的裝置（12/31）：只有本人看得到、可以逐台登出，登出後那張憑證立刻失效。"""
import time
import uuid

import pytest

import app as appmod
import member_devices as md
import members

H = {"X-TS": "1"}
WIN = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/143.0 Safari/537.36"
IOS = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 Version/18.0 Mobile/15E148 Safari/604.1"


@pytest.fixture
def login(monkeypatch):
    monkeypatch.setattr(members, "enabled", lambda: True)
    monkeypatch.setattr(md, "_SEEN", {})
    members.ensure_tables()

    def go(sub, ua=WIN):
        members.upsert_member(sub, sub + "@example.com", "測試")
        m, st = members.get_member(sub), members.status_of(sub)
        cl = appmod.app.test_client()
        cl.environ_base["HTTP_USER_AGENT"] = ua
        now = int(time.time())
        with appmod.app.test_request_context(headers={"User-Agent": ua}):
            kind = members._session_kind()
        cl.set_cookie(members.COOKIE, members.sign({"sub": sub, "exp": now + 3600, "iat": now, "v": int(st.get("sess_ver") or 0), "g": members._gen(m), "k": kind, "j": uuid.uuid4().hex[:16]}))
        assert cl.get("/api/me").get_json()["user"]
        return cl
    return go


def _new():
    return "dv-" + uuid.uuid4().hex[:8]


def _items(cl):
    return cl.get("/api/my/devices").get_json()["items"]


def test_lists_own_devices_and_ends_one(login):
    sub = _new()
    pc, phone = login(sub), login(sub, IOS)
    a = _items(pc)
    assert [(x["kind"], x["me"]) for x in a] == [("Chrome／Windows", True), ("Safari／iOS", False)]
    assert set(a[0]) == {"id", "kind", "made", "seen", "me"}, "不多給：沒有雜湊全文、位址、帳號"
    assert pc.post("/api/my/devices/logout", json={"id": a[1]["id"]}, headers=H).status_code == 200
    assert phone.get("/api/me").get_json()["user"] is None and phone.get("/api/my/devices").status_code == 401
    assert [x["me"] for x in _items(pc)] == [True]
    members._REVOKED.update(loaded=False, h={})          # 重新啟動後由資料庫載入，還是失效
    assert phone.get("/api/my/devices").status_code == 401 and pc.get("/api/my/devices").status_code == 200


def test_cannot_see_or_end_someone_elses_device(login):
    a, b = login(_new()), login(_new())
    other = _items(b)[0]["id"]
    assert other not in [x["id"] for x in _items(a)]
    assert a.post("/api/my/devices/logout", json={"id": other}, headers=H).status_code == 404
    assert b.get("/api/my/devices").status_code == 200


@pytest.mark.parametrize("bad", ["", "%", "_" * 20, None, 1, ["x"]])
def test_odd_ids_end_nothing(login, bad):
    sub = _new()
    a, b = login(sub), login(sub, IOS)
    assert a.post("/api/my/devices/logout", json={"id": bad}, headers=H).status_code == 404
    assert len(_items(a)) == 2 and b.get("/api/my/devices").status_code == 200


def test_current_device_and_missing_header_are_refused(login):
    cl = login(_new())
    me = _items(cl)[0]["id"]
    assert cl.post("/api/my/devices/logout", json={"id": me}, headers=H).status_code == 400
    assert cl.post("/api/my/devices/logout", json={"id": me}).status_code == 403
    assert appmod.app.test_client().get("/api/my/devices").status_code == 401


def test_logout_all_clears_the_list(login):
    sub = _new()
    a, b = login(sub), login(sub, IOS)
    assert a.post("/auth/logout_all", headers=H).status_code == 200
    assert b.get("/api/my/devices").status_code == 401
    assert len(_items(login(sub))) == 1


def test_write_failure_never_blocks_login(login, monkeypatch):
    cl = login(_new())
    monkeypatch.setattr(md, "_SEEN", {})
    real = members._store()._conn

    class Bad:
        def __enter__(self):
            raise RuntimeError("db")

        def __exit__(self, *a):
            return False
    import sys
    monkeypatch.setattr(type(members._store()), "_conn", lambda self: Bad() if "member_devices" in sys._getframe(1).f_code.co_filename else real())
    assert cl.get("/api/me").get_json()["user"]
    assert list(md._SEEN.values())[0] < time.time() + md.RETRY + 5, "10 分鐘後再試，不在每個請求上重試"


def test_deleting_the_account_removes_the_rows(login):
    sub = _new()
    login(sub)
    members.delete_member_data(sub)
    with members._store()._conn() as c:
        assert c.execute("SELECT COUNT(*) AS n FROM member_sessions WHERE sub=?", (sub,)).fetchone()["n"] == 0
