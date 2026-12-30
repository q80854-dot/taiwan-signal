"""12/30：每小時健檢不再整表統計 K 線表；會員表補欄位不在資料庫日誌留假錯誤。"""
import re

import state_store


class _Conn:
    def __init__(self, log, row):
        self.log, self.row = log, row

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, params=()):
        self.log.append(" ".join(sql.split()))
        return self

    def fetchone(self):
        return self.row


def test_postgres_stats_do_not_scan_the_whole_table(monkeypatch):
    log = []
    s = state_store.store
    monkeypatch.setattr(state_store, "USE_PG", True)
    monkeypatch.setattr(s, "_conn", lambda *a, **k: _Conn(log, {"tickers": 2300, "bars": 5, "last_updated": "2026-12-30 14:00:00"}))
    r = s.get_ohlcv_cache_stats()
    assert r["approx"] is True and r["tickers"] == 2300 and len(log) == 1
    assert "COUNT(*)" not in log[0] and "COUNT(DISTINCT" not in log[0]
    assert len(re.findall(r"LIMIT 1", log[0])) == 3 and "reltuples" in log[0]


def test_sqlite_stats_stay_exact():
    s = state_store.store
    if state_store.USE_PG:
        return
    r = s.get_ohlcv_cache_stats()
    assert set(r) == {"tickers", "bars", "last_updated"}


def test_health_card_marks_the_estimate(monkeypatch):
    import health
    src = open(health.__file__, encoding="utf-8").read()
    assert "'約 ' if cs.get('approx') else ''" in src
