"""2026-12-27 穩定度：外部來源卡住、資料庫斷線或不回應時，網站仍要在幾秒內有明確回應，而且不可放行、不可造假。

全部用替身（SQLite、假連線、socketpair），CI 不需要真的 Postgres，也不連外網。
真 Postgres 的實測（切斷、不回應、變慢、恢復）另外在本機跑，數字記在交付報告。
"""
import os
import socket
import subprocess
import sys
import threading
import time
import uuid

import psycopg2
import psycopg2.extensions
import pytest

import app as A
import company_info
import data_fetcher as df
import db_guard
import market_extras as me
import mem_watch
import members
import protect
import req_budget
import state_store as ss
import stock_universe as su
from tests.test_pg_pool_1203 import _Conn
from tests.test_perf_load_1220 import H, Gate, timed_get

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CAP = 9.0          # 單一請求的回應時間上限（秒）：前端 20 秒、搜尋 8 秒就會放棄；修正前這些情境是 30～60 秒以上


@pytest.fixture(autouse=True)
def _real_limits(monkeypatch):
    monkeypatch.setattr(req_budget, "SCALE", 1.0)
    monkeypatch.setattr(db_guard, "_state", {"until": 0.0, "since": 0.0, "opened": 0, "refused": 0, "cut": 0})
    monkeypatch.setattr(me, "_cache", {"ts": 0.0, "v": None})
    A._RESP_CACHE.clear(); A._VIEW_LAST.clear(); protect._cache.clear()
    yield
    A._RESP_CACHE.clear(); A._VIEW_LAST.clear(); protect._cache.clear()


@pytest.fixture()
def gate():
    for _ in range(200):          # 前面的測試可能還有同名的背景抓取沒結束，會被當成「已經在抓」
        if not req_budget.status()["inflight"]:
            break
        time.sleep(0.05)
    assert me._build_lock.acquire(timeout=60)     # 不經 req_budget 的背景執行緒也可能還拿著名單的鎖，替身就輪不到
    me._build_lock.release()
    me._cache.update(ts=0.0, v=None)              # 那一輪收尾時會寫進快取，清掉再開始
    g = Gate()
    yield g
    g.ev.set()
    for _ in range(200):
        if not req_budget.status()["inflight"]:
            break
        time.sleep(0.05)


def _login(monkeypatch, email="m@example.test"):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "cid.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "secret-for-test")
    members._ready["ok"] = False
    A.app.config["TESTING"] = True
    c = A.app.test_client()
    sub = "st-" + uuid.uuid4().hex[:8]
    members.upsert_member(sub, email, "u")
    c.set_cookie(members.COOKIE, members.sign({"sub": sub, "exp": int(time.time()) + 3600}))
    c.sub = sub
    return c


@pytest.fixture()
def cl(monkeypatch):
    df._cache_set("official_holidays", {"2026-01-01"})
    return _login(monkeypatch)


UNI = [{"code": "2330", "ticker": "2330.TW", "name": "台積電", "market": "TSE", "close": 1000.0, "change": 5.0, "change_pct": 0.5,
        "volume_lots": 100, "sector": "半導體業", "quote_date": "2026-12-24"}]


@pytest.fixture()
def uni(monkeypatch):
    monkeypatch.setattr(su, "build_live_universe", lambda *a, **k: [dict(x) for x in UNI])
    monkeypatch.setattr(su, "build_full_universe", lambda *a, **k: [dict(x) for x in UNI])
    monkeypatch.setattr(su, "watch_codes", lambda *a, **k: set())


# ───────────── 1. 自選股：交易限制名單 ─────────────
def _add(c, code="2330"):
    members.add_item(c.sub, members.DEFAULT_GROUP, code, "台積電", "TSE")


def test_watchlist_flags_source_hang_is_bounded_and_says_pending(cl, uni, gate, monkeypatch):
    monkeypatch.setattr(me, "build_flags", gate.fn)
    monkeypatch.setattr(me, "_load_last_good", lambda *a, **k: None)
    _add(cl)
    dt, r = timed_get(cl, "/api/my/watchlist")
    assert r is not None and r.status_code == 200 and dt < CAP, dt
    j = r.get_json()
    assert j["flags_status"] == {"state": "pending", "date": None}
    row = j["items"][0]
    assert row["flags_pending"] is True and row["price"] == 1000.0       # 報價照常，名單明講還沒讀到
    dt2, r2 = timed_get(cl, "/api/my/watchlist")
    assert dt2 < CAP and gate.calls == 1                                 # 同一份名單同時只抓一次


