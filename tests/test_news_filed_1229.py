"""12/29 新公布的月營收與季報清單：依取得日、沒有基期不算、底稿不列、會員可看、只讀資料庫。資料虛構。"""
import json

import pytest

import app as appmod
import filed_list
import my_events

T = "2026-12-29"


@pytest.fixture
def seen(monkeypatch):
    my_events.ensure_tables()
    st = my_events._store()
    rows = [("revenue", "9901", "2026-11", "2026-12-28", {"revenue": 150000, "ly": 100000, "pm": 200000, "streak": 3}),
            ("revenue", "9902", "2026-11", "2026-12-28", {"revenue": 0, "ly": 0, "pm": None, "streak": 0}),
            ("revenue", "9903", "2026-11", "2026-12-10", {"revenue": 5, "ly": 10, "pm": 5, "streak": 0}),
            ("revenue", "9904", "2026-11", "", {"revenue": 5, "ly": 10, "pm": 5}),                      # 第一次執行的底稿
            ("revenue", "9905", "2026-09", "2026-10-09", {"revenue": 5, "ly": 10, "pm": 5}),            # 超過 45 天
            ("quarter", "9901", "2026Q3", "2026-12-28", {"eps": -0.5, "eps_ly": None, "name": "測試股A"})]
    with st._conn() as c:
        c.execute("DELETE FROM feed_seen")
        for r in rows:
            c.execute("INSERT INTO feed_seen (kind,code,period,seen_on,data) VALUES (?,?,?,?,?)", (*r[:4], json.dumps(r[4], ensure_ascii=False)))
    yield
    with st._conn() as c:
        c.execute("DELETE FROM feed_seen")


def test_latest_day_growth_and_missing_base(seen):
    r = filed_list.listing("revenue", names=lambda: {"9901": {"name": "測試股A", "sector": "半導體業"}}, today=T)
    assert r["day"] == "2026-12-28" and r["days"] == [{"day": "2026-12-28", "n": 2}, {"day": "2026-12-10", "n": 1}]
    a, b = r["items"]
    assert a == {"code": "9901", "name": "測試股A", "sector": "半導體業", "period": "2026-11", "revenue": 150000000, "yoy": 50.0, "mom": -25.0, "streak": 3}
    assert b["revenue"] == 0 and b["yoy"] is None and b["mom"] is None and b["name"] == ""              # 基期是 0 或沒有：不算


def test_pick_day_and_bad_input(seen):
    assert [x["code"] for x in filed_list.listing("revenue", "2026-12-10", today=T)["items"]] == ["9903"]
    assert filed_list.listing("亂填", "' OR 1=1 --", today=T)["day"] == "2026-12-28"
    q = filed_list.listing("quarter", today=T)["items"][0]
    assert q["eps"] == -0.5 and q["eps_ly"] is None and q["name"] == "測試股A"


def test_empty_does_not_ask_for_names(seen):
    r = filed_list.listing("quarter", names=lambda: pytest.fail("沒有資料時不必讀公司清單"), today="2027-06-01")
    assert r["days"] == [] and r["day"] is None and r["items"] == [] and r["since"] == filed_list.SINCE


def test_route_survives_without_names_and_reports_failure(seen, monkeypatch):
    import req_budget
    import routes.research as rr
    def late(key, fn, budget, join_budget=None):
        raise req_budget.Pending(key, 4)
    monkeypatch.setattr(req_budget, "run", late)
    with appmod.app.test_request_context("/api/news/filed?kind=quarter"):
        assert rr.api_news_filed().status_code == 200
    def boom(*a, **k):
        raise RuntimeError("x")
    monkeypatch.setattr(filed_list, "listing", boom)
    with appmod.app.test_request_context("/api/news/filed"):
        res, code = rr.api_news_filed()
    assert code == 503 and "暫時無法讀取" in res.get_json()["error"]


def test_strategy_code_does_not_read_it():
    import pathlib
    for f in ("scanner.py", "signal_engine.py", "risk_manager.py", "fund_score.py", "backtest.py"):
        p = pathlib.Path(__file__).resolve().parent.parent / f
        assert not p.exists() or "filed_list" not in p.read_text(encoding="utf-8")
