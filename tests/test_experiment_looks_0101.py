"""固定判定時點與 E12～E16（2027-01-01 站主核准 OWNER-0101-QUANT）。"""
import random
from datetime import date, timedelta

import pytest

import execution
import experiment_looks as L
import experiments as ex
import quant_stats as qs
import shadow


@pytest.fixture(autouse=True)
def later(monkeypatch):
    monkeypatch.setattr(ex, "_today", lambda: "2028-12-31")


def _days(n, start="2027-01-04"):
    d, out = date.fromisoformat(start), []
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


def _row(day, r, kind="candidate", reject=None, alt=None, f=None, t="A"):
    return {"bar_date": day, "ticker": t, "kind": kind, "direction": "buy", "status": "closed", "champion_r": r, "champion_status": "final",
            "champion_exit_date": day, "f": {**(f or {}), **({"reject": reject} if reject else {})}, "alt": alt or {}, "score": 80}


def _report(monkeypatch, rows, controls=()):
    monkeypatch.setattr(ex, "_load_rows", lambda: [dict(r) for r in rows])
    monkeypatch.setattr(ex, "_load_controls", lambda: [dict(r) for r in controls])
    return {e["id"]: e for e in ex.report()["experiments"]}


def _edge(n, gap, noise=0.3, seed=3):
    """每天 4 檔停損放寬後（同風險口徑）多 gap 的候選。"""
    g = random.Random(seed)
    out = []
    for d in _days(n):
        for t in "ABCDEF":
            c = g.gauss(0, 1)
            out.append(_row(d, c, t=t, alt={"stop15": {"status": "final", "r": (c + gap + g.gauss(0, noise)) * 1.5}}))
    return out


def test_no_verdict_before_day_120_even_when_the_old_rule_would_decide(monkeypatch):
    rows = [_row(d, 1.0 + 0.1 * (i % 3), "rejected", "short_off") for d in _days(100) for i in range(4)]
    for r in rows:
        r["direction"] = "sell"
    o = _report(monkeypatch, rows)["E04"]["oos"]
    assert o["daily_rule"]["verdict"] in ("supported", ex.HOLM_FAIL_VERDICT, "fragile")          # 舊規則早就下結論
    assert o["verdict"] == "insufficient" and "滿期 100 個" in o["verdict_note"] and o["judged"] is None


def test_first_look_uses_only_the_first_120_days_and_never_changes(monkeypatch):
    rows = _edge(120, 0.4)
    a = _report(monkeypatch, rows)["E15"]
    assert a["oos"]["verdict"] == "supported" and a["oos"]["judged"]["n"] == 120 and a["holm_ref"]["reject"] and a["holm_ref"]["m"] == 5
    assert abs(a["oos"]["judged"]["estimate"] - 0.4) < 0.05
    later = [_row(d, 0.0, t=t, alt={"stop15": {"status": "final", "r": -9.0}}) for d in _days(300)[120:] for t in "ABCDEF"]
    b = _report(monkeypatch, rows + later)["E15"]
    assert b["oos"]["judged"]["estimate"] == a["oos"]["judged"]["estimate"] and b["oos"]["verdict"] == "supported"      # 已經有結論就不再改
    assert b["oos"]["looks"][1]["reached"] and b["oos"]["diff"] < 0                                                 # 最新的數字照實列出


def test_second_look_ends_the_experiment(monkeypatch):
    o = _report(monkeypatch, _edge(120, 0.03, noise=1.2))["E15"]["oos"]
    assert o["verdict"] == "inconclusive" and "下一次在第 250 個" in o["verdict_note"]
    o = _report(monkeypatch, _edge(250, 0.03, noise=1.2))["E15"]["oos"]
    assert o["judged"]["n"] == 250 and (o["verdict"] != "inconclusive" or "這個實驗結束" in o["verdict_note"])


def test_immature_days_are_not_counted(monkeypatch):
    monkeypatch.setattr(ex, "_today", lambda: _days(130)[-1])
    o = _report(monkeypatch, _edge(130, 0.4))["E15"]["oos"]
    assert o["verdict"] == "insufficient" and o["n_days"] < 90


