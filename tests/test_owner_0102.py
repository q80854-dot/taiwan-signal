"""2027-01-02 站主核准的四項：月營收缺的沿用上一份、長假後融資看封關日、借券費從成交日起算、研究統計四項。"""
import math
from datetime import datetime, timedelta

import pytest

import challenger
import costs
import data_fetcher as df
import execution
import learning_model as lm
import shadow
from state_store import store
from strategies import store as sstore

TK = "OWN0102.TW"
NOW = datetime.now(shadow.TPE).replace(tzinfo=None)


def _d(ago):
    return (NOW - timedelta(days=ago)).strftime("%Y-%m-%d")


# ───────── B 長假後第一天的融資餘額 ─────────

@pytest.mark.parametrize("open_days,asked", [(["20270211", "20270201"], ["20270211", "20270201"]), (["20270105", "20270104"], ["20270105", "20270104"])])
def test_margin_asks_the_last_session_before_a_long_holiday(monkeypatch, open_days, asked):
    seen = []

    class R:
        status_code, text = 200, ""

        def __init__(self, ds):
            self.ds = ds

        def json(self):
            return {"stat": "OK" if self.ds == open_days[-1] else "沒有符合條件的資料!"}

    monkeypatch.setattr(df, "_inst_scan_days", lambda now=None: list(open_days))
    monkeypatch.setattr(df.twse_http, "get", lambda url, **k: (seen.append(url.split("date=")[1][:8]), R(seen[-1]))[1])
    monkeypatch.setattr(df, "_parse_margin_balance_response", lambda j: (100.0, 94.0, open_days[-1]) if j["stat"] == "OK" else None)
    monkeypatch.setattr(df, "_margin_from_finmind", lambda days: None)
    for k in ("margin_change", "margin_change_fail"):
        df._cache_clear(k)
    try:
        out = df.fetch_margin_change()
        assert seen == asked and out["date"] == open_days[-1] and out["chg_pct"] == -6.0
    finally:
        for k in ("margin_change", "margin_change_fail"):
            df._cache_clear(k)


# ───────── C 借券費 ─────────

def _pnl(entry, px, side, sh, days_held=0, **kw):
    return costs.trade_cost(entry, px, side, sh, days_held, "2330", mode=costs.MODE_RESEARCH)["net"]


FRI, MON, TUE = "2026-11-27", "2026-11-30", "2026-12-01"
SHORT = [{"bar_date": MON, "open": 100, "high": 101, "low": 99, "close": 100}, {"bar_date": TUE, "open": 100, "high": 106, "low": 99, "close": 105}]


def test_short_borrow_runs_from_the_fill_day():
    """週五訊號、週一開盤成交、週二停損：借 1 天，不是 4 天。"""
    import backtester as bt
    sim = bt.simulate_staged_exit(SHORT, 100, 105, 90, 80, 70, "sell", 3000, FRI, expire_days=60, code="2330")
    assert sim["pnl"] == bt.calc_tw_pnl(100, 105, "sell", 3000, days_held=1, code="2330")
    assert sim["pnl"] > bt.calc_tw_pnl(100, 105, "sell", 3000, days_held=4, code="2330")
    assert costs.COST_VERSION == "2027-01-02"


def test_expiry_still_counts_from_the_signal_day():
    bars = [{"bar_date": f"2026-12-{d:02d}", "open": 100, "high": 101, "low": 99, "close": 100} for d in range(1, 20)]
    sim = execution.simulate_staged_exit(bars, 100, 105, 90, 80, 70, "sell", 3000, "2026-11-30", _pnl, expire_days=15, borrow_start="2026-12-01")
    assert sim["exit_date"] == "2026-12-15" and sim["pnl"] == round(_pnl(100, 100, "sell", 3000, 14), 0)


@pytest.fixture
def tables():
    def clean():
        shadow.ensure_table(); sstore.ensure_table(); challenger.ensure_table()
        with store._conn() as c:
            for t in ("shadow_signals", "strategy_signals", "challenger_signals", "ohlcv_bars"):
                c.execute(f"DELETE FROM {t} WHERE ticker=?", (TK,))
    clean()
    yield
    clean()


