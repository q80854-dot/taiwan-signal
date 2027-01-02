"""與我相關（12/28）：每個帳號只看得到自己的；讀不到與沿用照實列出；鈴鐺、面板、頁面是同一份；內容只來自官方公開資料。"""
import json
import logging
import time
import uuid
from datetime import datetime, timezone

import pytest

import app as appmod
import calendar_store
import market_extras
import members
import my_events
import my_feed

H = {"X-TS": "1"}
TODAY = "2026-12-28"                      # 週一
A1, B1, OTC1 = "9901", "9902", "9903"     # 虛構代號與名稱
NAMES = {A1: "測試股A", B1: "測試股B", OTC1: "測試股C"}


def client(sub):
    cl = appmod.app.test_client()
    st = members.status_of(sub)
    tok = members.sign({"sub": sub, "exp": int(time.time()) + 3600, "iat": int(time.time()), "v": int(st.get("sess_ver") or 0),
                        "g": members._gen(members.get_member(sub)), "j": uuid.uuid4().hex})
    cl.set_cookie(members.COOKIE, tok)
    return cl


def person(email=None, name="小明"):
    sub = "f-" + uuid.uuid4().hex[:8]
    members.upsert_member(sub, email or sub + "@example.com", name)
    return sub, client(sub)


def add(sub, *codes, at="2026-12-01T00:00:00+00:00"):
    for c in codes:
        members.add_item(sub, "自選股", c, NAMES[c], "OTC" if c == OTC1 else "TSE")
    with members._store()._conn() as c:
        c.execute("UPDATE member_watch SET added_at=? WHERE sub=?", (at, sub))


def put(src, rows=None, extra=None, err=None, at=None):
    calendar_store._put(src, {"at": time.time() if at is None else at, "t": time.time(), "n": 1, "err": err, "fails": 1 if err else 0, "rows": rows or [], "extra": extra or {}})


