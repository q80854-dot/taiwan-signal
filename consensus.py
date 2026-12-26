"""5 次掃描「08:20 綜合定案」：每檔候選在同一交易時段各次掃描的分數統計、掃描間一致性、候選間報酬相關。

★ 2026-11-30 使用者決定：一天 5 次掃描要「用分析的方式算出來，不是隨機亂湊」；08:20 綜合定案；
要更完整的計算，包含相關分析；每項依據要有出處、計算過程要留存。
設計與逐項出處：docs/design/SESSION_CONSENSUS_0820_1130.md。

本模組只做計算與留存，不決定上限、資金、風險（那些仍由 scanner 既有流程處理）。所有函式不依賴 scipy
（正式環境未安裝）：t 分位數取自 Student t 分布表的標準值。
"""
import json
import logging
import math
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

# 一次掃描中「通過該檔本身的品質關卡」的定義：沒有被以下任何一關刷掉。
# 同產業去重、相關群組上限、名額、資金是「組合層級」的取捨，不代表這檔本身不合格，所以算合格。
NOT_QUALIFIED = {"active_dup", "market_stop", "fund_block", "short_block", "chip_below", "quality_below",
                 "fund_below", "risk_gate_skip"}

# Student t 分布單尾分位數 t_{p, df}（標準表值，如 NIST/SEMATECH e-Handbook of Statistical Methods, Table 1.3.6.7.2；
# 原始分布：Student (1908), Biometrika 6(1), 1–25）。df > 10 時用 10 的值（偏保守的近似差異 < 0.03）。
_T_TABLE = {
    0.90: [3.078, 1.886, 1.638, 1.533, 1.476, 1.440, 1.415, 1.397, 1.383, 1.372],
    0.95: [6.314, 2.920, 2.353, 2.132, 2.015, 1.943, 1.895, 1.860, 1.833, 1.812],
}


def t_quantile(conf: float, df: int) -> Optional[float]:
    tab = _T_TABLE.get(round(conf, 2))
    if tab is None or df < 1:
        return None
    return tab[min(df, len(tab)) - 1]


def ticker_stats(scores: List[float], order: List[int], conf: float = 0.90) -> Dict:
    """scores：該檔在各次「合格」掃描的排序分數；order：對應的掃描序號（1..m），用來算趨勢斜率。"""
    k = len(scores)
    out = {"k": k, "mean": None, "sd": None, "se": None, "t": None, "lcb": None, "slope": None}
    if k == 0:
        return out
    mean = sum(scores) / k
    out["mean"] = round(mean, 3)
    if k >= 2:
        sd = math.sqrt(sum((x - mean) ** 2 for x in scores) / (k - 1))      # 樣本標準差（n−1）
        se = sd / math.sqrt(k)
        t = t_quantile(conf, k - 1)
        out.update({"sd": round(sd, 3), "se": round(se, 3), "t": t,
                    "lcb": round(mean - t * se, 3) if t is not None else None})
        xs = order
        xm = sum(xs) / k
        sxx = sum((x - xm) ** 2 for x in xs)
        if sxx > 0:                                                         # 最小平方斜率（分／次）
            out["slope"] = round(sum((x - xm) * (y - mean) for x, y in zip(xs, scores)) / sxx, 3)
    return out


def _ranks(vals: List[float]) -> List[float]:
    """平均名次（同分取平均），由小到大 1..n。"""
    idx = sorted(range(len(vals)), key=lambda i: vals[i])
    r = [0.0] * len(vals)
    i = 0
    while i < len(idx):
        j = i
        while j + 1 < len(idx) and vals[idx[j + 1]] == vals[idx[i]]:
            j += 1
        for t in range(i, j + 1):
            r[idx[t]] = (i + j) / 2 + 1
        i = j + 1
    return r


def spearman(a: List[float], b: List[float]) -> Optional[float]:
    """Spearman 等級相關（Spearman 1904）＝名次的 Pearson 相關（同分用平均名次）。"""
    if len(a) != len(b) or len(a) < 3:
        return None
    return pearson(_ranks(a), _ranks(b))


