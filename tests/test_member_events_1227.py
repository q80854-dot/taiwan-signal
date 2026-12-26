"""2026-12-27 自選股事件提醒：除權息（下一個交易日）、法說會（今天起到下一個交易日前）。只給加了該檔的會員、每人每天一則。"""
import time

import pytest

import app as A
import calendar_events
import material_news
import members
import scheduled_jobs as J

T, N = "2026-12-25", "2026-12-28"                       # 週五 → 下週一
EX = [{"code": "2330", "name": "台積電", "date": N, "type": "息"}, {"code": "2603", "name": "長榮", "date": "2026-12-29", "type": "息"},
      {"code": "0056", "name": "元大高股息", "date": N, "type": "權息"}]
CF = [{"code": "3008", "name": "大立光", "date": T, "time": "14:00", "changed": False},
      {"code": "1101", "name": "台泥", "date": "2026-12-27", "time": "", "changed": True},
      {"code": "2603", "name": "長榮", "date": N, "time": "10:00", "changed": False}]


@pytest.fixture()
def people():
    members.ensure_tables()
    subs = [f"ev{time.time_ns()}{i}" for i in range(3)]
    for s in subs:
        members.upsert_member(s, f"{s}@example.com", "測試者")
    with members._store()._conn() as c:
        c.execute("DELETE FROM member_watch")
        for s, code, name in ((subs[0], "2330", "台積電"), (subs[0], "3008", "大立光"), (subs[1], "2603", "長榮"), (subs[2], "2330", "台積電")):
            c.execute("INSERT INTO member_watch (sub, grp, code, name, market, added_at) VALUES (?,?,?,?,?,?)", (s, "g", code, name, "TSE", ""))
    yield subs
    with members._store()._conn() as c:
        c.execute("DELETE FROM member_watch")


def test_note_text_and_date_window():
    title, body, code = members.event_note({"2330": "", "0056": "元大高股息", "2603": "長榮", "3008": "大立光", "1101": "台泥"}, T, N, EX, CF)
    assert title == "自選股：2 檔將除權息、2 場法說會" and code == ""
    assert "12/28 除權息：台積電（2330）除息、元大高股息（0056）除權息。今天收盤仍持有才能參加。" in body
    assert "法說會：大立光（3008）今天 14:00、台泥（1101）12/27，公司另有更正公告。" in body     # 週末的也提早說
    assert "長榮" not in body                                                              # 12/29 除息、12/28 法說都還沒輪到
    assert members.event_note({"9999": "x"}, T, N, EX, CF) is None
    many = [{"code": str(1000 + i), "name": f"股票{i}", "date": N, "type": "息"} for i in range(10)]
    t2, b2, _ = members.event_note({x["code"]: x["name"] for x in many}, T, N, many, [])
    assert "10 檔" in t2 and "另有 4 檔" in b2 and len(b2) < 400


def test_only_own_watchlist_once_a_day_and_can_turn_off(people):
    a, b, c = people
    members.set_prefs(c, {"events": False})
    assert members.send_event_notes(T, N, EX, CF) == 1
    assert members.send_event_notes(T, N, EX, CF) == 0                                       # 重跑、重啟不重發
    got = members.notes_of(a)
    assert len(got) == 1 and got[0]["kind"] == "events" and "台積電" in got[0]["body"] and "大立光" in got[0]["body"]
    assert members.notes_of(b) == [] and members.notes_of(c) == []
    members.set_prefs(c, {"events": True})
    assert members.send_event_notes(T, N, EX, CF) == 1 and members.notes_of(c)[0]["code"] == "2330"


def test_job_waits_when_source_missing_then_reports(monkeypatch):
    calls, failed = [], []
    monkeypatch.setattr(J, "_tw_market_closed_today", lambda now=None: False)
    monkeypatch.setattr(J, "_job_failed", lambda n, e, **k: failed.append(n))
    monkeypatch.setattr(calendar_events, "get_ex_dividend", lambda days=60: {"items": EX, "unavailable_markets": ["上櫃"]})
    monkeypatch.setattr(material_news, "conferences_cached", lambda: {"items": CF})
    monkeypatch.setattr(members, "send_event_notes", lambda *a: calls.append(a) or 0)
    J.job_member_events()
    assert calls == [] and failed == []                                                      # 第一次先不發
    J.job_member_events(True)
    assert len(calls) == 1 and calls[0][0] < calls[0][1] and failed == ["job_member_events"]
    monkeypatch.setattr(J, "_tw_market_closed_today", lambda now=None: True)
    J.job_member_events(True)
    assert len(calls) == 1                                                                    # 休市不發
    assert "job_member_events" in J._PRIVATE_JOBS and A.job_member_events is J.job_member_events
