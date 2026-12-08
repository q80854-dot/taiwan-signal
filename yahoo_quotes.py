"""盤中全市場快照的 Yahoo 股市備援（2026-12-08 站主核准）。

只在證交所 MIS 整輪抓不到（被限流、連線被斷）時，補「這一輪 MIS 沒回的代號」，而且只用在盤中畫面顯示
（盤中快照、排行、廣度顯示）；不寫進收盤定案日 K（day_bars_mis，收盤掃描會用），也不給策略、風控、下單判斷。

來源：Yahoo 股市台股分類報價（tw.stock.yahoo.com 的 StockServices.getClassQuotes，依類股分頁、每頁 30 檔）。
- 類股代號從 Yahoo 類股頁（/class）解析，每天快取一次；權證、牛熊證類股（每類上千檔）跳過。
- 每筆的成交時間（regularMarketTime，UTC）換成台北時間，只收「今天」的成交；沒成交（"-"）照實記 None，不補舊價。
- 請求之間至少間隔 _GAP 秒、整輪最多 _BUDGET_SEC 秒；連續 3 次失敗就停（可能被擋），不硬抓。
- 環境變數 YAHOO_FALLBACK=0 可關閉。
"""
import logging
import math
import os
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Dict, Iterable, List, Optional, Tuple

import requests

logger = logging.getLogger(__name__)

CLASS_URL = "https://tw.stock.yahoo.com/class"
QUOTES_URL = "https://tw.stock.yahoo.com/_td-stock/api/resource/StockServices.getClassQuotes"
_HEADERS = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/120 Safari/537.36",
            "Accept": "application/json, text/plain, */*"}
_GAP = 0.6                 # 兩次請求最少間隔（秒）
_BUDGET_SEC = 240          # 一輪最多花多少秒（快照每 5 分鐘一次，要留時間給下一輪）
_MAX_PAGES = 40            # 單一類股最多翻幾頁（防分頁回圈）
_SKIP_SECTOR = re.compile(r"認購|認售|牛證|熊證")
_TZ8 = timezone(timedelta(hours=8))

_lock = threading.Lock()
_sectors_cache: Dict = {"date": None, "list": None}
_stats: Dict = {"rounds": 0, "last_ok_at": None, "last_n": 0, "last_error": None, "last_secs": None}


def enabled() -> bool:
    return os.getenv("YAHOO_FALLBACK", "1").strip() not in ("0", "false", "off", "")


def _num(v) -> Optional[float]:
    """有限、非負的數字；其他（"-"、NaN、無限大、負值、怪格式）一律 None。"""
    if isinstance(v, dict):
        v = v.get("raw")
    try:
        f = float(str(v).replace(",", ""))
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) and f >= 0 else None


