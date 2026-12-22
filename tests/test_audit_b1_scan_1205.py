"""2026-12-05 全系統稽核第 1 批：NEW-06（掃描中斷被當成完成）、SYS-10（入帳後、推播前被中斷就永遠不推）。"""
from _appsrc import app_source  # app.py＋scheduled_jobs.py（2026-12-05 拆分後兩檔合讀）
import re
from datetime import datetime, timedelta, timezone

import app
import scheduled_jobs
import scanner as scanner_mod


class _Store:
    def __init__(self, init=None, read_error=False):
        self.box = dict(init or {})
        self.claims = set()
        self.read_error = read_error

    def get_meta(self, k, default=None):
        return default if self.read_error else self.box.get(k, default)

    def read_meta(self, k):
        if self.read_error:
            return ("error", None)
        return ("ok", self.box[k]) if k in self.box else ("missing", None)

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
    monkeypatch.setattr(telegram_bot, "send_alert", lambda msg, lvl="info", **k: alerts.append(msg))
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
    assert started == [scheduled_jobs._autoretry_run]      # 2026-12-06 SYS-02：包一層（被執行權擋下時退回補跑額度），內部呼叫 job_daily_scan
    assert alerts and "不一定跑完" in alerts[0]


def test_watchdog_quiet_when_slot_done(monkeypatch):
    import data_fetcher
    monkeypatch.setattr(data_fetcher, "get_market_session", lambda: {"session": "post"})
    st = _Store({f"scan_slot_done:{_today()}:1630": {"run_id": "r"}})
    started, alerts = _patch(monkeypatch, st, _FakeScanner(""))
    app.job_scan_watchdog()
    assert not started and not alerts


def test_close_scan_done_falls_back_when_db_unreadable(monkeypatch):
    """資料庫暫時讀不到 ≠ 沒跑完：退回 last_scan_at 判斷，不誤報、不白白消耗補跑額度。"""
    import state_store
    monkeypatch.setattr(state_store, "store", _Store(read_error=True))
    monkeypatch.setattr(scheduled_jobs, "_last_scan_tpe_date", lambda: _today())
    assert app._close_scan_done(_today()) is True
    monkeypatch.setattr(scheduled_jobs, "_last_scan_tpe_date", lambda: "2000-01-01")
    assert app._close_scan_done(_today()) is False


def test_close_scan_done_reads_marker_only():
    src = app_source()
    body = src[src.index("def job_scan_watchdog"):src.index("def job_pre_scan_restart")]
    assert "_close_scan_done(today)" in body and "_last_scan_tpe_date()" not in body
    boot = src[src.index("def job_scan_boot_catchup"):src.index("def job_scan_boot_catchup") + 1500]
    assert "_close_scan_done(today)" in boot and "_last_scan_tpe_date() == today" not in boot


# ── SYS-10 ──────────────────────────────────────────────────────────────────────────────────
# 用真的（SQLite）StateStore：標記一批一個鍵，驗證列鍵、刪鍵、去重在實際資料庫上的行為。
def _sig(t):
    return {"ticker": f"{t}.TW", "code": t, "name": f"股{t}"}


def _later(sec=None):
    return datetime.now(timezone.utc) + timedelta(seconds=(sec or scanner_mod.PUSH_PENDING_STALE_SEC + 5))


def _real(monkeypatch, tmp_path):
    import state_store as ss
    import telegram_bot
    monkeypatch.setattr(ss, "DB_PATH", str(tmp_path / "t.db"))
    st = ss.StateStore()
    monkeypatch.setattr(ss, "store", st)
    calls = []
    monkeypatch.setattr(telegram_bot, "send_alert", lambda msg, lvl="info", **k: calls.append((msg, lvl, k)))
    return st, calls


def _pending(st):
    status, rows = st.list_meta_prefix(scanner_mod.PUSH_PENDING_PREFIX)
    assert status == "ok"
    return {v["run_id"] for v in rows.values()}


