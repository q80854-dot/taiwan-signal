"""2026-11-29 資料源備援 B6：VIX 改為 Yahoo → CBOE 官方；兩者都拿不到最近一個已收盤美股交易日
的值（FRED 晚一天也算拿不到）→ 依 CIRCUIT_BREAKER["vix_missing_stop_new"] 暫停所有新單。"""
from datetime import date, datetime, timezone

import pandas as pd
import pytest

import config
import data_fetcher as d


def _utc(s):
    return datetime.fromisoformat(s).replace(tzinfo=timezone.utc)


def test_us_holidays_2026_match_nyse_calendar():
    assert d.us_market_holidays(2026) == {
        date(2026, 1, 1), date(2026, 1, 19), date(2026, 2, 16), date(2026, 4, 3), date(2026, 5, 25),
        date(2026, 6, 19), date(2026, 7, 3), date(2026, 9, 7), date(2026, 11, 26), date(2026, 12, 25)}
    assert date(2027, 3, 26) in d.us_market_holidays(2027)          # 2027 耶穌受難日
    assert date(2027, 12, 31) not in d.us_market_holidays(2027)     # 2028 元旦逢週六不補假


@pytest.mark.parametrize("now,exp", [
    ("2026-11-27T22:30:00", date(2026, 11, 27)),   # 週五 17:30 ET 收盤後 → 當天
    ("2026-11-27T20:00:00", date(2026, 11, 25)),   # 週五 15:00 ET 尚未收盤 → 前一交易日（26 感恩節）
    ("2026-11-29T22:00:00", date(2026, 11, 27)),   # 週日（台北週一 06:00）→ 上週五
    ("2026-07-06T01:00:00", date(2026, 7, 2)),     # 7/3 獨立紀念日補假
])
def test_expected_us_close_date(now, exp):
    assert d.expected_us_close_date(_utc(now)) == exp


def _hist(rows):
    idx = pd.DatetimeIndex([pd.Timestamp(x) for x, _ in rows])
    return pd.DataFrame({"Close": [v for _, v in rows]}, index=idx)


class _Resp:
    def __init__(self, code, text):
        self.status_code, self.text = code, text


_NOW = _utc("2026-11-29T22:00:00")   # 台北 11/30（一）06:00，應有 11/27 的值


def test_yahoo_fresh_is_used(monkeypatch):
    monkeypatch.setattr(d, "_yf_history", lambda *a, **k: _hist([("2026-11-25", 20.0), ("2026-11-27", 22.0)]))
    monkeypatch.setattr(d.requests, "get", lambda *a, **k: pytest.fail("Yahoo 正常時不應打 CBOE"))
    v = d._fetch_vix(_NOW)
    assert v["source"] == "yfinance" and v["price"] == 22.0 and v["asof"] == "2026-11-27"


def test_yahoo_stale_falls_back_to_cboe(monkeypatch):
    monkeypatch.setattr(d, "_yf_history", lambda *a, **k: _hist([("2026-11-24", 20.0), ("2026-11-25", 21.0)]))
    csv = "DATE,OPEN,HIGH,LOW,CLOSE\n11/25/2026,20,22,19,21.00\n11/27/2026,21,24,20,23.50\n"
    monkeypatch.setattr(d.requests, "get", lambda *a, **k: _Resp(200, csv))
    v = d._fetch_vix(_NOW)
    assert v["source"] == "cboe" and v["price"] == 23.5 and v["prev"] == 21.0 and v["asof"] == "2026-11-27"


def test_both_stale_or_failed_returns_none(monkeypatch):
    monkeypatch.setattr(d, "_yf_history", lambda *a, **k: None)
    csv = "DATE,OPEN,HIGH,LOW,CLOSE\n11/24/2026,20,22,19,21\n11/25/2026,21,24,20,23\n"   # 晚一天（像 FRED）
    monkeypatch.setattr(d.requests, "get", lambda *a, **k: _Resp(200, csv))
    assert d._fetch_vix(_NOW) is None

    def boom(*a, **k):
        raise RuntimeError("network down")
    monkeypatch.setattr(d.requests, "get", boom)
    assert d._fetch_vix(_NOW) is None


def _index(monkeypatch, vix, twii_chg=0.3):
    monkeypatch.setattr(d, "_cache_get", lambda *a, **k: None)
    monkeypatch.setattr(d, "_cache_set", lambda k, v: v)
    monkeypatch.setattr(d, "_fetch_twii", lambda: {"price": 20000, "prev": 20000, "chg": twii_chg, "chg_pt": 0, "source": "twse"})
    monkeypatch.setattr(d, "_fetch_tpex", lambda: None)
    monkeypatch.setattr(d, "_fetch_vix", lambda *a, **k: vix)
    monkeypatch.setattr(d, "_fetch_yf_single", lambda *a, **k: None)
    monkeypatch.setattr(d, "_fetch_btc", lambda: None)
    monkeypatch.setattr(d, "_fetch_gold", lambda: None)
    return d.fetch_market_index()