def test_watchlist_uses_previous_flags_with_their_own_date(cl, uni, gate, monkeypatch):
    prev = {"date": "2026-12-23", "halt": {"2330": {"from": "2026-12-23", "to": None}}, "altered": [], "errors": []}
    monkeypatch.setattr(me, "build_flags", gate.fn)
    monkeypatch.setattr(me, "_load_last_good", lambda *a, **k: prev)
    _add(cl)
    dt, r = timed_get(cl, "/api/my/watchlist")
    j = r.get_json()
    assert dt < CAP and j["flags_status"] == {"state": "stale", "date": "2026-12-23"}
    assert j["items"][0]["flags"] == ["暫停交易"] and "flags_pending" not in j["items"][0]


def test_all_sources_failed_is_not_treated_as_no_restriction(cl, uni, monkeypatch):
    v = {"date": "2026-12-24", "halt": {}, "altered": [], "errors": ["暫停交易: x"], "unavailable": True}
    monkeypatch.setattr(me, "get_flags", lambda force=False: v)
    _add(cl)
    j = cl.get("/api/my/watchlist").get_json()
    assert j["flags_status"]["state"] == "unavailable" and j["items"][0]["flags_pending"] is True


def test_stock_flags_pending_is_a_visible_warning(gate, monkeypatch):
    monkeypatch.setattr(me, "build_flags", gate.fn)
    monkeypatch.setattr(me, "_load_last_good", lambda *a, **k: None)
    monkeypatch.setattr(me, "_WEB_WAIT", 0.2)
    with A.app.test_request_context("/api/x"):
        monkeypatch.setattr(me.get_flags_web, "__defaults__", (0.2,))
        monkeypatch.setattr(company_info, "get_profile", lambda c: None)
        out = me.stock_flags("2330")
    assert out["status"] == "pending" and out["flags"][0]["key"] == "flags_pending"


def test_flags_outside_request_stay_synchronous(monkeypatch):
    seen = []
    monkeypatch.setattr(me, "get_flags", lambda force=False: seen.append(threading.current_thread().name) or {"date": "2026-12-24", "errors": []})
    v, st = me.get_flags_web()
    assert st["state"] == "ok" and seen == [threading.current_thread().name]      # 排程、掃描照舊同步


def test_watchlist_views_bounded(cl, uni, gate, monkeypatch):
    import fundamentals as fu
    monkeypatch.setattr(me, "get_flags", lambda force=False: {"date": "2026-12-24", "errors": []})
    monkeypatch.setattr(fu, "fetch_valuation_map", gate.fn)
    monkeypatch.setattr(df, "fetch_institutional_flow", gate.fn)
    monkeypatch.setattr(df, "_inst_web_nowait", lambda k: ({"2330": {"foreign_net": 7, "trust_net": 1, "total_net": 8}}, {"date": "20261223"}))
    monkeypatch.setattr(df, "fetch_ohlcv", gate.fn)
    fu._cache.pop("valuation_map", None)
    df._cache.pop("ohlcv_2330.TW_daily", None)          # 前面的測試可能留下日 K 快取：這裡要量的是「還沒有快取」的等待
    _add(cl)
    for view, what in (("basic", "本益比等估值"), ("chips", "法人買賣超"), ("cards", "走勢與均線等指標")):
        dt, r = timed_get(cl, "/api/my/watchlist?view=" + view)
        j = r.get_json()
        assert dt < CAP and what in j["pending"], (view, dt, j)
        if view == "basic":
            assert j["items"][0]["pe"] is None                                   # 不補假值
        if view == "chips":
            assert j["items"][0]["inst_foreign"] == 7 and j["items"][0]["inst_date"] == "2026-12-23"   # 沿用上一份，標它自己的日期


def test_watchlist_uses_saved_flows_at_once_and_refreshes_behind(cl, uni, gate, monkeypatch):
    """2027-01-01：半夜快取過期時，已存的官方資料先給，不陪著重抓；已經是該有的那一天就不說還在讀取。"""
    monkeypatch.setattr(me, "get_flags", lambda force=False: {"date": "2026-12-31", "errors": []})
    monkeypatch.setattr(df, "fetch_institutional_flow", gate.fn)
    monkeypatch.setattr(df, "_inst_ask_days", lambda: ["20261231"])
    df._cache.pop("inst_today", None)
    saved = {"2330": {"foreign_net": 7, "trust_net": 1, "total_net": 8}}
    _add(cl)
    for day, waiting in (("20261231", False), ("20261230", True)):
        monkeypatch.setattr(df, "_inst_web_nowait", lambda k, day=day: (saved, {"date": day}))
        dt, r = timed_get(cl, "/api/my/watchlist?view=chips")
        j = r.get_json()
        assert dt < 2.0 and j["items"][0]["inst_foreign"] == 7
        assert j["items"][0]["inst_date"] == f"{day[:4]}-{day[4:6]}-{day[6:]}"
        assert ("法人買賣超" in j["pending"]) is waiting
    assert gate.calls == 1                                # 背景同一份只抓一次
    monkeypatch.setattr(df, "_inst_web_nowait", lambda k: ({}, {"date": None}))
    j = timed_get(cl, "/api/my/watchlist?view=chips")[1].get_json()
    assert j["items"][0]["inst_foreign"] is None and j["items"][0]["inst_date"] is None and "法人買賣超" in j["pending"]


