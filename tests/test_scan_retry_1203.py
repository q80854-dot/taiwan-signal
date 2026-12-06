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


# ── 2026-12-05 Codex 審查：推播結果回報，呼叫端只在確定推完時清除待推播對帳標記 ──
def test_push_status_sent_dup_and_interrupted(monkeypatch):
    from state_store import store
    _clear(store)
    eng, pushed, alerts = _push_env(monkeypatch)
    try:
        assert eng._push_premarket([{"ticker": "ZZ01.TW", "name": "測試"}],
                                   {"scanned": 1, "duration_min": 1}, slot=_SLOT) == "sent"
        assert pushed == ["ZZ01.TW"]
        # 推播日已記、時段未完成（上次被打斷）：已私訊站主，回 dup（對帳不再重複通知）
        assert eng._push_premarket([{"ticker": "ZZ02.TW", "name": "測試2"}],
                                   {"scanned": 1, "duration_min": 1}, slot=_SLOT) == "dup"
        assert len([a for a in alerts if a[1] is True]) == 1
        store.set_meta(f"scan_slot_done:{_today()}:{_SLOT}", {"at": "x"})
        # 時段已完成卻又寫入新訊號（前置檢查讀不到完成標記而重跑）：這批沒推 → skipped，由呼叫端列名私訊（Codex 12/05 第3輪）
        assert eng._push_premarket([{"ticker": "ZZ03.TW", "name": "測試3"}],
                                   {"scanned": 1, "duration_min": 1}, slot=_SLOT) == "skipped"
        assert eng._push_premarket([], {"scanned": 1, "duration_min": 1}, slot=_SLOT) == "dup"
        assert pushed == ["ZZ01.TW"]
    finally:
        _clear(store)


def test_0820_already_pushed_returns_skipped(monkeypatch):
    """08:20 定案失敗但已推過摘要 → 08:55 備援的訊號被略過：必須回 skipped（不可讓呼叫端清標記）。"""
    from state_store import store
    eng, pushed, alerts = _push_env(monkeypatch)
    old = store.get_meta("premarket_sent_date")
    store.set_meta("premarket_sent_date", _today())
    try:
        assert eng._push_premarket([{"ticker": "ZZ01.TW", "name": "測試"}],
                                   {"scanned": 1, "duration_min": 1}, slot="0820") == "skipped"
        assert pushed == [] and alerts == []
    finally:
        store.set_meta("premarket_sent_date", old)


def test_push_error_returns_error(monkeypatch):
    from state_store import store
    _clear(store)
    eng, pushed, alerts = _push_env(monkeypatch)
    monkeypatch.setattr(eng, "_apply_notify_prefs", lambda s: (_ for _ in ()).throw(RuntimeError("boom")))
    try:
        assert eng._push_premarket([{"ticker": "ZZ01.TW", "name": "測試"}],
                                   {"scanned": 1, "duration_min": 1}, slot=_SLOT) == "error"
    finally:
        _clear(store)


def test_push_partial_when_a_signal_reaches_nobody(monkeypatch):
    """Codex 12/05 第 2 輪：逐檔推播全部目標都沒收下（any_ok=False 或例外）時回 partial，不可清標記。"""
    import telegram_bot as tb
    from state_store import store
    _clear(store)
    eng, pushed, alerts = _push_env(monkeypatch)
    monkeypatch.setattr(tb, "push_signal", lambda s, **k: {"any_ok": s["ticker"] != "ZZ02.TW"})
    try:
        assert eng._push_premarket([{"ticker": "ZZ01.TW", "name": "a"}, {"ticker": "ZZ02.TW", "name": "b"}],
                                   {"scanned": 2, "duration_min": 1}, slot=_SLOT) == "terminal"
        # 2026-12-06 獨立複審 R4：any_ok=False 且帳本沒有待送＝終局（不會再重送）→ terminal（呼叫端清標記並私訊站主一次）；
        # 推播拋例外仍屬可續送 → partial（下方）
    finally:
        _clear(store)
    monkeypatch.setattr(tb, "push_signal", lambda s, **k: (_ for _ in ()).throw(RuntimeError("tg down")))
    try:
        assert eng._push_premarket([{"ticker": "ZZ01.TW", "name": "a"}],
                                   {"scanned": 1, "duration_min": 1}, slot=_SLOT) == "partial"
    finally:
        _clear(store)


def test_interrupt_notice_send_failure_keeps_marker(monkeypatch):
    """中斷專屬私訊三個管道都送不出去（send_alert 回 False）：撤銷登記、回 skipped 讓對帳再通知。"""
    import telegram_bot as tb
    from state_store import store
    _clear(store)
    eng, pushed, alerts = _push_env(monkeypatch)
    monkeypatch.setattr(tb, "send_alert", lambda msg, *a, **k: False)
    store.set_meta(f"addon_sent_date:{_SLOT}", _today())
    try:
        assert eng._push_premarket([{"ticker": "ZZ01.TW", "name": "a"}],
                                   {"scanned": 1, "duration_min": 1}, slot=_SLOT) == "skipped"
        assert store.claim_notice(f"push_interrupted:{_today()}:{_SLOT}", 60)   # 已撤銷，可再登記
    finally:
        _clear(store)



def test_rerun_after_interrupt_already_notified_is_skipped(monkeypatch):
    """Claude 審查 12/05：中斷今天已通知過、這次重跑又沒推 → 回 skipped（呼叫端列名私訊），不可回 dup 清標記。"""
    from state_store import store
    _clear(store)
    eng, pushed, alerts = _push_env(monkeypatch)
    store.set_meta(f"addon_sent_date:{_SLOT}", _today())
    try:
        assert eng._push_premarket([{"ticker": "ZZ01.TW", "name": "a"}],
                                   {"scanned": 1, "duration_min": 1}, slot=_SLOT) == "dup"     # 第一次：私訊中斷
        assert eng._push_premarket([{"ticker": "ZZ02.TW", "name": "b"}],
                                   {"scanned": 1, "duration_min": 1}, slot=_SLOT) == "skipped"
        assert len(alerts) == 1 and pushed == []
    finally:
        _clear(store)
