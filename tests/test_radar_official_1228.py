"""2026-12-28 雷達名單的官方財報欄位、市值，與會員側欄的官方摘要。答案由定義直接算。"""
import ast
import os

import pytest

import content_audit as ca
import fin_history as fh
import radar_extra as rx

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DAY = "2026-12-24"


@pytest.fixture
def w(monkeypatch):
    import company_info
    import official_bars as ob
    from state_store import store
    rx._reset_for_test(), ob._reset_for_test()
    fh.ensure_table(), ob._ensure()
    with store._conn() as c:                      # 其他測試檔也會寫官方收盤，先清掉，市值才不會混進來
        for t in ("statement_quarterly", "quarterly_margin_snapshot", "official_daily_bars"):
            c.execute(f"DELETE FROM {t}")
    monkeypatch.setattr(ca, "held", lambda code: [])
    monkeypatch.setitem(company_info._cache, "profile", {"ts": __import__("time").time(), "data": {
        "1101": {"market": "TSE", "issued_shares": 2_000_000_000}, "9105": {"market": "TSE", "issued_shares": 9e9}, "1102": {"market": "TSE", "issued_shares": None}}})
    monkeypatch.setattr(company_info, "_fresh", lambda n, e: True)
    yield monkeypatch
    rx._reset_for_test()


def _stmt(rows):
    fh._save({(c, p): v for c, p, v in rows}, fh.INC)


def test_finance_uses_one_common_quarter(w):
    _stmt([("1101", "2026Q3", {"revenue": 200, "gross": 50, "op": -10, "eps": 1.25}), ("1102", "2026Q3", {"revenue": 0, "gross": 0, "op": 5, "eps": -0.5}),
           ("1101", "2026Q2", {"revenue": 100, "gross": 90, "op": 80, "eps": 9}), ("1103", "2026Q2", {"revenue": 100, "gross": 90, "op": 80, "eps": 9})])
    v = rx.get()
    assert v["period"] == "2026Q3" and v["rows"]["1101"] == {"gm": 25.0, "om": -5.0, "eps": 1.25}
    assert v["rows"]["1102"] == {"eps": -0.5}                 # 營收 0：比率沒有意義
    assert "1103" not in v["rows"]                             # 還沒公布這一季：留空，不拿上一季的數字並排


def test_new_quarter_waits_until_most_companies_reported(w):
    _stmt([("1101", "2026Q4", {"revenue": 10, "gross": 5, "eps": 7})] + [(str(1101 + i), "2026Q3", {"revenue": 100, "gross": 10 + i, "eps": 1}) for i in range(4)])
    v = rx.get()
    assert v["period"] == "2026Q3" and v["rows"]["1101"]["gm"] == 10.0


def test_held_values_stay_blank(w):
    _stmt([("1101", "2026Q3", {"revenue": 200, "gross": 50, "op": 20, "eps": 1.25})])
    w.setattr(ca, "held", lambda code: [{"field": "gross", "period": "2026Q3"}, {"field": "eps", "period": "2026Q3"}])
    assert rx.get()["rows"]["1101"] == {"om": 10.0}


def test_market_cap_is_close_times_shares(w):
    import official_bars as ob
    w.setattr(ob, "latest_days", lambda: {"TSE": DAY})
    B = lambda c: ob.Bar(c, c, c, c, 1000, c)
    w.setattr(ob, "day_rows", lambda m, d: {"1101": B(45.5), "9105": B(8.0), "1102": B(30.0), "1104": B(20.0), "0050": B(60.0)} if (m, d) == ("TSE", DAY) else {})
    v = rx.get()
    assert v["cap_dates"] == {"TSE": DAY} and {c: x.get("cap") for c, x in v["rows"].items()} == {"1101": 910.0}      # 45.5 元 × 20 億股；存託憑證、沒有股數的不算


def test_one_part_failing_keeps_the_rest_and_is_not_cached(w):
    _stmt([("1101", "2026Q3", {"revenue": 200, "gross": 50, "op": 20, "eps": 1})])
    w.setattr(rx, "_caps", lambda: (_ for _ in ()).throw(RuntimeError("x")))
    assert rx.get()["rows"]["1101"]["gm"] == 25.0 and rx._mem["v"] is None


def test_technical_and_chip_fields_keep_their_own_dates(w):
    import chip_ranks
    import price_ranks
    w.setattr(price_ranks, "tech", lambda: {"TSE": (DAY, {"1101": [1, None, -1, 1.5]})})
    w.setattr(chip_ranks, "streaks", lambda: {"TSE": ("2026-12-23", {"1101": [3, None]})})
    v = rx.get()
    assert v["rows"]["1101"] == {"m20": 1, "h60": 0, "vr": 1.5, "fs": 3} and (v["tech_dates"], v["chip_dates"]) == ({"TSE": DAY}, {"TSE": "2026-12-23"})
    w.setattr(price_ranks, "tech", lambda: (_ for _ in ()).throw(RuntimeError("x")))
    assert rx.get()["rows"]["1101"] == {"fs": 3} and rx.get()["tech_dates"] == {}


def test_member_pack_masks_official_history_like_the_stock_page(w):
    q = {"quarters": [{"period": "2026Q3", "eps": 2.0, "gm": 40.0, "cum": {"eps": 6.0}, "bvps": 30}], "eps_ttm": {"to": "2026Q3", "value": 8}, "years": []}
    rev = {"months": [{"period": "2026-11", "revenue": 5, "yoy": 900.0, "mom": 1.0, "cum_yoy": 3.0}], "ttm": None, "years": []}
    src = {"official": {"revenue": rev, "quarters": q, "valuation": {"pb": {"cur": 9, "pctile": 1, "min": 1}}}}
    w.setattr(ca, "held", lambda code: [{"field": "eps", "period": "2026Q3"}, {"field": "yoy", "period": "11511"}, {"field": "pb", "period": DAY}])
    o = ca.apply_pack("1101", src)["official"]
    assert o["quarters"]["quarters"][0]["eps"] is None and o["quarters"]["quarters"][0]["cum"]["eps"] is None and o["quarters"]["eps_ttm"] is None
    assert o["quarters"]["quarters"][0]["gm"] == 40.0 and o["revenue"]["months"][0]["yoy"] is None and o["revenue"]["months"][0]["revenue"] == 5
    assert o["valuation"]["pb"]["cur"] is None and src["official"]["quarters"]["quarters"][0]["eps"] == 2.0      # 不動到快取裡的原始資料


def test_brief_survives_a_failing_part(w):
    import market_history as mh
    w.setattr(mh, "valuation_series", lambda code, **k: (_ for _ in ()).throw(RuntimeError("x")))
    b = fh.brief("1101")
    assert b["valuation"] is None and b["revenue"]["months"] == [] and b["quarters"]["quarters"] == []


def test_only_the_radar_page_reads_it():
    users = set()
    for base, dirs, files in os.walk(ROOT):
        dirs[:] = [d for d in dirs if d not in ("tests", "docs", "node_modules", "__pycache__") and not d.startswith(".")]
        for f in files:
            if f.endswith(".py"):
                t = ast.parse(open(os.path.join(base, f), encoding="utf-8").read())
                if any(isinstance(n, ast.Import) and any(a.name == "radar_extra" for a in n.names) for n in ast.walk(t)):
                    users.add(f)
    assert users == {"app.py"}
