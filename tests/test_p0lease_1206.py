"""2026-12-06 站主核准：F-05／SYS-03（租約 fail-closed＋訊號業務唯一鍵）、NEW-04（08:20 定案持久狀態、備援續做）、
NEW-05（備援遇原掃描在跑記待複查、開機補掃加入 08:20）；不需核准：SYS-02（孤兒回測、租約被占用不扣補跑次數）、
掃描卡住時租約無限續租告警。"""
import time
from datetime import datetime, timedelta, timezone

import pytest

import scanner as scanner_mod
import scheduled_jobs as sj
from scanner import TWScanEngine, _RunLease, LeaseLostError
from state_store import store


def _today():
    return datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d")


@pytest.fixture(autouse=True)
def _clean_final_meta():
    """不讓本檔寫入的定案狀態／完成標記（真實進場日）影響其他測試檔。"""
    yield
    tgt = TWScanEngine.target_session()
    for k in (f"consensus_done:{tgt}", f"consensus_state:{tgt}", f"consensus_recheck:{tgt}"):
        try:
            store.delete_meta(k)
        except Exception:
            pass


@pytest.fixture
def alerts(monkeypatch):
    import telegram_bot
    out = []
    monkeypatch.setattr(telegram_bot, "send_alert", lambda m, *a, **k: out.append(m) or True)
    monkeypatch.setattr(scanner_mod, "LEASE_ACQUIRE_RETRY_DELAYS", (0, 0))
    scanner_mod._ACQ_ERR_ALERTED.clear()
    return out


def _sig(tid, ticker="2330.TW", target="2026-12-07", direction="buy"):
    return {"id": tid, "ticker": ticker, "code": ticker.split(".")[0], "name": "測試", "direction": direction,
            "score": 80, "current_price": 100.0, "entry_price": 100.0, "stop_loss": 95.0, "tp1": 110.0,
            "target_session": target, "generated_at": "2026-12-06T00:20:00+00:00"}


def _del_signals(*ids):
    with store._conn() as conn:
        for i in ids:
            conn.execute("DELETE FROM signals WHERE id=?", (i,))


# ───────── F-05：取得執行權 fail-closed ─────────
def test_acquire_lease_db_error_fails_closed(monkeypatch):
    def boom():
        raise RuntimeError("db down")
    monkeypatch.setattr(store, "_conn", lambda: (_ for _ in ()).throw(RuntimeError("db down")))
    monkeypatch.setattr(store, "_lease_ready", True)
    assert store.acquire_lease_status("t:x", "A", 60) == "error"
    assert store.acquire_lease("t:x", "A", 60) is False                 # 原本資料庫出錯時放行
    assert store.renew_lease_status("t:x", "A", 60) == "error"
    assert store.lease_active("t:x") is None


def test_runlease_retries_three_times_then_refuses_and_alerts(monkeypatch, alerts):
    calls = []
    monkeypatch.setattr(store, "acquire_lease_status", lambda *a: calls.append(a) or "error")
    lease = _RunLease("scan:t:0820")
    assert lease.acquire() is False and lease.acquire_error
    assert len(calls) == 3
    assert len(alerts) == 1 and "取得執行權失敗" in alerts[0]
    lease2 = _RunLease("scan:t:0820")                                  # 同一把 30 分鐘內不重複通知
    assert lease2.acquire() is False and len(alerts) == 1


def test_runlease_held_by_other_is_not_an_error(monkeypatch, alerts):
    assert store.acquire_lease("t:held", "other", 600)
    lease = _RunLease("t:held")
    assert lease.acquire() is False and not lease.acquire_error and not alerts
    store.release_lease("t:held", "other")


def test_run_daily_scan_refuses_when_lease_db_error(monkeypatch, alerts):
    eng = TWScanEngine()
    ran = []
    monkeypatch.setattr(eng, "_run_daily_scan_impl", lambda: ran.append(1) or {"ok": True})
    monkeypatch.setattr(store, "acquire_lease_status", lambda *a: "error")
    assert eng.run_daily_scan(mode="addon", slot="1830") is None and ran == []
    assert not eng.is_scanning
    assert any("取得執行權失敗" in m for m in alerts)


# ───────── F-05：續約失敗超過 TTL 視為失去執行權 ─────────
def test_renew_error_beyond_ttl_marks_lost_and_is_sticky(monkeypatch, alerts):
    clock = {"t": 1000.0}
    monkeypatch.setattr(scanner_mod, "_mono", lambda: clock["t"])
    lease = _RunLease("t:renew")
    assert lease.acquire()
    lease._stop.set()                                                    # 不讓背景續約干擾
    st = {"v": "error"}
    monkeypatch.setattr(store, "renew_lease_status", lambda *a: st["v"])
    clock["t"] += 100
    assert lease.still_held() is True                                    # 期限內：資料庫暫時錯誤不中斷
    clock["t"] += 70                                                     # 距上次確認 170 秒 ≥ 180-15
    assert lease.still_held() is False and lease.lost
    assert any("視為失去執行權" in m for m in alerts)
    st["v"] = "ok"
    assert lease.still_held() is False                                   # 失去後不會恢復
    store.release_lease("t:renew", lease.holder)


def test_renew_does_not_revive_expired_lease(monkeypatch):
    assert store.acquire_lease("t:exp", "A", 60)
    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() + 120)
    assert store.renew_lease_status("t:exp", "A", 60) == "lost"          # 自己逾期了：不續回來
    monkeypatch.setattr(time, "time", real)
    store.release_lease("t:exp", "A")


def test_fence_abort_raises_and_scan_stops_without_slot_done(monkeypatch, alerts):
    eng = TWScanEngine()
    lease = _RunLease("t:fence2")
    assert lease.acquire()
    lease._stop.set()
    eng._lease = lease
    store.release_lease("t:fence2", lease.holder)
    assert store.acquire_lease("t:fence2", "someone-else", 60)
    with pytest.raises(LeaseLostError):
        eng._lease_fence("測試", abort=True)
    eng._lease = None
    store.release_lease("t:fence2", "someone-else")

    def impl():
        raise LeaseLostError("x")
    monkeypatch.setattr(eng, "_run_daily_scan_impl", impl)
    assert eng.run_daily_scan(mode="addon", slot="1830") is None
    assert not store.get_meta(f"scan_slot_done:{_today()}:1830")
    assert not eng.is_scanning and store.lease_info(f"scan:{_today()}:1830") is None


def test_long_hold_alerts_once(monkeypatch, alerts):
    clock = {"t": 0.0}
    monkeypatch.setattr(scanner_mod, "_mono", lambda: clock["t"])
    lease = _RunLease("t:long")
    assert lease.acquire()
    lease._stop.set()
    clock["t"] = scanner_mod.LEASE_LONG_HOLD_SEC - 1
    lease._check_long_hold()
    assert not alerts
    clock["t"] = scanner_mod.LEASE_LONG_HOLD_SEC + 1
    lease._check_long_hold()
    lease._check_long_hold()
    lease2 = _RunLease("t:long")                                         # 跨實例：同一把租約的告警也只一次
    lease2._acq_at = 0.0
    lease2._check_long_hold()
    assert len(alerts) == 1 and "可能卡住" in alerts[0]
    store.release_lease("t:long", lease.holder)


