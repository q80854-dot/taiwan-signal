"""2026-12-20 外部工程審查（Taiwan Signal 回測核心）S01–S12、U04 的離線回歸測試。

全部用合成 K 棒與替身函式（monkeypatch），不連網路、不讀資料庫。每個案例都先在舊版（6296c99）
跑過：S01～S12、U04 的主要案例舊版會失敗（失敗訊息見交付回報），修正後通過。
以審查者附的 tests/test_audit_replay_1220.py 草稿為起點擴充：四條引擎（單股、分批、組合、Walk-forward）
跑同一張成交表、空方鏡像、缺價、鎖死、暖身不足、批次覆蓋率與共同樣本比較。
"""
import datetime as _dt
import json
import math

import numpy as np
import pytest

DAYS = [str(d) for d in np.busday_offset("2025-01-02", np.arange(260))]
# DAYS[150]＝2025-07-31（四）、[151]＝08-01（五）、[152]＝08-04（一）、[154]＝08-06（三）


def _stock(n=151, op=100.0, base=100.0, entry=150):
    """前 entry 根全部平盤（base），第 entry 根開盤 op、高低＝開盤±1、收盤＝op；之後平盤在 op。"""
    opens = [base] * entry + [op] * (n - entry)
    highs = [base + 1] * entry + [op + 1] * (n - entry)
    lows = [base - 1] * entry + [op - 1] * (n - entry)
    closes = [base] * entry + [op] * (n - entry)
    return dict(dates=DAYS[:n], opens=opens, highs=highs, lows=lows, closes=closes, volumes=[1000] * n)


class _Env:
    pass


@pytest.fixture
def env(monkeypatch):
    import backtester as bt
    import data_fetcher as df
    import signal_engine as se
    import stock_universe as su
    import config
    import risk_manager as rm

    E = _Env()
    E.bt = bt
    E.feed = {"X": _stock()}
    E.weekly = {}
    E.sig = {"len": {150}, "direction": "buy", "weekly_bias": "bullish", "adx_bias": "bullish"}
    E.shares = 999
    E.weekly_seen = {}           # 引擎名 → 決策日看得到的週線根數

    def fetch(ticker, tf="daily"):
        if tf == "daily":
            v = E.feed.get(ticker)
            if isinstance(v, Exception):
                raise v
            return v
        return E.weekly.get(ticker)

    def signal(tf, **kw):
        c = tf["daily"]["closes"]
        if len(c) not in E.sig["len"] or c[0] != 100:
            return {"direction": "none"}
        w = tf.get("weekly")
        E.weekly_seen.setdefault(E.engine, []).append(len(w["closes"]) if w else 0)
        return dict(direction=E.sig["direction"], score=80, weekly_bias=E.sig["weekly_bias"],
                    adx_bias=E.sig["adx_bias"], adx_value=60, vol_ratio=3)

    def stop(direction, *a):
        return 95 if direction == "buy" else 105

    def tps(direction, *a):
        return dict(tp1=105, tp2=110, tp3=115, rr1=2) if direction == "buy" else dict(tp1=95, tp2=90, tp3=85, rr1=2)

    put = monkeypatch.setattr
    put(df, "fetch_ohlcv", fetch)
    put(df, "_is_tw_market_holiday", lambda *args: False)
    put(su, "get_stock_info", lambda t: {})
    put(se, "check_multi_timeframe_tw", signal)
    put(se, "calc_stop_loss_tw", stop)
    put(se, "calc_take_profits_tw", tps)
    put(se, "calc_position_size", lambda *a, **k: {"shares": E.shares})
    put(config, "ACCOUNT_BALANCE_TWD", 500000)
    put(bt, "ACCOUNT_BALANCE_TWD", 500000)
    put(rm, "open_risk_cap", lambda: .06)
    put(bt, "_fetch_margin_chg_map", lambda: {})
    put(bt, "_fetch_twii_regime_series", lambda: {})
    put(bt, "_bt_apply_group_limits", lambda c, *args: (c, 0, 0))
    put(bt, "_bt_config_version", lambda: "fixture")
    put(bt, "_twii_chg_cache", {})
    put(bt.time, "sleep", lambda *a: None)
    E.engine = "single"

    def single(ticker="X", macro=False, **kw):
        E.engine = "single"
        bt._twii_chg_cache.clear()
        return bt.backtest_symbol_tw(ticker, initial_balance=500000, use_macro_overlay=macro,
                                     use_short_gates=kw.pop("use_short_gates", False),
                                     daily_override=E.feed[ticker], weekly_override=E.weekly.get(ticker, {}), **kw)

    def partial(ticker="X", macro=False):
        E.engine = "partial"
        bt._twii_chg_cache.clear()
        return bt.backtest_symbol_tw_partial(ticker, initial_balance=500000, use_macro_overlay=macro)

    def portfolio(tickers=("X",)):
        E.engine = "portfolio"
        return bt.portfolio_backtest_tw(list(tickers))

    E.single, E.partial, E.portfolio = single, partial, portfolio
    return E


