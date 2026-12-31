"""2026-12-31 防護定義（站主專用）：有版本、每天自動更新的「常見探測網址」辨識資料。資料而已，不是程式。

- 內建一份固定的基本版；另外從自己網站的紀錄學：沒登入、又開過內建定義網址的來源，同時還開了哪些本站沒有的網址。
- 學的條件：同一個月內至少 3 個不同網路、跨 2 天以上；本站任何網址（現在有的、曾經有的）、一般人可能打錯的網址都不學。
- 只存小寫、去掉參數的網址路徑；來源是每月換金鑰、不能還原的代號，30 天後刪除。有登入的人一律不看。
- 每次更新先對本站所有網址自我檢查，有一條會誤判就不更新、保留舊版。最多 200 條，90 天沒再出現就移除，保留最近 10 版。
- 只能增加辨識：不能關掉既有防護、不能放寬限制、不能改權限。資料庫無法讀取時用內建版。
任何錯誤都不影響網站回應。
"""
import hashlib
import hmac
import json
import logging
import os
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

import security_rules as R

logger = logging.getLogger(__name__)
TPE = timezone(timedelta(hours=8))
META = "sec_defs"
MAX_ITEMS, KEEP_VERS, OFF_MAX = 200, 10, 500
MIN_SRC, MIN_DAYS = 3, 2
SEEN_KEEP, ITEM_KEEP = 30, 90          # 天：學習用的紀錄、一條定義多久沒再出現就移除
SRC_MAX, PER_SRC, DAY_ROWS = 500, 30, 1000      # 記憶體裡最多看幾個來源、每個來源最多幾個網址、一天最多存幾筆
HIT = "hit"                            # 紀錄表的來源欄：已學會的定義又出現（只記日期，不記來源）

# ───────── 內建基本版（改了要一起換 BASE_VER）─────────
BASE_VER = "2026-12-31"
BASE_NAMES = (".aws", ".ssh", ".svn", ".hg", ".ds_store", ".htaccess", ".htpasswd", ".vscode", ".idea", ".docker", ".npmrc", ".bash_history",
              "_ignition", "actuator", "adminer", "boaform", "druid", "drupal", "hnap1", "hudson", "jenkins", "joomla", "myadmin",
              "phpinfo", "pma", "server-status", "solr", "telescope", "wordpress", "xmlrpc")
BASE_EXT = ("asp", "aspx", "bak", "cgi", "jsp", "sql")
_BASE = re.compile(r"(?:^|/)(?:" + "|".join(map(re.escape, BASE_NAMES)) + r")(?:[/.]|$)|\.(?:" + "|".join(BASE_EXT) + r")$", re.I)

# 不學的網址：曾經有過的、瀏覽器或搜尋引擎會自己要的、一般人可能會打的
_PAST = frozenset({"fonts"})
_HUMAN = frozenset("""about account accounts ads app article articles blog calendar chart charts contact dashboard en etf faq favicon feed help home index
    join login logout m market markets me member members mobile news notice page pages portfolio pricing profile quote quotes radar register report
    reports rss search settings sign-in signin signup sitemap stock stocks support tw user users watchlist zh zh-tw""".split())
_ASSET = re.compile(r"\.(?:avif|css|gif|html?|ico|jpe?g|js|json|map|mp4|pdf|png|svg|txt|webmanifest|webp|woff2?|xml)$")
_OK = re.compile(r"/[a-z0-9._/-]{3,79}")
# 常用流程：任何一版定義都不可以碰到這些
FLOWS = ("/", "/auth/google", "/auth/google/callback", "/auth/owner-code", "/auth/logout", "/healthz", "/health", "/trading", "/privacy", "/terms",
         "/api/me", "/api/state", "/api/public/heartbeat", "/robots.txt", "/favicon.ico", "/sw.js", "/manifest.webmanifest", "/sitemap.xml",
         "/login", "/index.html", "/apple-touch-icon.png", "/.well-known/security.txt")
_DDL = "CREATE TABLE IF NOT EXISTS sec_path (path TEXT, src TEXT, day TEXT, PRIMARY KEY (path, src, day));"

