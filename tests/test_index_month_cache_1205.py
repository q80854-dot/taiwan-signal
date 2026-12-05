"""2026-12-05：加權指數走勢已結束月份逐月快取，快取過期後只重抓本月（原本逐月抓 14 個月，正式站 7～13 秒）。"""
from _appsrc import app_source  # app.py＋scheduled_jobs.py（2026-12-05 拆分後兩檔合讀）
import data_fetcher as df


def _pin_date(monkeypatch, y, mo, d):
    from datetime import datetime as _dt

    class FakeDT(_dt):
        @classmethod
        def now(cls, tz=None):
            return _dt(y, mo, d, 2, 0, tzinfo=df.timezone.utc)

    monkeypatch.setattr(df, "datetime", FakeDT)


def _setup(monkeypatch, months, pin=True):
    if pin:                                         # 固定在月中：每月 1 日刻意不存上個月，測試不受執行日期影響
        _pin_date(monkeypatch, 2026, 12, 15)
    monkeypatch.setattr(df.time, "sleep", lambda *_: None)
    yms = df._index_recent_yms(months)
    full = {ym: {f"{ym[:4]}-{ym[4:]}-{dd:02d}": (1.0, 2.0, 0.5, 1.5 + dd) for dd in (10, 11)} for ym in yms}
    calls = {"full": 0, "month": []}

    def daily(m, pause=0):
        calls["full"] += 1
        return [(d, *v) for ym in df._index_recent_yms(m) for d, v in full[ym].items()]

    def month(ym):
        calls["month"].append(ym)
        return dict(full[ym])

    monkeypatch.setattr(df, "_twse_index_daily_ohlc", daily)
    monkeypatch.setattr(df, "_twse_index_month", month)
    return yms, full, calls


def test_second_build_fetches_only_current_month(monkeypatch):
    yms, full, calls = _setup(monkeypatch, 14)
    [df._cache.pop(k, None) for k in list(df._cache) if str(k).startswith("twse_index_ohlc_14_")]
    first = df.twse_index_history(14)
    assert calls["full"] == 1 and len(first) == 28
    [df._cache.pop(k, None) for k in list(df._cache) if str(k).startswith("twse_index_ohlc_14_")]                    # 30 分鐘總快取過期
    full[yms[0]][f"{yms[0][:4]}-{yms[0][4:]}-12"] = (1.0, 2.0, 0.5, 9.9)   # 本月多了一天
    second = df.twse_index_history(14)
    assert calls["full"] == 1 and calls["month"] == [yms[0]]     # 只重抓本月
    assert len(second) == 29 and second[-1][4] == 9.9
    assert [p[0] for p in second] == sorted(p[0] for p in second)
    assert second[:28] == first[:28] or set(first) <= set(second)


def test_other_bucket_reuses_month_cache(monkeypatch):
    yms, full, calls = _setup(monkeypatch, 24)
    [df._cache.pop(k, None) for k in list(df._cache) if str(k).startswith("twse_index_ohlc_6_")]
    [df._cache.pop(k, None) for k in list(df._cache) if str(k).startswith("twse_index_ohlc_12_")]
    df.twse_index_history(12)
    assert calls["full"] == 1
    df.twse_index_history(6)                                       # 6 個月的過去月份都在 12 個月抓過
    assert calls["full"] == 1 and calls["month"] == [yms[0]]


