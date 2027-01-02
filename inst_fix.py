"""三大法人舊資料補正與隔日核對（12/27 站主核准，DECISION_LOG OWNER-1227-INST-FIX）。

證交所 T86 傍晚公布後，晚上還會修訂投信與合計（12/27 盤點：85 天中 936 筆與目前官方差超過 1 張，抽樣外資都相同）。
- apply_audit_fix()：只執行一次，只改兩批——盤點列出的「差超過 1 張」與 2026-11-11 缺的列。只差 1 張的不動。
- recheck()：每個交易日早上再抓一次前一個交易日，和資料庫逐檔比，不同才更新。
兩者都先把原值存進 meta 再寫入；存不進去就不改。官方沒有的列不刪除。
"""
import logging
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)
_TPE = timezone(timedelta(hours=8))
KEYS = ("foreign_net", "trust_net", "total_net")
FIX_KEY = "inst_fix_1227"
GAP_DAY = "2026-11-11"
RECHECK_KEY = "inst_recheck"
RECHECK_KEEP = 40                       # 保留幾個交易日的更正明細
MAX_SHARE = 0.5                         # 既有列被改掉超過一半就停（像格式或日期錯），比照 accuracy_fix
_INST_SANITY_MIN = 200                  # 重疊檔數夠多才套上限（平常上市法人約 1000 檔）
_lock = threading.RLock()               # 隔日核對與手動匯入排隊：原值紀錄是「整份讀出、改、整份寫回」，並行會互相蓋掉


def _vals(row: Dict) -> List[int]:
    return [int(row[k] or 0) for k in KEYS]


def _now() -> str:
    return datetime.now(_TPE).isoformat(timespec="seconds")


def _official_gap(day: str) -> Dict[str, Dict]:
    """盤點時保存的官方 T86 原始檔 → {代號: {name, foreign_net, trust_net, total_net}}（張）。"""
    from engine import audit, observe
    out = {}
    for code, r in (observe.rows_as_of("inst_tse", day) or {}).items():
        v = list(r.values())
        if len(v) > 18:
            n = [audit._lots(v[i]) for i in (4, 10, 18)]
            if None not in n:
                out[code] = dict(zip(KEYS, n), name=str(v[1] or "").strip())
    return out


def plan(store) -> Optional[Tuple[Dict[str, Dict], int]]:
    """({日期: {代號: {name, 官方三個數字, before: 原值或 None}}}, 官方原始檔讀不到而補不了的筆數)；盤點還沒跑完回 None。
    資料庫現值和盤點當時不同的列不動（代表已被更新過）。"""
    audit = store.get_meta("engine_audit", None) or {}
    detail = audit.get("inst")
    if not detail or not audit.get("inst_done"):
        return None
    out: Dict[str, Dict] = {}
    unread = 0
    for d in detail:
        if "error" in d:
            continue
        far = [c for c in d["changed"] if max(abs(a - b) for a, b in zip(c["db"], c["official"])) > 1]
        gap = d["missing"] if d["date"] == GAP_DAY else []
        if not far and not gap:
            continue
        mine = store.get_inst_day(d["date"])
        if mine is None:
            raise RuntimeError(f"{d['date']} 讀資料庫失敗")
        day = out.setdefault(d["date"], {})
        for c in far:
            cur = mine.get(c["code"])
            if cur and _vals(cur) == list(c["db"]):
                day[c["code"]] = dict(zip(KEYS, c["official"]), name=cur.get("name"), before=list(c["db"]))
        if gap:
            off = _official_gap(d["date"])
            for code in gap:
                if code in mine:
                    continue
                if code in off:
                    day[code] = dict(off[code], before=None)
                else:
                    unread += 1
    return {k: v for k, v in out.items() if v}, unread


