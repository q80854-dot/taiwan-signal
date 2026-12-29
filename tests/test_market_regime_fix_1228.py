"""2026-12-28 第 10 項（站主核准）：大盤中期趨勢抓失敗不記 1 小時；備用來源的加權指數要核對日期。"""
import types
from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest

import data_fetcher as df
import freshness
import risk_manager as rm

TPE = timezone(timedelta(hours=8))
VIX = {"price": 15.0, "source": "cboe"}


@pytest.fixture
def w(monkeypatch):
    saved = dict(df._cache)
    df._cache.clear()
    monkeypatch.setattr(df, "_fetch_fugle_index", lambda s: None)
    monkeypatch.setattr(df, "YFINANCE_OK", True)
    monkeypatch.setattr(df, "yahoo_circuit_open", lambda: False)
    monkeypatch.setattr(df.time, "sleep", lambda s: None)
    monkeypatch.setattr(freshness, "_holiday_strict", lambda d: d.strftime("%m%d") == "1225")      # 週五休市
    yield monkeypatch
    df._cache.clear()
    df._cache.update(saved)


def _at(w, *t):
    w.setattr(freshness, "now_tpe", lambda: datetime(*t, tzinfo=TPE))


def _twse(w, *rows):
    data = [[d, "1", "1", "1", f"{c:,.2f}"] for d, c in rows]
    w.setattr(df.twse_http, "get", lambda *a, **k: types.SimpleNamespace(status_code=200, json=lambda: {"data": data}))


def _yahoo(w, *rows):
    calls = []
    h = pd.DataFrame({"Close": [c for _, c in rows]}, index=pd.to_datetime([d for d, _ in rows]))
    w.setattr(df, "_yf_history", lambda *a, **k: calls.append(1) or (h if rows else None))
    return calls


OLD = (("115/12/23", 28000.0), ("115/12/24", 28280.0))
NEW = OLD + (("115/12/28", 27440.4),)


@pytest.mark.parametrize("t,ok", [((2026, 12, 28, 8, 20), True), ((2026, 12, 28, 6, 0), True), ((2026, 12, 28, 9, 4), True),
                                  ((2026, 12, 28, 9, 5), False), ((2026, 12, 28, 16, 30), False),
                                  ((2026, 12, 26, 12, 0), True), ((2026, 12, 25, 12, 0), True)])
def test_which_day_counts_as_latest(w, t, ok):
    """手上是 12/24 的收盤：盤前、週末、休市日都算最新；開盤後就不是。"""
    _at(w, *t)
    assert df._twii_date_ok("2026-12-24") is ok and df._twii_date_ok(None) is False


def test_old_official_value_moves_on_to_the_next_source(w):
    _at(w, 2026, 12, 28, 16, 30)
    _twse(w, *OLD)
    _yahoo(w, ("2026-12-24", 28280.0), ("2026-12-28", 27440.4))
    r = df._fetch_twii()
    assert r["date"] == "2026-12-28" and r["source"].startswith("yfinance") and r["chg"] == -2.97 and "stale" not in r


def test_fresh_official_value_is_used_as_before(w):
    _at(w, 2026, 12, 28, 16, 30)
    _twse(w, *NEW)
    w.setattr(df, "_yf_history", lambda *a, **k: pytest.fail("官方已是最新，不該再問 Yahoo"))
    assert df._fetch_twii() == {"price": 27440.4, "prev": 28280.0, "chg": -2.97, "chg_pt": -839.6, "source": "twse_official", "date": "2026-12-28"}


def _index(w, twii):
    w.setattr(df, "_fetch_twii", lambda: twii)
    w.setattr(df, "_fetch_tpex", lambda: None)
    w.setattr(df, "_fetch_vix", lambda: VIX)
    w.setattr(df, "_fetch_yf_single", lambda *a: None)
    w.setattr(df, "_fetch_btc", lambda: None)
    w.setattr(df, "_fetch_gold", lambda: None)
    return df.fetch_market_index()


def test_only_yesterday_means_no_new_signals_but_value_keeps_its_date(w):
    _at(w, 2026, 12, 28, 16, 30)
    _twse(w, *OLD)
    calls = _yahoo(w, ("2026-12-23", 28000.0), ("2026-12-24", 28280.0))
    r = df._fetch_twii()
    assert r["stale"] is True and r["date"] == "2026-12-24" and r["price"] == 28280.0 and len(calls) == 1
    ix = _index(w, r)
    assert ix["market_status"] == "data_error" and ix["data_error_reason"] == "twii_stale" and "2026-12-24" in ix["market_status_zh"]
    s = df.sentiment_from_inputs(r, VIX, {"net_buy_twd": 0}, {"chg_pct": 0})
    assert s["sentiment_score"] is None and s["sentiment_missing"] == ["加權指數漲跌"]
    cb = rm.check_market_circuit_breaker({"index": {"twii": r, "vix": VIX}})
    assert cb["data_available"] is False and rm._twii_ok({"index": {"twii": r}}) is False