def test_watchlist_flow_date_comes_with_the_data(monkeypatch):
    """剛抓完、另一個請求又改了共用的日期：畫面仍用這份資料自己的日期。"""
    d = {"2330": {"foreign_net": 7}}

    def fetch():
        df._cache["inst_today"] = {"data": d, "ts": time.time()}
        monkeypatch.setitem(df._inst_used, "inst_today", "20270104")
        return d
    df._cache.pop("inst_today", None)
    monkeypatch.setattr(df, "fetch_institutional_flow", fetch)
    monkeypatch.setattr(df, "_inst_info_of", lambda e, k: {"date": "20261231"})
    try:
        out, info = members._watch_inst(time.time(), {})
    finally:
        df._cache.pop("inst_today", None)
    assert out is d and info["date"] == "20261231"


# ───────────── 2. 搜尋 ─────────────
@pytest.fixture()
def no_master(monkeypatch):
    monkeypatch.setattr(su, "_master", {"at": 0.0, "map": None, "loaded": True, "building": False})


def test_search_listing_hang_is_pending_not_not_found(cl, uni, no_master, gate, monkeypatch):
    monkeypatch.setattr(su, "_master_fetch", gate.fn)
    monkeypatch.setattr(su, "_raw_mem_cache", None)
    monkeypatch.setattr(su, "_RAW_LAST_TRY", {})
    monkeypatch.setattr(su, "_get_raw_universe", lambda *a, **k: pytest.fail("等不到名單時不可再下載整份行情"))
    dt, r = timed_get(cl, "/api/screener?q=1199&limit=8")
    assert dt < 4.0 and r.status_code == 503 and r.get_json()["code"] == "load_pending"   # 前端 8 秒放棄
    monkeypatch.setattr(su, "_get_raw_universe", lambda *a, **k: {"stocks": [], "fetch_ok": True})
    dt, r = timed_get(cl, "/api/screener?q=2330&limit=8")
    assert dt < 7.0 and r.status_code == 200 and r.get_json()["items"][0]["code"] == "2330"   # 清單裡有的照常找得到
    assert gate.calls == 1


def test_search_does_not_redownload_after_failed_try(cl, no_master, gate, monkeypatch):
    """12/28：同一個請求剛試過整份行情而失敗，附資料日期時沿用那次的結果，不再等第二輪。"""
    monkeypatch.setattr(su, "screen_universe", lambda f: [])
    monkeypatch.setattr(su, "_master_fetch", gate.fn)
    monkeypatch.setattr(company_info, "find_emerging", lambda q: None)
    monkeypatch.setattr(su, "_raw_mem_cache", None)
    monkeypatch.setattr(su, "_RAW_LAST_TRY", {"done_at": time.time(), "result": {"stocks": [], "fetch_ok": False}})
    monkeypatch.setattr(su, "_get_raw_universe", lambda *a, **k: pytest.fail("不可再下載一次"))
    dt, r = timed_get(cl, "/api/screener?q=1199&limit=8")
    j = r.get_json()
    assert dt < 4.0 and r.status_code == 200 and j["empty_reason"] == "no_universe_data" and j["data_sources"]["fetch_ok"] is False


def test_search_emerging_hang_marks_pending(cl, uni, gate, monkeypatch):
    monkeypatch.setattr(su, "_master", {"at": time.time(), "map": {"1101.TW": dict(UNI[0], code="1101", ticker="1101.TW")},
                                        "loaded": True, "building": False, "qd": "2999-01-01"})
    monkeypatch.setattr(company_info, "_build_emerging_map", gate.fn)
    monkeypatch.setitem(company_info._cache, "emerging", None)
    monkeypatch.setattr(su, "_get_raw_universe", lambda *a, **k: {"stocks": [], "fetch_ok": True})
    dt, r = timed_get(cl, "/api/screener?q=7777&limit=8")
    j = r.get_json()
    assert dt < 7.0 and r.status_code == 200 and j["count"] == 0 and j["emerging_pending"] is True


