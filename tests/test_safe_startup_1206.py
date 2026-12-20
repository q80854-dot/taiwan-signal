"""2026-12-06 OD-D07（站主 12/06 核准「逐項確認必要設定與安全啟動」）：正式環境缺設定時的安全啟動行為，逐項鎖住。

原則：缺「非必要」設定（Telegram、AI 金鑰、FinMind、富果、備份信箱、心跳金鑰…）照常啟動、相關功能自行降級；
缺「必要」設定不讓服務整個起不來（否則站主連健檢頁都看不到），而是：相關功能 fail-closed＋健檢標 fail／warn。

| 設定 | 缺少時 | 測試 |
|---|---|---|
| DATABASE_URL | 健檢 fail；掃描不寫入、不推播正式訊號（test_codex_batch1_1202::test_prod_db_guard） | test_prod_missing_everything_still_starts_and_fails_closed |
| GOOGLE_CLIENT_ID／SECRET | 受保護的 API 全部擋下；健檢 fail | 同上 |
| SESSION_SECRET | 只提醒（改由 Google 用戶端密鑰衍生） | test_prod_config_warns_but_ok_items |
| ADMIN_PASSWORD（ADMIN_AUTH_REQUIRED=1 時） | 後台鎖住、登入回 503；健檢 warn | test_admin_password_missing_locks_admin |
| TELEGRAM_WEBHOOK_SECRET／BOT_TOKEN | webhook 不開放（404）；錯憑證 403 | test_webhook_closed_without_secret |
| HEARTBEAT_TOKEN | 站外監測只拿到 200／503，不回細節 | test_p2sec_1206::test_heartbeat_no_token_configured_never_matches |
| AI 金鑰 | 報告退回規則式摘要 | test_reports::test_ai_narrative_none_without_key |
"""
import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_OPTIONAL = ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "TELEGRAM_FREE_CHANNEL", "TELEGRAM_PAID_CHANNEL",
             "TELEGRAM_WEBHOOK_SECRET", "FINMIND_TOKEN", "FUGLE_API_KEY", "FINNHUB_API_KEY", "FMP_API_KEY",
             "FRED_API_KEY", "GOOGLE_API_KEY", "GEMINI_API_KEY", "GROQ_API_KEY", "ANTHROPIC_API_KEY",
             "BACKUP_SMTP_HOST", "BACKUP_SMTP_USER", "BACKUP_SMTP_PASS", "BACKUP_EMAIL_TO", "HEARTBEAT_TOKEN",
             "ADMIN_PASSWORD", "ADMIN_SESSION_SECRET", "SESSION_SECRET", "PUBLIC_BASE_URL", "PUBLIC_URL")
_REQUIRED = ("DATABASE_URL", "GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET")


def test_prod_missing_everything_still_starts_and_fails_closed(tmp_path):
    """正式環境（RENDER）什麼金鑰都沒設：程序照常啟動（/healthz 200），但受保護的資料一律拿不到、健檢判 fail。"""
    code = (
        "import sys, os, json\n"
        "sys.path.insert(0, %r)\n"
        "import config; config.SYSTEM['db_path'] = %r\n"
        "import app, health\n"
        "c = app.app.test_client()\n"
        "out = {'healthz': c.get('/healthz').status_code,\n"
        "       'settings': c.get('/api/settings').status_code,\n"
        "       'admin_jobs': c.get('/api/admin/jobs').status_code,\n"
        "       'watch': c.get('/api/my/watchlist').status_code,\n"
        "       'hb': c.get('/api/public/heartbeat').get_json(),\n"
        "       'webhook': c.post('/webhook/telegram', json={}).status_code,\n"
        "       'cfg': health._check_prod_config()}\n"
        "print('OK ' + json.dumps(out, ensure_ascii=False))\n"
        "sys.stdout.flush(); os._exit(0)\n" % (ROOT, str(tmp_path / "t.db")))
    env = {k: v for k, v in os.environ.items() if k not in _OPTIONAL + _REQUIRED + ("REQUIRE_LOGIN", "OWNER_FAIL_OPEN")}
    env.update(DB_PATH=str(tmp_path / "t.db"), DISABLE_SCHEDULER="1", RENDER="true")
    r = subprocess.run([sys.executable, "-c", code], cwd=str(tmp_path), env=env, capture_output=True, text=True,
                       timeout=180)
    line = [x for x in r.stdout.splitlines() if x.startswith("OK ")]
    assert line, r.stderr[-3000:]
    import json
    out = json.loads(line[0][3:])
    assert out["healthz"] == 200                                       # 不拒啟動：站主仍看得到程序活著
    for k in ("settings", "admin_jobs", "watch"):
        assert out[k] in (401, 403, 503), (k, out[k])                  # 受保護的資料一律拿不到（fail-closed）
    assert set(out["hb"]) == {"ok"}                                    # 沒有心跳金鑰：不回細節
    assert out["webhook"] in (403, 404)                                # 沒有 webhook 憑證：不開放
    cfg = out["cfg"]
    assert cfg["status"] == "fail" and "DATABASE_URL" in cfg["detail"] and "Google" in cfg["detail"]
    for opt in ("TELEGRAM", "FINMIND", "FUGLE", "GEMINI", "GROQ", "ANTHROPIC", "SMTP", "HEARTBEAT"):
        assert opt not in cfg["detail"].upper(), opt                   # 非必要設定不列為錯誤


