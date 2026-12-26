"""2026-11-29 一天 5 次正式掃描（第 4a 階段，docs/ops/SCAN_5X_DESIGN_1129.md）。

以真實掃描主流程（_run_daily_scan_impl）跑「16:30 → 18:30 → 22:00」，只把資料來源、推播換成假的：
- 後續掃描只補發（已推的不重推、不撤回），網頁今日訊號累加；
- 同一交易時段合計上限＝2 × 單次上限（與原本 16:30＋08:20 兩次相同）；
- 分數下修／不再符合提醒只發一次，且只針對確實掃描成功的標的；
- 每個時段寫完成標記；補發掃描不寫學習資料。
"""
from datetime import datetime, timedelta, timezone

import pytest

import scanner as scanner_mod
from scanner import TWScanEngine

_TPE = timezone(timedelta(hours=8))
_TARGET = "2099-01-05"
_PFX = "Z95"


def _sig(code, score):
    return {"id": f"{_PFX}{code}-{score}-{datetime.now().timestamp()}", "ticker": f"{_PFX}{code}.TW",
            "code": f"{_PFX}{code}", "name": f"測試{code}", "direction": "buy", "score": score,
            "current_price": 100.0, "entry_price": 100.0, "stop_loss": 95.0, "tp1": 110.0,
            "suggested_shares": 10, "risk_twd": 50.0}


@pytest.fixture()
def env(monkeypatch):
    from state_store import store
    import stock_universe, data_fetcher, shadow, telegram_bot as tb
    universe = [f"{_PFX}{c}.TW" for c in "ABCDEF"]
    plan = {}                      # 每一輪：ticker → signal / None / "error"
    pushed, alerts, reports, shadow_calls = [], [], [], []

    monkeypatch.setattr(stock_universe, "get_scan_batches", lambda batch_size=50: [universe])
    monkeypatch.setattr(data_fetcher, "fetch_market_overview",
                        lambda: {"can_trade": True, "market_status": "normal", "sentiment_score": 30,
                                 "margin": {"date": "20990102"}, "foreign": {"date": "20990102"},
                                 # 12/06 W08：大盤漲跌幅、VIX 缺失時不發多單（08:55 備援也會重驗），測試給有效值
                                 "index": {"twii": {"chg": 0.3, "source": "test"}, "vix": {"price": 15.0, "source": "test"}}})
    monkeypatch.setattr(data_fetcher, "_cache_clear_all", lambda: None)
    monkeypatch.setattr(data_fetcher, "fetch_institutional_flow", lambda *a, **k: {})
    for fn in ("capture_candidates", "flush_controls", "flush_rejects", "resolve_pending",
               "finish_run", "mark_delivered", "discard_run"):
        monkeypatch.setattr(shadow, fn, lambda *a, _fn=fn, **k: shadow_calls.append(_fn))
    monkeypatch.setattr(shadow, "begin_run", lambda note="", slot=None, bar_date=None: shadow_calls.append(f"begin_run:{slot}"))
    monkeypatch.setattr(shadow, "record_cutover", lambda bd, slot: shadow_calls.append(f"cutover:{bd}:{slot}"))
    has_run = {"v": True}
    monkeypatch.setattr(shadow, "has_run_for", lambda bd, default=True: has_run["v"])
    marked = []
    monkeypatch.setattr(shadow, "mark_sent", lambda tks, bar_date=None: marked.append((sorted(tks), bar_date)))
    monkeypatch.setattr(shadow, "backfill_session_marks",
                        lambda tks, bd, dl: marked.append((sorted(tks), bd)) or shadow_calls.append("backfill"))
    import strategies.store as _ss
    monkeypatch.setattr(_ss, "resolve_pending", lambda: {})
    monkeypatch.setattr(tb, "push_signal", lambda s, **k: pushed.append(s["ticker"]) or {"any_ok": True})
    monkeypatch.setattr(tb, "send_alert", lambda msg, *a, **k: alerts.append(msg))
    monkeypatch.setattr(scanner_mod.time, "sleep", lambda s: None)

    _orig_read = store.read_pending_signals

    def _read(limit=500):
        st, rows = _orig_read(limit)
        return st, [r for r in rows if str(r.get("ticker", "")).startswith(_PFX)]
    monkeypatch.setattr(store, "read_pending_signals", _read)

    import config
    monkeypatch.setitem(config.SESSION_CONSENSUS, "enabled", False)   # 這組測試驗「每次掃描直接推送」舊路徑；綜合定案見 test_consensus_1130
    eng = TWScanEngine()
    eng.signals_today = []

    def _scan(tk, *a, **k):
        v = plan.get(tk)
        if v == "error":
            raise RuntimeError("boom")
        return dict(v) if v else None
    monkeypatch.setattr(eng, "_scan_single_with_timeout", _scan)
    monkeypatch.setattr(eng, "_resolve_pending_signals", lambda: None)
    monkeypatch.setattr(eng, "_risk_gate", lambda st: {"skip": False, "hc_mode": False, "hc_record": {},
                                                       "msgs": [], "risk_unknown": False})
    monkeypatch.setattr(eng, "_filter_and_rank", lambda sigs, mo, act=None, pos=None:
                        sorted([s for s in sigs if s["ticker"] not in (act or set())], key=lambda x: -x["score"]))
    monkeypatch.setattr(eng, "_cash_risk_fit", lambda fs, ap: (fs, None))
    monkeypatch.setattr(eng, "_expected_bar_date", lambda: "2099-01-02")
    monkeypatch.setattr(eng, "_apply_notify_prefs", lambda s: s)
    monkeypatch.setattr(eng, "_push_signals", lambda sigs, mo, st: reports.append([s["ticker"] for s in sigs]))
    monkeypatch.setattr(TWScanEngine, "target_session", staticmethod(lambda now=None: _TARGET))
    yield {"eng": eng, "plan": plan, "pushed": pushed, "alerts": alerts, "reports": reports,
           "shadow": shadow_calls, "store": store, "has_run": has_run, "marked": marked}
    today = datetime.now(_TPE).strftime("%Y-%m-%d")
    with store._conn() as conn:
        conn.execute("DELETE FROM signals WHERE ticker LIKE ?", (_PFX + "%",))
    for k in (f"session_sent:{_TARGET}", f"session_scans:{_TARGET}", f"consensus_done:{_TARGET}",
              f"consensus_state:{_TARGET}", f"consensus_recheck:{_TARGET}",     # 2026-12-06 NEW-04／05 定案持久狀態
              *[f"session_cands:{_TARGET}:{x}" for x in ("1630", "1830", "2200", "0600")],
              "addon_sent_date:0600", "addon_sent_date:0820",
              "premarket_sent_date", "addon_sent_date:1830", "addon_sent_date:2200",
              f"scan_slot_done:{today}:1630", f"scan_slot_done:{today}:1830", f"scan_slot_done:{today}:2200"):
        try:
            store.set_meta(k, None)
        except Exception:
            pass


