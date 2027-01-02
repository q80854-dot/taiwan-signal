"""2026-12-26 資料品質與效率分析（站主要求：正確率幾趴、錯在哪、為什麼、速度、少做白工）。

只讀 history 每天的計數（嘗試、成功、尚未公布、舊日期、失敗依原因、耗時、校驗、跨來源），不對外連線。
- 正確率＝有校驗的日子裡「校驗沒有失敗」的比例（需人工確認的另外列）；沒校驗過就是「—」，不推定正確。
- 白抓＝沒拿到新資料的請求（尚未公布、只拿到舊日期、失敗）；節能就是把白抓降下來：照學到的公布時間才抓、
  被擋就冷卻不重打、逾時退避。這裡只算、只提出建議，不改正式抓取。
- 升級前的舊紀錄沒有分失敗原因，照實列「其他失敗（舊紀錄未分原因）」，不猜。
"""
from statistics import median
from typing import Dict, List, Optional

# 原因：(名稱, 可能原因, 系統怎麼處理)
REASONS = {
    "blocked": ("被站方擋下", "對方的驗證或防護擋住程式", "不繞過：冷卻後再試，期間改用合法備援"),
    "error": ("連線失敗或逾時", "對方主機忙、維護或網路不穩", "退避重試；同一份資料有備援就換備援"),
    "bad": ("內容格式不對", "對方改版、回維護頁或不是預期格式", "存失敗樣本（診斷包），依樣本更新解析程式"),
    "invalid": ("數字不合理", "校驗或跨來源對帳不一致", "不採用，以官方為準並標出"),
    "stale": ("只拿到舊日期", "官方還沒更新到應有的那一天", "照實標資料日期，等公布後再抓"),
    "empty": ("尚未公布", "抓得太早，官方還沒公布", "學每天實際公布時間，之後晚一點才抓"),
    "other": ("其他失敗（舊紀錄未分原因）", "升級前的紀錄只記失敗、沒記原因", "新紀錄起會分原因"),
}
ORDER = ("blocked", "error", "bad", "invalid", "stale", "empty", "other")


def _pct(a: float, b: float) -> Optional[float]:
    return round(100.0 * a / b, 1) if b else None


def _counts(cells: List[Dict]) -> Dict:
    t = {"n": 0, "ok": 0, "empty": 0, "stale": 0, "fail": 0, "reasons": {k: 0 for k in ORDER},
         "ck": {"pass": 0, "warn": 0, "fail": 0}, "x": {"pass": 0, "fail": 0}}
    for c in cells:
        if not isinstance(c, dict):
            continue
        n = int(c.get("n") or 0)
        t["n"] += n
        t["ok"] += int(c.get("ok") or 0)
        t["empty"] += int(c.get("empty") or 0)
        t["stale"] += int(c.get("stale") or 0)
        f = int(c.get("fail") or 0)
        t["fail"] += f
        k = c.get("k") if isinstance(c.get("k"), dict) else {}
        known = 0
        for r in ("bad", "error", "invalid"):
            v = int(k.get(r) or 0)
            t["reasons"][r] += v
            known += v
        b = int(c.get("blocked") or 0)
        t["reasons"]["blocked"] += b
        known += b
        t["reasons"]["other"] += max(0, f - known)
        t["reasons"]["empty"] += int(c.get("empty") or 0)
        t["reasons"]["stale"] += int(c.get("stale") or 0)
        if c.get("ck") in t["ck"]:
            t["ck"][c["ck"]] += 1
        if c.get("x") in t["x"]:
            t["x"][c["x"]] += 1
    return t


def _reason_rows(r: Dict, total: int) -> List[Dict]:
    out = []
    for k in ORDER:
        v = r.get(k) or 0
        if v:
            name, why, act = REASONS[k]
            out.append({"kind": k, "name": name, "n": v, "pct": _pct(v, total), "why": why, "action": act})
    out.sort(key=lambda x: -x["n"])
    return out


def _ms(cells: List[Dict]) -> List[float]:
    out: List[float] = []
    for c in cells:
        if isinstance(c, dict):
            out += [float(x) for x in (c.get("ms") or []) if isinstance(x, (int, float))]
    return out


