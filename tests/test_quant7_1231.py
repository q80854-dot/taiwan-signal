"""12/31 站主核准的七項量化修正（OWNER-1231-QUANT7，B1–B7）。每項都比對修正前後的行為，合成資料，不連外網。"""
import itertools

import pytest


# ── B1 同分時名單固定 ──
def _sig(code, score=80, chase=0, sector="鋼鐵業"):
    return {"id": code, "ticker": code + ".TW", "code": code, "name": code, "direction": "buy", "score": score,
            "chase_pen": chase, "current_price": 100., "entry_price": 100., "stop_loss": 95., "tp1": 110.,
            "suggested_shares": 10, "risk_twd": 50., "sector": sector}


@pytest.fixture
def rank(monkeypatch):
    import fundamentals
    from scanner import TWScanEngine
    monkeypatch.setattr(fundamentals, "fetch_monthly_revenue_map", lambda *a, **k: {})
    return lambda sigs: [x["code"] for x in TWScanEngine()._filter_and_rank(
        [dict(s) for s in sigs], {"market_status": "normal"}, active_tickers=set(), active_positions=[])]


def test_b1_same_list_for_every_completion_order(rank):
    """四檔同分、兩個產業：不管哪個執行緒先完成，留下的代號與順序都一樣。"""
    sigs = [_sig("9991"), _sig("9992"), _sig("9996", sector="航運業"), _sig("9997", sector="航運業")]
    got = {tuple(rank(p)) for p in itertools.permutations(sigs)}
    assert got == {("9991", "9996")}


def test_b1_scores_still_decide_first(rank):
    """代號只在同分時才用到：分數（扣追高）較高的仍排前面，代號大也一樣。"""
    a, b, c = _sig("9991", 80), _sig("9997", 90, sector="航運業"), _sig("9996", 95, chase=10, sector="水泥工業")
    d = _sig("9999", 81)                                 # 與 9991 同產業、分數高 1 分：留 9999
    for p in itertools.permutations([a, b, c, d]):
        assert rank(p) == ["9997", "9996", "9999"]


def test_b1_single_sector_fallback_is_also_fixed(rank):
    """產業資料整批缺漏時不去重、直接排序，同分也依代號。"""
    sigs = [_sig(c, sector="其他") for c in ("9994", "9992", "9993")]
    assert {tuple(rank(p)) for p in itertools.permutations(sigs)} == {("9992", "9993", "9994")}


# ── B5 債券 ETF 證交稅 ──
def test_b5_tax_rate_by_code_and_sell_date():
    from config import sell_tax_rate as t
    assert t("00679B", "2016-12-31") == 0.001 and t("00679B", "2017-01-01") == 0
    assert t("00679B.TWO", "2036-12-31") == 0 and t("00679B", "2037-01-01") == 0.001
    assert t("00980D", "2026-12-31") == 0.001 and t("00980D.TW", "2027-01-01") == 0 and t("00980D", "2037-01-01") == 0.001
    # 認不出或無法確認適用的一律維持原稅率：沒有日期、日期看不懂、槓桿、反向、期貨、主動式股票、一般 ETF、格式不符
    for code in ("00679B", "00680L", "00681R", "00763U", "00981A", "0050", "0056", "00B", "006791B", "00ABCB", "00679b"):
        for on in ((None, "", "近日") if code == "00679B" else ("2026-12-30", "2027-06-01")):
            assert t(code, on) == 0.001, (code, on)
    assert t("2330", "2026-12-30") == t(None, "2026-12-30") == 0.003


def test_b5_config_hash_unchanged():
    import strategy_version
    assert strategy_version.config_hash().startswith("f233cd85a876")
    assert "BOND_ETF_TAX_FREE" not in strategy_version._TRACKED


