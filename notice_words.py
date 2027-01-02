"""站主通知用的白話字詞（2027-01-02）：排程代號換成中文名稱、例外型別換成看得懂的原因。

只換說法，不改判斷；查不到名稱或原因時照原本的代號顯示，不猜。只用標準函式庫。
新增排程工作時在 JOBS 補一行（tests/test_notice_0102.py 會比對實際註冊的排程）。
"""
import re

JOBS = {
    "premarket_cache_refresh": "盤前行情更新", "premarket_scan": "08:20 盤前掃描", "consensus_fallback": "08:55 定案備援",
    "addon_scan": "補發掃描", "addon_watchdog": "補發掃描複查", "addon_boot_catchup": "重啟後補跑補發掃描",
    "final_boot_catchup": "重啟後補跑 08:20 掃描", "daily_scan": "16:30 盤後掃描", "scan_watchdog": "盤後掃描複查",
    "scan_boot_catchup": "重啟後補跑盤後掃描", "pre_scan_restart": "掃描前自動重新啟動",
    "morning_brief": "盤前彙整", "premarket_report": "盤前報告", "postmarket_report": "盤後報告",
    "report_delivery_retry": "報告補送", "report_boot_catchup": "重啟後補發報告",
    "intraday_check": "盤中停損停利檢查", "intraday_snapshot": "盤中全市場報價", "hot_quotes": "盤中重點報價", "index_tick": "盤中指數",
    "index_backfill": "收盤後指數補齊", "final_bars": "收盤定案日 K", "market_extras": "交易限制與融券資料",
    "market_alerts": "大盤波動提醒", "member_price_alerts": "會員到價提醒",
    "finmind_warm": "大盤籌碼預先讀取", "research_snapshot": "每日研究快照", "qty_audit": "持倉股數檢查", "world_warm": "全球市場預先讀取",
    "llm_usage_flush": "AI 用量存檔", "op_confirm_sweep": "重大操作確認信", "order_desk": "模擬下單", "desk_alerts": "模擬下單通知補送",
    "order_desk_close": "模擬下單收盤整理", "security_check": "每日資安檢查", "vuln_watch": "套件弱點比對", "release_origin": "上線版本核對",
    "security_learn": "資安觀察整理", "security_weekly": "資安週報", "security": "上線後資安檢查", "market_overview_warm": "大盤總覽預先讀取",
    "learning_backup": "學習資料每月備份", "scheduler_tick": "排程心跳", "health_watch": "系統健檢", "daily_health_report": "每日系統日報",
    "privacy_purge": "到期個資清除", "orphan_backtests": "中斷回測整理", "boot_restart_notice": "重新啟動通知", "econ_warm": "美國財經日曆預先讀取",
    "macro_official": "官方總經資料", "macro_us": "官方總經資料（美國）", "macro_tw": "官方總經資料（台灣）", "macro": "官方總經資料",
    "etf_official": "ETF 官方資料", "etf_nav": "ETF 官方淨值", "etf": "ETF 官方資料", "calendar_sources": "財經日曆資料", "calendar": "財經日曆資料",
    "warm_instrument": "個股頁預先讀取", "warm_research_maps": "個股研究資料預先讀取", "inst_fix_once": "法人舊資料補正", "inst_recheck": "法人修訂核對",
    "rescale_open_once": "部位股數調整", "shadow_resolve": "影子追蹤結算", "shadow_resolve_daily": "影子追蹤結算", "unpushed_boot_check": "重啟後推播對帳",
    "positions_warm": "部位頁預先讀取", "watch_ohlcv_warm": "自選股日 K 預先讀取", "watch_ohlcv_warm_offhours": "自選股日 K 預先讀取",
    "refresh_universe": "股票清單與日行情更新", "refresh_universe_stale": "日行情補抓", "refresh_universe_if_stale": "日行情補抓",
    "official_bars_backfill": "官方日線補齊", "typhoon_watch": "臨時停市偵測", "freshness_poll": "資料日期巡查", "freshness_quick": "公布時間附近快速巡查",
    "freshness_poll_offhours": "資料日期巡查", "freshness_boot_log": "資料日期巡查", "revenue_watch": "月營收公告巡查", "news_watch": "重大訊息巡查",
    "twse_alt_probe": "證交所備用主機測試", "member_events": "會員早上彙整", "member_close": "會員收盤後彙整", "member_close_last": "會員收盤後彙整",
    "member_notify": "會員公告通知", "collect_inst": "三大法人存檔", "prune_ohlcv_hourly": "小時 K 清理", "gap_repair": "歷史缺漏補抓",
    "price_ranks": "多日排行計算", "revenue_backfill": "月營收歷史補齊", "fallback_recon": "備援資料對帳", "weekly_review": "每週學習摘要",
    "prune_finmind_persist": "過期快取清理", "mem_summary": "記憶體概況", "perf_daily_flush": "回應時間存檔", "regime_research": "市場狀態研究",
    "data_engine": "資料引擎抓取", "data_engine_audit": "資料引擎隔天複查", "acceptance": "驗收表更新", "adj_compare": "還原價比對", "bar_diff": "日 K 比對",
    "content_audit": "頁面內容檢查", "cross_check": "來源交叉核對", "data_accuracy": "資料正確率核對", "data_score": "抓取成績單",
    "page_health_flush": "頁面錯誤存檔", "page_use_flush": "站主足跡存檔", "revision_impact": "官方更正影響清單", "uptime_tick": "可用率紀錄",
}
_TAIL = re.compile(r"(_boot|_retry|_offhours|_last|_\d{2,4})$")


