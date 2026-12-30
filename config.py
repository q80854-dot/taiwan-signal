"""
config.py — 台股波段智慧交易系統 v1.0
"""
import os
import re
from datetime import datetime, timedelta
from dotenv import load_dotenv
load_dotenv()

TELEGRAM_BOT_TOKEN    = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID      = os.getenv("TELEGRAM_CHAT_ID", "")
TELEGRAM_FREE_CHANNEL = os.getenv("TELEGRAM_FREE_CHANNEL", "")

FUBON_API_KEY    = os.getenv("FUBON_API_KEY", "")
FUBON_API_SECRET = os.getenv("FUBON_API_SECRET", "")
FUBON_ACCOUNT    = os.getenv("FUBON_ACCOUNT", "")
FINNHUB_API_KEY  = os.getenv("FINNHUB_API_KEY", "")
FRED_API_KEY     = os.getenv("FRED_API_KEY", "")

ACCOUNT_BALANCE_TWD        = float(os.getenv("ACCOUNT_BALANCE_TWD", "500000"))
MAX_RISK_PER_TRADE         = 0.02
MAX_DAILY_RISK             = 0.06
MAX_SIMULTANEOUS_POSITIONS = 5
# ★ 2026-11-04（F-09）：組合層級「最壞同時停損」門檻。所有進行中部位若同時觸停損的總損失超過帳戶這個比例，
# 在組合風險面板警示。★ 2026-12-06 OD-D05（站主確認正式口徑）：此 15% 只是組合風險警示、不擋新訊號；
# 正式發訊的實際硬閘是 6% 未平倉風險上限（risk_manager.open_risk_cap）。數值不變；可用環境變數覆寫。
MAX_PORTFOLIO_RISK         = float(os.getenv("MAX_PORTFOLIO_RISK", "0.15"))

# ★ 2026-12-06 F-09②（站主核准）：回測績效（夏普值）扣除的年無風險利率。只影響回測頁的績效指標，不影響選股、
# 風控與任何正式訊號（不列入 strategy_version._TRACKED）。原本寫死 5%（來源不明），改為預設
# 「臺灣銀行一年期定期存款固定利率」：
#   來源：臺灣銀行 新臺幣存(放)款牌告利率 https://rate.bot.com.tw/twd
#         定期存款「一年～未滿二年」、一般（未達五百萬元）、固定利率 1.700%；網頁「實施日期」2024/08/01。
#   查核日期：2026-12-06（網頁掛牌日期 2026/12/06）。利率調整時改這裡或設環境變數 PERF_RISK_FREE_ANNUAL（小數，例 0.017），
#   並一併更新 PERF_RISK_FREE_SOURCE／PERF_RISK_FREE_CHECKED。設為 0 時頁面標示「未扣除無風險利率」。
_RF_ENV = os.getenv("PERF_RISK_FREE_ANNUAL")
try:
    _RF_VAL = float(_RF_ENV) if _RF_ENV not in (None, "") else None
    if _RF_VAL is not None and not (0.0 <= _RF_VAL < 0.5):      # 超出合理範圍（例如誤填 1.7 當 1.7%）不採用
        _RF_VAL = None
except ValueError:
    _RF_VAL = None
if _RF_VAL is None:
    _RF_ENV = None                                             # 環境變數無效：回到預設值與預設來源
PERF_RISK_FREE_ANNUAL      = _RF_VAL if _RF_VAL is not None else 0.017
PERF_RISK_FREE_SOURCE      = ("環境變數 PERF_RISK_FREE_ANNUAL 自訂值" if _RF_ENV not in (None, "") else
                              "臺灣銀行一年期定期存款固定利率（一年～未滿二年、一般，實施日 2024/08/01）")
PERF_RISK_FREE_CHECKED     = None if _RF_ENV not in (None, "") else "2026-12-06"
# 樣本期間少於這個交易日數時，年化報酬、夏普值、卡瑪比不計算（顯示「—」）
PERF_MIN_TRADING_DAYS      = 20

# ★ 2026-11-04（事件濾網）：重大訊息風險與近日除權息自動影響訊號。
# - 命中重大訊息風險關鍵字（財報預警、訴訟、裁罰等）→ 分數扣 EVENT_MATERIAL_NEWS_PENALTY；
#   扣完低於進場門檻就自然淘汰（＝自動影響分數，不是硬性全擋，避免過度激進）。
# - 近 EVENT_EXDIV_BLOCK_DAYS 個日曆日內除權息 → 直接擋單：除權息當日股價會跳空，
#   以除權息前收盤算出的進場/停損/停利價位會失真，不適合據以進場。
EVENT_MATERIAL_NEWS_PENALTY = float(os.getenv("EVENT_MATERIAL_NEWS_PENALTY", "20"))
EVENT_EXDIV_BLOCK_DAYS      = int(os.getenv("EVENT_EXDIV_BLOCK_DAYS", "2"))
# ★ 2026-11-29 使用者核准：上面的天數改以「交易日」計（今天起往後第 N 個交易日，含）。原本是日曆天，
# 週四／週五掃描看不到下週一（進場日）的除權息。列入 strategy_version._TRACKED，讓版本可區分。
EVENT_EXDIV_BLOCK_UNIT      = "trading_days"

# ★ 2026-11-29 使用者核准：影子學習資料由哪一個掃描時段寫入（"2200"＝22:00 補發掃描；改回 "1630" 即恢復舊做法）。
# 只影響學習資料的收集時點，不影響正式訊號，所以不列入 strategy_version._TRACKED。
# 22:00 沒有完成時，隔天 06:00 掃描代寫（sample_slot="0600_fallback"）。
SHADOW_SAMPLE_SLOT          = os.getenv("SHADOW_SAMPLE_SLOT", "2200")

