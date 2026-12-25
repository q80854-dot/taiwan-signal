"""2026-12-04 資料新鮮度稽核：落後告警、重試間隔、排程漏跑告警、自選股法人資料日期。"""
from _appsrc import app_source  # app.py＋scheduled_jobs.py（2026-12-05 拆分後兩檔合讀）
import time
from datetime import datetime, timezone

import freshness


def _now(h, m, day="2026-12-04"):
    d = datetime.strptime(day, "%Y-%m-%d")
    return d.replace(hour=h, minute=m, tzinfo=timezone.utc)   # 台北牆上時間；freshness 只取牆上時間（overdue 用 now.tzinfo 組公布時間），標籤不影響結果


def _items(**st):
    base = {"key": "margin", "name": "融資餘額", "source": "證交所", "publish": "21:30",
            "date": "2026-12-03", "expected": "2026-12-04", "status": "late"}
    base.update(st)
    return [base]


def test_overdue_only_after_grace():
    assert freshness.overdue(_now(22, 30), _items()) == []                 # 公布後 60 分：還在寬限內
    od = freshness.overdue(_now(23, 5), _items())                          # 公布後 95 分
    assert len(od) == 1 and od[0]["key"] == "margin" and od[0]["late_min"] == 95


def test_overdue_skips_ok_and_self_monitored():
    assert freshness.overdue(_now(23, 30), _items(status="ok")) == []
    assert freshness.overdue(_now(23, 30), _items(key="scan")) == []
    assert freshness.overdue(_now(23, 30), _items(key="intraday")) == []


def test_previous_day_missing_counts_as_overdue():
    od = freshness.overdue(_now(8, 0, "2026-12-07"), _items(expected="2026-12-04", date="2026-12-03"))
    assert od and od[0]["late_min"] > 24 * 60


def test_retry_cooldown_lets_every_5min_poll_retry():
    assert freshness._RETRY_COOLDOWN_SEC < 300


def test_alert_overdue_needs_two_consecutive_polls(monkeypatch):
    import app as A
    import scheduled_jobs
    sent = []
    monkeypatch.setattr(scheduled_jobs, "_alert_once", lambda key, msg, level="error", ttl_sec=0: sent.append(key) or True)
    monkeypatch.setattr(scheduled_jobs, "_overdue_prev", set())
    it = [{"key": "margin", "name": "融資餘額", "expected": "2026-12-04", "date": None, "late_min": 100, "source": "x"}]
    A._alert_overdue(it)
    assert sent == []                       # 第一輪（可能是剛重啟、快取空的）不通知
    A._alert_overdue(it)
    assert sent == ["late:margin:2026-12-04"]
    A._alert_overdue([])                    # 恢復正常後清掉
    A._alert_overdue(it)
    assert sent == ["late:margin:2026-12-04"]


def test_missed_job_alerts_except_quiet(monkeypatch):
    import app as A
    import scheduled_jobs
    sent = []
    monkeypatch.setattr(scheduled_jobs, "_alert_once", lambda key, msg, level="error", ttl_sec=0: sent.append((key, level)) or True)

    class Ev:
        def __init__(self, jid):
            self.job_id, self.scheduled_run_time = jid, "2026-12-04 13:40"
    A._on_job_missed(Ev("intraday_check"))
    assert sent == []
    A._on_job_missed(Ev("daily_scan"))
    assert sent == [("jobmissed:daily_scan", "warning")]


def test_scheduler_defaults_have_grace():
    src = app_source()
    assert '"misfire_grace_time": 120' in src and "EVENT_JOB_MISSED" in src
    assert "scheduler.add_listener(_on_job_missed, EVENT_JOB_MISSED)" in src


def test_inst_used_date_reports_actual_day(monkeypatch):
    import data_fetcher as df
    monkeypatch.setitem(df._inst_used, "inst_today", "20261203")
    assert df.inst_used_date() == "2026-12-03"
    monkeypatch.setitem(df._inst_used, "inst_today", "")
    assert df.inst_used_date() is None


