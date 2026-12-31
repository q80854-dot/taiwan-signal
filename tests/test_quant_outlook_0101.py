"""2027-01-01 影子研究：檢定力、滿期世代、同日對照差、出場模擬的兩個研究選項。測試資料皆為合成。"""
import datetime as dt
import math
import random

import pytest

import execution
import experiments as ex
import quant_stats as qs
import weekly_review
import winrate_diag


LONG = next(e for e in ex.BLOCKED_REGISTRY if e["direction"] == "buy" and "oos_start" not in e)


def _days(n, start=dt.date(2026, 11, 16)):
    out = []
    while len(out) < n:
        if start.weekday() < 5:
            out.append(start.isoformat())
        start += dt.timedelta(1)
    return out


def _row(day, r, kind="rejected", hold=3, status="final", reject=None, **kw):
    end = (dt.date.fromisoformat(day) + dt.timedelta(hold)).isoformat()
    return dict({"bar_date": day, "ticker": f"T{random.random()}", "kind": kind, "direction": "buy", "status": "closed", "score": 80,
                 "champion_r": r, "champion_status": status, "champion_exit_date": end, "expire_days": 60,
                 "f": {"reject": reject} if reject else {}, "alt": {}}, **kw)


# ── 檢定力 ──
def test_min_detectable_shrinks_with_days_and_matches_days_needed():
    a, b = qs.min_detectable(1.9, 100, 10), qs.min_detectable(1.9, 400, 10)
    assert a > b > 0
    n = qs.days_needed(1.9, 0.3, 10)
    assert qs.min_detectable(1.9, n, 10) <= 0.3 < qs.min_detectable(1.9, n - 1, 10)
    assert qs.days_needed(1.9, 0.3, 10, crit_scale=1.2) > n               # 多次判定要更多天
    assert qs.days_needed(1.9, 0.001, 10) is None and qs.min_detectable(1.9, 15, 10) is None


def test_days_needed_really_gives_about_80_percent_power():
    """合成常態資料（獨立訊號日）：照算出來的天數抽樣，抓到差別的比例應接近八成。"""
    sd, eff = 1.0, 0.3
    n = qs.days_needed(sd, eff, 1)
    rng, hit = random.Random(3), 0
    for _ in range(400):
        xs = [rng.gauss(eff, sd) for _ in range(n)]
        m = sum(xs) / n
        s = math.sqrt(sum((x - m) ** 2 for x in xs) / (n - 1))
        hit += m - qs.t_crit95(n - 1) * s / math.sqrt(n) > 0
    assert 0.73 < hit / 400 < 0.87


def test_day_sd_recovers_known_value_and_refuses_short_samples():
    rng = random.Random(5)
    by = {d: [rng.gauss(0, 1.0)] for d in _days(400)}
    est = sum(v[0] for v in by.values()) / 400
    assert 0.8 < qs.day_sd(qs.block_mean_ci(by, 1), est, 400, 1) < 1.2
    assert qs.day_sd([-1, 1], 0.0, 30, 10) is None and qs.day_sd([None, None], None, 400, 1) is None
    o = qs.outlook(0, None, None, 1.9, 16)
    assert o["sd_source"] == "replay_plan" and o["min_detectable"] is None and o["days_needed"]["0.2"] > 300


# ── 滿期世代 ──
def test_cohort_removes_early_stop_bias_without_touching_the_verdict(monkeypatch):
    """每天 4 筆先停損、4 筆 50 天後才賺：剛過去的日子只看得到停損單。"""
    days = _days(100)
    today = (dt.date.fromisoformat(days[-1]) + dt.timedelta(1)).isoformat()
    monkeypatch.setattr(ex, "_today", lambda: today)
    exp = LONG
    rows = []
    for d in days:
        rows += [_row(d, -1.0 + i / 100, reject=exp["reject_reason"]) for i in range(4)]
        for i in range(4):
            r = _row(d, 1.0 + i / 100, hold=50, reject=exp["reject_reason"])
            if r["champion_exit_date"] > today:
                r.update(status="pending", champion_status=None, champion_r=None, champion_exit_date=None)
            rows.append(r)
    o = ex.evaluate_blocked(exp["id"], rows)["oos"]
    c = o["cohort"]
    assert o["avg_r"] < -0.15 and abs(c["estimate"] - 0.015) < 0.01
    assert c["days_not_mature"] > 0 and c["last_day"] == ex.mature_cutoff(today) and c["used_in_verdict"] is False
    base = ex._blocked_window(exp, rows, True)
    assert (o["verdict"], o["avg_r"], o["avg_r_ci95"]) == (base["verdict"], base["avg_r"], base["avg_r_ci95"])


def test_cohort_is_empty_not_guessed_when_nothing_is_mature(monkeypatch):
    monkeypatch.setattr(ex, "_today", lambda: "2026-12-31")
    o = ex.evaluate("E01", [_row("2026-11-20", 1.0, kind="candidate", f={"sentiment": 70})])["oos"]
    assert o["cohort"]["estimate"] is None and o["cohort"]["days"] == 0 and o["power"]["sd_source"] == "replay_plan"
    assert "cohort" not in ex.evaluate("E01", [])["exploratory"]


