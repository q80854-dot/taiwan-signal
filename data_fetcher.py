"""
data_fetcher.py v2.2
修正：
★ TWII 改用 TWSE 官方 API（不依賴 yfinance ticker）
★ TPEX 官方網頁備援（12/26 起正常驗證憑證、不偽裝瀏覽器）
★ 黃金改用 GC=F + CoinGecko 備援
★ yfinance download 格式修正
★ 快取 5 分鐘更新
"""
import math
import time, gc, logging, requests, warnings, threading
from datetime import date, datetime, timezone, timedelta
from typing import Optional, Dict, List, Any

warnings.filterwarnings("ignore", message=".*SSL.*")
logger = logging.getLogger(__name__)

try:
    import yfinance as yf
    YFINANCE_OK = True
except ImportError:
    YFINANCE_OK = False

import time as _time_mod
import threading as _threading_mod
import re as _re_mod

# ★ 2026-10-15 Yahoo 熔斷器：production 實測 Yahoo 偶發回 401（Invalid Crumb）或連線逾時，
# yfinance 內部會反覆重試、每次卡數秒到數十秒，讓個股研究頁一路拖到二十幾秒、前端等不到就中斷。
# 這裡在短時間內連續失敗時「跳過 Yahoo、直接用資料庫既有日K快取」，冷卻一段時間後再試一次。
# 目的：來源暫時不穩時，頁面仍然快速回應且照常顯示（K線退回快取、其餘 DB 區塊完全不受影響），
# 不會顯示錯誤數字——只是最新一根可能晚一點，freshness 會如實標示。
_YF_CB = {"fails": 0, "until": 0.0, "lock": _threading_mod.Lock()}
_YF_FAIL_THRESHOLD = 3          # 連續失敗幾次就跳閘
_YF_COOLDOWN = 180              # 跳閘後冷卻秒數（之後放行一次探測）


def yahoo_circuit_open() -> bool:
    """熔斷是否開啟中（True＝目前跳過 Yahoo）。"""
    return _time_mod.time() < _YF_CB["until"]


def _yf_is_down_err(e) -> bool:
    s = str(e).lower()
    return any(k in s for k in ("401", "crumb", "unauthorized", "timed out", "timeout",
                                "connection", "too many requests", "429"))


_YF_STATS = {"ok": 0, "down": 0}     # 本程序累計：Yahoo 實際連線成功／連線類失敗次數（盤前報告用）
_OHLCV_MODE = {"full": 0, "incr": 0, "redo": 0, "skip": 0}   # ★ 2026-12-04：K 線抓取走整段／增量／漂移重抓／重抓失敗不寫 的次數（觀測用）


def _yf_health(ok, t0, err=None, sym=None):
    """★ 2026-11-29 資料源備援總檢查 A1：yfinance 走自己的連線（不經 requests.get），原本來源健康監測看不到
    Yahoo；這裡手動記錄，讓 Yahoo 掛掉時健檢會轉紅並告警。"""
    _YF_STATS["ok" if ok else "down"] += 1
    try:
        import source_health
        source_health.record("https://query1.finance.yahoo.com/", ok, (_time_mod.time() - t0) * 1000.0, None, err, sym)
    except Exception:
        pass


class _YfWatch:
    """包住單一 Ticker 的連線物件，記下最後一次連線類失敗後原樣交還（12/27）。
    yfinance 1.8 預設把逾時、斷線、401 吞掉只回空表，外面看起來像「這檔沒有資料」，健康紀錄因此記成連得上。
    只包這一個 Ticker，不改 yfinance 全域設定；回傳值與例外都不變。404（查無代號）視為連得上。"""

    def __init__(self, inner):
        self._inner, self.err = inner, None

    def _call(self, name, a, k):
        try:
            r = getattr(self._inner, name)(*a, **k)
        except Exception as e:
            self.err = e
            raise
        code = getattr(r, "status_code", None)
        self.err = f"HTTP {code}" if isinstance(code, int) and (code in (401, 403, 429) or code >= 500) else None
        return r

    def get(self, *a, **k):
        return self._call("get", a, k)

    def cache_get(self, *a, **k):
        return self._call("cache_get", a, k)

    def __getattr__(self, name):
        return getattr(self._inner, name)


def _yf_trip_on_empty() -> bool:
    """「空表其實是連線失敗」要不要也計入熔斷。預設關：跳閘後 3 分鐘內其餘股票會改用快取，會改變掃描讀到的 K 線，
    要站主核准才打開（環境變數 YF_TRIP_ON_EMPTY=1）。"""
    return os.environ.get("YF_TRIP_ON_EMPTY", "0") == "1"


def _yf_count_fail(e) -> None:
    with _YF_CB["lock"]:
        _YF_CB["fails"] += 1
        if _YF_CB["fails"] >= _YF_FAIL_THRESHOLD:
            _YF_CB["until"] = _time_mod.time() + _YF_COOLDOWN
            _YF_CB["fails"] = 0
            logger.warning(f"Yahoo 連續失敗，熔斷 {_YF_COOLDOWN}s（改用資料庫日K快取）：{str(e)[:120]}")


def _yf_history(sym, **kwargs):
    """包一層 yfinance history：熔斷開啟時直接回 None（呼叫端退回快取），
    失敗達門檻即跳閘冷卻；成功則清零。回傳 DataFrame 或 None。"""
    if not YFINANCE_OK:
        return None
    if yahoo_circuit_open():
        return None
    _t0 = _time_mod.time()
    try:
        t = yf.Ticker(sym)
        watch = None
        try:
            if getattr(t, "_data", None) is not None:
                watch = t._data = _YfWatch(t._data)
        except Exception:
            watch = None                 # 觀察用的包裝裝不上去就照原樣抓，不影響資料
        h = t.history(**kwargs)
        if h is not None and not h.empty:
            with _YF_CB["lock"]:
                _YF_CB["fails"] = 0
            _yf_health(True, _t0, None, sym)
            return h
        err = watch.err if watch is not None else None     # 空表：看最後一次連線是不是失敗
        _yf_health(err is None, _t0, err, sym)
        if err is not None and _yf_trip_on_empty():
            _yf_count_fail(err)
        return h
    except Exception as e:
        # 只把「連線類」錯誤記為連不上；個股無資料等不代表 Yahoo 掛掉，記為可達，避免誤報
        _yf_health(not _yf_is_down_err(e), _t0, e, sym)
        if _yf_is_down_err(e):
            _yf_count_fail(e)
        raise

import os
from config import TIMEFRAMES, SYSTEM, CIRCUIT_BREAKER as CB, TW_MARKET_HOLIDAYS

FUBON_API_KEY = os.getenv("FUBON_API_KEY", "")
FUGLE_API_KEY = os.getenv("FUGLE_API_KEY", "")
FUBON_PUBLIC_BASE = "https://api.fugle.tw/marketdata/v1.0"
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; TaiwanSignal/1.0)", "Accept": "application/json"}   # 12/26：誠實標示身分

# ★ 新增：2026-08-31——富果（富邦子公司）行情 API，用來取代常被雲端主機 IP
# 擋掉的 TWSE/TPEX 官方網頁爬蟲。這是需要金鑰的商用 API，走的是完全不同的
# 網路路徑/驗證方式，不會有「Render 雲端 IP 被反爬蟲擋掉」這種問題。
# 金鑰已確認在 Render 環境變數設定且有效（/api/diagnostics 驗證過）。
def _fetch_fugle_index(symbol: str) -> Optional[Dict]:
    """富果 API 抓單一指數（TAIEX=加權指數 / TPEx=上櫃指數）"""
    if not FUGLE_API_KEY:
        return None
    try:
        try:
            import realtime as _rt
            if not _rt.fugle_take(0):   # 與個股報價共用每分鐘額度：先查再記，滿了就不送（Codex 12/08 第 8 輪）
                logger.info(f"富果指數 {symbol}：本分鐘額度已滿，改用其他來源")
                return None
        except Exception:
            pass
        r = requests.get(
            f"{FUBON_PUBLIC_BASE}/stock/intraday/quote/{symbol}",
            headers={**HEADERS, "X-API-KEY": FUGLE_API_KEY},
            timeout=8,
        )
        if r.status_code == 200:
            d  = r.json()
            p  = float(d.get("closePrice", 0) or d.get("lastPrice", 0) or 0)
            pv = float(d.get("previousClose", 0) or 0)
            if p > 0:
                return {"price": round(p,2), "prev": round(pv,2) if pv else round(p,2),
                        "chg": round((p-pv)/pv*100,2) if pv else 0,
                        "chg_pt": round(p-pv,2) if pv else 0,
                        "source": "fugle",
                        # 2026-12-02：附上行情日期（只給畫面對齊用；掃描只讀 price/chg，不受影響）
                        "date": str(d.get("date") or "")[:10] or None, "prev_known": bool(pv)}
            # 2026-12-03（Render 日誌）：盤前（約 07:30～09:00）指數還沒有成交價、只有昨收，屬正常狀態，
            # 每 8 分鐘一則 WARNING 會淹沒真正的警告；有昨收時只記 INFO，連昨收都沒有才是異常
            # 只有「盤前（台北 09:00 前）＋有昨收＋成交價欄位根本沒給」才降級；盤中缺價或價格是負數照樣警告（Codex 審查）
            _now_tw = datetime.now(timezone(timedelta(hours=8)))
            _preopen = (pv > 0 and _now_tw.strftime("%H:%M") < "09:00"
                        and d.get("closePrice") in (None, "", 0) and d.get("lastPrice") in (None, "", 0))
            (logger.info if _preopen else logger.warning)(
                f"Fugle {symbol}: HTTP 200 但{'尚無成交價（盤前，只有昨收）' if _preopen else '無有效價格欄位'} - {r.text[:200]}")
        else:
            logger.warning(f"Fugle {symbol}: HTTP {r.status_code} - {r.text[:200]}")
    except Exception as e:
        logger.warning(f"Fugle {symbol}: {e}")
    return None

# ══ 快取 ══
_cache: Dict = {}
# ★ 修正：2026-09-03——這個記憶體內快取字典原本沒有任何容量上限，也沒有主動
# 清除機制：get 只是「過期就當沒快取」，過期的項目本身仍然留在 dict 裡佔記憶體，
# 從來不會被移除。fetch_ohlcv() 每一檔股票、每個時間週期都會存一筆（key 是
# f"ohlcv_{ticker}_{tf_key}"），TTL 又設到 3600 秒（見 config.SYSTEM["cache_ttl_sec"]）。
# 全市場單次掃描就有 1000+ 檔，且掃描期間常常會手動重複觸發測試，導致這個字典
# 在一小時內持續疊加、從未被清空。Render 這個方案只有 512MB 記憶體，實測發現
# 掃描進行到一半（batch 12/18）時 Render 平台自己把 instance 重啟了（沒有對應的
# 新 deploy），高度懷疑就是這個無上限的記憶體內快取把常駐記憶體撐爆、被平台判定
# 記憶體超限而強制重啟，導致掃描被腰斬、當次訊號完全無法推播到 Telegram。
# 這裡加上簡單的容量上限（超過就砍掉最舊的項目），並且提供 _cache_clear_all()
# 讓每次全市場掃描開始前主動清空一次，避免同一小時內重複手動觸發掃描時繼續疊加。
_CACHE_MAX_ENTRIES = 400
# ★ 修正：2026-09-03——scanner.py 把單檔序列掃描改成同一批次內最多 4 檔並行後，
# 這個模組層級的 _cache dict 會被多個執行緒同時讀寫。單純的 `_cache[key] = ...`
# 賦值在 CPython 的 GIL 保護下不會壞掉，但下面的容量上限清除邏輯（排序、逐一
# pop）不是原子操作，多個執行緒同時觸發清除時可能互相干擾（不會 crash，因為
# pop 有預設值，但可能清得比預期多或少）。加一個鎖只包住清除這段，平常寫入
# 不用等鎖，只有真的超過上限時才需要互斥。
_cache_lock = threading.Lock()

def _cache_get(key, ttl):
    e = _cache.get(key)
    return e["data"] if e and time.time()-e["ts"]<ttl else None

def _cache_set(key, data, extra: Optional[Dict] = None):
    # extra：和資料一起放進同一個快取項目的附帶資訊（一次指定，讀的人不會拿到資料與附帶資訊不同步的狀態）
    _cache[key] = {"data": data, "ts": time.time(), **(extra or {})}
    if len(_cache) > _CACHE_MAX_ENTRIES:
        with _cache_lock:
            if len(_cache) > _CACHE_MAX_ENTRIES:
                # 2026-10-05：掃描時每檔股票塞 3 筆 K 線快取，會把『三大法人、大盤、營收』等小而貴的全市場資料
                # 擠出去（造成法人資料每隔約 130 檔就被迫重抓一次）。先只淘汰 K 線快取，其他資料盡量保留。
                # ★ 2026-12-04 SWE #22：先取快照再排序（原本「k in _cache 再讀 _cache[k]」兩步之間別的執行緒可能剛好刪掉 → KeyError）
                extra = len(_cache) - _CACHE_MAX_ENTRIES
                _ts = lambda kv: (kv[1] or {}).get("ts", 0) if isinstance(kv[1], dict) else 0
                ks = [k for k, _ in sorted((kv for kv in list(_cache.items()) if str(kv[0]).startswith("ohlcv_")), key=_ts)[:extra]]
                for k in ks:
                    _cache.pop(k, None)
                extra = len(_cache) - _CACHE_MAX_ENTRIES
                if extra > 0:
                    for k, _ in sorted(list(_cache.items()), key=_ts)[:extra]:
                        _cache.pop(k, None)
    return data

def _cache_clear(key):
    _cache.pop(key, None)

# ★ 2026-12-03 速度稽核：同一份資料過期時，原本每個同時進來的請求都各自去抓外部 API（一波好幾個請求一起卡
# 十幾秒）。_sf_lock(key) 讓同一份資料同一時間只有一個在抓，其他請求等它抓完直接讀快取。
_sf_locks: Dict[str, threading.Lock] = {}
_sf_guard = threading.Lock()


def _sf_lock(key: str) -> threading.Lock:
    with _sf_guard:
        lk = _sf_locks.get(key)
        if lk is None:
            lk = _sf_locks[key] = threading.Lock()
        return lk


class _sf_hold:
    """有上限的等待：拿不到鎖超過 timeout 秒（前一個抓取卡住）就不再等，自己抓一次（原本的行為），
    不讓所有請求無限期排在一個卡住的抓取後面。"""
    def __init__(self, key: str, timeout: float = 45.0):
        self._lk, self._t, self._held = _sf_lock(key), timeout, False

    def __enter__(self):
        self._held = self._lk.acquire(timeout=self._t)
        if not self._held:
            logger.warning(f"single-flight 等待逾時 {self._t:.0f} 秒，改為自行抓取")
        return self._held

    def __exit__(self, *exc):
        if self._held:
            self._lk.release()
        return False


def _offhours_tpe() -> bool:
    """週末或台北 22:00～07:30（與 app._offhours_skip 同一定義）。"""
    now = datetime.now(timezone(timedelta(hours=8)))
    return now.weekday() >= 5 or now.hour >= 22 or (now.hour * 60 + now.minute) < 7 * 60 + 30


def _cache_clear_all():
    """在每次全市場掃描開始前呼叫，避免記憶體內快取跨多次掃描無限累積。"""
    n = len(_cache)
    # 首頁加權指數走勢（純顯示、逐月抓最多 24 個請求）不參與掃描，保留下來，免得每次掃描開始後首頁冷抓十幾秒
    # ★ 2026-12-05：外資買賣超金額（一天公布一次、讀取時會核對日期與 1 小時期限）也保留——原本每次掃描開始都被清掉，
    # 掃描期間「資料更新狀態」顯示「無」、補抓前若剛好檢查會被當成落後（實測 06:00／08:20／18:30／22:00 都出現）。
    keep = {k: v for k, v in list(_cache.items())
            if str(k).startswith(("twse_index_ohlc_", "twse_idx_m_")) or k in ("foreign_total", "tpex_index")}
    _cache.clear()
    _cache.update(keep)
    # ★ 新增：2026-09-18——單獨清空 _cache 字典本身省下的記憶體有限（字典
    # 上限只有 400 筆），真正的風險是掃描期間大量 yfinance/pandas DataFrame
    # 物件產生的 CPython 記憶體碎片化（詳見 app.py job_pre_scan_restart() 的
    # 說明，那才是治本作法）。這裡加一次 gc.collect() 純粹是低成本的順手優化
    # ——能回收掉已經沒有任何參照、但還沒被 CPython 世代回收器排到的物件，
    # 不會讓 glibc 把記憶體還給作業系統，所以不能單靠這個解決 OOM 問題。
    gc.collect()
    if n:
        logger.info(f"記憶體快取已清空（原有 {n} 筆，釋放記憶體）")

# ════════════════════════════════════════════════
# 台股加權指數（TWSE 官方 API 為主）
# ════════════════════════════════════════════════
def _twii_date_ok(d: Optional[str]) -> bool:
    """備用來源的加權指數是不是「現在應該有」的那個交易日（09:05 起要今天，之前是前一交易日）。
    沒帶日期＝無法核對，不算；休市表無法確定時不判斷（照原本採用）。"""
    try:
        import freshness
        want = freshness.expected_date("09:05", holiday=freshness._holiday_strict)
    except Exception as e:
        logger.warning(f"TWII 備用來源日期無法核對（休市表：{type(e).__name__}）")
        return True
    return bool(d) and str(d) >= want


def _fetch_twii() -> Optional[Dict]:
    """TWSE 官方 API 抓加權指數（不依賴 yfinance）。
    ★ 2026-12-28（站主核准，第 10 項）：備用來源要核對日期。不是最新交易日就試下一個來源；都不是時回最近的一筆並標
    stale=True（點位與日期照實保留給畫面標示），大盤狀態、情緒分數與熔斷一律當成資料缺失，不拿前一天的漲跌當今天。"""
    old = None                                # 日期落後的備用結果（取日期最新的一筆）

    # ★ 修正：2026-08-31——加權指數合理值域原本寫死 5000~30000，
    # 但台股大盤已漲破 45000 點，導致三個來源全部被這道檢查擋掉，
    # 前端才會一直顯示「—」。放寬為 3000~150000 並留大量緩衝空間。
    TWII_MIN, TWII_MAX = 3000, 150000

    # 方法零：富果 API（TAIEX，需金鑰，走商用 API 不受雲端 IP 反爬蟲限制，優先嘗試）
    # ★ 修正：2026-08-31——symbolId 原本猜 "TAIEX" 被富果 API 回 404，
    # 改用富果自家網站確認過的正確代碼 IX0001（發行量加權股價指數）。
    fg = _fetch_fugle_index("IX0001")
    # 2026-12-06 W08：富果沒有昨收時漲跌幅只是佔位的 0%，改試下面的官方／Yahoo 來源
    if fg and TWII_MIN < fg["price"] < TWII_MAX and fg.get("prev_known") is not False:
        logger.info(f"TWII 富果: {fg['price']:.0f}（{fg['chg']:+.2f}%）")
        fg["source"] = "fugle"
        return fg

    # 方法一：TWSE 大盤指數歷史（主機失敗改用證交所備用主機，見 twse_http；方法二在主機冷卻中略過）
    try:
        today = (datetime.now(timezone.utc) + timedelta(hours=8)).strftime("%Y%m%d")  # 台北日期（主機為 UTC）
        url   = f"https://www.twse.com.tw/indicesReport/MI_5MINS_HIST?response=json&date={today}"
        r = twse_http.get(url, headers=HEADERS, timeout=10)
        if r.status_code == 200:
            d    = r.json()
            rows = d.get("data") or []
            _blank = not rows
            if len(rows) < 2:
                # 每月第一個交易日當月只有一列、沒有昨收：補抓上個月最後一天當昨收（原本這天這條路徑一定失敗）
                # 1/2（站主核准 OWNER-0102-TWII-MONTH）：開盤前當月還沒有任何一列，改用上個月最後兩天；日期照樣要通過 _twii_date_ok
                try:
                    _first = (datetime.now(timezone.utc) + timedelta(hours=8)).replace(day=1)
                    _pm = (_first - timedelta(days=1)).strftime("%Y%m01")
                    _rp = twse_http.get(f"https://www.twse.com.tw/indicesReport/MI_5MINS_HIST?response=json&date={_pm}",
                                        headers=HEADERS, timeout=10)
                    if _rp.status_code == 200:
                        _prow = (_rp.json().get("data") or [])
                        if _prow:
                            rows = _prow[-(2 - len(rows)):] + rows
                except Exception as _e:
                    logger.warning(f"TWII TWSE method1 補上月：{_e}")
            if rows and len(rows) >= 2:
                last  = rows[-1];   prev = rows[-2]
                p  = float(str(last[-1]).replace(",", ""))
                pv = float(str(prev[-1]).replace(",", ""))
                if TWII_MIN < p < TWII_MAX:
                    logger.info(f"TWII TWSE: {p:.0f}（{(p-pv)/pv*100:+.2f}%）")
                    _rd = str(last[0]).strip().split("/")
                    _dt = (f"{int(_rd[0]) + 1911}-{int(_rd[1]):02d}-{int(_rd[2]):02d}" if len(_rd) == 3 and all(x.isdigit() for x in _rd) else None)
                    res = {"price": round(p,2), "prev": round(pv,2),
                           "chg": round((p-pv)/pv*100,2), "chg_pt": round(p-pv,2),
                           "source": "twse_official", "date": _dt}
                    if _twii_date_ok(_dt):
                        return res
                    old = None if _blank else res               # 月中當月檔是空的＝來源異常：上個月的點位太舊，不拿來顯示
    except Exception as e:
        logger.warning(f"TWII TWSE method1: {e}")

    # 方法二（FMNAV）已移除（12/16 系統審查）：只有點位、沒有昨收，11/29 B8 起本來就不採用，
    # 卻每次前兩個方法失敗時白打一個請求（最多 10 秒逾時）。直接試下一個有昨收的來源。

    # 方法三：yfinance 多個 period 嘗試
    if YFINANCE_OK:
        for period in ["3mo", "6mo", "1y"]:
            try:
                # 2026-12-03 資料來源稽核：改走有熔斷與健康紀錄的 _yf_history（原本直接呼叫，Yahoo 掛掉時每次都卡）
                h = _yf_history("^TWII", period=period, interval="1d")
                if h is None and yahoo_circuit_open():
                    break
                if h is not None and not h.empty and len(h) >= 2:
                    close_col = h["Close"]
                    p  = float(close_col.iloc[-1])
                    pv = float(close_col.iloc[-2])
                    if TWII_MIN < p < TWII_MAX:
                        logger.info(f"TWII yfinance({period}): {p:.0f}")
                        try:
                            _dt = h.index[-1].strftime("%Y-%m-%d")
                        except Exception:
                            _dt = None
                        res = {"price": round(p,2), "prev": round(pv,2),
                               "chg": round((p-pv)/pv*100,2), "chg_pt": round(p-pv,2),
                               "source": f"yfinance_{period}", "date": _dt}
                        if _twii_date_ok(_dt):
                            return res
                        if old is None or (_dt or "") > (old.get("date") or ""):
                            old = res
                        break                 # 同一個來源換期間，最後一天還是同一天
                time.sleep(0.3)
            except Exception as e:
                logger.warning(f"TWII yfinance {period}: {e}")

    if old:
        logger.warning(f"TWII 備用來源只有 {old.get('date') or '日期不明'} 的資料，不當成今天的大盤")
        return {**old, "stale": True}
    logger.error("TWII 所有來源均失敗，使用預設值")
    return {"price": 0, "prev": 0, "chg": 0, "chg_pt": 0, "source": "error"}


# ════════════════════════════════════════════════
# 大盤「中期趨勢」regime（跟下面 fetch_market_overview() 的單日情緒分數是
# 兩個不同的東西，刻意分開）
# ════════════════════════════════════════════════
# ★ 新增：2026-09-28——使用者要求重新檢查放空的收緊條件，ChatGPT/Perplexity
# 兩邊審查後一致指出：原本用「大盤單日情緒分數 < 50」當放空的市場環境總開關，
# 情緒分數本身是當天漲跌/VIX/外資/融資幾個「當日」數字加總（見下面
# fetch_market_overview()），非常容易把單一交易日的下跌誤判成「空頭市場」，
# 隔天大盤 V 型反轉，昨天才因為情緒分數<50被放行的空單，今天可能直接軋損。
# 兩邊都建議拆成「中期趨勢(regime)」跟「短期急跌(shock)」兩個獨立變數，
# 不要只靠單日分數決定要不要放空——這裡新增的是前者：用大盤真正的多日
# 價格趨勢（20日均線 vs 60日均線、60日均線斜率）判斷「現在是不是處於
# 中期空頭格局」，而不是看今天單一一天的漲跌。這個函式回傳的 regime 會在
# signal_engine.generate_signal_tw() 被當成放空的「第一層 Market Regime
# Gate」——先問「現在這個大盤環境允不允許放空」，答案不是的話，不管個股
# 分數多高、ADX多強，都不放行，不讓個股層級的訊號把它救回來（分層 gate
# 架構，避免市場環境判斷跟個股訊號判斷混在同一個加總分數裡互相稀釋）。
def _twse_index_daily_closes(months: int = 5) -> list:
    """用 TWSE 官方「加權指數歷史」MI_5MINS_HIST 取最近 months 個月的『每日收盤』
    （不依賴 yfinance）。回傳依日期由舊到新的 float 收盤清單；失敗回 []。
    欄位：row[0]=民國年月日、row[4]=收盤指數（與 analysis_foreign._taiex_month 同一來源與解析）。"""
    pts = dict(_twse_index_daily_points(months))
    if _index_gap(sorted(pts), months):
        # 2026-12-29（站主核准）：均線要用到的月份缺一個月時，60 日均線會拿不相連的日子平均。先向證交所補問缺的月份，
        # 還是缺就回空清單，由呼叫端改用備援來源；不拿有缺口的序列判斷多空。
        for ym in _index_gap(sorted(pts), months)[:2]:
            pts.update({d: v[3] for d, v in _twse_index_month(ym).items()})
        if gap := _index_gap(sorted(pts), months):
            logger.warning(f"加權指數日收盤缺 {'、'.join(gap)}，改用備援來源判斷大盤中期趨勢")
            return []
    return [pts[d] for d in sorted(pts)]


def _index_gap(days: list, months: int) -> list:
    """最近 65 個交易日（60 日均線與 5 日斜率要用的範圍）裡，整個月都沒有資料的月份（YYYYMM）。
    本月還沒有任何一個已收盤的交易日（例如月初連假）不算缺。"""
    if len(days) < 65:
        return []
    now = datetime.now(timezone.utc) + timedelta(hours=8)
    first, this = days[-65][:7].replace("-", ""), f"{now:%Y%m}"
    out = [m for m in _index_missing_months([(d,) for d in days], months) if m > first]
    if this in out:
        try:
            import freshness
            if all(d.weekday() > 4 or freshness._holiday_strict(d) for d in (now.replace(day=i) for i in range(1, now.day))):
                out.remove(this)
        except Exception as e:
            logger.warning(f"本月有沒有交易日無法確定（休市表：{type(e).__name__}），本月當成缺資料")
    return out


_INDEX_MONTH_BUCKETS = (1, 2, 3, 6, 12, 14, 24)


def index_months_bucket(months) -> int:
    """★ 2026-12-03（資安稽核）：月數只允許固定幾種（取不小於要求的最小一檔），
    避免有人逐一要 1～24 個月、每種各打一次官方逐月查詢（最多約 300 次請求）。"""
    try:
        m = max(1, min(int(months), 24))
    except (TypeError, ValueError):
        m = 12
    return next(b for b in _INDEX_MONTH_BUCKETS if b >= m)


def twse_index_history(months: int = 12) -> list:
    """★ 新增：2026-10-23——總覽頁「加權指數走勢」圖用。官方 TWSE MI_5MINS_HIST
    每日開高低收，回傳 [(YYYY-MM-DD, open, high, low, close), ...] 由舊到新；30 分鐘快取，失敗回 []（不快取空值）。
    2026-10-28：加入開高低，供總覽頁加權指數卡畫日 K。"""
    months = index_months_bucket(months)
    ck = f"twse_index_ohlc_{months}_{_index_recent_yms(1)[0]}"     # 2026-12-05：鍵含本月，跨月後不沿用上個月的區間
    if c := _index_hist_cached(ck):
        return c
    with _sf_hold(ck):      # 同一個月數同時只抓一次（逐月抓、最多 24 個請求）
        if c := _index_hist_cached(ck):
            return c
        pts = _twse_index_history_build(months, ck)
        if pts:
            _INDEX_LAST_GOOD[months] = (time.time(), pts)
        return pts


# ★ 2026-12-20 載入效能：網頁請求等加權指數日線的上限。故障注入（證交所逾時）：/api/index/history 冷快取時逐月抓
# 12 個月、缺月再各補抓兩次，網頁請求要等約 12 分鐘；未登入首頁 /api/public/summary 也卡在這裡。
def _nothing_newer(last_day) -> bool:
    """手上的官方收盤資料已經到最近一個交易日（之後只有休市日，或今天還沒收盤）：不會有更新的，網頁不必等、也不該標成舊資料。
    1/2：週末與開盤前，快取每 30 分鐘到期，第一位開頁的人等滿 4 秒，還看到「目前無法讀取更新的」。休市與否無法確認時回 False。"""
    now = datetime.now(timezone.utc) + timedelta(hours=8)
    try:
        d = date.fromisoformat(str(last_day)[:10])
    except ValueError:
        return False
    if not 0 <= (now.date() - d).days <= 20:
        return False
    while (d := d + timedelta(days=1)) <= now.date():
        closed = market_closed_cached(d)
        if closed is None or (closed is False and not (d == now.date() and now.hour * 60 + now.minute < 810)):
            return False
    return True


_INDEX_WEB_WAIT = 4.0
_INDEX_LAST_GOOD: Dict[int, tuple] = {}      # 月數 -> (取得時間, 最近一次成功的日線)；快取過期後仍留著，給網頁沿用（照實標示）


def twse_index_history_web(months: int = 12, budget: Optional[float] = None):
    """網頁用的 twse_index_history：回傳 (日線, 沿用資訊)。
    快取新鮮 → 直接回（沿用資訊 None）。否則背景抓（同一個月數同時只抓一次），最多等 budget 秒：
    抓完回新資料；等不到而手上有上一次成功的日線 → 回那一份，沿用資訊 {"stale": True, "fetched_at": 取得時間}
    （日線每一點都帶自己的日期，最後一點就是資料日期，不會被當成今天）；什麼都沒有 → 丟 req_budget.Pending。
    不是網頁請求（排程、掃描）→ 照舊同步抓。"""
    import req_budget as _rb
    months = index_months_bucket(months)
    if not _rb.in_request():
        return twse_index_history(months), None
    ck = f"twse_index_ohlc_{months}_{_index_recent_yms(1)[0]}"
    if _index_hist_cached(ck):
        return twse_index_history(months), None      # 快取新鮮：原函式第一步就回同一份快取（不進背景池）
    lg = _index_last_good(months)
    if lg and _nothing_newer(lg[1][-1][0]) and not _index_missing_months(lg[1], months):
        _rb.kick(f"twse_index_history:{months}", lambda: twse_index_history(months))      # 官方更正照樣在背景更新
        return lg[1], None
    wait = _INDEX_WEB_WAIT if budget is None else budget
    try:
        # 手上有舊資料時，別人已排的背景抓取不再陪等（直接回舊資料）
        return _rb.run(f"twse_index_history:{months}", lambda: twse_index_history(months), wait,
                       join_budget=0.0 if lg else wait), None
    except _rb.Pending:
        if lg:
            return lg[1], {"stale": True, "fetched_at": lg[0]}
        raise


def _index_last_good(months: int):
    """最近一次成功的日線：同月數優先；沒有時用較長月數那份截取最近 months 個月（同一份官方日線）。"""
    if (lg := _INDEX_LAST_GOOD.get(months)) and lg[1]:
        return lg
    first = _index_recent_yms(months)[-1]
    first_iso = f"{first[:4]}-{first[4:]}"
    for b in sorted(k for k in _INDEX_LAST_GOOD if k > months):
        at, pts = _INDEX_LAST_GOOD[b]
        sub = [p for p in (pts or []) if str(p[0])[:7] >= first_iso]
        if sub:
            return at, sub
    return None


