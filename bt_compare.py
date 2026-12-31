"""回測的同期基準與績效區間（2026-12-31 B7，站主核准 OWNER-1231-QUANT7）。只替回測結果加欄位，不改任何既有數字。

benchmark：同一段期間從頭到尾持有 0050 的報酬（基準日收盤買進、最後一天收盤估值，不扣交易成本、全額投入）。
  含息與否照資料來源標示：日線快取是 Yahoo 還原價（除權息與分割已還原，等於配息再投入）＝含息；標明未還原、或看不出來的＝不含息。
  0050 抓不到、或資料沒有涵蓋整段期間 → 數值為 None 並寫原因，不拿別的期間湊。
perf_ci：總報酬、以及「總報酬減 0050」的 95% 區間。把每日報酬切成連續區塊重抽（quant_stats，區塊長度依實際持有天數），
  保留同一波行情的前後相關。沒有交易、天數太少或獨立區段太少 → None 並寫原因。
"""
import logging
import math
from datetime import date
from typing import Dict, List, Optional, Sequence, Tuple

import quant_stats as qs

logger = logging.getLogger(__name__)

BENCH_TICKER = "0050.TW"
MAX_GAP_DAYS = 14            # 起訖日往前找最近收盤最多幾個日曆天（春節休市最長約 11 天）
N_BOOT = 1000


def _ord(d) -> Optional[int]:
    try:
        return date.fromisoformat(str(d)[:10]).toordinal()
    except ValueError:
        return None


def _load_bench():
    """回 ([(日序, 收盤)…], 是否含息, 原因)。"""
    try:
        from data_fetcher import fetch_ohlcv
        d = fetch_ohlcv(BENCH_TICKER, "daily")
    except Exception as e:
        logger.warning(f"bt_compare：0050 日線讀取失敗：{type(e).__name__}")
        d = None
    pts = [(_ord(x), c) for x, c in zip((d or {}).get("dates") or [], (d or {}).get("closes") or [])]
    pts = sorted((o, float(c)) for o, c in pts if o is not None and isinstance(c, (int, float)) and math.isfinite(c) and c > 0)
    if not pts:
        return [], False, "0050 日線抓不到"
    adj = d.get("adjusted")
    return pts, bool(adj if adj is not None else d.get("source") == "ohlcv_cache"), None


def _closes_on(pts, days: Sequence[int]) -> Optional[List[float]]:
    """每個日子（升冪）當天或之前最近一筆收盤；第一天或最後一天找不到 14 天內的收盤＝沒有涵蓋整段期間，回 None。"""
    out, i, last = [], 0, None
    for k, o in enumerate(days):
        while i < len(pts) and pts[i][0] <= o:
            last = pts[i]
            i += 1
        if last is None or (k in (0, len(days) - 1) and o - last[0] > MAX_GAP_DAYS):
            return None
        out.append(last[1])
    return out


def _hold(t) -> Optional[float]:
    a, b = t.get("bar_in"), t.get("bar_out")
    if isinstance(a, int) and isinstance(b, int):
        return max(1, b - a)
    return qs.hold_trading_days(t.get("filled_at") or a, b)


def extras(curves: Sequence[Tuple[Optional[Sequence[str]], Sequence[float]]], trades: Sequence[Dict]) -> Dict:
    """curves：[(日期, 權益)…]，每條的第一點是基準日的起始資金。多條時（全市場回測，每檔各自一個帳戶）取各帳戶總報酬的平均。
    回 {"benchmark", "benchmark_reason", "perf_ci", "perf_ci_reason"}。"""
    out = {"benchmark": None, "benchmark_reason": None, "perf_ci": None, "perf_ci_reason": None}
    try:
        return _extras(curves, trades, out)
    except Exception as e:                          # 附加欄位算不出來不影響回測結果
        logger.warning(f"bt_compare.extras：{type(e).__name__}: {e}")
        why = "計算失敗"
        return dict(out, benchmark_reason=why if out["benchmark"] is None else None, perf_ci_reason=why)


def _extras(curves, trades, out) -> Dict:
    import numpy as np
    ok = []
    for ds, eq in curves:
        os_ = [_ord(d) for d in ds or []]
        if len(os_) == len(eq) >= 2 and None not in os_ and all(b > a for a, b in zip(os_, os_[1:])) \
                and all(isinstance(v, (int, float)) and math.isfinite(v) and v > 0 for v in eq):
            ok.append((os_, eq))
    if not ok or len(ok) != len(curves):
        why = "權益曲線或日期不完整" if curves else "沒有可用的回測結果"
        return dict(out, benchmark_reason=why, perf_ci_reason=why)
    axis = sorted({o for os_, _ in ok for o in os_[1:]})
    at = {o: i for i, o in enumerate(axis)}
    growth = np.ones((len(axis), len(ok)))
    bench = np.ones_like(growth)
    pts, div, why = _load_bench()
    for k, (os_, eq) in enumerate(ok):
        rows = [at[o] for o in os_[1:]]
        growth[rows, k] = np.array(eq[1:], float) / np.array(eq[:-1], float)
        bc = None if why else _closes_on(pts, os_)
        if bc is None:
            why = why or "0050 日線沒有涵蓋整段回測期間"
        else:
            bench[rows, k] = np.array(bc[1:]) / np.array(bc[:-1])
    total = lambda m, ix=slice(None): float((m[ix].prod(axis=0) - 1).mean() * 100)
    ret = total(growth)
    if why:
        out["benchmark_reason"] = why
    else:
        iso = lambda o: date.fromordinal(o).isoformat()
        br = total(bench)
        out["benchmark"] = {
            "ticker": "0050", "return_pct": round(br, 2), "excess_return_pct": round(ret - br, 2),
            "from": iso(min(o[0] for o, _ in ok)), "to": iso(max(o[-1] for o, _ in ok)),
            "dividends_included": div, "dividends": "含息" if div else "不含息",
            "note": ("0050 同一段期間買進持有，" + ("還原價計算，配息視為再投入" if div else "未還原價計算，沒有算進配息")
                     + "；不扣交易成本、全額投入。策略多數時間持有現金，兩者風險不同。"
                     + ("各檔依自己的回測期間計算後取平均。" if len(ok) > 1 else ""))}
    if not trades:
        return dict(out, perf_ci_reason="期間內沒有交易")
    L = qs.overlap_days([date.fromordinal(o).isoformat() for o in axis], [_hold(t) for t in trades])
    ci = lambda stat, est: qs.block_stat_ci(len(axis), stat, L, est, n_boot=N_BOOT)
    c1 = ci(lambda ix: total(growth, ix), ret)
    if c1 is None:
        return dict(out, perf_ci_reason=f"樣本期間只有 {len(axis)} 天、約 {qs.segments(len(axis), L)} 段獨立行情，算不出區間")
    c2 = None if why else ci(lambda ix: total(growth, ix) - total(bench, ix), ret - out["benchmark"]["return_pct"])
    r2 = lambda c: None if c is None else [round(c[0], 2), round(c[1], 2)]
    out["perf_ci"] = {"return_pct": round(ret, 2), "return_pct_ci95": r2(c1), "excess_return_pct_ci95": r2(c2),
                      "days": len(axis), "block_days": L, "segments": qs.segments(len(axis), L), "stat_ver": qs.STAT_VERSION,
                      "note": "把每日報酬切成連續區塊重抽得到的 95% 區間；只反映這段期間內的運氣，不含未來行情改變的風險。"}
    return out