# ───────── F-05：訊號業務唯一鍵 ─────────
def test_signal_unique_key_per_target_session():
    assert store.signal_session_key_ready()
    _del_signals("u1", "u2", "u3", "u4", "u5")
    assert store.save_signal(_sig("u1"))
    assert store.save_signal(_sig("u1"))                                 # 同一 id 重寫：照舊 upsert
    assert store.save_signal(_sig("u2")) is False                        # 另一台：同進場日同檔同方向
    assert store.signal_session_taken(_sig("u2")) is True
    assert store.signal_session_taken(_sig("u1")) is False
    assert store.save_signal(_sig("u3", target="2026-12-08"))            # 不同進場日
    assert store.save_signal(_sig("u4", direction="sell"))               # 不同方向
    legacy = _sig("u5", target=None)
    assert store.save_signal(legacy) and store.save_signal(dict(legacy, id="u6"))   # 舊資料（無進場日）不受限
    with store._conn() as conn:
        rows = {r["id"]: r["target_session"] for r in conn.execute(
            "SELECT id, target_session FROM signals WHERE id IN ('u1','u2','u3','u5')").fetchall()}
    assert rows == {"u1": "2026-12-07", "u3": "2026-12-08", "u5": None}
    _del_signals("u1", "u2", "u3", "u4", "u5", "u6")


def test_save_signal_works_when_migration_not_ready(monkeypatch):
    """遷移失敗（欄位沒加成功）時照常寫入，不帶業務唯一鍵；遷移函式本身不拋例外。"""
    real_conn = store._conn
    monkeypatch.setattr(store, "_sig_ts_col", False)
    monkeypatch.setattr(store, "_sig_ts_uq", False)
    monkeypatch.setattr(store, "_conn", lambda: (_ for _ in ()).throw(RuntimeError("lock timeout")))
    assert store._ensure_signal_session_key() is False                   # 不拋例外
    monkeypatch.setattr(store, "_conn", real_conn)
    monkeypatch.setattr(store, "_sig_ts_try_at", time.time())            # 10 分鐘內不重試
    _del_signals("m1")
    assert store.save_signal(_sig("m1"))
    with store._conn() as conn:
        assert conn.execute("SELECT target_session FROM signals WHERE id='m1'").fetchone()["target_session"] is None
    _del_signals("m1")


def test_persist_skips_signal_already_written_by_other_instance(alerts):
    eng = TWScanEngine()
    _del_signals("d1", "d2")
    assert store.save_signal(_sig("d1"))                                 # 另一台已寫入
    out = eng._persist_final_signals([_sig("d2")])
    assert out == [] and eng._last_dups and eng._last_unsaved == []
    assert any("另一個實例入帳" in m for m in alerts)
    _del_signals("d1", "d2")


# ───────── NEW-04：定案狀態 ─────────
def test_cstate_after_push_transitions():
    eng = TWScanEngine()
    tgt = "2099-01-05"
    for k in (f"consensus_done:{tgt}", f"consensus_state:{tgt}"):
        store.delete_meta(k)
    eng._last_unsaved = [{"id": "x"}]
    assert eng._cstate_after_push(tgt, "final", "sent", ["A"]) == "persist_failed"
    assert not store.get_meta(f"consensus_done:{tgt}")                   # 入帳失敗不可標完成（原本會標）
    eng._last_unsaved = []
    assert eng._cstate_after_push(tgt, "final", "partial", ["A"]) == "pending_push"
    assert not store.get_meta(f"consensus_done:{tgt}")
    assert eng._cstate_after_push(tgt, "final", "sent", ["A"], {"m": 5}) == "done"
    assert store.get_meta(f"consensus_done:{tgt}")["mode"] == "final"
    assert store.get_meta(f"consensus_state:{tgt}")["state"] == "done"


def _prep_fallback(monkeypatch, state):
    import config
    monkeypatch.setitem(config.SESSION_CONSENSUS, "enabled", True)
    eng = TWScanEngine()
    tgt = eng.target_session()
    store.delete_meta(f"consensus_done:{tgt}")
    store.set_meta(f"consensus_state:{tgt}", dict(state, at="x"))
    pushes = []

    def fake_push(signals, stats, reminders=None, slot="0820", resume=False):
        pushes.append(([s["id"] for s in signals], slot, resume))
        return "sent"
    monkeypatch.setattr(eng, "_push_premarket", fake_push)
    return eng, tgt, pushes


def test_fallback_resumes_persist_failed_without_duplicates(monkeypatch, alerts):
    eng0 = TWScanEngine()
    tgt0 = eng0.target_session()
    a, b = _sig("r-a", "2330.TW", tgt0), _sig("r-b", "2317.TW", tgt0)
    _del_signals("r-a", "r-b")
    assert store.save_signal(a)                                         # 08:20 時 A 入帳成功、B 失敗
    eng, tgt, pushes = _prep_fallback(monkeypatch, {"state": "persist_failed", "mode": "final", "run_id": "run-1",
                                                     "signals": [a, b], "unsaved": ["r-b"], "summary": {"m": 4}})
    saves = []
    real_save = store.save_signal
    monkeypatch.setattr(store, "save_signal", lambda s: saves.append(s["id"]) or real_save(s))
    r = eng.run_consensus_fallback()
    assert r["ok"] and r["resumed"] == "persist_failed" and r["final_state"] == "done"
    assert saves == ["r-b"]                                              # 只補入帳還沒入帳的
    assert pushes == [(["r-a", "r-b"], "0820", True)]                    # 依投遞帳本續推（resume 模式）
    done = store.get_meta(f"consensus_done:{tgt}")
    assert done["mode"] == "final" and set(done["sent"]) == {"2330.TW", "2317.TW"}
    assert eng.run_consensus_fallback() is None and len(pushes) == 1     # 已完成：不再入帳、不再推播
    assert not eng.is_scanning
    _del_signals("r-a", "r-b")
    store.delete_meta(f"consensus_done:{tgt}")
    store.delete_meta(f"consensus_state:{tgt}")


def test_fallback_resumes_pending_push_without_repersist(monkeypatch, alerts):
    eng0 = TWScanEngine()
    tgt0 = eng0.target_session()
    a = _sig("p-a", "2330.TW", tgt0)
    _del_signals("p-a")
    assert store.save_signal(a)
    eng, tgt, pushes = _prep_fallback(monkeypatch, {"state": "pending_push", "mode": "fallback_0600",
                                                     "run_id": "run-2", "signals": [a], "unsaved": []})
    monkeypatch.setattr(store, "save_signal", lambda s: pytest.fail("不可重複入帳"))
    r = eng.run_consensus_fallback()
    assert r["final_state"] == "done" and pushes == [(["p-a"], "0820", True)]
    assert store.get_meta(f"consensus_done:{tgt}")["mode"] == "fallback_0600"
    _del_signals("p-a")
    store.delete_meta(f"consensus_done:{tgt}")
    store.delete_meta(f"consensus_state:{tgt}")