def _index_hist_cached(ck: str):
    """有缺月的快取項目（partial）照原本的 2 分鐘重試間隔；完整的才套用收盤後縮短規則（2026-12-08 Codex 第 3 輪）。"""
    e = _cache.get(ck)
    if not e:
        return None
    ttl = 1800 if e.get("partial") else _index_hist_ttl(e.get("data"))
    return e["data"] if time.time() - e["ts"] < ttl else None


def _index_hist_ttl(cached) -> int:
    """日線快取時間：交易日 13:30–16:00 且快取裡還沒有今天那根時縮成 5 分鐘（收盤後官方日線公布，
    總覽頁要能在幾分鐘內改用官方收盤；2026-12-08 Codex），其餘（含國定假日、颱風休市）維持 30 分鐘。只影響本月那一次請求。"""
    now = datetime.now(timezone.utc) + timedelta(hours=8)
    hm = now.hour * 60 + now.minute
    try:
        closed = _closure_reason(now) is not None
    except Exception:
        closed = False
    if now.weekday() < 5 and 810 <= hm <= 960 and not closed:
        today = now.strftime("%Y-%m-%d")
        try:
            if not cached or str(cached[-1][0])[:10] != today:
                return 300
        except Exception:
            return 300
    return 1800


_INDEX_MONTH_TTL = 12 * 3600
_INDEX_BUILD_BUDGET = 90        # 2026-12-20：顯示用日線缺月補抓的總時間上限（秒，從開始組這份日線起算）


def _index_recent_yms(months: int) -> list:
    """最近 months 個月的 YYYYMM（台北時間，新到舊；第一個是本月）。"""
    now = datetime.now(timezone.utc) + timedelta(hours=8)
    y, m = now.year, now.month
    out = []
    for _ in range(months):
        out.append(f"{y:04d}{m:02d}")
        m -= 1
        if m == 0:
            m = 12; y -= 1
    return out


def _twse_index_history_build(months: int, ck: str) -> list:
    # ★ 2026-12-05（速度）：原本每 30 分鐘快取過期後，第一位使用者要等逐月抓 14 個月（每月一次官方請求，
    # 正式站實測 7～13 秒）。已結束的月份官方數字不會再變，逐月另存 12 小時；過去月份都有存時只重抓本月。
    _t_build0 = time.time()
    yms = _index_recent_yms(months)
    past = {ym: _cache_get(f"twse_idx_m_{ym}", _INDEX_MONTH_TTL) for ym in yms[1:]}
    if all(past.values()):
        have = {}
        for got in past.values():
            have.update(got)
        have.update(_twse_index_month(yms[0]))
        pts = [(k, *have[k]) for k in sorted(have)]
    else:
        pts = _twse_index_daily_ohlc(months, pause=0.25)
    # ★ 2026-12-02（第三方複測：一年走勢少了整個 4 月，03/30 直接接 05/04）：逐月抓取某月失敗會被默默跳過。
    # 只在「顯示用」這條路徑補抓缺的月份（大盤多空判斷用的 _twse_index_daily_ohlc 不動，避免改變策略輸入）；
    # 補不到的月份記在 INDEX_HISTORY_MISSING，前端據此斷線並註明，且不做長快取。
    missing = _index_missing_months(pts, months)
    if missing:
        have = {d: (o, h, l, c) for d, o, h, l, c in pts}
        for ym in list(missing):
            if time.time() - _t_build0 > _INDEX_BUILD_BUDGET:
                break                  # 12/20：補抓總時間上限（來源卡住時原本 12 個月×2 次×逾時，約 10 分鐘）；缺的月份照實標缺、2 分鐘後再補
            for _try in range(2):
                time.sleep(1.0 + _try)
                got = _twse_index_month(ym)
                if got:
                    have.update(got)
                    missing.remove(ym)
                    break
        pts = [(k, *have[k]) for k in sorted(have)]
    INDEX_HISTORY_MISSING[months] = sorted(missing)
    if not pts:
        return []
    by_month = {}
    for d, o, h, l, c in pts:
        by_month.setdefault(d[:7].replace("-", ""), {})[d] = (o, h, l, c)
    _day = (datetime.now(timezone.utc) + timedelta(hours=8)).day
    for i, ym in enumerate(yms[1:], start=1):  # 只存已結束且抓到的月份；本月與缺月不存
        if i == 1 and _day < 2:                # 上個月剛結束（每月 1 日）：官方最後一天可能還沒進來，先不存
            continue
        if ym in by_month and ym not in missing and not past.get(ym):
            _cache_set(f"twse_idx_m_{ym}", by_month[ym])
    if missing:
        _cache[ck] = {"data": pts, "ts": time.time() - 1800 + 120, "partial": True}     # 有缺月：只快取 2 分鐘，很快再補一次
        return pts
    return _cache_set(ck, pts)


INDEX_HISTORY_MISSING: dict = {}


def _index_missing_months(pts: list, months: int) -> list:
    """應有資料卻沒有任何一天的月份（YYYYMM）。本月在月初尚無交易日時不算缺。"""
    now = datetime.now(timezone.utc) + timedelta(hours=8)
    y, m = now.year, now.month
    have = {d[:7].replace("-", "") for d, *_ in pts}
    out = []
    for i in range(months):
        ym = f"{y:04d}{m:02d}"
        if ym not in have and not (i == 0 and now.day <= 5):
            out.append(ym)
        m -= 1
        if m == 0:
            m = 12; y -= 1
    return out


def _twse_index_month(ym: str) -> dict:
    """單月 MI_5MINS_HIST：{iso: (o, h, l, c)}；失敗回 {}。"""
    num = lambda v: float(str(v).replace(",", ""))
    out = {}
    try:
        r = requests.get(f"https://www.twse.com.tw/rwd/zh/TAIEX/MI_5MINS_HIST?date={ym}01&response=json",
                         headers=HEADERS, timeout=(5, 20))
        d = r.json() if r.status_code == 200 else {}
        if d.get("stat") == "OK":
            for row in d.get("data", []):
                try:
                    pa = str(row[0]).split("/")
                    out[f"{int(pa[0]) + 1911:04d}-{int(pa[1]):02d}-{int(pa[2]):02d}"] = (num(row[1]), num(row[2]), num(row[3]), num(row[4]))
                except Exception:
                    continue
    except Exception as e:
        logger.debug(f"_twse_index_month {ym}: {e}")
    return out


def twse_market_stats(months: int = 2) -> dict:
    """TWSE FMTQIK 每日市場成交資訊（上市）：{iso_date: {"value": 成交金額（元）, "shares": 成交股數, "trades": 成交筆數}}。
    30 分鐘快取，失敗回 {}（不快取空值）。"""
    months = max(1, min(int(months), 3))
    ck = f"twse_fmtqik_full_{months}"
    if c := _cache_get(ck, 1800):
        return c
    out = {}
    num = lambda v: float(str(v).replace(",", ""))
    now = datetime.now(timezone.utc) + timedelta(hours=8)
    y, m = now.year, now.month
    for _ in range(months):
        url = f"https://www.twse.com.tw/rwd/zh/afterTrading/FMTQIK?date={y:04d}{m:02d}01&response=json"
        try:
            r = requests.get(url, headers=HEADERS, timeout=(5, 20))
            d = r.json() if r.status_code == 200 else {}
            if d.get("stat") == "OK":
                for row in d.get("data", []):
                    try:
                        p = str(row[0]).split("/")
                        out[f"{int(p[0]) + 1911:04d}-{int(p[1]):02d}-{int(p[2]):02d}"] = {
                            "value": num(row[2]), "shares": num(row[1]), "trades": num(row[3])}
                    except Exception:
                        continue
        except Exception as e:
            logger.debug(f"twse_market_stats {y}{m:02d}: {e}")
        m -= 1
        if m == 0:
            m = 12; y -= 1
        time.sleep(0.25)
    if out:
        _STATS_LAST_GOOD[months] = (time.time(), out)       # 2026-12-20：網頁沿用（twse_market_stats_web）
    return _cache_set(ck, out) if out else {}


def twse_market_value(months: int = 2) -> dict:
    """2026-10-28：總覽加權指數卡「成交金額／量比」用。回傳 {iso_date: 成交金額（元）}。"""
    return {k: v["value"] for k, v in twse_market_stats(months).items()}


_STATS_WEB_WAIT = 4.0
_STATS_LAST_GOOD: Dict[int, tuple] = {}      # 月數 -> (取得時間, 最近一次成功的 FMTQIK)


def _months_held(days, months: int) -> bool:
    """最近 months 個月（含本月）每個月都有資料；只有本月可以沒有（月初第一個交易日收盤前）。"""
    now = datetime.now(timezone.utc) + timedelta(hours=8)
    have, k = {str(d)[:7] for d in days}, now.year * 12 + now.month - 1
    return all(f"{(k - i) // 12:04d}-{(k - i) % 12 + 1:02d}" in have for i in range(1, months)) and (months > 1 or bool(have))


def twse_market_stats_web(months: int = 2, budget: Optional[float] = None):
    """★ 2026-12-20 載入效能：網頁用的 twse_market_stats，回傳 (資料, 沿用資訊)，規則同 twse_index_history_web。
    故障注入：證交所逾時時 /api/market/turnover 冷快取要等約 40 秒（逐月 2 個月，每月 (5, 20) 秒逾時）。
    每一列的鍵就是交易日，沿用時日期照實可見。"""
    import req_budget as _rb
    months = max(1, min(int(months), 3))
    if not _rb.in_request():
        return twse_market_stats(months), None
    if _cache_get(f"twse_fmtqik_full_{months}", 1800):
        return twse_market_stats(months), None       # 快取新鮮：原函式第一步就回同一份快取
    lg = _STATS_LAST_GOOD.get(months)
    if lg and lg[1] and _nothing_newer(max(lg[1])) and _months_held(lg[1], months):
        _rb.kick(f"twse_market_stats:{months}", lambda: twse_market_stats(months))
        return lg[1], None
    wait = _STATS_WEB_WAIT if budget is None else budget

    try:
        return _rb.run(f"twse_market_stats:{months}", lambda: twse_market_stats(months), wait, join_budget=0.0 if lg else wait), None
    except _rb.Pending:
        if lg:
            return lg[1], {"stale": True, "fetched_at": lg[0]}
        raise


def _twse_index_daily_points(months: int = 5, pause: float = 0.0) -> list:
    """TWSE MI_5MINS_HIST 逐月抓取，回傳 [(iso_date, close)] 由舊到新。"""
    return [(d, c) for d, _o, _h, _l, c in _twse_index_daily_ohlc(months, pause)]


def _twse_index_daily_ohlc(months: int = 5, pause: float = 0.0) -> list:
    """TWSE MI_5MINS_HIST 逐月抓取，回傳 [(iso_date, open, high, low, close)] 由舊到新。
    欄位順序：日期、開盤指數、最高指數、最低指數、收盤指數。"""
    num = lambda v: float(str(v).replace(",", ""))
    out = {}
    now = datetime.now(timezone.utc) + timedelta(hours=8)
    y, m = now.year, now.month
    for _ in range(months):
        ym = f"{y:04d}{m:02d}"
        url = f"https://www.twse.com.tw/rwd/zh/TAIEX/MI_5MINS_HIST?date={ym}01&response=json"
        try:
            r = requests.get(url, headers=HEADERS, timeout=(5, 20))
            if r.status_code == 200:
                d = r.json()
                if d.get("stat") == "OK":
                    for row in d.get("data", []):
                        try:
                            parts = str(row[0]).split("/")
                            iso = f"{int(parts[0]) + 1911:04d}-{int(parts[1]):02d}-{int(parts[2]):02d}"
                            out[iso] = (num(row[1]), num(row[2]), num(row[3]), num(row[4]))
                        except Exception:
                            continue
        except Exception as e:
            logger.debug(f"_twse_index_daily_points {ym}: {e}")
        m -= 1
        if m == 0:
            m = 12; y -= 1
        if pause:
            time.sleep(pause)   # 逐月請求間稍停，避免被 TWSE 視為頻繁存取
    return [(k, *out[k]) for k in sorted(out)]


def _regime_from_closes(closes: list, source: str) -> Optional[Dict]:
    """由一串由舊到新的指數日收盤算中期趨勢 regime。不足 65 根回 None。"""
    if not closes or len(closes) < 65:
        return None
    ma20 = sum(closes[-20:]) / 20
    ma60_now = sum(closes[-60:]) / 60
    ma60_5ago = sum(closes[-65:-5]) / 60
    ma60_slope_pct = round((ma60_now - ma60_5ago) / ma60_5ago * 100, 3) if ma60_5ago else 0.0
    price = closes[-1]
    bearish_regime = bool(price < ma60_now and ma60_slope_pct < 0 and ma20 < ma60_now)
    bullish_regime = bool(price > ma60_now and ma60_slope_pct > 0 and ma20 > ma60_now)
    trend = "bearish" if bearish_regime else "bullish" if bullish_regime else "neutral"
    return {"available": True, "trend": trend, "ma20": round(ma20, 1), "ma60": round(ma60_now, 1),
            "ma60_slope_pct": ma60_slope_pct, "price": round(price, 1),
            "bearish_regime": bearish_regime, "source": source}


_REGIME_FAIL_TTL = 300        # 大盤中期趨勢抓不到時，隔多久再試（原本和成功一樣記 1 小時）


def fetch_market_regime() -> Dict:
    """回傳大盤中期趨勢 regime，只依賴多日價格資料，不受單日漲跌影響：
    {"available": bool, "trend": "bullish"|"bearish"|"neutral"|"unknown",
     "ma20": float|None, "ma60": float|None, "ma60_slope_pct": float|None,
     "price": float|None, "bearish_regime": bool}
    bearish_regime 同時滿足「價格 < 60日均線」「60日均線斜率向下」
    「20日均線 < 60日均線」三個條件才是 True——刻意要求三個條件都成立。
    ★ 2026-10-15：優先用 TWSE 官方加權指數日收盤計算（不依賴 yfinance），
    Yahoo ^TWII 近期常回 401，原本一失效 regime 就一直 unknown、放空閘門等於永遠關閉。
    官方拿不到才退回 yfinance；兩者都失敗才 available=False（保守：不確定就不放行放空）。"""
    if c := _cache_get("market_regime", 3600) or _cache_get("market_regime_fail", _REGIME_FAIL_TTL):
        return c
    unavailable = {"available": False, "trend": "unknown", "ma20": None, "ma60": None,
                   "ma60_slope_pct": None, "price": None, "bearish_regime": False,
                   "note": "大盤中期趨勢資料無法取得，保守起見視為不確定（不放行新放空訊號）"}
    # 來源一：TWSE 官方加權指數日收盤（優先；不依賴 Yahoo）
    try:
        res = _regime_from_closes(_twse_index_daily_closes(months=5), "twse_official")
        if res:
            logger.info(f"大盤中期趨勢（官方）regime={res['trend']} price={res['price']:.0f} "
                        f"MA20={res['ma20']:.0f} MA60={res['ma60']:.0f}({res['ma60_slope_pct']:+.2f}%/5日)")
            return _cache_set("market_regime", res)
    except Exception as e:
        logger.warning(f"fetch_market_regime 官方來源: {e}")
    # 來源二：yfinance ^TWII（備援；經熔斷器，Yahoo 故障時快速略過）
    try:
        h = _yf_history("^TWII", period="6mo", interval="1d")
        if h is not None and not h.empty and len(h) >= 65:
            closes = [float(x) for x in h["Close"].dropna()]
            res = _regime_from_closes(closes, "yfinance")
            if res:
                logger.info(f"大盤中期趨勢（Yahoo）regime={res['trend']} price={res['price']:.0f}")
                return _cache_set("market_regime", res)
    except Exception as e:
        logger.warning(f"fetch_market_regime yfinance: {e}")
    logger.warning("fetch_market_regime: 官方與 Yahoo 皆取不到足夠指數歷史，regime=unknown")
    return _cache_set("market_regime_fail", unavailable)      # 失敗只記幾分鐘就再試，不佔用成功結果的 1 小時


_TPEX_TTL_TODAY = 3 * 3600    # 已拿到今天（台北）的官方收盤列：一天只變一次
_TPEX_TTL_OLD = 15 * 60       # 只拿到前一交易日或沒有日期：15 分鐘後再試（收盤後官方才公布當日列）
_TPEX_TTL_FAIL = 5 * 60       # 兩段都失敗：5 分鐘內不再連打兩個 10 秒逾時


def _fetch_tpex() -> Optional[Dict]:
    """上櫃指數（帶快取）。12/16 系統審查：原本每次大盤刷新、快照備援都重抓兩段（各 10 秒逾時），
    正式站 log 多次看到 TPEX 讀取逾時直接拖慢大盤刷新 10–20 秒。資料與日期照實沿用，失敗照樣回 None。"""
    e = _cache.get("tpex_index")
    if isinstance(e, dict) and time.time() - e.get("ts", 0) < e.get("ttl", 0):
        d = e.get("data")
        return dict(d) if isinstance(d, dict) else None
    with _sf_hold("tpex_index"):
        e = _cache.get("tpex_index")
        if isinstance(e, dict) and time.time() - e.get("ts", 0) < e.get("ttl", 0):
            d = e.get("data")
            return dict(d) if isinstance(d, dict) else None
        r = _fetch_tpex_uncached()
        today = (datetime.now(timezone.utc) + timedelta(hours=8)).strftime("%Y-%m-%d")
        ttl = _TPEX_TTL_FAIL if not r else (_TPEX_TTL_TODAY if r.get("date") == today or _tpex_latest(r.get("date")) else _TPEX_TTL_OLD)
        _cache_set("tpex_index", r, {"ttl": ttl})
        return dict(r) if r else None


def _tpex_latest(d: Optional[str]) -> bool:
    """1/1：今天休市、手上已經是最近一個交易日的收盤＝不會再有更新的，不必每 15 分鐘問一次。看不出來時當作不是，照舊詢問。"""
    try:
        now = datetime.now(timezone.utc) + timedelta(hours=8)
        return bool(d) and (now.weekday() > 4 or _is_national_holiday(now)) and d == prev_trading_day(now)
    except Exception:
        return False


def _tpex_ask(url: str):
    """背景抓取連不上時隔 2 秒再試一次（櫃買偶爾一次沒有回應，下一次就正常）；網頁請求不多等。"""
    import req_budget as _rb
    web = _rb.in_request()
    for i in range(1 if web else 2):
        try:
            # 12/29：背景抓取等回應放寬到 20 秒（08:19 定案前 10 秒不夠、兩個網址都逾時）；網頁請求照舊 10 秒
            return requests.get(url, headers=HEADERS, timeout=10 if web else (10, 20))
        except (requests.ConnectionError, requests.Timeout):
            if web or i:
                raise
            time.sleep(2)


def _fetch_tpex_uncached() -> Optional[Dict]:
    """TPEX 官方 API 抓上櫃指數"""
    # ★ 修正：2026-09-27（推翻 2026-09-27 稍早的錯誤結論）——先前以為
    # www.tpex.org.tw 整個網域（含 /openapi/v1/...）都被 Cloudflare 擋掉，
    # 這是誤判：判斷依據是 WebFetch 工具對 tpex.org.tw 的請求一律拿到 403，
    # 但這是 WebFetch 這個特定客戶端的請求特徵被擋，不是網域本身擋爬蟲。
    # 專案裡其他地方（stock_universe.py 的上櫃清單、fundamentals.py 的
    # mopsfin_t187ap05_O）早就用 Python requests 函式庫成功呼叫同一個
    # www.tpex.org.tw/openapi/v1/... 路徑，證明從 Render 伺服器用 requests
    # 直接打是通的。用一個臨時診斷端點（已移除）以 requests.get() 實測
    # /openapi/v1/tpex_index，證實它會回傳乾淨的 JSON 陣列（逐日上櫃指數
    # OHLC），status 200。因此改成第一優先直接打這個 OpenAPI 端點，不需要
    # curl_cffi 偽裝瀏覽器指紋這種繞路手法；下面原本的 curl_cffi 舊網頁
    # 查詢路徑與 yfinance ^TWOII 保留作為次要備援，避免 OpenAPI 哪天改版
    # 或暫時失效時整個指標消失。
    try:
        r = _tpex_ask("https://www.tpex.org.tw/openapi/v1/tpex_index")
        if r.status_code == 200 and r.text.strip():
            data = r.json()
            if isinstance(data, list) and len(data) >= 2:
                last, prev = data[-1], data[-2]
                p  = float(str(last.get("Close", "0")).replace(",", ""))
                pv = float(str(prev.get("Close", "0")).replace(",", ""))
                if 50 < p < 5000 and pv > 0:
                    # 2026-12-04：帶出官方資料日期（Date 為西元 8 碼；保險起見也認民國 7 碼），前端收盤後標「MM/DD 收盤」
                    _d = "".join(ch for ch in str(last.get("Date") or "") if ch.isdigit())
                    _d = (str(int(_d[:3]) + 1911) + _d[3:]) if len(_d) == 7 else _d
                    result = {
                        "price": round(p, 2), "prev": round(pv, 2),
                        "chg": round((p - pv) / pv * 100, 2),
                        "chg_pt": round(p - pv, 2),
                        "source": "tpex_openapi",
                        **({"date": f"{_d[:4]}-{_d[4:6]}-{_d[6:8]}"} if len(_d) == 8 else {}),
                    }
                    logger.info(f"TPEX openapi: {result['price']}")
                    return result
    except Exception as e:
        logger.warning(f"TPEX openapi: {e}")

    # 1/1：同一台主機的網站報表，從正式環境看一直回網頁、從沒拿到數字，只會在對方沒回應時再多等 10 秒；
    # 和其他櫃買網站報表一樣歸 TPEX_WEB_FALLBACK 管（預設關，要站主同意才開）
    from fundamentals import tpex_web_on
    if not tpex_web_on():
        return None
    tpex_headers = {
        **HEADERS,
        "Referer": "https://www.tpex.org.tw/web/stock/aftertrading/index_summary/summary.php",
        "Accept-Language": "zh-TW,zh;q=0.9,en;q=0.8",
    }
    today = (datetime.now(timezone.utc) + timedelta(hours=8)).strftime("%Y%m%d")  # 台北日期（主機為 UTC）
    date_param = f"{today[:4]}/{today[4:6]}/{today[6:]}"
    json_url = f"https://www.tpex.org.tw/web/stock/aftertrading/index_summary/summary.php?l=zh-tw&d={date_param}&o=json"

    def _parse_tpex_json(text: str, source: str) -> Optional[Dict]:
        d = __import__("json").loads(text)
        items = d.get("aaData", [])
        if items:
            row = items[0]
            p = float(str(row[1]).replace(",", "")) if len(row) > 1 else 0
            if 50 < p < 5000:
                # 這個備援只有收盤點位、沒有昨收：漲跌留空（原本填 0，畫面看起來像平盤；2026-12-03 資料來源稽核）
                # 資料日期（2026-12-20 稽核：原本沒帶，前端無從判斷是哪一天的收盤）：取回應自帶的日期，讀不到就留空
                _rd = str(d.get("reportDate") or d.get("date") or "").strip()
                _m = _re_mod.match(r"^(\d{2,4})[/-](\d{1,2})[/-](\d{1,2})$", _rd)
                _iso = None
                if _m:
                    _y = int(_m.group(1))
                    _y = _y + 1911 if _y < 1911 else _y
                    _iso = f"{_y:04d}-{int(_m.group(2)):02d}-{int(_m.group(3)):02d}"
                return {"price": round(p, 2), "prev": None,
                        "chg": None, "chg_pt": None, "source": source, "date": _iso}
        return None

    try:
        # ★ 12/26 站主核准：原本用 curl_cffi 偽裝瀏覽器＋關閉憑證檢查，改為一般請求、誠實標示身分、正常驗證憑證
        r = requests.get(json_url, headers=tpex_headers, timeout=10)
        body = r.text.strip()
        if r.status_code == 200 and body:
            try:
                result = _parse_tpex_json(body, "tpex_official_web")
                if result:
                    logger.info(f"TPEX 官方: {result['price']}")
                    return result
            except Exception:
                pass  # 已知會拿到 Cloudflare 擋下的 HTML shell，非 JSON，靜默跳過即可
    except Exception as e:
        logger.warning(f"TPEX official: {e}")

    # ★ 2026-11-03 移除原「方法三：yfinance ^TWOII 備用」：Yahoo 自 2026-09-26 起把 ^TWOII
    # 標為 delisted（持續回 "No data found, symbol may be delisted"），且該值本就與官方櫃買
    # 指數有約 5~6% 落差，不準確。它已無法取得資料、只是在洗 yfinance 的 ERROR 日誌（會蓋掉
    # 真正的錯誤），而上方 tpex_openapi（官方逐日 OHLC）才是主來源、運作正常。故整段移除，
    # 不再呼叫 yfinance 這個死代號；取不到就回 None（上層與首頁已有官方備援與優雅降級）。
    return None


# ════════════════════════════════════════════════
# VIX / DXY / 美股（強制不快取）
# ════════════════════════════════════════════════
# ───────── VIX（2026-11-29 資料源備援 B6，使用者核准）─────────
# Yahoo（經熔斷器）→ CBOE 官方日收 CSV；兩者都拿不到「最近一個已收盤美股交易日」的值 → 視為拿不到。
# FRED VIXCLS 比 Yahoo 晚一個美股交易日，依使用者決定視為拿不到，不納入。
# 拿不到時依 CIRCUIT_BREAKER["vix_missing_stop_new"] 暫停所有新單（不再以 VIX=20 頂替）。
_CBOE_VIX_CSV = "https://cdn.cboe.com/api/global/us_indices/daily_prices/VIX_History.csv"


def _easter(y: int):
    a = y % 19; b = y // 100; c = y % 100; d = b // 4; e = b % 4; f = (b + 8) // 25; g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30; i = c // 4; k = c % 4; l_ = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l_) // 451; month = (h + l_ - 7 * m + 114) // 31; day = ((h + l_ - 7 * m + 114) % 31) + 1
    from datetime import date as _d
    return _d(y, month, day)


def us_market_holidays(y: int) -> set:
    """NYSE 例行休市日（依交易所公告規則計算）。臨時休市（國喪等）不在內——遇到時只會讓 VIX 被判為
    過期而停新單（保守方向）。"""
    from datetime import date as _d, timedelta as _td

    def nth(month, weekday, n):
        d = _d(y, month, 1)
        d += _td(days=(weekday - d.weekday()) % 7)
        return d + _td(weeks=n - 1)

    def last(month, weekday):
        d = _d(y, month + 1, 1) - _td(days=1) if month < 12 else _d(y, 12, 31)
        return d - _td(days=(d.weekday() - weekday) % 7)

    def observed(d):
        return d - _td(days=1) if d.weekday() == 5 else d + _td(days=1) if d.weekday() == 6 else d

    hs = {nth(1, 0, 3), nth(2, 0, 3), _easter(y) - _td(days=2), last(5, 0), nth(9, 0, 1), nth(11, 3, 4),
          observed(_d(y, 7, 4)), observed(_d(y, 12, 25))}
    nyd = _d(y, 1, 1)
    if nyd.weekday() != 5:                      # 元旦逢週六不補假（交易所規則）
        hs.add(observed(nyd))
    if y >= 2022:
        hs.add(observed(_d(y, 6, 19)))
    return hs


def expected_us_close_date(now_utc=None):
    """最近一個「已收盤」的美股交易日（美東日期）。收盤後約 16:15 ET VIX 才定案。"""
    from zoneinfo import ZoneInfo
    from datetime import timedelta as _td
    now = (now_utc or datetime.now(timezone.utc)).astimezone(ZoneInfo("America/New_York"))
    d = now.date()
    if not (now.hour * 60 + now.minute >= 16 * 60 + 15):
        d -= _td(days=1)
    while d.weekday() >= 5 or d in us_market_holidays(d.year):
        d -= _td(days=1)
    return d


def _fetch_vix(now_utc=None) -> Optional[Dict]:
    v = _fetch_vix_sources(now_utc)
    if v and v.get("source") in ("yfinance", "cboe") and _vix_kept.get("v") != v:
        try:                                    # 收盤值定了就存一份：重啟後來源剛好全斷時讀回（12/30）
            from state_store import store
            if store.set_meta(_VIX_LAST_KEY, v) is not False:
                _vix_kept["v"] = dict(v)
        except Exception as e:
            logger.warning(f"VIX 存檔失敗：{type(e).__name__}")
    return v


_vix_kept: Dict[str, Dict] = {}


def _fetch_vix_sources(now_utc=None) -> Optional[Dict]:
    from datetime import date as _d
    exp = expected_us_close_date(now_utc)
    # 1) Yahoo（經熔斷器與來源健康監測）
    try:
        h = _yf_history("^VIX", period="5d", interval="1d", auto_adjust=True)
        if h is not None and not h.empty:
            # 12/21 外部審查 E04：美股盤中 Yahoo 日線會多一根「當天、尚未收盤」的 K 棒，原本 asof>=exp 會把它收下，
            # 頁面標成「美股 12/21 收盤」、掃描的 VIX 風控也用到盤中值。依 B6 原核准語義（最近一個已收盤交易日）：
            # 比應有收盤日新的 K 棒與空值一律不用。
            cl = h["Close"].dropna()
            cl = cl[[ix.date() <= exp for ix in cl.index]]
        else:
            cl = None
        if cl is not None and len(cl) >= 2:
            p, pv = float(cl.iloc[-1]), float(cl.iloc[-2])
            asof = cl.index[-1].date()
            if 5 < p < 90 and asof >= exp:
                return {"price": round(p, 2), "prev": round(pv, 2), "chg": round((p - pv) / pv * 100, 2),
                        "chg_pt": round(p - pv, 2), "source": "yfinance", "asof": asof.isoformat()}
            logger.warning(f"VIX Yahoo 資料日 {asof} 早於應有 {exp}（或數值異常 {p}），改試 CBOE")
    except Exception as e:
        logger.warning(f"VIX Yahoo 失敗，改試 CBOE：{str(e)[:120]}")
    # 2) CBOE 官方日收 CSV（免金鑰）
    try:
        r = requests.get(_CBOE_VIX_CSV, headers=HEADERS, timeout=12)
        if r.status_code == 200:
            rows = [ln.split(",") for ln in r.text.strip().splitlines()[1:] if ln.count(",") >= 4]
            if len(rows) >= 2:
                def _dt(x):
                    mm, dd, yy = x.strip().split("/")
                    return _d(int(yy), int(mm), int(dd))
                rows = [r_ for r_ in rows if _dt(r_[0]) <= exp]       # 不收比應有收盤日新的列（E04）
                if len(rows) < 2:
                    raise ValueError("CBOE 沒有應有收盤日以前的兩筆資料")
                asof, p, pv = _dt(rows[-1][0]), float(rows[-1][4]), float(rows[-2][4])
                if 5 < p < 90 and asof >= exp:
                    return {"price": round(p, 2), "prev": round(pv, 2), "chg": round((p - pv) / pv * 100, 2),
                            "chg_pt": round(p - pv, 2), "source": "cboe", "asof": asof.isoformat()}
                logger.warning(f"VIX CBOE 資料日 {asof} 早於應有 {exp}（或數值異常 {p}）")
        else:
            logger.warning(f"VIX CBOE HTTP {r.status_code}")
    except Exception as e:
        logger.warning(f"VIX CBOE 失敗：{str(e)[:120]}")
    return _vix_backup(exp)


_VIX_LAST_KEY = "vix_last_close"


def _vix_ok(v, exp) -> bool:
    try:
        return 5 < float(v["price"]) < 90 and str(v["asof"]) == exp.isoformat()
    except (KeyError, TypeError, ValueError):
        return False


