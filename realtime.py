"""盤中即時報價（官方來源優先）。

來源順序：
  1. 證交所「基本市況報導網站」MIS（mis.twse.com.tw getStockInfo）——上市與上櫃都走這支，官方盤中即時成交價
  2. 富果 Fugle 即時行情 API（需 FUGLE_API_KEY；富邦證券旗下授權行情商）——MIS 抓不到時備援
都抓不到就回 None，由呼叫端明確告知「抓不到」，不用舊資料假裝即時。

盤中（09:00–13:35 台北時間）每 5 分鐘由 app.job_intraday_snapshot() 把掃描池全市場快照存進資料庫
meta["intraday_snapshot"]，個股頁另外即時查單一檔（10 秒快取）。
"""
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


def fetch_mis(pairs: Iterable[tuple], workers: int = 3) -> Dict[str, Dict]:
    """pairs: [(code, market)]。回傳 {code: quote}。每批 50 檔、最多 3 條並行，失敗的批次重試一次。"""
    chans: List[str] = []
    for code, mk in pairs:
        chans += _ex_ch(code, mk)
    parts = [chans[i:i + BATCH] for i in range(0, len(chans), BATCH)]
    out: Dict[str, Dict] = {}
    if len(parts) <= 1:
        for p_ in parts:
            out.update(_fetch_batch(p_))
        return out
    from concurrent.futures import ThreadPoolExecutor
    _get_session()                                   # 先建好 session，避免並行時重複建立
    with ThreadPoolExecutor(max_workers=workers) as ex:
        for res in ex.map(_fetch_batch, parts):
            out.update(res)
    return out