_ready = {"ok": False}
_lock = threading.Lock()               # 請求會用到：只包記憶體運算
_mut = threading.RLock()               # 更新、停用、回復一次只做一個
_mem: Dict = {"ver": "", "items": {}}  # 目前生效的學到定義：路徑 -> 編號
_seen: Dict[str, Dict] = {}            # 來源（每次啟動換金鑰的代號）-> {"at", "bad", "paths"}
_rows: Dict[tuple, int] = {}           # 等著寫進資料庫的（路徑, 來源代號, 日期）
_segs: Dict = {"v": None}


def _store():
    from state_store import SecureStore, store
    return SecureStore(store)


def _conn():
    if not _ready["ok"]:
        with _store()._conn() as c:
            c.executescript(_DDL)
        _ready["ok"] = True
    return _store()._conn()


def _day(ts: float) -> str:
    return datetime.fromtimestamp(ts, TPE).strftime("%Y-%m-%d")


def _app():
    import app
    return app.app


def _label(day: str, items) -> str:
    """版本號：日期＋內容雜湊（內建與學到的一起算）。"""
    return day + "-" + hashlib.sha256(json.dumps([R.EXPECTED_HASH, _BASE.pattern, sorted(items)]).encode()).hexdigest()[:6]


def did(path: str) -> str:
    return hashlib.sha256(path.encode()).hexdigest()[:8]


# ───────── 比對（只有本站沒有的網址才會呼叫）─────────

def norm(path: str) -> str:
    """小寫、去掉重複與結尾的斜線；太長、含特殊字元、連續 4 位以上數字（代號、編號）、過長的一段都回空字串。"""
    p = re.sub(r"/{2,}", "/", (path or "")[:200].lower()).rstrip("/")
    if not _OK.fullmatch(p) or re.search(r"\d{4}", p) or p.count("/") > 6 or any(len(s) > 32 for s in p.split("/")):
        return ""
    return p


def base(path: str) -> bool:
    return bool(_BASE.search((path or "")[:300]))


def learned(path: str) -> str:
    """命中哪一條學到的定義（編號）；沒有回空字串。"""
    items = _mem["items"]
    return items.get(norm(path), "") if items else ""


def match(path: str) -> bool:
    return base(path) or bool(learned(path))


# ───────── 收集（只動記憶體）─────────

def _own() -> frozenset:
    """本站網址的第一段（static、api、auth…）：底下的一律不學。"""
    if _segs["v"] is None:
        _segs["v"] = _PAST | {r.rule.split("/")[1].lower() for r in _app().url_map.iter_rules() if "<" not in r.rule.split("/")[1]}
    return _segs["v"]


def clean(path: str) -> str:
    """可以拿來學的正規化路徑；不能學回空字串。"""
    p = norm(path)
    first = p.split("/")[1] if p else ""
    if not p or first in _own() or first.split(".")[0] in _HUMAN or _ASSET.search(p) or R.is_probe(p) or base(p):
        return ""
    return p


def _code(ip: str, now: float) -> str:
    """來源代號：同一個網段算同一個來源；每月換金鑰，不能還原。"""
    import login_watch
    import members
    return hmac.new(members._key(), f"def-src|{_day(now)[:7]}|{login_watch.net_of(ip) or ip}".encode(), hashlib.sha256).hexdigest()[:12]


def _row(path: str, src: str, now: float) -> None:
    if len(_rows) < DAY_ROWS:
        _rows[(path, src, _day(now))] = 1


def saw(key: str, ip: str, path: str, probe: bool, now: float) -> None:
    """沒登入的來源開了本站沒有的網址。先留在記憶體；同一來源 10 分鐘內也開過內建定義的網址，才記下來學。"""
    p, hit = clean(path), learned(path)
    if not p and not probe:
        return
    with _lock:
        if hit:
            if p:
                _row(p, HIT, now)
            return
        s = _seen.get(key)
        if s is None or now - s["at"] > R.WINDOW:
            if s is None and len(_seen) >= SRC_MAX:
                for k in [k for k, v in _seen.items() if now - v["at"] > R.WINDOW]:
                    _seen.pop(k, None)
                if len(_seen) >= SRC_MAX:
                    return
            s = _seen[key] = {"at": now, "bad": False, "paths": []}
        s["at"] = now
        new = [p] if p and p not in s["paths"] and len(s["paths"]) < PER_SRC else []
        s["paths"] += new
        if probe and not s["bad"]:
            s["bad"], new = True, s["paths"]
        if s["bad"] and new:
            src = _code(ip, now)
            for x in new:
                _row(x, src, now)


