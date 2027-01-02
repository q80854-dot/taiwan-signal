"""
backtester.py — 台股波段版 v1.0
修正：pnl 改台股股數計算（含手續費+證交稅）
移除：外匯 pip/lot 計算、外匯黑名單
"""
import logging, time, math, bisect
from datetime import timedelta
from datetime import datetime, timezone
from typing import Dict, List, Optional
import bt_compare
from config import ACCOUNT_BALANCE_TWD, SIGNAL_THRESHOLDS as THRESH, COMMISSION_RATE, TAX_RATE_SELL, SHARES_PER_LOT, MIN_COMMISSION, CIRCUIT_BREAKER as CB, SHORT_SIGNAL_THRESH, SHORT_REQUIRE_WEEKLY_BEARISH

logger = logging.getLogger(__name__)

# ★ 2026-12-20（外部審查 S01–S12、B03、B05、B06）：回測結果結構版本（報表標頭用；不列入 strategy_version._TRACKED，
#   不影響 config_hash）。這一版起：總經／放空門檻／週線一律只用決策前已收盤的資料（S01、S12）；四條引擎共用
#   進場可成交判斷（S02）；期末部位改列「期末估值」、缺價沿用最近有效收盤（S03、S10）；命中目標與扣費淨勝分開
#   （S04）；借券費自實際成交日起算（S05）；報酬率分母明示（S06）；非有限權益判無效（S07）；資料不足／無訊號／
#   已成交三態與批次 coverage（S08、B05）；比較用共同樣本（S09）；Walk-forward 分列有成交窗（S11）。
#   舊欄位一律保留原名原值；新口徑放在新欄位，結果以 metrics_version 標示。
RESULT_SCHEMA = "2026-12-20"
METRICS_VERSION = RESULT_SCHEMA
# 2026-12-24 第一批：walk-forward 分窗勝率／活躍窗改用已平倉集合（舊欄位原值保留），以這個版本號標示新口徑。
WF_METRICS_VERSION = "2026-12-24"
EMPTY_UNIVERSE_ERROR = "來源無資料：股票清單是空的"
# 期末／缺價估值政策（站主待定，先採保守預設）：缺價沿用最近一次有效收盤；連續缺價超過這個交易日數標「不可評估」。
MAX_STALE_TRADING_DAYS = 5
MACRO_ASOF_RULE = ("總經調整（大盤漲跌、融資增減）只用決策日（成交日開盤）之前、且不早於訊號日（前一交易日）"
                   "那一筆已收盤資料；取資料序列的上一筆，不用日曆前一天。訊號日缺資料視為缺資料（不加減分），計入 missing_days。"
                   "來源只有交易日、沒有發布時間：以『前一交易日收盤後、決策日開盤前已公布』為保守假設。")
FUNDAMENTALS_ASOF_NOTE = ("月營收硬性過濾以決策日＝訊號日（前一交易日）收盤後查詢，依法定期限判斷可用：次月 10 日（含）起才視為上月已公告"
                          "（fundamentals.revenue_max_period_asof）。資料表沒有實際公布日欄位，一律用法定期限；成交日開盤前才到期的那一期不可用。"
                          "回測只用月營收，沒有用季報／年報。")


def _fin(v) -> bool:
    """是否為有限實數（排除 None、NaN、±inf、非數值）。"""
    try:
        return v is not None and not isinstance(v, bool) and math.isfinite(float(v))
    except (TypeError, ValueError):
        return False


def _asof_prior(series, keys, decision_day, signal_day=None):
    """★ 2026-12-20（外部審查 S01／S12）時點對齊：回傳 (值, 資料日期)。只取 keys（已排序的資料日期）裡
    『嚴格早於 decision_day』的最後一筆——日線決策在 decision_day 開盤成交，當天收盤之後才有的數字不可用。
    取的是資料序列的上一筆（連假、停牌自然跳過），不是日曆前一天。若那一筆比 signal_day（訊號日＝前一交易日）
    還舊，代表訊號日的資料缺漏，回 (None, None)：不拿更舊的數字頂替，由呼叫端當缺資料處理。"""
    if not series or not keys or not decision_day:
        return None, None
    j = bisect.bisect_left(keys, decision_day) - 1
    if j < 0:
        return None, None
    k = keys[j]
    if signal_day and k < signal_day:
        return None, None
    return series.get(k), k


def _macro_score_adj_asof(decision_day, signal_day, twii_chg_map, margin_chg_map, keys, stats):
    """總經加減分（規則與門檻同 _macro_score_adj），但只用決策前已收盤的資料（見 _asof_prior）。
    stats 累計：decisions、twii_missing_days、margin_missing_days。"""
    adj = 0
    stats["decisions"] = stats.get("decisions", 0) + 1
    v, _ = _asof_prior(twii_chg_map, keys.get("twii"), decision_day, signal_day)
    if v is None:
        stats["twii_missing_days"] = stats.get("twii_missing_days", 0) + 1
    elif v <= CB["twii_drop_caution"]:
        adj -= 10
    m, _ = _asof_prior(margin_chg_map, keys.get("margin"), decision_day, signal_day)
    if m is None:
        stats["margin_missing_days"] = stats.get("margin_missing_days", 0) + 1
    elif m <= CB.get("margin_change_warning", -5.0):
        adj -= 8
    return adj


def _fund_asof_count(stats, chk, fill_day):
    """★ 2026-12-20（外部審查 S12）累計月營收時點統計：查詢次數、被擋、缺資料，以及「若以成交日查詢會看到、
    但訊號日收盤後依法定期限尚未到期」而被排除的較新期別次數（n_excluded_by_timing）。"""
    from fundamentals import revenue_max_period_asof
    stats["n_checked"] = stats.get("n_checked", 0) + 1
    stats["n_blocked"] = stats.get("n_blocked", 0) + (1 if chk.get("blocked") else 0)
    stats["n_data_missing"] = stats.get("n_data_missing", 0) + (1 if chk.get("data_missing") else 0)
    used, fill_p = chk.get("asof_max_period"), revenue_max_period_asof(fill_day)
    if used and fill_p and fill_p > used:
        stats["n_excluded_by_timing"] = stats.get("n_excluded_by_timing", 0) + 1


def _fund_asof_report(stats, enabled):
    if not enabled:
        return None
    from fundamentals import REVENUE_ASOF_RULE_VERSION
    return {"rule_version": REVENUE_ASOF_RULE_VERSION, "basis": "statutory_deadline", "decision_day": "signal_day_close",
            "n_checked": stats.get("n_checked", 0), "n_blocked": stats.get("n_blocked", 0),
            "n_data_missing": stats.get("n_data_missing", 0),
            "n_excluded_by_timing": stats.get("n_excluded_by_timing", 0),
            "quarterly_used": False}


def _macro_asof_report(stats, enabled):
    if not enabled:
        return None
    tm = stats.get("twii_missing_days", 0); mm = stats.get("margin_missing_days", 0)
    return {"rule": MACRO_ASOF_RULE, "decisions": stats.get("decisions", 0), "twii_missing_days": tm,
            "margin_missing_days": mm, "missing_days": tm + mm,
            "degraded": bool(tm or mm)}


def _ret_pct(pnl, base):
    """★ 2026-12-20（外部審查 S06）報酬率＝pnl ÷ base × 100；base 缺、≤0 或小於 1 元（極小值）回 None（顯示「—」）。"""
    try:
        if not _fin(pnl) or not _fin(base) or float(base) < 1.0:
            return None
        return round(float(pnl) / float(base) * 100, 2)
    except Exception:
        return None


def _net_outcome_stats(trades):
    """★ 2026-12-20（外部審查 S04）扣費後淨勝負（與『命中目標』分開）：
    只統計已成交平倉的交易（terminal_valued＝期末估值者另列 n_terminal_valued，不進分母）；
    淨損益 >0 勝、<0 負、=0 平；分母＝勝＋負＋平；分母為 0 時 net_win_rate=None（前端顯示「—」）。"""
    filled = [t for t in (trades or []) if not t.get("terminal_valued")]
    pnl = [t.get("pnl_twd", t.get("pnl", 0)) or 0 for t in filled]
    w = sum(1 for x in pnl if x > 0); l = sum(1 for x in pnl if x < 0); f = sum(1 for x in pnl if x == 0)
    den = w + l + f
    return {"n_net_win": w, "n_net_loss": l, "n_flat": f, "n_terminal_valued": len(trades or []) - len(filled),
            "n_filled_trades": len(filled), "net_win_denominator": den,
            "net_win_rate": round(w / den * 100, 1) if den else None}


def _target_hit_stats(trades, hit):
    """命中目標率：已成交平倉的交易中，至少碰到一個停利目標的比例（不看扣費後損益）。分母 0 回 None。"""
    filled = [t for t in (trades or []) if not t.get("terminal_valued")]
    n = sum(1 for t in filled if hit(t))
    return {"n_target_hit": n, "target_hit_rate": round(n / len(filled) * 100, 1) if filled else None}


def _hit_by_result(t):
    return str(t.get("result", "")) in ("tp1", "tp2", "tp3")


def _hit_by_legs(t):
    return any(str(l.get("stage")) in ("tp1", "tp2", "tp3") for l in (t.get("legs") or []))


def _cov_new(requested):
    """★ 2026-12-20（外部審查 B05、介面約定）批次覆蓋率：分母固定為請求檔數，逐檔可查狀態與原因。"""
    return {"requested": int(requested), "processed": 0, "succeeded": 0, "insufficient": 0,
            "failed": 0, "skipped": 0, "items": []}


def _cov_add(cov, ticker, status, reason=""):
    cov["items"].append({"ticker": ticker, "status": status, "reason": reason or ""})
    if status == "skipped":
        cov["skipped"] += 1
        return
    cov["processed"] += 1
    if status in ("ok", "no_signal"):
        cov["succeeded"] += 1
    elif status == "insufficient":
        cov["insufficient"] += 1
    else:
        cov["failed"] += 1


def _resolve_targets(tickers, **kw):
    """★ 2026-12-20（外部審查 B03）只有 tickers 為 None 才用預設（臺灣 50 歷史成分）；明確傳入空清單不可偷偷換成
    台灣 50，回 (None, 錯誤結果)。"""
    if tickers is None:
        return _tw50_targets(**kw), None
    t = tickers if isinstance(tickers, _PitTargets) else list(tickers)
    if not t:
        return None, {"error": EMPTY_UNIVERSE_ERROR, "status": "insufficient", "coverage": _cov_new(0),
                      "result_schema": RESULT_SCHEMA, "completed_at": datetime.now(timezone.utc).isoformat()}
    return t, None


def _single_status(r):
    """單檔結果 → coverage 狀態與原因。"""
    if not isinstance(r, dict):
        return "failed", "回傳格式錯誤"
    if "error" in r:
        return (r.get("status") or ("insufficient" if "不足" in str(r.get("error")) else "failed")), str(r.get("error"))
    bad = _nonfinite_reason(r)
    if bad:
        return "failed", bad
    st = r.get("status") or ("ok" if r.get("n_trades") else "no_signal")
    return st, ("" if st == "ok" else "可交易但期間內沒有成交" if st == "no_signal" else str(r.get("reason") or ""))


def _nonfinite_reason(r):
    """結果含非有限數值（NaN／±inf）時回原因（不可進排行榜，S07）；正常回 None。"""
    for k in ("return_pct", "sharpe", "max_drawdown", "total_pnl_twd", "win_rate", "final_balance"):
        v = r.get(k)
        if v is not None and not _fin(v):
            return f"結果含非有限數值（{k}={v}），不列入排行榜"
    for i, v in enumerate(r.get("equity_curve") or []):
        if not _fin(v):
            return f"權益曲線第 {i} 點為非有限值（{v}），不列入排行榜"
    return None


# ★ 2026-12-06 F-09②（站主核准）：績效口徑。
#   - 年化依「實際日期跨度」：年數＝(最後日期−起始日期)的日曆天數÷365.25；年化報酬＝(1+總報酬)^(1/年數)−1。
#     不再用 K 棒根數÷252（K 棒缺日、停牌時根數會少於實際交易日，年化被灌水）。
#   - 夏普值：逐期（相鄰兩點）超額報酬的平均÷標準差×√(每年期數)，每年期數＝報酬期數÷年數（實際期間的觀測密度）；
#     每期無風險報酬＝(1+年利率)^(1/每年期數)−1，年利率取 config.PERF_RISK_FREE_ANNUAL（預設臺灣銀行一年期定存固定利率，
#     來源與查核日期見 config）。設為 0 時標示「未扣除無風險利率」。
#   - 樣本期間以交易日曆（freshness.is_trading_day）計算的交易日數少於 PERF_MIN_TRADING_DAYS（20）時，
#     年化報酬、夏普值、卡瑪比不計算（列入 undefined，前端顯示「—」並註明原因）；沒有日期時同樣不年化。
def _perf_basis():
    """績效口徑說明（前端顯示用）：無風險利率值、來源、查核日期、年化方式。"""
    try:
        from config import PERF_RISK_FREE_ANNUAL as rf, PERF_RISK_FREE_SOURCE as src, PERF_RISK_FREE_CHECKED as chk, \
            PERF_MIN_TRADING_DAYS as mtd
    except Exception:
        rf, src, chk, mtd = 0.0, None, None, 20
    rf = float(rf or 0)
    return {"risk_free_annual": rf, "risk_free_annual_pct": round(rf * 100, 3), "risk_free_source": src if rf > 0 else None,
            "risk_free_checked": chk if rf > 0 else None, "risk_free_applied": rf > 0,
            "min_trading_days": int(mtd),
            "annualization": "依實際日期跨度：年數＝日曆天數÷365.25；夏普值每年期數＝報酬期數÷年數，每段報酬扣除該段實際天數的無風險報酬",
            "risk_free_note": (f"夏普值已扣除年無風險利率 {rf*100:.3g}%（{src}" + (f"，查核日 {chk}" if chk else "") + "）")
                              if rf > 0 else "夏普值未扣除無風險利率"}


def _trading_days_between(d0, d1):
    """d0（不含）到 d1（含）之間的交易日數（交易日曆）。"""
    import freshness
    from data_fetcher import _is_tw_market_holiday

    def _hol(x):          # 休市查詢失敗時拋出（不像 freshness 預設那樣當成開市），由呼叫端標「交易日曆無法取得」
        return bool(_is_tw_market_holiday(x))
    n = 0; d = d0
    while d < d1:
        d = d + timedelta(days=1)
        if freshness.is_trading_day(d, holiday=_hol):
            n += 1
    return n


def _with_base_day(trade_dates):
    """績效計算用的日期序列：基準點＝第一個可交易日的「前一個市場交易日」（交易日曆），之後接各可交易日。
    Codex 12/06 第 3 輪 #5：基準點不可直接用前一根 K 棒的日期——中間若有停牌／行情空窗，會把不可交易的日子算進樣本。
    交易日曆查詢失敗時回 None（績效函式會標「缺少有效的起訖日期」，不年化）。"""
    import freshness
    from data_fetcher import _is_tw_market_holiday
    d0 = _parse_day(trade_dates[0]) if trade_dates else None
    if d0 is None:
        return None
    try:
        p = d0
        for _ in range(30):
            p = p - timedelta(days=1)
            if freshness.is_trading_day(p, holiday=lambda x: bool(_is_tw_market_holiday(x))):
                return [p.strftime("%Y-%m-%d")] + list(trade_dates)
    except Exception as e:
        logger.warning(f"_with_base_day：交易日曆查詢失敗：{e}")
    return None


def _parse_day(s):
    try:
        return datetime.strptime(str(s)[:10], "%Y-%m-%d")
    except (TypeError, ValueError):
        return None


def calc_performance_metrics(equity_curve, trades=None, dates=None):
    # ★ 修正：2026-09-19——稽核發現這個函式在「資金歸零/穿倉」（equity 跌到 <=0）
    # 的極端情境下會直接 crash，不是回傳一個難看的數字而已：
    #  1) peak 若曾經是 <=0，(peak-v)/peak 會除以0或除以負數，drawdown 失真。
    #  2) returns 逐筆用前一天equity當分母，若中途某天equity<=0，同樣除以0。
    #  3) 最關鍵：total_ret<=-1（等於整體虧光或更慘）時，1+total_ret<=0，
    #     Python對「負數的浮點數次方（非整數指數）」不會報錯，而是安靜地
    #     回傳一個complex（複數），接下來 round(annual_ret*100,2) 對complex
    #     呼叫 round() 才會真的丟 TypeError 把整個函式炸掉——這個函式是
    #     backtester.py 全市場批次回測會呼叫的（見 backtester.py:148），單一
    #     一檔股票在回測期間出現穿倉情境，就會讓整批回測job當掉、卡在
    #     "running" 或被外層try/except吞成 "error"，使用者拿不到任何結果。
    #     這裡全面補上防禦：equity<=0 一律視為無效資料，不讓後面的算式繼續跑。
    # ★ 2026-12-06 F-09②：dates 為與 equity_curve 等長的日期（YYYY-MM-DD），用來以實際期間年化（見上方口徑說明）。
    basis = _perf_basis()
    if not equity_curve or len(equity_curve)<2: return {"valid":False,"basis":basis}
    # ★ 2026-12-20（外部審查 S07）：NaN 與任何數比較皆為 False——[100, NaN, 100] 原本會得到 valid、最大回撤 0、
    #   評級「優」；[100, inf] 也 valid、總報酬無限；None 則直接讓 <= 比較丟例外。入口先擋非有限值，回傳位置與原因。
    for _i, _v in enumerate(equity_curve):
        if not _fin(_v):
            return {"valid":False,"basis":basis,"invalid_index":_i,
                    "reason":f"權益曲線第 {_i} 點為非有限值或缺值（{_v}），無法計算績效指標"}
    for _i, _v in enumerate(equity_curve):
        if _v<=0:
            return {"valid":False,"basis":basis,"invalid_index":_i,
                    "reason":"equity_curve 出現歸零或負值（穿倉），無法計算績效指標"}
    peak=equity_curve[0]; max_dd=0.0
    for v in equity_curve:
        if v>peak: peak=v
        dd=(peak-v)/peak
        if dd>max_dd: max_dd=dd
    returns=[(equity_curve[i]-equity_curve[i-1])/equity_curve[i-1] for i in range(1,len(equity_curve))]
    total_ret=(equity_curve[-1]-equity_curve[0])/equity_curve[0]
    reasons={}
    # 實際期間：起訖日期與交易日數
    d0=d1=None; n_td=None; cal_days=None; days_all=None
    if dates is not None and len(dates)==len(equity_curve):
        days_all=[_parse_day(x) for x in dates]
        d0=days_all[0]; d1=days_all[-1]
    if d0 is None or d1 is None or d1<=d0:
        period_why="缺少有效的起訖日期，無法以實際期間年化"
    elif any(x is None for x in days_all) or any(days_all[i]<=days_all[i-1] for i in range(1,len(days_all))):
        # Codex 12/06 第 1 輪 #7：中間日期缺漏或未依序排列＝報酬期間無法確認，不年化（不只看首尾）
        period_why="日期序列有缺漏或未依時間排列，無法確認每段報酬的期間"
    else:
        cal_days=(d1-d0).days
        try:
            n_td=_trading_days_between(d0,d1)
        except Exception as e:                       # 交易日曆讀不到：不年化（不改用 K 棒數硬算）
            logger.warning(f"calc_performance_metrics：交易日曆計算失敗：{e}")
            n_td=None
        if n_td is None:
            period_why="交易日曆無法取得，無法確認樣本期間"
        elif n_td<basis["min_trading_days"]:
            period_why=f"樣本期間只有 {n_td} 個交易日（少於 {basis['min_trading_days']} 個），年化數字沒有意義"
        else:
            period_why=None
    years=cal_days/365.25 if (period_why is None and cal_days) else None
    sharpe_ok=False; sharpe=0; ppy=None
    if years and len(returns)>1:
        ppy=len(returns)/years
        # 每段報酬扣除「該段實際日曆天數」對應的無風險報酬（Codex 12/06 第 1 輪 #7：期間不等長時不扣同一個數）
        _rf_a=basis["risk_free_annual"]          # 用原始設定值計算，顯示時才四捨五入（Codex 12/06 第 3 輪 #6）
        excess=[returns[i-1]-((1+_rf_a)**((days_all[i]-days_all[i-1]).days/365.25)-1) for i in range(1,len(days_all))]
        mean_e=sum(excess)/len(excess)
        # 分母用策略報酬本身的標準差（無風險報酬只影響分子）：權益完全沒有波動時仍判定「無法定義」，
        # 不會因為各段天數不同使扣除後的數列出現假波動
        mean_r=sum(returns)/len(returns)
        std_e=math.sqrt(sum((r-mean_r)**2 for r in returns)/max(len(returns)-1,1))
        sharpe_ok=std_e>1e-10 and math.isfinite(mean_e/std_e)
        sharpe=round(mean_e/std_e*math.sqrt(ppy),3) if sharpe_ok else 0
        if not sharpe_ok:
            reasons["sharpe"]="報酬沒有波動（標準差為 0），夏普值無法定義"
    elif period_why:
        reasons["sharpe"]=period_why
    else:
        reasons["sharpe"]="報酬期數不足，夏普值無法定義"
    annual_ok=False; annual_ret=0
    if years:
        if (1+total_ret)>0:
            try:
                annual_ret=(1+total_ret)**(1/years)-1
                annual_ok=math.isfinite(annual_ret)
            except OverflowError:
                annual_ok=False
            if not annual_ok:
                annual_ret=0; reasons["annual_return"]="年化結果超出可表示範圍"
        else:
            annual_ret=-1.0; annual_ok=True
    else:
        reasons["annual_return"]=period_why or "缺少有效的起訖日期"
    annual_ret=round(annual_ret,4)
    calmar_ok=annual_ok and max_dd>0 and math.isfinite(annual_ret/max_dd)
    calmar=round(annual_ret/max_dd,3) if calmar_ok else 0
    if not calmar_ok:
        reasons["calmar"]=reasons.get("annual_return") or "期間內沒有回撤，卡瑪比無法定義"
    wins=[t for t in (trades or []) if t.get("pnl_twd",t.get("pnl",0))>0]
    losses=[t for t in (trades or []) if t.get("pnl_twd",t.get("pnl",0))<0]
    max_consec=0; cur=0
    for t in (trades or []):
        if t.get("pnl_twd",t.get("pnl",0))<0: cur+=1; max_consec=max(max_consec,cur)
        else: cur=0
    avg_win =sum(t.get("pnl_twd",t.get("pnl",0)) for t in wins) /max(len(wins),1)
    avg_loss=sum(abs(t.get("pnl_twd",t.get("pnl",0))) for t in losses)/max(len(losses),1)
    wr=len(wins)/max(len(wins)+len(losses),1)
    # ★ 12/05 稽核 F-09①：無法定義的指標原本回 0，畫面上和「真的是 0」分不出來 → 另列名單，前端顯示「—」
    #   只標「比率類」指標；勝率各結果的分母不同，由前端用該結果自己的勝／負筆數判斷。
    undefined=[k for k,bad in (("sharpe",not sharpe_ok),("calmar",not calmar_ok),("annual_return",not annual_ok)) if bad]
    basis=dict(basis, period_start=d0.strftime("%Y-%m-%d") if d0 else None, period_end=d1.strftime("%Y-%m-%d") if d1 else None,
               trading_days=n_td, calendar_days=cal_days, n_periods=len(returns),
               periods_per_year=round(ppy,1) if ppy else None, undefined_reasons=reasons)
    if not all(_fin(x) for x in (sharpe, max_dd, calmar, annual_ret, total_ret)):     # 輸出端再檢查一次（S07）
        return {"valid":False,"basis":basis,"reason":"績效指標計算結果出現非有限值"}
    return {"valid":True,"undefined":undefined,"basis":basis,"sharpe":sharpe,
            "sharpe_grade":("優" if sharpe>=2 else "良" if sharpe>=1.5 else "普" if sharpe>=1 else "差") if sharpe_ok else "—",
            "max_drawdown":round(max_dd*100,2),"dd_grade":"優" if max_dd<0.05 else "良" if max_dd<0.10 else "普" if max_dd<0.20 else "危險",
            "calmar":calmar,"annual_return":round(annual_ret*100,2),"total_return":round(total_ret*100,2),
            "win_rate":round(wr*100,1),"actual_rr":round(avg_win/avg_loss,2) if avg_loss>0 else 0,
            "max_consec_loss":max_consec,"n_trades":len(trades or []),"equity_start":equity_curve[0],"equity_end":equity_curve[-1]}

