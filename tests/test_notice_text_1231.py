"""通知外觀（2026-12-31）：送出前統一去掉表情符號與長分隔線；文字、數字、標籤不變。"""
import re

import pytest

import delivery
import telegram_bot as tb

EMOJI = re.compile("[\U0001F000-\U0001FAFF\u2607-\u2775\u23E9-\u23FF\uFE0F]")


class _R:
    status_code = 200
    text = ""

    def json(self):
        return {"ok": True, "result": {"message_id": 1}}


@pytest.mark.parametrize("raw,want", [
    ("🚨 <b>系統通知</b>\n資料庫無法連線", "<b>系統警報</b>\n資料庫無法連線"),
    ("⚠️ 系統通知\n第二行", "系統通知\n第二行"),
    ("ℹ️ <b>系統通知</b>\n已恢復", "<b>系統通知</b>\n已恢復"),
    ("🇹🇼 <b>加權指數（昨收）</b>\n▲1.20%\n━━━━━━━━━━\n📈 做多 3｜📉 做空 0", "<b>加權指數（昨收）</b>\n▲1.20%\n\n做多 3｜做空 0"),
    ("  1. A 級 <b>測試股A（1001）</b> 📈 86分\n     進場區 10~11", "  1. A 級 <b>測試股A（1001）</b> 86分\n     進場區 10~11"),
    ("週線多頭✓ ・ 量1.2x", "週線多頭　量1.2x"),
    ("★ 不動，→ 與 ▲▼ 也不動 -1.5%", "★ 不動，→ 與 ▲▼ 也不動 -1.5%"),
])
def test_plain(raw, want):
    assert tb.plain(raw) == want


def test_never_sends_an_empty_message():
    assert tb.plain("🔔") == "🔔" and tb.plain("") == "" and tb.plain(None) == ""


def test_both_send_paths_use_it(monkeypatch):
    sent = []
    monkeypatch.setattr(tb, "TELEGRAM_BOT_TOKEN", "t")
    monkeypatch.setattr("requests.post", lambda url, json=None, **k: sent.append(json["text"]) or _R())
    assert tb._send_with_retry("1", "🚨 停止 100 股", "HTML", 1)
    delivery.send_once("1", "✅ 成交 46.2 元")
    assert sent == ["停止 100 股", "成交 46.2 元"]


def test_signal_card_reads_without_symbols():
    sig = {"ticker": "1001.TW", "code": "1001", "name": "測試股A", "direction": "buy", "grade": "A", "score": 88, "current_price": 50,
           "entry_zone_low": 49, "entry_zone_high": 50, "stop_loss": 47, "tp1": 55, "tp2": 58, "tp3": 60, "conditions_met": ["量增"], "conditions_fail": ["外資賣超"]}
    raw = tb.format_signal_full(sig)
    out = tb.plain(raw)
    assert not EMOJI.search(out) and "━" not in out
    for w in ("A級", "測試股A", "做多", "規則停損", "符合：量增", "未符合：外資賣超", "47"):
        assert w in out, w
