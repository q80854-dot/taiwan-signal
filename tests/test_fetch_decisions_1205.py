"""2026-12-05 站主核准「依建議進行」的三項抓資料修正（Codex 抓資料稽核 #1、#7、#9）：
#1 產業分類上市、上櫃各自抓，失敗市場沿用上一份官方分類（不把整個市場標成「其他」）；
#7 FinMind 回 HTTP 200 但不是合法資料表（維護頁）時，所有呼叫都當失敗、不蓋掉上一份成功的表；
#9 大盤融資證交所回了 JSON 但最近 4 個平日都解析不到時，也走 FinMind 備援。"""
import time

import pytest

import stock_universe as su


class _R:
    def __init__(self, status, j=None, exc=None):
        self.status_code, self._j, self._exc, self.text = status, j, exc, ""

    def json(self):
        if self._exc:
            raise self._exc
        return self._j


def _sector_get(tse_ok, otc_ok):
    def get(url, **k):
        if url == su.TWSE_INFO_URL:
            return _R(200, [{"公司代號": "2330", "產業別": "24"}]) if tse_ok else _R(503, None)
        if url == su.TPEX_INFO_URL:
            return _R(200, [{"SecuritiesCompanyCode": "6488", "SecuritiesIndustryCode": "24"}]) if otc_ok else _R(500, None)
        raise AssertionError(url)
    return get


def test_sector_tse_failure_still_fetches_otc(monkeypatch):
    monkeypatch.setattr(su.requests, "get", _sector_get(False, True))
    m = su._fetch_sector_info()
    assert m.get("6488") and "2330" not in m            # 原本上市失敗直接 return {}，上櫃也沒抓
    assert su._SECTOR_FAILED == {"TSE"}
    monkeypatch.setattr(su.requests, "get", _sector_get(True, True))
    su._fetch_sector_info()
    assert su._SECTOR_FAILED == set()
    monkeypatch.setattr(su.requests, "get", _sector_get(True, False))
    su._fetch_sector_info()
    assert su._SECTOR_FAILED == {"OTC"}


def test_failed_market_keeps_previous_official_sector(monkeypatch):
    prev = {"stocks": [], "sector_map": {"2330": "半導體業", "6488": "舊分類", "9999": "電子零組件業"}}
    monkeypatch.setattr(su, "_raw_mem_cache", prev, raising=False)
    monkeypatch.setattr(su, "_read_raw_from_disk", lambda: None)     # 不讀本機硬碟／資料庫的真實快取
    monkeypatch.setattr(su, "_load_raw_from_db", lambda: None)
    stocks = [{"code": "2330", "market": "TSE"}, {"code": "6488", "market": "OTC"}, {"code": "1101", "market": "TSE"}]
    m = {"6488": "半導體業"}                                # 上櫃成功（新資料），上市失敗
    used = su._fill_failed_sectors(m, stocks, {"TSE"})
    assert used == ["TSE"]
    assert m["2330"] == "半導體業"                         # 失敗市場補回上一份
    assert m["6488"] == "半導體業"                         # 成功市場用新資料，不被舊的蓋掉
    assert "1101" not in m and "9999" not in m             # 舊資料沒有的、不在本次清單的都不補
    assert su._fill_failed_sectors({}, stocks, set()) == []


def test_download_marks_sector_fallback(monkeypatch, tmp_path):
    monkeypatch.setattr(su, "RAW_CACHE_PATH", str(tmp_path / "raw.json"))
    monkeypatch.setattr(su, "_read_raw_from_disk", lambda: None)      # 不受別的測試留在硬碟／資料庫的已存清單影響（12/06 執行順序造成的失敗）
    monkeypatch.setattr(su, "_load_raw_from_db", lambda: None)
    prev = {"stocks": [], "sector_map": {"2330": "半導體業"}}
    monkeypatch.setattr(su, "_raw_mem_cache", prev, raising=False)
    monkeypatch.setattr(su, "_raw_mem_cache_at", 0, raising=False)
    tse = {"code": "2330", "ticker": "2330.TW", "name": "台積電", "market": "TSE", "close": 1000.0,
           "volume_lots": 100, "is_etf": False, "quote_date": "2026-12-04"}
    monkeypatch.setattr(su, "_fetch_twse_list", lambda: [tse])
    monkeypatch.setattr(su, "_fetch_tpex_list", lambda: [])
    monkeypatch.setattr(su, "_save_raw_to_db", lambda payload: None)
    monkeypatch.setattr(su, "_alert_market_fetch_fail", lambda m, n: None)
    monkeypatch.setattr(su.requests, "get", _sector_get(False, False))
    raw = su._get_raw_universe(force_refresh=True)
    assert raw["sector_map"].get("2330") == "半導體業" and raw["sector_fallback"] == ["TSE"]


