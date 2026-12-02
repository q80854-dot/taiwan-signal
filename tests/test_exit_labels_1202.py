"""2026-12-02 使用者：「報酬賺 1.2% 卻寫停損，應該是停利吧？」——分批出場「目標之後的停損段」
是保本／移動停利，不是停損出場。"""
import execution as ex


def _legs(*stages):
    return [{"stage": s} for s in stages]


def test_leg_labels_after_targets_are_not_stop_loss():
    assert ex.leg_labels(_legs("stop")) == "停損"
    assert ex.leg_labels(_legs("tp1", "stop")) == "停利一＋保本出場（停在成本價）"
    assert ex.leg_labels(_legs("tp1", "tp2", "stop")) == "停利一＋停利二＋移動停利（停在目標 1）"
    assert ex.leg_labels(_legs("tp1", "tp2", "tp3")) == "停利一＋停利二＋停利三"
    assert ex.leg_labels(_legs("tp1", "expired")) == "停利一＋逾期"


def test_state_machine_tp1_then_breakeven_stop_is_profit_and_labelled_correctly():
    pnl = lambda e, x, d, sh, days_held=0: (x - e) * sh if d == "buy" else (e - x) * sh
    bars = [{"bar_date": "2026-12-01", "open": 100, "high": 106.5, "low": 99.5, "close": 105},   # 達目標 1（106）
            {"bar_date": "2026-12-02", "open": 103, "high": 103, "low": 99, "close": 99.5}]     # 回落觸及保本（100）
    sim = ex.simulate_staged_exit(bars, 100, 95, 106, 112, 120, "buy", 3000, "2026-11-28", pnl)
    assert sim["result"] == "tp1" and sim["pnl"] > 0
    assert ex.leg_labels(sim["legs"]) == "停利一＋保本出場（停在成本價）"


def test_old_event_text_relabelled_for_display():
    assert ex.relabel_exit_text("台積電（2330）停利一＋停損") == "台積電（2330）停利一＋保本出場（停在成本價）"
    assert ex.relabel_exit_text("X 停利一＋停利二＋停損") == "X 停利一＋停利二＋移動停利（停在目標 1）"
    assert ex.relabel_exit_text("X 停損") == "X 停損"                       # 原始停損維持
    assert ex.relabel_exit_text(None) is None


def test_scanner_and_frontend_use_correct_labels():
    import os
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sc = open(os.path.join(root, "scanner.py"), encoding="utf-8").read()
    assert '"stop": "停損"' not in sc and "_ex.leg_labels(sim[\"legs\"])" in sc
    html = open(os.path.join(root, "templates", "dashboard.html"), encoding="utf-8").read()
    assert "停損價出場（淨獲利）" in html and "x8ResL(r.result,r.pnl_pct)" in html
