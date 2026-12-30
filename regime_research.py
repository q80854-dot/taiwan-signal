"""市場狀態研究分類（2026-12-24，站主核准 OWNER-1224-C-DECISIONS 第 3 項）。

規格（路線圖 06 節「辨識升級提案」）：
- 用 20／60 日趨勢與市場廣度分「多、空、盤整」；資料不足列「未知」。
- 另加高波動旗標：近 20 日已實現波動高於過去 252 個交易日（不含當日）的第 80 百分位。
- 連兩日確認只用於研究分類；硬風控（正式的大盤中期空頭閘門等）照舊當下有效、不受本模組影響。
- 每類列有效日數、轉換次數、未來 5／20 日報酬與未來 20 日最大回撤；每類少於 60 個有效日時只展示、不下結論。
- **只做研究與顯示**：不接進 signal_engine／scanner／risk_manager，不改 `_TRACKED`。未通過樣本外與換手成本比較前，
  不得用來調整正式權重或閘門。

資料：
- 指數：證交所 MI_5MINS_HIST 加權指數日收盤（`data_fetcher.twse_index_history`，最多 24 個月）。
- 廣度：當日臺灣 50 成分股（`tw50_history.members_on(日期)`，用當時的成分股、不用今天的名單回推）中，
  收盤站上自己 20 日均線的比例。只用資料庫已存的日 K（不對外抓）；當天有資料的成分股少於 40 檔就列未知。
規則（固定常數，不依回測結果挑選）：
- 原始趨勢：收盤 > MA20 > MA60 且 MA60 比 5 日前高 → 向上；收盤 < MA20 < MA60 且 MA60 比 5 日前低 → 向下；其餘盤整。
- 廣度確認：向上要廣度 ≥ 50%、向下要廣度 ≤ 50%，否則盤整；廣度未知 → 未知。
"""
import logging
import math
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Sequence, Tuple

logger = logging.getLogger(__name__)
TPE = timezone(timedelta(hours=8))

VERSION = "2026-12-24"
MA_SHORT, MA_LONG, SLOPE_LAG = 20, 60, 5
VOL_WIN, VOL_HIST, VOL_PCT = 20, 252, 0.80
BREADTH_CONFIRM_PCT = 50.0
BREADTH_MIN_MEMBERS = 40
MIN_VALID_DAYS = 60
FWD_SHORT, FWD_LONG = 5, 20
META_KEY = "regime_research:latest"
LABELS = {"bull": "多頭", "bear": "空頭", "range": "盤整", "unknown": "未知"}


def _ma(xs: Sequence[float], i: int, n: int) -> Optional[float]:
    if i + 1 < n:
        return None
    return sum(xs[i + 1 - n:i + 1]) / n


def _rv(closes: Sequence[float], i: int, n: int = VOL_WIN) -> Optional[float]:
    """第 i 天的近 n 日對數報酬標準差（日頻，不年化；只拿來排百分位）。"""
    if i < n:
        return None
    rets = [math.log(closes[k] / closes[k - 1]) for k in range(i - n + 1, i + 1) if closes[k - 1] > 0 and closes[k] > 0]
    if len(rets) < n:
        return None
    m = sum(rets) / n
    return math.sqrt(sum((r - m) ** 2 for r in rets) / (n - 1))


def _raw_trend(closes: Sequence[float], i: int) -> Optional[str]:
    s, l = _ma(closes, i, MA_SHORT), _ma(closes, i, MA_LONG)
    lp = _ma(closes, i - SLOPE_LAG, MA_LONG) if i - SLOPE_LAG >= 0 else None
    if s is None or l is None or lp is None:
        return None
    c = closes[i]
    if c > s > l and l > lp:
        return "up"
    if c < s < l and l < lp:
        return "down"
    return "flat"


