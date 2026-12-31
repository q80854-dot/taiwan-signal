"""2026-12-31 防護定義、自動阻擋、防護版本面板。只用合成身分與測試用位址，不連外。"""
import json
import time

import pytest

import app as A
import login_watch
import members
import protect
import scheduled_jobs as J
import security_block as B
import security_center as C
import security_defs as D
import security_events as E
import security_rules as R
import security_selftest as T
from state_store import store

H = {"X-TS": "1", "Origin": "http://localhost"}
NOW = 1_900_000_000          # 2030-03-18（台北）
DAY = 86400
ACT = "/api/admin/security/act"


def _clean():
    A._RATE.clear()
    protect.clear_cache()
    for d in (protect._rate, protect._heavy_rate, protect._denies, protect._banned, E._src, E._hours, E._events, D._seen, D._rows, B._b):
        d.clear()
    E._day.update(d="", n=0)
    B._st.update(mode="observe", nets=set())
    D._mem.update(ver="", items={})
    with D._conn() as c:
        c.execute("DELETE FROM sec_path")
    with E._conn() as c:
        c.execute("DELETE FROM sec_event")
        c.execute("DELETE FROM sec_hourly")
    for k in (D.META, B.META):
        store.set_meta(k, None)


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
    monkeypatch.undo()
    _clean()


def test_fixed_ban_does_not_lock_the_owner_out(env):
    """同一個網路被暫時封鎖時：站主（有效登入，或近期登入用過的網路）照常使用；會員與沒登入的照舊擋下。"""
    ip = "198.51.77.7"
    def go(sub=None, tok=None):
        c = A.app.test_client()
        if sub or tok:
            c.set_cookie(members.COOKIE, tok or members.sign({"sub": sub, "exp": int(time.time()) + 3600}))
        return c.get("/api/me", environ_overrides={"REMOTE_ADDR": ip}).status_code
    members.upsert_member("ban-boss", "boss@example.com", "站主")
    members.upsert_member("ban-user", "user@example.com", "測試會員")
    protect._banned[ip] = time.time() + 300
    assert go() == 429 and go("ban-user") == 429 and go(tok="x.y") == 429
    assert go("ban-boss") == 200 and ip in protect._banned          # 站主可用，但封鎖沒有被解除
    B._st["nets"] = {login_watch._h("net:" + login_watch.net_of(ip))}
    assert go() == 200                                                # 站主的網路：可以重新登入
    B._st["nets"] = None
    assert go() == 429


def _ip(n):
    return {"environ_overrides": {"REMOTE_ADDR": n if isinstance(n, str) else f"198.51.{n}.7"}}


def _login(c, sub, email):
    members.upsert_member(sub, email, "測試者")
    c.set_cookie(members.COOKIE, members.sign({"sub": sub, "exp": int(time.time()) + 3600}))
    return c


def _owner():
    return _login(A.app.test_client(), "boss-secdefs", "boss@example.com")


def _seen(path, nets, days, probe=True):
    """nets 個不同網路、連續 days 天都開過 path（同時開過內建定義的網址）。"""
    for d in range(days):
        for n in range(nets):
            D.saw(f"{n}-{d}", f"203.0.{n}.5", path, probe, NOW - d * DAY)
    D.flush(NOW)


def _teach(*paths, now=NOW):
    """直接放進目前版本。"""
    st = D._read()
    D._put(st, {**(st["vers"][0]["items"] if st["vers"] else {}), **{p: D._day(now) for p in paths}}, "auto", now)
    D._save(st)


# ───────── 內建定義 ─────────

def test_base_never_matches_this_site_and_rules_hash_is_untouched(env):
    assert D.conflicts({}) == [] and R.rules_hash() == R.EXPECTED_HASH == "161931316341"
    assert D.base("/.aws/config") and D.base("/x/phpinfo") and D.base("/old/site.bak")
    for p in ("/", "/api/state", "/trading", "/static/app.js", "/auth/google", "/solrx", "/api/my/watchlist"):
        assert not D.match(p), p


