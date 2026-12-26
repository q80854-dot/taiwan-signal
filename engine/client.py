"""資料引擎階段 3：官方開放資料的共用抓取入口（2026-12-27）。

用法和 requests.get 相同，回傳的也是 requests 的回應，解析程式不用改。多出來的規則所有來源一致：
· 總時間上限：requests 的 timeout 只管「多久沒收到下一段」，對方慢慢吐資料時會拖很久；這裡另外限制整次最多幾秒。
· 回應大小上限：超過就中止，不把整份讀進記憶體。
· 只有「連不上」才重試，間隔逐次拉長；讀到一半逾時不重試（對方可能正忙）。預設不重試，和原本次數相同。
· 被拒絕（403、驗證頁、證交所 307 阻擋頁）就停手：同一個網址 60 秒內不再送出，不換身分、不試探。
· 被限流（429，或 503 帶 Retry-After）：依對方指定的時間等，整台主機在那之前都不送出（沒寫就 60 秒，最多 15 分鐘）。
· 同一份大檔 60 秒內共用（share），不重複抓；失敗的結果不共用。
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

TOTAL = 90.0                      # 整次最多幾秒（目前最慢的官方大檔約 40 秒）
MAX_BYTES = 40_000_000            # 目前最大的官方大檔約 6 MB
REFUSED_WAIT = 60.0
LIMIT_WAIT, LIMIT_MAX = 60.0, 900.0
SHARE_BYTES = 24_000_000          # 共用中的內容合計上限
_REFUSED = (307, 401, 403)

_limits: ContextVar[Optional[Tuple[float, int]]] = ContextVar("fetch_limits", default=None)
_lock = threading.Lock()
_host_until: Dict[str, float] = {}
_url_until: Dict[str, float] = {}
_shared: Dict[str, Tuple[float, requests.Response]] = {}
_flight: Dict[str, threading.Lock] = {}


class Stopped(requests.RequestException):
    """依規則停手。kind：refused／limited／deadline／too_large。"""

    def __init__(self, kind: str, detail: str):
        super().__init__(f"{kind}: {detail}")
        self.kind = kind


def bounded(orig, url, a, k):
    """實際送出請求。有設上限時改成邊收邊檢查，收完再把內容放回同一個回應物件。source_health 的包裝也呼叫這裡。"""
    lim = _limits.get()
    if lim is None or k.get("stream"):
        return orig(url, *a, **k)
    total, cap = lim
    end = time.monotonic() + total
    r = orig(url, *a, **{**k, "stream": True})
    if not isinstance(r, requests.Response):
        return r
    parts, n = [], 0
    try:
        for chunk in r.iter_content(65536):
            n += len(chunk)
            if n > cap:
                raise Stopped("too_large", f"超過 {cap // 1_000_000} MB")
            if time.monotonic() > end:
                raise Stopped("deadline", f"超過 {total:.0f} 秒")
            parts.append(chunk)
    except requests.ConnectionError as e:          # requests 把「讀到一半逾時」也包成 ConnectionError；分開才不會被當成連不上而重試
        raise requests.ReadTimeout(e, request=getattr(r, "request", None))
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


def _note(url: str, r) -> None:
    """看回應決定之後要不要停手。"""
    if not isinstance(r, requests.Response):       # 測試替身
        return
    import source_health
    code, now = getattr(r, "status_code", None), time.monotonic()
    hd = getattr(r, "headers", None) or {}
    with _lock:
        if code == 429 or (code == 503 and hd.get("Retry-After")):
            h = urlsplit(url).hostname or ""
            _host_until[h] = max(_host_until.get(h, 0), now + _retry_after(r))
        elif code in _REFUSED or (code == 200 and source_health.block_page(r)):
            _url_until[url] = now + REFUSED_WAIT


def _gate(url: str) -> None:
    now, h = time.monotonic(), urlsplit(url).hostname or ""
    with _lock:
        for d in (_host_until, _url_until):
            for key in [x for x, t in d.items() if t <= now]:
                d.pop(key, None)
        if h in _host_until:
            raise Stopped("limited", f"{h} 要求稍後再試，還有 {_host_until[h] - now:.0f} 秒")
        if url in _url_until:
            raise Stopped("refused", f"剛被對方拒絕，{_url_until[url] - now:.0f} 秒內不再送出")


def _take(url: str) -> Optional[requests.Response]:
    now = time.monotonic()
    with _lock:
        for key in [x for x, (t, _) in _shared.items() if t <= now]:
            _shared.pop(key, None)
        hit = _shared.get(url)
    return hit[1] if hit else None


def _keep(url: str, r, share: float) -> None:
    """只共用真的抓回來、狀態正常、看起來是 JSON 的回應；合計超過上限時先丟最早到期的，到期就清掉不佔記憶體。"""
    if not isinstance(r, requests.Response) or r.status_code != 200 or len(r.content) > SHARE_BYTES \
            or r.content.lstrip()[:1] not in (b"[", b"{"):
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
    with lk:                                       # 同一份同時只抓一次，後到的等前一個的結果
        hit = _take(url)
        if hit is not None:
            return hit
        r = _get(url, total, max_bytes, tries, k)
        _keep(url, r, share)
        return r


def _get(url, total, max_bytes, tries, k):
    end = time.monotonic() + total
    for i in range(max(1, tries)):
        _gate(url)
        left = end - time.monotonic()
        if left <= 0:
            raise Stopped("deadline", f"超過 {total:.0f} 秒")
        tok = _limits.set((left, max_bytes))
        try:
            r = _send(url, dict(k))
        except requests.ConnectionError:           # 含 ConnectTimeout；ReadTimeout 不在內
            if i + 1 >= tries or end - time.monotonic() <= 2 ** i:
                raise
            time.sleep(2 ** i)
            continue
        finally:
            _limits.reset(tok)
        _note(url, r)
        return r


def reset() -> None:
    """測試用：清掉停手與共用狀態。"""
    with _lock:
        _host_until.clear(); _url_until.clear(); _shared.clear()
