"""會員通知的產生（12/28）：早上與收盤後各最多一則、有事才發；重要公告單發；去重、每日上限、偏好、讀不到就先不發。
取代 test_member_events_1227.py：早上那一則改成涵蓋持股與提醒、當天的除權息也列、可逐項關閉。"""
import json
import logging
import re
from datetime import datetime

import pytest

import app as A
import calendar_store
import market_extras
import market_history
import members
import my_events
import my_feed
import my_notify
import price_alerts
import scheduled_jobs as J
import stock_universe
from tests.test_my_feed_1228 import A1, B1, H, NAMES, OTC1, TODAY, add, get, person, put, world  # noqa: F401

NA, NB = f"{NAMES[A1]}（{A1}）", f"{NAMES[B1]}（{B1}）"


@pytest.fixture
def w(world):  # noqa: F811
    from state_store import store
    with members._store()._conn() as c:
        for t in ("member_watch", "member_alerts", "member_records", "member_notes", "member_sent", "member_note_meta", "member_feed_read", "material_news", "feed_seen"):
            c.execute(f"DELETE FROM {t}")
    store.set_meta("my_notify_since", "2026-12-27T00:00:00+00:00")
    world.setattr(my_events, "scan", lambda *a: {})
    return world


def news(uid, code, seen="2026-12-28T01:30:00+00:00", date=TODAY, level="high", cat="營運／資產", subject="公告取得設備"):
    with members._store()._conn() as c:
        c.execute("INSERT INTO material_news (uid,code,name,market,date,time,subject,detail,category,level,first_seen) VALUES (?,?,'','上市',?,'09:20:00',?,'',?,?,?)",
                  (uid, code, date, subject, cat, level, seen))


def at(w, h, m=0, day=28):
    w.setattr(my_events, "now", lambda: datetime(2026, 12, day, h, m, tzinfo=my_events._TPE))


# ───────── 早上 ─────────
def test_morning_only_own_once_and_text(w):
    (a, ca), (b, _), (c, _) = person(), person(), person()
    add(a, A1), add(b, B1)
    assert my_notify.send_morning() == 1 and my_notify.send_morning() == 0
    n, = members.notes_of(a)
    assert n["title"] == "12/28 早上：法說會 1 場、除權息 1 檔" and n["code"] == A1
    assert n["body"] == f"{NA}今天 14:00 法說會；{NA}12/29 除息，每股現金股利 4.5 元，今天收盤仍持有才能參加。"
    assert members.notes_of(b) == [] and members.notes_of(c) == []           # 沒有事就不發（處置中間的日子不提醒）
    d = get(ca)
    assert d["unread"] == 2 == sum(x["unread"] for x in d["today"] + d["upcoming"])
    assert "digest" not in {x["kind"] for x in d["today"] + d["read"]}            # 列的是事件本身，不重複列彙整
    first = d["today"][0]["id"]
    assert ca.post("/api/my/feed/read", json={"ids": [first]}, headers=H).get_json()["unread"] == 1 and members.unread_count(a) == 1
    assert ca.post("/api/my/feed/read", json={"ids": [d["upcoming"][0]["id"]]}, headers=H).get_json()["unread"] == 0
    assert members.unread_count(a) == 0                                           # 彙整裡的每一件都看過，那則通知才算已讀


def test_next_day_reminder_is_unread_again(w):
    a, ca = person()
    add(a, A1)
    my_notify.send_morning()
    ca.post("/api/my/feed/read", json={}, headers=H)
    w.setattr(members, "_now", lambda: "2099-01-01T00:00:00+00:00")
    at(w, 7, 43, 29)
    assert my_notify.send_morning() == 1
    assert members.notes_of(a)[0]["body"] == f"{NA}今天除息，每股現金股利 4.5 元。"
    assert [(x["title"], x["unread"]) for x in get(ca)["today"]] == [("除息", True)]


def test_morning_disposal_last_day(w):
    a, _ = person()
    add(a, B1)
    at(w, 7, 43, 30)
    assert my_notify.send_morning() == 1 and members.notes_of(a)[0]["body"] == f"{NB}今天是處置最後一天。"


