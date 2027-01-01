"""2026-12-03 自選股隱私（使用者要求）：誰加了哪些自選股、這些股票的重大訊息／警示／月營收通知，
只有加的人自己看得到；站主看不到會員加了哪些，會員也看不到站主或其他會員加了哪些。"""
import time
import uuid

import pytest

import members
import app as app_module
import scheduled_jobs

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


def _archive(monkeypatch, rows):
    """公告存檔（12/30 起自選股公告讀這裡）：照真的查詢方式，只回指定代號。"""
    import material_news
    monkeypatch.setattr(material_news, "query", lambda codes, days=30, level=None, limit=300: [dict(r, market="上市") for r in rows if r["code"] in codes])


def test_news_watch_only_own_codes(cl, monkeypatch):
    from state_store import store
    rows = [{"code": c, "name": c, "date": "2026-12-03", "time": "10:00", "subject": "公告" + c} for c in ("1101", "3008", "2330")]
    _archive(monkeypatch, rows)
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
    store.add_event("signal", f"台積電（2330）做多訊號{tag}", "進場 1000｜停損 950", "2330.TW")
    store.add_event("result", f"台積電（2330）停利一{tag}", "x", "2330.TW")
    store.add_event("market", f"加權指數盤中急跌{tag}", "x")
    _member(cl)
    evs = cl.get("/api/events?t=m").get_json()["events"]
    mine = [e for e in evs if tag in (e["title"] + e["body"])]
    # 2026-12-03 使用者：系統問題、訊號、進出場只給站主；會員只看得到全站重大市場通知
    assert [e["kind"] for e in mine] == ["market"]
    assert all("id" not in e for e in evs)                                                # 不給全站流水號
    _owner(cl)
    mine = [e for e in cl.get("/api/events?t=o").get_json()["events"] if tag in (e["title"] + e["body"])]
    assert len(mine) == 11


def test_events_limit_applies_after_filter(cl):
    """先在資料層篩出公開通知再取筆數：後面多了私人通知，也不會把會員看得到的那筆擠掉。"""
    from state_store import store
    tag = uuid.uuid4().hex[:6]
    store.add_event("market", f"公開市場通知{tag}", "x")
    for i in range(3):
        store.add_event("news", f"台泥（1101）私人{i}{tag}", "x", "1101.TW")
        store.add_event("signal", f"私人訊號{i}{tag}", "x", "2330.TW")
    _member(cl)
    evs = cl.get("/api/events?limit=1&t=l").get_json()["events"]
    assert len(evs) == 1 and evs[0]["title"] == f"公開市場通知{tag}"


def test_news_watch_includes_all_member_groups(cl, monkeypatch):
    rows = [{"code": "3008", "name": "大立光", "date": "2026-12-03", "time": "10:00", "subject": "公告"}]
    _archive(monkeypatch, rows)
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
    monkeypatch.setattr(tb._config, "TELEGRAM_OWNER_ONLY", False)   # 本測試驗「有頻道／訂閱者」模式；只給站主模式另見 test_privacy_planb_1206
    rc = [{"recipient_key": "@chan", "roles": ["free_channel"]}, {"recipient_key": "111", "roles": ["admin", "owner"]}]
    monkeypatch.setattr(delivery, "resolve_signal_recipients", lambda: rc)
    got = {}
    def fake_deliver(occ, kind, subject, text, ref=None, recipients=None, **k):
        got["rcpt"] = recipients
        return {"any_ok": True, "owner_ok": False, "owner_configured": False, "unknown": 0, "rejected": 0, "accepted": 1}
    monkeypatch.setattr(delivery, "deliver", fake_deliver)
    monkeypatch.setattr(tb, "format_signal_full", lambda s, private=True: "msg")
    tb.push_signal({"code": "2330", "ticker": "2330.TW", "direction": "buy", "_public_only": True}, occurrence="o", public_only=True)
    assert [r["recipient_key"] for r in got["rcpt"]] == ["@chan"]
    tb.push_signal({"code": "2330", "ticker": "2330.TW", "direction": "buy"}, occurrence="o")
    assert got["rcpt"] is None                                   # 一般訊號照舊送全部收件人


