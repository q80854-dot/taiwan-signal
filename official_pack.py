"""個股研究「官方自動補位」（★ 2026-12-02 使用者：「要能自動偵測，有缺漏就趕快用另一個資料補上，不要一直空著；
資料要來自官方或權威網站，100% 正確，不要亂補」）。

finmind_data.stock_pack() 某個區塊抓不到（FinMind 額度用完、暫停、逾時）時，這裡用「證交所／櫃買中心官方 OpenAPI」
或「資料庫裡每天從官方累積的歷史」補上同一個區塊。原則：
- 只用官方來源；欄位對照都以 2026-12-02 實際回應確認過（見各函式說明）。
- 官方只有最新一期的就只給最新一期，並標 fallback="official"、cumulative 等口徑，前端照實標示，不冒充歷史走勢。
- 官方也沒有（例如個股逐日借券成交、當沖成交比）就不補，維持空白並說明。
- 單位一律換成與 FinMind 區塊相同：金額「元」（官方財報是千元 ×1000）、張數「張」（官方是股 ÷1000）。
- 只供個股研究頁顯示；不寫入任何掃描、評分、影子追蹤用的資料表。
"""
import logging
import threading
import time
from typing import Dict, List, Optional

import requests

logger = logging.getLogger(__name__)
HEADERS = {"User-Agent": "Mozilla/5.0", "Accept": "application/json"}
_cache: Dict[str, Dict] = {}
_lock = threading.Lock()
_FIN_TTL = 6 * 3600
_CHIP_TTL = 30 * 60


def _num(v) -> Optional[float]:
    try:
        s = str(v).replace(",", "").strip()
        if s in ("", "--", "-", "----", "None"):
            return None
        return float(s)
    except Exception:
        return None


def _get_list(url: str, tries: int = 2):
    last = None
    for i in range(tries):
        try:
            r = requests.get(url, headers=HEADERS, timeout=(5, 25))
            if r.status_code == 200:
                j = r.json()
                if isinstance(j, list) and j and isinstance(j[0], dict):
                    return j
                last = "格式不符"
            else:
                last = f"HTTP {r.status_code}"
        except Exception as e:
            last = type(e).__name__
        if i + 1 < tries:
            time.sleep(1.0)
    raise RuntimeError(f"{url.rsplit('/', 1)[-1]}: {last}")


def _cached(key: str, ttl: int, builder):
    now = time.time()
    c = _cache.get(key)
    if c and now - c["at"] < ttl:
        return c["data"]
    with _lock:
        c = _cache.get(key)
        if c and now - c["at"] < ttl:
            return c["data"]
        try:
            data = builder()
        except Exception as e:
            logger.warning(f"official_pack {key}: {e}")
            data = None
        if data:
            _cache[key] = {"at": now, "data": data}
        elif c:
            return c["data"]                 # 這次抓不到就沿用上一份官方資料（附原日期，不改成今天）
        return data or {}


def _code(row: Dict) -> str:
    return str(row.get("公司代號") or row.get("SecuritiesCompanyCode") or "").strip()


def _qend(year_roc, season) -> Optional[str]:
    try:
        y, q = int(str(year_roc).strip()) + 1911, int(str(season).strip())
        return f"{y}-{['03-31', '06-30', '09-30', '12-31'][q - 1]}"
    except Exception:
        return None


# ───────── 財報：綜合損益表（今年累計）＋資產負債表（季末）─────────
_KINDS = ("ci", "basi", "fh", "ins", "bd", "mim")


def _fin_rows(kind: str, table: str, market: str) -> List[Dict]:
    if market == "L":
        url = f"https://openapi.twse.com.tw/v1/opendata/{table}_L_{kind}"
    else:
        url = f"https://www.tpex.org.tw/openapi/v1/mopsfin_{table}_O_{kind}"
    try:
        return _get_list(url)
    except Exception as e:
        logger.warning(f"official_pack {table} {market} {kind}: {e}")
        return []