# ★ 新增：2026-09-24——使用者要求「用新增的東西（K線快取／總經權重／基本面硬性
# 過濾）做詳細回測，跟過去策略比較勝率有沒有提升」，後續並明確要求「用真實資料
# 回測，不要假數據，能補的都補上」。目前實際能不能被回測驗證：
#   1) K線持久化快取（ohlcv_bars）：純基礎設施，不改變任何訊號判斷邏輯，只是把
#      fetch_ohlcv() 的資料來源從「每次重新下載」換成「本地快取+增量更新」，回測
#      跟實盤用的是同一份 fetch_ohlcv()，所以這裡的改動對回測結果完全沒有影響
#      （唯一影響是回測跑起來變快）——不需要、也沒辦法用「勝率有沒有提升」來
#      驗證這塊，這裡不對它做任何回測。
#   2) 總經指標加權：backtester.backtest_symbol_tw() 呼叫的是
#      check_multi_timeframe_tw()，不是 generate_signal_tw()，原本完全繞過新邏輯。
#      use_macro_overlay 參數在回測迴圈裡「補」上這段調整，涵蓋兩項有真實歷史
#      資料可用的指標：
#        - 大盤(TWII)熔斷：用 yfinance ^TWII 真實歷史指數，見 _fetch_twii_change_map()。
#        - 融資餘額日增減：用 TWSE MI_MARGN 的歷史 date= 查詢（已用 WebFetch 實測
#          驗證過真的能查到過去日期的資料）回填的真實歷史，見
#          data_fetcher.backfill_margin_history() 跟 _fetch_margin_chg_map()。
#      外資買賣超這項仍然沒做：市場總計端點(BFI82U)實測完全不支援歷史日期查詢，
#      個股層級的T86雖然支援歷史查詢，但要換算成全市場買賣超金額需要逐股乘上
#      當天股價再加總（上千檔×幾百個交易日），這個專案自己的文件也記錄過T86本身
#      不穩定，成本/風險不成比例，這裡誠實地不做。
#   3) 個股基本面月營收硬性過濾：fetch_monthly_revenue_map()（TWSE OpenAPI）只有
#      當下快照、沒有歷史查詢參數（已實測），但另外查到 MOPS 有官方歷史月營收
#      彙總頁（t21sc03，台股量化圈公開常用的正式資料來源），可以回填真實歷史，
#      見 fundamentals.backfill_monthly_revenue_history()。use_fundamentals_filter
#      參數在回測迴圈裡，用「事後（point-in-time，考慮申報時間差、不作弊看未來
#      資料）」的方式套用這項硬性過濾，見 fundamentals.check_fundamental_hard_filter_asof()。
_twii_chg_cache: Dict = {}

def _fetch_twii_change_map() -> Dict[str, float]:
    """回傳 {日期字串: 當日大盤(TWII)漲跌%}，用來在回測裡重建「這一天，
    如果 check_market_circuit_breaker() 有被套用，會不會觸發」。用 fetch_ohlcv
    抓（跟系統其他地方抓K線走同一條路，也會吃到新的 ohlcv_bars 持久化快取），
    不是另外發明一套抓取邏輯。"""
    if _twii_chg_cache.get("map") is not None and time.time() - _twii_chg_cache.get("ts", 0) < 3600:
        return _twii_chg_cache["map"]
    try:
        from data_fetcher import fetch_ohlcv
        data = fetch_ohlcv("^TWII", "daily")
        if not data or not data.get("dates"):
            logger.warning("_fetch_twii_change_map: 抓不到 ^TWII 歷史資料，總經回測這部分會跳過（視同大盤正常）")
            return {}
        dates = data["dates"]; closes = data["closes"]
        chg_map = {}
        for i in range(1, len(closes)):
            if closes[i-1]:
                chg_map[dates[i]] = round((closes[i] - closes[i-1]) / closes[i-1] * 100, 2)
        _twii_chg_cache["map"] = chg_map
        _twii_chg_cache["ts"] = time.time()
        return chg_map
    except Exception as e:
        logger.warning(f"_fetch_twii_change_map: {e}")
        return {}

_margin_chg_cache: Dict = {}

def _fetch_margin_chg_map() -> Dict[str, float]:
    """回傳 {日期字串: 當日融資餘額漲跌%}，讀 data_fetcher.backfill_margin_history()
    回填進 state_store 的真實歷史（不是即時抓取——回測不該在迴圈裡對 TWSE
    發出幾百次即時請求，那是回填腳本的工作，回測這裡只負責查表）。"""
    if _margin_chg_cache.get("map") is not None and time.time() - _margin_chg_cache.get("ts", 0) < 3600:
        return _margin_chg_cache["map"]
    try:
        from state_store import store
        m = store.get_margin_chg_map()
        _margin_chg_cache["map"] = m
        _margin_chg_cache["ts"] = time.time()
        return m
    except Exception as e:
        logger.warning(f"_fetch_margin_chg_map: {e}")
        return {}

def _macro_score_adj(day_date: Optional[str], twii_chg_map: Dict[str, float],
                      margin_chg_map: Optional[Dict[str, float]] = None) -> int:
    """複製 signal_engine.generate_signal_tw() 裡那段 macro_adj 的邏輯：大盤(TWII)
    熔斷、融資餘額急縮這兩項有真實歷史資料可查的指標（外資買賣超見上方說明，
    沒有可用的歷史資料，不在這裡）。門檻跟扣分幅度直接沿用 risk_manager 裡
    check_market_circuit_breaker()／check_margin_change() 的真實規則(CB)，
    不是另外發明一套。margin_chg_map 沒有資料的日期（還沒回填到）視同無異常，
    不憑空扣分。"""
    adj = 0
    if day_date and day_date in twii_chg_map:
        if twii_chg_map[day_date] <= CB["twii_drop_caution"]:
            adj -= 10
    if day_date and margin_chg_map and day_date in margin_chg_map:
        if margin_chg_map[day_date] <= CB.get("margin_change_warning", -5.0):
            adj -= 8
    return adj

# ★ 新增：2026-09-28——item 3（walk-forward/OOS 驗證第二輪已上線的放空分層閘門，
# ChatGPT 明確建議「先驗證再動 alpha_score」）。backtest_symbol_tw() 原本完全沒有
# 套用 signal_engine.generate_signal_tw() 裡新增的 Layer1 Market Regime Gate／
# Layer2 ADX方向確認（adx_bias）——回測只呼叫 check_multi_timeframe_tw()，這兩層
# 閘門是 generate_signal_tw() 自己額外做的過濾，回測完全繞過了。這裡補上「歷史
# 逐日 TWII regime」重建（不是只算「現在這一天」再套用到整段歷史，那會是用未來
# 資料污染過去判斷的look-ahead bias），讓回測放空進場邏輯能跟實盤對齊。
# 大盤情緒(SHORT_MAX_SENTIMENT)這項次要保護因為系統沒有歷史逐日 sentiment_score
# 資料可回填，比照 _fetch_margin_chg_map() 「沒有歷史回填資料就誠實跳過，不假裝
# 一直通過」的既有原則，這裡不套用，跟 run_comparison_backtest_tw() 對外資買賣超
# 的處理方式一致。
_twii_regime_cache: Dict = {}

def _fetch_twii_regime_series() -> Dict[str, bool]:
    """回傳 {日期字串: bearish_regime bool}，判定邏輯跟 data_fetcher.
    fetch_market_regime() 完全一致（price<MA60 且 MA60的5日斜率<0 且 MA20<MA60），
    差別是這裡對 ^TWII 全部歷史「逐日」重算，每一天都只用「那天當下看得到」的
    價格窗口（跟 backtest_symbol_tw() 其他地方逐K棒重建 tf_data 一樣的紀律），
    不是拿最新一天算出來的單一 regime 套用到整段歷史。資料不足65根（60日MA+
    5日斜率回看）的日期不會出現在回傳的 map 裡，呼叫端要當成「不確定、不放行」
    處理（見 _short_gate_pass()）。"""
    if _twii_regime_cache.get("map") is not None and time.time() - _twii_regime_cache.get("ts", 0) < 3600:
        return _twii_regime_cache["map"]
    try:
        from data_fetcher import fetch_ohlcv
        data = fetch_ohlcv("^TWII", "daily")
        if not data or not data.get("dates"):
            logger.warning("_fetch_twii_regime_series: 抓不到 ^TWII 歷史資料，Market Regime Gate 這部分驗證會跳過")
            return {}
        dates = data["dates"]; closes = data["closes"]; n = len(closes)
        ma60_list = [None] * n
        run_sum = 0.0
        for i in range(n):
            run_sum += closes[i]
            if i >= 60:
                run_sum -= closes[i - 60]
            if i >= 59:
                ma60_list[i] = run_sum / 60
        regime_map = {}
        for i in range(n):
            if i < 64 or ma60_list[i] is None or ma60_list[i - 5] is None:
                continue
            ma60 = ma60_list[i]; ma60_5ago = ma60_list[i - 5]
            ma60_slope_pct = (ma60 - ma60_5ago) / ma60_5ago * 100 if ma60_5ago else 0.0
            ma20 = sum(closes[i - 19:i + 1]) / 20
            price = closes[i]
            regime_map[dates[i]] = bool(price < ma60 and ma60_slope_pct < 0 and ma20 < ma60)
        _twii_regime_cache["map"] = regime_map
        _twii_regime_cache["ts"] = time.time()
        logger.info(f"_fetch_twii_regime_series: 建好 {len(regime_map)} 個交易日的歷史大盤regime序列")
        return regime_map
    except Exception as e:
        logger.warning(f"_fetch_twii_regime_series: {e}")
        return {}


def _short_gate_pass(day_date: Optional[str], mtf: Dict, twii_regime_map: Dict[str, bool]) -> bool:
    """複製 signal_engine.generate_signal_tw() 放空邏輯的 Layer1（大盤regime，
    用上面的歷史逐日序列，不含 SHORT_MAX_SENTIMENT 單日情緒次要保護，理由見
    本區塊開頭說明）／Layer2（週線硬性偏空＋ADX方向確認 adx_bias）兩層硬性
    條件；Layer3（分數/ADX強度/量能門檻）在呼叫端沿用 SHORT_SIGNAL_THRESH。"""
    if not day_date or day_date not in twii_regime_map or not twii_regime_map[day_date]:
        return False
    if SHORT_REQUIRE_WEEKLY_BEARISH and "bearish" not in mtf.get("weekly_bias", "neutral"):
        return False
    if mtf.get("adx_bias", "neutral") != "bearish":
        return False
    return True


# ★ 新增：2026-09-29——item：涵蓋真實空頭期間。ChatGPT/Perplexity 對「新放空
# 分層閘門在近1年TW50樣本裡0筆交易」這個結果一致指出：無法區分「閘門在真正
# 空頭期間也一樣有效攔住爛訊號」還是「近1年（幾乎全程多頭regime）根本沒出現
# 過閘門會放行的空頭條件」，這個問題不解決，0筆交易的結論就撐不住嚴謹檢驗。
# production 的 fetch_ohlcv() daily 固定用 config.TIMEFRAMES["daily"]["period"]
# ="1y"（live 掃描本來就只需要近1年），回測沿用同一套 fetch_ohlcv()（見上方
# 多處說明：回測跟實盤要用同一份資料/邏輯，不能各吃一套），所以連帶把回測
# 樣本也綁死在近1年。這裡另開一條完全獨立的資料來源，直接呼叫 yfinance 抓
# 長期歷史（預設 period="max"，涵蓋2022年台股真實空頭），跟 production 的
# fetch_ohlcv()/state_store 持久化快取完全分開、互不寫入也互不讀取——不修改
# config.TIMEFRAMES、不動 live 掃描，純粹是這個驗證用途專屬的獨立抓取路徑，
# 用完即丟（只快取在這個模組內的記憶體字典，跟 _twii_regime_cache 等既有
# 作法一致）。
_long_hist_cache: Dict = {}
# 12/26 資料引擎階段 1：原本沒有上限（"max" 期間一檔約數千根，連續驗證很多檔會一直累積）。超過就丟最早放進來的；
# 被丟掉的下次再抓，結果不變。
_LONG_HIST_MAX = 60


def _long_hist_put(k, v):
    while len(_long_hist_cache) >= _LONG_HIST_MAX and k not in _long_hist_cache:
        try:
            _long_hist_cache.pop(next(iter(_long_hist_cache)), None)
        except (StopIteration, RuntimeError):      # 同時有別的執行緒在改：下次放入時再清
            break
    _long_hist_cache[k] = v


def _fetch_long_history_tw(ticker: str, tf_key: str, period: str = "max") -> Optional[Dict]:
    """回傳跟 data_fetcher.fetch_ohlcv() 同樣形狀（dates/opens/highs/lows/closes/
    volumes 平行陣列）的字典，但資料期間由呼叫端指定（預設 period="max"，
    盡量抓到該檔全部可得歷史），不受 config.TIMEFRAMES 的 1y/5y 上限限制。
    直接呼叫 yfinance＋複用 data_fetcher._yf_rows_to_bars() 做同一套K棒轉換
    （避免另外發明一套解析邏輯、跟 production 對同一份原始資料的解讀不一致），
    但不經過 state_store 持久化快取，只在本模組記憶體內快取（避免同一次
    驗證跑批時對同一檔重複發出 yfinance 請求）。"""
    cache_k = f"{ticker}|{tf_key}|{period}"
    try:
        return _long_hist_cache[cache_k]          # 一次查到就回，不分「先看有沒有、再取」兩步（中間可能被上限清掉）
    except KeyError:
        pass
    try:
        import yfinance as yf
        from data_fetcher import _yf_rows_to_bars
        interval = "1wk" if tf_key == "weekly" else "1d"
        h = yf.Ticker(ticker).history(period=period, interval=interval, auto_adjust=True)
        if h is None or h.empty:
            _long_hist_put(cache_k, None)
            return None
        bars = _yf_rows_to_bars(h, tf_key)
        if not bars:
            _long_hist_put(cache_k, None)
            return None
        result = {
            "closes":  [b["close"]  for b in bars],
            "opens":   [b["open"]   for b in bars],
            "highs":   [b["high"]   for b in bars],
            "lows":    [b["low"]    for b in bars],
            "volumes": [b["volume"] for b in bars],
            "dates":   [b["date"]   for b in bars],
        }
        _long_hist_put(cache_k, result)
        return result
    except Exception as e:
        logger.warning(f"_fetch_long_history_tw {ticker}/{tf_key}: {e}")
        _long_hist_put(cache_k, None)
        return None


def _truncate_ohlcv_to_date(data: Optional[Dict], date_end: Optional[str]) -> Optional[Dict]:
    """把 _fetch_long_history_tw() 抓回來的長期歷史，截到 date_end（含）為止——
    backtest_symbol_tw() 收盤前若持倉未平倉，會用陣列最後一筆價格強制平倉，
    若不截斷，驗證某個歷史區間（如2022年）時就會用區間結束之後的未來價格
    強制平倉，污染統計，所以驗證期間之外的資料必須先截掉，不能只靠
    date_start 過濾「進場」那一半。"""
    if not data or not date_end:
        return data
    dates = data.get("dates", [])
    idx = bisect.bisect_right(dates, date_end)
    if idx <= 0:
        return None
    return {k: v[:idx] for k, v in data.items()}


# ★ 修正：2026-08-30（第二輪）——跟 signal_engine.calc_position_size() 的修正配套：不再假設倉位
# 一定是「張」(1000股)的整數倍，改直接吃股數。calc_tw_pnl 的 shares 參數現在就是股數本身，
# 不用再乘 SHARES_PER_LOT。
# ★ 修正：2026-09-29（跨AI覆核發現，經 grep/Read 驗證屬實）——sell_tax 原本無條件對
# close 課證交稅，這在 direction="buy"（做多，賣出出場才是真正的賣出那一筆交易）
# 是對的；但 direction="sell"（做空）的真正賣出交易是 entry（放空進場那一筆），
# close 只是買回回補（買進），不該課證交稅。跟 signal_engine.calc_trade_cost() 的
# 正確作法（用「哪一筆才是真正的賣出交易」來課稅，不是無條件用 close）對齊。
# 目前 ENABLE_SHORT_SIGNALS=False，即時交易不受影響，但這個函式仍被回測/歷史
# 空單績效統計使用，稅基算錯會讓空單的回測 P&L 系統性偏低，影響「要不要重新
# 開放放空」這類決策所依據的數字。
def calc_tw_pnl(entry, close, direction, shares, days_held=0, code=None, open_date=None, exit_date=None, order_shares=None):
    # ★ 2026-10-09：納入滑價與放空借券費，貼近真實成交。買進成交略高、賣出略低（兩邊各 SLIPPAGE_RATE）；
    # 放空另依持有天數計入借券費。手續費／證交稅以「實際成交腳價」計算。
    # ★ 2026-11-27（週報 P1-2）：改由共用成本引擎 costs.trade_cost（MODE_SIZED＝每腳最低手續費、
    # 不取整，cost-sized-v1）計算；口徑與數值與原本手寫版完全相同（tests/test_cost_engine_1127.py 對照）。
    # ★ 2026-12-31 B5／B6：open_date／exit_date 只用來判斷證交稅率（債券 ETF 停徵期間為 0）；order_shares＝分批出場時
    # 進場委託的總股數（進場最低手續費只收一次）。都沒給時與原口徑相同。
    import costs
    return round(costs.trade_cost(entry, close, direction, shares, days_held, code, mode=costs.MODE_SIZED,
                                  open_date=open_date, exit_date=exit_date, order_shares=order_shares)["net"], 0)

def _pnl_for(code):
    """綁定股票代號的 calc_tw_pnl（證交稅率依代號：ETF 0.1%、股票 0.3%），供分批出場模擬注入。"""
    import functools
    fn = functools.partial(calc_tw_pnl, code=code)
    fn.order_aware = True          # 12/31：分批狀態機會另外傳入成交日與進場委託總股數
    return fn


def _tax_days(dates, bar_in, bar_out):
    """進、出場那兩根的日期（判斷證交稅率用）；沒有日期序列時為 None＝用一般稅率。"""
    g = lambda i: dates[i] if dates and 0 <= i < len(dates) else None
    return {"open_date": g(bar_in), "exit_date": g(bar_out)}


def _held_days(dates, bar_in, bar_now):
    """★ 2026-11-12（Q-P0-02）持有『日曆天』數，供放空借券費計算。原本各回測呼叫 calc_tw_pnl
    都沒傳 days_held（預設 0），放空的借券費恆為 0、淨損益被高估。有日期就用日期差；
    沒有日期序列時以交易日數 ×7/5 近似。"""
    try:
        return max(0, (datetime.strptime(str(dates[bar_now])[:10], "%Y-%m-%d")
                       - datetime.strptime(str(dates[bar_in])[:10], "%Y-%m-%d")).days)
    except Exception:
        try:
            return max(0, int(round((bar_now - bar_in) * 7 / 5)))
        except Exception:
            return 0


class _PitTargets(list):
    """帶有 point-in-time 標的池標記的清單：包一層 wrapper 再往下傳時（run_comparison 等把 targets
    轉交 run_full_backtest_tw），標記不會遺失。"""
    pit = None