def _vix_backup(exp) -> Optional[Dict]:
    """12/30（站主核准）：Yahoo 與 CBOE 都抓不到時，先用本站存下的同一個收盤日，再問 FinMind。
    兩者都要正好是應有的收盤日才用；都沒有就照原本回 None（停開新倉）。"""
    try:
        from state_store import store
        v = store.get_meta(_VIX_LAST_KEY, None)
        if _vix_ok(v, exp):
            logger.warning(f"VIX：來源都抓不到，沿用本站存下的 {exp} 收盤值（{v.get('source')}）")
            return dict(v)
    except Exception as e:
        logger.warning(f"VIX 讀回失敗：{type(e).__name__}")
    try:
        import finmind_data as fd
        res = fd.fm_get("USStockPrice", "^VIX", (exp - timedelta(days=10)).isoformat(), exp.isoformat(), ttl=1800)
        rows = {str(x.get("date"))[:10]: float(x.get("Close")) for x in res.get("rows") or [] if x.get("Close")}
        prev = exp - timedelta(days=1)                  # 漲跌要和真正的前一個美股交易日比，缺那天就不用
        while prev.weekday() >= 5 or prev in us_market_holidays(prev.year):
            prev -= timedelta(days=1)
        asof = exp.isoformat()
        p, pv = rows.get(asof), rows.get(prev.isoformat())
        if p and pv:
            v = {"price": round(p, 2), "prev": round(pv, 2), "chg": round((p - pv) / pv * 100, 2),
                 "chg_pt": round(p - pv, 2), "source": "finmind", "asof": asof}
            if _vix_ok(v, exp):
                logger.warning(f"VIX：Yahoo 與 CBOE 都抓不到，改用 FinMind {asof} 收盤值")
                return v
    except Exception as e:
        logger.warning(f"VIX FinMind 失敗：{str(e)[:120]}")
    logger.error(f"VIX：Yahoo、CBOE、FinMind 皆無法取得 {exp} 的收盤值")
    return None


_YF_LONG: Dict[str, float] = {}            # 代號 → 到幾點前先問 1mo（12/31：GC=F 的 5d 整天回空、1mo 正常，每 8 分鐘白問一次）


def _fetch_yf_single(sym: str, valid_range: tuple = None) -> Optional[Dict]:
    """通用 yfinance 單一指數抓取"""
    if not YFINANCE_OK:
        return None
    # 1/1：期貨（黃金、布蘭特）的 5d 固定回空，先問 1mo；原本要等第一次失敗才記得，而每次重啟又忘掉
    for period in (["1mo", "5d"] if time.time() < _YF_LONG.get(sym, 0) or sym.endswith("=F") else ["5d", "1mo"]):
        try:
            h = yf.Ticker(sym).history(period=period, interval="1d", auto_adjust=True)
            if h is not None and not h.empty:
                h = h[h["Close"].notna()]               # E07：最後一根 NaN 時取前一根有值的，asof 照實
            if h is None or h.empty or len(h) < 2:
                continue
            close = h["Close"]
            p  = float(close.iloc[-1])
            pv = float(close.iloc[-2])
            if valid_range and not (valid_range[0] < p < valid_range[1]):
                continue
            if period == "1mo" and time.time() >= _YF_LONG.get(sym, 0):
                _YF_LONG[sym] = time.time() + 6 * 3600
            try:
                _asof = str(h.index[-1].date())   # 資料自身最後一根日線的交易日（來源時點，日粒度）
            except Exception:
                _asof = None
            return {"price": round(p,2), "prev": round(pv,2),
                    "chg": round((p-pv)/pv*100,2), "chg_pt": round(p-pv,2),
                    "source": "yfinance", "asof": _asof}
        except Exception as e:
            logger.warning(f"{sym} {period}: {e}")
        time.sleep(0.2)
    return None


# ════════════════════════════════════════════════
# 法人目標價與評等（Yahoo Finance 分析師共識）
# ════════════════════════════════════════════════
# 使用者要個股研究顯示「法人目標價與評等」，且資料須 100% 正確。台股無免費官方逐檔分析師
# 資料；唯一真實、非編造的免費替代＝Yahoo Finance 彙整的「分析師共識」(yfinance .info)。
# 覆蓋：大型股（如台積電）有、多數中小型股無或偏少。嚴格 gating：分析師數 < 3 或無目標均價
# 一律回 None（前端顯示「暫無」），並明白標示來源為 Yahoo 分析師共識——寧可沒有，也不要錯。
_ANALYST_CACHE = {}
_ANALYST_DIAG = set()        # 每個代號只印一次 Yahoo 分析師欄位診斷，供核對覆蓋情況
_ANALYST_TTL = 6 * 3600
_ANALYST_CACHE_MAX = 500     # 2027-01-02 記憶體瘦身：比照 finmind（300）、OHLCV（400）記憶體稽核；此快取原本依代號無上限累積（每查一檔就留一筆）


def _analyst_put(sym, ts, val):
    """寫入分析師共識快取並維持寬鬆上限：超過就丟最舊的（未命中就跟 TTL 到期一樣重抓，不影響使用）。"""
    _ANALYST_CACHE[sym] = (ts, val)
    if len(_ANALYST_CACHE) > _ANALYST_CACHE_MAX:
        for k, _ in sorted(list(_ANALYST_CACHE.items()), key=lambda kv: kv[1][0])[: len(_ANALYST_CACHE) - _ANALYST_CACHE_MAX + 30]:
            _ANALYST_CACHE.pop(k, None)
# 12/08 稽核：正式站 Yahoo get_info 整天回 YFRateLimitError（每 20 分鐘一筆警告，一筆都沒成功）。
# 限流是對整個 IP，不分代號 → 改成全域退避：連續限流時等待 10→20→40…分鐘，最長 6 小時；成功一次就歸零。
_ANALYST_RL = {"until": 0.0, "n": 0}
_ANALYST_RL_BASE, _ANALYST_RL_MAX = 600, 6 * 3600
_RATING_ZH = {
    "strong_buy": "強力買進", "buy": "買進", "outperform": "優於大盤",
    "hold": "持有", "neutral": "中立", "underperform": "劣於大盤",
    "sell": "賣出", "strong_sell": "強力賣出",
}


class _YahooRejected(Exception):
    """yfinance 1.x 被 Yahoo 拒絕卻沒拋例外時，由本模組自行拋出，與 YFRateLimitError 同樣處理。"""


def fetch_analyst_consensus(sym: str) -> Optional[Dict]:
    """個股分析師共識（Yahoo Finance）。無覆蓋/分析師太少/抓取失敗一律回 None（不臆測）。"""
    if not YFINANCE_OK:
        return None
    sym = str(sym).strip()
    ent = _ANALYST_CACHE.get(sym)
    if ent and time.time() - ent[0] < _ANALYST_TTL:
        return ent[1]
    if time.time() < _ANALYST_RL["until"]:
        return None                           # Yahoo 限流退避中：不再送請求，顯示「暫無」（過期的共識沒有資料日期，不拿來充當今天的）

    def _f(v):
        try:
            return round(float(v), 2)
        except Exception:
            return None

    data = None
    try:
        info = yf.Ticker(sym).get_info() or {}
        if not info.get("symbol"):
            # yfinance 1.x 遇 Yahoo 拒絕（crumb 被 429 後主資料 401）時不拋例外，回傳只剩補充欄位的 dict
            # （正式站 12/09 00:39 實測：{'trailingPegRatio': None}）。正常回應一定帶 symbol（yfinance 自己填入）。
            # 沒有 symbol＝沒拿到資料，不是「沒有分析師覆蓋」：當成限流，走下方全域退避，不快取 6 小時。
            raise _YahooRejected(f"Yahoo 拒絕（回傳欄位：{sorted(info)[:5]}）")
        n = info.get("numberOfAnalystOpinions")
        tm = info.get("targetMeanPrice")
        try:
            n = int(n)
        except Exception:
            n = 0
        if n >= 3 and tm is not None:                 # 嚴格 gating：至少 3 位分析師且有目標均價
            key = str(info.get("recommendationKey") or "").lower()
            data = {
                "target_mean": _f(tm), "target_high": _f(info.get("targetHighPrice")),
                "target_low": _f(info.get("targetLowPrice")),
                "rating_key": key or None, "rating_zh": _RATING_ZH.get(key),
                "rating_mean": _f(info.get("recommendationMean")),
                "n_analysts": n, "currency": info.get("currency"),
                "current": _f(info.get("currentPrice") or info.get("regularMarketPrice")),
                "source": "Yahoo Finance 分析師共識",
            }
            if data["target_mean"] is None:
                data = None
        if data is None and sym not in _ANALYST_DIAG:    # 診斷：印出 Yahoo 實際給了哪些分析師欄位
            _ANALYST_DIAG.add(sym)
            logger.info(f"analyst_consensus({sym}) 無共識：n={info.get('numberOfAnalystOpinions')} "
                        f"targetMean={info.get('targetMeanPrice')} recKey={info.get('recommendationKey')} "
                        f"recMean={info.get('recommendationMean')} cur={info.get('currentPrice')} "
                        f"has_info={bool(info)}")
    except Exception as e:
        rl = (isinstance(e, _YahooRejected) or "RateLimit" in type(e).__name__
              or "Too Many Requests" in str(e))
        if rl and time.time() < _ANALYST_RL["until"]:
            pass                              # 同時失敗的其他請求：已在退避中，不重複加倍（第二輪審查 LOW-4）
        elif rl:
            _ANALYST_RL["n"] += 1
            wait = min(_ANALYST_RL_MAX, _ANALYST_RL_BASE * 2 ** (_ANALYST_RL["n"] - 1))
            _ANALYST_RL["until"] = time.time() + wait
            (logger.warning if _ANALYST_RL["n"] <= 2 else logger.info)(
                f"analyst_consensus {sym}: Yahoo 限流（連續第 {_ANALYST_RL['n']} 次），{wait // 60} 分鐘內不再查詢")
        else:
            logger.warning(f"analyst_consensus {sym}: {type(e).__name__}: {str(e)[:120]}")
        _analyst_put(sym, time.time() - _ANALYST_TTL + 600, None)   # 2026-12-03：抓取失敗 10 分鐘後再試（原本 6 小時都顯示無資料）
        return None
    _ANALYST_RL["n"] = 0
    _analyst_put(sym, time.time(), data)
    return data


# ════════════════════════════════════════════════
# BTC 價格
# ════════════════════════════════════════════════
def _fetch_btc() -> Optional[Dict]:
    # CoinGecko（免費）
    try:
        r = requests.get(
            "https://api.coingecko.com/api/v3/simple/price",
            params={"ids":"bitcoin","vs_currencies":"usd","include_24hr_change":"true"},
            headers=HEADERS, timeout=8,
        )
        if r.status_code == 200:
            d   = r.json().get("bitcoin", {})
            p   = float(d.get("usd", 0))
            _c  = d.get("usd_24h_change")
            chg = float(_c) if isinstance(_c, (int, float)) and not isinstance(_c, bool) and _c == _c else None
            if p > 1000:   # 12/16 系統審查：缺 24 小時漲跌時原本回 0（看起來像持平），改為 None（「—」）
                return {"price": round(p,0), "chg": round(chg,2) if chg is not None else None, "source": "coingecko"}
    except Exception as e:
        logger.warning(f"BTC coingecko: {e}")

    # yfinance 備用
    result = _fetch_yf_single("BTC-USD", (1000, 10000000))
    return result


# ════════════════════════════════════════════════
# 黃金價格（GC=F 期貨 + 修正倍數）
# ════════════════════════════════════════════════
def _fetch_gold() -> Optional[Dict]:
    # GC=F（COMEX 黃金期貨，最可靠）
    result = _fetch_yf_single("GC=F", (1000, 10000))   # 12/26 健檢：與全球行情、市場提醒同一個值域（原本 5000 以上會被丟掉）
    if result:
        result["source"] = "yfinance_GC=F"
        return result

    # CoinGecko 黃金
    try:
        r = requests.get(
            "https://api.coingecko.com/api/v3/simple/price",
            params={"ids":"gold","vs_currencies":"usd","include_24hr_change":"true"},
            headers=HEADERS, timeout=8,
        )
        if r.status_code == 200:
            d = r.json().get("gold", {})
            p = float(d.get("usd", 0))
            if p > 1000:
                _c = d.get("usd_24h_change")
                return {"price": round(p,2),
                        "chg": float(_c) if isinstance(_c, (int, float)) and not isinstance(_c, bool) and _c == _c else None,
                        "source": "coingecko"}
    except Exception as e:
        logger.warning(f"Gold coingecko: {e}")
    return None


# ════════════════════════════════════════════════
# 大盤指數主函數
# ════════════════════════════════════════════════
def fetch_market_index() -> Dict:
    if c := _cache_get("market_index", 300):
        return c

    result = {}

    # 1. 台股加權指數（TWSE 官方 API 為主）
    result["twii"] = _fetch_twii()

    # 2. 上櫃指數
    # ★ 修正：2026-09-26（稽核發現）——原本兩層備援（TPEx官方cffi/yfinance
    # ^TWOII）都失敗時，這裡完全不寫入 "tpex" 這個 key，導致 /api/state 裡
    # 這個指標整個消失、沒有任何「取不到」的訊號，跟 twii 抓不到時仍會回
    # {"price":0,...,"source":"error"} 的做法不一致，下游（前端、
    # /api/diagnostics、任何未來直接讀 idx["tpex"] 的程式）都無法區分
    # 「本來就沒有這個欄位」跟「今天剛好抓不到」。改成失敗時也明確寫入一筆
    # source=="error" 的字典，讓 fail 狀態可見（fail-closed 精神：寧可顯示
    # 明確錯誤，不要靜默消失）。
    tpex = _fetch_tpex()
    # 2026-12-03：取不到時點位與漲跌留空（原本填 0，畫面會顯示「櫃買指數 0.00、0.00%」）
    result["tpex"] = tpex if tpex else {"price": None, "prev": None, "chg": None, "chg_pt": None, "source": "error"}

    # 3. VIX（強制重新抓）
    _cache_clear("idx_vix")
    vix = _fetch_vix()
    try:                                                 # 2026-12-17：兩個來源都失敗連續發生時通知站主
        import source_watch
        source_watch.outcome("vix", bool(vix), "Yahoo、CBOE 都沒有可用的 VIX" if not vix else "")
    except Exception:
        pass
    if vix:
        result["vix"] = vix
    else:
        result["vix_unavailable"] = True

    # 4. DXY（強制重新抓）
    _cache_clear("idx_dxy")
    dxy = _fetch_yf_single("DX-Y.NYB", (70, 130))
    if dxy:
        result["dxy"] = dxy

    # 5. 美股
    sp500 = _fetch_yf_single("^GSPC", (1000, 20000))
    if sp500:
        result["sp500"] = sp500
    nasdaq = _fetch_yf_single("^NDX", (1000, 100000))
    if nasdaq:
        result["nasdaq"] = nasdaq

    # 6. BTC
    btc = _fetch_btc()
    if btc:
        result["btc"] = btc

    # 7. 黃金
    gold = _fetch_gold()
    if gold:
        result["gold"] = gold

    # 8. 大盤狀態
    # ★ 修正：2026-09-26（稽核發現，finding #2）——_fetch_twii() 在所有來源都失敗時
    # 回傳 {"price":0,...,"chg":0,"source":"error"}（fail-closed 的字典，故意用0
    # 讓「抓不到」可被偵測），但這裡原本只看 twii_chg 的數值，chg=0 一律落入
    # else 分支判成 "normal"——等於把「大盤資料完全抓不到」跟「大盤今天真的持平」
    # 混為一談，讓下面 can_trade / scanner._check_market_status() 的兩層保護
    # （大盤重挫只掃空單、大盤偏弱提高門檻）在資料層失敗時悄悄失效，反而顯示
    # 「大盤正常」這種最不該在資料有問題時出現的訊息。改成先檢查
    # twii.source=="error"，資料缺失時明確標成獨立的 "data_error" 狀態（不是
    # normal/caution/stop 三者之一），下面 fetch_market_overview() 會把
    # can_trade 設成 False，跟 twii_drop_stop 觸發時一樣禁止新倉，理由是
    # 「不知道大盤現況」跟「已知大盤重挫」一樣都不該讓系統誤判成可以正常進場。
    twii_source = result.get("twii", {}).get("source", "")
    twii_chg    = result.get("twii", {}).get("chg", 0)
    if twii_source == "error":
        result["market_status"]    = "data_error"
        result["market_status_zh"] = "⚠️ 大盤指數資料異常，暫停新倉"
    elif result["twii"].get("stale"):          # 只拿到前一天（或日期不明）的大盤：和抓不到一樣，不知道今天的狀況
        result["market_status"]    = "data_error"
        result["market_status_zh"] = f"⚠️ 大盤指數只有 {result['twii'].get('date') or '日期不明'} 的資料，暫停新倉"
        result["data_error_reason"] = "twii_stale"
    elif twii_chg <= CB["twii_drop_stop"]:
        result["market_status"]    = "stop"
        result["market_status_zh"] = f"大盤重挫 {twii_chg:.1f}%，暫停多單"
    elif twii_chg <= CB["twii_drop_caution"]:
        result["market_status"]    = "caution"
        result["market_status_zh"] = f"大盤下跌 {twii_chg:.1f}%，謹慎"
    else:
        result["market_status"]    = "normal"
        result["market_status_zh"] = "大盤正常"
    # ★ B6：VIX 拿不到（Yahoo、CBOE 皆無最新收盤）→ 依風控設定暫停所有新單（走 data_error：多空皆不產生新訊號）
    if result.get("vix_unavailable") and CB.get("vix_missing_stop_new") and result["market_status"] in ("normal", "caution"):
        result["market_status"]    = "data_error"
        result["market_status_zh"] = "⚠️ VIX 無法取得最新收盤（Yahoo、CBOE 官方皆失敗），依風控設定暫停新單"
        result["data_error_reason"] = "vix_unavailable"

    logger.info(
        f"大盤更新：TWII={result.get('twii',{}).get('price',0):.0f}"
        f"({result.get('twii',{}).get('chg',0):+.2f}%)"
        f" VIX={result.get('vix',{}).get('price','—')}"
        f" DXY={result.get('dxy',{}).get('price','—')}"
        f" BTC={result.get('btc',{}).get('price','—')}"
        f" Gold={result.get('gold',{}).get('price','—')}"
    )
    return _cache_set("market_index", result)


# ════════════════════════════════════════════════
# 全球市場數據（供每日盤前／盤後報告使用）
# ════════════════════════════════════════════════
# ★ 新增：2026-10-16——使用者要求每日盤前（08:45前）／盤後（21:30後）的詳細
# 報告，需要美股、原油、匯率、利率等國際市場數據。fetch_market_index() 已經
# 抓了加權/櫃買/VIX/美元指數/S&P500/那斯達克/黃金/BTC，這裡再補上報告需要的
# 道瓊、費半、WTI/布蘭特原油、美債10年殖利率、美元/台幣，全部走 _fetch_yf_single
# （經 Yahoo 熔斷器；抓不到就標 source="error"，不編造數字，守住「不要資訊錯誤」）。
# 每個項目都附 asof 時間戳，讓報告能顯示「這個數字是什麼時候的」。
_GLOBAL_EXTRA = [
    ("dow",    "^DJI",      (5000, 100000)),
    ("sox",    "^SOX",      (500, 100000)),
    ("wti",    "CL=F",      (1, 300)),
    ("brent",  "BZ=F",      (1, 300)),
    ("us10y",  "^TNX",      (0.1, 25)),      # yfinance 的 ^TNX 直接回傳殖利率百分比（例如 5.10 代表 5.10%），不需再換算
    ("usdtwd", "TWD=X",     (20, 40)),
]

def fetch_global_markets(force: bool = False) -> Dict:
    """彙整每日報告需要的全球市場數據。回傳 {key: {price, prev, chg, chg_pt, source, asof}}。
    key：twii, tpex, sp500, nasdaq, dow, sox, vix, dxy, us10y, wti, brent, gold, btc, usdtwd。
    抓不到的項目 source=="error"（不省略、不編造），讓報告能明確標「暫無」。"""
    if not force:
        if c := _cache_get("global_markets", 600):
            return c
    now_iso = datetime.now(timezone.utc).isoformat()
    out: Dict = {}
    # 1) 沿用 fetch_market_index()（含自己的 300 秒快取）已抓好的部分
    idx = {}
    try:
        idx = fetch_market_index() or {}
    except Exception as e:
        logger.warning(f"fetch_global_markets: fetch_market_index 失敗 {e}")
    for k in ("twii", "tpex", "sp500", "nasdaq", "vix", "dxy", "gold", "btc"):
        v = idx.get(k)
        if isinstance(v, dict) and v.get("price"):
            # 12/16 系統審查：原本缺 asof 就填抓取時間 → 前一日資料被標成今天。改為只用來源自己的日期，抓取時間另存 fetched_at
            out[k] = {**v, "asof": v.get("asof") or v.get("date"), "fetched_at": now_iso}
    # 2) 補上報告專用的額外國際標的
    for key, sym, rng in _GLOBAL_EXTRA:
        try:
            r = _fetch_yf_single(sym, rng)
        except Exception as e:
            logger.warning(f"fetch_global_markets {key}({sym}): {e}")
            r = None
        if r and r.get("price"):
            # ★ 修正：2026-10-18——yfinance 的 ^TNX 其實直接回傳殖利率百分比（約 4~5），
            # 先前誤以為是 x10（CBOE 指數慣例）而再除以 10，導致報告顯示 0.510% 這種
            # 明顯錯誤的值。移除換算；若哪天真的回傳 x10 的值（>25），上面 valid_range
            # (0.1,25) 會直接擋掉並標成「暫無」，不會顯示錯誤數字（守住「不要資訊錯誤」）。
            out[key] = {**r, "asof": r.get("asof"), "fetched_at": now_iso}   # 保留來源最後一根日線的交易日
        else:
            out[key] = {"price": None, "source": "error", "asof": None, "fetched_at": now_iso}
    return _cache_set("global_markets", out)


# ════════════════════════════════════════════════
# 全球市場看板（首頁用）：指數期貨／全球指數／商品／外匯／債券
# ════════════════════════════════════════════════
# ★ 新增：2026-10-27——使用者要求首頁像富途牛牛那樣看「指數期貨、全球指數、
# 商品／外匯／債券」。全部走既有 _fetch_yf_single（Yahoo，經熔斷器），抓不到就
# 標 ok=False／price=None（顯示「暫無」，絕不編造，守住「不要資訊錯誤」）。
# 每個標的都明確標示它實際是什麼（指數 or 期貨 or 殖利率），不混充。
_WORLD_GROUPS = {
    "futures": [
        ("dow_fut",    "道瓊期貨",        "YM=F",       (10000, 200000)),
        ("ndx_fut",    "那斯達克100期貨", "NQ=F",       (3000, 100000)),
        ("sp_fut",     "標普500期貨",     "ES=F",       (1000, 30000)),
        ("vix",        "VIX 波動率指數",  "^VIX",       (3, 200)),
        ("nikkei_fut", "日經225期貨",     "NIY=F",      (5000, 100000)),
        ("hsi_fut",    "恒生指數（現貨）", "^HSI",       (5000, 80000)),
    ],
    "indices": [
        ("nasdaq", "那斯達克綜合",   "^IXIC",      (2000, 100000)),
        ("dow",    "道瓊工業",       "^DJI",       (10000, 200000)),
        ("sp500",  "標普500",        "^GSPC",      (1000, 30000)),
        ("sox",    "費城半導體",     "^SOX",       (500, 100000)),
        ("ftse",   "英國富時100",    "^FTSE",      (3000, 20000)),
        ("dax",    "德國DAX",        "^GDAXI",     (5000, 60000)),
        ("cac",    "法國CAC40",      "^FCHI",      (3000, 20000)),
        ("kospi",  "韓國KOSPI",      "^KS11",      (1000, 10000)),
        ("sse",    "上證指數",       "000001.SS",  (1000, 10000)),
        ("hsi",    "恒生指數",       "^HSI",       (5000, 80000)),
        ("sti",    "新加坡海峽時報", "^STI",       (1000, 10000)),
        ("n225",   "日經225",        "^N225",      (10000, 100000)),
        ("asx",    "澳洲ASX200",     "^AXJO",      (3000, 20000)),
    ],
    "commodities": [
        ("wti",    "WTI 原油",   "CL=F", (5, 300)),
        ("brent",  "布蘭特原油", "BZ=F", (5, 300)),
        ("gold",   "黃金",       "GC=F", (1000, 10000)),
        ("silver", "白銀",       "SI=F", (1, 500)),
    ],
    "fx": [
        ("dxy",    "美元指數",     "DX-Y.NYB", (70, 130)),
        ("usdtwd", "美元/台幣",    "TWD=X",    (20, 45)),
        ("usdjpy", "美元/日圓",    "JPY=X",    (80, 250)),
        ("usdcny", "美元/人民幣",  "CNY=X",    (5, 10)),
    ],
    "bonds": [
        ("ust13w", "美債13週殖利率", "^IRX", (0, 25)),
        ("ust5y",  "美債5年殖利率",  "^FVX", (0, 25)),
        ("ust10y", "美債10年殖利率", "^TNX", (0, 25)),
        ("ust30y", "美債30年殖利率", "^TYX", (0, 25)),
    ],
    "crypto": [
        ("btc", "比特幣", "BTC-USD", (1000, 10000000)),
        ("eth", "以太幣", "ETH-USD", (50, 1000000)),
    ],
}


def _fetch_yf_board(sym: str, valid_range: tuple = None) -> Optional[Dict]:
    """全球市場看板用：同 _fetch_yf_single 的收盤與漲跌，另帶近 1 個月日收盤（走勢小圖）與最後一根的高低（日內區間）。"""
    if not YFINANCE_OK:
        return None
    try:
        h = yf.Ticker(sym).history(period="1mo", interval="1d", auto_adjust=True)
    except Exception as e:
        logger.warning(f"{sym} 1mo: {e}")
        h = None
    if h is not None and not h.empty:
        # 12/21 外部審查 E07：最後一根 Close 是 NaN（Yahoo 尚未補值）時原本整項失敗（KOSPI 缺值）；
        # 改取最後一根有值的日線，asof 照實寫那一天，不假裝是今天。
        h = h[h["Close"].notna()]
    if h is None or h.empty or len(h) < 2:
        return _fetch_yf_single(sym, valid_range)
    close = h["Close"]
    p, pv = float(close.iloc[-1]), float(close.iloc[-2])
    if valid_range and not (valid_range[0] < p < valid_range[1]):
        return _fetch_yf_single(sym, valid_range)
    try:
        _asof = str(h.index[-1].date())   # 資料自身最後一根日線的交易日（來源時點，日粒度）
    except Exception:
        _asof = None
    out = {"price": round(p, 2), "prev": round(pv, 2), "chg": round((p - pv) / pv * 100, 2),
           "chg_pt": round(p - pv, 2), "source": "yfinance", "asof": _asof,
           "spark": [round(float(x), 4) for x in close.tolist()[-22:]]}
    try:
        out["lo"], out["hi"] = round(float(h["Low"].iloc[-1]), 4), round(float(h["High"].iloc[-1]), 4)
    except Exception:
        pass
    return out


def fetch_world_board(force: bool = False) -> Dict:
    """首頁全球市場看板。回傳 {futures:[...], indices:[...], commodities:[...], fx:[...],
    bonds:[...], at: epoch}。每個項目 {key, name, price, chg(%), chg_pt, ok, asof}；asof＝資料
    自身最後一根日線的交易日（來源時點，日粒度；LIVE08 資料契約——不以全板快取時間冒充逐項
    來源時間），取不到＝None。抓不到 ok=False、price=None（顯示暫無，不編造）。整體以記憶體快取 600 秒，另由排程預熱，首頁讀到的是快取。"""
    if not force:
        if c := _cache_get("world_board", 600):
            return c
    flat = [(grp, key, name, sym, rng)
            for grp, items in _WORLD_GROUPS.items()
            for (key, name, sym, rng) in items]

    def _one(t):
        grp, key, name, sym, rng = t
        try:
            r = _fetch_yf_board(sym, rng)
        except Exception as e:
            logger.warning(f"fetch_world_board {key}({sym}): {e}")
            r = None
        if r and r.get("price") is not None:
            return (grp, {"key": key, "name": name, "price": r["price"],
                          "chg": r.get("chg"), "chg_pt": r.get("chg_pt"), "ok": True,
                          "spark": r.get("spark"), "lo": r.get("lo"), "hi": r.get("hi"),
                          "asof": r.get("asof")})
        return (grp, {"key": key, "name": name, "price": None, "chg": None, "chg_pt": None,
                      "ok": False, "asof": None})

    out = {g: [] for g in _WORLD_GROUPS}
    try:
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=8) as ex:
            for grp, item in ex.map(_one, flat):   # ex.map 保留輸入順序 → 每組順序不亂
                out[grp].append(item)
    except Exception as e:
        logger.warning(f"fetch_world_board 平行抓取失敗，改循序：{e}")
        for t in flat:
            grp, item = _one(t)
            out[grp].append(item)
    out["at"] = time.time()
    return _cache_set("world_board", out)


_WORLD_WEB_WAIT = 5.0


def fetch_world_board_web(budget: Optional[float] = None) -> Dict:
    """★ 2026-12-20 載入效能：網頁用的 fetch_world_board()。
    故障注入：Yahoo 逾時時 31 檔各自重試，冷快取下 /api/world 要等 150 秒以上（首頁全球看板、市場頁整頁 Promise.all 一起卡住）。
    背景抓（同一時間只一份），網頁最多等 budget 秒；等不到 → 回上一次成功的整板（每項本來就帶自己的 asof，
    另標 stale 與 fetched_at＝那次抓取時間），沒有就丟 req_budget.Pending（路由回 503 load_pending，不補假值）。"""
    import req_budget as _rb
    if not _rb.in_request():
        return fetch_world_board()
    if _cache_get("world_board", 600):
        return fetch_world_board()                   # 快取還新鮮：原函式第一步就回同一份快取
    wait = _WORLD_WEB_WAIT if budget is None else budget
    try:
        return _rb.run("world_board", lambda: fetch_world_board(force=True), wait)
    except _rb.Pending:
        e = _cache.get("world_board")
        old = e.get("data") if isinstance(e, dict) else None
        if isinstance(old, dict) and old.get("at"):
            return dict(old, stale=True, fetched_at=old.get("at"))
        raise


# ════════════════════════════════════════════════
# K線
# ════════════════════════════════════════════════
def _tw_trading_hours_now() -> bool:
    """
    ★ 新增：2026-09-16——判斷現在是不是台股盤中（週一~五 09:00~13:30，
    Asia/Taipei）。用來讓 fetch_ohlcv 的快取在盤中比平常更快過期
    （見下方 _effective_ohlcv_ttl 說明），跟盤中是否有「即時報價」無關
    ——這裡抓的仍然是日K，只是讓「今天這根還在走的日K」在盤中不會被
    卡在舊快取裡長達一小時不更新。
    """
    try:
        now_tw = datetime.now(timezone.utc) + timedelta(hours=8)
        if now_tw.weekday() >= 5:
            return False
        minutes = now_tw.hour * 60 + now_tw.minute
        return 9 * 60 <= minutes <= 13 * 60 + 30
    except Exception:
        return False

def _effective_ohlcv_ttl() -> int:
    # ★ 新增：2026-09-16——稽核發現 fetch_ohlcv 的快取 TTL 固定 3600 秒
    # （config.SYSTEM["cache_ttl_sec"]），不分盤中盤後一律套用同一個值。
    # 本系統目前只在盤後 16:30 跑每日掃描，1小時快取原本問題不大；但
    # /api 系列端點在使用者盤中打開網站查看個股時，也是呼叫同一個
    # fetch_ohlcv，此時如果剛好命中舊快取，看到的「今天」這根日K收盤價
    # 可能是一小時前的價格，跟使用者盤中緊盯行情的預期不符（「資訊更新
    # 速度」問題之一）。這裡把盤中的快取時間縮短到 5 分鐘，盤後/非交易
    # 日則維持原本 1 小時，避免非交易時段做沒必要的重複外部 API 請求。
    return 300 if _tw_trading_hours_now() else SYSTEM["cache_ttl_sec"]