def _income_map() -> Dict[str, Dict]:
    out = {}
    for mk in ("L", "O"):
        for kind in _KINDS:
            for r in _fin_rows(kind, "t187ap06", mk):
                c = _code(r)
                if c:
                    out[c] = dict(r, _kind=kind, _market=mk)
    return out


def _balance_map() -> Dict[str, Dict]:
    out = {}
    for mk in ("L", "O"):
        for kind in _KINDS:
            for r in _fin_rows(kind, "t187ap07", mk):
                c = _code(r)
                if c:
                    out[c] = dict(r, _kind=kind, _market=mk)
    return out


def income(code: str) -> Optional[Dict]:
    """官方綜合損益表：今年度截至最新一季的「累計」數字（官方 OpenAPI 只提供最新一期，不是單季）。
    一般業：營業收入、營業毛利（毛損）淨額、營業利益（損失）；金融業：利息淨收益＋利息以外淨損益＝淨收益。
    稅後淨利＝本期淨利（淨損）；EPS＝基本每股盈餘（元）。金額千元 → 元。"""
    r = _cached("income", _FIN_TTL, _income_map).get(code)
    if not r:
        return None
    k = lambda *names: next((_num(r.get(n)) for n in names if _num(r.get(n)) is not None), None)
    kind = r.get("_kind")
    label = None
    # 依業別取「總收益」欄位（Codex 2026-12-02 最終審查：金控若照銀行公式相加會重複計入）：
    # - 銀行 basi：利息淨收益＋利息以外淨損益（fundamentals 已用彰銀 2801 驗證）
    # - 金控 fh：「利息以外淨收益」本身就是總收益（欄位名稱易誤導，fundamentals 已實測說明）
    # - 一般 ci／保險 ins／異業 mim：營業收入；證券 bd：收益
    if kind == "basi":
        a, b = k("利息淨收益"), k("利息以外淨損益")
        rev, label = ((a + b), "淨收益") if a is not None and b is not None else (None, None)
    elif kind == "fh":
        rev, label = k("利息以外淨收益"), "淨收益"
    elif kind == "bd":
        rev = k("收益")
    else:
        rev = k("營業收入")
    gross = k("營業毛利（毛損）淨額", "營業毛利（毛損）")
    op = k("營業利益（損失）")
    net = k("本期淨利（淨損）", "本期稅後淨利（淨損）")
    eps = k("基本每股盈餘（元）")
    q = str(r.get("季別") or r.get("Season") or "").strip()
    y = str(r.get("年度") or r.get("Year") or "").strip()
    end = _qend(y, q) if q in ("1", "2", "3", "4") else None      # 季別必須是 1～4（避免 0 變成第四季）
    if not end or (rev is None and net is None and eps is None):
        return None
    to_yuan = lambda v: v * 1000 if v is not None else None
    pos = rev is not None and rev > 0
    ytd = {"date": end, "revenue": to_yuan(rev), "gross": to_yuan(gross), "op": to_yuan(op), "net": to_yuan(net), "eps": eps,
           "gm": round(gross / rev * 100, 1) if pos and gross is not None else None,
           "om": round(op / rev * 100, 1) if pos and op is not None else None,
           "nm": round(net / rev * 100, 1) if pos and net is not None else None}
    return {"ok": True, "fallback": "official", "cumulative": True, "quarters_in_ytd": int(q) if q.isdigit() else None,
            "date": end, "ytd": ytd, "quarters": [], "latest": None, "eps_ttm": None,
            "revenue_label": label, "source": ("證交所" if r["_market"] == "L" else "櫃買中心") + " OpenAPI 綜合損益表（今年累計）",
            "stale": False, "error": None}


