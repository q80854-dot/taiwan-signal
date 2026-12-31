"""研究報表共用的統計工具（2026-12-31）：處理「相鄰訊號日的報酬重疊」。只供研究報表，不影響任何訊號。

一筆假想單會持有好幾天，相鄰訊號日的結果共用同一段行情。只把「同一天」當成一群、再把每天當成獨立，
區間會太窄、p 值會太小。這裡提供兩種處理，兩者都依「約略獨立區段數」放寬（t 分配、自由度＝區段數－1）：
  · 移動區塊拔靴 block_mean_ci／block_diff_ci／block_stat_ci：以連續 L 個訊號日為一塊重抽；
  · Newey-West nw_test：每天一個數字的序列（例如每日 IC）檢定平均是否為 0。
L＝重疊長度，由 overlap_days() 依實際持有天數換算成「涵蓋幾個訊號日」。區段少於 MIN_SEGMENTS 時不給區間。
合成資料（真實效果 0、60 個訊號日、重疊 15 日）下，95% 區間不含 0 的比例：單日分群約 54%，本模組約 11%。
仍比名目 5% 高，所以區間貼著 0 時不要當成定論。
"""
import bisect
import math
from datetime import date
from statistics import NormalDist
from typing import Dict, List, Optional, Sequence, Tuple

STAT_VERSION = "overlap-v1-2026-12-31"
N_BOOT = 1000
SEED = 20261231
DEFAULT_HOLD_DAYS = 15          # 沒有任何持有天數可用時的假設（交易日）
MIN_SEGMENTS = 3                # 約略獨立區段少於這個數，不估區間
MIN_DAYS = 5

_T975 = (12.706, 4.303, 3.182, 2.776, 2.571, 2.447, 2.365, 2.306, 2.262, 2.228, 2.201, 2.179, 2.160, 2.145, 2.131,
         2.120, 2.110, 2.101, 2.093, 2.086, 2.080, 2.074, 2.069, 2.064, 2.060, 2.056, 2.052, 2.048, 2.045, 2.042)


def t_crit95(df: float) -> float:
    """t 分配雙尾 95% 臨界值；自由度可為小數（線性內插）。"""
    df = max(1.0, float(df))
    if df >= 30:
        return 1.96 + 2.46 / df
    i = int(df)
    return _T975[i - 1] + (_T975[i] - _T975[i - 1]) * (df - i)


def _betacf(a, b, x):
    c, d = 1.0, 1.0 - (a + b) * x / (a + 1)
    d = 1.0 / (d if abs(d) > 1e-30 else 1e-30)
    h = d
    for m in range(1, 300):
        for aa in (m * (b - m) * x / ((a + 2 * m - 1) * (a + 2 * m)),
                   -(a + m) * (a + b + m) * x / ((a + 2 * m) * (a + 2 * m + 1))):
            d = 1.0 + aa * d
            d = 1.0 / (d if abs(d) > 1e-30 else 1e-30)
            c = 1.0 + aa / c
            c = c if abs(c) > 1e-30 else 1e-30
            h *= d * c
        if abs(d * c - 1.0) < 1e-10:
            break
    return h


def t_pvalue(t: float, df: float) -> float:
    """t 檢定雙尾 p 值（不依賴 scipy）。"""
    df = max(1.0, float(df))
    x = df / (df + t * t)
    if x >= 1.0:
        return 1.0
    a, b = df / 2.0, 0.5
    lead = math.exp(math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log(1.0 - x))
    p = lead * _betacf(a, b, x) / a if x < (a + 1) / (a + b + 2) else 1.0 - lead * _betacf(b, a, 1.0 - x) / b
    return min(1.0, max(0.0, p))


def t_crit(df: float, alpha: float = 0.05) -> float:
    """t 分配雙尾臨界值（alpha 不是 5% 時用 t_pvalue 反推）。"""
    if alpha == 0.05:
        return t_crit95(df)
    lo, hi = 0.0, 1000.0
    for _ in range(60):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if t_pvalue(mid, df) > alpha else (lo, mid)
    return hi


def z_crit(alpha: float = 0.05) -> float:
    return 1.96 if alpha == 0.05 else NormalDist().inv_cdf(1 - alpha / 2)


def _ord(d) -> Optional[int]:
    try:
        return date.fromisoformat(str(d)[:10]).toordinal()
    except ValueError:
        return None


def hold_trading_days(bar_date, exit_date) -> Optional[int]:
    """訊號日到出場日約幾個交易日（日曆天 × 5/7；不查休市表，只用來估重疊長度）。"""
    a, b = _ord(bar_date), _ord(exit_date)
    return None if a is None or b is None or b < a else max(1, round((b - a) * 5 / 7))


