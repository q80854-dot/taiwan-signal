"""2027-01-02 完整審查的修正：月初第一個交易日、轉載來源的日子不給會員、登入途中資料庫出錯、HEAD、站主查詢重送。"""
from datetime import datetime, timedelta, timezone

import pytest

import app as A
import market_alerts
import members
import official_pack
import reports
import tg_layout
from state_store import store
from tests.test_page_use_1229 import H, _as, cl  # noqa: F401

TPE = timezone(timedelta(hours=8))
DAYS = ["2026-12-25", "2026-12-28", "2026-12-29", "2026-12-30", "2026-12-31"]
CODES = [str(1101 + i) for i in range(6)]


@pytest.fixture
def inst(monkeypatch):
    """五個交易日的上市法人，12/30 由轉載來源補上、數字特別大。"""
    import stock_universe
    with store._conn() as c:
        c.execute("DELETE FROM inst_daily")
    for d in DAYS:
        n = 777000 if d == "2026-12-30" else 10
        store.upsert_inst_daily(d, {k: {"name": "測試股", "foreign_net": n, "trust_net": n, "total_net": 2 * n, "dealer_net": 0} for k in CODES})
        store.set_meta(f"inst_source:{d}", {"source": "finmind" if d == "2026-12-30" else "twse_t86"})
    uni = [{"code": k, "name": "測試股", "sector": "半導體業", "market": "TSE", "ticker": k + ".TW", "close": 10.0, "is_etf": False} for k in CODES]
    monkeypatch.setattr(stock_universe, "build_full_universe", lambda *a, **k: uni)

    def clear():
        A.protect.reset_for_tests() if hasattr(A.protect, "reset_for_tests") else A.protect._cache.clear()
        A._INST_SECTOR_CACHE["m"].clear()
        A._INST_STREAK_CACHE["v"] = None
    clear()
    yield clear
    clear()
    with store._conn() as c:
        c.execute("DELETE FROM inst_daily")
    for d in DAYS:
        store.set_meta(f"inst_source:{d}", None)


@pytest.mark.parametrize("url,big", [("/api/market/inst-flow-sectors?days=5", "4662240"), ("/api/market/inst-streak", "777")])      # 777000 張 × 6 檔＋其他四天
def test_members_do_not_see_days_filled_by_the_reposted_source(cl, inst, url, big):  # noqa: F811
    _as(cl)
    m = cl.get(url)
    assert m.status_code == 200 and big not in m.get_data(as_text=True) and '"2026-12-31"' in m.get_data(as_text=True)
    assert "2026-12-30" not in (m.get_json().get("dates") or [])
    _as(cl, True)                                       # 站主照看；會員那份快取沒有被拿來用
    o = cl.get(url).get_data(as_text=True)
    assert big in o and "2026-12-30" in o
    _as(cl)
    assert big not in cl.get(url).get_data(as_text=True)


def test_stock_flow_names_the_filled_day_for_the_owner_and_hides_it_from_members(inst, monkeypatch):
    monkeypatch.setattr(official_pack, "_cached_meta", lambda *a: ({}, {"stale": False}))
    monkeypatch.setattr(store, "get_inst_since", lambda since, code=None: [
        {"trade_date": d, "code": code, "foreign_net": 777000 if d == "2026-12-30" else 10, "trust_net": 1, "total_net": 11, "dealer_net": 0} for d in DAYS])
    import research_access
    monkeypatch.setattr(research_access, "allowed", lambda: False)
    m = official_pack.chips("1101")
    assert [x["date"] for x in m["days"]] == [d for d in DAYS if d != "2026-12-30"] and m["sum5"] is None and "FinMind" not in m["source"]
    monkeypatch.setattr(research_access, "allowed", lambda: True)
    o = official_pack.chips("1101")
    assert len(o["days"]) == 5 and "2026-12-30 由 FinMind 補上" in o["source"]


def test_owner_still_sees_chips_when_source_meta_unreadable(inst, monkeypatch):
    # 來源註記讀不到（DB 出錯）：站主本可看全部，照樣顯示資料、只省略「FinMind 補上」標註；會員維持顯示「—」
    monkeypatch.setattr(official_pack, "_cached_meta", lambda *a: ({}, {"stale": False}))
    monkeypatch.setattr(store, "get_inst_since", lambda since, code=None: [
        {"trade_date": d, "code": code, "foreign_net": 10, "trust_net": 1, "total_net": 11, "dealer_net": 0} for d in DAYS])
    import ui_data, research_access
    def _boom(days):
        raise RuntimeError("inst_source")
    monkeypatch.setattr(ui_data, "backup_days", _boom)
    monkeypatch.setattr(research_access, "allowed", lambda: True)
    o = official_pack.chips("1101")
    assert o is not None and len(o["days"]) == 5 and "FinMind" not in (o["source"] or "")
    monkeypatch.setattr(research_access, "allowed", lambda: False)
    assert official_pack.chips("1101") is None