def _tw50_targets(start=None, end=None):
    """★ 2026-11-12（Q-P0-04）回測預設標的池：臺灣 50 的『歷史』成分股。
    回傳期間內曾是成分股的全部代號（含後來被剔除者），並標記 pit="tw50"——各回測據此只在
    「訊號日當天確實是成分股」時才允許進場。原本用的是 stock_universe 裡一份寫死的 50 檔清單，
    與真實成分差了 18 檔，也不隨時間變動（倖存者偏差）。
    成分股歷史載入失敗時退回舊清單、不標記 pit（結果會誠實標 PIT_UNAVAILABLE）。"""
    try:
        import tw50_history as _h
        _end = end or datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d")
        _start = start or (datetime.now(timezone(timedelta(hours=8))) - timedelta(days=420)).strftime("%Y-%m-%d")
        out = _PitTargets(_h.tickers(_h.members_between(_start, _end)))
        if not out:
            raise ValueError("empty universe")
        out.pit = "tw50"
        return out
    except Exception as e:
        logger.warning(f"[BT] 臺灣 50 歷史成分股載入失敗，退回靜態清單（結果標 PIT_UNAVAILABLE）：{e}")
        from stock_universe import get_tw50_components
        return _PitTargets(get_tw50_components())


def _pit_ok(pit, ticker, day):
    """pit="tw50" 時：訊號日當天須為臺灣 50 正式成分股才可進場；無法確認（缺日期、早於資料起點）一律不進場。"""
    if pit != "tw50":
        return True
    try:
        import tw50_history as _h
        return bool(day) and _h.is_member(ticker, day) is True
    except Exception:
        return False


def _pit_label(pit):
    if pit == "tw50":
        import tw50_history as _h
        late = _h.overdue(datetime.now(timezone(timedelta(hours=8))))
        return (f"TW50_PIT（依實際生效日的歷史成分股；2019-12-31 起，名單整理到 {_h.VERIFIED_THROUGH}"
                f"{'，之後的季度異動還沒收錄' if late else ''}；資料為研究彙整、未經官方每日成分檔核驗）")
    return "PIT_UNAVAILABLE（自訂或靜態清單，未做歷史成分檢查）"


def _champion_gate(direction, score, mtf, short_research=False):
    """★ 2026-11-12：與正式訊號相同的方向層級規則（見 config 的 Champion 變更說明）——
    放空停發；做多須週線偏多、分數 ≥ LONG_SIGNAL_THRESH。回測必須套同一套，否則回測的就不是
    現行策略。short_research=True 供「放空關卡驗證」類研究工具使用（仍要能看放空的假想結果）。"""
    from config import ENABLE_SHORT_SIGNALS, LONG_SIGNAL_THRESH, LONG_REQUIRE_WEEKLY_BULLISH
    if direction == "sell":
        return bool(ENABLE_SHORT_SIGNALS or short_research)
    if direction == "buy":
        if score < LONG_SIGNAL_THRESH["min_score"]:
            return False
        if LONG_REQUIRE_WEEKLY_BULLISH and "bullish" not in str((mtf or {}).get("weekly_bias", "neutral")):
            return False
    return True


def _weekly_asof_slice(weekly, day):
    """回傳 day 當下「已經走完」的週線切片（當週可能還在進行，整根排除）；資料不足回 None。
    ★ 2026-12-20（外部審查 S12）：四條引擎一律傳『決策日』（成交日，第 i 根），不再有的傳決策日、有的傳訊號日。
    週線以週一標記；排除決策日所屬那一週後，剩下的週都在決策日之前結束，最後一根就是截至訊號日（前一交易日）
    收盤已走完的週——週五訊號、週一決策時，上週（週五收完）看得到；原本組合與 Walk-forward 傳訊號日，
    會把剛走完的上週也排除（少看一週）。"""
    try:
        wd = (weekly or {}).get("dates") or []
        if not wd or not day:
            return None
        wi = bisect.bisect_right(wd, day) - 1
        if wi < 20:
            return None
        return {k: weekly[k][:wi] for k in ("closes", "highs", "lows", "opens", "volumes")}
    except Exception:
        return None


def _bt_config_version():
    try:
        import strategy_version as _sv
        return _sv.config_hash()[:12]
    except Exception:
        return None


# ── 資料快照編號（2026-12-27）：同一份輸入價格一定得到同一個編號；隔月重跑結果不同時，查得出是資料變了還是程式變了。
#    只涵蓋日線與週線價量（還原價會因除權息整段改寫），不含加權指數、融資與基本資料。只記錄，不影響計算。
def _ohlcv_digest(daily, weekly=None) -> str:
    import hashlib
    h = hashlib.sha256()
    for name, d in (("d", daily), ("w", weekly)):
        h.update(name.encode())
        for k in ("dates", "opens", "highs", "lows", "closes", "volumes"):
            h.update(repr(list((d or {}).get(k) or [])).encode())
            h.update(b"|")
    return h.hexdigest()[:12]


def _snapshot_fields(items: Dict[str, str]) -> Dict:
    """items：{代號: 該檔編號} → 整體編號與逐檔編號（逐檔用來指出是哪幾檔變了）。沒有資料就不給編號。"""
    import hashlib
    items = {k: v for k, v in sorted(items.items()) if v}
    if not items:
        return {}
    sid = hashlib.sha256("\n".join(f"{k}:{v}" for k, v in items.items()).encode()).hexdigest()[:16]
    return {"data_snapshot_id": sid, "data_snapshot_items": items}


def _asof_size(closes, volumes, i, fallback="中型股", detail=False):
    """★ 2026-11-13（外部審查 P0：歷史屬性洩漏）回測第 i 根進場時，股票的規模分類與均量一律以「訊號日
    （第 i−1 根）當時」的收盤與近 20 日均量（張）計算，公式與掃描池相同（stock_universe._classify_size）。
    原本各回測都拿 get_stock_info() 的『現在』分類套在整段歷史上——現在是大型股的公司，三年前可能還是
    小型股，停損倍數、停利盈虧比與流動性上限都會用錯。資料不足 20 根時回 (fallback, None)。
    產業分類沒有歷史資料來源，仍用現值（已於回測輸出的 limitations 揭露）。
    ★ 2026-12-20（外部審查 U04）：detail=True 時多回傳來源（asof／fallback_history／fallback_volume／fallback_error），
    組合回測據此統計實際採用訊號日值與退回現值的次數，報表文字由統計產生。"""
    def _r(size, vol, src):
        return (size, vol, src) if detail else (size, vol)
    try:
        if i < 20:
            return _r(fallback, None, "fallback_history")
        px = closes[i - 1]
        vols = [v for v in volumes[i - 20:i] if v is not None]
        if not px or px <= 0 or len(vols) < 10:
            return _r(fallback, None, "fallback_volume")
        vol = sum(vols) / len(vols)
        if fallback == "ETF":                  # 與掃描池相同：ETF 一律用 ETF 參數，不依價量分大中小型
            return _r("ETF", vol, "asof")
        from stock_universe import _classify_size
        return _r(_classify_size(px, vol), vol, "asof")
    except Exception:
        return _r(fallback, None, "fallback_error")


def _bt_fit_shares(shares, direction, fill, sl, cash_left, risk_left):
    """與正式發訊相同的資金閘門（signal_engine.fit_to_cash）：把股數壓到剩餘現金與剩餘風險額度以內，
    放空須整張；放不下回 0。原本回測是『超過就整筆不做』，正式流程則是『縮小到放得下』，兩邊持倉不同。"""
    import math
    from signal_engine import short_whole_lots
    rps = abs(fill - sl)
    if fill <= 0 or rps <= 0:
        return 0
    lim = min(math.floor(max(0.0, cash_left) / fill), math.floor(max(0.0, risk_left) / rps))
    new = min(int(shares), lim)
    if direction == "sell":
        new = short_whole_lots(new)
    return max(0, new)


def _bt_group_key(sector, ticker=""):
    """相關性群組鍵——與 scanner._correlation_group_key 相同的規則（由測試鎖定兩者一致）：
    屬於 CORRELATION_GROUPS 某一組者共用該組；產業不明（空字串／「其他」）者每檔自成一組，
    不因「不知道」而互相擠占名額。"""
    from config import CORRELATION_GROUPS
    for grp in CORRELATION_GROUPS:
        if sector in grp:
            return "|".join(grp)
    if not sector or sector == "其他":
        return f"__unknown_sector__:{ticker}" if ticker else "其他"
    return sector


def _bt_apply_group_limits(cands, open_positions, sector_of):
    """★ 2026-11-12（Q-P1-08）把正式掃描的兩道分散規則套進組合回測（原本回測沒有，會高估可同時持有的
    同族群檔數）：(1) 同一天同產業只留分數最高的一檔；(2) 同一相關性群組（含既有持倉）最多
    MAX_PER_CORRELATION_GROUP 檔。cands 須已依分數由高到低排序、每筆第 2 欄為代碼。
    回傳 (保留的候選, 同產業去重排除數, 群組上限排除數)。"""
    from config import MAX_PER_CORRELATION_GROUP
    best, deduped, n_sector = set(), [], 0
    for c in cands:
        sec = sector_of(c[1])
        key = sec if sec and sec != "其他" else f"__unknown_sector__:{c[1]}"
        if key in best:
            n_sector += 1
            continue
        best.add(key)
        deduped.append(c)
    counts = {}
    for t in open_positions:
        k = _bt_group_key(sector_of(t), t)
        counts[k] = counts.get(k, 0) + 1
    kept, n_group = [], 0
    for c in deduped:
        k = _bt_group_key(sector_of(c[1]), c[1])
        if counts.get(k, 0) >= MAX_PER_CORRELATION_GROUP:
            n_group += 1
            continue
        counts[k] = counts.get(k, 0) + 1
        kept.append(c)
    return kept, n_sector, n_group


def _bt_entry_prices(closes, opens, i):
    """★ 2026-11-12 回測進場時序（與正式流程一致）：第 i 根的訊號只用 [:i]（到前一根為止）的資料，
    計畫價位（進場參考／停損／停利／部位大小）以『訊號日收盤』closes[i-1] 定錨，於第 i 根『開盤』
    成交。原本各回測以 closes[i]（隔日收盤）同時當計畫價與成交價——不是未來函數，但比正式流程
    晚一個交易時段，且進場當日的盤中行情完全不被檢查。回傳 (plan_price, fill_price) 或 (None, None)。"""
    try:
        plan = closes[i - 1] if i >= 1 else None
        fill = opens[i] if i < len(opens) else None
    except Exception:
        return None, None
    if not plan or plan <= 0 or not fill or fill <= 0:
        return None, None
    return plan, fill


def _bt_fill_valid(direction, fill, sl, tp1, bar=None, prev_close=None):
    """開盤價已穿越停損（風險無定義）或已越過 TP1（沒有報酬空間）＝計畫失效，不進場。
    給了 bar／prev_close 時另擋「進場當根一價鎖死」（做多鎖漲停買不到／放空鎖跌停空不到，Q-P0-07）。
    ★ 2026-12-20（外部審查 S02）：改由 execution.entry_fill_check 判斷（四條回測引擎共用；判定結果與原本相同，
    正式結算 scanner._resolve_pending_signals 也呼叫本函式，行為不變）。"""
    return _bt_entry_check(direction, fill, sl, tp1, bar, prev_close)[0]


def _bt_entry_check(direction, fill, sl, tp1, bar=None, prev_close=None):
    """回傳 (可否成交, 拒絕原因)，見 execution.entry_fill_check。"""
    try:
        import execution
        return execution.entry_fill_check(direction, fill, sl, tp1, bar, prev_close)
    except Exception:
        return False, "invalid_price"


def _bt_bar(dates, opens, highs, lows, closes, i):
    return {"bar_date": dates[i] if i < len(dates) else "", "open": opens[i] if i < len(opens) else None,
            "high": highs[i], "low": lows[i], "close": closes[i]}


def _bt_bar_ok(dates, opens, highs, lows, closes, i):
    """第 i 根是否為有效 K 棒（最高、最低、收盤皆為有限正數）；無效＝當日無資料（S03／S07）。"""
    import execution
    try:
        return execution.bar_ok(_bt_bar(dates, opens, highs, lows, closes, i))
    except Exception:
        return False


def _bt_timing(dates, sig_bar, fill_bar):
    """★ 2026-12-20（外部審查 S05）分開保存訊號日、成交日、借券起算日與到期起算日。
    借券費自實際成交日起算（站主待定，先採此保守預設）；到期仍自訊號日起算（原規則不變）。"""
    def _d(k):
        try:
            return str(dates[k])[:10] if k is not None and 0 <= k < len(dates) else None
        except Exception:
            return None
    return {"signal_at": _d(sig_bar), "filled_at": _d(fill_bar), "borrow_start": _d(fill_bar), "expiry_anchor": _d(sig_bar)}


def _bt_exit_locked(direction, dates, opens, highs, lows, closes, i):
    """出場當根一價鎖死在不利方向（多單鎖跌停／空單鎖漲停）＝賣不掉／補不回，出場順延。"""
    import execution
    return i >= 1 and execution.exit_blocked_by_limit(direction, _bt_bar(dates, opens, highs, lows, closes, i), closes[i - 1])


def _bt_expire_days():
    """與正式訊號相同的到期窗（日曆天）。原本只有組合回測套用，單檔回測會一直抱到停利或停損，
    等於『無限持有到最終 TP』而高估勝率。"""
    return CB.get("signal_expire_days", 15)


def simulate_staged_exit(bars, entry, sl, tp1, tp2, tp3, direction, shares, gen_date, expire_days=None,
                         prev_close=None, code=None):
    """★ 2026-11-08 Phase 1：分批出場判定統一由 execution.simulate_staged_exit 執行，與
    （未來的）其他回測路徑共用同一實作，避免漂移。成本仍走本模組的 calc_tw_pnl（以 pnl_fn
    依賴注入傳入）。保守規則與原本一致：TP1/TP2/TP3 各出 1/3、TP1→保本、
    TP2→移至 TP1、同 K 先停損、跳空以開盤成交、末段逾期以收盤結算。回傳結構與原本相同。
    2027-01-02（站主核准 OWNER-0102-BORROW）：借券費從 bars 第一根（進場成交日）起算，和回測相同；原本從訊號日起算，
    放空的成本會多算中間那幾天。到期仍從訊號日起算。"""
    import execution
    return execution.simulate_staged_exit(bars, entry, sl, tp1, tp2, tp3, direction, shares,
                                          gen_date, pnl_fn=_pnl_for(code), expire_days=expire_days,
                                          prev_close=prev_close, borrow_start=bars[0]["bar_date"] if bars else None)


