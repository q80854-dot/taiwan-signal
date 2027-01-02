"""2026-12-27 全站改版的後端資料：漲跌幅分布、和前一日／20 日平均比較、期貨與 P/C 歷史、重大訊息命中字、個股最近事件、
排行榜第三欄與爆量榜、每日歷史存檔（漲跌家數、估值、上櫃法人、月營收金額），以及測試程序全程擋外網。"""
import datetime as dt
import random
import threading
import time
import uuid

import pytest

import app as A
import fundamentals as fu
import market_extras as mx
import market_history as mh
import market_rankings
import material_news as mn
import members
import official_pack as op
import stock_events as se
import stock_universe as su
import taifex
from state_store import store

H = {"X-TS": "1"}
NOW = dt.datetime(2026, 12, 24, 18, 0, tzinfo=dt.timezone(dt.timedelta(hours=8)))      # 週四收盤後
HOL = {"2026-12-14"}                                                                      # 測試用假日（週一）
TABLES = ("breadth_daily", "valuation_daily", "inst_daily_otc", "revenue_monthly")


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    import freshness
    monkeypatch.setattr(freshness, "now_tpe", lambda: NOW)
    monkeypatch.setattr(mh, "_is_open", lambda d: d.weekday() < 5 and d.strftime("%Y-%m-%d") not in HOL)

    def clr():
        mh.ensure_tables()
        with store._conn() as c:
            for t in (*TABLES, "material_news", "official_volume"):
                try:
                    c.execute(f"DELETE FROM {t}")
                except Exception:
                    pass
        mh._done.clear(); mh._retry_at.clear(); A._SURGE_BASE.clear(); A._RESP_CACHE.clear()
        su._breadth_seen["k"] = None
        fu._cache.pop("valuation_map", None); fu._cache.pop("monthly_revenue", None)
    clr()
    mx_old = dict(mx._cache)
    yield
    clr()
    mx._cache.clear(); mx._cache.update(mx_old)


def _s(code, close=100.0, pct=0.0, mk="TSE", date="2026-12-24", chg=None, **k):
    return {"code": code, "name": "股" + code, "market": mk, "close": close, "change_pct": pct,
            "change": round(close - close / (1 + pct / 100), 4) if chg is None else chg, "quote_date": date,
            "is_etf": code.startswith("00"), "volume_lots": 2000, "sector": "電子", **k}


def _brd(day, up=500, n=1000, **k):
    return {"quote_date": day, "phase": "close", "total": n, "covered": n, "advancers": up, "decliners": n - up - 100,
            "unchanged": 100, "limit_up": 10, "limit_down": 2, "dist": [2, 0, 0, n - up - 102, 100, up - 10, 0, 0, 10], **k}


# ───────── 1 分布 ─────────
def test_dist_boundaries_exact():
    pcts = [-5.01, -5.0, -4.99, -2.0, -1.99, -0.01, 0.0, 0.01, 1.99, 2.0, 4.99, 5.0, 9.0]
    b = su.breadth_of([_s(f"{1000 + i}", pct=p) for i, p in enumerate(pcts)])
    assert b["dist"] == [0, 2, 2, 2, 1, 2, 2, 2, 0]
    assert len(su.DIST_BINS) == 9


def test_dist_sums_match_breadth_random():
    rnd = random.Random(7)
    rows = []
    for i in range(1500):
        prev = rnd.choice([8.5, 23.4, 77.7, 310.0, 640.0, 1500.0])
        lu, ld = su.limit_prices(prev)
        c = rnd.choice([lu, ld, prev, round(prev * (1 + rnd.uniform(-.099, .099)), 2)])
        rows.append(_s(f"{1000 + i}", close=c, pct=round((c / prev - 1) * 100, 2), chg=round(c - prev, 4)))
    b = su.breadth_of(rows)
    d = b["dist"]
    assert sum(d) == b["covered"] and sum(d[:4]) == b["decliners"] and sum(d[5:]) == b["advancers"]
    assert d[4] == b["unchanged"] and d[0] == b["limit_down"] > 0 and d[8] == b["limit_up"] > 0


def test_no_price_limit_stock_not_limit_up():
    rows = [_s("6999", close=140.0, pct=40.0, chg=40.0), _s("6998", close=110.0, pct=10.0, chg=10.0),
            _s("6997", close=60.0, pct=-40.0, chg=-40.0)]
    b = su.breadth_of(rows)
    assert b["limit_up"] == 1 and b["limit_down"] == 0 and b["dist"] == [0, 1, 0, 0, 0, 0, 0, 1, 1]
    b = su.breadth_of(rows, {"6998"})                    # 在「無漲跌幅限制」名單裡：剛好 +10% 也不算漲停
    assert b["limit_up"] == 0 and b["dist"][7] == 2


def test_breadth_mismatch_no_total_dist_and_etf_excluded(monkeypatch):
    rows = [_s("1101", pct=1.0), _s("0050", pct=3.0), _s("5501", pct=-3.0, mk="OTC", date="2026-12-23")]
    monkeypatch.setattr(su, "build_live_universe", lambda *a, **k: rows)
    b = su.get_market_breadth()
    assert b["dates_mismatch"] and b["dist"] is None and sum(b["tse"]["dist"]) == 1 and b["otc"]["dist"][2] == 1
    rows[2]["quote_date"] = "2026-12-24"
    b = su.get_market_breadth()
    assert b["dist"] == [0, 0, 1, 0, 0, 1, 0, 0, 0] and [x["k"] for x in b["dist_bins"]][0] == "limit_down"


# ───────── 2 比較 ─────────
def test_prev_days_skips_weekend_and_holiday():
    assert mh.prev_days("2026-12-16", 3) == ["2026-12-15", "2026-12-11", "2026-12-10"]


