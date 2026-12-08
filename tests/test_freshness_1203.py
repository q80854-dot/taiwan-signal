"""2026-12-03 使用者：「要确保资料准确度以及它的更新的速度，要确保资料在发布之后都要去抓取，然后并更新我们的旧资料。」
只改個股頁／搜尋等「顯示用」資料的時效；掃描評分用的資料表（融資融券掃描表、估值、月營收、季報）不動（需使用者核准）。"""
import time
from datetime import datetime, timedelta, timezone

import company_info
import finmind_data
import fundamentals
import stock_universe as su


class _Resp:
    def __init__(self, ok=True, status=200, content=b""):
        self.ok, self.status_code, self.content = ok, status, content


def test_tdcc_http_error_keeps_old_data(monkeypatch):
    old = {"date": "20261127", "map": {"2330": {"big": 86.85, "small": 6.39, "k1000": 84.09, "holders": 1}}}
    monkeypatch.setitem(company_info._cache, "tdcc", {"at": 0, "data": old, "fetched_at": 1})
    monkeypatch.setattr(company_info.requests, "get", lambda *a, **k: _Resp(ok=False, status=503))
    d = company_info._cached("tdcc", company_info._build_dispersion_map)
    assert d["date"] == "20261127" and d["map"]["2330"]["big"] == 86.85      # 不被空表洗掉


def test_tdcc_unrecognised_csv_is_failure(monkeypatch):
    monkeypatch.setattr(company_info.requests, "get", lambda *a, **k: _Resp(content="x,y\n1,2\n".encode()))
    try:
        company_info._build_dispersion_map()
        raise AssertionError("應視為失敗")
    except RuntimeError:
        pass


def test_tdcc_ttl_short_when_new_week_due(monkeypatch):
    now = datetime.now(timezone(timedelta(hours=8)))
    back = (now.weekday() - 4) % 7
    if back == 0 and now.hour < 20:
        back = 7
    latest_fri = now.date() - timedelta(days=back)
    cur = {"data": {"date": latest_fri.strftime("%Y%m%d"), "map": {"x": {}}}}
    old = {"data": {"date": (latest_fri - timedelta(days=7)).strftime("%Y%m%d"), "map": {"x": {}}}}
    assert company_info._ttl_of("tdcc", cur) == company_info._TTL
    assert company_info._ttl_of("tdcc", old) == 3600
    assert company_info._ttl_of("board", old) == company_info._TTL           # 其他資料不受影響


def test_finmind_publish_window_ttl(monkeypatch):
    class _D(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 11, 5, 10, 0, tzinfo=tz)
    monkeypatch.setattr(finmind_data, "datetime", _D)
    assert finmind_data._publish_ttl("TaiwanStockMonthRevenue", 2 * 86400) == 3600
    assert finmind_data._publish_ttl("TaiwanStockFinancialStatements", 3 * 86400) == 6 * 3600
    assert finmind_data._publish_ttl("TaiwanStockDividend", 7 * 86400) == 86400
    assert finmind_data._publish_ttl("TaiwanStockPrice", 900) == 900

    class _D2(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 20, 10, 0, tzinfo=tz)
    monkeypatch.setattr(finmind_data, "datetime", _D2)
    assert finmind_data._publish_ttl("TaiwanStockMonthRevenue", 2 * 86400) == 2 * 86400
    assert finmind_data._publish_ttl("TaiwanStockFinancialStatements", 3 * 86400) == 3 * 86400


def test_finmind_cache_key_alignment_unchanged(monkeypatch):
    """縮短 TTL 後，快取鍵仍依原本的長 TTL 對齊月初（額度用完時才找得到前一天存的資料）。"""
    seen = {}
    monkeypatch.setattr(finmind_data, "_persist_load", lambda key: seen.setdefault("key", key) and None)
    monkeypatch.setattr(finmind_data, "_cache", {})
    monkeypatch.setattr(finmind_data, "_load_block_once", lambda: None)
    monkeypatch.setattr(finmind_data, "_blocked_until", time.time() + 999, raising=False)
    finmind_data.fm_get("TaiwanStockMonthRevenue", "2330", "2025-06-17")
    assert seen["key"][2] == "2025-06-01"


