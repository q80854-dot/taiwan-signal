"""2026-12-03 速度稽核：Postgres 連線池回歸測試。
- 假連線（CI 不需要真的 Postgres）：重用、壞連線丟棄、池滿退回直接連線、交易未結束不放回、fork 後重建。
- 真 Postgres（設 TS_TEST_PG_URL 時才跑）：同一條後端連線被重用、被伺服器切斷後自動換新、多執行緒同時讀寫。
不改查詢、不改資料、不改選股（config_hash 不變）。"""
import os
import subprocess
import sys
import textwrap

import psycopg2
import psycopg2.extensions
import psycopg2.extras
import pytest

import state_store as ss

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
IDLE = psycopg2.extensions.TRANSACTION_STATUS_IDLE


class _Info:
    def __init__(self):
        self.transaction_status = IDLE


class _Cur:
    def __init__(self, c):
        self.c = c

    def execute(self, sql, params=()):
        if self.c.dead:
            raise psycopg2.OperationalError("server closed the connection unexpectedly")
        self.c.sql.append(sql)

    def close(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class _Conn:
    n = 0

    def __init__(self):
        _Conn.n += 1
        self.id = _Conn.n
        self.closed = 0
        self.dead = False
        self.sql = []
        self.info = _Info()

    def cursor(self, *a, **k):
        return _Cur(self)

    def commit(self):
        if self.dead:
            raise psycopg2.OperationalError("gone")

    def rollback(self):
        if self.dead:
            raise psycopg2.InterfaceError("connection already closed")

    def close(self):
        self.closed = 1


@pytest.fixture
def fake_pg(monkeypatch):
    monkeypatch.setattr(ss, "USE_PG", True)
    monkeypatch.setattr(ss, "psycopg2", psycopg2, raising=False)
    made = []

    def _direct():
        c = _Conn()
        made.append(c)
        return c
    monkeypatch.setattr(ss, "_new_pg_conn", _direct)
    monkeypatch.setattr(ss, "PG_POOL_MAX", 10)
    monkeypatch.setattr(ss, "_open_n", 0)          # 12/06 F-02：總連線數上限的計數，每個測試從 0 開始
    ss._idle.clear()
    yield ss.StateStore.__new__(ss.StateStore), made     # 不跑 _init_db（不碰真資料庫）
    ss._idle.clear()


def _use(store, sql="SELECT 1"):
    with store._conn() as c:
        c.execute(sql)


def test_connection_is_reused(fake_pg):
    store, made = fake_pg
    _use(store); _use(store); _use(store)
    assert len(made) == 1 and not made[0].closed and ss._idle[0][0] is made[0]


def test_error_rolls_back_and_connection_returns(fake_pg):
    store, made = fake_pg
    with pytest.raises(ValueError):
        with store._conn() as c:
            c.execute("INSERT x")
            raise ValueError("boom")
    assert len(ss._idle) == 1 and not made[0].closed


def test_dead_idle_connection_is_replaced(fake_pg):
    store, made = fake_pg
    _use(store)
    made[0].dead = True
    _use(store)                                          # 壞的被丟掉，換一條新的照常可用
    assert made[0].closed and len(made) == 2 and ss._idle[0][0] is made[1]


def test_recently_dropped_connection_is_checked(fake_pg):
    store, made = fake_pg
    _use(store)
    made[0].dead = True                                  # 剛放回就被伺服器切斷（資料庫重啟）
    _use(store)                                          # 取出時先檢查 → 換新的，真正的查詢不會失敗
    assert made[0].closed and len(made) == 2


def test_connect_has_tcp_user_timeout():
    assert ss._PG_CONNECT_KW.get("tcp_user_timeout") == 30000


def test_operational_error_mid_query_not_returned(fake_pg):
    store, made = fake_pg
    with pytest.raises(psycopg2.OperationalError):
        with store._conn() as c:
            made[0].dead = True
            c.execute("SELECT 1")
    assert not ss._idle and made[0].closed


def test_open_transaction_not_returned(fake_pg):
    store, made = fake_pg
    with store._conn():
        made[0].info.transaction_status = psycopg2.extensions.TRANSACTION_STATUS_INERROR
    assert not ss._idle and made[0].closed


def test_burst_beyond_cap_closes_extras(fake_pg, monkeypatch):
    store, made = fake_pg
    monkeypatch.setattr(ss, "PG_POOL_MAX", 1)
    with store._conn():
        with store._conn() as inner:                     # 同時兩條：各自新開（與以前相同）
            inner.execute("SELECT 1")
    assert len(made) == 2 and len(ss._idle) == 1 and sum(c.closed for c in made) == 1


def test_pool_disabled_by_zero(fake_pg, monkeypatch):
    store, made = fake_pg
    monkeypatch.setattr(ss, "PG_POOL_MAX", 0)
    _use(store); _use(store)
    assert len(made) == 2 and all(c.closed for c in made) and not ss._idle


def test_after_fork_child_does_not_reuse_or_close_parent_conns(fake_pg):
    store, made = fake_pg
    _use(store)
    parent = made[0]
    ss._after_fork_in_child()
    try:
        _use(store)
        assert len(made) == 2 and not parent.closed and parent in ss._inherited
    finally:
        ss._inherited.remove(parent)


def test_sqlite_path_unchanged():
    src = open(os.path.join(ROOT, "state_store.py"), encoding="utf-8").read()
    assert "sqlite3.connect(DB_PATH, check_same_thread=False)" in src


PG_URL = os.environ.get("TS_TEST_PG_URL", "")


@pytest.mark.skipif(not PG_URL, reason="需要 TS_TEST_PG_URL（真 Postgres）")
def test_real_postgres_pool():
    code = textwrap.dedent("""
        import threading, psycopg2, state_store as ss
        st = ss.StateStore()
        def pid():
            with st._conn() as c:
                return c.execute("SELECT pg_backend_pid() AS p").fetchone()["p"]
        a, b = pid(), pid()
        assert a == b, (a, b)                                   # 同一條後端連線被重用
        k = psycopg2.connect(ss.DATABASE_URL); k.autocommit = True
        k.cursor().execute("SELECT pg_terminate_backend(%s)", (a,)); k.close()
        c2 = pid()
        assert c2 != a, "被伺服器切斷的連線應該被換掉"
        errs = []
        with st._conn() as c:
            c.execute("DROP TABLE IF EXISTS _pool_t")
            c.execute("CREATE TABLE _pool_t (i int, j int)")
        def work(i):
            try:
                for j in range(20):
                    with st._conn() as c:
                        c.execute("INSERT INTO _pool_t VALUES (?, ?)", (i, j))
            except Exception as e:
                errs.append(repr(e))
        ts = [threading.Thread(target=work, args=(i,)) for i in range(24)]
        [t.start() for t in ts]; [t.join() for t in ts]
        assert not errs, errs[:3]
        with st._conn() as c:
            n = c.execute("SELECT count(*) AS n FROM _pool_t").fetchone()["n"]
            c.execute("DROP TABLE _pool_t")
        assert n == 480, n
        k = psycopg2.connect(ss.DATABASE_URL)
        cur = k.cursor(); cur.execute("SELECT count(*) FROM pg_stat_activity WHERE datname = current_database()")
        live = cur.fetchone()[0]; k.close()
        assert live <= ss.PG_POOL_MAX + 2, live                 # 連線數受池子上限約束（另加檢查用這條）
        import os
        p0 = pid()
        r, w = os.pipe()
        child = os.fork()
        if child == 0:
            os.close(r)
            try:
                os.write(w, str(pid()).encode())
            finally:
                os._exit(0)
        os.close(w); os.waitpid(child, 0)
        cp = int(os.read(r, 64)); os.close(r)
        assert cp != p0, "子程序不能用父程序的連線"
        assert pid() == p0, "子程序結束後，父程序的連線仍要可用"
        print("OK", a, c2, n, live)
    """)
    env = dict(os.environ, DATABASE_URL=PG_URL)
    r = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True, timeout=180)
    assert r.returncode == 0 and "OK" in r.stdout, r.stdout[-2000:] + r.stderr[-3000:]