# ───────────────────────── S01：總經調整只能用決策前已收盤的資料 ─────────────────────────

def _twii(closes_by_day):
    days = sorted(closes_by_day)
    return dict(dates=days, closes=[closes_by_day[d] for d in days])


@pytest.mark.parametrize("engine", ["single", "partial"])
def test_S01_same_day_close_cannot_change_open(env, engine):
    """指數前收 100，進場當天收盤 100 → 97：當天收盤不可回頭影響早上的決策（舊版 [1, 0]）。"""
    run = getattr(env, engine)
    counts = []
    for close in (100, 97):
        env.feed["^TWII"] = _twii({DAYS[148]: 100, DAYS[149]: 100, DAYS[150]: close})
        counts.append(run(macro=True)["n_trades"])
    assert counts == [1, 1], counts


@pytest.mark.parametrize("engine", ["single", "partial"])
def test_S01_prior_day_close_still_counts(env, engine):
    """訊號日（前一交易日）已收盤的大跌 −3% 仍要能擋下進場；當天收盤怎麼變都一樣。"""
    run = getattr(env, engine)
    counts = []
    for close in (97, 120):
        env.feed["^TWII"] = _twii({DAYS[148]: 100, DAYS[149]: 97, DAYS[150]: close})
        counts.append(run(macro=True)["n_trades"])
    assert counts == [0, 0], counts


def test_S01_margin_change_uses_published_prior_day(env, monkeypatch):
    """融資餘額增減（MI_MARGN 盤後公布）：決策日當天的數字不可用，訊號日的數字才可用。"""
    env.feed["^TWII"] = _twii({DAYS[148]: 100, DAYS[149]: 100, DAYS[150]: 100})
    monkeypatch.setattr(env.bt, "_fetch_margin_chg_map", lambda: {DAYS[150]: -9.0})
    assert env.single(macro=True)["n_trades"] == 1
    monkeypatch.setattr(env.bt, "_fetch_margin_chg_map", lambda: {DAYS[149]: -9.0})
    assert env.single(macro=True)["n_trades"] == 0


def test_S01_missing_signal_day_is_degraded_not_stale(env):
    """指數序列缺訊號日：不可拿更早一天的數字頂替（也不能用當天），視為缺資料（不加減分）並標降級。"""
    env.feed["^TWII"] = _twii({DAYS[147]: 100, DAYS[148]: 96, DAYS[150]: 100})
    r = env.single(macro=True)
    assert r["n_trades"] == 1
    assert r["macro_asof"]["missing_days"] >= 1
    assert "前一交易日" in r["macro_asof"]["rule"]


def test_S01_asof_helper_uses_trading_series_not_calendar():
    """連假：決策日 2025-02-03（一）之前最後一筆是 01-24（五），不是日曆前一天 02-02。"""
    import backtester as bt
    keys = ["2025-01-23", "2025-01-24", "2025-02-03"]
    m = {"2025-01-23": -1.0, "2025-01-24": -4.0, "2025-02-03": 5.0}
    assert bt._asof_prior(m, keys, "2025-02-03", "2025-01-24") == (-4.0, "2025-01-24")
    assert bt._asof_prior(m, keys, "2025-02-03", "2025-01-31") == (None, None)     # 太舊＝缺資料
    assert bt._asof_prior(m, keys, "2025-01-23", "2025-01-22") == (None, None)


# ───────────────────────── S12：放空門檻與週線也只能看前一交易日收盤 ─────────────────────────

def test_S12_short_gate_regime_uses_prior_close(env, monkeypatch):
    env.sig.update(direction="sell", weekly_bias="bearish", adx_bias="bearish")
    env.shares = 2000
    counts = []
    for regime in ({DAYS[149]: True, DAYS[150]: False}, {DAYS[149]: False, DAYS[150]: True}):
        monkeypatch.setattr(env.bt, "_fetch_twii_regime_series", lambda r=regime: r)
        counts.append(env.single(use_short_gates=True, short_research=True)["n_trades"])
    assert counts == [1, 0], counts       # 舊版用當天收盤的 regime：[0, 1]