def apply_audit_fix(store) -> Optional[Dict]:
    """補正兩批舊資料，只做一次。中途失敗時已完成的日子不重做（現值已等於官方就不在計畫內），原值紀錄保留第一次的。"""
    st, rec = store.read_meta(FIX_KEY)
    if st == "error" or (rec or {}).get("done"):
        return None
    got = plan(store)
    if got is None:
        logger.warning("法人舊資料補正：盤點還沒完成，這次不做")
        return None
    todo, unread = got
    rec = rec or {"at": _now(), "rows": {}}
    for d, rows in todo.items():
        old = rec["rows"].setdefault(d, {})
        for c, r in rows.items():
            old.setdefault(c, [r["before"], _vals(r)])       # [原值（None＝原本沒有這一列）, 官方值]
    if not store.set_meta(FIX_KEY, rec):
        raise RuntimeError("原值存檔失敗，沒有修改任何資料")
    failed = [d for d, rows in todo.items() if store.upsert_inst_daily(d, rows) != len(rows)]
    for d in todo:                                             # 寫完再讀一次，確認真的一致
        if d not in failed:
            now = store.get_inst_day(d) or {}
            if any(c not in now or _vals(now[c]) != _vals(r) for c, r in todo[d].items()):
                failed.append(d)
    allr = [v for rows in rec["rows"].values() for v in rows.values()]
    out = {"days": len(rec["rows"]), "changed": sum(1 for v in allr if v[0] is not None),
           "added": sum(1 for v in allr if v[0] is None), "failed": failed, "unread": unread}
    if not failed and not unread:                              # 有一筆沒補到就不算完成，下次開機再試
        rec["done"] = _now()
        store.set_meta(FIX_KEY, rec)
    logger.info(f"法人舊資料補正：{out['days']} 天，更正 {out['changed']} 筆、補上 {out['added']} 筆；沒寫成功的日子 {failed or '無'}"
                + (f"；{unread} 筆的官方原始檔無法讀取，下次開機再試" if unread else ""))
    return out


def recheck(store, day: Optional[str] = None) -> Optional[Dict]:
    """再抓一次前一個交易日的 T86 逐檔核對。當天核對過就不再抓；抓不到、筆數不足、日期不符都不改資料。"""
    import data_fetcher as df
    day = day or df.prev_trading_day(datetime.now(_TPE))
    if not day:
        return None
    st, log = store.read_meta(RECHECK_KEY)
    log = dict(log or {})
    if st == "error" or (log.get(day) or {}).get("done"):
        return None
    ymd = day.replace("-", "")
    df._inst_tls.date = None
    off, got = df._inst_try(ymd)
    if got != "ok" or len(off or {}) < df._INST_MEMO_MIN or getattr(df._inst_tls, "date", None) != ymd:
        logger.warning(f"法人隔日核對 {day}：官方資料取不到或不完整（{got}、{len(off or {})} 筆），這次不改")
        return {"day": day, "ok": False}
    r = reconcile(store, day, off, RECHECK_KEY)
    if r["ok"]:
        logger.info(f"法人隔日核對 {day}：官方 {len(off)} 檔，更正 {r['changed']} 檔、補上 {r['added']} 檔")
    return r


def compare(mine: Dict[str, Dict], off: Dict[str, Dict]) -> Dict[str, Dict]:
    """資料庫和官方不同（或缺）的列。已有的列只改數字，名稱沿用原本的（還原依據只存數字）。"""
    return {c: dict(r, name=(mine.get(c) or {}).get("name") or r.get("name")) for c, r in off.items()
            if c not in mine or _vals(mine[c]) != _vals(r)}


def dealer_only(mine: Dict[str, Dict], off: Dict[str, Dict]) -> Dict[str, Dict]:
    """三個數字都相同、只有自營商（股數換算）不同或還沒存的列。12/28（找錯，審查 7）：
    修訂幅度不到 1 張時三個張數不變，自營商仍可能差 1 張；加欄位以前的列則是空的。原值可由另外三個數字推得，不另存原值。"""
    return {c: dict(r, name=mine[c].get("name") or r.get("name")) for c, r in off.items()
            if c in mine and _vals(mine[c]) == _vals(r) and r.get("dealer_net") is not None
            and mine[c].get("dealer_net") != r["dealer_net"]}


