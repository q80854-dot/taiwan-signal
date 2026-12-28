"""2026-12-27 穩定度第二輪審查：安全寫入不受「資料庫慢過就直接拒絕」影響，沒寫成也不可回成功；
查詢上限（SET LOCAL）要在看門狗之內送出，而且不可被補做的存活檢查撤銷。全部用替身，CI 可跑。"""
import logging
import time

import psycopg2
import pytest

import app as A
import db_guard
import members
import req_budget
import state_store as ss
from tests.test_stability_1227 import H, _login, _q, _SockConn, pg, web  # noqa: F401（fixture）


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.setattr(db_guard, "_state", {"until": 0.0, "since": 0.0, "opened": 0, "refused": 0, "cut": 0})
    monkeypatch.setattr(members, "_SEC_RETRY_S", (0.05,), raising=False)
    yield
    getattr(members, "_SEC_PEND", []).clear()


# ───────────── 1、2 通則：安全寫入一定真的嘗試一次 ─────────────
SECURE = ["owner_audit", "op_confirm", "op_trace", "stepup", "trading_auth", "admin_auth", "login_watch",
          "security_center", "security_events"]


def test_must_try_ignores_gave_up_and_breaker_but_keeps_limits(pg):
    store, made = pg
    with A.app.test_request_context("/auth/logout", method="POST"):
        db_guard.mark_down()
        db_guard.failed("測試")
        with pytest.raises(psycopg2.OperationalError):
            _q(store)                                            # 一般讀寫照舊直接失敗
        assert not made
        with ss.must_try():
            _q(store, "INSERT INTO t VALUES (1)")
        assert made[0].sql[-1].endswith("INSERT INTO t VALUES (1)")
        assert f"statement_timeout = {int(db_guard.WEB_STMT_S * 1000)}" in " ".join(made[0].sql)   # 單次上限還在


@pytest.mark.parametrize("name", SECURE)
def test_every_security_module_writes_through_must_try(name, monkeypatch):
    """每個安全模組拿到的資料庫入口都要帶「一定嘗試」的標記：直接連線與 meta 寫入兩種都算。"""
    import importlib
    from contextlib import contextmanager
    m = importlib.import_module(name)
    seen = []

    @contextmanager
    def conn(self):
        seen.append(getattr(ss._STMT_TLS, "must", False))
        raise psycopg2.OperationalError("x")
        yield
    monkeypatch.setattr(ss.StateStore, "_conn", conn)
    if hasattr(m, "_store"):
        assert m._store().set_meta("probe1227", 1) is False
        with pytest.raises(psycopg2.OperationalError):
            with m._store()._conn():
                pass
    if hasattr(m, "_conn"):
        for d in ("_ready", "_last"):
            if isinstance(getattr(m, d, None), dict):
                monkeypatch.setattr(m, d, {**getattr(m, d), "ok": True, "ro": True, "ready": True})
        with pytest.raises(psycopg2.OperationalError):
            with m._conn():
                pass
    assert seen and all(seen)
    assert not getattr(ss._STMT_TLS, "must", False)


class _Log(list):
    bad = None


def _flaky(monkeypatch, *bad):
    """SQL 含指定字樣的寫入一律失敗（資料庫連不上），其他照常；回傳看到的 (SQL, 是否一定嘗試)，log.bad.clear() 即恢復。"""
    bad = list(bad)
    real, log = ss._CursorShim.execute, _Log()
    log.bad = bad

    def ex(self, sql, params=()):
        log.append((sql, getattr(ss._STMT_TLS, "must", False)))
        if any(b in sql for b in bad):
            raise psycopg2.OperationalError("down")
        return real(self, sql, params)
    monkeypatch.setattr(ss._CursorShim, "execute", ex)
    return log


def _row(sql, *p):
    with ss.store._conn() as c:
        return [dict(r) for r in c.execute(sql, p).fetchall()]


# ───────────── 1. 登出 ─────────────
def test_logout_not_recorded_is_503_but_cookie_cleared_and_written_later(monkeypatch):
    c = _login(monkeypatch)
    tok = c.get_cookie(members.COOKIE).value
    log = _flaky(monkeypatch, "INTO member_revoked")
    r = c.post("/auth/logout", headers=H)
    j = r.get_json()
    assert r.status_code == 503 and j["ok"] is False and j["code"] == "logout_incomplete" and r.headers["Retry-After"]
    assert "其他裝置" in j["error"]
    assert c.get_cookie(members.COOKIE) is None                          # 這台照樣登出
    assert [m for s, m in log if "INTO member_revoked" in s][0] is True
    c.set_cookie(members.COOKIE, tok)
    assert c.get("/api/me").get_json()["user"] is None                   # 本程序內立刻作廢
    log.bad.clear()
    for _ in range(100):                                                 # 資料庫恢復後背景補寫
        if _row("SELECT h FROM member_revoked WHERE h=?", members._cookie_h(tok)):
            break
        time.sleep(0.05)
    assert _row("SELECT h FROM member_revoked WHERE h=?", members._cookie_h(tok))


