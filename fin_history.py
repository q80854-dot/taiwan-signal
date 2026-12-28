"""財報與營收歷史（2026-12-28，站主：個股研究要能一次查完，內容要正確）。

· 只給畫面顯示。讀寫自己的資料表（statement_quarterly）與既有的顯示用表（revenue_monthly）；
  掃描、評分、訊號都不讀這裡，也不會寫進 monthly_revenue_history、quarterly_margin_snapshot（那兩張會影響選股）。
· 官方損益表每次只給「今年累計」的最新一季。這裡每季存一份，單季＝相鄰兩季累計相減；缺上一季就留空，不推估。
· 金額一律千元（官方原單位），比率一律百分比。算不出來的回 None，由畫面顯示「—」。
"""
import logging
from typing import Dict, Iterable, List, Optional, Tuple

logger = logging.getLogger(__name__)

INC = ("revenue", "cost", "gross", "opex", "op", "nonop", "pretax", "tax", "net", "net_parent", "eps",
       "interest", "other_income", "provision", "ins_reserve", "oci")      # 前四個是金融業的損益科目（industry_view.py），其他綜合損益各業都有
BAL = ("assets", "liabilities", "equity", "equity_parent", "current_assets", "current_liabilities", "bvps")
_ready_for = None


# ───────── 小工具 ─────────
def shift(period: str, months: int) -> str:
    k = int(period[:4]) * 12 + int(period[5:7]) - 1 + months
    return f"{k // 12}-{k % 12 + 1:02d}"


def pct(a, b) -> Optional[float]:
    """增減率。基期 0 或負數沒有意義（官方會照樣給出正負號容易誤解的數字）→ None。"""
    if a is None or b is None or b <= 0:
        return None
    return round((a - b) / b * 100, 2)


def ratio(a, b, nd: int = 2) -> Optional[float]:
    if a is None or b is None or b <= 0:
        return None
    return round(a / b * 100, nd)


# ───────── 月營收 ─────────
def revenue_view(amounts: Iterable[Dict], pcts: Iterable[Dict] = (), months: int = 36) -> Dict:
    """amounts：market_history.revenue_series()（千元）；pcts：既有的年增、月增歷史（只有百分比，補金額還沒有的月份）。
    回傳 {months（舊到新）, ttm, years, from}。"""
    A = {r["period"]: r for r in amounts or [] if r.get("revenue") is not None}
    P = {r["period"]: r for r in pcts or [] if r.get("period")}
    keys = sorted(set(A) | set(P))
    if not keys:
        return {"months": [], "ttm": None, "years": [], "from": None}
    out, last = [], keys[-1]
    k = max(keys[0], shift(last, 1 - months))
    while k <= last:
        a, p = A.get(k) or {}, P.get(k) or {}
        rev = a.get("revenue")
        pm = a.get("revenue_pm") if a.get("revenue_pm") is not None else (A.get(shift(k, -1)) or {}).get("revenue")
        ly = a.get("revenue_ly") if a.get("revenue_ly") is not None else (A.get(shift(k, -12)) or {}).get("revenue")
        cum = a.get("cum_revenue")
        cly = a.get("cum_revenue_ly") if a.get("cum_revenue_ly") is not None else (A.get(shift(k, -12)) or {}).get("cum_revenue")
        # 有金額就用金額算；金額還沒存到的月份才用官方當時公布的百分比。基期 0 或負：不給百分比，另外標明
        base = lambda b: rev is not None and b is not None and b <= 0
        out.append({"period": k, "revenue": rev, "cum": cum,
                    "mom": pct(rev, pm) if rev is not None and pm is not None else p.get("mom_pct"),
                    "yoy": pct(rev, ly) if rev is not None and ly is not None else p.get("yoy_pct"),
                    "cum_yoy": pct(cum, cly), "ly": ly,
                    "note": "ly_neg" if base(ly) else "pm_neg" if base(pm) else None})
        k = shift(k, 1)
    ttm = _ttm(A, last)
    return {"months": out, "ttm": ttm, "years": _years(A, last), "from": out[0]["period"]}