def test_morning_adds_unsent_announcements_since_last_evening(w):
    a, _ = person()
    add(a, B1)
    news("n1", B1, seen="2026-12-27T12:00:00+00:00", date="2026-12-27", level="medium", subject="前一晚的公告")
    assert my_notify.send_singles() == 0                                        # 不是要留意等級：不單獨發
    assert my_notify.send_morning() == 1
    n, = members.notes_of(a)
    assert n["title"] == "12/28 早上：重大訊息 1 則" and n["body"] == f"{NB}營運／資產：前一晚的公告。"
    w.setattr(stock_universe, "build_full_universe", rows)
    assert my_notify.send_close() == 0                                          # 早上列過的，收盤後不再列


def test_toggles(w):
    a, _ = person()
    add(a, A1)
    my_feed.save_prefs(a, {"on": {"conf": False}})
    assert my_notify.send_morning() == 1 and "法說會" not in members.notes_of(a)[0]["title"]
    b, _ = person()
    add(b, A1)
    my_feed.save_prefs(b, {"am": False})
    assert my_notify.send_morning() == 0 and members.notes_of(b) == []            # 關掉彙整就不發，也不改成一則一則發
    c, _ = person()
    members.set_prefs(c, {"events": False})                                       # 改版前關掉「自選股事件提醒」的人維持關閉
    assert my_feed.prefs_of(c)["on"]["ex"] is False and my_feed.prefs_of(c)["on"]["news"] is True


def test_missing_source_waits_then_says_so(w):
    a, _ = person()
    add(a, A1)
    calendar_store._mem.pop("ex")
    calendar_store._state["rev"] += 1
    assert my_notify.send_morning() is None and members.notes_of(a) == []
    assert my_notify.send_morning(last=True) == 1
    assert members.notes_of(a)[0]["body"].endswith("除權息暫時無法讀取，這次沒有列入。")


def test_stale_source_is_sent_with_a_note(w):
    a, _ = person()
    add(a, A1)
    put("ex", calendar_store.rec("ex")["rows"], err="HTTP 500")
    assert my_notify.send_morning() == 1 and "沿用" in members.notes_of(a)[0]["body"] and "HTTP" not in members.notes_of(a)[0]["body"]


# ───────── 重要公告單發 ─────────
def test_single_only_to_holders_and_no_repeat(w):
    from state_store import store
    (a, ca), (b, _) = person(), person()
    add(a, A1), add(b, B1)
    news("n1", A1)
    store.set_meta("my_notify_since", None)
    assert my_notify.send_singles() == 0                       # 第一次執行只記起算時間
    store.set_meta("my_notify_since", "2026-12-28T00:00:00+00:00")
    assert my_notify.send_singles() == 1 and my_notify.send_singles() == 0
    n, = members.notes_of(a)
    assert (n["title"], n["body"], n["code"]) == (f"{NA}重大訊息：營運／資產", "公告取得設備", A1) and members.notes_of(b) == []
    it = next(x for x in get(ca)["today"] if x["kind"] == "news")
    assert it["unread"] is True and it["id"] == n["id"] and it["title"] == "營運／資產"
    my_notify.send_morning()
    assert "重大訊息" not in members.notes_of(a)[0]["title"]          # 單獨發過的不再列進彙整


def test_not_sent_for_news_before_the_stock_was_added(w):
    a, _ = person()
    add(a, A1, at="2026-12-28T01:45:00+00:00")
    news("n1", A1, seen="2026-12-28T01:30:00+00:00")
    assert my_notify.send_singles() == 0
    news("n2", A1, seen="2026-12-28T01:50:00+00:00")
    assert my_notify.send_singles() == 1


def test_new_disposal_is_single_and_quarter_waits_for_digest(w):
    a, _ = person()
    add(a, A1, B1)
    with members._store()._conn() as c:
        c.execute("INSERT INTO feed_seen (kind,code,period,seen_on,data) VALUES ('quarter',?,'2026Q3',?,?)", (A1, TODAY, json.dumps({"eps": 45.2, "eps_ly": 39.8})))
        c.execute("INSERT INTO feed_seen (kind,code,period,seen_on,data) VALUES ('quarter',?,'2026Q3','','{}')", (B1,))
    put("disp", [{"c": B1, "n": NAMES[B1], "a": "2026-12-29", "b": "2026-12-31", "w": "連續三次", "m": "TSE"}])
    assert my_notify.send_singles() == 1
    n, = members.notes_of(a)
    assert (n["kind"], n["title"], n["body"]) == ("watch", f"{NB}處置股", "處置期間 12/29 到 12/31，連續三次")
    w.setattr(stock_universe, "build_full_universe", lambda: rows(x=0.0))
    assert my_notify.send_close() == 1
    n = members.notes_of(a)[0]
    assert n["title"] == "12/28 收盤後：季報 1 家" and n["body"] == f"{NA}2026 年第 3 季財報，前 3 季累計 EPS 45.2 元，去年同期 39.8 元。本站 12/28 取得。"