def _tk(c):
    return f"{_PFX}{c}.TW"


def test_five_scans_add_only_with_session_cap_and_reminders(env):
    eng, plan, store = env["eng"], env["plan"], env["store"]
    today = datetime.now(_TPE).strftime("%Y-%m-%d")

    # 16:30：情緒 30 → 單次上限 2；交易時段合計上限 4
    plan.update({_tk("A"): _sig("A", 90), _tk("B"): _sig("B", 85), _tk("C"): _sig("C", 80)})
    eng.run_daily_scan()
    assert env["reports"] == [[_tk("A"), _tk("B")]]
    assert not any(c.startswith("begin_run") for c in env["shadow"])  # 4b：16:30 不再寫學習資料
    assert "resolve_pending" in env["shadow"] and "discard_run" in env["shadow"]   # 結算照舊在 16:30
    st = store.get_meta(f"session_sent:{_TARGET}")
    assert set(st["tickers"]) == {_tk("A"), _tk("B")} and st["tickers"][_tk("A")]["slot"] == "1630"
    assert store.get_meta(f"scan_slot_done:{today}:1630")

    # 18:30：A 分數 90→84（降 6）、B 不再符合、F 掃描錯誤（不能誤報）；C、D 補發
    env["shadow"].clear()
    plan.clear()
    plan.update({_tk("A"): _sig("A", 84), _tk("B"): None, _tk("C"): _sig("C", 80), _tk("D"): _sig("D", 79),
                 _tk("F"): "error"})
    eng.run_daily_scan(mode="addon", slot="1830")
    assert env["pushed"] == [_tk("C"), _tk("D")]                     # 已推的 A、B 不重推
    assert env["shadow"] == ["discard_run", "mark_delivered"]       # 18:30 不寫學習資料
    rem = [m for m in env["alerts"] if "稍早已推訊號的更新" in m]
    assert len(rem) == 1 and "測試A" in rem[0] and "測試B" in rem[0] and "測試F" not in rem[0]
    assert [s["ticker"] for s in eng.signals_today] == [_tk("A"), _tk("B"), _tk("C"), _tk("D")]   # 網頁累加
    sig_c = next(s for s in eng.signals_today if s["ticker"] == _tk("C"))
    assert sig_c["scan_slot"] == "1830" and sig_c["target_session"] == _TARGET
    assert sig_c["margin_date"] == "20990102" and sig_c["foreign_date"] == "20990102"
    assert store.get_meta(f"scan_slot_done:{today}:1830")

    # 22:00：E 95 分，但交易時段已推滿 4 檔 → 不再發；A 已提醒過不重複
    env["alerts"].clear()
    env["pushed"].clear()
    plan.clear()
    plan.update({_tk("A"): _sig("A", 70), _tk("E"): _sig("E", 95)})
    env["has_run"]["v"] = False                                     # 這個資料日還沒有影子收集紀錄
    eng.run_daily_scan(mode="addon", slot="2200")
    assert env["pushed"] == []
    assert not any("稍早已推訊號的更新" in m and "測試A" in m for m in env["alerts"])
    assert not any("補發掃描完成" in m for m in env["alerts"])     # 22:00 沒有新東西 → 不推摘要
    assert len(store.get_meta(f"session_sent:{_TARGET}")["tickers"]) == 4
    # 4b：22:00 寫影子學習資料（sample_slot=2200），並補標稍早 16:30／18:30 已推的 4 檔
    assert "begin_run:2200" in env["shadow"] and "capture_candidates" in env["shadow"]
    assert "cutover:2099-01-02:2200" in env["shadow"] and "finish_run" in env["shadow"]
    assert (sorted([_tk("A"), _tk("B"), _tk("C"), _tk("D")]), "2099-01-02") in env["marked"]


