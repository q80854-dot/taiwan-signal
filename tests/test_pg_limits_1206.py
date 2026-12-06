"""12/05 稽核 F-02（2026-12-06）：資料庫連線總數上限、lock_timeout、idle_in_transaction_session_timeout。

- 假連線（CI 不需要真的 Postgres）：連線參數字串、總數上限（滿了會等、等不到就拋 OperationalError、有人還回就拿到）、
  計數不外洩、啟動建表維持原本的等鎖行為、不設全域 statement_timeout。
- 真 Postgres（設 TS_TEST_PG_URL 時才跑）：連線上實際生效的設定值、等鎖逾時、交易閒置逾時被切斷後不放回池。
不改查詢、不改資料、不改選股（config_hash 不變）。
"""
import os
import subprocess
import sys
import textwrap
import threading
import time

import psycopg2
import psycopg2.extensions
import pytest

import state_store as ss
from tests.test_pg_pool_1203 import _Conn

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture
def fake(monkeypatch):
    monkeypatch.setattr(ss, "USE_PG", True)
    monkeypatch.setattr(ss, "psycopg2", psycopg2, raising=False)
    made = []

    def _direct():
        c = _Conn()
        made.append(c)
        return c
    monkeypatch.setattr(ss, "_new_pg_conn", _direct)
    monkeypatch.setattr(ss, "PG_POOL_MAX", 10)
    monkeypatch.setattr(ss, "PG_MAX_OPEN", 2)
    monkeypatch.setattr(ss, "PG_OPEN_WAIT_S", 1)
    monkeypatch.setattr(ss, "_open_n", 0)
    ss._idle.clear()
    yield ss.StateStore.__new__(ss.StateStore), made
    ss._idle.clear()


# ── 連線參數 ──
def test_session_options_defaults_are_conservative():
    o = ss._session_options()
    assert "-c lock_timeout=5000" in o
    assert "-c idle_in_transaction_session_timeout=60000" in o
    assert "statement_timeout" not in o            # 不設全域 statement_timeout（避免砍掉合法的批次寫入）
    assert ss.PG_MAX_OPEN == 30 and ss.PG_LOCK_TIMEOUT_MS == 5000 and ss.PG_IDLE_TX_TIMEOUT_MS == 60000


def test_session_options_keep_existing_and_can_be_disabled(monkeypatch):
    assert ss._session_options("-c search_path=x").startswith("-c search_path=x ")
    monkeypatch.setattr(ss, "PG_LOCK_TIMEOUT_MS", 0)
    monkeypatch.setattr(ss, "PG_IDLE_TX_TIMEOUT_MS", 0)
    assert ss._session_options() == ""
    assert ss._session_options("-c search_path=x") == "-c search_path=x"


def test_new_connection_passes_options_only_to_this_service(monkeypatch):
    got = {}

    def _connect(dsn, **kw):
        got["dsn"], got["kw"] = dsn, kw
        return object()
    monkeypatch.setattr(ss, "psycopg2", psycopg2, raising=False)
    monkeypatch.setattr(psycopg2, "connect", _connect)
    monkeypatch.setattr(ss, "DATABASE_URL", "postgresql://u@h/db?options=-c%20search_path%3Dpublic")
    ss._new_pg_conn()
    assert got["kw"]["options"] == "-c search_path=public -c lock_timeout=5000 -c idle_in_transaction_session_timeout=60000"
    assert got["kw"]["tcp_user_timeout"] == 30000 and got["kw"]["connect_timeout"] == 10   # 原有參數保留


def test_env_overrides_are_clamped(monkeypatch):
    monkeypatch.setenv("PG_MAX_OPEN", "100000")
    assert ss._env_int("PG_MAX_OPEN", 30, 0, 200) == 200
    monkeypatch.setenv("PG_LOCK_TIMEOUT_MS", "abc")
    assert ss._env_int("PG_LOCK_TIMEOUT_MS", 5000, 0, 600000) == 5000


# ── 總數上限 ──
def test_open_connections_are_capped_and_wait_times_out(fake):
    store, made = fake
    t0 = time.monotonic()
    with store._conn():
        with store._conn():
            assert ss._open_n == 2
            err = []

            def third():
                try:
                    with store._conn():
                        pass
                except psycopg2.OperationalError as e:
                    err.append(str(e))
            th = threading.Thread(target=third)
            th.start(); th.join(5)
    assert err and "上限" in err[0]
    assert len(made) == 2                          # 沒有超開第三條
    assert time.monotonic() - t0 >= 0.9            # 有等（PG_OPEN_WAIT_S＝1）才放棄
    assert ss._open_n == 2 and len(ss._idle) == 2  # 兩條都放回閒置池，仍算在總數內