def test_public_only_keeps_chat_that_is_also_public(monkeypatch):
    """同一個 chat 同時是訂閱者與管理員：公開投遞照送（是否收到不可隨站主清單改變）；純管理員／站主才略過。"""
    import delivery
    import telegram_bot as tb
    monkeypatch.setattr(tb._config, "TELEGRAM_OWNER_ONLY", False)   # 本測試驗「有頻道／訂閱者」模式；只給站主模式另見 test_privacy_planb_1206
    rc = [{"recipient_key": "222", "roles": ["admin", "free"]}, {"recipient_key": "111", "roles": ["admin", "owner"]},
          {"recipient_key": "333", "roles": ["admin"]}]
    monkeypatch.setattr(delivery, "resolve_signal_recipients", lambda: rc)
    got = {}
    def fake_deliver(occ, kind, subject, text, ref=None, recipients=None, **k):
        got["rcpt"] = recipients
        return {"any_ok": True, "owner_ok": False, "owner_configured": False, "unknown": 0, "rejected": 0, "accepted": 1}
    monkeypatch.setattr(delivery, "deliver", fake_deliver)
    monkeypatch.setattr(tb, "format_signal_full", lambda s, private=True: "msg")
    tb.push_signal({"code": "2330", "ticker": "2330.TW", "direction": "buy"}, occurrence="o", public_only=True)
    # 其他管理員（333）與有公開身分的 chat（222）照送，收到哪些訊號不隨站主清單改變；只有站主本人（111）略過
    assert [r["recipient_key"] for r in got["rcpt"]] == ["222", "333"]


def test_admin_member_stats_omit_aggregate_watch_counts(cl):
    """會員少時，整體自選股總檔數／人數／平均／最多／分組數的前後差異也能推回個人清單，一律不列。"""
    m = cl.application.test_client()
    _member(m)
    m.post("/api/my/watchlist", json={"code": "3008"}, headers=H)
    _owner(cl)
    j = cl.get("/api/admin/members").get_json()
    for k in ("watch_total", "watch_users", "watch_none", "watch_avg", "watch_max", "groups_total", "popular_watch"):
        assert k not in j
    src = open("templates/dashboard.html", encoding="utf-8").read()
    assert "d.watch_total" not in src and "d.watch_users" not in src and "d.groups_total" not in src


def test_public_events_query_has_matching_partial_index():
    """通知中心的公開查詢有專用的部分索引，查詢耗時不隨私人通知筆數變化（SQLite 驗查詢計畫）。"""
    from state_store import store, USE_PG
    if USE_PG:
        pytest.skip("SQLite only")
    with store._conn() as conn:
        plan = conn.execute(f"EXPLAIN QUERY PLAN SELECT id, ts, kind, title, body, ticker FROM events "
                            f"WHERE {store.PUBLIC_EVENT_SQL} ORDER BY ts DESC, id DESC LIMIT 1").fetchall()
    assert any("idx_events_market_ts" in str(tuple(r)) for r in plan), plan


def test_flag_refresh_does_not_depend_on_watchlist_being_empty(monkeypatch):
    """共用的市場旗標更新時間不可透露站主清單是否為空：空清單也照常讀取旗標。"""
    import market_extras
    calls = []
    monkeypatch.setattr(market_extras, "get_flags", lambda *a, **k: calls.append(1) or {})
    app_module._watch_flag_alerts(set())
    app_module._watch_flag_alerts({"2330"})
    assert len(calls) == 2


def test_frontend_reloads_on_logout_and_identity_change():
    """登出、換帳號、單人模式↔登入模式切換：先清畫面再整頁重新載入，上一位的狀態與進行中的請求一併作廢。"""
    src = open("templates/dashboard.html", encoding="utf-8").read()
    assert "function clearPrivateState()" in src
    for fn in ("async function memberBtn(", "async function logoutAll("):
        i = src.index(fn)
        assert "clearPrivateState();location.reload();" in src[i:i + 400], fn
    assert "const k=_idHash(JSON.stringify([!!_me.login_enabled,_me.user||null]));" in src
    assert "addEventListener('storage',e=>{if(e.key==='tsIdent'" in src           # 其他分頁換身分時立刻清空重載
    assert "addEventListener('pageshow',e=>{if(e.persisted&&_meKey!==null){clearPrivateState();location.reload();}});" in src
    assert "if(!r.ok)throw 0;" in src and "typeof x.login_enabled!=='boolean'" in src     # 錯誤回應不當成身分
    assert "Date.now()-_idChkAt" not in src                                       # 回到前景每次都確認身分
    assert "if(_meKey!==null&&k!==_meKey){clearPrivateState();_meKey=k;location.reload();return _me;}" in src
    i = src.index("function clearPrivateState()")
    body = src[i:src.index("\n}\n", i)]                                       # 整個函式，不限字數
    assert "_rsC.clear()" in body                                               # 12/31：看過的個股暫存
    for el in ("ev9-body", "v4o-wl", "v4o-nt", "wlx-p-news", "news-watch", "wlx-p-sig", "wlx-swn",
               "_v4o.wl=null", "_x6.k6=null"):
        assert el in body, el


