# -*- coding: utf-8 -*-
"""內容批次上線前獨立審查找到的錯誤，每一條一個重現測試。"""
import json
import subprocess

import pytest

import content_audit as ca
import fin_history as fh
from tests._appsrc import dashboard_part


def _q(**k):
    return {"net_parent": None, **k}


def test_single_quarter_eps_blank_when_share_count_changed():
    c = {"2026Q1": _q(eps=1.0, net_parent=100), "2026Q2": _q(eps=1.33, net_parent=200)}
    r = fh.quarter_view(c)["quarters"][-1]
    assert r["eps"] is None and r["eps_note"] == "shares" and r["cum"]["eps"] == 1.33 and r["net_parent"] == 100
    c["2026Q2"]["eps"] = 2.0                                  # 股數沒變：照算
    r = fh.quarter_view(c)["quarters"][-1]
    assert r["eps"] == 1.0 and r["eps_note"] is None
    t = {"2025Q2": _q(eps=2.0, net_parent=200), "2025Q4": _q(eps=4.0, net_parent=400), "2026Q2": _q(eps=1.0, net_parent=200)}
    assert fh.quarter_view(t)["eps_ttm"] is None              # 今年股數變兩倍，近四季不能直接加減
    small = {"2026Q1": _q(eps=0.10, net_parent=104), "2026Q2": _q(eps=0.21, net_parent=205)}
    assert fh.quarter_view(small)["quarters"][-1]["eps"] == 0.11      # 小數字的進位誤差不誤判成股數變動


def test_roe_never_mixes_parent_and_consolidated():
    f = lambda **k: fh.quarter_view({"2026Q1": k})["quarters"][0]["roe_ytd"]
    assert f(net_parent=100, net=300, equity=2000) is None and f(net=300, equity=2000, equity_parent=1500) is None
    assert f(net_parent=100, net=300, equity=2000, equity_parent=1000) == 10.0 and f(net=300, equity=2000) == 15.0


def test_balance_sheet_arriving_first_keeps_last_eps():
    c = {"2025Q2": _q(eps=2.0, net_parent=200), "2025Q4": _q(eps=4.0, net_parent=400), "2026Q2": _q(eps=3.0, net_parent=300), "2026Q3": {"assets": 9.0}}
    assert fh.quarter_view(c)["eps_ttm"] == {"to": "2026Q2", "value": 5.0}


def test_percentile_counts_only_lower_days():
    rows = [{"d": f"d{i}", "pe": 10.0, "pb": None, "yield_pct": None} for i in range(120)]
    assert fh.valuation_view(rows, 20)["pe"]["pctile"] == 0


def test_zero_yield_is_stored_as_zero(monkeypatch):
    import market_history as mh
    got = {}
    monkeypatch.setattr(mh, "_bg", lambda k, fn: fn())
    monkeypatch.setattr(mh, "_once", lambda k, s, fn: fn())
    monkeypatch.setattr(mh, "writable_day", lambda d: True)
    monkeypatch.setitem(mh.MIN_VALUATION, "TSE", 1)
    monkeypatch.setattr(mh, "_upsert_codes", lambda t, c, d, m: got.update(m))
    mh.save_valuation("TSE", {"1101": {"pe": 10.0, "yield_pct": None, "no_dividend": True, "pb": 1.0, "date": "2026-12-24"},
                              "1102": {"pe": 10.0, "yield_pct": None, "no_dividend": False, "pb": 1.0, "date": "2026-12-24"}})
    assert got["1101"] == (10.0, 0.0, 1.0) and got["1102"] == (10.0, None, 1.0)


def _held(monkeypatch, *h):
    monkeypatch.setattr(ca, "held", lambda c: [{"field": f, "period": p, "rule": "F1", "value": 1, "why": "", "action": "hold"} for f, p in h])


def test_held_values_do_not_leak_through_year_table_or_focus(monkeypatch):
    _held(monkeypatch, ("eps", "2026Q4"), ("gross", "2026Q4"), ("balance", "2026Q4"))
    d = {"fin_series": {"quarters": {"quarters": [], "years": [{"year": 2026, "eps": 3.0, "gm": 50.0, "roe": 9.0, "revenue": 5.0}, {"year": 2025, "eps": 2.0, "gm": 40.0, "roe": 8.0}]},
                        "margin": [{"period": "115Q3", "gross_margin_pct": 40.0}, {"period": "115Q4", "gross_margin_pct": 50.0, "operating_margin_pct": 9.0}]},
         "profitability_quality": {"gross_margin_pct": 50.0, "operating_margin_pct": 9.0, "gross_profit": 500}}
    r = ca.apply_instrument("2330", d)
    y = r["fin_series"]["quarters"]["years"]
    assert (y[0]["eps"], y[0]["gm"], y[0]["roe"], y[0]["revenue"]) == (None, None, None, 5.0) and y[1]["eps"] == 2.0
    assert r["profitability_quality"]["gross_margin_pct"] is None and r["profitability_quality"]["operating_margin_pct"] == 9.0
    assert [x["gross_margin_pct"] for x in r["fin_series"]["margin"]] == [40.0, None]
    assert d["profitability_quality"]["gross_margin_pct"] == 50.0 and d["fin_series"]["quarters"]["years"][0]["eps"] == 3.0      # 原始資料不動