def test_waiter_gets_connection_when_one_is_returned(fake, monkeypatch):
    store, made = fake
    monkeypatch.setattr(ss, "PG_OPEN_WAIT_S", 5)
    got, release = [], threading.Event()

    def holder():
        with store._conn():
            release.wait(5)
    hs = [threading.Thread(target=holder) for _ in range(2)]
    [h.start() for h in hs]
    for _ in range(200):
        if ss._open_n == 2:
            break
        time.sleep(0.01)

    def waiter():
        with store._conn() as c:
            c.execute("SELECT 1")
            got.append(True)
    w = threading.Thread(target=waiter)
    w.start()
    time.sleep(0.2)
    assert not got                                  # 滿了：在等
    release.set()
    w.join(5); [h.join(5) for h in hs]
    assert got == [True] and len(made) == 2         # 拿到別人還回的那一條，沒有新開


def test_count_released_when_connection_closed(fake, monkeypatch):
    store, made = fake
    monkeypatch.setattr(ss, "PG_POOL_MAX", 0)      # 不保留閒置：用完就關
    for _ in range(5):
        with store._conn():
            pass
    assert ss._open_n == 0 and all(c.closed for c in made)


def test_count_released_when_connect_fails(fake, monkeypatch):
    store, made = fake

    def _boom():
        raise psycopg2.OperationalError("could not connect")
    monkeypatch.setattr(ss, "_new_pg_conn", _boom)
    for _ in range(3):
        with pytest.raises(psycopg2.OperationalError):
            with store._conn():
                pass
    assert ss._open_n == 0


def test_dead_idle_connection_releases_slot(fake):
    store, made = fake
    with store._conn():
        pass
    made[0].dead = True
    with store._conn():
        pass
    assert ss._open_n == 1 and made[0].closed and len(made) == 2


def test_zero_disables_cap(fake, monkeypatch):
    store, made = fake
    monkeypatch.setattr(ss, "PG_MAX_OPEN", 0)
    with store._conn():
        with store._conn():
            with store._conn():
                pass
    assert len(made) == 3


def test_after_fork_resets_count(fake):
    store, made = fake
    with store._conn():
        pass
    ss._after_fork_in_child()
    try:
        assert ss._open_n == 0
    finally:
        ss._inherited.clear()


# ── 啟動建表維持原本的等鎖行為；一般交易不加任何 SET ──
def test_init_db_disables_lock_timeout_only_for_startup(fake):
    store, made = fake
    store._init_db()
    sqls = [q for c in made for q in c.sql]
    assert "SET LOCAL lock_timeout = 0" in sqls
    n_before = len(sqls)
    with store._conn() as c:
        c.execute("SELECT 1")
    after = [q for c in made for q in c.sql][n_before:]
    assert not any("lock_timeout" in q for q in after)


# ── Codex 12/06 第 1 輪 ──
def test_cursor_creation_failure_releases_slot(fake, monkeypatch):
    """建立 cursor 就失敗：連線當成壞掉丟掉、額度釋出（不會越用越少直到全站等不到連線）。"""
    store, made = fake

    def bad_cursor(self, *a, **k):
        raise psycopg2.InterfaceError("connection already closed")
    monkeypatch.setattr(_Conn, "cursor", bad_cursor)
    for _ in range(4):
        with pytest.raises(psycopg2.InterfaceError):
            with store._conn():
                pass
    assert ss._open_n == 0 and len(ss._idle) == 0 and len(made) == 4 and all(c.closed for c in made)


def test_wait_deadline_is_per_checkout_not_reset(fake, monkeypatch):
    """等候期間被喚醒但沒拿到（別人搶走）時，不重新起算等候時間：總等候不超過 PG_OPEN_WAIT_S 太多。"""
    store, made = fake
    stop = threading.Event()

    def poker():
        while not stop.is_set():
            with ss._pool_cv:
                ss._pool_cv.notify_all()            # 一直假喚醒
            time.sleep(0.05)
    with store._conn():
        with store._conn():
            p = threading.Thread(target=poker); p.start()
            t0 = time.monotonic()
            with pytest.raises(psycopg2.OperationalError):
                with store._conn():
                    pass
            waited = time.monotonic() - t0
            stop.set(); p.join(2)
    assert 0.9 <= waited < 2.5, waited


def test_critical_paths_bypass_cap_and_lock_timeout(fake):
    """租約與推播去重（出錯就放行的路徑）不受總數上限與 lock_timeout 影響，維持改版前行為。"""
    store, made = fake
    with store._conn():
        with store._conn():
            assert ss._open_n == 2
            with ss._critical():
                with store._conn() as c:
                    c.execute("SELECT 1")
            assert len(made) == 3                   # 滿了仍可開（不等、不拋錯）
            assert made[2].closed and ss._open_n == 2   # 超開的那條歸還時關掉，池回到上限內（Codex 12/06 第 2 輪）
    assert "SET LOCAL lock_timeout = 0" in made[2].sql
    assert not any("lock_timeout" in q for q in made[0].sql + made[1].sql)
    assert ss._open_n == 2 and len(ss._idle) == 2


