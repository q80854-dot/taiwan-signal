import time

import finmind_data as fm
import taifex as tf


def _fake(monkeypatch, table):
    """table: {dataset: rows 或 (rows, data_id 過濾不用)}；fm_get 直接回傳。"""
    def g(dataset, data_id=None, start=None, end=None, ttl=None, force=False):
        rows = table.get(dataset if not data_id else (dataset, data_id), table.get(dataset, []))
        return {"rows": rows, "ok": bool(rows), "stale": False, "fetched_at": time.time(), "error": None}
    monkeypatch.setattr(fm, "fm_get", g)


class _Resp:
    def __init__(self, j, code=200): self._j, self.status_code = j, code
    def json(self): return self._j


def test_fm_get_caches_and_falls_back_to_stale(monkeypatch):
    fm._cache.clear(); fm._calls.clear(); fm._blocked_until = 0
    n = {"c": 0}
    def get(url, params=None, headers=None, timeout=0):
        n["c"] += 1
        if n["c"] == 1:
            return _Resp({"status": 200, "data": [{"date": "2026-10-08", "close": 1}]})
        raise RuntimeError("boom")
    monkeypatch.setattr(fm.requests, "get", get)
    monkeypatch.setattr(fm.time, "sleep", lambda s: None)
    a = fm.fm_get("TaiwanStockPrice", "2330", "2026-10-01")
    assert a["ok"] and not a["stale"] and n["c"] == 1
    b = fm.fm_get("TaiwanStockPrice", "2330", "2026-10-01")           # 命中快取，不再請求
    assert b["rows"] == a["rows"] and n["c"] == 1
    c = fm.fm_get("TaiwanStockPrice", "2330", "2026-10-01", force=True)  # 請求失敗 → 沿用舊資料並標記 stale
    assert c["ok"] and c["stale"] and c["rows"] == a["rows"] and c["error"]


def test_fm_get_budget_guard(monkeypatch):
    fm._cache.clear(); fm._blocked_until = 0
    fm._calls.clear(); fm._calls.extend([time.time()] * fm.BUDGET)
    monkeypatch.setattr(fm.requests, "get", lambda *a, **k: (_ for _ in ()).throw(AssertionError("不該對外請求")))
    r = fm.fm_get("TaiwanStockPER", "2330", "2026-01-01")
    assert not r["ok"] and "額度" in r["error"]
    fm._calls.clear()


def test_fm_get_quota_response_pauses(monkeypatch):
    fm._cache.clear(); fm._calls.clear(); fm._blocked_until = 0
    monkeypatch.setattr(fm.requests, "get", lambda *a, **k: _Resp({"status": 402, "msg": "Requests reach the upper limit"}, 402))
    r = fm.fm_get("TaiwanStockNews", "2330", "2026-10-01")
    assert not r["ok"] and fm._blocked_until > time.time()
    fm._blocked_until = 0


def test_price_bars_skip_zero_volume_and_newer(monkeypatch):
    _fake(monkeypatch, {"TaiwanStockPrice": [
        {"date": "2026-10-07", "open": 10, "max": 11, "min": 9, "close": 10.5, "Trading_Volume": 5_000_000},
        {"date": "2026-10-08", "open": 10.5, "max": 12, "min": 10, "close": 11, "Trading_Volume": 8_000_000},
        {"date": "2026-10-12", "open": 0, "max": 0, "min": 0, "close": 0, "Trading_Volume": 0}]})
    bars, _ = fm.price_bars("2330")
    assert [b["date"] for b in bars] == ["2026-10-07", "2026-10-08"] and bars[-1]["volume"] == 8000
    assert [b["date"] for b in fm.newer_bars("2330", "2026-10-07")] == ["2026-10-08"]
    d = {"dates": ["2026-10-07"], "opens": [10], "highs": [11], "lows": [9], "closes": [10.5], "volumes": [5000]}
    assert fm.append_to_series(d, "2330") == 1 and d["dates"][-1] == "2026-10-08" and len(d["closes"]) == 2


