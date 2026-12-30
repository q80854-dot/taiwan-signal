"""2026-12-03 全站檢視＋獨立審查：合規與隱私批次。
- Telegram 公開版不含依站主資金算的倉位、張數、風險金額，也不含「各出 1/3」等操作指示；缺值顯示「—」，不補 0/1/50。
- 盤前／盤後報告不再寫「操作建議」「操作計畫」「積極建立部位」。
- /terms、/privacy、/sitemap.xml 可讀；本人可自行刪除帳號（同一交易刪完，含回饋與只記 email 的登入紀錄）。"""
import time
import uuid

import pytest

import members
import app as app_module
import telegram_bot as tb
import delivery

H = {"X-TS": "1"}

SIG = dict(direction="buy", name="台積電", code="2330", current_price=1000.0, change_pct=1.2,
           entry_zone_low=990.0, entry_zone_high=1005.0, stop_loss=950.0, sl_pct=5.0,
           tp1=1050.0, tp1_pct=5.0, rr1=1.0, tp2=1100.0, tp2_pct=10.0, rr2=2.0, tp3=1150.0, tp3_pct=15.0, rr3=3.0,
           score=88, grade="A", suggested_lots=3, position_value=3000000, risk_twd=150000, risk_pct=1.5,
           roundtrip_cost=6000, conditions_met=["量增"])


# ───────── Telegram 公開／私人版本 ─────────
def test_public_signal_hides_position_and_instructions():
    pub = tb.format_signal_public(SIG)
    body = pub.replace(tb.DISCLAIMER_PUBLIC, "")
    for bad in ("倉位", "張", "150,000", "市值", "各出 1/3", "建議"):
        assert bad not in body, bad
    assert tb.DISCLAIMER_PUBLIC in pub
    assert "非投資建議" in pub and "不是證券投資顧問事業" in pub


def test_private_signal_keeps_position_block():
    prv = tb.format_signal_full(SIG)
    assert "倉位" in prv and "3 張" in prv and "150,000" in prv and "各出 1/3" in prv


def test_missing_values_show_dash_not_defaults():
    sig = dict(direction="buy", name="X", code="1", current_price=10.0, stop_loss=9.0, tp1=11.0, score=70, grade="C")
    pub = tb.format_signal_public(sig)
    assert "RSI—" in pub and "ADX—" in pub and "量—x" in pub
    assert "RSI50" not in pub and "▲0.00%" not in pub and "規則進場區 — – —" in pub
    assert "TP2 <b>—</b>" in pub and "週線橫盤" not in pub


def test_is_private_roles():
    assert tb.is_private_roles(["owner"]) and tb.is_private_roles(["admin", "owner"])
    assert not tb.is_private_roles([]) and not tb.is_private_roles(None)
    assert not tb.is_private_roles(["owner", "channel"]) and not tb.is_private_roles(["free"])


def test_delivery_body_for_per_role():
    f = lambda roles: "P" if tb.is_private_roles(roles) else "Q"
    assert delivery.body_for("T", {"roles": ["owner"]}, f) == "P"
    assert delivery.body_for("T", {"roles": ["channel"]}, f) == "Q"
    assert delivery.body_for("T", {"roles": ["owner"]}, None) == "T"
    assert delivery.body_for("T", {"roles": []}, lambda r: 1 / 0) == "T"


def _capture(monkeypatch):
    out = []
    monkeypatch.setattr(tb, "send_message", lambda cid, m, **k: out.append(m) or True)
    monkeypatch.setattr(tb, "broadcast", lambda m, tier="free", **k: out.append(m))
    monkeypatch.setattr(tb, "_load_subscribers", lambda: {"admin": ["1"]})
    from state_store import store
    monkeypatch.setattr(store, "get_pending_signals", lambda: [dict(name="A", code="1", direction="buy", stop_loss=10.0, tp1=None)])
    return out


ADVICE = ("操作建議", "操作計畫", "積極", "分批進場", "依訊號操作", "謹慎控制倉位", "觀望為主", "留意止損", "集結建議", "減碼")


