"""2026-12-02 使用者回報：「冷門的資料跟熱門的差很多（安泰銀 vs 中信金）、冷門 ETF 搜不到」。
逐項根因與修正（皆不編造數字：來源缺就維持 None）：
1. 銀行業財報（2849 安泰銀、2834 臺企銀、2801 彰銀…）FinMind 不給 Revenue → 整季被丟掉、EPS 全空。
   改：Revenue 缺時用 NetInterestIncome＋NetNonInterestIncome（實測金控 2891／5880 的 Revenue 與兩者相加完全相等）。
2. 新聞：FinMind TaiwanStockNews 一次只回 start_date 那一天，原本只拿到「7 天前那一天」→ 改從今天逐日往回查。
3. 董監持股：官方 t187ap11 是逐人明細，原本找彙總欄位永遠找不到 → 全市場空白。改為董事／監察人本人加總。
4. 上櫃外資持股（新增 tpex_3insti_qfii）、上櫃融資融券（重試＋部分失敗不快取整段）、上櫃獲利品質（TPEx 同格式損益表，僅顯示用）。
5. ETF／ETN：月營收／財報／估值標「不適用」，不再顯示「暫時取不到」。
6. 搜尋：興櫃股票明確提示；Yahoo 沒有的 ETN 用 FinMind 官方日行情補 K 線。
"""
import os
import time

import pytest


def _dash():
    p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "templates", "dashboard.html")
    return open(p, encoding="utf-8").read()


# ───────── 1. 銀行業財報 ─────────
def _fin_rows(per_q):
    rows = []
    for d, kv in per_q.items():
        for t, v in kv.items():
            rows.append({"date": d, "type": t, "value": v})
    return rows


def test_bank_income_uses_net_revenue_when_revenue_missing(monkeypatch):
    import finmind_data as fm
    rows = _fin_rows({
        "2025-09-30": {"NetInterestIncome": 1000.0, "NetNonInterestIncome": 466.0, "IncomeAfterTax": 400.0, "EPS": 0.23},
        "2026-09-30": {"NetInterestIncome": 1100.0, "NetNonInterestIncome": 540.29, "IncomeAfterTax": 453.8, "EPS": 0.23},
    })
    monkeypatch.setattr(fm, "fm_get", lambda *a, **k: {"rows": rows, "ok": True, "stale": False, "error": None})
    o = fm.sec_income("2849")
    assert o["ok"] is True and o["revenue_label"] == "淨收益"
    last = o["latest"]
    assert last["revenue"] == pytest.approx(1640.29) and last["eps"] == 0.23 and last["net"] == 453.8
    assert last["gm"] is None and last["om"] is None          # 銀行業沒有毛利、營益率：留空不猜
    assert last["rev_yoy"] == pytest.approx((1640.29 / 1466 - 1) * 100, abs=0.1)


def test_bank_income_one_side_missing_keeps_eps_but_no_revenue(monkeypatch):
    import finmind_data as fm
    rows = _fin_rows({"2026-09-30": {"NetInterestIncome": 1100.0, "IncomeAfterTax": 453.8, "EPS": 0.23}})
    monkeypatch.setattr(fm, "fm_get", lambda *a, **k: {"rows": rows, "ok": True, "stale": False, "error": None})
    o = fm.sec_income("2849")
    assert o["ok"] is True
    assert o["latest"]["revenue"] is None and o["latest"]["eps"] == 0.23 and o["latest"]["nm"] is None


def test_general_company_revenue_unchanged(monkeypatch):
    import finmind_data as fm
    rows = _fin_rows({"2026-09-30": {"Revenue": 1000.0, "GrossProfit": 600.0, "OperatingIncome": 500.0,
                                     "IncomeAfterTaxes": 400.0, "EPS": 29.43}})
    monkeypatch.setattr(fm, "fm_get", lambda *a, **k: {"rows": rows, "ok": True, "stale": False, "error": None})
    o = fm.sec_income("2330")
    assert "revenue_label" not in o and o["latest"]["gm"] == 60.0 and o["latest"]["om"] == 50.0


def test_revenue_helper_never_guesses():
    import finmind_data as fm
    assert fm._revenue({"Revenue": 5.0}) == (5.0, "revenue")
    assert fm._revenue({"Revenue": 0.0}) == (0.0, "revenue")                 # 官方申報 0 照實呈現，不當缺值
    assert fm._revenue({"NetInterestIncome": 3.0, "NetNonInterestIncome": 2.0}) == (5.0, "bank_net")
    assert fm._revenue({"NetInterestIncome": 3.0, "NetNonInterestIncome": -4.0}) == (-1.0, "bank_net")
    assert fm._revenue({"NetInterestIncome": 3.0}) == (None, None)
    assert fm._revenue({}) == (None, None)


def test_zero_revenue_no_ratio(monkeypatch):
    import finmind_data as fm
    rows = _fin_rows({"2026-09-30": {"Revenue": 0.0, "IncomeAfterTaxes": -5.0, "EPS": -0.1}})
    monkeypatch.setattr(fm, "fm_get", lambda *a, **k: {"rows": rows, "ok": True, "stale": False, "error": None})
    last = fm.sec_income("9999")["latest"]
    assert last["revenue"] == 0.0 and last["nm"] is None and last["eps"] == -0.1