def test_connection_borrowed_across_fork_not_pooled_in_child(fake, monkeypatch):
    """Codex 12/06 第 2 輪：fork 前借出、在子程序歸還的連線：不 commit／rollback、不放進子程序的池、不關（不切斷父程序那條）。"""
    store, made = fake
    real_pid = os.getpid()
    sent = []
    with store._conn() as c:
        made[0].commit = lambda: sent.append("commit")
        made[0].rollback = lambda: sent.append("rollback")
        monkeypatch.setattr(ss.os, "getpid", lambda: real_pid + 100000)   # 模擬：在子程序離開 with
    monkeypatch.setattr(ss.os, "getpid", lambda: real_pid)
    try:
        assert sent == [] and not made[0].closed
        assert made[0] in ss._inherited and not ss._idle
    finally:
        ss._inherited.clear()


def test_cursor_refuses_sql_in_forked_child(fake, monkeypatch):
    """Codex 12/06 第 3 輪：在 with 區塊內 fork，子程序不能用父程序的 cursor 送 SQL。"""
    store, made = fake
    real_pid = os.getpid()
    with pytest.raises(psycopg2.InterfaceError):
        with store._conn() as c:
            c.execute("SELECT 1")
            monkeypatch.setattr(ss.os, "getpid", lambda: real_pid + 100000)
            try:
                c.execute("SELECT 2")
            finally:
                pass
    monkeypatch.setattr(ss.os, "getpid", lambda: real_pid)
    try:
        assert "SELECT 2" not in made[0].sql and "SELECT 1" in made[0].sql
    finally:
        ss._inherited.clear()


def test_lease_and_notice_run_as_critical(monkeypatch):
    """acquire/renew/release_lease、claim/release_notice 都包在 _critical 裡。"""
    seen = []
    for name in ("acquire_lease", "renew_lease", "release_lease", "claim_notice", "release_notice"):
        def impl(self, *a, _n=name, **k):
            seen.append((_n, getattr(ss._STMT_TLS, "critical", False)))
            return True
        monkeypatch.setattr(ss.StateStore, "_" + name + "_impl", impl)
        getattr(ss.StateStore.__new__(ss.StateStore), name)("k", "v") if name != "release_notice" else \
            getattr(ss.StateStore.__new__(ss.StateStore), name)("k")
    assert [n for n, _ in seen] == ["acquire_lease", "renew_lease", "release_lease", "claim_notice", "release_notice"]
    assert all(flag for _, flag in seen)
    assert not getattr(ss._STMT_TLS, "critical", False)


def test_set_meta_if_absent_sqlite(tmp_path, monkeypatch):
    monkeypatch.setattr(ss, "USE_PG", False)
    monkeypatch.setattr(ss, "DB_PATH", str(tmp_path / "m.db"))
    st = ss.StateStore()
    assert st.set_meta_if_absent("k1", "a") and st.set_meta_if_absent("k1", "b")
    assert st.read_meta("k1") == ("ok", "a")


# ── 真 Postgres ──
PG_URL = os.environ.get("TS_TEST_PG_URL", "")


@pytest.mark.skipif(not PG_URL, reason="需要 TS_TEST_PG_URL（真 Postgres）")
def test_real_postgres_session_limits():
    code = textwrap.dedent("""
        import time, psycopg2, state_store as ss
        st = ss.StateStore()
        with st._conn() as c:
            r = {k: c.execute("SHOW " + k).fetchone()[k] for k in
                 ("lock_timeout", "idle_in_transaction_session_timeout", "statement_timeout")}
        assert r == {"lock_timeout": "1s", "idle_in_transaction_session_timeout": "1500ms", "statement_timeout": "0"}, r
        # 其他連線（不是本服務開的）不受影響
        k = psycopg2.connect(ss.DATABASE_URL); cur = k.cursor(); cur.execute("SHOW lock_timeout")
        assert cur.fetchone()[0] == "0"; k.rollback()
        # 等鎖逾時：別人持有表鎖時，本服務最多等 1 秒就放棄
        with st._conn() as c:
            c.execute("DROP TABLE IF EXISTS _lk_t"); c.execute("CREATE TABLE _lk_t (i int)")
        cur.execute("LOCK TABLE _lk_t IN ACCESS EXCLUSIVE MODE")
        t0 = time.monotonic()
        try:
            with st._conn() as c:
                c.execute("SELECT * FROM _lk_t")
            raise SystemExit("應該等鎖逾時")
        except psycopg2.errors.LockNotAvailable:
            pass
        waited = time.monotonic() - t0
        assert 0.8 < waited < 5, waited
        k.rollback(); k.close()
        # 交易閒置逾時：交易開著卻不動作超過 1.5 秒，資料庫切斷連線；這條連線不會被放回池
        n0 = len(ss._idle)
        try:
            with st._conn() as c:
                c.execute("SELECT 1")
                time.sleep(2.5)
                c.execute("SELECT 1")
            raise SystemExit("應該被切斷")
        except (psycopg2.OperationalError, psycopg2.InterfaceError):
            pass
        with st._conn() as c:                                  # 之後照常可用
            assert c.execute("SELECT 1 AS x").fetchone()["x"] == 1
            c.execute("DROP TABLE _lk_t")
        print("OK", r, round(waited, 2), ss._open_n)
    """)
    env = dict(os.environ, DATABASE_URL=PG_URL, PG_LOCK_TIMEOUT_MS="1000", PG_IDLE_TX_TIMEOUT_MS="1500")
    r = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True, timeout=180)
    assert r.returncode == 0 and "OK" in r.stdout, r.stdout[-2000:] + r.stderr[-3000:]


