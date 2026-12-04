"""2026-12-02 使用者：「報酬賺 1.2% 卻寫停損，應該是停利吧？」——分批出場「目標之後的停損段」
是保本／移動停利，不是停損出場。"""
import execution as ex


def _legs(*stages):
    return [{"stage": s} for s in stages]


def test_leg_labels_after_targets_are_not_stop_loss():
    assert ex.leg_labels(_legs("stop")) == "停損"
    # 12-04 r3：目標腿只有在確定位於成本有利一側時才叫停利；沒給成本與方向 → 中性「目標 N 出場」
    assert ex.leg_labels(_legs("tp1", "stop")) == "目標 1 出場＋保本出場（出場線已移至成本價）"
    # 12-04（Codex 網站出場線 r2 #5）：沒給成本與方向無法確認目標 1 線在成本哪一側 → 中性名稱
    assert ex.leg_labels(_legs("tp1", "tp2", "stop")) == "目標 1 出場＋目標 2 出場＋觸及出場線（已移至目標 1）"
    assert (ex.leg_labels([{"stage": "tp1", "price": 106}, {"stage": "tp2", "price": 112}, {"stage": "stop"}],
                          entry=100, tp1=106, direction="buy")
            == "停利一＋停利二＋觸及移動停利（出場線已移至目標 1）")
    assert ex.leg_labels([{"stage": s, "price": p} for s, p in (("tp1", 106), ("tp2", 108), ("tp3", 110))],
                         entry=100, direction="buy") == "停利一＋停利二＋停利三"
    assert ex.leg_labels([{"stage": "tp1", "price": 106}, {"stage": "expired"}], entry=100, direction="buy") == "停利一＋逾期"


def test_trigger_and_fill_written_separately():
    """跳空時觸發價≠成交價：不可把觸發價當成交價（Codex 第 3 輪重現：保本線 100、隔日開 95）。"""
    legs = [{"stage": "tp1", "price": 106}, {"stage": "stop", "price": 95}]
    assert ex.leg_labels(legs, entry=100, sl=95, tp1=106, direction="buy") == "停利一＋觸及出場線（已移至成本價）（觸發 100，實際成交 95）"   # 第二次獨立覆核 #5：成交在成本下方＝虧損，不叫保本
    legs = [{"stage": "tp1", "price": 106}, {"stage": "stop", "price": 100}]
    assert ex.leg_labels(legs, entry=100, sl=95, tp1=106, direction="buy").endswith("（成交 100）")
    # 第二次獨立覆核 #1：移動停利線跳空、成交 99 在成本 100 的不利一側（虧損）→ 不得叫移動停利
    legs = [{"stage": "tp1", "price": 106}, {"stage": "tp2", "price": 112}, {"stage": "stop", "price": 99}]
    assert ex.leg_labels(legs, entry=100, sl=95, tp1=106, direction="buy").endswith("觸及出場線（已移至目標 1）（觸發 106，實際成交 99）")
    legs = [{"stage": "tp1", "price": 106}, {"stage": "tp2", "price": 112}, {"stage": "stop", "price": 104}]
    assert ex.leg_labels(legs, entry=100, sl=95, tp1=106, direction="buy").endswith("觸及移動停利（出場線已移至目標 1）（觸發 106，實際成交 104）")


def test_state_machine_tp1_then_breakeven_stop_is_profit_and_labelled_correctly():
    pnl = lambda e, x, d, sh, days_held=0: (x - e) * sh if d == "buy" else (e - x) * sh
    bars = [{"bar_date": "2026-12-01", "open": 100, "high": 106.5, "low": 99.5, "close": 105},   # 達目標 1（106）
            {"bar_date": "2026-12-02", "open": 103, "high": 103, "low": 99, "close": 99.5}]     # 回落觸及保本（100）
    sim = ex.simulate_staged_exit(bars, 100, 95, 106, 112, 120, "buy", 3000, "2026-11-28", pnl)
    assert sim["result"] == "tp1" and sim["pnl"] > 0
    assert ex.leg_labels(sim["legs"], entry=100, sl=95, tp1=106, direction="buy") == "停利一＋保本出場（出場線已移至成本價）（成交 100）"


def test_old_event_text_relabelled_for_display():
    # 舊紀錄沒有各腿成交價與成本：目標腿無法確認在成本有利一側 → 中性（Codex 網站出場線 r3 #4）
    assert ex.relabel_exit_text("台積電（2330）停利一＋停損") == "台積電（2330）目標 1 出場＋保本出場（出場線已移至成本價）"
    assert ex.relabel_exit_text("X 停利一＋停利二＋停損") == "X 目標 1 出場＋目標 2 出場＋觸及出場線（已移至目標 1）"   # 舊紀錄無成本價 → 中性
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
    assert "停損觸發出場（費後淨獲利）" in html and "停損價出場（淨獲利）" not in html and "x8ResL(r.result,r.pnl_pct)" in html