def test_each_field_only_clears_its_own_period(monkeypatch):
    _held(monkeypatch, ("eps", "2026Q3"), ("balance", "2026Q2"))
    q = [{"period": p, "eps": 1.0, "bvps": 9.0, "cum": {"eps": 2.0}} for p in ("2026Q2", "2026Q3")]
    a, b = ca.apply_instrument("2330", {"fin_series": {"quarters": {"quarters": q}}})["fin_series"]["quarters"]["quarters"]
    assert (a["eps"], a["cum"]["eps"], a["bvps"]) == (1.0, 2.0, None) and (b["eps"], b["cum"]["eps"], b["bvps"]) == (None, None, 9.0)


def test_otc_institutions_checked_with_raw_shares(monkeypatch):
    import official_pack as op
    row = {"SecuritiesCompanyCode": "6488", "Date": "1151224", "ForeignDealers-Difference": "0", "SecuritiesInvestmentTrustCompanies-Difference": "20000",
           "Foreign Investors include Mainland Area Investors (Foreign Dealers excluded)-Difference": "100000", "Dealers-Difference": "30000", "TotalDifference": "200000"}
    monkeypatch.setattr(op, "_get_list", lambda u: [row, {**row, "SecuritiesCompanyCode": "6489", "TotalDifference": "150000"}])
    import market_history
    monkeypatch.setattr(market_history, "save_otc_inst", lambda o: None)
    m = op._tpex_inst_map()
    assert ca.check_inst(m["6488"])[0][1] == "C1" and ca.check_inst(m["6489"]) == []


def _caches(rev, n=1000):
    e = lambda d=None: {"data": d or {}, "ts": 1}
    ok = {"period": "11511", "revenue": 1e6, "revenue_ly": 1e6, "revenue_pm": 1e6, "cum_revenue": 1e7, "cum_revenue_ly": 1e7, "yoy_pct": 0.0, "mom_pct": 0.0, "cum_yoy_pct": 0.0}
    return {"revenue": e({**{str(1000 + i): ok for i in range(n)}, **rev(ok)}), "valuation": e(), "income": e(), "balance": e(), "inst": e()}


def test_guard_counts_companies_not_fields():
    bad = lambda k: lambda ok: {str(1000 + i): {**ok, "yoy_pct": 50.0, "mom_pct": 50.0, "cum_yoy_pct": 50.0} for i in range(k)}
    r = ca.evaluate(_caches(bad(8)))
    assert r["guard"] == [] and all(x["action"] == "hold" for x in r["items"]["1000"])       # 8 家共 24 個欄位：仍要擋
    assert ca.evaluate(_caches(bad(30)))["guard"] == ["R1"]


def test_reaudit_when_share_counts_arrive(monkeypatch):
    import company_info
    monkeypatch.setitem(company_info._cache, "profile", {"data": {}, "ts": 1})
    a = ca._profile_sig()
    monkeypatch.setitem(company_info._cache, "profile", {"data": {"2330": {"issued_shares": 1}}, "ts": 2})
    assert ca._profile_sig() != a


def test_release_reports_failure(monkeypatch):
    from state_store import store
    it = {"field": "eps", "rule": "F1", "period": "2026Q3", "value": 1.0, "why": "", "action": "hold"}
    monkeypatch.setattr(ca, "current", lambda: {"items": {"2330": [it]}})
    monkeypatch.setattr(store, "set_meta", lambda *a: False)
    with pytest.raises(RuntimeError):
        ca.release("2330", "eps", ca.value_id(it))


def test_record_mode_does_not_claim_hidden(monkeypatch):
    import data_sop
    st = {"items": {}, "guard": [], "counts": {}, "checked": {"income": 900}, "at": 1}
    monkeypatch.setattr(ca, "current", lambda: st)
    monkeypatch.setattr(ca, "owner_view", lambda n=200: {"rows": [{"action": "hold", "released": False, "rule": "F1"}]})
    pick = lambda: next(r["next"] for r in data_sop._periodic_rows() if r["key"] == "audit_income")
    monkeypatch.setenv("CONTENT_AUDIT", "record")
    assert "照常顯示" in pick()
    monkeypatch.setenv("CONTENT_AUDIT", "on")
    assert "先不顯示" in pick()


