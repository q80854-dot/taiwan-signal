"""12/27：排程表由程式產生；同一秒不可擠太多工作（網站、排程、掃描在同一個 1 CPU 程序裡）。"""
import datetime as dt

import pytest

from scripts import schedule_table as st

MAX_SAME_SECOND = 4


@pytest.fixture(scope="module")
def jobs():
    return st.collect()


@pytest.mark.parametrize("day", [dt.date(2026, 12, 28) + dt.timedelta(days=i) for i in range(7)])
def test_no_second_is_crowded(jobs, day):
    bad = {t: ids for t, ids in st.fires(jobs, day).items() if len(ids) > MAX_SAME_SECOND}
    assert not bad, f"{day} 同一秒超過 {MAX_SAME_SECOND} 個工作，請用 second= 錯開：{bad}"


def test_crowding_is_detected(jobs):
    extra = [(f"x{i}", None, j[2], {}) for i in range(5) for j in jobs if j[0] == "intraday_check"]
    assert max(len(v) for v in st.fires(jobs + extra, dt.date(2026, 12, 28)).values()) > MAX_SAME_SECOND


def test_document_matches_code(jobs):
    assert st.DOC.read_text(encoding="utf-8") == st.render(jobs), "請執行 python scripts/schedule_table.py"


def test_collect_does_not_start_anything(jobs):
    import app
    assert len(jobs) == len({j[0] for j in jobs}) and not getattr(app.scheduler, "running", False)


def test_selection_lookup_uses_index(tmp_path):
    import sqlite3
    import shadow
    src = open(shadow.__file__, encoding="utf-8").read()
    c = sqlite3.connect(":memory:")
    c.execute("CREATE TABLE shadow_selection (id INTEGER PRIMARY KEY, run_id TEXT, target_session TEXT)")
    line = next(x.strip() for x in src.split("\n") if "idx_shadow_sel_target" in x)
    c.execute(line)
    plan = " ".join(str(r) for r in c.execute("EXPLAIN QUERY PLAN SELECT run_id FROM shadow_selection WHERE target_session=? ORDER BY id", ("x",)))
    assert "idx_shadow_sel_target" in plan
