"""12/27：休市日（週末、官方休市表）不再被當成「應該有資料」的日子。

站主收到「三大法人 T86 20261225 兩台主機都取不到」：12/25 行憲紀念日休市，系統卻一直去問那天的報表，
全市場日行情也每 10 分鐘整份重抓一次。這裡用 2026-12-25 當實例，全部不連外（休市表用 config 靜態清單）。"""
from datetime import datetime, timedelta, timezone

import pytest

import data_fetcher as df
import stock_universe as su

TPE = timezone(timedelta(hours=8))
SUN = datetime(2026, 12, 27, 16, 14, tzinfo=TPE)
MON6 = datetime(2026, 12, 28, 6, 0, tzinfo=TPE)


@pytest.fixture(autouse=True)
def _static_calendar(monkeypatch):
    monkeypatch.setattr(df, "_fetch_official_holiday_set", lambda: None)


def test_recent_open_days_skip_holiday_and_weekend():
    assert df.recent_open_days(4, SUN) == ["20261224", "20261223", "20261222", "20261221"]
    assert df.recent_open_days(3, MON6) == ["20261228", "20261224", "20261223"]


def test_scan_window_only_drops_closed_days():
    """掃描：只是不問休市日，最舊仍是第 4 個平日（不會因此找到更早的資料）。"""
    assert df._open_in_last_weekdays(4, MON6) == ["20261228", "20261224", "20261223"]


def test_long_holiday_scan_window_not_extended(monkeypatch):
    closed = {"20261224", "20261223", "20261222", "20261221", "20261225"}
    monkeypatch.setattr(df, "_inst_is_holiday", lambda ds: ds in closed)
    assert df._open_in_last_weekdays(4, MON6) == ["20261228"]
    assert df.recent_open_days(2, MON6) == ["20261228", "20261218"]
    # 長假中（整段都休市）：給最近一個交易日，不回空清單
    assert df._open_in_last_weekdays(4, SUN) == ["20261218"]


@pytest.mark.parametrize("now,want", [
    (datetime(2026, 12, 25, 16, 0, tzinfo=TPE), "2026-12-24"),    # 休市當天收盤時間後
    (SUN, "2026-12-24"),
    (MON6, "2026-12-24"),
    (datetime(2026, 12, 28, 15, 31, tzinfo=TPE), "2026-12-28"),
    (datetime(2026, 12, 28, 15, 29, tzinfo=TPE), "2026-12-24"),
])
def test_expected_quote_date_uses_official_calendar(now, want):
    assert su._expected_latest_date(now) == want


def test_quote_list_is_not_stale_over_the_holiday():
    raw = {"tse_quote_date": "2026-12-24", "otc_quote_date": "2026-12-24", "fetched_at": 0}
    assert su._date_stale(raw, SUN) is False
    assert su._date_stale(raw, MON6) is False
    assert su._date_stale(raw, datetime(2026, 12, 28, 16, 0, tzinfo=TPE)) is True     # 週一收盤後照常更新
    old = dict(raw, otc_quote_date="2026-12-23")
    assert su._date_stale(old, SUN) is True                                            # 真的落後仍會補抓


def test_calendar_failure_falls_back_to_weekdays(monkeypatch):
    import freshness
    monkeypatch.setattr(freshness, "is_trading_day", lambda d, holiday=None: 1 / 0)
    assert su._expected_latest_date(SUN) == "2026-12-25"


def test_web_never_asks_t86_for_a_closed_day(monkeypatch):
    asked = []
    row = {"2330": {"name": "台積電", "foreign_net": 1, "trust_net": 1, "total_net": 2, "dealer_net": 0, "signal": "neutral"}}
    monkeypatch.setattr(df, "_weekdays_back", (lambda f: lambda n, now=None: f(n, now or SUN))(df._weekdays_back))
    monkeypatch.setattr(df, "_inst_day", lambda ds: (asked.append(ds), (row, "ok", "twse_t86"))[1])
    for wait in (None, -1):
        df._cache_clear("inst_today"); df._inst_fail_until.clear()
        data, info = df.fetch_institutional_flow_info(wait=wait)
        assert data and info["date"] == "20261224"
    assert asked == ["20261224", "20261224"]


def test_foreign_holding_days_skip_closed():
    import company_info as ci
    assert ci._open_days(SUN, 3) == ["20261224", "20261223", "20261222"]


def test_fundamentals_web_days(monkeypatch):
    import fundamentals as F
    monkeypatch.setattr(F, "_taipei_now", lambda: SUN)
    assert F._twse_web_days() == ["20261224", "20261223"]


def test_backup_host_down_only_noted_on_closed_day(monkeypatch):
    import source_health as sh
    snap = {"sources": [{"host": "wwwc.twse.com.tw", "name": "證交所備用主機", "state": "down", "fail_incidents": 5},
                        {"host": "www.twse.com.tw", "name": "證交所", "state": "ok", "fail_incidents": 0}]}
    monkeypatch.setattr(sh, "snapshot", lambda: {"sources": [dict(x) for x in snap["sources"]], "counts": {}})
    monkeypatch.setattr(sh, "_closed_day", lambda now=None: True)
    st, txt = sh.summary()
    assert st == "info" and "備用主機連線異常" in txt
    monkeypatch.setattr(sh, "_closed_day", lambda now=None: False)
    assert sh.summary()[0] == "warn"


