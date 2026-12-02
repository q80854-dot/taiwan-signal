"""2026-12-02 Codex 實作規劃 U2 [10]：總覽第一行回答「今天正式訊號定案了沒、幾檔」。"""
from datetime import datetime, timedelta, timezone

import pytest

from state_store import store


def _at(monkeypatch, h, m, trading=True, day=3):
    import app as app_module
    import freshness
    fixed = datetime(2026, 12, day, h, m, tzinfo=timezone(timedelta(hours=8)))

    class _DT(datetime):
        @classmethod
        def now(cls, tz=None):
            return fixed if tz is not None and tz is not timezone.utc else datetime.now(tz)
    monkeypatch.setattr(app_module, "datetime", _DT)
    monkeypatch.setattr(freshness, "is_trading_day", lambda d, holiday=None: trading)
    return app_module, fixed.strftime("%Y-%m-%d")


@pytest.fixture(autouse=True)
def clean():
    with store._conn() as conn:
        conn.execute("DELETE FROM meta WHERE key LIKE 'consensus_done:2026-12-0%' OR key LIKE 'scan_slot_done:2026-12-0%'")
    yield
    with store._conn() as conn:
        conn.execute("DELETE FROM meta WHERE key LIKE 'consensus_done:2026-12-0%' OR key LIKE 'scan_slot_done:2026-12-0%'")


def test_states_by_time(monkeypatch):
    a, d = _at(monkeypatch, 8, 0)
    assert a._today_final_status(store)["state"] == "pending"
    a, d = _at(monkeypatch, 8, 40)
    assert a._today_final_status(store)["state"] == "running"
    a, d = _at(monkeypatch, 9, 10)
    assert a._today_final_status(store)["state"] == "missing"
    a, d = _at(monkeypatch, 10, 0, trading=False)
    assert a._today_final_status(store)["state"] == "closed"


def test_done_counts_and_legal_zero(monkeypatch):
    a, d = _at(monkeypatch, 9, 10)
    store.set_meta(f"consensus_done:{d}", {"at": "x", "mode": "final", "sent": ["2330.TW", "2317.TW"]})
    r = a._today_final_status(store)
    assert r["state"] == "done" and r["sent"] == 2 and r["mode"] == "final"
    store.set_meta(f"consensus_done:{d}", {"at": "x", "mode": "fallback_0600", "sent": []})
    r = a._today_final_status(store)
    assert r["state"] == "done" and r["sent"] == 0                       # 合法零筆 ≠ 未完成


def test_legacy_slot_marker(monkeypatch):
    a, d = _at(monkeypatch, 9, 10)
    store.set_meta(f"scan_slot_done:{d}:0820", {"at": "x", "sent": 3})
    assert a._today_final_status(store) == {"date": d, "state": "done", "sent": 3, "mode": None, "at": "x"}


def test_overview_renders_row():
    import os
    src = open(os.path.join(os.path.dirname(__file__), "..", "templates", "dashboard.html"), encoding="utf-8").read()
    assert "今日已定案：沒有符合條件的訊號" in src and "今天的正式定案沒有完成——今日沒有正式訊號" in src
    assert "window._v4oTF=d.today_final" in src and 'role="status"' in src


def test_signal_card_publication_label():
    import os
    src = open(os.path.join(os.path.dirname(__file__), "..", "templates", "dashboard.html"), encoding="utf-8").read()
    assert "function s8Pub(s)" in src and "08:55 備援定案" in src and "${s8Pub(s)}觸發" in src


def test_recent_signals_expose_slot_and_target():
    import json
    from datetime import datetime, timezone
    with store._conn() as conn:
        conn.execute("DELETE FROM signals WHERE ticker='U2TEST.TW'")
        conn.execute("INSERT INTO signals (ticker, direction, generated_at, raw_json) VALUES (?,?,?,?)",
                     ("U2TEST.TW", "buy", datetime.now(timezone.utc).isoformat(),
                      json.dumps({"scan_slot": "fallback_0600", "target_session": "2026-12-03", "scan_run_id": "r1"})))
    try:
        got = [r for r in store.get_recent_signals(limit=50) if r["ticker"] == "U2TEST.TW"][0]
        assert got["scan_slot"] == "fallback_0600" and got["target_session"] == "2026-12-03" and got["scan_run_id"] == "r1"
    finally:
        with store._conn() as conn:
            conn.execute("DELETE FROM signals WHERE ticker='U2TEST.TW'")