def test_deep_profile_is_owner_only(cl, monkeypatch):  # noqa: F811
    import fund_score
    got = []
    monkeypatch.setattr(fund_score, "build_fundamental_profile", lambda c, deep=False, sector=None: got.append(deep) or {"code": c})
    _as(cl)
    assert cl.get("/api/fundamentals/1101?deep=1").status_code == 200 and got == [False]
    _as(cl, True)
    assert cl.get("/api/fundamentals/1102?deep=1").status_code == 200 and got == [False, True]


def test_stock_report_is_stored_per_audience(monkeypatch):
    import research_access
    who = [True]
    monkeypatch.setattr(research_access, "allowed", lambda: who[0])
    monkeypatch.setattr(reports, "_collect_stock_facts", lambda c: {"name": "測試股", "fields": {"來源": "站主" if who[0] else "會員"}, "news": []})
    monkeypatch.setattr(reports, "_stock_ai_narrative", lambda f: "")
    reports.build_stock_report("1101")
    who[0] = False
    assert reports.get_stock_report("1101") is None                     # 站主那份會員讀不到
    assert "FinMind" not in reports.build_stock_report("1101")["narrative"]
    assert reports.get_stock_report("1101")["fields"]["來源"] == "會員"
    who[0] = True
    assert reports.get_stock_report("1101")["fields"]["來源"] == "站主"


def test_member_report_uses_the_exchange_dividend_file(monkeypatch):
    import finmind_data
    import research_access
    monkeypatch.setattr(research_access, "allowed", lambda: False)
    monkeypatch.setattr(finmind_data, "sec_dividend", lambda c: pytest.fail("會員版不可以用轉載來源"))
    monkeypatch.setattr(official_pack, "dividend", lambda c: {"records": [{"period": "115年", "cash": 2.5, "stock": 0.0}]})
    assert reports._collect_stock_facts("1101")["fields"]["股利政策"] == {"最近配發年度": "115年", "最近現金股利(元)": 2.5}


def test_first_trading_day_of_a_month_still_has_yesterdays_close(monkeypatch):
    """1/4 本月只有一列：大跌時公告照樣送出。"""
    import data_fetcher

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2031, 3, 3, 14, 30, tzinfo=TPE)
    monkeypatch.setattr(market_alerts, "datetime", Clock)
    rows = [("2031-02-27", 1, 1, 1, 20000.0), ("2031-03-03", 1, 1, 1, 19000.0)]
    monkeypatch.setattr(data_fetcher, "twse_index_history", lambda n: rows[1:] if n == 1 else rows)
    sent = []
    monkeypatch.setattr(store, "add_event", lambda *a, **k: sent.append(a) or True)
    assert market_alerts.run_member_twii() == 1 and "5" in sent[0][1]


def test_morning_report_on_the_first_trading_day_names_the_data_date(monkeypatch):
    import inspect
    assert "twse_index_history(1)" not in inspect.getsource(reports) + inspect.getsource(market_alerts)


@pytest.mark.parametrize("text", ["🙈 盤中安全網：2 檔連續 15 分鐘以上抓不到即時報價，這些部位目前無法即時監看：9901.TW",
                                  "🙈 盤中停損停利安全網已連續 5 分鐘抓不到任何即時報價，目前 2 檔未平倉部位無法即時監看"])
def test_unwatched_positions_are_never_merged(text):
    import notice_hold
    assert tg_layout.category(text) == "持倉" and "持倉" not in notice_hold.CATS


def test_head_on_heavy_endpoints_is_refused(cl):  # noqa: F811
    _as(cl)
    assert cl.head("/api/market/inst-rank").status_code == 405
    assert cl.head("/healthz").status_code == 200 and cl.head("/").status_code == 200


def test_login_when_the_database_fails_after_google_says_yes(cl, monkeypatch):  # noqa: F811
    with A.app.test_request_context("/auth/callback"):
        monkeypatch.setattr(members, "get_member", lambda s: (_ for _ in ()).throw(RuntimeError("db")))
        import inspect
        src = inspect.getsource(members)
        assert "tok, ttl = None, 0" in src
        r = members._finish_login("sub-x", "x@example.test", None, 0)
    assert r.status_code == 302 and "login=" in r.headers["Location"]


