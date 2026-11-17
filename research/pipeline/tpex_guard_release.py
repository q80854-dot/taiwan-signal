"""解除櫃買停止紀錄（F22）。必須提供使用者確認的出處（例如對話日期與原話），不接受空白。
停止紀錄不刪除：移到各自 _guard/released/ 並附解除紀錄，留存可追溯。
用法：python tpex_guard_release.py --user-confirmation "2026-11-18 使用者：『……』" --by claude"""
import os, sys, json, argparse, datetime
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tpex_guard

ap = argparse.ArgumentParser()
ap.add_argument("--user-confirmation", required=True); ap.add_argument("--by", required=True)
a = ap.parse_args()
if len(a.user_confirmation.strip()) < 10:
    sys.exit("使用者確認出處太短，拒絕解除")
stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
for g in tpex_guard.GUARDS:
    if not os.path.exists(g):
        continue
    d = os.path.join(os.path.dirname(g), "released"); os.makedirs(d, exist_ok=True)
    dst = os.path.join(d, f"{stamp}_tpex_blocked.json"); os.replace(g, dst)
    with open(dst + ".release.json", "w", encoding="utf-8") as f:
        json.dump({"released_utc": stamp, "user_confirmation": a.user_confirmation, "by": a.by}, f, ensure_ascii=False, indent=1)
    print("已解除並留存：", dst)