def pearson(a: List[float], b: List[float]) -> Optional[float]:
    """Pearson 積差相關（Pearson 1895）。"""
    n = len(a)
    if n != len(b) or n < 3:
        return None
    ma, mb = sum(a) / n, sum(b) / n
    sa = math.sqrt(sum((x - ma) ** 2 for x in a))
    sb = math.sqrt(sum((y - mb) ** 2 for y in b))
    if sa == 0 or sb == 0:
        return None
    return sum((x - ma) * (y - mb) for x, y in zip(a, b)) / (sa * sb)


def kendall_w(matrix: List[List[float]]) -> Optional[float]:
    """Kendall 和諧係數 W（Kendall & Babington Smith 1939）。matrix[j][i]＝第 j 次掃描對第 i 檔的分數；
    每次掃描內轉成名次後 W ＝ 12S ／ [m²(n³ − n)]（未做同分校正，同分多時略為低估）。"""
    m = len(matrix)
    if m < 2:
        return None
    n = len(matrix[0])
    if n < 3 or any(len(row) != n for row in matrix):
        return None
    R = [0.0] * n
    for row in matrix:
        for i, r in enumerate(_ranks(row)):
            R[i] += r
    rbar = sum(R) / n
    S = sum((x - rbar) ** 2 for x in R)
    return round(12 * S / (m * m * (n ** 3 - n)), 4)


def log_returns(closes_by_date: Dict[str, float]) -> Dict[str, float]:
    ds = sorted(d for d, v in closes_by_date.items() if v and v > 0)
    return {ds[i]: math.log(closes_by_date[ds[i]] / closes_by_date[ds[i - 1]]) for i in range(1, len(ds))}


def return_corr(ra: Dict[str, float], rb: Dict[str, float], min_overlap: int = 40) -> Optional[float]:
    common = sorted(set(ra) & set(rb))
    if len(common) < min_overlap:
        return None
    return pearson([ra[d] for d in common], [rb[d] for d in common])


def corr_check(ra: Optional[Dict], rb: Optional[Dict], min_overlap: int = 40) -> Tuple[Optional[float], Optional[str], int]:
    """★ 2026-12-26 S09：回傳 (相關係數, 無法評估的原因, 共同天數)。係數與 return_corr 完全相同；原因只供揭露，不影響挑選。
    not_loaded＝沒有載入報酬（例如候選排在 60 檔之後）；no_data＝載入了但沒有日線；short_overlap＝共同天數不足；
    zero_variance＝其中一檔報酬沒有變動。"""
    if ra is None or rb is None:
        return None, "not_loaded", 0
    if not ra or not rb:
        return None, "no_data", 0
    n = len(set(ra) & set(rb))
    c = return_corr(ra, rb, min_overlap)
    return c, (None if c is not None else "short_overlap" if n < min_overlap else "zero_variance"), n


def effective_n(n: int, mean_rho: Optional[float]) -> Optional[float]:
    """有效獨立部位數 n ／ [1 ＋ (n − 1)·ρ̄]：由等權組合變異數 σ²[1/n ＋ (1 − 1/n)ρ̄] 推得
    （Elton, Gruber, Brown & Goetzmann, Modern Portfolio Theory and Investment Analysis）。"""
    if n <= 0 or mean_rho is None:
        return None
    d = 1 + (n - 1) * mean_rho
    return round(n / d, 2) if d > 0 else None


