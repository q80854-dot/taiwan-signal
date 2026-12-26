"""掃描期間的取樣剖析（只記錄，不改掃描程式）。預設關閉：環境變數 DATA_ENGINE_PROFILE=1 才啟用。

為什麼需要：12/24 三次盤後掃描，正式環境每檔約用 128 毫秒 CPU，沙箱量到自己的程式約 28 毫秒、Yahoo 套件每次呼叫約 8 毫秒，
差額沒有查證。這裡從外面量兩件事：
  ① 每條執行緒實際用掉多少 CPU（Linux /proc/self/task，核心記的，不是推估）→ 掃描執行緒 vs 其他背景工作
  ② 每 0.1 秒看一次每條執行緒停在哪個函式 → 時間花在等網路、等資料庫、固定停頓或計算
"""
import logging
import os
import sys
import threading
import time
from collections import Counter
from typing import Callable, Dict, Optional

logger = logging.getLogger(__name__)
EVERY = 0.1
MAX_SEC = 1800
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_busy = threading.Lock()


def enabled() -> bool:
    return os.environ.get("DATA_ENGINE_PROFILE", "").strip() == "1"


def _cpu_by_tid() -> Dict[int, float]:
    out, hz = {}, os.sysconf("SC_CLK_TCK")
    try:
        for t in os.listdir("/proc/self/task"):
            try:
                with open(f"/proc/self/task/{t}/stat") as f:
                    v = f.read().rsplit(")", 1)[1].split()
                out[int(t)] = (int(v[11]) + int(v[12])) / hz
            except (OSError, IndexError, ValueError):
                continue
    except OSError:
        pass
    return out


def _where(frame) -> tuple:
    """(最內層呼叫, 本專案最內層函式)。"""
    inner = f"{os.path.basename(frame.f_code.co_filename)}:{frame.f_code.co_name}"
    f = frame
    while f is not None:
        if f.f_code.co_filename.startswith(_ROOT):
            return inner, f"{os.path.basename(f.f_code.co_filename)}:{f.f_code.co_name}"
        f = f.f_back
    return inner, "（套件）"


def _group(name: str) -> str:
    return name.rstrip("0123456789").rstrip("_-") or name


def sample(running: Callable[[], bool], every: float = EVERY, max_sec: float = MAX_SEC) -> Dict:
    """running() 為真期間持續取樣，回傳彙總。"""
    me, t0 = threading.get_ident(), time.monotonic()
    c0, last, names = _cpu_by_tid(), {}, {}
    hits, inner_hits, n = Counter(), Counter(), 0
    while running() and time.monotonic() - t0 < max_sec:
        ts = {t.ident: t for t in threading.enumerate()}
        for t in ts.values():
            if t.native_id:
                names[t.native_id] = _group(t.name)
        for ident, fr in sys._current_frames().items():
            if ident == me or ident not in ts:
                continue
            inner, own = _where(fr)
            g = _group(ts[ident].name)
            hits[(g, own)] += 1
            inner_hits[(g, inner)] += 1
        for tid, v in _cpu_by_tid().items():      # 執行緒結束後就讀不到，隨時留最後一次的值
            last[tid] = v
        n += 1
        time.sleep(every)
    wall = time.monotonic() - t0
    cpu = Counter()
    for tid, v in last.items():
        cpu[names.get(tid, "（非 Python 執行緒）")] += max(0.0, v - c0.get(tid, 0.0))
    top = lambda c, k: [{"thread": g, "where": w, "thread_sec": round(v * wall / max(1, n), 1)} for (g, w), v in c.most_common(k)]
    return {"wall_sec": round(wall, 1), "samples": n, "cpu_sec": round(sum(cpu.values()), 1),
            "cpu_by_thread": {k: round(v, 1) for k, v in cpu.most_common(12)},
            "own_functions": top(hits, 25), "innermost": top(inner_hits, 25)}


def _run() -> Optional[Dict]:
    """取樣到掃描結束並存下結果；同時只有一份。"""
    from scanner import scanner
    try:
        at = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(time.time() + 8 * 3600))
        r = dict(sample(lambda: bool(scanner.is_scanning)), at=at)
        from state_store import store
        old = store.get_meta("engine_scan_profile", []) or []
        store.set_meta("engine_scan_profile", ([r] + old)[:10])
        logger.info(f"掃描剖析：{r['wall_sec']} 秒、CPU {r['cpu_sec']} 秒、各執行緒 {r['cpu_by_thread']}")
        return r
    except Exception as e:
        logger.warning(f"掃描剖析失敗：{e}")
        return None
    finally:
        _busy.release()


def quiet(record) -> bool:
    """日誌過濾：取樣排程每 10 秒的「開始／完成」（INFO）不寫，警告與錯誤照寫。"""
    a = record.args
    return not (record.levelno < logging.WARNING and isinstance(a, tuple) and a and getattr(a[0], "id", None) == "data_engine_prof")


def tick() -> bool:
    """排程每 10 秒叫一次，立刻返回：有掃描在跑、還沒有人在取樣，就另開一條執行緒取樣。
    不可在排程工作裡直接取樣——會占住排程執行緒整場掃描，並觸發「上一輪還沒結束」告警。"""
    from scanner import scanner
    if not enabled() or not scanner.is_scanning or not _busy.acquire(blocking=False):
        return False
    try:
        threading.Thread(target=_run, name="ScanProfiler", daemon=True).start()
        return True
    except Exception:
        _busy.release()
        raise
