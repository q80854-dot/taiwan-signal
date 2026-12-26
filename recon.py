"""recon.py — 站主數字對照（2026-12-26，唯讀）。

三個常被拿來互比、但計數範圍不同的地方，用同一次讀取講清楚：
1. 掃描場次：網站「最後掃描」是哪一場、學習資料又是哪一場寫的（預設 22:00）。
2. 待結算：維運中心「影子追蹤待結算」與學習頁「追蹤中」是同一個條件（status='pending'，含候選、被擋下、對照），
   差別只在讀取時間；正式訊號的「進行中」是另一張表，逐檔對出在影子追蹤裡的狀態。
3. R 值：研究口徑（單次出場）與正式分批口徑只在「兩邊都已定案」的同一批訊號上比較，沒配對的列原因。

只有 SELECT，不建表、不改任何資料；對不上只列出，不判定遺失。讀不到就拋例外，由端點回 503，不回 0。
"""
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

TPE = timezone(timedelta(hours=8))
SLOT_ZH = {"0600": "清晨 06:00", "0820": "盤前 08:20", "1630": "盤後 16:30", "1830": "晚間 18:30", "2200": "夜間 22:00",
           "0600_fallback": "清晨 06:00（代替前一晚 22:00）"}
KIND_ZH = {"candidate": "候選", "rejected": "被規則擋下（抽樣）", "control": "對照組", "matched": "配對對照"}
CH_ZH = {"provisional": "分批還沒全部出場", "no_fresh_price": "到期前股價資料停更", None: "舊紀錄，還沒重算"}
MATCH_DAYS = 10          # 正式訊號與影子紀錄的訊號日最多差幾個日曆天（盤前訊號用前一個交易日的 K 棒，會隔週末與連假）


def slot_zh(slot: Optional[str]) -> str:
    return SLOT_ZH.get(str(slot), str(slot)) if slot and slot != "unknown" else "—"


def slot_of_run(run_id: Optional[str]) -> Optional[str]:
    """掃描代號開頭帶場次（add1830-…、scan-…＝16:30）；看不出來回 None，不猜。"""
    s = str(run_id or "")
    if s.startswith("add") and s[3:7].isdigit():
        return s[3:7]
    return "1630" if s.startswith("scan-") else "0820" if s.startswith("pre-") else None


def _tpe(iso: Optional[str]) -> Optional[str]:
    try:
        d = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
        return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).astimezone(TPE).strftime("%Y-%m-%d %H:%M")
    except (ValueError, TypeError):
        return None


def scans(conn, audit: Optional[Dict]) -> Dict:
    a = audit if isinstance(audit, dict) else {}
    hist = [dict(x) for x in conn.execute(
        "SELECT run_id, created_at, scanned, signals_found, duration_min FROM scan_history ORDER BY id DESC LIMIT 6").fetchall()]
    runs = [dict(x) for x in conn.execute(
        "SELECT run_at, bar_date, sample_slot, cand_saved, rej_saved, ctrl_saved FROM shadow_runs ORDER BY id DESC LIMIT 12").fetchall()]
    # 沒有寫入任何樣本的場次（只做結算）不算「學習資料來自哪一場」
    wrote = next((r for r in runs if (r.get("cand_saved") or 0) + (r.get("rej_saved") or 0) + (r.get("ctrl_saved") or 0) > 0), None)
    return {
        "site": {"slot": slot_zh(a.get("slot") or slot_of_run(a.get("run_id"))), "bar_date": a.get("expected_bar_date"),
                 "finished_at": a.get("date")} if a else None,
        "learning": {"slot": slot_zh(wrote.get("sample_slot")), "bar_date": wrote.get("bar_date"),
                     "finished_at": _tpe(wrote.get("run_at"))} if wrote else None,
        "recent": [{"slot": slot_zh(slot_of_run(h.get("run_id"))), "finished_at": _tpe(h.get("created_at")),
                    "scanned": h.get("scanned"), "found": h.get("signals_found")} for h in hist]}


def _ref_date(sig: Dict) -> str:
    from scanner import scanner
    return scanner._signal_ref_date(sig)       # 與正式結算同一個「訊號日」定義