def test_day_cap_folds_the_rest_into_one(w):
    a, ca = person()
    add(a, A1)
    for i in range(12):
        news(f"n{i}", A1, subject=f"第{i}則")
    my_notify.send_singles()
    assert len(members.notes_of(a)) == 12
    news("x1", A1, subject="多一則"), news("x2", A1, subject="多兩則")
    my_notify.send_singles()
    news("x3", A1, subject="多三則")
    my_notify.send_singles()
    L = members.notes_of(a, limit=100)
    more = [n for n in L if n["kind"] == "more"]
    assert len(L) == 13 and len(more) == 1 and more[0]["title"] == "12/28 今天另外 3 則通知"
    d = get(ca)
    assert sum(x["unread"] for x in d["today"] if x["kind"] == "news") == 15 == d["unread"]          # 收成一則的也看得到；「其他通知」那一列不重複算


def test_price_alert_uses_the_hooks(w):
    (a, ca), (b, cb) = person(), person()
    for s in (a, b):
        members.set_alert(s, A1, NAMES[A1], "TSE", 1000, None)
    w.setattr(members, "_alert_prices", lambda pairs, **k: {A1: (1001.0, "mis", "10:05:00")})
    w.setattr(members, "_set_sec", lambda *a: None)          # 當成開盤前就設好的：不讓結果跟著跑測試的時間變
    pushed = []
    w.setitem(price_alerts.HOOKS, "after", lambda subs: pushed.append(list(subs)))
    my_feed.save_prefs(b, {"on": {"price": False}})
    assert members.check_member_alerts() == 1 and members.check_member_alerts() == 0
    n, = members.notes_of(a)
    assert n["title"] == f"{NA}已觸及你設的價位" and n["body"].startswith("你設的上漲提醒價 1,000 元。")
    assert "1001" not in n["body"] and "1,001" not in n["body"] and pushed == [[a]]
    assert members.notes_of(b) == [] and members.alerts_of(b)[0]["fired"] == {} and get(cb)["unread"] == 0
    x = get(ca)["today"][0]
    assert (x["kind"], x["name"], x["title"], x["unread"]) == ("price", NAMES[A1], "已觸及你設的價位", True)
    with members._store()._conn() as c:
        assert c.execute("SELECT COUNT(*) AS n FROM member_sent WHERE sub=? AND single=1", (a,)).fetchone()["n"] == 1


def test_hooks_are_the_real_ones():
    h = my_notify.alert_hooks()
    assert set(h) == set(price_alerts.HOOKS) and all(price_alerts.HOOKS.values())


def test_one_failure_does_not_stop_others_and_rolls_back(w):
    (a, _), (b, _) = person(), person()
    add(a, A1), add(b, A1)
    news("n1", A1)
    real = members._insert_note
    w.setattr(members, "_insert_note", lambda conn, sub, *k, **kw: (_ for _ in ()).throw(RuntimeError("x")) if sub == a else real(conn, sub, *k, **kw))
    with pytest.raises(RuntimeError, match="1 位會員"):
        my_notify.send_singles()
    assert len(members.notes_of(b)) == 1
    w.setattr(members, "_insert_note", real)
    assert my_notify.send_singles() == 1 and len(members.notes_of(a)) == 1       # 沒寫成功的下一輪補上