def test_finmind_maintenance_page_does_not_replace_cached_table(monkeypatch):
    import finmind_data as fd
    key = ("TaiwanStockPrice", "2330", "2026-12-01", None)
    monkeypatch.setattr(fd, "_cache", {key: {"rows": [{"date": "2026-12-01", "close": 1000}], "ts": 0}})
    monkeypatch.setattr(fd, "_persist_load", lambda k: None)
    saved = []
    monkeypatch.setattr(fd, "_persist_save", lambda *a: saved.append(a))
    monkeypatch.setattr(fd, "_calls_persist", lambda: None)
    monkeypatch.setattr(fd, "_stable_start", lambda s, t: s)
    monkeypatch.setattr(fd, "_publish_ttl", lambda d, t: 60)
    monkeypatch.setattr(fd, "_blocked_until", 0)
    monkeypatch.setattr(fd, "budget_left", lambda: 100)
    monkeypatch.setattr(fd, "_left_locked", lambda: 100)
    monkeypatch.setattr(fd, "TOKEN", "")

    class _H:
        status_code = 200

        def json(self):
            raise ValueError("not json")
    monkeypatch.setattr(fd.requests, "get", lambda *a, **k: _H())
    res = fd.fm_get("TaiwanStockPrice", "2330", "2026-12-01")        # 非研究呼叫（選股掃描走這條）
    assert res["stale"] is True and res["rows"] == [{"date": "2026-12-01", "close": 1000}]
    assert "格式不符" in res["error"] and not saved
    assert fd._cache[key]["rows"] == [{"date": "2026-12-01", "close": 1000}]

    class _Empty:
        status_code = 200

        def json(self):
            return {"status": 200, "msg": "success", "data": []}
    monkeypatch.setattr(fd.requests, "get", lambda *a, **k: _Empty())
    res = fd.fm_get("TaiwanStockPrice", "2330", "2026-12-01")        # 合法的空清單照舊算成功
    assert res["ok"] is True and res["stale"] is False and res["rows"] == []


def test_margin_parse_failure_uses_finmind(monkeypatch):
    import data_fetcher as df
    monkeypatch.setattr(df, "_cache_get", lambda *a, **k: None)
    monkeypatch.setattr(df, "_cache_set", lambda k, v: v)
    monkeypatch.setattr(df, "_cache_clear", lambda k: None)
    monkeypatch.setattr(df.twse_http, "get", lambda *a, **k: _R(200, {"stat": "OK", "tables": [{"title": "x"}]}))
    monkeypatch.setattr(df, "_parse_margin_balance_response", lambda d: None)
    called = []
    monkeypatch.setattr(df, "_margin_from_finmind", lambda days: called.append(days) or (1000, 1010, days[0]))
    out = df.fetch_margin_change()
    assert called and out["source"] == "finmind" and out["balance"] == 1010 and out["chg_pct"] == 1.0
    # FinMind 也沒有 → 回缺值（不補 0）
    monkeypatch.setattr(df, "_margin_from_finmind", lambda days: None)
    out = df.fetch_margin_change()
    assert out.get("chg_pct") is None and out.get("source") != "finmind"


def test_otc_partial_parse_error_marks_failed_and_fills_rest(monkeypatch):
    rows = [{"SecuritiesCompanyCode": "6488", "SecuritiesIndustryCode": "24"}, None]   # 第二列壞掉

    def get(url, **k):
        if url == su.TWSE_INFO_URL:
            return _R(200, [{"公司代號": "2330", "產業別": "24"}])
        return _R(200, rows)
    monkeypatch.setattr(su.requests, "get", get)
    m = su._fetch_sector_info()
    assert m.get("6488") == "半導體業" and "OTC" in su._SECTOR_FAILED   # 已取得的照用、仍標失敗


