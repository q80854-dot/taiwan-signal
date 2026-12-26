"""12/26 站主要求：資安風控面板（看狀態＋可處置）。"""
import json
import time

import pytest

import admin_auth
import protect
import security_center as sc
from tests.test_crawler_stage1_1225 import _Store


@pytest.fixture
def mem(monkeypatch):
    import state_store
    import scheduled_jobs
    st = _Store()
    monkeypatch.setattr(state_store, "store", st)
    sent = []
    monkeypatch.setattr(scheduled_jobs, "_notify_owner", lambda m, *a, **k: sent.append(m) or True)
    monkeypatch.setitem(protect.STRICT, "until", 0.0)
    monkeypatch.setitem(sc._restored, "done", False)
    st.sent = sent
    yield st
    protect.STRICT["until"] = 0.0
    protect._banned.clear()
    protect._denies.clear()


def test_limits_normal_and_strict(mem, monkeypatch):
    assert protect.limits()["strict"] is False and protect.limits()["rate"] == protect.RATE_LIMIT
    protect.STRICT["until"] = time.time() + 60
    lim = protect.limits()
    assert lim["strict"] and lim["rate"] == min(protect.RATE_LIMIT, protect.STRICT_RATE)
    assert lim["ban_secs"] >= protect.BAN_SECS
    monkeypatch.setattr(protect, "RATE_LIMIT", 5)            # 測試改小的值，嚴格模式不會放寬
    assert protect.limits()["rate"] == 5
    protect.STRICT["until"] = time.time() - 1                 # 到期自動恢復
    assert protect.limits()["strict"] is False


def test_strict_on_validates_persists_restores_and_notifies(mem):
    for bad in (None, "x", 0, 25, -1):
        with pytest.raises(ValueError):
            sc.act("strict_on", bad)
    r = sc.act("strict_on", 3)
    assert r["ok"] and protect.strict_on()
    saved = mem.get_meta(sc._META_STRICT)
    assert saved["until"] > time.time() + 3 * 3600 - 60
    protect.STRICT["until"] = 0.0                             # 模擬重啟
    sc._restored["done"] = False
    sc.restore()
    assert protect.strict_on()
    assert mem.sent and "嚴格防護" in mem.sent[-1] and "不是你本人" in mem.sent[-1]
    sc.act("strict_off")
    assert not protect.strict_on() and mem.get_meta(sc._META_STRICT)["until"] == 0
    log = mem.get_meta(sc._META_LOG)
    assert [x["action"] for x in log] == ["strict_on", "strict_off"]


def test_unknown_action_rejected(mem):
    with pytest.raises(ValueError):
        sc.act("drop_tables")


def test_clear_bans_and_admin_locks(mem):
    now = time.time()
    protect._banned.update({"198.51.100.1": now + 100, "198.51.100.2": now - 5})
    protect._denies["198.51.100.3"] = [now]
    assert protect.guard_stats()["banned_now"] == 1
    assert "1 個" in sc.act("clear_bans")["msg"]
    assert not protect._banned and not protect._denies
    admin_auth._fails["198.51.100.4"] = [now] * 5
    admin_auth._gfails.extend([now] * 5)
    sc.act("clear_admin_locks")
    assert not admin_auth._fails and not admin_auth._gfails


def test_revoke_admin_reports_failure(mem, monkeypatch):
    monkeypatch.setattr(admin_auth, "revoke_all", lambda: False)
    r = sc.act("revoke_admin")
    assert r["ok"] is False and "失敗" in r["msg"]
    monkeypatch.setattr(admin_auth, "revoke_all", lambda: True)
    assert sc.act("revoke_admin")["ok"] is True


def test_snapshot_has_no_ip_and_flags_issues(mem, monkeypatch):
    import members
    monkeypatch.setattr(members, "login_fail_count", lambda h=24: 99)
    protect._banned["203.0.113.77"] = time.time() + 300
    d = sc.snapshot()
    s = json.dumps(d, ensure_ascii=False)
    assert "203.0.113.77" not in s
    assert d["guard"]["banned_now"] == 1 and d["member_fail_24h"] == 99
    assert d["level"] in ("warn", "alert") and any("封鎖" in i["text"] for i in d["issues"])
    keys = {c["key"] for c in d["controls"]}
    assert {"admin_password", "member_login", "trading"} <= keys


def test_snapshot_db_failure_is_dash_not_zero(mem, monkeypatch):
    import members
    def boom(h=24):
        raise RuntimeError("db down")
    monkeypatch.setattr(members, "login_fail_count", boom)
    assert sc.snapshot()["member_fail_24h"] is None


