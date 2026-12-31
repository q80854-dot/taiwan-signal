"""資料項目登錄表：每項資料的來源順序（第一個是主來源）、故障域、公布時間。

- tier：official（官方）／third（權威第三方）。排名建議只在同一等級內調換，第三方永遠排不到官方前面。
- domain：故障域。同一機構的不同主機（例如證交所 www 與 wwwc）算同一個故障域；
  至少要有兩個不同故障域才算「有獨立備援」，否則監控頁標「單一來源」。
- freshness：對應 freshness.DATASETS 的 key（有就用新鮮度面板的日期與應有日期）。
- 依據：2026-12-25 子代理逐項盤點程式碼（docs/design/CRAWLER_DESIGN_1225.md 第 1 節）。
"""
from typing import Dict, List, Optional

TWSE, TPEX, TAIFEX, MOPS, FINMIND, YAHOO = "twse", "tpex", "taifex", "mops", "finmind", "yahoo"


def _s(sid: str, name: str, host: str, domain: str, tier: str = "official", note: str = "") -> Dict:
    return {"id": sid, "name": name, "host": host, "domain": domain, "tier": tier, "note": note}


_TX_FILE = _s("taifex_opendata", "期交所開放資料檔", "www.taifex.com.tw", TAIFEX,
              note="OpenAPI 抓不到或回空資料時才問；和期交所網站同一台主機，網站驗證冷卻中不問")
_TX_WEB = _s("taifex_web", "期交所網站 CSV", "www.taifex.com.tw", TAIFEX, note="當天 15:00 後就有；遇到網站驗證時停問，不繞過")

