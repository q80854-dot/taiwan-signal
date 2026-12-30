"""健康狀態、健康分數與服務指標（2026-12-25 v2；做法參考 Dagster asset health、Elementary data health、Google SRE 資料管線 SLO）。

每項資料的健康＝三個面向取最差（Dagster）：
  新鮮度  資料日期是不是應有日期（freshness.status：正常／落後／日期異常／未知）
  抓取    最近幾次抓取（成功、只拿到舊日期、失敗、被擋）
  校驗    官方恆等式、範圍、學出來的範圍、跨來源比對
任何一個面向不知道就算「未評估」那一面，三面都不知道才整項「未評估」；不推定正常。
健康分數（0–100，Elementary 作法）：正常 100、需留意 50、異常 0，依重要性加權（關鍵資料 3 倍）；未評估的不計分。
服務指標（近 14 天，只算交易日）：
  準時率    當天在「設定的公布時間＋60 分鐘」以前就拿到資料的天數比例（目標 95%）
  抓取成功率 成功或拿到舊日期（來源還沒更新，不算失敗）÷ 全部嘗試（尚未公布不算）（目標 98%）
  校驗通過率 有校驗的天裡，當天最差結果是通過的比例（目標 99%）
這些是監控用的數字，不進策略、不影響訊號。
"""
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

TZ = timezone(timedelta(hours=8))
OK, WARN, FAIL, UNKNOWN = "ok", "warn", "fail", "unknown"
_RANK = {OK: 0, UNKNOWN: -1, WARN: 1, FAIL: 2}
ZH = {OK: "正常", WARN: "需留意", FAIL: "異常", UNKNOWN: "未評估"}
GRACE_MIN = 60
TARGETS = {"on_time": 95.0, "success": 98.0, "checks": 99.0, "backup": 100.0}


def worst(*sts: str) -> str:
    known = [s for s in sts if s in (OK, WARN, FAIL)]
    return max(known, key=lambda s: _RANK[s]) if known else UNKNOWN


def fresh_state(f: Optional[Dict]) -> Dict:
    st = (f or {}).get("status")
    if st == "ok":
        return {"st": OK, "why": "資料日期是應有日期"}
    if st == "late":
        return {"st": WARN, "why": f"資料停在 {f.get('date') or '—'}，應有 {f.get('expected') or '—'}"}
    if st == "abnormal":
        return {"st": FAIL, "why": f"資料日期 {f.get('date') or '—'} 不合理（未來日或格式錯）"}
    if f is None:
        return {"st": UNKNOWN, "why": "不定期資料，沒有固定的應有日期"}
    return {"st": UNKNOWN, "why": "日期還不能判斷（休市表不確定或還沒抓過）"}


def fetch_state(ring_recent: List[Dict]) -> Dict:
    """ring_recent：這項資料跨來源、依時間排序的最近抓取（新的在後）。"""
    rs = [r for r in ring_recent if r.get("st") not in ("empty",)]
    if not rs:
        return {"st": UNKNOWN, "why": "還沒有抓取紀錄（或只有「尚未公布」）"}
    last = rs[-1]
    if last["st"] in ("ok", "stale"):
        return {"st": OK, "why": "最近一次抓取成功" + ("（來源還沒更新，拿到舊日期）" if last["st"] == "stale" else "")}
    tail = 0
    for r in reversed(rs):
        if r["st"] in ("ok", "stale"):
            break
        tail += 1
    if tail >= 3:
        return {"st": FAIL, "why": f"連續 {tail} 次抓取失敗"}
    return {"st": WARN, "why": f"最近 {tail} 次抓取失敗，之前成功過"}


def check_state(checks: List[Dict]) -> Dict:
    st = [c.get("status") for c in checks or []]
    if "fail" in st:
        bad = [c["check"] for c in checks if c.get("status") == "fail"]
        return {"st": FAIL, "why": "校驗不通過：" + "、".join(bad[:3])}
    if "warn" in st:
        bad = [c["check"] for c in checks if c.get("status") == "warn"]
        return {"st": WARN, "why": "需人工確認：" + "、".join(bad[:3])}
    if "pass" in st:
        return {"st": OK, "why": f"{st.count('pass')} 項校驗通過"}
    return {"st": UNKNOWN, "why": "這項還沒有校驗規則或還沒有資料可驗"}