def test_compare_needs_true_previous_day_and_full_window():
    days = mh.prev_days("2026-12-24", 20)
    hist = {d: {"value": 100 + i} for i, d in enumerate(days)}
    r = mh.compare("2026-12-24", hist, ("value",))
    assert r["prev"] == {"date": "2026-12-23", "value": 100} and r["have"] == 20
    assert r["avg"]["value"] == 109.5 and r["avg"]["from"] == days[-1] and r["avg"]["to"] == "2026-12-23"
    del hist[days[7]]                                   # 中間缺一天：不湊平均
    r = mh.compare("2026-12-24", hist, ("value",))
    assert r["avg"] is None and r["have"] == 7 and r["prev"]
    del hist["2026-12-23"]                              # 缺前一交易日：不拿更早的一天冒充
    assert mh.compare("2026-12-24", hist, ("value",))["prev"] is None
    assert mh.compare("2026-12-24", {}, ("value",)) == {"prev": None, "avg": None, "avg_days": 20, "have": 0}


def test_breadth_cmp_from_archive():
    for d in mh.prev_days("2026-12-24", 20):
        assert mh.save_breadth("TSE", _brd(d, up=400)) == 1
    mh._done.clear()
    assert mh.save_breadth("OTC", _brd("2026-12-23", up=300, n=800)) == 1
    b = {"tse": _brd("2026-12-24"), "otc": _brd("2026-12-24"), "dates_mismatch": False}
    c = A._breadth_cmp(b)
    assert c["tse"]["prev"]["advancers"] == 400 and c["tse"]["avg"]["advancers"] == 400
    assert c["otc"]["prev"]["advancers"] == 300 and c["otc"]["avg"] is None and c["otc"]["have"] == 1
    assert c["all"]["prev"]["advancers"] == 700 and c["all"]["avg"] is None
    b["tse"]["phase"] = "intraday"
    c = A._breadth_cmp(b)
    assert c["tse"] is None and c["all"] is None


def test_turnover_cmp():
    ds = ["2026-12-24"] + mh.prev_days("2026-12-24", 20)
    st = {d: {"value": 10, "shares": 2, "trades": 1} for d in ds}
    st["2026-12-24"]["value"] = 30
    r = A._turnover_cmp(st)
    assert r["date"] == "2026-12-24" and r["avg"]["value"] == 10 and r["prev"]["value"] == 10
    assert A._turnover_cmp({}) is None


# ───────── 3 期貨／P/C 歷史 ─────────
def _hist(days, src="taifex"):
    return {d: {"v": taifex.FUT_V, "equiv": {"外資及陸資": -100 - i, "投信": 5, "自營商": 7}, "pcr_oi": 90.0 + i,
                **({"src": src} if src else {})} for i, d in enumerate(days)}


def test_taifex_history_series_and_five_days_ago():
    days = sorted(mh.prev_days("2026-12-24", 45))
    h = _hist(days)
    gap = days[-3]
    h.pop(gap)
    out = {"date": "2026-12-24", "source": "taifex", "pcr": {"date": "2026-12-24", "oi_ratio": 120.0},
           "items": {"外資及陸資": {"equiv_net_oi": -999}, "投信": {"equiv_net_oi": 1}, "自營商": {"equiv_net_oi": 2}}}
    r = taifex.history_fields(out, [{"date": "2026-12-24", "oi_ratio": 120.0}], h)
    assert len(r["history"]) == 40 and r["history"][-1] == {"d": "2026-12-24", "pcr": 120.0, "foreign": -999, "trust": 1, "dealer": 2}
    assert r["history_missing"] == [gap]
    five = mh.prev_days("2026-12-24", 5)[4]
    assert r["d5"]["futures"]["date"] == five == r["d5"]["pcr"]["date"]
    h.pop(five)
    r = taifex.history_fields(out, [], h)
    assert r["d5"] == {"futures": None, "pcr": None}
    h["2026-12-01"] = {"v": 1, "equiv": {"外資及陸資": 1}}      # 舊版未驗證的歷史不採用
    assert all(x["d"] != "2026-12-01" or x["foreign"] != 1 for x in taifex.history_fields(out, [], h)["history"])


def _fut(day, eq, **k):
    return {"date": day, "v": taifex.FUT_V, "items": {w: {"tx_net_oi": eq, "equiv_net_oi": eq, "tx_long": 1, "tx_short": 2}
                                                      for w in ("外資及陸資", "投信", "自營商")}, **k}


def _tx(monkeypatch, fut, hist, pcr=None):
    """用固定的期交所資料跑 summary：回傳 (站主版, 會員版)。"""
    v = {"futures": fut, "pcr": pcr or [], "errors": [], "stale": [], "fetched_at": 5}
    monkeypatch.setattr(taifex, "_tpe_now", lambda: NOW)
    monkeypatch.setattr(taifex, "get_taifex", lambda force=False: v)
    monkeypatch.setitem(taifex._cache, "v", v)
    st = _Meta({"taifex_hist": hist})
    return taifex.summary(st), taifex.summary(st, official_only=True)


class _Meta:
    def __init__(self, m):
        self.m = m

    def get_meta(self, k, default=None):
        return self.m.get(k, default)

    def read_meta(self, k):
        return ("ok" if k in self.m else "missing"), self.m.get(k)

    def set_meta(self, k, v):
        self.m[k] = v
        return True


