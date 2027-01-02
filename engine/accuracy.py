"""資料正確率（2027-01-01 站主：抓回來的資料正確率以 100% 為目標）。只讀、不連外、不改任何數值（改正由呼叫端傳入的函式做，見 accuracy_fix.py）。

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
LATER = ("還沒有官方原始檔", "隔天清晨的官方檔還沒抓到", "這一項沒有跑完")      # 晚一點可能就能比的原因
_STOCK = re.compile(r"[1-9]\d{3}")      # 「缺」只看四碼普通股；特別股、存託憑證本來就有幾份表不收
NAMES = {"inst_tse": "三大法人買賣超（上市）", "inst_otc": "三大法人買賣超（上櫃）", "margin_tse": "融資餘額（上市）", "margin_otc": "融資餘額（上櫃）",
         "valuation_tse": "本益比、殖利率、淨值比（上市）", "valuation_otc": "本益比、殖利率、淨值比（上櫃）",
         "price": "日 K 價格（開高低收）", "volume": "日 K 成交量", "revenue": "月營收年增率"}
_F_OTC = ("Foreign Investors include Mainland Area Investors (Foreign Dealers excluded)-Difference",
          "SecuritiesInvestmentTrustCompanies-Difference", "TotalDifference")
_OTC = ("foreign_net", "trust_net", "dealer_net", "total_net")


def _num(v) -> Optional[float]:
    try:
        return float(str(v).replace(",", "").replace("+", "").strip())
    except ValueError:
        return None


def _lots(v) -> Optional[int]:
    """官方是股，我們存張：四捨五入，半張往遠離 0 進位。"""
    x = _num(v)
    return None if x is None else int((abs(x) + 500) // 1000) * (1 if x >= 0 else -1)


def _otc_row(f: Optional[float], t: Optional[float], total: Optional[float]) -> Tuple:
    import inst_dealer
    return _lots(f), _lots(t), inst_dealer.from_shares(total, f, t), _lots(total)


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
    return {c: tuple(v[:2]) for c, v in gap_repair.one_day(kind, day).items()}


_INST = ("foreign_net", "trust_net", "total_net")
_VAL = ("pe", "yield_pct", "pb")
# 每項：(我們存的, 官方原始檔一列 → 同樣順序的數字, 欄位名稱, 容許差)
SETS: Dict[str, Tuple[Callable[[str], Dict], Callable[[Dict], Tuple], Tuple[str, ...], float]] = {
    "inst_tse": (lambda d: _table("SELECT code,foreign_net,trust_net,total_net FROM inst_daily WHERE trade_date=?", d, _INST),
                 lambda r: tuple(_lots(_at(r, i)) for i in (4, 10, 18)), ("外資", "投信", "合計"), 0),
    "inst_otc": (lambda d: _table("SELECT code,foreign_net,trust_net,dealer_net,total_net FROM inst_daily_otc WHERE trade_date=?", d, _OTC),
                 lambda r: _otc_row(*(_num(r.get(k)) for k in _F_OTC)), ("外資", "投信", "自營商", "合計"), 0),
    "margin_tse": (lambda d: _margin("margin_stk_tse", d), lambda r: (_num(_at(r, 6)), _num(_at(r, 5))), ("今日餘額", "前日餘額"), 0),
    "margin_otc": (lambda d: _margin("margin_stk_otc", d), lambda r: (_num(r.get("MarginPurchaseBalance")), _num(r.get("MarginPurchaseBalancePreviousDay"))), ("今日餘額", "前日餘額"), 0),
    "valuation_tse": (lambda d: _table("SELECT code,pe,yield_pct,pb FROM valuation_daily WHERE trade_date=?", d, _VAL),
                      lambda r: tuple(_nz(_at(r, i)) for i in (5, 3, 6)), ("本益比", "殖利率", "淨值比"), 0.005),
    "valuation_otc": (lambda d: _table("SELECT code,pe,yield_pct,pb FROM valuation_daily WHERE trade_date=?", d, _VAL),
                      lambda r: tuple(_nz(r.get(k)) for k in ("PriceEarningRatio", "YieldRatio", "PriceBookRatio")), ("本益比", "殖利率", "淨值比"), 0.005),
}


def _diffs(a_row: Tuple, b_row: Tuple, tol: float):
    """同一檔的兩列逐欄比：[(第幾欄, 存檔, 官方, 是否相同)]；兩邊都沒有數字的欄位不列。"""
    for i, (a, b) in enumerate(zip(a_row, b_row)):
        a = None if a is None or (tol and not a) else float(a)                # 估值存的 0（未配息）和官方的 0.00 是同一件事
        if a is not None or b is not None:
            yield i, a, b, a is not None and b is not None and abs(a - b) <= tol + 1e-9


def _text(c: str, name: str, a, b) -> str:
    return f"{c} {name}：存檔 {'沒有' if a is None else f'{a:g}'}，官方 {'沒有' if b is None else f'{b:g}'}"


def _texts(c: str, a_row: Tuple, b_row: Tuple, names: Tuple[str, ...], tol: float) -> List[str]:
    return [_text(c, names[i], a, b) for i, a, b, same in _diffs(a_row, b_row, tol) if not same]


def compare(mine: Dict[str, Tuple], off: Dict[str, Tuple], names: Tuple[str, ...], tol: float) -> Dict:
    """逐檔逐欄比。兩邊都沒有數字的欄位不算；只有一邊有數字算不同。"""
    n, rows, n_bad, bad = 0, 0, 0, []
    for c, o in off.items():
        m = mine.get(c)
        if m is None:
            continue
        rows += 1
        for i, a, b, same in _diffs(m, o, tol):
            n += 1
            if not same:
                n_bad += 1
                if len(bad) < SAMPLES:
                    bad.append(_text(c, names[i], a, b))
    miss = [c for c in off if _missing(c, mine, off)]
    return {"rows": rows, "n": n, "bad": n_bad, "miss": len(miss), "samples": bad, "miss_codes": miss[:SAMPLES]}


def _missing(c: str, mine: Dict, off: Dict) -> bool:
    """官方有數字而我們沒有存。官方那一列整列空白的不算缺。"""
    return c not in mine and bool(_STOCK.fullmatch(c)) and any(x is not None for x in off[c])


def _raw_gap(key: str, day: str) -> str:
    """能不能拿來比；可以回空字串。法人等資料當天晚上還會修訂，要隔天清晨再抓過的那一份才算數（1/1 預演）：
    清晨那次沒抓到時，手上還是前一晚的舊檔，拿來比會把官方後來更正過的正確存檔誤報成不同。"""
    r = next((r for r in es.days(30, key) if r["data_date"] == day and r["content_hash"]), None)
    if not r:
        return "還沒有官方原始檔"                                                     # 不拿更早的日期頂替
    return "隔天清晨的官方檔還沒抓到" if r.get("last_error") or str(r.get("checked_at") or "")[:10] <= day else ""


def _fix(k: str, d: str, mine: Dict, off: Dict, stored: Callable, names: Tuple[str, ...], tol: float, fix: Callable, short: bool) -> Tuple[Dict, Dict]:
    """交給呼叫端改正，再重讀存檔看真的改好幾檔。回傳 (改完的存檔, 說明)。short＝整天沒存或只存了一小部分：官方有數字的每一檔都補，不只普通股。"""
    wrong = {c: mine.get(c) for c, o in off.items() if (c not in mine and any(x is not None for x in o) if short else _missing(c, mine, off)) or (c in mine and _texts(c, mine[c], o, names, tol))}
    note = ""
    try:
        fix(k, d, wrong, off, lambda a, b: [i for i, *_x, same in _diffs(a, b, tol) if not same], lambda: stored(d))
    except Exception as e:
        note = str(e)[:60] if type(e).__name__ == "NotFixed" else f"改正沒有完成（{type(e).__name__}）"
        logger.warning(f"資料自動改正 {k} {d} 沒有執行：{type(e).__name__} {str(e)[:80]}")
    now = stored(d)
    ok = [c for c in wrong if c in now and not _texts(c, now[c], off[c], names, tol)]
    was = [t for c in ok for t in (_texts(c, mine[c], off[c], names, tol) if c in mine else [f"{c}：原本沒有存"])]
    return now, {"fixed": len(ok), "was": was[:SAMPLES], "note": note or ("重抓的數字和官方原始檔不一致" if len(ok) < len(wrong) else "")}


def _sets(d: str, fix: Optional[Callable] = None) -> Dict[str, Dict]:
    import fallback_recon as fr
    out = {}
    for k, (stored, pick, names, tol) in SETS.items():
        try:
            gap = _raw_gap(k, d)
            if gap:
                out[k] = {"day": d, "skip": gap}
                continue
            off = {c.strip(): pick(r) for c, r in fr._rows(k, d).items()}
            mine = stored(d)
            r = compare(mine, off, names, tol)
            short = r["rows"] < MIN_ROWS <= r["miss"]                 # 官方檔完整，我們整天沒存或只存了一小部分：以前只寫「沒有比」，不會有人知道
            if fix and (r["bad"] or r["miss"]) and (short or r["rows"] >= MIN_ROWS):
                mine, x = _fix(k, d, mine, off, stored, names, tol, fix, short)
                r = {**compare(mine, off, names, tol), **x, "filled": short}
            if r["rows"] < MIN_ROWS <= r["miss"]:
                r["short"] = [len(mine), len(off)]
            skip = "" if min(r["rows"], r["n"]) >= MIN_ROWS else "這一天沒有存檔" if not mine else "比到的檔數太少"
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
    st, diff = store.read_meta(bardiff.KEY)
    st_cc, cc = store.read_meta("cross_check")
    lost = {"day": d, "rows": 0, "n": 0, "bad": 0, "miss": 0, "samples": [], "miss_codes": [], "skip": "資料庫這次讀不到"}      # 1/2：不寫成「還沒有官方檔」
    last = next((x for x in diff or [] if x.get("date") == d), None)
    by = list(((last or {}).get("by_source") or {}).values())

    def put(k, n, bad):
        out[k] = {"day": d, "rows": n, "n": n, "bad": bad, "miss": 0, "samples": [], "miss_codes": [],
                  "skip": "" if n >= MIN_ROWS else "比到的檔數太少" if last else "還沒有官方原始檔"}
    same, price, vol = (sum(s.get(k) or 0 for s in by) for k in ("same", "price", "volume"))
    put("price", same + price + vol, price)
    put("volume", same + vol, vol)                     # 價格不同的那幾檔，成交量沒有另外比
    if st == "error":
        out["price"], out["volume"] = dict(lost), dict(lost)
    if st_cc == "error":
        return {**out, "revenue": dict(lost)}
    cc = cc or {}
    x = next((r for r in cc.get("rows") or [] if r.get("key") == "revenue"), None)
    old = time.time() - float(cc.get("at") or 0) > 20 * 3600                    # 今天早上那次沒跑成：不拿前一天的結果充當
    if x:
        out["revenue"] = {"day": x.get("basis"), "rows": x["checked"], "n": x["checked"], "bad": x["n_bad"], "miss": 0,
                          "samples": [f"{b['code']} {b['why']}" for b in x.get("bad") or []][:SAMPLES], "miss_codes": [], "skip": "這次沒有核對" if old else x.get("skip") or ""}
    return out


def summary(items: Dict[str, Dict]) -> Dict:
    """合計。只算有比成的項目；每一項各自也要達到目標，才算達標（大項不會把小項的錯蓋掉）。"""
    from .score import pct_floor
    done = {k: v for k, v in items.items() if not v.get("skip")}
    n, bad = sum(v["n"] for v in done.values()), sum(v["bad"] for v in done.values())
    low = [k for k, v in done.items() if (v["n"] - v["bad"]) * 100 < TARGET_PCT * v["n"]]
    return {"n": n, "bad": bad, "pct": pct_floor(n - bad, n), "low": low, "done": len(done), "all": len(items),
            "ok": bool(n) and not low and (n - bad) * 100 >= TARGET_PCT * n}


def run(now: Optional[datetime] = None, fix: Optional[Callable] = None) -> Optional[str]:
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
    items = {**_sets(d, fix), **_others(d)}
    s = summary(items)
    told = [x for x in old.get("told") or []][-200:]
    fixed = [k for k, v in items.items() if v.get("fixed")]
    new = [k for k, v in items.items() if k in SETS and (v.get("short") or not v.get("skip") and (k in s["low"] or v["miss"])) and f"{items[k]['day']}|{k}" not in told]
    hist = [h for h in old.get("days") or [] if h.get("day") != d][-(KEEP_DAYS - 1):]
    hist.append({"day": d, "n": s["n"], "bad": s["bad"], "by": {k: [v["n"], v["bad"]] for k, v in items.items() if not v.get("skip")},
                 "todo": [k for k in SETS if items[k].get("skip") in LATER]})
    if store.set_meta(KEY, {"at": time.time(), "items": items, "days": hist, "told": told + [f"{items[k]['day']}|{k}" for k in new]}) is False:
        raise RuntimeError("正確率紀錄寫入失敗")
    logger.info(f"資料正確率 {s['pct'] if s['pct'] is not None else '—'}%（比 {s['n']:,} 個數字、不同 {s['bad']}；{s['done']}／{s['all']} 項有比）："
                + "；".join(f"{k} {v['day']} " + (v["skip"] if v.get("skip") else f"{v['n']:,} 個、不同 {v['bad']}、缺 {v['miss']}" + (f"（已自動改正 {v['fixed']} 檔）" if v.get("fixed") else "")) for k, v in items.items()))
    for k, v in items.items():
        if not v.get("skip") and v.get("samples"):
            logger.info(f"資料正確率 {k} 不同：" + "；".join(v["samples"][:5]))
    done = [f"{NAMES[k]}（{items[k]['day']}）：已自動{'補上' if items[k].get('filled') else '改成'}官方數字 {items[k]['fixed']} 檔，原值已保存。" + "、".join(items[k]["was"][:3]) for k in fixed]
    if not new:
        return "\n".join(["資料自動改正："] + done) if done else None

    def line(v):
        if v.get("short"):
            return f"官方有 {v['short'][1]:,} 檔，網站只存了 {v['short'][0]:,} 檔" + (f"。沒有補上的原因：{v['note']}" if v.get("note") else "")
        t = f"比 {v['n']:,} 個數字，{v['bad']} 個和官方不同（正確率 {pct_floor(v['n'] - v['bad'], v['n'])}%）" + (f"，缺 {v['miss']} 檔" if v["miss"] else "")
        return t + "。" + "、".join((v["samples"] or v["miss_codes"])[:3]) + (f"。沒有改正的原因：{v['note']}" if v.get("note") else "")
    return "\n".join(done + ["以下資料有數字和官方不同（目標 100%），沒有自動改寫："] + [f"{NAMES[k]}（{items[k]['day']}）：{line(items[k])}" for k in new]
                     + ["詳細在系統工具頁的資料引擎。"])


def done(day: str) -> bool:
    """這一天核對過了沒有；有項目因為官方檔還沒到或沒跑完而沒比的，不算做完，重啟後會再補（讀不到紀錄時當作核對過，不在資料庫不穩時搶著補跑）。"""
    from state_store import store
    st, m = store.read_meta(KEY)
    return st == "error" or any(h.get("day") == day and not h.get("todo") for h in (m or {}).get("days") or [])


def view() -> Optional[Dict]:
    from state_store import store
    from .score import pct_floor
    m = store.get_meta(KEY)
    if not isinstance(m, dict) or not m.get("items"):
        return None
    it: List[Dict] = [{"key": k, "name": NAMES[k], **v, "pct": None if v.get("skip") else pct_floor(v["n"] - v["bad"], v["n"])} for k, v in m["items"].items() if k in NAMES]
    return {"at": m.get("at"), "target_pct": TARGET_PCT, "items": it, **summary(m["items"]), "days": [{"day": h["day"], "pct": pct_floor(h["n"] - h["bad"], h["n"])} for h in (m.get("days") or [])[-20:]]}
