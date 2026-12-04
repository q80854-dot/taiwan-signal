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
    m = re.search(r"^  const res=.*\[p\.result\];", SRC, re.M)
    assert m, "posCard 結果標籤"
    assert "停利" not in m.group(0) and "達目標 1" in m.group(0)
    card = re.search(r"^function posCard\(p,closed\)\{.*?^\}", SRC, re.S | re.M).group(0)
    assert "'fine'" not in card          # 結果標籤不再依代碼用綠色
    learn = re.search(r"const EX=\{[^}]*\}", SRC).group(0)
    assert "停利" not in learn


# ── 2026-12-04 第二次獨立覆核（108f189）2 項阻擋 ──

def _pnl(e, x, d, sh, days_held=0):
    return (x - e) * sh if d == "buy" else (e - x) * sh


def test_r2_trailing_leg_gap_fill_at_loss_not_called_take_profit():
    """#1：達目標 2 後出場線移到目標 1，隔日跳空開在成本下方成交 → 那一批是虧損，不得叫「移動停利」。"""
    bars = [{"bar_date": "2026-10-01", "open": 100, "high": 100.5, "low": 99.8, "close": 100},
            {"bar_date": "2026-10-02", "open": 100, "high": 103.5, "low": 99.5, "close": 103},
            {"bar_date": "2026-10-05", "open": 98, "high": 98.5, "low": 97, "close": 98}]
    sim = ex.simulate_staged_exit(bars, 100, 95, 101, 103, 110, "buy", 3000, "2026-09-30", _pnl)
    assert [l["stage"] for l in sim["legs"]] == ["tp1", "tp2", "stop"] and sim["legs"][-1]["price"] == 98
    lab = ex.leg_labels(sim["legs"], entry=100, sl=95, tp1=101, direction="buy")
    assert "移動停利" not in lab and "觸及出場線（已移至目標 1）（觸發 101，實際成交 98）" in lab
    # 做空鏡像：成本 100、目標 99／97，隔日開 102
    legs = [{"stage": "tp1", "price": 99}, {"stage": "tp2", "price": 97}, {"stage": "stop", "price": 102}]
    lab = ex.leg_labels(legs, entry=100, sl=105, tp1=99, direction="sell")
    assert "移動停利" not in lab and lab.endswith("觸及出場線（已移至目標 1）（觸發 99，實際成交 102）")
    # 成交仍在有利一側 → 照舊叫移動停利
    legs = [{"stage": "tp1", "price": 99}, {"stage": "tp2", "price": 97}, {"stage": "stop", "price": 99.5}]
    assert "觸及移動停利" in ex.leg_labels(legs, entry=100, sl=105, tp1=99, direction="sell")


def test_r2_breakeven_leg_gap_fill_at_loss_not_called_breakeven():
    """#5（同類）：保本線跳空、成交在成本不利一側 → 不叫「保本」；剛好成本價成交 → 保本。"""
    legs = [{"stage": "tp1", "price": 106}, {"stage": "stop", "price": 95}]
    assert ex.leg_labels(legs, entry=100, sl=95, tp1=106, direction="buy") == \
        "停利一＋觸及出場線（已移至成本價）（觸發 100，實際成交 95）"
    legs = [{"stage": "tp1", "price": 94}, {"stage": "stop", "price": 103}]
    assert ex.leg_labels(legs, entry=100, sl=105, tp1=94, direction="sell") == \
        "停利一＋觸及出場線（已移至成本價）（觸發 100，實際成交 103）"
    legs = [{"stage": "tp1", "price": 106}, {"stage": "stop", "price": 100}]
    assert ex.leg_labels(legs, entry=100, sl=95, tp1=106, direction="buy") == "停利一＋保本出場（出場線已移至成本價）（成交 100）"


def test_r2_closed_card_sl_with_net_profit_not_plain_stop():
    """#2：結案卡結果是 sl 但整筆費後淨獲利 → 不能只寫「停損出場」，與交易歷史頁 x8ResL 同口徑。"""
    m = re.search(r"^  const res=.*\[p\.result\];", SRC, re.M).group(0)
    assert "p.result==='sl'&&p.pnl_pct!=null&&+p.pnl_pct>0?'停損觸發出場（費後淨獲利）'" in m
    assert "停利多半只到" not in SRC


