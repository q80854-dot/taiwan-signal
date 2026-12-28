"""12/29 法人買賣超排行加入上櫃：只讀存檔、同一套規則（缺一天不加總、不含 ETF、照實標天數）、讀不到不影響上市。資料虛構。"""
import pytest

import app as A
import market_history as mh

DAYS = ["2026-12-24", "2026-12-23", "2026-12-22", "2026-12-21"]


@pytest.fixture
def otc(monkeypatch):
    import stock_universe
    from state_store import store
    mh.ensure_tables()
    ins = lambda c, d, code, f, t, a: c.execute(
        "INSERT INTO inst_daily_otc (trade_date,code,foreign_net,trust_net,dealer_net,total_net) VALUES (?,?,?,?,?,?)", (d, code, f, t, 0, a))
    with store._conn() as c:
        c.execute("DELETE FROM inst_daily_otc")
        for i, d in enumerate(DAYS):
            ins(c, d, "9911", 100 + i, -10, 95)
            ins(c, d, "9999", 9999, 0, 9999)
            if i:
                ins(c, d, "9912", -50, 5, -40)
    monkeypatch.setattr(stock_universe, "build_live_universe", lambda **k: [
        {"code": "9911", "name": "測試櫃A", "sector": "半導體業", "close": 100, "change_pct": 1.0, "market": "OTC"},
        {"code": "9912", "name": "測試櫃B", "sector": "其他", "close": 20, "change_pct": 0.0, "market": "OTC"},
        {"code": "9999", "name": "測試ETF", "close": 10, "is_etf": True, "market": "OTC"}])
    A._INST_CUM_CACHE.clear()
    yield store
    with store._conn() as c:
        c.execute("DELETE FROM inst_daily_otc")
    A._INST_CUM_CACHE.clear()


def test_single_day_and_cumulative(otc):
    r = A._inst_otc_rank()
    assert r["date"] == r["from"] == DAYS[0] and [(x["code"], x["foreign"], x["dealer"], x["total"]) for x in r["foreign_buy"]] == [("9911", 100, 5, 95)]
    assert r["foreign_sell"] == [] and "櫃買中心" in r["source"]                 # 當天沒有賣超就是空，不拿前一天補
    r = A._inst_otc_rank(3)
    assert (r["date"], r["from"]) == ("2026-12-24", "2026-12-22")
    assert [(x["code"], x["foreign"], x["dealer"], x["n_days"]) for x in r["foreign_buy"]] == [("9911", 303, 12, 3)]
    assert [(x["code"], x["total"], x["n_days"]) for x in r["total_sell"]] == [("9912", -80, 2)]


def test_gap_missing_and_failure(otc, monkeypatch):
    with otc._conn() as c:
        c.execute("DELETE FROM inst_daily_otc WHERE trade_date='2026-12-23'")
    r = A._inst_otc_rank(3)
    assert r == {"date": "2026-12-24", "have": 1, "insufficient": True}
    with otc._conn() as c:
        c.execute("DELETE FROM inst_daily_otc")
    assert A._inst_otc_rank() == {"date": None, "have": 0, "insufficient": True}
    monkeypatch.setattr(mh, "otc_inst_dates", lambda n: (_ for _ in ()).throw(RuntimeError("host=db")))
    assert A._inst_otc_rank() == {"failed": True}


def test_market_flow_lists_otc_separately(otc, monkeypatch):
    import data_fetcher
    monkeypatch.setattr(data_fetcher, "fetch_foreign_total_flow_web", lambda: {})

    def get():                                                                  # 直接呼叫路由：不經保護層 60 秒共用快取
        A._INST_FLOW_CACHE.update(v=None, t=0)
        with A.app.test_request_context("/api/market/inst-flow"):
            return A.app.make_response(A.api_market_inst_flow()).get_json()

    d = get()["otc"]["days"]
    assert [(x["date"], x["foreign"], x["trust"], x["dealer"], x["total"], x["n"]) for x in d[:2]] == [
        ("2026-12-24", 10099, -10, 5, 10094, 2), ("2026-12-23", 10050, -5, 9, 10054, 3)]
    assert get()["otc"]["headline"]["foreign"]["sum5"] is None                                # 只有 4 天不湊成 5 日
    monkeypatch.setattr(mh, "otc_inst_flow", lambda n: (_ for _ in ()).throw(RuntimeError("host=db")))
    j = get()
    assert j["otc"] == {"failed": True} and "days" in j
    A._INST_FLOW_CACHE.update(v=None, t=0)


def test_route_attaches_otc(otc, monkeypatch):
    monkeypatch.setattr(A, "_inst_cum_compute", lambda n: {"days": n, "date": DAYS[0], "from": DAYS[2], "foreign_buy": []})
    with A.app.test_request_context("/api/market/inst-rank?days=3"):
        j = A.app.make_response(A.api_market_inst_rank()).get_json()
    assert j["otc"]["foreign_buy"][0]["code"] == "9911" and j["days"] == 3


def test_streak_otc_same_rules(otc, monkeypatch):
    """上櫃連買：缺列就停並標未確認、不含 ETF；資料庫缺一天就只算到那天；讀不到不影響上市。"""
    import stock_universe
    px = {s["code"]: s for s in stock_universe.build_live_universe()}
    r = A._inst_streak_otc(px)
    assert (r["days"], r["latest"]) == (4, "2026-12-24")
    assert [(x["code"], x["f_streak"], x["f_cum"], x["f_unconfirmed"]) for x in r["foreign_buy"]] == [("9911", 4, 406, True)]
    assert r["foreign_sell"] == [] and [x["code"] for x in r["trust_sell"]] == ["9911"]        # 9912 最新一天沒有列：不知道，不列入
    with otc._conn() as c:
        c.execute("DELETE FROM inst_daily_otc WHERE trade_date='2026-12-22'")
    r = A._inst_streak_otc(px)
    assert r["days"] == 2 and r["missing_day"] == "2026-12-22" and r["foreign_buy"][0]["f_streak"] == 2 and r["foreign_buy"][0]["f_unconfirmed"]
    monkeypatch.setattr(mh, "otc_inst_dates", lambda n: (_ for _ in ()).throw(RuntimeError("host=db")))
    monkeypatch.setattr(stock_universe, "build_full_universe", lambda *a, **k: list(px.values()))
    j = A._inst_streak_compute()
    assert j["otc"] == {"failed": True} and "error" not in j