@pytest.mark.parametrize("p", ["/api/old-endpoint", "/auth/other", "/static/x", "/fonts/a", "/login", "/index", "/favicon.png", "/feed", "/x.js",
                               "/foo/2330", "/u/a@b", "/中文", "/" + "a" * 40, "/" + "a/" * 9, "/trading/x", "/op/abc", "/.env", "/.aws/x", "/", "/ab"])
def test_paths_that_are_never_learned(env, p):
    assert D.clean(p) == ""


def test_path_is_normalised(env):
    assert D.clean("//Foo-Bar//Setup/") == "/foo-bar/setup"


# ───────── 學習條件 ─────────

def test_learns_only_after_three_networks_and_two_days(env):
    _seen("/zz-two-nets/setup", 2, 3)
    _seen("/zz-one-day/setup", 5, 1)
    _seen("/zz-ok/setup", 3, 2)
    r = D.update(NOW)
    assert r["n"] == 1 and D.match("/zz-ok/setup") and D.match("/ZZ-ok//setup/")
    assert not D.match("/zz-two-nets/setup") and not D.match("/zz-one-day/setup")


def test_same_network_counts_once(env):
    for d in range(3):
        for i in range(9):
            D.saw(f"{i}{d}", f"203.0.113.{i}", "/zz-same/net", True, NOW - d * DAY)
    assert D.update(NOW)["n"] == 0


def test_mistyped_address_without_any_probe_is_never_kept(env):
    _seen("/zz-typo/page", 9, 5, probe=False)
    assert D._rows == {} and D.update(NOW)["n"] == 0
    with D._conn() as c:
        assert c.execute("SELECT COUNT(*) AS n FROM sec_path").fetchone()["n"] == 0


def test_probe_after_the_unknown_path_still_counts(env):
    D.saw("a", "203.0.1.5", "/zz-before/x", False, NOW)
    assert not D._rows
    D.saw("a", "203.0.1.5", "/.env", True, NOW + 5)
    assert [k[0] for k in D._rows] == ["/zz-before/x"]


def test_requests_feed_learning_but_logged_in_people_do_not(env):
    for c in (_owner(), _login(A.app.test_client(), "m-secdefs", "m-secdefs@example.com")):
        c.get("/.env", **_ip(5))
        c.get("/zz-member/x?token=abc", **_ip(5))
    assert D._seen == {} and D._rows == {}
    c = A.app.test_client()
    c.get("/zz-guest/x?token=abc", headers={"User-Agent": "scanner-x"}, **_ip(6))
    c.get("/.env", **_ip(6))
    c.get("/api/state", **_ip(6))
    assert [k[0] for k in D._rows] == ["/zz-guest/x"]
    D.flush()
    with D._conn() as db:
        raw = json.dumps([dict(r) for r in db.execute("SELECT * FROM sec_path").fetchall()])
    assert "198.51" not in raw + repr((D._seen, D._rows)) and "token" not in raw and "scanner" not in raw


def test_memory_and_daily_rows_are_bounded(env):
    env.setattr(D, "SRC_MAX", 5)
    env.setattr(D, "DAY_ROWS", 7)
    for i in range(50):
        D.saw(f"k{i}", f"203.0.{i}.5", f"/zz-many/p{i % 10}", True, NOW)
    assert len(D._seen) == 5
    for i in range(50):
        D.saw("k0", "203.0.0.5", f"/zz-more/{'x' * (i % 30 + 1)}", True, NOW)
    assert len(D._rows) <= 7 and len(D._seen["k0"]["paths"]) <= D.PER_SRC
    D.flush(NOW)
    D.saw("k1", "203.0.1.5", "/zz-late/x", True, NOW)
    D.flush(NOW)
    with D._conn() as c:
        assert c.execute("SELECT COUNT(*) AS n FROM sec_path").fetchone()["n"] <= 7
    D.flush(NOW + D.R.WINDOW + 1)
    assert D._seen == {}


def test_at_most_200_and_dropped_after_90_days(env):
    _teach(*[f"/zz-{chr(97 + i // 26)}{chr(97 + i % 26)}/x" for i in range(230)])
    assert D.update(NOW)["n"] == 200
    assert D.update(NOW + 89 * DAY)["n"] == 200
    D.saw("a", "203.0.1.5", "/zz-aa/x" if D.learned("/zz-aa/x") else next(iter(D._mem["items"])), False, NOW + 89 * DAY)
    assert D.update(NOW + 91 * DAY)["n"] == 1, "又出現過的留下，其餘移除"


