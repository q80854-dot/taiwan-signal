"""站主監控總表（/api/admin/crawler）。只讀記憶體與資料庫 meta，不對外連線。"""
import logging
import re
import sys
import time
from typing import Dict, List, Optional

from . import cards, clean, history, incidents, ledger, planner, proposals, quality, registry, review, scoring, speed, tune, validate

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
            r["id"] = int(round(float(d.get("at") or 0) * 1000))
            r["has_sample"] = bool(d.get("sample"))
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


def _recent(key: str, snap: Dict) -> List[Dict]:
    """這項資料最近的抓取（跨來源、依時間）：資料庫存的最近 40 筆＋本次開機後記憶體裡的，去重。"""
    seen, out = set(), []
    rows = list(history.recent(key))
    for k, ring in snap["rings"].items():
        if k.split("|", 1)[0] == key:
            src = k.split("|", 1)[1]
            rows += [{"at": r["at"], "src": src, "st": r.get("status"), "ms": r.get("ms"), "as_of": r.get("as_of"),
                      "err": r.get("err")} for r in ring]
    for r in sorted(rows, key=lambda r: r.get("at") or 0):
        sig = (round(r.get("at") or 0, 2), r.get("src"), r.get("st"))
        if sig in seen:
            continue
        seen.add(sig)
        out.append(r)
    return out[-40:]


def _pct(xs: List[float], q: float) -> Optional[float]:
    if not xs:
        return None
    s = sorted(xs)
    return s[min(len(s) - 1, max(0, int(round(q * (len(s) - 1)))))]


def _latency(key: str, recent: List[Dict]) -> List[Dict]:
    out = []
    for s in registry.get(key).get("sources") or []:
        ms = [r["ms"] for r in recent if r.get("src") == s["id"] and r.get("ms") is not None and r.get("st") in ("ok", "stale")]
        if ms:
            out.append({"name": s["name"], "n": len(ms), "p50": round(_pct(ms, .5)), "p90": round(_pct(ms, .9)),
                        "series": [round(x) for x in ms[-20:]]})
    return out


def _host_rows(hosts: Dict[str, Dict]) -> List[Dict]:
    used: Dict[str, List[str]] = {}
    for it in registry.ITEMS:
        for s in it["sources"]:
            if s["host"] not in ("local", "builtin") and "." in s["host"]:
                used.setdefault(s["host"], [])
                if it["name"] not in used[s["host"]]:
                    used[s["host"]].append(it["name"])
    out = []
    for h, names in used.items():
        r = hosts.get(h) or {}
        out.append({"host": h, "name": r.get("name") or h, "state": r.get("state") or "unknown",
                    "rate": r.get("success_rate"), "attempts": r.get("attempts"), "fails": r.get("fails"),
                    "last_code": r.get("last_code"), "last_ms": r.get("last_ms"),
                    "last_ok_ago": r.get("last_success_ago"), "last_try_ago": r.get("last_attempt_ago"),
                    "err": r.get("last_err"), "items": names})
    rank = {"down": 0, "limited": 1, "warn": 2, "unknown": 3, "ok": 4}
    out.sort(key=lambda x: (rank.get(x["state"], 3), x["host"]))
    return out


def _tx_current() -> set:
    """期交所四項裡，手上已是應有最新一天的（公布時間 15:30 後再等 60 分鐘才算晚；沒有各自的新鮮度，直接看手上的日期）。"""
    try:
        import taifex
        late = taifex.pending(now=taifex._tpe_now() - taifex.timedelta(minutes=90))
        return {v for k, v in taifex._CRAWL_ITEM.items() if k not in late}
    except Exception:
        return set()


def _site_guard() -> Dict:
    """本站自己的防爬保護（protect.py）：每 IP 頻率上限、重查詢限流、反覆被拒暫時封鎖。只讀計數。"""
    try:
        import protect
        st = dict(protect.STATS)
        return {"rate_limit": getattr(protect, "RATE_LIMIT", None), "heavy_limit": getattr(protect, "HEAVY_LIMIT", None),
                "limited": st.get("limited", 0), "banned": st.get("banned", 0), "bad_param": st.get("bad_param", 0),
                "busy": st.get("busy", 0)}
    except Exception:
        return {}


def _scan_recon() -> Optional[Dict]:
    """最近一場掃描的「日 K 收盤對官方收盤」核對結果（scanner 寫的掃描稽核）；讀不到或還沒掃描回 None。"""
    try:
        import state_store
        a = state_store.store.get_meta("last_scan_audit")
        if not isinstance(a, dict) or a.get("recon_checked") is None:
            return None
        return {"at": a.get("date"), "checked": int(a.get("recon_checked") or 0), "diff": int(a.get("recon_fixed") or 0),
                "samples": [{"ticker": x.get("ticker"), "research": x.get("yahoo"), "official": x.get("official"), "date": x.get("date")}
                            for x in (a.get("recon_samples") or [])[:5] if isinstance(x, dict)]}
    except Exception:
        return None


