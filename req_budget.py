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
# 12/31：每檔股票各一份的資料（份數沒有上限）用自己的一組執行緒。壓力測試：15 人同一秒各開一檔沒看過的個股，
# 就把共用的 6 條占滿，自選股、ETF、雷達、成交金額都排在後面，其他人換頁要多等 3～6 秒。
_STOCK_POOL = _cf.ThreadPoolExecutor(max_workers=6, thread_name_prefix="rb-stk")
STOCK_QUEUE_MAX = 60           # 排隊超過這麼多檔就先不收（回「讀取中」，前端稍後再查），不讓佇列無限增長
STOCK_KEYS = ("instrument:", "fund:", "fmstock:", "company_info:", "quote:")
_INFLIGHT: dict = {}          # key -> Future（進行中）
_BEGAN: dict = {}             # key -> 開始時間（單調時鐘）
# 12/27：同一份資料已經抓了超過這次願意等的時間（來源多半卡住了）→ 後到的請求最多再等這麼久。
# 原本每個人都從頭等滿 budget 秒，來源一卡住，人一多就把網頁執行緒占滿。
JOIN_LATE_S = 1.0
# 12/31：同時陪等「個股資料」的網頁請求最多 6 個（gunicorn 12 條的一半），留一半處理其他頁面。
# 超過的只等 CROWD_S 秒就先回應，背景照抓，前端自動再查。
# 只管個股資料：每檔各一份、份數沒有上限，而且畫面會自動再查；其他資料是大家共用的少數幾份，照舊。
CROWD_KEYS = ("instrument:",)
WAIT_SEATS = 6
CROWD_S = 0.3
_WAITING = 0
# 12/31：來源連不上時，每個人都重新等滿 3～4 秒，才看到早就存好的上一份。剛有人等不到（SLOW_S 秒內）、
# 而且這次請求手上有存下的那一份（last_good.have）→ 只等 HAVE_S 秒就先給，背景照抓；沒有存下的就照舊等滿。
SLOW_S = 60.0
HAVE_S = 0.3
# 1/2：久沒人用時，第一位開頁的人每一塊各等滿 4 秒，才拿到其實早就有的上一份。手上有存下的那一份時，第一次也只等 FIRST_S 秒。
# 週一至週五 08:30–18:30（盤中與盤後陸續公布的時段）照舊等滿，讓人看到最新的數字。
FIRST_S = 1.2
_SLOW: dict = {}              # key -> 上次有人等不到的時間（單調時鐘）
_LOCK = threading.Lock()


def _busy_hours(now=None) -> bool:
    t = time.gmtime((time.time() if now is None else now) + 8 * 3600)
    return t.tm_wday < 5 and 8 * 60 + 30 <= t.tm_hour * 60 + t.tm_min < 18 * 60 + 30


def slow_lately(key: str) -> bool:
    """SLOW_S 秒內有人等這份資料等不到。"""
    return time.monotonic() - _SLOW.get(key, -SLOW_S) < SLOW_S


STATS = {"started": 0, "joined": 0, "pending": 0, "crowded": 0, "last_pending": None}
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
        if key.startswith(STOCK_KEYS) and not _WEB.get() and _STOCK_POOL._work_queue.qsize() >= STOCK_QUEUE_MAX:
            STATS["crowded"] += 1               # 排隊上限對所有入口都有效（1/1：原本只有 run 檢查，kick、start 可以一直排）
            raise Pending(key, 0.0)
        f = (_SRC_POOL if _WEB.get() else _STOCK_POOL if key.startswith(STOCK_KEYS) else _POOL).submit(fn)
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
    if wait > HAVE_S * SCALE and slow_lately(key) and _have_saved():
        wait = HAVE_S * SCALE
    elif wait > FIRST_S * SCALE and not _WEB.get() and not _busy_hours() and _have_saved():
        wait = FIRST_S * SCALE
    seat = key.startswith(CROWD_KEYS) and not _WEB.get() and in_request()   # 背景組裝裡的等待不占網頁執行緒，不算
    global _WAITING
    if seat:
        with _LOCK:
            _WAITING += 1
            if _WAITING > WAIT_SEATS and wait > CROWD_S * SCALE and not f.done():
                wait = CROWD_S * SCALE
                STATS["crowded"] += 1
    try:
        return f.result(timeout=max(0.0, wait))
    except _cf.TimeoutError as e:
        if f.done() and not f.cancelled() and f.exception() is e:
            raise                         # 工作自己丟的逾時（已經結束），不是還在抓
        waited = time.time() - t0
        STATS["pending"] += 1
        if wait >= SCALE:                 # 真的等過 1 秒以上才算；只排背景、不等（budget=0）的不算
            with _LOCK:
                _SLOW[key] = time.monotonic()
                if len(_SLOW) > 200:
                    _SLOW.pop(min(_SLOW, key=_SLOW.get), None)
        STATS["last_pending"] = {"key": key, "at": int(time.time()), "waited": round(waited, 1)}
        logger.info(f"req_budget：{key} 超過 {budget:.0f} 秒未完成，本次請求先回應，背景繼續抓")
        raise Pending(key, waited)
    finally:
        if seat:
            with _LOCK:
                _WAITING -= 1


def _have_saved() -> bool:
    """這次網頁請求有沒有存下的上一份可以先給。判斷不了就當沒有（照舊等）。"""
    try:
        from flask import has_request_context, request
        if not has_request_context():
            return False
        import last_good
        return last_good.have(request)
    except Exception as e:
        logger.debug(f"req_budget have: {type(e).__name__}")
        return False


def kick(key: str, fn) -> bool:
    """只排背景更新、不等（stale-while-revalidate）。已有在跑、或排隊已滿就不再排。回傳是否新排入。"""
    try:
        return _start(key, fn)[1]
    except Pending:
        return False


def status() -> dict:
    with _LOCK:
        keys = sorted(k for k, f in _INFLIGHT.items() if not f.done())
    return {"inflight": keys, **STATS}
