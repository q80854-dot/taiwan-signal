"""FinMind 補抓（2026-11-16 建立；2026-11-17 依 Codex 第 2 輪改為規格驅動＋驗證式續跑）。
資料集定義在 spec.FINMIND["fm_more"]（可轉債日行情、可轉債三大法人、5 秒委託成交統計；盤後定價、當沖借券費率；可轉債基本資料）。
逐檔代號：universe.py 的母體快照（聯集，不只用還原價抓成功的代號）；快照 ID 記進每筆 manifest。
規則：原樣保存（gzip）＋manifest；已完成＝檔案＋manifest ok＋SHA-256＋內容驗證（store.py），不合格隔離後重抓；
逐日資料每列日期＝查詢日；0 列照存並記 empty_unresolved（不等於確認無資料）；失敗記 failed，不補不猜；有失敗以非零結束碼結束。
未抓（已記錄理由）：MarketValueWeight（僅 2024 起）、TradingDailyReportSecIdAgg／StockDividend（本方案 422）、逐筆與 5 秒指數（量大）。"""
import os, sys
BASE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, BASE)
import json, datetime
import paths, spec, store, cal_util, finmind_fetch, universe, locks
DATA = paths.DATA
API = finmind_fetch.API


def run(group):
    out = os.path.join(DATA, group); os.makedirs(os.path.join(out, "raw"), exist_ok=True)
    with locks.held(locks.dir_lock(out)):                 # 整個執行期間持有資料夾鎖（備份打包此夾時會等它結束）
        return _run(group, out)


def _run(group, out):
    sp = spec.FINMIND[group]
    raw = os.path.join(out, "raw")
    man = store.Manifest(os.path.join(out, "manifest.jsonl"))
    days = [d for d in cal_util.trading_days() if "2008-01-02" <= d <= spec.END_HISTORY]
    run_id = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "_" + os.urandom(2).hex()
    uid, tk = (universe.build() if sp["by_id"] else (None, []))
    os.makedirs(os.path.join(out, "runs"), exist_ok=True)
    rl = open(os.path.join(out, "runs", f"run_{run_id}.jsonl"), "w", encoding="utf-8")   # 本次工作每個應抓請求：新抓或驗證後沿用
    rl.write(json.dumps({"run_id": run_id, "spec_version": spec.SPEC_VERSION, "universe_id": uid, "trading_days": len(days)}, ensure_ascii=False) + "\n")
    n = fail = 0

    def tally(r, label):
        nonlocal n, fail
        if r:
            n += 1; fail += not r["ok"]
            if not r["ok"] or n % 500 == 0:
                print(n, label, r["ok"], r.get("state"), r.get("rows"), r.get("msg") or "", flush=True)

    for name, ds, did, q in sp["master"]:
        tally(finmind_fetch.save(raw, man, name, API.format(ds=ds) + (f"&data_id={did}" if did else "") + q, "master",
                                 require_date=False, run_log=rl), name)
    if sp["by_id"]:
        print("代號", len(tk), "母體快照", uid, "交易日", len(days), flush=True)
        for ds in sp["by_id"]:
            for c in tk:
                url = API.format(ds=ds) + f"&data_id={c}&start_date=2008-01-01&end_date={spec.END_HISTORY}"
                tally(finmind_fetch.save(raw, man, f"{ds}__{c}", url, "by_id", extra={"universe_id": uid}, want_id=c,
                                         date_range=("2008-01-01", spec.END_HISTORY), run_log=rl), f"{ds} {c}")
    for d in reversed(days):
        for ds, did, start in sp["by_date"]:
            if d < start:
                continue
            url = API.format(ds=ds) + f"&start_date={d}" + (f"&data_id={did}" if did else "")
            tally(finmind_fetch.save(raw, man, spec.by_date_name(ds, did, d), url, "by_date", want_date=d, run_log=rl), f"{ds} {d}")
    rl.write(json.dumps({"run_end": run_id, "requests": n, "failed": fail}, ensure_ascii=False) + "\n"); rl.close()
    print("ALL DONE" if not fail else "FINISHED WITH FAILURES", group, n, "請求", "失敗", fail, flush=True)
    return fail


if __name__ == "__main__":
    sys.exit(1 if run("fm_more") else 0)