def test_failed_owner_query_is_sent_again_by_telegram(cl, monkeypatch):  # noqa: F811
    import telegram_bot as tb
    monkeypatch.setattr(A, "_tg_webhook_secret", lambda: "s3")
    monkeypatch.setattr(tb, "too_old", lambda m: False)
    monkeypatch.setattr(tb, "seen_update", lambda u: False)
    gone = []
    monkeypatch.setattr(tb, "forget_update", lambda u: gone.append(1))
    monkeypatch.setattr(tb, "handle_update", lambda u: (_ for _ in ()).throw(RuntimeError("db")))
    r = cl.post("/webhook/telegram", json={"update_id": 1, "message": {"chat": {"id": 1}, "text": "/status"}},
                headers={"X-Telegram-Bot-Api-Secret-Token": "s3"})
    assert r.status_code == 500 and gone == [1]


# ───────── 同一個數字各頁一致（完整審查：跨頁一致性） ─────────
def test_one_month_change_uses_the_same_base_day_everywhere():
    """1 個月漲跌：基準＝一個月前那一天或之前最近的交易日。比較頁與個股走勢（ui_data._returns）同一個答案。"""
    import ui_data
    from tests.test_compare_1227 import _node
    days, px = ["2026-11-12", "2026-11-13", "2026-11-16", "2026-12-14"], [98.0, 100.0, 103.0, 110.0]
    bars = "{bars:[" + ",".join(f"{{d:'{d}',c:{p}}}" for d, p in zip(days, px)) + "]}"
    r = _node(f"cpSeries([{bars},{bars}],1)")
    back = ui_data._returns(days, px, px, None, True)["m1"]
    assert r["ds"][0] == back["from"] == "2026-11-13"
    assert round(r["p"][0][-1], 2) == back["pct"] == 10.0


def test_report_says_cumulative_and_writes_periods_in_full():
    import reports
    assert reports._period_zh("11511") == "2026 年 11 月" and reports._period_zh("115Q3") == "2026 年第 3 季"
    assert reports._period_zh(None) == "" and reports._period_zh("2026-11") == "2026-11"
    t = reports._stock_facts_text({"code": "9001", "fields": {"獲利能力（當年累計）": {"period": "115Q3", "gross_margin_pct": 40.0}}})
    assert "period：2026 年第 3 季" in t


def test_industry_median_needs_five_companies(monkeypatch):
    import fundamentals
    import stock_universe
    import app as A
    n = 2
    rows = lambda *a, **k: [{"code": str(9001 + i), "name": "測試", "sector": "測試業", "close": 10.0, "change_pct": 1.0, "quote_date": "2026-12-31", "volume_lots": 5} for i in range(n)]
    monkeypatch.setattr(stock_universe, "build_live_universe", rows)
    monkeypatch.setattr(fundamentals, "fetch_valuation_map", lambda *a, **k: {str(9001 + i): {"pe": 10.0 + i, "yield_pct": 2.0, "pb": 1.0, "date": "2026-12-31"} for i in range(n)})
    monkeypatch.setattr(fundamentals, "fetch_monthly_revenue_map", lambda *a, **k: {})
    assert A._peers_block("9001", "測試業")["median_pe"] is None
    n = 5
    assert A._peers_block("9001", "測試業")["median_pe"] == 12.0


# ───────── 休市日與開盤前：手上已是最新的資料就直接給，不讓人等 ─────────
@pytest.mark.parametrize("now,last,closed,want", [
    ("2027-01-02 11:00", "2026-12-31", {"2027-01-01": True, "2027-01-02": True}, True),      # 週六，1/1 元旦
    ("2027-01-04 08:30", "2026-12-31", {"2027-01-01": True, "2027-01-02": True, "2027-01-03": True, "2027-01-04": False}, True),
    ("2027-01-04 14:10", "2026-12-31", {"2027-01-01": True, "2027-01-02": True, "2027-01-03": True, "2027-01-04": False}, False),
    ("2027-01-05 08:30", "2026-12-31", {"2027-01-04": False, "2027-01-05": False}, False),   # 少了 1/4
    ("2027-01-02 11:00", "2026-12-31", {"2027-01-01": None, "2027-01-02": True}, False),     # 不知道有沒有開市：照舊去問
    ("2027-01-02 11:00", None, {}, False),
])
def test_nothing_newer(monkeypatch, now, last, closed, want):
    import data_fetcher as df
    from datetime import datetime
    t = datetime.strptime(now, "%Y-%m-%d %H:%M")

    class D(datetime):
        @classmethod
        def now(cls, tz=None):
            return (t - timedelta(hours=8)).replace(tzinfo=tz)
    monkeypatch.setattr(df, "datetime", D)
    monkeypatch.setattr(df, "market_closed_cached", lambda d: closed.get(str(d)[:10]))
    assert df._nothing_newer(last) is want


