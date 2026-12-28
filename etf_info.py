"""etf_info.py — ETF 專區的基本資料（2026-12-27）。

來源：證交所 OpenAPI「基金基本資料彙總表」t187ap47_L（只有上市 ETF；政府資料開放授權）。上櫃 ETF 沒有對應的官方彙總表，
只有代號能看出的分類（證交所／櫃買編碼原則：第 6 碼 B 債券、L 槓桿、R 反向、U 期貨、A 主動式、D 主動式債券），其餘歸在「其他」。
抓不到時沿用資料庫最後一份並附出表日期，沒有就回空的並標明；不補值。
"""
import html
import logging
import re
import threading
import time
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)
URL = "https://openapi.twse.com.tw/v1/opendata/t187ap47_L"
META = "etf_info_last"
TTL, RETRY = 12 * 3600, 600
CATS = {"tw": "國內股票", "foreign": "國外股票", "bond": "債券", "active": "主動式", "lev": "槓桿／反向", "fut": "商品／期貨", "other": "其他"}
_SUFFIX = {"B": "bond", "D": "bond", "L": "lev", "R": "lev", "U": "fut", "A": "active"}
_lock = threading.Lock()
_mem: Dict = {}


def category(code: str, kind: str = "") -> str:
    """代號字尾優先（證交所把債券 ETF 也歸在「國外成分證券」類型裡），其次才看官方類型文字。"""
    c = _SUFFIX.get(code[-1:])
    if c:
        return c
    for key, cat in (("槓桿", "lev"), ("期貨信託", "fut"), ("債券)", "bond"), ("主動式", "active"), ("國內成分", "tw"),
                     ("平衡", "other"), ("國外成", "foreign"), ("境外", "foreign"), ("連結式", "foreign")):
        if key in kind:
            return cat
    return "other"


def _roc(s) -> Optional[str]:
    m = re.fullmatch(r"(\d{2,3})(\d{2})(\d{2})", str(s or "").strip())
    return f"{int(m[1]) + 1911}-{m[2]}-{m[3]}" if m and 1 <= int(m[2]) <= 12 and 1 <= int(m[3]) <= 31 else None


def parse(rows: List[dict]) -> Dict:
    out, date = {}, None
    for r in rows if isinstance(rows, list) else []:
        r = {str(k).strip(): html.unescape(str(v or "")).strip() for k, v in r.items()} if isinstance(r, dict) else {}
        code = r.get("基金代號", "")
        if not re.fullmatch(r"00[0-9A-Z]{2,5}", code):
            continue
        idx, units = r.get("標的指數/追蹤指數名稱", ""), r.get("發行單位數/轉換數", "").replace(",", "")
        out[code] = {"kind": r.get("基金類型", ""), "index": "" if idx in ("不適用", "無") else idx,
                     "listed": _roc(r.get("上市日期")), "units": int(units) if units.isdigit() and int(units) > 0 else None}
        date = max(date or "", _roc(r.get("出表日期")) or "") or None
    return {"date": date, "funds": out}


def get_info() -> Dict:
    """回傳 {date, funds, stale}。stale＝這次抓不到，沿用最後一份。"""
    with _lock:
        now = time.time()
        if _mem and now < _mem["until"]:
            return _mem["data"]
        from state_store import store
        try:
            import company_info
            d = parse(company_info._get_json(URL, timeout=20, tries=2))
            if len(d["funds"]) < 50 or not d["date"]:      # 正常近 300 檔；格式改了或被截斷都當成失敗，不覆蓋上一份
                raise RuntimeError(f"只解析出 {len(d['funds'])} 檔")
            store.set_meta(META, d)
            data, ttl = dict(d, stale=False), TTL
        except Exception as e:
            logger.warning(f"etf_info 抓取失敗：{str(e)[:120]}")
            last = store.get_meta(META) or {}
            data, ttl = {"date": last.get("date"), "funds": last.get("funds") or {}, "stale": True}, RETRY
        _mem.update(data=data, until=now + ttl)
        return data


def peek() -> Dict:
    """已經有的那一份（記憶體→資料庫），不連外、不等待。"""
    data = _mem.get("data")             # 不拿鎖：get_info 抓檔時會握著鎖等外部回應
    if data and data.get("funds"):
        return data
    from state_store import store
    return store.get_meta(META) or {}


def rows(universe: List[dict], info: Dict, ex_items: List[dict]) -> List[dict]:
    """規模估算＝發行單位數 × 市價，只在兩者都有、且不是外幣計價（字尾 K、C）時才算。"""
    funds, ex = info.get("funds") or {}, {}
    for x in ex_items:
        ex.setdefault(x.get("code"), x)                 # 已依日期排序：取最近一次
    out = []
    for s in universe:
        code = str(s.get("code") or "")
        if not s.get("is_etf") or not code.startswith("00"):
            continue
        f, px, e = funds.get(code) or {}, s.get("close"), ex.get(code)
        fx = code[-1:] in ("K", "C")
        try:
            cash = float(e["cash"]) if e and e.get("cash") else None
        except ValueError:
            cash = None
        out.append({"code": code, "name": s.get("name") or "", "market": s.get("market"), "price": px if px and px > 0 else None,
                    "change_pct": s.get("change_pct"), "volume_lots": None if s.get("volume_unknown") else s.get("volume_lots"),
                    # 外幣計價 ETF 的官方成交金額是外幣，不能和台幣金額一起排序（12/27）
                    "value": None if fx else s.get("trade_value"), "quote_date": s.get("quote_date"),
                    "cat": category(code, f.get("kind", "")), "kind": f.get("kind") or None, "index": f.get("index") or None,
                    "listed": f.get("listed"), "fx": fx,
                    "size": round(f["units"] * px) if f.get("units") and px and px > 0 and not fx else None,
                    "ex_date": e.get("date") if e else None, "ex_cash": cash if cash and cash > 0 else None})
    return sorted(out, key=lambda r: (-(r["value"] or 0), r["code"]))
