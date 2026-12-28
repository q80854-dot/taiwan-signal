"""2026-12-28 顯示前核對與財報歷史：故意放錯的數字要擋得到、正確的不能誤擋、原始快取不能被改。"""
import copy
import json

import pytest

import content_audit as ca
import fin_history as fh
from strategy_version import config_hash

REV = {"period": "11511", "revenue": 1200, "revenue_ly": 1000, "revenue_pm": 1500, "cum_revenue": 11000, "cum_revenue_ly": 10000,
       "yoy_pct": 20.0, "mom_pct": -20.0, "cum_yoy_pct": 10.0}


def _big(r, k=1000):
    return {**r, **{f: r[f] * k for f in ("revenue", "revenue_ly", "revenue_pm", "cum_revenue", "cum_revenue_ly")}}


def test_revenue_pct_against_amounts():
    r = _big(REV)
    assert ca.check_revenue(r) == []
    assert [x[0] for x in ca.check_revenue({**r, "yoy_pct": 25.0})] == ["yoy"]
    assert [x[0] for x in ca.check_revenue({**r, "mom_pct": 20.0})] == ["mom"]
    # 去年同月是負數或零：官方的百分比沒有意義，由畫面寫「不計」，這裡不重複判斷
    assert ca.check_revenue({**r, "revenue_ly": -5, "yoy_pct": -24000}) == []
    # 金額很小時，千元進位造成的誤差不算錯
    assert ca.check_revenue({**REV, "revenue": 3, "revenue_ly": 2, "yoy_pct": 60.0, "revenue_pm": None, "cum_revenue": None}) == []


def test_income_balance_valuation_inst_rules():
    s = {"period": "2026Q3", "revenue": 1000.0, "cost": 600.0, "gross": 400.0, "eps": 1.0, "net_parent": 100.0}
    assert ca.check_income(s) == []
    assert ca.check_income({**s, "eps": -1.0})[0][:2] == ("eps", "F1")
    assert ca.check_income({**s, "gross": 500.0})[0][:2] == ("gross", "F2")
    assert ca.check_income({**s, "gross": 430.0}, bio=30.0) == []                  # 生物資產評價是正常調整
    assert ca.check_income({**s, "gross": 390.0}, gross_raw=400.0) == []          # 毛利淨額另扣未實現損益，不能誤擋
    assert ca.check_balance({"period": "2026Q3", "assets": 1000.0, "liabilities": 400.0, "equity": 600.0}) == []
    assert ca.check_balance({"period": "2026Q3", "assets": 1000.0, "liabilities": 400.0, "equity": 500.0})[0][1] == "B1"
    v = {"pb": 2.0, "close": 100.0, "fin_q": "2026Q3", "yield_pct": 3.0, "date": "2026-12-28"}
    assert ca.check_valuation(v, 50.0, "2026Q3", 15) == []
    assert ca.check_valuation(v, 25.0, "2026Q3", 15)[0][1] == "V1"
    assert ca.check_valuation(v, 25.0, "2026Q2", 15) == []                         # 不同季的每股淨值不能拿來比
    assert ca.check_valuation({**v, "fin_q": None}, 25.0, "2026Q3", 15) == []
    assert ca.check_valuation({**v, "yield_pct": 24.0}, 50.0, "2026Q3", 15)[0][1] == "V2"
    assert ca.check_inst({"foreign": 10, "trust": 5, "dealer": 1, "total": 17}) == []       # 換算成張的進位
    assert ca.check_inst({"foreign": 10, "trust": 5, "dealer": 1, "total": 160})[0][1] == "C1"


@pytest.fixture
def caches(monkeypatch):
    rows = {str(1000 + i): _big(REV) for i in range(300)}
    rows["2330"] = {**_big(REV), "yoy_pct": 99.0}
    cs = {"revenue": {"data": rows, "ts": 1}, "valuation": {}, "income": {}, "balance": {}, "inst": {}}
    monkeypatch.setattr(ca, "_caches", lambda: cs)
    monkeypatch.setattr(ca, "_releases", lambda: {})
    monkeypatch.setattr(ca, "_state", {"sig": None, "items": {}, "guard": [], "counts": {}, "at": 0.0, "checked": {}})
    monkeypatch.delenv("CONTENT_AUDIT", raising=False)
    return cs


