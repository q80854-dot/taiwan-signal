"""FinMind 補抓（2026-11-16）：資料盤點後確認「可用、對模型有用、尚未抓」的 5 個資料集。
使用者：「抓取資料的部分也非常重要…要確認資料都抓完以後，再開始進行量化策略以及模型訓練」。
探測結果見 probes_more/（2330 與單日試抓）：
  逐檔（data_id，2008-01-01 起）：TaiwanStockAfterHoursFixedPriceTrading（盤後定價，含上市，2008 起）、
                                  TaiwanStockDayTradingBorrowingFeeRate（當沖借券費率，2015-09 起）。
  逐日（只給日期 → 只回 date＝該日的列）：TaiwanStockConvertibleBondDaily（2008 起）、
        TaiwanStockConvertibleBondInstitutionalInvestors（約 2012 起）、TaiwanStockStatisticsOfOrderBookAndTrade（5 秒委託成交統計，2008 起）。
  另：TaiwanStockConvertibleBondInfo 一次查全部（start_date=2000-01-01）。
未抓（已記錄理由）：MarketValueWeight（僅 2024 起）、TradingDailyReportSecIdAgg／StockDividend（本方案 422）、逐筆／5 秒指數／期權逐筆（非日頻模型所需、量大）。
規則：原樣保存（gzip）＋manifest（網址、時間、SHA-256、筆數）；逐日資料驗證每列 date＝查詢日，否則記 ok=False；抓不到記失敗，不補不猜；可續跑。
金鑰：雲端由代理注入；電腦上用環境變數 FINMIND_TOKEN（finmind_auth.py）。每次請求間隔 1 秒。
代號清單：fm/manifest.jsonl 中 TaiwanStockPriceAdj 抓成功的代號（2,834 個，含下市）。"""
import os, sys, json, gzip, time, hashlib, datetime, urllib.request
BASE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, BASE)
import paths
DATA = paths.DATA                           # 資料根目錄（環境變數 TS_DATA），不寫進程式庫
import cal_util, finmind_auth
OUT = os.path.join(DATA, "fm_more"); RAW = os.path.join(OUT, "raw"); MAN = os.path.join(OUT, "manifest.jsonl")
os.makedirs(RAW, exist_ok=True)
API = "https://api.finmindtrade.com/api/v4/data?dataset={ds}"
BY_ID = ["TaiwanStockAfterHoursFixedPriceTrading", "TaiwanStockDayTradingBorrowingFeeRate"]
BY_DATE = ["TaiwanStockConvertibleBondDaily", "TaiwanStockConvertibleBondInstitutionalInvestors", "TaiwanStockStatisticsOfOrderBookAndTrade"]
END = "2026-11-13"                         # 與研究資料庫完整歷史相同；之後由 fm_daily 每日累積
PACE = 1.0


def fetch(url):
    d, body = {}, b""
    for i in range(6):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=finmind_auth.headers()), timeout=180) as r:
                body = r.read()
            d = json.loads(body)
            if d.get("status") == 200:
                return True, body, d
            if d.get("status") == 402:
                print("402 額度用完，等 15 分鐘", flush=True); time.sleep(900); continue
        except Exception as e:
            d = {"status": None, "msg": str(e)[:200]}; body = b""
            if "402" in str(e):
                print("402，等 15 分鐘", flush=True); time.sleep(900); continue
        time.sleep(10 * (i + 1))
    return False, body, d


