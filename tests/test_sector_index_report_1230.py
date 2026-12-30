"""12/30 站主回報：收盤後總覽類股圖的漲跌整片空白。證交所開放資料 16:00 還停在前一天，類股指數沒有改用網站報表。"""
import datetime as dt

import pytest

import index_contrib
import scheduled_jobs
import sector_index as si
import stock_universe as su
import twse_http
from state_store import store

DAY = "2026-12-30"
NAMES = ["發行量加權股價指數", *[f"測{chr(0x4e00 + i)}類指數" for i in range(12)]]


def report(day="20261230", title="115年12月30日 價格指數(臺灣證券交易所)"):
    return {"stat": "OK", "date": day, "tables": [
        {"title": title, "fields": ["指數", "收盤指數", "漲跌(+/-)", "漲跌點數", "漲跌百分比(%)", "特殊處理註記"],
         "data": [[n, "101.00", "<p style ='color:red'>+</p>", "1.00", "1.00", ""] for n in NAMES]}]}


class R:
    def __init__(self, j, code=200):
        self.j, self.status_code = j, code

    def json(self):
        return self.j


@pytest.fixture
def env(monkeypatch):
    si._reset_for_test()
    store.set_meta(si.META, None)
    calls = []
    openapi = [{"日期": "1151229", "指數": n, "收盤指數": "100.00", "漲跌": "+", "漲跌點數": "1.00", "漲跌百分比": "1.01"} for n in NAMES]
    monkeypatch.setattr(index_contrib, "_get", lambda url: calls.append(url) or R(openapi))
    monkeypatch.setattr(index_contrib, "get", lambda force=False: calls.append("est") or {})
    monkeypatch.setattr(su, "_raw_mem_cache", {"tse_quote_date": DAY})
    box = {"r": R(report())}
    monkeypatch.setattr(twse_http, "get", lambda url, **k: calls.append(url) or box["r"])
    yield calls, box
    store.set_meta(si.META, None)
    si._reset_for_test()


def at(h, m):
    return dt.datetime(2026, 12, 30, h, m)


def test_report_is_used_when_openapi_is_still_on_the_previous_day(env):
    calls, _ = env
    assert si.ensure(DAY) is True
    v = store.get_meta(si.META)
    assert v["d"] == ["2026-12-29", DAY] and v["last"]["date"] == DAY and v["last"]["items"][NAMES[1]] == [101.0, 1.0]
    assert "date=20261230&type=IND" in calls[-1] and len(calls) == 2
    assert si.ensure(DAY) is True and len(calls) == 2                       # 已存就不再連線


@pytest.mark.parametrize("r", [R({"stat": "很抱歉，沒有符合條件的資料!"}), R(None, 503), R(report("20261229")),
                               R(report(title="115年12月29日 價格指數(臺灣證券交易所)"))])
def test_wrong_day_or_missing_report_is_not_stored_as_today(env, r):
    _, box = env
    box["r"] = r
    assert si.ensure(DAY) is False
    assert store.get_meta(si.META)["last"]["date"] == "2026-12-29"


def test_catch_up_only_after_quotes_are_today_and_at_most_every_five_minutes(env, monkeypatch):
    calls, box = env
    assert si.catch_up(at(14, 35)) is False                                  # 收盤報表還沒出來的時段
    su._raw_mem_cache["tse_quote_date"] = "2026-12-29"
    assert si.catch_up(at(14, 45)) is False and calls == []                  # 收盤行情還是昨天的
    su._raw_mem_cache["tse_quote_date"] = DAY
    box["r"] = R({"stat": "NO"})
    assert si.catch_up(at(14, 45)) is True and calls[-1] == "est"            # 官方還沒有 → 先備好估算
    n = len(calls)
    assert si.catch_up(at(14, 47)) is False and len(calls) == n
    si._catch["at"] = 0.0
    box["r"] = R(report())
    assert si.catch_up(at(14, 50)) is True and store.get_meta(si.META)["last"]["date"] == DAY and calls[-1] != "est"
    si._catch["at"] = 0.0
    assert si.catch_up(at(14, 55)) is False                                  # 補到了就不再連線


def test_freshness_poll_runs_catch_up_even_when_poll_fails(env, monkeypatch):
    import freshness
    seen = []
    monkeypatch.setattr("data_fetcher.refresh_typhoon_state", lambda: None)
    monkeypatch.setattr(freshness, "job_poll", lambda: 1 / 0)
    monkeypatch.setattr(scheduled_jobs, "_job_failed_repeat", lambda *a, **k: None)
    monkeypatch.setattr(si, "catch_up", lambda now: seen.append(now))
    scheduled_jobs.job_freshness_poll()
    assert len(seen) == 1