def test_logout_revokes_first(monkeypatch):
    c = _login(monkeypatch)
    log = _flaky(monkeypatch)
    order = []
    import trading_auth
    monkeypatch.setattr(trading_auth, "revoke_member_bind", lambda t: order.append(len([1 for s, _ in log if "INTO member_revoked" in s])))
    assert c.post("/auth/logout", headers=H).status_code == 200
    assert order == [1]


def test_logout_trading_or_admin_revoke_failure_is_not_success(monkeypatch):
    import admin_auth
    import trading_auth
    c = _login(monkeypatch)
    monkeypatch.setattr(trading_auth, "revoke_member_bind", lambda t: False)
    assert c.post("/auth/logout", headers=H).get_json()["code"] == "logout_incomplete"
    c = _login(monkeypatch)
    monkeypatch.setattr(trading_auth, "revoke_member_bind", lambda t: True)
    monkeypatch.setattr(admin_auth, "REQUIRED", True)
    monkeypatch.setattr(admin_auth, "revoke", lambda t: "unknown")
    assert c.post("/auth/logout", headers=H).status_code == 503


def test_logout_all_failure_is_503_and_can_be_pressed_again(monkeypatch):
    c = _login(monkeypatch)
    _flaky(monkeypatch, "INTO member_status")
    r = c.post("/auth/logout_all", headers=H)
    assert r.status_code == 503 and r.get_json()["code"] == "logout_all_failed"
    assert c.get_cookie(members.COOKIE) is not None                      # 一台都沒登出：留著才能再按一次
    monkeypatch.setattr(members, "current_member", lambda: (_ for _ in ()).throw(members.AuthUnavailable("x")))
    assert c.post("/auth/logout_all", headers=H).status_code == 503