# ── 同日對照差 ──
def test_paired_vs_control_cancels_the_market(monkeypatch):
    monkeypatch.setattr(ex, "_today", lambda: "2027-12-31")
    rng = random.Random(9)
    rows, ctrl = [], []
    for d in _days(120):
        mkt = rng.gauss(0, 1.5)
        rows += [_row(d, mkt + 0.3 + rng.gauss(0, 0.2)) for _ in range(4)]
        ctrl += [_row(d, mkt + rng.gauss(0, 0.2), kind="control") for _ in range(4)]
    rows.append(_row("2026-11-14", 9.9))                     # 當天沒有對照：不算，另列
    rows.append(_row("2027-12-01", 9.9))                     # 未滿期：不算
    out = ex.paired_vs_control(rows, ctrl)
    assert out["n"] == 480 and out["n_no_control"] == 1 and abs(out["diff"] - 0.3) < 0.05
    assert out["ci95_block"][0] > 0.2 and out["power"]["sd_source"] == "data" and out["power"]["day_sd"] < 0.5
    empty = ex.paired_vs_control(rows, [])
    assert empty["diff"] is None and empty["n"] == 0


def test_report_attaches_control_difference_only_to_long_blocked_rules(monkeypatch):
    monkeypatch.setattr(ex, "_today", lambda: "2027-12-31")
    e = LONG
    monkeypatch.setattr(ex, "_load_rows", lambda: [_row(d, 0.5, reject=e["reject_reason"]) for d in _days(10)])
    monkeypatch.setattr(ex, "_load_controls", lambda: [_row(d, 0.2, kind="control") for d in _days(10)])
    rep = ex.report()
    by = {x["id"]: x for x in rep["experiments"]}
    for b in ex.BLOCKED_REGISTRY:
        assert ("vs_control" in by[b["id"]]["oos"]) == (b["direction"] == "buy")
    assert by[e["id"]]["oos"]["vs_control"]["diff"] == pytest.approx(0.3)
    assert rep["cohort"]["mature_days"] == ex.MATURE_DAYS
    assert set(ex.PLAN_SD) >= {x["id"] for x in ex.REGISTRY + ex.ALT_EXIT_REGISTRY}


def test_weekly_card_warns_when_the_revert_advice_uses_immature_days():
    e = {"id": "E08", "name": "x", "verdict": "not_supported", "adopted": True, "est": -0.02, "lo": -0.1, "hi": 0.04, "n": 210, "days": 41}
    txt = lambda c: weekly_review.cards([dict(e, cohort=c)], {}, {})[0]["evidence"]
    assert "偏低" not in txt(None) and "偏低" not in txt({"days_not_mature": 0})
    assert "41 個訊號日還沒滿期" in txt({"days_not_mature": 41, "estimate": None, "days": 0})
    assert "+0.070" in txt({"days_not_mature": 10, "estimate": 0.07, "days": 31})


def test_winrate_edge_uses_all_qualified_candidates_and_says_when_still_losing(monkeypatch):
    monkeypatch.setattr(ex, "_today", lambda: "2027-12-31")
    rng = random.Random(4)
    rows = []
    for i, d in enumerate(_days(90)):
        m = rng.gauss(-0.5, 0.5)
        mk = lambda kind, r, **kw: _row(d, r, kind=kind, id=i, r_multiple=r, result="sl" if r < 0 else "tp1", bars_held=3, mfe_r=0.5,
                                        entry=100.0, stop=95.0, tp1=107.5, gap_pct=0.0, exit_price=95.0,
                                        f={"weekly_bias": "bullish"}, **kw)
        rows += [mk("control", m - 0.2 + rng.gauss(0, 0.1), sent=0) for _ in range(3)]        # 隨機對照比較差（組成不同）
        rows += [mk("matched", m + rng.gauss(0, 0.1), sent=0) for _ in range(3)]
        rows += [mk("candidate", m + 0.3 + rng.gauss(0, 0.1), sent=int(k == 0)) for k in range(3)]
        rows.append(dict(mk("candidate", 9.0, sent=0), score=60))       # 不符合現行門檻：不算
    d = winrate_diag.build(rows)
    assert d["edge"]["n"] == 270 and abs(d["edge"]["diff"] - 0.4) < 0.05
    assert d["edge"]["matched"]["n"] == 270 and abs(d["edge"]["matched"]["diff"] - 0.3) < 0.05
    assert any("同產業同規模的股票相比比較好" in c["text"] and "平均仍是虧損" in c["text"] for c in d["conclusions"])


# ── 出場模擬的研究選項 ──
def _sim(spec, bars):
    pnl = lambda e, x, d, sh, days_held=0: (x - e) * sh
    b = [dict(bar_date=f"2026-11-{16 + i}", open=o, high=h, low=l, close=c) for i, (o, h, l, c) in enumerate(bars)]
    return execution.simulate_alt_exit(spec, b, 100, 95, 107.5, 112.5, 120, "buy", 300, "2026-11-13", pnl, prev_close=100)


def test_breakeven_after_one_r_moves_the_stop_only_from_the_next_bar():
    base, be = {"expire": 60, "ladder": True}, {"expire": 60, "ladder": True, "be_after_r": 1.0}
    bars = [(100, 105.5, 99, 104), (104, 104, 94, 94)]
    assert _sim(base, bars)["pnl"] == -1500 and _sim(be, bars)["pnl"] == 0
    assert _sim(be, [(100, 105.5, 96, 104), (104, 106, 101, 105)])["open_end"]     # 當根先低後高：不當作已保本出場
    assert _sim(be, [(100, 104.9, 99, 104), (104, 104, 94, 94)])["pnl"] == -1500   # 沒到 1R 不動


def test_wider_stop_is_measured_from_the_actual_entry():
    bars = [(100, 101, 94, 96), (96, 97, 89, 90)]
    assert _sim({"expire": 60, "stop_mult": 2.0}, bars)["pnl"] == -3000
    assert _sim({"expire": 60}, bars)["pnl"] == -1500
