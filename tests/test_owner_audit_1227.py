"""12/27 站主操作紀錄（只能新增、可驗證）與後台鎖定重啟後照舊。"""
import re
import time

import pytest

import admin_auth as AA
import app as A
import owner_audit as oa
from state_store import store

PW = "audit-1227-strong-password"


def _raw(sql, params=()):
    with store._conn() as c:
        return c.execute(sql, params)


def _all():
    with store._conn() as c:
        return [dict(r) for r in c.execute("SELECT * FROM owner_audit").fetchall()]


def _wipe():
    """測試用：先拿掉只能新增的觸發器再清空。"""
    oa._ensure()
    for t in ("owner_audit_no_update", "owner_audit_no_delete"):
        _raw(f"DROP TRIGGER IF EXISTS {t}")
    _raw("DELETE FROM owner_audit")
    store.set_meta(oa._HEAD, None)
    oa._ready["ro"] = False
    oa._vc["r"] = None


@pytest.fixture
def log(monkeypatch):
    monkeypatch.setenv("SESSION_SECRET", "test-secret-1227")
    _wipe()
    yield oa
    _wipe()


@pytest.fixture
def adm(monkeypatch, log):
    monkeypatch.setattr(AA, "REQUIRED", True)
    monkeypatch.setenv("ADMIN_PASSWORD", PW)
    AA.clear_locks()
    AA._fail_load.update(ok=False, **{"try": 0.0})
    yield A.app.test_client()
    AA.clear_locks()


def test_chain_ok_and_append_only(log):
    assert all(log.write(f"a{i}", "/x") for i in range(3))
    assert log.verify() == {"ok": True, "rows": 3, "old_key": 0, "broken_at": None}
    for sql in ("UPDATE owner_audit SET action='z' WHERE n=2", "DELETE FROM owner_audit WHERE n=3"):
        with pytest.raises(Exception, match="append-only"):
            _raw(sql)
    assert [r["action"] for r in log.recent(2)] == ["a2", "a1"]


@pytest.mark.parametrize("sql,broken", [
    ("UPDATE owner_audit SET result='ok2' WHERE n=2", 2),
    ("DELETE FROM owner_audit WHERE n=2", 2),
    ("DELETE FROM owner_audit WHERE n=3", 3),           # 刪尾巴：靠錨點才看得出來
    ("DELETE FROM owner_audit", 1),
    ("UPDATE owner_audit SET kid='deadbeef' WHERE n=2", 2),      # 假裝是舊金鑰寫的也混不過去
    ("UPDATE owner_audit SET kid='deadbeef' WHERE n=3", 3),
])
def test_tamper_is_detected(log, sql, broken):
    for i in range(3):
        log.write(f"a{i}")
    for t in ("owner_audit_no_update", "owner_audit_no_delete"):
        _raw(f"DROP TRIGGER {t}")
    _raw(sql)
    r = log.verify()
    assert r["ok"] is False and r["broken_at"] == broken


def test_key_change_is_not_reported_as_tampering(log, monkeypatch):
    log.write("old")
    monkeypatch.setenv("SESSION_SECRET", "another-secret-1227")
    log.write("new")
    assert log.verify() == {"ok": True, "rows": 2, "old_key": 1, "broken_at": None}


def test_write_failure_never_blocks_owner_action(log, monkeypatch):
    with monkeypatch.context() as m:
        m.setattr(oa, "_ensure", lambda: (_ for _ in ()).throw(RuntimeError("db")))
        assert log.write("x") is False


def test_login_fail_logout_and_tools_are_recorded(adm):
    ip = {"X-Forwarded-For": "203.0.113.9"}
    assert adm.post("/api/admin/login", json={"password": "wrong"}, headers=ip).status_code == 401
    assert adm.post("/api/admin/login", json={"password": PW}, headers=ip).status_code == 200
    assert adm.post("/api/admin/logout", headers={"X-TS": "1"}).status_code == 200
    rows = oa.recent(10)
    assert [r["action"] for r in rows] == ["admin_logout", "admin_login", "admin_login_fail"]
    blob = str(_all())
    assert "203.0.113.9" not in blob and PW not in blob and "wrong" not in blob      # 不存 IP、不存密碼