def backtest_symbol_tw(ticker, initial_balance=None, min_score=None, use_macro_overlay=False, use_fundamentals_filter=False, disabled_factors=None, use_short_gates=True,
                        daily_override=None, weekly_override=None, date_start=None, pit_universe=None,
                        short_research=False) -> Dict:
    """
    ★ 新增：2026-09-29——daily_override/weekly_override/date_start 三個參數，
    給「涵蓋真實空頭期間」驗證用（見 _fetch_long_history_tw()）：daily_override／
    weekly_override 給定時，直接使用該資料而不呼叫 fetch_ohlcv()（用長期歷史
    取代 production 綁死的 1y/5y 視窗，資料格式必須跟 fetch_ohlcv() 回傳一致）；
    date_start 給定時，只是把「新開倉」限制在 date_start（含）之後——不影響
    已持倉部位的停損停利判斷、也不影響 date_start 之前資料仍被拿來算指標
    （這正是保留這段資料的目的：LOOKBACK=130 根日K的暖身期要在 date_start
    之前就先跑完，不能讓 date_start 當天才開始只有0根歷史可看）。三個參數
    都不給時，行為與修改前完全一致（None 時 daily_override/weekly_override
    直接 or 掉、date_start 判斷式直接短路為 False）。
    ★ 修正：改為直接呼叫 signal_engine 的 check_multi_timeframe_tw() / calc_stop_loss_tw() /
    calc_take_profits_tw() / calc_position_size()，跟 scanner.py 每天盤後真正在跑的邏輯用同一套，
    不再是 scoring_engine.calc_composite_score() 那套只有回測在用、實盤從未呼叫過的獨立評分法。
    ★ 修正：2026-09-19——原本這裡逐根K棒重建的 tf_data 只有 "daily"，沒有同步重建歷史上每一根
    K棒當下的週線資料，所以回測出來的是策略的「日線骨架」表現，週線確認趨勢那段加分/降分（尤其是
    「週線偏空/偏多、逆勢扣分」那段，見 signal_engine.check_multi_timeframe_tw）在回測裡完全不會
    生效，但實盤每天真的有套用。稽核 2026-09-19 的TW50回測結果時發現這是解讀「做空為什麼只有14.8%
    勝率」的一個重要混淆因子：79%的做空交易是真的觸發停損（不是樣本尾端強制平倉的假象），代表
    很多做空進場點本身就是在對抗當下更大格局的多頭趨勢——而這正是「週線確認」設計出來要擋掉的
    情況，但回測沒有真的套用這一層過濾，所以回測結果可能比「週線確認有生效」的真實情況更悲觀。
    這裡改成額外抓一次真正的週線歷史（fetch_ohlcv weekly，跟實盤 TIMEFRAMES 設定一樣抓5年），
    用日期對齊：每根日K往回看，只納入「週線起始日 <= 這根日K日期」的週線資料，模擬「當下那一天，
    系統看得到的週線資料範圍」，讓回測跟實盤用的是同一套多時框判斷，不再是只有日線的簡化版。
    小時線因為 yfinance 只提供約90天的小時資料、回測用的1年日線窗口大半時間根本抓不到對應的
    小時歷史，這裡先不處理，維持原本「回測不含小時共振」的已知限制。
    """
    from data_fetcher   import fetch_ohlcv
    from signal_engine  import check_multi_timeframe_tw, calc_stop_loss_tw, calc_take_profits_tw, calc_position_size
    from state_store    import store
    min_score = min_score if min_score is not None else THRESH["min_score"]
    balance=initial_balance or ACCOUNT_BALANCE_TWD
    LOOKBACK=130
    data=daily_override if daily_override is not None else fetch_ohlcv(ticker,"daily")
    # ★ 2026-12-20（外部審查 S08）：迴圈從第 LOOKBACK 根開始，少於 LOOKBACK+1 根就沒有任何決策日。原本只要求 60 根，
    #   60～130 根會回傳「0 筆、0%、權益只有一點」且沒有 error，批次把它當成零報酬算進平均。現在明確標「資料不足」。
    _n0=len((data or {}).get("closes") or [])
    if not data or _n0<LOOKBACK+1:
        return {"error":f"{ticker} 歷史數據不足（需 {LOOKBACK+1} 根日線才有第一個決策日，實際 {_n0} 根）",
                "status":"insufficient","reason":f"暖身期需 {LOOKBACK} 根，之後沒有可決策的交易日",
                "ticker":ticker,"n_bars":_n0,"required_bars":LOOKBACK+1,"result_schema":RESULT_SCHEMA}
    closes=data["closes"]; highs=data["highs"]; lows=data["lows"]; opens=data["opens"]; volumes=data["volumes"]
    dates=data.get("dates",[])
    weekly_raw=weekly_override if weekly_override is not None else fetch_ohlcv(ticker,"weekly")
    _snap=_ohlcv_digest(data,weekly_raw)
    w_dates  =weekly_raw.get("dates",[])   if weekly_raw else []
    w_closes =weekly_raw.get("closes",[])  if weekly_raw else []
    w_highs  =weekly_raw.get("highs",[])   if weekly_raw else []
    w_lows   =weekly_raw.get("lows",[])    if weekly_raw else []
    w_opens  =weekly_raw.get("opens",[])   if weekly_raw else []
    w_volumes=weekly_raw.get("volumes",[]) if weekly_raw else []
    def _weekly_asof(day_date):
        """回傳「這根日K當下」看得到的週線切片。
        ★ 修正：2026-09-29——稽核發現look-ahead bias（ChatGPT/Perplexity第二輪
        交叉檢查揪出的P0問題）：原本用「週線起始日<=day_date」取到的最後一根
        週線K棒，很可能是day_date當天所屬、還沒走完的「本週」——yfinance的
        週線K棒是用週一(起始日)標記，但這根K棒的OHLC是整週（一路到週五）的
        資料。如果day_date是週二～週五，代表這一週還沒收完，原本的判斷卻已經
        把「整週（含當天之後、還沒發生的幾天）」的高低收都當成「day_date當下
        已知」餵給模型，是真實存在的look-ahead bias，不是「理論上可能」而已。
        修正邏輯：w_dates[j+1]<=day_date時，週j才算「已經走完、當下真的看得到」
        （下一週都已經開始，代表這一週的交易日全部結束了）。等價寫法是
        bisect_right(w_dates, day_date)再往前收縮一格，把「day_date當天所屬、
        可能還在進行中」的那一根週線K棒整根排除，只用「已經完整結束」的週線
        歷史，不再假設「起始日<=day_date」就等於「這週已經走完」。
        ★ 2026-12-20（S12）：與組合、Walk-forward、分批共用 _weekly_asof_slice（一律傳決策日）。"""
        return _weekly_asof_slice(weekly_raw, day_date)
    try:
        from stock_universe import get_stock_info
        info=get_stock_info(ticker); size_cat=info.get("size_cat","中型股") if info else "中型股"
    except Exception:
        info=None; size_cat="中型股"
    fund_sector=(info or {}).get("sector")   # STRAT-1203-FINGROWTH：金融保險業不套月營收門檻
    n=len(closes); trades=[]; equity=[balance]; open_trade=None
    twii_chg_map=_fetch_twii_change_map() if use_macro_overlay else {}
    margin_chg_map=_fetch_margin_chg_map() if use_macro_overlay else {}
    twii_regime_map=_fetch_twii_regime_series() if use_short_gates else {}
    # ★ 2026-12-20（外部審查 S01／S12）：總經加減分、放空大盤 regime 一律取決策日之前、不早於訊號日的已收盤資料
    _mkeys={"twii":sorted(twii_chg_map or {}),"margin":sorted(margin_chg_map or {})}; _mstats={}
    _regime_keys=sorted(twii_regime_map or {})
    entry_rej={}; n_decision_days=0; last_px=None; last_px_i=None; _fstats={}
    fund_code=ticker.split(".")[0] if use_fundamentals_filter else None
    if use_fundamentals_filter:
        from fundamentals import check_fundamental_hard_filter_asof
    logger.info(f"[BT] {ticker} 開始回測，共 {n} 根日線，size_cat={size_cat}，"
                f"use_macro_overlay={use_macro_overlay}，use_fundamentals_filter={use_fundamentals_filter}，"
                f"use_short_gates={use_short_gates}")
    # ★ 修正：2026-08-30——投資人報告核對數字時發現 Sharpe/最大回撤嚴重失真的根因：equity_curve
    #   原本只在「每次平倉當下」才記一筆，不是每根K棒都記。calc_performance_metrics() 卻把這條
    #   equity_curve 相鄰兩點的報酬率當「逐日報酬」處理、年化時乘上 sqrt(252)——但兩個平倉點之間
    #   往往隔了好幾天甚至好幾週，實際上是「逐筆交易報酬」被誤當成「逐日報酬」年化，交易筆數越少
    #   （min_score≥65 門檻本來就選得嚴）灌水越誇張，這是 Sharpe 動輒破百的直接原因；同時最大回撤
    #   也因此只看得到「已實現」損益的高低點，完全看不到持倉中途尚未停損/停利、帳面上一度虧很多的
    #   情況。改成不管有沒有平倉，「每一根K棒」都用當下收盤價把未平倉部位的浮動損益 mark-to-market
    #   計入 equity，讓 equity_curve 變成真正的逐日序列，calc_performance_metrics() 不用改，
    #   sqrt(252) 年化、回撤計算就都會是對的。
    EXPIRE_DAYS=_bt_expire_days()
    def _exit_check(i):
        """單次出場判定（停損優先；TP2 優先於 TP1）＋到期窗。回傳是否已出場。進場當日也會呼叫。"""
        nonlocal open_trade, balance
        d=open_trade["direction"]; sl=open_trade["sl"]; tp1=open_trade["tp1"]; tp2=open_trade["tp2"]
        if not _bt_bar_ok(dates,opens,highs,lows,closes,i): return False   # 無效（NaN／缺值）K 棒＝當日無資料（S07）
        if _bt_exit_locked(d,dates,opens,highs,lows,closes,i): return False
        hit_sl=(d=="buy" and lows[i]<=sl) or (d=="sell" and highs[i]>=sl)
        hit_tp2=(d=="buy" and highs[i]>=tp2) or (d=="sell" and lows[i]<=tp2)
        hit_tp1=(d=="buy" and highs[i]>=tp1) or (d=="sell" and lows[i]<=tp1)
        if hit_sl:
            res,cp="sl",sl
            op=opens[i] if i<len(opens) else None
            if op and ((d=="buy" and op<sl) or (d=="sell" and op>sl)): cp=op   # 跳空穿越停損：以開盤價成交
        elif hit_tp2: res,cp="tp2",tp2
        elif hit_tp1: res,cp="tp1",tp1
        elif _held_days(dates,open_trade["sig_bar"],i)>=EXPIRE_DAYS: res,cp="expired",closes[i]
        else: return False
        shares=open_trade.get("shares",1)
        # ★ 2026-12-20（S05）：借券費自實際成交日（第 bar 根）起算；原本出場用訊號日、浮動損益用成交日，兩者不一致
        pnl=calc_tw_pnl(open_trade["fill_price"],cp,d,shares,days_held=_held_days(dates,open_trade["bar"],i),code=ticker,**_tax_days(dates,open_trade["bar"],i))
        entry_balance=balance
        balance+=pnl
        trades.append({"ticker":ticker,"direction":d,"entry":open_trade["fill_price"],"close":cp,
                        "sl":sl,"tp1":tp1,"result":res,"pnl_twd":pnl,"shares":shares,
                        "pnl_pct":round(pnl/entry_balance*100,2),"score":open_trade.get("score",0),
                        "bar_in":open_trade["bar"],"bar_out":i,"hold_days":i-open_trade["bar"],
                        "exit_date":dates[i] if i<len(dates) else None,
                        "return_pre_exit_pct":_ret_pct(pnl,entry_balance),
                        "return_on_notional_pct":_ret_pct(pnl,open_trade["fill_price"]*shares),
                        **_bt_timing(dates,open_trade["sig_bar"],open_trade["bar"])})
        open_trade=None
        return True
    for i in range(LOOKBACK,n):
        wd={"closes":closes[:i],"highs":highs[:i],"lows":lows[:i],"opens":opens[:i],"volumes":volumes[:i]}
        day_date=dates[i] if i<len(dates) else None
        sig_date=dates[i-1] if 0<=i-1<len(dates) else None
        price=closes[i]
        if _fin(price) and price>0:
            last_px,last_px_i=price,i          # 最後有效收盤（缺價／NaN 時沿用，S03／S07）
        plan_px,fill_px=_bt_entry_prices(closes,opens,i)
        if not (date_start and day_date and day_date<date_start):
            n_decision_days+=1
        just_exited=_exit_check(i) if open_trade else False
        if (open_trade is None and not just_exited and plan_px is not None
                and _pit_ok(pit_universe,ticker,dates[i-1] if i-1<len(dates) else None)
                and not (date_start and day_date and day_date<date_start)):
            tf_data_bt={"daily":wd}
            w_slice=_weekly_asof(day_date)
            if w_slice: tf_data_bt["weekly"]=w_slice
            mtf=check_multi_timeframe_tw(tf_data_bt, disabled_factors=disabled_factors)
            direction=mtf.get("direction","none")
            fund_blocked=False
            if direction!="none" and use_fundamentals_filter and sig_date:
                # ★ 2026-12-20（S12）：原本以成交日查詢；決策在訊號日收盤後，成交日才到期的那一期月營收不可用
                fund_chk=check_fundamental_hard_filter_asof(fund_code, sig_date, sector=fund_sector)
                _fund_asof_count(_fstats, fund_chk, day_date)
                fund_blocked=fund_chk.get("blocked", False)
            # ★ 新增：2026-09-28——item 3：放空這條路徑套用跟實盤 generate_signal_tw()
            # 一致的 Layer1(大盤regime)/Layer2(週線硬性偏空+ADX方向確認) 硬性閘門，
            # 見上方 _short_gate_pass() 說明。use_short_gates=False 時完全不套用，
            # 保留成「舊邏輯」基準，讓 run_short_gate_validation_tw() 可以做前後比較。
            short_gate_blocked=False
            if direction=="sell" and use_short_gates:
                # ★ 2026-12-20（S12）：大盤 regime 原本用決策日（含當日收盤）的狀態；改用訊號日已收盤的狀態
                _rk=_asof_prior(twii_regime_map,_regime_keys,day_date,sig_date)[1]
                short_gate_blocked=not _short_gate_pass(_rk, mtf, twii_regime_map)
            if direction!="none" and not fund_blocked and not short_gate_blocked:
                score=mtf.get("score",0)
                if use_macro_overlay:
                    # ★ 2026-12-20（S01）：原本以 dates[i]（成交日）取當日收盤漲跌與融資變化＝早上的決策用了當天收盤
                    macro_adj=_macro_score_adj_asof(day_date, sig_date, twii_chg_map, margin_chg_map, _mkeys, _mstats)
                    if macro_adj:
                        score=max(0,score+macro_adj)
                if not _champion_gate(direction, score, mtf, short_research):
                    score=-1                      # 不符現行 Champion 的方向層級規則：不進場
                # 放空且 Layer1/2 閘門已上線時，Layer3 訊號強度門檻比照實盤改用
                # SHORT_SIGNAL_THRESH（分數75/ADX25/量比1.5，都比做多門檻更嚴）。
                use_short_thresh = (direction=="sell" and use_short_gates)
                min_score_eff = SHORT_SIGNAL_THRESH["min_score"] if use_short_thresh else min_score
                min_adx_eff = SHORT_SIGNAL_THRESH["min_adx"] if use_short_thresh else THRESH["min_adx"]
                min_vol_eff = SHORT_SIGNAL_THRESH["min_vol_ratio"] if use_short_thresh else THRESH["min_vol_ratio"]
                if score>=min_score_eff:
                    adx_val=mtf.get("adx_value",0)
                    if adx_val>=min_adx_eff:
                        vol_ratio=mtf.get("vol_ratio",1.0)
                        if not(vol_ratio<min_vol_eff and score<75):
                            daily_ind=mtf.get("entry_indicators",{})
                            atr=daily_ind.get("atr",{}).get("value",0) or plan_px*0.02
                            if atr:
                                low_5d=min(lows[max(0,i-5):i]) if i>=5 else None
                                high_5d=max(highs[max(0,i-5):i]) if i>=5 else None
                                _sz,_vl=_asof_size(closes,volumes,i,size_cat)     # 訊號日當時的規模與均量（不用現值）
                                sl=calc_stop_loss_tw(direction,plan_px,atr,daily_ind,_sz,low_5d,high_5d)
                                tp_info=calc_take_profits_tw(direction,plan_px,sl,_sz)
                                # ★ 修正：2026-09-26——稽核發現回測跟實盤在進場過濾條件上有落差：
                                # signal_engine.generate_signal_tw() 有「停損距離>12%就跳過（追高/
                                # 已離結構性支撐太遠）」的過濾（見該檔案該函式），回測這裡完全沒有
                                # 套用，導致回測會納入實盤根本不會進場的訊號，讓回測結果失真。這裡
                                # 補上同一條件，跟實盤邏輯一致。同時 calc_position_size() 補上
                                # avg_volume_lots，跟實盤一樣用該股均量做流動性上限，不然回測部位
                                # 大小可能比實盤實際可成交的量還大。
                                sl_dist_pct=abs(plan_px-sl)/plan_px*100 if plan_px else 0
                                if tp_info["rr1"]>=THRESH["min_rr"] and sl_dist_pct<=12:
                                    pos=calc_position_size(plan_px,sl,balance=balance,size_cat=_sz,avg_volume_lots=_vl,code=ticker)
                                    _okf,_why=_bt_entry_check(direction,fill_px,sl,tp_info["tp1"],_bt_bar(dates,opens,highs,lows,closes,i),plan_px)
                                    if pos["shares"]>0 and not _okf:
                                        entry_rej[_why]=entry_rej.get(_why,0)+1
                                    if pos["shares"]>0 and _okf:
                                        open_trade={"direction":direction,"fill_price":fill_px,"sl":sl,"tp1":tp_info["tp1"],"tp2":tp_info["tp2"],
                                                    "score":score,"shares":pos["shares"],"bar":i,"sig_bar":i-1}
                                        _exit_check(i)          # 進場當日即納入出場判定
        if open_trade:
            # ★ 2026-12-20（S03／S07）：以最後有效收盤估值（NaN K 棒不再讓權益變 NaN）
            _mk=last_px if last_px is not None else open_trade["fill_price"]
            unreal_pnl=calc_tw_pnl(open_trade["fill_price"],_mk,open_trade["direction"],open_trade.get("shares",1),days_held=_held_days(dates,open_trade["bar"],i),code=ticker,**_tax_days(dates,open_trade["bar"],i))
            equity.append(balance+unreal_pnl)
        else:
            equity.append(balance)
    if open_trade:
        # ★ 修正：這裡不再額外 append 一筆 equity——上面逐K棒 mark-to-market 迴圈跑到最後一根
        # （i=n-1）時，未平倉部位已經用同一個估值價算過浮動損益、append 進 equity_curve 了，
        # 這裡只是把它入帳成 balance/trades 紀錄，數值一致，不需要重複記錄。
        # ★ 2026-12-20（S03／S10，期末估值政策站主待定、先採保守預設）：資料結束仍持有的部位是『期末估值』，
        #   不是已成交——以最後有效收盤估算清算並計入帳面（曲線末值＝期末帳面），標 terminal_valued／estimated，
        #   不算進 n_filled_trades 與淨勝率分母。最後一根一價鎖死（賣不掉／補不回）標 estimated="locked"。
        #   借券費與浮動損益同樣自實際成交日起算（S05；原本這裡用訊號日，與曲線末值差幾天的借券費）。
        d=open_trade["direction"]; shares=open_trade.get("shares",1)
        cp=last_px if last_px is not None else open_trade["fill_price"]
        pnl=calc_tw_pnl(open_trade["fill_price"],cp,d,shares,days_held=_held_days(dates,open_trade["bar"],n-1),code=ticker,**_tax_days(dates,open_trade["bar"],n-1))
        pre_bal=balance
        balance+=pnl
        _locked_end=_bt_bar_ok(dates,opens,highs,lows,closes,n-1) and _bt_exit_locked(d,dates,opens,highs,lows,closes,n-1)
        _miss=(n-1-last_px_i) if last_px_i is not None else None
        trades.append({"ticker":ticker,"direction":d,"entry":open_trade["fill_price"],"close":cp,
                        "result":"forced_close","pnl_twd":pnl,"shares":shares,"pnl_pct":_ret_pct(pnl,pre_bal),   # 分母＝出場前資金，和其他出場一致（站主 12/30 核准）
                        "score":open_trade["score"],"bar_in":open_trade["bar"],"bar_out":n-1,"hold_days":n-1-open_trade["bar"],
                        "terminal_valued":True,"estimated":"locked" if _locked_end else "data_end",
                        "valuation_price":cp,"valuation_date":dates[n-1] if n-1<len(dates) else None,
                        "last_price_date":dates[last_px_i] if last_px_i is not None and last_px_i<len(dates) else None,
                        "missing_days":_miss,
                        "valuation_status":"unevaluable" if (_miss is None or _miss>MAX_STALE_TRADING_DAYS) else "estimated",
                        "return_pre_exit_pct":_ret_pct(pnl,pre_bal),
                        "return_on_notional_pct":_ret_pct(pnl,open_trade["fill_price"]*shares),
                        **_bt_timing(dates,open_trade["sig_bar"],open_trade["bar"])})
    # ★ F-09②：權益曲線第一點＝第一個可交易 K 棒（第 LOOKBACK 根）之前的起始資金，之後每根一點；
    # 基準日＝第 LOOKBACK 根日期的前一個市場交易日（見 _with_base_day）
    _eq_dates=_with_base_day(dates[LOOKBACK:n]) if len(dates or [])>=n>LOOKBACK else None
    metrics=calc_performance_metrics(equity,trades,dates=_eq_dates)
    # ★ 2026-11-12：到期出場（expired）依淨損益歸類勝負——原本只認 tp1/tp2 為勝、sl 為負，
    # 加入到期窗後若不歸類，到期單會從勝率分母消失。forced_close（資料結束強平）維持不計入。
    def _is_win(t): return t["result"] in ("tp1","tp2") or (t["result"]=="expired" and t["pnl_twd"]>0)
    def _is_loss(t): return t["result"]=="sl" or (t["result"]=="expired" and t["pnl_twd"]<=0)
    wins=[t for t in trades if _is_win(t)]
    losses=[t for t in trades if _is_loss(t)]
    init_bal=initial_balance or ACCOUNT_BALANCE_TWD
    # ★ 新增：2026-09-19——使用者反映策略不只做多、放空也是策略的一部分，要求
    # 詳細檢測放空這邊是否可行。原本這裡只回傳「不分方向」混在一起的勝率/損益，
    # 沒辦法回答「做多跟做空分開看，表現是不是有系統性差異」這個問題。這裡在
    # truncate成trades[-30:]之前，先用完整的trades（不是截斷後的30筆）分別
    # 算一份buy/sell各自的勝率、筆數、損益，讓run_full_backtest_tw()可以在
    # 多檔加總時，把兩個方向的統計分開呈現，而不是混在一起看不出方向性的差異。
    def _dir_stats(direction):
        d_trades=[t for t in trades if t["direction"]==direction]
        d_wins=[t for t in d_trades if _is_win(t)]
        d_losses=[t for t in d_trades if _is_loss(t)]
        return {"n_trades":len(d_trades),"n_wins":len(d_wins),"n_losses":len(d_losses),
                "win_rate":round(len(d_wins)/max(len(d_wins)+len(d_losses),1)*100,1),
                "total_pnl_twd":round(sum(t["pnl_twd"] for t in d_trades),0),
                "avg_pnl_twd":round(sum(t["pnl_twd"] for t in d_trades)/max(len(d_trades),1),0),
                **_net_outcome_stats(d_trades)}
    by_direction={"buy":_dir_stats("buy"),"sell":_dir_stats("sell")}
    _status="ok" if trades else ("no_signal" if n_decision_days>0 else "insufficient")
    return {"ticker":ticker,"n_bars":n,"n_trades":len(trades),"n_wins":len(wins),"n_losses":len(losses),
            "status":_status,"n_decision_days":n_decision_days,"data_digest":_snap,"cut_off":(str(dates[-1])[:10] if dates else None),
            **_net_outcome_stats(trades),**_target_hit_stats(trades,_hit_by_result),
            "win_rate_basis":"舊口徑：停利標籤（tp1／tp2）或到期淨損益>0 算勝；期末估值不計。扣費淨勝見 net_win_rate",
            "metrics_version":METRICS_VERSION,"result_schema":RESULT_SCHEMA,
            "metrics_invalid_reason":None if metrics.get("valid") else metrics.get("reason"),
            "entry_rejections":entry_rej,"macro_asof":_macro_asof_report(_mstats,use_macro_overlay),
            "fundamentals_asof_note":FUNDAMENTALS_ASOF_NOTE if use_fundamentals_filter else None,
            "fundamentals_asof":_fund_asof_report(_fstats,use_fundamentals_filter),
            "win_rate":round(len(wins)/max(len(wins)+len(losses),1)*100,1),
            "total_pnl_twd":round(sum(t["pnl_twd"] for t in trades),0),
            "initial_balance":init_bal,"final_balance":round(balance,0),
            "return_pct":round((balance-init_bal)/init_bal*100,2),
            "avg_hold_days":round(sum(t.get("hold_days",0) for t in trades)/max(len(trades),1),1),
            "sharpe":metrics.get("sharpe",0),"max_drawdown":metrics.get("max_drawdown",0),
            "calmar":metrics.get("calmar",0),"annual_return":metrics.get("annual_return",0),
            "max_consec_loss":metrics.get("max_consec_loss",0),
            "by_direction":by_direction,
            "equity_curve":equity,"equity_dates":_eq_dates,"trades":trades[-30:],"min_score_used":min_score,
            **bt_compare.extras([(_eq_dates,equity)],trades),          # 12/31 B7：同期 0050 與績效區間，只加欄位
            "grade":metrics.get("sharpe_grade","—"),"dd_grade":metrics.get("dd_grade","—"),
            "metrics_valid":bool(metrics.get("valid")),"undefined_metrics":_undefined_metrics(metrics),"metrics_basis":metrics.get("basis"),
            "use_macro_overlay":use_macro_overlay,"use_fundamentals_filter":use_fundamentals_filter,
            "use_short_gates":use_short_gates,
            "entry_model":"訊號日收盤定錨計畫價位、隔日開盤成交","expire_days":EXPIRE_DAYS,
            "exit_model":"single（停損／TP2／TP1 擇一全出；非正式的分批出場，分批版見 backtest_symbol_tw_partial）",
            "universe_pit":_pit_label(pit_universe),
            "completed_at":datetime.now(timezone.utc).isoformat()}

def _undefined_metrics_of(result: Dict) -> List[str]:
    """回測結果（backtest_symbol_tw 等的輸出）中無法定義的指標；舊結果沒有這個欄位時回空清單。"""
    return list(result.get("undefined_metrics") or [])


def _sharpe_reason_of(result: Dict):
    """排行榜用：夏普值無法定義的原因（Codex 12/06 第 1 輪 #8：「—」要能看出是樣本不足還是其他原因）。"""
    if _sharpe_defined(result):
        return None
    return ((result.get("metrics_basis") or {}).get("undefined_reasons") or {}).get("sharpe") or "夏普值無法定義"


def _sharpe_defined(result: Dict) -> bool:
    return "sharpe" not in _undefined_metrics_of(result)


def _undefined_metrics(metrics: Dict) -> List[str]:
    """F-09①：哪些績效指標無法定義（前端顯示「—」）。權益曾歸零或資料不足時，比率類指標全部無法定義。"""
    if not metrics.get("valid"):
        return ["sharpe", "max_drawdown", "calmar", "annual_return"]
    return list(metrics.get("undefined") or [])


def _sum_net_stats(results):
    """批次加總各檔的扣費淨勝負（S04）。"""
    keys=("n_net_win","n_net_loss","n_flat","n_terminal_valued","n_filled_trades","net_win_denominator","n_target_hit")
    tot={k:sum(int(r.get(k) or 0) for r in results) for k in keys}
    den=tot["net_win_denominator"]
    tot["net_win_rate"]=round(tot["n_net_win"]/den*100,1) if den else None
    tot["target_hit_rate"]=round(tot["n_target_hit"]/tot["n_filled_trades"]*100,1) if tot["n_filled_trades"] else None
    return tot


def _agg_by_direction(results):
    """各檔 by_direction 加總成多／空兩方向的總體統計（勝率分母＝有勝負的筆數，0 時記 0，沿用既有口徑）。"""
    agg = {"buy": {"n_trades": 0, "n_wins": 0, "n_losses": 0, "total_pnl_twd": 0},
           "sell": {"n_trades": 0, "n_wins": 0, "n_losses": 0, "total_pnl_twd": 0}}
    for r in results:
        bd = r.get("by_direction") or {}
        for d in ("buy", "sell"):
            s = bd.get(d) or {}
            for k in ("n_trades", "n_wins", "n_losses", "total_pnl_twd"):
                agg[d][k] += s.get(k, 0) or 0
    for d in ("buy", "sell"):
        wl = agg[d]["n_wins"] + agg[d]["n_losses"]
        agg[d]["win_rate"] = round(agg[d]["n_wins"] / max(wl, 1) * 100, 1)
        agg[d]["avg_pnl_twd"] = round(agg[d]["total_pnl_twd"] / max(agg[d]["n_trades"], 1), 0)
    return agg


def _decided_wr(r):
    """整體勝率；沒有任何一筆分出勝負時是 None，不是 0%（0% 會被拿去相減，變成假的差異）。"""
    r = r or {}
    return None if r.get("n_decided_total") == 0 else r.get("overall_win_rate")


