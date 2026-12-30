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
    """官方小分區（證券、保險等）回空清單（200）＝本來就沒資料：不沿用舊列。一般業整張空白是來源異常，見下一項。"""
    old = {"6488": {"公司代號": "6488", "_kind": "bd", "_market": "O"}}
    monkeypatch.setattr(op, "_cache", {"income": {"at": 1234.0, "data": old}})
    monkeypatch.setattr(op.requests, "get", lambda url, **k: _Resp([{"公司代號": "2330", "年度": "115", "季別": "3", "營業收入": "1"}] if "_L_ci" in url else []))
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
    # 12/26：用測試專屬的鍵。別的測試留下的背景抓取會寫 income／balance，整套一起跑時偶爾蓋掉這裡的內容
    op._cached_meta("t_partial", 86400, lambda: data)
    assert op._cache["t_partial"]["ttl"] == op._PARTIAL_TTL
    op._cached_meta("t_full", 86400, lambda: {"2330": {"a": 1}})
    assert "ttl" not in op._cache["t_full"]


def test_margin_narrative_requires_contiguous_dates(monkeypatch):
    src = open("finmind_data.py", encoding="utf-8").read()
    assert '_chips_window_complete([str(x.get("date") or "") for x in m["days"][-5:]])' in src
    js = __import__("tests._appsrc", fromlist=["dashboard_part"]).dashboard_part("35-research-v5.js")
    assert "近 ${mgd.length} 日增減" not in js and "${mgd.length} 日融資增減合計" in js and "含首日當日增減" in js


# ───────── Codex 第 7 輪：官方財報快取與數值入口 ─────────
def test_round7_all_empty_keeps_old_fin_cache_as_stale(monkeypatch):
    import official_pack as op
    monkeypatch.setattr(op, "_cache", {})
    rows = {"v": [{"公司代號": "2330", "年度": "115", "季別": "3", "營業收入": "100"}]}
    monkeypatch.setattr(op, "_get_list", lambda url, **k: list(rows["v"]) if "_L_ci" in url else [])
    assert "2330" in op._cached_meta("income", 100, op._income_map, empty_ok=True)[0]
    op._cache["income"]["at"] -= 1000
    rows["v"] = []                                         # 12 個分區都回 200 []：12/30 起視為來源異常，沿用上一份並標過期
    d, m = op._cached_meta("income", 100, op._income_map, empty_ok=True)
    assert "2330" in d and m["stale"] is True and m["fetched_at"]


def test_round7_failure_backoff_does_not_rerun_batch(monkeypatch):
    import official_pack as op
    monkeypatch.setattr(op, "_cache", {})
    calls = {"n": 0}
    def boom():
        calls["n"] += 1
        raise RuntimeError("down")
    op._cached_meta("x", 100, boom)
    op._cached_meta("x", 100, boom)
    assert calls["n"] == 1                                  # 冷啟動失敗也有退避，不會每個請求都重跑
    assert op._key_lock("a") is not op._key_lock("b")       # 不同快取鍵各自一把鎖


def test_round7_cold_partial_failure_uses_short_ttl(monkeypatch):
    import official_pack as op
    monkeypatch.setattr(op, "_cache", {})
    def gl(url, **k):
        if "tpex" in url:
            raise RuntimeError("timeout")
        return [{"公司代號": "2330", "年度": "115", "季別": "3", "營業收入": "100"}] if "_L_ci" in url else []
    monkeypatch.setattr(op, "_get_list", gl)
    op._cached_meta("income", op._FIN_TTL, op._income_map, empty_ok=True)
    assert op._cache["income"]["ttl"] == op._PARTIAL_TTL


def test_round7_malformed_partition_counts_as_failed(monkeypatch):
    import official_pack as op
    monkeypatch.setattr(op, "_get_list", lambda url, **k: [{"message": "maintenance"}])
    assert op._fin_rows("ci", "t187ap06", "L") is None
    monkeypatch.setattr(op, "_get_list", lambda url, **k: [{"公司代號": "2330"}])          # 缺年度、季別與數值
    assert op._fin_rows("ci", "t187ap06", "L") is None
    monkeypatch.setattr(op, "_get_list", lambda url, **k: [{"公司代號": "2330", "年度": "115", "季別": "3", "營業收入": "1"}, None])
    assert op._fin_rows("ci", "t187ap06", "L") is None
    monkeypatch.setattr(op, "_get_list", lambda url, **k: [])
    assert op._fin_rows("ci", "t187ap06", "L") == []


def test_round7_non_finite_numbers_are_missing():
    import official_pack as op
    import finmind_data as fm
    assert op._num("Infinity") is None and op._num("NaN") is None and op._num("1,234") == 1234.0
    assert fm._f("inf") is None and fm._f(float("nan")) is None and fm._f("2") == 2.0


def test_round7_is_qend_validates_whole_date():
    import finmind_data as fm
    assert fm._is_qend("2026-03-31") and fm._is_qend("2026-12-31T00:00:00")
    assert fm._is_qend("2026-03-31T00:00+08:00")
    for bad in ("2026-03-31evil", "2026-03-31T99:99", "0000-03-31", "2026-03-30", None, " 2026-03-31", "2026-03-31 ", "2026-03-31T00:00+00:99"):
        assert not fm._is_qend(bad)


def test_round7_margin_and_inst_must_share_window():
    src = open("finmind_data.py", encoding="utf-8").read()
    assert '_same = [str(x.get("date") or "") for x in (_ch.get("days") or [])[-5:]] == [str(x.get("date") or "") for x in m["days"][-5:]]' in src
    js = __import__("tests._appsrc", fromlist=["dashboard_part"]).dashboard_part("35-research-v5.js")
    assert "String(mgd[i-1].date).slice(0,10)===_mprev(x.date)" in js
