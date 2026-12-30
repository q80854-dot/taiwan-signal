"""FinMind 資料模組（https://api.finmindtrade.com/api/v4/data）。

2026-10-12 用瀏覽器實測：未登入的免費額度可用的資料集有
  股價、本益比/淨值比/殖利率、融資融券、三大法人買賣超、外資持股、借券成交、當沖、
  月營收、綜合損益表、資產負債表、現金流量表、股利政策、個股新聞、
  大盤三大法人、大盤融資融券、台指期貨日成交、期貨三大法人。
需要付費等級（本模組不使用）：股權分散表、市值、大額交易人、券商分點、分 K。

設計原則——「準確、穩定」：
  1. 額度保護：未帶 token 每小時 300 次、帶 token 600 次。本模組自己記帳，用到 90% 就停止對外請求，
     改回傳快取（標記 stale），不讓一般使用者的查詢把額度耗光、拖累排程更新。
  2. 失敗不空白：任何請求失敗（逾時、額度、維護）都沿用上一次成功的資料，並標記 stale 與原因，
     前端會顯示「沿用前次資料」，不會假裝是最新。
  3. 每筆資料都帶資料日期；日期早於預期交易日就標記落後。
  4. token 只從環境變數 FINMIND_TOKEN 讀，以 Authorization 標頭送出，不寫進日誌、不回傳給前端。
"""
import base64
import hashlib
import json
import logging
import math
import os
import re
import threading
import time
import contextvars
import zlib
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Tuple

import requests

import inst_dealer

logger = logging.getLogger(__name__)

BASE = "https://api.finmindtrade.com/api/v4/data"
TOKEN = os.environ.get("FINMIND_TOKEN", "").strip()
HOURLY_LIMIT = 600 if TOKEN else 300
BUDGET = int(HOURLY_LIMIT * 0.9)            # 留 10% 給排程與意外
ANON_BUDGET = int(300 * 0.9)                 # 免登入（不帶 token）的官方上限 300 次／時，同樣留 10%
_calls: deque = deque()                     # 最近一小時每次對外請求的時間
_lock = threading.Lock()
_cache: Dict[tuple, dict] = {}
_auth_mode = "header"                       # 目前有效的 token 傳法（header／param）
_token_bad_until = 0.0                      # token 被拒時，暫時改用免登入額度到這個時間
_blocked_until = 0.0                        # 被 FinMind 回報額度用完／維護時，暫停到這個時間
_stats = {"calls": 0, "cache_hits": 0, "errors": 0, "last_error": None, "last_ok": None, "last_http": None, "auth": None}
_POOL = ThreadPoolExecutor(max_workers=5)
_MAX_CACHE = 250   # 2026-11-14 記憶體稽核：存的是原始列（一檔約 1.3MB），800 筆估 60–100MB；DB 另有持久快取可回填
_FIN_DAYS = 1500                              # 三張財報共用同一個查詢區間（約 16 季），才會命中同一份快取、不多吃額度

# 各資料的快取秒數：盤後資料一天才變一次，不必頻繁問；新聞與當日籌碼短一點。
TTL = {
    "TaiwanStockPrice": 900, "TaiwanStockPER": 3600, "TaiwanStockDayTrading": 1800,
    "TaiwanStockMarginPurchaseShortSale": 1800, "TaiwanStockInstitutionalInvestorsBuySell": 1800,
    "TaiwanStockShareholding": 12 * 3600, "TaiwanStockSecuritiesLending": 3600,
    # ★ 2026-10-16：季報/月營收/股利等慢變資料拉長 TTL，盤中直接吃昨晚快取、免再打 FinMind
    # 額度（避免額度用完時季報變空白）。配合 _stable_start 的月初對齊，快取鍵整月穩定。
    "TaiwanStockMonthRevenue": 2 * 24 * 3600, "TaiwanStockFinancialStatements": 3 * 24 * 3600,
    "TaiwanStockBalanceSheet": 3 * 24 * 3600, "TaiwanStockCashFlowsStatement": 3 * 24 * 3600,
    "TaiwanStockDividend": 7 * 24 * 3600, "TaiwanStockInfo": 7 * 24 * 3600, "TaiwanStockNews": 900,
    "TaiwanStockTotalInstitutionalInvestors": 900, "TaiwanStockTotalMarginPurchaseShortSale": 900,
    "TaiwanFuturesDaily": 600, "TaiwanFuturesInstitutionalInvestors": 600,
}


# ───────── 持久快取（寫進 DB）─────────
# 部署／重啟會清空記憶體；若 FinMind 當下又剛好額度用完（402），整頁資料就會空白。
# 所以每次成功取得的資料都存進 DB（壓縮後），重啟後直接沿用，額度暫停期間也能顯示最近一次成功的資料。
_PERSIST_MAX = 700_000          # 壓縮後超過這個大小就不存
_boot_loaded = False


def _pkey(key: tuple) -> str:
    return "fm:" + hashlib.sha1(repr(key).encode(), usedforsecurity=False).hexdigest()[:28]


def _pget(name: str):
    try:
        from state_store import store
        return store.get_meta(name, None)
    except Exception:
        return None


def _pset(name: str, value: str):
    try:
        from state_store import store
        store.set_meta(name, value)
    except Exception as e:
        logger.debug("finmind persist %s: %s", name, e)


def _persist_load(key: tuple) -> Optional[dict]:
    raw = _pget(_pkey(key))
    if not raw or not isinstance(raw, str):
        return None
    try:
        d = json.loads(zlib.decompress(base64.b64decode(raw)).decode("utf-8"))
        return {"rows": d["rows"], "ts": float(d["ts"])}
    except Exception:
        return None


def _persist_save(key: tuple, rows: list, ts: float):
    try:
        raw = base64.b64encode(zlib.compress(json.dumps({"ts": ts, "rows": rows}, ensure_ascii=False,
                                                        separators=(",", ":")).encode("utf-8"), 6)).decode("ascii")
        if len(raw) <= _PERSIST_MAX:
            _pset(_pkey(key), raw)
    except Exception as e:
        logger.debug("finmind persist save: %s", e)


def _load_block_once():
    """重啟後沿用上次的『暫停到何時』，避免剛重啟就又去撞已經用完的額度。
    ★ 2026-11-12：一併載回最近一小時的請求時間戳。原本 _calls 只在記憶體，每次重啟（部署）
    歸零，budget_left() 永遠顯示額度全滿、90% 保護線形同虛設——線上今日 4 次「已達額度上限，
    熔斷 15 分鐘」皆發生在部署後的開機預熱。熔斷期間所有 FinMind 資料都拿不到，比提早自我節流
    （改用快取）更糟。"""
    global _boot_loaded, _blocked_until
    if _boot_loaded:
        return
    _boot_loaded = True
    try:
        v = float(_pget("fm:blocked_until") or 0)
        if v > time.time():
            _blocked_until = max(_blocked_until, v)
    except Exception:
        pass
    try:
        raw = _pget("fm:calls_1h")
        ts = json.loads(raw) if isinstance(raw, str) else (raw or [])
        now = time.time()
        with _lock:
            known = set(_calls)
            for t in sorted(float(x) for x in ts):
                if now - t <= 3600 and t not in known:
                    _calls.append(t)
            # 保持時間遞增，budget_left() 依序淘汰一小時前的紀錄
            ordered = sorted(_calls)
            _calls.clear()
            _calls.extend(ordered)
    except Exception as e:
        logger.debug("finmind calls restore: %s", e)


def _calls_persist():
    """把最近一小時的請求時間戳寫回資料庫，讓重啟後的額度保護線延續。失敗不影響請求本身。"""
    try:
        now = time.time()
        with _lock:
            snap = [round(t, 1) for t in _calls if now - t <= 3600]
        _pset("fm:calls_1h", json.dumps(snap))
    except Exception as e:
        logger.debug("finmind calls persist: %s", e)


def tpe_now() -> datetime:
    return datetime.now(timezone.utc) + timedelta(hours=8)


def _day(offset_days: int = 0) -> str:
    return (tpe_now() + timedelta(days=offset_days)).strftime("%Y-%m-%d")


# ★ 2026-12-02（#64 額度少算）：本機只記得「這個程序」打出去的次數；多個程序或重新部署時會少算，
# 導致以為還有額度、實際已被 FinMind 拒絕。改為定期向 FinMind 官方查詢本小時實際用量
# （api.web.finmindtrade.com/v2/user_info：user_count／api_request_limit），兩者取較保守的一個。
# 背景執行緒查詢、5 分鐘一次，不卡住任何請求；查不到或欄位不合理時照舊只用本機計數。
USER_INFO_URL = "https://api.web.finmindtrade.com/v2/user_info"
_UI_TTL = 300
# 最近一次「成功」的官方快照（整組一次發布，讀取不會混到兩代值）：(user_count, api_request_limit, ok_at)
_UI_SNAP = None
# 最近一次刷新的狀態（失敗不清掉仍有效的快照——Codex #64 審查）
_UI = {"at": 0.0, "error": None, "busy": False}
_UI_LOCK = threading.Lock()
_SNAP_MAX_AGE = 3600
_UNSET = object()                     # 「呼叫端沒傳快照」；None 則代表「讀到的就是沒有快照」


def _refresh_official_usage():
    global _UI_SNAP
    try:
        # token 放在 Authorization 標頭（官方文件與 SDK 的傳法），不放網址，避免進入任何請求日誌
        # 扣除分界取「送出查詢之前」：查詢途中本機送出的請求一律再扣一次（寧可多扣，不可漏扣；Codex 第 2 輪）
        t0 = time.time()
        r = requests.get(USER_INFO_URL, headers={"Authorization": f"Bearer {TOKEN}"}, timeout=(4, 8))
        j = r.json() if r.status_code == 200 else {}
        j = j if isinstance(j, dict) else {}
        cnt, lim = j.get("user_count"), j.get("api_request_limit")
        # bool 是 int 的子類別，true/false 不可當成數字
        if type(cnt) is int and type(lim) is int and lim > 0 and 0 <= cnt <= lim * 3:
            _UI_SNAP = (cnt, lim, t0)
            _UI["error"] = None
        else:
            _UI["error"] = f"HTTP {r.status_code} 欄位不符"
    except Exception as e:
        _UI["error"] = type(e).__name__
    finally:
        _UI["at"] = time.time()
        _UI["busy"] = False


def official_usage(kick: bool = True, raw=_UNSET, now=None) -> Dict:
    """FinMind 官方回報的本小時用量。超過 5 分鐘就在背景更新；刷新失敗時最近一次成功快照在 1 小時內仍採用。"""
    if TOKEN and kick:
        start = False
        with _UI_LOCK:
            if not _UI["busy"] and time.time() - _UI["at"] > _UI_TTL:
                _UI["busy"] = True
                start = True
        if start:
            try:
                threading.Thread(target=_refresh_official_usage, daemon=True, name="fm-user-info").start()
            except Exception as e:                         # 執行緒開不起來：清旗標、照舊用本機計數，下次再試
                logger.warning("finmind user_info 背景查詢無法啟動：%s", e)
                _UI["busy"] = False
                _UI["at"] = time.time()
    snap = _UI_SNAP if raw is _UNSET else raw
    now = time.time() if now is None else now
    fresh = bool(snap) and now - snap[2] <= _SNAP_MAX_AGE
    return {"count": snap[0] if fresh else None, "limit": snap[1] if fresh else None,
            "snapshot_at": snap[2] if snap else None, "age_sec": int(now - snap[2]) if snap else None, "refreshed_at": _UI["at"] or None, "error": _UI["error"]}


def _snap(raw=_UNSET, now=None):
    """raw：呼叫端先讀好的同一份 _UI_SNAP（同一次判斷只讀一次，避免背景刷新中途換掉快照；Codex 第 8 輪）。"""
    snap = _UI_SNAP if raw is _UNSET else raw              # 傳入 None 代表「這次判斷讀到的是沒有快照」，不再重讀
    now = time.time() if now is None else now
    # 成功快照 1 小時內都採用（之後再由本機扣掉快照後送出的請求）。官方用量只會因時間經過而下降，
    # 沿用較舊的快照只會更保守；若改成 10 分鐘就失效，刷新持續失敗時會跳回本機預算而超用（Codex 第 3 輪）。
    # 超過 1 小時後，快照計入的請求不論官方採整點重置或滾動一小時都已不再計算，沿用它沒有意義；
    # 快照之後「其他程序」的用量本來就看不到（快照才 10 秒也一樣），屬 DECISION_LOG 已載明的多程序限制，
    # 超過時由 402 斷路與官方資料補位處理（Codex 第 4 輪討論）。
    return snap if (TOKEN and snap and now - snap[2] <= _SNAP_MAX_AGE) else None


def _official_left(raw=_UNSET, now=None):
    """官方快照換算的剩餘次數，並扣掉「快照之後」本機已送出的請求（只讀記憶體，可在鎖內呼叫）。沒有快照回 None。"""
    snap = _snap(raw, now)
    if not snap:
        return None
    cnt, lim, at = snap
    since = sum(1 for t in _calls if t > at)
    return int(lim * 0.9) - cnt - since


def _cap_info(raw=_UNSET, now=None):
    """(上限次數×1 的方案上限, 來源)：與 _budget_cap() 同一套規則，供額度判斷與健康頁共用。"""
    raw = _UI_SNAP if raw is _UNSET else raw
    snap = _snap(raw, now)
    if snap:
        return snap[1], "official"
    old = raw if TOKEN else None
    # 快照過期（舊用量已不計）：曾確認過的官方上限若比預設低，仍以較低者為準，不因查不到就放寬（Codex 第 5 輪）
    if old and int(old[1] * 0.9) < BUDGET:
        return old[1], "official_expired"
    return HOURLY_LIMIT, "default"