@pytest.mark.parametrize("has_run,expect", [(False, "begin_run:0600_fallback"), (True, None)])
def test_0600_writes_shadow_only_when_2200_missing(env, has_run, expect):
    env["has_run"]["v"] = has_run
    env["eng"].run_daily_scan(mode="addon", slot="0600")
    begun = [c for c in env["shadow"] if c.startswith("begin_run")]
    assert begun == ([expect] if expect else [])


@pytest.mark.parametrize("has_run,expect", [(False, "begin_run:2200"), (True, None)])
def test_2200_retry_does_not_write_shadow_twice(env, has_run, expect):
    """2026-12-03（Codex 最終交叉檢查）：22:00 收集已寫入、完成標記前被打斷 → 補跑時同一資料日不重複寫入。"""
    env["has_run"]["v"] = has_run
    env["eng"].run_daily_scan(mode="addon", slot="2200")
    begun = [c for c in env["shadow"] if c.startswith("begin_run")]
    assert begun == ([expect] if expect else [])


def test_no_reminders_when_bars_stale(env, monkeypatch):
    eng, plan = env["eng"], env["plan"]
    plan.update({_tk("A"): _sig("A", 90)})
    eng.run_daily_scan()
    plan.clear()

    def _stale_scan(tk, *a, **k):
        with eng._pre_lock:
            eng._pre["stale_skipped"] = eng._pre.get("stale_skipped", 0) + 1
        return None
    monkeypatch.setattr(eng, "_scan_single_with_timeout", _stale_scan)
    eng.run_daily_scan(mode="addon", slot="1830")
    assert not any("稍早已推訊號的更新" in m for m in env["alerts"])


def test_premarket_0820_keeps_daily_summary(env):
    eng, plan = env["eng"], env["plan"]
    eng.run_daily_scan(mode="premarket")
    assert any("盤前 08:20補發掃描完成" in m and "沒有符合全部條件的正式訊號" in m for m in env["alerts"])   # 2026-12-02 文字改為現行流程


