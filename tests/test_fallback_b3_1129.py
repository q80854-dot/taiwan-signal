"""2026-11-29 資料源備援 B 類第三批（使用者核准，會改正常日少數情況的行為）：
B13 缺上上季快照時趨勢留空；除權息擋單窗改用交易日。"""
from datetime import datetime, timedelta, timezone

import pytest

import event_filter as ef
import fundamentals as f

_TPE = timezone(timedelta(hours=8))


def _no_holiday(monkeypatch):
    import freshness
    monkeypatch.setattr(freshness, "is_trading_day", lambda d, holiday=None: d.weekday() < 5)


@pytest.mark.parametrize("now,end", [
    ("2026-11-23", "2026-11-25"),   # 週一 → 週三（與日曆天相同）
    ("2026-11-26", "2026-11-30"),   # 週四 → 下週一（原本只到週六）
    ("2026-11-27", "2026-12-01"),   # 週五 → 下週二（原本只到週日，看不到週一進場日）
])
def test_exdiv_window_counts_trading_days(monkeypatch, now, end):
    _no_holiday(monkeypatch)
    d = datetime.fromisoformat(now + "T16:30:00").replace(tzinfo=_TPE)
    assert ef._window_end(2, d).strftime("%Y-%m-%d") == end


def test_exdiv_window_skips_holiday(monkeypatch):
    import freshness
    hol = {"2026-12-01"}
    monkeypatch.setattr(freshness, "is_trading_day",
                        lambda d, holiday=None: d.weekday() < 5 and d.strftime("%Y-%m-%d") not in hol)
    d = datetime.fromisoformat("2026-11-27T16:30:00").replace(tzinfo=_TPE)
    assert ef._window_end(2, d).strftime("%Y-%m-%d") == "2026-12-02"


def test_friday_scan_blocks_monday_exdiv(monkeypatch):
    _no_holiday(monkeypatch)
    monkeypatch.setattr(ef, "_cache", {})
    fri = datetime(2026, 11, 27, 16, 30, tzinfo=_TPE)

    class _DT(datetime):
        @classmethod
        def now(cls, tz=None):
            return fri
    monkeypatch.setattr(ef, "datetime", _DT)
    import calendar_events
    asked = {}

    def ged(days=21):
        asked["days"] = days
        return {"items": [{"code": "2330", "date": "2026-11-30"}, {"code": "2317", "date": "2026-12-02"}]}
    monkeypatch.setattr(calendar_events, "get_ex_dividend", ged)
    s = ef.imminent_exdiv_codes(2)
    assert "2330" in s and "2317" not in s
    assert asked["days"] >= 5                                    # 抓取範圍涵蓋到下週二


# ── B13 ──
class _Store:
    def __init__(self, snaps):
        self.snaps = snaps

    def save_quarterly_margin(self, *a, **k):
        pass

    def get_quarterly_margin_snapshot(self, code, period):
        return self.snaps.get(period)


def _q(monkeypatch, period, cum, snaps):
    monkeypatch.setattr(f, "fetch_profitability_quality_map", lambda: {"2330": {"period": period, **cum}})
    import state_store
    monkeypatch.setattr(state_store, "store", _Store(snaps))
    return f.get_profitability_quality("2330")


_Q3 = {"revenue": 300.0, "gross_profit": 150.0, "operating_income": 90.0}
_Q2S = {"cum_revenue": 200.0, "cum_gross_profit": 90.0, "cum_operating_income": 50.0}
_Q1S = {"cum_revenue": 100.0, "cum_gross_profit": 40.0, "cum_operating_income": 20.0}


def test_b13_missing_two_quarters_back_leaves_trend_empty(monkeypatch):
    info = _q(monkeypatch, "2026Q3", _Q3, {"2026Q2": _Q2S})
    assert info.get("gross_margin_chg") is None and info.get("operating_margin_chg") is None
    assert info["gross_margin_pct_single_q"] == 60.0              # 單季水準照常：(150-90)/(300-200)


def test_b13_with_full_history_unchanged(monkeypatch):
    info = _q(monkeypatch, "2026Q3", _Q3, {"2026Q2": _Q2S, "2026Q1": _Q1S})
    assert info["gross_margin_chg"] == 10.0                        # 單季 60% 對單季 50%


def test_b13_q2_needs_only_q1(monkeypatch):
    q2 = {"revenue": 200.0, "gross_profit": 90.0, "operating_income": 50.0}
    info = _q(monkeypatch, "2026Q2", q2, {"2026Q1": _Q1S})
    assert info["gross_margin_chg"] == 10.0                        # Q2 單季 50% 對 Q1 40%