def test_learning_rows_expire(env):
    _seen("/zz-old/x", 2, 1)
    E.purge(NOW + 31 * DAY)
    with D._conn() as c:
        assert c.execute("SELECT COUNT(*) AS n FROM sec_path").fetchone()["n"] == 0


# ───────── 自我檢查、版本、回復、停用 ─────────

def test_update_is_refused_when_it_would_hit_the_site(env):
    _teach("/zz-keep/x")
    ver = D._mem["ver"]
    env.setattr(D, "learnable", lambda p: True)
    with D._conn() as c:
        for i in range(3):
            for d in range(2):
                c.execute("INSERT INTO sec_path (path, src, day) VALUES (?, ?, ?)", ("/trading", f"s{i}", D._day(NOW - d * DAY)))
    r = D.update(NOW)
    assert r["refused"] and not r["new"] and r["ver"] == ver and not D.match("/trading") and D.match("/zz-keep/x")
    s = C._shield(NOW, {"vuln": None, "check": None})
    assert next(x for x in s["rows"] if x["k"] == "defs")["lv"] == "todo"


def test_new_route_removes_the_learned_item(env):
    _teach("/zz-future/page", "/zz-keep/x")
    env.setattr(D, "_is_route", lambda p: p == "/zz-future/page")
    r = D.update(NOW)
    assert not r["refused"] and list(D._mem["items"]) == ["/zz-keep/x"]


def test_version_changes_only_with_content_and_ten_are_kept(env):
    a = D.update(NOW)
    b = D.update(NOW + DAY)
    assert a["new"] and not b["new"] and a["ver"] == b["ver"] and D.status()["checked"] == NOW + DAY
    for i in range(14):
        _teach(f"/zz-v{chr(97 + i)}/x", now=NOW + i * DAY)
    s = D.status()
    assert s["vers"] == 10 and s["ver"].startswith(D._day(NOW + 13 * DAY) + "-") and s["got"]["some"] == ["/zz-vn/x"]


def test_rollback_and_not_learned_again(env):
    _teach("/zz-one/x")
    v1 = D._mem["ver"]
    _teach("/zz-ok/setup")
    r = D.rollback(NOW)
    assert r["ok"] and D._mem["ver"] == v1 and not D.match("/zz-ok/setup") and D.match("/zz-one/x")
    _seen("/zz-ok/setup", 5, 3)
    D.update(NOW)
    assert not D.match("/zz-ok/setup"), "被拿掉的不會自己學回來"
    assert D.rollback(NOW) == {"ok": False, "msg": "沒有更早、內容不同的版本可以回復"} and D.match("/zz-one/x")


def test_false_positive_disables_only_the_learned_item(env):
    _teach("/zz-bad/x", "/zz-fine/x")
    c = A.app.test_client()
    c.get("/zz-bad/x", **_ip(9))
    for p in ("/.env", "/.git/config", "/a.php", "/.aws/x"):
        c.get(p, **_ip(9))
    assert B.active() == 1
    E.flush()
    ev = E.events(0, time.time() + 9)[0]
    assert ev["keys"] == ["R1"] and E.mark_fp(ev["id"]) and not E.mark_fp(ev["id"])
    assert not D.match("/zz-bad/x") and D.match("/zz-fine/x") and D.base("/.aws/x") and B.active() == 0
    _seen("/zz-bad/x", 5, 3)
    D.update(NOW)
    assert not D.match("/zz-bad/x")
    assert not D.rollback(NOW)["ok"], "回上一版也不會把停用的帶回來"


def test_reloading_one_mistyped_page_never_reaches_a_level(env):
    _teach("/zz-page/x")
    c = A.app.test_client()
    for _ in range(30):
        c.get("/zz-page/x", **_ip(10))
    assert E._events == {} and len(E._src[E._key("198.51.10.7")]["h"]) == 1


