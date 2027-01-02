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
    import price_alerts
    price_alerts._roll("reset")                      # 其他測試留下的「已看過的成交時間」不可帶過來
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
    sub = "g-al-3"
    _wipe_all_alerts()
    _fresh(sub)
    members.set_alert(sub, "2330", "台積電", "TSE", None, "960")
    import realtime
    monkeypatch.setattr(realtime, "fetch_mis", lambda pairs: {"2330": {"code": "2330", "price": 900.0, "date": _today()}})
    assert members.check_member_alerts() == 1
    assert members.notes_of(sub)[0]["kind"] == "price_down"


def test_no_fire_when_price_between(monkeypatch):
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


def _no_mis(monkeypatch, calls=None):
    import realtime
    monkeypatch.setattr(realtime, "alert_get", lambda codes=None, **k: {})
    monkeypatch.setattr(realtime, "fetch_mis", lambda pairs: (calls.append(pairs) if calls is not None else None) or {})


def test_alert_uses_snapshot_backup_when_mis_blocked_1224(monkeypatch):
    """2026-12-24 站主指示：到價提醒用盤中價，MIS（新加坡）抓不到時改用快照裡已核對的備援價（鉅亨／Yahoo）。"""
    sub = "g-al-bk"
    _wipe_all_alerts()
    _fresh(sub)
    members.set_alert(sub, "2330", "台積電", "TSE", "1050", None)
    calls = []
    _no_mis(monkeypatch, calls)
    snap = {"quotes": {}, "quotes_cnyes": {"2330": [1080.0, 1000.0, 5, "10:31:00", _today()]}}
    assert members.check_member_alerts(snap=snap) == 1
    note = members.notes_of(sub)[0]
    assert "上漲提醒價 1,050 元" in note["body"] and "10:31:00" in note["body"]
    assert "1080" not in note["body"] and "鉅亨" not in note["body"]      # 12/27 B3：不寫現價、不寫來源
    assert calls == []                      # 快照已有價：不再多打 MIS


def test_alert_snapshot_rejects_old_day_and_prefers_mis_1224(monkeypatch):
    sub = "g-al-bk2"
    _wipe_all_alerts()
    _fresh(sub)
    members.set_alert(sub, "2330", "台積電", "TSE", "1050", None)
    _no_mis(monkeypatch)
    old = {"quotes_yahoo": {"2330": [1080.0, 1000.0, 5, "13:30:00", "2000-01-02"]}}
    assert members.check_member_alerts(snap=old) == 0          # 舊日期的備援價不判斷
    both = {"quotes": {"2330": [1000.0, 990.0, 5, "10:31:00", _today()]},
            "quotes_yahoo": {"2330": [1080.0, 1000.0, 5, "10:31:00", _today()]}}
    assert members.check_member_alerts(snap=both) == 0          # 官方 MIS 有今天的價時以官方為準


def test_alert_hot_check_does_not_fetch_1224(monkeypatch):
    """每 30 秒熱報價之後的檢查（network=False）只用已取得的報價，不多打外部來源。"""
    import realtime
    sub = "g-al-hot"
    _wipe_all_alerts()
    _fresh(sub)
    members.set_alert(sub, "2330", "台積電", "TSE", None, "960")
    calls = []
    _no_mis(monkeypatch, calls)
    assert members.check_member_alerts(network=False) == 0 and calls == []
    monkeypatch.setattr(realtime, "alert_get", lambda codes=None, **k: {"2330": [{"price": 950.0, "date": _today(), "hot_src": "cnyes"}]})
    assert members.check_member_alerts(network=False) == 1 and calls == []
    body = members.notes_of(sub)[0]["body"]
    assert "下跌提醒價 960" in body and "950" not in body and "鉅亨" not in body