def test_fallback_resume_read_error_does_nothing(monkeypatch, alerts):
    eng, tgt, pushes = _prep_fallback(monkeypatch, {"state": "decided", "mode": "final", "run_id": "run-3",
                                                     "signals": [_sig("e-a")], "unsaved": []})
    monkeypatch.setattr(store, "existing_signal_ids", lambda ids: ("error", set()))
    r = eng.run_consensus_fallback()
    assert r["reason"] == "resume_read_error" and not pushes
    assert not store.get_meta(f"consensus_done:{tgt}")
    assert sj._final_recheck_needed(r)


def test_push_premarket_resume_ignores_sent_flag_and_skips_summary(monkeypatch, alerts):
    import telegram_bot
    eng = TWScanEngine()
    store.set_meta("premarket_sent_date", _today())
    pushed = []
    monkeypatch.setattr(telegram_bot, "push_signal", lambda sig, occurrence=None, public_only=False:
                        pushed.append((sig["id"], occurrence)) or {"any_ok": True})
    monkeypatch.setattr(scanner_mod.time, "sleep", lambda s: None)
    assert eng._push_premarket([_sig("s-a")], {}, slot="0820") == "skipped"      # 一般模式：今天推過就略過
    assert eng._push_premarket([_sig("s-a")], {}, slot="0820", resume=True) == "sent"
    assert pushed == [("s-a", f"{eng.target_session()}:final")]          # 與 08:20 同一個投遞場次鍵（不重送）
    assert not any("🌅" in m for m in alerts)


def test_slot_done_with_unfinished_final_state_is_not_finalized():
    import app as A
    assert A._slot_done_finalized({"sent": 1}) == {"sent": 1}            # 舊標記照舊
    assert A._slot_done_finalized({"sent": 1, "final_state": "done"})
    assert A._slot_done_finalized({"sent": 1, "final_state": "persist_failed"}) is None
    assert A._slot_done_finalized(None) is None


def test_main_path_writes_states_in_order():
    """主流程：定案結果先記 decided，入帳後記 persist_failed／pending_push，推播後才可能 done；
    _consensus_finish 不再直接寫 consensus_done。"""
    import inspect
    src = inspect.getsource(TWScanEngine._run_daily_scan_impl)
    i_dec = src.index('"decided"')
    i_persist = src.index("self._persist_final_signals(final_signals)")
    i_after = src.index("self._cstate_after_push(_target")
    i_push = src.index("_push_st = self._push_premarket(")
    assert i_dec < i_persist < i_push < i_after
    fin = inspect.getsource(TWScanEngine._consensus_finish)
    assert "consensus_done" not in fin.replace("consensus_done 改在", "")


# ───────── NEW-05：待複查與開機補掃 ─────────
def test_fallback_returns_busy_when_local_scan_running(monkeypatch):
    import config
    monkeypatch.setitem(config.SESSION_CONSENSUS, "enabled", True)
    eng = TWScanEngine()
    store.delete_meta(f"consensus_done:{eng.target_session()}")
    eng._scan_lock.acquire()
    try:
        assert eng.run_consensus_fallback() == {"ok": False, "reason": "busy"}
    finally:
        eng._scan_lock.release()


def _job_env(monkeypatch, result):
    import data_fetcher
    from scanner import scanner
    monkeypatch.setattr(data_fetcher, "get_market_session", lambda *a, **k: {"session": "pre"})
    monkeypatch.setattr(scanner, "run_consensus_fallback", lambda: result)
    monkeypatch.setattr(sj, "_final_window_end_dt", lambda now: now + timedelta(days=1))   # 不受時窗限制
    tgt = scanner.target_session()
    store.delete_meta(f"consensus_done:{tgt}")
    store.delete_meta(f"consensus_recheck:{tgt}")
    jobs, al = [], []
    monkeypatch.setattr(sj.scheduler, "add_job", lambda *a, **k: jobs.append((a, k)))
    monkeypatch.setattr(sj, "_alert_once", lambda *a, **k: al.append(a) or True)
    return tgt, jobs, al


def test_job_fallback_busy_records_pending_recheck(monkeypatch):
    tgt, jobs, al = _job_env(monkeypatch, {"ok": False, "reason": "busy"})
    sj.job_consensus_fallback()
    assert len(jobs) == 1 and jobs[0][1]["args"] == [1] and jobs[0][1]["id"] == "consensus_fallback_recheck"
    assert store.get_meta(f"consensus_recheck:{tgt}")["n"] == 1 and not al
    sj.job_consensus_fallback(recheck=sj._FINAL_RECHECK_MAX)            # 次數用完 → 通知站主、不再排
    assert len(jobs) == 1 and al and "複查" in al[0][1]


def test_job_fallback_recheck_count_is_per_chain_bounded_by_window(monkeypatch):
    """Codex R2#5：部署交接時兩台各自排程，不共用次數（否則互相把次數用完）；上限由定案時窗保證。"""
    tgt, jobs, al = _job_env(monkeypatch, {"ok": True, "final_state": "persist_failed"})
    store.set_meta(f"consensus_recheck:{tgt}", {"n": 4})                # 另一台記的次數
    sj.job_consensus_fallback()
    assert jobs[0][1]["args"] == [1]
    assert store.get_meta(f"consensus_recheck:{tgt}")["n"] == 1          # 記錄供首頁／心跳判斷「處理中」
    monkeypatch.setattr(sj, "_final_window_end_dt", lambda now: now - timedelta(seconds=1))                # 時窗外：不再排，通知站主
    sj.job_consensus_fallback(recheck=1)
    assert len(jobs) == 1 and al


def test_job_fallback_no_recheck_when_done_or_blocked(monkeypatch):
    tgt, jobs, al = _job_env(monkeypatch, {"ok": False, "reason": "no_candidates"})
    sj.job_consensus_fallback()
    assert not jobs and not al
    tgt, jobs, al = _job_env(monkeypatch, None)
    sj.job_consensus_fallback()
    assert not jobs and not al


def test_job_fallback_stops_at_window_end(monkeypatch):
    tgt, jobs, al = _job_env(monkeypatch, {"ok": False, "reason": "busy"})
    monkeypatch.setattr(sj, "_final_window_end_dt", lambda now: now - timedelta(seconds=1))
    sj.job_consensus_fallback()
    assert not jobs and al


def _t(s):
    return datetime.fromisoformat(s + "+08:00")


def test_final_catchup_action_window():
    f = sj._final_catchup_action
    assert f(_t("2026-12-07T08:30"), False, False, False) == "scan"
    assert f(_t("2026-12-07T08:21"), False, False, False) is None       # 排程本身還在跑
    assert f(_t("2026-12-07T08:30"), True, False, False) is None        # 08:20 已跑完（定案由備援把關）
    assert f(_t("2026-12-07T08:30"), False, True, False) is None        # 已有定案狀態：交給 08:55 續做，不重新定案
    assert f(_t("2026-12-07T08:50"), False, False, False) is None       # 08:55 備援即將執行
    assert f(_t("2026-12-07T08:55"), True, True, False) == "fallback"   # 含 08:55 整分（Codex R2#6）
    assert f(_t("2026-12-07T09:05"), True, True, False) == "fallback"   # 08:55 被重啟吃掉
    assert f(_t("2026-12-07T09:31"), False, False, False) is None       # 時窗外
    assert f(_t("2026-12-07T09:05"), False, False, True) is None        # 已完成
    assert f(_t("2026-12-05T08:30"), False, False, False) is None       # 週六