def test_eps_ttm_requires_four_consecutive_quarters(monkeypatch):
    import finmind_data as fm
    q = {d: {"Revenue": 100.0, "EPS": 1.0} for d in ("2025-09-30", "2025-12-31", "2026-03-31", "2026-09-30")}   # 缺 2026Q2
    monkeypatch.setattr(fm, "fm_get", lambda *a, **k: {"rows": _fin_rows(q), "ok": True, "stale": False, "error": None})
    assert fm.sec_income("1234")["eps_ttm"] is None
    q["2026-06-30"] = {"Revenue": 100.0, "EPS": 2.0}
    assert fm.sec_income("1234")["eps_ttm"] == 5.0          # 2025Q4＋2026Q1～Q3 連續四季


# ───────── 2. 新聞逐日往回 ─────────
def test_news_walks_back_day_by_day(monkeypatch):
    import finmind_data as fm
    asked = []
    news_on = {fm._day(-3): [{"date": fm._day(-3) + " 09:00:00", "title": "冷門股新聞", "source": "x", "link": "https://a.example/1"}]}

    def stub(ds, code, start, end=None, ttl=None, force=False):
        assert ds == "TaiwanStockNews" and end is None
        asked.append(start)
        return {"rows": news_on.get(start, []), "ok": True, "stale": False, "error": None}
    monkeypatch.setattr(fm, "fm_get", stub)
    monkeypatch.setattr(fm, "budget_left", lambda: 500)
    o = fm.recent_news("2849")
    assert asked[0] == fm._day(0) and asked[1] == fm._day(-1)          # 從今天開始，不是 7 天前那一天
    assert len(asked) == fm.NEWS_LOOKBACK_DAYS                          # 含今天共 7 個日期
    assert o["ok"] is True and [x["title"] for x in o["items"]] == ["冷門股新聞"]


def test_news_empty_but_checked_is_ok_not_failure(monkeypatch):
    import finmind_data as fm
    monkeypatch.setattr(fm, "fm_get", lambda *a, **k: {"rows": [], "ok": True, "stale": False, "error": None})
    monkeypatch.setattr(fm, "budget_left", lambda: 500)
    o = fm.recent_news("2849")
    assert o["ok"] is True and o["items"] == [] and o["days_checked"] == fm.NEWS_LOOKBACK_DAYS
    assert o["complete"] is True and o["partial"] is False


def test_news_partial_failure_is_not_complete(monkeypatch):
    import finmind_data as fm
    bad = fm._day(-2)
    monkeypatch.setattr(fm, "fm_get", lambda ds, c, st, **k: (
        {"rows": [], "ok": False, "stale": False, "error": "逾時"} if st == bad else {"rows": [], "ok": True, "stale": False, "error": None}))
    monkeypatch.setattr(fm, "budget_left", lambda: 500)
    o = fm.recent_news("2849")
    assert o["ok"] is True and o["complete"] is False and o["partial"] is True   # 不可說「沒有新聞」


def test_news_stale_cache_or_budget_stop_is_not_complete(monkeypatch):
    import finmind_data as fm
    monkeypatch.setattr(fm, "fm_get", lambda *a, **k: {"rows": [], "ok": True, "stale": True, "error": "x"})
    monkeypatch.setattr(fm, "budget_left", lambda: 500)
    assert fm.recent_news("2849")["complete"] is False
    monkeypatch.setattr(fm, "fm_get", lambda *a, **k: {"rows": [], "ok": True, "stale": False, "error": None})
    monkeypatch.setattr(fm, "budget_left", lambda: 10)
    assert fm.recent_news("2849")["complete"] is False                            # 額度提早停止


def test_fm_get_non_json_200_is_failure_not_empty(monkeypatch):
    import finmind_data as fm

    class R:
        status_code = 200

        def json(self):
            raise ValueError("not json")
    monkeypatch.setattr(fm.requests, "get", lambda *a, **k: R())
    monkeypatch.setattr(fm.time, "sleep", lambda *_: None)
    monkeypatch.setattr(fm, "budget_left", lambda: 500)
    monkeypatch.setattr(fm, "_persist_load", lambda key: None)
    monkeypatch.setattr(fm, "_blocked_until", 0)
    fm._cache.pop(("TaiwanStockNews", "9998", "2026-12-01", None), None)
    # 研究頁查詢：非 JSON 當失敗、不快取、不換認證重試
    r = fm.research_call(fm.fm_get, "TaiwanStockNews", "9998", "2026-12-01", force=True)
    assert r["ok"] is False and r["rows"] == []
    assert ("TaiwanStockNews", "9998", "2026-12-01", None) not in fm._cache
    # 選股掃描等非研究呼叫：12/05 站主核准（Codex 抓資料稽核 #7）後也當失敗——
    # 與 HTTP 500、額度保護等其他失敗走同一條 fallback（有舊表回舊表並標 stale，沒有就 ok=False），不快取維護頁
    r2 = fm.fm_get("TaiwanStockNews", "9998", "2026-12-01", force=True)
    assert r2["ok"] is False and r2["rows"] == [] and "格式不符" in r2["error"]
    assert ("TaiwanStockNews", "9998", "2026-12-01", None) not in fm._cache


