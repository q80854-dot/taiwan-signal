"""統一防護層：流量湧入、濫用請求與錯誤外洩的最後一道關卡。

做四件事（都不改既有路由的程式）：
1. 每個 IP 的全域頻率限制（/api 與 /auth），重端點另外有更嚴的額度，且排在登入檢查之前，未登入的灌流量也會被擋。
2. 參數檢查：代號格式、limit 上限，避免被拿來打外部資料源或一次撈爆資料庫。
3. 短時間回應快取：同一份「全站共通」資料 10～60 秒內只算一次，湧入的人再多也只打一次資料庫／外部來源。
4. 重端點並行上限：同時最多 N 個重運算，超過直接回 503 請稍後，而不是把全部執行緒佔滿讓整站卡死。
另外：5xx 的 JSON 一律換成固定訊息，不把例外內容回給使用者。
"""
import hashlib
import logging
import re
import threading
import time
from collections import OrderedDict, deque

from flask import g, jsonify, request, Response

import request_safety
import security_block

logger = logging.getLogger(__name__)

_TICKER_RE = re.compile(r"^[0-9A-Za-z]{1,8}(\.(TW|TWO))?$", re.IGNORECASE)
_TICKER_PATHS = ("/api/instruments/", "/api/quote/", "/api/fundamentals/", "/api/timeline/")

# 全站共通資料（不隨使用者而異）才能快取；/api/my、/api/me、/api/admin 等絕不在此列
# ★ 12/05 稽核 SEC-04（2026-12-06）：改成「明確標記才快取」——鍵是 Flask 路由規則字串，必須完全相同才快取。
#   原本以網址前綴比對（例如 "/api/market" 會連帶快取 /api/market/ 底下所有子路由），之後新增的子路由會在沒人注意下被共用快取。
#   下表等於改版前實際會被快取的路由與秒數（逐條列出，行為不變）；新增路由預設不快取，要快取必須加進來。
#   值為 None＝明確標記「不得快取」（依登入者個人資料產生的端點）。tests/test_p2sec_1206.py 檢查每個鍵都是實際存在的 GET 路由。
_CACHE_TTL = {
    "/api/public/pulse": 5,
    "/api/signals": 15, "/api/market": 20, "/api/universe": 60, "/api/quote_status": 15,
    "/api/intraday/overview": 10, "/api/intraday/series": 10, "/api/freshness": 20, "/api/taifex": 60,
    "/api/market_extras": 60, "/api/calendar": 300,
    "/api/screener": 30, "/api/instruments/<ticker>": 60, "/api/performance": 60, "/api/positions": 20,
    "/api/material_news": 120, "/api/fundamentals/<code>": 300,
    # 雷達只用端點自己的 120 秒快取（會比對底層估值是否換新）；共用快取不留（UI5 第 6 輪，複審 LOW-5）
    "/api/fundamentals_radar": None,
    "/api/analysis/foreign-flow": 120, "/api/quote/<code>": 10,
    "/api/finmind/market": 120, "/api/finmind/stock/<code>": 300,
    "/api/market/breadth": 20, "/api/market/index-contrib": 60, "/api/market/inst-flow": 20, "/api/market/inst-flow-sectors": 20,
    "/api/market/inst-rank": 20, "/api/market/inst-streak": 20, "/api/market/rankings": 20,
    "/api/market/sectors": 20, "/api/market/turnover": 20,
    # 2026-12-03 自選股隱私：依登入者個人清單產生的端點一律不快取（快取鍵只分站主／會員兩種身分，會串給別的會員）
    "/api/news/watch": None,
    "/api/calendar/feed": None,       # 12/27：回應帶目前登入者自己的 mine
    "/api/events": None,       # 站主與會員的通知不共用快取空間（站主回應大小不影響會員的快取命中；2026-12-03）
}


def _rule_regex(rule: str):
    """路由規則 → 比對實際網址的正規式（<int:x> 只收數字，其餘參數收一段不含 / 的字）。"""
    out, pos = "", 0
    for m in re.finditer(r"<(?:([a-z]+):)?[^>]+>", rule):
        out += re.escape(rule[pos:m.start()]) + (r"\d+" if m.group(1) == "int" else r"[^/]+")
        pos = m.end()
    return re.compile("^" + out + re.escape(rule[pos:]) + "$")


_CACHE_RX = [(_rule_regex(k), v) for k, v in _CACHE_TTL.items() if "<" in k]
_HEAVY = ("/api/screener", "/api/instruments/", "/api/fundamentals", "/api/news", "/api/material_news",
          "/api/market/inst-streak", "/api/market/inst-rank", "/api/analysis", "/api/finmind/stock/")
# /api/stock_report/ 刻意不列入：產生 AI 財報可能要數分鐘，會佔住全站共用的重運算名額；它另有每 IP／全站產生上限（app._report_build_quota）

# 12/31：個股資料的組裝在 req_budget 自己的 6 條背景執行緒，陪等的網頁請求也有上限（WAIT_SEATS），不再占全站共用的重運算名額。
# 壓力測試：6 人在等冷門股的外部資料時占滿 6 個名額，新聞、雷達、法人連買各要再等 3 秒，把處理位置也一起占掉。
# 每 IP 每分鐘的重端點次數上限（HEAVY_LIMIT）照舊計算。
_SELF_LIMITED = ("/api/instruments/",)

