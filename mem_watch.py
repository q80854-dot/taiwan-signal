"""記憶體量測（2026-12-09，站主核准「記憶體與載入速度改善規劃」第 0 步：先量清楚，不改任何行為）。

1. rss_mb()／container_limit_mb()：目前常駐記憶體、容器上限（cgroup），健檢門檻改用「占上限比例」。
2. 排程工作記憶體增量：每個工作開始與結束各讀一次 RSS，增加 ≥ DELTA_LOG_MB 就寫日誌並記入近期清單。
   多個工作同時跑時增量會互相疊加，清單是「可疑名單」，不是精確歸因。
3. 請求記憶體增量：同上，記錄單一請求期間增加 ≥ DELTA_LOG_MB 的路徑（不記查詢字串與使用者）。
4. cache_inventory()：本專案模組層級的字典／清單快取筆數與估計大小（會員模組不列入）。

只讀 /proc 與 cgroup、只記日誌，不改任何資料與行為。本模組不可 import app。
"""
import logging
import os
import sys
import threading
import time
from collections import deque
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)

DELTA_LOG_MB = 20            # 單一工作／請求期間 RSS 增加達此值才記錄
WARN_PCT, FAIL_PCT = 60, 80  # 健檢：占容器上限比例
_TPE = timezone(timedelta(hours=8))
_DIR = os.path.dirname(os.path.abspath(__file__))
_lock = threading.Lock()
_recent: deque = deque(maxlen=100)          # 近期增量紀錄
_job_start: Dict[tuple, float] = {}
_peak = {"mb": 0.0, "at": None}


def rss_mb() -> Optional[float]:
    """目前常駐記憶體（MB）。讀不到回 None。"""
    try:
        with open("/proc/self/status") as f:
            for ln in f:
                if ln.startswith("VmRSS:"):
                    v = int(ln.split()[1]) / 1024
                    if v > _peak["mb"]:
                        _peak["mb"], _peak["at"] = v, datetime.now(_TPE).strftime("%m/%d %H:%M")
                    return v
    except Exception:
        return None
    return None


def container_limit_mb() -> Optional[float]:
    """容器記憶體上限（MB）。依序：環境變數 MEMORY_LIMIT_MB、cgroup v2、cgroup v1；讀不到或「無上限」回 None。"""
    env = os.environ.get("MEMORY_LIMIT_MB")
    if env:
        try:
            v = float(env)
            if v > 0:
                return v
        except ValueError:
            pass
    for p in ("/sys/fs/cgroup/memory.max", "/sys/fs/cgroup/memory/memory.limit_in_bytes"):
        try:
            with open(p) as f:
                s = f.read().strip()
        except Exception:
            continue
        if not s or s == "max":
            continue
        try:
            b = int(s)
        except ValueError:
            continue
        if 0 < b < (1 << 50):                    # cgroup v1「無上限」是接近 2^63 的數字
            return b / (1024 * 1024)
    return None


def level(rss: Optional[float], limit: Optional[float]) -> str:
    """健檢等級：占上限 ≥ 80% fail、≥ 60% warn；上限不明時回 unknown（不用固定 MB 門檻猜）。"""
    if rss is None:
        return "unknown"
    if not limit:
        return "unknown"
    pct = rss / limit * 100
    return "fail" if pct >= FAIL_PCT else ("warn" if pct >= WARN_PCT else "ok")


def describe() -> Dict:
    rss, lim = rss_mb(), container_limit_mb()
    return {"rss_mb": round(rss) if rss is not None else None,
            "limit_mb": round(lim) if lim else None,
            "pct": round(rss / lim * 100, 1) if (rss is not None and lim) else None,
            "peak_mb": round(_peak["mb"]) if _peak["mb"] else None, "peak_at": _peak["at"],
            "level": level(rss, lim)}


def _record(kind: str, name: str, before: Optional[float], after: Optional[float], secs: float):
    if before is None or after is None:
        return
    d = after - before
    if d < DELTA_LOG_MB:
        return
    rec = {"at": datetime.now(_TPE).strftime("%m/%d %H:%M:%S"), "kind": kind, "name": str(name)[:80],
           "before_mb": round(before), "after_mb": round(after), "delta_mb": round(d), "secs": round(secs, 1)}
    with _lock:
        _recent.append(rec)
    logger.info(f"記憶體增量 {kind}={rec['name']} +{rec['delta_mb']} MB（{rec['before_mb']}→{rec['after_mb']} MB，"
                f"{rec['secs']} 秒；同時段其他工作也可能有貢獻）")


# ── 排程工作 ──
def on_job_submitted(event):
    try:
        key = (getattr(event, "job_id", "?"), str(getattr(event, "scheduled_run_times", "") or ""))
        r = rss_mb()
        if r is not None:
            with _lock:
                _job_start[key] = (r, time.time())
                if len(_job_start) > 500:                  # 異常時別讓這張表自己變大
                    for k in list(_job_start)[:250]:
                        _job_start.pop(k, None)
    except Exception:
        pass


def on_job_done(event):
    try:
        jid = getattr(event, "job_id", "?")
        with _lock:
            # 送出事件記的是 scheduled_run_times（清單），完成事件只有 scheduled_run_time：以工作 ID 取最早的一筆
            keys = [k for k in _job_start if k[0] == jid]
            v = _job_start.pop(keys[0], None) if keys else None
        if v:
            _record("job", jid, v[0], rss_mb(), time.time() - v[1])
    except Exception:
        pass


# ── 請求 ──
_tls = threading.local()