def parse_sectors(html: str) -> List[Tuple[str, str, str]]:
    """從類股頁 HTML 取出 (exchange, sectorId, 類股名)。權證、牛熊證類股不要。"""
    out, seen = [], set()
    for m in re.finditer(r'class-quote\?sectorId=(\d+)(?:&amp;|&)exchange=(TAI|TWO)[^>]*>\s*([^<]{0,20})<', html):
        sid, ex, name = m.group(1), m.group(2), (m.group(3) or "").strip()
        if (ex, sid) in seen:
            continue
        seen.add((ex, sid))
        if _SKIP_SECTOR.search(name):
            continue
        out.append((ex, sid, name))
    if not out:                           # 名稱抓不到時退回只取代號（不跳過任何類股；權證列之後依代號過濾）
        for sid, ex in re.findall(r'class-quote\?sectorId=(\d+)(?:&amp;|&)exchange=(TAI|TWO)', html):
            if (ex, sid) not in seen:
                seen.add((ex, sid))
                out.append((ex, sid, ""))
    return out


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
            dt = datetime.strptime(t, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).astimezone(_TZ8)
            date, tm = dt.strftime("%Y-%m-%d"), dt.strftime("%H:%M:%S")
        except ValueError:
            pass
    _pos = lambda v: v if v else None        # 價格類欄位：0 視同缺值
    price = _pos(_num(x.get("price")))
    prev = _pos(_num(x.get("regularMarketPreviousClose")))
    vol_raw = str(x.get("volume") if x.get("volume") is not None else "").strip()
    vol = _num(vol_raw)
    q = {"code": code, "name": x.get("symbolName"), "market": "TSE" if sfx == "TW" else "OTC",
         "price": price, "prev_close": prev,
         "open": _pos(_num(x.get("regularMarketOpen"))), "high": _pos(_num(x.get("regularMarketDayHigh"))),
         "low": _pos(_num(x.get("regularMarketDayLow"))),
         # Yahoo 的 volume 是股數，換成張；缺值是 None（不知道），字面 0 才是確認沒成交
         "volume_lots": int(vol // 1000) if vol is not None else None,
         "limit_up": _pos(_num(x.get("limitUpPrice"))), "limit_down": _pos(_num(x.get("limitDownPrice"))),
         # Yahoo 對無漲跌幅限制的標的（部分 ETF、新上市前五日）不給漲跌停價；與 MIS 的佔位值語義一致：兩個都缺就標示
         "no_price_limit": x.get("limitUpPrice") in (None, "", {}) and x.get("limitDownPrice") in (None, "", {}),
         "time": tm, "date": date, "source": "Yahoo 股市（備援）",
         "vol_zero": bool(re.fullmatch(r"0+(?:\.0+)?", vol_raw))}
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


def _sectors(sess, pacer, today: str) -> List[Tuple[str, str, str]]:
    with _lock:
        if _sectors_cache["date"] == today and _sectors_cache["list"]:
            return list(_sectors_cache["list"])
    pacer.wait()
    r = sess.get(CLASS_URL, headers=_HEADERS, timeout=(5, 15))
    if r.status_code != 200:
        raise RuntimeError(f"類股頁 HTTP {r.status_code}")
    lst = parse_sectors(r.text)
    if len(lst) < 20:
        raise RuntimeError(f"類股頁只解析到 {len(lst)} 個類股（版面可能改了）")
    with _lock:
        _sectors_cache.update(date=today, list=lst)
    return list(lst)


def usable(q: Optional[Dict], today: str) -> bool:
    """可以拿來補盤中快照的列：成交時間是今天、而且有成交價（沒成交或不是今天的都不收，不補舊價）。"""
    return bool(q and q.get("date") == today and q.get("price"))


def fetch_market(want: Iterable[str], today: str, session=None, budget_sec: float = _BUDGET_SEC,
                 deadline: Optional[float] = None) -> Dict[str, Dict]:
    """抓 want 這些代號的 Yahoo 報價（依類股掃，今天有成交的都拿到就提早停）。回傳 {code: quote}，只含 usable 的列；
    失敗或到期回已拿到的部分。deadline：絕對時間（time.time()），每個請求送出前都檢查（Codex 12/08）。"""
    want = {str(c) for c in want if c}
    out: Dict[str, Dict] = {}
    if not want or not enabled():
        return out
    sess = session or requests.Session()
    pacer = _Pacer(_GAP)
    t0 = time.time()
    end = min(t0 + budget_sec, deadline) if deadline else t0 + budget_sec
    fails = 0
    _stats["last_error"] = None

    def _done():
        return time.time() >= end or fails >= 3 or want <= set(out)
    try:
        sectors = _sectors(sess, pacer, today)
    except Exception as e:
        _stats["last_error"] = f"Yahoo 類股頁：{e}"
        logger.warning(f"yahoo_quotes：{_stats['last_error']}")
        return out
    for ex, sid, _name in sectors:
        off, seen_off, pages = 0, set(), 0
        while off not in seen_off and pages < _MAX_PAGES:
            if _done():
                break
            seen_off.add(off)
            pages += 1
            pacer.wait()
            if time.time() >= end:               # 等間隔後再檢查一次期限，到期就不送
                break
            try:
                r = sess.get(f"{QUOTES_URL};exchange={ex};offset={off};sectorId={sid}", headers=_HEADERS, timeout=(5, 10))
                if r.status_code != 200:
                    raise RuntimeError(f"HTTP {r.status_code}")
                d = r.json()
                if not isinstance(d, dict) or not isinstance(d.get("list"), list):
                    raise RuntimeError("回應格式異常")
            except Exception as e:
                fails += 1
                _stats["last_error"] = f"Yahoo {ex}/{sid}：{e}"
                break
            fails = 0
            for x in d["list"]:
                if not isinstance(x, dict):
                    continue
                try:
                    q = parse_row(x, today)
                except Exception:                # 單筆怪資料不影響整輪
                    continue
                # 只收今天有成交的；已拿到今天有效報價的不再被後面的列覆蓋（Codex 12/08）
                if q and q["code"] in want and q["code"] not in out and usable(q, today):
                    out[q["code"]] = q
            pg = d.get("pagination")
            nx = pg.get("nextOffset") if isinstance(pg, dict) else None
            if nx is None:
                break
            try:
                off = int(nx)
            except (TypeError, ValueError):
                break
        if _done():
            break
    _stats["rounds"] += 1
    _stats["last_secs"] = round(time.time() - t0, 1)
    _stats["last_n"] = len(out)
    if out:
        _stats["last_ok_at"] = time.time()
    logger.info(f"yahoo_quotes：要求 {len(want)} 檔、取得 {len(out)} 檔、耗時 {_stats['last_secs']}s"
                + (f"（{_stats['last_error']}）" if fails else ""))
    return out


def status() -> Dict:
    return dict(_stats, enabled=enabled())