def test_wider_stop_is_compared_at_the_same_risk():
    p = L._pairs(L.NEW_REGISTRY[3], [_row("2027-01-04", -1.0, alt={"stop15": {"status": "final", "r": -1.5}})], [], "2027-12-31")
    assert p["treat"] == [-1.0] and p["a"] == {"2027-01-04": [0.0]}                    # 都停損：同風險口徑一樣是 −1R


def test_tail_only_edge_is_not_supported(monkeypatch):
    g = random.Random(5)
    rows = []
    for d in _days(125):
        for i, t in enumerate("ABCDEF"):
            c = g.gauss(0, 0.2)
            rows.append(_row(d, c, t=t, alt={"stop15": {"status": "final", "r": (30.0 if i == 0 else c - 0.75) * 1.5}}))
    o = _report(monkeypatch, rows)["E15"]["oos"]
    assert o["verdict"] == "tail_dependent"


def test_control_difference_replaces_the_absolute_endpoint(monkeypatch):
    g = random.Random(9)
    rows, ctrl = [], []
    for d in _days(125):
        m = g.gauss(-0.3, 1.5)                                                           # 大盤那天的漲跌：兩邊都有
        rows += [_row(d, m + 0.3 + g.gauss(0, 0.2), "rejected", "gate_weekly_long", t=t) for t in "ABCD"]
        ctrl += [_row(d, m + g.gauss(0, 0.2), "control", t=t) for t in "EFGH"]
    by = _report(monkeypatch, rows, ctrl)
    assert by["E12"]["oos"]["verdict"] == "supported" and "不代表會賺錢" in by["E12"]["oos"]["verdict_note"]
    old = by["E05"]
    assert old["replaced_by"] == "E12" and old["oos"]["verdict"] == "replaced" and old["holm_ref"] is None and "looks" not in old["oos"]
    assert old["oos"]["n_final"] == 500 and old["oos"]["daily_rule"]["verdict"]                                     # 原本的數字照算
    assert {by[k]["replaced_by"] for k in ("E05", "E06", "E11")} == {"E12", "E13", "E14"}


@pytest.mark.parametrize("f,want", [({"rev_yoy": 5.0, "rev_ym": "2027-03"}, True), ({"rev_yoy": -1, "rev_ym": "2027-02"}, False),
                                    ({"rev_yoy": 0, "rev_ym": "2027-03"}, False), ({"rev_yoy": 5.0}, None), ({"rev_ym": "2027-03"}, None),
                                    ({"rev_yoy": 5.0, "rev_ym": "2027-01"}, None), ({"rev_yoy": 5.0, "rev_ym": "2027-05"}, None)])
def test_revenue_needs_a_recent_month(f, want):
    assert L.rev_positive(_row("2027-04-05", 0.0, f=f)) is want


def test_revenue_month_is_recorded():
    assert shadow._rev_ym("11511") == "2026-11" and shadow._rev_ym("11601") == "2027-01"
    assert [shadow._rev_ym(x) for x in (None, "", "202611", "11513", "abcde")] == [None] * 5


def test_rows_before_registration_never_count(monkeypatch):
    rows = [_row(d, 0.0, f={"rev_yoy": 9.0, "rev_ym": d[:7]}, alt={"stop15": {"status": "final", "r": 9.0}}) for d in _days(20, "2026-11-20")]
    by = _report(monkeypatch, rows)
    n = sum(1 for r in rows if r["bar_date"] >= L.NEW_OOS_START)
    assert 0 <= by["E15"]["oos"]["n_days"] == by["E16"]["oos"]["n_days"] == n < 20


def test_wider_stop_track_is_recorded_even_with_the_same_expiry():
    bars = [{"bar_date": "2027-01-05", "open": 100, "high": 101, "low": 94, "close": 95, "volume": 1000}] + [
        {"bar_date": (date(2027, 1, 5) + timedelta(days=i)).isoformat(), "open": 95 + i, "high": 97 + i, "low": 94 + i, "close": 96 + i, "volume": 1000}
        for i in range(1, 75)]
    row = {"entry": 100, "stop": 95, "tp1": 110, "tp2": 120, "tp3": 130, "bar_date": "2027-01-04", "direction": "buy", "ticker": "TST.TW",
           "features": '{"sl_atr": 2}', "expire_days": 60}
    out = shadow._alt_exit_tracks(row, bars)
    assert "hold60" not in out and out["stop15"]["status"] == "final" and out["stop15"]["r"] > 0        # 95 停損會被洗掉，92.5 不會
    assert execution.EXIT_CHALLENGERS["stop15"]["stop_mult"] == L.NEW_REGISTRY[3]["stop_mult"] == 1.5