def item(daily: Dict[str, Dict], days: List[Dict], it: Optional[Dict] = None, now=None) -> Dict:
    """單一項目近 N 天（days＝scoring.day_list）的品質與效率。it＝登錄表那一筆：不是每日更新的項目不算完整度。"""
    ds = [d["d"] for d in days]
    cells = [daily.get(d) for d in ds]
    t = _counts([c for c in cells if c])
    checked = sum(t["ck"].values())
    miss = t["n"] - t["ok"]
    half = len(ds) // 2
    a, b = _ms([daily.get(d) for d in ds[half:] if daily.get(d)]), _ms([daily.get(d) for d in ds[:half] if daily.get(d)])
    m_now, m_prev = (median(a) if a else None), (median(b) if b else None)      # 變化率用沒取整的算，顯示時才取整
    p_now, p_prev = (round(x) if x is not None else None for x in (m_now, m_prev))
    # 完整度：從第一筆紀錄那天起的交易日裡，有成功拿到資料的天數比例（沒開始記錄前的日子不算，不補值）
    trade = [d["d"] for d in days if d.get("kind") == "trade"]
    started = [d for d in trade if (daily.get(d) or {}).get("n")]
    span = trade[trade.index(started[0]):] if started else []
    if it is not None:
        from . import scoring
        if it.get("cadence") != "daily":
            span = []          # 每週、每月或隔幾天才抓一次：沒有「每個交易日都要有」這回事
        else:                  # 今天還沒到公布時間：先不算缺
            span = [d for d in span if (daily.get(d) or {}).get("ok") or not scoring.not_due(d, it, now)]
    got = sum(1 for d in span if (daily.get(d) or {}).get("ok"))
    return {
        "trade_days": len(span), "got_days": got, "complete_pct": _pct(got, len(span)),
        "attempts": t["n"], "ok": t["ok"],
        "success_pct": _pct(t["ok"], t["n"]),
        "wasted": miss, "wasted_pct": _pct(miss, t["n"]),
        "empty_pct": _pct(t["empty"], t["n"]),
        "per_ok": round(t["n"] / t["ok"], 1) if t["ok"] else None,
        "checked_days": checked,
        "accuracy_pct": _pct(t["ck"]["pass"] + t["ck"]["warn"], checked),
        "pass_pct": _pct(t["ck"]["pass"], checked),
        "warn_days": t["ck"]["warn"], "fail_days": t["ck"]["fail"],
        "cross_days": sum(t["x"].values()), "cross_pct": _pct(t["x"]["pass"], sum(t["x"].values())),
        "reasons": _reason_rows(t["reasons"], miss),
        "ms_p50": p_now, "ms_p50_prev": p_prev,
        "speed_change_pct": (round(100.0 * (m_now - m_prev) / m_prev, 1) if m_now is not None and m_prev else None),
    }


def summary(rows: List[Dict], dailies: Dict[str, Dict], days: List[Dict]) -> Dict:
    """全部項目合計：正確率、白抓、錯誤原因分布、速度變化、最該省的項目。"""
    ds = [d["d"] for d in days]
    allc = [dl.get(d) for dl in dailies.values() for d in ds if dl.get(d)]
    t = _counts(allc)
    checked = sum(t["ck"].values())
    miss = t["n"] - t["ok"]
    cp = [r["quality"]["complete_pct"] for r in rows if (r.get("quality") or {}).get("complete_pct") is not None]
    sp = [r["quality"]["speed_change_pct"] for r in rows if (r.get("quality") or {}).get("speed_change_pct") is not None]
    waste = sorted([r for r in rows if (r.get("quality") or {}).get("attempts", 0) >= 10 and r["quality"].get("wasted_pct")],
                   key=lambda r: -r["quality"]["wasted_pct"])[:3]
    tips = []
    for r in waste:
        q = r["quality"]
        top = (q.get("reasons") or [{}])[0]
        if (q.get("wasted_pct") or 0) < 30:
            continue
        tips.append({"item": r["key"], "name": r["name"], "wasted_pct": q["wasted_pct"], "attempts": q["attempts"],
                     "reason": top.get("name"), "action": top.get("action")})
    return {
        "days": len(ds), "attempts": t["n"], "ok": t["ok"],
        "success_pct": _pct(t["ok"], t["n"]), "wasted": miss, "wasted_pct": _pct(miss, t["n"]),
        "checked_days": checked, "accuracy_pct": _pct(t["ck"]["pass"] + t["ck"]["warn"], checked),
        "pass_pct": _pct(t["ck"]["pass"], checked), "warn_days": t["ck"]["warn"], "fail_days": t["ck"]["fail"],
        "cross_days": sum(t["x"].values()), "cross_pct": _pct(t["x"]["pass"], sum(t["x"].values())),
        "reasons": _reason_rows(t["reasons"], miss),
        "complete_pct": round(sum(cp) / len(cp), 1) if cp else None, "complete_items": len(cp),
        "incomplete": sorted([{"item": r["key"], "name": r["name"], "complete_pct": r["quality"]["complete_pct"],
                               "missing_days": r["quality"]["trade_days"] - r["quality"]["got_days"]}
                              for r in rows if (r.get("quality") or {}).get("complete_pct") is not None
                              and r["quality"]["complete_pct"] < 100], key=lambda x: x["complete_pct"])[:5],
        "speed_change_pct": round(median(sp), 1) if sp else None,
        "speed_items": len(sp),
        "save_tips": tips,
    }
