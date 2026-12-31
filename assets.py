"""首頁拆檔與長期快取（2026-12-02，Codex 實作規劃 P2：docs/research/codex/codex_20261202_impl_plan_v1_answer.md 第 3 章）。

templates/dashboard.html 是由 templates/dashboard/ 分段原始檔串接產生的產物（scripts/build_dashboard.py；
開發與既有測試照舊讀它）。程式啟動時：
  · 把 <head> 裡第 2 個起的 <style> 區塊依原順序合併成一個 CSS 檔；把 body 裡最大的主程式 <script> 抽成一個 JS 檔；
  · 檔名帶內容雜湊（dash.<sha256 前 12 碼>.css／.js），內容不變網址就不變，可用 `immutable` 長期快取；
  · 首頁殼（HTML）只剩版面與兩個引用，仍用 no-cache＋ETag 每次驗證。
部署交接（新舊兩台並存）時，舊頁面可能打到新實例、新頁面可能打到舊實例：每台啟動時都把自己的資產寫進資料庫
（static_assets，保留 14 天），任何一台都能從資料庫取回另一版的檔案，所以兩個方向都不會 404。
上線分兩段：P2a 先讓所有實例具備 /assets/ 路由與資料庫資產（首頁仍是原本內嵌版）；P2b 再把首頁切成殼。
12/28：站主專用的樣式、版面與程式不送給會員（兩種身分各有自己的一組檔案）；送出前去掉註解與縮排（page_slim.py）。
12/28：主程式裡標了 lazy 的段落（個股 stk、市場 mkt、日曆 cal）再各自拆成一個檔，第一次用到才載入（前端 lzDo，見 30-core.js）。
環境變數 DASH_LAZY=0 可關掉，回到一次載完。
保留的內嵌部分（執行順序敏感）：最前面的小樣式、主題初始化腳本、Chart.js（SRI）、最後的小腳本。
"""
import base64
import hashlib
import json
import logging
import os
import re
import threading
import time
from typing import Dict, Optional, Tuple

logger = logging.getLogger(__name__)

_DIR = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(_DIR, "templates", "dashboard.html")
RETAIN_DAYS = 14
_lock = threading.Lock()
_state: Dict = {"mtime": None}
_TAG = re.compile(r"<(style|script)([^>]*)>")
CTYPES = {"css": "text/css; charset=utf-8", "js": "text/javascript; charset=utf-8"}


def _blocks(s: str):
    """依瀏覽器解析規則（找第一個對應的結束標籤）列出 style／script 區塊：(tag, start, content_start, content_end, end, attrs)。"""
    out, pos = [], 0
    while True:
        m = _TAG.search(s, pos)
        if not m:
            return out
        tag = m.group(1)
        ce = s.find(f"</{tag}>", m.end())
        if ce < 0:
            return out
        end = ce + len(f"</{tag}>")
        out.append((tag, m.start(), m.end(), ce, end, m.group(2)))
        pos = end


def _slim(kind: str, body: str) -> str:
    """去掉註解與縮排；看不懂的寫法照原文送，不影響網站。"""
    if os.environ.get("DASH_SLIM", "1").strip() == "0":
        return body
    try:
        import page_slim
        return getattr(page_slim, kind)(body)
    except Exception as e:
        logger.warning(f"assets: 去註解失敗，照原文送出（{kind}）：{type(e).__name__}: {e}")
        return body


_LAZY_RX = re.compile(r"^/\*lazy:start ([a-z]+)\*/\n(.*?)^/\*lazy:end\*/\n?", re.S | re.M)
_ENTRY_RX = re.compile(r"^/\*lazy:entry ([a-z]+) ([^*]*)\*/$", re.M)
_LZ_MAP = "const LZ_SRC={};"


def lazy_parts(js: str) -> Tuple[str, Dict[str, str]]:
    """主程式 → (先載入的部分, {組名: 用到才載入的程式})。entry 列的函式在先載入的部分補上同名接頭；
    標記不成對、接頭名稱重複等看不懂的情況一律不拆（照舊一次載完）。"""
    if os.environ.get("DASH_LAZY", "1").strip() == "0" or js.count(_LZ_MAP) != 1:
        return js, {}
    parts: Dict[str, str] = {}
    for k, body in _LAZY_RX.findall(js):
        parts[k] = parts.get(k, "") + body
    core = _LAZY_RX.sub("", js)
    if not parts or "/*lazy:start" in core or "/*lazy:end" in core or any("/*lazy:" in v for v in parts.values()):
        return js, {}
    fn = lambda n, t: re.search(r"^(?:async )?function " + re.escape(n) + r"\(", t, re.M)
    stubs = []
    for k, names in _ENTRY_RX.findall(core):
        for n in names.split():
            if k in parts and fn(n, parts[k]):                    # 站主專用的函式在會員版不存在，不補接頭
                if fn(n, core):
                    return js, {}
                stubs.append(f'function {n}(){{return lzStub("{k}","{n}",arguments);}}\n')
    return core.rstrip() + "\n" + "".join(stubs), parts


