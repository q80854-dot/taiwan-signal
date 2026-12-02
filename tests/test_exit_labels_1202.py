"""2026-12-02 使用者：「報酬賺 1.2% 卻寫停損，應該是停利吧？」——分批出場「目標之後的停損段」
是保本／移動停利，不是停損出場。"""
import execution as ex


def _legs(*stages):
    return [{"stage": s} for s in stages]


def test_leg_labels_after_targets_are_not_stop_loss():
    assert ex.leg_labels(_legs("stop")) == "停損"
    assert ex.leg_labels(_legs("tp1", "stop")) == "停利一＋觸及保本停損（停損已移至成本價）"
    assert ex.leg_labels(_legs("tp1", "tp2", "stop")) == "停利一＋停利二＋觸及移動停損（停損已移至目標 1）"
    assert ex.leg_labels(_legs("tp1", "tp2", "tp3")) == "停利一＋停利二＋停利三"
    assert ex.leg_labels(_legs("tp1", "expired")) == "停利一＋逾期"


def test_trigger_and_fill_written_separately():
    """跳空時觸發價≠成交價：不可把觸發價當成交價（Codex 第 3 輪重現：保本線 100、隔日開 95）。"""
    legs = [{"stage": "tp1", "price": 106}, {"stage": "stop", "price": 95}]
    assert ex.leg_labels(legs, entry=100, sl=95, tp1=106) == "停利一＋觸及保本停損（停損已移至成本價）（觸發 100，實際成交 95）"
    legs = [{"stage": "tp1", "price": 106}, {"stage": "stop", "price": 100}]
    assert ex.leg_labels(legs, entry=100, sl=95, tp1=106).endswith("（成交 100）")
    legs = [{"stage": "tp1", "price": 106}, {"stage": "tp2", "price": 112}, {"stage": "stop", "price": 99}]
    assert ex.leg_labels(legs, entry=100, sl=95, tp1=106).endswith("觸及移動停損（停損已移至目標 1）（觸發 106，實際成交 99）")


def test_state_machine_tp1_then_breakeven_stop_is_profit_and_labelled_correctly():
    pnl = lambda e, x, d, sh, days_held=0: (x - e) * sh if d == "buy" else (e - x) * sh
    bars = [{"bar_date": "2026-12-01", "open": 100, "high": 106.5, "low": 99.5, "close": 105},   # 達目標 1（106）
            {"bar_date": "2026-12-02", "open": 103, "high": 103, "low": 99, "close": 99.5}]     # 回落觸及保本（100）
    sim = ex.simulate_staged_exit(bars, 100, 95, 106, 112, 120, "buy", 3000, "2026-11-28", pnl)
    assert sim["result"] == "tp1" and sim["pnl"] > 0
    assert ex.leg_labels(sim["legs"], entry=100, sl=95, tp1=106) == "停利一＋觸及保本停損（停損已移至成本價）（成交 100）"


def test_old_event_text_relabelled_for_display():
    assert ex.relabel_exit_text("台積電（2330）停利一＋停損") == "台積電（2330）停利一＋觸及保本停損（停損已移至成本價）"
    assert ex.relabel_exit_text("X 停利一＋停利二＋停損") == "X 停利一＋停利二＋觸及移動停損（停損已移至目標 1）"
    assert ex.relabel_exit_text("X 停損", "均價 95｜分批損益合計 -9,000 元（-3.0%）") == "X 停損"          # 原始停損、虧損維持
    assert ex.relabel_exit_text("X 停損", "均價 94｜分批損益合計 +9,000 元（+3.6%）") == "X 停損（費後淨獲利）"  # 一價鎖死後獲利
    assert ex.relabel_exit_text(None) is None


def test_scanner_and_frontend_use_correct_labels():
    import os
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sc = open(os.path.join(root, "scanner.py"), encoding="utf-8").read()
    assert '"stop": "停損"' not in sc and '_ex.leg_labels(sim["legs"], entry=entry, sl=sl' in sc
    assert 'if result == "sl" and pnl > 0:' in sc and '"🔴" if pnl < 0' in sc
    html = open(os.path.join(root, "templates", "dashboard.html"), encoding="utf-8").read()
    assert "停損價出場（淨獲利）" in html and "x8ResL(r.result,r.pnl_pct)" in html


def test_radar_note_variable_in_scope_and_no_false_retry_promise():
    import os
    html = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "templates", "dashboard.html"),
                encoding="utf-8").read()
    i = html.index("function f7Side(){")
    body = html[i:html.index("\n}\n", i)]
    assert "vNote='100 − 本益比近一年百分位'" in body and "估值＝${v5E(vNote)}" in body and "pp.pctile!=null?'100 − 本益比近一年百分位':'本益比門檻分" in body
    assert "${pp." not in body.split("box.innerHTML=")[1]                  # 注解不可再讀區塊內的 pp（ReferenceError）
    assert "系統會自動重試" not in html
