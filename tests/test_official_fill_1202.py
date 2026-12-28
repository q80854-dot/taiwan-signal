"""2026-12-02 使用者：「要能自動偵測，有缺漏就趕快用另一個（官方、權威）資料補上，不要一直空著；不要亂補」。
個股研究 FinMind 區塊抓不到時，official_pack 用證交所／櫃買官方 OpenAPI 補位；只補官方有的，口徑照實標示。"""
import os

import pytest


class R:
    def __init__(self, data, status=200):
        self.d, self.status_code = data, status

    def json(self):
        return self.d


INC_TPEX = [{"Date": "1151202", "Year": "115", "Season": "3", "SecuritiesCompanyCode": "4126", "CompanyName": "太醫",
             "營業收入": "1852100.00", "營業毛利（毛損）淨額": "611077.00", "營業利益（損失）": "400929.00",
             "本期淨利（淨損）": "342379.00", "基本每股盈餘（元）": "4.72"}]
INC_BANK = [{"年度": "115", "季別": "3", "公司代號": "2849", "公司名稱": "安泰銀", "利息淨收益": "3000000",
             "利息以外淨損益": "1974714", "本期淨利（淨損）": "1513324", "基本每股盈餘（元）": "0.77"}]
BAL = [{"年度": "115", "季別": "3", "公司代號": "2010", "資產總計": "23686466.00", "負債總計": "10266308.00",
        "權益總計": "13420158.00", "流動資產": "15120884.00", "流動負債": "8197008.00", "每股參考淨值": "20.09"}]
TPEX_3I = [{"Date": "1151202", "SecuritiesCompanyCode": "5536",
            "Foreign Investors include Mainland Area Investors (Foreign Dealers excluded)-Difference": "-57048",
            "ForeignDealers-Difference": "0", "SecuritiesInvestmentTrustCompanies-Difference": "65959",
            "Dealers-Difference": "-5470", "TotalDifference": "3441"}]


def _route(url, **k):
    if "t187ap06_O_ci" in url:
        return R(INC_TPEX)
    if "t187ap06_L_basi" in url:
        return R(INC_BANK)
    if "t187ap07_L_ci" in url:
        return R(BAL)
    if "tpex_3insti_daily_trading" in url:
        return R(TPEX_3I)
    return R([], 200)


@pytest.fixture(autouse=True)
def _fresh(settled_pack, monkeypatch):
    import official_pack as op
    op._cache.clear()
    monkeypatch.setattr(op.requests, "get", _route)
    monkeypatch.setattr(op.time, "sleep", lambda *_: None)
    yield
    op._cache.clear()


def test_income_official_is_ytd_cumulative_in_yuan():
    import official_pack as op
    v = op.income("4126")
    assert v["fallback"] == "official" and v["cumulative"] is True and v["quarters_in_ytd"] == 3
    assert v["quarters"] == [] and v["eps_ttm"] is None                    # 累計數字不冒充逐季或近四季
    y = v["ytd"]
    assert y["date"] == "2026-09-30" and y["revenue"] == 1852100000.0 and y["eps"] == 4.72   # 千元 ×1000
    assert y["gm"] == pytest.approx(33.0, abs=0.05) and "櫃買中心" in v["source"]


def test_income_bank_uses_net_revenue():
    import official_pack as op
    v = op.income("2849")
    assert v["revenue_label"] == "淨收益" and v["ytd"]["revenue"] == 4974714000.0 and v["ytd"]["gm"] is None


def test_balance_ratios_and_no_guessed_quick_ratio():
    import official_pack as op
    v = op.balance("2010")
    L = v["latest"]
    assert L["debt_ratio"] == pytest.approx(43.3, abs=0.05) and L["current_ratio"] == pytest.approx(184.5, abs=0.05)
    assert L["quick_ratio"] is None and L["cash"] is None                  # 官方簡表沒有存貨與現金 → 留空


def test_chips_tpex_latest_day_in_lots(monkeypatch):
    import official_pack as op
    v = op.chips("5536", "OTC")
    d = v["days"][-1]
    # 外資口徑與上市 T86 一致（不含外資自營商），外資自營商另列
    assert d == {"date": "2026-12-02", "foreign": -57, "trust": 66, "dealer": -5, "total": 3, "foreign_dealer": 0, "gap": 0}   # gap＝官方合計減各項，0 代表對得起來
    assert "櫃買中心" in v["source"]