def _budget_cap(raw=_UNSET, now=None) -> int:
    """本小時可用上限：官方回報的方案上限（付費方案可能高於預設 600）×90%；查不到就用預設。"""
    lim, src = _cap_info(raw, now)
    return BUDGET if src == "default" else int(lim * 0.9)


def _left_locked() -> int:
    """鎖內使用：本機計數與官方用量取較保守者（上限依官方方案）。快照只讀一次，同一時間點計算。"""
    raw, now = _UI_SNAP, time.time()
    off = _official_left(raw, now)
    local = _budget_cap(raw, now) - len(_calls)
    return min(local, off) if off is not None else local


def budget_left() -> int:
    now = time.time()
    with _lock:
        while _calls and now - _calls[0] > 3600:
            _calls.popleft()
    official_usage()                                  # 過期時在背景更新
    with _lock:
        # 上限依官方方案；本機這 5 分鐘內新打的次數官方可能還沒算進去，所以本機與官方取較少者
        return max(0, _left_locked())


def reserve_call(mode: str = None) -> bool:
    """2026-11-14（使用者同意第一批清理）：給 finmind.py（財報去累計、經營效率、個股法人、新聞）用的共用額度記帳。
    原本 finmind.py 自己打 FinMind、沒算進這裡的每小時額度，90% 保護線會被繞過。
    額度還有 → 記一次並回 True；已到保護線或暫停中 → 回 False（呼叫端改走快取／回空）。"""
    _load_block_once()
    if _CACHE_ONLY.get():
        return False                          # 該會員本小時查詢較多：只用快取（資安稽核 #1）
    if time.time() < _blocked_until or budget_left() <= 0:
        return False
    with _lock:
        if _RESEARCH.get() and _left_locked() <= RESEARCH_RESERVE:
            return False                      # 研究頁查詢：保留額度給選股掃描（Codex 第 3 輪）
        if _left_locked() <= 0:
            return False                      # 檢查與記帳在同一鎖內
        if mode == "anon" and TOKEN and len(_calls) >= ANON_BUDGET:
            return False                      # 免登入只有 300 次／時，不沿用付費方案上限（Codex #291 第 13 輪）
        _calls.append(time.time())
    _calls_persist()
    _stats["calls"] += 1
    return True


def status() -> Dict:
    """給管理頁／健康檢查：額度、快取、最近錯誤（不含 token）。"""
    budget_left()                                                      # 清掉一小時前的紀錄（必要時觸發背景刷新）
    raw, now = _UI_SNAP, time.time()                                   # 之後只用這一份快照、同一時間點
    _lim, _src = _cap_info(raw, now)
    with _lock:
        _off = _official_left(raw, now)
        _loc = _budget_cap(raw, now) - len(_calls)
        _left = max(0, min(_loc, _off) if _off is not None else _loc)
        _n_local = len(_calls)                                         # 與餘額同一時間點
    return {"has_token": bool(TOKEN), "hourly_limit": _lim,          # 與 _budget_cap() 實際採用的上限一致
            "hourly_limit_source": _src, "budget_left": _left,
            "local_calls_1h": _n_local, "official_usage": official_usage(kick=False, raw=raw, now=now),
            "cache_entries": len(_cache), "blocked_for_sec": max(0, int(_blocked_until - time.time())),
            "token_fallback_sec": max(0, int(_token_bad_until - time.time())), **_stats}


def _prune():
    if len(_cache) <= _MAX_CACHE:
        return
    for k in sorted(_cache, key=lambda x: _cache[x]["ts"])[: len(_cache) - _MAX_CACHE + 50]:
        _cache.pop(k, None)


# ★ 2026-12-03 使用者：「资料在发布之后都要去抓取，并更新我们的旧资料」。慢變資料在「公布期」縮短快取：
# 月營收每月 1–15 日（法定 10 日前，部分公司更早）1 小時；季報（3/31、5/15、8/14、11/14 截止，陸續申報）
# 所在月份 6 小時；股利 1 天。其他時間維持原本長快取。快取鍵的月初對齊仍用原本的 TTL（額度用完時才找得到前一天的資料）。
# 這些資料集只給個股研究頁顯示（掃描評分用的是 fundamentals.py 的官方資料，不受影響）。
_FILING_MONTHS = {3, 4, 5, 7, 8, 10, 11}


def _publish_ttl(dataset: str, base: int) -> int:
    try:
        now = datetime.now(timezone(timedelta(hours=8)))
    except Exception:
        return base
    if dataset == "TaiwanStockMonthRevenue" and now.day <= 15:
        return min(base, 3600)
    if dataset in ("TaiwanStockFinancialStatements", "TaiwanStockBalanceSheet",
                   "TaiwanStockCashFlowsStatement") and now.month in _FILING_MONTHS:
        return min(base, 6 * 3600)
    if dataset == "TaiwanStockDividend":
        return min(base, 24 * 3600)
    return base


# FinMind 對這些資料集「一次只回 start_date 那一天」（帶 end_date 會回 400：we only send one day data）。
_ONE_DAY_SETS = {"TaiwanStockNews"}


def _stable_start(start: Optional[str], ttl: int) -> Optional[str]:
    """★ 2026-10-16 根因修復：原本各 sec_* 都用 start=_day(-N)（今天往前推 N 天），
    這個 start 每天都不一樣，而快取鍵包含 start，所以昨天存進 DB 的季報／月營收等
    長 TTL 資料，今天用新的鍵永遠找不到 → 盤中額度用完時就變空白（使用者回報
    『昨晚可、今日盤中不行』的真正原因）。這裡把長 TTL（季報/月營收/股利/估值等）
    的 start 對齊到月初，讓快取鍵在整個月內穩定、可重用昨天抓到的資料；短 TTL
    （當日行情/新聞等本就要新）維持不變。"""
    if not start or ttl < 6 * 3600 or len(start) < 10:
        return start
    return start[:8] + "01"           # YYYY-MM-DD → YYYY-MM-01


# ★ 2026-12-01：免費（register）等級的 token 查「全市場」（不帶 data_id）的個股資料集會被拒：
# status 400「Your level is register. Please update your user level」。這是帳號等級限制、不是暫時故障；
# 記下來 7 天內不再對該資料集發全市場查詢（存資料庫，重啟後仍記得），避免每次重啟都多一筆失敗、
# 讓健檢顯示「FinMind 成功率偏低」。使用者若換成贊助等級 token，7 天後自動再試（或清掉 meta 立即生效）。
_LEVEL_DENY_SEC = 7 * 86400
_level_denied: Dict[str, float] = {}


def level_denied(dataset: str) -> bool:
    """這個資料集的全市場查詢是否因帳號等級被拒（7 天內）。"""
    if dataset not in _level_denied:
        try:
            _level_denied[dataset] = float(_pget(f"fm:level_denied:{dataset}") or 0)
        except Exception:
            _level_denied[dataset] = 0.0
    return time.time() < _level_denied[dataset]


def _mark_level_denied(dataset: str):
    until = time.time() + _LEVEL_DENY_SEC
    _level_denied[dataset] = until
    _pset(f"fm:level_denied:{dataset}", str(until))
    logger.info(f"FinMind {dataset} 全市場查詢：帳號等級不支援（register），{_LEVEL_DENY_SEC // 86400} 天內不再嘗試")


def fm_get(dataset: str, data_id: Optional[str] = None, start: Optional[str] = None,
           end: Optional[str] = None, ttl: Optional[int] = None, force: bool = False) -> Dict:
    """→ {rows, ok, stale, fetched_at, error}。永遠回傳 dict，不丟例外。"""
    global _blocked_until, _token_bad_until, _auth_mode
    base_ttl = TTL.get(dataset, 900) if ttl is None else ttl
    if dataset not in _ONE_DAY_SETS:
        start = _stable_start(start, base_ttl)    # 長 TTL 對齊月初，讓快取鍵不隨日期漂移（單日資料集不可對齊，否則查錯日子）
    ttl = _publish_ttl(dataset, base_ttl) if ttl is None else ttl
    key = (dataset, data_id, start, end)
    _load_block_once()
    c = _cache.get(key)
    if c is None:
        c = _persist_load(key)
        if c:
            _cache[key] = c
            _prune()          # 12/27：從資料庫載回也要守筆數上限（FinMind 被擋時原本只進不出）
    if c and not force and time.time() - c["ts"] < ttl:
        _stats["cache_hits"] += 1
        return {"rows": c["rows"], "ok": True, "stale": False, "fetched_at": c["ts"], "error": None}

    def fallback(err: str) -> Dict:
        _stats["errors"] += 1
        _stats["last_error"] = f"{dataset}: {err}"[:200]
        if c:
            return {"rows": c["rows"], "ok": True, "stale": True, "fetched_at": c["ts"], "error": err}
        return {"rows": [], "ok": False, "stale": False, "fetched_at": None, "error": err}

    if _CACHE_ONLY.get():
        return fallback("本小時你查詢的個股較多，這部分先用快取／官方資料（約一小時後恢復）")
    if time.time() < _blocked_until:
        return fallback("FinMind 暫停請求中（額度或維護）")
    if not data_id and level_denied(dataset):
        return fallback("帳號等級不支援全市場查詢（register），近 7 天內被拒過，不再嘗試")
    if budget_left() <= 0:
        return fallback("本小時 FinMind 額度已用到保護線，改用快取")
    research = _RESEARCH.get()
    if research and budget_left() <= RESEARCH_RESERVE:
        return fallback("本小時 FinMind 額度保留給選股掃描，研究頁先用快取／官方資料")
    params = {"dataset": dataset}
    if data_id:
        params["data_id"] = data_id
    if start:
        params["start_date"] = start
    if end:
        params["end_date"] = end
    last = "未知錯誤"
    # 認證順序：token 放標頭 → token 放參數（兩種 FinMind 都支援，記住哪種有效）→ 免登入。
    # 帶 token 全被拒時 10 分鐘內直接走免登入，不讓單一 token 問題讓整站沒資料。
    modes = []
    if TOKEN and time.time() >= _token_bad_until:
        modes = ["param", "header"] if _auth_mode == "param" else ["header", "param"]
    modes.append("anon")
    token_denied = 0
    for mode in modes:
        headers = {"Authorization": f"Bearer {TOKEN}"} if mode == "header" else {}
        prm = dict(params, token=TOKEN) if mode == "param" else params
        try:
            with _lock:
                if research and _left_locked() <= RESEARCH_RESERVE:     # 扣完仍需保留 RESERVE 次
                    return fallback("本小時 FinMind 額度保留給選股掃描，研究頁先用快取／官方資料")
                if _left_locked() <= 0:                                  # 檢查與記帳在同一鎖內（含每次認證重試）
                    return fallback("本小時 FinMind 額度已用到保護線，改用快取")
                anon_capped = bool(mode == "anon" and TOKEN and len(_calls) >= ANON_BUDGET)
                if not anon_capped:
                    _calls.append(time.time())                           # 檢查與記帳仍在同一把鎖內
            if anon_capped:
                # token 被拒改走免登入：免登入只有 300 次／時，不可沿用付費方案的上限（Codex #291 第 12 輪）。
                # 帶 token 都被拒、免登入也不能再送＝實際上已無額度：比照「全部被拒」暫停 5 分鐘，
                # 不讓之後每次呼叫都再浪費兩次被拒的請求（獨立審查 #291）
                if token_denied:
                    _token_bad_until = time.time() + 600
                    _blocked_until = time.time() + 300
                    _pset("fm:blocked_until", str(_blocked_until))
                    return fallback(last)
                return fallback("本小時免登入額度已用到保護線，改用快取")
            _calls_persist()
            _stats["calls"] += 1
            r = requests.get(BASE, params=prm, headers=headers, timeout=20)
            try:
                j = r.json()
            except Exception:
                j = {}
            if r.status_code == 200 and (not isinstance(j, dict) or (j.get("status", 200) == 200 and (
                    not isinstance(j.get("data"), list) or any(not isinstance(x, dict) for x in j["data"])))):
                # ★ 2026-12-02（Codex 交叉審查）：研究頁查詢遇到 HTTP 200 但不是 FinMind 的 JSON（維護頁、代理錯誤頁）
                # 或缺 data 清單 → 當失敗、不快取、不換認證重試（原本被當成「成功、0 筆」→ 誤顯示「沒有資料」）。
                # ★ 12/05（Codex 抓資料稽核 #7，站主 12/05 核准依建議進行）：擴大到所有呼叫（含選股掃描）。
                #   原本非研究呼叫會把維護頁存成「成功、0 筆」，並蓋掉同一鍵上一份成功的表。
                #   合法 JSON 的空清單（data: []）照舊算成功、照舊快取；只有格式不符才走沿用舊快取／失敗。
                return fallback("FinMind 回應格式不符（非 JSON 或缺 data）")
            st = j.get("status", r.status_code)
            msg = str(j.get("msg", ""))[:80]
            if st == 200 and r.status_code == 200:
                rows = j.get("data") or []
                _cache[key] = {"rows": rows, "ts": time.time()}
                _persist_save(key, rows, _cache[key]["ts"])
                _prune()
                _stats["last_ok"] = time.time()
                _stats["last_http"] = None
                _stats["auth"] = mode
                if mode != "anon":
                    _auth_mode = mode
                elif token_denied:
                    _token_bad_until = time.time() + 600     # 帶 token 都被拒、免登入可用：10 分鐘內直接走免登入
                return {"rows": rows, "ok": True, "stale": False, "fetched_at": _cache[key]["ts"], "error": None}
            _stats["last_http"] = f"{dataset} {mode} HTTP {r.status_code} status {st} {msg}"[:200]
            denied = r.status_code in (401, 402, 403, 429) or st in (401, 402, 403, 429) or "limit" in msg.lower() or "token" in msg.lower()
            if denied and research:
                # 研究頁查詢被拒：不動選股掃描共用的認證、暫停狀態，也不換認證重試（Codex 第 3 輪）
                return fallback(f"HTTP {r.status_code} status {st} {msg}")
            if denied and mode != "anon":
                token_denied += 1
                last = f"HTTP {r.status_code} status {st} {msg}"     # 回報實際被拒原因，不是「未知錯誤」
                continue
            if denied:
                if token_denied:
                    _token_bad_until = time.time() + 600
                _blocked_until = time.time() + 300      # 帶 token 與免登入都被拒＝額度真的用完，暫停 5 分鐘（寫進 DB，重啟也記得）
                _pset("fm:blocked_until", str(_blocked_until))
                return fallback(f"HTTP {r.status_code} status {st} {msg}")
            if not data_id and "level" in msg.lower():
                _mark_level_denied(dataset)
            return fallback(f"status {st} {msg}")
        except Exception as e:   # 逾時、連線中斷、非 JSON（只記例外類型，避免把含 token 的網址寫進日誌）
            last = f"{type(e).__name__}"
            if isinstance(e, (requests.Timeout, requests.ConnectionError)):
                # 12/16 系統審查：網路逾時／斷線與認證方式無關，原本照樣換兩種認證再試（最壞約 3×21 秒、多吃額度）。
                # 改為直接走沿用快取／官方補位。
                return fallback(last)
            time.sleep(1.0)
    return fallback(last)