def test_session_state_unreadable_fails_closed(env, monkeypatch):
    eng, plan, store = env["eng"], env["plan"], env["store"]
    plan.update({_tk("A"): _sig("A", 90)})
    _orig = store.read_meta

    def _gm(k):
        if str(k).startswith("session_sent:"):
            return ("error", None)          # 12/26 S04：真實的資料庫錯誤由 read_meta 回報，get_meta 只會吞掉
        return _orig(k)
    monkeypatch.setattr(store, "read_meta", _gm)
    eng.run_daily_scan(mode="addon", slot="1830")
    assert env["pushed"] == []


@pytest.mark.parametrize("now,exp", [
    ("2026-11-27T16:30", "2026-11-30"),   # 週五盤後 → 下週一
    ("2026-11-27T22:00", "2026-11-30"),
    ("2026-11-30T06:00", "2026-11-30"),   # 週一清晨 → 當天
    ("2026-11-30T08:20", "2026-11-30"),
    ("2026-11-28T06:00", "2026-11-30"),   # 週六（不會排程，但邏輯要對）
])
def test_target_session(monkeypatch, now, exp):
    import freshness
    monkeypatch.setattr(freshness, "is_trading_day", lambda d, holiday=None: d.weekday() < 5)
    assert TWScanEngine.target_session(datetime.fromisoformat(now).replace(tzinfo=_TPE)) == exp


def test_mark_sent_only_marks_same_bar_date():
    import shadow
    from state_store import store
    shadow.ensure_table()
    with store._conn() as conn:
        conn.execute("DELETE FROM shadow_signals WHERE ticker='Z95MS.TW'")
        for bd in ("2099-01-01", "2099-01-02"):
            conn.execute("INSERT INTO shadow_signals (ticker, kind, bar_date, sent) VALUES (?,?,?,0)",
                         ("Z95MS.TW", "candidate", bd))
    try:
        shadow.mark_sent(["Z95MS.TW"], bar_date="2099-01-01")
        with store._conn() as conn:
            rows = conn.execute("SELECT bar_date, sent FROM shadow_signals WHERE ticker='Z95MS.TW' ORDER BY bar_date").fetchall()
        assert [tuple(r) for r in rows] == [("2099-01-01", 1), ("2099-01-02", 0)]
        shadow.mark_sent(["Z95MS.TW"], bar_date="2099-01-03")         # 當天沒有候選列 → 不誤標舊列
        with store._conn() as conn:
            n = conn.execute("SELECT SUM(sent) FROM shadow_signals WHERE ticker='Z95MS.TW'").fetchone()[0]
        assert n == 1
    finally:
        with store._conn() as conn:
            conn.execute("DELETE FROM shadow_signals WHERE ticker='Z95MS.TW'")


def test_addon_jobs_scheduled():
    """測試環境不啟動排程器，改檢查排程設定原始碼：三個補發時段與各自看門狗都有註冊，既有排程不變。"""
    import inspect
    import app
    import scheduled_jobs
    src = inspect.getsource(app.setup_scheduler)
    assert '("0600", 6, 0, 6, 50), ("1830", 18, 30, 19, 20), ("2200", 22, 0, 22, 50)' in src
    assert 'id=f"addon_scan_{_slot}"' in src and 'id=f"addon_watchdog_{_slot}"' in src
    for jid in ('id="premarket_scan"', 'id="daily_scan"', 'id="scan_watchdog"', 'id="pre_scan_restart"'):
        assert jid in src


def test_addon_job_retries_when_busy(monkeypatch):
    import app
    import scheduled_jobs
    import data_fetcher
    from scanner import scanner
    monkeypatch.setattr(data_fetcher, "get_market_session", lambda: {"session": "after_market"})
    monkeypatch.setattr(type(scanner), "is_scanning", property(lambda self: True))
    added = []
    monkeypatch.setattr(app.scheduler, "add_job", lambda fn, trig, **k: added.append(k))
    app.job_addon_scan("1830")
    assert added and added[0]["args"][:2] == ["1830", 1] and added[0]["id"] == "addon_retry_1830"
    added.clear()
    sent = []
    monkeypatch.setattr(scheduled_jobs, "_alert_once", lambda key, msg, *a, **k: sent.append(key))
    app.job_addon_scan("1830", attempt=3)
    assert added == [] and sent == ["addon_busy:1830"]


