"""顯示前核對（2026-12-28，站主：內容要正確，不能誤導會員）。

官方資料抓回來之後，用同一份或另一份官方數字重算一次；對不上的欄位，畫面改成「—」並註明「核對中」，不拿錯的數字給人看。
· 只處理 API 回應的複本。原始快取、資料庫、掃描、評分讀到的值都不變。
· 結果分兩種：hold＝先不顯示；note＝照常顯示，只列給站主看。
· 防呆：同一條規則一次命中超過 2% 的股票，多半是官方改了欄位或規則寫錯，這時不擋、改通知站主，不會讓整站變空白。
· 站主可以放行某一個值；放行綁定「這個數字＋這一期」，官方改數字或換一期就重新核對。
· 開關 CONTENT_AUDIT：on（預設）、record（只記錄不擋）、off。
"""
import copy
import hashlib
import json
import logging
import os
import threading
import time
from collections import Counter
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

HOLD, NOTE = "hold", "note"
MAX_HOLD_SHARE = 0.02
MIN_FOR_SHARE = 200                       # 資料列太少時不算比例（剛啟動或測試）
RELEASE_KEY, DAILY_KEY = "content_audit_release", "content_audit_daily"

# 規則代號 → (名稱, 處置)。會員只看到「核對中」，名稱與兩邊數字只給站主
RULES = {
    "R1": ("月營收增減率與金額對不上", HOLD),
    "R2": ("1 月累計營收不等於當月營收", NOTE),
    "F1": ("每股盈餘與母公司淨利正負相反", HOLD),
    "F2": ("營收減成本對不上毛利", HOLD),
    "F3": ("每股盈餘與母公司淨利換算差很多", NOTE),
    "B1": ("資產不等於負債加權益", HOLD),
    "V1": ("股價淨值比與收盤價除以每股淨值對不上", HOLD),
    "V2": ("殖利率高得不尋常", NOTE),
    "C1": ("三大法人相加不等於合計", HOLD),
}
# 欄位 → 會員看到的名稱
FIELDS = {"yoy": "月營收年增率", "mom": "月營收月增率", "cum_yoy": "累計營收年增率", "cum": "累計營收", "eps": "每股盈餘", "gross": "毛利與獲利拆解",
          "balance": "資產負債", "pb": "股價淨值比", "yield": "殖利率", "inst": "三大法人買賣超"}

_lock = threading.Lock()
_state: Dict = {"sig": None, "items": {}, "guard": [], "counts": {}, "at": 0.0, "checked": {}}
_rel: Dict = {"at": 0.0, "v": {}}


def mode() -> str:
    m = (os.environ.get("CONTENT_AUDIT") or "on").strip().lower()
    return m if m in ("on", "record", "off") else "on"


def _n(v) -> Optional[float]:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and v == v else None


# ───────── 規則（純函式）─────────
def check_revenue(r: Dict) -> List[Tuple]:
    """官方月營收一列（千元）。基期零或負數另由畫面寫明「不計算」，不在這裡判斷。"""
    out, p = [], str(r.get("period") or "")
    for f, cur, base, pc in (("yoy", "revenue", "revenue_ly", "yoy_pct"), ("mom", "revenue", "revenue_pm", "mom_pct"),
                             ("cum_yoy", "cum_revenue", "cum_revenue_ly", "cum_yoy_pct")):
        a, b, v = _n(r.get(cur)), _n(r.get(base)), _n(r.get(pc))
        if None in (a, b, v) or b <= 0:
            continue
        w = (a / b - 1) * 100
        # 金額是千元整數：基期很小時，進位本身就會讓百分比有誤差
        if abs(w - v) > 0.11 + 100.0 / b * max(1.0, abs(a / b)):
            out.append((f, "R1", p, v, f"官方寫 {v:.2f}%，用金額重算 {w:.2f}%"))
    a, c = _n(r.get("revenue")), _n(r.get("cum_revenue"))
    if p.endswith("01") and None not in (a, c) and abs(a - c) > max(1.0, abs(a) * 0.001):
        out.append(("cum", "R2", p, c, f"當月 {a:,.0f}、累計 {c:,.0f}（千元）"))
    return out


