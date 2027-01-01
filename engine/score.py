"""資料成績單（2026-12-31）：把已經存在各處的紀錄，照資料日合成一天一列。只讀、不連外、不寫資料；讀不到的欄位留 None，不補 0。

  到齊    engine_day：有「應有清單」的官方資料，應有幾筆、缺幾筆（有官方原因的不算缺）
  不符    bardiff：掃描存下的收盤價和官方原始檔不同的檔數（除權息、還原價另計，不算不符）
  更正    engine_change：官方事後改過的筆數
  連線    crawler.speed：當天各來源的請求數與成功數（拿到可讀的內容才算成功）
  偏少    inputwatch：當天幾場掃描的輸入比平常少
  網站    mem_watch：全站請求中伺服器錯誤的比例（不含健康檢查；平台重啟瞬間回的 502 程式看不到）
  取得    crawler.speed：當天問過的每一項資料，不論靠哪個來源，最後有沒有拿到一次可讀的內容
"""
import logging
import math
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

from . import store as es

logger = logging.getLogger(__name__)
_TPE = timezone(timedelta(hours=8))
DAYS = 20
TARGET_PCT = 100.0                   # 站主 1/1：以 100% 為目標（12/30 原訂 99.6%）
TARGET_ERR_PCT = 0.03                # 站主 12/30：錯誤率 0.03% 以下
ERR_MIN_N = 10000                    # 一次錯誤就佔 0.01%：累積到這麼多次請求才下結論


def pct_floor(ok: int, n: int) -> Optional[float]:
    """無條件捨去到小數兩位：差一筆就不會顯示 100%。"""
    return math.floor(ok * 10000 / n) / 100 if n else None


def pct_ceil(bad: int, n: int) -> Optional[float]:
    """錯誤率無條件進位到小數兩位：有錯就不會顯示 0%。"""
    return math.ceil(bad * 10000 / n) / 100 if n else None


def _engine(lo: str, today: str) -> Dict[str, Dict]:
    with es._db() as c:
        rows = c.execute("SELECT data_date, status, n_expected, n_missing FROM engine_day WHERE data_date>=? AND data_date<?", (lo, today)).fetchall()
        chg = c.execute("SELECT data_date, COUNT(*) AS n FROM engine_change WHERE kind='changed' AND data_date>=? AND data_date<? GROUP BY data_date",
                        (lo, today)).fetchall()
    out: Dict[str, Dict] = {}
    for r in rows:
        if len(r["data_date"]) != 10:                          # 月資料另有期限，不混進每日
            continue
        d = out.setdefault(r["data_date"], {"sets": 0, "sets_bad": 0, "expected": 0, "missing": 0, "changed": 0})
        if r["status"] in ("error", "partial", "not_published"):
            d["sets_bad"] += 1
        d["sets"] += 1
        if r["n_expected"] is not None:
            d["expected"] += r["n_expected"]
            d["missing"] += r["n_missing"] or 0
    for r in chg:
        if r["data_date"] in out:
            out[r["data_date"]]["changed"] = r["n"]
    return out


def _bars() -> Dict[str, Dict]:
    from state_store import store
    from . import bardiff
    st, v = store.read_meta(bardiff.KEY)
    if st == "error":
        raise RuntimeError("讀不到收盤核對紀錄")
    out = {}
    for x in v or []:
        by = (x.get("by_source") or {}).values()
        out[x.get("date")] = {"compared": sum(s.get("same", 0) + s.get("price", 0) + s.get("volume", 0) for s in by), "diff": sum(s.get("price", 0) for s in by)}
    return out


def _requests() -> Dict[str, Dict]:
    from crawler import registry, speed
    out = {}
    for d, pairs in speed.table().items():
        n, ok = sum(c.get("n") or 0 for c in pairs.values()), sum(c.get("ok") or 0 for c in pairs.values())
        by: Dict[str, List[int]] = {}
        items: Dict[str, int] = {}
        for k, c in pairs.items():
            it_, _, sid = k.partition("|")
            try:
                sid = registry.source_name(it_, sid)
            except Exception:
                pass                                       # 已經下架的項目：照代號列
            a = by.setdefault(sid, [0, 0])
            a[0] += c.get("n") or 0
            a[1] += c.get("bad") or 0
            it = k.split("|", 1)[0]
            items[it] = items.get(it, 0) + (c.get("ok") or 0)
        out[d] = {"req": n, "req_ok": ok, "items": len(items), "items_ok": sum(1 for v in items.values() if v),
                  "items_bad": sorted(k for k, v in items.items() if not v)[:20], "worst": [{"source": s, "n": a, "bad": b} for s, (a, b) in sorted(by.items(), key=lambda x: -x[1][1])[:5] if b]}
    return out


def _short() -> Dict[str, Dict]:
    from state_store import store
    from . import inputwatch
    st, v = store.read_meta(inputwatch.KEY)
    if st == "error":
        raise RuntimeError("讀不到掃描輸入紀錄")
    out: Dict[str, Dict] = {}
    for x in (v or {}).get("runs") or []:
        d = out.setdefault(str(x.get("at"))[:10], {"scans": 0, "scans_short": 0})
        d["scans"] += 1
        d["scans_short"] += 1 if any(r.get("short") for r in x.get("rows") or []) else 0
    return out


