"""會員到價提醒 ＋ 站內通知（member_alerts / member_notes，2026-10-24）。

使用者要求「提升會員的功能」。會員替自選股設定目標價／停損價，盤中到價時自動寫一則
站內通知（會員收不到 Telegram）。這裡驗證：設定需至少一個價、到價才通知、同方向當天
只提醒一次、通知可讀取與標記已讀，以及 API 需登入。
"""
import time

import pytest
from datetime import datetime, timedelta, timezone


def _today():
    return datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d")

import members
import app as app_module


@pytest.fixture()
def cl(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "cid.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "secret-for-test")
    members._ready["ok"] = False
    app_module.app.config["TESTING"] = True
    app_module._RATE.clear()
    import stock_universe as su
    uni = [{"code": "2330", "name": "台積電", "market": "TSE"}]
    monkeypatch.setattr(su, "build_full_universe", lambda force_refresh=False: uni)
    return app_module.app.test_client()


def _fresh(sub):
    members.ensure_tables()
    with members._store()._conn() as conn:
        for t in ("member_alerts", "member_notes"):
            conn.execute(f"DELETE FROM {t} WHERE sub=?", (sub,))


def _wipe_all_alerts():
    # check_member_alerts() 掃「全體」會員的提醒，測試前先清掉本機 DB 其他會員殘留的提醒，
    # 否則別的測試留下的提醒也會觸發、讓計數不準。
    members.ensure_tables()
    with members._store()._conn() as conn:
        conn.execute("DELETE FROM member_alerts")
        conn.execute("DELETE FROM member_notes")


def _login(c, sub):
    members.upsert_member(sub, f"{sub}@example.com", "測試者")
    _fresh(sub)
    c.set_cookie(members.COOKIE, members.sign({"sub": sub, "exp": int(time.time()) + 3600}))


H = {"X-TS": "1"}


def test_set_alert_validation_and_round_trip():
    sub = "g-al-1"
    _fresh(sub)
    assert members.set_alert(sub, "2330", "台積電", "TSE", None, None) == "need_price"   # 兩個都空
    assert members.set_alert(sub, "2330", "台積電", "TSE", "1050", None) == "ok"
    a = members.alerts_of(sub)
    assert len(a) == 1 and a[0]["code"] == "2330" and a[0]["target"] == 1050.0 and a[0]["stop"] is None


def test_check_fires_once_per_direction_per_day(monkeypatch):
    monkeypatch.setattr(members, "is_owner", lambda m: True)     # 12/24：盤中 MIS 判斷只給站主帳號
    sub = "g-al-2"
    _wipe_all_alerts()
    _fresh(sub)
    members.set_alert(sub, "2330", "台積電", "TSE", "1050", "960")
    import realtime
    monkeypatch.setattr(realtime, "fetch_mis", lambda pairs: {"2330": {"code": "2330", "price": 1100.0, "date": _today()}})   # 突破目標價
    assert members.check_member_alerts() == 1
    assert members.unread_count(sub) == 1
    assert members.check_member_alerts() == 0          # 同方向同一天不重複
    notes = members.notes_of(sub)
    assert notes and notes[0]["kind"] == "price_up" and "2330" in notes[0]["title"]


def test_check_stop_direction(monkeypatch):
    monkeypatch.setattr(members, "is_owner", lambda m: True)     # 12/24：盤中 MIS 判斷只給站主帳號
    sub = "g-al-3"
    _wipe_all_alerts()
    _fresh(sub)
    members.set_alert(sub, "2330", "台積電", "TSE", None, "960")
    import realtime
    monkeypatch.setattr(realtime, "fetch_mis", lambda pairs: {"2330": {"code": "2330", "price": 900.0, "date": _today()}})
    assert members.check_member_alerts() == 1
    assert members.notes_of(sub)[0]["kind"] == "price_down"


def test_no_fire_when_price_between(monkeypatch):
    monkeypatch.setattr(members, "is_owner", lambda m: True)     # 12/24：盤中 MIS 判斷只給站主帳號
    sub = "g-al-4"
    _wipe_all_alerts()
    _fresh(sub)
    members.set_alert(sub, "2330", "台積電", "TSE", "1050", "960")
    import realtime
    monkeypatch.setattr(realtime, "fetch_mis", lambda pairs: {"2330": {"code": "2330", "price": 1000.0, "date": _today()}})
    assert members.check_member_alerts() == 0 and members.unread_count(sub) == 0


def test_notes_read():
    sub = "g-al-5"
    _fresh(sub)
    members.add_note(sub, "price_up", "t", "b", "2330")
    assert members.unread_count(sub) == 1
    members.mark_notes_read(sub)
    assert members.unread_count(sub) == 0


def test_alerts_api_requires_login(cl):
    assert cl.get("/api/my/alerts").status_code == 401
    assert cl.get("/api/my/notifications").status_code == 401


def test_alerts_api_crud(cl):
    _login(cl, "g-al-6")
    assert cl.get("/api/my/alerts").get_json()["alerts"] == []
    r = cl.put("/api/my/alerts", json={"code": "2330", "target": "1050"}, headers=H)
    assert r.status_code == 200 and r.get_json()["alerts"][0]["target"] == 1050.0
    assert cl.put("/api/my/alerts", json={"code": "2330"}, headers=H).status_code == 400   # 無價
    assert cl.delete("/api/my/alerts?code=2330", headers=H).status_code == 200
    assert cl.get("/api/my/alerts").get_json()["alerts"] == []


def test_alerts_api_rejects_obvious_typos(cl, monkeypatch):
    """外行人首測 #25：上漲提醒價需高於下跌提醒價；離現價 3 倍以上視為打錯。"""
    import stock_universe as su
    uni = [{"code": "2330", "name": "台積電", "market": "TSE", "close": 1000.0}]
    monkeypatch.setattr(su, "build_full_universe", lambda force_refresh=False: uni)
    _login(cl, "g-al-7")
    bad = [{"code": "2330", "target": "900", "stop": "950"},
           {"code": "2330", "target": "999999"},
           {"code": "2330", "stop": "1"}]
    for b in bad:
        r = cl.put("/api/my/alerts", json=b, headers=H)
        assert r.status_code == 400 and r.get_json()["error"]
    r = cl.put("/api/my/alerts", json={"code": "2330", "target": "1050", "stop": "950"}, headers=H)
    assert r.status_code == 200
    r = cl.put("/api/my/alerts", json={"code": "2330"}, headers=H)
    assert r.status_code == 400 and r.get_json()["error"] == "請至少填一個提醒價"


def test_stale_quote_from_previous_day_does_not_fire(monkeypatch):
    monkeypatch.setattr(members, "is_owner", lambda m: True)     # 12/24：盤中 MIS 判斷只給站主帳號
    """2026-12-04 Codex 審查：開盤前 MIS 可能仍回上一交易日的成交價；不可用舊價發今天的通知、也不可用掉當天額度。"""
    sub = "g-al-stale"
    _wipe_all_alerts()
    _fresh(sub)
    members.set_alert(sub, "2330", "台積電", "TSE", "1050", "960")
    import realtime
    old = (datetime.now(timezone(timedelta(hours=8))) - timedelta(days=3)).strftime("%Y-%m-%d")
    monkeypatch.setattr(realtime, "fetch_mis", lambda pairs: {"2330": {"code": "2330", "price": 1100.0, "date": old}})
    assert members.check_member_alerts() == 0 and members.unread_count(sub) == 0
    monkeypatch.setattr(realtime, "fetch_mis", lambda pairs: {"2330": {"code": "2330", "price": 1100.0}})   # 沒有日期也不判斷
    assert members.check_member_alerts() == 0
    monkeypatch.setattr(realtime, "fetch_mis", lambda pairs: {"2330": {"code": "2330", "price": 1100.0, "date": _today()}})
    assert members.check_member_alerts() == 1           # 今天真的到價才通知（額度沒被舊價用掉）


def test_intraday_mis_does_not_fire_member_alerts_1224(monkeypatch):
    """12/24：盤中 MIS 價只用於站主自己的提醒；會員的提醒不在盤中觸發（OWNER-1222-MIS-OWNER-ONLY）。"""
    sub = "g-al-m1"
    _wipe_all_alerts()
    _fresh(sub)
    members.set_alert(sub, "2330", "台積電", "TSE", "1050", None)
    import realtime
    called = []
    monkeypatch.setattr(realtime, "fetch_mis", lambda pairs: called.append(pairs) or {"2330": {"price": 1100.0, "date": _today()}})
    assert members.check_member_alerts() == 0 and members.unread_count(sub) == 0
    assert called == []                                   # 沒有站主提醒時根本不打 MIS


def test_member_alerts_use_official_close_with_date_1224(monkeypatch):
    sub = "g-al-m2"
    _wipe_all_alerts()
    _fresh(sub)
    members.set_alert(sub, "2330", "台積電", "TSE", "1050", None)
    import stock_universe as su
    now = datetime.now(timezone(timedelta(hours=8)))
    day = now.strftime("%Y-%m-%d")
    uni = [{"code": "2330", "close": 1100.0, "quote_date": "2000-01-03"}]
    monkeypatch.setattr(su, "build_full_universe", lambda force_refresh=False: uni)
    assert members.check_member_alerts_official(now) == 0          # 官方還是舊日期 → 不判斷
    uni[0]["quote_date"] = day
    assert members.check_member_alerts_official(now) == 1
    n = members.notes_of(sub)[0]
    assert n["kind"] == "price_up" and f"{day} 官方收盤價 1100.0" in n["body"]
    assert members.check_member_alerts_official(now) == 0          # 同方向同一天不重複
    monkeypatch.setattr(members, "is_owner", lambda m: True)        # 站主的提醒走盤中，不重複由收盤判斷
    _wipe_all_alerts(); _fresh(sub)
    members.set_alert(sub, "2330", "台積電", "TSE", "1050", None)
    assert members.check_member_alerts_official(now) == 0


def test_watchlist_mis_overlay_owner_only_1224(monkeypatch):
    """12/24：自選股的 MIS 覆蓋只給站主；會員維持官方日行情（照實標日期）。"""
    import intraday_access, realtime
    monkeypatch.setattr(realtime, "fetch_mis", lambda pairs: {"2330": {"price": 1111.0, "date": "2099-01-01", "source": "MIS"}})
    members._MIS_CACHE.clear()
    rows = [{"code": "2330", "market": "TSE", "price": 1000.0, "quote_date": "2026-12-23"}]
    monkeypatch.setattr(intraday_access, "allowed", lambda: False)
    members._overlay_fresh_quotes(rows)
    assert rows[0]["price"] == 1000.0 and rows[0]["quote_date"] == "2026-12-23" and "quote_source" not in rows[0]
    monkeypatch.setattr(intraday_access, "allowed", lambda: True)
    members._overlay_fresh_quotes(rows)
    assert rows[0]["price"] == 1111.0 and rows[0]["quote_source"] == "MIS"
    members._MIS_CACHE.clear()
