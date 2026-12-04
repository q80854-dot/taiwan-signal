"""2026-12-04：持倉出場線與正式結算同一套規則（backtester.simulate_staged_exit）。

- 未達 TP1：出場線＝原始停損，名稱「停損」，不給上移提示。
- 達 TP1：出場線＝成本價，名稱「保本」，提示「出場線移至保本」。
- 達 TP2：出場線＝TP1 價，名稱「移動停利」，提示「啟動移動停利」。
- 高於成本的出場線不得再稱「停損」；距離與觸及判定以目前出場線為準。
"""
import app as app_module


def _patch(monkeypatch, last, hi, lo):
    data = {"current_price": last, "dates": ["2026-10-02", "2026-10-03"],
            "closes": [last, last], "highs": [hi, last], "lows": [lo, last]}
    monkeypatch.setattr(app_module, "_bars_since", lambda ticker, gen: (data, [0, 1]))


def _row(direction, entry, sl, tp1, tp2, result="pending"):
    return {"id": 1, "ticker": "X.TW", "code": "0001", "name": "測試", "direction": direction,
            "entry_price": entry, "stop_loss": sl, "tp1": tp1, "tp2": tp2, "tp3": None,
            "generated_at": "2026-10-01", "result": result, "status": "active"}


def test_long_before_tp1_is_stop_loss(monkeypatch):
    _patch(monkeypatch, last=103, hi=104, lo=99)             # 最高 104 未達 TP1 110
    out = app_module._position_view(_row("buy", 100, 95, 110, 115))
    assert out["exit_kind"] == "停損" and out["exit_line"] == 95
    assert "stop_suggest" not in out
    assert out["cushion_pct"] == round((103 - 95) / 103 * 100, 2)


def test_long_after_tp1_is_breakeven(monkeypatch):
    _patch(monkeypatch, last=104, hi=111, lo=99)             # 曾達 TP1 110 → 出場線移到成本 100
    out = app_module._position_view(_row("buy", 100, 95, 110, 115))
    assert out["exit_kind"] == "保本" and out["exit_line"] == 100
    assert out["stop_suggest"] == 100 and out["stop_suggest_label"] == "出場線移至保本"
    assert "停損" not in out["stop_suggest_why"]
    assert out["cushion_pct"] == round((104 - 100) / 104 * 100, 2)
    assert out["breached"] is False


def test_long_after_tp2_is_trailing_take_profit(monkeypatch):
    _patch(monkeypatch, last=112, hi=116, lo=99)             # 曾達 TP2 115 → 移動停利至 TP1 110
    out = app_module._position_view(_row("buy", 100, 95, 110, 115))
    assert out["exit_kind"] == "移動停利" and out["exit_line"] == 110
    assert out["stop_suggest_label"] == "啟動移動停利"
    assert "停損" not in out["stop_suggest_why"]


def test_long_breakeven_line_touched_is_breached(monkeypatch):
    _patch(monkeypatch, last=99.5, hi=111, lo=99)            # 達 TP1 後跌回成本以下 → 觸及保本線
    out = app_module._position_view(_row("buy", 100, 95, 110, 115))
    assert out["exit_kind"] == "保本" and out["breached"] is True
    assert out["breach_pct"] == round((100 - 99.5) / 100 * 100, 2)


def test_short_after_tp1_is_breakeven(monkeypatch):
    _patch(monkeypatch, last=96, hi=101, lo=89)              # 空單：最低 89 ≤ TP1 90 → 成本 100
    out = app_module._position_view(_row("sell", 100, 105, 90, 85))
    assert out["exit_kind"] == "保本" and out["exit_line"] == 100
    assert out["cushion_pct"] == round((100 - 96) / 96 * 100, 2)


def test_short_after_tp2_is_trailing_take_profit(monkeypatch):
    _patch(monkeypatch, last=88, hi=101, lo=84)              # 空單：最低 84 ≤ TP2 85 → 移動停利至 TP1 90
    out = app_module._position_view(_row("sell", 100, 105, 90, 85))
    assert out["exit_kind"] == "移動停利" and out["exit_line"] == 90


def test_closed_signal_keeps_original_stop(monkeypatch):
    _patch(monkeypatch, last=112, hi=116, lo=99)
    out = app_module._position_view(_row("buy", 100, 95, 110, 115, result="tp2"))
    assert out["exit_kind"] == "停損" and "stop_suggest" not in out


def test_dashboard_has_no_stop_loss_wording_for_profit_lines():
    import os
    p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "templates", "dashboard.html")
    s = open(p, encoding="utf-8").read()
    i = s.index("<p><b>2026-12-04（出場線用語與結算規則一致）</b></p>")
    j = s.index("<p><b>2026-12-02（停損／停利標示更正）</b></p>")
    k = s.index("</p>", s.index("賺錢的出場不再寫成「停損」", j))
    s = s[:i] + s[k:]                                          # 更新紀錄是歷史敘述，可以引用舊字樣
    for bad in ("可上移停損", "停損建議上移", "移動停損", "停損上移保護獲利", "保本停損"):
        assert bad not in s, bad
    assert "stop_suggest_label" in s and "exit_kind" in s


def test_exit_leg_names_use_take_profit_wording():
    import execution as ex
    legs = lambda *st: [{"stage": x} for x in st]
    assert ex.leg_labels(legs("tp1", "stop")) == "停利一＋保本出場（出場線已移至成本價）"
    assert ex.leg_labels(legs("tp1", "tp2", "stop")) == "停利一＋停利二＋觸及移動停利（出場線已移至目標 1）"
    assert ex.leg_labels(legs("stop")) == "停損"                         # 沒碰到目標才叫停損


def test_relabel_records_written_dec02_to_dec04():
    import execution as ex
    assert (ex.relabel_exit_text("X 停利一＋觸及保本停損（停損已移至成本價）（觸發 100，實際成交 95）")
            == "X 停利一＋保本出場（出場線已移至成本價）（觸發 100，實際成交 95）")
    assert (ex.relabel_exit_text("X 停利一＋停利二＋觸及移動停損（停損已移至目標 1）（成交 106）")
            == "X 停利一＋停利二＋觸及移動停利（出場線已移至目標 1）（成交 106）")


def test_breached_status_names_current_exit_line():
    import os
    p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "templates", "dashboard.html")
    s = open(p, encoding="utf-8").read()
    assert "p.breached?['⚠ 已觸及'+(p.exit_kind||'停損')+'線待確認','alert']" in s