def test_final_boot_catchup_runs_and_skips_holiday(monkeypatch):
    import data_fetcher
    ran = []
    monkeypatch.setattr(sj, "job_premarket_scan", lambda: ran.append("scan"))
    monkeypatch.setattr(sj, "job_consensus_fallback", lambda recheck=0: ran.append("fallback"))
    monkeypatch.setattr(sj, "_alert_once", lambda *a, **k: True)
    monkeypatch.setattr(sj, "_final_catchup_action", lambda *a: "scan")
    monkeypatch.setattr(data_fetcher, "get_market_session", lambda *a, **k: {"session": "holiday"})
    sj.job_final_boot_catchup()
    assert ran == []                                                     # 休市日不跑
    monkeypatch.setattr(data_fetcher, "get_market_session", lambda *a, **k: {"session": "pre"})
    sj.job_final_boot_catchup()
    monkeypatch.setattr(sj, "_final_catchup_action", lambda *a: "fallback")
    sj.job_final_boot_catchup()
    assert ran == ["scan", "fallback"]


def test_final_boot_catchup_scheduled_after_old_lease_expires():
    from _appsrc import app_source
    src = app_source()
    i = src.index("scheduler.add_job(job_final_boot_catchup")
    assert "timedelta(seconds=370)" in src[i:i + 200]
    assert 370 > scanner_mod.LEASE_TTL_SEC + 120


# ───────── SYS-02 ─────────
def test_mark_orphan_backtests(monkeypatch):
    import app as A
    store.set_meta("full_backtest_progress", {"status": "running", "done": 3, "total": 50})
    store.set_meta("compare_backtest_progress", {"status": "running", "done": 1, "total": 9})
    store.set_meta("portfolio_backtest_progress", {"status": "done"})
    old = (datetime.now(timezone.utc) - timedelta(minutes=30)).isoformat()
    with store._conn() as conn:
        conn.execute("UPDATE meta SET updated_at=? WHERE key IN ('full_backtest_progress','portfolio_backtest_progress')", (old,))
    marked = A._mark_orphan_backtests()
    assert marked == ["full_backtest_progress"]                          # compare 剛更新過：可能另一台在跑，不動
    p = store.get_meta("full_backtest_progress")
    assert p["status"] == "error" and p["orphaned"] and p["done"] == 3
    assert store.get_meta("portfolio_backtest_progress")["status"] == "done"
    # 本程序正在跑的不動
    store.set_meta("full_backtest_progress", {"status": "running"})
    with store._conn() as conn:
        conn.execute("UPDATE meta SET updated_at=? WHERE key='full_backtest_progress'", (old,))
    A._full_backtest_running.set()
    try:
        assert "full_backtest_progress" not in A._mark_orphan_backtests()
    finally:
        A._full_backtest_running.clear()
    for k in ("full_backtest_progress", "compare_backtest_progress", "portfolio_backtest_progress"):
        store.delete_meta(k)


def test_watchdog_lease_held_by_other_does_not_consume_autoretry(monkeypatch):
    import data_fetcher
    from scanner import scanner
    today = datetime.now(sj.TZ_TAIPEI).strftime("%Y-%m-%d")
    monkeypatch.setattr(data_fetcher, "get_market_session", lambda *a, **k: {"session": "post"})
    monkeypatch.setattr(sj, "_close_scan_done", lambda d: False)
    monkeypatch.setattr(type(scanner), "is_scanning", property(lambda self: False), raising=False)
    tried, rechecks = [], []
    monkeypatch.setattr(sj, "_try_autoretry_scan", lambda *a: tried.append(a) or True)
    monkeypatch.setattr(sj, "_watchdog_busy_recheck", lambda d, n=0: rechecks.append((d, n)))
    assert store.acquire_lease(f"scan:{today}:1630", "other-instance", 600)
    sj.job_scan_watchdog()
    assert tried == [] and rechecks == [(today, 0)]
    store.release_lease(f"scan:{today}:1630", "other-instance")
    sj.job_scan_watchdog()
    assert len(tried) == 1


def test_addon_watchdog_lease_held_does_not_use_daily_retry(monkeypatch):
    import data_fetcher
    from scanner import scanner
    today = datetime.now(sj.TZ_TAIPEI).strftime("%Y-%m-%d")
    monkeypatch.setattr(data_fetcher, "get_market_session", lambda *a, **k: {"session": "post"})
    monkeypatch.setattr(type(scanner), "is_scanning", property(lambda self: False), raising=False)
    jobs, ran = [], []
    monkeypatch.setattr(sj.scheduler, "add_job", lambda *a, **k: jobs.append(k))
    monkeypatch.setattr(sj, "job_addon_scan", lambda *a, **k: ran.append(a))
    monkeypatch.setattr(sj, "_alert_once", lambda *a, **k: True)
    with store._conn() as conn:
        conn.execute("DELETE FROM notice_log WHERE k=?", (f"addon_watchdog:{today}:1830",))
    assert store.acquire_lease(f"scan:{today}:1830", "other-instance", 600)
    sj.job_addon_watchdog("1830")
    assert ran == [] and jobs and jobs[0]["args"] == ["1830", 1]
    store.release_lease(f"scan:{today}:1830", "other-instance")
    sj.job_addon_watchdog("1830", attempt=1)                           # 那台沒跑完：這時才用掉當天唯一一次補跑
    assert len(ran) == 1


# ───────── Codex 第 1 輪審查修正 ─────────
class _FakeLease:
    lost = False


def test_persist_stops_when_lease_lost_midway(monkeypatch, alerts):
    """R1#2：背景續約判定失去執行權後，其餘訊號不入帳（也不算入帳失敗）。"""
    eng = TWScanEngine()
    eng._lease = _FakeLease()
    saved = []

    def fake_save(s):
        saved.append(s["id"])
        eng._lease.lost = True
        return True
    monkeypatch.setattr(store, "save_signal", fake_save)
    monkeypatch.setattr(store, "add_event", lambda *a, **k: None)
    out = eng._persist_final_signals([_sig("l-a"), _sig("l-b", "2317.TW")])
    assert saved == ["l-a"] and [s["id"] for s in out] == ["l-a"]
    assert eng._persist_aborted and eng._last_unsaved == []


def test_push_loops_stop_when_lease_lost(monkeypatch, alerts):
    import telegram_bot
    eng = TWScanEngine()
    eng._lease = _FakeLease()
    eng._lease.lost = True
    called = []
    monkeypatch.setattr(telegram_bot, "push_signal", lambda *a, **k: called.append(1) or {"any_ok": True})
    monkeypatch.setattr(scanner_mod.time, "sleep", lambda s: None)
    store.delete_meta("premarket_sent_date")
    assert eng._push_premarket([_sig("x-a")], {}, slot="0820", resume=True) == "error"
    assert eng._push_signals([_sig("x-a")], {}, {"scanned": 1}) == "error"
    assert called == []