# ───────────── 2. 登入 ─────────────
def _callback(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "cid.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "secret-for-test")
    monkeypatch.setattr(members, "auth_rate_ok", lambda: True)
    sub = f"cb-{time.time_ns()}"

    class R:
        status_code = 200

        def json(self):
            return {"id_token": "x"}
    monkeypatch.setattr(members.requests, "post", lambda *a, **k: R())
    monkeypatch.setattr(members, "verify_id_token", lambda *a, **k: {"sub": sub, "email": sub + "@example.test", "name": "u"})
    c = A.app.test_client()
    c.set_cookie(members.OAUTH_COOKIE, members.sign({"s": "st", "n": "n", "c": members.TERMS_VERSION, "exp": int(time.time()) + 300}))
    return sub, c, c.get("/auth/google/callback?state=st&code=abc")


def test_login_ok_records_consent_and_event_before_cookie(monkeypatch):
    members.ensure_tables()
    sub, c, r = _callback(monkeypatch)
    assert r.headers["Location"].endswith("login=ok") and c.get_cookie(members.COOKIE)
    assert _row("SELECT ver FROM member_consent WHERE sub=?", sub) and _row("SELECT ok FROM login_events WHERE sub=?", sub)


@pytest.mark.parametrize("table", ["INTO member_consent", "INTO login_events"])
def test_login_without_consent_or_event_record_gets_no_cookie(monkeypatch, caplog, table):
    members.ensure_tables()
    log = _flaky(monkeypatch, table)
    with caplog.at_level(logging.ERROR):
        sub, c, r = _callback(monkeypatch)
    assert r.headers["Location"].endswith("login=retry") and c.get_cookie(members.COOKIE) is None
    assert all(m for s, m in log if table in s)
    assert any("login" in x.getMessage() or "consent" in x.getMessage() for x in caplog.records)
    log.bad.clear()
    for _ in range(100):                                                 # 這次沒登入成功也要留下紀錄（補寫）
        ev = _row("SELECT ok, reason FROM login_events WHERE sub=?", sub)
        if ev:
            break
        time.sleep(0.05)
    assert ev and all(e["ok"] == 0 and e["reason"] == "record_failed" for e in ev)


def test_owner_audit_gives_up_after_one_try_when_db_is_down(monkeypatch):
    import owner_audit
    owner_audit._ensure()
    log = _flaky(monkeypatch, "FROM owner_audit")
    assert owner_audit.write("probe") is False
    assert len([1 for s, _ in log if "FROM owner_audit" in s]) == 1     # 連不上就不連試 5 次占著鎖


def test_member_admin_writes_are_must_try(monkeypatch):
    c = _login(monkeypatch)
    log = _flaky(monkeypatch)
    members.delete_member_data(c.sub)
    assert [m for s, m in log if s.startswith("DELETE FROM member")] and all(m for s, m in log if s.startswith("DELETE FROM member"))


# ───────────── 3、4. SET LOCAL ─────────────
def test_statement_timeout_set_is_inside_watchdog(pg, monkeypatch):
    """維運中心：第一句送出去的是 SET，資料庫完全不回應時也要在期限內切斷。"""
    store, _ = pg
    monkeypatch.setattr(ss, "_new_pg_conn", _SockConn)
    monkeypatch.setattr(db_guard, "WEB_GRACE_S", 0.2)
    for ctx in (True, False):                                            # 網頁請求與背景計算都一樣
        db_guard._state["until"] = 0.0
        tok = req_budget._WEB.set(ctx)
        t0 = time.time()
        got = []

        def run():
            tk = req_budget._WEB.set(ctx)
            try:
                with ss.statement_timeout(300), store._conn() as c:
                    c.execute("SELECT 1")
            except psycopg2.OperationalError as e:
                got.append(e)
            finally:
                req_budget._WEB.reset(tk)
        import threading
        th = threading.Thread(target=run, daemon=True)
        th.start()
        th.join(3)
        req_budget._WEB.reset(tok)
        assert got and time.time() - t0 < 2.0, ctx


@pytest.mark.parametrize("sql", ["INSERT INTO t VALUES (1)", "SELECT 1 AS n"])
def test_probe_happens_before_set_local(pg, monkeypatch, sql):
    store, made = pg
    monkeypatch.setattr(db_guard, "quiet", lambda c: True)
    _q(store)
    made[0].sql.clear()
    with ss.statement_timeout(1234):
        _q(store, sql)
    s = made[0].sql
    i = s.index("SET LOCAL statement_timeout = 1234")
    assert s[-1] == sql and i < len(s) - 1 and "SELECT 1" not in s[i:]   # 設完上限之後不可再有探測（會 rollback）


def test_critical_write_keeps_its_lock_setting_after_probe(pg, monkeypatch):
    store, made = pg
    monkeypatch.setattr(db_guard, "quiet", lambda c: True)
    _q(store)
    made[0].sql.clear()
    with ss._critical():
        _q(store, "INSERT INTO t VALUES (1)")
    assert made[0].sql == ["SELECT 1", "SET LOCAL lock_timeout = 0", "INSERT INTO t VALUES (1)"]


def test_set_local_is_reapplied_on_replacement_connection(pg, monkeypatch):
    store, made = pg
    monkeypatch.setattr(db_guard, "quiet", lambda c: True)
    _q(store)
    made[0].dead = True
    with ss.statement_timeout(1234):
        _q(store, "SELECT x")
    assert made[1].sql == ["SET LOCAL statement_timeout = 1234", "SELECT x"]


# ───────────── 5. 速度：現成的資料不可去排背景池 ─────────────
@pytest.mark.parametrize("view", ["basic", "chips"])
def test_watchlist_extra_columns_use_memory_without_queueing(web, monkeypatch, view):
    """估值、法人已在記憶體裡而且沒過期 → 直接用。原本一律排進背景池，池子被其他冷抓占滿時要跟著排隊。"""
    import data_fetcher as D
    import fundamentals as F
    import market_extras as X
    import stock_universe as U
    monkeypatch.setattr(U, "build_live_universe", lambda *a, **k: [{"code": "2330", "name": "n", "close": 10.0, "change_pct": 1.0}])
    monkeypatch.setitem(X._cache, "v", {"date": "2026-12-24", "flags": {}, "errors": []})
    monkeypatch.setitem(X._cache, "ts", time.time())
    monkeypatch.setitem(F._cache, "valuation_map", {"data": {"2330": {"pe": 15.0, "pb": 2.0, "yield_pct": 3.0}}, "ts": time.time(), "failed": []})
    monkeypatch.setitem(F._cache, "monthly_revenue", {"data": {}, "ts": time.time()})      # 12/28：基本欄位多了營收年增，同樣只用現成的
    monkeypatch.setattr(D, "_inst_cache_pair", lambda k: ({"2330": {"foreign_net": 7}}, {"date": "20261224"}))
    monkeypatch.setattr(D, "fetch_institutional_flow", lambda *a, **k: {"2330": {"foreign_net": 7}})
    monkeypatch.setattr(members, "_overlay_fresh_quotes", lambda rows: None)      # MIS 補價另有自己的名額，與這項無關
    started = []
    monkeypatch.setattr(req_budget, "_start", lambda k, fn: started.append(k) or (_ for _ in ()).throw(AssertionError(k)))
    row = members.build_rows([{"code": "2330"}], view)[0]
    started = [k for k in started if k != "official_holidays"]       # 休市表是另一份資料，單獨跑這個檔案時還沒暖機
    assert started == [] and (row["pe"] == 15.0 if view == "basic" else row["inst_foreign"] == 7)
