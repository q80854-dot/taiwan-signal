"""2026-12-04：持倉出場線與正式結算同一套輸入與規則（使用者：「該停損就是停損，停利就是停利」）。

- 出場線名稱：未達目標 1＝停損；達目標 1＝保本（成本價）；達目標 2＝移動停利（目標 1 價，位於成本有利一側）；
  跳空進場使目標 1 落在成本不利一側時只稱「出場線」。
- 持倉狀態由 scanner._settlement_inputs（K 棒、還原比例、進場價＝訊號日後第一根開盤）＋ execution.StagedPosition
  逐棒產生，與結算一致（Codex 網站出場線 r1 阻擋 1、2 的反例逐一列為測試）。
"""
import os

import app as app_module
import execution as ex

GEN = "2026-10-01T08:30:00Z"           # 臺北 16:30 盤後訊號 → 訊號日 2026-10-01


def _patch(monkeypatch, bars, sig_close=100.0, final=1):
    """bars：[(日期, 開, 高, 低, 收)]，訊號日 10-01 的收盤 sig_close 放在最前面。
    比照 fetch_ohlcv 的資料契約：current_price＝最後一根的收盤；final＝末棒是否已收盤（last_bar_final）。"""
    rows = [("2026-10-01", sig_close, sig_close, sig_close, sig_close)] + list(bars)
    data = {"dates": [b[0] for b in rows], "opens": [b[1] for b in rows], "highs": [b[2] for b in rows],
            "lows": [b[3] for b in rows], "closes": [b[4] for b in rows],
            "current_price": rows[-1][4], "last_bar_final": final}
    monkeypatch.setattr(app_module, "_bars_since", lambda ticker, gen: (data, list(range(1, len(rows)))))


def _row(direction="buy", entry=100, sl=95, tp1=106, tp2=108, tp3=110, shares=3000, result="pending",
         expire_days=60):
    return {"id": 1, "ticker": "X.TW", "code": "0001", "name": "測試", "direction": direction,
            "entry_price": entry, "current_price": entry, "stop_loss": sl,
            "tp1": tp1, "tp2": tp2, "tp3": tp3, "suggested_shares": shares, "expire_days": expire_days,
            "generated_at": GEN, "result": result, "status": "active"}


# ── 基本三段 ──────────────────────────────────────────────
def test_long_before_tp1_is_stop_loss(monkeypatch):
    _patch(monkeypatch, [("2026-10-02", 100, 104, 99, 103)])
    out = app_module._position_view(_row())
    assert out["exit_kind"] == "停損" and out["exit_line"] == 95
    assert "stop_suggest" not in out
    assert out["cushion_pct"] == round((103 - 95) / 103 * 100, 2)


def test_long_after_tp1_is_breakeven_at_actual_entry(monkeypatch):
    # Codex r1 #1 第 1 例：實際進場＝第一根開盤 103，保本線應為 103（不是資料庫的 100）
    _patch(monkeypatch, [("2026-10-02", 103, 107, 102, 104)])
    out = app_module._position_view(_row())
    assert out["entry"] == 103 and out["entry_signal"] == 100
    assert out["exit_kind"] == "保本" and out["exit_line"] == 103
    assert out["cushion_pct"] == round((104 - 103) / 104 * 100, 2)
    assert out["stop_suggest_label"] == "出場線移至保本" and "停損" not in out["stop_suggest_why"]


def test_long_after_tp2_is_trailing_take_profit(monkeypatch):
    _patch(monkeypatch, [("2026-10-02", 100, 107, 99, 106.5), ("2026-10-03", 106.5, 108.5, 106.2, 107)])
    out = app_module._position_view(_row())
    assert out["exit_kind"] == "移動停利" and out["exit_line"] == 106
    assert out["stop_suggest_label"] == "啟動移動停利" and "停損" not in out["stop_suggest_why"]


# ── 還原價（Codex r1 #1 第 2、3 例）──────────────────────────
def test_adjusted_prices_rescaled_before_target_check(monkeypatch):
    # Yahoo 訊號日收盤 90、記錄 100 → 比例 0.9；90/96.3/89.1/93.6 換算後 100/107/99/104 → 達目標 1
    _patch(monkeypatch, [("2026-10-02", 90, 96.3, 89.1, 93.6)], sig_close=90.0)
    out = app_module._position_view(_row())
    assert out["price_scale"] == 0.9
    assert out["exit_kind"] == "保本" and out["exit_line"] == 100
    assert out["breached"] is False


