"""#67（2026-12-02）：FinMind 額度不足時，估值／融資融券／外資持股改用證交所、櫃買官方資料補位。
原則：只用官方、只給最新一期（recent_only）、沒有日期就不猜、不產生近一年區間或 5 日變化。"""
import pytest

import official_pack as op

pytestmark = pytest.mark.usefixtures("settled_pack")


def _fake_lists(monkeypatch, table):
    def fake(url, tries=2, **kw):
        for k, v in table.items():
            if url.endswith(k):
                if isinstance(v, Exception):
                    raise v
                return v
        raise RuntimeError("unexpected url " + url)
    monkeypatch.setattr(op, "_get_list", fake)
    op._cache.clear()
    op._MARGIN_CACHE.clear()
    op._VAL_CACHE.clear()


def test_valuation_latest_only(monkeypatch):
    _fake_lists(monkeypatch, {
        "BWIBBU_ALL": [{"Date": "1151201", "Code": "2330", "PEratio": "23.21", "DividendYield": "0.96", "PBratio": "8.45"},
                       {"Date": "1151201", "Code": "9999", "PEratio": "", "DividendYield": "0", "PBratio": "0.00"}],
        "tpex_mainboard_peratio_analysis": [{"Date": "1151202", "SecuritiesCompanyCode": "1240", "PriceEarningRatio": "11.20",
                                             "YieldRatio": "0.97", "PriceBookRatio": "1.58"},
                                            {"Date": "", "SecuritiesCompanyCode": "8888", "PriceEarningRatio": "9",
                                             "YieldRatio": "1", "PriceBookRatio": "1"}]})
    v = op.valuation("2330")
    assert v["ok"] and v["fallback"] == "official" and v["recent_only"] and v["date"] == "2026-12-01"
    assert v["per"] == {"cur": 23.21} and v["pbr"] == {"cur": 8.45} and v["yield"] == 0.96 and v["n_days"] is None
    assert op.valuation("1240")["date"] == "2026-12-02"
    assert op.valuation("9999") is None          # 本益比、淨值比都沒有正值 → 不補
    assert op.valuation("8888") is None          # 沒有日期的列不採用


def test_margin_units_change_and_no_guessed_date(monkeypatch):
    _fake_lists(monkeypatch, {
        "MI_MARGN": [{"股票代號": "2330", "融資今日餘額": "27030", "融資前日餘額": "27790", "融資限額": "6483092",
                      "融券今日餘額": "35", "融券前日餘額": "43"}],
        "tpex_mainboard_margin_balance": [{"Date": "1151201", "SecuritiesCompanyCode": "6488", "MarginPurchaseBalance": "1000",
                                           "MarginPurchaseBalancePreviousDay": "900", "MarginPurchaseQuota": "5000",
                                           "ShortSaleBalance": "50", "ShortSaleBalancePreviousDay": ""}]})
    m = op.margin("2330")
    la = m["latest"]
    assert m["date"] is None and la["date"] is None                       # 證交所 MI_MARGN 未附日期：留空，不猜
    assert la["margin"] == 27030 and la["margin_chg"] == -760 and la["short"] == 35 and la["short_chg"] == -8
    assert la["ratio"] == 0.1 and m["margin_use_pct"] == 0.4 and len(m["days"]) == 1
    o = op.margin("6488")
    assert o["date"] == "2026-12-01" and o["latest"]["short_chg"] is None and o["latest"]["margin_chg"] == 100
    assert op.margin("6488", "TSE") is None                               # 指定上市就不查上櫃


def test_margin_failure_does_not_reuse_undated_old_data(monkeypatch):
    _fake_lists(monkeypatch, {"MI_MARGN": [{"股票代號": "2330", "融資今日餘額": "1", "融資前日餘額": "1",
                                            "融資限額": "", "融券今日餘額": "0", "融券前日餘額": "0"}],
                              "tpex_mainboard_margin_balance": RuntimeError("down")})
    assert op.margin("2330")["latest"]["margin"] == 1
    op._MARGIN_CACHE["TSE"]["at"] -= 10 ** 6                              # 快取過期，之後官方端點都失敗

    def down(url, tries=2, **kw):
        raise RuntimeError("down")
    monkeypatch.setattr(op, "_get_list", down)
    assert op.margin("2330") is None                                       # 沒附日期的舊資料不沿用成「最新」


