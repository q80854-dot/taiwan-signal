"""記憶體量測（2026-12-09，站主核准「記憶體與載入速度改善規劃」第 0 步：先量清楚，不改任何行為）。

1. rss_mb()／container_limit_mb()：目前常駐記憶體、容器上限（cgroup），健檢門檻改用「占上限比例」。
2. 排程工作記憶體增量：每個工作開始與結束各讀一次 RSS，增加 ≥ DELTA_LOG_MB 就寫日誌並記入近期清單。
   多個工作同時跑時增量會互相疊加，清單是「可疑名單」，不是精確歸因。
3. 請求記憶體增量：同上，記錄單一請求期間增加 ≥ DELTA_LOG_MB 的路徑（不記查詢字串與使用者）。
4. cache_inventory()：本專案模組層級的字典／清單快取筆數與估計大小（會員模組不列入）。

只讀 /proc 與 cgroup、只記日誌，不改任何資料與行為。本模組不可 import app。
例外（2026-12-24 第一批）：首頁 6 支 API 的延遲分布每天一份寫進 meta（perf_day:日期:程序），只存 bucket 次數，
不存路徑、查詢字串與使用者；給服務水準目標跨部署累計（原本重新部署就歸零）。
2026-12-27：每個排程工作前後的記憶體另外存進 learn_job_run（crawler/jobmem.py），算 P95 並在開跑前記下預估；只記錄。
"""
import logging
import os
import sys
import threading
import time
from collections import deque
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

import host_watch

logger = logging.getLogger(__name__)

DELTA_LOG_MB = 20            # 單一工作／請求期間 RSS 增加達此值才記錄
WARN_PCT, FAIL_PCT = 60, 80  # 健檢：占容器上限比例
_TPE = timezone(timedelta(hours=8))
_DIR = os.path.dirname(os.path.abspath(__file__))
_lock = threading.Lock()
_recent: deque = deque(maxlen=100)          # 近期增量紀錄
_job_start: Dict[tuple, float] = {}
_peak = {"mb": 0.0, "at": None}
_day = {"end": 0.0, "mb": 0.0, "at": None}      # 12/31：台北日期的今日高點（本次啟動後）


def rss_mb() -> Optional[float]:
    """目前常駐記憶體（MB）。讀不到回 None。"""
    try:
        with open("/proc/self/status") as f:
            for ln in f:
                if ln.startswith("VmRSS:"):
                    v = int(ln.split()[1]) / 1024
                    if v > _peak["mb"]:
                        _peak["mb"], _peak["at"] = v, datetime.now(_TPE).strftime("%m/%d %H:%M")
                    if time.time() >= _day["end"]:
                        n = datetime.now(_TPE)
                        _day.update(end=n.replace(hour=0, minute=0, second=0, microsecond=0).timestamp() + 86400, mb=0.0)
                    if v > _day["mb"]:
                        _day["mb"], _day["at"] = v, datetime.now(_TPE).strftime("%H:%M")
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
            "day_mb": round(_day["mb"]) if _day["mb"] else None, "day_at": _day["at"],
            "level": level(rss, lim)}


def _record(kind: str, name: str, before: Optional[float], after: Optional[float], secs: float):
    if before is not None and after is not None and after - before >= TRIM_MB:
        threading.Thread(target=_trim_then_check, args=(name,), daemon=True, name="mem-trim").start()
    _record_log(kind, name, before, after, secs)


def _record_log(kind: str, name: str, before: Optional[float], after: Optional[float], secs: float):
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
# ★ 2026-12-24 穩定度：大量物件釋放後 glibc 常把空出來的記憶體留在行程裡（12/24 策略學習頁一次 +1.1 GB，之後一直停在
# 約 1.27 GB、觸發 ≥60% 告警）。malloc_trim(0) 請 glibc 把可釋放的部分還給作業系統；不是 glibc（例如 macOS）就什麼都不做。
# 只在單一工作／請求增量 ≥ TRIM_MB 後呼叫，且最多每 TRIM_GAP 秒一次（呼叫本身約數十毫秒）。
TRIM_MB = 150
TRIM_GAP = 60.0
_trim = {"fn": None, "tried": False, "last": 0.0, "n": 0, "freed_mb": 0.0}


