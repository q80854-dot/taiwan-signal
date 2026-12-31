"""網站可用率（2026-12-31，站主驗收標準第 1 項）：近 30 天 99.9%。

排程器每分鐘呼叫一次 tick()，把「這一分鐘程式有在運作、資料庫也寫得進去」記成一個位元，按日、按程序各存一份；
讀的時候把同一天所有程序的紀錄合起來（換版時新舊程序會重疊，合起來才不會重複算）。
沒有記到的分鐘一律算不可用。限制照實寫：不到一分鐘的中斷可能看不到；平台或網路出問題、程式自己卻還活著時，這裡看不出來，要靠站外監控補。
只寫 meta，不碰其他資料表。本模組不可 import app。
"""
import logging
import os
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Dict, Optional

logger = logging.getLogger(__name__)
_TPE = timezone(timedelta(hours=8))
PREFIX = "up_day:"
KEEP_DAYS = 40
SLOW_S = 10                  # 等了這麼久才寫進去，表示那一分鐘資料庫其實沒有回應，不算可用
_PROC = f"{os.getpid()}-{int(time.time())}"
_lock = threading.Lock()
_mine = {"d": "", "bits": 0, "pruned": ""}


def tick(now: Optional[datetime] = None, store=None) -> bool:
    now = (now or datetime.now(_TPE)).astimezone(_TPE)
    d = now.strftime("%Y-%m-%d")
    if store is None:
        from state_store import store
    with _lock:
        if _mine["d"] != d:
            _mine.update(d=d, bits=0)
        _mine["bits"] |= 1 << (now.hour * 60 + now.minute)
        bits = _mine["bits"]
        prune = _mine["pruned"] != d
    t = time.monotonic()
    ok = store.set_meta(f"{PREFIX}{d}:{_PROC}", {"date": d, "b": format(bits, "x")})
    # 寫不進去或等太久才寫進去的那一分鐘不算；記憶體裡拿掉，下一分鐘寫入時一起更正
    if not ok or time.monotonic() - t > SLOW_S:
        with _lock:
            if _mine["d"] == d:
                _mine["bits"] &= ~(1 << (now.hour * 60 + now.minute))
        return False
    if prune:
        try:
            store.prune_meta_prefix(PREFIX, KEEP_DAYS)
            _mine["pruned"] = d
        except Exception as e:
            logger.warning(f"uptime prune: {type(e).__name__}")
    return True


def history(days: int = 30, now: Optional[datetime] = None, store=None) -> Dict:
    """近 days 天。起點是第一筆紀錄的那一分鐘，終點是上一分鐘。讀不到就丟例外（呼叫端寫無法讀取，不當成 0）。"""
    if store is None:
        from state_store import store
    now = (now or datetime.now(_TPE)).astimezone(_TPE)
    today, lo = now.strftime("%Y-%m-%d"), (now.date() - timedelta(days=days - 1)).isoformat()
    st, rows = store.list_meta_prefix(PREFIX)
    if st != "ok":
        raise RuntimeError("可用率紀錄無法讀取")
    got: Dict[str, int] = {}
    for v in rows.values():
        if isinstance(v, dict) and lo <= str(v.get("date") or "") <= today:
            got[v["date"]] = got.get(v["date"], 0) | int(v.get("b") or "0", 16)
    got = {d: b for d, b in got.items() if b}
    if not got:
        return {"since": None, "total": 0, "up": 0, "down": 0, "days": []}
    first, out = min(got), []
    d = datetime.fromisoformat(first).date()
    while d.isoformat() <= today:
        k, b = d.isoformat(), got.get(d.isoformat(), 0)
        a = (b & -b).bit_length() - 1 if k == first else 0
        z = now.hour * 60 + now.minute if k == today else 1440
        total = max(0, z - a)
        up = bin((b >> a) & ((1 << total) - 1)).count("1")
        out.append({"date": k, "total": total, "up": up, "down": total - up})
        d += timedelta(days=1)
    t, u = sum(x["total"] for x in out), sum(x["up"] for x in out)
    return {"since": first, "total": t, "up": u, "down": t - u, "days": out}
