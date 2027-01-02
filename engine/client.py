"""資料引擎階段 3：官方開放資料的共用抓取入口（2026-12-27）。

用法和 requests.get 相同，回傳的也是 requests 的回應，解析程式不用改。多出來的規則所有來源一致：
· 總時間上限：requests 的 timeout 只管「多久沒收到下一段」，對方慢慢吐資料時會拖很久；這裡另外限制整次最多幾秒。
· 回應大小上限：超過就中止，不把整份讀進記憶體。
· 只有「連不上」才重試，間隔逐次拉長；讀到一半逾時不重試（對方可能正忙）。預設不重試，和原本次數相同。
· 被拒絕（403、驗證頁、證交所 307 阻擋頁）就停手：同一個網址 60 秒內不再送出，不換身分、不試探。
· 被限流（429，或 503 帶 Retry-After）：依對方指定的時間等，整台主機在那之前都不送出（沒寫就 60 秒，最多 15 分鐘）。
· 指定的主機（HOST_TRIP）連續幾次都連不上或逾時：先停幾分鐘，不再一項一項各等一次；時間到只放一個去試，還是不行就停更久（有上限）。
· 同一份大檔 60 秒內共用（share），不重複抓；失敗的結果不共用。
· 櫃買中心開放資料帶版本標記問「有沒有更新」，沒更新就用手上那份，不再整份重抓（lastfile，12/31）。
停手與逾時都丟 Stopped（requests.RequestException 的子類別），原本接住連線錯誤的地方照樣接得住。
紀錄（耗時、成功失敗、是哪一份資料）由 source_health 包裝統一處理，這裡不另外記。
"""
import threading
import time
from contextvars import ContextVar
from email.utils import parsedate_to_datetime
from typing import Dict, Optional, Tuple
from urllib.parse import urlsplit

import requests
from urllib3 import exceptions as _u3

from engine import lastfile

TOTAL = 90.0                      # 整次最多幾秒（目前最慢的官方大檔約 40 秒）
MAX_BYTES = 40_000_000            # 目前最大的官方大檔約 6 MB
REFUSED_WAIT = 60.0
LIMIT_WAIT, LIMIT_MAX = 60.0, 900.0
SHARE_BYTES = 24_000_000          # 共用中的內容合計上限
_REFUSED = (307, 401, 403)
# 2026-12-29（正式環境 14:41～14:43、15:01～15:05 日誌）：重啟後各模組同時向櫃買要好幾份大檔，十秒上下就逾時，全部要重抓。
# 同一主機同時最多幾個請求；背景工作多等一下第一段回應（網頁請求不放寬，等待上限照舊）。
HOST_SLOTS = {"www.tpex.org.tw": 2}
HOST_READ = {"www.tpex.org.tw": 30.0}
# 2026-12-29 16:16～16:19 日誌：FRED 沒有回應時，十幾個數列一個接一個各等 12 秒，還佔著執行緒。
# 12/30：到隔天下午都沒恢復（連得上、不回應），所以沒恢復就把停的時間加倍到上限，時間到只放一個請求出去試。
# 主機 →（連續幾次連不上或逾時就停, 先停幾秒, 最多停幾秒）。只列「一次要問很多項、停了有前一份可沿用」的來源；官方盤後資料不在內。
HOST_TRIP = {"api.stlouisfed.org": (3, 180.0, 14400.0)}      # 12/31：上限 1 小時改 4 小時（數字已先向原始機關取得，不必一直敲）
# 1/1（站主：櫃買、FRED 抓取成功率要能持續 99.7% 以上）：只問一次的，遇到一次短暫斷線整項就算失敗。背景工作隔幾秒再問同一個網址一次。
# 同一主機 5 分鐘內最多補問 3 次：對方整台沒回應時不會因此多敲。被拒絕（403、驗證頁）、限流、停手中、總時間到都不補問；網頁請求不多等。
# HOST_AGAIN 的主機在 get() 裡自動補（連線中斷、閘道錯誤）；其他呼叫端自己用 twice()（再加上回應逾時）。兩邊共用次數，補過的不再補第二次。
HOST_AGAIN = ("www.tpex.org.tw", "mopsfin.twse.com.tw", "data.gov.tw", "openapi.twse.com.tw")
BLIPS = (requests.ConnectionError, requests.Timeout, requests.exceptions.ChunkedEncodingError, requests.exceptions.ContentDecodingError)
GATEWAY = (502, 504, 520, 521, 522, 523, 524, 525)
AGAIN_WAIT, AGAIN_MAX, AGAIN_SPAN = 4.0, 3, 300.0
_again_at: Dict[str, list] = {}
_second: ContextVar[bool] = ContextVar("fetch_second_try", default=False)      # 這次已經是補問的那一次
PROBE_WAIT = 45.0                 # 試通的那一個還沒有結果時，其他請求先等這麼久