def test_futures_inst_equivalent(monkeypatch):
    def row(who, lo, sh, d="2026-10-08"):
        return {"date": d, "institutional_investors": who, "long_open_interest_balance_volume": lo,
                "short_open_interest_balance_volume": sh}
    _fake(monkeypatch, {
        ("TaiwanFuturesInstitutionalInvestors", "TX"): [row("外資", 11000, 91000), row("投信", 100, 50), row("自營商", 4000, 4500)],
        ("TaiwanFuturesInstitutionalInvestors", "MTX"): [row("外資", 8000, 4000), row("投信", 0, 0), row("自營商", 0, 0)],
        ("TaiwanFuturesInstitutionalInvestors", "TMF"): [row("外資", 1000, 21000), row("投信", 0, 0), row("自營商", 0, 0)]})
    r = fm.futures_inst()
    f = r["items"]["外資及陸資"]
    assert r["date"] == "2026-10-08" and f["tx_net_oi"] == -80000
    assert f["equiv_net_oi"] == round(-80000 + 4000 * 0.25 - 20000 * 0.05)
    assert r["items"]["投信"]["equiv_net_oi"] == 50


def test_futures_inst_incomplete_day_is_ignored(monkeypatch):
    _fake(monkeypatch, {("TaiwanFuturesInstitutionalInvestors", "TX"): [
        {"date": "2026-10-12", "institutional_investors": "外資", "long_open_interest_balance_volume": 1, "short_open_interest_balance_volume": 1}]})
    assert fm.futures_inst()["ok"] is False


def test_futures_inst_missing_tx_for_one_identity_is_ignored(monkeypatch):
    """三大法人都有、但其中一個身份別缺大台列：原本大台口數會是假的 0（Codex 12/08 第 8 輪）。"""
    def row(who, lo, sh, d="2026-10-08"):
        return {"date": d, "institutional_investors": who, "long_open_interest_balance_volume": lo,
                "short_open_interest_balance_volume": sh}
    _fake(monkeypatch, {
        ("TaiwanFuturesInstitutionalInvestors", "TX"): [row("投信", 100, 50), row("自營商", 4000, 4500)],
        ("TaiwanFuturesInstitutionalInvestors", "MTX"): [row("外資", 8000, 4000), row("投信", 0, 0), row("自營商", 0, 0)],
        ("TaiwanFuturesInstitutionalInvestors", "TMF"): [row("外資", 1000, 21000), row("投信", 0, 0), row("自營商", 0, 0)]})
    assert fm.futures_inst()["items"] == {}


def test_futures_price_skips_placeholders_and_spreads(monkeypatch):
    base = {"futures_id": "TX", "open": 100, "max": 110, "min": 90, "spread": 5, "spread_per": 0.5, "settlement_price": 101}
    _fake(monkeypatch, {"TaiwanFuturesDaily": [
        {**base, "date": "2026-10-08", "contract_date": "202610", "close": 100, "volume": 90000, "open_interest": 70000, "trading_session": "position"},
        {**base, "date": "2026-10-08", "contract_date": "202611", "close": 99, "volume": 1000, "open_interest": 100, "trading_session": "position"},
        {**base, "date": "2026-10-08", "contract_date": "202612/202703", "close": 3, "volume": 10, "open_interest": 1, "trading_session": "position"},
        {**base, "date": "2026-10-08", "contract_date": "202610", "close": 101, "volume": 20000, "open_interest": 70000, "trading_session": "after_market"},
        {**base, "date": "2026-10-12", "contract_date": "202610", "close": 0, "volume": 0, "open_interest": 0, "trading_session": "after_market"}]})
    r = fm.futures_price()
    assert r["date"] == "2026-10-08" and r["latest"]["contract"] == "202610" and r["latest"]["close"] == 100
    assert r["night"]["close"] == 101 and len(r["days"]) == 1


