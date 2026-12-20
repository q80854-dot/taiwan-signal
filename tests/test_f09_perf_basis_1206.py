"""F-09②（站主 2026-12-06 核准）績效口徑，與 OD-D05（6% 未平倉風險＝實際硬閘、15%＝組合警示）文案統一。

- 年化依實際日期跨度（不是 K 棒根數）；樣本期間少於 20 個交易日不計算，前端顯示「—」並註明原因。
- 無風險利率可設定，預設臺灣銀行一年期定期存款固定利率（來源與查核日期寫在 config），0 時標示「未扣除無風險利率」。
"""
import math
from datetime import datetime, timedelta

import pytest

import backtester
import config

SRC = open("templates/dashboard.html", encoding="utf-8").read()


def _weekdays(start, n):
    d = datetime.strptime(start, "%Y-%m-%d"); out = []
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.strftime("%Y-%m-%d"))
        d += timedelta(days=1)
    return out


@pytest.fixture(autouse=True)
def _weekday_calendar(monkeypatch):
    import freshness
    monkeypatch.setattr(freshness, "is_trading_day", lambda d, holiday=None: d.weekday() < 5)
    yield


def test_annualization_uses_calendar_span_not_bar_count():
    """三個點橫跨一整年（K 棒缺很多）：舊版用 252/3 年化會爆量；新版依實際一年＝總報酬 10%。"""
    m = backtester.calc_performance_metrics([100.0, 104.0, 110.0], [], dates=["2025-01-02", "2025-07-01", "2026-01-02"])
    yrs = (datetime(2026, 1, 2) - datetime(2025, 1, 2)).days / 365.25
    assert m["annual_return"] == round(((1.10) ** (1 / yrs) - 1) * 100, 2)
    assert abs(m["annual_return"] - 10.0) < 0.1
    b = m["basis"]
    assert b["period_start"] == "2025-01-02" and b["period_end"] == "2026-01-02"
    assert b["calendar_days"] == 365 and b["trading_days"] == 261 and b["n_periods"] == 2


def test_same_bars_longer_span_lower_annual_return():
    eq = [100.0 + i * 0.05 for i in range(253)]
    one_year = backtester.calc_performance_metrics(eq, [], dates=_weekdays("2025-01-02", 253))
    two_years = backtester.calc_performance_metrics(eq, [], dates=[d for i, d in enumerate(_weekdays("2024-01-02", 506)) if i % 2 == 0][:253])
    assert two_years["annual_return"] < one_year["annual_return"]


def test_short_sample_period_marked_undefined_with_reason():
    eq = [100.0, 101.0, 99.5, 102.0, 103.0, 101.0, 104.0, 105.0, 104.5, 106.0, 107.0]
    m = backtester.calc_performance_metrics(eq, [], dates=_weekdays("2026-11-02", 11))      # 10 個交易日
    assert {"sharpe", "annual_return", "calmar"} <= set(m["undefined"])
    assert m["sharpe"] == 0 and m["sharpe_grade"] == "—"
    why = m["basis"]["undefined_reasons"]["sharpe"]
    assert "10 個交易日" in why and "少於 20" in why
    assert m["max_drawdown"] > 0 and "max_drawdown" not in m["undefined"]      # 回撤不需要年化，照常顯示


def test_twenty_trading_days_is_enough():
    eq = [100.0 + (i % 3) for i in range(21)]
    m = backtester.calc_performance_metrics(eq, [], dates=_weekdays("2026-11-02", 21))      # 20 個交易日
    assert m["basis"]["trading_days"] == 20 and "sharpe" not in m["undefined"]


def test_missing_or_misaligned_dates_not_annualized():
    for dates in (None, ["2026-01-02", "2026-06-01"], ["x", "y", "z"]):
        m = backtester.calc_performance_metrics([100.0, 103.0, 99.0], [], dates=dates)
        assert {"sharpe", "annual_return", "calmar"} <= set(m["undefined"]), dates
        assert "日期" in m["basis"]["undefined_reasons"]["annual_return"]