_limits: ContextVar[Optional[Tuple[float, int]]] = ContextVar("fetch_limits", default=None)
_lock = threading.Lock()
_host_until: Dict[str, float] = {}
_url_until: Dict[str, float] = {}
_down_until: Dict[str, float] = {}
_down_n: Dict[str, int] = {}
_down_round: Dict[str, int] = {}      # 連續停了幾輪
_TRIP_META = "host_down"          # 停手狀態留一份在資料庫（12/30）：重啟後接著停，不會每次重啟都重新等好幾個 12 秒
_trip_read = False
_trip_lock = threading.Lock()
_shared: Dict[str, Tuple[float, requests.Response]] = {}
_flight: Dict[str, threading.Lock] = {}


_slots = {h: threading.BoundedSemaphore(n) for h, n in HOST_SLOTS.items()}


class Stopped(requests.RequestException):
    """依規則停手。kind：refused／limited／down／deadline／too_large。"""

    def __init__(self, kind: str, detail: str):
        super().__init__(f"{kind}: {detail}")
        self.kind = kind


def _chunks(r):
    """有多少收多少（read1），不等湊滿一塊：對方慢慢吐資料時才量得到總時間。錯誤換成 requests 的類別，
    讀到一半逾時是 ReadTimeout（不當成連不上而重試）。"""
    raw = r.raw
    if not hasattr(raw, "read1"):
        yield from r.iter_content(4096)
        return
    try:
        while True:
            b = raw.read1(65536, decode_content=True)
            if not b:
                if getattr(raw, "length_remaining", 0):       # 說好的長度沒收滿
                    raise requests.exceptions.ChunkedEncodingError("回應不完整")
                return
            yield b
    except _u3.ReadTimeoutError as e:
        raise requests.ReadTimeout(e, request=r.request)
    except _u3.DecodeError as e:
        raise requests.exceptions.ContentDecodingError(e)
    except _u3.HTTPError as e:
        raise requests.exceptions.ChunkedEncodingError(e)


def bounded(orig, url, a, k):
    """實際送出請求。有設上限時改成邊收邊檢查，收完再把內容放回同一個回應物件。source_health 的包裝也呼叫這裡。"""
    lim = _limits.get()
    if lim is None or k.get("stream"):
        return orig(url, *a, **k)
    total, cap, *plain = lim                       # 第三個值：只補總時間上限的一般呼叫，不動共用入口的停手紀錄
    end = time.monotonic() + total
    r = orig(url, *a, **{**k, "stream": True})
    if not isinstance(r, requests.Response) or r.raw is None:      # 沒有底層連線＝內容已經在手上
        return r
    if not plain:
        _mark_status(url, r)                       # 看到狀態碼就記，不等內容收完（收到一半失敗也不會再打）
    parts, n = [], 0
    try:
        for chunk in _chunks(r):
            n += len(chunk)
            if n > cap:
                raise Stopped("too_large", f"超過 {cap // 1_000_000} MB")
            if time.monotonic() > end:
                raise Stopped("deadline", f"超過 {total:.0f} 秒")
            parts.append(chunk)
    except requests.ConnectionError as e:          # 收內容時逾時，requests 會報成連線錯誤：還原成逾時，才不會被當成斷線去補問
        if e.args and isinstance(e.args[0], _u3.ReadTimeoutError):
            raise requests.ReadTimeout(*e.args) from e
        raise
    finally:
        r.close()
    r._content, r._content_consumed = b"".join(parts), True
    return r


def _send(url, k):
    """呼叫當下的 requests.get：正式環境是 source_health 的計時包裝（裡面會走 bounded）。"""
    fn = requests.get
    if fn is requests.api.get and not getattr(requests, "_sh_installed", False):
        return bounded(fn, url, (), k)
    return fn(url, **k)


def _retry_after(r) -> float:
    v = str((getattr(r, "headers", None) or {}).get("Retry-After") or "").strip()
    if not v:
        return LIMIT_WAIT
    try:
        s = float(v)
    except ValueError:
        try:
            s = parsedate_to_datetime(v).timestamp() - time.time()
        except Exception:
            s = LIMIT_WAIT
    return max(1.0, min(LIMIT_MAX, s)) if s == s else LIMIT_WAIT


