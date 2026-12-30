"""
signal_engine.py — 台股波段訊號引擎 v1.0
波段策略：週線確認趨勢 + 日線找入場 + 三段止盈
"""
import logging, math
from datetime import datetime, timedelta, timezone
from typing import Optional, Dict
from config import (
    SIGNAL_THRESHOLDS as THRESH, SWING_PARAMS,
    CIRCUIT_BREAKER as CB, ACCOUNT_BALANCE_TWD, MAX_SIMULTANEOUS_POSITIONS,
    COMMISSION_RATE, TAX_RATE_SELL, SHARES_PER_LOT, MIN_COMMISSION,
    MAX_RISK_PER_TRADE, ENABLE_SHORT_SIGNALS, SHORT_EXECUTABLE,
    SHORT_SIGNAL_THRESH, SHORT_MAX_SENTIMENT, SHORT_REQUIRE_WEEKLY_BEARISH,
    LONG_SIGNAL_THRESH, LONG_REQUIRE_WEEKLY_BULLISH, LONG_BLOCK_IN_BEARISH_REGIME, LONG_BLOCK_WHEN_REGIME_MISSING,
    EVENT_MATERIAL_NEWS_PENALTY, EVENT_EXDIV_BLOCK_DAYS,
)


def min_score_for(direction) -> float:
    """某方向『發正式訊號』所需的最低最終分數。做多＝max(觀察下限, LONG_SIGNAL_THRESH)；
    其餘沿用觀察下限（放空另有自己的 SHORT_SIGNAL_THRESH 關卡）。分數在排序階段被調整後，
    須以本函式重新過濾，才不會出現「發訊時 76 分、調整後 73 分卻仍發出」的情形。"""
    base = THRESH["min_score"]
    return max(base, LONG_SIGNAL_THRESH["min_score"]) if direction == "buy" else base

logger = logging.getLogger(__name__)

def grade_fields(score):
    """分數 → 評級／建議文字／圖示的單一來源。
    ★ 2026-11-12 策略檢查：評級原本只在 generate_signal_tw 算一次；之後 scanner._filter_and_rank
    還會依籌碼、獲利品質、基本面調整分數，卻沒有重算評級——推播出去的訊號可能分數已掉到 78
    卻仍標「A 強力訊號」。分數最終定案後須以本函式重算（見 scanner._filter_and_rank 結尾）。"""
    grade = "A" if score >= 85 else "B" if score >= 75 else "C"
    return {"grade": grade,
            "action": {"A":"🔥 強力訊號，建議進場","B":"✅ 良好訊號，可以考慮","C":"👀 待觀察，可小量試探"}[grade],
            "emoji_grade": {"A":"🟢","B":"🟡","C":"⚪"}[grade]}


def calc_trade_cost(price, shares, direction, code=None):
    """code：股票代號（決定證交稅率：ETF 0.1%、股票 0.3%）；未給時用股票稅率（保守）。
    ★ 2026-12-31 B5：債券 ETF 停徵期間為 0；賣出日還不知道，以今天（台北）判斷。只影響顯示的來回費稅與損益兩平百分比，
    不進股數、分數與任何門檻。"""
    from config import sell_tax_rate
    today = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d")
    total_value = price * shares
    commission  = max(MIN_COMMISSION, total_value * COMMISSION_RATE)
    tax         = total_value * sell_tax_rate(code, today) if direction == "sell" else 0
    total_cost  = commission + tax
    return {"total_value": round(total_value,0), "commission": round(commission,0),
            "tax": round(tax,0), "total_cost": round(total_cost,0),
            "cost_pct": round(total_cost/total_value*100,3) if total_value else 0}

def calc_position_size(price, stop_loss, balance=None, risk_pct=None, size_cat="中型股", avg_volume_lots=None, code=None):
    # ★ 修正：2026-08-30（第一輪）——投資人回測報告核對數字時發現：舊版「lots = max(1, ...)」不管
    # 風險預算(2%)或單一部位資金上限(30%)換算出來是多少，最少一定強迫買1張。股價較高、或停損距離
    # 較寬的標的（例如當時的 6669.TW），换算下來连0.1張都不到，也照樣被塞進1張，等於這筆交易的實際
    # 風險遠遠超出系統自己設定的2%風控上限。第一輪先把「無條件下限1張」改成「不足1張就直接不進場」，
    # 但這樣又衍生出新問題：台股以「張」(1000股)為最小交易單位的話，像台積電、聯發科、大立光這種
    # 高價股，只要停損距離夠寬，連1張的風險都會超過2%——不是策略選擇不進場，是「張」這個交易單位
    # 本身把這些標的鎖在門外，53檔 TW50+ETF 的回測裡有20檔完全交易不到就是這樣來的。
    # ★ 修正：2026-08-30（第二輪，本次）——改用台股零股(odd-lot)交易的「股」為單位，不再綁定
    # 1000股=1張的整張門檻。風險預算/單一部位上限換算出來多少股，就用多少股（無條件捨去到整股），
    # 換算後不足1股才不進場——這樣「用多少張」不再是進不進得了場的門檻，只有風險預算本身才是。
    # max_shares_map 沿用原本 max_lots_map 的分類上限精神（原本20/10/5/30張），改成等值的股數上限
    # （×1000），確保這層「大型股最多20張」的曝險保護仍然存在，只是允許中間值不必卡在整張邊界。
    # 注意：零股交易本身仍有實務限制（撮合時段/流動性跟整張不同，這裡沒有另外模擬），詳見文件說明。
    # ★ 修正：2026-09-16——稽核時發現 risk_pct 預設值是寫死的字面常數 2.0，跟
    # config.py 的 MAX_RISK_PER_TRADE=0.02 只是「數字剛好相同」，兩者並沒有真的
    # 連在一起——以後如果改 config.py 的風險上限，這裡會完全沒反應，形成一個
    # 「看起來可調、實際上調了沒用」的陷阱。改成直接從 config 讀，兩處數字
    # 保證永遠一致。
    balance  = balance  or ACCOUNT_BALANCE_TWD
    risk_pct = risk_pct or (MAX_RISK_PER_TRADE * 100)
    max_risk = balance * risk_pct / 100
    sl_dist  = abs(price - stop_loss)
    if sl_dist <= 0 or price <= 0:
        return {"shares":0,"risk_twd":0,"risk_pct":0,"position_value":0,"margin_pct":0,"roundtrip_cost":0,"breakeven_pct":0}
    risk_per_share = sl_dist
    raw_shares = max_risk / risk_per_share
    # ★ 修正：2026-10-28——使用者回報持倉追蹤「下單金額加起來超過 50 萬」。查證：單一部位上限
    # 原為資金 30%，同時最多 5 檔＝最多 150% 資金，帳上根本沒有這麼多錢。改成「資金 ÷ 同時持倉
    # 上限」（5 檔＝每檔 20%），5 檔全滿時進場成本合計也不會超過帳戶資金；另外 scanner 發訊號前
    # 還會用 fit_to_cash() 依「實際剩餘現金」再壓一次（處理極高信心例外等超過 5 檔的情況）。
    max_shares_by_cap = (balance / max(1, MAX_SIMULTANEOUS_POSITIONS)) / price
    raw_shares = min(raw_shares, max_shares_by_cap)
    max_shares_map = {"大型股":20000,"中型股":10000,"小型股":5000,"ETF":30000}
    shares = min(max_shares_map.get(size_cat,10000), math.floor(raw_shares))
    # ★ 新增：2026-09-16——ChatGPT在三方交叉比對（Perplexity/ChatGPT/Gemini）中
    # 提出、經評估後採納的建議：部位大小過去只看帳戶風險預算(2%)換算出來的股數，
    # 完全沒檢查這個股數是不是已經佔該股票當日成交量一個不合理的比例——小型股
    # 如果建議部位過大，使用者實際下單可能自己把價格打高/打低，形成自己造成的
    # 滑價，讓風報比在下單當下就被侵蝕。這裡用 stock_universe.py 既有的
    # volume_lots（該股票最近一次品種清單更新時的當日成交張數，是流動性的粗略
    # 代理值，不是嚴格的多日移動平均，之後如果要更精確可以改成真正的多日均量）
    # 把建議部位上限訂在「不超過當日成交量的10%」，這是常見的保守零售/量化
    # 交易實務準則，用來避免自己的委託單造成過大的價格衝擊。只在呼叫端有提供
    # avg_volume_lots 時才套用，沒提供時維持原本行為，不會因為缺這筆資料就
    # 完全算不出部位。
    liquidity_capped = False
    if avg_volume_lots:
        liquidity_cap_shares = math.floor(avg_volume_lots * SHARES_PER_LOT * 0.10)
        if liquidity_cap_shares < shares:
            shares = liquidity_cap_shares
            liquidity_capped = True
    if shares < 1:
        return {"shares":0,"risk_twd":0,"risk_pct":0,"position_value":0,"margin_pct":0,"roundtrip_cost":0,
                "breakeven_pct":0,"liquidity_capped":liquidity_capped}
    position_value = shares * price
    buy_cost  = calc_trade_cost(price, shares, "buy", code)
    sell_cost = calc_trade_cost(price, shares, "sell", code)
    roundtrip = buy_cost["total_cost"] + sell_cost["total_cost"]
    return {
        "shares":         shares,
        "lots":           round(shares / SHARES_PER_LOT, 3),
        "risk_twd":       round(shares * risk_per_share, 0),
        "risk_pct":       round(shares * risk_per_share / balance * 100, 2),
        "position_value": round(position_value, 0),
        "margin_pct":     round(position_value / balance * 100, 1),
        "roundtrip_cost": round(roundtrip, 0),
        "breakeven_pct":  round(roundtrip / position_value * 100, 3) if position_value else 0,
        "liquidity_capped": liquidity_capped,
    }