def test_b5_settlement_uses_sell_day():
    """做多看出場日、放空看進場日；股票與沒給日期的舊呼叫方式數字不變。"""
    import backtester as bt
    import costs
    kw = dict(open_date="2026-12-30", exit_date="2027-01-05")
    old = costs.trade_cost(40, 41, "buy", 10000, 0, "00980D")
    new = costs.trade_cost(40, 41, "buy", 10000, 0, "00980D", **kw)
    assert new["sell_tax"] == 0 and round(new["net"] - old["net"], 6) == round(old["sell_tax"], 6) == round(41 * .999 * 10000 * .001, 6)
    assert costs.trade_cost(40, 41, "sell", 10000, 0, "00980D", **kw)["sell_tax"] == pytest.approx(40 * .999 * 10000 * .001)
    assert bt.calc_tw_pnl(100, 110, "buy", 1000, code="2330", **kw) == bt.calc_tw_pnl(100, 110, "buy", 1000, code="2330")


# ── B6 分批出場最低手續費 ──
def _bars():
    return [{"bar_date": f"2026-12-0{i}", "open": o, "high": h, "low": l, "close": c}
            for i, (o, h, l, c) in enumerate([(100, 101, 99, 100), (100, 106, 100, 105), (105, 111, 105, 110), (110, 117, 109, 116)], 1)]


def test_b6_entry_minimum_fee_charged_once(monkeypatch):
    """小額部位三腿：進場最低費由收三次改成一次；手續費超過最低費的部位，數字與舊算法一元不差。"""
    import backtester as bt
    import config
    monkeypatch.setattr(config, "MIN_COMMISSION", 20)          # 放大最低費，差額才看得出來
    a = (_bars(), 100, 95, 105, 110, 115, "buy")

    def run(shares, legacy=False):
        fn = bt._pnl_for("2330")
        if legacy:
            fn.order_aware = False
        monkeypatch.setattr(bt, "_pnl_for", lambda code: fn)
        try:
            return bt.simulate_staged_exit(*a, shares, "2026-11-30", expire_days=60, code="2330")
        finally:
            monkeypatch.undo()
            monkeypatch.setattr(config, "MIN_COMMISSION", 20)
    small, small_old = run(30), run(30, legacy=True)
    assert [l["stage"] for l in small["legs"]] == ["tp1", "tp2", "tp3"] and small["result"] == small_old["result"]
    assert small["pnl"] - small_old["pnl"] == pytest.approx(40, abs=2)      # 少收兩次 20 元（逐腿取整誤差）
    big, big_old = run(90000), run(90000, legacy=True)
    assert big["pnl"] == big_old["pnl"]


@pytest.mark.parametrize("d", ["buy", "sell"])
def test_b6_legs_sum_to_staged_order_cost(d):
    """逐腿加總＝costs.staged_trade_cost（進場一筆、每一出場腿各一筆）。"""
    import costs
    legs = [{"price": p, "shares": n, "days_held": k} for p, n, k in ((52, 7, 3), (54, 7, 5), (50, 9, 9))]
    r = {"min_fee": 20}
    whole = costs.staged_trade_cost(50, legs, d, "2330", rates=r)
    parts = [costs.trade_cost(50, l["price"], d, l["shares"], l["days_held"], "2330", rates=r, order_shares=23) for l in legs]
    assert sum(p["net"] for p in parts) == pytest.approx(whole["net"])
    assert {p["cost_version"] for p in parts} == {whole["cost_version"]}
    assert costs.trade_cost(50, 52, d, 23, 3, "2330")["cost_version"] == "cost-sized-v1"      # 一次出清：算法與版本不變


def test_b6_custom_pnl_fn_keeps_old_signature():
    import execution
    sim = execution.simulate_staged_exit(_bars(), 100, 95, 105, 110, 115, "buy", 30, "2026-11-30",
                                         pnl_fn=lambda e, x, d, s, days_held=0: (x - e) * s)
    assert sim["pnl"] == 300


