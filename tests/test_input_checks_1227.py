"""12/27 輸入檢查更嚴格：寫入端點的本體最外層不是物件一律 400，欄位帶特殊字元要回明確的 4xx。
寫入端點由路由表自動列出，之後新增的端點會自動納入。"""
import json
import time
import uuid

import pytest

import app as app_module
import admin_auth
import members
import protect
import request_safety as rs

H = {"X-TS": "1"}
ODD = ([1], [], "x", 5, 0, True, 1.5, None)


def _writes(prefix):
    return sorted({(m, r.rule) for r in app_module.app.url_map.iter_rules() if r.rule.startswith(prefix) and "<" not in r.rule
                   for m in r.methods & {"POST", "PUT", "DELETE", "PATCH"}} - {("POST", p) for p in rs.RAW_BODY})


@pytest.fixture()
def member(monkeypatch):
    monkeypatch.setattr(members, "enabled", lambda: True)
    protect._rate.clear(), protect._denies.clear(), protect._banned.clear()
    c, sub = app_module.app.test_client(), "u-" + uuid.uuid4().hex[:8]
    members.upsert_member(sub, sub + "@example.test", "測試者")
    c.set_cookie(members.COOKIE, members.sign({"sub": sub, "exp": int(time.time()) + 3600}))
    yield c
    protect._rate.clear(), protect._denies.clear(), protect._banned.clear()


def test_list_is_not_empty():
    assert len(_writes("/api/my/")) >= 12


@pytest.mark.parametrize("method,path", _writes("/api/my/"))
def test_member_writes_reject_wrong_shape(member, method, path):
    for body in ODD:
        protect._rate.clear(), protect._denies.clear(), protect._banned.clear()
        r = member.open(path, method=method, data=json.dumps(body), content_type="application/json", headers=H)
        assert r.status_code == 400 and r.get_json()["error"], (method, path, body, r.status_code)
    for data, ct in (("{", "application/json"), ("[1]", "text/plain"), ('{"a": 1}', "text/plain")):
        protect._rate.clear(), protect._denies.clear(), protect._banned.clear()
        assert member.open(path, method=method, data=data, content_type=ct, headers=H).status_code == 400, (method, path, data, ct)


def test_owner_writes_reject_wrong_shape_without_running(monkeypatch, member):
    """站主寫入端點：在執行前就退回，不留操作紀錄，也不會通知「可能做到一半」。"""
    import op_confirm
    import owner_audit
    monkeypatch.setattr(owner_audit, "write", lambda *a, **k: pytest.fail("不該留下操作紀錄"))
    monkeypatch.setattr(op_confirm, "after", lambda *a, **k: pytest.fail("不該通知"))
    members.upsert_member("u-own-1227", "owner-default@example.test", "u")
    member.set_cookie(members.COOKIE, members.sign({"sub": "u-own-1227", "exp": int(time.time()) + 3600}))
    rules = _writes("/api/admin/") + _writes("/api/learning/")
    assert len(rules) >= 20
    for method, path in rules:
        protect._rate.clear(), protect._denies.clear(), protect._banned.clear()
        assert member.open(path, method=method, json=[1], headers=H).status_code == 400, path


def test_object_or_empty_body_still_passes(member):
    assert member.post("/api/my/notifications/read", json={}, headers=H).status_code == 200
    assert member.post("/api/my/notifications/read", headers=H).status_code == 200
    assert member.put("/api/my/prefs", json={"prefs": {}}, headers=H).status_code == 200


def test_mark_read_all_or_listed(member, monkeypatch):
    got = []
    monkeypatch.setattr(members, "mark_notes_read", lambda sub, ids=None: got.append(ids) or 0)
    for body, code in (({}, 200), ({"ids": ["a"]}, 200), ({"ids": []}, 200), ({"ids": "a"}, 400), ({"ids": None}, 400)):
        assert member.post("/api/my/notifications/read", json=body, headers=H).status_code == code, body
    assert got == [None, ["a"], []]