def _slim_shell(shell: str) -> str:
    """首頁殼也不送註解：版面的 <!-- -->、留在頁面裡的小段樣式與腳本。這些註解只給維護者看。"""
    if os.environ.get("DASH_SLIM", "1").strip() == "0":
        return shell
    out, pos = [], 0
    drop = lambda t: re.sub(r"[ \t]*<!--.*?-->[ \t]*\n?", "", t, flags=re.S)
    for tag, a, cs, ce, end, attrs in _blocks(shell):
        body = shell[cs:ce]
        out += [drop(shell[pos:a]), shell[a:cs], body if "src=" in attrs or not body.strip() else _slim("css" if tag == "style" else "js", body), shell[ce:end]]
        pos = end
    return "".join(out) + drop(shell[pos:])


def split(html: str) -> Tuple[str, Dict[str, Tuple[bytes, str]]]:
    """回傳 (首頁殼 HTML, {檔名: (內容 bytes, content-type)})。無法安全拆分時回傳原文與空資產。"""
    head_end = html.find("</head>")
    bl = _blocks(html)
    styles = [b for b in bl if b[0] == "style" and b[1] < head_end and "src=" not in b[5]]
    scripts = [b for b in bl if b[0] == "script" and b[1] > head_end and "src=" not in b[5]]
    if len(styles) < 2 or not scripts or head_end < 0:
        return html, {}
    css_blocks = styles[1:]                                   # 第一個極小樣式在 <title> 前，保留內嵌
    main = max(scripts, key=lambda b: b[3] - b[2])            # 主程式＝body 裡最大的內嵌腳本
    if main[3] - main[2] < 50_000:
        return html, {}
    css = "\n".join(html[b[2]:b[3]] for b in css_blocks)
    js = html[main[2]:main[3]]
    core, parts = lazy_parts(js)
    lazy: Dict[str, Tuple[bytes, str]] = {}
    urls = {}
    for k, body in parts.items():
        b = _slim("js", body).encode("utf-8")
        n = f"dash.{hashlib.sha256(b).hexdigest()[:12]}.js"
        lazy[n], urls[k] = (b, CTYPES["js"]), "/assets/" + n
    core = _slim("js", core)
    if urls and core.count(_LZ_MAP) == 1:                     # 檔名寫進主程式，兩邊一定是同一版
        js = core.replace(_LZ_MAP, "const LZ_SRC=" + json.dumps(urls, separators=(",", ":")) + ";")
    else:
        js, lazy = _slim("js", js), {}
    css_b, js_b = _slim("css", css).encode("utf-8"), js.encode("utf-8")
    css_name = f"dash.{hashlib.sha256(css_b).hexdigest()[:12]}.css"
    js_name = f"dash.{hashlib.sha256(js_b).hexdigest()[:12]}.js"
    # 由後往前替換，避免位移
    edits = [(main[1], main[4], f'<script src="/assets/{js_name}"></script>')]
    edits.append((css_blocks[0][1], css_blocks[0][4], f'<link rel="stylesheet" href="/assets/{css_name}">'))
    for b in css_blocks[1:]:
        edits.append((b[1], b[4], ""))
    shell = html
    for a, z, rep in sorted(edits, key=lambda e: -e[0]):
        shell = shell[:a] + rep + shell[z:]
    shell = _slim_shell(shell)
    return shell, {css_name: (css_b, CTYPES["css"]), js_name: (js_b, CTYPES["js"]), **lazy}


