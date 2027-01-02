"""到價提醒：每個方向多個價位（12/29，member_alert_levels）。判斷規則和第一個價位相同，每個價位各自計算。"""
import pytest

import members
import price_alerts
import realtime
import records
from tests.test_member_alerts import H, _login, _today, _wipe_all_alerts, cl  # noqa: F401

SUB = "lv-1"


@pytest.fixture()
def w(monkeypatch):
    _wipe_all_alerts()
    with members._store()._conn() as c:
        c.execute("DELETE FROM member_alert_levels")
    px = {"v": None}
    monkeypatch.setattr(realtime, "fetch_mis", lambda pairs: {"2330": {"code": "2330", "price": px["v"], "date": _today()}} if px["v"] else {})
    return px


def _set(t, s, **more):
    return members.set_alert(SUB, "2330", "測試股", "TSE", t, s, more or None)


def _more():
    return [(x["side"], x["price"], x["fired"]) for x in members.alerts_of(SUB)[0]["more"]]


def test_each_level_fires_on_its_own(w):
    assert _set(100, 80, target=[110, 105], stop=[75]) == "ok"
    assert _more() == [("target", 105.0, None), ("target", 110.0, None), ("stop", 75.0, None)]
    w["v"] = 90.0
    assert members.check_member_alerts() == 0
    w["v"] = 106.0
    assert members.check_member_alerts() == 2 and members.check_member_alerts() == 0        # 100、105 各一次，不重複
    w["v"] = 111.0
    assert members.check_member_alerts() == 1
    assert [x[2] for x in _more()] == [_today(), _today(), None]
    body = " ".join(n["body"] for n in members.notes_of(SUB))
    assert all(f"上漲提醒價 {p} 元" in body for p in (100, 105, 110)) and "下跌提醒價" not in body and "106" not in body    # 不寫現價


def test_edit_keeps_untouched_levels(w):
    _set(100, None, target=[105, 110])
    w["v"] = 106.0
    assert members.check_member_alerts() == 2
    assert _set(100, None, target=[105, 120]) == "ok"                 # 105 沒有改：今天不再通知
    assert _more() == [("target", 105.0, _today()), ("target", 120.0, None)] and members.check_member_alerts() == 0
    assert _set(100, None) == "ok" and len(_more()) == 2              # 沒有提到其他價位：維持原樣
    assert members.set_alert(SUB, "2330", "測試股", "TSE", 100, None, {}) == "ok" and _more() == []


def test_only_extra_levels_and_duplicates(w):
    assert _set(None, None, target=[100, "100.00", 0, None, "x"]) == "ok" and _more() == [("target", 100.0, None)]
    w["v"] = 101.0
    assert members.check_member_alerts() == 1
    assert _set(None, None, target=[]) == "need_price"
    assert _set(100, None, target=[100]) == "ok" and _more() == []    # 和第一個價位相同就只留一個


def test_changed_while_checking_is_not_sent(w, monkeypatch):
    _set(200, None, target=[100])
    w["v"] = 101.0
    real = members._alert_hit

    def hit(r, *a):
        got = real(r, *a)
        if got:
            with members._store()._conn() as c:
                c.execute("DELETE FROM member_alert_levels")
        return got
    monkeypatch.setattr(members, "_alert_hit", hit)
    assert members.check_member_alerts() == 0 and members.notes_of(SUB) == []


def test_levels_reach_the_fetch_list(w):
    _set(100, 80, target=[110], stop=[70])
    members.check_member_alerts()
    assert sorted(price_alerts._codes["2330"]["up"]) == [100, 110] and sorted(price_alerts._codes["2330"]["down"]) == [70, 80]


def test_remove_delete_and_export(w):
    _set(100, None, target=[110], stop=[70])
    with members._store()._conn() as c:
        rows = [r for r in records.export_rows(c, SUB) if r[0] == "到價提醒"]
        assert sorted((r[2], r[7], r[8]) for r in rows if r[7]) == [("2330", 100.0, None), ("2330", 110.0, None)]
        assert [(r[7], r[8]) for r in rows if r[8]] == [(None, 70.0)]
    members.remove_alert(SUB, "2330")
    with members._store()._conn() as c:
        assert c.execute("SELECT COUNT(*) AS n FROM member_alert_levels").fetchone()["n"] == 0
    assert "member_alert_levels" in members.MEMBER_TABLES


def test_api(cl, w):  # noqa: F811
    _login(cl, SUB)
    put = lambda **k: cl.put("/api/my/alerts", json={"code": "2330", **k}, headers=H)
    assert put(target=100, stop=80, more={"target": [105], "stop": []}).status_code == 200
    a, = cl.get("/api/my/alerts").get_json()["alerts"]
    assert [(m["side"], m["price"]) for m in a["more"]] == [("target", 105.0)]
    assert "上漲提醒價要高於" in put(target=100, more={"stop": [100]}).get_json()["error"]
    for bad in ([1, 2, 3], [0], ["x"], ["inf"], "5"):
        assert put(target=100, more={"target": bad}).status_code == 400, bad
    assert put(target=100, more=[1]).status_code == 400