# ───────── 小工具 ─────────
def _f(x) -> Optional[float]:
    try:
        v = float(x)
        return v if math.isfinite(v) else None   # NaN／Infinity 當缺值（Codex 第 7 輪 #8）
    except Exception:
        return None


def _safe_url(u) -> str:
    u = str(u or "").strip()
    return u if re.match(r"^https?://", u, re.I) else ""


def _lots(shares) -> int:
    return int(round((_f(shares) or 0) / 1000))


def _inst_lots(shares) -> int:
    """法人用的股→張：半張往遠離 0 進位，與 finmind._lots 相同（只用在三大法人，借券、當沖維持原本 _lots；Codex #295 第 23、25 輪）。"""
    import math
    x = (_f(shares) or 0) / 1000
    return int(math.copysign(math.floor(abs(x) + 0.5), x))


def _sec(res: Dict, rows=None, extra: Optional[Dict] = None) -> Dict:
    d = {"ok": bool(res.get("ok")) and bool(res["rows"] if rows is None else rows),
         "stale": bool(res.get("stale")), "error": res.get("error")}
    if extra:
        d.update(extra)
    return d


def _clean_code(code: str) -> str:
    code = str(code or "").split(".")[0].strip().upper()
    return code if re.match(r"^[0-9A-Z]{3,8}$", code) else ""