def test_definitions_are_registered():
    for e in L.NEW_REGISTRY:
        doc = open(e["doc"], encoding="utf-8").read()
        assert f"id: {e['id']}\n" in doc and "looks: [120, 250]" in doc and "size = 5" in doc and "registered_at: 2027-01-01" in doc
        assert e["filter"] in doc and e["hypothesis"] in doc
    ids = [e["id"] for e in ex.REGISTRY + ex.BLOCKED_REGISTRY + ex.ALT_EXIT_REGISTRY + L.NEW_REGISTRY]
    assert len(ids) == len(set(ids)) == 16


def test_interval_level():
    assert abs(qs.t_crit(10, 0.025) - 2.634) < 0.005 and qs.t_crit(10) == qs.t_crit95(10) and abs(qs.z_crit(0.025) - 2.2414) < 1e-3
    g = random.Random(1)
    by = {d: [g.gauss(0, 1)] for d in _days(100)}
    a, b = qs.block_mean_ci(by, 3), qs.block_mean_ci(by, 3, alpha=0.025)
    assert b[0] < a[0] and b[1] > a[1]


def test_false_positive_rate_of_the_two_looks():
    """真實效果 0、逐日獨立：兩次判定合計的誤判率要在 5% 附近（只看單側支持，應 ≤ 5%）。"""
    hit = 0
    for s in range(120):
        g = random.Random(1000 + s)
        by = {d: [g.gauss(0, 1)] for d in _days(250)}
        ds = sorted(by)
        for n in L.LOOK_DAYS:
            lo, _ = qs.block_mean_ci({d: by[d] for d in ds[:n]}, 1, n_boot=300, alpha=L.LOOK_ALPHA)
            if lo > 0:
                hit += 1
                break
    assert hit / 120 <= 0.06


def test_guard_scan_never_reads_the_new_module():
    for f in ("scanner.py", "signal_engine.py", "risk_manager.py", "data_fetcher.py", "app.py", "backtester.py"):
        assert "experiment_looks" not in open(f, encoding="utf-8").read(), f


def _lk(est, lo, hi, weak=None):
    return {"estimate": est, "ci": [lo, hi], **({"weak": weak} if weak else {})}


def test_correction_uses_the_weaker_of_raw_and_clipped_and_a_fixed_threshold():
    ev = {"id": "E15", "family": L.FAMILY}
    assert L._fixed_ref(ev, _lk(0.5, 0.3, 0.7), 5)["reject"] is True
    r = L._fixed_ref(ev, _lk(0.5, 0.3, 0.7, weak=(0.1, 0.005, 0.195)), 5)
    assert r["reject"] is False and r["estimate"] == 0.1 and r["ci_adj"][0] < 0.005 and abs(r["alpha_adj"] - 0.005) < 1e-12
    assert L._fixed_ref(ev, _lk(None, None, None), 5)["reject"] is False


def test_a_settled_verdict_does_not_depend_on_other_experiments(monkeypatch):
    rows = _edge(125, 0.4)
    alone = _report(monkeypatch, rows)["E15"]
    extra = [_row(d, 0.5 + 0.1 * (i % 3), "rejected", "gate_weekly_long", t=f"X{i}") for d in _days(125) for i in range(4)]
    ctrl = [_row(d, 0.0, "control", t="C") for d in _days(125)]
    both = _report(monkeypatch, rows + extra, ctrl)["E15"]
    assert both["holm_ref"] == alone["holm_ref"] and both["oos"]["verdict"] == alone["oos"]["verdict"]


def test_overlap_counts_the_longer_leg():
    rows = [_row(d, 0.0, alt={"stop15": {"status": "final", "r": 0.1, "exit_date": (date.fromisoformat(d) + timedelta(days=50)).isoformat()}})
            for d in _days(200)]
    assert L._measure(L.NEW_REGISTRY[3], rows, [], "2028-01-01")["overlap"]["overlap_days"] > 25        # 正式出場都是當天，仍以放寬那邊為準
