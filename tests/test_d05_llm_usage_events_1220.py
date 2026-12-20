"""2026-12-20 工程審查 D05：AI 用量改為逐筆唯一事件（llm_usage_events），資料庫原子寫入、每日總量以 SUM 取得。

驗收（審查文件）：雙程序各 50 筆、重送 10 筆、寫入失敗後重啟、跨台北午夜 → 唯一事件 100，未完成數可查。
這裡用兩個真的子程序連同一個 SQLite 檔；全部離線，不連任何外部服務。

修前（舊版整份 meta 讀-改-寫，兩個真程序同時各記 50 筆、讀取後稍候 5 ms）：合計呼叫數 50（應為 100）。"""
import json
import os
import sqlite3
import subprocess
import sys
import textwrap
import time
import types
from contextlib import contextmanager
from datetime import datetime, timezone

import pytest

import llm

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture()
def sq(monkeypatch, tmp_path):
    """一個連到全新 SQLite 檔的 StateStore（啟動時建表），並讓 llm 用它。"""
    import state_store
    monkeypatch.setattr(state_store, "DB_PATH", str(tmp_path / "d05.db"))
    st = state_store.StateStore()
    monkeypatch.setattr(state_store, "store", st)
    monkeypatch.setattr(llm, "_pending_usage", {})
    monkeypatch.setattr(llm, "_spool_state", {"path": None, "error": None})
    monkeypatch.setenv("LLM_USAGE_SPOOL", str(tmp_path / "spool.jsonl"))
    return st


def _rows(st, sql="SELECT * FROM llm_usage_events ORDER BY occurred_at"):
    with st._conn() as conn:
        return [dict(r) for r in conn.execute(sql).fetchall()]


# ── 建表在啟動時，使用時不跑 DDL ──
def test_table_created_at_startup_and_no_ddl_on_use(sq, monkeypatch):
    assert sq._llm_usage_ready is True
    with sq._conn() as conn:
        assert conn.execute("SELECT name FROM sqlite_master WHERE name='llm_usage_events'").fetchone()
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(llm_usage_events)").fetchall()}
    assert cols == {"event_id", "occurred_at", "tpe_day", "provider", "model", "usage_source", "usage_status",
                    "in_tokens", "out_tokens", "cost_usd", "origin", "recorded_at"}
    seen, real = [], sq._conn

    class Spy:
        def __init__(self, inner):
            self.inner = inner

        def execute(self, sql, params=()):
            seen.append(sql)
            return self.inner.execute(sql, params)

    @contextmanager
    def spy_conn():
        with real() as c:
            yield Spy(c)
    monkeypatch.setattr(sq, "_conn", spy_conn)
    llm._record_usage("gemini", "g", 3, 4)
    assert llm.usage()["total"]["gemini"] == {"calls": 1, "in": 3, "out": 4}
    assert seen and not any(q.lstrip().upper().startswith(("CREATE", "ALTER", "DROP")) for q in seen)


def test_startup_ddl_failure_retries_on_use_at_most_every_10_min(sq, monkeypatch):
    sq._llm_usage_ready = False
    sq._llm_usage_try_at = time.time()                  # 剛試過（啟動時失敗）→ 10 分鐘內不再跑 DDL
    ev = llm._new_usage_event(datetime.now(timezone.utc), "gemini", "g", 1, 1)
    assert sq.insert_llm_usage_events([ev]) is False
    assert sq.read_llm_usage_summary() == ("error", None)
    sq._llm_usage_try_at = time.time() - 601            # 超過 10 分鐘 → 補建一次後寫入
    assert sq.insert_llm_usage_events([ev]) is True and sq._llm_usage_ready is True


# ── 重送同一個 event_id 不重複計 ──
def test_resend_same_event_id_is_not_double_counted(sq):
    ev = llm._new_usage_event(datetime.now(timezone.utc), "anthropic", "m", 100, 200)
    for _ in range(3):
        assert sq.insert_llm_usage_events([ev]) is True
    assert len(_rows(sq)) == 1
    st, summ = sq.read_llm_usage_summary()
    assert st == "ok" and summ["events"] == 1 and summ["daily"][0]["calls"] == 1