def _weekly_mondays(last_monday="2025-08-04", n=31):
    end = _dt.date.fromisoformat(last_monday)
    labels = [(end - _dt.timedelta(weeks=k)).isoformat() for k in range(n)][::-1]
    return dict(dates=labels, opens=[100.0] * n, highs=[101.0] * n, lows=[99.0] * n,
                closes=[100.0] * n, volumes=[1000] * n)


def test_S12_weekly_slice_same_across_engines_friday_to_monday(env):
    """週五訊號、週一（2025-08-04）決策：上週（07-28 那週）週五已收完，各引擎都要看得到，且不含本週。"""
    env.sig["len"] = {152}
    env.feed["X"] = _stock(n=153, entry=152)
    env.weekly["X"] = _weekly_mondays()
    env.single(); env.partial(); env.portfolio()
    expect = 30                                    # 31 根週線，去掉進行中的本週
    assert env.weekly_seen == {"single": [expect], "partial": [expect], "portfolio": [expect]}, env.weekly_seen


def test_S12_inprogress_week_bar_never_visible():
    import backtester as bt
    w = _weekly_mondays()
    a = bt._weekly_asof_slice(w, "2025-08-04")
    w["closes"][-1] = 999.0                        # 改本週（尚未走完）那根
    b = bt._weekly_asof_slice(w, "2025-08-04")
    assert a == b and len(a["closes"]) == 30


# ───────────────────────── S02：四條引擎用同一張「可成交」表 ─────────────────────────

BUY_TABLE = [(94, 0), (95, 0), (100, 1), (105, 0), (106, 0)]
SELL_TABLE = [(106, 0), (105, 0), (100, 1), (95, 0), (94, 0)]


@pytest.mark.parametrize("op,n", BUY_TABLE)
def test_S02_entry_agrees_buy(env, op, n):
    env.feed["X"] = _stock(op=op)
    got = {"single": env.single()["n_trades"], "partial": env.partial()["n_trades"],
           "portfolio": env.portfolio()["n_trades"]}
    assert got == {"single": n, "partial": n, "portfolio": n}, got


@pytest.mark.parametrize("op,n", SELL_TABLE)
def test_S02_entry_agrees_sell_mirror(env, monkeypatch, op, n):
    import config
    monkeypatch.setattr(config, "ENABLE_SHORT_SIGNALS", True)      # 只在離線測試裡打開放空
    env.sig.update(direction="sell", weekly_bias="bearish", adx_bias="bearish")
    env.shares = 2000
    env.feed["X"] = _stock(op=op)
    got = {"single": env.single(short_research=True)["n_trades"], "portfolio": env.portfolio()["n_trades"]}
    assert got == {"single": n, "portfolio": n}, got


def test_S02_portfolio_reports_rejection_reason(env):
    env.feed["X"] = _stock(op=94)
    r = env.portfolio()
    assert r["n_trades"] == 0
    assert r["entry_rejections"].get("crossed_stop") == 1


def test_S02_shared_check_reasons():
    import execution as ex
    chk = ex.entry_fill_check
    assert chk("buy", 100, 95, 105) == (True, None)
    assert chk("buy", 95, 95, 105)[1] == "crossed_stop"
    assert chk("buy", 94, 95, 105)[1] == "crossed_stop"
    assert chk("buy", 105, 95, 105)[1] == "past_target"
    assert chk("sell", 100, 105, 95) == (True, None)
    assert chk("sell", 105, 105, 95)[1] == "crossed_stop"
    assert chk("sell", 95, 105, 95)[1] == "past_target"
    for bad in (None, float("nan"), float("inf"), -1, 0):
        assert chk("buy", bad, 95, 105)[1] == "invalid_price"
    assert chk("buy", 100, float("nan"), 105)[1] == "invalid_price"
    assert chk("buy", 100, 95, float("inf"))[1] == "invalid_price"
    lock = {"open": 110, "high": 110, "low": 110, "close": 110}
    assert chk("buy", 110, 95, 120, lock, 100)[1] == "limit_locked"


# ───────────────────────── S03／S10：期末估值、缺價與對帳 ─────────────────────────

def _flat(n, px=50.0):
    return dict(dates=DAYS[:n], opens=[px] * n, highs=[px + 1] * n, lows=[px - 1] * n,
                closes=[px] * n, volumes=[1000] * n)


