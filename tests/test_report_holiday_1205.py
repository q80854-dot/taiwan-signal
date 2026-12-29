"""12/05 站主：台股休市日（週末、國定假日）不發盤前／盤後總整理；部署後補發也不能在休市日補。
判斷出錯時照常發送（寧可多發，不在交易日漏發）。"""
from datetime import datetime, timedelta, timezone

import pytest

import scheduled_jobs as sj

TPE = timezone(timedelta(hours=8))


@pytest.fixture
def calls(monkeypatch):
    import reports
    got = []
    monkeypatch.setattr(reports, "build_report", lambda kind, *a, **k: got.append(kind) or {"kind": kind})
    monkeypatch.setattr(sj, "_push_report_tg", lambda kind, rep: got.append("tg:" + kind))
    monkeypatch.setattr(sj, "_schedule_report_ai_retry", lambda *a, **k: None)
    return got


def _force_closed(monkeypatch, closed):
    monkeypatch.setattr(sj, "_tw_market_closed_today", lambda now=None: closed)


@pytest.mark.parametrize("job", ["job_premarket_report", "job_postmarket_report"])
def test_reports_skip_when_market_closed(monkeypatch, calls, job):
    _force_closed(monkeypatch, True)
    getattr(sj, job)()
    assert calls == []


@pytest.mark.parametrize("job,kind", [("job_premarket_report", "premarket"), ("job_postmarket_report", "postmarket")])
def test_reports_run_on_trading_day(monkeypatch, calls, job, kind):
    _force_closed(monkeypatch, False)
    getattr(sj, job)()
    assert calls == [kind, "tg:" + kind]


def test_boot_catchup_skips_when_market_closed(monkeypatch, calls):
    _force_closed(monkeypatch, True)
    from state_store import store
    monkeypatch.setattr(store, "get_meta", lambda *a, **k: "")
    sj.job_report_boot_catchup()
    assert calls == []


def test_closed_today_uses_official_calendar_and_fails_open(monkeypatch):
    assert sj._tw_market_closed_today(datetime(2026, 12, 5, 22, 0, tzinfo=TPE)) is True     # 週六
    assert sj._tw_market_closed_today(datetime(2026, 12, 7, 8, 35, tzinfo=TPE)) is False    # 週一
    import freshness

    def boom(_d):
        raise RuntimeError("休市表無法讀取")
    monkeypatch.setattr(freshness, "is_trading_day", boom)
    assert sj._tw_market_closed_today(datetime(2026, 12, 5, 22, 0, tzinfo=TPE)) is False    # 出錯照常發送
