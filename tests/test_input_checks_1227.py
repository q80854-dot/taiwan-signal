"""12/27 輸入檢查更嚴格：本體最外層不是物件、或欄位帶特殊字元時，端點要回明確的 4xx，不能變成伺服器錯誤。
會員寫入端點由路由表自動列出，之後新增的端點會自動納入。"""
import time
import uuid

import pytest

import app as app_module
import admin_auth
import members
import protect
import request_safety as rs

H = {"X-TS": "1"}
ODD = ([1], [], "x", 5, 0, True, 1.5)
ALLOW = {"/api/my/account/delete"}         # 送錯確認字樣一律不刪除，另由帳號測試涵蓋


def _writes(prefix):
    return sorted({(m, r.rule) for r in app_module.app.url_map.iter_rules() if r.rule.startswith(prefix) and "<" not in r.rule
                   for m in r.methods & {"POST", "PUT", "DELETE", "PATCH"}} - {(m, p) for p in ALLOW for m in ("POST",)})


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
        r = member.open(path, method=method, json=body, headers=H)
        assert r.status_code < 500, (method, path, body, r.status_code)


def test_json_body_only_accepts_objects():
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
    assert r.status_code in (401, 503)
    admin_auth._fails.pop("192.0.2.77", None)