def _signal(ago, direction="buy"):
    s, t1, t2, t3 = (95.0, 105.0, 110.0, 115.0) if direction == "buy" else (105.0, 95.0, 90.0, 85.0)
    vals = (_d(ago), TK, "9999", "測試股A", direction, 100.0, s, t1, t2, t3, "pending", _d(ago))
    with store._conn() as c:
        c.execute("INSERT INTO shadow_signals (bar_date,ticker,code,name,direction,entry,stop,tp1,tp2,tp3,status,created_at,kind,score) "
                  "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,'candidate',80)", vals)
        c.execute("INSERT INTO strategy_signals (bar_date,ticker,code,name,direction,entry,stop,tp1,tp2,tp3,status,created_at,strategy_name,score) "
                  "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,'t',80)", vals)
        c.execute("INSERT INTO challenger_signals (bar_date,ticker,code,name,direction,entry,stop,tp1,tp2,tp3,status,uploaded_at,strategy,model_version,score,expire_days) "
                  "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,'t','v',80,15)", vals)


def _bars(rows):
    with store._conn() as c:
        for ago, o, h, l, cl in rows:
            c.execute("INSERT OR REPLACE INTO ohlcv_bars (ticker,tf_key,bar_date,open,high,low,close,volume,updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
                      (TK, "daily", _d(ago), o, h, l, cl, 1000, _d(ago)))


def _rows():
    with store._conn() as c:
        return [dict(c.execute(f"SELECT * FROM {t} WHERE ticker=?", (TK,)).fetchone()) for t in ("shadow_signals", "strategy_signals", "challenger_signals")]


def test_shadow_short_r_uses_the_fill_day(tables):
    _signal(6, "sell")
    _bars([(6, 100, 101, 99, 100), (2, 100, 101, 99, 100), (1, 100, 106, 99, 105)])
    shadow.resolve_pending(); sstore.resolve_pending(); challenger.resolve_pending()
    sh, st, ch = _rows()
    want = round(_pnl(100.0, 105.0, "sell", 3000, 1) / 15000, 3)
    assert sh["status"] == st["status"] == ch["status"] == "closed"
    assert sh["r_multiple"] == sh["champion_r"] == st["champion_r"] == ch["champion_r"] == want
    assert sh["cost_ver"] == sh["champion_cost_ver"] == "2027-01-02"


# ───────── D1 缺開盤價 ─────────

@pytest.mark.parametrize("bad", [None, 0, float("nan"), float("inf"), -1])
def test_open_must_be_a_real_price(bad):
    assert execution.entry_open({"open": bad}) is None and execution.entry_open({"open": 10.5}) == 10.5


@pytest.mark.parametrize("bad", [None, 0.0])
def test_missing_entry_open_waits_then_leaves_unresolved(tables, bad):
    _signal(5)
    _bars([(5, 100, 101, 99, 100), (4, bad, 106, 99, 104), (3, 103, 104, 90, 91)])
    for m in (shadow, sstore, challenger):
        m.resolve_pending()
    assert [r["status"] for r in _rows()] == ["pending"] * 3 and _rows()[0]["r_multiple"] is None     # 不拿規劃價、也不拿隔天開盤
    _bars([(4, 100, 106, 99, 104)])                                                                     # 來源補上了
    for m in (shadow, sstore, challenger):
        m.resolve_pending()
    assert [r["status"] for r in _rows()] == ["closed"] * 3


def test_missing_entry_open_after_the_window_is_unresolved(tables):
    _signal(120)
    _bars([(120, 100, 101, 99, 100), (119, None, 106, 99, 104), (118, 103, 104, 90, 91)])
    for m in (shadow, sstore, challenger):
        m.resolve_pending()
    sh, st, ch = _rows()
    assert sh["status"] == st["status"] == ch["status"] == "unresolved"
    assert sh["result"] == st["result"] == "no_entry_open" and "缺開盤價" in ch["note"]
    assert sh["r_multiple"] is None and ch["champion_r"] is None


