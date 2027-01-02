"""2026-11-29 資料源備援總檢查 A 類（只補監測、告警、顯示，不動訊號）回歸測試。"""
from _appsrc import app_source  # app.py＋scheduled_jobs.py（2026-12-05 拆分後兩檔合讀）
import types
from datetime import datetime

import pytest


# ── A3：Telegram 發送失敗要釋放去重登記，之後同內容重送才不會被當成「已送過」 ──
def test_telegram_failed_send_does_not_block_retry(monkeypatch):
    import telegram_bot as tb
    monkeypatch.setattr(tb, "TELEGRAM_BOT_TOKEN", "t0ken")
    monkeypatch.setattr(tb.time, "sleep", lambda s: None)
    calls = []

    def post(url, json=None, timeout=None):
        calls.append(json["text"])
        return types.SimpleNamespace(status_code=400 if len(calls) == 1 else 200, text="bad", json=lambda: {})
    monkeypatch.setattr(tb.requests, "post", post)
    txt = f"重送測試 {datetime.now().isoformat()}"
    assert tb.send_message("123", txt) is False          # 第一次 400 失敗
    assert tb.send_message("123", txt) is True           # 10 分鐘內重送：真的送出，而不是被略過
    assert len(calls) == 2
    assert tb.send_message("123", txt) is True           # 成功後再送同內容：才被去重略過
    assert len(calls) == 2


# ── A2：盤中安全網連續抓不到現價要告警（當天一次） ──
def test_intraday_blind_alerts_once(monkeypatch):
    import telegram_bot as tb
    from scanner import TWScanEngine
    sent = []
    monkeypatch.setattr(tb, "send_alert", lambda m, lvl="info": sent.append(m))
    eng = TWScanEngine()
    day = f"blind-{datetime.now().isoformat()}"
    for _ in range(TWScanEngine._BLIND_ALL_N - 1):
        eng._intraday_blind_track(day, ["2330.TW"], {})
    assert sent == []
    eng._intraday_blind_track(day, ["2330.TW"], {})
    assert len(sent) == 1 and "抓不到任何即時報價" in sent[0]
    for _ in range(5):
        eng._intraday_blind_track(day, ["2330.TW"], {})
    assert len(sent) == 1                                  # 當天不重複洗版
    eng._intraday_blind_track(day, ["2330.TW"], {"2330.TW": 1000.0})
    assert eng._blind["all"] == 0                          # 恢復後歸零


def test_intraday_partial_blind_alerts(monkeypatch):
    import telegram_bot as tb
    from scanner import TWScanEngine
    sent = []
    monkeypatch.setattr(tb, "send_alert", lambda m, lvl="info": sent.append(m))
    eng = TWScanEngine()
    day = f"pblind-{datetime.now().isoformat()}"
    for _ in range(TWScanEngine._BLIND_TICKER_N):
        eng._intraday_blind_track(day, ["2330.TW", "6488.TWO"], {"2330.TW": 1000.0})
    assert len(sent) == 1 and "6488.TWO" in sent[0] and "2330.TW" not in sent[0]


# ── A1：Yahoo 連線類錯誤要進來源健康監測；個股無資料不算 Yahoo 掛掉 ──
def test_yahoo_recorded_in_source_health(monkeypatch):
    import data_fetcher as df
    import source_health as sh
    got = []
    monkeypatch.setattr(sh, "record", lambda url, ok, ms, code=None, err=None, hint=None: got.append((url, ok)))
    monkeypatch.setattr(df, "YFINANCE_OK", True)
    monkeypatch.setattr(df, "yahoo_circuit_open", lambda: False)

    class T:
        def __init__(self, sym): self.sym = sym
        def history(self, **k):
            raise RuntimeError("Read timed out" if self.sym == "DOWN" else "possibly delisted")
    monkeypatch.setattr(df, "yf", types.SimpleNamespace(Ticker=T))
    for sym in ("DOWN", "GONE"):
        with pytest.raises(RuntimeError):
            df._yf_history(sym, period="5d")
    assert [ok for _, ok in got] == [False, True]
    assert all("yahoo" in u for u, _ in got)