def test_research_reserve_checked_atomically(monkeypatch):
    import finmind_data as fm
    sent = []
    monkeypatch.setattr(fm.requests, "get", lambda *a, **k: sent.append(1))
    monkeypatch.setattr(fm, "_persist_load", lambda key: None)
    monkeypatch.setattr(fm, "_blocked_until", 0)
    monkeypatch.setattr(fm, "budget_left", lambda: 500)                 # 入口檢查放行
    monkeypatch.setattr(fm, "_calls", fm.deque([fm.time.time()] * (fm.BUDGET - fm.RESEARCH_RESERVE + 1)))
    r = fm.research_call(fm.fm_get, "TaiwanStockPrice", "9997", "2026-12-01", force=True)
    assert r["ok"] is False and not sent                                 # 鎖內再檢查：不送出


def test_news_dataset_start_not_aligned_to_month():
    import finmind_data as fm
    assert "TaiwanStockNews" in fm._ONE_DAY_SETS
    import inspect
    src = inspect.getsource(fm.fm_get)
    assert "if dataset not in _ONE_DAY_SETS:" in src


def test_stock_pack_news_not_listed_as_failed_when_checked(monkeypatch):
    import finmind_data as fm
    ok = {"ok": True, "stale": False, "error": None}
    for k in list(fm.SECTIONS):
        monkeypatch.setitem(fm.SECTIONS, k, (lambda code, _k=k: dict(ok, items=[]) if _k == "news" else dict(ok)))
    monkeypatch.setattr(fm, "sec_indicators", lambda c: dict(ok))
    monkeypatch.setattr(fm, "insights", lambda o: [])
    out = fm.stock_pack("2849")
    assert out["failed"] == []


# ───────── 3. 董監持股 ─────────
def _insider(code, title, name, now, pl="0"):
    return {"出表日期": "1151120", "資料年月": "11510", "公司代號": code, "公司名稱": "x", "職稱": title,
            "姓名": name, "目前持股": now, "設質股數": pl}


def test_board_holding_aggregates_directors_only(monkeypatch):
    import company_info as ci
    tw = [_insider("2330", "董事長本人", "A", "7656724", "1600000"),
          _insider("2330", "董事本人", "國發基金", "1653709980"),
          _insider("2330", "董事之法人代表人", "B", "0"),
          _insider("2330", "獨立董事本人", "C", "126826"),
          _insider("2330", "總經理本人", "A", "7656724", "1600000"),     # 經理人不算董監
          _insider("2330", "副總經理本人", "D", "5204139"),
          _insider("2330", "大股東本人", "E", "999999999")]
    tp = [_insider("1240", "董事長本人", "F", "714925"), _insider("1240", "監察人本人", "G", "100")]
    monkeypatch.setattr(ci, "_get_json", lambda url, **k: tw if "twse" in url else tp)
    monkeypatch.setitem(ci._cache, "profile", {"at": time.time(), "data": {"2330": {"issued_shares": 25932364970.0}}})
    m = ci._build_board_holding_map()
    a = m["2330"]
    assert a["shares"] == 7656724 + 1653709980 + 126826 and a["directors"] == 3 and a["market"] == "TSE"
    assert a["ratio"] == pytest.approx(round(a["shares"] / 25932364970.0 * 100, 2))
    assert a["pledge_pct"] == pytest.approx(round(1600000 / a["shares"] * 100, 2))
    assert a["period"] == "2026-10"
    assert m["1240"]["ratio"] is None and m["1240"]["shares"] == 715025   # 無發行股數：只給股數，不猜比率
    assert m["1240"]["pledge_pct"] == 0.0                                  # 官方寫 0 就是 0


def test_board_holding_missing_value_or_conflict_is_null(monkeypatch):
    import company_info as ci
    rows = [_insider("1111", "董事本人", "A", "100"), _insider("1111", "董事本人", "B", ""),        # 缺持股
            _insider("2222", "董事長本人", "C", "100"), _insider("2222", "董事本人", "C", "300"),    # 同名不同股數
            _insider("3333", "董事長本人", "D", "100", ""),                                          # 缺設質
            _insider("4444", "董事長本人", "E", "100"), _insider("4444", "董事本人", "E", "100")]     # 同一人兼職：算一次
    monkeypatch.setattr(ci, "_get_json", lambda url, **k: rows if "twse" in url else [])
    monkeypatch.setitem(ci._cache, "profile", {"at": time.time(), "data": {}})
    m = ci._build_board_holding_map()
    assert m["1111"]["shares"] is None and m["1111"]["ratio"] is None
    assert m["2222"]["shares"] is None
    assert m["3333"]["shares"] == 100 and m["3333"]["pledge_pct"] is None
    assert m["4444"]["shares"] == 100 and m["4444"]["directors"] == 1


def test_board_holding_uses_latest_period_only(monkeypatch):
    import company_info as ci
    old = dict(_insider("2330", "董事本人", "舊董事", "500"), 資料年月="11509")
    new = dict(_insider("2330", "董事本人", "新董事", "200"), 資料年月="11510")
    monkeypatch.setattr(ci, "_get_json", lambda url, **k: [old, new] if "twse" in url else [])
    monkeypatch.setitem(ci._cache, "profile", {"at": time.time(), "data": {}})
    a = ci._build_board_holding_map()["2330"]
    assert a["shares"] == 200 and a["period"] == "2026-10"                  # 不混期