def check_income(s: Dict, bio: float = 0.0, shares: Optional[float] = None, gross_raw: Optional[float] = None) -> List[Tuple]:
    """s：official_pack._statement("income", 列)。bio：生物資產評價等毛利前的調整。
    gross_raw：官方的「營業毛利（毛損）」；畫面用的是再扣聯屬公司未實現損益的「淨額」，和營收減成本不是同一個口徑。"""
    out, p = [], s.get("period") or ""
    e, pn = _n(s.get("eps")), _n(s.get("net_parent"))
    if None not in (e, pn) and abs(e) > 0.05 and e * pn < 0:
        out.append(("eps", "F1", p, e, f"每股盈餘 {e}、母公司淨利 {pn:,.0f} 千元"))
    if None not in (e, pn, shares) and shares > 0 and abs(pn * 1000 / shares - e) > max(0.5, abs(e) * 0.4):
        out.append(("eps", "F3", p, e, f"每股盈餘 {e}，母公司淨利除以目前股數是 {pn * 1000 / shares:.2f}（股數變動也會造成差異）"))
    r, c, g = _n(s.get("revenue")), _n(s.get("cost")), _n(gross_raw if gross_raw is not None else s.get("gross"))
    if None not in (r, c, g) and abs(r - c + bio - g) > max(2.0, abs(r) * 1e-4):
        out.append(("gross", "F2", p, g, f"營收 {r:,.0f} − 成本 {c:,.0f}{f' ＋調整 {bio:,.0f}' if bio else ''} ≠ 毛利 {g:,.0f}（千元）"))
    return out


def check_balance(s: Dict) -> List[Tuple]:
    a, l, q = _n(s.get("assets")), _n(s.get("liabilities")), _n(s.get("equity"))
    if None not in (a, l, q) and abs(a - l - q) > max(2.0, abs(a) * 1e-5):
        return [("balance", "B1", s.get("period") or "", a, f"資產 {a:,.0f}，負債＋權益 {l + q:,.0f}（千元）")]
    return []


def check_valuation(v: Dict, bvps: Optional[float], bal_period: Optional[str], cap: float) -> List[Tuple]:
    """淨值比只在「估值表寫明用哪一季財報」而且和手上的每股淨值同一季時才核對。"""
    out, d = [], str(v.get("date") or "")
    pb, c, b = _n(v.get("pb")), _n(v.get("close")), _n(bvps)
    if None not in (pb, c, b) and pb > 0 and b > 0 and v.get("fin_q") and v.get("fin_q") == bal_period \
            and abs(c / b - pb) > max(0.02, pb * 0.05):
        out.append(("pb", "V1", d, pb, f"官方寫 {pb}，收盤 {c} ÷ 每股淨值 {b} ＝ {c / b:.2f}"))
    y = _n(v.get("yield_pct"))
    if y is not None and y > cap:
        out.append(("yield", "V2", d, y, f"殖利率 {y}%"))
    return out


def check_inst(x: Dict) -> List[Tuple]:
    f, t, d, s, gap = (_n(x.get(k)) for k in ("foreign", "trust", "dealer", "total", "gap"))
    if gap:                                                      # 上櫃：用官方原始股數核對
        return [("inst", "C1", str(x.get("date") or ""), s, f"官方四個分項相加和合計差 {gap:,.0f} 股")]
    if None not in (f, t, d, s) and abs(f + t + d - s) > 3:      # 股數換成張各自四捨五入，最多差 2～3 張
        return [("inst", "C1", str(x.get("date") or ""), s, f"外資 {f:,.0f}＋投信 {t:,.0f}＋自營商 {d:,.0f} ≠ 合計 {s:,.0f}（張）")]
    return []


# ───────── 全市場核對（官方快取一有更新就重算；只讀記憶體、不連外）─────────
def _caches() -> Dict[str, Dict]:
    import fundamentals as fu
    import official_pack as op
    ent = lambda m, k: m.get(k) or {}
    return {"revenue": ent(fu._cache, "monthly_revenue"), "valuation": ent(fu._cache, "valuation_map"),
            "income": ent(op._cache, "income"), "balance": ent(op._cache, "balance"), "inst": ent(op._cache, "tpex_inst")}