def test_morning_brief_wording_and_missing(monkeypatch):
    out = _capture(monkeypatch)
    tb.send_morning_brief({"index": {}, "foreign": {}})
    msg = out[-1]
    for bad in ADVICE:
        assert bad not in msg.replace(tb.DISCLAIMER_PUBLIC, ""), bad
    assert "50/100" not in msg and "買超 0.0億" not in msg
    assert tb.DISCLAIMER_PUBLIC in msg


def test_daily_report_wording(monkeypatch):
    out = _capture(monkeypatch)
    sigs = [dict(SIG)]
    tb.send_daily_report(sigs, {"index": {"twii": {"price": 23000, "chg": 0.5}}, "foreign": {"net_buy_twd": -3e9},
                                "sentiment_score": 72, "market_status": "normal"}, {"scanned": 1000})
    msg = out[-1]
    for bad in ADVICE + ("張", "VIX：0.0"):
        assert bad not in msg.replace(tb.DISCLAIMER_PUBLIC, ""), bad
    assert "72/100" in msg and tb.DISCLAIMER_PUBLIC in msg


def test_welcome_has_no_strong_recommendation():
    txt = tb.handle_update({"message": {"chat": {"id": 999}, "text": "/help"}})
    assert "強力建議" not in txt and "集結建議" not in txt