def classify(points: Sequence[Tuple[str, float]], breadth: Dict[str, Optional[float]]) -> List[Dict]:
    """純函式。points＝[(YYYY-MM-DD, 收盤)] 由舊到新；breadth＝{日期: 站上 MA20 比例(%) 或 None}。
    回傳每天 {date, close, raw, confirmed, high_vol, breadth}；raw／confirmed ∈ bull／bear／range／unknown，
    high_vol ∈ True／False／None（歷史不足）。confirmed＝連兩天 raw 相同才換類別（第一次兩天相同前為 unknown）。"""
    dates = [d for d, _ in points]
    closes = [float(c) for _, c in points]
    rvs = [_rv(closes, i) for i in range(len(closes))]
    out, conf = [], "unknown"
    for i, d in enumerate(dates):
        t = _raw_trend(closes, i)
        b = breadth.get(d)
        if t is None or b is None:
            raw = "unknown"
        elif t == "up":
            raw = "bull" if b >= BREADTH_CONFIRM_PCT else "range"
        elif t == "down":
            raw = "bear" if b <= BREADTH_CONFIRM_PCT else "range"
        else:
            raw = "range"
        if raw == "unknown":
            conf = "unknown"                 # 資料不足當天照實列未知，不沿用前一天
        elif out and out[-1]["raw"] == raw:
            conf = raw
        hv = None
        hist = [x for x in rvs[max(0, i - VOL_HIST):i] if x is not None]
        if rvs[i] is not None and len(hist) >= VOL_HIST:
            srt = sorted(hist)
            cut = srt[min(len(srt) - 1, int(math.ceil(VOL_PCT * len(srt))) - 1)]
            hv = rvs[i] > cut
        out.append({"date": d, "close": closes[i], "raw": raw, "confirmed": conf, "high_vol": hv,
                    "breadth": None if b is None else round(float(b), 1)})
    return out


def stats(rows: List[Dict]) -> Dict:
    """每類（研究確認後）的有效日數、轉換次數、未來 5／20 日平均報酬與未來 20 日最大回撤（平均）。
    未來報酬只用之後確實有收盤的日子；不足 MIN_VALID_DAYS 的類別標 display_only。"""
    closes = [r["close"] for r in rows]
    per: Dict[str, Dict] = {}
    trans = 0
    prev = None
    for i, r in enumerate(rows):
        c = r["confirmed"]
        if c == "unknown":
            prev = None
            continue
        if prev is not None and c != prev:
            trans += 1
        e = per.setdefault(c, {"n": 0, "f5": [], "f20": [], "dd20": [], "spells": 0})
        e["spells"] += c != prev          # 12/31：連續幾段（同一段裡的日子高度相關，日數多不等於獨立樣本多）
        prev = c
        e["n"] += 1
        if i + FWD_SHORT < len(closes):
            e["f5"].append(closes[i + FWD_SHORT] / closes[i] - 1)
        if i + FWD_LONG < len(closes):
            e["f20"].append(closes[i + FWD_LONG] / closes[i] - 1)
            seg = closes[i:i + FWD_LONG + 1]
            peak, mdd = seg[0], 0.0
            for x in seg:
                peak = max(peak, x)
                mdd = min(mdd, x / peak - 1)
            e["dd20"].append(mdd)

    def avg(v):
        return round(sum(v) / len(v) * 100, 2) if v else None
    classes = {}
    for k in ("bull", "bear", "range"):
        e = per.get(k, {"n": 0, "f5": [], "f20": [], "dd20": [], "spells": 0})
        classes[k] = {"label": LABELS[k], "valid_days": e["n"], "display_only": e["n"] < MIN_VALID_DAYS,
                      "spells": e["spells"],
                      "fwd5_avg_pct": avg(e["f5"]), "n_fwd5": len(e["f5"]),
                      "fwd20_avg_pct": avg(e["f20"]), "n_fwd20": len(e["f20"]),
                      "fwd20_maxdd_avg_pct": avg(e["dd20"])}
    n_unknown = sum(1 for r in rows if r["confirmed"] == "unknown")
    return {"classes": classes, "transitions": trans, "unknown_days": n_unknown, "days": len(rows)}


