"""盤中即時報價（官方來源優先）。

來源順序：
  1. 證交所「基本市況報導網站」MIS（mis.twse.com.tw getStockInfo）——上市與上櫃都走這支，官方盤中即時成交價
  2. 富果 Fugle 即時行情 API（需 FUGLE_API_KEY；富邦證券旗下授權行情商）——MIS 抓不到時備援
都抓不到就回 None，由呼叫端明確告知「抓不到」，不用舊資料假裝即時。

盤中（09:00–13:35 台北時間）每 5 分鐘由 app.job_intraday_snapshot() 把掃描池全市場快照存進資料庫
meta["intraday_snapshot"]，個股頁另外即時查單一檔（10 秒快取）。
"""
import collections
import logging
import os
import threading
import math
import re
import time
from datetime import datetime
from typing import Dict, Iterable, List, Optional

import pytz
import requests

logger = logging.getLogger(__name__)

TZ = pytz.timezone("Asia/Taipei")
MIS_URL = "https://mis.twse.com.tw/stock/api/getStockInfo.jsp"
MIS_HOME = "https://mis.twse.com.tw/stock/index.jsp"
FUGLE_BASE = "https://api.fugle.tw/marketdata/v1.0"
_HEADERS = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/120 Safari/537.36",
            "Referer": MIS_HOME, "Accept": "application/json, text/plain, */*"}
BATCH = 50

_lock = threading.Lock()
_session: Optional[requests.Session] = None
_session_at = 0.0
_cache: Dict[str, tuple] = {}          # code -> (ts, quote)
_CACHE_TTL = 10
_stats = {"mis_ok": 0, "mis_fail": 0, "fugle_ok": 0, "last_error": None, "last_ok_at": None,
          "mis_consec_fail": 0, "mis_breaker_until": None, "mis_skipped": 0}

# ★ 2026-11-12 MIS 斷路器（系統檢查以線上日誌確認）：今日盤中 MIS 每分鐘都「第 1、2 次」皆
# RemoteDisconnected（第 2 次已是重建的新連線，非連線池問題），價格全靠富果備援撐著；而每次失敗
# 都會重建 session、多打一次 MIS 首頁取 cookie——失敗越多打越兇，恐使證交所持續封鎖本機 IP。
# 連續失敗達門檻即暫停 MIS 一段時間、直接走既有富果備援（fresh_prices 逐檔改用 Fugle，兩者皆無
# 則 fail closed 不判斷——行為與現況相同，只是不再白打注定失敗的請求）；冷卻後放一次試探。
_MIS_TRIP_AFTER = 2          # 連續失敗幾批就跳閘
_MIS_COOLDOWN_SEC = 300      # 跳閘後暫停 MIS 的秒數（第一次）
# ★ 2026-12-02：12/02 11:30 起 MIS 先逾時、後「Remote end closed connection」，同一秒常有多批並行請求。
# 開發者社群普遍回報 MIS 限制約為「同一 IP 每 5 秒 3 個請求」，超過即暫時封鎖。全市場快照每 5 分鐘約 47 批、
# 原本 3 條並行同時發，瞬間流量遠超過此限制；部署時新舊兩台重疊又會加倍。
# 修正：① 全域節流，所有 MIS 請求（跨執行緒）間隔至少 _MIS_MIN_INTERVAL 秒（≈每 5 秒 3 個）；
# ② 斷路冷卻漸進加長（5→10→20→30 分鐘），封鎖期間不再一直敲門；成功一次即全部重置。
_MIS_MIN_INTERVAL = 1.7
_MIS_COOLDOWN_MAX = 1800
# ★ 2026-12-04：12/04 開盤 MIS 限流，漸進冷卻一路拉到 30 分鐘，09:00～10:16 盤中快照全部 0 檔。
# 對照 12/03（當時每次都是第 1 次跳閘、只停 5 分鐘）：限流時約每 10 分鐘仍有一輪完整快照（成功／失敗交替，
# 像是固定時間窗的請求配額）。盤中（平日 09:00～13:35）冷卻改為封頂 5 分鐘＝只跳過一輪；盤外照舊漸進。
_MIS_COOLDOWN_MAX_SESSION = 300
_SESSION_REBUILD_MIN_AGE = 300  # 失敗後重建 session 的最短間隔（秒）
_mis_gate = threading.Lock()
_mis_last_req = 0.0


def _mis_throttle():
    """在發出 MIS 請求前呼叫：與上一個 MIS 請求（任何執行緒）至少相隔 _MIS_MIN_INTERVAL 秒。"""
    global _mis_last_req
    with _mis_gate:
        wait = _mis_last_req + _MIS_MIN_INTERVAL - time.time()
        if wait > 0:
            _stats["mis_throttled"] = _stats.get("mis_throttled", 0) + 1
            time.sleep(wait)
        _mis_last_req = time.time()


def now_tpe() -> datetime:
    return datetime.now(TZ)


def market_open(dt: Optional[datetime] = None) -> bool:
    """平日 09:00–13:35（含收盤後五分鐘，等最後一盤），且當天不是國定假日。
    （2026-10-09：原本不判斷國定假日，導致連假日仍顯示「盤中」；改為一併排除休市日。
     官方假日清單查不到時退回『只看是否週末』，與 _is_tw_market_holiday 的保守行為一致。）"""
    dt = dt or now_tpe()
    if dt.weekday() > 4:
        return False
    m = dt.hour * 60 + dt.minute
    if not (9 * 60 <= m <= 13 * 60 + 35):
        return False
    try:
        from data_fetcher import _is_tw_market_holiday
        if _is_tw_market_holiday(dt):
            return False
    except Exception:
        pass
    return True


def _num(x) -> Optional[float]:
    try:
        v = float(str(x).replace(",", ""))
        return v if v > 0 else None
    except Exception:
        return None


def _get_session() -> requests.Session:
    global _session, _session_at
    if _session is None or time.time() - _session_at > 1800:
        s = requests.Session()
        s.headers.update(_HEADERS)
        try:
            s.get(MIS_HOME, timeout=(4, 8))          # 取 session cookie（MIS 有時需要）
        except Exception:
            pass
        _session, _session_at = s, time.time()
    return _session


def _ex_ch(code: str, market: Optional[str]) -> List[str]:
    m = (market or "").upper()
    if m in ("TSE", "TWSE", "TW", "上市"):
        return [f"tse_{code}.tw"]
    if m in ("OTC", "TPEX", "TWO", "上櫃"):
        return [f"otc_{code}.tw"]
    return [f"tse_{code}.tw", f"otc_{code}.tw"]     # 不知道市場就兩邊都問，MIS 只回存在的那邊


