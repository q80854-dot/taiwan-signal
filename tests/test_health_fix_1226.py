"""12/26 系統健檢修正：FinMind 非 JSON、財報不完整不蓋掉完整版、黃金值域、抓取監控鎖與上限。"""
import time

import pytest


class _R:
    def __init__(self, code, body, js=True):
        self.status_code, self._b, self._js = code, body, js
        self.ok = 200 <= code < 300

    def json(self):
        if not self._js:
            raise ValueError("not json")
        return self._b


def _fm_env(monkeypatch, resp):
    import finmind, finmind_data
    monkeypatch.setattr(finmind, "circuit_open", lambda: False)
    monkeypatch.setattr(finmind, "_token", lambda: "")
    monkeypatch.setattr(finmind_data, "reserve_call", lambda mode: True)
    monkeypatch.setattr(finmind.requests, "get", lambda *a, **k: resp)
    return finmind


def test_finmind_non_json_200_is_failure(monkeypatch):
    fm = _fm_env(monkeypatch, _R(200, None, js=False))
    assert fm._fetch_ok("TaiwanStockFinancialStatements", "2330", "2024-01-01") == ([], False)
    fm = _fm_env(monkeypatch, _R(200, ["x"]))
    assert fm._fetch_ok("D", "2330", "2024-01-01") == ([], False)
    fm = _fm_env(monkeypatch, _R(200, {"status": 200, "data": [{"a": 1}]}))
    assert fm._fetch_ok("D", "2330", "2024-01-01") == ([{"a": 1}], True)


def test_financial_indicators_partial_keeps_last_complete(monkeypatch):
    import finmind as fm
    monkeypatch.setattr(fm, "enabled", lambda: True)
    fm._cache.pop("9999", None)
    oks = {"TaiwanStockFinancialStatements": True, "TaiwanStockBalanceSheet": False, "TaiwanStockCashFlowsStatement": True}
    monkeypatch.setattr(fm, "_fetch_ok", lambda ds, c, s: ([{"x": 1}], oks[ds]))
    monkeypatch.setattr(fm, "_pivot", lambda rows: {"2025-03-31": {"EPS": 1.0}})
    monkeypatch.setattr(fm, "_build", lambda *a: {"partial": True})
    writes = []
    monkeypatch.setattr(fm, "_db_put", lambda k, v: writes.append(v))
    monkeypatch.setattr(fm, "_db_get", lambda k: {"data": {"complete": True}})
    assert fm.financial_indicators("9999") == {"complete": True}
    assert writes == [], "不完整的結果不可寫進資料庫"
    fm._cache.pop("9999", None)
    monkeypatch.setattr(fm, "_db_get", lambda k: None)
    assert fm.financial_indicators("9999") == {"partial": True} and writes == []
    assert fm._cache["9999"].get("fallback"), "不完整的只短暫快取"
    fm._cache.pop("9999", None)
    oks["TaiwanStockBalanceSheet"] = True
    assert fm.financial_indicators("9999") == {"partial": True} and writes == [{"partial": True}]
    fm._cache.pop("9999", None)


def test_gold_range_matches_global_quotes():
    import inspect, data_fetcher
    src = inspect.getsource(data_fetcher._fetch_gold)
    assert '"GC=F", (1000, 10000)' in src


def test_diagnose_dedupes_in_memory_without_holding_shared_lock(monkeypatch):
    from crawler import ledger
    ledger.reset()
    calls = []

    class _S:
        def get_meta(self, k, d=None):
            assert not ledger._lock.locked(), "讀資料庫時不可拿著共用鎖"
            calls.append(k)
            return []

        def set_meta(self, k, v):
            assert not ledger._lock.locked()
            calls.append(k)

    import state_store
    monkeypatch.setattr(state_store, "store", _S())
    ledger.diagnose("taifex_futures", "web", "bad", sample="x")
    n = len(calls)
    ledger.diagnose("taifex_futures", "web", "bad", sample="x")
    assert len(calls) == n, "6 小時內同一組合只查記憶體，不再讀資料庫"
    ledger.reset()


def test_failbook_full_evicts_oldest(monkeypatch):
    from crawler import ledger
    ledger.reset()
    monkeypatch.setattr(ledger, "flush", lambda force=False: None)
    book = {f"i{n}|s|error": {"n": 1, "first": 0, "last": 1000 + n, "days": []} for n in range(ledger.FAILBOOK_MAX)}
    with ledger._lock:
        ledger._fb["v"] = book
    ledger._fail("new", "s", "error", {"at": time.time()})
    fb = ledger.failbook()
    assert "new|s|error" in fb and "i0|s|error" not in fb and len(fb) == ledger.FAILBOOK_MAX
    ledger.reset()


def test_daily_cross_skips_when_previous_still_running(monkeypatch):
    from crawler import validate
    monkeypatch.setattr(validate, "_daily_cross", lambda now=None: "ran")
    assert validate.daily_cross() == "ran"
    validate._cross_lock.acquire()
    try:
        assert validate.daily_cross() is None
    finally:
        validate._cross_lock.release()


def test_crawler_frontend_retry_and_lock():
    from tests._appsrc import dashboard_part
    import os
    from tests._appsrc import _ROOT
    js = open(os.path.join(_ROOT, "templates", "dashboard", "40a-crawler-monitor.js"), encoding="utf-8").read()
    assert "d.code==='load_pending'||d.pending" in js and "d.status==='load_pending'" not in js
    assert "function _crwClear" in js and "adLock(" in js
    assert "_crwClear" in dashboard_part("38-misc-fundamentals.js")
    assert "fetchCrawler();" in dashboard_part("40-diagnostics.js")
    assert "fetchCrawler()" not in dashboard_part("31-search.js"), "後台登入通過後才讀抓取監控"
