"""寫入當下就檢查 K 棒是否合理（2026-12-27）。只記錄：不擋寫入、不改數字；規則與 audit.BAR_RULES 相同（有測試比對）。

每天的盤點（audit）只知道「資料庫現在有幾根不合理」，不知道是哪個來源、什麼時候寫進來的；這裡在寫入時就記下來。
同一根同一個問題只算一次；記憶體先收，定期寫進 meta，網站重啟最多少掉幾分鐘的紀錄。"""
import logging
import math
import threading
import time
from collections import deque
from datetime import datetime, timedelta, timezone
from typing import Dict, List

logger = logging.getLogger(__name__)
KEY = "bar_watch"
KEEP = 60                    # 明細留幾筆
KEEP_DAYS = 30               # 每日計數留幾天
SEEN_MAX = 20_000
_TPE = timezone(timedelta(hours=8))
_lock = threading.Lock()
_flush_lock = threading.Lock()
_seen: set = set()
_new: deque = deque(maxlen=KEEP)
_cnt: Dict[str, Dict[str, int]] = {}      # 台北日期 → {來源: 根數}
_last_flush = 0.0


def _v(x):
    try:
        f = float(x)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def problems(b: Dict) -> List[str]:
    o, h, lo, c, v = (_v(b.get(k)) for k in ("open", "high", "low", "close", "volume"))
    out = []
    if h is not None and lo is not None and h < lo:
        out.append("最高價低於最低價")
    if c is not None and ((h is not None and c > h) or (lo is not None and c < lo)):
        out.append("收盤價在高低價之外")
    if o is not None and ((h is not None and o > h) or (lo is not None and o < lo)):
        out.append("開盤價在高低價之外")
    if any(x is not None and x <= 0 for x in (o, h, lo, c)):
        out.append("價格為 0 或負數")
    if None in (o, h, lo, c):
        out.append("價格缺值")
    if v is None or v < 0:
        out.append("成交量為負或缺值")
    return out


def check(ticker: str, tf_key: str, bars: List[Dict]) -> int:
    """由 state_store.upsert_ohlcv_bars 呼叫；絕不丟例外、不做任何資料庫動作。回傳這次新記的根數。"""
    n = 0
    try:
        today = datetime.now(_TPE).strftime("%Y-%m-%d")
        for b in bars:
            p = problems(b)
            if str(b.get("date") or "")[:10] > today:                       # 12/30：未來日期原本沒有記到
                p = p + ["日期在未來"]
            if not p:
                continue
            key = (ticker, tf_key, str(b.get("date"))[:10 if tf_key == "daily" else 16], "|".join(p))   # 小時 K 同一天有好幾根
            now = datetime.now(_TPE)
            with _lock:
                if key in _seen:
                    continue
                if len(_seen) >= SEEN_MAX:
                    _seen.clear()
                _seen.add(key)
                src = str(b.get("source") or "沒有標示來源")
                _new.append({"code": str(ticker).split(".")[0], "tf": tf_key, "date": key[2], "why": p, "source": src,
                             "at": now.isoformat(timespec="seconds"),
                             "v": [_v(b.get(k)) for k in ("open", "high", "low", "close", "volume")]})
                d = _cnt.setdefault(now.strftime("%Y-%m-%d"), {})
                d[src] = d.get(src, 0) + 1
            n += 1
        if n:
            logger.warning(f"K 棒不合理 {ticker}/{tf_key}：{n} 根（只記錄，照常寫入）")
    except Exception as e:
        logger.debug(f"barwatch: {type(e).__name__}")
    return n


def _merge(old: Dict, new: List[Dict], cnt: Dict[str, Dict[str, int]]) -> Dict:
    """重複的不再加一次：網站重啟後會重新看到同一根，靠明細裡的鍵擋掉。"""
    k = lambda x: (x["code"], x["tf"], x["date"], "|".join(x["why"]))
    items = [x for x in (old.get("items") or []) if isinstance(x, dict)]
    have = {k(x) for x in items}
    days = {d: dict(v) for d, v in (old.get("days") or {}).items()}
    cnt = {d: dict(v) for d, v in cnt.items()}
    for x in new:
        if k(x) in have:                                      # 上次已經記過
            c = cnt.get(x["at"][:10], {})
            if c.get(x["source"], 0) > 0:
                c[x["source"]] -= 1
        else:
            items.append(x)
            have.add(k(x))
    for d, v in cnt.items():
        t = days.setdefault(d, {})
        for s, n in v.items():
            if n:
                t[s] = t.get(s, 0) + n
    lo = (datetime.now(_TPE) - timedelta(days=KEEP_DAYS)).strftime("%Y-%m-%d")      # 照日期淘汰，不是留最近 30 個有紀錄的日子
    days = {d: days[d] for d in sorted(days) if d > lo and days[d]}
    return {"items": sorted(items, key=lambda x: x["at"])[-KEEP:], "days": days}


def flush(store=None, force: bool = False) -> bool:
    global _last_flush
    with _flush_lock:
        with _lock:
            if not _cnt or (not force and time.time() - _last_flush < 60):
                return False
            new, cnt = list(_new), {d: dict(v) for d, v in _cnt.items()}
            _new.clear()
            _cnt.clear()
        ok = False
        try:
            if store is None:
                from state_store import store
            st, old = store.read_meta(KEY)
            if st != "error":
                ok = bool(store.set_meta(KEY, _merge(old or {}, new, cnt)))
        except Exception as e:
            logger.warning(f"barwatch.flush: {type(e).__name__}")
        if ok:
            _last_flush = time.time()
        else:                                                 # 沒寫成功就放回去，下次再寫
            with _lock:
                keep = new + list(_new)
                _new.clear()
                _new.extend(keep)
                for d, v in cnt.items():
                    t = _cnt.setdefault(d, {})
                    for s, n in v.items():
                        t[s] = t.get(s, 0) + n
        return ok


def snapshot(store=None) -> Dict:
    """已寫入的加上還在記憶體的；讀不到標 error。"""
    if store is None:
        from state_store import store
    with _flush_lock:                                         # 不和 flush 交錯：它清空記憶體、還沒寫完時讀會少一批
        st, old = store.read_meta(KEY)
        if st == "error":
            return {"error": True}
        with _lock:
            new, cnt = list(_new), {d: dict(v) for d, v in _cnt.items()}
    m = _merge(old or {}, new, cnt)
    by: Dict[str, int] = {}
    for v in m["days"].values():
        for s, n in v.items():
            by[s] = by.get(s, 0) + n
    return {"total": sum(by.values()), "by_source": sorted(by.items(), key=lambda x: -x[1]),
            "items": list(reversed(m["items"]))[:12]}
