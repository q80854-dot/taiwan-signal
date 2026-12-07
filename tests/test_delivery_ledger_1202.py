"""2026-12-02 Codex 實作規劃 D1：推播投遞帳本——逐收件人最多接受一次、unknown 不自動重送、舊實例遲到寫回無效。"""
import pytest

import delivery
from state_store import store


@pytest.fixture(autouse=True)
def _no_recipient_gate(monkeypatch):
    """這個檔案測投遞帳本的機制（認領、重試、補送），收件人是測試自訂的；
    「只給站主」的收件人政策檢查另見 tests/test_privacy_planb_1206.py。"""
    import delivery as _d
    monkeypatch.setattr(_d, "allowed_recipient_keys", lambda: None)


R = [{"recipient_key": "111", "roles": ["owner", "admin"]}, {"recipient_key": "@chan", "roles": ["free_channel"]}]


@pytest.fixture(autouse=True)
def clean():
    delivery.ensure_table()
    with store._conn() as conn:
        conn.execute("DELETE FROM notification_deliveries")
    yield
    with store._conn() as conn:
        conn.execute("DELETE FROM notification_deliveries")


def _sender(script):
    calls = []

    def s(chat, text, pm):
        calls.append(chat)
        return script.get(chat, {"result": "accepted", "message_id": "9"}) if not callable(script.get(chat)) else script[chat]()
    return s, calls


def test_each_recipient_accepted_at_most_once():
    s, calls = _sender({})
    r1 = delivery.deliver("2026-12-03:final", "signal", "2330.TW:buy", "hi", R, sender=s)
    assert r1["accepted"] == 2 and r1["owner_ok"] and calls == ["111", "@chan"]
    r2 = delivery.deliver("2026-12-03:final", "signal", "2330.TW:buy", "hi（文案改了）", R, sender=s)
    assert calls == ["111", "@chan"] and r2["accepted"] == 2          # 重跑、換文案都不重送


def test_unknown_is_not_retried_and_shown():
    s, calls = _sender({"111": {"result": "unknown", "error": "ReadTimeout"}})
    r = delivery.deliver("o", "signal", "x", "t", R, sender=s)
    assert r["unknown"] == 1 and r["owner_ok"] is False and r["any_ok"] is True
    delivery.deliver("o", "signal", "x", "t", R, sender=s)
    assert calls.count("111") == 1                                      # 寧可漏發，不自動重送
    rows = delivery.recent(status="unknown")
    assert len(rows) == 1 and rows[0]["recipient_key"] == "111"


def test_429_retries_then_accepts(monkeypatch):
    monkeypatch.setattr(delivery.time, "sleep", lambda s: None)
    seq = iter([{"result": "retryable", "retry_after": 1, "error": "429"}, {"result": "accepted"}])
    s, calls = _sender({"111": lambda: next(seq)})
    r = delivery.deliver("o", "signal", "x", "t", R[:1], sender=s)
    assert calls == ["111", "111"] and r["accepted"] == 1


def test_rejected_is_final():
    s, calls = _sender({"111": {"result": "rejected", "error": "http_403:bot was blocked"}})
    delivery.deliver("o", "signal", "x", "t", R[:1], sender=s)
    delivery.deliver("o", "signal", "x", "t", R[:1], sender=s)
    assert calls == ["111"] and delivery.counts_by_status() == {"rejected": 1}


def test_late_write_from_old_attempt_is_ignored():
    delivery.plan("o", "signal", "x", "t", R[:1])
    key = ("o", "signal", "x", "111")
    tok_old = delivery._claim(key)
    assert delivery._claim(key) is None                                 # 另一台搶不到
    with store._conn() as conn:                                         # 模擬逾期被判 unknown 後……
        conn.execute("UPDATE notification_deliveries SET status='unknown'")
    delivery._finish(key, tok_old, {"result": "accepted"})              # 舊實例遲到寫回
    assert delivery.status_of(key) == "unknown"