def job(name) -> str:
    """排程代號 → 中文名稱。「job_x:子項」保留子項；查不到就回原本的代號。"""
    raw = str(name or "")
    base, sep, sub = raw.partition(":")
    base, _, extra = base.partition(" ")
    k = base[4:] if base.startswith("job_") else base
    for _ in range(3):
        if k in JOBS:
            sub = (sub or extra) if re.search(r"[\u4e00-\u9fff]", sub or extra) else ""
            return JOBS[k] + (f"（{sub}）" if sub else "")
        k2 = _TAIL.sub("", k)
        if k2 == k:
            break
        k = k2
    return raw


_WHY = (
    (r"Timeout|TimedOut|TimeoutError", "對方太久沒有回應"),
    (r"SSL|Certificate", "連線憑證驗證沒有通過"),
    (r"ConnectionError|ConnectionReset|RemoteDisconnected|ProtocolError|ChunkedEncoding|IncompleteRead|gaierror", "連線中斷或連不上對方"),
    (r"HTTPError|SourceError", "對方回覆錯誤或資料不完整"),
    (r"OperationalError|InterfaceError|PoolError|DatabaseError|QueryCanceled|AdminShutdown|DBError", "資料庫連線或查詢失敗"),
    (r"MemoryError", "主機記憶體不足"),
    (r"JSONDecodeError|UnicodeDecodeError|ParserError|BadZipFile", "收到的檔案格式不對"),
    (r"KeyError|ValueError|TypeError|IndexError|AttributeError|ZeroDivisionError|NameError|ImportError", "程式處理資料時出錯，需要修正程式"),
)
_WHY = tuple((re.compile(p), t) for p, t in _WHY)


def why(kind: str) -> str:
    """例外型別 → 白話原因；不認得的回空字串（訊息裡仍會附上原本的型別）。"""
    return next((t for rx, t in _WHY if rx.search(str(kind or ""))), "")


def failed(name, kind: str, detail: str, what: str = "執行失敗", minutes: int = 30) -> str:
    """排程工作失敗的通知內容：第一行是哪件事，接著白話原因，最後才是給工程用的原文與代號。"""
    w = why(kind)
    return (f"排程工作「{job(name)}」{what}\n" + (f"原因：{w}\n" if w else "")
            + f"錯誤原文：{kind}：{detail}\n代號：{name}\n{minutes} 分鐘內同類錯誤只通知一次。")
