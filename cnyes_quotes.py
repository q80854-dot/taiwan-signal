"""鉅亨網（cnyes）批次報價：盤中全市場快照的第一備援（2026-12-08 站主核准「照原計畫給會員」）。

依據（12/08 實測，上市 1,343 檔對官方 MI_INDEX 收盤）：成交價、開高低、成交量、昨收 100% 一致；
全市場一輪約 18 秒（每批 60 檔、約 0.5 秒）。Yahoo 同日為成交價 100%、開盤 98%、量有單位差（債券 ETF ×10），
所以鉅亨排第一、Yahoo 排第二。

用法：與 MIS 同時（平行）抓，MIS 沒回或回的不是今天的代號才用鉅亨補；補進快照前還要過
realtime 的審查關卡（成交時段、昨收對官方、與 MIS 同時間成交價核對、收盤是否已處理）。
本模組只做「一列資料自己的合理性檢查」（第一關）：
- 成交時間（欄位 200007，epoch 秒）換成台北時間；日期不是今天的照實填，由呼叫端判斷。
- 成交價、開高低必須落在自己給的漲跌停區間內，且 最低 ≤ 成交價 ≤ 最高；互相矛盾的列整列不收。
- 昨收必須是唯一能推出兩邊漲跌停價的合法價位（與 Yahoo 同一套規則），否則昨收記 None、漲跌留空（除權息等）。
- 今天沒有成交量的列不收（避免把參考價當成交價）。
欄位對照（12/08 實測）：6 成交價、21 昨收、19 開、12 高、13 低、75/76 漲跌停、200007 時間、200013 量（張）、
200009 名稱、200010 代號、200061 類別（ETF／COMMON）。指數：TWS:TSE01:INDEX（加權）、TWS:OTC01:INDEX（櫃買）。
環境變數 CNYES_FALLBACK=0 可關閉。
"""
import logging
import math
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

import requests

from crawler import speed as _speed

logger = logging.getLogger(__name__)

URL = "https://ws.api.cnyes.com/ws/api/v1/quote/quotes/"
_BATCH = 60                 # 每次幾檔（12/08 實測 60 檔約 0.5 秒）
_WORKERS = 2                # 同時幾條連線（不密集打對方）
_HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; TaiwanSignal/1.0)",
            "Accept": "application/json"}
_TIMEOUT = (3, 8)
_FAIL_STOP = 3              # 一輪連續幾批失敗就停（可能被擋）
_BLOCK_SEC = 300            # 明確被拒（429／403）後跨輪冷卻
_TZ8 = timezone(timedelta(hours=8))
_BOND_ETF = re.compile(r"00\d{3,4}B")
SOURCE = "鉅亨網（備援）"

_lock = threading.Lock()
_block = {"until": 0.0, "why": None}
_stats: Dict = {"rounds": 0, "last_ok_at": None, "last_n": 0, "last_req": 0, "last_bad": 0,
                "last_error": None, "last_secs": None, "last_mode": None}


def enabled() -> bool:
    return os.getenv("CNYES_FALLBACK", "1").strip().lower() not in ("0", "false", "off", "no", "")


def _num(v) -> Optional[float]:
    if isinstance(v, bool) or v is None:
        return None
    try:
        f = float(str(v).replace(",", ""))
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) and f > 0 else None


def _when(v):
    """欄位 200007（epoch 秒）→ (日期, 時間)；不合理就 (None, None)。"""
    try:
        t = int(v)
        if isinstance(v, bool) or t <= 0:
            return None, None
        dt = datetime.fromtimestamp(t, _TZ8)
        return dt.strftime("%Y-%m-%d"), dt.strftime("%H:%M:%S")
    except (TypeError, ValueError, OverflowError, OSError):
        return None, None


