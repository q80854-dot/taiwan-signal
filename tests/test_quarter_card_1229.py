"""2026-12-29 每季成績單（決策 OPS-1229-QUARTER-CARD）：只讀、只給站主；損益歸季、0050 含息對照與判讀門檻。"""
import pytest

import market_history
import official_bars as ob
import price_ranks
import quarter_card as qc
from state_store import store
from tests.test_kline_drawings_1226 import two  # noqa: F401

DAYS = ["2026-09-29", "2026-09-30", "2026-10-01", "2026-10-02", "2026-12-30", "2026-12-31", "2027-01-04", "2027-01-05"]


@pytest.fixture
def bars(monkeypatch):
    """0050：100 → 110 → 121 → 除息 1 元（120 → 132）→ 平盤 → …；價格單位 0.01 元。"""
    px = {"2026-09-29": (10000, 10000), "2026-09-30": (11000, 10000), "2026-10-01": (12100, 11000), "2026-10-02": (13200, ob.REF_X),
          "2026-12-30": (13200, 13200), "2026-12-31": (14520, 13200), "2027-01-04": (14520, 14520), "2027-01-05": (13068, 14520)}
    state = {"px": px}
    def load(want, since):
        assert want == {"TSE": ["0050"]}
        B = {d: ob.Bar(c / 100, c / 100, c / 100, c / 100, 1000, r if r == ob.REF_X else r / 100) for d, (c, r) in state["px"].items() if d >= since}
        return {"TSE": {"0050": B}}, {"TSE": set(B)}
    monkeypatch.setattr(ob, "load", load)
    monkeypatch.setattr(market_history, "prev_days", lambda day, n: [d for d in DAYS[::-1] if d < day][:n])
    monkeypatch.setattr(price_ranks, "ex_kept", lambda: {})
    monkeypatch.setattr(price_ranks, "_cash", lambda need, ex: {("0050", d): 1.0 for d in need["0050"]})
    qc._reset_for_test()
    return state


def _use(monkeypatch, rows, first="2026-09-30"):
    monkeypatch.setattr(qc, "_rows", lambda: (first, rows))


def _r(day, pnl, r, sig=None):
    return {"day": day, "bar_date": sig or day, "pnl": pnl, "r_multiple": r}


NOW = qc.datetime(2027, 1, 5, 18, 0, tzinfo=qc.TPE)


def test_quarters_and_ranges():
    assert qc.quarters("2026-09-30", "2027-01-05") == ["2026Q3", "2026Q4", "2027Q1"]
    assert qc.q_range("2026Q4") == ("2026-10-01", "2026-12-31") and qc.q_range("2026Q2") == ("2026-04-01", "2026-06-30")
    assert qc.q_of("2026-12-31") == "2026Q4" and qc.q_of("2027-01-01") == "2027Q1"


def test_returns_by_quarter_and_dividend_included(bars, monkeypatch):
    import config
    monkeypatch.setattr(config, "ACCOUNT_BALANCE_TWD", 100000.0)
    _use(monkeypatch, [_r("2026-09-30", 10000, 2.0), _r("2026-12-31", -11000, -1.0), _r("", 500, 0.1, "2026-10-01")])
    o = qc.build(NOW)
    a, b, c = o["quarters"]
    assert (a["q"], a["n"], a["ret"], a["bench"]["pct"], a["open"]) == ("2026Q3", 1, 10.0, 10.0, False)      # 基準是第一個訊號前一天收盤
    assert (b["n"], b["ret"], b["wins"]) == (1, -10.0, 0)                                                   # 分母是當季開始時的 110,000
    assert b["bench"]["pct"] == round((1.1 * (132 / 120) * 1.0 * 1.1 - 1) * 100, 2)                         # 除息 1 元算進去
    assert (c["open"], c["n"], c["bench"]) == (True, 0, {"pct": -10.0, "from": "2026-12-31", "to": "2027-01-05"})
    assert o["total"]["undated"] == 1 and o["total"]["n"] == 3 and o["total"]["verdict"] == "insufficient"


@pytest.mark.parametrize("break_it,why", [("gap", "不完整"), ("div", "配息金額")])
def test_missing_official_data_gives_no_number(bars, monkeypatch, break_it, why):
    if break_it == "gap":
        bars["px"] = {d: v for d, v in bars["px"].items() if d != "2026-10-02"}
    else:
        monkeypatch.setattr(price_ranks, "_cash", lambda need, ex: {})
    _use(monkeypatch, [_r("2026-10-02", 100, 0.5)])
    o = qc.build(NOW)
    assert o["quarters"][1]["bench"]["pct"] is None and why in o["quarters"][1]["bench"]["why"]
    assert o["quarters"][0]["bench"]["pct"] == 10.0 and o["total"]["bench"]["pct"] is None


def test_verdict_needs_enough_trades_a_positive_interval_and_beating_0050(bars, monkeypatch):
    many = lambda r, pnl: [_r("2026-10-02", pnl, r + (i % 3) * 0.01, f"2026-10-{i % 20 + 1:02d}") for i in range(40)]
    def verdict(rows):
        _use(monkeypatch, rows)
        return qc.build(NOW)["total"]["verdict"]
    assert verdict(many(0.5, 100000)) == "supported"
    assert verdict(many(0.5, 1)) == "not_proven"                      # 每筆穩定賺，但累計輸給 0050
    assert verdict(many(-0.02, 100000)) == "not_proven"               # 區間下緣不大於 0
    assert verdict(many(0.5, 100000)[:29]) == "insufficient"
    monkeypatch.setattr(ob, "load", lambda *a: ({"TSE": {}}, {"TSE": set()}))
    assert verdict(many(0.5, 100000)) == "no_bench"


def test_reads_closed_signals_and_skips_etf_shorts():
    with store._conn() as c:
        c.execute("DELETE FROM signals")
        for i, (code, d, st, pnl, risk) in enumerate([("9001", "buy", "closed", 300, 200), ("0056", "sell", "closed", 900, 100), ("9002", "buy", "active", 0, 100), ("9003", "sell", "closed", -50, None)]):
            c.execute("INSERT INTO signals (id, ticker, code, direction, status, pnl_twd, risk_twd, generated_at, closed_at) VALUES (?,?,?,?,?,?,?,?,?)",
                      (f"qc{i}", code + ".TW", code, d, st, pnl, risk, f"2026-10-0{i + 1}T00:20:00+00:00", "2026-12-31T17:00:00+00:00"))
    try:
        first, rows = qc._rows()
        assert first == "2026-10-01" and sorted((r["pnl"], r["r_multiple"]) for r in rows) == [(-50.0, None), (300.0, 1.5)]
        assert {r["day"] for r in rows} == {"2027-01-01"}                 # UTC 17:00 是台北隔天，歸到下一季
    finally:
        with store._conn() as c:
            c.execute("DELETE FROM signals")


def test_weekly_line_only_when_a_quarter_just_ended(bars, monkeypatch):
    _use(monkeypatch, [_r("2026-12-31", 100, 0.5)])
    r = qc.build(NOW)
    assert qc.line(r, "2026Q4") is None and qc.line({}, None) is None
    assert "2026Q4 成績單：結案 1 筆" in qc.line(r, "2026Q3") and "樣本不足" in qc.line(r, "2026Q3")


def test_members_cannot_read_it(two):  # noqa: F811
    (_, a), (_, b) = two
    assert a.get("/api/performance/quarters").status_code == b.get("/api/performance/quarters").status_code == 403
    import protect
    assert "/api/performance/quarters" not in protect.MEMBER_GET_RULES