def test_S03_terminal_reconciliation_missing_last_bar(env):
    """X 最後一天缺 K 棒（最後有效收盤 97），Y 多一天：曲線末值＝期末帳面＝初始＋已實現＋期末估值。"""
    x = env.feed["X"]
    x["closes"][-1], x["lows"][-1] = 97, 96
    env.feed["Y"] = _flat(152)
    r = env.portfolio(("X", "Y"))
    assert r["equity_curve"][-1] == r["final_balance"]
    assert r["initial_balance"] + r["total_pnl_twd"] == r["final_balance"]
    assert r["n_filled_trades"] == 0 and r["n_terminal_valued"] == 1 and r["n_trades"] == 1
    t = r["trades"][-1]
    assert t["terminal_valued"] is True and t["estimated"] == "data_end"
    assert t["valuation_price"] == 97 and t["valuation_date"] == DAYS[151]
    assert t["last_price_date"] == DAYS[150] and t["missing_days"] == 1


def test_S03_missing_days_carry_last_valid_close(env):
    """連缺三日後復牌：缺價那幾天以最後有效收盤估值（不是回到進場價），復牌後只結算一次。"""
    x = _stock(n=158)
    x["closes"][150] = 97; x["lows"][150] = 96
    keep = [i for i in range(158) if i not in (151, 152, 153)]      # 連缺三日（整根不存在）
    x = {k: [v[i] for i in keep] for k, v in x.items()}
    x["lows"][-4] = 90                              # 復牌第一天（DAYS[154]）跌破停損
    x["opens"][-4] = 96
    env.feed["X"] = x
    env.feed["Y"] = _flat(158)
    r = env.portfolio(("X", "Y"))
    eq = dict(zip(r["dates"], r["equity_curve"]))
    import backtester as bt
    mark97 = 500000 + bt.calc_tw_pnl(100, 97, "buy", 999, code="X")
    assert eq[DAYS[151]] == eq[DAYS[153]] == round(mark97, 0)
    assert r["n_trades"] == 1 and r["n_filled_trades"] == 1
    assert r["equity_curve"][-1] == r["final_balance"]


def test_S03_unevaluable_after_long_gap(env):
    env.feed["Y"] = _flat(160)
    r = env.portfolio(("X", "Y"))
    t = r["trades"][-1]
    assert t["terminal_valued"] is True and t["missing_days"] == 9
    assert t["valuation_status"] == "unevaluable"
    assert r["terminal_unevaluable"] == ["X"]
    assert r["equity_curve"][-1] == r["final_balance"]


def test_S03_all_closed_reconciles(env):
    x = _stock(n=153)
    x["highs"][151] = 116                           # 隔天一口氣碰到 TP1～TP3：全部平倉
    env.feed["X"] = x
    r = env.portfolio()
    assert r["n_filled_trades"] == 1 and r["n_terminal_valued"] == 0
    assert r["initial_balance"] + r["total_pnl_twd"] == r["final_balance"] == r["equity_curve"][-1]


def test_S10_last_day_lock_is_estimate_not_fill(env):
    """多單最後一日鎖跌停：期末部位只能估值，不算已成交；曲線仍可見估值。"""
    x = _stock(n=152)
    x["opens"][151] = x["highs"][151] = x["lows"][151] = x["closes"][151] = 89
    env.feed["X"] = x
    r = env.portfolio()
    t = r["trades"][-1]
    assert r["n_filled_trades"] == 0 and t["estimated"] == "locked" and t["terminal_valued"] is True
    assert r["equity_curve"][-1] == r["final_balance"]
    s = env.single()
    ts = s["trades"][-1]
    assert ts["terminal_valued"] is True and ts["estimated"] == "locked"
    assert s["n_filled_trades"] == 0


def test_S10_lock_then_recover_settles_once(env):
    x = _stock(n=154)
    x["opens"][151] = x["highs"][151] = x["lows"][151] = x["closes"][151] = 89
    x["opens"][152], x["highs"][152], x["lows"][152], x["closes"][152] = 88, 90, 85, 86
    env.feed["X"] = x
    r = env.portfolio()
    assert r["n_trades"] == 1 and r["n_filled_trades"] == 1
    assert [l["stage"] for l in r["trades"][-1]["legs"]] == ["stop"]
    assert r["trades"][-1]["legs"][0]["price"] == 88          # 解鎖後以開盤成交，只結算一次


# ───────────────────────── S04：命中目標與扣費獲利分開 ─────────────────────────

def test_S04_after_cost_win(env):
    env.feed["X"] = _stock(op=104.9)
    r = env.single()
    assert r["n_trades"] == 1 and r["total_pnl_twd"] < 0
    assert r["win_rate"] == 100.0 and r["target_hit_rate"] == 100.0       # 舊口徑保留
    assert r["net_win_rate"] == 0.0
    assert (r["n_net_win"], r["n_net_loss"], r["n_flat"], r["net_win_denominator"]) == (0, 1, 0, 1)
    assert r["metrics_version"] == env.bt.RESULT_SCHEMA


