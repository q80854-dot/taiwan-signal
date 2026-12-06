"""2026-12-06 第二步（站主核准 OD-1205-03 (b)，12/06「通通去處理」）：KNOWN_DEFECT 斷言已翻轉為修正後行為。

原說明（第一步）：
2026-12-06 V2 Wave 1 W08 第一步（站主核准 OWNER-1206-W1／OD-1205-03 選項 (a)）：只加測試、記錄現行行為，程式不變。

這些測試是「現況特性測試」（characterization）：斷言的是**目前**的行為，包括已知缺陷（TS-007、V17）。
之後若站主核准改判定（OD-1205-03 (b)，屬風控行為變更、動到凍結檔），必須同時改這裡的斷言，
並寫入 DECISION_LOG＋CHANGE_CONTROL。標 KNOWN_DEFECT 的斷言就是要被那次變更翻轉的地方。
"""
import math

import pytest

import risk_manager as rm


def _cb(twii, vix=None):
    return rm.check_market_circuit_breaker({"index": {"twii": twii, "vix": vix if vix is not None else {"price": 15, "source": "x"}}})


# ── TS-007：大盤／VIX 部分欄位缺失 ─────────────────────────────
@pytest.mark.parametrize("twii,level,available,chg", [
    ({}, "unknown", False, 0.0),                                  # 整份缺：正確標 unknown
    ({"source": "error"}, "unknown", False, 0.0),                 # 來源錯誤：正確標 unknown
    ({"source": "x"}, "unknown", False, 0.0),                     # 修正 TS-007：只有 source → 資料缺失
    ({"chg": None, "source": "x"}, "unknown", False, 0.0),        # 修正 TS-007：chg=None → 資料缺失
    ({"chg": 0.0, "source": "x"}, "normal", True, 0.0),           # 真實平盤：正確
    ({"chg": 0.5, "source": "x"}, "normal", True, 0.5),           # 正常值：正確
])
def test_circuit_breaker_current_behavior(twii, level, available, chg):
    r = _cb(twii)
    assert (r["level"], r["data_available"], r["twii_chg"]) == (level, available, chg)


def test_circuit_breaker_nan_change_is_missing():
    r = _cb({"chg": float("nan"), "source": "x"})                  # 修正 TS-007：NaN＝缺失
    assert r["level"] == "unknown" and r["data_available"] is False and not math.isnan(r["twii_chg"])


def test_circuit_breaker_string_change_is_missing():
    r = _cb({"chg": "abc", "source": "x"})                         # 修正：非數字字串＝缺失，不丟例外
    assert r["level"] == "unknown" and r["data_available"] is False


def test_vix_partial_fields_are_missing():
    r = _cb({"chg": 0.1, "source": "x"}, {"source": "x"})          # 修正 TS-007：VIX 沒有 price → 缺失，不代 20
    assert r["data_available"] is False and r["level"] == "unknown"


def test_known_values_still_trigger_with_other_side_missing():
    assert _cb({"chg": -9.0, "source": "x"}, {"source": "x"})["level"] == "extreme"      # 大盤重挫照擋
    assert _cb({"source": "x"}, {"price": 60, "source": "x"})["level"] == "extreme"      # VIX 極端照擋
    assert _cb({"source": "x"}, {"price": 0, "source": "x"})["data_available"] is False   # VIX 0 視為無效


def test_signal_engine_blocks_long_when_market_data_incomplete():
    import inspect
    import signal_engine
    src = inspect.getsource(signal_engine.generate_signal_tw)
    i = src.index('mc.get("data_available") is False')
    assert 'direction == "buy"' in src[i - 40:i] and '_rej("macro_data")' in src[i:i + 260]


# ── V17：缺 risk_twd ─────────────────────────────────────────
@pytest.mark.parametrize("bad", [None, "", "x", float("nan")])
def test_margin_usage_missing_risk_twd_refuses_total(bad):
    r = rm.check_margin_usage([{"risk_pct": 1.0, "risk_twd": 500}, {"risk_pct": 1.0, "risk_twd": bad}])   # 修正 V17
    assert r["total_risk_twd"] is None and r["incomplete"] is True and r["missing_risk_twd"] == 1 and r["warning"] is True


def test_margin_usage_key_absent_refuses_total():
    r = rm.check_margin_usage([{"risk_pct": 1.0}])
    assert r["total_risk_twd"] is None and r["incomplete"] is True


