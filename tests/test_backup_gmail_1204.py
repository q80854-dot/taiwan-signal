"""2026-12-04：每月策略學習資料備份 Gmail 失敗修正。

事件：12/1 18:20 寄 Gmail 時傳送途中斷線（Server not connected，未壓縮 CSV 附件超過 Gmail 單封上限），
改送 Telegram 後就記為本月完成，沒有告知站主，之後開機也不再補寄 Gmail。
"""
from _appsrc import app_source  # app.py＋scheduled_jobs.py（2026-12-05 拆分後兩檔合讀）
import io
import smtplib
import zipfile
from datetime import datetime

import pytest

import app as app_module
import scheduled_jobs
from state_store import store

MONTH = datetime.now(app_module.TZ_TAIPEI).strftime("%Y-%m")


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    import shadow
    import config
    with store._conn() as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS notice_log (k TEXT PRIMARY KEY, ts BIGINT)")
        conn.execute("DELETE FROM notice_log WHERE k LIKE 'backup_run:%' OR k LIKE 'alert:backup%'")
        conn.execute("DELETE FROM meta WHERE key LIKE 'learning_backup%'")
    monkeypatch.setattr(shadow, "overview", lambda: {"meta": {"total": 3, "first_d": "2026-10-05", "last_d": "2026-12-03"},
                                                     "summary": {}})
    monkeypatch.setattr(shadow, "export_csv", lambda kind=None, status=None: ("id,score\n" + "1,0.5\n" * 2000, 2000))
    monkeypatch.setattr(config, "TELEGRAM_CHAT_ID", "123456")
    monkeypatch.setenv("BACKUP_SMTP_USER", "owner@example.invalid")
    monkeypatch.setenv("BACKUP_SMTP_PASS", "app-password")
    yield


def _run_with(monkeypatch, gmail_ok, tg_ok=True, **kw):
    calls = {"gmail": [], "tg": [], "alerts": []}
    import telegram_bot

    def fake_mail(data, fn, subject, body):
        calls["gmail"].append((fn, data))
        if not gmail_ok:
            app_module._backup_last_err["err"] = "SMTPServerDisconnected: Server not connected"
        return gmail_ok

    monkeypatch.setattr(scheduled_jobs, "_send_backup_email", fake_mail)
    monkeypatch.setattr(telegram_bot, "send_document",
                        lambda chat, data, fn, caption="": calls["tg"].append((chat, fn, data)) or tg_ok)
    monkeypatch.setattr(scheduled_jobs, "_alert_once", lambda key, msg, level="error", ttl_sec=0: calls["alerts"].append((key, msg, level)))
    app_module.job_learning_backup(send=True, **kw)
    return calls


def test_gmail_success_sends_zip_and_skips_telegram(monkeypatch):
    c = _run_with(monkeypatch, gmail_ok=True)
    assert len(c["gmail"]) == 1 and c["tg"] == [] and c["alerts"] == []
    fn, data = c["gmail"][0]
    assert fn.startswith("shadow_signals_") and fn.endswith(".zip")
    with zipfile.ZipFile(io.BytesIO(data)) as z:             # 附件是可解開的 zip，內含完整 CSV
        names = z.namelist()
        assert len(names) == 1 and names[0].endswith(".csv")
        assert z.read(names[0]).decode("utf-8").count("\n") == 2001
    assert store.get_meta("learning_backup_gmail_month", "") == MONTH
    assert store.get_meta("learning_backup_done_month", "") == MONTH


def test_gmail_failure_falls_back_to_telegram_and_alerts_owner(monkeypatch):
    c = _run_with(monkeypatch, gmail_ok=False)
    assert len(c["gmail"]) == 1 and len(c["tg"]) == 1
    assert c["tg"][0][0] == "123456" and c["tg"][0][1].endswith(".zip")
    assert len(c["alerts"]) == 1
    key, msg, level = c["alerts"][0]
    assert key == f"backup_gmail_failed:{MONTH}" and "Gmail" in msg and "Server not connected" in msg
    assert "已改送站主 Telegram" in msg and level == "warning"
    assert "@" not in msg                                     # 告警不帶信箱
    assert store.get_meta("learning_backup_done_month", "") == MONTH
    assert (store.get_meta("learning_backup_gmail_month", "") or "") != MONTH


