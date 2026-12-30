"""12/30 斷線演練第二組：休市表、日曆空清單、停班公告頁、個股日線、會員提示。"""
import time
from datetime import datetime, timedelta

import pytest

import app as A
import calendar_company as cc
import calendar_sources as cs
import calendar_store
import data_fetcher as df
import members
import source_watch


def test_builtin_holiday_list_never_replaces_the_official_one(monkeypatch):
    built_in = {"dates": ["2026-12-25"], "names": {}, "source": {"2026": "static", "2027": "static"}, "us_dates": []}
    official = {"extra": {"dates": ["2026-12-25", "2026-12-31"], "source": {"2026": "official", "2027": "static"}}}
    monkeypatch.setattr(df, "tw_holiday_calendar", lambda now=None: dict(built_in))
    with pytest.raises(calendar_store.SourceError):
        cs._fetch_holidays(official)
    assert cs._fetch_holidays({})["extra"]["dates"] == ["2026-12-25"]              # 從來沒有官方那份：照用內建清單
    monkeypatch.setattr(df, "tw_holiday_calendar", lambda now=None: dict(built_in, source={"2026": "official"}))
    assert cs._fetch_holidays(official)["extra"]["source"] == {"2026": "official"}


def _d(n):
    return (cc._today() + timedelta(days=n)).isoformat()


def test_empty_list_keeps_dates_still_ahead(monkeypatch):
    old = {"rows": [{"c": "9001", "m": "TSE", "d": _d(5)}, {"c": "9002", "m": "OTC", "d": _d(6)}]}
    new = {"T": [], "O": [{"x": 1}]}
    monkeypatch.setattr(cc, "_json", lambda url: new[url])
    parse = lambda data, mk: [{"c": "9003", "m": mk, "d": _d(7)} for _ in data]
    out = cc._both(old, {"TSE": "T", "OTC": "O"}, parse)
    assert {x["c"] for x in out["rows"]} == {"9001", "9003"} and "上市" in out["part"]
    new["O"] = []
    with pytest.raises(calendar_store.SourceError):
        cc._both(old, {"TSE": "T", "OTC": "O"}, parse)
    past = {"rows": [{"c": "9001", "m": "TSE", "d": _d(-3)}]}                       # 上一批都過了：空清單是正常的
    out = cc._both(past, {"TSE": "T", "OTC": "O"}, parse)
    assert out["part"] is None and [x["c"] for x in out["rows"]] == ["9001"]


@pytest.mark.parametrize("body,ok", [("<html>verify you are human</html>", False), ("", False),
                                     ('<p id="Header_YMD">115年12月17日</p><table class="Table_Body"><tr><td>無停班停課訊息</td></tr></table>', True)])
def test_closure_page_without_date_counts_as_failure(monkeypatch, body, ok):
    seen = []
    monkeypatch.setattr(source_watch, "outcome", lambda key, good, why="": seen.append((key, good)))
    monkeypatch.setattr(df.requests, "get", lambda *a, **k: type("R", (), {"status_code": 200, "content": body.encode()})())
    monkeypatch.setitem(df._dgpa_state, "date", None)
    res = df._dgpa_check(datetime(2026, 12, 17, 8, 30))
    monkeypatch.setitem(df._dgpa_state, "date", None)
    assert seen == [("dgpa", ok)] and res is (False if ok else None)


def test_view_without_main_block_is_short_lived_and_never_replaces_a_full_one():
    weak = lambda v: bool(v.get("bad"))
    key = "test:weak:1230"
    A._VIEW_LAST.pop(key, None)
    calls = []

    def build(v):
        def f():
            calls.append(1)
            return v
        return f
    get = lambda v: A._bounded_payload(key, build(v), 5, weak=weak)[0]
    try:
        assert get({"bad": 1}) == {"bad": 1} and get({"n": 1}) == {"bad": 1} and len(calls) == 1
        A._VIEW_LAST[key] = (time.time() - 16, {"bad": 1})
        assert get({"n": 1}) == {"n": 1}
        A._VIEW_LAST[key] = (time.time() - 61, {"n": 1})
        assert get({"bad": 1}) == {"bad": 1} and A._VIEW_LAST[key][1] == {"n": 1}
    finally:
        A._VIEW_LAST.pop(key, None)


def test_daily_bars_marked_unread_when_database_is_down(monkeypatch):
    import routes.research as rr
    from state_store import store
    monkeypatch.setattr(df, "fetch_ohlcv", lambda *a, **k: None)
    monkeypatch.setattr(A, "_long_history", lambda t: None)
    monkeypatch.setattr(store, "read_meta", lambda k: ("error", None))
    out = rr._instrument_build("9001")
    A._instrument_errors(out, owner=False)
    assert "ohlcv" in [b["block"] for b in out["failed_blocks"]]
    assert out["ohlcv_error"] == A._INSTR_NEUTRAL_ERR
    monkeypatch.setattr(store, "read_meta", lambda k: ("missing", None))
    assert not rr._instrument_build("9001").get("ohlcv_error")                      # 資料庫正常、真的沒有日線：不說成讀取失敗


def test_member_sees_the_neutral_flag_only():
    out = members._strip({"db_ok": False, "partial_numbers": True})
    assert out == {"partial_numbers": True}