# ── 4b：影子資料改由 22:00 寫入，sample_slot 區分新舊 ──
def test_sample_slot_backfill_once_and_new_rows_labelled(monkeypatch):
    import shadow
    from state_store import store
    shadow.ensure_table()
    tk = "Z95SS.TW"
    with store._conn() as conn:
        conn.execute("DELETE FROM shadow_signals WHERE ticker=?", (tk,))
        conn.execute("INSERT INTO shadow_signals (ticker, kind, bar_date) VALUES (?,?,?)", (tk, "candidate", "2099-02-01"))
    old_flag = store.get_meta("shadow_sample_slot_backfill")
    try:
        store.set_meta("shadow_sample_slot_backfill", None)
        monkeypatch.setattr(shadow, "_ready", False)
        shadow.ensure_table()                                          # 第一次：舊列回填 1630
        with store._conn() as conn:
            assert conn.execute("SELECT sample_slot FROM shadow_signals WHERE ticker=?", (tk,)).fetchone()[0] == "1630"
            conn.execute("INSERT INTO shadow_signals (ticker, kind, bar_date) VALUES (?,?,?)", (tk, "candidate", "2099-02-02"))
        assert store.get_meta("shadow_sample_slot_backfill")["value"] == "1630"
        monkeypatch.setattr(shadow, "_ready", False)
        shadow.ensure_table()                                          # 第二次：不再回填
        with store._conn() as conn:
            assert conn.execute("SELECT sample_slot FROM shadow_signals WHERE ticker=? AND bar_date='2099-02-02'",
                                (tk,)).fetchone()[0] is None
        # 新寫入的列一律帶寫入時段
        shadow.begin_run("", slot="2200")
        try:
            shadow._insert([{"bar_date": "2099-02-03", "ticker": tk, "code": "Z95SS", "name": "x", "kind": "candidate",
                             "direction": "buy", "score": 80, "entry": 10, "stop": 9, "tp1": 11, "tp2": 12, "tp3": 13,
                             "size_cat": "small", "sector": "", "features": {}, "created_at": "now"}])
        finally:
            shadow.discard_run()
        with store._conn() as conn:
            assert conn.execute("SELECT sample_slot FROM shadow_signals WHERE ticker=? AND bar_date='2099-02-03'",
                                (tk,)).fetchone()[0] == "2200"
    finally:
        with store._conn() as conn:
            conn.execute("DELETE FROM shadow_signals WHERE ticker=?", (tk,))
        store.set_meta("shadow_sample_slot_backfill", old_flag or {"value": "1630"})


def test_cutover_recorded_once_and_has_run_for():
    import shadow
    from state_store import store
    old = store.get_meta("shadow_sample_cutover")
    try:
        store.set_meta("shadow_sample_cutover", None)
        shadow.record_cutover("2099-03-02", "2200")
        shadow.record_cutover("2099-03-03", "2200")
        c = store.get_meta("shadow_sample_cutover")
        assert c["first_bar_date"] == "2099-03-02" and c["from_slot"] == "1630" and c["to_slot"] == "2200"
        assert "融資" in c["reason"]
    finally:
        store.set_meta("shadow_sample_cutover", old)
    shadow.ensure_table()
    assert shadow.has_run_for("2099-12-31") is False
    with store._conn() as conn:
        conn.execute("INSERT INTO shadow_runs (run_at, bar_date, sample_slot) VALUES ('x', '2099-12-31', '2200')")
    try:
        assert shadow.has_run_for("2099-12-31") is True
    finally:
        with store._conn() as conn:
            conn.execute("DELETE FROM shadow_runs WHERE bar_date='2099-12-31'")


def test_export_and_slo_follow_new_slot():
    import inspect
    import shadow
    import config
    assert config.SHADOW_SAMPLE_SLOT == "2200"
    assert '"sample_slot"' in inspect.getsource(shadow.export_csv)
    assert '"22:45" if SHADOW_SAMPLE_SLOT == "2200"' in inspect.getsource(shadow.slo_report)


