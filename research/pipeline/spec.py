"""應抓規格（2026-11-17，版本化、無副作用；Codex 第 2 輪 R04）。
QC 與抓取程式都從這裡取得「應該有什麼」，不從實有檔案推導分母。改這個檔就是改規格：SPEC_VERSION 要加一，並寫進 git 紀錄。
起始日是「開始查詢的日期」，不是資料集真正起點（真正起點由資料推得，QC 另外報告）。"""
SPEC_VERSION = 3
END_HISTORY = "2026-11-13"            # 研究資料庫完整歷史的截止日；之後由每日增量累積

FINMIND = {
    "fm_more": {
        # (資料集, 代號或空字串, 起始日)；空代號＝只給日期查全市場
        "by_date": [("TaiwanStockConvertibleBondDaily", "", "2008-01-02"),
                    ("TaiwanStockConvertibleBondInstitutionalInvestors", "", "2008-01-02"),
                    ("TaiwanStockStatisticsOfOrderBookAndTrade", "", "2008-01-02")],
        # 逐檔：代號來自母體快照（universe），查 2008-01-01～END_HISTORY
        "by_id": ["TaiwanStockAfterHoursFixedPriceTrading", "TaiwanStockDayTradingBorrowingFeeRate"],
        # 主檔：(檔名, 資料集, 代號, 查詢參數)
        "master": [("TaiwanStockConvertibleBondInfo__ALL", "TaiwanStockConvertibleBondInfo", "", "&start_date=2000-01-01")],
    },
    "fm_gap": {
        "by_date": [("TaiwanVariousIndicators5Seconds", "", "2008-01-02"),
                    ("TaiwanStockConvertibleBondDailyOverview", "", "2008-01-02"),
                    ("TaiwanFuturesSpreadTrading", "", "2008-01-02"),
                    ("TaiwanFuturesKBar", "TX", "2008-01-02"),
                    ("TaiwanStockActiveETFHolding", "", "2025-01-02"),
                    ("TaiwanStockActiveETFHoldingChange", "", "2025-01-02")],
        "by_id": [],
        "master": [("TaiwanStockInfo__ALL", "TaiwanStockInfo", "", ""),
                   ("TaiwanStockInfoWithWarrant__ALL", "TaiwanStockInfoWithWarrant", "", ""),
                   ("TaiwanSecuritiesTraderInfo__ALL", "TaiwanSecuritiesTraderInfo", "", ""),
                   ("TaiwanStockDelisting__ALL", "TaiwanStockDelisting", "", ""),
                   ("TaiwanOptionFinalSettlementPrice__TXO", "TaiwanOptionFinalSettlementPrice", "TXO", "&start_date=2008-01-01&end_date=" + END_HISTORY)],
    },
}

TPEX = {
    "tpex_extra": {"fix": "2008-01-02", "odd": "2010-11-01", "block": "2008-01-02"},
    "tpex_chips": {"insti": "2014-11-03", "margin": "2008-01-02", "sbl": "2012-12-03"},
}

# 衍生產物與報告：不是原始回應，沒有 manifest 紀錄；verify 不把它們當成「無 manifest 的原始檔」（Codex R03）
DERIVED_NAMES = {"universe", "completeness_qc", "delist_all", "trading_dates", "restore_verify", "CURRENT"}
DERIVED_PREFIXES = ("universe_", "delist_all_", "completeness_qc", "qc_")


def by_date_name(ds, did, d):
    return f"{ds}__{did + '__' if did else ''}D{d}"


def by_date_key(ds, did):
    return f"{ds}__{did}" if did else ds