# ── 缺 token／成本存 NULL（未知），不補 0 ──
def test_missing_tokens_and_cost_are_null_not_zero(sq):
    llm._record_usage("gemini", "g", None, None)        # 回應沒附 usage
    llm._record_usage("anthropic", "m", 1_000_000, 0)   # Claude 有價目 → 有成本
    llm._record_usage("groq", "l", 5, 6)                # 免費方案：token 已知、成本未知
    r = {x["provider"]: x for x in _rows(sq)}
    assert r["gemini"]["in_tokens"] is None and r["gemini"]["out_tokens"] is None and r["gemini"]["cost_usd"] is None
    assert r["gemini"]["usage_source"] == "missing" and r["gemini"]["usage_status"] == "provisional"
    assert r["anthropic"]["cost_usd"] == pytest.approx(4.0) and r["anthropic"]["usage_status"] == "confirmed"
    assert r["groq"]["cost_usd"] is None and r["groq"]["in_tokens"] == 5
    u = llm.usage()
    q = u["quality"]["total"]
    assert q["gemini"]["tokens_unknown"] == 1 and q["gemini"]["unconfirmed"] == 1 and q["gemini"]["cost_usd"] is None
    assert q["groq"]["cost_unknown"] == 1 and q["groq"]["tokens_unknown"] == 0
    assert q["anthropic"]["cost_unknown"] == 0 and q["anthropic"]["cost_usd"] == pytest.approx(4.0)
    assert u["total"]["gemini"]["calls"] == 1             # 呼叫次數照算；token 只含已知部分，另標未知筆數


def test_claude_without_usage_is_recorded_as_conservative_estimate(monkeypatch):
    rec = []
    monkeypatch.setattr(llm, "_record_usage", lambda *a: rec.append(a))
    client = types.SimpleNamespace(messages=types.SimpleNamespace(create=lambda **k: types.SimpleNamespace(
        usage=None, model="m", stop_reason="end_turn", content=[types.SimpleNamespace(type="text", text="ok")])))
    fake = types.SimpleNamespace(Anthropic=lambda **k: client, APITimeoutError=TimeoutError,
                                 APIConnectionError=ConnectionError)
    assert llm._anthropic_call(fake, "s", "u", 16000, 300, 60) == "ok"
    assert rec == [("anthropic", "m", 300, 16000, "estimate")]      # 以上界估算（待補），不記 0


def test_claude_spend_unknown_when_window_has_unknown_tokens(sq, monkeypatch):
    today = llm._taipei_today()
    monkeypatch.setenv("ANTHROPIC_CREDIT_START", today)
    monkeypatch.setenv("ANTHROPIC_CREDIT_EXPIRES", "2999-01-01")
    llm._record_usage("anthropic", "m", 1_000_000, 0)
    assert llm.anthropic_month_spend() == 4.0
    ev = llm._new_usage_event(datetime.now(timezone.utc), "anthropic", "m", None, None, "missing")
    assert sq.insert_llm_usage_events([ev])
    assert llm.anthropic_month_spend() is None          # 額度期間內有 token 未知的 Claude 呼叫 → 無法確認


# ── 讀不到事件表 → 未知，不回 0 ──
def test_event_read_failure_is_unknown_not_zero(sq, monkeypatch):
    llm._record_usage("anthropic", "m", 10, 20)

    @contextmanager
    def down():
        raise sqlite3.OperationalError("database is locked")
        yield
    monkeypatch.setattr(sq, "_conn", down)
    rep = llm.usage_report()
    assert rep["usage"] is None and rep["claude_usd"] is None and rep["pending_count"] == 0
    assert llm.usage()["unknown"] is True
    assert llm.anthropic_month_spend() is None


# ── 舊版 meta 歷史保留唯讀，與事件合併；新版不寫 meta ──
def test_legacy_meta_is_read_only_and_merged(sq, monkeypatch):
    legacy = {"by_day": {"2026-12-03": {"anthropic": {"calls": 2, "in": 1_000_000, "out": 0}}},
              "total": {"anthropic": {"calls": 2, "in": 1_000_000, "out": 0}},
              "last": {"at": "2026-12-03T01:00:00+00:00", "provider": "anthropic", "model": "m", "in": 1, "out": 1}}
    assert sq.set_meta("llm_usage", legacy)
    monkeypatch.setenv("ANTHROPIC_CREDIT_START", "2026-12-01")
    monkeypatch.setenv("ANTHROPIC_CREDIT_EXPIRES", "2999-01-01")
    llm._record_usage("anthropic", "m", 1_000_000, 0)
    assert sq.read_meta("llm_usage") == ("ok", legacy)  # 不改寫舊紀錄
    rep = llm.usage_report()
    assert rep["usage"]["total"]["anthropic"] == {"calls": 3, "in": 2_000_000, "out": 0}
    assert rep["claude_usd"] == 8.0 and rep["usage"]["events"] == 1
    assert rep["usage"]["last"]["at"] > legacy["last"]["at"]           # 最近一次取較新的那筆