def test_taifex_member_never_sees_finmind_numbers(monkeypatch):
    """第 1 項：最新一日是 FinMind 補的。會員的頂層數字、五日變化、判讀、歷史都只能來自期交所。"""
    days = sorted(mh.prev_days("2026-12-24", 6))
    pcr = [{"date": d, "oi_ratio": 90.0} for d in (*days, "2026-12-24")]
    own, mem = _tx(monkeypatch, _fut("2026-12-24", -77777, source="finmind"), _hist(days), pcr)
    assert own["foreign_equiv_net_oi"] == -77777 and own["foreign_chg_5d"] == -77777 + 101 and own["source"] == "finmind"
    assert "77777" not in str(mem) and "finmind" not in str(mem) and "77676" not in str(mem)
    assert mem["date"] == days[-1] and mem["foreign_equiv_net_oi"] == -105 and mem["items"]["投信"]["tx_net_oi"] is None
    assert mem["stale"][0] == "futures" and own["stale"] == []            # 期交所還沒更新：照實標示
    assert mem["pcr"]["date"] == "2026-12-24" and mem["history"][-1]["pcr"] == 90.0 and mem["history"][-1]["foreign"] is None
    _, mem = _tx(monkeypatch, _fut("2026-12-24", -77777, source="finmind"), {})   # 完全沒有官方存檔：留空，不補
    assert mem["items"] == {} and mem["date"] is None and "foreign_equiv_net_oi" not in mem and "foreign_note" not in mem


def test_taifex_member_five_day_change_needs_official_base(monkeypatch):
    """第 1 項：最新一天是官方，五日前是 FinMind（或來源不明）→ 會員不給差值，否則可以反推。"""
    days = sorted(mh.prev_days("2026-12-24", 6))
    pcr = [{"date": d, "oi_ratio": 90.0} for d in (*days, "2026-12-24")]
    for src, shown in (("taifex", True), ("finmind", False), (None, False)):
        own, mem = _tx(monkeypatch, _fut("2026-12-24", -500), _hist(days, src=src), pcr)
        assert own["foreign_chg_5d"] == -399 and own["d5"]["futures"]["foreign"] == -101
        assert mem["foreign_equiv_net_oi"] == -500
        assert ("foreign_chg_5d" in mem, mem["d5"]["futures"] is not None) == (shown, shown)
        assert all((x["foreign"] is not None) == shown for x in mem["history"][:-1]) and all("src" not in x for x in mem["history"])
        assert [x.get("src") for x in own["history"][:-1]] == [{"taifex": None, None: "unknown"}.get(src, src)] * 6


def test_taifex_backfilled_history_keeps_source(monkeypatch):
    """第 2 項：前一天的歷史沒寫成功，隔天補寫時要帶原本的來源。"""
    monkeypatch.setattr(taifex, "_tpe_now", lambda: NOW)
    for src, want in ((dict(source="finmind"), "finmind"), ({}, "taifex")):
        st = _Meta({"taifex_last": {"futures": _fut("2026-12-23", 9, **src), "futures_fa": 5, "fetched_at": 5, "rv": taifex.FUT_V}})
        assert taifex.update_hist(st, {"futures": _fut("2026-12-24", 10), "fetched_at": 9}) == "2026-12-24"
        h = st.m["taifex_hist"]
        assert h["2026-12-23"]["src"] == want and h["2026-12-24"]["src"] == "taifex"


# ───────── 5 個股最近事件 ─────────
def test_parse_period_formats():
    assert se.parse_period("115/12/21～115/12/28") == ("2026-12-21", "2026-12-28")
    assert se.parse_period("1151224~1151231") == ("2026-12-24", "2026-12-31")
    assert se.parse_period("2026-12-23") == ("2026-12-23", "2026-12-23")
    assert se.parse_period("另行公告") == (None, None) and se.parse_period("115/13/45") == (None, None)


def _news(code, date, subject, time="10:00:00"):
    mn.archive([{"code": code, "name": "", "market": "上市", "date": date, "time": time, "subject": subject, "clause": "",
                 "fact_date": None, "detail": "", "category": "其他", "level": "low"}])


def test_events_nearest_and_unavailable(monkeypatch):
    import calendar_events as ce
    import data_fetcher
    import requests
    monkeypatch.setattr(data_fetcher, "_fetch_official_holiday_set", lambda: set())       # 休市表固定，不受執行順序影響
    monkeypatch.setattr(requests, "get", lambda *a, **k: pytest.fail("不可在請求路徑連外"))
    monkeypatch.setitem(ce._cache, "ex60", (0, {"items": [
        {"date": "2026-12-28", "code": "1101", "type": "除息", "cash": "1.50000000", "market": "上市"},
        {"date": "2026-12-20", "code": "1102", "type": "息", "cash": "", "market": "上市"}], "unavailable_markets": []}, 1))
    mx._cache.update(ts=0, v={"twse_disposal": {"1101": {"period": "115/12/21～115/12/28", "reason": "連續三次"},
                                                 "1104": {"period": "115/12/01～115/12/10", "reason": "x"}},
                              "otc_attention": {"5501": {"period": "2026-12-23", "reason": "漲幅異常"}}})
    store.set_meta("material_news_last_poll", {"ok": {"上市": True, "上櫃": True}})
    _news("1102", "2026-12-20", "舊公告"); _news("1102", "2026-12-22", "公告 A", "09:00:00"); _news("1102", "2026-12-22", "公告 B", "17:00:00")
    _news("1103", "2026-10-01", "超過 30 天")
    r = se.nearest(["1101", "1102", "1103", "1104", "5501"])
    assert [e["kind"] for e in r["1101"]["events"]] == ["disposal", "exdiv"] and r["1101"]["event"]["days"] == 0
    assert r["1101"]["events"][1]["text"] == "除息，現金股利 1.5 元" and r["1101"]["events"][1]["days"] == 4
    assert r["1102"]["event"]["text"] == "公告 B" and r["1102"]["event"]["days"] == -2
    assert r["1103"] == {"event": None, "events": [], "unavailable": []} == r["1104"]
    assert r["5501"]["event"]["kind"] == "attention"
    mx._cache.update(v=None)
    monkeypatch.setattr(mx, "_load_last_good", lambda *a: None)
    monkeypatch.setattr(ce, "_cache", {})
    monkeypatch.setattr(ce, "_load_last_good", lambda m, t: (None, None))
    store.set_meta("material_news_last_poll", None)
    assert se.nearest(["1103"])["1103"] == {"event": None, "events": [], "unavailable": ["處置／注意", "除權息", "重大訊息"]}


