"""12/28 資料作業流程：文件每一步都要對到真的程式與測試；面板不把沒核對、讀不到寫成通過。"""
import ast
import pathlib
import re
from datetime import datetime

import pytest

import data_sop
import freshness

ROOT = pathlib.Path(__file__).resolve().parent.parent
DOC = (ROOT / "docs/ops/DATA_SOP.md").read_text(encoding="utf8")


def _defs(path):
    return {n.name for n in ast.walk(ast.parse((ROOT / path).read_text(encoding="utf8"))) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}


def test_every_step_points_to_real_code_and_tests():
    code = re.findall(r"`([\w/]+\.py):(\w+)`", DOC)
    tests = re.findall(r"`(tests/\w+\.py)::(\w+)`", DOC)
    steps = [x for x in DOC.splitlines() if re.match(r"\| [1-8] ", x)]
    assert len(steps) == 8 and all("::" in x and ".py:" in x for x in steps)
    assert len(code) >= 16 and len(tests) >= 14
    for f, name in code + tests:
        assert name in _defs(f), f"{f} 沒有 {name}"


NOW = datetime(2026, 12, 28, 16, 0, tzinfo=freshness.TZ_TPE)


@pytest.fixture
def env(monkeypatch):
    from crawler import planner, validate
    monkeypatch.setattr(freshness, "_holiday_strict", lambda d: False)
    monkeypatch.setattr(freshness, "current_dates", lambda: {
        "tse_quote": "2026-12-28", "otc_quote": "2026-12-28", "foreign": "2026-12-24", "taifex": "2026-12-28",
        "inst": "2026-12-25", "margin": "2026-12-25", "foreign_holding": None})
    monkeypatch.setattr(planner, "_load", lambda: {"tse_quote": [["2026-12-24", 881], ["2026-12-28", 883]]})
    chk = {"tse_quote": [{"check": "漲跌範圍", "status": "pass", "detail": ""}],
           "taifex_futures": [{"check": "多空相抵", "status": "fail", "detail": "差 3 口"}], "taifex_pcr": [{"check": "日期", "status": "pass", "detail": ""}],
           "otc_quote": [{"check": "日期", "status": "skip", "detail": "沒有資料"}]}
    monkeypatch.setattr(validate, "run_all", lambda: chk)
    monkeypatch.setattr(data_sop, "_periodic_rows", lambda: [])


def test_daily_states_are_stated_plainly(env):
    b = data_sop.board(NOW)
    r = {x["key"]: x for x in b["rows"]}
    assert r["tse_quote"]["state"] == "ok" and r["tse_quote"]["arrived"] == "14:43" and r["tse_quote"]["check"] == "pass"
    assert r["otc_quote"]["check"] == "none" and r["otc_quote"]["check_zh"] == "還沒核對"        # 全部略過不能寫成通過
    assert r["foreign"]["state"] == "late" and "90 分鐘" in r["foreign"]["next"]
    assert r["inst"]["state"] == "wait" and r["margin"]["state"] == "wait"                          # 還沒到公布時間，不是落後
    assert r["taifex"]["check"] == "fail" and "差 3 口" in r["taifex"]["check_note"] and "不改數字" in r["taifex"]["next"]
    assert r["foreign_holding"]["date"] is None and r["foreign_holding"]["state"] != "ok"
    assert b["n_fail"] == 1 and b["error"] == []


def test_unreadable_group_is_reported_not_hidden(env, monkeypatch):
    def boom():
        raise RuntimeError("x")
    monkeypatch.setattr(data_sop, "_periodic_rows", boom)
    b = data_sop.board(NOW)
    assert b["error"] == ["財報與估值"] and b["rows"]


def test_periodic_rows_say_unloaded_instead_of_ok(monkeypatch):
    import content_audit as ca
    monkeypatch.setattr(ca, "current", lambda: {"checked": {"revenue": 1990, "income": 0}, "guard": [], "items": {}, "counts": {}, "at": 0})
    monkeypatch.setattr(ca, "owner_view", lambda n: {"rows": [{"action": ca.HOLD, "released": False, "rule": "R1"}, {"action": ca.HOLD, "released": True, "rule": "R1"}]})
    r = {x["key"]: x for x in data_sop._periodic_rows()}
    assert r["audit_revenue"]["held"] == 1 and r["audit_revenue"]["check"] == "fail"
    assert r["audit_income"]["state"] == "none" and r["audit_income"]["check"] == "none"


def test_owner_only():
    import json
    from assets import strip_owner_only
    pol = json.loads((ROOT / "tests/data/route_policy_1206.json").read_text(encoding="utf8"))
    assert pol["routes"]["GET /api/admin/data-sop"] == "owner" if "routes" in pol else pol["GET /api/admin/data-sop"] == "owner"
    page = strip_owner_only((ROOT / "templates/dashboard.html").read_text(encoding="utf8"))
    assert "dsLoad()" not in page.replace("typeof dsLoad==='function')dsLoad()", "") and "ds-out" not in page