def test_foreign_hold_official_only(monkeypatch):
    import company_info, time as _t
    data = {"2330": {"ratio": 67.594, "ceiling": 100.0, "date": "20261202", "source": "twse"},
            "1111": {"ratio": 5.0, "date": "20261202", "source": "finmind"},
            "2222": {"ratio": 5.0, "date": None, "source": "tpex_openapi"},
            "3333": {"ratio": 5.0, "date": "20261120", "source": "tpex_openapi", "stale": True}}
    monkeypatch.setitem(company_info._cache, "qfiis", {"at": _t.time(), "data": data})
    monkeypatch.setattr(company_info, "get_foreign_holding", lambda c: (_ for _ in ()).throw(AssertionError("補位不可觸發抓取")))
    f = op.foreign_hold("2330")
    assert f["latest"] == {"date": "2026-12-02", "ratio": 67.59, "limit": 100.0} and f["recent_only"] and "chg5" not in f
    assert op.foreign_hold("1111") is None and op.foreign_hold("2222") is None
    assert op.foreign_hold("3333") is None                                # 抓取失敗沿用的舊快取不當成最新一期


def test_valuation_failure_does_not_reuse_old_data(monkeypatch):
    _fake_lists(monkeypatch, {"BWIBBU_ALL": [{"Date": "1151120", "Code": "2330", "PEratio": "20", "DividendYield": "1", "PBratio": "5"}],
                              "tpex_mainboard_peratio_analysis": []})
    assert op.valuation("2330")["date"] == "2026-11-20"
    op._VAL_CACHE["TSE"]["at"] -= 10 ** 6

    def down(url, tries=2, **kw):
        raise RuntimeError("down")
    monkeypatch.setattr(op, "_get_list", down)
    assert op.valuation("2330") is None


def test_fill_uses_official_and_insights_tolerate_latest_only(monkeypatch):
    import finmind_data as fd
    monkeypatch.setattr(op, "valuation", lambda c: {"ok": True, "fallback": "official", "recent_only": True, "date": "2026-12-01",
                                                    "per": {"cur": 20.0}, "pbr": {"cur": 2.0}, "yield": 3.0, "n_days": None})
    monkeypatch.setattr(op, "margin", lambda c, m=None: {"ok": True, "fallback": "official", "date": None,
                                                         "latest": {"margin": 10, "short": 2, "ratio": 20.0, "margin_chg": 1},
                                                         "days": [{"margin": 10, "short": 2, "margin_chg": 1}]})
    monkeypatch.setattr(op, "foreign_hold", lambda c: None)
    for k in ("income", "balance", "revenue", "dividend"):
        monkeypatch.setitem(op.FALLBACKS, k, lambda c: None)
    monkeypatch.setitem(op.FALLBACKS, "valuation", op.valuation)
    monkeypatch.setitem(op.FALLBACKS, "foreign_hold", op.foreign_hold)
    monkeypatch.setattr(op, "chips", lambda c, m=None: None)
    out = {"valuation": {"ok": False, "error": "quota"}, "margin": {"ok": False, "error": "quota"},
           "foreign_hold": {"ok": False, "error": "quota"}, "chips": {"ok": True}}
    filled = op.fill("2330", out)
    assert set(filled) == {"valuation", "margin"} and out["valuation"]["primary_error"] == "quota"
    assert out["foreign_hold"]["ok"] is False                             # 官方也沒有 → 維持缺漏，不亂補
    ins = fd.insights(out)                                                # 不可因為沒有 pctile 而出錯
    assert not any("本益比" in x["text"] for x in ins)                    # 沒有近一年位置就不說偏高／偏低
    assert any("券資比 20.0%" in x["text"] for x in ins)