def parse_mis_row(r: Dict) -> Optional[Dict]:
    """把 MIS 一筆 msgArray 轉成統一格式。沒有成交價（尚未開盤／暫無成交）→ price=None，不猜。"""
    code = r.get("c")
    if not code:
        return None
    # z 是「這一盤（約 5 秒）的成交價」，這一盤沒有成交時是 "-"；最近一筆成交在 trade.z（含成交時間 trade.t）。
    tr = r.get("trade") if isinstance(r.get("trade"), dict) else {}
    price = _num(r.get("z"))
    trade_time = r.get("t")
    if price is None:
        price = _num(tr.get("z"))
        if price is not None and tr.get("t"):
            trade_time = tr.get("t")
    prev = _num(r.get("y"))
    d = str(r.get("d") or "")
    date = f"{d[:4]}-{d[4:6]}-{d[6:8]}" if len(d) == 8 else None
    q = {"code": code, "name": r.get("n"), "market": (r.get("ex") or "").upper(),
         "price": price, "prev_close": prev,
         "open": _num(r.get("o")), "high": _num(r.get("h")), "low": _num(r.get("l")),
         # 明確的 0 張回 0；"-"／缺欄位回 None（兩者意義不同：0＝確認沒成交，None＝不知道；Codex #291 第 16 輪）
         "volume_lots": int(float(r["v"])) if _num(r.get("v")) else (0 if str(r.get("v", "")).strip() in ("0", "0.0") else None),
         # 2026-12-02（第三方審查）：無漲跌幅限制的標的（部分 ETF／新上市前五日），MIS 以 9999.95／0.01 當佔位值。
         # Codex 最終審查：原始值照存（快照與廣度計算不變），另標示「MIS 佔位值＝無漲跌幅限制」，只給畫面判斷
         "limit_up": _num(r.get("u")), "limit_down": _num(r.get("w")),
         "no_price_limit": (lambda u, w: (u is not None and u >= 9999) or (w is not None and 0 < w <= 0.011))(_num(r.get("u")), _num(r.get("w"))),
         "time": trade_time, "date": date, "source": "證交所 MIS"}
    # 2026-12-03：來源是否「明確回報成交量為 0」（只給涵蓋率判斷用；volume_lots 的既有轉換不變——
    # 例如 "0.5" 仍落盤為 0，但它不是明確的 0，不能當成確認未成交）
    # 只認字面上就是 0 的寫法（0、0.0、0.00…）；1e-400、0,,0 這類會被轉成 0 的怪格式不算
    q["vol_zero"] = bool(re.fullmatch(r"0+(?:\.0+)?", str(r.get("v", "")).strip()))
    if price and prev:
        q["change"] = round(price - prev, 2)
        q["change_pct"] = round((price / prev - 1) * 100, 2)
    else:
        q["change"] = q["change_pct"] = None
    return q


_MIS_EMPTY_MIN = 10        # 一批至少這麼多檔、回空陣列才當失敗


def _in_mis_session(n=None) -> bool:
    """平日 09:00～13:35（台北）。"""
    n = n or now_tpe()
    hm = n.hour * 60 + n.minute
    return n.weekday() < 5 and 9 * 60 <= hm <= 13 * 60 + 35


def _mis_breaker_open() -> bool:
    u = _stats.get("mis_breaker_until")
    if not u:
        return False
    t = time.time()
    if t >= u:
        return False
    # 2026-12-04 審查：開盤前（例如 08:58）跳閘時用的是盤外的漸進冷卻（最長 30 分鐘），進入盤中後仍會一路停到 09:2x。
    # 盤中一律最多只停「最後一次跳閘後 5 分鐘」，與盤中跳閘的封頂一致。
    lt = _stats.get("mis_last_trip_at")
    if lt and t >= lt + _MIS_COOLDOWN_MAX_SESSION and _in_mis_session():
        return False
    return True


def _mis_health(ok, t0, code=None, err=None):
    """★ 2026-11-29 資料源備援總檢查 A1：MIS 用 Session.get（不經 requests.get 包裝），原本來源健康監測看不到；
    這裡手動記錄，讓 MIS 掛掉時健檢會轉紅並告警。"""
    try:
        import source_health
        source_health.record(MIS_URL, ok, (time.time() - t0) * 1000.0, code, err)
    except Exception:
        pass


def _fetch_batch(part: List[str]) -> Dict[str, Dict]:
    global _session
    out: Dict[str, Dict] = {}
    if _mis_breaker_open():
        _stats["mis_skipped"] += 1               # 斷路中：直接回空，由呼叫端走富果備援
        return out
    for attempt in (1, 2):
        _t0 = time.time(); _rec = False
        try:
            if _mis_breaker_open():
                return out                           # 等節流時別的執行緒已跳閘：不再敲門
            _mis_throttle()
            if _mis_breaker_open():                  # ★ 2026-12-04（Codex）：排隊等節流的期間別的執行緒剛跳閘 → 不送出
                _stats["mis_skipped"] += 1
                return out
            r = _get_session().get(MIS_URL, params={"ex_ch": "|".join(part), "json": "1", "delay": "0",
                                                    "_": int(time.time() * 1000)}, timeout=(4, 10))
            if r.status_code != 200:
                _mis_health(False, _t0, r.status_code); _rec = True
                raise RuntimeError(f"HTTP {r.status_code}")
            # ★ 2026-12-03 資料來源稽核：MIS 被限流時常回 HTTP 200 但內容是 HTML（不是 JSON）。原本一拿到 200
            # 就記「成功」，解析失敗也不再記失敗，健檢一直只顯示黃燈；改成解析成功才算成功
            try:
                _js = r.json()
            except ValueError as _je:
                # 2026-12-08：記下內容類型與網頁標題（不記內文，避免把挑戰碼、網址參數寫進日誌），分辨限流／防火牆頁面
                _ct = str(r.headers.get("Content-Type", ""))[:40] if getattr(r, "headers", None) else ""
                _tm = re.search(r"<title[^>]*>([^<]{0,60})", r.text or "", re.I) if isinstance(getattr(r, "text", None), str) else None
                _tt = re.sub(r"\s+", " ", _tm.group(1)).strip() if _tm else "—"
                raise RuntimeError(f"HTTP 200 但內容不是 JSON（可能被限流）：{type(_je).__name__}；類型 {_ct or '—'}；標題 {_tt}") from None
            if not isinstance(_js, dict):
                raise RuntimeError(f"HTTP 200 但格式異常：{type(_js).__name__}")
            _rows = _js.get("msgArray") or []
            # ★ 2026-12-04（Codex 抓資料建議第 9 項）：一批 10 檔以上卻回空陣列，原本照樣記「成功」，健檢看不出來。
            # 先「觀察」：健檢記失敗、寫警告、累計次數；不重試、不計入斷路（線上還沒看過這種情況，避免誤跳閘停掉 MIS）。
            # ★ 2026-12-06：少於 10 檔的查詢（個股頁、指數，可能是代號本身無效）回空陣列原本仍落到下面的「成功」分支，
            # 會把連續失敗次數歸零、解除斷路、更新最後成功時間——MIS 故障時個股頁一查就把故障蓋掉。
            # 改成一律算「無資料」：不記成功、不歸零失敗計數、不動斷路器；健檢只在大批次時記失敗（小查詢可能只是代號錯）
            if not _rows:
                _stats["mis_nodata"] = _stats.get("mis_nodata", 0) + 1
                if len(part) >= _MIS_EMPTY_MIN:
                    _stats["mis_empty"] = _stats.get("mis_empty", 0) + 1
                    _mis_health(False, _t0, r.status_code, f"HTTP 200 但 msgArray 是空的（要求 {len(part)} 檔）"); _rec = True
                    logger.warning(f"realtime.fetch_mis：要求 {len(part)} 檔回空陣列（累計 {_stats['mis_empty']} 次，可能 session 失效或限流）")
                return out
            for row in _rows:
                q = parse_mis_row(row)
                if q:
                    out[q["code"]] = q
            _mis_health(True, _t0, r.status_code); _rec = True
            _stats["mis_ok"] += 1
            _stats["last_ok_at"] = time.time()
            _stats["mis_consec_fail"] = 0             # 成功即復原
            _stats["mis_breaker_until"] = None
            # 跳閘次數不再一成功就歸零（原本每次冷卻後第一批成功就歸零，整天都是「第 1 次跳閘」，
            # 5→10→20→30 分鐘的漸進式斷路從沒生效）；距離上次跳閘超過 1 小時才重新計算
            if _stats.get("mis_trips") and time.time() - (_stats.get("mis_last_trip_at") or 0) > 3600:
                _stats["mis_trips"] = 0
            return out
        except Exception as e:
            if not _rec:
                _mis_health(False, _t0, None, e)          # 連線類例外（逾時、DNS）；HTTP 回應已在上面記過
            _stats["mis_fail"] += 1
            _stats["last_error"] = f"MIS: {e}"
            logger.warning(f"realtime.fetch_mis 批次失敗（第 {attempt} 次）: {e}")
            # 下次重建 session（可能是 cookie 失效）。★ 2026-12-04（Codex）：限流時每次失敗都重建會多打一次 MIS 首頁、
            # 不經節流；改為同一個 session 用了 5 分鐘以上才重建
            if time.time() - _session_at > _SESSION_REBUILD_MIN_AGE:
                _session = None
            time.sleep(0.5)
    _stats["mis_consec_fail"] += 1                   # 本批兩次都失敗
    if _stats["mis_consec_fail"] >= _MIS_TRIP_AFTER and not _mis_breaker_open():
        trips = _stats.get("mis_trips", 0)
        _cap = _MIS_COOLDOWN_MAX_SESSION if _in_mis_session() else _MIS_COOLDOWN_MAX
        cool = min(_MIS_COOLDOWN_SEC * (2 ** trips), _cap)   # 盤外 5→10→20→30 分鐘；盤中封頂 5 分鐘
        _stats["mis_trips"] = trips + 1
        _stats["mis_last_trip_at"] = time.time()
        _stats["mis_breaker_until"] = time.time() + cool
        logger.warning(f"realtime: MIS 連續 {_stats['mis_consec_fail']} 批失敗（第 {trips + 1} 次跳閘），暫停 MIS {cool // 60} 分鐘，"
                       f"期間現價改用富果備援（皆無則不判斷，不以舊價替代）")
    return out


