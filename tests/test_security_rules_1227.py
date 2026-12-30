"""2026-12-27 資安觀察規則（凍結）與每日自我檢查。只用合成身分與暫存資料庫，不連外。"""
import os
import re
import time

import pytest

import app as A
import admin_auth
import members
import op_confirm
import owner_audit
import protect
import scheduled_jobs as J
import security_rules as R
import security_selftest as T
from state_store import store


@pytest.fixture()
def env(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "cid.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "secret-for-test")
    monkeypatch.setenv("OWNER_EMAILS", "boss@example.com")
    monkeypatch.setenv("SESSION_SECRET", "k" * 40)
    monkeypatch.delenv("OWNER_UNFREEZE", raising=False)
    monkeypatch.setitem(members._ready, "ok", False)
    A._RATE.clear()
    protect._rate.clear()
    owner_audit._ready["ro"] = op_confirm._ready["ro"] = False      # 別的測試會拿掉觸發器再清空，這裡先補回來
    owner_audit._ensure()
    with op_confirm._conn():
        pass
    monkeypatch.setattr(owner_audit, "verify", lambda: {"ok": True, "rows": 0})   # 鏈結本身由 test_owner_audit_1227 驗
    _clean()
    yield monkeypatch
    protect._rate.clear()
    _clean()


def _clean():
    store.get_meta("x")                      # 確保資料表已建立
    with store._conn() as c:
        c.execute("DELETE FROM meta WHERE key LIKE ?", ("sec_check:%",))


# ───────── 規則 ─────────

def test_rules_are_frozen():
    assert R.rules_hash() == R.EXPECTED_HASH, "觀察規則改了：要附站主核准，並一起換 EXPECTED_HASH"


def test_existing_limits_are_not_loosened():
    for k, v in R.HARD.items():
        assert getattr(protect if hasattr(protect, k) else admin_auth, k) == v, k


def test_public_list_matches_route_policy():
    import json
    d = json.load(open(os.path.join(os.path.dirname(__file__), "data", "route_policy_1206.json"), encoding="utf-8"))
    free = {k.split(" ", 1)[1] for k, v in d.items() if v in ("public", "closed") and k.startswith("GET /api/")}
    assert free == set(R.PUBLIC_GET)
    assert {k.split(" ", 1)[1] for k, v in d.items() if v in ("public", "closed") and k.startswith("POST /api/")} == set(R.PUBLIC_WRITE)


def test_scoring_caps_and_levels():
    assert R.score([("R2", 100)]) == (20, {"R2": 20})
    assert R.level(*R.score([("R2", 100)])) == "notice", "單一規則不會到「高」"
    assert R.level(*R.score([("R1", 3)])) == "notice" and R.level(*R.score([("R1", 4)])) == "high"
    assert R.level(*R.score([("R2", 8), ("R4", 1)])) == "high"
    assert R.level(*R.score([("R3", 6)])) == "" and R.score([("X", 3), ("R1", 0)]) == (0, {})


@pytest.mark.parametrize("p,hit", [("/.env", 1), ("/a/.git/config", 1), ("/wp-login.php", 1), ("/index.php", 1), ("/api/environment", 0),
                                   ("/auth/google", 0), ("/api/my/watchlist", 0), ("/sw.js", 0), ("/", 0)])
def test_probe_paths(p, hit):
    assert R.is_probe(p) == bool(hit)


# ───────── 自我檢查：正常時通過，拆掉防護就變不通過 ─────────

def _s(k):
    return dict((x[0], x[2]) for x in T.CHECKS)[k]()


def test_all_pass_on_current_version(env):
    r = {i["k"]: i for i in T.run("test")["items"]}
    assert {k: v["s"] for k, v in r.items() if k not in ("settings", "owner")} == {k: "ok" for k in T.NAMES if k not in ("settings", "owner")}, r
    assert r["settings"]["s"] == "unk" and r["owner"]["s"] == "unk"


def test_missing_header_fails(env):
    env.setitem(A.app.after_request_funcs, None, [f for f in A.app.after_request_funcs[None] if f.__name__ != "_security_headers"])
    assert _s("headers")[0] == "fail" and _s("order")[0] == "fail"


def test_wide_open_script_source_fails(env):
    env.setattr(A, "_CSP", re.sub(r"script-src 'self'", "script-src * 'self'", A._CSP))
    assert _s("headers")[0] == "fail"


def test_open_gate_fails(env):
    env.setattr(members, "gate", lambda: None)
    s, d = _s("access")
    assert s == "fail" and "沒登入也能用" in d


def test_member_limit_removed_fails(env):
    env.setattr(protect, "member_get_guard", lambda: None)
    assert _s("access")[0] == "fail"


def test_login_switched_off_in_production_fails(env):
    env.setattr(members, "enabled", lambda: False)
    assert _s("access")[0] == "unk"
    env.setenv("RENDER", "1")
    assert _s("access")[0] == "fail"


def test_guard_order_changed_fails(env):
    env.setitem(A.app.before_request_funcs, None, list(reversed(A.app.before_request_funcs[None])))
    assert _s("order")[0] == "fail"


def test_weak_cookie_fails(env):
    env.setattr(admin_auth, "_set", lambda r, t: r.set_cookie("x", t))
    s, d = _s("cookies")
    assert s == "fail" and "後台登入" in d


def test_changed_or_dead_limit_fails(env):
    env.setattr(protect, "BAN_DENIES", 400)
    assert _s("limits")[0] == "fail"
    env.setattr(protect, "BAN_DENIES", R.HARD["BAN_DENIES"])
    env.setattr(protect, "_hit", lambda *a, **k: True)
    assert _s("limits")[0] == "fail"


def test_rule_change_fails(env):
    env.setattr(R, "WINDOW", 5)
    assert _s("rules")[0] == "fail"


def test_removed_append_only_protection_fails(env):
    owner_audit._ensure()
    from state_store import USE_PG
    with store._conn() as c:
        c.execute("DROP TRIGGER owner_audit_no_change ON owner_audit" if USE_PG else "DROP TRIGGER owner_audit_no_delete")
    try:
        assert T._missing_triggers() == ["owner_audit"] and _s("audit")[0] == "fail"
    finally:
        owner_audit._ready["ro"] = False
        owner_audit._ensure()
    assert T._missing_triggers() == []


def test_broken_audit_chain_fails_and_unreadable_is_unknown(env):
    env.setattr(owner_audit, "verify", lambda: {"ok": False, "broken_at": 3})
    assert _s("audit")[0] == "fail"
    env.setattr(owner_audit, "verify", lambda: {"ok": None})
    assert _s("audit")[0] == "unk"


def test_unfreeze_left_behind_is_a_warning(env):
    env.setenv("OWNER_UNFREEZE", "abc")
    assert _s("freeze")[0] == "warn"


def test_crash_is_unknown_not_pass(env):
    env.setattr(owner_audit, "verify", lambda: 1 / 0)
    r = {i["k"]: i["s"] for i in T.run("test")["items"]}
    assert r["audit"] == "unk"


def test_fresh_after_deploy_and_week(env):
    now = time.time()
    env.setenv("RENDER_GIT_COMMIT", "a" * 40)
    T.run("daily", now - 86400)
    env.setenv("RENDER_GIT_COMMIT", "b" * 40)
    gate = members.gate
    env.setattr(members, "gate", lambda: None)
    r = T.run("boot", now)
    assert r["fresh"] == ["access"] and "上線後才出現" in T.message([i for i in r["items"] if i["s"] == "fail"], r["fresh"])
    env.setattr(members, "gate", gate)
    T.run("daily", now + 1)
    assert T.last(now + 2)["bad"] == ["access"], "修好了也保留「今天曾經不通過」"
    w = T.week(now + 2)
    assert w["ran"] == 2 and w["bad"] == ["登入與站主權限"]


def test_job_notifies_owner_once_a_day(env):
    sent = []
    env.setattr(J, "_notify_owner", lambda m, lv="info", private=False: sent.append((m, private)) or True)
    with store._conn() as c:
        c.execute("DELETE FROM notice_log WHERE k LIKE ?", ("alert:sec_check:%",))
    env.setattr(members, "gate", lambda: None)
    J.job_security_check()
    J.job_security_check("boot")
    assert len(sent) == 1 and sent[0][1] is True and "登入與站主權限" in sent[0][0]


def test_quiet_when_all_good(env):
    sent = []
    env.setattr(J, "_notify_owner", lambda *a, **k: sent.append(a) or True)
    J.job_security_check()
    assert sent == []


def test_selftest_does_not_touch_real_counters(env):
    protect.clear_cache()
    before = dict(protect._denies), dict(protect._banned)
    for _ in range(3):
        T.run("test")
    assert (dict(protect._denies), dict(protect._banned)) == before
