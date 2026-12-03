"""2026-12-03 自選股隱私（使用者要求）：誰加了哪些自選股、這些股票的重大訊息／警示／月營收通知，
只有加的人自己看得到；站主看不到會員加了哪些，會員也看不到站主或其他會員加了哪些。"""
import time
import uuid

import pytest

import members
import app as app_module

H = {"X-TS": "1"}


@pytest.fixture()
def cl(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "cid.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "secret-for-test")
    monkeypatch.setenv("OWNER_EMAILS", "boss@example.com")
    members._ready["ok"] = False
    app_module.app.config["TESTING"] = True
    app_module._RATE.clear()
    import protect
    import stock_universe as su
    protect.clear_cache()
    uni = [{"code": c, "name": n, "market": "TSE", "close": 100.0, "change_pct": 1.0, "volume_lots": 5000, "sector": "x"}
           for c, n in [("3008", "大立光"), ("2603", "長榮"), ("1101", "台泥"), ("2330", "台積電")]]
    monkeypatch.setattr(su, "build_full_universe", lambda *a, **k: uni)
    monkeypatch.setattr(su, "build_live_universe", lambda *a, **k: uni)
    from state_store import store
    monkeypatch.setattr(store, "get_recent_signals", lambda limit=60, days_back=10: [])
    yield app_module.app.test_client()
    protect.clear_cache()


def _as(c, sub, email):
    members.upsert_member(sub, email, "測試者")
    c.set_cookie(members.COOKIE, members.sign({"sub": sub, "exp": int(time.time()) + 3600}))


def _owner(c):
    _as(c, "boss", "boss@example.com")


def _member(c):
    s = "m-" + uuid.uuid4().hex[:8]
    _as(c, s, s + "@example.com")
    return s


def test_news_watch_only_own_codes(cl, monkeypatch):
    import fundamentals
    from state_store import store
    rows = [{"code": c, "name": c, "date": "2026-12-03", "time": "10:00", "subject": "公告" + c} for c in ("1101", "3008", "2330")]
    monkeypatch.setattr(fundamentals, "fetch_all_news_rows_with_status", lambda: (rows, True))
    _owner(cl)
    cl.post("/api/watchlist", json={"ticker": "1101.TW", "code": "1101", "name": "台泥"}, headers=H)
    a = _member(cl)
    assert cl.post("/api/my/watchlist", json={"code": "3008"}, headers=H).status_code == 200
    j = cl.get("/api/news/watch?t=a").get_json()
    assert j["codes"] == ["3008"] and [n["code"] for n in j["news"]] == ["3008"]       # 只看到自己的
    j1 = cl.get("/api/news/watch").get_json()
    assert j1["codes"] == ["3008"]
    _member(cl)
    r = cl.get("/api/news/watch")                                                        # 與 A 完全相同的網址
    assert r.headers.get("X-Cache") != "HIT"
    assert r.get_json()["codes"] == [] and r.get_json()["news"] == []                    # 看不到站主與其他會員的
    j = cl.get("/api/news/watch?t=b").get_json()
    assert j["codes"] == [] and j["news"] == []
    _owner(cl)
    j = cl.get("/api/news/watch?t=c").get_json()
    assert "1101" in j["codes"] and "3008" not in j["codes"]                             # 站主也看不到會員的
    store.watchlist_remove("1101.TW")


def test_events_hide_watch_derived_from_members(cl):
    from state_store import store
    tag = uuid.uuid4().hex[:6]
    store.add_event("news", f"台泥（1101）重大訊息{tag}", "x", "1101.TW")
    store.add_event("revenue", f"台泥（1101）公布 2026/11 月營收{tag}", "x", "1101.TW")
    store.add_event("risk", f"台泥（1101）列入注意股{tag}", "x", "1101")
    store.add_event("system", "⚠️ 系統通知", f"⚠️ 自選股重大訊息｜台泥（1101，上市）{tag}")
    store.add_event("system", "ℹ️ 系統通知", f"台泥（1101）2026/11 營收 120.0 億，年增 +5.0%{tag}")
    store.add_event("system", "⚠️ 系統通知", f"資料源一般告警{tag}")
    store.add_event("risk", f"行情資料過期，多數標的未產生訊號{tag}", "x")
    store.add_event("system", "台泥（1101）重大訊息", f"舊版格式{tag}")
    _member(cl)
    evs = cl.get("/api/events?t=m").get_json()["events"]
    mine = [e for e in evs if tag in (e["title"] + e["body"])]
    assert [e["kind"] for e in mine] == ["risk"] and "1101" not in mine[0]["title"]      # 只剩全站公開的風險通知
    assert all("id" not in e for e in evs)                                                # 不給全站流水號
    _owner(cl)
    mine = [e for e in cl.get("/api/events?t=o").get_json()["events"] if tag in (e["title"] + e["body"])]
    assert len(mine) == 8


def test_events_limit_applies_after_filter(cl):
    """先在資料層篩出公開通知再取筆數：後面多了私人通知，也不會把會員看得到的那筆擠掉。"""
    from state_store import store
    tag = uuid.uuid4().hex[:6]
    store.add_event("result", f"公開結算{tag}", "x")
    for i in range(3):
        store.add_event("news", f"台泥（1101）私人{i}{tag}", "x", "1101.TW")
    _member(cl)
    evs = cl.get("/api/events?limit=1&t=l").get_json()["events"]
    assert len(evs) == 1 and evs[0]["title"] == f"公開結算{tag}"


def test_news_watch_includes_all_member_groups(cl, monkeypatch):
    import fundamentals
    rows = [{"code": "3008", "name": "大立光", "date": "2026-12-03", "time": "10:00", "subject": "公告"}]
    monkeypatch.setattr(fundamentals, "fetch_all_news_rows_with_status", lambda: (rows, True))
    _member(cl)
    assert cl.post("/api/my/groups", json={"name": "短線"}, headers=H).status_code == 200
    cl.post("/api/my/watchlist", json={"code": "3008", "grp": "短線"}, headers=H)          # 只放在非預設分組
    j = cl.get("/api/news/watch?t=g").get_json()
    assert j["codes"] == ["3008"] and len(j["news"]) == 1


def test_admin_member_stats_omit_popular_watch(cl):
    a = _member(cl)
    cl.post("/api/my/watchlist", json={"code": "3008"}, headers=H)
    _owner(cl)
    r = cl.get("/api/admin/members")
    assert r.status_code == 200
    j = r.get_json()
    assert "popular_watch" not in j
    assert "大立光" not in r.get_data(as_text=True)              # 不出現任何會員加入的股票（用名稱比對，避免與數字欄位撞號）
    assert "watch_users" in j                                    # 不含股票的人數統計保留
    assert all("watch" not in m and "groups" not in m for m in j["members"])   # 不列個人檔數／分組數


def test_send_alert_web_event_false_skips_notification_center(monkeypatch):
    import telegram_bot
    from state_store import store
    seen = []
    monkeypatch.setattr(telegram_bot, "_load_subscribers", lambda: {"admin": []})
    monkeypatch.setattr(store, "add_event", lambda *a, **k: seen.append(a) or True)
    telegram_bot.send_alert("自選股重大訊息｜x", "info", web_event=False)
    assert seen == []
    telegram_bot.send_alert("一般系統通知", "info")
    assert len(seen) == 1


def test_frontend_has_no_popular_watch_panel():
    import pathlib
    html = (pathlib.Path(__file__).resolve().parents[1] / "templates" / "dashboard.html").read_text(encoding="utf-8")
    assert "popular_watch" not in html and "mem-popular" not in html
    assert "${m.watch}" not in html and "${m.groups" not in html


def test_single_user_mode_owner_still_sees_all(monkeypatch):
    """登入功能關閉（單人模式）時，唯一的使用者就是站主：自選股通知照常看得到。"""
    monkeypatch.delenv("GOOGLE_CLIENT_ID", raising=False)
    monkeypatch.delenv("GOOGLE_CLIENT_SECRET", raising=False)
    members._ready["ok"] = False
    import protect
    from state_store import store
    protect.clear_cache()
    app_module.app.config["TESTING"] = True
    tag = uuid.uuid4().hex[:6]
    store.add_event("news", f"台泥（1101）重大訊息{tag}", "x", "1101.TW")
    c = app_module.app.test_client()
    evs = c.get("/api/events?t=s").get_json()["events"]
    assert any(tag in e["title"] for e in evs)
    protect.clear_cache()


def test_public_channel_not_filtered_by_owner_watchlist(monkeypatch):
    """只推自選股：不在站主自選股的訊號仍送頻道，但不送站主／管理員（公開推播內容不隨私人清單變動）。"""
    import delivery
    import telegram_bot as tb
    rc = [{"recipient_key": "@chan", "roles": ["free_channel"]}, {"recipient_key": "111", "roles": ["admin", "owner"]}]
    monkeypatch.setattr(delivery, "resolve_signal_recipients", lambda: rc)
    got = {}
    def fake_deliver(occ, kind, subject, text, ref=None, recipients=None, **k):
        got["rcpt"] = recipients
        return {"any_ok": True, "owner_ok": False, "owner_configured": False, "unknown": 0, "rejected": 0, "accepted": 1}
    monkeypatch.setattr(delivery, "deliver", fake_deliver)
    monkeypatch.setattr(tb, "format_signal_paid", lambda s: "msg")
    tb.push_signal({"code": "2330", "ticker": "2330.TW", "direction": "buy", "_public_only": True}, occurrence="o", public_only=True)
    assert [r["recipient_key"] for r in got["rcpt"]] == ["@chan"]
    tb.push_signal({"code": "2330", "ticker": "2330.TW", "direction": "buy"}, occurrence="o")
    assert got["rcpt"] is None                                   # 一般訊號照舊送全部收件人
