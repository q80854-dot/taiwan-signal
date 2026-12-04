"""2026-12-05 使用者要求「抓不到資料的部分要更完善」：
① 外資持股比率公布時間改 21:15（實測 20:45～21:10，原 18:00 每天誤報落後），18:00 起照舊試抓；
② 部署重啟後只失敗 1 次的來源不發「成功率偏低」通知（資料另由新鮮度告警把關）；
③ 補抓外資持股時不先刪掉快取（失敗時沿用上一份）；④ 掃描開始清快取時保留外資買賣超金額。"""
import inspect
from datetime import datetime, timedelta, timezone

import freshness
import source_health as sh

TPE = timezone(timedelta(hours=8))


def test_foreign_holding_publish_time_and_early_try():
    hm = {k: t for k, _n, _s, t in freshness.DATASETS}
    assert hm["foreign_holding"] == "21:15"
    assert freshness.EARLY_TRY["foreign_holding"] == "18:00"
    # 週五 19:30：應有日期仍是前一交易日 → 不算落後、不告警
    now = datetime(2026, 12, 4, 19, 30, tzinfo=TPE)
    items = freshness.status(now, {"foreign_holding": "2026-12-03"})["items"]
    fh = next(i for i in items if i["key"] == "foreign_holding")
    assert fh["status"] == "ok"
    assert not [o for o in freshness.overdue(now, items) if o["key"] == "foreign_holding"]
    # 18:00 之後今天還沒有 → 提早試抓
    assert freshness.early_due(fh, now, holiday=lambda d: False)
    # 22:50 仍沒有 → 照常告警
    late = datetime(2026, 12, 4, 22, 50, tzinfo=TPE)
    items = freshness.status(late, {"foreign_holding": "2026-12-03"})["items"]
    assert [o for o in freshness.overdue(late, items) if o["key"] == "foreign_holding"]


def test_refetch_expires_instead_of_deleting_qfiis_cache():
    src = inspect.getsource(freshness.job_poll)
    assert 'company_info._cache.pop("qfiis"' not in src and '_e["at"] = 0' in src


def test_single_failure_blip_does_not_alert(monkeypatch):
    monkeypatch.setattr(sh, "_hosts", {})
    clock = [3_000_000.0]
    monkeypatch.setattr(sh.time, "time", lambda: clock[0])
    for _ in range(3):
        sh.record("https://www.taifex.com.tw/x", True, 80.0, 200)
    sh.record("https://www.taifex.com.tw/x", False, 20000.0, None, "ReadTimeout")
    row = sh.snapshot()["sources"][0]
    assert row["state"] == "warn" and row["fails"] == 1          # 面板照實顯示
    lvl, msg = sh.summary()
    assert lvl == "ok" and "偶發 1 次" in msg                    # 但不發留意通知
    clock[0] += 600                                              # 下一輪又失敗＝第 2 次事件
    sh.record("https://www.taifex.com.tw/x", False, 20000.0, None, "ReadTimeout")
    lvl, msg = sh.summary()
    assert lvl == "warn" and "成功率偏低" in msg                 # 跨輪仍失敗照舊告警


def test_first_attempt_failure_is_not_down(monkeypatch):
    monkeypatch.setattr(sh, "_hosts", {})
    sh.record("https://www.taifex.com.tw/x", False, 20000.0, None, "ReadTimeout")
    assert sh.snapshot()["sources"][0]["state"] == "warn"
    assert sh.summary()[0] == "ok"
    for _ in range(2):
        sh.record("https://www.taifex.com.tw/x", False, 20000.0, None, "ReadTimeout")
    assert sh.snapshot()["sources"][0]["state"] == "down"        # 面板照實顯示中斷
    assert sh.summary()[0] == "ok"                               # 同一輪重試全失敗＝1 次事件，先不通知


def test_down_across_rounds_still_fails(monkeypatch):
    monkeypatch.setattr(sh, "_hosts", {})
    clock = [4_000_000.0]
    monkeypatch.setattr(sh.time, "time", lambda: clock[0])
    for _ in range(3):
        sh.record("https://www.taifex.com.tw/x", False, 20000.0, None, "ReadTimeout")
    clock[0] += 600
    for _ in range(3):
        sh.record("https://www.taifex.com.tw/x", False, 20000.0, None, "ReadTimeout")
    assert sh.summary()[0] == "fail"                             # 跨輪仍中斷：照常紅色告警


def test_scan_cache_clear_keeps_foreign_total():
    import data_fetcher as df
    df._cache_set("foreign_total", {"date": "20261204", "net_buy_twd": 1})
    df._cache_set("ohlcv_2330_x", {"a": 1})
    df._cache_clear_all()
    assert df._cache.get("foreign_total") and "ohlcv_2330_x" not in df._cache
    df._cache_clear("foreign_total")


def test_same_round_failures_count_as_one_incident(monkeypatch):
    """Codex #11：期交所網站一輪查兩個日期、各逾時一次＝1 次事件，不通知；隔 2 分鐘以上又失敗才通知。"""
    import time as _t
    monkeypatch.setattr(sh, "_hosts", {})
    clock = [1_000_000.0]
    monkeypatch.setattr(sh.time, "time", lambda: clock[0])
    sh.record("https://www.taifex.com.tw/x", True, 80.0, 200)
    for _ in range(2):
        clock[0] += 20
        sh.record("https://www.taifex.com.tw/x", False, 20000.0, None, "ReadTimeout")
    row = sh.snapshot()["sources"][0]
    assert row["fails"] == 2 and row["fail_incidents"] == 1
    assert sh.summary()[0] == "ok"
    clock[0] += 300
    sh.record("https://www.taifex.com.tw/x", True, 80.0, 200)
    clock[0] += 600
    sh.record("https://www.taifex.com.tw/x", False, 20000.0, None, "ReadTimeout")
    assert sh.snapshot()["sources"][0]["fail_incidents"] == 2 and sh.summary()[0] == "warn"


def test_restart_single_round_failures_not_down(monkeypatch):
    monkeypatch.setattr(sh, "_hosts", {})
    clock = [2_000_000.0]
    monkeypatch.setattr(sh.time, "time", lambda: clock[0])
    for _ in range(2):
        clock[0] += 20
        sh.record("https://www.taifex.com.tw/x", False, 20000.0, None, "ReadTimeout")
    assert sh.snapshot()["sources"][0]["state"] == "warn" and sh.summary()[0] == "ok"


def test_foreign_holding_date_uses_tse_leg(monkeypatch):
    import company_info
    monkeypatch.setitem(company_info._cache, "qfiis", {"at": 0, "data": {
        "6488": {"date": "20261204", "market": "OTC"}, "2330": {"date": "20261203", "market": "TSE", "stale": True}}})
    assert freshness.current_dates()["foreign_holding"] == "2026-12-03"


def test_incidents_only_count_recent_window_and_interleaved(monkeypatch):
    t = 5_000_000.0
    assert sh._incidents([t - 86400, t - 10], now=t) == 1          # 昨天那次不算
    assert sh._incidents([t - 3600, t - 10], now=t) == 2
    # 高頻交錯成功／失敗（每 30 秒一次）：中間有成功就算新的事件
    monkeypatch.setattr(sh, "_hosts", {})
    clock = [t]
    monkeypatch.setattr(sh.time, "time", lambda: clock[0])
    for ok in (True, False, True, False, True, False):
        clock[0] += 30
        sh.record("https://www.taifex.com.tw/x", ok, 80.0, 200 if ok else None, None if ok else "ReadTimeout")
    assert sh.snapshot()["sources"][0]["fail_incidents"] == 3
    assert sh.summary()[0] == "warn"