def _mark_status(url: str, r) -> None:
    """只看狀態碼與標頭決定要不要停手。"""
    code, now = r.status_code, time.monotonic()
    with _lock:
        if code == 429 or (code == 503 and r.headers.get("Retry-After")):
            h = urlsplit(url).hostname or ""
            _host_until[h] = max(_host_until.get(h, 0), now + _retry_after(r))
        elif code in _REFUSED:
            _url_until[url] = now + REFUSED_WAIT


def _mark_page(url: str, r) -> None:
    """200 但內容是驗證頁。"""
    if not isinstance(r, requests.Response) or r.status_code != 200:       # 測試替身也略過
        return
    import source_health
    if source_health.block_page(r):
        with _lock:
            _url_until[url] = time.monotonic() + REFUSED_WAIT


def _trip_load() -> None:
    """重啟後第一次要送給 HOST_TRIP 的主機時讀一次。只接續停手，不延長；讀不到就照沒有停手處理。"""
    global _trip_read
    if _trip_read:
        return
    with _trip_lock:                       # 同時進來的等第一個讀完，不會搶在讀到之前送出去
        if not _trip_read:
            _trip_read_db()
            _trip_read = True


def _trip_read_db() -> None:
    try:
        from state_store import store
        kept = store.get_meta(_TRIP_META) or {}
        with _lock:
            for h, (until, rnd) in kept.items():
                lim, left = HOST_TRIP.get(h), float(until) - time.time()
                if not lim or left < -86400:                   # 停完超過一天的舊紀錄不用
                    continue
                _down_n[h], _down_round[h] = lim[0], int(rnd)
                if left > 0:
                    _down_until[h] = time.monotonic() + min(left, lim[2])
    except Exception:
        pass


def _trip_save(h: str, wait: Optional[float]) -> None:
    """停手或恢復時各寫一次（一輪最多一次）；寫不進去不影響這次請求。"""
    try:
        from state_store import store
        kept = dict(store.get_meta(_TRIP_META) or {})
        if wait is None:
            if h not in kept:
                return
            kept.pop(h)
        else:
            kept[h] = [round(time.time() + wait), _down_round.get(h, 0)]
        store.set_meta(_TRIP_META, kept)
    except Exception:
        pass


def _told_wait(url: str) -> None:
    """排隊等到空位、真的要送之前再看一次：前面那個請求可能剛被限流或拒絕（1/1 審查）。"""
    now, h = time.monotonic(), urlsplit(url).hostname or ""
    with _lock:
        if _host_until.get(h, 0) > now:
            raise Stopped("limited", f"{h} 要求稍後再試，還有 {_host_until[h] - now:.0f} 秒")
        if _url_until.get(url, 0) > now:
            raise Stopped("refused", f"剛被對方拒絕，{_url_until[url] - now:.0f} 秒內不再送出")


def _within(t, left: float):
    """連線與等回應的秒數都不可超過剩下的總時間；沒有給的補上（對方接了連線卻不回應時才不會一直等）。"""
    con, rd = t if isinstance(t, tuple) else (t, t)
    if all(x is not None and x <= left for x in (con, rd)):
        return t
    return tuple(left if x is None else min(x, left) for x in (con, rd))


def _gate(url: str) -> None:
    now, h = time.monotonic(), urlsplit(url).hostname or ""
    if h in HOST_TRIP:
        _trip_load()
    with _lock:
        for d in (_host_until, _url_until, _down_until):
            for key in [x for x, t in d.items() if t <= now]:
                d.pop(key, None)
        if h in _host_until:
            raise Stopped("limited", f"{h} 要求稍後再試，還有 {_host_until[h] - now:.0f} 秒")
        if h in _down_until:
            raise Stopped("down", f"{h} 連續沒有回應，還有 {_down_until[h] - now:.0f} 秒再試")
        if url in _url_until:
            raise Stopped("refused", f"剛被對方拒絕，{_url_until[url] - now:.0f} 秒內不再送出")
        if h in HOST_TRIP and _down_n.get(h, 0) >= HOST_TRIP[h][0]:       # 停完了：這一個先去試，其他的等結果
            _down_until[h] = now + PROBE_WAIT