def resize_position(pos, price, stop_loss, shares, balance=None, code=None):
    """把部位改成指定股數並重算風險／金額／成本欄位（供放空整張化等調整使用）。"""
    balance = balance or ACCOUNT_BALANCE_TWD
    rps = abs(price - stop_loss)
    pv = shares * price
    rt = calc_trade_cost(price, shares, "buy", code)["total_cost"] + calc_trade_cost(price, shares, "sell", code)["total_cost"]
    out = dict(pos)
    out.update({"shares": shares, "lots": round(shares / SHARES_PER_LOT, 3),
                "risk_twd": round(shares * rps, 0), "risk_pct": round(shares * rps / balance * 100, 2),
                "position_value": round(pv, 0), "margin_pct": round(pv / balance * 100, 1),
                "roundtrip_cost": round(rt, 0), "breakeven_pct": round(rt / pv * 100, 3) if pv else 0})
    return out


def short_whole_lots(shares):
    """★ 2026-11-12（Q-P0-07）：放空只能以整張（1,000 股）為單位——零股交易不得融券、不得借券賣出。
    回傳可放空的整張股數（不足 1 張回 0）。原本放空訊號沿用做多的零股部位算法，可能建議
    「放空 200 股」這種現實中無法下單的部位。"""
    try:
        return (int(shares) // SHARES_PER_LOT) * SHARES_PER_LOT
    except Exception:
        return 0


def fit_to_cash(sig, cash, risk_left=None):
    """把訊號的建議股數壓到「剩餘現金」以內（以進場價計），並可同時壓到「組合剩餘風險額度」以內
    （risk_left＝帳戶資金 × MAX_DAILY_RISK − 既有部位風險）。回傳調整後的 sig；放不下 1 股回傳 None。
    進場成本＝股數 × 進場價（未含手續費），確保所有追蹤部位的進場成本合計不超過帳戶資金。"""
    price = sig.get("entry_price") or sig.get("current_price") or 0
    # ★ 2026-11-27（週報 P1-1）：數量或價格無法可信解析時 fail closed（原本原樣放行＝未經資金檢查即發出）。
    import quantity as _q
    _qr = _q.resolve_shares(sig, sig.get("qty_unit_schema") or _q.SCHEMA_ENGINE)
    shares = _qr.shares if _qr.trusted else 0
    if price <= 0 or shares <= 0:
        logger.warning(f"fit_to_cash：[{sig.get('ticker')}] 價格 {price}／數量 {_qr.status} {_qr.reason} 無效，不發")
        return None
    is_short = sig.get("direction") == "sell"
    # ★ 2026-12-26 S02：停損缺值、0、等於進場價或在錯的一邊時，每股風險無法定義（原本算成 0，等於不受風險上限限制）→ 不發。
    try:
        price, _sl = float(price), float(sig.get("stop_loss") or 0)
    except (TypeError, ValueError):
        _sl = 0.0
    rps = (_sl - price) if is_short else (price - _sl)
    if not (math.isfinite(price) and math.isfinite(_sl) and _sl > 0 and rps > 0):
        logger.warning(f"fit_to_cash：[{sig.get('ticker')}] 停損 {sig.get('stop_loss')!r}／進場 {price} 無法定義每股風險，不發")
        return None
    lim = math.floor(max(0.0, cash) / price)
    if risk_left is not None:
        lim = min(lim, math.floor(max(0.0, risk_left) / rps))
    if shares <= lim and not (is_short and shares % SHARES_PER_LOT):
        # ★ 2026-12-26 S02：不需縮股時也以最後股數重算停損風險（原本沿用傳入值，漏填就沒有扣到額度）
        sig.update({"risk_twd": round(shares * rps, 0), "risk_pct": round(shares * rps / ACCOUNT_BALANCE_TWD * 100, 2)})
        return sig
    new = min(shares, lim)
    if is_short:
        new = short_whole_lots(new)          # 放空須整張：縮股數後仍須是整張，不足 1 張即不發
    if new < 1:
        return None
    bal = ACCOUNT_BALANCE_TWD
    pv = new * price
    _code = sig.get("ticker") or sig.get("code")
    rt = calc_trade_cost(price, new, "buy", _code)["total_cost"] + calc_trade_cost(price, new, "sell", _code)["total_cost"]
    sig.update({"suggested_shares": new, "suggested_lots": round(new / SHARES_PER_LOT, 3),
                "qty_unit_schema": "engine_v1",        # 上面兩欄已是引擎口徑（股／張）；避免 DB 列帶舊標記寫成 NULL（#233 審查 LOW-3）
                "risk_twd": round(new * rps, 0), "risk_pct": round(new * rps / bal * 100, 2),
                "position_value": round(pv, 0), "roundtrip_cost": round(rt, 0),
                "breakeven_pct": round(rt / pv * 100, 3) if pv else 0, "cash_capped": True})
    return sig

def tick_size(price) -> float:
    """臺股股票的升降單位（依股價區間）。ETF 的升降單位更細（<50 元 0.01、≥50 元 0.05），股票的每一級
    都是它的整數倍，所以用股票的級距對 ETF 也一定是合法價位。"""
    p = float(price or 0)
    if p < 10: return 0.01
    if p < 50: return 0.05
    if p < 100: return 0.1
    if p < 500: return 0.5
    if p < 1000: return 1.0
    return 5.0


def round_to_tick(price, mode="nearest") -> float:
    """★ 2026-11-13（外部審查 P1）把價位對齊到合法的升降單位。原本停損／停利只四捨五入到小數兩位，
    會出現像 123.37（100～500 元級距應為 0.5）這種下不了單的價位，使用者得自己調整，回測與影子也是用
    那個不存在的價位在算。mode：nearest／down／up。"""
    p = float(price or 0)
    if p <= 0:
        return p
    t = tick_size(p)
    n = p / t
    k = math.floor(n + 1e-9) if mode == "down" else math.ceil(n - 1e-9) if mode == "up" else math.floor(n + 0.5 + 1e-9)
    out = round(k * t, 2)
    if tick_size(out) != t:                    # 進位後跨到下一個級距（例如 99.95→100）：以新級距再對齊一次
        t2 = tick_size(out)
        out = round(round(out / t2) * t2, 2)
    return out


def calc_stop_loss_tw(direction, price, atr, indicators, size_cat="中型股", low_5d=None, high_5d=None):
    params  = SWING_PARAMS.get(size_cat, SWING_PARAMS["中型股"])
    sl_dist = atr * params["sl_atr_mult"]
    sl_dist = max(sl_dist, price * 0.015)
    sl_dist = min(sl_dist, price * 0.08)
    if direction == "buy":
        sl = price - sl_dist
        if low_5d: sl = min(sl, low_5d * 0.995)
        sr = indicators.get("support_resistance", {})
        sup = sr.get("nearest_support")
        if sup and sl < sup < price: sl = sup * 0.995
    else:
        sl = price + sl_dist
        if high_5d: sl = max(sl, high_5d * 1.005)
        sr = indicators.get("support_resistance", {})
        res = sr.get("nearest_resistance")
        if res and price < res < sl: sl = res * 1.005
    # ★ 修正：2026-10-05——使用者回報「停損次數太高、大部分都是停損」。實查 9/30
    # 艾笛森：ATR=1.4、現價27.45，依設定中型股應用 2.0×ATR≈2.8 元的停損，但上面
    # 「最近支撐位在 ATR 停損與現價之間就把停損改成支撐下方」這一行把停損從 24.65
    # 收緊成 26.71（只剩 0.53 ATR、2.7%）——日內正常波動（這檔 ATR 佔股價 5%）就足以
    # 掃到，隔天 10/1 果然被洗出場。註解當初寫的是避免卡在雜訊區，實際效果卻是
    # 相反（往內收）。這裡補上硬下限：不論結構支撐/壓力多近，停損距離至少
    # 1.5×ATR，才不會小於一天正常震盪幅度。支撐離得更遠時維持原本較寬的停損。
    min_dist = max(atr * 1.5, price * 0.015)
    if direction == "buy" and (price - sl) < min_dist:
        sl = price - min_dist
    elif direction != "buy" and (sl - price) < min_dist:
        sl = price + min_dist
    # ★ 修正：2026-10-09——最前面已把停損夾在「最多 8%」，但上面的結構支撐（low_5d／high_5d）
    # 與 1.5×ATR 下限可能把停損再放寬，對高波動股（ATR>股價 5.3%）會「突破 8% 上限」，
    # 讓單筆風險比設定值大。這裡在所有調整後再套一次 1.5%～8% 的硬界限，確保 8% 風險上限
    # 真的成立（極高波動股因此會被夾在 8%，由部位大小換算自動縮小張數，維持 2% 帳戶風險）。
    dist = min(max(abs(price - sl), price * 0.015), price * 0.08)
    sl = price - dist if direction == "buy" else price + dist
    # 對齊合法升降單位。往「較寬」的方向對齊（做多往下、放空往上）：停損距離不會因對齊而小於上面的下限。
    return round_to_tick(sl, "down" if direction == "buy" else "up")

def calc_take_profits_tw(direction, price, stop_loss, size_cat="中型股"):
    params = SWING_PARAMS.get(size_cat, SWING_PARAMS["中型股"])
    risk   = abs(price - stop_loss)
    if direction == "buy":
        tp1 = price + risk * params["tp1_rr"]
        tp2 = price + risk * params["tp2_rr"]
        tp3 = price + risk * params["tp3_rr"]
    else:
        tp1 = price - risk * params["tp1_rr"]
        tp2 = price - risk * params["tp2_rr"]
        tp3 = price - risk * params["tp3_rr"]
    _m = "down" if direction == "buy" else "up"     # 停利往進場價方向對齊（保守：不把目標價往外推）
    return {"tp1":round_to_tick(tp1,_m),"tp2":round_to_tick(tp2,_m),"tp3":round_to_tick(tp3,_m),
            "rr1":params["tp1_rr"],"rr2":params["tp2_rr"],"rr3":params["tp3_rr"],
            "risk":round(risk,2),"risk_pct":round(risk/price*100,2),"exit_plan":"各1/3分批出場"}

# ★ 新增：2026-09-26——稽核報告中長期項目「因子/評分消融分析」。原本
# check_multi_timeframe_tw() 的六個評分因子（EMA排列/半年線突破/RSI/MACD/
# 量增/ADX加成/週線逆勢懲罰）全部寫死在同一段流程裡，沒有任何方式可以
# 「單獨關掉某一項，看勝率/報酬有沒有掉」——想知道哪個因子真的有貢獻、
# 哪個只是雜訊甚至扣分，只能改程式碼重新部署才能測，成本太高、也太危險
# （改程式碼直接影響實盤評分）。這裡加一個 disabled_factors 參數（預設
# None，等同完全不影響任何行為，實盤呼叫端不用改），backtester.py 的
# run_factor_ablation_tw() 會逐一把每個因子丟進這裡、重跑整批回測，藉此
# 量化每個因子對勝率/報酬的邊際貢獻，而不需要動到任何實盤程式碼路徑。
FACTOR_KEYS = ("ema", "trend200", "rsi", "macd", "volume", "adx", "weekly")

def check_multi_timeframe_tw(tf_data, disabled_factors=None):
    from indicators import calc_all_indicators
    disabled = disabled_factors or set()
    results = {}
    for tf_key in ["weekly","daily","hourly"]:
        d = tf_data.get(tf_key)
        if d:
            ind = calc_all_indicators(d)
            if ind.get("valid"): results[tf_key] = ind
    if "daily" not in results:
        return {"direction":"none","score":0,"resonance":False,"conditions_met":[],"conditions_fail":[],
                "weekly_bias":"unknown","daily_bias":"unknown","rsi_value":50,"adx_value":0,"adx_bias":"neutral",
                "vol_ratio":1.0,"entry_indicators":{}}
    daily    = results["daily"]
    ema_d    = daily.get("ema",{})
    rsi_d    = daily.get("rsi",{})
    macd_d   = daily.get("macd",{})
    adx_d    = daily.get("adx",{})
    vol_d    = daily.get("volume",{})
    ema_bias = ema_d.get("bias","neutral")  if ema_d.get("valid")  else "neutral"
    rsi_val  = rsi_d.get("value",50)        if rsi_d.get("valid")  else 50
    macd_bias= macd_d.get("bias","neutral") if macd_d.get("valid") else "neutral"
    adx_val  = adx_d.get("value",0)         if adx_d.get("valid")  else 0
    # ★ 新增：2026-09-28——ChatGPT/Perplexity 審查放空門檻時都指出同一個問題：
    # ADX 只衡量「趨勢強度」，不衡量「趨勢方向」——ADX=25 可能是強漲也可能是
    # 強跌，放空訊號如果只拿 ADX 數值當門檻（見 config.py SHORT_SIGNAL_THRESH
    # min_adx），很可能誤放行「ADX很高但其實是強漲」的股票。calc_adx() 其實
    # 早就算出 +DI/-DI（bias 欄位：+DI>-DI 是 bullish、反之 bearish），只是
    # 原本沒有任何地方讀取，這裡把它帶出去，讓 generate_signal_tw() 的放空
    # 判斷可以額外要求 -DI>+DI（真正的空方動能主導），不是只看 ADX 強度。
    adx_bias = adx_d.get("bias","neutral")  if adx_d.get("valid")  else "neutral"
    vol_ratio= vol_d.get("ratio",1.0)       if vol_d.get("valid")  else 1.0
    weekly_bias = "neutral"
    if "weekly" in results:
        wk_ema = results["weekly"].get("ema",{})
        weekly_bias = wk_ema.get("bias","neutral") if wk_ema.get("valid") else "neutral"
    bull_score=0; bear_score=0; conds_met=[]; conds_fail=[]
    if "ema" not in disabled:
        if "bullish" in ema_bias:   bull_score+=3; conds_met.append(f"EMA {ema_d.get('alignment','')} ✓")
        elif "bearish" in ema_bias: bear_score+=3; conds_met.append(f"EMA {ema_d.get('alignment','')} ✓")
        else: conds_fail.append("EMA 方向不明")
    price = daily.get("current_price",0); e120 = ema_d.get("e120") or ema_d.get("e_trend",0)
    if "trend200" not in disabled and price > 0 and e120 > 0:
        if price > e120 * 1.005:   bull_score+=2; conds_met.append(f"突破半年線({e120:.1f}) ✓")
        elif price < e120 * 0.995: bear_score+=2; conds_met.append(f"跌破半年線({e120:.1f}) ✓")
        else: conds_fail.append(f"在半年線附近({e120:.1f})")
    # ★ 修正：2026-09-16——稽核發現這幾個區塊原本只有「多頭方向」有加分規則，
    # 空頭方向完全沒有對稱的加分，導致 sell 訊號的「本方理論最高分」實際上比
    # buy 訊號低很多（連鎖影響到上面新公式假設的 MAX_ACTIVE_SCORE=12 只有 buy
    # 摸得到，sell 頂多到 8 分，永遠評不到 A 級）。這裡補上對稱規則：
    # RSI 超買（>75）比照超賣反彈(+2) 給空頭「超買反轉」+2；
    # MACD 死叉比照金叉，給空頭 +1 額外加成。
    if "rsi" not in disabled:
        if 45<=rsi_val<=70:    bull_score+=1; conds_met.append(f"RSI {rsi_val:.0f} 多頭健康區 ✓")
        elif 30<=rsi_val<45:   bear_score+=1; conds_met.append(f"RSI {rsi_val:.0f} 空頭區 ✓")
        elif rsi_val>75:       bear_score+=2; conds_met.append(f"RSI {rsi_val:.0f} 超買反轉 ✓")
        elif rsi_val<30:       bull_score+=2; conds_met.append(f"RSI {rsi_val:.0f} 超賣反彈 ✓")
    if "macd" not in disabled:
        if "bullish" in macd_bias:
            bull_score+=1; cross=macd_d.get("cross","")
            if cross=="MACD金叉": bull_score+=1; conds_met.append("MACD 金叉 ✓")
            else: conds_met.append("MACD 偏多 ✓")
        elif "bearish" in macd_bias:
            bear_score+=1; cross=macd_d.get("cross","")
            if cross=="MACD死叉": bear_score+=1; conds_met.append("MACD 死叉 ✓")
            else: conds_met.append("MACD 偏空 ✓")
        else: conds_fail.append("MACD 中性")
    # ★ 修正：2026-09-16——稽核發現量增(vol_ratio)原本無條件只加到 bull_score，
    # 即使當天所有其他指標都偏空、只有成交量放大，也會被硬塞進多頭分數，等於
    # 「爆量下跌」這種明顯偏空的量價訊號反而幫多頭加分。改成比照下面 ADX
    # 加成的寫法，加到「目前領先的一方」（跟 EMA/半年線/RSI/MACD 已經判斷出
    # 的方向一致），量增才會是「確認當前趨勢」而不是「無條件挺多」。
    if "volume" not in disabled:
        if vol_ratio>=THRESH["min_vol_ratio"]:
            if bull_score>=bear_score: bull_score+=2
            else: bear_score+=2
            conds_met.append(f"量增({vol_ratio:.1f}x) ✓")
        elif vol_ratio<0.7: conds_fail.append(f"量縮({vol_ratio:.1f}x)")
    if "adx" not in disabled:
        if adx_val>=25:
            if bull_score>bear_score: bull_score+=1
            elif bear_score>bull_score: bear_score+=1
            conds_met.append(f"ADX {adx_val:.0f} 趨勢強 ✓")
        elif adx_val<THRESH["min_adx"]: conds_fail.append(f"ADX {adx_val:.0f} 趨勢不足")
    if "weekly" not in disabled and weekly_bias!="neutral":
        if bull_score>bear_score and "bearish" in weekly_bias:
            bull_score=max(0,bull_score-2); conds_fail.append("⚠️ 週線偏空，逆勢風險")
        elif bear_score>bull_score and "bullish" in weekly_bias:
            bear_score=max(0,bear_score-2); conds_fail.append("⚠️ 週線偏多，逆勢風險")
        else: conds_met.append(f"週線確認({weekly_bias}) ✓")
    direction = "buy" if bull_score>=5 and bull_score>bear_score else "sell" if bear_score>=5 and bear_score>bull_score else "none"
    resonance = False
    if direction=="none": score=0
    else:
        # ★ 修正：2026-09-16——使用者回報「交易訊號幾乎都錯誤」，追查後發現原本
        # base=(active/max(total,1))*60+30 是用「本方分數佔（本方+對方）分數的
        # 比例」換算信心分數。這個公式有嚴重瑕疵：只要對方（bear_score 或
        # bull_score，視方向而定）剛好是 0——這在成交量稀薄、盤整的ETF/債券型
        # ETF 身上非常常見，只是各項指標剛好落在中性區、不代表趨勢真的強——
        # active/total 就會等於 1.0，不論本方分數是剛好卡在最低門檻 5 分（勉強
        # 達標，缺乏強力佐證）還是滿分 12 分（真正多重確認），都會算出 base=90，
        # 再加小時線共振 +10 直接封頂 100 分、評級(A)「🔥 強力訊號，建議進場」。
        # 結果是大量勉強達標、證據薄弱的邊緣訊號被貼上跟真正多重確認訊號一樣的
        # 最高信心標籤（實測 2026-09-09 單次掃描：338 檔候選中絕大多數 ETF 都
        # 顯示 score=100，包含債券型ETF這種波動極小、理論上很少會多指標同時
        # 共振的標的），使用者完全無法從分數判斷訊號品質，這正是訊號品質差的
        # 根本原因。
        # 修正後直接用「本方分數 ÷ 該方向理論最高分」換算，分數只反映本方證據
        # 的絕對強度，不再受「對方剛好是 0」這種巧合影響；對方若真的有分數（有
        # 反向證據），已經透過 bull_score>bear_score 的方向判定、以及週線逆勢時
        # 直接扣減本方分數（上面第 155-158 行）反映在 active 裡，不需要再疊加一
        # 次比例懲罰。理論最高本方分數：EMA(3)+半年線(2)+RSI(最高2)+MACD含金叉
        # (2)+爆量(2)+ADX加成(1) = 12。修正後，剛好卡門檻的 bull_score=5 只會
        # 算出 55 分（低於 min_score=65，會被 generate_signal_tw() 正常過濾掉，
        # 不會再被推播），必須有更多指標真的同向確認才能達到 65 分以上。
        MAX_ACTIVE_SCORE = 12
        active = bull_score if direction=="buy" else bear_score
        base = 30 + (active/MAX_ACTIVE_SCORE)*60
        resonance="hourly" in results and (("bullish" in results["hourly"].get("ema",{}).get("bias","") and direction=="buy") or ("bearish" in results["hourly"].get("ema",{}).get("bias","") and direction=="sell"))
        if resonance: base+=10
        score=min(100,int(base))
    # ★ 2026-11-12 策略檢查：resonance 原本回傳的是「有沒有小時線資料」，不是「小時線是否與方向
    # 共振」（真正決定 +10 分的那個條件）——影子特徵 resonance 因此幾乎恆為同一個值、毫無資訊。
    # 改回傳真正的共振結果，另以 has_hourly 保留原語意。不影響分數與訊號決策（+10 的判定未變）。
    return {"direction":direction,"score":score,"resonance":bool(resonance),"has_hourly":"hourly" in results,
            "bull_score":bull_score,"bear_score":bear_score,"weekly_bias":weekly_bias,"daily_bias":ema_bias,
            "rsi_value":rsi_val,"adx_value":adx_val,"adx_bias":adx_bias,"vol_ratio":vol_ratio,
            "conditions_met":conds_met,"conditions_fail":conds_fail,"entry_indicators":daily}

def generate_signal_tw(ticker, stock_info, tf_data, market_overview, inst_data=None, margin_data=None):
    try:
        from indicators import calc_all_indicators
        name=stock_info.get("name",ticker); sector=stock_info.get("sector","其他")
        size_cat=stock_info.get("size_cat","中型股"); code=stock_info.get("code",ticker.replace(".TW","").replace(".TWO",""))
        # ★ 2026-11-12 策略檢查：can_trade=False 有兩種成因，原本一律在這裡直接 return——
        #   · data_error（大盤資料抓不到）：沒有可信的市場狀態，直接不產生訊號（維持）。
        #   · stop（大盤重挫）：正式訊號照舊全部暫停（多空皆停，行為不變）；但原本連影子追蹤都
        #     不記錄，恰好在「最想知道規則有沒有用」的重挫日留下資料空白，也無從驗證掃描日誌寫的
        #     「只掃空單」是否值得開放。改為照常評分並以 market_stop 記成『被擋下的假想單』，
        #     正式訊號仍不產生。
        _market_stop = False
        if not market_overview.get("can_trade",True):
            if market_overview.get("market_status") != "stop":
                return None
            _market_stop = True
        daily_data=tf_data.get("daily")
        if not daily_data: return None
        daily_ind=calc_all_indicators(daily_data)
        if not daily_ind.get("valid"): return None
        price=daily_data.get("current_price",0)
        if price<=0: return None
        closes=daily_data.get("closes",[]); highs=daily_data.get("highs",[]); lows=daily_data.get("lows",[])
        low_5d=min(lows[-5:]) if len(lows)>=5 else None; high_5d=max(highs[-5:]) if len(highs)>=5 else None
        mtf=check_multi_timeframe_tw(tf_data)
        direction=mtf.get("direction","none"); score=mtf.get("score",0)
        # ★ 診斷用：2026-09-03——今天兩次全市場掃描（間隔52分鐘、大盤/三大法人
        # 彙總數字完全相同）掃到的候選訊號數量差異巨大（123→2），且入選的個股
        # 完全不同，目前懷疑是資料源（Yahoo/yfinance）在收盤後到資料完全定案
        # 之間，個股最後一根日K有被事後修正/補齊的情況，但沒有直接證據。這裡
        # 只在 direction!=none（代表已經接近或達到訊號門檻）時記一行診斷 log，
        # 包含最後一根K棒的日期/收盤價，下次比對兩次掃描的原始分數/資料時間點
        # 就有直接證據，而不是只能用大盤等間接數字推測。確認根因後應移除。
        if direction != "none":
            _last_date = (daily_data.get("dates") or [None])[-1]
            logger.info(f"[SCORE] {ticker} dir={direction} score={score} "
                        f"bar={_last_date} close={price}")
        # ★ 2026-10-05 影子追蹤（shadow.py）：
        #   · 沒有訊號的股票（direction=none 或分數不足）隨機抽 3% 當「對照組」；
        #   · 分數已達門檻的標的先記下特徵快照，之後若被下面任何一條規則擋下，會把「假想單」記錄起來
        #     追蹤結果，用來驗證那條規則到底有沒有幫到我們。
        # 只有掃描器呼叫 shadow.begin_run() 之後才會收集，回測／其他呼叫端完全不受影響。
        try:
            import shadow as _sh
        except Exception:
            _sh = None
        if direction=="none" or score<THRESH["min_score"]:
            if _sh is not None:
                _sh.control_from_engine(ticker, stock_info, daily_data, daily_ind, mtf, market_overview)
            return None
        if _sh is not None:
            _sh.observe(ticker, daily_data, daily_ind, mtf, market_overview)
        def _rej(reason, sl_=None):
            if _sh is not None:
                _sh.note_reject(ticker, stock_info, daily_data, daily_ind, mtf, direction, score, reason,
                                market_overview, sl_)
        # 重挫日：做多一律在此擋下（記 market_stop 假想單）。放空則繼續走完與平日完全相同的全部
        # 關卡（大盤環境／週線／ADX 方向／分數／量能／事件／追價／停損距離／盈虧比／部位），
        # 通過者才在最後以 market_stop 記成假想單——這樣影子裡的「market_stop＋放空」就精確等於
        # 「若開放重挫日放空，當天真的會發出的訊號」（實驗 E03）。正式訊號仍不產生。
        if _market_stop and direction != "sell":
            _rej("market_stop"); return None
        # ★ 修正：2026-09-28（第二輪）——上一輪重新開放放空後，把 ChatGPT／
        # Perplexity 兩邊的審查意見貼回去複查，兩邊獨立收斂出同一個架構問題：
        # 原本把「大盤環境」「個股方向」「個股訊號強度」全部塞進同一組
        # if 判斷依序檢查，等於同一個資訊（例如週線偏空、ADX）可能同時影響
        # 「算分」跟「准不准放行」兩層，也讓「大盤今天心情不好」跟「這檔股票
        # 真的走空」這兩件完全不同的事混在一起判斷。這裡改成明確分層，
        # 上層 gate 沒過，下層完全不看，不讓個股分數把大盤層級的否決救回來：
        #   Layer 1  Market Regime Gate：大盤是不是處於「允許放空」的中期
        #            環境（fetch_market_regime()，20日/60日均線+斜率，多日
        #            趨勢，不是單日漲跌）。這一層通不過，直接 NO SHORT。
        #   Layer 2  Stock Direction Gate：這一檔個股本身的方向證據是否
        #            明確偏空——週線必須明確偏空（硬性，不是軟性扣分）、
        #            且 ADX 的 +DI/-DI 方向也要確認是空方主導（不能只看
        #            ADX 強度，ADX 高可能是強漲也可能是強跌，見下方 adx_bias）。
        #   Layer 3  訊號強度：分數/ADX強度/量能門檻本身比做多更高。
        # ★ 2026-11-12：放空停發正式訊號（依 7 年重播的樣本外證據，見 config.ENABLE_SHORT_SIGNALS）。
        # 但不在這裡直接擋——讓它走完與開放時完全相同的全部關卡，通過者才在最後以 short_off 記成
        # 假想單。這樣影子裡的「short_off」精確等於「若開放放空，真的會發出的訊號」，可持續驗證。
        _short_off = (direction=="sell" and not ENABLE_SHORT_SIGNALS)
        # ★ 2026-11-12：做多須週線偏多（硬性條件）。原本週線逆勢只扣 2 分；重播顯示週線不偏多的
        # 做多在兩個期間皆顯著為負（−0.167R／−0.223R）。與放空相同：不在這裡直接擋，而是走完其餘
        # 全部關卡，通過者才在最後以 gate_weekly_long 記成假想單（＝若取消此條件，真的會發出的訊號）。
        _long_block = None
        if direction=="buy" and LONG_REQUIRE_WEEKLY_BULLISH and "bullish" not in str(mtf.get("weekly_bias","neutral")):
            _long_block = "gate_weekly_long"
        # ★ 2026-12-02 使用者核准：大盤中期空頭時不發新的做多（見 config.LONG_BLOCK_IN_BEARISH_REGIME）。
        # 與週線條件相同：不在這裡直接擋，走完其餘全部關卡後以 gate_bearish_long 記成假想單。
        if (direction=="buy" and _long_block is None and LONG_BLOCK_IN_BEARISH_REGIME
                and (market_overview.get("regime") or {}).get("trend") == "bearish"):
            _long_block = "gate_bearish_long"
        # ★ 2026-12-03 使用者核准（STRAT-1203-REGIMEGAP）：大盤趨勢資料不全時先擋新的做多（fail-closed）。
        if (direction=="buy" and _long_block is None and LONG_BLOCK_WHEN_REGIME_MISSING
                and not (market_overview.get("regime") or {}).get("available")):
            _long_block = "gate_regime_missing_long"
        if direction=="sell":
            # --- Layer 1: Market Regime Gate -------------------------------
            regime = market_overview.get("regime", {})
            if not regime.get("available"):
                # 抓不到大盤中期趨勢資料 = 不確定現在是不是空頭環境，
                # 「不確定」不等於「確定可以放空」，保守起見直接不放行
                # （跟 fetch_market_regime() 的 fail-closed 說明一致）。
                logger.info(f"[{ticker}] 放空 Layer1 Market Regime Gate 未過：大盤中期趨勢資料不可用")
                _rej("gate_regime"); return None
            # ★ 修正：2026-10-16——使用者明確要求策略也要會做空（見 config.py
            # SHORT_EXECUTABLE 上方說明）。原本要求「大盤必須是明確中期空頭」才
            # 准放空，在多頭／盤整盤等於放空永遠發不出來，策略實務上只會做多。
            # 這裡放寬為：只要大盤不是「明確中期多頭」就允許放空——個股本身走空
            # 時（Layer2 週線偏空＋ADX 空方確認會把關），大盤中性／盤整也可以放空，
            # 只在大盤明確多頭時才擋（不對著強多頭大盤逆勢放空）。
            if regime.get("trend") == "bullish":
                logger.info(f"[{ticker}] 放空 Layer1 Market Regime Gate 未過：大盤中期趨勢=bullish"
                            f"（大盤明確多頭，不對著強多頭逆勢放空）")
                _rej("gate_regime"); return None
            # 大盤單日急跌/急漲（shock）仍額外檢查一次：就算中期是空頭，
            # 如果今天大盤单日已經是極端反彈（情緒分數很高），也先觀望一天，
            # 避免對著當天的軋空行情放空；這是 Layer1 內的次要保護，不是
            # 主要開關（主要開關已經是上面的 regime，不會被單日數字反過來
            # 打開放空，只會在 regime 已經允許時，被單日異常反彈暫時攔一次）。
            _ss = market_overview.get("sentiment_score")          # ★ 2026-12-03：缺值不當中性，放空保守不放行
            if _ss is None or _ss >= SHORT_MAX_SENTIMENT:
                logger.info(f"[{ticker}] 放空 Layer1 Market Shock 檢查未過：大盤單日情緒分數過高，"
                            f"疑似當日軋空行情，暫緩本次放空訊號")
                _rej("gate_shock"); return None
            # --- Layer 2: Stock Direction Gate ------------------------------
            if SHORT_REQUIRE_WEEKLY_BEARISH and "bearish" not in mtf.get("weekly_bias","neutral"):
                _rej("gate_weekly"); return None
            adx_bias = mtf.get("adx_bias","neutral")
            if adx_bias != "bearish":
                # ADX 只衡量趨勢強度、不衡量方向，見 check_multi_timeframe_tw()
                # 的 adx_bias 說明：+DI>-DI 時 ADX 再高也是多方強勢，不能拿來
                # 當放空的訊號強度證據。
                logger.info(f"[{ticker}] 放空 Layer2 Stock Direction Gate 未過：ADX方向(+DI/-DI)={adx_bias}，"
                            f"非空方主導，即使ADX數值達標也不視為有效放空訊號")
                _rej("gate_adxdir"); return None
            # --- Layer 3: 訊號強度（分數/ADX強度/量能，比做多更嚴格）--------
            if score < SHORT_SIGNAL_THRESH["min_score"]:
                _rej("short_score"); return None
        adx_val=mtf.get("adx_value",0)
        # 放空的 ADX/量能門檻比做多更嚴格（見 config.py SHORT_SIGNAL_THRESH 說明）
        min_adx_req = SHORT_SIGNAL_THRESH["min_adx"] if direction=="sell" else THRESH["min_adx"]
        if adx_val<min_adx_req:
            _rej("adx_low"); return None
        vol_ratio=mtf.get("vol_ratio",1.0)
        min_vol_req = SHORT_SIGNAL_THRESH["min_vol_ratio"] if direction=="sell" else THRESH["min_vol_ratio"]
        if vol_ratio<min_vol_req and score<75:
            _rej("vol_low"); return None
        # ★ 修正：2026-09-16——稽核發現 sell 方向的法人加權只有「外資賣超 → +5」
        # 這一種情況，buy 方向卻同時有「外資買超 → +5」跟「外資賣超 → -5」兩種。
        # 也就是說，一檔 sell(放空)訊號就算外資當天大買超（跟「放空」方向完全
        # 相反的反向證據），分數也完全不會被扣，等於少了一半的法人風控保護，
        # 這正是使用者說「發現很多訊號錯誤」時應該一併稽核到的不對稱問題。
        # 這裡補上對稱的扣分規則：sell 訊號遇到外資買超（反向證據），比照 buy
        # 訊號遇到外資賣超一樣扣 5 分。
        inst_signal=""; inst_score_bonus=0
        if inst_data:
            fn=inst_data.get("foreign_net",0); tn=inst_data.get("trust_net",0)
            if direction=="buy":
                if fn>200: inst_score_bonus+=5; inst_signal=f"外資買超 {fn:+,}張"
                elif fn<-200: inst_score_bonus-=5; inst_signal=f"外資賣超 {fn:+,}張 ⚠️"
            else:
                if fn<-200: inst_score_bonus+=5; inst_signal=f"外資賣超 {fn:+,}張"
                elif fn>200: inst_score_bonus-=5; inst_signal=f"外資買超 {fn:+,}張 ⚠️"
        score=min(100,score+inst_score_bonus)
        # ★ 新增：2026-09-24——使用者要求強化現有總經指標的權重。稽核發現
        # risk_manager.run_all_checks() 雖然定義了完整的 score_adj 邏輯（大盤
        # 熔斷/外資賣超/融資急縮都會扣分），但整個專案裡從來沒有任何地方真正
        # 呼叫它——是另一個「設計了、卻沒接線」的機制（跟 margin_change_warning
        # 同一類問題）。這裡直接把大盤層級的總經檢查（跟持倉數量/帳戶餘額無關、
        # 每檔訊號都適用的那幾項）接進評分，讓總經風險真正反映在訊號分數上，
        # 而不是只停在 risk_manager.py 裡一段從未執行過的程式碼。
        # ★ 2026-12-06 W08：大盤／VIX 熔斷檢查獨立出來先做。原本和外資、融資評分包在同一個 try，
        # 任何一項丟例外都會跳過整段（含 stop_buy 與資料缺失的硬擋）而照常發訊號；檢查本身失敗時多單一律不發。
        try:
            from risk_manager import check_market_circuit_breaker
            mc = check_market_circuit_breaker(market_overview)
        except Exception as e:
            logger.warning(f"[{ticker}] 大盤熔斷檢查失敗：{e}")
            mc = {"data_available": False, "message": f"大盤熔斷檢查失敗：{e}"}
        if direction == "buy" and mc.get("action") == "stop_buy":
            logger.info(f"[{ticker}] 大盤熔斷 extreme（{mc.get('message')}），暫停產生多單訊號")
            _rej("macro_stop"); return None
        # ★ 2026-12-06 W08（站主核准 OD-1205-03 (b)，TS-007）：大盤漲跌幅或 VIX 缺失／無效＝無法判斷熔斷，
        # 比照整份缺失，不產生新多單（放空不受影響）。
        if direction == "buy" and mc.get("data_available") is False:
            logger.info(f"[{ticker}] 大盤／VIX 資料不完整（{mc.get('message') or '熔斷判斷不可靠'}），暫停產生多單訊號")
            _rej("macro_data"); return None
        try:
            from risk_manager import check_foreign_flow, check_margin_change
            macro_adj = 0; macro_notes = []
            fc = check_foreign_flow(market_overview)
            # ★ 修正：2026-09-29——使用者回報「市場環境頁」同一頁一邊寫「外資賣超
            # 632億，暫停多單」，一邊又寫「可交易：是」「產業✅適合交易」，互相
            # 矛盾。追出來的根因：check_market_circuit_breaker()／check_foreign_flow()
            # 在大盤重挫或外資極端賣超時，回傳的 level 是 "extreme"、
            # action 是 "stop_buy"——但這個 "extreme"／"stop_buy" 只有這裡（
            # signal_engine.py 算單一訊號分數）跟 risk_manager.get_system_status()
            # （市場環境頁的顯示邏輯）兩個地方各自獨立讀取這兩個函式的結果，而
            # 這裡原本只處理了 "high"（大盤偏弱，-10分）跟 "warning"（外資賣超，
            # -8分）兩個較輕的等級，完全沒有處理 "extreme" 這個真正該擋新多單的
            # 等級——分數依舊只是照常算、訊號依舊照常推播，"暫停多單" 這個名稱
            # 本身從來沒有真的讓任何一筆多單訊號被擋下來，是純文字訊息、沒接線。
            # 這裡把 "extreme"／action=="stop_buy" 接成真正的硬性攔截：只擋多單
            # （direction=="buy"）方向的新訊號，放空訊號不受影響（大盤重挫/外資
            # 大舉賣超對放空來說反而是順勢，沒有理由一併擋）。
            # get_system_status() 那邊的矛盾另外在該函式做對應修正（不能只看
            # 總分門檻，score>=70 但背後可能是靠其他項目加分蓋過 stop_buy）。
            if direction == "buy" and fc.get("action") == "stop_buy":
                logger.info(f"[{ticker}] 外資賣超熔斷 extreme（{fc.get('message')}），暫停產生多單訊號")
                _rej("macro_stop"); return None
            if mc.get("level") == "high":
                macro_adj -= 10; macro_notes.append(mc["message"])
            # 2026-11-08 使用者核准、依台股實際量能重校（見 config.CIRCUIT_BREAKER）：外資賣超三層。
            # extreme（≥1,800億，史上前幾大恐慌日）已於上方 fc.action=="stop_buy" 硬擋新多單；
            # 這裡只處理扣分層：warning（≥500億）−8、heavy（≥1,000億）−12。放空不扣（順勢）。
            if fc.get("level") == "warning":
                macro_adj -= 8; macro_notes.append(fc["message"])
            elif fc.get("level") == "heavy":
                macro_adj -= 12; macro_notes.append(fc["message"])
            gc_ = check_margin_change(market_overview)
            if gc_.get("triggered"):
                macro_adj -= 8; macro_notes.append(gc_["message"])
            if macro_adj:
                score = max(0, score + macro_adj)
                logger.info(f"[{ticker}] 總經指標評分調整 {macro_adj:+d}：{'；'.join(macro_notes)}")
        except Exception as e:
            logger.warning(f"[{ticker}] 總經指標評分調整失敗（不影響本次訊號，維持原始分數）: {e}")
        if score<THRESH["min_score"]:
            _rej("score_after_adj"); return None
        # ★ 新增：2026-11-04（事件濾網）——把「近日除權息」與「重大訊息風險」接進訊號：
        #   · 近 EVENT_EXDIV_BLOCK_DAYS 日內除權息 → 直接擋單（除權息當日跳空，進出場價位失真）。
        #   · 命中重大訊息風險關鍵字 → 扣 EVENT_MATERIAL_NEWS_PENALTY 分；扣完低於門檻就自然淘汰。
        #   fail-soft：event_filter 內部抓取失敗時回空集合，不會因此擋掉所有訊號。
        try:
            import event_filter
            _ev = event_filter.check(code, within_days=EVENT_EXDIV_BLOCK_DAYS)
            if _ev.get("exdiv"):
                logger.info(f"[{ticker}] 近 {EVENT_EXDIV_BLOCK_DAYS} 日除權息，股價將跳空、進出場價位失真，略過本次訊號")
                _rej("exdiv"); return None
            if _ev.get("news"):
                score = max(0, score - int(EVENT_MATERIAL_NEWS_PENALTY))
                logger.info(f"[{ticker}] 命中重大訊息風險關鍵字，分數 -{int(EVENT_MATERIAL_NEWS_PENALTY)}（現 {score}）")
                if score < THRESH["min_score"]:
                    _rej("material_news"); return None
        except Exception as e:
            logger.warning(f"[{ticker}] 事件濾網失敗（不影響本次訊號，維持原始分數）: {e}")
        # ★ 2026-11-12：做多的正式發訊門檻（最終分數，含法人／總經／事件調整後）。65～74 分的做多
        # 在兩個期間皆顯著為負（−0.133R／−0.212R）；不發正式訊號，走完其餘關卡後以 long_score 記成
        # 假想單續追（同時週線不偏多者歸 gate_weekly_long，一筆只記一個原因）。
        if direction=="buy" and _long_block is None and score < LONG_SIGNAL_THRESH["min_score"]:
            _long_block = "long_score"
        atr_info=daily_ind.get("atr",{}); atr=atr_info.get("value",price*0.02) or price*0.02
        # ★ 新增：2026-10-05——追高防線。實查 9/30~10/1 六檔訊號：進場價就是訊號當日
        # 收盤價，其中 南茂 +9.6%（接近漲停）、艾笛森 +4.0%、台泥 +4.0%，全部是「已經
        # 噴出之後才被趨勢指標確認」的標的——EMA多頭/站上半年線/MACD/量增/ADX這些指標
        # 全部在測量同一件事：「已經漲了」，所以分數會一路貼頂（95~97）而沒有鑑別力，
        # 也沒有任何一項在檢查「現在買的位置好不好」。隔天一回檔（或高開低走）就碰到
        # 停損。這裡補兩道關卡（只對做多；做空鏡像）：
        #   1) 當日漲幅 >= 6.5%：貼近漲停，隔日開高難成交、回測機率高，直接略過；
        #   2) 與 20 日均線的乖離 > 3 ATR：延伸過度，等回檔再說，直接略過；
        # 並算出 ext_atr（延伸度）供排序降權與前端顯示「追高風險」。
        chg_today = daily_data.get("change_pct", 0) or 0
        e_mid = (daily_ind.get("ema", {}) or {}).get("e_mid")
        if e_mid and atr:
            ext_atr = round(((price - e_mid) if direction == "buy" else (e_mid - price)) / atr, 2)
        else:
            ext_atr = 0
        chg_dir = chg_today if direction == "buy" else -chg_today
        if chg_dir >= 6.5:
            logger.info(f"[{ticker}] 當日{'漲' if direction=='buy' else '跌'}幅 {chg_dir:.1f}% 接近漲跌停，追價風險過高，略過")
            _rej("chase_limit"); return None
        if ext_atr > 3.0:
            logger.info(f"[{ticker}] 與20日均線乖離 {ext_atr:.1f} ATR，延伸過度，等回檔再說，略過")
            _rej("extension"); return None
        chase_pen = 0
        if chg_dir >= 4: chase_pen += 6
        if ext_atr > 2.0: chase_pen += 6
        chase_level = "high" if (chg_dir >= 4 or ext_atr > 2.5) else "mid" if (chg_dir >= 2.5 or ext_atr > 1.5) else "low"
        sl=calc_stop_loss_tw(direction,price,atr,daily_ind,size_cat,low_5d,high_5d)
        # ★ 新增：2026-09-16——使用者要求逐一核對歷史訊號的實際結果，核對時發現
        # 全友(2305.TW) 09-09/09-11/09-14 三次進場，SL 都是同一個 33.9（結構性
        # 支撐位 nearest_support，不是隨每天股價重算的 ATR 停損），但同一段時間
        # 股價從 35 噴到 45，停損距離從約 3% 悄悄擴大到近 25%——calc_stop_loss_tw()
        # 裡 low_5d/nearest_support 的「往外擴」保護（見上方函式），設計原意是
        # 避免停損卡在雜訊區間，但沒有對「擴大後的停損距離」設任何上限，遇到
        # 股價已經噴出、離結構性支撐很遠的個股，就會算出一個風險已經沒有意義
        # 的巨大停損（TP1都要漲快50%才會到），這種訊號與其說是「風險定義清楚的
        # 波段進場點」，不如說是「追高」。這裡補一道明確上限：停損距離超過現價
        # 12%，代表這檔已經噴出太遠、不是好的風險定義進場點，直接跳過不出訊號，
        # 而不是硬塞一個名義上有停損、實際上跟樂透差不多的訊號。
        sl_dist_pct = abs(price - sl) / price * 100 if price else 0
        if sl_dist_pct > 12:
            logger.info(f"[{ticker}] 停損距離 {sl_dist_pct:.1f}%（SL={sl}, 現價={price}）過寬，"
                        f"代表已離結構性支撐/壓力太遠、不是好的風險定義進場點，跳過本次訊號")
            _rej("sl_wide", sl); return None
        tp_info=calc_take_profits_tw(direction,price,sl,size_cat)
        if tp_info["rr1"]<THRESH["min_rr"]:
            _rej("rr_low", sl); return None
        pos=calc_position_size(price,sl,size_cat=size_cat,avg_volume_lots=stock_info.get("volume_lots"),code=ticker)
        if pos["shares"]<=0:
            _rej("size_zero", sl); return None
        if direction=="sell":
            # ★ 2026-11-12（Q-P0-07）：放空須以整張為單位（零股不得融券／借券賣出）。不足 1 張＝無法執行。
            _lot_sh=short_whole_lots(pos["shares"])
            if _lot_sh<SHARES_PER_LOT:
                logger.info(f"[{ticker}] 放空建議部位 {pos['shares']} 股不足 1 張，零股不能放空，略過")
                _rej("short_odd_lot", sl); return None
            if _lot_sh!=pos["shares"]:
                pos=resize_position(pos, price, sl, _lot_sh, code=ticker)
        if pos.get("liquidity_capped"):
            logger.info(f"[{ticker}] 建議部位因流動性上限（當日成交量10%）被下修至 {pos['shares']} 股")
        if _market_stop:
            _rej("market_stop", sl); return None      # 通過全部放空關卡，但重挫日不發正式訊號（E03 影子驗證中）
        if _short_off:
            _rej("short_off", sl); return None        # 通過全部放空關卡，但放空已停發正式訊號（影子續追）
        if _long_block:
            _rej(_long_block, sl); return None        # 通過其餘全部做多關卡，但屬已停發的類別（影子續追）
        ema_ind=daily_ind.get("ema",{})
        ema5_val=ema_ind.get("e_fast") if ema_ind.get("valid") else None
        # ★ 修正：2026-09-16——稽核發現這裡原本不分方向，buy/sell 都套同一組公式
        # entry_zone=[price*0.98, price*1.005]（在目前價格下方回檔進場）。對 buy
        # 是合理的（拉回進場），但對 sell（做空）完全反了——這個區間叫使用者在
        # 「已經比現價低2%」的價位去放空，等於叫人追跌放空，跟正常的「反彈到
        # 壓力區再空」邏輯相反。這裡補上方向判斷，sell 的進場區間改成現價上方
        # （反彈進場）。
        if direction=="buy":
            entry_zone_low=round(min(price*0.98, ema5_val*0.99) if ema5_val else price*0.98, 2)
            entry_zone_high=round(price*1.005,2)
        else:
            entry_zone_low=round(price*0.995,2)
            entry_zone_high=round(max(price*1.02, ema5_val*1.01) if ema5_val else price*1.02, 2)
        sig_id=f"{ticker}_{direction}_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}"
        _g=grade_fields(score); grade=_g["grade"]; action=_g["action"]; emoji_g=_g["emoji_grade"]
        vol_desc=f"爆量({vol_ratio:.1f}x)" if vol_ratio>=2.0 else f"量增({vol_ratio:.1f}x)" if vol_ratio>=1.5 else f"正常量({vol_ratio:.1f}x)"
        weekly_desc={"bullish":"週線多頭","strong_bullish":"週線強多","bearish":"週線空頭","neutral":"週線橫盤"}.get(mtf.get("weekly_bias","neutral"),"週線中性")
        reason_full=(f"【技術面】{ema_ind.get('alignment','')} / RSI {mtf['rsi_value']:.0f} / "
                     f"MACD {'多' if 'bullish' in daily_ind.get('macd',{}).get('bias','') else '空'}頭動能\n"
                     f"【量能】{vol_desc}\n【趨勢】{weekly_desc} / ADX {adx_val:.0f}\n"
                     f"【法人】{inst_signal or '資料更新中'}\n"
                     f"【位置】當日{chg_today:+.1f}%｜距20日線 {ext_atr:.1f} ATR｜追高風險：{ {'low':'低','mid':'中','high':'高'}[chase_level] }\n"
                     f"【風控】止損 {round(abs(price-sl)/price*100,1)}%（{abs(price-sl)/atr:.1f} ATR），TP1 盈虧比 1:{tp_info['rr1']}"
                     + ("\n【流動性】建議部位已因當日成交量偏低而下修，請留意實際下單時的滑價" if pos.get("liquidity_capped") else ""))
        reason_brief=(f"{ema_ind.get('alignment','')} + {vol_desc}\n"
                      f"止損 {round(abs(price-sl)/price*100,1)}% / TP1 +{round(abs(tp_info['tp1']-price)/price*100,1)}%")
        signal={
            "id":sig_id,"ticker":ticker,"code":code,"name":name,"sector":sector,"size_cat":size_cat,
            "volume_lots":stock_info.get("volume_lots"),   # 2026-11-12：影子配對對照用（成交金額＝價×張數），不影響訊號
            "emoji":stock_info.get("emoji","📊"),"emoji_grade":emoji_g,
            "direction":direction,"direction_zh":"做多 📈" if direction=="buy" else "做空 📉",
            "score":score,"grade":grade,"action":action,
            "current_price":price,"change_pct":daily_data.get("change_pct",0),
            "entry_price":price,"entry_zone_low":entry_zone_low,"entry_zone_high":entry_zone_high,
            "stop_loss":sl,"sl_pct":round(abs(price-sl)/price*100,2),
            "tp1":tp_info["tp1"],"tp2":tp_info["tp2"],"tp3":tp_info["tp3"],
            "tp1_pct":round(abs(tp_info["tp1"]-price)/price*100,2),
            "tp2_pct":round(abs(tp_info["tp2"]-price)/price*100,2),
            "tp3_pct":round(abs(tp_info["tp3"]-price)/price*100,2),
            "rr1":tp_info["rr1"],"rr2":tp_info["rr2"],"rr3":tp_info["rr3"],"exit_plan":tp_info["exit_plan"],
            "suggested_shares":pos["shares"],"suggested_lots":pos["lots"],"qty_unit_schema":"engine_v1","risk_twd":pos["risk_twd"],"risk_pct":pos["risk_pct"],
            "position_value":pos["position_value"],"roundtrip_cost":pos["roundtrip_cost"],"breakeven_pct":pos["breakeven_pct"],
            "adx_value":adx_val,"rsi_value":mtf["rsi_value"],"vol_ratio":vol_ratio,"atr":round(atr,2),
            "atr_pct":round(atr/price*100,2),"sl_atr":round(abs(price-sl)/atr,2) if atr else None,
            "ext_atr":ext_atr,"chase_level":chase_level,"chase_pen":chase_pen,
            "inst_signal":inst_signal,"weekly_bias":mtf["weekly_bias"],
            "reason_brief":reason_brief,"reason_full":reason_full,
            "conditions_met":mtf["conditions_met"],"conditions_fail":mtf["conditions_fail"],
            "generated_at":datetime.now(timezone.utc).isoformat(),"expire_days":CB["signal_expire_days"],
            "result":"pending","pnl_twd":0,"status":"active",
            # ★ 修正：2026-10-16——使用者明確要求「我的實際發出來的訊號也是要有
            # 會做空的訊號」，不要為了勝率好看就只會做多。先前（2026-09-28）把
            # 放空一律標成「研究版／不可執行」，等於實務上不會真的發放空訊號。
            # 這裡改由 config.SHORT_EXECUTABLE 控制：預設 True，放空成為正式可
            # 執行訊號、實際推播。保留 short_research_only_reason 這個欄位，但只在
            # 放空被設為不可執行時（SHORT_EXECUTABLE=False）才帶值；可執行時為 None。
            # 「系統目前沒有借券可得性／費率／強制回補／軋空風險資料」這點仍是事實，
            # 改由 telegram_bot.py 以較輕量的放空風險提醒告知，不再謊稱不可執行。
            "executable": True if direction != "sell" else SHORT_EXECUTABLE,
            "short_research_only_reason": (
                "放空門檻尚未經過真實成交資料回測驗證；且系統目前沒有借券可得性、"
                "借券費率、強制回補日、軋空風險等做空必要資料"
            ) if (direction == "sell" and not SHORT_EXECUTABLE) else None,
        }
        logger.info(f"[{ticker}] ✅ {name} {direction} score={score}({grade}) SL={sl:.1f} TP1={tp_info['tp1']:.1f} shares={pos['shares']}")
        return signal
    except Exception as e:
        logger.error(f"generate_signal_tw {ticker}: {e}", exc_info=True); return None
