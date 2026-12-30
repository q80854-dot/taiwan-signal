"""台股資料的第二個官方入口（2026-12-30）：主來源這次失敗、回空或格式不符時才問，平常不連線。

- 期交所開放資料檔（www.taifex.com.tw/data_gov）：和 OpenAPI 同一批數字、另一台主機。資料集 11596、11600、11322、11337。
- 集保結算所 OpenAPI 1-5：和 opendata 同一份（12/30 實測 70,788 列逐列相同）。資料集 11452。
- 公開資訊觀測站開放資料檔（mopsfin）：股東會 33460、163872；公司基本資料 18419、25036；董監持股 22811、22812。
  沙箱連不到這台主機，欄名是依同一張表的 OpenAPI 推定：對不上就當失敗，並把實際欄名寫進 log。

都是政府資料開放授權，只供顯示。失敗 30 分鐘內不再問；被拒絕或回驗證頁，整台主機停 6 小時，不換路徑試。
"""
import copy
import csv
import io
import json
import logging
import re
import threading
import time
from datetime import date, datetime, timedelta, timezone
from typing import Callable, Dict, Iterator, List, Optional
from urllib.parse import urlsplit

import backup_sources as bs

logger = logging.getLogger(__name__)
TAIFEX_FILE = "https://www.taifex.com.tw/data_gov/taifex_open_data.asp?data_name="
TAIFEX_NAMES = {"futures": "MarketDataOfMajorInstitutionalTradersDetailsOfFuturesContractsBytheDate",
                "options": "MarketDataOfMajorInstitutionalTradersDetailsOfCallsAndPutsBytheDate",
                "pcr": "PutCallRatio", "large": "OpenInterestOfLargeTradersFutures"}
TDCC_API = "https://openapi.tdcc.com.tw/v1/opendata/1-5"
MOPS_FILE = "https://mopsfin.twse.com.tw/opendata/"
MOPS_NAME = "公開資訊觀測站開放資料檔"
# 每張表一定要有的欄位（缺一個就不採用；結尾是 * 的只比對開頭）
MOPS_NEED = {"t187ap41": ("公司代號", "公司名稱", "開會日期", "股東常*"),
             "t187ap03": ("公司代號", "公司簡稱", "產業別", "已發行普通股數*"),
             "t187ap11": ("公司代號", "職稱", "姓名", "目前持股", "設質股數", "資料年月")}
MOPS_OLD_DAYS = 10                    # 出表日期比今天早超過這麼多天：檔案沒在更新，不採用
_OK = {**{"tx_" + k: 900 for k in TAIFEX_NAMES}, "tdcc": 3600, **{f"{t}_{m}": 3600 for t in MOPS_NEED for m in "LO"}}
bs.RETRY_OK.update(_OK)
bs._locks.update({k: threading.Lock() for k in _OK})


def _stopped(url: str) -> bool:
    host = urlsplit(url).netloc
    return time.time() < max(bs._mem.get("host:" + host, (0,))[0], getattr(bs, "_stop", {}).get(host, 0))


def _ask(key: str, url: str, total: float, parse: Callable, note: Optional[Callable] = None):
    """抓一個檔並解析；主機停手中、失敗、內容不對都回 None。note(開始時間, 結果, 錯誤) 只在真的連線後呼叫。"""
    if _stopped(url):
        return None

    def fn():
        t0 = time.time()
        try:
            v = parse(bs._get(url, total))
        except Exception as e:
            if isinstance(e, bs.Refused):
                bs._mem["host:" + urlsplit(url).netloc] = (time.time() + bs.RETRY_REFUSED, None)
            if note:
                note(t0, None, e)
            raise
        if note:
            note(t0, v, None)
        return v
    return bs._ask(key, fn)


# ── 期交所 ──
def taifex_file(key: str, parse: Callable[[str], Dict]) -> Optional[Dict]:
    """期交所開放資料檔 → parse(CSV 文字)。和網站 CSV 同一台主機，共用安全驗證冷卻：冷卻中不問，被擋就一起停。"""
    import taifex
    taifex._web_block_load()
    if time.time() < taifex._web_block["until"]:
        return None

    def note(t0, got, err):
        if isinstance(err, bs.Refused):
            taifex.block_cooldown.hit(taifex._web_block, taifex._WEB_BLOCK_META)
            err = taifex.Blocked(f"期交所開放資料檔拒絕（{err}），不嘗試繞過")
        taifex._crawl(key, "taifex_opendata", t0, got, err)
    return copy.deepcopy(_ask("tx_" + key, TAIFEX_FILE + TAIFEX_NAMES[key], 15, lambda b: parse(b.decode("utf-8-sig")), note))


