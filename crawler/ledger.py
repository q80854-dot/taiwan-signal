"""抓取紀錄（記憶體內 ring buffer，常駐只有幾十 KB）。

- note(item, source, status, ...)：記一次結果。status：ok／empty（尚未公布、假日）／blocked（被站方驗證擋下）／
  bad（內容不對：HTML、欄位對不上）／error（逾時、連線、HTTP 錯誤）／stale（只拿到舊日期）。
- track(item, source)：with 區塊，期間列在「處理中」。
- event(kind, text)：學習與狀態變化紀錄（給站主看）。
- diagnose(...)：產生診斷包（去敏的失敗樣本前 2 KB），存資料庫 meta「crawler_diag」最多 50 份。
每個函式都吞掉自己的錯誤：紀錄失敗絕不影響抓取本身。
"""
import contextlib
import itertools
import logging
import threading
import time
from collections import deque
from typing import Dict, Optional

logger = logging.getLogger(__name__)

RING = 30            # 每個「資料×來源」保留最近 30 次
MAX_PAIRS = 120      # 最多記 120 組（登錄表約 23 項×最多 4 來源；超過就不再新增，防止記憶體無上限）
EVENTS = 60          # 學習／狀態變化紀錄最多 60 則
DIAG_MAX = 50        # 診斷包最多 50 份（存資料庫）
STATUSES = ("ok", "empty", "blocked", "bad", "error", "stale", "invalid")

_lock = threading.Lock()
_rings: Dict[tuple, deque] = {}
_last: Dict[str, Dict] = {}            # item → 最後一筆（含來源）
_inflight: Dict[int, Dict] = {}
_events: deque = deque(maxlen=EVENTS)
_seq = itertools.count(1)

# 失敗學習簿（12/25 站主：「每一次的失敗都是優化的關鍵」）：每個「資料×來源×原因」累計次數、出現的日期（最近 14 天）、
# 第一次與最近一次的時間與錯誤。存資料庫 meta「crawler_failbook」，重開機不會忘；最多 200 筆、每 2 分鐘最多寫一次。
FAIL_KINDS = ("blocked", "bad", "error", "empty", "stale", "invalid")
FAILBOOK_MAX = 200
FAIL_DAYS = 14
_FLUSH_GAP = 120.0
_fb = {"loaded": False, "v": {}, "dirty": False, "flushed": 0.0}


def _now() -> float:
    return time.time()


def note(item: str, source: str, status: str, as_of: Optional[str] = None, ms: Optional[float] = None,
         err: Optional[str] = None) -> None:
    try:
        if status not in STATUSES:
            status = "error"
        key = (str(item), str(source))
        rec = {"at": _now(), "status": status, "as_of": as_of, "ms": round(ms, 1) if ms is not None else None,
               "err": _scrub(err)[:160] if err else None}
        with _lock:
            ring = _rings.get(key)
            if ring is None:
                if len(_rings) >= MAX_PAIRS:
                    return
                ring = _rings[key] = deque(maxlen=RING)
            prev = ring[-1]["status"] if ring else None
            ring.append(rec)
            _last[str(item)] = dict(rec, source=str(source))
        if status in FAIL_KINDS:
            _fail(str(item), str(source), status, rec)
        try:
            from . import history, registry
            srcs = registry.get(item).get("sources") or []
            history.on_note(str(item), str(source), status, rec, srcs[0]["id"] if srcs else None,
                            registry.source_name(item, source))
        except Exception:
            pass
        if prev is not None and prev != status and (status in ("blocked", "bad") or prev in ("blocked", "bad")):
            from . import registry
            event("source", f"{registry.get(item).get('name', item)}／{registry.source_name(item, source)}："
                             f"{_ZH.get(prev, prev)} → {_ZH.get(status, status)}")
    except Exception:
        pass


def _tpe_day(t: float) -> str:
    return time.strftime("%Y-%m-%d", time.gmtime(t + 8 * 3600))


_fb_load_lock = threading.Lock()


def _read(store, key: str):
    from .history import read
    return read(store, key)


def _fb_ensure() -> None:
    """第一次讀資料庫放在共用鎖外（12/26 健檢：避免資料庫慢時卡住所有抓取紀錄）。"""
    if _fb["loaded"]:
        return
    with _fb_load_lock:
        if _fb["loaded"]:
            return
        try:
            from state_store import store
            v = _read(store, "crawler_failbook") or {}
            v = dict(v) if isinstance(v, dict) else {}
            err = False
        except Exception:
            v, err = {}, True
        with _lock:
            if not _fb["loaded"]:
                _fb["v"] = v
                if err:
                    _fb["load_err"] = True
                _fb["loaded"] = True


