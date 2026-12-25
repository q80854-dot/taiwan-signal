"""站主監控總表（/api/admin/crawler）。只讀記憶體與資料庫 meta，不對外連線。"""
import logging
import sys
import time
from typing import Dict, List

from . import ledger, planner, registry, validate

logger = logging.getLogger(__name__)

_ST_ZH = {"ok": "正常", "late": "落後", "unknown": "未知", "abnormal": "日期異常"}


def _fresh() -> Dict[str, Dict]:
    try:
        import freshness
        return {i["key"]: i for i in (freshness.status().get("items") or [])}
    except Exception as e:
        logger.debug(f"crawler monitor freshness: {e}")
        return {}


def _hosts() -> Dict[str, Dict]:
    try:
        import source_health
        return {r["host"]: r for r in (source_health.snapshot().get("sources") or [])}
    except Exception:
        return {}


def _diags(n: int = 10) -> List[Dict]:
    try:
        from state_store import store
        lst = list(store.get_meta("crawler_diag") or [])[-n:]
        out = []
        for d in reversed(lst):
            r = {k: d.get(k) for k in ("at", "kind", "code", "ctype", "detail")}
            r["item"] = registry.get(d.get("item") or "").get("name", d.get("item"))
            r["source"] = registry.source_name(d.get("item") or "", d.get("source") or "")
            out.append(r)
        return out
    except Exception:
        return []


def _size_kb(snap: Dict) -> int:
    try:
        n = sys.getsizeof(snap["rings"])
        for v in snap["rings"].values():
            n += sys.getsizeof(v) + sum(sys.getsizeof(r) for r in v)
        return int(n / 1024) + 1
    except Exception:
        return 0


def _last_ok(snap: Dict, key: str) -> Dict:
    best = {}
    for k, ring in snap["rings"].items():
        if not k.startswith(key + "|"):
            continue
        for r in reversed(ring):
            if r.get("status") == "ok":
                if not best or r["at"] > best["at"]:
                    best = {"at": r["at"], "source": registry.source_name(key, k.split("|", 1)[1]), "as_of": r.get("as_of")}
                break
    return best


def snapshot() -> Dict:
    snap = ledger.snapshot()
    fresh = _fresh()
    hosts = _hosts()
    try:
        checks = validate.run_all()
    except Exception:
        checks = {}
    items = []
    for it in registry.ITEMS:
        f = fresh.get(it.get("freshness") or "") or {}
        last = snap["last"].get(it["key"]) or {}
        rk = planner.ranking(it["key"], snap)
        win = planner.window(it["key"])
        srcs = []
        for s in it["sources"]:
            h = hosts.get(s["host"]) or {}
            srcs.append({"id": s["id"], "name": s["name"], "tier": s["tier"], "note": s.get("note") or "",
                         "host_state": h.get("state"), "host_rate": h.get("success_rate"), "host_err": h.get("last_err")})
        first = it["sources"][0]["id"] if it["sources"] else None
        using_backup = bool(last.get("source") and last.get("status") == "ok" and last["source"] != first)
        items.append({
            "key": it["key"], "name": it["name"], "cadence": it["cadence"], "publish": it.get("publish") or "",
            "date": f.get("date") if f else last.get("as_of"), "expected": f.get("expected") if f else None,
            "status": f.get("status") if f else None, "status_zh": _ST_ZH.get(f.get("status")) if f else None,
            "last": ({"source": registry.source_name(it["key"], last.get("source")), "status": last.get("status"),
                      "at": last.get("at"), "as_of": last.get("as_of"), "err": last.get("err")} if last else None),
            "using_backup": using_backup, "independent_backup": registry.independent_backup(it),
            "sources": srcs, "ranking": rk, "learned": win, "on_fail": it.get("on_fail") or "",
            "candidates": registry.CANDIDATES.get(it["key"], []),
            "use": registry.USES.get(it["key"], ""),
            "last_ok": _last_ok(snap, it["key"]) or None,
            "checks": checks.get(it["key"]) or [],
            "check_status": validate.worst(checks.get(it["key"]) or []) if checks.get(it["key"]) else None,
        })
    now = time.time()
    infl = [{"item": registry.get(x["item"]).get("name", x["item"]), "source": registry.source_name(x["item"], x["source"]),
             "secs": round(now - x["started"], 1)} for x in snap["inflight"]]
    single = [i["name"] for i in items if not i["independent_backup"]]
    try:
        import taifex
        tb = dict(taifex._web_block)
    except Exception:
        tb = {}
    return {
        "at": now,
        "summary": {"items": len(items), "late": sum(1 for i in items if i["status"] == "late"),
                    "using_backup": sum(1 for i in items if i["using_backup"]), "single_source": len(single),
                    "inflight": len(infl), "memory_kb": _size_kb(snap),
                    "suggestions": sum(1 for i in items if (i["ranking"] or {}).get("suggest") or (i["learned"] or {}).get("suggest")),
                    "failures": len(ledger.failbook()),
                    "checked": sum(1 for i in items if i["check_status"] in ("pass", "warn", "fail")),
                    "check_fail": sum(1 for i in items if i["check_status"] == "fail"),
                    "check_warn": sum(1 for i in items if i["check_status"] == "warn")},
        "cross": validate.cross_results(),
        "items": items, "single_source": single, "inflight": infl,
        "events": list(reversed(snap["events"]))[:30], "diagnoses": _diags(),
        "improvements": planner.improvements(),
        "blocks": {"taifex_web": {"blocked": bool(tb.get("since")) and now < (tb.get("until") or 0),
                                  "since": tb.get("since"), "retry_at": tb.get("until") or None}},
        "mode": "影子模式：排名與試抓時間只提出建議，不改正式抓取（第 5 階段經站主核准後才套用）",
    }
