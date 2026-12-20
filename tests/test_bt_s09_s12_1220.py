"""2026-12-20 外部工程審查 S09／S12 收尾的離線回歸測試（不連網路、不讀資料庫）。

S09：空方門檻 A/B 比較（run_short_gate_validation_tw、run_short_gate_validation_tw_period）與因子消融也要輸出
     兩側可用集合、缺失原因、共同樣本差值與原始全樣本。A/B/C 對 A/C（B 只有一邊失敗）：共同樣本只用 A/C。
S12：回測的月營收硬性過濾要以「決策日＝訊號日收盤後」查詢，月營收以法定期限（次月 10 日含）判斷可用；
     成交日（隔一交易日開盤）才公布的那一期不可用。測週五轉週一、連假、10 日當天（盤後公告）。
"""
import pytest

from tests.test_bt_audit_1220 import env, _stock, DAYS   # noqa: F401（env 為 fixture）


# ───────────────────────── S09：空方門檻比較用共同樣本 ─────────────────────────

_SELL = {  # 標的 → (無閘門, 有閘門) 的放空統計 (筆數, 勝, 負, 損益)
    "A": ((2, 1, 1, -100), (1, 1, 0, 200)),
    "B": ((10, 0, 10, -5000), None),            # B 只在「有閘門」那一輪取價失敗
    "C": ((2, 0, 2, -300), (1, 1, 0, 100)),
}


def _fake_result(t, gated):
    s = _SELL[t][1 if gated else 0]
    if s is None:
        return {"error": f"{t} 取價失敗", "status": "failed"}
    n, w, l, pnl = s
    bd = {"sell": {"n_trades": n, "n_wins": w, "n_losses": l, "total_pnl_twd": pnl},
          "buy": {"n_trades": 0, "n_wins": 0, "n_losses": 0, "total_pnl_twd": 0}}
    return {"ticker": t, "n_trades": n, "n_wins": w, "n_losses": l, "win_rate": 0.0, "return_pct": float(pnl) / 1000,
            "sharpe": 1.0, "max_drawdown": 1.0, "total_pnl_twd": pnl, "grade": "良", "status": "ok",
            "equity_curve": [1, 1], "by_direction": bd}


def _check_common(cs, raw_cov_before, raw_cov_after):
    assert cs["tickers"] == ["A", "C"]
    assert cs["only_before"] == ["B"] and cs["only_after"] == []
    assert cs["available_before"] == ["A", "B", "C"] and cs["available_after"] == ["A", "C"]
    miss = {(m["ticker"], m["side"]): m["reason"] for m in cs["missing"]}
    assert miss == {("B", "after"): "B 取價失敗"}
    # 共同樣本（只用 A、C）：無閘門 1 勝 3 負＝25.0%，有閘門 2 勝 0 負＝100.0%
    assert cs["before"]["by_direction"]["sell"]["win_rate"] == 25.0
    assert cs["after"]["by_direction"]["sell"]["win_rate"] == 100.0
    assert cs["sell_win_rate_delta"] == 75.0
    assert cs["sell_n_trades_before"] == 4 and cs["sell_n_trades_after"] == 2
    assert cs["sell_total_pnl_delta"] == 300 - (-400)
    # 兩側原始覆蓋率保留
    assert cs["coverage_before"]["succeeded"] == raw_cov_before
    assert cs["coverage_after"]["succeeded"] == raw_cov_after


def test_S09_short_gate_validation_common_sample(env, monkeypatch):
    def fake(t, use_short_gates=True, **kw):
        return _fake_result(t, use_short_gates)
    monkeypatch.setattr(env.bt, "backtest_symbol_tw", fake)
    r = env.bt.run_short_gate_validation_tw(["A", "B", "C"])
    c = r["comparison"]
    assert "common_sample" in c, "空方門檻比較沒有共同樣本（舊版只有兩側全樣本相減）"
    _check_common(c["common_sample"], 3, 2)
    # 舊欄位（全樣本）原值保留：無閘門 1 勝 13 負＝7.1%，有閘門 100%
    assert c["sell_win_rate_before"] == 7.1 and c["sell_win_rate_after"] == 100.0
    assert c["sell_win_rate_delta"] == 92.9


