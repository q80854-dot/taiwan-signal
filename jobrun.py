"""排程「應執行／開始／完成／為什麼沒完成」紀錄（2026-12-02，Codex 實作規劃 M2：
docs/research/codex/codex_20261202_impl_plan_v1_answer.md 第 2 章）。

目的：/healthz 只能證明程式活著；這裡持久記錄每個關鍵排程在每個交易日的狀態，讓站外心跳與站主頁能分辨：
  已完成（含合法零訊號）／執行中／逾時未完成／根本沒開始／不適用（休市）。
排程器整個停掉時不會有任何列——所以「應執行」由 EXPECTED 推算，不靠排程器自己寫。
另外每分鐘寫一次排程器心跳（scheduler_tick），比每小時健檢更快發現排程器停擺。
"""
import logging
import os
import socket
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)
TPE = timezone(timedelta(hours=8))
RESULTS = ("running", "ok", "zero", "skipped", "blocked", "failed")

# 關鍵排程：名稱 → (開始時間, 最晚應完成時間, 中文)。只在交易日適用。
EXPECTED = {
    "final":             ("08:20", "08:58", "08:20 正式定案（含 08:55 備援）"),
    "premarket_report":  ("08:35", "09:20", "盤前市場報告"),
    "close_scan":        ("16:30", "17:40", "16:30 盤後掃描"),
    "shadow_settle":     ("17:25", "18:10", "17:25 影子資料結算"),
    "postmarket_report": ("21:35", "22:20", "盤後市場報告"),
}
SLOT_JOB = {"0820": "final", "1630": "close_scan"}
_ready = False


def _actor() -> str:
    return f"{os.environ.get('RENDER_INSTANCE_ID') or socket.gethostname()}:{os.getpid()}"


def _now() -> datetime:
    return datetime.now(TPE)


def ensure_table():
    global _ready
    if _ready:
        return
    from state_store import store
    with store._conn() as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS job_runs (
            occ_date TEXT NOT NULL, job TEXT NOT NULL, started_at TEXT, finished_at TEXT, result TEXT,
            reason TEXT, attempts INTEGER DEFAULT 0, detail TEXT, actor TEXT, updated_at TEXT,
            PRIMARY KEY (occ_date, job))""")
    _ready = True


def start(job: str, occ_date: Optional[str] = None) -> None:
    """記一次嘗試開始（排程、補跑、手動都算）。失敗不影響工作本身。"""
    try:
        ensure_table()
        from state_store import store
        d = occ_date or _now().strftime("%Y-%m-%d")
        ts = _now().isoformat(timespec="seconds")
        with store._conn() as conn:
            conn.execute("INSERT INTO job_runs (occ_date, job, started_at, result, attempts, actor, updated_at) "
                         "VALUES (?,?,?,?,?,?,?) ON CONFLICT (occ_date, job) DO UPDATE SET "
                         "started_at=excluded.started_at, attempts=job_runs.attempts+1, actor=excluded.actor, "
                         "updated_at=excluded.updated_at, result=CASE WHEN job_runs.result IN ('ok','zero') "
                         "THEN job_runs.result ELSE 'running' END",
                         (d, job, ts, "running", 1, _actor(), ts))
    except Exception as e:
        logger.warning(f"jobrun.start({job}): {e}")


def finish(job: str, result: str, reason: Optional[str] = None, detail: Optional[str] = None,
           occ_date: Optional[str] = None) -> None:
    """記結果。ok／zero（合法零筆）一旦寫入，之後同一天的 failed／skipped 不覆蓋（避免重複觸發把成功蓋掉）。"""
    if result not in RESULTS:
        result = "failed"
    try:
        ensure_table()
        from state_store import store
        d = occ_date or _now().strftime("%Y-%m-%d")
        ts = _now().isoformat(timespec="seconds")
        with store._conn() as conn:
            conn.execute("INSERT INTO job_runs (occ_date, job, finished_at, result, reason, detail, attempts, actor, updated_at) "
                         "VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT (occ_date, job) DO UPDATE SET "
                         "finished_at=excluded.finished_at, reason=excluded.reason, detail=excluded.detail, "
                         "actor=excluded.actor, updated_at=excluded.updated_at, "
                         "result=CASE WHEN job_runs.result IN ('ok','zero') AND excluded.result NOT IN ('ok','zero') "
                         "THEN job_runs.result ELSE excluded.result END",
                         (d, job, ts, result, (reason or "")[:200] or None, (detail or "")[:500] or None, 1, _actor(), ts))
    except Exception as e:
        logger.warning(f"jobrun.finish({job}): {e}")


def rows(occ_date: str, ensure: bool = True) -> Dict[str, Dict]:
    """ensure=False：只讀（不建表；表不存在時拋例外），給維運中心等讀取端用。"""
    if ensure:
        ensure_table()
    from state_store import store
    with store._conn() as conn:
        rs = conn.execute("SELECT * FROM job_runs WHERE occ_date=?", (occ_date,)).fetchall()
    return {dict(r)["job"]: dict(r) for r in rs}


def _is_trading(d: datetime) -> Optional[bool]:
    try:
        import freshness
        return bool(freshness.is_trading_day(d))
    except Exception:
        return None


def status(now: Optional[datetime] = None, ensure: bool = True) -> Dict:
    """今天每個關鍵排程的狀態：done／zero／running／late／missing／pending（還沒到時間）／not_applicable。"""
    now = now or _now()
    d = now.strftime("%Y-%m-%d")
    trading = _is_trading(now)
    try:
        got = rows(d, ensure=ensure)
        db_ok = True
    except Exception as e:
        logger.warning(f"jobrun.status: {e}")
        got, db_ok = {}, False
    out: List[Dict] = []
    hm = now.strftime("%H:%M")
    for job, (start_hm, due_hm, zh) in EXPECTED.items():
        r = got.get(job) or {}
        res = r.get("result")
        if trading is False:
            st = "not_applicable"
        elif res in ("ok", "zero"):
            st = "done" if res == "ok" else "zero"
        elif hm < start_hm:
            st = "pending"
        elif res == "running" and hm < due_hm:
            st = "running"
        elif hm < due_hm:
            st = "pending" if not r else (res or "running")
        else:
            st = "late" if r else "missing"
        out.append({"job": job, "label": zh, "start": start_hm, "due": due_hm, "state": st, "result": res,
                    "reason": r.get("reason"), "attempts": r.get("attempts"), "finished_at": r.get("finished_at")})
    return {"date": d, "trading_day": trading, "db_ok": db_ok, "jobs": out,
            "problems": [j["job"] for j in out if j["state"] in ("late", "missing")]}


# ───────── 排程器心跳 ─────────
TICK_KEY = "scheduler_tick"


def tick() -> None:
    try:
        from state_store import store
        store.set_meta(TICK_KEY, {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "actor": _actor()})
    except Exception as e:
        logger.warning(f"jobrun.tick: {e}")


def tick_age_min() -> Optional[float]:
    try:
        from state_store import store
        v = store.get_meta(TICK_KEY) or {}
        return round((datetime.now(timezone.utc) - datetime.fromisoformat(v["at"])).total_seconds() / 60, 1)
    except Exception:
        return None
