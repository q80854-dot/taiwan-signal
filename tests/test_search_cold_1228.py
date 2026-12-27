"""2026-12-28：完全沒有股票清單、官方來源又卡住或失敗時，搜尋要在前端放棄（8 秒）之前回「讀取中」，不可回 500。"""
import time

import pytest

import req_budget
import stock_universe as su
from tests.test_perf_load_1220 import Gate, timed_get
from tests.test_stability_1227 import cl, gate, _real_limits  # noqa: F401  共用夾具


@pytest.fixture()
def cold(monkeypatch, tmp_path):
    monkeypatch.setattr(su, "_raw_mem_cache", None)
    monkeypatch.setattr(su, "_raw_mem_cache_at", 0)
    monkeypatch.setattr(su, "RAW_CACHE_PATH", str(tmp_path / "none.json"))
    monkeypatch.setattr(su, "_load_raw_from_db", lambda *a, **k: None)
    monkeypatch.setattr(su, "_raw_web_fail", {"at": 0.0, "v": None}, raising=False)


def test_search_with_no_list_and_hanging_source_is_pending(cl, cold, gate, monkeypatch):
    monkeypatch.setattr(su, "_download_raw_universe_once", gate.fn)
    monkeypatch.setattr(su, "_listing_master_sync", gate.fn)
    dt, r = timed_get(cl, "/api/screener?q=1199&limit=8")
    assert r.status_code == 503 and r.get_json()["code"] == "load_pending" and dt < 7.5


def test_failed_download_not_repeated_within_one_request(cl, cold, monkeypatch):
    n = []

    def slow_fail():
        n.append(1); time.sleep(1.0)
        return {"stocks": [], "sector_map": {}, "fetched_at": time.time(), "fetch_ok": False,
                "quote_trading_date": None, "tse_quote_date": None, "otc_quote_date": None, "dates_mismatch": False}
    monkeypatch.setattr(su, "_download_raw_universe_once", slow_fail)
    monkeypatch.setattr(su, "_master", {"at": time.time(), "map": {}, "loaded": True, "building": False, "qd": "2999-01-01"})
    dt, r = timed_get(cl, "/api/screener?min_price=10")
    assert r.status_code == 200 and r.get_json()["empty_reason"] == "no_universe_data"     # 照實說沒有行情資料，不說查無此股
    assert len(n) == 1, n
    su._raw_web_fail["at"] -= su._RAW_WEB_FAIL_S + 1
    timed_get(cl, "/api/screener?min_price=11")
    assert len(n) == 2                                                                      # 過一會兒就再試，不會一直沿用失敗


@pytest.mark.parametrize("url", ["/api/universe", "/api/market/breadth", "/api/market/sectors", "/api/market/rankings?type=gainers",
                                 "/api/market/inst-flow-sectors", "/api/etf", "/api/material_news", "/api/quote/1199"])
def test_no_list_yet_is_never_500(cl, cold, gate, monkeypatch, url):
    monkeypatch.setattr(su, "_RAW_WEB_WAIT_COLD", 0.3)
    monkeypatch.setattr(su, "_MASTER_WEB_WAIT", 0.3)
    monkeypatch.setattr(su, "_download_raw_universe_once", gate.fn)
    monkeypatch.setattr(su, "_listing_master_sync", gate.fn)
    _, r = timed_get(cl, url)
    assert r.status_code in (200, 503, 404), (url, r.status_code, r.get_data(as_text=True)[:200])
    if r.status_code == 503:
        assert r.get_json()["code"] == "load_pending"