# ───────── 收盤後 ─────────
def rows(n=1100, x=5.77, **over):
    out = [{"code": str(8000 + i) if i < 900 else f"T{i}", "name": "x", "market": "OTC" if i % 2 else "TSE", "close": 10.0, "change_pct": 0.0, "volume_lots": 1, "quote_date": TODAY} for i in range(n)]
    for c, mk, px, ch, v in ((A1, "TSE", 1100.0, x, 90000), (B1, "TSE", 200.0, -1.23, 30000), (OTC1, "OTC", 400.0, 0.0, 500)):
        out.append({"code": c, "name": NAMES[c], "market": mk, "close": px, "change_pct": ch, "volume_lots": v, "quote_date": TODAY, **over})
    return out


def test_close_only_when_something_happened(w):
    (a, ca), (b, _) = person(), person()
    add(a, A1, B1, OTC1), add(b, B1)
    w.setattr(stock_universe, "build_full_universe", rows)
    assert my_notify.send_close() == 1 and my_notify.send_close() == 0            # 只有小跌的那位不發
    n, = members.notes_of(a)
    assert n["title"] == "12/28 收盤後：1 檔收盤有變化" and n["body"] == f"{NA}收盤 1,100.00 元，上漲 5.77%。" and n["code"] == A1
    assert members.notes_of(b) == []
    it = next(x for x in get(ca)["today"] if x["kind"] == "close")
    assert it["lines"] == [{"code": A1, "name": NAMES[A1], "close": 1100.0, "pct": 5.77, "text": "上漲 5.77%"}] and it["source"].startswith("證交所")
    c, _ = person()
    add(c, A1)
    my_feed.save_prefs(c, {"pm": False})
    assert my_notify.send_close() == 0 and members.notes_of(c) == []


@pytest.mark.parametrize("bad", ["live", "intraday_base", "price_is_ref", "no_trade_today"])
def test_close_never_uses_intraday_prices(w, bad):
    a, _ = person()
    add(a, A1)
    w.setattr(stock_universe, "build_full_universe", lambda: rows(**{bad: True}))
    assert my_notify.send_close(last=True) == 0 and members.notes_of(a) == []


def test_close_waits_for_today_then_sends_announcements_only(w):
    a, _ = person()
    add(a, A1)
    news("n1", A1, level="medium")
    w.setattr(stock_universe, "build_full_universe", lambda: [dict(r, quote_date="2026-12-24") for r in rows()])
    assert my_notify.send_close() is None and members.notes_of(a) == []
    with pytest.raises(RuntimeError, match="官方收盤"):
        my_notify.send_close(last=True)
    n, = members.notes_of(a)
    assert "公告取得設備" in n["body"] and n["body"].endswith("今天的官方收盤沒有取得，沒有比較漲跌幅。")


def test_optional_close_items(w):
    from state_store import store
    a, _ = person()
    add(a, A1, B1)
    my_feed.save_prefs(a, {"on": {"move": True, "inst": True, "volume": True, "high52": True}, "move_pct": 5})
    w.setattr(stock_universe, "build_full_universe", rows)
    days = [f"2026-12-{d:02d}" for d in range(27, 0, -1)]
    w.setattr(market_history, "prev_days", lambda d, n: days[:n])
    market_history.ensure_tables()
    store.upsert_official_volumes([("0000", "2026-01-01", 1)])     # 建表
    with store._conn() as c:
        c.execute("DELETE FROM inst_daily"), c.execute("DELETE FROM inst_daily_otc"), c.execute("DELETE FROM official_volume")
        for d in days[:20]:
            for k in (A1, B1):
                c.execute("INSERT INTO official_volume (code,bar_date,lots) VALUES (?,?,25000)", (k, d))
        for i, d in enumerate([TODAY] + days[:10]):
            c.execute("INSERT INTO inst_daily (trade_date,code,name,foreign_net,trust_net,total_net) VALUES (?,?,'x',?,?,0)", (d, A1, 100 if i < 5 else -1, 7 if i < 4 else 0))
    add(a, OTC1)
    assert my_notify.send_close() == 0                         # 有上櫃股票、上櫃法人今天還沒公布：先等
    with store._conn() as c:
        c.execute("INSERT INTO inst_daily_otc (code,trade_date,foreign_net,trust_net,dealer_net,total_net) VALUES (?,?,1,1,1,3)", (OTC1, TODAY))
    assert my_notify.send_close() == 1
    line, = json.loads(_meta(a))["lines"]
    assert line["text"] == "上漲 5.77%；成交量 90,000 張，是前 20 個交易日平均 25,000 張的 3.6 倍；外資連續 5 個交易日買超，合計 500 張"
    assert store.get_meta("my_high52_ready") is False             # 沒有官方日線就不判斷


