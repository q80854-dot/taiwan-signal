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
import threading
import time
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
SLOT_JOB = {"0820": "final", "1630": "close_scan",
            # 12/21 外部審查 R03：其餘掃描場次只登記追蹤（scanner 以 SLOT_JOB.get(slot) 取名，取到就記開始／結束）。
            # 不放進 EXPECTED：這幾個場次不參與「逾時／沒執行」判斷與心跳告警（agents/snapshot 的 JOB_LABELS 也不必跟著改）。
            "1830": "scan_1830", "2200": "scan_2200", "0600": "scan_0600"}
TRACKED_ONLY = {
    "scan_1830": ("18:30", "18:30 晚間掃描（三大法人公布後）"),
    "scan_2200": ("22:00", "22:00 夜間掃描（融資公布後）"),
    "scan_0600": ("06:00", "06:00 清晨掃描（美股收盤後）"),
}
_ready = False
# 同一執行緒 start() 時記下的日期：finish() 沒帶日期時沿用（22:00 場次跨午夜才結束也記回原日期）。
# 只沿用 12 小時內的（start 之後例外沒走到 finish 的殘留，不會被隔天的 finish 誤用）。
_OCC_TLS = threading.local()
_OCC_MAX_SEC = 12 * 3600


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
    # 12/21 R03：首次成功（ok／合法 zero）時間，寫入後不再覆寫。舊表補欄位；補失敗就不標記完成，下次再試。
    from state_store import USE_PG
    with store._conn() as conn:
        if USE_PG:
            conn.execute("ALTER TABLE job_runs ADD COLUMN IF NOT EXISTS first_ok_at TEXT")
        else:
            cols = {dict(r)["name"] for r in conn.execute("PRAGMA table_info(job_runs)").fetchall()}
            if "first_ok_at" not in cols:
                conn.execute("ALTER TABLE job_runs ADD COLUMN first_ok_at TEXT")
    _ready = True


def _remember_occ(job: str, d: str) -> None:
    m = getattr(_OCC_TLS, "m", None)
    if m is None:
        m = _OCC_TLS.m = {}
    m[job] = (d, time.time())


def _recall_occ(job: str) -> Optional[str]:
    m = getattr(_OCC_TLS, "m", None) or {}
    v = m.pop(job, None)
    if v and time.time() - v[1] < _OCC_MAX_SEC:
        return v[0]
    return None


def start(job: str, occ_date: Optional[str] = None) -> None:
    """記一次嘗試開始（排程、補跑、手動都算）。失敗不影響工作本身。"""
    try:
        ensure_table()
        from state_store import store
        d = occ_date or _now().strftime("%Y-%m-%d")
        _remember_occ(job, d)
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
    """記結果。ok／zero（合法零筆）一旦寫入，之後同一天的 failed／skipped 不覆蓋（避免重複觸發把成功蓋掉）。
    12/21 R03：成功之後的非成功結果連 finished_at／reason／detail／actor 也不覆寫（原本只保住 result，
    首次成功的時間與執行者會被後來的失敗蓋掉）；first_ok_at＝第一次成功的完成時間，寫入後永不覆寫。
    成功之後再成功（重跑）照常更新 finished_at，first_ok_at 不變。
    舊列（加欄前就已成功、first_ok_at 是空的）不補猜：首次成功時間未知就留空。"""
    if result not in RESULTS:
        result = "failed"
    try:
        ensure_table()
        from state_store import store
        rec = _recall_occ(job)              # 帶了日期也要取出，不留殘值給之後的 finish
        d = occ_date or rec or _now().strftime("%Y-%m-%d")
        ts = _now().isoformat(timespec="seconds")
        good = result in ("ok", "zero")
        keep = "job_runs.result IN ('ok','zero') AND excluded.result NOT IN ('ok','zero')"
        with store._conn() as conn:
            conn.execute("INSERT INTO job_runs (occ_date, job, finished_at, result, reason, detail, attempts, actor, "
                         "updated_at, first_ok_at) VALUES (?,?,?,?,?,?,?,?,?,?) ON CONFLICT (occ_date, job) DO UPDATE SET "
                         f"finished_at=CASE WHEN {keep} THEN job_runs.finished_at ELSE excluded.finished_at END, "
                         f"reason=CASE WHEN {keep} THEN job_runs.reason ELSE excluded.reason END, "
                         f"detail=CASE WHEN {keep} THEN job_runs.detail ELSE excluded.detail END, "
                         f"actor=CASE WHEN {keep} THEN job_runs.actor ELSE excluded.actor END, "
                         "updated_at=excluded.updated_at, "
                         f"result=CASE WHEN {keep} THEN job_runs.result ELSE excluded.result END, "
                         "first_ok_at=CASE WHEN job_runs.first_ok_at IS NOT NULL OR job_runs.result IN ('ok','zero') "
                         "THEN job_runs.first_ok_at ELSE excluded.first_ok_at END",
                         (d, job, ts, result, (reason or "")[:200] or None, (detail or "")[:500] or None, 1, _actor(), ts,
                          ts if good else None))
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


def history(job: str, since: str, until: Optional[str] = None, ensure: bool = False) -> Dict:
    """2026-12-22 SLO：某個排程在一段日期內每天的紀錄，與該排程最早的紀錄日（紀錄從哪天開始有）。
    ensure=False（預設）：只讀，不建表；表不存在時拋例外，由呼叫端降級（維運中心顯示「讀不到」）。
    回傳 {"rows": {occ_date: row}, "first_date": 這個排程最早的 occ_date 或 None}。"""
    if ensure:
        ensure_table()
    from state_store import store
    q, args = "SELECT * FROM job_runs WHERE job=? AND occ_date>=?", [job, since]
    if until:
        q += " AND occ_date<=?"
        args.append(until)
    with store._conn() as conn:
        rs = conn.execute(q, tuple(args)).fetchall()
        # 2026-12-24 第一批：起算日取「這個排程自己」最早的紀錄日（原本取整張表，別的排程較早寫入的列
        # 會讓定案的起算日提早，把定案還沒開始追蹤的日子算成未成功）。
        first = conn.execute("SELECT MIN(occ_date) AS d FROM job_runs WHERE job=?", (job,)).fetchone()
    first_date = dict(first).get("d") if first is not None else None
    return {"rows": {dict(r)["occ_date"]: dict(r) for r in rs}, "first_date": first_date}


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
                    "reason": r.get("reason"), "attempts": r.get("attempts"), "finished_at": r.get("finished_at"),
                    "first_ok_at": r.get("first_ok_at")})
    # 12/21 R03：只登記追蹤的場次——照實列出紀錄，不判斷逾時、不列入 problems（沒有紀錄就是 None，不猜）
    tracked = []
    for job, (start_hm, zh) in TRACKED_ONLY.items():
        r = got.get(job) or {}
        tracked.append({"job": job, "label": zh, "start": start_hm, "result": r.get("result"),
                        "reason": r.get("reason"), "attempts": r.get("attempts"), "started_at": r.get("started_at"),
                        "finished_at": r.get("finished_at"), "first_ok_at": r.get("first_ok_at")})
    return {"date": d, "trading_day": trading, "db_ok": db_ok, "jobs": out, "tracked": tracked,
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