# ★ 新增：2026-09-24——見 state_store.py 的 ohlcv_bars 表說明。fetch_ohlcv()
# 原本每次都對 yfinance 要整段歷史（daily 1年/weekly 5年/hourly 90天），
# 是先前稽核記錄過的最大速度瓶頸（單次全市場掃描約7分鐘）。這裡改成兩層：
# 持久化的 Postgres 快取（跨部署/跨process存活）當底層資料，只在快取缺資料
# 或缺口太大（例如系統停機很久沒更新）時才整段重抓，平常只需要對 yfinance
# 要「快取最新日期之後」的新增K棒（通常1~2根），下載量跟等待時間大幅縮小。
# 模組層級的 _cache（TTL 5分鐘~1小時）維持在最外層，同一個 process 內短時間
# 重複呼叫（例如同一次掃描不同函式都要同一檔的日K）仍然直接命中記憶體、
# 連資料庫都不用查。
_OHLCV_MAX_GAP_DAYS = {"daily": 30, "weekly": 90, "hourly": 10}

def _bar_is_final(tf_key: str, date_str: str, now=None):
    """★ 2026-11-12 逐棒資料契約階段 1（LIVE10 缺口，使用者核准）：判定一根 yfinance K 棒
    在「現在」是否已定案。規則（台北時間，保守近似）：
      - daily：該日 14:30 後視為定案（13:30 收盤＋定案緩衝；當日盤中抓到＝暫定 0）。
      - weekly：yfinance 週棒以週一為 bar_date，該週週五 14:30 後定案。
      - hourly：bar_date 含起始時間，起始 +1 小時後定案。
    判不出來回 None（存 NULL、不猜）。官方棒/FinMind 棒不走此函式（本就只給定案資料）。"""
    if now is None:
        now = (datetime.now(timezone.utc) + timedelta(hours=8)).replace(tzinfo=None)
    try:
        if tf_key == "hourly":
            start = datetime.strptime(date_str[:16], "%Y-%m-%d %H:%M")
            return 1 if now >= start + timedelta(hours=1) else 0
        bd = datetime.strptime(date_str[:10], "%Y-%m-%d")
        if tf_key == "weekly":
            return 1 if now >= bd + timedelta(days=4, hours=14, minutes=30) else 0
        return 1 if now >= bd + timedelta(hours=14, minutes=30) else 0
    except Exception:
        return None


def _now_tpe_iso() -> str:
    return (datetime.now(timezone.utc) + timedelta(hours=8)).replace(tzinfo=None).isoformat(timespec="seconds")


