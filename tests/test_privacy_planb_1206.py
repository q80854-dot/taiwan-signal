"""2026-12-06 隱私方案 B（站主選定）：會員只看已結案績效彙總；
今日訊號、持倉、進出場價、逐筆交易只給站主（站主＝贊助）。"""
import json
import time

import pytest

import members
import app as app_module


@pytest.fixture()
def cl(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "cid.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "secret-for-test")
    monkeypatch.setenv("OWNER_EMAILS", "boss@example.com")
    monkeypatch.setenv("REQUIRE_LOGIN", "1")
    members._ready["ok"] = False
    app_module.app.config["TESTING"] = True
    return app_module.app.test_client()


def _login(c, sub, email):
    members.upsert_member(sub, email, "測試者")
    c.set_cookie(members.COOKIE, members.sign({"sub": sub, "exp": int(time.time()) + 3600}))


SIGNAL_ROUTES = ["/api/signals", "/api/positions", "/api/summary/today", "/api/autopsy",
                 "/api/explain/signal?code=2330", "/api/signal_check/2330"]


@pytest.mark.parametrize("path", SIGNAL_ROUTES)
def test_signal_routes_forbidden_for_members(cl, path):
    _login(cl, "pb-mem", "member-pb@example.com")
    assert cl.get(path).status_code == 403


def test_planb_member_view_strips_signal_fields():
    body = {"active_signals": [{"code": "2330", "entry": 100}], "today_final": {"state": "done", "sent": 2},
            "win_rate": {"win_rate": 55.0, "closed": 10, "recent_trades": [{"code": "2330", "entry": 100}]},
            "active_signal": {"code": "2330"}, "signal_history": [{"code": "2330"}],
            "failed_blocks": [{"block": "active_signal", "label": "訊號"}, {"block": "news", "label": "新聞"}]}
    out = members._planb_member_view(json.loads(json.dumps(body)))
    s = json.dumps(out, ensure_ascii=False)
    assert out["active_signals"] == [] and "today_final" not in out
    assert "recent_trades" not in s and "signal_history" not in out and "active_signal" not in out
    assert out["win_rate"]["win_rate"] == 55.0 and out["win_rate"]["closed"] == 10   # 已結案彙總保留
    assert [b["block"] for b in out["failed_blocks"]] == ["news"]


# ───── 2026-12-07 Codex 方案 B 審查修正 ─────
def test_planb_hides_signal_counts_pending_and_per_trade_curve():
    body = {"signal_count": 3, "scan_history": [{"signals_found": 9, "signals_sent": 3}],
            "scan_audit": {"universe": 1800, "recon_samples": ["2330"]},
            "win_rate": {"win_rate": 50.0, "closed": 4, "pending": 2,
                         "equity_curve": [{"date": "起始", "balance": 100.0},
                                          {"date": "2026-12-01", "balance": 101.0},
                                          {"date": "2026-12-01", "balance": 99.5},
                                          {"date": "2026-12-02", "balance": 102.0}]}}
    out = members._planb_member_view(json.loads(json.dumps(body)))
    for k in ("signal_count", "scan_history", "scan_audit"):
        assert k not in out
    w = out["win_rate"]
    assert "pending" not in w and w["closed"] == 4
    # 相鄰點之間至少 3 筆平倉、且以平倉日為單位：12/01 兩筆＋12/02 一筆才出第一點；相鄰點差不再是單筆報酬
    assert w["equity_curve"] == [{"date": "起始", "balance": 100.0},
                                 {"date": "2026-12-02", "balance": 102.0, "trades": 3}]
    # 外層快取命中時會再過濾一次：結果必須相同（Codex 第 3 輪：原本會被當逐筆資料重抽、只剩起點）
    again = members._planb_member_view(json.loads(json.dumps(out)))
    assert again["win_rate"]["equity_curve"] == w["equity_curve"]


def test_planb_curve_never_exposes_single_trade_step():
    C = [{"date": "起始", "balance": 100.0}]
    days = ["12-01", "12-02", "12-03", "12-03", "12-03", "12-04", "12-05", "12-08"]
    for i, d in enumerate(days):
        C.append({"date": "2026-" + d, "balance": 100.0 + i})
    out = members._planb_daily_curve(C, today="2027-01-01")
    assert out[0]["date"] == "起始"
    # 12/01＋12/02＋12/03(3 筆) → 12/03 出點；12/04、12/05、12/08 共 3 筆 → 12/08 出點
    assert [p["date"] for p in out[1:]] == ["2026-12-03", "2026-12-08"]
    assert all(p["trades"] >= 3 for p in out[1:])
    # 只有 2 筆平倉時不畫任何點（尾端湊不滿門檻先不出現）
    assert members._planb_daily_curve(C[:3], today="2027-01-01") == [C[0]]
    # 當天（尚未過完）的平倉不出點：同日稍後再多一筆時，前後兩次回應不會有可相減的同日點
    assert [p["date"] for p in members._planb_daily_curve(C, today="2026-12-08")[1:]] == ["2026-12-03"]
    # 日期缺的點併入下一個有日期的點，不會單獨成點
    D = [C[0], {"date": None, "balance": 101.0}, {"date": None, "balance": 102.0},
         {"date": "2026-12-01", "balance": 103.0}]
    assert members._planb_daily_curve(D, today="2027-01-01")[1:] == [{"date": "2026-12-01", "balance": 103.0, "trades": 3}]


def test_calendar_does_not_mutate_shared_cache(cl, monkeypatch):
    """Codex 第 2 輪 HIGH：日曆來源回傳共用快取物件，站主請求不得在上面留下 mine=true 給會員看到。"""
    import calendar_events
    import fundamentals
    from state_store import store
    shared_ex = {"items": [{"code": "2330"}]}
    shared_wt = {"disposal": [{"code": "2330"}], "attention": []}
    monkeypatch.setattr(calendar_events, "get_ex_dividend", lambda: shared_ex)
    monkeypatch.setattr(calendar_events, "get_listed_watch", lambda: shared_wt)
    monkeypatch.setattr(fundamentals, "revenue_status", lambda: None)
    monkeypatch.setattr(store, "get_open_signals", lambda: [{"ticker": "2330.TW"}])
    _login(cl, "pb-boss", "boss@example.com")
    assert cl.get("/api/calendar").get_json()["ex"]["items"][0]["mine"] is True
    assert "mine" not in shared_ex["items"][0] and "mine" not in shared_wt["disposal"][0]


def test_pool_breadth_stale_excludes_extra_intraday_bars(monkeypatch):
    """盤中持倉／訊號股多一根今日 K 棒：不得計入 stale（否則會員可由 stale 推出本站追蹤幾檔）。"""
    from state_store import store
    base = [("2026-12-03", 10.0), ("2026-12-04", 10.5)]
    data = {f"{1000 + i}.TW": list(base) for i in range(40)}
    data["2330.TW"] = base + [("2026-12-07", 11.0)]
    data["2317.TW"] = base + [("2026-12-07", 9.0)]
    data["9999.TW"] = [("2026-12-02", 10.0), ("2026-12-03", 10.2)]        # 真的落後
    monkeypatch.setattr(store, "get_daily_closes_recent", lambda n: data)
    app_module._pool_cache.update(ts=0, v=None)
    v = app_module._scan_pool_breadth()
    app_module._pool_cache.update(ts=0, v=None)
    assert v["date"] == "2026-12-04" and v["stale"] == 1 and v["n"] == 42 and v["advancers"] == 42


def test_public_summary_has_no_signal_counts(cl, monkeypatch):
    import app as A
    monkeypatch.setattr(A, "_latest_final_public", lambda now=None: {"session": "2026-12-07", "mode": "final",
                                                                     "sent": 3, "at": "08:20"})
    j = cl.get("/api/public/summary").get_json()
    assert (j.get("final") or {}).get("sent") is None
    sc = j.get("scan") or {}
    assert sc.get("found") is None and sc.get("sent") is None


def test_telegram_gate_drops_non_owner_recipients(monkeypatch):
    """續送／補發沿用帳本舊收件人時，傳送前依現行政策（只給站主）重新核對。"""
    import delivery
    import telegram_bot as tb
    from state_store import store
    delivery.ensure_table()
    monkeypatch.setattr(tb, "TELEGRAM_CHAT_ID", "111", raising=False)
    monkeypatch.setattr(tb, "_load_subscribers", lambda: {"free": ["5"], "paid": ["7"], "admin": []})
    assert delivery.allowed_recipient_keys() == {"111"}
    calls = []

    def s(chat, text, pm):
        calls.append(chat)
        return {"result": "unknown", "error": "x"}
    occ = "planb-gate-test"
    with store._conn() as conn:
        conn.execute("DELETE FROM notification_deliveries WHERE occurrence_key=?", (occ,))
    rc = [{"recipient_key": "111", "roles": ["owner"]}, {"recipient_key": "5", "roles": ["free"]},
          {"recipient_key": "@chan", "roles": ["free_channel"]}]
    delivery.deliver(occ, "signal", "2330.TW:buy", "訊號", rc, sender=s)
    assert calls == ["111"]                                   # 訂閱者、頻道一律不送
    with store._conn() as conn:
        conn.execute("INSERT INTO notification_deliveries (occurrence_key, message_kind, subject_key, recipient_key, roles, "
                     "status, body, attempts, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                     (occ, "signal", "old", "5", "free", "unknown", "舊訊號", 1, "t", "t"))
        rid = conn.execute("SELECT id FROM notification_deliveries WHERE occurrence_key=? AND recipient_key='5'",
                           (occ,)).fetchone()
    rid = dict(rid)["id"]
    assert delivery.resend(rid, sender=s) == {"ok": False, "error": "recipient_not_allowed"}
    assert calls == ["111"]
    with store._conn() as conn:
        conn.execute("DELETE FROM notification_deliveries WHERE occurrence_key=?", (occ,))


def test_calendar_marks_holdings_for_owner_only(cl, monkeypatch):
    """財經日曆「與持倉重疊」等於透露本站持倉 → 會員一律 mine=false；站主照常標記。快取依角色分開。"""
    import calendar_events
    import fundamentals
    from state_store import store
    monkeypatch.setattr(calendar_events, "get_ex_dividend", lambda: {"items": [{"code": "2330"}, {"code": "2317"}]})
    monkeypatch.setattr(calendar_events, "get_listed_watch", lambda: {"disposal": [{"code": "2330"}], "attention": []})
    monkeypatch.setattr(fundamentals, "revenue_status", lambda: None)
    monkeypatch.setattr(store, "get_open_signals", lambda: [{"ticker": "2330.TW"}])
    _login(cl, "pb-boss", "boss@example.com")
    j = cl.get("/api/calendar").get_json()
    assert [x["mine"] for x in j["ex"]["items"]] == [True, False]
    assert j["watch"]["disposal"][0]["mine"] is True
    _login(cl, "pb-mem2", "member-pb2@example.com")
    r = cl.get("/api/calendar")
    assert r.status_code == 200
    j = r.get_json()
    assert all(x["mine"] is False for x in j["ex"]["items"])
    assert j["watch"]["disposal"][0]["mine"] is False


def test_telegram_owner_only_ignores_extra_admins(monkeypatch):
    """Codex 第 3 輪 HIGH：只給站主模式下，資料庫裡另有管理員對話也不送、不能用站主指令。"""
    import delivery
    import telegram_bot as tb
    from state_store import store
    monkeypatch.setattr(tb, "TELEGRAM_CHAT_ID", "111", raising=False)
    monkeypatch.setattr(store, "get_subscribers", lambda: {"free": ["5"], "paid": ["7"], "admin": ["111", "999"]})
    assert tb._load_subscribers()["admin"] == ["111"]
    assert sorted(tb._load_subscribers(raw=True)["admin"]) == ["111", "999"]
    assert [r["recipient_key"] for r in delivery.resolve_signal_recipients()] == ["111"]
    assert tb._is_admin_chat("999") is False and tb._is_admin_chat("111") is True
    r = tb.handle_update({"message": {"chat": {"id": 999}, "text": "/fill 2330 100"}})
    assert "只開放站主" in r


def test_pool_breadth_tie_does_not_pick_intraday_date(monkeypatch):
    """Codex 第 4／5 輪：資料很少（不足 30 檔）時不算市場寬度，不會選到盤中多出 K 棒的今天而露出追蹤檔數。"""
    from state_store import store
    base = [("2026-12-03", 10.0), ("2026-12-04", 10.5)]
    data = {"1101.TW": list(base), "1102.TW": list(base),
            "2330.TW": base + [("2026-12-07", 11.0)], "2317.TW": base + [("2026-12-07", 9.0)]}
    monkeypatch.setattr(store, "get_daily_closes_recent", lambda n: data)
    app_module._pool_cache.update(ts=0, v=None)
    v = app_module._scan_pool_breadth()
    app_module._pool_cache.update(ts=0, v=None)
    assert v is None
    data.update({"2454.TW": base + [("2026-12-07", 11.0)]})      # 今天 3 票、前一日 2 票：仍不採用
    app_module._pool_cache.update(ts=0, v=None)
    assert app_module._scan_pool_breadth() is None
    app_module._pool_cache.update(ts=0, v=None)


def test_owner_only_watchlist_pref_skip_is_not_failure(monkeypatch):
    """Codex 第 4 輪：只給站主＋只推自選股時，非自選股訊號略過不算推播失敗，也不送任何人。"""
    import telegram_bot as tb
    sent = []
    monkeypatch.setattr(tb, "TELEGRAM_CHAT_ID", "111", raising=False)
    monkeypatch.setattr(tb, "send_message", lambda *a, **k: sent.append(a) or True)
    r = tb.push_signal({"code": "2330", "ticker": "2330.TW", "name": "台積電", "direction": "buy", "score": 80},
                       occurrence="planb-skip-test", public_only=True)
    assert r["any_ok"] is True and r["skipped"] == "owner_pref" and r["owner_configured"] is False
    assert sent == []
    # 掃描器只看 any_ok 會把它當送達：影子紀錄標送達時要排除（Codex 第 5 輪）
    assert "2330.TW" in tb.pref_skipped_among(["2330.TW"])
    import shadow
    from state_store import store
    shadow.ensure_table()
    with store._conn() as conn:
        conn.execute("DELETE FROM shadow_signals WHERE ticker IN ('2330.TW','2317.TW') AND kind='candidate'")
        for t in ("2330.TW", "2317.TW"):
            conn.execute("INSERT INTO shadow_signals (ticker, kind, sent, delivered, bar_date) VALUES (?,?,?,?,?)",
                         (t, "candidate", 1, 0, "2026-12-07"))
    shadow.mark_delivered({"2330.TW": True, "2317.TW": True})
    with store._conn() as conn:
        got = {dict(r)["ticker"]: dict(r)["delivered"] for r in conn.execute(
            "SELECT ticker, delivered FROM shadow_signals WHERE ticker IN ('2330.TW','2317.TW') AND kind='candidate'")}
        conn.execute("DELETE FROM shadow_signals WHERE ticker IN ('2330.TW','2317.TW') AND kind='candidate'")
    assert got == {"2330.TW": 0, "2317.TW": 1}       # 略過的不標送達；真的送出的照常標
    # 之後同一檔真的送出成功 → 移出略過清單（不會被誤排除）
    tb._note_pref_skip("2330.TW", skipped=False)
    assert "2330.TW" not in tb.pref_skipped_among(["2330.TW"])
    # 讀不到略過清單時保守處理：整批不標送達
    # 真實讀取失敗路徑：read_meta 回 error（不是 get_meta 的預設值）
    monkeypatch.setattr(store, "read_meta", lambda k: ("error", None))
    with store._conn() as conn:
        conn.execute("INSERT INTO shadow_signals (ticker, kind, sent, delivered, bar_date) VALUES (?,?,?,?,?)",
                     ("2317.TW", "candidate", 1, 0, "2026-12-07"))
    shadow.mark_delivered({"2317.TW": True})
    with store._conn() as conn:
        d = dict(conn.execute("SELECT delivered FROM shadow_signals WHERE ticker='2317.TW' AND kind='candidate'").fetchone())
        conn.execute("DELETE FROM shadow_signals WHERE ticker='2317.TW' AND kind='candidate'")
    assert d["delivered"] == 0
    monkeypatch.undo()
    # 週五晚略過、週一 06:00 代寫（約 56～62 小時後）仍排除
    import time as _t
    store.set_meta(tb._PREF_SKIP_PREFIX + "2454.TW", _t.time() - 62 * 3600)
    assert tb.pref_skipped_among(["2454.TW", "2317.TW"]) == {"2454.TW"}
    # 各檔獨立鍵：清除一檔不影響另一檔
    tb._note_pref_skip("2603.TW")
    tb._note_pref_skip("2454.TW", skipped=False)
    assert tb.pref_skipped_among(["2454.TW", "2603.TW"]) == {"2603.TW"}
    store.delete_meta(tb._PREF_SKIP_PREFIX + "2603.TW")