def _bio(r: Dict) -> float:
    """毛利前的調整項：生物資產、農產品的公允價值變動。"""
    from official_pack import _num
    t = 0.0
    for k, v in r.items():
        if "生物資產" in k or "農產品" in k:
            t += _num(v) or 0.0
    return t


def _profile_sig():
    """公司基本資料（股數）也是核對的輸入：它比財報晚載入時要重算一次。"""
    try:
        import company_info
        e = company_info._cache.get("profile") or {}
        return id(e.get("data")), e.get("ts")
    except Exception:
        return None


def _shares() -> Dict[str, float]:
    try:
        import company_info
        m = (company_info._cache.get("profile") or {}).get("data") or {}
        return {c: v["issued_shares"] for c, v in m.items() if _n((v or {}).get("issued_shares"))}
    except Exception:
        return {}


def evaluate(cs: Optional[Dict[str, Dict]] = None) -> Dict:
    """跑全部規則。回傳 {items:{代號:[{field, rule, period, value, why, action}]}, guard:[規則], counts, checked}。"""
    import official_pack as op
    from config import YIELD_ANOMALY_PCT
    cs = cs or _caches()
    data = {k: (v.get("data") or {}) for k, v in cs.items()}
    raw: List[Tuple[str, Tuple]] = []
    bal: Dict[str, Dict] = {}
    checked = {k: len(v) for k, v in data.items()}

    def run(name, rows, fn):
        bad = 0
        for c, r in rows.items():
            try:
                raw.extend((str(c), x) for x in fn(c, r or {}))
            except Exception:
                bad += 1
        if bad:
            logger.warning(f"content_audit {name}：{bad} 列格式無法核對")
            checked[name] -= bad
    run("revenue", data["revenue"], lambda c, r: check_revenue(r))

    def _b(c, r):
        bal[c] = op._statement("balance", r)
        return check_balance(bal[c])
    run("balance", data["balance"], _b)
    sh = _shares()
    run("income", data["income"], lambda c, r: check_income(op._statement("income", r), _bio(r), sh.get(c), op._num(r.get("營業毛利（毛損）"))))
    run("valuation", data["valuation"], lambda c, r: check_valuation(r, (bal.get(c) or {}).get("bvps"), (bal.get(c) or {}).get("period"), YIELD_ANOMALY_PCT))
    run("inst", data["inst"], lambda c, r: check_inst(r))
    counts = Counter(x[1] for _, x in raw)
    base = {"R": "revenue", "F": "income", "B": "balance", "V": "valuation", "C": "inst"}
    firms = Counter(r for _, r in {(c, x[1]) for c, x in raw})          # 一家公司可能同時命中三個欄位，比例要用家數算
    guard = [k for k, n in firms.items() if RULES[k][1] == HOLD and checked[base[k[0]]] >= MIN_FOR_SHARE and n > checked[base[k[0]]] * MAX_HOLD_SHARE]
    items: Dict[str, List[Dict]] = {}
    for c, (f, rule, p, v, why) in raw:
        items.setdefault(c, []).append({"field": f, "rule": rule, "period": p, "value": v, "why": why,
                                        "action": NOTE if rule in guard else RULES[rule][1]})
    return {"items": items, "guard": sorted(guard), "counts": dict(counts), "checked": checked}


def current() -> Dict:
    """目前的核對結果；來源快取沒變就用上次的。全市場重算約 0.1 秒。"""
    cs = _caches()
    sig = tuple((k, id(v.get("data")), v.get("ts")) for k, v in sorted(cs.items())) + (_profile_sig(),)
    with _lock:
        if _state["sig"] == sig:
            return _state
        res = evaluate(cs)
        _state.update(res, sig=sig, at=time.time())
        return _state


# ───────── 站主放行 ─────────
def value_id(it: Dict) -> str:
    return hashlib.sha256(f"{it['rule']}|{it['period']}|{it['value']}".encode()).hexdigest()[:12]


def _releases() -> Dict[str, str]:
    if time.time() - _rel["at"] > 60:
        from state_store import store
        v = store.get_meta(RELEASE_KEY)
        _rel.update(at=time.time(), v=v if isinstance(v, dict) else {})
    return _rel["v"]


