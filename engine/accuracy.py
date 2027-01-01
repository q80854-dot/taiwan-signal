"""資料正確率（2027-01-01 站主：抓回來的資料正確率以 100% 為目標）。只讀、不連外、不改任何數值。

每天早上拿資料引擎隔天清晨再抓一次的官方原始檔，逐檔逐欄和網站存下來、正在用的數字比對。兩邊是各自抓、各自換算的：
抓錯天、欄位對錯、單位換算錯、官方事後更正而我們沒有跟上，都會在這裡出現。

正確率＝相同的數字 ÷ 比過的數字。官方有而我們沒有的另外列「缺」，不混進正確率，也不當成正確。
沒有官方原始檔、或我們那天沒有存，寫「沒有比」，不算通過。
掃描、選股、評分、風控、回測與會員頁不讀這裡的結果。
"""
import logging
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Callable, Dict, List, Optional, Tuple

from . import store as es

logger = logging.getLogger(__name__)
_TPE = timezone(timedelta(hours=8))
KEY = "data_accuracy"
KEEP_DAYS = 40
TARGET_PCT = 100.0                     # 站主 1/1：以 100% 為目標，有一個數字不同就列出來
MIN_ROWS = 300                         # 比到的檔數不到這個數，視為還沒收齊，不下結論
SAMPLES = 12
_STOCK = re.compile(r"[1-9]\d{3}")      # 「缺」只看四碼普通股；特別股、存託憑證本來就有幾份表不收
NAMES = {"inst_tse": "三大法人買賣超（上市）", "inst_otc": "三大法人買賣超（上櫃）", "margin_tse": "融資餘額（上市）", "margin_otc": "融資餘額（上櫃）",
         "valuation_tse": "本益比、殖利率、淨值比（上市）", "valuation_otc": "本益比、殖利率、淨值比（上櫃）",
         "price": "日 K 價格（開高低收）", "volume": "日 K 成交量", "revenue": "月營收年增率"}
_F_OTC = ("Foreign Investors include Mainland Area Investors (Foreign Dealers excluded)-Difference",
          "SecuritiesInvestmentTrustCompanies-Difference", "TotalDifference")


def _num(v) -> Optional[float]:
    try:
        return float(str(v).replace(",", "").replace("+", "").strip())
    except ValueError:
        return None