def test_database_down_uses_builtin_and_site_still_works(env):
    env.setattr(D, "_store", lambda: 1 / 0)
    env.setattr(D, "_conn", lambda: 1 / 0)
    assert D.load() is False and D.match("/.aws/x")
    c = A.app.test_client()
    assert c.get("/.env", **_ip(11)).status_code == 404 and c.get("/zz-x/y", **_ip(11)).status_code == 404 and c.get("/healthz").status_code == 200
    with pytest.raises(ZeroDivisionError):
        D.update(NOW)
    s = C._shield(NOW, {"vuln": None, "check": None})
    assert s["lv"] == "unk" and s["defs"] is None


def test_unreadable_store_never_overwrites_versions(env):
    _teach("/zz-keep/x")
    env.setattr(type(store), "read_meta", lambda self, k: ("error", None))
    for f in (lambda: D.update(NOW), lambda: D.rollback(NOW), lambda: D.disable(["x"])):
        with pytest.raises(RuntimeError):
            f()
    assert D.load() is False and D.match("/zz-keep/x")


def test_daily_job_updates_once_and_retries_after_failure(env):
    def forget():
        store.claim_notice("x", 1)
        with store._conn() as c:
            c.execute("DELETE FROM notice_log WHERE k LIKE ?", ("sec_defs:%",))
    forget()
    n = []
    env.setattr(J, "_job_failed_repeat", lambda *a, **k: n.append("fail"))
    env.setattr(D, "update", lambda: n.append("x") or 1 / 0)
    J.job_security_learn()
    env.setattr(D, "update", lambda: n.append("ok"))
    J.job_security_learn()
    J.job_security_learn()
    forget()
    assert n == ["x", "fail", "ok"]


# ───────── 自動阻擋 ─────────

PROBES = ("/.env", "/.git/config", "/a.php", "/wp-login.php")
OPEN = ("/", "/healthz", "/health", "/auth/google", "/api/me", "/trading", "/privacy", "/terms", "/api/public/heartbeat", "/robots.txt",
        "/manifest.webmanifest", "/sw.js")


def _scan(n):
    c = A.app.test_client()
    for p in PROBES:
        c.get(p, **_ip(n))
    return c


def _codes(n):
    for d in (protect._denies, protect._banned, protect._rate, A._RATE):
        d.clear()
    protect.clear_cache()
    c = _scan(n)
    r = [c.get(p, **_ip(n)) for p in PROBES + ("/api/state", "/api/none", "/zz/none") + OPEN]
    return [(x.status_code, x.headers.get("Retry-After")) for x in r]


def test_observe_mode_responses_are_identical_but_counted(env):
    real = B.check
    env.setattr(B, "check", lambda now=None: 0)
    want = _codes(20)
    env.setattr(B, "check", real)
    assert _codes(21) == want and B.active() >= 1 and protect.STATS["auto_block"] == 0
    h = E._hours[E._hour(time.time())]
    assert h["wb"] == 7 and h["wl"] == 0, "會被擋的次數有記下來（四個探測、兩個資料端點、一個不存在的網址）"


def test_block_mode_stops_only_anonymous_high_sources(env):
    assert B.set_mode("block")
    c = _scan(30)
    for p in ("/api/state", "/.env", "/zz/none"):
        r = c.get(p, **_ip(30))
        assert r.status_code == 429 and 0 < int(r.headers["Retry-After"]) <= 900 and "15 分鐘後自動恢復" in (r.get_json() or {}).get("error", r.get_data(as_text=True))
        assert r.headers["X-Content-Type-Options"] == "nosniff"
    base = A.app.test_client()
    for p in OPEN:
        assert c.get(p, **_ip(30)).status_code == base.get(p, **_ip(31)).status_code != 429, p
    assert A.app.test_client().get("/api/state", **_ip(32)).status_code == 401, "別的來源不受影響"
    for who in (_owner(), _login(A.app.test_client(), "m-secdefs2", "m-secdefs2@example.com")):
        assert who.get("/api/my/watchlist", **_ip(30)).status_code == 200 and who.get("/zz/none", **_ip(30)).status_code == 404