RATE_LIMIT = 240          # 每 IP 每分鐘（所有 /api、/auth）
HEAVY_LIMIT = 40          # 每 IP 每分鐘（重端點）
HEAVY_CONCURRENCY = 6     # 同時間最多幾個重運算
CACHE_MAX = 300
CACHE_MAX_BYTES = 40 * 1024 * 1024   # 2026-11-14 記憶體稽核：每筆最多 600KB×300 筆＝最壞 180MB，加總量上限

_rate, _heavy_rate = {}, {}
# 2026-10-08：探測防護——同一 IP 5 分鐘內被拒絕（403/404/405/400，不含未登入的 401）超過 BAN_DENIES 次，封鎖 BAN_SECS 秒
BAN_DENIES = 40
BAN_WINDOW = 300
BAN_SECS = 900
_denies, _banned = {}, {}
_cache: "OrderedDict[tuple, tuple]" = OrderedDict()
_cache_lock = threading.Lock()
# 12/20 系統稽核（效能 M5）：快取到期的瞬間，多個請求同時沒命中就會各自重算同一份重資料（例如 /api/market）。
# 依快取鍵加一把「重算鎖」：第一個請求重算，其他人最多等 FILL_WAIT 秒、算完直接拿快取；等太久就照舊自己算。
# 每個鍵記 [鎖, 使用中人數]（含等待者），人數歸零才移除，不會出現同一個鍵兩把鎖（12/20 Codex 審查）。
_fill_locks: "dict[tuple, list]" = {}
# ★ 2026-12-27：原本一律等 8 秒。資料來源變慢時，同一份資料的等待者會把 12 條執行緒占掉大半。改成：
#   有剛過期的上一份 → 只等 FILL_WAIT_STALE 秒就先回上一份（標 X-Data-Stale 與取得時間，資料日期照原樣）；
#   沒有上一份 → 全站最多 FILL_LONG_SLOTS 個請求可以等到 FILL_WAIT_LONG 秒（平常人少時照舊等得到結果），
#   其餘等 FILL_WAIT 秒就回 503 load_pending（前端自動再試）。
FILL_WAIT = 1.0
FILL_WAIT_STALE = 0.3
FILL_WAIT_LONG = 6.0
FILL_LONG_SLOTS = 3
FILL_STALE_MAX = 120.0          # 上一份過期不超過這麼久才先拿出來用
_long_waiters = threading.BoundedSemaphore(FILL_LONG_SLOTS)


def wait_fill(lock, has_old: bool) -> bool:
    """等別人把同一份資料算好（規則見上）。拿到鎖回 True；等不到回 False。app._shared_cache 共用這一套。"""
    if lock.acquire(blocking=False):
        return True
    if has_old:
        return lock.acquire(timeout=FILL_WAIT_STALE)
    if _long_waiters.acquire(blocking=False):
        try:
            return lock.acquire(timeout=FILL_WAIT_LONG)
        finally:
            _long_waiters.release()
    return lock.acquire(timeout=FILL_WAIT)


def stale_headers(resp, made_at: float):
    """沿用上一份回應時的標記：X-Data-Stale 與取得時間（台北時間）。"""
    resp.headers["X-Data-Stale"] = "1"
    resp.headers["X-Data-Time"] = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(made_at + 8 * 3600))
    return resp


def busy_pending():
    """同一份資料正在重算、手上也沒有上一份：503＋load_pending，2 秒後再試。"""
    STATS["busy"] += 1
    skip_shared_cache()
    r = jsonify({"error": "資料更新中，請稍後重試", "load_failed": True, "pending": True, "code": "load_pending"})
    r.status_code = 503
    r.headers["Retry-After"] = "2"
    return r


_sem = threading.BoundedSemaphore(HEAVY_CONCURRENCY)
STATS = {"cache_hit": 0, "cache_miss": 0, "limited": 0, "busy": 0, "bad_param": 0, "banned": 0, "ai_bot": 0, "auto_block": 0}
# ★ 2026-12-26 站主要求「防止資料被抓去做 AI 訓練，或被其他 AI／資訊平台當成資料來源轉載」。
# 這些是各家公開的 AI 訓練爬蟲與 AI 搜尋／助理代抓程式的名稱：User-Agent 自己報上這些名字的，全站不給內容
# （robots.txt 與 TDM 保留宣告除外，讓它們讀得到「不允許」）。只比對名稱，一般瀏覽器與搜尋引擎不受影響。
# 不報名字、假裝成瀏覽器的程式這裡擋不到，靠登入牆、頻率限制與每個帳號的用量偵測。
AI_BOTS = ("GPTBot", "ChatGPT-User", "OAI-SearchBot", "ClaudeBot", "Claude-User", "Claude-SearchBot", "Claude-Web", "anthropic-ai",
           "CCBot", "PerplexityBot", "Perplexity-User", "Bytespider", "Amazonbot", "meta-externalagent", "meta-externalfetcher",
           "FacebookBot", "Diffbot", "cohere-ai", "cohere-training-data-crawler", "AI2Bot", "Omgilibot", "ImagesiftBot", "YouBot",
           "Timpibot", "PanguBot", "DuckAssistBot", "MistralAI-User", "Google-CloudVertexBot")
