"""2026-12-31 站內打開下單台：入口、開通檢查、頁面鑰匙、離開上鎖、和其他頁斷開。"""
import json
import re

import trading_auth as ta
from tests._appsrc import dashboard_part
from tests.test_trading_auth_1224 import H, OWNER_SUB, _client, _enroll, _get, _next_code, _post, env  # noqa: F401

URL = {"base_url": "https://localhost"}


def _open(c):
    seed, _ = _enroll(c)
    assert _post(c, "/api/trading/unlock", {"code": _next_code(seed)}).status_code == 200
    return seed


def test_logged_in_cookie_alone_cannot_use_the_desk(env):          # noqa: F811
    """攻擊：主站其他頁的程式碼借用已解鎖的登入（瀏覽器會自動帶 cookie，但拿不到鑰匙）。"""
    import order_desk as od
    c = _client()
    _open(c)
    assert od.ensure()
    was = [o["id"] for o in od.view()["orders"]]             # 共用資料庫裡可能有別的測試留下的委託
    assert _get(c, "/api/trading/status").get_json()["unlocked"] is True
    for bad in ({}, {"X-TK": ""}, {"X-TK": "0" * 64}, {"X-TK": "鑰匙".encode().decode("latin-1")}):
        j = c.get("/api/trading/status", headers=bad, **URL).get_json()
        assert j["unlocked"] is False and j["expires_in"] == 0 and j["abs_left"] == 0
        assert c.get("/api/trading/desk", headers=bad, **URL).status_code == 401
        for act in ("mode", "limits", "propose", "confirm", "cancel", "resume", "accept", "settle", "ping", "past", "bars", "safe"):
            r = c.post("/api/trading/desk/" + act, json={"mode": "auto"}, headers={**H, **bad}, **URL)
            assert r.status_code == 401, act
    assert [o["id"] for o in od.view()["orders"]] == was
    assert _get(c, "/api/trading/status").get_json()["unlocked"] is True      # 本人那一頁不受影響


def test_stop_everything_still_needs_no_key(env):          # noqa: F811
    c = _client()
    _enroll(c)
    assert c.post("/api/trading/desk/halt", json={}, headers=H, **URL).status_code == 200


def test_key_changes_every_unlock_and_is_never_shown_again(env):          # noqa: F811
    c = _client()
    seed = _open(c)
    old = c._tk
    assert re.fullmatch("[0-9a-f]{64}", old)
    assert "key" not in _get(c, "/api/trading/status").get_json()
    assert _post(c, "/api/trading/lock").status_code == 200
    with ta._store()._conn() as conn:
        conn.execute("UPDATE trading_mfa SET last_step=0")          # 同一個 30 秒內連續解鎖兩次
    assert _post(c, "/api/trading/unlock", {"code": _next_code(seed)}).status_code == 200
    assert c._tk != old and c.get("/api/trading/status", headers={"X-TK": old}, **URL).get_json()["unlocked"] is False
    with ta._store()._conn() as conn:
        rows = json.dumps([dict(r) for r in conn.execute("SELECT * FROM trading_sessions").fetchall()], default=str)
    assert c._tk not in rows and old not in rows


def test_page_answers_only_a_real_visit(env):          # noqa: F811
    c = _client()
    r = c.get("/trading", headers={"Sec-Fetch-Dest": "document"}, **URL)
    assert r.status_code == 200 and r.headers["Cross-Origin-Opener-Policy"] == "noopener-allow-popups"
    assert r.headers["X-Frame-Options"] == "DENY" and "frame-ancestors 'none'" in r.headers["Content-Security-Policy"]
    for d in ("empty", "iframe", "object", "script"):
        assert c.get("/trading", headers={"Sec-Fetch-Dest": d}, **URL).status_code == 404
    assert c.get("/trading", **URL).status_code == 200          # 舊瀏覽器沒有這個標頭
    assert c.get("/", **URL).headers["Cross-Origin-Opener-Policy"] == "same-origin"      # 兩邊不同組，window.open 拿不到控制權


def test_ready_lists_what_is_missing_without_values(env, monkeypatch):          # noqa: F811
    c = _client()
    d = c.get("/api/admin/trading/ready", **URL).get_json()
    assert d["ok"] is True and all(s["ok"] and not s["how"] for s in d["steps"])
    monkeypatch.setenv("TRADING_ENABLED", "")
    monkeypatch.setenv("TRADING_SECRET_KEY", "short-value-zz")
    r = c.get("/api/admin/trading/ready", **URL)
    d = r.get_json()
    assert d["ok"] is False and [s["name"] for s in d["steps"] if not s["ok"]] == ["總開關", "加密金鑰"]
    assert "TRADING_ENABLED" in d["steps"][0]["how"] and "short-value-zz" not in r.get_data(as_text=True) and OWNER_SUB not in r.get_data(as_text=True)
    monkeypatch.setenv("TRADING_OWNER_SUB", "999999999999")
    assert "不是同一個" in c.get("/api/admin/trading/ready", **URL).get_json()["steps"][1]["how"]


def test_ready_is_owner_and_admin_only(env):          # noqa: F811
    for c in (_client(admin=False), _client(sub="555555555", email="m@example.com", admin=False)):
        assert c.get("/api/admin/trading/ready", **URL).status_code in (401, 403, 404)


def test_every_entry_goes_through_the_check(env):          # noqa: F811
    for part in ("17-body-pages.html", "38a-frame.js", "40e-security-center.js"):          # 選單、「交易」那排頁籤、資安風控
        t = dashboard_part(part)
        assert t.count('href="/trading"') == t.count('href="/trading" onclick="deskOpen(event)"') == 1, part
    js = dashboard_part("40p-desk-entry.js")
    assert js.startswith("/*owner-only:start") and js.rstrip().endswith("/*owner-only:end*/") and "iframe" not in js
    assert "target=" not in dashboard_part("40e-security-center.js").split('href="/trading"')[1][:40]
    m = _client(sub="555555555", email="m@example.com", admin=False).get("/", **URL).get_data(as_text=True)
    assert "下單台</span>" not in m and "async function deskOpen" not in m