def test_partial_market_failure_keeps_only_failed_market_old_rows_as_stale(monkeypatch):
    import company_info as ci
    name = "t_partial"
    ci._cache[name] = {"at": 0, "data": {"9999": {"x": 1, "market": "OTC"}, "8888": {"x": 9, "market": "TSE"}},
                       "fetched_at": 123.0}

    def builder():
        ci._mark_partial(name, "上櫃 測試", "OTC")
        return {"2330": {"x": 2, "market": "TSE"}}
    try:
        d = ci._cached(name, builder)
        assert d["2330"] == {"x": 2, "market": "TSE"}
        assert d["9999"] == {"x": 1, "market": "OTC", "stale": True}         # 失敗市場：舊值＋stale
        assert "8888" not in d                                                # 成功市場已消失的代號不會被舊表帶回
        assert time.time() - ci._cache[name]["at"] > ci._TTL - 700          # 10 分鐘後重試，不是 12 小時
        assert ci._cache[name]["fetched_at"] == 123.0                         # 不把整張表的取得時間改成現在
    finally:
        ci._cache.pop(name, None)


# ───────── 4. 上櫃外資持股／融資融券／獲利品質 ─────────
def test_tpex_foreign_holding_parse(monkeypatch):
    import company_info as ci
    rows = [{"Date": "1151201", "Rank": "1", "SecuritiesCompanyCode": "5536", "CompanyName": "聖暉",
             "CurrentlySharesOC/FIHeld": "48918401", "PercentageOfSharesOC/FMIHeld": "39.42%",
             "UpperLimitOfRegulatedInvestment": "100%"}]
    monkeypatch.setattr(ci, "_get_json", lambda url, **k: rows)
    m = ci._build_tpex_foreign_map()
    assert m["5536"] == {"ratio": 39.42, "ceiling": 100.0, "held_shares": 48918401.0, "date": "20261201", "source": "tpex_openapi"}


def test_foreign_holding_twse_first_tpex_fills(monkeypatch):
    import company_info as ci
    monkeypatch.setattr(ci, "_build_twse_foreign_map", lambda: {"2330": {"ratio": 67.5}})
    monkeypatch.setattr(ci, "_build_tpex_foreign_map", lambda: {"5536": {"ratio": 39.4}, "2330": {"ratio": 1.0}})
    m = ci._build_foreign_holding_map()
    assert m["2330"] == {"ratio": 67.5, "market": "TSE"} and m["5536"] == {"ratio": 39.4, "market": "OTC"}


def test_strategy_margin_map_behavior_unchanged(monkeypatch):
    """掃描用的 fetch_margin_short_map：開關關閉時上櫃只打一次（回滾路徑保持原行為）。
    2026-12-02 STRAT-1202-OTCFUND 經使用者核准預設開啟（上櫃重試 3 次），見 test_strategy_otc_fund_opt_in。
    2026-12-03 DATA-1203-SCANFRESH（使用者核准）：任一市場沒取到時只快取 2 分鐘（原本整段 12 小時）。"""
    import fundamentals as f
    import config
    monkeypatch.setattr(config, "OTC_FUNDAMENTALS_IN_SCAN", False)
    calls = []

    class R:
        status_code = 500

        def json(self):
            return {}
    monkeypatch.setattr(f.requests, "get", lambda *a, **k: calls.append(a[0]) or R())
    monkeypatch.setattr(f, "_fetch_twse_margin_short", lambda: {"2330": {"margin_balance": 10.0}})
    monkeypatch.setattr(f, "_fetch_twse_margin_short_web", lambda: {})
    f._cache.pop("margin_short_map", None)
    try:
        m = f.fetch_margin_short_map()
        assert m == {"2330": {"margin_balance": 10.0}} and len(calls) == 1
        assert f._cache_get("margin_short_map") == m                          # 有快取，但上櫃沒取到 → 2 分鐘後重抓
        assert time.time() - f._cache["margin_short_map"]["ts"] > f._TTL_OVERRIDE["margin_short_map"] - 130
    finally:
        f._cache.pop("margin_short_map", None)


def test_display_margin_map_retries_and_short_ttl(monkeypatch):
    import fundamentals as f
    f._cache["margin_short_map_disp"] = {"data": {"5536": {"margin_balance": 1.0}}, "ts": 0}   # 過期的舊表
    seen = []
    monkeypatch.setattr(f, "_fetch_twse_margin_short", lambda: {"2330": {"margin_balance": 10.0}})
    monkeypatch.setattr(f, "_fetch_tpex_margin_short", lambda tries=1: seen.append(tries) or {})
    try:
        m = f.fetch_margin_short_map_display()
        assert seen == [3]
        assert m == {"2330": {"margin_balance": 10.0}}          # 不拿舊值補洞
        ttl = f._TTL_OVERRIDE.get("margin_short_map", f._CACHE_TTL_SEC)
        assert time.time() - f._cache["margin_short_map_disp"]["ts"] > ttl - 130          # 2 分鐘後重抓
    finally:
        f._cache.pop("margin_short_map_disp", None)


def test_tpex_margin_rejects_non_list_json(monkeypatch):
    import fundamentals as f

    class R:
        status_code = 200

        def json(self):
            return {"error": "maintenance"}
    n = []
    monkeypatch.setattr(f.requests, "get", lambda *a, **k: n.append(1) or R())
    assert f._fetch_tpex_margin_short(tries=3) == {} and len(n) == 3