def _ttm_at(A: Dict[str, Dict], k: str) -> Optional[int]:
    """近 12 個月合計＝今年累計＋去年全年−去年同期累計；去年全年還沒有就改用 12 個月都齊的逐月相加。"""
    a = A.get(k) or {}
    cum = a.get("cum_revenue")
    if cum is not None:
        if k.endswith("-12"):
            return cum
        full = (A.get(f"{int(k[:4]) - 1}-12") or {}).get("cum_revenue")
        cly = a.get("cum_revenue_ly") if a.get("cum_revenue_ly") is not None else (A.get(shift(k, -12)) or {}).get("cum_revenue")
        if full is not None and cly is not None:
            return cum + full - cly
    m = [(A.get(shift(k, -i)) or {}).get("revenue") for i in range(12)]
    return None if None in m else sum(m)


def _ttm(A: Dict[str, Dict], last: str) -> Optional[Dict]:
    v = _ttm_at(A, last)
    if v is None:
        return None
    return {"to": last, "from": shift(last, -11), "revenue": v, "yoy": pct(v, _ttm_at(A, shift(last, -12)))}


def _years(A: Dict[str, Dict], last: str) -> List[Dict]:
    """年營收（新到舊）。12 月的累計就是全年；今年還沒結束的列「1～N 月累計」。"""
    def full(y: int) -> Optional[int]:
        c = (A.get(f"{y}-12") or {}).get("cum_revenue")
        if c is None:
            c = (A.get(f"{y + 1}-12") or {}).get("cum_revenue_ly")
        if c is None:
            m = [(A.get(f"{y}-{i:02d}") or {}).get("revenue") for i in range(1, 13)]
            c = None if None in m else sum(m)
        return c
    out, y0, a = [], int(last[:4]), A.get(last) or {}
    if not last.endswith("-12") and a.get("cum_revenue") is not None:
        cly = a.get("cum_revenue_ly") if a.get("cum_revenue_ly") is not None else (A.get(shift(last, -12)) or {}).get("cum_revenue")
        out.append({"year": y0, "months": int(last[5:7]), "revenue": a["cum_revenue"], "yoy": pct(a["cum_revenue"], cly)})
    for y in range(y0 if last.endswith("-12") else y0 - 1, y0 - 11, -1):
        v = full(y)
        if v is None:
            break
        out.append({"year": y, "months": 12, "revenue": v, "yoy": pct(v, full(y - 1))})
    return out


BACKFILL_PERIODS, BACKFILL_PER_NIGHT, BACKFILL_MIN_ROWS, BACKFILL_META = 24, 2, 1500, "revenue_backfill"