def item_health(f: Optional[Dict], recent: List[Dict], checks: List[Dict]) -> Dict:
    parts = {"fresh": fresh_state(f), "fetch": fetch_state(recent), "check": check_state(checks)}
    st = worst(*(p["st"] for p in parts.values()))
    drv = [p["why"] for k, p in parts.items() if p["st"] == st and st != UNKNOWN]
    return {"st": st, "st_zh": ZH[st], "parts": parts, "why": drv[0] if drv else parts["fresh"]["why"]}


def health_score(items: List[Dict]) -> Dict:
    num = den = 0.0
    unknown = 0
    for i in items:
        st = (i.get("health") or {}).get("st")
        w = 3.0 if i.get("importance") == "critical" else 1.0
        if st == UNKNOWN or st is None:
            unknown += 1
            continue
        num += w * {OK: 100, WARN: 50, FAIL: 0}[st]
        den += w
    score = round(num / den) if den else None
    bad = [i for i in items if (i.get("health") or {}).get("st") == FAIL]
    warn = [i for i in items if (i.get("health") or {}).get("st") == WARN]
    crit_bad = [i for i in bad if i.get("importance") == "critical"]
    if score is None:
        verdict, text = UNKNOWN, "資料還在收集，暫時無法給出結論（系統剛重新啟動或還沒抓過）。"
    elif crit_bad:
        verdict = FAIL
        text = "關鍵資料出問題：" + "、".join(f"{i['name']}（{i['health']['why']}）" for i in crit_bad[:2]) + "。"
    elif bad or warn:
        verdict = WARN
        n = len(bad) + len(warn)
        text = f"大致正常，{n} 項要留意：" + "、".join(f"{i['name']}（{i['health']['why']}）" for i in (bad + warn)[:2]) + "。"
    else:
        verdict = OK
        text = f"資料都正常：{len(items) - unknown} 項已評估，全部通過。"
    if unknown and score is not None:
        text += f"另有 {unknown} 項未評估。"
    drivers = [{"key": i["key"], "name": i["name"], "st": i["health"]["st"], "reason": i["health"]["why"]}
               for i in sorted(bad + warn, key=lambda x: (0 if x["health"]["st"] == FAIL else 1,
                                                         0 if x.get("importance") == "critical" else 1))][:3]
    return {"score": score, "verdict": verdict, "verdict_zh": ZH[verdict], "text": text, "drivers": drivers,
            "unknown_n": unknown, "counts": {s: sum(1 for i in items if (i.get("health") or {}).get("st") == s)
                                              for s in (OK, WARN, FAIL, UNKNOWN)}}


def _publish_min(hm: str) -> Optional[int]:
    try:
        h, m = (int(x) for x in hm.split(":"))
        return h * 60 + m
    except Exception:
        return None


def day_list(n: int = 14, now: Optional[datetime] = None) -> List[Dict]:
    """近 n 個日曆日（新的在後），附是否交易日（官方休市表；讀不到就標 unknown，不猜）。"""
    now = now or datetime.now(TZ)
    out = []
    for i in range(n - 1, -1, -1):
        d = now - timedelta(days=i)
        kind = "trade"
        if d.weekday() >= 5:
            kind = "weekend"
        else:
            try:
                import freshness
                kind = "holiday" if freshness._holiday_strict(d) else "trade"
            except Exception:
                kind = "unknown"
        out.append({"d": d.strftime("%Y-%m-%d"), "md": f"{d.month}/{d.day}", "wd": "一二三四五六日"[d.weekday()],
                    "kind": kind})
    return out


def not_due(d: str, it: Dict, now: Optional[datetime] = None) -> bool:
    """這一天還不能算「該拿到了」：就是今天，而且還沒過公布時間＋寬限（沒有設定公布時間的，今天一律還不算）。"""
    now = now or datetime.now(TZ)
    if d != now.strftime("%Y-%m-%d"):
        return False
    pm = _publish_min(it.get("publish") or "")
    return pm is None or now.hour * 60 + now.minute <= pm + GRACE_MIN


