"""Codex 第 6 輪 M1／M4／M5：季末日期嚴格檢查、官方空清單與部分過期、融資近 5 日需日期連續。"""
import time

import finmind_data as fm
import official_pack as op


def _fake(monkeypatch, table):
    def g(dataset, data_id=None, start=None, end=None, ttl=None, force=False):
        rows = table.get(dataset, [])
        return {"rows": rows, "ok": bool(rows), "stale": False, "fetched_at": time.time(), "error": None}
    monkeypatch.setattr(fm, "fm_get", g)


class _Resp:
    def __init__(self, j, code=200): self._j, self.status_code = j, code
    def json(self): return self._j


def test_is_qend_exact_only():
    assert fm._is_qend("2026-03-31") and fm._is_qend("2026-12-31T00:00:00")
    for bad in ("2026-03-30", "2026-06-15", "2026-09-31", "", None, "abcd-03-31", "2026-12"):
        assert not fm._is_qend(bad)


def test_cashflow_ignores_non_quarter_end_dates(monkeypatch):
    def r(d, v): return {"date": d, "type": "CashFlowsFromOperatingActivities", "value": v}
    _fake(monkeypatch, {"TaiwanStockCashFlowsStatement": [r("2026-03-31", 700), r("2026-06-15", 999), r("2026-06-30", 1500)]})
    got = {x["date"]: x["ocf"] for x in fm.sec_cashflow("2330")["quarters"]}
    assert got == {"2026-03-31": 700, "2026-06-30": 800}


def test_income_and_balance_ignore_non_quarter_end(monkeypatch):
    inc = [{"date": "2026-03-31", "type": "EPS", "value": 1.0}, {"date": "2026-03-30", "type": "EPS", "value": 9.0}]
    bal = [{"date": "2026-03-31", "type": "TotalAssets", "value": 100}, {"date": "2026-05-01", "type": "TotalAssets", "value": 1}]
    _fake(monkeypatch, {"TaiwanStockFinancialStatements": inc, "TaiwanStockBalanceSheet": bal})
    assert [x["date"] for x in fm.sec_income("2330").get("quarters", [])] == ["2026-03-31"]
    assert all(x["date"] == "2026-03-31" for x in fm.sec_balance("2330").get("quarters", []))
    assert "2026-03-30" not in str(fm.sec_indicators("2330"))


def test_get_list_empty_allowed_only_when_asked(monkeypatch):
    monkeypatch.setattr(op.requests, "get", lambda *a, **k: _Resp([]))
    monkeypatch.setattr(op.time, "sleep", lambda s: None)
    assert op._get_list("https://x/y", allow_empty=True) == []
    try:
        op._get_list("https://x/y")
        raise AssertionError("空清單在預設模式應視為錯誤")
    except RuntimeError:
        pass


def test_fin_map_empty_partition_clears_old_rows(monkeypatch):
    """官方該分區回空清單（200）＝本來就沒資料：不沿用舊列。"""
    old = {"6488": {"公司代號": "6488", "_kind": "ci", "_market": "O"}}
    monkeypatch.setattr(op, "_cache", {"income": {"at": 1234.0, "data": old}})
    monkeypatch.setattr(op.requests, "get", lambda url, **k: _Resp([{"公司代號": "2330"}] if "_L_ci" in url else []))
    m = op._income_map()
    assert "2330" in m and "6488" not in m


def test_fin_map_all_fail_keeps_whole_old_cache_stale(monkeypatch):
    old = {"2330": {"公司代號": "2330", "_kind": "ci", "_market": "L"}}
    monkeypatch.setattr(op, "_cache", {"income": {"at": 1234.0, "data": old}})
    monkeypatch.setattr(op, "_fin_rows", lambda kind, table, market: None)
    d, meta = op._cached_meta("income", 0, op._income_map)
    assert d == old and meta == {"stale": True, "fetched_at": 1234}
    assert op._cache["income"]["at"] == 1234.0            # 沒有刷新取得時間


def test_partial_stale_uses_short_ttl(monkeypatch):
    monkeypatch.setattr(op, "_cache", {})
    data = {"2330": {"a": 1}, "6488": {"a": 2, "_stale_at": 1.0}}
    op._cached_meta("income", 86400, lambda: data)
    assert op._cache["income"]["ttl"] == op._PARTIAL_TTL
    op._cached_meta("balance", 86400, lambda: {"2330": {"a": 1}})
    assert "ttl" not in op._cache["balance"]


def test_margin_narrative_requires_contiguous_dates(monkeypatch):
    src = open("finmind_data.py", encoding="utf-8").read()
    assert '_chips_window_complete([str(x.get("date") or "") for x in m["days"][-5:]])' in src
    js = open("templates/dashboard/35-research-v5.js", encoding="utf-8").read()
    assert "近 ${mgd.length} 日增減" not in js and "${mgd.length} 日融資增減合計" in js and "含首日當日增減" in js