def test_backfill_not_done_until_rows_are_in_database(monkeypatch):
    import fundamentals as fu
    import market_history as mh
    monkeypatch.setattr(fh, "BACKFILL_MIN_ROWS", 3)
    monkeypatch.setattr(fu, "_fetch_mops_period", lambda p: {str(9900 + i): {} for i in range(5)})
    monkeypatch.setitem(fu._MOPS_BLOCK, "until", 0)
    monkeypatch.setattr(mh, "save_revenue", lambda rows: None)             # 存檔失敗：只記 log
    assert fh.revenue_backfill(per_night=1, gap=0)["done"] == []


def test_padded_season_and_single_market_snapshot(monkeypatch):
    import official_pack as op
    assert op._statement("balance", {"年度": "115", "季別": "01"})["period"] == "2026Q1"
    from state_store import store
    with store._conn() as c:
        for code, p in (("9811", "114Q4"), ("9811@OTC", "114Q3"), ("9811@OTC", "114Q2")):
            c.execute("INSERT INTO quarterly_margin_snapshot (code,period,cum_revenue) VALUES (?,?,?)", (code, p, 100.0))
    try:
        assert set(fh._snapshots("9811")) == {"2025Q4"}
    finally:
        with store._conn() as c:
            c.execute("DELETE FROM quarterly_margin_snapshot WHERE code LIKE ?", ("9811%",))


def test_peers_do_not_rank_across_valuation_days(monkeypatch):
    import app
    import fundamentals
    import stock_universe
    cs = [str(1101 + i) for i in range(10)]
    monkeypatch.setattr(stock_universe, "build_live_universe", lambda **k: [
        {"code": c, "name": "測試股", "sector": "水泥工業", "close": 10.0, "change_pct": 0.1, "volume_lots": 10, "quote_date": "2026-12-28"} for c in cs])
    monkeypatch.setattr(fundamentals, "fetch_valuation_map", lambda: {
        c: {"pe": 10.0 + i, "yield_pct": 1.0 + i, "pb": 1.0, "date": "2026-12-28" if i < 6 else "2026-12-25"} for i, c in enumerate(cs)})
    p = app._peers_block("1101", "水泥工業")
    by = {r["code"]: r for r in p["rows"]}
    assert p["rank_by_pe"] == [1, 6]
    late = next(r for c, r in by.items() if c >= "1107")
    assert late["pe"] is None and late["yield_pct"] is None and late["pb"] is None


def test_fall_chart_needs_same_quarter():
    s = dashboard_part("35n-industry-view.js")
    i = s.index("function ivFallRows(Y){")
    fn = s[i:s.index("return out;}", i) + len("return out;}")]
    js = ("const ivS=()=>({period:'2026Q2',parts:{total:300,interest:200,other:100,provision:0,ins_reserve:0,opex:200,pretax:100}}),v5Num=v=>v,v5Yv=v=>v,v5FP=v=>String(v);"
          + fn + "console.log(JSON.stringify([ivFallRows({date:'2026-09-30',net:150000}),(ivFallRows({date:'2026-06-30',net:90000})||[]).length>0]))")
    r = subprocess.run(["node", "-e", js], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout) == [None, True]


def test_revenue_tables_follow_the_hold_list(monkeypatch):
    rt = {"months": [{"period": "2026-10", "yoy": 5.0, "mom": 1.0, "cum": 9, "cum_yoy": 2.0}, {"period": "2026-11", "yoy": 9.0, "mom": 3.0, "cum": 10, "cum_yoy": 4.0}],
          "ttm": {"to": "2026-11", "revenue": 12, "yoy": 8.0}, "years": [{"year": 2026, "revenue": 10, "yoy": 4.0}, {"year": 2025, "revenue": 8, "yoy": 1.0}]}
    f = lambda: ca.apply_instrument("2330", {"fin_series": {"revenue_table": rt}})["fin_series"]["revenue_table"]
    _held(monkeypatch, ("yoy", "11511"))
    r = f()
    assert [m["yoy"] for m in r["months"]] == [5.0, None] and r["months"][1]["mom"] == 3.0 and r["ttm"] == {"to": "2026-11", "revenue": 12, "yoy": None}
    assert r["years"] == rt["years"]
    _held(monkeypatch, ("cum", "11511"))
    r = f()
    assert (r["months"][1]["cum"], r["months"][1]["cum_yoy"], r["months"][0]["cum"]) == (None, None, 9)
    assert r["ttm"] is None and r["years"][0]["revenue"] is None and r["years"][1]["revenue"] == 8 and rt["months"][1]["cum"] == 10