def save(name, url, kind, want_date=None):
    path = os.path.join(RAW, name + ".json.gz")
    if os.path.exists(path):
        return None
    ok, body, d = fetch(url)
    rows = d.get("data") or [] if ok else []
    err = None
    if ok and want_date is not None:
        bad = [r.get("date") for r in rows if str(r.get("date"))[:10] != want_date]
        if bad:
            ok, err = False, f"{len(bad)} 列日期 ≠ {want_date}（例 {bad[0]}）"
    rec = {"ok": ok, "name": name, "kind": kind, "url": url, "rows": len(rows) if ok else None, "status": d.get("status"),
           "msg": err or (None if ok else str(d.get("msg"))[:200]),
           "fetched_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
           "sha256": hashlib.sha256(body).hexdigest() if body else None, "source": "FinMind (third-party)"}
    if ok:
        open(path + ".part", "wb").write(gzip.compress(body, 6))
    with open(MAN, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    if ok:
        os.replace(path + ".part", path)
    time.sleep(PACE)
    return rec


def tickers():
    """應抓代號＝下列來源的聯集（不只用「還原價抓成功」的代號，避免來源失敗的證券從分母消失；Codex 審查 B06）：
    fm 主歷史 PriceAdj 抓成功的代號、FinMind TaiwanStockInfo（上市／上櫃，排除興櫃與大盤指數）、TaiwanStockDelisting（全部下市）。
    各來源與差異寫到 fm_more/universe.json；正式研究母體另由證券生命週期表（總計畫 C4）建立。"""
    src = {}
    man = os.path.join(DATA, "fm", "manifest.jsonl")
    if os.path.exists(man):
        for l in open(man, encoding="utf-8"):
            r = json.loads(l)
            if r.get("ok") and r.get("dataset") == "TaiwanStockPriceAdj":
                src.setdefault(r["ticker"], set()).add("fm_priceadj")
    for ds, tag in (("TaiwanStockInfo", "stockinfo"), ("TaiwanStockDelisting", "delisting")):
        name = f"{ds}__ALL"
        save(name, API.format(ds=ds), "master")
        p = os.path.join(RAW, name + ".json.gz")
        if not os.path.exists(p):
            raise SystemExit(f"{ds} 抓不到，無法建立應抓代號清單（不縮小分母）")
        for r in json.load(gzip.open(p)).get("data") or []:
            if ds == "TaiwanStockInfo" and (r.get("type") not in ("twse", "tpex") or r.get("industry_category") in ("大盤", "Index")):
                continue
            src.setdefault(str(r["stock_id"]), set()).add(tag)
    out = {k: sorted(v) for k, v in sorted(src.items())}
    json.dump({"generated_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(), "count": len(out),
               "by_source": {t: sum(t in v for v in out.values()) for t in ("fm_priceadj", "stockinfo", "delisting")},
               "only_priceadj": [k for k, v in out.items() if v == ["fm_priceadj"]][:200],
               "missing_from_priceadj": [k for k, v in out.items() if "fm_priceadj" not in v],
               "tickers": out}, open(os.path.join(OUT, "universe.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=0)
    return sorted(out)


def main():
    tk = tickers(); days = [d for d in cal_util.trading_days() if "2008-01-02" <= d <= END]
    print("代號", len(tk), "交易日", len(days), days[0], days[-1], flush=True)
    n = 0; fail = 0
    save("TaiwanStockConvertibleBondInfo__ALL", API.format(ds="TaiwanStockConvertibleBondInfo") + "&start_date=2000-01-01", "info")
    for ds in BY_ID:
        for c in tk:
            r = save(f"{ds}__{c}", API.format(ds=ds) + f"&data_id={c}&start_date=2008-01-01&end_date={END}", "by_id")
            if r:
                n += 1; fail += not r["ok"]
                if not r["ok"] or n % 500 == 0:
                    print(n, ds, c, r["ok"], r["rows"], r["msg"] or "", flush=True)
    for d in reversed(days):
        for ds in BY_DATE:
            r = save(f"{ds}__D{d}", API.format(ds=ds) + f"&start_date={d}", "by_date", want_date=d)
            if r:
                n += 1; fail += not r["ok"]
                if not r["ok"] or n % 500 == 0:
                    print(n, ds, d, r["ok"], r["rows"], r["msg"] or "", flush=True)
    print("ALL DONE" if not fail else "FINISHED WITH FAILURES", n, "新檔", "失敗", fail, flush=True)
    sys.exit(1 if fail else 0)                  # 有失敗就以非零結束碼結束（執行器據此不宣告完成）


if __name__ == "__main__":
    main()
