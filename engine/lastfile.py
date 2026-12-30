"""櫃買中心開放資料：留住每個檔案最近一次的內容與版本標記（2026-12-31，站主：櫃買中心與 FRED 最需要改善）。

正式環境 12/29～12/30 的失敗多集中在網站重啟後幾分鐘：記憶體清空，各模組同時把當天早就拿過的大檔整份重抓。
櫃買的檔案附有版本標記（ETag、Last-Modified），所以改成：
· 帶著上次的標記問「有沒有更新」。沒有更新時對方只回 304、不傳內容，直接用手上那份（和重抓一次完全相同）。
· 對方沒有回應時，一小時內才向對方確認過的那份可以先用；超過就照原本的方式當成失敗。
存在資料庫，重啟後還在。內容核對雜湊，對不上就丟掉重抓。每個網址只留一份。
只收沒有參數的開放資料網址；拒絕（403、驗證頁）與限流不適用，那些仍然照規則停手。
"""
import gzip
import hashlib
import logging
import threading
import time
from typing import Dict, Optional

import requests

logger = logging.getLogger(__name__)
PREFIXES = ("https://www.tpex.org.tw/openapi/v1/",)
FALLBACK_SEC = 3600.0             # 沒有回應時，最近確認過的內容最多用這麼久
_lock = threading.Lock()
_ready = False
_seen: Dict[str, Optional[Dict]] = {}


def covers(url: str, k: Dict) -> bool:
    return url.startswith(PREFIXES) and "?" not in url and not k.get("params") and not k.get("stream")


def _db():
    global _ready
    from state_store import USE_PG, store
    with _lock:
        if not _ready:
            with store._conn() as c:
                c.executescript(f"""
    CREATE TABLE IF NOT EXISTS engine_last (
        url TEXT PRIMARY KEY, etag TEXT NOT NULL, modified TEXT, sha256 TEXT NOT NULL, body {'BYTEA' if USE_PG else 'BLOB'} NOT NULL,
        changed_at DOUBLE PRECISION NOT NULL, checked_at DOUBLE PRECISION NOT NULL
    );
    """)
            _ready = True
    return store._conn()


def head(url: str) -> Optional[Dict]:
    """手上那份的版本標記與最近確認時間；沒有或資料庫讀不到回 None（照原本整份抓）。"""
    if url in _seen:
        return _seen[url]
    try:
        with _db() as c:
            r = c.execute("SELECT etag, modified, sha256, checked_at FROM engine_last WHERE url=?", (url,)).fetchone()
    except Exception as e:
        logger.warning(f"櫃買檔案版本讀取：{type(e).__name__}")
        return None
    _seen[url] = dict(r) if r else None
    return _seen[url]


def ask(url: str, k: Dict) -> Dict:
    """送出前加上「有沒有更新」的條件；手上沒有就不加。"""
    h = head(url)
    return {**k, "headers": {**(k.get("headers") or {}), "If-None-Match": h["etag"]}} if h else k


def _response(url: str, why: str) -> Optional[requests.Response]:
    h = head(url)
    try:
        with _db() as c:
            r = c.execute("SELECT sha256, body FROM engine_last WHERE url=?", (url,)).fetchone()
        b = gzip.decompress(bytes(r["body"])) if r else b""
        if not b or hashlib.sha256(b).hexdigest() != r["sha256"] or r["sha256"] != (h or {}).get("sha256"):
            raise ValueError("內容對不上")
    except Exception as e:
        logger.warning(f"櫃買檔案讀回：{type(e).__name__}，改為整份重抓")
        _seen.pop(url, None)
        return None
    out = requests.Response()
    out.status_code, out._content, out.url, out.encoding = 200, b, url, "utf-8"
    out.headers["Content-Type"] = "application/json"
    out.headers["X-Kept-Copy"] = why
    return out


def unchanged(url: str) -> Optional[requests.Response]:
    """對方回 304：更新確認時間並交回手上那份；內容壞了回 None，由呼叫端整份重抓。"""
    out = _response(url, "unchanged")
    if out is not None:
        now = time.time()
        _seen[url] = {**(_seen.get(url) or {}), "checked_at": now}
        try:
            with _db() as c:
                c.execute("UPDATE engine_last SET checked_at=? WHERE url=?", (now, url))
        except Exception as e:
            logger.warning(f"櫃買檔案確認時間：{type(e).__name__}")
    return out


def forget(url: str) -> None:
    """手上那份不能用：這次不帶條件，整份重抓。"""
    _seen[url] = None


def recent(url: str) -> Optional[requests.Response]:
    """對方沒有回應時用：一小時內確認過的那份；沒有就回 None（照原本當成失敗）。"""
    h = head(url)
    age = time.time() - float(h["checked_at"]) if h else None
    if age is None or not 0 <= age <= FALLBACK_SEC:
        return None
    out = _response(url, f"{age:.0f}")
    if out is not None:
        logger.info(f"櫃買沒有回應，先用 {age / 60:.0f} 分鐘前確認過的 {url.rsplit('/', 1)[-1]}")
    return out


def keep(url: str, r) -> None:
    """抓到新的一版：完整的 JSON 清單而且有版本標記才留。"""
    if not isinstance(r, requests.Response) or r.status_code != 200:
        return
    tag, b = r.headers.get("ETag") or "", r.content
    t = b.strip()
    if not tag or len(t) < 20 or not (t.startswith(b"[") and t.endswith(b"]")):
        return
    now, sha = time.time(), hashlib.sha256(b).hexdigest()
    try:
        with _db() as c:
            c.execute("INSERT INTO engine_last(url,etag,modified,sha256,body,changed_at,checked_at) VALUES(?,?,?,?,?,?,?) "
                      "ON CONFLICT (url) DO UPDATE SET etag=excluded.etag, modified=excluded.modified, sha256=excluded.sha256, "
                      "body=excluded.body, changed_at=excluded.changed_at, checked_at=excluded.checked_at",
                      (url, tag, r.headers.get("Last-Modified") or "", sha, gzip.compress(b, 6, mtime=0), now, now))
        _seen[url] = {"etag": tag, "modified": r.headers.get("Last-Modified") or "", "sha256": sha, "checked_at": now}
    except Exception as e:
        _seen.pop(url, None)
        logger.warning(f"櫃買檔案存檔：{type(e).__name__}")


def reset() -> None:
    """測試用。"""
    _seen.clear()