def test_S09_short_gate_period_common_sample(env, monkeypatch):
    long = _stock(n=260, entry=200)
    monkeypatch.setattr(env.bt, "_fetch_long_history_tw", lambda t, tf, p="max": long)

    def fake(t, use_short_gates=True, **kw):
        return _fake_result(t, use_short_gates)
    monkeypatch.setattr(env.bt, "backtest_symbol_tw", fake)
    r = env.bt.run_short_gate_validation_tw_period(["A", "B", "C"], period_start=DAYS[140], period_end=DAYS[259])
    c = r["comparison"]
    assert "common_sample" in c, "長期空方門檻比較沒有共同樣本"
    _check_common(c["common_sample"], 3, 2)
    assert r["n_valid"] == 3 and r["n_valid_gated"] == 2          # 舊欄位 n_valid（無閘門側）保留，另列有閘門側
    assert c["sell_win_rate_delta"] == 92.9                          # 全樣本原值保留


def test_S09_period_prefilter_skip_reason_kept(env, monkeypatch):
    """長期歷史不足而兩側都略過的標的：列入缺失原因（兩側），不進共同樣本。"""
    short = _stock(n=100, entry=99)
    long = _stock(n=260, entry=200)
    monkeypatch.setattr(env.bt, "_fetch_long_history_tw", lambda t, tf, p="max": short if t == "C" else long)
    monkeypatch.setattr(env.bt, "backtest_symbol_tw", lambda t, use_short_gates=True, **kw: _fake_result(t, False))
    r = env.bt.run_short_gate_validation_tw_period(["A", "C"], period_start=DAYS[140], period_end=DAYS[259])
    cs = r["comparison"]["common_sample"]
    assert cs["tickers"] == ["A"]
    sides = sorted(m["side"] for m in cs["missing"] if m["ticker"] == "C")
    assert sides == ["after", "before"]
    assert cs["coverage_before"]["skipped"] == 1 and cs["coverage_after"]["skipped"] == 1


def test_S09_ablation_rows_list_missing(env, monkeypatch):
    import signal_engine as se
    monkeypatch.setattr(se, "FACTOR_KEYS", ["ema"])

    def fake(t, disabled_factors=None, **kw):
        r = _fake_result(t, bool(disabled_factors))
        if r.get("error"):
            return r
        r["return_pct"] = {"A": 1.0, "B": 50.0, "C": 2.0}[t] + (2.0 if disabled_factors else 0.0)
        return r
    monkeypatch.setattr(env.bt, "backtest_symbol_tw", fake)
    r = env.bt.run_factor_ablation_tw(["A", "B", "C"])
    row = r["ablation_table"][0]
    assert row["n_common"] == 2 and row["avg_return_pct_delta_common"] == 2.0
    assert row["only_baseline"] == ["B"] and row["only_without"] == []
    assert row["missing"] == [{"ticker": "B", "side": "after", "status": "failed", "reason": "B 取價失敗"}]
    assert r["baseline_coverage"]["succeeded"] == 3


def test_S09_comparison_lists_missing_reasons(env, monkeypatch):
    def fake(t, use_macro_overlay=False, **kw):
        return _fake_result(t, use_macro_overlay)
    monkeypatch.setattr(env.bt, "backtest_symbol_tw", fake)
    cs = env.bt.run_comparison_backtest_tw(["A", "B", "C"])["comparison"]["common_sample"]
    assert cs["tickers"] == ["A", "C"]
    assert [(m["ticker"], m["side"]) for m in cs["missing"]] == [("B", "after")]


# ───────────────────────── S12：月營收以訊號日收盤後的法定期限判斷可用 ─────────────────────────