# ── A4：Telegram 送不出去時，警告／錯誤改寄 Email；資訊等級不寄 ──
def test_alert_falls_back_to_email(monkeypatch):
    import telegram_bot as tb
    mails = []
    monkeypatch.setattr(tb, "_load_subscribers", lambda: {"admin": ["1"]})
    monkeypatch.setattr(tb, "send_message", lambda *a, **k: False)
    monkeypatch.setattr(tb, "_email_alert", lambda subj, body: mails.append(body) or True)
    tb.send_alert("資料庫連不上", "error")
    tb.send_alert("一般資訊", "info")
    assert len(mails) == 1 and mails[0].split("\n")[:2] == ["需要處理｜主機", "資料庫連不上"]      # 2027-01-02 信件也用同一份排版
    monkeypatch.setattr(tb, "send_message", lambda *a, **k: True)
    tb.send_alert("Telegram 正常時", "error")
    assert len(mails) == 1                                # Telegram 成功就不重複寄信


def test_email_alert_skipped_when_not_configured(monkeypatch):
    import telegram_bot as tb
    for k in ("BACKUP_SMTP_USER", "BACKUP_SMTP_PASS", "BACKUP_EMAIL_TO"):
        monkeypatch.delenv(k, raising=False)
    assert tb._email_alert("s", "b") is False


def test_health_telegram_uses_getme(monkeypatch):
    import health, config
    monkeypatch.setattr(config, "TELEGRAM_BOT_TOKEN", "x", raising=False)
    monkeypatch.setattr(config, "TELEGRAM_CHAT_ID", "y", raising=False)
    monkeypatch.setattr(health, "_bot_info_cached", lambda ttl=300.0: {})
    monkeypatch.setattr(health, "check_engine", health.check_engine)
    items = {i["name"]: i for i in health.check_engine()}
    assert items["Telegram 推播"]["status"] == "fail"       # 有填設定但 getMe 失敗 → 異常
    monkeypatch.setattr(health, "_bot_info_cached", lambda ttl=300.0: {"username": "ts_bot"})
    items = {i["name"]: i for i in health.check_engine()}
    assert items["Telegram 推播"]["status"] == "ok"


# ── A5：月營收一檔都沒有要升為異常；排程吞掉的例外要告警 ──
def test_health_revenue_empty_is_fail(monkeypatch):
    import health, fundamentals
    monkeypatch.setattr(fundamentals, "fetch_monthly_revenue_map", lambda *a, **k: {})
    monkeypatch.setattr(fundamentals, "fetch_valuation_map", lambda *a, **k: {})
    monkeypatch.setattr(fundamentals, "fetch_valuation_map_status", lambda *a, **k: ({}, []))   # 健檢改讀這個（UI5 第 6 輪）；不替換會嘗試連外
    monkeypatch.setattr(fundamentals, "material_news_fetch_ok", lambda: True)
    monkeypatch.setattr(fundamentals, "fetch_material_news_risk_map", lambda: {})
    items = {i["name"]: i for i in health.check_fundamentals()}
    assert items["月營收"]["status"] == "fail"


def test_swallowed_job_error_alerts(monkeypatch):
    import app as app_module
    import scheduled_jobs
    got = []
    monkeypatch.setattr(scheduled_jobs, "_alert_once", lambda k, m, lvl="error", ttl_sec=1800: got.append((k, m)))
    import reports
    monkeypatch.setattr(reports, "build_report", lambda kind: (_ for _ in ()).throw(ValueError("boom")))
    monkeypatch.setattr(__import__("scheduled_jobs"), "_tw_market_closed_today", lambda now=None: False)  # 12/05：固定為交易日
    app_module.job_premarket_report()
    assert got and got[0][0] == "joberr:job_premarket_report:ValueError"


def test_weekend_health_job_registered():
    # 2026-12-01 起健檢改為每小時、全天候（含假日），取代原本平日＋假日兩個排程
    src = app_source()
    assert 'CronTrigger(minute=17, timezone=TZ_TAIPEI), id="health_watch"' in src
    assert 'id="health_watch_weekend"' not in src


# ── A10：每月備份錯過時開機補做；已成功的月份不重複 ──
def test_backup_boot_catchup(monkeypatch):
    import app as app_module
    import scheduled_jobs
    from state_store import store
    calls = []
    monkeypatch.setattr(scheduled_jobs, "job_learning_backup", lambda send=True: calls.append(send))
    month = datetime.now(app_module.TZ_TAIPEI).strftime("%Y-%m")
    store.set_meta("learning_backup_done_month", "1999-01")
    app_module.job_learning_backup_boot()
    store.set_meta("learning_backup_done_month", month)
    app_module.job_learning_backup_boot()
    now = datetime.now(app_module.TZ_TAIPEI)
    due = now.day > 1 or (now.hour * 60 + now.minute) >= 18 * 60 + 20
    assert calls == ([True, False] if due else [False, False])