# ★ 2026-11-30 使用者核准：5 次掃描「08:20 綜合定案」（設計與逐項出處：docs/design/SESSION_CONSENSUS_0820_1130.md）。
# 16:30／18:30／22:00／06:00 只產生觀察名單；08:20 依各次分數的 t 信賴下界（穩健分數）排序、至少 min_scans 次合格
# （且 ≥ min_ratio × 已完成次數）、08:20 仍合格，再以近 corr_lookback 日報酬相關 > corr_max 去除同漲同跌，才推正式訊號。
# min_scans、corr_max 為設計參數（尚未經資料驗證），列入 _TRACKED，改動須經核准。enabled=False 即恢復每次掃描直接推送。
SESSION_CONSENSUS = {
    "enabled": True, "final_slot": "0820", "fallback_slot": "0600",
    "min_scans": 3, "min_ratio": 0.6, "conf": 0.90,
    "corr_max": 0.7, "corr_lookback": 60, "corr_min_overlap": 40,
    "preview_push_slot": "2200", "store_top": 30,
}

# ★ 2026-11-12 LIVE13 計分面（使用者核准「一和二可以做」）：現金殖利率異常上限。台股正常現金
# 殖利率罕見 >15%，超過多為資料問題（除權息基準／面額變更／拆分／幣別／單位錯置）。
# 未通過核對的異常值不得拿來加分：fund_score._valuation 視同無殖利率（不加分、不入滿分），
# 顯示層（雷達榜）沿用同一門檻標「⚠待核對」。此常數影響正式訊號評分（fund_adjustment），
# 已列入 strategy_version._TRACKED（Champion 變更控管、快照同步重產）。
YIELD_ANOMALY_PCT = float(os.getenv("YIELD_ANOMALY_PCT", "15"))

COMMISSION_RATE  = 0.001425
TAX_RATE_SELL    = 0.003
# ★ 2026-11-13（使用者核准，依實際成交明細）：ETF（代號 00 開頭）賣出證交稅為 0.1%，不是股票的 0.3%。
#   實證：元大台灣50正2 賣出 52,960 元，證交稅 52 元（0.1%）；台泥賣出 8,025 元，證交稅 24 元（0.3%）。
TAX_RATE_SELL_ETF = 0.001
SHARES_PER_LOT   = 1000
# ★ 2026-11-13（使用者核准，依實際成交明細）：券商手續費＝成交金額×0.1425% 無條件捨去，最低 1 元
#   （15 筆實際成交逐筆核對：811 元收 1 元、3,196 元收 4 元）。原本 20 元會把小額交易成本高估數倍。
MIN_COMMISSION   = 1


# ★ 2026-12-31 B5（站主核准 OWNER-1231-QUANT7）：債券 ETF 停徵證券交易稅的適用期間（起、訖日都含），依代號字尾。
#   依據：證券交易稅條例第 2 條之 1。B（債券 ETF）自 2017-01-01 停徵、2026-12 修法延長到 2036-12-31；
#   D（主動式債券 ETF）自 2027-01-01 起到 2036-12-31（中央社 2026-12-22 三讀、12-30 公布）。
#   原條文排除槓桿及反向的債券 ETF（字尾 L、R），新條文是否仍排除無法確認，維持 0.1%，不當成免稅。
BOND_ETF_TAX_FREE = {"B": ("2017-01-01", "2036-12-31"), "D": ("2027-01-01", "2036-12-31")}


def sell_tax_rate(code=None, on=None) -> float:
    """賣出證交稅率：ETF／ETN／受益憑證（代號 00 開頭）0.1%，其餘 0.3%。code 可帶 .TW／.TWO 後綴；
    未知（None）時用股票稅率（較保守，不會低估成本）。
    on＝賣出成交日（YYYY-MM-DD 或日期物件）。債券 ETF（代號 00＋三碼＋B／D，分類沿用 etf_info.category）在停徵期間內
    為 0；沒有給日期、日期看不懂、或代號認不出是債券 ETF 時一律維持 0.1%，不當成免稅。"""
    c = str(code or "").split(".")[0]
    if not c.startswith("00"):
        return TAX_RATE_SELL
    if on is not None and re.fullmatch(r"00[0-9]{3}[BD]", c):
        from etf_info import category
        lo, hi = BOND_ETF_TAX_FREE[c[-1]]
        if category(c) == "bond" and re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(on)[:10]) and lo <= str(on)[:10] <= hi:
            return 0.0
    return TAX_RATE_SELL_ETF
# ★ 2026-10-09：以「真實交易」為目標，把成交現實納入損益模擬。
# SLIPPAGE_RATE：每一邊的滑價估計（買進成交略高、賣出略低、停損更差）。台股多數流動性股票
#   一兩個 tick，取 0.1% 為保守估計；可日後依實際成交回報校準。
# SHORT_BORROW_ANNUAL：放空借券年化費用估計（除手續費＋證交稅外），依持有天數計入放空損益，
#   讓多空績效公平可比（實際費率依券源浮動，這裡取 4% 作為保守估計值）。
SLIPPAGE_RATE       = 0.001
SHORT_BORROW_ANNUAL = 0.04

SCAN_TIME      = "16:30"
SCAN_TIMEZONE  = "Asia/Taipei"
MARKET_OPEN    = "09:00"
MARKET_CLOSE   = "13:30"

# ★ 修正：ema_trend 從 120 改成 60（需要 65 根，大多數股票都有）
INDICATOR_PARAMS = {
    "ema_fast": 10, "ema_mid": 20, "ema_slow": 60, "ema_trend": 60,
    "rsi_period": 14, "rsi_overbought": 70, "rsi_oversold": 30,
    "rsi_bull_zone": 50, "rsi_bear_zone": 50,
    "macd_fast": 12, "macd_slow": 26, "macd_signal": 9,
    "bb_period": 20, "bb_std": 2,
    "atr_period": 14, "adx_period": 14, "adx_min": 20,
    "vol_period": 20, "vol_surge_ratio": 1.5,
    "support_lookback": 60,
    "fib_levels": [0.236, 0.382, 0.5, 0.618, 0.786],
    "max_hold_days": 20, "min_hold_days": 3,
}
IND = INDICATOR_PARAMS

