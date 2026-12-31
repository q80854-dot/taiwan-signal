"""事件與站主回饋（2026-12-25 v2；參考 incident.io 生命週期、Monte Carlo／Bigeye／Soda 的分診與回饋）。

事件＝失敗學習簿裡「同一資料×來源×原因」近 3 天內發生過的那一筆（重複的失敗合併成一件，用次數累計，不洗版）。
狀態：
  open      開啟中：最近一次仍失敗，或還沒成功過
  ack       已知道：站主按了「已知道」，之後沒有新的失敗
  resolved  已恢復：在最後一次失敗之後，同一資料×來源有成功紀錄（自動判定）
  covered   其他來源已供應（12/26）：這個來源還沒恢復，但最後一次失敗之後，同一份資料已由別的來源拿到應有日期的
            正式資料，會員看到的是最新的 → 不列入「需要你處理」；站主標「真問題」的照樣列出
  waiting   等官方公布（12/31）：只是試抓時官方還沒公布，而我們手上已經是應有的最新一天 → 不列入「需要你處理」；
            過了公布時間還沒拿到，就回到 open
站主回饋（存 meta crawler_feedback，只有站主能寫）：
  expected  預期內（例：假日沒資料、官方本來就晚）→ 這件不再列入「需要你處理」，直到下次新的失敗
  false     誤報（檢查規則太嚴）→ 同上，另記進「學習」：同一規則被標誤報 2 次以上，提議放寬門檻（待核准）
  real      真問題 → 保持開啟，列為優先處理
回饋只影響之後怎麼顯示與提議，不改過去的紀錄、不改正式抓取。
"""
import hashlib
import threading
import time
from typing import Dict, List, Optional

from . import ledger, planner, registry

RECENT_SEC = 3 * 86400
LABELS = {"ack": "已知道", "expected": "預期內", "false": "誤報", "real": "真問題"}
_lock = threading.Lock()
_fb_mem = {"loaded": False, "v": {}}
MAX_FEEDBACK = 300


def inc_id(key: str) -> str:
    return hashlib.sha1(key.encode("utf-8"), usedforsecurity=False).hexdigest()[:10]


def _feedback() -> Dict:
    with _lock:
        if not _fb_mem["loaded"]:
            try:
                from state_store import store
                v = store.get_meta("crawler_feedback") or {}
                _fb_mem["v"] = v if isinstance(v, dict) else {}
            except Exception:
                _fb_mem["v"] = {}
            _fb_mem["loaded"] = True
        return {k: dict(v) for k, v in _fb_mem["v"].items()}


def set_feedback(iid: str, label: str, note: str = "") -> Dict:
    if label not in LABELS:
        raise ValueError("label")
    iid = str(iid)[:16]
    rec = {"label": label, "note": str(note or "")[:200], "at": time.time()}
    with _wlock:                       # 讀-改-寫整段排隊，快速連點兩次不互相覆蓋（12/26 健檢）
        return _set_feedback(iid, label, rec)


_wlock = threading.Lock()


def _set_feedback(iid: str, label: str, rec: Dict) -> Dict:
    fb = _feedback()
    hist = list((fb.get(iid) or {}).get("hist") or [])[-9:] + [{"label": label, "at": rec["at"]}]
    rec["hist"] = hist
    fb[iid] = rec
    if len(fb) > MAX_FEEDBACK:
        for k in sorted(fb, key=lambda k: fb[k].get("at") or 0)[:len(fb) - MAX_FEEDBACK]:
            fb.pop(k, None)
    with _lock:
        _fb_mem["v"] = fb
    from state_store import store
    store.set_meta("crawler_feedback", fb)
    ledger.event("feedback", f"站主回饋：{LABELS[label]}" + (f"（{rec['note']}）" if rec["note"] else ""))
    return rec


def _last_ok_after(snap: Dict, item: str, source: str, t: float) -> Optional[float]:
    ring = snap["rings"].get(f"{item}|{source}") or []
    oks = [r["at"] for r in ring if r.get("status") == "ok" and r["at"] > t]
    if oks:
        return min(oks)
    if source == "_validate":
        return None
    try:
        from . import history
        for r in history.recent(item):
            if r.get("src") == source and r.get("st") == "ok" and r["at"] > t:
                return r["at"]
    except Exception:
        pass
    return None


