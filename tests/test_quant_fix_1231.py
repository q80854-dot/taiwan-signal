"""12/31 研究層修正（學習報告、影子紀錄、實驗、挑戰者、模擬帳戶）：每項都證明「舊算法會錯、新算法對」。不影響正式訊號。"""
import datetime as dt
import json
import random
import sys
import threading
import types

import numpy as np
import pytest

import challenger
import experiments as ex
import learning as G
import learning_model as lm
import paper
import quant_stats as qs
import shadow
from state_store import store


def _days(n, start=dt.date(2026, 1, 5)):
    out = []
    while len(out) < n:
        if start.weekday() < 5:
            out.append(start.isoformat())
        start += dt.timedelta(1)
    return out


def _bars(px=100.0, lots=1000, n=81, last="2026-10-01"):
    return dict(closes=[px] * n, highs=[px * 1.01] * n, lows=[px * .99] * n, opens=[px] * n, volumes=[lots] * n,
                dates=[last] * n)


# ── 共用統計工具 ──
def test_t_distribution_matches_tables():
    for df, crit in ((3, 3.182), (10, 2.228), (30, 2.042)):
        assert abs(qs.t_crit95(df) - crit) < 0.01 and abs(qs.t_pvalue(crit, df) - 0.05) < 1e-3
    assert abs(qs.t_pvalue(1.96, 1e5) - 0.05) < 1e-3 and qs.t_pvalue(0, 5) == 1.0


def test_overlap_days_counts_signal_days_not_calendar():
    d = _days(65)
    assert qs.overlap_days(d, [15] * 9) == 15                      # 每天都有訊號：重疊約 15 個訊號日
    assert qs.overlap_days(d[::10], [15] * 9) == 2                 # 兩週才一次：只重疊 1～2 個
    assert qs.overlap_days(d[:8], [15]) == 8                       # 整段期間比一次持有短：全部算同一段
    assert qs.hold_trading_days("2026-01-05", "2026-01-19") == 10


def test_too_few_segments_gives_no_interval():
    by = {d: [1.0, 2.0] for d in _days(20)}
    assert qs.block_mean_ci(by, 15) == [None, None]
    assert qs.nw_test([0.1, 0.2] * 10, 15)["p"] is None


# ── A1 消融與競賽改用日期感知切分 ──
def _null_ds(seed=5, nd=60, m=8, hold=20):
    """真實預測力為 0：個股特徵不變、報酬有共同因子且持有期重疊（按筆數切分會看起來有預測力）。"""
    rng = np.random.default_rng(seed)
    days = _days(nd + hold + 1)
    ch, fr = rng.normal(size=(40, 4)), rng.normal(size=(nd + hold, 4))
    P, r, bd, ed = [], [], [], []
    for d in range(nd):
        for k in rng.choice(40, m, replace=False):
            f = {f"c{i}": float(ch[k, i]) for i in range(4)}
            f["entry_price"] = float(ch[k, 0] * 10 + 50)
            P.append((f, float(rng.integers(75, 95))))
            r.append(float((ch[k] @ fr[d:d + hold].sum(0)) / np.sqrt(hold * 4) + rng.normal() * .4))
            bd.append(days[d]); ed.append(days[d + hold])
    r = np.array(r)
    return {"ok": True, "parsed": P, "y": (r > 0).astype(float), "score": np.array([p[1] for p in P]), "rmult": r,
            "bar_dates": bd, "end_dates": ed, "end_known": [True] * len(P), "n": len(P), "direction": "buy"}


def test_a1_ablation_uses_dated_split_and_keeps_old_number(monkeypatch):
    ds = _null_ds()
    monkeypatch.setattr(lm, "build_dataset", lambda direction="buy": ds)
    out = lm.factor_ablation()
    args = (ds["parsed"], ds["y"], ds["score"], ds["rmult"])
    old = lm._walkforward_eval(*args)["model_auc"]
    new = lm._walkforward_eval_dated(*args, ds["bar_dates"], ds["end_dates"], ds["end_known"])
    assert out["eval_method"] == "dated_purged_walkforward"
    assert out["baseline"]["model_auc"] == new["model_auc"] and out["baseline"]["oos_sel_net_r"] == new["oos_sel_net_r"]
    assert out["legacy_count_based"]["model_auc"] == old != new["model_auc"]
    assert sum(f["n_purged"] for f in out["protocol"]["folds"]) > 0
    assert {f["factor"]: f["derived"] for f in out["factors"]}["entry_price"] is True