# ── 最後一層挑選紀錄（shadow_selection，2026-11-29 使用者同意；只記錄不影響決策）──
def test_selection_log_records_each_stage(env, monkeypatch):
    eng, plan, store = env["eng"], env["plan"], env["store"]

    def _far(sigs, mo, act=None, pos=None):           # 模擬真實 _filter_and_rank 的關卡標記
        eng._sel_begin(sigs)
        keep = [s for s in sigs if s["ticker"] not in (act or set())]
        eng._sel_mark(keep, "active_dup")
        for s in keep:
            if s["ticker"] == _tk("C"):
                s["score"] -= 12; s["chip_adj"] = -12
        keep = [s for s in keep if s["score"] >= 75]
        eng._sel_mark(keep, "chip_below")
        keep = [s for s in keep if s["ticker"] != _tk("D")]
        eng._sel_mark(keep, "sector_dedupe")
        return sorted(keep, key=lambda x: -x["score"])
    monkeypatch.setattr(eng, "_filter_and_rank", _far)
    plan.update({_tk(c): _sig(c, sc) for c, sc in (("A", 90), ("B", 85), ("C", 80), ("D", 88), ("E", 78))})
    with store._conn() as conn:
        conn.execute("DELETE FROM shadow_selection WHERE ticker LIKE ?", (_PFX + "%",))
    try:
        eng.run_daily_scan()
        with store._conn() as conn:
            rows = {r["ticker"]: dict(r) for r in conn.execute(
                "SELECT * FROM shadow_selection WHERE ticker LIKE ?", (_PFX + "%",)).fetchall()}
        st = {k[len(_PFX):-3]: v["status"] for k, v in rows.items()}
        assert st == {"A": "sent", "B": "sent", "C": "chip_below", "D": "sector_dedupe", "E": "cap_cut"}
        assert rows[_tk("C")]["raw_score"] == 80 and rows[_tk("C")]["final_score"] == 68 and rows[_tk("C")]["chip_adj"] == -12
        assert rows[_tk("A")]["final_rank"] == 1 and rows[_tk("E")]["final_rank"] == 3
        assert {v["scan_slot"] for v in rows.values()} == {"1630"} and {v["target_session"] for v in rows.values()} == {_TARGET}
        import shadow
        body, n = shadow.export_selection_csv()
        assert n >= 5 and "status_zh" in body.splitlines()[0] and "名額上限" in body
    finally:
        with store._conn() as conn:
            conn.execute("DELETE FROM shadow_selection WHERE ticker LIKE ?", (_PFX + "%",))


def test_selection_log_failure_never_breaks_scan(env, monkeypatch):
    import shadow
    monkeypatch.setattr(shadow, "record_selection", lambda rows: (_ for _ in ()).throw(RuntimeError("db down")))
    env["plan"].update({_tk("A"): _sig("A", 90)})
    env["eng"].run_daily_scan()
    assert env["reports"] == [[_tk("A")]]


def test_export_endpoint_accepts_selection():
    import inspect, app
    assert 'if kind == "selection"' in inspect.getsource(app.api_admin_export)


def test_real_filter_and_rank_marks_sector_dedupe_and_active_dup(monkeypatch):
    """真實 _filter_and_rank（外部資料在測試中全部抓不到、各關卡依原設計跳過）：關卡標記照常運作、不改輸出。"""
    import fundamentals
    monkeypatch.setattr(fundamentals, "fetch_monthly_revenue_map", lambda *a, **k: {})
    eng = TWScanEngine()
    sigs = [dict(_sig("A", 90), sector="鋼鐵業"), dict(_sig("B", 85), sector="鋼鐵業"),
            dict(_sig("C", 80), sector="半導體業"), dict(_sig("D", 88), sector="航運業")]
    out = eng._filter_and_rank(sigs, {"market_status": "normal"}, active_tickers={_tk("D")}, active_positions=[])
    tks = [s["ticker"] for s in out]
    assert _tk("B") not in tks and _tk("D") not in tks and _tk("A") in tks
    assert eng._sel[_tk("D")]["status"] == "active_dup"
    assert eng._sel[_tk("B")]["status"] == "sector_dedupe"
    assert eng._sel[_tk("A")]["status"] is None and eng._sel[_tk("A")]["raw"] == 90