def test_r2_old_breakeven_text_with_gap_fill_is_neutral():
    """#5（同類，舊紀錄）：保本線觸發價＝成本；觸發≠成交一定是更差價位成交（虧損）→ 不叫保本。帶標記的新紀錄同樣處理。"""
    assert ex.relabel_exit_text("X 停利一＋觸及保本停損（停損已移至成本價）（觸發 100，實際成交 95）") == \
        "X 目標 1 出場＋觸及出場線（已移至成本價）（觸發 100，實際成交 95）"
    body = f"均價 101｜分批損益合計 +1,000 元（+0.3%）｜{ex.LABEL_MARK}"
    assert "保本" not in ex.relabel_exit_text("X 停利一＋保本出場（出場線已移至成本價）（觸發 100，實際成交 95）", body)
    assert ex.relabel_exit_text("X 停利一＋觸及保本停損（停損已移至成本價）（成交 100）") == \
        "X 目標 1 出場＋保本出場（出場線已移至成本價）（成交 100）"


# ── 2026-12-04 第 3 輪獨立覆核（5a54989）：跳空進場到原停損另一側後在停損價成交＝獲利，不得叫停損 ──

def test_r3_long_limit_down_entry_then_stop_fill_is_not_stop_loss():
    """做多：訊號收盤 105、停損 100；隔日跌停鎖死 94.5 進場（成本低於停損），之後在 100 成交＝獲利。"""
    lab = ex.leg_labels([{"stage": "stop", "price": 100}], entry=94.5, sl=100, tp1=110, direction="buy")
    assert "停損" not in lab and lab == "觸及出場線（成交於成本有利一側）（成交 100）"
    # 成交剛好在成本價 → 中性，不叫停損
    assert ex.leg_labels([{"stage": "stop", "price": 94.5}], entry=94.5, sl=100, direction="buy") ==         "觸及出場線（成交於成本價）（觸發 100，實際成交 94.5）"
    assert ex.stop_line_kind(100, 94.5, "buy") == "出場線"
    assert ex.stop_line_kind(95, 100, "buy") == "停損" and ex.stop_line_kind(100, 100, "buy") == "保本"
    assert ex.stop_line_kind(95, None, "buy") == "停損"                       # 資料不足 → 維持停損


def test_r3_short_mirror_and_normal_stop_unchanged():
    legs = [{"stage": "stop", "price": 110}]
    lab = ex.leg_labels(legs, entry=115.5, sl=110, tp1=100, direction="sell")
    assert "停損" not in lab and lab.startswith("觸及出場線（成交於成本有利一側）")
    assert ex.stop_line_kind(110, 115.5, "sell") == "出場線"
    # 一般情況（停損在成本不利側、虧損成交）仍叫停損
    assert ex.leg_labels([{"stage": "stop", "price": 95}], entry=100, sl=95, direction="buy") == "停損（成交 95）"
    assert ex.leg_labels([{"stage": "stop", "price": 106}], entry=100, sl=105, direction="sell") == \
        "停損（觸發 105，實際成交 106）"


def test_r3_position_view_kind_for_stop_on_favorable_side(monkeypatch):
    """持倉頁：原停損線在成本有利一側 → exit_kind／breach_kind 為「出場線」，不叫停損。"""
    import app as app_module
    rows = [("2026-10-01", 105, 105, 105, 105), ("2026-10-02", 94.5, 94.5, 94.5, 94.5),
            ("2026-10-05", 101, 103, 100.5, 102)]
    data = {"dates": [b[0] for b in rows], "opens": [b[1] for b in rows], "highs": [b[2] for b in rows],
            "lows": [b[3] for b in rows], "closes": [b[4] for b in rows], "current_price": 102, "last_bar_final": 1}
    monkeypatch.setattr(app_module, "_bars_since", lambda ticker, gen: (data, list(range(1, len(rows)))))
    row = {"id": 1, "ticker": "X.TW", "code": "0001", "name": "測試", "direction": "buy", "entry_price": 105,
           "current_price": 105, "stop_loss": 100, "tp1": 110, "tp2": 115, "tp3": 120, "suggested_shares": 3000,
           "expire_days": 60, "generated_at": "2026-10-01T08:30:00+00:00", "result": "pending", "status": "active"}
    out = app_module._position_view(row)
    assert out.get("entry") == 94.5, out.get("entry")
    assert out["exit_kind"] == "出場線" and out["exit_line"] == 100


def test_r3_shadow_recent_table_neutral():
    assert "tp1:'停利1'" not in SRC and "停損觸發（淨獲利）" in SRC