def test_missing_month_is_not_cached(monkeypatch):
    yms, full, calls = _setup(monkeypatch, 3)
    gone = yms[1]
    monkeypatch.setattr(df, "_twse_index_daily_ohlc",
                        lambda m, pause=0: [(d, *v) for ym in df._index_recent_yms(m) if ym != gone for d, v in full[ym].items()])
    monkeypatch.setattr(df, "_twse_index_month", lambda ym: {} if ym == gone else dict(full[ym]))
    [df._cache.pop(k, None) for k in list(df._cache) if str(k).startswith("twse_index_ohlc_3_")]
    df.twse_index_history(3)
    assert gone in df.INDEX_HISTORY_MISSING[3]
    assert df._cache_get(f"twse_idx_m_{gone}", df._INDEX_MONTH_TTL) is None
    assert df._cache_get(f"twse_idx_m_{yms[2]}", df._INDEX_MONTH_TTL)
    assert df._cache_get(f"twse_idx_m_{yms[0]}", df._INDEX_MONTH_TTL) is None   # 本月不進逐月快取


def test_offhours_watch_warm_skips_market_hours_and_is_scheduled(monkeypatch):
    import pathlib
    from datetime import datetime
    import app as app_module
    import scheduled_jobs
    import members
    import realtime
    calls = []
    monkeypatch.setattr(members, "warm_watch_ohlcv", lambda n, refresh_older_than=0: calls.append((n, refresh_older_than)) or 0)

    class FakeDT(datetime):
        cur = None

        @classmethod
        def now(cls, tz=None):
            return cls.cur

    monkeypatch.setattr(scheduled_jobs, "datetime", FakeDT)
    monkeypatch.setattr(realtime, "market_open", lambda dt=None: True)               # 盤中：交給 positions_warm
    FakeDT.cur = datetime(2026, 12, 7, 10, 5, tzinfo=app_module.TZ_TAIPEI)
    app_module.job_watch_ohlcv_warm_offhours()
    assert calls == []
    monkeypatch.setattr(realtime, "market_open", lambda dt=None: False)
    import scanner as _sc
    import data_fetcher
    monkeypatch.setattr(type(_sc.scanner), "is_scanning", property(lambda self: False))
    monkeypatch.setattr(data_fetcher, "get_market_session", lambda *a, **k: {"session": "closed"})
    FakeDT.cur = datetime(2026, 12, 7, 16, 45, tzinfo=app_module.TZ_TAIPEI)          # 16:30 掃描後 15 分鐘起才跑
    app_module.job_watch_ohlcv_warm_offhours()
    FakeDT.cur = datetime(2026, 12, 7, 16, 35, tzinfo=app_module.TZ_TAIPEI)          # 掃描剛開始：不跑
    app_module.job_watch_ohlcv_warm_offhours()
    FakeDT.cur = datetime(2026, 12, 7, 10, 5, tzinfo=app_module.TZ_TAIPEI)           # 平日休市日白天
    app_module.job_watch_ohlcv_warm_offhours()
    assert calls == [(80, 1800), (80, 1800)]
    monkeypatch.setattr(data_fetcher, "get_market_session", lambda *a, **k: {"session": "weekend"})
    FakeDT.cur = datetime(2026, 12, 6, 15, 5, tzinfo=app_module.TZ_TAIPEI)           # 週日：只補過期的，不提前換新
    app_module.job_watch_ohlcv_warm_offhours()
    assert calls[-1] == (80, 0)
    monkeypatch.setattr(type(_sc.scanner), "is_scanning", property(lambda self: True))
    n = len(calls)
    FakeDT.cur = datetime(2026, 12, 7, 17, 5, tzinfo=app_module.TZ_TAIPEI)           # 掃描進行中：不跑
    app_module.job_watch_ohlcv_warm_offhours()
    assert len(calls) == n
    src = app_source()
    assert 'id="watch_ohlcv_warm"' in src and 'minute="5,25,45"' in src
    i = src.index("_MISSED_QUIET = {")
    assert '"watch_ohlcv_warm"' in src[i:i + 400]