def _load() -> Dict:
    """讀原始檔並拆分（檔案改動時重新拆，方便本機開發）。"""
    try:
        mt = os.path.getmtime(SRC)
    except OSError:
        return _state
    if _state.get("mtime") == mt:
        return _state
    with _lock:
        if _state.get("mtime") == mt:
            return _state
        html = open(SRC, encoding="utf-8").read()
        shell, assets = split(html)
        shell_b = shell.encode("utf-8")
        pub_shell, pub_assets = split(strip_owner_only(html))      # 會員版：自己的一組檔案
        pub_b = pub_shell.encode("utf-8")
        for k in [k for k in _state if k.endswith("_pub")]:      # 舊版的非站主版本一併作廢
            _state.pop(k, None)
        _state.update({"mtime": mt, "shell": shell_b, "full": html.encode("utf-8"), "assets": {**assets, **pub_assets},
                       "shell_pub": (pub_b, hashlib.sha256(pub_b).hexdigest()[:20]),
                       "shell_etag": hashlib.sha256(shell_b).hexdigest()[:20],
                       "full_etag": hashlib.sha256(html.encode("utf-8")).hexdigest()[:20]})
        logger.info(f"assets: 首頁拆檔 殼 {len(shell_b) // 1024} KB、資產 "
                    + "、".join(f"{k} {len(v[0]) // 1024} KB" for k, v in assets.items())
                    + "；會員版 " + "、".join(f"{k} {len(v[0]) // 1024} KB" for k, v in pub_assets.items()))
    return _state


def shell_enabled() -> bool:
    """P2b（2026-12-02）：預設送首頁殼。回滾不需改程式：在 Render 設環境變數 DASH_SPLIT_SHELL=0 即回到整份內嵌版。"""
    return os.environ.get("DASH_SPLIT_SHELL", "1").strip() != "0"


_OWNER_RX = re.compile(r"<!--owner-only:start.*?<!--owner-only:end-->", re.S)
# 12/28：主程式裡站主專用的整段（標記各佔一行、切在最上層敘述之間）也不送給會員。
# 會員版自己的程式不可呼叫被拿掉的函式（tests/test_member_slim_1228.py 會檢查）
_OWNER_JS_RX = re.compile(r"^/\*owner-only:start[^\n]*\n.*?^/\*owner-only:end\*/\n?", re.S | re.M)


def strip_owner_only(html: str) -> str:
    """2026-12-20 UI 稽核：站主內部更新紀錄（維運細節）原本整段送給所有人、只用 CSS 藏起來，看原始碼就讀得到。
    非站主的頁面在伺服器端整段拿掉（以 <!--owner-only:start…--> … <!--owner-only:end--> 標記）。"""
    return _OWNER_JS_RX.sub("", _OWNER_RX.sub("", html))


def _public(st: Dict, key: str) -> Tuple[bytes, str]:
    """非站主版本：(內容, ETag) 存成一個項目，並在鎖內確認仍是同一版原始檔才寫入（12/20 Codex 審查：避免並行時讀到半套或舊版）。"""
    pk = key + "_pub"
    v = st.get(pk)
    if v is None:
        src, mt = st[key], st.get("mtime")
        b = strip_owner_only(src.decode("utf-8")).encode("utf-8")
        v = (b, hashlib.sha256(b).hexdigest()[:20])
        with _lock:
            if st.get("mtime") == mt and st.get(key) is src:
                st[pk] = v
    return v


def page(owner: bool = True) -> Tuple[bytes, str]:
    """回傳 (首頁 HTML bytes, ETag)。拆檔失敗或未開啟時回原本內嵌版。owner=False 時拿掉站主專屬段落（ETag 也不同）。"""
    st = _load()
    key = "shell" if (shell_enabled() and st.get("assets")) else "full"
    if owner:
        return st[key], st[key + "_etag"]
    return _public(st, key)


_inline: Dict[str, Tuple[str, ...]] = {}


def inline_script_hashes(body: bytes, etag: str) -> Tuple[str, ...]:
    """這一份首頁裡每段內嵌腳本的 SHA-256（給 CSP 的 script-src-elem 用，見 app._page_csp）。
    從實際送出的內容算，所以頁面改了不必手動更新；同一個 ETag 只算一次。"""
    v = _inline.get(etag)
    if v is None:
        html = body.decode("utf-8")
        v = tuple(sorted({"'sha256-" + base64.b64encode(hashlib.sha256(html[b[2]:b[3]].encode("utf-8")).digest()).decode() + "'"
                          for b in _blocks(html) if b[0] == "script" and "src=" not in b[5]}))
        if len(_inline) >= 8:
            _inline.clear()
        _inline[etag] = v
    return v


# ───────── 資料庫保存（跨版本交接）─────────
_db_ready = False


def _ensure_db():
    global _db_ready
    if _db_ready:
        return
    from state_store import store
    with store._conn() as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS static_assets (name TEXT PRIMARY KEY, ctype TEXT, body TEXT, created_at BIGINT)")
    _db_ready = True