def test_boot_retries_gmail_only_when_telegram_already_delivered(monkeypatch):
    """12 月的實際狀況：Telegram 已送達（done_month＝本月）、Gmail 沒寄出 → 開機補寄 Gmail，不重送 Telegram。"""
    store.set_meta("learning_backup_done_month", MONTH)
    now = datetime.now(app_module.TZ_TAIPEI)
    if not (now.day > 1 or now.hour * 60 + now.minute >= 18 * 60 + 20):
        pytest.skip("本月 1 日 18:20 前不補做")
    calls = {"gmail": 0, "tg": 0}
    import telegram_bot
    monkeypatch.setattr(scheduled_jobs, "_send_backup_email", lambda *a, **k: calls.__setitem__("gmail", calls["gmail"] + 1) or True)
    monkeypatch.setattr(telegram_bot, "send_document", lambda *a, **k: calls.__setitem__("tg", calls["tg"] + 1) or True)
    app_module.job_learning_backup_boot()
    assert calls == {"gmail": 1, "tg": 0}
    assert store.get_meta("learning_backup_gmail_month", "") == MONTH
    app_module.job_learning_backup_boot()                     # Gmail 已成功 → 之後開機不再寄
    assert calls == {"gmail": 1, "tg": 0}


def test_failed_month_does_not_resend_telegram_and_stops_after_max_tries(monkeypatch):
    first = _run_with(monkeypatch, gmail_ok=False)
    assert len(first["tg"]) == 1
    total_gmail = len(first["gmail"])
    for _ in range(5):
        c = _run_with(monkeypatch, gmail_ok=False)
        assert c["tg"] == []                                  # Telegram 本月已送達，不重送
        total_gmail += len(c["gmail"])
    assert total_gmail == app_module._BACKUP_MAX_TRIES        # 每月自動嘗試有上限
    c = _run_with(monkeypatch, gmail_ok=True, force=True)     # 站主按「立即備份」不受上限
    assert len(c["gmail"]) == 1 and c["tg"] == []


def test_oversized_zip_is_not_sent_to_gmail(monkeypatch):
    monkeypatch.setattr(scheduled_jobs, "_BACKUP_GMAIL_MAX_BYTES", 10)
    c = _run_with(monkeypatch, gmail_ok=True)
    assert c["gmail"] == [] and len(c["tg"]) == 1
    assert c["alerts"] and "超過 Gmail 附件上限" in c["alerts"][0][1]


def test_overlapping_run_is_skipped_and_lock_released_after(monkeypatch):
    calls = {"gmail": 0, "inner": None}

    def mail(*a, **k):
        calls["gmail"] += 1
        if calls["inner"] is None:                                 # 寄送途中另一個觸發（排程＋開機補做重疊）
            calls["inner"] = app_module.job_learning_backup(send=True)
        return True

    monkeypatch.setattr(scheduled_jobs, "_send_backup_email", mail)
    assert app_module.job_learning_backup(send=True) == "gmail"
    assert calls == {"gmail": 1, "inner": "busy"}
    store.set_meta("learning_backup_gmail_month", "1999-01")       # 跑完已釋放鎖：之後再觸發可以執行
    store.set_meta("learning_backup_done_month", "1999-01")
    assert app_module.job_learning_backup(send=True) == "gmail" and calls["gmail"] == 2


def test_manual_backup_not_blocked_by_auto_lock_and_not_counted(monkeypatch):
    c = _run_with(monkeypatch, gmail_ok=False)                     # 自動：Gmail 失敗、Telegram 送達、計 1 次
    store.claim_notice(f"backup_run:{MONTH}", 600)                 # 自動執行鎖還在
    sent = {"gmail": 0, "tg": 0}
    import telegram_bot
    monkeypatch.setattr(scheduled_jobs, "_send_backup_email", lambda *a, **k: sent.__setitem__("gmail", sent["gmail"] + 1) or True)
    monkeypatch.setattr(telegram_bot, "send_document", lambda *a, **k: sent.__setitem__("tg", sent["tg"] + 1) or True)
    assert app_module.job_learning_backup(send=True, force=True) == "gmail"
    assert sent == {"gmail": 1, "tg": 0}
    assert store.get_meta(f"learning_backup_tries:{MONTH}", "") == "1"   # 手動不計入自動嘗試次數
    assert len(c["tg"]) == 1