def test_same_day_value_still_judged_by_the_same_thresholds(w):
    t = {"price": 1.0, "prev": 1.0, "chg": 0.4, "chg_pt": 0, "source": "twse_official", "date": "2026-12-28"}
    assert _index(w, t)["market_status"] == "normal"


def test_unknown_calendar_keeps_the_original_behaviour(w):
    w.setattr(freshness, "_holiday_strict", lambda d: (_ for _ in ()).throw(RuntimeError("沒有休市表")))
    assert df._twii_date_ok("2020-01-02") is True


def test_regime_failure_is_retried_after_minutes_and_success_kept_an_hour(w):
    now, closes = [1_000_000.0], [[]]
    w.setattr(df.time, "time", lambda: now[0])
    w.setattr(df, "_twse_index_daily_closes", lambda months=5: closes[0])
    w.setattr(df, "_yf_history", lambda *a, **k: None)
    assert df.fetch_market_regime()["available"] is False
    closes[0] = [100.0 + i for i in range(80)]
    now[0] += 200
    assert df.fetch_market_regime()["available"] is False          # 幾分鐘內不重打
    now[0] += 101
    assert df.fetch_market_regime()["trend"] == "bullish"
    closes[0] = []
    now[0] += 3500
    assert df.fetch_market_regime()["trend"] == "bullish"           # 成功的結果照舊用 1 小時


def test_overview_without_regime_is_not_kept_for_thirty_minutes(w):
    now, n = [1_000_000.0], []
    w.setattr(df.time, "time", lambda: now[0])
    w.setattr(df, "_overview_ttl", lambda: 1800)
    w.setattr(df, "_fetch_market_overview_uncached", lambda: n.append(1) or df._cache_set("market_overview", {"regime": {"available": len(n) > 1}}))
    df.fetch_market_overview()
    now[0] += 299; df.fetch_market_overview(); assert len(n) == 1
    now[0] += 2; df.fetch_market_overview(); assert len(n) == 2
    now[0] += 1700; df.fetch_market_overview(); assert len(n) == 2


# ── 12/29：均線範圍內缺一整個月 → 補問一次，還是缺就用備援來源 ──
def _daily(skip=(), start="2026-08-03", end="2026-12-28", c=28000.0):
    return [(d.strftime("%Y-%m-%d"), c + i) for i, d in enumerate(pd.bdate_range(start, end)) if f"{d:%Y%m}" not in skip]


@pytest.fixture
def g(w):
    class Now(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 29, 0, 30, tzinfo=timezone.utc)
    w.setattr(df, "datetime", Now)
    asked = []

    def use(points, month=None, yahoo=()):
        w.setattr(df, "_twse_index_daily_points", lambda months=5, pause=0.0: points)
        w.setattr(df, "_twse_index_month", lambda ym: asked.append(ym) or (month or {}))
        return _yahoo(w, *yahoo)
    return use, asked, Now, w


def test_regime_full_series_is_untouched(g):
    use, asked, *_ = g
    p = _daily()
    y = use(p)
    assert df._twse_index_daily_closes(5) == [c for _, c in p] and not asked
    assert df.fetch_market_regime()["source"] == "twse_official" and not y


def test_regime_missing_month_is_asked_again(g):
    use, asked, *_ = g
    full = _daily()
    use(_daily(skip=("202611",)), {d: (0, 0, 0, c) for d, c in full if d[:7] == "2026-11"})
    assert df._twse_index_daily_closes(5) == [c for _, c in full] and asked == ["202611"]


def test_regime_missing_month_uses_backup_source(g):
    use, asked, *_ = g
    full = _daily()
    y = use(_daily(skip=("202611",)), yahoo=full)
    r = df.fetch_market_regime()
    assert r["source"] == "yfinance" and y and asked == ["202611"]
    assert r["ma60"] == round(sum(c for _, c in full[-60:]) / 60, 1)


def test_regime_missing_everywhere_is_unavailable(g):
    use, *_ = g
    use(_daily(skip=("202611",)))
    r = df.fetch_market_regime()
    assert r["available"] is False and r["bearish_regime"] is False


def test_regime_old_gap_outside_the_window_is_ignored(g):
    use, asked, *_ = g
    p = _daily(skip=("202608",), start="2026-08-03")
    use(p)
    assert df._twse_index_daily_closes(5) == [c for _, c in p] and not asked


def test_regime_month_without_trading_days_is_not_a_gap(g):
    """二月初連假到 8 日：本月還沒有交易日，不算缺。"""
    use, asked, Now, w = g
    w.setattr(Now, "now", classmethod(lambda cls, tz=None: cls(2027, 2, 9, 0, 30, tzinfo=timezone.utc)))
    p = _daily(start="2026-10-01", end="2027-01-29")
    use(p)
    w.setattr(freshness, "_holiday_strict", lambda d: d.month == 2)
    assert df._twse_index_daily_closes(5) == [c for _, c in p] and not asked
    w.setattr(freshness, "_holiday_strict", lambda d: False)
    assert df._twse_index_daily_closes(5) == [] and asked == ["202702"]
