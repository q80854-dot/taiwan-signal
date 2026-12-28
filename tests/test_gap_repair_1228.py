"""漏抓的交易日自動補回（gap_repair）：只存官方那一天的數字，補到才接上；補不到維持空白。不連外。"""
import os
import sys
from datetime import datetime

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import gap_repair as gr  # noqa: E402
import market_history as mh  # noqa: E402
import official_bars as ob  # noqa: E402
import state_store  # noqa: E402

DAYS = ["2026-12-25", "2026-12-24", "2026-12-23", "2026-12-22", "2026-12-21"]


@pytest.fixture
def db(monkeypatch):
    monkeypatch.setattr(mh, "_now", lambda: datetime(2026, 12, 28, 4, 5))
    monkeypatch.setattr(mh, "_is_open", lambda d: d.weekday() < 5)
    monkeypatch.setattr(mh, "prev_days", lambda day, n: DAYS[:n])
    import twse_http
    monkeypatch.setattr(twse_http, "www_down", lambda: False)
    monkeypatch.setattr(gr, "GOAL", {"breadth": 5, "margin": 5, "inst_amt": 0, "tx": 0, "valuation": 0})
    monkeypatch.setattr(ob, "day_rows", lambda m, d: {})
    st = state_store.store

    def wipe():
        gr._ensure()
        mh._done.clear(), mh._retry_at.clear()
        with st._conn() as c:
            for t in ("display_fill", "breadth_daily", "valuation_daily", "margin_chg_daily_history"):
                c.execute(f"DELETE FROM {t}")
            c.execute("DELETE FROM meta WHERE key IN (?,?,?)", (gr.META, "margin_balance_history", "taifex_hist"))
    wipe()
    yield st
    wipe()


def _mg(day, bal):
    f = ["項目", "買進", "賣出", "現金(券)償還", "前日餘額", "今日餘額"]
    return {"stat": "OK", "date": day.replace("-", ""), "tables": [{"title": "信用交易統計", "fields": f, "data": [["融資金額(仟元)", "1", "1", "1", "9", f"{bal:,}"]]}]}


def test_hole_is_filled_with_that_days_official_number(db, monkeypatch):
    db.set_meta("margin_balance_history", [{"date": d, "balance": 3e8 + i * 1e5, "src": "twse_official"} for i, d in enumerate(reversed(DAYS)) if d != "2026-12-23"])
    asked = []
    monkeypatch.setattr(ob, "_fetch", lambda u: asked.append(u) or _mg("2026-12-23", 312_345_678))
    r = gr.step()
    assert (r["state"], r["kind"], r["day"]) == ("ok", "margin", "2026-12-23") and len(asked) == 1 and "date=20261223" in asked[0]
    import ui_data
    monkeypatch.setattr(ui_data, "_now", mh._now)
    monkeypatch.setattr(ui_data, "_owner", lambda: False)
    got = {x["d"]: x["v"] for x in ui_data.margin_history()}
    assert got["2026-12-23"] == 3123.5 and len(got) == 5
    assert gr.step()["state"] == "done" and len(asked) == 1            # 補完就不再問
    assert all(h["date"] != "2026-12-23" for h in db.get_meta("margin_balance_history"))   # 原本的紀錄不動


def test_wrong_date_or_no_data_is_never_stored(db, monkeypatch):
    monkeypatch.setattr(ob, "_fetch", lambda u: _mg("2026-12-18", 300_000_000))
    for _ in range(3):
        assert gr.step()["state"] == "bad"
    assert gr.step()["state"] == "stopped" and gr.filled("margin", "2026-12-01") == {}


def test_blocked_stops_for_the_day(db, monkeypatch):
    n = []
    def no(u):
        n.append(1)
        raise ob.Blocked("HTTP 403")
    monkeypatch.setattr(ob, "_fetch", no)
    assert gr.step()["state"] == "blocked" and gr.step()["state"] == "stopped" and len(n) == 1


def test_futures_site_blocked_does_not_stop_other_data(db, monkeypatch):
    import taifex
    monkeypatch.setattr(gr, "GOAL", {"breadth": 0, "margin": 1, "inst_amt": 0, "tx": 3, "valuation": 0})
    monkeypatch.setattr(ob, "_fetch", lambda u: _mg("2026-12-25", 3))
    def cool(day=None):
        raise taifex.Cooling("冷卻中")
    monkeypatch.setattr(taifex, "fetch_futures_web", cool)
    assert [gr.step()["state"] for _ in range(3)] == ["ok", "blocked", "done"]


def test_breadth_is_recounted_from_stored_official_closes(db, monkeypatch):
    monkeypatch.setattr(gr, "GOAL", {"breadth": 5, "margin": 0, "inst_amt": 0, "tx": 0, "valuation": 0})
    bars = {f"{1000 + i}": ob.Bar(10, 10, 10, 11.0 if i < 500 else 9.5 if i < 800 else 10.0, 1, 10.0) for i in range(900)}
    bars["0050"] = ob.Bar(10, 10, 10, 11.0, 1, 10.0)
    bars["9999"] = ob.Bar(10, 10, 10, 11.0, 1, "x")                       # 官方不和前一天比：不算漲跌
    monkeypatch.setattr(ob, "day_rows", lambda m, d: bars if d == "2026-12-23" else {})
    monkeypatch.setattr(ob, "_fetch", lambda u: pytest.fail("不該連外"))
    assert gr.step()["local"] == 1
    b = mh.breadth_history("TSE", "2026-12-01")
    assert list(b) == ["2026-12-23"]
    b = b["2026-12-23"]
    assert (b["advancers"], b["decliners"], b["unchanged"], b["limit_up"], b["covered"]) == (500, 300, 100, 500, 900)


def test_order_recent_days_first_then_older_valuation():
    days = [f"d{i:03d}" for i in range(250)]
    have = {k: set() for k in gr.GOAL}
    t = gr.missing(days, have, {"margin|d000": 3})
    assert t[0][1] == "d000" and ("margin", "d000") not in t and ("margin", "d001") in t
    assert t.index(("valuation", "d059")) < t.index(("valuation", "d060")) and max(i for i, x in enumerate(t) if x[0] == "tx") < t.index(("valuation", "d060"))


def test_scan_and_scoring_never_read_the_filled_table():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for f in ("scanner.py", "signal_engine.py", "risk_manager.py", "fund_score.py", "strategy_version.py", "backtester.py", "shadow.py", "data_fetcher.py"):
        s = open(os.path.join(root, f), encoding="utf8").read()
        assert "display_fill" not in s and "import gap_repair" not in s, f
