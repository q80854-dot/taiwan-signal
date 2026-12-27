"""2026-12-01 使用者要求「每日偵測然後回報 TG；一旦抓到問題就即時回報」。

- 健檢每小時、全天候；新出現的留意（warn／unknown）項目立即通知，同一項 12 小時內不重複。
- 每天 08:40 發系統日報（正常也發）。
- 證交所備用主機 wwwc 測試失敗立即通知、恢復通知一次；健檢顯示其狀態。
"""
from _appsrc import app_source  # app.py＋scheduled_jobs.py（2026-12-05 拆分後兩檔合讀）
import pytest
import time
from datetime import datetime, timedelta, timezone

import app
import scheduled_jobs
import health
import state_store
import twse_http


class _Mem:
    def __init__(self): self.box = {}
    def read_meta(self, k): return ("ok", self.box[k]) if k in self.box else ("missing", None)
    def get_meta(self, k, default=None): return self.box.get(k, default)
    def set_meta(self, k, v): self.box[k] = v; return True
    def claim_notice(self, k, ttl): return True



@pytest.fixture(autouse=True)
def _each_failure_is_own_incident(monkeypatch):
    """12/05：通知門檻改為「6 小時內 ≥2 次失敗事件」，同一輪連續失敗算 1 次。這裡的測試是在模擬「跨多輪持續失敗」，
    瞬間連續呼叫 record() 會被併成 1 次事件，所以讓每次失敗各算一次事件。"""
    import source_health as _sh
    monkeypatch.setattr(_sh, "_INCIDENT_GAP_SEC", -1)

def _h(items, verdict="warn"):
    return {"verdict": verdict, "counts": {"fail": sum(i["status"] == "fail" for i in items)},
            "generated_at": "2026-12-02 08:40:00", "sections": [{"title": "x", "items": items}]}


def test_new_warn_items_notified_once_then_renotified_after_12h(monkeypatch):
    mem = _Mem()
    monkeypatch.setattr(state_store, "store", mem)
    alerts = []
    monkeypatch.setattr(scheduled_jobs, "_notify_owner", lambda m, l="info": alerts.append((l, m)))
    items = [{"name": "三大法人資料", "status": "unknown", "detail": "取得失敗"},
             {"name": "月營收新鮮度", "status": "ok", "detail": "ok"}]
    monkeypatch.setattr(health, "run_health", lambda: _h(items))
    r = app.job_health_watch()
    assert r["new_warns"] == ["三大法人資料"] and len(alerts) == 1 and alerts[0][0] == "warning"
    assert "三大法人資料" in alerts[0][1] and "取得失敗" in alerts[0][1]
    app.job_health_watch()
    assert len(alerts) == 1                                              # 同一項不重複
    st = mem.box[app._HEALTH_WATCH_KEY]
    st["warn_seen"]["三大法人資料"] = (datetime.now(timezone.utc) - timedelta(hours=13)).isoformat()
    app.job_health_watch()
    assert len(alerts) == 2                                              # 超過 12 小時仍存在 → 再提醒
    monkeypatch.setattr(health, "run_health", lambda: _h([], "ok"))
    app.job_health_watch()
    assert mem.box[app._HEALTH_WATCH_KEY]["warn_seen"] == {}             # 消失後清掉，再出現會再通知
    monkeypatch.setattr(health, "run_health", lambda: _h(items))
    app.job_health_watch()
    assert len(alerts) == 3


def test_daily_report_sent_even_when_all_ok(monkeypatch):
    mem = _Mem()
    monkeypatch.setattr(state_store, "store", mem)
    alerts = []
    monkeypatch.setattr(scheduled_jobs, "_notify_owner", lambda m, l="info": alerts.append((l, m)))
    monkeypatch.setattr(scheduled_jobs, "_brief_hold", lambda part, text: False)      # 今天沒有盤前彙整（週末、休市）→ 單獨發
    monkeypatch.setattr(health, "run_health", lambda: _h([{"name": "資料庫", "status": "ok", "detail": "ok"}], "ok"))
    mem.box["twse_alt_probe"] = {"ok": True, "at": time.time(), "items": [{"ms": 120}, {"ms": 140}]}
    r = app.job_daily_health_report()
    assert r["ok"] and len(alerts) == 1 and alerts[0][0] == "info"
    msg = alerts[0][1]
    assert "每日系統健檢" in msg and "全部正常" in msg and "wwwc：連線正常" in msg


