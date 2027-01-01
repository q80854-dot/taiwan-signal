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


@pytest.fixture(autouse=True)
def _no_recipient_gate(monkeypatch):
    """這個檔案測投遞帳本的機制（認領、重試、補送），收件人是測試自訂的；
    「只給站主」的收件人政策檢查另見 tests/test_privacy_planb_1206.py。"""
    import delivery as _d
    monkeypatch.setattr(_d, "allowed_recipient_keys", lambda: None)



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
    for k in (f"consensus_done:{tgt}", f"consensus_state:{tgt}"):
        store.delete_meta(k)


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
    monkeypatch.setattr(telegram_bot, "push_signal", lambda sig, occurrence=None, public_only=False, guard=None:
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
    monkeypatch.setattr(telegram_bot, "push_signal", lambda sig, occurrence=None, public_only=False, guard=None:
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
    fb = inspect.getsource(TWScanEngine._run_consensus_fallback_inner)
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
    monkeypatch.setattr(telegram_bot, "push_signal", lambda sig, occurrence=None, public_only=False, recipients=None, guard=None:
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
    now = datetime.now(timezone.utc).isoformat()   # 舊格式重複檢查只看近 5 天；固定日期會在 5 天後失效

    def sig(tid):
        return dict(_sig(tid, "1101.TW", "2099-01-12"), generated_at=now)
    assert store.save_signal(sig("m-1"))
    assert store.save_signal(sig("m-2")) is False
    assert store.signal_session_taken(sig("m-2")) is True
    assert store.save_signal(sig("m-1"))            # 同 id 更新照常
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


# ───────── 獨立複審 R4：推播結果已是終局時，定案照樣完成 ─────────
def _ledger_env(monkeypatch, results):
    """真實投遞帳本＋假的 Telegram 傳送。results：訊號名稱 → 依序回傳的結果（用完沿用最後一個）。回傳每檔實際送出次數。"""
    import delivery
    import config
    monkeypatch.setitem(config.SESSION_CONSENSUS, "enabled", True)
    monkeypatch.setattr(delivery, "resolve_signal_recipients",
                        lambda: [{"recipient_key": "owner-r4", "roles": ["owner"]}])
    sends = {}

    def fake_send(chat, text, parse_mode="HTML"):
        name = next(n for n in results if n in text)
        i = sends.get(name, 0)
        sends[name] = i + 1
        seq = results[name]
        return dict(seq[min(i, len(seq) - 1)])
    monkeypatch.setattr(delivery, "send_once", fake_send)
    monkeypatch.setattr(scanner_mod.time, "sleep", lambda s: None)
    eng = TWScanEngine()
    monkeypatch.setattr(eng, "_apply_notify_prefs", lambda s: s)
    tgt = eng.target_session()
    occ = eng._occurrence("0820")
    delivery.ensure_table()
    with store._conn() as conn:
        conn.execute("DELETE FROM notification_deliveries WHERE occurrence_key=? AND subject_key LIKE '99%'", (occ,))
    for k in (f"consensus_done:{tgt}", f"consensus_state:{tgt}", "premarket_sent_date"):
        store.delete_meta(k)
    with store._conn() as conn:
        conn.execute("DELETE FROM notice_log WHERE k LIKE ?", (f"push_notice:{tgt}:%",))
    return eng, tgt, occ, sends


def _r4sig(tid, code, name, tgt):
    s = _sig(tid, f"{code}.TW", tgt)
    s.update(code=code, name=name)
    return s


def _r4_cleanup(occ, *ids):
    _del_signals(*ids)
    with store._conn() as conn:
        conn.execute("DELETE FROM notification_deliveries WHERE occurrence_key=? AND subject_key LIKE '99%'", (occ,))


def test_r4_owner_only_unknown_is_terminal_done_and_alerts_once(monkeypatch, alerts):
    """(a) 只送站主、那一則回 unknown（帳本不會重送）→ 推播回 terminal、定案直接 done（push=partial），不進入複查；
    續做重跑也不再重送、終局告警與 ❔ 告警各只發一次。"""
    eng, tgt, occ, sends = _ledger_env(monkeypatch, {"甲測": [{"result": "unknown", "error": "read_timeout"}]})
    a = _r4sig("r4a-1", "9911", "甲測", tgt)
    st = eng._push_premarket([a], {}, slot="0820")
    assert st == "terminal" and eng._last_terminal == ["甲測（9911）"]
    eng._last_unsaved = []
    assert eng._cstate_after_push(tgt, "final", st, ["9911.TW"]) == "done"
    done = store.get_meta(f"consensus_done:{tgt}")
    assert done["push"] == "partial" and store.get_meta(f"consensus_state:{tgt}")["state"] == "done"
    import app as A
    assert A._slot_done_finalized({"sent": 1, "final_state": "done"})               # 首頁／心跳：已定案
    assert not sj._final_recheck_needed({"ok": True, "final_state": "done"})
    assert eng.run_consensus_fallback() is None                                      # 08:55：已完成，不續做、不複查
    eng._push_terminal_notice(st, "0820")
    eng._push_terminal_notice(st, "0820")
    assert eng._push_premarket([a], {}, slot="0820", resume=True) == "terminal"      # 再跑一次（例如續做）
    eng._push_terminal_notice("terminal", "0820")
    assert sends == {"甲測": 1}                                                       # 帳本 unknown 不重送
    assert sum("沒有確認送達任何收件人" in m for m in alerts) == 1
    assert sum(m.startswith("❔") for m in alerts) == 1
    _r4_cleanup(occ, "r4a-1")


def test_r4_main_path_0820_unknown_marks_done(monkeypatch):
    """(a) 08:20 主流程端到端：唯一收件人回 unknown → 場次完成標記 final_state=done、consensus_done push=partial。"""
    from tests.test_consensus_1130 import SCORES, _run, _fake_returns   # noqa: F401
    import tests.test_consensus_1130 as tc
    import tests.test_scan_5x_1129 as t5
    pytest.importorskip("consensus")
    # 借用 test_consensus_1130 的 cons 情境（手動組裝 fixture）
    gen_env = t5.env.__wrapped__(monkeypatch)
    env = next(gen_env)
    gen_cons = tc.cons.__wrapped__(env, monkeypatch)
    cons = next(gen_cons)
    try:
        import telegram_bot as tb
        monkeypatch.setattr(tb, "push_signal", lambda s, **k: cons["pushed"].append(s["ticker"]) or
                            {"any_ok": False, "unknown": 1, "pending": 0, "owner_configured": True, "owner_ok": False})
        today = datetime.now(sj.TZ_TAIPEI).strftime("%Y-%m-%d")
        for _sl in ("1630", "1830", "2200", "0600", "0820"):                     # 其他測試留下的場次完成標記
            store.delete_meta(f"scan_slot_done:{today}:{_sl}")
        store.delete_meta("premarket_sent_date")
        for k in (f"consensus_done:{t5._TARGET}", f"consensus_state:{t5._TARGET}"):
            store.delete_meta(k)
        with store._conn() as conn:
            conn.execute("DELETE FROM notice_log WHERE k LIKE ?", (f"push_notice:{t5._TARGET}:%",))
        for i in range(5):
            _run(cons, i)
        assert cons["pushed"]                                                     # 08:20 有定案訊號
        sd = store.get_meta(f"scan_slot_done:{today}:0820")
        assert sd["final_state"] == "done"
        assert store.get_meta(f"consensus_done:{t5._TARGET}")["push"] == "partial"
        assert sum("沒有確認送達任何收件人" in m for m in cons["alerts"]) == 1
        assert cons["eng"].run_consensus_fallback() is None                      # 不進入複查
        store.delete_meta(f"scan_slot_done:{today}:0820")
    finally:
        for g in (gen_cons, gen_env):
            try:
                next(g)
            except StopIteration:
                pass


def test_r4_empty_recipients_is_terminal_done(monkeypatch, alerts):
    """(b) 依通知偏好沒有任何收件人（只送站主＋只推自選股的非自選股）→ deliver([]) any_ok=False → 終局 → done。"""
    import delivery
    eng, tgt, occ, sends = _ledger_env(monkeypatch, {"乙測": [{"result": "accepted"}]})
    monkeypatch.setattr(delivery, "resolve_signal_recipients", lambda: [])
    st = eng._push_premarket([_r4sig("r4b-1", "9912", "乙測", tgt)], {}, slot="0820")
    assert st == "terminal" and sends == {}
    eng._last_unsaved = []
    assert eng._cstate_after_push(tgt, "final", st, ["9912.TW"]) == "done"
    _r4_cleanup(occ, "r4b-1")


def _r4_resume_state(tgt, sigs):
    for s in sigs:
        assert store.save_signal(s)
    store.set_meta(f"consensus_state:{tgt}", {"state": "pending_push", "mode": "final", "run_id": "run-r4",
                                              "signals": sigs, "unsaved": [], "at": "x"})


def test_r4_pending_recipient_stays_pending_then_resume_done(monkeypatch, alerts):
    """(c) 帳本仍有待送（retryable）→ pending_push；08:55 續做續送成功 → done（push=sent）。"""
    eng, tgt, occ, sends = _ledger_env(monkeypatch, {"丙測": [{"result": "retryable", "error": "http_500_unsent"},
                                                             {"result": "accepted", "message_id": "1"}]})
    c = _r4sig("r4c-1", "9913", "丙測", tgt)
    _del_signals("r4c-1")
    st = eng._push_premarket([c], {}, slot="0820")
    assert st == "partial"
    eng._last_unsaved = []
    assert eng._cstate_after_push(tgt, "final", st, ["9913.TW"]) == "pending_push"
    assert sj._final_recheck_needed({"ok": True, "final_state": "pending_push"})
    _r4_resume_state(tgt, [c])
    r = eng.run_consensus_fallback()
    assert r["final_state"] == "done" and r["push"] == "sent"
    assert store.get_meta(f"consensus_done:{tgt}")["push"] == "sent" and sends == {"丙測": 2}
    _r4_cleanup(occ, "r4c-1")


def test_r4_mixed_terminal_and_retryable_resumes_without_resending_terminal(monkeypatch, alerts):
    """(d) 終局＋可續送混合 → pending_push；續做只續送可續送的那檔，終局那檔不重送 → done（push=partial）；
    續做的告警同一進場日只發一次。"""
    eng, tgt, occ, sends = _ledger_env(monkeypatch, {
        "丁測": [{"result": "unknown", "error": "read_timeout"}],
        "戊測": [{"result": "retryable", "error": "http_500_unsent"}, {"result": "accepted", "message_id": "2"}]})
    d1, d2 = _r4sig("r4d-1", "9914", "丁測", tgt), _r4sig("r4d-2", "9915", "戊測", tgt)
    _del_signals("r4d-1", "r4d-2")
    st = eng._push_premarket([d1, d2], {}, slot="0820")
    assert st == "partial"
    eng._last_unsaved = []
    assert eng._cstate_after_push(tgt, "final", st, []) == "pending_push"
    _r4_resume_state(tgt, [d1, d2])
    r = eng.run_consensus_fallback()
    assert r["final_state"] == "done" and r["push"] == "terminal"
    assert store.get_meta(f"consensus_done:{tgt}")["push"] == "partial"
    assert sends == {"丁測": 1, "戊測": 2}                                           # 終局那檔不重送
    assert sum("沒有確認送達任何收件人" in m and "丁測" in m for m in alerts) == 1
    assert sum(m.startswith("🔁") for m in alerts) == 1
    assert sum(m.startswith("❔") for m in alerts) == 1                              # 08:20 與續做合計一次
    _r4_cleanup(occ, "r4d-1", "r4d-2")


def test_r4_resume_alerts_deduped_across_repeated_resumes(monkeypatch, alerts):
    """續做每 5 分鐘一次、帳本可續送的一直沒送出：🔁、未推播通知同一進場日不重複發。"""
    eng, tgt, occ, sends = _ledger_env(monkeypatch, {"己測": [{"result": "retryable", "error": "http_500_unsent"}]})
    f = _r4sig("r4f-1", "9916", "己測", tgt)
    _del_signals("r4f-1")
    _r4_resume_state(tgt, [f])
    for _ in range(3):
        r = eng.run_consensus_fallback()
        assert r["final_state"] == "pending_push"
    assert sum(m.startswith("🔁") for m in alerts) == 1
    assert sum(m.startswith("🚨") for m in alerts) <= 1
    _r4_cleanup(occ, "r4f-1")
    with store._conn() as conn:
        conn.execute("DELETE FROM notice_log WHERE k LIKE ?", ("alert:unpushed:run-r4%",))


def test_r4_final_already_decided_retries_transient_read_error(monkeypatch):
    """LOW：讀定案狀態遇暫時性錯誤 → 間隔重讀，恢復就照常定案；一直失敗才跳過。"""
    import config
    monkeypatch.setitem(config.SESSION_CONSENSUS, "enabled", True)
    monkeypatch.setattr(scanner_mod, "FINAL_STATE_READ_RETRY_DELAYS", (0, 0))
    eng = TWScanEngine()
    tgt = "2099-01-15"
    monkeypatch.setattr(eng, "target_session", lambda now=None: tgt)
    real = store.read_meta
    calls = {"n": 0}

    def flaky(k):
        if k.startswith("consensus_done:"):
            calls["n"] += 1
            if calls["n"] == 1:
                return ("error", None)
        return real(k)
    monkeypatch.setattr(store, "read_meta", flaky)
    assert eng._final_already_decided("0820") is False and calls["n"] == 2
    monkeypatch.setattr(store, "read_meta", lambda k: ("error", None) if k.startswith("consensus_") else real(k))
    assert eng._final_already_decided("0820") is True


# ───────── Codex 第 5 輪（12/06）──────────
def _ledger_clean():
    import delivery
    delivery.ensure_table()
    with store._conn() as conn:
        conn.execute("DELETE FROM notification_deliveries WHERE occurrence_key LIKE 'r5test:%'")


def test_r5_sweep_converts_legacy_ssl_retryable_to_unknown():
    import delivery
    _ledger_clean()
    delivery.plan("r5test:o", "signal", "2330:buy", "t", [{"recipient_key": "1", "roles": ["owner"]}])
    key = ("r5test:o", "signal", "2330:buy", "1")
    tok = delivery._claim(key)
    delivery._finish(key, tok, {"result": "retryable", "error": "ssl:SSLEOFError"})   # 上線前的舊分類
    delivery.sweep_stale()
    assert delivery.status_of(key) == "unknown"                     # 續做不會依帳本再送
    _ledger_clean()


def test_r6_claim_refuses_legacy_ssl_retryable_written_after_sweep():
    """滾動部署：新實例 sweep 完之後，舊實例才寫入 retryable＋ssl:…，新實例認領時也不得重送。"""
    import delivery
    _ledger_clean()
    delivery.plan("r5test:o6", "signal", "2330:buy", "t", [{"recipient_key": "1", "roles": ["owner"]}])
    key = ("r5test:o6", "signal", "2330:buy", "1")
    delivery.sweep_stale()                                          # 新實例先掃（此時還沒有舊列）
    tok = delivery._claim(key)
    delivery._finish(key, tok, {"result": "retryable", "error": "ssl:SSLEOFError"})   # 舊實例之後才寫入
    assert delivery._claim(key) is None and delivery.status_of(key) == "unknown"
    sent = []
    delivery.deliver("r5test:o6", "signal", "2330:buy", "t", recipients=[{"recipient_key": "1", "roles": ["owner"]}],
                     sender=lambda c, t, pm: sent.append(c) or {"result": "accepted"})
    assert sent == []                                               # deliver 也不會重送
    _ledger_clean()


_R6RC = [{"recipient_key": "1", "roles": ["owner"]}]


def _r6_deliver(occ, sent):
    import delivery
    return delivery.deliver(occ, "signal", "2330:buy", "t", recipients=_R6RC,
                            sender=lambda c, t, pm: sent.append(c) or {"result": "accepted"})


def test_r6_claim_commit_then_lost_response_restored_and_resent_later(monkeypatch):
    import delivery
    _ledger_clean()
    orig = delivery._claim

    def flaky(key, tok=None):
        orig(key, tok)                                              # 提交成功
        raise ConnectionError("回應遺失")
    monkeypatch.setattr(delivery, "_claim", flaky)
    sent = []
    _r6_deliver("r5test:c1", sent)
    key = ("r5test:c1", "signal", "2330:buy", "1")
    assert sent == [] and delivery.status_of(key) == "retryable"     # 用同一個 token 還原，這次不送
    monkeypatch.setattr(delivery, "_claim", orig)
    _r6_deliver("r5test:c1", sent)
    assert sent == ["1"] and delivery.status_of(key) == "accepted"    # 下一輪照常送一次
    _ledger_clean()


def test_r6_claimed_never_transmitted_swept_to_retryable(monkeypatch):
    import delivery
    _ledger_clean()
    delivery.plan("r5test:c2", "signal", "2330:buy", "t", _R6RC)
    key = ("r5test:c2", "signal", "2330:buy", "1")
    assert delivery._claim(key)                                     # 認領後程序就死了（還原也沒做到）
    delivery.sweep_stale(now_ts=time.time() + delivery.SENDING_STALE_SEC + 60)
    assert delivery.status_of(key) == "retryable"                    # 確定沒傳輸：回收，不誤標成結果不明
    sent = []
    _r6_deliver("r5test:c2", sent)
    assert sent == ["1"]
    delivery.plan("r5test:c3", "signal", "2330:buy", "t", _R6RC)
    k3 = ("r5test:c3", "signal", "2330:buy", "1")
    tok = delivery._claim(k3)
    assert delivery._mark_tx(k3, tok)                               # 已進入傳輸才死掉
    delivery.sweep_stale(now_ts=time.time() + delivery.SENDING_STALE_SEC + 60)
    assert delivery.status_of(k3) == "unknown"                       # 可能已送出：不自動重送
    assert not delivery._mark_tx(k3, tok)                           # 被回收後，原認領者醒來也不能再傳
    _ledger_clean()


def test_r6_mark_tx_failure_means_no_send(monkeypatch):
    import delivery
    _ledger_clean()
    monkeypatch.setattr(delivery, "_mark_tx", lambda key, tok: (_ for _ in ()).throw(OSError("db")))
    sent = []
    _r6_deliver("r5test:c4", sent)
    assert sent == [] and delivery.status_of(("r5test:c4", "signal", "2330:buy", "1")) == "retryable"
    _ledger_clean()


def test_r5_deliver_guard_stops_before_next_recipient_and_unclaims(monkeypatch):
    import delivery
    _ledger_clean()
    rc = [{"recipient_key": "1", "roles": ["owner"]}, {"recipient_key": "2", "roles": ["paid"]}]
    sent, state = [], {"ok": True}

    def sender(chat, text, pm):
        sent.append(chat)
        state["ok"] = False                     # 第一位傳輸途中續約逾時
        return {"result": "accepted", "message_id": "9"}
    r = delivery.deliver("r5test:g1", "signal", "2330:buy", "t", recipients=rc, sender=sender,
                         guard=lambda: state["ok"])
    assert sent == ["1"]                                             # 第二位不送
    assert delivery.status_of(("r5test:g1", "signal", "2330:buy", "2")) == "pending"
    assert r["pending"] == 1
    # 搶到後、傳輸前才失效：還原成 retryable，留給持有執行權的實例
    calls = {"n": 0}

    def flip():
        calls["n"] += 1
        return calls["n"] < 2
    sent.clear()
    delivery.deliver("r5test:g2", "signal", "2330:buy", "t", recipients=rc[:1], sender=sender, guard=flip)
    assert sent == [] and delivery.status_of(("r5test:g2", "signal", "2330:buy", "1")) == "retryable"
    with store._conn() as conn:
        row = conn.execute("SELECT error, attempts FROM notification_deliveries WHERE occurrence_key='r5test:g2'").fetchone()
    assert dict(row)["error"] == "guard_before_send" and dict(row)["attempts"] == 0
    # 429 退避醒來後才失效：不再重送
    sent.clear()
    seq = iter([True, True, True, False])      # 認領前、標記傳輸前、標記傳輸後（第 7 輪）各查一次；退避醒來後失效
    monkeypatch.setattr(delivery.time, "sleep", lambda s: None)
    delivery.deliver("r5test:g3", "signal", "2330:buy", "t", recipients=rc[:1],
                     sender=lambda c, t, p: sent.append(c) or {"result": "retryable", "retry_after": 1, "error": "429"},
                     guard=lambda: next(seq, False))
    assert sent == ["1"]
    _ledger_clean()


def test_r5_summarize_flags_non_owner_rejection():
    import delivery
    rc = [{"recipient_key": "1", "roles": ["owner"]}, {"recipient_key": "2", "roles": ["paid"]}]
    s = delivery.summarize({"1": "accepted", "2": "rejected"}, rc)
    assert s["owner_ok"] and s["any_ok"] and s["rejected_non_owner"] == 1
    assert delivery.summarize({"1": "rejected", "2": "accepted"}, rc)["rejected_non_owner"] == 0


def _clear_notice(eng, slot, kind, labels):
    sess = eng.target_session()
    for lb in labels:
        store.release_notice(f"push_notice:{sess}:{slot}:{kind}:{lb}")
        store.release_notice(f"push_notice_tx:{sess}:{slot}:{kind}:{lb}")      # 第 7 輪：傳送中短期認領
        store.delete_meta(eng._done_key(sess, kind, slot, lb))                 # 第 7 輪：完成標記
    for k in store.list_meta_prefix(eng.PENDING_NOTICE_PREFIX + sess + ":")[1]:
        store.delete_meta(k)


def _pending(eng):
    return sorted(v["label"] for v in store.list_meta_prefix(eng.PENDING_NOTICE_PREFIX + eng.target_session() + ":")[1].values())


def test_r5_terminal_notice_per_signal_later_one_still_notified(monkeypatch, alerts):
    eng = TWScanEngine()
    _clear_notice(eng, "0820", "terminal", ["甲（1111）", "乙（2222）"])
    eng._last_terminal = ["甲（1111）"]
    eng._push_terminal_notice("terminal", "0820")
    eng._push_terminal_notice("terminal", "0820")                   # 同一檔不重複
    eng._last_terminal = ["甲（1111）", "乙（2222）"]
    eng._push_terminal_notice("terminal", "0820")                   # 後來才終局的乙仍要通知
    t = [m for m in alerts if "沒有確認送達任何收件人" in m]
    assert len(t) == 2 and "甲" in t[0] and "乙" in t[1] and "甲" not in t[1]
    _clear_notice(eng, "0820", "terminal", ["甲（1111）", "乙（2222）"])


def test_r5_failed_notice_persisted_and_flushed(monkeypatch):
    import telegram_bot
    eng = TWScanEngine()
    _clear_notice(eng, "0820", "unknown", ["丙（3333）"])
    out, ok = [], {"v": False}
    monkeypatch.setattr(telegram_bot, "send_alert", lambda m, *a, **k: out.append(m) or ok["v"])
    assert eng._notify_items("unknown", "0820", ["丙（3333）"]) is False
    assert _pending(eng) == ["丙（3333）"]
    assert eng._flush_pending_notices(eng.target_session()) is True     # 仍送不出去：繼續待通知
    ok["v"] = True
    assert eng._flush_pending_notices(eng.target_session()) is False
    assert _pending(eng) == []
    assert sum("丙" in m for m in out) == 3
    _clear_notice(eng, "0820", "unknown", ["丙（3333）"])


def test_r6_notice_batches_over_20_each_label_confirmed(monkeypatch):
    import telegram_bot
    eng = TWScanEngine()
    labels = [f"股{i}（{1000 + i}）" for i in range(23)]
    _clear_notice(eng, "0820", "unknown", labels)
    out = []
    monkeypatch.setattr(telegram_bot, "send_alert", lambda m, *a, **k: out.append(m) or True)
    assert eng._notify_items("unknown", "0820", labels) is True
    assert len(out) == 2 and "股20（1020）" in out[1] and "股20（1020）" not in out[0]   # 第 21 檔起在第二則
    assert _pending(eng) == []
    _clear_notice(eng, "0820", "unknown", labels)


def test_r6_flush_does_not_drop_notice_another_instance_is_sending(monkeypatch):
    import telegram_bot
    eng = TWScanEngine()
    lb = ["甲（1111）"]
    _clear_notice(eng, "0820", "unknown", lb)
    sess = eng.target_session()
    store.set_meta(eng._pending_key(sess, "unknown", "0820", lb[0]), {"kind": "unknown", "slot": "0820", "label": lb[0]})
    k = f"push_notice_tx:{sess}:0820:unknown:{lb[0]}"
    assert store.claim_notice(k, eng.NOTICE_TX_SEC)                 # 實例 A 正在送（持有短期傳送認領，第 7 輪）
    out = []
    monkeypatch.setattr(telegram_bot, "send_alert", lambda m, *a, **kw: out.append(m) or True)
    assert eng._flush_pending_notices(sess) is True                 # 實例 B：不送、也不刪
    assert out == [] and _pending(eng) == lb
    store.release_notice(k)                                         # A 失敗、釋放
    assert eng._flush_pending_notices(sess) is False and len(out) == 1 and _pending(eng) == []
    _clear_notice(eng, "0820", "unknown", lb)


def test_r6_flush_read_error_keeps_rechecking(monkeypatch):
    eng = TWScanEngine()
    monkeypatch.setattr(store, "list_meta_prefix", lambda p: ("error", {}))
    assert eng._flush_pending_notices(eng.target_session()) is True


def test_r5_fallback_done_but_notice_pending_keeps_rechecking(monkeypatch):
    tgt, jobs, al = _job_env(monkeypatch, {"ok": False, "reason": "notice_pending"})
    store.set_meta(f"consensus_done:{tgt}", {"at": "x"})
    sj.job_consensus_fallback()
    assert len(jobs) == 1 and not al                                # 定案已完成仍排複查，重送未送達通知


def test_r5_late_recheck_after_other_instance_done_no_false_alert(monkeypatch):
    tgt, jobs, al = _job_env(monkeypatch, None)
    monkeypatch.setattr(sj, "_final_window_end_dt", lambda now: now - timedelta(seconds=1))   # 已過 09:30
    store.set_meta(f"consensus_done:{tgt}", {"at": "x"})
    sj.job_consensus_fallback(recheck=2)
    assert not al
    store.delete_meta(f"consensus_done:{tgt}")
    sj.job_consensus_fallback(recheck=2)
    assert al                                                       # 真的沒完成才告警


def test_r6_fallback_round_done_then_new_notice_pending_keeps_rechecking(monkeypatch):
    eng = TWScanEngine()
    monkeypatch.setattr(eng, "_run_consensus_fallback_inner", lambda: {"ok": True, "final_state": "done"})
    monkeypatch.setattr(eng, "_flush_pending_notices", lambda sess: True)        # 這一輪才產生、又送不出去
    r = eng.run_consensus_fallback()
    assert r["reason"] == "notice_pending" and r["final_state"] == "done"
    monkeypatch.setattr(eng, "_flush_pending_notices", lambda sess: False)
    assert eng.run_consensus_fallback() == {"ok": True, "final_state": "done"}


def test_r5_premarket_paid_rejection_alerted_and_state_partial(monkeypatch, alerts):
    import telegram_bot
    eng = TWScanEngine()
    _clear_notice(eng, "0820", "rejected", ["測試（2330）"])
    monkeypatch.setattr(telegram_bot, "push_signal", lambda sig, **k: {
        "any_ok": True, "owner_ok": True, "owner_configured": True, "rejected": 1, "rejected_non_owner": 1,
        "unknown": 0, "pending": 0, "ledger": True})
    monkeypatch.setattr(scanner_mod.time, "sleep", lambda s: None)
    assert eng._push_premarket([_sig("s-r5")], {}, slot="0820", resume=True) == "sent"
    assert any("被 Telegram 拒收" in m for m in alerts)
    assert eng._last_rejected == ["測試（2330）"]
    _clear_notice(eng, "0820", "rejected", ["測試（2330）"])


def test_r5_premarket_lease_lost_sends_nothing(monkeypatch, alerts):
    import telegram_bot
    eng = TWScanEngine()
    pushed = []
    monkeypatch.setattr(telegram_bot, "push_signal", lambda sig, **k: pushed.append(k.get("guard")) or {"any_ok": True})
    monkeypatch.setattr(scanner_mod.time, "sleep", lambda s: None)
    lost = {"v": False}
    monkeypatch.setattr(eng, "_lease_lost", lambda: lost["v"])
    assert eng._push_premarket([_sig("s-l5")], {"consensus_text": "摘要"}, slot="0820", resume=True) == "sent"
    assert pushed and callable(pushed[0])                           # 執行權檢查傳到投遞層
    alerts.clear(); pushed.clear()
    calls = {"n": 0}

    def lost_after_entry():
        calls["n"] += 1
        return calls["n"] > 1                                       # 進入時還在，送摘要前已失去
    monkeypatch.setattr(eng, "_lease_lost", lost_after_entry)
    assert eng._push_premarket([_sig("s-l5")], {"consensus_text": "摘要"}, slot="0820", resume=True) == "error"
    assert alerts == [] and pushed == []


def test_r6_send_alert_guard_checked_before_each_transmission(monkeypatch):
    import telegram_bot
    sent = []
    monkeypatch.setattr(telegram_bot, "TELEGRAM_CHAT_ID", "111")
    # 第 7 輪：send_alert 把 guard 傳進 send_message，每次 HTTP 嘗試前再查一次
    monkeypatch.setattr(telegram_bot, "send_message",
                        lambda cid, text, parse_mode="HTML", outcome=None, guard=None:
                        False if (guard is not None and not guard()) else (sent.append(parse_mode) or False))
    monkeypatch.setattr(telegram_bot, "_email_alert", lambda *a, **k: sent.append("mail") or True)
    assert telegram_bot.send_alert("x", "warning", private=True, guard=lambda: False) is False
    assert sent == []                                               # 失去執行權：一則都不送（含備援信）
    st = {"n": 0}

    def g():
        st["n"] += 1
        return st["n"] <= 3           # 進入、送該收件人前、send_message 內各查一次後送出 HTML；降級純文字前已失去
    telegram_bot.send_alert("x", "warning", private=True, guard=g)
    assert sent == ["HTML"]                                         # 不再降級重送


def test_r6_premarket_lease_lost_between_summaries(monkeypatch):
    import telegram_bot
    eng = TWScanEngine()
    out, pushed, lost = [], [], {"v": False}

    def fake_alert(m, *a, guard=None, **k):
        if guard is not None and not guard():
            return False
        out.append(m)
        lost["v"] = True                                            # 第一則摘要傳輸期間租約逾時
        return True
    monkeypatch.setattr(telegram_bot, "send_alert", fake_alert)
    monkeypatch.setattr(telegram_bot, "push_signal", lambda sig, **k: pushed.append(1) or {"any_ok": True})
    monkeypatch.setattr(eng, "_lease_lost", lambda: lost["v"])
    r = eng._push_premarket([_sig("s-l6")], {"consensus_text": "摘要一"}, slot="0820", resume=True,
                            reminders=[{"name": "甲", "why": "跌破"}])
    assert r == "error" and out == ["摘要一"] and pushed == []      # 第二則摘要與訊號都不送


def test_r6_main_scan_checks_lease_before_unpushed_notice():
    import inspect
    src = inspect.getsource(TWScanEngine)
    i = src.index("# 失去執行權就什麼都不再送（含漏推告警與終局通知）")
    j = src.index("_notify_unpushed_now(run_id, self._slot", i)
    assert "raise LeaseLostError" in src[i:j]                       # 先查執行權，才進漏推告警分支


def test_r6_owner_pending_not_alerted_owner_terminal_marks_partial(monkeypatch, alerts):
    import delivery
    import telegram_bot
    rc = [{"recipient_key": "1", "roles": ["owner"]}, {"recipient_key": "2", "roles": ["paid"]}]
    assert delivery.summarize({"1": "retryable", "2": "accepted"}, rc)["owner_pending"] is True
    assert delivery.summarize({"1": "rejected", "2": "accepted"}, rc)["owner_pending"] is False
    eng = TWScanEngine()
    _clear_notice(eng, "0820", "owner_miss", ["測試（2330）"])
    res = {"any_ok": True, "owner_ok": False, "owner_configured": True, "owner_pending": True, "pending": 1, "ledger": True}
    monkeypatch.setattr(telegram_bot, "push_signal", lambda sig, **k: dict(res))
    monkeypatch.setattr(scanner_mod.time, "sleep", lambda s: None)
    eng._push_premarket([_sig("s-o6")], {}, slot="0820", resume=True)
    assert not any("你本人（站主）未收到" in m for m in alerts) and eng._last_owner_miss == []   # 還能續送：不告警
    res.update(owner_pending=False, pending=0)
    alerts.clear()
    assert eng._push_premarket([_sig("s-o6")], {}, slot="0820", resume=True) == "sent"
    assert any("你本人（站主）未收到" in m for m in alerts) and eng._last_owner_miss == ["測試（2330）"]
    got = {}
    monkeypatch.setattr(eng, "_consensus_mark_done", lambda t, m, s, sm, push=None: got.update(push=push) or True)
    eng._last_unsaved = []
    assert eng._cstate_after_push("2026-12-07", "final", "sent", ["2330.TW"]) == "done" and got["push"] == "partial"
    _clear_notice(eng, "0820", "owner_miss", ["測試（2330）"])


def test_r6_terminal_signal_notified_even_when_another_still_retryable(monkeypatch, alerts):
    import telegram_bot
    eng = TWScanEngine()
    _clear_notice(eng, "0820", "terminal", ["測試（2330）"])
    res = {"2330.TW": {"any_ok": False, "owner_ok": False, "owner_configured": True, "rejected": 1, "pending": 0, "ledger": True},
           "2317.TW": {"any_ok": False, "owner_ok": False, "owner_configured": True, "owner_pending": True, "pending": 1, "ledger": True}}
    monkeypatch.setattr(telegram_bot, "push_signal", lambda sig, **k: dict(res[sig["ticker"]]))
    monkeypatch.setattr(scanner_mod.time, "sleep", lambda s: None)
    r = eng._push_premarket([_sig("s-t6"), _sig("s-t7", ticker="2317.TW")], {}, slot="0820", resume=True)
    t = [m for m in alerts if "沒有確認送達任何收件人" in m]
    assert r == "partial" and len(t) == 1 and "2330" in t[0] and "2317" not in t[0] and "定案已完成" not in t[0]
    _clear_notice(eng, "0820", "terminal", ["測試（2330）"])


def test_r5_resume_message_does_not_say_complete_when_undelivered():
    import inspect
    src = inspect.getsource(TWScanEngine._consensus_resume)
    assert '"定案完成"' in src and "沒有確認送達任何收件人" in src and '("完成" if fs == "done"' not in src


# ───────── 第 7 輪（Codex r7＋Claude 代理 r6 複審）─────────

def test_r7_guard_rechecked_after_mark_tx(monkeypatch):
    """標記傳輸中之後、真正呼叫傳輸之前失去執行權：還原成 retryable，不送（Codex r7 HIGH-2／Claude L3）。"""
    import delivery
    _ledger_clean()
    n = {"v": 0}

    def g():
        n["v"] += 1
        return n["v"] <= 2           # 認領前、標記傳輸前還在；標記傳輸後才失去
    sent = []
    delivery.deliver("r5test:t7a", "signal", "2330:buy", "t", recipients=_R6RC,
                     sender=lambda c, t, pm: sent.append(c) or {"result": "accepted"}, guard=g)
    key = ("r5test:t7a", "signal", "2330:buy", "1")
    assert sent == [] and delivery.status_of(key) == "retryable"
    with store._conn() as conn:
        row = dict(conn.execute("SELECT attempts FROM notification_deliveries WHERE occurrence_key='r5test:t7a'").fetchone())
    assert row["attempts"] == 0                                     # 沒送出的這次不計
    _ledger_clean()


def test_r7_mark_tx_and_unclaim_require_own_token_after_sweep():
    """A 認領 → 逾時被回收 → B 認領：A 的舊 token 不能標記傳輸、也不能把 B 的列還原（Claude 代理 r6 M2）。
    剛認領的列不會被回收。"""
    import delivery
    _ledger_clean()
    with store._conn() as conn:
        delivery._insert_pending(conn, "r5test:t7b", "signal", "2330:buy", _R6RC[0], "t", None, None)
    key = ("r5test:t7b", "signal", "2330:buy", "1")
    ta = delivery._claim(key)
    assert ta
    delivery.sweep_stale(now_ts=time.time())
    assert delivery.status_of(key) == "sending"                     # 剛認領：不回收
    delivery.sweep_stale(now_ts=time.time() + delivery.SENDING_STALE_SEC + 5)
    assert delivery.status_of(key) == "retryable"                   # 停在已認領、尚未傳輸：回收
    tb = delivery._claim(key)
    assert tb and tb != ta
    assert not delivery._mark_tx(key, ta)                           # 舊 token 不能標記傳輸
    delivery._unclaim(key, ta)
    assert delivery.status_of(key) == "sending"                     # 也不能把 B 的列還原
    assert delivery._mark_tx(key, tb)
    _ledger_clean()


def test_r7_summarize_owner_unknown_is_not_owner_miss(monkeypatch, alerts):
    """站主那一份狀態不明：不可說成「你本人未收到」，改由狀態不明通知處理（Codex r7 M9）。"""
    import delivery, telegram_bot
    s = delivery.summarize({"1": "unknown"}, [{"recipient_key": "1", "roles": ["owner"]}])
    assert s["owner_unknown"] is True and s["owner_ok"] is False and s["owner_pending"] is False
    eng = TWScanEngine()
    _clear_notice(eng, "0820", "owner_miss", ["測試（2330）"])
    _clear_notice(eng, "0820", "unknown", ["測試（2330）"])
    monkeypatch.setattr(telegram_bot, "push_signal", lambda sig, **k: {
        "any_ok": False, "owner_ok": False, "owner_configured": True, "owner_unknown": True,
        "unknown": 1, "pending": 0, "ledger": True})
    monkeypatch.setattr(scanner_mod.time, "sleep", lambda s: None)
    eng._push_premarket([_sig("s-u7")], {}, slot="0820", resume=True)
    assert eng._last_owner_miss == [] and not any("你本人（站主）未收到" in m for m in alerts)
    assert any("沒有收到 Telegram 確認" in m for m in alerts)
    _clear_notice(eng, "0820", "owner_miss", ["測試（2330）"])
    _clear_notice(eng, "0820", "unknown", ["測試（2330）"])


def test_r7_done_marker_skips_and_clears_leftover_pending(monkeypatch):
    import telegram_bot
    eng = TWScanEngine()
    lb = ["丙（3333）"]
    _clear_notice(eng, "0820", "unknown", lb)
    sess = eng.target_session()
    store.set_meta(eng._done_key(sess, "unknown", "0820", lb[0]), True)        # 之前已送過（刪待通知時失敗留下殘列）
    store.set_meta(eng._pending_key(sess, "unknown", "0820", lb[0]), {"kind": "unknown", "slot": "0820", "label": lb[0]})
    out = []
    monkeypatch.setattr(telegram_bot, "send_alert", lambda m, *a, **k: out.append(m) or True)
    assert eng._flush_pending_notices(sess) is False
    assert out == [] and _pending(eng) == []                                     # 不重送、殘列清掉（Claude L8）
    _clear_notice(eng, "0820", "unknown", lb)


def test_r7_failed_send_releases_short_claim_and_crash_recovers_in_15_min(monkeypatch):
    """送不出去：釋放短期認領、留待通知，下一次就能重送（原本 20 小時去重鍵卡到隔天，Codex r7 M6／Claude M1）。
    送到一半被砍（認領沒釋放）：15 分鐘後別的實例可接手。"""
    import telegram_bot
    eng = TWScanEngine()
    lb = ["丁（4444）"]
    _clear_notice(eng, "0820", "terminal", lb)
    sess = eng.target_session()
    tx = f"push_notice_tx:{sess}:0820:terminal:{lb[0]}"
    out = []
    monkeypatch.setattr(telegram_bot, "send_alert", lambda m, *a, **k: False)
    assert eng._notify_items("terminal", "0820", lb) is False
    assert _pending(eng) == lb
    assert store.claim_notice(tx, eng.NOTICE_TX_SEC)                # 已釋放：拿得到
    # 模擬持有者送到一半被砍：認領留著 → 這時別人不送
    monkeypatch.setattr(telegram_bot, "send_alert", lambda m, *a, **k: out.append(m) or True)
    assert eng._flush_pending_notices(sess) is True and out == []
    with store._conn() as conn:                                     # 過了 15 分鐘
        conn.execute("UPDATE notice_log SET ts=ts-? WHERE k=?", (eng.NOTICE_TX_SEC + 5, tx))
    assert eng._flush_pending_notices(sess) is False and len(out) == 1 and _pending(eng) == []
    assert store.get_meta(eng._done_key(sess, "terminal", "0820", lb[0]))
    assert eng._notify_items("terminal", "0820", lb) is True and len(out) == 1     # 已完成：不再送
    _clear_notice(eng, "0820", "terminal", lb)


def test_r7_notice_lost_keeps_final_pending(monkeypatch):
    """待通知寫不進資料庫、通知也送不出去：定案不記完成，留 pending_push 讓複查再通知（Codex r7 M7）。"""
    import telegram_bot
    eng = TWScanEngine()
    lb = ["戊（5555）"]
    _clear_notice(eng, "0820", "terminal", lb)
    orig_ins = store.insert_meta_if_absent
    monkeypatch.setattr(store, "insert_meta_if_absent",          # 待通知寫不進去（第 9 輪起用不存在才建立）
                        lambda k, v: None if k.startswith(eng.PENDING_NOTICE_PREFIX) else orig_ins(k, v))
    monkeypatch.setattr(telegram_bot, "send_alert", lambda m, *a, **k: False)
    eng._notice_lost = False
    eng._last_terminal = lb
    eng._push_terminal_notice("terminal", "0820", sess=eng.target_session())
    assert eng._notice_lost is True
    eng._last_unsaved = []
    called = []
    monkeypatch.setattr(eng, "_consensus_mark_done", lambda *a, **k: called.append(1) or True)
    monkeypatch.setattr(eng, "_cstate_set", lambda *a, **k: None)
    assert eng._cstate_after_push("2026-12-07", "final", "terminal", ["2330.TW"]) == "pending_push" and called == []
    eng._notice_lost = False
    assert eng._cstate_after_push("2026-12-07", "final", "terminal", ["2330.TW"]) == "done"
    _clear_notice(eng, "0820", "terminal", lb)


def test_r7_notify_items_does_not_send_after_lease_lost(monkeypatch):
    """終局／未送達通知也帶執行權檢查：失去執行權就不送，待通知留給接手者（Codex r7 HIGH-3）。"""
    import telegram_bot
    eng = TWScanEngine()
    lb = ["己（6666）"]
    _clear_notice(eng, "0820", "unknown", lb)
    out = []

    def fake(m, *a, guard=None, **k):
        if guard is not None and not guard():
            return False
        out.append(m)
        return True
    monkeypatch.setattr(telegram_bot, "send_alert", fake)
    monkeypatch.setattr(eng, "_lease_lost", lambda: True)
    assert eng._notify_items("unknown", "0820", lb) is False
    assert out == [] and _pending(eng) == lb
    monkeypatch.setattr(eng, "_lease_lost", lambda: False)
    assert eng._notify_items("unknown", "0820", lb, persist=False) is True and len(out) == 1 and _pending(eng) == []
    _clear_notice(eng, "0820", "unknown", lb)


def test_r7_notify_unpushed_now_passes_guard(monkeypatch):
    import telegram_bot
    got = {}
    monkeypatch.setattr(telegram_bot, "send_alert", lambda m, *a, **k: got.update(k) or False)
    monkeypatch.setattr(store, "claim_notice", lambda k, t: True)
    monkeypatch.setattr(store, "release_notice", lambda k: None)
    g = lambda: True
    scanner_mod._notify_unpushed_now("r7-run", "0820", [{"ticker": "2330.TW", "code": "2330"}], "partial", guard=g)
    assert got.get("guard") is g


def test_r7_flush_skips_malformed_rows_and_survives_errors(monkeypatch):
    """待通知列格式不對：不丟例外、當成仍有待通知（交給告警）；任何例外都回 True（Claude L6）。"""
    eng = TWScanEngine()
    monkeypatch.setattr(store, "list_meta_prefix", lambda p: ("ok", {"x": {"kind": 3, "label": None}, "y": "壞掉"}))
    assert eng._flush_pending_notices("2026-12-07") is True
    monkeypatch.setattr(store, "list_meta_prefix", lambda p: (_ for _ in ()).throw(RuntimeError("db")))
    assert eng._flush_pending_notices("2026-12-07") is True


def test_r7_send_with_retry_checks_guard_after_429_wakeup(monkeypatch):
    """429 退避醒來後、下一次 HTTP 嘗試前查執行權：已失去就不再送（Codex r7 HIGH-3）。"""
    import telegram_bot

    class R:
        status_code = 429
        text = ""

        def json(self):
            return {"parameters": {"retry_after": 1}}
    posts = []
    monkeypatch.setattr(telegram_bot.requests, "post", lambda *a, **k: posts.append(1) or R())
    monkeypatch.setattr(telegram_bot.time, "sleep", lambda s: None)
    st = {"ok": True}

    def g():
        v = st["ok"]
        st["ok"] = False          # 第一次嘗試後失去執行權
        return v
    out = {}
    assert telegram_bot._send_with_retry("1", "x", "HTML", 3, outcome=out, guard=g) is False
    assert posts == [1] and out.get("guard_cut") is True


# ───────── P0 租約 Codex 第 8 輪 ─────────
def test_r8_email_alert_checks_guard_before_smtp(monkeypatch):
    """備援信：實際連 SMTP 之前查執行權，失去就不寄（HIGH-1）。"""
    import smtplib
    import telegram_bot
    monkeypatch.setenv("BACKUP_SMTP_USER", "u")
    monkeypatch.setenv("BACKUP_SMTP_PASS", "p")
    monkeypatch.setattr(store, "claim_notice", lambda k, ttl=600: True)
    monkeypatch.setattr(store, "get_meta", lambda k, d=None: "0")
    monkeypatch.setattr(store, "set_meta", lambda k, v: True)
    called = []
    monkeypatch.setattr(smtplib, "SMTP_SSL", lambda *a, **k: called.append(1) or (_ for _ in ()).throw(RuntimeError("x")))
    assert telegram_bot._email_alert("s", "b-r8", guard=lambda: False) is False and called == []
    telegram_bot._email_alert("s", "b-r8", guard=lambda: True)
    assert called == [1]


def test_r8_send_alert_no_mail_or_web_after_guard_lost(monkeypatch):
    """Telegram 送不出去後才失去執行權：備援信與網頁通知都不寫（HIGH-1）。"""
    import telegram_bot
    state = {"n": 0}

    def guard():
        state["n"] += 1
        return state["n"] <= 4          # 入口、迴圈、第二次 Telegram 前、寄信前都還持有；之後失去
    mails, webs = [], []
    monkeypatch.setattr(telegram_bot, "send_message", lambda *a, **k: False)
    monkeypatch.setattr(telegram_bot, "TELEGRAM_CHAT_ID", "1")
    monkeypatch.setattr(telegram_bot, "_email_alert", lambda s, b, guard=None: mails.append(guard()) or False)
    monkeypatch.setattr(store, "add_event", lambda *a, **k: webs.append(1) or True)
    assert telegram_bot.send_alert("x", "warning", private=True, guard=guard) is False
    assert mails == [False] and webs == []          # 寄信函式拿到的執行權檢查已不成立（它自己不會寄）；網頁通知沒寫
    state["n"] = -10                                 # 一直持有：照常寫網頁通知
    assert telegram_bot.send_alert("x", "warning", private=True, guard=guard) is True and webs == [1]


def test_r8_close_scan_alerts_carry_guard(monkeypatch):
    """收盤掃描的狀態不明／拒收／站主漏收／推播失敗告警都帶執行權檢查（HIGH-1）。"""
    import telegram_bot
    eng = TWScanEngine()
    seen = []
    monkeypatch.setattr(telegram_bot, "send_alert", lambda m, *a, **k: seen.append(k.get("guard")) or True)
    monkeypatch.setattr(scanner_mod.time, "sleep", lambda s: None)
    res = iter([{"any_ok": True, "owner_ok": True, "unknown": 1},
                {"any_ok": True, "owner_ok": True, "rejected_non_owner": 1},
                {"any_ok": True, "owner_ok": False, "owner_configured": True},
                {"any_ok": False}])
    monkeypatch.setattr(telegram_bot, "push_signal", lambda *a, **k: next(res))
    monkeypatch.setattr(telegram_bot, "send_daily_report", lambda *a, **k: True)
    sigs = [_sig("c8-a"), _sig("c8-b", "2317.TW"), _sig("c8-c", "2454.TW"), _sig("c8-d", "2303.TW")]
    eng._push_signals(sigs, {}, {"scanned": 4})
    alerts_ = [g for g in seen if g is not None]
    assert len(alerts_) >= 4 and all(g == eng._lease_guard for g in alerts_)
    assert seen.count(None) <= 1                       # 只有每日總結報告失敗告警那類（這裡沒觸發）不帶


def test_r8_close_scan_owner_unknown_not_owner_miss(monkeypatch):
    """收盤掃描與盤前同一判定：站主那一份結果不明不列為漏收（M7）。"""
    import telegram_bot
    eng = TWScanEngine()
    out = []
    monkeypatch.setattr(telegram_bot, "send_alert", lambda m, *a, **k: out.append(m) or True)
    monkeypatch.setattr(scanner_mod.time, "sleep", lambda s: None)
    monkeypatch.setattr(telegram_bot, "push_signal", lambda *a, **k: {
        "any_ok": True, "owner_ok": False, "owner_configured": True, "owner_unknown": True, "unknown": 1})
    monkeypatch.setattr(telegram_bot, "send_daily_report", lambda *a, **k: True)
    eng._push_signals([_sig("c8-u")], {}, {"scanned": 1})
    assert not any("未收到" in m and "站主" in m for m in out) and any("沒有收到 Telegram 確認" in m for m in out)


def test_r8_occurrence_pinned_across_noon(monkeypatch):
    """跨中午：同一輪的帳本鍵、待通知都用入口那一刻的進場日（HIGH-2）。"""
    eng = TWScanEngine()
    days = iter(["2026-12-07", "2026-12-08", "2026-12-08", "2026-12-08"])
    monkeypatch.setattr(eng, "target_session", lambda now=None: next(days))
    prev = eng._pin_target(eng.target_session())
    try:
        assert eng._occurrence("0820") == "2026-12-07:final"
        assert eng._cur_target() == "2026-12-07"
    finally:
        eng._pin_target(prev)
    assert eng._cur_target() == "2026-12-08"           # 這一輪結束才換


def test_r8_fallback_entry_pins_target(monkeypatch):
    eng = TWScanEngine()
    calls = iter(["2026-12-07"] + ["2026-12-08"] * 10)
    monkeypatch.setattr(eng, "target_session", lambda now=None: next(calls))
    seen = []
    monkeypatch.setattr(eng, "_run_consensus_fallback_inner",
                        lambda: seen.append((eng._cur_target(), eng._occurrence("0820"))) or {"final_state": "done"})
    monkeypatch.setattr(eng, "_flush_pending_notices", lambda s: seen.append(s) or False)
    eng.run_consensus_fallback()
    assert seen == [("2026-12-07", "2026-12-07:final"), "2026-12-07"]


def test_r8_done_mark_write_fails_no_resend(monkeypatch):
    """送出成功但完成標記寫不進去：待通知改記「已送出」、不釋放認領；認領到期後也不重送，只補寫標記（M3）。"""
    import telegram_bot
    eng = TWScanEngine()
    lb = ["庚（7777）"]
    _clear_notice(eng, "0820", "unknown", lb)
    sess = eng.target_session()
    monkeypatch.setattr(scanner_mod.time, "sleep", lambda s: None)
    orig = store.set_meta
    fail = {"on": True}
    monkeypatch.setattr(store, "set_meta",
                        lambda k, v: False if (fail["on"] and k.startswith("push_notice_done:")) else orig(k, v))
    out = []
    monkeypatch.setattr(telegram_bot, "send_alert", lambda m, *a, **k: out.append(m) or True)
    assert eng._notify_items("unknown", "0820", lb) is True and len(out) == 1
    rows = store.list_meta_prefix(eng.PENDING_NOTICE_PREFIX + sess + ":")[1]
    assert [v.get("sent_unconfirmed") for v in rows.values()] == [True]
    tx = f"push_notice_tx:{sess}:0820:unknown:{lb[0]}"
    with store._conn() as conn:                                     # 認領到期
        conn.execute("UPDATE notice_log SET ts=ts-? WHERE k=?", (eng.NOTICE_TX_SEC + 5, tx))
    assert eng._flush_pending_notices(sess) is False and len(out) == 1         # 還寫不進去：不重送；已送出不算待通知（第 9 輪）
    assert _pending(eng) == lb                                                    # 列留著，之後補寫標記
    assert eng._notify_items("unknown", "0820", lb) is True and len(out) == 1  # 續做重算同一檔：也不覆蓋、不重送
    fail["on"] = False
    assert eng._flush_pending_notices(sess) is False and len(out) == 1 and _pending(eng) == []
    assert store.get_meta(eng._done_key(sess, "unknown", "0820", lb[0]))
    _clear_notice(eng, "0820", "unknown", lb)


def test_r8_claim_then_check_done(monkeypatch):
    """先認領再查完成標記：對方在我查完、認領前剛送完，也不會再送一次（M3 競態）。"""
    import telegram_bot
    eng = TWScanEngine()
    lb = ["辛（8888）"]
    _clear_notice(eng, "0820", "unknown", lb)
    sess = eng.target_session()
    orig_claim = store.claim_notice

    def claim(k, ttl=600):
        r = orig_claim(k, ttl)
        if k.startswith("push_notice_tx:"):
            store.set_meta(eng._done_key(sess, "unknown", "0820", lb[0]), True)    # 對方剛好送完
        return r
    monkeypatch.setattr(store, "claim_notice", claim)
    out = []
    monkeypatch.setattr(telegram_bot, "send_alert", lambda m, *a, **k: out.append(m) or True)
    assert eng._notify_items("unknown", "0820", lb, persist=False) is True and out == []
    _clear_notice(eng, "0820", "unknown", lb)


def test_r8_unsaved_and_claimed_by_other_is_lost(monkeypatch):
    """待通知寫不進去、同一檔又被別台認領：不當成已處理，記 _notice_lost（M5）。"""
    import telegram_bot
    eng = TWScanEngine()
    lb = ["壬（9999）"]
    _clear_notice(eng, "0820", "terminal", lb)
    sess = eng.target_session()
    assert store.claim_notice(f"push_notice_tx:{sess}:0820:terminal:{lb[0]}", eng.NOTICE_TX_SEC)   # 別台正在送
    orig_ins = store.insert_meta_if_absent
    monkeypatch.setattr(store, "insert_meta_if_absent",          # 待通知寫不進去（第 9 輪起用不存在才建立）
                        lambda k, v: None if k.startswith(eng.PENDING_NOTICE_PREFIX) else orig_ins(k, v))
    monkeypatch.setattr(telegram_bot, "send_alert", lambda m, *a, **k: True)
    eng._notice_lost = False
    assert eng._notify_items("terminal", "0820", lb) is False and eng._notice_lost is True
    _clear_notice(eng, "0820", "terminal", lb)


def test_r8_tx_claim_expires_before_last_recheck():
    """認領被砍後要在 09:25 最後一次複查前可接手：09:20 認領 → 到期時間不晚於 09:25（M6）。"""
    assert TWScanEngine.NOTICE_TX_SEC <= 5 * 60


def test_r8_alert_once_release_on_fail(monkeypatch):
    """所有管道都沒收下：釋放去重登記，下一次複查還能再發（M6）。"""
    key = "r8-test-release"
    store.release_notice("alert:" + key)
    monkeypatch.setattr(sj, "_notify_owner", lambda *a, **k: False)
    assert sj._alert_once(key, "m", "warning", ttl_sec=3600, private=True, release_on_fail=True) is False
    sent = []
    monkeypatch.setattr(sj, "_notify_owner", lambda *a, **k: sent.append(1) or True)
    assert sj._alert_once(key, "m", "warning", ttl_sec=3600, private=True, release_on_fail=True) is True and sent == [1]
    assert sj._alert_once(key, "m", "warning", ttl_sec=3600, private=True, release_on_fail=True) is False and sent == [1]
    store.release_notice("alert:" + key)


def test_r8_terminal_text_says_not_confirmed():
    eng = TWScanEngine()
    assert "沒有確認送達任何收件人" in eng._notice_text("terminal", "0820", ["甲（1）"])


def test_r8_unconfirmed_row_finalized_while_claim_still_held(monkeypatch):
    """「已送出、完成標記待補寫」的列：資料庫恢復後下一次複查就補寫，不必等認領到期（M3）。"""
    import telegram_bot
    eng = TWScanEngine()
    lb = ["癸（1010）"]
    _clear_notice(eng, "0820", "unknown", lb)
    sess = eng.target_session()
    assert store.claim_notice(f"push_notice_tx:{sess}:0820:unknown:{lb[0]}", eng.NOTICE_TX_SEC)   # 送出者的認領仍在
    store.set_meta(eng._pending_key(sess, "unknown", "0820", lb[0]),
                   {"kind": "unknown", "slot": "0820", "label": lb[0], "sent_unconfirmed": True})
    out = []
    monkeypatch.setattr(telegram_bot, "send_alert", lambda m, *a, **k: out.append(m) or True)
    assert eng._flush_pending_notices(sess) is False and out == [] and _pending(eng) == []
    assert store.get_meta(eng._done_key(sess, "unknown", "0820", lb[0]))
    _clear_notice(eng, "0820", "unknown", lb)


# ───────── P0 租約 Codex 第 9 輪 ─────────
def _scan_env(monkeypatch, eng, impl):
    class _L:
        def __init__(self, key):
            self.acquire_error = False
            self.lost = False

        def acquire(self):
            return True

        def release(self):
            pass
    monkeypatch.setattr(scanner_mod, "_RunLease", _L)
    monkeypatch.setattr(scanner_mod, "check_unpushed_signals", lambda *a, **k: None)
    monkeypatch.setattr(store, "get_meta", lambda k, d=None: d)
    monkeypatch.setattr(eng, "_final_already_decided", lambda s: False)
    monkeypatch.setattr(eng, "_run_daily_scan_impl", impl)


def test_r9_scan_lock_released_when_target_calc_fails(monkeypatch):
    """算進場日出錯：掃描鎖一定釋放，下一次掃描不會一直被當成忙碌（HIGH-2）。"""
    eng = TWScanEngine()
    _scan_env(monkeypatch, eng, lambda: {"ok": 1})
    monkeypatch.setattr(eng, "target_session", lambda now=None: (_ for _ in ()).throw(RuntimeError("cal")))
    with pytest.raises(RuntimeError):
        eng.run_daily_scan(mode="premarket", manual=True)
    monkeypatch.setattr(eng, "target_session", lambda now=None: "2026-12-07")
    assert eng.run_daily_scan(mode="premarket", manual=True) == {"ok": 1}
    assert eng.last_skip_reason != "busy"


def test_r9_run_daily_scan_pins_target_for_whole_run(monkeypatch):
    """正式掃描入口固定進場日：掃描中途 target_session 換日，帳本鍵不變；結束後還原（HIGH-2）。"""
    eng = TWScanEngine()
    days = iter(["2026-12-07"] + ["2026-12-08"] * 20)
    monkeypatch.setattr(eng, "target_session", lambda now=None: next(days))
    seen = []
    _scan_env(monkeypatch, eng, lambda: seen.append((eng._cur_target(), eng._occurrence("0820"))) or {"ok": 1})
    eng.run_daily_scan(mode="premarket", manual=True)
    assert seen == [("2026-12-07", "2026-12-07:final")]
    assert eng._cur_target() == "2026-12-08"


def test_r9_smtp_guard_lost_during_login_not_sent(monkeypatch):
    """SMTP 登入期間失去執行權：不提交郵件，並釋放同內容去重讓接手者能寄（HIGH-1）。"""
    import smtplib
    import telegram_bot
    monkeypatch.setenv("BACKUP_SMTP_USER", "u")
    monkeypatch.setenv("BACKUP_SMTP_PASS", "p")
    released, claimed = [], []
    monkeypatch.setattr(store, "claim_notice", lambda k, ttl=600: claimed.append(k) or True)
    monkeypatch.setattr(store, "release_notice", lambda k: released.append(k))
    monkeypatch.setattr(store, "get_meta", lambda k, d=None: "0")
    monkeypatch.setattr(store, "set_meta", lambda k, v: True)
    state = {"held": True}
    sent = []

    class _S:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def login(self, u, p):
            state["held"] = False           # 登入時失去執行權

        def send_message(self, m):
            sent.append(m)
    monkeypatch.setattr(smtplib, "SMTP_SSL", _S)
    assert telegram_bot._email_alert("s", "b-r9", guard=lambda: state["held"]) is False
    assert sent == [] and released == [k for k in claimed if k.startswith("mail:")] and released


def test_r9_daily_report_failure_alert_carries_guard(monkeypatch):
    """收盤總結報告推播失敗的告警也帶執行權檢查（HIGH-1）。"""
    import telegram_bot
    eng = TWScanEngine()
    seen = []
    monkeypatch.setattr(telegram_bot, "send_alert", lambda m, *a, **k: seen.append((m, k.get("guard"))) or True)
    monkeypatch.setattr(scanner_mod.time, "sleep", lambda s: None)
    monkeypatch.setattr(telegram_bot, "push_signal", lambda *a, **k: {"any_ok": True, "owner_ok": True})
    monkeypatch.setattr(telegram_bot, "send_daily_report", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("rpt")))
    monkeypatch.setattr(store, "get_meta", lambda k, d=None: d)
    eng._push_signals([_sig("c9-a")], {}, {"scanned": 1})
    rpt = [g for m, g in seen if "每日總結報告推播失敗" in m]
    assert rpt and all(g == eng._lease_guard for g in rpt)


def test_r9_pending_prewrite_does_not_overwrite_sent_row(monkeypatch):
    """預寫待通知不覆蓋別台剛改記的「已送出」列：查的時候還沒有、寫之前別台已改記（M3 競態）。"""
    import telegram_bot
    eng = TWScanEngine()
    lb = ["子（1212）"]
    _clear_notice(eng, "0820", "unknown", lb)
    sess = eng.target_session()
    orig_sent = eng._notice_sent
    calls = {"n": 0}

    def stale(store_, s, k, sl, l):
        calls["n"] += 1
        if calls["n"] == 1:                 # 預寫前那次查詢：還沒有任何紀錄；接著別台送完、改記已送出
            store.set_meta(eng._pending_key(sess, "unknown", "0820", lb[0]),
                           {"kind": "unknown", "slot": "0820", "label": lb[0], "sent_unconfirmed": True})
            return False
        return orig_sent(store_, s, k, sl, l)
    monkeypatch.setattr(eng, "_notice_sent", stale)
    out = []
    monkeypatch.setattr(telegram_bot, "send_alert", lambda m, *a, **k: out.append(m) or True)
    eng._notify_items("unknown", "0820", lb)
    assert out == []
    _clear_notice(eng, "0820", "unknown", lb)


def test_r9_insert_meta_if_absent():
    k = "r9-ins-test"
    store.delete_meta(k)
    assert store.insert_meta_if_absent(k, {"a": 1}) is True
    assert store.insert_meta_if_absent(k, {"a": 2}) is False and store.get_meta(k) == {"a": 1}
    store.delete_meta(k)


def test_r9_notice_send_stops_at_budget(monkeypatch):
    """一則通知的傳送超過期限就停手（認領到期前一定停，不與接手者重疊；M6）。"""
    import telegram_bot
    eng = TWScanEngine()
    lb = ["丑（1313）"]
    _clear_notice(eng, "0820", "terminal", lb)
    clock = {"t": 1_000_000.0}
    monkeypatch.setattr(scanner_mod.time, "time", lambda: clock["t"])
    seen = []

    def fake(m, *a, guard=None, **k):
        seen.append(guard())
        clock["t"] += eng.NOTICE_SEND_BUDGET_SEC + 1
        seen.append(guard())
        return False
    monkeypatch.setattr(telegram_bot, "send_alert", fake)
    eng._notify_items("terminal", "0820", lb)
    assert seen == [True, False]
    _clear_notice(eng, "0820", "terminal", lb)


def test_r9_claim_longer_than_send_and_shorter_than_recheck():
    """認領時間＞傳送期限＋最後一次 HTTP（15 秒）或寄信（20 秒）；且（含整秒誤差）短於 5 分鐘複查間隔（M6）。"""
    import scheduled_jobs as _sj
    assert TWScanEngine.NOTICE_TX_SEC > TWScanEngine.NOTICE_SEND_BUDGET_SEC + 20 + 30
    assert TWScanEngine.NOTICE_TX_SEC + 2 < _sj._FINAL_RECHECK_MIN * 60


# ───────── 獨立 Claude 複審（c080bb9）指出的測試缺口 ─────────
def test_r9_pending_written_before_claim(monkeypatch):
    """先記待通知、再認領：認領後被砍時，待通知已在資料庫（Claude 複審 M7 變異）。"""
    import telegram_bot
    eng = TWScanEngine()
    lb = ["寅（1414）"]
    _clear_notice(eng, "0820", "terminal", lb)
    order = []
    o_ins, o_claim = store.insert_meta_if_absent, store.claim_notice
    monkeypatch.setattr(store, "insert_meta_if_absent", lambda k, v: order.append("pending") or o_ins(k, v))
    monkeypatch.setattr(store, "claim_notice",
                        lambda k, ttl=600: (order.append("claim") if k.startswith("push_notice_tx:") else None) or o_claim(k, ttl))
    monkeypatch.setattr(telegram_bot, "send_alert", lambda m, *a, **k: True)
    eng._notify_items("terminal", "0820", lb)
    assert order[:2] == ["pending", "claim"]
    _clear_notice(eng, "0820", "terminal", lb)


def test_r9_send_alert_guard_reaches_http_retry(monkeypatch):
    """send_alert → send_message（沒有期限）→ 每次 HTTP 重試前都查執行權（Claude 複審 M27 變異：原本只測到內層函式）。"""
    import telegram_bot

    class _R:
        status_code = 429

        def json(self):
            return {"parameters": {"retry_after": 1}}
    posts = []
    state = {"held": True}

    def post(*a, **k):
        posts.append(1)
        state["held"] = False           # 第一次送出後失去執行權
        return _R()
    monkeypatch.setattr(telegram_bot.requests, "post", post)
    monkeypatch.setattr(telegram_bot.time, "sleep", lambda s: None)
    monkeypatch.setattr(telegram_bot, "TELEGRAM_CHAT_ID", "1")
    monkeypatch.setattr(telegram_bot, "TELEGRAM_BOT_TOKEN", "t")
    monkeypatch.setattr(store, "claim_notice", lambda k, ttl=600: True)
    monkeypatch.setattr(store, "release_notice", lambda k: None)
    monkeypatch.setattr(store, "add_event", lambda *a, **k: True)
    telegram_bot.send_alert("x", "info", private=True, guard=lambda: state["held"])
    assert posts == [1]


def test_r9_notice_lost_reset_each_round(monkeypatch, alerts):
    """上一輪通知遺失的旗標，下一輪定案推播開始時要重設，不能讓之後的定案永遠停在待推播（Claude 複審 M10b 變異）。"""
    import telegram_bot
    eng = TWScanEngine()
    eng._notice_lost = True
    monkeypatch.setattr(telegram_bot, "push_signal", lambda sig, **k: {"any_ok": True, "owner_ok": True})
    monkeypatch.setattr(scanner_mod.time, "sleep", lambda s: None)
    store.delete_meta("premarket_sent_date")
    eng._push_premarket([_sig("r9-nl")], {}, slot="0820", resume=True)
    assert eng._notice_lost is False


def test_r9_push_signal_forwards_owner_unknown(monkeypatch):
    """push_signal 要把帳本的站主狀態不明往上傳（Claude 複審 M12b 變異）。"""
    import delivery
    import telegram_bot
    monkeypatch.setattr(delivery, "deliver", lambda *a, **k: {
        "any_ok": False, "owner_ok": False, "owner_configured": True, "owner_unknown": True,
        "unknown": 1, "rejected": 0, "accepted": 0, "pending": 0})
    assert telegram_bot.push_signal(_sig("r9-ou"), occurrence="x:final")["owner_unknown"] is True


# ───────── P0 租約 Codex 第 10 輪 ─────────
def test_r10_send_deadline_counts_from_first_claim(monkeypatch):
    """認領很慢時，傳送期限仍從第一筆認領之前起算，不會在第一筆認領到期後還在送（M1）。"""
    import telegram_bot
    eng = TWScanEngine()
    lbs = ["卯（1515）", "辰（1616）"]
    _clear_notice(eng, "0820", "terminal", lbs)
    clock = {"t": 2_000_000.0}
    monkeypatch.setattr(scanner_mod.time, "time", lambda: clock["t"])
    o_claim = store.claim_notice

    def slow_claim(k, ttl=600):
        if k.startswith("push_notice_tx:"):
            clock["t"] += 100                   # 每筆認領耗時 100 秒
        return o_claim(k, ttl)
    monkeypatch.setattr(store, "claim_notice", slow_claim)
    seen = []
    monkeypatch.setattr(telegram_bot, "send_alert", lambda m, *a, guard=None, **k: seen.append(guard()) or False)
    eng._notify_items("terminal", "0820", lbs)
    assert seen == [False]                      # 已過第一筆認領後 150 秒：不送
    _clear_notice(eng, "0820", "terminal", lbs)


def test_r10_mail_quota_not_spent_when_not_sent(monkeypatch):
    """登入中失去執行權沒寄出：不扣每日額度，接手者還寄得出去（M4）。"""
    import smtplib
    import telegram_bot
    monkeypatch.setenv("BACKUP_SMTP_USER", "u")
    monkeypatch.setenv("BACKUP_SMTP_PASS", "p")
    meta = {}
    day = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d")
    meta[f"alert_mail_count:{day}"] = "19"
    monkeypatch.setattr(store, "claim_notice", lambda k, ttl=600: True)
    monkeypatch.setattr(store, "release_notice", lambda k: None)
    monkeypatch.setattr(store, "get_meta", lambda k, d=None: meta.get(k, d))
    monkeypatch.setattr(store, "set_meta", lambda k, v: meta.__setitem__(k, v) or True)
    state = {"held": True, "lose": True}
    sent = []

    class _S:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def login(self, u, p):
            if state["lose"]:
                state["held"] = False

        def send_message(self, m):
            sent.append(m)
    monkeypatch.setattr(smtplib, "SMTP_SSL", _S)
    assert telegram_bot._email_alert("s", "b-r10", guard=lambda: state["held"]) is False
    assert meta[f"alert_mail_count:{day}"] == "19" and sent == []
    state.update(held=True, lose=False)
    assert telegram_bot._email_alert("s", "b-r10", guard=lambda: state["held"]) is True
    assert len(sent) == 1 and meta[f"alert_mail_count:{day}"] == "20"


def _r11_clock(monkeypatch, h, m, s=0, day=7):
    class _D(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, day, h, m, s, tzinfo=tz)
    monkeypatch.setattr(sj, "datetime", _D)


def test_r11_smtp_quit_failure_after_accept_counts_as_sent(monkeypatch):
    """伺服器已接受信件、QUIT 才出錯：算寄出（回 True、計入額度、不釋放去重），避免重送已收到的信（第 11 輪 LOW）。"""
    import smtplib
    import telegram_bot
    monkeypatch.setenv("BACKUP_SMTP_USER", "u")
    monkeypatch.setenv("BACKUP_SMTP_PASS", "p")
    meta = {}
    day = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d")
    meta[f"alert_mail_count:{day}"] = "3"
    released = []
    monkeypatch.setattr(store, "claim_notice", lambda k, ttl=600: True)
    monkeypatch.setattr(store, "release_notice", lambda k: released.append(k))
    monkeypatch.setattr(store, "get_meta", lambda k, d=None: meta.get(k, d))
    monkeypatch.setattr(store, "set_meta", lambda k, v: meta.__setitem__(k, v) or True)
    fail = {"send": False}

    class _S:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            raise smtplib.SMTPResponseException(500, b"quit failed")

        def login(self, u, p):
            pass

        def send_message(self, m):
            if fail["send"]:
                raise smtplib.SMTPDataError(554, b"rejected")
    monkeypatch.setattr(smtplib, "SMTP_SSL", _S)
    assert telegram_bot._email_alert("s", "b-r11") is True
    assert meta[f"alert_mail_count:{day}"] == "4" and released == []
    fail["send"] = True                        # 提交本身失敗：不算寄出、不計額度
    assert not telegram_bot._email_alert("s", "b-r11b")
    assert meta[f"alert_mail_count:{day}"] == "4"


def test_r11_pin_restore_failure_still_releases_lease_and_lock(monkeypatch):
    """還原固定進場日出錯：照樣釋放分散式執行權，最後也釋放掃描鎖（第 10 輪 LOW，第 11 輪補測）。"""
    eng = TWScanEngine()
    _scan_env(monkeypatch, eng, lambda: {"ok": 1})
    released = []

    class _L:
        def __init__(self, key):
            self.acquire_error = False
            self.lost = False

        def acquire(self):
            return True

        def release(self):
            released.append(1)
    monkeypatch.setattr(scanner_mod, "_RunLease", _L)
    monkeypatch.setattr(eng, "target_session", lambda now=None: "2026-12-07")
    orig = eng._pin_target
    calls = []

    def _pin(v):
        calls.append(v)
        if len(calls) == 2:                     # 第二次＝finally 裡的還原
            raise RuntimeError("restore")
        return orig(v)
    monkeypatch.setattr(eng, "_pin_target", _pin)
    with pytest.raises(RuntimeError):
        eng.run_daily_scan(mode="premarket", manual=True)
    assert released == [1]
    assert eng._scan_lock.acquire(blocking=False)
    eng._scan_lock.release()


def test_r11_mail_cap_releases_key_and_never_sends(monkeypatch):
    """達每日上限：釋放 mail: 去重鍵、不寄；釋放本身出錯也不可落到「仍嘗試寄出」（第 11 輪 Claude 複審）。"""
    import smtplib
    import telegram_bot
    monkeypatch.setenv("BACKUP_SMTP_USER", "u")
    monkeypatch.setenv("BACKUP_SMTP_PASS", "p")
    day = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d")
    meta = {f"alert_mail_count:{day}": str(telegram_bot._MAIL_DAILY_CAP)}
    released, sent = [], []
    rel = {"boom": False}

    def _release(k):
        if rel["boom"]:
            raise RuntimeError("db")
        released.append(k)
    monkeypatch.setattr(store, "claim_notice", lambda k, ttl=600: True)
    monkeypatch.setattr(store, "release_notice", _release)
    monkeypatch.setattr(store, "get_meta", lambda k, d=None: meta.get(k, d))
    monkeypatch.setattr(store, "set_meta", lambda k, v: meta.__setitem__(k, v) or True)

    class _S:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def login(self, u, p):
            pass

        def send_message(self, m):
            sent.append(m)
    monkeypatch.setattr(smtplib, "SMTP_SSL", _S)
    assert telegram_bot._email_alert("s", "b-cap") is False
    assert len(released) == 1 and released[0].startswith("mail:") and sent == []
    rel["boom"] = True
    assert telegram_bot._email_alert("s", "b-cap2") is False
    assert sent == [] and meta[f"alert_mail_count:{day}"] == str(telegram_bot._MAIL_DAILY_CAP)


def test_r11_mail_count_failure_does_not_change_result(monkeypatch):
    """寄出後計數寫入失敗：仍回 True（信已寄出），不可誤判為失敗而重送（第 11 輪補測）。"""
    import smtplib
    import telegram_bot
    monkeypatch.setenv("BACKUP_SMTP_USER", "u")
    monkeypatch.setenv("BACKUP_SMTP_PASS", "p")
    monkeypatch.setattr(store, "claim_notice", lambda k, ttl=600: True)
    monkeypatch.setattr(store, "release_notice", lambda k: None)
    monkeypatch.setattr(store, "get_meta", lambda k, d=None: d)

    def _boom(k, v):
        raise RuntimeError("db")
    monkeypatch.setattr(store, "set_meta", _boom)
    sent = []

    class _S:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def login(self, u, p):
            pass

        def send_message(self, m):
            sent.append(m)
    monkeypatch.setattr(smtplib, "SMTP_SSL", _S)
    assert telegram_bot._email_alert("s", "b-cnt") is True and len(sent) == 1


def test_r6_notice_pending_exhausted_reports_notice_only(monkeypatch):
    """複查次數用完、只剩通知：交給專用補送（第 12 輪）；補送用完才告警，且只說通知、不說「定案仍未完成」。"""
    tgt, jobs, al = _job_env(monkeypatch, {"ok": False, "reason": "notice_pending"})
    store.set_meta(f"consensus_done:{tgt}", {"at": "x"})
    sj.job_consensus_fallback(recheck=sj._FINAL_RECHECK_MAX)
    assert not al and len(jobs) == 1 and jobs[0][0][0] is sj.job_notice_retry and jobs[0][1]["args"] == [tgt, 1]
    from scanner import scanner
    monkeypatch.setattr(scanner, "_flush_pending_notices", lambda sess: True)
    jobs.clear()
    sj.job_notice_retry(tgt, sj._NOTICE_POST_RETRIES)
    assert not jobs and len(al) == 1 and "定案已完成" in al[0][1] and "仍未完成" not in al[0][1]
    store.delete_meta(f"consensus_done:{tgt}")


def test_r6_late_recheck_after_done_still_flushes_notices(monkeypatch):
    """時窗後複查：已定案就只送通知；仍送不出去交給專用補送，不在這裡告警、不碰定案（第 6／12 輪）。"""
    from scanner import scanner
    tgt, jobs, al = _job_env(monkeypatch, None)
    monkeypatch.setattr(sj, "_final_window_end_dt", lambda now: now - timedelta(seconds=1))   # 已過 09:30
    store.set_meta(f"consensus_done:{tgt}", {"at": "x"})
    called, ran = [], []
    monkeypatch.setattr(scanner, "_flush_pending_notices", lambda sess: called.append(sess) or True)
    monkeypatch.setattr(scanner, "run_consensus_fallback", lambda: ran.append(1))
    sj.job_consensus_fallback(recheck=2)
    assert called == [tgt] and not al and not ran
    assert len(jobs) == 1 and jobs[0][0][0] is sj.job_notice_retry
    store.delete_meta(f"consensus_done:{tgt}")


def test_r12_boot_flush_still_pending_hands_to_notice_retry(monkeypatch):
    """開機補送遇到仍有待通知（舊實例剛認領後退出、認領未到期）：交給專用補送、不立刻告警（第 12 輪 MEDIUM）。"""
    import data_fetcher
    from scanner import scanner as eng
    monkeypatch.setattr(data_fetcher, "get_market_session", lambda *a, **k: {"session": "pre"})
    monkeypatch.setattr(eng, "target_session", lambda: "2026-12-07")
    monkeypatch.setattr(store, "get_meta", lambda k, d=None: True if k.startswith("consensus_done:") else d)
    monkeypatch.setattr(store, "read_meta", lambda k: ("ok", {"at": "x"}) if k == "consensus_done:2026-12-07" else ("missing", None))
    seen, alerted, jobs = [], [], []
    monkeypatch.setattr(eng, "_flush_pending_notices", lambda s: seen.append(s) or True)
    monkeypatch.setattr(sj, "_alert_once", lambda key, *a, **k: alerted.append(key) or True)
    monkeypatch.setattr(sj, "_final_catchup_action", lambda *a: None)
    monkeypatch.setattr(sj.scheduler, "add_job", lambda *a, **k: jobs.append((a[0], k.get("args"), k.get("run_date"))))
    _r11_clock(monkeypatch, 9, 34, 0)
    sj.job_final_boot_catchup()
    assert seen == ["2026-12-07"] and alerted == []
    assert len(jobs) == 1 and jobs[0][0] is sj.job_notice_retry and jobs[0][1] == ["2026-12-07", 1]
    assert (jobs[0][2] - datetime(2026, 12, 7, 9, 34, 0, tzinfo=sj.TZ_TAIPEI)).total_seconds() == eng.NOTICE_TX_SEC + 30


def test_r12_notice_retry_chain_bounded_and_never_decides(monkeypatch):
    """專用補送整條鏈：依實際排出的 args 推進；每次間隔＝認領到期＋30 秒；共 _NOTICE_POST_RETRIES 次後告警一次停止；
    中途送完就安靜結束；從不呼叫定案入口（第 12 輪）。"""
    from scanner import scanner as eng
    ran = []
    monkeypatch.setattr(store, "read_meta", lambda k: ("ok", {"at": "x"}))
    monkeypatch.setattr(eng, "run_consensus_fallback", lambda: ran.append(1))
    monkeypatch.setattr(eng, "_run_consensus_fallback_outer", lambda *a, **k: ran.append(2), raising=False)
    flushed = []
    monkeypatch.setattr(eng, "_flush_pending_notices", lambda t: flushed.append(t) or True)
    jobs, alerted = [], []
    monkeypatch.setattr(sj.scheduler, "add_job", lambda *a, **k: jobs.append((a[0], k.get("args"), k.get("run_date"), k.get("id"))))
    monkeypatch.setattr(sj, "_alert_once", lambda key, *a, **k: alerted.append(key) or True)
    _r11_clock(monkeypatch, 9, 35, 0)
    sj._schedule_notice_retry("2026-12-07", 1)
    steps = 0
    while jobs:
        fn, args, when, jid = jobs.pop(0)
        assert fn is sj.job_notice_retry and jid == "notice_retry:2026-12-07"
        assert (when - datetime(2026, 12, 7, 9, 35, 0, tzinfo=sj.TZ_TAIPEI)).total_seconds() == eng.NOTICE_TX_SEC + 30
        fn(*args)
        steps += 1
        assert steps <= sj._NOTICE_POST_RETRIES
    assert steps == sj._NOTICE_POST_RETRIES and alerted == ["consensus_notice_pending:2026-12-07"] and ran == []
    # 中途送完：不再排、不告警
    alerted.clear()
    monkeypatch.setattr(eng, "_flush_pending_notices", lambda t: False)
    sj.job_notice_retry("2026-12-07", 1)
    assert jobs == [] and alerted == []
    # 補送本身拋例外：當成仍待送，照樣排下一次
    monkeypatch.setattr(eng, "_flush_pending_notices", lambda t: (_ for _ in ()).throw(RuntimeError("db")))
    sj.job_notice_retry("2026-12-07", 1)
    assert len(jobs) == 1 and jobs[0][1] == ["2026-12-07", 2]


def test_r13_boot_after_noon_checks_this_mornings_session(monkeypatch):
    """中午後重啟：target_session 已是下一個交易日，今天早上（已定案）的待通知仍要補送（第 13 輪 MEDIUM①）。"""
    import data_fetcher
    from scanner import scanner as eng
    monkeypatch.setattr(data_fetcher, "get_market_session", lambda *a, **k: {"session": "open"})
    monkeypatch.setattr(eng, "target_session", lambda now=None: "2026-12-08")
    monkeypatch.setattr(store, "get_meta", lambda k, d=None: d)
    monkeypatch.setattr(store, "read_meta", lambda k: ("ok", {"at": "x"}) if k == "consensus_done:2026-12-07" else ("missing", None))
    seen, jobs, alerted = [], [], []
    monkeypatch.setattr(eng, "_flush_pending_notices", lambda s: seen.append(s) or True)
    monkeypatch.setattr(sj, "_final_catchup_action", lambda *a: None)
    monkeypatch.setattr(sj.scheduler, "add_job", lambda *a, **k: jobs.append((a[0], k.get("args"))))
    monkeypatch.setattr(sj, "_alert_once", lambda key, *a, **k: alerted.append(key) or True)
    _r11_clock(monkeypatch, 12, 3, 0)
    sj.job_final_boot_catchup()
    assert seen == ["2026-12-07"] and alerted == []
    assert jobs == [(sj.job_notice_retry, ["2026-12-07", 1])]


def test_r13_boot_done_read_error_hands_to_notice_retry(monkeypatch):
    """開機讀完成標記失敗：不當成「沒有定案」而放掉，交給專用補送（它自己重讀、有次數上限）（第 13 輪 MEDIUM①）。"""
    import data_fetcher
    from scanner import scanner as eng
    monkeypatch.setattr(data_fetcher, "get_market_session", lambda *a, **k: {"session": "open"})
    monkeypatch.setattr(eng, "target_session", lambda now=None: "2026-12-07")
    monkeypatch.setattr(store, "get_meta", lambda k, d=None: d)
    monkeypatch.setattr(store, "read_meta", lambda k: ("error", None))
    flushed, jobs = [], []
    monkeypatch.setattr(eng, "_flush_pending_notices", lambda s: flushed.append(s) or True)
    monkeypatch.setattr(sj, "_final_catchup_action", lambda *a: None)
    monkeypatch.setattr(sj.scheduler, "add_job", lambda *a, **k: jobs.append((a[0], k.get("args"))))
    _r11_clock(monkeypatch, 9, 34, 0)
    sj.job_final_boot_catchup()
    assert flushed == [] and jobs == [(sj.job_notice_retry, ["2026-12-07", 1])]


def test_r13_notice_retry_reads_done_itself(monkeypatch):
    """專用補送自己確認定案完成：沒有完成標記就不送也不排；一直讀不到時用完次數告警「無法確認」（第 13 輪）。"""
    from scanner import scanner as eng
    flushed, jobs, alerted = [], [], []
    monkeypatch.setattr(eng, "_flush_pending_notices", lambda t: flushed.append(t) or True)
    monkeypatch.setattr(sj.scheduler, "add_job", lambda *a, **k: jobs.append(k.get("args")))
    monkeypatch.setattr(sj, "_alert_once", lambda key, msg, *a, **k: alerted.append((key, msg, k.get("release_on_fail"))) or True)
    monkeypatch.setattr(store, "read_meta", lambda k: ("missing", None))
    sj.job_notice_retry("2026-12-07", 1)
    assert flushed == [] and jobs == [] and alerted == []
    monkeypatch.setattr(store, "read_meta", lambda k: ("error", None))
    sj.job_notice_retry("2026-12-07", 1)
    assert flushed == [] and jobs == [["2026-12-07", 2]] and alerted == []
    jobs.clear()
    sj.job_notice_retry("2026-12-07", sj._NOTICE_POST_RETRIES)
    assert jobs == [] and len(alerted) == 1 and alerted[0][0] == "consensus_notice_pending:2026-12-07"
    assert "無法確認" in alerted[0][1] and alerted[0][2] is True     # 告警送不出去要釋放去重，下次還能再告警


def test_r13_post_window_target_session_error_still_alerts(monkeypatch):
    """時窗後連場次都算不出來：重讀用完後仍告警（鍵為 unknown），不因變數未定義而整個工作靜默失敗。"""
    import data_fetcher
    from scanner import scanner as eng
    monkeypatch.setattr(data_fetcher, "get_market_session", lambda *a, **k: {"session": "open"})
    monkeypatch.setattr(eng, "target_session", lambda now=None: (_ for _ in ()).throw(RuntimeError("cal")))
    alerted = []
    monkeypatch.setattr(sj.scheduler, "add_job", lambda *a, **k: None)
    monkeypatch.setattr(sj, "_alert_once", lambda key, *a, **k: alerted.append(key) or True)
    _r11_clock(monkeypatch, 9, 40, 0)
    sj.job_consensus_fallback(recheck=sj._FINAL_RECHECK_MAX + sj._NOTICE_POST_RETRIES)
    assert alerted == ["consensus_fallback_busy:unknown"]


def test_r14_notice_pending_goes_straight_to_notice_retry(monkeypatch):
    """定案已完成只剩通知：時窗內直接交給專用補送（延後也照樣執行），不用定案複查重試通知；
    定案本身未完成（busy）時，下一次會超過 09:30 就不排（第 10／14 輪）。"""
    import data_fetcher
    from scanner import scanner as eng
    monkeypatch.setattr(data_fetcher, "get_market_session", lambda *a, **k: {"session": "pre"})
    monkeypatch.setattr(eng, "run_consensus_fallback", lambda: {"ok": False, "reason": "notice_pending"})
    monkeypatch.setattr(eng, "target_session", lambda now=None: "2026-12-07")
    monkeypatch.setattr(store, "set_meta", lambda k, v: True)
    monkeypatch.setattr(store, "get_meta", lambda k, d=None: None)
    jobs, alerted = [], []
    monkeypatch.setattr(sj.scheduler, "get_job", lambda jid: None)
    monkeypatch.setattr(sj.scheduler, "add_job", lambda *a, **k: jobs.append((a[0], k)))
    monkeypatch.setattr(sj, "_alert_once", lambda key, *a, **k: alerted.append(key) or True)
    _r11_clock(monkeypatch, 9, 25, 1)
    sj.job_consensus_fallback(recheck=5)
    assert alerted == [] and len(jobs) == 1 and jobs[0][0] is sj.job_notice_retry
    assert jobs[0][1]["args"] == ["2026-12-07", 1] and jobs[0][1]["misfire_grace_time"] is None
    assert jobs[0][1]["replace_existing"] is True and jobs[0][1]["id"] == "notice_retry:2026-12-07"
    jobs.clear()
    sj.job_consensus_fallback(recheck=0)          # 08:55 第一次就只剩通知：同樣直接交給專用補送
    assert len(jobs) == 1 and jobs[0][0] is sj.job_notice_retry
    jobs.clear()
    monkeypatch.setattr(eng, "run_consensus_fallback", lambda: {"ok": False, "reason": "busy"})
    sj.job_consensus_fallback(recheck=5)
    assert jobs == [] and alerted == ["consensus_fallback_busy:2026-12-07"]   # 定案沒完成：不排到時窗之後


def test_r14_full_timeline_notice_only_is_bounded_and_never_redecides(monkeypatch):
    """完整時間線（只剩通知）：08:55 備援一次，之後全部由專用補送依實際排程推進（含延後 1 微秒），
    共 _NOTICE_POST_RETRIES 次後告警一次停止；定案入口只在 08:55 被呼叫一次。"""
    import data_fetcher
    from scanner import scanner as eng
    monkeypatch.setattr(data_fetcher, "get_market_session", lambda *a, **k: {"session": "pre"})
    monkeypatch.setattr(eng, "target_session", lambda now=None: "2026-12-07")
    monkeypatch.setattr(store, "set_meta", lambda k, v: True)
    monkeypatch.setattr(store, "get_meta", lambda k, d=None: None)
    monkeypatch.setattr(store, "read_meta", lambda k: ("ok", {"at": "x"}))
    clock = {"t": datetime(2026, 12, 7, 8, 55, 0)}

    class _D(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock["t"].replace(tzinfo=tz)
    monkeypatch.setattr(sj, "datetime", _D)
    calls = []
    monkeypatch.setattr(eng, "run_consensus_fallback", lambda: calls.append(clock["t"]) or {"ok": False, "reason": "notice_pending"})
    monkeypatch.setattr(eng, "_flush_pending_notices", lambda t: True)
    jobs, alerted = [], []
    monkeypatch.setattr(sj.scheduler, "get_job", lambda jid: None)
    monkeypatch.setattr(sj.scheduler, "add_job", lambda *a, **k: jobs.append((a[0], k.get("args"), k.get("run_date"))))
    monkeypatch.setattr(sj, "_alert_once", lambda key, *a, **k: alerted.append(key) or True)
    sj.job_consensus_fallback(recheck=0)
    steps = 0
    while jobs:
        fn, args, when = jobs.pop(0)
        assert fn is sj.job_notice_retry
        clock["t"] = when.replace(tzinfo=None) + timedelta(microseconds=1)
        fn(*args)
        steps += 1
        assert steps <= sj._NOTICE_POST_RETRIES
    assert len(calls) == 1 and steps == sj._NOTICE_POST_RETRIES == 6        # 補送 6 次（約 27 分鐘；第 14 輪）
    assert alerted == ["consensus_notice_pending:2026-12-07"]


def test_r14_done_reread_delayed_to_next_morning_never_decides(monkeypatch):
    """第 14 輪 HIGH：時窗後讀不到完成標記 → 排帶原場次的專用重讀；就算延後到隔天 07:00（隔天的時窗內）才執行，
    也只讀原場次的完成標記、送通知，永遠不呼叫定案入口。"""
    import data_fetcher
    from scanner import scanner as eng
    monkeypatch.setattr(data_fetcher, "get_market_session", lambda *a, **k: {"session": "pre"})
    tgt_now = {"v": "2026-12-07"}
    monkeypatch.setattr(eng, "target_session", lambda now=None: tgt_now["v"])
    keys = []
    rd = {"v": ("error", None)}
    monkeypatch.setattr(store, "read_meta", lambda k: keys.append(k) or rd["v"])
    ran, flushed = [], []
    monkeypatch.setattr(eng, "run_consensus_fallback", lambda: ran.append(1) or {})
    monkeypatch.setattr(eng, "_flush_pending_notices", lambda t: flushed.append(t) or False)
    jobs, alerted = [], []
    monkeypatch.setattr(sj.scheduler, "add_job", lambda *a, **k: jobs.append((a[0], k)))
    monkeypatch.setattr(sj, "_alert_once", lambda key, *a, **k: alerted.append(key) or True)
    _r11_clock(monkeypatch, 9, 31, 0)
    sj.job_consensus_fallback(recheck=6)
    assert len(jobs) == 1 and jobs[0][0] is sj.job_consensus_done_reread and ran == [] and alerted == []
    k = jobs[0][1]
    assert k["args"][0] == "2026-12-07" and k["misfire_grace_time"] is None and k["id"] == "consensus_done_reread:2026-12-07"
    assert (k["run_date"] - datetime(2026, 12, 7, 9, 31, 0, tzinfo=sj.TZ_TAIPEI)).total_seconds() == sj._DONE_READ_RETRY_SEC
    # 程序暫停到隔天 07:00 才執行：target_session 已是 12-08、且在 12-08 的時窗內
    tgt_now["v"] = "2026-12-08"
    _r11_clock(monkeypatch, 7, 0, 0, day=8)
    keys.clear()
    rd["v"] = ("missing", None)
    jobs.clear()
    sj.job_consensus_done_reread(*k["args"])
    assert ran == [] and keys == ["consensus_done:2026-12-07"] and jobs == []
    assert alerted == ["consensus_fallback_busy:2026-12-07"]


def test_r14_done_reread_chain_bounded_recovers_and_alerts(monkeypatch):
    """專用重讀：讀不到就隔 60 秒再讀、共 _DONE_READ_RETRIES 次後告警「無法確認」；中途恢復且已定案就只送通知、
    仍有待通知交給專用補送；拋例外也照樣重讀（不丟場次）。"""
    from scanner import scanner as eng
    rd = {"v": ("error", None)}
    monkeypatch.setattr(store, "read_meta", lambda k: rd["v"])
    ran, flushed = [], []
    monkeypatch.setattr(eng, "run_consensus_fallback", lambda: ran.append(1) or {})
    monkeypatch.setattr(eng, "_flush_pending_notices", lambda t: flushed.append(t) or True)
    jobs, alerted = [], []
    monkeypatch.setattr(sj.scheduler, "get_job", lambda jid: None)
    monkeypatch.setattr(sj.scheduler, "add_job", lambda *a, **k: jobs.append((a[0], k.get("args"))))
    monkeypatch.setattr(sj, "_alert_once", lambda key, msg, *a, **k: alerted.append((key, msg)) or True)
    _r11_clock(monkeypatch, 9, 31, 0)
    sj._schedule_done_reread("2026-12-07", sj._DONE_READ_RETRIES - 1)
    steps = 0
    while jobs:
        fn, args = jobs.pop(0)
        assert fn is sj.job_consensus_done_reread and args[0] == "2026-12-07"
        fn(*args)
        steps += 1
        assert steps <= sj._DONE_READ_RETRIES
    assert steps == sj._DONE_READ_RETRIES and ran == [] and flushed == []
    assert len(alerted) == 1 and alerted[0][0] == "consensus_fallback_busy:2026-12-07" and "無法確認" in alerted[0][1]
    alerted.clear()
    rd["v"] = ("ok", {"at": "x"})
    sj.job_consensus_done_reread("2026-12-07", 1)
    assert flushed == ["2026-12-07"] and alerted == [] and jobs == [(sj.job_notice_retry, ["2026-12-07", 1])]
    jobs.clear()

    def _boom(k):
        raise RuntimeError("db")
    monkeypatch.setattr(store, "read_meta", _boom)
    sj.job_consensus_done_reread("2026-12-07", 1)
    assert jobs == [(sj.job_consensus_done_reread, ["2026-12-07", 0])]
    jobs.clear()
    sj.job_consensus_done_reread("2026-12-07", 0)
    assert jobs == [] and alerted[-1][0] == "consensus_fallback_busy:2026-12-07"


def test_r14_retry_jobs_keep_progress_and_last_read_error_wording(monkeypatch):
    """本程序已有補送鏈時再排第 1 次不覆蓋原進度；只有最後一次讀不到時，告警說「最後一次讀不到」（第 13／14 輪 LOW）。"""
    from scanner import scanner as eng
    kw = []
    monkeypatch.setattr(sj.scheduler, "add_job", lambda *a, **k: kw.append(k))
    existing = {"v": None}
    monkeypatch.setattr(sj.scheduler, "get_job", lambda jid: existing["v"])
    _r11_clock(monkeypatch, 9, 35, 0)
    sj._schedule_notice_retry("2026-12-07", 1)
    assert len(kw) == 1 and kw[0]["misfire_grace_time"] is None
    existing["v"] = object()
    sj._schedule_notice_retry("2026-12-07", 1)
    assert len(kw) == 1
    sj._schedule_notice_retry("2026-12-07", 2)
    assert len(kw) == 2 and kw[1]["args"] == ["2026-12-07", 2]
    seq = iter([("ok", {"at": "x"})] * (sj._NOTICE_POST_RETRIES - 1) + [("error", None)])
    monkeypatch.setattr(store, "read_meta", lambda k: next(seq))
    monkeypatch.setattr(eng, "_flush_pending_notices", lambda t: True)
    alerted = []
    monkeypatch.setattr(sj, "_alert_once", lambda key, msg, *a, **k: alerted.append(msg) or True)
    for i in range(1, sj._NOTICE_POST_RETRIES + 1):
        sj.job_notice_retry("2026-12-07", i)
    assert len(alerted) == 1 and "最後一次無法讀取" in alerted[0]


def test_r14_post_window_target_known_read_exception_rereads(monkeypatch):
    """時窗後讀取直接拋例外但場次已知：交給帶原場次的專用重讀（不丟場次、不告警 unknown）（第 13／14 輪）。"""
    import data_fetcher
    from scanner import scanner as eng
    monkeypatch.setattr(data_fetcher, "get_market_session", lambda *a, **k: {"session": "open"})
    monkeypatch.setattr(eng, "target_session", lambda now=None: "2026-12-07")

    def _boom(k):
        raise RuntimeError("db")
    monkeypatch.setattr(store, "read_meta", _boom)
    jobs, alerted = [], []
    monkeypatch.setattr(sj.scheduler, "add_job", lambda *a, **k: jobs.append((a[0], k.get("args"))))
    monkeypatch.setattr(sj, "_alert_once", lambda key, *a, **k: alerted.append(key) or True)
    _r11_clock(monkeypatch, 9, 40, 0)
    sj.job_consensus_fallback(recheck=3)
    assert alerted == [] and jobs == [(sj.job_consensus_done_reread, ["2026-12-07", sj._DONE_READ_RETRIES - 1])]


def test_r15_done_reread_next_day_alert_text_names_session(monkeypatch):
    """隔天才執行的專用重讀：告警說「該場次」，不說「今天」（第 15 輪 LOW）；讀到已定案則送原場次的通知。"""
    from scanner import scanner as eng
    msgs, flushed = [], []
    monkeypatch.setattr(sj, "_alert_once", lambda key, msg, *a, **k: msgs.append((key, msg)) or True)
    monkeypatch.setattr(eng, "_flush_pending_notices", lambda t: flushed.append(t) or False)
    monkeypatch.setattr(sj.scheduler, "add_job", lambda *a, **k: None)
    _r11_clock(monkeypatch, 7, 0, 0, day=8)
    for rv in (("missing", None), ("error", None)):
        monkeypatch.setattr(store, "read_meta", lambda k, rv=rv: rv)
        sj.job_consensus_done_reread("2026-12-07", 0)
    assert len(msgs) == 2 and all(k == "consensus_fallback_busy:2026-12-07" for k, _ in msgs)
    assert all("2026-12-07" in m and "該場次" in m and "今天" not in m for _, m in msgs)
    monkeypatch.setattr(store, "read_meta", lambda k: ("ok", {"at": "x"}))
    sj.job_consensus_done_reread("2026-12-07", 0)
    assert flushed == ["2026-12-07"]


def test_r15_notice_text_carries_session_date(monkeypatch):
    """補送的逐檔通知帶原場次日期（可能延到隔天才送出）（第 15 輪 MEDIUM）。"""
    eng = TWScanEngine()
    t = eng._notice_text("terminal", "0820", ["甲（1）"], sess="2026-12-07")
    assert t.startswith("⚠️") and t.endswith("（2026-12-07 進場的場次）") and "沒有確認送達任何收件人" in t
    assert "進場的場次" not in eng._notice_text("terminal", "0820", ["甲（1）"])
    sent = []
    import telegram_bot
    monkeypatch.setattr(telegram_bot, "send_alert", lambda msg, *a, **k: sent.append(msg) or True)
    monkeypatch.setattr(store, "claim_notice", lambda k, ttl=600: True)
    monkeypatch.setattr(store, "release_notice", lambda k: None)
    monkeypatch.setattr(store, "insert_meta_if_absent", lambda k, v: True)
    monkeypatch.setattr(store, "read_meta", lambda k: ("missing", None))
    monkeypatch.setattr(store, "set_meta", lambda k, v: True)
    monkeypatch.setattr(store, "delete_meta", lambda k: True)
    monkeypatch.setattr(eng, "_lease_guard", lambda: True)
    eng._notify_items("terminal", "0820", ["甲（1）"], sess="2026-12-07")
    assert sent and sent[0].endswith("（2026-12-07 進場的場次）")


def test_r15_fallback_handoff_uses_pinned_session_across_noon(monkeypatch):
    """08:55 備援跑到一半跨過中午：target_session() 已換成下一個交易日，交接補送仍用這一輪固定的進場日（第 15 輪 MEDIUM）。"""
    import data_fetcher
    eng = TWScanEngine()
    days = iter(["2026-12-07"] + ["2026-12-08"] * 20)
    monkeypatch.setattr(eng, "target_session", lambda now=None: next(days))
    monkeypatch.setattr(eng, "_run_consensus_fallback_outer", lambda: {"ok": False, "reason": "notice_pending"})
    eng.run_consensus_fallback()
    assert eng.last_fallback_target() == "2026-12-07"
    import scanner as scanner_pkg
    monkeypatch.setattr(scanner_pkg, "scanner", eng)
    monkeypatch.setattr(data_fetcher, "get_market_session", lambda *a, **k: {"session": "pre"})
    days2 = iter(["2026-12-07"] + ["2026-12-08"] * 20)
    monkeypatch.setattr(eng, "target_session", lambda now=None: next(days2))
    monkeypatch.setattr(store, "get_meta", lambda k, d=None: None)
    jobs = []
    monkeypatch.setattr(sj.scheduler, "get_job", lambda jid: None)
    monkeypatch.setattr(sj.scheduler, "add_job", lambda *a, **k: jobs.append((a[0], k.get("args"))))
    _r11_clock(monkeypatch, 12, 1, 0)             # 09:25 進入、定案中途暫停到 12:01 才回傳
    sj.job_consensus_fallback(recheck=0)
    assert jobs == [(sj.job_notice_retry, ["2026-12-07", 1])]


def test_r15_legacy_mode_notice_retry_still_flushes_and_alerts(monkeypatch):
    """第 15 輪代理 MEDIUM：綜合定案關閉（legacy）時不會有「定案完成」標記；補送仍要重送、用完次數要告警，不能靜默丟掉。"""
    import config
    from scanner import scanner as eng
    monkeypatch.setitem(config.SESSION_CONSENSUS, "enabled", False)
    monkeypatch.setattr(store, "read_meta", lambda k: ("missing", None))
    flushed, jobs, alerted = [], [], []
    monkeypatch.setattr(eng, "_flush_pending_notices", lambda t: flushed.append(t) or True)
    monkeypatch.setattr(sj.scheduler, "add_job", lambda *a, **k: jobs.append((a[0], k)))
    monkeypatch.setattr(sj.scheduler, "get_job", lambda j: None)
    monkeypatch.setattr(sj, "_alert_once", lambda key, msg, *a, **k: alerted.append((key, msg)) or True)
    sj.job_notice_retry("2026-12-07", 1)
    assert flushed == ["2026-12-07"] and len(jobs) == 1 and jobs[0][1]["args"] == ["2026-12-07", 2]
    jobs.clear()
    sj.job_notice_retry("2026-12-07", sj._NOTICE_POST_RETRIES)
    assert jobs == [] and [a[0] for a in alerted] == ["consensus_notice_pending:2026-12-07"]
    assert "無法讀取定案完成狀態" not in alerted[0][1]
    # 讀取失敗也不卡在「讀不到完成標記」：legacy 照樣重送
    flushed.clear(); alerted.clear()
    monkeypatch.setattr(store, "read_meta", lambda k: ("error", None))
    sj.job_notice_retry("2026-12-07", 1)
    assert flushed == ["2026-12-07"]
    # 啟用時完成標記不存在仍不送（由定案流程負責）
    monkeypatch.setitem(config.SESSION_CONSENSUS, "enabled", True)
    monkeypatch.setattr(store, "read_meta", lambda k: ("missing", None))
    flushed.clear(); jobs.clear()
    sj.job_notice_retry("2026-12-07", 1)
    assert flushed == [] and jobs == []


def test_r15_in_window_recheck_has_explicit_120s_grace(monkeypatch):
    """第 15 輪代理 LOW-1：會呼叫定案入口的時窗內複查要明確寫 120 秒寬限，延後到隔天就略過、不替新交易日定案。"""
    tgt, jobs, al = _job_env(monkeypatch, {"ok": False, "reason": "busy"})
    sj.job_consensus_fallback(recheck=1)
    assert len(jobs) == 1 and jobs[0][0][0] is sj.job_consensus_fallback
    assert jobs[0][1]["misfire_grace_time"] == 120 and not al


def test_r15_delayed_next_day_jobs_use_original_session_and_never_decide(monkeypatch):
    """第 15 輪代理 LOW-2（M9／M14／M15）：補送與重讀延後到隔天時窗內才執行，讀到完成標記 ok 或 error，
    都只用原場次送通知，絕不呼叫定案入口。"""
    import data_fetcher
    from scanner import scanner as eng
    monkeypatch.setattr(data_fetcher, "get_market_session", lambda *a, **k: {"session": "pre"})
    monkeypatch.setattr(eng, "target_session", lambda now=None: "2026-12-08")
    _r11_clock(monkeypatch, 9, 0, 0, day=8)
    ran, flushed, jobs = [], [], []
    monkeypatch.setattr(eng, "run_consensus_fallback", lambda: ran.append(1) or {})
    monkeypatch.setattr(eng, "_flush_pending_notices", lambda t: flushed.append(t) or True)
    monkeypatch.setattr(sj.scheduler, "add_job", lambda *a, **k: jobs.append((a[0], k)))
    monkeypatch.setattr(sj.scheduler, "get_job", lambda j: None)
    monkeypatch.setattr(sj, "_alert_once", lambda *a, **k: True)
    for rv in [("ok", {"at": "x"}), ("error", None)]:
        monkeypatch.setattr(store, "read_meta", lambda k, rv=rv: rv)
        flushed.clear(); jobs.clear()
        sj.job_consensus_done_reread("2026-12-07", 2)
        sj.job_notice_retry("2026-12-07", 1)
        assert ran == []
        assert all(t == "2026-12-07" for t in flushed)
        assert all(j[1]["args"][0] == "2026-12-07" for j in jobs)
        if rv[0] == "ok":
            assert flushed == ["2026-12-07", "2026-12-07"]


def test_r16_session_error_does_not_reuse_stale_fallback_target(monkeypatch):
    """第 16 輪 MEDIUM：市場時段查詢失敗（沒呼叫定案入口）時，不可沿用同一執行緒上一輪記下的場次；
    上一輪場次已有完成標記也不能讓本場次的時窗內複查被略過。"""
    import data_fetcher
    from scanner import scanner as eng
    tgt, jobs, al = _job_env(monkeypatch, {"ok": True})
    eng._tl_target.last_fallback = "2026-12-04"                 # 同執行緒上一輪留下的場次
    store.set_meta("consensus_done:2026-12-04", {"at": "x"})
    def _boom(*a, **k):
        raise RuntimeError("market session down")
    monkeypatch.setattr(data_fetcher, "get_market_session", _boom)
    try:
        sj.job_consensus_fallback()
    finally:
        store.delete_meta("consensus_done:2026-12-04")
        eng._tl_target.last_fallback = None
    assert len(jobs) == 1 and jobs[0][1]["id"] == "consensus_fallback_recheck"
    assert store.get_meta(f"consensus_recheck:{tgt}")["n"] == 1


def test_r16_legacy_boot_catchup_flushes_pending_without_done_mark(monkeypatch):
    """第 16 輪 MEDIUM：legacy（綜合定案關閉）沒有完成標記；重啟後開機補做仍要重送待通知、送不出去交給專用補送。"""
    import config, data_fetcher
    from scanner import scanner as eng
    monkeypatch.setitem(config.SESSION_CONSENSUS, "enabled", False)
    monkeypatch.setattr(data_fetcher, "get_market_session", lambda *a, **k: {"session": "open"})
    monkeypatch.setattr(eng, "target_session", lambda now=None: "2026-12-07")
    monkeypatch.setattr(store, "get_meta", lambda k, d=None: d)
    monkeypatch.setattr(store, "read_meta", lambda k: ("missing", None))
    seen, jobs = [], []
    monkeypatch.setattr(eng, "_flush_pending_notices", lambda s: seen.append(s) or True)
    monkeypatch.setattr(sj, "_final_catchup_action", lambda *a: None)
    monkeypatch.setattr(sj.scheduler, "add_job", lambda *a, **k: jobs.append((a[0], k.get("args"))))
    monkeypatch.setattr(sj.scheduler, "get_job", lambda j: None)
    monkeypatch.setattr(sj, "_alert_once", lambda *a, **k: True)
    _r11_clock(monkeypatch, 9, 40, 0)
    sj.job_final_boot_catchup()
    assert seen == ["2026-12-07"] and jobs == [(sj.job_notice_retry, ["2026-12-07", 1])]
    # 啟用時完成標記不存在：開機補做不送（由定案流程負責）
    monkeypatch.setitem(config.SESSION_CONSENSUS, "enabled", True)
    seen.clear(); jobs.clear()
    sj.job_final_boot_catchup()
    assert seen == [] and jobs == []


def test_r16_legacy_exhausted_alert_does_not_claim_consensus_done(monkeypatch):
    """第 16 輪 LOW：legacy 補送用完次數時，告警不能說「08:20 定案已完成」。"""
    import config
    from scanner import scanner as eng
    monkeypatch.setitem(config.SESSION_CONSENSUS, "enabled", False)
    monkeypatch.setattr(store, "read_meta", lambda k: ("missing", None))
    monkeypatch.setattr(eng, "_flush_pending_notices", lambda t: True)
    monkeypatch.setattr(sj.scheduler, "add_job", lambda *a, **k: None)
    msgs = []
    monkeypatch.setattr(sj, "_alert_once", lambda key, msg, *a, **k: msgs.append(msg) or True)
    sj.job_notice_retry("2026-12-07", sj._NOTICE_POST_RETRIES)
    assert len(msgs) == 1 and "定案已完成" not in msgs[0] and "綜合定案未啟用" in msgs[0]