def fetch_fugle(code: str) -> Optional[Dict]:
    key = os.getenv("FUGLE_API_KEY", "")
    if not key:
        return None
    try:
        r = requests.get(f"{FUGLE_BASE}/stock/intraday/quote/{code}", headers={"X-API-KEY": key}, timeout=(3, 6))
        _stats["fugle_last_status"] = r.status_code
        if r.status_code != 200:
            return None
        j = r.json()
        # 富果文件：lastPrice／change 是「最後一筆成交價（含試撮）」，isTrial=true 表示目前在試撮階段。
        # 試撮價不是成交價：試撮中只收 lastTrade（真正最後一筆成交），沒有就當作尚無成交（2026-12-08）
        if j.get("isTrial"):
            price = _num((j.get("lastTrade") or {}).get("price")) if isinstance(j.get("lastTrade"), dict) else None
        else:
            price = _num(j.get("lastPrice")) or _num(j.get("closePrice"))
        if not price:
            return None
        prev = _num(j.get("previousClose")) or _num(j.get("referencePrice"))
        d = j.get("date")
        tm = None
        if j.get("lastUpdated"):
            try:
                _dt = datetime.fromtimestamp(int(j["lastUpdated"]) / 1e6, TZ)
                tm = _dt.strftime("%H:%M:%S")
                d = d or _dt.strftime("%Y-%m-%d")      # 沒帶日期時用最後更新時間推日期（不再留空被當成今天）
            except Exception:
                tm = None
        _stats["fugle_ok"] += 1
        return {"code": code, "name": j.get("name"), "market": None, "price": price, "prev_close": prev,
                "open": _num(j.get("openPrice")), "high": _num(j.get("highPrice")), "low": _num(j.get("lowPrice")),
                "volume_lots": (j.get("total") or {}).get("tradeVolume"),
                "time": tm, "date": d, "source": "富果 Fugle（備援）",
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


FUGLE_SNAP_MAX = 15        # 每輪快照最多用富果補幾檔（免費方案每分鐘 60 次，留給指數與單檔報價）
_FUGLE_GAP = 1.5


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
    """備援列的昨收必須等於官方上一交易日收盤價；對不上（代號對錯、資料錯）整列不收。官方沒有這檔就不擋。"""
    oc = off_prev.get(code)
    if not oc:
        return True
    check["checked"] += 1
    pv = q.get("prev_close")
    if pv is None:
        return True          # 備援來源已自己判斷昨收不可靠而留空（例如除權息）：價格照收，漲跌不算
    if abs(pv - oc) < 0.005:
        return True
    check["bad"] += 1
    return False


def _fugle_fill(universe, pairs, quotes, yq, today, hm, deadline, off_prev) -> Dict[str, Dict]:
    if not os.getenv("FUGLE_API_KEY") or not (9 * 60 <= hm < 14 * 60) or FUGLE_SNAP_MAX <= 0:
        return {}
    left = [c for c, _m in pairs if (quotes.get(c) or {}).get("date") != today and c not in yq]
    if not left:
        return {}
    vol = {s.get("code"): (s.get("volume_lots") or 0) for s in universe}
    mk = dict(pairs)
    left.sort(key=lambda c: -(vol.get(c) or 0))
    out, chk = {}, {"checked": 0, "bad": 0}
    for c in left[:FUGLE_SNAP_MAX]:
        if time.time() > deadline - 8:
            break
        q = fetch_fugle(c)
        if _stats.get("fugle_last_status") == 429:
            logger.warning("snapshot：富果回 429（超過每分鐘次數），這一輪停止用富果補")
            break
        if (q and q.get("date") == today and q.get("price") and _trade_time_ok(q.get("time"))
                and _prev_ok(c, q, off_prev, chk)):
            q["market"] = mk.get(c)
            q["volume_lots"] = int(q["volume_lots"]) if isinstance(q.get("volume_lots"), (int, float)) else None
            out[c] = q
        time.sleep(_FUGLE_GAP)
    if chk["bad"]:
        logger.warning(f"snapshot：富果昨收與官方不符 {chk['bad']}/{chk['checked']} 檔，那幾檔不採用")
    return out


def snapshot(universe: List[Dict]) -> Dict:
    """對掃描池全部代號抓一次 MIS，回傳可存資料庫的快照（含廣度、指數、完整度）。"""
    pairs = [(s["code"], s.get("market")) for s in universe if s.get("code")]
    t0 = time.time()
    _skipped0 = _mis_breaker_open()                  # 這一輪一開始 MIS 就在暫停中（沒送請求，不是又被拒一次）
    quotes = fetch_mis(pairs)
    _today0 = now_tpe().strftime("%Y-%m-%d")
    n_mis = len(quotes)
    n_mis_today = sum(1 for q in quotes.values() if q.get("date") == _today0)
    # 2026-12-08 站主核准（同日要求無縫銜接）：盤中只要 MIS 這一輪有代號沒回或不是今天，同一輪就用 Yahoo 股市補那幾檔；
    # MIS 斷路中（_skipped0）時 fetch_mis 不送請求、立即返回，直接由 Yahoo 補全部。下一輪 MIS 恢復就自動回到 MIS。
    # 只補畫面顯示用的盤中快照；收盤定案（13:30 之後）不補，定案日 K 只收 MIS（見 scheduled_jobs._take_snapshot）
    # 指數先抓（比 Yahoo 補個股重要），Yahoo 用剩下的時間（Claude 審查 12/08：整輪不可超過 5 分鐘排程間隔）
    indices = fetch_indices()
    yahoo_n = 0
    yq: Dict[str, Dict] = {}
    _hm = now_tpe().hour * 60 + now_tpe().minute
    _deadline = t0 + 230                     # 留餘裕給最後一個請求逾時與後續工作（會員到價檢查）
    _gap = any((quotes.get(c) or {}).get("date") != _today0 for c, _m in pairs)
    # 收盤後（13:30～13:55 那幾輪）MIS 若沒回，畫面一樣用 Yahoo 補收盤價（只供顯示；定案日 K 仍只收 MIS）
    _off_prev = _official_prev_closes(universe, _today0)
    _check = {"checked": 0, "bad": 0}
    if pairs and _gap and 9 * 60 <= _hm < 14 * 60 and time.time() < _deadline - 20:
        try:
            import yahoo_quotes
            # 代號連同市場一起傳：只收同市場的 Yahoo 列（Codex 12/08 第 3 輪）
            _need = {c: _m for c, _m in pairs if (quotes.get(c) or {}).get("date") != _today0}
            for c, q in yahoo_quotes.fetch_market(_need, _today0, deadline=_deadline).items():
                if (yahoo_quotes.usable(q, _today0) and _need.get(c) in (None, "", q.get("market"))   # 只收今天有成交、同市場的
                        and _trade_time_ok(q.get("time")) and _prev_ok(c, q, _off_prev, _check)):
                    yq[c] = q
            # 整批核對：昨收跟官方日行情對不上的比例過高，代表這一輪 Yahoo 資料不可靠，整批不用（寧缺勿錯）
            if _check["checked"] >= 20 and _check["bad"] * 20 > _check["checked"]:
                logger.warning(f"snapshot：Yahoo 昨收與官方不符 {_check['bad']}/{_check['checked']}，這一輪 Yahoo 整批不採用")
                yq = {}
            yahoo_n = len(yq)
        except Exception as e:
            logger.warning(f"snapshot：Yahoo 備援失敗 {e}")
    # 第三層：富果（免費方案每分鐘 60 次，與指數、單檔報價共用）：MIS、Yahoo 都沒補到的，依成交量由大到小補少數幾檔
    fq = _fugle_fill(universe, pairs, quotes, yq, _today0, _hm, _deadline, _off_prev)
    _slim = lambda q: [q["price"], q["prev_close"], q["volume_lots"], q["time"], q["date"],
                       q.get("limit_up"), q.get("limit_down"), q.get("open"), q.get("high"), q.get("low")]
    # quotes 只放 MIS（官方）；Yahoo 補的另放 quotes_yahoo。讀快照的程式預設只看到官方報價，
    # 只有明確選擇的盤中畫面（stock_universe.build_live_universe(include_backup=True)）才合併 Yahoo（Claude 審查 12/08）
    slim = {c: _slim(q) for c, q in quotes.items()}
    slim_y = {c: _slim(q) for c, q in yq.items()}
    slim_f = {c: _slim(q) for c, q in fq.items()}
    quotes = {**quotes, **yq, **fq}                # 以下廣度、涵蓋率是畫面顯示用，含 Yahoo 補的（另有 n_yahoo 標示）
    _etf = {s["code"] for s in universe if s.get("is_etf")}
    _req = {c for c, _m in pairs}
    # 廣度與涵蓋率用同一份要求清單（不在要求清單的回應列不算進漲跌家數）
    breadth = compute_breadth({c: q for c, q in quotes.items() if c in _req}, skip=_etf)
    breadth["scope"] = "股票（不含 ETF）"
    # 實際算進漲跌家數的 Yahoo 股票數（今天、有價、有昨收、非 ETF、在要求清單內），畫面據此說明（Codex 12/08 第 2 輪）
    breadth["n_yahoo"] = sum(1 for c, q in yq.items() if c in _req and c not in _etf and q.get("date") == _today0
                             and q.get("price") and q.get("prev_close"))
    breadth["n_fugle"] = sum(1 for c, q in fq.items() if c in _req and c not in _etf and q.get("price") and q.get("prev_close"))
    missing = len(pairs) - len(quotes)          # 來源根本沒回（不同於「有回但沒成交」）
    # 2026-12-03（MIS 限流事件）：股票涵蓋率＝要求的股票（不含 ETF、代號去重）中，取得「今天」且狀態明確的比例：
    # 能判定漲跌（有成交價與昨收），或確認今日未成交（無成交價且來源明確回報成交量 0，見 parse_mis_row 的 vol_zero）。日期不是今天、缺量、有量缺價、缺昨收等
    # 無法判定的列都不算；不在要求清單的回應列不算（涵蓋率不會超過 100%）。無條件捨去到萬分位，不會四捨五入跨過門檻。
    _today = now_tpe().strftime("%Y-%m-%d")
    _req_stk = {c for c, _m in pairs if c not in _etf}

    def _known(q):
        if not q or q.get("date") != _today:
            return False
        if q.get("price") and q.get("prev_close"):
            return True
        return not q.get("price") and q.get("vol_zero") is True
    n_stk = len(_req_stk)
    n_req_ok = sum(1 for c in _req if c in quotes)   # 要求清單內有回應的檔數（不在清單的回應列不算）
    n_cov = sum(1 for c in _req_stk if _known(quotes.get(c)))
    return {"at": time.time(), "n_req": len(pairs), "n_ok": len(quotes), "n_missing": missing,
            "secs": round(time.time() - t0, 1), "quotes": slim, "quotes_yahoo": slim_y, "quotes_fugle": slim_f, "breadth": breadth,
            "indices": indices,
            "completeness": round(len(quotes) / len(pairs), 4) if pairs else None,
            "n_stock_req": n_stk, "n_stock_today": n_cov, "n_req_ok": n_req_ok,
            "n_mis": n_mis, "n_mis_today": n_mis_today, "n_yahoo": yahoo_n, "n_fugle": len(fq), "mis_skipped": _skipped0,
            "backup_check": _check,
            "coverage": math.floor(n_cov * 10000 / n_stk) / 10000 if n_stk else None}


SNAP_FULL = 0.9          # 涵蓋率至少九成才算「完整」快照


def snap_quality(snap: Optional[Dict]):
    """快照的涵蓋率：新版快照（有 n_stock_req）用 coverage（今天的股票報價比例；分母為 0 時是 None＝未知）；
    舊快照沒有這些欄位就退回 completeness（回應率，僅供相容顯示）；都沒有回 None。"""
    if not snap:
        return None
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