def test_b6_new_settlement_is_stamped_and_closed_rows_untouched():
    import json

    import costs
    from state_store import store
    for i in ("q7-new", "q7-old"):
        store.save_signal(dict(_sig("2330"), id=i, tp2=120., tp3=130.))
    with store._conn() as c:
        c.execute("UPDATE signals SET status='closed', pnl_twd=123, raw_json='{}' WHERE id='q7-old'")
    assert store.update_signal_result("q7-new", "tp1", 110, 50, 1, exit_date="2026-12-31")
    assert not store.update_signal_result("q7-old", "tp1", 110, 50, 1, exit_date="2026-12-31")
    with store._conn() as c:
        got = {r["id"]: dict(r) for r in c.execute("SELECT id,pnl_twd,raw_json FROM signals WHERE id IN ('q7-new','q7-old')").fetchall()}
        c.execute("DELETE FROM signals WHERE id IN ('q7-new','q7-old')")
    assert json.loads(got["q7-new"]["raw_json"])["cost_version"] == costs.COST_VERSION == "2026-12-31"
    assert got["q7-old"]["pnl_twd"] == 123 and got["q7-old"]["raw_json"] == "{}"


# ── B2 影子主口徑＝正式未成交規則 ──
def _days(n, start="2026-11-16"):
    import datetime as dt
    d, out = dt.date.fromisoformat(start), []
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += dt.timedelta(1)
    return out


def _lrow(day, r, kind="candidate", gap=0.0, **kw):
    """進場 100、停損 95、目標 1 107.5；gap＝開盤相對規劃進場價（%）。"""
    return dict(dict(bar_date=day, ticker="T", kind=kind, direction="buy", status="closed", sent=0, score=80, r_multiple=r,
                     result="sl" if r < 0 else "tp1", r10=None, champion_r=r, champion_status="final", champion_exit_date=None,
                     size_cat="中", bars_held=2, mae_r=-.5, mfe_r=.6, tp1_before_sl=0, entry=100.0, stop=95.0, tp1=107.5,
                     gap_pct=gap, exit_price=None, plan_fillable=None, f={"weekly_bias": "bullish"}), **kw)


def test_b2_same_rule_as_formal_signals():
    import execution
    import shadow
    for gap, stored, want in ((0, None, True), (8, None, False), (-6, None, False), (0, 0, False), (8, 1, True), (None, None, True)):
        r = _lrow("2026-11-16", 1.0, gap=gap, plan_fillable=stored)
        assert shadow.counts_as_filled(r) is want, (gap, stored)
        if gap is not None and stored is None:
            assert execution.entry_fill_check("buy", 100 * (1 + gap / 100), 95.0, 107.5)[0] is want
    info = shadow.fill_rule_info([_lrow("d", 1), _lrow("d", 1, gap=8), _lrow("d", 1, gap=None)])
    assert (info["n_total"], info["n_excluded"], info["n_unknown"]) == (3, 1, 1)


def test_b2_learning_report_main_and_legacy_side_by_side(monkeypatch):
    import learning as G
    d = _days(12)
    rows = [_lrow(x, 1.0) for x in d[:8]] + [_lrow(x, -1.0, gap=-6.0) for x in d[8:]]
    monkeypatch.setattr(G, "_rows", lambda: rows)
    out, k = G.build_report(), "候選（全部，含沒發出的）"
    assert (out["groups"][k]["n"], out["groups"][k]["avg_r"]) == (8, 1.0)
    assert (out["fill_v1"]["groups"][k]["n"], out["fill_v1"]["groups"][k]["avg_r"]) == (12, round(4 / 12, 3))
    assert out["fill_rule"]["n_excluded"] == 4 and out["fill_rule"]["version"] == "fill-v2-2026-12-31"
    assert out["progress"]["closed_candidates"] == 12                      # 筆數是全部紀錄，不變
    s = G.score_calibration()
    assert s["overall"]["n"] == 8 and s["fill_v1"]["overall"]["n"] == 12


def test_b2_experiments_endpoint_uses_new_rule_and_keeps_old():
    import experiments as ex
    rows = [_lrow(x, v, kind="rejected", gap=g, ticker=f"T{j}{v}", f={"reject": "long_score"})
            for x in _days(60) for j in range(5) for v, g in ((0.4, 0.0), (-3.0, -6.0))]
    o = ex.evaluate_blocked("E06", rows)["oos"]
    assert (o["n_final"], o["avg_r"]) == (300, 0.4) and o["fill_rule"] == {"version": "fill-v2-2026-12-31", "n_excluded": 300}
    assert (o["fill_v1"]["n"], o["fill_v1"]["estimate"], o["fill_v1"]["verdict"]) == (600, -1.3, "not_supported")
    f = ex.evaluate("E01", [dict(r, kind="candidate", f={"sentiment": 60}) for r in rows])["oos"]
    assert (f["n_kept"], f["fill_v1"]["n"]) == (300, 600)