def test_display_and_scan_margin_ttl_short():
    """顯示用 30 分鐘；掃描用 2026-12-03 DATA-1203-SCANFRESH（使用者核准）也改 30 分鐘。"""
    assert fundamentals._TTL_OVERRIDE["margin_short_map_disp"] == 1800
    assert fundamentals._TTL_OVERRIDE["margin_short_map"] == 1800
    assert fundamentals._TTL_OVERRIDE["margin_short_map_otc3"] == 1800


def _e(code, mk, close, qd):
    return {"code": code, "market": mk, "close": close, "quote_date": qd, "ticker": f"{code}.{'TW' if mk == 'TSE' else 'TWO'}"}


def test_listing_master_partial_keeps_failed_market(monkeypatch):
    old = {"2330.TW": _e("2330", "TSE", 100.0, "2026-12-02"), "6488.TWO": _e("6488", "OTC", 50.0, "2026-12-02")}
    new = {"2330.TW": _e("2330", "TSE", 101.0, "2026-12-03"), "6488.TWO": _e("6488", "OTC", None, None)}

    def fake_fetch():
        su._master["ok_markets"] = {"TSE"}
        return dict(new)
    monkeypatch.setattr(su, "_master_fetch", fake_fetch)
    monkeypatch.setattr(su, "_master", {"at": 0.0, "map": dict(old), "loaded": True, "building": False, "qd": "2026-12-02"})
    import state_store
    monkeypatch.setattr(state_store.store, "set_meta", lambda *a, **k: None)
    m = su.listing_master()
    assert m["2330.TW"]["close"] == 101.0 and m["6488.TWO"]["close"] == 50.0     # 上櫃沿用舊價格，不變成空白
    assert time.time() - su._master["at"] > su._MASTER_TTL - 700                  # 10 分鐘後再試


def test_listing_master_refreshes_after_close(monkeypatch):
    class _D(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 3, 16, 0, tzinfo=tz)     # 週四 16:00
    monkeypatch.setattr(su, "datetime", _D)
    monkeypatch.setitem(su._master, "qd", "2026-12-02")
    assert su._master_ttl({}) == 1800
    monkeypatch.setitem(su._master, "qd", "2026-12-03")
    assert su._master_ttl({}) == su._MASTER_TTL


def test_analyst_failure_retries_soon(monkeypatch):
    import data_fetcher as df
    monkeypatch.setattr(df, "_ANALYST_CACHE", {})
    monkeypatch.setattr(df, "_ANALYST_RL", {"until": 0.0, "n": 0})   # 12/08：別的測試可能留下 Yahoo 限流退避狀態
    import yfinance
    monkeypatch.setattr(yfinance, "Ticker", lambda s: (_ for _ in ()).throw(RuntimeError("net")))
    assert df.fetch_analyst_consensus("2330.TW") is None
    ts, data = df._ANALYST_CACHE["2330.TW"]
    assert data is None and time.time() - ts > df._ANALYST_TTL - 700