def test_previous_month_not_cached_on_first_day(monkeypatch):
    """每月 1 日：上個月剛結束，官方最後一天可能還沒進來，不存逐月快取（2 日起才存）。"""
    from datetime import datetime as _dt

    class FakeDT(_dt):
        cur = None

        @classmethod
        def now(cls, tz=None):
            return cls.cur

    for day, cached in ((1, False), (2, True)):
        for k in [k for k in list(df._cache) if str(k).startswith(("twse_idx_m_", "twse_index_ohlc_3_"))]:
            df._cache.pop(k, None)
        FakeDT.cur = _dt(2026, 12, day, 1, 0, tzinfo=df.timezone.utc)
        monkeypatch.setattr(df, "datetime", FakeDT)
        _setup(monkeypatch, 3, pin=False)               # 以假日期產生各月資料
        df.twse_index_history(3)
        y = df._index_recent_yms(3)
        assert bool(df._cache_get(f"twse_idx_m_{y[1]}", df._INDEX_MONTH_TTL)) is cached
        assert df._cache_get(f"twse_idx_m_{y[2]}", df._INDEX_MONTH_TTL)        # 更早的月份照存


def test_whole_series_cache_key_includes_current_month():
    import inspect
    src = inspect.getsource(df.twse_index_history)
    assert 'twse_index_ohlc_{months}_{_index_recent_yms(1)[0]}' in src


def test_month_cache_survives_scan_cache_clear():
    df._cache_set("twse_idx_m_190001", {"1900-01-02": (1, 1, 1, 1)})
    df._cache_set("ohlcv_X.TW_daily", {"closes": [1]})
    df._cache_clear_all()
    assert df._cache_get("twse_idx_m_190001", 60) and df._cache_get("ohlcv_X.TW_daily", 60) is None
    df._cache.pop("twse_idx_m_190001", None)


def test_warm_refreshes_entries_older_than_threshold(monkeypatch):
    import time
    import members as m
    m.ensure_tables()
    with m._store()._conn() as conn:
        conn.execute("INSERT INTO member_watch (sub, grp, code, name, market, added_at) VALUES (?, ?, ?, ?, ?, ?)",
                     ("zz", "預設", "9901", "x", "TWSE", "2026-12-05T00:00:00"))
        conn.execute("INSERT INTO member_watch (sub, grp, code, name, market, added_at) VALUES (?, ?, ?, ?, ?, ?)",
                     ("zz", "預設", "9902", "y", "OTC", "2026-12-05T00:00:00"))
    try:
        df._cache["ohlcv_9901.TW_daily"] = {"data": {"closes": [1]}, "ts": time.time() - 2000}
        df._cache["ohlcv_9902.TWO_daily"] = {"data": {"closes": [1]}, "ts": time.time() - 100}
        monkeypatch.setattr(m, "_attach_card_metrics", lambda rows: None)
        fetched = []
        monkeypatch.setattr(df, "_fetch_ohlcv_incremental",
                            lambda t, tf: fetched.append(t) or {"closes": [2]})
        m.warm_watch_ohlcv(80, refresh_older_than=1800)
        assert "9901.TW" in fetched and "9902.TWO" not in fetched                                     # 放超過 30 分鐘 → 重抓後直接替換
        assert df._cache["ohlcv_9901.TW_daily"]["data"] == {"closes": [2]}
        assert df._cache["ohlcv_9902.TWO_daily"]["data"] == {"closes": [1]}   # 還新 → 不動
        df._cache["ohlcv_9901.TW_daily"] = {"data": {"closes": [1]}, "ts": time.time() - 2000}
        monkeypatch.setattr(df, "_fetch_ohlcv_incremental", lambda t, tf: None)
        m.warm_watch_ohlcv(80, refresh_older_than=1800)
        assert df._cache["ohlcv_9901.TW_daily"]["data"] == {"closes": [1]}   # 抓不到 → 保留原本仍有效的快取
    finally:
        df._cache.pop("ohlcv_9902.TWO_daily", None)
        df._cache.pop("ohlcv_9901.TW_daily", None)
        with m._store()._conn() as conn:
            conn.execute("DELETE FROM member_watch WHERE sub = ?", ("zz",))