ITEMS: List[Dict] = [
    {"key": "tse_quote", "name": "上市日行情", "cadence": "daily", "publish": "18:00", "freshness": "tse_quote",
     "sources": [_s("twse_openapi", "證交所 OpenAPI", "openapi.twse.com.tw", TWSE),
                 _s("twse_report", "證交所報表（www／wwwc）", "www.twse.com.tw", TWSE),
                 _s("twse_mis", "證交所 MIS 補價", "mis.twse.com.tw", TWSE)],
     "on_fail": "沿用前一份清單並標示過期"},
    {"key": "otc_quote", "name": "上櫃日行情", "cadence": "daily", "publish": "15:30", "freshness": "otc_quote",
     "sources": [_s("tpex_openapi", "櫃買中心 OpenAPI", "www.tpex.org.tw", TPEX)],
     "on_fail": "沿用前一份清單並標示過期"},
    {"key": "inst", "name": "三大法人個股買賣超", "cadence": "daily", "publish": "16:30", "freshness": "inst",
     "sources": [_s("twse_t86", "證交所 T86（www／wwwc）", "www.twse.com.tw", TWSE),
                 _s("finmind_inst", "FinMind", "api.finmindtrade.com", FINMIND, "third", "免費方案額度有限")],
     "on_fail": "掃描用資料庫內最近一份，畫面標日期"},
    {"key": "foreign", "name": "外資買賣超金額", "cadence": "daily", "publish": "15:30", "freshness": "foreign",
     "sources": [_s("twse_bfi82u", "證交所 BFI82U（www／wwwc）", "www.twse.com.tw", TWSE),
                 _s("finmind_foreign", "FinMind", "api.finmindtrade.com", FINMIND, "third")],
     "on_fail": "顯示「取不到」"},
    {"key": "margin", "name": "融資餘額", "cadence": "daily", "publish": "21:30", "freshness": "margin",
     "sources": [_s("twse_margn", "證交所 MI_MARGN（www／wwwc）", "www.twse.com.tw", TWSE),
                 _s("finmind_margin", "FinMind", "api.finmindtrade.com", FINMIND, "third")],
     "on_fail": "變化率顯示「—」"},
    {"key": "foreign_holding", "name": "外資持股比率（上市）", "cadence": "daily", "publish": "21:15",
     "freshness": "foreign_holding",
     "sources": [_s("twse_qfiis", "證交所 MI_QFIIS（www／wwwc）", "www.twse.com.tw", TWSE),
                 _s("finmind_qfiis", "FinMind", "api.finmindtrade.com", FINMIND, "third")],
     "on_fail": "沿用舊值並標示過期"},
    {"key": "foreign_holding_otc", "name": "外資持股比率（上櫃）", "cadence": "daily", "publish": "",
     "sources": [_s("tpex_openapi", "櫃買中心 OpenAPI", "www.tpex.org.tw", TPEX)], "on_fail": "沿用舊值並標資料日期"},
    {"key": "valuation", "name": "本益比、殖利率、淨值比（上市）", "cadence": "daily", "publish": "",
     "sources": [_s("twse_report", "證交所報表（www／wwwc）", "www.twse.com.tw", TWSE),
                 _s("twse_openapi", "證交所 OpenAPI", "openapi.twse.com.tw", TWSE, note="隔天清晨才更新")],
     "on_fail": "沿用上次的值，2 分鐘後重試"},
    {"key": "valuation_otc", "name": "本益比、殖利率、淨值比（上櫃）", "cadence": "daily", "publish": "",
     "sources": [_s("tpex_openapi", "櫃買中心 OpenAPI", "www.tpex.org.tw", TPEX)], "on_fail": "沿用上次的值，2 分鐘後重試"},
    {"key": "taifex_futures", "name": "期貨三大法人", "cadence": "daily", "publish": "15:30", "freshness": "taifex",
     "sources": [_s("taifex_openapi", "期交所 OpenAPI", "openapi.taifex.com.tw", TAIFEX),
                 _TX_FILE,
                 _s("taifex_web", "期交所網站 CSV", "www.taifex.com.tw", TAIFEX,
                    note="2026-12-25 起 Cloudflare 驗證擋程式，被擋時停 30 分鐘起、連續被擋逐次加長（最長 6 小時）、不繞過"),
                 _s("finmind_fut", "FinMind", "api.finmindtrade.com", FINMIND, "third")],
     "on_fail": "沿用前一天並標資料日期"},
    {"key": "taifex_options", "name": "選擇權三大法人", "cadence": "daily", "publish": "15:30",
     "sources": [_s("taifex_openapi", "期交所 OpenAPI", "openapi.taifex.com.tw", TAIFEX, note="隔天清晨才換日"), _TX_FILE, _TX_WEB],
     "on_fail": "沿用前一天並標資料日期"},
    {"key": "taifex_pcr", "name": "Put/Call 比", "cadence": "daily", "publish": "15:30",
     "sources": [_s("taifex_openapi", "期交所 OpenAPI", "openapi.taifex.com.tw", TAIFEX, note="隔天清晨才換日"), _TX_FILE, _TX_WEB],
     "on_fail": "沿用前一天並標資料日期"},
    {"key": "taifex_large", "name": "大額交易人未沖銷", "cadence": "daily", "publish": "15:30",
     "sources": [_s("taifex_openapi", "期交所 OpenAPI", "openapi.taifex.com.tw", TAIFEX, note="隔天清晨才換日"), _TX_FILE, _TX_WEB],
     "on_fail": "沿用前一天並標資料日期"},
    {"key": "news_tse", "name": "重大訊息（上市）", "cadence": "intraday", "publish": "",
     "sources": [_s("twse_openapi_news", "證交所 OpenAPI t187ap04_L", "openapi.twse.com.tw", TWSE),
                 _s("mops_news_csv", "公開資訊觀測站開放資料檔（同一張表）", "mopsfin.twse.com.tw", MOPS, note="證交所抓不到或回空清單時才問")],
     "on_fail": "只顯示已存檔的訊息；掃描另用存檔最近一個發言日的負面關鍵字名單"},
    {"key": "news_otc", "name": "重大訊息（上櫃）", "cadence": "intraday", "publish": "",
     "sources": [_s("tpex_news", "櫃買中心 OpenAPI", "www.tpex.org.tw", TPEX),
                 _s("mops_news_otc_csv", "公開資訊觀測站開放資料檔（同一張表）", "mopsfin.twse.com.tw", MOPS, note="櫃買抓不到或回空清單時才問")],
     "on_fail": "只顯示已存檔的訊息"},
    {"key": "monthly_revenue", "name": "月營收", "cadence": "monthly", "publish": "",
     "sources": [_s("official_openapi", "證交所／櫃買 OpenAPI", "openapi.twse.com.tw", TWSE),
                 _s("mops", "公開資訊觀測站", "mopsov.twse.com.tw", MOPS)],
     "on_fail": "沿用快取"},
    {"key": "financials", "name": "財報／獲利品質", "cadence": "quarterly", "publish": "",
     "sources": [_s("official_openapi_fin", "證交所／櫃買 OpenAPI", "openapi.twse.com.tw", TWSE)],
     "on_fail": "沿用記憶體內上一份"},
    {"key": "taiex", "name": "加權指數", "cadence": "intraday", "publish": "",
     "sources": [_s("fugle", "富果", "api.fugle.tw", "fugle", "third"),
                 _s("twse_index", "證交所指數報表（www／wwwc）", "www.twse.com.tw", TWSE),
                 _s("yahoo_index", "Yahoo Finance", "query1.finance.yahoo.com", YAHOO, "third")],
     "on_fail": "不開新倉並標資料錯誤"},
    {"key": "intraday", "name": "盤中即時報價", "cadence": "intraday", "publish": "09:05", "freshness": "intraday",
     "sources": [_s("mis", "證交所 MIS", "mis.twse.com.tw", TWSE),
                 _s("cnyes", "鉅亨", "ws.api.cnyes.com", "cnyes", "third"),
                 _s("yahoo_tw", "Yahoo 奇摩股市", "tw.stock.yahoo.com", YAHOO, "third"),
                 _s("fugle_rt", "富果", "api.fugle.tw", "fugle", "third")],
     "on_fail": "不判斷、不以舊價替代"},
    {"key": "vix", "name": "VIX", "cadence": "daily", "publish": "",
     "sources": [_s("yahoo_vix", "Yahoo Finance", "query1.finance.yahoo.com", YAHOO, "third"),
                 _s("cboe", "CBOE 官方", "cdn.cboe.com", "cboe"),
                 _s("finmind_vix", "FinMind", "api.finmindtrade.com", FINMIND, "third", note="前兩個都抓不到時才問，只供系統內部使用")],
     "on_fail": "停開新倉"},
    {"key": "ohlcv", "name": "日 K 歷史", "cadence": "daily", "publish": "",
     "sources": [_s("yahoo_ohlcv", "Yahoo Finance", "query1.finance.yahoo.com", YAHOO, "third"),
                 _s("db_cache", "資料庫快取＋官方收盤核對", "(本機資料庫)", "local")],
     "on_fail": "沿用資料庫快取"},
    {"key": "official_hist", "name": "官方日線回補（未還原）", "cadence": "event", "publish": "",
     "sources": [_s("twse_mi_index", "證交所每日收盤行情（指定日期）", "www.twse.com.tw", TWSE, note="每晚最多 40 次，補完就不再連線"),
                 _s("tpex_otc_day", "櫃買每日收盤行情（指定日期）", "www.tpex.org.tw", TPEX,
                    note="預設不抓；要站主本人確認後開啟（docs/research/F22_TPEX_CLOUDFLARE_20261117.md）")],
     "on_fail": "沒有存到的日子顯示「—」"},
    {"key": "holidays", "name": "休市表", "cadence": "yearly", "publish": "",
     "sources": [_s("twse_holiday", "證交所 OpenAPI holidaySchedule", "openapi.twse.com.tw", TWSE),
                 _s("dgpa_calendar", "人事行政總處辦公日曆表", "data.gov.tw", "dgpa", note="證交所抓不到時才問，只用來多加休市日"),
                 _s("static_holiday", "程式內建休市表", "(程式內建)", "local")],
     "on_fail": "用內建休市表"},
    {"key": "typhoon", "name": "颱風停班停課", "cadence": "event", "publish": "",
     "sources": [_s("dgpa", "人事行政總處", "www.dgpa.gov.tw", "dgpa")],
     "on_fail": "不自動判定休市"},
    {"key": "dividend", "name": "除權息", "cadence": "event", "publish": "",
     "sources": [_s("official_div", "證交所／櫃買 OpenAPI", "openapi.twse.com.tw", TWSE),
                 _s("taifex_adj", "期交所契約調整（股票期貨標的）", "openapi.taifex.com.tw", TAIFEX, note="有市場抓不到時才問，只用來多擋")],
     "on_fail": "資料庫內 7 天內最後一份"},
    {"key": "tdcc", "name": "集保股權分散", "cadence": "weekly", "publish": "",
     "sources": [_s("tdcc", "集保結算所", "opendata.tdcc.com.tw", "tdcc"),
                 _s("tdcc_api", "集保結算所 OpenAPI（同一份）", "openapi.tdcc.com.tw", "tdcc", note="開放資料檔抓不到時才問")],
     "on_fail": "資料庫內最後一份並標示過期"},
    # 2026-12-27 ETF 官方資料（etf_official.py）與上市類股指數（sector_index.py）；只供顯示，不進選股、評分、風控
    {"key": "etf_nav", "name": "ETF 每日淨值", "cadence": "daily", "publish": "",
     "sources": [_s("sitca_nav", "投信投顧公會開放資料", "www.sitca.org.tw", "sitca", note="只給最新一份；每檔的淨值日期不同")],
     "on_fail": "沿用上次的淨值並標淨值日期"},
    {"key": "etf_fee", "name": "ETF 每月實際費用率", "cadence": "monthly", "publish": "",
     "sources": [_s("sitca_fee", "投信投顧公會開放資料", "www.sitca.org.tw", "sitca", note="只給最新一個月")], "on_fail": "沿用上次的值並標月份"},
    {"key": "etf_fnav", "name": "期貨 ETF 每日淨值", "cadence": "daily", "publish": "",
     "sources": [_s("tdcc_fnav", "集保結算所開放資料", "opendata.tdcc.com.tw", "tdcc", note="期貨信託基金；一次給近一個月")], "on_fail": "沿用上次的值並標淨值日期"},
    {"key": "etf_div", "name": "ETF 每月配息", "cadence": "monthly", "publish": "",
     "sources": [_s("sitca_div", "投信投顧公會開放資料", "www.sitca.org.tw", "sitca", note="只給最新一個月，約落後一個月")],
     "on_fail": "沿用上次的值並標月份"},
    {"key": "sector_index", "name": "上市類股指數", "cadence": "daily", "publish": "",
     "sources": [_s("twse_openapi", "證交所 OpenAPI MI_INDEX", "openapi.twse.com.tw", TWSE, note="和加權指數同一份回應"),
                 _s("twse_report", "證交所網站每日收盤行情（指定日期）", "www.twse.com.tw", TWSE, note="OpenAPI 還停在前一天時用")],
     "on_fail": "收盤行情已更新而類股指數還沒有時每 5 分鐘再抓；這段時間改用市值加權估算並標明，過去缺的日子由補洞工作補"},
    # 2026-12-27 官方總經資料（macro_official.py；只供顯示，不進選股、評分、風控）
    {"key": "macro_ust", "name": "美債殖利率", "cadence": "daily", "publish": "",
     "sources": [_s("us_treasury", "美國財政部", "home.treasury.gov", "us_treasury"),
                 _s("fed_h15", "聯準會 H.15 利率表", "www.federalreserve.gov", "fed_board", note="主要來源抓不到時才問；晚一個營業日")], "on_fail": "沿用上次的值並標資料日期"},
    {"key": "macro_fed", "name": "聯準會利率", "cadence": "daily", "publish": "",
     "sources": [_s("nyfed", "紐約聯邦準備銀行", "markets.newyorkfed.org", "nyfed"),
                 _s("ofr", "財政部金融研究辦公室（有效利率）", "data.financialresearch.gov", "us_treasury", note="主要來源抓不到時才問"),
                 _s("fed_omo", "聯準會公開市場操作頁（目標區間）", "www.federalreserve.gov", "fed_board", note="主要來源抓不到時才問")], "on_fail": "沿用上次的值並標資料日期"},
    {"key": "macro_us_labor", "name": "美國 CPI、失業率", "cadence": "monthly", "publish": "",
     "sources": [_s("bls", "美國勞工統計局 BLS", "api.bls.gov", "bls", note="免金鑰端點以 IP 計每日額度，每天最多抓一次")],
     "on_fail": "沿用上次的值並標期別"},
    {"key": "macro_usdtwd", "name": "美元兌新台幣", "cadence": "daily", "publish": "",
     "sources": [_s("cbc_fx", "中央銀行開放資料", "cpx.cbc.gov.tw", "cbc"),
                 _s("taifex_fx", "期交所每日外幣參考匯率", "openapi.taifex.com.tw", TAIFEX, note="主要來源抓不到時才問")], "on_fail": "沿用上次的值並標資料日期"},
    {"key": "macro_cbc_rate", "name": "台灣央行利率", "cadence": "event", "publish": "",
     "sources": [_s("cbc_rate", "中央銀行開放資料", "www.cbc.gov.tw", "cbc", note="檔案停在 2024/3，之後依新聞稿登錄"),
                 _s("static_cbc", "程式內建（依央行新聞稿）", "(程式內建)", "local")],
     "on_fail": "會議結果沒確認前顯示「—」"},
    {"key": "macro_tw_cpi", "name": "台灣 CPI 年增率", "cadence": "monthly", "publish": "",
     "sources": [_s("nst_cpi", "主計總處總體統計資料庫", "nstatdb.dgbas.gov.tw", "dgbas", note="總指數，年增率由本站計算"),
                 _s("dgbas_cpi", "主計總處開放資料檔（16 MB）", "ws.dgbas.gov.tw", "dgbas", note="主要來源抓不到時才問")], "on_fail": "沿用上次的值並標期別"},
    {"key": "macro_tw_unemp", "name": "台灣失業率", "cadence": "monthly", "publish": "",
     "sources": [_s("dgbas_unemp", "行政院主計總處", "ws.dgbas.gov.tw", "dgbas"),
                 _s("nst_unemp", "主計總處總體統計資料庫", "nstatdb.dgbas.gov.tw", "dgbas", note="主要來源抓不到時才問")], "on_fail": "沿用上次的值並標期別"},
    {"key": "macro_tw_signal", "name": "景氣對策信號", "cadence": "monthly", "publish": "",
     "sources": [_s("ndc", "國家發展委員會", "ws.ndc.gov.tw", "ndc"),
                 _s("stat_signal", "主計總處重要經社指標", "www.stat.gov.tw", "dgbas", note="主要來源抓不到時才問；只有最新一期分數")], "on_fail": "沿用上次的值並標期別"},
    # 2026-12-27 財經日曆（calendar_macro.py、calendar_company.py；只供顯示，不進選股、評分、風控）
    {"key": "cal_tw_sched", "name": "台灣統計發布時間表", "cadence": "daily", "publish": "",
     "sources": [_s("stat_sched", "主計總處 預告統計資料發布時間表", "www.stat.gov.tw", "dgbas", note="一天看兩次；各機關共用的法定預告")], "on_fail": "沿用上次的內容並標資料時間"},
    {"key": "cal_tw_stat", "name": "台灣總經數值（出口、外銷訂單、工業生產、GDP、薪資、M1B）", "cadence": "monthly", "publish": "",
     "sources": [_s("nstatdb", "主計總處總體統計資料庫", "nstatdb.dgbas.gov.tw", "dgbas", note="公布後到拿到數字前每 10 分鐘看一次"),
                 _s("mof_trade", "財政部（進出口）", "web02.mof.gov.tw", "mof", note="主要來源抓不到時才問"),
                 _s("moea_orders", "經濟部（外銷訂單）", "service.moea.gov.tw", "moea", note="主要來源抓不到時才問")], "on_fail": "沿用上次的內容並標資料時間"},
    {"key": "cal_tw_fxr", "name": "外匯存底", "cadence": "monthly", "publish": "",
     "sources": [_s("cbc_fxr", "中央銀行開放資料", "www.cbc.gov.tw", "cbc"),
                 _s("stat_fxr", "主計總處重要經社指標", "www.stat.gov.tw", "dgbas", note="主要來源抓不到時才問；只有最新一期")], "on_fail": "沿用上次的內容並標資料時間"},
    {"key": "cal_us_sched", "name": "美國商務部公布日程", "cadence": "daily", "publish": "",
     "sources": [_s("us_sched", "經濟分析局、普查局", "apps.bea.gov", "us_commerce")], "on_fail": "沿用上次的內容並標資料時間"},
    {"key": "cal_us_fred", "name": "美國零售、耐久財、房市、工業生產、貿易、失業金", "cadence": "daily", "publish": "",
     "sources": [_s("us_direct", "普查局、聯準會、勞工部", "www.census.gov", "us_commerce", note="原始發布機關，先問這裡；失業金要設定勞工部的免費金鑰"),
                 _s("fred", "聯準銀行 FRED", "api.stlouisfed.org", "fred", note="原始機關沒有或還沒更新時才問")],
     "on_fail": "沿用上次的內容並標資料時間"},
    {"key": "cal_us_bea", "name": "美國 PCE、GDP", "cadence": "monthly", "publish": "",
     "sources": [_s("bea", "經濟分析局 NIPA 檔", "apps.bea.gov", "us_commerce", note="檔案約 37 MB，串流過濾；只在公布後抓"),
                 _s("bea_web", "經濟分析局網站", "www.bea.gov", "us_commerce", note="主要來源抓不到時才問；只有最近幾期")], "on_fail": "沿用上次的內容並標資料時間"},
    {"key": "cal_fed", "name": "聯準會行事曆", "cadence": "daily", "publish": "",
     "sources": [_s("fed_json", "聯準會", "www.federalreserve.gov", "fed")], "on_fail": "沿用上次的內容並標資料時間"},
    {"key": "cal_ecb", "name": "歐洲央行利率", "cadence": "event", "publish": "",
     "sources": [_s("ecb", "歐洲央行資料庫", "data-api.ecb.europa.eu", "ecb"),
                 _s("ecb_web", "歐洲央行網站利率表", "www.ecb.europa.eu", "ecb", note="主要來源抓不到時才問")], "on_fail": "沿用上次的內容並標資料時間"},
    {"key": "cal_boe", "name": "英國央行利率", "cadence": "event", "publish": "",
     "sources": [_s("boe", "英國央行資料庫", "www.bankofengland.co.uk", "boe")], "on_fail": "沿用上次的內容並標資料時間"},
    {"key": "cal_boj", "name": "日本央行利率", "cadence": "event", "publish": "",
     "sources": [_s("boj", "日本銀行官網", "www.boj.or.jp", "boj", note="只引用現行目標利率一個數字")], "on_fail": "沿用上次的內容並標資料時間"},
    {"key": "cal_lpr", "name": "中國 LPR", "cadence": "monthly", "publish": "",
     "sources": [_s("pboc", "中國人民銀行公告", "www.pbc.gov.cn", "pboc")], "on_fail": "沿用上次的內容並標資料時間"},
    {"key": "cal_agm", "name": "股東會日期", "cadence": "daily", "publish": "",
     "sources": [_s("agm_openapi", "證交所、櫃買中心 OpenAPI", "openapi.twse.com.tw", TWSE),
                 _s("mops_agm_csv", "公開資訊觀測站開放資料檔（同一張表）", "mopsfin.twse.com.tw", MOPS, note="有市場抓不到時才問那一個市場")], "on_fail": "沿用上次的內容並標資料時間"},
    {"key": "cal_ipo", "name": "新股掛牌日期", "cadence": "daily", "publish": "",
     "sources": [_s("ipo_openapi", "證交所、櫃買中心 OpenAPI", "openapi.twse.com.tw", TWSE)], "on_fail": "沿用上次的內容並標資料時間"},
]

