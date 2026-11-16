"""FinMind 每日增量抓取（2026-11-15）。使用者：「2026/11/13 以後的資料要幫我繼續累積來訓練模型」。
作法（Sponsor 方案實測：不帶股票代碼、只給日期，一次回全市場）：
  - 逐日資料集：對每個「已收盤且尚未抓過」的交易日，各查一次 start_date=end_date=該日。2026-11-15 實測 21 個資料集皆可。
  - 月營收（date＝月初）、財報（date＝季末）：每次執行查最近 3 個月初、最近 4 個季末，存成「以抓取日命名」的新檔
    （不覆蓋舊檔，保留遲報與更正的軌跡）。不帶代碼的查詢只回 date 恰等於 start_date 的列（2026-11-16 實測），不能查區間。
  - 大盤層級資料（fm_market.py 的序列）：每次查當年視窗，存成以抓取日命名的新檔。
  - 交易日曆：先重抓當年 TaiwanStockTradingDate 決定哪些日子要抓；只抓台北時間 21:30 以後（融資融券 21:30 才公布）已結束的交易日。
原樣保存（gzip）＋manifest（網址、時間、SHA-256、筆數）；抓不到記 ok=False，不補、不猜；可重跑（已存檔者跳過）。
注意：還原股價（PriceAdj）每日檔是「該日當時」的還原值；之後一有除權息，FinMind 會整段重算歷史，
      訓練前須以代號重抓完整還原序列（不能把各日檔直接接起來）。
金鑰：雲端由代理注入；電腦上用環境變數 FINMIND_TOKEN（finmind_auth.py）。每次請求間隔 1 秒。
2026-11-16 交接：此檔的 Windows 排程請設在台北 23:37（工作排程器），跑完再跑備份。"""
import os, sys, json, gzip, time, hashlib, datetime, urllib.request
BASE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, BASE)
import paths
DATA = paths.DATA                           # 資料根目錄（環境變數 TS_DATA），不寫進程式庫
import finmind_auth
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


def fetch(url):
    for i in range(4):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=finmind_auth.headers()), timeout=120) as r:
                body = r.read()
            d = json.loads(body)
            if d.get("status") == 200:
                return True, body, d
            if d.get("status") == 402:
                time.sleep(900)
        except Exception as e:
            d = {"status": None, "msg": str(e)[:200]}
            body = b""
        time.sleep(10 * (i + 1))
    return False, body, d


def save(name, url, kind):
    path = os.path.join(RAW, name + ".json.gz")
    if os.path.exists(path):
        return None
    ok, body, d = fetch(url)
    rec = {"ok": ok, "name": name, "kind": kind, "url": url, "rows": len(d.get("data") or []) if ok else None,
           "status": d.get("status"), "msg": None if ok else str(d.get("msg"))[:200],
           "fetched_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
           "sha256": hashlib.sha256(body).hexdigest() if body else None, "source": "FinMind (third-party)"}
    if ok:
        open(path + ".part", "wb").write(gzip.compress(body, 6))
    with open(MAN, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    if ok:
        os.replace(path + ".part", path)
    time.sleep(1.0)
    return rec


def main():
    now = datetime.datetime.now(TPE); today = now.date().isoformat(); y = now.year
    ok, body, d = fetch(API.format(ds="TaiwanStockTradingDate", a=f"{y}-01-01", b=f"{y}-12-31"))
    if not ok:
        raise SystemExit(f"交易日曆抓取失敗：{d.get('msg')}")
    cal = sorted(x["date"] for x in d["data"])
    json.dump({"year": y, "fetched_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(), "dates": cal},
              open(os.path.join(OUT, "trading_dates.json"), "w"))
    cutoff = today if now.hour * 60 + now.minute >= 21 * 60 + 30 else (now.date() - datetime.timedelta(days=1)).isoformat()
    days = [x for x in cal if FROM <= x <= cutoff]
    print("待抓交易日", days, flush=True)
    stat = {"days": len(days), "new_files": 0, "failed": 0, "rows": 0}
    for day in days:
        for ds in DAILY:
            r = save(f"{ds}__D{day}", API.format(ds=ds, a=day, b=day), "daily")
            if r:
                stat["new_files"] += r["ok"]; stat["failed"] += not r["ok"]; stat["rows"] += r["rows"] or 0
        for ds, did in DAILY_ID:
            r = save(f"{ds}__{did}__D{day}", API.format(ds=ds, a=day, b=day) + f"&data_id={did}", "daily")
            if r:
                stat["new_files"] += r["ok"]; stat["failed"] += not r["ok"]; stat["rows"] += r["rows"] or 0
    m0 = now.date().replace(day=1); months = []
    for k in range(3):
        months.append(m0.isoformat()); m0 = (m0 - datetime.timedelta(days=1)).replace(day=1)
    qs, q = [], now.date()
    while len(qs) < 4:
        q = (q.replace(day=1) - datetime.timedelta(days=1))
        if q.month in (3, 6, 9, 12):
            qs.append(q.isoformat())
    for ds in WINDOW:
        for dt in (months if ds == "TaiwanStockMonthRevenue" else qs):
            r = save(f"{ds}__Q{dt}__F{today}", API.format(ds=ds, a=dt, b=dt), "periodic")
            if r:
                stat["new_files"] += r["ok"]; stat["failed"] += not r["ok"]; stat["rows"] += r["rows"] or 0
    for ds, did in MARKET:
        url = API.format(ds=ds, a=f"{y}-01-01", b=today) + (f"&data_id={urllib.request.quote(did)}" if did else "")
        r = save(f"{ds}__{(did or 'ALL').replace('^', 'IDX_').replace(' ', '_')}__Y{y}__F{today}", url, "market")
        if r:
            stat["new_files"] += r["ok"]; stat["failed"] += not r["ok"]
    print("DONE", json.dumps(stat, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