def flush(now: Optional[float] = None) -> int:
    """把記憶體裡的紀錄寫進資料庫；一天超過上限的不存。寫不進去就留著下次再寫。"""
    now = now or time.time()
    with _lock:
        rows = list(_rows)
        for k in [k for k, v in _seen.items() if now - v["at"] > R.WINDOW]:
            _seen.pop(k, None)
    if not rows:
        return 0
    n: Dict[str, int] = {}
    with _conn() as c:
        for path, src, day in rows:
            if day not in n:
                n[day] = int(c.execute("SELECT COUNT(*) AS n FROM sec_path WHERE day = ?", (day,)).fetchone()["n"])
            if n[day] < DAY_ROWS:
                n[day] += max(0, int(c.execute("INSERT INTO sec_path (path, src, day) VALUES (?, ?, ?) ON CONFLICT (path, src, day) DO NOTHING",
                                               (path, src, day)).rowcount or 0))
    with _lock:
        for k in rows:
            _rows.pop(k, None)
    return len(rows)


# ───────── 自我檢查 ─────────

def _is_route(path: str) -> bool:
    from werkzeug.exceptions import HTTPException, NotFound
    try:
        _app().url_map.bind("localhost").match(path, method="GET")
    except NotFound:
        return False
    except HTTPException:                  # 方法不對、要轉址：代表這個網址存在
        return True
    return True


def site_paths() -> List[str]:
    """本站所有網址（參數代入樣本）、靜態檔與常用流程。"""
    app = _app()
    out = set(FLOWS) | {re.sub(r"<[^>]+>", "2330", re.sub(r"<int:[^>]+>", "1", r.rule)) for r in app.url_map.iter_rules()}
    for d, _, files in os.walk(app.static_folder or ""):
        out |= {"/static/" + os.path.relpath(os.path.join(d, f), app.static_folder).replace(os.sep, "/") for f in files}
    return sorted(out)


def conflicts(items) -> List[str]:
    """這份定義會誤判到的本站網址。空的才可以使用。"""
    return [p for p in site_paths() if R.is_probe(p) or base(p) or norm(p) in items] + [p for p in items if _is_route(p)]


def learnable(path: str) -> bool:
    return clean(path) == path and not _is_route(path)


# ───────── 版本：更新、停用、回復 ─────────

def _read() -> Dict:
    st, v = _store().read_meta(META)
    if st == "error":
        raise RuntimeError("無法讀取防護定義")
    v = v if isinstance(v, dict) else {}
    return {"vers": v.get("vers") or [], "off": v.get("off") or {}, "checked": v.get("checked"), "refused": v.get("refused")}


def _apply(st: Dict) -> None:
    cur = st["vers"][0] if st["vers"] else {"ver": "", "items": {}}
    _mem.update(ver=cur["ver"], items={p: did(p) for p in cur["items"] if norm(p) == p})


def _save(st: Dict) -> None:
    st["off"] = dict(sorted(st["off"].items(), key=lambda kv: -kv[1])[:OFF_MAX])
    if not _store().set_meta(META, st):
        raise RuntimeError("防護定義沒有存成功")
    _apply(st)


def _put(st: Dict, items: Dict, why: str, now: float) -> bool:
    """內容不同才產生新版本；相同只更新最後出現日期。"""
    old = st["vers"][0]["items"] if st["vers"] else None
    if old is not None and set(old) == set(items):
        st["vers"][0]["items"] = items
        return False
    old = old or {}
    st["vers"] = [{"ver": _label(_day(now), items), "at": now, "items": items, "why": why,
                   "add": sorted(set(items) - set(old)), "drop": sorted(set(old) - set(items))}] + st["vers"][:KEEP_VERS - 1]
    return True


def purge(now: float) -> None:
    with _conn() as c:
        c.execute("DELETE FROM sec_path WHERE day < ?", (_day(now - SEEN_KEEP * 86400),))


