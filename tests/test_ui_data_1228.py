"""新版畫面資料端點（12/28，ui_data.py）：對齊、缺值、日期、權限、跨帳號、查詢次數與速度。全部用假資料，不連外。"""
import json
import logging
import time
from datetime import datetime, timedelta

import pytest

import app as app_module
import calendar_events
import data_fetcher as df
import finmind_data as fm
import freshness
import fundamentals as fu
import index_contrib
import material_news
import members
import official_bars
import official_pack as op
import req_budget
import stock_universe as su
import taifex
import ui_data
from state_store import store
from tests.test_members import H, login

NOW = datetime(2026, 12, 24, 20, 0)
SECTORS = ("半導體業", "電子零組件業", "金融保險", "觀光事業")


def _days(end="2026-12-24", n=300):
    d, out = datetime.strptime(end, "%Y-%m-%d"), []
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.strftime("%Y-%m-%d"))
        d -= timedelta(days=1)
    return out[::-1]


DS = _days()
PTS = [(d, 0, 0, 0, 20000.0 + i * 10) for i, d in enumerate(DS)]


def _row(code, name, market="TSE", sector="半導體業", pct=1.0, close=101.0, day=DS[-1], **kw):
    return {"code": code, "ticker": code + (".TW" if market == "TSE" else ".TWO"), "name": name, "market": market, "sector": sector,
            "close": close, "change": 1.0, "change_pct": pct, "open": 100.0, "high": 102.0, "low": 99.0, "volume_lots": 4000,
            "trade_value": 2e8, "quote_date": day, "is_etf": False, **kw}