def cell(c: Optional[Dict], it: Dict, kind: str) -> Dict:
    """熱圖一格：當天最終結果。休市日照實標「休」，不算落後。"""
    from . import history
    st = history.day_status(c)
    pm = _publish_min(it.get("publish") or "")
    late = None
    if c and c.get("first_ok") is not None and pm is not None and it.get("cadence") == "daily":
        late = c["first_ok"] - pm
    out = {"st": st, "kind": kind}
    if c:
        ms = sorted(c.get("ms") or [])
        out.update({"n": c.get("n", 0), "ok": c.get("ok", 0), "fail": c.get("fail", 0), "blocked": c.get("blocked", 0),
                    "first_ok": c.get("first_ok"), "src": c.get("src"), "backup": bool(c.get("backup")),
                    "ck": c.get("ck"), "x": c.get("x"), "p50": ms[len(ms) // 2] if ms else None, "late_min": late})
        if st == "ok" and late is not None and late > GRACE_MIN and kind == "trade":
            out["st"] = "late"
    return out


def slo(items: List[Dict], days: List[Dict], now: Optional[datetime] = None) -> List[Dict]:
    """近 14 天的服務指標，每項附每日數列（沒有紀錄的日子是 null，不補值；抓了一整天都沒拿到＝不準時）。"""
    trade = [d["d"] for d in days if d["kind"] == "trade"]
    series = {"on_time": [], "success": [], "checks": []}
    tot = {"on_time": [0, 0], "success": [0, 0], "checks": [0, 0]}
    for d in days:
        if d["d"] not in trade:
            for k in series:
                series[k].append(None)
            continue
        a = {"on_time": [0, 0], "success": [0, 0], "checks": [0, 0]}
        for i in items:
            c = (i.get("_daily") or {}).get(d["d"])
            if not c:
                continue
            if i.get("cadence") == "daily" and (c.get("first_ok") is not None or c.get("n")):
                pm, got = _publish_min(i.get("publish") or ""), c.get("first_ok")
                if pm is not None and not (got is None and not_due(d["d"], i, now)):
                    a["on_time"][1] += 1
                    a["on_time"][0] += 1 if got is not None and got <= pm + GRACE_MIN else 0
            att = c.get("ok", 0) + c.get("stale", 0) + c.get("fail", 0)
            a["success"][0] += c.get("ok", 0) + c.get("stale", 0)
            a["success"][1] += att
            if c.get("ck") in ("pass", "warn", "fail"):
                a["checks"][1] += 1
                a["checks"][0] += 1 if c["ck"] == "pass" else 0
        for k in series:
            series[k].append(round(100.0 * a[k][0] / a[k][1], 1) if a[k][1] else None)
            tot[k][0] += a[k][0]
            tot[k][1] += a[k][1]
    def val(k):
        return round(100.0 * tot[k][0] / tot[k][1], 1) if tot[k][1] else None
    bk = sum(1 for i in items if i.get("independent_backup"))
    return [
        {"key": "on_time", "label": "準時率", "value": val("on_time"), "target": TARGETS["on_time"], "unit": "%",
         "series": series["on_time"], "help": "交易日在設定的公布時間＋60 分鐘內拿到資料的比例"},
        {"key": "success", "label": "抓取成功率", "value": val("success"), "target": TARGETS["success"], "unit": "%",
         "series": series["success"], "help": "成功或拿到舊日期 ÷ 全部嘗試（尚未公布不算失敗）"},
        {"key": "checks", "label": "校驗通過率", "value": val("checks"), "target": TARGETS["checks"], "unit": "%",
         "series": series["checks"], "help": "有校驗的資料日中，當天全部通過的比例"},
        {"key": "backup", "label": "備援覆蓋", "value": round(100.0 * bk / len(items), 1) if items else None,
         "target": TARGETS["backup"], "unit": "%", "series": None,
         "help": f"{len(items)} 項中有 {bk} 項有不同主機或不同公司的備援", "frac": f"{bk}/{len(items)}"},
    ]