def _fallback() -> Dict:
    """備援事後對帳（fallback_recon）；讀不到標 error，畫面寫「暫時讀不到」，不當成沒用過備援。"""
    try:
        import fallback_recon
        return fallback_recon.snapshot()
    except Exception:
        return {"error": True}


def _tune(sp: Dict) -> Dict:
    try:
        return tune.view(sp)
    except Exception as e:
        logger.warning(f"自動調整狀態：{type(e).__name__}: {e}")
        return {"error": True}


def _verify(key: str, recon: Optional[Dict], cross: Dict[str, Dict]) -> Optional[Dict]:
    v = registry.verify(key)
    if not v:
        return None
    out = dict(v, result=None)
    if v["method"] == "scan" and recon:
        out["result"] = recon
    elif v["method"] == "cross" and cross.get(key):
        c = cross[key]
        out["result"] = {"at": c.get("date"), "status": c.get("status"), "keys": c.get("keys"), "diffs": list(c.get("diffs") or [])[:3]}
    return out


# 錯誤原文存的時候會截短，所以右半邊（引號、埠號、括號）可能不完整，缺了也要認得（12/31）
_POOL = re.compile(r"HTTPS?Connection(?:Pool)?\((?:host=?)?'?([^',)\s]*)'?(?:,\s*(?:p(?:o(?:r(?:t(?:=\d*)?)?)?)?)?)?\)?(?::\s*)?")