def test_S04_net_stats_helper_flat_terminal_and_zero_denominator():
    import backtester as bt
    trades = [{"pnl_twd": 10, "result": "tp1"}, {"pnl_twd": 0, "result": "sl"},
              {"pnl_twd": -5, "result": "tp1"}, {"pnl_twd": 50, "result": "forced_close", "terminal_valued": True}]
    s = bt._net_outcome_stats(trades)
    assert (s["n_net_win"], s["n_net_loss"], s["n_flat"], s["n_terminal_valued"]) == (1, 1, 1, 1)
    assert s["net_win_denominator"] == 3 and s["net_win_rate"] == 33.3
    assert bt._net_outcome_stats([])["net_win_rate"] is None                       # 零分母顯示「—」
    assert bt._net_outcome_stats([trades[-1]])["net_win_rate"] is None


def test_S04_fields_present_in_all_engines(env):
    for r in (env.single(), env.partial(), env.portfolio()):
        for k in ("target_hit_rate", "net_win_rate", "n_net_win", "n_net_loss", "n_flat",
                  "n_terminal_valued", "net_win_denominator", "metrics_version"):
            assert k in r, k


# ───────────────────────── S05：借券費從實際成交日起算 ─────────────────────────

def _short_case(env, n, exit_bar=None):
    env.sig.update(direction="sell", weekly_bias="bearish", adx_bias="bearish", len={152})
    env.shares = 2000
    x = _stock(n=n, entry=152)                      # 訊號日 08-01（五），08-04（一）開盤成交
    if exit_bar is not None:
        x["highs"][exit_bar] = 106                  # 碰到停損 105
    env.feed["X"] = x


def test_S05_borrow_from_fill_date_single(env):
    import backtester as bt
    _short_case(env, 156, exit_bar=154)             # 08-06（三）停損出場
    r = env.single(short_research=True)
    t = r["trades"][-1]
    assert t["pnl_twd"] == bt.calc_tw_pnl(100, 105, "sell", 2000, days_held=2, code="X")
    assert (t["signal_at"], t["filled_at"], t["borrow_start"], t["expiry_anchor"]) == (DAYS[151], DAYS[152], DAYS[152], DAYS[151])


def test_S05_same_day_close_has_zero_borrow(env):
    import backtester as bt
    _short_case(env, 156, exit_bar=152)
    t = env.single(short_research=True)["trades"][-1]
    assert t["pnl_twd"] == bt.calc_tw_pnl(100, 105, "sell", 2000, days_held=0, code="X")


def test_S05_terminal_short_reconciles(env):
    _short_case(env, 156)
    r = env.single(short_research=True)
    assert r["equity_curve"][-1] == r["final_balance"]


def test_S05_portfolio_borrow_from_fill(env, monkeypatch):
    import config
    import backtester as bt
    monkeypatch.setattr(config, "ENABLE_SHORT_SIGNALS", True)
    _short_case(env, 156, exit_bar=154)
    r = env.portfolio()
    leg = r["trades"][-1]["legs"][0]
    assert leg["pnl"] == bt.calc_tw_pnl(100, 105, "sell", 2000, days_held=2, code="X")
    assert r["trades"][-1]["borrow_start"] == DAYS[152]


def test_S05_staged_position_default_unchanged():
    """影子追蹤沿用舊介面（不給 borrow_start）時，行為完全不變。"""
    import execution as ex
    import backtester as bt
    p = ex.StagedPosition(100, 105, 95, 90, 85, "sell", 3000, "2025-08-01", bt._pnl_for("X"), 60)
    leg = p.force_close({"bar_date": "2025-08-06", "open": 100, "high": 101, "low": 99, "close": 100})
    assert leg["pnl"] == bt.calc_tw_pnl(100, 100, "sell", 3000, days_held=5, code="X")
    p2 = ex.StagedPosition(100, 105, 95, 90, 85, "sell", 3000, "2025-08-01", bt._pnl_for("X"), 60,
                           borrow_start="2025-08-04")
    leg2 = p2.force_close({"bar_date": "2025-08-06", "open": 100, "high": 101, "low": 99, "close": 100})
    assert leg2["pnl"] == bt.calc_tw_pnl(100, 100, "sell", 3000, days_held=2, code="X")


# ───────────────────────── S06：報酬率分母明示 ─────────────────────────

def test_S06_pre_exit_return_same_basis_for_forced_close(env):
    r = env.single()                                 # 進場後一直沒出場 → 期末估值
    t = r["trades"][-1]
    pre = r["final_balance"] - t["pnl_twd"]
    assert t["return_pre_exit_pct"] == round(t["pnl_twd"] / pre * 100, 2)
    assert t["return_on_notional_pct"] == round(t["pnl_twd"] / (100 * 999) * 100, 2)