def test_owner_action_records_result_and_specific_name(log, monkeypatch):
    from flask import g, jsonify

    def ep():
        g.audit_name = "security_strict_on"
        return jsonify({"ok": False}), 503

    with A.app.test_request_context("/api/admin/security/act", method="POST", headers={"X-TS": "1"}):
        A.audit_kept("security_act")(ep)()
    with A.app.test_request_context("/api/admin/notify_prefs", method="GET"):
        A.audit_kept("notify_prefs_update")(lambda: jsonify({}))()                    # 讀取不記
    with A.app.test_request_context("/x", method="POST"):
        with pytest.raises(ZeroDivisionError):
            A.audit_kept("boom")(lambda: 1 / 0)()
    assert [(r["action"], r["result"]) for r in oa.recent(5)] == [("boom", "error"), ("security_strict_on", "http 503")]


def test_every_owner_action_has_a_chinese_name():
    import glob
    src = "".join(open(p, encoding="utf-8").read() for p in ["app.py", *glob.glob("routes/*.py")])
    names = set(re.findall(r'^@(?:_core\.)?(?:owner_action|audit_kept)\("([a-z_]+)"\)', src, re.M))
    assert len(names) >= 18
    miss = {n for n in names if n not in oa.NAMES and not n.startswith("backtest_")} - {"security_act"}
    assert not miss
    import security_center
    assert not {"security_" + k for k in security_center.ACTIONS} - set(oa.NAMES)


def test_admin_lock_survives_restart(adm):
    h = {"X-Forwarded-For": "198.51.100.77"}
    for _ in range(AA.PER_IP_MAX):
        adm.post("/api/admin/login", json={"password": "bad"}, headers=h)
    assert adm.post("/api/admin/login", json={"password": PW}, headers=h).status_code == 429
    saved = store.get_meta(AA._FAIL_KEY)
    assert "198.51.100.77" not in str(saved) and len(saved["g"]) == AA.PER_IP_MAX
    AA._fails.clear(); AA._gfails.clear(); AA._restored.clear()                       # 模擬重啟
    AA._fail_load.update(ok=False, **{"try": 0.0})
    assert AA.fail_summary()["locked"] == 1
    assert adm.post("/api/admin/login", json={"password": PW}, headers=h).status_code == 429
    assert adm.post("/api/admin/login", json={"password": PW}, headers={"X-Forwarded-For": "198.51.100.78"}).status_code == 200
    AA.clear_locks()                                                                  # 站主解除後，重啟也不會再鎖回去
    AA._fail_load.update(ok=False, **{"try": 0.0})
    assert AA.fail_summary()["locked"] == 0


def test_login_still_works_when_fail_state_unreadable(adm, monkeypatch):
    monkeypatch.setattr(AA._store()._st, "read_meta", lambda k: ("error", None))   # 有測試會換掉 store 物件或留下實例層的方法，直接換實際使用的那一個
    monkeypatch.setitem(AA._fail_load, "ok", False); monkeypatch.setitem(AA._fail_load, "try", 0.0)   # 其他測試可能已成功讀過
    AA._load_fails()
    assert AA._fail_load["ok"] is False and AA._retry_after("192.0.2.1") == 0


def test_panel_flags_broken_chain(log, monkeypatch):
    import security_center as sc
    log.write("a"); log.write("b")
    _raw("DROP TRIGGER owner_audit_no_update")
    _raw("UPDATE owner_audit SET action='z' WHERE n=1")
    s = sc.snapshot()
    assert s["ops"]["audit"]["ok"] is False
    assert any("站主操作紀錄驗證不通過" in i["text"] and i["lv"] == "alert" for i in s["issues"])


def test_csp_allows_only_external_scripts_we_use():
    from tests._appsrc import dashboard_part
    assert not re.findall(r'<script[^>]+src="https://', dashboard_part("00-head.html"))      # 12/27：圖表套件改成用到才載入
    html = open("templates/dashboard.html", encoding="utf-8").read()
    urls = re.findall(r"\.src\s*=\s*['\"`](https://[^'\"`]+)", html)
    script = next(d for d in A._CSP.split("; ") if d.startswith("script-src "))
    assert [x for x in script.split() if x.startswith("https:")] == urls