def _common_sample(before, after, order=None):
    """★ 2026-12-20（外部審查 S09）同組比較的共同樣本：兩側都有效的標的才相減；另列兩側可用集合、
    只有一側有效者、缺失原因（取自 coverage）與兩側原始覆蓋率。多／空分方向（by_direction）也只用共同樣本。"""
    da = {r.get("ticker"): r for r in (before or {}).get("details") or []}
    db = {r.get("ticker"): r for r in (after or {}).get("details") or []}
    keys = [t for t in (order or sorted(set(da) | set(db))) if t in da and t in db]
    def _side(d):
        rs = [d[t] for t in keys]
        nw = sum(int(r.get("n_wins") or 0) for r in rs); nl = sum(int(r.get("n_losses") or 0) for r in rs)
        sd = [r.get("sharpe", 0) for r in rs if _sharpe_defined(r)]
        return {"avg_return_pct": round(sum(r.get("return_pct", 0) for r in rs) / len(rs), 2) if rs else None,
                "overall_win_rate": round(nw / (nw + nl) * 100, 1) if (nw + nl) else None,
                "avg_sharpe": round(sum(sd) / len(sd), 2) if sd else None,
                "n_trades": sum(int(r.get("n_trades") or 0) for r in rs), **_sum_net_stats(rs),
                "by_direction": _agg_by_direction(rs)}
    a, b = _side(da), _side(db)
    def _d(k):
        return round(b[k] - a[k], 2) if a.get(k) is not None and b.get(k) is not None else None
    def _decided(side, d):
        x = side["by_direction"][d]
        return x["n_wins"] + x["n_losses"]
    def _dd(d, k):
        """方向別差值；勝率差值要兩側都有勝負筆數才有定義（沒有就 None，畫面顯示「—」）。"""
        if not keys or (k == "win_rate" and not (_decided(a, d) and _decided(b, d))):
            return None
        return round(b["by_direction"][d][k] - a["by_direction"][d][k], 2)
    def _cov(r):
        c = (r or {}).get("coverage") or {}
        return {k: c.get(k) for k in ("requested", "processed", "succeeded", "insufficient", "failed", "skipped")}
    def _missing(r, side, have):
        out = []
        for it in ((r or {}).get("coverage") or {}).get("items") or []:
            if it.get("ticker") not in have and it.get("status") not in ("ok", "no_signal"):
                out.append({"ticker": it.get("ticker"), "side": side, "status": it.get("status"),
                            "reason": it.get("reason") or "—"})
        return out
    sb, sa = a["by_direction"]["sell"], b["by_direction"]["sell"]
    return {"tickers": keys, "n": len(keys),
            "available_before": [t for t in (order or sorted(da)) if t in da],
            "available_after": [t for t in (order or sorted(db)) if t in db],
            "only_before": [t for t in (order or sorted(da)) if t in da and t not in db],
            "only_after": [t for t in (order or sorted(db)) if t in db and t not in da],
            "missing": _missing(before, "before", da) + _missing(after, "after", db),
            "before": a, "after": b,
            "avg_return_pct_delta": _d("avg_return_pct"), "win_rate_delta": _d("overall_win_rate"),
            "avg_sharpe_delta": _d("avg_sharpe"), "net_win_rate_delta": _d("net_win_rate"),
            "sell_n_trades_before": sb["n_trades"], "sell_n_trades_after": sa["n_trades"],
            "sell_win_rate_delta": _dd("sell", "win_rate"), "sell_total_pnl_delta": _dd("sell", "total_pnl_twd"),
            "buy_win_rate_delta": _dd("buy", "win_rate"),
            "coverage_before": _cov(before), "coverage_after": _cov(after),
            "note": "差值只用兩側都有效的共同標的；舊欄位（*_delta）為兩側各自全樣本平均相減，保留供歷史比對"}


def walk_forward_backtest_tw(ticker, train_bars=150, test_bars=30, min_score=None) -> Dict:
    """★ 修正：同 backtest_symbol_tw，改用 signal_engine 的實盤邏輯，不再是 scoring_engine 的獨立評分。"""
    from data_fetcher   import fetch_ohlcv
    from signal_engine  import check_multi_timeframe_tw, calc_stop_loss_tw, calc_take_profits_tw, calc_position_size
    min_score = min_score if min_score is not None else THRESH["min_score"]
    data=fetch_ohlcv(ticker,"daily")
    if not data or len(data.get("closes",[]))<train_bars+test_bars:
        return {"error":"數據不足以進行 Walk-Forward"}
    closes=data["closes"]; highs=data["highs"]; lows=data["lows"]; opens=data["opens"]; volumes=data["volumes"]
    dates=data.get("dates",[])
    try:
        from stock_universe import get_stock_info
        info=get_stock_info(ticker); size_cat=info.get("size_cat","中型股") if info else "中型股"
    except Exception:
        info=None; size_cat="中型股"
    fund_sector=(info or {}).get("sector")   # STRAT-1203-FINGROWTH：金融保險業不套月營收門檻
    EXPIRE_DAYS=_bt_expire_days()
    try:
        weekly_raw=fetch_ohlcv(ticker,"weekly")
    except Exception:
        weekly_raw=None
    n=len(closes); windows=[]; start=train_bars
    while start+test_bars<=n: windows.append((start-train_bars,start,start+test_bars)); start+=test_bars
    all_test_trades=[]; window_results=[]; entry_rej={}
    for win_idx,(tr_start,tr_end,te_end) in enumerate(windows):
        test_trades=[]; open_trade=None; balance=ACCOUNT_BALANCE_TWD
        def _wf_exit(i):
            """停損優先的單次出場（TP1）＋到期窗；進場當日也會呼叫。回傳是否已出場。"""
            nonlocal open_trade, balance
            d=open_trade["direction"]; sl=open_trade["sl"]; tp1=open_trade["tp1"]
            if not _bt_bar_ok(dates,opens,highs,lows,closes,i): return False    # 無效 K 棒＝當日無資料（S07）
            if _bt_exit_locked(d,dates,opens,highs,lows,closes,i): return False
            hit_sl=(d=="buy" and lows[i]<=sl) or (d=="sell" and highs[i]>=sl)
            hit_tp1=(d=="buy" and highs[i]>=tp1) or (d=="sell" and lows[i]<=tp1)
            if hit_sl:
                res,cp="sl",sl
                if opens[i] and ((d=="buy" and opens[i]<sl) or (d=="sell" and opens[i]>sl)): cp=opens[i]
            elif hit_tp1: res,cp="tp1",tp1
            elif _held_days(dates,open_trade["sig_bar"],i)>=EXPIRE_DAYS: res,cp="expired",closes[i]
            else: return False
            # 借券費自實際成交日起算（S05）；到期仍自訊號日起算
            pnl=calc_tw_pnl(open_trade["fill_price"],cp,d,open_trade.get("shares",1),days_held=_held_days(dates,open_trade["bar"],i),code=ticker,**_tax_days(dates,open_trade["bar"],i))
            balance+=pnl; t={"result":res,"pnl_twd":pnl,"score":open_trade["score"],**_bt_timing(dates,open_trade["sig_bar"],open_trade["bar"])}
            test_trades.append(t); all_test_trades.append(t); open_trade=None
            return True
        for i in range(tr_end,te_end):
            wd={"closes":closes[tr_start:i],"highs":highs[tr_start:i],"lows":lows[tr_start:i],"opens":opens[tr_start:i],"volumes":volumes[tr_start:i]}
            if len(wd["closes"])<130: continue
            price=closes[i]
            plan_px,fill_px=_bt_entry_prices(closes,opens,i)
            if open_trade and _wf_exit(i): continue
            if open_trade or plan_px is None: continue
            _tf={"daily":wd}
            _ws=_weekly_asof_slice(weekly_raw, dates[i] if i<len(dates) else None)     # S12：一律傳決策日
            if _ws: _tf["weekly"]=_ws
            mtf=check_multi_timeframe_tw(_tf)
            direction=mtf.get("direction","none")
            if direction=="none": continue
            score=mtf.get("score",0)
            if score<min_score: continue
            if not _champion_gate(direction, score, mtf): continue
            if mtf.get("adx_value",0)<THRESH["min_adx"]: continue
            daily_ind=mtf.get("entry_indicators",{})
            atr=daily_ind.get("atr",{}).get("value",0) or plan_px*0.02
            if not atr: continue
            local_i=i-tr_start
            low_5d=min(lows[max(tr_start,i-5):i]) if local_i>=5 else None
            high_5d=max(highs[max(tr_start,i-5):i]) if local_i>=5 else None
            _sz,_vl=_asof_size(closes,volumes,i,size_cat)     # 訊號日當時的規模與均量（不用現值）
            sl=calc_stop_loss_tw(direction,plan_px,atr,daily_ind,_sz,low_5d,high_5d)
            tp_info=calc_take_profits_tw(direction,plan_px,sl,_sz)
            if tp_info["rr1"]<THRESH["min_rr"]: continue
            # ★ 修正：2026-09-26——同 backtest_symbol_tw() 補上的兩項，跟實盤 generate_signal_tw()
            # 對齊：停損距離>12%（追高過濾）就跳過；calc_position_size() 補上 avg_volume_lots
            # 流動性上限。
            sl_dist_pct=abs(plan_px-sl)/plan_px*100 if plan_px else 0
            if sl_dist_pct>12: continue
            pos=calc_position_size(plan_px,sl,balance=balance,size_cat=_sz,avg_volume_lots=_vl,code=ticker)
            if pos["shares"]<=0: continue
            _okf,_why=_bt_entry_check(direction,fill_px,sl,tp_info["tp1"],_bt_bar(dates,opens,highs,lows,closes,i),plan_px)
            if not _okf:
                entry_rej[_why]=entry_rej.get(_why,0)+1
                continue
            open_trade={"direction":direction,"fill_price":fill_px,"sl":sl,"tp1":tp_info["tp1"],"score":score,"shares":pos["shares"],"bar":i,"sig_bar":i-1}
            _wf_exit(i)                 # 進場當日即納入出場判定
        # ★ 修正：2026-11-04（F-12）——視窗末端仍未平倉的部位，原本直接被丟棄（不結算、
        # 不計入 test_trades/all_test_trades），導致每個視窗最後一筆交易的損益與勝負
        # 完全漏計、回測數字失真。本系統 walk-forward 是「獨立視窗測試」（每個視窗
        # 開頭都重設 balance），因此在視窗結束時以該視窗最後一根收盤價強制平倉並計入，
        # 結果標記為 "eow"（end-of-window）。
        if open_trade:
            # 2026-12-20（S03／S10）：視窗末端以最後有效收盤估值，標 terminal_valued（不算已成交、不進淨勝率分母）
            _k=next((k for k in range(te_end-1,open_trade["bar"]-1,-1) if _bt_bar_ok(dates,opens,highs,lows,closes,k)),None)
            cp=closes[_k] if _k is not None else open_trade["fill_price"]
            pnl=calc_tw_pnl(open_trade["fill_price"],cp,open_trade["direction"],open_trade.get("shares",1),days_held=_held_days(dates,open_trade["bar"],te_end-1),code=ticker,**_tax_days(dates,open_trade["bar"],te_end-1))
            balance+=pnl; t={"result":"eow","pnl_twd":pnl,"score":open_trade["score"],"terminal_valued":True,
                             "estimated":"locked" if (_k==te_end-1 and _bt_exit_locked(open_trade["direction"],dates,opens,highs,lows,closes,te_end-1)) else "data_end",
                             "valuation_price":cp,**_bt_timing(dates,open_trade["sig_bar"],open_trade["bar"])}
            test_trades.append(t); all_test_trades.append(t); open_trade=None
        # 勝率改以「淨損益>0」計（對既有 tp1/sl 等價：tp1→正、sl→負；另可正確涵蓋 eow 強制平倉）
        wins_w=len([t for t in test_trades if t["pnl_twd"]>0])
        # 2026-12-24 第一批：另以「已成交平倉」集合算勝率（期末估值 terminal_valued 不進分母，與 net_win_rate 同口徑）。
        # win_rate 舊欄位原名原值保留（含期末估值）；沒有已平倉交易時 closed_win_rate＝None（顯示「—」）。
        _cl=[t for t in test_trades if not t.get("terminal_valued")]
        _clw=sum(1 for t in _cl if t["pnl_twd"]>0)
        window_results.append({"window":win_idx+1,"n_trades":len(test_trades),
                                "win_rate":round(wins_w/max(len(test_trades),1)*100,1),
                                "n_closed":len(_cl),"n_valued":len(test_trades)-len(_cl),
                                "closed_win_rate":round(_clw/len(_cl)*100,1) if _cl else None,
                                "total_pnl":round(sum(t["pnl_twd"] for t in test_trades),0)})
    all_wins=len([t for t in all_test_trades if t["pnl_twd"]>0])
    return {"ticker":ticker,"method":"walk_forward","n_windows":len(windows),"train_bars":train_bars,"test_bars":test_bars,
            "total_trades":len(all_test_trades),"overall_win_rate":round(all_wins/max(len(all_test_trades),1)*100,1),
            "total_pnl_twd":round(sum(t["pnl_twd"] for t in all_test_trades),0),
            "window_results":window_results,
            "stability":round(sum(1 for w in window_results if w["win_rate"]>=50)/max(len(window_results),1)*100,1),
            **_wf_stability(window_results),
            **_net_outcome_stats(all_test_trades),**_target_hit_stats(all_test_trades,_hit_by_result),
            "entry_rejections":entry_rej,"metrics_version":METRICS_VERSION,"result_schema":RESULT_SCHEMA,
            "wf_metrics_version":WF_METRICS_VERSION,
            "completed_at":datetime.now(timezone.utc).isoformat()}


def _wf_stability(window_results):
    """★ 2026-12-20（外部審查 S11）固定規則分窗檢驗：舊 stability 以『全部視窗』為分母、無交易窗勝率 0 算落敗。
    另列：有成交窗數與占比、活躍窗（有成交）裡勝率 ≥50% 的比例。沒有活躍窗時比例為 None（顯示「—」）。
    ★ 2026-12-24 第一批（WF_METRICS_VERSION）：活躍窗改以「有已成交平倉交易」判定、勝率用 closed_win_rate，
    與 net_win_rate 同一集合。只有期末估值（未成交平倉）的視窗不算活躍窗。舊欄位 stability／win_rate 原值保留。"""
    n = len(window_results or [])
    act = [w for w in (window_results or []) if w.get("n_closed", w.get("n_trades", 0)) > 0]

    def _wr(w):
        v = w.get("closed_win_rate", w.get("win_rate")) if "n_closed" in w else w.get("win_rate")
        return v if v is not None else 0
    return {"n_active_windows": len(act),
            "active_window_ratio": round(len(act) / n * 100, 1) if n else None,
            "active_window_pass_rate": round(sum(1 for w in act if _wr(w) >= 50) / len(act) * 100, 1) if act else None,
            "stability_basis": ("固定規則分窗檢驗（每窗重設資金、規則不重新擬合）。stability＝全部視窗中勝率≥50% 的比例"
                                "（舊指標，無交易窗算未達標，勝率含期末估值）；active_window_pass_rate 只看有已成交平倉交易的視窗、"
                                "勝率只算已平倉交易（期末估值不進分母，與 net_win_rate 同口徑）。")}

def _full_extras(results):
    """12/31 B7 全市場版：各檔帳戶總報酬的平均（＝avg_return_pct）與各檔同期 0050 的平均比，區間以日期重抽（各檔同一批日子）。
    各檔的權益日期只在這裡用，用完移除，不放大存檔。"""
    curves=[(r.pop("equity_dates",None),r.get("equity_curve") or []) for r in results]
    return bt_compare.extras(curves,[t for r in results for t in r.get("trades") or []])


def run_full_backtest_tw(tickers=None, min_score=65.0, progress_cb=None, use_macro_overlay=False, use_fundamentals_filter=False, disabled_factors=None, use_short_gates=True, short_research=False) -> Dict:
    from stock_universe import get_tw50_components
    targets,_empty=_resolve_targets(tickers)          # B03：只有 None 才用預設清單
    if _empty: return _empty
    results=[]; cov=_cov_new(len(targets))
    logger.info(f"[BT] 批量回測 {len(targets)} 檔，use_macro_overlay={use_macro_overlay}，use_fundamentals_filter={use_fundamentals_filter}，disabled_factors={disabled_factors}，use_short_gates={use_short_gates}")
    for idx,ticker in enumerate(targets):
        try:
            r=backtest_symbol_tw(ticker,min_score=min_score,use_macro_overlay=use_macro_overlay,use_fundamentals_filter=use_fundamentals_filter,disabled_factors=disabled_factors,use_short_gates=use_short_gates,pit_universe=getattr(targets,"pit",None),short_research=short_research)
            # 2026-12-20（S07／S08／B05）：資料不足、失敗、含非有限值的結果不進排行榜與平均；逐檔記錄狀態與原因
            _st,_why=_single_status(r)
            _cov_add(cov,ticker,_st,_why)
            if _st in ("ok","no_signal"): results.append(r)
            # ★ 新增：2026-09-19——這個函式現在會被 app.py 包成背景執行緒跑（50檔
            # 全部跑完可能要幾分鐘），加一個可選的進度回呼，讓外層可以把「跑到第
            # 幾檔」寫回 state_store，之後才能做一個查詢進度的API，而不是完全黑箱、
            # 使用者只能等一個不知道要多久的結果。
            if progress_cb:
                try: progress_cb(idx+1, len(targets), ticker)
                except Exception: pass
            time.sleep(1.0)
        except Exception as e:
            logger.error(f"[BT] {ticker} 失敗: {e}")
            _cov_add(cov,ticker,"failed",f"執行失敗：{str(e)[:200]}")
    # F-09②：夏普值無法定義（例如樣本期間不足）的排最後，不以 0 參與排序與平均
    results.sort(key=lambda x:(_sharpe_defined(x),x.get("sharpe",0)),reverse=True)
    # ★ 新增：2026-09-19——使用者要求詳細檢測「做空是否可行」，不能只看不分方向
    # 混在一起的勝率。這裡把所有檔位的 by_direction（見 backtest_symbol_tw 修正）
    # 加總成一份跨50檔的buy/sell總體統計，直接回答「多空兩個方向，統計上表現
    # 是否有系統性差異」這個問題。
    agg={"buy":{"n_trades":0,"n_wins":0,"n_losses":0,"total_pnl_twd":0},
         "sell":{"n_trades":0,"n_wins":0,"n_losses":0,"total_pnl_twd":0}}
    for r in results:
        bd=r.get("by_direction",{})
        for d in ("buy","sell"):
            s=bd.get(d,{})
            agg[d]["n_trades"]+=s.get("n_trades",0)
            agg[d]["n_wins"]+=s.get("n_wins",0)
            agg[d]["n_losses"]+=s.get("n_losses",0)
            agg[d]["total_pnl_twd"]+=s.get("total_pnl_twd",0)
    for d in ("buy","sell"):
        wl=agg[d]["n_wins"]+agg[d]["n_losses"]
        agg[d]["win_rate"]=round(agg[d]["n_wins"]/max(wl,1)*100,1)
        agg[d]["avg_pnl_twd"]=round(agg[d]["total_pnl_twd"]/max(agg[d]["n_trades"],1),0)
    n_trades_total=sum(r.get("n_trades",0) for r in results)
    n_wins_total=sum(r.get("n_wins",0) for r in results)
    n_decided_total=n_wins_total+sum(r.get("n_losses",0) for r in results)   # 12/06 UI5：有勝負的筆數（期末強平不計），0 時畫面顯示「—」
    overall_win_rate=round(n_wins_total/max(n_decided_total,1)*100,1)
    _sd=[r.get("sharpe",0) for r in results if _sharpe_defined(r)]
    avg_sharpe=round(sum(_sd)/len(_sd),2) if _sd else None
    avg_return_pct=round(sum(r.get("return_pct",0) for r in results)/max(len(results),1),2)
    _net=_sum_net_stats(results)
    _cmp=_full_extras(results)
    return {"total":len(results),"completed_at":datetime.now(timezone.utc).isoformat(),
            "coverage":cov,"metrics_version":METRICS_VERSION,"result_schema":RESULT_SCHEMA,**_net,
            **_snapshot_fields({r["ticker"]:r.get("data_digest") for r in results}),
            "cut_off":max((r["cut_off"] for r in results if r.get("cut_off")),default=None),
            "avg_return_basis":"只平均有決策機會的標的（成交或無訊號）；資料不足、失敗者不進分母（見 coverage）",
            "use_macro_overlay":use_macro_overlay,"use_fundamentals_filter":use_fundamentals_filter,
            "overall_win_rate":overall_win_rate,"n_trades_total":n_trades_total,"n_decided_total":n_decided_total,
            "avg_sharpe":avg_sharpe,"avg_return_pct":avg_return_pct,**_cmp,
            "avg_sharpe_basis":"defined_only","metrics_basis":_perf_basis(),   # F-09②：本筆結果的績效口徑（舊結果沒有這兩欄）
            "by_direction_aggregate":agg,
            "leaderboard":[{"ticker":r["ticker"],"win_rate":r["win_rate"],"sharpe":r["sharpe"],"undefined_metrics":_undefined_metrics_of(r),"sharpe_undefined_reason":_sharpe_reason_of(r),
                            "max_drawdown":r["max_drawdown"],"total_pnl_twd":r["total_pnl_twd"],
                            "return_pct":r["return_pct"],"grade":r["grade"],"n_trades":r["n_trades"],
                            "n_wins":r.get("n_wins"),"n_losses":r.get("n_losses"),
                            "by_direction":r.get("by_direction",{})} for r in results],"details":results}


