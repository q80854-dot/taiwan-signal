"""股數契約上線前對帳（唯讀，不寫入任何資料）。2026-12-08 站主核准 PR #233（週報 2026-11-27 P1-1）。

新版股數契約上線後，未平倉訊號只要有一筆數量或進場價無法可信解析，掃描的資金／風險檢查就會
fail closed（本次新訊號全部不發）。正式資料庫無法從開發環境查詢，所以先讓正式站開機後跑一次這個
唯讀對帳、把結果寫進日誌，確認沒有無法解析的列，再上線完整的契約。

只做 SELECT；不改任何訊號、不影響掃描與發訊。結果以一行「股數契約對帳（唯讀）」開頭寫入日誌。"""
import json
import logging

logger = logging.getLogger(__name__)


def _finite(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f and f not in (float("inf"), float("-inf")) else None


def audit(rows):
    """rows：signals 表原始列（dict）。回傳摘要 dict；不改動 rows。"""
    import quantity as q
    st, bad, no_risk, bad_px = {}, [], [], []
    for r0 in rows:
        r = dict(r0)
        r.setdefault("qty_unit_schema", q.SCHEMA_DB_ROW)      # DB 的 suggested_lots 欄實存股數
        x = q.resolve_shares(r)
        st[x.status] = st.get(x.status, 0) + 1
        code = r.get("ticker") or r.get("code") or "?"
        if not x.trusted:
            bad.append({"id": r.get("id"), "code": code, "status": x.status, "reason": x.reason,
                        "raw": repr(r.get("suggested_lots"))[:20]})
        elif x.shares and not (_finite(r.get("entry_price")) or 0) > 0:
            bad_px.append({"id": r.get("id"), "code": code, "entry_price": repr(r.get("entry_price"))[:20]})
        if _finite(r.get("risk_twd")) is None:
            no_risk.append({"id": r.get("id"), "code": code})
    return {"n": len(rows), "status_counts": st, "unresolved": bad[:30], "unresolved_n": len(bad),
            "bad_entry_price": bad_px[:30], "bad_entry_price_n": len(bad_px),
            "missing_risk_twd": no_risk[:30], "missing_risk_twd_n": len(no_risk),
            "ready": not bad and not bad_px}


def run_boot_audit():
    """開機後跑一次。只讀未平倉（status='active' AND result='pending'）訊號。"""
    try:
        from state_store import store
        with store._conn() as conn:
            rows = [dict(r) for r in conn.execute(
                "SELECT id, ticker, direction, entry_price, stop_loss, suggested_lots, risk_twd "
                "FROM signals WHERE status='active' AND result='pending'").fetchall()]
        res = audit(rows)
        msg = "股數契約對帳（唯讀）" + json.dumps(res, ensure_ascii=False)
        (logger.info if res["ready"] and not res["missing_risk_twd_n"] else logger.warning)(msg)
        return res
    except Exception as e:
        logger.warning(f"股數契約對帳（唯讀）失敗：{type(e).__name__}: {str(e)[:200]}")
        return None