def test_watchlist_rows_carry_inst_date(monkeypatch):
    import members, data_fetcher, stock_universe
    monkeypatch.setattr(stock_universe, "build_live_universe",
                        lambda: [{"code": "2330", "name": "台積電", "market": "TSE", "close": 1000.0, "change_pct": 1.0}])
    monkeypatch.setattr(data_fetcher, "fetch_institutional_flow",
                        lambda date_str=None: {"2330": {"foreign_net": 1200, "trust_net": -5, "total_net": 1100}})
    monkeypatch.setitem(data_fetcher._inst_used, "inst_today", "20261203")
    r = members.build_rows([{"code": "2330", "market": "TSE"}], "chips")[0]
    assert r["inst_foreign"] == 1200 and r["inst_date"] == "2026-12-03"


def test_frontend_labels_inst_by_date():
    html = open("templates/dashboard.html", encoding="utf-8").read()
    assert "外資今日 ${r.inst_foreign" not in html
    assert "r.inst_date===x7Today()?'外資今日'" in html


def test_poll_runs_groups_in_parallel_with_timeout():
    src = open("freshness.py", encoding="utf-8").read()
    assert "ThreadPoolExecutor(max_workers=len(groups)" in src and "wait(futs, timeout=_POLL_WAIT_SEC)" in src


class _Clock:
    def __init__(self, h, m, wd=3):
        self.hour, self.minute, self._wd = h, m, wd

    def weekday(self):
        return self._wd

    def strftime(self, f):
        return {"%Y-%m-%d": "2026-12-04", "%H:%M": f"{self.hour:02d}:{self.minute:02d}"}[f]


def _final_setup(monkeypatch, h, m, saved):
    import app as A, realtime, data_fetcher
    import scheduled_jobs
    calls, sent = [], []
    monkeypatch.setattr(realtime, "now_tpe", lambda: _Clock(h, m))
    monkeypatch.setattr(data_fetcher, "get_market_session", lambda: {"session": "post"})
    monkeypatch.setattr(scheduled_jobs, "_final_bars_today", lambda d: saved)
    monkeypatch.setattr(scheduled_jobs, "_take_snapshot", lambda **k: calls.append(k))
    monkeypatch.setattr(scheduled_jobs, "_alert_once", lambda key, msg, level="error", ttl_sec=0: sent.append(key) or True)
    return A, calls, sent


def test_final_bars_skips_when_already_saved(monkeypatch):
    A, calls, sent = _final_setup(monkeypatch, 14, 0, True)
    A.job_final_bars()
    assert calls == [] and sent == []


def test_final_bars_retries_and_alerts_after_1600(monkeypatch):
    A, calls, sent = _final_setup(monkeypatch, 15, 0, False)
    A.job_final_bars()
    assert len(calls) == 1 and sent == []
    A, calls, sent = _final_setup(monkeypatch, 16, 0, False)
    A.job_final_bars()
    assert len(calls) == 1 and sent == ["final_bars_missing:2026-12-04"]
    A, calls, sent = _final_setup(monkeypatch, 16, 20, False)     # 16:10 之後不再打 MIS
    A.job_final_bars()
    assert calls == []


def test_mis_low_check_logs_only_never_alerts_1224(monkeypatch, caplog):
    """2026-12-24 站主指示「要真的有問題再發通知」：_mis_low_check 只記日誌，不再發 Telegram（通知交給 source_watch）。"""
    import app as A
    import scheduled_jobs
    sent = []
    monkeypatch.setattr(scheduled_jobs, "_alert_once", lambda *a, **k: sent.append(a) or True)
    monkeypatch.setitem(A._MIS_LOW, "streak", 0)
    bad, good, t = {"n_ok": 300, "n_req": 2000, "coverage": 0.15}, {"n_ok": 1900, "n_req": 2000, "coverage": 0.97}, _Clock(10, 0)
    with caplog.at_level("WARNING"):
        A._mis_low_check(bad, t); A._mis_low_check(good, t); A._mis_low_check(bad, t)
        assert A._MIS_LOW["streak"] == 1 and "連續" not in caplog.text
        A._mis_low_check(bad, t)
    assert sent == [] and "連續 2 輪 MIS 不足" in caplog.text and "使用者缺資料" in caplog.text
    monkeypatch.setitem(A._MIS_LOW, "streak", 5)
    A._mis_low_check(bad, _Clock(13, 45)); assert A._MIS_LOW["streak"] == 0      # 收盤後歸零