def overlap_days(signal_days: Sequence[str], holds: Sequence[Optional[float]]) -> int:
    """重疊長度 L：持有天數的第 75 百分位，換算成「這段期間平均涵蓋幾個訊號日」。
    訊號日稀疏（例如只有重挫日）時 L 會自動變小；沒有持有天數時用 DEFAULT_HOLD_DAYS。"""
    hs = sorted(float(h) for h in holds if h is not None and h > 0)
    hold = hs[min(len(hs) - 1, int(0.75 * len(hs)))] if hs else DEFAULT_HOLD_DAYS
    ords = sorted(o for o in (_ord(d) for d in set(signal_days)) if o is not None)
    if len(ords) < 2:
        return max(1, round(hold))
    span = hold * 7 / 5
    cover = [bisect.bisect_left(ords, o + span) - i for i, o in enumerate(ords) if o + span <= ords[-1]]
    if not cover:                       # 整段期間比一次持有還短：全部算同一段
        return len(ords)
    return max(1, round(sum(cover) / len(cover)))


def segments(n_days: int, overlap: int) -> float:
    """約略獨立區段數＝訊號日數 ÷ 重疊長度。"""
    return round(n_days / max(1, overlap), 1)


def _block_draws(n: int, block: int, n_boot: int, seed: int):
    import numpy as np
    rng = np.random.default_rng(seed)
    k = int(math.ceil(n / block))
    for _ in range(n_boot):
        st = rng.integers(0, n, k)
        yield ((st[:, None] + np.arange(block)).reshape(-1)[:n]) % n


def block_stat_ci(n_days: int, stat, overlap: int, estimate: float, n_boot: int = N_BOOT,
                  seed: int = SEED, alpha: float = 0.05) -> Optional[Tuple[float, float]]:
    """任意統計量的移動區塊（環狀）拔靴區間（預設 95%；alpha=0.025 就是 97.5%）。stat(idx) 收到一組「第幾個訊號日」（可重複），回傳數字或 None。"""
    seg = n_days / max(1, overlap)
    if n_days < MIN_DAYS or seg < MIN_SEGMENTS:
        return None
    vals = [v for v in (stat(ix) for ix in _block_draws(n_days, max(1, int(overlap)), n_boot, seed))
            if v is not None and math.isfinite(v)]
    if len(vals) < 0.8 * n_boot:
        return None
    vals.sort()
    lo, hi = vals[int(alpha / 2 * len(vals))], vals[min(len(vals) - 1, int((1 - alpha / 2) * len(vals)))]
    k = t_crit(seg - 1, alpha) / z_crit(alpha)                       # 區段少時依 t 分配放寬
    return estimate - max(0.0, estimate - lo) * k, estimate + max(0.0, hi - estimate) * k


def _sums(by_day: Dict[str, list], days: List[str]):
    import numpy as np
    return (np.array([float(sum(by_day.get(d, ()))) for d in days]),
            np.array([float(len(by_day.get(d, ()))) for d in days]))


def _r3(ci):
    return [None, None] if ci is None else [round(float(ci[0]), 3), round(float(ci[1]), 3)]


def block_mean_ci(by_day: Dict[str, list], overlap: int, n_boot: int = N_BOOT, seed: int = SEED, alpha: float = 0.05) -> List:
    """{訊號日: [值…]} 的平均，回 [lo, hi]（不足回 [None, None]）。"""
    days = sorted(d for d, v in by_day.items() if v)
    if not days:
        return [None, None]
    s, c = _sums(by_day, days)
    return _r3(block_stat_ci(len(days), lambda ix: s[ix].sum() / c[ix].sum(), overlap, s.sum() / c.sum(), n_boot, seed, alpha))


def block_diff_ci(a: Dict[str, list], b: Dict[str, list], overlap: int, n_boot: int = N_BOOT, seed: int = SEED,
                  alpha: float = 0.05) -> List:
    """平均(a) － 平均(b)：同一次重抽兩組用同一批訊號日，保留共同行情。"""
    days = sorted({d for d, v in a.items() if v} | {d for d, v in b.items() if v})
    sa, ca = _sums(a, days)
    sb, cb = _sums(b, days)
    if not days or not ca.sum() or not cb.sum():
        return [None, None]

    def stat(ix):
        x, y = ca[ix].sum(), cb[ix].sum()
        return sa[ix].sum() / x - sb[ix].sum() / y if x and y else None
    return _r3(block_stat_ci(len(days), stat, overlap, sa.sum() / ca.sum() - sb.sum() / cb.sum(), n_boot, seed, alpha))