def test_news_poll_failure_is_reported_per_market():
    """第 6 項：最近一次巡檢某個市場失敗，那個市場的股票要標讀不到；已存的舊公告照列。"""
    old = store.get_meta("material_news_last_poll")
    try:
        store.set_meta("material_news_last_poll", {"ok": {"上市": True, "上櫃": False}})
        _news("5501", "2026-12-20", "舊公告")
        has = lambda x: "重大訊息" in x["unavailable"]
        r = se.nearest({"1101": "TSE", "5501": "OTC", "5502": "上櫃", "9999": None})
        assert [has(r[c]) for c in ("1101", "5501", "5502", "9999")] == [False, True, True, True]
        assert r["5501"]["event"]["text"] == "舊公告" and r["5502"]["event"] is None
        assert has(se.nearest(["1101"])["1101"])                 # 不知道市場：保守標示
        store.set_meta("material_news_last_poll", {"ok": {"上市": False, "上櫃": False}})
        assert se.nearest(["1101"])["1101"]["unavailable"].count("重大訊息") == 1
    finally:
        store.set_meta("material_news_last_poll", old)


def test_revenue_due_only_before_deadline(monkeypatch):
    fu._cache["monthly_revenue"] = {"ts": 0, "data": {"1101": {"period": "11511"}, "1102": {"period": "11510"}}}
    for f in ("_watch", "_exdiv", "_news"):
        monkeypatch.setattr(se, f, lambda *a: None)
    monkeypatch.setattr(se, "_today", lambda: "2026-12-07")
    r = se.nearest(["1101", "1102"])
    assert r["1101"]["event"] is None                    # 已有最新一期
    e = r["1102"]["event"]
    assert e["kind"] == "revenue_due" and e["is_deadline"] and e["date"] == "2026-12-10" and "11 月營收" in e["text"]
    monkeypatch.setattr(se, "_today", lambda: "2026-12-11")
    assert se.nearest(["1102"])["1102"]["event"] is None


def test_watchlist_rows_carry_event(monkeypatch):
    monkeypatch.setattr(su, "build_live_universe", lambda *a, **k: [_s("1101")])
    monkeypatch.setattr(su, "watch_codes", lambda: set())
    monkeypatch.setattr(mx, "get_flags", lambda *a, **k: {})
    monkeypatch.setattr(members, "_overlay_fresh_quotes", lambda rows: None)
    monkeypatch.setattr(se, "nearest", lambda cs: {"1101": {"event": {"kind": "news"}, "events": [], "unavailable": []}})
    r = members.build_rows([{"code": "1101", "market": "TSE"}])[0]
    assert r["event"] == {"kind": "news"} and r["event_unavailable"] == []

    def boom(cs):
        raise RuntimeError("db")
    monkeypatch.setattr(se, "nearest", boom)
    r = members.build_rows([{"code": "1101", "market": "TSE"}])[0]
    assert r["event"] is None and r["event_unavailable"] == ["全部"]


# ───────── 6 排行榜 ─────────
def _market(n=320, vol=2000):
    return [_s(f"{1000 + i}", pct=1.0, volume_lots=vol) for i in range(n)]


def test_rankings_extra_columns_and_surge(monkeypatch):
    rows = _market() + [_s("0050", pct=1.0, volume_lots=900000), _s("2901", pct=2.0, volume_lots=900)]
    rows[0]["volume_lots"] = 30000
    monkeypatch.setattr(su, "build_live_universe", lambda *a, **k: rows)
    monkeypatch.setattr(su, "get_universe_data_meta", lambda: {})
    base = mh.prev_days("2026-12-24", 5)
    for d in base:
        store.upsert_official_volumes([(s["code"], d, 2000 if s["code"] != "2901" else 10) for s in rows])
    store.upsert_inst_daily("2026-12-24", {"1000": {"name": "", "foreign_net": 5, "trust_net": -2, "total_net": 0}})
    fu._cache["valuation_map"] = {"ts": 0, "data": {"1000": {"pe": 12.5, "source": "twse_web", "date": "2026-12-24"},
                                                    "1001": {"pe": None, "source": "twse_web", "date": "2026-12-24"}}}
    with A.app.test_request_context():
        j = A.app.view_functions["api_market_rankings"].__wrapped__().get_json() if hasattr(
            A.app.view_functions["api_market_rankings"], "__wrapped__") else A.app.view_functions["api_market_rankings"]().get_json()
    t = j["markets"]["TSE"]
    assert [r["code"] for r in t["surge"]] == ["1000"] and t["surge"][0]["vol_ratio"] == 15.0
    assert t["surge"][0]["avg_vol_5d"] == 2000 and t["surge_info"] == {"date": "2026-12-24", "base": [base[-1], base[0]], "reason": None}
    r = next(x for x in t["volume"] if x["code"] == "1000")
    assert (r["foreign"], r["trust"], r["inst_total"], r["pe"]) == (5, -2, 0, 12.5)
    r = next(x for x in t["volume"] if x["code"] == "1001")
    assert r["foreign"] is None and r["pe"] is None      # 沒列到不當 0；沒有本益比留空
    assert j["extra_dates"]["inst"] == {"TSE": "2026-12-24", "OTC": None} and j["surge_rule"]["min_volume_lots"] == 1000
    assert j["markets"]["OTC"]["surge"] is None