def balance(code: str) -> Optional[Dict]:
    """官方資產負債表（最新季末）：資產總計、負債總計、權益總計、流動資產／負債。千元 → 元。
    速動比需要存貨，官方簡表沒有 → 留空，不猜。"""
    r = _cached("balance", _FIN_TTL, _balance_map).get(code)
    if not r:
        return None
    ta, tl, eq = _num(r.get("資產總計") or r.get("資產總額")), _num(r.get("負債總計") or r.get("負債總額")), _num(r.get("權益總計") or r.get("權益總額"))
    ca, cl = _num(r.get("流動資產")), _num(r.get("流動負債"))
    _q = str(r.get("季別") or r.get("Season") or "").strip()
    end = _qend(r.get("年度") or r.get("Year"), _q) if _q in ("1", "2", "3", "4") else None
    if not ta or not end:
        return None
    to_yuan = lambda v: v * 1000 if v is not None else None
    row = {"date": end, "assets": to_yuan(ta), "liabilities": to_yuan(tl), "equity": to_yuan(eq), "cash": None,
           "debt_ratio": round(tl / ta * 100, 1) if tl is not None else None,
           "current_ratio": round(ca / cl * 100, 1) if ca is not None and cl else None, "quick_ratio": None,
           "bvps": _num(r.get("每股參考淨值"))}
    return {"ok": True, "fallback": "official", "date": end, "latest": row, "quarters": [row],
            "source": ("證交所" if r["_market"] == "L" else "櫃買中心") + " OpenAPI 資產負債表", "stale": False, "error": None}


# ───────── 月營收（最新一月）─────────
def revenue(code: str) -> Optional[Dict]:
    """官方月營收（證交所 t187ap05_L／櫃買 mopsfin_t187ap05_O，經 fundamentals.fetch_monthly_revenue_map）。
    官方只給最新一個月：當月營收、去年同月、年增、月增、累計年增。千元 → 元。"""
    try:
        import fundamentals
        r = (fundamentals.fetch_monthly_revenue_map() or {}).get(code)
    except Exception as e:
        logger.warning(f"official_pack revenue: {e}")
        return None
    if not r or r.get("revenue") is None:
        return None
    p = str(r.get("period") or "").strip()
    ym = None
    if p.isdigit() and len(p) in (4, 5):
        ym = f"{int(p[:-2]) + 1911}-{int(p[-2:]):02d}"
    if not ym:
        return None
    rd = lambda v: round(v, 1) if v is not None else None
    m = {"ym": ym, "revenue": r["revenue"] * 1000, "yoy": rd(r.get("yoy_pct")), "mom": rd(r.get("mom_pct"))}
    return {"ok": True, "fallback": "official", "latest": m, "months": [m], "ytd_yoy": rd(r.get("cum_yoy_pct")),
            "yoy_3m_avg": None, "source": "證交所／櫃買中心 OpenAPI 月營收（最新一月）", "stale": False, "error": None}


# ───────── 三大法人 ─────────
_TPEX_3I = "https://www.tpex.org.tw/openapi/v1/tpex_3insti_daily_trading"


def _tpex_inst_map() -> Dict[str, Dict]:
    out = {}
    for r in _get_list(_TPEX_3I):
        c = _code(r)
        if not c:
            continue
        g = lambda *ks: next((_num(r.get(k)) for k in ks if _num(r.get(k)) is not None), None)
        f1 = g("Foreign Investors include Mainland Area Investors (Foreign Dealers excluded)-Difference")
        f2 = g("ForeignDealers-Difference")
        tr = g("SecuritiesInvestmentTrustCompanies-Difference")
        dl = g("Dealers-Difference")
        tot = g("TotalDifference")
        d = str(r.get("Date") or "").strip()
        if None in (f1, tr, dl, tot) or not (d.isdigit() and len(d) == 7):
            continue
        # 外資口徑與上市 T86 存檔一致：外陸資（不含外資自營商）；外資自營商另列，不併入（Codex 最終審查）
        out[c] = {"date": f"{int(d[:3]) + 1911}-{d[3:5]}-{d[5:]}",
                  "foreign": int(round(f1 / 1000)), "trust": int(round(tr / 1000)),
                  "dealer": int(round(dl / 1000)), "total": int(round(tot / 1000)),
                  "foreign_dealer": int(round(f2 / 1000)) if f2 is not None else None}
    return out