def test_income_rows_maps_tpex_keys(monkeypatch):
    import fundamentals as f

    class R:
        status_code = 200

        def json(self):
            return [{"SecuritiesCompanyCode": "1240", "Year": "115", "Season": "3", "營業收入": "2217728.00"}]
    monkeypatch.setattr(f.requests, "get", lambda *a, **k: R())
    rows = f._income_rows("https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap06_O_ci")
    assert f._parse_common(rows[0]) == ("1240", "115Q3")
    assert f._income_url("ci", "O").endswith("mopsfin_t187ap06_O_ci") and f._income_url("ci", "L").endswith("t187ap06_L_ci")


def test_otc_quality_display_only_strategy_unchanged(monkeypatch):
    import fundamentals as f
    monkeypatch.setattr(f, "fetch_profitability_quality_map", lambda: {})
    monkeypatch.setattr(f, "fetch_profitability_quality_map_otc",
                        lambda: {"5536": {"period": "", "source": "tpex_openapi_ci", "gross_margin_pct": 23.35}})
    assert f.get_profitability_quality("5536") is None                       # 掃描／評分預設不看上櫃（策略不變）
    assert f.get_profitability_quality("5536", include_otc=True)["gross_margin_pct"] == 23.35


def test_twse_quality_map_fetch_unchanged_single_attempt(monkeypatch):
    """上市（策略用）損益表：只打 5 個上市端點、各一次、不碰上櫃。"""
    import fundamentals as f
    urls = []

    class R:
        status_code = 500

        def json(self):
            return []
    monkeypatch.setattr(f.requests, "get", lambda u, **k: urls.append(u) or R())
    f._cache.pop("profitability_quality_map", None)
    try:
        assert f.fetch_profitability_quality_map() == {}
        assert len(urls) == 5 and all("t187ap06_L_" in u for u in urls)
    finally:
        f._cache.pop("profitability_quality_map", None)


def test_strategy_otc_fund_opt_in():
    """2026-12-02 STRAT-1202-OTCFUND（使用者核准）：選股掃描與基本面評分只透過 config.OTC_FUNDAMENTALS_IN_SCAN 納入上櫃；
    shadow 經由 fund_score 共用同一範圍（正式與影子對照口徑一致）；開關不在凍結追蹤清單內。"""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sc = open(os.path.join(root, "scanner.py"), encoding="utf-8").read()
    fs = open(os.path.join(root, "fund_score.py"), encoding="utf-8").read()
    assert "include_otc=_otc_fund" in sc and "include_otc=_otc_fund" in fs
    assert "include_otc=True" not in sc and "include_otc=True" not in fs      # 不寫死，留回滾開關
    assert "include_otc" not in open(os.path.join(root, "shadow.py"), encoding="utf-8").read()
    assert 'sig["data_scope"]' in sc
    import config
    import strategy_version
    assert config.OTC_FUNDAMENTALS_IN_SCAN is True
    assert strategy_version.config_hash()[:12] == "f233cd85a876"


def test_strategy_margin_map_otc_retries_when_enabled(monkeypatch):
    import fundamentals as f
    import config
    monkeypatch.setattr(config, "OTC_FUNDAMENTALS_IN_SCAN", True)
    seen = []
    monkeypatch.setattr(f, "_fetch_twse_margin_short", lambda: {})
    monkeypatch.setattr(f, "_fetch_tpex_margin_short", lambda tries=1: seen.append(tries) or {})
    f._cache.pop("margin_short_map", None)
    try:
        f.fetch_margin_short_map()
        assert seen == [3]
    finally:
        f._cache.pop("margin_short_map", None)


# ───────── 5. ETF 不適用 ─────────
def test_etf_sections_marked_na_and_not_fetched(monkeypatch):
    import finmind_data as fm
    called = []
    ok = {"ok": True, "stale": False, "error": None}
    for k in list(fm.SECTIONS):
        monkeypatch.setitem(fm.SECTIONS, k, (lambda code, _k=k: called.append(_k) or dict(ok, items=[])))
    monkeypatch.setattr(fm, "sec_indicators", lambda c: called.append("indicators") or dict(ok))
    monkeypatch.setattr(fm, "insights", lambda o: [])
    out = fm.stock_pack("00878")
    assert out["is_fund"] is True
    for k in fm._ETF_NA:
        assert out[k]["na"] is True and k not in called
    assert "indicators" not in called and out["failed"] == []
    out2 = fm.stock_pack("020020")
    assert out2["is_fund"] is True


# ───────── 6. 興櫃提示／ETN K 線 ─────────
def test_find_emerging(monkeypatch):
    import company_info as ci
    monkeypatch.setitem(ci._cache, "emerging", {"at": time.time(), "data": {"1260": {"code": "1260", "name": "富味鄉"}}})
    assert ci.find_emerging("1260") == [{"code": "1260", "name": "富味鄉"}]
    assert ci.find_emerging("富味") == [{"code": "1260", "name": "富味鄉"}]
    assert ci.find_emerging("1258") == []