# ───────── 個股：K 線補最新 ─────────
def price_bars(code: str, days: int = 20) -> Tuple[List[Dict], Dict]:
    """FinMind 日 K → [{date,open,high,low,close,volume(張)}]。volume 為 0 的（尚未成交／休市占位）略過。"""
    res = fm_get("TaiwanStockPrice", code, _day(-days))
    bars = []
    for r in res["rows"]:
        o, h, l, c, v = (_f(r.get(k)) for k in ("open", "max", "min", "close", "Trading_Volume"))
        if None in (o, h, l, c, v) or c <= 0 or v <= 0 or h < l:
            continue
        bars.append({"date": str(r["date"])[:10], "open": round(o, 2), "high": round(h, 2),
                     "low": round(l, 2), "close": round(c, 2), "volume": int(v // 1000), "shares": v, "change": _f(r.get("spread"))})
    bars.sort(key=lambda b: b["date"])
    return bars, res


RESEARCH_RESERVE = 150
# 個股研究頁的查詢在這個情境下執行（stock_pack、頁首官方日行情、顯示用日 K、逐日新聞）。
# 研究查詢：額度剩不到 RESEARCH_RESERVE 不送出（扣額與檢查在同一把鎖內）、回應格式不對直接失敗不換認證重試。
# 不在研究情境的呼叫（選股掃描的法人備援等）行為與改版前完全相同（Codex 2026-12-02 第 2 輪）。
_RESEARCH = contextvars.ContextVar("fm_research", default=False)
# 2026-12-03（資安稽核 #1）：單一會員本小時查過太多不同個股時，該請求只用快取／官方資料，不再向 FinMind 送新請求，
# 避免一位會員把全站共用的研究額度用完（站主不受限）。
_CACHE_ONLY = contextvars.ContextVar("fm_cache_only", default=False)


def research_call(fn, *a, cache_only: bool = False, **k):
    """在研究情境下執行 fn（同一執行緒）。cache_only=True：本次只用快取／官方資料，不送新的 FinMind 請求。"""
    tok = _RESEARCH.set(True)
    tok2 = _CACHE_ONLY.set(bool(cache_only) or _CACHE_ONLY.get())     # 巢狀呼叫沿用外層的限制
    try:
        return fn(*a, **k)
    finally:
        _CACHE_ONLY.reset(tok2)
        _RESEARCH.reset(tok)


def research_submit(pool, fn, *a, **k):
    """★ 2026-12-05 稽核 NEW-14：把研究工作丟進執行緒池。contextvars 不會自動帶進池裡的執行緒，原本池內只重設
    「研究情境」、沒帶「只用快取」→ 本小時額度用完的會員，背景工作仍會送新的 FinMind 請求。這裡在送出當下
    讀取呼叫端的 cache_only，明確傳給池內的 research_call。"""
    return pool.submit(research_call, fn, *a, cache_only=_CACHE_ONLY.get(), **k)


def research_budget_ok() -> bool:
    """個股研究頁額外的 FinMind 查詢（逐日新聞、頁首官方日行情、顯示用日 K、自動重試）只在本小時額度
    還剩 RESEARCH_RESERVE 以上時才做，把額度留給選股掃描的法人備援等（Codex 2026-12-02 最終審查）。"""
    try:
        if _CACHE_ONLY.get():
            return False
        return budget_left() >= RESEARCH_RESERVE
    except Exception:
        return False


def latest_official_bar(code: str) -> Optional[Dict]:
    """研究頁查詢（額度保留給選股掃描）。實作見 _latest_official_bar_impl。"""
    return research_call(_latest_official_bar_impl, code)


def _latest_official_bar_impl(code: str) -> Optional[Dict]:
    """最近一個交易日的官方日行情（FinMind TaiwanStockPrice＝證交所／櫃買官方，未還原）：收盤、官方漲跌（spread）、
    開高低、成交張數。與 price_bars(code, 12) 共用同一個快取鍵，不多耗額度。成交為 0 或欄位缺就回 None。
    ★ 2026-12-02（第三方審查／Codex 根因 3）：給個股頁頁首報價對齊用，不寫入任何掃描用資料。"""
    if not research_budget_ok():
        return None
    try:
        res = fm_get("TaiwanStockPrice", code, _day(-12))
        rows = [r for r in res.get("rows") or [] if r.get("date")]
        if not rows:
            return None
        r = max(rows, key=lambda x: str(x.get("date")))      # 先取最新一個官方交易日（Codex 最終審查）
        if not ((_f(r.get("Trading_Volume")) or 0) > 0 and _f(r.get("close"))):
            return None                                       # 最新一日無成交：不拿更早的日子冒充
        c, sp = _f(r.get("close")), _f(r.get("spread"))
        return {"date": str(r["date"])[:10], "close": c, "change": sp,
                "change_pct": round(sp / (c - sp) * 100, 2) if sp is not None and c - sp > 0 else None,
                "open": _f(r.get("open")), "high": _f(r.get("max")), "low": _f(r.get("min")),
                "volume_lots": int(_f(r.get("Trading_Volume")) // 1000), "stale": bool(res.get("stale"))}
    except Exception as e:
        logger.warning("finmind latest_official_bar %s: %s", code, e)
        return None


def newer_bars(code: str, cached_last_date: Optional[str]) -> List[Dict]:
    """快取最後一根之後的新 K 棒（K 線沿用舊資料時用來補上）。"""
    try:
        bars, _ = price_bars(code, 12)
    except Exception as e:
        logger.warning("finmind newer_bars %s: %s", code, e)
        return []
    ld = (cached_last_date or "")[:10]
    return [b for b in bars if b["date"] > ld]


def append_to_series(d: Dict, code: str) -> int:
    """d 是 {dates,opens,highs,lows,closes,volumes} 的欄位式 K 線；把 FinMind 比最後一根更新的日 K 接在後面。回傳新增根數。"""
    if not d or not d.get("dates"):
        return 0
    new = newer_bars(code, d["dates"][-1])
    for b in new:
        d["dates"].append(b["date"])
        d["opens"].append(b["open"]); d["highs"].append(b["high"]); d["lows"].append(b["low"])
        d["closes"].append(b["close"]); d["volumes"].append(b["volume"])
    return len(new)


# ───────── 個股研究 ─────────
def _by_date(rows: List[Dict]) -> Dict[str, List[Dict]]:
    out: Dict[str, List[Dict]] = {}
    for r in rows:
        out.setdefault(str(r.get("date"))[:10], []).append(r)
    return out


_RAW_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}([T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:?\d{2})?)?$")


def _valid_raw_date(v) -> bool:
    """原始日期字串是否為真實存在的日期（YYYY-MM-DD，可帶時間）。"""
    s = str(v or "").strip()
    if not _RAW_DATE_RE.match(s):
        return False
    try:
        from datetime import datetime as _dt
        if _dt.strptime(s[:10], "%Y-%m-%d").strftime("%Y-%m-%d") != s[:10]:
            return False
        if len(s) > 10:                                # 帶時間時，時間也必須合法（99:99 不收）
            _dt.fromisoformat(s.replace("Z", "+00:00").replace(" ", "T", 1))
        return True
    except Exception:
        return False


def _tday(d) -> bool:
    """交易日判斷：每次直接讀底層日曆（與 main 相同），不跨請求快取——快取曾造成休市資料更新後仍用舊判定
    （Codex #295 第 9、19 輪）。底層假日表本身在記憶體中，逐日查詢成本很低。"""
    import freshness
    return bool(freshness.is_trading_day(d))


def _chips_window_complete(dates: List[str]) -> bool:
    """期間合計用：這幾天在交易日曆上是否連續（中間沒有缺一天）。查不到日曆時保守視為不完整。"""
    try:
        from datetime import datetime as _dt, timedelta as _td
        ds = [_dt.strptime(x[:10], "%Y-%m-%d") for x in dates]
        if len(set(ds)) != len(ds) or not all(_tday(x) for x in ds):
            return False                                  # 有重複日期或非交易日（例如週六）：不算連續
        n, d, hi = 0, min(ds), max(ds)
        while d <= hi:
            if _tday(d):
                n += 1
            d += _td(days=1)
        return n == len(dates)
    except Exception:
        return False


def sec_chips(code: str) -> Dict:
    """三大法人買賣超（張）：近 10 日、5 日／20 日累計、連買連賣天數。
    ★ Codex #285 第 3 輪：某天缺某一類法人的資料就留空（不當 0）；期間合計要求每天都齊、而且在交易日曆上連續。"""
    res = fm_get("TaiwanStockInstitutionalInvestorsBuySell", code, _day(-45))
    days = []
    # 口徑與證交所 T86 一致：「外資」＝外資及陸資（不含外資自營商）；外資自營商歸入自營商（T86 的自營商＝合計−外資−投信）。
    # 研究頁會把 T86 與 FinMind 同日逐欄合併、算連買天數，口徑不同會接錯（Codex #295 第 20 輪）。
    groups = {"foreign": ("Foreign_Investor",), "trust": ("Investment_Trust",),
              "dealer": ("Dealer_self", "Dealer_Hedging", "Foreign_Dealer_Self")}
    # 先驗證「原始」日期字串再分組：只接受 YYYY-MM-DD（可帶時間），不存在的日期（11/31）、None、尾巴夾雜其他字的都不採用
    # （Codex #295 第 14、15 輪）
    rows_ok = [r for r in res["rows"] if _valid_raw_date(r.get("date"))]
    for d, rs in sorted(_by_date(rows_ok).items()):
        v, raw = {}, {}
        for k, names in groups.items():
            rows = [r for r in rs if r.get("name") in names]
            # 該類沒有任何一列，或任一列缺買／賣欄位：這一天這一類留空，不把缺的那邊當 0
            ok = rows and all(_f(r.get("buy")) is not None and _f(r.get("sell")) is not None for r in rows)
            raw[k] = sum(_f(r.get("buy")) - _f(r.get("sell")) for r in rows) if ok else None
            v[k] = _inst_lots(raw[k]) if ok else None   # 先加總股數再換張，不逐列取整
        # 合計用原始股數加總後只換張一次；自營商與 T86 同算法（inst_dealer：股數相減後換張），
        # 研究頁逐日混用 T86 與 FinMind 時期間合計才一致（Codex #295 第 22、25 輪；12/27 全站改用股數）
        tot = None if any(x is None for x in raw.values()) else _inst_lots(raw["foreign"] + raw["trust"] + raw["dealer"])
        if tot is not None:
            v["dealer"] = inst_dealer.from_shares(sum(raw.values()), raw["foreign"], raw["trust"])
        days.append({"date": d, **v, "total": tot})
    out = _sec(res, days)
    if days:
        def streak(k):
            n, s, nxt = 0, 0, None
            for x in reversed(days):
                if x[k] is None:
                    break
                if nxt is not None and not _chips_window_complete([x["date"], nxt]):
                    break                                     # 與後一筆之間缺交易日：不知道那天買或賣，連續天數到此為止
                nxt = x["date"]
                if x[k] > 0 and s >= 0:
                    s, n = 1, n + 1
                elif x[k] < 0 and s <= 0:
                    s, n = -1, n - 1
                else:
                    break
            return n

        def window_sum(n):
            w = days[-n:]
            if len(w) < n or not _chips_window_complete([x["date"] for x in w]):
                return None                                   # 天數不足或中間缺交易日：不產生合計
            return {k: (None if any(x[k] is None for x in w) else sum(x[k] for x in w))
                    for k in ("foreign", "trust", "dealer", "total")}
        out.update({
            "date": days[-1]["date"], "days": days[-10:],
            "sum5": window_sum(5), "sum20": window_sum(20),
            "streak": {"foreign": streak("foreign"), "trust": streak("trust"), "dealer": streak("dealer")} if len(days) >= 5 else None,
        })
    return out


def sec_margin(code: str) -> Dict:
    res = fm_get("TaiwanStockMarginPurchaseShortSale", code, _day(-30))
    days = []
    for r in sorted(res["rows"], key=lambda x: x.get("date", "")):
        mb, sb = _f(r.get("MarginPurchaseTodayBalance")), _f(r.get("ShortSaleTodayBalance"))
        if mb is None and sb is None:
            continue                       # 兩種餘額都缺才略過；只缺一種時保留另一種（Codex 第 5 輪），缺的顯示「—」
        mp, sp = _f(r.get("MarginPurchaseYesterdayBalance")), _f(r.get("ShortSaleYesterdayBalance"))
        days.append({"date": str(r["date"])[:10], "margin": int(mb) if mb is not None else None,
                     "short": int(sb) if sb is not None else None,
                     "margin_chg": int(mb - mp) if mb is not None and mp is not None else None,
                     "short_chg": int(sb - sp) if sb is not None and sp is not None else None,
                     "ratio": round(sb / mb * 100, 1) if mb and sb is not None else None,
                     "margin_limit": int(_f(r.get("MarginPurchaseLimit")) or 0) or None})
    out = _sec(res, days)
    if days:
        last = days[-1]
        out.update({"date": last["date"], "days": days[-8:], "latest": last})
        if last["margin_limit"] and last["margin"] is not None:
            out["margin_use_pct"] = round(last["margin"] / last["margin_limit"] * 100, 1)
    return out


def sec_lending(code: str) -> Dict:
    res = fm_get("TaiwanStockSecuritiesLending", code, _day(-14))
    days = []
    for d, rs in sorted(_by_date(res["rows"]).items()):
        vs = [_f(r.get("volume")) for r in rs]
        vs = [v for v in vs if v is not None]            # 12/06 稽核：缺值不當 0；整天都缺就是「—」
        days.append({"date": d, "lots": _lots(sum(vs)) if vs else None, "n": len(rs)})
    out = _sec(res, days)
    if days:
        out.update({"date": days[-1]["date"], "days": days[-5:]})
    return out


def sec_foreign_hold(code: str) -> Dict:
    res = fm_get("TaiwanStockShareholding", code, _day(-40))
    days = []
    for r in sorted(res["rows"], key=lambda x: x.get("date", "")):
        ratio = _f(r.get("ForeignInvestmentSharesRatio"))
        if ratio is not None:
            days.append({"date": str(r["date"])[:10], "ratio": round(ratio, 2),
                         "limit": _f(r.get("ForeignInvestmentUpperLimitRatio"))})
    out = _sec(res, days)
    if days:
        out.update({"date": days[-1]["date"], "latest": days[-1], "days": days[-20:]})
        if len(days) >= 6:
            out["chg5"] = round(days[-1]["ratio"] - days[-6]["ratio"], 2)
        if len(days) >= 2:
            out["chg_all"] = round(days[-1]["ratio"] - days[0]["ratio"], 2)
    return out


def sec_valuation(code: str) -> Dict:
    """本益比／淨值比／殖利率 與 近一年相對位置。"""
    res = fm_get("TaiwanStockPER", code, _day(-400))
    # 12/06 稽核：不能只留 PER 有值的列（虧損期 PER 空白時會把同日的淨值比、殖利率一起丟掉、最新日也會錯）
    rows = [r for r in res["rows"] if any(_f(r.get(k)) is not None for k in ("PER", "PBR", "dividend_yield"))]
    out = _sec(res, rows)
    if not rows:
        return out
    rows.sort(key=lambda x: x["date"])
    last = rows[-1]

    def pct(key):
        vals = sorted(v for v in (_f(r.get(key)) for r in rows) if v is not None and v > 0)
        cur = _f(last.get(key))
        if len(vals) < 30 or not cur or cur <= 0:
            return None
        n = len(vals)
        med = vals[n // 2] if n % 2 else (vals[n // 2 - 1] + vals[n // 2]) / 2     # 標準中位數
        return {"cur": round(cur, 2), "min": round(vals[0], 2), "max": round(vals[-1], 2),
                "median": round(med, 2), "n": n,
                "pctile": round(sum(1 for v in vals if v <= cur) / n * 100)}
    out.update({"date": last["date"], "per": pct("PER"), "pbr": pct("PBR"),
                "yield": _f(last.get("dividend_yield")), "n_days": len(rows)})
    return out


def sec_daytrade(code: str) -> Dict:
    res = fm_get("TaiwanStockDayTrading", code, _day(-14))
    pr = {b["date"]: b for b in price_bars(code, 14)[0]}
    days = []
    for r in sorted(res["rows"], key=lambda x: x.get("date", "")):
        v = _f(r.get("Volume"))
        d = str(r["date"])[:10]
        if not v or v <= 0 or d not in pr:
            continue
        tot = pr[d].get("shares") or pr[d]["volume"] * 1000     # 12/06 稽核：用原始股數當分母（先截成張數會失真）
        days.append({"date": d, "lots": _lots(v), "ratio": round(v / tot * 100, 1) if tot else None})
    out = _sec(res, days)
    if days:
        out.update({"date": days[-1]["date"], "days": days[-5:]})
    return out


def sec_revenue(code: str) -> Dict:
    res = fm_get("TaiwanStockMonthRevenue", code, _day(-820))
    by = {}
    for r in res["rows"]:
        y, m, rev = r.get("revenue_year"), r.get("revenue_month"), _f(r.get("revenue"))
        if y and m and rev is not None:
            by[(int(y), int(m))] = rev
    months = []
    for (y, m) in sorted(by):
        cur = by[(y, m)]
        ly = by.get((y - 1, m))
        pm = by.get((y, m - 1) if m > 1 else (y - 1, 12))
        months.append({"ym": f"{y}-{m:02d}", "revenue": cur,
                       "yoy": round((cur / ly - 1) * 100, 1) if ly and ly > 0 else None,      # 12/28：基期零或負數時百分比沒有意義（正負號還會相反）
                       "mom": round((cur / pm - 1) * 100, 1) if pm and pm > 0 else None})
    out = _sec(res, months)
    if months:
        ly_, lm = months[-1]["ym"].split("-")
        yy, mm = int(ly_), int(lm)
        # 12/06 稽核：累計年增要兩年 1 月～當月都齊全才算（缺月相除會算出假的衰退）
        full = all((yy, k) in by and (yy - 1, k) in by for k in range(1, mm + 1))
        ytd = sum(by[(yy, k)] for k in range(1, mm + 1)) if full else None
        ytd_ly = sum(by[(yy - 1, k)] for k in range(1, mm + 1)) if full else None
        out.update({"latest": months[-1], "months": months[-13:],
                    "ytd_yoy": round((ytd / ytd_ly - 1) * 100, 1) if ytd and ytd_ly else None})
        # 近三月平均年增：必須是連續三個月且都有年增
        def _prev_ym(y, m):
            return (y, m - 1) if m > 1 else (y - 1, 12)
        k3, ok3 = [(yy, mm)], True
        for _ in range(2):
            k3.append(_prev_ym(*k3[-1]))
        mp = {mo["ym"]: mo for mo in months}
        yo = [mp.get(f"{y}-{m:02d}", {}).get("yoy") for (y, m) in k3]
        out["yoy_3m_avg"] = round(sum(yo) / 3, 1) if all(v is not None for v in yo) else None
    return out


def sec_income(code: str) -> Dict:
    res = fm_get("TaiwanStockFinancialStatements", code, _day(-_FIN_DAYS))
    q = {}
    for r in res["rows"]:
        v = _f(r.get("value"))
        if v is not None and _is_qend(r.get("date")):
            q.setdefault(str(r["date"])[:10], {})[r.get("type")] = v
    rows = []
    dates = sorted(q)
    bank = False
    for d in dates:
        x = q[d]
        rev, kind = _revenue(x)
        ni = _net_income(x)
        if rev is None and x.get("EPS") is None and ni is None:
            continue                       # 這一季真的沒有可用數字才略過（不再因為缺 Revenue 就整季丟掉）
        bank = bank or kind == "bank_net" or (x.get("NetInterestIncome") is not None and x.get("GrossProfit") is None)
        pos = rev is not None and rev > 0  # 比率只在分母為正時計算
        rows.append({"date": d, "revenue": rev, "gross": x.get("GrossProfit"),
                     "op": x.get("OperatingIncome"), "net": ni, "eps": x.get("EPS"),
                     "gm": round(x["GrossProfit"] / rev * 100, 1) if pos and x.get("GrossProfit") is not None else None,
                     "om": round(x["OperatingIncome"] / rev * 100, 1) if pos and x.get("OperatingIncome") is not None else None,
                     "nm": round(ni / rev * 100, 1) if pos and ni is not None else None})
    for i, r in enumerate(rows):
        ly = next((p for p in rows[:i] if p["date"][5:] == r["date"][5:] and int(r["date"][:4]) - int(p["date"][:4]) == 1), None)
        r["rev_yoy"] = (round((r["revenue"] / ly["revenue"] - 1) * 100, 1)
                        if ly and ly["revenue"] is not None and ly["revenue"] > 0 and r["revenue"] is not None else None)
        r["eps_yoy"] = round((r["eps"] / ly["eps"] - 1) * 100, 1) if ly and ly["eps"] and r["eps"] is not None and ly["eps"] > 0 else None
    out = _sec(res, rows)
    if bank:
        out["revenue_label"] = "淨收益"    # 銀行業：利息淨收益＋利息以外淨收益（與 FinMind 金控 Revenue 定義相同）
    if rows:
        last4 = rows[-4:]
        eps4 = [r["eps"] for r in last4 if r["eps"] is not None]
        # 近四季 EPS 必須是「連續四個季末」（缺一季就不加總，不拿更早的季度補）
        qi = [_qidx(r["date"]) for r in last4]
        consecutive = len(qi) == 4 and None not in qi and all(qi[k + 1] - qi[k] == 1 for k in range(3))
        out.update({"date": rows[-1]["date"], "quarters": rows[-8:], "latest": rows[-1],
                    "eps_ttm": round(sum(eps4), 2) if len(eps4) == 4 and consecutive else None})
    return out


def _qidx(d: str) -> int:
    """季末日期 → 連續季序號（2026-09-30 → 2026*4+2）；不是季末日期回 None，讓連續性檢查失敗。"""
    try:
        md = d[5:10]
        if md not in ("03-31", "06-30", "09-30", "12-31"):
            return None                               # 非季末日期：連續性檢查一定失敗
        return int(d[:4]) * 4 + (int(d[5:7]) - 1) // 3
    except Exception:
        return None


def _revenue(x: Dict[str, float]):
    """回傳 (營收, 種類)。一般公司用 Revenue；銀行業（如 2849 安泰銀、2834 臺企銀、2801 彰銀）
    FinMind 不給 Revenue，只給 NetInterestIncome／NetNonInterestIncome。2026-12-02 實測金控 2891／5880
    的 Revenue 與這兩項相加完全相等，因此兩項都有時才相加當「淨收益」；缺任何一項就維持 None，不猜。"""
    rev = x.get("Revenue")
    if rev is not None:
        return rev, "revenue"              # 官方申報的 0 也照實呈現（比率類只在 >0 時才算）
    a, b = x.get("NetInterestIncome"), x.get("NetNonInterestIncome")
    if a is not None and b is not None:
        return a + b, "bank_net"
    return None, None


def _pick(d: Dict[str, float], *names, contains: str = "") -> Optional[float]:
    for n in names:
        if d.get(n) is not None:
            return d[n]
    if contains:
        for k, v in d.items():
            if contains in k and not k.endswith("_per"):
                return v
    return None


def sec_balance(code: str) -> Dict:
    res = fm_get("TaiwanStockBalanceSheet", code, _day(-_FIN_DAYS))
    q = {}
    for r in res["rows"]:
        v = _f(r.get("value"))
        if v is not None and _is_qend(r.get("date")):
            q.setdefault(str(r["date"])[:10], {})[r.get("type")] = v
    rows = []
    for d in sorted(q):
        x = q[d]
        ta, tl = _pick(x, "TotalAssets"), _pick(x, "Liabilities", "TotalLiabilities")
        ca, cl = _pick(x, "CurrentAssets"), _pick(x, "CurrentLiabilities")
        if tl is None and cl is not None and x.get("NoncurrentLiabilities") is not None:
            tl = cl + x["NoncurrentLiabilities"]
        eq, inv = _pick(x, "Equity", "TotalEquity"), _pick(x, "Inventories")
        if eq is None and ta and tl is not None:
            eq = ta - tl
        cash = _pick(x, "CashAndCashEquivalents")
        if not ta:
            continue
        rows.append({"date": d, "assets": ta, "liabilities": tl, "equity": eq, "cash": cash,
                     "debt_ratio": round(tl / ta * 100, 1) if tl is not None else None,
                     "current_ratio": round(ca / cl * 100, 1) if ca is not None and cl and cl > 0 else None,
                     # 速動比＝(流動資產−存貨)÷流動負債；缺存貨科目就不算（不把缺值當 0）
                     "quick_ratio": round((ca - inv) / cl * 100, 1) if ca is not None and inv is not None and cl and cl > 0 else None})
    out = _sec(res, rows)
    if rows:
        out.update({"date": rows[-1]["date"], "latest": rows[-1], "quarters": rows[-5:]})
    return out


def _is_qend(d) -> bool:
    """是否為確切季末日期（03-31／06-30／09-30／12-31）。財報分組只收這四天，避免 03-30、06-15 之類的異常日期被當成一季（Codex 第 6 輪 M1）。"""
    s = str(d or "")
    if s != s.strip():                     # 前後空白不收：分組直接取原字串前 10 碼，驗證與分組必須是同一個字串（Codex 第 8 輪 #2）
        return False
    m = re.search(r"([+-])(\d{2}):?(\d{2})$", s[10:])
    if m and (int(m.group(3)) > 59 or int(m.group(2)) * 60 + int(m.group(3)) > 14 * 60):   # 時區偏移超界（fromisoformat 會自動進位，這裡先擋）
        return False
    return _valid_raw_date(s) and s[:4] != "0000" and s[5:10] in ("03-31", "06-30", "09-30", "12-31")   # 整串日期先驗證（Codex 第 7 輪 #7）


def _prev_q_same_year(prev_date: str, date: str) -> bool:
    """prev_date 是否為 date 同年度「緊鄰的前一季」季末（03→06→09→12）。"""
    try:
        return prev_date[:4] == date[:4] and int(date[5:7]) - int(prev_date[5:7]) == 3
    except (TypeError, ValueError):
        return False


def sec_cashflow(code: str) -> Dict:
    """FinMind 現金流量表是「當年度累計」（Q2 = 上半年、Q4 = 全年），要把同年度前一季相減才是單季。
    2026-10-12 以台積電實測：2025Q2 營業現金流 1.12 兆、Q3 1.55 兆、Q4 2.27 兆、2026Q1 又從 0.70 兆重新累計。"""
    res = fm_get("TaiwanStockCashFlowsStatement", code, _day(-_FIN_DAYS))
    q = {}
    for r in res["rows"]:
        v = _f(r.get("value"))
        if v is not None and _is_qend(r.get("date")):
            q.setdefault(str(r["date"])[:10], {})[r.get("type")] = v
    cum = []
    for d in sorted(q):
        x = q[d]
        ocf = _pick(x, "CashFlowsFromOperatingActivities", "NetCashInflowFromOperatingActivities", contains="OperatingActivities")
        row = {"date": d, "ocf": ocf,
               "icf": _pick(x, "CashProvidedByInvestingActivities", contains="InvestingActivities"),
               "fin": _pick(x, "CashFlowsProvidedFromFinancingActivities", "CashFlowsFromFinancingActivities", contains="FinancingActivities"),
               "capex": _pick(x, "PropertyAndPlantAndEquipment", "AcquisitionOfPropertyPlantAndEquipment", contains="AcquisitionOfPropertyPlantAndEquipment")}
        if not _is_qend(d) or all(row[k] is None for k in ("ocf", "icf", "fin", "capex")):
            continue                       # 只收季末；四個科目全缺才略過（單一科目缺值不連帶丟掉其他科目，Codex 第 5 輪）
        cum.append(row)
    rows = []
    for i, c in enumerate(cum):
        prev = cum[i - 1] if i and _prev_q_same_year(cum[i - 1]["date"], c["date"]) else None
        if c["date"][5:7] != "03" and not prev:
            continue                       # 缺「同年度緊鄰的前一季」，無法還原單季，寧可不顯示（12/06 稽核：Q1→Q3 不能相減）
        def one(k):
            if c.get(k) is None:
                return None
            if prev is None:               # 第一季：累計值就是單季
                return c[k]
            if prev.get(k) is None:        # 前一季缺這個科目 → 不能當 0
                return None
            return c[k] - prev[k]
        ocf, capex = one("ocf"), one("capex")
        rows.append({"date": c["date"], "ocf": ocf, "icf": one("icf"), "fin": one("fin"), "capex": capex,
                     "fcf": (ocf - _capex_q(c, prev)) if capex is not None and ocf is not None else None,
                     "ocf_ytd": c["ocf"]})
    out = _sec(res, rows)
    if rows:
        out.update({"date": rows[-1]["date"], "latest": rows[-1], "quarters": rows[-5:]})
    return out


def _capex_q(c: Dict, prev: Optional[Dict]) -> float:
    """單季資本支出（流出為正）＝累計流出相減。累計數往下修時單季可以是負的（等於收回），不可取絕對值變成又花一次。"""
    return abs(c["capex"]) - (abs(prev["capex"]) if prev else 0.0)


def _dividend_summary(rows: List[Dict]) -> Dict:
    """從逐筆配息（可能一年多次：季配／半年配）彙整出股利政策摘要。
    全部直接由 FinMind 原始金額加總，不跨期推估、不編造：
      - 依『所屬年度』把現金／股票股利各自加總（季配公司一年多列要合併成全年）。
      - consecutive_cash：由最近年度往前，連續『該年度有配現金股利』的年數。
      - avg_cash_recent：近 avg_years 個『有配現金股利』年度的每年平均現金股利。"""
    by_year: Dict[str, Dict[str, float]] = {}
    for r in rows:
        # ★ 2026-12-03（會計稽核 P1-6）：FinMind 的 year 是民國年（「114年」「114年第2季」「112」），
        # 原本只認 4 位數西元 → 摘要永遠空白。3 位數視為民國年＋1911。
        m = re.match(r"\s*(\d{3,4})", str(r.get("period", "")))
        if not m:
            continue
        yv = int(m.group(1))
        ykey = str(yv + 1911 if yv < 1000 else yv)
        # 12/16 系統審查：缺值原本當 0 加總 → 全年缺值時摘要寫「最近年度未配發現金股利」。改為有實值才加；全年都缺留 None
        agg = by_year.setdefault(ykey, {"cash": None, "stock": None})
        for k in ("cash", "stock"):
            v = _f(r.get(k))
            if v is not None:
                agg[k] = (agg[k] or 0.0) + v
    if not by_year:
        return {}
    years = sorted(by_year)                       # 由舊到新
    latest = years[-1]
    consec = 0
    prev_y = None
    for y in reversed(years):                     # 從最近年度往前數連續配現金的年數（年度必須相鄰，中間缺年就停）
        if prev_y is not None and int(y) != prev_y - 1:
            break
        if (by_year[y]["cash"] or 0) > 0:
            consec += 1
            prev_y = int(y)
        else:
            break
    paid = [y for y in years if (by_year[y]["cash"] or 0) > 0]
    # 12/28：今年還沒配完（季配只公布了一兩季）不放進平均，不然會把平均拉低
    from freshness import now_tpe
    recent = [y for y in paid if int(y) < now_tpe().year][-5:] or paid[-1:]
    avg_cash = round(sum(by_year[y]["cash"] for y in recent) / len(recent), 2) if recent else None
    return {
        "latest_year": latest,
        "latest_cash": round(by_year[latest]["cash"], 2) if by_year[latest]["cash"] is not None else None,
        "latest_stock": round(by_year[latest]["stock"], 2) if by_year[latest]["stock"] is not None else None,
        "consecutive_cash": consec,
        "consecutive_floor": bool(consec) and consec >= len(years),      # 從頭到尾每年都有配：更早的沒查，只能說「至少」
        "latest_open": (int(latest) + 1, 9) > (now_tpe().year, now_tpe().month),   # 隔年 9 月前，那一年可能還沒配完
        "avg_cash_recent": avg_cash,
        "avg_years": len(recent),
        "years_window": len(years),
    }


def _dividend_years(rows: List[Dict], today: Optional[str] = None) -> List[Dict]:
    """依盈餘所屬年度加總（新到舊）：[{year, cash, stock, n, done}]。最舊那年可能只抓到一部分，不列；
    done＝那一年應該已經配完（隔年 9 月起；季配、半年配的最後一次多在隔年 8 月前公告），沒配完的不能拿來算配發率。"""
    from freshness import now_tpe
    today = today or now_tpe().strftime("%Y-%m-%d")
    by: Dict[int, Dict] = {}
    for r in rows:
        m = re.match(r"\s*(\d{3,4})", str(r.get("period", "")))
        if not m:
            continue
        y = int(m.group(1))
        g = by.setdefault(y + 1911 if y < 1000 else y, {"cash": None, "stock": None, "n": 0})
        g["n"] += 1
        for k in ("cash", "stock"):
            if _f(r.get(k)) is not None:
                g[k] = round((g[k] or 0.0) + _f(r[k]), 4)
    return [{"year": y, **by[y], "done": today >= f"{y + 1}-09-01"} for y in sorted(by, reverse=True)][:-1]


def sec_dividend(code: str) -> Dict:
    res = fm_get("TaiwanStockDividend", code, _day(-365 * 8))
    rows = []
    for r in sorted(res["rows"], key=lambda x: x.get("date", "")):
        def _sum2(a, b):                 # 12/06 稽核：兩個組成都缺 → None（不是 0）
            va, vb = _f(r.get(a)), _f(r.get(b))
            return None if va is None and vb is None else (va or 0) + (vb or 0)
        cash = _sum2("CashEarningsDistribution", "CashStatutorySurplus")
        stock = _sum2("StockEarningsDistribution", "StockStatutorySurplus")
        rows.append({"period": str(r.get("year", "")), "date": str(r.get("date", ""))[:10],
                     "cash": round(cash, 4) if cash is not None else None,
                     "stock": round(stock, 4) if stock is not None else None, "ex_cash": str(r.get("CashExDividendTradingDate") or "")[:10] or None,
                     "ex_stock": str(r.get("StockExDividendTradingDate") or "")[:10] or None,
                     "pay": str(r.get("CashDividendPaymentDate") or "")[:10] or None})
    out = _sec(res, rows)
    if rows:
        out.update({"records": rows[-8:], "summary": _dividend_summary(rows), "years": _dividend_years(rows)})
    return out


NEWS_LOOKBACK_DAYS = 7


def _utc_to_tpe(ts: str) -> str:
    """FinMind 新聞時間是 UTC（2026-12-02 第三方審查：〈台股盤後〉被標成 06:24，實際是台北 14:24）。
    轉成台北時間 'YYYY-MM-DD HH:MM'；只有日期或格式不符就原樣（截到 16 字）回傳，不猜。"""
    try:
        if len(ts) >= 16 and ts[10] == " ":
            dt = datetime.strptime(ts[:16], "%Y-%m-%d %H:%M") + timedelta(hours=8)
            return dt.strftime("%Y-%m-%d %H:%M")
    except Exception:
        pass
    return ts[:16]


def recent_news(code: str, limit: int = 12, lookback: int = NEWS_LOOKBACK_DAYS) -> Dict:
    """研究頁查詢（額度保留給選股掃描）。實作見 _recent_news_impl。"""
    return research_call(_recent_news_impl, code, limit, lookback)


# ★ 2026-12-03 第一眼審查 #4：個股「新聞」混入 CMoney 股市爆料同學會等論壇貼文（例：「音量🔊趕快來幫台股應援一下」）。
# 只擋論壇／社群討論，不擋 CMoney 等網站的正式文章。
_FORUM_TITLE_MARKS = ("股市爆料同學會", "爆料同學會")
_FORUM_LINK_MARKS = ("/forum/", "cmoney.tw/forum", "ptt.cc/bbs", "dcard.tw/f/", "/club/", "/discussion/")


def _is_forum_post(title, source=None, link=None) -> bool:
    t = str(title or "")
    l = str(link or "").lower()
    return any(m in t for m in _FORUM_TITLE_MARKS) or any(m in l for m in _FORUM_LINK_MARKS)


def _recent_news_impl(code: str, limit: int = 12, lookback: int = NEWS_LOOKBACK_DAYS) -> Dict:
    """個股近期新聞。★ 2026-12-02 根因修正：FinMind TaiwanStockNews 一次只回「start_date 那一天」的新聞，
    原本 start=7 天前 → 實際只拿到「7 天前那一天」：熱門股看起來有新聞但其實是一週前的舊聞，
    冷門股那天剛好沒新聞就整塊空白（使用者回報「冷門股資料比熱門股少很多」的原因之一）。
    改為從今天往回逐日查，湊滿 limit 則或查完 lookback 天為止；過去的日子新聞不會再變，快取較久省額度。
    ok＝至少有一天查成功（此時 items 為空代表「這段期間真的沒有新聞」，不是取不到）。"""
    code = _clean_code(code)
    items, seen = [], set()
    oks, fails, stale, err, checked = 0, 0, False, None, 0
    for off in range(0, max(1, int(lookback))):            # lookback＝含今天共幾個日期（7＝今天＋往前 6 天）
        if (off >= 2 and budget_left() < RESEARCH_RESERVE) or (off >= 1 and budget_left() < 60):
            break                          # 額度保護：本小時剩不多時只看今天（昨天），留給選股掃描與財報、籌碼
        ttl = 900 if off == 0 else (3 * 3600 if off == 1 else 24 * 3600)
        res = fm_get("TaiwanStockNews", code, _day(-off), ttl=ttl)
        checked += 1
        if res.get("ok"):
            oks += 1
            stale = stale or bool(res.get("stale"))
        else:
            fails += 1
            err = res.get("error")
        qd = _day(-off)
        for r in sorted(res["rows"], key=lambda x: str(x.get("date", "")), reverse=True):
            t = str(r.get("title") or "").strip()
            if not t or t in seen or str(r.get("date", ""))[:10] != qd:     # 只收查詢那一天的新聞
                continue
            if _is_forum_post(t, r.get("source"), r.get("link")):          # 論壇貼文不是新聞（第一眼審查 #4）
                continue
            seen.add(t)
            items.append({"date": _utc_to_tpe(str(r.get("date", ""))), "title": t[:120],
                          "source": str(r.get("source") or "")[:20], "link": _safe_url(r.get("link"))})
        if len(items) >= limit:
            break
    want = max(1, int(lookback))
    complete = fails == 0 and not stale and (checked == want or len(items) >= limit)
    # complete＝目標期間每一天都查成功（或已湊滿筆數）。只有 complete 且沒有新聞時，前端才說「沒有相關新聞」；
    # 有失敗、沿用舊快取或因額度提早停止時，標 partial，前端說「部分日期暫時查不到」。（Codex 2026-12-02 審查）
    return {"ok": oks > 0, "stale": stale, "error": None if oks else err, "items": items[:limit],
            "days_checked": checked, "days_ok": oks, "lookback": lookback,
            "partial": not complete, "complete": complete}


def sec_news(code: str) -> Dict:
    return recent_news(code)


def industry_of(code: str) -> Optional[str]:
    """產業別（FinMind TaiwanStockInfo.industry_category，例如「金融保險」「建材營造」）。取不到回傳 None。"""
    try:
        res = fm_get("TaiwanStockInfo", _clean_code(code))
        for r in res["rows"]:
            if str(r.get("stock_id")) == _clean_code(code) and r.get("industry_category"):
                return str(r["industry_category"])
    except Exception:
        pass
    return None


def _qlabel(d: str) -> str:
    return f"{d[:4]}/Q{(int(d[5:7]) - 1) // 3 + 1}"


def _shift_q(d: str, n: int) -> str:
    """日期往前（n<0）推 |n| 季，回傳 YYYY-MM（用來確認四個季度是連續的）。"""
    y, m = int(d[:4]), int(d[5:7])
    t = y * 12 + (m - 1) + n * 3
    return f"{t // 12:04d}-{t % 12 + 1:02d}-00"


def _net_income(x: Dict) -> Optional[float]:
    """本期淨利（稅後，含停業單位）。只有「繼續營業單位損益」時，只在沒有停業單位科目的情況下才可等同本期淨利。"""
    v = _pick(x, "IncomeAfterTaxes", "IncomeAfterTax")
    if v is not None:
        return v
    if any("discontinued" in str(k).lower() for k in x):
        return None
    return x.get("IncomeFromContinuingOperations")


def _yoy_pct(cur, prev) -> Optional[float]:
    """同比增長率（相對變化 %）。去年同期為 0 或負數時沒有意義，回傳 None，不硬算。"""
    if cur is None or prev is None or prev <= 0:
        return None
    return round((cur / prev - 1) * 100, 2)


def sec_indicators(code: str) -> Dict:
    """財務指標（單季）。全部由 FinMind 三大報表原始科目直接計算，每個數字都能對回財報：
      每股盈餘 EPS             ＝ 損益表 EPS（單季）
      自由現金流               ＝ 營業活動現金流 − 購置不動產廠房及設備（現金流量表為年度累計，已相減還原單季）
      流動比率                 ＝ 流動資產 ÷ 流動負債
      股東權益比率             ＝ 權益總額 ÷ 資產總額
      股東權益報酬率 ROE（單季） ＝ 歸屬母公司淨利 ÷ 歸屬母公司權益（期末）；缺母公司科目時改用稅後淨利 ÷ 權益總額
      總資產收益率 ROA（單季） ＝ 稅後淨利 ÷ 資產總額（期末）
      毛利率／營業利益率／淨利率 ＝ 毛利／營業利益／稅後淨利 ÷ 營業收入
    科目缺漏的季度該指標留空，不推估。同比＝與去年同季相比。"""
    inc_r = fm_get("TaiwanStockFinancialStatements", code, _day(-_FIN_DAYS))
    bs_r = fm_get("TaiwanStockBalanceSheet", code, _day(-_FIN_DAYS))
    cf_r = fm_get("TaiwanStockCashFlowsStatement", code, _day(-_FIN_DAYS))

    def pivot(res):
        q: Dict[str, Dict[str, float]] = {}
        for r in res["rows"]:
            v = _f(r.get("value"))
            if v is not None and _is_qend(r.get("date")):
                q.setdefault(str(r["date"])[:10], {})[r.get("type")] = v
        return q
    inc, bs, cf = pivot(inc_r), pivot(bs_r), pivot(cf_r)
    # ★ 資料口徑（2026-11-29 以實際 API 回應查證，勿「修正」）：FinMind 的 TaiwanStockFinancialStatements（損益表）
    # 每季是「單季值」，TaiwanStockCashFlowsStatement（現金流量表）是「當年度累計值」。
    # 證據：2330 2024 年損益表 Revenue 5,926／6,735／7,597／8,685 億、EPS 8.70／9.56／12.55／14.45（四季加總 45.26
    # ＝全年 EPS）；2881 Q4 EPS 2.16 < Q3 2.64（累計值不可能遞減），四季加總 10.77＝全年；2317 加總 11.01＝全年。
    # 現金流量表營業現金流 4,363→8,140→12,060→18,262 億（累計）。所以只有現金流量表需要反累計（下方 fcf／ocf），
    # 損益表欄位與 eps_ttm（四個單季相加）、fund_score 的「近四季單季 ROE 相加」都是正確的，不需再反累計。
    # （fundamentals._derive_single_quarter 處理的是 TWSE 季報來源，那個來源才是累計值，與這裡無關。）

    def cfv(x):
        return (_pick(x, "CashFlowsFromOperatingActivities", "NetCashInflowFromOperatingActivities", contains="OperatingActivities"),
                _pick(x, "PropertyAndPlantAndEquipment", "AcquisitionOfPropertyPlantAndEquipment", contains="AcquisitionOfPropertyPlantAndEquipment"))
    fcf: Dict[str, float] = {}
    ocfq: Dict[str, float] = {}
    cds = sorted(cf)
    for i, d in enumerate(cds):
        ocf, capex = cfv(cf[d])
        pd_ = None if d[5:7] == "03" else (cds[i - 1] if i and _prev_q_same_year(cds[i - 1], d) else None)
        if d[5:7] != "03" and pd_ is None:
            continue                       # 缺同年度前一季，無法還原單季，寧可留空
        po, pc = (0.0, 0.0) if pd_ is None else cfv(cf[pd_])
        if ocf is not None and po is not None:
            ocfq[d] = ocf - po
        if ocf is None or capex is None or po is None or pc is None:
            continue
        fcf[d] = (ocf - po) - (abs(capex) - abs(pc))
    vals: Dict[str, Dict[str, float]] = {}
    for d in sorted(set(inc) | set(bs) | set(fcf) | set(ocfq)):
        i_, b_ = inc.get(d, {}), bs.get(d, {})
        v: Dict[str, float] = {}
        rev_raw = _revenue(i_)[0]
        rev = rev_raw if rev_raw is not None and rev_raw > 0 else None     # 比率分母需為正（原值另存，不因 ≤0 消失）
        net = _net_income(i_)                         # 金融保險業用 IncomeAfterTax
        if i_.get("EPS") is not None:
            v["eps"] = i_["EPS"]
        if rev:
            if i_.get("GrossProfit") is not None:
                v["gross"] = i_["GrossProfit"] / rev * 100
            if i_.get("OperatingIncome") is not None:
                v["op"] = i_["OperatingIncome"] / rev * 100
            if net is not None:
                v["net"] = net / rev * 100
        ta, eq, peq = b_.get("TotalAssets"), b_.get("Equity"), b_.get("EquityAttributableToOwnersOfParent")
        if peq is None and eq is not None and b_.get("NoncontrollingInterests") is not None:
            peq = eq - b_["NoncontrollingInterests"]       # 母公司權益＝權益總額 − 非控制權益
        pni = i_.get("EquityAttributableToOwnersOfParent")
        if (peq if pni is not None and peq else eq) is not None and (peq if pni is not None and peq else eq) <= 0:
            v["_neg_eq"] = 1
        if pni is not None and peq:
            v["roe"] = pni / peq * 100
        elif net is not None and eq:
            v["roe"] = net / eq * 100
        if net is not None and ta:
            v["roa"] = net / ta * 100
        if b_.get("CurrentAssets") is not None and (b_.get("CurrentLiabilities") or 0) > 0:
            v["current_ratio"] = b_["CurrentAssets"] / b_["CurrentLiabilities"] * 100
        # 杜邦（同一合併口徑）：合併淨利÷權益總額 ＝ 淨利率 × 資產週轉 × 權益乘數（期末資產、期末權益）
        # 三項各自只看自己需要的欄位（某項缺值不連帶讓其他項消失）；前端逐季核對三項都有才顯示拆解
        if rev_raw is not None and rev_raw >= 0 and ta and ta > 0:
            v["asset_turn"] = rev_raw / ta          # 營收 0 時週轉率就是 0（不是缺值）
        if ta and ta > 0 and eq and eq > 0:
            v["em"] = ta / eq
        if net is not None and eq and eq > 0:
            v["roe_cons"] = net / eq * 100
        if eq is not None and ta:
            v["equity_ratio"] = eq / ta * 100
        if d in fcf:
            v["fcf"] = fcf[d]
        if rev_raw is not None:
            v["revenue"] = rev_raw
        if rev:
            if i_.get("GrossProfit") is not None and i_.get("OperatingIncome") is not None:
                v["opex_ratio"] = (i_["GrossProfit"] - i_["OperatingIncome"]) / rev * 100
        if i_.get("OperatingIncome") is not None:
            v["op_income"] = i_["OperatingIncome"]
        if net is not None:
            v["net_income"] = net
        if b_.get("Liabilities") is not None and ta:
            v["debt_ratio"] = b_["Liabilities"] / ta * 100
        if d in ocfq:
            v["ocf"] = ocfq[d]
            if net is not None and net > 0:
                v["ocf_ni"] = ocfq[d] / net * 100
        vals[d] = v
    # 近四季合計 EPS（滾動），湊滿連續四個季度才算
    ds_all = sorted(inc)
    for i, d in enumerate(ds_all):
        win = ds_all[i - 3:i + 1] if i >= 3 else []
        if len(win) == 4 and all(inc[x].get("EPS") is not None for x in win) and win[0] >= _shift_q(d, -3):
            vals.setdefault(d, {})["eps_ttm"] = sum(inc[x]["EPS"] for x in win)
    spec = [("eps", "每股盈餘", "元"), ("eps_ttm", "近四季EPS", "元"), ("revenue", "營業收入", "億"),
            ("net_income", "稅後淨利", "億"), ("op_income", "營業利益", "億"),
            ("gross", "毛利率", "%"), ("op", "營業利益率", "%"), ("net", "淨利率", "%"), ("opex_ratio", "營業費用率", "%"),
            ("roe", "股東權益報酬率（單季）", "%"), ("roa", "資產報酬率（單季）", "%"),
            ("ocf", "營業現金流", "億"), ("fcf", "自由現金流", "億"), ("ocf_ni", "現金流量比", "%"),
            ("current_ratio", "流動比率", "%"), ("equity_ratio", "股東權益比率", "%"), ("debt_ratio", "負債比率", "%"),
            ("roe_cons", "ROE（單季，合併淨利÷權益總額）", "%"), ("asset_turn", "資產週轉率（單季）", "次"), ("em", "權益乘數", "倍")]
    metrics = []
    for key, label, unit in spec:
        rows = []
        for d in sorted(vals):
            if key not in vals[d]:
                continue
            ly = f"{int(d[:4]) - 1}{d[4:]}"
            cur, prev = vals[d][key], vals.get(ly, {}).get(key)
            val = cur / 1e8 if unit == "億" else cur
            rows.append({"period": _qlabel(d), "date": d, "value": round(val, 4 if unit in ("次", "倍") else 2),
                         "yoy": _yoy_pct(cur, prev),
                         "yoy_pp": round(cur - prev, 2) if prev is not None and unit == "%" else None})
            if key == "roe" and vals[d].get("_neg_eq"):      # 12/28：淨值為負時虧損會算出正的報酬率。數值保留（評分讀它，改了要核准），畫面不顯示
                rows[-1]["neg_equity"] = True
        if rows:
            metrics.append({"key": key, "label": label, "unit": unit, "rows": rows[-12:]})
    ok = bool(metrics)
    return {"ok": ok, "stale": bool(inc_r.get("stale") or bs_r.get("stale") or cf_r.get("stale")),
            "error": None if ok else (inc_r.get("error") or bs_r.get("error") or "無資料"),
            "date": max(vals) if vals else None, "metrics": metrics, "industry": industry_of(code)}


SECTIONS = {"chips": sec_chips, "margin": sec_margin, "lending": sec_lending, "foreign_hold": sec_foreign_hold,
            "valuation": sec_valuation, "daytrade": sec_daytrade, "revenue": sec_revenue, "income": sec_income,
            "balance": sec_balance, "cashflow": sec_cashflow, "dividend": sec_dividend, "news": sec_news}


def _q_zh(d) -> str:
    """財報截止日 → 「2026 年第 3 季」；不是季底月份就照原字（不猜季別）。"""
    s = str(d or "")
    q = {"03": 1, "06": 2, "09": 3, "12": 4}.get(s[5:7])
    return f"{s[:4]} 年第 {q} 季" if q else f"{s[:7]} "


def insights(p: Dict) -> List[Dict]:
    """把數字翻成白話（只描述，不下買賣建議）。level: good/warn/info。"""
    out = []

    def add(level, text):
        out.append({"level": level, "text": text})
    # ★ 2026-12-03 STRAT-1203-FINGROWTH 顯示：金融保險業營收含投資損益、負債以存款／保單為主、現金流含存放款進出，
    # 一般公司的好壞門檻不適用——改成中性描述（info），不列為多方理由或警示。
    # 會員版沒有 FinMind 產業別，改看官方財報的業別（12/27：之前一律當成一般公司，金融股營收下滑被列成警示）
    _fin = any(k in str(((p.get("indicators") or {}).get("industry")) or "") for k in ("金融", "保險")) \
        or (p.get("income") or {}).get("kind") in ("basi", "fh", "ins", "bd") or (p.get("balance") or {}).get("kind") in ("basi", "fh", "ins", "bd")
    c = p.get("chips") or {}
    if c.get("ok"):
        s5, st = c.get("sum5") or {}, c.get("streak") or {}     # 官方補位天數不足時為 None（不湊近 5 日）
        if s5 and s5.get("total"):      # 合計 0 張（相抵或四捨五入）不列為賣超警示（第三方審查）
            add("good" if s5["total"] > 0 else "warn",
                f"三大法人近 5 日合計{'買超' if s5['total'] > 0 else '賣超'} {abs(s5['total']):,} 張"
                f"（外資 {s5['foreign']:+,}、投信 {s5['trust']:+,}、自營 {s5['dealer']:+,}）。")
        if (st.get("foreign") or 0) >= 3:
            add("good", f"外資連續買超 {st['foreign']} 天。")
        elif (st.get("foreign") or 0) <= -3:
            add("warn", f"外資連續賣超 {-st['foreign']} 天。")
        if (st.get("trust") or 0) >= 3:
            add("good", f"投信連續買超 {st['trust']} 天。")
    m = p.get("margin") or {}
    if m.get("ok"):
        la = m["latest"]
        if la.get("ratio") is not None and la["ratio"] >= 15:
            _w = ("（官方最新一期，" + (m.get("date") or "官方未附日期") + "）") if m.get("fallback") == "official" else ""
            add("warn", f"券資比 {la['ratio']}%{_w}（融券餘額 ÷ 融資餘額），達 15% 以上。")
        if la.get("margin_chg") is not None and m["days"] and len(m["days"]) >= 5 \
                and all(x.get("margin_chg") is not None for x in m["days"][-5:]) \
                and _chips_window_complete([str(x.get("date") or "") for x in m["days"][-5:]]):   # 任一天缺值或日期不連續就不算「近 5 日」
            tot = sum(x["margin_chg"] for x in m["days"][-5:])
            _ch = p.get("chips") or {}
            _same = [str(x.get("date") or "") for x in (_ch.get("days") or [])[-5:]] == [str(x.get("date") or "") for x in m["days"][-5:]]
            if tot > 0 and _same and ((_ch.get("sum5") or {}).get("total") or 0) < 0:   # 法人與融資必須是同一組 5 個交易日才說「同期」（Codex 第 7 輪 #6）
                add("warn", f"融資近 5 日增加 {tot:,} 張，三大法人同期賣超 {abs(_ch['sum5']['total']):,} 張。")
        if m.get("margin_use_pct") and m["margin_use_pct"] >= 60:
            _when = (f"（官方最新一期，{m.get('date')}）" if m.get("date") else "（官方最新一期，官方未附日期）") \
                if m.get("fallback") == "official" else (f"（{m.get('date')}）" if m.get("date") else "")
            add("warn", f"融資使用率 {m['margin_use_pct']}%{_when}（融資餘額 ÷ 融資限額），達 60% 以上。")
    v = p.get("valuation") or {}
    if v.get("ok") and v.get("per") and v["per"].get("pctile") is not None:   # 官方補位只有當期值，沒有近一年位置
        pe = v["per"]
        pos = "偏高" if pe["pctile"] >= 80 else "偏低" if pe["pctile"] <= 20 else "中間區間"
        add("warn" if pe["pctile"] >= 80 else "good" if pe["pctile"] <= 20 else "info",
            f"本益比 {pe['cur']} 倍，落在近一年 {pe['pctile']}% 位置（{pos}；{pe['n']} 天有本益比，{pe['min']}～{pe['max']}）。")
    r = p.get("revenue") or {}
    if r.get("ok") and r.get("latest"):
        lt = r["latest"]
        if lt.get("yoy") is not None:
            add("info" if _fin else "good" if lt["yoy"] > 0 else "warn",
                f"{lt['ym']} 營收年增 {lt['yoy']:+.1f}%" + (f"、月增 {lt['mom']:+.1f}%" if lt.get("mom") is not None else "")
                + (f"；今年累計年增 {r['ytd_yoy']:+.1f}%" if r.get("ytd_yoy") is not None else "")
                + ("（金融保險業營收含投資損益，月份間波動大，僅供參考）" if _fin else "") + "。")
    i = p.get("income") or {}
    if i.get("ok") and i.get("latest"):
        lt = i["latest"]
        bits = [f"{_q_zh(lt['date'])}毛利率 {lt['gm']}%" if lt.get("gm") is not None else "",
                f"營業利益率 {lt['om']}%" if lt.get("om") is not None else "",
                f"EPS {lt['eps']}" if lt.get("eps") is not None else ""]
        if any(bits) or i.get("eps_ttm") is not None:
            add("info", "、".join(b for b in bits if b) + (f"；近四季 EPS 合計 {i['eps_ttm']}" if i.get("eps_ttm") is not None else "") + "。")
        qs = i.get("quarters") or []
        if len(qs) >= 2 and qs[-1].get("gm") is not None and qs[-2].get("gm") is not None:
            d = qs[-1]["gm"] - qs[-2]["gm"]
            if abs(d) >= 1:
                add("good" if d > 0 else "warn", f"毛利率較上一季{'提高' if d > 0 else '下滑'} {abs(d):.1f} 個百分點。")
    b = p.get("balance") or {}
    if b.get("ok") and b["latest"].get("debt_ratio") is not None:
        lt = b["latest"]
        if _fin:
            add("info", f"負債比 {lt['debt_ratio']}%（金融保險業以存款、保單負債營運，負債比天生偏高，不適用一般公司門檻）。")
        else:
            add("warn" if lt["debt_ratio"] >= 60 else "info",
                f"負債比 {lt['debt_ratio']}%" + (f"、流動比 {lt['current_ratio']}%" if lt.get("current_ratio") else "")
                + ("（短期償債能力偏弱）" if lt.get("current_ratio") and lt["current_ratio"] < 100 else "") + "。")
    cf = p.get("cashflow") or {}
    if cf.get("ok") and cf["latest"].get("ocf") is not None and not _fin:   # 金融業營業現金流含存放款進出，正負不代表本業
        add("good" if cf["latest"]["ocf"] > 0 else "warn",
            "最近一季營業現金流為" + ("正" if cf["latest"]["ocf"] > 0 else "負") + "，" +
            ("本業有實際現金流入。" if cf["latest"]["ocf"] > 0 else "本業現金流出，需留意資金壓力。"))
    fh = p.get("foreign_hold") or {}
    if fh.get("ok") and fh.get("chg5") is not None and abs(fh["chg5"]) >= 0.1:
        add("good" if fh["chg5"] > 0 else "warn", f"外資持股比率 {fh['latest']['ratio']}%，近 5 日{'增加' if fh['chg5'] > 0 else '減少'} {abs(fh['chg5'])} 個百分點。")
    dt = p.get("daytrade") or {}
    if dt.get("ok") and dt["days"][-1].get("ratio") is not None and dt["days"][-1]["ratio"] >= 30:
        add("warn", f"當沖比率 {dt['days'][-1]['ratio']}%，短線投機氣氛濃，隔日波動容易放大。")
    dv = p.get("dividend") or {}
    s = dv.get("summary") or {}
    if dv.get("ok") and s:
        lc, ls = s.get("latest_cash"), s.get("latest_stock")
        if (lc or 0) > 0 or (ls or 0) > 0:
            parts = ([f"現金股利 {lc} 元"] if lc is not None else ["現金股利 —"]) + ([f"股票股利 {ls} 元"] if (ls or 0) > 0 else [])
            add("info", f"最近配發年度 {s.get('latest_year')}：" + ("目前已公布" if s.get("latest_open") else "") + "、".join(parts) + "。")
        cc = s.get("consecutive_cash") or 0
        avg_txt = (f"，近 {s.get('avg_years')} 年平均每年約 {s.get('avg_cash_recent')} 元"
                   if s.get("avg_cash_recent") is not None else "")
        if s.get("consecutive_floor"):
            cc_txt = f"至少連續 {cc} 年配發現金股利（只查近 8 年）"
        else:
            cc_txt = f"連續 {cc} 年配發現金股利"
        if cc >= 5:
            add("good", f"{cc_txt}，{avg_txt.lstrip("，")}。")
        elif cc >= 1:
            add("info", f"{cc_txt}{avg_txt}。")
        elif (ls or 0) > 0:
            add("info", "最近配發年度以股票股利為主、未配現金股利。")
        else:
            add("warn", "最近配發年度未配發現金股利。")
    return out


_ETF_NA = ("valuation", "revenue", "income", "balance", "cashflow")


def _official_revenue_overlay(code: str, out: Dict) -> None:
    """★ 2026-12-04 會計觀察員 #3：最新一個月的年增／累計年增以證交所／櫃買官方月營收為準。
    FinMind 用「去年原公告數」自己算年增；金融保險業（IFRS 17）去年數字會重編，兩者可差很多甚至正負相反
    （例：2881 115/10 官方累計 +21.5%、自算 −10.6%）。只讀已在記憶體的官方快取（不額外連線、不拖慢頁面），
    月份一致才覆蓋；更早月份維持依原公告數計算。"""
    sec = out.get("revenue") or {}
    lt = sec.get("latest") if isinstance(sec, dict) else None
    if not sec.get("ok") or not isinstance(lt, dict) or sec.get("fallback") == "official":
        return
    try:
        import fundamentals
        r = ((fundamentals._cache.get("monthly_revenue") or {}).get("data") or {}).get(code)
    except Exception:
        return
    if not r:
        return
    p = str(r.get("period") or "").strip()
    if not (p.isdigit() and len(p) in (4, 5)) or f"{int(p[:-2]) + 1911}-{int(p[-2:]):02d}" != lt.get("ym"):
        return
    rd = lambda v: round(v, 1) if v is not None else None
    bad = lambda k: r.get(k) is not None and r[k] <= 0          # 12/28：去年同期是零或負數，百分比沒有意義
    if r.get("yoy_pct") is not None:
        lt["yoy"] = None if bad("revenue_ly") else rd(r["yoy_pct"])
    if r.get("cum_yoy_pct") is not None:
        sec["ytd_yoy"] = None if bad("cum_revenue_ly") else rd(r["cum_yoy_pct"])
    sec["latest_official"] = True


def public_pack(code: str) -> Dict:
    """會員與訪客的個股補充資料（OWNER-1226-DATA-SCOPE：會員只看公開資料）。完全不查 FinMind，只用證交所、櫃買中心的官方資料。
    官方有的區塊給最新一期；官方沒有逐股資料的（借券逐日、當沖比、現金流、新聞、逐季指標）列在 research_only，畫面說明原因。"""
    code = _clean_code(code)
    if not code:
        return {"error": "股票代號格式不正確"}
    import official_pack
    fund_like = code.startswith("00") or (len(code) == 6 and code.startswith("02"))
    na = set(_ETF_NA) if fund_like else set()
    have = set(official_pack.FALLBACKS) | {"margin", "chips"}
    out: Dict = {"code": code, "source": "證交所、櫃買中心", "at": time.time(), "is_fund": fund_like, "public_only": True}
    for name in list(SECTIONS) + ["indicators"]:
        out[name] = {"ok": False, "error": None, **({"na": True} if name in na or (fund_like and name == "indicators") else {})}
    filled = official_pack.fill(code, out)
    out["filled_official"] = filled
    out["research_only"] = [n for n in list(SECTIONS) + ["indicators"] if n not in have and not out[n].get("na")]
    for n in out["research_only"]:
        out[n]["research_only"] = True
    out["insights"] = insights(out)
    dates = [out[k].get("date") for k in ("chips", "margin", "valuation") if out[k].get("date")]
    out["latest_date"] = max(dates) if dates else None
    out["any_stale"] = any(isinstance(v, dict) and v.get("stale") for v in out.values())
    # 12/27：官方本來就沒有這一檔的資料（上櫃與 ETF 的股利、不能信用交易的融資、特別股的財報）不是讀取失敗，
    # 標 none 並寫原因，不叫前端反覆重抓
    for n, why in official_pack.absent(code, fund_like).items():
        if n in out and not out[n].get("ok") and not out[n].get("na"):
            out[n]["none"] = why
    out["failed"] = [k for k in SECTIONS if k in have and not out[k].get("ok") and not out[k].get("na") and not out[k].get("none")]
    out["retry_after"] = 60 if out["failed"] else None
    return out


def stock_pack(code: str) -> Dict:
    code = _clean_code(code)
    if not code:
        return {"error": "股票代號格式不正確"}
    # ★ 2026-12-02：ETF／ETN（00 開頭、02 開頭 6 碼）沒有月營收、財報、估值，原本照樣打 FinMind
    # （白花額度）再顯示「暫時取不到」，外行人會以為壞掉。改成標為「不適用」、不查詢、前端整段不顯示。
    fund_like = code.startswith("00") or (len(code) == 6 and code.startswith("02"))
    na = set(_ETF_NA) if fund_like else set()
    futs = {name: research_submit(_POOL, fn, code) for name, fn in SECTIONS.items() if name not in na}
    out = {"code": code, "source": "FinMind", "at": time.time(), "is_fund": fund_like}
    for name in na:
        out[name] = {"ok": False, "na": True, "error": None}
    for name, f in futs.items():
        try:
            out[name] = f.result(timeout=40)
        except Exception as e:
            logger.warning("finmind %s %s: %s", code, name, e)
            out[name] = {"ok": False, "error": type(e).__name__}
    try:
        out["indicators"] = {"ok": False, "na": True, "error": None} if fund_like else sec_indicators(code)
    except Exception as e:
        logger.warning("finmind indicators %s: %s", code, e)
        out["indicators"] = {"ok": False, "error": type(e).__name__}
    # ★ 2026-12-02 自動偵測＋官方補位：FinMind 這幾個區塊抓不到時，立刻改用證交所／櫃買官方資料補上（只補官方有的，
    # 官方只有最新一期就標 fallback="official"），並記錄缺漏統計給健康頁監控。
    primary_failed = [k for k in SECTIONS if not (out.get(k) or {}).get("ok") and not (out.get(k) or {}).get("na")]
    filled: List[str] = []
    if primary_failed and not fund_like:
        try:
            import official_pack
            filled = official_pack.fill(code, out)
        except Exception as e:
            logger.warning("official_pack fill %s: %s", code, e)
    out["filled_official"] = filled
    _official_revenue_overlay(code, out)
    out["insights"] = insights(out)
    dates = [out[k].get("date") for k in ("chips", "margin", "valuation") if isinstance(out.get(k), dict) and out[k].get("date")]
    out["latest_date"] = max(dates) if dates else None
    out["budget_left"] = budget_left()
    out["any_stale"] = any(isinstance(v, dict) and v.get("stale") for v in out.values())
    out["failed"] = [k for k in SECTIONS if not (out.get(k) or {}).get("ok") and not (out.get(k) or {}).get("na")]
    # 前端據此自動重抓；本小時額度偏低時不重抓（避免研究頁流量擠壓選股掃描的額度）
    out["retry_after"] = 60 if ([k for k in out["failed"] if k not in ("news", "lending", "daytrade")] and research_budget_ok()) else None
    try:
        import official_pack
        official_pack.record(code, primary_failed, filled, out["failed"])
    except Exception:
        pass
    return out


# ───────── 大盤與期貨 ─────────
_EQ = {"TX": 1.0, "MTX": 0.25, "TMF": 0.05}
_WHO = {"外資": "外資及陸資", "外資及陸資": "外資及陸資", "投信": "投信", "自營商": "自營商"}


_FM_DAY_RE = __import__("re").compile(r"\d{4}-\d{2}-\d{2}(?:[ T]\d{2}:\d{2}(?::\d{2})?)?")


def _fm_day_ok(raw: str) -> bool:
    """FinMind 日期欄整欄驗證：YYYY-MM-DD，可帶有效的 hh:mm 或 hh:mm:ss（Codex 12/08 第 12～14 輪）。"""
    if not _FM_DAY_RE.fullmatch(raw or ""):
        return False
    if len(raw) == 10:
        return True
    import datetime as _dtm
    try:
        _dtm.datetime.strptime(raw[11:], "%H:%M:%S" if len(raw) == 19 else "%H:%M")
        return True
    except ValueError:
        return False


def _valid_day(d: str) -> bool:
    """真的存在、而且不在未來（台北時間）的日期（Codex 12/08 第 9、10 輪：null、"None"、2099-02-30 都不採用）。"""
    import datetime as _dtm
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", d or ""):
        return False
    try:
        day = _dtm.datetime.strptime(d, "%Y-%m-%d").date()
    except ValueError:
        return False
    return day <= (_dtm.datetime.now(_dtm.timezone.utc) + _dtm.timedelta(hours=8)).date()


def futures_inst(days: int = 12) -> Dict:
    """三大法人期貨未平倉（大台等效），格式與 taifex.parse_futures 相同：{date, items, history}。"""
    by_day: Dict[str, Dict[str, Dict]] = {}
    ok_any, stale, err = False, False, None
    for fid, w in _EQ.items():
        res = fm_get("TaiwanFuturesInstitutionalInvestors", fid, _day(-days))
        if res["ok"] and res["rows"]:
            ok_any = True
        stale = stale or res["stale"]
        err = err or res["error"]
        for r in res["rows"]:
            who = _WHO.get(r.get("institutional_investors"))
            lo, sh = _f(r.get("long_open_interest_balance_volume")), _f(r.get("short_open_interest_balance_volume"))
            if not who or lo is None or sh is None:
                continue
            _raw = str(r.get("date") or "")
            d = _raw[:10]
            if not _valid_day(d) or not _fm_day_ok(_raw):   # 整個欄位只收有效的 YYYY-MM-DD（可帶有效的 hh:mm[:ss]）（Codex 12/08 第 12～14 輪）
                continue                                   # 無效日期（null、"None"）不採用：否則字串排序會排在真日期之後（Codex 12/08 第 9 輪）
            it = by_day.setdefault(d, {}).setdefault(who, {"tx_net_oi": None, "equiv_net_oi": 0.0, "tx_long": None, "tx_short": None, "_c": set()})
            if fid in it["_c"]:
                continue                                   # 同契約重複列不重複加總
            it["_c"].add(fid)
            it["equiv_net_oi"] += (lo - sh) * w
            if fid == "TX":
                it["tx_net_oi"], it["tx_long"], it["tx_short"] = lo - sh, lo, sh
    # 三種契約都要有才算完整的一天（只抓到大台就當作完整會低估）
    hist = []
    for d in sorted(by_day):
        items = by_day[d]
        # 三大法人都要有、而且每個身份別三種契約都要到齊（缺大台時主數字會變成假的 0 口；Codex 12/08 第 8 輪）
        if len(items) < 3 or any(it["_c"] != set(_EQ) for it in items.values()):
            continue
        for it in items.values():
            it.pop("_c", None)
            it["equiv_net_oi"] = round(it["equiv_net_oi"])
        hist.append({"date": d, "items": items})
    if not hist:
        return {"ok": False, "date": None, "items": {}, "error": err}
    return {"ok": ok_any, "date": hist[-1]["date"], "items": hist[-1]["items"], "history": hist[-6:],
            "stale": stale, "error": err}


def futures_price(days: int = 12) -> Dict:
    """台指期近月日盤收盤／漲跌／成交量／未平倉；夜盤另列。休市日的 0 值占位列一律略過。"""
    res = fm_get("TaiwanFuturesDaily", "TX", _day(-days))
    reg: Dict[str, Dict] = {}
    night: Dict[str, Dict] = {}
    for r in res["rows"]:
        cd = str(r.get("contract_date") or "")
        c, v = _f(r.get("close")), _f(r.get("volume"))
        if "/" in cd or not c or c <= 0 or not v or v <= 0:
            continue
        tgt = night if r.get("trading_session") == "after_market" else reg
        d = str(r["date"])[:10]
        if d not in tgt or cd < tgt[d]["contract"]:
            tgt[d] = {"date": d, "contract": cd, "close": c, "open": _f(r.get("open")), "high": _f(r.get("max")),
                      "low": _f(r.get("min")), "chg": _f(r.get("spread")), "chg_pct": _f(r.get("spread_per")),
                      "volume": int(v), "oi": (int(_f(r.get("open_interest"))) if _f(r.get("open_interest")) is not None else None),
                      "settle": _f(r.get("settlement_price")) or None}
    days_ = [reg[d] for d in sorted(reg)]
    out = _sec(res, days_)
    if days_:
        out.update({"date": days_[-1]["date"], "latest": days_[-1], "days": days_[-6:],
                    "night": night[sorted(night)[-1]] if night else None})
    return out


def market_pack() -> Dict:
    """大盤三大法人（億元）、融資融券、台指期。"""
    f_inst = _POOL.submit(fm_get, "TaiwanStockTotalInstitutionalInvestors", None, _day(-16))
    f_margin = _POOL.submit(fm_get, "TaiwanStockTotalMarginPurchaseShortSale", None, _day(-16))
    f_fut = _POOL.submit(futures_price)
    f_fi = _POOL.submit(futures_inst)
    out = {"source": "FinMind", "at": time.time()}
    try:
        res = f_inst.result(timeout=40)
        days = []
        for d, rs in sorted(_by_date(res["rows"]).items()):
            # 12/16 系統審查：原本初始值 0、買賣缺欄補 0 → 某類別沒回傳或缺一邊時顯示成假的 0 或假的淨額。
            # 改為買賣兩欄都有效才算該列；某類別完全沒有有效列 → None（畫面「—」），合計要三類都有才算。
            v: Dict[str, Optional[float]] = {"foreign": None, "trust": None, "dealer": None}
            for r in rs:
                b, sl = _f(r.get("buy")), _f(r.get("sell"))
                if b is None or sl is None:
                    continue
                net = (b - sl) / 1e8
                n = r.get("name")
                # 口徑與個股（finmind.institutional、T86）一致：外資＝外資及陸資（不含外資自營商），自營商含外資自營商
                k = ("foreign" if n == "Foreign_Investor" else
                     "trust" if n == "Investment_Trust" else
                     "dealer" if n in ("Dealer_self", "Dealer_Hedging", "Foreign_Dealer_Self") else None)
                if k:
                    v[k] = (v[k] or 0.0) + net
            if all(x is None for x in v.values()):
                continue
            days.append({"date": d, **{k: (round(x, 1) if x is not None else None) for k, x in v.items()},
                         "total": round(sum(v.values()), 1) if all(x is not None for x in v.values()) else None})
        out["inst"] = _sec(res, days, {"days": days[-8:], "date": days[-1]["date"] if days else None})
    except Exception as e:
        out["inst"] = {"ok": False, "error": type(e).__name__}
    try:
        res = f_margin.result(timeout=40)
        days = []
        for d, rs in sorted(_by_date(res["rows"]).items()):
            m = {r.get("name"): r for r in rs}
            mp, sp, mm = m.get("MarginPurchase"), m.get("ShortSale"), m.get("MarginPurchaseMoney")
            # 12/06 系統檢查：融資、融券、融資金額各自取值；上游欄位缺值時顯示「—」，不補 0（原本會顯示餘額 0 張、
            # 增減＝負的昨日全部餘額）。只缺其中一類不丟掉整天；三項當日餘額都沒有才略過這天。
            tb, yb = (_f(mp.get("TodayBalance")), _f(mp.get("YesBalance"))) if mp else (None, None)
            ts, ys = (_f(sp.get("TodayBalance")), _f(sp.get("YesBalance"))) if sp else (None, None)
            mmv = _f(mm.get("TodayBalance")) if mm else None
            if tb is None and ts is None and mmv is None:
                continue
            days.append({"date": d, "margin_lots": int(tb) if tb is not None else None,
                         "margin_chg": int(tb - yb) if tb is not None and yb is not None else None,
                         "short_lots": int(ts) if ts is not None else None,
                         "short_chg": int(ts - ys) if ts is not None and ys is not None else None,
                         "margin_money_100m": round(mmv / 1e8, 1) if mmv is not None else None})
        out["margin"] = _sec(res, days, {"days": days[-8:], "date": days[-1]["date"] if days else None})
    except Exception as e:
        out["margin"] = {"ok": False, "error": type(e).__name__}
    for k, f in (("futures", f_fut), ("futures_inst", f_fi)):
        try:
            out[k] = f.result(timeout=40)
        except Exception as e:
            out[k] = {"ok": False, "error": type(e).__name__}
    out["budget_left"] = budget_left()
    return out


def warm_market() -> Dict:
    """排程用：預先抓大盤資料放進快取，使用者打開網站時直接命中，不吃額度。"""
    try:
        p = market_pack()
        return {"ok": True, "fut_date": (p.get("futures") or {}).get("date"),
                "inst_date": (p.get("futures_inst") or {}).get("date")}
    except Exception as e:
        logger.warning("finmind warm_market: %s", e)
        return {"ok": False, "error": type(e).__name__}