def _yf_rows_to_bars(h, tf_key: str = "daily") -> List[Dict]:
    # ★ 修正：2026-09-24——hourly 時框如果跟 daily/weekly 一樣只存日期（不含
    # 時間），同一天內好幾根小時K會全部落在同一個 bar_date，寫進
    # ohlcv_bars（PRIMARY KEY 是 ticker+tf_key+bar_date）就會互相覆蓋掉，
    # 只留當天最後寫入的那一根，等於持久化之後小時線的盤中細節全部消失。
    # 原本純記憶體版本沒有這個問題（dates 只是顯示用的標籤，closes/highs/lows
    # 等數值陣列本身仍保留每一根），但這裡要拿 bar_date 當資料庫主鍵，必須
    # 用足以區分同一天內每一根K棒的字串——hourly 用完整時間戳記，
    # daily/weekly 維持只存日期（跟原本行為一致，也符合這兩種週期本來就是
    # 一天最多一根的特性）。
    use_time = tf_key == "hourly"
    rows = []
    for d, row in h.iterrows():
        try:
            o,hi,lo,c,v = float(row["Open"]),float(row["High"]),float(row["Low"]),float(row["Close"]),float(row["Volume"])
        except Exception:
            continue
        if c <= 0 or not all(math.isfinite(x) for x in (o, hi, lo, c, v)):   # 12/27：空值（NaN）躲得過 c<=0，會存成壞 K 棒
            continue
        date_str = d.strftime("%Y-%m-%d %H:%M") if use_time else str(d.date())
        # ★ 2026-11-12 逐棒資料契約階段 1：每棒帶 is_final/session/source/source_time（血緣）
        rows.append({"date": date_str, "open": round(o,2), "high": round(hi,2),
                      "low": round(lo,2), "close": round(c,2), "volume": int(v//1000),
                      "is_final": _bar_is_final(tf_key, date_str),
                      "session": "intraday" if use_time else "regular",
                      "source": "yfinance", "source_time": _now_tpe_iso()})
    return rows

_obar_stats = {"checked": 0, "replaced": 0, "appended": 0, "held": 0, "mismatch": 0, "by_source": {}, "samples": [], "at": None}


_exdiv_day = {"day": None, "codes": frozenset(), "at": 0.0}


def _exdiv_on(day: str) -> frozenset:
    """官方除權息名單裡 day 這天的代號；名單讀不到就是空集合。同一天 10 分鐘內不重讀（掃描會逐檔問）。"""
    c = _exdiv_day
    if c["day"] == day and time.time() - c["at"] < 600:
        return c["codes"]
    try:
        import calendar_events
        codes = frozenset(str(x.get("code") or "").strip() for x in (calendar_events.get_ex_dividend(days=60) or {}).get("items") or []
                          if x.get("date") == day)
    except Exception as e:
        logger.warning(f"除權息名單讀取失敗（{type(e).__name__}），官方日 K 照原本規則補接")
        codes = frozenset()
    c.update(day=day, codes=codes, at=time.time())
    return codes


_OBAR_HELD_KEY = "obar_held"
_obar_held = {"load": True, "days": {}}                # {ticker: 因價格基準不同而沒補接的那天}；重啟後讀回，隔天才不會把新基準直接接在舊價後面
_obar_held_lock = threading.Lock()


def _obar_held_load(store) -> None:
    """重啟後讀回一次（呼叫端已拿鎖）。讀取失敗就丟例外：這次先不補接，也不可當成「沒有保留」寫回去（1/1 審查）。"""
    if _obar_held["load"]:
        st, v = store.read_meta(_OBAR_HELD_KEY)
        if st == "error":
            raise RuntimeError("除權息保留清單無法讀取，這次先不補接")
        _obar_held.update(load=False, days=dict(v) if isinstance(v, dict) else {})


def _obar_held_day(ticker: str, last_day: str) -> Optional[str]:
    """這檔是不是還有沒補到的除權息日（還原價更新到那天之後就自動解除）。"""
    from state_store import store
    with _obar_held_lock:
        _obar_held_load(store)
        d = _obar_held["days"].get(ticker)
        return d if d and d > last_day else None


def _obar_hold(ticker: str, day: str) -> None:
    from state_store import store
    with _obar_held_lock:
        _obar_held_load(store)
        if _obar_held["days"].get(ticker) == day:
            return
        old = (datetime.strptime(day, "%Y-%m-%d") - timedelta(days=40)).strftime("%Y-%m-%d")      # 超過快取最大缺口的不用留
        _obar_held["days"] = {**{t: d for t, d in _obar_held["days"].items() if d >= old}, ticker: day}
        store.set_meta(_OBAR_HELD_KEY, _obar_held["days"])


def _bar_basis_break(code: str, last: Optional[Dict], bar: Dict) -> Optional[str]:
    """要補接的官方 K 棒和快取最後一根是不是同一個價格基準（12/30 站主核准先準備）。
    快取是還原價；除權息、減資當天官方價是新基準，直接接上去會變成一根假的大跌。回傳不能接的原因，可以接回 None。
    ① 官方除權息名單有這檔；② 官方漲跌推回的參考價和前一個交易日的收盤差超過 0.3%；③ 官方標示不比價、而價差超過 11%。
    bar 有 "change" 這一欄（官方日行情、FinMind）才做 ②③；只有盤後即時報價時只看 ①。"""
    try:
        day, close = str(bar["date"])[:10], float(bar["close"])
        lc, ld = float((last or {}).get("close") or 0), str((last or {}).get("bar_date") or (last or {}).get("date") or "")[:10]
        if lc <= 0 or not ld or ld >= day:
            return None
        if code in _exdiv_on(day):
            return "除權息日"
        if "change" not in bar:
            return None
        chg = bar["change"]
        if chg is None:
            return "官方標示不比價" if abs(close / lc - 1) > 0.11 else None
        if ld == prev_trading_day(datetime.strptime(day, "%Y-%m-%d")) and abs((close - float(chg)) / lc - 1) > 0.003:
            return "參考價和前一日收盤不同"
    except Exception as e:
        logger.warning(f"_bar_basis_break {code}: {type(e).__name__}")
    return None


def _apply_official_bar(ticker: str):
    """日線最後一根改以官方為準：官方（證交所／櫃買 OpenAPI，或 MIS 盤後定案）的最新交易日 K 棒，
    取代同日的 Yahoo K 棒；Yahoo 還沒有這天就直接補上。訊號是用這根「剛收盤的 K 棒」算的，
    Yahoo 收盤後曾被事後修正，會讓同一天兩次掃描結果差很多。同日收盤價差 >0.3% 記為不一致（含樣本）。"""
    try:
        import stock_universe as su
        from state_store import store
        code = ticker.split(".")[0]
        ob = su.get_official_bar(code)
        if not ob:
            return
        last_bars = store.get_cached_ohlcv_bars(ticker, "daily", limit=1)
        last = last_bars[0] if last_bars else None
        ld = (last or {}).get("bar_date") or (last or {}).get("date") or ""
        ld = ld[:10]
        if ld and ob["date"] < ld:
            return
        st = _obar_stats
        st["checked"] += 1
        st["at"] = time.time()
        # ★ 2026-11-12 逐棒資料契約階段 1：官方棒＝定案（is_final=1）、source＝官方來源名
        new = {"date": ob["date"], "open": round(ob["open"], 2), "high": round(ob["high"], 2),
               "low": round(ob["low"], 2), "close": round(ob["close"], 2), "volume": int(ob["volume"]),
               "is_final": 1, "session": "regular",
               "source": str(ob.get("source") or "official"), "source_time": _now_tpe_iso()}
        if last and ld == ob["date"]:
            if last["close"] and abs(last["close"] / new["close"] - 1) > 0.003:
                st["mismatch"] += 1
                if len(st["samples"]) < 10:
                    st["samples"].append([ticker, ob["date"], last["close"], new["close"], ob["source"]])
            same = all(abs(float(last[k]) - new[k]) < 0.006 for k in ("open", "high", "low", "close")) \
                and int(last.get("volume") or 0) == new["volume"]
            if same and last.get("is_final") == 1:
                return                                  # 數字相同但還標暫定的要改成定案（12/28 找錯，日 K 審查 6）
            st["replaced"] += 1
        else:
            held = _obar_held_day(ticker, ld) if ld else None
            held = held if held and held < ob["date"] else None        # 同一天的重新核對（官方漲跌欄可能晚一點才補上）
            why = f"{held} 的除權息還沒更新到" if held else _bar_basis_break(code, last, ob)
            if why:                                     # 先不接：這檔維持上一個交易日，掃描照「日 K 不是最新」略過，等還原價一起更新
                st["held"] = st.get("held", 0) + 1
                if not held:
                    _obar_hold(ticker, ob["date"])
                logger.warning(f"{ticker} {ob['date']} {why}，還原日 K 還沒更新：先不補接官方 K 棒（{last['close']}→{new['close']}）")
                return
            st["appended"] += 1
        st["by_source"][ob["source"]] = st["by_source"].get(ob["source"], 0) + 1
        store.upsert_ohlcv_bars(ticker, "daily", [new])
    except Exception as e:
        logger.warning(f"_apply_official_bar {ticker}: {e}")


_WK_DIAG = {"day": "", "n": 0}


def _weekly_diag(ticker, cached, inc, full) -> None:
    """只寫日誌（站主 12/30 核准的診斷）：週線對不上時，把快取、指定起始日、整段三份的日期與收盤並排，
    用來查 Yahoo 兩種問法的一週起算日是否不同。不多抓、不改任何數值；一天最多 20 筆，出錯不影響抓取。"""
    try:
        day = _now_tpe_iso()[:10]
        if _WK_DIAG["day"] != day:
            _WK_DIAG.update(day=day, n=0)
        if _WK_DIAG["n"] >= 20:
            return
        _WK_DIAG["n"] += 1
        inc, full = (_yf_rows_to_bars(x, "weekly") if x is not None and not x.empty else [] for x in (inc, full))

        def tail(rows):
            out = []
            for b in (rows or [])[-4:]:
                d = str(b.get("bar_date") or b.get("date") or "")[:10]
                out.append(f"{d}（{'一二三四五六日'[datetime.strptime(d, '%Y-%m-%d').weekday()]}）{b.get('close')}")
            return "、".join(out) or "無"
        logger.info(f"週K對照 {ticker}：快取 {tail(cached)}｜指定起始日 {tail(inc)}｜整段 {tail(full)}，整段共 {len(full)} 根，"
                    f"首根 {(full or [{}])[0].get('date', '—')}")
    except Exception as e:
        logger.info(f"週K對照 {ticker}：{type(e).__name__}")


def _fetch_ohlcv_incremental(ticker: str, tf_key: str) -> Optional[Dict]:
    from state_store import store
    tf = TIMEFRAMES.get(tf_key, TIMEFRAMES["daily"])
    last_date = None
    try:
        last_date = store.get_ohlcv_last_date(ticker, tf_key)
    except Exception as e:
        logger.warning(f"_fetch_ohlcv_incremental {ticker}/{tf_key}: 讀取快取最新日期失敗: {e}")

    # ★ 修正：2026-09-24——hourly 快取的 bar_date 現在含時間（"%Y-%m-%d %H:%M"，
    # 見 _yf_rows_to_bars 說明），跟 daily/weekly 純日期格式不同，這裡取日期
    # 部分來算距今天數/當作 yfinance start= 參數，兩種時框都能正確解析。
    last_date_only = (last_date.split(" ")[0] if last_date else None)

    need_full = last_date is None
    _hold_tail = False
    if not need_full:
        try:
            # ★ 2026-12-04（Codex 抓資料審查 #3）：原本「帶時區 − 不帶時區」相減必丟 TypeError，被 except 接住後
            # 每次都 need_full＝整段重抓，增量更新從來沒生效（多打 Yahoo、多寫資料庫）。改成台北日期相減
            _today_tpe = (datetime.now(timezone.utc) + timedelta(hours=8)).date()
            gap_days = (_today_tpe - datetime.strptime(last_date_only, "%Y-%m-%d").date()).days
            if gap_days > _OHLCV_MAX_GAP_DAYS.get(tf_key, 30):
                need_full = True
        except Exception:
            need_full = True

    if not YFINANCE_OK:
        # 沒有 yfinance 可用時，退而求其次直接用資料庫裡現有的快取（可能是舊的，
        # 總比完全沒資料好；真正的新鮮度問題會反映在 get_ohlcv_cache_stats()）。
        need_full = False
        if last_date is None:
            return None
    else:
        try:
            if need_full:
                _OHLCV_MODE["full"] += 1
                h = _yf_history(ticker, period=tf["period"], interval=tf["interval"], auto_adjust=True)
            else:
                _OHLCV_MODE["incr"] += 1
                # start 用「快取最後一天」當天（含）重抓，蓋掉可能因為盤中提早
                # 抓取而不是定案收盤價/收盤K棒的那部分，其餘全部沿用快取，
                # 不用重抓整段歷史。
                _st = (datetime.strptime(last_date_only, "%Y-%m-%d") - timedelta(days=7 if tf_key != "weekly" else 21)).strftime("%Y-%m-%d")
                h = _yf_history(ticker, start=_st, interval=tf["interval"], auto_adjust=True)
                # ★ 新增：還原價漂移防護——auto_adjust=True 的歷史價會在除權息日整段被重新調整，
                # 增量更新只覆蓋最後一天，舊快取就會與新資料差一個固定比例（K線出現假跳空，
                # 影響均線／ATR／停損）。以重疊的那一根為準：若新抓與快取同日收盤差>0.3%，整段重抓。
                # ★ 2026-12-04（Codex #3）：增量真的生效後，漂移防護要保守：
                #   ① 重疊那根對不上（還原價漂移）→ 整段重抓；整段重抓失敗就「這次不寫」，不把新還原基準的尾段
                #     接在舊基準的歷史後面（混合序列會造成假跳空、ATR／停損偏差）。快取維持一致的舊序列。
                #   ② 新資料裡找不到重疊那根（無法驗證）或檢查本身出錯 → 照舊整段重抓（等同修正前的行為）。
                _need_redo = _drift = False
                ov = None
                try:
                    if h is not None and not h.empty:
                        ov = store.get_cached_ohlcv_bars(ticker, tf_key, limit=2)
                        if len(ov) >= 2:  # 用「倒數第二根」(已定案) 比對，避免盤中未收盤的末棒誤判
                            nb = {b["date"]: b for b in _yf_rows_to_bars(h, tf_key)}
                            cb = ov[0]
                            k = cb.get("bar_date")
                            if k not in nb:
                                _need_redo = True
                            elif cb["close"] > 0 and abs(nb[k]["close"] / cb["close"] - 1) > 0.003:
                                logger.warning(f"{ticker}/{tf_key} 還原價漂移 {cb['close']}→{nb[k]['close']}，整段重抓")
                                _need_redo = _drift = True
                except Exception as _e:
                    logger.warning(f"{ticker} 漂移檢查失敗，改整段重抓: {_e}")
                    _need_redo = True
                if _need_redo:
                    _OHLCV_MODE["redo"] += 1
                    _h2 = _yf_history(ticker, period=tf["period"], interval=tf["interval"], auto_adjust=True)
                    if tf_key == "weekly":
                        _weekly_diag(ticker, ov, h, _h2)
                    if _h2 is not None and not _h2.empty:
                        h = _h2
                    else:
                        logger.warning(f"{ticker}/{tf_key} 需整段重抓但沒拿到資料：本次不寫入，沿用快取")
                        _OHLCV_MODE["skip"] += 1
                        h = None
                        # 12/28（找錯，日 K 審查 2）：確定還原價變了才不接官方末棒（新基準接在舊基準後面＝假跳空）；
                        # 只是 Yahoo 缺一天、無從核對時照舊接，否則這檔整天沒有今天的 K 棒（獨立複查 9）
                        _hold_tail = _drift
            if h is not None and not h.empty:
                new_bars = _yf_rows_to_bars(h, tf_key)
                if new_bars:
                    store.upsert_ohlcv_bars(ticker, tf_key, new_bars)
            elif need_full:
                return None  # 整段重抓卻拿不到任何資料，這檔真的沒資料可用
        except Exception as e:
            logger.warning(f"_fetch_ohlcv_incremental {ticker}/{tf_key}: yfinance 抓取失敗（改用快取既有資料）: {e}")
            if last_date is None:
                return None

    if tf_key == "daily" and not _hold_tail:
        _apply_official_bar(ticker)
    cached = store.get_cached_ohlcv_bars(ticker, tf_key, limit=tf["bars"] + 20)
    cached = [b for b in cached if (b.get("volume") or 0) > 0][-tf["bars"]:]
    if len(cached) < 20:
        return None
    closes  = [b["close"]  for b in cached]
    opens   = [b["open"]   for b in cached]
    highs   = [b["high"]   for b in cached]
    lows    = [b["low"]    for b in cached]
    volumes = [b["volume"] for b in cached]
    dates   = [b["bar_date"] if "bar_date" in b else b["date"] for b in cached]
    if not closes or closes[-1] <= 0:
        return None
    _lb = cached[-1]   # ★ 2026-11-12 逐棒資料契約階段 2：帶出末棒血緣（NULL＝舊棒無紀錄，不猜）
    return {
        "ticker": ticker, "tf_key": tf_key, "label": tf["label"],
        "closes": closes, "opens": opens, "highs": highs, "lows": lows,
        "volumes": volumes, "dates": dates,
        "current_price": closes[-1],
        "prev_close":    closes[-2] if len(closes)>1 else closes[-1],
        "change_pct":    round((closes[-1]-closes[-2])/closes[-2]*100,2) if len(closes)>1 else 0,
        "bar_count":     len(closes), "source": "ohlcv_cache",
        "last_bar_final": _lb.get("is_final"), "last_bar_source": _lb.get("source"),
        "last_bar_source_time": _lb.get("source_time"), "last_bar_session": _lb.get("session"),
    }

def fill_from_finmind(ticker: str) -> int:
    """使用者查個股時用：Yahoo／官方日 K 若還停在舊的一天，就用 FinMind 把最新交易日補進快取。
    只在個股查詢呼叫（每次最多 1 次 FinMind 請求，15 分鐘快取），不放進全市場掃描，避免耗光額度。"""
    try:
        import finmind_data as finmind
        from state_store import store
        code = ticker.split(".")[0]
        last = store.get_ohlcv_last_date(ticker, "daily")
        if not last:
            return 0
        new = finmind.newer_bars(code, last)
        if not new:
            return 0
        # 12/30：FinMind 是未還原價；一根接一根核對，跨過除權息日就整段不寫進還原序列（前一根用快取最後一根開始）
        _pb = (store.get_cached_ohlcv_bars(ticker, "daily", limit=1) or [None])[-1]
        if _obar_held_day(ticker, str(last)[:10]) or any(_bar_basis_break(code, p, b) for p, b in zip([_pb] + new, new)):
            logger.warning(f"{ticker} FinMind 補 K 線：區間內有除權息或不比價的日子，不寫入（等還原價更新）")
            return 0
        # ★ 2026-11-12 逐棒資料契約階段 1：FinMind 只給已收盤交易日 → 定案
        for _b in new:
            _b.setdefault("is_final", 1)
            _b.setdefault("session", "regular")
            _b.setdefault("source", "finmind")
            _b.setdefault("source_time", _now_tpe_iso())
        store.upsert_ohlcv_bars(ticker, "daily", new)
        _cache_clear(f"ohlcv_{ticker}_daily")
        logger.info(f"FinMind 補 K 線 {ticker}: +{len(new)} 根（至 {new[-1]['date']}）")
        return len(new)
    except Exception as e:
        logger.warning(f"fill_from_finmind {ticker}: {e}")
        return 0

_DISPLAY_OHLCV = {}      # ticker -> {"at": ts, "data": dict|None}


def display_ohlcv_from_finmind(ticker: str, days: int = 400) -> Optional[Dict]:
    """★ 2026-12-02：個股頁「顯示專用」日 K 備援——Yahoo 完全沒有這檔（例如 ETN 020020、部分新掛牌 ETF），
    fetch_ohlcv() 回空時，用 FinMind TaiwanStockPrice（證交所／櫃買官方日行情）組一份日 K 給畫面看。
    刻意「不」寫進共用的 ohlcv 快取表（scanner、shadow 讀同一張表，寫入會間接改變策略輸入；Codex 2026-12-02 審查）。
    成交量保留小數張（冷門 ETN 一天可能不到 1 張），不把它截成 0 而丟掉整根。取不到時 10 分鐘內不重查（負快取）。"""
    now = time.time()
    c = _DISPLAY_OHLCV.get(ticker)
    if c and now - c["at"] < (900 if c["data"] else 600):
        return c["data"]
    data = None
    try:
        import finmind_data as finmind
        if not finmind.research_budget_ok():
            return None                    # 額度留給選股掃描
        res = finmind.research_call(finmind.fm_get, "TaiwanStockPrice", ticker.split(".")[0], finmind._day(-days))
        bars = []
        for r in res.get("rows") or []:
            o, h, l, cl, v = (finmind._f(r.get(k)) for k in ("open", "max", "min", "close", "Trading_Volume"))
            if None in (o, h, l, cl, v) or cl <= 0 or v <= 0 or h < l:
                continue
            bars.append((str(r["date"])[:10], o, h, l, cl, round(v / 1000, 3)))
        bars.sort()
        if res.get("ok") and len(bars) >= 2:
            closes = [b[4] for b in bars]
            data = {"ticker": ticker, "tf_key": "daily", "label": "日線",
                    "dates": [b[0] for b in bars], "opens": [b[1] for b in bars], "highs": [b[2] for b in bars],
                    "lows": [b[3] for b in bars], "closes": closes, "volumes": [b[5] for b in bars],
                    "current_price": closes[-1], "prev_close": closes[-2],
                    "change_pct": round((closes[-1] - closes[-2]) / closes[-2] * 100, 2),
                    "bar_count": len(bars), "source": "finmind_display", "display_only": True,
                    "adjusted": False,         # 交易所原始成交價，沒有還原除權息與分割；畫面據此標示、不算報酬（12/27）
                    "stale": bool(res.get("stale")), "last_bar_final": 1, "last_bar_source": "finmind",
                    "last_bar_session": "regular"}
    except Exception as e:
        logger.warning(f"display_ohlcv_from_finmind {ticker}: {e}")
    _DISPLAY_OHLCV[ticker] = {"at": now, "data": data}
    if len(_DISPLAY_OHLCV) > 200:
        for k in sorted(_DISPLAY_OHLCV, key=lambda k: _DISPLAY_OHLCV[k]["at"])[:50]:
            _DISPLAY_OHLCV.pop(k, None)
    return data


def fetch_ohlcv(ticker: str, tf_key: str = "daily") -> Optional[Dict]:
    cache_k = f"ohlcv_{ticker}_{tf_key}"
    if c := _cache_get(cache_k, _effective_ohlcv_ttl()):
        return c
    try:
        result = _fetch_ohlcv_incremental(ticker, tf_key)
    except Exception as e:
        logger.warning(f"fetch_ohlcv {ticker} {tf_key}: {e}")
        return None
    if not result:
        return None
    return _cache_set(cache_k, result)

def fetch_all_timeframes(ticker: str) -> Optional[Dict]:
    result = {}
    tf_keys = ["weekly", "daily", "hourly"]
    for i, tf_key in enumerate(tf_keys):
        d = fetch_ohlcv(ticker, tf_key)
        if d: result[tf_key] = d
        # ★ 修正：2026-09-03——原本每個時間週期抓完都 sleep 0.3 秒，包含最後一個
        # （hourly）抓完之後也白白等一次，這個 ticker 的所有工作其實都做完了，
        # 這 0.3 秒純粹浪費（scanner.py 現在已改成多檔並行，每檔的總耗時
        # 直接影響整體吞吐量，不需要的等待要拿掉）。只在還有下一個時間週期
        # 要抓時才需要間隔。
        if i < len(tf_keys) - 1:
            time.sleep(0.1)
    return result if "daily" in result else None

_price_src: Dict = {"fugle": 0, "yahoo": 0, "diff": [], "at": None}


def _fugle_last_price(code: str):
    """富果（Fugle）即時報價：lastPrice（盤中即時成交價），盤後退回 closePrice。失敗回 None。"""
    if not FUGLE_API_KEY:
        return None
    try:
        try:
            import realtime as _rt
            if not _rt.fugle_take(0):   # 共用每分鐘額度：滿了就不送（改由呼叫端的 Yahoo 退路；Codex 12/08 第 8 輪）
                return None
        except Exception:
            pass
        r = requests.get(f"{FUBON_PUBLIC_BASE}/stock/intraday/quote/{code}",
                         headers={**HEADERS, "X-API-KEY": FUGLE_API_KEY}, timeout=(3, 6))
        if r.status_code != 200:
            return None
        j = r.json()
        v = j.get("lastPrice") or j.get("closePrice")
        return round(float(v), 2) if v else None
    except Exception:
        return None


def fetch_batch_current_prices(tickers: List[str]) -> Dict[str, float]:
    """盤中現價。★ 2026-10-06：優先用富果即時報價（真正的即時成交價），抓不到才退回 Yahoo 日線最後一筆
    （Yahoo 台股有延遲，且是還原價）；同時記錄兩邊差異，之後可在日誌核對準確度。"""
    if not tickers: return {}
    out = {}
    try:
        diffs = []
        yh = _fetch_batch_yahoo(tickers) if YFINANCE_OK else {}
        for t in tickers:
            code = t.split(".")[0]
            fp = _fugle_last_price(code)
            if fp:
                out[t] = fp
                _price_src["fugle"] += 1
                if t in yh and yh[t]:
                    diffs.append((t, fp, yh[t], round((yh[t] / fp - 1) * 100, 2)))
            elif t in yh:
                out[t] = yh[t]
                _price_src["yahoo"] += 1
        _price_src["diff"] = diffs[-20:]
        _price_src["at"] = time.time()
        if diffs:
            logger.info("盤中現價來源比對（代號, 富果, Yahoo, 差%）: " + "; ".join(str(d) for d in diffs))
        elif tickers and not out:
            logger.warning("盤中現價：富果與 Yahoo 都抓不到")
        return out
    except Exception as e:
        logger.error(f"fetch_batch_current_prices: {e}")
        return out


def _fetch_batch_yahoo(tickers: List[str]) -> Dict[str, float]:
    if not YFINANCE_OK or not tickers: return {}
    prices = {}
    try:
        for i in range(0, len(tickers), 50):
            chunk = tickers[i:i+50]
            data  = yf.download(" ".join(chunk), period="2d", interval="1d",
                                 auto_adjust=True, progress=False)
            if data.empty: continue
            close_data = data["Close"] if "Close" in data else data
            if hasattr(close_data, "columns"):
                for t in chunk:
                    if t in close_data.columns:
                        vals = close_data[t].dropna()
                        if len(vals) > 0:
                            prices[t] = round(float(vals.iloc[-1]), 2)
            time.sleep(0.5)
    except Exception as e:
        logger.error(f"fetch_batch: {e}")
    return prices


# ════════════════════════════════════════════════
# 法人數據
# ════════════════════════════════════════════════
_inst_lock = threading.Lock()
_inst_fail_until: Dict = {}
_inst_meta: Dict = {"date": None, "n": 0, "ok": None, "err": None, "secs": None, "at": None}


def inst_status() -> Dict:
    """給系統檢查／掃描紀錄用：最近一次三大法人資料的取得狀況。"""
    return dict(_inst_meta)


def inst_partial(rows: Dict) -> bool:
    """有資料但檔數明顯少於平常（上市平常約 1,320～1,350 檔）：只拿到一部分。"""
    return 0 < len(rows or {}) < _INST_MEMO_MIN


def _lots(shares: int) -> int:
    """股數換算成張（四捨五入，正負對稱）。"""
    return int((abs(shares) + 500) // 1000) * (1 if shares >= 0 else -1)


# ★ 2026-12-01：www.twse.com.tw 從 Render 持續逾時或回非 JSON（2026-11-30 19:00～12-01 12:12）。
# 主機失敗時改用證交所另一台主機 wwwc.twse.com.tw 取同一份報表（twse_http.get，兩台逐檔查證相同），
# 主機失敗後 20 分鐘內直接走 wwwc；兩台都失敗才走 FinMind 等其他備援。
import twse_http
import inst_dealer


def _twse_www_down() -> bool:
    return twse_http.www_down()


_T86_BUSY = ("忙碌", "稍候", "稍後", "過多")


def _t86_busy(stat) -> bool:
    """T86 回的 stat 是不是「暫時性忙碌」（不是該日無資料）。12/08 第 2 輪審查：用黑名單——
    除了 OK 與這些忙碌字樣（含空字串），其他 stat（例如「沒有符合條件的資料」「查詢日期大於…」）照舊當該日無資料。"""
    st = str(stat or "").strip()
    return not st or any(w in st for w in _T86_BUSY)


_T86_NUM_RE = _re_mod.compile(r"^[+-]?\d[\d,]*$")


def _t86_num_ok(v) -> bool:
    """數字欄：可帶一個正負號與千分逗號，或「-」／空白（原本口徑當 0）。第 6 輪審查：不接受「--1」這類格式。"""
    if not isinstance(v, str):
        return False
    t = v.strip()
    return t in ("-", "") or bool(_T86_NUM_RE.match(t))


def _t86_row_ok(r) -> bool:
    """一列 T86 是否完整可解析：至少 19 欄、有代號，外資[4]／投信[10]／合計[18] 是數字（第 5 輪審查）。"""
    return (isinstance(r, list) and len(r) > 18 and isinstance(r[0], str) and r[0].strip() != ""
            and isinstance(r[1], str)
            and all(_t86_num_ok(r[i]) for i in (4, 10, 18)))


def _t86_usable_for(date_str: str):
    """get_both 用：這台主機的 T86 回應能不能直接採用。stat OK 且日期相符（或沒有日期欄），或明確的「無資料」類 stat。
    忙碌、或 stat OK 但日期不符，改試另一台（12/08 Codex 審查 #4、第 2 輪）。"""
    def ok(j):
        j = j or {}
        st = str(j.get("stat") or "")
        if st == "OK":
            rd = str(j.get("date") or "")
            rows = j.get("data") or []
            # 沒有資料列、或沒有一列有完整欄位（≥19 欄），也改試另一台（第 3、4 輪審查）
            return any(_t86_row_ok(r) for r in rows) and (not rd or rd == date_str)
        return not _t86_busy(st)
    return ok


_T86_COLS = {4: ("外", "買賣超"), 10: ("投信", "買賣超"), 18: ("三大法人", "買賣超")}


def _t86_layout_error(j) -> str:
    """1/2：數字是照位置讀的，先核對官方給的欄位名稱；整欄大多是空白也不採用（空白會被當成 0）。沒問題回空字串。"""
    f = (j or {}).get("fields")
    if isinstance(f, list) and f:
        for i, words in _T86_COLS.items():
            if i >= len(f) or not all(w in str(f[i]) for w in words):
                return f"T86 第 {i + 1} 欄是「{str(f[i])[:20] if i < len(f) else '沒有'}」，和預期不符"
    rows = [r for r in (j or {}).get("data") or [] if _t86_row_ok(r)]
    for i in _T86_COLS:
        if rows and sum(r[i].strip() in ("", "-") for r in rows) > len(rows) / 2:
            return f"T86 第 {i + 1} 欄大多是空白"
    return ""


def _t86_parse(rows) -> Dict[str, Dict]:
    """T86 資料列（至少 19 欄）→ {代號: 外資／投信／合計／自營商（張）}。自動抓取與站主手動匯入共用。"""
    result = {}
    for row in rows:
        if not _t86_row_ok(row):
            continue          # 第 5 輪審查：欄位不完整的列整列不放，不把缺的買賣超補成 0
        try:
            code = row[0].strip(); name = row[1].strip()
            def pi(v): return int(v.replace(",", "").replace("+", "")) if v.strip() not in ("-", "") else 0
            # T86 欄位：[4]外陸資買賣超 [10]投信買賣超 [18]三大法人買賣超（2026-08-31 校正過）
            # ★ 2026-10-06 單位修正：T86 回傳的是「股」，下游門檻（>200、>500）與顯示都是「張」，
            # 原本沒換算，等於外資只要買超 201 股就加分（訊號上看到「外資買超 +21,838,869張」即此錯誤）。
            # 四捨五入成張（原本 int() 直接截斷，例如 -1,999 股顯示 -1 張）
            fn = _lots(pi(row[4])) if len(row) > 4 else 0
            tn = _lots(pi(row[10])) if len(row) > 10 else 0
            tt = _lots(pi(row[18])) if len(row) > 18 else 0
            # 12/06 UI5：自營商（含外資自營商）＝合計−外資−投信，用原始股數相減後才換算張（不用各自取整後的張數相減）
            dn = inst_dealer.from_shares(pi(row[18]), pi(row[4]), pi(row[10])) if len(row) > 18 else None
            result[code] = {"name": name, "foreign_net": fn, "trust_net": tn, "total_net": tt, "dealer_net": dn,
                            "signal": "strong_buy" if fn > 500 and tn > 0 else "buy" if fn > 100 else "strong_sell" if fn < -500 else "sell" if fn < -100 else "neutral"}
        except Exception:
            continue
    return result


def _inst_try(date_str: str):
    """抓某一天的 T86（三大法人買賣超日報）。selectType=ALLBUT0999 排除權證／牛熊證，
    資料量從約 2 萬列降到約 1 千多列（2026-10-05 實測：用 ALL 時回應巨大，Render 上 15 秒讀取逾時，
    掃描時 6 檔同時各自重抓、失敗又不記錄，造成每批從 20 秒拖到 2 分鐘以上）。
    回傳 (result_dict, status) ；status: ok / empty（該日無資料）/ error"""
    url = f"https://www.twse.com.tw/fund/T86?response=json&date={date_str}&selectType=ALLBUT0999"
    last_err = None
    # 12/08（Codex 審查 #2）：整次抓取的時間上限。超過就不再開始新的請求（已送出的請求仍受 timeout 限制），
    # 最壞情況與原本相近（約 2 分鐘），不讓雙主機重試把掃描或持鎖的網頁請求拖得更久。
    deadline = time.time() + _INST_BUDGET
    for attempt in range(_INST_TRIES):
        if attempt:
            if time.time() + _INST_RETRY_PAUSE + 6 >= deadline:
                break                               # 等完也沒時間再試：保留第 1 輪的真正原因（第 3 輪審查）
            _time_mod.sleep(_INST_RETRY_PAUSE)     # 12/08：wwwc 的安全阻擋（HTTP 307）是短時間請求過多，隔幾秒再試
        try:
            # 12/08：兩台主機都試（www 冷卻中也會在 wwwc 失敗後再試 www），見 twse_http.get_both
            r = twse_http.get_both(url, headers=HEADERS, timeout=(5, 40), deadline=deadline,
                                  usable=_t86_usable_for(date_str), first_read=None if attempt else 20)      # 第 2 輪恢復原本的 40 秒：真的慢就等它，不多打一次
            if r.status_code != 200:
                last_err = f"HTTP {r.status_code}"; continue
            data = r.json()
            if data.get("stat") == "OK" and not data.get("data"):
                last_err = "stat OK 但報表沒有資料列"; continue      # 第 3 輪審查：不當成成功（空結果會被當成該日無資料）
            if data.get("stat") != "OK":
                if not _t86_busy(data.get("stat")):
                    return {}, "empty"
                last_err = f"stat {str(data.get('stat'))[:40]}"   # 兩台都回忙碌：不當成該日無資料
                continue
            rd = str(data.get("date") or "")
            if not rd:
                logger.warning(f"三大法人 T86 {date_str}：回應沒有日期欄，照用但不記住（無法核對日期）")
            if rd and rd != date_str:
                # 12/08（Codex 審查 #1）：回傳的報表日期和要求的不同，不採用（避免把別天的資料標成這一天）
                last_err = f"回傳日期 {rd} 與要求 {date_str} 不符"; continue
            bad = _t86_layout_error(data)
            if bad:
                last_err = bad; continue
            result = _t86_parse(data.get("data", []))
            _inst_tls.date = rd                  # 回應自己的日期（記憶前核對用；沒有日期欄時是空字串）
            if not result:
                last_err = "報表資料列全部無法解析"; continue        # 第 4 輪審查：不當成成功
            return result, "ok"
        except twse_http.HostsFailed as e:
            # 這一輪只有「超過時間上限未試」時，不蓋掉前一輪真正的失敗原因（第 3 輪審查）
            if last_err is None or any("超過時間上限未試" not in x for x in str(e).split("；")):
                last_err = str(e)[:200]
        except Exception as e:
            last_err = str(e)[:200]
    err = f"證交所 T86 {date_str} 兩台主機都取不到（{last_err or '超過時間上限'}）"
    _inst_meta["err"] = err
    _inst_tls.err = err                    # 給 _inst_day 用（每個執行緒各自一份，並行時不會拿到別天的錯誤）
    logger.warning(f"三大法人：{err}")
    return {}, "error"


_inst_tls = threading.local()
_INST_TRIES = 2
_INST_RETRY_PAUSE = 5
_INST_BUDGET = 75


_FM_DEALER_KINDS = ("Dealer_self", "Dealer_Hedging", "Foreign_Dealer_Self")   # FinMind 的自營商類別（與 finmind_data 同口徑）


def _inst_fm(date_str: str):
    """T86 取不到時的備援：FinMind 全市場個股三大法人買賣（TaiwanStockInstitutionalInvestorsBuySell，
    資料源同為證交所，單位為股）。為了和 T86 口徑一致：
    - 只取上市（market=TSE）代號，T86 本來就只有上市；不把上櫃納入，免得上櫃股憑空多出法人加減分。
    - 只接受日期等於要求日期的列；外資＝Foreign_Investor（T86「外陸資買賣超，不含外資自營商」）、
      投信＝Investment_Trust、三大法人合計＝該股所有身分別買賣超加總（T86「三大法人買賣超」）。
    - 外資或投信任一缺列的股票整檔不放（不補 0）。
    回傳 (result_dict, status)；status: ok / empty（FinMind 該日尚無資料）/ error"""
    try:
        import finmind_data as fd
        import stock_universe as su
        iso = f"{date_str[:4]}-{date_str[4:6]}-{date_str[6:]}"
        if fd.level_denied("TaiwanStockInstitutionalInvestorsBuySell"):
            # 12/08：目前 FinMind 帳號等級不支援全市場查詢（站主 12/01 決定維持現有等級），這條備援目前用不到；
            # 不再打 FinMind、也不把它寫成失敗原因（原本會蓋掉證交所真正的失敗原因，告警只看得到 FinMind）
            return {}, "unavailable"
        tse = {s["code"]: s.get("name") or "" for s in (su._get_raw_universe().get("stocks") or [])
               if s.get("market") == "TSE" and s.get("code")}
        if not tse:
            _inst_meta["err"] = _inst_tls.fm_err = "FinMind 備援：取不到上市代號清單"
            logger.warning(f"三大法人 {date_str}：{_inst_tls.fm_err}")
            return {}, "error"
        res = fd.fm_get("TaiwanStockInstitutionalInvestorsBuySell", None, iso, iso)
        if not res.get("ok"):
            # 只用本次呼叫回的 error（共用的 _stats["last_http"] 可能是別的資料集的狀態；第 3 輪審查）
            _inst_meta["err"] = _inst_tls.fm_err = f"FinMind 備援：{str(res.get('error'))[:120]}"
            logger.warning(f"三大法人 {date_str}：{_inst_tls.fm_err}")
            return {}, "error"
        by: Dict[str, Dict[str, int]] = {}
        for r in res.get("rows") or []:
            c = str(r.get("stock_id", "")).strip()
            if str(r.get("date", ""))[:10] != iso or c not in tse:
                continue
            try:
                by.setdefault(c, {})[str(r.get("name"))] = int(round(float(r.get("buy")) - float(r.get("sell"))))
            except (TypeError, ValueError):
                continue
        result = {}
        for c, v in by.items():
            if "Foreign_Investor" not in v or "Investment_Trust" not in v:
                continue
            fn, tn, tt = _lots(v["Foreign_Investor"]), _lots(v["Investment_Trust"]), _lots(sum(v.values()))
            # 12/06 UI5：同上，股數相減後換算（與 T86 同口徑：自營商含外資自營商）；這一檔完全沒有自營商類別
            # （Dealer_self、Dealer_Hedging、Foreign_Dealer_Self）時是 None（不是 0），畫面顯示「—」（UI5 第 2、3 輪審查）
            dn = (inst_dealer.from_shares(sum(v.values()), v["Foreign_Investor"], v["Investment_Trust"])
                  if any(k in _FM_DEALER_KINDS for k in v) else None)
            result[c] = {"name": tse[c], "foreign_net": fn, "trust_net": tn, "total_net": tt, "dealer_net": dn,
                         "signal": "strong_buy" if fn > 500 and tn > 0 else "buy" if fn > 100 else "strong_sell" if fn < -500 else "sell" if fn < -100 else "neutral"}
        return (result, "ok") if result else ({}, "empty")
    except Exception as e:
        _inst_meta["err"] = _inst_tls.fm_err = f"FinMind 備援：{type(e).__name__} {str(e)[:120]}"
        logger.warning(f"三大法人 {date_str}：{_inst_tls.fm_err}")
        return {}, "error"


def _inst_day(date_str: str):
    """某一天的三大法人：先證交所 T86（主機 www，失敗改備用主機 wwwc，見 twse_http）；兩台都連不上才改
    FinMind 同日資料（需贊助等級 token，免費等級會被拒、回 error）。
    T86 明確回「該日無資料」時照舊視為無資料，不改問 FinMind。回傳 (result, status, source)。"""
    memo = _inst_day_memo.get(date_str)
    if memo:
        return memo, "ok", "twse_t86"
    _inst_tls.err = _inst_tls.fm_err = _inst_tls.day_err = _inst_tls.date = None
    res, st = _inst_try(date_str)
    if st != "error":
        # 記住的條件：筆數正常，且回應自己標的日期就是這一天（Codex 第 2 輪 HIGH：缺日期欄的回應照用、不記住）
        if st == "ok" and len(res or {}) >= _INST_MEMO_MIN and getattr(_inst_tls, "date", None) == date_str:
            _inst_memo_put(date_str, res)
        return res, st, "twse_t86"
    t86_err = getattr(_inst_tls, "err", None) or f"證交所 T86 {date_str} 取不到"
    res, st = _inst_fm(date_str)
    if st == "empty":
        # 第 3 輪審查：證交所 T86 取不到時，FinMind 沒資料不能證明「該日無資料」，仍當成取不到（不往前一天找）
        _inst_tls.fm_err = "FinMind 備援該日也沒有資料"
        st = "error"
    if st == "ok":
        logger.warning(f"三大法人：證交所 T86 取不到 {date_str}，改用 FinMind 同日資料 {len(res)} 檔")
        return res, st, "finmind"
    if st == "unavailable":
        _inst_meta["err"] = _inst_tls.day_err = f"{t86_err}；FinMind 備援在目前帳號等級無法使用（全市場查詢需付費等級）"
        st = "error"
    elif st == "error":
        fm = getattr(_inst_tls, "fm_err", None) or "FinMind 備援取不到"
        _inst_meta["err"] = _inst_tls.day_err = f"{t86_err}；{fm}"
    return res, st, "finmind"


# ★ 2026-12-08：已成功取得的某一天 T86（傍晚公布後，晚上還可能修訂投信與合計；隔天早上由 inst_fix.recheck 核對並更新這份），同一程序內記住最近幾天，
# 之後要用同一天就不必再向證交所重抓。實例：12/07（一）22:00 掃描已取得 12/07 的 T86 1,346 檔，
# 但 inst_today 快取 6 小時後過期，12/08 08:20 綜合定案要回頭用 12/07 時又重抓一次，剛好兩台主機都失敗，
# 那一輪訊號就沒有法人加減分。這裡記住的是同一份證交所 T86（來源仍標 twse_t86），不是資料庫或其他來源。
_inst_day_memo: Dict[str, Dict] = {}
_INST_MEMO_DAYS = 6
_INST_PART_TRIES = 6
_INST_MEMO_MIN = 1000      # 上市 T86（排除權證）平常約 1,350 筆；筆數明顯偏少的回應照用但不記住，下次重抓（Claude 審查）


def _inst_memo_put(date_str: str, res: Dict):
    _inst_day_memo[date_str] = res
    for d in sorted(_inst_day_memo)[:-_INST_MEMO_DAYS]:
        _inst_day_memo.pop(d, None)


def _inst_prev_weekdays(ds: str, n: int) -> List[str]:
    """ds（YYYYMMDD）之前的 n 個平日，新到舊（連續長假時往前找前一交易日用；第 5 輪審查）。"""
    out, d = [], datetime.strptime(ds, "%Y%m%d")
    while len(out) < n:
        d -= timedelta(days=1)
        if d.weekday() < 5:
            out.append(d.strftime("%Y%m%d"))
    return out


def _tpe_today_str() -> str:
    return (datetime.now(timezone.utc) + timedelta(hours=8)).strftime("%Y%m%d")


def _inst_is_holiday(ds: str) -> bool:
    """YYYYMMDD 是不是官方休市日；查不到當成不是（不往更早的日子找）。"""
    try:
        return bool(_is_tw_market_holiday(datetime.strptime(ds, "%Y%m%d").replace(hour=9)))
    except Exception:
        return False


def _inst_before_publish() -> bool:
    """台北時間今天 15:00 前（T86 最早公布時間前；freshness 也從 15:00 才開始提早試抓）。"""
    now = datetime.now(timezone.utc) + timedelta(hours=8)
    return now.hour < 15


def _inst_ttl(cache_k: str) -> int:
    """當日 T86 還沒公布、先拿前一個交易日頂替時，只快取 15 分鐘（原本一律 6 小時，
    下午 3 點抓到昨天的資料會一直用到晚上 9 點，排行與個股頁都停在前一天）。"""
    if _inst_src.get(cache_k) == "db":
        return 180
    if _inst_few.get(cache_k):
        return 180                  # 12/28（找錯，審查 5）：筆數明顯偏少的只用 3 分鐘就重抓，不拿殘缺的用 6 小時
    if cache_k != "inst_today":
        return 6 * 3600
    today = (datetime.now(timezone.utc) + timedelta(hours=8)).strftime("%Y%m%d")
    return 6 * 3600 if _inst_used.get(cache_k) == today else 900


_inst_used: Dict[str, str] = {}
_inst_few: Dict[str, bool] = {}         # cache_k -> 這份的筆數明顯少於平常（_INST_MEMO_MIN）
_inst_src: Dict[str, str] = {}          # cache_k -> 這份快取的來源（twse_t86／finmind／db）


def inst_used_date(date_str=None) -> Optional[str]:
    """fetch_institutional_flow(date_str) 這份快取實際用的是哪一天（YYYY-MM-DD）；沒抓過或沒資料回 None。
    當天 T86 未公布時 today 會回退到前一個交易日，畫面要依這個日期標示，不能一律寫「今日」。"""
    d = str(_inst_used.get(f"inst_{date_str or 'today'}") or "")
    return f"{d[:4]}-{d[4:6]}-{d[6:8]}" if len(d) == 8 and d.isdigit() else None


def _inst_info_of(e, cache_k: str) -> Dict:
    """快取項目自己帶的日期／來源（寫入時一起放進去）；舊格式項目才退回模組狀態。"""
    inf = e.get("info") if isinstance(e, dict) else None
    if isinstance(inf, dict):
        return dict(inf)
    return {"date": _inst_used.get(cache_k), "stale": False, "source": _inst_src.get(cache_k)}


def _inst_cache_pair(cache_k: str):
    """讀出快取：(資料, 資訊)；過期或沒有回 None。資訊取自「資料本身所在」的那個快取項目（以物件身分比對），
    讀資料前後各取一次項目，任一次對得上就用它的資訊；都對不上（極少見的連續覆寫）當成沒命中，由呼叫端重查。
    （12/06 Codex 第 4 輪 #1：原本退回模組狀態的來源標記，並行覆寫時資料庫來源的資料可能被標成官方來源、讓掃描拿到）"""
    e0 = _cache.get(cache_k)
    data = _cache_get(cache_k, _inst_ttl(cache_k))
    if not data:
        return None
    for e in (e0, _cache.get(cache_k)):
        if isinstance(e, dict) and e.get("data") is data:
            return data, _inst_info_of(e, cache_k)
    return None


def _inst_stale_pair(cache_k: str):
    """網頁用的較早一天資料：(資料, 資訊)；沒有或超過 6 小時回 None。資料與日期存在同一個 tuple，一次讀出。"""
    e = _inst_stale.get(cache_k)
    if e and time.time() - e[0] < _INST_STALE_MAX_AGE:
        return e[1], {"date": str(e[2]), "stale": True, "source": "db"}
    return None


_INST_NONE = {"date": None, "stale": False, "source": None}
_inst_stale_miss: Dict[str, float] = {}      # cache_k -> 這個時間前不再查資料庫找較早一天（剛查過沒有）


def _weekdays_back(n: int, now=None) -> List[str]:
    """台北今天起往前 n 個平日（YYYYMMDD，新到舊；不看國定假日）。"""
    out, d = [], (now or datetime.now(timezone.utc) + timedelta(hours=8))
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.strftime("%Y%m%d"))
        d -= timedelta(days=1)
    return out


def recent_open_days(n: int, now=None) -> List[str]:
    """台北今天起往前最近 n 個交易日（YYYYMMDD，新到舊）：跳過週末、官方休市日與已判定的颱風休市日。
    ★ 2026-12-27（站主截圖）：12/25 行憲紀念日休市，三大法人仍一直向證交所要 12/25 的報表，被當成短時間請求過多
    而擋下，還發出「三大法人取得失敗」通知；資料庫其實已有最新交易日 12/24。最多往回看 40 個日曆日。"""
    out = []
    for ds in _weekdays_back(40, now):
        if not _inst_is_holiday(ds):
            out.append(ds)
            if len(out) >= n:
                break
    return out or _weekdays_back(n, now)      # 不會發生（除非休市表壞掉整份都是休市）；退回平日，不回空清單


def _open_in_last_weekdays(n: int = 4, now=None) -> List[str]:
    """最近 n 個平日裡有開市的日子；整段都休市（長假中）時只給最近一個交易日。
    掃描會用到的查詢走這個：只是不再問休市日，不會比原本找到更早的日子。三大法人、融資餘額見 _inst_scan_days()。"""
    return [ds for ds in _weekdays_back(n, now) if not _inst_is_holiday(ds)] or recent_open_days(1, now)


def _inst_scan_days(now=None) -> List[str]:
    """掃描要問哪幾天的三大法人。平常同上；長假後第一天（最近 4 個平日只剩今天開市）再加封關日：今天的要下午才公布，
    只問今天，06:00、08:20 兩輪掃描全市場都沒有法人資料。站主 1/2 核准（OWNER-0102-HOLIDAY-INST）；融資餘額同日核准比照（OWNER-0102-HOLIDAY-MARGIN）。"""
    days = _open_in_last_weekdays(4, now)
    return recent_open_days(2, now) if days == _weekdays_back(1, now) else days


def _inst_scan_ok(info: Dict, date_str=None) -> bool:
    """快取裡這份法人資料，掃描與指定日期查詢能不能用：資料庫備援不用；沒指定日期時，資料日要在掃描自己會問的
    範圍內（12/27 Codex 複查：長假後第一天網頁先查到封關日的資料放進共用快取，掃描會直接拿去加減分）。"""
    if info.get("source") == "db":
        return False
    if date_str:
        return True
    d = str(info.get("date") or "")
    return d >= _weekdays_back(4)[-1] or d in _inst_scan_days()


def _inst_today_days() -> List[str]:
    """date_str=None 時要找的日子（網頁）：最近 4 個交易日。"""
    return recent_open_days(4)


def _inst_ask_days() -> List[str]:
    """網頁實際要向證交所問的日子。12/31（站主截圖）：15:00 前不可能有今天的 T86，不去問，直接從前一個交易日問起。
    只影響「問哪幾天」；資料庫備援的對照日照舊用 _inst_today_days()。掃描不走這裡。"""
    days = recent_open_days(5)
    if days[0] == _tpe_today_str() and _inst_before_publish():
        days = days[1:]
    return days[:4]


def _inst_web_stale(cache_k: str, ref_day: str):
    """網頁專用：資料庫裡早於 ref_day（本次目標交易日）最近一天的資料，存進網頁專用的 stale 快取（不進共用快取）。
    呼叫端必須持有 _inst_lock（會更新 inst_used_date 用的日期）。沒有回 None；剛查過沒有的 60 秒內不再查。"""
    if (p := _inst_stale_pair(cache_k)) is not None:
        return p
    if time.time() < _inst_stale_miss.get(cache_k, 0):
        return None
    sd, sdata = _inst_db_latest_before(ref_day)
    if not sdata:
        _inst_stale_miss[cache_k] = time.time() + 60
        return None
    _inst_stale[cache_k] = (time.time(), sdata, sd)
    # 只用 fetch_institutional_flow()＋inst_used_date() 的網頁呼叫端（個股、自選股列）也要標到這份資料的日期
    _inst_used[cache_k] = sd
    _inst_meta.update({"date": sd, "n": len(sdata), "stale": True, "source": "db"})
    logger.warning(f"inst_flow: 取不到三大法人（{_inst_meta.get('err')}），網頁暫用資料庫 {sd} 的資料（標 stale）")
    return sdata, {"date": sd, "stale": True, "source": "db"}


def fetch_institutional_flow_info(date_str=None, wait: Optional[float] = None):
    """同 fetch_institutional_flow，但一併回傳這份資料自己的 {date（YYYYMMDD）, stale, source}。
    日期與資料出自同一個快取項目（12/06 Codex 審查：事後再查全域狀態，並行刷新時日期會和資料對不上）。"""
    cache_k = f"inst_{date_str or 'today'}"
    # 12/06（Codex 抓資料稽核 #8）：兩個來源都失敗時，網頁可暫用資料庫較早一天的資料（標原資料日期與 stale）；
    # 掃描（wait=-1）與指定日期查詢不退回較早的日子，也不用資料庫同日資料，維持原本的日期與資料品質條件（獨立複審 12/06 M1）
    allow_stale = not date_str and wait != -1            # 與 cache_k 同一個判斷（"" 也是 inst_today；Codex 第 4 輪 #3）
    if (hit := _inst_cache_pair(cache_k)) and hit[0] and (allow_stale or _inst_scan_ok(hit[1], date_str)):
        return hit                                                     # 掃描與指定日期不用網頁的資料庫同日備援（見 _inst_fetch_locked）
    if time.time() < _inst_fail_until.get(cache_k, 0):                 # 剛失敗過，短時間內不再重打（避免每檔股票各等一次逾時）
        if not allow_stale:
            return {}, dict(_INST_NONE)
        # 冷卻可能是掃描（不查資料庫）觸發的：網頁先查同日資料庫資料，再用較早一天（不打來源）。
        # 同日優先於手上已有的較早一天（Codex 第 5 輪 #2）；拿不到鎖時才先用手上的較早一天，沒有就回空。
        if _inst_lock.acquire(blocking=False):
            try:
                if (hit := _inst_cache_pair(cache_k)) and hit[0]:
                    return hit                         # 剛有別的請求寫入（Codex 第 5 輪：取得鎖後重查）
                p = (_inst_web_same_day(cache_k) or _inst_stale_pair(cache_k)
                     or _inst_web_stale(cache_k, _inst_today_days()[0]))
            finally:
                _inst_lock.release()
            if p is not None:
                return p
        elif (p := _inst_stale_pair(cache_k)) is not None:
            return p
        return {}, dict(_INST_NONE)
    # 單一航班：同時多檔只有一個人真的去抓。2026-12-04 稽核 B9：等鎖最多 45 秒（原本無上限，來源卡住時
    # 掃描與網頁請求會一路排隊）；等不到就先用手上最後一份（日期仍由 inst_used_date 照實標示），沒有就回空。
    lim = _INST_LOCK_WAIT if wait is None else wait
    # 2026-12-04 Codex 全系統審查：網頁請求手上已有前一份（過期）資料時，最多只等 8 秒就先用它（日期照實標示），
    # 不讓證交所變慢（實測 18:30 一次 34.8 秒）時每個網頁請求都排隊等到 45 秒、占住 HTTP 執行緒。掃描（wait=-1）不受影響。
    if wait is None and _cache.get(cache_k):
        lim = min(lim, _INST_LOCK_WAIT_STALE)
    if not _inst_lock.acquire(timeout=lim):
        e = _cache.get(cache_k)
        if e and not allow_stale and _inst_info_of(e, cache_k).get("source") == "db":
            e = None                                   # 掃描與指定日期不拿網頁的資料庫備援（Codex 第 4 輪 #3）
        if not e and allow_stale:
            st_ = _inst_stale_pair(cache_k)
            if st_ is not None:
                return st_
        logger.warning(f"inst_flow: 等待法人資料抓取逾 {lim}s，先用{'既有快取' if e else '空值'}")
        return (e["data"], _inst_info_of(e, cache_k)) if e else ({}, dict(_INST_NONE))
    try:
        return _inst_fetch_locked(date_str, cache_k, allow_stale)
    finally:
        _inst_lock.release()


def fetch_institutional_flow(date_str=None, wait: Optional[float] = None) -> Dict:
    """wait：等別人正在抓的最長秒數（網頁請求用預設 45 秒）；掃描傳 wait=-1 表示一定等到抓完
    （掃描整輪只讀一次法人資料，不能因為剛好有網頁請求在抓就拿到空值或舊資料）。
    要同時知道資料日期／是否 stale，用 fetch_institutional_flow_info()。"""
    return fetch_institutional_flow_info(date_str, wait)[0]


_INST_LOCK_WAIT = 45
_INST_LOCK_WAIT_STALE = 8
_INST_WEB_WAIT = 4.0


def fetch_institutional_flow_info_web(budget: Optional[float] = None):
    """★ 2026-12-20 載入效能：網頁（三大法人排行）用的 fetch_institutional_flow_info()，最多等 budget 秒。
    本機實測：證交所 T86 被擋（HTTP 307）時，兩台主機＋重試＋FinMind 備援，單一請求超過 2 分鐘才回 503。
    改成：背景抓（同一時間只抓一次，抓取、冷卻、資料庫備援規則全照 fetch_institutional_flow_info），
    網頁最多等 budget 秒；等不到 → 手上已存的法人資料（照實標原資料日期、stale）；都沒有 → ({}, 無日期)，端點回 503。
    不是網頁請求 → 照舊同步呼叫。"""
    import req_budget as _rb
    if not _rb.in_request():
        return fetch_institutional_flow_info()
    if (hit := _inst_cache_pair("inst_today")) and hit[0]:
        return fetch_institutional_flow_info()       # 快取還新鮮：原函式第一步就回同一份快取（不進背景池，池忙也不排隊）
    wait = _INST_WEB_WAIT if budget is None else budget
    try:
        return _rb.run("inst_flow:today", fetch_institutional_flow_info, wait)
    except _rb.Pending:
        return _inst_web_nowait("inst_today")


def _inst_web_nowait(cache_k: str):
    """背景還在抓時，網頁先用手上已有的法人資料（不等鎖、不改模組狀態、不打外部來源）：
    ① 已過期的同一份快取（資料與日期、來源出自同一個快取項目）② 網頁用的較早一天 ③ 資料庫最近一天。
    一律標 stale（畫面註明「來源暫時取不到，沿用已存的資料」並顯示資料日期）；都沒有回 ({}, 無日期)。"""
    e = _cache.get(cache_k)
    if isinstance(e, dict) and e.get("data"):
        inf = _inst_info_of(e, cache_k)
        if inf.get("date"):
            return e["data"], dict(inf, stale=True)
    if (p := _inst_stale_pair(cache_k)) is not None:
        return p
    try:
        nxt = (datetime.strptime(_inst_today_days()[0], "%Y%m%d") + timedelta(days=1)).strftime("%Y%m%d")
        sd, sdata = _inst_db_latest_before(nxt)          # 含今天：資料庫最近一個有資料的交易日（只讀）
        if sdata:
            return sdata, {"date": str(sd), "stale": True, "source": "db"}
    except Exception as ex:
        logger.warning(f"_inst_web_nowait: {type(ex).__name__}")
    return {}, dict(_INST_NONE)


_inst_stale: Dict[str, tuple] = {}      # cache_k -> (存入時間, 資料, 原資料日 YYYYMMDD)；只給網頁，不進共用快取
_INST_STALE_MAX_AGE = 6 * 3600


def _inst_sig(fn: int, tn: int) -> str:
    return "strong_buy" if fn > 500 and tn > 0 else "buy" if fn > 100 else "strong_sell" if fn < -500 else "sell" if fn < -100 else "neutral"


def _inst_db_full(date_str: str) -> Dict:
    """資料庫裡這一天的上市法人，筆數夠（平常約 1,350 檔）才回，否則 {}。12/30（站主核准）掃描在來源失敗時讀這份。"""
    db = _inst_from_db(date_str)
    if len(db) < _INST_MEMO_MIN:
        return {}
    try:
        from state_store import store
        if f"{date_str[:4]}-{date_str[4:6]}-{date_str[6:]}" in (store.get_meta("inst_partial", None) or {}):
            return {}
    except Exception as e:
        logger.warning(f"inst_partial 讀取失敗：{type(e).__name__}")
        return {}
    return db


def _inst_from_db(date_str: str) -> Dict:
    """資料庫裡某一天（YYYYMMDD）已存的三大法人（每日排程 collect_inst_daily 寫入的同一份官方資料）。讀不到回 {}。"""
    try:
        from state_store import store
        iso = f"{date_str[:4]}-{date_str[4:6]}-{date_str[6:]}"
        rows = store.get_inst_day(iso) or {}
    except Exception as e:
        logger.warning(f"三大法人 {date_str}：讀資料庫失敗 {type(e).__name__}")
        return {}
    out = {}
    for c, v in rows.items():
        try:
            fn, tn, tt = int(v.get("foreign_net")), int(v.get("trust_net")), int(v.get("total_net"))
        except (TypeError, ValueError):
            continue                                  # 缺值的列不放（不補 0）
        out[c] = {"name": v.get("name") or "", "foreign_net": fn, "trust_net": tn, "total_net": tt, "dealer_net": v.get("dealer_net"),
                  "signal": _inst_sig(fn, tn)}
    return out


def _inst_db_latest_before(date_str: str):
    """資料庫裡早於 date_str（YYYYMMDD）的最近一個有資料的交易日 (YYYYMMDD, 資料)；沒有回 (None, {})。"""
    try:
        from state_store import store
        iso = f"{date_str[:4]}-{date_str[4:6]}-{date_str[6:]}"
        for d in store.get_inst_dates(limit=10) or []:
            if str(d) < iso:
                ds = str(d).replace("-", "")
                data = _inst_from_db(ds)
                if data:
                    return ds, data
    except Exception as e:
        logger.warning(f"三大法人：讀資料庫較早日期失敗 {type(e).__name__}")
    return None, {}


_inst_fail_day: Dict[str, Optional[str]] = {}     # cache_k -> 最近一次冷卻是因為哪個目標日兩來源都失敗
_inst_same_miss: Dict[str, float] = {}             # cache_k -> 這個時間前不再查資料庫同日資料（剛查過沒有）


def _inst_web_same_day(cache_k: str):
    """只給網頁（須持有 _inst_lock）：冷卻期間讀資料庫裡「失敗的那個目標日」已存的資料，放進快取（來源標 db，
    只快取 3 分鐘；掃描與指定日期查詢不會拿這份）。沒有回 None。"""
    day = _inst_fail_day.get(cache_k)
    if not day or time.time() < _inst_same_miss.get(cache_k, 0):
        return None
    if cache_k == "inst_today" and day != _inst_today_days()[0]:
        return None                                # 冷卻跨過換日：前一個目標日不是今天的同日資料（Codex 第 5 輪）
    db = _inst_from_db(day)
    if not db:
        _inst_same_miss[cache_k] = time.time() + 60
        return None
    _inst_used[cache_k] = day
    _inst_src[cache_k] = "db"
    _inst_stale.pop(cache_k, None); _inst_stale_miss.pop(cache_k, None)
    info = {"date": day, "stale": False, "source": "db"}
    logger.warning(f"三大法人：冷卻期間網頁改用資料庫已存的同日資料 {day}（{len(db)} 檔）")
    return _cache_set(cache_k, db, {"info": info}), dict(info)


def _inst_fetch_locked(date_str, cache_k, allow_stale: bool = False):
    """回傳 (資料, {date, stale, source})。"""
    if (hit := _inst_cache_pair(cache_k)) and hit[0] and (allow_stale or _inst_scan_ok(hit[1], date_str)):
        return hit
    if time.time() < _inst_fail_until.get(cache_k, 0):
        if allow_stale:
            return (_inst_web_same_day(cache_k) or _inst_web_stale(cache_k, _inst_today_days()[0])
                    or ({}, dict(_INST_NONE)))
        return {}, dict(_INST_NONE)
    t0 = time.time()
    # 今天還沒公布就往前找最近 4 個平日（回測指定日期時不回退）
    days = [date_str] if date_str else (_inst_ask_days() if allow_stale else _inst_scan_days())
    result, used, st, src = {}, None, "empty", None
    err_day = None
    for ds in days:
        result, st, src = _inst_day(ds)
        if st == "ok" and result:
            used = ds; break
        if st == "error" and not date_str and ds == days[0] and ds == _tpe_today_str() and _inst_before_publish():
            # 12/08（Claude 審查 HIGH）：今天還不可能有 T86（台北 15:00 前，見 freshness 的提早試抓時間）時，
            # 今天這次請求失敗等同「今天無資料」：照「今天無資料」的既有規則改用前一個交易日，
            # 但只用本程序已取得的同一份證交所 T86（記憶），不在主機異常時再對前幾天發請求。資料日期照實標前一日。
            # 只接受前一個交易日（days[1]；它是官方休市日時才看 days[2]），不跳過前一交易日拿更早的日子（第 2 輪審查）
            # 逐日略過官方休市日，停在第一個交易日（第 4 輪審查：連續兩天休市）
            prev = next((d for d in _inst_prev_weekdays(days[0], 8) if _inst_day_memo.get(d) or not _inst_is_holiday(d)), None)
            m = _inst_day_memo.get(prev) if prev else None
            mem = (prev, m) if m else None
            if mem:
                used, result, st, src = mem[0], mem[1], "ok", "twse_t86"
                logger.warning(f"三大法人：今天 T86 尚未公布且證交所連線失敗，改用本程序已取得的 {used} T86 {len(result)} 檔")
                break
            db = _inst_db_full(prev) if prev and not allow_stale else {}
            if db:       # 12/30（站主核准）：剛重啟、記憶是空的 → 讀資料庫裡同一個前一交易日的完整官方資料（和上面同一天、同一份）
                used, result, st, src = prev, db, "ok", "db"
                logger.warning(f"三大法人（掃描）：今天 T86 尚未公布且來源連線失敗，改用資料庫已存的 {used} {len(db)} 檔")
                break
        if st == "error":
            err_day = ds
            break
    if not result and err_day and allow_stale and err_day == days[0]:
        # 12/06（Codex 抓資料稽核 #8）：證交所與 FinMind 都失敗 → 先讀資料庫「同一天」已存的資料（同一份官方資料）。
        # 只限本次的目標日；目標日回「查無」而往前找時遇到的失敗日不算同日（Codex 第 3 輪）。
        # 獨立複審 12/06 M1：只給網頁用（allow_stale）。掃描（wait=-1）與指定日期查詢維持原本行為（兩來源都失敗＝空），
        # 也不讀網頁放進快取的資料庫來源資料（上面的快取判斷），選股輸入不因這項修改而改變。
        db = _inst_from_db(err_day)
        if db:
            result, used, src = db, err_day, "db"
            logger.warning(f"三大法人：兩個來源都取不到 {err_day}，改用資料庫已存的同日資料 {len(db)} 檔")
    elif not date_str and not allow_stale and (not result and err_day == days[0] or
                                               result and src == "twse_t86" and len(result) < _INST_MEMO_MIN):
        # 12/30（站主核准）：掃描在來源失敗、或只拿到一部分時，讀資料庫同一天已存的完整官方資料；沒有完整的就照原本規則
        db = _inst_db_full(err_day if not result else used)
        if db:
            used = used or err_day
            logger.warning(f"三大法人（掃描）：{used} 來源" + ("只給" + str(len(result)) + " 檔" if result else "取不到")
                           + f"，改用資料庫已存的同日資料 {len(db)} 檔")
            result, src = db, "db"
    _fail_err = None if result else (getattr(_inst_tls, "day_err", None) or getattr(_inst_tls, "err", None) or "查無資料")
    _inst_meta.update({"secs": round(time.time() - t0, 1), "at": time.time(), "date": used, "n": len(result),
                       "ok": bool(result), "source": src if result else None, "stale": False,
                       "err": None if result else _fail_err})
    if result:
        _inst_used[cache_k] = used
        _inst_stale.pop(cache_k, None); _inst_stale_miss.pop(cache_k, None)
        logger.info(f"三大法人：{len(result)} 檔（{used}，{_inst_meta['secs']}s）")
        _inst_few[cache_k] = src == "twse_t86" and len(result) < _INST_MEMO_MIN
        if _inst_few[cache_k]:
            logger.warning(f"三大法人 {used}：只有 {len(result)} 檔（平常 {_INST_MEMO_MIN} 檔以上），可能不完整，3 分鐘後重抓")
        _inst_src[cache_k] = src                               # 資料庫來的只快取 3 分鐘，之後再試來源（見 _inst_ttl）
        info = {"date": used, "stale": False, "source": src}
        return _cache_set(cache_k, result, {"info": info}), dict(info)
    _inst_fail_until[cache_k] = time.time() + 180
    # 冷卻期間網頁仍可用資料庫同日資料：記下這次失敗的是不是目標日本身（掃描先失敗時網頁也查得到；Codex 第 4 輪 #2）
    _inst_fail_day[cache_k] = err_day if (err_day and err_day == days[0]) else None
    if allow_stale and err_day:
        # 網頁：同日也沒有 → 退回資料庫較早一天，照實標原資料日期與 stale；不寫進共用快取（掃描不會拿到）
        p = _inst_web_stale(cache_k, days[0])
        if p is not None:
            return p
    logger.error(f"inst_flow: 取不到三大法人資料（{_fail_err}），3 分鐘內不重試")
    return {}, dict(_INST_NONE)

def collect_inst_daily(date_str: str, store):
    """抓某一天的三大法人並存進資料庫。date_str=YYYYMMDD。
    回傳 (rows_added:int, status:str)；status ∈ ok / empty（該日查無資料，如假日）/ error（連線或解析失敗）。
    ★ 2026-10-15：改成同時回傳狀態，讓回補能區分「假日本來就沒資料(empty)」與「TWSE 連線/解析失敗(error)」，
    後者對『過去交易日』持續發生才值得告警與重試，不會把假日誤當成抓取失敗。"""
    res, st, src = _inst_day(date_str)
    if st != "ok" or not res:
        return 0, st
    iso = f"{date_str[:4]}-{date_str[4:6]}-{date_str[6:]}"
    # 12/27：筆數明顯偏少（只拿到一部分）照樣存，但先記下來，下次回補再抓一次（原本有任何一筆就永遠算補齊）；
    # 先記再寫：寫到一半中斷時寧可多抓一次，也不把殘缺的當成完整。同一天最多再抓 6 次，仍不足就停
    _part, few = {}, len(res) < _INST_MEMO_MIN
    try:
        _part = dict(store.get_meta("inst_partial", None) or {})
        if few:
            _part[iso] = {"n": len(res), "tries": (_part.get(iso) or {}).get("tries", 0) + 1}
            store.set_meta("inst_partial", _part)
    except Exception as e:
        logger.warning(f"inst_partial {iso}: {type(e).__name__}")
    if few:      # 12/30（站主核准）：不完整的一批不蓋掉資料庫裡較完整的同一天（原本會變成新舊數字混在一起）
        try:
            have = len(store.get_inst_day(iso) or {})
        except Exception as e:
            logger.warning(f"三大法人 {iso}：讀不到已存筆數（{type(e).__name__}），這批先不寫")
            return 0, "error"
        if have > len(res):
            logger.warning(f"三大法人 {iso}：這次只拿到 {len(res)} 檔，資料庫已有 {have} 檔，不覆蓋")
            if have >= _INST_MEMO_MIN and _part.pop(iso, None):      # 資料庫那份是完整的，不留「不完整」記號
                try:
                    store.set_meta("inst_partial", _part)
                except Exception as e:
                    logger.warning(f"inst_partial {iso}: {type(e).__name__}")
            return 0, "ok"
    n = store.upsert_inst_daily(iso, res)
    if not n:      # 12/26 階段 1：有抓到資料但寫不進資料庫＝失敗，不記成功來源
        return 0, "error"
    try:   # 記下這一天是哪個來源寫進資料庫的（日後查錯、交叉核對用）
        store.set_meta(f"inst_source:{iso}", {"source": src, "n": n, "at": time.time()})
        if not few and _part.pop(iso, None):
            store.set_meta("inst_partial", _part)
    except Exception:
        pass
    return n, "ok"


_inst_xcheck_done = False


def inst_crosscheck(store) -> Optional[Dict]:
    """FinMind 備援與證交所 T86 的口徑核對（每個程序只跑一次，結果寫日誌與 meta「inst_crosscheck」）。
    取資料庫中最近一個由 T86 寫入的交易日，逐股比較外資、投信、三大法人合計（張）。"""
    global _inst_xcheck_done
    if _inst_xcheck_done:
        return None
    _inst_xcheck_done = True
    try:
        import finmind_data as _fd
        if _fd.level_denied("TaiwanStockInstitutionalInvestorsBuySell"):
            return None          # 帳號等級不支援全市場查詢（使用者 12/01 決定維持現狀），不做無效核對

        day = None
        for d in store.get_inst_dates(limit=10):
            src = (store.get_meta(f"inst_source:{d}", None) or {}).get("source")
            if src != "finmind":
                day = d; break
        if not day:
            return None
        with store._conn() as conn:
            rows = conn.execute("SELECT code, foreign_net, trust_net, total_net FROM inst_daily WHERE trade_date=?",
                                (day,)).fetchall()
        # 正式環境 Postgres 用 RealDictCursor（列是 dict，不能用位置取值）；SQLite 的 Row 兩種都可以
        ref = {r["code"]: (int(r["foreign_net"]), int(r["trust_net"]), int(r["total_net"])) for r in rows}
        _t0 = time.time()
        fm, st = _inst_fm(day.replace("-", ""))
        _secs = round(time.time() - _t0, 1)
        if st != "ok" or not ref:
            out = {"date": day, "ok": False, "status": st, "n_t86": len(ref), "secs": _secs,
                   "err": _inst_meta.get("err") if st == "error" else None}
        else:
            common = [c for c in ref if c in fm]
            def eq(i, k):
                return sum(1 for c in common if abs(ref[c][i] - fm[c][k]) <= 1)   # 四捨五入成張，容許 1 張
            out = {"date": day, "ok": True, "n_t86": len(ref), "n_finmind": len(fm), "n_common": len(common),
                   "foreign_match": eq(0, "foreign_net"), "trust_match": eq(1, "trust_net"),
                   "total_match": eq(2, "total_net"),
                   "n_bad": sum(1 for c in common if any(abs(ref[c][i] - fm[c][k]) > 1 for i, k in
                                                        enumerate(("foreign_net", "trust_net", "total_net")))),
                   "only_t86": len(ref) - len(common), "only_finmind": len(fm) - len(common)}
        out["at"] = time.time()
        store.set_meta("inst_crosscheck", out)
        logger.info(f"三大法人 FinMind 備援口徑核對：{out}")
        return out
    except Exception as e:
        logger.warning(f"inst_crosscheck: {e}")
        return None


def backfill_inst_daily(store, want_days: int = 30, include_today: bool = True) -> Dict:
    """補齊最近 want_days 個『交易日』的三大法人資料，並回補任何中間缺漏的日子。

    ★ 2026-10-15 修正（關鍵 bug）：原本以『目前資料庫共有幾天』(got=len(have)) 當作停止條件，
    一旦累積滿 30 天，之後每天只會補「今天」一天就 break——代表任何一天當初沒抓到（TWSE 當晚擋、
    服務在休眠、暫時性錯誤），那個「中間的洞」就永遠不會被回補，個股 20 日法人面板與全體法人資金流向
    會留下永久缺口。改成：掃過最近 want_days 個『交易日』（跳過週末與國定假日），凡是資料庫裡沒有的
    那一天就補抓，不再因為總數夠了就提早停止。已存在的日期略過；每次對外請求間隔 3 秒避免被限流。
    回傳 {added, have, tried, gaps}（gaps＝視窗內過去交易日補抓後仍無資料的天數，供觀察）。"""
    have = set(store.get_inst_dates(limit=180)) - {k for k, v in (store.get_meta("inst_partial", None) or {}).items()
                                                   if v["tries"] < _INST_PART_TRIES}
    now_tpe = datetime.now(timezone.utc) + timedelta(hours=8)
    today = now_tpe.date()
    d = now_tpe
    added = tried = examined = gaps = errors = 0
    error_days = []
    for _ in range(want_days * 3 + 20):                 # 往回最多看這麼多個日曆日（含週末假日）
        is_weekday = d.weekday() < 5
        if is_weekday and not _is_tw_market_holiday(d):  # 只數「交易日」；跳過週末與國定假日
            iso = d.strftime("%Y-%m-%d")
            is_today = d.date() == today
            if not (is_today and not include_today):
                examined += 1
                if iso not in have:                      # 這個交易日還沒有資料 → 補抓（含中間的洞）
                    tried += 1
                    n_added, st = collect_inst_daily(d.strftime("%Y%m%d"), store)
                    if n_added:
                        added += 1; have.add(iso)
                    elif not is_today:                   # 過去交易日補抓後仍無資料：記為缺口（下次仍會再試）
                        gaps += 1
                        if st == "error":                # 區分「TWSE 連線/解析失敗」與假日/無資料
                            errors += 1; error_days.append(iso)
                    time.sleep(3)
                if examined >= want_days:
                    break
        d -= timedelta(days=1)
    inst_crosscheck(store)
    got = len(set(store.get_inst_dates(limit=180)))
    part = store.get_meta("inst_partial", None) or {}
    if part:
        logger.warning("三大法人回補：這些日子只拿到一部分 " + "、".join(f"{k}（{v['n']} 筆，試過 {v['tries']} 次）" for k, v in sorted(part.items())[-5:]))
    logger.info(f"三大法人回補：新增 {added} 天（檢查 {examined} 個交易日、嘗試 {tried}、仍缺 {gaps}、"
                f"其中連線/解析失敗 {errors}，目前共 {got}）")
    # 過去交易日多天抓取失敗（非假日）→ 主動告警，避免像以前一樣「無聲地」缺資料。
    if errors >= 2:
        try:
            from telegram_bot import send_alert
            send_alert(f"⚠️ 三大法人(T86)回補：過去 {errors} 個交易日連線/解析/寫入失敗（{'、'.join(error_days[:5])}），"
                       f"可能 TWSE 擋 Render IP 或端點改版，請留意資料缺口。")
        except Exception as _e:
            logger.warning(f"backfill_inst_daily 告警失敗: {_e}")
    return {"added": added, "have": got, "tried": tried, "gaps": gaps, "errors": errors,
            "partial": len(part)}


def _foreign_expected_date() -> str:
    """外資金額「現在應有」的資料日（YYYYMMDD）：今天已過官方公布時間就是今天，否則上一個交易日。"""
    import freshness
    hm = next((x[3] for x in freshness.DATASETS if x[0] == "foreign"), "15:30")
    return freshness.expected_date(hm).replace("-", "")


def _foreign_from_finmind(exp: str) -> Optional[Dict]:
    """BFI82U 拿不到時的備援：FinMind 全市場三大法人買賣金額（同為證交所公布值，單位元）。
    只接受與應有日期相同的那一天；不用 T86（16:30 前還沒出、單位是股數）。"""
    try:
        import finmind_data as fd
        iso = f"{exp[:4]}-{exp[4:6]}-{exp[6:]}"
        res = fd.fm_get("TaiwanStockTotalInstitutionalInvestors", None, iso, iso)
        rows = [r for r in (res.get("rows") or []) if str(r.get("date", ""))[:10] == iso]
        if not res.get("ok") or not rows:
            return None
        by = {}
        for r in rows:
            if r.get("buy") is None or r.get("sell") is None:
                continue                         # 12/16 系統審查：買賣缺一邊不補 0（避免算出假的淨額）
            try:
                by[r.get("name")] = int(round(float(r.get("buy")) - float(r.get("sell"))))
            except Exception:
                pass
        if by.get("Foreign_Investor") is None:
            return None
        f_, t_ = by.get("Foreign_Investor"), by.get("Investment_Trust")
        dl = [by[k] for k in ("Dealer_self", "Dealer_Hedging") if by.get(k) is not None]
        d_ = sum(dl) if dl else by.get("Dealer")
        tot = (f_ + t_ + d_) if None not in (f_, t_, d_) else None
        return {"date": exp, "net_buy_twd": f_,
                "amounts": {"foreign": f_, "trust": t_, "dealer": d_, "total": tot}, "source": "finmind"}
    except Exception as e:
        logger.warning(f"foreign_total FinMind 備援失敗：{str(e)[:120]}")
        return None


def fetch_foreign_total_flow() -> Dict:
    """★ 2026-11-29 資料源備援 B10：指定「應有日期」去抓並核對回傳日期（不再把舊資料當今天）；
    證交所 BFI82U 失敗重試一次 → FinMind 同日資料 → 都沒有回 {}（下游標「取不到」，不當 0）。"""
    exp = _foreign_expected_date()
    if (c := _cache_get("foreign_total", 3600)) and str(c.get("date", "")) == exp:
        return c
    out = None
    for _try in range(2):
        out = _fetch_foreign_bfi82u(exp)
        if out:
            break
        if _try == 0:
            _time_mod.sleep(2)
    if not out:
        out = _foreign_from_finmind(exp)
        if out:
            logger.warning(f"外資金額：證交所 BFI82U 取不到 {exp}，改用 FinMind 同日資料")
            import fallback_recon
            fallback_recon.note("foreign", exp, out.get("amounts") or {})      # 12/27：記一筆，等官方原始檔到了再對帳
    if not out:
        logger.error(f"外資金額：BFI82U 與 FinMind 皆取不到 {exp} 的資料，本次標為取不到")
        return {}
    v = out["net_buy_twd"]
    out["signal"] = "strong_buy" if v > 50e8 else "buy" if v > 0 else "strong_sell" if v < -50e8 else "sell"
    return _cache_set("foreign_total", out)


_FOREIGN_WEB_WAIT = 3.0


def fetch_foreign_total_flow_web(budget: Optional[float] = None) -> Dict:
    """★ 2026-12-20 載入效能：網頁用的 fetch_foreign_total_flow()（法人資金流向頁的官方外資金額對照）。
    故障注入：證交所逾時時 BFI82U 重試＋FinMind 備援，/api/market/inst-flow 要等約 77 秒。
    背景抓（同一時間只一份），網頁最多等 budget 秒；等不到 → 手上最近一次成功的那份（帶它自己的 date，畫面照實標日期），
    沒有就回 {}（下游標「取不到」，不當 0）。回傳的 dict 另帶 _pending=True 表示背景還在抓（呼叫端不要長快取）。"""
    import req_budget as _rb
    if not _rb.in_request():
        return fetch_foreign_total_flow()
    exp = _foreign_expected_date()
    if (c := _cache_get("foreign_total", 3600)) and str(c.get("date", "")) == exp:
        return _foreign_keep(fetch_foreign_total_flow())     # 快取還新鮮：原函式第一步就回同一份快取
    wait = _FOREIGN_WEB_WAIT if budget is None else budget
    try:
        got = _rb.run("foreign_total_flow", fetch_foreign_total_flow, wait)
    except _rb.Pending:
        old = _foreign_last()
        return dict(old, stale=True, _pending=True) if old else {"_pending": True}
    if got:
        return _foreign_keep(got)
    old = _foreign_last()                    # 12/30 斷線演練：來源直接回失敗時原本整格變空，手上明明還有上一份
    return dict(old, stale=True) if old else {}


_FOREIGN_LAST_KEY = "foreign_total_last"     # 只供網頁顯示；掃描走 fetch_foreign_total_flow()，不讀這份


def _foreign_ok(d) -> bool:
    return isinstance(d, dict) and bool(d.get("date")) and d.get("net_buy_twd") is not None


def _foreign_keep(d: Dict) -> Dict:
    """證交所官方的那份每個資料日存一次進資料庫，重啟後來源剛好掛掉時還有上一份可看。備援來源的不存。"""
    if _foreign_ok(d) and d.get("source") == "twse_bfi82u" and (_cache.get("foreign_total_kept") or {}).get("data") != d["date"]:
        try:
            from state_store import store
            if store.set_meta(_FOREIGN_LAST_KEY, d) is not False:
                _cache["foreign_total_kept"] = {"data": d["date"], "ts": time.time()}
        except Exception as e:
            logger.warning(f"外資金額存檔失敗：{type(e).__name__}")
    return d


def _foreign_last() -> Optional[Dict]:
    """最近一次成功的那份（帶它自己的 date）：先看記憶體，沒有再讀資料庫。"""
    e = _cache.get("foreign_total")
    if isinstance(e, dict) and _foreign_ok(e.get("data")):
        return e["data"]
    try:
        from state_store import store
        d = store.get_meta(_FOREIGN_LAST_KEY)
    except Exception as e:
        logger.warning(f"外資金額讀回失敗：{type(e).__name__}")
        return None
    return d if _foreign_ok(d) and str(d["date"]) <= _foreign_expected_date() else None


def parse_bfi82u_amounts(rows: List[list]) -> Dict:
    """BFI82U 的資料列 → 三大法人買賣差額（元）。每日抓取與缺漏補抓（gap_repair）共用。"""
    def _amt(row):
        try:
            return int(str(row[3]).replace(",", "").replace("+", ""))
        except Exception:
            return None
    by = {r[0].strip(): _amt(r) for r in rows if len(r) >= 4}
    def _pick(*names):
        vals = [by.get(n) for n in names]          # 少一項就是未知，不把剩下的當成合計（12/28 找錯，審查 11）
        return None if None in vals else sum(vals)
    # ★ 2026-10-21 口徑修正：外資＝外資及陸資(不含外資自營商)，與媒體／玩股網及 T86 張數的
    # 「外陸資」口徑一致（先前誤把外資自營商也加進來，使金額比玩股網多了一截，造成對不起來）。
    amt_foreign = by.get("外資及陸資(不含外資自營商)")
    if amt_foreign is None:                       # 名稱若略有差異，退回以 startswith 比對（外資自營商不會 startswith 外資及陸資）
        amt_foreign = next((v for n, v in by.items() if n.startswith("外資及陸資") and v is not None), None)
    amt_trust = by.get("投信")
    amt_dealer = _pick("自營商(自行買賣)", "自營商(避險)")
    if amt_dealer is None:
        amt_dealer = by.get("自營商")
    # 合計＝外資(不含外資自營商)＋投信＋自營（與玩股網/媒體呈現一致；不另加外資自營商這一小類）
    amt_total = (amt_foreign + amt_trust + amt_dealer) if None not in (amt_foreign, amt_trust, amt_dealer) else None
    return {"foreign": amt_foreign, "trust": amt_trust, "dealer": amt_dealer, "total": amt_total}


def _fetch_foreign_bfi82u(exp: str) -> Optional[Dict]:
    # ★ 修正：2026-08-31——原本呼叫的 MI_QFIIS?selectType=Daily 其實是
    # 「外資及陸資持股比率統計」（欄位是發行股數、持股比率等，完全沒有
    # 買賣金額），"data" 永遠是空陣列，導致外資動向一直顯示 0億。
    # 改用正確的「三大法人買賣金額統計表」BFI82U，抓「外資及陸資
    # (不含外資自營商)」那一列的買賣差額（新台幣金額）。
    url = f"https://www.twse.com.tw/fund/BFI82U?response=json&type=day&dayDate={exp}"
    try:
        r = twse_http.get(url, headers=HEADERS, timeout=15)
        if r.status_code != 200: return None
        data = r.json()
        if data.get("stat") != "OK": return None
        if str(data.get("date", "")) != exp:            # ★ B10：回傳日期必須是應有日期
            logger.warning(f"BFI82U 回傳日期 {data.get('date')} ≠ 應有 {exp}，不採用")
            return None
        rows = data.get("data", [])
        if not rows: return None
        # 注意：正確那一列的名稱本身就是「外資及陸資(不含外資自營商)」，
        # 字串裡含有「自營商」三個字，不能用排除法；用 startswith 精準比對，
        # 才不會跟另一列「外資自營商」（不同法人）搞混。
        foreign_row = next((row for row in rows if row[0].strip().startswith("外資及陸資")), None)
        if not foreign_row or len(foreign_row) < 4: return None
        net_buy = int(foreign_row[3].replace(",","").replace("+",""))
        # 註：BFI82U 的數字是「買賣差額金額（新台幣元）」。原本另外輸出的 net_buy_lots＝net_buy/1000
        # 是把『金額』除以 1000 當『張』，口徑錯誤且無人使用，已移除以免日後誤用。
        # ★ 2026-10-21：使用者要求「大盤三大法人買賣超除了張數再加官方金額」。BFI82U 本就逐法人
        # 列出買賣差額金額（元），這裡把三大法人各自的官方金額一併解析出來（精確、非估算）：
        #   外資 ＝ 外資及陸資(不含外資自營商) ＋ 外資自營商（與 T86 張數「外陸資」口徑一致）
        #   投信 ＝ 投信；自營 ＝ 自營商(自行買賣) ＋ 自營商(避險)；合計 ＝ 官方「合計」列（或三者相加）
        amounts = parse_bfi82u_amounts(rows)
        return {"date": exp, "net_buy_twd": net_buy,
                "amounts": amounts,          # 三大法人官方買賣差額金額（元），供大盤「張數＋金額並列」顯示
                "source": "twse_bfi82u"}
    except Exception as e:
        logger.error(f"foreign_total BFI82U: {e}"); return None


# ════════════════════════════════════════════════
# 融資餘額增減（CIRCUIT_BREAKER.margin_change_warning 熔斷指標）
# ════════════════════════════════════════════════
# ★ 新增：2026-09-24——使用者要求強化現有總經指標的權重。稽核發現
# config.CIRCUIT_BREAKER["margin_change_warning"] 這個門檻值從一開始就定義
# 在設定檔裡，但整個專案裡從來沒有任何資料抓取或檢查函式真正用到它——是一個
# 「設計了、卻從未接線」的熔斷開關，等於一直沒有真正發揮作用。這裡補上真正
# 的資料來源：TWSE 官方「融資融券餘額」統計，抓全市場融資餘額的日增減幅度，
# 融資餘額急縮通常代表市場情緒轉弱/斷頭賣壓，是波段操作常用的總經觀察指標
# 之一，接進 fetch_market_overview() 讓 risk_manager 可以真正拿到資料做判斷。
def _parse_margin_balance_response(data: Dict):
    """回傳 (prev_bal, today_bal, date_str) 或 None（解析不到）。
    ★ 二次修正：2026-09-24——第一次修正時用的是 WebFetch「摘要」回覆的錯誤
    結構假設（誤以為頂層直接有 fields/creditList），部署後從 production log
    證實 data.get("fields")/data.get("creditList") 在真實回應裡都是
    None/[]，完全沒抓到資料。改用明確要求「逐字列出原始 raw JSON」的
    WebFetch 查證後，確認真正結構其實是巢狀的：
    頂層只有 stat / date / tables（tables 是陣列，每個元素才各自有自己的
    fields 跟 data）。第一個 table（標題含「信用交易統計」）的 data 裡，
    有一列第一欄是「融資金額(仟元)」，欄位依序對應
    fields=["項目","買進","賣出","現金(券)償還","前日餘額","今日餘額"]，
    也就是 idx 4=前日餘額、idx 5=今日餘額。這裡改成正確地走訪
    data["tables"]，在各表自己的 fields/data 裡找目標列。"""
    tables = data.get("tables") or []
    if not tables:
        return None
    def _pi(v):
        try: return int(str(v).replace(",", ""))
        except Exception: return None
    for tbl in tables:
        fields = tbl.get("fields") or []
        rows = tbl.get("data") or []
        if not fields or not rows:
            continue
        def _find_col(keywords, _fields=fields):
            for i, f in enumerate(_fields):
                if all(k in f for k in keywords):
                    return i
            return None
        idx_today = _find_col(["今日餘額"])
        idx_prev  = _find_col(["前日餘額"])
        if idx_today is None:
            continue
        row = next((rw for rw in rows if len(rw) > 0 and "融資金額" in str(rw[0])), None)
        if not row or idx_today >= len(row):
            continue
        today_bal = _pi(row[idx_today])
        prev_bal = _pi(row[idx_prev]) if idx_prev is not None and idx_prev < len(row) else None
        if today_bal is None:
            continue
        return prev_bal, today_bal, data.get("date", "")
    return None


MARGIN_CHANGE_OK_TTL = 3600       # 成功結果快取1小時
MARGIN_CHANGE_FAIL_TTL = 300      # 失敗結果也快取5分鐘，避免無負向快取造成的重試風暴

# ★ 修正：2026-09-26（稽核發現）——原本失敗時回傳空 dict {}，跟 tpex 舊版一樣
# 「靜默消失」，前端/下游沒有任何訊號可以區分「今天剛好是非交易日/假日本來就
# 沒資料」跟「API 真的壞了」。改成失敗時也明確帶 source=="error"/"no_data"，
# 呼應 _fetch_tpex() 的 fail-closed 精神；同時保留 chg_pct 這個 key（值固定
# 為 0），讓既有 `overview.get("margin",{}).get("chg_pct", 0)` 呼叫端行為不變。
def _margin_fail(reason: str) -> Dict:
    # ★ 2026-11-29 資料源備援 B7：抓不到時 chg_pct 改為 None（原本填 0，被風控判為「有資料、融資持平」）。
    # 數值效果不變（缺值在情緒分數與融資扣分都計 0），但會正確標成「未知」並列入資料問題。
    return {"chg_pct": None, "balance": None, "signal": "no_data", "source": "error",
            "reason": reason, "fetched_at": (datetime.now(timezone.utc) + timedelta(hours=8)).replace(tzinfo=None).isoformat(timespec="seconds")}


def _margin_from_finmind(days: List[str]):
    """MI_MARGN 的備援：FinMind TaiwanStockTotalMarginPurchaseShortSale 的「MarginPurchaseMoney」
    （上市融資金額，元）。依 days（新到舊、YYYYMMDD）取第一個日期完全相符的資料，
    回傳 (前日餘額仟元, 今日餘額仟元, YYYYMMDD) 或 None。順便和資料庫裡證交所來源的前一日餘額核對並寫日誌。"""
    try:
        import finmind_data as fd
        for ds in days:
            iso = f"{ds[:4]}-{ds[4:6]}-{ds[6:]}"
            res = fd.fm_get("TaiwanStockTotalMarginPurchaseShortSale", None, iso, iso)
            if not res.get("ok"):
                return None
            row = next((r for r in res.get("rows") or [] if r.get("name") == "MarginPurchaseMoney"
                        and str(r.get("date", ""))[:10] == iso), None)
            if not row:
                continue
            today = int(round(float(row["TodayBalance"]) / 1000))
            prev = int(round(float(row["YesBalance"]) / 1000)) if row.get("YesBalance") is not None else None
            try:
                from state_store import store
                ref = [h for h in (store.get_meta("margin_balance_history", []) or []) if h.get("date") < ds]
                if ref and prev is not None:
                    last = max(ref, key=lambda h: h["date"])
                    logger.info(f"融資 FinMind 備援核對：FinMind 前日餘額 {prev} 仟元，資料庫 {last['date']} 餘額 "
                                f"{last['balance']} 仟元，差 {prev - int(last['balance'])}")
            except Exception:
                pass
            return prev, today, ds
    except Exception as e:
        logger.warning(f"margin FinMind 備援失敗：{str(e)[:120]}")
    return None


def fetch_margin_change() -> Dict:
    if c := _cache_get("margin_change", MARGIN_CHANGE_OK_TTL):
        return c
    # 失敗負向快取：用獨立的 key，TTL 較短，讓失敗狀態本身也不會每次呼叫都重打 API，
    # 但又不會像成功結果一樣快取到 1 小時（見稽核報告 s2/s5：無負向快取會讓每次
    # /api/state 被打開都對外部 TWSE API 重複發送請求，且無退避機制）。
    if fc := _cache_get("margin_change_fail", MARGIN_CHANGE_FAIL_TTL):
        return fc
    try:
        # ★ 2026-10-06：原本用伺服器（UTC）當天日期、且只試一天——融資融券統計通常收盤後才公布，
        # 掃描時（16:30）或白天查詢一律「沒有符合條件的資料」，每 5 分鐘一筆警告，融資急縮扣分等於從未生效。
        # 改成台北日期，從今天起往前找最近 4 個平日，取第一個有資料的日子。
        # ★ 2026-12-27：這 4 個平日裡的官方休市日不問（問了也沒有資料，只會多打證交所）。
        # ★ 2027-01-02（站主核准 OWNER-0102-HOLIDAY-MARGIN）：長假後第一天只剩今天開市、晚上才公布，改和三大法人同一套日期，
        # 多問封關日那份（回傳的 date 照實標封關日）。平常、短假、長假後第二天問的日子不變。
        days = _inst_scan_days()
        data = None; parsed = None; last_reason = "no_trading_day_or_not_published"
        src = "twse_official"
        www_err = None
        try:
            for ds in days:
                url = f"https://www.twse.com.tw/exchangeReport/MI_MARGN?response=json&date={ds}&selectType=ALL"
                r = twse_http.get(url, headers=HEADERS, timeout=15)
                if r.status_code != 200:
                    logger.warning(f"margin_change: HTTP {r.status_code}，body前200字={r.text[:200]!r}")
                    www_err = f"http_{r.status_code}"
                    break
                data = r.json()
                if data.get("stat") != "OK":
                    continue
                parsed = _parse_margin_balance_response(data)
                if parsed:
                    import chip_ranks
                    chip_ranks.record_margin_report(data)      # 12/28 同一份報表裡的個股融資順手存（只供排行顯示，失敗不影響這裡）
                    break
                _tables = data.get("tables") or []
                logger.warning(f"margin_change: {ds} 解析不到資料，tables數={len(_tables)}，"
                                f"各table標題={[t.get('title') for t in _tables]}")
                last_reason = "parse_failed"
        except Exception as e:      # 主機與備用主機都逾時、連線中斷或回非 JSON
            www_err = f"exception:{str(e)[:120]}"
        if not parsed and (www_err or last_reason == "parse_failed"):
            # ★ 2026-12-01 備援：證交所連不上 → FinMind 全市場融資金額（同為證交所公布值，單位元 → 換成仟元與 MI_MARGN 一致）
            # ★ 12/05（Codex 抓資料稽核 #9，站主 12/05 核准依建議進行）：原本只有「連線失敗」才走 FinMind；
            #   證交所回 stat=OK 卻解析不到表（格式變動）會直接回缺值。改為這種情況也試 FinMind；
            #   「尚未公布／沒有資料」（stat 非 OK，例如長假）照舊不打 FinMind，不耗掃描共用額度。
            parsed = _margin_from_finmind(days)
            if parsed:
                src = "finmind"
                logger.warning(f"margin_change：證交所 MI_MARGN 取不到（{www_err or last_reason}），改用 FinMind {parsed[2]} 資料")
                import fallback_recon
                fallback_recon.note("margin", parsed[2], {"prev": parsed[0], "today": parsed[1]})
            elif www_err:
                return _cache_set("margin_change_fail", _margin_fail(www_err))
        if not parsed:
            logger.warning(f"margin_change: 最近 4 個平日都沒有可用資料（{last_reason}）")
            return _cache_set("margin_change_fail", _margin_fail(last_reason))
        prev_bal, today_bal, date_str = parsed
        # 前日餘額為 0＝資料缺漏，不是「沒變動」：留空（風控與情緒分數對空值的處理與原本的 0 相同，只是畫面不再顯示 0%）
        chg_pct = round((today_bal - prev_bal) / prev_bal * 100, 2) if prev_bal else None
        # 順手把每天的餘額存進 meta（供 /api/diagnostics 等處查閱連續趨勢用），
        # 但 chg_pct 本身已經不依賴這份歷史——見上面 _parse_margin_balance_response
        # 的說明，單一天的回應就同時有前日/今日兩個數字，不怕重啟後歸零。
        try:
            from state_store import store
            hist = store.get_meta("margin_balance_history", [])
            if src == "twse_official" or not any(h.get("date") == date_str and h.get("src") == "twse_official" for h in hist):
                hist = [h for h in hist if h.get("date") != date_str] + [{"date": date_str, "balance": today_bal, "src": src}]   # 備援值不蓋掉同一天的官方值
            # 12/16 系統審查：備援回傳較舊交易日時原本直接接在尾端，hist[-1] 日期倒退。改為依日期排序；12/28 起保留最近 60 筆並記來源（市場總覽的走勢用）
            hist.sort(key=lambda h: str(h.get("date") or ""))
            store.set_meta("margin_balance_history", hist[-60:])
        except Exception:
            pass
        _cache_clear("margin_change_fail")
        return _cache_set("margin_change", {
            "balance": today_bal, "chg_pct": chg_pct,
            # 前日餘額缺漏或為 0 → 變動率 None：不做門檻比較（原本 None <= 門檻 會丟 TypeError，整筆變成抓取失敗）
            "signal": "no_data" if chg_pct is None else ("warning" if chg_pct <= CB.get("margin_change_warning", -5.0) else "normal"),
            "source": src, "fetched_at": (datetime.now(timezone.utc) + timedelta(hours=8)).replace(tzinfo=None).isoformat(timespec="seconds"),
            # ★ B7：資料日期。官方約 21:00 才公布當天融資，16:30 盤後掃描用的是前一交易日（設計如此）
            "date": date_str,
        })
    except Exception as e:
        logger.warning(f"margin_change: {e}")
        return _cache_set("margin_change_fail", _margin_fail(f"exception:{e}"))


def backfill_margin_history(days_back: int = 400, progress_cb=None) -> Dict:
    """回填真實歷史融資餘額日增減%（不是模擬資料），存進 state_store 的
    margin_chg_daily_history 表，供 backtester.py 的總經回測直接查表使用。
    ★ 2026-09-24——MI_MARGN 支援歷史 date= 查詢（已用 WebFetch 實測驗證過真的
    能查到過去某天的資料），且單一天回應本身就同時附前一交易日/當日兩個
    餘額，不用逐日往前串接。這裡只嘗試週一到週五的日期（台股週末不開盤，
    直接跳過減少無謂的失敗請求），遇到假日 TWSE 會回傳 stat!=OK，一樣
    優雅跳過、不中斷整個回填流程；已經回填過的日期會自動跳過，可安全重跑。"""
    from state_store import store
    covered = set(store.get_margin_chg_dates_covered())
    today = datetime.now(timezone.utc) + timedelta(hours=8)  # 台北日期（主機為 UTC）
    dates = []
    d = today - timedelta(days=1)  # 從昨天開始往回抓，今天盤中的餘額可能還沒定案
    while len(dates) < days_back:
        if d.weekday() < 5 and not _is_tw_market_holiday(d):     # 12/27：休市日沒有資料，不必每次重問
            dates.append(d)
        d -= timedelta(days=1)
    total = len(dates); done = 0; fetched = 0; skipped = 0; failed = 0; diag_logged = 0
    for dt in dates:
        date_ymd = dt.strftime("%Y%m%d"); date_dash = dt.strftime("%Y-%m-%d")
        done += 1
        if date_dash in covered:
            skipped += 1
            if progress_cb:
                try: progress_cb(done, total, f"[已回填,跳過] {date_dash}")
                except Exception: pass
            continue
        try:
            url = f"https://www.twse.com.tw/exchangeReport/MI_MARGN?response=json&date={date_ymd}&selectType=ALL"
            r = requests.get(url, headers=HEADERS, timeout=15)
            if r.status_code == 200:
                data = r.json()
                if data.get("stat") == "OK":
                    parsed = _parse_margin_balance_response(data)
                    if parsed:
                        prev_bal, today_bal, _ = parsed
                        if prev_bal:
                            chg_pct = round((today_bal - prev_bal) / prev_bal * 100, 2)
                            store.upsert_margin_chg_daily(date_dash, today_bal, chg_pct)
                            fetched += 1
                        elif diag_logged < 3:
                            diag_logged += 1
                            logger.warning(f"backfill_margin_history {date_dash}: 解析成功但沒有前日餘額(prev_bal)可算漲跌%，跳過")
                    elif diag_logged < 3:
                        diag_logged += 1
                        _tables = data.get("tables") or []
                        logger.warning(f"backfill_margin_history {date_dash}: stat=OK但解析不到資料，"
                                        f"tables數={len(_tables)}，各table標題={[t.get('title') for t in _tables]}")
                elif diag_logged < 3:
                    diag_logged += 1
                    logger.warning(f"backfill_margin_history {date_dash}: stat={data.get('stat')!r}（可能是假日，也可能是被擋，先記錄前3筆方便判斷）")
            else:
                if diag_logged < 3:
                    diag_logged += 1
                    logger.warning(f"backfill_margin_history {date_dash}: HTTP {r.status_code}，body前200字={r.text[:200]!r}")
                # stat != OK 通常代表當天不是交易日（假日），優雅跳過不算失敗
        except Exception as e:
            failed += 1
            logger.warning(f"backfill_margin_history {date_dash}: {e}")
        if progress_cb:
            try: progress_cb(done, total, date_dash)
            except Exception: pass
        time.sleep(0.8)
    return {"days_attempted": total, "days_fetched": fetched, "days_skipped_already_covered": skipped,
            "days_failed": failed, "completed_at": datetime.now(timezone.utc).isoformat()}


# ════════════════════════════════════════════════
# 市場總覽
# ════════════════════════════════════════════════
def _overview_ttl() -> int:
    # 非交易時段（週末、22:00～07:30）背景預熱 30 分鐘才跑一次，快取也放寬到 30 分鐘，免得網頁請求自己冷抓；
    # 掃描開始前會清空快取（scanner._cache_clear_all），掃描用的永遠是當下重抓的值，不受影響。
    return 1800 if _offhours_tpe() else 300


def fetch_market_overview(max_age: Optional[float] = None) -> Dict:
    """max_age：呼叫端可要求更新鮮的快取（背景預熱用；None＝依 _overview_ttl）。"""
    ttl = _overview_ttl() if max_age is None else min(_overview_ttl(), max_age)

    def cached():
        c = _cache_get("market_overview", ttl)
        if c and not (c.get("regime") or {}).get("available"):      # 中期趨勢沒抓到的結果不放到 30 分鐘
            c = _cache_get("market_overview", min(ttl, _REGIME_FAIL_TTL))
        return c
    if c := cached(): return c
    with _sf_hold("market_overview"):
        if c := cached(): return c
        return _fetch_market_overview_uncached()


def _num_or_none(v):
    # 2026-12-04 Codex 審查：NaN／無限大也算缺值（STRAT-1203-SENTIMENT：缺值不補中性，不能讓 NaN 混進分數）
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        f = float(v)
        return f if f == f and f not in (float("inf"), float("-inf")) else None
    return None


def sentiment_from_inputs(twii: Dict, vix: Dict, foreign: Dict, margin: Dict) -> Dict:
    """市場情緒分數（0–100）。★ 2026-12-03 使用者核准（STRAT-1203-SENTIMENT）：缺值不再當成中性（原本加權指數漲跌缺值
    當 0%、VIX 當 20、外資當 0、融資變化當 0），改為：
      sentiment_score   四項都有才算；任一項缺 → None（顯示「—（資料不全）」，不編一個分數）
      sentiment_missing 缺了哪幾項
      sentiment_floor   缺的那幾項一律以「最不利」的分數計（加權 −15、VIX −15、外資 −15、融資 −12）的保守下限，
                        只給掃描的「弱勢市場降載」使用（資料不全時寧可少發），不對外顯示成情緒分數。"""
    tchg = None if (twii or {}).get("source") == "error" or (twii or {}).get("stale") else _num_or_none((twii or {}).get("chg"))
    vixp = _num_or_none((vix or {}).get("price"))
    if vixp is not None and vixp <= 0:
        vixp = None
    fn = _num_or_none((foreign or {}).get("net_buy_twd"))
    mg = _num_or_none((margin or {}).get("chg_pct"))
    parts, missing, worst = [], [], 0
    if tchg is None:
        missing.append("加權指數漲跌"); worst += -15
    else:
        parts.append(15 if tchg > 1.5 else 8 if tchg > 0.5 else 3 if tchg > 0 else -15 if tchg < -1.5 else -8 if tchg < -0.5 else -3)
    if vixp is None:
        missing.append("VIX"); worst += -15
    else:
        parts.append(10 if vixp < 15 else 5 if vixp < 20 else -15 if vixp > 30 else -8 if vixp > 25 else 0)
    if fn is None:
        missing.append("外資買賣超"); worst += -15
    else:
        parts.append(15 if fn > 50e8 else 8 if fn > 10e8 else -15 if fn < -50e8 else -8 if fn < -10e8 else 0)
    if mg is None:
        missing.append("融資餘額變化"); worst += -12
    else:
        parts.append(-12 if mg <= CB.get("margin_change_warning", -5.0) else -5 if mg <= -3 else 3 if mg >= 3 else 0)
    floor = max(0, min(100, 50 + sum(parts) + worst))
    if missing:
        return {"sentiment_score": None, "sentiment_zh": "資料不全", "sentiment_missing": missing,
                "sentiment_floor": floor}
    score = max(0, min(100, 50 + sum(parts)))
    zh = "極度樂觀" if score >= 80 else "樂觀" if score >= 60 else "中性" if score >= 40 else "悲觀" if score >= 20 else "極度悲觀"  # 2026-12-04 財經觀察員 #10：描述氣氛，不用看多／看空等建議字眼
    return {"sentiment_score": score, "sentiment_zh": zh, "sentiment_missing": [], "sentiment_floor": score}


def _fetch_market_overview_uncached() -> Dict:
    overview = {"fetched_at": datetime.now(timezone.utc).isoformat()}
    overview["index"]         = fetch_market_index()
    overview["foreign"]       = fetch_foreign_total_flow()
    # ★ 新增：2026-09-28——見 fetch_market_regime() 說明：這是獨立於下面單日
    # sentiment_score 的「中期趨勢」判斷，專門給 signal_engine.py 放空訊號的
    # Market Regime Gate 用，不跟單日情緒分數混在一起。
    overview["regime"]        = fetch_market_regime()
    # ★ 移除（稽核發現，2026-09-26）：這裡原本還有一行
    # `overview["institutional"] = fetch_institutional_flow()`。
    # fetch_institutional_flow() 沒帶 date_str 時，抓的是「今天全市場~1700檔
    # 個股」的三大法人買賣超逐股明細（T86），跟 overview["foreign"] 的大盤總
    # 外資買賣超金額（BFI82U）是完全不同的資料形狀，兩者不是同一件事的重複
    # 欄位。全專案搜尋後確認 overview["institutional"] 從未被任何地方讀取
    # （scanner.py 對個股法人資料是各自呼叫 fetch_stock_institutional() 走
    # 自己的快取，跟這裡完全獨立），等於每 5 分鐘 market_overview 快取到期
    # 就白白多打一次全市場 1700 檔的重量級 API 請求，卻沒有任何用途。
    # 個股層級的法人資料查詢入口仍是 fetch_stock_institutional()，未受影響。
    # 見 fetch_margin_change() 說明，把先前「定義了卻從
    # 沒接線」的融資餘額增減熔斷指標，正式接進大盤情緒分數，跟大盤漲跌/VIX/
    # 外資同一層級參與評分，而不是只停在 config 裡的一個死數字。
    overview["margin"]        = fetch_margin_change()
    overview.update(sentiment_from_inputs(
        (overview.get("index") or {}).get("twii") or {}, (overview.get("index") or {}).get("vix") or {},
        overview.get("foreign") or {}, overview.get("margin") or {}))
    # ★ 修正：2026-09-26（稽核 finding #2）——can_trade 原本只在 market_status=="stop"
    # 才關閉，但 market_status 現在可能是 "data_error"（大盤指數資料完全抓不到，
    # 見上面 fetch_market_index() 的說明），這種情況一樣要 fail-closed 關閉
    # can_trade，不然 signal_engine.generate_signal_tw() 那層 can_trade 檢查
    # （見該檔案該函式）在資料異常時仍會放行產生新訊號。
    overview["can_trade"]       = overview["index"].get("market_status","normal") not in ("stop","data_error")
    overview["market_status"]   = overview["index"].get("market_status","normal")
    if overview["index"].get("data_error_reason"):
        overview["data_error_reason"] = overview["index"]["data_error_reason"]
    overview["is_trading"]      = _is_trading_session()
    return _cache_set("market_overview", overview)

# ★ 新增：2026-09-25——見 config.py TW_MARKET_HOLIDAYS 的說明。原本
# _is_trading_session()/get_market_session() 都只判斷「是不是週末」，平日
# 國定假日（如中秋、端午）會被誤判成開盤。這裡統一用這個 helper 查詢，
# 找不到當年度清單時退回只用週末判斷並記一次警告 log（用 module-level set
# 記錄已經警告過的年份，避免每次呼叫都洗版 log）。
#
# ★ 修正：2026-09-28——使用者問「颱風假這種臨時停市有沒有涵蓋」。誠實的答案
# 是：不完全。TW_MARKET_HOLIDAYS 是每年手動抄一次的固定清單，颱風假是每次
# 颱風來的當天早上才由地方政府/人事行政總處臨時公告、證交所跟著公告臨時
# 停市，這種「事到臨頭才知道」的假期，寫死在程式碼裡的年度清單天生就不可能
# 涵蓋（除非每次颱風假都手動改程式碼再重新部署，太慢也不實際）。這裡改用
# TWSE 官方 OpenAPI 的 holidaySchedule/holidaySchedule 端點（已用
# /api/diagnostics/probe_holiday_api 實測確認可用，回傳當年度27筆官方公告
# 休市日）取代寫死的清單當主要來源：這份資料由證交所自己維護，好處是(1)
# 不用每年手動抄一次固定假日，(2)如果證交所把臨時停市公告也更新進同一份
# 資料（這點無法事先保證，需要真的遇到颱風假才能驗證），系統會在下次快取
# 過期後自動抓到最新結果，不需要重新部署程式碼——即使證交所沒有把颱風假
# 放進這份資料，至少比寫死清單多一層「有機會自動跟上」的可能性，而不是
# 完全沒有。抓不到（網路問題/端點改版）就退回原本的 TW_MARKET_HOLIDAYS
# 靜態清單，維持原有的 fail-open 精神，不會讓假日判斷整個掛掉。
_holiday_warned_years = set()
_HOLIDAY_API_CACHE_TTL_SEC = 1 * 3600  # 1小時重抓一次（原本6小時）：若證交所把臨時停市公告更新進 holidaySchedule，最慢1小時後就反映
# ★ 2026-11-04：失敗負快取。TWSE holidaySchedule 偶爾回非 JSON（空/HTML），原本每次呼叫
# 都重打網路＋噴一次 WARNING；而假日判斷在掃描/盤中會被大量呼叫，造成每秒洗版的
# 「_fetch_official_holiday_set: Expecting value...」。失敗後在此期間內直接退回靜態清單、
# 不重打不洗 log（假日判斷正確性由 config.TW_MARKET_HOLIDAYS 靜態清單保證）。
_holiday_fail_until = 0.0
_HOLIDAY_FAIL_TTL_SEC = 30 * 60
_HOLIDAY_WEB_WAIT = 2.0             # 2026-12-20：網頁請求等休市表最多幾秒（見 _fetch_official_holiday_set）

# ★ 新增：2026-10-23——使用者反映「今天放颱風假」，要系統「自行應對、知道放假所以休市，
# 但掃描抓資料能力要繼續存在」，並選擇「全自動偵測」。颱風假當天才宣布、天生不可能進
# 預先公布的官方假日清單（見上方 2026-09-28 說明），holidaySchedule 是否會同步更新也
# 無法事先保證。這裡再加一層「不依賴任何清單」的全自動判定：直接問官方即時行情
# （證交所 MIS 的台積電 2330 成交日期）——
#   正常交易日 11:00 之後，2330 的 MIS 成交日期一定是「今天」；
#   颱風／天災臨時休市當天，市場根本沒開，MIS 仍停在「上一個交易日」→ 判定今日休市。
# 抓不到（網路問題）回 None＝無法判定＝視為有開盤（保守，絕不把正常交易日誤判成休市，
# 避免漏掉真正交易日的掃描）。一旦判定當日休市就整天沿用（sticky），並寫入 state_store
# meta 供 16:15 掃描前重啟後沿用。探測只在背景（排程/輪詢）做，請求路徑只讀判定結果、
# 不觸發任何網路呼叫，不會拖慢網頁。「掃描抓資料能力繼續存在」＝休市只讓『排程』掃描
# 自動跳過與關閉假警報，手動「立即掃描」(force) 與所有抓資料函式照常可用。
_TYPHOON_PROBE_AFTER_MIN = 11 * 60     # 11:00 台北：盤已開一段時間才判，避免早盤資料未齊時誤判
_TYPHOON_REPROBE_SEC     = 15 * 60     # 未判定前，最多每 15 分鐘探測一次
_typhoon_state = {"date": None, "reason": None, "resolved": False, "last_probe": 0.0}

# ★ 2026-11-13：過去的颱風休市日也要記得。原本只記「今天」，隔天盤前（13:35 前）計算「應有的最新日 K 日期」時，
# 會把前一天（休市日）當成交易日，行情過期防護因此把所有標的判為過期、整批略過並誤報。
_typhoon_past = {"loaded": False, "dates": set()}
_TYPHOON_PAST_KEEP = 60

def _load_typhoon_past():
    # ★ 2026-12-06 F-03（Codex 審查）：原本先標記 loaded、再用 get_meta（讀取失敗＝預設值）載入，資料庫一時讀不到
    # 就整個程序都當成「沒有颱風休市歷史」。改為：讀取成功才標記 loaded／ok；失敗時記錄 ok=False、60 秒後再試。
    # 既有呼叫端行為不變（讀不到時仍當成沒有颱風休市日）；需要確定答案的 market_closed_strict() 會據此拋出例外。
    if _typhoon_past["loaded"]:
        _typhoon_writeback()
        return
    try:
        from state_store import store
        _r = _typhoon_past.get("retry")
        if _r and _r[0] is store and time.time() < _r[1]:
            return                                     # 同一個資料庫連線物件剛失敗過：60 秒內不重打
        rm_ = getattr(store, "read_meta", None)
        if rm_ is not None:
            st1, v1 = rm_("typhoon_closure_dates")
            st2, last = rm_("typhoon_closure")
            if "error" in (st1, st2):
                raise RuntimeError("typhoon_closure 讀取失敗")
        else:
            v1, last = store.get_meta("typhoon_closure_dates"), store.get_meta("typhoon_closure")
        # 格式驗證（Codex 12/06 第 3 輪 #2）：歷史必須是日期字串陣列、最後一筆必須是物件，否則視為讀取失敗
        if v1 is None:
            v1 = []
        if not isinstance(v1, list) or not all(isinstance(x, str) and len(x) == 10 for x in v1):
            raise ValueError("typhoon_closure_dates 格式異常")
        for x in v1:
            datetime.strptime(x, "%Y-%m-%d")
        if last is not None and not isinstance(last, dict):
            raise ValueError("typhoon_closure 格式異常")
        ds = set(v1)
        # 盤前依停班公告的暫定判定（source=dgpa）不算確認過的休市日，不放進歷史集合
        if isinstance(last, dict) and last.get("reason") == "typhoon" and last.get("date") and last.get("source") != "dgpa":
            if _typhoon_date_ok(last["date"]):
                ds.add(last["date"])
            else:   # 12/06 Codex 第 7 輪：格式不對的日期不併入歷史，避免寫回後讓下次載入整份被拒
                logger.warning(f"_load_typhoon_past: typhoon_closure 日期格式異常，不併入歷史：{last.get('date')!r}")
        # 12/06 Codex 第 5、6 輪：歷史清單沒有、但記憶體或 typhoon_closure 有的休市日，載入後補寫回歷史清單
        # （避免下一次休市覆寫 typhoon_closure 後漏記）。補寫失敗不影響載入結果（ok 仍為 True），60 秒後再試。
        # 12/06 Codex 第 9 輪：官方行情確認有成交、推翻過休市判定的日子（本程序記下的，加上 typhoon_closure
        # 標記 mis_override 的那一天）一律不算休市；資料庫歷史裡還有的話一併寫回移除。
        rm = set(_typhoon_past.get("removed") or ())
        if (isinstance(last, dict) and last.get("source") == "mis_override" and not last.get("reason")
                and _typhoon_date_ok(last.get("date"))):
            rm.add(last["date"])
        ds -= rm
        merged = (_typhoon_past["dates"] | ds) - rm
        pending = (merged - set(v1)) | (set(v1) & rm)
        _typhoon_past["dates"] = merged
        _typhoon_past["loaded"] = True
        _typhoon_past["ok"] = True
        _typhoon_past.pop("retry", None)
        if pending:
            _typhoon_past["pending_wb"] = True
            _typhoon_writeback()
    except Exception as e:
        _typhoon_past["ok"] = False
        try:
            from state_store import store as _st
            _typhoon_past["retry"] = (_st, time.time() + 60)
        except Exception:
            pass
        logger.warning(f"_load_typhoon_past: 颱風休市歷史讀取失敗（60 秒後再試）：{e}")

def _typhoon_date_ok(x) -> bool:
    if not isinstance(x, str) or len(x) != 10:
        return False
    try:
        datetime.strptime(x, "%Y-%m-%d")
        return True
    except ValueError:
        return False


def _typhoon_writeback(force: bool = False):
    """把記憶體裡的颱風休市歷史寫回 typhoon_closure_dates（只在歷史已成功載入、且有待補寫時）。
    失敗（例外或 set_meta 回 False）不影響判定，60 秒後再試。"""
    if not _typhoon_past.get("loaded") or not _typhoon_past.get("pending_wb"):
        return
    if not force and time.time() < _typhoon_past.get("wb_retry", 0):
        return
    try:
        from state_store import store
        ok = store.set_meta("typhoon_closure_dates",
                            sorted(d for d in _typhoon_past["dates"] if _typhoon_date_ok(d))[-_TYPHOON_PAST_KEEP:])
    except Exception as e:
        logger.warning(f"記錄颱風休市歷史失敗（不影響判定，60 秒後再試）: {e}")
        ok = False
    if ok is False:
        _typhoon_past["wb_retry"] = time.time() + 60
    else:
        _typhoon_past.pop("pending_wb", None); _typhoon_past.pop("wb_retry", None)


def _remember_typhoon_closure(date_str):
    _load_typhoon_past()
    (_typhoon_past.get("removed") or set()).discard(date_str)
    _typhoon_past["dates"].add(date_str)
    if not _typhoon_past.get("loaded"):
        # 12/06 Codex 審查（fetch5 第 4 輪 #4）：歷史還沒成功載入時不寫回，避免只有今天的集合把資料庫裡的歷史蓋掉。
        # 今天的日期已另存在 typhoon_closure，之後載入成功時會一併併回歷史。
        logger.warning(f"颱風休市歷史尚未載入，{date_str} 先只記在記憶體與 typhoon_closure，不覆寫歷史清單")
        return
    _typhoon_past["pending_wb"] = True
    _typhoon_writeback(force=True)

def _reset_typhoon_state():
    _typhoon_state.update({"date": None, "reason": None, "resolved": False, "last_probe": 0.0})
    # 換日時從資料庫重新載入過去的休市日。12/06 Codex 第 7 輪：還沒成功寫回資料庫的日子（歷史未載入或待補寫）
    # 留在記憶體，載入後會併回並補寫，不因換日遺失。
    keep = set(_typhoon_past["dates"]) if (_typhoon_past.get("pending_wb") or not _typhoon_past.get("loaded")) else set()
    _typhoon_past.update({"loaded": False, "dates": keep})

def _market_probe_today(now) -> Optional[bool]:
    """問官方即時行情：今天市場有沒有實際成交？以台積電 2330 的 MIS 成交日期為準。
    回 True＝今天有成交、False＝行情有回應但停在前一交易日（＝今日沒開盤）、
    None＝抓不到或日期缺漏（無法判定）。"""
    try:
        import realtime
        q = (realtime.fetch_mis([("2330", "TSE")]) or {}).get("2330")
        if not q:
            return None
        d = q.get("date")
        if not d:
            return None
        return d == now.strftime("%Y-%m-%d")
    except Exception as e:
        logger.warning(f"_market_probe_today: {e}")
        return None

# ★ 2026-12-06 #3（站主核准「通通去處理」）：臨時停市在 11:00 行情探測前完全沒有判定，06:00 掃描、08:20 定案、
# 08:35 盤前報告都會照交易日執行。改為盤前先看人事行政總處「天然災害停止上班及上課情形」：臺北市「全日」停止上班
# 時證交所停止交易，先判為臨時休市；11:00 起的官方行情探測照常核對，行情顯示今天有成交就推翻並通知站主。
# 只認臺北市全日停班（今天停止上班；或頁面仍是前一天、寫明天停止上班）；半日停班原本都不自動判定。
# 12/30 站主核准：上午停班也判休市（證交所規定）；下午停班照常交易，仍只通知站主。
_DGPA_URL = "https://www.dgpa.gov.tw/typh/daily/nds.html"
# 2026-12-17：這是 HTML 頁面，原本共用 HEADERS（Accept: application/json）在正式環境回 HTTP 406（Not Acceptable），
# 12/15、12/17 盤前兩次停班查詢都失敗＝颱風臨時休市判定實際失效。改送瀏覽器的 Accept。
_DGPA_HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; TaiwanSignal/1.0)",   # 12/26：不再假裝成 Chrome（406 是 Accept 造成的，與身分無關）
                 "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                 "Accept-Language": "zh-TW,zh;q=0.9"}
