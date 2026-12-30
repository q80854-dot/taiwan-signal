"""etf_profile.py — 這檔 ETF 怎麼運作（2026-12-28，站主：正 2 主要是期貨，不能當一般 ETF 看）。只供個股頁顯示，不進選股與評分。

類型與追蹤指數來自證交所基金基本資料彙總表（etf_info 已存的那份，不連外）；倍數只從官方簡稱的「正2」「反1」判讀，讀不出來就留空。
各基金現貨、期貨、現金各占多少每天會變，沒有開放資料可用：這裡不寫數字，改附公布頁的連結。
倍數對照只用站內有官方收盤的：加權指數，或追蹤同一個指數的 1 倍 ETF（臺灣50、標普高盛黃金、標普美元）。其他沒有資料，不做比較。
美國公債 ETF 另外列出同一段期間的美債殖利率（美國財政部）與美元匯率（中央銀行）變化，都是官方公布值。"""
import re
from datetime import datetime
from typing import Dict, List, Optional

BASE = {"taiex": "加權指數", "0050": "0050（追蹤同一個指數）", "00635U": "00635U（同指數 1 倍）", "00682U": "00682U（同指數 1 倍）"}
# 期貨標的：看官方指數名稱與簡稱。順序有意義：先比商品，再比貨幣
_ASSETS = (("gold", r"黃金"), ("silver", r"白銀"), ("copper", r"銅"), ("oil", r"原油|石油|布蘭特"), ("soy", r"黃豆"), ("vix", r"VIX|波動率"),
           ("jpy", r"日圓"), ("usd", r"美元(指|ER|日報酬)"))
_TENOR = (("ust_3m", "3 個月"), ("ust_2y", "2 年"), ("ust_10y", "10 年"), ("ust_30y", "30 年"))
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
    elif mult and re.search(r"標普高盛黃金", idx):
        base = "00635U"
    elif mult and re.search(r"標普美元", idx):
        base = "00682U"
    text = f"{idx} {name or ''}"
    asset = next((k for k, p in _ASSETS if re.search(p, text)), None) if cat in ("lev", "fut") else None
    return {"asset": asset, "bond": bond_type(name) if cat == "bond" else None, "cat": cat, "mult": mult, "index": idx or None, "kind": f.get("kind") or None, "listed": f.get("listed"),
            "units": f.get("units"), "base": base}


def bond_type(name: str) -> Dict:
    """{type, tenor}。只從官方簡稱判讀：type＝ust 美國公債／junk 非投資等級／em 新興市場／corp 公司債與金融債／other；
    tenor＝拿哪一個天期的美債殖利率對照（只有美國公債、而且簡稱寫了年期才有）。"""
    n = name or ""
    if "非投" in n:
        return {"type": "junk", "tenor": None}
    if "新興" in n or "EM" in n:
        return {"type": "em", "tenor": None}
    if re.search(r"美債|美國?公債|US短期公債", n) and not re.search(r"投等|投資級|公司|Aa|A債", n):
        t = None
        if re.search(r"短期|0-1", n):
            t = "ust_3m"
        elif re.search(r"1-3", n):
            t = "ust_2y"
        elif re.search(r"7-10", n):
            t = "ust_10y"
        elif re.search(r"2[05]|超長", n):
            t = "ust_30y"
        return {"type": "ust", "tenor": t}
    if re.search(r"投等|投資級|公司|金融|銀行|電信|科技|公用|能源|醫療|製藥|電能|信用|IG|BBB|A級|A債|AA|Aa", n):
        return {"type": "corp", "tenor": None}
    return {"type": "other", "tenor": None}


def _before(pts: List[list], d: str, strict: bool) -> Optional[list]:
    """d 當天（strict 時不含當天）以前最近的一筆；差超過 7 天當成沒有。"""
    got = [p for p in pts if p[0] < d or (p[0] == d and not strict)]
    return got[-1] if got and (_date(d) - _date(got[-1][0])).days <= 7 else None


def _date(d: str):
    return datetime.strptime(d, "%Y-%m-%d")


def drivers(axis: List[str], etf: List[Optional[float]], rate: List[list], fx: List[list]) -> Optional[Dict]:
    """美國公債 ETF：各期間 ETF 漲跌（逐日連乘，缺一天就留空）、殖利率變化（百分點）、美元兌新臺幣變化（%）。
    台股收盤時美國當天還沒開盤，所以殖利率用前一個美國交易日以前的值。"""
    rows = []
    for j in SPANS:
        if len(axis) <= j:
            break
        a, b, seg = axis[-j - 1], axis[-1], etf[-j:]
        e = 1.0
        for v in seg:
            e = None if e is None or v is None else e * (1 + v / 100)
        r0, r1, f0, f1 = _before(rate, a, True), _before(rate, b, True), _before(fx, a, False), _before(fx, b, False)
        rows.append({"days": j, "from": a, "etf": None if e is None else round((e - 1) * 100, 2),
                     "rate": round(r1[1] - r0[1], 2) if r0 and r1 else None, "fx": round((f1[1] / f0[1] - 1) * 100, 2) if f0 and f1 else None})
    rows = [r for r in rows if any(r[k] is not None for k in ("etf", "rate", "fx"))]
    if not rows:
        return None
    r1, f1 = _before(rate, axis[-1], True), _before(fx, axis[-1], False)
    # 圖：近 60 個交易日。ETF 從最近一段連續有收盤的起點算累積漲跌，更早的留空
    n, s = len(axis), max(0, len(axis) - 61)
    k = n
    while k > s + 1 and etf[k - 1] is not None:
        k -= 1
    e, series, day = 1.0, [], {r[0]: r[1] for r in rate}
    for i in range(s, n):
        if i >= k:
            e *= 1 + etf[i] / 100
        series.append([axis[i], round((e - 1) * 100, 2) if i >= k - 1 and k < n else None, day.get(axis[i])])      # 圖上只放當天真的公布的殖利率，不把前一天的帶過來
    return {"date": axis[-1], "rows": rows, "rate": r1[:2] if r1 else None, "fx": f1[:2] if f1 else None, "series": series}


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


