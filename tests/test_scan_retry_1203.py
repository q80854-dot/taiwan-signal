"""2026-12-03（Codex 最終交叉檢查）：開機補跑／看門狗重跑同一補發時段時
① 取得執行權後再讀一次完成標記，另一台剛跑完就不再跑；
② 上次在推播途中被打斷（已記推播日、沒有完成標記）時，不自動補送（避免重複或漏判），只私訊站主一次去網站核對。"""
import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

_TPE = timezone(timedelta(hours=8))
_SLOT = "1830"


def _today():
    return datetime.now(_TPE).strftime("%Y-%m-%d")


def _clear(store):
    with store._conn() as conn:
        try:
            conn.execute("DELETE FROM notice_log WHERE k=?", (f"push_interrupted:{_today()}:{_SLOT}",))
        except Exception:
            pass
    for k in (f"scan_slot_done:{_today()}:{_SLOT}", f"addon_sent_date:{_SLOT}",
              ):
        store.set_meta(k, None)


def test_lease_then_done_by_other_instance_skips(monkeypatch):
    import scanner as sc
    from state_store import store
    _clear(store)
    ran = []

    class _L:
        def __init__(self, key):
            self.key = key

        def acquire(self):
            store.set_meta(f"scan_slot_done:{_today()}:{_SLOT}", {"at": "other"})   # 另一台剛完成
            return True

        def release(self):
            pass
    monkeypatch.setattr(sc, "_RunLease", _L)
    eng = sc.TWScanEngine()
    monkeypatch.setattr(eng, "_run_daily_scan_impl", lambda: ran.append(1) or {"ok": True})
    try:
        assert eng.run_daily_scan(mode="addon", slot=_SLOT) is None
        assert ran == []
    finally:
        _clear(store)


def _push_env(monkeypatch):
    import scanner as sc
    import telegram_bot as tb
    pushed, alerts = [], []
    monkeypatch.setattr(tb, "push_signal", lambda s, **k: pushed.append(s["ticker"]) or {"any_ok": True})
    monkeypatch.setattr(tb, "send_alert", lambda msg, *a, **k: alerts.append((msg, k.get("private"))))
    monkeypatch.setattr(sc.time, "sleep", lambda s: None)
    eng = sc.TWScanEngine()
    monkeypatch.setattr(eng, "_apply_notify_prefs", lambda s: s)
    return eng, pushed, alerts


def test_interrupted_push_alerts_owner_once_without_resend(monkeypatch):
    from state_store import store
    _clear(store)
    eng, pushed, alerts = _push_env(monkeypatch)
    store.set_meta(f"addon_sent_date:{_SLOT}", _today())          # 上次已開始推播，沒有完成標記
    try:
        for _ in range(2):
            eng._push_premarket([{"ticker": "ZZ01.TW", "name": "測試"}], {"scanned": 1, "duration_min": 1}, slot=_SLOT)
        assert pushed == []                                        # 不自動重送
        assert len(alerts) == 1 and alerts[0][1] is True           # 只私訊站主一次
        assert "測試" not in alerts[0][0] and "ZZ01" not in alerts[0][0]
    finally:
        _clear(store)


def test_0820_already_pushed_never_alerts(monkeypatch):
    from state_store import store
    eng, pushed, alerts = _push_env(monkeypatch)
    old = store.get_meta("premarket_sent_date")
    store.set_meta("premarket_sent_date", _today())
    try:
        eng._push_premarket([{"ticker": "ZZ01.TW", "name": "測試"}], {"scanned": 1, "duration_min": 1}, slot="0820")
        assert pushed == [] and alerts == []
    finally:
        store.set_meta("premarket_sent_date", old)


def test_push_skipped_when_slot_already_done(monkeypatch):
    from state_store import store
    _clear(store)
    eng, pushed, alerts = _push_env(monkeypatch)
    store.set_meta(f"addon_sent_date:{_SLOT}", _today())
    store.set_meta(f"scan_slot_done:{_today()}:{_SLOT}", {"at": "x"})
    try:
        eng._push_premarket([{"ticker": "ZZ01.TW", "name": "測試"}], {"scanned": 1, "duration_min": 1}, slot=_SLOT)
        assert pushed == [] and alerts == []
    finally:
        _clear(store)