def test_pending_recipients_count_as_partial(monkeypatch, alerts):
    """R1#4：帳本裡仍有收件人待送（可重試／他台送出中）→ partial，保留待推播標記並列名。"""
    import delivery
    import telegram_bot
    monkeypatch.setattr(delivery, "deliver", lambda *a, **k: {"any_ok": True, "owner_ok": True, "owner_configured": True,
                                                             "unknown": 0, "rejected": 0, "accepted": 1, "pending": 2})
    assert telegram_bot.push_signal(_sig("q-a"), occurrence="x:final")["pending"] == 2
    eng = TWScanEngine()
    monkeypatch.setattr(telegram_bot, "push_signal", lambda sig, occurrence=None, public_only=False:
                        {"any_ok": True, "owner_ok": True, "pending": 1 if sig["id"] == "q-b" else 0})
    monkeypatch.setattr(scanner_mod.time, "sleep", lambda s: None)
    sigs = [_sig("q-a"), _sig("q-b", "2317.TW")]
    assert eng._push_premarket(sigs, {}, slot="0820", resume=True) == "partial"
    assert [s["id"] for s in eng._unpushed_targets(sigs, "partial")] == ["q-b"]
    assert eng._push_signals(sigs, {}, {"scanned": 2}) == "partial"


def test_renew_timeout_measured_after_db_call_returns(monkeypatch, alerts):
    """R1#2：資料庫呼叫卡很久才失敗時，以返回後的時間判斷是否超過期限。"""
    clock = {"t": 1000.0}
    monkeypatch.setattr(scanner_mod, "_mono", lambda: clock["t"])
    lease = _RunLease("t:slow")
    assert lease.acquire()
    lease._stop.set()

    def slow_error(*a):
        clock["t"] += 170
        return "error"
    monkeypatch.setattr(store, "renew_lease_status", slow_error)
    assert lease.still_held() is False and lease.lost
    store.release_lease("t:slow", lease.holder)


def test_long_hold_alert_retried_when_not_delivered(monkeypatch, alerts):
    """R1#12：告警沒送出 → 撤銷去重登記，下一次續約再試。"""
    import telegram_bot
    clock = {"t": 0.0}
    monkeypatch.setattr(scanner_mod, "_mono", lambda: clock["t"])
    ok = {"v": False}
    sent = []
    monkeypatch.setattr(telegram_bot, "send_alert", lambda m, *a, **k: (sent.append(m) or True) if ok["v"] else False)
    lease = _RunLease("t:long2")
    assert lease.acquire()
    lease._stop.set()
    clock["t"] = scanner_mod.LEASE_LONG_HOLD_SEC + 1
    lease._check_long_hold()
    assert not sent and not lease._long_alerted
    ok["v"] = True
    lease._check_long_hold()
    lease._check_long_hold()
    assert len(sent) == 1
    store.release_lease("t:long2", lease.holder)


def test_cstate_set_fails_closed_on_read_error(monkeypatch):
    """R1#3：讀不到既有定案狀態時不覆寫、回 False。"""
    eng = TWScanEngine()
    tgt = "2099-01-07"
    store.set_meta(f"consensus_state:{tgt}", {"state": "decided", "signals": [{"id": "keep"}]})
    real = store.read_meta
    monkeypatch.setattr(store, "read_meta", lambda k: ("error", None) if k.startswith("consensus_state:") else real(k))
    assert eng._cstate_set(tgt, "pending_push") is False
    monkeypatch.setattr(store, "read_meta", real)
    assert store.get_meta(f"consensus_state:{tgt}")["signals"] == [{"id": "keep"}]
    store.delete_meta(f"consensus_state:{tgt}")


def test_mark_done_failure_keeps_pending_push(monkeypatch):
    """R1#3：consensus_done 寫不進去 → 不標 done，狀態留在待推播。"""
    eng = TWScanEngine()
    tgt = "2099-01-08"
    for k in (f"consensus_done:{tgt}", f"consensus_state:{tgt}"):
        store.delete_meta(k)
    eng._last_unsaved = []
    real = store.set_meta
    monkeypatch.setattr(store, "set_meta", lambda k, v: False if k.startswith("consensus_done:") else real(k, v))
    assert eng._cstate_after_push(tgt, "final", "sent", ["A"]) == "pending_push"
    monkeypatch.setattr(store, "set_meta", real)
    assert store.get_meta(f"consensus_state:{tgt}")["state"] == "pending_push"
    assert not store.get_meta(f"consensus_done:{tgt}")
    store.delete_meta(f"consensus_state:{tgt}")


def test_decided_write_failure_aborts_final_scan(monkeypatch, alerts):
    """R1#3：定案結果寫不進去 → 本次 08:20 不入帳、不推播、不寫完成標記；記 state_write_error。"""
    eng = TWScanEngine()

    def impl():
        raise scanner_mod.FinalStateWriteError("x")
    monkeypatch.setattr(eng, "_run_daily_scan_impl", impl)
    monkeypatch.setattr(eng, "_final_already_decided", lambda s: False)
    store.delete_meta(f"scan_slot_done:{_today()}:0820")
    assert eng.run_daily_scan(mode="premarket") is None
    assert eng.last_skip_reason == "state_write_error"
    assert not store.get_meta(f"scan_slot_done:{_today()}:0820") and not eng.is_scanning
    import inspect
    src = inspect.getsource(TWScanEngine._run_daily_scan_impl)
    assert src.index("raise FinalStateWriteError") < src.index("_push_pending_mark(run_id, self._slot")
    fb = inspect.getsource(TWScanEngine.run_consensus_fallback)
    assert fb.index('"state_write_error"') < fb.index("self._persist_final_signals(final)")


def test_fallback_state_read_error_rechecks(monkeypatch, alerts):
    """R1#3：讀不到定案狀態 → 不動作，記待複查。"""
    eng, tgt, pushes = _prep_fallback(monkeypatch, {"state": "pending_push", "signals": []})
    real = store.read_meta
    monkeypatch.setattr(store, "read_meta", lambda k: ("error", None) if k.startswith("consensus_state:") else real(k))
    r = eng.run_consensus_fallback()
    assert r == {"ok": False, "reason": "state_read_error"} and not pushes and sj._final_recheck_needed(r)
    assert not eng.is_scanning


def test_resume_lease_lost_during_push_does_not_mark_done(monkeypatch, alerts):
    eng0 = TWScanEngine()
    tgt0 = eng0.target_session()
    a = _sig("ll-a", "2330.TW", tgt0)
    _del_signals("ll-a")
    assert store.save_signal(a)
    eng, tgt, pushes = _prep_fallback(monkeypatch, {"state": "pending_push", "mode": "final", "run_id": "run-ll",
                                                     "signals": [a], "unsaved": []})

    def push_then_lose(signals, stats, reminders=None, slot="0820", resume=False):
        eng._lease.lost = True
        return "error"
    monkeypatch.setattr(eng, "_push_premarket", push_then_lose)
    r = eng.run_consensus_fallback()
    assert r["reason"] == "lease_lost" and not store.get_meta(f"consensus_done:{tgt}")
    assert store.get_meta(f"consensus_state:{tgt}")["state"] == "pending_push"
    _del_signals("ll-a")
    store.delete_meta(f"consensus_state:{tgt}")


