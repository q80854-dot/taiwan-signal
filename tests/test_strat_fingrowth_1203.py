"""STRAT-1203-FINGROWTH（使用者 12/03 核准）：金融保險業
- 月營收年增不當硬性門檻（掃描與回測 asof 都一樣），也不拿來評分；
- 成長面改看官方季報「累計淨利年增」（本期 vs 去年同期快照），缺資料或基期 ≤ 0 → 不計入分母、不補中性；
- 顯示：體檢不適用項目標「不適用」、負債比不列警示、年增率小基期防呆。"""
import os
import uuid

import fund_score
import fundamentals as fd
import finmind_data as fm

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_hard_filter_not_applicable_for_financials():
    rmap = {"2881": {"yoy_pct": -55.0, "period": "11410"}, "2330": {"yoy_pct": -55.0, "period": "11410"}}
    fin = fd.check_fundamental_hard_filter("2881", rmap, sector="金融保險")
    assert fin["blocked"] is False and fin["not_applicable"] is True and fin["data_missing"] is False
    gen = fd.check_fundamental_hard_filter("2330", rmap, sector="半導體業")
    assert gen["blocked"] is True
    # 沒給產業別時行為與原本相同
    assert fd.check_fundamental_hard_filter("2881", rmap)["blocked"] is True


def test_hard_filter_asof_not_applicable_for_financials():
    r = fd.check_fundamental_hard_filter_asof("2881", "2026-11-20", sector="金融保險業")
    assert r["blocked"] is False and r.get("not_applicable") is True


def test_net_income_yoy_guards():
    assert fd.net_income_yoy(120.0, None)["net_income_yoy_pct"] is None
    assert "累積中" in fd.net_income_yoy(120.0, None)["net_income_yoy_note"]
    r = fd.net_income_yoy(120.0, {"cum_net_income": -50.0})
    assert r["net_income_yoy_pct"] is None and "不具意義" in r["net_income_yoy_note"]
    assert fd.net_income_yoy(120.0, {"cum_net_income": 100.0})["net_income_yoy_pct"] == 20.0
    assert fd.net_income_yoy(None, {"cum_net_income": 100.0})["net_income_yoy_pct"] is None


def test_fin_growth_bands():
    assert fund_score._fin_growth(None) is None
    assert fund_score._fin_growth({"net_income_yoy_pct": None}) is None
    g = fund_score._fin_growth({"net_income_yoy_pct": 45.0, "period": "115Q3"})
    assert g["got"] == 40 and g["max"] == 40 and g["net_income_yoy"] == 45.0
    assert fund_score._fin_growth({"net_income_yoy_pct": -20.0})["got"] == 0


def _patch_inputs(monkeypatch, q):
    monkeypatch.setattr(fd, "fetch_monthly_revenue_map",
                        lambda: {"2881": {"yoy_pct": -60.0, "cum_yoy_pct": -40.0, "mom_pct": -30.0, "period": "11410"}})
    monkeypatch.setattr(fd, "get_profitability_quality", lambda code, include_otc=False, strategy=False: q)
    monkeypatch.setattr(fd, "fetch_valuation_map", lambda: {"2881": {"pe": 10.0, "pb": 1.2, "yield_pct": 4.0}})


def test_profile_financial_uses_net_income_not_revenue(monkeypatch):
    q = {"industry_type": "fh", "period": "115Q3", "operating_margin_pct": 60.0, "net_income_yoy_pct": 30.0}
    _patch_inputs(monkeypatch, q)
    p = fund_score.build_fundamental_profile("2881", sector="金融保險")
    assert p["financial"] is True
    g = p["parts"]["成長"]
    assert g["net_income_yoy"] == 30.0 and "yoy" not in g
    assert not any("月營收" in t for t in p["tags"])
    assert p["revenue"]["scored"] is False
    # 沒給 sector 時，由官方季報分類（fh）判斷
    p2 = fund_score.build_fundamental_profile("2881")
    assert p2["financial"] is True