def test_chips_and_streak(monkeypatch):
    def r(d, n, b, s): return {"date": d, "name": n, "buy": b, "sell": s}
    rows = []
    for i, d in enumerate(["2026-10-02", "2026-10-05", "2026-10-06", "2026-10-07", "2026-10-08"]):   # 連續交易日（10/3 是週六）
        rows += [r(d, "Foreign_Investor", 3_000_000, 1_000_000), r(d, "Investment_Trust", 100_000, 0), r(d, "Dealer_self", 0, 500_000)]
    _fake(monkeypatch, {"TaiwanStockInstitutionalInvestorsBuySell": rows})
    c = fm.sec_chips("2330")
    assert c["days"][-1]["foreign"] == 2000 and c["days"][-1]["dealer"] == -500
    assert c["sum5"]["trust"] == 500 and c["streak"]["foreign"] == 5 and c["date"] == "2026-10-08"
    assert c["sum20"] is None                                           # 不足 20 日不湊 20 日合計


def test_chips_short_history_no_period_sums(monkeypatch):
    def r(d, n, b, s): return {"date": d, "name": n, "buy": b, "sell": s}
    rows = [r(d, "Foreign_Investor", 3_000_000, 1_000_000) for d in ("2026-10-06", "2026-10-07", "2026-10-08")]
    _fake(monkeypatch, {"TaiwanStockInstitutionalInvestorsBuySell": rows})
    c = fm.sec_chips("2330")
    assert len(c["days"]) == 3 and c["sum5"] is None and c["streak"] is None   # 3 天不冒充 5 日，也不確定連買天數


def test_revenue_yoy_mom(monkeypatch):
    rows = [{"revenue_year": 2025, "revenue_month": 9, "revenue": 100}, {"revenue_year": 2025, "revenue_month": 8, "revenue": 90},
            {"revenue_year": 2026, "revenue_month": 8, "revenue": 99}, {"revenue_year": 2026, "revenue_month": 9, "revenue": 120}]
    _fake(monkeypatch, {"TaiwanStockMonthRevenue": rows})
    r = fm.sec_revenue("2330")
    lt = r["latest"]
    assert lt["ym"] == "2026-09" and lt["yoy"] == 20.0 and lt["mom"] == round((120 / 99 - 1) * 100, 1)
    assert r["ytd_yoy"] is None                    # 12/06 稽核：1～7 月缺資料，不能只拿 8、9 月冒充「累計」


def test_revenue_ytd_requires_all_months_and_3m_avg_consecutive(monkeypatch):
    rows = [{"revenue_year": y, "revenue_month": m, "revenue": 100 + (10 if y == 2026 else 0)} for y in (2025, 2026) for m in range(1, 10)]
    _fake(monkeypatch, {"TaiwanStockMonthRevenue": rows})
    r = fm.sec_revenue("2330")
    assert r["ytd_yoy"] == 10.0 and r["yoy_3m_avg"] == 10.0
    rows = [x for x in rows if not (x["revenue_year"] == 2026 and x["revenue_month"] == 2)]
    _fake(monkeypatch, {"TaiwanStockMonthRevenue": rows})
    r = fm.sec_revenue("2330")
    assert r["ytd_yoy"] is None                    # 缺 2 月 → 不算（原本會算出 −33% 之類的假衰退）
    rows = [x for x in rows if not (x["revenue_year"] == 2026 and x["revenue_month"] == 8)]
    _fake(monkeypatch, {"TaiwanStockMonthRevenue": rows})
    assert fm.sec_revenue("2330")["yoy_3m_avg"] is None     # 近三月不連續


def test_cashflow_needs_adjacent_quarter(monkeypatch):
    def r(d, t, v): return {"date": d, "type": t, "value": v}
    rows = [r("2026-03-31", "CashFlowsFromOperatingActivities", 100), r("2026-09-30", "CashFlowsFromOperatingActivities", 350)]
    _fake(monkeypatch, {"TaiwanStockCashFlowsStatement": rows})
    c = fm.sec_cashflow("2330")
    assert [q["date"] for q in c["quarters"]] == ["2026-03-31"]     # 缺 Q2：Q3 不可用 Q3−Q1 冒充單季


