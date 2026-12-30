"""掃描輸入是不是只到了一部分（2026-12-31，站主「好好規劃、分析該如何改善準確率」第一階段）。**只記錄、只通知**：
不擋掃描、不改任何清單；掃描、評分、風控都不讀這裡的結果。不連外，只看掃描剛用過的那份快取與已存的名單。

來源整個抓不到時，系統本來就會換備援或標示過期；只回一部分時（例如上市行情 1,000 檔只來 400 檔），原本會照單採用、
沒有人知道。每場掃描結束後把四份輸入和「平常那份」比一次：
  quote   上市／上櫃日行情    少掉的股票這一場沒有被掃描
  revenue 月營收              少掉的公司當成「沒有資料」，原本會因年增率過低被擋下的不再被擋
  value   估值                少掉的檔基本面分數少一段
  exdiv   除權息預告          還沒到期卻從名單消失的，除權息前不再避開
「平常那份」＝最近一次檔數正常的那份代號。連續 SETTLE_DAYS 個不同日期都維持較少的檔數，就當成新的常態（下市、制度改變）。
"""
import logging
import threading
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Set

logger = logging.getLogger(__name__)
KEY = "input_watch"
KEEP_RUNS = 120               # 一天 5 場，約 24 個交易日
SETTLE_DAYS = 5
_TPE = timezone(timedelta(hours=8))
_lock = threading.Lock()
MARKETS = ("上市", "上櫃")
KINDS = {                     # 名稱、少於平常幾成算異常、少掉會怎樣
    "quote": ("日行情", 0.85, "這些股票這一場沒有被掃描"),
    "revenue": ("月營收", 0.90, "這些公司這一場當成沒有月營收資料"),
    "value": ("估值", 0.80, "這些股票這一場沒有估值可參考"),
}
EXDIV = ("除權息預告", 3, 0.2)     # 至少消失 3 筆、而且超過兩成才算異常（單筆取消是正常的）


def _quote() -> Dict[str, Set[str]]:
    import stock_universe as su
    out: Dict[str, Set[str]] = {}
    for s in (su._raw_mem_cache or {}).get("stocks") or []:
        m = {"TSE": "上市", "OTC": "上櫃"}.get(s.get("market"))
        if m and s.get("code"):
            out.setdefault(m, set()).add(str(s["code"]))
    return out


def _by_source(rows, ok) -> Dict[str, Set[str]]:
    out: Dict[str, Set[str]] = {}
    for c, v in (rows or {}).items():
        src = str((v or {}).get("source") or "")
        m = "上櫃" if "tpex" in src or "otc" in src else "上市" if "twse" in src or "sii" in src else None
        if m and ok(v):
            out.setdefault(m, set()).add(str(c))
    return out


def _revenue() -> Dict[str, Set[str]]:
    import fundamentals as f
    return _by_source((f._cache.get("monthly_revenue") or {}).get("data"), lambda v: v.get("yoy_pct") is not None)


def _revenue_floor() -> Set[str]:
    """年增率低到會被擋下的公司（門檻由 fundamentals 定，這裡只讀）。"""
    import fundamentals as f
    return {str(c) for c, v in ((f._cache.get("monthly_revenue") or {}).get("data") or {}).items()
            if (v or {}).get("yoy_pct") is not None and v["yoy_pct"] <= f.REVENUE_YOY_HARD_FLOOR}


def _value() -> Dict[str, Set[str]]:
    import fundamentals as f
    return _by_source((f._cache.get("valuation_map") or {}).get("data"), lambda v: f.valuation_value_ok("pe", v.get("pe")))


def _exdiv(store) -> Optional[Dict[str, Set[str]]]:
    out = {}
    for m in MARKETS:
        st, v = store.read_meta(f"exdiv_last_good:{m}")
        if st == "error":
            return None
        if isinstance(v, dict) and isinstance(v.get("items"), list):
            out[m] = {f"{x.get('date')}|{x.get('code')}" for x in v["items"] if x.get("date") and x.get("code")}
    return out


def compare(kind: str, market: str, cur: Set[str], base: Optional[Dict], day: str) -> Dict:
    """一份輸入和平常那份比。回傳 {row, base}：row 給紀錄，base 是下次要用的「平常那份」。base 沒有＝第一次，只建立基準。"""
    old = set((base or {}).get("codes") or [])
    row = {"k": kind, "m": market, "n": len(cur), "base": len(old) or None, "lost": len(old - cur), "short": False}
    fresh = {"codes": sorted(cur), "day": day, "low_days": []}
    if not old:
        return {"row": row, "base": fresh if cur else None}
    if len(cur) >= KINDS[kind][1] * len(old):
        return {"row": row, "base": fresh}
    row["short"] = True
    days = sorted(set(base.get("low_days") or []) | {day})
    if cur and len(days) >= SETTLE_DAYS:                      # 好幾天都這樣：已經通知過，改以新的檔數為準
        return {"row": {**row, "settled": True}, "base": fresh}
    return {"row": row, "base": {**base, "low_days": days}}