def trim(force: bool = False) -> Optional[float]:
    """請 glibc 歸還可釋放的記憶體。回傳釋放的 MB（量不到回 None）。"""
    try:
        if not _trim["tried"]:
            _trim["tried"] = True
            import ctypes
            import ctypes.util
            name = ctypes.util.find_library("c")
            lib = ctypes.CDLL(name) if name else None
            _trim["fn"] = getattr(lib, "malloc_trim", None) if lib else None
        fn = _trim["fn"]
        if fn is None:
            return None
        now = time.time()
        with _lock:
            if not force and now - _trim["last"] < TRIM_GAP:
                return None
            _trim["last"] = now
        before = rss_mb()
        fn(0)
        after = rss_mb()
        freed = (before - after) if (before is not None and after is not None) else None
        _trim["n"] += 1
        if freed is not None and freed > 0:
            _trim["freed_mb"] += freed
            if freed >= 20:
                logger.info(f"記憶體歸還：malloc_trim 釋放 {freed:.0f} MB（{before:.0f}→{after:.0f} MB）")
        return freed
    except Exception:
        return None


# ── 處置與驗證（12/26 資料引擎階段 1）──
# 原本只有 trim()，做完沒有再確認占比有沒有降下來。改成：占比 ≥ WARN_PCT 時 ① 放掉已登記、可隨時重建的快取
# ② trim ③ RELIEF_WAIT 秒後重量一次，低於 WARN_PCT 才算有效；無效時暫停低優先工作並通知站主。不會自動重啟。
RELIEF_WAIT = 60.0
RELIEF_GAP = 1800.0            # 兩次處置至少隔 30 分鐘
RELIEF_HOLD = 3600.0           # 無效時，低優先工作最多暫停這麼久（占比降回來就提早解除）
_relief = {"last": 0.0, "hold_until": 0.0, "busy": False}
_reclaimers: Dict[str, object] = {}
_relief_log: deque = deque(maxlen=30)
_on_ineffective = []           # 由排程模組登記通知函式（本模組不可 import app／scheduled_jobs）


def register_reclaimer(name: str, fn) -> None:
    """登記一個「可以隨時丟、需要時會自己重建」的快取清除函式。同名覆蓋。"""
    _reclaimers[name] = fn


def on_ineffective(fn) -> None:
    if fn not in _on_ineffective:
        _on_ineffective.append(fn)


def hold_low_priority() -> bool:
    """低優先工作（預熱、研究彙整）開始前問一次：上次處置無效、且占比仍高時回 True。量不到就不擋。"""
    if time.time() >= _relief["hold_until"]:
        return False
    if level(rss_mb(), container_limit_mb()) in ("warn", "fail"):
        return True
    _relief["hold_until"] = 0.0
    return False


def relieve(reason: str = "", wait: Optional[float] = None) -> Optional[Dict]:
    """執行一次處置並驗證。占比不高、量不到、間隔未到或已有人在做時回 None。會睡 wait 秒，只能在背景執行緒呼叫。"""
    lim = container_limit_mb()
    before = rss_mb()
    if level(before, lim) not in ("warn", "fail"):
        return None
    with _lock:
        if _relief["busy"] or time.time() - _relief["last"] < RELIEF_GAP:
            return None
        _relief.update(busy=True, last=time.time())
    try:
        steps = []
        for name, fn in list(_reclaimers.items()):
            try:
                fn()
                steps.append(name)
            except Exception as e:
                logger.warning(f"記憶體處置：清除 {name} 失敗：{e}")
        trim(force=True)
        time.sleep(RELIEF_WAIT if wait is None else wait)
        after = rss_mb()
        ok = level(after, lim) == "ok"
        rec = {"at": datetime.now(_TPE).strftime("%m/%d %H:%M:%S"), "reason": str(reason)[:80], "steps": steps,
               "before_mb": round(before), "after_mb": round(after) if after is not None else None,
               "limit_mb": round(lim), "effective": ok}
        _relief_log.append(rec)
        logger.log(logging.INFO if ok else logging.WARNING,
                   f"記憶體處置（{rec['reason']}）：{rec['before_mb']}→{rec['after_mb']} MB／上限 {rec['limit_mb']} MB，"
                   f"{'有效' if ok else '無效，暫停低優先工作'}")
        _relief["hold_until"] = 0.0 if ok else time.time() + RELIEF_HOLD
        if not ok:
            for fn in list(_on_ineffective):
                try:
                    fn(rec)
                except Exception as e:
                    logger.warning(f"記憶體處置：通知失敗：{e}")
        return rec
    finally:
        with _lock:
            _relief["busy"] = False


