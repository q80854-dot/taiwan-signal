"""解除 data.gov.tw 停止紀錄（F24C；比照 tpex_guard_release.py）。
- 必須提供使用者確認出處（日期與原話）與範圍判定文件；不接受空白。
- 全程持有 data.gov.tw 共用請求鎖：解除不會與新的停止事件交錯。
- 只解除使用者確認的那一筆（--expected-utc 須與每份停止紀錄的 utc 相同）。
- 先寫稽核紀錄（含停止紀錄原文、範圍文件 SHA-256），確認寫入成功後才移走；稽核失敗 → 不解除。
- 停止紀錄不刪除：移到各自 _guard/released/。
- 只處理 datagov_blocked.json；不碰 tpex_guard 的停止紀錄。
用法：python datagov_guard_release.py --user-confirmation "2026-11-18 使用者：『……』" --scope-doc docs/research/XXX.md --expected-utc <utc> --by claude"""
import os, sys, json, argparse, datetime, hashlib
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import datagov_guard


def release(user_confirmation, scope_doc, by, expected_utc):
    if len((user_confirmation or "").strip()) < 10:
        raise SystemExit("使用者確認出處太短，拒絕解除")
    if not scope_doc or not os.path.exists(scope_doc):
        raise SystemExit("缺少範圍判定文件（或檔案不存在），拒絕解除")
    with datagov_guard.request_lock():
        present = [g for g in datagov_guard.GUARDS if os.path.exists(g)]
        if not present:
            print("沒有停止紀錄，不需解除"); return []
        for g in present:
            try:
                u = json.loads(open(g, encoding="utf-8-sig").read()).get("utc")
            except Exception:
                u = None
            if u != expected_utc:
                raise SystemExit(f"停止紀錄 {g} 的時間 {u!r} 與確認對象 {expected_utc!r} 不符（可能有新的停止事件），拒絕解除")
        scope_sha = hashlib.sha256(open(scope_doc, "rb").read().replace(b"\r\n", b"\n")).hexdigest()
        tag = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ") + f"_{os.getpid()}_{os.urandom(3).hex()}"
        plan = []
        for g in present:
            d = os.path.join(os.path.dirname(g), "released"); os.makedirs(d, exist_ok=True)
            dst = os.path.join(d, f"{tag}_datagov_blocked.json")
            audit = {"released_tag": tag, "user_confirmation": user_confirmation, "scope_doc": scope_doc, "scope_doc_sha256_lf": scope_sha,
                     "by": by, "guard_path": g, "moved_to": dst, "guard_content": open(g, encoding="utf-8-sig", errors="replace").read()}
            ap = dst + ".release.json"
            with open(ap, "w", encoding="utf-8") as f:
                json.dump(audit, f, ensure_ascii=False, indent=1); f.flush(); os.fsync(f.fileno())
            if json.load(open(ap, encoding="utf-8")).get("released_tag") != tag:
                raise SystemExit(f"稽核紀錄驗證失敗（{ap}），不解除")
            plan.append((g, dst))
        for g, dst in plan:
            os.replace(g, dst)
            print("已解除並留存：", dst)
        return plan


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--user-confirmation", required=True); ap.add_argument("--scope-doc", required=True); ap.add_argument("--by", required=True)
    ap.add_argument("--expected-utc", required=True, help="使用者確認解除的那筆停止紀錄的 utc 欄位")
    a = ap.parse_args()
    release(a.user_confirmation, a.scope_doc, a.by, a.expected_utc)