def fetch_mis(pairs: Iterable[tuple], workers: int = 3, deadline: Optional[float] = None) -> Dict[str, Dict]:
    """pairs: [(code, market)]。回傳 {code: quote}。每批 50 檔、最多 3 條並行，失敗的批次重試一次。
    deadline（絕對時間）：到期後還沒開始的批次不送（快照整輪有硬期限，見 snapshot；Codex 12/08 第 6 輪）。"""
    chans: List[str] = []
    for code, mk in pairs:
        chans += _ex_ch(code, mk)
    parts = [chans[i:i + BATCH] for i in range(0, len(chans), BATCH)]
    out: Dict[str, Dict] = {}

    def _one(p_):
        if deadline and time.time() > deadline:
            _stats["mis_deadline_skip"] = _stats.get("mis_deadline_skip", 0) + 1
            return {}
        return _fetch_batch(p_)
    if len(parts) <= 1:
        for p_ in parts:
            out.update(_one(p_))
        return out
    from concurrent.futures import ThreadPoolExecutor
    _get_session()                                   # 先建好 session，避免並行時重複建立
    with ThreadPoolExecutor(max_workers=workers) as ex:
        for res in ex.map(_one, parts):
            out.update(res)
    return out


_fugle_calls: "collections.deque" = collections.deque()   # 最近 60 秒所有富果請求的時刻（快照、單檔報價、風控共用一個額度）
_fugle_lock = threading.Lock()
FUGLE_PER_MIN = 60          # 免費方案每分鐘 60 次


def fugle_room(reserve: int = 0) -> bool:
    """最近 60 秒的富果請求數加上要保留的次數，還在每分鐘上限內（Codex 12/08 第 6 輪：快照補價不可吃光風控與單檔報價的額度）。"""
    now = time.time()
    with _fugle_lock:
        while _fugle_calls and now - _fugle_calls[0] > 60:
            _fugle_calls.popleft()
        return len(_fugle_calls) + reserve < FUGLE_PER_MIN


def _fugle_us(v):
    """富果時間（微秒 epoch）→ 台北 datetime；不合理回 None。"""
    try:
        if isinstance(v, bool) or v is None:
            return None
        return datetime.fromtimestamp(int(v) / 1e6, TZ)
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def fetch_fugle(code: str, st: Optional[Dict] = None) -> Optional[Dict]:
    """富果單檔即時報價。st（可省略）：這一次呼叫的 HTTP 狀態寫在 st["status"]（不靠全域變數判斷 429，避免並行呼叫互相蓋掉）。
    價格與時間一律取「真正成交」的欄位（Codex 12/08 第 6 輪）：
    - 已收盤（isClose）：closePrice／closeTime。
    - 其他：lastTrade.price／lastTrade.time（最後一筆成交）。lastPrice 在試撮時是試撮價、lastUpdated 是任何更新的時間，都不能當成交。
    - 成交時間推出的日期必須等於回應的 date，否則不收。"""
    key = os.getenv("FUGLE_API_KEY", "")
    if not key:
        return None
    try:
        with _fugle_lock:
            _fugle_calls.append(time.time())
        r = requests.get(f"{FUGLE_BASE}/stock/intraday/quote/{code}", headers={"X-API-KEY": key}, timeout=(3, 6))
        _stats["fugle_last_status"] = r.status_code
        if st is not None:
            st["status"] = r.status_code
        if r.status_code != 200:
            return None
        j = r.json()
        lt = j.get("lastTrade") if isinstance(j.get("lastTrade"), dict) else {}
        is_close = bool(j.get("isClose"))
        if is_close and _num(j.get("closePrice")):
            price, tdt = _num(j.get("closePrice")), _fugle_us(j.get("closeTime"))
        else:
            price, tdt = _num(lt.get("price")), _fugle_us(lt.get("time"))
        if not price or tdt is None:
            return None                                # 沒有可確認時間的成交：不收（不拿試撮價或更新時間代替）
        d = j.get("date") or tdt.strftime("%Y-%m-%d")
        if tdt.strftime("%Y-%m-%d") != d:
            return None
        prev = _num(j.get("previousClose")) or _num(j.get("referencePrice"))
        _stats["fugle_ok"] += 1
        return {"code": code, "name": j.get("name"), "market": None, "price": price, "prev_close": prev,
                "open": _num(j.get("openPrice")), "high": _num(j.get("highPrice")), "low": _num(j.get("lowPrice")),
                "volume_lots": (j.get("total") or {}).get("tradeVolume"),
                "time": tdt.strftime("%H:%M:%S"), "date": d, "is_close": is_close, "source": "富果 Fugle（備援）",
                "change": round(price - prev, 2) if prev else None,
                "change_pct": round((price / prev - 1) * 100, 2) if prev else None}
    except Exception as e:
        _stats["last_error"] = f"Fugle: {e}"
        return None