def test_surge_missing_base_day_gives_none():
    rows = _market()
    for d in mh.prev_days("2026-12-24", 5)[:4]:
        store.upsert_official_volumes([(s["code"], d, 100) for s in rows])
    L, info = A._rank_surge(rows, "2026-12-24", "close")
    assert L is None and "全市場成交量" in info["reason"]
    store.upsert_official_volumes([(s["code"], mh.prev_days("2026-12-24", 5)[4], 100) for s in rows])
    assert len(A._rank_surge(rows, "2026-12-24", "close")[0]) == 20       # 補齊後不會被舊的空基期卡住
    assert A._rank_surge(rows, "2026-12-24", "intraday")[0] is None


def test_surge_base_reloads_after_backfill_or_correction():
    """第 4 項：基期已經讀過之後，補檔、更正都要反映；沒變動時不重查。"""
    tse, otc = _market(), [_s(f"{5000 + i}", mk="OTC") for i in range(310)]
    base = mh.prev_days("2026-12-24", 5)
    for d in base:
        assert store.upsert_official_volumes([(s["code"], d, 100) for s in tse]) is True
    assert A._rank_surge(tse, "2026-12-24", "close")[0][0]["vol_ratio"] == 20.0
    assert A._rank_surge(otc, "2026-12-24", "close")[0] is None          # 上櫃還沒有：不列
    assert A._surge_base(base) is A._surge_base(base)
    for d in base:
        store.upsert_official_volumes([(s["code"], d, 100) for s in otc])
    assert len(A._rank_surge(otc, "2026-12-24", "close")[0]) == 20
    store.upsert_official_volumes([("1000", d, 1000) for d in base])     # 更正：均量 1,000 → 2 倍
    one = next(s for s in tse if s["code"] == "1000")
    one["volume_lots"] = 90000                                           # 排第一才看得到它的倍數
    r = A._rank_surge(tse, "2026-12-24", "close")[0][0]
    assert (r["code"], r["avg_vol_5d"], r["vol_ratio"]) == ("1000", 1000, 90.0)


def test_failed_volume_write_is_retried(monkeypatch):
    rows = [_s(f"{1000 + i}") for i in range(300)]
    monkeypatch.setattr(su, "_ov_persisted", {})
    monkeypatch.setattr(su, "_today_if_pre_close", lambda: None)
    real = type(store)._conn

    def boom(self, *a, **k):
        raise RuntimeError("db")
    store._ensure_ov()
    monkeypatch.setattr(type(store), "_conn", boom)
    su._persist_official_volumes(rows)
    assert su._ov_persisted == {}
    monkeypatch.setattr(type(store), "_conn", real)
    su._persist_official_volumes(rows)
    assert len(su._ov_persisted) == 1 and store.get_official_volumes("1000") == {"2026-12-24": 2000}


def test_unknown_volume_not_stored_but_real_zero_is(monkeypatch):
    """第 3 項：備援底表的未知量是 0＋volume_unknown，不可存成官方 0 張；官方真的 0 張照存。"""
    monkeypatch.setattr(su, "_ov_persisted", {})
    monkeypatch.setattr(su, "_today_if_pre_close", lambda: None)
    rows = [_s(f"{1000 + i}") for i in range(300)] + [_s("2001", volume_lots=0, volume_unknown=True), _s("2002", volume_lots=0)]
    su._persist_official_volumes(rows)
    assert store.get_official_volumes("2001") == {} and store.get_official_volumes("2002") == {"2026-12-24": 0}
    assert store.get_official_volumes("1000") == {"2026-12-24": 2000}


def test_rank_extra_finmind_day_only_owner(monkeypatch):
    import research_access
    store.upsert_inst_daily("2026-12-24", {"1000": {"foreign_net": 9, "trust_net": 0, "total_net": 9}})
    store.upsert_inst_daily("2026-12-23", {"1000": {"foreign_net": 1, "trust_net": 0, "total_net": 1}})
    store.set_meta("inst_source:2026-12-24", {"source": "finmind"})
    try:
        monkeypatch.setattr(research_access, "allowed", lambda: False)
        x = A._rank_extra()
        assert x["dates"]["inst"]["TSE"] == "2026-12-23" and x["inst"]["TSE"]["1000"][0] == 1
        monkeypatch.setattr(research_access, "allowed", lambda: True)
        assert A._rank_extra()["inst"]["TSE"]["1000"][0] == 9
    finally:
        store.set_meta("inst_source:2026-12-24", None)


def test_inst_rank_rows_have_value_and_pe(monkeypatch):
    monkeypatch.setattr(su, "build_live_universe", lambda *a, **k: [_s("1101", trade_value=5e8), _s("1102", volume_lots=None)])
    fu._cache["valuation_map"] = {"ts": 0, "data": {"1101": {"pe": 9.9, "source": "twse_web", "date": "2026-12-24"}}}
    v = {"foreign_net": 1, "trust_net": 1, "total_net": 2, "dealer_net": 0}
    r = A._inst_rank_compute({"1101": v, "1102": v}, {"date": "20261224", "source": "twse_t86"})
    by = {x["code"]: x for x in r["foreign_buy"]}
    assert by["1101"]["value_yi"] == 5.0 and by["1101"]["pe"] == 9.9 and r["pe_date"] == "2026-12-24"
    assert by["1102"]["value_yi"] is None and by["1102"]["pe"] is None