# ★ 修正：calc_all_indicators() 不分時框統一要求 ema_trend(120)+5=125 根K線才會判定 valid。
#   原本 weekly 只抓 100 根、hourly 只抓約 90 根(20天×4~5根/天)，兩者都低於125根，
#   代表週線/小時線的指標「一定」是 valid=False——週線確認趨勢(這是本策略文件開頭寫的核心邏輯)
#   實際上從來沒有真正生效過，check_multi_timeframe_tw() 裡的 weekly_bias 永遠是 "neutral"。
#   這裡把週線/小時線改成抓足夠的根數，讓多時框判斷真正跑得動。
TIMEFRAMES = {
    "weekly": {"interval": "1wk", "period": "5y",  "bars": 200, "label": "週線"},
    "daily":  {"interval": "1d",  "period": "1y",  "bars": 250, "label": "日線"},
    "hourly": {"interval": "1h",  "period": "90d", "bars": 200, "label": "小時線"},
}

SIGNAL_THRESHOLDS = {
    "min_score": 65, "high_conf": 80,
    "min_rr": 1.5, "min_adx": 20,
    "min_vol_ratio": 1.2,
    "min_market_cap": 5e8,
    # ★ 修正：2026-09-26——使用者要求把全市場掃描的流動性門檻從500張調低，
    # 讓更多股票被納入掃描範圍。用 /api/diagnostics/universe_thresholds
    # 實測目前全市場（上市+上櫃，扣掉股價≤5元）分布後，使用者選擇調到200張：
    # 500張→847檔，200張→1,163檔（多納入316檔，約+37%）。200張是這次列出的
    # 候選值裡，覆蓋率明顯提升、但均量門檻仍保留一定流動性緩衝的選擇（100張以下
    # 流動性風險開始明顯增加，可能放大零股買不到/賣不掉、滑價侵蝕分批出場獲利
    # 的問題——見稽核報告對分批出場49.1%勝率的討論）。
    "min_avg_volume": 200,
}
# ★ 2026-11-13：掃描會在大盤偏弱／財報密集期把 SIGNAL_THRESHOLDS["min_score"] 暫時調高（同一個 dict
#   物件被就地改寫）。策略版本（config_hash）必須代表「核准的基準設定」、不能隨當次的暫時調整變動，
#   否則同一套規則會被標成不同版本（2026-11-13 財報季把 65→70，影子血緣被記成 3b6c032b4106）。
#   這份是模組載入當下（任何掃描之前）的凍結副本，只供 strategy_version 計算版本用。
import copy as _copy
SIGNAL_THRESHOLDS_BASE = _copy.deepcopy(SIGNAL_THRESHOLDS)
THRESH = SIGNAL_THRESHOLDS

