"""2026-12-04 Codex 抓資料審查 #3：K 線增量更新真的生效＋漂移防護不寫混合序列。"""
from datetime import datetime, timedelta, timezone

import pandas as pd

import data_fetcher as df
from state_store import store

_TK = "KLINEINC_TEST.TW"


def _days(n):
    """以台北今天往回 n 個平日（不含今天），由舊到新。"""
    d = (datetime.now(timezone.utc) + timedelta(hours=8)).date() - timedelta(days=1)
    out = []
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d -= timedelta(days=1)
    return list(reversed(out))


def _seed(close=100.0, n=30):
    with store._conn() as conn:
        conn.execute("DELETE FROM ohlcv_bars WHERE ticker=?", (_TK,))
    bars = [{"date": str(d), "open": close, "high": close + 1, "low": close - 1, "close": close, "volume": 1000,
             "is_final": 1, "session": "regular", "source": "yfinance", "source_time": "x"} for d in _days(n)]
    store.upsert_ohlcv_bars(_TK, "daily", bars)
    return [b["date"] for b in bars]


def _frame(dates, close):
    idx = pd.to_datetime(dates)
    return pd.DataFrame({"Open": close, "High": close + 1, "Low": close - 1, "Close": close, "Volume": 2_000_000.0}, index=idx)


def _setup(monkeypatch, responder):
    calls = []

    def fake(sym, **kw):
        calls.append(kw)
        return responder(kw)
    monkeypatch.setattr(df, "YFINANCE_OK", True)
    monkeypatch.setattr(df, "_yf_history", fake)
    monkeypatch.setattr(df, "_apply_official_bar", lambda t: None)
    return calls


def _closes():
    return [b["close"] for b in store.get_cached_ohlcv_bars(_TK, "daily", limit=60)]


def test_recent_cache_uses_incremental_not_full(monkeypatch):
    dates = _seed()
    calls = _setup(monkeypatch, lambda kw: _frame(dates[-6:], 100.0))
    try:
        df._fetch_ohlcv_incremental(_TK, "daily")
        assert len(calls) == 1 and "start" in calls[0] and "period" not in calls[0]   # 修正前這裡永遠是 period＝整段
    finally:
        with store._conn() as conn:
            conn.execute("DELETE FROM ohlcv_bars WHERE ticker=?", (_TK,))


def test_drift_triggers_full_redownload(monkeypatch):
    dates = _seed(close=100.0)
    calls = _setup(monkeypatch, lambda kw: _frame(dates[-6:], 95.0) if "start" in kw else _frame(dates, 95.0))
    try:
        df._fetch_ohlcv_incremental(_TK, "daily")
        assert [("start" in c) for c in calls] == [True, False]                     # 先增量、偵測漂移後整段
        assert set(_closes()) == {95.0}                                              # 整段換成新還原基準，沒有混合
    finally:
        with store._conn() as conn:
            conn.execute("DELETE FROM ohlcv_bars WHERE ticker=?", (_TK,))


def test_drift_with_failed_full_writes_nothing(monkeypatch):
    dates = _seed(close=100.0)
    _setup(monkeypatch, lambda kw: _frame(dates[-6:], 95.0) if "start" in kw else None)
    before = dict(df._OHLCV_MODE)
    try:
        df._fetch_ohlcv_incremental(_TK, "daily")
        assert set(_closes()) == {100.0}                                             # 不把新基準尾段接在舊歷史後面
        assert df._OHLCV_MODE["skip"] == before["skip"] + 1
    finally:
        with store._conn() as conn:
            conn.execute("DELETE FROM ohlcv_bars WHERE ticker=?", (_TK,))


def test_overlap_missing_falls_back_to_full(monkeypatch):
    dates = _seed(close=100.0)
    calls = _setup(monkeypatch, lambda kw: _frame(dates[-1:], 100.0) if "start" in kw else _frame(dates, 100.0))
    try:
        df._fetch_ohlcv_incremental(_TK, "daily")
        assert [("start" in c) for c in calls] == [True, False]                     # 無法驗證就照舊整段重抓
    finally:
        with store._conn() as conn:
            conn.execute("DELETE FROM ohlcv_bars WHERE ticker=?", (_TK,))


def test_long_gap_still_full(monkeypatch):
    with store._conn() as conn:
        conn.execute("DELETE FROM ohlcv_bars WHERE ticker=?", (_TK,))
    old = [{"date": "2025-01-0%d" % i, "open": 1, "high": 1, "low": 1, "close": 1, "volume": 1} for i in range(2, 7)]
    store.upsert_ohlcv_bars(_TK, "daily", old)
    calls = _setup(monkeypatch, lambda kw: None)
    try:
        df._fetch_ohlcv_incremental(_TK, "daily")
        assert "period" in calls[0]
    finally:
        with store._conn() as conn:
            conn.execute("DELETE FROM ohlcv_bars WHERE ticker=?", (_TK,))