# 合法第二來源候選（2026-12-25 實測查證；尚未接上，接上要另開 PR 並寫進上面的 sources）。
# 原則：官方開放資料或有公開 API 條款的第三方；data.gov.tw 只是目錄、下載連結指回原單位，不算第二故障域。
CANDIDATES: Dict[str, List[str]] = {
    "taifex_options": ["FinMind TaiwanOptionInstitutionalInvestors（12/24 實測有資料；不同機構，但沒有對外授權，不能給會員）"],
    "taifex_large": ["FinMind TaiwanFuturesOpenInterestLargeTraders（12/24 實測有資料；不同機構，但沒有對外授權，不能給會員）"],
    "taifex_pcr": ["FinMind TaiwanOptionDaily 自行計算（要對齊官方口徑、剔除夜盤，並標「推算」；沒有對外授權，不能給會員）"],
    "news_tse": ["公開資訊觀測站開放資料 mopsfin t187ap04_L.csv（不同主機；會間歇回攔截頁，須當失敗）"],
    "financials": ["公開資訊觀測站開放資料 t187ap06_L_ci／_O_ci.csv", "FinMind 財報三表"],
    "dividend": ["證交所報表 TWT49U／TWT48U（不同主機）", "FinMind TaiwanStockDividendResult"],
    "otc_quote": ["FinMind TaiwanStockPrice（不同公司；櫃買 OpenAPI 與網頁同一台主機，防不了主機故障）"],
    "typhoon": ["國家災防中心 CAP 示警（12/30 實測：公開訂閱網址回「請先登入會員」，要站主先申請帳號）"],
}