def test_S06_helper_edge_cases():
    import backtester as bt
    assert bt._ret_pct(10000, 100000) == 10.0
    assert bt._ret_pct(-10000, 100000) == -10.0
    assert bt._ret_pct(5, 0) is None and bt._ret_pct(5, -1) is None and bt._ret_pct(5, 1e-12) is None


# ───────────────────────── S07：非有限權益不得得到評級 ─────────────────────────

@pytest.mark.parametrize("curve,pos", [([100, float("nan"), 100], 1), ([100, float("inf")], 1),
                                       ([100, float("-inf"), 100], 1), ([100, None, 100], 1)])
def test_S07_nonfinite_equity_invalid(curve, pos):
    import backtester as bt
    m = bt.calc_performance_metrics(curve)
    assert m["valid"] is False and m["invalid_index"] == pos and "非有限" in m["reason"]
    json.dumps(m, allow_nan=False)


def test_S07_zero_negative_constant_normal():
    import backtester as bt
    assert bt.calc_performance_metrics([100, 0])["valid"] is False
    assert bt.calc_performance_metrics([100, -5])["valid"] is False
    c = bt.calc_performance_metrics([100, 100, 100])
    assert c["valid"] is True and c["max_drawdown"] == 0
    n = bt.calc_performance_metrics([100, 110, 99])
    assert n["valid"] is True and n["max_drawdown"] == 10.0
    for m in (c, n):
        json.dumps(m, allow_nan=False)


def test_S07_nan_bar_does_not_poison_equity(env):
    x = _stock(n=153)
    for k in ("highs", "lows", "closes"):
        x[k][151] = float("nan")
    env.feed["X"] = x
    r = env.single()
    assert all(math.isfinite(v) for v in r["equity_curve"])
    json.dumps(r, allow_nan=False)
    rp = env.partial()
    assert all(math.isfinite(v) for v in rp["equity_curve"])


def test_S07_bar_ok_rejects_infinite():
    import execution as ex
    assert not ex.bar_ok({"high": float("inf"), "low": 1, "close": 2})


def test_S07_nonfinite_result_kept_out_of_leaderboard(env, monkeypatch):
    real = env.bt.backtest_symbol_tw

    def fake(t, **kw):
        if t == "BAD":
            return {"ticker": "BAD", "n_trades": 1, "equity_curve": [100, float("nan")], "sharpe": 0,
                    "return_pct": float("nan"), "win_rate": 0, "max_drawdown": 0, "total_pnl_twd": 0, "grade": "優"}
        return real(t, initial_balance=500000, daily_override=env.feed[t], weekly_override={}, use_short_gates=False)
    monkeypatch.setattr(env.bt, "backtest_symbol_tw", fake)
    r = env.bt.run_full_backtest_tw(["X", "BAD"])
    assert [x["ticker"] for x in r["leaderboard"]] == ["X"]
    items = {i["ticker"]: i for i in r["coverage"]["items"]}
    assert items["BAD"]["status"] == "failed" and "非有限" in items["BAD"]["reason"]
    json.dumps(r, allow_nan=False)


# ───────────────────────── S08：暖身不足≠零報酬 ─────────────────────────

@pytest.mark.parametrize("n,status", [(59, "insufficient"), (60, "insufficient"), (100, "insufficient"),
                                      (130, "insufficient"), (131, "no_signal"), (151, "ok")])
def test_S08_three_states(env, n, status):
    env.feed["X"] = _stock(n=n, entry=min(150, n - 1))
    r = env.single()
    assert r.get("status") == status, r.get("status")
    if status == "insufficient":
        assert "error" in r and r["required_bars"] == 131


def test_S08_batch_excludes_insufficient_from_average(env):
    env.feed["A"] = _stock(n=100, entry=99)                  # 資料不足
    env.feed["B"] = _stock(n=131)                  # 可交易但無訊號
    env.feed["C"] = _stock()                       # 有成交
    env.feed["D"] = RuntimeError("抓取失敗")
    r = env.bt.run_full_backtest_tw(["A", "B", "C", "D"])
    cov = r["coverage"]
    assert (cov["requested"], cov["processed"], cov["succeeded"], cov["insufficient"], cov["failed"]) == (4, 4, 2, 1, 1)
    st = {i["ticker"]: i["status"] for i in cov["items"]}
    assert st == {"A": "insufficient", "B": "no_signal", "C": "ok", "D": "failed"}
    c = next(x for x in r["details"] if x["ticker"] == "C")
    assert r["avg_return_pct"] == round((0 + c["return_pct"]) / 2, 2)


