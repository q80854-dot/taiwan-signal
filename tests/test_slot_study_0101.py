"""同日名額排序研究：排序、差值與帳戶名額的算法（不需要外部資料）。"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "research"))
import slot_study_0101 as S  # noqa: E402


def _row(t, key, r, d="2024-01-02", ex="2024-01-05"):
    return {"d": d, "t": t, "r": r, "S0": key, "exit": ex}


def test_order_ties_and_missing_last():
    rows = [_row("3", None, 0), _row("2", 1, 0), _row("1", 1, 0), _row("4", 0, 0)]
    assert [x["t"] for x in S.order(rows, "S0")] == ["4", "1", "2", "3"]


def test_edge_is_top_k_minus_same_day_average_and_skips_small_days():
    by = {"a": [_row("1", 0, 9.0), _row("2", 1, 1.0), _row("3", 2, -1.0)], "b": [_row("1", 0, 5.0), _row("2", 1, 1.0)]}
    assert S.edge(by, "S0", 2) == {"a": [5.0 - 3.0]}
    assert S.edge(by, "S0", 2, clip=3) == {"a": [2.0 - 1.0]}


def test_account_holds_at_most_three_and_frees_slot_after_exit():
    day1 = [_row(str(i), i, 1.0) for i in range(5)]
    day2 = [_row("9", 0, 1.0, d="2024-01-04")]
    day3 = [_row("8", 0, 1.0, d="2024-01-05")]
    assert S.account(day1 + day2 + day3, lambda x: x["S0"])[0] == 4


def test_features_ignore_bars_after_signal_day():
    n = 300
    h = {"dates": [str(i) for i in range(n)], "c": [10.0] * n, "h": [10.0] * n, "v": [1000] * n}
    h["ix"] = {d: i for i, d in enumerate(h["dates"])}
    before = S.features(h, "200")
    for k in ("c", "h", "v"):
        h[k][201:] = [999.0] * (n - 201)
    assert S.features(h, "200") == before == (10000.0, 1.0, 0.0)


def test_report_matches_result_file():
    r = json.load(open(os.path.join(ROOT, "research", "slot_study_0101_result.json"), encoding="utf-8"))
    doc = open(os.path.join(ROOT, "docs", "research", "SLOT_STUDY_0101.md"), encoding="utf-8").read()
    assert r["n"] == 4915 and not any(v["pass"] for v in r["rules"].values())
    for v in r["rules"].values():
        for p in ("train", "valid", "all"):
            lo, hi = v[p]["ci95"]
            f = lambda x: "0.000" if x == 0 else f"{x:+.3f}".replace("-", "−")
            assert f"{f(v[p]['diff'])}（{f(lo)}～{f(hi)}）" in doc
