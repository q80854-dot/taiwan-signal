"""2026-12-27 每週一頁資安週報（站主專用）：週日整理過去 7 個完整的日子。只整理，不改任何設定。

沒有資料的寫「—」，不補 0。面板保留最近 8 份。
"""
import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Dict, Optional

logger = logging.getLogger(__name__)
TPE = timezone(timedelta(hours=8))
META = "sec_weekly"
KEEP = 8


def _try(fn, *a):
    try:
        return fn(*a)
    except Exception as e:
        logger.warning(f"security_weekly {getattr(fn, '__name__', '')}: {type(e).__name__}")
        return None


def build(now: Optional[float] = None) -> Dict:
    import security_events as ev
    import security_selftest as st
    import vuln_watch as vw
    now = now or time.time()
    end = datetime.fromtimestamp(now, TPE).replace(hour=0, minute=0, second=0, microsecond=0)
    b, a = end.timestamp(), (end - timedelta(days=7)).timestamp()
    chk, vul = _try(st.week, b - 1), _try(vw.summary, now)
    cnt = _try(ev.counts, a, b) if ev.enabled() else None
    prev = _try(ev.counts, a - 7 * 86400, a) if ev.enabled() else None
    fixed, adv = _try(vw.closed_between, a, b), _try(ev.advice, now) or []
    us = _try(ev.usual, now) or {}
    todo = []
    if chk and chk["bad"]:
        todo.append("自我檢查曾經沒通過：" + "、".join(chk["bad"]))
    if chk and chk["warn"]:
        todo.append("自我檢查要留意：" + "、".join(chk["warn"]))
    items = (vul or {}).get("items") or []
    late = [x for x in items if x["late"]]
    if late:
        todo.append(f"{len(late)} 個弱點超過處理期限：" + "、".join(sorted({x["pkg"] for x in late})[:4]))
    urgent = [x for x in items if not x["late"] and vw.due_days(x) <= 7]
    if urgent:
        todo.append(f"{len(urgent)} 個弱點要在期限內更新：" + "、".join(sorted({x["pkg"] for x in urgent})[:4]))
    if vul is not None and not vul["ok"]:
        todo.append("弱點比對最近沒有成功")
    elif vul and vul["part"]:
        todo.append("弱點比對只完成一部分，無法讀取：" + "、".join(vul["part"]))
    todo += adv
    return {"week": (end - timedelta(days=7)).strftime("%Y-%m-%d"), "to": (end - timedelta(days=1)).strftime("%Y-%m-%d"), "at": now,
            "todo": todo, "check": chk, "events": cnt, "prev": prev, "fixed": fixed,
            "vuln": {"ok": vul["ok"], "ok_at": vul["ok_at"], "n": vul["n"], "open": len(items)} if vul else None,
            "learn": us.get("slots"), "block": _try(lambda: ev.security_block.on())}


def _n(v) -> str:
    return "—" if v is None else str(v)


def lines(w: Dict) -> list:
    c, e, p, v = w.get("check"), w.get("events"), w.get("prev"), w.get("vuln")
    known = bool(v and v["ok_at"])
    return [("自我檢查", f"{c['good']}／{c['days']} 天全部通過" + (f"（有 {c['days'] - c['ran']} 天沒有紀錄）" if c["ran"] < c["days"] else "")
             + ("；無法確認：" + "、".join(c["unk"]) if c["unk"] else "") if c else "—"),
            ("套件弱點", (f"待處理 {v['open']} 個，這週處理完 {_n(w.get('fixed'))} 個" + ("" if v["ok"] else "（最近一次沒查到）")) if known else "—"),
            ("可疑來源", f"要留意 {e['notice']}、高 {e['high']}（{'高的會暫時擋下' if w.get('block') else '只記錄，沒有封鎖'}）；前一週 {_n(p and p['notice'] + p['high'])}；你判誤報 {e['fp']}" if e else "—"),
            ("平常值", f"已學會 {w['learn']}／48 個時段" if w.get("learn") is not None else "—")]


def headline(w: Dict) -> str:
    if w["todo"]:
        return f"有 {len(w['todo'])} 件要處理"
    c, v = w.get("check"), w.get("vuln")
    return "防護正常" if c and c["good"] == c["days"] and v and v["ok"] else "沒有發現問題，但有些項目資料還不完整"


def message(w: Dict) -> str:
    out = [f"🛡 資安週報 {w['week'][5:].replace('-', '/')}～{w['to'][5:].replace('-', '/')}　{headline(w)}"]
    out += [f"• {k}：{t}" for k, t in lines(w)]
    if w["todo"]:
        out += ["", "等你處理："] + [f"{i}. {t}" for i, t in enumerate(w["todo"][:5], 1)]
    return "\n".join(out)


def run(now: Optional[float] = None) -> Dict:
    """整理並存檔；同一週已經有了就回那一份（讓沒送成功的通知可以補送）。存不進去丟例外，由排程回報。"""
    from state_store import store
    w = build(now)
    st, rows = store.read_meta(META)
    if st == "error":
        raise RuntimeError("無法讀取既有週報")
    rows = rows if isinstance(rows, list) else []
    old = next((r for r in rows if r.get("week") == w["week"]), None)
    if old:
        return old
    if not store.set_meta(META, (rows + [w])[-KEEP:]):
        raise RuntimeError("週報沒有存成功")
    return w


def recent() -> list:
    from state_store import store
    rows = store.get_meta(META, None)
    return [{"week": r["week"], "to": r["to"], "head": headline(r), "lines": lines(r), "todo": r["todo"]}
            for r in reversed(rows if isinstance(rows, list) else [])][:KEEP]
