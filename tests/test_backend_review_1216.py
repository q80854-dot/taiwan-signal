"""2026-12-16 系統審查（後端）：
1. 自選股警示單輪超過 10 則：處置／暫停交易（fail）優先推送，其餘寫通知中心並送摘要，不再靜默遺失。
2. 自選股重大訊息單輪超過 10 則：通知中心全部寫入（上限 50），Telegram 前 10 則＋摘要。
3. 未預期錯誤告警以路由樣板去重、每小時上限、背景送出。
4. 健檢讀 DB 失敗時沿用上一次狀態，不讓 6 小時節流歸零。
"""
import threading

import pytest

import app as app_module
import health
import market_extras as mx
import scheduled_jobs
import state_store
from state_store import store


def _sync_threads(monkeypatch):
    """把背景執行緒改成同步執行，方便斷言。"""
    class _T:
        def __init__(self, target=None, daemon=None, name=None, args=(), kwargs=None):
            self._t, self._a, self._k = target, args, kwargs or {}
        def start(self):
            self._t(*self._a, **self._k)
    monkeypatch.setattr(app_module.threading, "Thread", _T)


def test_watch_flags_fail_first_and_overflow_summary(monkeypatch):
    sent, ev = [], []
    import telegram_bot
    monkeypatch.setattr(telegram_bot, "send_alert", lambda msg, *a, **k: sent.append(msg))
    monkeypatch.setattr(store, "add_event", lambda *a, **k: ev.append(a))
    # 11 檔注意股（代號小）＋1 檔處置股（代號最大）：原本處置股會被擠出前 10 則
    att = {f"90{i:02d}": {"name": f"注{i}", "period": "2026-12-16", "reason": "漲幅異常"} for i in range(11)}
    fx = {"date": "2026-12-16", "twse_disposal": {}, "twse_attention": {}}
    monkeypatch.setattr(mx, "get_flags", lambda force=False: fx)
    codes = set(att) | {"9999"}
    old = (store.get_meta("watch_flags_seen"), store.get_meta("watch_flags_seeded"))
    try:
        store.set_meta("watch_flags_seen", [])
        store.set_meta("watch_flags_seeded", {"at": "x", "n": 0})
        fx["twse_attention"] = att
        fx["twse_disposal"] = {"9999": {"name": "處", "period": "115/12/16～115/12/29", "reason": "連續三次",
                                        "measures": "第一次處置"}}
        app_module._watch_flag_alerts(codes, fx)
        assert sent[0].startswith("🚨") and "（9999）" in sent[0]          # fail 優先
        assert len(ev) == 12                                               # 12 則全部進通知中心
        assert len(sent) == 11 and "另有 2 則自選股警示" in sent[-1]          # 10 則逐則＋1 則摘要
    finally:
        store.set_meta("watch_flags_seen", old[0])
        store.set_meta("watch_flags_seeded", old[1])


def test_watch_flags_one_bad_item_does_not_drop_rest(monkeypatch):
    sent = []
    import telegram_bot
    monkeypatch.setattr(telegram_bot, "send_alert", lambda msg, *a, **k: sent.append(msg))
    calls = {"n": 0}

    def _add(*a, **k):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("db")
    monkeypatch.setattr(store, "add_event", _add)
    fx = {"date": "2026-12-16", "twse_disposal": {},
          "twse_attention": {"9001": {"name": "a", "reason": "r"}, "9002": {"name": "b", "reason": "r"}}}
    old = (store.get_meta("watch_flags_seen"), store.get_meta("watch_flags_seeded"))
    try:
        store.set_meta("watch_flags_seen", [])
        store.set_meta("watch_flags_seeded", {"at": "x", "n": 0})
        app_module._watch_flag_alerts({"9001", "9002"}, fx)
        assert len(sent) == 1 and "（9002）" in sent[0]                     # 第一則失敗不影響第二則
    finally:
        store.set_meta("watch_flags_seen", old[0])
        store.set_meta("watch_flags_seeded", old[1])


def test_overflow_note_only_when_over_cap(monkeypatch):
    sent = []
    import telegram_bot
    monkeypatch.setattr(telegram_bot, "send_alert", lambda msg, *a, **k: sent.append((msg, k)))
    app_module._watch_overflow_note(10, "自選股重大訊息")
    assert sent == []
    app_module._watch_overflow_note(60, "自選股重大訊息")
    assert "另有 50 則" in sent[0][0] and "通知中心已列出 50 則" in sent[0][0] and "共 60 則" in sent[0][0]
    assert sent[0][1].get("private") is True                               # 只給站主


def test_unhandled_error_alert_dedup_by_rule(monkeypatch):
    _sync_threads(monkeypatch)
    sent = []
    import telegram_bot
    monkeypatch.setattr(telegram_bot, "send_alert", lambda msg, *a, **k: sent.append(msg))
    monkeypatch.setattr(app_module, "_ERR_ALERT", {})

    for code in ("1101.TW", "2330.TW", "2454.TW", "3008.TW"):
        with app_module.app.test_request_context(f"/api/instruments/{code}"):
            body, status = app_module._unhandled(ValueError("boom"))
            assert status == 500
    assert len(sent) == 1                                                  # 換參數不算新事件
    assert len(app_module._ERR_ALERT) == 1


def test_unhandled_error_alert_hourly_cap(monkeypatch):
    _sync_threads(monkeypatch)
    sent = []
    import telegram_bot
    monkeypatch.setattr(telegram_bot, "send_alert", lambda msg, *a, **k: sent.append(msg))
    import time as _t
    now = _t.time()
    monkeypatch.setattr(app_module, "_ERR_ALERT",
                        {f"GET /x{i} E": now - 10 for i in range(app_module._ERR_ALERT_HOURLY)})

    with app_module.app.test_request_context("/api/calendar"):
        app_module._unhandled(KeyError("k"))
    assert sent == []                                                      # 已達每小時上限


class _FlakyMem:
    def __init__(self):
        self.box, self.fail_read = {}, False
    def read_meta(self, k):
        if self.fail_read:
            return ("error", None)
        return ("ok", self.box[k]) if k in self.box else ("missing", None)
    def get_meta(self, k, default=None): return self.box.get(k, default)
    def set_meta(self, k, v):
        if self.fail_read:
            return False
        self.box[k] = v
        return True
    def claim_notice(self, k, ttl): return True


def test_health_watch_keeps_throttle_when_db_read_fails(monkeypatch):
    mem = _FlakyMem()
    monkeypatch.setattr(state_store, "store", mem)
    monkeypatch.setattr(scheduled_jobs, "_HEALTH_WATCH_LAST", {})
    alerts = []
    monkeypatch.setattr(scheduled_jobs, "_notify_owner", lambda m, l="info": alerts.append((l, m)))
    items = [{"name": "資料庫", "status": "fail", "detail": "連線逾時"}]
    monkeypatch.setattr(health, "run_health",
                        lambda: {"verdict": "fail", "counts": {"fail": 1}, "sections": [{"title": "x", "items": items}]})
    app_module.job_health_watch()
    assert len(alerts) == 1
    mem.fail_read = True                                                   # DB 故障：讀不到上一份狀態
    app_module.job_health_watch()
    app_module.job_health_watch()
    assert len(alerts) == 1                                                # 不重複告警
