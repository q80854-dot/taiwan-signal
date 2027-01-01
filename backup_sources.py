"""主要來源抓不到時才問的備援來源（2026-12-30 站主核准）。平常不連線。

- 期交所「契約調整」：除權息。只涵蓋有股票期貨的標的，只能用來多擋，不能證明「沒有除權息」。
- 行政院人事行政總處「政府行政機關辦公日曆表」：平日放假日。只用來多加休市日，不刪。
- 公開資訊觀測站開放資料檔：上市、上櫃公司每日重大訊息，和證交所、櫃買中心 OpenAPI 同一張表、不同主機。

三者都是政府資料開放授權。各來源成功後 RETRY_OK 內沿用、失敗後 RETRY_FAIL 內不再問；被拒絕或回驗證頁停 6 小時。
"""
import csv
import io
import logging
import threading
import time
from datetime import date
from typing import Callable, Dict, List, Optional, Set, Tuple
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; TaiwanSignal/1.0)"}
TAIFEX_ADJ = "https://openapi.taifex.com.tw/v1/ContractAdj"
CALENDAR_META = "https://data.gov.tw/api/v2/rest/dataset/14718"
MOPS_NEWS = "https://mopsfin.twse.com.tw/opendata/t187ap04_L.csv"
MOPS_NEWS_OTC = "https://mopsfin.twse.com.tw/opendata/t187ap04_O.csv"
RETRY_OK = {"exdiv": 3600, "calendar": 24 * 3600, "news": 900, "news_otc": 900}
RETRY_FAIL, RETRY_REFUSED = 1800, 6 * 3600
_locks = {k: threading.Lock() for k in RETRY_OK}      # 各來源分開鎖：一個慢，不拖住另外兩個
_mem: Dict[str, Tuple[float, object]] = {}          # 名稱 → (到期, 資料；失敗是 None)
_stop: Dict[str, float] = {}                         # 主機 → 停到何時：被拒絕後，同一台主機的其他檔案也不問


class Refused(Exception):
    """被拒絕或回驗證頁：停手，不重試。"""


def _get(url: str, total: float = 12.0) -> bytes:
    host = urlsplit(url).netloc
    if time.time() < _stop.get(host, 0):
        raise Refused(f"{host} 先前拒絕，停止期間不問")
    try:
        return _read(url, total)
    except Refused:
        _stop[host] = time.time() + RETRY_REFUSED
        raise


def _read(url: str, total: float) -> bytes:
    from engine import client
    r = client.get(url, headers=HEADERS, timeout=(6, 10), total=total)
    if r.status_code in (403, 429) or (getattr(r, "headers", None) or {}).get("cf-mitigated") == "challenge":
        raise Refused(f"HTTP {r.status_code}")
    if r.status_code != 200:
        raise ValueError(f"HTTP {r.status_code}")
    b = r.content
    if b[:400].lstrip(b"\xef\xbb\xbf \r\n\t").lower().startswith((b"<html", b"<!doctype", b"<head")):
        raise Refused("回應是網頁，不是資料檔")
    return b


def _ask(key: str, fn: Callable, part: str = ""):
    """part：同一來源裡分開留的部分（辦公日曆的年度）；換年時不可拿前一年的結果當成「沒有」。"""
    k = f"{key}:{part}" if part else key
    with _locks[key]:                                # 同一時間只問一次；後到的等前一個的結果
        hit = _mem.get(k)
        if hit and time.time() < hit[0]:
            return hit[1]
        try:
            v, keep = fn(), RETRY_OK[key]
            logger.info(f"備援來源 {key}：取得 {len(v)} 筆")
        except Refused as e:
            v, keep = None, RETRY_REFUSED
            logger.warning(f"備援來源 {key} 拒絕：{e}，6 小時內不再問")
        except Exception as e:
            v, keep = None, RETRY_FAIL
            logger.warning(f"備援來源 {key} 失敗：{type(e).__name__} {str(e)[:100]}")
        _mem[k] = (time.time() + keep, v)
        return v