def test_daytrade_ratio_uses_raw_shares(monkeypatch):
    _fake(monkeypatch, {"TaiwanStockDayTrading": [{"date": "2026-10-08", "Volume": 1000}],
                        "TaiwanStockPrice": [{"date": "2026-10-08", "open": 10, "max": 10, "min": 10, "close": 10, "Trading_Volume": 1999}]})
    d = fm.sec_daytrade("2330")
    assert d["days"][-1]["ratio"] == 50.0


def test_valuation_percentile(monkeypatch):
    rows = [{"date": f"2026-{(i // 28) + 1:02d}-{(i % 28) + 1:02d}", "PER": 10 + i * 0.1, "PBR": 2, "dividend_yield": 1.5} for i in range(120)]
    _fake(monkeypatch, {"TaiwanStockPER": rows})
    v = fm.sec_valuation("2330")
    assert v["per"]["pctile"] == 100 and v["yield"] == 1.5


def test_stock_pack_rejects_bad_code_and_survives_empty(monkeypatch):
    assert "error" in fm.stock_pack("../etc")
    _fake(monkeypatch, {})
    import official_pack
    monkeypatch.setattr(official_pack, "fill", lambda code, out: [])   # 官方補位不在本測試範圍，也不連網
    p = fm.stock_pack("2330")
    assert p["code"] == "2330" and len(p["failed"]) == len(fm.SECTIONS) and p["insights"] == []


def test_news_links_sanitized(monkeypatch):
    d0 = fm._day(0)   # 2026-12-02：新聞只收「查詢那一天」的列（FinMind 新聞一次只回一天）
    _fake(monkeypatch, {"TaiwanStockNews": [
        {"date": d0 + " 10:00:00", "title": "好消息", "source": "x", "link": "javascript:alert(1)"},
        {"date": d0 + " 09:00:00", "title": "另一則", "source": "y", "link": "https://example.com/a"}]})
    items = fm.sec_news("2330")["items"]
    assert items[0]["link"] == "" and items[1]["link"].startswith("https://")


def test_taifex_prefers_newer_finmind(monkeypatch):
    monkeypatch.setattr(fm, "futures_inst", lambda days=12: {"ok": True, "date": "2026-10-08", "items": {"外資及陸資": {"equiv_net_oi": -5}}})
    v = tf.apply_finmind({"futures": {"date": "2026-10-07", "items": {"外資及陸資": {"equiv_net_oi": -1}}}, "stale": ["futures"]})
    assert v["futures"]["date"] == "2026-10-08" and v["futures"]["source"] == "finmind" and v["stale"] == []
    monkeypatch.setattr(fm, "futures_inst", lambda days=12: {"ok": True, "date": "2026-10-06", "items": {"x": {}}})
    v2 = tf.apply_finmind({"futures": {"date": "2026-10-07", "items": {"a": 1}}})
    assert v2["futures"]["date"] == "2026-10-07"           # FinMind 較舊就不覆蓋
    monkeypatch.setattr(fm, "futures_inst", lambda days=12: {"ok": False, "date": None, "items": {}})
    assert tf.apply_finmind({"futures": {"date": "2026-10-07"}})["futures"]["date"] == "2026-10-07"


def test_cashflow_cumulative_to_single_quarter(monkeypatch):
    def r(d, v): return {"date": d, "type": "CashFlowsFromOperatingActivities", "value": v}
    _fake(monkeypatch, {"TaiwanStockCashFlowsStatement": [r("2025-12-31", 2275), r("2026-03-31", 699), r("2026-06-30", 1500), r("2025-09-30", 1549)]})
    c = fm.sec_cashflow("2330")
    got = {x["date"]: x["ocf"] for x in c["quarters"]}
    assert got == {"2025-12-31": 726, "2026-03-31": 699, "2026-06-30": 801}   # 2025Q3 缺 Q2 無法還原單季，不顯示


