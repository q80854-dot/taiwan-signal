"""12/26 機構級檢查清單 S01（先進場才判斷出場）、S02（最後股數重算風險）、S04（停發與正常零檔分開）。
S01、S02 的輸入取自清單的重現案例（合成資料）。這一批動到結算、風控，未經站主核准不合併。"""
from datetime import date, timedelta

import pytest

import scanner
from config import ACCOUNT_BALANCE_TWD
from scanner import TWScanEngine as E
from signal_engine import fit_to_cash

import tests.test_v2w09_settle_final_bar_1206 as w09


# ───────── S01 ─────────
def _bars(o1, o2, d0=None):
    d0 = d0 or date(2026, 10, 2)
    return [{"bar_date": d0.isoformat(), "open": o1, "high": 101.0, "low": 94.0, "close": 97.0},
            {"bar_date": (d0 + timedelta(days=3)).isoformat(), "open": o2, "high": 106.0, "low": 99.0, "close": 104.0}]


def test_s01_control_first_open_present():
    bars, prev, note, wait = E._entry_bars(_bars(100.0, 105.0), 100.0)
    assert len(bars) == 2 and prev == 100.0 and note is None and wait is None


@pytest.mark.parametrize("bad", [None, 0, float("nan"), -1])
def test_s01_bars_before_entry_never_reach_the_simulator(bad):
    bars, prev, note, wait = E._entry_bars(_bars(bad, 105.0), 100.0, today=date(2026, 11, 2))
    assert [b["bar_date"] for b in bars] == ["2026-10-05"] and prev == 97.0
    assert "順延至 2026-10-05" in note and wait is None


def test_s01_waits_for_backfill_first():
    bars, _, _, wait = E._entry_bars(_bars(None, 105.0), 100.0, today=date(2026, 10, 5))
    assert bars == [] and "等來源補齊" in wait


def test_s01_halted_day_is_not_a_gap():
    b = _bars(None, 105.0)
    b[0].update(high=None, low=None, close=None)
    bars, prev, note, wait = E._entry_bars(b, 100.0, today=date(2026, 10, 5))
    assert len(bars) == 1 and prev == 100.0 and note is None and wait is None


def test_s01_no_open_at_all_is_not_settled():
    assert E._entry_bars(_bars(None, None), 100.0, today=date(2026, 12, 1))[3] == "沒有任何有效開盤價"


def _settle(monkeypatch, opens):
    """沿用 W09 的結算夾具（第三根低點 94 觸停損 95），只換開盤價。"""
    import data_fetcher
    real = monkeypatch.setattr
    def patched(obj, name, val, *a, **k):
        if obj is data_fetcher and name == "fetch_ohlcv":
            orig = val
            val = lambda *x, **y: dict(orig(), opens=list(opens))
        return real(obj, name, val, *a, **k)
    class MP:
        setattr = staticmethod(patched)
    return w09._run(MP, last_final=1, lows=[99.0, 94.0, 99.0])


def test_s01_settlement_end_to_end(monkeypatch):
    assert len(_settle(monkeypatch, [100.0, 100.0, 100.0])) == 1        # 對照：進場當天觸停損，照常結案


@pytest.mark.parametrize("opens", [[100.0, None, 100.0], [100.0, None, None]])
def test_s01_missing_open_does_not_settle_at_plan_price(monkeypatch, opens):
    assert _settle(monkeypatch, opens) == []


# ───────── S02 ─────────
def _sig(**k):
    return {"ticker": "N.TW", "direction": "buy", "entry_price": 100.0, "stop_loss": 95.0, "suggested_shares": 1000, **k}


HELD = [{"ticker": f"H{i}", "entry_price": 1.0, "suggested_shares": 1, "stop_loss": 0.5, "risk_twd": r}
        for i, r in enumerate((10000, 10000, 5000))]


def _risk(xs):
    return sum(x["suggested_shares"] * abs(x["entry_price"] - x["stop_loss"]) for x in xs)


@pytest.mark.parametrize("order", [(None, 5000), (5000, None), (None, None), (0, 0)])
def test_s02_total_never_exceeds_cap_whatever_the_field_says(order):
    assert ACCOUNT_BALANCE_TWD == 500000
    kept, err = E._cash_risk_fit([_sig(ticker=f"N{i}", risk_twd=r) for i, r in enumerate(order)], HELD)
    assert err is None and len(kept) == 1 and 25000 + _risk(kept) <= 30000
    assert kept[0]["risk_twd"] == 5000


@pytest.mark.parametrize("sl", [None, 0, 100.0, 105.0, float("nan"), "x"])
def test_s02_undefined_stop_is_rejected(sl):
    assert fit_to_cash(_sig(stop_loss=sl), 1e6, 0) is None
    assert fit_to_cash(_sig(stop_loss=sl), 1e6, 1e6) is None


def test_s02_short_stop_must_be_above_entry():
    assert fit_to_cash(_sig(direction="sell", stop_loss=95.0), 1e6, 1e6) is None
    assert fit_to_cash(_sig(direction="sell", stop_loss=105.0), 1e6, 1e6)["suggested_shares"] == 1000


def test_s02_negative_existing_risk_refuses():
    ok = [dict(HELD[0], risk_twd=28000), dict(HELD[1], risk_twd=0)]
    kept, err = E._cash_risk_fit([_sig()], ok)
    assert err is None and kept[0]["suggested_shares"] == 400                     # 對照
    kept, err = E._cash_risk_fit([_sig()], [ok[0], dict(HELD[1], risk_twd=-4000)])
    assert kept == [] and "無效" in err


# ───────── S04 ─────────
def test_s04_market_stop_reason():
    ok = {"index": {"twii": {"chg": 0.1, "source": "x"}, "vix": {"price": 15, "source": "x"}}}
    assert E._market_stop_reason(ok) is None
    assert E._market_stop_reason({}) == ("blocked", "market_data")
    assert E._market_stop_reason({"can_trade": False, "market_status": "data_error"}) == ("blocked", "market_data")
    bad = {"index": {"twii": {"chg": -9.0, "source": "x"}, "vix": {"price": 15, "source": "x"}}}
    assert E._market_stop_reason(bad) == ("zero", "market_stop_buy")


def test_s04_session_state_db_error_sets_flag():
    class S:
        def read_meta(self, k): return ("error", None)
    assert E._session_state(S(), "2026-12-28")["_read_error"] is True
    class M:
        def read_meta(self, k): return ("missing", None)
    assert "_read_error" not in E._session_state(M(), "2026-12-28")
