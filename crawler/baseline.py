"""依歷史自動學門檻（2026-12-25 v2；做法參考 Elementary／Datadog／Bigeye 的異常偵測）。

學什麼：每項資料每天的觀測值（例：上市日行情檔數、P/C 比、抓取耗時中位數），存在 crawler_daily（history.py）。
怎麼學：取最近 21 個有值的交易日，用「中位數＋中位數絕對偏差（MAD）」算正常範圍——比平均加標準差更不怕單日離群值。
  正常範圍＝中位數 ± k × 1.4826 × MAD（k 預設 3，與 Elementary／Datadog 的預設一致），並設最小寬度避免資料太穩時一點點變動就報警。
不夠就不判：少於 5 天時回「未評估」（Soda 的 NOT EVALUATED 做法），不推定正常、也不推定異常。
站主回饋：同一項資料的校驗被標「誤報」一次，k 放寬一級（3→4→5，上限 6；Bigeye 做法），只影響之後的判斷，不改過去的紀錄。
只產生「需留意」，不會產生「不通過」：學出來的範圍是提醒，不是官方規則。
"""
from typing import Dict, List, Optional

MIN_N = 5
WINDOW = 21
K_DEFAULT = 3.0
K_MAX = 6.0


def _median(xs: List[float]) -> float:
    s = sorted(xs)
    n = len(s)
    return s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2.0


def band(series: List[float], k: float = K_DEFAULT, min_abs: float = 0.0, min_rel: float = 0.02) -> Dict:
    xs = [float(x) for x in series if isinstance(x, (int, float))][-WINDOW:]
    if len(xs) < MIN_N:
        return {"n": len(xs), "ready": False}
    med = _median(xs)
    mad = _median([abs(x - med) for x in xs])
    half = max(k * 1.4826 * mad, abs(med) * min_rel, min_abs)
    return {"n": len(xs), "ready": True, "median": med, "mad": mad, "k": k, "lo": med - half, "hi": med + half}


def judge(name: str, value: Optional[float], series: List[float], unit: str = "", k: float = K_DEFAULT,
          min_abs: float = 0.0, min_rel: float = 0.02, fmt: str = "{:,.0f}") -> Dict:
    """回傳一筆校驗結果（與 validate._chk 同格式，另附 expected 供畫面顯示實測對預期）。"""
    b = band(series, k, min_abs, min_rel)
    if value is None:
        return {"check": name, "status": "skip", "detail": "今天還沒有觀測值", "learned": b}
    v = fmt.format(value) + unit
    if not b["ready"]:
        return {"check": name, "status": "skip", "learned": b,
                "detail": f"今天 {v}；歷史只有 {b['n']} 天，滿 {MIN_N} 天才開始判斷（未評估）"}
    lo, hi = fmt.format(b["lo"]) + unit, fmt.format(b["hi"]) + unit
    ok = b["lo"] <= value <= b["hi"]
    z = 0.0 if not b["mad"] else (value - b["median"]) / (1.4826 * b["mad"])
    return {"check": name, "status": "pass" if ok else "warn", "learned": b, "z": round(z, 1),
            "detail": (f"今天 {v}，過去 {b['n']} 天正常範圍 {lo}～{hi}（中位數 {fmt.format(b['median'])}{unit}）"
                       + ("" if ok else f"，超出範圍（偏離 {abs(z):.1f} 個標準單位），請人工確認"))}


def k_for(false_alarms: int) -> float:
    return min(K_MAX, K_DEFAULT + max(0, int(false_alarms)))