def test_radar_note_variable_in_scope_and_no_false_retry_promise():
    import os
    html = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "templates", "dashboard.html"),
                encoding="utf-8").read()
    i = html.index("function f7Side(){")
    body = html[i:html.index("\n}\n", i)]
    assert "vNote='100 − 本益比近一年百分位'" in body and "估值＝${v5E(vNote)}" in body and "pp.pctile!=null?'100 − 本益比近一年百分位':'本益比門檻分" in body
    assert "${pp." not in body.split("box.innerHTML=")[1]                  # 注解不可再讀區塊內的 pp（ReferenceError）
    assert "系統會自動重試" not in html


def test_old_event_tiny_profit_uses_amount_not_rounded_pct():
    """+56 元但百分比四捨五入成 +0.0%：依金額判定為淨獲利（Codex 第 4 輪）。"""
    assert ex.relabel_exit_text("X 停損", "均價 99.80｜分批損益合計 +56 元（+0.0%）") == "X 停損（費後淨獲利）"
    assert ex.relabel_exit_text("X 停損", "均價 95｜分批損益合計 -1,234 元（-0.4%）") == "X 停損"


def test_settlement_persists_actual_exit_date():
    import json, uuid
    from state_store import store
    sid = "t-" + uuid.uuid4().hex[:8]
    with store._conn() as conn:
        conn.execute("INSERT INTO signals (id, ticker, direction, result, status, generated_at, raw_json) VALUES (?,?,?,?,?,?,?)",
                     (sid, "9999.TW", "buy", "pending", "active", "2026-12-01T00:25:00+00:00", json.dumps({"sl_atr": 1.5})))
    store.update_signal_result(sid, "sl", 103.0, 9000, 3.23, exit_date="2026-12-03")
    with store._conn() as conn:
        row = conn.execute("SELECT raw_json, status FROM signals WHERE id=?", (sid,)).fetchone()
    raw = json.loads(row["raw_json"])
    try:
        assert raw["exit_date"] == "2026-12-03" and raw["sl_atr"] == 1.5 and row["status"] == "closed"
    finally:
        with store._conn() as conn:                                     # 不留測試資料，避免影響其他測試
            conn.execute("DELETE FROM signals WHERE id=?", (sid,))


def test_learning_streak_uses_net_r():
    import learning
    rows = [{"result": "sl", "r_multiple": 0.6, "bar_date": "2026-12-01"},
            {"result": "sl", "r_multiple": -1.0, "bar_date": "2026-12-02"}]
    st = learning._stats(rows)
    assert st["max_consec_loss"] == 1                                    # 費後獲利的停損不算敗


def test_autopsy_uses_settlement_reference_date(monkeypatch):
    import app as A
    seen = {}
    monkeypatch.setattr(A, "_bars_since", lambda t, g: (seen.setdefault("gen", g), ({}, []))[1])
    A._autopsy_one({"ticker": "9999.TW", "direction": "buy", "entry_price": 110, "stop_loss": 103,
                    "generated_at": "2026-12-02T00:25:00+00:00", "raw_json": "{}", "pnl_pct": 3.23, "close_price": 103})
    assert seen["gen"] == "2026-12-01"                                   # 盤前訊號：當天即可進場，與結算同一起算日


def test_settlement_close_only_once():
    """兩個實例同時結算同一筆：只有第一個取得結案權（Codex 第 5 輪）。"""
    import json, uuid
    from state_store import store
    sid = "t-" + uuid.uuid4().hex[:8]
    with store._conn() as conn:
        conn.execute("INSERT INTO signals (id, ticker, direction, score, result, status, generated_at, raw_json) VALUES (?,?,?,?,?,?,?,?)",
                     (sid, "9999.TW", "buy", 70, "pending", "active", "2026-12-01T00:25:00+00:00", "{}"))
    try:
        assert store.update_signal_result(sid, "tp1", 106, 5000, 1.2, exit_date="2026-12-02") is True
        assert store.update_signal_result(sid, "sl", 95, -9000, -3.0, exit_date="2026-12-05") is False
        with store._conn() as conn:
            row = conn.execute("SELECT result, pnl_pct, raw_json FROM signals WHERE id=?", (sid,)).fetchone()
        assert row["result"] == "tp1" and row["pnl_pct"] == 1.2 and json.loads(row["raw_json"])["exit_date"] == "2026-12-02"
    finally:
        with store._conn() as conn:
            conn.execute("DELETE FROM signals WHERE id=?", (sid,))


