"""每個排程工作吃多少記憶體（2026-12-27，只記錄、只預估，不延後任何工作）。

mem_watch 本來就在每個工作開始與結束各量一次記憶體；這裡把量到的存進資料庫，算每個工作「多吃多少」的 P95，
下一次開跑前先記下「跑完會不會超過容器上限的 75%」，跑完再對答案。對照的固定做法：開跑前已經用到 60% 就當作會超過。
限制：只看得到開始與結束兩點，中間的尖峰量不到；同時段有別的工作時增量會混在一起（shared＝1，另外標）。
"""
import logging
import math
import threading
import time
from collections import deque
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)
TZ = timezone(timedelta(hours=8))
LEARNER = "jobmem"
MODE = "只記錄"               # 核准後改成會延後工作時，這裡跟著改，前後對照就會自動開始
MIN_RUNS = 10                 # 一個工作至少量過這麼多次才預估
LINE_PCT = 75.0               # 占容器上限多少算「超過」
FIXED_PCT = 60.0              # 對照的固定做法
SAVE_GAP = 1800.0             # 同一個工作最多每 30 分鐘存一筆（和量到的大小無關，才不會偏）
MAX_JOBS = 200
BUF_MAX = 1000

_lock = threading.Lock()
_flush_lock = threading.Lock()
_st = {"loaded": False, "loading": False, "pruned": "", "seq": 0}
_hist: Dict[str, deque] = {}
_saved: Dict[str, float] = {}
_buf: List[Dict] = []
_tally: Dict[str, Dict[str, int]] = {}


def _now() -> datetime:
    return datetime.now(TZ)


def p95(xs: List[float]) -> float:
    s = sorted(xs)
    return s[max(0, math.ceil(0.95 * len(s)) - 1)]


def expect(job: str) -> Optional[Dict]:
    """這個工作的 P95 增量（MB）。單獨跑的次數夠就只看單獨跑的；次數不足回 None（不猜）。"""
    with _lock:
        rows = list(_hist.get(job) or ())
    alone = [d for d, shared in rows if not shared]
    xs = alone if len(alone) >= MIN_RUNS else [d for d, _ in rows]
    if len(xs) < MIN_RUNS:
        return None
    return {"p95": max(0.0, p95(xs)), "n": len(xs)}


def before(job: str, rss: Optional[float], limit: Optional[float], others: int = 0) -> Optional[Dict]:
    """工作送出時：記下預估。只查記憶體，不碰資料庫。"""
    if rss is None:
        return None
    with _lock:
        _st["seq"] += 1
        seq = _st["seq"]
    _load_async()
    pre = {"seq": seq, "others": others, "limit": limit, "p95": None, "pred": None, "fixed": None}
    e = expect(job)
    if e:
        pre["p95"] = e["p95"]
        if limit:
            line = limit * LINE_PCT / 100
            pre["pred"], pre["fixed"] = rss + e["p95"] >= line, rss >= limit * FIXED_PCT / 100
            if pre["pred"] and rss < line:
                logger.info(f"學習影子 記憶體：{job} 開跑前 {rss:.0f} MB，預估最多再吃 {e['p95']:.0f} MB，"
                            f"會超過 {line:.0f} MB（只記錄，照常執行）")
    return pre


def after(job: str, pre: Optional[Dict], b: Optional[float], a: Optional[float], secs: float, now: Optional[datetime] = None) -> None:
    """工作結束時：對答案並放進暫存，等 flush 一起寫。"""
    if pre is None or b is None or a is None:
        return
    now = now or _now()
    day, d, lim = now.strftime("%Y-%m-%d"), a - b, pre["limit"]
    real = (a >= lim * LINE_PCT / 100) if lim else None
    t: Dict[str, int] = {"runs": 1}
    if pre["p95"] is not None:
        t["est"] = 1
        t["cover"] = int(d <= pre["p95"])
    if pre["pred"] is not None and b < lim * LINE_PCT / 100:         # 開跑前就已經超過的沒有東西可猜，不算
        t["judged"], t["real"] = 1, int(real)
        for who, guess in (("l", pre["pred"]), ("f", pre["fixed"])):
            t[who + "_hit"], t[who + "_false"], t[who + "_miss"] = int(guess and real), int(guess and not real), int(real and not guess)
    with _lock:
        shared = int(pre["others"] > 0 or _st["seq"] != pre["seq"])
        cur = _tally.setdefault(day, {})
        for k, v in t.items():
            cur[k] = cur.get(k, 0) + v
        if time.monotonic() - _saved.get(job, -1e9) < SAVE_GAP or len(_buf) >= BUF_MAX or (job not in _hist and len(_hist) >= MAX_JOBS):
            return
        _saved[job] = time.monotonic()
        _hist.setdefault(job, deque(maxlen=_per_job())).append((d, shared))
        _buf.append({"job": str(job)[:80], "run_day": day, "run_at": now.strftime("%Y-%m-%d %H:%M:%S"),
                     "before_mb": round(b, 1), "after_mb": round(a, 1), "delta_mb": round(d, 1), "secs": round(secs, 1),
                     "shared": shared, "p95_mb": None if pre["p95"] is None else round(pre["p95"], 1),
                     "pred_over": _i(pre["pred"]), "fixed_over": _i(pre["fixed"]), "real_over": _i(real)})