def _lots(v) -> Optional[int]:
    """官方是股，我們存張：四捨五入，半張往遠離 0 進位。"""
    x = _num(v)
    return None if x is None else int((abs(x) + 500) // 1000) * (1 if x >= 0 else -1)


def _nz(v) -> Optional[float]:
    """估值表：官方用 0、0.00 或「-」表示沒有（虧損、沒配息），三種寫法視為同一件事。"""
    return _num(v) or None


def _at(r: Dict, i: int):
    return list(r.values())[i] if len(r) > i else None


def _table(sql: str, day: str, cols) -> Dict[str, Tuple]:
    from state_store import store
    with store._conn() as c:
        return {str(r["code"]): tuple(r[k] for k in cols) for r in c.execute(sql, (day,)).fetchall()}


def _margin(kind: str, day: str) -> Dict[str, Tuple]:
    import gap_repair
    return {c: tuple(v[:1]) for c, v in (gap_repair.filled(kind, day).get(day) or {}).items()}


_INST = ("foreign_net", "trust_net", "total_net")
_VAL = ("pe", "yield_pct", "pb")
# 每項：(我們存的, 官方原始檔一列 → 同樣順序的數字, 欄位名稱, 容許差)
SETS: Dict[str, Tuple[Callable[[str], Dict], Callable[[Dict], Tuple], Tuple[str, ...], float]] = {
    "inst_tse": (lambda d: _table("SELECT code,foreign_net,trust_net,total_net FROM inst_daily WHERE trade_date=?", d, _INST),
                 lambda r: tuple(_lots(_at(r, i)) for i in (4, 10, 18)), ("外資", "投信", "合計"), 0),
    "inst_otc": (lambda d: _table("SELECT code,foreign_net,trust_net,total_net FROM inst_daily_otc WHERE trade_date=?", d, _INST),
                 lambda r: tuple(_lots(r.get(k)) for k in _F_OTC), ("外資", "投信", "合計"), 0),
    "margin_tse": (lambda d: _margin("margin_stk_tse", d), lambda r: (_num(_at(r, 6)),), ("今日餘額",), 0),
    "margin_otc": (lambda d: _margin("margin_stk_otc", d), lambda r: (_num(r.get("MarginPurchaseBalance")),), ("今日餘額",), 0),
    "valuation_tse": (lambda d: _table("SELECT code,pe,yield_pct,pb FROM valuation_daily WHERE trade_date=?", d, _VAL),
                      lambda r: tuple(_nz(_at(r, i)) for i in (5, 3, 6)), ("本益比", "殖利率", "淨值比"), 0.005),
    "valuation_otc": (lambda d: _table("SELECT code,pe,yield_pct,pb FROM valuation_daily WHERE trade_date=?", d, _VAL),
                      lambda r: tuple(_nz(r.get(k)) for k in ("PriceEarningRatio", "YieldRatio", "PriceBookRatio")), ("本益比", "殖利率", "淨值比"), 0.005),
}


def compare(mine: Dict[str, Tuple], off: Dict[str, Tuple], names: Tuple[str, ...], tol: float) -> Dict:
    """逐檔逐欄比。兩邊都沒有數字的欄位不算；只有一邊有數字算不同。"""
    n, rows, bad = 0, 0, []
    for c, o in off.items():
        m = mine.get(c)
        if m is None:
            continue
        rows += 1
        for nm, a, b in zip(names, m, o):
            a = None if a is None or (tol and not a) else float(a)            # 估值存的 0（未配息）和官方的 0.00 是同一件事
            if a is None and b is None:
                continue
            n += 1
            if a is None or b is None or abs(a - b) > tol + 1e-9:
                bad.append(f"{c} {nm}：存檔 {'沒有' if a is None else f'{a:g}'}，官方 {'沒有' if b is None else f'{b:g}'}")
    miss = [c for c in off if c not in mine and _STOCK.fullmatch(c)]
    return {"rows": rows, "n": n, "bad": len(bad), "miss": len(miss), "samples": bad[:SAMPLES], "miss_codes": miss[:SAMPLES]}


def _has_raw(key: str, day: str) -> bool:
    return any(r["content_hash"] for r in es.days(30, key) if r["data_date"] == day)


def _sets(d: str) -> Dict[str, Dict]:
    import fallback_recon as fr
    out = {}
    for k, (stored, pick, names, tol) in SETS.items():
        try:
            if not _has_raw(k, d):
                out[k] = {"day": d, "skip": "還沒有官方原始檔"}        # 不拿更早的日期頂替
                continue
            off = {c.strip(): pick(r) for c, r in fr._rows(k, d).items()}
            mine = stored(d)
            r = compare(mine, off, names, tol)
            skip = "" if r["rows"] >= MIN_ROWS else "這一天沒有存檔" if not mine else "比到的檔數太少"
            out[k] = {"day": d, **r, "skip": skip}
        except Exception as e:
            logger.warning(f"資料正確率 {k}：{type(e).__name__} {str(e)[:80]}")
            out[k] = {"day": d, "skip": "這一項沒有跑完"}
    return out


def _others(d: str) -> Dict[str, Dict]:
    """已經有別處在核對、也有自己的通知：日 K（bardiff）、月營收年增率（cross_check）。只搬結果，不重算、不再通知一次。"""
    from state_store import store
    from . import bardiff
    out = {}
    last = next((x for x in store.get_meta(bardiff.KEY) or [] if x.get("date") == d), None)
    by = list(((last or {}).get("by_source") or {}).values())

    def put(k, n, bad):
        out[k] = {"day": d, "rows": n, "n": n, "bad": bad, "miss": 0, "samples": [], "miss_codes": [],
                  "skip": "" if n >= MIN_ROWS else "比到的檔數太少" if last else "還沒有官方原始檔"}
    same, price, vol = (sum(s.get(k) or 0 for s in by) for k in ("same", "price", "volume"))
    put("price", same + price + vol, price)
    put("volume", same + vol, vol)                     # 價格不同的那幾檔，成交量沒有另外比
    x = next((r for r in (store.get_meta("cross_check") or {}).get("rows") or [] if r.get("key") == "revenue"), None)
    if x:
        out["revenue"] = {"day": x.get("basis"), "rows": x["checked"], "n": x["checked"], "bad": x["n_bad"], "miss": 0,
                          "samples": [f"{b['code']} {b['why']}" for b in x.get("bad") or []][:SAMPLES], "miss_codes": [], "skip": x.get("skip") or ""}
    return out


def summary(items: Dict[str, Dict]) -> Dict:
    """合計。只算有比成的項目；每一項各自也要達到目標，才算達標（大項不會把小項的錯蓋掉）。"""
    from .score import pct_floor
    done = {k: v for k, v in items.items() if not v.get("skip")}
    n, bad = sum(v["n"] for v in done.values()), sum(v["bad"] for v in done.values())
    low = [k for k, v in done.items() if (v["n"] - v["bad"]) * 100 < TARGET_PCT * v["n"]]
    return {"n": n, "bad": bad, "pct": pct_floor(n - bad, n), "low": low, "done": len(done), "all": len(items),
            "ok": bool(n) and not low and (n - bad) * 100 >= TARGET_PCT * n}


def run(now: Optional[datetime] = None) -> Optional[str]:
    """每天早上跑一次並存結果。有數字和官方不同才回傳給站主的文字；同一項同一天只說一次。"""
    from state_store import store
    from .score import pct_floor
    from data_fetcher import prev_trading_day
    now = now or datetime.now(_TPE)
    d = prev_trading_day(now)
    if not d:
        raise RuntimeError("算不出最近一個交易日")
    st, old = store.read_meta(KEY)
    if st == "error":
        raise RuntimeError("無法讀取先前的正確率紀錄")
    old = old if isinstance(old, dict) else {}
    items = {**_sets(d), **_others(d)}
    s = summary(items)
    told = [x for x in old.get("told") or []][-200:]
    new = [k for k in s["low"] if k in SETS and f"{items[k]['day']}|{k}" not in told]
    hist = [h for h in old.get("days") or [] if h.get("day") != d][-(KEEP_DAYS - 1):]
    hist.append({"day": d, "n": s["n"], "bad": s["bad"], "by": {k: [v["n"], v["bad"]] for k, v in items.items() if not v.get("skip")}})
    if store.set_meta(KEY, {"at": time.time(), "items": items, "days": hist, "told": told + [f"{items[k]['day']}|{k}" for k in new]}) is False:
        raise RuntimeError("正確率紀錄寫入失敗")
    logger.info(f"資料正確率 {s['pct'] if s['pct'] is not None else '—'}%（比 {s['n']:,} 個數字、不同 {s['bad']}；{s['done']}／{s['all']} 項有比）："
                + "；".join(f"{k} {v['day']} " + (v["skip"] if v.get("skip") else f"{v['n']:,} 個、不同 {v['bad']}、缺 {v['miss']}") for k, v in items.items()))
    for k, v in items.items():
        if not v.get("skip") and v.get("samples"):
            logger.info(f"資料正確率 {k} 不同：" + "；".join(v["samples"][:5]))
    if not new:
        return None
    return "\n".join(["以下資料有數字和官方不同（目標 100%）："] + [f"{NAMES[k]}（{items[k]['day']}）：比 {items[k]['n']:,} 個數字，{items[k]['bad']} 個和官方不同（正確率 {pct_floor(items[k]['n'] - items[k]['bad'], items[k]['n'])}%）。"
                                                   + "、".join(items[k]["samples"][:3]) for k in new] + ["資料沒有自動改寫。詳細在系統工具頁的資料引擎。"])


def view() -> Optional[Dict]:
    from state_store import store
    from .score import pct_floor
    m = store.get_meta(KEY)
    if not isinstance(m, dict) or not m.get("items"):
        return None
    it: List[Dict] = [{"key": k, "name": NAMES[k], **v, "pct": None if v.get("skip") else pct_floor(v["n"] - v["bad"], v["n"])} for k, v in m["items"].items() if k in NAMES]
    return {"at": m.get("at"), "target_pct": TARGET_PCT, "items": it, **summary(m["items"]), "days": [{"day": h["day"], "pct": pct_floor(h["n"] - h["bad"], h["n"])} for h in (m.get("days") or [])[-20:]]}
