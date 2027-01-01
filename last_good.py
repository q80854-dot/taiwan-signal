"""重啟後先拿「上一份成功的回應」頂著（2026-12-31 站主要求：系統穩定度優先）。

問題：各端點的「上一份成功資料」只在記憶體。部署或重啟後如果外部來源剛好慢或斷線，手上什麼都沒有，
畫面只能顯示「暫時無法讀取」。這裡把少數全站共用、每天才變一次的市場資料回應，定期存一份到資料庫；
重啟後端點回「資料還在準備」（503 load_pending／load_failed）時，改回存下的那一份。

規則：
- 只收 KEEP 列出的路徑：和「誰在看」無關的市場資料。個人資料、正式訊號、持倉、盤中報價一律不存。
- 站主版與會員版分開存、分開取；取出後仍會再走一次會員欄位過濾（掛在 members.scrub_private 之前執行）。
- 存下的內容一字不改：每個數字帶的資料日期照原樣；另加 X-Data-Stale、X-Data-Saved（存下的時間），畫面會明講。
- 存檔由網頁請求順便觸發（背景執行緒），每 30 分鐘最多一次、內容沒變就 6 小時才寫一次；壓縮後約幾百 KB。
- 超過 MAX_AGE 就不用，照舊回 503；端點本來就有資料時完全不介入。任何錯誤都不影響原本的回應。
"""
import base64
import gzip
import hashlib
import json
import logging
import re
import threading
import time
from collections import OrderedDict

logger = logging.getLogger(__name__)
META = "last_good:v1"
KEEP = frozenset((
    "/api/index/history", "/api/market/daily", "/api/market/breadth", "/api/market/breadth-trend", "/api/market/sectors",
    "/api/market/rankings", "/api/market/price-ranks", "/api/market/chip-ranks", "/api/market/trade-limits", "/api/market/turnover",
    "/api/market/inst-rank", "/api/market/inst-flow", "/api/market/inst-flow-sectors", "/api/material_news", "/api/calendar",
    "/api/econ-calendar", "/api/macro", "/api/etf"))
MAX_AGE = 18 * 3600          # 超過就不用（跨過一個交易日的盤後更新，數字已經換過）
MAX_ONE, MAX_ALL, MAX_N = 200_000, 1_500_000, 60
CODES = ("load_pending",)
# 沿用舊資料、抓取失敗、還在抓、缺一塊（partial 有內容）的回應都不算完整，不存
INCOMPLETE = re.compile(rb'"(?:stale|load_failed|pending|partial)"\s*:\s*(?:true|\[\s*[^\]\s]|\{\s*[^}\s]|"[^"])')
_lock = threading.Lock()
_init = threading.Lock()      # 讀回只做一次（開機預熱和第一個請求可能同時來）
_mem: "OrderedDict[str, list]" = OrderedDict()       # 鍵 -> [存下時間, 內容, 位元組數]
_st = {"loaded": False, "sig": "", "served": 0, "next": 0.0, "wrote": 0.0, "retry": 0.0}
FLUSH_EVERY = 30 * 60


def _key(req) -> str:
    import members
    role = "o" if members.viewer_is_owner() else "m"
    return json.dumps([role, req.path, sorted((k, req.args.getlist(k)) for k in req.args)], ensure_ascii=False)


def note(resp) -> None:
    """端點回了一份完整、新鮮的 JSON：記進記憶體（過濾完才呼叫，見 protect.after）。"""
    from flask import request
    if request.method != "GET" or request.path not in KEEP or resp.status_code != 200 or resp.direct_passthrough:
        return
    if resp.headers.get("X-Data-Stale") or not (resp.content_type or "").startswith("application/json"):
        return
    body = resp.get_data()
    if not 2 < len(body) <= MAX_ONE or INCOMPLETE.search(body):
        return
    k = _key(request)
    with _lock:
        _mem[k] = [time.time(), body.decode("utf-8"), len(body)]
        _mem.move_to_end(k)
        while len(_mem) > MAX_N or sum(v[2] for v in _mem.values()) > MAX_ALL:
            _mem.popitem(last=False)
        now, due = time.time(), _st["next"]
        if now >= due:                   # 啟動後先等 3 分鐘讓資料到齊，之後每 30 分鐘最多一次；沒有人看就不寫
            _st["next"] = now + (FLUSH_EVERY if due else 180)
    if due and now >= due:
        threading.Thread(target=_flush_quiet, daemon=True, name="last-good").start()


def _flush_quiet() -> None:
    try:
        flush()
    except Exception as e:
        logger.warning(f"last_good flush: {type(e).__name__}")


def flush() -> bool:
    """存進資料庫；內容沒變就不寫。啟動後還沒讀到資料庫裡那一份時不寫，免得用剛累積的幾筆蓋掉整份。"""
    restore(wait=True)
    if not _st["loaded"]:
        return False
    with _lock:
        snap = {k: list(v) for k, v in _mem.items() if time.time() - v[0] < MAX_AGE}
    if not snap:
        return False
    sig = hashlib.sha256(json.dumps({k: v[1] for k, v in snap.items()}, sort_keys=True).encode()).hexdigest()
    if sig == _st["sig"] and time.time() - _st["wrote"] < 6 * 3600:      # 內容沒變也每 6 小時更新一次「幾點確認過」
        return False
    from state_store import store
    blob = base64.b64encode(gzip.compress(json.dumps(snap, ensure_ascii=False).encode("utf-8"), 6)).decode()
    if not store.set_meta(META, {"z": blob}):
        return False
    _st.update(sig=sig, wrote=time.time())
    return True