def chips(code: str, market: Optional[str] = None) -> Optional[Dict]:
    """上市：資料庫裡每天從證交所 T86 累積的逐日三大法人（股 → 張；自營＝合計－外資－投信）。
    上櫃：櫃買中心 tpex_3insti_daily_trading（官方只給最新一日）。"""
    days: List[Dict] = []
    src = None
    if market != "OTC":
        try:
            from state_store import store
            from datetime import datetime, timedelta, timezone
            since = (datetime.now(timezone.utc) + timedelta(hours=8) - timedelta(days=45)).strftime("%Y-%m-%d")
            for r in store.get_inst_since(since, code) or []:
                f, t, tot = (_num(r.get(k)) for k in ("foreign_net", "trust_net", "total_net"))
                if None in (f, t, tot):
                    continue
                # inst_daily 存檔時已換算成「張」（data_fetcher T86 解析用 _lots）——不可再除以 1000（Codex 最終審查）
                days.append({"date": str(r["trade_date"])[:10], "foreign": int(f), "trust": int(t),
                             "dealer": int(tot - f - t), "total": int(tot)})
            src = "本站逐日存檔（證交所 T86 為主）" if days else None
        except Exception as e:
            logger.warning(f"official_pack chips TSE {code}: {e}")
    if not days and market != "TSE":
        x = _cached("tpex_inst", _CHIP_TTL, _tpex_inst_map).get(code)
        if x:
            days, src = [x], "櫃買中心 OpenAPI 三大法人（最新一日）"
    if not days:
        return None
    days.sort(key=lambda x: x["date"])

    def streak(k):
        n, s = 0, 0
        for x in reversed(days):
            if x[k] > 0 and s >= 0:
                s, n = 1, n + 1
            elif x[k] < 0 and s <= 0:
                s, n = -1, n - 1
            else:
                break
        return n
    # 天數不足就不產生「近 5 日／近 20 日合計」與連續天數（Codex 最終審查：只有 1 天卻被當成近 5 日、還拿去評分）
    ks = ("foreign", "trust", "dealer", "total")
    return {"ok": True, "fallback": "official", "source": src, "date": days[-1]["date"], "days": days[-10:],
            "sum5": {k: sum(x[k] for x in days[-5:]) for k in ks} if len(days) >= 5 else None,
            "sum20": {k: sum(x[k] for x in days[-20:]) for k in ks} if len(days) >= 20 else None,
            "streak": {k: streak(k) for k in ("foreign", "trust", "dealer")} if len(days) >= 5 else None,
            "n_days": len(days), "stale": False, "error": None}


# ───────── 股利（董事會決議）─────────
def _dividend_map() -> Dict[str, List[Dict]]:
    out: Dict[str, List[Dict]] = {}
    # 只用證交所 t187ap45_L（今年董事會決議）。櫃買 mopsfin_t187ap39_O 實測「出表日期 1100804」停在 2021 年未更新，
    # 拿來當股利紀錄會把多年前的配息當成最新 → 不採用（寧可留空）。
    for url in ("https://openapi.twse.com.tw/v1/opendata/t187ap45_L",):
        try:
            rows = _get_list(url)
        except Exception as e:
            logger.warning(f"official_pack dividend: {e}")
            continue
        for r in rows:
            c = _code(r)
            if not c:
                continue
            g = lambda *subs: sum(_num(v) or 0 for k, v in r.items() if any(s in k for s in subs) and "(元/股)" in k)
            cash = g("現金股利", "發放之現金")
            stock = g("轉增資配股")
            yr = str(r.get("股利年度") or "").strip()
            per = str(r.get("股利所屬年(季)度") or "").strip()
            out.setdefault(c, []).append({"period": (f"{yr}年{per}" if per else f"{yr}年") if yr else "", "date": None,
                                          "cash": round(cash, 4), "stock": round(stock, 4),
                                          "ex_cash": None, "ex_stock": None, "pay": None})
    return out