def test_private_alert_goes_only_to_owner_chat(monkeypatch):
    """自選股公告／警示／月營收只送站主本人，不送其他管理員；備援 Email 只看站主有沒有收到。"""
    import telegram_bot as tb
    sent, mails = [], []
    monkeypatch.setattr(tb, "TELEGRAM_CHAT_ID", "111")
    monkeypatch.setattr(tb, "_load_subscribers", lambda: {"admin": ["111", "999"]})
    monkeypatch.setattr(tb, "send_message", lambda chat, text, parse_mode="HTML", outcome=None, silent=False: sent.append(chat) or chat == "999")
    monkeypatch.setattr(tb, "_email_alert", lambda *a, **k: mails.append(a))
    tb.send_alert("台泥（1101）重大訊息", "warning", web_event=False, private=True)
    assert set(sent) == {"111"}                       # 只送站主
    assert mails                                      # 站主沒收到（另一位管理員收到也不算）→ 寄備援信
    sent.clear()
    tb.send_alert("系統故障", "info", web_event=False)
    assert set(sent) == {"111", "999"}                # 一般系統通知照舊送全部管理員


def test_private_endpoint_logs_have_no_body(caplog):
    import protect
    assert protect._private_path("/api/my/watchlist/news") and protect._private_path("/api/news/watch")
    assert protect._private_path("/api/events") and not protect._private_path("/api/market/rankings")


def test_news_watch_refreshes_shared_flags_before_private_matching():
    import inspect
    src = inspect.getsource(app_module.job_news_watch)
    assert src.index("_mx.get_flags()") < src.index("codes = _watched_codes()")
    assert "其中自選股" not in src                       # 日誌不記自選股命中數
    for fn in (app_module._watch_flag_alerts, app_module.job_revenue_watch):
        assert "private=True" in inspect.getsource(fn)


def test_private_job_failure_alert_has_no_exception_text(monkeypatch):
    got = []
    monkeypatch.setattr(scheduled_jobs, "_alert_once", lambda key, msg, *a, **k: got.append(msg))
    app_module._job_failed("job_news_watch", ValueError("台泥（1101）董事會決議"))
    app_module._job_failed("job_other", ValueError("boom detail"))
    assert "1101" not in got[0] and "台泥" not in got[0] and "ValueError" in got[0]
    assert "boom detail" in got[1]


def test_flag_alerts_reuse_snapshot_read_before_private_matching(monkeypatch):
    import market_extras
    calls = []
    monkeypatch.setattr(market_extras, "get_flags", lambda *a, **k: calls.append(1) or {})
    app_module._watch_flag_alerts({"2330"}, {})
    assert calls == []                                   # 沿用呼叫端先讀好的那一份，不在私人投遞後再讀


def test_events_not_in_shared_cache():
    import protect
    assert protect._CACHE_TTL["/api/events"] is None and protect._CACHE_TTL["/api/news/watch"] is None


def test_delivery_alerts_that_depend_on_owner_list_go_only_to_owner(monkeypatch):
    """站主漏收、結果不明、全部失敗的逐檔告警會隨站主自選股（只推自選股）變動，只送站主本人。"""
    from scanner import TWScanEngine
    got = []
    TWScanEngine._alert_unknown(["甲"], lambda m, lvl, **k: got.append(k))
    assert got == [{"private": True}]
    src = open("scanner.py", encoding="utf-8").read()
    # 12/06 p0lease：告警文字集中在 _notice_text（只組文字、不送出），送出點逐一檢查都只給站主本人
    a, b = src.index("    def _notice_text("), src.index("    def _notify_items(")
    for marker in ("你本人（站主）未收到", "盤前：你本人（站主）未收到", "檔訊號推播失敗"):
        hits = [i for i in range(len(src)) if src.startswith(marker, i)]
        assert hits, marker
        for i in hits:
            if a <= i < b:
                continue
            assert "private=True" in src[i:i + 300], (marker, i)
    sends = [i for i in range(len(src)) if src.startswith("send_alert(self._notice_text(", i)]
    assert sends
    for i in sends:
        assert "private=True" in src[i:i + 200], i
    assert "站主本人未收到（owner_ok=False" not in src         # 日誌不逐檔記站主本人那一份


def test_source_health_hides_telegram_from_members(cl, monkeypatch):
    import source_health
    snap = {"at": 0, "sources": [{"host": "api.telegram.org", "state": "ok"}, {"host": "mis.twse.com.tw", "state": "warn"}],
            "counts": {"ok": 1, "warn": 1, "down": 0, "limited": 0, "unknown": 0}}
    monkeypatch.setattr(source_health, "snapshot", lambda: snap)
    _member(cl)
    # 2026-12-03 上線前隱私稽核：資料來源連線狀態整個改為站主專屬（原本只濾掉 Telegram 一列）
    assert cl.get("/api/source_health", headers=H).status_code == 403
    _owner(cl)
    j = cl.get("/api/source_health", headers=H).get_json()
    assert {r["host"] for r in j["sources"]} == {"api.telegram.org", "mis.twse.com.tw"}
