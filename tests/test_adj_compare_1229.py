"""還原日 K 和官方自算漲跌的比對（12/29，只記錄）。"""
import os
import re
from datetime import datetime, timedelta, timezone

import pytest

from engine import adjcmp
from official_bars import Bar

TPE = timezone(timedelta(hours=8))
D = ["2026-12-21", "2026-12-22", "2026-12-23", "2026-12-24"]


def bar(close, ref):
    return Bar(close, close, close, close, 1000, ref)


def kinds(off, stored, ev=None, days=None, axis=D):
    return [(d, k) for d, k, *_ in adjcmp.compare(axis, off, set(axis if days is None else days), stored, ev or {})]


def test_same_and_wrong_adjustment_on_ex_dividend_day():
    off = {D[0]: bar(100.0, 99.0), D[1]: bar(101.0, 100.0), D[2]: bar(96.0, "x"), D[3]: bar(97.0, 96.0)}
    ev = {D[2]: {"cash": 5.0}}                                                     # 參考價 96：官方當天漲跌 0%
    ok = {D[0]: 95.05, D[1]: 96.0, D[2]: 96.0, D[3]: 97.0}
    assert kinds(off, ok, ev) == [(D[0], "unknown"), (D[1], "same"), (D[2], "same"), (D[3], "same")]
    raw = {D[0]: 100.0, D[1]: 101.0, D[2]: 96.0, D[3]: 97.0}                          # 沒有還原：那天變成 −5%
    r = adjcmp.compare(D, off, set(D), raw, ev)[2]
    assert r[1] == "ex" and r[2] == 0.0 and r[3] == pytest.approx(-4.95, abs=0.01)
    assert kinds(off, ok, {})[2] == (D[2], "unknown")                                # 沒有預告就不猜


def test_gaps_are_not_guessed():
    off = {D[0]: bar(50.0, 50.0), D[2]: bar(52.0, 51.0), D[3]: bar(53.0, 52.0)}
    st = {D[0]: 50.0, D[2]: 52.0, D[3]: 53.0}
    assert kinds(off, st, days=[D[0], D[2], D[3]])[1] == (D[2], "unknown")           # 官方存檔少一天，中間可能有事
    assert kinds(off, st)[1] == (D[2], "price")                                       # 存檔齊全、那天沒成交：參考價 51 和資料庫的 50 不同
    assert kinds(off, {D[0]: 50.0, D[3]: 53.0})[1:] == [(D[2], "missing"), (D[3], "unknown")]
    assert kinds({D[0]: bar(50.0, 50.0), D[1]: Bar(None, None, None, None, 0, None), D[2]: bar(51.0, 50.0)},
                 {D[0]: 50.0, D[2]: 51.0}) == [(D[0], "unknown"), (D[2], "same")]


def test_rounding_of_low_price_is_not_a_difference():
    assert kinds({D[0]: bar(5.0, 5.0), D[1]: bar(5.05, 5.0)}, {D[0]: 4.71, D[1]: 4.75})[1] == (D[1], "same")


def test_ex_refs_only_uses_readable_numbers():
    r = adjcmp.ex_refs([{"Code": "1101", "Date": "1151223", "Exdividend": "息", "CashDividend": "2"},
                        {"Code": "1102", "Date": "1151223", "Exdividend": "息", "CashDividend": ""},
                        {"Code": "1103", "Date": "1151223", "Exdividend": "權", "StockDividendRatio": "0.1", "CashDividend": ""}], "TSE")
    assert r[("1102", D[2])] is None and adjcmp._ref(100.0, r[("1101", D[2])]) == 98.0
    assert adjcmp._ref(110.0, r[("1103", D[2])]) == pytest.approx(100.0)
    o = adjcmp.ex_refs([{"SecuritiesCompanyCode": "6101", "ExRrightsExDividendDate": "1151223", "ExRrightsExDividend": "除權息", "CashDividend": "1"}], "OTC")
    assert o == {("6101", D[2]): None}                                                 # 上櫃預告沒有對過配股欄位，不算


def test_run_saves_summary_without_network(monkeypatch):
    import official_bars as ob
    import requests
    from engine import observe
    from state_store import store
    monkeypatch.setattr(requests, "get", lambda *a, **k: pytest.fail("不可連外"))
    monkeypatch.setattr(observe, "is_trading", lambda d: d.isoformat() in D)
    monkeypatch.setattr(adjcmp, "_events", lambda s: {"TSE": {("9901", D[2]): {"cash": 5.0}}, "OTC": {}})
    off = {"9901": {D[0]: bar(100.0, 99.0), D[1]: bar(101.0, 100.0), D[2]: bar(96.0, "x")}}
    monkeypatch.setattr(ob, "load", lambda want, since: ({m: {c: off[c] for c in cs if c in off} for m, cs in want.items()}, {m: set(D[:3]) for m in want}))
    q = "DELETE FROM ohlcv_bars WHERE tf_key='daily' AND bar_date>='2026-09-01' AND bar_date<='2026-12-31'"
    try:
        with store._conn() as c:
            c.execute(q)
            for d, v in zip(D, (100.0, 101.0, 96.0, 97.0)):
                c.execute("INSERT INTO ohlcv_bars(ticker,tf_key,bar_date,close) VALUES(?,?,?,?)", ("9901.TW", "daily", d, v))
        store.set_meta(adjcmp.KEY, {})
        now = datetime(2026, 12, 24, 7, 27, tzinfo=TPE)
        r = adjcmp.run(now)
        assert (r["tickers"], r["same"], r["ex"], r["price"], r["unknown"], r["bad_tickers"], r["days"]) == (1, 1, 1, 0, 1, 1, {"TSE": 3})
        adjcmp.run(now)
        s = adjcmp.snapshot()
        assert len(s["runs"]) == 1 and s["top"][0]["ticker"] == "9901.TW" and s["top"][0]["official"] == 0.0
    finally:
        with store._conn() as c:
            c.execute(q)
        store.set_meta(adjcmp.KEY, {})


def test_strategy_code_does_not_read_the_result():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for f in ("scanner.py", "signal_engine.py", "risk_manager.py", "data_fetcher.py", "backtester.py", "shadow.py", "challenger.py"):
        assert not re.search(r"adjcmp|adj_compare", open(os.path.join(root, f), encoding="utf-8").read()), f