def test_inst_ranks_unknown_volume_is_null(monkeypatch):
    """第 7 項：單日榜與累計榜，成交量未知要回 null；真的 0 張維持 0。"""
    monkeypatch.setattr(su, "build_live_universe", lambda *a, **k: [_s("1101", volume_lots=0, volume_unknown=True), _s("1102", volume_lots=0)])
    v = {"foreign_net": 1, "trust_net": 1, "total_net": 2, "dealer_net": 0}
    one = A._inst_rank_compute({"1101": v, "1102": v}, {"date": "20261224", "source": "twse_t86"})
    days = ["2026-12-24"] + mh.prev_days("2026-12-24", 3)
    for d in days:
        store.upsert_inst_daily(d, {c: {"foreign_net": 1, "trust_net": 1, "total_net": 2} for c in ("1101", "1102")})
    monkeypatch.setattr(market_rankings, "_inst_trading_chain", lambda ds: (days, None))
    monkeypatch.setattr(store, "get_inst_dates", lambda limit=3: days)
    for r in (one, A._inst_cum_compute(3)):
        by = {x["code"]: x for x in r["foreign_buy"]}
        assert by["1101"]["volume_lots"] is None and by["1101"]["value_yi"] is None and by["1102"]["volume_lots"] == 0


# ───────── 7 存檔 ─────────
def test_breadth_not_saved_on_holiday_partial_future_or_intraday(monkeypatch):
    assert mh.save_breadth("TSE", _brd("2026-12-14")) == 0          # 休市
    assert mh.save_breadth("TSE", _brd("2026-12-19")) == 0          # 週六
    assert mh.save_breadth("TSE", _brd("2026-12-25")) == 0          # 未來
    assert mh.save_breadth("TSE", _brd("2026-12-23", n=700, up=300)) == 0
    assert mh.save_breadth("TSE", dict(_brd("2026-12-23"), phase="intraday")) == 0
    import freshness
    monkeypatch.setattr(freshness, "now_tpe", lambda: NOW.replace(hour=13, minute=40))
    assert mh.save_breadth("TSE", _brd("2026-12-24")) == 0          # 當天 14:00 前
    assert mh.breadth_history("TSE", "2026-01-01") == {}


def test_breadth_resave_updates_but_not_by_partial():
    mh.save_breadth("TSE", _brd("2026-12-23", up=500))
    mh.save_breadth("TSE", _brd("2026-12-23", up=510))
    assert mh.breadth_history("TSE", "2026-12-01")["2026-12-23"]["advancers"] == 510
    mh.save_breadth("TSE", _brd("2026-12-23", up=400, n=850))       # 檔數少很多：不覆蓋
    h = mh.breadth_history("TSE", "2026-12-01")["2026-12-23"]
    assert h["covered"] == 1000 and len(h["dist"]) == 9


def test_universe_hook_saves_breadth(monkeypatch):
    rows = [_s(f"{1000 + i}", pct=1.0) for i in range(850)] + [_s("0050", pct=1.0)]
    su._persist_breadth(rows, 1.0)
    assert mh.breadth_history("TSE", "2026-12-01")["2026-12-24"]["advancers"] == 850
    monkeypatch.setattr(mh, "save_breadth", lambda *a: pytest.fail("同一份底表不重算"))
    su._persist_breadth(rows, 1.0)


def test_valuation_archive_and_failure_does_not_break_fetch(monkeypatch):
    tw = {f"{1000 + i}": {"pe": 10.5 if i else None, "yield_pct": 3.1, "pb": 1.2, "source": "twse_web", "date": "2026-12-24"} for i in range(850)}
    monkeypatch.setattr(fu, "_fetch_twse_valuation_web", lambda: tw)
    monkeypatch.setattr(fu, "_fetch_tpex_valuation", lambda: {})
    assert len(fu.fetch_valuation_map()) == 850
    assert mh.valuation_series("1001") == [{"d": "2026-12-24", "pe": 10.5, "yield_pct": 3.1, "pb": 1.2}]
    assert mh.valuation_series("1000")[0]["pe"] is None
    fu._cache.pop("valuation_map"); mh._done.clear()
    monkeypatch.setattr(mh, "_upsert_codes", lambda *a: (_ for _ in ()).throw(RuntimeError("db")))
    assert len(fu.fetch_valuation_map()) == 850                     # 存檔失敗不影響估值表


def test_upsert_codes_skips_same_rows():
    rows = {"1101": (1.5, None, 2.0), "1102": (3.0, 1.0, 1.0)}
    c = ("pe", "yield_pct", "pb")
    assert mh._upsert_codes("valuation_daily", c, "2026-12-24", rows) == 2
    assert mh._upsert_codes("valuation_daily", c, "2026-12-24", rows) == 0
    assert mh._upsert_codes("valuation_daily", c, "2026-12-24", dict(rows, **{"1101": (1.6, None, 2.0)})) == 1


def test_otc_inst_archive_not_in_inst_daily(monkeypatch):
    raw = [{"SecuritiesCompanyCode": f"{5000 + i}", "Date": "1151224",
            "Foreign Investors include Mainland Area Investors (Foreign Dealers excluded)-Difference": "2500",
            "SecuritiesInvestmentTrustCompanies-Difference": "0", "Dealers-Difference": "-1000", "TotalDifference": "1500"}
           for i in range(450)] + [{"SecuritiesCompanyCode": "712345", "Date": "1151224"}]
    monkeypatch.setattr(op, "_get_list", lambda u: raw)
    assert len(op._tpex_inst_map()) == 450
    assert mh.otc_inst_series("5000") == [{"d": "2026-12-24", "foreign_net": 3, "trust_net": 0, "dealer_net": -1, "total_net": 2}]
    d, m = mh.otc_inst_latest()
    assert d == "2026-12-24" and len(m) == 450
    with store._conn() as c:
        assert not c.execute("SELECT 1 FROM inst_daily WHERE code='5000'").fetchone()