@pytest.mark.parametrize("now,days,want", [
    ("2027-01-02 11:00", ["2026-12-30", "2026-12-31"], True),            # 本月還沒有交易日收盤，可以沒有
    ("2027-01-15 20:00", ["2027-01-14", "2027-01-15"], False),           # 少了整個 12 月：不可當成完整的
    ("2027-01-15 20:00", ["2026-12-31", "2027-01-15"], True),
])
def test_stats_shortcut_needs_every_earlier_month(monkeypatch, now, days, want):
    import data_fetcher as df

    class D(datetime):
        @classmethod
        def now(cls, tz=None):
            return (datetime.strptime(now, "%Y-%m-%d %H:%M") - timedelta(hours=8)).replace(tzinfo=tz)
    monkeypatch.setattr(df, "datetime", D)
    assert df._months_held({d: {} for d in days}, 2) is want
    assert (df._index_missing_months([(d, 1.0) for d in days], 2) == []) is want if now.startswith("2027-01-15") else True


def test_member_and_owner_lists_are_kept_apart(cl, inst):  # noqa: F811
    _as(cl)
    m = cl.get("/api/market/inst-streak").get_json()
    _as(cl, True)
    o = cl.get("/api/market/inst-streak").get_json()
    v = A._INST_STREAK_CACHE["v"]
    assert set(v) == {True, False} and v[True][1]["dates"] == o["dates"] and v[False][1]["dates"] == m["dates"] != o["dates"]


def test_member_hears_when_price_notices_are_off_and_star_map_covers_every_list(cl, monkeypatch):  # noqa: F811
    import members
    import price_alerts
    import stock_universe
    _as(cl)
    uni = [{"code": "9901", "name": "測試股A", "market": "TSE", "close": 100.0, "ticker": "9901.TW", "quote_date": "2026-12-31"}]
    monkeypatch.setattr(stock_universe, "build_full_universe", lambda *a, **k: uni)
    monkeypatch.setattr(members, "build_rows", lambda items, *a, **k: [{"code": i["code"], "price": 100.0, "quote_date": "2026-12-31"} for i in items])
    for on in (True, False):
        monkeypatch.setitem(price_alerts.HOOKS, "want", lambda sub: on)
        r = cl.put("/api/my/alerts", json={"code": "9901", "target": 110}, headers=H)
        assert r.status_code == 200 and r.get_json()["notify"] is on
    a = cl.get("/api/my/alerts?px=1").get_json()["alerts"][0]
    assert (a["price"], a["quote_date"], a["live"]) == (100.0, "2026-12-31", False) and "price" not in cl.get("/api/my/alerts").get_json()["alerts"][0]
    monkeypatch.setattr(members, "build_rows", lambda *a, **k: 1 / 0)
    assert "price" not in cl.get("/api/my/alerts?px=1").get_json()["alerts"][0]      # 價格讀不到不影響提醒本身
    cl.delete("/api/my/alerts", json={"code": "9901"}, headers=H)


def test_index_backup_uses_last_month_before_the_first_close(monkeypatch):
    """OWNER-0102-TWII-MONTH：1/4 開盤前當月檔是空的，用 12 月最後兩天；月中當月檔是空的屬來源異常，不用上個月的點位。"""
    import types
    import data_fetcher as df
    import freshness
    dec = [["115/12/30", "1", "1", "1", "28,000.00"], ["115/12/31", "1", "1", "1", "28,280.00"]]
    asked = []

    def get(url, **k):
        asked.append(url[-8:])
        return types.SimpleNamespace(status_code=200, json=lambda: {"data": dec} if url.endswith("20261201") else {"stat": "沒有符合條件的資料"})
    monkeypatch.setattr(df, "_fetch_fugle_index", lambda s: None)
    monkeypatch.setattr(df, "_yf_history", lambda *a, **k: None)
    monkeypatch.setattr(df.twse_http, "get", get)
    monkeypatch.setattr(freshness, "_holiday_strict", lambda d: d.strftime("%m%d") == "0101")
    for now, ok in ((datetime(2027, 1, 4, 8, 20), True), (datetime(2027, 1, 15, 8, 20), False)):
        t = now.replace(tzinfo=freshness.now_tpe().tzinfo)

        class D(datetime):
            @classmethod
            def now(cls, tz=None):
                return (now - timedelta(hours=8)).replace(tzinfo=tz)
        monkeypatch.setattr(df, "datetime", D)
        monkeypatch.setattr(freshness, "now_tpe", lambda: t)
        r = df._fetch_twii()
        if ok:
            assert r["price"] == 28280.0 and r["prev"] == 28000.0 and r["chg"] == 1.0 and r["date"] == "2026-12-31" and "stale" not in r
        else:
            assert not r["price"] and "date" not in r
    assert asked.count("20261201") == 2