def _out():
    return {"code": "2330", "monthly_revenue": {"yoy_pct": 99.0, "mom_pct": -20.0, "revenue": 1200000},
            "fin_series": {"revenue": [{"period": "2026-10", "yoy_pct": 5.0}, {"period": "2026-11", "yoy_pct": 99.0}]}}


def test_held_only_changes_the_response_copy(caches):
    before, src = copy.deepcopy(caches), _out()
    keep = copy.deepcopy(src)
    r = ca.apply_instrument("2330", src)
    assert r["monthly_revenue"]["yoy_pct"] is None and r["monthly_revenue"]["mom_pct"] == -20.0 and r["monthly_revenue"]["revenue"] == 1200000
    assert [x["yoy_pct"] for x in r["fin_series"]["revenue"]] == [5.0, None]
    assert r["checking"] == [{"field": "yoy", "label": "月營收年增率"}]
    assert src == keep and caches == before                    # 原物件與官方快取都沒被動到
    assert "checking" not in ca.apply_instrument("1000", _out())
    assert not any(k in json.dumps(r, ensure_ascii=False) for k in ("R1", "對不上", "重算"))       # 會員只看到「核對中」


def test_mode_and_failure_show_normally(caches, monkeypatch):
    for m in ("record", "off"):
        monkeypatch.setenv("CONTENT_AUDIT", m)
        assert ca.apply_instrument("2330", _out()) == _out()
    monkeypatch.setenv("CONTENT_AUDIT", "on")
    monkeypatch.setattr(ca, "evaluate", lambda cs: 1 / 0)
    assert ca.apply_instrument("2330", _out()) == _out()


def test_rule_hitting_too_many_stocks_stops_blocking(caches):
    for c in list(caches["revenue"]["data"])[:10]:
        caches["revenue"]["data"][c] = {**_big(REV), "yoy_pct": 77.0}
    st = ca.current()
    assert st["guard"] == ["R1"] and ca.held("2330") == []
    assert ca.owner_view()["guard"] == ["R1"] and ca.owner_view()["n_hold"] == 0


def test_release_is_bound_to_value(caches, monkeypatch):
    it = ca.held("2330")[0]
    vid = ca.value_id(it)
    monkeypatch.setattr(ca, "_releases", lambda: {"2330|yoy": vid})
    assert ca.held("2330") == []
    caches["revenue"] = {"data": {**caches["revenue"]["data"], "2330": {**_big(REV), "yoy_pct": 88.0}}, "ts": 2}
    assert [x["field"] for x in ca.held("2330")] == ["yoy"]    # 官方改了數字，要重新核對


def test_pack_and_quarters_masked(monkeypatch):
    h = [{"field": f, "period": "2026Q3", "rule": "F1", "value": 1, "why": "", "action": "hold"} for f in ("eps", "gross", "balance")]
    monkeypatch.setattr(ca, "held", lambda c: h)
    p = ca.apply_pack("2330", {"income": {"fallback": "official", "ytd": {"eps": 1, "net_parent": 2, "gross": 3, "gm": 4, "revenue": 5}},
                               "balance": {"fallback": "official", "latest": {"a": 1}, "quarters": [1]}})
    assert p["income"]["ytd"] == {"eps": None, "net_parent": None, "gross": None, "gm": None, "revenue": 5} and p["balance"]["latest"] == {}
    q = {"quarters": [{"period": "2026Q2", "eps": 1.0, "gm": 40.0}, {"period": "2026Q3", "eps": 1.0, "gm": 40.0, "bvps": 9.0, "cum": {"eps": 2.0}}], "eps_ttm": {"value": 4}}
    r = ca.apply_instrument("2330", {"fin_series": {"quarters": q}})["fin_series"]["quarters"]
    assert r["quarters"][0]["eps"] == 1.0 and r["quarters"][1]["eps"] is None and r["quarters"][1]["cum"]["eps"] is None
    assert r["quarters"][1]["gm"] is None and r["quarters"][1]["bvps"] is None and r["eps_ttm"] is None and q["eps_ttm"]


def test_strategy_hash_unchanged():
    assert config_hash()[:12] == "f233cd85a876"