def test_chips_tse_from_official_t86_archive(monkeypatch):
    import official_pack as op
    from state_store import store
    # inst_daily 存檔本來就是「張」（data_fetcher._lots 已換算），補位不可再除以 1,000（Codex 最終審查）
    # 12/16：原本用 11/28（週六）當交易日；近 5 日合計改為要求交易日曆連續後，改用實際交易日 11/25、26、27、30
    rows = [{"trade_date": f"2026-11-{d:02d}", "foreign_net": 2000, "trust_net": -500, "total_net": 1700} for d in (25, 26, 27, 30)]
    rows += [{"trade_date": "2026-12-01", "foreign_net": 2000, "trust_net": -500, "total_net": 1700},
             {"trade_date": "2026-12-02", "foreign_net": -1000, "trust_net": 0, "total_net": -900}]
    monkeypatch.setattr(store, "get_inst_since", lambda since, code=None: rows)
    v = op.chips("2330", "TSE")
    assert v["days"][-1] == {"date": "2026-12-02", "foreign": -1000, "trust": 0, "dealer": 100, "total": -900}
    assert v["sum5"]["total"] == 1700 * 4 - 900 and v["sum20"] is None     # 未滿 20 日不湊 20 日合計


def test_chips_gap_in_archive_no_sum5_and_streak_stops(monkeypatch):
    """12/16 系統審查：資料庫中間缺一個交易日（12/10）時，不產生近 5 日合計，連續天數停在缺口。"""
    import official_pack as op
    from state_store import store
    ds = ["2026-12-03", "2026-12-04", "2026-12-07", "2026-12-08", "2026-12-09", "2026-12-11", "2026-12-14", "2026-12-15"]
    rows = [{"trade_date": d, "foreign_net": 100, "trust_net": 10, "total_net": 120} for d in ds]
    monkeypatch.setattr(store, "get_inst_since", lambda since, code=None: rows)
    v = op.chips("2330", "TSE")
    assert v["sum5"] is None                                    # 最後 5 筆跨過 12/10 缺口
    assert v["streak"]["foreign"] == 3                          # 12/11、12/14、12/15，不跨缺口算成 8 天


def test_chips_one_day_no_period_sums():
    import official_pack as op
    v = op.chips("5536", "OTC")
    assert len(v["days"]) == 1 and v["sum5"] is None and v["sum20"] is None and v["streak"] is None   # 1 天不冒充 5 日


def test_revenue_official_latest_month(monkeypatch):
    import official_pack as op
    import fundamentals
    monkeypatch.setattr(fundamentals, "fetch_monthly_revenue_map",
                        lambda: {"5536": {"revenue": 5108342, "yoy_pct": 59.555, "mom_pct": -7.352, "cum_yoy_pct": 30.04, "period": "11510"}})
    v = op.revenue("5536")
    assert v["months"] == [{"ym": "2026-10", "revenue": 5108342000, "yoy": 59.6, "mom": -7.4}] and v["ytd_yoy"] == 30.0


def test_stale_tpex_dividend_table_not_used():
    src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "official_pack.py"), encoding="utf-8").read()
    i = src.index("def _dividend_map()")
    assert "mopsfin_t187ap39_O\")" not in src[i:i + 900]                    # 櫃買股利表停在 2021 年，不採用


def test_stock_pack_fills_failed_sections_and_records_gaps(monkeypatch):
    import finmind_data as fm
    import official_pack as op
    bad = {"ok": False, "stale": False, "error": "FinMind 暫停請求中（額度或維護）"}
    for k in list(fm.SECTIONS):
        monkeypatch.setitem(fm.SECTIONS, k, (lambda code, _k=k: dict(bad)))
    monkeypatch.setattr(fm, "sec_indicators", lambda c: dict(bad))
    monkeypatch.setattr(fm, "insights", lambda o: [])
    monkeypatch.setattr(op, "FALLBACKS", {"income": lambda c: {"ok": True, "fallback": "official", "ytd": {}},
                                          "balance": lambda c: None, "revenue": lambda c: None, "dividend": lambda c: None})
    monkeypatch.setattr(op, "chips", lambda c, m=None: None)
    op._EVENTS.clear()
    out = fm.stock_pack("4126")
    assert out["income"]["fallback"] == "official" and out["income"]["primary_error"].startswith("FinMind")
    assert out["filled_official"] == ["income"] and "income" not in out["failed"]
    assert out["retry_after"] == 60                                          # 前端據此 1 分鐘後自動重抓
    st = op.stats(3600)
    assert st["packs"] == 1 and st["sections"]["income"]["filled"] == 1 and st["packs_with_missing"] == 1


def test_frontend_auto_retry_and_labels():
    p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "templates", "dashboard.html")
    s = open(p, encoding="utf-8").read()
    assert "fm.retry_after&&n<3" in s and "'?r='+n" in s                    # 自動重試最多 3 次、避開快取
    assert "inc.fallback==='official'&&inc.ytd" in s and "前 ${nq} 季累計" in s
    assert "rv.fallback==='official'" in s