def _covered_by(snap: Dict, item: str, source: str, t: float) -> Optional[str]:
    """最後一次失敗之後，同一份資料是否已由別的來源成功拿到（且那個來源最近一次仍是成功）。回傳來源代號。"""
    best = None
    for k, ring in (snap.get("rings") or {}).items():
        it, _, src = k.partition("|")
        if it != item or src == source or src.startswith("_") or not ring:
            continue
        r = ring[-1]
        if r.get("status") == "ok" and r["at"] >= t and (best is None or r["at"] > best[0]):
            best = (r["at"], src)
    return best[1] if best else None


def build(now: Optional[float] = None, snap: Optional[Dict] = None, checks: Optional[Dict] = None, current=()) -> List[Dict]:
    """current：手上已經是應有最新一天的項目（資料新鮮度判定正常）。"""
    now = now or time.time()
    snap = snap or ledger.snapshot()
    book = ledger.failbook()
    fb = _feedback()
    imp = {(x["item"], x["source"], x["kind"]): x for x in planner.improvements(book, now)}
    out = []
    for key, e in book.items():
        try:
            item, src, kind = key.split("|", 2)
        except ValueError:
            continue
        last = float(e.get("last") or 0)
        if now - last > RECENT_SEC or kind == "empty" and len(e.get("days") or []) < 3:
            continue
        iid = inc_id(key)
        f = fb.get(iid) or {}
        if src in ("_validate", "_reconcile"):
            if src == "_validate":
                still = any(c.get("status") == "fail" for c in (checks or {}).get(item, []) if c.get("check") != "跨來源比對")
            else:
                still = any(c.get("status") == "fail" for c in (checks or {}).get(item, []) if c.get("check") == "跨來源比對")
            rec_at = None if (still or checks is None) else max(last, now - 1)
        else:
            rec_at = _last_ok_after(snap, item, src, last)
        cov = None if (rec_at or src in ("_validate", "_reconcile") or f.get("label") == "real") else _covered_by(snap, item, src, last)
        if rec_at:
            state = "resolved"
        elif cov:
            state = "covered"
        elif kind in ("empty", "stale") and item in current and f.get("label") != "real":
            state = "waiting"
        elif f.get("label") and float(f.get("at") or 0) >= last:
            state = "ack"
        else:
            state = "open"
        x = imp.get((item, src, kind)) or {}
        level = "high" if f.get("label") == "real" else (x.get("level") or ("mid" if kind != "empty" else "low"))
        it = registry.get(item)
        out.append({
            "id": iid, "item": item, "item_name": it.get("name", item), "source": src,
            "source_name": registry.source_name(item, src), "kind": kind, "state": state, "level": level,
            "opened_at": e.get("first"), "last_at": last, "resolved_at": rec_at, "count": int(e.get("n") or 0),
            "days": len(e.get("days") or []), "day_list": list(e.get("days") or []), "err": e.get("err"),
            "covered_by": registry.source_name(item, cov) if cov else None,
            "advice": "不用處理。手上已是應有的最新資料，官方公布後會自動拿到。" if state == "waiting" else x.get("advice") or "", "impact": it.get("on_fail") or "",
            "feedback": ({"label": f.get("label"), "label_zh": LABELS.get(f.get("label")), "note": f.get("note"),
                          "at": f.get("at")} if f else None),
            "hidden": state != "open" or (f.get("label") in ("expected", "false") and float(f.get("at") or 0) >= last),
        })
    rank = {"open": 0, "covered": 1, "waiting": 1, "ack": 2, "resolved": 3}
    lv = {"high": 0, "mid": 1, "low": 2}
    out.sort(key=lambda x: (rank[x["state"]], lv.get(x["level"], 3), -(x["last_at"] or 0)))
    return out[:40]


def false_alarm_rules(fb: Optional[Dict] = None) -> Dict[str, int]:
    """被標「誤報」的次數（依事件），學習區用來提議放寬規則。"""
    fb = fb if fb is not None else _feedback()
    out = {}
    for iid, f in fb.items():
        n = sum(1 for h in (f.get("hist") or []) if h.get("label") == "false")
        if n:
            out[iid] = n
    return out


def reset() -> None:
    with _lock:
        _fb_mem.update({"loaded": True, "v": {}})