def test_strict_mode_actually_limits_requests(mem, monkeypatch):
    import app as A
    monkeypatch.setitem(A.app.config, "TESTING", True)
    monkeypatch.setattr(protect, "RATE_LIMIT", 10 ** 6)
    monkeypatch.setattr(protect, "STRICT_RATE", 3)
    protect._rate.clear()
    protect.clear_cache()
    c = A.app.test_client()
    assert all(c.get("/api/me").status_code != 429 for _ in range(5))
    protect._rate.clear()
    protect.STRICT["until"] = time.time() + 60
    codes = [c.get("/api/me").status_code for _ in range(5)]
    assert 429 in codes
    protect._rate.clear()
    protect.clear_cache()


def test_routes_owner_only_and_write_needs_owner_action():
    import pathlib
    src = (pathlib.Path(__file__).resolve().parents[1] / "routes" / "admin.py").read_text(encoding="utf-8")
    head = src.split("def api_admin_security():")[0].rsplit('@_core.app.route("/api/admin/security")', 1)[1]
    assert "@_core.members.owner_required" in head and "@_core.admin_auth.admin_required" in head
    head2 = src.split("def api_admin_security_act():")[0].rsplit('@_core.app.route("/api/admin/security/act"', 1)[1]
    assert '@_core.owner_action("security_act")' in head2


def test_security_routes_member_403_anon_401(monkeypatch):
    import app as A
    import members
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "cid.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "secret-for-test")
    monkeypatch.setenv("OWNER_EMAILS", "boss@example.com")
    monkeypatch.setenv("REQUIRE_LOGIN", "1")
    monkeypatch.setitem(members._ready, "ok", False)
    monkeypatch.setitem(A.app.config, "TESTING", True)
    A._RATE.clear()
    monkeypatch.setattr(protect, "RATE_LIMIT", 10 ** 6)
    monkeypatch.setattr(protect, "BAN_DENIES", 10 ** 6)
    protect.clear_cache()
    c = A.app.test_client()
    assert c.get("/api/admin/security").status_code == 401
    assert c.post("/api/admin/security/act", json={"action": "clear_bans"}, headers={"X-TS": "1"}).status_code in (401, 403)
    members.upsert_member("m-sec-1226", "m-sec-1226@example.com", "測試者")
    c.set_cookie(members.COOKIE, members.sign({"sub": "m-sec-1226", "exp": int(time.time()) + 3600}))
    assert c.get("/api/admin/security").status_code == 403
    assert c.post("/api/admin/security/act", json={"action": "strict_off"}, headers={"X-TS": "1"}).status_code == 403
    protect.clear_cache()


def test_dashboard_panel_owner_only_and_safe():
    from tests._appsrc import dashboard_part
    html = dashboard_part("20e-body-diag-members.html")
    s = html.index("<!--owner-only:start（資安風控面板")
    e = html.index("<!--owner-only:end-->", s)
    blk = html[s:e]
    for needle in ('id="sec-panel"', 'id="sec-acts"', 'id="sec-ctl"', 'id="sec-log"', 'id="sec-verdict"'):
        assert needle in blk
    css = dashboard_part("15f-style-security.html")
    assert css.lstrip().startswith("<!--owner-only:start")
    js = dashboard_part("40e-security-center.js")
    assert "escH(" in js and "'X-TS':'1'" in js and "再按一次確認" in js
    assert "/api/admin/security/act" in js and "innerHTML=d." not in js
    assert "fetchSecurity" in dashboard_part("40-diagnostics.js")
    assert "_secClear" in dashboard_part("38-misc-fundamentals.js")


def test_ban_table_overflow_keeps_live_bans_not_cleared():
    """12/26：封鎖表過大時不可整張清空（否則灌入大量來源就能解除既有封鎖）；先清到期，再清最快到期的一半。"""
    import time
    import protect
    protect.clear_bans()
    now = time.time()
    try:
        for i in range(5001):
            protect._banned[f"x{i}"] = now - 1          # 已到期
        protect._banned["live"] = now + 3600            # 還在封鎖中
        app = __import__("app").app
        with app.test_request_context("/api/nope", environ_base={"REMOTE_ADDR": "203.0.113.9"}):
            lim = protect.limits()
            for _ in range(lim["ban_denies"] + 1):
                protect._note_denied(404)
        assert "live" in protect._banned                # 既有封鎖沒有被一起清掉
        assert not any(k.startswith("x") for k in protect._banned)   # 到期的清掉了
        assert len(protect._banned) <= 5001
    finally:
        protect.clear_bans()