def web(now: Optional[datetime] = None, days: int = 14) -> Dict:
    """網站錯誤率：近 days 天每天與合計。累積不到 ERR_MIN_N 次請求時 enough＝False，只顯示數字、不判定達標。"""
    import mem_watch
    h = mem_watch.http_history(days, now)
    n, err = sum(x["n"] for x in h.values()), sum(x["err"] for x in h.values())
    by: Dict[str, int] = {}
    for x in h.values():
        for k, c in x["by"].items():
            by[k] = by.get(k, 0) + c
    pct = pct_ceil(err, n)
    return {"target_pct": TARGET_ERR_PCT, "n": n, "err": err, "pct": pct, "enough": n >= ERR_MIN_N, "min_n": ERR_MIN_N,
            "ok": bool(n >= ERR_MIN_N and err * 100 <= TARGET_ERR_PCT * n),
            "retry": sum(x["retry"] for x in h.values()), "retry_err": sum(x["retry_err"] for x in h.values()),
            "top": sorted(by.items(), key=lambda x: -x[1])[:10],
            "days": [{"date": d, "n": h[d]["n"], "err": h[d]["err"], "p95_ms": h[d]["p95_ms"]} for d in sorted(h, reverse=True)]}


def build(now: Optional[datetime] = None) -> Dict:
    now = now or datetime.now(_TPE)
    today, lo = now.strftime("%Y-%m-%d"), (now - timedelta(days=DAYS * 2)).strftime("%Y-%m-%d")
    base, failed = _engine(lo, today), []
    for name, fn in (("收盤核對", _bars), ("連線次數", _requests), ("掃描輸入", _short)):
        try:
            got = fn()
        except Exception as e:
            logger.warning(f"資料成績單 {name}：{type(e).__name__}")
            failed.append(name)
            continue
        for d, r in base.items():
            r.update(got.get(d) or {})
    days = []
    for d in sorted(base, reverse=True)[:DAYS]:
        r = base[d]
        days.append({"date": d, **r, "complete_pct": pct_floor(r["expected"] - r["missing"], r["expected"])})
    judged = [x for x in days if x["complete_pct"] is not None]
    e, m = sum(x["expected"] for x in judged), sum(x["missing"] for x in judged)
    it, it_ok = sum(x.get("items") or 0 for x in days), sum(x.get("items_ok") or 0 for x in days)
    cmp_, dif = sum(x.get("compared") or 0 for x in days), sum(x.get("diff") or 0 for x in days)
    return {"target_pct": TARGET_PCT, "days": days, "failed": failed, "n_days": len(judged), "need_days": DAYS,
            "complete_pct": pct_floor(e - m, e), "days_ok": sum(1 for x in judged if x["complete_pct"] >= TARGET_PCT and not x["sets_bad"]),
            "items": it, "items_ok": it_ok, "items_pct": pct_floor(it_ok, it), "compared": cmp_, "diff": dif}


def log_line(now: Optional[datetime] = None) -> Optional[str]:
    """每天早上寫一行到日誌（最近一個資料日），日後可以直接從日誌看趨勢。"""
    s = build(now)
    if not s["days"]:
        return None
    x, v = s["days"][0], lambda k: "—" if s["days"][0].get(k) is None else f"{s['days'][0][k]:,}"
    top = "、".join(f"{w['source']} {w['bad']}／{w['n']}" for w in x.get("worst") or [])
    rate = f"（{pct_floor(x['req_ok'], x['req'])}%{'；失敗最多：' + top if top else ''}）" if x.get("req") else ""
    line = (f"資料成績單 {x['date']}：到齊 {v('complete_pct')}%（應有 {v('expected')}、缺 {v('missing')}，{x['sets']} 份資料中 {x['sets_bad']} 份沒拿齊）、"
            f"收盤不符 {v('diff')}／{v('compared')} 檔、官方更正 {v('changed')} 筆、項目取得 {v('items_ok')}／{v('items')}{'（沒拿到：' + '、'.join(x['items_bad']) + '）' if x.get('items_bad') else ''}、請求成功 {v('req_ok')}／{v('req')}{rate}、掃描輸入偏少 {v('scans_short')}／{v('scans')} 場")
    logger.info(line)
    try:
        w = web(now)
        y = next((q for q in w["days"] if q["date"] < (now or datetime.now(_TPE)).strftime("%Y-%m-%d")), None)
        if y:
            logger.info(f"網站 {y['date']}：請求 {y['n']:,}、伺服器錯誤 {y['err']}、95% 在 {y['p95_ms']} 毫秒內；近 14 天錯誤率 {w['pct']}%（{w['err']}／{w['n']:,}，"
                        f"目標 {TARGET_ERR_PCT}%）" + ("" if not w["top"] else "；最多的是 " + "、".join(f"{k} {c} 次" for k, c in w["top"][:3])))
    except Exception as e:
        logger.warning(f"網站錯誤率：{type(e).__name__}")
    return line