def test_margin_usage_complete_unchanged():
    r = rm.check_margin_usage([{"risk_pct": 1.0, "risk_twd": 500}, {"risk_pct": 2.0, "risk_twd": 0}])
    assert r["total_risk_twd"] == 500 and r["total_risk_pct"] == 3.0 and not r.get("incomplete")


def test_formal_6pct_gate_missing_risk_twd_counts_as_zero(monkeypatch):
    """正式資金閘門 `scanner.TWScanEngine._cash_risk_fit`：既有部位缺 risk_twd 時拒絕計算（修正 V17）：
    本次新訊號全部不發並回傳原因（呼叫端通知站主）；有值時照常扣除。"""
    import scanner
    import signal_engine
    from config import ACCOUNT_BALANCE_TWD
    seen = {}

    def fake_fit(sig, cash, risk_left):
        seen["risk_left"] = risk_left
        return sig
    monkeypatch.setattr(signal_engine, "fit_to_cash", fake_fit)
    full = ACCOUNT_BALANCE_TWD * rm.open_risk_cap()
    kept, err = scanner.TWScanEngine._cash_risk_fit([{"ticker": "T.TW", "suggested_shares": 1}],
                                   [{"ticker": "OLD.TW", "entry_price": 1.0, "suggested_shares": 1}])     # 缺 risk_twd
    assert kept == [] and "risk_twd" in err and "OLD.TW" in err and "risk_left" not in seen
    scanner.TWScanEngine._cash_risk_fit([{"ticker": "T.TW", "suggested_shares": 1}],
                                   [{"entry_price": 1.0, "suggested_shares": 1, "risk_twd": 1000}])
    assert seen["risk_left"] == pytest.approx(full - 1000)                             # 有值時正確扣除


# ── 2026-12-06 Codex 審查補強 ──────────────────────────────────────────
def _mo(twii, vix):
    return {"index": {"twii": twii, "vix": vix}}


def test_fugle_without_prev_close_is_not_flat_market():
    from risk_manager import check_market_circuit_breaker as cb
    r = cb(_mo({"price": 23000, "chg": 0, "prev_known": False, "source": "fugle"}, {"price": 16.0, "source": "yahoo"}))
    assert r["data_available"] is False
    ok = cb(_mo({"price": 23000, "chg": 0, "prev_known": True, "source": "fugle"}, {"price": 16.0, "source": "yahoo"}))
    assert ok["data_available"] is True                       # 來源確有昨收的 0% 是真的平盤


@pytest.mark.parametrize("mo", [None, {"index": None}, {"index": {"twii": None, "vix": "x"}}, "bad"])
def test_bad_shapes_do_not_raise(mo):
    from risk_manager import check_market_circuit_breaker as cb
    assert cb(mo)["data_available"] is False


def test_huge_int_does_not_raise():
    from risk_manager import _finite, check_market_circuit_breaker as cb
    assert _finite(10 ** 400) is None
    assert cb(_mo({"chg": 10 ** 400, "source": "x"}, {"price": 16.0, "source": "y"}))["data_available"] is False


@pytest.mark.parametrize("bad", [None, float("nan"), float("inf"), True, "abc"])
def test_vix_bad_values_block_with_valid_twii(bad):
    from risk_manager import check_market_circuit_breaker as cb
    r = cb(_mo({"chg": 0.5, "source": "twse"}, {"price": bad, "source": "yahoo"}))
    assert r["data_available"] is False and r.get("action") != "stop_buy"


def test_macro_gate_runs_outside_fail_open_try():
    """熔斷硬擋要在外資／融資評分（fail-open 的 try）之前、而且自己失敗時不放行多單。"""
    import inspect
    import signal_engine
    src = inspect.getsource(signal_engine.generate_signal_tw)
    gate = src.index('_rej("macro_data")')
    soft = src.index("fc = check_foreign_flow(market_overview)")
    assert gate < soft
    blk = src[src.index("mc = check_market_circuit_breaker(market_overview)") - 200:gate]
    assert '"data_available": False' in blk                   # 檢查本身例外 → 當資料不完整


def test_twii_fugle_without_prev_falls_back(monkeypatch):
    import data_fetcher as df
    monkeypatch.setattr(df, "_fetch_fugle_index", lambda s: {"price": 23000.0, "chg": 0, "prev_known": False, "source": "fugle"})
    seen = []
    import requests
    def boom(*a, **k):
        seen.append(1); raise requests.ConnectionError("x")
    monkeypatch.setattr(df.requests, "get", boom)
    r = df._fetch_twii()
    assert not (r and r.get("source") == "fugle" and r.get("prev_known") is False)
    assert seen                                               # 確實改試其他來源