# ★ 新增：2026-09-19——使用者要求詳細檢測「做空是否可行」，用 backtester.py
# 新增的 by_direction 統計跑了一次 TW50 成分股的真實回測（bug修完後的現行邏輯，
# min_score=65，約243根日線/1年）：buy方向160筆交易、勝率63.6%、總損益
# +909,135；sell方向29筆交易（涵蓋19/50檔，不是單一個股拖累）、勝率只有
# 14.8%、總損益 -128,348，平均每筆虧4,426元——多空兩個方向的表現有非常明顯
# 的系統性落差。這個結果還沒扣掉真實放空要付的融券利息/借券費（backtester.py
# 目前buy/sell用同一套手續費+證交稅公式，完全沒有模擬融券的額外成本），代表
# 實際放空的表現只會比這個回測結果更差，不會更好。另外要誠實說明：這個回測
# 用的1年歷史區間剛好涵蓋哪一段大盤走勢（多頭或整理）沒有另外查證，如果這段
# 期間大盤/這些權值股整體是偏多頭格局，逆勢放空本來就會系統性地吃虧，不能
# 100%排除是「回測區間剛好對空方不利」而不是「空方邏輯本身设计有問題」——
# 但不管是哪個原因，現階段的證據都指向「現在的做空訊號不該被當成跟做多訊號
# 同等可信」。
#
# ★ 修正：2026-09-28——使用者明確要求重新開啟做空，接受做空整體勝率比純
# 做多低沒關係，但要求「用策略提高勝率，不要因為只做多讓系統看起來勝率
# 很高」。上面的分析已經指出兩個可能根因：(1) 回測期間大盤整體偏多頭，
# 逆勢放空系統性吃虧；(2) 放空訊號原本跟做多共用同一套門檻，沒有為放空
# 額外收緊。這裡針對這兩點做「有理由的收緊」，不是盲目切回原本那套跟
# 做多一樣寬鬆的邏輯：
#   1) SHORT_SIGNAL_THRESH：放空的分數/ADX/量能門檻都比做多更高，要求更強
#      的訊號共振才進場（見 signal_engine.py generate_signal_tw() 的套用）。
#   2) SHORT_REQUIRE_WEEKLY_BEARISH：週線偏空原本只是「不確認就扣分」的
#      軟性處理，這裡改成放空方向的硬性必要條件——沒有週線偏空確認，
#      這一檔股票的放空訊號直接不產生，不會靠日線/小時線硬湊分數過關。
#   3) SHORT_MAX_SENTIMENT：新增大盤情緒過濾，market_overview 算出來的
#      大盤情緒分數(0-100，見 data_fetcher.fetch_market_overview())必須
#      低於這個值（大盤不能偏多）才允許放空，直接針對「逆勢放空系統性
#      吃虧」這個根因假設。
# 誠實聲明：以上三個收緊手段本身沒有重新回測驗證過（沒有歷史資料可以
# 馬上驗證「收緊後勝率會不會真的提升」），是根據前面backtest結果的根因
# 假設設計的針對性調整，不是保證有效的解法。上線後要持續觀察 sell 方向
# 訊號的實際表現（可以用 /api/diagnostics/pending_signals 之類的既有工具
# 追蹤），如果收緊後表現還是差，代表根因假設可能是錯的，需要進一步收緊
# 或重新停用，不能自動假設「加了門檻就等於解決問題」。
#
# ★ 修正：2026-09-28（第二輪）——把上面這組收緊條件貼給 ChatGPT 跟
# Perplexity 兩邊獨立審查（使用者明確要求親自詢問，不是自己猜），兩邊
# 一致指出同一個架構問題：原本這幾個條件全部塞在 signal_engine.py 的同一段
# if 依序檢查，等於「大盤環境」「個股方向」「個股訊號強度」混在一起，
# 同一個資訊（週線、ADX）可能同時影響算分跟准駁，而且「大盤單日情緒分數」
# 當放空總開關容易把單日下跌誤判成空頭市場、隔天V轉就被巴。已重構為分層
# gate（見 signal_engine.py generate_signal_tw() 的 Layer1/2/3 說明與
# data_fetcher.py fetch_market_regime()），這裡的常數意義也跟著調整：
#   - SHORT_MAX_SENTIMENT：原本是「唯一」的大盤放空總開關，現在降級成
#     Layer1 內的次要保護（regime 允許放空的前提下，單日出現極端反彈才
#     暫緩一次），主要開關改成 fetch_market_regime() 的多日均線趨勢判斷。
#   - SHORT_REQUIRE_WEEKLY_BEARISH：不變，仍是 Layer2 的硬性條件。
#   - SHORT_SIGNAL_THRESH["min_adx"]：意義不變（Layer3 訊號強度門檻），
#     但現在必須先通過 Layer2 的 ADX 方向確認（+DI/-DI，adx_bias=="bearish"）
#     才會被檢查，避免「ADX很高但其實是強漲」被誤判成放空訊號夠強。
# ★ 修正：2026-10-16——使用者明確要求：「我不要我的策略只會做多，我希望也要
# 會做空，不管勝率怎麼樣我不要為了勝率好看就只會做多…我的實際發出來的訊號
# 也是要有會做空的訊號」。先前（2026-09-28）把放空訊號一律標成「研究版／
# 不可執行」(signal_engine.executable=False)，加上 Layer1 硬性要求「大盤中期
# 必須是空頭 regime 才准放空」，在多頭／盤整盤裡等於放空訊號永遠發不出來，
# 實務上策略就只會做多——這正是使用者不要的結果。這次依使用者指示放寬：
#   1) SHORT_EXECUTABLE=True：放空訊號改為正式可執行訊號，實際推播出去
#      （不再只是研究版橫幅）。但「系統目前沒有借券可得性／費率／強制回補／
#      軋空風險資料」這點是事實，不能謊報，所以 Telegram 改成保留一則較輕量
#      的放空風險提醒（見 telegram_bot.py），不再宣稱「不可執行」。
#   2) Layer1 regime 由「必須是空頭 regime」放寬為「只要不是明確多頭 regime
#      就准」（見 signal_engine.py）——個股本身走空時，大盤中性／盤整也允許
#      放空，只在大盤明確多頭時才擋（不對著強多頭逆勢放空）。
#   3) 門檻整體小幅放寬（min_score 75→70、min_adx 25→22、min_vol 1.5→1.3，
#      仍高於做多），SHORT_MAX_SENTIMENT 50→65（只有情緒明顯偏多的當日才暫緩）。
# 個股方向證據（週線硬性偏空＋ADX 方向確認）維持不變，確保發出的放空訊號
# 是「個股本身真的走空」，而不是硬湊——這同時守住使用者「我不要資訊錯誤」。
# ★ 2026-11-12 Champion 變更（使用者授權由 AI 決定；依據 docs/research/CHAMPION_REPLAY_2020_2026.md）：
#   把正式訊號引擎原封不動重播 2020–2026（全市場抽樣 11,759 筆已定案訊號），先在 2020–2023 列規則、
#   再到 2024–2026 驗證，三類訊號在「兩個期間」的 Champion 淨 R 皆顯著為負（95% 信賴區間不含零）：
#     · 放空：−0.303R／−0.239R（1,305 筆；被放空的股票之後 20 個交易日平均上漲 3.2%）
#     · 做多但週線不是偏多：−0.167R／−0.223R（2,693 筆）
#     · 做多但分數 < 75：−0.133R／−0.212R（3,515 筆）
#   停發這三類後，以新規則實際重播的結果：驗證期總虧損減少約 60%、訊號數減少約 36%；每筆期望值由
#   −0.146R 改善為 −0.095R（上線前以舊重播逐筆篩選的估計為 68%／45%／−0.085R，略為高估，
#   見 docs/research/EXIT_STUDY_2020_2026.md 第一節）。這是「減少虧損」，不是轉虧為盈。
#   三類被擋下的訊號，影子追蹤照常以假想單記錄並追蹤結果（short_off／gate_weekly_long／long_score；
#   2026-12-02 另加第四類 gate_bearish_long，見 LONG_BLOCK_IN_BEARISH_REGIME），
#   日後若行情改變使其轉正，資料會顯示出來；屆時再依證據決定是否恢復。
#   放空的各項關卡與門檻（下方）保留不動：影子假想單仍照這套關卡判定「若開放會不會發」。
ENABLE_SHORT_SIGNALS = False   # 2026-11-12 由 True 改為 False（放空僅做影子追蹤，不發正式訊號）
SHORT_EXECUTABLE = True       # 放空訊號是否為正式可執行訊號（True=實際推播，不再只是研究版）
LONG_SIGNAL_THRESH = {
    "min_score": 75,         # 做多的正式發訊門檻（最終分數）。SIGNAL_THRESHOLDS["min_score"]=65 保留為
}                            # 「影子觀察下限」：65～74 分的做多仍記成假想單追蹤，但不發正式訊號。
LONG_REQUIRE_WEEKLY_BULLISH = True   # 做多的硬性條件：週線須偏多（原本只是逆勢扣 2 分）
# ★ 2026-12-02 使用者核准（DECISION_LOG RES-1202-STOPRATE／CHG-1202-BEARLONG）：大盤中期空頭時不發新的做多訊號。
# 判定與放空閘門同一函式 data_fetcher._regime_from_closes（價格 < 60MA、60MA 斜率 < 0、20MA < 60MA 三者同時成立）。
# 依據：7 年重播（docs/research/STOP_RATE_OPTIONS_1202.md）空頭時做多兩段樣本皆顯著為負
#（2020–23 −0.19R [−0.34,−0.02]；2024–26 −0.73R [−1.00,−0.44]）。被擋的訊號照樣走完全部關卡，
# 以 gate_bearish_long 記成影子假想單（＝若取消此條件真的會發的訊號），可持續驗證。既有持倉照常結算。
# 大盤趨勢資料取不到（regime 不可用）時：2026-12-03 起由下方 LONG_BLOCK_WHEN_REGIME_MISSING 另行擋下（使用者核准）。
LONG_BLOCK_IN_BEARISH_REGIME = True
# ★ 2026-12-03 使用者核准（STRAT-1203-REGIMEGAP）：大盤中期趨勢資料抓不到（available=False）時，不確定是不是空頭，
# 新的做多一律先擋（fail-closed，與放空 Layer 1 相同）。與上兩類相同：走完其餘關卡後以 gate_regime_missing_long
# 記成影子假想單，可驗證。既有持倉照常結算。不列入 config_hash 追蹤常數（雜湊維持 f233cd85a876，見 DECISION_LOG）。
LONG_BLOCK_WHEN_REGIME_MISSING = True
SHORT_SIGNAL_THRESH = {
    "min_score": 70,        # 比做多的65高，做空仍要求較強的訊號共振才進場
    "min_adx": 22,           # 比做多的20高，要求較明確的趨勢強度（須先過ADX方向確認）
    "min_vol_ratio": 1.3,    # 比做多的1.2高，要求較明確的賣壓/量能確認
}
SHORT_MAX_SENTIMENT = 65    # Layer1 次要保護：regime已允許放空時，單日情緒分數仍 >= 這個值（明顯偏多）才暫緩一次
SHORT_REQUIRE_WEEKLY_BEARISH = True  # Layer2 硬性條件：週線必須明確偏空（不是軟性扣分）