def _fb_load() -> Dict:
    if not _fb["loaded"]:
        try:
            from state_store import store
            v = _read(store, "crawler_failbook") or {}
            _fb["v"] = dict(v) if isinstance(v, dict) else {}
        except Exception:
            _fb["v"] = {}
            _fb["load_err"] = True            # 讀不到：寫回前先合併舊紀錄，不讓空資料蓋掉（Codex 12/25）
        _fb["loaded"] = True
    return _fb["v"]


def _fb_merge(old: Dict) -> None:
    """啟動時沒讀到的舊紀錄併進記憶體（呼叫端持有 _lock）：同一筆次數相加、首次取較早、發生日合併（1/1 審查）。"""
    book = _fb["v"]
    for k, o in old.items():
        if not isinstance(o, dict):
            continue
        e = book.get(k)
        if e is None:
            book[k] = o
            continue
        days = {x for c in (o, e) for x in (c.get("days") or []) if isinstance(x, str)}
        firsts = [c["first"] for c in (o, e) if c.get("first")]
        book[k] = {**o, **e, "n": int(o.get("n") or 0) + int(e.get("n") or 0), "days": sorted(days)[-FAIL_DAYS:],
                   **({"first": min(firsts)} if firsts else {})}
    for k in sorted(book, key=lambda x: float((book[x] or {}).get("last") or 0))[:max(0, len(book) - FAILBOOK_MAX)]:
        book.pop(k, None)


def _fail(item: str, source: str, kind: str, rec: Dict) -> None:
    try:
        _fb_ensure()
        with _lock:
            book = _fb_load()
            k = f"{item}|{source}|{kind}"
            e = book.get(k)
            if e is None:
                if len(book) >= FAILBOOK_MAX:
                    # ★ 12/26 健檢：滿了原本直接不記，新類型的故障永遠不會變成事件；改為淘汰最久沒再發生的一筆
                    old = min(book, key=lambda x: float((book[x] or {}).get("last") or 0))
                    book.pop(old, None)
                e = book[k] = {"n": 0, "first": rec["at"], "days": []}
            e["n"] = int(e.get("n") or 0) + 1
            e["last"] = rec["at"]
            if rec.get("err"):
                e["err"] = rec["err"]
            d = _tpe_day(rec["at"])
            days = [x for x in (e.get("days") or []) if isinstance(x, str)]
            if d not in days:
                days.append(d)
            e["days"] = days[-FAIL_DAYS:]
            _fb["dirty"] = True
        flush()
    except Exception:
        pass


def note_failure_only(item: str, source: str, kind: str, err: str = "") -> None:
    """只記進失敗學習簿、不進抓取紀錄（例：排程校驗發現數字對不上）。同一筆一小時內只累計一次，避免每 10 分鐘的檢查灌次數。"""
    try:
        _fb_ensure()
        with _lock:
            e = _fb_load().get(f"{item}|{source}|{kind}")
            if e and _now() - float(e.get("last") or 0) < 3600:
                return
        _fail(str(item), str(source), kind, {"at": _now(), "err": _scrub(err)[:160] if err else None})
    except Exception:
        pass


def flush(force: bool = False) -> None:
    """把失敗學習簿與每日紀錄寫回資料庫（各自有變動、且距上次超過 2 分鐘；force 時不等）。"""
    data = None
    try:
        from . import tally
        tally.flush(force)
    except Exception:
        pass
    try:
        with _lock:
            if _fb["dirty"] and (force or _now() - _fb["flushed"] >= _FLUSH_GAP):
                data = {k: dict(v) for k, v in _fb["v"].items()}
                _fb["dirty"], _fb["flushed"] = False, _now()
        if data is not None:
            from state_store import store
            if _fb.get("load_err"):
                old = _read(store, "crawler_failbook")
                with _lock:
                    if _fb.get("load_err"):
                        _fb_merge(old if isinstance(old, dict) else {})
                        _fb["load_err"] = False
                    data = {k: dict(v) for k, v in _fb["v"].items()}
            if store.set_meta("crawler_failbook", data) is False:
                raise RuntimeError("寫入失敗")
    except Exception as e:
        if data is not None:
            with _lock:
                _fb["dirty"] = True              # 沒寫成功：下一輪再寫，不丟紀錄（Codex 12/25）
        logger.debug(f"crawler failbook flush: {e}")
    try:
        from . import history
        history.flush(force)
    except Exception as e:
        logger.debug(f"crawler history flush: {e}")
    try:
        from . import speed
        speed.flush(force)
    except Exception as e:
        logger.debug(f"crawler speed flush: {e}")
    try:
        from . import shapes
        shapes.flush(force)
    except Exception as e:
        logger.debug(f"crawler shapes flush: {e}")


