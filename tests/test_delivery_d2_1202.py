"""2026-12-02 Codex 實作規劃 D2：正式訊號推播改走投遞帳本。"""
import pytest

import delivery
import telegram_bot as tb
from state_store import store


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    delivery.ensure_table()
    with store._conn() as conn:
        conn.execute("DELETE FROM notification_deliveries")
    monkeypatch.setattr(delivery, "resolve_signal_recipients",
                        lambda: [{"recipient_key": "111", "roles": ["admin", "owner"]},
                                 {"recipient_key": "@free", "roles": ["free_channel"]}])
    monkeypatch.setattr(tb, "format_signal_paid", lambda sig, private=True: f"訊號 {sig['ticker']}")
    yield
    with store._conn() as conn:
        conn.execute("DELETE FROM notification_deliveries")


SIG = {"ticker": "2330.TW", "direction": "buy", "name": "台積電", "score": 80}


def test_push_with_occurrence_sends_once_per_recipient(monkeypatch):
    calls = []
    monkeypatch.setattr(delivery, "send_once", lambda chat, text, pm="HTML": calls.append(chat) or {"result": "accepted"})
    r1 = tb.push_signal(SIG, occurrence="2026-12-03:final")
    r2 = tb.push_signal(SIG, occurrence="2026-12-03:final")            # 部署重疊／重跑
    assert r1["any_ok"] and r1["owner_ok"] and r1["ledger"] and calls == ["111", "@free"]
    assert r2["any_ok"] and calls == ["111", "@free"]
    tb.push_signal(SIG, occurrence="2026-12-04:final")                 # 下一個場次照送
    assert len(calls) == 4


def test_unknown_reported_and_not_resent(monkeypatch):
    calls = []
    monkeypatch.setattr(delivery, "send_once",
                        lambda chat, text, pm="HTML": calls.append(chat) or {"result": "unknown" if chat == "111" else "accepted"})
    r = tb.push_signal(SIG, occurrence="o")
    assert r["unknown"] == 1 and r["owner_ok"] is False and r["any_ok"] is True
    tb.push_signal(SIG, occurrence="o")
    assert calls.count("111") == 1


def test_ledger_failure_is_fail_closed(monkeypatch):
    sent = []
    monkeypatch.setattr(delivery, "deliver", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("db down")))
    monkeypatch.setattr(tb, "send_message", lambda *a, **k: sent.append(a) or True)
    r = tb.push_signal(SIG, occurrence="o")
    assert r["any_ok"] is False and "ledger_error" in r and sent == []


def test_occurrence_keys():
    from scanner import TWScanEngine
    eng = TWScanEngine()
    tgt = eng.target_session()
    assert eng._occurrence("0820") == f"{tgt}:final"
    assert eng._occurrence("1630") == f"{tgt}:close"
    assert eng._occurrence("2200") == f"{tgt}:2200"


def test_unknown_alert_text():
    msgs = []
    from scanner import TWScanEngine
    TWScanEngine._alert_unknown(["台積電"], lambda m, lvl, **k: msgs.append(m))
    assert "不會自動重送" in msgs[0] and "台積電" in msgs[0]