def test_b2_challenger_weekly_and_winrate(monkeypatch):
    import weekly_review
    import winrate_diag as W
    import challenger
    import shadow
    from state_store import store
    d = _days(30)
    rows = [_lrow(x, 1.0, sent=1) for x in d] + [_lrow(x, -1.0, gap=-6.0, sent=1) for x in d]
    assert weekly_review.performance(rows)["recent_avg_r"] == 1.0
    w = W.build(rows)
    assert (w["groups"]["sent"]["n"], w["groups"]["sent"]["win_rate"]) == (30, 100.0)
    assert (w["fill_v1"]["sent"]["n"], w["fill_v1"]["sent"]["win_rate"], w["sent_detail"]["n_unfillable"]) == (60, 50.0, 30)
    monkeypatch.setattr(challenger, "_ready", False); monkeypatch.setattr(shadow, "_ready", False)   # 別的測試在自己的暫存庫建過表
    challenger.ensure_table()
    shadow.ensure_table()
    with store._conn() as c:
        c.execute("DELETE FROM challenger_signals WHERE strategy='q7'")
        for i, (r, ok) in enumerate(((1.0, 1), (-2.0, 0))):
            c.execute("INSERT INTO challenger_signals (strategy,model_version,bar_date,ticker,direction,status,champion_r,plan_fillable) "
                      "VALUES ('q7','v','2031-02-03',?,'buy','closed',?,?)", (f"Q{i}", r, ok))
    try:
        s = challenger.summary("q7")["q7"]
        assert (s["closed"], s["avg_r"], s["fill_v1"]["closed"], s["fill_v1"]["avg_r"]) == (1, 1.0, 2, -0.5)
        assert s["by_version"]["v"]["n_unfillable"] == 1 and s["rows"] == 2
    finally:
        with store._conn() as c:
            c.execute("DELETE FROM challenger_signals WHERE strategy='q7'")


def test_b2_cohort_and_overview_do_not_rewrite_rows(monkeypatch):
    import shadow
    from state_store import store
    monkeypatch.setattr(shadow, "_ready", False)
    shadow.ensure_table()
    vals = [("Q7A.TW", 1.0, 0.0), ("Q7B.TW", -3.0, -6.0)]
    with store._conn() as c:
        c.execute("DELETE FROM shadow_signals WHERE ticker LIKE ?", ("Q7%",))
        for t, r, g in vals:
            c.execute("INSERT INTO shadow_signals (bar_date,ticker,code,kind,direction,status,entry,stop,tp1,gap_pct,r_multiple,champion_r,"
                      "champion_status,config_ver) VALUES ('2031-02-03',?,?,'candidate','buy','closed',100,95,107.5,?,?,?,'final','q7ver')",
                      (t, t[:3], g, r, r))
        before = [dict(x) for x in c.execute("SELECT * FROM shadow_signals WHERE ticker LIKE ? ORDER BY ticker", ("Q7%",)).fetchall()]
    try:
        v = next(x for x in shadow.cohort_report()["by_config_ver"] if x["config_ver"] == "q7ver")
        assert (v["champion_final"], v["champion_avg_r"], v["champion_final_fill_v1"], v["champion_avg_r_fill_v1"]) == (1, 1.0, 2, -1.0)
        e = next(x for x in shadow.overview()["champion_edge"] if x["direction"] == "buy")
        assert e["fill_v1"]["n"] - e["n"] >= 1
        with store._conn() as c:
            after = [dict(x) for x in c.execute("SELECT * FROM shadow_signals WHERE ticker LIKE ? ORDER BY ticker", ("Q7%",)).fetchall()]
        assert before == after
    finally:
        with store._conn() as c:
            c.execute("DELETE FROM shadow_signals WHERE ticker LIKE ?", ("Q7%",))