def test_token_rejected_falls_back_to_anonymous(monkeypatch):
    fm._cache.clear(); fm._calls.clear(); fm._blocked_until = 0; fm._token_bad_until = 0
    monkeypatch.setattr(fm, "TOKEN", "fake-token")
    seen = []

    def get(url, params=None, headers=None, timeout=0):
        mode = "header" if headers else "param" if (params or {}).get("token") else "anon"
        seen.append(mode)
        if mode != "anon":      # 帶 token（標頭或參數）都被拒
            return _Resp({"status": 402, "msg": "Requests reach the upper limit"}, 402)
        return _Resp({"status": 200, "data": [{"date": "2026-10-08"}]})
    monkeypatch.setattr(fm.requests, "get", get)
    monkeypatch.setattr(fm.time, "sleep", lambda s: None)
    r = fm.fm_get("TaiwanStockPER", "2330", "2026-10-01")
    assert r["ok"] and seen == ["header", "param", "anon"] and fm._blocked_until == 0
    fm.fm_get("TaiwanStockPER", "2330", "2026-10-02")      # token 暫停期間直接用免登入
    assert seen[-1] == "anon" and len(seen) == 4 and fm._token_bad_until > time.time()
    fm._token_bad_until = 0


def test_token_in_param_when_header_not_accepted(monkeypatch):
    fm._cache.clear(); fm._calls.clear(); fm._token_bad_until = 0; fm._auth_mode = "header"
    monkeypatch.setattr(fm, "TOKEN", "fake-token")
    seen = []

    def get(url, params=None, headers=None, timeout=0):
        mode = "header" if headers else "param" if (params or {}).get("token") else "anon"
        seen.append(mode)
        if mode == "param":
            return _Resp({"status": 200, "data": [{"date": "2026-10-08"}]})
        return _Resp({"status": 402, "msg": "Requests reach the upper limit"}, 402)
    monkeypatch.setattr(fm.requests, "get", get)
    assert fm.fm_get("TaiwanStockPER", "2330", "2026-10-01")["ok"] and seen == ["header", "param"]
    assert fm.fm_get("TaiwanStockPER", "2330", "2026-10-03")["ok"] and seen[2] == "param"   # 記住有效的傳法
    fm._auth_mode = "header"


def test_indicators_from_raw_statements(monkeypatch):
    def rows(d, **kw): return [{"date": d, "type": k, "value": v} for k, v in kw.items()]
    inc = (rows("2025-06-30", Revenue=1000, GrossProfit=400, OperatingIncome=200, IncomeAfterTaxes=160, EquityAttributableToOwnersOfParent=150, EPS=1.0)
           + rows("2026-06-30", Revenue=1200, GrossProfit=540, OperatingIncome=300, IncomeAfterTaxes=240, EquityAttributableToOwnersOfParent=225, EPS=1.5))
    bs = (rows("2025-06-30", TotalAssets=5000, Equity=2000, EquityAttributableToOwnersOfParent=1500, CurrentAssets=1500, CurrentLiabilities=1000)
          + rows("2026-06-30", TotalAssets=6000, Equity=2400, EquityAttributableToOwnersOfParent=1800, CurrentAssets=2400, CurrentLiabilities=1200))
    cf = (rows("2026-03-31", CashFlowsFromOperatingActivities=300, PropertyAndPlantAndEquipment=-100)       # FinMind 實際科目名
          + rows("2026-06-30", CashFlowsFromOperatingActivities=700, PropertyAndPlantAndEquipment=-250))
    _fake(monkeypatch, {"TaiwanStockFinancialStatements": inc, "TaiwanStockBalanceSheet": bs, "TaiwanStockCashFlowsStatement": cf})
    r = fm.sec_indicators("2330")
    m = {x["key"]: {y["period"]: y for y in x["rows"]} for x in r["metrics"]}
    q = "2026/Q2"
    assert m["eps"][q]["value"] == 1.5 and m["eps"][q]["yoy"] == 50.0
    assert m["gross"][q]["value"] == 45.0 and m["gross"][q]["yoy_pp"] == 5.0      # 45% vs 40%
    assert m["roe"][q]["value"] == 12.5                                            # 225/1800，歸屬母公司
    assert m["roa"][q]["value"] == 4.0                                             # 240/6000
    assert m["current_ratio"][q]["value"] == 200.0 and m["equity_ratio"][q]["value"] == 40.0
    assert q in m["fcf"] and m["fcf"][q]["value"] == round(((700 - 300) - (250 - 100)) / 1e8, 2)    # 單季＝累計相減
    assert r["ok"] and r["date"] == "2026-06-30"
    assert fm.stock_pack("2330")["indicators"]["ok"]


