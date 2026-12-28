# -*- coding: utf-8 -*-
"""12/28 ETF 怎麼運作：槓桿、反向、期貨型不能當一般 ETF 看；倍數讀官方簡稱，比較只用連續的官方收盤。"""
import etf_profile as ep


def _f(kind, index):
    return {"kind": kind, "index": index, "listed": "2014-10-31", "units": 100}


def test_multiple_and_reference_index():
    lev = "槓桿/反向指數股票型基金"
    c = ep.classify("00631L", "元大台灣50正2", _f(lev, "臺灣50指數"))
    assert (c["cat"], c["mult"], c["base"]) == ("lev", 2, "0050")
    c = ep.classify("00664R", "國泰臺灣加權反1", _f(lev, "臺灣證券交易所發行量加權股價日報酬反向一倍指數"))
    assert (c["mult"], c["base"]) == (-1, "taiex")
    assert ep.classify("00691R", "兆豐藍籌反一", _f(lev, "藍籌30反向一倍指數"))["mult"] == -1
    assert ep.classify("00704L", "台新MSCI台灣正2", _f(lev, "MSCI台灣正向2倍指數"))["base"] is None
    assert ep.classify("00671R", "富邦NASDAQ 反1", None)["mult"] == -1
    assert ep.classify("00999L", "看不出倍數", None)["mult"] is None
    c = ep.classify("00635U", "期元大S&P黃金", _f("指數股票型期貨信託基金", "標普高盛黃金ER指數"))
    assert (c["cat"], c["mult"]) == ("fut", None)
    assert ep.classify("0050", "元大台灣50", _f("國內成分證券指數股票型基金", "臺灣50指數"))["mult"] is None


def test_compare_compounds_daily_moves_and_shows_the_gap():
    ax = [f"2026-01-{d:02d}" for d in range(1, 8)]
    c = ep.compare(ax, [None, 20.0, -20.0, 20.0, -20.0, 20.0, -20.0], [None, 10.0, -10.0, 10.0, -10.0, 10.0, -10.0], 2)
    r = c["rows"][0]
    assert r["days"] == 5 and c["date"] == ax[-1]
    b, e = (.9 * 1.1) ** 2 * .9 - 1, (.8 * 1.2) ** 2 * .8 - 1
    assert abs(r["base"] - b * 100) < .01 and abs(r["etf"] - e * 100) < .01 and abs(r["gap"] - (e - 2 * b) * 100) < .02
    assert c["series"][0] == [ax[1], 0.0, 0.0] and c["series"][-1][1:] == [r["etf"], r["times"]]


def test_missing_days_are_never_skipped():
    ax = [f"2026-02-{d:02d}" for d in range(1, 28)]
    e, b = [1.0] * 27, [.5] * 27
    e[-1] = None                                         # 今天還沒有：比到前一天
    assert ep.compare(ax, e, b, 2)["date"] == ax[-2]
    e[-10] = None                                        # 中間缺一天：20 日不算，5 日還能算
    assert [r["days"] for r in ep.compare(ax, e, b, 2)["rows"]] == [5]
    e[-4] = None
    assert ep.compare(ax, e, b, 2) is None


def test_profile_reads_stored_data_only(monkeypatch):
    import etf_info
    import ui_data as ud
    monkeypatch.setattr(etf_info, "get_info", lambda: (_ for _ in ()).throw(AssertionError("不可連外")))
    monkeypatch.setattr(etf_info, "peek", lambda: {"date": "2026-12-28", "funds": {"00663L": _f("槓桿/反向指數股票型基金", "臺灣證券交易所發行量加權股價日報酬正向兩倍指數")}})
    ds = [f"2026-11-{d:02d}" for d in range(1, 29)]
    monkeypatch.setattr(ud, "_taiex", lambda b=None: ([(d, 100 * 1.01 ** i) for i, d in enumerate(ds)], False))
    monkeypatch.setattr(ud, "_owner", lambda: False)
    monkeypatch.setattr(ep, "_daily", lambda tk, ax, own: [2.0] * len(ax))
    p = ep.profile("00663L", "國泰臺灣加權正2", "TSE")
    assert p["base_name"] == "加權指數" and [r["days"] for r in p["compare"]["rows"]] == [5, 20] and p["compare"]["rows"][0]["gap"] > 0
    assert [x["l"] for x in p["links"]] == ["證交所：ETF 商品資訊"]
    q = ep.profile("00704L", "台新MSCI台灣正2", "TSE")
    assert q["compare"] is None and q["why"] == "no_index"


def test_links_only_for_known_pages():
    assert [x["u"] for x in ep.links("00631L", "元大台灣50正2", "TSE")][0] == "https://www.yuantaetfs.com/product/detail/00631L/ratio"
    assert ep.links("00679B", "元大美債20年", "OTC")[0]["l"].startswith("元大") and ep.links("00999B", "測試", "OTC") == []
