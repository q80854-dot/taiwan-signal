"""盤中全市場快照的 Yahoo 股市備援（2026-12-08 站主核准；同日站主要求「無縫銜接」）。

證交所 MIS 這一輪沒回、或回的不是今天的代號，盤中（09:00–13:30）就在同一輪用 Yahoo 股市補上，只用在盤中畫面顯示
（盤中快照、排行、廣度顯示）；不寫進收盤定案日 K（day_bars_mis，收盤掃描會用），也不給策略、下單判斷。
2026-12-17 站主核准：盤中停損停利安全網（只發站主警示）在 MIS、富果都沒有今天價時，可用快照裡已過關卡的這份備援價
（realtime.fresh_prices → _snapshot_backup_prices）。
MIS 下一輪恢復就自動回到 MIS（每輪重新判斷，不需人工切換）。

來源（兩層）：
1. 指定代號查詢：StockServices.stockList，每次 50 檔（12/08 實測上限約 70 檔），只查 MIS 缺的代號。
2. 指定代號查詢失敗時，改掃類股報價（StockServices.getClassQuotes，依類股分頁、每頁 30 檔；類股從 /class 解析，每天快取，
   權證、牛熊證類股跳過）補失敗的那幾檔。
- 每筆的成交時間（regularMarketTime，UTC）換成台北時間，只收「今天」且有成交量的列；沒成交（"-"）照實記 None，不補舊價。
- 欄位語義 12/08 盤中實測：volume 是股數（2330 為 29,043,000，volumeK 29,043）；昨收與漲跌停價一致；
  代號市場標錯時 Yahoo 會回正確市場的列（6488.TW → 6488.TWO），以回傳的市場核對要求的市場。
- 昨收必須是唯一能推出 Yahoo 兩邊漲跌停價的合法價位（依股票／ETF 升降單位），否則昨收記 None、漲跌留空。
- 請求之間至少間隔 _GAP 秒；每個請求（含慢速回傳）都受整輪期限限制；連續 3 次失敗就停（可能被擋），不硬抓。
- 環境變數 YAHOO_FALLBACK=0 可關閉。
"""
import logging
import math
import os
import re
import threading
import time
from decimal import Decimal
from concurrent.futures import ThreadPoolExecutor, TimeoutError as _FutTimeout
from datetime import datetime, timedelta, timezone
from typing import Dict, Iterable, List, Optional, Tuple

import requests

from crawler import speed as _speed

logger = logging.getLogger(__name__)

CLASS_URL = "https://tw.stock.yahoo.com/class"
QUOTES_URL = "https://tw.stock.yahoo.com/_td-stock/api/resource/StockServices.getClassQuotes"
LIST_URL = "https://tw.stock.yahoo.com/_td-stock/api/resource/StockServices.stockList;symbols="
_BATCH = 50                # 指定代號查詢每次幾檔（實測 70 可、80 回 400）
_HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; TaiwanSignal/1.0)",
            "Accept": "application/json, text/plain, */*"}
_GAP = 0.6                 # 兩次請求最少間隔（秒）
_BUDGET_SEC = 240          # 一輪最多花多少秒（快照每 5 分鐘一次，要留時間給下一輪）
_MAX_PAGES = 40            # 單一類股最多翻幾頁（防分頁回圈）
_SKIP_SECTOR = re.compile(r"認購|認售|牛證|熊證")
_TZ8 = timezone(timedelta(hours=8))