def reconcile(store, day: str, off: Dict[str, Dict], key: str, source: str = "twse_t86", **extra) -> Dict:
    with _lock:
        return _reconcile(store, day, off, key, source, extra)


def _reconcile(store, day: str, off: Dict[str, Dict], key: str, source: str, extra: Dict) -> Dict:
    """以官方那一天的完整報表更新資料庫：先把原值存進 meta `key`，再只寫不同的列；官方沒有的列不刪。"""
    import data_fetcher as df
    ymd = day.replace("-", "")
    st, log = store.read_meta(key)
    mine = store.get_inst_day(day)
    if st == "error" or mine is None:
        return {"day": day, "ok": False}
    log = dict(log or {})
    diff = compare(mine, off)
    # 2027-01-02 資安自審：和官方逐檔核對時，若「已經存過、而這次要改掉」的檔數超過一半（例：單位由股變張，整批都不同），
    # 比較像官方格式或日期出錯，不是真的要更正，照 accuracy_fix 的做法停下、保留原值、通知站主（補上新檔不在此限）。
    overlap = sum(1 for c in off if c in mine)
    changed_existing = sum(1 for c in diff if c in mine)
    if overlap >= _INST_SANITY_MIN and changed_existing > MAX_SHARE * overlap:
        msg = f"法人核對 {day}：{changed_existing}／{overlap} 檔和官方不同，超過一半，像是格式或日期有誤，這次不改，原值保留"
        logger.warning(msg)
        try:
            import scheduled_jobs
            scheduled_jobs._alert_once(f"inst_fix_mass:{day}", "法人核對：異常大量不同", msg)
        except Exception:
            pass
        return {"day": day, "ok": False, "suspect": True, "changed_existing": changed_existing, "overlap": overlap}
    rows = dict((log.get(day) or {}).get("rows") or {})        # 上次做到一半或同一天再做一次：保留第一次記下的原值
    for c, r in diff.items():
        rows[c] = [rows[c][0] if c in rows else (_vals(mine[c]) if c in mine else None), _vals(r)]
    log[day] = {"at": _now(), "done": not diff, "official": len(off), "added": sum(1 for v in rows.values() if v[0] is None),
                "changed": sum(1 for v in rows.values() if v[0] is not None), "rows": rows, **extra}
    # 依「處理時間」保留最近 40 天；這次處理的日子一定留著（手動匯入可能是很早以前的日子，依日期裁會先丟掉它的原值）
    keep = sorted((k for k in log if k != day), key=lambda k: str((log[k] or {}).get("at") or ""))[-(RECHECK_KEEP - 1):]
    log = {k: log[k] for k in sorted(keep + [day])}
    if not store.set_meta(key, log):                           # 先存原值；存不進去就不改
        raise RuntimeError("原值存檔失敗，沒有修改任何資料")
    if diff:
        if store.upsert_inst_daily(day, diff) != len(diff):
            raise RuntimeError(f"{day} 寫入失敗，資料維持原狀")
        log[day]["done"] = True                                # 沒存成功的話下一次會再核對，原值已在紀錄裡
        store.set_meta(key, log)
        store.set_meta(f"inst_source:{day}", {"source": source, "n": len(off), "at": time.time()})
    dl = dealer_only(mine, off)
    if dl:
        n = store.upsert_inst_daily(day, dl)
        logger.info(f"法人核對 {day}：自營商補算 {n}/{len(dl)} 檔（外資、投信、合計都沒變）")
        if n != len(dl):                                       # 沒寫完整：這一天不算完成，下一次再試
            log[day]["done"] = False
            store.set_meta(key, log)
    if rows or dl:
        if ymd in df._inst_day_memo:                           # 掃描與網頁改用修訂後的數字，不沿用昨天傍晚記住的
            df._inst_memo_put(ymd, off)
        df._cache_clear("inst_today")
    return {"day": day, "ok": True, "changed": log[day]["changed"], "added": log[day]["added"]}