def test_pending_mark_and_clear_same_run_only(monkeypatch, tmp_path):
    st, _ = _real(monkeypatch, tmp_path)
    scanner_mod._push_pending_mark("run-A", "0820", [_sig("2330")])
    assert _pending(st) == {"run-A"}
    scanner_mod._push_pending_clear("run-B")                 # 別批不能清掉這批的標記
    assert _pending(st) == {"run-A"}
    scanner_mod._push_pending_clear("run-A")
    assert _pending(st) == set()
    scanner_mod._push_pending_mark("run-C", "0820", [])     # 沒有訊號不寫標記
    assert _pending(st) == set()


def test_two_instances_do_not_overwrite_each_other(monkeypatch, tmp_path):
    """審查 P2-1／Codex P1：舊實例 A 入帳後被砍、新實例 B 補跑也寫標記——兩台用兩個連線各寫各的鍵，
    A 那批不可被 B 蓋掉，也不可被 B 的清除帶走。"""
    import state_store as ss
    st, calls = _real(monkeypatch, tmp_path)
    other = ss.StateStore()                                  # 另一個實例（同一個資料庫、另一組連線）
    scanner_mod._push_pending_mark("run-A", "1630", [_sig("2330")])
    monkeypatch.setattr(ss, "store", other)
    scanner_mod._push_pending_mark("run-B", "1630", [_sig("2317")])
    assert _pending(st) == {"run-A", "run-B"}
    scanner_mod._push_pending_clear("run-B")                 # B 推播完成
    monkeypatch.setattr(ss, "store", st)
    assert _pending(st) == {"run-A"}
    assert scanner_mod.check_unpushed_signals("t", now=_later()) is True
    assert len(calls) == 1 and "股2330（2330）" in calls[0][0] and _pending(st) == set()


def test_fresh_batch_kept_and_reported_as_waiting(monkeypatch, tmp_path):
    """未滿 10 分鐘可能是另一台正在推播（部署交接期間），不判定、不刪；回傳 waiting 讓開機對帳稍後再查。"""
    st, calls = _real(monkeypatch, tmp_path)
    scanner_mod._push_pending_mark("run-A", "0820", [_sig("2330")])
    r = scanner_mod.scan_unpushed("t")
    assert r == {"read_ok": True, "found": 0, "waiting": 1, "held": 0, "retry": 0}
    assert not calls and _pending(st) == {"run-A"}


