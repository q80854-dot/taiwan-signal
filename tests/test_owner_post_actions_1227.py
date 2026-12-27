"""12/27 站主的「會做事」端點一律用 POST，並留在站主操作紀錄。"""
import inspect
import json
import os
import re
import subprocess
import time
import uuid

import pytest

import app as app_module
import members
import owner_audit
import protect

H = {"X-TS": "1"}
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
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
    r = owner.get("/api/admin/health_watch", headers=H)
    assert r.status_code == 200 and r.get_json()["ran"] is False


def test_page_opened_before_update_is_told_to_reload(owner, monkeypatch):
    monkeypatch.setattr(app_module, "job_health_watch", lambda: pytest.fail("只讀端點不該執行"))
    r = owner.get("/api/admin/health_watch?run=1", headers=H)              # 不是 JSON：那一版頁面會顯示「健檢執行失敗」
    assert r.status_code == 409 and r.get_json(silent=True) is None and "重新整理" in r.get_data(as_text=True)
    for path in ("/api/learning/train", "/api/learning/compete", "/api/learning/backup"):
        r = owner.get(path, headers=H)
        assert r.status_code == 405 and "重新整理" in r.get_json()["error"] and "POST" in r.headers["Allow"], path


def _js(name, end):
    s = open(os.path.join(ROOT, "templates", "dashboard", name[0]), encoding="utf-8").read()
    i = s.index(name[1])
    return s[i:s.index(end, i) + len(end)]


@pytest.mark.parametrize("status,body,want", [
    (200, {"ran": True, "result": {"verdict": "ok", "fails": 0}}, "健檢告警"),
    (200, {"ran": False}, "沒有執行完成"), (200, {"ran": True, "result": {"ok": False, "error": "x"}}, "沒有執行完成"),
    (500, {"error": "健檢沒有完成"}, "沒有執行完成"), (405, None, "重新整理"), (502, None, "沒有執行完成")])
def test_health_button_never_looks_done_when_it_is_not(status, body, want):
    out = _run(_js(("40-diagnostics.js", "async function opsHealthWatch("), "\n}\n") + "opsHealthWatch(null)", status, body)
    assert want in out and (want == "健檢告警" or "未達告警條件" not in out)


@pytest.mark.parametrize("status,body,want", [
    (405, None, "重新整理"), (405, {"error": "x"}, "重新整理"), (502, None, "502"), (500, {"error": "計算失敗"}, "計算失敗"), (200, {"ok": True}, "計算中")])
def test_learning_buttons_explain_failures(status, body, want):
    out = _run(_js(("39-learning-positions.js", "async function lmCall("), "\n}\n") + "lmCall('/x',1)", status, body)
    assert want in out and "Unexpected" not in out


def _run(code, status, body):
    """用 node 執行前端函式：fetch 換成固定回應（body 是 None＝不是 JSON 的錯誤頁），回傳畫面文字。"""
    js = ("const el={innerHTML:'',textContent:''};globalThis.document={getElementById:()=>el};const escH=x=>String(x),esc2=escH;"
          "globalThis.fetch=async()=>new Response(" + json.dumps("<html>x" if body is None else json.dumps(body)) + ",{status:" + str(status) + "});"
          + code + ".then(()=>console.log(el.innerHTML+el.textContent));")
    return subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=20, check=True).stdout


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