def parse_row(x: Dict, today: str) -> Optional[Dict]:
    """鉅亨一筆個股報價 → 與 realtime.parse_mis_row 相同欄位。欄位互相矛盾的列回 None。"""
    if not isinstance(x, dict):
        return None
    sym = str(x.get("0") or "")
    m = re.fullmatch(r"TWS:([0-9A-Z]{4,6}):STOCK", sym)
    if not m or str(x.get("200010") or "") != m.group(1):
        return None                                   # 回傳代號與要求的代號對不上，不收
    code = m.group(1)
    date, tm = _when(x.get("200007"))
    price, prev = _num(x.get("6")), _num(x.get("21"))
    op, hi, lo = _num(x.get("19")), _num(x.get("12")), _num(x.get("13"))
    lu, ld = _num(x.get("75")), _num(x.get("76"))
    vol = _num(x.get("200013"))
    etf = str(x.get("200061") or "").upper() == "ETF" or code.startswith("00")
    eps = 1e-6
    for v in (price, op, hi, lo):
        if v is None:
            continue
        if (lu and v > lu + eps) or (ld and v < ld - eps):
            return None                               # 價格超出自己給的漲跌停（單邊已知也檢查；Codex 12/08 第 7 輪）
    if hi and lo and hi + eps < lo:
        return None
    if price and hi and lo and not (lo - eps <= price <= hi + eps):
        return None
    prev_raw = prev                                   # 來源原始昨收：審查關卡拿它逐檔核對官方昨收（不因下面留空而跳過核對）
    ref_mismatch = False
    if lu or ld:
        from yahoo_quotes import prev_matches_limits
        if not prev_matches_limits(prev, lu, ld, etf):
            ref_mismatch = True                       # 今日漲跌停不是由這個昨收推得：今日參考價≠昨收（除權息、減資），審查關卡不收
            prev = None                               # 昨收推不出漲跌停價（除權息、減資）：不算漲跌，照實留空
    else:
        prev = None                                   # 沒有漲跌停欄位：無從確認昨收是否為今日參考價（除權息日會算錯漲跌），留空（Claude 審查第 9 輪）
        ref_mismatch = True                           # 也無從確認今天參考價＝昨收：審查關卡不收（Codex 12/08 第 10 輪：除息日舊價會混進來）
    q = {"code": code, "name": x.get("200009"), "market": None,
         "price": price, "prev_close": prev, "prev_raw": prev_raw, "open": op, "high": hi, "low": lo,
         # 債券 ETF（00xxxB）的量單位未驗證（Yahoo 實測有 ×10 差）：張數照實留空，不拿去排行（Claude 審查第 10 輪）
         "volume_lots": (None if _BOND_ETF.fullmatch(code) else int(vol)) if vol is not None else None,
         "limit_up": lu, "limit_down": ld, "no_price_limit": not lu and not ld,
         "time": tm, "date": date, "source": SOURCE, "backup_src": "cnyes", "ref_mismatch": ref_mismatch,
         "vol_zero": False}
    if price and prev:
        q["change"] = round(price - prev, 2)
        q["change_pct"] = round((price / prev - 1) * 100, 2)
    else:
        q["change"] = q["change_pct"] = None
    return q


def usable(q: Optional[Dict], today: str) -> bool:
    """今天、有成交價、今天有成交量的列才可補快照。"""
    return bool(q and q.get("date") == today and q.get("price") and (q.get("volume_lots") or 0) > 0)


def _blocked() -> bool:
    return time.time() < _block["until"]


def _read_capped(r, end: float):
    """讀本文也受總期限限制（慢速一點一點送資料時 read timeout 擋不住總耗時；Claude 審查第 9 輪）。"""
    if not hasattr(r, "iter_content"):
        return r                                      # 測試用的假回應
    buf = bytearray()
    try:
        for ch in r.iter_content(8192):
            buf += ch
            if time.time() > end:
                raise RuntimeError("讀取超過期限")
            if len(buf) > 4_000_000:
                raise RuntimeError("回應過大")
    except Exception:
        r.close()
        raise
    r._content = bytes(buf)
    r._content_consumed = True
    return r