def note(url: str, ok: bool) -> None:
    """HOST_TRIP 裡的主機：記一次有沒有回應（有任何狀態碼就算有回應）。"""
    h = urlsplit(url).hostname or ""
    lim = HOST_TRIP.get(h)
    if not lim:
        return
    if ok:
        with _lock:
            was = _down_round.get(h, 0)
            for d in (_down_n, _down_round, _down_until):
                d.pop(h, None)
        if was:
            _trip_save(h, None)
        return
    wait = None
    with _lock:
        _down_n[h] = _down_n.get(h, 0) + 1
        now = time.monotonic()
        if _down_n[h] >= lim[0] and _down_until.get(h, 0) - now <= PROBE_WAIT:      # 同時送出的幾個一起失敗只算一輪
            wait = min(lim[2], lim[1] * 2 ** min(_down_round.get(h, 0), 10))
            _down_until[h] = now + wait
            _down_round[h] = _down_round.get(h, 0) + 1
    if wait is not None:
        _trip_save(h, wait)


def guarded(fn, url: str, **k):
    """自己送請求的模組用：停手中就不送（丟 Stopped），送出後記下有沒有回應、有沒有被限流。fn 是該模組的 requests.get。"""
    _gate(url)
    try:
        r = fn(url, **k)
    except (requests.ConnectionError, requests.Timeout):
        note(url, False)
        raise
    note(url, True)
    if isinstance(r, requests.Response):
        _mark_status(url, r)
    return r


def _may_again(url: str) -> bool:
    """這次短暫斷線可不可以補問一次。網頁請求不補問（使用者在等）。"""
    import req_budget
    if _second.get() or req_budget.in_request():
        return False
    h, now = urlsplit(url).hostname or "", time.monotonic()
    with _lock:
        used = _again_at[h] = [t for t in _again_at.get(h, []) if now - t < AGAIN_SPAN]
        if len(used) >= AGAIN_MAX:
            return False
        used.append(now)
    return True


def twice(fn, url: str):
    """執行 fn()；短暫斷線時隔幾秒再執行一次（規則見 BLIPS）。呼叫端自己已經有重試的不要用，次數會相乘。"""
    try:
        return fn()
    except BLIPS as e:
        if getattr(e, "asked_twice", False) or not _may_again(url):
            raise
    time.sleep(AGAIN_WAIT)
    return once_more(fn)


def once_more(fn):
    """補問的那一次：裡面不再自動補問（不然兩層相乘會送三次）。"""
    tok = _second.set(True)
    try:
        return fn()
    finally:
        _second.reset(tok)


def _take(url: str) -> Optional[requests.Response]:
    now = time.monotonic()
    with _lock:
        for key in [x for x, (t, _) in _shared.items() if t <= now]:
            _shared.pop(key, None)
        hit = _shared.get(url)
    return hit[1] if hit else None


def _keep(url: str, r, share: float) -> None:
    """只共用真的抓回來、狀態正常、解析得開又不是空的 JSON（壞掉或空的要讓呼叫端重試時真的重抓）；
    合計超過上限時先丟最早到期的，到期就清掉不佔記憶體。"""
    if not isinstance(r, requests.Response) or r.status_code != 200 or len(r.content) > SHARE_BYTES:
        return
    try:
        if not r.json():
            return
    except ValueError:
        return
    with _lock:
        if url in _url_until:                     # 200 但內容是驗證頁
            return
        _shared[url] = (time.monotonic() + share, r)
        while sum(len(x.content) for _, x in _shared.values()) > SHARE_BYTES:
            _shared.pop(min(_shared, key=lambda u: _shared[u][0]))
    t = threading.Timer(share + 0.5, _take, args=(url,))
    t.daemon = True
    t.start()


def get(url: str, *, total: float = TOTAL, max_bytes: int = MAX_BYTES, tries: int = 1, share: float = 0, **k):
    """同 requests.get。share 只用在沒有參數的完整檔網址。"""
    if not share or k.get("params"):
        return _get(url, total, max_bytes, tries, k)
    with _lock:
        lk = _flight.setdefault(url, threading.Lock())
    t0 = time.monotonic()
    if not lk.acquire(timeout=total):              # 同一份同時只抓一次，後到的等前一個的結果；等的時間也算在總時間內
        raise Stopped("deadline", f"等同一份資料超過 {total:.0f} 秒")
    try:
        hit = _take(url)
        if hit is not None:
            return hit
        r = _get(url, total - (time.monotonic() - t0), max_bytes, tries, k)
        _keep(url, r, share)
        return r
    finally:
        lk.release()