def test_health_reports_data_completeness():
    src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "health.py"), encoding="utf-8").read()
    assert "個股研究資料完整度" in src and "official_pack.stats(3600)" in src


def test_cached_meta_marks_stale_with_the_data_it_returns(monkeypatch):
    """Codex 第 4 輪：過期標示必須和這次回傳的資料一起決定（不讀另一份全域狀態）。"""
    import official_pack as op
    monkeypatch.setattr(op, "_cache", {})
    d, m = op._cached_meta("k", 100, lambda: {"a": 1})
    assert d == {"a": 1} and m == {"stale": False}
    op._cache["k"]["at"] -= 1000                      # 過期 → 重抓失敗 → 沿用舊資料並標過期（附原取得時間）
    at = int(op._cache["k"]["at"])
    d2, m2 = op._cached_meta("k", 100, lambda: (_ for _ in ()).throw(RuntimeError("down")))
    assert d2 == {"a": 1} and m2 == {"stale": True, "fetched_at": at}
    # Codex 第 7 輪 #2：失敗後 _PARTIAL_TTL 內不重抓，直接沿用（仍標過期、原取得時間不變）
    d2b, m2b = op._cached_meta("k", 100, lambda: {"a": 9})
    assert d2b == {"a": 1} and m2b == {"stale": True, "fetched_at": at}
    op._cache["k"]["retry_at"] = 0                    # 重試時間到
    d3, m3 = op._cached_meta("k", 100, lambda: {"a": 2})   # 恢復 → 新資料、不過期
    assert d3 == {"a": 2} and m3 == {"stale": False}
    assert op._cached_meta("none", 100, lambda: None) == ({}, {"stale": False})


def test_chips_tse_data_not_marked_by_tpex_cache(monkeypatch):
    """上市 T86 資料不可帶上櫃快取的過期標示。"""
    import official_pack as op
    from state_store import store
    rows = [{"trade_date": f"2026-12-0{i}", "foreign_net": 1, "trust_net": 1, "total_net": 3} for i in range(1, 6)]
    monkeypatch.setattr(store, "get_inst_since", lambda since, code: rows)
    monkeypatch.setattr(op, "_cache", {"tpex_inst": {"at": 0, "data": {"2330": {"date": "2026-12-05"}}}})
    monkeypatch.setattr(op, "_tpex_inst_map", lambda: (_ for _ in ()).throw(RuntimeError("down")))
    out = op.chips("2330", "TSE")
    assert out["stale"] is False and out["n_days"] == 5
    x = op.chips("6488", "OTC")
    assert x is None                                  # 櫃買舊資料沒有這檔 → 不產生


def test_chips_tpex_stale_marker(monkeypatch):
    import official_pack as op
    day = {"date": "2026-12-04", "foreign": 1, "trust": 1, "dealer": 1, "total": 3}
    monkeypatch.setattr(op, "_cache", {"tpex_inst": {"at": 1000, "data": {"6488": day}}})
    monkeypatch.setattr(op, "_tpex_inst_map", lambda: (_ for _ in ()).throw(RuntimeError("down")))
    out = op.chips("6488", "OTC")
    assert out["stale"] is True and out["fetched_at"] == 1000 and out["days"] == [day]


def test_tpex_lots_round_half_away_from_zero():
    import official_pack as op
    assert [op._lots_half_up(x) for x in (500, -500, 1499, 1500, -1500, 0)] == [1, -1, 1, 2, -2, 0]


def test_fin_map_keeps_old_partition_on_partial_failure(monkeypatch):
    """Codex 第 5 輪：櫃買某分區這次抓不到，不可讓上市成功的新資料整包抹掉櫃買舊資料；沿用的列要標過期。"""
    import official_pack as op
    old = {"6488": {"公司代號": "6488", "_kind": "ci", "_market": "O"}, "2330": {"公司代號": "2330", "_kind": "ci", "_market": "L"}}
    monkeypatch.setattr(op, "_cache", {"income": {"at": 1234.0, "data": old}})

    def rows(kind, table, market):
        if market == "O" and kind == "ci":
            return None                                   # 這個分區失敗
        if market == "L" and kind == "ci":
            return [{"公司代號": "2330", "營業收入": "1"}]
        return []
    monkeypatch.setattr(op, "_fin_rows", rows)
    m = op._income_map()
    assert m["2330"]["營業收入"] == "1" and "_stale_at" not in m["2330"]
    assert m["6488"]["_stale_at"] == 1234.0
    assert op._row_st(m["6488"], {"stale": False}) == {"stale": True, "fetched_at": 1234}