def test_daily_report_lists_problems(monkeypatch):
    mem = _Mem()
    monkeypatch.setattr(state_store, "store", mem)
    alerts = []
    monkeypatch.setattr(scheduled_jobs, "_notify_owner", lambda m, l="info": alerts.append((l, m)))
    monkeypatch.setattr(health, "run_health", lambda: _h(
        [{"name": "對外資料來源連線", "status": "fail", "detail": "證交所 TWSE 連線異常"},
         {"name": "三大法人資料", "status": "unknown", "detail": "取得失敗"}], "fail"))
    app.job_daily_health_report()
    lvl, msg = alerts[0]
    assert lvl == "error" and "🚨 異常" in msg and "證交所 TWSE 連線異常" in msg and "無法檢查" in msg
    assert "wwwc：尚未測試" in msg


def test_probe_failure_alerts_and_recovery_notifies(monkeypatch):
    mem = _Mem()
    monkeypatch.setattr(state_store, "store", mem)
    alerts = []
    monkeypatch.setattr(scheduled_jobs, "_notify_owner", lambda m, l="info": alerts.append((l, m)))
    bad = {"ok": False, "at": time.time(), "items": [{"name": "處置股票（原路徑）", "ok": False, "err": "ConnectionError x"}]}
    monkeypatch.setattr(twse_http, "probe", lambda: bad)
    app.job_twse_alt_probe()
    assert len(alerts) == 1 and alerts[0][0] == "warning" and "wwwc 測試失敗" in alerts[0][1]
    monkeypatch.setattr(twse_http, "probe", lambda: {"ok": True, "at": time.time(), "items": []})
    app.job_twse_alt_probe()
    assert len(alerts) == 2 and "已恢復正常" in alerts[1][1]
    app.job_twse_alt_probe()
    assert len(alerts) == 2                                              # 持續正常不再通知


def test_health_item_for_twse_alt(monkeypatch):
    mem = _Mem()
    monkeypatch.setattr(state_store, "store", mem)
    assert health._check_twse_alt()["status"] == "info"
    mem.box["twse_alt_probe"] = {"ok": False, "at": time.time(), "items": [{"name": "處置", "ok": False, "err": "Timeout"}]}
    assert health._check_twse_alt()["status"] == "warn"
    mem.box["twse_alt_probe"] = {"ok": True, "at": time.time() - 100 * 3600, "items": []}
    assert health._check_twse_alt()["status"] == "warn"                 # 太久沒測＝排程可能沒跑
    mem.box["twse_alt_probe"] = {"ok": True, "at": time.time(), "items": [{"name": "處置", "ms": 100}]}
    assert health._check_twse_alt()["status"] == "ok"


def test_schedules_registered():
    src = app_source()
    assert 'id="daily_health_report"' in src and "CronTrigger(hour=8, minute=40, timezone=TZ_TAIPEI)" in src
    assert 'id="twse_alt_probe"' in src


# ───────── 12/01 15:17 第一則留意通知的兩項修正 ─────────
def test_scan_uses_inst_snapshot_not_network():
    """掃描各檔只查預載快照：原本各檔呼叫 fetch_stock_institutional，預載失敗只冷卻 3 分鐘，
    掃描途中每 3 分鐘重抓一次 T86（鎖內等約 80 秒），其他執行緒超過單檔 25 秒 → 08:20 掃描 92 檔逾時。"""
    src = open(__import__("scanner").__file__, encoding="utf-8").read()
    i = src.index("pool.submit(self._scan_single_with_timeout")
    assert "_inst_snapshot" in src[i:i + 300] and "fetch_stock_institutional" not in src[i:i + 300]
    assert "def _inst_snapshot(code, date_str=None, _m=_inst):" in src


