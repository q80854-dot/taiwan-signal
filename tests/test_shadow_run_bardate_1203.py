"""2026-12-03（Render 日誌）：風控熔斷時 22:00 影子收集候選 0 筆，shadow_runs.bar_date 記成空值，
隔天 06:00 誤判「前一晚沒完成」而重複代寫（sample_slot=0600_fallback）。開始時先帶入應有資料日。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _cleanup(bd):
    from state_store import store
    with store._conn() as conn:
        conn.execute("DELETE FROM shadow_runs WHERE bar_date=?", (bd,))


def test_zero_candidate_run_still_counts_as_done():
    import shadow
    shadow.ensure_table()
    bd = "2099-11-30"
    _cleanup(bd)
    try:
        assert shadow.has_run_for(bd) is False
        shadow.begin_run("熔斷中僅影子追蹤", slot="2200", bar_date=bd)
        shadow._run["stats"]["rej_seen"] = 426        # 熔斷：候選 0 筆，但被擋樣本與對照組照常收集
        shadow._run["stats"]["ctrl_made"] = 79
        shadow.finish_run(universe=0, pre_skipped=0, pre_passed=0)
        assert shadow.has_run_for(bd) is True
    finally:
        _cleanup(bd)


def test_run_that_collected_nothing_does_not_block_0600_fallback():
    """全部標的因日 K 過期被略過（什麼都沒收到）時不算完成，隔天 06:00 照常代寫。"""
    import shadow
    shadow.ensure_table()
    bd = "2099-11-29"
    _cleanup(bd)
    try:
        shadow.begin_run("", slot="2200", bar_date=bd)
        shadow.finish_run(universe=0, pre_skipped=0, pre_passed=0)
        assert shadow.has_run_for(bd) is False
    finally:
        _cleanup(bd)


def test_bad_or_unknown_bar_date_is_not_recorded():
    import shadow
    shadow.begin_run("", slot="2200", bar_date="__unknown__")
    try:
        assert shadow._run["bar_date"] is None
    finally:
        shadow.discard_run()
    shadow.begin_run("", slot="2200")
    try:
        assert shadow._run["bar_date"] is None
    finally:
        shadow.discard_run()


def test_scanner_passes_expected_bar_date():
    p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scanner.py")
    s = open(p, encoding="utf-8").read()
    assert "bar_date=self._expected_bar_date())" in s