# 這份資料在網站上用在哪裡（給站主看，判斷缺了會影響什麼）
USES: Dict[str, str] = {'official_hist': '會員看的個股歷史收盤價（交易所原始成交價）；掃描、評分、回測都不讀', 'tse_quote': '全市場掃描的收盤價、成交量、漲跌；選股與風控的基礎', 'otc_quote': '上櫃股票的收盤價、成交量、漲跌', 'inst': '個股籌碼分數（外資、投信、自營商買賣超）', 'foreign': '大盤頁外資金額、市場氣氛判斷', 'margin': '融資餘額變化（市場過熱／斷頭風險觀察）', 'foreign_holding': '個股外資持股比率', 'taifex_futures': '期貨籌碼：外資、投信、自營商台指期淨部位', 'taifex_options': '選擇權籌碼：三大法人買權、賣權淨部位', 'taifex_pcr': 'Put/Call 比（市場避險情緒）', 'taifex_large': '大額交易人前五／前十大淨部位', 'news_tse': '重大訊息通知（上市）', 'news_otc': '重大訊息通知（上櫃）', 'monthly_revenue': '基本面：月營收年增、月增', 'financials': '基本面：獲利品質、毛利率等', 'taiex': '加權指數，判斷大盤狀態與是否開新倉', 'intraday': '盤中即時報價、警示（站主）', 'vix': '美股恐慌指數，過高時停開新倉', 'ohlcv': '日 K 歷史，技術指標與回測', 'holidays': '判斷今天是否交易日、排程是否執行', 'typhoon': '颱風臨時休市判斷', 'dividend': '除權息日與還原價', 'tdcc': '集保股權分散（大戶、散戶持股）',
    'foreign_holding_otc': '個股頁：上櫃公司的外資持股比率',
    'valuation': '掃描的估值評分、個股頁、基本面雷達、自選股：上市公司的本益比、殖利率、淨值比',
    'valuation_otc': '同上市估值（上櫃部分）',
    'etf_nav': 'ETF 專區、個股頁：淨值與折溢價',
    'etf_fee': 'ETF 專區、個股頁：當月實際費用率',
    'etf_fnav': 'ETF 專區、個股頁：黃金、原油等期貨 ETF 的淨值與折溢價',
    'etf_div': 'ETF 專區、個股頁：近 12 個月配息、最近除息',
    'sector_index': '市場總覽：上市官方類股指數和加權指數的差距',
    'macro_ust': '市場環境：美債殖利率與殖利率曲線',
    'macro_fed': '市場環境：聯準會利率小卡',
    'macro_us_labor': '市場環境：美國 CPI、失業率小卡',
    'macro_usdtwd': '市場環境：新台幣匯率',
    'macro_cbc_rate': '市場環境：台灣央行利率小卡',
    'macro_tw_cpi': '市場環境：台灣通膨小卡',
    'macro_tw_unemp': '市場環境：台灣失業率小卡',
    'macro_tw_signal': '市場環境：景氣燈號小卡',
    'cal_tw_sched': '財經日曆：台灣統計發布時間表',
    'cal_tw_stat': '財經日曆：台灣總經數值（出口、外銷訂單、工業生產、GDP、薪資、M1B）',
    'cal_tw_fxr': '財經日曆：外匯存底',
    'cal_us_sched': '財經日曆：美國商務部公布日程',
    'cal_us_fred': '財經日曆：美國零售、耐久財、房市、工業生產、貿易、失業金',
    'cal_us_bea': '財經日曆：美國 PCE、GDP',
    'cal_fed': '財經日曆：聯準會行事曆',
    'cal_ecb': '財經日曆：歐洲央行利率',
    'cal_boe': '財經日曆：英國央行利率',
    'cal_boj': '財經日曆：日本央行利率',
    'cal_lpr': '財經日曆：中國 LPR',
    'cal_agm': '財經日曆：股東會日期',
    'cal_ipo': '財經日曆：新股掛牌日期'}