def test_calendar_failure_does_not_fall_back_to_bar_count(monkeypatch):
    import freshness

    def _boom(d, holiday=None):
        raise RuntimeError("calendar down")
    monkeypatch.setattr(freshness, "is_trading_day", _boom)
    m = backtester.calc_performance_metrics([100.0, 103.0, 99.0], [], dates=["2025-01-02", "2025-06-02", "2026-01-02"])
    assert "annual_return" in m["undefined"] and "交易日曆" in m["basis"]["undefined_reasons"]["annual_return"]


def test_sharpe_uses_configured_risk_free_rate(monkeypatch):
    eq = [100.0, 101.0, 100.5, 102.0, 101.5, 103.0, 104.0, 103.5, 105.0, 104.0, 106.0,
          105.5, 107.0, 106.0, 108.0, 107.5, 109.0, 108.0, 110.0, 109.5, 111.0, 112.0]
    dates = _weekdays("2026-09-01", len(eq))
    rets = [(eq[i] - eq[i - 1]) / eq[i - 1] for i in range(1, len(eq))]
    yrs = (datetime.strptime(dates[-1], "%Y-%m-%d") - datetime.strptime(dates[0], "%Y-%m-%d")).days / 365.25
    ppy = len(rets) / yrs

    def manual(rf):
        rp = (1 + rf) ** (1 / ppy) - 1
        ex = [r - rp for r in rets]; mu = sum(ex) / len(ex)
        sd = math.sqrt(sum((x - mu) ** 2 for x in ex) / (len(ex) - 1))
        return round(mu / sd * math.sqrt(ppy), 3)
    m = backtester.calc_performance_metrics(eq, [], dates=dates)
    assert config.PERF_RISK_FREE_ANNUAL == 0.017
    assert m["sharpe"] == manual(0.017)
    b = m["basis"]
    assert b["risk_free_annual_pct"] == 1.7 and b["risk_free_applied"] is True
    assert "臺灣銀行" in b["risk_free_source"] and b["risk_free_checked"] == "2026-12-06"
    assert "1.7%" in b["risk_free_note"] and "查核日 2026-12-06" in b["risk_free_note"]
    monkeypatch.setattr(config, "PERF_RISK_FREE_ANNUAL", 0.0)
    m0 = backtester.calc_performance_metrics(eq, [], dates=dates)
    assert m0["sharpe"] == manual(0.0) and m0["sharpe"] > m["sharpe"]
    assert m0["basis"]["risk_free_applied"] is False and m0["basis"]["risk_free_note"] == "夏普值未扣除無風險利率"
    assert m0["basis"]["risk_free_source"] is None


def test_risk_free_env_parsing():
    """環境變數覆寫（另開程序讀 config，避免重新載入 config 影響其他測試的暫存資料庫設定）。"""
    import os, subprocess, sys
    code = "import config as c; print(repr(c.PERF_RISK_FREE_ANNUAL)); print(c.PERF_RISK_FREE_SOURCE)"
    for raw, want, src_has in (("0", 0.0, "環境變數"), ("0.02", 0.02, "環境變數"), ("abc", 0.017, "臺灣銀行"),
                               ("1.7", 0.017, "臺灣銀行"), ("", 0.017, "臺灣銀行")):      # 1.7 會被誤當 170%：不採用
        env = dict(os.environ, PERF_RISK_FREE_ANNUAL=raw)
        out = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=60,
                             cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        val, src = out.stdout.strip().split("\n")[-2:]
        assert float(val) == want and src_has in src, (raw, out.stdout, out.stderr[-300:])


def test_config_hash_unchanged_and_rf_not_tracked():
    import strategy_version as sv
    assert sv.config_hash()[:12] == "f233cd85a876"
    assert not any(k.startswith("PERF_") for k in sv._TRACKED)


def test_backtests_pass_dates_to_metrics():
    src = open("backtester.py", encoding="utf-8").read()
    assert src.count("dates=_with_base_day(dates[LOOKBACK:n]) if len(dates or [])>=n>LOOKBACK else None") == 2    # 單檔、分批版
    assert "calc_performance_metrics([_base_eq] + equity[_s:], trades, dates=_with_base_day(axis[_s:]))" in src   # 組合級（不含暖身期）
    assert src.count('"metrics_basis":metrics.get("basis")') == 2 and '"metrics_basis": metrics.get("basis")' in src