# ───────────────────────── S09：同組比較用共同樣本 ─────────────────────────

def test_S09_comparison_uses_common_sample(env, monkeypatch):
    def fake(t, use_macro_overlay=False, **kw):
        if t == "B" and use_macro_overlay:
            return {"error": "B 取價失敗"}
        ret = {"A": (1.0, 3.0), "B": (50.0, 0.0), "C": (2.0, 4.0)}[t][1 if use_macro_overlay else 0]
        return {"ticker": t, "n_trades": 1, "n_wins": 1, "n_losses": 0, "win_rate": 100.0, "return_pct": ret,
                "sharpe": 1.0, "max_drawdown": 1.0, "total_pnl_twd": 1, "grade": "良", "status": "ok",
                "equity_curve": [1, 1], "by_direction": {}}
    monkeypatch.setattr(env.bt, "backtest_symbol_tw", fake)
    r = env.bt.run_comparison_backtest_tw(["A", "B", "C"])
    cs = r["comparison"]["common_sample"]
    assert cs["tickers"] == ["A", "C"]
    assert cs["avg_return_pct_delta"] == round((3 + 4) / 2 - (1 + 2) / 2, 2)
    assert cs["only_before"] == ["B"] and cs["only_after"] == []
    assert r["baseline"]["coverage"]["succeeded"] == 3 and r["overlay"]["coverage"]["succeeded"] == 2
    assert r["comparison"]["avg_return_pct_delta"] == round(3.5 - (53 / 3), 2)       # 舊欄位原值保留（全樣本）


# ───────────────────────── S11：Walk-forward 分列有成交窗 ─────────────────────────

def test_S11_walk_forward_active_windows(env, monkeypatch):
    import signal_engine as se
    n = 240
    closes = [100 + k * 1e-4 for k in range(n)]
    x = dict(dates=DAYS[:n], opens=[100.0] * n, highs=[c + .5 for c in closes], lows=[c - .5 for c in closes],
             closes=closes, volumes=[1000] * n)
    x["highs"][181] = 106                            # 第 2 窗：進場當天就碰 TP1（勝）
    x["lows"][211] = 94                              # 第 3 窗：進場當天停損（敗）
    env.feed["X"] = x

    def sig(tf, **kw):
        k = round((tf["daily"]["closes"][-1] - 100) / 1e-4)
        if k in (180, 210):
            return dict(direction="buy", score=80, weekly_bias="bullish", adx_value=60, vol_ratio=3)
        return {"direction": "none"}
    monkeypatch.setattr(se, "check_multi_timeframe_tw", sig)
    r = env.bt.walk_forward_backtest_tw("X")
    assert [w["n_trades"] for w in r["window_results"]] == [0, 1, 1]
    assert r["stability"] == 33.3                    # 舊指標保留（無交易窗算落敗）
    assert r["n_active_windows"] == 2 and r["active_window_ratio"] == 66.7
    assert r["active_window_pass_rate"] == 50.0
    assert "固定規則分窗檢驗" in r["stability_basis"]
    assert [w["n_closed"] for w in r["window_results"]] == [0, 1, 1]
    assert [w["closed_win_rate"] for w in r["window_results"]] == [None, 100.0, 0.0]
    assert r["wf_metrics_version"] == env.bt.WF_METRICS_VERSION == "2026-12-24"


def test_wf_only_terminal_valued_trade_is_not_active_1224(env, monkeypatch):
    """2026-12-24 第一批（路線圖 02 節 P0 重現案例）：唯一一筆是期末浮盈、未成交平倉 → 活躍窗 0、勝率空值，
    與 net_win_rate（無分母）一致；舊欄位 win_rate／stability／overall_win_rate 原值保留。"""
    import signal_engine as se
    n = 240
    closes = [100 + k * 1e-4 for k in range(n)]
    x = dict(dates=DAYS[:n], opens=[100.0] * n, highs=[c + .5 for c in closes], lows=[c - .5 for c in closes],
             closes=closes, volumes=[1000] * n)
    for k in range(231, n):                          # 第 3 窗末段小漲、不碰停損也不碰 TP1 → 期末估值浮盈
        x["closes"][k] = x["closes"][k] + 1.0
    env.feed["X"] = x

    def sig(tf, **kw):
        k = round((tf["daily"]["closes"][-1] - 100) / 1e-4)
        if k == 225:
            return dict(direction="buy", score=80, weekly_bias="bullish", adx_value=60, vol_ratio=3)
        return {"direction": "none"}
    monkeypatch.setattr(se, "check_multi_timeframe_tw", sig)
    r = env.bt.walk_forward_backtest_tw("X")
    w3 = r["window_results"][-1]
    assert w3["n_trades"] == 1 and w3["n_valued"] == 1 and w3["n_closed"] == 0
    assert w3["win_rate"] == 100.0 and w3["closed_win_rate"] is None          # 舊口徑原值保留；新口徑空值
    assert r["n_active_windows"] == 0 and r["active_window_pass_rate"] is None
    assert r["net_win_rate"] is None and r["n_terminal_valued"] == 1
    assert r["overall_win_rate"] == 100.0                                       # 舊欄位不改


