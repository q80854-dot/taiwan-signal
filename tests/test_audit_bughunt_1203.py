"""2026-12-03 全面抓錯稽核（五大面向以外）回歸測試：
財報密集期用台北日期、程式關閉時掃描整次中止、金鑰不進網址與日誌、通知不顯示 None。
都不改選股門檻與評分（config_hash 不變）。"""
import inspect
import logging
import os
from datetime import datetime
from zoneinfo import ZoneInfo

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_earnings_season_uses_taipei_date():
    import config
    tpe = datetime(2026, 10, 31, 6, 0, tzinfo=ZoneInfo("Asia/Taipei"))      # 主機 UTC 仍是 10/30 22:00
    assert config.is_earnings_season(tpe)["in_season"] is True
    src = inspect.getsource(config.is_earnings_season)
    assert 'ZoneInfo("Asia/Taipei")' in src and "datetime.now()" not in src


def test_scan_aborts_on_interpreter_shutdown():
    import scanner
    src = inspect.getsource(scanner.TWScanEngine._run_daily_scan_impl)
    i = src.index('"interpreter shutdown" in str(e)')
    assert "raise" in src[i:i + 300]


def test_gemini_key_sent_in_header_not_url():
    import llm
    src = inspect.getsource(llm)
    assert 'params={"key"' not in src and '"x-goog-api-key"' in src


def test_telegram_token_redacted_in_logs(monkeypatch):
    import telegram_bot as tb
    monkeypatch.setattr(tb, "TELEGRAM_BOT_TOKEN", "123:SECRETTOKEN")
    rec = logging.LogRecord("telegram_bot", logging.ERROR, __file__, 1,
                            "send_message: %s", ("https://api.telegram.org/bot123:SECRETTOKEN/sendMessage",), None)
    assert tb._TokenRedact().filter(rec)
    assert "SECRETTOKEN" not in rec.getMessage() and "***" in rec.getMessage()


def test_signal_event_hides_missing_sl_pct():
    src = open(os.path.join(ROOT, "scanner.py"), encoding="utf-8").read()
    assert "（{sig.get('sl_pct')}%）" not in src


def test_frontend_small_fixes():
    html = open(os.path.join(ROOT, "templates", "dashboard.html"), encoding="utf-8").read()
    assert "${v5E(m.r?m.r.name:m.c)} <span" not in html                    # 沒有名稱時不顯示「2330 2330」
    i = html.index("async function _x6GetOnce")
    assert "if(!r.ok)" in html[i:i + 500]                                   # 錯誤回應不進快取
    assert '<span class="s8-c">${(byD[d]||[]).length}</span></button>' not in html   # 0 筆不顯示徽章
