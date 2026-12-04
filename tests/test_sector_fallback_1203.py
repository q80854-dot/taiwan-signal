"""2026-12-03：上市、上櫃日期不同時，類股相關區塊不再整片空白——改提供各市場自己的類股表並標明。"""
import json
import os
import subprocess

import pytest

from tests.test_rank_phase_1203 import _row, _get, _dash   # noqa: F401  (重用同一套假資料工具)


@pytest.fixture(autouse=True)
def _no_pre_close(monkeypatch):
    import stock_universe as su
    monkeypatch.setattr(su, "_today_if_pre_close", lambda: None)


def test_mismatch_gives_per_market_tables(monkeypatch):
    rows = [_row(f"11{i:02d}", "TSE", "2026-12-02", 1.0 + i) for i in range(6)]
    rows += [_row(f"55{i:02d}", "OTC", "2026-12-03", -1.0 - i, sector="生技") for i in range(6)]
    j = _get(monkeypatch, rows)
    assert j["dates_mismatch"] is True and j["heat"] == [] and j["sectors"] == []   # 合併表仍不跨日混算
    bm = j["sectors_by_market"]
    assert bm["TSE"]["date"] == "2026-12-02" and bm["OTC"]["date"] == "2026-12-03"
    assert [h["sector"] for h in bm["TSE"]["heat"]] == ["電子"]
    assert [h["sector"] for h in bm["OTC"]["heat"]] == ["生技"]
    assert bm["TSE"]["heat"][0]["avg"] == 3.5            # 只用上市 6 檔：(1+..+6)/6
    assert bm["TSE"]["sectors"][0]["share"] == 100.0     # 成交比重是「該市場內」


def test_same_day_still_merged(monkeypatch):
    rows = [_row(f"11{i:02d}", "TSE", "2026-12-03", 1.0) for i in range(6)]
    rows += [_row(f"55{i:02d}", "OTC", "2026-12-03", -1.0) for i in range(6)]
    j = _get(monkeypatch, rows)
    assert j["dates_mismatch"] is False and j["heat"][0]["n"] == 12


def _x6sec_js():
    h = _dash()
    i = h.index("function x6Sec(rk){")
    j = h.index("\n}\n", i) + 3
    md = h[h.index("const x6Md="):]
    md = md[:md.index("\n")]
    return md + "\n" + h[i:j]


def _run(rk):
    js = _x6sec_js() + f"\nconsole.log(JSON.stringify(x6Sec({json.dumps(rk)})));"
    out = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_x6sec_prefers_merged_then_tse_then_otc():
    merged = _run({"heat": [{"sector": "A"}], "sectors": [{"sector": "A"}], "share_vol_unknown": 2})
    assert merged["only"] is None and merged["lbl"] == "" and merged["vu"] == 2
    bm = {"TSE": {"date": "2026-12-02", "phase": "close", "heat": [{"sector": "T"}], "sectors": [{"sector": "T"}]},
          "OTC": {"date": "2026-12-03", "phase": "close", "heat": [{"sector": "O"}], "sectors": [{"sector": "O"}]}}
    r = _run({"dates_mismatch": True, "heat": [], "sectors": [], "sectors_by_market": bm})
    assert r["only"] == "TSE" and r["heat"][0]["sector"] == "T"
    assert "僅上市 12/02" in r["lbl"] and "不合併" in r["lbl"]
    bm["TSE"]["sectors"] = []
    r = _run({"dates_mismatch": True, "heat": [], "sectors": [], "sectors_by_market": bm})
    assert r["only"] == "OTC" and "僅上櫃 12/03" in r["lbl"]
    assert _run({"error": "x"})["heat"] == [] and _run(None)["sectors"] == []