# robots.txt 另外要列的「訓練用途代號」：不是 User-Agent，只是讓 Google／Apple 的搜尋爬蟲知道內容不可拿去訓練（搜尋收錄不受影響）
AI_ROBOTS_ONLY = ("Google-Extended", "Applebot-Extended")
_AI_BOT_RE = re.compile("|".join(re.escape(x) for x in AI_BOTS), re.I)
_AI_OPEN_PATHS = ("/robots.txt", "/.well-known/tdmrep.json")


def is_ai_bot(ua: str) -> bool:
    return bool(ua) and bool(_AI_BOT_RE.search(ua[:400]))
# 2026-12-26 資安風控面板：站主可開「嚴格防護」一段時間（被攻擊、被大量掃描時用）。只存在記憶體裡判斷，
# 不碰資料庫（security_center 負責寫入資料庫並在重啟後還原）；到期自動回到一般值。
STRICT = {"until": 0.0}
STRICT_RATE, STRICT_HEAVY, STRICT_BAN_DENIES, STRICT_BAN_SECS = 120, 15, 15, 3600


def strict_on() -> bool:
    return time.time() < float(STRICT.get("until") or 0)


def limits() -> dict:
    """目前實際生效的上限（嚴格防護時取較小者，測試改小的值照樣生效）。"""
    if strict_on():
        return {"rate": min(RATE_LIMIT, STRICT_RATE), "heavy": min(HEAVY_LIMIT, STRICT_HEAVY),
                "ban_denies": min(BAN_DENIES, STRICT_BAN_DENIES), "ban_secs": max(BAN_SECS, STRICT_BAN_SECS), "strict": True}
    return {"rate": RATE_LIMIT, "heavy": HEAVY_LIMIT, "ban_denies": BAN_DENIES, "ban_secs": BAN_SECS, "strict": False}


def guard_stats() -> dict:
    """面板用：目前封鎖中的來源數、被拒計數中的來源數（只回數字，不回 IP）。"""
    now = time.time()
    return {"banned_now": sum(1 for u in list(_banned.values()) if u > now), "watching": len(_denies)}


def clear_bans() -> int:
    """站主手動解除所有暫時封鎖（誤擋自己或合作夥伴時用）。回傳解除幾個。"""
    now = time.time()
    n = sum(1 for u in list(_banned.values()) if u > now)
    _banned.clear()
    _denies.clear()
    return n


def _ip() -> str:
    """次數限制與封鎖用的來源鍵（12/27 起和後台登入、會員登入共用 request_safety 的判斷）。"""
    return request_safety.rate_key()


def _hit(bucket: dict, key: str, limit: int, window: int = 60) -> bool:
    now = time.time()
    q = bucket.get(key)
    if q is None:
        if len(bucket) >= 8000:
            # ★ 2026-11-12（承接 security/hardening-auth-rate-limits 分支）：表滿時只清已過期的鍵，
            # 不整張清空（否則湊滿 8000 個來源就能把所有人的限流計數歸零）；清完仍滿則拒絕新來源。
            for old_key, old_q in list(bucket.items()):
                while old_q and now - old_q[0] > window:
                    old_q.popleft()
                if not old_q:
                    bucket.pop(old_key, None)
            if len(bucket) >= 8000:
                return False
        q = bucket[key] = deque()
    while q and now - q[0] > window:
        q.popleft()
    if len(q) >= limit:
        return False
    q.append(now)
    return True


def _is_heavy(p: str) -> bool:
    return p.startswith(_HEAVY)


def _ttl(p: str, rule: str = None):
    """快取秒數；只有 _CACHE_TTL 明確列出的路由才快取（SEC-04）。rule＝Flask 路由規則（請求中以它為準），
    沒給時以網址比對（規則字串本身或代入參數後的網址都可以）。"""
    if rule is not None:
        return _CACHE_TTL.get(rule)
    if p in _CACHE_TTL:
        return _CACHE_TTL[p]
    for rx, v in _CACHE_RX:
        if rx.match(p):
            return v
    return None