def _breadth_series(dates: Sequence[str], store=None) -> Dict[str, Optional[float]]:
    """每個日期：當時臺灣 50 成分股收盤站上自己 MA20 的比例。只讀資料庫已存日 K。"""
    import tw50_history as h
    if store is None:
        from state_store import store
    members_by_date, need = {}, set()
    for d in dates:
        try:
            m = h.members_on(d)
            tk = list(h.tickers(m)) if m else []
        except Exception:
            tk = []
        members_by_date[d] = tk
        need.update(tk)
    above_by: Dict[str, Dict[str, bool]] = {}       # ticker → {日期: 收盤是否高於自己的 MA20}
    for t in need:
        bars = store.get_cached_ohlcv_bars(t, "daily", limit=320) or []
        pts = sorted((str(b.get("bar_date"))[:10], float(b["close"])) for b in bars if b.get("close"))
        cs = [c for _, c in pts]
        m: Dict[str, bool] = {}
        for i in range(MA_SHORT - 1, len(pts)):
            ma = sum(cs[i + 1 - MA_SHORT:i + 1]) / MA_SHORT
            m[pts[i][0]] = cs[i] > ma
        above_by[t] = m
    out: Dict[str, Optional[float]] = {}
    for d in dates:
        flags = [above_by[t][d] for t in members_by_date[d] if d in (above_by.get(t) or {})]
        out[d] = round(sum(flags) / len(flags) * 100, 1) if len(flags) >= BREADTH_MIN_MEMBERS else None
    return out


def compute(index_points=None, breadth=None, store=None) -> Dict:
    """抓已有資料、分類、統計，回傳可存的摘要（不含全部逐日列，只留最近 30 天）。"""
    if index_points is None:
        from data_fetcher import twse_index_history
        index_points = [(p[0], p[4]) for p in (twse_index_history(24) or []) if p and p[4]]
    if not index_points:
        return {"ok": False, "reason": "加權指數日線無法讀取", "version": VERSION}
    if breadth is None:
        breadth = _breadth_series([d for d, _ in index_points], store=store)
    rows = classify(index_points, breadth)
    st = stats(rows)
    last = rows[-1]
    return {"ok": True, "version": VERSION, "computed_at": datetime.now(TPE).isoformat(timespec="seconds"),
            "data_date": last["date"], "current": {k: last[k] for k in ("raw", "confirmed", "high_vol", "breadth")},
            "current_label": LABELS[last["confirmed"]], "recent": rows[-30:], **st,
            "rules": ("收盤>MA20>MA60 且 MA60 上升、廣度≥50%＝多頭；收盤<MA20<MA60 且 MA60 下降、廣度≤50%＝空頭；其餘盤整；"
                      "連兩日相同才換類別；高波動＝近 20 日波動高於過去 252 日第 80 百分位。廣度＝當時臺灣 50 成分股站上 MA20 比例。"),
            "note": "研究分類，只供展示；不影響正式訊號、權重或閘門。每類少於 60 個有效日只展示、不下結論。"}


def job_regime_research(now: Optional[datetime] = None) -> None:
    """排程（交易日 19:10）：計算並存進 meta。失敗只記日誌，不影響其他工作。"""
    try:
        import freshness
        now = now or datetime.now(TPE)
        if not freshness.is_trading_day(now):
            return
        from state_store import store
        res = compute(store=store)
        if res.get("ok"):
            store.set_meta(META_KEY, res)
        else:
            logger.warning(f"regime_research: {res.get('reason')}")
    except Exception as e:
        logger.warning(f"regime_research job: {type(e).__name__}: {e}")


def latest(store=None) -> Optional[Dict]:
    if store is None:
        from state_store import store
    v = store.get_meta(META_KEY)
    return v if isinstance(v, dict) else None