def test_prod_config_warns_but_ok_items(monkeypatch):
    import health
    import state_store
    import members
    import admin_auth
    monkeypatch.setenv("RENDER", "true")
    monkeypatch.setattr(state_store, "USE_PG", True)
    monkeypatch.setattr(members, "login_misconfigured_in_prod", lambda: False)
    monkeypatch.setenv("REQUIRE_LOGIN", "1")
    monkeypatch.setattr(admin_auth, "REQUIRED", False)
    monkeypatch.delenv("SESSION_SECRET", raising=False)
    item = health._check_prod_config()
    assert item["status"] == "warn" and "SESSION_SECRET" in item["detail"]
    monkeypatch.setenv("SESSION_SECRET", "x" * 32)
    assert health._check_prod_config()["status"] == "ok"


def test_admin_password_missing_locks_admin(monkeypatch):
    import health
    import state_store
    import members
    import admin_auth
    import app as A
    monkeypatch.setenv("RENDER", "true")
    monkeypatch.setattr(state_store, "USE_PG", True)
    monkeypatch.setattr(members, "login_misconfigured_in_prod", lambda: False)
    monkeypatch.setenv("REQUIRE_LOGIN", "1")
    monkeypatch.setenv("SESSION_SECRET", "x" * 32)
    monkeypatch.setattr(admin_auth, "REQUIRED", True)
    for pw in ("", "short"):
        monkeypatch.setenv("ADMIN_PASSWORD", pw)
        item = health._check_prod_config()
        # 12/20：說明不寫環境變數英文名（password 字樣會被 protect 外洩攔截整句換掉，站主看不到原因），改寫「後台管理密碼」
        import protect
        assert item["status"] == "warn" and "後台管理密碼" in item["detail"]
        assert not protect._SENSITIVE.search(item["detail"])
        assert admin_auth.issue() is None                              # 沒有密碼就不發任何登入
        with A.app.test_request_context("/api/admin/login", method="POST", json={"password": pw}):
            r = admin_auth.login()
            assert (r[1] if isinstance(r, tuple) else r.status_code) == 503
        with A.app.test_request_context("/api/settings"):
            assert admin_auth.authed() is False and admin_auth.guard().status_code == 401


def test_webhook_closed_without_secret(monkeypatch):
    import app as A
    monkeypatch.delenv("TELEGRAM_WEBHOOK_SECRET", raising=False)
    monkeypatch.setattr(A, "TELEGRAM_BOT_TOKEN", "")
    c = A.app.test_client()
    assert c.post("/webhook/telegram", json={}).status_code == 404
    monkeypatch.setenv("TELEGRAM_WEBHOOK_SECRET", "w-secret")
    assert c.post("/webhook/telegram", json={}, headers={"X-Telegram-Bot-Api-Secret-Token": "bad"}).status_code == 403


@pytest.mark.parametrize("name", ["TELEGRAM_BOT_TOKEN", "GEMINI_API_KEY", "FINMIND_TOKEN", "HEARTBEAT_TOKEN"])
def test_optional_settings_never_fail_prod_config(monkeypatch, name):
    import health
    import state_store
    import members
    import admin_auth
    monkeypatch.setenv("RENDER", "true")
    monkeypatch.setattr(state_store, "USE_PG", True)
    monkeypatch.setattr(members, "login_misconfigured_in_prod", lambda: False)
    monkeypatch.setenv("REQUIRE_LOGIN", "1")
    monkeypatch.setenv("SESSION_SECRET", "x" * 32)
    monkeypatch.setattr(admin_auth, "REQUIRED", False)
    monkeypatch.delenv(name, raising=False)
    assert health._check_prod_config()["status"] == "ok"