def update(now: Optional[float] = None) -> Dict:
    """每天一次：從近 30 天的紀錄學、移除太久沒出現的、自我檢查，通過才換新版。"""
    now = now or time.time()
    with _mut:
        flush(now)
        purge(now)
        st = _read()
        with _conn() as c:
            hits = c.execute("SELECT path, MAX(day) AS d FROM sec_path WHERE src = ? GROUP BY path", (HIT,)).fetchall()
            cand = c.execute("SELECT path, MAX(day) AS d FROM sec_path WHERE src <> ? GROUP BY path, substr(day, 1, 7) "
                             "HAVING COUNT(DISTINCT src) >= ? AND COUNT(DISTINCT day) >= ?", (HIT, MIN_SRC, MIN_DAYS)).fetchall()
        items = dict(st["vers"][0]["items"]) if st["vers"] else {}
        for r in hits:
            if r["path"] in items:
                items[r["path"]] = max(items[r["path"]], r["d"])
        for r in cand:
            if r["path"] not in st["off"]:
                items[r["path"]] = max(items.get(r["path"], ""), r["d"])
        cut = _day(now - ITEM_KEEP * 86400)
        items = dict(sorted(((p, d) for p, d in items.items() if d >= cut and learnable(p)), key=lambda kv: (kv[1], kv[0]), reverse=True)[:MAX_ITEMS])
        bad = conflicts(items)
        st["checked"], st["refused"] = now, {"at": now, "n": len(bad)} if bad else None
        new = not bad and _put(st, items, "auto" if st["vers"] else "first", now)
        _save(st)
    logger.info(f"防護定義：{'自我檢查沒通過，保留舊版' if bad else '更新為新版本' if new else '內容沒有變'}，學到的 {len(_mem['items'])} 條")
    return {"new": new, "refused": len(bad), "ver": _mem["ver"], "n": len(_mem["items"])}


def disable(ids: List[str], now: Optional[float] = None) -> int:
    """站主標記誤報：停用造成誤報的那幾條學到的定義，之後不再學回來。回傳停用幾條。"""
    now = now or time.time()
    with _mut:
        st = _read()
        cur = st["vers"][0]["items"] if st["vers"] else {}
        off = [p for p in cur if did(p) in set(ids)]
        if off:
            st["off"].update({p: now for p in off})
            _put(st, {p: d for p, d in cur.items() if p not in off}, "fp", now)
            _save(st)
        return len(off)


def rollback(now: Optional[float] = None) -> Dict:
    """回到上一個內容不同的版本；被拿掉的定義列入停用名單，不會自動學回來。"""
    now = now or time.time()
    with _mut:
        st = _read()
        cur = st["vers"][0]["items"] if st["vers"] else {}
        while len(st["vers"]) > 1:
            st["vers"].pop(0)
            v = st["vers"][0]
            v["items"] = {p: max(d, cur.get(p, d)) for p, d in v["items"].items() if p not in st["off"] and learnable(p)}
            if set(v["items"]) == set(cur):
                continue
            v["ver"] = _label(v["ver"][:10], v["items"])
            st["off"].update({p: now for p in cur if p not in v["items"]})
            _save(st)
            return {"ok": True, "msg": f"已回到定義版本 {v['ver']}，學到的定義 {len(v['items'])} 條"}
        return {"ok": False, "msg": "沒有更早、內容不同的版本可以回復"}


def load() -> bool:
    """把資料庫裡的目前版本放進記憶體；無法讀取時維持原本的（剛啟動＝只用內建版）。"""
    try:
        _apply(_read())
        return True
    except Exception as e:
        logger.warning(f"security_defs load: {type(e).__name__}")
        return False


def status() -> Dict:
    """給面板。資料庫無法讀取時丟例外，由面板照實顯示。"""
    st = _read()
    v = st["vers"][0] if st["vers"] else None
    got = next((x for x in st["vers"] if x["why"] in ("auto", "first") and x["add"]), None)
    return {"ver": v["ver"] if v else _label(BASE_VER, []), "at": v["at"] if v else None, "checked": st["checked"], "refused": st["refused"],
            "base": len(BASE_NAMES) + len(BASE_EXT), "n": len(v["items"]) if v else 0, "off": len(st["off"]), "vers": len(st["vers"]),
            "got": {"at": got["at"], "n": len(got["add"]), "some": got["add"][:5]} if got else None}