REV = {"公司代號": "1101", "公司名稱": "台泥", "產業別": "水泥工業", "資料年月": "11511", "營業收入-當月營收": "13955298",
       "營業收入-上月營收": "16357176", "營業收入-去年當月營收": "13121753", "營業收入-上月比較增減(%)": "-14.68",
       "營業收入-去年同月增減(%)": "6.35", "累計營業收入-當月累計營收": "143360999", "累計營業收入-去年累計營收": "136442298",
       "累計營業收入-前期比較增減(%)": "5.07"}


def test_revenue_amounts_from_official_row():
    row = fu._rev_row(REV, "twse_openapi")
    mh.save_revenue({"1101": row, "9999": {"period": "11511", "revenue": None}, "8888": {"period": "bad", "revenue": 1.0}})
    s = mh.revenue_series("1101")
    assert [x["period"] for x in s] == ["2025-11", "2026-10", "2026-11"]
    assert s[2] == {"period": "2026-11", "revenue": 13955298, "revenue_pm": 16357176, "revenue_ly": 13121753,
                    "cum_revenue": 143360999, "cum_revenue_ly": 136442298, "own": True}
    assert s[1]["revenue"] == 16357176 and s[1]["cum_revenue"] is None and s[1]["own"] is False
    assert s[0]["revenue"] == 13121753 and s[0]["cum_revenue"] == 136442298
    # 後一期帶出來的「上月營收」不可蓋掉該期自己的公告
    mh.save_revenue({"1101": dict(row, period="11512", revenue=1.0, revenue_pm=2.0, revenue_ly=None)})
    s = {x["period"]: x for x in mh.revenue_series("1101")}
    assert s["2026-11"]["revenue"] == 13955298 and s["2026-11"]["own"] and s["2026-12"]["revenue"] == 1
    assert mh.revenue_series("9999") == [] == mh.revenue_series("8888")


def test_revenue_saved_on_fetch_without_touching_yoy_history(monkeypatch):
    monkeypatch.setattr(fu, "_fetch_twse_monthly_revenue", lambda: {"1101": fu._rev_row(REV, "twse_openapi")})
    monkeypatch.setattr(fu, "_fetch_tpex_monthly_revenue", lambda: {})
    monkeypatch.setattr(fu, "_fetch_mops_period", lambda p: {})
    fu.fetch_monthly_revenue_map(force=True)
    assert mh.revenue_series("1101")[-1]["cum_revenue"] == 143360999


def test_prune_retention():
    mh.ensure_tables()
    with store._conn() as c:
        for d in ("2020-01-01", "2026-12-01"):
            c.execute("INSERT INTO valuation_daily (code,trade_date,pe) VALUES (?,?,?)", ("1101", d, 1.0))
            c.execute("INSERT INTO breadth_daily (trade_date,market,covered) VALUES (?,?,?)", (d, "TSE", 1))
        c.execute("INSERT INTO revenue_monthly (code,period,revenue,own) VALUES (?,?,?,?)", ("1101", "2010-01", 1, 1))
    assert mh.prune() == {"breadth_daily": 1, "valuation_daily": 1, "inst_daily_otc": 0, "revenue_monthly": 1}