_DGPA_REPROBE_SEC = 10 * 60
_dgpa_state = {"last": 0.0, "date": None, "half_noted": None}


def _dgpa_parse_taipei(html: str, now) -> Dict[str, Any]:
    """解析停班停課頁。回傳 {"closed": True/False/None, "half": bool, "page_date": "YYYY-MM-DD"|None}。
    closed=None＝頁面看不懂或日期對不上（不下判斷）。"""
    import re as _re
    from datetime import date as _date
    out = {"closed": None, "half": False, "page_date": None}
    m = _re.search(r"Header_YMD[^>]*>\s*(\d{2,3})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日", html or "")
    if not m:
        return out
    try:
        pd = _date(int(m.group(1)) + 1911, int(m.group(2)), int(m.group(3)))
    except ValueError:
        return out
    out["page_date"] = pd.isoformat()
    today = now.date()
    if pd not in (today, today - timedelta(days=1)):
        return out                                         # 頁面日期太舊或在未來：不判斷
    i = (html or "").find("Table_Body")
    if i < 0:
        return out
    rows = _re.findall(r"<tr[^>]*>(.*?)</tr>", html[i:], flags=_re.S | _re.I)
    texts = [_re.sub(r"\s+", "", _re.sub(r"<[^>]+>", " ", r)) for r in rows]
    if not texts:
        return out
    tp = [t for t in texts if t.startswith(("臺北市", "台北市"))]
    if not tp:
        out["closed"] = False                              # 頁面正常、臺北市沒有停班訊息（含「無停班停課訊息」）
        return out
    t = tp[0]
    word = "今天" if pd == today else "明天"                # 頁面還停在前一天時，看「明天」那一句
    out["half"] = bool(_re.search(word + r"(上午|中午|下午|晚上|晚間|夜間)[^。；]*?停止上班", t))
    if "停止上班" not in t or word not in t:
        out["closed"] = False                              # 臺北市有列但沒有這一天的停班（例如照常上班、只寫明天）
        return out
    # 12/30（站主核准）：證交所規定當日或當日「上午」停止上班即全日休市，只有下午停班照常交易。只認全市，提到行政區照舊不判斷
    if _re.search(word + r"上午(?:(?!照常|中午|下午|晚)[^。；，,])*?停止上班", t) and not any(k in t for k in ("區", "部分", "里")):
        out["closed"] = out["morning"] = True
        return out
    # 2026-12-06 Codex 審查：只認明確的全市全日停班；提到行政區、照常、部分，或句型看不懂時不下判斷
    # （避免「文山區今天停止上班，其餘照常」被當成全市停班），交給 11:00 官方行情核對。
    if any(k in t for k in ("區", "照常", "部分", "里")):
        out["ambiguous"] = True
        return out
    if _re.search(word + r"(全日|全天)?停止上班", t) and not out["half"]:
        out["closed"] = True
    elif not out["half"]:
        out["ambiguous"] = True
    else:
        out["closed"] = False
    return out