def failbook() -> Dict:
    _fb_ensure()
    with _lock:
        return {k: dict(v) for k, v in _fb_load().items()}


_ZH = {"ok": "正常", "empty": "尚未公布", "blocked": "被站方驗證擋下", "bad": "內容不對", "error": "失敗", "stale": "只拿到舊資料",
       "invalid": "校驗不通過"}


@contextlib.contextmanager
def track(item: str, source: str):
    tid = next(_seq)
    try:
        with _lock:
            if len(_inflight) < 64:
                _inflight[tid] = {"item": item, "source": source, "started": _now(),
                                  "thread": threading.current_thread().name}
    except Exception:
        pass
    try:
        yield
    finally:
        with _lock:
            _inflight.pop(tid, None)


def event(kind: str, text: str) -> None:
    try:
        with _lock:
            if _events and _events[-1]["text"] == text and _now() - _events[-1]["at"] < 3600:
                return                       # 一小時內同一句不重複記
            _events.append({"at": _now(), "kind": kind, "text": str(text)[:200]})
    except Exception:
        pass


def _scrub(s) -> str:
    try:
        import source_health
        return source_health.scrub_error(s)
    except Exception:
        return str(s)


_diag_seen: Dict = {}
_diag_lock = threading.Lock()


def diagnose(item: str, source: str, kind: str, sample=None, code=None, ctype=None, detail: str = "") -> None:
    """失敗樣本（去敏前 2 KB）＋狀態碼＋內容型別＋說明，存起來給站主／AI 代理寫修正 PR 用。同一項目×來源×類型 6 小時只存一份。"""
    try:
        from state_store import store
        if isinstance(sample, (bytes, bytearray)):
            sample = bytes(sample[:2048]).decode("utf-8", "replace")
        rec = {"at": _now(), "item": item, "source": source, "kind": kind, "code": code,
               "ctype": (str(ctype)[:60] if ctype else None), "detail": _scrub(detail)[:300],
               "sample": _scrub(sample or "")[:2048]}
        key = (item, source, kind)
        # ★ 12/26 健檢：原本拿著共用鎖讀寫資料庫，資料庫慢時所有被監控的抓取都卡在等鎖。
        # 改為先查記憶體的 6 小時去重，資料庫讀寫在鎖外、由另一把只給診斷包用的鎖排隊。
        with _lock:
            if rec["at"] - _diag_seen.get(key, 0.0) < 6 * 3600:
                return
            _diag_seen[key] = rec["at"]
        with _diag_lock:
            lst = list(store.get_meta("crawler_diag") or [])
            for d in lst[-10:]:
                if (d.get("item"), d.get("source"), d.get("kind")) == key and rec["at"] - (d.get("at") or 0) < 6 * 3600:
                    return
            lst.append(rec)
            store.set_meta("crawler_diag", lst[-DIAG_MAX:])
        event("diag", f"已存診斷包：{item}／{source}（{kind}）")
    except Exception as e:
        logger.debug(f"crawler diagnose: {e}")


def snapshot() -> Dict:
    with _lock:
        rings = {f"{k[0]}|{k[1]}": list(v) for k, v in _rings.items()}
        last = {k: dict(v) for k, v in _last.items()}
        infl = [dict(v) for v in _inflight.values()]
        evs = list(_events)
    return {"rings": rings, "last": last, "inflight": infl, "events": evs}


def _tally_reset() -> None:
    from . import tally
    tally.reset()


def reset() -> None:
    """測試用。"""
    with _lock:
        _rings.clear()
        _last.clear()
        _inflight.clear()
        _events.clear()
        _diag_seen.clear()
        _tally_reset()
        _fb.update({"loaded": True, "v": {}, "dirty": False, "flushed": 0.0})