def decide(slot_rows: Dict[str, Dict[str, Dict]], slots_done: List[str], final_slot: str,
           final_qualified: List[Dict], returns: Dict[str, Dict[str, float]], held_returns: Dict[str, Dict[str, float]],
           cfg: Dict) -> Tuple[List[Dict], List[Dict], Dict]:
    """綜合定案。

    slot_rows：{slot: {ticker: {"status":..., "rank_score":...}}}（含 final_slot）
    slots_done：這個交易時段已完成的掃描（依時間順序）
    final_qualified：最後一次掃描（08:20）通過全部篩選、已排序好的訊號 dict（含 rank_score 可由 score−chase_pen 得）
    returns：候選代號 → {日期: 日對數報酬}；held_returns：既有持倉代號 → 同格式
    回傳 (入選訊號依穩健分數排序、未截上限, 每檔紀錄, 摘要)。上限與資金由呼叫端處理。"""
    m = len(slots_done)
    min_k = max(int(cfg.get("min_scans", 3)), math.ceil(float(cfg.get("min_ratio", 0.6)) * m))
    conf = float(cfg.get("conf", 0.90))
    order = {s: i + 1 for i, s in enumerate(slots_done)}
    final_by = {s.get("ticker"): s for s in final_qualified}
    tickers = set()
    for rows in slot_rows.values():
        tickers |= set(rows)
    records = []
    for tk in sorted(tickers):
        sc, od, per = [], [], {}
        for s in slots_done:
            r = (slot_rows.get(s) or {}).get(tk)
            q = bool(r) and r.get("status") not in NOT_QUALIFIED and r.get("rank_score") is not None
            per[s] = {"q": q, "score": (r or {}).get("rank_score"), "status": (r or {}).get("status")}
            if q:
                sc.append(float(r["rank_score"]))
                od.append(order[s])
        st = ticker_stats(sc, od, conf)
        final_ok = tk in final_by
        reason = None
        if not final_ok:
            reason = "final_not_qualified"
        elif st["k"] < min_k:
            reason = "too_few_scans"
        elif st["lcb"] is None:
            reason = "no_lcb"
        records.append({"ticker": tk, "per_scan": per, **st, "min_k": min_k, "final_ok": final_ok,
                        "eligible": reason is None, "reason": reason})
    elig = sorted([r for r in records if r["eligible"]], key=lambda r: (-r["lcb"], -(r["mean"] or 0), r["ticker"]))
    # 貪婪去相關：依穩健分數逐檔考慮，與已入選或既有持倉相關 > corr_max 就跳過
    corr_max = float(cfg.get("corr_max", 0.7))
    min_ov = int(cfg.get("corr_min_overlap", 40))
    picked, picked_rows = [], []
    for r in elig:
        tk = r["ticker"]
        worst, worst_with = None, None
        unknown, n_pairs = [], 0
        for other, ro in list(held_returns.items()) + [(p, returns.get(p)) for p in picked]:
            c, why, n_common = corr_check(returns.get(tk), ro, min_ov)
            n_pairs += 1
            if why:
                unknown.append({"with": other, "reason": why, "n": n_common})
            if c is not None and (worst is None or c > worst):
                worst, worst_with = c, other
        r["max_corr"] = round(worst, 3) if worst is not None else None
        r["max_corr_with"] = worst_with
        r["corr_pairs"], r["corr_checked"], r["corr_unknown"] = n_pairs, n_pairs - len(unknown), unknown
        if worst is not None and worst > corr_max:
            r["eligible"] = False
            r["reason"] = "corr_high"
            continue
        picked.append(tk)
        picked_rows.append(r)
    out = []
    for i, r in enumerate(picked_rows):
        sig = dict(final_by[r["ticker"]])
        sig["consensus"] = {"k": r["k"], "m": m, "mean": r["mean"], "sd": r["sd"], "se": r["se"], "lcb": r["lcb"],
                            "slope": r["slope"], "max_corr": r["max_corr"], "max_corr_with": r["max_corr_with"],
                            "rank": i + 1}
        out.append(sig)
    # 摘要：掃描間一致性（每次都合格的股票）、相鄰掃描 Spearman、入選者有效獨立部位數
    common = [r["ticker"] for r in records if all(r["per_scan"][s]["q"] for s in slots_done)]
    matrix = [[float(slot_rows[s][tk]["rank_score"]) for tk in common] for s in slots_done] if common else []
    adj = []
    for a, b in zip(slots_done, slots_done[1:]):
        both = [tk for tk in tickers if ((slot_rows.get(a) or {}).get(tk) or {}).get("rank_score") is not None
                and ((slot_rows.get(b) or {}).get(tk) or {}).get("rank_score") is not None]
        rho = spearman([float(slot_rows[a][t]["rank_score"]) for t in both],
                       [float(slot_rows[b][t]["rank_score"]) for t in both]) if both else None
        adj.append({"from": a, "to": b, "n": len(both), "spearman": round(rho, 3) if rho is not None else None})
    pair = []
    for i in range(len(picked)):
        for j in range(i + 1, len(picked)):
            c = return_corr(returns.get(picked[i]) or {}, returns.get(picked[j]) or {}, min_ov)
            if c is not None:
                pair.append(c)
    mean_rho = sum(pair) / len(pair) if pair else (0.0 if len(picked) == 1 else None)
    summary = {"m": m, "slots_done": slots_done, "min_k": min_k, "conf": conf, "corr_max": corr_max,
               "candidates": len(records), "eligible": len(elig), "picked": len(picked),
               "kendall_w": kendall_w(matrix) if len(common) >= 3 else None, "w_n": len(common),
               "adjacent_spearman": adj,
               "corr_coverage": {"pairs": sum(r.get("corr_pairs") or 0 for r in elig),
                                 "checked": sum(r.get("corr_checked") or 0 for r in elig),
                                 "unknown": sum(len(r.get("corr_unknown") or []) for r in elig)},
               "mean_pair_corr": round(mean_rho, 3) if mean_rho is not None else None,
               "effective_n": effective_n(len(picked), mean_rho) if picked else None}
    return out, records, summary