def test_state_read_error_does_not_send(monkeypatch):
    calls = {"gmail": 0}
    monkeypatch.setattr(scheduled_jobs, "_send_backup_email", lambda *a, **k: calls.__setitem__("gmail", calls["gmail"] + 1) or True)
    monkeypatch.setattr(store, "read_meta", lambda k: ("error", None))
    assert app_module.job_learning_backup(send=True) == "state_error" and calls["gmail"] == 0


def test_quit_error_after_accepted_mail_counts_as_sent(monkeypatch):
    class FakeSMTP:
        def __init__(self, *a, **k):
            pass

        def login(self, u, p):
            pass

        def send_message(self, msg):
            pass

        def quit(self):
            raise smtplib.SMTPServerDisconnected("Server not connected")

        def close(self):
            pass

    monkeypatch.setattr(smtplib, "SMTP_SSL", FakeSMTP)
    assert app_module._send_backup_email(b"PK", "a.zip", "s", "b") is True


def test_shared_cache_does_not_keep_failed_index_history(monkeypatch):
    import data_fetcher
    calls = []
    monkeypatch.setattr(data_fetcher, "twse_index_history", lambda m: calls.append(m) or [])
    monkeypatch.setattr(data_fetcher, "twse_market_value", lambda n: {})
    c = app_module.app.test_client()
    assert c.get("/api/index/history?months=14").get_json()["ok"] is False
    c.get("/api/index/history?months=14")
    assert len(calls) == 2                                          # 抓不到的結果不共用 2 分鐘


def test_both_channels_fail_alerts_error(monkeypatch):
    c = _run_with(monkeypatch, gmail_ok=False, tg_ok=False)
    assert c["alerts"] and c["alerts"][0][2] == "error" and "尚無異地備份" in c["alerts"][0][1]
    assert (store.get_meta("learning_backup_done_month", "") or "") != MONTH


def test_smtp_verifies_certificate_and_hides_addresses_in_errors(monkeypatch):
    seen = {}

    class FakeSMTP:
        def __init__(self, host, port, timeout=None, context=None):
            seen.update(host=host, port=port, timeout=timeout, context=context)

        def quit(self):
            pass

        def login(self, u, p):
            pass

        def send_message(self, msg):
            seen["ctype"] = [p.get_content_type() for p in msg.iter_attachments()]
            raise smtplib.SMTPRecipientsRefused({"owner@example.invalid": (550, b"no")})

    monkeypatch.setattr(smtplib, "SMTP_SSL", FakeSMTP)
    ok = app_module._send_backup_email(b"PK", "a.zip", "s", "b")
    assert ok is False
    assert seen["context"] is not None and seen["context"].verify_mode != 0 and seen["timeout"] == 120
    assert seen["ctype"] == ["application/zip"]
    assert "@" not in app_module._backup_last_err["err"] and "SMTPRecipientsRefused" in app_module._backup_last_err["err"]
    monkeypatch.setenv("BACKUP_SMTP_PORT", "owner@example.invalid")          # 設定填錯也不把信箱寫進錯誤摘要
    assert app_module._send_backup_email(b"PK", "a.zip", "s", "b") is False
    assert "@" not in app_module._backup_last_err["err"]


def test_manual_backup_endpoint_forces(monkeypatch):
    import ast
    import pathlib
    src = app_source()
    fn = next(n for n in ast.walk(ast.parse(src)) if isinstance(n, ast.FunctionDef) and n.name == "api_learning_backup_now")
    seg = ast.get_source_segment(src, fn)
    assert "job_learning_backup(send=True, force=True)" in seg and '"result": res' in seg   # 回報實際結果
