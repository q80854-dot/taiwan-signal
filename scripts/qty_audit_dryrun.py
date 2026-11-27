"""週報 2026-11-27 P1-1：股數契約對帳（dry-run，唯讀，不寫入任何資料）。
用法：python scripts/qty_audit_dryrun.py [--all]   （預設只看 pending；--all 看全部訊號）
輸出：各狀態筆數、無法解析的訊號清單（id、代號、原因），以及 pending 部位以新契約計算的現金／風險占用。
上線前在正式環境執行一次：若有 pending 列無法解析，新版會讓掃描 fail closed，需先人工確認。"""
import json, sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from collections import Counter
from state_store import store, with_share_units
from quantity import resolve_shares


def main(all_rows=False):
    q = "SELECT * FROM signals" + ("" if all_rows else " WHERE status='active' AND result='pending'")
    with store._conn() as conn:
        rows = [with_share_units(dict(r)) for r in conn.execute(q).fetchall()]
    st, bad, cash, risk = Counter(), [], 0.0, 0.0
    for r in rows:
        x = resolve_shares(r)
        st[x.status] += 1
        if not x.trusted:
            bad.append({"id": r.get("id"), "code": r.get("code"), "status": x.status, "reason": x.reason})
        elif r.get("result") == "pending":
            cash += float(r.get("entry_price") or 0) * x.shares
            risk += float(r["risk_twd"]) if r.get("risk_twd") is not None else \
                x.shares * abs(float(r.get("entry_price") or 0) - float(r.get("stop_loss") or 0))
    print(json.dumps({"dry_run": True, "scope": "all" if all_rows else "pending", "n": len(rows),
                      "status_counts": dict(st), "unresolved": bad,
                      "pending_cash_used_twd": round(cash), "pending_risk_twd": round(risk)},
                     ensure_ascii=False, indent=2))
    return 1 if (bad and not all_rows) else 0


if __name__ == "__main__":
    sys.exit(main("--all" in sys.argv))
