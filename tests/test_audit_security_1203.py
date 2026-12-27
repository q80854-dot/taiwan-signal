"""2026-12-03 五大面向稽核（資安）回歸測試：
Telegram /fill 只有站主／管理員能寫；webhook 只能指回本站；會寫資料或發告警的 GET 要求 X-TS；
AI 財報整理只接受真實代號且有產生上限；前端行內 onclick 與外部連結有防護；首頁錯誤不外洩例外字串。"""
from _appsrc import app_source  # app.py＋scheduled_jobs.py（2026-12-05 拆分後兩檔合讀）
import inspect
import os
import re
import time
import uuid

import pytest

import members
import app as app_module

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


# ── Telegram /fill ──
def test_fill_rejects_non_admin(monkeypatch):
    import telegram_bot as tb
    monkeypatch.setattr(tb, "_load_subscribers", lambda: {"admin": ["111"], "free": ["222"], "paid": []})
    wrote = []
    import state_store
    monkeypatch.setattr(state_store.store, "record_actual_fill", lambda i, p: wrote.append((i, p)) or True)
    monkeypatch.setattr(state_store.store, "get_pending_signals",
                        lambda: [{"id": 1, "code": "2330", "ticker": "2330.TW", "entry_price": 100, "direction": "buy"}])
    out = tb.handle_update({"message": {"chat": {"id": 222}, "text": "/fill 2330 101"}})
    assert "站主" in out and not wrote


def test_fill_admin_exact_code_and_finite_price(monkeypatch):
    import telegram_bot as tb
    monkeypatch.setattr(tb, "_load_subscribers", lambda: {"admin": ["111"], "free": [], "paid": []})
    wrote = []
    import state_store
    monkeypatch.setattr(state_store.store, "record_actual_fill", lambda i, p: wrote.append((i, p)) or True)
    monkeypatch.setattr(state_store.store, "get_pending_signals",
                        lambda: [{"id": 7, "code": "23301", "ticker": "23301.TW", "entry_price": 50, "direction": "buy"}])
    assert "找不到" in tb.handle_update({"message": {"chat": {"id": 111, "type": "private"}, "from": {"id": 111}, "text": "/fill 2330 101"}})   # 不再用前綴比對
    assert "合理" in tb.handle_update({"message": {"chat": {"id": 111, "type": "private"}, "from": {"id": 111}, "text": "/fill 23301 nan"}})
    assert "合理" in tb.handle_update({"message": {"chat": {"id": 111, "type": "private"}, "from": {"id": 111}, "text": "/fill 23301 inf"}})
    assert "已記錄" in tb.handle_update({"message": {"chat": {"id": 111, "type": "private"}, "from": {"id": 111}, "text": "/fill 23301 51"}})
    assert wrote == [(7, 51.0)]


# ── webhook 只能指回本站 ──
def test_webhook_set_only_own_host(monkeypatch):
    monkeypatch.setenv("WEBHOOK_ADMIN_SECRET", "s3cret")
    monkeypatch.setenv("RENDER_EXTERNAL_URL", "https://my-site.onrender.com")
    monkeypatch.setattr(app_module, "_webhook_url_ok", lambda u: True)
    import telegram_bot as tb
    called = []
    monkeypatch.setattr(tb, "set_webhook", lambda url, secret_token=None: called.append(url) or True)
    c = app_module.app.test_client()
    r = c.post("/api/webhook/set", json={"url": "https://evil.example.com"}, headers={"X-Admin-Token": "s3cret"})
    assert r.status_code == 400 and not called
    r = c.post("/api/webhook/set", json={"url": "https://my-site.onrender.com"}, headers={"X-Admin-Token": "s3cret"})
    assert r.status_code == 200 and called