def test_company_info_uses_previous_copy_and_marks_it(gate, monkeypatch):
    monkeypatch.setitem(company_info._cache, "probe1227", {"at": 0, "data": {"1101": {"name": "x"}}, "retry_at": None})
    with A.app.test_request_context("/api/x"):
        t0 = time.time()
        assert company_info._cached("probe1227", gate.fn) == {"1101": {"name": "x", "stale": True}}
        assert time.time() - t0 < 1.5
    monkeypatch.setitem(company_info._cache, "probe1227b", None)
    assert company_info._cached("probe1227b", lambda: {"a": 1}) == {"a": 1}          # 非網頁：同步


def test_late_joiners_do_not_wait_full_budget(gate):
    with pytest.raises(req_budget.Pending):
        req_budget.run("late1227", gate.fn, 1.2)
    t0 = time.time()
    with pytest.raises(req_budget.Pending):
        req_budget.run("late1227", gate.fn, 1.2)
    assert time.time() - t0 < 1.15 and gate.calls == 1


# ───────────── 3. 所有外部來源同時卡住：四個主要端點都要在期限內回應 ─────────────
def test_every_source_hanging_main_endpoints_bounded(cl, gate, no_master, monkeypatch):
    import requests
    monkeypatch.setattr(requests, "get", gate.fn)
    monkeypatch.setattr(requests, "post", gate.fn)
    monkeypatch.setattr(requests.sessions.Session, "request", lambda self, *a, **k: gate.fn())
    for k in [k for k in list(df._cache) if str(k).startswith(("market_overview", "inst_"))]:
        df._cache.pop(k, None)
    _add(cl)
    urls = ["/api/my/watchlist", "/api/screener?q=1199&limit=8", "/api/market", "/api/state", "/healthz"]
    out = {}
    ts = [threading.Thread(target=lambda u=u: out.__setitem__(u, timed_get(cl, u)), daemon=True) for u in urls]
    [t.start() for t in ts]; [t.join(40) for t in ts]
    for u in urls:
        dt, r = out[u]
        assert r is not None and dt < (1.0 if u == "/healthz" else 12.0), (u, dt)
        assert r.status_code in (200, 503), (u, r.status_code)


# ───────────── 4. 資料庫斷線：503、不放行、恢復後自動回來 ─────────────
def _down(monkeypatch):
    real = ss.StateStore._conn

    def boom(self):
        raise psycopg2.OperationalError("server closed the connection unexpectedly")
    monkeypatch.setattr(ss.StateStore, "_conn", boom)
    members._MCACHE.clear()
    return lambda: monkeypatch.setattr(ss.StateStore, "_conn", real)


def test_db_down_is_503_retryable_and_never_opens(cl, uni, monkeypatch):
    _add(cl)
    assert cl.get("/api/my/watchlist").status_code == 200
    up = _down(monkeypatch)
    for u in ("/api/me", "/api/my/watchlist", "/api/state", "/api/screener?q=2330"):
        r = cl.get(u)
        j = r.get_json()
        assert r.status_code == 503 and j["code"] == "auth_unavailable", (u, r.status_code, j)
        assert r.headers["Retry-After"] and r.headers["Cache-Control"] == "no-store"
        assert "login_required" not in j and "user" not in j and "items" not in j       # 不像被登出，也不給資料
    for u in ("/api/health", "/api/admin/members", "/api/settings"):
        assert cl.get(u).status_code in (401, 403, 503), u                               # 站主端點一樣擋
    assert cl.post("/api/scan/force", headers=H).status_code in (401, 403, 503)
    up()
    assert cl.get("/api/me").get_json()["user"] and cl.get("/api/my/watchlist").status_code == 200


def test_db_down_mid_request_is_503_not_500(cl, uni, monkeypatch):
    """登入已確認（15 秒快取內）、讀自選股時資料庫才斷：原本回 500。"""
    _add(cl)
    assert cl.get("/api/me").get_json()["user"]
    monkeypatch.setattr(members, "groups_of", lambda sub: (_ for _ in ()).throw(psycopg2.OperationalError("gone")))
    r = cl.get("/api/my/watchlist")
    assert r.status_code == 503 and r.get_json()["code"] == "db_unavailable" and r.headers["Retry-After"]


def test_program_error_stays_500(cl, uni, monkeypatch):
    import sqlite3
    monkeypatch.setattr(members, "groups_of", lambda sub: (_ for _ in ()).throw(sqlite3.OperationalError("no such column: x")))
    A.app.config["TESTING"] = True
    assert cl.get("/api/my/watchlist").status_code == 500


