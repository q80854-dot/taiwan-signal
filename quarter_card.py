"""2026-12-29 每季成績單（只有站主看得到；只讀，不改任何策略、選股、評分、風控）。

算什麼
- 只算已結案的訊號，依結案日（台北）歸到哪一季；損益是結案時寫入、已扣成本估計的 pnl_twd。ETF 放空只供研究，不計入（和績效頁同一口徑）。
- 每季報酬＝當季損益 ÷ 當季開始時的追蹤資金（起始資金加上先前各季損益）。追蹤中、還沒結案的部位不計。
- 每筆 R＝損益 ÷ 發出訊號時預設的最大虧損（risk_twd）；平均值的 95% 區間以訊號日為一組重抽（learning._boot_ci）。
- 對照：同一段期間一直持有 0050 的含息報酬，用證交所每日收盤行情逐日連乘；除息日用官方公布的每單位配息。
  期間內少任何一天的官方行情、或配息金額還不能確認，就不給數字。
判讀：結案不到 30 筆＝樣本不足；平均 R 的 95% 區間下緣大於 0，而且累計報酬高於 0050，才算通過；其他一律寫「尚未證實有效」。
"""
import logging
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)
TPE = timezone(timedelta(hours=8))
BENCH = "0050"
MIN_N = 30                 # 和 weekly_review.MIN_N 相同
VERDICTS = {"supported": "通過檢驗", "not_proven": "尚未證實有效", "insufficient": "樣本不足，還不能判斷", "no_bench": "0050 對照資料不足，還不能判斷"}
_lock = threading.Lock()
_mem: Dict = {"t": 0.0, "v": None}


def q_of(day: str) -> str:
    return f"{day[:4]}Q{(int(day[5:7]) + 2) // 3}"


def q_range(q: str) -> Tuple[str, str]:
    y, k = int(q[:4]), int(q[5])
    nxt = datetime(y + (k == 4), 1 if k == 4 else k * 3 + 1, 1)
    return f"{y}-{k * 3 - 2:02d}-01", (nxt - timedelta(days=1)).strftime("%Y-%m-%d")


def quarters(first: str, last: str) -> List[str]:
    out, q = [], q_of(first)
    while q <= q_of(last):
        out.append(q)
        q = f"{int(q[:4]) + (q[5] == '4')}Q{int(q[5]) % 4 + 1}"
    return out


def _rows() -> Tuple[Optional[str], List[Dict]]:
    """(第一個訊號的日期, 已結案的訊號)。讀取失敗丟出例外，不當成沒有交易。"""
    from state_store import store, tpe_date_of
    with store._conn() as c:
        f = c.execute("SELECT MIN(generated_at) AS a FROM signals").fetchone()
        got = [dict(r) for r in c.execute("SELECT code, direction, generated_at, closed_at, pnl_twd, risk_twd FROM signals "
                                          "WHERE status='closed' AND pnl_twd IS NOT NULL").fetchall()]
    out = []
    for r in got:
        if r["direction"] == "sell" and str(r["code"] or "").startswith("00"):
            continue
        risk = float(r["risk_twd"] or 0)
        out.append({"day": tpe_date_of(r["closed_at"]) if r["closed_at"] else "", "bar_date": tpe_date_of(r["generated_at"]) if r["generated_at"] else "",
                    "pnl": float(r["pnl_twd"]), "r_multiple": float(r["pnl_twd"]) / risk if risk > 0 else None})
    a = (dict(f) if f else {}).get("a")
    return (tpe_date_of(a) if a else None), out


def _bench(first: str) -> Tuple[List[str], List]:
    """(交易日, 0050 每天相對前一天的含息倍數)，從 first 的前一個交易日到最近一個有存檔的日子。倍數 None＝缺資料；"div"＝配息金額還不能確認。"""
    import market_history
    import official_bars
    import price_ranks
    since = (datetime.strptime(first, "%Y-%m-%d") - timedelta(days=30)).strftime("%Y-%m-%d")
    bars, days = official_bars.load({"TSE": [BENCH]}, since)
    if not days.get("TSE"):
        return [], []
    last = max(days["TSE"])
    if last < first:
        return [], []
    span = (datetime.strptime(last, "%Y-%m-%d") - datetime.strptime(first, "%Y-%m-%d")).days
    axis = [d for d in ([last] + market_history.prev_days(last, span + 15))[::-1]]
    base = [d for d in axis if d < first]
    if not base:
        return [], []
    axis = axis[len(base) - 1:]
    B = [((bars.get("TSE") or {}).get(BENCH) or {}).get(d) for d in axis]
    cents = lambda x: None if x is None else int(round(x * 100))
    ref = [None if b is None else b.ref if isinstance(b.ref, str) or b.ref is None else cents(b.ref) for b in B]
    need = [d for d, x in zip(axis, ref) if x == "x"]
    cash = price_ranks._cash({BENCH: need}, price_ranks.ex_kept()) if need else {}
    return axis, price_ranks._etf_fac([cents(b.close) if b else None for b in B], [(b.volume or 0) if b else 0 for b in B], ref,
                                      [b is not None for b in B], [cash.get((BENCH, d)) for d in axis])