# ───────── D2 只含買得到的樣本 ─────────

def _ds(n=900):
    import numpy as np
    rng = np.random.default_rng(1)
    rows = []
    for i in range(n):
        x = float(rng.standard_normal())
        day = (datetime(2026, 1, 1) + timedelta(days=i // 10)).strftime("%Y-%m-%d")
        fill = [True, True, False, None][i % 4]
        rows.append({"bar_date": day, "exit_date": day, "score": x, "fnum": {"f1": x}, "kind": "candidate", "fill": fill,
                     "r_multiple": 9.0 if fill is False else x + 0.3 * float(rng.standard_normal())})
    return rows


def test_fillable_dataset_runs_in_parallel(monkeypatch):
    monkeypatch.setattr(lm, "_rows", lambda *a, **k: _ds())
    out = lm.train_and_eval(persist=False)
    f = out["fillable"]
    assert out["n"] == 900 and f["ok"] and (f["n"], f["n_excluded"], f["n_unknown"]) == (675, 225, 225)
    assert f["win_base_rate"] < out["win_base_rate"] and out["champion_target"]["fillable"]["n"] == 675     # 買不到的 +9R 不再算進勝率
    monkeypatch.setattr(lm, "_rows", lambda *a, **k: _ds(440))
    small = lm.train_and_eval(persist=False)
    assert small["ok"] and small["fillable"]["ok"] is False and small["fillable"]["n"] == 330


def test_rows_carry_the_fill_flag(tables):
    _signal(9)
    with store._conn() as c:
        c.execute("UPDATE shadow_signals SET status='closed', r_multiple=1, plan_fillable=0 WHERE ticker=?", (TK,))
    r = [x for x in lm._rows() if x["bar_date"] == _d(9)]
    assert r and r[-1]["fill"] is False and "entry" not in r[-1]


# ───────── D3、D4 挑戰者 ─────────

def _r(day, side, r):
    return {"bar_date": day, "direction": side, "champion_r": r}


def test_same_direction_ignores_long_short_mix():
    days = [f"2026-12-{i:02d}" for i in range(1, 8)]
    mine = [x for d in days for x in [_r(d, "buy", 1.0)] * 9 + [_r(d, "sell", -1.0)]]
    champ = [x for d in days for x in [_r(d, "buy", 1.0)] + [_r(d, "sell", -1.0)] * 9]
    o = challenger._same_direction(mine, champ)
    assert o["mean_diff_r"] == 0.0 and o["pooled_v1"] == 1.6 and o["days"] == 7
    assert o["by_direction"]["buy"]["mean_diff_r"] == o["by_direction"]["sell"]["mean_diff_r"] == 0.0
    better = challenger._same_direction([_r(d, "buy", 1.5) for d in days], champ)
    assert math.isclose(better["mean_diff_r"], 0.5) and list(better["by_direction"]) == ["buy"]


def test_sample_gate_counts_only_common_days(monkeypatch, tables):
    days = [(datetime(2026, 1, 1) + timedelta(days=i)).strftime("%Y-%m-%d") for i in range(90)]
    mine = [dict(_r(d, "buy", 0.1), strategy="g", model_version="v", status="closed", plan_fillable=1) for i, d in enumerate(days) for _ in range(2 if i < 60 else 10)]
    champ = [dict(_r(d, "buy", 0.1), plan_fillable=1) for d in days[:60]]

    class C:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def execute(self, q, p=()):
            return type("R", (), {"fetchall": lambda s: mine if "challenger_signals" in q else champ})()
    monkeypatch.setattr(challenger, "ensure_table", lambda: None)
    monkeypatch.setattr(store, "_conn", lambda: C())
    s = challenger.summary()["g"]
    v, g = s["by_version"]["v"], s["promotion_gate"]
    assert (v["closed"], v["common_closed"], v["common_champion_closed"], v["noncommon_closed"], v["common_days"]) == (420, 120, 60, 300, 60)
    assert g["sample_ready"] is False and g["sample_ready_all_closed"] is True


# ───────── 研究統計：上一份先給、重算更快但結果相同 ─────────

def test_bulk_draws_equal_randrange():
    import random
    for n in (1, 2, 3, 7, 64, 65, 1000, 8191):
        a, b = random.Random(5), random.Random(5)
        got = lm_learning()._uniform_draws(a, n, 500).tolist() + lm_learning()._uniform_draws(a, n, 77).tolist()
        assert got == [b.randrange(n) for _ in range(577)] and a.random() == b.random()


def lm_learning():
    import learning
    return learning


def test_path_statistics_equal_the_plain_loop():
    import random
    rs = [round(random.Random(3).gauss(0, 1), 3) for _ in range(40)] + [0.0, -0.5, -0.5, 2.0]
    out = lm_learning()._mc_equity([{"r_multiple": x, "result": "tp1"} for x in rs], n_sims=60, seed=9)
    rng, fin, dd, st = random.Random(9), [], [], []
    for _ in range(60):
        cum = peak = low = s = c = 0
        for _ in range(len(rs)):
            x = rs[rng.randrange(len(rs))]
            cum += x; peak = max(peak, cum); low = min(low, cum - peak); c = c + 1 if x < 0 else 0; s = max(s, c)
        fin.append(cum); dd.append(low); st.append(s)
    fin.sort(); dd.sort(); st.sort()
    assert (out["total_r_med"], out["maxdd_med"], out["maxdd_worst5"], out["streak_med"], out["streak_worst5"]) == (
        round(fin[30], 1), round(dd[30], 1), round(dd[3], 1), st[30], st[57])


def test_sums_near_zero_keep_the_original_order():
    """接近 0 的加總差一點點就會改變正負判定（Codex 1/2 審查的兩個反例）：抽樣加速後仍照原本逐筆加。"""
    import random
    L = lm_learning()
    a = [{"bar_date": d, "r_multiple": v} for d, v in (("2026-12-01", 0.001), ("2026-12-01", 0.1), ("2026-12-02", -0.101))]
    b = [{"bar_date": d, "r_multiple": 0.0} for d in ("2026-12-01", "2026-12-02")]
    ad, bd = L._by_day(a), L._by_day(b)
    days, rng, diffs = sorted(set(ad) | set(bd)), random.Random(L.BOOT_SEED), []
    for _ in range(L.N_BOOT):
        pa, pb = [], []
        for _ in days:
            d = days[rng.randrange(len(days))]
            pa.extend(ad.get(d, [])); pb.extend(bd.get(d, []))
        diffs.append(sum(pa) / len(pa) - sum(pb) / len(pb))
    n = len(diffs) + 1
    want = min(1.0, 2 * min((sum(x <= 0 for x in diffs) + 1) / n, (sum(x >= 0 for x in diffs) + 1) / n))
    assert len(ad) == 2 and L._boot_diff(a, b)[1] == round(want, 4)
    rs, rng = [0.1, 0.2, -0.3] * 10, random.Random(L.BOOT_SEED)
    pos = sum(sum([rs[rng.randrange(30)] for _ in range(30)]) > 0 for _ in range(300))
    assert L._mc_equity([{"r_multiple": x, "result": "tp1"} for x in rs], n_sims=300)["prob_profit"] == round(pos / 3, 1)


def test_rank_average_same_for_long_lists():
    import random
    L, rng = lm_learning(), random.Random(1)
    xs = [round(rng.gauss(0, 1), 1) for _ in range(500)]
    want = [sum(1 for y in xs if y < x) + (xs.count(x) + 1) / 2 for x in xs]
    assert L._rank_avg(xs) == want and L._rank_avg(xs[:150]) == [sum(1 for y in xs[:150] if y < x) + (xs[:150].count(x) + 1) / 2 for x in xs[:150]]


def test_statistics_survive_a_restart(monkeypatch):
    import app as A
    import kept
    import req_budget as rb
    monkeypatch.setattr(rb, "SCALE", 0.05)
    monkeypatch.setattr(kept, "_wrote", {})
    key = "t_0102_kept"
    with A.app.test_request_context("/api/learning"):
        r = A._kept_report("統計", key, lambda: {"n": 1}, 600.0)
        first = r.get_json()
        assert first["n"] == 1 and first["computed_at"] and "stale" not in first
        A._VIEW_LAST.pop(key)                                                   # 重啟：記憶體沒了
        gate = __import__("threading").Event()
        j = A._kept_report("統計", key, lambda: gate.wait(5) and {"n": 2}, 600.0).get_json()
        assert j["n"] == 1 and j["stale"] is True and j["computed_at"] == first["computed_at"]
        gate.set()
        monkeypatch.setattr(rb, "SCALE", 1000.0)
        assert A._kept_report("統計", key, lambda: {"n": 2}, 600.0).get_json()["n"] == 2
        A._VIEW_LAST.pop(key, None)
        monkeypatch.setattr(kept, "version", lambda: "other")                    # 算法改過：不拿舊算法的結果
        assert kept.get(key) is None


def test_settled_copy_wins_over_older_work(monkeypatch):
    """收盤結算後算好的那一份：記憶體裡較早的換掉；結算前就開始算的不可蓋回來。重算失敗時沿用上一份並標示。"""
    import time
    import app as A
    import kept
    key = "t_0102_settle"
    monkeypatch.setattr(kept, "_wrote", {})
    monkeypatch.setattr(kept, "_settled", {})
    get = lambda fn, ttl=600.0: A._kept_report("統計", key, fn, ttl).get_json()
    with A.app.test_request_context("/api/learning"):
        assert get(lambda: {"n": 1})["n"] == 1

        def slow():                                        # 算到一半，排程把結算後的算好存下
            v = kept.stamp({"n": 9})
            kept._settled[key] = (time.time(), v)
            kept._wrote.pop(key, None)
            assert kept.put(key, v, time.time())
            return {"n": 2}
        assert get(slow, 0.0)["n"] == 9
        kept._wrote.pop(key, None)
        assert kept.put(key, {"n": 1}, time.time() - 60) is False and kept.get(key)[1]["n"] == 9
        A._VIEW_LAST[key] = (time.time(), {"n": 1})              # 結算重算途中才寫進記憶體，但更早就開始算
        A._KEPT_BEGAN[key] = time.time() - 30
        kept._settled[key] = (time.time() - 5, {"n": 9})
        assert get(lambda: {"n": 3})["n"] == 9

        def broken():
            raise RuntimeError("資料庫忙線")
        for bad in (broken, lambda: {"ok": False, "error": "x"}):
            out = get(bad, 0.0)
            assert out["n"] == 9 and out["stale"] is True
    A._VIEW_LAST.pop(key, None)


def test_failed_statistics_are_not_kept(monkeypatch):
    import app as A
    import kept
    monkeypatch.setattr(kept, "_wrote", {})
    with A.app.test_request_context("/api/learning"):
        assert A._kept_report("統計", "t_0102_bad", lambda: {"ok": False, "error": "x"}, 600.0).get_json()["ok"] is False
    assert kept.get("t_0102_bad") is None and "t_0102_bad" not in A._VIEW_LAST


def test_daily_refresh_stores_all_four(monkeypatch):
    import kept
    import learning
    import winrate_diag
    for m, f in ((winrate_diag, "build"), (learning, "build_report"), (learning, "score_calibration"), (learning, "factor_ic_report")):
        monkeypatch.setattr(m, f, lambda: {"ok": True, "x": 1})
    monkeypatch.setattr(kept, "_wrote", {})
    monkeypatch.setattr(kept, "_settled", {})
    assert kept.refresh() == 4 and kept.get("learning_factor_ic")[1]["x"] == 1 and kept.refresh(lambda: True) == 0