def test_short_adjusted_prices_not_misread_as_tp2(monkeypatch):
    # 空單，停損 105、目標 90／85／80；比例 0.9；90/91.8/84.6/90 換算後 100/102/94/100 → 未達目標 1
    _patch(monkeypatch, [("2026-10-02", 90, 91.8, 84.6, 90)], sig_close=90.0)
    out = app_module._position_view(_row("sell", 100, 105, 90, 85, 80))
    assert out["exit_kind"] == "停損" and out["exit_line"] == 105
    assert out["breached"] is False


def test_short_after_tp1_is_breakeven(monkeypatch):
    _patch(monkeypatch, [("2026-10-02", 100, 101, 89, 96)])
    out = app_module._position_view(_row("sell", 100, 105, 90, 85, 80))
    assert out["exit_kind"] == "保本" and out["exit_line"] == 100
    assert out["cushion_pct"] == round((100 - 96) / 96 * 100, 2)
    assert "上移" not in out["stop_suggest_why"]                    # 空單是往下移，不可寫「上移」


# ── 逐棒順序（Codex r1 #2）─────────────────────────────────
def test_stop_first_on_same_bar_means_exited(monkeypatch):
    _patch(monkeypatch, [("2026-10-02", 100, 109, 94, 109)])     # 同棒先判原始停損 → 全數出場
    out = app_module._position_view(_row())
    assert out.get("exited") is True and "exit_line" not in out
    assert "停損" in out["exit_note"] and "待盤後結算寫回" in out["exit_note"]


def test_line_moved_on_last_bar_applies_next_day(monkeypatch):
    _patch(monkeypatch, [("2026-10-02", 100, 107, 99, 99.5)])    # 達目標 1 當棒收在成本下
    out = app_module._position_view(_row())
    assert out["exit_kind"] == "保本" and out["breached"] is False and out["line_next_day"] is True


def test_gap_through_breakeven_next_bar_is_exited(monkeypatch):
    _patch(monkeypatch, [("2026-10-02", 100, 107, 99, 104), ("2026-10-03", 98, 105, 97, 104)])
    out = app_module._position_view(_row())
    # 第二次獨立覆核 #5：保本線跳空、成交 98 在成本 100 下方＝虧損 → 不叫保本
    assert out.get("exited") is True and "觸及出場線（已移至成本價）" in out["exit_note"] and "保本" not in out["exit_note"]         and "98" in out["exit_note"]


def test_expiry_cuts_off_later_bars(monkeypatch):
    _patch(monkeypatch, [("2026-10-02", 100, 102, 99, 102), ("2026-10-03", 102, 102, 100, 101),
                         ("2026-10-04", 101, 109, 101, 109)])
    out = app_module._position_view(_row(expire_days=2))
    assert out.get("exited") is True and "exit_line" not in out


def test_all_three_targets_hit_is_exited(monkeypatch):
    _patch(monkeypatch, [("2026-10-02", 100, 110, 99, 109)])
    out = app_module._position_view(_row())
    assert out.get("exited") is True and "停利三" in out["exit_note"]


def test_odd_lot_legs_with_zero_shares_do_not_move_line(monkeypatch):
    _patch(monkeypatch, [("2026-10-02", 100, 107, 99, 104)])
    out = app_module._position_view(_row(shares=2))              # 前兩批 0 股 → 目標 1、2 不成交、線不動
    assert out["exit_kind"] == "停損" and out["exit_line"] == 95


def test_live_quote_beyond_line_is_breached(monkeypatch):
    # 10-02 達目標 1（保本線自 10-03 起適用）；10-03 盤中末棒（未收盤）最低 99.5 穿保本線 → 待盤後確認，不當成已出場
    _patch(monkeypatch, [("2026-10-02", 100, 107, 101, 104), ("2026-10-03", 104, 105, 99.5, 101)], final=0)
    out = app_module._position_view(_row())
    assert out["exit_kind"] == "保本" and out["breached"] is True and out["provisional"] is True
    assert not out.get("exited") and out["breach_line"] == 100 and out["breach_kind"] == "保本"
    assert out["breach_pct"] == round((100 - 99.5) / 100 * 100, 2)