# ★ 修正：2026-09-26（稽核 finding #8，文件化澄清，未刪值/未變更行為）——
# 下面每個分類的 "trail_stop" 欄位目前是死設定：signal_engine.calc_stop_loss_tw()/
# calc_take_profits_tw()（唯一讀 SWING_PARAMS 的兩處，見該檔案）只用了
# sl_atr_mult/tp1_rr/tp2_rr/tp3_rr 這四個 key，從未讀過 trail_stop，全專案
# 也沒有其他地方讀取這個 key（backtest_symbol_tw_partial() 的移動停損邏輯是
# 另外用 stage=="tp1"/"tp2" 硬寫的固定規則，見 backtester.py，沒有查這裡）。
# 保留這個 key 是因為它記錄了「哪個規模類別原本設計上該有移動停損」的產品
# 意圖，之後如果要把 backtester.py 那套「碰TP1移保本、碰TP2移TP1」的邏輯
# 也接進實盤 signal_engine，這裡的 True/False 就是現成的分類依據；在那之前
# 修改這個值不會對系統行為有任何影響，之後真的要用時記得同時更新這則註解。
SWING_PARAMS = {
    "大型股": {"sl_atr_mult": 1.5, "tp1_rr": 1.5, "tp2_rr": 2.5, "tp3_rr": 4.0, "trail_stop": True},
    "中型股": {"sl_atr_mult": 2.0, "tp1_rr": 2.0, "tp2_rr": 3.0, "tp3_rr": 5.0, "trail_stop": True},
    "小型股": {"sl_atr_mult": 2.5, "tp1_rr": 2.0, "tp2_rr": 4.0, "tp3_rr": 6.0, "trail_stop": False},
    "ETF":   {"sl_atr_mult": 1.2, "tp1_rr": 1.5, "tp2_rr": 2.0, "tp3_rr": 3.0, "trail_stop": True},
}

