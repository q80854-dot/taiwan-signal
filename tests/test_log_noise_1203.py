"""2026-12-03（Render 日誌）：盤前指數只有昨收、沒有成交價時記 INFO，不洗 WARNING；連昨收都沒有才 WARNING。"""
import logging
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class _R:
    status_code = 200

    def __init__(self, j):
        self._j, self.text = j, str(j)

    def json(self):
        return self._j


def _levels(monkeypatch, payload, hhmm="08:00"):
    import data_fetcher as df
    from datetime import datetime as _dt, timedelta, timezone

    class _Fixed(_dt):
        @classmethod
        def now(cls, tz=None):
            h, m = map(int, hhmm.split(":"))
            return _dt(2026, 12, 3, h, m, tzinfo=timezone(timedelta(hours=8)))
    monkeypatch.setattr(df, "datetime", _Fixed)
    monkeypatch.setattr(df, "FUGLE_API_KEY", "dummy")
    monkeypatch.setattr(df.requests, "get", lambda *a, **k: _R(payload))
    got = []
    h = logging.Handler()
    h.emit = lambda r: got.append(r.levelno)
    df.logger.addHandler(h)
    old = df.logger.level
    df.logger.setLevel(logging.DEBUG)
    try:
        assert df._fetch_fugle_index("IX0001") is None
    finally:
        df.logger.removeHandler(h)
        df.logger.setLevel(old)
    return got


def test_preopen_index_without_trade_is_info(monkeypatch):
    assert _levels(monkeypatch, {"previousClose": 41540.04, "change": 0}) == [logging.INFO]


def test_index_without_any_price_is_warning(monkeypatch):
    assert _levels(monkeypatch, {"change": 0}) == [logging.WARNING]


def test_intraday_missing_price_still_warns(monkeypatch):
    assert _levels(monkeypatch, {"previousClose": 41540.04}, hhmm="10:00") == [logging.WARNING]


def test_negative_price_still_warns_even_preopen(monkeypatch):
    assert _levels(monkeypatch, {"previousClose": 23000, "closePrice": -1}) == [logging.WARNING]