# ★ 12/05 稽核 SEC-03②（2026-12-06）：/api 的 GET 改成「白名單」——非站主（會員、或登入牆關閉時的訪客）只能用下表列出的路由，
#   其餘 GET 一律 403（站主專屬）。原本靠會員模組的黑名單，新增站主 GET 忘了列就會對會員開放；改成預設拒絕。
#   表內容＝tests/data/route_policy_1206.json 中分類為 member／public 的 GET 路由（人工審過）；
#   tests/test_p2sec_1206.py 逐條比對兩者，新增路由沒分類、或分類與本表不一致，測試會失敗。
#   這一層排在登入牆（members.gate）之後：未登入的人照舊先拿到 401。
# ★ 2026-12-06 隱私方案 B（站主核准）：今日訊號、持倉、進出場價、訊號解說／檢討只給站主；會員只看已結案績效彙總。
# ★ 2026-12-28（站主核准，OWNER-1228-OK 第 16 項）：已結案績效彙總也改為只給站主，等律師看過再決定要不要開放。
MEMBER_GET_RULES = frozenset({
    "/api/calendar", "/api/calendar/feed", "/api/calendar/history", "/api/calendar/event.ics", "/api/econ-calendar", "/api/etf", "/api/events", "/api/finmind/market", "/api/finmind/stock/<code>",
    "/api/freshness", "/api/fundamentals/<code>", "/api/fundamentals_radar", "/api/index/history",
    "/api/instruments/<ticker>", "/api/intraday/kline", "/api/intraday/overview", "/api/intraday/series", "/api/macro", "/api/macro/<key>", "/api/market",
    "/api/market/breadth", "/api/market/daily", "/api/market/index-contrib", "/api/market/inst-flow", "/api/market/inst-flow-sectors",
    "/api/market/breadth-trend", "/api/market/chip-ranks", "/api/market/inst-rank", "/api/market/inst-streak", "/api/market/price-ranks", "/api/market/rankings", "/api/market/sectors", "/api/market/trade-limits",
    "/api/market/turnover", "/api/market_extras", "/api/material_news", "/api/me", "/api/my/alerts", "/api/my/devices",
    "/api/my/drawings", "/api/my/export", "/api/my/feed", "/api/my/feedback", "/api/my/layouts", "/api/my/notifications", "/api/my/notify", "/api/my/prefs", "/api/my/push", "/api/my/records", "/api/my/watchlist", "/api/my/watchlist/news",
    "/api/news/detail", "/api/news/filed", "/api/news/market", "/api/news/watch", "/api/public/heartbeat", "/api/public/pulse",
    "/api/public/summary",
    "/api/quote/<code>", "/api/quote_status", "/api/quotes/live", "/api/regime", "/api/report/<kind>", "/api/screener", "/api/state",
    "/api/stock_report/<code>", "/api/taifex", "/api/timeline/<code>", "/api/universe", "/api/world",
})


def member_get_guard():
    """SEC-03②：非站主的 /api GET 只放行白名單路由。判斷站主身分失敗＝當成非站主（fail-closed）。"""
    if request.method not in ("GET", "HEAD") or not request.path.startswith("/api/"):
        return None
    rule = request.url_rule.rule if request.url_rule is not None else None
    if rule is None or rule in MEMBER_GET_RULES:
        return None                     # 不存在的網址交給 Flask 回 404
    try:
        import members
        if members.viewer_is_owner():
            return None
    except Exception:
        pass
    return _reject(403, "此功能僅限站主使用")


def _reject(status: int, msg: str, retry: int = 0):
    r = jsonify({"error": msg})
    r.status_code = status
    if retry:
        r.headers["Retry-After"] = str(retry)
    return r


def _blocked(p: str, wait: int):
    """自動阻擋的回應：寫清楚多久後恢復，以及登入後可以馬上使用。"""
    msg = f"這個網路剛才出現大量異常請求，暫時限制使用，約 {(wait + 59) // 60} 分鐘後自動恢復。如果你是會員，回首頁登入後就能正常使用。"
    if p.startswith("/api/"):
        return _reject(429, msg, wait)
    r = Response('<!doctype html><html lang="zh-Hant"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
                 f"<title>暫時限制使用</title><h1>暫時限制使用</h1><p>{msg}</p><p><a href=\"/\">回首頁</a></p></html>", status=429, content_type="text/html; charset=utf-8")
    r.headers["Retry-After"] = str(wait)
    r.headers["Cache-Control"] = "no-store"
    return r


def _owner_here(ip: str) -> bool:
    """被暫時封鎖的來源是不是站主本人：帶著有效的站主登入，或是站主近 30 天登入用過的網路（讓站主能重新登入）。
    只在來源已被封鎖時才問；沒有有效簽章的請求到不了資料庫。頻率上限與登入驗證照舊。"""
    try:
        import members
        if security_block.owner_net(ip):
            return True
        return bool(members.unsign(request.cookies.get(members.COOKIE, ""))) and members.viewer_is_owner()
    except Exception:
        return False


