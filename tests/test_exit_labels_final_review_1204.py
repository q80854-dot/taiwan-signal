"""2026-12-04 網站出場線獨立終審 2 項阻擋的回歸測試（使用者規則：絕不可把虧損叫停利）。

B1：舊事件標題裡不含「停損」的「停利 N」（例如「停利一＋停利二＋停利三」「停利一＋逾期」）也沒有成本資料
    → 顯示中性「目標 N 出場」；新版結算在內文帶 LABEL_MARK，標題的停利已對照成本判定 → 原樣顯示。
B2：結案卡的結果標籤只依結案代碼（tp1/tp2/tp3），不代表該腿或整筆在成本有利一側 → 中性「達目標 N」、不用綠色。
"""
import os
import re

import execution as ex
import scanner as scanner_mod
from scanner import TWScanEngine

SRC = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "templates", "dashboard.html"),
           encoding="utf-8").read().replace("\r\n", "\n")


def test_b1_old_titles_without_stop_are_neutral():
    assert ex.relabel_exit_text("X 停利一＋停利二＋停利三") == "X 目標 1 出場＋目標 2 出場＋目標 3 出場"
    assert ex.relabel_exit_text("X 停利一＋逾期", "均價 99｜分批損益合計 -500 元（-0.2%）") == "X 目標 1 出場＋逾期"
    assert ex.relabel_exit_text("X 停利一＋停利二＋逾期") == "X 目標 1 出場＋目標 2 出場＋逾期"
    # 出場線名稱（不是目標腿）不受影響
    assert ex.relabel_exit_text("X 停利一＋停利二＋觸及移動停利（出場線已移至目標 1）") == \
        "X 目標 1 出場＋目標 2 出場＋觸及移動停利（出場線已移至目標 1）"


def test_b1_new_titles_with_mark_are_kept():
    body = f"均價 108｜分批損益合計 +24,000 元（+8.0%）｜{ex.LABEL_MARK}"
    assert ex.relabel_exit_text("X 停利一＋停利二＋停利三", body) == "X 停利一＋停利二＋停利三"
    assert ex.relabel_exit_text("X 目標 1 出場＋保本出場（出場線已移至成本價）", body) == \
        "X 目標 1 出場＋保本出場（出場線已移至成本價）"
    # 新版純停損、費後淨獲利補註仍照舊
    assert ex.relabel_exit_text("X 停損", f"均價 94｜分批損益合計 +9,000 元（+3.6%）｜{ex.LABEL_MARK}") == "X 停損（費後淨獲利）"


def test_b1_settlement_event_body_carries_mark(monkeypatch):
    """實際跑正式結算：寫入的結果事件內文帶標記，標題依成本判定。"""
    from state_store import store
    import data_fetcher, risk_manager
    sig = {"id": "t1", "ticker": "2330.TW", "code": "2330", "name": "測試", "direction": "buy",
           "stop_loss": 95.0, "tp1": 110.0, "tp2": 120.0, "tp3": 130.0, "entry_price": 100.0, "current_price": 100.0,
           "suggested_shares": 3000, "generated_at": "2026-10-01T08:30:00+00:00", "raw_json": "{}"}
    bars = {"dates": ["2026-10-01", "2026-10-02", "2026-10-05"], "opens": [100, 100, 112],
            "highs": [101, 101, 135], "lows": [99, 98, 111], "closes": [100, 100, 134]}
    ev = []
    monkeypatch.setattr(store, "get_pending_signals", lambda *a, **k: [sig])
    monkeypatch.setattr(store, "update_signal_result", lambda *a, **k: True)     # 回 True＝本實例寫入成功
    monkeypatch.setattr(store, "add_event", lambda *a, **k: ev.append(a))
    monkeypatch.setattr(risk_manager, "record_signal_loss", lambda *a, **k: None)
    monkeypatch.setattr(data_fetcher, "fetch_ohlcv", lambda t, tf: bars)
    for name in ("send_alert", "send_message", "push_signal_result", "send_signal_result"):
        monkeypatch.setattr(scanner_mod, name, lambda *a, **k: None, raising=False)
    eng = TWScanEngine()
    monkeypatch.setattr(eng, "_call_with_timeout", lambda sec, fn, *a: fn(*a))
    eng._resolve_pending_signals()
    res = [a for a in ev if a[0] == "result"]
    assert res, ev
    kind, title, body = res[0][:3]
    assert ex.LABEL_MARK in body and "停利一＋停利二＋停利三" in title
    assert ex.relabel_exit_text(title, body) == title


def test_b2_closed_card_result_label_is_neutral():
    m = re.search(r"^  const res=\{[^}]*\}\[p\.result\];", SRC, re.M)
    assert m, "posCard 結果標籤"
    assert "停利" not in m.group(0) and "達目標 1" in m.group(0)
    card = re.search(r"^function posCard\(p,closed\)\{.*?^\}", SRC, re.S | re.M).group(0)
    assert "'fine'" not in card          # 結果標籤不再依代碼用綠色
    learn = re.search(r"const EX=\{[^}]*\}", SRC).group(0)
    assert "停利" not in learn
