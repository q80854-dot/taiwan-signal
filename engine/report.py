"""給站主頁面看的彙整：把每個資料日、版本差異、盤點、掃描剖析縮成一頁看得完的內容。只讀，不連外。

完整明細（逐檔清單）在 /api/admin/engine?full=1。
"""
import logging
import os
from typing import Dict, List, Optional

from . import accuracy, adjcmp, audit as _audit, bardiff, barwatch, catalog, checks, impact, inputwatch, observe, prof, rules, score, store

RECENT = 10


def _quality(r: Dict) -> str:
    """只給站主看的品質碼（見 rules.quality）。"""
    warn = ((r["detail"].get("rules") or {}).get("status") or "complete") in ("partial", "gaps", "error")
    return rules.quality(r["status"], bool(r["settled_at"]) or len(r["data_date"]) == 7,      # 月資料過了期限內容就不再變，沒有隔天複查
                         r["data_date"] == observe._now().strftime("%Y-%m-%d"), warn)


def _day(r: Dict) -> Dict:
    d = r["detail"]
    miss, old = d.get("missing") or [], d.get("persistent") or []
    return {"date": r["data_date"], "status": r["status"], "n_rows": r["n_rows"], "n_expected": r["n_expected"],
            "n_missing": r["n_missing"], "missing": (miss + old)[:20],
            "explained": {k: v.get("n") for k, v in (d.get("explained") or {}).items()}, "notes": d.get("notes") or [],
            "versions": r["versions"], "checked_at": r["checked_at"], "settled": bool(r["settled_at"]),
            "last_miss": r["last_error"], "raw_skipped": d.get("raw_skipped"),
            "rules": d.get("rules"), "quality": _quality(r)}


def datasets() -> List[Dict]:
    by: Dict[str, List[Dict]] = {}
    for r in store.days(RECENT * len(catalog.DATASETS) * 2):
        by.setdefault(r["dataset"], []).append(r)
    out = []
    for ds in catalog.DATASETS.values():
        rows = by.get(ds.key, [])
        out.append({"key": ds.key, "name": ds.name, "judged": ds.rule != "present", "last": _day(rows[0]) if rows else None,
                    "recent": [{"date": r["data_date"], "status": r["status"]} for r in rows[:RECENT]][::-1]})
    return out


def audit(s: Optional[Dict]) -> Optional[Dict]:
    """盤點結果的合計。還沒跑到的部分回 None，不用 0 代替。"""
    if not s:
        return None
    loc = s.get("local") or {}
    bars, close = loc.get("bars") or {}, loc.get("close") or {}
    inst = s.get("inst")
    ok = [r for r in inst or [] if "error" not in r]
    brief = _audit.inst_brief(ok)
    scopes = [x for x in s.get("inst_scope") or [] if x]
    return {
        "done": s.get("done"), "local_at": s.get("local_at"),
        "bars": None if not loc else {k: bars.get(k) for k in ("total", "tickers", "first", "last", "distinct_bad", "rules",
                                                              "non_trading_rows", "error")},
        "close": None if not loc else {"days": len(close.get("days") or []), "missing_total": close.get("missing_total"),
                                       "error": close.get("error")},
        "inst": None if inst is None else {
            "done": bool(s.get("inst_done")), "stopped": s.get("inst_stopped") if not s.get("inst_done") else None,
            "compared": len(ok), "failed": len({r["date"] for r in inst if "error" in r} - {r["date"] for r in ok}),
            "days_affected": sum(1 for r in ok if r["missing"] or r["extra"] or r["changed"]),
            "missing": sum(len(r["missing"]) for r in ok), "changed": sum(len(r["changed"]) for r in ok),
            "real": brief["real"], "near": brief["near"], "top": [{k: d[k] for k in ("date", "missing", "real")} for d in brief["top"]],
            "extra": sum(len(r["extra"]) for r in ok),
            "scope": {k: sum(x.get(k) or 0 for x in scopes) for k in ("shadow_rows", "shadow_closed", "signals")} if scopes else None},
        "revenue": [{"period": r["period"], "error": r.get("error"), "official": r.get("official"), "db": r.get("db"),
                     **{k: (len(r[k]) if k in r else None) for k in ("missing", "extra")},
                     "changed": len(_audit.rev_changed(r["changed"])) if "changed" in r else None} for r in s.get("revenue") or []]}


def profile(rows: Optional[List[Dict]]) -> Optional[Dict]:
    if not rows:
        return None
    r = rows[0]
    return {"at": r.get("at"), "wall_sec": r.get("wall_sec"), "cpu_sec": r.get("cpu_sec"), "runs": len(rows),
            "threads": [{"name": k, "cpu_sec": v} for k, v in (r.get("cpu_by_thread") or {}).items()][:6],
            "top": (r.get("own_functions") or [])[:8]}


def _impact(names: Dict) -> Dict:
    v = impact.snapshot()
    return {**v, "hits": [{**h, "name": names.get(h["dataset"], h["dataset"])} for h in (v.get("hits") or [])[:30]]}


def _safe(fn) -> Dict:
    """成績單、掃描輸入讀不到時只有那一格顯示讀取失敗，其他照常。"""
    try:
        return fn()
    except Exception as e:
        logging.getLogger(__name__).warning(f"engine report {getattr(fn, '__module__', '')}：{type(e).__name__}")
        return {"error": True}


def summary() -> Dict:
    from state_store import store as st
    names = {d.key: d.name for d in catalog.DATASETS.values()}
    ch = store.changes(30)
    cap = float(os.environ.get("ENGINE_RAW_MAX_MB") or store.RAW_MAX_MB_DEFAULT)
    return {"enabled": observe.enabled(), "profile_enabled": prof.enabled(), "at": observe._now().isoformat(timespec="seconds"),
            "raw_mb": round(store.raw_usage_mb(), 1), "raw_max_mb": cap, "raw_full_in": store.raw_full_in(cap),
            "score": _safe(score.build), "accuracy": _safe(accuracy.view), "web": _safe(score.web), "inputs": _safe(inputwatch.snapshot), "datasets": datasets(),
            "changes": [{"name": names.get(c["dataset"], c["dataset"]), "date": c["data_date"], "item": c["item"], "kind": c["kind"],
                         "fields": c["fields"], "seen_at": c["seen_at"]} for c in ch],
            "bar_watch": barwatch.snapshot(st), "bar_diff": bardiff.snapshot(), "adj_compare": adjcmp.snapshot(), "impact": _impact(names), "checks": checks.snapshot(),
            "audit": audit(st.get_meta("engine_audit", None)), "profile": profile(st.get_meta("engine_scan_profile", None))}