@pytest.fixture
def world(monkeypatch):
    """固定今天，放入一組虛構的官方資料（只在記憶體與暫存資料庫）。"""
    now = datetime(2026, 12, 28, 10, 0, tzinfo=my_events._TPE)
    t0 = time.time()                       # 通知的寫入時間也要落在固定的「今天」，先後順序照實際經過時間；否則 12/29 起通知會變成「未來」
    monkeypatch.setattr(members, "_now", lambda: datetime.fromtimestamp(now.timestamp() + time.time() - t0, timezone.utc).isoformat())
    monkeypatch.setattr(members, "enabled", lambda: True)
    monkeypatch.setenv("OWNER_EMAILS", "boss@example.test")
    monkeypatch.setattr(my_events, "now", lambda: now)
    monkeypatch.setattr(my_events, "next_open", lambda d: my_events.day(d, 1))
    members.ensure_tables()
    monkeypatch.setattr(calendar_store, "_now", lambda: my_events.now())
    calendar_store._reset_for_test()
    calendar_store._state.update(loaded=True, tried=time.time() + 9e8)
    put("ex", [{"c": A1, "n": NAMES[A1], "d": "2026-12-29", "m": "TSE", "ty": "息", "cash": 4.5, "stock": None, "pc": 90.0, "pd": "2026-12-25"},
               {"c": B1, "n": NAMES[B1], "d": "2027-02-10", "m": "TSE", "ty": "息", "cash": None, "stock": None}])
    put("conf", [{"code": A1, "name": NAMES[A1], "market": "上市", "date": TODAY, "end": None, "time": "14:00", "announced": "2026-12-20", "changed": False, "place": None, "url": None}])
    put("disp", [{"c": B1, "n": NAMES[B1], "a": "2026-12-22", "b": "2026-12-30", "w": "連續三次", "m": "TSE"}])
    put("agm", [{"c": A1, "n": NAMES[A1], "d": "2027-01-15", "m": "TSE", "k": "臨時會", "pl": "台北市", "el": True}])
    put("news", extra={"pay": {f"{A1}:2026-12-29": "2027-01-20"}, "egm": [], "cap": []})
    monkeypatch.setitem(market_extras._cache, "v", {"at": time.time(), "errors": [], "halt": {}, "twse_disposal": {}})
    import material_news
    material_news.ensure_table()
    from state_store import store
    store.set_meta("material_news_last_poll", {"at": "2026-12-28T01:00:00+00:00", "ok": {"上市": True, "上櫃": True}})
    store.set_meta("feed_seen_state", {"revenue": "x", "quarter": "x"})
    my_events.ensure_tables()
    with store._conn() as conn:
        for t in ("material_news", "feed_seen"):
            conn.execute(f"DELETE FROM {t}")
        conn.execute("INSERT INTO material_news (uid,code,name,market,date,time,subject,detail,category,level,first_seen) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                     ("u1", A1, NAMES[A1], "上市", "2026-12-26", "17:30:00", "公告本公司董事會決議", "", "股利／股東會", "low", "2026-12-26T09:40:00+00:00"))
        conn.execute("INSERT INTO feed_seen (kind,code,period,seen_on,data) VALUES (?,?,?,?,?)",
                     ("revenue", A1, "2026-11", "2026-12-10", json.dumps({"revenue": 250_000, "pm": 240_000, "ly": 200_000, "streak": 5})))
    yield monkeypatch
    calendar_store._reset_for_test()


def get(cl, q=""):
    r = cl.get("/api/my/feed" + q)
    assert r.status_code == 200, r.get_json()
    assert r.headers["Cache-Control"] == "no-store"
    return r.get_json()


def every(d):
    return d["today"] + d["upcoming"] + d["read"] + ([d["next"]] if d["next"] else [])


# ───────── 隔離 ─────────
def test_two_accounts_and_owner_only_see_their_own(world):
    (a, ca), (b, cb), (o, co) = person(name="小明"), person(name="小華"), person("boss@example.test", "站主")
    add(a, A1), add(b, B1)
    members.add_note(a, "price_up", f"{NAMES[A1]}（{A1}）已觸及你設的價位", "x", A1)
    A, B, O = get(ca), get(cb), get(co)
    assert {x["code"] for x in every(A)} == {A1} and {x["code"] for x in every(B)} == {B1} and every(O) == []
    assert A["account"] == {"name": "小明", "email_masked": "f***@example.com"} and B["account"]["name"] == "小華"
    assert O["coverage"] == {"watch": 0, "holdings": 0, "alerts": 0, "stocks": 0} and (A["unread"], B["unread"], O["unread"]) == (1, 0, 0)
    for q in (f"?sub={a}", f"?days=14&sub={a}&member={a}&email={a}@example.com"):            # 帶別人的識別參數、標頭都沒有作用
        assert {x["code"] for x in every(get(cb, q))} == {B1} and every(get(co, q)) == []
    assert cb.get("/api/my/feed", headers={"X-Member": a, "X-Sub": a}).get_json()["account"]["name"] == "小華"
    assert not ({x["id"] for x in every(A)} & {x["id"] for x in every(B)})


def test_cannot_mark_or_change_another_account(world):
    (a, ca), (b, cb) = person(), person()
    add(a, A1), add(b, A1)
    for s in (a, b):
        members.add_note(s, "price_up", f"{NAMES[A1]}（{A1}）已觸及你設的價位", "x", A1)
    ids = [x["id"] for x in every(get(ca))]
    assert cb.post("/api/my/feed/read", json={"ids": ids, "sub": a}, headers=H).status_code == 200
    assert get(ca)["unread"] == 1 and get(cb)["unread"] == 1                    # 拿別人的編號：誰的都沒動
    assert cb.post("/api/my/feed/read", json={}, headers=H).get_json()["unread"] == 0 and get(ca)["unread"] == 1
    cb.put("/api/my/notify", json={"on": {"news": False}, "sub": a}, headers=H)
    assert my_feed.prefs_of(a)["on"]["news"] is True and my_feed.prefs_of(b)["on"]["news"] is False


def test_logout_and_account_switch(world):
    (a, ca), (b, _) = person(), person(name="小華")
    add(a, A1)
    assert every(get(ca))
    old = ca.get_cookie(members.COOKIE).value
    assert ca.post("/auth/logout", headers=H).status_code == 200
    ca.set_cookie(members.COOKIE, old)                                  # 複製出去的舊 cookie 也不能再用
    assert ca.get("/api/my/feed").status_code == 401
    ca.set_cookie(members.COOKIE, client(b).get_cookie(members.COOKIE).value)
    d = get(ca)
    assert d["account"]["name"] == "小華" and every(d) == []


def test_logs_have_no_codes_or_accounts(world, caplog):
    a, ca = person()
    add(a, A1)
    world.setattr(my_events, "_news", lambda *x: (_ for _ in ()).throw(RuntimeError(f"{A1} {NAMES[A1]} {a}")))
    with caplog.at_level(logging.DEBUG):
        get(ca)
        world.setattr(my_feed, "interests", lambda s: (_ for _ in ()).throw(RuntimeError(f"{A1} {a}")))
        assert ca.get("/api/my/feed").status_code == 503
    assert "RuntimeError" in caplog.text and A1 not in caplog.text and a not in caplog.text and NAMES[A1] not in caplog.text


# ───────── 分組、排序、內容 ─────────
def test_sections_order_and_text(world):
    import records
    a, ca = person()
    add(a, A1)
    with members._store()._conn() as conn:
        records.save(conn, a, A1, 0, {"q": 2000, "p": 90.0}, "t")
        records.save(conn, a, B1, 0, {"q": 1000, "p": 18.0}, "t")
    d = get(ca)
    assert d["coverage"] == {"watch": 1, "holdings": 2, "alerts": 0, "stocks": 2}
    assert [(x["kind"], x["code"]) for x in d["today"]] == [("watch", B1), ("conf", A1)]       # 處置還沒結束的算今天；要留意的在前
    assert [(x["title"], x["date"], x["importance"]) for x in d["upcoming"]] == [
        ("除息", "2026-12-29", 3), ("現金股利發放", "2027-01-20", 3), ("股東臨時會", "2027-01-15", 2)]
    assert d["upcoming"][0]["detail"] == ("每股現金股利 4.5 元，殖利率 5.00%（以 12/25 收盤價 90.00 元計算），現金股利 1/20 發放。"
                                          "你持有 2,000 股，預估可領現金股利 9,000 元（未扣稅費）")
    assert d["upcoming"][1]["detail"].endswith("每股 4.5 元，除息日 12/29") and d["upcoming"][2]["detail"] == "台北市，改選董事"
    assert d["next"]["title"] == "除息" and d["upcoming"][0]["held"] == 2000
    rev = next(x for x in d["read"] if x["kind"] == "revenue")
    assert rev["title"] == "2026 年 11 月營收 2.50 億元" and rev["detail"] == "年增率 +25.0%，月增率 +4.2%，連續 5 個月年增。本站 12/10 取得"
    assert [x["date"] for x in d["read"]] == sorted((x["date"] for x in d["read"]), reverse=True)
    assert all(x["source"] and x["date"] and x["as_of"] for x in every(d))


def test_far_event_only_as_next(world):
    a, ca = person()
    add(a, B1)
    d = get(ca)
    assert d["upcoming"] == [] and d["next"]["date"] == "2027-02-10" and d["next"]["detail"] == ""        # 金額沒公布就不寫


def test_read_moves_out_of_today_and_new_note_brings_it_back(world):
    a, ca = person()
    add(a, A1)
    t = get(ca)["today"]
    assert [x["kind"] for x in t] == ["conf"] and t[0]["unread"] is False                 # 沒有通知過的不算未讀
    d = ca.post("/api/my/feed/read", json={"ids": [t[0]["id"], "nope"]}, headers=H).get_json()
    assert d["today"] == [] and t[0]["id"] in {x["id"] for x in d["read"]}
    up = d["upcoming"][0]["id"]
    d = ca.post("/api/my/feed/read", json={"ids": [up]}, headers=H).get_json()
    assert up in {x["id"] for x in d["upcoming"]}                                       # 未來的事看過仍留在未來
    members.add_note(a, "price_up", f"{NAMES[A1]}（{A1}）已觸及你設的價位", "你設的上漲提醒價 100 元。", A1)
    d = get(ca)
    assert d["unread"] == 1 and (d["today"][0]["name"], d["today"][0]["title"], d["today"][0]["importance"]) == (NAMES[A1], "已觸及你設的價位", 3)
    d = ca.post("/api/my/feed/read", json={}, headers=H).get_json()
    assert d["unread"] == 0 and members.unread_count(a) == 0


def test_stale_and_unreadable_are_said_not_hidden(world):
    a, ca = person()
    add(a, A1)
    ex = calendar_store.rec("ex")["rows"]
    put("ex", ex, err="HTTP 500")                                                       # 有上一批、這次失敗：沿用並標明
    calendar_store._mem.pop("conf"), calendar_store._build_lock                          # 從來沒抓到
    calendar_store._state["rev"] += 1
    world.setitem(market_extras._cache, "v", None)
    world.setattr(market_extras, "_load_last_good", lambda *x: None)
    d = get(ca)
    st = {(x["kind"], x["state"]) for x in d["missing"]}
    assert {("ex", "stale"), ("conf", "missing"), ("watch", "missing"), ("halt", "missing")} <= st and "macro" not in {k for k, _ in st}
    assert next(x for x in d["upcoming"] if x["title"] == "除息")["stale"] is True
    assert "HTTP" not in json.dumps(d["missing"], ensure_ascii=False)                    # 錯誤原文只給站主


def test_nothing_readable_at_all(world):
    a, ca = person()
    add(a, A1)
    world.setattr(calendar_store, "_events", lambda now: None)
    d = get(ca)
    assert {"ex", "conf", "watch", "agm", "halt"} <= {x["kind"] for x in d["missing"] if x["state"] == "missing"}


def test_no_stocks_no_login_bad_days(world):
    a, ca = person()
    d = get(ca)
    assert every(d) == [] and d["coverage"]["stocks"] == 0 and d["missing"] == []
    assert appmod.app.test_client().get("/api/my/feed").status_code == 401
    for q in ("0", "61", "abc", "-1", "１"):
        assert ca.get("/api/my/feed", query_string={"days": q}).status_code == 400
    assert ca.post("/api/my/feed/read", json={"ids": "x"}, headers=H).status_code == 400
    assert ca.post("/api/my/feed/read", json={}).status_code == 403                      # 沒帶自家標頭（跨站）


# ───────── 月營收、季報的取得日 ─────────
def test_first_scan_is_a_baseline_then_new_ones_get_a_date(world):
    from state_store import store
    store.set_meta("feed_seen_state", {})
    q = {(A1, "2026Q3"): {"eps": 45.2, "name": NAMES[A1]}}
    r = {(A1, "2026-11"): {"revenue": 1, "pm": 1, "ly": 1, "streak": 0}, (B1, "2026-11"): {"revenue": 1, "pm": 1, "ly": 1, "streak": 0}}
    world.setattr(my_events, "_quarter_now", lambda: dict(q))
    world.setattr(my_events, "_revenue_now", lambda: dict(r))
    world.setattr(my_events, "_quarter_sig", lambda: len(q))
    world.setattr(my_events, "_rev_sig", lambda: len(r))
    my_events._sig.clear()
    assert my_events.scan() == {"revenue": 0, "quarter": 0}
    assert not list(my_events._seen({A1, B1}, "2026-12-27", "2026-12-28", []))
    q[(A1, "2027Q3")] = {"eps": 50.0, "name": NAMES[A1]}
    assert my_events.scan() == {"quarter": 1}                         # 沒有變動的種類不重讀
    e = list(my_events._seen({A1}, TODAY, TODAY, []))
    assert [x["title"] for x in e] == ["2027 年第 3 季財報，前 3 季累計 EPS 50 元"] and e[0]["detail"].startswith("去年同期 45.2 元")
    my_events._sig.clear()                                              # 重新啟動後重看一次，不會變成新公布
    assert my_events.scan() == {"revenue": 0, "quarter": 0}


def test_revenue_numbers_come_from_the_official_archive(world):
    import market_history as mh
    mh.ensure_tables()
    with members._store()._conn() as c:
        c.execute("DELETE FROM revenue_monthly")
        for p, v, pm, ly, own in (("2026-11", 300, 250, 200, 1), ("2026-10", 250, 240, 240, 1), ("2026-09", 240, 1, 260, 1), ("2025-11", 200, None, None, 0)):
            c.execute("INSERT INTO revenue_monthly (code,period,revenue,revenue_pm,revenue_ly,own) VALUES (?,?,?,?,?,?)", (A1, p, v, pm, ly, own))
        c.execute("INSERT INTO revenue_monthly (code,period,revenue,own) VALUES (?,'2026-11',5,0)", (B1,))
    assert my_events._rev_sig() == ("2026-11", 1)
    assert my_events._revenue_now() == {(A1, "2026-11"): {"revenue": 300, "pm": 250, "ly": 200, "streak": 2}}


def test_delete_account_clears_everything(world):
    a, ca = person()
    add(a, A1)
    my_feed.save_prefs(a, {"on": {"news": False}})
    ca.post("/api/my/feed/read", json={}, headers=H)
    with members._store()._conn() as conn:
        conn.execute("INSERT INTO member_note_meta (id, sub, data) VALUES (?,?,'{}')", ("x" + a, a))
        conn.execute("INSERT INTO member_sent (sub, k, day) VALUES (?,'k','d')", (a,))
    assert ca.post("/api/my/account/delete", json={"confirm": "刪除"}, headers=H).status_code == 200
    with members._store()._conn() as conn:
        for t in my_feed.TABLES + ("member_push",):
            assert t in members.MEMBER_TABLES
            assert conn.execute(f"SELECT COUNT(*) AS n FROM {t} WHERE sub=?", (a,)).fetchone()["n"] == 0
