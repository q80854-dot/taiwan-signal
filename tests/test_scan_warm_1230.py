"""12/30：掃描前先抓好除權息與重大訊息名單，掃描途中的股票不再一起等官方回應。"""
import pytest

import data_fetcher
import event_filter
import scanner as scanner_mod
import scheduled_jobs as sj
from config import EVENT_EXDIV_BLOCK_DAYS


@pytest.fixture()
def order(monkeypatch):
    log = []
    monkeypatch.setattr(data_fetcher, "refresh_typhoon_state", lambda *a, **k: None)
    monkeypatch.setattr(data_fetcher, "get_market_session", lambda *a, **k: {"session": "closed"})
    import stock_universe
    monkeypatch.setattr(stock_universe, "refresh_if_date_stale", lambda: False)
    monkeypatch.setattr(stock_universe, "get_official_bar", lambda code: None)
    monkeypatch.setattr(scanner_mod.scanner, "run_daily_scan", lambda *a, **k: log.append(("scan", k)))
    return log


JOBS = [(lambda: sj.job_daily_scan(force=True), {"manual": True}),
        (sj.job_premarket_scan, {"mode": "premarket"}),
        (lambda: sj.job_addon_scan("2200"), {"mode": "addon", "slot": "2200"})]


@pytest.mark.parametrize("job,kw", JOBS)
def test_lists_ready_before_scan(monkeypatch, order, job, kw):
    monkeypatch.setattr(event_filter, "check", lambda code, within_days=2: order.append(("warm", within_days)) or {})
    monkeypatch.setattr(event_filter, "exdiv_status", lambda within_days=2: "ok")
    job()
    assert order == [("warm", EVENT_EXDIV_BLOCK_DAYS), ("scan", kw)]


@pytest.mark.parametrize("job,kw", JOBS)
def test_failure_does_not_block_scan(monkeypatch, order, job, kw):
    def boom(code, within_days=2):
        raise RuntimeError("x")
    monkeypatch.setattr(event_filter, "check", boom)
    failed = []
    monkeypatch.setattr(sj, "_job_failed", lambda *a, **k: failed.append(a))
    job()
    assert order == [("scan", kw)] and not failed


def test_scan_reuses_warmed_lists(monkeypatch):
    """預先抓好之後，每檔股票查的是同一份，不再向來源要。"""
    import calendar_events
    import fundamentals
    calls = []
    today = event_filter._today_iso()
    monkeypatch.setattr(event_filter, "_cache", {})
    monkeypatch.setattr(calendar_events, "get_ex_dividend",
                        lambda days=21, force=False: calls.append("ex") or {"items": [{"code": "9901", "date": today}]})
    monkeypatch.setattr(fundamentals, "fetch_material_news_risk_map", lambda *a, **k: calls.append("news") or {"9902": ["x"]})
    sj._warm_scan_events()
    assert calls == ["ex", "news"]
    assert event_filter.check("9901", EVENT_EXDIV_BLOCK_DAYS) == {"exdiv": True, "news": False}
    assert event_filter.check("9902", EVENT_EXDIV_BLOCK_DAYS) == {"exdiv": False, "news": True}
    assert event_filter.exdiv_status(EVENT_EXDIV_BLOCK_DAYS) == "ok" and calls == ["ex", "news"]
