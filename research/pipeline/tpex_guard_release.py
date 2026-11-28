"""解除櫃買停止紀錄（F22；Codex F22 第 2 輪 #2）。
- 必須提供使用者確認的出處（日期與原話），以及範圍判定文件（F22 §5：恢復前須有可審查的範圍判定）；不接受空白。
- 全程持有共用請求鎖：解除不會與新的封鎖事件交錯。
- 先寫稽核紀錄（含被解除的停止紀錄原文），確認寫入成功後才移走停止紀錄；稽核失敗 → 不解除。
- 停止紀錄不刪除：移到各自 _guard/released/，檔名含時間、程序與隨機碼，避免同秒覆寫。
用法：python tpex_guard_release.py --user-confirmation "2026-11-18 使用者：『……』" --scope-doc docs/research/XXX.md --expected-utc <停止紀錄 utc> --by claude"""
import os, sys, json, argparse, datetime
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tpex_guard


def release(user_confirmation, scope_doc, by, expected_utc):
    if len((user_confirmation or "").strip()) < 10:
        raise SystemExit("使用者確認出處太短，拒絕解除")
    if not scope_doc or not os.path.exists(scope_doc):
        raise SystemExit("缺少範圍判定文件（或檔案不存在），拒絕解除")
    with tpex_guard.request_lock():
        present = [g for g in tpex_guard.GUARDS if os.path.exists(g)]
        if not present:
            print("沒有停止紀錄，不需解除"); return []
        for g in present:   # 只解除使用者確認的那一次停止；若期間有新的封鎖事件（utc 不同）→ 拒絕
            try:
                u = json.loads(open(g, encoding="utf-8-sig").read()).get("utc")
            except Exception:
                u = None
            if u != expected_utc:
                raise SystemExit(f"停止紀錄 {g} 的時間 {u!r} 與確認對象 {expected_utc!r} 不符（可能有新的封鎖事件），拒絕解除")
        import hashlib
        scope_sha = hashlib.sha256(open(scope_doc, "rb").read()).hexdigest()   # 記錄解除所依據證據的版本（Codex 第 3 輪非必修建議）
        tag = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ") + f"_{os.getpid()}_{os.urandom(3).hex()}"
        plan = []
        for g in present:   # 第 1 階段：寫稽核（含原文），失敗即中止，停止紀錄原封不動
            d = os.path.join(os.path.dirname(g), "released"); os.makedirs(d, exist_ok=True)
            dst = os.path.join(d, f"{tag}_tpex_blocked.json")
            audit = {"released_tag": tag, "user_confirmation": user_confirmation, "scope_doc": scope_doc, "scope_doc_sha256": scope_sha, "by": by,
                     "guard_path": g, "moved_to": dst, "guard_content": open(g, encoding="utf-8-sig", errors="replace").read()}
            ap = dst + ".release.json"
            with open(ap, "w", encoding="utf-8") as f:
                json.dump(audit, f, ensure_ascii=False, indent=1); f.flush(); os.fsync(f.fileno())
            if json.load(open(ap, encoding="utf-8")).get("released_tag") != tag:
                raise SystemExit(f"稽核紀錄驗證失敗（{ap}），不解除")
            plan.append((g, dst))
        for g, dst in plan:   # 第 2 階段：稽核都寫好才移走
            os.replace(g, dst)
            print("已解除並留存：", dst)
        return plan


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--user-confirmation", required=True); ap.add_argument("--scope-doc", required=True); ap.add_argument("--by", required=True)
    ap.add_argument("--expected-utc", required=True, help="使用者確認解除的那筆停止紀錄的 utc 欄位")
    a = ap.parse_args()
    release(a.user_confirmation, a.scope_doc, a.by, a.expected_utc)