# ── 12/06 P2 審查 L1：各模組第一次使用時的建表／加欄位維持改版前的等鎖行為 ──
def test_module_ddl_waits_for_lock_but_dml_does_not(fake):
    store, made = fake
    with store._conn() as c:
        c.execute("SELECT 1")
        c.execute("INSERT INTO t VALUES (?)", (1,))
    assert not any("lock_timeout" in q for q in made[0].sql)          # 一般讀寫：仍受 5 秒 lock_timeout
    n = len(made[0].sql)
    with store._conn() as c:                                           # 同一筆交易：先建表、再刪舊資料（prune_notice_log 的寫法）
        c.execute("CREATE TABLE IF NOT EXISTS x (y TEXT)")
        c.execute("DELETE FROM x WHERE y < ?", ("a",))
        c.execute("  alter TABLE x ADD COLUMN IF NOT EXISTS z TEXT")
    new = [q for c in made for q in c.sql][n:]
    i_c = next(i for i, q in enumerate(new) if "CREATE TABLE IF NOT EXISTS x" in q)
    i_d = next(i for i, q in enumerate(new) if q.startswith("DELETE FROM x"))
    i_a = next(i for i, q in enumerate(new) if "alter TABLE x" in q)
    assert new[i_c - 1] == "SET LOCAL lock_timeout = 0"                # 建表前：不設等鎖上限
    assert new[i_c + 1] == "SET LOCAL lock_timeout = 5000"             # 建表後立刻恢復
    assert "SET LOCAL lock_timeout = 0" not in new[i_c + 1:i_d]        # 刪除時仍受 5 秒上限
    assert new[i_a - 1] == "SET LOCAL lock_timeout = 0" and new[i_a + 1] == "SET LOCAL lock_timeout = 5000"
    n = len([q for c in made for q in c.sql])
    with store._conn() as c:
        c.executescript("CREATE TABLE IF NOT EXISTS z (a TEXT)")
    new = [q for c in made for q in c.sql][n:]
    k = next(i for i, q in enumerate(new) if "CREATE TABLE IF NOT EXISTS z" in q)
    assert new[k - 1] == "SET LOCAL lock_timeout = 0" and new[k + 1] == "SET LOCAL lock_timeout = 5000"


def test_module_ddl_inside_critical_keeps_no_timeout(fake):
    store, made = fake
    with ss._critical():
        with store._conn() as c:
            c.execute("CREATE TABLE IF NOT EXISTS w (a TEXT)")
            c.execute("INSERT INTO w VALUES (?)", ("x",))
    sqls = [q for c in made for q in c.sql]
    assert "SET LOCAL lock_timeout = 5000" not in sqls                 # 租約／推播去重：整筆維持不設上限


def test_module_ddl_inside_no_lock_timeout_keeps_no_timeout(fake):
    """啟動建表（_no_lock_timeout）：第一條 DDL 之後也不能恢復 5 秒上限（Codex L1 第 2 輪 LOW）。"""
    store, made = fake
    with ss._no_lock_timeout():
        with store._conn() as c:
            c.execute("CREATE TABLE IF NOT EXISTS v (a TEXT)")
            c.execute("ALTER TABLE v ADD COLUMN IF NOT EXISTS b TEXT")
    sqls = [q for c in made for q in c.sql]
    assert "SET LOCAL lock_timeout = 5000" not in sqls


def test_module_ddl_unchanged_when_lock_timeout_off(fake, monkeypatch):
    store, made = fake
    monkeypatch.setattr(ss, "PG_LOCK_TIMEOUT_MS", 0)
    with store._conn() as c:
        c.execute("CREATE TABLE IF NOT EXISTS q (a TEXT)")
    assert not any("lock_timeout" in q for c in made for q in c.sql)
