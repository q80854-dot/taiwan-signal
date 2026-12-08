"""加權指數當日 K 線（2026-12-08 站主：「把加權指數的今日分時做成一個完整看盤的當日 K 線圖，
套用相關指標以及即時成交量與相關資訊」；「盤中也試官方資料並搭配其他備援，可以即時切換」）。

來源（每一根 K 棒都標來源；不混用、不補值）：
- official：證交所「每 5 秒指數統計」MI_5MINS_INDEX（加權指數）＋「每 5 秒委託成交統計」MI_5MINS
  （累積委買／委賣筆數與張數、累積成交筆數／張數／金額）。每分鐘一根：該分鐘內（HH:MM:00～HH:MM:55）
  每 5 秒的指數取開高低收；09:00:00 那一筆是開盤前的值（等於昨收、尚無成交），不算進 K 棒。
  13:30 那一根只有 13:30:00 收盤一筆（收盤集合競價結果）。成交量＝該分鐘最後一筆累積值減前一分鐘最後一筆。
  實測 12/08：271 根，Yahoo 1 分 K 與它 270 根開高低收完全一致（唯一不同是 09:00 開盤：官方 09:00:05 起算）。
- cnyes：鉅亨網走勢 API 的 1 分 K（t,o,h,l,c,v）。v 是成交金額（元；12/08 實測盤中逐分鐘與官方成交金額相同）。
  鉅亨的開盤價是前一分鐘收盤（12/08 開高低收與官方全同只有 89／271 根，收盤相同 259 根），畫面照實標註；
  13:30 收盤集合競價那一筆鉅亨放在 13:31～13:35，這裡歸到 13:30 那一根。
- yahoo：Yahoo Finance ^TWII 1 分 K（只有開高低收，成交量一律 0，不是真的 0，所以量顯示「—」）。

驗證：日期必須是要的那天；時間在 09:00～13:30（鉅亨收盤那筆到 13:35）；開高低收都 > 0 且 低 ≤ 開、收 ≤ 高；
累積量不可倒退（倒退的那一分鐘不給量）。備援來源另與證交所即時行情（MIS）最新一筆、或官方 K 棒比對，
差太多就標「不一致」、自動選擇時跳過。

快取：每個來源、每一天各自快取（盤中 50 秒；已收盤且完整的官方資料 6 小時）；抓失敗也快取 60～120 秒，
不連續打外部網站。同一個鍵同時只會有一個請求在抓，其他請求不等它（12/08 審查 H1：原本排隊等鎖，
來源逾時時 12 條執行緒可能全卡住）——直接回上一份資料（標「更新中」）或「讀取中」。
整個 build 有總時限，超過就不再去抓下一個備援；錯誤原因只回固定的中文類別，例外原文只寫日誌。
"""
import logging
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Tuple

import requests

logger = logging.getLogger(__name__)

TZ = timezone(timedelta(hours=8))
URL_IDX = "https://www.twse.com.tw/exchangeReport/MI_5MINS_INDEX?response=json&date={ymd}"
URL_STAT = "https://www.twse.com.tw/exchangeReport/MI_5MINS?response=json&date={ymd}"
URL_CNYES = ("https://ws.api.cnyes.com/ws/api/v1/charting/history?resolution=1&symbol=TWS:TSE01:INDEX"
             "&from={end}&to={start}")
URL_YAHOO = "https://query1.finance.yahoo.com/v8/finance/chart/%5ETWII?interval=1m&range=1d"
_HEADERS = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/120 Safari/537.36",
            "Accept": "application/json"}

SOURCES = ("official", "cnyes", "yahoo")
LABEL = {"official": "證交所官方（每 5 秒指數與委託成交統計）",
         "cnyes": "鉅亨網 1 分 K（備援）",
         "yahoo": "Yahoo Finance 1 分 K（備援）"}