def test_profile_financial_missing_growth_is_not_neutral(monkeypatch):
    q = {"industry_type": "basi", "period": "115Q3", "operating_margin_pct": 40.0,
         "net_income_yoy_pct": None, "net_income_yoy_note": "尚無去年同期官方季報快照（資料累積中）"}
    _patch_inputs(monkeypatch, q)
    p = fund_score.build_fundamental_profile("2881", sector="金融保險")
    assert "成長" in p["missing"] and "成長" not in p["parts"]
    assert "累積中" in p["growth_note"]


def test_profile_non_financial_unchanged(monkeypatch):
    q = {"industry_type": "ci", "period": "115Q3", "operating_margin_pct": 15.0, "net_income_yoy_pct": 30.0}
    _patch_inputs(monkeypatch, q)
    p = fund_score.build_fundamental_profile("2881", sector="半導體業")
    assert p["financial"] is False
    assert p["parts"]["成長"]["yoy"] == -60.0


def test_snapshot_keeps_net_income_when_later_write_has_none():
    from state_store import store
    code = "T" + uuid.uuid4().hex[:6]
    assert store.save_quarterly_margin(code, "115Q3", None, 50.0, 100.0, None, 50.0, cum_net_income=40.0)
    assert store.save_quarterly_margin(code, "115Q3", None, 51.0, 101.0, None, 51.0)
    snap = store.get_quarterly_margin_snapshot(code, "115Q3")
    assert snap["cum_net_income"] == 40.0 and snap["operating_margin_pct"] == 51.0


def test_insights_financial_debt_and_revenue_not_flagged():
    pack = {"indicators": {"ok": True, "industry": "金融保險", "metrics": []},
            "balance": {"ok": True, "latest": {"debt_ratio": 93.1, "current_ratio": None}},
            "revenue": {"ok": True, "latest": {"ym": "2026-10", "yoy": -40.0, "mom": -20.0}},
            "cashflow": {"ok": True, "latest": {"ocf": -5.0}}}
    ins = fm.insights(pack)
    debt = [i for i in ins if "負債比" in i["text"]]
    assert debt and debt[0]["level"] == "info" and "天生偏高" in debt[0]["text"]
    rev = [i for i in ins if "營收年增" in i["text"]]
    assert rev and rev[0]["level"] == "info"
    assert not any("營業現金流" in i["text"] for i in ins)
    # 一般公司照舊警示
    pack["indicators"]["industry"] = "電子零組件業"
    ins2 = fm.insights(pack)
    assert [i for i in ins2 if "負債比" in i["text"]][0]["level"] == "warn"


def test_frontend_financial_display_rules():
    html = open(os.path.join(ROOT, "templates", "dashboard.html"), encoding="utf-8").read()
    assert "function v5IsFin(" in html and "function v5Chg(" in html and "const v5Yp=" in html
    assert "na('負債比率'" in html and "na('營業現金流（近四季）'" in html
    assert "roa/(C.fin?0.3:4)" in html
    assert "金融業的營收含投資損益，波動大，評分不採計" in html
    # 不適用的雷達面向不能當 0 分
    assert ".length*100):0;}" not in html


def test_scanner_and_backtester_pass_sector():
    sc = open(os.path.join(ROOT, "scanner.py"), encoding="utf-8").read()
    assert 'check_fundamental_hard_filter(sig.get("code", ""), revenue_map, sector=sig.get("sector"))' in sc
    assert 'build_fundamental_profile(sig.get("code", ""), sector=sig.get("sector"))' in sc
    assert '"not_applicable" if chk.get("not_applicable")' in sc
    bt = open(os.path.join(ROOT, "backtester.py"), encoding="utf-8").read()
    assert bt.count("check_fundamental_hard_filter_asof(fund_code, sig_date, sector=fund_sector)") == 2   # 12/20 S12：改以訊號日（決策日）查詢