_BY_KEY = {it["key"]: it for it in ITEMS}


def get(key: str) -> Dict:
    return _BY_KEY.get(key) or {}


def keys() -> List[str]:
    return [it["key"] for it in ITEMS]


def domains(item: Dict) -> List[str]:
    """不同故障域（本機快取、程式內建不算外部備援，但算「抓不到時有東西可用」）。"""
    out: List[str] = []
    for s in item.get("sources") or []:
        if s["domain"] not in out:
            out.append(s["domain"])
    return out


def independent_backup(item: Dict) -> bool:
    ext = [d for d in domains(item) if d != "local"]
    return len(ext) >= 2


def source_name(item_key: str, sid: str) -> str:
    if sid == "_validate":
        return "資料校驗"
    if sid == "_reconcile":
        return "跨來源對帳"
    for s in get(item_key).get("sources") or []:
        if s["id"] == sid:
            return s["name"]
    return sid


# ── 2026-12-25 v2：分類與重要性（監控頁分組、健康分數加權；不影響抓取）──
CATEGORY: Dict[str, str] = {
    "tse_quote": "行情", "otc_quote": "行情", "taiex": "行情", "intraday": "行情", "ohlcv": "行情", "official_hist": "行情", "vix": "行情",
    "inst": "籌碼", "foreign": "籌碼", "margin": "籌碼", "foreign_holding": "籌碼", "foreign_holding_otc": "籌碼", "tdcc": "籌碼",
    "taifex_futures": "期貨與選擇權", "taifex_options": "期貨與選擇權", "taifex_pcr": "期貨與選擇權", "taifex_large": "期貨與選擇權",
    "monthly_revenue": "基本面", "financials": "基本面", "dividend": "基本面", "valuation": "基本面", "valuation_otc": "基本面",
    "etf_nav": "基本面", "etf_fee": "基本面", "etf_div": "基本面", "etf_fnav": "基本面", "sector_index": "行情",
    "macro_ust": "總經", "macro_fed": "總經", "macro_us_labor": "總經", "macro_usdtwd": "總經", "macro_cbc_rate": "總經", "macro_tw_cpi": "總經", "macro_tw_unemp": "總經", "macro_tw_signal": "總經",
    "cal_tw_sched": "事件與日曆", "cal_tw_stat": "事件與日曆", "cal_tw_fxr": "事件與日曆", "cal_us_sched": "事件與日曆", "cal_us_fred": "事件與日曆", "cal_us_bea": "事件與日曆", "cal_fed": "事件與日曆", "cal_ecb": "事件與日曆", "cal_boe": "事件與日曆", "cal_boj": "事件與日曆", "cal_lpr": "事件與日曆", "cal_agm": "事件與日曆", "cal_ipo": "事件與日曆",
    "news_tse": "事件與日曆", "news_otc": "事件與日曆", "holidays": "事件與日曆", "typhoon": "事件與日曆",
}
CATEGORY_ORDER = ["行情", "籌碼", "期貨與選擇權", "基本面", "總經", "事件與日曆"]
CRITICAL = {"tse_quote", "otc_quote", "inst", "taiex", "ohlcv", "holidays", "taifex_futures"}


def category(key: str) -> str:
    return CATEGORY.get(key, "其他")


def importance(key: str) -> str:
    return "critical" if key in CRITICAL else "normal"


# ── 2026-12-26 誰看得到（站主要求）───────────────────────────────────────────
# 依程式碼查證（members.py 的 _OPEN_PATHS／_OWNER_ONLY_GET、protect.MEMBER_GET_RULES、routes/public.py、
# intraday_access.py）。on：1＝看得到這份資料、"i"＝只看得到用它算出來的結果、0＝看不到。
# 查不到證據的地方寫「未確認」，不猜。站主一律看得到全部；這裡另外寫站主才有的用途。
AUDIENCE_NOTE = ("訪客只拿得到 /api/public（首頁加權指數、掃描漏斗檔數、休市狀態）；會員只能讀白名單端點，"
                 "訊號、持倉、回測、站主工具一律擋；盤中即時報價只給站主。會員之間的自選股彼此看不到（站主也不看）。")
