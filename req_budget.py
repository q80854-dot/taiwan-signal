"""請求路徑等外部來源的時間上限（2026-12-20 載入效能稽核）。

站主反映「網站有時候載入超久」。故障注入量測（tests/test_perf_load_1220.py）：外部來源逾時時，
三大法人排行單一請求超過 2 分鐘、加權指數走勢約 12 分鐘（逐月抓 12 個月，每月再補抓兩次），
網頁執行緒一路陪著等，使用者那一頁就一直轉圈。

做法（不改任何資料的抓取、判斷與失敗處理，只改「網頁請求最多等多久」）：
- run(key, fn, budget)：同一份資料（key）同一時間只有一個背景工作在抓（單一航班）；網頁請求最多等 budget 秒，
  等不到丟 Pending，由端點回「已存的舊資料（照實標資料日期）」或明確的「暫時讀不到」（503＋load_failed）。
  背景工作照原本的逾時與重試抓完、寫進原本的快取，下一個請求（前端重試）就拿得到。
- 背景工作的成功、失敗、冷卻、告警都和原本由網頁執行緒自己抓時完全相同（同一個函式、同樣的參數），
  只是換一條執行緒跑；不會因為網頁不等了就把來源標成失敗。
- 只給網頁請求用：排程、掃描（沒有請求情境）照舊同步呼叫原函式，資料完整性與時間不變（見 in_request()）。
"""
import concurrent.futures as _cf
import contextvars
import logging
import threading
import time

logger = logging.getLogger(__name__)

# 背景抓取用的執行緒：來源全部卡住時最多佔 6 條（每份資料只佔一條）；網頁執行緒（gunicorn 12 條）不再陪等。
_POOL = _cf.ThreadPoolExecutor(max_workers=6, thread_name_prefix="rb")
# 12/27：背景組裝（web_job）裡面再去等的來源，改用另一組執行緒。原本共用同一組：6 份組裝同時卡住時，
# 它們自己要等的來源永遠排不進去，其他端點的來源也跟著排隊。
_SRC_POOL = _cf.ThreadPoolExecutor(max_workers=6, thread_name_prefix="rb-src")
_INFLIGHT: dict = {}          # key -> Future（進行中）
_BEGAN: dict = {}             # key -> 開始時間（單調時鐘）
# 12/27：同一份資料已經抓了超過這次願意等的時間（來源多半卡住了）→ 後到的請求最多再等這麼久。
# 原本每個人都從頭等滿 budget 秒，來源一卡住，人一多就把網頁執行緒占滿。
JOIN_LATE_S = 1.0
_LOCK = threading.Lock()
STATS = {"started": 0, "joined": 0, "pending": 0, "last_pending": None}
# 等待上限的倍數。正式環境 1；測試夾具（tests/conftest.py）把既有功能測試設成很大，讓它們照舊拿到完整結果
# （測試環境的外部來源全部立即失敗，但重試與逾時累加起來仍可能超過網頁上限）；載入效能測試自己設回 1。
SCALE = 1.0


class Pending(TimeoutError):
    """背景仍在抓，已超過這個網頁請求願意等的時間。"""

    def __init__(self, key: str, waited: float):
        super().__init__(f"{key}：等待外部來源超過 {waited:.1f} 秒，背景繼續抓取")
        self.key = key
        self.waited = waited


_WEB = contextvars.ContextVar("req_budget_web", default=False)


def in_request() -> bool:
    """目前是不是網頁請求（Flask 請求情境，或替網頁請求在背景組裝回應的工作，見 web_job）。
    排程、掃描、開機暖機都不是。"""
    if _WEB.get():
        return True
    try:
        from flask import has_request_context
        return bool(has_request_context())
    except Exception:
        return False


def web_job(fn, *a, **k):
    """把「替網頁請求組裝回應」的工作包成可丟進背景的函式：帶著呼叫當下的 contextvars（研究情境、只用快取等），
    並標成網頁工作——裡面再用到的資料來源照樣走網頁規則（有舊資料先回、背景更新），不會改成同步下載。"""
    ctx = contextvars.copy_context()

    def _inner():
        _WEB.set(True)
        return fn(*a, **k)
    return lambda: ctx.run(_inner)


def _drop(key, fut):
    with _LOCK:
        if _INFLIGHT.get(key) is fut:
            _INFLIGHT.pop(key, None)
            _BEGAN.pop(key, None)


def _start(key: str, fn):
    """排一個背景工作（同一個 key 已有在跑就沿用那一個），回傳 (Future, 是否新排入)。"""
    with _LOCK:
        f = _INFLIGHT.get(key)
        if f is not None and not f.done():
            STATS["joined"] += 1
            return f, False
        f = (_SRC_POOL if _WEB.get() else _POOL).submit(fn)
        _INFLIGHT[key] = f
        _BEGAN[key] = time.monotonic()
        STATS["started"] += 1
    f.add_done_callback(lambda _f, _k=key: _drop(_k, _f))
    return f, True


def start(key: str, fn):
    return _start(key, fn)[0]


def running(key: str) -> bool:
    with _LOCK:
        f = _INFLIGHT.get(key)
        return f is not None and not f.done()


def run(key: str, fn, budget: float, join_budget: float = None):
    """在背景抓（單一航班），最多等 budget 秒。抓完回傳結果（fn 丟的例外照樣丟出）；等不到丟 Pending。
    join_budget：已經有別人排的同一份工作在跑時最多等幾秒（手上有舊資料可先回時傳 0：不重複陪等）。"""
    t0 = time.time()
    f, new = _start(key, fn)
    wait = (budget if (new or join_budget is None) else join_budget) * SCALE
    if not new and time.monotonic() - _BEGAN.get(key, time.monotonic()) > budget * SCALE:
        wait = min(wait, JOIN_LATE_S * SCALE)
    try:
        return f.result(timeout=max(0.0, wait))
    except _cf.TimeoutError:
        waited = time.time() - t0
        STATS["pending"] += 1
        STATS["last_pending"] = {"key": key, "at": int(time.time()), "waited": round(waited, 1)}
        logger.info(f"req_budget：{key} 超過 {budget:.0f} 秒未完成，本次請求先回應，背景繼續抓")
        raise Pending(key, waited)


def kick(key: str, fn) -> bool:
    """只排背景更新、不等（stale-while-revalidate）。已有在跑就不再排。回傳是否新排入。"""
    return _start(key, fn)[1]


def status() -> dict:
    with _LOCK:
        keys = sorted(k for k, f in _INFLIGHT.items() if not f.done())
    return {"inflight": keys, **STATS}