def persist() -> int:
    """把本版資產寫進資料庫（已存在不動），並清掉超過保留期的舊版。回傳新寫入數。失敗不影響服務。"""
    try:
        st = _load()
        _ensure_db()
        from state_store import store, USE_PG
        n = 0
        now = int(time.time())
        with store._conn() as conn:
            for name, (body, ctype) in (st.get("assets") or {}).items():
                sql = ("INSERT INTO static_assets (name, ctype, body, created_at) VALUES (?,?,?,?) "
                       + ("ON CONFLICT (name) DO NOTHING" if USE_PG else "ON CONFLICT (name) DO NOTHING"))
                cur = conn.execute(sql, (name, ctype, body.decode("utf-8"), now))
                n += 1 if (cur.rowcount or 0) > 0 else 0
            conn.execute("DELETE FROM static_assets WHERE created_at < ?", (now - RETAIN_DAYS * 86400,))
        return n
    except Exception as e:
        logger.warning(f"assets.persist: {e}")
        return 0


_db_cache: Dict[str, Tuple[bytes, str]] = {}
_br: Dict[str, bytes] = {}


def precompress() -> int:
    """12/27：本版資產用最高級 brotli 壓一次放記憶體（檔名含雜湊、內容不變，壓一次就夠）。開機時在背景執行緒跑；
    還沒壓好或沒有套件時照送原檔，由邊緣壓縮。回傳壓好的檔數。
    12/31：壓好的結果存進資料庫，同一版重新啟動（每交易日 16:15）直接取回，不再重壓（約 5 秒處理器時間）。"""
    try:
        import brotli
    except ImportError:
        return 0
    want = _load().get("assets") or {}
    for k in [k for k in _br if k not in want]:
        _br.pop(k, None)
    todo = [k for k in want if k not in _br]
    saved = _load_br(todo)
    for name in todo:
        body = want[name][0]
        try:                                             # 解開後要和本版內容完全相同才採用
            if name in saved and brotli.decompress(saved[name]) == body:
                _br[name] = saved[name]
                continue
        except brotli.error:
            pass
        _br[name] = brotli.compress(body, mode=brotli.MODE_TEXT, quality=11)
        _save_br(name)
        time.sleep(0.05)
    return len(_br)


def _load_br(names) -> Dict[str, bytes]:
    if not names:
        return {}
    try:
        _ensure_db()
        from state_store import store
        with store._conn() as conn:
            rows = conn.execute(f"SELECT name, body FROM static_assets WHERE name IN ({','.join('?' * len(names))})",
                                tuple(n + ".br" for n in names)).fetchall()
        return {r["name"][:-3]: base64.b64decode(r["body"]) for r in rows}
    except Exception as e:
        logger.warning(f"assets: 壓縮檔讀取失敗，改重新壓縮：{type(e).__name__}")
        return {}


def _save_br(name: str) -> None:
    """名稱加 .br 存同一張表：網址格式檢查不收這種名稱，對外拿不到；和原檔一樣過保留期就清。"""
    try:
        from state_store import store
        with store._conn() as conn:
            conn.execute("INSERT INTO static_assets (name, ctype, body, created_at) VALUES (?,?,?,?) "
                         "ON CONFLICT (name) DO UPDATE SET body=excluded.body, created_at=excluded.created_at",
                         (name + ".br", "br", base64.b64encode(_br[name]).decode("ascii"), int(time.time())))
    except Exception as e:
        logger.warning(f"assets: 壓縮檔沒有存進資料庫（不影響服務）：{type(e).__name__}")


def brotli_of(name: str) -> Optional[bytes]:
    return _br.get(name)


def get(name: str) -> Optional[Tuple[bytes, str]]:
    """本版記憶體 → 先前從資料庫取過的 → 資料庫（另一版的檔案）。"""
    if not re.fullmatch(r"dash\.[0-9a-f]{12}\.(css|js)", name or ""):
        return None
    st = _load()
    if name in (st.get("assets") or {}):
        return st["assets"][name]
    if name in _db_cache:
        return _db_cache[name]
    try:
        _ensure_db()
        from state_store import store
        with store._conn() as conn:
            r = conn.execute("SELECT ctype, body FROM static_assets WHERE name=?", (name,)).fetchone()
        if r:
            r = dict(r)
            v = (r["body"].encode("utf-8"), r["ctype"])
            if len(_db_cache) > 20:
                _db_cache.clear()
            _db_cache[name] = v
            return v
    except Exception as e:
        logger.warning(f"assets.get({name}): {e}")
    return None
