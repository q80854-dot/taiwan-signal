"""2026-12-02 Codex 實作規劃 M2：排程應執行／完成紀錄與每分鐘排程器心跳。"""
from datetime import datetime, timedelta, timezone

import pytest

import jobrun
from state_store import store


@pytest.fixture(autouse=True)
def _hb_token(monkeypatch):
    monkeypatch.setenv("HEARTBEAT_TOKEN", "hb-test")      # 心跳細節只給站主或帶 token 的監測服務


TPE = timezone(timedelta(hours=8))


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    jobrun.ensure_table()
    with store._conn() as conn:
        conn.execute("DELETE FROM job_runs")
    import freshness
    monkeypatch.setattr(freshness, "is_trading_day", lambda d, holiday=None: d.weekday() < 5)
    yield
    with store._conn() as conn:
        conn.execute("DELETE FROM job_runs")


def _st(h, m, day=3):
    return {j["job"]: j for j in jobrun.status(datetime(2026, 12, day, h, m, tzinfo=TPE))["jobs"]}


def test_missing_vs_pending_vs_done():
    assert _st(8, 10)["final"]["state"] == "pending"                 # 還沒到 08:20
    assert _st(9, 5)["final"]["state"] == "missing"                  # 過了 08:58 完全沒開始
    jobrun.start("final", "2026-12-03")
    assert _st(8, 30)["final"]["state"] == "running"
    assert _st(9, 5)["final"]["state"] == "late"                     # 開始了但逾時沒完成
    jobrun.finish("final", "zero", occ_date="2026-12-03")
    s = _st(9, 5)
    assert s["final"]["state"] == "zero" and "final" not in jobrun.status(datetime(2026, 12, 3, 9, 5, tzinfo=TPE))["problems"]


def test_success_not_overwritten_by_later_failure():
    jobrun.start("close_scan", "2026-12-03")
    jobrun.finish("close_scan", "ok", occ_date="2026-12-03")
    jobrun.start("close_scan", "2026-12-03")                         # 另一個觸發（重疊／重跑）
    jobrun.finish("close_scan", "failed", reason="dup", occ_date="2026-12-03")
    r = jobrun.rows("2026-12-03")["close_scan"]
    assert r["result"] == "ok" and r["attempts"] == 2


def test_holiday_not_applicable():
    s = _st(10, 0, day=5)                                            # 2026-12-05 週六
    assert all(j["state"] == "not_applicable" for j in s.values())


def test_tick_and_heartbeat_stale(monkeypatch):
    jobrun.tick()
    assert jobrun.tick_age_min() is not None and jobrun.tick_age_min() < 1
    store.set_meta(jobrun.TICK_KEY, {"at": (datetime.now(timezone.utc) - timedelta(minutes=9)).isoformat()})
    import app as app_module
    j = app_module.app.test_client().get("/api/public/heartbeat?key=hb-test").get_json()
    assert "scheduler_stale" in j["problems"] and j["scheduler_tick_min_ago"] >= 9
    jobrun.tick()
    j = app_module.app.test_client().get("/api/public/heartbeat?key=hb-test").get_json()
    assert "scheduler_stale" not in j["problems"]


def test_scan_records_jobrun(monkeypatch):
    from scanner import TWScanEngine
    eng = TWScanEngine()
    monkeypatch.setattr(eng, "_run_daily_scan_impl", lambda: {"signals_sent": 0})
    eng.run_daily_scan(mode="premarket")
    today = datetime.now(TPE).strftime("%Y-%m-%d")
    assert jobrun.rows(today)["final"]["result"] == "zero"
    monkeypatch.setattr(eng, "_run_daily_scan_impl", lambda: (_ for _ in ()).throw(RuntimeError("x")))
    with store._conn() as conn:
        conn.execute("DELETE FROM job_runs")
    with pytest.raises(RuntimeError):
        eng.run_daily_scan(mode="close")
    assert jobrun.rows(today)["close_scan"]["result"] == "failed"


def test_report_records_jobrun(monkeypatch):
    import reports
    monkeypatch.setattr(reports, "_build_report_impl", lambda kind, store=None: {"narrative_source": "rule"})
    reports.build_report("premarket")
    today = datetime.now(TPE).strftime("%Y-%m-%d")
    assert jobrun.rows(today)["premarket_report"]["result"] == "ok"


def test_admin_jobs_route():
    import app as app_module
    with app_module.app.test_request_context("/api/admin/jobs"):
        j = app_module.api_admin_jobs().get_json()
    assert {x["job"] for x in j["jobs"]} == set(jobrun.EXPECTED) and "scheduler_tick_min_ago" in j