def _i(v) -> Optional[int]:
    return None if v is None else int(v)


def _per_job() -> int:
    from . import learn_store
    return learn_store.RUN_PER_JOB


def load() -> None:
    """開機後讀一次舊紀錄。讀不到就維持未載入，下次再試；沒載入前不預估，也不影響記錄。"""
    from . import learn_store
    rows = learn_store.runs((_now() - timedelta(days=learn_store.RUN_KEEP_DAYS)).strftime("%Y-%m-%d"))
    with _lock:
        if _st["loaded"]:
            return
        new = {k: list(v) for k, v in _hist.items()}
        _hist.clear()
        for job, d, shared in rows:
            if job in _hist or len(_hist) < MAX_JOBS:
                _hist.setdefault(job, deque(maxlen=learn_store.RUN_PER_JOB)).append((d, shared))
        for job, v in new.items():
            _hist.setdefault(job, deque(maxlen=learn_store.RUN_PER_JOB)).extend(v)
        _st["loaded"] = True


def _load_async() -> None:
    with _lock:
        if _st["loaded"] or _st["loading"]:
            return
        _st["loading"] = True

    def _run():
        try:
            load()
        except Exception as e:
            logger.warning(f"工作記憶體紀錄無法讀取，稍後再試：{type(e).__name__}")
            time.sleep(60)
        finally:
            _st["loading"] = False
    threading.Thread(target=_run, daemon=True, name="jobmem-load").start()


def flush(now: Optional[datetime] = None) -> int:
    """每 10 分鐘由 mem_watch.flush_daily 呼叫：寫入暫存，每天清一次舊紀錄。沒寫成功就放回去，下次再寫。"""
    from . import learn_store
    now = now or _now()
    with _flush_lock:
        with _lock:
            rows, tal = list(_buf), {d: dict(v) for d, v in _tally.items()}
            _buf.clear()
            _tally.clear()
        try:
            if rows or tal:
                learn_store.add_runs(rows, tal)
        except Exception as e:
            with _lock:
                _buf[:0] = rows[:max(0, BUF_MAX - len(_buf))]
                for d, v in tal.items():
                    cur = _tally.setdefault(d, {})
                    for k, n in v.items():
                        cur[k] = cur.get(k, 0) + n
            logger.warning(f"工作記憶體紀錄沒存成功，下次再寫：{type(e).__name__}")
            return 0
        day = now.strftime("%Y-%m-%d")
        if _st["pruned"] != day:
            try:
                learn_store.prune((now - timedelta(days=learn_store.RUN_KEEP_DAYS)).strftime("%Y-%m-%d"),
                                  (now - timedelta(days=learn_store.DAILY_KEEP_DAYS)).strftime("%Y-%m-%d"))
                _st["pruned"] = day
            except Exception as e:
                logger.warning(f"學習紀錄清理失敗：{type(e).__name__}")
        return len(rows)


def top(n: int = 5) -> List[Dict]:
    """目前預估最吃記憶體的工作。"""
    with _lock:
        jobs = list(_hist)
    out = [dict(e, job=j) for j, e in ((j, expect(j)) for j in jobs) if e and e["p95"] >= 1]
    return sorted(out, key=lambda x: -x["p95"])[:n]


def reset() -> None:
    with _lock:
        _hist.clear()
        _saved.clear()
        _buf.clear()
        _tally.clear()
        _st.update({"loaded": True, "loading": False, "pruned": "", "seq": 0})