def pending(conn) -> Dict:
    by_kind = {str(r["kind"]): int(r["n"]) for r in map(dict, conn.execute(
        "SELECT kind, COUNT(*) AS n FROM shadow_signals WHERE status='pending' GROUP BY kind").fetchall())}
    oldest = dict(conn.execute("SELECT MIN(bar_date) AS d FROM shadow_signals WHERE status='pending'").fetchone() or {}).get("d")
    formal = [dict(x) for x in conn.execute(
        "SELECT id, ticker, code, name, direction, generated_at FROM signals WHERE status='active' AND result='pending' "
        "ORDER BY generated_at DESC").fetchall()]
    both, closed, unresolved, missing = [], [], [], []
    for s in formal:
        ref = _ref_date(s)
        item = {"code": s.get("code") or s.get("ticker"), "name": s.get("name"), "date": ref}
        try:
            lo = (datetime.strptime(ref, "%Y-%m-%d") - timedelta(days=MATCH_DAYS)).strftime("%Y-%m-%d")
        except ValueError:
            missing.append(item)
            continue
        m = conn.execute("SELECT bar_date, status, result, champion_status FROM shadow_signals WHERE ticker=? AND direction=? "
                         "AND kind='candidate' AND bar_date<=? AND bar_date>=? ORDER BY bar_date DESC LIMIT 1",
                         (s.get("ticker"), s.get("direction"), ref, lo)).fetchone()
        m = dict(m) if m else None
        if not m:
            missing.append(item)
        elif m["status"] == "pending":
            both.append(item)
        elif m["status"] == "closed":
            closed.append(dict(item, result=m.get("result"), staged=m.get("champion_status")))
        else:
            unresolved.append(dict(item, result=m.get("result")))
    return {"shadow_total": sum(by_kind.values()), "oldest": oldest,
            "by_kind": [{"kind": k, "name": KIND_ZH.get(k, k), "n": n} for k, n in sorted(by_kind.items(), key=lambda x: -x[1])],
            "formal_total": len(formal), "both": len(both), "shadow_closed": closed, "shadow_unresolved": unresolved,
            "no_shadow": missing}


def r_compare(conn, since: Optional[str] = None) -> Dict:
    """同一批已結案的候選：研究口徑 r_multiple 與正式分批口徑 champion_r（只取 final）。兩者成本假設相同，差距只來自出場方式。"""
    cond, args = ("AND bar_date>=?", (since,)) if since else ("", ())
    rows = [dict(x) for x in conn.execute(
        "SELECT result, champion_status AS st, COUNT(*) AS n, SUM(r_multiple) AS rs, SUM(champion_r) AS cs, COUNT(champion_r) AS cn "
        "FROM shadow_signals WHERE kind='candidate' AND status='closed' AND r_multiple IS NOT NULL " + cond +
        " GROUP BY result, champion_status", args).fetchall()]
    pair = [r for r in rows if r["st"] == "final" and int(r["cn"] or 0) == int(r["n"])]
    rest: Dict[str, int] = {}
    for r in rows:
        if r not in pair:
            k = "定案但缺數值" if r["st"] == "final" else CH_ZH.get(r["st"], str(r["st"]))
            rest[k] = rest.get(k, 0) + int(r["n"])
    n = sum(int(r["n"]) for r in pair)
    total = sum(int(r["n"]) for r in rows)
    zh = {"sl": "先碰停損", "tp1": "先碰目標 1", "tp2": "先碰目標 2", "tp3": "先碰目標 3", "expired": "到期"}

    def avg(v, k):
        return round(float(v) / k, 3) if k else None
    rs, cs = sum(float(r["rs"] or 0) for r in pair), sum(float(r["cs"] or 0) for r in pair)
    return {"since": since, "closed": total, "paired": n,
            "research_avg_r": avg(rs, n), "staged_avg_r": avg(cs, n), "diff": avg(cs - rs, n),
            "all_research_avg_r": avg(sum(float(r["rs"] or 0) for r in rows), total),
            "by_result": [{"result": zh.get(r["result"], r["result"] or "—"), "n": int(r["n"]),
                           "research_avg_r": avg(r["rs"] or 0, int(r["n"])), "staged_avg_r": avg(r["cs"] or 0, int(r["n"])),
                           "contrib": avg(float(r["cs"] or 0) - float(r["rs"] or 0), n)}
                          for r in sorted(pair, key=lambda x: -int(x["n"]))],
            "unpaired": [{"reason": k, "n": v} for k, v in sorted(rest.items(), key=lambda x: -x[1])]}


def build(days: int = 30) -> Dict:
    from state_store import store
    st, audit = store.read_meta("last_scan_audit")
    if st == "error":
        raise RuntimeError("last_scan_audit 讀取失敗")
    now = datetime.now(TPE)
    since = (now - timedelta(days=days)).strftime("%Y-%m-%d")
    with store._conn() as conn:
        out = {"at": now.strftime("%Y-%m-%d %H:%M:%S"), "days": days, "scans": scans(conn, audit), "pending": pending(conn),
               "r_recent": r_compare(conn, since), "r_all": r_compare(conn)}
    return out
