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


def test_commodity_and_currency_assets():
    k = "指數股票型期貨信託基金"
    a = lambda c, n, i: (lambda r: (r["asset"], r["base"]))(ep.classify(c, n, _f(k, i)))
    assert a("00635U", "期元大S&P黃金", "標普高盛黃金ER指數") == ("gold", None)
    assert a("00674R", "期元大S&P黃金反1", "標普高盛黃金ER單日反向1倍指數") == ("gold", "00635U")
    assert a("00642U", "期元大S&P石油", "標普高盛原油ER指數") == ("oil", None)
    assert a("00715L", "期街口布蘭特正2", "標普高盛布蘭特原油ER單日正向2倍指數") == ("oil", None)
    assert a("00683L", "期元大美元指正2", "標普美元ER單日正向2倍指數") == ("usd", "00682U")
    assert a("00706L", "期元大S&P日圓正2", "標普日圓ER單日正向2倍指數") == ("jpy", None)
    assert ep.classify("0050", "元大台灣50", _f("國內成分證券指數股票型基金", "臺灣50指數"))["asset"] is None


def test_bond_type_and_reference_tenor_come_from_the_official_short_name():
    t = lambda n: tuple(ep.bond_type(n).values())
    assert t("元大美債20年") == t("群益25年美債") == t("大華優利美公債20") == ("ust", "ust_30y")
    assert t("元大美債7-10") == ("ust", "ust_10y") and t("富邦美債1-3") == ("ust", "ust_2y") and t("中信美國公債0-1") == ("ust", "ust_3m")
    assert t("元大優息美債") == ("ust", None)                              # 簡稱沒有年期：不猜
    assert t("統一美債10年Aa-A")[0] == t("大華投等美債15Y+")[0] == t("元大投資級公司債")[0] == "corp"
    assert t("凱基美國非投等債") == ("junk", None) and t("群益投等新興公債") == ("em", None) and t("野村10+澳洲公債") == ("other", None)
    assert ep.classify("00679B", "元大美債20年", None)["bond"]["tenor"] == "ust_30y"


def test_drivers_use_the_previous_us_day_and_leave_gaps():
    ax = [f"2026-03-{d:02d}" for d in range(2, 12)]
    etf = [None, 1.0, 1.0, None, 1.0, -1.0, 1.0, -1.0, 1.0, 1.0]
    rate = [[d, 4 + i / 10] for i, d in enumerate(ax)]
    d = ep.drivers(ax, etf, rate, [[ax[0], 32.0], [ax[-6], 32.0], [ax[-1], 31.68]])
    r = d["rows"][0]
    assert r["days"] == 5 and r["from"] == ax[-6] and abs(r["etf"] - ((.99 * 1.01) ** 2 * 1.01 - 1) * 100) < .02
    assert r["rate"] == .5 and d["rate"] == [ax[-2], 4.8] and r["fx"] == -1.0      # 最新殖利率取前一個美國交易日，不取同一天
    s = {x[0]: x[1:] for x in d["series"]}
    assert s[ax[2]][0] is None and s[ax[3]][0] == 0.0 and s[ax[4]][0] == 1.0 and s[ax[0]][1] == 4.0
    old = ep.drivers(ax, etf, [["2026-01-05", 4.0]], [])
    assert old["rate"] is None and old["rows"][0]["rate"] is None                  # 太舊的不拿來當最新
    gap = ep.drivers(ax, etf, [r for r in rate if r[0] != ax[5]], [])
    assert {x[0]: x[2] for x in gap["series"]}[ax[5]] is None                      # 當天沒公布：圖上斷開，不把前一天的數字帶過來
    assert ep.drivers(ax, [None] * 10, [], []) is None


def test_same_index_peers(monkeypatch):
    """12/29：只湊官方指數名稱、類型、倍數都相同的；規模＝單位數×官方淨值，外幣計價不換算；沒有名稱或只有自己就不列。資料虛構。"""
    import etf_info
    import etf_official
    import stock_universe
    tw, lev = "國內成分證券指數股票型基金", "槓桿/反向指數股票型基金"
    funds = {"0091": _f(tw, "測試臺灣 指數"), "0092": _f(tw, "測試台灣指數"), "0093": _f(tw, "測試臺灣指數報酬"), "0094L": _f(lev, "測試臺灣指數"),
             "0095": _f(tw, "測試臺灣指數"), "0096K": _f(tw, "測試臺灣指數"), "0097": _f("主動式", "")}
    monkeypatch.setattr(etf_info, "peek", lambda: {"date": "2026-12-28", "funds": funds})
    monkeypatch.setitem(stock_universe._master, "map", {f"{c}.TW": {"name": n} for c, n in (("0091", "測試一"), ("0092", "測試二"), ("0093", "測試三"), ("0094L", "測試正2"), ("0096K", "測試一美元"))})
    nav = {"0091": 20.0, "0092": 50.0, "0096K": 1.5}

    def attach(items):
        for r in items:
            r.update(nav=nav.get(r["code"]), nav_ccy="USD" if r["code"].endswith("K") else "TWD", nav_date="2026-12-28", fee_12m_pct=.4, premium_pct=None)
        return items
    monkeypatch.setattr(etf_official, "attach", attach)
    L = ep.profile("0091", "測試一", "TSE")["same_index"]
    assert [(r["code"], r["size"]) for r in L] == [("0092", 5000), ("0091", 2000), ("0096K", None)]        # 0095 不在掛牌總表：不列
    assert "units" not in L[0] and L[0]["fee_12m_pct"] == .4
    assert ep.profile("0093", "測試三", "TSE")["same_index"] == [] and ep.profile("0097", "主動", "TSE")["same_index"] == []
    monkeypatch.setitem(stock_universe._master, "map", None)
    assert ep.profile("0091", "測試一", "TSE")["same_index"] == []                                             # 名稱還沒讀到：不列一串代號