def test_healthz_never_touches_db_even_with_login_cookie(cl, monkeypatch):
    calls = []

    def spy(self):
        calls.append(1)
        raise AssertionError("healthz 不可碰資料庫")
    monkeypatch.setattr(ss.StateStore, "_conn", spy)
    members._MCACHE.clear()
    t0 = time.time()
    assert cl.get("/healthz").get_json()["ok"] is True
    assert not calls and time.time() - t0 < 1.0


# ───────────── 5. 連線池：網頁請求的上限、斷路、重取、寫入不重送 ─────────────
@pytest.fixture()
def pg(monkeypatch):
    monkeypatch.setattr(ss, "USE_PG", True)
    monkeypatch.setattr(ss, "psycopg2", psycopg2, raising=False)
    made = []

    def _new():
        c = _Conn()
        made.append(c)
        return c
    monkeypatch.setattr(ss, "_new_pg_conn", _new)
    monkeypatch.setattr(ss, "PG_POOL_MAX", 10)
    monkeypatch.setattr(ss, "_open_n", 0)
    ss._idle.clear()
    yield ss.StateStore.__new__(ss.StateStore), made
    ss._idle.clear()


@pytest.fixture()
def web():
    tok = req_budget._WEB.set(True)
    yield
    req_budget._WEB.reset(tok)


def _q(store, sql="SELECT 1 AS n"):
    with store._conn() as c:
        c.execute(sql)


def test_fresh_connection_skips_ping_old_one_does_not(pg, monkeypatch):
    store, made = pg
    monkeypatch.setattr(db_guard, "quiet", lambda c: True)
    _q(store, "SELECT a"); _q(store, "SELECT b")
    assert made[0].sql == ["SELECT a", "SELECT b"]                     # 剛用過：不多問一次
    ss._idle[0] = (made[0], time.time() - 60)
    _q(store, "SELECT c")
    assert made[0].sql[2:] == ["SELECT 1", "SELECT c"]                 # 放久了：照舊先確認


def test_just_dropped_connection_read_is_retried_once(pg, monkeypatch):
    store, made = pg
    monkeypatch.setattr(db_guard, "quiet", lambda c: True)            # 看不出來已經斷了
    _q(store)
    made[0].dead = True
    _q(store, "SELECT x")
    assert made[0].closed and made[1].sql == ["SELECT x"] and ss._open_n == 1


def test_just_dropped_connection_write_checks_first_and_is_sent_once(pg, monkeypatch):
    store, made = pg
    monkeypatch.setattr(db_guard, "quiet", lambda c: True)
    _q(store)
    made[0].dead = True
    _q(store, "INSERT INTO t VALUES (1)")
    assert made[1].sql == ["INSERT INTO t VALUES (1)"]                # 先確認才送；只送一次


def test_write_failing_midway_is_never_resent(pg, monkeypatch):
    store, made = pg
    monkeypatch.setattr(db_guard, "quiet", lambda c: True)
    _q(store)
    sent = []
    real = type(made[0].cursor()).execute

    def flaky(self, sql, params=()):
        sent.append(sql)
        if sql.startswith("INSERT"):
            self.c.dead = True
            raise psycopg2.OperationalError("connection lost after send")
        return real(self, sql, params)
    monkeypatch.setattr(type(made[0].cursor()), "execute", flaky)
    with pytest.raises(psycopg2.OperationalError):
        _q(store, "INSERT INTO t VALUES (1)")
    assert sent.count("INSERT INTO t VALUES (1)") == 1
    # 讀取之後的第二句失敗也不重送（交易已經開始）
    sent.clear(); ss._idle.clear()
    with pytest.raises(psycopg2.OperationalError):
        with store._conn() as c:
            c.execute("SELECT 1 AS n")
            c.execute("INSERT INTO t VALUES (2)")
    assert sent.count("INSERT INTO t VALUES (2)") == 1


def test_web_query_gets_server_side_limit_batch_does_not(pg, monkeypatch):
    store, made = pg
    _q(store, "SELECT batch")
    assert made[0].sql == ["SELECT batch"]                             # 排程、掃描：沒有查詢上限
    tok = req_budget._WEB.set(True)
    try:
        with store._conn() as c:
            c.execute("SELECT a"); c.execute("SELECT b")
    finally:
        req_budget._WEB.reset(tok)
    s = [x for x in made[0].sql if x.endswith(("SELECT a", "SELECT b"))]
    assert s == [f"SET LOCAL statement_timeout = {int(db_guard.WEB_STMT_BG_S * 1000)}; SELECT a", "SELECT b"]
    with A.app.test_request_context("/api/state"):
        assert db_guard.web_limits() == db_guard.WEB_STMT_S
        assert req_budget.web_job(db_guard.web_limits)() == db_guard.WEB_STMT_BG_S      # 背景組裝：不占網頁執行緒，放寬
    with A.app.test_request_context("/api/admin/members"):
        assert db_guard.web_limits() == db_guard.WEB_STMT_OWNER_S      # 站主維運頁的合法長查詢放寬