def release(code: str, field: str, vid: str, on: bool = True) -> bool:
    """放行（或收回）某一檔某一欄目前這個值。值對不上（官方剛改過）就不放行，回 False。
    讀不到既有清單或沒有寫進資料庫都丟例外（端點回 503），不會說成功卻沒存，也不會把舊的放行清單蓋掉。"""
    hit = [x for x in current()["items"].get(code, []) if x["field"] == field and value_id(x) == vid]
    if on and not hit:
        return False
    from state_store import store
    with _lock:
        with store._conn() as conn:
            row = conn.execute("SELECT value FROM meta WHERE key=?", (RELEASE_KEY,)).fetchone()
        cur = json.loads(row["value"]) if row else {}
        cur = dict(cur) if isinstance(cur, dict) else {}
        k = f"{code}|{field}"
        if on:
            cur[k] = vid
        else:
            cur.pop(k, None)
        while len(cur) > 500:
            cur.pop(next(iter(cur)))
        if store.set_meta(RELEASE_KEY, cur) is False:
            raise RuntimeError("content_audit release 沒有寫進資料庫")
        _rel.update(at=time.time(), v=cur)
    return True


# ───────── 套用到回應 ─────────
def held(code: str) -> List[Dict]:
    """這一檔目前要先不顯示的欄位。核對系統自己出錯時回空：照常顯示，不因為檢查壞掉讓畫面全空。"""
    if mode() != "on":
        return []
    try:
        rel = _releases()
        return [x for x in current()["items"].get(str(code), []) if x["action"] == HOLD and rel.get(f"{code}|{x['field']}") != value_id(x)]
    except Exception as e:
        logger.warning(f"content_audit held：{type(e).__name__}: {str(e)[:120]}")
        return []


def held_fields(code: str) -> set:
    return {x["field"] for x in held(code)}


# 核對欄位 → 逐季、年度列裡要一起清掉的數字
_QCOLS = {"eps": ("eps",), "gross": ("gross", "cost", "gm", "gm_ytd", "opex"), "balance": ("assets", "equity", "debt", "current", "bvps", "roe_ytd", "roa_ytd", "roe")}


def _checking(h: List[Dict], use) -> List[Dict]:
    return [{"field": f, "label": FIELDS[f]} for f in dict.fromkeys(x["field"] for x in h) if f in use]


REV_FIELDS = {"yoy", "mom", "cum_yoy", "cum"}


def _mask_revenue_table(rt: Dict, F, per: Dict[str, str]) -> Dict:
    """每月營收、年營收表的百分比是站內用金額重算的：金額本身在核對時，這些也一起留空，不在同一頁出現兩種說法。"""
    iso = {f: f"{int(p[:-2]) + 1911}-{p[-2:]}" for f, p in per.items() if f in REV_FIELDS and p.isdigit()}
    cols = {"yoy": ("yoy",), "mom": ("mom",), "cum_yoy": ("cum_yoy",), "cum": ("cum", "cum_yoy")}
    out = {**rt, "months": [{**m, **{c: None for f, p in iso.items() if m.get("period") == p for c in cols[f]}} for m in rt.get("months") or []]}
    last = max(iso.values(), default="")
    t = rt.get("ttm")
    if t and t.get("to") == last:                               # 近 12 個月、今年累計都包含這個月
        out["ttm"] = None if "cum" in F else {**t, "yoy": None}
    if F & {"cum", "cum_yoy"}:
        out["years"] = [({**y, "yoy": None, **({"revenue": None} if "cum" in F else {})} if str(y.get("year")) == last[:4] else y) for y in rt.get("years") or []]
    return out


def _mask_quarters(q: Dict, F, per: Dict[str, str]) -> Dict:
    q = copy.deepcopy(q)
    # 損益表和資產負債表可能差一季：各欄位只清自己那一期。年度列就是第 4 季的累計，一起清
    rows = [(x["period"], x) for x in q.get("quarters") or []] + [(f"{y.get('year')}Q4", y) for y in q.get("years") or []]
    for f, ks in _QCOLS.items():
        for p, x in rows if f in F else []:
            if p == per[f]:
                x.update({k: None for k in ks if k in x})
                if f == "eps" and x.get("cum"):
                    x["cum"] = {**x["cum"], "eps": None}
    if "eps" in F:
        q["eps_ttm"] = None
    return q