# ★ 新增：2026-11-04——組合級回測（使用者選定 5 項功能之一）。
# run_full_backtest_tw 是「每檔各自用一個獨立帳戶」跑完再加總，看不到真實帳戶在
# 「同時持倉上限＋共享資金＋組合風險上限」下的樣子。這支改成「單一共享帳戶、跨檔逐日
# 模擬」：每個交易日先處理出場，再從所有尚未持有的個股找當日候選訊號、依分數排序，在
# 「同時持倉數≤上限、進場成本≤剩餘資金、全部未平倉停損風險≤未平倉風險上限」三個限制下開倉，
# 逐日 mark-to-market 出一條真實的帳戶權益曲線。只用當日(含)以前的資料，無未來函數。
def portfolio_backtest_tw(tickers=None, min_score=None, max_positions=None,
                          max_portfolio_risk=None, progress_cb=None) -> Dict:
    from data_fetcher  import fetch_ohlcv
    from signal_engine import check_multi_timeframe_tw, calc_stop_loss_tw, calc_take_profits_tw, calc_position_size
    from stock_universe import get_tw50_components, get_stock_info
    from config import ACCOUNT_BALANCE_TWD, MAX_SIMULTANEOUS_POSITIONS, MAX_PORTFOLIO_RISK, CIRCUIT_BREAKER
    LOOKBACK = 130
    EXPIRE_DAYS = CIRCUIT_BREAKER.get("signal_expire_days", 15)   # ★ 2026-11-09 Phase B：回測也套用到期窗
    min_score = min_score if min_score is not None else THRESH["min_score"]
    max_pos   = int(max_positions or MAX_SIMULTANEOUS_POSITIONS)
    # ★ 2026-11-13（外部審查 P0）：預設改用正式發訊流程實際生效的上限（risk_manager.open_risk_cap，目前 6%），
    # 不再是 15% 的硬上限。回測的持倉集合與曝險必須和正式策略同一套定義；要試別的上限請明確傳參數。
    from risk_manager import open_risk_cap
    port_risk = float(max_portfolio_risk if max_portfolio_risk is not None else open_risk_cap())
    targets, _empty = _resolve_targets(tickers)          # B03：只有 None 才用預設清單
    if _empty:
        return _empty
    _pit = getattr(targets, "pit", None)
    cov_status = {}
    # 1) 載入各檔日線＋基本資料；建日期→索引對照
    data = {}
    for idx, t in enumerate(targets):
        try:
            d = fetch_ohlcv(t, "daily")
            if not (d and len(d.get("closes", [])) > LOOKBACK + 20):
                cov_status[t] = ("insufficient", f"日線不足 {LOOKBACK + 21} 根（實際 {len((d or {}).get('closes') or [])} 根）")
            if d and len(d.get("closes", [])) > LOOKBACK + 20:
                info = get_stock_info(t) or {}
                try:
                    _w = fetch_ohlcv(t, "weekly")
                except Exception:
                    _w = None
                data[t] = {"d": d, "w": _w, "size_cat": info.get("size_cat", "中型股"),
                           "sector": info.get("sector") or "",
                           "vol_lots": info.get("volume_lots"),
                           "idx": {dt: i for i, dt in enumerate(d["dates"])}}
            if progress_cb:
                try: progress_cb(idx + 1, len(targets), t)
                except Exception: pass
        except Exception as e:
            logger.warning(f"[PortBT] {t} 載入失敗：{e}")
            cov_status[t] = ("failed", f"載入失敗：{str(e)[:200]}")
    if not data:
        _c = _cov_new(len(targets))
        for t in targets:
            _cov_add(_c, t, *cov_status.get(t, ("insufficient", "沒有可用資料")))
        return {"error": "資料不足以進行組合級回測", "status": "insufficient", "coverage": _c, "result_schema": RESULT_SCHEMA}
    all_dates = sorted({dt for v in data.values() for dt in v["d"]["dates"]})

    balance = float(ACCOUNT_BALANCE_TWD)
    invested = 0.0
    open_pos = {}
    trades, equity, axis, concur = [], [], [], []
    import execution
    n_unfilled_limit = 0
    n_skip_sector = n_skip_group = 0
    n_skip_budget = n_shrunk = 0
    entry_rej = {}
    size_src = {"asof": 0, "fallback": 0}

    def _hold(day, p):
        try:
            return (datetime.strptime(day[:10], "%Y-%m-%d") - datetime.strptime(p["bar_date"][:10], "%Y-%m-%d")).days
        except Exception:
            return 0

    def _bhold(day, p):
        """借券計費天數：自實際成交日起算（S05）。"""
        try:
            return max(0, (datetime.strptime(day[:10], "%Y-%m-%d") - datetime.strptime(p["fill_date"][:10], "%Y-%m-%d")).days)
        except Exception:
            return 0

    def _book(t, legs, day, res_override=None, extra=None):
        """把這根新成交的腿入帳；部位出清時記一筆完整交易。"""
        nonlocal balance, invested
        p = open_pos[t]
        for leg in legs:
            balance += leg["pnl"]; invested -= leg["shares"] * p["fill_price"]
            p["realized"] += leg["pnl"]
        if p["pos"].remaining > 0:
            return
        open_pos.pop(t)
        sh = sum(l["shares"] for l in p["pos"].legs) or 1
        trades.append({**(extra or {}),
                       "signal_at": p["bar_date"], "filled_at": p["fill_date"], "borrow_start": p["fill_date"],
                       "expiry_anchor": p["bar_date"],
                       "return_pre_exit_pct": _ret_pct(p["realized"], balance - p["realized"]),
                       "return_on_notional_pct": _ret_pct(p["realized"], p["fill_price"] * p["shares"]),"ticker": t, "direction": p["direction"], "entry": p["fill_price"],
                       "close": round(sum(l["price"] * l["shares"] for l in p["pos"].legs) / sh, 2),
                       "result": res_override or p["pos"].result(), "pnl_twd": round(p["realized"], 0),
                       "shares": p["shares"], "score": p["score"], "bar_in": p["bar_date"], "bar_out": day,
                       "hold_days": _hold(day, p),
                       "legs": [{"stage": l["stage"], "price": l["price"], "shares": l["shares"],
                                 "pnl": round(l["pnl"], 0)} for l in p["pos"].legs]})

    def _bar(dd, di):
        return {"bar_date": dd["dates"][di], "open": dd["opens"][di], "high": dd["highs"][di],
                "low": dd["lows"][di], "close": dd["closes"][di]}

    # ★ 2026-11-12（Q-P0-01／02／03）與正式流程對齊：
    #   時序：盤後掃描用「前一交易日（含）以前」的日 K 產生訊號，計畫價位（進場參考／停損／三段
    #         停利）以訊號日收盤定錨；隔日『開盤』成交。原本用隔日『收盤』進場並以該收盤重算
    #         停損停利，比正式流程晚了一個交易時段、價位基準也不同。
    #   出場：改用 execution.StagedPosition（TP1/TP2/TP3 各 1/3、移動停損、到期窗），與正式推播、
    #         影子 Champion 軌同一個狀態機；原本只在 TP1 一次全出。進場當日即納入出場判定。
    #   成本：每一腿以實際持有天數計借券費（原本 calc_tw_pnl 未傳 days_held，放空借券費恆為 0）。
    for day in all_dates:
        # 2a) 進場（開盤）：以前一交易日（含）以前的資料產生訊號，在三個限制下開倉
        if len(open_pos) < max_pos:
            cands = []
            for t, v in data.items():
                if t in open_pos:
                    continue
                di = v["idx"].get(day)
                if di is None or di < LOOKBACK:
                    continue
                dd = v["d"]
                if not _pit_ok(_pit, t, dd["dates"][di - 1]):     # 訊號日當天不是成分股：不進場
                    continue
                window = {k: dd[k][:di] for k in ("closes", "highs", "lows", "opens", "volumes")}
                _tf = {"daily": window}
                _ws = _weekly_asof_slice(v.get("w"), dd["dates"][di])    # S12：一律傳決策日（與單股相同）
                if _ws:
                    _tf["weekly"] = _ws
                mtf = check_multi_timeframe_tw(_tf)
                dir_ = mtf.get("direction", "none"); sc = mtf.get("score", 0)
                if dir_ == "none" or sc < min_score or mtf.get("adx_value", 0) < THRESH["min_adx"]:
                    continue
                if not _champion_gate(dir_, sc, mtf):                       # 放空停發；做多須週線偏多、分數≥75
                    continue
                price = dd["closes"][di - 1]                     # 訊號日收盤＝計畫價位的定錨
                fill = dd["opens"][di]                           # 隔日開盤成交
                dind = mtf.get("entry_indicators", {}); atr = dind.get("atr", {}).get("value", 0) or price * 0.02
                if not atr or price <= 0 or not fill or fill <= 0:
                    continue
                lo5 = min(dd["lows"][max(0, di - 5):di]) if di >= 5 else None
                hi5 = max(dd["highs"][max(0, di - 5):di]) if di >= 5 else None
                _sz, _vl, _src = _asof_size(dd["closes"], dd["volumes"], di, v["size_cat"], detail=True)   # 訊號日當時的規模與均量
                size_src["asof" if _src == "asof" else "fallback"] += 1
                sl = calc_stop_loss_tw(dir_, price, atr, dind, _sz, lo5, hi5)
                if abs(price - sl) / price * 100 > 12:
                    continue
                tp = calc_take_profits_tw(dir_, price, sl, _sz)
                if tp["rr1"] < THRESH["min_rr"]:
                    continue
                cands.append((sc, t, dir_, price, fill, sl, tp, _sz, _vl))
            cands.sort(key=lambda z: -z[0])
            # 與正式掃描相同的分散規則：同產業只留最高分一檔、同相關性群組（含既有持倉）有上限。
            # 群組計數取當天開盤時的持倉；當天稍後才因名額／資金進不了場的候選仍占計數，
            # 與線上「先排名過濾、再檢查名額」的順序一致。
            cands, _ns, _ng = _bt_apply_group_limits(cands, open_pos, lambda _t: data[_t].get("sector", ""))
            n_skip_sector += _ns; n_skip_group += _ng
            risk_open = sum(p["risk"] * p["pos"].remaining / p["shares"] for p in open_pos.values())
            for sc, t, dir_, price, fill, sl, tp, _sz, _vl in cands:
                if len(open_pos) >= max_pos:
                    break
                # ★ 2026-12-20（外部審查 S02）：先用與單股／分批／Walk-forward 共用的可成交判斷拒絕，再占用現金與
                #   風險預算。原本只排除 fill==停損，跌破停損、碰到或越過目標 1 的開盤價仍會建倉。
                _okf, _why = execution.entry_fill_check(dir_, fill, sl, tp["tp1"], _bar(data[t]["d"], data[t]["idx"][day]), price)
                if not _okf:
                    if _why == "limit_locked":
                        n_unfilled_limit += 1              # 進場當根漲跌停鎖死：確定無法成交（原統計保留）
                    entry_rej[_why] = entry_rej.get(_why, 0) + 1
                    continue
                pos = calc_position_size(price, sl, balance=balance, size_cat=_sz, avg_volume_lots=_vl, code=t)
                sh = pos["shares"]
                if sh <= 0:
                    continue
                # 與正式發訊相同：縮小到剩餘現金與剩餘風險額度放得下的股數；放不下才不做
                _fit = _bt_fit_shares(sh, dir_, fill, sl, balance - invested, balance * port_risk - risk_open)
                if _fit <= 0:
                    n_skip_budget += 1
                    continue
                if _fit < sh:
                    n_shrunk += 1
                sh = _fit
                value = sh * fill; risk = sh * abs(fill - sl)
                di = data[t]["idx"][day]
                sig_day = data[t]["d"]["dates"][di - 1]
                open_pos[t] = {"direction": dir_, "fill_price": fill, "shares": sh, "risk": risk,
                               "bar_date": sig_day, "fill_date": day, "score": sc, "realized": 0.0,
                               "last_px": fill, "last_px_date": None, "missing": 0,
                               "pos": execution.StagedPosition(fill, sl, tp["tp1"], tp.get("tp2"), tp.get("tp3"),
                                                               dir_, sh, sig_day, _pnl_for(t), EXPIRE_DAYS,
                                                               prev_close=price, borrow_start=day)}
                invested += value; risk_open += risk
        # 2b) 出場：所有持倉（含今日新進場者）以當日 K 棒逐腿判定
        for t in list(open_pos.keys()):
            di = data[t]["idx"].get(day)
            if di is None:
                continue
            legs = open_pos[t]["pos"].on_bar(_bar(data[t]["d"], di))
            if legs:
                _book(t, legs, day)
        # 2c) 逐日 mark-to-market（僅未出場的剩餘股數；已出場各腿損益已入 balance）
        # ★ 2026-12-20（外部審查 S03）：缺 K 棒（停牌／缺價）或 K 棒無效時沿用最近一次有效收盤估值，
        #   並記錄缺價天數；原本缺價日按『成本價』估值，期末卻用舊收盤強平，曲線與帳面對不起來。
        unreal = 0.0
        for t, p in open_pos.items():
            di = data[t]["idx"].get(day)
            _b = _bar(data[t]["d"], di) if di is not None else None
            if _b is not None and execution.bar_ok(_b):
                p["last_px"], p["last_px_date"], p["missing"] = _b["close"], day, 0
            else:
                p["missing"] += 1
            unreal += calc_tw_pnl(p["fill_price"], p["last_px"], p["direction"], p["pos"].remaining,
                                  days_held=_bhold(day, p), code=t,
                                  open_date=p["pos"].borrow_start or p["pos"].gen_date, exit_date=day, order_shares=p["shares"])
        equity.append(round(balance + unreal, 0)); axis.append(day); concur.append(len(open_pos))
    # 3) 期末估值（★ 2026-12-20 外部審查 S03／S10；政策站主待定，先採保守預設）：
    #   資料結束仍持有的部位不是『已成交』，以最後有效收盤估算清算（估值日＝回測最後一天，與最後一點曲線同價、
    #   同借券天數），損益計入帳面使曲線末值＝期末帳面；交易標 terminal_valued／estimated，不算 n_filled_trades。
    #   缺價超過 MAX_STALE_TRADING_DAYS 個交易日標 valuation_status="unevaluable"；最後一根一價鎖死標 estimated="locked"。
    terminal_unevaluable = []
    _vday = axis[-1] if axis else None
    for t in list(open_pos.keys()):
        p = open_pos[t]
        px = p["last_px"]
        locked = p["missing"] == 0 and bool(getattr(p["pos"], "last_bar_locked", False))
        status = "unevaluable" if p["missing"] > MAX_STALE_TRADING_DAYS else "estimated"
        if status == "unevaluable":
            terminal_unevaluable.append(t)
        reason = "locked" if locked else "data_end"
        leg = p["pos"].force_close({"bar_date": _vday, "open": px, "high": px, "low": px, "close": px},
                                   stage="eow", estimated=reason)
        _book(t, [leg] if leg else [], _vday,
              res_override=None if any(l["stage"] != "eow" for l in p["pos"].legs) else "eow",
              extra={"terminal_valued": True, "estimated": reason, "valuation_price": px, "valuation_date": _vday,
                     "last_price_date": p["last_px_date"], "missing_days": p["missing"], "valuation_status": status})
    # 4) 指標
    # F-09②：以實際日期年化；只算組合「可交易」的期間（Codex 12/06 第 2 輪 #5：暖身期不算進樣本交易日數）。
    # 第一個可交易日＝任一檔累積滿 LOOKBACK 根的那天；基準點＝它的前一個市場交易日（尚無部位、權益＝初始資金）。
    _first_trade_day = min((v["d"]["dates"][LOOKBACK] for v in data.values() if len(v["d"]["dates"]) > LOOKBACK), default=None)
    _s = next((i for i, dday in enumerate(axis) if _first_trade_day is not None and dday >= _first_trade_day), None)
    if _s is None:
        metrics = calc_performance_metrics([], trades, dates=[])
    else:
        _base_eq = equity[_s - 1] if _s > 0 else round(float(ACCOUNT_BALANCE_TWD), 0)
        metrics = calc_performance_metrics([_base_eq] + equity[_s:], trades, dates=_with_base_day(axis[_s:]))
    # 12/31 B7：同期 0050 與績效區間，只加欄位；期間與上面的年化、夏普同一段
    _extras = bt_compare.extras([] if _s is None else [(_with_base_day(axis[_s:]), [_base_eq] + equity[_s:])], trades)
    # 站主 12/30 核准：天數與平均同時持倉只算可交易期間，和上面的年化、夏普同一段；暖身期天數另列
    _live = concur[_s:] if _s is not None else []
    wins = len([x for x in trades if x["pnl_twd"] > 0]); losses = len([x for x in trades if x["pnl_twd"] <= 0])
    _traded = {x["ticker"] for x in trades}
    cov = _cov_new(len(targets))
    for t in targets:
        if t in data:
            _cov_add(cov, t, "ok" if t in _traded else "no_signal", "" if t in _traded else "可交易但期間內沒有成交")
        else:
            _cov_add(cov, t, *cov_status.get(t, ("insufficient", "沒有可用資料")))
    _attr_txt = (f"規模分類與均量：{size_src['asof']} 次取訊號日當時的收盤與近 20 日均量，"
                 f"{size_src['fallback']} 次因歷史量價不足或分類失敗退回目前基本資料；產業分類無歷史來源、一律用現值")
    def _dir(dd):
        ts = [x for x in trades if x["direction"] == dd]
        w = len([x for x in ts if x["pnl_twd"] > 0])
        return {"n_trades": len(ts), "n_wins": w, "n_losses": len(ts) - w,
                "win_rate": round(w / max(len(ts), 1) * 100, 1),
                "total_pnl_twd": round(sum(x["pnl_twd"] for x in ts), 0)}
    return {"method": "portfolio", "n_tickers": len(data), "n_days": len(_live), "n_warmup_days": len(axis) - len(_live),
            "coverage": cov, "metrics_version": METRICS_VERSION, "result_schema": RESULT_SCHEMA,
            **_net_outcome_stats(trades), **_target_hit_stats(trades, _hit_by_legs),
            "win_rate_basis": "舊口徑：淨損益>0 為勝、≤0 為負，含期末估值；扣費淨勝（不含期末估值）見 net_win_rate",
            "entry_rejections": entry_rej, "terminal_unevaluable": terminal_unevaluable,
            "attributes_source": {"size_asof": size_src["asof"], "size_fallback": size_src["fallback"],
                                  "sector_source": "現值（無歷史來源）"},
            "initial_balance": round(ACCOUNT_BALANCE_TWD, 0), "final_balance": round(balance, 0),
            "return_pct": round((balance - ACCOUNT_BALANCE_TWD) / ACCOUNT_BALANCE_TWD * 100, 2),
            "n_trades": len(trades), "n_wins": wins, "n_losses": losses,
            "win_rate": round(wins / max(wins + losses, 1) * 100, 1),
            "total_pnl_twd": round(sum(x["pnl_twd"] for x in trades), 0),
            "sharpe": metrics.get("sharpe", 0), "max_drawdown": metrics.get("max_drawdown", 0),
            "calmar": metrics.get("calmar", 0), "annual_return": metrics.get("annual_return", 0),
            "metrics_valid": bool(metrics.get("valid")), "undefined_metrics": _undefined_metrics(metrics),
            "metrics_basis": metrics.get("basis"),
            "max_concurrent": max(concur) if concur else 0,
            "avg_concurrent": round(sum(_live) / len(_live), 2) if _live else None,
            "max_positions": max_pos, "max_portfolio_risk_pct": round(port_risk * 100, 1),
            "min_score_used": min_score, "by_direction": {"buy": _dir("buy"), "sell": _dir("sell")},
            "equity_curve": equity, "dates": axis, "trades": trades[-50:], **_extras,
            "exit_model": "staged", "sim_version": execution.STAGED_SIM_VERSION,
            "entry_model": "訊號日收盤定錨計畫價位、隔日開盤成交",
            "universe_pit": _pit_label(_pit), "n_unfilled_limit": n_unfilled_limit,
            "n_skipped_same_sector": n_skip_sector, "n_skipped_group_limit": n_skip_group,
            "n_skipped_no_budget": n_skip_budget, "n_shrunk_to_budget": n_shrunk,
            **_snapshot_fields({t: _ohlcv_digest(v["d"], v["w"]) for t, v in data.items()}),
            "config_version": _bt_config_version(),      # 這次回測所用的策略版本：須與線上 /healthz 的 config_version 相同才可比
            "risk_policy": "risk_manager.open_risk_cap（與正式發訊相同：全部未平倉＋新單的停損風險合計上限）",
            "attributes_asof": _attr_txt,
            "universe_requested": len(targets), "universe_no_data": sorted(set(targets) - set(data)),
            "limitations": [
                ("標的池為臺灣 50 的歷史成分股（訊號日當天確為成分才進場）；但已下市或抓不到股價的"
                 "歷史成分無法回測（見 universe_no_data），倖存者偏差只消除了一部分。"
                 if _pit == "tw50" else
                 "標的池為自訂／靜態清單，非歷史當時的成分（倖存者／時點偏差），績效可能高估。"),
                (f"規模分類有 {size_src['fallback']} 次因歷史量價不足退回目前基本資料（其餘取訊號日當時）；產業分類用現值。"
                 if size_src["fallback"] else "規模分類與均量皆取訊號日當時；產業分類無歷史來源、用現值。"),
                "已模擬：一價鎖死的漲跌停（進場不成交、出場順延）與停牌（當日無 K 棒即不交易）。"
                "未模擬：盤中曾打開的漲跌停排隊、成交量上限、放空券源與整股限制。",
                "放空借券費以固定年率估算，未反映個股實際費率與券源有無。"],
            "note": "單一共享帳戶、跨檔逐日模擬，受同時持倉上限／買力／未平倉風險上限（與正式發訊相同）約束；"
                    "出場為 TP1/TP2/TP3 各 1/3 的分批出場（與正式推播同一狀態機）；"
                    "成本含手續費、證交稅、滑價、放空借券費（calc_tw_pnl）。訊號只用前一交易日(含)以前資料。",
            "completed_at": datetime.now(timezone.utc).isoformat()}