class _SockConn(_Conn):
    """有真的 socket 的假連線：execute 會等對方回應（永遠不回），被切斷才拋錯——模擬資料庫完全不回應。"""

    def __init__(self):
        super().__init__()
        self.a, self.b = socket.socketpair()

    def fileno(self):
        return self.a.fileno()

    def cursor(self, *a, **k):
        outer = self

        class Cur:
            def execute(self, sql, params=()):
                if outer.a.recv(1) == b"":
                    outer.dead = True
                    raise psycopg2.OperationalError("server closed the connection unexpectedly")

            def close(self):
                pass
            __enter__ = lambda s: s
            __exit__ = lambda s, *x: False
        return Cur()


def test_unresponsive_db_is_cut_then_fails_fast_then_recovers(pg, web, monkeypatch):
    store, made = pg
    monkeypatch.setattr(db_guard, "WEB_STMT_BG_S", 0.3)
    monkeypatch.setattr(db_guard, "WEB_GRACE_S", 0.2)
    monkeypatch.setattr(db_guard, "WEB_BREAK_S", 0.5)
    monkeypatch.setattr(ss, "_new_pg_conn", _SockConn)
    t0 = time.time()
    with pytest.raises(psycopg2.OperationalError):
        _q(store)
    assert 0.3 < time.time() - t0 < 2.0 and ss._open_n == 0            # 到期切斷、額度有還
    t0 = time.time()
    for _ in range(20):
        with pytest.raises(psycopg2.OperationalError):
            _q(store)
    assert time.time() - t0 < 0.2                                       # 之後的請求直接失敗，不陪等
    monkeypatch.setattr(ss, "_new_pg_conn", _Conn)
    time.sleep(0.55)
    _q(store)                                                           # 到期後放一個去試，成功就恢復
    _q(store)
    assert db_guard.status()["open"] is False


def test_breaker_does_not_affect_batch_jobs(pg):
    store, made = pg
    db_guard.failed("測試")
    _q(store)                                                           # 不是網頁請求：照常使用
    assert len(made) == 1


def test_request_that_already_lost_db_does_not_wait_again(pg):
    """同一個請求確認過資料庫用不了：後面的讀取與「只通知一次」登記都不再各等一輪；結果與原本的出錯分支相同。"""
    store, made = pg
    with A.app.test_request_context("/api/state"):
        db_guard.mark_down()
        with pytest.raises(psycopg2.OperationalError):
            _q(store)
        assert store.claim_notice("probe1227", 60) is True                # 出錯時放行（原本的規則）
        assert store.acquire_lease_status("probe1227", "h") == "error"    # 租約照舊不放行
    assert not made
    db_guard.mark_down()                                                   # 不是網頁請求：沒有作用
    with ss._critical():
        _q(store)
    assert len(made) == 1


def test_slow_query_cancel_does_not_open_breaker(pg, web, monkeypatch):
    store, made = pg

    def cancel(self, sql, params=()):
        raise psycopg2.extensions.QueryCanceledError("canceling statement due to statement timeout")
    monkeypatch.setattr(type(_Conn().cursor()), "execute", cancel)
    with pytest.raises(psycopg2.extensions.QueryCanceledError):
        _q(store)
    assert db_guard.status()["open"] is False


def test_web_pool_wait_is_short(pg, web, monkeypatch):
    store, made = pg
    monkeypatch.setattr(ss, "PG_MAX_OPEN", 1)
    monkeypatch.setattr(db_guard, "WEB_OPEN_WAIT_S", 0.3)
    with store._conn():
        t0 = time.time()
        with pytest.raises(psycopg2.OperationalError):
            _q(store)
        assert time.time() - t0 < 1.0
    assert db_guard.status()["open"] is False                           # 連線數滿了不算資料庫故障