def test_display_ohlcv_never_writes_shared_store(monkeypatch):
    import data_fetcher as dfx
    import finmind_data as fm
    from state_store import store
    rows = [{"date": f"2026-11-{d:02d}", "open": 25, "max": 26, "min": 24, "close": 25.5, "Trading_Volume": 300}
            for d in range(1, 6)]
    monkeypatch.setattr(fm, "fm_get", lambda *a, **k: {"rows": rows, "ok": True, "stale": False, "error": None})
    monkeypatch.setattr(store, "upsert_ohlcv_bars", lambda *a, **k: (_ for _ in ()).throw(AssertionError("不可寫入共用行情表")))
    dfx._DISPLAY_OHLCV.clear()
    o = dfx.display_ohlcv_from_finmind("020020.TW")
    assert o["display_only"] is True and o["bar_count"] == 5 and o["volumes"][0] == 0.3   # 不足 1 張保留小數，不丟棄


def test_listing_master_finds_every_listed_instrument(monkeypatch):
    """使用者：只要是上市櫃就要找得到，跟有沒有成交無關。官方總表含當日無成交者（收盤空白→價格留空）。"""
    import stock_universe as su

    class R:
        def __init__(self, d):
            self.d, self.status_code = d, 200

        def json(self):
            return self.d
    tw = [{"Date": "1151201", "Code": "020020", "Name": "元大台股領航N", "TradeVolume": "2000", "ClosingPrice": "25.64", "Change": "0.6600"},
          {"Date": "1151201", "Code": "00625K", "Name": "富邦上証+R", "TradeVolume": "", "ClosingPrice": "", "Change": "0.0000"}]
    tp = [{"Date": "1151201", "SecuritiesCompanyCode": "2073", "CompanyName": "雄順", "Close": "----", "TradingShares": "0", "Change": "0.00"}]
    monkeypatch.setattr(su.requests, "get", lambda u, **k: R(tw if "twse" in u else tp))
    import company_info
    monkeypatch.setitem(company_info._cache, "profile", {"at": time.time(), "data": {"9999": {"name": "暫停交易公司", "market": "TSE"}}})
    from state_store import store
    monkeypatch.setattr(store, "set_meta", lambda *a, **k: True)
    monkeypatch.setattr(su, "_master", {"at": 0.0, "map": None, "loaded": True, "building": False})
    m = su.listing_master()
    assert m["020020.TW"]["close"] == 25.64 and m["020020.TW"]["quote_date"] == "2026-12-01" and m["020020.TW"]["inst_type"] == "ETN"
    assert m["00625K.TW"]["close"] is None and m["00625K.TW"]["traded_on_quote_date"] is False      # 無成交：不編價格
    assert m["2073.TWO"]["close"] is None and m["2073.TWO"]["market"] == "OTC"
    assert m["9999.TW"]["master_source"] == "company_profile"
    assert su._listing_search("領航", set())[0]["code"] == "020020"
    monkeypatch.setattr(su, "build_full_universe", lambda *a, **k: [])
    monkeypatch.setattr(su, "_ANY_IDX", None)
    assert su.get_stock_info_any("2073.TWO") is None                          # 預設不回（例如 challenger 參考價）
    info = su.get_stock_info_any("2073.TWO", include_inactive=True)
    assert info["from_master"] is True and info["close"] is None


# ───────── 前端 ─────────
def test_dashboard_wiring():
    s = _dash()
    # 12/28：舊版 FinMind 財報卡沒有地方在用，已移除；規則改守現用的個股頁
    assert s.count("inc.revenue_label||'營收'") >= 3                          # 金融業的「營收」用官方報表上的名稱
    assert "Object.entries(bh)" not in s and "董監持股比率<b>" in s           # 不再把 ratio/shares 英文鍵原樣秀出
    assert "ETF、ETN 沒有營收、獲利、本益比，這些項" in s                        # 本來就沒有的項目要說明，不是只留空
    assert "info.from_master" in s and "當日沒有成交" in s
    assert "近期沒有公告或新聞" in s and "return as&&ns?" in s                 # 只有兩邊都確認為空才說沒有
    assert "title=\"${kk} ${v5F((x[kk]||0)/1e8,0)} 億\"" not in s and "(lq.net||0)/1e8" not in s   # 缺值不再顯示 0
    assert "是<b>興櫃</b>股票" in s and "是興櫃股票（尚未上市櫃）" in s
    assert "可能已下市或尚未掛牌" in s


def test_research_denial_does_not_pause_scanner(monkeypatch):
    """研究頁查詢被 FinMind 拒（429）時，不可讓選股掃描共用的暫停開關打開（Codex 第 3 輪）。"""
    import finmind_data as fm

    class R:
        status_code = 429
        text = "{}"

        def json(self):
            return {"status": 429, "msg": "Requests reach the upper limit"}
    monkeypatch.setattr(fm.requests, "get", lambda *a, **k: R())
    monkeypatch.setattr(fm, "_persist_load", lambda key: None)
    monkeypatch.setattr(fm, "_blocked_until", 0)
    monkeypatch.setattr(fm, "_token_bad_until", 0)
    monkeypatch.setattr(fm, "_calls", fm.deque())
    r = fm.research_call(fm.fm_get, "TaiwanStockNews", "9996", "2026-12-01", force=True)
    assert r["ok"] is False and fm._blocked_until == 0 and fm._token_bad_until == 0