def test_snapshot_job_passes_snapshot_to_alerts_1224(monkeypatch):
    import scheduled_jobs, realtime, members as M, data_fetcher
    got = {}
    monkeypatch.setattr(realtime, "market_open", lambda: True)
    monkeypatch.setattr(data_fetcher, "get_market_session", lambda: {"session": "open"})
    monkeypatch.setattr(scheduled_jobs, "_take_snapshot", lambda **k: {"n_ok": 1, "tag": "S"})
    monkeypatch.setattr(M, "check_member_alerts", lambda snap=None, network=True: got.setdefault("snap", snap) and 0)
    scheduled_jobs.job_intraday_snapshot()
    assert got["snap"] == {"n_ok": 1, "tag": "S"}


def test_hot_alert_kick_single_flight_1224(monkeypatch):
    import threading, scheduled_jobs, members as M
    gate, ran = threading.Event(), []
    monkeypatch.setattr(M, "check_member_alerts", lambda snap=None, network=True: ran.append(network) or gate.wait(2) and 0)
    monkeypatch.setitem(scheduled_jobs._HOT_ALERT, "busy", False)
    assert scheduled_jobs._hot_alerts_kick() is True
    assert scheduled_jobs._hot_alerts_kick() is False        # 上一個還在跑：不另開，記下來等它結束再補一次
    gate.set()
    for _ in range(100):
        if not scheduled_jobs._HOT_ALERT["busy"]:
            break
        time.sleep(0.01)
    assert ran == [False, False] and scheduled_jobs._HOT_ALERT["busy"] is False


def test_fugle_price_never_judges_member_alerts_1228(monkeypatch):
    """OWNER-1228-OK 第 8 項：富果的價格不用來判斷會員提醒（熱報價、快照兩條路徑都不用）。"""
    import realtime
    sub = "g-al-fg"
    _wipe_all_alerts()
    _fresh(sub)
    members.set_alert(sub, "2330", "台積電", "TSE", "1050", None)
    _no_mis(monkeypatch)
    row = [1080.0, 1000.0, 5, "10:31:00", _today()]
    assert members.check_member_alerts(snap={"quotes": {}, "quotes_fugle": {"2330": row}}) == 0
    monkeypatch.setattr(realtime, "alert_get", lambda codes=None, **k: {"2330": [{"price": 1080.0, "date": _today(), "hot_src": "fugle"}]})
    assert members.check_member_alerts(network=False) == 0


def test_alert_only_on_the_day_it_crosses_1228(monkeypatch):
    """引擎決定 5：穿越那天通知一次；一直待在門檻外不再每天通知，回到門檻內之後再穿越才通知。"""
    import json as _j
    import realtime
    sub = "g-al-cross"
    _wipe_all_alerts()
    _fresh(sub)
    members.set_alert(sub, "2330", "台積電", "TSE", "1050", None)
    _no_mis(monkeypatch)
    px = {"v": 1080.0}
    monkeypatch.setattr(realtime, "alert_get", lambda codes=None, **k: {"2330": [{"price": px["v"], "date": _today(), "hot_src": "cnyes"}]})
    go = lambda: members.check_member_alerts(network=False)

    def yesterday():
        with members._store()._conn() as c:
            f = _j.loads(c.execute("SELECT fired FROM member_alerts WHERE sub=?", (sub,)).fetchone()["fired"])
            f["target"] = "2026-12-01"
            c.execute("UPDATE member_alerts SET fired=? WHERE sub=?", (_j.dumps(f), sub))
    assert go() == 1 and go() == 0
    yesterday()
    assert go() == 0                                   # 隔天還在目標價以上：不再通知
    px["v"] = 1040.0
    assert go() == 0                                   # 回到目標價以下：重新等待
    assert set(members.alerts_of(sub)[0]["fired"]) == {"target"}      # 判斷用的欄位不給畫面
    members.set_alert(sub, "2330", "台積電", "TSE", "1050", None)      # 同一個價位再存一次，不影響
    px["v"] = 1060.0
    assert go() == 1 and go() == 0                     # 再次穿越：通知
    px["v"] = 1040.0
    assert go() == 0
    px["v"] = 1060.0
    assert go() == 0                                   # 同一天最多一次
