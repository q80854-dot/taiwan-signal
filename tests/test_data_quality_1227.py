"""OPS-1227-DATA-QUALITY：資料品質紀錄與顯示口徑。全部離線，不改選股輸入。"""
import json
import types
from datetime import date, datetime, timedelta, timezone

import pytest

import data_fetcher as df
import inst_dealer
from state_store import store

TPE = timezone(timedelta(hours=8))


# ── 4. 自營商買賣超：全站同一個算法 ──
def _t86_row(code, foreign, trust, dealer):
    r = ["0"] * 19
    r[0], r[1], r[4], r[10], r[18] = code, "測試", f"{foreign:,}", f"{trust:,}", f"{foreign + trust + dealer:,}"
    return r


@pytest.fixture
def inst_db():
    with store._conn() as c:
        c.execute("DELETE FROM inst_daily")
    yield store
    with store._conn() as c:
        c.execute("DELETE FROM inst_daily")


def test_dealer_from_shares_and_from_row():
    # 外資 1,400、投信 1,400、自營 600 股：合計 3,400 → 3 張；用張數相減是 3−1−1＝1，用股數是 0.6 張 → 1
    assert inst_dealer.from_shares(3400, 1400, 1400) == 1
    # 外資 1,400、投信 1,400、自營 200：合計 3,000 → 3 張；張數相減得 1，實際 0.2 張 → 0
    assert inst_dealer.from_shares(3000, 1400, 1400) == 0
    assert inst_dealer.from_shares(-500, 0, 0) == -1 and inst_dealer.from_shares(None, 0, 0) is None
    row = {"foreign_net": 1, "trust_net": 1, "total_net": 3}
    assert inst_dealer.of(dict(row, dealer_net=0)) == 0 and not inst_dealer.derived(dict(row, dealer_net=0))
    assert inst_dealer.of(row) == 1 and inst_dealer.derived(row)
    assert inst_dealer.of(dict(row, trust_net=None)) is None


def test_every_dealer_display_agrees_with_rank(inst_db):
    parsed = df._t86_parse([_t86_row("2330", 1400, 1400, 200), _t86_row("2317", -2600, 0, 200)])
    want = {c: v["dealer_net"] for c, v in parsed.items()}                 # 排行用的數字
    assert want == {"2330": 0, "2317": 0}
    assert inst_db.upsert_inst_daily("2026-12-24", parsed) == 2
    assert {c: inst_dealer.of(v) for c, v in inst_db.get_inst_day("2026-12-24").items()} == want
    assert {r["code"]: inst_dealer.of(r) for r in inst_db.get_inst_since("2026-12-24")} == want
    assert {r["code"]: int(r["d"]) for r in inst_db.get_inst_sums(["2026-12-24"])} == want
    assert inst_db.get_market_inst_flow(5)[0]["dealer"] == 0
    assert inst_db.get_inst_raw_debug(5)["agg"]["dealer"] == 0
    assert df._inst_from_db("20261224")["2330"]["dealer_net"] == 0          # 資料庫備援也帶得到


def test_dealer_missing_column_value_falls_back_and_correction_clears_it(inst_db):
    inst_db.upsert_inst_daily("2026-12-23", {"2330": {"name": "x", "foreign_net": 1, "trust_net": 1, "total_net": 3, "dealer_net": 0}})
    inst_db.upsert_inst_daily("2026-12-23", {"2330": {"name": "x", "foreign_net": 1, "trust_net": 1, "total_net": 5}})
    v = inst_db.get_inst_day("2026-12-23")["2330"]
    assert v["dealer_net"] is None and inst_dealer.of(v) == 3              # 更正後不留舊的自營商
    assert int(inst_db.get_inst_sums(["2026-12-23"])[0]["d"]) == 3


def test_selection_modules_do_not_use_dealer():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    for f in ("scanner.py", "signal_engine.py", "risk_manager.py", "fund_score.py", "regime.py"):
        t = (root / f).read_text(encoding="utf-8")
        assert "dealer" not in t and "inst_dealer" not in t, f


# ── 5. Yahoo：空表其實是連不上時，健康紀錄要寫對；回傳值與熔斷預設不變 ──
class _Resp:
    def __init__(self, code):
        self.status_code, self.text = code, "x"

    def json(self):
        if self.status_code == 404:
            return {"chart": {"result": None, "error": {"code": "Not Found", "description": "No data found, symbol may be delisted"}}}
        return {"chart": {"result": None, "error": {"code": "Unauthorized", "description": "Invalid Crumb"}}}


@pytest.fixture
def yahoo(monkeypatch):
    pytest.importorskip("yfinance")
    from yfinance.data import YfData
    import source_health
    rec = []
    monkeypatch.setattr(source_health, "record", lambda url, ok, ms, code=None, err=None, hint=None: rec.append((ok, str(err or ""))))
    monkeypatch.delenv("YF_TRIP_ON_EMPTY", raising=False)
    df._YF_CB.update(fails=0, until=0.0)

    def run(result, n=5):
        def get(self, *a, **k):
            if isinstance(result, Exception):
                raise result
            return _Resp(result)
        monkeypatch.setattr(YfData, "get", get)
        monkeypatch.setattr(YfData, "cache_get", get)
        out = []
        for _ in range(n):
            out.append(df._yf_history("2330.TW", period="5d", interval="1d"))
        return out, rec
    yield run
    df._YF_CB.update(fails=0, until=0.0)


@pytest.mark.parametrize("failure", [TimeoutError("Operation timed out"), ConnectionError("connection refused"), 401, 503])
def test_yahoo_empty_because_of_connection_is_recorded_down(yahoo, failure):
    out, rec = yahoo(failure)
    assert rec and all(not ok for ok, _ in rec) and rec[0][1]
    assert all(h is not None and h.empty for h in out)                     # 回傳值與修正前相同：空表，不是 None
    assert not df.yahoo_circuit_open() and df._YF_CB["fails"] == 0         # 預設不提早跳閘（會改變掃描讀到的 K 線）


def test_yahoo_unknown_symbol_is_still_reachable(yahoo):
    out, rec = yahoo(404)
    assert rec and all(ok for ok, _ in rec) and not df.yahoo_circuit_open()


def test_yahoo_trip_on_empty_only_when_switched_on(yahoo, monkeypatch):
    monkeypatch.setenv("YF_TRIP_ON_EMPTY", "1")
    out, _ = yahoo(TimeoutError("Operation timed out"))
    assert df.yahoo_circuit_open() and out[-1] is None