def test_fmp_402_skips_for_a_day(monkeypatch):
    import econ_calendar as ec
    calls = []

    class R:
        status_code = 402
        def json(self): return {}
    monkeypatch.setenv("FMP_API_KEY", "dummy")
    monkeypatch.setattr(ec, "_fmp_plan_skip_until", 0.0)
    monkeypatch.setattr(ec.requests, "get", lambda *a, **k: calls.append(1) or R())
    from state_store import store
    store.set_meta(ec._FMP_PLAN_META, {})
    assert ec._fmp_events("2026-12-01", "2026-12-15") is None
    assert ec._fmp_events("2026-12-01", "2026-12-15") is None
    assert len(calls) == 1                                               # 402 之後 7 天內不再打（12/27 由 24 小時改）


def test_plan_limited_host_not_a_health_warning(monkeypatch):
    import source_health as sh
    monkeypatch.setattr(sh, "_hosts", {})
    for _ in range(4):
        sh.record("https://financialmodelingprep.com/api/v3/economic_calendar", False, 100, code=402)
        sh.record("https://openapi.twse.com.tw/v1/x", True, 100, code=200)
    level, msg = sh.summary()
    assert level == "ok"                                                 # 付費端點回 402 是預期狀態
    for _ in range(4):
        sh.record("https://api.finmindtrade.com/api/v4/data", False, 100, code=402)
    level, msg = sh.summary()
    assert level == "warn" and "FinMind" in msg                          # 其他來源額度用完照舊提醒


# ───────── 12/01 19:17 留意通知的三項修正 ─────────
def test_finmind_level_denied_allmarket_not_retried(monkeypatch):
    import finmind_data as fd
    from state_store import store
    calls = []

    class R:
        status_code = 400
        def json(self): return {"status": 400, "msg": "Your level is register. Please update your user level."}
    ds = "TaiwanStockShareholding"

    def fake_get(*a, **k):
        p = k.get("params") or {}
        if p.get("dataset") == ds:                                       # 只計本資料集（避免其他背景請求干擾）
            calls.append(p.get("data_id"))
        return R()
    monkeypatch.setattr(fd.requests, "get", fake_get)
    monkeypatch.setattr(fd, "TOKEN", "")
    try:
        r1 = fd.fm_get(ds, None, "2026-12-01", "2026-12-01", force=True)
        assert len(calls) == 1 and fd.level_denied(ds) and "level" in (r1["error"] or "")
        r2 = fd.fm_get(ds, None, "2026-12-01", "2026-12-01", force=True)
        assert len(calls) == 1 and "帳號等級" in r2["error"]                # 不再打
        fd._level_denied.clear()
        assert fd.level_denied(ds)                                       # 存在資料庫，重啟後仍記得
        fd.fm_get(ds, "2330", "2026-12-01", "2026-12-01", force=True)
        assert len(calls) == 2                                           # 帶代號的單檔查詢不受影響
    finally:
        store.set_meta(f"fm:level_denied:{ds}", "0")
        fd._level_denied.clear()


def test_inst_crosscheck_skipped_when_level_denied(monkeypatch):
    import data_fetcher as df
    import finmind_data as fd
    monkeypatch.setattr(fd, "level_denied", lambda ds: True)
    monkeypatch.setattr(df, "_inst_fm", lambda d: (_ for _ in ()).throw(AssertionError("不該查 FinMind")))
    assert df.inst_crosscheck(object()) is None


def test_material_news_ok_flag_after_fresh_restart(monkeypatch):
    import fundamentals as fu
    monkeypatch.setattr(fu, "_fetch_material_news_map", lambda: ({"2330": [{"date": "x", "subject": "y"}]}, True))
    for k in ("material_news_risk_map", "material_news_fetch_ok", "material_news_recent_fail"):
        fu._cache.pop(k, None)
    assert fu.material_news_fetch_ok() is False                          # 還沒人抓過
    items = health.check_fundamentals()
    it = next(i for i in items if i["name"] == "重大訊息（僅上市）")
    assert it["status"] == "ok"                                          # 健檢先抓再讀旗標，不再誤報
    fu._cache.pop("material_news_fetch_ok", None)
    assert fu.material_news_fetch_ok() is True                           # 旗標快取先到期也不誤判