def get_quote(code: str, market: Optional[str] = None) -> Optional[Dict]:
    """單一檔即時報價（10 秒快取）。回傳含 live 欄位：資料日期是今天、且目前在盤中。"""
    code = code.split(".")[0].upper()
    with _lock:
        hit = _cache.get(code)
        if hit and time.time() - hit[0] < _CACHE_TTL:
            return hit[1]
    q = fetch_mis([(code, market)]).get(code)
    if not q or not q.get("price"):
        fq = fetch_fugle(code)
        # 富果備援只在不比 MIS 舊時採用：MIS 已確認「今天尚無成交」時，不拿前一交易日的價格蓋掉（Codex #291 第 6 輪）
        if fq and (not q or (fq.get("date") or "") >= (q.get("date") or "")):
            q = fq
    if not q:
        return None
    today = now_tpe().strftime("%Y-%m-%d")
    q["live"] = bool(q.get("date") == today and market_open())
    q["fetched_at"] = time.time()
    with _lock:
        _cache[code] = (time.time(), q)
        if len(_cache) > 800:
            for k in sorted(_cache, key=lambda k: _cache[k][0])[:200]:
                _cache.pop(k, None)
    return q


def compute_breadth(quotes: Dict[str, Dict], today: Optional[str] = None, skip: Optional[set] = None) -> Dict:
    """由即時報價算盤中市場廣度。只算資料日期是今天的；沒成交價的歸 no_trade，資料日期不是今天的歸 stale。
    skip：不列入家數的代號（ETF／ETN），讓家數與證交所、櫃買公布的「股票」漲跌家數同一口徑。"""
    today = today or now_tpe().strftime("%Y-%m-%d")
    # limit_known：能判定漲跌的列中，漲停與跌停價都有值的檔數（MIS 回 "-" 時漲跌停家數其實是未知，不是 0）
    b = {"up": 0, "down": 0, "flat": 0, "limit_up": 0, "limit_down": 0, "no_trade": 0, "stale": 0, "limit_known": 0,
         "unknown": 0}       # unknown：有成交價但缺昨收，漲跌無法判定（不是沒成交；Codex 12/08）
    for code, q in quotes.items():
        if skip and code in skip:
            continue
        if q.get("date") != today:
            b["stale"] += 1
            continue
        p, pv = q.get("price"), q.get("prev_close")
        if not p:
            # 確認今天 0 量才算沒成交；有量缺價、價量都缺的是「未知」（與涵蓋率同口徑；Codex 第 3 輪）
            b["no_trade" if q.get("vol_zero") is True else "unknown"] += 1
            continue
        if not pv:
            b["unknown"] += 1
            continue
        b["up" if p > pv else "down" if p < pv else "flat"] += 1
        if q.get("limit_up") and q.get("limit_down"):
            b["limit_known"] += 1
        if q.get("limit_up") and p >= q["limit_up"]:
            b["limit_up"] += 1
        elif q.get("limit_down") and p <= q["limit_down"]:
            b["limit_down"] += 1
    return b


def fetch_indices() -> Dict[str, Dict]:
    """加權指數與櫃買指數（MIS：t00 / o00）。
    MIS（mis.twse.com.tw）從雲端主機偶發連線逾時，造成首頁指數與走勢圖「一下有一下沒有」。
    這裡放寬逾時並重試一次；MIS 仍取不到的指數，改用官方日線值備援（加權＝富果/證交所、
    櫃買＝TPEx OpenAPI），確保首頁不整塊空白（備援值為官方收盤、非盤中即時，標 stale）。"""
    out = {}
    for key, ex, nm in (("TAIEX", "tse_t00.tw", "加權指數"), ("OTC", "otc_o00.tw", "櫃買指數")):
        q = None
        for attempt in range(0 if _mis_breaker_open() else 2):   # 斷路中直接走下方官方日線備援
            try:
                _mis_throttle()                      # ★ 2026-12-04（Codex）：指數也走全域節流，不在快照批次之間插隊
                if _mis_breaker_open():
                    break
                r = _get_session().get(MIS_URL, params={"ex_ch": ex, "json": "1", "delay": "0",
                                                        "_": int(time.time() * 1000)}, timeout=(8, 10))
                rows = (r.json().get("msgArray") or []) if r.status_code == 200 else []
                q = parse_mis_row(rows[0]) if rows else None
                if q and q.get("price"):
                    break
            except Exception as e:
                _stats["last_error"] = f"指數: {e}"
                q = None
            if attempt == 0:
                time.sleep(0.5)
        if q and q.get("price"):
            out[key] = {"name": nm, "price": q["price"], "prev_close": q["prev_close"], "change": q["change"],
                        "change_pct": q["change_pct"], "high": q["high"], "low": q["low"],
                        "time": q["time"], "date": q["date"]}
    # 第一備援（2026-12-08 站主核准）：鉅亨網今天的盤中指數（只收資料日期是今天的值，標來源；不是舊值）
    if any(k not in out for k in ("TAIEX", "OTC")):
        try:
            import cnyes_quotes
            for k, v in cnyes_quotes.fetch_indices(now_tpe().strftime("%Y-%m-%d")).items():
                out.setdefault(k, v)
        except Exception as e:
            _stats["last_error"] = f"指數鉅亨備援: {e}"
    # 備援：MIS 取不到的指數改用官方日線值（避免首頁指數／走勢圖整塊空白）。
    missing = [k for k in ("TAIEX", "OTC") if k not in out]
    if missing:
        try:
            import data_fetcher as _df
            if "OTC" in missing:
                t = _df._fetch_tpex()                 # TPEx OpenAPI 官方日線（穩定，不受 MIS 影響）
                if t and t.get("price"):
                    out["OTC"] = {"name": "櫃買指數", "price": t["price"], "prev_close": t.get("prev"),
                                  "change": t.get("chg_pt"), "change_pct": t.get("chg"),
                                  "high": None, "low": None, "time": None, "date": None,
                                  "source": t.get("source", "tpex"), "stale": True}
            if "TAIEX" in missing:
                tw = _df._fetch_twii()                # 加權：富果／證交所官方（輕量，不觸發整包行情）
                if isinstance(tw, dict) and tw.get("price") and tw.get("source") != "error":
                    out["TAIEX"] = {"name": "加權指數", "price": tw["price"], "prev_close": tw.get("prev"),
                                    "change": tw.get("chg_pt"), "change_pct": tw.get("chg"),
                                    "high": None, "low": None, "time": None, "date": None,
                                    "source": tw.get("source", "official"), "stale": True}
        except Exception as e:
            _stats["last_error"] = f"指數備援: {e}"
    return out