# ★ 新增：2026-09-24——使用者要求「用新增的東西做詳細回測，跟過去策略比較
# 勝率/準確度有沒有提升」，並在看到第一版（只有TWII一項）差異很小之後，
# 明確要求「用真實資料回測，不要假數據，能補的都補上」。這裡把「有沒有套用
# 總經加權 + 基本面硬性過濾」的兩次全市場回測包成一個函式，跑兩輪
# run_full_backtest_tw()（一輪全部 False 當作「過去策略」基準，一輪全部 True
# 當作「新策略」），回傳兩邊的整體統計＋差異。
def run_comparison_backtest_tw(tickers=None, min_score=65.0, progress_cb=None) -> Dict:
    from stock_universe import get_tw50_components
    targets,_empty=_resolve_targets(tickers)          # B03：只有 None 才用預設清單
    if _empty: return _empty
    def _cb_baseline(done,total,ticker):
        if progress_cb: progress_cb(done,total*2,f"[基準/舊策略] {ticker}")
    def _cb_overlay(done,total,ticker):
        if progress_cb: progress_cb(total+done,total*2,f"[新策略/總經+基本面] {ticker}")
    baseline=run_full_backtest_tw(targets,min_score=min_score,progress_cb=_cb_baseline,
                                   use_macro_overlay=False,use_fundamentals_filter=False)
    overlay =run_full_backtest_tw(targets,min_score=min_score,progress_cb=_cb_overlay,
                                   use_macro_overlay=True, use_fundamentals_filter=True)
    def _delta(a,b): return round(b-a,2) if a is not None and b is not None else None   # F-09②：平均夏普可能無法定義
    comparison={
        "win_rate_before":_decided_wr(baseline),
        "win_rate_after":_decided_wr(overlay),
        "win_rate_delta":_delta(_decided_wr(baseline),_decided_wr(overlay)),
        "n_trades_before":baseline.get("n_trades_total",0),
        "n_trades_after":overlay.get("n_trades_total",0),
        "avg_sharpe_before":baseline.get("avg_sharpe",0),
        "avg_sharpe_after":overlay.get("avg_sharpe",0),
        "avg_sharpe_delta":_delta(baseline.get("avg_sharpe",0),overlay.get("avg_sharpe",0)),
        "avg_return_pct_before":baseline.get("avg_return_pct",0),
        "avg_return_pct_after":overlay.get("avg_return_pct",0),
        "avg_return_pct_delta":_delta(baseline.get("avg_return_pct",0),overlay.get("avg_return_pct",0)),
        "by_direction_before":baseline.get("by_direction_aggregate",{}),
        "by_direction_after":overlay.get("by_direction_aggregate",{}),
        # ★ 修正：2026-09-26（稽核 finding #6）——原本這裡寫「個股層級(T86)雖支援
        # 但換算全市場金額需要逐股乘價格加總、成本與風險不成比例，此項不做」，
        # 這個理由其實是講錯了目標：signal_engine.check_multi_timeframe_tw()
        # 裡實際會用到的個股法人加減分（±5，見該檔案298-307行）根本不需要換算
        # 成「金額」，直接比較 fetch_stock_institutional() 回傳的個股外資買賣超
        # 「張數」是否 >200／<-200 即可，跟這裡原本講的「逐股乘價格加總」是
        # 兩件不同的事——這條理由沒有正確反映「為什麼沒做」。真正的原因是：
        # data_fetcher.fetch_institutional_flow(date_str) 雖然技術上支援查
        # 任意歷史日期，但這是「每次呼叫對 TWSE 發一次即時請求」的介面，而
        # _fetch_margin_chg_map() 的既有設計原則明確是「回測不該在迴圈裡對
        # TWSE 發出幾百次即時請求，那是回填腳本的工作，回測這裡只負責查表」
        # （見上方 _fetch_margin_chg_map() 說明）——法人買賣超目前沒有像融資
        # 餘額(MI_MARGN)或月營收(MOPS)那樣的歷史回填腳本/資料表，要合規地把
        # 個股法人加減分納入回測，需要先建一支法人資料的歷史回填腳本（比照
        # backfill_margin_history()），而不是在這裡的回測迴圈裡直接即時查
        # T86。這是尚未做的基礎建設，不是技術上做不到，先誠實記錄，之後若要
        # 補上，入口點在這裡跟 backtest_symbol_tw()/backtest_symbol_tw_partial()
        # 的進場邏輯（等 macro_adj 一樣加一項 inst_adj）。
        "scope_note":("此比較涵蓋：大盤(TWII)熔斷（yfinance真實歷史指數）、融資餘額日增減"
                       "（TWSE MI_MARGN真實歷史回填）、個股月營收硬性過濾（MOPS真實歷史回填，"
                       "point-in-time查詢避免看未來資料）。仍未涵蓋：個股法人買賣超±5分加減分"
                       "（見 signal_engine.check_multi_timeframe_tw）——目前沒有像融資餘額/月營收"
                       "那樣的歷史回填資料表，只能即時查詢單日 TWSE T86，違反「回測迴圈不對外部"
                       "API發出幾百次即時請求」的既有設計原則（見 backtester._fetch_margin_chg_map()"
                       "說明），需要先建立法人資料歷史回填腳本才能合規補上，目前尚未實作。K線"
                       "持久化快取是純基礎設施，不影響訊號邏輯，不需要回測。若融資/月營收回填"
                       "尚未執行，這兩項在比較中會跟沒有異常一樣（不生效，不是假裝觸發），"
                       "不會虛增差異。"),
        "common_sample":_common_sample(baseline,overlay,list(targets)),
    }
    return {"completed_at":datetime.now(timezone.utc).isoformat(),"min_score":min_score,
            "n_tickers":len(targets),"baseline":baseline,"overlay":overlay,"comparison":comparison}


# ★ 新增：2026-09-26——稽核報告中長期項目「因子/評分消融分析」。過去只知道
# check_multi_timeframe_tw() 有 EMA排列/半年線突破/RSI/MACD/量增/ADX加成/
# 週線逆勢懲罰 共7項會影響分數，但從來沒有量化過「拿掉某一項，勝率/報酬
# 到底會不會變差、變好多少」——換句話說，不知道這7項裡哪些是真的有貢獻的
# 訊號、哪些只是加了分數卻沒有實際預測力（甚至可能是雜訊）。做法：先用
# 「全部因子都開啟」（=目前實盤真正在用的邏輯，等同 baseline）跑一次全市場
# 回測，再逐一把每個因子丟進 signal_engine.check_multi_timeframe_tw() 的
# disabled_factors 關掉、各自重跑一次回測，比較「拿掉這項之後」勝率/總報酬/
# Sharpe 跟 baseline 的差異——差異越大（拿掉後表現變差越多），代表這項因子
# 的邊際貢獻越高；如果拿掉某項之後表現反而變好或幾乎不變，代表這項因子目前
# 的加分規則可能沒有實際預測力，值得之後重新檢視或調整權重。
# 注意：因為是「開/關同一個因子共8輪全市場回測」，執行時間約為單次
# run_full_backtest_tw 的 8 倍，一定會超過 gunicorn 逾時，app.py 比照
# full_backtest/compare_backtest 用背景執行緒＋輪詢進度處理。
def run_factor_ablation_tw(tickers=None, min_score=65.0, progress_cb=None) -> Dict:
    from stock_universe import get_tw50_components
    from signal_engine import FACTOR_KEYS
    targets,_empty=_resolve_targets(tickers)          # B03：只有 None 才用預設清單
    if _empty: return _empty
    n_stages=len(FACTOR_KEYS)+1
    def _cb(stage_idx, stage_label):
        def _inner(done,total,ticker):
            if progress_cb: progress_cb(stage_idx,n_stages,f"[{stage_label}] {ticker} ({done}/{total})")
        return _inner
    logger.info(f"[BT-ABLATION] 開始因子消融分析，共 {len(targets)} 檔 × {n_stages} 輪（baseline + {len(FACTOR_KEYS)} 個因子逐一關閉）")
    baseline=run_full_backtest_tw(targets,min_score=min_score,progress_cb=_cb(0,"baseline 全因子開啟"))
    factor_results={}
    for i,factor in enumerate(FACTOR_KEYS):
        r=run_full_backtest_tw(targets,min_score=min_score,progress_cb=_cb(i+1,f"關閉「{factor}」"),
                                disabled_factors={factor})
        factor_results[factor]=r
    def _delta(a,b): return round(b-a,2) if a is not None and b is not None else None   # F-09②：平均夏普可能無法定義
    factor_zh={"ema":"EMA排列","trend200":"半年線突破","rsi":"RSI區間","macd":"MACD動能",
               "volume":"成交量確認","adx":"ADX趨勢強度加成","weekly":"週線逆勢懲罰"}
    ablation_table=[]
    base_wr=_decided_wr(baseline); base_sharpe=baseline.get("avg_sharpe",0)
    base_ret=baseline.get("avg_return_pct",0); base_n=baseline.get("n_trades_total",0)
    for factor in FACTOR_KEYS:
        r=factor_results[factor]
        wr=_decided_wr(r); sharpe=r.get("avg_sharpe",0); ret=r.get("avg_return_pct",0)
        _cs=_common_sample(baseline,r,list(targets))
        ablation_table.append({
            "factor":factor,"factor_zh":factor_zh.get(factor,factor),
            "n_common":_cs["n"],"win_rate_delta_common":_cs["win_rate_delta"],
            "only_baseline":_cs["only_before"],"only_without":_cs["only_after"],"missing":_cs["missing"],
            "avg_return_pct_delta_common":_cs["avg_return_pct_delta"],"avg_sharpe_delta_common":_cs["avg_sharpe_delta"],
            "win_rate_without":wr,"win_rate_delta_if_removed":_delta(base_wr,wr),
            "avg_sharpe_without":sharpe,"avg_sharpe_delta_if_removed":_delta(base_sharpe,sharpe),
            "avg_return_pct_without":ret,"avg_return_pct_delta_if_removed":_delta(base_ret,ret),
            "n_trades_without":r.get("n_trades_total",0),
            "interpretation":("沒有分出勝負的交易，無法比較" if wr is None or base_wr is None else
                              "移除後表現變差，此因子有正貢獻（只比勝率差，未檢定）" if wr<base_wr
                               else "移除後表現變好或持平，此因子目前的加分規則可能沒有實際預測力，建議重新檢視（只比勝率差，未檢定）"),
        })
    ablation_table.sort(key=lambda x:(x["win_rate_delta_if_removed"] is None,x["win_rate_delta_if_removed"] or 0))
    return {"completed_at":datetime.now(timezone.utc).isoformat(),"min_score":min_score,"n_tickers":len(targets),
            "baseline":{"win_rate":base_wr,"avg_sharpe":base_sharpe,"avg_return_pct":base_ret,"n_trades_total":base_n},
            "baseline_coverage":baseline.get("coverage"),
            "ablation_table":ablation_table,
            "note":("每一列代表「把這個因子關掉之後」重跑全市場回測的結果，win_rate_delta_if_removed 等"
                    "欄位＝關閉後減去 baseline 的數值，負值代表關掉後表現變差（該因子有貢獻），正值或接近0"
                    "代表關掉後表現持平甚至變好（該因子目前可能沒有實際預測力）；任一側沒有分出勝負的交易時為空值，不比較。此分析只消融評分因子本身，"
                    "不涉及總經加權/基本面過濾（那兩項見 run_comparison_backtest_tw）。差值沒有信賴區間，也沒有做顯著性檢定，幾個百分點的差可能只是運氣。")}


# ★ 新增：2026-09-26——稽核報告中長期項目「真正的分批出場回測邏輯」。系統
# 每次推播訊號都明確跟使用者說 exit_plan="各1/3分批出場"（見 calc_take_profits_tw），
# 但過去所有回測（backtest_symbol_tw/walk_forward_backtest_tw）跟實際的
# /fill 損益追蹤，都是「單一出場價」模型：不管訊號寫的是分批出場，回測跟
# 統計上都是「碰到 SL 就全部出場算輸，碰到 TP1 或 TP2（先碰到哪個就算哪個）
# 就全部出場算贏」，2026-09-16 的稽核已經誠實揭露過這個落差（見 telegram_bot.py
# 的揭露文字），但從未真正實作過分批出場的回測，所以顯示給使用者的勝率/
# 總報酬其實都不是「如果真的照建議分批出場」會得到的數字。
# 這裡新增一套真正逐段模擬的回測：
#   - 部位依約 1/3、1/3、1/3（股數無法整除3時，餘數併入第三段）分成三段。
#   - 價格碰到 TP1：出清第一段，剩餘部位停損移到「保本價」(=進場價)，之後
#     即使反轉也不會讓已經到手的第一段獲利被侵蝕成整體虧損。
#   - 價格碰到 TP2：出清第二段，剩餘（第三段）停損進一步移到 TP1（鎖住
#     第一、二段+部分第三段的獲利）。
#   - 價格碰到 TP3：出清最後一段，部位完全平倉。
#   - 若當下停損價（原始SL，或移動後的保本價/TP1）被觸發，剩餘尚未出清的
#     股數全部依當下停損價出場。
#   - 同一天K棒的高低點若橫跨多段目標（日K圖無法得知盤中真實觸價順序），
#     依序由近到遠檢查（跟本檔案其他函式對「同一根K棒內SL/TP先後」的既有
#     簡化假設一致，不是這裡才新發明的方法論）。
# 進場邏輯（訊號產生/停損停利計算/部位大小）完全複用跟實盤同一套
# check_multi_timeframe_tw／calc_stop_loss_tw／calc_take_profits_tw／
# calc_position_size，只有出場模擬邏輯不同，避免出現「回測用另一套進場
# 判斷」的老問題。
def backtest_symbol_tw_partial(ticker, initial_balance=None, min_score=None,
                                use_macro_overlay=False, use_fundamentals_filter=False, pit_universe=None) -> Dict:
    from data_fetcher   import fetch_ohlcv
    from signal_engine  import check_multi_timeframe_tw, calc_stop_loss_tw, calc_take_profits_tw, calc_position_size
    min_score = min_score if min_score is not None else THRESH["min_score"]
    balance=initial_balance or ACCOUNT_BALANCE_TWD
    data=fetch_ohlcv(ticker,"daily")
    _n0=len((data or {}).get("closes") or [])
    if not data or _n0<131:                         # S08：同 backtest_symbol_tw，少於 131 根沒有決策日
        return {"error":f"{ticker} 歷史數據不足（需 131 根日線才有第一個決策日，實際 {_n0} 根）",
                "status":"insufficient","ticker":ticker,"n_bars":_n0,"required_bars":131,"result_schema":RESULT_SCHEMA}
    closes=data["closes"]; highs=data["highs"]; lows=data["lows"]; opens=data["opens"]; volumes=data["volumes"]
    dates=data.get("dates",[])
    weekly_raw=fetch_ohlcv(ticker,"weekly")
    w_dates  =weekly_raw.get("dates",[])   if weekly_raw else []
    w_closes =weekly_raw.get("closes",[])  if weekly_raw else []
    w_highs  =weekly_raw.get("highs",[])   if weekly_raw else []
    w_lows   =weekly_raw.get("lows",[])    if weekly_raw else []
    w_opens  =weekly_raw.get("opens",[])   if weekly_raw else []
    w_volumes=weekly_raw.get("volumes",[]) if weekly_raw else []
    def _weekly_asof(day_date):
        # ★ 修正：2026-09-29——跟backtest_symbol_tw()裡同名函式同一個修正：
        # 排除day_date當天所屬、可能還沒走完的那一根週線K棒，避免look-ahead
        # bias（完整理由見backtest_symbol_tw()裡_weekly_asof()的docstring）。2026-12-20（S12）：共用 _weekly_asof_slice。
        return _weekly_asof_slice(weekly_raw, day_date)
    try:
        from stock_universe import get_stock_info
        info=get_stock_info(ticker); size_cat=info.get("size_cat","中型股") if info else "中型股"
    except Exception:
        info=None; size_cat="中型股"
    fund_sector=(info or {}).get("sector")   # STRAT-1203-FINGROWTH：金融保險業不套月營收門檻
    n=len(closes); LOOKBACK=130; trades=[]; equity=[balance]; open_trade=None
    twii_chg_map=_fetch_twii_change_map() if use_macro_overlay else {}
    margin_chg_map=_fetch_margin_chg_map() if use_macro_overlay else {}
    fund_code=ticker.split(".")[0] if use_fundamentals_filter else None
    _mkeys={"twii":sorted(twii_chg_map or {}),"margin":sorted(margin_chg_map or {})}; _mstats={}
    entry_rej={}; last_px=None; _fstats={}
    if use_fundamentals_filter:
        from fundamentals import check_fundamental_hard_filter_asof
    logger.info(f"[BT-PARTIAL] {ticker} 開始分批出場回測，共 {n} 根日線，size_cat={size_cat}")
    import execution
    EXPIRE_DAYS=_bt_expire_days()
    def _bar(i):
        return {"bar_date":dates[i] if i<len(dates) else "","open":opens[i] if i<len(opens) else None,
                "high":highs[i],"low":lows[i],"close":closes[i]}
    def _record(i):
        nonlocal open_trade
        d=open_trade["direction"]
        legs=[{"stage":l["stage"],"price":l["price"],"shares":l["shares"],"pnl_twd":l["pnl"]} for l in open_trade["pos"].legs]
        total_pnl=sum(l["pnl_twd"] for l in legs)
        trades.append({"ticker":ticker,"direction":d,"entry":open_trade["fill_price"],
                        "result":"+".join(l["stage"] for l in legs) or "flat","pnl_twd":total_pnl,
                        "shares":open_trade["shares_total"],
                        "pnl_pct":round(total_pnl/max(balance-total_pnl,1)*100,2),
                        "return_pre_exit_pct":_ret_pct(total_pnl,balance-total_pnl),
                        "return_on_notional_pct":_ret_pct(total_pnl,open_trade["fill_price"]*open_trade["shares_total"]),
                        **_bt_timing(dates,open_trade["sig_bar"],open_trade["bar"]),
                        **({"terminal_valued":True,"estimated":legs[-1].get("estimated") or "data_end"} if open_trade.get("terminal") else {}),
                        "score":open_trade.get("score",0),"legs":legs,
                        "n_legs_hit":sum(1 for l in legs if l["stage"] in ("tp1","tp2","tp3")),
                        "bar_in":open_trade["bar"],"bar_out":i,"hold_days":i-open_trade["bar"]})
        open_trade=None
    def _step(i):
        """餵一根 K 棒給分批狀態機；各腿損益即時入帳，出清即記一筆交易。回傳是否已出清。"""
        nonlocal balance
        for leg in open_trade["pos"].on_bar(_bar(i)):
            balance+=leg["pnl"]
        if open_trade["pos"].remaining<=0:
            _record(i); return True
        return False
    for i in range(LOOKBACK,n):
        wd={"closes":closes[:i],"highs":highs[:i],"lows":lows[:i],"opens":opens[:i],"volumes":volumes[:i]}
        day_date=dates[i] if i<len(dates) else None
        sig_date=dates[i-1] if 0<=i-1<len(dates) else None
        price=closes[i]
        plan_px,fill_px=_bt_entry_prices(closes,opens,i)
        just_exited=_step(i) if open_trade else False
        if (open_trade is None and not just_exited and plan_px is not None
                and _pit_ok(pit_universe,ticker,dates[i-1] if i-1<len(dates) else None)):
            tf_data_bt={"daily":wd}
            w_slice=_weekly_asof(day_date)
            if w_slice: tf_data_bt["weekly"]=w_slice
            mtf=check_multi_timeframe_tw(tf_data_bt)
            direction=mtf.get("direction","none")
            fund_blocked=False
            if direction!="none" and use_fundamentals_filter and sig_date:
                # 2026-12-20（S12）：以訊號日收盤後的法定期限判斷月營收可用（同單股版）
                fund_chk=check_fundamental_hard_filter_asof(fund_code, sig_date, sector=fund_sector)
                _fund_asof_count(_fstats, fund_chk, day_date)
                fund_blocked=fund_chk.get("blocked", False)
            if direction!="none" and not fund_blocked:
                score=mtf.get("score",0)
                if use_macro_overlay:
                    # 2026-12-20（S01）：只用決策前已收盤（訊號日）的資料
                    macro_adj=_macro_score_adj_asof(day_date, sig_date, twii_chg_map, margin_chg_map, _mkeys, _mstats)
                    if macro_adj: score=max(0,score+macro_adj)
                if not _champion_gate(direction, score, mtf):
                    score=-1                      # 不符現行 Champion 的方向層級規則：不進場
                if score>=min_score:
                    adx_val=mtf.get("adx_value",0)
                    if adx_val>=THRESH["min_adx"]:
                        vol_ratio=mtf.get("vol_ratio",1.0)
                        if not(vol_ratio<THRESH["min_vol_ratio"] and score<75):
                            daily_ind=mtf.get("entry_indicators",{})
                            atr=daily_ind.get("atr",{}).get("value",0) or plan_px*0.02
                            if atr:
                                low_5d=min(lows[max(0,i-5):i]) if i>=5 else None
                                high_5d=max(highs[max(0,i-5):i]) if i>=5 else None
                                _sz,_vl=_asof_size(closes,volumes,i,size_cat)     # 訊號日當時的規模與均量（不用現值）
                                sl=calc_stop_loss_tw(direction,plan_px,atr,daily_ind,_sz,low_5d,high_5d)
                                tp_info=calc_take_profits_tw(direction,plan_px,sl,_sz)
                                # ★ 修正：2026-09-26——同 backtest_symbol_tw() 補上的兩項，跟實盤
                                # generate_signal_tw() 對齊：停損距離>12%（追高過濾）就跳過；
                                # calc_position_size() 補上 avg_volume_lots 流動性上限。
                                sl_dist_pct=abs(plan_px-sl)/plan_px*100 if plan_px else 0
                                if tp_info["rr1"]>=THRESH["min_rr"] and sl_dist_pct<=12:
                                    pos=calc_position_size(plan_px,sl,balance=balance,size_cat=_sz,avg_volume_lots=_vl,code=ticker)
                                    shares_total=pos["shares"]
                                    _okf,_why=_bt_entry_check(direction,fill_px,sl,tp_info["tp1"],_bar(i),plan_px)
                                    if shares_total>0 and not _okf:
                                        entry_rej[_why]=entry_rej.get(_why,0)+1
                                    if shares_total>0 and _okf:
                                        # 與正式推播、組合回測同一個分批狀態機（TP1/TP2/TP3 各 1/3、移動停損、
                                        # 跳空以開盤成交、到期窗）；部位太小無法分三段時自然退化為 TP3 單段。
                                        open_trade={"direction":direction,"fill_price":fill_px,"score":score,
                                                    "shares_total":shares_total,"bar":i,"sig_bar":i-1,
                                                    "pos":execution.StagedPosition(
                                                        fill_px,sl,tp_info["tp1"],tp_info["tp2"],tp_info["tp3"],
                                                        direction,shares_total,
                                                        dates[i-1] if i-1<len(dates) else "",_pnl_for(ticker),EXPIRE_DAYS,
                                                        prev_close=plan_px,borrow_start=dates[i] if i<len(dates) else None)}
                                        _step(i)              # 進場當日即納入出場判定
        if _fin(price) and price>0: last_px=price          # S03／S07：缺價沿用最近有效收盤
        if open_trade:
            _mk=last_px if last_px is not None else open_trade["fill_price"]
            unreal=calc_tw_pnl(open_trade["fill_price"],_mk,open_trade["direction"],open_trade["pos"].remaining,days_held=_held_days(dates,open_trade["bar"],i),code=ticker,**_tax_days(dates,open_trade["bar"],i),order_shares=open_trade["shares_total"])
            equity.append(balance+unreal)
        else:
            equity.append(balance)
    if open_trade:
        # 2026-12-20（S03／S10）：期末估值（以最後有效收盤、估值日＝最後一根），標 terminal_valued，不算已成交
        _mk=last_px if last_px is not None else open_trade["fill_price"]
        _locked=bool(getattr(open_trade["pos"],"last_bar_locked",False))
        leg=open_trade["pos"].force_close({"bar_date":dates[n-1] if n-1<len(dates) else "","open":_mk,"high":_mk,"low":_mk,"close":_mk},
                                          stage="forced_close",estimated="locked" if _locked else "data_end")
        if leg: balance+=leg["pnl"]
        open_trade["terminal"]=True
        _record(n-1)
    # ★ F-09②：權益曲線第一點＝第一個可交易 K 棒（第 LOOKBACK 根）之前的起始資金，之後每根一點；
    # 基準日＝第 LOOKBACK 根日期的前一個市場交易日（見 _with_base_day）
    _eq_dates=_with_base_day(dates[LOOKBACK:n]) if len(dates or [])>=n>LOOKBACK else None
    metrics=calc_performance_metrics(equity,trades,dates=_eq_dates)
    wins=[t for t in trades if t["pnl_twd"]>0]
    losses=[t for t in trades if t["pnl_twd"]<=0]
    init_bal=initial_balance or ACCOUNT_BALANCE_TWD
    full3_exits=[t for t in trades if t.get("n_legs_hit",0)==3]
    return {"ticker":ticker,"n_bars":n,"n_trades":len(trades),"n_wins":len(wins),"n_losses":len(losses),
            "status":"ok" if trades else "no_signal",
            **_net_outcome_stats(trades),**_target_hit_stats(trades,_hit_by_legs),
            "win_rate_basis":"舊口徑：整筆淨損益>0 為勝、分母含期末估值；扣費淨勝（不含期末估值）見 net_win_rate",
            "metrics_version":METRICS_VERSION,"result_schema":RESULT_SCHEMA,"entry_rejections":entry_rej,
            "macro_asof":_macro_asof_report(_mstats,use_macro_overlay),
            "fundamentals_asof_note":FUNDAMENTALS_ASOF_NOTE if use_fundamentals_filter else None,
            "fundamentals_asof":_fund_asof_report(_fstats,use_fundamentals_filter),
            "win_rate":round(len(wins)/max(len(trades),1)*100,1),
            "total_pnl_twd":round(sum(t["pnl_twd"] for t in trades),0),
            "initial_balance":init_bal,"final_balance":round(balance,0),
            "return_pct":round((balance-init_bal)/init_bal*100,2),
            "avg_hold_days":round(sum(t.get("hold_days",0) for t in trades)/max(len(trades),1),1),
            "sharpe":metrics.get("sharpe",0),"max_drawdown":metrics.get("max_drawdown",0),
            "calmar":metrics.get("calmar",0),"annual_return":metrics.get("annual_return",0),
            "max_consec_loss":metrics.get("max_consec_loss",0),
            "n_trades_full3_exit":len(full3_exits),
            "pct_trades_full3_exit":round(len(full3_exits)/max(len(trades),1)*100,1),
            "equity_curve":equity,"equity_dates":_eq_dates,"trades":trades[-30:],"min_score_used":min_score,
            **bt_compare.extras([(_eq_dates,equity)],trades),          # 12/31 B7：同期 0050 與績效區間，只加欄位
            "grade":metrics.get("sharpe_grade","—"),"dd_grade":metrics.get("dd_grade","—"),
            "metrics_valid":bool(metrics.get("valid")),"undefined_metrics":_undefined_metrics(metrics),"metrics_basis":metrics.get("basis"),
            "method":"partial_exit_thirds_breakeven_trail",
            "entry_model":"訊號日收盤定錨計畫價位、隔日開盤成交","expire_days":EXPIRE_DAYS,
            "exit_model":"staged","sim_version":execution.STAGED_SIM_VERSION,"universe_pit":_pit_label(pit_universe),
            "completed_at":datetime.now(timezone.utc).isoformat()}