# ───────── 留存 ─────────
_ready = False


def ensure_table():
    global _ready
    if _ready:
        return
    from state_store import store, USE_PG
    pk = "SERIAL PRIMARY KEY" if USE_PG else "INTEGER PRIMARY KEY AUTOINCREMENT"
    with store._conn() as conn:
        conn.executescript(f"""
        CREATE TABLE IF NOT EXISTS session_consensus (
            id {pk}, target_session TEXT, decided_at TEXT, mode TEXT, ticker TEXT, k INTEGER, m INTEGER,
            mean REAL, sd REAL, se REAL, t REAL, lcb REAL, slope REAL, final_ok INTEGER, eligible INTEGER,
            reason TEXT, max_corr REAL, max_corr_with TEXT, selected INTEGER, sent INTEGER, per_scan TEXT, extra TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_consensus_target ON session_consensus(target_session);
        """)
    _ready = True


def save(target: str, mode: str, records: List[Dict], summary: Dict, selected: List[str], sent: List[str]):
    """每檔一列＋一列摘要（ticker='__summary__'）。寫入失敗不影響定案（只記 log）。"""
    try:
        ensure_table()
        from state_store import store
        now = datetime.now(timezone.utc).isoformat()
        sel, snt = set(selected), set(sent)
        with store._conn() as conn:
            for r in records:
                conn.execute(
                    "INSERT INTO session_consensus (target_session,decided_at,mode,ticker,k,m,mean,sd,se,t,lcb,slope,final_ok,"
                    "eligible,reason,max_corr,max_corr_with,selected,sent,per_scan,extra) VALUES "
                    "(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (target, now, mode, r["ticker"], r["k"], summary.get("m"), r["mean"], r["sd"], r["se"], r["t"],
                     r["lcb"], r["slope"], int(bool(r["final_ok"])), int(bool(r["eligible"])), r["reason"],
                     r.get("max_corr"), r.get("max_corr_with"), int(r["ticker"] in sel), int(r["ticker"] in snt),
                     json.dumps(r["per_scan"], ensure_ascii=False),
                     # 12/26 S09：相關性涵蓋率與無法比較的原因逐檔留存（只供查核，不影響挑選）
                     json.dumps({k: r[k] for k in ("corr_pairs", "corr_checked", "corr_unknown")}, ensure_ascii=False)
                     if r.get("corr_pairs") is not None else None))
            conn.execute("INSERT INTO session_consensus (target_session,decided_at,mode,ticker,m,extra) VALUES (?,?,?,?,?,?)",
                         (target, now, mode, "__summary__", summary.get("m"), json.dumps(summary, ensure_ascii=False)))
    except Exception as e:
        logger.error(f"consensus.save 失敗（不影響定案）: {e}")


def export_csv(target: Optional[str] = None):
    import csv, io
    ensure_table()
    from state_store import store
    q, args = "SELECT * FROM session_consensus", ()
    if target:
        q, args = q + " WHERE target_session=?", (target,)
    with store._conn() as conn:
        rows = [dict(x) for x in conn.execute(q + " ORDER BY target_session, id", args).fetchall()]
    buf = io.StringIO()
    buf.write("﻿")
    keys = ["id", "target_session", "decided_at", "mode", "ticker", "k", "m", "mean", "sd", "se", "t", "lcb", "slope",
            "final_ok", "eligible", "reason", "max_corr", "max_corr_with", "selected", "sent", "per_scan", "extra"]
    w = csv.DictWriter(buf, fieldnames=keys, extrasaction="ignore")
    w.writeheader()
    for r in rows:
        w.writerow(r)
    return buf.getvalue(), len(rows)