# ───────────── 6. 開機時資料庫暫時不通 ─────────────
def _boot(monkeypatch, fails, exc=None):
    import time as _t
    n, now, slept = [0], [0.0], []
    monkeypatch.setattr(ss, "USE_PG", True)
    monkeypatch.setattr(ss, "psycopg2", psycopg2, raising=False)
    monkeypatch.setattr(db_guard, "_boot", {"t0": None})

    def once(self):
        n[0] += 1
        if n[0] <= fails:
            raise exc or psycopg2.OperationalError("could not connect")
    monkeypatch.setattr(ss.StateStore, "_init_db_once", once)
    monkeypatch.setattr(_t, "monotonic", lambda: now[0])
    monkeypatch.setattr(_t, "sleep", lambda s: (slept.append(s), now.__setitem__(0, now[0] + s)))
    return n, slept


def test_boot_retries_then_starts(monkeypatch):
    n, slept = _boot(monkeypatch, 3)
    ss.StateStore.__new__(ss.StateStore)._init_db()
    assert n[0] == 4 and slept == [1.0, 2.0, 4.0]


def test_boot_gives_up_within_limit_and_raises(monkeypatch, caplog):
    n, slept = _boot(monkeypatch, 10 ** 6)
    with pytest.raises(psycopg2.OperationalError):
        ss.StateStore.__new__(ss.StateStore)._init_db()
    assert 60 <= sum(slept) + 8 and sum(slept) <= 90 and n[0] < 20
    assert any("開機失敗" in r.getMessage() for r in caplog.records)


def test_boot_limit_is_shared_by_the_whole_process(monkeypatch):
    """匯入失敗後別處會再匯入一次 state_store：第二輪不可重新起算（實測抓到，原本總共等了好幾個 70 秒）。"""
    n, slept = _boot(monkeypatch, 10 ** 6)
    for _ in range(4):
        with pytest.raises(psycopg2.OperationalError):
            ss.StateStore.__new__(ss.StateStore)._init_db()
    assert sum(slept) <= 90 and n[0] < 20


def test_boot_program_error_is_not_retried(monkeypatch):
    n, slept = _boot(monkeypatch, 10 ** 6, psycopg2.ProgrammingError("syntax error"))
    with pytest.raises(psycopg2.ProgrammingError):
        ss.StateStore.__new__(ss.StateStore)._init_db()
    assert n[0] == 1 and not slept


# ───────────── 7. 共用快取的等待上限 ─────────────
def test_shared_cache_serves_just_expired_copy_while_recomputing(gate):
    n = []

    @A._shared_cache(0.2)
    def probe():
        n.append(1)
        if len(n) > 1:
            gate.ev.wait(20)
        return A.jsonify({"date": "2026-12-24", "n": len(n)})

    def hit():
        with A.app.test_request_context("/api/probe1227"):
            t0 = time.time()
            return time.time() - t0, probe(), time.time() - t0
    hit(); time.sleep(0.3)
    th = threading.Thread(target=hit, daemon=True); th.start(); time.sleep(0.1)
    _, r, dt = hit()
    assert dt < 1.0 and r.status_code == 200 and r.get_json() == {"date": "2026-12-24", "n": 1}
    assert r.headers["X-Data-Stale"] == "1" and r.headers["X-Data-Time"].startswith("20")
    gate.ev.set(); th.join(5)


def test_shared_cache_without_old_copy_says_retry(gate, monkeypatch):
    monkeypatch.setattr(protect, "FILL_WAIT", 0.3)
    monkeypatch.setattr(protect, "FILL_WAIT_LONG", 0.6)

    @A._shared_cache(5)
    def probe():
        gate.fn()
        return A.jsonify({"ok": True})

    def hit(out):
        with A.app.test_request_context("/api/probe1227b"):
            t0 = time.time()
            r = A.app.make_response(probe())
            out.append((r.status_code, r.get_json().get("code"), time.time() - t0))
    first, rest = [], []
    th = threading.Thread(target=hit, args=(first,), daemon=True); th.start(); time.sleep(0.1)
    ts = [threading.Thread(target=hit, args=(rest,)) for _ in range(8)]
    [t.start() for t in ts]; [t.join(5) for t in ts]
    assert len(rest) == 8 and all(s == 503 and c == "load_pending" and dt < 1.5 for s, c, dt in rest), rest
    gate.ev.set(); th.join(5)
    assert first[0][0] == 200


# ───────────── 8. 記憶體每分鐘檢查 ─────────────
def test_mem_tick_relieves_at_80_percent_only_and_keeps_gap(monkeypatch):
    done = []
    monkeypatch.setattr(mem_watch, "relieve", lambda why="", wait=None: done.append(why))
    monkeypatch.setattr(mem_watch, "container_limit_mb", lambda: 1000.0)
    monkeypatch.setattr(mem_watch, "_relief", {"last": 0.0, "hold_until": 0.0, "busy": False})
    monkeypatch.setattr(mem_watch, "rss_mb", lambda: 700.0)
    assert mem_watch.tick() is False
    monkeypatch.setattr(mem_watch, "rss_mb", lambda: 850.0)
    assert mem_watch.tick() is True
    time.sleep(0.1)
    assert len(done) == 1
    mem_watch._relief["last"] = time.time()
    assert mem_watch.tick() is False                                    # 30 分鐘內不重複處置