def parse_taifex_adj(rows) -> List[Dict]:
    """只收除息、除權（含減資並除息）；現金增資、單純減資不算。日期或代號不合格式的不收。"""
    out = []
    for r in rows:
        act, day, code = (str(r.get(k) or "").strip() for k in ("CorporateAction", "AdjustmentDate", "StockId"))
        if not ("除息" in act or "除權" in act) or len(day) != 8 or not day.isdigit() or not code:
            continue
        try:
            iso = date(int(day[:4]), int(day[4:6]), int(day[6:])).isoformat()
        except ValueError:
            continue
        cash = str(r.get("CashDividend(CapitalRepayment)NTD/share") or "").strip()
        out.append({"date": iso, "code": code, "name": str(r.get("StockName") or "").strip(), "type": act,
                    "cash": cash if act in ("除息", "除權息") else "", "market": "期交所公告"})
    return out


def taifex_ex_dividend() -> Optional[List[Dict]]:
    """期交所公告的股票期貨契約調整裡的除權息；抓不到回 None。"""
    def fn():
        import json
        rows = json.loads(_get(TAIFEX_ADJ))
        if not isinstance(rows, list) or not rows or not all(isinstance(x, dict) for x in rows):
            raise ValueError("不是資料陣列")
        return parse_taifex_adj(rows)
    return _ask("exdiv", fn)


def parse_office_calendar(body: bytes, year: int) -> Set[str]:
    """辦公日曆 CSV → 平日放假日。整年天數不對、或放假天數不合理就不採用。"""
    rows = list(csv.reader(io.StringIO(body.decode("utf-8-sig"))))[1:]
    days = {}
    for r in rows:
        if len(r) >= 3 and len(r[0]) == 8 and r[0].isdigit() and r[2].strip() in ("0", "2"):
            days[date(int(r[0][:4]), int(r[0][4:6]), int(r[0][6:]))] = r[2].strip() == "2"
    if len(days) != (date(year + 1, 1, 1) - date(year, 1, 1)).days or any(d.year != year for d in days):
        raise ValueError(f"{year} 年日曆天數不對（{len(days)}）")
    off = {d.isoformat() for d, h in days.items() if h and d.weekday() < 5}
    if not 8 <= len(off) <= 30:
        raise ValueError(f"{year} 年平日放假 {len(off)} 天，不合理")
    return off


def office_holidays(year: int) -> Optional[Set[str]]:
    """人事行政總處辦公日曆的平日放假日（該年度）；抓不到回 None。"""
    def fn():
        import json
        d = json.loads(_get(CALENDAR_META, 8))
        res = (d.get("result") or d).get("distribution") or []
        name = f"{year - 1911}年中華民國政府行政機關辦公日曆表"
        # 修正版檔名會加註（更新、修正），取同一年度最後登記的；Google 行事曆專用版是另一種格式
        urls = [x.get("resourceDownloadUrl") for x in res if str(x.get("resourceDescription") or "").startswith(name)
                and "Google" not in str(x.get("resourceDescription"))]
        if not urls or not str(urls[-1]).startswith("https://www.dgpa.gov.tw/"):
            raise ValueError(f"目錄沒有 {year} 年的日曆檔")
        return {"year": year, "days": parse_office_calendar(_get(urls[-1], 8), year)}
    v = _ask("calendar", fn, str(year))
    return v["days"] if v else None


def news_rows(raw: bytes) -> List[Dict]:
    """重大訊息 CSV → 逐列字典。官方同一張表的「主旨 」帶尾端空格，欄名一律去空白。"""
    rows = [{str(k or "").strip(): v for k, v in r.items()} for r in csv.DictReader(io.StringIO(raw.decode("utf-8-sig")))]
    if not rows or not all(k in rows[0] for k in ("發言日期", "公司代號", "主旨")):
        raise ValueError(f"欄位對不上或沒有資料：{list(rows[0])[:9] if rows else '空檔'}")
    return rows


def listed_news() -> Optional[List[Dict]]:
    """上市公司每日重大訊息（公開資訊觀測站開放資料檔），欄位名稱同證交所 OpenAPI；抓不到回 None。"""
    return _ask("news", lambda: news_rows(_get(MOPS_NEWS, 20)))


def otc_news() -> Optional[List[Dict]]:
    """上櫃公司每日重大訊息（同上，資料集 18418）；抓不到回 None。"""
    return _ask("news_otc", lambda: news_rows(_get(MOPS_NEWS_OTC, 20)))


def _reset_for_tests() -> None:
    _mem.clear()
    _stop.clear()
