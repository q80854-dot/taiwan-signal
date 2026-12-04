"""2026-12-03（會計稽核 P0-1/P0-2）：
1) 證交所金控損益表（t187ap06_*_fh）欄名錯位一格：用帳務恆等式辨識，稅前淨利率要是 稅前/淨收益（2881 約 61.9%），不是 所得稅/淨收益（9.4%）。
2) 保險業 IFRS 17 後營收/成本欄不具傳統意義：毛利率、營益率不計算（不顯示怪數字、不進評分）。"""
import fundamentals as f

# 2881 富邦金 115Q3 官方原始列（千元），https://openapi.twse.com.tw/v1/opendata/t187ap06_L_fh
FUBON = {"利息淨收益": "170698220.00", "其他收益及費損淨額": "72420106.00", "利息以外淨收益": "243118326.00",
         "淨收益": "9581887.00", "呆帳費用、承諾及保證責任準備提存": "24481711.00", "保險負債準備淨變動": "58444290.00",
         "營業費用": "150610438.00", "繼續營業單位稅前損益": "22765519.00",
         "繼續營業單位本期淨利（淨損）": "127844919.00", "本期稅後淨利（淨損）": "127844919.00"}
# 2889 國票金：呆帳欄空白
BILLS = {"利息淨收益": "1616072.00", "其他收益及費損淨額": "9488932.00", "利息以外淨收益": "11105004.00",
         "淨收益": "588110.00", "呆帳費用、承諾及保證責任準備提存": "", "保險負債準備淨變動": "5085169.00",
         "營業費用": "5431725.00", "繼續營業單位稅前損益": "492602.00",
         "繼續營業單位本期淨利（淨損）": "4939123.00", "本期稅後淨利（淨損）": "4939123.00"}


def test_fh_shifted_layout_detected():
    x = f.fh_income_fields(FUBON)
    assert x["layout"] == "shifted"
    assert round(x["pretax"] / x["revenue"] * 100, 1) == 61.9
    assert x["net"] == 127844919.0
    y = f.fh_income_fields(BILLS)
    assert y and round(y["pretax"] / y["revenue"] * 100, 1) == 48.9


def test_fh_normal_layout_and_garbage():
    ok = {"利息淨收益": "100", "利息以外淨收益": "50", "淨收益": "150", "呆帳費用、承諾及保證責任準備提存": "10",
          "保險負債準備淨變動": "", "營業費用": "60", "繼續營業單位稅前損益": "80",
          "繼續營業單位本期淨利（淨損）": "68", "本期稅後淨利（淨損）": "68"}
    assert f.fh_income_fields(ok)["layout"] == "normal"
    bad = dict(ok, 淨收益="999")
    assert f.fh_income_fields(bad) is None           # 兩種排法都對不上 → 不猜


def test_insurance_margins_not_applicable(monkeypatch):
    row = {"公司代號": "2851", "年度": "115", "季別": "3", "營業收入": "1846601", "營業成本": "6781149",
           "營業費用": "-504691", "營業利益（損失）": "8123059", "本期淨利（淨損）": "7015380"}
    monkeypatch.setattr(f, "_income_rows", lambda *a, **k: [row])
    out = f._fetch_twse_income_statement_ins("L")
    r = next(iter(out.values()))
    assert r["gross_margin_pct"] is None and r["operating_margin_pct"] is None
    assert "IFRS 17" in r["margins_na"]