def _dgpa_check(now) -> Optional[bool]:
    """盤前查一次臺北市是否全日停班（節流 10 分鐘；只讀快取模式不連線）。True＝停班、False＝沒有、None＝無法判斷。"""
    date_str = now.strftime("%Y-%m-%d")
    if _dgpa_state["date"] == date_str and _time_mod.time() - _dgpa_state["last"] < _DGPA_REPROBE_SEC:
        return _dgpa_state.get("res")                      # 節流中（含另一個呼叫正在查）：回上次的結果
    if not network_allowed():
        return None
    if _dgpa_state["date"] != date_str:
        _dgpa_state["res"] = None
    _dgpa_state.update({"date": date_str, "last": _time_mod.time()})
    try:
        r = requests.get(_DGPA_URL, headers=_DGPA_HEADERS, timeout=10)
        if r.status_code != 200:
            logger.warning(f"_dgpa_check: HTTP {r.status_code}")
            _dgpa_watch(False, f"HTTP {r.status_code}")
            return None
        res = _dgpa_parse_taipei(r.content.decode("utf-8", "replace"), now)
    except Exception as e:
        logger.warning(f"_dgpa_check: {type(e).__name__}")
        _dgpa_watch(False, type(e).__name__)
        return None
    # 12/30 斷線演練：回 200 但沒有公告日期（驗證頁、空白頁）不算查到，要計入連續失敗告警；休市判定不變
    _dgpa_watch(bool(res.get("page_date")), "" if res.get("page_date") else "頁面沒有公告日期")
    _dgpa_state["res"] = res.get("closed")
    _dgpa_state["what"] = "上午" if res.get("morning") else "全日"
    if res.get("ambiguous") and _dgpa_state.get("amb_noted") != date_str:
        _dgpa_state["amb_noted"] = date_str
        _closure_notify(f"⚠️ 人事行政總處：臺北市今天的停班公告不是單純的全市全日停班（{res.get('page_date')} 頁面），"
                        "系統不自動判定休市，11:00 起以官方行情核對。請自行確認證交所是否停止交易。")
    if res.get("half") and not res.get("closed") and not res.get("ambiguous") and _dgpa_state.get("half_noted") != date_str:
        _dgpa_state["half_noted"] = date_str
        _closure_notify(f"⚠️ 人事行政總處：臺北市今天有半日停止上班的公告（{res.get('page_date')} 頁面）。"
                        "系統不自動判定休市，請自行確認證交所是否停止交易；必要時手動調整。")
    return res.get("closed")