CIRCUIT_BREAKER = {
    "twii_drop_stop": -3.5, "twii_drop_caution": -2.0,
    "vix_extreme": 40, "vix_high": 30,
    # ★ 2026-11-08 使用者核准（依台股實際量能重校，見 docs/ai-governance/STRATEGY_ARCHITECTURE.md §6
    # 與 DECISION_LOG）：舊門檻 −20億/−50億 以 2026 日成交值 ~8,000~9,000億 來看幾乎天天觸發
    #（外資日常淨賣超動輒 ±100~300億），形同常態扣分、失去事件意義。改用全市場外資淨賣超的
    # 三層，對照真實分布（11/2 −735億屬家常、11/5 −1,024億為史上前10大、10/15 −3,025億史上最高）：
    #   caution −500億（~6% 成交值，扣 8 分）/ heavy −1,000億（~12%，扣 12 分）/
    #   stop −1,800億（~21%，史上前幾大恐慌日才暫停新多單；放空不受影響）。
    "foreign_sell_stop": -1800e8, "foreign_sell_heavy": -1000e8, "foreign_sell_caution": -500e8,
    "margin_change_warning": -5.0,
    # ★ 2026-11-29 使用者核准（資料源備援 B6）：VIX 在 Yahoo 與 CBOE 官方都拿不到最近一個已收盤美股交易日的值
    # （FRED 晚一天也視為拿不到）時，暫停所有新單。原本缺值以 VIX=20 頂替，VIX≥30 扣分與 ≥40 停多單都失效。
    "vix_missing_stop_new": True,
    "max_daily_signals": 10,
    # ★ 修正：2026-09-24——使用者反映實盤「常常停損、很少停利」，追查後用
    # /api/backtest/full 實跑 TW50 得到量化證據：做多勝出（tp1/tp2）交易平均
    # 要花 11.9 個交易日才觸價，其中 88.8% 的獲利交易是在超過 3 天之後才觸價
    # ——但 signal_expire_days 原本設 3，_resolve_pending_signals() 會在訊號
    # 產生滿 3 個交易日、還沒摸到停損/停利時，直接用當下市價強制平倉、標記
    # 「expired」。換句話說：backtest 拿來驗證策略勝率(59.4%)的邏輯，跟實盤
    # 真正在跑的持倉規則，兩者對「能不能等到停利」這件事的假設完全不一致，
    # 等於絕大多數backtest裡本來會贏的交易，實盤都還沒走到停利就被強制
    # 平倉、常常小虧收場（這正是使用者這幾週實際看到的4筆結算訊號：2 筆
    # sl + 2 筆 expired，4 戰全敗）。停損本身不受 expire_days 影響（sl 觸價
    # 是即時判斷，不用等到期限），所以延長 expire_days 不會放大單筆虧損上限，
    # 只是給真正會贏的訊號更多時間走到停利。改成 15 個交易日（約3週），
    # 用同一份回測資料估算可以讓約 74.5% 的獲利交易在到期前真正觸及停利
    # （3天只能接住 11.2%），是「多接住獲利」跟「不要放到無限久」之間的
    # 合理折衷；之後有更多樣本可以再依實際結算數字微調。
    # ★ 2026-11-12 Champion 變更（使用者核准）：15 → 60 個日曆天。
    # 依據 docs/research/EXIT_STUDY_2020_2026.md：把新規則下的正式訊號重播 2020–2026，對同一批訊號
    # 逐筆只改到期天數（停損、TP1／TP2／TP3 分批與移動保本完全不變）。現行 15 天有四到五成的單在到期時
    # 還沒走完；延長為 60 天後每筆淨 R 的成對差為：全市場抽樣 +0.161R（2020–2023）／+0.051R（2024–2026），
    # 臺灣 50 +0.099R／+0.111R，四格的 95% 區間皆不含零，勝率不降、不靠極端值（仍有 TP3 封頂）。
    # 已知限制：(1) 全市場抽樣在 2025、2026 兩年的成對差接近零；(2) 平均持有由約 11 天變為約 19～23 天，
    # 同時持倉名額周轉變慢；(3) 這不是事前判定規則選中的方案（選中的全程移動停損未過穩健性檢查）。
    # 停損不受到期天數影響，單筆最大虧損不變。已發出的訊號維持當時的 15 天（各訊號自帶 expire_days）。
    # 影子追蹤持續以「原 15 天到期」平行記錄同一批候選（實驗 E08），若樣本外顯示 60 天並未較好會如實呈現。
    "signal_expire_days": 60,
}
LEGACY_SIGNAL_EXPIRE_DAYS = 15   # 2026-11-12 以前產生、且沒有記錄自身到期天數的訊號／影子列所適用的到期天數
CB = CIRCUIT_BREAKER

# ★ 修正：2026-09-29——使用者回報「產業分類完全沒作用」，根因是
# stock_universe.py 的 _fetch_sector_info() 原本讀錯 TWSE 欄位名稱
# （「產業類別」實際上不存在，官方欄位叫「產業別」，且值是數字代碼要另外
# 查表），導致 sig["sector"] 長期以來要嘛是空字串、要嘛是預設值「其他」，
# 這裡定義的分組字串（"半導體"、"AI概念"、"電子零組件"…）從來沒有機會被
# 真正比對到，等於 MAX_PER_CORRELATION_GROUP 這個曝險上限形同虛設。
# 欄位讀取修好後，sig["sector"] 會是 TWSE 官方標準分類名稱（帶不帶「業」/
# 「工業」字尾照官方原文，見 stock_universe.py 的 INDUSTRY_CODE_MAP），這裡
# 的分組字串要跟著改成完全一致，不然還是比對不到。"AI概念" 不是 TWSE 官方
# 產業分類（只存在於 WATCHLIST_CORE 這份人工清單的 cat 欄位，跟 sig["sector"]
# 是兩條不相干的資料路徑），拿掉；半導體供應鏈相關的高連動性改用官方分類
# 裡本來就存在的「電子零組件業」「電腦及週邊設備業」一起涵蓋。
CORRELATION_GROUPS = [
    ["半導體業", "電子零組件業", "電腦及週邊設備業"],
    ["金融保險"],
    ["航運業"],
    ["生技醫療業"],
    ["ETF"],
]
# ★ 修正：2026-09-16——稽核（含跟 Perplexity/ChatGPT/Gemini 三方交叉比對）發現
# CORRELATION_GROUPS 定義了之後從未被任何邏輯引用，scanner.py 的同產業去重只看
# sig["sector"] 這個字串本身（例如「半導體」「AI概念」「電子零組件」是三個不同
# 字串，各自都能通過去重），完全沒有把這三個高度連動的產業視為同一曝險籃子。
# 結果就是「最大持倉5檔」這個限制可能名義上分散在5個不同sector字串，實際上
# 全部是半導體供應鏈，一旦該族群系統性回檔，5檔會同步觸及停損。這裡把
# CORRELATION_GROUPS 真正接進 scanner.py _filter_and_rank()，同一相關性群組
# （不論組內哪個sector字串）最多同時持有這個數量的部位（含已在手上的未平倉
# 部位，不是只看當天新掃出來的候選）。
MAX_PER_CORRELATION_GROUP = 2

# ★ 新增：2026-09-16——回應稽核報告 B1（財報公布前後無風險過濾，risk_manager.py
# 的模組說明明確承認過去移除了 check_earnings_risk）。這是三方 AI 交叉比對
# （Perplexity/ChatGPT/Gemini）後排定的最高優先剩餘項目。
#
# 台灣上市櫃公司財報法定申報截止日是證交所/櫃買中心統一規定、對全市場公司
# 都適用的固定日期（已用 WebSearch 查證 2026 年版本）：第一季季報 5/15、
# 第二季（半年報）8/14、第三季季報 11/14，均為「季末後45日」；年度財報是
# 「年度終了後3個月」，一般公司 3/31 前，實收資本額100億以上或金融保險業則
# 提前到 3/15 前。這幾個日期不需要額外資料源就能100%準確判斷「現在是不是
# 財報密集公告期」。
#
# 真正做到「某一檔股票精確哪一天公布財報」需要另外串接公開資訊觀測站(MOPS)
# 的個股財報/重大訊息查詢，但那類 TWSE 端點在這個專案裡已經有過活生生的
# 404失效前例（見 stock_universe.py 處置股清單的註解），與其冒著再引入一個
# 不穩定資料源的風險去追求「精確到哪一檔」，這裡先用「全市場所有個股在同一
# 個密集期都提高警覺（門檻微幅提高 + Telegram明確提示）」的保守、可驗證做法；
# 之後如果要做到逐檔精確過濾，應該另外評估 MOPS 整合的可行性與穩定性。
EARNINGS_SEASON_DEADLINES = [(3, 31), (5, 15), (8, 14), (11, 14)]
EARNINGS_SEASON_LOOKBACK_DAYS = 14  # 涵蓋約10個交易日的密集公告期（截止日前最後衝刺最密集）