def relief_history(n: int = 10) -> List[Dict]:
    return list(_relief_log)[-n:][::-1]


def _trim_then_check(name: str) -> None:
    trim()
    relieve(name)


_JOB_MISSED = 2 ** 14          # apscheduler.events.EVENT_JOB_MISSED


def _learn_before(jid: str, rss: float, others: int):
    try:
        from crawler import jobmem
        return jobmem.before(jid, rss, container_limit_mb(), others)
    except Exception:
        return None


def on_job_submitted(event):
    try:
        key = (getattr(event, "job_id", "?"), str(getattr(event, "scheduled_run_times", "") or ""))
        r = rss_mb()
        if r is not None:
            with _lock:
                others = len(_job_start)
            pre = _learn_before(key[0], r, others)             # 12/27：開跑前記下預估（只記錄，不延後工作）
            with _lock:
                _job_start[key] = (r, time.time(), pre)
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
        if v and getattr(event, "code", None) != _JOB_MISSED:      # 錯過沒跑的只清掉起點，不當成一次執行
            now_mb = rss_mb()
            _record("job", jid, v[0], now_mb, time.time() - v[1])
            from crawler import jobmem
            jobmem.after(jid, v[2], v[0], now_mb, time.time() - v[1])
    except Exception:
        pass


# ── 請求 ──
_tls = threading.local()


def before_request():
    try:
        _tls.v = (rss_mb(), time.time())
    except Exception:
        _tls.v = None
    _tls.t0 = time.perf_counter()
    _tls.cls = _tls.st = None
    host_watch.web_enter()


def after_request(path: str, exc=None):
    """teardown：記憶體增量（≥ DELTA_LOG_MB 才記）＋伺服器端延遲分布（12/21 F01）。"""
    host_watch.web_leave()
    try:
        v = getattr(_tls, "v", None)
        _tls.v = None
        if v:
            _record("request", path, v[0], rss_mb(), time.time() - v[1])
    except Exception:
        pass
    try:
        t0 = getattr(_tls, "t0", None)
        cls, st = getattr(_tls, "cls", None), getattr(_tls, "st", None)
        _tls.t0 = _tls.cls = _tls.st = None
        if t0 is not None:
            rule = _route_rule()
            if rule != "<no_request>":
                # 未處理的例外＝伺服器錯誤；沒經過 note_response 又沒有例外＝不知道狀態，照實記 unknown
                cls = "5xx" if exc is not None else (cls or "unknown")
                ms = (time.perf_counter() - t0) * 1000
                _perf_add(rule, ms, cls)
                _http_add(rule, cls, 500 if exc is not None else st, ms, _is_retry())
    except Exception:
        pass


# ── 伺服器端延遲分布（12/21 外部審查 F01）──
# 依路由「模板」（request.url_rule.rule，例如 /api/instrument/<code>）分開累計，不記實際路徑、查詢字串與使用者。
# 每個路由只存固定 bucket 的次數（記憶體固定）；路由數有上限，超過的併入 <other>。百分位數回報 bucket 上界
# （不超過實際最大值），是「不超過多少毫秒」的保守值。開機 COLD_SEC 秒內的請求算冷，另外分開統計。
PERF_BOUNDS_MS = (2, 5, 10, 20, 35, 50, 75, 100, 150, 200, 300, 500, 750, 1000, 1500, 2000, 3000, 4000,
                  6000, 8000, 12000, 20000, 30000, 60000)
