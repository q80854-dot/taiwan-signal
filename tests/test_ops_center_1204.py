"""2026-12-04 站主維運中心第一階段：只給站主、8 張卡片、一張壞掉不影響其他張、不打外部來源、備份驗證結果會被記下。"""
import os
import time
import uuid

import pytest

import members
import app as app_module
import ops_center

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KEYS = ["site", "research", "db", "security", "model", "data", "tests", "deploy"]
STATES = {"ok", "warn", "fail", "part", "na", "unk"}


def _client(monkeypatch, email):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "cid.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "secret-for-test")
    members._ready["ok"] = False
    app_module.app.config["TESTING"] = True
    app_module._RATE.clear()
    c = app_module.app.test_client()
    sub = "u-" + uuid.uuid4().hex[:8]
    members.upsert_member(sub, email, "u")
    c.set_cookie(members.COOKIE, members.sign({"sub": sub, "exp": int(time.time()) + 3600}))
    return c


@pytest.fixture()
def owner(monkeypatch):
    return _client(monkeypatch, "q80855@gmail.com")


@pytest.fixture()
def member(monkeypatch):
    return _client(monkeypatch, "member-" + uuid.uuid4().hex[:6] + "@example.com")


def test_member_cannot_read_ops(member):
    r = member.get("/api/admin/ops")
    assert r.status_code in (401, 403)
    assert b"cards" not in r.data


def test_owner_gets_eight_cards(owner):
    r = owner.get("/api/admin/ops")
    assert r.status_code == 200
    assert r.headers.get("Cache-Control") == "no-store"
    j = r.get_json()
    assert [c["key"] for c in j["cards"]] == KEYS
    for c in j["cards"]:
        assert c["state"] in STATES and c["title"] and isinstance(c["facts"], list)
        for f in c["facts"]:
            assert len(f) == 2 and isinstance(f[1], str) and f[1] != "None"   # 缺值顯示「—」，不顯示 None
    assert sum(j["counts"].values()) == 8
    # 尚未接上的功能照實標示，不假裝正常
    by = {c["key"]: c for c in j["cards"]}
    assert by["tests"]["state"] == "na" and by["deploy"]["state"] == "part" and by["model"]["state"] == "part"


def test_one_broken_card_does_not_break_others(monkeypatch):
    def boom(ctx):
        raise RuntimeError("db down")
    monkeypatch.setattr(ops_center, "CARDS", [boom if fn is ops_center.card_db else fn for fn in ops_center.CARDS])
    monkeypatch.setitem(ops_center._TITLES, "boom", ("db", "資料庫", "容量、連線及備份"))
    j = ops_center.build({})
    by = {c["key"]: c for c in j["cards"]}
    assert len(j["cards"]) == 8 and by["db"]["state"] == "unk" and "讀不到" in by["db"]["note"]
    assert by["tests"]["state"] == "na"


def test_ops_makes_no_outbound_requests(owner, monkeypatch):
    import requests
    calls = []
    monkeypatch.setattr(requests.Session, "request", lambda *a, **k: calls.append(a) or pytest.fail("不該對外連線"))
    monkeypatch.setattr(requests, "get", lambda *a, **k: calls.append(a) or pytest.fail("不該對外連線"))
    assert owner.get("/api/admin/ops").status_code == 200
    assert not calls


def test_heartbeat_problem_marks_site_fail():
    c = ops_center.card_site({"heartbeat": {"problems": ["finalize_missing"]}, "state_p95_ms": 100})
    assert c["state"] == "fail" and "08:20" in c["note"]
    c = ops_center.card_site({"heartbeat": {"problems": []}, "state_p95_ms": ops_center.STATE_P95_WARN_MS + 1})
    assert c["state"] == "warn"
    c = ops_center.card_site({"heartbeat": {"problems": []}, "state_p95_ms": None})
    assert c["state"] == "ok" and ["首頁資料回應（最近 p95）", "—"] in c["facts"]


def test_backup_verify_result_is_recorded(owner, monkeypatch):
    import shadow
    from state_store import store
    monkeypatch.setattr(shadow, "verify_backup", lambda: {"ok": True, "match": False, "rows_db": 10, "rows_csv": 10,
                                                          "rows_restored": 9, "columns": 3, "size_bytes": 100})
    assert owner.get("/api/admin/backup/verify").status_code == 200
    rec = store.get_meta(ops_center.BACKUP_VERIFY_KEY)
    assert rec["match"] is False and rec["rows_restored"] == 9
    c = ops_center.card_db({})
    assert c["state"] == "fail" and "不一致" in c["note"]


def test_admin_fail_summary_counts_without_ips(monkeypatch):
    import admin_auth
    monkeypatch.setattr(admin_auth, "_fails", {"1.1.1.1": [time.time()] * admin_auth.PER_IP_MAX, "2.2.2.2": [time.time()]})
    monkeypatch.setattr(admin_auth, "_gfails", [time.time()] * 6 + [time.time() - admin_auth.WINDOW - 5])
    s = admin_auth.fail_summary()
    assert s == {"recent": 6, "locked": 1, "window_min": admin_auth.WINDOW // 60}


def test_frontend_panel_escapes_and_loads_on_diag():
    html = open(os.path.join(ROOT, "templates", "dashboard.html"), encoding="utf-8").read()
    assert "if(id==='diag'){fetchOps();" in html
    i = html.index("async function fetchOps(){")
    body = html[i:i + 2000]
    assert "fetch('/api/admin/ops'" in body
    assert "escH(f[0])" in body and "escH(f[1])" in body and "escH(k.note)" in body and "escH(k.title" in body


def test_llm_chain_shows_fallback_without_keys(monkeypatch):
    for k in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "ANTHROPIC_API_KEY", "GROQ_API_KEY", "LLM_PROVIDER"):
        monkeypatch.delenv(k, raising=False)
    assert ops_center._llm_chain() == "未設定（使用規則式摘要）"
    monkeypatch.setenv("GEMINI_API_KEY", "x")
    assert ops_center._llm_chain() == "Gemini（失敗時改用規則式摘要）"
    monkeypatch.setenv("ANTHROPIC_API_KEY", "y")
    assert ops_center._llm_chain() == "Gemini → Claude → 規則式摘要"
    import llm
    assert "x" not in str(llm.configured_providers()) and "y" not in str(llm.configured_providers())