def readable(o):
    """連線錯誤的原文帶「host=…」，站上的內部細節攔截會把整句換成「系統暫時無法取得資料」，站主反而看不到原因
    （12/28 21:36 正式日誌）。只拿掉連線物件的寫法，保留主機名稱與原因；其餘內容不變。"""
    if isinstance(o, dict):
        return {k: readable(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [readable(v) for v in o]
    return _POOL.sub(r"\1 ", o) if isinstance(o, str) and "Connection" in o else o


def snapshot() -> Dict:
    return readable(_snapshot())


def _snapshot() -> Dict:
    snap = ledger.snapshot()
    recon = _scan_recon()
    try:
        cross_now = validate.cross_results()
    except Exception:
        cross_now = {}
    fresh = _fresh()
    hosts = _hosts()
    try:
        checks = validate.run_all()
    except Exception:
        checks = {}
    days = scoring.day_list(14)
    learn = {}
    try:
        learn = planner._load()
    except Exception:
        pass
    sp = speed.table()
    items = []
    for it in registry.ITEMS:
        f = fresh.get(it.get("freshness") or "") or {}
        last = snap["last"].get(it["key"]) or {}
        rk = planner.ranking(it["key"], snap)
        win = planner.window(it["key"])
        srcs = []
        for s in it["sources"]:
            h = hosts.get(s["host"]) or {}
            srcs.append({"id": s["id"], "name": s["name"], "tier": s["tier"], "note": s.get("note") or "", "host": s["host"],
                         "host_state": h.get("state"), "host_rate": h.get("success_rate"), "host_err": h.get("last_err"),
                         "licence": registry.licence(s["id"])})
        first = it["sources"][0]["id"] if it["sources"] else None
        using_backup = bool(last.get("source") and last.get("status") == "ok" and last["source"] != first)
        recent = _recent(it["key"], snap)
        ck = checks.get(it["key"]) or []
        daily = history.daily(it["key"])
        row = {
            "key": it["key"], "name": it["name"], "cadence": it["cadence"], "publish": it.get("publish") or "",
            "category": registry.category(it["key"]), "importance": registry.importance(it["key"]),
            "date": f.get("date") if f else last.get("as_of"), "expected": f.get("expected") if f else None,
            "status": f.get("status") if f else None, "status_zh": _ST_ZH.get(f.get("status")) if f else None,
            "last": ({"source": registry.source_name(it["key"], last.get("source")), "status": last.get("status"),
                      "at": last.get("at"), "as_of": last.get("as_of"), "err": last.get("err")} if last else None),
            "using_backup": using_backup, "independent_backup": registry.independent_backup(it),
            "sources": srcs, "ranking": rk, "learned": win, "on_fail": it.get("on_fail") or "",
            "learn_samples": [h[:2] for h in (learn.get(it["key"]) or []) if planner.usable(h)][-20:],
            "learn_miss": {h[0]: h[2] for h in (learn.get(it["key"]) or []) if planner.usable(h)},
            "candidates": registry.CANDIDATES.get(it["key"], []),
            "use": registry.USES.get(it["key"], ""),
            "last_ok": _last_ok(snap, it["key"]) or None,
            "checks": ck,
            "check_status": validate.worst(ck) if ck else None,
            "health": scoring.item_health(f if it.get("freshness") else None, recent, ck),
            "history": [scoring.cell(daily.get(d["d"]), it, d["kind"]) for d in days],
            "attempts": [{"at": r.get("at"), "source": registry.source_name(it["key"], r.get("src") or ""), "st": r.get("st"),
                          "ms": r.get("ms"), "as_of": r.get("as_of"), "err": r.get("err")} for r in reversed(recent)][:25],
            "latency": _latency(it["key"], recent),
            "speed": speed.rows(it["key"], sp),
            "_daily": daily, "_recent": recent,
        }
        ok_days = [c for c, d in zip(row["history"], days) if d["kind"] == "trade" and c["st"] != "none"
                   and (c["st"] in ("ok", "warn") or not scoring.not_due(d["d"], it))]
        row["ok_rate14"] = (round(100.0 * sum(1 for c in ok_days if c["st"] in ("ok", "warn")) / len(ok_days))
                            if ok_days else None)
        row["quality"] = quality.item(daily, days, it)
        row["audience"] = registry.audience(it["key"])
        row["member_c"] = registry.member_c(it["key"])
        row["verify"] = _verify(it["key"], recon, cross_now)
        items.append(row)
    now = time.time()
    infl = [{"item": registry.get(x["item"]).get("name", x["item"]), "source": registry.source_name(x["item"], x["source"]),
             "secs": round(now - x["started"], 1)} for x in snap["inflight"]]
    single = [i["name"] for i in items if not i["independent_backup"]]
    try:
        import taifex
        tb = dict(taifex._web_block)
    except Exception:
        tb = {}
    incs = incidents.build(now, snap, checks, {i["key"] for i in items if i["status"] == "ok"} | _tx_current())
    learn_cards = cards.build(items, {i["key"]: i.get("_daily") or {} for i in items})
    rev = review.view()
    props = proposals.build(items, incs, learn_cards, rev)
    slo = scoring.slo(items, days)
    health = scoring.health_score(items)
    qsum = quality.summary(items, {i["key"]: i.get("_daily") or {} for i in items}, days)
    try:
        clean_board = clean.board(items, cross_now, recon, now)
    except Exception as e:
        logger.warning(f"資料乾淨度：{type(e).__name__}: {e}")
        clean_board = {"error": True}
    for i in items:
        i.pop("_daily", None)
        i.pop("_recent", None)
    open_inc = [x for x in incs if not x["hidden"]]
    return {
        "at": now, "boot_at": history.BOOT_AT,
        "health": health, "slo": slo, "days": days,
        # 沒登記在分類表的項目放到最後一組，不會整列消失（12/26 健檢）
        "groups": [g for g in registry.CATEGORY_ORDER if any(i["category"] == g for i in items)]
                  + sorted({i["category"] for i in items} - set(registry.CATEGORY_ORDER)),
        "summary": {"items": len(items), "late": sum(1 for i in items if i["status"] == "late"),
                    "using_backup": sum(1 for i in items if i["using_backup"]), "single_source": len(single),
                    "inflight": len(infl), "memory_kb": _size_kb(snap),
                    "suggestions": len(props["open"]),
                    "failures": len(ledger.failbook()),
                    "incidents_open": len(open_inc),
                    "checked": sum(1 for i in items if i["check_status"] in ("pass", "warn", "fail")),
                    "check_fail": sum(1 for i in items if i["check_status"] == "fail"),
                    "check_warn": sum(1 for i in items if i["check_status"] == "warn")},
        "incidents": incs, "proposals": props, "cards": learn_cards, "hosts": _host_rows(hosts),
        "quality": qsum, "site_guard": _site_guard(),
        "audience_note": registry.AUDIENCE_NOTE,
        "licence_note": registry.LICENCE_NOTE,
        "member_c_other": list(registry.MEMBER_C_OTHER),
        "cross": validate.cross_results(), "fallback": _fallback(), "clean": clean_board, "review": rev, "tune": _tune(sp),
        "items": items, "single_source": single, "inflight": infl,
        "events": list(reversed(snap["events"]))[:30], "diagnoses": _diags(),
        "improvements": planner.improvements(),
        "blocks": {"taifex_web": {"blocked": bool(tb.get("since")) and now < (tb.get("until") or 0),
                                  "since": tb.get("since"), "retry_at": tb.get("until") or None}},
        "mode": "來源順序與規則只提出建議，站主同意後由開發者開 PR、測試、部署才生效；開始試抓的時間與等待秒數在核准範圍內自動調整",
    }