def _drivers(code: str, market: Optional[str], tenor: str) -> Optional[Dict]:
    import macro_official as mo
    import ui_data as ud
    pts, _ = ud._taiex(1.0)
    axis = ud._axis(pts)[-(SPANS[-1] + 2):]
    if len(axis) < 2:
        return None
    r, f = ((mo.history(k) or {}).get("points") or [] for k in (tenor, "usdtwd"))
    e = _daily(ud._ticker(code, market), axis, ud._owner())
    n = len(axis)
    while n > 1 and e[n - 1] is None and any(v is not None for v in e):       # 今天的收盤還沒存到：整張表都算到前一天
        n -= 1
    d = drivers(axis[:n], e[:n], r, f)
    cb = mo.SOURCES["cbc_fx"]
    return d and {**d, "tenor": dict(_TENOR)[tenor], "attribution": [
        {"t": "殖利率：U.S. Department of the Treasury, Daily Treasury Par Yield Curve Rates。", "u": mo.SOURCES["ust"]["url"], "l": "美國財政部"},
        {"t": f"匯率：{cb['name']} {axis[-1][:4]} 年「{cb['title']}」，依政府資料開放授權條款第 1 版利用。", "u": "https://data.gov.tw/license", "l": "授權條款"},
        *mo.backup_credits((tenor, "usdtwd"))]}


def _key(idx: Optional[str]) -> str:
    """官方指數名稱去空白、統一「台／臺」與全形括號後比對；其餘一字不改，寧可漏列也不把不同指數湊在一起。"""
    k = re.sub(r"\s+", "", idx or "").replace("台", "臺").replace("（", "(").replace("）", ")").upper()
    return k if len(k) >= 4 else ""


def _names() -> Dict[str, str]:
    """掛牌總表已在記憶體的名稱；還沒有就回空的，不等下載。"""
    import stock_universe
    return {str(t).split(".")[0]: (v or {}).get("name") or "" for t, v in (stock_universe._master.get("map") or {}).items()}


def same_index(code: str, me: Dict, funds: Dict[str, Dict]) -> List[Dict]:
    """12/29：追蹤同一個官方指數、類型與倍數也相同的 ETF（含自己），依規模大到小。
    規模＝官方發行單位數×官方淨值，只在淨值是新臺幣時算；費用率、折溢價、配息沿用 etf_official 的同一組欄位。"""
    import etf_official
    key = _key(me.get("index"))
    if not key or me.get("cat") == "active":
        return []
    nm, out = _names(), []
    for c, f in funds.items():
        if _key((f or {}).get("index")) != key:
            continue
        k = classify(c, nm.get(c, ""), f)
        if c != code and (k["cat"] != me["cat"] or k["mult"] != me["mult"] or not nm.get(c)):
            continue                                    # 沒有名稱＝已不在掛牌總表，或這次還沒讀到：不列
        out.append({"code": c, "name": nm.get(c) or None, "units": f.get("units")})
    if len(out) < 2:
        return []
    etf_official.attach(out)
    keep = ("code", "name", "nav_date", "fee_12m_pct", "fee_pct", "fee_month", "premium_pct", "div_sum", "div_n")
    for r in out:
        r["size"] = round(r["units"] * r["nav"]) if r.get("units") and r.get("nav") and r.get("nav_ccy") == "TWD" else None
    out.sort(key=lambda r: (-(r["size"] or 0), r["code"]))
    return [{**{k: r.get(k) for k in keep}, "size": r["size"]} for r in out]


def profile(code: str, name: str, market: Optional[str]) -> Dict:
    """只讀記憶體與資料庫。比較算不出來時 compare 是 None，why 說明原因。"""
    import etf_info
    import ui_data as ud
    info = etf_info.peek()
    out = classify(code, name, (info.get("funds") or {}).get(code))
    out.update(info_date=info.get("date"), compare=None, why=None, links=links(code, name, market), base_name=BASE.get(out["base"]))
    out["drivers"] = _drivers(code, market, out["bond"]["tenor"]) if (out["bond"] or {}).get("tenor") else None
    out["same_index"] = same_index(code, out, info.get("funds") or {})
    if out["cat"] != "lev" or not out["mult"]:
        return out
    if not out["base"]:
        out["why"] = "no_index"
        return out
    pts, _ = ud._taiex(1.0)
    axis, cls = ud._axis(pts)[-(SPANS[-1] + 2):], dict(pts)
    own = ud._owner()
    e = _daily(ud._ticker(code, market), axis, own)
    b = [None] + [(cls[d] / cls[p] - 1) * 100 for p, d in zip(axis, axis[1:])] if out["base"] == "taiex" else _daily(out["base"] + ".TW", axis, own)
    out["compare"] = compare(axis, e, b, out["mult"])
    if not out["compare"]:
        out["why"] = "short"
    return out