def test_listed_only_member_does_not_wait_for_otc_institutional(w):
    from state_store import store
    a, _ = person()
    add(a, A1)
    my_feed.save_prefs(a, {"on": {"move": True, "inst": True}, "move_pct": 5})
    w.setattr(stock_universe, "build_full_universe", rows)
    w.setattr(market_history, "prev_days", lambda d, n: [f"2026-12-{x:02d}" for x in range(27, 27 - n, -1)])
    market_history.ensure_tables()
    with store._conn() as c:
        c.execute("DELETE FROM inst_daily"), c.execute("DELETE FROM inst_daily_otc")
        c.execute("INSERT INTO inst_daily (trade_date,code,name,foreign_net,trust_net,total_net) VALUES (?,?,'x',1,1,2)", (TODAY, A1))
    assert my_notify.send_close() == 1 and "法人買賣超今天還沒有取得" not in json.loads(_meta(a))["d"]


def test_moving_average_and_60_day(w):
    import price_ranks
    a, _ = person()
    add(a, A1, B1)
    w.setattr(stock_universe, "build_full_universe", rows)
    w.setattr(price_ranks, "watch", lambda by, day: {A1: {"ma": [(20, 1, 1050.5), (60, -1, 1201.0)], "hl": (1, 1099.0)}})
    my_feed.save_prefs(a, {"on": {"move": False, "ma": True, "high60": True}})
    assert my_notify.send_close() == 1
    line, = json.loads(_meta(a))["lines"]
    assert line["text"] == "站上 20 日均線（1,050.50 元）、跌破 60 日均線（1,201.00 元）；創 60 日新高（之前最高收盤 1,099.00 元）"


def test_moving_average_off_by_default_and_failure_said(w):
    import price_ranks
    a, _ = person()
    add(a, A1, B1)
    w.setattr(stock_universe, "build_full_universe", rows)

    def boom(by, day):
        raise RuntimeError("x")
    w.setattr(price_ranks, "watch", boom)
    assert my_feed.prefs_of(a)["on"]["ma"] is False and my_feed.prefs_of(a)["on"]["high60"] is False
    my_feed.save_prefs(a, {"on": {"move": True, "ma": True}, "move_pct": 3})
    assert my_notify.send_close() == 1
    assert "均線與 60 日新高新低這次沒有算出來，沒有列入" in json.loads(_meta(a))["d"]


def _meta(sub):
    with members._store()._conn() as c:
        return c.execute("SELECT data FROM member_note_meta WHERE sub=?", (sub,)).fetchone()["data"]


def test_finmind_days_are_not_used(w):
    from state_store import store
    w.setattr(market_history, "prev_days", lambda d, n: [f"2026-12-{x:02d}" for x in range(27, 27 - n, -1)])
    store.set_meta("inst_source:2026-12-25", {"source": "finmind"})
    try:
        assert my_notify._inst_streaks({A1}, TODAY) is None
    finally:
        store.set_meta("inst_source:2026-12-25", {"source": "twse"})


def test_high52_needs_official_bars(w):
    from state_store import store
    bars = [{"bar_date": my_events.day(TODAY, -i), "close": 1000.0 - i, "source": "OpenAPI"} for i in range(364, 0, -1) if i % 3]
    w.setattr(store, "get_cached_ohlcv_bars", lambda t, k, limit: bars)
    import official_bars as ob
    days = [b["bar_date"] for b in bars] + [TODAY]
    w.setattr(market_history, "prev_days", lambda d, n: days[-2::-1][:n])
    by = {d: ob.Bar(1.0, 1.0, 1.0, 1000.0, 1, 1000.0) for d in days}
    w.setattr(ob, "load", lambda q, since: ({m: {c: dict(by) for c in cs} for m, cs in q.items()}, {m: set(days) for m in q}))
    R = {r["code"]: r for r in rows()}
    assert my_notify._high52(R, {A1, B1}, TODAY) == {A1: "收盤 1,100.00 元，創 52 週新高（之前最高收盤 999.00 元）", B1: "收盤 200.00 元，創 52 週新低（之前最低收盤 636.00 元）"}
    by[days[9]] = by[days[9]]._replace(ref=990.0)                  # 中間有一天除息：前後價格不能直接比，不通知
    assert my_notify._high52(R, {A1, B1}, TODAY) == {}
    by[days[9]] = by[days[9]]._replace(ref=None)                   # 那一天無法判斷：也不通知
    assert my_notify._high52(R, {A1}, TODAY) == {}
    bars[5]["source"] = "yfinance"
    assert my_notify._high52(R, {A1}, TODAY) == {}