def revenue_backfill(per_night: int = BACKFILL_PER_NIGHT, gap: float = 6.0) -> Dict:
    """用公開資訊觀測站的月營收彙總表（既有抓取函式，誠實標示身分）把金額往前補。一期檔案同時帶上月與去年同月，
    補 24 期就有 36 個月。同一期失敗 3 次就不再試。REVENUE_BACKFILL=0 可關閉。"""
    import os
    import time
    import fundamentals as fu
    import market_history as mh
    from state_store import store
    if (os.environ.get("REVENUE_BACKFILL") or "1").strip() == "0":
        return {"off": True}
    last = _roc_to_period(fu.expected_revenue_period(mh._now()))
    want = [shift(last, -i) for i in range(1, BACKFILL_PERIODS + 1)]
    mh.ensure_tables()
    with store._conn() as conn:
        have = {r["period"]: r["n"] for r in conn.execute(
            f"SELECT period, COUNT(*) AS n FROM revenue_monthly WHERE own=1 AND period IN ({','.join('?' * len(want))}) GROUP BY period", tuple(want)).fetchall()}
    st = store.get_meta(BACKFILL_META)
    fails = dict((st or {}).get("fails") or {}) if isinstance(st, dict) else {}
    todo = [p for p in want if have.get(p, 0) < BACKFILL_MIN_ROWS and fails.get(p, 0) < 3][:per_night]
    done, left = [], sum(have.get(p, 0) < BACKFILL_MIN_ROWS for p in want)
    for i, p in enumerate(todo):
        if i:
            time.sleep(gap)
        rows = fu._fetch_mops_period(f"{int(p[:4]) - 1911}{p[5:]}")
        if time.time() < fu._MOPS_BLOCK["until"]:
            return {"done": done, "left": left - len(done), "blocked": True}      # 被站方擋下：不算這一期的失敗，冷卻完再試
        if len(rows) < BACKFILL_MIN_ROWS:                                          # 只有一個市場或格式變了：不存半份
            fails[p] = fails.get(p, 0) + 1
            store.set_meta(BACKFILL_META, {"fails": fails})
            continue
        mh.save_revenue(rows)
        with store._conn() as conn:                                               # 存檔失敗只會記 log：回頭數一次，真的進資料庫才算完成
            n = conn.execute("SELECT COUNT(*) AS n FROM revenue_monthly WHERE own=1 AND period=?", (p,)).fetchone()["n"]
        if n >= BACKFILL_MIN_ROWS:
            done.append(p)
        else:
            logger.warning(f"revenue_backfill {p}：抓到 {len(rows)} 列，資料庫只有 {n} 列，下次再補")
    return {"done": done, "left": left - len(done)}


def _roc_to_period(p: str) -> str:
    return f"{int(p[:-2]) + 1911}-{p[-2:]}"


# ───────── 逐季財報 ─────────
def ensure_table():
    global _ready_for
    import market_history as mh
    k = mh._db_key()
    if _ready_for == k:
        return
    from state_store import store
    f = ",".join(f"{c} DOUBLE PRECISION" for c in (*INC, *BAL))
    with store._conn() as conn:
        conn.executescript(f"""
        CREATE TABLE IF NOT EXISTS statement_quarterly (
            code TEXT NOT NULL, period TEXT NOT NULL, kind TEXT, {f}, updated_at TEXT,
            PRIMARY KEY (code, period)
        );
        """)
    _ready_for = k


def _save(rows: Dict[Tuple[str, str], Dict], cols: Tuple[str, ...]) -> int:
    """只寫有變動的列；這次沒有值的欄位不會把已存的值清掉（損益表與資產負債表分兩次寫進同一列）。"""
    ensure_table()
    import market_history as mh
    from state_store import store
    same = lambda a, b: a is None or (b is not None and abs(a - b) <= 1e-6 * max(1.0, abs(a)))
    with store._conn() as conn:
        ps = sorted({p for _, p in rows})
        have = {(r["code"], r["period"]): r for r in conn.execute(
            f"SELECT code,period,{','.join(cols)} FROM statement_quarterly WHERE period IN ({','.join('?' * len(ps))})", tuple(ps)).fetchall()}
        now = mh._now().strftime("%Y-%m-%d %H:%M:%S")
        todo = [(c, p, v.get("kind"), *(v.get(x) for x in cols), now) for (c, p), v in sorted(rows.items())
                if (c, p) not in have or not all(same(v.get(x), have[(c, p)][x]) for x in cols)]
        n = 4 + len(cols)
        one = "(" + ",".join("?" * n) + ")"
        sets = ",".join(f"{x}=COALESCE(excluded.{x},statement_quarterly.{x})" for x in ("kind", *cols)) + ",updated_at=excluded.updated_at"
        step = 900 // n
        for i in range(0, len(todo), step):
            part = todo[i:i + step]
            conn.execute(f"INSERT INTO statement_quarterly (code,period,kind,{','.join(cols)},updated_at) VALUES {','.join([one] * len(part))} "
                         f"ON CONFLICT (code,period) DO UPDATE SET {sets}", tuple(x for r in part for x in r))
    return len(todo)


