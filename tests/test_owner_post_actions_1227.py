"""12/27 站主的「會做事」端點一律用 POST，並留在站主操作紀錄。"""
import inspect
import re
import time
import uuid

import pytest

import app as app_module
import members
import owner_audit
import protect

H = {"X-TS": "1"}
ACTS = {"/api/learning/train": "learning_train", "/api/learning/compete": "learning_compete",
        "/api/learning/backup": "learning_backup", "/api/admin/health_watch": "health_watch_run"}


@pytest.fixture()
def owner(monkeypatch):
    import learning_model
    import shadow
    monkeypatch.setattr(members, "enabled", lambda: True)
    for d in (protect._rate, protect._denies, protect._banned):
        d.clear()
    monkeypatch.setattr(learning_model, "train_and_eval", lambda: {"ok": True, "n": 1})
    monkeypatch.setattr(learning_model, "run_competition", lambda: {"ok": True})
    monkeypatch.setattr(shadow, "overview", lambda: {})
    monkeypatch.setattr(app_module, "job_learning_backup", lambda **k: "none")
    monkeypatch.setattr(app_module, "job_health_watch", lambda: {"verdict": "ok"})
    c, sub = app_module.app.test_client(), "u-" + uuid.uuid4().hex[:8]
    members.upsert_member(sub, "owner-default@example.test", "u")
    c.set_cookie(members.COOKIE, members.sign({"sub": sub, "exp": int(time.time()) + 3600}))
    return c


@pytest.mark.parametrize("path", sorted(ACTS))
def test_action_is_recorded(owner, monkeypatch, path):
    got = []
    monkeypatch.setattr(owner_audit, "write", lambda a, *r, **k: got.append(a) or True)
    assert owner.post(path, headers=H).status_code == 200
    assert got == [ACTS[path]] and ACTS[path] in owner_audit.NAMES


def test_status_page_only_reads(owner, monkeypatch):
    monkeypatch.setattr(app_module, "job_health_watch", lambda: pytest.fail("只讀端點不該執行"))
    assert owner.get("/api/admin/health_watch?run=1", headers=H).get_json()["ran"] is False


def test_no_other_get_asks_for_the_action_header():
    """只有「會做事」的端點才檢查 X-TS；GET 端點裡出現這個檢查，代表它應該改成 POST。"""
    bad = []
    for r in app_module.app.url_map.iter_rules():
        if r.methods & {"POST", "PUT", "DELETE"} or not r.rule.startswith("/api/"):
            continue
        fn = inspect.unwrap(app_module.app.view_functions[r.endpoint])
        if re.search(r'headers\.get\("X-TS"\)', inspect.getsource(fn)):
            bad.append(r.rule)
    assert bad == ["/api/stock_report/<code>"]      # 會員共用的報告端點（?build=1 產生、結果共用快取），不是站主動作