_lock = threading.Lock()
_sectors_cache: Dict = {"date": None, "list": None}
_stats: Dict = {"rounds": 0, "last_ok_at": None, "last_n": 0, "last_error": None, "last_secs": None, "last_mode": None}
_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="yahoo")   # 讓每個請求有硬性總期限（到期不等它）
_POOL_MAX = 4
_inflight = {"n": 0}       # 背景還在跑的請求數；滿了就不再送（卡住的請求不會越堆越多；Codex 第 5 輪）
_block = {"until": 0.0, "why": None}    # Yahoo 明確拒絕（429／403／挑戰頁）後跨輪冷卻，期間不打任何 Yahoo 端點
_BLOCK_SEC = 300
_SWEEP_SEC = 60            # 指定代號查詢失敗、退回掃類股時，最多用多少秒（不拖住整份快照）
_ABSENT_SEC = 1800         # 完整掃過全部類股仍找不到今天成交的代號：30 分鐘內不再為它掃類股（指定代號查詢照常每輪問）
_absent: Dict[str, float] = {}   # 「代號@市場」→ 記錄時間（2026-12-09：停牌、尚無成交的代號每輪觸發整輪類股掃描，一輪多達上百個請求）
_absent_hit: Dict[str, float] = {}   # 「代號@市場」→ 最近一次查到今天成交的時間（較早開始的掃描不可把它寫回找不到）
# 12/16 系統審查：類股掃描一輪要 60 秒以上，期限內從來掃不完 → _absent 永遠寫不進去，每 5 分鐘快照都重掃 48 秒
# （正式站 log：「要求 2 檔、取得 1 檔、48.1s」每輪出現）。這輪沒掃完、仍沒找到的代號記為「暫緩」，_DEFER_SEC 內
# 不再為它掃類股（指定代號查詢照常每輪問）。不宣稱「找不到」，畫面照樣是「—」或其他來源。
_DEFER_SEC = 600
_deferred: Dict[str, float] = {}   # 「代號@市場」→ 這輪類股掃描沒掃完、仍未找到的時間


def enabled() -> bool:
    return os.getenv("YAHOO_FALLBACK", "1").strip().lower() not in ("0", "false", "off", "no", "")


def _num(v) -> Optional[float]:
    """有限、非負的數字；其他（"-"、NaN、無限大、負值、怪格式）一律 None。"""
    if isinstance(v, dict):
        v = v.get("raw")
    try:
        f = float(str(v).replace(",", ""))
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) and f >= 0 else None


def _is_zero(v) -> bool:
    """來源明確給 0（數字 0、字串 "0"／"0.00"、{"raw": "0"}）；"0,,0"、"1e-400" 之類怪格式不算（Codex 第 4 輪）。"""
    if isinstance(v, dict):
        v = v.get("raw")
    if isinstance(v, bool):
        return False
    if isinstance(v, Decimal):                  # JSON 數字以 Decimal 解析，1e-400 不會下溢成 0（Codex 第 5 輪）
        return v == 0
    if isinstance(v, (int, float)):
        return v == 0
    return isinstance(v, str) and re.fullmatch(r"0+(?:\.0+)?", v.strip()) is not None


def _tick(p: float, etf: bool) -> float:
    """台股升降單位（股票；ETF 50 元以下 0.01、以上 0.05）。"""
    if etf:
        return 0.01 if p < 50 else 0.05
    for lim, t in ((10, 0.01), (50, 0.05), (100, 0.1), (500, 0.5), (1000, 1.0)):
        if p < lim:
            return t
    return 5.0


def _limits(ref: float, etf: bool) -> Tuple[float, float]:
    """由參考價推漲跌停價（±10%，漲停向下、跌停向上取到升降單位）。"""
    up, dn = ref * 1.1, ref * 0.9
    tu, td = _tick(up, etf), _tick(dn, etf)
    return (round(math.floor(up / tu + 1e-9) * tu, 4), round(math.ceil(dn / td - 1e-9) * td, 4))


def _ref_candidates(lu: float, ld: float, etf: bool) -> List[float]:
    """在合法價位（依股票／ETF 升降單位）中，找出所有能同時推出這組漲跌停價的參考價。"""
    c1, c2 = lu / 1.1, ld / 0.9
    x, hi, out = min(c1, c2) * 0.95 - 0.05, max(c1, c2) * 1.05 + 0.05, []     # 兩邊反推、含低價與跳檔邊界
    x = max(x, 0.01)
    t = _tick(x, etf)
    x = round(math.ceil(x / t - 1e-9) * t, 4)
    for _ in range(2000):                       # 保護：最多 2000 個價位
        if x > hi:
            break
        u, d = _limits(x, etf)
        if abs(u - lu) < 1e-6 and abs(d - ld) < 1e-6:
            out.append(x)
        x = round(x + _tick(x, etf), 4)
    return out


