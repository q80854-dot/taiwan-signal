"""2026-12-05 全系統稽核第 1 批：NEW-06（掃描中斷被當成完成）、SYS-10（入帳後、推播前被中斷就永遠不推）。"""
import re
from datetime import datetime, timedelta, timezone

import app
import scanner as scanner_mod


class _Store:
    def __init__(self, init=None):
        self.box = dict(init or {})
        self.claims = set()

    def get_meta(self, k, default=None):
        return self.box.get(k, default)

    def set_meta(self, k, v):
        self.box[k] = v
        return True

    def claim_notice(self, key, ttl_sec=600):
        if key in self.claims:
            return False
        self.claims.add(key)
        return True


class _FakeScanner:
    def __init__(self, last="", scanning=False):
        self.last_scan_at = last
        self._scanning = scanning

    @property
    def is_scanning(self):
        return self._scanning


def _patch(monkeypatch, store, sc=None):
    import state_store
    import telegram_bot
    monkeypatch.setattr(state_store, "store", store)
    if sc is not None:
        monkeypatch.setattr(scanner_mod, "scanner", sc)
    started, alerts = [], []

    class _T:
        def __init__(self, target=None, **k):
            self.target = target

        def start(self):
            started.append(self.target)
    monkeypatch.setattr(app.threading, "Thread", _T)
    monkeypatch.setattr(telegram_bot, "send_alert", lambda msg, lvl="info": alerts.append(msg))
    return started, alerts


def _today():
    return datetime.now(app.TZ_TAIPEI).strftime("%Y-%m-%d")


# ── NEW-06 ──────────────────────────────────────────────────────────────────────────────────
def test_watchdog_reruns_when_last_scan_today_but_slot_not_done(monkeypatch):
    """核心情境：last_scan_at 已是今天（掃描寫完結果），但在入帳／推播／結算前被中斷 → 仍要補跑。"""
    import data_fetcher
    monkeypatch.setattr(data_fetcher, "get_market_session", lambda: {"session": "post"})
    now_utc = datetime.now(timezone.utc).isoformat()
    started, alerts = _patch(monkeypatch, _Store(), _FakeScanner(now_utc))
    app.job_scan_watchdog()
    assert started == [app.job_daily_scan]
    assert alerts and "不一定跑完" in alerts[0]


def test_watchdog_quiet_when_slot_done(monkeypatch):
    import data_fetcher
    monkeypatch.setattr(data_fetcher, "get_market_session", lambda: {"session": "post"})
    st = _Store({f"scan_slot_done:{_today()}:1630": {"run_id": "r"}})
    started, alerts = _patch(monkeypatch, st, _FakeScanner(""))
    app.job_scan_watchdog()
    assert not started and not alerts


def test_close_scan_done_reads_marker_only():
    src = open(app.__file__, encoding="utf-8").read()
    body = src[src.index("def job_scan_watchdog"):src.index("def job_pre_scan_restart")]
    assert "_close_scan_done(today)" in body and "_last_scan_tpe_date()" not in body
    boot = src[src.index("def job_scan_boot_catchup"):src.index("def job_scan_boot_catchup") + 1500]
    assert "_close_scan_done(today)" in boot and "_last_scan_tpe_date() == today" not in boot


# ── SYS-10 ──────────────────────────────────────────────────────────────────────────────────
def _sig(t):
    return {"ticker": f"{t}.TW", "code": t, "name": f"股{t}"}


def test_pending_mark_and_clear_same_run_only(monkeypatch):
    st = _Store()
    _patch(monkeypatch, st)
    scanner_mod._push_pending_mark("run-A", "0820", [_sig("2330")])
    assert st.box[scanner_mod.PUSH_PENDING_KEY]["run_id"] == "run-A"
    scanner_mod._push_pending_clear("run-B")                 # 別批不能清掉這批的標記
    assert st.box[scanner_mod.PUSH_PENDING_KEY]["run_id"] == "run-A"
    scanner_mod._push_pending_clear("run-A")
    assert not st.box[scanner_mod.PUSH_PENDING_KEY]
    scanner_mod._push_pending_mark("run-C", "0820", [])     # 沒有訊號不寫標記
    assert not st.box[scanner_mod.PUSH_PENDING_KEY]


def test_fresh_marker_not_reported(monkeypatch):
    """未滿 10 分鐘可能是另一台正在推播（部署交接期間），不判定、不清除。"""
    st = _Store()
    _, alerts = _patch(monkeypatch, st)
    scanner_mod._push_pending_mark("run-A", "0820", [_sig("2330")])
    assert scanner_mod.check_unpushed_signals("t") is False
    assert not alerts and st.box[scanner_mod.PUSH_PENDING_KEY]["run_id"] == "run-A"


def test_stale_marker_alerts_owner_once_and_clears(monkeypatch):
    st = _Store()
    _, alerts = _patch(monkeypatch, st)
    scanner_mod._push_pending_mark("run-A", "0820", [_sig("2330"), _sig("2317")])
    later = datetime.now(timezone.utc) + timedelta(seconds=scanner_mod.PUSH_PENDING_STALE_SEC + 5)
    assert scanner_mod.check_unpushed_signals("開機對帳", now=later) is True
    assert len(alerts) == 1 and "2 筆" in alerts[0] and "股2330（2330）" in alerts[0]
    assert "沒有自動補發" in alerts[0]
    assert not st.box[scanner_mod.PUSH_PENDING_KEY]
    # 同一批再寫一次（例如清除失敗），也只通知一次
    scanner_mod._push_pending_mark("run-A", "0820", [_sig("2330")])
    assert scanner_mod.check_unpushed_signals("t", now=later) is True
    assert len(alerts) == 1


def test_mark_before_persist_and_clear_after_push_in_both_paths():
    src = open(scanner_mod.__file__, encoding="utf-8").read()
    main = src[src.index("def _run_daily_scan_impl"):src.index("def run_consensus_fallback")]
    a = main.index("_push_pending_mark(run_id")
    b = main.index("self._persist_final_signals(final_signals)")
    c = main.index("self._push_signals(final_signals")
    d = main.index("_push_pending_clear(run_id)")
    assert a < b < c < d
    fb = src[src.index("def run_consensus_fallback"):src.index("def _persist_final_signals")]
    a = fb.index("_push_pending_mark(run_id")
    b = fb.index("self._persist_final_signals(final)")
    c = fb.index("self._push_premarket(final")
    d = fb.index("_push_pending_clear(run_id)")
    assert a < b < c < d
    run = src[src.index("def run_daily_scan"):src.index("def _run_daily_scan_impl")]
    assert re.search(r"check_unpushed_signals\(", run)


def test_boot_check_registered():
    src = open(app.__file__, encoding="utf-8").read()
    assert 'id="unpushed_boot_check"' in src and "def job_unpushed_boot_check" in src