def _get(sess, syms: List[str], end: Optional[float] = None):
    if end is not None:
        left = end - time.time()
        if left <= 0.5:
            raise RuntimeError("期限已到")
        r = sess.get(URL + ",".join(syms), timeout=(min(_TIMEOUT[0], left), min(_TIMEOUT[1], left)), stream=True)
        if r.status_code == 200:
            r = _read_capped(r, end)
        elif hasattr(r, "close"):
            r.close()
    else:
        r = sess.get(URL + ",".join(syms), timeout=_TIMEOUT)
    if r.status_code in (403, 429):
        ra = r.headers.get("Retry-After")
        try:
            sec = max(_BLOCK_SEC, min(int(ra), 3600)) if ra else _BLOCK_SEC
        except ValueError:
            sec = _BLOCK_SEC
        _block.update(until=time.time() + sec, why=f"HTTP {r.status_code}")
        raise RuntimeError(f"HTTP {r.status_code}")
    if r.status_code != 200:
        raise RuntimeError(f"HTTP {r.status_code}")
    if "json" not in (r.headers.get("content-type") or "").lower():
        _block.update(until=time.time() + _BLOCK_SEC, why="回應不是 JSON（可能是驗證頁）")
        raise RuntimeError("回應不是 JSON")
    j = r.json()
    if not isinstance(j, dict) or j.get("statusCode") not in (200, "200"):
        raise RuntimeError(f"statusCode {j.get('statusCode') if isinstance(j, dict) else '?'}")
    data = j.get("data")
    if not isinstance(data, list):
        raise RuntimeError(f"data 格式異常：{type(data).__name__}")      # 不當成空批成功（Codex 12/08 第 7 輪）
    return data


# 2026-12-29 觀察用（只記日誌）：最近一輪全市場裡，來源有回、但今天還沒有成交的代號。
# 用來確認能不能把「今天還沒成交」和「沒抓到」分開；確認前不影響涵蓋率與畫面。
last_idle: Dict = {"at": 0.0, "codes": set()}


def fetch(want, today: str, deadline: float, record_stats: bool = True) -> Dict[str, Dict]:
    """抓 want（代號清單或 {代號: 市場}）今天的報價。回傳 {code: quote}，只含 usable 的列；市場欄填呼叫端給的市場。
    deadline：絕對時間（time.time()），到期就不再送新請求、回傳已拿到的部分。
    record_stats=False：不寫站主看的統計（2026-12-09 重點清單熱報價用；統計維持全市場快照那一輪）。被封鎖的冷卻照常共用。"""
    _st = _stats if record_stats else {"rounds": 0}
    mkt = dict(want) if isinstance(want, dict) else {}
    codes = sorted({str(c) for c in want if c and re.fullmatch(r"[0-9A-Z]{4,6}", str(c))})
    out: Dict[str, Dict] = {}
    if not codes or not enabled():
        return out
    if _blocked():
        _st.update(last_mode="blocked", last_error=f"冷卻中：{_block['why']}")
        return out
    t0 = time.time()
    parts = [codes[i:i + _BATCH] for i in range(0, len(codes), _BATCH)]
    st = {"fail": 0, "bad": 0, "stop": False, "rows": 0}
    idle: set = set()
    sess = requests.Session()
    sess.headers.update(_HEADERS)

    def one(part):
        if st["stop"] or time.time() > deadline - 3 or _blocked():
            return {}
        t1 = time.time()
        try:
            rows = _get(sess, [f"TWS:{c}:STOCK" for c in part], end=deadline - 1)
            _speed.note(URL, True, (time.time() - t1) * 1000.0)            # 每個請求的耗時（12/26）
            with _lock:
                st["fail"] = 0
                st["rows"] += len(rows)
        except Exception as e:
            _speed.note(URL, False, (time.time() - t1) * 1000.0, e)
            with _lock:
                st["fail"] += 1
                _st["last_error"] = str(e)[:160]
                if st["fail"] >= _FAIL_STOP or _blocked():
                    st["stop"] = True
            return {}
        got, want_set = {}, set(part)
        for x in rows:
            q = parse_row(x, today)
            if q is None:
                with _lock:
                    st["bad"] += 1
                continue
            if q["code"] in want_set and q.get("price") and (q.get("date") or "") < today:
                with _lock:
                    idle.add(q["code"])               # 來源有這一檔，但最近一筆成交還在前幾天
            if q["code"] in want_set and usable(q, today):
                q["market"] = mkt.get(q["code"])
                got[q["code"]] = q
        return got

    try:
        with ThreadPoolExecutor(max_workers=_WORKERS, thread_name_prefix="cnyes") as ex:
            for res in ex.map(one, parts):
                out.update(res)
    finally:
        sess.close()
    if record_stats:
        last_idle.update(at=time.time(), codes=idle)
    _st["rounds"] += 1
    _st.update(last_n=len(out), last_req=len(codes), last_bad=st["bad"], last_secs=round(time.time() - t0, 1),
                  # 開盤前後每檔都還停在前一日成交是正常的，不算壞（12/29：否則開盤第一輪會退回全市場都向 MIS 要）
                  # 有回列卻一列都不能用（例如 data=[{}]）：不記成正常（Codex 12/08 第 8 輪）
                  last_mode="stopped" if st["stop"] else ("bad" if st["rows"] and not out and not idle else "ok"))
    if out:
        _st["last_ok_at"] = time.time()
    if st["bad"]:
        logger.warning(f"鉅亨：{st['bad']} 列欄位互相矛盾（價格超出漲跌停或高低價），不採用")
    return out


