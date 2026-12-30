"""2026-12-05 全系統稽核第 1 批 RISK-02：缺停損價的部位不得當成 0 風險；無法結算要通知站主。
只改揭露與告警，不改任何擋單門檻（portfolio_risk 是唯讀分析，不參與發訊判斷）。"""
import app as app_module
import risk_manager
import scanner as scanner_mod


def _row(code, stop, direction="buy", px=100, sh=1000):
    return {"code": code, "name": code, "direction": direction, "entry_price": px,
            "stop_loss": stop, "suggested_shares": sh, "sector": "半導體"}


def test_portfolio_risk_discloses_missing_stop():
    out = risk_manager.portfolio_risk([_row("A", 95), _row("B", None)], balance=1_000_000)
    assert out["worst_case_incomplete"] is True and out["stop_missing"] == ["B"]
    assert out["worst_case_loss"] == 5000                    # 只含有停損的 A；數字本身不變
    assert any("缺停損價" in f and "B" in f for f in out["flags"])


def test_portfolio_risk_complete_when_all_stops_present():
    out = risk_manager.portfolio_risk([_row("A", 95)], balance=1_000_000)
    assert out["worst_case_incomplete"] is False and out["stop_missing"] == []


def test_account_cur_risk_unknown_when_stop_missing():
    ok = {"shares": 1000, "entry": 100, "last": 105, "stop": 95, "direction": "buy"}
    nostop = {"shares": 1000, "entry": 100, "last": 105, "stop": 0, "direction": "buy"}
    acc = app_module._account_aggregates([ok, nostop], 1_000_000)
    assert acc["cur_risk"] is None and acc["stop_missing"] == 1
    assert acc["unrealized_pnl"] == 10_000                   # 損益不受停損影響，照算
    assert app_module._account_aggregates([ok], 1_000_000)["cur_risk"] == 10_000


class _Store:
    def __init__(self):
        self.claims = set()

    def claim_notice(self, key, ttl_sec=600):
        if key in self.claims:
            return False
        self.claims.add(key)
        return True


def test_unresolvable_signal_alerts_owner_once(monkeypatch):
    import state_store
    import telegram_bot
    st, alerts = _Store(), []
    monkeypatch.setattr(state_store, "store", st)
    monkeypatch.setattr(telegram_bot, "send_alert", lambda m, lvl="info", **k: alerts.append((m, k)))
    sig = {"id": "2330.TW_buy_1", "ticker": "2330.TW", "code": "2330", "name": "台積電", "direction": "buy",
           "stop_loss": None}
    scanner_mod._alert_unresolvable(sig)
    scanner_mod._alert_unresolvable(sig)
    assert len(alerts) == 1 and "停損價" in alerts[0][0] and "台積電" in alerts[0][0]
    assert alerts[0][1].get("private") is True                # 只送站主


def test_resolver_calls_alert_before_skipping():
    src = open(scanner_mod.__file__, encoding="utf-8").read()
    body = src[src.index("def _resolve_pending_signals"):]
    i = body.index("if not ticker or not direction or not sl:")
    assert "_alert_unresolvable(sig)" in body[i:i + 200]


def test_frontend_marks_missing_stop_unknown():
    src = open(app_module.app.root_path + "/templates/dashboard.html", encoding="utf-8").read()
    assert "d.worst_case_incomplete?'＋未知':''" in src
    assert "(p.stop||0)" not in src                          # 不再把缺停損當成停損價 0 去算風險
    assert "pm||op.some(p=>!p.stop)?null:" in src


