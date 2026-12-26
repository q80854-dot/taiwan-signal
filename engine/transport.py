"""取得位元組的方式。每種方式都回 Response；上層不知道也不依賴底下是哪一種。

規則（所有方式一致）：照實標示身分；遇到驗證頁、403、429、307 一律當失敗並停手，不換身分、不重試去試探、
不解驗證碼。瀏覽器方式只保留接口：只有「需要執行頁面程式才能取得、且該網站允許自動化存取」的來源才可以用，
啟用前要站主核准（會增加記憶體與部署體積）。2026-12-26 實測目前登記的官方端點都不需要瀏覽器。
"""
import re
import time
from dataclasses import dataclass, field
from typing import Dict, Protocol
from urllib.parse import urlsplit

UA = {"User-Agent": "Mozilla/5.0 (compatible; TaiwanSignal/1.0)"}
MAX_BYTES = 20_000_000
_CHALLENGE = re.compile(rb"cf-chl|challenge-platform|Just a moment|SECURITY REASONS", re.I)


class FetchError(Exception):
    """kind：blocked（被擋，停手）／http／network／too_large／unavailable。"""

    def __init__(self, kind: str, detail: str = ""):
        super().__init__(f"{kind}: {detail}"[:300])
        self.kind = kind


@dataclass
class Response:
    body: bytes
    status: int
    url: str
    ms: int
    transport: str
    headers: Dict[str, str] = field(default_factory=dict)


class Transport(Protocol):
    name: str

    def fetch(self, url: str) -> Response: ...


class HttpTransport:
    name = "http"
    timeout = (8, 45)

    def fetch(self, url: str) -> Response:
        import requests
        t0 = time.monotonic()
        try:
            if (urlsplit(url).hostname or "") == "www.twse.com.tw":
                import twse_http                     # 主站失敗時改用證交所自己的備用主機，沿用既有冷卻
                r = twse_http.get(url, headers=UA, timeout=self.timeout)
            else:
                r = requests.get(url, headers=UA, timeout=self.timeout)
        except requests.RequestException as e:
            raise FetchError("network", type(e).__name__)
        body = r.content or b""
        if r.status_code in (307, 403, 429) or _CHALLENGE.search(body[:6000]):
            raise FetchError("blocked", f"HTTP {r.status_code}")
        if r.status_code != 200:
            raise FetchError("http", f"HTTP {r.status_code}")
        if len(body) > MAX_BYTES:
            raise FetchError("too_large", str(len(body)))
        keep = {k.lower(): v for k, v in r.headers.items() if k.lower() in ("etag", "last-modified", "content-type")}
        return Response(body, r.status_code, str(getattr(r, "url", "") or url), int((time.monotonic() - t0) * 1000),
                        self.name, keep)


class BrowserTransport:
    """保留接口，未啟用。"""
    name = "browser"

    def fetch(self, url: str) -> Response:
        raise FetchError("unavailable", "瀏覽器方式尚未啟用（需站主核准，且來源要允許自動化存取）")


TRANSPORTS: Dict[str, Transport] = {"http": HttpTransport(), "browser": BrowserTransport()}


def fetch(name: str, url: str) -> Response:
    t = TRANSPORTS.get(name)
    if t is None:
        raise FetchError("unavailable", f"沒有這種方式：{name}")
    return t.fetch(url)