_IDX = {"TAIEX": ("TWS:TSE01:INDEX", "加權指數"), "OTC": ("TWS:OTC01:INDEX", "櫃買指數")}


def fetch_indices(today: str, deadline: Optional[float] = None) -> Dict[str, Dict]:
    """加權、櫃買指數（只收今天的值）。給 MIS 指數抓不到時用；格式同 realtime.fetch_indices。"""
    if not enabled() or _blocked() or (deadline and time.time() > deadline - 3):
        return {}
    _s0 = _sec_now()
    try:
        with requests.Session() as sess:
            sess.headers.update(_HEADERS)
            rows = _get(sess, [v[0] for v in _IDX.values()], end=(deadline - 1) if deadline else None)   # 讀取受期限限制（Claude 審查第 10 輪）
    except Exception as e:
        _stats["last_error"] = f"指數：{str(e)[:120]}"
        return {}
    _s1 = _sec_now()
    # 請求起訖與收盤集合競價（13:24:30～13:30:30）有重疊：回應可能是試撮值配上競價前的時間，整份不收
    # （Codex 12/08 第 14 輪：只看完成時的分鐘會漏掉 13:24:35 送出、13:24:45 完成的請求）
    if _s0 <= 13 * 3600 + 30 * 60 + 30 and _s1 >= 13 * 3600 + 24 * 60 + 30 and _s0 <= _s1:
        return {}
    out = {}
    for key, (sym, nm) in _IDX.items():
        x = next((r for r in rows if isinstance(r, dict) and r.get("0") == sym), None)
        if not x:
            continue
        date, tm = _when(x.get("200007"))
        price, prev, hi, lo = _num(x.get("6")), _num(x.get("21")), _num(x.get("12")), _num(x.get("13"))
        if date != today or not price or not prev or not tm or not ("09:00:00" <= tm <= "14:30:00"):
            continue                                  # 開盤前（09:00 前）的值不是今天盤中算出的指數
        if _hm_now() >= 13 * 60 + 30 and tm < "13:30:00":
            continue                                  # 13:30 後還停在收盤前的值：來源尚未處理收盤，不收（Codex 12/08 第 7 輪）
        if 13 * 60 + 25 <= _hm_now() < 13 * 60 + 30:
            continue                                  # 收盤集合競價期間抓到的值：可能是試撮值配上舊時間，不收（Codex 12/08 第 10 輪）
        if "13:24:30" < tm < "13:30:00":
            continue                                  # 收盤集合競價期間的值：不是成交算出的指數，不收（Codex 12/08 第 9 輪）
        if hi and lo and not (lo - 1e-6 <= price <= hi + 1e-6):
            continue
        out[key] = {"name": nm, "price": price, "prev_close": prev,
                    "change": round(price - prev, 2), "change_pct": round((price / prev - 1) * 100, 2),
                    "high": hi, "low": lo, "time": tm, "date": date, "source": SOURCE}
    return out


def _sec_now() -> int:
    n = datetime.now(_TZ8)
    return n.hour * 3600 + n.minute * 60 + n.second


def _hm_now() -> int:
    n = datetime.now(_TZ8)
    return n.hour * 60 + n.minute


def status() -> Dict:
    return {**_stats, "blocked_until": _block["until"] if _blocked() else None, "blocked_why": _block["why"] if _blocked() else None,
            "enabled": enabled()}
