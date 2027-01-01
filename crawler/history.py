"""每日彙總與最近抓取紀錄（2026-12-25 v2；參考 Airflow Grid、Statuspage 每日狀態條、ScrapeOps「本次對近 5 次」）。

為什麼要有：ledger 的 ring 只在記憶體，重開機就歸零，畫面會寫「還沒成功過」而看不出其實壞了好幾天。
這裡把兩樣東西存進資料庫 meta（都有上限，總量約 100 KB 內）：
  crawler_daily   每項資料每天一筆：嘗試／成功／舊日期／失敗／被擋／未公布次數、第一次成功的時間（台北分鐘）、
                  用了哪個來源、是不是備援、耗時中位數、當天最差的校驗結果、當天的觀測值（筆數、比率等，學門檻用）。保留 30 天。
  crawler_recent  每項資料最近 40 次抓取（跨來源合併、依時間），重開機後還看得到。
寫入節流：有變動才寫、最多每 2 分鐘一次（與失敗學習簿同一節奏）。
"""
import logging
import threading
import time
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)
KEEP_DAYS = 30
RECENT = 40
_FLUSH_GAP = 120.0
BOOT_AT = time.time()

_lock = threading.Lock()
_st = {"loaded": False, "daily": {}, "recent": {}, "dirty": False, "flushed": 0.0}
_FAILS = ("blocked", "bad", "error", "invalid")


def _day(t: float) -> str:
    return time.strftime("%Y-%m-%d", time.gmtime(t + 8 * 3600))


def _minute(t: float) -> int:
    g = time.gmtime(t + 8 * 3600)
    return g.tm_hour * 60 + g.tm_min


def read(store, key: str):
    """讀一份存檔；資料庫讀取失敗就丟例外（get_meta 會回空值，呼叫端會把「讀不到」當成「沒有紀錄」，再寫回去就洗掉歷史）。"""
    st, v = store.read_meta(key)
    if st == "error":
        raise RuntimeError(f"{key} 無法讀取")
    return v


def _load() -> None:
    if _st["loaded"]:
        return
    try:
        from state_store import store
        d = read(store, "crawler_daily") or {}
        r = read(store, "crawler_recent") or {}
        _st["daily"] = d if isinstance(d, dict) else {}
        _st["recent"] = r if isinstance(r, dict) else {}
        _st["loaded"] = True
    except Exception:
        # 讀不到資料庫：先用空的記，之後每次寫入前再試著讀一次舊紀錄合併，避免空資料蓋掉舊紀錄（Codex 12/25）
        _st["daily"], _st["recent"] = {}, {}
        _st["loaded"], _st["load_err"] = True, True


def _cell(item: str, day: str) -> Dict:
    days = _st["daily"].setdefault(item, {})
    c = days.get(day)
    if c is None:
        c = days[day] = {"n": 0, "ok": 0, "stale": 0, "fail": 0, "blocked": 0, "empty": 0,
                         "first_ok": None, "src": None, "backup": False, "ms": [], "ck": None, "x": None, "m": {}}
        for old in sorted(days)[:-KEEP_DAYS]:
            days.pop(old, None)
    return c


def on_note(item: str, source: str, status: str, rec: Dict, primary: Optional[str], source_name: str) -> None:
    """ledger.note 每記一筆就呼叫（已在 ledger 的鎖外）。"""
    try:
        t = rec.get("at") or time.time()
        with _lock:
            _load()
            c = _cell(item, _day(t))
            c["n"] += 1
            if status == "ok":
                c["ok"] += 1
                if c["first_ok"] is None:
                    c["first_ok"] = _minute(t)
                c["src"] = source_name
                c["backup"] = bool(primary and source != primary)
                if rec.get("ms") is not None:
                    c["ms"] = (c.get("ms") or [])[-19:] + [rec["ms"]]
            elif status == "stale":
                c["stale"] += 1
            elif status == "empty":
                c["empty"] += 1
            elif status in _FAILS:
                c["fail"] += 1
                if status == "blocked":
                    c["blocked"] += 1
                k = c.get("k") if isinstance(c.get("k"), dict) else {}
                k[status] = int(k.get(status) or 0) + 1         # 12/26：失敗依原因分開計數（品質分析用）
                c["k"] = k
            r = _st["recent"].setdefault(item, [])
            r.append({"at": t, "src": source, "st": status, "ms": rec.get("ms"), "as_of": rec.get("as_of"),
                      "err": rec.get("err")})
            del r[:-RECENT]
            _st["dirty"] = True
    except Exception as e:
        logger.debug(f"crawler history: {e}")


def on_check(item: str, worst: str, metrics: Optional[Dict] = None) -> None:
    """排程校驗（validate.record）每輪呼叫：記當天最差的校驗結果與觀測值（筆數、比率…）。"""
    order = {"pass": 0, "skip": -1, "warn": 1, "fail": 2}
    try:
        with _lock:
            _load()
            c = _cell(item, _day(time.time()))
            if worst != "skip" and order.get(worst, -1) >= order.get(c.get("ck") or "skip", -1):
                c["ck"] = worst
            if metrics:
                c.setdefault("m", {}).update({k: v for k, v in metrics.items() if isinstance(v, (int, float))})
            _st["dirty"] = True
    except Exception:
        pass