def is_earnings_season(dt=None):
    """回傳 dt（預設現在）是否落在上述任一財報申報截止日前 EARNINGS_SEASON_LOOKBACK_DAYS
    天內（含截止日當天）。回傳 {"in_season": bool, "deadline": "MM/DD"|None, "days_left": int|None}。
    只依賴固定日期計算，不需要任何外部資料源，年年適用、不會因為上游API失效而悄悄失效。"""
    # 2026-12-03 稽核：預設改用台北時間。主機是 UTC，06:00 盤前掃描在 UTC 仍是前一天，
    # 財報密集期的第一天／最後一天會差一天（法定截止日以台灣日期為準）。門檻與天數都沒改。
    if dt is None:
        from zoneinfo import ZoneInfo
        dt = datetime.now(ZoneInfo("Asia/Taipei"))
    today = dt.date()
    for month, day in EARNINGS_SEASON_DEADLINES:
        deadline = datetime(dt.year, month, day).date()
        window_start = deadline - timedelta(days=EARNINGS_SEASON_LOOKBACK_DAYS)
        if window_start <= today <= deadline:
            return {"in_season": True, "deadline": f"{month}/{day}", "days_left": (deadline - today).days}
    return {"in_season": False, "deadline": None, "days_left": None}


WATCHLIST_CORE = {
    "0050.TW":   {"name": "元大台灣50",      "cat": "ETF",   "emoji": "📊", "priority": 1},
    "0056.TW":   {"name": "元大高股息",       "cat": "ETF",   "emoji": "💰", "priority": 1},
    "00878.TW":  {"name": "國泰永續高股息",   "cat": "ETF",   "emoji": "🌱", "priority": 1},
    "2330.TW":   {"name": "台積電",  "cat": "半導體",  "emoji": "💎", "priority": 1},
    "2454.TW":   {"name": "聯發科",  "cat": "半導體",  "emoji": "📱", "priority": 1},
    "2317.TW":   {"name": "鴻海",    "cat": "電子零組件","emoji": "🏭", "priority": 1},
    "2308.TW":   {"name": "台達電",  "cat": "電子零組件","emoji": "⚡", "priority": 1},
    "2382.TW":   {"name": "廣達",    "cat": "AI概念",  "emoji": "💻", "priority": 1},
    "6669.TW":   {"name": "緯穎",    "cat": "AI概念",  "emoji": "🤖", "priority": 1},
    "2376.TW":   {"name": "技嘉",    "cat": "AI概念",  "emoji": "🤖", "priority": 1},
    "2303.TW":   {"name": "聯電",    "cat": "半導體",  "emoji": "🔧", "priority": 2},
    "3711.TW":   {"name": "日月光",  "cat": "半導體",  "emoji": "⚡", "priority": 2},
    "2882.TW":   {"name": "國泰金",  "cat": "金融保險","emoji": "🏦", "priority": 2},
    "2881.TW":   {"name": "富邦金",  "cat": "金融保險","emoji": "🏦", "priority": 2},
    "2603.TW":   {"name": "長榮",    "cat": "航運",    "emoji": "🚢", "priority": 2},
    "2615.TW":   {"name": "萬海",    "cat": "航運",    "emoji": "⚓", "priority": 2},
}

TELEGRAM_CONFIG = {
    "free_signal_fields":  ["symbol","name","direction","score_grade","entry_zone","stop_loss","tp1","reason_brief"],
    "daily_report_time":   "16:45",
    "morning_brief_time":  "08:45",
    "max_signals_per_day": 10,
    "max_free_signals_per_day": 3,
}

FUBON_CONFIG = {
    "enabled": False, "paper_trading": True,
    "auto_trade": False, "market": "TSE",
    "order_type": "ROD", "price_type": "LMT",
}

SYSTEM = {
    "version":        "1.0.0",
    "name":           "台股波段智慧交易系統",
    "name_en":        "TW Stock Swing AI System",
    "timezone":       "Asia/Taipei",
    "web_port":       5000,
    "scan_batch_size": 50,
    # ★ 修正：2026-09-03——scanner.py 把單檔序列掃描改成同一批次內最多 4 檔
    # 並行後，這個值的意義從「每檔掃完後的序列延遲」變成「並行任務之間的
    # 啟動間隔」，數值需要跟著調降（原本 1.5 秒是序列執行時用來降低對外部
    # API 的請求頻率，並行模式下沿用同一數值只會讓整批任務啟動時間拉得
    # 更長，起不到原本的節流效果，也沒有縮短掃描時間的效果）。0.3 秒的
    # 啟動間隔搭配 4 檔並行，尖峰請求速率跟原本序列模式的量級相近，
    # 是保守但仍有感縮短總時間的折衷值；如果之後觀察到外部 API 出現更多
    # 429/逾時/憑證類錯誤，優先調高這個值，而不是調高並行數。
    "scan_delay_sec": 0.2,
    "cache_ttl_sec":  3600,
    "db_path":        "instance/twstock.db",
    "log_level":      "INFO",
}