def test_reserve_call_respects_research_reserve(monkeypatch):
    import finmind_data as fm
    monkeypatch.setattr(fm, "_blocked_until", 0)
    monkeypatch.setattr(fm, "_calls", fm.deque([fm.time.time()] * (fm.BUDGET - fm.RESEARCH_RESERVE)))
    monkeypatch.setattr(fm, "_calls_persist", lambda: None)
    assert fm.research_call(fm.reserve_call) is False                    # 研究：剩 RESERVE 次不再用
    assert fm.reserve_call() is True                                     # 非研究（掃描）照常


# ── STRAT-1202-OTCFUND（Codex 審查後）：上櫃選股口徑＝單季，不拿累計冒充 ──
def _otc_row(period, rev, gp, oi):
    return {"period": period, "revenue": rev, "gross_profit": gp, "operating_income": oi,
            "gross_margin_pct": round(gp / rev * 100, 2), "operating_margin_pct": round(oi / rev * 100, 2),
            "source": "tpex_openapi_ci"}


def test_otc_strategy_uses_single_quarter_not_cumulative(monkeypatch):
    import fundamentals as f
    from state_store import store
    import uuid
    code = "9O" + uuid.uuid4().hex[:6].upper()          # 每次用新代號：測試資料庫跨次保留快照，避免上一輪留下的 Q1 影響
    monkeypatch.setattr(f, "fetch_profitability_quality_map", lambda: {})
    # 沒有上一季快照：Q2 不拿累計 +3% 冒充本季，單季與評分用營益率都留空
    monkeypatch.setattr(f, "fetch_profitability_quality_map_otc", lambda: {code: _otc_row("2026Q2", 2000, 500, 60)})
    q = f.get_profitability_quality(code, include_otc=True, strategy=True)
    assert q["operating_margin_pct"] is None and q["operating_margin_pct_single_q"] is None
    assert q["operating_margin_pct_cum"] == 3.0
    # 有 Q1 快照：Q1 累計 +100／1000，上半年累計 +60／2000 → Q2 單季 −40／1000 ＝ −4%（累計卻是 +3%，正負相反）
    store.save_quarterly_margin(f"{code}@OTC", "2026Q1", 30.0, 10.0, 1000, 300, 100)
    q = f.get_profitability_quality(code, include_otc=True, strategy=True)
    assert q["operating_margin_pct_single_q"] == -4.0
    assert q["operating_margin_chg"] == round(-4.0 - 10.0, 2)
    # 顯示用（非策略）路徑維持原樣
    d = f.get_profitability_quality(code, include_otc=True)
    assert d["operating_margin_pct"] == 3.0 and d["operating_margin_chg"] is None
    # 上櫃快照與上市快照分開存
    assert store.get_quarterly_margin_snapshot(code, "2026Q2") is None


def test_otc_flag_off_restores_original_margin_cache(monkeypatch):
    import fundamentals as f
    import config
    calls = []
    monkeypatch.setattr(f, "_fetch_twse_margin_short", lambda: {})
    monkeypatch.setattr(f, "_fetch_tpex_margin_short", lambda tries=1: calls.append(tries) or {"5536": {"t": tries}})
    for k in ("margin_short_map", "margin_short_map_otc3"):
        f._cache.pop(k, None)
    try:
        monkeypatch.setattr(config, "OTC_FUNDAMENTALS_IN_SCAN", True)
        assert f.fetch_margin_short_map()["5536"]["t"] == 3
        monkeypatch.setattr(config, "OTC_FUNDAMENTALS_IN_SCAN", False)      # 暖快取下關閉：不沿用重試取得的表
        assert f.fetch_margin_short_map()["5536"]["t"] == 1 and calls == [3, 1]
    finally:
        for k in ("margin_short_map", "margin_short_map_otc3"):
            f._cache.pop(k, None)


def test_scanner_quality_tristate_and_isolation_source():
    src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scanner.py"), encoding="utf-8").read()
    assert "strategy=True" in src and "except Exception as _qe:" in src       # 單檔失敗不中斷其他候選
    assert "elif _is_otc and _otc_fund:" in src
    assert "q is not None and _usable" in src


def test_otc_negative_single_quarter_revenue_not_judged_loss(monkeypatch):
    """Codex 第 2 輪重現：累計營收 2,000→1,900（下修）、累計營業利益 60→70，反推單季營收 −100 → 比率無意義，必須留空。"""
    import uuid
    import fundamentals as f
    from state_store import store
    code = "9N" + uuid.uuid4().hex[:6].upper()
    monkeypatch.setattr(f, "fetch_profitability_quality_map", lambda: {})
    store.save_quarterly_margin(f"{code}@OTC", "2026Q2", 25.0, 3.0, 2000, 500, 60)
    monkeypatch.setattr(f, "fetch_profitability_quality_map_otc", lambda: {code: _otc_row("2026Q3", 1900, 480, 70)})
    q = f.get_profitability_quality(code, include_otc=True, strategy=True)
    assert q["operating_margin_pct_single_q"] is None and q["operating_margin_chg"] is None


def test_otc_partial_row_does_not_overwrite_snapshot(monkeypatch):
    import uuid
    import fundamentals as f
    from state_store import store
    code = "9P" + uuid.uuid4().hex[:6].upper()
    monkeypatch.setattr(f, "fetch_profitability_quality_map", lambda: {})
    store.save_quarterly_margin(f"{code}@OTC", "2026Q1", 30.0, 10.0, 1000, 300, 100)
    row = _otc_row("2026Q1", 1000, 300, 100)
    row["operating_income"] = None                                   # 部分欄位缺漏
    monkeypatch.setattr(f, "fetch_profitability_quality_map_otc", lambda: {code: row})
    f.get_profitability_quality(code, include_otc=True, strategy=True)
    snap = store.get_quarterly_margin_snapshot(f"{code}@OTC", "2026Q1")
    assert snap["cum_operating_income"] == 100                       # 好的快照沒被 NULL 蓋掉