# ── 會寫入／發告警的站主動作要求 X-TS（12/27 起一律是 POST） ──
@pytest.fixture()
def owner(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "cid.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "secret-for-test")
    members._ready["ok"] = False
    app_module.app.config["TESTING"] = True
    app_module._RATE.clear()
    c = app_module.app.test_client()
    sub = "u-" + uuid.uuid4().hex[:8]
    members.upsert_member(sub, "owner-default@example.test", "u")
    c.set_cookie(members.COOKIE, members.sign({"sub": sub, "exp": int(time.time()) + 3600}))
    return c


@pytest.mark.parametrize("path", ["/api/learning/train", "/api/learning/backup", "/api/learning/compete",
                                  "/api/admin/health_watch"])
def test_side_effect_action_requires_header(owner, monkeypatch, path):
    import learning_model
    monkeypatch.setattr(learning_model, "train_and_eval", lambda: pytest.fail("不該執行"))
    monkeypatch.setattr(learning_model, "run_competition", lambda: pytest.fail("不該執行"))
    monkeypatch.setattr(app_module, "job_learning_backup", lambda send=False: pytest.fail("不該執行"))
    monkeypatch.setattr(app_module, "job_health_watch", lambda: pytest.fail("不該執行"))
    assert owner.post(path).status_code == 403
    r = owner.get(path + "?run=1", headers={"X-TS": "1"})      # 開網址不會執行
    assert r.status_code == (409 if path.endswith("health_watch") else 405)


def test_frontend_sends_header_for_side_effect_calls():
    html = open(os.path.join(ROOT, "templates", "dashboard.html"), encoding="utf-8").read()
    i = html.index("async function lmCall(url,post)")
    assert "'X-TS':'1'" in html[i:i + 400]
    assert "fetch('/api/admin/health_watch',{method:'POST',cache:'no-store',headers:{'X-TS':'1'}})" in html


# ── AI 財報整理產生上限 ──
def test_report_build_quota(monkeypatch):
    app_module._RPT_BUILDS.clear()
    with app_module.app.test_request_context("/", environ_base={"REMOTE_ADDR": "9.9.9.9"}):
        ok = [app_module._report_build_quota(per_ip=3, total=100) for _ in range(5)]
    assert ok == [True, True, True, False, False]
    app_module._RPT_BUILDS.clear()


def test_report_quota_member_daily_and_owner_exempt_from_global(monkeypatch):
    """2026-12-03：會員每天 15 份上限；全站上限不擋站主（會員用量不會把站主擋在外面）。"""
    app_module._RPT_BUILDS.clear()
    monkeypatch.setattr(app_module.members, "current_member", lambda: {"sub": "m-day"})
    monkeypatch.setattr(app_module, "_viewer_is_owner", lambda: False)
    with app_module.app.test_request_context("/", environ_base={"REMOTE_ADDR": "8.8.8.8"}):
        ok = [app_module._report_build_quota(per_ip=99, total=999, per_member=99, per_member_day=4) for _ in range(6)]
    assert ok == [True] * 4 + [False] * 2
    app_module._RPT_BUILDS.clear()
    app_module._RPT_BUILDS["ip:1.1.1.1"] = [__import__("time").time()] * 60          # 全站已滿
    monkeypatch.setattr(app_module, "_viewer_is_owner", lambda: True)
    with app_module.app.test_request_context("/", environ_base={"REMOTE_ADDR": "7.7.7.7"}):
        assert app_module._report_build_quota() is True
    monkeypatch.setattr(app_module, "_viewer_is_owner", lambda: False)
    with app_module.app.test_request_context("/", environ_base={"REMOTE_ADDR": "6.6.6.6"}):
        assert app_module._report_build_quota() is False
    app_module._RPT_BUILDS.clear()


# ── 前端：行內 onclick 與外部連結 ──
def test_frontend_onclick_codes_and_links_are_sanitized():
    html = open(os.path.join(ROOT, "templates", "dashboard.html"), encoding="utf-8").read()
    raw = re.findall(r"onclick=\"(?:goToInstrument|wlxRow|mwRemove|myAlertDel|qcRun|memberSuspend|memberLogout)\('\$\{(?!jsA\()", html)
    assert not raw
    assert not re.findall(r'href="\$\{(?:escH|fmE|v5E)\((?!safeU\()', html)
    i = html.index("const jsA=")
    assert i < html.index("goToInstrument('${jsA(")       # 先定義再使用


def test_index_error_page_does_not_leak_exception():
    src = app_source()
    i = src.index('logger.error(f"Dashboard error: {e}")')
    assert "{e}" not in src[i + 40:i + 600]


def test_side_effect_action_with_header_runs(owner, monkeypatch):
    ran = []
    monkeypatch.setattr(app_module, "job_health_watch", lambda: ran.append(1) or {"ok": True})
    r = owner.post("/api/admin/health_watch", headers={"X-TS": "1"})
    assert r.status_code == 200 and ran                  # 證明上面的 403 來自標頭檢查，不是權限