def test_final_scan_not_rerun_when_state_exists(monkeypatch, alerts):
    """R1#5：已有定案狀態（或讀不到）時，開機補跑／看門狗的 08:20 掃描不重新定案。"""
    import config
    monkeypatch.setitem(config.SESSION_CONSENSUS, "enabled", True)
    eng = TWScanEngine()
    tgt = "2099-01-09"
    monkeypatch.setattr(eng, "target_session", lambda now=None: tgt)
    ran = []
    monkeypatch.setattr(eng, "_run_daily_scan_impl", lambda: ran.append(1) or {"ok": True})
    store.delete_meta(f"scan_slot_done:{_today()}:0820")
    store.delete_meta(f"consensus_done:{tgt}")
    store.set_meta(f"consensus_state:{tgt}", {"state": "decided", "signals": []})
    assert eng.run_daily_scan(mode="premarket") is None and ran == [] and eng.last_skip_reason == "final_decided"
    store.delete_meta(f"consensus_state:{tgt}")
    real = store.read_meta
    monkeypatch.setattr(store, "read_meta", lambda k: ("error", None) if k.startswith("consensus_") else real(k))
    assert eng.run_daily_scan(mode="premarket") is None and ran == []
    monkeypatch.setattr(store, "read_meta", real)
    store.set_meta(f"consensus_state:{tgt}", {"state": "decided", "signals": []})
    assert eng._final_already_decided("0600") is False                          # 其他場次不受影響
    store.delete_meta(f"consensus_state:{tgt}")
    assert eng._final_already_decided("0820") is False                          # 沒有狀態 → 照常定案


def test_final_rechecking_keeps_status_running_until_window_end():
    """R1#9：08:55 備援記了待複查（或狀態待續做）時，09:30 前首頁顯示處理中、心跳不報 finalize_missing。"""
    import app as A
    t = datetime(2026, 12, 7, 9, 10, tzinfo=sj.TZ_TAIPEI)
    vals = {"consensus_recheck:2026-12-07": {"n": 2}}
    assert A._final_rechecking(vals.get, "2026-12-07", t) is True
    assert A._final_rechecking({"consensus_state:2026-12-07": {"state": "pending_push"}}.get, "2026-12-07", t) is True
    assert A._final_rechecking({}.get, "2026-12-07", t) is False
    assert A._final_rechecking(vals.get, "2026-12-07", t.replace(minute=40)) is False


def test_addon_watchdog_refunds_claim_when_lease_taken_during_rerun(monkeypatch):
    """R1#10：查完到補跑之間另一台搶先取得執行權 → 退回當天唯一一次補跑，稍後再查。"""
    import data_fetcher
    from scanner import scanner
    today = datetime.now(sj.TZ_TAIPEI).strftime("%Y-%m-%d")
    monkeypatch.setattr(data_fetcher, "get_market_session", lambda *a, **k: {"session": "post"})
    monkeypatch.setattr(type(scanner), "is_scanning", property(lambda self: False), raising=False)
    monkeypatch.setattr(sj, "_scan_lease_busy", lambda *a: False)
    monkeypatch.setattr(sj, "_alert_once", lambda *a, **k: True)
    jobs = []
    monkeypatch.setattr(sj.scheduler, "add_job", lambda *a, **k: jobs.append(k))
    monkeypatch.setattr(sj, "job_addon_scan", lambda *a, **k: setattr(scanner, "last_skip_reason", "lease_held"))
    key = f"addon_watchdog:{today}:2200"
    with store._conn() as conn:
        conn.execute("DELETE FROM notice_log WHERE k=?", (key,))
    store.delete_meta(f"scan_slot_done:{today}:2200")
    sj.job_addon_watchdog("2200")
    assert jobs and jobs[0]["args"] == ["2200", 1]
    assert store.claim_notice(key, 60)                                  # 登記已退回
    store.release_notice(key)
    scanner.last_skip_reason = None


def test_autoretry_refunded_when_lease_held(monkeypatch):
    from scanner import scanner
    today = "2099-01-10"
    store.set_meta("scan_autoretry", {"date": today, "n": 1})
    monkeypatch.setattr(sj, "job_daily_scan", lambda: setattr(scanner, "last_skip_reason", "lease_held"))
    sj._autoretry_run(today)
    assert store.get_meta("scan_autoretry")["n"] == 0
    monkeypatch.setattr(sj, "job_daily_scan", lambda: setattr(scanner, "last_skip_reason", None))
    store.set_meta("scan_autoretry", {"date": today, "n": 1})
    sj._autoretry_run(today)
    assert store.get_meta("scan_autoretry")["n"] == 1
    store.delete_meta("scan_autoretry")


def test_new_system_alerts_are_owner_private(monkeypatch):
    """R1#13：新增的系統告警只給站主本人（不送其他管理員）。"""
    import telegram_bot
    calls = []
    monkeypatch.setattr(telegram_bot, "send_alert", lambda m, lvl="info", **k: calls.append(k) or True)
    with store._conn() as conn:
        conn.execute("DELETE FROM notice_log WHERE k=?", ("alert:p0-private-test",))
    assert sj._alert_once("p0-private-test", "x", "warning", private=True)
    assert calls == [{"private": True}]
    import inspect
    src = inspect.getsource(sj)
    for key in ('f"consensus_fallback_busy:{target}"', 'f"final_boot_catchup:{today}"'):
        seg = src[src.index(key):src.index(key) + 600]
        assert "private=True" in seg, key
    assert 'send_alert(msg, "warning", private=True)' in inspect.getsource(TWScanEngine._lease_fence)


# ───────── Codex 第 2 輪審查修正 ─────────
def test_lease_overdue_without_renew_returning(monkeypatch, alerts):
    """R2#1：背景續約卡在資料庫呼叫（lost 還沒設）時，逾期即視為失去執行權，推播（含摘要）一律不送。"""
    clock = {"t": 1000.0}
    monkeypatch.setattr(scanner_mod, "_mono", lambda: clock["t"])
    lease = _RunLease("t:stuck")
    assert lease.acquire()
    lease._stop.set()
    eng = TWScanEngine()
    eng._lease = lease
    assert eng._lease_lost() is False
    clock["t"] += scanner_mod.LEASE_TTL_SEC - scanner_mod.LEASE_SAFETY_SEC
    assert eng._lease_lost() is True and lease.lost
    sent = []
    import telegram_bot
    monkeypatch.setattr(telegram_bot, "send_alert", lambda m, *a, **k: sent.append(m) or True)
    assert eng._push_premarket([], {"consensus_text": "摘要"}, slot="0820") == "error"
    assert eng._push_signals([], {}, {}) == "error" and sent == []
    eng._lease = None
    store.release_lease("t:stuck", lease.holder)