_V0 = {"on": 0, "where": "看不到（前台 /api 未登入一律擋）"}
_FUNNEL = {"on": "i", "where": "只看得到首頁掃描漏斗的檔數與上市櫃檔數，不含個股"}
_AUD = {
    "tse_quote": (_FUNNEL, {"on": 1, "where": "市場總覽、排行榜、市場環境（廣度、類股、權值股貢獻）、股票篩選、自選股、每日報告"},
                  "盤中即時覆蓋的排行／類股／廣度；今日訊號（掃描用到，細節未逐項確認）"),
    "otc_quote": (_FUNNEL, {"on": 1, "where": "同上市日行情（上櫃部分）"}, "同上市日行情"),
    "inst": (_FUNNEL, {"on": 1, "where": "排行榜（法人排行）、市場環境（法人流向、連買）、個股研究（法人買賣超）"},
             "今日訊號評分（未逐項確認）"),
    "foreign": (_V0, {"on": 1, "where": "市場環境（外資買賣超金額、情緒分數）、每日報告"}, "外資門檻研究"),
    "margin": (_V0, {"on": 1, "where": "市場環境情緒（融資變化）、個股研究（融資融券）"}, "未確認"),
    "foreign_holding": (_V0, {"on": 1, "where": "個股研究（外資持股）"}, "沒有另外的用途"),
    "foreign_holding_otc": (_V0, {"on": 1, "where": "個股研究（上櫃公司的外資持股）"}, "沒有另外的用途"),
    "valuation": (_V0, {"on": 1, "where": "個股研究、基本面雷達、自選股（本益比、殖利率、淨值比）"}, "今日訊號評分"),
    "valuation_otc": (_V0, {"on": 1, "where": "同上市估值（上櫃部分）"}, "今日訊號評分"),
    "taifex_futures": (_V0, {"on": 1, "where": "市場環境、總覽的「期貨與選擇權」卡（不含抓取錯誤細節）"}, "抓取錯誤的原始內容"),
    "taifex_options": (_V0, {"on": 1, "where": "同期貨三大法人"}, "抓取錯誤的原始內容"),
    "taifex_pcr": (_V0, {"on": 1, "where": "P/C 未平倉比（期貨與選擇權卡、情緒儀表）"}, "抓取錯誤的原始內容"),
    "taifex_large": (_V0, {"on": 1, "where": "前十大交易人淨部位、全市場未平倉"}, "抓取錯誤的原始內容"),
    "news_tse": (_V0, {"on": 1, "where": "重大訊息、個股研究（公告）、自己的自選股新聞"}, "單人模式自選股新聞"),
    "news_otc": (_V0, {"on": 1, "where": "同上市重大訊息（上櫃部分）"}, "單人模式自選股新聞"),
    "monthly_revenue": (_V0, {"on": 1, "where": "基本面雷達（營收動能）、個股研究、財經日曆（營收公布進度）"}, "手動重抓"),
    "financials": (_V0, {"on": 1, "where": "個股研究（獲利品質、財報）；基本面雷達有沒有用到未確認"}, "未確認"),
    "taiex": ({"on": 1, "where": "首頁加權指數官方收盤、近 20 日 K"},
              {"on": 1, "where": "總覽、市場環境、指數走勢、權值股貢獻、每日報告（盤中顯示的是不是即時值未確認）"},
              "盤中即時指數與分時走勢"),
    "intraday": ({"on": 0, "where": "看不到（改顯示證交所連結）"},
                 {"on": 0, "where": "看不到；到價提醒在背景用盤中價判斷，價格只出現在會員自己的通知裡"},
                 "即時報價、盤中總覽／分時／分 K、個股即時價"),
    "vix": (_V0, {"on": "i", "where": "只看得到用它合成的情緒分數與市場狀態；數值本身只給站主（12/26）"}, "沒有另外的用途"),
    "ohlcv": (_FUNNEL, {"on": 1, "where": "個股研究（K 線、技術指標）"}, "今日訊號、回測（未逐項確認）"),
    "official_hist": (_V0, {"on": 1, "where": "個股時間軸、自選股與搜尋結果的歷史收盤（未還原）"}, "沒有另外的用途（站主看還原日 K）"),
    "holidays": ({"on": "i", "where": "只看得到首頁的休市狀態文字"}, {"on": 1, "where": "財經日曆（休市日）、個股研究（交易日曆）"},
                 "沒有另外的用途"),
    "typhoon": ({"on": 1, "where": "首頁顯示「臨時休市（颱風／天災）」"}, {"on": 1, "where": "同一個休市狀態，總覽也會顯示"},
                "沒有另外的用途"),
    "dividend": ({"on": 0, "where": "看不到（首頁只有風控設定的天數，不是這份資料）"},
                 {"on": 1, "where": "財經日曆（除權息）、個股研究"}, "日曆的「與持倉重疊」標記"),
    "tdcc": (_V0, {"on": 1, "where": "個股研究（集保股權分散）"}, "研究快照匯出"),
    "etf_nav": (_V0, {"on": 1, "where": "ETF 專區、個股研究（淨值、折溢價）"}, "沒有另外的用途"),
    "etf_fee": (_V0, {"on": 1, "where": "ETF 專區、個股研究（當月實際費用率）"}, "沒有另外的用途"),
    "etf_fnav": (_V0, {"on": 1, "where": "ETF 專區、個股研究（期貨 ETF 淨值、折溢價）"}, "沒有另外的用途"),
    "etf_div": (_V0, {"on": 1, "where": "ETF 專區、個股研究（配息累計、最近除息）"}, "沒有另外的用途"),
    "sector_index": (_V0, {"on": 1, "where": "市場總覽（上市官方類股指數）"}, "沒有另外的用途"),
    "macro_ust": (_V0, {"on": 1, "where": "市場環境：美債殖利率與殖利率曲線"}, "沒有另外的用途"),
    "macro_fed": (_V0, {"on": 1, "where": "市場環境：聯準會利率小卡"}, "沒有另外的用途"),
    "macro_us_labor": (_V0, {"on": 1, "where": "市場環境：美國 CPI、失業率小卡"}, "沒有另外的用途"),
    "macro_usdtwd": (_V0, {"on": 1, "where": "市場環境：新台幣匯率"}, "沒有另外的用途"),
    "macro_cbc_rate": (_V0, {"on": 1, "where": "市場環境：台灣央行利率小卡"}, "沒有另外的用途"),
    "macro_tw_cpi": (_V0, {"on": 1, "where": "市場環境：台灣通膨小卡"}, "沒有另外的用途"),
    "macro_tw_unemp": (_V0, {"on": 1, "where": "市場環境：台灣失業率小卡"}, "沒有另外的用途"),
    "macro_tw_signal": (_V0, {"on": 1, "where": "市場環境：景氣燈號小卡"}, "沒有另外的用途"),
    "cal_tw_sched": (_V0, {"on": 1, "where": "財經日曆：台灣統計發布時間表"}, "沒有另外的用途"),
    "cal_tw_stat": (_V0, {"on": 1, "where": "財經日曆：台灣總經數值（出口、外銷訂單、工業生產、GDP、薪資、M1B）"}, "沒有另外的用途"),
    "cal_tw_fxr": (_V0, {"on": 1, "where": "財經日曆：外匯存底"}, "沒有另外的用途"),
    "cal_us_sched": (_V0, {"on": 1, "where": "財經日曆：美國商務部公布日程"}, "沒有另外的用途"),
    "cal_us_fred": (_V0, {"on": 1, "where": "財經日曆：美國零售、耐久財、房市、工業生產、貿易、失業金"}, "沒有另外的用途"),
    "cal_us_bea": (_V0, {"on": 1, "where": "財經日曆：美國 PCE、GDP"}, "沒有另外的用途"),
    "cal_fed": (_V0, {"on": 1, "where": "財經日曆：聯準會行事曆"}, "沒有另外的用途"),
    "cal_ecb": (_V0, {"on": 1, "where": "財經日曆：歐洲央行利率"}, "沒有另外的用途"),
    "cal_boe": (_V0, {"on": 1, "where": "財經日曆：英國央行利率"}, "沒有另外的用途"),
    "cal_boj": (_V0, {"on": 1, "where": "財經日曆：日本央行利率"}, "沒有另外的用途"),
    "cal_lpr": (_V0, {"on": 1, "where": "財經日曆：中國 LPR"}, "沒有另外的用途"),
    "cal_agm": (_V0, {"on": 1, "where": "財經日曆：股東會日期"}, "沒有另外的用途"),
    "cal_ipo": (_V0, {"on": 1, "where": "財經日曆：新股掛牌日期"}, "沒有另外的用途"),
}