@pytest.fixture
def revenue(monkeypatch):
    """記憶體替身：記錄回測查詢的最大可用期別；bad 期別年增率 −50%（會被擋），其餘 +5%。"""
    import state_store
    R = {"asked": [], "bad": None}

    def get_revenue_asof(code, max_period):
        R["asked"].append(max_period)
        return {"period": max_period, "yoy_pct": -50.0 if max_period == R["bad"] else 5.0}
    monkeypatch.setattr(state_store.store, "get_revenue_asof", get_revenue_asof)
    return R


def _run(env, engine, feed):
    env.feed["X"] = feed
    if engine == "single":
        return env.single(use_fundamentals_filter=True)
    env.engine = "partial"
    return env.bt.backtest_symbol_tw_partial("X", initial_balance=500000, use_fundamentals_filter=True)


@pytest.mark.parametrize("engine", ["single", "partial"])
def test_S12_friday_to_monday_revenue_not_yet_due(env, revenue, engine):
    """訊號日 2025-11-07（五）收盤後決策，成交 11-10（一）開盤：10 月營收法定 11-10 才到期，決策時不可用。
    舊版以成交日查詢 → 看到 2025-10（被擋、0 筆）。"""
    i = DAYS.index("2025-11-10")
    env.sig["len"] = {i}
    revenue["bad"] = "2025-10"
    r = _run(env, engine, _stock(n=i + 5, entry=i))
    assert revenue["asked"] == ["2025-09"], revenue["asked"]
    assert r["n_trades"] == 1
    fa = r["fundamentals_asof"]
    assert fa["rule_version"] and fa["n_checked"] == 1 and fa["n_excluded_by_timing"] == 1
    assert fa["basis"] == "statutory_deadline"
    assert r["fundamentals_asof_note"]                         # 舊欄位保留


@pytest.mark.parametrize("engine", ["single", "partial"])
def test_S12_holiday_gap_over_the_10th(env, revenue, engine):
    """連假：訊號日 2025-10-09（四），10-10 國慶休市，成交 10-13（一）。決策時 9 月營收尚未到期 → 只能用 8 月。"""
    base = _stock(n=210, entry=201)
    dates = DAYS[:201] + DAYS[202:211]                        # 拿掉 2025-10-10
    feed = dict(base, dates=dates)
    assert feed["dates"][200] == "2025-10-09" and feed["dates"][201] == "2025-10-13"
    env.sig["len"] = {201}
    revenue["bad"] = "2025-09"
    r = _run(env, engine, feed)
    assert revenue["asked"] == ["2025-08"], revenue["asked"]
    assert r["n_trades"] == 1


@pytest.mark.parametrize("engine", ["single", "partial"])
def test_S12_signal_on_the_10th_sees_last_month(env, revenue, engine):
    """10 日（含）為法定截止日：訊號日 2025-10-10 收盤後決策，9 月營收已可用（盤後公告也算），仍會被擋。"""
    i = DAYS.index("2025-10-13")
    env.sig["len"] = {i}
    revenue["bad"] = "2025-09"
    r = _run(env, engine, _stock(n=i + 5, entry=i))
    assert revenue["asked"] == ["2025-09"]
    assert r["n_trades"] == 0
    assert r["fundamentals_asof"]["n_blocked"] == 1 and r["fundamentals_asof"]["n_excluded_by_timing"] == 0


def test_S12_filter_off_has_no_marker(env, revenue):
    r = env.single()
    assert r["fundamentals_asof"] is None and revenue["asked"] == []


def test_S12_statutory_helper_edges():
    import fundamentals as fd
    f = fd.revenue_max_period_asof
    assert f("2025-11-09") == "2025-09" and f("2025-11-10") == "2025-10"
    assert f("2026-01-09") == "2025-11" and f("2026-01-10") == "2025-12"
    assert f("2026-02-05") == "2025-12"
    assert f("bad") is None and f(None) is None