def test_fallback_cands_read_error_rechecks(monkeypatch, alerts):
    """R2#2：讀候選遇資料庫錯誤 → 不當成沒有候選、不改用較舊候選，回可複查原因。"""
    import config
    monkeypatch.setitem(config.SESSION_CONSENSUS, "enabled", True)
    eng = TWScanEngine()
    tgt = eng.target_session()
    for k in (f"consensus_done:{tgt}", f"consensus_state:{tgt}"):
        store.delete_meta(k)
    store.set_meta(f"session_cands:{tgt}:2200", {"signals": [_sig("old")]})
    real = store.read_meta
    monkeypatch.setattr(store, "read_meta", lambda k: ("error", None) if k.endswith(":0600") else real(k))
    r = eng.run_consensus_fallback()
    assert r == {"ok": False, "reason": "cands_read_error"} and sj._final_recheck_needed(r)
    assert not store.get_meta(f"consensus_state:{tgt}") and not eng.is_scanning
    store.delete_meta(f"session_cands:{tgt}:2200")


def test_fallback_consensus_calc_failure_is_not_zero_signal_done(monkeypatch, alerts):
    """R2#3：綜合定案計算失敗 → 回可複查原因，不寫定案狀態、不寫 consensus_done。"""
    import config
    monkeypatch.setitem(config.SESSION_CONSENSUS, "enabled", True)
    eng = TWScanEngine()
    tgt = eng.target_session()
    for k in (f"consensus_done:{tgt}", f"consensus_state:{tgt}"):
        store.delete_meta(k)
    store.set_meta(f"session_cands:{tgt}:0600", {"signals": [_sig("c-a", "2330.TW", tgt, "sell")], "base_cap": 2})
    monkeypatch.setattr(eng, "_risk_gate", lambda st: {"skip": False, "msgs": []})
    monkeypatch.setattr(store, "read_pending_signals", lambda: ("ok", []))
    monkeypatch.setattr(eng, "_consensus_run", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("shadow_selection down")))
    r = eng.run_consensus_fallback()
    assert r == {"ok": False, "reason": "consensus_calc_error"} and sj._final_recheck_needed(r)
    assert not store.get_meta(f"consensus_done:{tgt}") and not store.get_meta(f"consensus_state:{tgt}")
    store.delete_meta(f"session_cands:{tgt}:0600")
    import inspect
    src = inspect.getsource(TWScanEngine._run_daily_scan_impl)
    assert '_final_st = "calc_error"' in src                             # 08:20 主流程：完成標記帶 calc_error
    import app as A
    assert A._slot_done_finalized({"sent": 0, "final_state": "calc_error"}) is None


def test_resume_keeps_ledger_planned_signal_despite_pref_change(monkeypatch, alerts):
    """R2#4：08:20 已排入帳本的訊號，之後通知偏好改成會過濾它，續做仍照帳本續送（不被略過卻算推完）。"""
    import delivery
    import telegram_bot
    eng = TWScanEngine()
    pushed = []
    monkeypatch.setattr(eng, "_apply_notify_prefs", lambda sigs: [s for s in sigs if s["ticker"] != "2317.TW"])
    monkeypatch.setattr(delivery, "planned_subjects", lambda occ, kind="signal": {"2317.TW:buy"})
    rc_owner = [{"recipient_key": "owner", "roles": ["owner"]}]
    monkeypatch.setattr(delivery, "planned_recipients", lambda occ, kind, sub: rc_owner)
    monkeypatch.setattr(telegram_bot, "push_signal", lambda sig, occurrence=None, public_only=False, recipients=None:
                        pushed.append((sig["ticker"], recipients)) or {"any_ok": True})
    monkeypatch.setattr(scanner_mod.time, "sleep", lambda s: None)
    sigs = [_sig("pf-a"), _sig("pf-b", "2317.TW"), _sig("pf-c", "2454.TW")]
    assert eng._push_premarket(sigs, {}, slot="0820", resume=True) == "sent"
    # 帳本已排入的照原收件人續送（R3#2）；其餘依目前偏好、照原順序
    assert pushed == [("2330.TW", None), ("2317.TW", rc_owner), ("2454.TW", None)]
    pushed[:] = [p[0] for p in pushed]
    pushed.clear()
    store.delete_meta("premarket_sent_date")
    assert eng._push_premarket(sigs, {}, slot="0820") == "sent" and "2317.TW" not in pushed   # 一般模式照偏好


def test_planned_subjects_reads_ledger():
    import delivery
    delivery.ensure_table()
    occ = "2099-01-11:final"
    with store._conn() as conn:
        conn.execute("DELETE FROM notification_deliveries WHERE occurrence_key=?", (occ,))
    delivery.plan(occ, "signal", "2330.TW:buy", "x", [{"recipient_key": "c1", "roles": ["channel"]}])
    assert delivery.planned_subjects(occ) == {"2330.TW:buy"}
    with store._conn() as conn:
        conn.execute("DELETE FROM notification_deliveries WHERE occurrence_key=?", (occ,))


def test_resume_uses_fresh_reconcile_batch_id(monkeypatch, alerts):
    """R2#8：續做用自己的對帳批次號，上一輪同批次的告警去重不會壓掉這次的未推播通知。"""
    eng0 = TWScanEngine()
    tgt0 = eng0.target_session()
    a = _sig("rb-a", "2330.TW", tgt0)
    _del_signals("rb-a")
    assert store.save_signal(a)
    eng, tgt, pushes = _prep_fallback(monkeypatch, {"state": "pending_push", "mode": "final", "run_id": "run-rb",
                                                     "signals": [a], "unsaved": []})
    marks, clears = [], []
    monkeypatch.setattr(scanner_mod, "_push_pending_mark", lambda rid, slot, sigs: marks.append(rid))
    monkeypatch.setattr(scanner_mod, "_push_pending_clear", lambda rid: clears.append(rid))
    eng.run_consensus_fallback()
    assert marks and marks[0].startswith("run-rb-r") and marks[0] != "run-rb"
    assert "run-rb" in clears and marks[0] in clears                   # R3#4：原批次標記由續做批次接手後清除
    _del_signals("rb-a")
    store.delete_meta(f"consensus_state:{tgt}")


def test_last_skip_reason_is_per_thread():
    """R2#9：略過原因每個執行緒各自一份，別的觸發不會覆蓋看門狗要讀的結果。"""
    import threading
    eng = TWScanEngine()
    eng.last_skip_reason = "lease_held"
    seen = []
    t = threading.Thread(target=lambda: (setattr(eng, "last_skip_reason", None), seen.append(eng.last_skip_reason)))
    t.start()
    t.join()
    assert seen == [None] and eng.last_skip_reason == "lease_held"
    eng.last_skip_reason = None