# ── 2026-12-26 使用範圍（站主指示：沒有對外授權的來源只做站主研究與訓練，不轉傳、不做商業用途，
#    而且用之前要驗證資料正確性）─────────────────────────────────────────────
#   A 有明確的開放授權：可以給會員看，做到標示出處。
#   B 官方公開資料，但目前從網站報表取得：改用開放資料管道（或取得同意）後可以給會員。
#   C 沒有對外顯示或商業使用的授權：只做站主研究與訓練，用之前先和官方資料比對，不出現在會員看得到的地方。
# 逐項依據在站主手上的分析文件（不放進程式庫）；這裡只記分級與處理方式。
LICENCE_GRADES: Dict[str, str] = {"A": "可給會員", "B": "改管道後可給會員", "C": "只做站主研究"}
LICENCE_NOTE = ("A＝有明確的開放授權，可以給會員看；B＝官方公開資料，但目前從網站報表取得，"
                "改用開放資料管道（或取得同意）後可以給會員；C＝沒有對外顯示或商業使用的授權，只做站主研究與訓練，"
                "用之前先和官方資料比對。")
_OPEN = "政府資料開放授權條款第 1 版"
_WEB = "網站報表；開放資料管道有同一份資料，待改用"
_ASK = "網站報表；開放資料管道沒有這一份，待向證交所詢問"
_NOLIC = "沒有對外顯示或商業使用的授權"
LICENCE: Dict[str, tuple] = {
    "twse_openapi": ("A", _OPEN), "tpex_openapi": ("A", _OPEN), "taifex_openapi": ("A", _OPEN),
    "twse_openapi_news": ("A", _OPEN), "tpex_news": ("A", _OPEN), "official_openapi": ("A", _OPEN),
    "official_openapi_fin": ("A", _OPEN), "official_div": ("A", _OPEN), "twse_holiday": ("A", _OPEN),
    "tdcc": ("A", _OPEN + "（要標示集保結算所）"),
    "static_holiday": ("A", "依官方公告整理的內建表"),
    # 12/27 投信投顧公會（提供機關：金管會證券期貨局；端點的 attribution 有完整出處，畫面要顯示）
    "sitca_nav": ("A", _OPEN + "（資料集 11109，要顯名）"), "sitca_fee": ("A", _OPEN + "（資料集 46443，要顯名）"),
    "tdcc_fnav": ("A", _OPEN + "（資料集 11652，要顯名）"),
    "sitca_div": ("A", _OPEN + "（資料集 160547，要顯名）"),
    # 12/27 官方總經資料：新增來源，站主於合併時核准
    "us_treasury": ("A", "美國聯邦政府資料；沒有找到財政部網站另訂的著作權聲明頁"),
    "nyfed": ("A", "紐約聯邦準備銀行使用條款：可引用，須附指定聲明（頁面已附）"),
    "bls": ("A", "公共領域，要註明 BLS 與取得日期（頁面已附）"),
    "cbc_fx": ("A", _OPEN + "（資料集 7232，要顯名）"), "cbc_rate": ("A", _OPEN + "（資料集 6022，要顯名）"),
    "static_cbc": ("A", "依央行理監事會新聞稿整理的內建表"),
    "dgbas_cpi": ("A", _OPEN + "（資料集 6019，要顯名）"), "dgbas_unemp": ("A", _OPEN + "（資料集 6637，要顯名）"),
    "ndc": ("A", _OPEN + "（資料集 6099，要顯名）"),
    # 12/27 財經日曆：新增來源，站主於合併時核准
    "stat_sched": ("A", "主計總處網站開放宣告：" + _OPEN + "（要顯名）"), "nstatdb": ("A", "主計總處網站開放宣告：" + _OPEN + "（要顯名）"),
    "cbc_fxr": ("A", _OPEN + "（資料集 6025，要顯名）"),
    "fred": ("B", "聖路易聯邦準備銀行 FRED：須附指定聲明（頁面已附）；條款細節待確認"), "us_direct": ("A", "美國聯邦政府資料"),
    "us_sched": ("A", "美國聯邦政府資料"), "bea": ("A", "美國聯邦政府資料"), "fed_json": ("A", "美國聯邦政府資料"),
    "ecb": ("A", "歐洲央行網站聲明：可自由使用，須註明出處、改動要說明"), "boe": ("A", "英國央行資料庫：UK Open Government Licence，要顯名"),
    "boj": ("B", "日本銀行：註明出處可引用，商業用途的重製要先聯絡；目前只引用利率數字與會議日期"),
    "pboc": ("B", "官方公告；網站沒有找到開放授權條款，目前只引用利率數字與公布日期"),
    "agm_openapi": ("A", _OPEN), "ipo_openapi": ("A", _OPEN),
    # 12/30 斷線備援：主要來源抓不到時才問（backup_sources.py），站主同日核准
    "mops_news_csv": ("A", _OPEN), "mops_news_otc_csv": ("A", _OPEN + "（資料集 18418）"), "taifex_adj": ("A", _OPEN), "dgpa_calendar": ("A", _OPEN + "（資料集 14718，要顯名）"),
    # 12/30 總經數字的第二官方來源（macro_backup.py）：主要來源抓不到時才問（站主 12/30 交辦找更多備援）
    "fed_h15": ("A", "聯準會理事會網站：公共領域，註明出處（federalreserve.gov/disclaimer.htm）"), "fed_omo": ("A", "同聯準會理事會網站"),
    "ofr": ("A", "官方 API 頁寫明開放公眾使用；內容為紐約聯邦準備銀行資料，聲明已附"), "taifex_fx": ("A", _OPEN),
    "nst_cpi": ("A", "主計總處網站開放宣告：" + _OPEN + "（要顯名）"), "nst_unemp": ("A", "主計總處網站開放宣告：" + _OPEN + "（要顯名）"),
    "stat_signal": ("A", "主計總處網站開放宣告：" + _OPEN + "（要顯名）"), "stat_fxr": ("A", "主計總處網站開放宣告：" + _OPEN + "（要顯名）"),
    "mof_trade": ("A", _OPEN + "（資料集 8378，要顯名）"), "moea_orders": ("A", _OPEN + "（資料集 6845，要顯名）"),
    "bea_web": ("A", "美國聯邦政府資料"), "ecb_web": ("A", "歐洲央行網站聲明：可自由使用，須註明出處、改動要說明"),
    "finmind_vix": ("C", _NOLIC),
    "twse_report": ("B", _WEB), "twse_margn": ("B", _WEB), "twse_index": ("B", _WEB),
    "twse_mi_index": ("B", "官方公開；網站報表，開放資料管道只有最新一天，指定日期的部分待向證交所詢問"),
    "tpex_otc_day": ("B", "官方公開；網站報表，自動抓取待站主確認，預設關閉"),
    "twse_t86": ("B", _ASK), "twse_bfi82u": ("B", _ASK), "twse_qfiis": ("B", _ASK),
    "taifex_web": ("B", "網站下載；當天的數字只有這裡有（OpenAPI 與開放資料檔隔天清晨才換日），被驗證擋下就停問"),
    "mops": ("B", "網頁；開放資料檔與 OpenAPI 有同一份資料，待改用"),
    "dgpa": ("B", "內容可用（註明出處）；官方的程式介接管道是民生示警平台，待申請"),
    # 12/30 期交所、集保、股東會的第二個官方入口（backup_tw.py）
    "taifex_opendata": ("A", _OPEN + "（資料集 11596、11600、11322、11337，要顯名）"),
    "tdcc_api": ("A", _OPEN + "（資料集 11452 同一份，要標示集保結算所）"),
    "mops_agm_csv": ("A", _OPEN + "（資料集 33460、163872）"),
    "finmind_inst": ("C", _NOLIC), "finmind_foreign": ("C", _NOLIC), "finmind_margin": ("C", _NOLIC),
    "finmind_qfiis": ("C", _NOLIC), "finmind_fut": ("C", _NOLIC),
    "twse_mis": ("C", "即時資訊對外顯示要和證交所簽約"), "mis": ("C", "即時資訊對外顯示要和證交所簽約"),
    "fugle": ("C", "券商介面限帳戶本人使用"), "fugle_rt": ("C", "券商介面限帳戶本人使用"),
    "cnyes": ("C", _NOLIC),
    "yahoo_index": ("C", _NOLIC), "yahoo_tw": ("C", _NOLIC), "yahoo_vix": ("C", _NOLIC), "yahoo_ohlcv": ("C", _NOLIC),
    "cboe": ("C", "限個人非商業使用"),
    "db_cache": ("C", "內容是 Yahoo 日 K 的快取"),
}
# 目前會員看得到、但資料來自 C 級來源的項目（12/26 盤點；站主同日訂規則：會員只看公開與開放授權的資料，分批收）。
# primary＝主來源就是 C 級；fallback＝主來源失敗、改用 C 級備援的那幾次；guarded＝已擋住（寫明怎麼擋）。
# 這張表只能變少：新增來源或開放會員頁面時，tests/test_source_licence_1226.py 會要求先在這裡登記。
MEMBER_C: Dict[str, tuple] = {
    "vix": ("guarded", "會員與訪客不顯示 VIX 數值（research_access，12/26）；情緒分數與風控訊息仍用它合成"),
    "ohlcv": ("primary", "個股研究的日 K 圖與技術指標"),
    "intraday": ("primary", "畫面已只給站主；會員到價提醒的通知文字仍寫出盤中價與來源"),
    "tse_quote": ("fallback", "OpenAPI 與報表都失敗時用 MIS 補價"),
    "inst": ("fallback", "證交所報表失敗時改用 FinMind"),
    "foreign": ("fallback", "證交所報表失敗時改用 FinMind"),
    "margin": ("fallback", "證交所報表失敗時改用 FinMind"),
    "foreign_holding": ("fallback", "證交所報表失敗時改用 FinMind"),
    "taifex_futures": ("fallback", "期交所三個來源都沒有新資料時改用 FinMind"),
    "taiex": ("guarded", "會員與訪客只拿到證交所官方收盤（intraday_access，12/22）；盤中來源只給站主"),
}
# 登錄表以外、會員也看得到的 C 級內容（沒有對應的抓取項目，列在這裡讓監控頁一起顯示）
# 12/26 OWNER-1226-DATA-SCOPE 第一批已收掉：國際行情看板、市場總覽的國際報價、個股研究的分析師共識。
MEMBER_C_OTHER: List[str] = [
    "個股研究的 FinMind 欄位（官方沒有的部分）",
    "每日報告的國際行情段落",
    "全球市場重大波動公告（寫進會員通知中心）",
    "情緒分數、風控訊息裡用到 VIX 的合成結果（不顯示原始數值）",
]