def run_full_backtest_tw_partial(tickers=None, min_score=65.0, progress_cb=None) -> Dict:
    from stock_universe import get_tw50_components
    targets,_empty=_resolve_targets(tickers)          # B03
    if _empty: return _empty
    results=[]; cov=_cov_new(len(targets))
    for idx,ticker in enumerate(targets):
        try:
            r=backtest_symbol_tw_partial(ticker,min_score=min_score,pit_universe=getattr(targets,"pit",None))
            _st,_why=_single_status(r); _cov_add(cov,ticker,_st,_why)
            if _st in ("ok","no_signal"): results.append(r)
            if progress_cb:
                try: progress_cb(idx+1,len(targets),ticker)
                except Exception: pass
            time.sleep(1.0)
        except Exception as e:
            logger.error(f"[BT-PARTIAL] {ticker} 失敗: {e}")
            _cov_add(cov,ticker,"failed",f"執行失敗：{str(e)[:200]}")
    # F-09②：夏普值無法定義（例如樣本期間不足）的排最後，不以 0 參與排序與平均
    results.sort(key=lambda x:(_sharpe_defined(x),x.get("sharpe",0)),reverse=True)
    n_trades_total=sum(r.get("n_trades",0) for r in results)
    n_wins_total=sum(r.get("n_wins",0) for r in results)
    overall_win_rate=round(n_wins_total/max(n_trades_total,1)*100,1)
    _sd=[r.get("sharpe",0) for r in results if _sharpe_defined(r)]
    avg_sharpe=round(sum(_sd)/len(_sd),2) if _sd else None
    avg_return_pct=round(sum(r.get("return_pct",0) for r in results)/max(len(results),1),2)
    _cmp=_full_extras(results)
    pct_full3=round(sum(r.get("n_trades_full3_exit",0) for r in results)/max(n_trades_total,1)*100,1)
    return {"total":len(results),"completed_at":datetime.now(timezone.utc).isoformat(),
            "coverage":cov,"metrics_version":METRICS_VERSION,"result_schema":RESULT_SCHEMA,**_sum_net_stats(results),
            "method":"partial_exit_thirds_breakeven_trail",
            "overall_win_rate":overall_win_rate,"n_trades_total":n_trades_total,
            "avg_sharpe":avg_sharpe,"avg_return_pct":avg_return_pct,**_cmp,
            "avg_sharpe_basis":"defined_only","metrics_basis":_perf_basis(),   # F-09②：本筆結果的績效口徑（舊結果沒有這兩欄）
            "pct_trades_full3_exit":pct_full3,
            "note":("每筆交易依訊號公告的「各1/3分批出場」計畫實際模擬：第一段碰TP1出清＋停損移保本，"
                    "第二段碰TP2出清＋停損移至TP1，第三段碰TP3出清或被移動後的停損打到。win_rate 定義"
                    "為「整筆交易（三段加總）淨損益是否為正」，不是「有沒有碰到任一個TP」。可與"
                    "run_full_backtest_tw()（單一出場價模型）的結果對照，量化過去「各1/3分批出場」"
                    "文案跟實際回報數字之間的落差。"),
            "leaderboard":[{"ticker":r["ticker"],"win_rate":r["win_rate"],"sharpe":r["sharpe"],"undefined_metrics":_undefined_metrics_of(r),"sharpe_undefined_reason":_sharpe_reason_of(r),
                            "max_drawdown":r["max_drawdown"],"total_pnl_twd":r["total_pnl_twd"],
                            "return_pct":r["return_pct"],"grade":r["grade"],"n_trades":r["n_trades"],
                            "n_wins":r.get("n_wins"),"n_losses":r.get("n_losses"),
                            "pct_trades_full3_exit":r.get("pct_trades_full3_exit",0)} for r in results],
            "details":results}


# ★ 新增：2026-09-28——item 3（walk-forward/OOS 驗證放空分層閘門，ChatGPT/
# Perplexity 第二輪都建議「先驗證新閘門有沒有效，再動 alpha_score」）。這裡
# 用「有沒有套用 Layer1 Market Regime Gate + Layer2 ADX方向確認」跑兩輪全市場
# 回測（use_short_gates=False 當「舊邏輯」基準，True 當「新閘門」），只聚焦
# 放空方向的統計差異——因為這兩層閘門只影響放空訊號的產生，做多完全不受
# 影響（by_direction["buy"] 兩輪理論上應該一致，這裡也一併回傳方便交叉核對）。
# 這是「樣本外」的意義：新閘門本身是2026-09-28才上線的邏輯，過去實際交易
# 從未真的套用過，這裡用過去(TW50, 近1年)歷史資料重放，是它第一次被拿真實
# 歷史資料檢驗，不是「調參數去擬合看過的資料」那種樣本內過擬合。
def run_short_gate_validation_tw(tickers=None, min_score=65.0, progress_cb=None) -> Dict:
    from stock_universe import get_tw50_components
    targets,_empty=_resolve_targets(tickers)          # B03：只有 None 才用預設清單
    if _empty: return _empty
    def _cb_baseline(done,total,ticker):
        if progress_cb: progress_cb(done,total*2,f"[舊邏輯/無分層閘門] {ticker}")
    def _cb_gated(done,total,ticker):
        if progress_cb: progress_cb(total+done,total*2,f"[新閘門/Regime+ADX方向] {ticker}")
    # short_research=True：放空已停發正式訊號，但這個工具的目的就是比較放空關卡，仍須看放空的假想結果
    baseline=run_full_backtest_tw(targets,min_score=min_score,progress_cb=_cb_baseline,use_short_gates=False,short_research=True)
    gated   =run_full_backtest_tw(targets,min_score=min_score,progress_cb=_cb_gated,   use_short_gates=True,short_research=True)
    b_sell=baseline.get("by_direction_aggregate",{}).get("sell",{})
    g_sell=gated.get("by_direction_aggregate",{}).get("sell",{})
    b_buy=baseline.get("by_direction_aggregate",{}).get("buy",{})
    g_buy=gated.get("by_direction_aggregate",{}).get("buy",{})
    def _delta(a,b): return round(b-a,2) if a is not None and b is not None else None   # F-09②：平均夏普可能無法定義
    comparison={
        "sell_n_trades_before":b_sell.get("n_trades",0),
        "sell_n_trades_after":g_sell.get("n_trades",0),
        "sell_win_rate_before":b_sell.get("win_rate",0),
        "sell_win_rate_after":g_sell.get("win_rate",0),
        "sell_win_rate_delta":_delta(b_sell.get("win_rate",0),g_sell.get("win_rate",0)),
        "sell_total_pnl_before":b_sell.get("total_pnl_twd",0),
        "sell_total_pnl_after":g_sell.get("total_pnl_twd",0),
        "sell_avg_pnl_before":b_sell.get("avg_pnl_twd",0),
        "sell_avg_pnl_after":g_sell.get("avg_pnl_twd",0),
        "buy_unaffected_check":{
            "n_trades_before":b_buy.get("n_trades",0),"n_trades_after":g_buy.get("n_trades",0),
            "win_rate_before":b_buy.get("win_rate",0),"win_rate_after":g_buy.get("win_rate",0),
            "note":"★ 修正：2026-09-29——原本這裡寫「理論上應該完全一致，不一致代表bug」是錯的：backtest_symbol_tw() 同一檔股票同一時間只能有一筆 open_trade（單一倉位槽），放空閘門攔掉一筆原本會開倉的sell訊號時，那個時間點的倉位槽是空的，可能被「原本因為槽被那筆sell佔用而進不去」的後續buy訊號填補，所以做多筆數前後不一致是這個單倉位模型的正常結果，不是bug。真正該檢查程式邏輯的情況，是這個差異大到不合理（例如相差好幾倍），或方向明顯說不通。",
        },
        "interpretation":(
            "sell_n_trades大幅下降、sell_win_rate上升＝閘門有效過濾掉了低品質放空訊號（用「少做但做對」換勝率，"
            "符合原本設計動機：解決舊邏輯用單日情緒當唯一開關、ADX不分方向誤放行「強勢多頭」當放空訊號的問題）。"
            "若sell_n_trades掉到個位數甚至0，代表閘門在近1年台灣50這個樣本裡幾乎不曾同時滿足（大盤中期偏空+"
            "週線偏空+ADX方向偏空），這本身也是有意義的結果——不是bug，是「近1年台灣50很少出現這種空頭條件」，"
            "跟目前/api/state看到的大盤multi-month上升趨勢（bullish regime）互相印證。"
        ),
        "scope_note":(
            "只套用 Layer1(大盤regime)/Layer2(週線+ADX方向)兩層硬性閘門，Layer1次要保護"
            "(SHORT_MAX_SENTIMENT單日情緒)因為沒有歷史逐日情緒分數可回填，這裡未套用"
            "（不當成通過），理由跟 run_comparison_backtest_tw() 對外資買賣超的處理原則一致。"
        ),
        # ★ 2026-12-20（外部審查 S09）：上面 sell_* 是兩輪各自的全樣本（一邊失敗的標的只少在那一邊）；
        # 共同樣本只用兩側都有效的標的，另列兩側可用集合、缺失原因與原始覆蓋率
        "common_sample":_common_sample(baseline,gated,list(targets)),
    }
    return {"completed_at":datetime.now(timezone.utc).isoformat(),"min_score":min_score,
            "n_tickers":len(targets),"baseline":baseline,"gated":gated,"comparison":comparison}


# ★ 新增：2026-09-29——run_short_gate_validation_tw() 的樣本被 production
# fetch_ohlcv() 綁死在近1年（見上方 _fetch_long_history_tw() 說明），近1年
# 幾乎全程是大盤 bullish regime，「放空筆數 28→0」沒辦法回答「這是閘門真的
# 在空頭有效，還是近1年根本沒出現過閘門會放行的空頭條件」。這裡改用
# _fetch_long_history_tw() 抓長期歷史（預設 period="max"），把回測資料截到
# period_end 為止（避免用區間之後的未來價格強制平倉），只把「新開倉」限制
# 在 [period_start, period_end] 這段指定期間（date_start 之前的資料仍保留、
# 只用來讓 LOOKBACK=130 根日K的暖身期跟週線 _weekly_asof() 有足夠歷史可看，
# 不會被誤用來開倉——見 backtest_symbol_tw() 的 date_start 說明），藉此驗證
# 閘門在真實指定期間（例如2022年台股實際空頭）的表現。
# 為了不對 yfinance 重複發出請求，每檔股票的長期歷史只抓一次（daily+weekly），
# 同一份（已截斷的）資料同時餵給 baseline（use_short_gates=False）跟
# gated（use_short_gates=True）兩輪回測。
def run_short_gate_validation_tw_period(tickers=None, min_score=65.0, period_start="2022-01-01",
                                         period_end="2022-12-31", history_period="max",
                                         progress_cb=None) -> Dict:
    from stock_universe import get_tw50_components
    targets, _empty = _resolve_targets(tickers, start=period_start, end=period_end)   # B03
    if _empty:
        return _empty
    baseline_results = []
    gated_results = []
    skipped = []
    total = len(targets)
    # ★ 2026-12-20（外部審查 S09）：兩側各自記覆蓋率（狀態＋原因），共同樣本只用兩側都有效的標的
    cov_b, cov_g = _cov_new(total), _cov_new(total)
    ok_b, ok_g = [], []

    def _side_add(cov, ok, ticker, r):
        st, why = _single_status(r)
        _cov_add(cov, ticker, st, why)
        if st in ("ok", "no_signal"):
            ok.append(r)

    def _skip_both(ticker, reason, status="skipped"):
        skipped.append({"ticker": ticker, "reason": reason})
        _cov_add(cov_b, ticker, status, reason); _cov_add(cov_g, ticker, status, reason)
    for idx, ticker in enumerate(targets):
        try:
            daily_long = _fetch_long_history_tw(ticker, "daily", history_period)
            weekly_long = _fetch_long_history_tw(ticker, "weekly", history_period)
            daily_trunc = _truncate_ohlcv_to_date(daily_long, period_end)
            weekly_trunc = _truncate_ohlcv_to_date(weekly_long, period_end)
            if not daily_trunc or len(daily_trunc.get("closes", [])) < 60:
                _skip_both(ticker, "長期歷史資料不足（可能是2022年之後才掛牌，或yfinance抓不到）")
                continue
            # 暖身期檢查：period_start 之前至少要有 LOOKBACK(130) 根日K可用，
            # 否則 period_start 一開始的進場判斷會用到不足130根的殘缺指標，
            # 跟 backtest_symbol_tw() 其他呼叫路徑的資料完整度不一致。
            dates_before_start = [d for d in daily_trunc.get("dates", []) if d < period_start]
            if len(dates_before_start) < 130:
                _skip_both(ticker, f"{period_start} 之前可用日K只有 {len(dates_before_start)} 根（需≥130根暖身），略過此檔避免指標失真")
                continue
            r_base = backtest_symbol_tw(ticker, min_score=min_score, use_short_gates=False, short_research=True,
                                         daily_override=daily_trunc, weekly_override=weekly_trunc, date_start=period_start,
                                         pit_universe=getattr(targets,"pit",None))
            r_gate = backtest_symbol_tw(ticker, min_score=min_score, use_short_gates=True, short_research=True,
                                         daily_override=daily_trunc, weekly_override=weekly_trunc, date_start=period_start,
                                         pit_universe=getattr(targets,"pit",None))
            if "error" not in r_base: baseline_results.append(r_base)
            if "error" not in r_gate: gated_results.append(r_gate)
            _side_add(cov_b, ok_b, ticker, r_base); _side_add(cov_g, ok_g, ticker, r_gate)
        except Exception as e:
            logger.error(f"[BT-BEAR] {ticker} 失敗: {e}")
            _skip_both(ticker, f"執行失敗: {e}", status="failed")
        if progress_cb:
            try: progress_cb(idx + 1, total, ticker)
            except Exception: pass
        time.sleep(0.3)

    b_agg = _agg_by_direction(baseline_results)
    g_agg = _agg_by_direction(gated_results)
    b_sell = b_agg["sell"]; g_sell = g_agg["sell"]
    b_buy = b_agg["buy"]; g_buy = g_agg["buy"]

    def _delta(a, b): return round(b - a, 2)

    comparison = {
        "sell_n_trades_before": b_sell["n_trades"], "sell_n_trades_after": g_sell["n_trades"],
        "sell_win_rate_before": b_sell["win_rate"], "sell_win_rate_after": g_sell["win_rate"],
        "sell_win_rate_delta": _delta(b_sell["win_rate"], g_sell["win_rate"]),
        "sell_total_pnl_before": b_sell["total_pnl_twd"], "sell_total_pnl_after": g_sell["total_pnl_twd"],
        "buy_unaffected_check": {
            "n_trades_before": b_buy["n_trades"], "n_trades_after": g_buy["n_trades"],
            "win_rate_before": b_buy["win_rate"], "win_rate_after": g_buy["win_rate"],
            "note": "★ 修正：2026-09-29——原本這裡寫「理論上應該完全一致，不一致代表bug」是錯的：backtest_symbol_tw() 同一檔股票同一時間只能有一筆 open_trade（單一倉位槽），放空閘門攔掉一筆原本會開倉的sell訊號時，那個時間點的倉位槽是空的，可能被「原本因為槽被那筆sell佔用而進不去」的後續buy訊號填補，所以做多筆數前後不一致是這個單倉位模型的正常結果，不是bug。真正該檢查程式邏輯的情況，是這個差異大到不合理（例如相差好幾倍），或方向明顯說不通。",
        },
        "interpretation": (
            f"這是指定期間（{period_start}～{period_end}）而非近1年的驗證，用意是檢驗放空分層閘門"
            "在真實空頭條件下的表現，而不是只看「近1年很少出現空頭條件」這個可能混淆結論的樣本。"
            "若這段期間 sell_n_trades_before（舊邏輯）明顯>0 而 sell_n_trades_after（新閘門）仍然是0"
            "或極少，且勝率/損益有改善，代表閘門不是「太嚴格導致什麼都沒測到」，而是真的在區分"
            "好/壞放空訊號；若舊邏輯在這段期間本身交易數也很少，代表台灣50這個範圍在這段期間本身"
            "放空訊號觸發就不多，需要換更長區間或更廣的股票池才能有足夠樣本下結論。"
        ),
        "sample_note": f"共 {len(targets)} 檔目標，{len(baseline_results)} 檔有效回測結果，{len(skipped)} 檔略過（見 skipped_tickers）。",
        # ★ 2026-12-20（外部審查 S09）：sell_* 為兩側各自全樣本；共同樣本只用兩側都有效的標的
        "common_sample": _common_sample({"details": ok_b, "coverage": cov_b}, {"details": ok_g, "coverage": cov_g},
                                        list(targets)),
    }
    return {"completed_at": datetime.now(timezone.utc).isoformat(), "min_score": min_score,
            "period_start": period_start, "period_end": period_end, "history_period": history_period,
            "n_tickers": len(targets), "n_valid": len(baseline_results), "n_valid_gated": len(gated_results),
            "coverage_before": cov_b, "coverage_after": cov_g, "skipped_tickers": skipped,
            "baseline_aggregate": b_agg, "gated_aggregate": g_agg, "comparison": comparison}