def test_full_backtest_average_excludes_undefined_sharpe(monkeypatch):
    fake = {"2330.TW": {"sharpe": 1.5, "undefined_metrics": []},
            "2317.TW": {"sharpe": 0, "undefined_metrics": ["sharpe", "annual_return", "calmar"]},
            "2454.TW": {"sharpe": 0.5, "undefined_metrics": []}}

    def _bt(t, **k):
        base = {"ticker": t, "n_trades": 1, "n_wins": 1, "n_losses": 0, "win_rate": 100.0, "return_pct": 1.0,
                "max_drawdown": 1.0, "total_pnl_twd": 10, "grade": "—", "by_direction": {}}
        return dict(base, **fake[t])
    monkeypatch.setattr(backtester, "backtest_symbol_tw", _bt)
    monkeypatch.setattr(backtester.time, "sleep", lambda s: None)
    out = backtester.run_full_backtest_tw(list(fake))
    assert out["avg_sharpe"] == 1.0                                    # (1.5+0.5)/2，不把無法定義的 0 算進去
    assert [r["ticker"] for r in out["leaderboard"]] == ["2330.TW", "2454.TW", "2317.TW"]
    assert out["leaderboard"][2]["undefined_metrics"] == ["sharpe", "annual_return", "calmar"]


def test_frontend_shows_basis_and_dash():
    assert "依 K 棒數換算（每年 252 根）" not in SRC
    assert "function b7Basis(b)" in SRC and "b7Basis(d.metrics_basis)" in SRC and "b7Basis(pr.metrics_basis)" in SRC
    # 12/06 與 UI5 合併：無法定義的指標統一由 b7Ud() 讀 undefined_metrics 判斷（排行與組合級都一樣顯示「—」）
    assert "const b7Ud=r=>{const u=new Set((r&&Array.isArray(r.undefined_metrics))?r.undefined_metrics:[]);" in SRC
    assert "u.has('sharpe')?`<span title=" in SRC
    assert "b7Ud(pr).has('sharpe')?'—'" in SRC
    assert "逐筆・未年化・未扣無風險利率" in SRC
    assert "w.sharpe==null?'樣本不足（少於 10 筆）':'逐筆、未年化、未扣無風險利率'" in SRC   # 原本誤標「年化」


def test_live_performance_sharpe_basis(monkeypatch, tmp_path):
    import state_store as ss
    monkeypatch.setattr(ss, "DB_PATH", str(tmp_path / "p.db"))
    st = ss.StateStore()
    out = st.get_performance_summary()
    assert "未年化" in out["sharpe_basis"] and "未扣除無風險利率" in out["sharpe_basis"]


# ── OD-D05：6% 未平倉風險上限＝實際硬閘、15%＝組合風險警示（只改文字，不改參數與閘門） ──
def test_risk_basis_official_wording():
    import risk_manager as rm
    rb = rm.risk_basis()
    assert rb["open_risk_cap_pct"] == round(rm.open_risk_cap() * 100, 2) == 6.0
    assert rb["daily_loss_cap_pct"] == 6.0 and rb["portfolio_hard_cap_pct"] == 15.0
    assert "實際硬閘" in rb["enforcement"]["open_risk_budget"]
    assert "警示" in rb["enforcement"]["portfolio_hard_cap"] and "不擋" in rb["enforcement"]["portfolio_hard_cap"]
    assert "硬上限" not in rb["enforcement"]["portfolio_hard_cap"] and "組合硬上限" not in rb["basis"]
    assert "延續到下一個交易日的盤前場次" in rb["enforcement"]["daily_realized_loss"]


def test_settings_api_wording():
    import app as app_module
    with app_module.app.test_request_context("/api/settings"):
        data = app_module.api_settings().get_json()
    items = {i["key"]: i for g in data["groups"] for i in g["items"]}
    assert "組合硬上限" not in items and "單日新增上限" not in items
    assert items["未平倉風險上限（實際硬閘）"]["value"] == "6.0%"
    assert items["組合風險警示門檻"]["value"] == "15%" and "不擋新訊號" in items["組合風險警示門檻"]["note"]
    assert items["單日虧損熔斷"]["value"] == "6.0%"
    assert "組合硬上限" not in data["note"]


