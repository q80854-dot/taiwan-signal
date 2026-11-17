"""FinMind 每日增量抓取（2026-11-15）。使用者：「2026/11/13 以後的資料要幫我繼續累積來訓練模型」。
作法（Sponsor 方案實測：不帶股票代碼、只給日期，一次回全市場）：
  - 逐日資料集：對每個「已收盤且尚未抓過」的交易日，各查一次 start_date=end_date=該日。2026-11-15 實測 21 個資料集皆可。
  - 月營收（date＝月初）、財報（date＝季末）：每次執行查最近 3 個月初、最近 4 個季末，存成「以抓取日命名」的新檔
    （不覆蓋舊檔，保留遲報與更正的軌跡）。不帶代碼的查詢只回 date 恰等於 start_date 的列（2026-11-16 實測），不能查區間。
  - 大盤層級資料（fm_market.py 的序列）：每次查當年視窗，存成以抓取日命名的新檔。
  - 交易日曆：先重抓當年 TaiwanStockTradingDate 決定哪些日子要抓；只抓台北時間 21:30 以後（融資融券 21:30 才公布）已結束的交易日。
原樣保存（gzip）＋manifest（網址、時間、SHA-256、筆數）；抓不到記 ok=False，不補、不猜；可重跑（已存檔者跳過）。
注意：還原股價（PriceAdj）每日檔是「該日當時」的還原值，只作核對用；研究庫依總計畫 C2 用原始價＋當時已知的公司行動自行還原。
2026-11-17 依 Codex 第 2 輪：改用 store／finmind_fetch 的驗證式續跑（檔案＋manifest ok＋SHA-256＋每列日期）；
      最近 10 個交易日回 0 列記 pending_empty（原始回應存 _pending、下次再查），之後才存 empty_unresolved（仍不等於確認無資料）；
      最近 3 個交易日另存版本（__F<抓取日>）捕捉補登；月營收回查 13 個月、財報 8 季；一月時大盤序列也重查前一年；
      交易日用全期日曆（跨年不漏）；有失敗以非零結束碼結束。
金鑰：雲端由代理注入；電腦上用環境變數 FINMIND_TOKEN（finmind_auth.py）。每次請求間隔 1 秒。
2026-11-16 交接：此檔的 Windows 排程請設在台北 23:37（工作排程器），跑完再跑備份。"""
import os, sys, json, gzip, time, hashlib, datetime, urllib.request
BASE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, BASE)
import paths
DATA = paths.DATA                           # 資料根目錄（環境變數 TS_DATA），不寫進程式庫
import finmind_auth, cal_util, store, finmind_fetch
OUT = os.path.join(DATA, "fm_daily"); RAW = os.path.join(OUT, "raw"); MAN = os.path.join(OUT, "manifest.jsonl")
os.makedirs(RAW, exist_ok=True)
API = "https://api.finmindtrade.com/api/v4/data?dataset={ds}&start_date={a}&end_date={b}"
FROM = "2026-11-14"                         # 研究資料庫完整歷史抓到 2026-11-13（含）
DAILY = ["TaiwanStockPrice", "TaiwanStockPriceAdj", "TaiwanStockInstitutionalInvestorsBuySell", "TaiwanStockMarginPurchaseShortSale",
         "TaiwanStockPER", "TaiwanStockShareholding", "TaiwanStockDayTrading", "TaiwanStockSecuritiesLending", "TaiwanDailyShortSaleBalances",
         "TaiwanStockPriceLimit", "TaiwanStockMarketValue", "TaiwanStockBlockTrade", "TaiwanStockMarginMaintenance",
         "TaiwanStockLoanCollateralBalance", "TaiwanStockBrokerDailyConcentration", "TaiwanStockGovernmentBankBuySell",
         "TaiwanStockIndustryChainMoneyFlow", "TaiwanStockMarginShortSaleSuspension", "TaiwanStockHoldingSharesPer",
         "TaiwanStockDividend", "TaiwanStockDividendResult", "TaiwanStockCapitalReductionReferencePrice",
         # 2026-11-16 新增（fm_more.py 補抓的歷史之後每日累積；只給日期的查詢已實測回全市場當日資料）
         "TaiwanStockAfterHoursFixedPriceTrading", "TaiwanStockDayTradingBorrowingFeeRate", "TaiwanStockConvertibleBondDaily",
         "TaiwanStockConvertibleBondInstitutionalInvestors", "TaiwanStockStatisticsOfOrderBookAndTrade",
         # 2026-11-16 缺口盤點新增（fm_gap.py 補抓歷史）
         "TaiwanVariousIndicators5Seconds", "TaiwanStockConvertibleBondDailyOverview", "TaiwanFuturesSpreadTrading",
         "TaiwanStockActiveETFHolding", "TaiwanStockActiveETFHoldingChange"]