# ── 跨台北午夜：日期依發生時的台北時間 ──
def test_taipei_midnight_split(sq, monkeypatch):
    real_dt = llm.datetime

    class _D(real_dt):
        t = datetime(2026, 12, 20, 15, 59, 59, tzinfo=timezone.utc)   # 台北 12/20 23:59:59

        @classmethod
        def now(cls, tz=None):
            return cls.t
    monkeypatch.setattr(llm, "datetime", _D)
    llm._record_usage("gemini", "g", 1, 1)
    _D.t = datetime(2026, 12, 20, 16, 0, 0, tzinfo=timezone.utc)      # 台北 12/21 00:00:00
    llm._record_usage("gemini", "g", 1, 1)
    bd = llm.usage()["by_day"]
    assert bd["2026-12-20"]["gemini"]["calls"] == 1 and bd["2026-12-21"]["gemini"]["calls"] == 1


# ── 寫入失敗：留在待補佇列＋本機暫存檔；重啟後載回再送；未完成數可查 ──
def test_write_failure_then_restart_recovers_from_spool(sq, monkeypatch, tmp_path):
    real = sq.insert_llm_usage_events
    monkeypatch.setattr(sq, "insert_llm_usage_events", lambda evs: False)
    for _ in range(3):
        llm._record_usage("gemini", "g", 1, 1)
    assert llm.pending_usage_count() == 3
    qs = llm.usage_queue_status()
    assert qs["pending"] == 3 and qs["oldest_at"] and qs["spool_error"] is None
    assert llm.usage_report()["usage"] is None and llm.anthropic_month_spend() is None   # 有待補 → 額度無法確認
    assert len((tmp_path / "spool.jsonl").read_text(encoding="utf-8").splitlines()) == 3
    # 模擬程序重啟：記憶體清空，資料庫恢復
    monkeypatch.setattr(llm, "_pending_usage", {})
    monkeypatch.setattr(llm, "_spool_state", {"path": None, "error": None})
    monkeypatch.setattr(sq, "insert_llm_usage_events", real)
    assert llm.pending_usage_count() == 3                # 從暫存檔載回
    assert llm.flush_pending_usage() is True
    assert llm.pending_usage_count() == 0 and len(_rows(sq)) == 3
    assert not (tmp_path / "spool.jsonl").exists()


def test_spool_ignores_corrupt_lines_and_can_be_disabled(sq, monkeypatch, tmp_path):
    good = llm._new_usage_event(datetime.now(timezone.utc), "gemini", "g", 1, 1)
    (tmp_path / "spool.jsonl").write_text("不是 JSON\n" + json.dumps(good) + "\n{\"event_id\": \"x\"}\n{\"半行", encoding="utf-8")
    assert llm.pending_usage_count() == 1
    assert llm.flush_pending_usage() is True and len(_rows(sq)) == 1
    monkeypatch.setenv("LLM_USAGE_SPOOL", "off")
    monkeypatch.setattr(llm, "_spool_state", {"path": None, "error": None})
    llm._record_usage("gemini", "g", 1, 1)
    assert len(_rows(sq)) == 2


def test_record_usage_never_raises_when_spool_unwritable(sq, monkeypatch, tmp_path):
    monkeypatch.setenv("LLM_USAGE_SPOOL", str(tmp_path / "no_dir_file"))
    (tmp_path / "no_dir_file").mkdir()                   # 路徑是資料夾 → 暫存檔寫不進去
    monkeypatch.setattr(llm, "_spool_state", {"path": None, "error": None})
    llm._record_usage("gemini", "g", 1, 1)               # 資料庫寫入照常
    assert len(_rows(sq)) == 1 and llm.usage_queue_status()["spool_error"]