def test_closed_day():
    import source_health as sh
    assert sh._closed_day(SUN) and sh._closed_day(datetime(2026, 12, 25, 10, tzinfo=TPE))
    assert not sh._closed_day(MON6)


def test_inst_failure_text_is_plain(monkeypatch):
    import health
    from state_store import store
    monkeypatch.setattr(store, "get_inst_dates", lambda limit=1: ["2026-12-24"])
    t = health._inst_fail_text({"err": "證交所 T86 20261228 兩台主機都取不到（wwwc：ConnectionError ('Connection aborted.', "
                                       "RemoteDisconnected('Remote end close；www：HTTP 307（證交所安全阻擋頁，疑似短時間請求過多））"})
    assert "2026-12-24" in t and "自動重試" in t
    for raw in ("ConnectionError", "RemoteDisconnected", "HTTP", "T86"):
        assert raw not in t


def test_scan_days_add_last_open_day_after_long_holiday(monkeypatch):
    """長假後第一天：掃描多問封關日（站主 1/2 核准）；平常、短假、長假後第二天都和原本相同。"""
    assert df._inst_scan_days(MON6) == df._open_in_last_weekdays(4, MON6) == ["20261228", "20261224", "20261223"]
    closed = {"20261225", "20261224", "20261223", "20261222", "20261221"}
    monkeypatch.setattr(df, "_inst_is_holiday", lambda ds: ds in closed)
    assert df._inst_scan_days(MON6) == ["20261228", "20261218"]
    assert df._inst_scan_days(MON6 + timedelta(days=1)) == ["20261229", "20261228"]
    assert df._inst_scan_days(SUN) == ["20261218"]
    assert df._open_in_last_weekdays(4, MON6) == ["20261228"]        # 這個函式本身不變（融資餘額 1/2 起改走 _inst_scan_days）


def test_scan_after_long_holiday_gets_last_open_day(monkeypatch):
    """長假後第一天早上：今天的還沒公布，掃描用封關日的資料，日期照實標；更早的日子不用。"""
    row = {"2330": {"name": "台積電", "foreign_net": 1, "trust_net": 1, "total_net": 2, "dealer_net": 0, "signal": "neutral"}}
    closed = {"20261225", "20261224", "20261223", "20261222", "20261221"}
    asked = []
    monkeypatch.setattr(df, "_inst_is_holiday", lambda ds: ds in closed)
    monkeypatch.setattr(df, "_weekdays_back", (lambda f: lambda n, now=None: f(n, now or MON6))(df._weekdays_back))
    for have, want in (("20261218", "20261218"), ("20261217", None)):
        asked.clear()
        monkeypatch.setattr(df, "_inst_day",
                            lambda ds: (asked.append(ds), (row, "ok", "twse_t86") if ds == have else ({}, "empty", None))[1])
        df._cache_clear("inst_today"); df._inst_fail_until.clear()
        data, info = df.fetch_institutional_flow_info(wait=-1)
        assert info["date"] == want and bool(data) == bool(want) and asked == ["20261228", "20261218"]
    df._cache_clear("inst_today"); df._inst_fail_until.clear()


def test_scan_does_not_reuse_older_day_cached_by_web(monkeypatch):
    """長假後第一天：網頁找到比封關日更早的資料放進快取，掃描不可以拿去加減分（Codex 複查 12/27；1/2 起封關日可用）。"""
    row = {"2330": {"name": "台積電", "foreign_net": 1, "trust_net": 1, "total_net": 2, "dealer_net": 0, "signal": "neutral"}}
    closed = {"20261225", "20261224", "20261223", "20261222", "20261221"}
    monkeypatch.setattr(df, "_inst_is_holiday", lambda ds: ds in closed)
    monkeypatch.setattr(df, "_weekdays_back", (lambda f: lambda n, now=None: f(n, now or MON6))(df._weekdays_back))
    monkeypatch.setattr(df, "_inst_day", lambda ds: (row, "ok", "twse_t86") if ds == "20261217" else ({}, "empty", None))
    df._cache_clear("inst_today"); df._inst_fail_until.clear()
    data, info = df.fetch_institutional_flow_info()
    assert data and info["date"] == "20261217"
    data, info = df.fetch_institutional_flow_info(wait=-1)
    assert data == {} and info["date"] is None
    df._cache_clear("inst_today"); df._inst_fail_until.clear()


def test_scan_reuses_recent_cache_without_asking_again(monkeypatch):
    asked = []
    row = {"2330": {"name": "台積電", "foreign_net": 1, "trust_net": 1, "total_net": 2, "dealer_net": 0, "signal": "neutral"}}
    monkeypatch.setattr(df, "_weekdays_back", (lambda f: lambda n, now=None: f(n, now or MON6))(df._weekdays_back))
    monkeypatch.setattr(df, "_inst_day",
                        lambda ds: (asked.append(ds), (row, "ok", "twse_t86") if ds == "20261224" else ({}, "empty", None))[1])
    df._cache_clear("inst_today"); df._inst_fail_until.clear()
    df.fetch_institutional_flow_info()
    data, info = df.fetch_institutional_flow_info(wait=-1)
    assert data and info["date"] == "20261224" and asked == ["20261228", "20261224"]
    df._cache_clear("inst_today")