def test_inst_lock_wait_is_bounded(monkeypatch):
    import data_fetcher as df
    monkeypatch.setattr(df, "_INST_LOCK_WAIT", 0.05)
    monkeypatch.setattr(df, "_cache_get", lambda k, ttl: None)
    monkeypatch.setitem(df._cache, "inst_20991231", {"data": {"2330": {"foreign_net": 1}}, "ts": 0})
    assert df._inst_lock.acquire(timeout=1)
    try:
        assert df.fetch_institutional_flow("20991231") == {"2330": {"foreign_net": 1}}
        df._cache.pop("inst_20991231", None)
        assert df.fetch_institutional_flow("20991231") == {}
    finally:
        df._inst_lock.release()


def test_final_bars_partial_save_is_not_done(monkeypatch):
    import app as A
    import scheduled_jobs
    from state_store import store
    meta = {}
    monkeypatch.setattr(store, "get_meta", lambda k, d=None: meta.get(k, d))
    meta["day_bars_mis"] = {"date": "2026-12-04", "n": 791, "n_req": 2335}     # 12/01 13:40 實例：限流只拿到一部分
    assert A._final_bars_today("2026-12-04") is False
    meta["day_bars_mis"] = {"date": "2026-12-04", "n": 2286, "n_req": 2335}
    assert A._final_bars_today("2026-12-04") is True
    meta["day_bars_mis"] = {"date": "2026-12-04", "n": 2286}                    # 舊格式（沒記要求檔數）→ 繼續重抓合併
    assert A._final_bars_today("2026-12-04") is False
    meta["day_bars_mis"] = {"date": "2026-12-03", "n": 2300, "n_req": 2335}
    assert A._final_bars_today("2026-12-04") is False


def test_mis_low_streak_resets_outside_window(monkeypatch):
    import app as A
    import scheduled_jobs
    sent = []
    monkeypatch.setattr(scheduled_jobs, "_alert_once", lambda key, msg, level="error", ttl_sec=0: sent.append(key) or True)
    monkeypatch.setitem(A._MIS_LOW, "streak", 1)                 # 前一天 13:30 最後一輪不足
    A._mis_low_check({"n_ok": 0, "n_req": 2335, "coverage": 0.0}, _Clock(18, 0))
    A._mis_low_check({"n_ok": 0, "n_req": 2335, "coverage": 0.0}, _Clock(9, 10))
    assert sent == []


def test_high_frequency_jobs_do_not_alert_on_miss():
    import app as A
    import scheduled_jobs
    for jid in ("scheduler_tick", "intraday_snapshot", "final_bars", "freshness_poll", "news_watch"):
        assert jid in A._MISSED_QUIET


def test_poll_skips_group_still_running(monkeypatch):
    from concurrent.futures import Future
    monkeypatch.setattr(freshness, "status", lambda now=None: {"items": [
        {"key": "taifex", "status": "late"}, {"key": "inst", "status": "late", "expected": "2026-12-04"},
        {"key": "tse_quote", "status": "ok"}, {"key": "otc_quote", "status": "ok"}]})
    monkeypatch.setattr(freshness, "_last_try", {})
    running = Future()                                           # 上一輪期交所還沒跑完
    monkeypatch.setattr(freshness, "_inflight", {"taifex": running})
    calls = []
    import data_fetcher
    monkeypatch.setattr(data_fetcher, "collect_inst_daily", lambda d, store: calls.append(d) or (0, "empty"))
    freshness.job_poll()
    assert calls == ["20261204"]                                 # 證交所組照跑
    assert "taifex" not in freshness._last_try                   # 期交所組整組跳過，不更新重試時間
    assert freshness._inflight["taifex"] is running


def test_scanner_waits_for_inst_without_cap():
    src = open("scanner.py", encoding="utf-8").read()
    assert "fetch_institutional_flow(wait=-1)" in src