@pytest.fixture()
def env(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "cid.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "secret-for-test")
    members._ready["ok"] = False
    app_module.app.config["TESTING"] = True
    app_module._RATE.clear()
    uni = [_row("2330", "台積電"), _row("6488", "環球晶", "OTC", pct=-2.0), _row("2881", "富邦金", sector="金融保險", pct=0.0),
           _row("0050", "元大台灣50", sector="ETF", is_etf=True)]
    uni += [_row(str(3000 + i), f"測試{i}", sector=SECTORS[i % 4], pct=1.0 if i % 3 else -1.0) for i in range(120)]
    monkeypatch.setattr(su, "build_full_universe", lambda force_refresh=False: [dict(r) for r in uni])
    monkeypatch.setattr(su, "build_live_universe", lambda force_refresh=False, include_backup=False: [dict(r) for r in uni])
    monkeypatch.setattr(su, "_ANY_IDX", None)
    monkeypatch.setattr(su, "listing_master", lambda: {})
    monkeypatch.setattr(df, "twse_index_history_web", lambda months=12, budget=None: (list(PTS), None))
    monkeypatch.setattr(df, "_index_missing_months", lambda pts, m: [])
    monkeypatch.setattr(df, "twse_market_stats_web", lambda months=2, budget=None: (
        {d: {"value": 5e11, "shares": 1, "trades": 1} for d in DS[-31:-1]} | {DS[-1]: {"value": 4e11, "shares": 1, "trades": 1}}, None))
    monkeypatch.setattr(freshness, "is_trading_day", lambda d, holiday=None: d.weekday() < 5)
    monkeypatch.setattr(ui_data, "_now", lambda: NOW)
    monkeypatch.setattr(calendar_events, "_tw_taipei_today", lambda: NOW.date())
    monkeypatch.setattr(taifex, "_tpe_now", lambda: NOW)
    news = []
    monkeypatch.setattr(material_news, "query", lambda codes, days=30, level=None, limit=300: [r for r in news if r["code"] in codes])
    for c, k, v in ((df._cache, "foreign_total", {"ts": 1, "data": {
            "date": DS[-1].replace("-", ""), "net_buy_twd": 253e8, "source": "twse_bfi82u",
            "amounts": {"foreign": 253e8, "trust": -29e8, "dealer": 1e8, "total": 225e8}}}),
            (fu._cache, "monthly_revenue", {"ts": 1, "data": {"2330": {
                "period": "11511", "revenue": 561900000.0, "revenue_ly": 343600000.0, "yoy_pct": 63.5, "mom_pct": -4.3}}}),
            (op._cache, "income", {"at": 1, "data": {"2330": {"年度": "115", "季別": "3", "基本每股盈餘（元）": "78.76"}}}),
            (op._cache, "tpex_inst", {"at": 1, "data": {"6488": {"date": DS[-1], "foreign": -5, "trust": 2, "dealer": 1, "total": -2}}}),
            (op._MARGIN_CACHE, "TSE", {"at": 1, "data": {"2330": {"date": None, "mb": 27570.0, "source": "證交所"}}}),
            (op._MARGIN_CACHE, "OTC", {"at": 1, "data": {"6488": {"date": DS[-1], "mb": 900.0, "source": "櫃買"}}})):
        monkeypatch.setitem(c, k, v)
    monkeypatch.setitem(index_contrib._cache, "data", None)
    ui_data._sec_mem.update(at=0.0, v=None)
    store._ensure_ov()
    official_bars._ensure()
    with store._conn() as conn:
        for t in ("official_daily_bars", "ohlcv_bars", "inst_daily", "monthly_revenue_history", "official_volume"):
            conn.execute(f"DELETE FROM {t}")
        conn.execute("DELETE FROM meta WHERE substr(key,1,12)='inst_source:' OR key IN "
                     "('tse_sector_index','taifex_hist','taifex_last','bfi82u_hist','index_contrib_last','exdiv_last_good:上市','exdiv_last_good:上櫃')")
        for r in uni:
            for i, d in enumerate(DS[-90:]):
                conn.execute("INSERT INTO ohlcv_bars(ticker,tf_key,bar_date,open,high,low,close,volume,is_final,source) VALUES(?,?,?,?,?,?,?,?,1,?)",
                             (r["ticker"], "daily", d, 50 + i, 52 + i, 49 + i, 51.0 + i, 777, "yfinance"))
                conn.execute("INSERT INTO official_volume(code,bar_date,lots) VALUES(?,?,?)", (r["code"], d, 2000))
                if r["market"] == "TSE" and i >= 60:
                    conn.execute("INSERT INTO inst_daily(trade_date,code,name,foreign_net,trust_net,total_net) VALUES(?,?,?,?,?,?)",
                                 (d, r["code"], r["name"], 10 if i >= 88 else -10, 1, 12))
        for p, y in (("2025-11", 24.0), ("2026-10", 60.0), ("2026-11", 63.5)):
            conn.execute("INSERT INTO monthly_revenue_history(ticker,period,yoy_pct,mom_pct,market) VALUES(?,?,?,?,?)", ("2330", p, y, 1.0, "TSE"))
    yield {"uni": uni, "news": news}
    ui_data._sec_mem.update(at=0.0, v=None)


@pytest.fixture()
def member(env, monkeypatch):
    c = app_module.app.test_client()
    login(c)
    env["c"] = c
    return env


@pytest.fixture()
def owner(env, monkeypatch):
    c = app_module.app.test_client()
    monkeypatch.setenv("OWNER_EMAILS", "u-own@example.com")
    login(c, "u-own")
    env["c"] = c
    return env


def _get(c, url, code=200):
    r = c.get(url)
    assert r.status_code == code, r.get_data(as_text=True)[:300]
    return r.get_json()


# ───────── 權限 ─────────
def test_login_required_and_ticker_format(env):
    c = app_module.app.test_client()
    for u in ("/api/market/daily", "/api/timeline/2330", "/api/my/watchlist?series=1"):
        assert c.get(u).status_code == 401, u
    login(c)
    assert c.get("/api/timeline/2330%20or%201").status_code == 400
    assert c.get("/api/timeline/9999").status_code == 404


# ───────── 總覽 ─────────
def test_market_daily_shapes_dates_and_numbers(member):
    store.set_meta("bfi82u_hist", {DS[-2]: 10e8})
    j = _get(member["c"], "/api/market/daily")
    assert j["ok"] and j["date"] == DS[-1] and j["partial"] == [] and j["limits"] == []
    ix = j["index"]
    assert len(ix["dates"]) == len(ix["closes"]) and ix["dates"][0] == "2025-12-24" and ix["close"] == PTS[-1][4]
    assert ix["high"] == {"date": DS[-1], "close": PTS[-1][4]} and ix["change"] == 10.0
    assert j["turnover"] == {"date": DS[-1], "value": 4000.0, "avg20": 5000.0, "vs20_pct": -20.0, "avg20_n": 20}   # 平均不含當天
    b = j["breadth"]["tse"]
    assert b["up"] + b["down"] + b["flat"] == 122 and b["flat"] == 1 and "不含 ETF" in b["scope"]      # ETF 沒算進來
    assert j["breadth"]["otc"]["down"] == 1
    s = j["sectors"]
    assert s["pct_basis"] is None and s["closes_since"] is None and len(s["dates"]) == 60
    assert all(x["closes"] is None and x["pct"] is None and x["pct60"] is None for x in s["items"])      # 沒有官方指數就留空，不編
    assert {x["name"] for x in s["items"]} == set(SECTORS)
    i = j["inst"]
    assert i["dates"] == DS[-20:] and all(len(i[k][f]) == 20 for k in ui_data.WHO for f in ("lots", "amt"))
    assert i["foreign"]["last"] == {"date": DS[-1], "lots": 10 * 123, "amt": 253.0} and i["foreign"]["streak"] == 2
    assert i["foreign"]["amt"][-2] == 10.0 and i["trust"]["amt"][-2] is None                 # 投信沒有存檔的日子是 None
    assert i["dealer"]["last"]["lots"] == 123                                               # 合計−外資−投信
    assert j["tx"]["have"] == 0 and j["tx"]["last"] is None and j["tx"]["foreign"] == [None] * 60


def test_market_daily_inst_same_day_and_research_days_hidden(member):
    store.set_meta(f"inst_source:{DS[-1]}", {"source": "finmind"})
    i = _get(member["c"], "/api/market/daily")["inst"]
    assert i["foreign"]["lots"][-1] is None and i["foreign"]["last"] == {"date": DS[-1], "lots": None, "amt": 253.0}
    assert i["foreign"]["streak"] == 1


def test_market_daily_sector_index_and_estimate(member):
    names = ["半導體類指數", "觀光餐旅類指數", "金融保險類指數"]
    ds = DS[-61:]
    m = {"d": ds, "t": [1.0] * 61, "s": {n: [100.0 + k for k in range(61)] for n in names},
         "last": {"date": DS[-1], "taiex": [1.0, 0.5], "items": {n: [160.0, 2.17] for n in names}}}
    m["s"]["金融保險類指數"][5] = None
    store.set_meta("tse_sector_index", m)
    s = _get(member["c"], "/api/market/daily")["sectors"]
    by = {x["name"]: x for x in s["items"]}
    assert s["pct_basis"] == "official_index" and s["closes_since"] == ds[0]
    assert by["觀光事業"]["label"] == "觀光餐旅" and by["觀光事業"]["pct"] == 2.17                # 改名的類股對得起來
    assert by["半導體業"]["closes"] == [101.0 + k for k in range(60)] and by["半導體業"]["pct60"] == 60.0       # 往前第 60 個交易日是 100
    assert by["金融保險"]["closes"][4] is None and by["電子零組件業"]["closes"] is None
    m["last"]["date"] = DS[-2]                         # 指數檔落後一天：不拿昨天的漲跌幅當今天，改用估算
    store.set_meta("tse_sector_index", m)
    store.set_meta("index_contrib_last", {"ok": True, "date": DS[-1], "all": [["2330", "台積電", 40.0, 3.0, 1, 0], ["3000", "x", 10.0, -2.0, 1, 0]]})
    app_module._RESP_CACHE.clear()
    s = _get(member["c"], "/api/market/daily")["sectors"]
    by = {x["name"]: x for x in s["items"]}
    assert s["pct_basis"] == "cap_weighted" and by["半導體業"]["pct"] == 2.0 and by["金融保險"]["pct"] is None


def test_market_daily_tx_only_marked_official_days_for_member(member):
    v, eq = taifex.FUT_V, lambda n: {"外資及陸資": n, "投信": 1, "自營商": 1}
    store.set_meta("taifex_hist", {DS[-4]: {"v": v, "equiv": eq(-1), "src": "finmind"}, DS[-3]: {"v": v, "equiv": eq(-2)},
                                   DS[-2]: {"v": v, "equiv": eq(-100), "src": "taifex"}, "2027-01-05": {"v": v, "equiv": eq(-9), "src": "taifex"}})
    store.set_meta("taifex_last", {"rv": v, "futures": {"date": DS[-1], "items": {"外資及陸資": {"equiv_net_oi": -150}}}})
    t = _get(member["c"], "/api/market/daily")["tx"]
    assert t["foreign"][-4:] == [None, None, -100, -150] and t["have"] == 2 and t["last"] == -150 and t["change"] == -50


def test_market_daily_pending_and_partial_are_not_cached(member, monkeypatch):
    def pend(*a, **k):
        raise req_budget.Pending("x", 0)
    monkeypatch.setattr(df, "twse_market_stats_web", pend)
    j = _get(member["c"], "/api/market/daily")
    assert j["turnover"] is None and j["partial"] == ["turnover"]
    assert not [k for k in app_module._RESP_CACHE if "market_daily" in str(k)]
    monkeypatch.setattr(df, "twse_index_history_web", pend)
    assert _get(member["c"], "/api/market/daily", 503)["code"] == "load_pending"


# ───────── 自選股 ─────────
def _watch(c, *codes):
    for code in codes:
        r = c.post("/api/my/watchlist", json={"code": code}, headers=H)
        assert r.status_code == 200, r.get_data(as_text=True)


def test_watch_series_member_gets_official_only(member):
    c = member["c"]
    _watch(c, "2330", "6488")
    assert "series" not in _get(c, "/api/my/watchlist?view=quote")
    s = _get(c, "/api/my/watchlist?view=quote&series=1")["series"]
    assert s["ok"] and s["dates"] == DS[-61:] and len(s["taiex"]) == 61 and s["limits"] == ["closes"] and s["limits_note"]
    assert s["taiex_turnover_x"] == 0.8 and s["market_inst"]["last_amt"] == 225.0
    a, b = s["items"]["2330"], s["items"]["6488"]
    assert a["closes"] == [None] * 60 + [101.0] and a["pct60"] is None and a["adjusted"] is False     # 研究級日 K 不給會員
    assert a["vol"] == 4000 and a["vol_x"] == 2.0 and a["vol_date"] == DS[-1]
    assert len(a["inst"]) == 20 and a["inst_last"] == 12 and a["inst_date"] == DS[-1]
    assert b["inst"] == [None] * 19 + [-2] and b["inst_date"] == DS[-1]                       # 上櫃只有官方最新一天


def test_watch_series_owner_gets_history(owner):
    c = owner["c"]
    _watch(c, "2330")
    s = _get(c, "/api/my/watchlist?series=1")["series"]
    a = s["items"]["2330"]
    assert a["closes"][0] == 80.0 and a["closes"][-1] == 140.0 and a["adjusted"] is True and s["limits"] == []
    assert a["pct60"] == round((140 / 80 - 1) * 100, 2)          # 近 60 個交易日的漲跌要從第 61 個收盤算起，和排行同一個算法


def test_watch_series_is_private_and_not_logged(member, caplog):
    c1, c2 = member["c"], app_module.app.test_client()
    login(c2)
    _watch(c1, "2330")
    _watch(c2, "3001")
    with caplog.at_level(logging.DEBUG):
        s1 = _get(c1, "/api/my/watchlist?series=1")
        s2 = _get(c2, "/api/my/watchlist?series=1")
    assert set(s1["series"]["items"]) == {"2330"} and set(s2["series"]["items"]) == {"3001"}
    assert not [r for r in caplog.records if r.name == "ui_data" and ("2330" in r.getMessage() or "3001" in r.getMessage())]
    for k in list(app_module._RESP_CACHE):
        assert "watchlist" not in str(k)


def test_watch_series_failure_keeps_the_list(member, monkeypatch, caplog):
    c = member["c"]
    _watch(c, "2330")
    monkeypatch.setattr(ui_data, "_spark", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom 2330")))
    with caplog.at_level(logging.WARNING):
        j = _get(c, "/api/my/watchlist?series=1")
    assert j["series"] == {"ok": False} and j["items"][0]["code"] == "2330" and "boom" not in caplog.text


# ───────── 個股時間軸 ─────────
ARR = ("open", "high", "low", "close", "volume", "foreign", "trust", "dealer", "margin", "taiex")


def test_timeline_member_alignment_and_limits(member):
    member["news"] += [
        {"code": "2330", "date": "2026-11-12", "time": "17:00", "subject": "公告本公司董事會通過115年第3季合併財務報告"},
        {"code": "2330", "date": "2026-11-12", "time": "17:01", "subject": "公告本公司董事會決議股利分派"},
        {"code": "2330", "date": "2026-08-01", "time": "17:01", "subject": "公告本公司預計召開董事會通過115年第4季財務報告之日期"}]
    store.set_meta("exdiv_last_good:上市", {"as_of": "2026-12-23", "items": [
        {"date": "2027-03-17", "code": "2330", "type": "息", "cash": "6.00000000", "market": "上市"},
        {"date": "2027-03-18", "code": "2881", "type": "息", "cash": "1.0", "market": "上市"}]})
    j = _get(member["c"], "/api/timeline/2330")
    n = len(j["dates"])
    assert j["dates"][0] == "2025-12-24" and j["dates"][-1] == DS[-1] and all(len(j[k]) == n for k in ARR)
    assert j["close"] == [None] * (n - 1) + [101.0] and j["open"][-1] == 100.0 and j["adjusted"] is False
    assert j["quote"] == {"date": DS[-1], "close": 101.0, "change": 1.0, "change_pct": 1.0}
    assert j["change_pct"] == [None] * (n - 1) + [1.0]                                       # 官方漲跌幅；沒有的日子留空，不用收盤價硬算
    assert j["volume"][-2:] == [2000, 4000] and j["volume"][0] is None                       # 會員沒有研究級成交量
    assert j["foreign"][-3:] == [-10, 10, 10] and j["foreign"][0] is None and j["dealer"][-1] == 1
    assert j["margin"] == [None] * n and j["margin_last"]["value"] == 27570 and j["margin_last"]["date"] is None      # 沒附日期就不放進日期軸
    assert j["limits"] == ["ohlc", "margin", "revenue_value", "eps", "events"] and j["owner_pending"] is False
    rv = {r["period"]: r for r in j["revenue"]}
    assert rv["2026-11"] == {"period": "2026-11", "value": 5619.0, "yoy": 63.5, "mom": -4.3, "pub": "2026-12-10",
                             "pub_kind": "deadline", "status": "published"}
    assert rv["2025-11"]["value"] == 3436.0 and rv["2026-10"]["value"] is None and rv["2026-10"]["yoy"] == 60.0
    assert rv["2026-10"]["pub"] == "2026-11-10"
    q3, q4 = j["eps"]
    assert q3 == {"period": "2026Q3", "start": "2026-07-01", "end": "2026-09-30", "value": None, "ytd": 78.76,       # 累計不冒充單季
                  "pub": "2026-11-12", "pub_kind": "announced", "status": "published"}
    assert q4["period"] == "2026Q4" and q4["status"] == "unpublished" and q4["pub_kind"] == "deadline" and q4["pub"] == "2027-03-31"
    assert [(e["date"], e["kind"], e["status"]) for e in j["events"]] == [("2026-11-12", "announce", "done"), ("2027-03-17", "ex", "upcoming")]
    assert j["events"][1]["cash"] == 6.0
    r = j["returns"]
    assert r["d1"]["pct"] == 1.0 and r["d1"]["from"] == DS[-2] and r["m1"]["pct"] is None and r["m1"]["from"] == "2026-11-24"
    assert r["ytd"]["from"] == "2025-12-31" and r["y1"]["from"] == "2025-12-24" and r["y1"]["taiex"] is not None


def test_timeline_owner_uses_research_history(owner, monkeypatch):
    j = _get(owner["c"], "/api/timeline/2330")
    assert j["close"][-1] == 140.0 and j["volume"][-1] == 4000 and j["adjusted"] is True and j["limits"] == []
    assert j["returns"]["d5"]["pct"] == round((140 / 135 - 1) * 100, 2) and j["owner_pending"] is True
    for s in ("TaiwanStockMarginPurchaseShortSale", "TaiwanStockMonthRevenue", "TaiwanStockFinancialStatements", "TaiwanStockDividend"):
        monkeypatch.setitem(fm._cache, (s, "2330", "x", None), {"rows": [], "ts": 1})
    monkeypatch.setattr(fm, "fm_get", lambda ds, code=None, start=None, **k: {"rows": [{"date": DS[-1], "MarginPurchaseTodayBalance": 27000}]})
    monkeypatch.setattr(fm, "sec_revenue", lambda c: {"months": [{"ym": "2026-10", "revenue": 5.872e11, "yoy": 60.0, "mom": 1.0}]})
    monkeypatch.setattr(fm, "sec_income", lambda c: {"quarters": [{"date": "2026-06-30", "eps": 27.25}, {"date": "2026-09-30", "eps": 29.43}]})
    monkeypatch.setattr(fm, "sec_dividend", lambda c: {"records": [{"cash": 7.0, "stock": 0.0, "ex_cash": "2026-12-11", "ex_stock": None}]})
    app_module._RESP_CACHE.clear()
    j = _get(owner["c"], "/api/timeline/2330")
    assert j["owner_pending"] is False and j["margin"][-1] == 27000 and j["margin"][-2] is None
    assert {r["period"]: r["value"] for r in j["revenue"]}["2026-10"] == 5872.0
    assert [(e["period"], e["value"], e["ytd"]) for e in j["eps"]] == [("2026Q2", 27.25, None), ("2026Q3", 29.43, 78.76), ("2026Q4", None, None)]
    assert {"date": "2026-12-11", "kind": "ex", "text": "除息", "cash": 7.0, "stock": None, "status": "done"} in j["events"]


def test_timeline_owner_result_is_never_served_to_member(owner):
    a = _get(owner["c"], "/api/timeline/2330")
    m = app_module.app.test_client()
    login(m)
    b = _get(m, "/api/timeline/2330")
    assert a["close"][-2] is not None and b["close"][-2] is None and _get(owner["c"], "/api/timeline/2330")["close"][-2] is not None


def test_timeline_otc_etf_and_no_trade(member):
    j = _get(member["c"], "/api/timeline/6488.TWO")
    assert j["foreign"][-2:] == [None, -5] and j["margin"][-1] == 900 and j["revenue"] == [] and j["eps"] == []
    j = _get(member["c"], "/api/timeline/0050")
    assert j["revenue"] == [] and j["eps"] == [] and "eps" not in j["limits"]
    member["uni"][0].update(no_trade_date=DS[-1])      # 當天沒成交：參考價不當成收盤
    su._ANY_IDX = None
    app_module._RESP_CACHE.clear()
    j = _get(member["c"], "/api/timeline/2330")
    assert j["quote"] is None and j["close"][-1] is None and j["returns"]["d1"]["pct"] is None


def test_quote_newer_than_index_is_appended_not_mislabelled(member, monkeypatch):
    monkeypatch.setattr(df, "twse_index_history_web", lambda months=12, budget=None: (PTS[:-1], None))
    j = _get(member["c"], "/api/timeline/2330")
    assert j["date"] == DS[-2] and j["dates"][-1] == DS[-1] and j["taiex"][-1] is None and j["close"][-1] == 101.0
    assert j["returns"]["taiex_date"] is None and j["returns"]["d1"]["taiex"] is None


def test_deadlines_and_unknown_status(env, monkeypatch):
    assert ui_data.revenue_deadline("2026-12") == "2027-01-11"            # 1/10 是星期日，順延
    assert ui_data.quarter_deadline("2026Q1", "半導體業") == "2026-05-15" and ui_data.quarter_deadline("2026Q1", "金融保險") is None
    monkeypatch.setattr(ui_data, "_now", lambda: datetime(2027, 4, 2, 9, 0))
    rows, _ = ui_data._eps("2330", "半導體業", {}, False)
    assert [(r["period"], r["status"]) for r in rows] == [("2026Q3", "published"), ("2026Q4", "unknown"), ("2027Q1", "unpublished")]


# ───────── 搜尋 ─────────
def test_screener_spark_and_sectors(member, monkeypatch):
    monkeypatch.setattr(su, "listing_ready", lambda: True)          # 掛牌總表已讀到；還沒讀到時照規則回「讀取中」
    c = member["c"]
    assert "spark" not in _get(c, "/api/screener?q=測試&limit=20")
    j = _get(c, "/api/screener?q=測試&limit=20&spark=1")
    assert len(j["items"]) == 20 and all(len(x["closes"]) == 61 for x in j["items"][:8]) and "closes" not in j["items"][8]
    assert j["items"][0]["closes"][-1] == 101.0 and j["items"][0]["closes"][-2] is None and j["spark"]["limits"] == ["closes"]
    j = _get(c, "/api/screener?q=電子零組&limit=8&spark=1")
    assert [s["name"] for s in j["sectors"]] == ["電子零組件業"] and j["sectors"][0]["scope"] == "上市"
    assert _get(c, "/api/screener?q=2330&limit=8&spark=1")["sectors"] == []


# ───────── 查詢次數與速度 ─────────
def test_query_count_does_not_grow_with_list_and_is_fast(member, monkeypatch):
    n = {"q": 0}
    real = type(store)._conn

    def spy(self, *a, **k):
        n["q"] += 1
        return real(self, *a, **k)
    rows = [{"code": r["code"], "market": r["market"]} for r in member["uni"]]
    with app_module.app.test_request_context():
        monkeypatch.setattr(type(store), "_conn", spy)
        cnt = []
        for k in (10, 100):                       # 上櫃法人另外查一次，所以從同時有上市與上櫃的 10 檔比起
            n["q"] = 0
            assert ui_data.watch_series(rows[:k])["ok"]
            cnt.append(n["q"])
        assert cnt[0] == cnt[1] <= 9, cnt      # 12/28 +1：補抓回來的三大法人金額（固定一次，不隨檔數增加）

        def p95(fn, times=20):
            ts = []
            for _ in range(times):
                t = time.perf_counter()
                fn()
                ts.append(time.perf_counter() - t)
            return sorted(ts)[int(times * 0.95) - 1] * 1000
        got = {"watch100": p95(lambda: ui_data.watch_series(rows[:100])), "daily": p95(lambda: ui_data.market_daily()),
               "timeline": p95(lambda: ui_data.timeline(member["uni"][0]))}
    print(json.dumps({k: round(v, 1) for k, v in got.items()}))
    assert max(got.values()) < 400, got                # 目標 100 毫秒；上限放寬，避免共用機器忙碌時誤判


def test_sector_index_recorded_from_same_response(env, monkeypatch):
    """類股指數和加權指數同一份回應：不另外連線；存檔失敗不影響加權指數。"""
    import sector_index
    sector_index._reset_for_test()
    calls = []
    rows = [{"日期": "1151224", "指數": n, "收盤指數": "100.00", "漲跌": "+", "漲跌點數": "1.00", "漲跌百分比": "1.01"}
            for n in ["發行量加權股價指數", *[f"測{chr(0x4e00 + i)}類指數" for i in range(12)]]]

    class R:
        status_code = 200

        def json(self):
            return rows
    monkeypatch.setattr(index_contrib, "_get", lambda url: calls.append(url) or R())
    assert index_contrib._fetch_index("openapi") and len(calls) == 1
    assert store.get_meta("tse_sector_index")["d"] == ["2026-12-24"]
    monkeypatch.setattr(sector_index, "parse", lambda r: 1 / 0)
    assert index_contrib._fetch_index("openapi")
    sector_index._reset_for_test()


def test_taifex_hist_marks_source(env):
    """每天的期貨未平倉記下來源；沿用沒有記號的舊紀錄時不補記號。"""
    who = {k: {"equiv_net_oi": -5} for k in ("外資及陸資", "投信", "自營商")}
    fut = lambda d, **k: {"futures": {"date": d, "items": who, **k}, "fetched_at": 100}
    assert taifex.update_hist(store, fut(DS[-2], source="finmind")) == DS[-2]
    assert taifex.update_hist(store, fut(DS[-1])) == DS[-1]
    h = store.get_meta("taifex_hist")
    assert h[DS[-2]]["src"] == "finmind" and h[DS[-1]]["src"] == "taifex"
    h[DS[-1]].pop("src")
    store.set_meta("taifex_hist", h)
    less = fut(DS[-1])
    less["futures"]["items"] = {"投信": {"equiv_net_oi": 1}}
    less["fetched_at"] = 200
    taifex.update_hist(store, less)
    assert "src" not in store.get_meta("taifex_hist")[DS[-1]]