def prev_matches_limits(prev: Optional[float], lu: Optional[float], ld: Optional[float],
                        etf: Optional[bool] = None) -> bool:
    """昨收是不是「唯一」能推出 Yahoo 兩邊漲跌停價的合法參考價（Codex 12/08 第 3、4 輪）。
    etf：True／False 依該類升降單位；None（不知道）兩種都算，候選合併後仍須唯一。
    例：91.9 與 92.0 都推出 101.0／82.8 → 無法確定；10.19 不是股票合法價位（10 元以上跳 0.05）→ 不收。缺任一值＝False。"""
    if not (prev and lu and ld):
        return False
    kinds = (False, True) if etf is None else (bool(etf),)
    cands = sorted({c for k in kinds for c in _ref_candidates(lu, ld, k)})
    return len(cands) == 1 and abs(cands[0] - prev) < 1e-6


def parse_sectors(html: str) -> List[Tuple[str, str, str]]:
    """從類股頁 HTML 取出 (exchange, sectorId, 類股名)。權證、牛熊證類股不要。
    網址參數順序不限、名稱可包在巢狀標籤裡（Claude 審查 12/08）。"""
    out, seen = [], set()
    for m in re.finditer(r'<a\b[^>]*href=("[^"]*class-quote\?[^"]*"|\'[^\']*class-quote\?[^\']*\')[^>]*>(.*?)</a>', html, re.S):
        href = m.group(1)[1:-1].replace("&amp;", "&")
        sid = re.search(r'[?&]sectorId=(\d+)', href)
        ex = re.search(r'[?&]exchange=(TAI|TWO)\b', href)
        if not sid or not ex:
            continue
        key = (ex.group(1), sid.group(1))
        if key in seen:
            continue
        seen.add(key)
        name = re.sub(r"<[^>]+>", "", m.group(2)).strip()[:20]
        if _SKIP_SECTOR.search(name):
            continue
        out.append((key[0], key[1], name))
    return out


_BOND_ETF = re.compile(r"00\d{3,4}B")


def _no_limit(v) -> bool:
    """來源明確表示「沒有漲跌停價」：空值，或 Yahoo 對無漲跌幅 ETF 給的 {"raw": "-"}（12/09 實測 00646、00687B）。
    其他看不懂的值（例如 0、亂碼）不算，照舊當成漲跌停價缺漏。"""
    if isinstance(v, dict):
        v = v.get("raw")
    return v in (None, "", "-", {})