def on_cross(item: str, status: str, day: Optional[str] = None) -> None:
    """跨來源比對結果記進「比的那個資料日」（x：pass／fail，同一天取較差者）；昨天的不一致不可以算到今天（1/1 審查）。"""
    try:
        with _lock:
            _load()
            c = _cell(item, day or _day(time.time()))
            if status == "fail" or not c.get("x"):
                c["x"] = status
            _st["dirty"] = True
    except Exception:
        pass


_WORST = {"skip": -1, "pass": 0, "warn": 1, "fail": 2}


def _merge_cell(old: Dict, new: Dict) -> Dict:
    """同一天的兩份統計併成一份：次數相加，第一次成功取較早，校驗取較差，來源以新的為準。"""
    out = {**old, **{k: v for k, v in new.items() if v is not None}}
    for f in ("n", "ok", "stale", "fail", "blocked", "empty"):
        out[f] = int(old.get(f) or 0) + int(new.get(f) or 0)
    firsts = [c.get("first_ok") for c in (old, new) if c.get("first_ok") is not None]
    out["first_ok"] = min(firsts) if firsts else None
    out["ck"] = max((old.get("ck"), new.get("ck")), key=lambda s: _WORST.get(s or "skip", -1))
    out["x"] = "fail" if "fail" in (old.get("x"), new.get("x")) else new.get("x") or old.get("x")
    out["ms"] = ((old.get("ms") or []) + (new.get("ms") or []))[-20:]
    out["m"] = {**(old.get("m") or {}), **(new.get("m") or {})}
    if not new.get("ok"):
        out["backup"] = bool(old.get("backup"))
    ks = [c.get("k") for c in (old, new) if isinstance(c.get("k"), dict)]
    if ks:
        out["k"] = {s: sum(int(k.get(s) or 0) for k in ks) for s in {s for k in ks for s in k}}
    return out


def _merge_saved(daily: Dict, recent: Dict) -> None:
    """啟動時沒讀到的舊紀錄併進記憶體（呼叫端持有 _lock）。同一天、同一項兩邊都有就合併，不可整筆取代（1/1 審查）。"""
    for k, days in daily.items():
        mine = _st["daily"].setdefault(k, {})
        for d, c in (days or {}).items():
            if isinstance(c, dict):
                mine[d] = _merge_cell(c, mine[d]) if d in mine else c
        for d in sorted(mine)[:-KEEP_DAYS]:
            mine.pop(d, None)
    for k, v in recent.items():
        if isinstance(v, list):
            _st["recent"][k] = sorted(v + (_st["recent"].get(k) or []), key=lambda r: r.get("at") or 0)[-RECENT:]


_flushing = threading.Lock()


def flush(force: bool = False) -> None:
    with _flushing:                          # 一次只有一個在存：不然先拍的舊內容可能後寫，蓋掉新的
        _flush(force)


def _flush(force: bool) -> None:
    try:
        with _lock:
            if not _st["dirty"] or (not force and time.time() - _st["flushed"] < _FLUSH_GAP):
                return
            need_merge = _st.get("load_err")
            _st["flushed"] = time.time()
        from state_store import store
        if need_merge:
            old, oldr = read(store, "crawler_daily"), read(store, "crawler_recent")      # 讀得到才寫；讀不到就丟例外，下一輪再試
            with _lock:
                if _st.get("load_err"):
                    _merge_saved(old if isinstance(old, dict) else {}, oldr if isinstance(oldr, dict) else {})
                    _st["load_err"] = False
        with _lock:
            daily = {k: {d: dict(c) for d, c in v.items()} for k, v in _st["daily"].items()}
            recent = {k: list(v) for k, v in _st["recent"].items()}
            _st["dirty"] = False
        if store.set_meta("crawler_daily", daily) is False or store.set_meta("crawler_recent", recent) is False:
            raise RuntimeError("寫入失敗")
    except Exception as e:
        with _lock:
            _st["dirty"] = True                  # 沒寫成功：下一輪再寫
        logger.debug(f"crawler history flush: {e}")


def daily(item: str) -> Dict[str, Dict]:
    with _lock:
        _load()
        return {d: dict(c) for d, c in (_st["daily"].get(item) or {}).items()}


def recent(item: str) -> List[Dict]:
    with _lock:
        _load()
        return list(_st["recent"].get(item) or [])


def day_status(c: Optional[Dict]) -> str:
    """一天的最終結果：ok／stale（只拿到舊日期）／fail（失敗、被擋、內容不對、校驗不通過）／empty（只有未公布）／none（沒抓）。"""
    if not c or not c.get("n") and not c.get("ck"):
        return "none"
    if c.get("ck") == "fail" or c.get("x") == "fail":
        return "fail"
    if c.get("ok"):
        return "warn" if c.get("ck") == "warn" else "ok"
    if c.get("stale"):
        return "stale"
    if c.get("fail"):
        return "fail"
    if c.get("empty"):
        return "empty"
    return "none"


def reset() -> None:
    with _lock:
        _st.update({"loaded": True, "daily": {}, "recent": {}, "dirty": False, "flushed": 0.0, "load_err": False})