def before_request():
    try:
        _tls.v = (rss_mb(), time.time())
    except Exception:
        _tls.v = None


def after_request(path: str):
    try:
        v = getattr(_tls, "v", None)
        _tls.v = None
        if v:
            _record("request", path, v[0], rss_mb(), time.time() - v[1])
    except Exception:
        pass


def recent(n: int = 10) -> List[Dict]:
    with _lock:
        return list(_recent)[-n:][::-1]


# ── 快取清單 ──
_NODE_PER_CONTAINER = 20_000     # 每個容器最多走訪的物件數（超過就依已走訪比例推估）
_NODE_TOTAL = 120_000            # 一次清點全部容器的總上限（避免清點本身吃記憶體、卡住 GIL）


def _approx_size(obj, seen: set, budget: List[int]) -> int:
    """估計物件大小（位元組）。走訪物件數有上限（budget）；DataFrame／ndarray 用本身的計算。"""
    if budget[0] <= 0:
        return 0
    oid = id(obj)
    if oid in seen:
        return 0
    seen.add(oid)
    budget[0] -= 1
    try:
        t = type(obj).__name__
        if t == "DataFrame":
            return int(obj.memory_usage(index=True, deep=False).sum())
        if t == "Series":
            return int(obj.memory_usage(index=True, deep=False))
        if t == "ndarray":
            return int(obj.nbytes)
        s = sys.getsizeof(obj)
        if isinstance(obj, dict):
            for k, v in list(obj.items()):
                if budget[0] <= 0:
                    break
                s += _approx_size(k, seen, budget) + _approx_size(v, seen, budget)
        elif isinstance(obj, (list, tuple, set, frozenset, deque)):
            for v in list(obj):
                if budget[0] <= 0:
                    break
                s += _approx_size(v, seen, budget)
        return s
    except Exception:
        return 0


def _container_size(val, seen: set, budget: List[int]):
    """容器大小：逐項估，走訪額度用完就依「已估項數／總項數」比例推估。回傳 (位元組, 是否為推估)。"""
    items = list(val.items()) if isinstance(val, dict) else list(val)
    total, done = sys.getsizeof(val), 0
    for it in items:
        if budget[0] <= 0:
            break
        total += _approx_size(it, seen, budget) if not isinstance(val, dict) else (
            _approx_size(it[0], seen, budget) + _approx_size(it[1], seen, budget))
        done += 1
    if done < len(items) and done > 0:
        return int(total * len(items) / done), True
    return total, done < len(items)


_INV = {"at": 0.0, "data": None}
_INV_LOCK = threading.Lock()


def cache_inventory(top: int = 12, max_age: float = 60.0) -> List[Dict]:
    """本專案模組層級容器（字典、清單、deque…）的筆數與估計大小，由大到小。結果快取 max_age 秒。
    會員相關模組不列入（每人自選股等內容與筆數都不對外，站主也不看）。"""
    now = time.time()
    if _INV["data"] is not None and now - _INV["at"] < max_age:
        return _INV["data"][:top]
    if not _INV_LOCK.acquire(blocking=False):          # 已有人在清點：回上一份（可能是空的），不重複計算
        return (_INV["data"] or [])[:top]
    try:
        rows, seen, total = [], set(), [_NODE_TOTAL]
        for mname, mod in list(sys.modules.items()):
            f = getattr(mod, "__file__", None) or ""
            if not f.startswith(_DIR) or "/venv/" in f or "/tests/" in f or "site-packages" in f:
                continue
            base = mname.rsplit(".", 1)[-1]
            if base.startswith("members") or base == "mem_watch":
                continue
            cands = []
            for attr, val in list(vars(mod).items()):
                if attr.startswith("__"):
                    continue
                if isinstance(val, (dict, list, deque, set)):
                    cands.append((attr, val))
                elif (getattr(type(val), "__module__", "") == mname and not isinstance(val, type)
                      and hasattr(val, "__dict__")):
                    # 本模組自己的單例物件（例如 scanner.scanner）：清點它身上的字典／清單屬性
                    for a2, v2 in list(vars(val).items()):
                        if isinstance(v2, (dict, list, deque, set)):
                            cands.append((f"{attr}.{a2}", v2))
            for attr, val in cands:
                try:
                    n = len(val)
                except Exception:
                    continue
                if n == 0:
                    continue
                budget = [min(_NODE_PER_CONTAINER, max(total[0], 0))]
                start = budget[0]
                try:
                    size, est = _container_size(val, seen, budget)
                except Exception:
                    continue
                total[0] -= start - budget[0]
                rows.append({"name": f"{mname}.{attr}", "n": n, "mb": round(size / 1048576, 2), "estimated": est})
        seen.clear()
        rows.sort(key=lambda r: r["mb"], reverse=True)
        _INV.update(at=now, data=rows)
        return rows[:top]
    finally:
        _INV_LOCK.release()


def log_summary():
    """排程每 30 分鐘呼叫：記一行記憶體概況＋前五大快取，供事後比對記憶體曲線。"""
    try:
        d = describe()
        inv = cache_inventory(top=5, max_age=0)
        tops = "、".join(f"{r['name']} {r['n']} 筆約 {r['mb']} MB" for r in inv) or "—"
        logger.info(f"記憶體概況 rss={d['rss_mb']} MB 上限={d['limit_mb']} MB 占比={d['pct']}% "
                    f"開機後最高={d['peak_mb']} MB（{d['peak_at']}）｜前五大快取：{tops}")
    except Exception as e:
        logger.warning(f"記憶體概況失敗：{e}")