def test_notice_level_is_not_blocked(env):
    B.set_mode("block")
    c = A.app.test_client()
    for p in PROBES[:3]:
        c.get(p, **_ip(33))
    assert next(iter(E._events.values()))["lv"] == "notice" and c.get("/api/state", **_ip(33)).status_code == 401


def test_block_expires_and_blocked_requests_do_not_extend_it(env):
    B.set_mode("block")
    c, k = _scan(34), E._key("198.51.34.7")
    until, hits = B._b[k]["until"], len(E._src[k]["h"])
    for _ in range(5):
        assert c.get("/.env", **_ip(34)).status_code == 429
    assert B._b[k]["until"] == until and len(E._src[k]["h"]) == hits
    B._b[k]["until"] = time.time() - 1
    assert c.get("/api/state", **_ip(34)).status_code == 401 and k not in B._b


def test_owner_networks_are_never_listed(env):
    key = login_watch._prof_key("owner")
    old = store.get_meta(key, None)
    try:
        h = lambda ip: login_watch._h("net:" + login_watch.net_of(ip))
        store.set_meta(key, {"nets": {h("198.51.40.7"): {"last": time.time() - 5 * DAY}, h("198.51.41.7"): {"last": time.time() - 31 * DAY}}})
        assert B.set_mode("block") and B.load()
        assert _scan(40).get("/api/state", **_ip(40)).status_code == 401
        assert _scan(41).get("/api/state", **_ip(41)).status_code == 429, "超過 30 天的不算"
    finally:
        store.set_meta(key, old)


def test_unknown_owner_networks_means_no_blocking(env):
    B.set_mode("block")
    B._st["nets"] = None
    assert _scan(42).get("/api/state", **_ip(42)).status_code == 401 and B._b == {}


def test_list_is_bounded_and_cleared(env):
    B.set_mode("block")
    for i in range(300):
        B.add(f"k{i}", f"203.0.{i % 250}.5", "e", NOW)
    assert len(B._b) == B.MAX
    assert B.add("later", "203.0.1.5", "e", NOW + B.SECS + 1) and len(B._b) == 1
    B._b["x"] = {"until": time.time() + 60, "ev": "e"}
    assert B.clear() >= 1 and B._b == {}


def test_login_success_releases_and_is_counted(env):
    B.set_mode("block")
    _scan(43)
    with A.app.test_request_context("/auth/google/callback", environ_overrides={"REMOTE_ADDR": "198.51.43.7"}):
        assert members.record_login("some-sub", "a@example.com", True, "ok")
    assert B._b == {} and E._hours[E._hour(time.time())]["wl"] == 1


def test_kill_switch_and_errors_never_block(env):
    B.set_mode("block")
    c = _scan(44)
    env.setenv("SEC_AUTO", "off")
    assert c.get("/api/state", **_ip(44)).status_code == 401
    env.delenv("SEC_AUTO")
    assert c.get("/api/state", **_ip(44)).status_code == 429
    env.setattr(E, "_who", lambda: 1 / 0)
    assert c.get("/api/state", **_ip(44)).status_code == 401


def test_mode_survives_restart_and_unreadable_keeps_current(env):
    assert B.set_mode("block")
    B._st.update(mode="observe", nets=None)
    assert B.load() and B.on() and B._st["nets"] is not None
    env.setattr(type(store), "read_meta", lambda self, k: ("error", None))
    assert B.load() is False and B.on()
    env.setattr(type(store), "set_meta", lambda self, k, v: False)
    assert B.set_mode("observe") is False and B.on()


def test_preview_says_unknown_until_recorded(env):
    now = time.time()
    p = B.preview(now)
    assert (p["src"], p["since"], p["req"], p["login"]) == (0, None, None, None)
    _scan(45).get("/api/state", **_ip(45))
    E.flush()
    p = B.preview(now + 1)
    assert p["src"] == 1 and p["req"] == 1 and p["login"] == 0 and p["since"]


# ───────── 端點與面板 ─────────