import pytest


@pytest.fixture(autouse=True)
def _mem_store(monkeypatch):
    """持久快取改用記憶體字典，測試不碰真的資料庫。"""
    d = {}
    monkeypatch.setattr(fm, "_pget", lambda name: d.get(name))
    monkeypatch.setattr(fm, "_pset", lambda name, v: d.__setitem__(name, v))
    monkeypatch.setattr(fm, "_boot_loaded", True)
    monkeypatch.setattr(fm, "_blocked_until", 0.0)
    monkeypatch.setattr(fm, "_token_bad_until", 0.0)
    return d


def test_persistent_cache_survives_restart_and_quota_block(monkeypatch, _mem_store):
    fm._cache.clear(); fm._calls.clear()
    n = {"c": 0}

    def ok(url, params=None, headers=None, timeout=0):
        n["c"] += 1
        return _Resp({"status": 200, "data": [{"date": "2026-10-08", "close": 7}]})
    monkeypatch.setattr(fm.requests, "get", ok)
    a = fm.fm_get("TaiwanStockPrice", "2330", "2026-10-01")
    assert a["ok"] and n["c"] == 1
    fm._cache.clear()                                    # 模擬重啟：記憶體清空
    monkeypatch.setattr(fm.requests, "get", lambda *x, **k: (_ for _ in ()).throw(AssertionError("不該再請求")))
    b = fm.fm_get("TaiwanStockPrice", "2330", "2026-10-01")
    assert b["ok"] and not b["stale"] and b["rows"] == a["rows"]
    # 額度用完（帶 token 與免登入都 402）：沿用 DB 裡的舊資料並標記 stale，且暫停時間寫進 DB
    monkeypatch.setattr(fm, "TOKEN", "")
    monkeypatch.setattr(fm.requests, "get", lambda *x, **k: _Resp({"status": 402, "msg": "Requests reach the upper limit"}, 402))
    fm._cache.clear()
    c = fm.fm_get("TaiwanStockPrice", "2330", "2026-10-01", force=True)
    assert c["ok"] and c["stale"] and c["rows"] == a["rows"]
    assert float(_mem_store["fm:blocked_until"]) > time.time()


# ── 2026-10-16 快取鍵穩定化：長 TTL 的 start 對齊月初，讓昨天抓的季報今天還找得到 ──
def test_stable_start_snaps_long_ttl_to_month():
    import finmind_data as FD
    # 長 TTL（季報 3 天）→ start 對齊到月初，整月同一把鍵
    assert FD._stable_start("2026-10-16", 3 * 24 * 3600) == "2026-10-01"
    assert FD._stable_start("2026-10-31", 3 * 24 * 3600) == "2026-10-01"
    # 短 TTL（當日行情 900 秒）→ 不動，維持逐日新鮮
    assert FD._stable_start("2026-10-16", 900) == "2026-10-16"
    assert FD._stable_start(None, 3 * 24 * 3600) is None


