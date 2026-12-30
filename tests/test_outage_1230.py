"""12/30 斷線演練後的修正：來源全掛時不逐檔重抓、畫面沿用上一份並標日期、重啟後讀得回。不影響選股與風控的輸入。"""
import time

import pytest

import company_info
import data_fetcher
import fundamentals
import official_pack
import req_budget
from state_store import store


def test_valuation_total_failure_is_not_retried_for_every_stock(monkeypatch):
    n = []
    for f in ("_fetch_twse_valuation_web", "_fetch_twse_valuation", "_fetch_tpex_valuation"):
        monkeypatch.setattr(fundamentals, f, lambda: n.append(1) or {})
    monkeypatch.setattr(fundamentals, "_history_save", lambda *a, **k: None)
    monkeypatch.setattr(fundamentals, "_cache", {})
    for _ in range(40):
        assert fundamentals.fetch_valuation_map_status() == ({}, ["上市", "上櫃"])
    assert len(n) == 3
    fundamentals._cache["valuation_map_fail"]["ts"] -= fundamentals._PARTIAL_RETRY_SEC + 1
    monkeypatch.setattr(fundamentals, "_fetch_tpex_valuation", lambda: {"9001": {"pe": 10.0, "source": "tpex_openapi"}})
    data, failed = fundamentals.fetch_valuation_map_status()          # 時間到了照常重抓，恢復就有資料
    assert list(data) == ["9001"] and failed == ["上市"] and "valuation_map_fail" not in fundamentals._cache


@pytest.fixture
def foreign(monkeypatch):
    monkeypatch.setattr(data_fetcher, "_cache", {})
    monkeypatch.setattr(data_fetcher, "_foreign_expected_date", lambda: "20261230")
    monkeypatch.setattr(req_budget, "in_request", lambda: True)
    monkeypatch.setattr(req_budget, "run", lambda key, fn, budget, **k: fn())
    store.set_meta(data_fetcher._FOREIGN_LAST_KEY, None)
    yield data_fetcher
    store.set_meta(data_fetcher._FOREIGN_LAST_KEY, None)


def _amt(date, src="twse_bfi82u"):
    return {"date": date, "net_buy_twd": 5, "amounts": {"foreign": 5}, "source": src}


def test_foreign_amount_keeps_last_good_across_restart(foreign, monkeypatch):
    monkeypatch.setattr(foreign, "fetch_foreign_total_flow", lambda: _amt("20261229"))
    assert foreign.fetch_foreign_total_flow_web()["date"] == "20261229"
    foreign._cache.clear()                                            # 重啟：記憶體空了
    monkeypatch.setattr(foreign, "fetch_foreign_total_flow", lambda: {})
    r = foreign.fetch_foreign_total_flow_web()
    assert (r["date"], r["stale"], r["net_buy_twd"]) == ("20261229", True, 5)


def test_foreign_amount_backup_source_is_not_stored_and_empty_stays_empty(foreign, monkeypatch):
    monkeypatch.setattr(foreign, "fetch_foreign_total_flow", lambda: _amt("20261229", "finmind"))
    foreign.fetch_foreign_total_flow_web()
    assert not store.get_meta(foreign._FOREIGN_LAST_KEY)
    monkeypatch.setattr(foreign, "fetch_foreign_total_flow", lambda: {})
    assert foreign.fetch_foreign_total_flow_web() == {}


def test_scan_never_reads_the_stored_foreign_amount(foreign, monkeypatch):
    store.set_meta(foreign._FOREIGN_LAST_KEY, _amt("20261229"))
    monkeypatch.setattr(foreign, "_fetch_foreign_bfi82u", lambda d: None)
    monkeypatch.setattr(foreign, "_foreign_from_finmind", lambda d: None)
    monkeypatch.setattr(foreign._time_mod, "sleep", lambda s: None)
    assert foreign.fetch_foreign_total_flow() == {}
    monkeypatch.setattr(req_budget, "in_request", lambda: False)
    assert foreign.fetch_foreign_total_flow_web() == {}


def test_foreign_holding_survives_restart_per_market(monkeypatch):
    ci = company_info
    monkeypatch.setattr(ci, "_cache", {})
    monkeypatch.setattr(ci, "_PARTIAL", {})
    row = {"ratio": 70.0, "ceiling": 100.0, "held_shares": 9.0, "date": "20261229"}
    for mk in ("TSE", "OTC"):
        store.set_meta(ci._QFIIS_LAST + mk, None)
    monkeypatch.setattr(ci, "_build_twse_foreign_map", lambda: {"9001": dict(row)})
    monkeypatch.setattr(ci, "_build_tpex_foreign_map", lambda: {"9002": dict(row, source="tpex_openapi")})
    assert ci.get_foreign_holding("9001")["ratio"] == 70.0

    def down():
        raise RuntimeError("down")
    ci._cache.clear()
    monkeypatch.setattr(ci, "_build_twse_foreign_map", lambda: {})
    monkeypatch.setattr(ci, "_build_tpex_foreign_map", down)
    for code, mk in (("9001", "TSE"), ("9002", "OTC")):
        r = ci.get_foreign_holding(code)
        assert r["stale"] is True and r["date"] == "20261229" and r["market"] == mk
    assert 0 < ci._cache["qfiis"]["retry_at"] - time.time() <= 600     # 10 分鐘後再試，不是當成功放 12 小時
    ci._cache.clear()                                                 # 備援來源補的那份不存、不蓋掉官方的
    monkeypatch.setattr(ci, "_build_twse_foreign_map", lambda: {"9001": dict(row, ratio=1.0, source="finmind")})
    ci.get_foreign_holding("9001")
    assert store.get_meta(ci._QFIIS_LAST + "TSE")["9001"][0] == 70.0
    for mk in ("TSE", "OTC"):
        store.set_meta(ci._QFIIS_LAST + mk, None)


def test_empty_statement_response_never_wipes_the_last_good(monkeypatch):
    op = official_pack
    monkeypatch.setattr(op, "_cache", {})
    good = {"公司代號": "9001", "年度": "115", "季別": "3"}
    monkeypatch.setattr(op, "_fin_rows", lambda kind, table, mk: [good] if (kind, mk) == ("ci", "L") else [])
    assert "9001" in op._fin_map("income", "t187ap06")
    op._cache["income"] = {"at": 1.0, "data": {"9001": dict(good, _kind="ci", _market="L")}}
    monkeypatch.setattr(op, "_fin_rows", lambda *a: [])
    with pytest.raises(op._Failed):
        op._fin_map("income", "t187ap06")
    monkeypatch.setattr(op, "_fin_rows", lambda kind, table, mk: [dict(good, 公司代號="9002")] if (kind, mk) == ("ci", "O") else [])
    out = op._fin_map("income", "t187ap06")                           # 只有上市那張空：上櫃用新的，上市沿用並記原本取得時間
    assert out["9001"]["_stale_at"] == 1.0 and "_stale_at" not in out["9002"] and out.partial is True