def parse_row(x: Dict, today: str) -> Optional[Dict]:
    """Yahoo 一筆報價轉成與 realtime.parse_mis_row 相同的欄位。成交時間不是今天的，日期照實填（呼叫端判斷）。"""
    sym = str(x.get("symbol") or "")
    m = re.fullmatch(r"([0-9A-Z]{4,6})\.(TW|TWO)", sym)
    if not m:
        return None
    code, sfx = m.group(1), m.group(2)
    t = x.get("regularMarketTime")
    date = tm = None
    if isinstance(t, str) and t:
        try:
            dt = datetime.fromisoformat(t.replace("Z", "+00:00"))       # 可帶毫秒或時區位移
            if dt.tzinfo is None:
                raise ValueError("缺時區")                               # 不知道時區就不猜
            dt = dt.astimezone(_TZ8)
            date, tm = dt.strftime("%Y-%m-%d"), dt.strftime("%H:%M:%S")
        except ValueError:
            pass
    _pos = lambda v: v if v else None        # 價格類欄位：0 視同缺值
    price = _pos(_num(x.get("price")))
    prev = _pos(_num(x.get("regularMarketPreviousClose")))
    vol = _num(x.get("volume"))               # 字串、數字或 {"raw": ...} 都可；缺值是 None
    lu, ld = _pos(_num(x.get("limitUpPrice"))), _pos(_num(x.get("limitDownPrice")))
    _ht = str(x.get("holdingType") or "").upper()
    etf = True if _ht == "ETF" else (False if _ht == "EQUITY" else (True if code.startswith("00") else None))
    if price and ((lu and price > lu + 1e-6) or (ld and price < ld - 1e-6)):
        price = None       # 成交價超出自己給的漲跌停（單邊已知也檢查）：欄位互相矛盾，這列不收（Codex 第 5、7 輪）
    prev_raw = prev        # 來源原始昨收：審查關卡逐檔核對官方昨收用（Codex 12/08 第 7 輪）
    # 有漲跌停價卻推不出：今日參考價≠昨收（除權息、減資），審查關卡不收（Codex 12/08 第 9 輪）
    # 沒給兩邊漲跌停價時也無從確認今天參考價＝昨收（Codex 12/08 第 10 輪）
    ref_mismatch = bool(not (lu and ld) or not prev_matches_limits(prev, lu, ld, etf))
    if not prev_matches_limits(prev, lu, ld, etf):
        # 昨收推不出 Yahoo 給的兩邊漲跌停價（除權息、減資，或缺漲跌停價無從確認）：不拿它算漲跌，照實留空（Codex 12/08 第 2 輪）
        prev = None
    q = {"code": code, "name": x.get("symbolName"), "market": "TSE" if sfx == "TW" else "OTC",
         "price": price, "prev_close": prev, "prev_raw": prev_raw, "ref_mismatch": ref_mismatch,
         "open": _pos(_num(x.get("regularMarketOpen"))), "high": _pos(_num(x.get("regularMarketDayHigh"))),
         "low": _pos(_num(x.get("regularMarketDayLow"))),
         # Yahoo 的 volume 是股數，換成張；缺值是 None（不知道），字面 0 才是確認沒成交
         # 債券 ETF（代號 00xxxB）12/08 核對量有 ×10 單位差：張數照實留空（不拿去排行、估成交值），股數仍供「有成交」判斷
         "volume_lots": (None if _BOND_ETF.fullmatch(code) else int(vol // 1000)) if vol is not None else None,
         "volume_shares": vol,
         "limit_up": lu, "limit_down": ld,
         # Yahoo 對無漲跌幅限制的標的（部分 ETF、新上市前五日）不給漲跌停價；與 MIS 的佔位值語義一致：兩個都缺就標示
         "no_price_limit": _no_limit(x.get("limitUpPrice")) and _no_limit(x.get("limitDownPrice")),
         "time": tm, "date": date, "source": "Yahoo 股市（備援）",
         "vol_zero": _is_zero(x.get("volume"))}
    if price and prev:
        q["change"] = round(price - prev, 2)
        q["change_pct"] = round((price / prev - 1) * 100, 2)
    else:
        q["change"] = q["change_pct"] = None
    return q


class _Pacer:
    def __init__(self, gap: float):
        self.gap, self.last = gap, 0.0

    def wait(self):
        d = self.last + self.gap - time.time()
        if d > 0:
            time.sleep(d)
        self.last = time.time()


class Blocked(RuntimeError):
    """Yahoo 明確拒絕（429、403、挑戰頁）：整輪停止、跨輪冷卻。"""


def _read(sess, url: str, end: float):
    t0, err = time.time(), "未完成"
    try:
        r = _read0(sess, url, end)
        code = getattr(r, "status_code", 200)
        err = None if code == 200 else f"HTTP {code}"
        return r
    except Exception as e:
        err = e
        raise
    finally:
        _speed.note(url, err is None, (time.time() - t0) * 1000.0, err)     # 每個請求的耗時（12/26）
        with _lock:
            _inflight["n"] -= 1


def _read0(sess, url: str, end: float):
    left = end - time.time()
    r = sess.get(url, headers=_HEADERS, timeout=(min(4.0, left), min(8.0, left)), stream=True)
    if not hasattr(r, "iter_content"):         # 測試用的假回應
        return r
    buf = bytearray()
    try:
        for ch in r.iter_content(8192):
            buf += ch
            if time.time() > end:
                raise RuntimeError("讀取超過期限")
            if len(buf) > 8_000_000:
                raise RuntimeError("回應過大")
    except Exception:
        r.close()
        raise
    r._content = bytes(buf)                     # 讓 r.text／r.json() 用已讀好的內容
    r._content_consumed = True
    return r


def _json(r):
    """數字以 Decimal 解析（不讓 1e-400 之類下溢成 0）。"""
    try:
        return r.json(parse_float=Decimal)
    except TypeError:                           # 測試用的假回應不收參數
        return r.json()


def _get(sess, url: str, end: float, html_ok: bool = False):
    """GET，整個請求（連線、等標頭、讀本文）都不超過期限 end：在背景執行緒跑，到期就不等它（Codex 12/08 第 3、4 輪）。
    背景那個請求最晚在連線 4＋讀取閒置 8 秒、或下一塊資料到達時自行結束。
    html_ok：這個網址本來就是網頁（類股清單頁），回 HTML 不算被擋（2026-12-09 正式站日誌：誤判讓 Yahoo 整天冷卻）。"""
    left = end - time.time()
    if left < 1:
        raise RuntimeError("期限已到")
    with _lock:
        if _inflight["n"] >= _POOL_MAX:
            raise RuntimeError("先前的請求還卡著，這一輪不再送")
        _inflight["n"] += 1
    try:
        fut = _pool.submit(_read, sess, url, end)
    except Exception:
        with _lock:
            _inflight["n"] -= 1
        raise
    try:
        r = fut.result(timeout=max(0.1, end - time.time()))
    except _FutTimeout:
        if fut.cancel():                        # 還沒開始就取消：_read 的 finally 不會跑，在這裡扣回計數（Codex 12/08 第 7 輪）
            with _lock:
                _inflight["n"] -= 1
        raise RuntimeError("請求超過期限")
    _check_block(r, html_ok=html_ok)
    return r


def _check_block(r, html_ok: bool = False):
    code = getattr(r, "status_code", 200)
    if code in (429, 403):
        try:
            ra = float((getattr(r, "headers", None) or {}).get("Retry-After") or 0)
        except (TypeError, ValueError):
            ra = 0
        raise Blocked(f"HTTP {code}", max(_BLOCK_SEC, min(ra, 3600)))
    if html_ok:
        return                                  # 網頁端點回網頁是正常的；真的是驗證頁時解析不到類股，由呼叫端當一般失敗處理（不設跨輪冷卻）
    ct = str((getattr(r, "headers", None) or {}).get("Content-Type") or "")
    if code == 200 and "html" in ct.lower() and "json" not in ct.lower():
        raise Blocked("回應是網頁（可能是驗證／挑戰頁）", _BLOCK_SEC)


def _sectors(sess, pacer, today: str, end: float) -> List[Tuple[str, str, str]]:
    with _lock:
        if _sectors_cache["date"] == today and _sectors_cache["list"]:
            return list(_sectors_cache["list"])
    pacer.wait()
    if time.time() >= end - _REQ_MAX:
        raise RuntimeError("期限將到，不抓類股頁")
    r = _get(sess, CLASS_URL, end, html_ok=True)
    if r.status_code != 200:
        raise RuntimeError(f"類股頁 HTTP {r.status_code}")
    lst = parse_sectors(r.text)
    if len(lst) < 20:
        raise RuntimeError(f"類股頁只解析到 {len(lst)} 個類股（版面可能改了）")
    with _lock:
        _sectors_cache.update(date=today, list=lst)
    return list(lst)


def usable(q: Optional[Dict], today: str) -> bool:
    """可以拿來補盤中快照的列：成交時間是今天、有成交價、而且今天有成交量（沒成交、不是今天、
    或時間是今天卻沒有量的都不收，避免把舊價當成今天的成交）。"""
    return bool(q and q.get("date") == today and q.get("price") and (q.get("volume_shares") or 0) > 0)


def fetch_market(want, today: str, session=None, budget_sec: float = _BUDGET_SEC,
                 deadline: Optional[float] = None, sweep: bool = True, ordered: bool = False) -> Dict[str, Dict]:
    """抓 want 這些代號今天的 Yahoo 報價。回傳 {code: quote}，只含 usable、且與要求市場相同的列；失敗或到期回已拿到的部分。
    want：代號清單，或 {代號: 市場 "TSE"／"OTC"}（給了市場就只收同市場的列；轉板期間不補到另一市場）。
    先用指定代號查詢（每次 50 檔）；查詢失敗的那幾批改掃類股補（sweep=False 不掃，2026-12-10 比新舊用）。
    deadline：絕對時間（time.time()）。
    ordered=True：依 want 給的順序分批送（時間不夠時先送前面的；2026-12-10 比新舊依成交量排序用），預設依代號排序。
    送出（含嘗試送出）的檔數記在 status()["last_sent"]。"""
    mkt = {str(c): m for c, m in want.items() if c} if isinstance(want, dict) else {}
    order = list(dict.fromkeys(str(c) for c in want if c)) if ordered else None
    want = {str(c) for c in want if c}
    _stats["last_sent"] = 0
    out: Dict[str, Dict] = {}
    if not want or not enabled():
        return out
    if time.time() < _block["until"]:
        _stats["last_error"] = f"Yahoo 暫停中（{_block['why']}），{int(_block['until'] - time.time())} 秒後再試"
        _stats["last_mode"] = "blocked"
        return out
    own = session is None
    sess = session or requests.Session()
    t0 = time.time()
    end = min(t0 + budget_sec, deadline) if deadline else t0 + budget_sec
    _stats["last_error"] = None
    st = {"fails": 0, "sent": 0}
    pacer = _Pacer(_GAP)
    mode = "list"
    try:
        failed = _by_symbols(sess, pacer, today, want, mkt, out, end, st, order)
        _now = time.time()

        def _ak(c):                              # 依代號＋要求的市場分開記（轉板時另一市場的紀錄不套用；Codex 12/09）
            return f"{c}@{mkt.get(c) or ''}"
        with _lock:
            for k in [k for k, at in _absent.items() if _now - at >= _ABSENT_SEC]:
                _absent.pop(k, None)
            for k in [k for k, at in _absent_hit.items() if _now - at >= _ABSENT_SEC]:
                _absent_hit.pop(k, None)
            for k in [k for k, at in _deferred.items() if _now - at >= _DEFER_SEC]:
                _deferred.pop(k, None)
            for c in out:
                _absent.pop(_ak(c), None)        # 查到今天成交：清掉舊紀錄，之後漏列時照樣掃類股補
                _deferred.pop(_ak(c), None)
                _absent_hit[_ak(c)] = _now
            skip = {c for c in failed if _ak(c) in _absent or _ak(c) in _deferred}
        to_sweep = (failed - set(out) - skip) if sweep else set()
        if skip:
            _stats["absent_skipped"] = len(skip)
        if to_sweep and time.time() < end - _REQ_MAX:
            mode = "list+sweep"                  # 指定代號查詢失敗的那幾檔，改掃類股補（自己的短預算）
            st["fails"] = 0
            left = _scan(sess, pacer, today, to_sweep, out, min(end, time.time() + _SWEEP_SEC), st, mkt)
            with _lock:
                _hit_at = time.time()
                for c in to_sweep & set(out):    # 類股掃描查到的也記「查到」，並清掉別的呼叫剛寫的找不到（Codex 12/09 第 3 輪）
                    _absent.pop(_ak(c), None)
                    _deferred.pop(_ak(c), None)
                    _absent_hit[_ak(c)] = _hit_at
                for c in to_sweep - set(out) - set(left or ()):   # 沒掃完、仍未找到：暫緩（不寫成找不到）
                    if _absent_hit.get(_ak(c), 0.0) < t0:
                        _deferred[_ak(c)] = _hit_at
            if left:
                with _lock:
                    for c in left:
                        if _absent_hit.get(_ak(c), 0.0) < t0:   # 這輪開始後別的呼叫查到過：不寫回（Codex 12/09 第 2 輪）
                            _absent[_ak(c)] = time.time()
    except Blocked as e:
        _block.update(until=time.time() + e.args[1], why=e.args[0])
        _stats["last_error"] = f"Yahoo 拒絕（{e.args[0]}），暫停 {int(e.args[1])} 秒"
        mode = "blocked"
        logger.warning(f"yahoo_quotes：{_stats['last_error']}")
    finally:
        if own:
            _close_when_idle(sess)
    _stats["rounds"] += 1
    _stats["last_mode"] = mode
    _stats["last_secs"] = round(time.time() - t0, 1)
    _stats["last_n"] = len(out)
    _stats["last_sent"] = st["sent"]
    if out:
        _stats["last_ok_at"] = time.time()
    logger.info(f"yahoo_quotes：要求 {len(want)} 檔、取得 {len(out)} 檔、耗時 {_stats['last_secs']}s（{mode}）"
                + (f"（{_stats['last_error']}）" if _stats["last_error"] else ""))
    return out


def _close_when_idle(sess):
    """沒有背景請求在用這個連線時才關（卡住的請求自己結束後，由垃圾回收釋放）。"""
    with _lock:
        busy = _inflight["n"] > 0
    if not busy:
        try:
            sess.close()
        except Exception:
            pass


def _accept(q, today: str, want: set, mkt: Dict, out: Dict) -> bool:
    """這一列能不能收：要求的代號、還沒收過、市場相同（有給才比）、今天有成交。"""
    return bool(q and q["code"] in want and q["code"] not in out
                and mkt.get(q["code"]) in (None, "", q["market"]) and usable(q, today))


def _by_symbols(sess, pacer, today: str, want: set, mkt: Dict, out: Dict, end: float, st: Dict, order=None) -> set:
    """指定代號查詢，每次 _BATCH 檔。回傳「查詢失敗、還沒補到」的代號（交給類股掃描）。"""
    codes = list(order) if order else sorted(want)
    failed: set = set()
    for i in range(0, len(codes), _BATCH):
        part = codes[i:i + _BATCH]
        if st["fails"] >= 3 or time.time() >= end - _REQ_MAX:
            failed.update(c for c in codes[i:] if st["fails"] >= 3)   # 連續失敗：剩下的交給類股掃描；到期就不再補
            break
        pacer.wait()
        if time.time() >= end - _REQ_MAX:
            break
        syms = ",".join(f"{c}.TWO" if mkt.get(c) == "OTC" else f"{c}.TW" for c in part)
        st["sent"] = st.get("sent", 0) + len(part)
        try:
            r = _get(sess, LIST_URL + syms, end)
            if r.status_code != 200:
                raise RuntimeError(f"HTTP {r.status_code}")
            d = _json(r)
            if not isinstance(d, list):
                raise RuntimeError("回應格式異常")
            if not d:
                # 要了代號卻回空陣列：不算成功、不歸零失敗次數，這批交給類股掃描（Codex 12/08 第 8 輪）
                raise RuntimeError(f"回應空陣列（要求 {len(part)} 檔）")
        except Blocked:
            raise
        except Exception as e:
            st["fails"] += 1
            _stats["last_error"] = f"Yahoo 指定代號查詢：{e}"
            failed.update(part)
            continue
        st["fails"] = 0
        seen: set = set()
        for x in d:
            if not isinstance(x, dict):
                continue
            try:
                q = parse_row(x, today)
            except Exception:                    # 單筆怪資料不影響整批
                continue
            if _accept(q, today, want, mkt, out):
                out[q["code"]] = q
            elif q and q.get("date") == today:
                seen.add(q["code"])              # 今天的列（零成交、市場不符等）：查詢已完成，類股頁也是同一份資料
            # 回的是舊日列：不算查詢完成，照樣交給類股掃描找今天的報價（Codex 12/08 第 14 輪）
        # 只回部分代號：沒出現在回應裡的交給類股掃描補（有回但今天沒成交的不算；Codex 12/08 第 9 輪）
        failed.update(c for c in part if c not in out and c not in seen)
    return failed


_REQ_MAX = 12          # 一個請求最長耗時（連線 4＋讀取 8 秒）；剩不到這麼多時間就不送


def _scan(sess, pacer, today: str, want: set, out: Dict[str, Dict], end: float, st: Dict, mkt: Dict) -> set:
    """掃類股頁補 want 裡還沒拿到的代號。回傳「全部類股都掃完仍找不到今天成交」的代號（呼叫端記下，30 分鐘內不再為它掃）；
    中途因期限、連續失敗、類股頁取不到而停時回空集合（沒掃完不能斷定找不到）。"""
    # 確認今天沒成交的代號（今天、字面 0 量）；與 out 合起來涵蓋全部就提早停。
    # 舊日列、缺量列不算完成：同一代號後面的頁可能還有今天的有效列（Codex 12/08 第 2 輪）
    done_codes: set = set()
    broke = [False]                              # 有類股頁讀取失敗：這輪沒掃完整，不能斷定找不到

    def _done():
        return time.time() >= end - _REQ_MAX or st["fails"] >= 3 or want <= (set(out) | done_codes)
    if _done():                                  # 含冷快取的類股頁請求，也先檢查期限
        return set()
    try:
        sectors = _sectors(sess, pacer, today, end)
    except Blocked:
        raise                                    # 被擋要讓外層設跨輪冷卻（Codex 12/08 第 7 輪）
    except Exception as e:
        _stats["last_error"] = f"Yahoo 類股頁：{e}"
        logger.warning(f"yahoo_quotes：{_stats['last_error']}")
        return set()
    for ex, sid, _name in sectors:
        off, seen_off, pages = 0, set(), 0
        last_page = False                        # 走到「沒有下一頁」才算這個類股掃完整
        while off not in seen_off and pages < _MAX_PAGES:
            if _done():
                return set()
            seen_off.add(off)
            pages += 1
            pacer.wait()
            if time.time() >= end - _REQ_MAX:    # 等間隔後再檢查一次期限
                return set()
            try:
                r = _get(sess, f"{QUOTES_URL};exchange={ex};offset={off};sectorId={sid}", end)
                if r.status_code != 200:
                    raise RuntimeError(f"HTTP {r.status_code}")
                d = _json(r)
                if not isinstance(d, dict) or not isinstance(d.get("list"), list):
                    raise RuntimeError("回應格式異常")
            except Blocked:
                raise
            except Exception as e:
                st["fails"] += 1
                _stats["last_error"] = f"Yahoo {ex}/{sid}：{e}"
                broke[0] = True
                break
            st["fails"] = 0
            for x in d["list"]:
                if not isinstance(x, dict):
                    continue
                try:
                    q = parse_row(x, today)
                except Exception:                # 單筆怪資料不影響整輪
                    continue
                # 只收今天有成交的；已拿到今天有效報價的不再被後面的列覆蓋（Codex 12/08）
                if q and q["code"] in want and q["code"] not in out and mkt.get(q["code"]) in (None, "", q["market"]):
                    if usable(q, today):
                        out[q["code"]] = q
                    elif q.get("date") == today and q.get("vol_zero"):
                        done_codes.add(q["code"])        # 今天、確認 0 量：今天沒成交，不用再找
            pg = d.get("pagination")
            nx = pg.get("nextOffset") if isinstance(pg, dict) else None
            if nx is None:
                # 只有明確給 nextOffset: null 才算最後一頁；分頁欄位缺漏或型別不對只停止翻頁，不算掃完整（Codex 12/09 第 2 輪）
                last_page = isinstance(pg, dict) and "nextOffset" in pg
                break
            try:
                off = int(nx)
            except (TypeError, ValueError, OverflowError):
                break
        if not last_page:
            broke[0] = True                      # 分頁指回已讀頁、格式怪、頁數到上限或讀取失敗：不能斷定找不到（Codex 12/09）
    if broke[0]:
        return set()
    return set(want) - set(out) - done_codes


def status() -> Dict:
    return dict(_stats, enabled=enabled())