def test_stale_sending_becomes_unknown():
    delivery.plan("o", "signal", "x", "t", R[:1])
    key = ("o", "signal", "x", "111")
    tok = delivery._claim(key)
    assert tok and delivery._mark_tx(key, tok)        # 12/06 p0lease 第 6 輪：已進入傳輸階段才算「可能已送出」
    import time
    assert delivery.sweep_stale(time.time() + delivery.SENDING_STALE_SEC + 5) == 1
    assert delivery.status_of(key) == "unknown"


def test_recipient_resolution_dedupes_owner_admin(monkeypatch):
    import telegram_bot as tb
    import config
    monkeypatch.setattr(config, "TELEGRAM_OWNER_ONLY", False)    # 測「開放訂閱時」的去重機制；預設只給站主見 test_compliance_1203
    monkeypatch.setattr(tb, "TELEGRAM_FREE_CHANNEL", "@Free", raising=False)
    monkeypatch.setattr(tb, "TELEGRAM_PAID_CHANNEL", "", raising=False)
    monkeypatch.setattr(tb, "TELEGRAM_CHAT_ID", "111", raising=False)
    monkeypatch.setattr(tb, "_load_subscribers", lambda: {"free": ["5"], "paid": ["7"], "admin": ["111", "222"]})
    got = {r["recipient_key"]: r["roles"] for r in delivery.resolve_signal_recipients()}
    assert got == {"@free": ["free_channel"], "7": ["paid"], "111": ["admin", "owner"], "222": ["admin"]}


def test_send_once_classification(monkeypatch):
    import requests
    import telegram_bot as tb
    monkeypatch.setattr(tb, "TELEGRAM_BOT_TOKEN", "x:y", raising=False)

    class R:
        def __init__(self, code, js):
            self.status_code, self._js = code, js

        def json(self):
            return self._js
    cases = [(R(200, {"result": {"message_id": 42}}), "accepted"), (R(429, {"parameters": {"retry_after": 5}}), "retryable"),
             (R(403, {"description": "blocked"}), "rejected"), (R(502, {}), "unknown")]
    for resp, want in cases:
        monkeypatch.setattr(requests, "post", lambda *a, _r=resp, **k: _r)
        assert delivery.send_once("1", "t")["result"] == want
    for exc, want in ((requests.exceptions.ConnectTimeout, "retryable"), (requests.exceptions.ReadTimeout, "unknown"),
                      (requests.exceptions.ConnectionError, "unknown")):
        def boom(*a, _e=exc, **k):
            raise _e("x")
        monkeypatch.setattr(requests, "post", boom)
        assert delivery.send_once("1", "t")["result"] == want


def test_admin_route_masks_chat_ids():
    import app as app_module
    s, _ = _sender({})
    delivery.deliver("o", "signal", "x", "t", [{"recipient_key": "123456789", "roles": ["owner"]}], sender=s)
    with app_module.app.test_request_context("/api/admin/deliveries"):
        j = app_module.api_admin_deliveries().get_json()
    assert j["counts"] == {"accepted": 1} and j["rows"][0]["recipient_key"] == "…6789"


def test_manual_resend_links_original_and_only_for_unresolved():
    s, calls = _sender({"111": {"result": "unknown", "error": "ReadTimeout"}})
    delivery.deliver("o", "signal", "x", "內容", R[:1], sender=s)
    with store._conn() as conn:
        rid = dict(conn.execute("SELECT id FROM notification_deliveries").fetchone())["id"]
    s2, calls2 = _sender({})
    r = delivery.resend(rid, sender=s2)
    assert r == {"ok": True, "status": "accepted"} and calls2 == ["111"]
    with store._conn() as conn:
        rows = [dict(x) for x in conn.execute("SELECT subject_key, status, resend_of, body FROM notification_deliveries ORDER BY id")]
    assert rows[0]["status"] == "unknown" and rows[1] == {"subject_key": "x#resend1", "status": "accepted",
                                                          "resend_of": rid, "body": "內容"}
    assert delivery.resend(rid + 1)["error"] == "status_accepted"     # 已接受的不能補發
    assert "body" not in delivery.recent()[0]                          # 查詢不回傳內文