DAILY_ID = [("TaiwanFuturesKBar", "TX")]   # 逐日但需代號
WINDOW = ["TaiwanStockMonthRevenue", "TaiwanStockFinancialStatements", "TaiwanStockBalanceSheet", "TaiwanStockCashFlowsStatement"]
MARKET = [("TaiwanStockTotalInstitutionalInvestors", ""), ("TaiwanStockTotalMarginPurchaseShortSale", ""),
          ("TaiwanFuturesInstitutionalInvestors", "TX"), ("TaiwanFuturesInstitutionalInvestors", "MTX"),
          ("TaiwanOptionInstitutionalInvestors", "TXO"), ("TaiwanFuturesDaily", "TX"), ("TaiwanExchangeRate", "USD"),
          ("USStockPrice", "^GSPC"), ("USStockPrice", "^IXIC"), ("USStockPrice", "^SOX"), ("USStockPrice", "^VIX"), ("USStockPrice", "TSM"),
          ("TaiwanStockSplitPrice", ""), ("TaiwanStockParValueChange", ""), ("GovernmentBondsYield", "United States 10-Year"),
          ("GovernmentBondsYield", "United States 2-Year"), ("GovernmentBondsYield", "United States 3-Month"),
          ("CrudeOilPrices", "WTI"), ("CrudeOilPrices", "Brent"), ("GoldPrice", ""), ("TaiwanStockTotalReturnIndex", "TAIEX"),
          ("TaiwanStockTotalReturnIndex", "TPEx")]
TPE = datetime.timezone(datetime.timedelta(hours=8))
PENDING_DAYS = 10    # 最近 10 個交易日內回 0 列：記 pending_empty、原始回應存證據、下次再查；之後才存成 empty_unresolved（仍不等於確認無資料）
REVISE_DAYS = 3      # 最近 3 個交易日（不含最新一日）再抓一次另存版本（__F<抓取日>），捕捉遲到或補登的資料
REV_MONTHS = 13      # 月營收回查月份數（總計畫 A6）
REV_QUARTERS = 8     # 財報回查季數（總計畫 A6）


def main():
    now = datetime.datetime.now(TPE); today = now.date().isoformat(); y = now.year
    cal = cal_util.trading_days(); cutoff = cal_util.last_closed_day()
    days = [x for x in cal if FROM <= x <= cutoff]
    recent = set(days[-PENDING_DAYS:]); revise = days[-REVISE_DAYS - 1:-1]
    man = store.Manifest(MAN)
    print("待查交易日", days[0] if days else None, "～", cutoff, "共", len(days), flush=True)
    stat = {"days": len(days), "requests": 0, "failed": 0, "pending_empty": 0, "rows": 0}

    def tally(r):
        if r:
            stat["requests"] += 1; stat["failed"] += r.get("state") == "failed"
            stat["pending_empty"] += r.get("state") == "pending_empty"; stat["rows"] += r.get("rows") or 0

    for day in days:
        for ds, did in [(ds, "") for ds in DAILY] + DAILY_ID:
            url = API.format(ds=ds, a=day, b=day) + (f"&data_id={did}" if did else "")
            tally(finmind_fetch.save(RAW, man, f"{ds}__{did + '__' if did else ''}D{day}", url, "daily",
                                     want_date=day, pending_empty=day in recent))
    for day in revise:                            # 版本：同一交易日稍後再抓一次，另存，不覆寫
        for ds, did in [(ds, "") for ds in DAILY] + DAILY_ID:
            url = API.format(ds=ds, a=day, b=day) + (f"&data_id={did}" if did else "")
            tally(finmind_fetch.save(RAW, man, f"{ds}__{did + '__' if did else ''}D{day}__F{today}", url, "daily_revision",
                                     want_date=day))
    m0 = now.date().replace(day=1); months = []
    for k in range(REV_MONTHS):
        months.append(m0.isoformat()); m0 = (m0 - datetime.timedelta(days=1)).replace(day=1)
    qs, q = [], now.date()
    while len(qs) < REV_QUARTERS:
        q = (q.replace(day=1) - datetime.timedelta(days=1))
        if q.month in (3, 6, 9, 12):
            qs.append(q.isoformat())
    for ds in WINDOW:
        for dt in (months if ds == "TaiwanStockMonthRevenue" else qs):
            tally(finmind_fetch.save(RAW, man, f"{ds}__Q{dt}__F{today}", API.format(ds=ds, a=dt, b=dt), "periodic", want_date=dt))
    years = [y - 1, y] if now.month == 1 else [y]   # 一月時也重查前一年，跨年不漏（Codex R14）
    for yy in years:
        for ds, did in MARKET:
            url = API.format(ds=ds, a=f"{yy}-01-01", b=min(today, f"{yy}-12-31")) + (f"&data_id={urllib.request.quote(did)}" if did else "")
            tally(finmind_fetch.save(RAW, man, f"{ds}__{(did or 'ALL').replace('^', 'IDX_').replace(' ', '_')}__Y{yy}__F{today}", url, "market"))
    stat["pending_names"] = sorted(k for k, r in man.last.items() if r.get("state") == "pending_empty")
    # 執行成功≠資料完整：失敗→非零結束碼；待查（pending）→結束碼 0 但狀態另記，閘門 A 依 verify 的 pending 規則判定
    stat["result"] = "failed" if stat["failed"] else ("ok_with_pending" if stat["pending_names"] else "ok")
    json.dump(stat, open(os.path.join(OUT, "last_run.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print({"failed": "FINISHED WITH FAILURES", "ok_with_pending": "DONE WITH PENDING", "ok": "DONE"}[stat["result"]],
          json.dumps({k: v for k, v in stat.items() if k != "pending_names"}, ensure_ascii=False), len(stat["pending_names"]), "pending", flush=True)
    return stat["failed"]


if __name__ == "__main__":
    import locks
    with locks.held(locks.dir_lock(OUT)):                 # 整個執行期間持有資料夾鎖
        rc = 1 if main() else 0
    sys.exit(rc)