def test_stale_reported_fresh_kept(monkeypatch, tmp_path):
    st, calls = _real(monkeypatch, tmp_path)
    scanner_mod._push_pending_mark("old", "0820", [_sig("2330")])
    st.set_meta(scanner_mod.PUSH_PENDING_PREFIX + "old", {
        "run_id": "old", "slot": "0820", "at": (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat(),
        "tickers": ["2330.TW"], "names": ["股2330（2330）"]})
    scanner_mod._push_pending_mark("new", "1630", [_sig("2317")])
    r = scanner_mod.scan_unpushed("t")
    assert r == {"read_ok": True, "found": 1, "waiting": 1, "held": 0, "retry": 0}
    assert len(calls) == 1 and "2330" in calls[0][0] and _pending(st) == {"new"}


def test_stale_marker_alerts_owner_once_and_clears(monkeypatch, tmp_path):
    st, calls = _real(monkeypatch, tmp_path)
    scanner_mod._push_pending_mark("run-A", "0820", [_sig("2330"), _sig("2317")])
    assert scanner_mod.check_unpushed_signals("開機對帳", now=_later()) is True
    msg, lvl, kw = calls[0]
    assert len(calls) == 1 and "2 筆" in msg and "股2330（2330）" in msg and lvl == "error"
    assert "沒有自動補發" in msg and "可能已寫入" in msg
    assert kw.get("private") is True                         # 系統問題只有站主看得到
    assert _pending(st) == set()
    # 同一批再寫一次（例如清除失敗），也只通知一次
    scanner_mod._push_pending_mark("run-A", "0820", [_sig("2330")])
    assert scanner_mod.check_unpushed_signals("t", now=_later()) is True
    assert len(calls) == 1


def test_scan_reports_read_failure(monkeypatch):
    """資料庫讀不到：不可當成沒有待推播批次（read_ok=False，開機對帳會稍後再查）。"""
    import state_store

    class _Down:
        def list_meta_prefix(self, p):
            return ("error", {})
    monkeypatch.setattr(state_store, "store", _Down())
    assert scanner_mod.scan_unpushed("t") == {"read_ok": False, "found": 0, "waiting": 0, "held": 0, "retry": 0}


def test_list_meta_prefix_treats_underscore_literally(monkeypatch, tmp_path):
    st, _ = _real(monkeypatch, tmp_path)
    st.set_meta("signal_push_pending:x", {"run_id": "x"})
    st.set_meta("signalXpushXpending:y", {"run_id": "y"})    # LIKE 的 _ 會比對任意字元，要再過濾
    assert st.list_meta_prefix("signal_push_pending:") == ("ok", {"signal_push_pending:x": {"run_id": "x"}})
    assert st.delete_meta("signal_push_pending:x") and st.list_meta_prefix("signal_push_pending:")[1] == {}


def _boot_chain(monkeypatch, results):
    """模擬開機對帳整條重查鏈：每次排程的下一次都真的接著跑，回傳 [(第幾次, 延遲秒數)]。"""
    from datetime import datetime as _dt
    pending, runs = [], []
    monkeypatch.setattr(app.scheduler, "add_job",
                        lambda fn, *a, **k: pending.append((k.get("args"), (k["run_date"] - _dt.now(k["run_date"].tzinfo)).total_seconds())))
    seq = iter(results)
    monkeypatch.setattr(scanner_mod, "scan_unpushed", lambda where, now=None: next(seq))
    app.job_unpushed_boot_check()
    runs.append((0, 0))
    while pending:
        args, delay = pending.pop()
        runs.append((args[0], delay))
        app.job_unpushed_boot_check(*args)
    return runs


def _r(**k):
    return dict({"read_ok": True, "found": 0, "waiting": 0, "held": 0, "retry": 0}, **k)


def test_boot_check_rechecks_while_batch_is_fresh_or_db_unreadable(monkeypatch):
    """審查 P2-2：開機對帳時批次還不滿 10 分鐘，或資料庫讀不到 → 11 分鐘後再查（最多 4 次）。
    用同一次讀取的結果決定，不另外再讀一次（避免兩次讀取之間剛好跨過門檻而漏排）。"""
    runs = _boot_chain(monkeypatch, [_r(waiting=1), _r(read_ok=False), _r(found=1)])
    assert [a for a, _ in runs] == [0, 1, 2] and all(600 < d < 700 for _, d in runs[1:])
    runs = _boot_chain(monkeypatch, [_r(waiting=1)] * 10)                 # 一直未滿：首次＋4 次 11 分鐘
    assert len(runs) == 5 and all(600 < d < 700 for _, d in runs[1:])
    assert _boot_chain(monkeypatch, [_r(found=1)]) == [(0, 0)]              # 都處理完：不排


def test_boot_check_rechecks_after_lease_or_send_failure(monkeypatch):
    """Codex 12/05 第 4～6 輪：租約被占用 → 等租約到期再查；通知失敗 → 11 分鐘；兩者同時 → 先 11 分鐘。
    11 分鐘重查與租約等待分開計數（11 分鐘最多 4 次），從開機首次起算總共最多 6 次。"""
    L = scanner_mod.UNPUSHED_NOTICE_LEASE_SEC
    runs = _boot_chain(monkeypatch, [_r(held=1), _r(found=1)])
    assert len(runs) == 2 and runs[1][1] > L
    # 先等一次租約，之後一直通知失敗：仍有完整 4 次 11 分鐘重查（不被租約等待吃掉）
    runs = _boot_chain(monkeypatch, [_r(held=1)] + [_r(retry=1)] * 10)
    assert [round(d / 60) for _, d in runs[1:]] == [round((L + 60) / 60), 11, 11, 11, 11]
    # 同時有租約占用與通知失敗：先 4 次 11 分鐘，用完後仍被占用才等租約；總共最多 6 次
    runs = _boot_chain(monkeypatch, [_r(held=1, retry=1)] * 10)
    assert len(runs) == 6
    assert all(600 < d < 700 for _, d in runs[1:5]) and runs[5][1] > L
    # 一直只有租約被占用：總共 6 次後停止
    assert len(_boot_chain(monkeypatch, [_r(held=1)] * 10)) == 6


def test_partial_narrowed_marker_survives_failed_immediate_notice(monkeypatch, tmp_path):
    """Codex 12/05 第 5 輪：25 檔只有第 25 檔沒送達、即時通知又送不出去 → 之後的對帳要列第 25 檔
    （原因寫部分沒送達），不可退回整批前 20 檔已送達的股票。"""
    st, calls = _real(monkeypatch, tmp_path)
    import telegram_bot
    sigs = [_sig(f"{1000 + i}") for i in range(25)]
    scanner_mod._push_pending_mark("p-1", "1630", sigs)
    monkeypatch.setattr(telegram_bot, "send_alert", lambda *a, **k: False)
    scanner_mod._notify_unpushed_now("p-1", "1630", sigs[-1:], "partial")
    assert _pending(st) == {"p-1"}
    monkeypatch.setattr(telegram_bot, "send_alert", lambda msg, lvl="info", **k: calls.append((msg, lvl, k)) or True)
    assert scanner_mod.check_unpushed_signals("t", now=_later()) is True
    assert len(calls) == 1 and _pending(st) == set()
    msg = calls[0][0]
    assert "1 筆" in msg and "股1024" in msg and "股1000" not in msg and "沒送達任何對象" in msg


def test_reconcile_reports_held_and_retry(monkeypatch, tmp_path):
    st, calls = _real(monkeypatch, tmp_path)
    import telegram_bot
    scanner_mod._push_pending_mark("run-H", "0820", [_sig("2330")])
    assert st.claim_notice("alert:unpushed:run-H", scanner_mod.UNPUSHED_NOTICE_LEASE_SEC)
    r = scanner_mod.scan_unpushed("t", now=_later())
    assert r["held"] == 1 and r["retry"] == 0
    st.release_notice("alert:unpushed:run-H")
    monkeypatch.setattr(telegram_bot, "send_alert", lambda *a, **k: False)
    r = scanner_mod.scan_unpushed("t", now=_later())
    assert r["held"] == 0 and r["retry"] == 1 and _pending(st) == {"run-H"}


def test_partial_lists_only_undelivered_signals(monkeypatch):
    """Codex 12/05 第 4 輪：部分送達時，列名通知只列沒送達任何對象的那幾檔（已送達的不列）。"""
    sigs = [{"ticker": f"Z{i:02d}.TW", "name": f"測{i}"} for i in range(25)]
    eng, alerts = _close_env(monkeypatch, lambda s: {"any_ok": s["ticker"] != "Z24.TW"}, False)
    assert eng._push_signals(sigs, {}, {"scanned": 25}) == "partial"
    assert [s["ticker"] for s in eng._unpushed_targets(sigs, "partial")] == ["Z24.TW"]
    assert eng._unpushed_targets(sigs, "skipped") == sigs                     # 略過／出錯：整批
    eng._last_deliveries = {}
    assert eng._unpushed_targets(sigs, "partial") == sigs                     # 讀不到逐檔結果：整批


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
    # 08:55 備援在「08:20 已完成就提早結束」之前先對帳
    assert fb.index("check_unpushed_signals(") < fb.index("if _done:")   # 2026-12-06：改用 read_meta 分辨讀不到
    run = src[src.index("def run_daily_scan"):src.index("def _run_daily_scan_impl")]
    assert re.search(r"check_unpushed_signals\(", run)


def test_boot_check_registered():
    src = app_source()
    assert 'id="unpushed_boot_check"' in src and "def job_unpushed_boot_check" in src


def test_fallback_run_id_is_unique_and_alert_wording():
    src = open(scanner_mod.__file__, encoding="utf-8").read()
    fb = src[src.index("def run_consensus_fallback"):src.index("def _persist_final_signals")]
    assert "_uuid.uuid4().hex[:6]" in fb and "import uuid as _uuid" in fb
    assert "未確認推播完成" in src


def test_clear_only_after_confirmed_push_in_both_paths():
    """Codex 12/05：08:20 定案失敗後 08:55 備援的推播被「今天已推過」略過時，原本仍清除標記 → 訊號入帳卻沒人知道。
    兩條路徑都改成推播回報 sent／dup 才清除；skipped／error 保留給 10 分鐘後的對帳私訊站主。"""
    src = open(scanner_mod.__file__, encoding="utf-8").read()
    main = src[src.index("def _run_daily_scan_impl"):src.index("def run_consensus_fallback")]
    assert re.search(r'if _push_st in \("sent", "dup"(?:, "terminal")?\):\s*\n\s*_push_pending_clear\(run_id\)\s*\n(?:[^\n]*_push_terminal_notice[^\n]*\n)?\s*else:\s*\n'
                     r'\s*_notify_unpushed_now\(run_id, self\._slot, self\._unpushed_targets\(final_signals, _push_st\), _push_st[,)]', main)
    fb = src[src.index("def run_consensus_fallback"):src.index("def _persist_final_signals")]
    assert re.search(r'self\._last_deliveries = \{\}\s*\n\s*_push_st = self\._push_premarket\(final, stats, slot=self\._slot\)\s*\n'
                     r'(?:\s*if self\._lease_lost\(\):\s*\n[^\n]*\n[^\n]*\n)?'      # 2026-12-06 F-05：推播途中失去執行權先離開
                     r'\s*if _push_st in \("sent", "dup"(?:, "terminal")?\):\s*\n\s*_push_pending_clear\(run_id\)\s*\n(?:[^\n]*_push_terminal_notice[^\n]*\n)?\s*else:\s*\n'
                     r'\s*_notify_unpushed_now\(run_id, f"08:55 備援（\{src\}）", self\._unpushed_targets\(final, _push_st\), _push_st[,)]', fb)
    # 每條路徑只有這一處清除（不會有別的分支提前刪標記）；2026-12-06 NEW-04 的定案續做是第三條路徑，同樣只在 sent／dup 時清除
    fb_only = src[src.index("def run_consensus_fallback"):src.index("def _consensus_resume")]
    rs = src[src.index("def _consensus_resume"):src.index("def _persist_final_signals")]
    assert main.count("_push_pending_clear(") == 1 and fb_only.count("_push_pending_clear(") == 1
    assert rs.count("_push_pending_clear(") == 2 and re.search(   # 另一處：清除被續做批次接手的原批次標記（12/06 R3#4）
        r'if push_st in \("sent", "dup"(?:, "terminal")?\):\s*\n\s*_push_pending_clear\(run_id\)\s*\n(?:[^\n]*_push_terminal_notice[^\n]*\n)?\s*else:\s*\n\s*_notify_unpushed_now\(', rs)


def test_fallback_skipped_push_keeps_marker_and_alerts_owner(monkeypatch, tmp_path):
    """情境重現：08:20 已推摘要（premarket_sent_date＝今天）→ 08:55 備援入帳、推播被略過 → 標記保留 → 對帳私訊站主。"""
    st, calls = _real(monkeypatch, tmp_path)
    import telegram_bot
    monkeypatch.setattr(telegram_bot, "push_signal", lambda s, **k: {"any_ok": True})
    eng = scanner_mod.TWScanEngine()
    today = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d")
    st.set_meta("premarket_sent_date", today)
    scanner_mod._push_pending_mark("fb-1", "fallback_0600", [_sig("2330")])
    status = eng._push_premarket([_sig("2330")], {"scanned": 1, "duration_min": 0}, slot="0820")
    assert status == "skipped"
    if status in ("sent", "dup"):                             # 呼叫端的實際判斷
        scanner_mod._push_pending_clear("fb-1")
    assert _pending(st) == {"fb-1"}
    assert scanner_mod.check_unpushed_signals("t", now=_later()) is True
    assert len(calls) == 1 and calls[0][2].get("private") is True and "股2330（2330）" in calls[0][0]


def test_reconcile_alert_failure_keeps_marker_for_retry(monkeypatch, tmp_path):
    """Codex 12/05 P2：對帳通知送不出去時不可刪標記，也要撤銷去重登記，下一輪再試。"""
    st, calls = _real(monkeypatch, tmp_path)
    import telegram_bot
    scanner_mod._push_pending_mark("run-A", "0820", [_sig("2330")])

    def _boom(*a, **k):
        raise RuntimeError("telegram down")
    monkeypatch.setattr(telegram_bot, "send_alert", _boom)
    scanner_mod.check_unpushed_signals("t", now=_later())
    assert _pending(st) == {"run-A"}
    monkeypatch.setattr(telegram_bot, "send_alert", lambda msg, lvl="info", **k: calls.append((msg, lvl, k)))
    assert scanner_mod.check_unpushed_signals("t", now=_later()) is True
    assert len(calls) == 1 and _pending(st) == set()


def test_reconcile_all_channels_failed_keeps_marker(monkeypatch, tmp_path):
    """Codex 12/05 第 2 輪：send_alert 三個管道都失敗時是正常返回 False（不拋例外），也要保留標記重試。"""
    st, calls = _real(monkeypatch, tmp_path)
    import telegram_bot
    scanner_mod._push_pending_mark("run-A", "0820", [_sig("2330")])
    monkeypatch.setattr(telegram_bot, "send_alert", lambda *a, **k: False)
    scanner_mod.check_unpushed_signals("t", now=_later())
    assert _pending(st) == {"run-A"}
    monkeypatch.setattr(telegram_bot, "send_alert", lambda msg, lvl="info", **k: calls.append((msg, lvl, k)) or True)
    assert scanner_mod.check_unpushed_signals("t", now=_later()) is True
    assert len(calls) == 1 and _pending(st) == set()


def test_send_alert_reports_delivery(monkeypatch, tmp_path):
    """send_alert 回傳是否至少一個管道收下：Telegram、備援 Email、網頁通知中心全失敗才回 False。"""
    import telegram_bot as tb
    import state_store as ss
    monkeypatch.setattr(tb, "TELEGRAM_CHAT_ID", "1")
    monkeypatch.setattr(tb, "send_message", lambda *a, **k: False)
    monkeypatch.setattr(tb, "_email_alert", lambda *a, **k: False)
    monkeypatch.setattr(ss.store, "add_event", lambda *a, **k: False)
    assert tb.send_alert("x", "error", private=True) is False
    monkeypatch.setattr(ss.store, "add_event", lambda *a, **k: True)
    assert tb.send_alert("x", "error", private=True) is True
    monkeypatch.setattr(tb, "send_message", lambda *a, **k: True)
    assert tb.send_alert("x", "info", web_event=False, private=True) is True


def test_reconcile_non_claimer_keeps_marker(monkeypatch, tmp_path):
    """Codex 12/05 第 2 輪：兩台同時對帳，拿不到通知登記的一台不可刪標記（對方可能送不出去而撤銷）。"""
    st, calls = _real(monkeypatch, tmp_path)
    scanner_mod._push_pending_mark("run-A", "0820", [_sig("2330")])
    assert st.claim_notice("alert:unpushed:run-A", 3600)        # 另一台正在通知
    scanner_mod.check_unpushed_signals("t", now=_later())
    assert _pending(st) == {"run-A"} and calls == []
    st.release_notice("alert:unpushed:run-A")                   # 對方送不出去、撤銷
    scanner_mod.check_unpushed_signals("t", now=_later())
    assert len(calls) == 1 and _pending(st) == set()


def test_claimer_dies_reconcile_takes_over_after_lease(monkeypatch, tmp_path):
    """Codex 12/05 第 3 輪：登記通知後、送出前程序被砍掉（登記留著）。不可因批次放太久就刪標記；
    租約到期後對帳要接手通知站主。"""
    import time as _time
    st, calls = _real(monkeypatch, tmp_path)
    scanner_mod._push_pending_mark("run-B", "0820", [_sig("2317")])
    assert st.claim_notice("alert:unpushed:run-B", scanner_mod.UNPUSHED_NOTICE_LEASE_SEC)   # 登記後死掉
    scanner_mod.check_unpushed_signals("t", now=_later(3 * 86400))
    assert _pending(st) == {"run-B"} and calls == []                                       # 租約內：不通知、不刪
    real = _time.time
    monkeypatch.setattr(_time, "time", lambda: real() + 3600 + 5)          # 最多 1 小時後必須能接手
    assert scanner_mod.check_unpushed_signals("t", now=_later(3 * 86400)) is True
    assert len(calls) == 1 and "股2317" in calls[0][0] and _pending(st) == set()


def test_immediate_notice_exception_releases_claim(monkeypatch, tmp_path):
    """Codex 12/05 第 3 輪：即時通知拋例外時要撤銷登記，對帳下一輪就能通知（不必等租約到期）。"""
    st, calls = _real(monkeypatch, tmp_path)
    import telegram_bot
    sigs = [_sig("2330")]
    scanner_mod._push_pending_mark("r-2", "1830", sigs)

    def _boom(*a, **k):
        raise RuntimeError("telegram down")
    monkeypatch.setattr(telegram_bot, "send_alert", _boom)
    scanner_mod._notify_unpushed_now("r-2", "1830", sigs, "error")
    assert _pending(st) == {"r-2"}
    monkeypatch.setattr(telegram_bot, "send_alert", lambda msg, lvl="info", **k: calls.append((msg, lvl, k)) or True)
    assert scanner_mod.check_unpushed_signals("t", now=_later()) is True
    assert len(calls) == 1 and _pending(st) == set()


def _close_env(monkeypatch, push_res, alert_res):
    import scanner as sc
    import telegram_bot as tb
    import state_store as ss
    alerts = []
    monkeypatch.setattr(tb, "push_signal", lambda s, **k: push_res(s))
    monkeypatch.setattr(tb, "send_daily_report", lambda *a, **k: None)
    monkeypatch.setattr(tb, "send_alert", lambda msg, *a, **k: alerts.append(msg) or alert_res)
    monkeypatch.setattr(ss.store, "get_meta", lambda k, d=None: d)
    monkeypatch.setattr(ss.store, "set_meta", lambda *a, **k: True)
    monkeypatch.setattr(sc.time, "sleep", lambda s: None)
    eng = sc.TWScanEngine()
    monkeypatch.setattr(eng, "_apply_notify_prefs", lambda s: s)
    monkeypatch.setattr(eng, "_session_note_delivered", lambda d: None)
    import shadow
    monkeypatch.setattr(shadow, "mark_delivered", lambda d, bar_date=None: None)
    return eng, alerts


def test_close_push_failure_with_undelivered_alert_is_partial(monkeypatch):
    """Codex 12/05 第 3 輪：16:30 逐檔推播沒送達、失敗告警也沒有任何管道收下 → 回 partial（保留標記），
    不可被呼叫端當成 sent 清掉。告警有送達才算已通知。"""
    sigs = [{"ticker": "ZZ01.TW", "name": "測試"}]

    def _raise(s):
        raise RuntimeError("tg down")
    for push in (lambda s: {"any_ok": False}, _raise):
        eng, alerts = _close_env(monkeypatch, push, False)
        assert eng._push_signals(sigs, {}, {"scanned": 1}) == "partial"
        assert any("推播失敗" in a for a in alerts)
        eng, alerts = _close_env(monkeypatch, push, True)
        # 2026-12-06 獨立複審 R4：推播拋例外屬「可續送」→ partial（保留標記）；any_ok=False（帳本終局）告警送達即算走完
        assert eng._push_signals(sigs, {}, {"scanned": 1}) == ("partial" if push is _raise else None)
    eng, alerts = _close_env(monkeypatch, lambda s: {"any_ok": True}, False)
    assert eng._push_signals(sigs, {}, {"scanned": 1}) is None


def test_main_path_keeps_marker_when_telegram_module_unloadable():
    src = open(scanner_mod.__file__, encoding="utf-8").read()
    ps = src[src.index("    def _push_signals"):]
    assert 'return "error"' in ps[:2000]
    main = src[src.index("def _run_daily_scan_impl"):src.index("def run_consensus_fallback")]
    assert '_push_st = self._push_signals(final_signals, market_overview, stats) or "sent"' in main
    assert 'return "partial"' in ps[:ps.index("def _alert_unknown")]
    # 2026-12-06 NEW-04：08:20 定案／備援的即時通知多帶 resume_note（說明複查會依投遞帳本補送）
    assert "_notify_unpushed_now(run_id, self._slot, self._unpushed_targets(final_signals, _push_st), _push_st," in main
    fb = src[src.index("def run_consensus_fallback"):src.index("def _consensus_resume")]
    assert 'self._unpushed_targets(final, _push_st), _push_st,' in fb   # 12/06 備援加了 W08 大盤重驗，函式變長



def test_skipped_push_notifies_owner_immediately_once(monkeypatch, tmp_path):
    """Claude 審查 12/05：08:55 備援被略過時，下一次對帳要到盤後；改成當場私訊站主並列出訊號，標記清除，對帳不再重複。"""
    st, calls = _real(monkeypatch, tmp_path)
    sigs = [_sig("2330"), _sig("2317")]
    scanner_mod._push_pending_mark("fb-1", "fallback_0600", sigs)
    scanner_mod._notify_unpushed_now("fb-1", "08:55 備援（0600）", sigs, "skipped")
    assert len(calls) == 1 and calls[0][2].get("private") is True and calls[0][1] == "error"
    assert "股2330（2330）" in calls[0][0] and "08:55 備援" in calls[0][0] and "已推播過" in calls[0][0]
    assert _pending(st) == set()
    scanner_mod._push_pending_mark("fb-1", "fallback_0600", sigs)          # 同一批再出現也不重複通知
    scanner_mod._notify_unpushed_now("fb-1", "08:55 備援（0600）", sigs, "skipped")
    scanner_mod.check_unpushed_signals("t", now=_later())
    assert len(calls) == 1


def test_all_persist_failed_clears_marker_without_false_alarm(monkeypatch, tmp_path):
    """Codex 12/05 第 8 輪：標記寫入後整批入帳失敗、08:20 已推過摘要（skipped）→ 入帳後的名單是空的，
    不可留下原始標記讓對帳把沒入帳的標的誤報成推播中斷。"""
    st, calls = _real(monkeypatch, tmp_path)
    sigs = [_sig("2330"), _sig("2317")]
    scanner_mod._push_pending_mark("fb-2", "fallback_0600", sigs)
    scanner_mod._notify_unpushed_now("fb-2", "08:55 備援（0600）", [], "skipped")
    assert _pending(st) == set() and calls == []
    scanner_mod.check_unpushed_signals("t", now=_later())
    assert calls == []


def test_immediate_notice_failure_leaves_marker_for_reconcile(monkeypatch, tmp_path):
    st, calls = _real(monkeypatch, tmp_path)
    import telegram_bot
    sigs = [_sig("2330")]
    scanner_mod._push_pending_mark("r-1", "1830", sigs)
    monkeypatch.setattr(telegram_bot, "send_alert", lambda *a, **k: False)
    scanner_mod._notify_unpushed_now("r-1", "1830", sigs, "partial")
    assert _pending(st) == {"r-1"}
    monkeypatch.setattr(telegram_bot, "send_alert", lambda msg, lvl="info", **k: calls.append((msg, lvl, k)) or True)
    assert scanner_mod.check_unpushed_signals("t", now=_later()) is True
    assert len(calls) == 1 and _pending(st) == set()


def test_narrow_does_not_recreate_deleted_marker(monkeypatch, tmp_path):
    """Codex 12/05 第 6 輪：寫回名單只更新還在的標記；另一台剛對帳完刪掉的標記不可被插回去。"""
    st, calls = _real(monkeypatch, tmp_path)
    sigs = [_sig("2330"), _sig("2317")]
    scanner_mod._push_pending_mark("n-1", "1630", sigs)
    stale = st.get_meta(scanner_mod.PUSH_PENDING_PREFIX + "n-1")
    scanner_mod._push_pending_clear("n-1")                     # 讀到之後、寫回之前，另一台已通知成功並刪除
    real_get = st.get_meta
    monkeypatch.setattr(st, "get_meta", lambda k, d=None: stale if k.endswith("n-1") else real_get(k, d))
    scanner_mod._push_pending_narrow("n-1", sigs[1:], "partial")
    monkeypatch.setattr(st, "get_meta", real_get)
    assert _pending(st) == set()
    scanner_mod._push_pending_mark("n-2", "1630", sigs)
    at = st.get_meta(scanner_mod.PUSH_PENDING_PREFIX + "n-2")["at"]
    scanner_mod._push_pending_narrow("n-2", sigs[1:], "partial")
    cur = st.get_meta(scanner_mod.PUSH_PENDING_PREFIX + "n-2")
    assert cur["tickers"] == ["2317.TW"] and cur["reason"] == "partial" and cur["at"] == at