# ───────── 端點 ─────────
@pytest.fixture()
def cl(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "cid.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "secret-for-test")
    members._ready["ok"] = False
    c = A.app.test_client()
    sub = "cd-" + uuid.uuid4().hex[:8]
    members.upsert_member(sub, sub + "@example.test", "會員")
    c.set_cookie(members.COOKIE, members.sign({"sub": sub, "exp": int(time.time()) + 3600}))
    return c


def test_material_news_hits_and_scope(cl, monkeypatch):
    monkeypatch.setattr(fu, "fetch_material_news_risk_map", lambda: {"1101": [{"date": "1151224", "subject": "公告更換簽證會計師暨重大虧損"}]})
    monkeypatch.setattr(fu, "material_news_fetch_ok", lambda: True)
    monkeypatch.setattr(su, "build_universe", lambda *a, **k: [])
    j = cl.get("/api/material_news", headers=H).get_json()
    assert j["items"][0]["hits"] == ["更換簽證會計師", "重大虧損"]
    assert j["scope"]["markets"] == ["上市"] and j["scope"]["otc_in_list"] is False and "掏空" in j["keywords"]


def test_breadth_and_taifex_endpoints_for_member(cl, monkeypatch):
    monkeypatch.setattr(su, "build_live_universe", lambda *a, **k: [_s("1101", pct=1.0)])
    monkeypatch.setattr(su, "get_universe_data_meta", lambda: {})
    j = cl.get("/api/market/breadth", headers=H).get_json()
    assert sum(j["tse"]["dist"]) == 1 and j["cmp"]["tse"]["prev"] is None and len(j["dist_bins"]) == 9
    s = {"date": "2026-12-24", "items": {}, "history": [{"d": "2026-12-24", "foreign": 1, "trust": 1, "dealer": 1, "pcr": 80.0, "src": "finmind"}],
         "d5": {"futures": None, "pcr": None}}
    seen = []
    monkeypatch.setattr(taifex, "summary", lambda st, official_only=False: seen.append(official_only) or dict(s))
    assert cl.get("/api/taifex", headers=H).status_code == 200 and seen == [True]      # 會員一定走只含期交所的版本


# ───────── 8 測試隔離 ─────────
def test_network_stays_blocked_after_monkeypatch_undone(monkeypatch):
    """測試結束＝monkeypatch 還原；之後殘留的背景執行緒仍連不出去（修正前會真的連 mopsov.twse.com.tw）。"""
    import requests
    monkeypatch.undo()
    got = []

    def bg():
        try:
            requests.get("https://mopsov.twse.com.tw/nas/t21/sii/t21sc03_115_11_0.html", timeout=3)
            got.append("connected")
        except Exception as e:
            got.append(str(e))
    t = threading.Thread(target=bg)
    t.start(); t.join(10)
    assert got == ["outbound network disabled in tests"]


def test_instrument_endpoint_carries_events_and_revenue_amount(cl, monkeypatch):
    mh.save_revenue({"1101": fu._rev_row(REV, "twse_openapi")})
    monkeypatch.setattr(se, "nearest", lambda cs: {c: {"event": {"kind": "news"}, "events": [{"kind": "news"}], "unavailable": ["除權息"]} for c in cs})
    j = cl.get("/api/instruments/1101.TW", headers=H).get_json()
    assert j["event"] == {"kind": "news"} and j["events_unavailable"] == ["除權息"]
    a = j["fin_series"]["revenue_amount"]
    assert a[-1]["revenue"] == 13955298 and a[-1]["own"] is True


def test_intraday_volume_is_never_stored_as_official(monkeypatch):
    """盤中快照的量還沒走完，不可存成當天官方量；收盤後數字變了要更新，沒變不重存。"""
    import state_store
    import stock_universe as su
    saved = []
    monkeypatch.setattr(state_store.store, "upsert_official_volumes", lambda rows: saved.append(rows))
    monkeypatch.setattr(su, "_ov_persisted", {})
    monkeypatch.setattr(su, "_today_if_pre_close", lambda: None)

    def rows(vol, **kw):
        return [{"code": str(1000 + i), "market": "TSE", "quote_date": "2026-12-24", "volume_lots": vol, **kw} for i in range(300)]
    su._persist_official_volumes(rows(5, intraday_base=True))
    su._persist_official_volumes(rows(5, phase_unknown=True))
    su._persist_official_volumes(rows(5, live=True))
    assert saved == []
    su._persist_official_volumes(rows(9))
    su._persist_official_volumes(rows(9))
    assert len(saved) == 1
    su._persist_official_volumes(rows(10))
    assert len(saved) == 2 and saved[1][0][2] == 10
    monkeypatch.setattr(su, "_today_if_pre_close", lambda: "2026-12-24")
    su._persist_official_volumes(rows(11))
    assert len(saved) == 2


# ───────── 交易日曆只讀快取、索引 ─────────
def test_calendar_check_never_goes_out_and_unknown_is_null(monkeypatch):
    """第 5 項：比較值用的交易日判斷只讀快取；無法確認時回 None，不當成交易日。"""
    import data_fetcher as D
    import requests
    monkeypatch.undo()
    calls = []
    monkeypatch.setattr(requests, "get", lambda *a, **k: calls.append(a) or pytest.fail("不可連外"))
    monkeypatch.setattr(D, "_fetch_official_holiday_set", lambda: pytest.fail("不可觸發抓取"))
    monkeypatch.setattr(D, "_typhoon_past", {"loaded": True, "dates": {"2026-12-22"}})
    monkeypatch.setattr(D, "_typhoon_state", {"date": None, "reason": None})
    monkeypatch.delitem(D._cache, "official_holidays", raising=False)
    day = lambda x: dt.datetime.strptime(x, "%Y-%m-%d")
    assert [mh._is_open(day(x)) for x in ("2026-12-23", "2026-12-22", "2026-12-20", "2026-10-09", "2030-01-02")] == [True, False, False, False, None]
    assert mh.prev_days("2026-12-24", 2) == ["2026-12-23", "2026-12-21"]        # 記錄過的臨時休市日跳過
    assert mh.prev_days("2030-01-04", 3) == []
    assert mh.compare("2030-01-04", {"2030-01-03": {"v": 1}}, ("v",)) == {"prev": None, "avg": None, "avg_days": 20, "have": 0}
    L, info = A._rank_surge([], "2030-01-04", "close")
    assert L is None and info["reason"] == "查不到前 5 個交易日"
    r = taifex.history_fields({"date": "2030-01-04", "items": {"投信": {"equiv_net_oi": 1}}}, [], _hist(["2030-01-02"]))
    assert r["history_missing"] is None and r["d5"] == {"futures": None, "pcr": None} and len(r["history"]) == 2
    assert mh.writable_day("2026-12-22") is False
    monkeypatch.setitem(D._cache, "official_holidays", {"ts": 0, "data": {"2030-01-01"}})      # 過了更新間隔仍可用
    assert mh._is_open(day("2030-01-02")) is True and mh._is_open(day("2030-01-01")) is False
    monkeypatch.setattr(D, "_typhoon_past", {"loaded": False, "dates": set(), "retry": (store, time.time() + 60)})
    assert mh._is_open(day("2026-12-23")) is None                                # 臨時休市紀錄讀不到：不猜
    assert calls == []


def test_otc_inst_latest_uses_date_index():
    """第 8 項：找最新一日、取某一日都走日期索引，不掃整張表。"""
    mh.ensure_tables()
    with store._conn() as c:
        for q in ("SELECT MAX(trade_date) AS d FROM inst_daily_otc", "SELECT code FROM inst_daily_otc WHERE trade_date='2026-12-24'"):
            plan = " ".join(str(dict(x)) for x in c.execute("EXPLAIN QUERY PLAN " + q).fetchall())
            assert "idx_inst_daily_otc_date" in plan, plan


def test_rank_row_unknown_volume_is_blank_not_zero():
    import app
    base = {"code": "2330", "name": "台積電", "close": 100.0, "change_pct": 1.0, "market": "TSE"}
    r = app._rk_row({**base, "volume_lots": 0, "volume_unknown": True})
    assert r["volume_lots"] is None and r["value_yi"] is None
    r = app._rk_row({**base, "volume_lots": 0})
    assert r["volume_lots"] == 0 and r["value_yi"] == 0