def test_frontend_labels_official_fallback():
    import re
    src = open(__file__.rsplit("/tests/", 1)[0] + "/templates/dashboard.html", encoding="utf-8").read()
    assert "if(pv&&v5Num(pv.pctile)!=null&&rsPe()!=null){" in src                   # 風險卡不會出現 undefined 百分位
    assert "官方最新一期${date?' '+v5Md(date):''}" in src and ":'官方最新一期（未附日期）'" in src
    assert "重新整理會重新載入；暫時無法取得歷史時，仍顯示官方資料" in src and "系統會自動重試" not in src
    assert re.search(r"rv\.fallback==='official'", src) and re.search(r"i\.fallback==='official'", src)          # 月營收、損益用官方補位時照實標


def test_valuation_cache_single_flight(monkeypatch):
    """並行請求時只有一個會重抓；較晚完成的舊結果不會覆蓋較新的（Codex 第 2 輪）。"""
    import threading, time as _t
    calls = []

    def slow_map(market):
        calls.append(market)
        _t.sleep(0.2)
        return {"2330": {"date": "2026-12-02", "pe": 25.0, "pb": 8.0, "yield": 1.0, "source": "x"}}
    monkeypatch.setattr(op, "_valuation_map", slow_map)
    op._VAL_CACHE.clear()
    ts = [threading.Thread(target=op.valuation, args=("2330",)) for _ in range(5)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert calls == ["TSE", "OTC"] and op.valuation("2330")["per"] == {"cur": 25.0}


def test_v5_retry_merges_per_section_and_drops_withdrawn_official():
    import os
    src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "templates", "dashboard.html"),
               encoding="utf-8").read()
    assert "o.ok&&o.fallback!=='official'&&nw&&typeof nw==='object'&&!nw.ok&&!nw.na)m[k]=o" in src
    assert "本益比門檻分（≤15 倍 80 分" in src                          # 雷達注解依實際口徑


def test_official_failure_is_shared_briefly_and_fast(monkeypatch):
    """官方端點失敗：短期共用失敗結果，並行請求不重複等待（Codex 第 7 輪）。"""
    calls = []

    def down(url, tries=2, timeout=None, **kw):
        calls.append((url, tries, timeout))
        raise RuntimeError("timeout")
    monkeypatch.setattr(op, "_get_list", down)
    op._VAL_CACHE.clear(); op._MARGIN_CACHE.clear()
    assert op.valuation("2330") is None and op.valuation("2330") is None
    assert len([c for c in calls if "BWIBBU" in c[0]]) == 1                 # 第二次直接用失敗快取
    assert all(c[1] == 1 and c[2] == op._FAST_TIMEOUT for c in calls)       # 不重試、短逾時
    n = len(calls)
    assert op.margin("2330") is None and op.margin("2330") is None
    assert len(calls) - n == 2                                              # 上市＋上櫃各一次，之後共用失敗


def test_foreign_hold_expired_cache_not_used(monkeypatch):
    import company_info
    monkeypatch.setitem(company_info._cache, "qfiis", {"at": 0, "data": {"2330": {"ratio": 1.0, "date": "20261202", "source": "twse"}}})
    assert op.foreign_hold("2330") is None                              # 過期快取不補、也不在請求裡重抓


def test_concurrent_requests_do_not_wait_for_lock(monkeypatch):
    """已有請求在重抓官方資料時，其他請求立即略過，不排隊占名額（Codex 第 8 輪）。"""
    op._VAL_CACHE.clear(); op._MARGIN_CACHE.clear()
    assert op._VAL_LOCK.acquire()
    try:
        monkeypatch.setattr(op, "_valuation_map", lambda m: (_ for _ in ()).throw(AssertionError("不可在等待中重抓")))
        assert op.valuation("2330") is None
    finally:
        op._VAL_LOCK.release()
    assert op._MARGIN_LOCK.acquire()
    try:
        monkeypatch.setattr(op, "_margin_fetch", lambda m: (_ for _ in ()).throw(AssertionError("不可在等待中重抓")))
        assert op.margin("2330") is None
    finally:
        op._MARGIN_LOCK.release()