def nw_test(xs: Sequence[float], overlap: int) -> Dict:
    """依時間排序的每日序列：檢定平均是否為 0（Newey-West／Bartlett，落後期＝重疊長度，t 自由度＝區段數－1）。
    回 {t, p, lo, hi, lag, segments}；序列太短或沒有變異時 t／p／區間為 None。"""
    n = len(xs)
    L = max(1, int(overlap))
    out = {"t": None, "p": None, "lo": None, "hi": None, "lag": L, "segments": segments(n, L)}
    if n < MIN_DAYS or n / L < MIN_SEGMENTS:
        return out
    m = sum(xs) / n
    u = [x - m for x in xs]
    v = sum(x * x for x in u)
    for k in range(1, min(L, n - 1) + 1):
        v += 2.0 * (1.0 - k / (L + 1.0)) * sum(u[i] * u[i - k] for i in range(k, n))
    v = max(v, 0.0) * n / (n - 1.0)
    se = math.sqrt(v) / n
    if se <= 1e-12:
        return out
    df = n / L - 1.0
    t = m / se
    w = t_crit95(df) * se
    out.update(t=round(t, 2), p=t_pvalue(t, df), lo=m - w, hi=m + w)
    return out


# ───────────── 檢定力：還要多久才分得出差別（2027-01-01） ─────────────
Z_POWER80 = 0.8416              # 檢定力 80%
MIN_SEGMENTS_SD = 8             # 獨立區段至少這麼多，才用自己的資料估波動；不夠就用七年回放的規劃值
MAX_PLAN_DAYS = 5000            # 超過約 20 年的交易日就不再細算


def scale_ci(ci, est, k):
    """把 95% 區間以估計值為中心兩側各放寬 k 倍（多次判定時的 Bonferroni 用）。算不出來回 [None, None]。"""
    if est is None or not ci or ci[0] is None or ci[1] is None:
        return [None, None]
    return [round(est - (est - ci[0]) * k, 3), round(est + (ci[1] - est) * k, 3)]


def day_sd(ci, est, n_days: int, overlap) -> Optional[float]:
    """由區塊 95% 區間反推「每 √訊號日」的長期標準差（已含同日連動與跨日重疊）；區段太少回 None。"""
    if est is None or not ci or ci[0] is None or ci[1] is None or not overlap or n_days / overlap < MIN_SEGMENTS_SD:
        return None
    sd = (ci[1] - ci[0]) / 2 / t_crit95(n_days / overlap - 1) * math.sqrt(n_days)
    return sd if sd > 0 else None


def min_detectable(sd: float, n_days: int, overlap: float, crit_scale: float = 1.0) -> Optional[float]:
    """n_days 個訊號日時，雙尾 5%、檢定力 80% 能分辨的最小差距。crit_scale＝多次判定的放寬倍數。"""
    if n_days <= overlap * 2:
        return None
    return (t_crit95(n_days / max(1, overlap) - 1) * crit_scale + Z_POWER80) * sd / math.sqrt(n_days)


def days_needed(sd: float, effect: float, overlap: float, crit_scale: float = 1.0) -> Optional[int]:
    """要分辨 effect 這麼大的差距，約需幾個訊號日；超過 MAX_PLAN_DAYS 回 None。"""
    lo, hi = int(overlap * 2) + 1, MAX_PLAN_DAYS
    if effect <= 0 or min_detectable(sd, hi, overlap, crit_scale) > effect:
        return None
    while lo < hi:                      # min_detectable 隨天數遞減
        mid = (lo + hi) // 2
        if min_detectable(sd, mid, overlap, crit_scale) <= effect:
            hi = mid
        else:
            lo = mid + 1
    return lo


def outlook(n_days: int, overlap, sd: Optional[float], plan_sd: float, plan_overlap: float,
            effects: Sequence[float] = (0.1, 0.2, 0.3), crit_scale: float = 1.0) -> Dict:
    """目前能分辨多小的差距、各種差距各要幾個訊號日。sd 為 None 時用 plan_sd（七年回放估的規劃值）並標明來源。"""
    use, L = (sd, float(overlap)) if sd else (plan_sd, float(plan_overlap))
    m = min_detectable(use, n_days, L, crit_scale) if n_days else None
    return {"n_days": n_days, "day_sd": round(use, 2), "overlap_days": L, "sd_source": "data" if sd else "replay_plan",
            "min_detectable": None if m is None else round(m, 2),
            "days_needed": {str(e): days_needed(use, e, L, crit_scale) for e in effects}}