def test_empty_id_list_marks_nothing():
    sub = "u-" + uuid.uuid4().hex[:8]
    members.ensure_tables()
    with members._store()._conn() as conn:
        cols = {r["name"]: r for r in conn.execute("PRAGMA table_info(member_notes)").fetchall()}
        need = {k: "x" for k, r in cols.items() if r["notnull"] and r["dflt_value"] is None}
        for i in ("1", "2"):
            row = {**need, "id": sub + i, "sub": sub, "read": 0}
            conn.execute(f"INSERT INTO member_notes ({','.join(row)}) VALUES ({','.join('?' * len(row))})", tuple(row.values()))
    assert members.mark_notes_read(sub, []) == 0 and members.unread_count(sub) == 2
    assert members.mark_notes_read(sub, [sub + "1"]) == 1 and members.mark_notes_read(sub) == 1


def test_defaults_are_never_implied(monkeypatch, member):
    """少了關鍵欄位時不動作：恢復會員、把通知設定改回預設，都要明確寫出來。"""
    members.upsert_member("u-own-1227", "owner-default@example.test", "u")
    members.upsert_member("u-t-1227", "t@example.test", "u")
    member.set_cookie(members.COOKIE, members.sign({"sub": "u-own-1227", "exp": int(time.time()) + 3600}))
    assert member.post("/api/admin/members/status", json={"sub": "u-t-1227"}, headers=H).status_code == 400
    assert member.post("/api/admin/notify_prefs", json={}, headers=H).status_code == 400


def test_json_body_without_object_is_empty():
    for body, want in (({"a": 1}, {"a": 1}), ([1], {}), ("x", {}), (5, {})):
        with app_module.app.test_request_context("/", method="POST", json=body):
            assert rs.json_body() == want
    with app_module.app.test_request_context("/", method="POST", data="{", content_type="application/json"):
        assert rs.json_body() == {}
    with app_module.app.test_request_context("/", method="POST"):
        assert rs.json_body() == {}


def test_same_text():
    assert rs.same_text("abc", "abc") and not rs.same_text("abc", "abd")
    assert not rs.same_text("é", "abc") and rs.same_text("é", "é") and not rs.same_text(None, "abc") and not rs.same_text("\udce9", "a")


def test_webhook_rejects_any_wrong_header(monkeypatch):
    monkeypatch.setattr(app_module, "_tg_webhook_secret", lambda: "s" * 40)
    c = app_module.app.test_client()
    for v in ("", "x", "\xe9"):
        protect._denies.clear()
        assert c.post(app_module._TG_WEBHOOK_PATH, json={}, headers={"X-Telegram-Bot-Api-Secret-Token": v}).status_code == 403
    assert c.post(app_module._TG_WEBHOOK_PATH, json={}, headers={"X-Telegram-Bot-Api-Secret-Token": "s" * 40}).status_code == 200
    protect._denies.clear()


def test_login_callback_rejects_any_wrong_state(monkeypatch):
    monkeypatch.setattr(members, "enabled", lambda: True)
    members._AUTH_RATE.clear()
    c = app_module.app.test_client()
    c.set_cookie(members.OAUTH_COOKIE, members.sign({"s": "abc", "n": "n", "c": members.TERMS_VERSION, "exp": int(time.time()) + 600}))
    r = c.get("/auth/google/callback?code=x&state=%C3%A9")
    assert r.status_code == 302 and r.headers["Location"].endswith("login=failed")
    members._AUTH_RATE.clear()


def test_admin_login_wrong_shape(monkeypatch, member):
    monkeypatch.setattr(admin_auth, "REQUIRED", True)
    monkeypatch.setenv("ADMIN_PASSWORD", "unit-test-only-pw")
    monkeypatch.setattr(admin_auth, "_ip", lambda: "192.0.2.77")
    monkeypatch.setattr(time, "sleep", lambda *_: None)
    with app_module.app.test_request_context("/api/admin/login", method="POST", json=["x"]):
        r = app_module.app.make_response(admin_auth.login())
    assert r.status_code in (401, 503)          # 直接呼叫登入函式（不經過前面的統一檢查）也不會通過
    admin_auth._fails.pop("192.0.2.77", None)