def test_scan_timeout_late_result_is_collected(monkeypatch):
    import scanner as sc
    eng = sc.TWScanEngine.__new__(sc.TWScanEngine)
    monkeypatch.setattr(sc.TWScanEngine, "_SCAN_SINGLE_TIMEOUT_SEC", 0.1)
    monkeypatch.setattr(eng, "_scan_single", lambda tk, *a: time.sleep(0.3) or {"ticker": tk, "score": 70})
    eng._late_futs = {}
    try:
        eng._scan_single_with_timeout("5452.TWO", {}, None, None, None, None)
        assert False, "應該逾時"
    except Exception as e:
        assert type(e).__name__ == "TimeoutError"
    assert list(eng._late_futs) == ["5452.TWO"]
    got = eng._collect_late_results(deadline_sec=2)
    assert got == {"5452.TWO": {"ticker": "5452.TWO", "score": 70}}


def test_gemini_overload_backoff_and_recovers(monkeypatch):
    """12/02 08:35 Gemini 連 3 次 503（模型過載）：改為退避 10s／30s 後重試（原本 2s／4s）。"""
    import llm
    sleeps, calls = [], []
    monkeypatch.setattr(llm, "_gemini_once", lambda m, s, u, mt, t: (calls.append(1), (None, None, "http") if len(calls) < 3 else ("OK", None, False))[1])
    import time as _time
    monkeypatch.setattr(_time, "sleep", lambda s: sleeps.append(s))
    assert llm._gemini("sys", "user", 100, 10) == "OK"
    assert sleeps == [10, 30] and len(calls) == 3


def test_source_failure_alert_explains_impact_and_handling(monkeypatch):
    """12/02 使用者要求：異常通知要能讓人即時判斷——影響什麼、系統已做什麼、需不需要人處理。"""
    import source_health as sh
    monkeypatch.setattr(sh, "_hosts", {})
    monkeypatch.setattr(sh, "_in_trading_window", lambda now=None: True)   # 交易時段：MIS 異常照舊發紅色告警
    for _ in range(5):
        sh.record("https://mis.twse.com.tw/stock/api/getStockInfo.jsp", False, 100,
                  err="RemoteDisconnected('Remote end closed connection without response')")
        sh.record("https://openapi.twse.com.tw/v1/x", True, 100, code=200)
    level, msg = sh.summary()
    assert level == "fail" and "證交所 MIS 即時報價" in msg
    # 2026-12-03：通知只寫原因類別，不帶原始例外字串（原始字串留在站主診斷頁）
    assert "最後成功 本次啟動後從未成功" in msg and "連線被對方中斷" in msg and "RemoteDisconnected" not in msg
    assert "影響：盤中即時報價" in msg and "系統已處置：" in msg and "富果" in msg and "需要你處理嗎：" in msg


def test_mis_down_off_hours_is_warn_not_fail(monkeypatch):
    """2026-12-03 使用者回報：收盤後 MIS 被證交所拒絕連線，健檢發紅色「異常」。收盤後訊號與風控不用 MIS，降為留意。"""
    import source_health as sh
    from datetime import datetime, timezone, timedelta
    tpe = timezone(timedelta(hours=8))
    assert sh._in_trading_window(datetime(2026, 12, 3, 10, 0, tzinfo=tpe))
    assert not sh._in_trading_window(datetime(2026, 12, 3, 16, 17, tzinfo=tpe))
    assert not sh._in_trading_window(datetime(2026, 12, 5, 10, 0, tzinfo=tpe))      # 週六
    monkeypatch.setattr(sh, "_hosts", {})
    monkeypatch.setattr(sh, "_in_trading_window", lambda now=None: False)
    for _ in range(5):
        sh.record("https://mis.twse.com.tw/stock/api/getStockInfo.jsp", False, 100, err="RemoteDisconnected")
        sh.record("https://openapi.twse.com.tw/v1/x", True, 100, code=200)
    level, msg = sh.summary()
    assert level == "warn" and "非交易時段" in msg and "證交所 MIS 即時報價" in msg
    # 其他關鍵來源同時異常：照舊 fail，並附註 MIS 屬盤後
    for _ in range(5):
        sh.record("https://mops.twse.com.tw/x", False, 100, err="timeout")
    level, msg = sh.summary()
    assert level == "fail" and "非交易時段" in msg