def test_scanner_tristate_rules_source():
    src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scanner.py"), encoding="utf-8").read()
    i = src.index("_q_err = False")
    blk = src[i:i + 4000]
    assert "_otc_map_fn()" in src                                    # 健康旗標對應本輪取數
    assert 'endswith(".TWO")' in blk                                 # 市場別看代號，不靠月營收來源
    assert blk.index("elif _q_err:") < blk.index("elif q is not None:")
    j = blk.index("elif q is not None:")
    assert 'sig["quality_check"] = "unavailable"' in blk[j:j + 300]  # 應涵蓋卻沒有可用值 → unavailable


def test_otc_financial_sector_snapshot_without_gross_profit(monkeypatch):
    """Codex 第 3 輪重現：證券業沒有毛利科目，Q1 收益 1,000、營業利益 100 → 10% 要存檔；Q2 累計 2,000／300 → 單季 20%。"""
    import uuid
    import fundamentals as f
    code = "9F" + uuid.uuid4().hex[:6].upper()
    monkeypatch.setattr(f, "fetch_profitability_quality_map", lambda: {})
    q1 = {"period": "2026Q1", "revenue": 1000, "gross_profit": None, "operating_income": 100,
          "gross_margin_pct": None, "operating_margin_pct": 10.0, "source": "tpex_openapi_bd"}
    monkeypatch.setattr(f, "fetch_profitability_quality_map_otc", lambda: {code: q1})
    assert f.get_profitability_quality(code, include_otc=True, strategy=True)["operating_margin_pct_single_q"] == 10.0
    q2 = dict(q1, period="2026Q2", revenue=2000, operating_income=300, operating_margin_pct=15.0)
    monkeypatch.setattr(f, "fetch_profitability_quality_map_otc", lambda: {code: q2})
    q = f.get_profitability_quality(code, include_otc=True, strategy=True)
    assert q["operating_margin_pct_single_q"] == 20.0 and q["operating_margin_chg"] == 10.0


def test_otc_snapshot_keeps_known_gross_profit(monkeypatch):
    """Codex 第 4 輪重現：同一季先存有效毛利 300，後來的列缺毛利也不得覆寫成空值；Q2 毛利率變動仍可算出。"""
    import uuid
    import fundamentals as f
    from state_store import store
    code = "9G" + uuid.uuid4().hex[:6].upper()
    monkeypatch.setattr(f, "fetch_profitability_quality_map", lambda: {})
    monkeypatch.setattr(f, "fetch_profitability_quality_map_otc", lambda: {code: _otc_row("2026Q1", 1000, 300, 100)})
    f.get_profitability_quality(code, include_otc=True, strategy=True)
    q1_missing_gp = dict(_otc_row("2026Q1", 1000, 300, 100), gross_profit=None, gross_margin_pct=None)
    monkeypatch.setattr(f, "fetch_profitability_quality_map_otc", lambda: {code: q1_missing_gp})
    f.get_profitability_quality(code, include_otc=True, strategy=True)
    assert store.get_quarterly_margin_snapshot(f"{code}@OTC", "2026Q1")["cum_gross_profit"] == 300
    monkeypatch.setattr(f, "fetch_profitability_quality_map_otc", lambda: {code: _otc_row("2026Q2", 2000, 700, 300)})
    q = f.get_profitability_quality(code, include_otc=True, strategy=True)
    assert q["gross_margin_chg"] == 10.0                               # Q1 30% → Q2 單季 40%


def test_otc_revised_report_without_gross_profit_not_mixed(monkeypatch):
    """Codex 第 5 輪重現：Q2 累計營收 2,000→2,500 修正且缺毛利，不可沿用舊版毛利算出假的毛利率季減。"""
    import uuid
    import fundamentals as f
    from state_store import store
    code = "9R" + uuid.uuid4().hex[:6].upper()
    monkeypatch.setattr(f, "fetch_profitability_quality_map", lambda: {})
    store.save_quarterly_margin(f"{code}@OTC", "2026Q1", 30.0, 10.0, 1000, 300, 100)
    store.save_quarterly_margin(f"{code}@OTC", "2026Q2", 35.0, 15.0, 2000, 700, 300)
    revised = dict(_otc_row("2026Q2", 2500, 700, 400), gross_profit=None, gross_margin_pct=None)
    monkeypatch.setattr(f, "fetch_profitability_quality_map_otc", lambda: {code: revised})
    q = f.get_profitability_quality(code, include_otc=True, strategy=True)
    assert q["gross_margin_chg"] is None and q["gross_margin_pct_single_q"] is None
    assert q["operating_margin_pct_single_q"] == 20.0                              # (400−100)/(2500−1000)
    snap = store.get_quarterly_margin_snapshot(f"{code}@OTC", "2026Q2")
    assert snap["cum_revenue"] == 2000 and snap["cum_gross_profit"] == 700         # 原快照不動