def test_b5_shadow_settlement_records_cost_version():
    import costs
    import shadow
    f, v = shadow._champion_fields({"status": "final", "r": 0.5, "exit_date": "2026-12-31"})
    assert "champion_cost_ver=?" in f and costs.COST_VERSION in v
    old = shadow._shadow_staged_pnl_factory("00679B")(40, 41, "buy", 3000)
    new = shadow._shadow_staged_pnl_factory("00679B")(40, 41, "buy", 3000, exit_date="2026-12-31")
    assert new - old == pytest.approx(41 * .999 * 3000 * .001)


# ── B3 supported 另須區塊區間 ──
def _blocked(vals_by_day, hold_to=None):
    return [_lrow(x, v, kind="rejected", ticker=f"T{j}", champion_exit_date=hold_to and hold_to(i), f={"reject": "long_score"})
            for i, (x, vs) in enumerate(vals_by_day) for j, v in enumerate(vs)]


def test_b3_supported_needs_block_interval_above_zero():
    """前半段大賺、後半段小賠：把每天當獨立時成立；考慮持有期重疊後區間含 0 → 不再是 supported。"""
    import experiments as ex
    d = _days(60)
    o = ex.evaluate_blocked("E06", _blocked([(x, [1.2 if (i // 15) % 2 == 0 else -0.45] * 5) for i, x in enumerate(d)]))["oos"]
    assert o["avg_r_ci95"][0] > ex.MIN_EFFECT_R and o["overlap"]["ci95"][0] <= 0
    assert (o["verdict"], o["verdict_before_block"], o["fill_v1"]["verdict"]) == ("overlap_unconfirmed", "supported", "supported")
    assert o["overlap"]["used_in_verdict"] is True and "重疊" in o["verdict_note"]
    ok = ex.evaluate_blocked("E06", _blocked([(x, [0.4] * 5) for x in d]))["oos"]
    assert ok["verdict"] == "supported" and "verdict_before_block" not in ok


def test_b3_gate_only_downgrades():
    import experiments as ex
    for v in ("supported", "fragile", "not_supported", "inconclusive", "insufficient", "tail_dependent"):
        for ci in ([None, None], [-0.1, 0.5], [0.0, 0.5], [0.1, 0.5]):
            o = ex._block_gate({"window": "oos", "verdict": v, "verdict_note": "n", "overlap": {"ci95": ci, "segments": 2}})
            assert o["verdict"] == (v if v != "supported" or (ci[0] or 0) > 0 else "overlap_unconfirmed")


# ── B4 晉升需 AUC 差的區間下緣 > 0 ──
def test_b4_gate_reasons():
    import learning_model as lm
    d = lambda lo, hi: {"diff": 0.03, "ci95": [lo, hi]}
    assert lm._ci_gate({"vs_rule": d(0.01, 0.05)}, False) == []
    assert len(lm._ci_gate({"vs_rule": d(-0.01, 0.05)}, False)) == 1
    assert len(lm._ci_gate({"vs_rule": d(0.01, 0.05)}, True)) == 1                         # 有現任卻沒有現任的區間
    assert lm._ci_gate({"vs_rule": d(0.01, 0.05), "vs_champion": d(0.0001, 0.1)}, True) == []
    assert len(lm._ci_gate({"vs_rule": d(None, None)}, False)) == 1 and len(lm._ci_gate({"ok": False}, False)) == 1


@pytest.mark.parametrize("ci,ok", [([0.01, 0.2], True), ([-0.01, 0.2], False), ([None, None], False)])
def test_b4_recommendation_follows_interval(monkeypatch, ci, ok):
    """點估計勝過 0.01 但區間含 0（或算不出來）時，不再建議晉升、後端也不可採用。"""
    import learning_model as lm
    from test_quant_fix_1231 import _null_ds
    ds = _null_ds(nd=100)
    ds["pending_by_day"] = {}
    monkeypatch.setattr(lm, "PROMOTE_MARGIN", -1.0)                                        # 固定差距一定通過，只看區間條件
    monkeypatch.setattr(lm, "_sealed_auc_diff", lambda *a: {"vs_rule": {"diff": 0.05, "ci95": ci}, "used_in_gate": True})
    out = lm._challengers_m03(ds, 5, lm.EMBARGO_DAYS, {"state": "first_use"})
    assert out["comparison_ok"] and out["promotable"] is ok and bool(out["recommendation"]["promote"]) is ok
    if not ok:
        assert "運氣" in out["recommendation"]["reason"]


# ── B7 同期基準與績效區間 ──
def _curve(n=120, step=1.002):
    d = _days(n + 1, "2026-01-05")
    return d, [100000 * (step if i % 2 else 1.001) ** i for i in range(n + 1)]


def _bench(monkeypatch, dates, src="ohlcv_cache", **kw):
    import data_fetcher
    data = dates and dict({"dates": dates, "closes": [100 + i for i in range(len(dates))], "source": src}, **kw)
    monkeypatch.setattr(data_fetcher, "fetch_ohlcv", lambda t, k="daily": data if t == "0050.TW" else None)


def test_b7_benchmark_same_period_and_dividend_label(monkeypatch):
    import bt_compare
    d, eq = _curve()
    tr = [{"bar_in": 1, "bar_out": 4}] * 5
    _bench(monkeypatch, _days(200, "2025-11-03"))
    pre = [x for x in _days(200, "2025-11-03") if x <= d[0]]
    out = bt_compare.extras([(d, eq)], tr)
    b, a = out["benchmark"], 100 + len(pre) - 1
    end = 100 + len([x for x in _days(200, "2025-11-03") if x <= d[-1]]) - 1
    assert b["return_pct"] == round((end / a - 1) * 100, 2) and (b["from"], b["to"]) == (d[0], d[-1])
    assert b["excess_return_pct"] == pytest.approx((eq[-1] / eq[0] - 1) * 100 - b["return_pct"], abs=0.02)
    assert b["dividends"] == "含息" and b["dividends_included"] is True
    p = out["perf_ci"]
    assert p["return_pct_ci95"][0] < p["return_pct"] < p["return_pct_ci95"][1] and len(p["excess_return_pct_ci95"]) == 2
    for kw in ({"src": "finmind_display", "adjusted": False}, {"src": "其他"}):              # 未還原或看不出來 → 不含息
        _bench(monkeypatch, _days(200, "2025-11-03"), **kw)
        assert bt_compare.extras([(d, eq)], tr)["benchmark"]["dividends"] == "不含息"


def test_b7_missing_data_is_none_with_reason(monkeypatch):
    import bt_compare
    d, eq = _curve()
    tr = [{"bar_in": 1, "bar_out": 4}]
    for dates in (None, d[40:], d[:60]):                                                 # 抓不到、起點沒涵蓋、終點沒涵蓋
        _bench(monkeypatch, dates)
        out = bt_compare.extras([(d, eq)], tr)
        assert out["benchmark"] is None and "0050" in out["benchmark_reason"]
        assert out["perf_ci"]["return_pct_ci95"] and out["perf_ci"]["excess_return_pct_ci95"] is None
    _bench(monkeypatch, d)
    assert bt_compare.extras([(d, eq)], [])["perf_ci"] is None                           # 沒有交易
    for c in ([(None, eq)], [(d, eq[:-1])], [(d, eq[:-1] + [float("nan")])], []):
        out = bt_compare.extras(c, tr)
        assert out["benchmark"] is out["perf_ci"] is None and out["benchmark_reason"] and out["perf_ci_reason"]


def test_b7_full_average_matches_mean_of_accounts(monkeypatch):
    import backtester as bt
    d, eq = _curve()
    _bench(monkeypatch, d)
    rs = [{"equity_dates": d, "equity_curve": eq, "trades": [{"bar_in": 1, "bar_out": 5}]},
          {"equity_dates": d[60:], "equity_curve": [1000.0] * 61, "trades": []}]
    out = bt._full_extras(rs)
    assert out["perf_ci"]["return_pct"] == round((eq[-1] / eq[0] - 1) * 50, 2) and "equity_dates" not in rs[0]
    assert out["benchmark"]["return_pct"] == round((220 / 100 - 1 + 220 / 160 - 1) * 50, 2)
