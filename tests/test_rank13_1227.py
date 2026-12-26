"""2026-12-27 第十三批：法人多日累計排行、自選股一次匯入、轉載法人資料不給會員。"""
import json
import subprocess

import pytest

import app as A
from tests._appsrc import dashboard_part

DAYS = ["2026-12-24", "2026-12-23", "2026-12-22", "2026-12-21"]


@pytest.fixture()
def inst(monkeypatch):
    import stock_universe
    from state_store import store
    with store._conn() as c:
        c.execute("DELETE FROM inst_daily")
    for i, d in enumerate(DAYS):
        store.upsert_inst_daily(d, {"2330": {"name": "台積電", "foreign_net": 100 + i, "trust_net": -10, "total_net": 95},
                                    **({"2317": {"name": "鴻海", "foreign_net": -50, "trust_net": 5, "total_net": -40}} if i else {}),
                                    "0050": {"name": "ETF", "foreign_net": 9999, "trust_net": 0, "total_net": 9999}})
    monkeypatch.setattr(stock_universe, "build_live_universe", lambda **k: [
        {"code": "2330", "name": "台積電", "sector": "半導體業", "close": 1000, "change_pct": 1.0, "quote_date": DAYS[0]},
        {"code": "2317", "name": "鴻海", "sector": "其他電子業", "close": 200, "change_pct": 0.0, "quote_date": DAYS[0]},
        {"code": "0050", "name": "ETF", "close": 100, "is_etf": True, "quote_date": DAYS[0]}])
    A._INST_CUM_CACHE.clear()
    yield store
    with store._conn() as c:
        c.execute("DELETE FROM inst_daily")
    A._INST_CUM_CACHE.clear()


def test_cumulative_rank_sums_consecutive_days(inst):
    j = A._inst_cum_compute(3)
    assert (j["date"], j["from"], j["days"]) == ("2026-12-24", "2026-12-22", 3)
    assert [(r["code"], r["foreign"], r["trust"], r["dealer"], r["n_days"]) for r in j["foreign_buy"]] == [("2330", 303, -30, 12, 3)]
    assert [(r["code"], r["total"], r["n_days"]) for r in j["total_sell"]] == [("2317", -80, 2)]      # 少一天就照實標 2 天


def test_cumulative_rank_never_bridges_a_gap(inst):
    with inst._conn() as c:
        c.execute("DELETE FROM inst_daily WHERE trade_date='2026-12-23'")
    j = A._inst_cum_compute(3)
    assert j["insufficient"] and j["have"] == 1 and "foreign_buy" not in j


def test_rank_route_days(inst):
    with A.app.test_request_context("/api/market/inst-rank?days=3"):
        r = A.app.make_response(A.api_market_inst_rank())
    assert r.status_code == 200 and r.get_json()["days"] == 3
    A._INST_CUM_CACHE.clear()
    with inst._conn() as c:
        c.execute("DELETE FROM inst_daily")
    with A.app.test_request_context("/api/market/inst-rank?days=5"):
        r = A.app.make_response(A.api_market_inst_rank())
    assert r.status_code == 503 and not A._INST_CUM_CACHE


def test_relayed_inst_data_is_owner_only(monkeypatch):
    import data_fetcher
    import research_access
    monkeypatch.setattr(data_fetcher, "fetch_institutional_flow_info_web",
                        lambda *a, **k: ({"2330": {"foreign_net": 1}}, {"date": "2026-12-24", "source": "finmind"}))
    monkeypatch.setattr(research_access, "allowed", lambda: False)
    with A.app.test_request_context("/api/market/inst-rank"):
        r = A.app.make_response(A.api_market_inst_rank())
    assert r.status_code == 503 and "2330" not in r.get_data(as_text=True)


def test_add_items_batch(monkeypatch):
    import members
    monkeypatch.setattr(members, "MAX_PER_GROUP", 3)
    sub = "t-paste-1227"
    members.ensure_tables()
    members.add_group(sub, "匯入")
    S = [{"code": c, "name": c, "market": "TSE"} for c in ("2330", "2317", "2454", "2308")]
    assert members.add_items(sub, "匯入", S[:1]) == {"added": ["2330"], "already": [], "full": []}
    assert members.add_items(sub, "匯入", S) == {"added": ["2317", "2454"], "already": ["2330"], "full": ["2308"]}
    assert members.add_items(sub, "沒有這個", S) is None
    with members._store()._conn() as c:
        c.execute("DELETE FROM member_watch WHERE sub=?", (sub,))
        c.execute("DELETE FROM member_groups WHERE sub=?", (sub,))


def test_code_parser():
    js = dashboard_part("37c-watchlist-paste.js").split("function mwPaste")[0]
    cases = ["2330, 2317\n00878", "2330.TW 台積電 1,000 股 1050.5", "00679B 6488.TWO", "台積電", "2330", "2026/12/27 2330 2454"]
    out = subprocess.run(["node", "-e", js + f";console.log(JSON.stringify({json.dumps(cases)}.map(mwCodes)))"],
                         capture_output=True, text=True, timeout=20)
    got = json.loads(out.stdout)
    assert got[0] == ["2330", "2317", "00878"] and got[1][0] == "2330" and "1050" not in got[1]
    assert got[2] == ["00679B", "6488"] and got[3] == [] and got[4] == ["2330"]


def test_cumulative_rank_excludes_partial_and_relayed_days(inst, monkeypatch):
    import research_access
    try:
        inst.set_meta("inst_source:2026-12-23", {"source": "finmind"})
        monkeypatch.setattr(research_access, "allowed", lambda: False)
        j = A._inst_cum_compute(3)
        assert j["insufficient"] and j["have"] == 1                     # 會員：轉載寫進來的那天不能用
        monkeypatch.setattr(research_access, "allowed", lambda: True)
        assert "foreign_buy" in A._inst_cum_compute(3)
        inst.set_meta("inst_partial", {"2026-12-22": {"n": 5, "tries": 1}})
        j = A._inst_cum_compute(3)
        assert j["insufficient"] and j["have"] == 2                     # 只抓到一部分的那天不算
    finally:
        inst.set_meta("inst_partial", {})
        inst.set_meta("inst_source:2026-12-23", {})


def test_bulk_preview_is_tied_to_current_input():
    js = dashboard_part("37-members-watchlist.js")
    assert "_mw.bk.q===q?mwBkAdd()" in js and "_mw.bk.q!==q" in js


def test_revenue_compare_and_brotli_refusal(monkeypatch):
    import assets
    from engine.audit import rev_differs
    assert not rev_differs(10.5399, 10.53) and not rev_differs(-3.456, -3.45) and not rev_differs(-3.456, -3.46)
    assert rev_differs(10.54, 10.53) and rev_differs(None, 1.0) and not rev_differs(None, None)
    name = "dash.0123456789ab.js"
    monkeypatch.setattr(assets, "get", lambda n: (b"x", "text/javascript"))
    monkeypatch.setattr(assets, "brotli_of", lambda n: b"BR")
    c = A.app.test_client()
    assert c.get(f"/assets/{name}", headers={"Accept-Encoding": "gzip, br;q=0"}).headers.get("Content-Encoding") != "br"
    assert c.get(f"/assets/{name}", headers={"Accept-Encoding": "br"}).headers.get("Content-Encoding") == "br"
