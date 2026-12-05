"""2026-12-06 V2 Wave 1 W08 第一步（站主核准 OWNER-1206-W1／OD-1205-03 選項 (a)）：只加測試、記錄現行行為，程式不變。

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
    ({"source": "x"}, "normal", True, 0.0),                       # KNOWN_DEFECT TS-007：只有 source → 判可用、chg 代 0
    ({"chg": None, "source": "x"}, "normal", True, 0.0),          # KNOWN_DEFECT TS-007：chg=None → 代 0
    ({"chg": 0.0, "source": "x"}, "normal", True, 0.0),           # 真實平盤：正確
    ({"chg": 0.5, "source": "x"}, "normal", True, 0.5),           # 正常值：正確
])
def test_circuit_breaker_current_behavior(twii, level, available, chg):
    r = _cb(twii)
    assert (r["level"], r["data_available"], r["twii_chg"]) == (level, available, chg)


def test_circuit_breaker_nan_change_is_treated_as_normal():
    r = _cb({"chg": float("nan"), "source": "x"})                  # KNOWN_DEFECT TS-007：NaN 比較皆為假 → normal
    assert r["level"] == "normal" and r["data_available"] is True and math.isnan(r["twii_chg"])


def test_circuit_breaker_string_change_raises():
    with pytest.raises(ValueError):                                # 現況：字串 chg 直接丟例外（呼叫端如何處理見下）
        _cb({"chg": "abc", "source": "x"})


def test_vix_partial_fields_default_to_20():
    r = _cb({"chg": 0.1, "source": "x"}, {"source": "x"})          # KNOWN_DEFECT TS-007：VIX 沒有 price → 代 20
    assert r["vix"] == 20.0 and r["data_available"] is True and r["level"] == "normal"


# ── V17：缺 risk_twd ─────────────────────────────────────────
def test_margin_usage_missing_risk_twd_counts_as_zero():
    r = rm.check_margin_usage([{"risk_pct": 1.0}])                 # KNOWN_DEFECT V17：缺值當 0，不是拒絕
    assert r["total_risk_twd"] == 0


def test_formal_6pct_gate_missing_risk_twd_counts_as_zero(monkeypatch):
    """正式資金閘門 `scanner.TWScanEngine._cash_risk_fit`：既有部位缺 risk_twd 時，該部位的停損風險當 0，
    新單可用的風險額度因此被高估（KNOWN_DEFECT V17，`scanner.py:876–885`）。"""
    import scanner
    import signal_engine
    from config import ACCOUNT_BALANCE_TWD
    seen = {}

    def fake_fit(sig, cash, risk_left):
        seen["risk_left"] = risk_left
        return sig
    monkeypatch.setattr(signal_engine, "fit_to_cash", fake_fit)
    full = ACCOUNT_BALANCE_TWD * rm.open_risk_cap()
    scanner.TWScanEngine._cash_risk_fit([{"ticker": "T.TW", "suggested_shares": 1}],
                                   [{"entry_price": 1.0, "suggested_shares": 1}])     # 缺 risk_twd
    assert seen["risk_left"] == pytest.approx(full)
    scanner.TWScanEngine._cash_risk_fit([{"ticker": "T.TW", "suggested_shares": 1}],
                                   [{"entry_price": 1.0, "suggested_shares": 1, "risk_twd": 1000}])
    assert seen["risk_left"] == pytest.approx(full - 1000)                             # 有值時正確扣除