# ── 驗收：兩個真程序同一個 SQLite 檔，各 50 筆、重送 10 筆、寫入失敗後重啟、跨台北午夜 ──
_WORKER = textwrap.dedent(r'''
    import json, os, sys, time, logging
    logging.disable(logging.CRITICAL)
    ROOT, DB, SPOOL, MODE, START = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4], float(sys.argv[5])
    sys.path.insert(0, ROOT)
    os.environ.pop("DATABASE_URL", None)
    os.environ["LLM_USAGE_SPOOL"] = SPOOL
    import config
    config.SYSTEM["db_path"] = DB
    import state_store, llm
    from datetime import datetime, timedelta, timezone
    st = state_store.store
    out = {"pid": os.getpid()}
    if MODE == "restart":
        out["pending_before"] = llm.pending_usage_count()
        out["queue"] = llm.usage_queue_status()
        out["flushed"] = llm.flush_pending_usage()
        out["pending_after"] = llm.pending_usage_count()
        print(json.dumps(out)); sys.exit(0)

    real_dt = llm.datetime
    clock = {"t": datetime(2026, 12, 20, 15, 59, 35, tzinfo=timezone.utc)}   # 台北 23:59:35 起，每筆 +1 秒

    class _D(real_dt):
        @classmethod
        def now(cls, tz=None):
            t = clock["t"]; clock["t"] = t + timedelta(seconds=1); return t
    llm.datetime = _D
    real_insert = st.insert_llm_usage_events
    state = {"i": 0, "sent": {}}

    def insert(evs):
        for e in evs:
            state["sent"][e["event_id"]] = state["sent"].get(e["event_id"], 0) + 1
        i = state["i"]
        if MODE == "fail_tail" and i >= 40:
            return False                       # 最後 10 筆：資料庫寫不進去
        ok = real_insert(evs)
        if MODE == "lost_ack" and 10 <= i < 20:
            return False                       # 寫進去了但沒收到確認 → 之後重送同一個 event_id
        return ok
    st.insert_llm_usage_events = insert
    while time.time() < START:
        time.sleep(0.001)
    for i in range(50):
        state["i"] = i
        llm._record_usage("gemini" if i % 2 else "anthropic", "m", 10, 20)
        time.sleep(0.002)
    if MODE == "lost_ack":
        for _ in range(50):
            if llm.flush_pending_usage():
                break
            time.sleep(0.05)
    out["pending"] = llm.pending_usage_count()
    out["resent_ids"] = sum(1 for n in state["sent"].values() if n > 1)
    print(json.dumps(out), flush=True)
    if MODE == "fail_tail":
        os._exit(0)                            # 模擬程序直接結束（不做任何收尾）
''')


def _run(args, wait=True):
    env = dict(os.environ)
    env.pop("DATABASE_URL", None)
    p = subprocess.Popen([sys.executable, "-c", _WORKER, ROOT, *args], cwd=ROOT, env=env,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    return p


def _result(p):
    out, err = p.communicate(timeout=120)
    assert p.returncode == 0, err[-2000:]
    return json.loads(out.strip().splitlines()[-1])


def test_two_processes_resend_restart_midnight_yield_100_unique_events(tmp_path, monkeypatch):
    db = str(tmp_path / "shared.db")
    sp1, sp2 = str(tmp_path / "p1.jsonl"), str(tmp_path / "p2.jsonl")
    start = str(time.time() + 1.5)
    p1 = _run([db, sp1, "fail_tail", start])
    p2 = _run([db, sp2, "lost_ack", start])
    r1, r2 = _result(p1), _result(p2)
    assert r1["pending"] == 10                           # 未完成數可查：程序 1 結束前有 10 筆沒寫進去
    assert r2["pending"] == 0 and r2["resent_ids"] >= 10  # 程序 2：10 筆確認遺失後重送同一個 event_id
    with sqlite3.connect(db) as c:
        assert c.execute("SELECT COUNT(*) FROM llm_usage_events").fetchone()[0] == 90
    r1b = _result(_run([db, sp1, "restart", "0"]))        # 程序 1 重啟：從暫存檔載回待補再送
    assert r1b["pending_before"] == 10 and r1b["queue"]["pending"] == 10 and r1b["queue"]["oldest_at"]
    assert r1b["flushed"] is True and r1b["pending_after"] == 0
    with sqlite3.connect(db) as c:
        n, distinct = c.execute("SELECT COUNT(*), COUNT(DISTINCT event_id) FROM llm_usage_events").fetchone()
        days = dict(c.execute("SELECT tpe_day, COUNT(*) FROM llm_usage_events GROUP BY tpe_day").fetchall())
        origins = c.execute("SELECT COUNT(DISTINCT origin) FROM llm_usage_events").fetchone()[0]
    assert n == 100 and distinct == 100
    assert days == {"2026-12-20": 50, "2026-12-21": 50}   # 跨台北午夜：各程序 25＋25
    assert origins == 2
    # 讀取端：每日總量由事件加總而來
    import state_store
    monkeypatch.setattr(state_store, "DB_PATH", db)
    st = state_store.StateStore()
    monkeypatch.setattr(state_store, "store", st)
    monkeypatch.setattr(llm, "_pending_usage", {})
    rep = llm.usage_report()
    tot = rep["usage"]["total"]
    assert tot["gemini"]["calls"] + tot["anthropic"]["calls"] == 100 and rep["pending_count"] == 0
    assert sum(v["calls"] for d in rep["usage"]["by_day"].values() for v in d.values()) == 100