FUGLE_SNAP_MAX = 15        # 每輪快照最多用富果補幾檔
FUGLE_RESERVE = 30         # 快照補價時，每分鐘額度至少保留這麼多次給單檔報價與風控（Codex 12/08 第 6 輪）
_FUGLE_GAP = 1.5
_SNAP_BUDGET = 230         # 整輪硬期限（秒）：快照每 5 分鐘一次，要留時間給會員到價檢查（Codex 12/08 第 6 輪）
_MIS_BUDGET = 150          # MIS 個股批次最多送到第幾秒；之後的批次不送（鉅亨已同時抓好，缺的由備援補）
_DEMOTE_SEC = 600          # 備援來源整批核對不過：之後 10 分鐘（約 2 輪）不採用，期滿且核對通過自動恢復
_bk_health: Dict[str, Dict] = {k: {"demoted_until": 0.0, "why": None, "at": None} for k in ("cnyes", "yahoo", "fugle")}
_bk_pool = None


def _trade_time_ok(t) -> bool:
    """備援報價的成交時間要落在真正會有成交的時段：09:00 前是開盤試撮、13:25～13:30 是收盤集合競價（試撮），
    這兩段時間的價格不是成交價，不收。13:30 整是收盤撮合，照收。"""
    t = str(t or "")[:8]
    if len(t) == 5:
        t += ":00"
    if len(t) != 8 or t[2] != ":" or t[5] != ":":
        return False
    return "09:00:00" <= t <= "14:30:00" and not ("13:25:00" <= t < "13:30:00")   # 收盤後來源的更新時間可能晚於 13:30


def _official_prev_closes(universe: List[Dict], today: str) -> Dict[str, float]:
    """官方日行情（證交所／櫃買）上一個交易日的收盤價，用來逐檔核對備援來源的昨收。
    只收資料日期剛好是「上一個交易日」的列（底表過舊或今天的盤中底表都不拿來比，避免誤殺）。"""
    try:
        from freshness import expected_date
        prev_day = expected_date("23:59", now_tpe())
        if prev_day >= today:
            return {}
    except Exception:
        return {}
    out = {}
    for s in universe:
        c = _num(s.get("close"))
        if (s.get("code") and c and s.get("quote_date") == prev_day and not s.get("no_trade_date")
                and not s.get("price_is_ref") and not s.get("no_trade_today")):
            out[s["code"]] = c
    return out


def _prev_ok(code, q, off_prev: Dict, check: Dict) -> bool:
    """備援列的昨收必須等於官方上一交易日收盤價；對不上（代號對錯、資料錯）整列不收。官方沒有這檔就不擋。
    備援來源自己判斷昨收不可靠而留空（例如除權息）：價格照收、漲跌不算，也不計入核對檔數（Codex 12/08 第 6 輪）。"""
    oc = off_prev.get(code)
    if not oc:
        return True
    pv = q.get("prev_close")
    if pv is None:
        return True
    check["checked"] += 1
    if abs(pv - oc) < 0.005:
        return True
    check["bad"] += 1
    return False


def _same_time_check(ref: Dict[str, Dict], other: Dict[str, Dict], today: str) -> Dict:
    """第二關（交叉核對）：同一代號、同一成交時間（到秒）的成交價必須相同。回傳可比檔數、不符檔數與前幾個例子。"""
    n = bad = 0
    eg: List[str] = []
    for c, a in ref.items():
        b = other.get(c)
        if not b or a.get("date") != today or b.get("date") != today:
            continue
        ta, tb = str(a.get("time") or "")[:8], str(b.get("time") or "")[:8]
        if not a.get("price") or not b.get("price") or len(ta) != 8 or ta != tb:
            continue
        n += 1
        if abs(a["price"] - b["price"]) > 1e-6:
            bad += 1
            if len(eg) < 5:
                eg.append(f"{c} {a['price']}≠{b['price']}")
    return {"n": n, "bad": bad, "eg": eg}


def _too_many_bad(chk: Dict, min_n: int = 20) -> bool:
    """可比至少 min_n 檔、且不符超過 5%：這一輪這個來源不可靠。"""
    return chk.get("n", chk.get("checked", 0)) >= min_n and chk["bad"] * 20 > chk.get("n", chk.get("checked", 0))


def _demoted(src: str) -> bool:
    return time.time() < _bk_health[src]["demoted_until"]


def _demote(src: str, why: str):
    _bk_health[src].update(demoted_until=time.time() + _DEMOTE_SEC, why=why, at=time.time())
    logger.warning(f"snapshot：備援來源 {src} 核對不過（{why}），之後 {_DEMOTE_SEC // 60} 分鐘不採用")


def _close_filter(rows: Dict[str, Dict], hm: int, min_n: int = 10) -> Dict[str, Dict]:
    """13:30 之後，來源要已經處理收盤撮合，價格才可當收盤價（Codex 12/08 第 6 輪）。
    列數夠多（min_n 以上）：至少一半的列成交時間是 13:30:00 以後，才整批採用（沒有收盤成交的冷門股照實用最後成交）；
    否則整批不收。列數太少無從判斷：只收成交時間 13:30:00 以後的列。13:30 以前不篩。"""
    if hm < 13 * 60 + 30 or not rows:
        return rows
    late = {c: q for c, q in rows.items() if str(q.get("time") or "") >= "13:30:00"}
    if len(rows) >= min_n:
        return rows if len(late) * 2 >= len(rows) else {}
    return late


def _fugle_fill(universe, left: List[str], mk: Dict, today, hm, deadline, off_prev) -> Dict[str, Dict]:
    """第三層：富果（免費方案每分鐘 60 次，與指數、單檔報價、風控共用）：依成交量由大到小補少數幾檔。"""
    if (not os.getenv("FUGLE_API_KEY") or not (9 * 60 <= hm < 14 * 60) or FUGLE_SNAP_MAX <= 0
            or not left or _demoted("fugle")):
        return {}
    vol = {s.get("code"): (s.get("volume_lots") or 0) for s in universe}
    left = sorted(left, key=lambda c: -(vol.get(c) or 0))
    out, chk = {}, {"checked": 0, "bad": 0}
    for c in left[:FUGLE_SNAP_MAX]:
        if time.time() > deadline - 8 or not fugle_room(FUGLE_RESERVE):
            break
        st: Dict = {}
        q = fetch_fugle(c, st)
        if st.get("status") == 429:
            logger.warning("snapshot：富果回 429（超過每分鐘次數），這一輪停止用富果補")
            break
        if (q and q.get("date") == today and q.get("price") and _trade_time_ok(q.get("time"))
                and (hm < 13 * 60 + 30 or q.get("is_close"))            # 13:30 後只收富果標示已收盤的價格
                and _prev_ok(c, q, off_prev, chk)):
            q["market"] = mk.get(c)
            q["volume_lots"] = int(q["volume_lots"]) if isinstance(q.get("volume_lots"), (int, float)) else None
            q["backup_src"] = "fugle"
            out[c] = q
        time.sleep(_FUGLE_GAP)
    if chk["bad"]:
        logger.warning(f"snapshot：富果昨收與官方不符 {chk['bad']}/{chk['checked']} 檔，那幾檔不採用")
    return out


