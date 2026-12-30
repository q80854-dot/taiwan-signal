"""12/27 不合理 K 棒即時記錄：規則和盤點一致、只記錄不擋寫入、重複不重算、寫不進去不遺失。"""
import sqlite3

import pytest

from engine import audit, barwatch as bw
from tests.test_weekly_review_1227 import _S

OK = {"date": "2026-12-28", "open": 10, "high": 11, "low": 9.5, "close": 10.5, "volume": 100, "source": "yahoo"}
CASES = [OK, dict(OK, volume=0), dict(OK, high=9), dict(OK, close=12), dict(OK, close=9), dict(OK, open=12), dict(OK, open=1),
         dict(OK, low=0), dict(OK, open=None), dict(OK, close=None, high=None), dict(OK, volume=None), dict(OK, volume=-1),
         dict(OK, open=0, high=0, low=0, close=0), dict(OK, open=-1, low=-2)]


@pytest.fixture(autouse=True)
def clean():
    for x in (bw._seen, bw._new, bw._cnt):
        x.clear()
    bw._last_flush = 0.0
    yield
    for x in (bw._seen, bw._new, bw._cnt):
        x.clear()


@pytest.mark.parametrize("b", CASES)
def test_same_rules_as_audit(b):
    c = sqlite3.connect(":memory:")
    c.execute("CREATE TABLE t(open REAL,high REAL,low REAL,close REAL,volume REAL)")
    c.execute("INSERT INTO t VALUES(?,?,?,?,?)", [b[k] for k in ("open", "high", "low", "close", "volume")])
    sql = [n for n, w in audit.BAR_RULES.items() if c.execute(f"SELECT CASE WHEN {w} THEN 1 ELSE 0 END FROM t").fetchone()[0]]
    assert bw.problems(b) == sql


def test_counts_once_and_survives_restart():
    st = _S()
    bad = dict(OK, high=9)
    assert bw.check("2330.TW", "daily", [OK, bad]) == 1 and bw.check("2330.TW", "daily", [bad]) == 0
    assert bw.snapshot(st)["total"] == 1                          # 還沒寫入也看得到
    assert bw.flush(st, force=True) and bw.snapshot(st)["total"] == 1
    bw._seen.clear()                                              # 重啟後又看到同一根
    bw.check("2330.TW", "daily", [bad])
    bw.flush(st, force=True)
    s = bw.snapshot(st)
    assert s["total"] == 1 and s["by_source"] == [("yahoo", 1)] and s["items"][0]["code"] == "2330"


def test_failed_write_is_kept(monkeypatch):
    st = _S()
    bw.check("2330.TW", "daily", [dict(OK, high=9)])
    monkeypatch.setattr(st, "read_meta", lambda k: ("error", None))
    assert not bw.flush(st, force=True) and bw.snapshot(st) == {"error": True}
    monkeypatch.undo()
    assert bw.flush(st, force=True) and bw.snapshot(st)["total"] == 1


def test_never_raises_and_does_not_block_writes():
    assert bw.check("X", "daily", [None]) == 0
    from state_store import store
    try:
        store.upsert_ohlcv_bars("ZZ9.TW", "daily", [dict(OK, high=9)])
        assert store.get_cached_ohlcv_bars("ZZ9.TW", "daily")[0]["high"] == 9
        assert bw._new[-1]["code"] == "ZZ9"
    finally:
        with store._conn() as c:
            c.execute("DELETE FROM ohlcv_bars WHERE ticker='ZZ9.TW'")


def test_hourly_bars_are_counted_separately():
    a, b = dict(OK, high=9, date="2026-12-28 09:00"), dict(OK, high=9, date="2026-12-28 10:00")
    assert bw.check("2330.TW", "hourly", [a, b]) == 2 and bw.check("2330.TW", "hourly", [b]) == 0
    assert {x["date"] for x in bw.snapshot(_S())["items"]} == {"2026-12-28 09:00", "2026-12-28 10:00"}


def test_old_days_are_dropped_by_date():
    from datetime import datetime, timedelta
    day = lambda n: (datetime.now(bw._TPE) - timedelta(days=n)).strftime("%Y-%m-%d")
    st = _S()
    st.set_meta(bw.KEY, {"items": [], "days": {day(95): {"yahoo": 7}, day(5): {"yahoo": 2}}})
    assert bw.snapshot(st)["total"] == 2


def test_future_date_is_recorded_and_today_is_not():
    from datetime import datetime, timedelta
    ok = {"open": 1, "high": 2, "low": 1, "close": 2, "volume": 3, "source": "測試"}
    now = datetime.now(bw._TPE)
    day = lambda n: (now + timedelta(days=n)).strftime("%Y-%m-%d")
    bw._seen.clear()
    assert bw.check("9001.TW", "daily", [dict(ok, date=day(0)), dict(ok, date=day(-1))]) == 0
    assert bw.check("9001.TW", "daily", [dict(ok, date=day(1))]) == 1
    assert bw._new[-1]["why"] == ["日期在未來"]
    bw._seen.clear()
    bw._new.clear()
    bw._cnt.clear()