def test_a1_old_split_looks_predictive_on_pure_noise():
    old, new = [], []
    for s in range(12):
        ds = _null_ds(seed=100 + s)
        old.append(lm._legacy_eval(ds, 5, 1.0)["model_auc"])
        new.append(lm._primary_eval(ds, 5, 1.0)["model_auc"])
    assert np.mean(old) - np.mean(new) > 0.02 and abs(np.mean(new) - 0.5) < 0.05


def test_a1_a10_a11_competition_reports(monkeypatch):
    ds = _null_ds(nd=100, m=25)
    monkeypatch.setattr(lm, "build_dataset", lambda: ds)
    before = lm._config_set_id(5, lm.EMBARGO_DAYS)
    out = lm.run_competition()
    assert out["eval_method"] == "dated_purged_walkforward" and len(out["entries"]) == len(lm._COMPETITION_CONFIGS)
    assert all("model_auc" in e["legacy_count_based"] for e in out["entries"])
    grp = next(g for g in out["equivalent_configs"] if "rule_feats_l2_1" in g)
    assert {"rule_feats_l2_03", "rule_feats_l2_1", "rule_feats_l2_3"} <= set(grp)          # 名義三種、實際同一個
    assert "rule_feats_l2_1000" not in grp                                               # 真的有差別的強度
    by = {e["id"]: e for e in out["extra_entries"]}
    allf = next(e for e in out["entries"] if e["id"] == "rule_feats_l2_1")
    assert by["rule_feats_no_derived"]["n_features"] == allf["n_features"] - 1
    assert allf["converged"] in (True, False) and 0 <= out["pbo"]["pbo"] <= 1
    assert lm._config_set_id(5, lm.EMBARGO_DAYS) == before and "rank" not in by["rule_feats_no_derived"]


def test_a10_strong_l2_does_not_diverge_and_weak_l2_unchanged():
    ds = _null_ds()
    X = np.array([[p[0][f"c{i}"] for i in range(4)] for p in ds["parsed"][:60]])
    y = ds["y"][:60]
    w, b = lm._fit_logreg(X, y, l2=1000.0)
    assert np.isfinite(w).all() and np.abs(w).max() < 0.1 and lm._grad_max(X, y, w, b, 1000.0) < lm.CONVERGED_GRAD
    w0, b0 = np.zeros(4), 0.0                                                             # 原本的迴圈
    for _ in range(600):
        g = lm._sigmoid(X @ w0 + b0) - y
        w0, b0 = w0 - 0.2 * (X.T @ g / 60 + 3.0 * w0 / 60), b0 - 0.2 * g.mean()
    w3, b3 = lm._fit_logreg(X, y, l2=3.0)
    assert np.array_equal(w0, w3) and b0 == b3


def test_a1_falls_back_when_dates_missing(monkeypatch):
    ds = dict(_null_ds(), bar_dates=[], end_dates=[])
    monkeypatch.setattr(lm, "build_dataset", lambda direction="buy": ds)
    out = lm.factor_ablation()
    assert out["eval_method"] == "time_series_walkforward" and out["fallback_reason"] and "legacy_count_based" not in out


# ── A2 重疊的區間 ──
def test_a2_day_cluster_interval_misses_far_more_often_than_block():
    rng = np.random.default_rng(11)
    d, H, day_miss, blk_miss, M = _days(60), 15, 0, 0, 60
    for _ in range(M):
        mk = rng.normal(size=60 + H)
        by = {d[i]: list(.5 * mk[i:i + H].sum() / H ** .5 + rng.normal(size=6)) for i in range(60)}
        lo, hi = ex._boot_mean_ci(by, n_boot=200)
        day_miss += not lo <= 0 <= hi
        lo, hi = qs.block_mean_ci(by, H, n_boot=200)
        blk_miss += not lo <= 0 <= hi
    assert day_miss / M > 0.35 and blk_miss / M < 0.25