def dividend(code: str) -> Optional[Dict]:
    """官方股利分派（董事會決議）：證交所 t187ap45_L（只有今年度的決議）。每股現金／股票股利（元／股）。
    官方這兩張表沒有除權息日 → 留空（除權息日以個股頁「除權息」區塊的官方行事曆為準）。"""
    recs = _cached("dividend", _FIN_TTL, _dividend_map).get(code)
    if not recs:
        return None
    return {"ok": True, "fallback": "official", "records": recs[-8:], "summary": None,
            "source": "證交所 OpenAPI 股利分派（今年董事會決議；不含過去年度）", "recent_only": True, "stale": False, "error": None}


FALLBACKS = {"income": income, "balance": balance, "revenue": revenue, "dividend": dividend}


def fill(code: str, out: Dict, market: Optional[str] = None) -> List[str]:
    """把 stock_pack 結果裡失敗的區塊，用官方資料補上；回傳補上的區塊名稱。"""
    filled = []
    for name, fn in FALLBACKS.items():
        sec = out.get(name) or {}
        if sec.get("ok") or sec.get("na"):
            continue
        try:
            v = fn(code)
        except Exception as e:
            logger.warning(f"official_pack fill {name} {code}: {e}")
            v = None
        if v:
            v["primary_error"] = sec.get("error")
            out[name] = v
            filled.append(name)
    sec = out.get("chips") or {}
    if not sec.get("ok") and not sec.get("na"):
        try:
            v = chips(code, market)
        except Exception as e:
            logger.warning(f"official_pack fill chips {code}: {e}")
            v = None
        if v:
            v["primary_error"] = sec.get("error")
            out["chips"] = v
            filled.append("chips")
    return filled


# ───────── 缺漏自動偵測統計（給系統健康頁與告警）─────────
_STATS: Dict[str, Dict] = {}        # section -> {"primary_fail": n, "filled": n, "still_missing": n}
_EVENTS: List[Dict] = []
_STATS_LOCK = threading.Lock()


def record(code: str, primary_failed: List[str], filled: List[str], still_missing: List[str]):
    """每次組個股資料都記一筆：主來源（FinMind）哪些區塊失敗、官方補上了哪些、最後仍缺哪些。"""
    with _STATS_LOCK:
        _EVENTS.append({"at": time.time(), "code": code, "failed": list(primary_failed), "filled": list(filled),
                        "missing": list(still_missing)})
        del _EVENTS[:-300]


def stats(window_sec: int = 3600) -> Dict:
    now = time.time()
    with _STATS_LOCK:
        ev = [e for e in _EVENTS if now - e["at"] <= window_sec]
    sec: Dict[str, Dict[str, int]] = {}
    for e in ev:
        for k, name in (("failed", "primary_fail"), ("filled", "filled"), ("missing", "still_missing")):
            for s_ in e[k]:
                sec.setdefault(s_, {"primary_fail": 0, "filled": 0, "still_missing": 0})[name] += 1
    n = len(ev)
    worst = max(((k, v["still_missing"]) for k, v in sec.items()), key=lambda x: x[1], default=(None, 0))
    return {"window_min": window_sec // 60, "packs": n, "sections": sec,
            "packs_with_missing": sum(1 for e in ev if e["missing"]),
            "missing_rate": round(sum(1 for e in ev if e["missing"]) / n * 100, 1) if n else None,
            "worst_section": worst[0], "worst_missing": worst[1],
            "recent_missing": [{"code": e["code"], "missing": e["missing"]} for e in ev if e["missing"]][-10:]}
