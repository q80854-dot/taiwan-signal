# -*- coding: utf-8 -*-
"""同業比較的營收與獲利（12/28）：只比同一個月、同一季；期別不同、沒有資料、核對中的一律留空。"""
import pytest


def _run(monkeypatch, rev, stmt, held=None, code="1101"):
    import app
    import content_audit
    import fin_history
    import fundamentals
    import stock_universe
    cs = [str(1101 + i) for i in range(5)]
    monkeypatch.setattr(stock_universe, "build_live_universe", lambda **k: [
        {"code": c, "name": "測試股", "sector": "水泥工業", "close": 10.0, "change_pct": 0.1, "volume_lots": 10, "quote_date": "2026-12-24"} for c in cs])
    monkeypatch.setattr(fundamentals, "fetch_valuation_map", lambda: {})
    monkeypatch.setattr(fundamentals, "fetch_monthly_revenue_map", rev if callable(rev) else (lambda: rev))
    monkeypatch.setattr(fin_history, "latest_cumulative", stmt if callable(stmt) else (lambda codes: stmt))
    monkeypatch.setattr(content_audit, "held_fields", lambda c: (held or {}).get(c, set()))
    p = app._peers_block(code, "水泥工業")
    return p, {r["code"]: r for r in p["rows"]}


def _r(y, p="11511", ly=100):
    return {"yoy_pct": y, "period": p, "revenue_ly": ly}


def test_same_month_only_and_negative_base_left_blank(monkeypatch):
    p, by = _run(monkeypatch, {"1101": _r(10.0), "1102": _r(30.0), "1103": _r(-5.0), "1104": _r(99.0, "11510"), "1105": _r(80.0, ly=0)}, {})
    assert p["rev_period"] == "2026-11" and p["rank_by_yoy"] == [2, 3] and p["median_yoy"] == 10.0
    assert by["1104"]["rev_yoy"] is None                         # 還沒申報 11 月，不拿 10 月的來比
    assert by["1105"]["rev_yoy"] is None                         # 去年同月是 0，年增率沒有意義


def test_early_reporters_do_not_become_the_ranking(monkeypatch):
    """月初只有少數公司先申報：仍用多數公司都有的那個月比較。"""
    p, by = _run(monkeypatch, {"1101": _r(10.0), "1102": _r(3.0, "11510"), "1103": _r(4.0, "11510"), "1104": _r(5.0, "11510"), "1105": _r(6.0, "11510")}, {})
    assert p["rev_period"] == "2026-10" and by["1101"]["rev_yoy"] is None and by["1102"]["rev_yoy"] == 3.0


def test_same_quarter_only_and_held_values_hidden(monkeypatch):
    q = lambda per, eps, g=30.0: {"period": per, "eps": eps, "revenue": 100.0, "gross": g}
    p, by = _run(monkeypatch, {}, {"1101": q("2026Q3", 1.5), "1102": q("2026Q2", 9.0), "1103": q("2026Q3", 2.0), "1104": q("2026Q3", -0.4, None)}, {"1103": {"eps"}})
    assert p["ytd_period"] == "2026Q3" and by["1101"]["eps_ytd"] == 1.5 and by["1101"]["gm_ytd"] == 30.0
    assert by["1102"]["eps_ytd"] is None and by["1102"]["gm_ytd"] is None
    assert by["1103"]["eps_ytd"] is None and by["1103"]["gm_ytd"] == 30.0
    assert by["1104"]["eps_ytd"] == -0.4 and by["1104"]["gm_ytd"] is None
    assert p["rev_period"] is None and p["rank_by_yoy"] is None


def test_source_failure_keeps_the_rest(monkeypatch):
    def boom(*a):
        raise RuntimeError("x")
    p, by = _run(monkeypatch, boom, boom)
    assert len(by) == 5 and by["1101"]["close"] == 10.0 and by["1101"]["rev_yoy"] is None and by["1101"]["eps_ytd"] is None


def test_latest_cumulative_takes_newest_quarter():
    import fin_history as fh
    fh._save({("9801", "2026Q2"): {"kind": "ci", "eps": 1.0, "revenue": 50.0, "gross": 10.0},
              ("9801", "2026Q3"): {"kind": "ci", "eps": 2.0, "revenue": 90.0, "gross": 20.0}}, ("eps", "revenue", "gross"))
    r = fh.latest_cumulative(["9801", "9802"])
    assert set(r) == {"9801"} and r["9801"]["period"] == "2026Q3" and r["9801"]["eps"] == pytest.approx(2.0)
    assert fh.latest_cumulative([]) == {}


def test_official_volume_written_in_batches():
    """一次一批寫入：超過一批的筆數都要寫到、重複的以最後一筆為準、再寫一次會更新。"""
    from state_store import store
    rows = [(f"V{i:04d}", "2026-12-24", i) for i in range(450)] + [("V0003", "2026-12-24", 777)]
    assert store.upsert_official_volumes(rows) is True
    assert store.get_official_volumes("V0003") == {"2026-12-24": 777} and store.get_official_volumes("V0449") == {"2026-12-24": 449}
    assert store.upsert_official_volumes([("V0449", "2026-12-24", 5)]) and store.get_official_volumes("V0449") == {"2026-12-24": 5}