def _mask_valuation(v: Dict) -> Dict:
    return {**v, "pb": {**v["pb"], "cur": None, "pctile": None}} if v.get("pb") else v


def apply_instrument(code: str, out: Dict) -> Dict:
    """個股頁主資料。回傳新的外層物件；只複製要改的巢狀欄位。"""
    h = held(code)
    if not h:
        return out
    F, out = {x["field"] for x in h}, dict(out)
    per = {x["field"]: x["period"] for x in h}
    m = out.get("monthly_revenue")
    pc = {"yoy": "yoy_pct", "mom": "mom_pct", "cum_yoy": "cum_yoy_pct"}
    if m and F & set(pc):
        out["monthly_revenue"] = {**m, **{v: None for k, v in pc.items() if k in F}}
        fs = dict(out.get("fin_series") or {})
        if fs.get("revenue"):
            p = per.get("yoy") or per.get("mom") or per.get("cum_yoy") or ""
            ym = f"{int(p[:-2]) + 1911}-{p[-2:]}" if p.isdigit() else None
            fs["revenue"] = [{**x, **{v: None for k, v in pc.items() if k in F and v in x}} if x.get("period") == ym else x for x in fs["revenue"]]
            out["fin_series"] = fs
    rt = (out.get("fin_series") or {}).get("revenue_table")
    if rt and F & REV_FIELDS:
        out["fin_series"] = {**out["fin_series"], "revenue_table": _mask_revenue_table(rt, F, per)}
    if "pb" in F and out.get("valuation"):
        out["valuation"] = {**out["valuation"], "pb": None}
        vh = (out.get("fin_series") or {}).get("valuation")
        if vh and vh.get("pb"):
            out["fin_series"] = {**out["fin_series"], "valuation": _mask_valuation(vh)}
    if "inst" in F and (out.get("inst") or {}).get("days"):
        i = out["inst"]
        out["inst"] = {**i, "days": [x for x in i["days"] if x.get("date") != per["inst"]], "sum5": {}, "sum20": {}, "streak": {}}
    q = (out.get("fin_series") or {}).get("quarters")
    if q and F & set(_QCOLS):
        out["fin_series"] = {**out["fin_series"], "quarters": _mask_quarters(q, F, per)}
    pq = out.get("profitability_quality")
    if pq and "gross" in F:                                     # 同一份毛利也會出現在重點數字與每季利潤率
        out["profitability_quality"] = {**pq, **{k: None for k in ("gross_profit", "gross_margin_pct", "gross_margin_chg") if k in pq}}
        fs = out.get("fin_series") or {}
        if fs.get("margin"):
            roc = f"{int(per['gross'][:4]) - 1911}{per['gross'][4:]}" if per["gross"][:4].isdigit() else ""
            out["fin_series"] = {**fs, "margin": [{**x, "gross_margin_pct": None} if str(x.get("period")) in (roc, per["gross"]) else x for x in fs["margin"]]}
    iv = (out.get("industry_view") or {}).get("structure")
    if iv and "balance" in F:                                   # 淨值核對中：不給用淨值算的占比
        out["industry_view"] = {**out["industry_view"], "structure": {**iv, "oci_equity": None}}
    out["checking"] = _checking(h, F)
    return out