def test_frontend_risk_wording_segments():
    from tests._appsrc import dashboard_part
    seg33 = open("templates/dashboard/33-signals-holdings.js", encoding="utf-8").read()
    seg34 = open("templates/dashboard/34-radar-market.js", encoding="utf-8").read()
    assert "組合硬上限" not in seg33 and "組合風險上限</span>" not in seg33
    assert "組合風險警示（不擋單）" in seg33 and "未平倉風險上限（實際硬閘）" in seg33
    assert "組合風險硬上限" not in seg34 and "未平倉風險上限<b>" in seg34
    body = dashboard_part("17-body-pages.html") + dashboard_part("20-body.html")   # 12/20 HTML 大檔也切成同號字母段
    i = body.index("<p>6. <b>部位與風控</b>")
    assert "超過 15% 只在組合風險面板警示，不擋新訊號" in body[i:i + 400]


def test_gate_behavior_unchanged_by_wording():
    """文案改了，閘門行為不變：check_margin_usage 超過 15% 仍回 exceeded（數值不變）；正式掃描閘門不讀它。"""
    import risk_manager as rm
    out = rm.check_margin_usage([{"ticker": "A", "risk_pct": 16.0, "risk_twd": 80000, "position_value": 1}])
    assert out["exceeded"] is True and out["hard_limit_pct"] == 15.0 and "不擋新訊號" in out["message"]
    import inspect
    from scanner import TWScanEngine
    assert "check_margin_usage" not in inspect.getsource(TWScanEngine._risk_gate)
    assert "open_risk_cap" in inspect.getsource(TWScanEngine._cash_risk_fit)


# ── Codex 12/06 第 1 輪審查後補強 ──
def test_missing_middle_date_not_annualized():
    """#7：中間日期缺漏（或未依序）時不年化，不只看首尾日期。"""
    import backtester as bt
    m = bt.calc_performance_metrics([100, 104, 110], dates=["2025-01-02", None, "2026-01-02"])
    assert "sharpe" in m["undefined"] and "annual_return" in m["undefined"]
    assert "缺漏" in m["basis"]["undefined_reasons"]["sharpe"]
    m2 = bt.calc_performance_metrics([100, 104, 110], dates=["2025-01-02", "2026-01-02", "2025-06-02"])
    assert "sharpe" in m2["undefined"]


def test_risk_free_scaled_by_actual_period_length(monkeypatch):
    """#7：每段報酬扣除該段實際天數的無風險報酬；期間長度不同時夏普值不同。"""
    import backtester as bt, config
    monkeypatch.setattr(config, "PERF_RISK_FREE_ANNUAL", 0.05)
    import datetime as _d
    days = [(_d.date(2025, 1, 1) + _d.timedelta(days=i)).isoformat() for i in range(120)]
    eq = [100 * (1.001 ** i) * (1 + (0.002 if i % 2 else -0.002)) for i in range(120)]
    m_even = bt.calc_performance_metrics(eq, dates=days)
    days2 = list(days); days2[1:60] = [(_d.date(2025, 1, 1) + _d.timedelta(days=i * 2)).isoformat() for i in range(1, 60)]
    days2[60:] = [(_d.date(2025, 1, 1) + _d.timedelta(days=118 + i)).isoformat() for i in range(1, 61)]
    assert all(days2[i] > days2[i - 1] for i in range(1, len(days2)))
    m_uneven = bt.calc_performance_metrics(eq, dates=days2)
    assert "sharpe" not in m_even["undefined"] and "sharpe" not in m_uneven["undefined"]
    assert m_even["sharpe"] != m_uneven["sharpe"]


def test_leaderboard_carries_sharpe_undefined_reason():
    """#8：排行榜列帶有夏普值「—」的原因，前端顯示註記。"""
    import backtester as bt
    r = {"undefined_metrics": ["sharpe"], "metrics_basis": {"undefined_reasons": {"sharpe": "樣本期間只有 5 個交易日"}}}
    assert bt._sharpe_reason_of(r) == "樣本期間只有 5 個交易日"
    assert bt._sharpe_reason_of({"undefined_metrics": []}) is None
    assert bt._sharpe_reason_of({"undefined_metrics": ["sharpe"]}) == "夏普值無法定義"
    import os
    js = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "templates", "dashboard", "34-radar-market.js"), encoding="utf-8").read()
    assert "sharpe_undefined_reason" in js and "夏普值「—」" in js