NOTE = {"official": "證交所每 5 秒資料彙整成 1 分 K；成交量為整體市場（不含零股、鉅額、盤後定價）",
        "cnyes": "鉅亨網每根的開盤價是前一分鐘收盤（09:00 那根的開盤是昨收）；成交金額為鉅亨提供，收盤競價歸在 13:30",
        "yahoo": "Yahoo Finance 不提供指數成交量，量能顯示「—」"}

OPEN_MIN, CLOSE_MIN = 9 * 60, 13 * 60 + 30
BUILD_BUDGET = 15.0          # 一個請求最多花幾秒去抓外部來源；超過就只用快取（前端 30 秒放棄）
_cache: Dict[Tuple[str, str], Dict] = {}
_locks: Dict[Tuple[str, str], threading.Lock] = {}
_glock = threading.Lock()
_yahoo_block = {"until": 0.0, "why": None}


def _num(s) -> Optional[float]:
    try:
        v = float(str(s).replace(",", "").strip())
    except (TypeError, ValueError):
        return None
    return v if v == v else None


def _pos(s) -> Optional[float]:
    v = _num(s)
    return v if v is not None and v > 0 else None


def _hm(m: int) -> str:
    return f"{m // 60:02d}:{m % 60:02d}"


def _now() -> datetime:
    return datetime.now(TZ)


def _same_day(j, ymd: str) -> bool:
    d = str(j.get("date") or "").strip()
    if d:
        return d == ymd
    try:
        roc = f"{int(ymd[:4]) - 1911}年{ymd[4:6]}月{ymd[6:8]}日"
    except (TypeError, ValueError):
        return False
    return roc in str(j.get("title") or "").replace(" ", "")


def _ok_bar(o, h, l, c) -> bool:
    return all(v is not None and v > 0 for v in (o, h, l, c)) and l <= min(o, c) + 1e-6 and h >= max(o, c) - 1e-6


# ---------------------------------------------------------------- 官方
def _rows(j, ymd: str, need: List[str]):
    """官方報表 → [(秒數, 時間字串, [欄位值...])]。None＝格式不對或不是這一天；[]＝官方還沒有這天的資料。"""
    if not isinstance(j, dict):
        return None
    if j.get("stat") != "OK":
        return []
    if not _same_day(j, ymd):
        return None
    fields = j.get("fields") or []
    try:
        ti = fields.index("時間")
        idx = [fields.index(f) for f in need]
    except ValueError:
        return None
    out, last = [], -1
    for row in j.get("data") or []:
        try:
            t = str(row[ti]).strip()
            vals = [row[i] for i in idx]
        except (IndexError, TypeError):
            continue
        m = re.match(r"^(\d{2}):(\d{2}):(\d{2})$", t)
        if not m:
            continue
        sec = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3))
        if not (OPEN_MIN * 60 <= sec <= CLOSE_MIN * 60) or sec <= last:
            continue                                   # 盤外、時間倒退或重複：不收
        last = sec
        out.append((sec, t, vals))
    return out