def _bench_ret(axis: List[str], fac: List, a: str, b: str) -> Dict:
    """a～b 這段期間（含頭尾）持有 0050 的含息報酬；基準是 a 前一個交易日收盤。"""
    if not axis or axis[0] >= a:
        return {"pct": None, "why": "官方行情還沒補到這一段"}
    i0, i1 = max(i for i, d in enumerate(axis) if d < a), max(i for i, d in enumerate(axis) if d <= b)
    w = fac[i0 + 1:i1 + 1]
    if not w:
        return {"pct": None, "why": "這一段還沒有官方行情"}
    if None in w:
        return {"pct": None, "why": "這一段的官方行情不完整"}
    if "div" in w:
        return {"pct": None, "why": "配息金額還沒確認"}
    p = 1.0
    for f in w:
        p *= f
    return {"pct": round((p - 1) * 100, 2), "from": axis[i0], "to": axis[i1]}


def build(now: Optional[datetime] = None) -> Dict:
    from config import ACCOUNT_BALANCE_TWD
    import learning
    today = (now or datetime.now(TPE)).strftime("%Y-%m-%d")
    first, rows = _rows()
    out: Dict = {"asof": today, "first": first, "quarters": [], "total": None, "capital": float(ACCOUNT_BALANCE_TWD)}
    if not first:
        return out
    try:
        axis, fac = _bench(first)
    except Exception as e:
        logger.warning(f"quarter_card 0050：{type(e).__name__}: {e}")
        axis, fac = [], []
    avg = lambda xs: round(sum(xs) / len(xs), 3) if xs else None
    bal = float(ACCOUNT_BALANCE_TWD)
    dated = [r for r in rows if r["day"]]
    for q in quarters(first, today):
        a, b = q_range(q)
        a = max(a, first)
        w = [r for r in dated if a <= r["day"] <= b]
        pnl = sum(r["pnl"] for r in w)
        out["quarters"].append({"q": q, "from": a, "to": min(b, today), "open": b >= today, "n": len(w), "wins": sum(r["pnl"] > 0 for r in w),
                                "avg_r": avg([r["r_multiple"] for r in w if r["r_multiple"] is not None]), "pnl": round(pnl),
                                "ret": round(pnl / bal * 100, 2) if bal > 0 else None, "bench": _bench_ret(axis, fac, a, b)})
        bal += pnl
    R = [r for r in rows if r["r_multiple"] is not None and r["bar_date"]]
    mean, lo, hi = learning._boot_ci(R)
    ret, bench = round((bal / float(ACCOUNT_BALANCE_TWD) - 1) * 100, 2), _bench_ret(axis, fac, first, today)
    if len(R) < MIN_N or lo is None:
        v = "insufficient"
    elif lo <= 0:
        v = "not_proven"
    elif bench["pct"] is None:
        v = "no_bench"
    else:
        v = "supported" if ret > bench["pct"] else "not_proven"
    out["total"] = {"n": len(rows), "r_n": len(R), "avg_r": mean, "lo": lo, "hi": hi, "ret": ret, "bench": bench, "undated": len(rows) - len(dated),
                    "verdict": v, "verdict_zh": VERDICTS[v], "min_n": MIN_N}
    return out


def snapshot() -> Dict:
    with _lock:
        if _mem["v"] is not None and time.time() - _mem["t"] < 600:
            return _mem["v"]
    v = build()
    with _lock:
        _mem.update(t=time.time(), v=v)
    return v


def line(r: Dict, prev_q: Optional[str]) -> Optional[str]:
    """每週摘要裡的一行：剛結束一季時才寫。"""
    done = [x for x in r.get("quarters") or [] if not x["open"]]
    if not done or not r.get("total") or done[-1]["q"] == prev_q:
        return None
    x, t, b = done[-1], r["total"], done[-1]["bench"]["pct"]
    return (f"{x['q']} 成績單：結案 {x['n']} 筆，報酬 {x['ret']:+.2f}%，同期 0050 含息 " + ("—" if b is None else f"{b:+.2f}%")
            + f"。整體判讀：{t['verdict_zh']}。")


def _reset_for_test() -> None:
    with _lock:
        _mem.update(t=0.0, v=None)
