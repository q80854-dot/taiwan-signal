"""12/30：因子消融與新舊比較——差值方向和說明一致；沒有分出勝負時不拿 0% 去相減。"""
import backtester as bt


def _fake(monkeypatch, base, off):
    def run(tickers=None, min_score=65.0, progress_cb=None, disabled_factors=None, use_macro_overlay=False, **k):
        w, n = off if (disabled_factors or use_macro_overlay) else base
        return {"overall_win_rate": w, "n_decided_total": n, "avg_sharpe": 1.0, "avg_return_pct": 1.0, "n_trades_total": n, "details": []}
    monkeypatch.setattr(bt, "run_full_backtest_tw", run)


def test_removed_factor_worse_is_negative(monkeypatch):
    _fake(monkeypatch, (60.0, 10), (50.0, 10))
    r = bt.run_factor_ablation_tw(["2330.TW"])
    row = r["ablation_table"][0]
    assert row["win_rate_delta_if_removed"] == -10.0 and "有正貢獻" in row["interpretation"]
    assert "關閉後減去 baseline" in r["note"] and "負值代表關掉後表現變差" in r["note"]


def test_no_decided_trades_is_not_zero(monkeypatch):
    _fake(monkeypatch, (60.0, 10), (0.0, 0))
    row = bt.run_factor_ablation_tw(["2330.TW"])["ablation_table"][0]
    assert row["win_rate_without"] is None and row["win_rate_delta_if_removed"] is None
    assert row["interpretation"] == "沒有分出勝負的交易，無法比較"
    c = bt.run_comparison_backtest_tw(["2330.TW"])["comparison"]
    assert c["win_rate_before"] == 60.0 and c["win_rate_after"] is None and c["win_rate_delta"] is None


def test_owner_text_is_not_a_chat():
    from pathlib import Path
    root = Path(bt.__file__).parent
    for f in ("source_health.py", "source_watch.py", "app.py", "learning_model.py"):
        assert "請告訴我" not in (t := (root / f).read_text(encoding="utf-8")) and "請先和我討論" not in t, f
    js = (root / "templates/dashboard/39-learning-positions.js").read_text(encoding="utf-8")
    assert "誠實缺值" not in js and "誠實退回" not in js


def test_guide_matches_alert_rule():
    from pathlib import Path
    import members
    g = (Path(bt.__file__).parent / "templates/dashboard/20a-body-guide.html").read_text(encoding="utf-8")
    assert "同方向每天最多一次" not in g and g.count("每個價位每天最多一次") == 2
    assert g.count(f"每個方向最多 {members.MAX_LEVELS} 個") == 2