PERF_CLASSES = ("2xx", "2xx_stale", "503_load_pending", "5xx", "4xx", "other", "unknown")
PERF_ROUTE_MAX = 200
SLOW_LOG_MS = 2000                 # 單次超過 2 秒就記一行（只有路由模板，沒有代號或會員資料）
SLOW_LOG_GAP = 300                 # 同一支 5 分鐘最多一行，期間的次數一起寫
COLD_SEC = 600
STALE_SCAN_MAX_BYTES = 256 * 1024       # 只在這麼小的 JSON 回應裡找 stale 標記（位元組搜尋，不解析）
_perf: Dict[str, Dict] = {}
_perf_lock = threading.Lock()
_perf_t0 = {"proc": time.time(), "since": time.time()}


def set_proc_start(t: float) -> None:
    _perf_t0["proc"] = float(t)


def _route_rule() -> str:
    try:
        from flask import has_request_context, request
        if not has_request_context():
            return "<no_request>"
        r = request.url_rule
        return r.rule if r is not None else "<unmatched>"
    except Exception:
        return "<unknown>"


def _classify(resp) -> str:
    sc = int(getattr(resp, "status_code", 0) or 0)
    if 200 <= sc < 300:
        try:
            if resp.headers.get("X-Data-Stale"):
                return "2xx_stale"
            if ((resp.mimetype or "") == "application/json" and not resp.direct_passthrough
                    and not resp.is_streamed):
                n = resp.calculate_content_length()
                if n is not None and n <= STALE_SCAN_MAX_BYTES:
                    b = resp.get_data()
                    if b'"stale":true' in b or b'"stale": true' in b or b'"stale_fetched_at"' in b:
                        return "2xx_stale"
        except Exception:
            pass
        return "2xx"
    if sc == 503:
        try:
            if (not resp.direct_passthrough and not resp.is_streamed
                    and (resp.calculate_content_length() or 0) <= STALE_SCAN_MAX_BYTES
                    and b'"load_pending"' in resp.get_data()):
                return "503_load_pending"
        except Exception:
            pass
        return "5xx"
    if sc >= 500:
        return "5xx"
    if 400 <= sc < 500:
        return "4xx"
    return "other"


def note_response(resp):
    """after_request：只記這個回應的狀態類別（給 teardown 一起累計）。一定原樣回傳 resp。"""
    try:
        _tls.cls = _classify(resp)
        _tls.st = int(getattr(resp, "status_code", 0) or 0)
    except Exception:
        pass
    return resp


def _bucket(ms: float) -> int:
    for i, b in enumerate(PERF_BOUNDS_MS):
        if ms <= b:
            return i
    return len(PERF_BOUNDS_MS)


def _new_hist() -> Dict:
    return {"n": 0, "b": [0] * (len(PERF_BOUNDS_MS) + 1), "max": 0.0, "sum": 0.0}


# ── 2026-12-24 第一批：首頁 API 延遲跨部署累計 ──
# 每個程序把首頁 6 支 API 的延遲分布按台北日期累計，排程每 10 分鐘寫一份到 meta（key 含程序識別，彼此不覆蓋、不必鎖）。
# 讀的時候把近 N 天所有程序的 bucket 次數相加（直方圖可直接相加），自己這個程序用記憶體裡的最新值。
# 程序結束前最後不到 10 分鐘的請求可能沒寫到（少算，不會多算）。
PERSIST_ROUTES = ("/api/state", "/api/market", "/api/market/breadth", "/api/taifex", "/api/market/turnover",
                  "/api/index/history")
PERSIST_PREFIX = "perf_day:"
PERSIST_KEEP_DAYS = 40
_daily: Dict[str, Dict[str, Dict]] = {}
_PROC_ID = f"{os.getpid()}-{int(time.time())}"


