"""2026-12-03：全市場三大法人加總——某日只存到部分個股時不可當成全市場數字。"""
import app as appmod


def _day(d, n, f=100):
    return {"date": d, "foreign": f, "trust": 1, "dealer": 1, "total": f + 2, "n": n}


def test_partial_day_blanked_and_flagged():
    days = [_day("2026-12-03", 12, f=-656)] + [_day(f"2026-11-{x:02d}", 1340) for x in (28, 27, 26, 25, 24)]
    out = appmod._inst_flow_mark_partial(days)
    assert out[0]["partial"] is True and out[0]["foreign"] is None and out[0]["total"] is None
    assert out[0]["n"] == 12 and out[0]["n_expected"] == 1340
    assert all(not d.get("partial") and d["foreign"] == 100 for d in out[1:])
    # 部分日不能被算進 5 日合計
    assert appmod._inst_window_sum(out, 5, "foreign") is None


def test_full_days_untouched_and_small_history_passthrough():
    days = [_day("2026-12-03", 1338), _day("2026-12-02", 1342), _day("2026-12-01", 1340)]
    assert appmod._inst_flow_mark_partial(days) == days
    two = [_day("2026-12-03", 5), _day("2026-12-02", 1342)]
    assert appmod._inst_flow_mark_partial(two) == two   # 歷史不足 3 天，無基準 → 不判定