def test_fallback_searches_all_sources_per_code(monkeypatch):
    monkeypatch.setattr(su, "_raw_mem_cache", {"sector_map": {"2330": "半導體業"}}, raising=False)   # 記憶體只有上市
    monkeypatch.setattr(su, "_read_raw_from_disk", lambda: None)
    monkeypatch.setattr(su, "_load_raw_from_db", lambda: {"sector_map": {"6488": "半導體業"}})     # 資料庫有上櫃
    m = {}
    used = su._fill_failed_sectors(m, [{"code": "2330", "market": "TSE"}, {"code": "6488", "market": "OTC"}], {"TSE", "OTC"})
    assert m == {"2330": "半導體業", "6488": "半導體業"} and used == ["OTC", "TSE"]


def test_finmind_json_denial_still_goes_through_denial_flow(monkeypatch):
    """HTTP 200 但 JSON status 402（額度）不是「格式不符」，要照原本的拒絕流程走，也不寫進資料快取。"""
    import finmind_data as fd
    monkeypatch.setattr(fd, "_cache", {})
    monkeypatch.setattr(fd, "_persist_load", lambda k: None)
    saved = []
    monkeypatch.setattr(fd, "_persist_save", lambda *a: saved.append(a))
    monkeypatch.setattr(fd, "_calls_persist", lambda: None)
    monkeypatch.setattr(fd, "_stable_start", lambda s, t: s)
    monkeypatch.setattr(fd, "_publish_ttl", lambda d, t: 60)
    monkeypatch.setattr(fd, "_blocked_until", 0)
    monkeypatch.setattr(fd, "budget_left", lambda: 100)
    monkeypatch.setattr(fd, "_left_locked", lambda: 100)
    monkeypatch.setattr(fd, "TOKEN", "")
    monkeypatch.setattr(fd, "_pset", lambda *a, **k: None, raising=False)

    class _D:
        status_code = 200

        def json(self):
            return {"status": 402, "msg": "Requests reach the upper limit."}
    monkeypatch.setattr(fd.requests, "get", lambda *a, **k: _D())
    res = fd.fm_get("TaiwanStockPrice", "2330", "2026-12-01")
    assert res["ok"] is False and "格式不符" not in str(res["error"]) and not saved


def test_margin_holiday_no_data_does_not_hit_finmind(monkeypatch):
    import data_fetcher as df
    monkeypatch.setattr(df, "_cache_get", lambda *a, **k: None)
    monkeypatch.setattr(df, "_cache_set", lambda k, v: v)
    monkeypatch.setattr(df.twse_http, "get", lambda *a, **k: _R(200, {"stat": "很抱歉，沒有符合條件的資料!"}))
    called = []
    monkeypatch.setattr(df, "_margin_from_finmind", lambda days: called.append(1))
    out = df.fetch_margin_change()
    assert not called and out["chg_pct"] is None


def test_margin_missing_previous_balance_keeps_today_balance(monkeypatch):
    import data_fetcher as df
    monkeypatch.setattr(df, "_cache_get", lambda *a, **k: None)
    monkeypatch.setattr(df, "_cache_set", lambda k, v: v)
    monkeypatch.setattr(df, "_cache_clear", lambda k: None)
    monkeypatch.setattr(df.twse_http, "get", lambda *a, **k: _R(200, {"stat": "OK", "tables": []}))
    monkeypatch.setattr(df, "_parse_margin_balance_response", lambda d: None)
    import finmind_data as fd
    monkeypatch.setattr(fd, "fm_get", lambda *a, **k: {"ok": True, "rows": [
        {"name": "MarginPurchaseMoney", "date": a[2], "TodayBalance": 3.0e11, "YesBalance": None}]})
    out = df.fetch_margin_change()
    assert out["source"] == "finmind" and out["balance"] == 300000000 and out["chg_pct"] is None and out["signal"] == "no_data"