def test_summary_top3_skips_unscored():
    import explain, inspect
    src = inspect.getsource(explain)
    assert 'isinstance(s.get("score"), (int, float))' in src


def test_autopsy_skips_limit_locked_day(monkeypatch):
    """一價鎖跌停那天賣不掉：解剖與結算一樣順延到可成交日（Codex 第 7 輪）。"""
    import app as A
    data = {"dates": ["2026-12-01", "2026-12-02", "2026-12-03"], "opens": [100, 90, 96],
            "highs": [101, 90, 97], "lows": [99, 90, 94], "closes": [100, 90, 96.5]}
    monkeypatch.setattr(A, "_bars_since", lambda t, g: (data, [1, 2]))
    c = A._autopsy_one({"ticker": "9999.TW", "direction": "buy", "entry_price": 100, "stop_loss": 95,
                        "generated_at": "2026-12-01T08:40:00+00:00", "raw_json": "{}", "pnl_pct": -5.3, "close_price": 95})
    tags = {t["tag"]: t["why"] for t in c["tags"]}
    assert "一價鎖死順延" in tags and "2026-12-03" in tags["一價鎖死順延"]
    assert "跳空穿越" not in tags                                          # 不把鎖死日的開盤 90 當成交依據
    assert c["after"]["stop_date"] == "2026-12-03"


def test_stale_price_settlement_flagged():
    import json, uuid
    from state_store import store
    sid = "t-" + uuid.uuid4().hex[:8]
    with store._conn() as conn:
        conn.execute("INSERT INTO signals (id, ticker, direction, score, result, status, generated_at, raw_json) VALUES (?,?,?,?,?,?,?,?)",
                     (sid, "9999.TW", "buy", 70, "pending", "active", "2026-09-25T08:40:00+00:00", "{}"))
    try:
        assert store.update_signal_result(sid, "expired", 101, 300, 0.1, exit_date="2026-11-20", exit_estimated="stale")
        with store._conn() as conn:
            raw = json.loads(conn.execute("SELECT raw_json FROM signals WHERE id=?", (sid,)).fetchone()["raw_json"])
        assert raw == {"exit_date": "2026-11-20", "exit_estimated": "stale"}
    finally:
        with store._conn() as conn:
            conn.execute("DELETE FROM signals WHERE id=?", (sid,))


def test_forced_close_leg_marked_estimated():
    """資料用盡（或到期當根鎖死）時補的收盤腿標 estimated，結算據此等待或標示估算（Codex 第 8 輪）。"""
    pnl = lambda e, x, d, sh, days_held=0: (x - e) * sh
    bars = [{"bar_date": "2026-12-01", "open": 100, "high": 101, "low": 99, "close": 100}]
    sim = ex.simulate_staged_exit(bars, 100, 95, 106, 112, 120, "buy", 3000, "2026-11-28", pnl)
    assert sim["legs"][-1]["stage"] == "expired" and sim["legs"][-1].get("estimated") == "data_end"


def test_forced_leg_reason_locked_when_last_bar_limit_locked():
    """到期後一直一價跌停：有行情但賣不掉 → 估算原因是 locked，不是資料停更（Codex 第 9 輪）。"""
    pnl = lambda e, x, d, sh, days_held=0: (x - e) * sh
    bars = [{"bar_date": "2026-12-01", "open": 100, "high": 101, "low": 99, "close": 100},
            {"bar_date": "2026-12-02", "open": 90, "high": 90, "low": 90, "close": 90}]      # 一價鎖跌停（前收 100）
    sim = ex.simulate_staged_exit(bars, 100, 85, 106, 112, 120, "buy", 3000, "2026-11-28", pnl, prev_close=100)
    assert sim["legs"][-1].get("estimated") == "locked"


def test_autopsy_rescales_adjusted_prices(monkeypatch):
    """Yahoo 還原價把訊號日收盤調成 90（記錄為 100）：解剖換回訊號當時價格再比對停損 95。"""
    import app as A
    data = {"dates": ["2026-12-01", "2026-12-02", "2026-12-03"], "opens": [90, 90, 85],
            "highs": [91, 92, 86], "lows": [89, 88, 84], "closes": [90, 90, 85.5]}
    monkeypatch.setattr(A, "_bars_since", lambda t, g: (data, [1, 2]))
    c = A._autopsy_one({"ticker": "9999.TW", "direction": "buy", "entry_price": 100, "current_price": 100, "stop_loss": 95,
                        "generated_at": "2026-12-01T08:40:00+00:00", "raw_json": "{}", "pnl_pct": -5.5, "close_price": 94.44})
    tags = {t["tag"] for t in c["tags"]}
    assert "價格已還原比對" in tags and c["after"]["stop_date"] == "2026-12-03"   # 換算後 12/02 低點 97.8 未觸及停損
