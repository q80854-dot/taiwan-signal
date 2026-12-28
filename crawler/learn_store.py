"""學習紀錄的兩張表（2026-12-27，只新增、只給學習模組用；掃描、訊號、會員頁不讀）。

  learn_job_run   排程工作每次開跑前後的記憶體（取樣：同一個工作 30 分鐘最多一筆）
  learn_daily     每種學習每天一筆成績（固定做法與學到的做法同時算），是學習卡唯一的依據
兩張表都有保留天數與筆數上限（prune），第一次使用時才建表；讀寫失敗由呼叫端處理，不影響正式流程。
"""
import json
import threading
from typing import Dict, List, Optional, Tuple

RUN_KEEP_DAYS = 60
RUN_PER_JOB = 120             # 每個工作最多留幾筆
RUN_MAX = 12000               # 全部工作合計上限
DAILY_KEEP_DAYS = 180
DAILY_MAX = 8000

_ready = {"on": None}         # 已經建過表的那個 store（測試會換 store）
_lock = threading.Lock()
_RUN = ("job", "run_day", "run_at", "before_mb", "after_mb", "delta_mb", "secs", "shared", "p95_mb", "pred_over",
        "fixed_over", "real_over")


def _ddl() -> str:
    from state_store import USE_PG
    pk = "BIGSERIAL PRIMARY KEY" if USE_PG else "INTEGER PRIMARY KEY AUTOINCREMENT"
    return f"""
    CREATE TABLE IF NOT EXISTS learn_job_run (
        id {pk}, job TEXT NOT NULL, run_day TEXT NOT NULL, run_at TEXT NOT NULL, before_mb REAL NOT NULL,
        after_mb REAL NOT NULL, delta_mb REAL NOT NULL, secs REAL, shared INTEGER NOT NULL DEFAULT 0,
        p95_mb REAL, pred_over INTEGER, fixed_over INTEGER, real_over INTEGER
    );
    CREATE INDEX IF NOT EXISTS idx_learn_job_run ON learn_job_run(job, id);
    CREATE TABLE IF NOT EXISTS learn_daily (
        learner TEXT NOT NULL, item TEXT NOT NULL, data_date TEXT NOT NULL, detail TEXT NOT NULL,
        PRIMARY KEY (learner, item, data_date)
    );
    """


def _db():
    from state_store import store
    if _ready["on"] is not store:
        with _lock:
            if _ready["on"] is not store:
                with store._conn() as c:
                    c.executescript(_ddl())
                _ready["on"] = store
    return store._conn()


def put_daily(learner: str, item: str, day: str, detail: Dict) -> None:
    with _db() as c:
        _put(c, learner, item, day, detail)


def _put(c, learner: str, item: str, day: str, detail: Dict) -> None:
    c.execute("INSERT INTO learn_daily(learner,item,data_date,detail) VALUES(?,?,?,?) "
              "ON CONFLICT (learner,item,data_date) DO UPDATE SET detail=EXCLUDED.detail",
              (learner, item, day, json.dumps(detail, ensure_ascii=False)))


def daily(learner: str, item: Optional[str] = None, limit: int = 1500) -> List[Dict]:
    """某種學習的每日成績，舊→新。"""
    q, a = "SELECT item, data_date, detail FROM learn_daily WHERE learner=?", [learner]
    if item:
        q += " AND item=?"
        a.append(item)
    with _db() as c:
        rows = c.execute(q + " ORDER BY data_date DESC, item LIMIT ?", tuple(a) + (int(limit),)).fetchall()
    return [dict(json.loads(r["detail"]), item=r["item"], day=r["data_date"]) for r in rows][::-1]


def add_runs(rows: List[Dict], tallies: Dict[str, Dict[str, int]], learner: str = "jobmem") -> None:
    """寫入工作紀錄，並把當日次數加到每日成績；同一筆交易，不會只寫一半。"""
    with _db() as c:
        for r in rows:
            c.execute(f"INSERT INTO learn_job_run({','.join(_RUN)}) VALUES({','.join('?' * len(_RUN))})",
                      tuple(r.get(k) for k in _RUN))
        for day, add in tallies.items():
            old = c.execute("SELECT detail FROM learn_daily WHERE learner=? AND item=? AND data_date=?",
                            (learner, "all", day)).fetchone()
            cur = json.loads(old["detail"]) if old else {}
            _put(c, learner, "all", day, {k: int(cur.get(k) or 0) + int(add.get(k) or 0) for k in {**cur, **add}})


def runs(since: str) -> List[Tuple[str, float, int]]:
    """since（含）之後各工作的增量，舊→新：[(工作, 增量 MB, 是否和別的工作重疊)]。"""
    with _db() as c:
        return [(r["job"], float(r["delta_mb"]), int(r["shared"])) for r in c.execute(
            "SELECT job, delta_mb, shared FROM learn_job_run WHERE run_day>=? ORDER BY id", (since,)).fetchall()]


def prune(run_before: str, daily_before: str) -> None:
    with _db() as c:
        c.execute("DELETE FROM learn_job_run WHERE run_day<?", (run_before,))
        c.execute("DELETE FROM learn_daily WHERE data_date<?", (daily_before,))
        for r in c.execute("SELECT job, COUNT(*) AS n FROM learn_job_run GROUP BY job HAVING COUNT(*)>?",
                           (RUN_PER_JOB,)).fetchall():
            c.execute("DELETE FROM learn_job_run WHERE job=? AND id<=(SELECT id FROM learn_job_run WHERE job=? "
                      "ORDER BY id DESC LIMIT 1 OFFSET ?)", (r["job"], r["job"], RUN_PER_JOB))
        c.execute("DELETE FROM learn_job_run WHERE id<=(SELECT id FROM learn_job_run ORDER BY id DESC LIMIT 1 OFFSET ?)",
                  (RUN_MAX,))
        c.execute("DELETE FROM learn_daily WHERE data_date<(SELECT data_date FROM learn_daily ORDER BY data_date DESC LIMIT 1 "
                  "OFFSET ?)", (DAILY_MAX,))