def test_live_quote_on_line_move_day_is_not_breached(monkeypatch):
    _patch(monkeypatch, [("2026-10-02", 100, 107, 101, 99.6)])   # 線當棒才移動（收盤 99.6 在新線下）→ 次日適用
    out = app_module._position_view(_row())
    assert out["breached"] is False and out["line_next_day"] is True


# ── 跳空進場：目標 1 在成本不利一側（Codex r1 #3）─────────────
def test_gap_entry_above_tp1_is_not_called_take_profit(monkeypatch):
    _patch(monkeypatch, [("2026-10-02", 107, 109, 106.5, 109)])
    out = app_module._position_view(_row())
    assert out["entry"] == 107 and out["exit_kind"] == "出場線" and out["exit_line"] == 106
    assert "鎖定獲利" not in out["stop_suggest_why"]


def test_leg_labels_unfavourable_tp1_line():
    legs = [{"stage": "tp1", "price": 106}, {"stage": "tp2", "price": 108}, {"stage": "stop", "price": 106}]
    assert "觸及出場線（已移至目標 1）" in ex.leg_labels(legs, entry=107, sl=95, tp1=106, direction="buy")
    assert "觸及移動停利（出場線已移至目標 1）" in ex.leg_labels(legs, entry=100, sl=95, tp1=106, direction="buy")
    assert "觸及出場線" in ex.leg_labels(legs, entry=104, sl=110, tp1=106, direction="sell")


def test_exit_leg_names_use_take_profit_wording():
    legs = lambda *st: [{"stage": x} for x in st]
    assert ex.leg_labels(legs("tp1", "stop")) == "目標 1 出場＋保本出場（出場線已移至成本價）"     # r3 #4：無成本資料不推定停利
    lp = lambda *st: [{"stage": x, "price": {"tp1": 106, "tp2": 108}.get(x)} for x in st]
    assert ex.leg_labels(lp("tp1", "tp2", "stop"), entry=100, tp1=106, direction="buy") == "停利一＋停利二＋觸及移動停利（出場線已移至目標 1）"
    assert ex.leg_labels(lp("tp1", "stop"), entry=100, direction="buy") == "停利一＋保本出場（出場線已移至成本價）"
    assert ex.leg_labels(legs("tp1", "tp2", "stop")) == "目標 1 出場＋目標 2 出場＋觸及出場線（已移至目標 1）"   # 無成本資料 → 中性
    assert ex.leg_labels(legs("stop")) == "停損"


def test_closed_signal_has_no_current_exit_line(monkeypatch):
    _patch(monkeypatch, [("2026-10-02", 100, 109, 99, 109)])
    out = app_module._position_view(_row(result="tp2"))
    assert "exit_line" not in out and "stop_suggest" not in out and not out.get("exited")


# ── 舊紀錄改名 ─────────────────────────────────────────────
def test_relabel_records_written_dec02_to_dec04():
    assert (ex.relabel_exit_text("X 停利一＋觸及保本停損（停損已移至成本價）（觸發 100，實際成交 95）")
            == "X 目標 1 出場＋觸及出場線（已移至成本價）（觸發 100，實際成交 95）")   # r3 #4：目標腿中性；第二次獨立覆核 #5：保本線跳空成交＝虧損，不叫保本
    assert (ex.relabel_exit_text("X 停利一＋停利二＋觸及移動停損（停損已移至目標 1）（成交 106）")
            == "X 目標 1 出場＋目標 2 出場＋觸及出場線（已移至目標 1）（成交 106）")      # r2 #5、r3 #4：舊紀錄無成本價 → 中性名稱


def test_relabel_keeps_net_profit_note_for_renamed_titles():
    body = "均價 100｜分批損益合計 +1 元（+0.0%）"
    t = ex.relabel_exit_text("X 停利一＋觸及保本停損（停損已移至成本價）", body)
    assert t.startswith("X 目標 1 出場＋保本出場（出場線已移至成本價）") and "費後淨獲利" in t
    assert ex.relabel_exit_text(t, body) == t                       # 重複呼叫不重複補註