def _dgpa_watch(ok: bool, why: str = "") -> None:
    """停班查詢結果回報給連續失敗告警（2026-12-17：12/15、12/17 盤前都回 406，原本沒有人知道）。"""
    try:
        import source_watch
        source_watch.outcome("dgpa", ok, why)
    except Exception:
        pass


def _closure_notify(text: str) -> None:
    try:
        from telegram_bot import send_alert
        send_alert(text, "warning")
    except Exception as e:
        logger.warning(f"臨時休市通知推播失敗: {e}")


def refresh_typhoon_state(now=None) -> Optional[str]:
    """背景更新「颱風／天災臨時休市」判定（由排程 job_typhoon_watch、job_freshness_poll、
    job_daily_scan 呼叫；不在網頁請求路徑裡做網路探測）。回傳當日休市原因（'typhoon' 或 None）。"""
    now = now or datetime.now(timezone(timedelta(hours=8)))
    date_str = now.strftime("%Y-%m-%d")
    if _typhoon_state["date"] != date_str:            # 換日：重置，並嘗試沿用當日已寫入的判定（重啟後）
        _reset_typhoon_state()
        _typhoon_state["date"] = date_str
        _typhoon_state["reload"] = True
    if _typhoon_state.get("reload") and not _typhoon_state["resolved"] and _typhoon_state["reason"] is None:
        # 12/30（站主核准）：資料庫剛好讀不到時，下一次再讀，不是整天都當成沒有判定
        try:
            from state_store import store
            rm_ = getattr(store, "read_meta", None)
            st, m = rm_("typhoon_closure") if rm_ else ("ok", store.get_meta("typhoon_closure"))
            if st != "error":
                _typhoon_state["reload"] = False
                if m and m.get("date") == date_str and m.get("reason"):
                    # 盤前停班公告的判定（source=dgpa）還要等 11:00 行情核對，重啟後不當成已定案
                    _typhoon_state.update({"reason": m["reason"], "resolved": m.get("source") != "dgpa"})
        except Exception as e:
            logger.warning(f"typhoon_closure 讀取失敗，下次再讀：{type(e).__name__}")
    if now.weekday() >= 5:                             # 週末另由 get_market_session 判定
        return None
    if _typhoon_state["resolved"]:                     # 當日已定（開盤或休市）→ 不再探測
        return _typhoon_state["reason"]
    if _is_national_holiday(now):                      # 國定假日由另一條路徑處理，這裡不碰
        return None
    if now.hour * 60 + now.minute < _TYPHOON_PROBE_AFTER_MIN:
        # 11:00 前不探測行情（避免早盤誤判）；改看人事行政總處停班公告（#3）
        _dg = _dgpa_check(now)
        if _typhoon_state["reason"] == "typhoon" and _dg is False:
            # 盤前依公告暫定休市後，公告頁改成臺北市沒有停班（更正）：撤銷暫定判定
            _typhoon_state.update({"reason": None, "resolved": False})
            try:
                from state_store import store
                store.set_meta("typhoon_closure", {"date": date_str, "reason": None, "source": "dgpa_revoked",
                                                   "at": now.isoformat()})
            except Exception:
                pass
            logger.warning(f"🌀 人事行政總處公告已更正（臺北市今天 {date_str} 沒有全日停班），撤銷暫定的臨時休市判定")
            _closure_notify(f"🌀 人事行政總處公告已更正：臺北市今天（{date_str}）沒有全日停班，已撤銷暫定的臨時休市判定。"
                            "之前被跳過的掃描／報告不會自動補，請視需要手動執行。")
        if _typhoon_state["reason"] is None and _dg is True:
            _typhoon_state.update({"reason": "typhoon", "resolved": False})
            try:
                from state_store import store
                store.set_meta("typhoon_closure", {"date": date_str, "reason": "typhoon", "source": "dgpa",
                                                   "at": now.isoformat()})
            except Exception:
                pass
            logger.warning(f"🌀 人事行政總處公告臺北市今天（{date_str}）{_dgpa_state.get('what') or '全日'}停止上班 → 先判定臨時休市："
                           f"今日盤前排程掃描、定案與盤前報告自動跳過；11:00 起以官方行情核對。")
            _closure_notify(f"🌀 人事行政總處公告臺北市今天（{date_str}）{_dgpa_state.get('what') or '全日'}停止上班，系統先判定台股臨時休市："
                            "今日盤前掃描、08:20 定案與盤前報告會跳過。11:00 起以官方行情核對，若實際有開盤會自動恢復並通知。")
        return _typhoon_state["reason"]
    if _time_mod.time() - _typhoon_state["last_probe"] < _TYPHOON_REPROBE_SEC:
        return _typhoon_state["reason"]                # 節流
    _typhoon_state["last_probe"] = _time_mod.time()
    probed = _market_probe_today(now)
    if probed is True:
        _was = _typhoon_state.get("reason")
        _typhoon_state.update({"resolved": True, "reason": None})      # 確定今天有開盤，整天不用再探
        # 12/06 Codex 第 8、9 輪：記下「確認有成交」的日子。歷史這次讀不到、寫回失敗或跨日重新載入時，
        # 都會把它從歷史扣掉並寫回，不會又被當成休市日。
        _typhoon_past.setdefault("removed", set()).add(date_str)
        _typhoon_past["dates"].discard(date_str)                       # 暫定判定若曾進入記憶體集合，一併清掉
        _load_typhoon_past()
        if _typhoon_past.get("loaded"):
            _typhoon_past["pending_wb"] = True
            _typhoon_writeback(force=True)
        if _was:                                                       # 盤前停班公告判定被行情推翻
            try:
                from state_store import store
                store.set_meta("typhoon_closure", {"date": date_str, "reason": None, "source": "mis_override",
                                                   "at": now.isoformat()})
            except Exception:
                pass
            logger.warning(f"🌀 {date_str} 官方行情顯示今天有成交，撤銷盤前的臨時休市判定")
            _closure_notify(f"🌀 {date_str} 官方行情顯示今天實際有開盤，已撤銷盤前依停班公告做的臨時休市判定。"
                            "今天上午被跳過的掃描／定案／盤前報告不會自動補，請視需要手動執行。")
    elif probed is False:
        _typhoon_state.update({"resolved": True, "reason": "typhoon"})
        try:
            from state_store import store
            store.set_meta("typhoon_closure", {"date": date_str, "reason": "typhoon", "at": now.isoformat()})
        except Exception:
            pass
        _remember_typhoon_closure(date_str)
        logger.warning(f"🌀 偵測到今日（{date_str}）市場未實際交易（官方即時行情停在前一交易日）"
                       f"→ 判定臨時休市（颱風／天災）：今日排程掃描自動跳過、資料新鮮度不再要求今日、"
                       f"相關『抓取失敗』假警報一併抑制；手動『立即掃描』仍可強制執行。")
    # probed is None（抓不到）→ 維持未判定，稍後再探
    return _typhoon_state["reason"]

_NET_TLS = threading.local()


class no_network:
    """2026-12-04 維運中心：在這個區塊內（同一執行緒）只讀快取、不對外連線。
    目前涵蓋休市表（快取未命中時退回 config 靜態假日清單，且不記成抓取失敗）。用法：with no_network(): ..."""
    def __enter__(self):
        self._prev = getattr(_NET_TLS, "off", False)
        _NET_TLS.off = True
        return self

    def __exit__(self, *exc):
        _NET_TLS.off = self._prev
        return False


def network_allowed() -> bool:
    return not getattr(_NET_TLS, "off", False)


def holiday_calendar_source(year: Optional[int] = None) -> str:
    """休市判斷目前用的是哪份日曆：official＝快取中的證交所官方休市表含當年（台北）日期；static＝退回 config 靜態清單。只讀。"""
    c = _cache_get("official_holidays", _HOLIDAY_API_CACHE_TTL_SEC)
    y = str(year or datetime.now(timezone(timedelta(hours=8))).year)
    return "official" if c and any(str(d).startswith(y + "-") for d in c) else "static"


def _fetch_official_holiday_set() -> Optional[set]:
    """向 TWSE 官方 OpenAPI 查詢當年度休市日期，回傳 {'2026-01-01', ...} 格式的
    集合；查不到（含網路失敗、非預期回應格式）回傳 None，呼叫端會退回靜態清單。"""
    global _holiday_fail_until
    if c := _cache_get("official_holidays", _HOLIDAY_API_CACHE_TTL_SEC):
        return c
    if time.time() < _holiday_fail_until:
        return _holiday_back.get("days")          # 近期已失敗 → 用備援（沒有就退回靜態清單），不重打、不洗 log
    if not network_allowed():
        return _holiday_back.get("days")          # 只讀快取模式（維運中心）：不連線、不記失敗
    import req_budget as _rb
    if _rb.in_request():
        # ★ 2026-12-20 載入效能：休市表幾乎每個端點都會用到（交易日判斷）。快取未命中時網頁請求原本要陪等
        # 證交所 OpenAPI 最多 10 秒（故障注入：/api/freshness、/api/intraday/series 各 10 秒）。改成背景抓
        # （同一時間只抓一次），網頁最多等 2 秒；等不到這一次退回 config 靜態清單（與官方表查不到時同一條備援），
        # 不記成抓取失敗，背景抓完寫入快取，下一個請求就用官方表（背景抓取期間其他請求不再等，直接用靜態清單）。
        try:
            return _rb.run("official_holidays", _fetch_official_holiday_set, _HOLIDAY_WEB_WAIT, join_budget=0.0)
        except _rb.Pending:
            return _holiday_back.get("days")
    try:
        r = requests.get("https://openapi.twse.com.tw/v1/holidaySchedule/holidaySchedule",
                          headers=HEADERS, timeout=10)
        if r.status_code != 200:
            _holiday_fail_until = time.time() + _HOLIDAY_FAIL_TTL_SEC
            logger.warning(f"_fetch_official_holiday_set: HTTP {r.status_code}（{_HOLIDAY_FAIL_TTL_SEC // 60} 分鐘內改用備援休市表）")
            return _holiday_fallback()
        rows = r.json()
        result = set()
        names = {}
        for row in rows:
            date_raw = (row.get("Date") or "").strip()  # 民國年格式，例如 "1150101"
            if len(date_raw) != 7:
                continue
            # ★ 2026-11-14（稽核 BUG-4，使用者同意修正；以實際回應核實）：休市表同時列出「國曆新年開始交易日」
            # 「農曆春節前最後交易日」「農曆春節後開始交易日」——這些是有開盤的交易日，不能當休市。
            _name = str(row.get("Name") or "")
            if "開始交易" in _name or "最後交易" in _name:
                continue
            roc_year, month, day = int(date_raw[:3]), date_raw[3:5], date_raw[5:7]
            result.add(f"{roc_year + 1911}-{month}-{day}")
            if _name:
                names[f"{roc_year + 1911}-{month}-{day}"] = _name[:40]
        if not result:
            _holiday_fail_until = time.time() + _HOLIDAY_FAIL_TTL_SEC
            logger.warning(f"_fetch_official_holiday_set: 回應無有效日期（{_HOLIDAY_FAIL_TTL_SEC // 60} 分鐘內改用備援休市表）")
            return _holiday_fallback()
        _holiday_keep(result)
        _cache_set("official_holiday_names", names)      # 12/16 財經日曆：休市日名稱（只供顯示）
        return _cache_set("official_holidays", result)
    except Exception as e:
        _holiday_fail_until = time.time() + _HOLIDAY_FAIL_TTL_SEC
        logger.warning(f"_fetch_official_holiday_set: {e}（{_HOLIDAY_FAIL_TTL_SEC // 60} 分鐘內改用備援休市表）")
        return _holiday_fallback()


_HOLIDAY_LAST_KEY = "official_holidays_last"
_holiday_back: Dict[str, set] = {}          # 官方抓不到時用的休市日；抓到就清空


def _holiday_keep(days: set) -> None:
    """官方休市表抓成功就存一份（內容沒變不重寫）。官方表只有一個年度，換年度時舊年度一起留著。"""
    _holiday_back.clear()
    try:
        from state_store import store
        old = store.get_meta(_HOLIDAY_LAST_KEY, None) or []
        years = {d[:4] for d in days}
        now = sorted(set(days) | {d for d in old if isinstance(d, str) and d[:4] not in years})
        if now != old:
            store.set_meta(_HOLIDAY_LAST_KEY, now)
    except Exception as e:
        logger.warning(f"休市表存檔失敗：{type(e).__name__}")


def _holiday_fallback() -> Optional[set]:
    """12/30（站主核准）：上一份官方休市表，加上人事行政總處辦公日曆的平日放假日。都沒有就回 None（退回內建清單）。
    呼叫端一律再併內建清單，所以只會多出休市日，不會少。"""
    days = set()
    try:
        from state_store import store
        days |= {d for d in store.get_meta(_HOLIDAY_LAST_KEY, None) or [] if isinstance(d, str) and len(d) == 10}
    except Exception as e:
        logger.warning(f"休市表讀回失敗：{type(e).__name__}")
    try:
        import backup_sources
        days |= backup_sources.office_holidays((datetime.now(timezone.utc) + timedelta(hours=8)).year) or set()
    except Exception as e:
        logger.warning(f"辦公日曆備援失敗：{type(e).__name__}")
    if days:
        _holiday_back["days"] = days
    return _holiday_back.get("days")

def _is_national_holiday(now) -> bool:
    """預先公布的國定假日休市（證交所官方 holidaySchedule，查不到退回 config 靜態清單）。"""
    year = now.year
    date_str = now.strftime("%Y-%m-%d")
    official = _fetch_official_holiday_set()
    if official is not None:
        # ★ 2026-11-14：官方 API 只回「一個年度」（2026-11 實測回的已是 2027 年），當年剩下的假日要靠靜態清單補
        return date_str in official or date_str in (TW_MARKET_HOLIDAYS.get(year) or ())
    holidays = TW_MARKET_HOLIDAYS.get(year)
    if holidays is None:
        if year not in _holiday_warned_years:
            _holiday_warned_years.add(year)
            logger.warning(f"_is_national_holiday: 官方 API 查詢失敗，且 config.TW_MARKET_HOLIDAYS 沒有 {year} 年的休市日清單，"
                            f"目前只用「是否週末」判斷開盤，平日遇到國定假日會誤判成開盤，需要手動補上該年度清單")
        return False
    return date_str in holidays

def tw_holiday_calendar(now=None) -> Dict:
    """2026-12-16 財經日曆：去年、今年與明年的台股休市日（平日）。證交所官方休市表（只回一個年度）
    ＋ config 靜態清單補另一個年度。回傳 {dates: [...], names: {日期: 名稱}, source: {年: official|static|none},
    us_dates: [美股例行休市日]}；名稱只有官方表才有。查不到就只回靜態清單（不編造）。"""
    now = now or datetime.now(timezone(timedelta(hours=8)))
    years = (now.year - 1, now.year, now.year + 1)       # 前一年：一月時日曆仍會往回看到去年 12 月
    official = _fetch_official_holiday_set() or set()
    names = dict(_cache_get("official_holiday_names", _HOLIDAY_API_CACHE_TTL_SEC) or {})
    dates, src = set(), {}
    for y in years:
        off_y = {d for d in official if str(d).startswith(f"{y}-")}
        st_y = set(TW_MARKET_HOLIDAYS.get(y) or ())
        dates |= off_y | st_y
        src[str(y)] = "official" if off_y and not _holiday_back else ("static" if st_y else "none")
    us = set()
    for y in years:                             # 美股例行休市（依紐約證交所規則推算，見 us_market_holidays）
        try:
            us |= {d.isoformat() for d in us_market_holidays(y)}
        except Exception:
            pass
    return {"dates": sorted(dates), "names": {k: v for k, v in names.items() if k in dates},
            "source": src, "us_dates": sorted(us)}


def holiday_calendar_status(now=None) -> Dict:
    """DATA-12（12/06）：明年的休市日曆是否已載入。靜態表（config.TW_MARKET_HOLIDAYS）是官方 API 失敗時的唯一備援，
    沒有明年的表，跨年後官方 API 一失敗，平日國定假日就會被當成開盤日。每年 11 月起才檢查明年（check=True）。
    official：證交所官方休市表目前是否查得到明年的日期（官方通常年底才公布隔年）。"""
    now = now or datetime.now(timezone(timedelta(hours=8)))
    nxt = now.year + 1
    check = now.month >= 11
    official_ok = None
    if check:                                   # 11 月前不檢查，也不連線
        try:
            off = _fetch_official_holiday_set()
            official_ok = None if not off or _holiday_back else any(str(d).startswith(f"{nxt}-") for d in off)
        except Exception:
            official_ok = None
    return {"year": nxt, "check": check, "static": bool(TW_MARKET_HOLIDAYS.get(nxt)),
            "official": official_ok}


def _closure_reason(now) -> Optional[str]:
    """今日休市原因：'national'（預先公布的國定假日）、'typhoon'（颱風／天災臨時休市）、
    或 None（有開盤）。只讀、不做網路探測——颱風判定由 refresh_typhoon_state 背景更新後
    存在 _typhoon_state，這裡只讀當日已判定的結果（請求路徑零網路呼叫）。"""
    if _is_national_holiday(now):
        return "national"
    if (now.weekday() < 5 and _typhoon_state.get("date") == now.strftime("%Y-%m-%d")
            and _typhoon_state.get("reason") == "typhoon"):
        return "typhoon"
    if now.weekday() < 5:                     # 過去已判定的颱風休市日（例如昨天）
        _load_typhoon_past()
        if now.strftime("%Y-%m-%d") in _typhoon_past["dates"]:
            return "typhoon"
    return None

def _is_tw_market_holiday(now) -> bool:
    """今日是否休市（國定假日 or 颱風／天災臨時休市）。既有呼叫端行為不變。"""
    return _closure_reason(now) is not None


def market_closed_strict(now) -> bool:
    """★ 2026-12-06 F-03：與 _is_tw_market_holiday 相同的判斷，但「無法確定」時拋出例外，而不是當成開市。
    無法確定＝官方休市表查不到且 config 沒有該年度清單、或颱風休市歷史讀取失敗。
    給每日虧損熔斷的日期範圍使用（讀不到就停發新訊號），其他呼叫端維持原本「讀不到當成開市」的行為。"""
    if now.weekday() < 5:
        _off = _fetch_official_holiday_set()
        _yr = f"{now.year}-"
        # 必須有涵蓋「該年度」的清單（官方 API 只回單一年度，可能是別的年度；Codex 12/06 第 3 輪 #1）
        if TW_MARKET_HOLIDAYS.get(now.year) is None and not (_off and any(str(x).startswith(_yr) for x in _off)):
            raise RuntimeError(f"{now.year} 年休市日清單無法取得（官方與靜態清單都沒有涵蓋該年度）")
        _load_typhoon_past()
        if not _typhoon_past.get("loaded"):
            raise RuntimeError("颱風休市歷史讀取失敗")
    return bool(_is_tw_market_holiday(now))


def market_closed_cached(d) -> Optional[bool]:
    """★ 2026-12-27：只讀快取的休市判斷（畫面上的比較值、歷史缺日用）。絕不對外連線，也不等休市表。
    True＝休市（週末、國定假日、已記錄的臨時休市）；False＝交易日；None＝無法確認
    （記憶體裡的官方休市表與 config 靜態清單都沒有那一年、或臨時休市紀錄讀不到），呼叫端不可當成交易日。
    休市表超過更新間隔仍可用：國定假日一年公布一次，更新由背景與排程負責。"""
    if d.weekday() >= 5:
        return True
    ds, yr = d.strftime("%Y-%m-%d"), f"{d.year}-"
    official = (_cache.get("official_holidays") or {}).get("data") or ()
    static = TW_MARKET_HOLIDAYS.get(d.year)
    if ds in official or ds in (static or ()):
        return True
    if static is None and not any(str(x).startswith(yr) for x in official):
        return None
    if _typhoon_state.get("date") == ds and _typhoon_state.get("reason") == "typhoon":
        return True
    _load_typhoon_past()                              # 只讀資料庫；讀不到時 60 秒內不重試
    if ds in _typhoon_past["dates"]:
        return True
    return False if _typhoon_past.get("loaded") else None


def _is_trading_session() -> bool:
    now = datetime.now(timezone(timedelta(hours=8)))
    return now.weekday() < 5 and 540 <= now.hour*60+now.minute <= 810 and not _is_tw_market_holiday(now)

def fetch_stock_institutional(code: str, date_str=None) -> Dict:
    return fetch_institutional_flow(date_str).get(code, {})

def prev_trading_day(now) -> Optional[str]:
    """now（台北時間）之前最近一個交易日 YYYY-MM-DD：跳過週末、官方國定假日與已判定並存下的颱風休市日
    （_closure_reason；2026-12-08 審查）。出錯時回 None（前端就退回「前一個平日」規則）。"""
    try:
        d = now
        for _ in range(20):
            d = d - timedelta(days=1)
            if d.weekday() < 5 and _closure_reason(d) is None:
                return d.strftime("%Y-%m-%d")
    except Exception:
        return None
    return None


def get_market_session() -> Dict:
    now = datetime.now(timezone(timedelta(hours=8)))
    m   = now.hour*60+now.minute
    if now.weekday()>=5: return {"session":"weekend","session_zh":"週末休市","is_open":False,"taipei_time":now.strftime("%H:%M")}
    reason = _closure_reason(now)
    if reason == "typhoon":
        # session 仍回 "holiday"，讓所有既有「== holiday 就跳過」的守門（排程掃描、watchdog、
        # 新鮮度）不改一行就自動涵蓋颱風假；只有對外顯示的中文與 reason 區分成臨時休市。
        return {"session":"holiday","session_zh":"臨時休市（颱風／天災）","is_open":False,"reason":"typhoon","taipei_time":now.strftime("%H:%M")}
    if reason == "national":
        return {"session":"holiday","session_zh":"國定假日休市","is_open":False,"reason":"national","taipei_time":now.strftime("%H:%M")}
    if 540<=m<=810:      return {"session":"trading", "session_zh":"交易時段","is_open":True, "taipei_time":now.strftime("%H:%M")}
    if m<540:            return {"session":"pre_market","session_zh":"盤前",  "is_open":False,"taipei_time":now.strftime("%H:%M")}
    return               {"session":"after_market","session_zh":"盤後",      "is_open":False,"taipei_time":now.strftime("%H:%M")}



# ════════════════════════════════════════════════
# 早盤前K線快取增量更新 + 完整性檢查
# ════════════════════════════════════════════════
# ★ 新增：2026-09-24——使用者要求「早盤還沒開始之前先掃描並比對是否和歷史
# K線圖都正確，以後再去做其他動作」。這裡在每天開盤前（見 app.py
# job_premarket_cache_refresh，排在 08:00，早於 09:00 開盤且晚於前一天
# 收盤資料定案的時間）主動把全市場的K線快取補到最新，並對其中一小部分抽樣
# 用「強制重抓、跳過快取」的方式再驗證一次，確保快取沒有壞掉/卡在舊資料——
# 如果早盤前就先把這件事做完，16:30 的正式掃描就能直接吃現成的快取，
# 不用再對 yfinance 重新下載，這是「掃描速度」跟「準確度」同時要顧到的原因：
# 光是增量更新不夠，還要有一個獨立的驗證步驟確認更新真的成功、資料真的對。
def premarket_cache_refresh(sample_validate: int = 20) -> Dict:
    from stock_universe import build_universe
    import concurrent.futures

    universe = build_universe()
    tickers = [s["ticker"] for s in universe]
    total = len(tickers)
    logger.info(f"premarket_cache_refresh: 開始更新 {total} 檔的K線快取")

    success, failed = 0, []
    _yf0 = dict(_YF_STATS)              # ★ 2026-11-29 A1：區分「真的從 Yahoo 更新」與「只讀到快取」
    _md0 = dict(_OHLCV_MODE)
    _CONCURRENCY = 4  # 沿用 scanner.py 的保守並行數，避免早盤前就把 Render 512MB 方案的記憶體/外部API額度用光
    for i in range(0, total, 50):
        batch = tickers[i:i+50]
        with concurrent.futures.ThreadPoolExecutor(max_workers=_CONCURRENCY) as pool:
            futures = {pool.submit(fetch_ohlcv, t, "daily"): t for t in batch}
            for fut in concurrent.futures.as_completed(futures):
                t = futures[fut]
                try:
                    if fut.result():
                        success += 1
                    else:
                        failed.append(t)
                except Exception as e:
                    failed.append(t)
                    logger.warning(f"premarket_cache_refresh: {t} 更新失敗: {e}")
        time.sleep(1)

    # 抽樣完整性驗證：對已更新成功的標的隨機抽一小部分，跳過快取直接對
    # yfinance 重抓最近5天，比對「快取裡的最新收盤價」是否跟「這次重抓到的
    # 最新收盤價」一致，藉此驗證快取沒有卡在舊資料、或被寫壞。
    import random
    from state_store import store
    validated_ok = validated_ticker_count = 0
    mismatches = []
    sample_pool = [t for t in tickers if t not in failed]
    sample = random.sample(sample_pool, min(sample_validate, len(sample_pool))) if sample_pool else []
    for t in sample:
        try:
            cached = store.get_cached_ohlcv_bars(t, "daily", limit=1)
            if not cached:
                continue
            cached_close = cached[-1]["close"]
            if not YFINANCE_OK:
                continue
            h = yf.Ticker(t).history(period="5d", interval="1d", auto_adjust=True)
            if h is None or h.empty:
                continue
            fresh_close = round(float(h["Close"].iloc[-1]), 2)
            validated_ticker_count += 1
            # 千分之一以內的差異視為浮點數/資料源精度落差，不當成不一致
            if abs(fresh_close - cached_close) / max(fresh_close, 0.01) < 0.001:
                validated_ok += 1
            else:
                mismatches.append({"ticker": t, "cached": cached_close, "fresh": fresh_close})
        except Exception as e:
            logger.warning(f"premarket_cache_refresh 驗證 {t}: {e}")

    stats = {
        "total": total, "success": success, "failed_count": len(failed),
        "failed_sample": failed[:20],
        "validated": validated_ticker_count, "validated_ok": validated_ok,
        "mismatches": mismatches,
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "yahoo_ok": _YF_STATS["ok"] - _yf0["ok"],
        "yahoo_down": _YF_STATS["down"] - _yf0["down"],
        "yahoo_circuit_open": yahoo_circuit_open(),
        "fetch_mode": {k: _OHLCV_MODE[k] - _md0[k] for k in _OHLCV_MODE},
    }
    logger.info(
        f"premarket_cache_refresh: K 線抓取方式 {stats['fetch_mode']}（full=整段、incr=增量、redo=漂移重抓、skip=重抓失敗不寫）")
    logger.info(
        f"premarket_cache_refresh: 完成，成功 {success}/{total}（失敗 {len(failed)}），"
        f"抽樣驗證 {validated_ticker_count} 檔，一致 {validated_ok} 檔，不一致 {len(mismatches)} 檔"
    )
    return stats