def test_pnl_pct_computed_without_stop(monkeypatch):
    """缺停損價時 R 無法計算，但損益百分比只需進場價與現價，照算；勝負篩選與狀態標籤據此顯示。"""
    data = {"dates": ["2026-12-04"], "closes": [105], "highs": [106], "lows": [99]}
    monkeypatch.setattr(app_module, "_bars_since", lambda t, g: (data, [0]))
    row = {"id": 1, "ticker": "X.TW", "code": "0001", "name": "測試", "direction": "buy", "entry_price": 100,
           "stop_loss": None, "tp1": 110, "generated_at": "2026-10-01", "result": "pending", "status": "active"}
    out = app_module._position_view(row)
    assert out["pnl_now_pct"] == 5.0 and "r_now" not in out
    src = open(app_module.app.root_path + "/templates/dashboard.html", encoding="utf-8").read()
    assert "(p.r_now??p.pnl_now_pct??0)>0" in src and "!p.stop?['缺停損價','alert']" in src


def test_portfolio_risk_reports_missing_stop_even_without_shares():
    out = risk_manager.portfolio_risk([_row("A", 95), _row("B", None, sh=0)], balance=1_000_000)
    assert out["stop_missing"] == ["B"] and out["worst_case_incomplete"] is True


def test_open_but_uncomputable_is_not_reported_as_no_positions():
    """Codex 第 2 輪：唯一一筆開倉同時缺股數與停損，不可說成「目前無開倉部位」。"""
    out = risk_manager.portfolio_risk([_row("B", None, sh=0)], balance=1_000_000)
    assert out["n"] == 0 and out["unpriced"] == ["B"] and out["stop_missing"] == ["B"]
    assert "無法計算" in out["message"] and "目前無開倉部位" not in out["message"]
    assert risk_manager.portfolio_risk([], balance=1_000_000)["message"] == "目前無開倉部位"
    mixed = risk_manager.portfolio_risk([_row("A", 95), _row("C", 90, sh=0)], balance=1_000_000)
    assert mixed["unpriced"] == ["C"] and mixed["worst_case_incomplete"] is True
    src = open(app_module.app.root_path + "/templates/dashboard.html", encoding="utf-8").read()
    assert "if(!d.n&&((d.unpriced||[]).length||(d.qty_unresolved||[]).length))" in src   # 12/08 #233：股數單位不明同樣不可說成沒有開倉


def test_risk_api_unreadable_positions_is_not_empty(monkeypatch):
    """Codex 第 3 輪：持倉讀取失敗不可回成功的「目前無開倉部位」→ 503，前端照實顯示讀不到。"""
    import state_store
    import members

    class _Down:
        def get_open_signals(self, limit=200, strict=False):
            if strict:
                raise RuntimeError("db down")
            return []
    monkeypatch.setattr(state_store, "store", _Down())
    monkeypatch.setattr(members, "is_owner_request", lambda *a, **k: True, raising=False)
    fn = app_module.api_risk_portfolio
    while hasattr(fn, "__wrapped__"):
        fn = fn.__wrapped__
    with app_module.app.test_request_context("/api/risk/portfolio"):
        resp, code = fn()
    assert code == 503 and "無法讀取" in resp.get_json()["error"] and resp.get_json()["code"] == "positions_unreadable"
    src = open(app_module.app.root_path + "/templates/dashboard.html", encoding="utf-8").read()
    assert "_e.code==='positions_unreadable'" in src and "持倉資料暫時無法讀取" in src


def test_all_unpriced_message_lists_missing_stops_and_count_flag_uses_all():
    out = risk_manager.portfolio_risk([_row("B", None, sh=0)], balance=1_000_000)
    assert "缺停損價：B" in out["message"]
    rows = [_row(f"A{i}", 95) for i in range(risk_manager.MAX_SIMULTANEOUS_POSITIONS)] + [_row("Z", 90, sh=0)]
    flags = risk_manager.portfolio_risk(rows, balance=100_000_000)["flags"]
    assert any(f"持倉 {risk_manager.MAX_SIMULTANEOUS_POSITIONS + 1} 檔" in f for f in flags)


def test_all_unpriced_over_limit_still_warns():
    k = risk_manager.MAX_SIMULTANEOUS_POSITIONS + 1
    out = risk_manager.portfolio_risk([_row(f"Z{i}", 90, sh=0) for i in range(k)], balance=1_000_000)
    assert f"持倉 {k} 檔，超過同時上限" in out["message"]
