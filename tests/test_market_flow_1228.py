# -*- coding: utf-8 -*-
"""12/28 籌碼走勢：融資餘額逐日序列只給確定來自證交所的日子；讀不到是 None；前端缺的日子留空不補。"""
import json
import subprocess
from datetime import datetime
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def ui(monkeypatch):
    import state_store
    import ui_data
    monkeypatch.setattr(ui_data, "_now", lambda: datetime(2026, 12, 28, 18, 0))
    with state_store.store._conn() as conn:
        conn.execute("DELETE FROM margin_chg_daily_history")
    state_store.store.upsert_margin_chg_daily("2026-12-22", 350000000, 0.1)
    state_store.store.set_meta("margin_balance_history", [
        {"date": "20261223", "balance": 351000000}, {"date": "20261224", "balance": 352000000, "src": "finmind"},
        {"date": "20261225", "balance": 353000000, "src": "twse_official"}, {"date": "20270105", "balance": 1, "src": "twse_official"}])
    yield ui_data
    with state_store.store._conn() as conn:
        conn.execute("DELETE FROM margin_chg_daily_history")
    state_store.store.set_meta("margin_balance_history", [])


def test_members_only_see_official_days(ui, monkeypatch):
    monkeypatch.setattr(ui, "_owner", lambda: False)
    assert ui.margin_history() == [{"d": "2026-12-22", "v": 3500.0}, {"d": "2026-12-25", "v": 3530.0}]


def test_owner_sees_the_rest_with_its_source(ui, monkeypatch):
    monkeypatch.setattr(ui, "_owner", lambda: True)
    assert [(x["d"][-2:], x.get("src")) for x in ui.margin_history()] == [("22", None), ("23", "unknown"), ("24", "finmind"), ("25", None)]


def test_endpoint_reports_unreadable_margin_as_none(monkeypatch):
    import app
    import taifex
    import ui_data
    monkeypatch.setattr(taifex, "summary", lambda *a, **k: {"date": "2026-12-25", "history": []})
    monkeypatch.setattr(ui_data, "margin_history", lambda *a: (_ for _ in ()).throw(RuntimeError("x")))
    r = app.app.test_client().get("/api/taifex")
    assert r.status_code == 200 and r.get_json()["margin_history"] is None and r.get_json()["date"] == "2026-12-25"


def _rows(tx):
    src = (ROOT / "templates/dashboard/34h-market-flow.js").read_text(encoding="utf-8")
    js = "const v5Num=v=>v==null||v===''||!isFinite(+v)?null:+v;" + src + f"\nconsole.log(JSON.stringify(m6FlowRows({json.dumps(tx)})));"
    r = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_missing_days_stay_empty_on_the_shared_axis():
    R = _rows({"history": [{"d": "2026-12-22", "foreign": -5, "pcr": 101.5}, {"d": "2026-12-24", "foreign": 0, "pcr": None}],
               "history_missing": ["2026-12-23"], "margin_history": [{"d": "2026-12-24", "v": 3500.0}]})
    assert [x["d"][-2:] for x in R] == ["22", "23", "24"]
    assert (R[1]["f"], R[1]["p"], R[1]["m"]) == (None, None, None) and R[2]["f"] == 0 and R[2]["p"] is None and R[0]["m"] is None