# ── 財報歷史 ──
def test_revenue_view_negative_base_and_ttm():
    A = []
    for i in range(24):
        p = fh.shift("2025-01", i)
        y, m = p.split("-")
        A.append({"period": p, "revenue": 100 if y == "2025" else 110, "cum_revenue": (100 if y == "2025" else 110) * int(m)})
    v = fh.revenue_view(A)
    assert v["ttm"] == {"to": "2026-12", "from": "2026-01", "revenue": 1320, "yoy": 10.0}
    assert v["years"][0] == {"year": 2026, "months": 12, "revenue": 1320, "yoy": 10.0} and v["months"][-1]["yoy"] == 10.0
    A[11]["revenue"] = -5                                     # 去年 12 月是負數
    last = fh.revenue_view(A)["months"][-1]
    assert last["yoy"] is None and last["note"] == "ly_neg"
    gap = fh.revenue_view([x for x in A if x["period"] != "2026-05"])["months"]
    assert next(x for x in gap if x["period"] == "2026-05")["revenue"] is None      # 缺的月份留空，不補


def test_quarter_view_needs_previous_quarter():
    q = fh.quarter_view({"2026Q1": {"revenue": 100, "eps": 1.0}, "2026Q3": {"revenue": 330, "eps": 3.5}})
    r = {x["period"]: x for x in q["quarters"]}
    assert r["2026Q1"]["revenue"] == 100 and r["2026Q2"]["revenue"] is None and r["2026Q3"]["revenue"] is None
    assert r["2026Q3"]["cum"]["revenue"] == 330 and q["eps_ttm"] is None
    q = fh.quarter_view({"2025Q3": {"eps": 3.0, "net_parent": 300}, "2025Q4": {"eps": 5.0, "net_parent": 500}, "2026Q3": {"eps": 4.0, "net_parent": 400}})
    assert q["eps_ttm"] == {"to": "2026Q3", "value": 6.0} and q["years"][0]["eps"] == 5.0


def test_save_merges_income_and_balance(tmp_path, monkeypatch):
    from state_store import store
    fh._ready_for = None
    fh._save({("9001", "2026Q3"): {"kind": "ci", "revenue": 10.0, "eps": 1.0}}, fh.INC)
    fh._save({("9001", "2026Q3"): {"kind": "ci", "assets": 99.0}}, fh.BAL)
    fh._save({("9001", "2026Q3"): {"kind": "ci", "revenue": 11.0, "eps": None}}, fh.INC)
    r = fh._stored("9001")["2026Q3"]
    assert (r["revenue"], r["eps"], r["assets"]) == (11.0, 1.0, 99.0)
    with store._conn() as c:
        c.execute("DELETE FROM statement_quarterly WHERE code='9001'")


def test_backfill_stops_when_blocked_and_never_saves_half(monkeypatch):
    import fundamentals as fu
    import market_history as mh
    saved, seen = [], []
    monkeypatch.setattr(mh, "save_revenue", saved.append)
    monkeypatch.setattr(fh, "BACKFILL_MIN_ROWS", 2)
    monkeypatch.setitem(fu._MOPS_BLOCK, "until", 0.0)
    monkeypatch.setattr(fu, "_fetch_mops_period", lambda p: seen.append(p) or [{"code": "1"}])
    r = fh.revenue_backfill(gap=0)
    assert r["done"] == [] and saved == [] and len(seen) == 2
    monkeypatch.setattr(fu, "_fetch_mops_period", lambda p: seen.append(p) or fu._MOPS_BLOCK.update(until=9e12) or [])
    r = fh.revenue_backfill(gap=0)
    assert r["blocked"] and len(seen) == 3
    from state_store import store
    store.set_meta(fh.BACKFILL_META, {})


# ── 站主端點 ──
def test_owner_endpoints():
    import app as A
    c = A.app.test_client()
    j = c.get("/api/admin/content-audit").get_json()
    assert {"mode", "checked", "rows", "guard", "n_hold"} <= set(j)
    u = "/api/admin/content-audit/release"
    assert c.post(u, json={"code": "2330"}).status_code == 403                    # 沒有 X-TS
    h = {"X-TS": "1"}
    assert c.post(u, json={"code": "2330", "field": "x", "id": "a" * 12}, headers=h).status_code == 400
    assert c.post(u, json={"code": "2330", "field": "yoy", "id": "a" * 12}, headers=h).status_code == 409     # 目前沒有這個值


def test_owner_panel_never_sent_to_members():
    import assets
    from tests._appsrc import dashboard_part
    assert "數字核對" in dashboard_part("20e-body-diag-members.html")
    html = open("templates/dashboard.html", encoding="utf-8").read()
    member = assets.strip_owner_only(html)
    assert "content-audit" in html and "content-audit" not in member and "ca-out" not in member