def save(table: str, parsed: Dict[str, Dict]) -> None:
    """official_pack 每次抓到新的官方財報時呼叫。parsed：{代號: {period, kind, 欄位…}}；沿用舊資料的列不要傳進來。"""
    cols = INC if table == "income" else BAL
    rows = {(c, v["period"]): v for c, v in (parsed or {}).items() if v.get("period")}
    if not rows:
        return
    import market_history as mh
    sig = hash(frozenset((k, tuple(v.get(x) for x in cols)) for k, v in rows.items()))
    mh._bg(f"fh_{table}", lambda: mh._once(f"stmt:{table}", sig, lambda: _save(rows, cols)))


def _stored(code: str) -> Dict[str, Dict]:
    ensure_table()
    from state_store import store
    with store._conn() as conn:
        rows = conn.execute(f"SELECT period,kind,{','.join((*INC, *BAL))} FROM statement_quarterly WHERE code=? ORDER BY period", (str(code),)).fetchall()
    return {r["period"]: dict(r) for r in rows}


def latest_cumulative(codes: Iterable[str], limit: int = 60) -> Dict[str, Dict]:
    """同業比較用：這幾檔各自最新一季的今年累計 {代號: {period, eps, revenue, gross}}。一次查完，不逐檔查。"""
    cs = sorted({str(c) for c in codes if c})[:limit]
    if not cs:
        return {}
    ensure_table()
    from state_store import store
    with store._conn() as conn:
        rows = conn.execute(f"SELECT code,period,eps,revenue,gross FROM statement_quarterly WHERE code IN ({','.join('?' * len(cs))}) "
                            "AND (eps IS NOT NULL OR revenue IS NOT NULL) ORDER BY period", tuple(cs)).fetchall()
    return {r["code"]: dict(r) for r in rows}                       # 由舊到新，後面的蓋掉前面的


def latest_periods(n: int = 2) -> List[Dict]:
    """全市場最近 n 季的今年累計（代號、季別、營收、毛利、營業利益、每股盈餘）。雷達名單用，一次查完。"""
    ensure_table()
    from state_store import store
    with store._conn() as conn:
        ps = [r["period"] for r in conn.execute("SELECT DISTINCT period FROM statement_quarterly ORDER BY period DESC LIMIT ?", (int(n),)).fetchall()]
        return [dict(r) for r in conn.execute(f"SELECT code,period,revenue,gross,op,eps FROM statement_quarterly WHERE period IN ({','.join('?' * len(ps))})",
                                              tuple(ps)).fetchall()] if ps else []


def brief(code: str) -> Dict:
    """雷達側欄用：近 24 個月營收、近 8 季獲利、估值區間。全部是站內存好的官方資料；某一塊讀不到就是 None。"""
    import market_history as mh
    from config import YIELD_ANOMALY_PCT
    from state_store import store
    out = {}
    for k, fn in (("revenue", lambda: revenue_view(mh.revenue_series(code, 48), store.get_monthly_revenue_series(code, 24), 24)),
                  ("quarters", lambda: quarters(code, 8)),
                  ("valuation", lambda: valuation_view(mh.valuation_series(code), YIELD_ANOMALY_PCT))):
        try:
            out[k] = fn()
        except Exception as e:
            logger.warning(f"brief {k} {code}: {type(e).__name__}")
            out[k] = None
    return out