def _daily_add(rule: str, i: int, ms: float, now: Optional[float], cls: str = "unknown") -> None:
    """呼叫端已持有 _perf_lock。cls（2026-12-26 S16）：回應類別也按日累計，延遲很快但全是錯誤或舊資料時看得出來。"""
    d = datetime.fromtimestamp(now if now is not None else time.time(), _TPE).strftime("%Y-%m-%d")
    day = _daily.get(d)
    if day is None:
        day = _daily[d] = {}
        for old in sorted(_daily)[:-2]:              # 記憶體只留最近兩天
            _daily.pop(old, None)
    h = day.get(rule)
    if h is None:
        h = day[rule] = {**_new_hist(), "cls": {}}
    h["n"] += 1
    h["cls"][cls] = h["cls"].get(cls, 0) + 1
    h["b"][i] += 1
    h["sum"] += ms
    if ms > h["max"]:
        h["max"] = ms


# ── 2026-12-31：全站每日請求與伺服器錯誤（站主：錯誤率降到 0.03% 以下）──
# 平台只給得出每天幾次 5xx，看不到是哪一頁、為什麼。這裡每次伺服器錯誤都寫一行日誌（程序馬上結束也留得住），
# 並按日累計：總請求、錯誤、瀏覽器自動再試後仍然失敗的、每個路由模板各幾次。不記實際路徑、查詢字串與使用者。
# 健康檢查不算進分母（一天約 600 次，算進去錯誤率會被稀釋）。平台自己回的 502（重啟瞬間）程式看不到，要另外看平台統計。
HTTP_SKIP = ("/healthz", "/health")
HTTP_KEYS_MAX = 60
RETRY_HEADER = "X-Auto-Retry"
_http: Dict[str, Dict] = {}


def _is_retry() -> bool:
    try:
        from flask import request
        return request.headers.get(RETRY_HEADER) == "1"
    except Exception:
        return False


def _new_http() -> Dict:
    return {"n": 0, "err": 0, "retry": 0, "retry_err": 0, "by": {}, "b": [0] * (len(PERF_BOUNDS_MS) + 1), "max": 0.0}


def _http_add(rule: str, cls: str, st: Optional[int], ms: float, retry: bool, now: Optional[float] = None) -> None:
    if rule in HTTP_SKIP:
        return
    t = now if now is not None else time.time()
    err = cls in ("5xx", "503_load_pending")
    with _perf_lock:
        d = _http.setdefault(datetime.fromtimestamp(t, _TPE).strftime("%Y-%m-%d"), _new_http())
        for old in sorted(_http)[:-2]:
            _http.pop(old, None)
        d["n"] += 1
        d["b"][_bucket(ms)] += 1
        d["max"] = max(d["max"], ms)
        if retry:
            d["retry"] += 1
        if err:
            d["err"] += 1
            if retry:
                d["retry_err"] += 1
            k = f"{rule}|{st or 0}{'（資料準備中）' if cls == '503_load_pending' else ''}"
            if k not in d["by"] and len(d["by"]) >= HTTP_KEYS_MAX:
                k = "其他"
            d["by"][k] = d["by"].get(k, 0) + 1
    if err:
        logger.warning(f"伺服器錯誤 {st or 0} {rule}：{'資料準備中' if cls == '503_load_pending' else '處理失敗'}，"
                       f"花 {ms:.0f} 毫秒，開機後 {max(0, t - _perf_t0['proc']):.0f} 秒{'，自動再試後仍失敗' if retry else ''}")