def apply_pack(code: str, out: Dict) -> Dict:
    """個股補充資料（財報、資產負債、估值）。"""
    h = held(code)
    if not h:
        return out
    F, out = {x["field"] for x in h}, dict(out)
    inc = out.get("income") or {}
    if inc.get("fallback") == "official" and inc.get("ytd") and F & {"eps", "gross"}:
        y = dict(inc["ytd"])
        if "eps" in F:
            y.update(eps=None, net_parent=None)
        if "gross" in F:
            y.update(gross=None, gm=None)
        out["income"] = {**inc, "ytd": y}
    b = out.get("balance") or {}
    if "balance" in F and b.get("fallback") == "official":
        out["balance"] = {**b, "latest": {}, "quarters": []}
    v = out.get("valuation") or {}
    if "pb" in F and v.get("fallback") == "official":
        out["valuation"] = {**v, "pbr": {}}
    o = out.get("official")
    if o:                                                       # 雷達側欄的官方摘要，和個股頁同一套規則
        per = {x["field"]: x["period"] for x in h}
        o = dict(o)
        if o.get("revenue") and F & REV_FIELDS:
            o["revenue"] = _mask_revenue_table(o["revenue"], F, per)
        if o.get("quarters") and F & set(_QCOLS):
            o["quarters"] = _mask_quarters(o["quarters"], F, per)
        if o.get("valuation") and "pb" in F:
            o["valuation"] = _mask_valuation(o["valuation"])
        out["official"] = o
    out["checking"] = _checking(h, F)
    return out


# ───────── 站主：清單與每日摘要 ─────────
def owner_view(limit: int = 200) -> Dict:
    st = current()
    rel = _releases()
    rows = []
    for c, xs in st["items"].items():
        for x in xs:
            vid = value_id(x)
            rows.append({"code": c, "field": x["field"], "label": FIELDS[x["field"]], "rule": x["rule"], "rule_zh": RULES[x["rule"]][0],
                         "period": x["period"], "why": x["why"], "id": vid, "action": x["action"], "released": rel.get(f"{c}|{x['field']}") == vid})
    rows.sort(key=lambda r: (r["action"] != HOLD, r["released"], r["rule"], r["code"]))
    return {"mode": mode(), "at": st["at"], "checked": st["checked"], "counts": {k: {"name": RULES[k][0], "n": n, "action": NOTE if k in st["guard"] else RULES[k][1]}
                                                                                 for k, n in sorted(st["counts"].items())},
            "guard": st["guard"], "n_hold": sum(r["action"] == HOLD and not r["released"] for r in rows), "rows": rows[:limit], "total": len(rows)}


def daily() -> Optional[str]:
    """每天早上核對一次並留紀錄。只有「新的不通過」或「規則異常」才回傳給站主的文字；沒讀到的資料寫成未核對，不寫成通過。"""
    from state_store import store
    import fundamentals as fu
    import official_pack as op
    miss = []
    for name, fn in (("月營收", fu.fetch_monthly_revenue_map), ("估值", fu.fetch_valuation_map), ("損益表", lambda: op.income("2330")),
                     ("資產負債表", lambda: op.balance("2330"))):
        try:
            if not fn():
                miss.append(name)
        except Exception as e:
            logger.warning(f"content_audit daily {name}：{type(e).__name__}")
            miss.append(name)
    v = owner_view(10 ** 6)
    ids = sorted(f"{r['code']}|{r['field']}|{r['id']}" for r in v["rows"] if r["action"] == HOLD and not r["released"])
    old = store.get_meta(DAILY_KEY)
    seen = set((old or {}).get("ids") or []) if isinstance(old, dict) else set()
    new = [r for r in v["rows"] if r["action"] == HOLD and not r["released"] and f"{r['code']}|{r['field']}|{r['id']}" not in seen]
    store.set_meta(DAILY_KEY, {"at": time.time(), "ids": ids[:2000], "checked": v["checked"], "counts": v["counts"], "miss": miss, "guard": v["guard"]})
    logger.info(f"content_audit：核對 {v['checked']}，對不上 {v['n_hold']} 項（{v['mode']}），未核對 {miss or '無'}")
    if not (new or v["guard"] or miss):
        return None
    L = ["數字核對："]
    if new:
        L.append(f"新增 {len(new)} 項對不上，{'畫面先顯示「核對中」' if mode() == 'on' else '目前設定只記錄，畫面照常顯示'}：" + "、".join(f"{r['code']} {r['label']}" for r in new[:8]) + ("…" if len(new) > 8 else ""))
    if v["guard"]:
        L.append("這些規則一次命中太多，先不擋，請看是不是官方改了格式：" + "、".join(RULES[k][0] for k in v["guard"]))
    if miss:
        L.append("今天沒有讀到、未核對：" + "、".join(miss))
    return "\n".join(L + ["詳細在系統工具頁的「數字核對」。"])
