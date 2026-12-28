# -*- coding: utf-8 -*-
"""12/28 股利年度合計與配發率、停資停券預告：沒配完的年度不算配發率；還沒開始的停資停券不算目前限制。"""
import json
import subprocess
from datetime import datetime
from pathlib import Path

P = Path(__file__).resolve().parent.parent / "templates/dashboard"


def test_years_are_summed_and_unfinished_year_is_marked():
    import finmind_data as fm
    rows = [{"period": "112年第4季", "cash": 1.0, "stock": None}] + [{"period": f"113年第{q}季", "cash": 2.0, "stock": None} for q in (1, 2, 3, 4)] \
        + [{"period": "114年第1季", "cash": 3.0, "stock": 0.5}, {"period": "114年第2季", "cash": None, "stock": None}, {"period": "", "cash": 9.0, "stock": 9.0}]
    Y = fm._dividend_years(rows, "2026-03-01")
    assert Y == [{"year": 2025, "cash": 3.0, "stock": 0.5, "n": 2, "done": False}, {"year": 2024, "cash": 8.0, "stock": None, "n": 4, "done": True}]
    assert fm._dividend_years(rows, "2026-09-01")[0]["done"] is True and fm._dividend_years([], "2026-09-01") == []


def _years(fm_, eps):
    js = "const v5Num=v=>v==null||v===''||!isFinite(+v)?null:+v;let _v5={d:{fin_series:{quarters:{years:%s}}}};" % json.dumps(eps) \
        + (P / "35q-dividend.js").read_text(encoding="utf-8") + f"\nconsole.log(JSON.stringify(dvYears({json.dumps(fm_)})));"
    r = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    return [(y["year"], y["pay"]) for y in json.loads(r.stdout)]


def test_payout_needs_a_finished_profitable_year():
    D = {"years": [{"year": 2026, "cash": 2, "done": False}, {"year": 2025, "cash": 5, "done": True}, {"year": 2024, "cash": 1, "done": True},
                   {"year": 2023, "cash": 1, "done": True}, {"year": 2022, "cash": None, "done": True}]}
    eps = [{"year": 2026, "eps": 4}, {"year": 2025, "eps": 10}, {"year": 2024, "eps": -1}, {"year": 2022, "eps": 3}]
    assert _years({"dividend": D}, eps) == [(2026, None), (2025, 50), (2024, None), (2023, None), (2022, None)]


def test_member_table_uses_only_once_a_year_payers():
    D = {"recent_only": True, "records": [{"period": "114年", "cash": 5}, {"period": "114年第3季", "cash": 1}]}
    assert _years({"dividend": D}, [{"year": 2025, "eps": 10}]) == [(2025, 50)]


def _flags(monkeypatch, rows):
    import market_extras as mx
    monkeypatch.setattr(mx, "_get", lambda url, timeout=20: rows if url.endswith("BFI84U") else [])
    return mx.build_flags(datetime(2026, 12, 28, 12, 0))


def test_upcoming_margin_stop_is_not_a_current_limit(monkeypatch):
    import market_extras as mx
    import stock_events
    f = _flags(monkeypatch, [{"Code": "9001", "StartDate": "1151225", "EndDate": "1151230", "Reason": "除息"},
                             {"Code": "9002", "StartDate": "1160105", "EndDate": "1160108", "Reason": "股東會"},
                             {"Code": "9003", "StartDate": "1151201", "EndDate": "1151204", "Reason": "除息"}])
    assert list(f["margin_stop"]) == ["9001"] and list(f["margin_stop_next"]) == ["9002"]
    monkeypatch.setattr(mx, "get_flags_web", lambda: (f, {"state": "ok"}))
    o = mx.stock_flags("9002")
    assert o["margin_stop_next"]["from"] == "2027-01-05" and "margin_stop" not in [x["key"] for x in o["flags"]]
    monkeypatch.setitem(mx._cache, "v", f)
    monkeypatch.setattr(stock_events, "_today", lambda: "2026-12-28")
    for n in ("_exdiv", "_news", "_revenue"):
        monkeypatch.setattr(stock_events, n, lambda *a: None)
    ev = stock_events.nearest(["9001", "9002", "9003"])
    assert ev["9001"]["event"]["days"] == 0 and ev["9002"]["event"]["days"] == 8 and ev["9003"]["event"] is None