# ── 前端 ───────────────────────────────────────────────────
def _dash():
    p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "templates", "dashboard.html")
    return open(p, encoding="utf-8").read()


def test_dashboard_has_no_stop_loss_wording_for_profit_lines():
    s = _dash()
    i = s.index("<p><b>2026-12-04（出場線用語與結算規則一致）</b></p>")
    j = s.index("<p><b>2026-12-02（停損／停利標示更正）</b></p>")
    k = s.index("</p>", s.index("賺錢的出場不再寫成「停損」", j))
    s = s[:i] + s[k:]                                          # 更新紀錄是歷史敘述，可以引用舊字樣
    for bad in ("可上移停損", "停損建議上移", "移動停損", "停損上移保護獲利", "保本停損", "離停損距離",
                "(p.exit_kind||'停損')", "已觸停待確認", "從進場價往上推算"):
        assert bad not in s, bad


def test_dashboard_exit_name_fallback_and_states():
    s = _dash()
    assert "const exitNm=p=>p&&p.exit_line!=null?String(p.exit_kind||'出場').replace(/線$/,''):'停損';" in s   # 缺種類不叫停損、不出現「出場線線」
    assert "p.exited?" in s and "已出場待結算" in s
    assert "${closed||p.exited?'':`<div>離" in s                                        # 結案卡與已出場待結算都不顯示目前出場線
    assert "<td>${p.exited?'已出場待結算':(p.exit_line??p.stop)!=null?" in s            # 風控表（r2 #4）
    assert "<td>${p.exited?'已出場待結算':x9Px(p.exit_line??p.stop)" in s               # 總覽風險表（r2 #4）
    assert s.count("else if(p.line_next_day)") == 2                                    # 兩個提醒入口都先處理次日生效（r2 #3）
    assert "p.breached&&p.locked?['⚠ 一價鎖死，出場順延','alert']" in s


# ── Codex r2 反例 ───────────────────────────────────────────
def test_r2_1_last_is_in_settlement_units(monkeypatch):
    # 記錄收盤 100、訊號日還原收盤 90；K 棒 90/94.5/89.1/93.6 → 換算 100/105/99/104：未達目標 1，現價 104
    _patch(monkeypatch, [("2026-10-02", 90, 94.5, 89.1, 93.6)], sig_close=90.0)
    out = app_module._position_view(_row())
    assert out["last"] == 104 and out["last_quote"] == 93.6
    assert out["exit_kind"] == "停損" and out["cushion_pct"] == round((104 - 95) / 104 * 100, 2)
    assert out["pnl_now_pct"] == 4.0 and out["r_now"] == 0.8


def test_r2_2a_replay_runs_when_risk_is_zero(monkeypatch):
    _patch(monkeypatch, [("2026-10-02", 95, 100, 94, 99)])       # 實際進場 95＝原始停損 → risk 0，仍須重放
    out = app_module._position_view(_row())
    assert out.get("exited") is True and "error" not in out


def test_r2_2b_missing_quote_still_returns_daily_state(monkeypatch):
    _patch(monkeypatch, [("2026-10-02", 100, 101, 94, 99), ("2026-10-03", None, None, None, None)])
    out = app_module._position_view(_row())
    assert "error" not in out and out.get("exited") is True and out["last"] is None


def test_r2_2c_missing_quote_open_position_omits_distance(monkeypatch):
    _patch(monkeypatch, [("2026-10-02", 100, 104, 99, 103), ("2026-10-03", None, None, None, None)])
    out = app_module._position_view(_row())
    assert "error" not in out and out["exit_kind"] == "停損" and out["exit_line"] == 95
    assert "cushion_pct" not in out and "breached" not in out


def test_r2_3_locked_bar_beyond_line_is_locked_not_plain_breach(monkeypatch):
    # 10-02 達目標 1（保本 100）；10-03 一價鎖死跌停 94.5（前收 105 × 0.9）→ 確定無法成交、出場順延
    _patch(monkeypatch, [("2026-10-02", 100, 107, 99, 105), ("2026-10-03", 94.5, 94.5, 94.5, 94.5)])
    out = app_module._position_view(_row())
    assert not out.get("exited") and out["exit_kind"] == "保本"
    assert out["breached"] is True and out["locked"] is True