def test_scheduler_tick_checks_memory(monkeypatch):
    import scheduled_jobs as sj
    seen = []
    monkeypatch.setattr(mem_watch, "tick", lambda: seen.append(1))
    sj._scheduler_tick()
    assert seen == [1]


# ───────────── 9. 前端：查不到身分時不可像被登出 ─────────────
_JS = r"""
const fs=require('fs');const src=fs.readFileSync(process.argv[2],'utf8');
const cut=(a,b)=>{const i=src.indexOf(a),j=src.indexOf(b,i);if(i<0||j<0)throw new Error('找不到 '+a);return src.slice(i,j);};
let store={},reloads=0,cleared=0,retry=[],calls=[];const btn={hidden:false,textContent:'',appendChild(x){this.textContent+=x.textContent;}};
global.localStorage={getItem:k=>k in store?store[k]:null,setItem:(k,v)=>{store[k]=v;},removeItem:k=>{delete store[k];}};
global.sessionStorage={getItem:()=>null,setItem(){}};
global.location={search:'',reload(){reloads++;}};global.window={_curPage:'watchlist'};
global.document={getElementById:id=>id==='login-btn'?btn:null,createElement:()=>({className:'',textContent:''})};
global.URLSearchParams=class{get(){return null;}};
const _st=setTimeout;global.setTimeout=(f)=>_st(f,0);
global.fetchState=()=>calls.push('state');global.loadEvents=()=>calls.push('events');global.renderMyWatch=()=>calls.push('watch');
for(const n of ['loginWall','applyRoleUI','renderAcct','sb9User','termsNews'])global[n]=()=>{};global.MyNotif={start(){}};
let plan='未登入';global.setEl=(i,t)=>{if(i==='sb9-plan')plan=t;};
global.clearPrivateState=()=>{cleared++;};global.meRetryUI=e=>retry.push(e);
let mode;global.fetch=async()=>mode==='503'?{ok:false,status:503}:{ok:true,json:async()=>({login_enabled:true,user:mode==='none'?null:{name:mode}})};
(0,eval)('var _me={login_enabled:false,user:null},_meLoaded=false,_sessGen=0,_meKey=null;'
 +cut('function _idHash','/* 其他分頁登入')+cut('var _meOk=null;','/* 身分查詢共用')+cut('async function _loadMeImpl','var _meRetry='));
(async()=>{const out={};const snap=k=>{out[k]={btn:btn.textContent,plan,user:!!_me.user,err:!!_me._err,cleared,reloads,calls:calls.slice()};};
 mode='503';await _loadMeImpl();snap('cold_down');
 mode='小明';await _loadMeImpl(true);await new Promise(r=>_st(r,20));snap('cold_back');
 mode='503';await _loadMeImpl(true);snap('mid_down');
 mode='小明';await _loadMeImpl(true);snap('mid_back');
 mode='小華';await _loadMeImpl(true);snap('changed');
 console.log(JSON.stringify(out));})();
"""


def test_frontend_keeps_login_look_and_comes_back(tmp_path):
    import json
    import shutil
    if not shutil.which("node"):
        pytest.skip("沒有 node")
    p = tmp_path / "t.js"
    p.write_text(_JS, encoding="utf-8")
    r = subprocess.run(["node", str(p), os.path.join(ROOT, "templates/dashboard/37-members-watchlist.js")],
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr[-1500:]
    o = json.loads(r.stdout)
    assert o["cold_down"]["btn"] == o["cold_down"]["plan"] == "確認登入中" and o["cold_down"]["err"]          # 不顯示「Google 登入」
    assert o["cold_back"]["user"] and o["cold_back"]["reloads"] == 1                  # 第一次就查不到：恢復後自動載入內容
    d = o["mid_down"]
    assert d["user"] and "登出" in d["btn"] and "小明" in d["btn"] and d["cleared"] == 0   # 用到一半斷線：畫面與登入外觀都留著
    assert o["mid_back"]["reloads"] == 1 and "watch" in o["mid_back"]["calls"]        # 恢復後補讀，不整頁重載
    assert o["changed"]["cleared"] == 1 and o["changed"]["reloads"] == 2              # 真的換了人：清畫面


def test_no_direct_strategy_change():
    import strategy_version
    assert strategy_version.config_hash()[:12] == "f233cd85a876"
