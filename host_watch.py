"""主機處理器控管（2026-12-31 站主：從程式碼降低主機用量並加上控管，不加購主機）。

1. 處理器用量：每分鐘由 mem_watch.tick 讀一次本程序用掉的處理器時間，算出目前值與今日高點；上限讀容器設定（cgroup）。
2. busy()：處理器連續兩分鐘接近上限，或同時處理中的網頁請求很多時回 True；會自己再跑的補抓、盤點這次先不跑。
   同一項最多連續讓 DEFER_MAX 秒，之後照跑。掃描、報告、訊號、行情都不經過這裡。
3. settle()：把長駐物件移出垃圾回收的檢查範圍，並請系統收回閒置記憶體。掃描每批結束都會整個回收一次，
   長駐物件越多、那一下停頓越久，網頁請求也跟著停。

只讀 /proc 與 cgroup，不碰資料。本模組不可 import app。
"""
import gc
import logging
import os
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Dict, Optional

logger = logging.getLogger(__name__)

BUSY_PCT = 85          # 占處理器上限比例
BUSY_WEB = 8           # 同時處理中的網頁請求（gunicorn 共 12 條執行緒）
DEFER_MAX = 1800.0     # 同一項工作最多連續讓這麼久
_TPE = timezone(timedelta(hours=8))
_lock = threading.Lock()
_cpu = {"t": None, "used": 0.0, "now": None, "high": 0, "day": "", "peak": 0.0, "peak_at": None}
_web = {"n": 0}
_tls = threading.local()
_defer: Dict[str, float] = {}
STATS = {"deferred": 0}
_sweeps = []            # settle() 之前先做的清理（由排程模組登記）


def cpu_limit() -> Optional[float]:
    """容器可用的處理器顆數（cgroup v2、v1）。讀不到或沒有上限回 None。"""
    try:
        with open("/sys/fs/cgroup/cpu.max") as f:
            q, p = f.read().split()[:2]
        return None if q == "max" else int(q) / int(p)
    except (OSError, ValueError):
        pass
    try:
        with open("/sys/fs/cgroup/cpu/cpu.cfs_quota_us") as f:
            q = int(f.read())
        with open("/sys/fs/cgroup/cpu/cpu.cfs_period_us") as f:
            p = int(f.read())
        return q / p if q > 0 and p > 0 else None
    except (OSError, ValueError):
        return None


def sample(now: Optional[float] = None, used: Optional[float] = None) -> Optional[float]:
    """每分鐘呼叫一次：這段時間平均用了幾顆處理器。第一次呼叫只記起點，回 None。"""
    now = time.time() if now is None else now
    used = time.process_time() if used is None else used
    lim = cpu_limit() or 1.0
    with _lock:
        t0, u0 = _cpu["t"], _cpu["used"]
        if t0 is not None and now - t0 < 10:             # 間隔太短，數字沒有代表性
            return _cpu["now"]
        _cpu.update(t=now, used=used)
        if t0 is None:
            return None
        v = _cpu["now"] = max(0.0, (used - u0) / (now - t0))
        _cpu["high"] = _cpu["high"] + 1 if v / lim * 100 >= BUSY_PCT else 0
        at = datetime.fromtimestamp(now, _TPE)
        if at.strftime("%Y-%m-%d") != _cpu["day"]:
            _cpu.update(day=at.strftime("%Y-%m-%d"), peak=0.0, peak_at=None)
        if v >= _cpu["peak"]:
            _cpu.update(peak=v, peak_at=at.strftime("%H:%M"))
        return v


def web_enter() -> None:
    if getattr(_tls, "on", False):
        return
    _tls.on = True
    with _lock:
        _web["n"] += 1


def web_leave() -> None:
    if not getattr(_tls, "on", False):
        return
    _tls.on = False
    with _lock:
        _web["n"] -= 1


def busy() -> bool:
    return _cpu["high"] >= 2 or _web["n"] >= BUSY_WEB


def defer(name: str) -> bool:
    """會自己再跑的背景工作開始前問一次：主機忙就回 True（這次不跑）。連續讓超過 DEFER_MAX 就照跑。"""
    if not busy():
        _defer.pop(name, None)
        return False
    if time.time() - _defer.setdefault(name, time.time()) >= DEFER_MAX:
        _defer.pop(name, None)
        return False
    STATS["deferred"] += 1
    logger.info(f"主機忙碌，本次先不跑：{name}（處理器 {_cpu['now'] or 0:.2f} 顆，處理中請求 {_web['n']} 個）")
    return True


def on_settle(fn) -> None:
    if fn not in _sweeps:
        _sweeps.append(fn)


def settle() -> None:
    """開機預熱完成後與每 30 分鐘各一次：完整回收一次、歸還閒置記憶體，再把留下來的物件移出檢查範圍。
    先解除上一次的範圍再回收，所以放掉的快取照樣收得回來。"""
    for fn in list(_sweeps):
        try:
            fn()
        except Exception as e:
            logger.warning(f"host_watch.settle: 清理失敗 {type(e).__name__}")
    try:
        import mem_watch
        gc.unfreeze()
        gc.collect()
        mem_watch.trim(force=True)
        gc.freeze()
    except Exception as e:
        logger.warning(f"host_watch.settle: {type(e).__name__}")


def describe() -> Dict:
    lim = cpu_limit()
    with _lock:
        c = dict(_cpu)
    r = (lambda v: round(v, 2) if v is not None else None)
    today = datetime.now(_TPE).strftime("%Y-%m-%d") == c["day"]
    return {"cores": r(c["now"]), "limit_cores": r(lim), "pct": round(c["now"] / lim * 100, 1) if c["now"] is not None and lim else None,
            "peak_cores": r(c["peak"]) if today and c["peak_at"] else None, "peak_at": c["peak_at"] if today else None,
            "web_active": _web["n"], "busy": busy(), "deferred": STATS["deferred"]}