def test_r2_3_line_moved_on_quote_day_uses_line_at_open(monkeypatch):
    _patch(monkeypatch, [("2026-10-02", 100, 107, 99, 99.5)])
    out = app_module._position_view(_row())
    assert out["line_next_day"] is True and out["breached"] is False and out["exit_line"] == 100


def test_r2_3_no_bar_after_signal_no_live_breach(monkeypatch):
    _patch(monkeypatch, [], sig_close=94)                        # 訊號日當天、尚無可重放的 K 棒：不判即時穿越
    out = app_module._position_view(_row())
    assert out["exit_kind"] == "停損" and "breached" not in out


def test_r2_5_gap_entry_tp1_leg_is_not_take_profit(monkeypatch):
    legs = [{"stage": "tp1", "price": 106}, {"stage": "tp2", "price": 108}, {"stage": "stop", "price": 106}]
    assert ex.leg_labels(legs, entry=107, sl=95, tp1=106, direction="buy").startswith("目標 1 出場＋停利二＋觸及出場線")
    assert ex.leg_labels(legs, entry=100, sl=95, tp1=106, direction="buy").startswith("停利一＋停利二＋觸及移動停利")
    assert ex.tp_leg_name("tp1", 100, 100, "buy") == "目標 1 出場"                  # 等於成本不是停利
    _patch(monkeypatch, [("2026-10-02", 107, 107.5, 106.5, 107)])                 # 跳空 107 進場，只碰目標 1（106）
    out = app_module._position_view(_row())
    assert out["exit_kind"] == "保本" and "停利出場" not in out["stop_suggest_why"]
    assert "不是停利" in out["stop_suggest_why"]


# ── Codex r3 反例 ───────────────────────────────────────────
def test_r3_1_invalid_last_bar_does_not_inherit_lock(monkeypatch):
    # 10-02 達目標 1（保本 100）；10-03 一價鎖死 94.5；10-04 無效 K 棒（高價缺）收 97 → 不可宣稱 10-04 鎖死
    _patch(monkeypatch, [("2026-10-02", 100, 107, 99, 105), ("2026-10-03", 94.5, 94.5, 94.5, 94.5),
                         ("2026-10-04", 96, None, 96, 97)])
    out = app_module._position_view(_row())
    assert out["breached"] is True and out["breach_line"] == 100 and "locked" not in out


def test_r3_2_intraday_bar_does_not_conclude_expiry(monkeypatch):
    # 到期 2 天；10-03 盤中末棒暫收 101 → 不可先判「逾期出場」，以收盤為準
    _patch(monkeypatch, [("2026-10-02", 100, 102, 99, 102), ("2026-10-03", 102, 102, 100, 101)], final=0)
    out = app_module._position_view(_row(expire_days=2))
    assert not out.get("exited") and out["provisional"] is True and out["exit_kind"] == "停損"


def test_r3_2_intraday_limit_price_is_not_called_locked(monkeypatch):
    _patch(monkeypatch, [("2026-10-02", 100, 107, 99, 105), ("2026-10-03", 94.5, 94.5, 94.5, 94.5)], final=0)
    out = app_module._position_view(_row())
    assert out["breached"] is True and "locked" not in out and not out.get("exited")


def test_r3_2_old_bars_without_final_flag_are_provisional(monkeypatch):
    _patch(monkeypatch, [("2026-10-02", 100, 102, 99, 102), ("2026-10-03", 102, 102, 100, 101)], final=None)
    out = app_module._position_view(_row(expire_days=2))
    assert not out.get("exited") and out["provisional"] is True


def test_r3_3_missing_stop_loss_is_not_replayed(monkeypatch):
    _patch(monkeypatch, [("2026-10-02", 100, 101, 98, 99)])
    out = app_module._position_view(_row("sell", 100, None, 90, 85, 80))
    assert not out.get("exited") and "exit_line" not in out and "error" not in out


def test_r3_4_tp_leg_unknown_cost_is_neutral():
    assert ex.tp_leg_name("tp1", 106, None, "buy") == "目標 1 出場"
    assert ex.tp_leg_name("tp1", 106, 100, "buy") == "停利一"
    assert ex.tp_leg_name("tp1", 94, 100, "sell") == "停利一"