def test_analyst_rate_limit_backs_off_globally(monkeypatch):
    """12/08 正式站：Yahoo 整天回 YFRateLimitError（每 20 分鐘一筆）→ 全域退避、逐次加倍，成功後歸零。"""
    import data_fetcher as df
    import yfinance
    monkeypatch.setattr(df, "_ANALYST_CACHE", {})
    monkeypatch.setattr(df, "_ANALYST_RL", {"until": 0.0, "n": 0})
    calls = {"n": 0}

    class YFRateLimitError(Exception):
        pass

    def boom(s):
        calls["n"] += 1
        raise YFRateLimitError("Too Many Requests. Rate limited. Try after a while.")
    monkeypatch.setattr(yfinance, "Ticker", boom)
    assert df.fetch_analyst_consensus("2330.TW") is None
    w1 = df._ANALYST_RL["until"] - time.time()
    assert 590 < w1 <= 600 and calls["n"] == 1
    assert df.fetch_analyst_consensus("2317.TW") is None and calls["n"] == 1     # 退避中：別的代號也不送
    df._ANALYST_RL["until"] = 0
    df._ANALYST_CACHE.clear()
    df.fetch_analyst_consensus("2330.TW")
    assert 1190 < df._ANALYST_RL["until"] - time.time() <= 1200                  # 第二次：加倍
    df._ANALYST_RL.update(until=0, n=99)
    df._ANALYST_CACHE.clear()
    df.fetch_analyst_consensus("2330.TW")
    assert df._ANALYST_RL["until"] - time.time() <= df._ANALYST_RL_MAX           # 上限 6 小時

    class _T:
        def get_info(self):
            return {"symbol": "2330.TW", "numberOfAnalystOpinions": 5, "targetMeanPrice": 1200}
    monkeypatch.setattr(yfinance, "Ticker", lambda s: _T())
    df._ANALYST_RL["until"] = 0
    df._ANALYST_CACHE.clear()
    assert df.fetch_analyst_consensus("2330.TW")["target_mean"] == 1200 and df._ANALYST_RL["n"] == 0


def test_analyst_empty_info_is_failure_not_no_coverage(monkeypatch):
    """12/08 依賴升級：yfinance 1.x 被 Yahoo 拒絕時回空 dict 不拋例外；不可當「無分析師覆蓋」快取 6 小時。"""
    import data_fetcher as df
    import yfinance
    monkeypatch.setattr(df, "_ANALYST_CACHE", {})
    monkeypatch.setattr(df, "_ANALYST_RL", {"until": 0.0, "n": 0})

    class T:
        def __init__(self, s):
            pass

        def get_info(self):
            return {}
    monkeypatch.setattr(yfinance, "Ticker", T)
    assert df.fetch_analyst_consensus("2330.TW") is None
    ts, data = df._ANALYST_CACHE["2330.TW"]
    assert data is None and time.time() - ts > df._ANALYST_TTL - 700     # 10 分鐘後重試，不是 6 小時


def test_analyst_rejected_partial_info_backs_off(monkeypatch):
    """12/09 正式站實測：yfinance 1.8 被拒絕（crumb 429→401）回 {'trailingPegRatio': None}，非空但沒有 symbol。
    要當成限流走全域退避、10 分鐘後重試；不可記成「無分析師覆蓋」快取 6 小時。有 symbol 的正常無覆蓋才快取。"""
    import data_fetcher as df
    import yfinance
    monkeypatch.setattr(df, "_ANALYST_CACHE", {})
    monkeypatch.setattr(df, "_ANALYST_RL", {"until": 0.0, "n": 0})
    calls = {"n": 0}

    def mk(info):
        class T:
            def __init__(self, s):
                calls["n"] += 1

            def get_info(self):
                return dict(info)
        return T

    monkeypatch.setattr(yfinance, "Ticker", mk({"trailingPegRatio": None}))
    assert df.fetch_analyst_consensus("2330.TW") is None
    ts, data = df._ANALYST_CACHE["2330.TW"]
    assert data is None and time.time() - ts > df._ANALYST_TTL - 700       # 10 分鐘後重試
    assert 590 < df._ANALYST_RL["until"] - time.time() <= 600 and df._ANALYST_RL["n"] == 1
    assert df.fetch_analyst_consensus("2317.TW") is None and calls["n"] == 1  # 退避中不再送

    # 真的沒有分析師覆蓋（有 symbol、分析師 < 3）：照舊快取 6 小時，退避歸零
    df._ANALYST_RL["until"] = 0
    monkeypatch.setattr(yfinance, "Ticker", mk({"symbol": "1234.TW", "numberOfAnalystOpinions": 1}))
    assert df.fetch_analyst_consensus("1234.TW") is None
    ts2, _ = df._ANALYST_CACHE["1234.TW"]
    assert time.time() - ts2 < 5 and df._ANALYST_RL["n"] == 0