def _backup_pool():
    global _bk_pool
    if _bk_pool is None:
        from concurrent.futures import ThreadPoolExecutor
        _bk_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="snap-cnyes")
    return _bk_pool


def snapshot(universe: List[Dict]) -> Dict:
    """對掃描池全部代號抓一次即時報價，回傳可存資料庫的快照（含廣度、指數、完整度）。

    2026-12-08 站主核准（要求無縫銜接、資訊正確、給會員看）：盤中（09:00–14:00）
    - 鉅亨網與 MIS 同時抓（第一備援），MIS 這一輪沒回、不是今天、或今天有量缺價的代號，同一輪就由備援補：
      鉅亨 → Yahoo 股市（鉅亨也沒有的）→ 富果（少數成交量大的）。下一輪 MIS 恢復就自動回到 MIS。
    - 審查關卡（寧缺勿錯，不用髒資料替代乾淨資料）：
      1. 逐列：日期是今天、有今天成交量、成交時間不在試撮時段、價格在漲跌停與高低價之間、昨收等於官方上一交易日收盤。
      2. 交叉核對：鉅亨與 MIS 同一成交時間的價格必須相同；MIS 整批沒回時，抽 Yahoo 與鉅亨核對。
      3. 來源健康：整批不符超過 5% → 該來源 10 分鐘不採用，期滿核對通過自動恢復。
      4. 收盤：13:30 後來源要已處理收盤撮合，價格才可當收盤價。
      5. 乾淨優先：quotes 只放 MIS；備援另放 quotes_cnyes／quotes_yahoo／quotes_fugle。收盤定案日 K、策略、風控只用 MIS／官方。
    - 整輪硬期限 _SNAP_BUDGET 秒：MIS 批次到 _MIS_BUDGET 秒就不再送；備援各自受同一期限限制。"""
    pairs = [(s["code"], s.get("market")) for s in universe if s.get("code")]
    t0 = time.time()
    deadline = t0 + _SNAP_BUDGET
    _skipped0 = _mis_breaker_open()                  # 這一輪一開始 MIS 就在暫停中（沒送請求，不是又被拒一次）
    _now = now_tpe()
    _today0 = _now.strftime("%Y-%m-%d")
    _hm = _now.hour * 60 + _now.minute
    _win = bool(pairs) and _now.weekday() < 5 and 9 * 60 <= _hm < 14 * 60
    cn_fut = None
    if _win:
        try:
            import cnyes_quotes
            if cnyes_quotes.enabled():
                cn_fut = _backup_pool().submit(cnyes_quotes.fetch, dict(pairs), _today0, t0 + _MIS_BUDGET)
        except Exception as e:
            logger.warning(f"snapshot：鉅亨備援啟動失敗 {e}")
    quotes = fetch_mis(pairs, deadline=t0 + _MIS_BUDGET)
    n_mis = len(quotes)
    n_mis_today = sum(1 for q in quotes.values() if q.get("date") == _today0)
    indices = fetch_indices()
    cq: Dict[str, Dict] = {}
    if cn_fut is not None:
        try:
            cq = cn_fut.result(timeout=max(1.0, deadline - 60 - time.time()))
        except Exception as e:
            logger.warning(f"snapshot：鉅亨備援沒有在期限內完成 {type(e).__name__} {e}")
            cq = {}
    mk = dict(pairs)

    def _gap(c):
        q = quotes.get(c)
        if not q or q.get("date") != _today0:
            return True
        return not q.get("price") and q.get("vol_zero") is not True   # 今天有列但沒成交價、也沒確認零成交（Codex 第 6 輪）
    need = [c for c, _m in pairs if _gap(c)] if _win else []
    off_prev = _official_prev_closes(universe, _today0)
    chk: Dict[str, Dict] = {}
    # ---- 鉅亨（第一備援）----
    cn_use: Dict[str, Dict] = {}
    if cq:
        same = _same_time_check(quotes, cq, _today0)
        pv = {"checked": 0, "bad": 0}
        for c, q in cq.items():
            _prev_ok(c, q, off_prev, pv)
        why = None
        if _too_many_bad(same):
            why = f"與 MIS 同時間成交價不符 {same['bad']}/{same['n']}（例 {'、'.join(same['eg'])}）"
        elif _too_many_bad(pv):
            why = f"昨收與官方不符 {pv['bad']}/{pv['checked']}"
        if why:
            _demote("cnyes", why)
        close_ok = bool(_close_filter(cq, _hm)) if _hm >= 13 * 60 + 30 else True
        if not _demoted("cnyes") and close_ok:
            for c in need:
                q = cq.get(c)
                if q and _trade_time_ok(q.get("time")) and _prev_ok(c, q, off_prev, {"checked": 0, "bad": 0}):
                    cn_use[c] = q
        chk["cnyes"] = {"fetched": len(cq), "used": len(cn_use), "same_time": same, "prev": pv, "close_ok": close_ok,
                        "demoted": _demoted("cnyes"), "why": _bk_health["cnyes"]["why"] if _demoted("cnyes") else None}
    # ---- Yahoo（第二備援：鉅亨也沒補到的；MIS 整批沒回時順便抽樣核對鉅亨）----
    yq: Dict[str, Dict] = {}
    need2 = [c for c in need if c not in cn_use]
    sample: List[str] = []
    if cn_use and chk.get("cnyes", {}).get("same_time", {}).get("n", 0) < 20:
        sample = sorted(cn_use, key=lambda c: -(cn_use[c].get("volume_lots") or 0))[:40]
    if (need2 or sample) and _win and time.time() < deadline - 20:
        try:
            import yahoo_quotes
            ask = {c: mk.get(c) for c in list(dict.fromkeys(need2 + sample))}
            got = yahoo_quotes.fetch_market(ask, _today0, deadline=deadline)
            got = {c: q for c, q in got.items() if yahoo_quotes.usable(q, _today0) and mk.get(c) in (None, "", q.get("market"))}
            if sample:
                cons = _same_time_check({c: cn_use[c] for c in sample}, got, _today0)
                chk["consensus"] = cons
                if _too_many_bad(cons, min_n=10):
                    # 兩個來源互相對不上、又沒有 MIS 可判斷誰對：這一輪兩邊都不用（寧缺勿錯）
                    logger.warning(f"snapshot：鉅亨與 Yahoo 同時間成交價不符 {cons['bad']}/{cons['n']}，這一輪備援都不採用")
                    _demote("cnyes", f"與 Yahoo 同時間成交價不符 {cons['bad']}/{cons['n']}")
                    _demote("yahoo", f"與鉅亨同時間成交價不符 {cons['bad']}/{cons['n']}")
                    cn_use, got = {}, {}
                    need2 = list(need)
            ypv = {"checked": 0, "bad": 0}
            if not _demoted("yahoo"):
                for c in need2:
                    q = got.get(c)
                    if q and _trade_time_ok(q.get("time")) and _prev_ok(c, q, off_prev, ypv):
                        yq[c] = q
                if _too_many_bad(ypv):
                    _demote("yahoo", f"昨收與官方不符 {ypv['bad']}/{ypv['checked']}")
                    yq = {}
            yq = _close_filter(yq, _hm)
            for q in yq.values():
                q["backup_src"] = "yahoo"
            chk["yahoo"] = {"asked": len(ask), "used": len(yq), "prev": ypv, "demoted": _demoted("yahoo"),
                            "why": _bk_health["yahoo"]["why"] if _demoted("yahoo") else None}
        except Exception as e:
            logger.warning(f"snapshot：Yahoo 備援失敗 {e}")
    # ---- 富果（第三備援：少數成交量大的）----
    left = [c for c in need if c not in cn_use and c not in yq]
    fq = _fugle_fill(universe, left, mk, _today0, _hm, deadline, off_prev)
    if left and os.getenv("FUGLE_API_KEY"):
        chk["fugle"] = {"left": len(left), "used": len(fq)}
    _slim = lambda q: [q["price"], q["prev_close"], q["volume_lots"], q["time"], q["date"],
                       q.get("limit_up"), q.get("limit_down"), q.get("open"), q.get("high"), q.get("low")]
    # quotes 只放 MIS（官方）；備援另放。讀快照的程式預設只看到官方報價，
    # 只有明確選擇的盤中畫面（stock_universe.build_live_universe(include_backup=True)）才合併備援（Claude 審查 12/08）
    mis_q = quotes
    slim = {c: _slim(q) for c, q in mis_q.items()}
    slim_c = {c: _slim(q) for c, q in cn_use.items()}
    slim_y = {c: _slim(q) for c, q in yq.items()}
    slim_f = {c: _slim(q) for c, q in fq.items()}
    quotes = {**mis_q, **cn_use, **yq, **fq}      # 以下廣度、涵蓋率是畫面顯示用，含備援補的（另有各來源檔數標示）
    _etf = {s["code"] for s in universe if s.get("is_etf")}
    _req = {c for c, _m in pairs}
    breadth = compute_breadth({c: q for c, q in quotes.items() if c in _req}, skip=_etf)
    breadth["scope"] = "股票（不含 ETF）"
    breadth_mis = compute_breadth({c: q for c, q in mis_q.items() if c in _req}, skip=_etf)    # 只有官方，盤後報告用
    breadth_mis["scope"] = "股票（不含 ETF）"
    # 實際算進漲跌家數的備援股票數（今天、有價、有昨收、非 ETF、在要求清單內），畫面據此說明（Codex 12/08 第 2 輪）
    _cnt = lambda d: sum(1 for c, q in d.items() if c in _req and c not in _etf and q.get("date") == _today0
                         and q.get("price") and q.get("prev_close"))
    breadth["n_cnyes"], breadth["n_yahoo"], breadth["n_fugle"] = _cnt(cn_use), _cnt(yq), _cnt(fq)
    missing = len(pairs) - len(quotes)          # 來源根本沒回（不同於「有回但沒成交」）
    # 2026-12-03（MIS 限流事件）：股票涵蓋率＝要求的股票（不含 ETF、代號去重）中，取得「今天」且狀態明確的比例：
    # 能判定漲跌（有成交價與昨收），或確認今日未成交（無成交價且來源明確回報成交量 0，見 parse_mis_row 的 vol_zero）。
    # 無條件捨去到萬分位，不會四捨五入跨過門檻。
    _req_stk = {c for c, _m in pairs if c not in _etf}

    def _known(q):
        if not q or q.get("date") != _today0:
            return False
        if q.get("price") and q.get("prev_close"):
            return True
        return not q.get("price") and q.get("vol_zero") is True
    n_stk = len(_req_stk)
    n_req_ok = sum(1 for c in _req if c in quotes)
    n_cov = sum(1 for c in _req_stk if _known(quotes.get(c)))
    n_cov_mis = sum(1 for c in _req_stk if _known(mis_q.get(c)))
    _fl = lambda n: math.floor(n * 10000 / n_stk) / 10000 if n_stk else None
    chk["health"] = {k: {"demoted": _demoted(k), "why": v["why"] if _demoted(k) else None} for k, v in _bk_health.items()}
    return {"at": time.time(), "n_req": len(pairs), "n_ok": len(quotes), "n_missing": missing,
            "secs": round(time.time() - t0, 1), "quotes": slim, "quotes_cnyes": slim_c, "quotes_yahoo": slim_y,
            "quotes_fugle": slim_f, "breadth": breadth, "breadth_mis": breadth_mis, "indices": indices,
            "completeness": round(len(quotes) / len(pairs), 4) if pairs else None,
            "n_stock_req": n_stk, "n_stock_today": n_cov, "n_req_ok": n_req_ok,
            # 只算 MIS（官方）的涵蓋率：收盤定案、盤後報告用這兩個欄位，不受備援影響（Codex 12/08 第 6 輪）
            "n_stock_today_mis": n_cov_mis, "coverage_mis": _fl(n_cov_mis),
            "n_mis": n_mis, "n_mis_today": n_mis_today, "n_cnyes": len(cn_use), "n_yahoo": len(yq), "n_fugle": len(fq),
            "mis_skipped": _skipped0, "backup_check": chk,
            "coverage": _fl(n_cov)}