def first_guard():
    """最先執行：頻率限制＋參數檢查（不碰資料庫，所以灌再多請求也很便宜）。"""
    p = request.path
    if p not in _AI_OPEN_PATHS and is_ai_bot(request.headers.get("User-Agent", "")):
        STATS["ai_bot"] += 1
        return _reject(403, "本站內容不提供 AI 訓練或 AI 服務擷取")
    wait = security_block.check()      # 12/31：預設只觀察（一律 0）；登入流程、首頁與正式頁面、有登入的人不會被擋
    if wait:
        STATS["auto_block"] += 1
        g.sec_blocked = True
        return _blocked(p, wait)
    if not (p.startswith("/api/") or p.startswith("/auth/")):
        return None
    ip = _ip()
    until = _banned.get(ip)
    if until:
        if time.time() >= until:
            _banned.pop(ip, None)
        elif not _owner_here(ip):      # 12/31：封鎖以來源計算，同一網路有人觸發時不把站主鎖在外面
            STATS["banned"] += 1
            return _reject(429, "此來源暫時被限制存取，請稍後再試", int(until - time.time()) + 1)
    lim = limits()
    if not _hit(_rate, ip, lim["rate"]):
        STATS["limited"] += 1
        return _reject(429, "請求過於頻繁，請稍後再試", 30)
    if request.method == "HEAD" and _is_heavy(p):          # 1/2：HEAD 會照樣算一遍卻不計次數、不走共用快取；這些端點用不到，直接拒絕
        return _reject(405, "不支援這個方法")
    if request.method == "GET" and _is_heavy(p) and not _hit(_heavy_rate, ip, lim["heavy"]):
        STATS["limited"] += 1
        return _reject(429, "查詢過於頻繁，請稍後再試", 30)
    if "\x00" in p or any("\x00" in k or "\x00" in v or (len(v) > 20 and v.isdigit()) for k, v in request.args.items(multi=True)):
        STATS["bad_param"] += 1
        return _reject(400, "參數格式不正確")
    for pre in _TICKER_PATHS:
        if p.startswith(pre):
            t = p[len(pre):]
            if not _TICKER_RE.match(t):
                STATS["bad_param"] += 1
                return _reject(400, "代號格式不正確")
    lim = request.args.get("limit")
    if lim is not None and not (re.fullmatch(r"[0-9]{1,4}", lim) and 0 < int(lim) <= 500):
        STATS["bad_param"] += 1
        return _reject(400, "limit 需為 1～500 的整數")
    return None


def _cache_key() -> tuple:
    # 站主與一般會員看到的內容不同（會員版移除本金相關欄位），快取必須分開存
    try:
        import members
        role = "o" if members.viewer_is_owner() else "m"
    except Exception:
        role = "m"
    # 2026-12-06 V2 W04（TS-001）：原本串成 "k=v&k=v" 字串，值含 & 或 = 時不同請求會撞成同一個鍵。
    # 改成結構化 tuple（角色、路徑、依名稱排序的參數），名稱與值各自是一個元素；
    # 同名多值保留原始順序（端點多用 .get() 取第一個值，?limit=10&limit=20 與反序結果不同）。
    return (role, request.path, tuple((k, tuple(request.args.getlist(k))) for k in sorted(request.args.keys())))


def skip_shared_cache():
    """這一次的回應不寫進共用快取（例如資料不完整的結果，下一個請求應重抓）。"""
    try:
        g._pc_key = None
    except Exception:
        pass


def after_auth_guard():
    """登入檢查之後執行：先看快取；沒有就搶重運算名額。"""
    if request.method != "GET":
        return None
    p = request.path
    ttl = _ttl(p, request.url_rule.rule) if request.url_rule is not None else None
    if ttl:
        key = _cache_key()
        now = time.time()
        with _cache_lock:
            ent = _cache.get(key)
            if ent and ent[0] > now:
                _cache.move_to_end(key)
                STATS["cache_hit"] += 1
                r = Response(ent[2], status=200, content_type=ent[1])
                r.headers["X-Cache"] = "HIT"
                return r
        with _cache_lock:
            ent = _fill_locks.setdefault(key, [threading.Lock(), 0])
            ent[1] += 1
            old = _cache.get(key)
        old = old if old and time.time() - old[0] < FILL_STALE_MAX else None
        if wait_fill(ent[0], old is not None):
            g._pc_fill = (key, ent)
            with _cache_lock:
                hit = _cache.get(key)
                if hit and hit[0] > time.time():          # 等鎖期間別人已經算好
                    _cache.move_to_end(key)
                    STATS["cache_hit"] += 1
                else:
                    hit = None
            if hit is not None:                            # _fill_done 會再拿 _cache_lock，必須在鎖外呼叫
                g._pc_fill = None
                _fill_done(key, ent, True)
                r = Response(hit[2], status=200, content_type=hit[1])
                r.headers["X-Cache"] = "HIT"
                return r
        else:
            _fill_done(key, ent, False)
            if old is None:
                return busy_pending()
            r = Response(old[2], status=200, content_type=old[1])
            r.headers["X-Cache"] = "STALE"
            return stale_headers(r, old[0] - ttl)
        STATS["cache_miss"] += 1
        g._pc_key, g._pc_ttl = key, ttl
    if _is_heavy(p) and not p.startswith(_SELF_LIMITED):
        if not _sem.acquire(timeout=3):
            STATS["busy"] += 1
            return _reject(503, "目前查詢人數較多，請 5 秒後再試", 5)
        g._pc_sem = True
    return None