def test_a2_experiments_block_interval_joins_verdict_since_b3():
    d = [x for x in _days(300) if x >= ex.OOS_START][:60] or _days(60, dt.date(2026, 11, 16))
    rows = [{"bar_date": x, "ticker": f"T{i}{j}", "kind": "rejected", "direction": "sell", "champion_r": 0.4,
             "champion_status": "final", "champion_exit_date": None, "f": {"reject": "short_off"}}
            for i, x in enumerate(d) for j in range(5)]
    o = ex.evaluate_blocked("E04", rows)["oos"]
    assert o["overlap"]["used_in_verdict"] is True and o["overlap"]["overlap_days"] == qs.DEFAULT_HOLD_DAYS
    assert o["overlap"]["segments"] == 4.0 and o["avg_r_ci95"][0] == 0.4
    assert o["verdict"] == "supported"                                                  # 同日 B3 核准：另須區塊區間下界 > 0，這裡成立


def _lrow(day, r, status="closed", kind="candidate", sent=0, hold=5, **kw):
    return dict(dict(bar_date=day, ticker=f"T{random.random()}", kind=kind, direction="buy", status=status, sent=sent,
                     score=80, r_multiple=r if status == "closed" else None, result=None if status != "closed" else
                     ("sl" if r < 0 else "tp1"), r10=None, champion_r=None, champion_status=None, champion_exit_date=None,
                     size_cat="中", bars_held=hold, mae_r=-.5, mfe_r=.6, tp1_before_sl=0, entry=100.0, stop=95.0, tp1=107.5,
                     gap_pct=0.0, exit_price=None, plan_fillable=None, f={"weekly_bias": "bullish"}), **kw)


# ── A3 每日 IC ──
def test_a3_overlapping_labels_no_longer_look_significant():
    rng = np.random.default_rng(3)
    old = new = m = 0
    for _ in range(25):
        nd, S, H = 45, 40, 15
        beta, fr, rows = rng.normal(size=S), rng.normal(0, .35, size=60), []
        for d in range(nd):
            for s in rng.choice(S, 10, replace=False):
                R = beta[s] * fr[d:d + H].sum() / np.sqrt(H) * 2 + rng.normal()
                rows.append({"bar_date": f"2026-{d // 28 + 1:02d}-{d % 28 + 1:02d}", "r_multiple": float(R), "bars_held": H,
                             "f": {"char": float(beta[s])}})
        q = G._daily_ic_one(rows, "char", "r_multiple", H)
        m += 1; old += q["p"] < .05; new += q["p_nw"] < .05
    assert old / m > 0.4 and new / m <= 0.2


def test_a3_pooled_ic_never_flags_and_daily_uses_new_p():
    rng = random.Random(1)
    x = 0.0
    rows = [_lrow(d, x := rng.uniform(-1, 1), hold=2, f={"good": x + rng.uniform(-1, 1), "noise": rng.random()}) for d in _days(40) for _ in range(6)]
    pooled = G._ic_one(rows, "做多")
    assert all(f["significant"] is False for f in pooled["factors"])
    assert next(f for f in pooled["factors"] if f["factor"] == "good")["significant_iid_legacy"] is True
    daily = {f["factor"]: f for f in G._daily_ic_side(rows, "r_multiple", "做多")["factors"]}
    assert daily["good"]["significant"] is True and daily["good"]["consistent"] is True and not daily["noise"]["significant"]
    assert daily["good"]["stat_ver"] == qs.STAT_VERSION and "significant_iid_legacy" in daily["good"]


# ── A4 未結案、A5 AUC 差 ──
def test_a4_a5_sealed_segment_discloses_pending_and_auc_interval():
    ds = _null_ds(nd=100)
    last = sorted(set(ds["bar_dates"]))[-3:]
    ds["pending_by_day"] = {d: 4 for d in last}
    out = lm._challengers_m03(ds, 5, lm.EMBARGO_DAYS, {"state": "first_use"})
    t, a = out["sealed_maturity"], out["auc_diff"]
    assert t["ok"] and t["pending"] == 12 and t["mature_days"] == out["protocol"]["holdout_days"] - 3
    assert t["n_mature"] == out["protocol"]["n_holdout"] - 24 and t["used_in_gate"] is False
    s = out["sealed_once"]
    assert abs(a["vs_rule"]["diff"] - (s["selected"]["auc"] - s["baseline_rule"]["auc"])) < 2e-4
    assert a["used_in_gate"] is True and "vs_champion" not in a                         # 同日 B4 核准：進晉升條件