def parse_official(j_idx, j_stat, ymd: str) -> Optional[Dict]:
    """兩份官方報表 → 1 分 K。回 None 表示指數報表不能用；成交統計不能用時 K 棒照給、量為 None。"""
    ix = _rows(j_idx, ymd, ["發行量加權股價指數"])
    if ix is None:
        return None
    if not ix:
        return {"bars": [], "orders": [], "pending": True}
    st = _rows(j_stat, ymd, ["累積委託買進筆數", "累積委託買進數量", "累積委託賣出筆數", "累積委託賣出數量",
                             "累積成交筆數", "累積成交數量", "累積成交金額"]) if j_stat is not None else None
    groups: Dict[int, List[float]] = {}
    ref = None
    for sec, t, (v,) in ix:
        p = _pos(v)
        if p is None:
            continue
        if sec == OPEN_MIN * 60:
            ref = p                                    # 09:00:00：開盤前（昨收），不算進 K 棒
            continue
        groups.setdefault(min(sec // 60, CLOSE_MIN), []).append(p)
    # 成交統計：每分鐘最後一筆累積值；累積值倒退的那一筆整筆不收（不讓量變負）
    cum: Dict[int, List[float]] = {}
    stat_ok = bool(st)
    prev_vals = None
    if st:
        for sec, t, vals in st:
            vs = [_num(x) for x in vals]
            if any(x is None or x < 0 for x in vs):
                continue
            # 只檢查累積「成交」筆數／張數／金額不可倒退；累積委託張數會因撤單、改量而減少（12/08 實測 13:16 後下降），不算錯
            if prev_vals and any(vs[i] < prev_vals[i] for i in (4, 5, 6)):
                stat_ok = False
                continue
            prev_vals = vs
            cum[min(sec // 60, CLOSE_MIN) if sec > OPEN_MIN * 60 else OPEN_MIN - 1] = vs
    bars, orders = [], []
    for m in sorted(groups):
        g = groups[m]
        o, h, l, c = g[0], max(g), min(g), g[-1]
        val = lots = trades = None
        cv = cum.get(m)
        if cv is not None:
            # 12/08 審查 L1：只在「前一分鐘」也有累積值時相減；前一分鐘缺（或那筆倒退被剔除）時這一分鐘量給 None，
            # 不讓它吃進兩分鐘的量。第一根（09:00）沒有 09:00:00 那筆時，從 0 起算（開盤前累積成交本來就是 0）
            base = cum.get(m - 1) or ([0.0] * 7 if m == OPEN_MIN else None)
            if base is not None:
                val, lots, trades = round((cv[6] - base[6]) / 100, 2), round(cv[5] - base[5]), round(cv[4] - base[4])
            orders.append([_hm(m)] + [round(x) for x in cv[:6]] + [round(cv[6] / 100, 2)])
        bars.append([_hm(m), o, h, l, c, val, lots, trades])
    return {"bars": bars, "orders": orders, "ref_0900": ref, "stat_ok": bool(st) and stat_ok,
            "n_5s": len(ix), "last_time": ix[-1][1] if ix else None}


def cum_value_by_minute(j_stat, ymd: str) -> Optional[List[List]]:
    """前一交易日比較用：每分鐘累積成交金額（億元）。"""
    st = _rows(j_stat, ymd, ["累積成交金額"])
    if not st:
        return None
    out: Dict[int, float] = {}
    for sec, t, (v,) in st:
        x = _num(v)
        if x is None or sec == OPEN_MIN * 60:
            continue
        out[min(sec // 60, CLOSE_MIN)] = round(x / 100, 2)
    return [[_hm(m), out[m]] for m in sorted(out)]


def _twse(url: str):
    import twse_http
    r = twse_http.get(url, timeout=(5, 12))
    if r.status_code != 200:
        raise RuntimeError(f"HTTP {r.status_code}")
    return r.json()


def _fetch_official(ymd: str) -> Dict:
    j_idx = _twse(URL_IDX.format(ymd=ymd))
    if _rows(j_idx, ymd, ["發行量加權股價指數"]) == []:
        return {"bars": [], "orders": [], "pending": True}     # 指數報表說還沒資料：委託成交統計不必再抓（12/08 審查 M1）
    try:
        j_stat = _twse(URL_STAT.format(ymd=ymd))
    except Exception as e:
        logger.warning(f"intraday_kline: 官方委託成交統計讀取失敗 {str(e)[:160]}")
        j_stat = None
    d = parse_official(j_idx, j_stat, ymd)
    if d is None:
        raise RuntimeError("官方報表格式不對或日期不符")
    return d


# ---------------------------------------------------------------- 鉅亨
def parse_cnyes(j, ymd: str) -> Optional[Dict]:
    if not isinstance(j, dict) or j.get("statusCode") not in (200, None):
        return None
    d = j.get("data") or {}
    try:
        T, O, H, L, C = (d[k] for k in ("t", "o", "h", "l", "c"))
        V = d.get("v") or [None] * len(T)
    except (KeyError, TypeError):
        return None
    if not (len(T) == len(O) == len(H) == len(L) == len(C)) or len(V) != len(T):
        return None
    want = f"{ymd[:4]}-{ymd[4:6]}-{ymd[6:8]}"
    by: Dict[int, List] = {}
    late = None
    for i, t in enumerate(T):
        try:
            dt = datetime.fromtimestamp(int(t), TZ)
        except (TypeError, ValueError, OSError, OverflowError):
            continue
        if dt.strftime("%Y-%m-%d") != want:
            continue
        m = dt.hour * 60 + dt.minute
        o, h, l, c = _pos(O[i]), _pos(H[i]), _pos(L[i]), _pos(C[i])
        if not _ok_bar(o, h, l, c):
            continue
        v = _num(V[i])
        v = round(v / 1e8, 2) if v is not None and v >= 0 else None      # 元 → 億元
        if OPEN_MIN <= m <= CLOSE_MIN:
            by[m] = [_hm(m), o, h, l, c, v, None, None]
        elif CLOSE_MIN < m <= CLOSE_MIN + 5 and (late is None or m > late[0]):
            late = (m, [_hm(CLOSE_MIN), c, c, c, c, v, None, None])       # 收盤集合競價那一筆
    if late:
        # 鉅亨 13:30 那根是收盤集合競價期間凍結的值（12/08：39023.82，官方收盤 38976.81），真正的收盤在 13:31～13:35；
        # 有那一筆就用它當 13:30 收盤（與官方 13:30 一根只有收盤一筆相同）
        by[CLOSE_MIN] = late[1]
    else:
        # 12/08 審查 M3：還沒收到 13:31～13:35 那筆時，鉅亨的 13:30 是競價凍結值、不是收盤（差 47 點）→ 不收這根，
        # 寧可少一根，也不把錯的收盤當成「完整」
        by.pop(CLOSE_MIN, None)
    return {"bars": [by[m] for m in sorted(by)]}


def _fetch_cnyes(ymd: str) -> Dict:
    d0 = datetime.strptime(ymd, "%Y%m%d").replace(tzinfo=TZ)
    start, end = int((d0 + timedelta(hours=9)).timestamp()), int((d0 + timedelta(hours=13, minutes=36)).timestamp())
    r = requests.get(URL_CNYES.format(start=start, end=end), headers=_HEADERS, timeout=(4, 10))
    if r.status_code != 200:
        raise RuntimeError(f"HTTP {r.status_code}")
    d = parse_cnyes(r.json(), ymd)
    if d is None:
        raise RuntimeError("鉅亨回應格式不對")
    return d


# ---------------------------------------------------------------- Yahoo
def parse_yahoo(j, ymd: str) -> Optional[Dict]:
    try:
        res = j["chart"]["result"][0]
        ts = res.get("timestamp") or []
        q = res["indicators"]["quote"][0]
        O, H, L, C = q["open"], q["high"], q["low"], q["close"]
    except (KeyError, IndexError, TypeError):
        return None
    want = f"{ymd[:4]}-{ymd[4:6]}-{ymd[6:8]}"
    by = {}
    for i, t in enumerate(ts):
        try:
            dt = datetime.fromtimestamp(int(t), TZ)
            o, h, l, c = _pos(O[i]), _pos(H[i]), _pos(L[i]), _pos(C[i])
        except (TypeError, ValueError, IndexError, OSError, OverflowError):
            continue
        m = dt.hour * 60 + dt.minute
        if dt.strftime("%Y-%m-%d") != want or not (OPEN_MIN <= m <= CLOSE_MIN) or not _ok_bar(o, h, l, c):
            continue
        by[m] = [_hm(m), round(o, 2), round(h, 2), round(l, 2), round(c, 2), None, None, None]
    return {"bars": [by[m] for m in sorted(by)]}


def _fetch_yahoo(ymd: str) -> Dict:
    if time.time() < _yahoo_block["until"]:
        raise RuntimeError(f"Yahoo 暫停使用（{_yahoo_block['why']}）")
    r = requests.get(URL_YAHOO, headers=_HEADERS, timeout=(4, 10))
    if r.status_code in (429, 403):
        _yahoo_block.update(until=time.time() + 600, why=f"HTTP {r.status_code}")
        raise RuntimeError(f"HTTP {r.status_code}（限流，10 分鐘內不再試）")
    if r.status_code != 200:
        raise RuntimeError(f"HTTP {r.status_code}")
    d = parse_yahoo(r.json(), ymd)
    if d is None:
        raise RuntimeError("Yahoo 回應格式不對")
    return d


_FETCH = {"official": _fetch_official, "cnyes": _fetch_cnyes, "yahoo": _fetch_yahoo}


def _safe_err(e: Exception) -> str:
    """回給前端（會員看得到）的錯誤原因：只給固定的中文類別，不回例外原文（主機、網址、連線細節只寫日誌；12/08 審查 M2）。
    本模組自己丟的 RuntimeError 訊息是固定中文或「HTTP 狀態碼」，照用。"""
    if type(e) is RuntimeError and e.args and isinstance(e.args[0], str) and "://" not in e.args[0] \
            and len(e.args[0]) <= 40:
        return e.args[0]
    try:
        import source_health
        return source_health.brief_error(str(e))
    except Exception:
        return "連線錯誤"


# ---------------------------------------------------------------- 快取
def _complete(src: str, d: Dict) -> bool:
    b = d.get("bars") or []
    if not (b and b[-1][0] == _hm(CLOSE_MIN)):
        return False
    if src != "official":
        return True
    o = d.get("orders") or []
    return bool(d.get("stat_ok")) and bool(o) and o[-1][0] == _hm(CLOSE_MIN)   # 12/08 審查 L2：收盤競價的量也要到


def _ttl(src: str, ymd: str, d: Optional[Dict]) -> float:
    if d is None:
        return 60.0
    today = _now().strftime("%Y%m%d") == ymd
    if _complete(src, d):
        return 6 * 3600.0 if src == "official" else 600.0
    if src == "official" and d.get("pending"):
        return 120.0 if today else 600.0              # 官方盤中可能不提供：每 2 分鐘才再試一次
    b = d.get("bars") or []
    if today and b and b[-1][0] == _hm(CLOSE_MIN) and _now().hour * 60 + _now().minute >= CLOSE_MIN + 10:
        return 300.0                                  # 指數已到收盤但統計不完整：收盤 10 分鐘後改 5 分鐘再試（不必每 50 秒）
    return 50.0 if today else 600.0


def _prune(ymd: str):
    """只留最近的 3 個日期（今天、前一交易日、可能的換日），避免快取與鎖每天累積（12/08 審查 L8）。呼叫端持有 _glock。"""
    ks, ls = list(_cache), list(_locks.items())          # 先取快照：別的執行緒可能同時寫入 _cache（第二輪審查 LOW-1）
    days = sorted({k[1] for k in ks} | {k[1] for k, _ in ls} | {ymd}, reverse=True)[:3]
    for k in [k for k in ks if k[1] not in days]:
        _cache.pop(k, None)
    for k in [k for k, lk in ls if k[1] not in days and not lk.locked()]:
        _locks.pop(k, None)


def get_source(src: str, ymd: str, fetch: bool = True) -> Dict:
    """取一個來源某一天的 K 棒（含快取）。回 {"bars": [...], "fetched_at": epoch, "error": ...}。
    別的請求正在抓同一個鍵時不等它：有上一份就回上一份（busy=True），沒有就回「讀取中」。fetch=False 只讀快取。"""
    key = (src, ymd)
    with _glock:
        lk = _locks.get(key)
        if lk is None:
            if len(_locks) > 8:
                _prune(ymd)
            lk = _locks[key] = threading.Lock()
    c = _cache.get(key)
    if c and time.time() - c["at"] < c["ttl"]:
        return c["v"]
    if not fetch or not lk.acquire(blocking=False):
        if c:
            return dict(c["v"], busy=True)
        return {"bars": [], "busy": True, "error": "讀取中，請稍候" if fetch else "這次未讀取（等候逾時）"}
    try:
        c = _cache.get(key)                           # 拿到鎖之後再看一次（剛好有人抓完）
        if c and time.time() - c["at"] < c["ttl"]:
            return c["v"]
        try:
            d = dict(_FETCH[src](ymd))
            d["fetched_at"] = int(time.time())
            v = d
        except Exception as e:
            logger.warning(f"intraday_kline {src} {ymd}: {type(e).__name__} {str(e)[:160]}")
            msg = _safe_err(e)
            v = dict(c["v"], stale_error=msg) if c and c["v"].get("bars") else \
                {"bars": [], "error": msg, "fetched_at": int(time.time())}
            v.pop("busy", None)
            _cache[key] = {"at": time.time(), "ttl": 60.0, "v": v}
            return v
        _cache[key] = {"at": time.time(), "ttl": _ttl(src, ymd, v), "v": v}
        return v
    finally:
        lk.release()


_prev_cmp: Dict[str, Dict] = {}
_prev_lock = threading.Lock()


def prev_compare(prev_ymd: Optional[str], fetch: bool = True) -> Optional[Dict]:
    """前一交易日每分鐘累積成交金額（官方，收盤後已公布；每個日期只抓一次，失敗 10 分鐘後再試）。
    同時只有一個請求去抓（12/08 審查 M1：原本同時 N 個請求就打證交所 N 次），其他請求不等、先回 None。"""
    if not prev_ymd:
        return None
    c = _prev_cmp.get(prev_ymd)
    if c and (c.get("v") is not None or time.time() - c["at"] < 600):
        return c.get("v")
    if not fetch or not _prev_lock.acquire(blocking=False):
        return None
    try:
        c = _prev_cmp.get(prev_ymd)
        if c and (c.get("v") is not None or time.time() - c["at"] < 600):
            return c.get("v")
        v = None
        try:
            rows = cum_value_by_minute(_twse(URL_STAT.format(ymd=prev_ymd)), prev_ymd)
            if rows and rows[-1][0] == _hm(CLOSE_MIN):
                v = {"date": f"{prev_ymd[:4]}-{prev_ymd[4:6]}-{prev_ymd[6:8]}", "cum_value": rows}
        except Exception as e:
            logger.warning(f"intraday_kline prev_compare {prev_ymd}: {type(e).__name__} {str(e)[:160]}")
        _prev_cmp.clear() if len(_prev_cmp) > 5 else None
        _prev_cmp[prev_ymd] = {"at": time.time(), "v": v}
        return v
    finally:
        _prev_lock.release()


# ---------------------------------------------------------------- 驗證與選擇
def cross_check(bars: List[List], ref_bars: Optional[List[List]] = None, mis: Optional[Dict] = None) -> Dict:
    """備援 K 棒與官方 K 棒（同一分鐘收盤）或 MIS 最新一筆比對。
    status：pass／fail／unknown（沒有可比的資料）。差距 > 0.3% 算不一致。"""
    if ref_bars:
        rc = {b[0]: b[4] for b in ref_bars}
        common = [(b[4], rc[b[0]]) for b in bars if b[0] in rc]
        if common:
            bad = sum(1 for a, r in common if abs(a / r - 1) > 0.003)
            return {"status": "fail" if bad > max(2, len(common) * 0.05) else "pass",
                    "against": "official", "n": len(common), "bad": bad}
    if mis and mis.get("price") and mis.get("time") and bars:
        mt = str(mis["time"])[:5]
        hit = next((b for b in reversed(bars) if b[0] == mt), None)
        if hit:
            dev = abs(hit[4] / float(mis["price"]) - 1)
            lim = 0.0005 if mt == _hm(CLOSE_MIN) else 0.003     # 收盤價是確定值：13:30 那根要幾乎一致（12/08 審查 M3）
            return {"status": "fail" if dev > lim else "pass", "against": "mis", "n": 1, "bad": int(dev > lim),
                    "mis_time": str(mis["time"])}
    return {"status": "unknown", "n": 0}


def _fresh(bars: List[List], ymd: str, now: datetime) -> bool:
    """盤中：最後一根落後現在不超過 3 分鐘；已收盤（或不是今天）：要有 13:30 那根。"""
    if not bars:
        return False
    m_last = int(bars[-1][0][:2]) * 60 + int(bars[-1][0][3:])
    if now.strftime("%Y%m%d") == ymd:
        hm = now.hour * 60 + now.minute
        if hm < CLOSE_MIN + 2:
            return hm - m_last <= 3
    return m_last == CLOSE_MIN


def build(ymd: str, source: str = "auto", mis: Optional[Dict] = None, prev_ymd: Optional[str] = None,
          now: Optional[datetime] = None) -> Dict:
    """組合 API 回應。source=auto 時依序：官方（夠新）→ 鉅亨 → Yahoo（都要夠新、且比對未不一致），
    都不夠新時選最新的一份並標 stale。指定來源時照指定的給（比對結果照實標出）。"""
    now = now or _now()
    t_end = time.monotonic() + BUILD_BUDGET
    got: Dict[str, Dict] = {"official": get_source("official", ymd)}
    off = got["official"]
    status: Dict[str, Dict] = {}

    def _stat(s: str) -> Dict:
        d = got[s]
        b = d.get("bars") or []
        chk = {"status": "pass", "against": "self"} if s == "official" else cross_check(b, off.get("bars"), mis)
        return {"n": len(b), "last": b[-1][0] if b else None, "fresh": _fresh(b, ymd, now), "check": chk,
                "error": d.get("error") or d.get("stale_error"), "pending": bool(d.get("pending")),
                "busy": bool(d.get("busy")), "fetched_at": d.get("fetched_at")}

    status["official"] = _stat("official")
    if source in SOURCES:
        if source not in got:
            got[source] = get_source(source, ymd, fetch=time.monotonic() < t_end)
            status[source] = _stat(source)
        pick = source
    else:
        # 依序試：前一個夠新、比對沒有不一致就停（不必要的備援不去抓）
        pick = "official" if status["official"]["fresh"] else None
        for s in SOURCES[1:]:
            if pick:
                break
            got[s] = get_source(s, ymd, fetch=time.monotonic() < t_end)   # 超過總時限：只看快取，不再去抓
            status[s] = _stat(s)
            if status[s]["fresh"] and status[s]["check"]["status"] != "fail":
                pick = s
        if pick is None:
            cand = [s for s in status if status[s]["n"] and status[s]["check"]["status"] != "fail"]
            pick = max(cand, key=lambda s: (status[s]["last"] or "", -SOURCES.index(s))) if cand else "official"
    d = got.get(pick) or {}
    return {"ok": True, "date": f"{ymd[:4]}-{ymd[4:6]}-{ymd[6:8]}", "source": pick, "requested": source,
            "label": LABEL[pick], "note": NOTE[pick], "bars": d.get("bars") or [],
            "orders": d.get("orders") if pick == "official" else None,
            "fresh": status.get(pick, {}).get("fresh", False), "check": status.get(pick, {}).get("check"),
            "sources": status, "compare": prev_compare(prev_ymd, fetch=time.monotonic() < t_end),
            "fields": ["時間", "開", "高", "低", "收", "成交金額（億元）", "成交量（張）", "成交筆數"],
            "order_fields": ["時間", "累積委買筆數", "累積委買張數", "累積委賣筆數", "累積委賣張數",
                             "累積成交筆數", "累積成交張數", "累積成交金額（億元）"]}