def http_history(days: int = 30, now: Optional[datetime] = None, store=None) -> Dict[str, Dict]:
    """近 days 天每天的全站請求與錯誤，跨部署相加。資料庫讀不到時丟例外（呼叫端顯示讀取失敗，不顯示 0）。"""
    if store is None:
        from state_store import store
    cutoff = ((now or datetime.now(_TPE)).date() - timedelta(days=days - 1)).isoformat()
    st, rows = store.list_meta_prefix(PERSIST_PREFIX)
    if st != "ok":
        raise RuntimeError("perf_day 無法讀取")
    with _perf_lock:
        parts = [(d, {**h, "by": dict(h["by"]), "b": list(h["b"])}) for d, h in _http.items()]
    parts += [(str(v.get("date") or ""), v["http"]) for v in rows.values()
              if isinstance(v, dict) and v.get("proc") != _PROC_ID and isinstance(v.get("http"), dict)
              and list(v.get("bounds_ms") or []) == list(PERF_BOUNDS_MS)]
    out: Dict[str, Dict] = {}
    for d, h in parts:
        if d < cutoff:
            continue
        t = out.setdefault(d, _new_http())
        for k in ("n", "err", "retry", "retry_err"):
            t[k] += int(h.get(k) or 0)
        t["b"] = [a + int(c) for a, c in zip(t["b"], h.get("b") or t["b"])]
        t["max"] = max(t["max"], float(h.get("max") or 0))
        for k, n in (h.get("by") or {}).items():
            t["by"][k] = t["by"].get(k, 0) + int(n)
    for t in out.values():
        t["p95_ms"] = _pct(t.pop("b"), t["n"], t.pop("max"), 0.95)
    return out


def flush_daily(store=None) -> int:
    """排程呼叫：把這個程序的每日分布寫進 meta；回傳寫入份數。失敗只記日誌。"""
    if store is None:                                   # 12/27：順便寫入「不合理 K 棒」的暫存（barwatch 自己不丟例外）
        from engine import barwatch
        barwatch.flush()
        try:                                            # 12/27：每個工作前後的記憶體寫進資料庫（學習用，只記錄）
            from crawler import jobmem
            jobmem.flush()
        except Exception as e:
            logger.warning(f"工作記憶體紀錄：{type(e).__name__}")
    try:
        if store is None:
            from state_store import store
        with _perf_lock:
            snap = {d: {r: {**h, "b": list(h["b"]), "cls": dict(h.get("cls") or {})} for r, h in day.items()}
                    for d, day in _daily.items()}
            web = {d: {**h, "by": dict(h["by"]), "b": list(h["b"])} for d, h in _http.items()}
        n = 0
        for d in sorted(set(snap) | set(web)):
            routes = snap.get(d) or {}
            if (routes or d in web) and store.set_meta(f"{PERSIST_PREFIX}{d}:{_PROC_ID}",
                                                       {"date": d, "proc": _PROC_ID, "bounds_ms": list(PERF_BOUNDS_MS), "routes": routes,
                                                        "http": web.get(d)}):
                n += 1
        try:
            store.prune_meta_prefix(PERSIST_PREFIX, PERSIST_KEEP_DAYS)
        except Exception:
            pass
        return n
    except Exception as e:
        logger.warning(f"mem_watch.flush_daily: {type(e).__name__}: {e}")
        return 0