def compare_exdiv(market: str, cur: Set[str], base: Optional[Dict], day: str) -> Dict:
    """今天之後才到期、卻從名單消失的除權息。基準保留還沒到期的舊列，下次出現才算回來。"""
    old = {x for x in (base or {}).get("codes") or [] if x.split("|", 1)[0] > day}
    gone = sorted(old - cur)
    short = len(gone) >= EXDIV[1] and len(gone) > EXDIV[2] * len(old)
    row = {"k": "exdiv", "m": market, "n": len(cur), "base": len(old) or None, "lost": len(gone), "short": short}
    days = sorted(set((base or {}).get("low_days") or []) | {day}) if short else []
    if short and len(days) < SETTLE_DAYS:
        return {"row": {**row, "gone": gone[:20]}, "base": {"codes": sorted(old | cur), "day": day, "low_days": days}}
    return {"row": row, "base": {"codes": sorted(cur), "day": day, "low_days": []} if cur else base}


def _text(rows: List[Dict]) -> str:
    out = []
    for r in rows:
        if r["k"] == "exdiv":
            out.append(f"{r['m']}{EXDIV[0]}：有 {r['lost']} 筆還沒到期就從名單消失（原本 {r['base']} 筆）。這些股票在除權息前可能不會被避開")
            continue
        name, _, effect = KINDS[r["k"]]
        more = f"；其中 {r['floor_lost']} 檔原本會因月營收年增率過低被排除" if r.get("floor_lost") else ""
        out.append(f"{r['m']}{name}：這次 {r['n']:,} 檔，平常 {r['base']:,} 檔。{effect}{more}")
    return "掃描用的資料比平常少：\n" + "\n".join("・" + x for x in out) + "\n系統只通知，沒有改動名單。詳細在系統工具頁的「資料成績單」。"


def run(slot: str, now: Optional[datetime] = None) -> Optional[str]:
    """一場掃描結束後呼叫。回傳要通知站主的文字；沒有異常回 None。讀不到基準時不比、不覆蓋。"""
    from state_store import store
    now = now or datetime.now(_TPE)
    day = now.strftime("%Y-%m-%d")
    with _lock:
        st, old = store.read_meta(KEY)
        if st == "error":
            logger.warning("掃描輸入檢查：讀不到先前的紀錄，這一場不比")
            return None
        old = old if isinstance(old, dict) else {}
        base, rows = dict(old.get("base") or {}), []
        for kind, fn in (("quote", _quote), ("revenue", _revenue), ("value", _value)):
            try:
                got = fn()
            except Exception as e:
                logger.warning(f"掃描輸入檢查 {kind}：{type(e).__name__}")
                continue
            if not got:                                       # 這一場完全沒有這份資料：既有的失敗告警已經會通知，這裡不當成「少一部分」
                continue
            for m in MARKETS:
                k = f"{kind}:{m}"
                r = compare(kind, m, got.get(m) or set(), base.get(k), day)
                if kind == "revenue" and r["row"]["short"]:
                    r["row"]["floor_lost"] = len((set((base.get("floor") or {}).get("codes") or []) & set((base.get(k) or {}).get("codes") or []))
                                                 - (got.get(m) or set()))
                rows.append(r["row"])
                if r["base"]:
                    base[k] = r["base"]
            if kind == "revenue" and not any(x["short"] for x in rows if x["k"] == "revenue"):
                base["floor"] = {"codes": sorted(_revenue_floor()), "day": day, "low_days": []}
        ex = _exdiv(store)
        for m, cur in (ex or {}).items():
            r = compare_exdiv(m, cur, base.get(f"exdiv:{m}"), day)
            rows.append(r["row"])
            if r["base"]:
                base[f"exdiv:{m}"] = r["base"]
        runs = [x for x in old.get("runs") or [] if isinstance(x, dict)]
        runs.append({"at": now.isoformat(timespec="seconds"), "slot": slot, "rows": rows})
        if not store.set_meta(KEY, {"base": base, "runs": runs[-KEEP_RUNS:]}):
            logger.warning("掃描輸入檢查：紀錄沒有寫進資料庫")
    logger.info("掃描輸入檢查：" + "、".join(f"{r['m']}{(KINDS.get(r['k']) or EXDIV)[0]} {r['n']}/{r['base'] or '—'}{'（偏少）' if r['short'] else ''}" for r in rows))
    bad = [r for r in rows if r["short"]]
    return _text(bad) if bad else None


def snapshot() -> Dict:
    """站主頁用：最近各場的檔數與偏少的項目，不含代號清單。"""
    from state_store import store
    st, v = store.read_meta(KEY)
    if st == "error":
        return {"error": True}
    runs = [x for x in (v or {}).get("runs") or [] if isinstance(x, dict)]
    return {"runs": list(reversed(runs))[:10], "n_runs": len(runs), "short_runs": sum(1 for x in runs if any(r.get("short") for r in x.get("rows") or [])),
            "since": runs[0]["at"] if runs else None}
