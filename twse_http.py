"""證交所報表端點連線：主機 www.twse.com.tw 失敗時，改用證交所另一台主機 wwwc.twse.com.tw 取同一份報表。

★ 2026-12-01 查證（docs/ai-governance/DECISION_LOG.md OPS-1201-TWSE-WWW-4）：
- 2026-11-30 19:00～2026-12-01 12:12（台北）www.twse.com.tw 從 Render 持續逾時或回非 JSON。
- wwwc.twse.com.tw 是證交所同網域的另一台主機（IP 不同：www 220.229.103.152、wwwc 122.147.34.31），
  提供同一套報表。2026-11-30 三大法人 T86 兩邊逐檔比對 1,354／1,354 列完全相同。
- 舊路徑 /fund/… 在 wwwc 會 302 轉址，要改用 /rwd/zh/fund/…（兩台主機都支援）；
  /exchangeReport/MI_MARGN、/announcement/…、/indicesReport/MI_5MINS_HIST、/rwd/zh/… 原路徑即可。

規則：只有主機失敗（連線錯誤、逾時、非 200、回應不是 JSON）才改用 wwwc；回應是 JSON 但 stat 不是 OK
（該日無資料）照原樣交回呼叫端，不換主機。主機失敗後 20 分鐘內直接走 wwwc，不再白等主機逾時。
"""
import logging
import time
from typing import Optional
from urllib.parse import urlsplit, urlunsplit

import requests

logger = logging.getLogger(__name__)

PRIMARY = "www.twse.com.tw"
ALT = "wwwc.twse.com.tw"
COOLDOWN = 1200
_down_until = 0.0
_alt_used = {"n": 0, "last": None}


def www_down() -> bool:
    return time.time() < _down_until


def mark_down(why: str):
    global _down_until
    if not www_down():
        logger.warning(f"www.twse.com.tw 連線失敗（{str(why)[:100]}），{COOLDOWN // 60} 分鐘內改用證交所備用主機 {ALT}")
    _down_until = time.time() + COOLDOWN


def alt_url(url: str) -> Optional[str]:
    """www.twse.com.tw 的網址 → wwwc.twse.com.tw 的同一份報表；不是證交所主站網址回 None。"""
    p = urlsplit(url)
    if (p.hostname or "").lower() != PRIMARY:
        return None
    path = p.path
    if path.startswith("/fund/"):
        path = "/rwd/zh" + path
    return urlunsplit((p.scheme, ALT, path, p.query, p.fragment))


def _is_json(r) -> bool:
    try:
        r.json()
        return True
    except Exception:
        return False


def get(url: str, **kw):
    """同 requests.get；證交所主站失敗時改用備用主機。兩邊都失敗時丟出最後一個例外或回最後一個回應。"""
    alt = alt_url(url)
    if alt is None:
        return requests.get(url, **kw)
    if not www_down():
        try:
            r = requests.get(url, **kw)
            if r.status_code == 200 and _is_json(r):
                return r
            why = f"HTTP {r.status_code}" if r.status_code != 200 else "回應不是 JSON"
        except Exception as e:
            why = f"{type(e).__name__} {str(e)[:80]}"
        mark_down(why)
    r2 = requests.get(alt, **kw)
    _alt_used["n"] += 1
    _alt_used["last"] = time.time()
    return r2


def status() -> dict:
    return {"www_down": www_down(), "down_until": _down_until or None, "alt_used": dict(_alt_used)}