def _get(url, total, max_bytes, tries, k):
    end = time.monotonic() + total

    def room() -> bool:
        return end - time.monotonic() > AGAIN_WAIT + 3 and _may_again(url)
    if tries > 1 or (urlsplit(url).hostname or "") not in HOST_AGAIN:
        return _ask(url, total, max_bytes, tries, k)
    try:
        r = _ask(url, total, max_bytes, 1, k)
        if getattr(r, "status_code", 0) not in GATEWAY or not room():
            return r
    except requests.ReadTimeout:                   # 已經等了很久：要不要再等一輪由呼叫端決定（twice）
        raise
    except (requests.ConnectionError, requests.exceptions.ChunkedEncodingError, requests.exceptions.ContentDecodingError):
        if not room():
            raise
    time.sleep(AGAIN_WAIT)
    try:
        return _ask(url, end - time.monotonic(), max_bytes, 1, k)
    except BLIPS as e:
        e.asked_twice = True
        raise


def _ask(url, total, max_bytes, tries, k):
    end = time.monotonic() + total
    kept = lastfile.covers(url, k)                 # 櫃買開放資料：帶版本標記問有沒有更新（見 lastfile）
    for i in range(max(1, tries)):
        _gate(url)
        left = end - time.monotonic()
        if left <= 0:
            raise Stopped("deadline", f"超過 {total:.0f} 秒")
        h = urlsplit(url).hostname or ""
        slot = _slots.get(h)
        if slot is not None and not slot.acquire(timeout=left):       # 排隊的時間也算在總時間內
            raise Stopped("deadline", f"等 {h} 的空位超過 {total:.0f} 秒")
        left = max(0.5, end - time.monotonic())
        tok = _limits.set((left, max_bytes))
        try:
            if slot is not None:
                _told_wait(url)
            q = _patient(h, lastfile.ask(url, k) if kept else k, left)
            r = _send(url, {**q, "timeout": _within(q.get("timeout"), left)})
            note(url, True)
        except requests.ReadTimeout as e:
            note(url, False)
            if kept and (r := lastfile.recent(url)) is not None:
                return r
            if end - time.monotonic() <= 0.05:     # 等到總時間用完，和邊收邊等的情況回同一種原因
                raise Stopped("deadline", f"超過 {total:.0f} 秒") from e
            raise
        except (requests.exceptions.ChunkedEncodingError, requests.exceptions.ContentDecodingError):      # 只收到一半：手上有一小時內確認過的就用它
            if kept and (r := lastfile.recent(url)) is not None:
                return r
            raise
        except requests.ConnectionError:           # 含 ConnectTimeout；ReadTimeout 不在內
            note(url, False)
            if kept and (r := lastfile.recent(url)) is not None:
                return r
            if i + 1 >= tries or end - time.monotonic() <= 2 ** i:
                raise
            r = None
        finally:
            _limits.reset(tok)
            if slot is not None:
                slot.release()
        if r is None:                              # 先讓出空位再等，不占著位子睡
            time.sleep(2 ** i)
            continue
        if kept and getattr(r, "status_code", 0) == 304:
            same = lastfile.unchanged(url)
            if same is not None:
                return same
            lastfile.forget(url)                   # 手上那份壞了：不帶條件重抓一次
            return _ask(url, end - time.monotonic(), max_bytes, 1, k)
        _mark_page(url, r)
        if kept and url not in _url_until:         # 200 但內容是驗證頁的不留
            lastfile.keep(url, r)
        return r


def _patient(host: str, k: dict, left: float) -> dict:
    """背景工作對回應慢的主機放寬「等第一段回應」的秒數；連線逾時不變，只放寬、不縮短。"""
    k, want = dict(k), HOST_READ.get(host)
    if not want or k.get("timeout") is None:
        return k
    try:
        import req_budget
        if req_budget.in_request():
            return k
        from crawler import tune
        want = float(tune.value("wait:" + host, int(want)))         # 12/31：核准範圍內可再放寬，只會更久、不會更短
    except Exception:
        return k
    t = k["timeout"]
    con, rd = t if isinstance(t, tuple) else (t, t)
    if rd is not None and rd < min(want, left):
        k["timeout"] = (con, min(want, left))
    return k


def reset() -> None:
    """測試用：清掉停手與共用狀態。"""
    lastfile.reset()
    with _lock:
        _host_until.clear(); _url_until.clear(); _shared.clear(); _down_until.clear(); _down_n.clear(); _down_round.clear(); _again_at.clear()
