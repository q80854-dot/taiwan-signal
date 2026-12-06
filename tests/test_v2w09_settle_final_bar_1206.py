"""2026-12-06 第二步（站主核准 OD-1205-04 (a)，12/06「通通去處理」）：只略過 last_bar_final == 0 的最後一根；
None 維持現行。KNOWN_DEFECT 斷言已翻轉。

原說明（第一步）：
2026-12-06 V2 Wave 1 W09 第一步（站主核准 OWNER-1206-W1／OD-1205-04：先做反例測試，不改正式碼）。

V14／N01：正式結算 `scanner.TWScanEngine._resolve_pending_signals` 組結算 K 棒時不看 `last_bar_final`。
盤中手動掃描時，最後一根是暫定價（last_bar_final=0），低點碰到停損就會被提前結案。

這是**現況特性測試**：標 KNOWN_DEFECT 的斷言記錄目前會結案的行為。若站主核准第二步
（只略過 last_bar_final == 0 的最後一根；None 維持現行），這些斷言要翻轉，並寫 DECISION_LOG＋CHANGE_CONTROL。
"""
from datetime import datetime, timedelta, timezone

import pytest

import scanner


_LAST = {}


def _run(monkeypatch, last_final, last_low=94.0, extra_bar=False, lows=None):
    import data_fetcher
    import risk_manager
    import telegram_bot
    from state_store import store

    gen = datetime.now(timezone.utc) - timedelta(days=3)
    d0 = (gen + timedelta(hours=8)).date()                     # 訊號日（臺北，生成時間在 09:00 之後）
    gen = datetime(d0.year, d0.month, d0.day, 8, 0, tzinfo=timezone.utc)   # 臺北 16:00
    days = [(d0 + timedelta(days=i)).isoformat() for i in range(0, 3 + (1 if extra_bar else 0))]
    if lows is None:
        lows = ([99.0, 99.0, 99.0, last_low] if extra_bar else [99.0, 99.0, last_low])   # extra_bar：前一天未觸價，隔天新的一根才觸停損
    else:
        days = [(d0 + timedelta(days=i)).isoformat() for i in range(len(lows))]
    data = {"dates": days, "opens": [100.0] * len(days), "highs": [101.0] * len(days), "lows": lows,
            "closes": [100.0] * len(days), "last_bar_final": last_final}
    sig = {"id": 1, "ticker": "T.TW", "code": "T", "name": "測試", "direction": "buy",
           "stop_loss": 95.0, "tp1": 110.0, "tp2": 120.0, "tp3": 130.0, "entry_price": 100.0,
           "current_price": 100.0, "suggested_shares": 1000, "generated_at": gen.isoformat(),
           "raw_json": {"expire_days": 60}}
    calls = []
    monkeypatch.setattr(store, "get_pending_signals", lambda *a, **k: [sig])
    monkeypatch.setattr(store, "update_signal_result", lambda *a, **k: calls.append((a, k)) or True)
    monkeypatch.setattr(store, "mark_signal_unfilled", lambda *a, **k: False)
    monkeypatch.setattr(store, "add_event", lambda *a, **k: None)
    monkeypatch.setattr(data_fetcher, "fetch_ohlcv", lambda *a, **k: data)
    monkeypatch.setattr(risk_manager, "record_signal_loss", lambda *a, **k: None)
    monkeypatch.setattr(telegram_bot, "send_alert", lambda *a, **k: True)
    eng = object.__new__(scanner.TWScanEngine)
    eng._resolve_pending_signals()
    _LAST["days"] = days
    return calls


def test_control_final_bar_hitting_stop_settles(monkeypatch):
    calls = _run(monkeypatch, last_final=1)
    assert len(calls) == 1 and calls[0][0][1] == "sl"          # 對照：已定案的 K 棒碰停損 → 結案（正確）


def test_unfinalized_last_bar_does_not_settle(monkeypatch):
    calls = _run(monkeypatch, last_final=0)
    assert calls == []                                          # 修正 V14：暫定價觸停損不結案，等定案


def test_false_finality_also_skipped(monkeypatch):
    assert _run(monkeypatch, last_final=False) == []


def test_unknown_finality_settles(monkeypatch):
    calls = _run(monkeypatch, last_final=None)
    assert len(calls) == 1                                       # 現況：None 也結案（第二步也維持，列入 W14）


def test_no_stop_touch_no_settlement(monkeypatch):
    calls = _run(monkeypatch, last_final=0, last_low=99.0)
    assert calls == []                                           # 未觸停損、未到期 → 留 pending（正確）


def test_next_day_final_bar_settles(monkeypatch):
    calls = _run(monkeypatch, last_final=1, extra_bar=True)
    assert len(calls) == 1                                       # 隔天出現新的已定案最後一根 → 正常結案


def test_earlier_final_bar_hit_settles_on_that_day_even_if_last_bar_unfinal(monkeypatch):
    """前一根已定案的 K 棒觸停損、最後一根未定案：必須以前一根的日期結案。
    保護日後的修正（只略過未定案的最後一根）不會連同已定案的觸價一起丟掉。"""
    calls = _run(monkeypatch, last_final=0, lows=[99.0, 94.0, 99.0])
    assert len(calls) == 1 and calls[0][0][1] == "sl"
    assert str(calls[0][1].get("exit_date"))[:10] == _LAST["days"][1], (calls[0][1].get("exit_date"), _LAST["days"])
