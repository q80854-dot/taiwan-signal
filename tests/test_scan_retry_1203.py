"""2026-12-03（Codex 最終交叉檢查）：開機補跑／看門狗重跑同一補發時段時
① 取得執行權後再讀一次完成標記，另一台剛跑完就不再跑；
② 上次在推播途中被打斷（已記推播日、沒有完成標記）時，補跑只補逐檔訊號（走投遞帳本去重），摘要不重發。"""
import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

_TPE = timezone(timedelta(hours=8))
_SLOT = "1830"


def _today():
    return datetime.now(_TPE).strftime("%Y-%m-%d")


def _clear(store):
    for k in (f"scan_slot_done:{_today()}:{_SLOT}", f"addon_sent_date:{_SLOT}"):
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
    monkeypatch.setattr(tb, "send_alert", lambda msg, *a, **k: alerts.append(msg))
    monkeypatch.setattr(sc.time, "sleep", lambda s: None)
    eng = sc.TWScanEngine()
    monkeypatch.setattr(eng, "_apply_notify_prefs", lambda s: s)
    monkeypatch.setattr(eng, "_session_note_delivered", lambda d: None)
    import shadow
    monkeypatch.setattr(shadow, "mark_delivered", lambda d: None)
    return eng, pushed, alerts


def test_push_resumes_signals_after_interrupted_push(monkeypatch):
    from state_store import store
    _clear(store)
    eng, pushed, alerts = _push_env(monkeypatch)
    store.set_meta(f"addon_sent_date:{_SLOT}", _today())          # 上次已開始推播，沒有完成標記
    try:
        eng._push_premarket([{"ticker": "ZZ01.TW", "name": "測試"}], {"scanned": 1, "duration_min": 1},
                            reminders=[{"name": "x", "why": "y"}], slot=_SLOT)
        assert pushed == ["ZZ01.TW"]
        assert not any("補發掃描完成" in m or "稍早已推訊號的更新" in m for m in alerts)
    finally:
        _clear(store)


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