def test_early_try_window():
    hol = lambda d: False
    it = {"key": "inst", "status": "ok", "date": "2026-12-03"}
    assert freshness.early_due(it, _now(14, 59), hol) is False
    assert freshness.early_due(it, _now(15, 0), hol) is True
    assert freshness.early_due({**it, "date": "2026-12-04"}, _now(15, 5), hol) is False   # 今天已到
    assert freshness.early_due({**it, "key": "margin"}, _now(15, 5), hol) is False         # 不在提早名單
    assert freshness.early_due(it, _now(15, 5, "2026-12-05"), hol) is False                # 週六


def test_poll_early_inst_uses_today(monkeypatch):
    monkeypatch.setattr(freshness, "now_tpe", lambda: _now(15, 10))
    monkeypatch.setattr(freshness, "_is_holiday", lambda d: False)
    monkeypatch.setattr(freshness, "early_due", lambda it, now, holiday=None: it.get("key") == "inst" and it.get("date") < "2026-12-04")
    monkeypatch.setattr(freshness, "status", lambda now=None: {"items": [
        {"key": "inst", "status": "ok", "date": "2026-12-03", "expected": "2026-12-03"}]})
    monkeypatch.setattr(freshness, "_last_try", {})
    monkeypatch.setattr(freshness, "_inflight", {})
    calls = []
    import data_fetcher
    monkeypatch.setattr(data_fetcher, "collect_inst_daily", lambda d, store: calls.append(d) or (0, "empty"))
    freshness.job_poll()
    assert calls == ["20261204"]


class _Resp:
    def __init__(self, rows, code=200):
        self._rows, self.status_code = rows, code

    def json(self):
        return self._rows


def test_income_placeholder_is_not_failure(monkeypatch):
    import fundamentals as F
    ph = [{"Date": "1151203", "Year": "", "Season": "", "SecuritiesCompanyCode": "", "CompanyName": ""}]
    real = [{"SecuritiesCompanyCode": "6488", "CompanyName": "環球晶", "Year": "115", "Season": "3",
             "營業收入": "100", "營業毛利（毛損）淨額": "40", "營業利益（損失）": "20", "本期淨利（淨損）": "15"}]

    def fake_get(url, headers=None, timeout=None):
        return _Resp(real if url.endswith("_ci") else ph)
    monkeypatch.setattr(F.requests, "get", fake_get)
    monkeypatch.setattr(F, "_RETRY_SLEEP", 0)
    monkeypatch.setattr(F, "_income_none", {})
    for k in ("profitability_quality_map_otc", "profitability_quality_otc_fetch_ok", "pq_parts_O"):
        F._cache.pop(k, None)
    out = F.fetch_profitability_quality_map_otc()
    assert "6488" in out
    assert F.profitability_quality_otc_fetch_ok() is True                       # 五類都「有回應」
    ttl = F._TTL_OVERRIDE["profitability_quality_map_otc"]
    assert time.time() - F._cache["profitability_quality_map_otc"]["ts"] < 5     # 沒被設成 2 分鐘後重抓
    assert ttl > 600


def test_income_placeholder_keeps_previous_category(monkeypatch):
    import fundamentals as F
    monkeypatch.setattr(F, "_income_none", {F._income_url("fh", "L"): time.time()})
    F._cache["pq_parts_test"] = {"data": {"_fetch_twse_income_statement_fh": {"2881": {"x": 1}}}, "ts": 0}
    parts, failed = F._pq_parts_fetch("pq_parts_test", (F._fetch_twse_income_statement_fh,), lambda fn: {}, market="L")
    # 之前有過公司的類別突然變空：照舊當失敗（沿用上次資料、會重試）
    assert failed == ["_fetch_twse_income_statement_fh"] and parts["_fetch_twse_income_statement_fh"] == {"2881": {"x": 1}}
    F._cache.pop("pq_parts_test", None)