def _note_denied(status: int):
    """被拒絕的請求計數；短時間大量被拒（試探權限、掃描網址）就暫時封鎖該 IP。"""
    if status not in (400, 403, 404, 405):      # 401（未登入）是登入牆的正常狀態，不計
        return
    p = request.path
    if not (p.startswith("/api/") or p.startswith("/auth/") or p.startswith("/webhook")):
        return
    ip = _ip()
    lim = limits()
    if not _hit(_denies, ip, lim["ban_denies"], BAN_WINDOW):
        if len(_banned) > 5000:
            # 12/26：原本整張清空——等於灌入大量來源就能讓既有封鎖一起解除。改成先清已到期的，
            # 還太多才清掉最快到期的一半；剛被封鎖的這個來源一定會留下。
            _now = time.time()
            for _k in [k for k, u in list(_banned.items()) if u <= _now]:
                _banned.pop(_k, None)
            if len(_banned) > 5000:
                for _k, _ in sorted(list(_banned.items()), key=lambda kv: kv[1])[:len(_banned) // 2]:
                    _banned.pop(_k, None)
        _banned[ip] = time.time() + lim["ban_secs"]
        _denies.pop(ip, None)
        logger.warning(f"protect: 有一個來源 {BAN_WINDOW // 60} 分鐘內被拒絕超過 {lim['ban_denies']} 次，"
                       f"封鎖 {lim['ban_secs'] // 60} 分鐘{'（嚴格防護）' if lim['strict'] else ''}")


# 任何回應裡只要出現這些片段，就代表是程式內部細節（連線字串、驅動程式錯誤、
# 檔案/socket 路徑、堆疊追蹤…），絕不能回給使用者——例如資料庫短暫斷線時
# psycopg2 的原始錯誤會夾帶 socket 路徑。中文的使用者提示（如「請選擇回報類別」）
# 不會命中這些片段，照常顯示。
_SENSITIVE = re.compile(
    r"postgres(?:ql)?://|psycopg2|sqlite3|Traceback|File \"|\.py\", line|"
    r"\.s\.PGSQL|/home/|/usr/|/var/|host=|dbname=|password|FATAL:|"
    r"could not connect|connection to server|FileNotFoundError|OperationalError",
    re.IGNORECASE)
# 12/29 效能：每個 /api 回應送出前都要比對一次，雷達名單（約 500 KB）光這一步就要 56 毫秒 CPU。上面的規則全是固定字串，
# 先轉小寫逐一找（約 2 毫秒），疑似才跑完整比對；_ODD_CASE 是忽略大小寫時才會相等、轉小寫卻對不上的字元，出現就直接跑完整比對。
_SENSITIVE_WORDS = ("postgres://", "postgresql://", "psycopg2", "sqlite3", "traceback", "file \"", ".py\", line", ".s.pgsql", "/home/", "/usr/", "/var/",
                    "host=", "dbname=", "password", "fatal:", "could not connect", "connection to server", "filenotfounderror", "operationalerror")
_ODD_CASE = ("\u017f", "\u0131", "\u0130")


def has_sensitive(text: str) -> bool:
    """結果與 bool(_SENSITIVE.search(text)) 相同，只是快。"""
    low = text.lower()
    if any(w in low for w in _SENSITIVE_WORDS) or any(c in text for c in _ODD_CASE):
        return bool(_SENSITIVE.search(text))
    return False


# 12/31 效能：雷達、選股、首頁狀態這類全站共用的大回應，快取命中時每個請求都把同一份內容重新過濾、重新掃描一次
# （雷達一次約 40 毫秒 CPU）。下面兩個小工具只記「這份內容（SHA-256）處理過了、結果是什麼」；內容差一個位元組就重做。
# 只省重複計算：每個請求照樣判斷看的人是誰，過濾規則不變。


def body_digest(body: bytes) -> bytes:
    """內容的 SHA-256；同一個請求裡同一份內容只算一次。"""
    last = getattr(g, "_body_digest", None)
    if last is not None and last[0] is body:
        return last[1]
    d = hashlib.sha256(body).digest()
    g._body_digest = (body, d)
    return d


class Memo:
    """有筆數與大小上限的小快取（最久沒用的先丟）。值是 bytes 或 True。"""

    def __init__(self, max_items: int, max_bytes: int):
        self.max_items, self.max_bytes, self.bytes = max_items, max_bytes, 0
        self._d: "OrderedDict[tuple, object]" = OrderedDict()
        self._lock = threading.Lock()

    @staticmethod
    def _size(v) -> int:
        return len(v) if isinstance(v, bytes) else 0

    def get(self, key):
        with self._lock:
            v = self._d.get(key)
            if v is not None:
                self._d.move_to_end(key)
            return v

    def put(self, key, v) -> None:
        with self._lock:
            self.bytes += self._size(v) - self._size(self._d.pop(key, None))
            self._d[key] = v
            while self._d and (len(self._d) > self.max_items or self.bytes > self.max_bytes):
                self.bytes -= self._size(self._d.popitem(last=False)[1])

    def clear(self) -> None:
        with self._lock:
            self._d.clear()
            self.bytes = 0


CLEAN_MIN_BYTES = 8 * 1024          # 小回應直接掃比較快，不記
scrub_memo = Memo(64, 6 * 1024 * 1024)      # 會員版過濾結果（members.scrub_private 用）
_clean = Memo(512, 0)               # （掃描種類, 內容雜湊）→ True：掃過、沒有問題


def known_clean(kind: str, body: bytes) -> bool:
    return len(body) >= CLEAN_MIN_BYTES and _clean.get((kind, body_digest(body))) is True


def note_clean(kind: str, body: bytes) -> None:
    if len(body) >= CLEAN_MIN_BYTES:
        _clean.put((kind, body_digest(body)), True)


_SAFE_ERR = "系統暫時無法取得資料，請稍後再試"

# 2026-12-06 系統檢查：站主通知中心的系統警報常夾帶原始錯誤（例如資料庫斷線訊息），整段被上面的攔截換成
# 固定訊息後，站主就看不到是哪個工作出事。mask_internal 只截掉原始錯誤那一段，前面的說明照常保留。


def mask_internal(text):
    """保留第一個內部細節片段之前的說明（例如「盤後報告產生失敗：」），其後整段原始錯誤換成「〔內部細節已隱藏〕」。
    原始錯誤常在敏感字樣之後才帶出內網 IP、連接埠、資料庫帳號（12/06 Codex 審查），所以不逐段遮、整段截掉。
    回傳的字串保證不再命中 _SENSITIVE。非字串原樣回傳。"""
    if not isinstance(text, str):
        return text
    m = _SENSITIVE.search(text)
    if not m:
        return text
    head = text[:m.start()]
    # 敏感字樣前面緊貼的例外類別名（如「psycopg2.」「OperationalError: 」）一起去掉
    head = re.sub(r"(?:[A-Za-z_][A-Za-z0-9_.]*(?:Error|Exception)|psycopg2[A-Za-z0-9_.]*)[:\s]*$", "", head)
    out = (head.rstrip() + " 〔內部細節已隱藏〕").strip()
    return out if not _SENSITIVE.search(out) else "〔內部細節已隱藏〕"


def _redact(o):
    """遞迴把夾帶內部細節的字串值換成固定訊息，其餘原樣保留。"""
    if isinstance(o, dict):
        return {k: _redact(v) for k, v in o.items()}
    if isinstance(o, list):
        return [_redact(v) for v in o]
    if isinstance(o, str) and _SENSITIVE.search(o):
        return _SAFE_ERR
    return o


# 會員讀寫「自己寫的內容」：內容只來自本人的列，例外在各端點已換成固定訊息。這裡再過濾會把使用者寫的字（例如 timed out）
# 換成系統訊息，使用者照著畫面再存一次，原文就被蓋掉（12/27）。409＝另一台裝置改過，會附上那一份內容。
_OWN_CONTENT = frozenset({"/api/my/records", "/api/my/drawings", "/api/my/layouts", "/api/my/prefs"})


def own_content(resp) -> bool:
    return request.path in _OWN_CONTENT and (200 <= resp.status_code < 300 or resp.status_code == 409)


def _scrub_internal(resp):
    """2xx 的 /api JSON 若夾帶內部細節就就地淨化（5xx 另有整段取代）。
    先做一次便宜的子字串掃描，命中才解析、淨化、重新序列化。"""
    if not (request.path.startswith("/api/") and (resp.content_type or "").startswith("application/json")):
        return
    if resp.direct_passthrough or resp.status_code >= 500 or own_content(resp):
        return
    try:
        body = resp.get_data()
        if known_clean("sensitive", body):
            return
        raw = resp.get_data(as_text=True)
    except Exception:
        return
    if not has_sensitive(raw):
        note_clean("sensitive", body)
        return
    logger.warning(f"內部細節外洩攔截 {request.method} {request.path} ({resp.status_code})：命中 "
                   + "、".join(sorted({m.group(0).lower() for m in _SENSITIVE.finditer(raw)})[:5]))      # 只記命中哪個固定字串，不記內容
    try:
        import json as _json
        resp.set_data(_json.dumps(_redact(_json.loads(raw)), ensure_ascii=False))
        resp.headers["Content-Length"] = str(len(resp.get_data()))
    except Exception:
        resp.set_data(jsonify({"error": _SAFE_ERR}).get_data())
        resp.headers["Content-Length"] = str(len(resp.get_data()))


_KEEP_5XX_BODY = ("/api/public/heartbeat",)
# 5xx 只保留這些固定的狀態代碼（不含例外內容），讓前端分辨「讀不到」與其他錯誤（2026-12-05 Codex 審查）
_SAFE_5XX_CODES = frozenset({"revoke_failed", "positions_unreadable", "report_save_failed", "admin_logout_failed",
                              "report_unreadable",    # report_unreadable：UI5 審查 12/06，前端據此顯示「報告讀取失敗」
                              "load_pending",         # load_pending：12/20 外部來源慢、背景仍在讀，前端顯示可重試狀態
                              "auth_unavailable", "db_unavailable", "logout_incomplete", "logout_all_failed",   # 12/27 資料庫暫時讀不到：前端保留登入畫面、自動再試
                              "seed_unreadable", "audit_failed",   # 12/24 交易安全中心：固定代碼，前端顯示對應處理方式
                              "stepup_unavailable"})  # 12/27 兩步驟驗證：關卡讀不到狀態，操作沒有執行
# 個人資料端點（自選股、本人公告、通知中心）：日誌只記路徑與狀態碼，不記回應內容（2026-12-03 自選股隱私）
_PRIVATE_PREFIXES = ("/api/my/", "/api/news/watch", "/api/watchlist", "/api/events", "/api/admin/members",
                     "/api/diagnostics/proxy_headers",   # 12/06 SEC-02：代理標頭診斷含來源 IP，日誌不記內容
                     "/api/admin/security/headers",   # 12/27：同上（位址已遮掉後半段）
                     "/api/admin/stepup",   # 12/27 兩步驟驗證：同上，含設定金鑰與備援碼
                     "/api/trading/")   # 12/24 交易安全中心：綁定回應含設定金鑰與備援碼，日誌一律不記內容


def _private_path(p: str) -> bool:
    return any(p.startswith(x) for x in _PRIVATE_PREFIXES)


def _observe(status: int):
    """12/27 資安觀察（security_events）：只記數，不影響這次回應，也不影響上面的封鎖計數。"""
    try:
        import security_events
        security_events.note(status)
    except Exception as e:
        logger.debug(f"security_events: {type(e).__name__}")


def after(resp):
    try:
        if not getattr(g, "stepup_denied", False):      # 已通過站主身分、只差兩步驟驗證：不是掃描，不累計封鎖
            _note_denied(resp.status_code)
            if not getattr(g, "sec_blocked", False):     # 已經被自動阻擋的請求不再累計，時間到就恢復
                _observe(resp.status_code)
        # 5xx 的 JSON 不外洩例外內容
        # ★ 2026-12-02：站外心跳端點刻意用 503 表示「需要處理」，內容只有狀態代碼、不含例外細節，保留原文
        if (resp.status_code >= 500 and request.path.startswith("/api/") and request.path not in _KEEP_5XX_BODY
                and (resp.content_type or "").startswith("application/json")):
            logger.warning(f"5xx {request.method} {request.path}"
                           + ("" if _private_path(request.path) else f": {resp.get_data(as_text=True)[:200]}"))
            _code = None
            try:
                _j = resp.get_json(silent=True)
                _code = _j.get("code") if isinstance(_j, dict) else None
            except Exception:
                pass
            if _code == "load_pending":     # 固定文字與旗標（不含例外內容）
                body = jsonify({"error": "外部資料來源回應較慢，背景繼續讀取中，請稍後重試",
                                "code": _code, "load_failed": True, "pending": True})
            else:
                body = jsonify({"error": "伺服器暫時無法處理，請稍後再試",
                                **({"code": _code} if _code in _SAFE_5XX_CODES else {})})
            resp.set_data(body.get_data())
            resp.headers["Content-Length"] = str(len(resp.get_data()))
        else:
            _scrub_internal(resp)      # 淨化須在寫入快取之前，否則會把帶細節的內容也快取起來
        if not getattr(g, "_data_stale", False):
            import last_good
            last_good.note(resp)       # 12/31：全站共用的日資料另存一份，重啟後來源慢時頂著用
        key = getattr(g, "_pc_key", None)
        if key and resp.status_code == 200 and not resp.direct_passthrough and len(resp.get_data()) < 600_000:
            with _cache_lock:
                _now = time.time()
                _cache[key] = (_now + g._pc_ttl, resp.content_type, resp.get_data())
                _cache.move_to_end(key)
                for _k in [k for k, v in _cache.items() if v[0] <= _now - FILL_STALE_MAX]:   # 過期太久的順手清掉（剛過期的留著，見 wait_fill）
                    _cache.pop(_k, None)
                _bytes = sum(len(v[2]) for v in _cache.values())
                while _cache and (len(_cache) > CACHE_MAX or _bytes > CACHE_MAX_BYTES):
                    _bytes -= len(_cache.popitem(last=False)[1][2])
    except Exception as e:
        logger.warning(f"protect.after: {e}")
    return resp


def _fill_done(key, ent, held: bool):
    """放掉重算鎖（held＝自己持有中），使用人數減一，歸零就從表上移除。"""
    if held:
        try:
            ent[0].release()
        except RuntimeError:
            pass
    with _cache_lock:
        ent[1] -= 1
        if ent[1] <= 0 and _fill_locks.get(key) is ent:
            _fill_locks.pop(key, None)


def teardown(_exc):
    f = getattr(g, "_pc_fill", None)
    if f is not None:
        g._pc_fill = None
        _fill_done(f[0], f[1], True)
    if getattr(g, "_pc_sem", False):
        g._pc_sem = False
        try:
            _sem.release()
        except ValueError:
            pass


def clear_cache():
    with _cache_lock:
        _cache.clear()
    scrub_memo.clear()
    _clean.clear()


def install(app):
    """在 members.gate 註冊『之後』呼叫：first_guard 插到最前面，快取與名額檢查接在登入檢查之後。"""
    app.before_request_funcs.setdefault(None, []).insert(0, first_guard)
    app.before_request(member_get_guard)       # SEC-03②：登入牆之後、快取之前（快取不能比白名單先回應）
    app.before_request(after_auth_guard)
    app.after_request(after)
    app.teardown_request(teardown)