# ★ 美編（2026-11-09）：原免責聲明為 4 段落、在每則 TG 訊息底部形成大片文字牆，
# 使用者反映整體顯示太擁擠。這裡收斂為精簡一段，但完整保留全部法律/正確性要點：
# ①AI 生成非投資建議、盈虧自負；②僅推播不下單、無券商停損單、SL/TP 為計算價位非保證成交；
# ③績效含滑價/手續費/稅/借券皆估計值、實際有落差；④「各出1/3」統計未按分批加權、實際不同。
# （各點的詳細稽核由來見 git 歷史本區塊舊版註解。）
DISCLAIMER = (
    "⚠️ 訊號由固定規則計算產生，僅供學習參考、非投資建議，盈虧自負。"
    "本系統僅推播、不自動下單、無券商停損單，SL/TP 為計算價位、非保證成交價。"
    "績效已估列滑價／手續費／證交稅／借券（皆估計值），實際可能有落差；"
    "「各出 1/3」為建議策略，系統統計以最先觸及的單一價位計算、未按分批加權。"
)

# 2026-12-03 使用者：「Telegram 的部分是主要以我站主為主，我沒有要給其他人 Telegram 的功能」。
# True＝所有 Telegram 推播只送站主（TELEGRAM_CHAT_ID）與管理員名單，不送公開頻道與 /start 訂閱者，
# /start 也不再加入訂閱。訂閱名單資料保留不刪（日後若要開放，改回 False 即可）。
TELEGRAM_OWNER_ONLY = True

# 2026-12-03 全站審查：公開頻道與訂閱者收到的版本。內容是「規則篩選紀錄」，不是對個人的買賣建議；
# 與網站服務條款（/terms）用同一套說法。站主／管理員私訊仍用上面完整的 DISCLAIMER。
DISCLAIMER_PUBLIC = (
    "⚠️ 規則篩選紀錄，非投資建議，也不是針對個人的建議；資料為盤後資料、非即時。"
    "本站不是證券投資顧問事業，價位為規則計算結果、非保證成交價，盈虧自負。"
)

# ════════════════════════════════════════════════
# ★ 新增：2026-09-25——使用者反映「今天沒開盤」（9/25中秋節），稽核發現
# get_market_session()（data_fetcher.py）跟所有排程（job_daily_scan、
# job_intraday_check 等，app.py）都只檢查「是不是週末」（weekday()>=5），
# 完全沒考慮國定假日——平日遇到國定假日（像中秋節、端午節這種不一定固定
# 在週末的假日）系統會誤判成「開盤」，照常觸發全市場掃描/盤中安全網檢查，
# 浪費運算資源，還可能把假日當天抓到的（其實是前一交易日的）舊報價誤判成
# 「今天有成功取得現價」。這裡把台灣證交所2026年已公告的休市日整理成一個
# 明確的日期集合，給 get_market_session() 和排程共用查詢。
# 資料來源（2026-09-25查證，人事行政總處115年行事曆＋券商休市日曆交叉比對）：
# 元旦、春節（含封關後2/12-2/13不開盤～2/22，2/23開紅盤）、和平紀念日、
# 兒童節/清明節、勞動節、端午節、中秋節、教師節、國慶日、光復節、行憲紀念日。
# ★ 重要：這份清單需要每年手動更新（台股休市日期每年都由交易所另行公告，
# 尤其是否有颱風假/臨時停市等特殊情況無法事先預測）。如果程式執行時的年份
# 不在下面的清單裡，get_market_session() 會退回只用「週末」判斷並記警告
# log，而不是直接出錯——避免年份切換時系統整個誤判成「永遠休市」。
TW_MARKET_HOLIDAYS = {
    2026: {
        "2026-01-01",  # 中華民國開國紀念日
        "2026-02-12", "2026-02-13",  # 春節前，市場不開盤（封關日2/11為最後交易日）
        "2026-02-16", "2026-02-17", "2026-02-18", "2026-02-19", "2026-02-20",  # 除夕～春節～小年夜補假
        "2026-02-27",  # 和平紀念日
        "2026-04-03", "2026-04-06",  # 兒童節/清明節（4/3補假、4/6補假）
        "2026-05-01",  # 勞動節
        "2026-06-19",  # 端午節
        "2026-09-25",  # 中秋節
        "2026-09-28",  # 教師節
        "2026-10-09",  # 國慶日補假
        "2026-10-26",  # 臺灣光復節補假
        "2026-12-25",  # 行憲紀念日
    },
    # ★ 2026-11-14：取自證交所 openapi holidaySchedule 實際回應（116 年度），只列平日休市
    # （已排除「國曆新年開始交易日」「農曆春節前最後交易日」「農曆春節後開始交易日」這些有開盤的日子）。
    # 官方 API 失敗時的備援；官方另有臨時公告（如颱風停市）則以官方為準。
    2027: {
        "2027-01-01",                                 # 開國紀念日
        "2027-02-02", "2027-02-03",                   # 春節前，市場無交易（僅辦理結算交割，2/1 為最後交易日）
        "2027-02-04", "2027-02-05", "2027-02-08", "2027-02-09", "2027-02-10",   # 除夕及春節（含補假；2/11 開始交易）
        "2027-03-01",                                 # 和平紀念日補假
        "2027-04-05", "2027-04-06",                   # 兒童節及民族掃墓節（含補假）
        "2027-04-30",                                 # 勞動節補假
        "2027-06-09",                                 # 端午節
        "2027-09-15",                                 # 中秋節
        "2027-09-28",                                 # 教師節
        "2027-10-11",                                 # 國慶日補假
        "2027-10-25",                                 # 臺灣光復暨金門古寧頭大捷紀念日
        "2027-12-24",                                 # 行憲紀念日補假
        "2027-12-31",                                 # 117 年開國紀念日補假
    },
}


# ★ 2026-12-02 策略輸入變更（使用者核准：「上櫃的融資融券與獲利品質也可以讓選股策略使用」；DECISION_LOG STRAT-1202-OTCFUND）：
# 選股掃描與基本面評分（正式策略與影子對照）納入上櫃獲利品質；選股用融資融券表的上櫃端點失敗時重試 3 次。
# 不在 strategy_version._TRACKED 內（只改資料涵蓋範圍，不改任何門檻或權重），config_hash 不變；
# 每筆訊號另記 data_scope 以便追溯。要回滾時改成 False 即可恢復原行為。
OTC_FUNDAMENTALS_IN_SCAN = True