SNAP_FULL = 0.9          # 涵蓋率至少九成才算「完整」快照


def snap_quality(snap: Optional[Dict], mis_only: bool = False):
    """快照的涵蓋率：新版快照（有 n_stock_req）用 coverage（今天的股票報價比例；分母為 0 時是 None＝未知）；
    舊快照沒有這些欄位就退回 completeness（回應率，僅供相容顯示）；都沒有回 None。
    mis_only：只算 MIS（官方）的涵蓋率（收盤定案、盤後報告用；含備援的 coverage 只給畫面）。"""
    if not snap:
        return None
    if mis_only and "coverage_mis" in snap:
        return snap.get("coverage_mis")
    if "n_stock_req" in snap:
        return snap.get("coverage")
    return snap.get("completeness")


def quality_check(quotes: Dict[str, List], official: List[Dict], today: Optional[str] = None) -> Dict:
    """資料品質自動核對（快照 vs 官方日行情）：
    1. 昨收核對：官方日行情日期早於今天的股票，其官方收盤價應等於 MIS 的昨收（除權息日參考價不同屬正常，單獨計數）；
    2. 價格合理性：成交價不得超出漲跌停價；
    3. 完整度：官方清單有、但快照沒有的檔數。
    回傳比率，供儀表板與告警使用。"""
    today = today or now_tpe().strftime("%Y-%m-%d")
    checked = mism = out_of_limit = missing = 0
    samples: List = []
    for s in official:
        q = quotes.get(s.get("code"))
        if not q:
            missing += 1
            continue
        price, prev, up, dn = q[0], q[1], (q[5] if len(q) > 5 else None), (q[6] if len(q) > 6 else None)
        od = s.get("quote_date") or ""
        if od and od < today and prev and s.get("close"):
            checked += 1
            if abs(prev / s["close"] - 1) > 0.002:
                mism += 1
                if len(samples) < 8:
                    samples.append([s["code"], s["close"], prev])
        if price and up and dn and (price > up + 1e-6 or price < dn - 1e-6):
            out_of_limit += 1
    return {"checked": checked, "prev_close_mismatch": mism,
            "mismatch_rate": round(mism / checked, 4) if checked else None,
            "out_of_limit": out_of_limit, "missing": missing, "mismatch_samples": samples}