# ───────── 排程、日誌、偏好 ─────────
def test_jobs(w, monkeypatch):
    calls, failed = [], []
    monkeypatch.setattr(J, "_job_failed", lambda n, e, **k: failed.append(n))
    monkeypatch.setattr(my_notify, "send_morning", lambda last=False: calls.append(last) or 0)
    monkeypatch.setattr(J, "_tw_market_closed_today", lambda now=None: True)
    J.job_member_events(True), J.job_member_close(True)
    assert calls == [] and failed == []                        # 休市不發
    monkeypatch.setattr(J, "_tw_market_closed_today", lambda now=None: False)
    J.job_member_events(), J.job_member_events(True)
    assert calls == [False, True] and failed == []
    monkeypatch.setattr(my_notify, "send_close", lambda last=False: 1 / 0 if last else None)
    J.job_member_close()
    assert failed == []
    J.job_member_close(True)
    assert failed == ["job_member_close"]
    assert {"job_member_events", "job_member_close", "job_member_notify"} <= J._PRIVATE_JOBS and A.job_member_close is J.job_member_close


def test_schedule_avoids_the_busy_window():
    from pathlib import Path
    src = Path("app.py").read_text(encoding="utf-8")
    m = re.search(r'\(\("member_notify", .*\)\):\n', src).group(0)
    assert m == '(("member_notify", "0-14,17-23", "3-59/10"), ("member_notify_15", "15", "3-43/10"), ("member_notify_16", "16", "23-53/10")):\n'      # 15:45–16:15 不跑


def test_logs_only_counts(w, caplog):
    a, _ = person()
    add(a, A1)
    news("n1", A1)
    with caplog.at_level(logging.DEBUG):
        J.job_member_notify()
        my_notify.send_morning()
        w.setattr(my_feed, "prefs_of", lambda s: 1 / 0)
        news("n2", A1)
        J.job_member_notify()
    assert "1 位會員有新通知" in caplog.text and "ZeroDivisionError" in caplog.text
    assert A1 not in caplog.text and a not in caplog.text and NAMES[A1] not in caplog.text


def test_prefs_only_accept_known_values(w):
    a, ca = person()
    p = {"on": {"news": False, "evil": True, "ex": "no"}, "move_pct": 4, "quiet_from": "25:00", "quiet_to": "06:30", "am": "x", "sub": "other"}
    assert ca.put("/api/my/notify", json=p, headers=H).status_code == 200
    d = ca.get("/api/my/notify").get_json()
    on = {k["key"]: k["on"] for k in d["kinds"]}
    assert on["news"] is False and on["ex"] is True and "evil" not in on
    assert (d["prefs"]["move_pct"], d["prefs"]["quiet_from"], d["prefs"]["quiet_to"], d["prefs"]["am"]) == (5, "22:00", "06:30", True)
    b, cb = person()
    assert all(k["on"] == k["default"] for k in cb.get("/api/my/notify").get_json()["kinds"])
    assert ca.put("/api/my/notify", json=p).status_code == 403 and A.app.test_client().get("/api/my/notify").status_code == 401
    assert "重大訊息" in get(ca)["off"]


def test_text_has_no_advice_or_emoji():
    src = "".join(open(f, encoding="utf-8").read() for f in ("my_events.py", "my_notify.py", "my_feed.py", "webpush.py", "my_routes.py"))
    assert not re.search("建議買|建議賣|可以買|可以賣|進場|出場|加碼|減碼|看好|看壞", src)
    assert not re.search("[\U0001F300-\U0001FAFF\u2600-\u27BF]", src.replace('nm.strip("🔔⚠️ ")', ""))        # 只有「去掉舊通知標題的符號」那一處