# ── Codex 12/06 第 2 輪審查後補強 ──
def test_holiday_lookup_failure_marks_calendar_unavailable(monkeypatch):
    """#4：休市查詢拋出例外時，回測不可把它當成開市而照常年化。"""
    import backtester as bt, data_fetcher, datetime as _d

    def _boom(d):
        raise RuntimeError("holiday lookup broken")
    import freshness
    monkeypatch.setattr(freshness, "is_trading_day", lambda d, holiday=None: d.weekday() < 5 and not holiday(d))
    monkeypatch.setattr(data_fetcher, "_is_tw_market_holiday", _boom)
    days = [(_d.date(2026, 12, 1) + _d.timedelta(days=i)).isoformat() for i in range(32)]
    eq = [100 + (i % 3) for i in range(32)]
    m = bt.calc_performance_metrics(eq, dates=days)
    assert {"sharpe", "annual_return"} <= set(m["undefined"])
    assert m["basis"]["undefined_reasons"]["sharpe"] == "交易日曆無法取得，無法確認樣本期間"


def test_portfolio_metrics_exclude_warmup_period(monkeypatch):
    """#5：組合回測的樣本期間從第一個可交易日（累積滿 LOOKBACK 根）的前一天起算，暖身期不算交易日數。"""
    import tests.test_portfolio_backtest as tp
    import stock_universe, data_fetcher, signal_engine
    import backtester as bt
    monkeypatch.setattr(bt, "_tw50_targets", lambda *a, **k: ["A.TW"])
    monkeypatch.setattr(stock_universe, "get_stock_info", lambda t: {"size_cat": "中型股", "volume_lots": 999999})
    monkeypatch.setattr(data_fetcher, "fetch_ohlcv", lambda t, tf="daily": tp._ohlcv())
    monkeypatch.setattr(signal_engine, "check_multi_timeframe_tw", lambda tf, **k: {"direction": "none", "score": 0})
    out = bt.portfolio_backtest_tw(min_score=65, max_positions=1)
    b = out["metrics_basis"]
    assert b["period_start"] == "2026-05-08"                         # 第一個可交易日 05/11（index 130、週一）的前一個交易日
    assert b["period_end"] == tp._dates(160)[-1]
    assert b["trading_days"] < 31                                      # 不含 130 天暖身期


def test_full_result_carries_basis_for_card():
    """#6：TW50 結果帶本筆口徑；舊結果（沒有 metrics_basis）前端顯示舊口徑說明。"""
    src = open("backtester.py", encoding="utf-8").read()
    assert src.count('"avg_sharpe_basis":"defined_only","metrics_basis":_perf_basis()') == 2
    assert "fr.avg_sharpe_basis==='defined_only'" in SRC and "夏普值無法計算的股票以 0 計入平均" in SRC


# ── Codex 12/06 第 3 輪審查後補強 ──
def test_base_day_is_previous_trading_day_not_previous_bar():
    """#5：第一個可交易 K 棒前若有行情空窗，基準日用前一個市場交易日，不用前一根 K 棒的日期。"""
    import backtester as bt
    out = bt._with_base_day(["2026-11-16", "2026-11-17"])
    assert out == ["2026-11-13", "2026-11-16", "2026-11-17"]               # 11/16 週一 → 前一交易日 11/13（週五）


def test_risk_free_uses_raw_setting_not_rounded(monkeypatch):
    """#6：無風險利率以原始設定值計算（顯示才四捨五入）。"""
    import backtester as bt, config
    monkeypatch.setattr(config, "PERF_RISK_FREE_ANNUAL", 0.000004)
    b = bt._perf_basis()
    assert b["risk_free_annual"] == 0.000004 and b["risk_free_applied"] is True
    src = open("backtester.py", encoding="utf-8").read()
    assert '_rf_a=basis["risk_free_annual"]' in src