def _snapshots(code: str) -> Dict[str, Dict]:
    """既有的季度快照（只讀）：這張表比本模組早開始存，可補幾季的營收、毛利、營業利益、淨利累計。
    上市與上櫃（代號@OTC）各有一份，只選較新的那份，不混用：兩邊口徑或重編不同時，相減會算錯。"""
    from state_store import store
    best: Dict[str, Dict] = {}
    for key in (code, f"{code}@OTC"):
        with store._conn() as conn:
            rows = conn.execute("SELECT period,cum_revenue,cum_gross_profit,cum_operating_income,cum_net_income "
                                "FROM quarterly_margin_snapshot WHERE code=?", (key,)).fetchall()
        out = {}
        for r in rows:
            y, _, q = str(r["period"]).partition("Q")
            if y.isdigit() and q in ("1", "2", "3", "4") and r["cum_revenue"] is not None:
                out.setdefault(f"{int(y) + 1911}Q{q}", {"revenue": r["cum_revenue"], "gross": r["cum_gross_profit"],
                                                       "op": r["cum_operating_income"], "net": r["cum_net_income"]})
        if out and (not best or max(out) > max(best)):
            best = out
    return best


def _pq(p: str, n: int) -> str:
    k = int(p[:4]) * 4 + int(p[5]) - 1 + n
    return f"{k // 4}Q{k % 4 + 1}"


def _same_shares(*rows: Dict) -> bool:
    """這幾期的加權平均股數（母公司淨利÷每股盈餘）是否相近。增資、減資後分母變了，每股盈餘不能直接相加減；
    看不出股數（沒有淨利）也當成不能算。每股盈餘只到分，數字小時要放寬進位誤差。"""
    v = []
    for r in rows:
        e, p = r.get("eps"), r.get("net_parent") if r.get("net_parent") is not None else r.get("net")
        if e is None or p is None:
            return False
        if abs(e) >= 0.05:                                # 接近 0 時推不出股數，對加減結果的影響也只有幾分錢
            if p / e <= 0:
                return False
            v.append((p / e, 0.005 / abs(e)))
    return all(abs(a / b - 1) <= 0.02 + ea + eb for i, (a, ea) in enumerate(v) for b, eb in v[i + 1:])


def quarter_view(cum: Dict[str, Dict], n: int = 12) -> Dict:
    """cum：{季別: 年初到該季的累計}。回傳單季列（舊到新）、每股盈餘近四季、年度。缺上一季的累計，那一季的單季就留空。"""
    ks = sorted(cum)
    if not ks:
        return {"quarters": [], "eps_ttm": None, "years": []}
    flow = INC
    single: Dict[str, Dict] = {}
    for p in ks:
        c, prev = cum[p], cum.get(_pq(p, -1)) or {}
        one = p.endswith("Q1")
        single[p] = {f: (c.get(f) if one else None if c.get(f) is None or prev.get(f) is None else round(c[f] - prev[f], 2)) for f in flow}
        if not one and single[p]["eps"] is not None and not _same_shares(c, prev):
            single[p].update(eps=None, eps_note="shares")
    out, k = [], max(ks[0], _pq(ks[-1], 1 - n))
    while k <= ks[-1]:
        s, c, ly = single.get(k) or {}, cum.get(k) or {}, single.get(_pq(k, -4)) or {}
        rev = s.get("revenue")
        ta = c.get("assets")
        # 分子分母要同一個口徑：母公司淨利配母公司權益。只有兩邊都沒有母公司數字（沒有子公司的個別報表）才用合併數字
        np_c, eq = c.get("net_parent"), c.get("equity_parent")
        if np_c is None and eq is None:
            np_c, eq = c.get("net"), c.get("equity")
        out.append({"period": k, **{f: s.get(f) for f in flow}, "eps_note": s.get("eps_note"),
                    "gm": ratio(s.get("gross"), rev), "om": ratio(s.get("op"), rev), "nm": ratio(s.get("net"), rev),
                    "rev_yoy": pct(rev, ly.get("revenue")), "np_yoy": pct(s.get("net_parent"), ly.get("net_parent")),
                    "cum": {f: c.get(f) for f in ("revenue", "net", "net_parent", "eps")},
                    "gm_ytd": ratio(c.get("gross"), c.get("revenue")), "om_ytd": ratio(c.get("op"), c.get("revenue")),
                    "debt": ratio(c.get("liabilities"), ta), "current": ratio(c.get("current_assets"), c.get("current_liabilities")),
                    "bvps": c.get("bvps"), "assets": ta, "equity": c.get("equity"),
                    # 今年累計、沒有換算成一年；權益 0 或負數不算
                    "roe_ytd": ratio(np_c, eq), "roa_ytd": ratio(c.get("net"), ta)})
        k = _pq(k, 1)
    return {"quarters": out, "eps_ttm": _eps_ttm(cum, next((p for p in reversed(ks) if cum[p].get("eps") is not None), ks[-1])),      # 資產負債表常比損益表早一步到，不能因此把已有的盈餘清空
            "years": _fin_years(cum)}