def test_wf_stability_reads_old_cached_windows_1224():
    import backtester as bt
    old = [{"window": 1, "n_trades": 2, "win_rate": 50.0}, {"window": 2, "n_trades": 0, "win_rate": 0.0}]
    s = bt._wf_stability(old)                       # 12/24 前的結果沒有 n_closed：照舊口徑算，不出錯
    assert s["n_active_windows"] == 1 and s["active_window_pass_rate"] == 100.0


# ───────────────────────── U04：分類來源由實際計算產生 ─────────────────────────

def test_U04_attributes_source_counts_and_no_contradiction(env):
    r = env.portfolio()
    src = r["attributes_source"]
    assert src["size_asof"] == 1 and src["size_fallback"] == 0
    assert not any("取自『現在』" in s for s in r["limitations"])
    assert "1" in r["attributes_asof"]


def test_U04_fallback_counted(env):
    x = _stock()
    x["volumes"] = [None] * 151
    env.feed["X"] = x
    r = env.portfolio()
    assert r["attributes_source"]["size_fallback"] == 1


def test_U04_asof_size_cases(monkeypatch):
    import backtester as bt
    import stock_universe as su
    c, v = [100.0] * 30, [1000] * 30
    assert bt._asof_size(c, v, 25)[1] == 1000
    assert bt._asof_size(c, [None] * 25 + [1000] * 5, 25) == ("中型股", None)
    assert bt._asof_size(c, v, 25, "ETF") == ("ETF", 1000)
    monkeypatch.setattr(su, "_classify_size", lambda *a: 1 / 0)
    assert bt._asof_size(c, v, 25, "小型股") == ("小型股", None)
    assert bt._asof_size(c, v, 25, "小型股", detail=True)[2] == "fallback_error"


# ───────────────────────── 介面約定：B03 空清單、coverage、版本常數 ─────────────────────────

BATCH_FUNCS = ["run_full_backtest_tw", "portfolio_backtest_tw", "run_comparison_backtest_tw",
               "run_full_backtest_tw_partial", "run_factor_ablation_tw", "run_short_gate_validation_tw",
               "run_short_gate_validation_tw_period"]


@pytest.mark.parametrize("fn", BATCH_FUNCS)
def test_B03_explicit_empty_list_is_not_tw50(env, monkeypatch, fn):
    def boom(*a, **k):
        raise AssertionError("不可偷偷換成台灣 50")
    monkeypatch.setattr(env.bt, "_tw50_targets", boom)
    r = getattr(env.bt, fn)([])
    assert r["error"] == "來源無資料：股票清單是空的"
    assert r["coverage"]["requested"] == 0 and r["coverage"]["items"] == []


def test_B03_none_uses_default(env, monkeypatch):
    monkeypatch.setattr(env.bt, "_tw50_targets", lambda *a, **k: ["X"])
    r = env.bt.portfolio_backtest_tw(None)
    assert r["coverage"]["requested"] == 1 and r["n_trades"] == 1


def test_coverage_portfolio(env):
    env.feed["Z"] = _stock(n=100, entry=99)
    env.feed["W"] = RuntimeError("連線失敗")
    r = env.portfolio(("X", "Z", "W"))
    cov = r["coverage"]
    assert (cov["requested"], cov["processed"], cov["succeeded"], cov["insufficient"], cov["failed"]) == (3, 3, 1, 1, 1)
    assert {i["ticker"]: i["status"] for i in cov["items"]} == {"X": "ok", "Z": "insufficient", "W": "failed"}


def test_version_constants():
    import backtester as bt, execution as ex, costs
    import strategy_version as sv
    assert bt.RESULT_SCHEMA == ex.EXECUTION_VERSION == "2026-12-20"
    assert costs.COST_VERSION == "2026-12-31"          # 12/31 B5／B6：債券 ETF 稅率與分批最低手續費
    assert "RESULT_SCHEMA" not in str(getattr(sv, "_TRACKED", ""))