def restore(wait: bool = False) -> int:
    """從資料庫讀回（重啟後第一次用到時，或開機預熱）。讀過就不再讀；記憶體已有較新的不覆蓋。wait＝背景存檔用，不受冷卻限制。"""
    if _st["loaded"]:
        return 0
    if (not wait and time.monotonic() < _st["retry"]) or not _init.acquire(timeout=10 if wait else 0.5):     # 1/2：資料庫慢的時候，其他請求不跟著排隊
        return 0
    try:
        if _st["loaded"]:
            return 0
        n = _restore()
        if not _st["loaded"]:
            _st["retry"] = time.monotonic() + 15        # 讀不到：15 秒內不再每個請求各試一次
        return n
    finally:
        _init.release()


def _restore() -> int:
    from state_store import store
    st, v = store.read_meta(META)
    if st == "error":
        return 0                      # 資料庫暫時不能用：下次再試
    n, now = 0, time.time()
    try:
        d = json.loads(gzip.decompress(base64.b64decode(v["z"]))) if isinstance(v, dict) and v.get("z") else {}
    except Exception as e:
        logger.warning(f"last_good restore: {type(e).__name__}")
        d = {}
    with _lock:
        for k, x in d.items():
            if k not in _mem and now - float(x[0]) < MAX_AGE:
                _mem[k] = [float(x[0]), str(x[1]), len(str(x[1]).encode("utf-8"))]
                n += 1
        _st["loaded"] = True
    return n


def have(req) -> bool:
    """這個請求等不到來源時，有沒有存下的那一份可以給（req_budget 用來決定要不要陪等）。"""
    if req.method != "GET":
        return False
    if req.path == "/api/public/pulse":
        return bool(index_close([])[0])
    if req.path not in KEEP or req.path == "/api/etf":      # ETF 等不到會先給缺一塊的內容，不縮短等待
        return False
    restore()
    with _lock:
        x = _mem.get(_key(req))
    return bool(x) and time.time() - x[0] <= MAX_AGE


def serve(resp):
    """after_request（最先執行）：端點說資料還在準備 → 有存下的就回那一份。"""
    try:
        from flask import request
        if request.method != "GET" or request.path not in KEEP or not (
                resp.status_code == 503 or resp.status_code == 200 and not resp.direct_passthrough and len(resp.get_data()) < 2000):
            return resp
        j = resp.get_json(silent=True)
        if not isinstance(j, dict) or not (j.get("code") in CODES or j.get("load_failed") is True):
            return resp
        # 12/31：加權指數走勢、成交金額讀不到時回的是 200＋ok=false（整份沒有內容），原本不算在內，存了也沒用到
        if resp.status_code == 200 and not (j.get("ok") is False and j.get("pending") is True):
            return resp
        restore()
        with _lock:
            x = _mem.get(_key(request))
        if not x or time.time() - x[0] > MAX_AGE:
            return resp
        import app
        app._mark_stale()             # 不進任何回應快取，並標 X-Data-Stale
        resp.set_data(x[1])
        resp.status_code, resp.mimetype = 200, "application/json"
        resp.headers.pop("Retry-After", None)
        resp.headers["Content-Length"] = str(len(resp.get_data()))
        resp.headers["X-Data-Saved"] = time.strftime("%Y-%m-%d %H:%M", time.gmtime(x[0] + 8 * 3600))
        _st["served"] += 1
        if _st["served"] in (1, 10, 100, 1000):
            logger.info(f"[LAST_GOOD] 已用存下的回應頂替 {_st['served']} 次（{request.path}）")
    except Exception as e:
        logger.warning(f"last_good serve: {type(e).__name__}")
    return resp


def clear() -> None:
    """測試用：回到剛啟動的狀態。"""
    with _lock:
        _mem.clear()
        _st.update(loaded=False, sig="", served=0, next=0.0, wrote=0.0, retry=0.0)


# ── 加權指數官方收盤（首頁用）──
INDEX_KEY = "last_good:index_close:v1"
_ix: dict = {}


def index_close(pts: list, old: bool = False):
    """官方日線的最後兩天存一份在資料庫；重啟後官方檔還沒抓到時先用它。每一點都是當時抓到的官方值、帶自己的日期，
    超過 10 天就不用（春節連假最長約 10 天）。回傳 (日線, 是不是存下的那份)。old=True：手上這份本來就是舊的，不存。"""
    from datetime import date, datetime, timedelta, timezone
    from state_store import store
    try:
        if pts:
            last = [list(p) for p in pts[-2:]]
            if not old and _ix.get("pts") != last:
                have = (store.get_meta(INDEX_KEY) or {}).get("pts") or []
                if have != last and (not have or str(have[-1][0]) <= str(last[-1][0])):
                    store.set_meta(INDEX_KEY, {"pts": last})
                _ix["pts"] = last
            return pts, False
        kept = (store.get_meta(INDEX_KEY) or {}).get("pts") or []
        today = datetime.now(timezone(timedelta(hours=8))).date()
        if kept and 0 <= (today - date.fromisoformat(str(kept[-1][0]))).days <= 10:
            return kept, True
    except Exception as e:
        logger.warning(f"加權收盤備份讀寫失敗：{type(e).__name__}")
    return pts, False
