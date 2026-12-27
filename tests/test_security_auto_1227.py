"""2026-12-27 資安觀察與學習：只觀察、不改任何封鎖行為；會員不記；平常值、誤報、清理、週報、站主端點。"""
import json
import threading
import time

import pytest

import app as A
import members
import protect
import scheduled_jobs as J
import security_center
import security_events as E
import security_rules as R
import security_selftest as T
import security_weekly as W
import vuln_watch
from state_store import store

H = {"X-TS": "1", "Origin": "http://localhost"}
NOW = 1_900_000_000


@pytest.fixture()
def env(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "cid.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "secret-for-test")
    monkeypatch.setenv("OWNER_EMAILS", "boss@example.com")
    monkeypatch.setenv("SESSION_SECRET", "k" * 40)
    monkeypatch.setenv("REQUIRE_LOGIN", "1")
    monkeypatch.delenv("SEC_AUTO", raising=False)
    monkeypatch.setitem(members._ready, "ok", False)
    _clean()
    yield monkeypatch
    _clean()


def _clean():
    A._RATE.clear()
    protect.clear_cache()
    for d in (protect._rate, protect._heavy_rate, protect._denies, protect._banned, E._src, E._hours, E._events):
        d.clear()
    E._day.update(d="", n=0)
    E._sweep["at"] = 0.0
    with E._conn() as c:
        c.execute("DELETE FROM sec_event")
        c.execute("DELETE FROM sec_hourly")
    store.set_meta(E.META_LEARN, None)
    store.set_meta(W.META, None)


def _ip(n):
    return {"environ_overrides": {"REMOTE_ADDR": f"198.51.100.{n}"}}


def _login(c, sub, email):
    members.upsert_member(sub, email, "測試者")
    c.set_cookie(members.COOKIE, members.sign({"sub": sub, "exp": int(time.time()) + 3600}))
    return c


def _owner(c):
    return _login(c, "boss-secauto", "boss@example.com")


# ───────── 記什麼、不記什麼 ─────────

def test_anonymous_probe_is_recorded_as_code_only(env):
    c = A.app.test_client()
    for p in ("/.env", "/wp-login.php", "/.git/config", "/a.php"):
        c.get(p + "?token=abc", headers={"User-Agent": "scanner-x"}, **_ip(7))
    E.flush()
    ev = E.events(0, time.time() + 9)
    assert len(ev) == 1 and ev[0]["lv"] == "high" and ev[0]["points"] == 20 and ev[0]["keys"] == ["R1"]
    with E._conn() as db:
        raw = json.dumps([dict(r) for t in ("sec_event", "sec_hourly") for r in db.execute(f"SELECT * FROM {t}").fetchall()], ensure_ascii=False)
    for s in ("198.51.100", "token", "scanner-x", ".env"):
        assert s not in raw


def test_members_and_owner_are_never_recorded(env):
    for c in (_login(A.app.test_client(), "m-secauto", "m-secauto@example.com"), _owner(A.app.test_client())):
        for i in range(12):
            c.get(f"/api/none-{i}", **_ip(8))
        c.get("/.env", **_ip(8))
        c.get("/api/me", **_ip(8))
    assert E._src == {} and E._hours == {}


def test_expired_login_is_not_a_bad_signature(env):
    c = A.app.test_client()
    c.set_cookie(members.COOKIE, members.sign({"sub": "x", "exp": int(time.time()) - 5}))
    c.get("/api/me", **_ip(9))
    assert E._src == {}
    c.set_cookie(members.COOKIE, "aaa.bbb")
    c.get("/api/me", **_ip(9))
    assert [r for _, r in E._src[E._key("198.51.100.9")]["h"]] == ["R4"]


def test_each_rule_is_counted(env):
    c, ip = A.app.test_client(), "198.51.100.10"
    c.get("/api/none", **_ip(10))
    for _ in range(3):
        c.get("/api/admin/security", **_ip(10))
    c.get("/api/health", **_ip(10))
    c.post("/api/my/watchlist", json={}, **_ip(10))
    assert [r for _, r in E._src[E._key(ip)]["h"]] == ["R2", "R3", "R3", "R5"], "同一個站主端點只算一次"


def test_failed_login_without_identity_counts_and_member_failure_does_not(env):
    with A.app.test_request_context("/auth/google/callback", environ_overrides={"REMOTE_ADDR": "198.51.100.11"}):
        members.record_login("", "", False, "state_or_error")
        members.record_login("", "", False, "no_consent")
        members.record_login("some-sub", "a@example.com", False, "disabled")
        members.record_login("some-sub", "a@example.com", True, "ok")
    assert [r for _, r in E._src[E._key("198.51.100.11")]["h"]] == ["R8"]


def test_selftest_requests_are_not_recorded(env):
    import security_selftest
    security_selftest.headers()
    assert E._hours == {}


# ───────── 只觀察 ─────────

def _codes(env, n):
    protect.clear_cache()
    for d in (protect._denies, protect._banned, protect._rate):
        d.clear()
    A._RATE.clear()
    c = A.app.test_client()
    return [c.get(u, **_ip(n)).status_code for _ in range(12) for u in ("/.env", "/api/none", "/api/admin/security", "/api/me")]


def test_observation_never_changes_a_response(env):
    on = _codes(env, 20), len(protect._denies), len(protect._banned)
    env.setenv("SEC_AUTO", "off")
    n = len(E._src)
    off = _codes(env, 21), len(protect._denies), len(protect._banned)
    assert on == off and len(E._src) == n, "開或關，回應與既有封鎖計數完全相同；關閉時不記"
    env.setenv("SEC_AUTO", "on")
    assert _codes(env, 22) == on[0], "沒有「執行」模式：填 on 也只觀察"


def test_error_inside_never_breaks_the_site(env):
    env.setattr(E, "_classify", lambda s: 1 / 0)
    assert A.app.test_client().get("/healthz").status_code == 200


def test_source_memory_is_bounded(env):
    env.setattr(E, "SRC_MAX", 50)
    for i in range(200):
        E._add(f"ip{i}", ["R2"], None, NOW)
    assert len(E._src) == 50
    E._add("late", ["R2"], None, NOW + R.WINDOW + 1)
    assert len(E._src) == 1


def test_event_rows_per_day_are_capped(env):
    env.setattr(E, "DAY_ROWS", 3)
    for i in range(6):
        E._add(f"ip{i}", ["R1"] * 4, None, NOW)
    assert len(E._events) == 3 and E._hours[E._hour(NOW)]["over"] == 3


def test_raw_address_is_never_kept_in_memory(env):
    c = A.app.test_client()
    c.get("/api/me", **_ip(31))
    for _ in range(5):
        c.get("/.env", **_ip(31))
    assert E._hours and E._src and E._events
    assert "198.51.100.31" not in repr((E._src, E._hours, E._events))


def test_full_source_table_is_swept_at_most_every_30_seconds(env):
    env.setattr(E, "SRC_MAX", 20)
    n = []
    real = E._drop_old
    env.setattr(E, "_drop_old", lambda now: n.append(now) or real(now))
    for i in range(220):
        E._add(f"ip{i}", ["R2"], None, NOW)
    assert len(n) == 1 and len(E._src) == 20 and E._hours[E._hour(NOW)]["over"] == 200, "略過的有累計"
    E._add("x", ["R2"], None, NOW + E.SWEEP)
    assert len(n) == 2


def test_event_queue_is_bounded_when_database_is_down(env):
    env.setattr(E, "EV_MAX", 5)
    for d in range(4):
        for i in range(3):
            E._add(f"ip{d}-{i}", ["R1"] * 4, None, NOW + d * 86400)
    assert len(E._events) == 5
    E._add("ip0-0", ["R1"] * 4, None, NOW + 60)
    assert len(E._events) == 5 and E._hours[E._hour(NOW + 3 * 86400)]["over"] == 3


def test_high_event_marks_every_hour_it_lasts(env):
    t = NOW - NOW % 3600 + 3540
    E._add("a", ["R1"] * 4, None, t)
    E._add("a", ["R1"], None, t + 60)
    E._add("a", ["R1"], None, t + 120)
    assert [E._hours[E._hour(x)]["hi"] for x in (t, t + 120)] == [1, 1]


# ───────── 保存、清理、誤報 ─────────

def test_two_flushes_never_overlap_and_requests_are_not_blocked(env):
    """第一個 flush 卡在資料庫時：第二個要等它做完才取快照；請求照常記數。"""
    gate, inside, real, first = threading.Event(), threading.Event(), E._conn, []

    def slow():
        if not first:
            first.append(1)
            inside.set()
            gate.wait(5)
        return real()
    E._count("a", 404, NOW)
    env.setattr(E, "_conn", slow)
    a = threading.Thread(target=E.flush, args=(NOW,))
    a.start()
    assert inside.wait(5) and E._lock.acquire(timeout=1), "寫資料庫時不可佔住請求用的鎖"
    E._lock.release()
    E._count("a", 404, NOW)
    b = threading.Thread(target=E.flush, args=(NOW,))
    b.start()
    b.join(0.3)
    waited = b.is_alive()
    gate.set()
    a.join(5)
    b.join(5)
    assert waited and E._rows(NOW - 3600, NOW + 3600)[E._hour(NOW)]["n"] == 2


def test_late_request_after_the_hour_does_not_overwrite_the_saved_hour(env):
    t = NOW - NOW % 3600
    for _ in range(9):
        E._count("a", 200, t - 1)
    E.flush(t + 1)
    E._count("a", 200, t - 1)
    E.flush(t + 700)
    assert E._rows(t - 3600, t)[E._hour(t - 1)]["n"] == 10


def test_steady_heavy_source_is_not_flagged(env):
    env.setattr(E, "_trading", lambda now: 1)
    row = json.dumps({"n": 2000, "nc": 600, "bad": 0, "src": 1, "hi": 0, "over": 0, "td": 1})
    with E._conn() as c:
        for i in [0] + list(range(2, 14)):
            c.execute("INSERT INTO sec_hourly (hour, proc, data) VALUES (?, ?, ?)", (E._hour(NOW - i * 86400), "p", row))
    E.learn(NOW)
    r = E.usual(NOW + 3600)["rows"][0]
    assert not r["over"] and (r["now"], r["all"], r["usual"]) == (600, 2000, 600), "每小時都一樣就不該提醒"



def test_flush_failure_keeps_data_and_repeat_flush_does_not_double(env):
    E._count("a", 404, NOW)
    E._add("a", ["R1"] * 4, None, NOW)
    env.setattr(E, "_conn", lambda: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        E.flush(NOW)
    assert E._events and E._hours
    env.undo()
    E.flush(NOW)
    E.flush(NOW)
    assert E._rows(NOW - 3600, NOW + 3600)[E._hour(NOW)]["n"] == 1 and E.counts(0, NOW + 1) == {"notice": 0, "high": 1, "fp": 0}


def test_retention(env):
    E._add("a", ["R1"] * 4, None, NOW)
    E._count("a", 404, NOW)
    E.flush(NOW)
    E.purge(NOW + 29 * 86400)
    assert E.events(0, NOW + 1)[0]["src"]
    E.purge(NOW + 31 * 86400)
    assert E.events(0, NOW + 1)[0]["src"] == ""
    E.purge(NOW + 91 * 86400)
    assert E._rows(NOW - 3600, NOW + 3600) == {}
    E.purge(NOW + 181 * 86400)
    assert E.events(0, NOW + 1) == []


def test_source_code_changes_every_month(env):
    assert E._code("198.51.100.1", NOW) == E._code("198.51.100.1", NOW + 60) != E._code("198.51.100.1", NOW + 32 * 86400)


def test_false_positive_is_recorded_and_only_suggests(env):
    before = R.rules_hash()
    for i in range(3):
        E._add(f"ip{i}", ["R1"] * 4, None, NOW)
    E.flush(NOW)
    ids = [x["id"] for x in E.events(0, NOW + 1)]
    assert all(E.mark_fp(i, NOW) for i in ids) and not E.mark_fp(ids[0], NOW) and not E.mark_fp("nope", NOW)
    assert E.advice(NOW) and "建議檢討" in E.advice(NOW)[0]
    assert R.rules_hash() == before and E.counts(0, NOW + 1)["fp"] == 3


# ───────── 平常值 ─────────

def _hour_row(t, n, hi=0):
    with E._conn() as c:
        c.execute("INSERT INTO sec_hourly (hour, proc, data) VALUES (?, ?, ?)",
                  (E._hour(t), "p", json.dumps({"n": n, "nc": n, "bad": 0, "src": 1, "hi": hi, "over": 0, "td": 1})))


def test_needs_ten_samples_then_learns(env):
    for i in range(2, 11):
        _hour_row(NOW - i * 86400, 1000)
    assert E.learn(NOW) == {}
    _hour_row(NOW - 11 * 86400, 1000)
    s = E.learn(NOW)
    assert list(s) == [f"t{E._hour(NOW)[-2:]}"] and s[list(s)[0]]["n"]["thr"] == 1600 and s[list(s)[0]]["n"]["med"] == 1000


def test_flooding_hours_are_not_learned_and_growth_is_limited(env):
    for i in range(2, 14):
        _hour_row(NOW - i * 86400, 1000)
    k = list(E.learn(NOW))[0]
    for i in range(20):
        _hour_row(NOW + i * 86400, 50000, hi=1)
    assert E.learn(NOW + 21 * 86400)[k]["n"]["med"] == 1000, "有「高」事件的小時不拿來學"
    with E._conn() as c:
        c.execute("DELETE FROM sec_hourly")
    for i in range(20):
        _hour_row(NOW + i * 86400, 50000)
    t = [E.learn(NOW + (21 + 7 * w) * 86400)[k]["n"]["thr"] for w in range(10)]
    assert t[0] <= 1600 * 1.2 + 1 and max(t) <= 4800 and t == sorted(t), "一週最多升兩成、最多到第一次的 3 倍"


def test_usual_flags_only_after_learning(env):
    assert E.usual(NOW)["ready"] is False and not any(r["over"] for r in E.usual(NOW)["rows"])
    t = NOW + 3600
    for i in range(2, 14):
        _hour_row(NOW - i * 86400, 100)
    E.learn(NOW)
    _hour_row(NOW, 5000)
    env.setattr(E, "_trading", lambda now: 1)
    r = E.usual(t)["rows"][0]
    assert r["over"] and r["usual"] == 100 and r["limit"] == 600 and r["now"] == 5000


# ───────── 週報 ─────────

def test_weekly_with_no_data_shows_dash_not_zero(env):
    env.setattr(vuln_watch, "summary", lambda now=None: {"ok": False, "ok_at": None, "n": None, "items": [], "miss": 0})
    env.setattr(E, "counts", lambda a, b: 1 / 0)
    w = W.build(NOW)
    t = dict(W.lines(w))
    assert t["套件弱點"] == "—" and t["可疑來源"] == "—" and "7 天沒有紀錄" in t["自我檢查"]
    assert W.headline(w) != "防護正常"


def test_weekly_saved_once_and_eight_kept(env):
    for i in range(10):
        assert W.run(NOW + i * 7 * 86400)
    a, b = W.run(NOW + 9 * 7 * 86400), W.run(NOW + 9 * 7 * 86400 + 3600)
    assert a["at"] == b["at"] and len(W.recent()) == 8


def _forget_weekly():
    with store._conn() as c:
        c.execute("DELETE FROM notice_log WHERE k LIKE ?", ("alert:sec_weekly:%",))


def test_weekly_not_delivered_is_sent_again(env):
    _forget_weekly()
    sent, ok = [], [False]
    env.setattr(J, "_notify_owner", lambda m, lv="info", private=False: sent.append(m) or ok[0])
    J.job_security_weekly()
    ok[0] = True
    J.job_security_weekly()
    J.job_security_weekly()
    assert len(sent) == 2 and sent[0] == sent[1], "沒送成功就補送同一份，送到後不再送"


def test_weekly_with_warnings_is_not_all_good(env):
    env.setattr(vuln_watch, "summary", lambda now=None: {"ok": True, "ok_at": NOW, "n": 9, "items": [], "miss": 0, "part": []})
    end = W.datetime.fromtimestamp(NOW, W.TPE).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()

    def fill(states):
        for i in range(1, 8):
            store.set_meta(T.PREFIX + T._day(end - i * 86400 + 3600), {"items": [{"k": k, "s": v} for k, v in states.items()], "bad": [],
                                                                      "warn": [k for k, v in states.items() if v == "warn"]})
    try:
        fill({"freeze": "ok"})
        assert W.headline(W.build(NOW)) == "防護正常"
        fill({"freeze": "warn"})
        w = W.build(NOW)
        assert w["check"]["good"] == 0 and W.headline(w) != "防護正常" and "要留意：帳號凍結" in w["todo"][0]
        fill({"freeze": "unk"})
        w = W.build(NOW)
        assert W.headline(w) != "防護正常" and "無法確認：帳號凍結" in dict(W.lines(w))["自我檢查"]
    finally:
        for i in range(1, 8):
            store.set_meta(T.PREFIX + T._day(end - i * 86400 + 3600), None)


def test_weekly_job_goes_to_owner_only(env):
    _forget_weekly()
    sent = []
    env.setattr(J, "_notify_owner", lambda m, lv="info", private=False: sent.append((m, private)) or True)
    J.job_security_weekly()
    J.job_security_weekly()
    assert len(sent) == 1 and sent[0][1] is True and "資安週報" in sent[0][0]


# ───────── 面板與端點 ─────────

def test_endpoints_are_owner_only(env):
    for who in (A.app.test_client(), _login(A.app.test_client(), "m-secauto2", "m-secauto2@example.com")):
        assert who.get("/api/admin/security/headers").status_code in (401, 403)
        assert who.post("/api/admin/security/learn", json={"action": "check"}, headers=H).status_code in (401, 403)


def test_headers_page_shows_names_and_masked_address_only(env):
    r = _owner(A.app.test_client()).get("/api/admin/security/headers", headers={
        "X-Forwarded-For": "203.0.113.9, 2001:db8:1:2::3, junk", "X-Secret-Thing": "s3cr3t-value"})
    j, t = r.get_json(), r.get_data(as_text=True)
    assert r.status_code == 200 and r.headers["Cache-Control"] == "no-store"
    assert j["hops"] == ["203.0.x.x", "2001:0db8:…", "（無法辨識）"] and "X-Secret-Thing" in j["names"]
    assert "s3cr3t-value" not in t and "203.0.113" not in t and members.COOKIE not in t


def test_learn_actions(env):
    c = _owner(A.app.test_client())
    E._add("a", ["R1"] * 4, None, time.time())
    E.flush()
    i = E.events(0, time.time() + 9)[0]["id"]
    u = "/api/admin/security/learn"
    assert c.post(u, json={"action": "fp", "target": i}, headers=H).get_json()["ok"]
    assert c.post(u, json={"action": "fp", "target": i}, headers=H).status_code == 404
    assert c.post(u, json={"action": "zz"}, headers=H).status_code == 400
    assert c.post(u, json={"action": "fp", "target": i}).status_code == 403
    env.setattr(A, "job_security_check", lambda why: {"items": [{"s": "ok"}, {"s": "warn"}, {"s": "unk"}, {"s": "unk"}]})
    assert c.post(u, json={"action": "check"}, headers=H).get_json()["msg"] == "檢查完成，1 項要留意、2 項無法確認"


def test_panel_block_and_leak_guard(env):
    E._add("198.51.100.77", ["R1"] * 4, None, time.time())
    d = security_center.snapshot()
    L = d["learn"]
    assert set(L) == {"check", "vuln", "watch", "weekly"} and L["watch"]["today"]["high"] >= 1
    s = json.dumps(L, ensure_ascii=False)
    assert "198.51.100" not in s and protect._redact(L) == L
    env.setattr(E, "panel", lambda now=None: 1 / 0)
    assert security_center.snapshot()["learn"]["watch"] is None


def test_members_never_get_the_panel_html(env):
    mine = _owner(A.app.test_client()).get("/").get_data(as_text=True)
    other = _login(A.app.test_client(), "m-secauto3", "m-secauto3@example.com").get("/").get_data(as_text=True)
    guest = A.app.test_client().get("/").get_data(as_text=True)
    assert 'id="sec-lr"' in mine and "資安自我檢查與學習" in mine
    for page in (other, guest):
        assert 'id="sec-lr"' not in page and "資安自我檢查與學習" not in page and ".sec-dt" not in page