# ── 集保 ──
def json_rows(b: bytes) -> Iterator[Dict]:
    """[{…},{…}] 逐列解析：整份約 10 MB、七萬列，不一次全部轉成物件（12/30 實測尖峰 +15 MB，整份轉要 +58 MB）。欄名去掉 BOM 與空白。"""
    if not (b[:16].lstrip(b"\xef\xbb\xbf \r\n\t")[:1] == b"[" and b[-16:].rstrip()[-1:] == b"]"):
        raise ValueError("不是完整的資料陣列")
    if len(re.findall(rb"\{[^{}]*\}", b)) != b.count(b"{"):          # 有列抓不出來（壞掉或內容帶大括號）：整份不用，不給少掉幾列的加總
        raise ValueError("有資料列讀不出來")
    for m in re.finditer(rb"\{[^{}]*\}", b):
        yield {k.strip("\ufeff \t"): v for k, v in json.loads(m.group()).items()}


def tdcc_dispersion() -> Optional[Dict]:
    """集保股權分散（最新一週）{date, map, source}；抓不到回 None。只留整理後的結果，原始內容用完就放掉。"""
    import company_info

    def parse(b):
        return dict(company_info.sum_dispersion(json_rows(b)), source="集保結算所 OpenAPI")
    return _ask("tdcc", TDCC_API, 60, parse)


# ── 公開資訊觀測站 ──
def _iso(v: str) -> Optional[date]:
    s = re.sub(r"\D", "", v or "")
    try:
        return date(int(s[:-4]) + (1911 if len(s) == 7 else 0), int(s[-4:-2]), int(s[-2:])) if len(s) in (7, 8) else None
    except ValueError:
        return None


def _plain(v: str) -> str:
    """115/6/3 → 1150603、115/11 → 11511；其他寫法原樣。"""
    p = re.split(r"[/-]", v)
    return p[0].zfill(3) + "".join(x.zfill(2) for x in p[1:]) if 2 <= len(p) <= 3 and all(x.isdigit() for x in p) else v


def parse_mops(b: bytes, table: str) -> List[Dict]:
    """CSV → 逐列字典。欄名與內容去空白；日期、年月去掉斜線，寫法和 OpenAPI 一致。"""
    rows = [r for r in csv.reader(io.StringIO(b.decode("utf-8-sig"))) if any(r)]
    head = [h.strip("\ufeff \t").replace("（", "(").replace("）", ")") for h in rows[0]] if rows else []
    miss = [n for n in MOPS_NEED[table] if not any(h.startswith(n[:-1]) if n[-1] == "*" else h == n for h in head)]
    if miss:
        logger.warning(f"公開資訊觀測站開放資料 {table} 欄位對不上，缺 {miss}；實際欄名：{[h[:20] for h in head[:40]]}")
        raise ValueError(f"{table} 缺欄位 {miss}")
    day = [h.endswith(("日期", "年月")) for h in head]
    out = [{h: _plain(v.strip()) if d else v.strip() for h, v, d in zip(head, r, day)} for r in rows[1:] if len(r) == len(head)]
    if not out or len(out) < 0.95 * (len(rows) - 1):             # 欄數不符的列會錯位，不採用；太多就整份不用
        raise ValueError(f"{table} 沒有資料列，或欄數不符的列太多")
    made = _iso(out[0].get("出表日期") or "")
    if not made or made < datetime.now(timezone(timedelta(hours=8))).date() - timedelta(days=MOPS_OLD_DAYS):
        raise ValueError(f"{table} 出表日期{f"停在 {made}" if made else "缺漏或讀不懂"}")
    return out


def mops_table(table: str, market: str, keep: bool = False) -> Optional[List[Dict]]:
    """market：TSE／OTC。keep=False 時內容交出去就不留在記憶體（呼叫端自己有快取）。"""
    key = f"{table}_{'L' if market == 'TSE' else 'O'}"
    v = _ask(key, f"{MOPS_FILE}{key}.csv", 30, lambda b: parse_mops(b, table))
    if v and not keep:
        bs._mem.pop(key, None)
    return v
