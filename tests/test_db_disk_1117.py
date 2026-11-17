"""2026-11-17 資料庫 1GB 爆滿停機事件的修正測試：小時 K 清理（白名單＋下限、不碰日線週線）、重複索引移除、磁碟用量健檢。"""
import uuid
from datetime import datetime, timedelta, timezone


def _bars(dates):
    return [{"date": d, "open": 1, "high": 1, "low": 1, "close": 1, "volume": 1} for d in dates]


def test_prune_ohlcv_hourly_only_old_hourly():
    from state_store import store
    t = "T" + uuid.uuid4().hex[:6]
    old = (datetime.now(timezone.utc) - timedelta(days=400)).date().isoformat()
    new = (datetime.now(timezone.utc) - timedelta(days=10)).date().isoformat()
    store.upsert_ohlcv_bars(t, "hourly", _bars([old + " 10:00", new + " 10:00"]))
    store.upsert_ohlcv_bars(t, "daily", _bars([old, new]))
    store.upsert_ohlcv_bars(t, "weekly", _bars([old, new]))
    n = store.prune_ohlcv_bars("hourly", 180)
    assert n >= 1
    left = {b.get("date", b.get("bar_date")) for b in store.get_cached_ohlcv_bars(t, "hourly", limit=10)}
    assert left == {new + " 10:00"}
    assert len(store.get_cached_ohlcv_bars(t, "daily", limit=10)) == 2      # 日線不清
    assert len(store.get_cached_ohlcv_bars(t, "weekly", limit=10)) == 2     # 週線不清


def test_prune_ohlcv_guards():
    from state_store import store
    assert store.prune_ohlcv_bars("daily", 9999) == 0        # 非白名單週期
    assert store.prune_ohlcv_bars("hourly", 30) == 0         # 短於下限


def test_duplicate_index_removed():
    from state_store import store, USE_PG
    with store._conn() as conn:
        if USE_PG:
            r = conn.execute("SELECT COUNT(*) AS n FROM pg_indexes WHERE indexname='idx_ohlcv_ticker_tf'").fetchone()["n"]
        else:
            r = conn.execute("SELECT COUNT(*) AS n FROM sqlite_master WHERE type='index' AND name='idx_ohlcv_ticker_tf'").fetchone()["n"]
    assert r == 0


def test_health_disk_usage_levels(monkeypatch):
    import health
    from state_store import store
    for size, want in ((1 * 1024 ** 3, "ok"), (int(3.6 * 1024 ** 3), "warn"), (int(4.6 * 1024 ** 3), "fail")):
        monkeypatch.setattr(store, "db_size_bytes", lambda s=size: s)
        monkeypatch.setenv("DB_DISK_GB", "5")
        items = {i["name"]: i for i in health.check_infra()}
        assert items["資料庫磁碟用量"]["status"] == want
    monkeypatch.setattr(store, "db_size_bytes", lambda: None)
    assert {i["name"]: i for i in health.check_infra()}["資料庫磁碟用量"]["status"] == "unknown"
