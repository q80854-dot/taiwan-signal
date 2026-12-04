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
    monkeypatch.setattr(telegram_bot, "send_alert", lambda m, lvl="info": alerts.append(m))
    sig = {"id": "2330.TW_buy_1", "ticker": "2330.TW", "code": "2330", "name": "台積電", "direction": "buy",
           "stop_loss": None}
    scanner_mod._alert_unresolvable(sig)
    scanner_mod._alert_unresolvable(sig)
    assert len(alerts) == 1 and "停損價" in alerts[0] and "台積電" in alerts[0]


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
