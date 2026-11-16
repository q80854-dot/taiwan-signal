"""FinMind 缺口補抓（2026-11-16，資料集盤點後的剩餘缺口）。重用 fm_more 的 fetch/save，輸出改到 fm_gap/。
主檔（各一次請求）：TaiwanStockInfo、TaiwanStockInfoWithWarrant、TaiwanSecuritiesTraderInfo、TaiwanStockDelisting（皆 __ALL）、
                   TaiwanOptionFinalSettlementPrice（data_id=TXO，2008-01-01～END）。
逐日（只給日期 → 只回 date＝該日；需代號者加 data_id）：見 BY_DATE（資料集, 代號, 起始日）。由新到舊抓。
未抓與理由：個股分 K／逐筆／券商分點日報（逐檔逐日、數百萬次請求；分點資料也不得上網站）；
  Every5SecondsIndex（每天約 17MB、全期約 80GB，超過可用空間）；新聞、財報 PDF；週／月 K 與 Stock10Year（可由日資料推得）；
  券商別鉅額／權證報表；AssetSwap（0 列）。
已在 2026-11-16 雲端跑完一次：0 失敗（QC 結論見交接說明第 5 節）。"""
import os, sys
BASE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, BASE)
import paths
DATA = paths.DATA                           # 資料根目錄（環境變數 TS_DATA），不寫進程式庫
import fm_more, cal_util
OUT = os.path.join(DATA, "fm_gap"); RAW = os.path.join(OUT, "raw"); MAN = os.path.join(OUT, "manifest.jsonl")
os.makedirs(RAW, exist_ok=True)
fm_more.RAW = RAW; fm_more.MAN = MAN          # save() 讀模組全域變數，改寫輸出位置
API = fm_more.API; END = fm_more.END
MASTER = [("TaiwanStockInfo", "", ""), ("TaiwanStockInfoWithWarrant", "", ""), ("TaiwanSecuritiesTraderInfo", "", ""),
          ("TaiwanStockDelisting", "", ""), ("TaiwanOptionFinalSettlementPrice", "TXO", "2008-01-01")]
BY_DATE = [("TaiwanVariousIndicators5Seconds", "", "2008-01-02"), ("TaiwanStockConvertibleBondDailyOverview", "", "2008-01-02"),
           ("TaiwanFuturesSpreadTrading", "", "2008-01-02"), ("TaiwanFuturesKBar", "TX", "2008-01-02"),
           ("TaiwanStockActiveETFHolding", "", "2025-01-02"), ("TaiwanStockActiveETFHoldingChange", "", "2025-01-02")]


def main():
    n = fail = 0
    for ds, did, start in MASTER:
        url = API.format(ds=ds) + (f"&data_id={did}" if did else "") + (f"&start_date={start}&end_date={END}" if start else "")
        r = fm_more.save(f"{ds}__{did or 'ALL'}", url, "master")
        if r:
            n += 1; fail += not r["ok"]; print(ds, did, r["ok"], r["rows"], r["msg"] or "", flush=True)
    days = [d for d in cal_util.trading_days() if "2008-01-02" <= d <= END]
    for d in reversed(days):
        for ds, did, start in BY_DATE:
            if d < start:
                continue
            url = API.format(ds=ds) + f"&start_date={d}" + (f"&data_id={did}" if did else "")
            r = fm_more.save(f"{ds}__{did + '__' if did else ''}D{d}", url, "by_date", want_date=d)
            if r:
                n += 1; fail += not r["ok"]
                if not r["ok"] or n % 500 == 0:
                    print(n, ds, d, r["ok"], r["rows"], r["msg"] or "", flush=True)
    print("ALL DONE" if not fail else "FINISHED WITH FAILURES", n, "新檔", "失敗", fail, flush=True)
    sys.exit(1 if fail else 0)                  # 有失敗就以非零結束碼結束（執行器據此不宣告完成）


if __name__ == "__main__":
    main()