def test_actions_are_owner_only_confirmed_and_audited(env):
    import op_confirm
    import owner_audit
    assert {"auto_block_on", "auto_block_off", "defs_back"} <= C.TWO_STEP
    for c in (A.app.test_client(), _login(A.app.test_client(), "m-secdefs3", "m-secdefs3@example.com")):
        assert c.get("/api/admin/security").status_code in (401, 403)
        for a in ("auto_block_on", "auto_block_off", "defs_back"):
            assert c.post(ACT, json={"action": a}, headers=H).status_code in (401, 403)
    assert not B.on()
    told = []
    env.setattr(op_confirm, "after", lambda label, resp: told.append(label() if callable(label) else label))
    c = _owner()
    assert c.post(ACT, json={"action": "auto_block_on"}, headers=H).get_json()["ok"] and B.on()
    assert c.post(ACT, json={"action": "auto_block_off"}, headers=H).get_json()["ok"] and not B.on()
    assert c.post(ACT, json={"action": "defs_back"}, headers=H).status_code == 503, "沒有更早的版本"
    assert told == ["開啟自動阻擋", "關閉自動阻擋", "防護定義回到上一版"]
    assert {r["action"] for r in owner_audit.recent(3)} == {"security_auto_block_on", "security_auto_block_off", "security_defs_back"}
    assert all(owner_audit.NAMES.get("security_" + a) for a in C.ACTIONS)


def _learn(at, **v):
    vuln = {"ok": True, "ok_at": at, "n": 5, "part": [], "total": 0, "fix": 0, "late": 0, **v}
    return {"vuln": vuln, "check": {"at": at, "items": [{"k": "a", "s": "ok"}]}}


def _lv(s):
    return {r["k"]: r["lv"] for r in s["rows"]}


def test_shield_is_ok_only_when_everything_is_fresh(env):
    D.update(NOW)
    s = C._shield(NOW + 3600, _learn(NOW))
    assert s["lv"] == "ok" and set(_lv(s).values()) == {"ok"}
    s = C._shield(NOW + 49 * 3600, _learn(NOW))
    assert s["lv"] == "todo" and _lv(s) == {"defs": "todo", "vuln": "todo", "pkg": "unk", "check": "todo", "block": "ok"}


def test_shield_never_calls_missing_data_normal(env):
    s = C._shield(NOW, {"vuln": None, "check": None})
    assert s["lv"] == "unk" and _lv(s) == {"defs": "unk", "vuln": "unk", "pkg": "unk", "check": "unk", "block": "ok"}
    D.update(NOW)
    assert _lv(C._shield(NOW, _learn(NOW, total=2, fix=1)))["pkg"] == "todo"
    assert _lv(C._shield(NOW, _learn(NOW, total=2)))["pkg"] == "note"
    assert _lv(C._shield(NOW, _learn(NOW, ok=False)))["vuln"] == "note"
    env.setenv("SEC_AUTO", "off")
    assert _lv(C._shield(NOW, _learn(NOW)))["defs"] == "todo"


def test_snapshot_has_shield_without_addresses(env):
    _scan(46)
    d = C.snapshot()
    s = json.dumps(d["shield"], ensure_ascii=False)
    assert d["shield"]["block"]["mode"] == "observe" and "198.51" not in s and protect._redact(d["shield"]) == d["shield"]


def test_panel_html_is_owner_only(env):
    mine = _owner().get("/").get_data(as_text=True)
    assert 'id="sec-sv"' in mine
    for c in (A.app.test_client(), _login(A.app.test_client(), "m-secdefs4", "m-secdefs4@example.com")):
        page = c.get("/").get_data(as_text=True)
        assert "sec-sv" not in page and "svRender" not in page and "auto_block" not in page


def test_selftest_catches_a_definition_that_hits_the_site(env):
    chk = dict((x[0], x[2]) for x in T.CHECKS)["defs"]
    assert chk()[0] == "ok"
    D._mem["items"] = {"/trading": "x"}
    assert chk()[0] == "fail"
    D._mem["items"] = {}
    env.setattr(B, "open_path", lambda p, real: p != "/")
    assert chk()[0] == "fail"


def test_cost_when_nobody_is_listed(env):
    """名單是空的（平常）：每個請求只多一次函式呼叫。"""
    t = []
    for _ in range(2000):
        a = time.perf_counter()
        B.check()
        t.append(time.perf_counter() - a)
    assert sorted(t)[1000] < 0.00005