def test_vix_missing_stops_new_orders(monkeypatch):
    r = _index(monkeypatch, None)
    assert r["market_status"] == "data_error" and r["data_error_reason"] == "vix_unavailable"
    assert "vix" not in r                                            # 不再以 20 頂替


def test_vix_present_normal_day_unchanged(monkeypatch):
    r = _index(monkeypatch, {"price": 18.0, "prev": 18.5, "chg": -2.7, "chg_pt": -0.5, "source": "cboe"})
    assert r["market_status"] == "normal" and "data_error_reason" not in r


def test_vix_missing_does_not_soften_crash_stop(monkeypatch):
    r = _index(monkeypatch, None, twii_chg=-4.0)
    assert r["market_status"] == "stop"


def test_rule_lives_in_frozen_circuit_breaker(monkeypatch):
    import strategy_version as sv
    assert config.CIRCUIT_BREAKER["vix_missing_stop_new"] is True
    assert "CIRCUIT_BREAKER" in sv._TRACKED
    monkeypatch.setitem(config.CIRCUIT_BREAKER, "vix_missing_stop_new", False)
    r = _index(monkeypatch, None)
    assert r["market_status"] == "normal"


# ── B10：外資金額（BFI82U）核對日期＋重試＋FinMind 備援 ──
def _bfi(date_s, amt="-60,000,000,000"):
    class R:
        status_code = 200
        def json(self):
            return {"stat": "OK", "date": date_s, "data": [
                ["自營商(自行買賣)", "9", "9", "1"], ["自營商(避險)", "9", "9", "2"], ["投信", "9", "9", "3"],
                ["外資及陸資(不含外資自營商)", "9", "9", amt], ["外資自營商", "9", "9", "4"]]}
    return R()


@pytest.fixture()
def fx(monkeypatch):
    monkeypatch.setattr(d, "_cache_get", lambda *a, **k: None)
    monkeypatch.setattr(d, "_cache_set", lambda k, v: v)
    monkeypatch.setattr(d, "_foreign_expected_date", lambda: "20261127")
    monkeypatch.setattr(d._time_mod, "sleep", lambda s: None)
    import finmind_data as fd
    monkeypatch.setattr(fd, "fm_get", lambda *a, **k: {"ok": False, "rows": []})
    return fd


def test_foreign_stale_date_is_rejected_not_current(monkeypatch, fx):
    monkeypatch.setattr(d.requests, "get", lambda *a, **k: _bfi("20261126"))
    assert d.fetch_foreign_total_flow() == {}                       # 前一天的資料不當今天


def test_foreign_requests_expected_date_and_retries(monkeypatch, fx):
    urls, n = [], [0]

    def get(url, *a, **k):
        urls.append(url); n[0] += 1
        if n[0] == 1:
            raise RuntimeError("timeout")
        return _bfi("20261127")
    monkeypatch.setattr(d.requests, "get", get)
    out = d.fetch_foreign_total_flow()
    assert out["net_buy_twd"] == -60_000_000_000 and out["source"] == "twse_bfi82u" and out["date"] == "20261127"
    assert len(urls) == 2 and all("dayDate=20261127" in u for u in urls)


def test_foreign_falls_back_to_finmind_same_day(monkeypatch, fx):
    monkeypatch.setattr(d.requests, "get", lambda *a, **k: _bfi("20261126"))
    rows = [{"date": "2026-11-27", "name": "Foreign_Investor", "buy": 100e8, "sell": 160e8},
            {"date": "2026-11-27", "name": "Investment_Trust", "buy": 10e8, "sell": 5e8},
            {"date": "2026-11-27", "name": "Dealer_self", "buy": 1e8, "sell": 2e8},
            {"date": "2026-11-27", "name": "Dealer_Hedging", "buy": 3e8, "sell": 1e8}]
    monkeypatch.setattr(fx, "fm_get", lambda *a, **k: {"ok": True, "rows": rows})
    out = d.fetch_foreign_total_flow()
    assert out["source"] == "finmind" and out["net_buy_twd"] == -60e8
    assert out["amounts"] == {"foreign": -60e8, "trust": 5e8, "dealer": 1e8, "total": -54e8}
    assert out["signal"] == "strong_sell"


def test_foreign_finmind_other_day_not_used(monkeypatch, fx):
    monkeypatch.setattr(d.requests, "get", lambda *a, **k: _bfi("20261126"))
    rows = [{"date": "2026-11-26", "name": "Foreign_Investor", "buy": 1e8, "sell": 2e8}]
    monkeypatch.setattr(fx, "fm_get", lambda *a, **k: {"ok": True, "rows": rows})
    assert d.fetch_foreign_total_flow() == {}