def _trading_day_open(n: Optional[datetime] = None) -> bool:
    """今天是交易日（非週末、非休市日）且已過 09:00（台北）。休市判斷查不到時保守視為「不是」（不多打富果）。"""
    n = n or now_tpe()
    if n.weekday() > 4 or n.hour * 60 + n.minute < 9 * 60:
        return False
    try:
        from data_fetcher import _is_tw_market_holiday
        return not _is_tw_market_holiday(n)
    except Exception:
        return False


def _known_closed_day(n: Optional[datetime] = None) -> bool:
    """確定今天不開盤（週末或休市日表上的日子）。休市判斷查不到時回 False（不擋原本的富果備援）。"""
    n = n or now_tpe()
    if n.weekday() > 4:
        return True
    try:
        from data_fetcher import _is_tw_market_holiday
        return bool(_is_tw_market_holiday(n))
    except Exception:
        return False


def fresh_prices(pairs: Iterable[tuple]) -> Dict:
    """風控用現價：只收「資料日期是今天」的即時成交價（MIS，抓不到再用 Fugle）。
    不退回 Yahoo／日線——現價不新鮮就不判斷，寧可漏報也不用舊價誤報。
    回傳 {"prices": {code: price}, "reasons": {code: 原因}}，原因為 no_trade / stale / source_missing。"""
    pairs = [(c.split(".")[0].upper(), m) for c, m in pairs]
    _now = now_tpe()
    today = _now.strftime("%Y-%m-%d")
    # 12/06（Codex 抓資料稽核 #4）：MIS 回的是昨天的成交價（日期不是今天）時，原本不問富果、直接判 stale，
    # 到價檢查拿不到價。交易日開盤後（09:00 起）也改問富果；休市日、開盤前 MIS 本來就只有前一日資料，不打富果
    _stale_fb = _trading_day_open(_now)
    # 確定休市的日子（週末、休市日）任何情況都不打富果：當天不會有成交，富果只會回前一日的價（12/06 Codex 審查）
    _closed = _known_closed_day(_now)
    got = fetch_mis(pairs)
    prices, reasons = {}, {}
    for code, mk in pairs:
        q = got.get(code)
        if not _closed and (not q or not q.get("price") or (_stale_fb and q.get("date") != today)):
            fq = fetch_fugle(code)
            # 2026-12-03 資料來源稽核：風控現價只收「確定是今天」的備援價；日期不明不採用（原本日期空白會被當成今天）
            if fq and fq.get("date") == today and fq.get("price"):
                q = fq
        if not q:
            reasons[code] = "source_missing"
        elif not q.get("price"):
            reasons[code] = "no_trade"
        elif q.get("date") != today:
            reasons[code] = "stale"
        else:
            prices[code] = q["price"]
    return {"prices": prices, "reasons": reasons}


def status() -> Dict:
    return dict(_stats)


def probe(code: str, market: Optional[str] = None) -> Dict:
    """診斷用：原樣回傳 MIS 對單一代號的回應（含 HTTP 狀態、rtcode、原始欄位），看是哪一步出問題。"""
    try:
        r = _get_session().get(MIS_URL, params={"ex_ch": "|".join(_ex_ch(code, market)), "json": "1", "delay": "0",
                                                "_": int(time.time() * 1000)}, timeout=(4, 10))
        out = {"http": r.status_code, "len": len(r.text)}
        try:
            j = r.json()
            out["rtcode"] = j.get("rtcode")
            out["rtmessage"] = j.get("rtmessage")
            out["rows"] = (j.get("msgArray") or [])[:2]
        except Exception as e:
            out["body_head"] = r.text[:300]
            out["json_error"] = str(e)
        return out
    except Exception as e:
        return {"error": str(e)}


# 2026-11-14：自 fubon_broker.py 搬入（該檔其餘行情函式無人呼叫，已刪除）。給 /api/diagnostics 用。
def fugle_key_diagnostic() -> Dict:
    """
    ★ 新增：2026-08-30——專門給 /api/diagnostics 用的富果金鑰檢測。
    跟 fetch_fugle_market_overview() 分開寫的原因：那個函式測的是 TAIEX/TPEx 這兩個
    指數代碼，如果富果的 API 剛好不接受這兩個代碼當作 symbol(而不是金鑰本身有問題)，
    會誤導使用者以為金鑰壞掉。這裡改用「2330」(台積電，最沒有爭議的真實個股代碼)
    單獨測一次，把金鑰本身有沒有效跟「指數代碼對不對」這兩件事分開檢查，並且把
    實際的 HTTP 狀態碼、回應內容都回傳出來，不再是黑盒子。
    """
    key = os.getenv("FUGLE_API_KEY", "")
    if not key:
        return {"ok": False, "detail": "未設定 FUGLE_API_KEY"}
    try:
        r = requests.get(
            f"{FUGLE_BASE}/stock/intraday/quote/2330",
            headers={"Accept": "application/json", "X-API-KEY": key},
            timeout=8,
        )
        if r.status_code == 200:
            d = r.json()
            price = d.get("closePrice") or d.get("lastPrice")
            if price:
                return {"ok": True, "detail": f"金鑰有效，測試查詢 2330 拿到價格 {price}"}
            return {"ok": False, "detail": f"HTTP 200 但回應內容不含價格欄位，可能是 API 回應格式跟預期不同：{r.text[:200]}"}
        if r.status_code == 401:
            return {"ok": False, "detail": "HTTP 401 未授權——金鑰本身無效（打錯、過期，或還沒審核通過）"}
        if r.status_code == 403:
            return {"ok": False, "detail": "HTTP 403 禁止存取——金鑰有效但沒有這個資源的權限，或額度已用完"}
        if r.status_code == 429:
            return {"ok": False, "detail": "HTTP 429 請求過於頻繁——額度限制，稍後再試"}
        return {"ok": False, "detail": f"HTTP {r.status_code}：{r.text[:200]}"}
    except Exception as e:
        return {"ok": False, "detail": f"連線本身失敗：{e}"}