# 正確性驗證（站主 12/26：研究級來源用之前要和官方資料比對）。這裡只登記「拿什麼來比」，
# 結果由 monitor 讀系統現成的紀錄；沒有紀錄就照實寫「還沒有比對紀錄」，不推定為正確。
#   scan ＝每場掃描把最後一根日 K 的收盤價和官方收盤逐檔核對（scanner 既有機制，結果在掃描稽核）
#   cross＝官方資料到齊後，每天和備援來源同一天的數字對一次（validate.daily_cross）
#   none ＝目前沒有比對
VERIFY: Dict[str, tuple] = {
    "ohlcv": ("scan", "每場掃描把最後一根日 K 的收盤價，和證交所／櫃買中心的官方收盤逐檔核對；差超過 0.3% 就改用官方收盤價"),
    "taifex_futures": ("cross", "官方資料到齊後，每天和 FinMind 同一天的數字對一次"),
    "vix": ("none", "沒有可以拿來比對的開放官方資料"),
    "intraday": ("none", "盤中沒有官方對照可以比"),
    "taiex": ("none", "盤中沒有官方對照可以比；會員與訪客看到的是證交所官方收盤"),
    "tse_quote": ("none", "改用備援時，是因為官方來源當下失敗，沒有同一天的官方數字可以比"),
    "inst": ("none", "改用備援時，是因為官方來源當下失敗，沒有同一天的官方數字可以比"),
    "foreign": ("none", "改用備援時，是因為官方來源當下失敗，沒有同一天的官方數字可以比"),
    "margin": ("none", "改用備援時，是因為官方來源當下失敗，沒有同一天的官方數字可以比"),
    "foreign_holding": ("none", "改用備援時，是因為官方來源當下失敗，沒有同一天的官方數字可以比"),
}


def verify(key: str) -> Optional[Dict]:
    """有研究級（C）來源的項目怎麼驗證；沒有研究級來源的項目回 None。"""
    v = VERIFY.get(key)
    return {"method": v[0], "how": v[1]} if v else None


def licence(sid: str) -> Dict:
    """這個來源的使用範圍；沒登記回 grade=None（介面顯示「未登記」，測試會擋）。"""
    g = LICENCE.get(sid)
    if not g:
        return {"grade": None, "label": "未登記", "basis": ""}
    return {"grade": g[0], "label": LICENCE_GRADES[g[0]], "basis": g[1]}


def member_c(key: str) -> Optional[Dict]:
    """這份資料有沒有 C 級來源的內容會到會員手上；沒有回 None。"""
    m = MEMBER_C.get(key)
    return {"state": m[0], "why": m[1]} if m else None


def audience(key: str) -> Optional[Dict]:
    """這份資料訪客／會員／站主各看得到什麼；沒登記回 None（介面顯示「未登記」）。"""
    a = _AUD.get(key)
    if not a:
        return None
    v, m, o = a
    return {"visitor": dict(v), "member": dict(m),
            "owner": {"on": 1, "where": "全部" + ("" if o in ("沒有另外的用途",) else "；站主才有：" + o)}}