def test_a5_interval_available_when_enough_segments():
    ds = _null_ds(nd=60)
    ds["end_dates"] = ds["bar_dates"]                                                    # 當天出場：不重疊
    idx = list(range(ds["n"]))
    good = {"selected": ds["rmult"] + 0.0, "baseline_rule": np.random.default_rng(0).normal(size=ds["n"])}
    a = lm._sealed_auc_diff(ds, idx, good)
    assert a["vs_rule"]["ci95"][0] > 0.3 and a["overlap_days"] <= 2


def test_a4_pending_read_failure_is_not_zero(monkeypatch):
    monkeypatch.setattr(shadow, "iter_rows", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x")))
    assert lm._pending_by_day({"direction": "buy"}) is None
    assert lm._sealed_maturity({"direction": "buy"}, [0], {})["ok"] is False


def test_a4_a7_report_lists_mature_days_and_fillable_subset(monkeypatch):
    d = _days(12)
    rows = [_lrow(x, 1.0) for x in d[:6]] + [_lrow(x, -1.0) for x in d[6:]] + [_lrow(x, 0, status="pending") for x in d[6:]]
    rows[0]["gap_pct"] = 9.0                                                              # 開盤 109 > 目標 1
    monkeypatch.setattr(G, "_rows", lambda: rows)
    out = G.build_report()
    m = out["maturity"]["候選（全部，含沒發出的）"]
    assert out["groups"]["候選（全部，含沒發出的）"]["avg_r"] == round(-1 / 11, 3) and m["mature"]["avg_r"] == 1.0   # B2：不計那 1 筆
    assert out["fill_v1"]["groups"]["候選（全部，含沒發出的）"]["avg_r"] == 0 and (m["mature"]["n"], m["mature_fill_v1"]["n"]) == (5, 6)
    assert (m["pending"], m["mature_days"], m["signal_days"]) == (6, 6, 12)
    assert m["n_unfillable"] == 1 and m["fillable"]["n"] == 11
    assert "avg_r_ci95_block" in out["groups"]["候選（全部，含沒發出的）"]


# ── A6 成交值單位、ma5_slope、mkt_ 欄位 ──
def test_a6_turnover_in_million_everywhere(monkeypatch):
    monkeypatch.setattr(shadow, "_index_rets", lambda: None)
    f = shadow.snapshot(_bars(600, 30000))
    assert f["turnover_mn"] == 18000.0                                                    # 600 元 × 3 萬張＝180 億
    assert f["turnover_m"] == 18.0                                                       # 舊欄位照舊值保留（單位不對、停用）
    assert shadow.FEATURE_SCHEMA_VERSION != "fs-v1-2026-11-08"


def test_a11_ma5_slope_and_market_fields(monkeypatch):
    monkeypatch.setattr(shadow, "_index_rets", lambda: None)
    assert "ma5_slope" not in shadow.snapshot(_bars(n=6)) and shadow.snapshot(_bars(n=8))["ma5_slope"] == 0
    keys = lambda m: {k for k in shadow.snapshot(_bars(), mkt=m) if k.startswith("mkt_")}
    mk = {f"x{i}": i for i in range(12)}
    assert keys(dict(mk, sentiment_score=1, sentiment_floor=2)) == {"mkt_sentiment_score", "mkt_sentiment_floor"}
    assert keys(dict(mk, sentiment_score=None, sentiment_floor=2)) == {"mkt_sentiment_floor"}     # 缺值不換別欄補


# ── A7 可成交標記 ──
@pytest.mark.parametrize("gap,ok", [(8.0, False), (-6.0, False), (1.0, True)])
def test_a7_plan_fillable_from_gap(gap, ok):
    assert shadow.plan_fillable({"direction": "buy", "entry": 100, "stop": 95, "tp1": 107.5, "gap_pct": gap}) is ok


def test_a7_missing_data_is_unknown_and_column_wins():
    assert shadow.plan_fillable({"direction": "buy", "entry": 100, "stop": 95, "tp1": 107.5, "gap_pct": None}) is None
    assert shadow.plan_fillable({"plan_fillable": 0}) is False


# ── A8 抽樣可重現 ──
def _sample(order):
    sink = []
    for t in order:
        if not shadow._sample_out(sink, "2026-10-01", t):
            shadow._sample_put(sink, {"ticker": t, "bar_date": "2026-10-01"})
    return sorted(x["ticker"] for x in sink)


def test_a8_same_sample_for_any_completion_order():
    tk = [f"{1101 + i}.TW" for i in range(400)]
    sh = tk[:]
    random.Random(9).shuffle(sh)
    a = _sample(tk)
    assert len(a) == shadow.CONTROL_CAP and a == _sample(sh)
    assert a != sorted(tk)[:shadow.CONTROL_CAP]                                            # 不是代號小的先拿


def test_a8_threads_do_not_overwrite_each_other():
    sink, lock, tk = [], threading.Lock(), [f"{1101 + i}.TW" for i in range(400)]

    def work(part):
        for t in part:
            with lock:
                if shadow._sample_out(sink, "2026-10-01", t):
                    continue
            with lock:
                shadow._sample_put(sink, {"ticker": t, "bar_date": "2026-10-01"})
    th = [threading.Thread(target=work, args=(tk[i::8],)) for i in range(8)]
    [t.start() for t in th]; [t.join() for t in th]
    assert sorted(x["ticker"] for x in sink) == _sample(tk)


def test_a8_run_row_records_population_and_version(monkeypatch):
    monkeypatch.setenv("RENDER_GIT_COMMIT", "abcdef1234567890")
    shadow.ensure_table()
    run = shadow.begin_run("測試")
    shadow._run.update(ctrl_seen=7, ctrl_pre_seen=123)
    shadow.finish_run(universe=500)
    with store._conn() as c:
        r = dict(c.execute("SELECT * FROM shadow_runs ORDER BY id DESC LIMIT 1").fetchone())
    assert (r["ctrl_seen"], r["ctrl_pre_seen"], r["sample_method"], r["code_commit"]) == (7, 123, "sha256-v1", "abcdef123456")
    assert run is None or run


# ── A9 指數日期 ──
def _fake_yf(monkeypatch, last):
    class Close:
        def __init__(self, n):
            self.v = [20000 + 30 * i for i in range(n)]
            self.index = [f"d{i}" for i in range(n - 1)] + [last + " 00:00:00+08:00"]
        def dropna(self): return self
        def __iter__(self): return iter(self.v)
    monkeypatch.setitem(sys.modules, "yfinance", types.SimpleNamespace(
        Ticker=lambda *a: types.SimpleNamespace(history=lambda **k: {"Close": Close(80)})))
    monkeypatch.setattr(shadow, "_ix", {"t": 0, "v": None})


def test_a9_relative_strength_only_when_dates_match(monkeypatch):
    _fake_yf(monkeypatch, "2026-10-01")
    f = shadow.snapshot(_bars())
    assert f["ix_asof"] == "2026-10-01" and "rs20" in f
    _fake_yf(monkeypatch, "2026-09-30")                                                  # 指數還停在前一天
    f = shadow.snapshot(_bars())
    assert "rs20" not in f and "ix_asof" not in f


# ── A11 其餘 ──
def test_a11_paper_result_independent_of_read_order():
    S = lambda i, p: dict(id=i, code=i, name="測試股A", generated_at="2026-10-01T08:20:00", closed_at="2026-10-20T13:30:00",
                          pnl_twd=p, position_value=100000, ticker=i, entry_price=100, direction="buy")
    sg = [S(str(i), p) for i, p in enumerate([20000, -10000, 5000, -8000, 15000, -12000, 9000])]
    assert len({paper.simulate_paper_portfolio(x, 500000, 5)["final_equity"] for x in (sg, sg[::-1], sg[2:] + sg[:2])}) == 1


def test_a11_challenger_interval_needs_five_days_and_same_direction():
    d = challenger._paired_diff_ci({"a": [1.], "b": [1.1]}, {"a": [0.], "b": [0.]})
    assert d["mean_diff_r"] == 1.05 and d["ci95"] == [None, None]
    row = lambda day, side, r: {"bar_date": day, "direction": side, "champion_r": r}
    days = _days(6)
    mine = [row(x, "buy", 1.0) for x in days]
    champ = [row(x, "buy", 1.0) for x in days] + [row(x, "sell", -5.0) for x in days]
    assert challenger._same_direction(mine, champ)["mean_diff_r"] == 0.0                   # 不拿放空的虧損來襯托


def test_a11_challenger_settles_with_expiry_at_upload(monkeypatch):
    challenger.ensure_table()
    with store._conn() as c:
        c.execute("DELETE FROM challenger_signals")
    monkeypatch.setattr(shadow, "_current_expire_days", lambda: 15)
    row = dict(strategy="s", model_version="v", bar_date="2026-10-01", ticker="9999.TW", code="9999", name="測試股A",
               direction="buy", score=80, entry=100.0, stop=95.0, tp1=107.5, tp2=112.5, tp3=120.0, reason="", features="{}",
               uploaded_at="x")
    assert challenger.save([row])["inserted"] == 1
    monkeypatch.setattr(shadow, "_current_expire_days", lambda: 60)
    seen = []
    monkeypatch.setattr(shadow, "_load_bars", lambda *a, **k: {"9999.TW": [
        {"bar_date": x, "open": 100, "high": 101, "low": 99, "close": 100} for x in ("2026-10-01", "2026-10-02")]})
    monkeypatch.setattr(shadow, "_champion_track", lambda r, b, e: seen.append(e) or {"status": "open", "r": None})
    challenger.resolve_pending()
    assert seen == [15]


def test_a11_provisional_bars_are_not_settled(monkeypatch):
    class C:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def execute(self, q, p=()): return self
        def fetchall(self):
            b = dict(ticker="X.TW", open=10, high=11, low=9, close=10)
            return [dict(b, bar_date="2026-10-01", is_final=0), dict(b, bar_date="2026-10-02", is_final=None),
                    dict(b, bar_date="2026-10-05", is_final=0)]
    monkeypatch.setattr(store, "_conn", lambda: C())
    assert [b["bar_date"] for b in shadow._load_bars(["X.TW"], "2026-09-01")["X.TW"]] == ["2026-10-01", "2026-10-02"]   # 中間的照用，只去掉最後面的


def test_a11_drift_flags_only_the_shifted_feature():
    ds = _null_ds(nd=60)
    cut = sorted(set(ds["bar_dates"]))[40]
    for (f, _s), d in zip(ds["parsed"], ds["bar_dates"]):
        f["moved"] = f["c1"] + (3 if d >= cut else 0)
    r = lm.feature_drift(ds)
    assert r["ok"] and r["top"][0]["feature"] == "moved" and r["top"][0]["psi"] > 0.25 and r["n_over_025"] == 1


def test_a11_ablation_endpoint_runs_in_background(monkeypatch):
    import app as app_module
    import req_budget
    monkeypatch.setattr(app_module.members, "viewer_is_owner", lambda: True)
    monkeypatch.setattr(app_module, "_bounded_payload", lambda *a, **k: (_ for _ in ()).throw(req_budget.Pending("x", 5.0)))
    fn = app_module.app.view_functions["api_learning_ablation"]
    while hasattr(fn, "__wrapped__"):
        fn = fn.__wrapped__
    with app_module.app.test_request_context("/api/learning/ablation"):
        r = app_module.app.make_response(fn())
    assert r.status_code == 503 and r.get_json()["code"] == "load_pending"


def test_factor_registry_and_schema_version_in_sync():
    t = open("docs/ai-governance/FACTOR_REGISTRY.md", encoding="utf-8").read()
    assert shadow.FEATURE_SCHEMA_VERSION in t and "turnover_mn" in t
    assert json.loads(json.dumps(qs.STAT_VERSION)).startswith("overlap-")