# ───────── 條款／隱私頁 ─────────
@pytest.fixture()
def cl(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "cid.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "secret-for-test")
    monkeypatch.setenv("OWNER_EMAILS", "boss@example.com")
    members._ready["ok"] = False
    app_module.app.config["TESTING"] = True
    app_module._RATE.clear()
    yield app_module.app.test_client()


def test_legal_pages(cl):
    p = cl.get("/privacy")
    assert p.status_code == 200
    t = p.get_data(as_text=True)
    assert "隱私說明" in t and "新加坡" in t and "Google Fonts" in t and "蒐集者" in t
    assert "站主也看不到" not in t
    assert f"{members.LOGIN_EVENTS_KEEP_DAYS} 天" in t
    tt = cl.get("/terms").get_data(as_text=True)
    assert "不是證券投資顧問事業" in tt and "不構成任何投資建議" in tt
    sm = cl.get("/sitemap.xml").get_data(as_text=True)
    assert "/privacy" in sm and "/terms" in sm
    assert "Sitemap:" in cl.get("/robots.txt").get_data(as_text=True)


def test_feedback_retention_is_one_year():
    assert members.FEEDBACK_KEEP_DAYS == 365 and members.LOGIN_EVENTS_KEEP_DAYS == 90


# ───────── 自助刪除帳號 ─────────
def _as(c, sub, email):
    members.upsert_member(sub, email, "測試者")
    c.set_cookie(members.COOKIE, members.sign({"sub": sub, "exp": int(time.time()) + 3600}))


def _count(sql, args):
    with members._store()._conn() as conn:
        return conn.execute(sql, args).fetchone()["n"]


def test_delete_requires_login_header_and_confirm(cl):
    assert cl.post("/api/my/account/delete", json={"confirm": "刪除"}, headers=H).status_code == 401
    s = "m-" + uuid.uuid4().hex[:8]
    _as(cl, s, s + "@example.com")
    assert cl.post("/api/my/account/delete", json={"confirm": "刪除"}).status_code == 403     # 沒有 X-TS
    assert cl.post("/api/my/account/delete", json={"confirm": "x"}, headers=H).status_code == 400
    assert members.get_member(s)


def test_owner_cannot_self_delete(cl):
    _as(cl, "boss", "boss@example.com")
    r = cl.post("/api/my/account/delete", json={"confirm": "刪除"}, headers=H)
    assert r.status_code == 400 and members.get_member("boss")


def test_self_delete_removes_everything(cl, monkeypatch):
    import feedback
    import stock_universe as su
    # CI 沒有對外網路：股票母體改用固定清單，否則加入自選股會因「找不到代號」回 404
    uni = [{"code": "2330", "name": "台積電", "market": "TSE", "close": 100.0, "change_pct": 1.0, "volume_lots": 5000, "sector": "x"}]
    monkeypatch.setattr(su, "build_full_universe", lambda *a, **k: uni)
    monkeypatch.setattr(su, "build_live_universe", lambda *a, **k: uni)
    s = "m-" + uuid.uuid4().hex[:8]
    email = s + "@example.com"
    _as(cl, s, email)
    members.record_consent(s)
    feedback.ensure_table()
    with members._store()._conn() as conn:
        conn.execute("INSERT INTO feedback (id, at, sub, email, name, category, message, page, ctx, status, note, updated_at) "
                     "VALUES (?, ?, ?, ?, '', 'bug', 'hi', '', '', 'new', '', '')", (uuid.uuid4().hex, members._now(), s, email))
        conn.execute("INSERT INTO login_events (id, at, sub, email, ok, reason, ip_hash, ua) VALUES (?, ?, '', ?, 0, 'x', '', '')",
                     (uuid.uuid4().hex[:16], members._now(), email))
    assert cl.post("/api/my/watchlist", json={"code": "2330"}, headers=H).status_code == 200
    r = cl.post("/api/my/account/delete", json={"confirm": "刪除"}, headers=H)
    assert r.status_code == 200 and r.get_json()["ok"]
    assert members.get_member(s) is None
    for tbl in members.MEMBER_TABLES:
        assert _count(f"SELECT COUNT(*) AS n FROM {tbl} WHERE sub=?", (s,)) == 0, tbl
    assert _count("SELECT COUNT(*) AS n FROM feedback WHERE sub=?", (s,)) == 0
    assert _count("SELECT COUNT(*) AS n FROM login_events WHERE email=?", (email,)) == 0
    assert "ts_m=" in (r.headers.get("Set-Cookie") or "") or members.COOKIE in (r.headers.get("Set-Cookie") or "")


def test_purge_expired_removes_old_rows():
    import feedback
    feedback.ensure_table()
    members.ensure_tables()
    old = "2000-01-01T00:00:00+00:00"
    fid, lid = uuid.uuid4().hex, uuid.uuid4().hex[:16]
    with members._store()._conn() as conn:
        conn.execute("INSERT INTO feedback (id, at, sub, email, name, category, message, page, ctx, status, note, updated_at) "
                     "VALUES (?, ?, 'old', '', '', 'bug', 'x', '', '', 'new', '', '')", (fid, old))
        conn.execute("INSERT INTO login_events (id, at, sub, email, ok, reason, ip_hash, ua) VALUES (?, ?, 'old', '', 1, '', '', '')",
                     (lid, old))
    assert members.purge_expired(force=True)
    assert _count("SELECT COUNT(*) AS n FROM feedback WHERE id=?", (fid,)) == 0
    assert _count("SELECT COUNT(*) AS n FROM login_events WHERE id=?", (lid,)) == 0


def test_purge_scheduled_daily(monkeypatch):
    """Codex 12/05：不只看原始碼字串——實際註冊的排程要每天 03:23 跑 job_privacy_purge，且執行時真的呼叫 purge_expired(force=True)。"""
    import sys
    import app as _app
    import scheduled_jobs
    jobs = {}

    class _Rec:
        running = False

        def add_job(self, func, trigger=None, **kw):
            jobs[kw.get("id")] = (func, trigger)

        def __getattr__(self, n):
            return lambda *a, **k: None
    monkeypatch.delitem(sys.modules, "pytest", raising=False)
    monkeypatch.delenv("DISABLE_SCHEDULER", raising=False)
    monkeypatch.setattr(_app, "SCHEDULER_OK", True)
    monkeypatch.setattr(_app, "scheduler", _Rec())
    try:
        _app.setup_scheduler()
    finally:
        import pytest as _p  # noqa: F401
    func, trig = jobs["privacy_purge"]
    assert func is scheduled_jobs.job_privacy_purge
    f = {x.name: str(x) for x in trig.fields}
    assert (f["hour"], f["minute"], f["day_of_week"], f["day"], f["month"]) == ("3", "23", "*", "*", "*")
    from datetime import datetime
    assert trig.timezone.utcoffset(datetime(2026, 12, 5)).total_seconds() == 8 * 3600   # 台北時間
    calls = []
    monkeypatch.setattr(members, "purge_expired", lambda **k: calls.append(k) or True)
    func()
    assert calls == [{"force": True}]


# ───────── 2026-12-03 使用者追加：Telegram 只給站主；會員通知不含系統／訊號／進出場 ─────────
def test_telegram_owner_only_default():
    import config
    assert config.TELEGRAM_OWNER_ONLY is True and tb.owner_only()


def test_owner_only_recipients_and_broadcast(monkeypatch):
    sent = []
    monkeypatch.setattr(tb, "TELEGRAM_FREE_CHANNEL", "@Free", raising=False)
    monkeypatch.setattr(tb, "TELEGRAM_CHAT_ID", "111", raising=False)
    monkeypatch.setattr(tb, "_load_subscribers", lambda: {"free": ["5"], "paid": ["7"], "admin": ["111"]})
    monkeypatch.setattr(tb, "send_message", lambda cid, m, **k: sent.append(str(cid)) or True)
    got = {r["recipient_key"] for r in delivery.resolve_signal_recipients()}
    assert got == {"111"}
    assert tb.broadcast("x", tier="free") == 0 and tb.broadcast("x", tier="all") == 0
    out = tb.push_signal(dict(SIG))            # 舊路徑（沒有 occurrence）
    assert set(sent) == {"111"} and out["free_ok"] is False


def test_start_does_not_subscribe_strangers(monkeypatch):
    added = []
    monkeypatch.setattr(tb, "_load_subscribers", lambda: {"free": [], "paid": [], "admin": ["111"]})
    monkeypatch.setattr(tb, "add_subscriber", lambda *a, **k: added.append(a))
    r = tb.handle_update({"message": {"chat": {"id": 999}, "text": "/start"}})
    assert "只供站主使用" in r and added == []
    r = tb.handle_update({"message": {"chat": {"id": 999}, "text": "/help"}})
    assert "只供站主使用" in r
    r = tb.handle_update({"message": {"chat": {"id": 111}, "text": "/start"}})
    assert "歡迎" in r and added == []


def test_member_events_whitelist_only_market():
    from state_store import store
    assert store.PUBLIC_EVENT_SQL.startswith("(kind = 'market' AND ")      # 12/27 B6：再排除改版前引用 Yahoo Finance 的舊公告


# ───────── 全球市場重大波動公告（站主與會員都看得到） ─────────
def _q(chg, price=100.0, days_ago=0):
    from datetime import datetime, timedelta, timezone
    d = (datetime.now(timezone.utc) - timedelta(days=days_ago)).strftime("%Y-%m-%d")
    return {"price": price, "chg": chg, "asof": d}


def test_market_alert_thresholds():
    import market_alerts as ma
    got = {a["key"]: a for a in ma.evaluate({"btc": _q(-10.4, 50000), "eth": _q(-9.0, 3000), "twii": _q(-5.2, 20000),
                                              "sp500": _q(-2.0, 5000), "vix": _q(None, 46.0)})}
    assert set(got) == {"btc", "twii", "vix"}
    assert got["btc"]["level"] == 1 and "比特幣" in got["btc"]["title"] and "下跌 10.4%" in got["btc"]["title"]
    assert got["twii"]["level"] == 2 and got["vix"]["level"] == 2
    for a in got.values():
        assert "非投資建議" in a["body"]


def test_market_alert_skips_stale_missing_and_insane():
    import market_alerts as ma
    assert ma.evaluate({"btc": _q(-20.0, 50000, days_ago=5)}) == []        # 資料太舊
    assert ma.evaluate({"btc": _q(None, 50000)}) == []                     # 缺值不猜
    assert ma.evaluate({"twii": _q(-40.0, 20000)}) == []                   # 超出合理範圍＝疑似資料錯誤


def test_market_alert_run_dedupes_and_notifies_owner_privately(monkeypatch):
    import market_alerts as ma
    from state_store import store
    meta, events, alerts = {}, [], []
    monkeypatch.setattr(store, "get_meta", lambda k, d=None: meta.get(k, d))
    monkeypatch.setattr(store, "set_meta", lambda k, v: meta.__setitem__(k, v) or True)
    monkeypatch.setattr(store, "add_event", lambda kind, t, b="", tk="": events.append((kind, t)) or True)
    monkeypatch.setattr(tb, "send_alert", lambda m, level="info", web_event=True, private=False: alerts.append((level, web_event, private)))
    quotes = {"btc": _q(-11.0, 50000)}
    monkeypatch.setattr(ma, "_quote", lambda key, sym, rng, idx: quotes.get(key))
    assert ma.run({}) == 1 and ma.run({}) == 0                              # 同一天同方向只發一次
    quotes["btc"] = _q(-16.0, 45000)
    assert ma.run({}) == 1                                                  # 擴大到緊急再發一次
    assert [e[0] for e in events] == [ma.OWNER_KIND, ma.OWNER_KIND]          # 12/27 B6：全球標的只通知站主
    assert alerts == [("warning", False, True), ("error", False, True)]    # 只送站主本人；緊急＝error（Telegram 失敗改寄 Email）


def test_member_sees_market_and_only_own_watch_news(cl, monkeypatch):
    import material_news
    from state_store import store
    tag = uuid.uuid4().hex[:6]
    rows = [{"code": "3008", "name": "大立光", "date": "1151203", "time": "101500", "subject": "會員自選公告" + tag},
            {"code": "2308", "name": "台達電", "date": "1151203", "time": "101600", "subject": "站主自選公告" + tag}]
    monkeypatch.setattr(material_news, "query", lambda codes, days=30, level=None, limit=300: [dict(r, market="上市") for r in rows if r["code"] in codes])
    import protect
    import stock_universe as su
    protect.clear_cache()
    uni = [{"code": c, "name": n, "market": "TSE", "close": 100.0, "change_pct": 1.0, "volume_lots": 5000, "sector": "x"}
           for c, n in [("3008", "大立光"), ("2308", "台達電")]]
    monkeypatch.setattr(su, "build_full_universe", lambda *a, **k: uni)
    monkeypatch.setattr(su, "build_live_universe", lambda *a, **k: uni)
    store.add_event("market", f"比特幣較前一日收盤下跌 10.4%{tag}", "x")
    store.add_event("news", f"台達電（2308）重大訊息{tag}", "站主自選", "2308.TW")
    s = "m-" + uuid.uuid4().hex[:8]
    _as(cl, s, s + "@example.com")
    assert cl.post("/api/my/watchlist", json={"code": "3008"}, headers=H).status_code == 200
    evs = cl.get(f"/api/events?t={tag}").get_json()["events"]
    txt = " ".join(e["title"] + e.get("body", "") for e in evs)
    assert "會員自選公告" + tag in txt and "比特幣" in txt
    assert "台達電" not in txt and "站主自選" not in txt
    nw = cl.get(f"/api/news/watch?t={tag}").get_json()
    assert nw["codes"] == ["3008"]


def test_deleting_banned_member_keeps_ban():
    """2026-12-03 資安稽核：停權中的會員被刪除後，停權紀錄要留下（只留 sub 與旗標，無個資），否則再登入就是新帳號。"""
    members.upsert_member("ban-1", "ban1@example.com", "x")
    members.upsert_member("ok-1", "ok1@example.com", "y")
    with members._store()._conn() as conn:
        conn.execute("UPDATE member_status SET disabled=1 WHERE sub=?", ("ban-1",))
    members.invalidate_member("ban-1")
    members.delete_member_data("ban-1")
    members.delete_member_data("ok-1")
    assert members.status_of("ban-1").get("disabled") == 1
    assert _count("SELECT COUNT(*) AS n FROM members WHERE sub=?", ("ban-1",)) == 0      # 個資照刪
    assert _count("SELECT COUNT(*) AS n FROM member_status WHERE sub=?", ("ok-1",)) == 0  # 一般會員全刪
