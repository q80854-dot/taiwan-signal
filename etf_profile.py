"""etf_profile.py — 這檔 ETF 怎麼運作（2026-12-28，站主：正 2 主要是期貨，不能當一般 ETF 看）。只供個股頁顯示，不進選股與評分。

類型與追蹤指數來自證交所基金基本資料彙總表（etf_info 已存的那份，不連外）；倍數只從官方簡稱的「正2」「反1」判讀，讀不出來就留空。
各基金現貨、期貨、現金各占多少每天會變，沒有開放資料可用：這裡不寫數字，改附公布頁的連結。
對照的指數只有兩種站內有官方收盤：加權指數；臺灣50 用追蹤同一指數的 0050。其他指數沒有資料，就不做倍數比較。"""
import re
from typing import Dict, List, Optional

BASE = {"taiex": "加權指數", "0050": "0050（追蹤同一個指數）"}
SPANS = (5, 20, 60, 120)
_CN = {"一": 1, "二": 2, "兩": 2}


def classify(code: str, name: str, fund: Optional[Dict] = None) -> Dict:
    """{cat, mult, index, kind, listed, units, base}。mult：正 2＝2、反 1＝-1。"""
    import etf_info
    f = fund or {}
    cat, mult = etf_info.category(code, f.get("kind") or ""), None
    if cat == "lev":
        m = re.search(r"([正反])\s*(\d|[一二兩])(?!\d)", name or "")
        if m:
            n = _CN.get(m[2]) or int(m[2])
            mult = (n if m[1] == "正" else -n) or None
    idx, base = f.get("index") or "", None
    if mult and re.search(r"發行量加權股價", idx):
        base = "taiex"
    elif mult and re.search(r"[臺台]灣\s*50\s*指數", idx):
        base = "0050"
    return {"cat": cat, "mult": mult, "index": idx or None, "kind": f.get("kind") or None, "listed": f.get("listed"),
            "units": f.get("units"), "base": base}


def compare(axis: List[str], etf: List[Optional[float]], base: List[Optional[float]], mult: float) -> Optional[Dict]:
    """etf、base＝和 axis 對齊的每日漲跌幅（%）。各期間＝逐日連乘；期間內缺任何一天就不算那個期間（不跳過、不當 0）。
    只比到兩邊都有的最後一天。series：從最長可算期間的起點起，[日期, ETF 累計 %, 指數累計 × 倍數 %]。"""
    n = len(axis)
    while n and (etf[n - 1] is None or base[n - 1] is None):
        n -= 1
    k = 0
    while k < n and etf[n - 1 - k] is not None and base[n - 1 - k] is not None:
        k += 1
    if k < SPANS[0]:
        return None
    rows, e, b, acc = [], 1.0, 1.0, {}
    for j in range(1, k + 1):
        e *= 1 + etf[n - j] / 100
        b *= 1 + base[n - j] / 100
        if j in SPANS:
            pe, pb = (e - 1) * 100, (b - 1) * 100
            rows.append({"days": j, "etf": round(pe, 2), "base": round(pb, 2), "times": round(pb * mult, 2), "gap": round(pe - pb * mult, 2)})
    m, e, b = max(j for j in SPANS if j <= k), 1.0, 1.0
    series = [[axis[n - m - 1], 0.0, 0.0]] if n > m else []
    for i in range(n - m, n):
        e *= 1 + etf[i] / 100
        b *= 1 + base[i] / 100
        series.append([axis[i], round((e - 1) * 100, 2), round((b - 1) * 100 * mult, 2)])
    return {"date": axis[n - 1], "rows": rows, "series": series}


def links(code: str, name: str, market: Optional[str]) -> List[Dict]:
    """每天公布持股與期貨部位的網頁。只列確認過網址格式的。"""
    out = []
    if re.match(r"(期)?元大", name or ""):
        out.append({"l": "元大投信：每日基金成分", "u": f"https://www.yuantaetfs.com/product/detail/{code}/ratio"})
    if str(market or "").upper() not in ("OTC", "TPEX", "TWO"):
        out.append({"l": "證交所：ETF 商品資訊", "u": f"https://www.twse.com.tw/zh/ETFortune/etfInfo/{code}"})
    return out


def _daily(tk: str, axis: List[str], own: bool) -> List[Optional[float]]:
    """每日漲跌幅。會員：官方收盤對官方參考價（除息、分割日也正確）；站主：還原收盤對前一個交易日。"""
    import ui_data as ud
    if own:
        c = {d: r["close"] for d, r in (ud._bars([tk], axis[0]).get(tk) or {}).items()}
        return [None] + [((c[d] / c[p] - 1) * 100) if c.get(d) and c.get(p) else None for p, d in zip(axis, axis[1:])]
    got, _ = ud._official([tk], axis[0])
    b = got.get(tk) or {}
    return [(b[d].close / b[d].ref - 1) * 100 if d in b and b[d].close and isinstance(b[d].ref, (int, float)) and b[d].ref > 0 else None
            for d in axis]


def profile(code: str, name: str, market: Optional[str]) -> Dict:
    """只讀記憶體與資料庫。比較算不出來時 compare 是 None，why 說明原因。"""
    import etf_info
    import ui_data as ud
    info = etf_info.peek()
    out = classify(code, name, (info.get("funds") or {}).get(code))
    out.update(info_date=info.get("date"), compare=None, why=None, links=links(code, name, market), base_name=BASE.get(out["base"]))
    if out["cat"] != "lev" or not out["mult"]:
        return out
    if not out["base"]:
        out["why"] = "no_index"
        return out
    pts, _ = ud._taiex(1.0)
    axis, cls = ud._axis(pts)[-(SPANS[-1] + 2):], dict(pts)
    own = ud._owner()
    e = _daily(ud._ticker(code, market), axis, own)
    b = [None] + [(cls[d] / cls[p] - 1) * 100 for p, d in zip(axis, axis[1:])] if out["base"] == "taiex" else _daily("0050.TW", axis, own)
    out["compare"] = compare(axis, e, b, out["mult"])
    if not out["compare"]:
        out["why"] = "short"
    return out
