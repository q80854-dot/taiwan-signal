"""2026-12-28 不同產業看不同的數字：金融業不看營收年增與毛利率，改看獲利、淨值與損益結構；科目加總對不上官方就不給。"""
import industry_view as iv

# 金額為虛構、只檢查算法；欄名照官方金控表（整排錯位一格）
FH = {"_kind": "fh", "年度": "115", "季別": "3", "利息淨收益": "700", "其他收益及費損淨額": "300", "利息以外淨收益": "1000", "淨收益": "50",
      "呆帳費用、承諾及保證責任準備提存": "100", "保險負債準備淨變動": "400", "營業費用": "450", "繼續營業單位稅前損益": "90",
      "繼續營業單位本期淨利（淨損）": "360", "本期稅後淨利（淨損）": "360", "本期其他綜合損益（稅後淨額）": "-200"}
BK = {"_kind": "basi", "利息淨收益": "600", "利息以外淨損益": "400", "呆帳費用、承諾及保證責任準備提存": "80", "營業費用": "500",
      "繼續營業單位稅前淨利（淨損）": "420", "其他綜合損益（稅後）": "10"}


def test_financial_focus_drops_revenue_and_margin():
    for k, name in (("fh", "金控"), ("basi", "銀行"), ("ins", "保險"), ("bd", "證券期貨")):
        f = iv.focus(k, "金融保險業")
        assert f["name"] == name and f["financial"] and f["why"] and len(f["keys"]) <= 6
        assert not {"revenue_yoy", "gross_margin", "debt_ratio"} & set(f["keys"])
        assert {"revenue_yoy", "gross_margin", "debt_ratio", "cash_flow"} <= set(f["na"])


def test_kind_wins_over_sector_and_general_default():
    assert iv.focus("mim", "化學工業")["type"] == "mim"                     # 官方用異業格式申報：沒有毛利
    assert "revenue_mom" in iv.focus("ci", "建材營造")["na"]
    g = iv.focus("ci", "沒見過的產業")
    assert g["why"] is None and "revenue_yoy" in g["keys"] and not g["financial"]


def test_fh_shifted_columns_and_bank():
    s = iv.structure("fh", FH, 4000)
    assert s["parts"] == {"interest": 700, "other": 300, "total": 1000, "provision": 50, "ins_reserve": 100, "opex": 400, "pretax": 450}
    assert (s["interest_share"], s["cost_income"], s["provision_share"], s["oci"], s["oci_equity"]) == (70.0, 40.0, 5.0, -200, -5.0)
    b = iv.structure("basi", BK)
    assert (b["interest_share"], b["cost_income"], b["provision_share"], b["oci_equity"]) == (60.0, 50.0, 8.0, None)


def test_not_reconciled_or_negative_gives_nothing():
    assert iv.parts("basi", {**BK, "營業費用": "300"}) is None               # 加總和官方稅前差很多：不給
    assert iv.parts("fh", {**FH, "淨收益": "70"}) is None
    neg = iv.structure("basi", {**BK, "利息淨收益": "1100", "利息以外淨損益": "-100"})
    assert neg["interest_share"] is None and neg["cost_income"] == 50.0     # 其中一項是負的：占比沒有意義
    assert iv.structure("ci", {"營業收入": "1"}) is None


def test_statement_saves_financial_fields():
    import official_pack as op
    s = op._statement("income", FH)
    assert s["period"] == "2026Q3" and (s["interest"], s["provision"], s["ins_reserve"], s["opex"], s["oci"]) == (700, 50, 100, 400, -200)
    ins = {"_kind": "ins", "年度": "115", "季別": "3", "本期淨利（淨損）": "88", "基本每股盈餘（元）": "1.1"}
    assert op._statement("income", ins)["net_parent"] == 88                  # 沒有非控制權益：全部屬於母公司
    assert op._statement("income", {**ins, "淨利（淨損）歸屬於非控制權益": "5"})["net_parent"] is None


def test_not_used_by_scoring():
    import pathlib
    root = pathlib.Path(__file__).resolve().parents[1]
    for f in ("fund_score.py", "scanner.py", "signal_engine.py", "risk_manager.py"):
        assert "industry_view" not in (root / f).read_text(encoding="utf-8")