def perf_history(days: int = 30, now: Optional[datetime] = None, store=None) -> Dict:
    """近 days 天（台北日期，含今天）首頁 API 的延遲分布，跨部署相加。格式同 perf_snapshot()["routes"]。
    資料庫讀不到時丟例外（呼叫端改用本次啟動後的統計並註明）。"""
    if store is None:
        from state_store import store
    now = now or datetime.now(_TPE)
    cutoff = (now.date() - timedelta(days=days - 1)).isoformat()
    st, rows = store.list_meta_prefix(PERSIST_PREFIX)
    if st != "ok":
        raise RuntimeError("perf_day 無法讀取")
    with _perf_lock:
        mine = {d: {r: {**h, "b": list(h["b"]), "cls": dict(h.get("cls") or {})} for r, h in day.items()}
                for d, day in _daily.items()}
    parts = []
    for k, v in rows.items():
        if not isinstance(v, dict) or v.get("proc") == _PROC_ID:
            continue                                    # 自己這個程序用記憶體裡的最新值，不重複算
        if list(v.get("bounds_ms") or []) != list(PERF_BOUNDS_MS):
            continue                                    # bucket 定義不同的舊資料不能相加
        parts.append((str(v.get("date") or ""), v.get("routes") or {}))
    parts += [(d, r) for d, r in mine.items()]
    merged: Dict[str, Dict] = {}
    status: Dict[str, Dict[str, int]] = {}              # 12/26 S16：舊紀錄沒有類別，不補猜（分母只算有記類別的請求）
    dates = set()
    for d, routes in parts:
        if d < cutoff:
            continue
        for rule, h in routes.items():
            if rule not in PERSIST_ROUTES:
                continue
            try:
                b = [int(x) for x in h["b"]]
                if len(b) != len(PERF_BOUNDS_MS) + 1:
                    continue
                t = merged.setdefault(rule, _new_hist())
                t["n"] += int(h["n"])
                t["sum"] += float(h["sum"])
                t["max"] = max(t["max"], float(h["max"]))
                t["b"] = [a + c for a, c in zip(t["b"], b)]
                dates.add(d)
                for k, v in (h.get("cls") or {}).items():
                    s = status.setdefault(rule, {})
                    s[k] = s.get(k, 0) + int(v)
            except Exception:
                continue
    return {"since": min(dates) if dates else None, "days": days, "n_days": len(dates),
            "routes": {r: {**_hist_out(h), "status": status.get(r, {})} for r, h in merged.items()}}


_slow: Dict[str, List[float]] = {}     # 路由 → [上次記錄時間, 之後又慢了幾次]


def _slow_note(rule: str, ms: float, now: float) -> None:
    if ms < SLOW_LOG_MS:
        return
    with _perf_lock:
        if rule not in _slow and len(_slow) >= PERF_ROUTE_MAX:
            return
        e = _slow.setdefault(rule, [0.0, 0])
        if 0 <= now - e[0] < SLOW_LOG_GAP:
            e[1] += 1
            return
        more, e[0], e[1] = int(e[1]), now, 0
    logger.info(f"慢請求 {rule} 花 {ms:.0f} 毫秒，開機後 {max(0, now - _perf_t0['proc']):.0f} 秒{f'，上一行之後另有 {more} 次' if more else ''}")


def _perf_add(rule: str, ms: float, cls: str, now: Optional[float] = None) -> None:
    name = rule                    # 統計表滿了會併成 <other>，慢請求的紀錄要留真正的路由名稱
    phase = "cold" if (now if now is not None else time.time()) - _perf_t0["proc"] < COLD_SEC else "warm"
    i = _bucket(ms)
    with _perf_lock:
        if rule in PERSIST_ROUTES:
            _daily_add(rule, i, ms, now, cls)
        e = _perf.get(rule)
        if e is None:
            if len(_perf) >= PERF_ROUTE_MAX:
                rule = "<other>"
                e = _perf.get(rule)
            if e is None:
                e = _perf[rule] = {"cold": _new_hist(), "warm": _new_hist(), "cls": dict.fromkeys(PERF_CLASSES, 0)}
        h = e[phase]
        h["n"] += 1
        h["b"][i] += 1
        h["sum"] += ms
        if ms > h["max"]:
            h["max"] = ms
        e["cls"][cls if cls in e["cls"] else "other"] += 1
    _slow_note(name, ms, now if now is not None else time.time())