def _eps_ttm(cum: Dict[str, Dict], p: str) -> Optional[Dict]:
    e = lambda q: (cum.get(q) or {}).get("eps")
    if e(p) is None:
        return None
    if p.endswith("Q4"):
        return {"to": p, "value": e(p)}
    kf, kl = f"{int(p[:4]) - 1}Q4", _pq(p, -4)
    full, ly = e(kf), e(kl)
    return None if full is None or ly is None or not _same_shares(cum[p], cum[kf], cum[kl]) else {"to": p, "value": round(e(p) + full - ly, 2)}


def _fin_years(cum: Dict[str, Dict]) -> List[Dict]:
    """年度（新到舊）：第 4 季的累計就是全年。"""
    out = []
    for p in sorted((x for x in cum if x.endswith("Q4")), reverse=True):
        c, ly = cum[p], cum.get(f"{int(p[:4]) - 1}Q4") or {}
        out.append({"year": int(p[:4]), **{f: c.get(f) for f in INC}, "gm": ratio(c.get("gross"), c.get("revenue")),
                    "om": ratio(c.get("op"), c.get("revenue")), "nm": ratio(c.get("net"), c.get("revenue")),
                    "roe": ratio(c.get("net_parent"), c.get("equity_parent")), "rev_yoy": pct(c.get("revenue"), ly.get("revenue"))})
    return out


def quarters(code: str, n: int = 12) -> Dict:
    """單檔逐季資料。本模組的存檔優先，沒有的季度才用既有快照補。"""
    mine, snap = _stored(code), _snapshots(code)
    cum = {p: dict(v) for p, v in snap.items()}
    for p, v in mine.items():
        cum[p] = {**cum.get(p, {}), **{k: x for k, x in v.items() if x is not None}}
    out = quarter_view(cum, n)
    out["since"] = min(mine) if mine else None
    return out


# ───────── 估值歷史 ─────────
MIN_PCTILE_DAYS = 120


def valuation_view(rows: List[Dict], cap: float) -> Optional[Dict]:
    """rows：market_history.valuation_series()。最低、中位、最高與目前位置；有效天數不到 120 天不給百分位。
    cap：殖利率上限（超過的是待核對值，不列入）。"""
    import statistics
    if len(rows or []) < 2:
        return None
    out = {"from": rows[0]["d"], "to": rows[-1]["d"], "n": len(rows)}
    for f, ok in (("pe", lambda v: v > 0), ("pb", lambda v: v > 0), ("yield_pct", lambda v: 0 <= v <= cap)):
        v = [r[f] for r in rows if r.get(f) is not None and ok(r[f])]
        cur = rows[-1].get(f)
        cur = cur if cur is not None and ok(cur) else None
        out[f] = None if len(v) < 2 else {
            "min": round(min(v), 2), "median": round(statistics.median(v), 2), "max": round(max(v), 2), "cur": cur, "n": len(v),
            "pctile": round(sum(x < cur for x in v) / len(v) * 100) if cur is not None and len(v) >= MIN_PCTILE_DAYS else None}
    return out if any(out[f] for f in ("pe", "pb", "yield_pct")) else None