def test_addon_watchdog_last_attempt_still_refunds(monkeypatch):
    import data_fetcher
    from scanner import scanner
    today = datetime.now(sj.TZ_TAIPEI).strftime("%Y-%m-%d")
    monkeypatch.setattr(data_fetcher, "get_market_session", lambda *a, **k: {"session": "post"})
    monkeypatch.setattr(type(scanner), "is_scanning", property(lambda self: False), raising=False)
    monkeypatch.setattr(sj, "_scan_lease_busy", lambda *a: False)
    monkeypatch.setattr(sj, "_alert_once", lambda *a, **k: True)
    jobs = []
    monkeypatch.setattr(sj.scheduler, "add_job", lambda *a, **k: jobs.append(k))
    monkeypatch.setattr(sj, "job_addon_scan", lambda *a, **k: setattr(scanner, "last_skip_reason", "lease_held"))
    key = f"addon_watchdog:{today}:2200"
    with store._conn() as conn:
        conn.execute("DELETE FROM notice_log WHERE k=?", (key,))
    store.delete_meta(f"scan_slot_done:{today}:2200")
    sj.job_addon_watchdog("2200", attempt=3)
    assert jobs == [] and store.claim_notice(key, 60)                   # 不再排重查，但額度退回
    store.release_notice(key)
    scanner.last_skip_reason = None


def test_save_signal_blocks_dup_while_migration_not_ready(monkeypatch):
    """R2#10：唯一索引還沒建好（本機也寫 NULL）時，同進場日同檔同方向的第二筆仍被擋下。"""
    _del_signals("m-1", "m-2")
    monkeypatch.setattr(store, "signal_session_key_ready", lambda: False)
    assert store.save_signal(_sig("m-1", "1101.TW", "2099-01-12"))
    assert store.save_signal(_sig("m-2", "1101.TW", "2099-01-12")) is False
    assert store.signal_session_taken(_sig("m-2", "1101.TW", "2099-01-12")) is True
    assert store.save_signal(_sig("m-1", "1101.TW", "2099-01-12"))            # 同 id 更新照常
    _del_signals("m-1", "m-2")


def test_acquire_error_alert_not_throttled_when_undelivered(monkeypatch, alerts):
    """R2#11：取得執行權失敗的告警沒送出 → 不節流，下次再試。"""
    import telegram_bot
    ok = {"v": False}
    sent = []
    monkeypatch.setattr(telegram_bot, "send_alert", lambda m, *a, **k: (sent.append(m) or True) if ok["v"] else False)
    monkeypatch.setattr(store, "acquire_lease_status", lambda *a: "error")
    assert _RunLease("t:acq").acquire() is False and not sent
    ok["v"] = True
    assert _RunLease("t:acq").acquire() is False and len(sent) == 1
    assert _RunLease("t:acq").acquire() is False and len(sent) == 1


# ───────── Codex 第 3 輪審查修正 ─────────
def test_legacy_dup_query_works_before_column_exists(monkeypatch):
    """R3#1：欄位遷移失敗（signals 還沒有 target_session）時，查重查詢不可引用該欄位，否則所有入帳都失敗。"""
    import sqlite3
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("CREATE TABLE signals (id TEXT PRIMARY KEY, ticker TEXT, direction TEXT, generated_at TEXT, raw_json TEXT)")
    conn.execute("INSERT INTO signals VALUES (?,?,?,?,?)", ("o1", "2330.TW", "buy", "2099-01-01T00:00:00+00:00",
                                                          '{"target_session": "2099-01-13"}'))
    monkeypatch.setattr(store, "_sig_ts_col", False)
    assert store._legacy_session_dup(conn, _sig("n1", "2330.TW", "2099-01-13"), "2099-01-13") is True
    assert store._legacy_session_dup(conn, _sig("n1", "2330.TW", "2099-01-14"), "2099-01-14") is False
    monkeypatch.setattr(store, "_sig_ts_col", True)
    with pytest.raises(Exception):
        store._legacy_session_dup(conn, _sig("n1", "2330.TW", "2099-01-13"), "2099-01-13")   # 證明舊寫法會失敗


def test_push_signal_passes_planned_recipients_to_ledger(monkeypatch):
    import delivery
    import telegram_bot
    seen = []
    monkeypatch.setattr(delivery, "deliver", lambda *a, **k: seen.append(k.get("recipients")) or
                        {"any_ok": True, "owner_ok": True, "owner_configured": True, "unknown": 0, "rejected": 0,
                         "accepted": 1, "pending": 0})
    rc = [{"recipient_key": "owner", "roles": ["owner"]}]
    telegram_bot.push_signal(_sig("pr-a"), occurrence="x:final", public_only=True, recipients=rc)
    assert seen == [rc]                                                 # 原收件人優先於目前的「只推自選股」


def test_planned_recipients_reads_roles():
    import delivery
    delivery.ensure_table()
    occ = "2099-01-13:final"
    with store._conn() as conn:
        conn.execute("DELETE FROM notification_deliveries WHERE occurrence_key=?", (occ,))
    delivery.plan(occ, "signal", "2330.TW:buy", "x", [{"recipient_key": "c1", "roles": ["owner", "admin"]}])
    assert delivery.planned_recipients(occ, "signal", "2330.TW:buy") == [{"recipient_key": "c1", "roles": ["owner", "admin"]}]
    with store._conn() as conn:
        conn.execute("DELETE FROM notification_deliveries WHERE occurrence_key=?", (occ,))


def test_unsaved_signal_alert_is_owner_private(monkeypatch):
    """R3#3：入帳失敗告警（含續做路徑）只送站主。"""
    import telegram_bot
    calls = []
    monkeypatch.setattr(telegram_bot, "send_alert", lambda m, *a, **k: calls.append((m, k)) or True)
    monkeypatch.setattr(store, "save_signal", lambda s: False)
    monkeypatch.setattr(store, "signal_session_taken", lambda s: False)
    eng = TWScanEngine()
    assert eng._persist_final_signals([_sig("us-a")]) == []
    assert calls and all(k.get("private") is True for _, k in calls)


def test_final_window_end_includes_seconds(monkeypatch):
    """R3#5：09:30:30 已過時窗：不開機補做、不排複查、延遲執行的複查不開始定案。"""
    f = sj._final_catchup_action
    assert f(_t("2026-12-07T09:30"), True, True, False) == "fallback"
    assert f(datetime(2026, 12, 7, 9, 30, 30, tzinfo=sj.TZ_TAIPEI), True, True, False) is None
    import data_fetcher
    from scanner import scanner
    monkeypatch.setattr(data_fetcher, "get_market_session", lambda *a, **k: {"session": "pre"})
    ran, al = [], []
    monkeypatch.setattr(scanner, "run_consensus_fallback", lambda: ran.append(1) or {"ok": False, "reason": "busy"})
    monkeypatch.setattr(sj, "_alert_once", lambda *a, **k: al.append(a) or True)
    monkeypatch.setattr(sj, "_final_window_end_dt", lambda now: now - timedelta(seconds=1))
    sj.job_consensus_fallback(recheck=2)
    assert ran == [] and al
    import app as A
    t = datetime(2026, 12, 7, 9, 30, 30, tzinfo=sj.TZ_TAIPEI)
    monkeypatch.undo()
    assert A._final_rechecking({"consensus_recheck:2026-12-07": {"n": 1}}.get, "2026-12-07", t) is False