def _pct(b: List[int], n: int, mx: float, q: float) -> Optional[int]:
    if n <= 0:
        return None
    k = max(1, int(-(-q * n // 1)))          # ceil(q*n)：第 k 筆落在哪個 bucket
    acc = 0
    for i, c in enumerate(b):
        acc += c
        if acc >= k:
            ub = PERF_BOUNDS_MS[i] if i < len(PERF_BOUNDS_MS) else mx
            return int(round(min(ub, mx)))
    return int(round(mx))


def _hist_out(h: Dict) -> Dict:
    n = h["n"]
    return {"n": n, "p50_ms": _pct(h["b"], n, h["max"], 0.50), "p95_ms": _pct(h["b"], n, h["max"], 0.95),
            "p99_ms": _pct(h["b"], n, h["max"], 0.99), "max_ms": int(round(h["max"])) if n else None,
            "avg_ms": int(round(h["sum"] / n)) if n else None}


def perf_snapshot() -> Dict:
    """站主 /api/admin/perf 用：每個路由模板的次數、p50/p95/p99（bucket 上界）、狀態類別、冷／暖分開。"""
    with _perf_lock:
        snap = {k: {"cold": {**v["cold"], "b": list(v["cold"]["b"])}, "warm": {**v["warm"], "b": list(v["warm"]["b"])},
                    "cls": dict(v["cls"])} for k, v in _perf.items()}
    routes = {}
    for rule, v in snap.items():
        tot = _new_hist()
        for ph in ("cold", "warm"):
            tot["n"] += v[ph]["n"]
            tot["sum"] += v[ph]["sum"]
            tot["max"] = max(tot["max"], v[ph]["max"])
            tot["b"] = [a + c for a, c in zip(tot["b"], v[ph]["b"])]
        routes[rule] = {**_hist_out(tot), "status": v["cls"], "cold": _hist_out(v["cold"]), "warm": _hist_out(v["warm"])}
    return {"since": datetime.fromtimestamp(_perf_t0["since"], _TPE).strftime("%Y-%m-%d %H:%M:%S"),
            "proc_start": datetime.fromtimestamp(_perf_t0["proc"], _TPE).strftime("%Y-%m-%d %H:%M:%S"),
            "cold_sec": COLD_SEC, "route_max": PERF_ROUTE_MAX, "bounds_ms": list(PERF_BOUNDS_MS),
            "percentile_note": "百分位數為 bucket 上界（不超過實際最大值），代表「不超過多少毫秒」",
            "status_note": ("2xx_stale：回應帶 X-Data-Stale 標頭，或 256KB 以內的 JSON 含 stale:true／stale_fetched_at（任一層）；"
                            "更大的回應不檢查、算 2xx。503_load_pending：外部來源慢、背景仍在讀"),
            "routes": routes}


def perf_reset() -> None:
    with _perf_lock:
        _perf.clear()
    _perf_t0["since"] = time.time()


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


def tick():
    """★ 2026-12-27：排程器每分鐘呼叫（原本只在 30 分鐘一次的概況裡檢查，記憶體在兩次之間衝高時沒有人處理）。
    占比到 FAIL_PCT（80%）以上就在背景處置；兩次處置至少隔 RELIEF_GAP（30 分鐘）的規則不變。讀一次 /proc 與 cgroup，不到 1 毫秒。"""
    try:
        host_watch.sample()
        if level(rss_mb(), container_limit_mb()) != "fail" or _relief["busy"] or time.time() - _relief["last"] < RELIEF_GAP:
            return False
        threading.Thread(target=relieve, args=("每分鐘檢查：占比 80% 以上",), daemon=True, name="mem-relief").start()
        return True
    except Exception as e:
        logger.debug(f"mem tick: {type(e).__name__}")
        return False


def log_summary():
    """排程每 30 分鐘呼叫：記一行記憶體概況＋前五大快取，供事後比對記憶體曲線。"""
    host_watch.settle()                 # 12/31：順便歸還閒置記憶體，並縮短之後每次垃圾回收的停頓
    try:
        d = describe()
        if d["level"] in ("warn", "fail"):          # 沒有單次大增量、慢慢爬上來的情況也要處置（間隔由 relieve 控制）
            threading.Thread(target=relieve, args=("定時檢查",), daemon=True, name="mem-relief").start()
        inv = cache_inventory(top=5, max_age=0)
        tops = "、".join(f"{r['name']} {r['n']} 筆約 {r['mb']} MB" for r in inv) or "—"
        logger.info(f"記憶體概況 rss={d['rss_mb']} MB 上限={d['limit_mb']} MB 占比={d['pct']}% "
                    f"開機後最高={d['peak_mb']} MB（{d['peak_at']}）｜前五大快取：{tops}")
    except Exception as e:
        logger.warning(f"記憶體概況失敗：{e}")