def test_fm_get_cache_key_stable_across_days(monkeypatch):
    import finmind_data as FD
    FD._cache.clear()
    calls = []

    class _R:
        status_code = 200
        def __init__(self, data): self._d = {"status": 200, "data": data}
        def json(self): return self._d

    def fake_get(url, params=None, headers=None, timeout=None):
        calls.append(params.get("start_date"))
        return _R([{"date": "2026-09-30", "type": "EPS", "value": 9.1}])

    monkeypatch.setattr(FD.requests, "get", fake_get)
    monkeypatch.setattr(FD, "budget_left", lambda: 100)
    monkeypatch.setattr(FD, "_persist_save", lambda *a, **k: None)
    monkeypatch.setattr(FD, "_persist_load", lambda key: None)
    # 第一天抓（start=今天-100 天，會被對齊到月初）
    r1 = FD.fm_get("TaiwanStockFinancialStatements", "2330", "2026-10-16")
    # 「隔天」用不同的原始 start，但對齊後同月 → 命中記憶體快取、不再打 API
    n0 = len(calls)
    r2 = FD.fm_get("TaiwanStockFinancialStatements", "2330", "2026-10-25")
    assert r1["ok"] and r2["ok"]
    assert len(calls) == n0, "同月的季報查詢應命中快取、不重打 FinMind"
    assert calls[0] == "2026-10-01"      # 送給 API 的 start 也已對齊月初


def test_net_income_does_not_mix_continuing_ops_when_discontinued_exists():
    import finmind_data as fd
    assert fd._net_income({"IncomeAfterTaxes": 10.0, "IncomeFromContinuingOperations": 12.0}) == 10.0
    assert fd._net_income({"IncomeFromContinuingOperations": 12.0}) == 12.0
    assert fd._net_income({"IncomeFromContinuingOperations": 12.0, "IncomeFromDiscontinuedOperations": -2.0}) is None
    assert fd._net_income({}) is None
    assert fd._net_income({"IncomeFromContinuingOperations": 12.0, "incomefromdiscontinuedoperations": -2.0}) is None


def test_dupont_parts_are_independent():
    """杜邦三項各自只看自己的欄位：淨利缺時資產週轉、權益乘數仍保留。"""
    import finmind_data as fd
    src = open(fd.__file__, encoding="utf-8").read()
    assert "v[\"asset_turn\"] = rev_raw / ta" in src
    assert 'if ta and ta > 0 and eq and eq > 0:\n            v["em"] = ta / eq' in src
    assert 'if net is not None and eq and eq > 0:\n            v["roe_cons"] = net / eq * 100' in src


def test_cashflow_keeps_quarter_when_only_operating_missing(monkeypatch):
    """Codex 第 5 輪：Q1 只缺營業現金流，投資現金流仍可反累計出 Q2 單季（−160 − (−100) = −60）。"""
    def r(d, t, v): return {"date": d, "type": t, "value": v}
    I = "CashProvidedByInvestingActivities"
    _fake(monkeypatch, {"TaiwanStockCashFlowsStatement": [r("2026-03-31", I, -100), r("2026-06-30", I, -160),
                                                         r("2026-06-30", "CashFlowsFromOperatingActivities", 500)]})
    c = fm.sec_cashflow("9999")
    got = {x["date"]: (x["ocf"], x["icf"]) for x in c["quarters"]}
    assert got == {"2026-03-31": (None, -100), "2026-06-30": (None, -60)}    # Q2 營業：Q1 缺 → 不能當 0 相減


def test_margin_keeps_day_with_one_balance(monkeypatch):
    rows = [{"date": "2026-12-03", "MarginPurchaseTodayBalance": 900, "ShortSaleTodayBalance": 10,
             "MarginPurchaseYesterdayBalance": 880, "ShortSaleYesterdayBalance": 9, "MarginPurchaseLimit": 10000},
            {"date": "2026-12-04", "MarginPurchaseTodayBalance": 1000, "ShortSaleTodayBalance": None,
             "MarginPurchaseYesterdayBalance": 900, "ShortSaleYesterdayBalance": 10, "MarginPurchaseLimit": 10000}]
    _fake(monkeypatch, {"TaiwanStockMarginPurchaseShortSale": rows})
    m = fm.sec_margin("9999")
    assert m["date"] == "2026-12-04" and m["latest"]["margin"] == 1000 and m["latest"]["short"] is None
    assert m["latest"]["ratio"] is None and m["latest"]["short_chg"] is None and m["margin_use_pct"] == 10.0