def test_income_placeholder_only_for_otc_shape(monkeypatch):
    import fundamentals as F
    monkeypatch.setattr(F, "_income_none", {})
    ph = [{"SecuritiesCompanyCode": "", "CompanyName": "", "Year": ""}]
    monkeypatch.setattr(F.requests, "get", lambda *a, **k: _Resp(ph))
    assert F._income_rows(F._income_url("fh", "O")) == []                  # 上櫃空白佔位：沒有公司
    assert F._income_url("fh", "O") in F._income_none
    assert F._income_rows(F._income_url("fh", "L")) is None                # 上市同樣形狀：當失敗
    assert F._income_url("fh", "L") not in F._income_none
    monkeypatch.setattr(F.requests, "get", lambda *a, **k: _Resp([{"message": "error"}]))
    assert F._income_rows(F._income_url("ins", "O")) is None               # 欄位對不上（錯誤訊息／改版）：當失敗
    monkeypatch.setattr(F.requests, "get", lambda *a, **k: _Resp([], code=500))
    assert F._income_rows(F._income_url("fh", "O")) is None                # 之後抓失敗：清掉「沒有公司」標記
    assert F._income_url("fh", "O") not in F._income_none


def test_taifex_stale_cache_returns_immediately_and_refreshes_once(monkeypatch):
    import threading
    import taifex as T
    gate, calls = threading.Event(), []

    def slow_fetch():
        calls.append(1)
        gate.wait(5)
        return {"futures": {"date": "2099-01-01", "items": {"外資及陸資": {"equiv_net_oi": 1}}}, "errors": []}
    monkeypatch.setattr(T, "fetch_taifex", slow_fetch)
    monkeypatch.setattr(T, "apply_finmind", lambda v: v)
    old = {"futures": {"date": "2026-12-03", "items": {"外資及陸資": {"equiv_net_oi": -5}}}, "errors": []}
    monkeypatch.setattr(T, "_cache", {"ts": 0.0, "v": old})
    monkeypatch.setattr(T, "_refreshing", {"on": False})
    t0 = time.time()
    assert T.get_taifex() is old and T.get_taifex() is old          # 過期：立刻回舊資料（含原日期）
    assert time.time() - t0 < 1
    gate.set()
    for _ in range(50):
        if not T._refreshing["on"]:
            break
        time.sleep(0.05)
    assert len(calls) == 1                                          # 兩次請求只開一條背景更新
    assert T._cache["v"]["futures"]["date"] == "2099-01-01"


def test_taifex_force_and_empty_cache_still_fetch_sync(monkeypatch):
    import taifex as T
    monkeypatch.setattr(T, "fetch_taifex", lambda: {"futures": {"date": "2026-12-04", "items": {"x": {}}}, "errors": []})
    monkeypatch.setattr(T, "apply_finmind", lambda v: v)
    monkeypatch.setattr(T, "_cache", {"ts": 0.0, "v": None})
    assert T.get_taifex()["futures"]["date"] == "2026-12-04"          # 冷啟動沒有舊資料：照舊同步抓
    monkeypatch.setattr(T, "fetch_taifex", lambda: {"futures": {"date": "2026-12-05", "items": {"x": {}}}, "errors": []})
    assert T.get_taifex(force=True)["futures"]["date"] == "2026-12-05"


def test_inst_web_request_waits_short_when_stale_copy_exists(monkeypatch):
    """2026-12-04 Codex 全系統審查：有舊資料時網頁請求只等短時間；沒有舊資料仍用一般上限；掃描（wait=-1）一律等。"""
    import data_fetcher as df
    waits = []

    class _L:
        def acquire(self, timeout=-1):
            waits.append(timeout)
            return False

    monkeypatch.setattr(df, "_inst_lock", _L())
    monkeypatch.setattr(df, "_cache_get", lambda k, ttl: None)
    monkeypatch.setitem(df._cache, "inst_20991230", {"data": {"2330": {"foreign_net": 1}}, "ts": 0})
    try:
        assert df.fetch_institutional_flow("20991230") == {"2330": {"foreign_net": 1}}
        df._cache.pop("inst_20991230", None)
        assert df.fetch_institutional_flow("20991230") == {}
        df.fetch_institutional_flow("20991230", wait=-1)
    finally:
        df._cache.pop("inst_20991230", None)
    assert waits == [df._INST_LOCK_WAIT_STALE, df._INST_LOCK_WAIT, -1]
