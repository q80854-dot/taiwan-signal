"""共用交易成本引擎（2026-11-27，週報 P1-2）。

此前同一套成本假設分散在 backtester.calc_tw_pnl（有每筆最低手續費）、shadow 分批出場 pnl_fn 與
shadow 單次出場淨 R（純比例、無最低費）三處各自手寫。這裡收斂成一個函式，以『成本模式』明確區分：

  MODE_RESEARCH（cost-prop-v1）：純比例費率、不套最低手續費、不取整 → 股數相消，用於 Research／
      Champion 的『標準化 R』。與 2026-10-09 起 shadow 的既有口徑相同（數值不變）。
  MODE_SIZED（cost-sized-v1）：每一腳手續費 max(最低手續費, 比例費)，不取整 → 指定資金規模的淨損益，
      與 backtester.calc_tw_pnl 既有口徑相同（數值不變）。
  fee_rounding="floor"（cost-sized-floor-v1）：券商實務「手續費無條件捨去、最低 1 元」（config 註記之
      15 筆成交核對）。尚未接入任何既有路徑——改用會改變歷史數字，需以新版本號另行產出，不覆寫舊結果。

滑價：slippage_in_price=False（預設）時由本函式對進出場價各加減 SLIPPAGE_RATE；若傳入的價格已是含滑價的
實際成交價，設 True 以免重複扣除。
證交稅：課在『真正賣出的那一腳』——做多為出場、做空為進場（融券賣出）。ETF（00 開頭）0.1%、股票 0.3%；
債券 ETF 在停徵期間內為 0（12/31 B5，config.sell_tax_rate），以賣出那一腳的成交日判斷，呼叫端沒給日期時維持 0.1%。
分批出場（12/31 B6）：order_shares＝進場委託的總股數。進場只有一筆委託，最低手續費只收一次，依股數分攤到各腿；
每一出場腿各是一筆委託，各收自己的最低手續費。手續費都高於最低費時，數字與原算法相同。
借券費：僅做空，以賣出腳成交金額 × 年化費率 × 持有日曆天 / 365。
"""
import math
from typing import Dict, Optional

# ★ 2026-12-20（外部審查 B06）：本模組成本口徑的版本日期（回測報表標頭用，不列入 _TRACKED）。
#   2026-12-20：費率與計算式未變；借券費天數由呼叫端決定（回測自該日起從實際成交日起算，見 backtester）。
#   2026-12-31（OWNER-1231-QUANT7 B5、B6）：債券 ETF 停徵期間證交稅 0；分批出場的進場最低手續費只收一次。
#   只用於之後的新結算與重新執行的回測；已結算的紀錄不重算，紀錄上的成本版本可分辨新舊（沒有版本＝舊算法）。
#   2027-01-02（OWNER-0102-BORROW）：費率與計算式未變；正式訊號、影子、挑戰者的放空借券費也改從實際成交日起算（原本從訊號日）。
COST_VERSION = "2027-01-02"

MODE_RESEARCH = "research"
MODE_SIZED = "sized"
COST_VERSIONS = {(MODE_RESEARCH, "none"): "cost-prop-v1",
                 (MODE_SIZED, "none"): "cost-sized-v1",
                 (MODE_SIZED, "floor"): "cost-sized-floor-v1"}


def _rates(code, rates: Optional[Dict], sell_date=None):
    from config import COMMISSION_RATE, SLIPPAGE_RATE, SHORT_BORROW_ANNUAL, MIN_COMMISSION, sell_tax_rate
    r = {"commission": COMMISSION_RATE, "slippage": SLIPPAGE_RATE, "borrow_annual": SHORT_BORROW_ANNUAL,
         "min_fee": MIN_COMMISSION, "sell_tax": sell_tax_rate(code, sell_date)}
    r.update(rates or {})
    return r


def _fee(notional, rate, mode, min_fee, rounding):
    raw = notional * rate
    if rounding == "floor":
        raw = math.floor(raw + 1e-9)
    return max(min_fee, raw) if mode == MODE_SIZED else raw


def trade_cost(entry, exit_price, direction, shares, days_held=0, code=None, *, mode=MODE_SIZED,
               fee_rounding="none", slippage_in_price=False, rates: Optional[Dict] = None,
               open_date=None, exit_date=None, order_shares=None) -> Dict:
    """一筆完整來回（同一股數進、出）的毛利、各項費用與淨損益（TWD，未取整）。
    open_date／exit_date：進、出場成交日，只用來判斷賣出那一腳的證交稅率。
    order_shares：分批出場時進場委託的總股數（進場手續費依總股數計一次、按股數分攤）；沒給＝這一腿就是整筆。"""
    if mode not in (MODE_RESEARCH, MODE_SIZED):
        raise ValueError(f"未知成本模式：{mode}")
    if (mode, fee_rounding) not in COST_VERSIONS:
        raise ValueError(f"不支援的組合：mode={mode} fee_rounding={fee_rounding}")
    buy = direction == "buy"
    r = _rates(code, rates, exit_date if buy else open_date)
    slip = 0.0 if slippage_in_price else r["slippage"]
    if buy:
        eff_in, eff_out = entry * (1 + slip), exit_price * (1 - slip)
        gross = (eff_out - eff_in) * shares
        buy_leg, sell_leg = eff_in, eff_out
    else:                                           # 放空：賣出開倉偏低、回補偏高
        eff_in, eff_out = entry * (1 - slip), exit_price * (1 + slip)
        gross = (eff_in - eff_out) * shares
        buy_leg, sell_leg = eff_out, eff_in
    n = order_shares if order_shares and order_shares > shares > 0 else shares
    open_fee = _fee(eff_in * n, r["commission"], mode, r["min_fee"], fee_rounding)
    if n != shares:
        open_fee *= shares / n
    close_fee = _fee(eff_out * shares, r["commission"], mode, r["min_fee"], fee_rounding)
    buy_fee, sell_fee = (open_fee, close_fee) if buy else (close_fee, open_fee)
    sell_tax = sell_leg * shares * r["sell_tax"]
    borrow = 0.0 if buy else sell_leg * shares * r["borrow_annual"] * max(0, days_held or 0) / 365
    total = buy_fee + sell_fee + sell_tax + borrow
    return {"gross": gross, "buy_fee": buy_fee, "sell_fee": sell_fee, "sell_tax": sell_tax, "borrow": borrow,
            "slippage_twd": abs(entry - eff_in) * shares + abs(exit_price - eff_out) * shares,
            "total_cost": total, "net": gross - total, "eff_entry": eff_in, "eff_exit": eff_out,
            "cost_version": COST_VERSIONS[(mode, fee_rounding)] + ("+staged-orders" if n != shares else ""),
            "assumptions": {"mode": mode, "fee_rounding": fee_rounding,
                            "slippage_in_price": slippage_in_price, **r}}


def net_r(entry_fill, exit_price, direction, planned_risk_per_share, shares=1, days_held=0, code=None, **kw):
    """淨 R＝淨損益 ÷（初始規劃每股風險 × 股數）。分母固定為『初始規劃風險』（|規劃進場−停損|），
    不隨實際成交價或移動停損改變。MODE_RESEARCH 時股數相消；MODE_SIZED 時隨規模而異（size-aware）。"""
    if not planned_risk_per_share or planned_risk_per_share <= 0 or shares <= 0:
        return None
    c = trade_cost(entry_fill, exit_price, direction, shares, days_held, code, **kw)
    return c["net"] / (planned_risk_per_share * shares)


def staged_trade_cost(entry, legs, direction, code=None, *, mode=MODE_SIZED, fee_rounding="none",
                      slippage_in_price=False, rates: Optional[Dict] = None) -> Dict:
    """分批出場依『實際委託』計費：進場一筆（總股數，最低費只收一次）、每一出場腳各一筆。
    legs: [{"price": 出場價, "shares": 股數, "days_held": 天數}]。
    2026-12-31 B6 起，分批模擬逐腿呼叫 trade_cost(order_shares=總股數)，各腿加總與本函式相同（測試對照）。
    本函式沒有成交日參數，證交稅用一般稅率（債券 ETF 停徵要用 trade_cost 並給日期）。"""
    r = _rates(code, rates)
    slip = 0.0 if slippage_in_price else r["slippage"]
    buy = direction == "buy"
    total_sh = sum(int(l["shares"]) for l in legs)
    eff_in = entry * (1 + slip) if buy else entry * (1 - slip)
    open_fee = _fee(eff_in * total_sh, r["commission"], mode, r["min_fee"], fee_rounding)
    open_tax = 0.0 if buy else eff_in * total_sh * r["sell_tax"]
    gross = close_fees = close_tax = borrow = 0.0
    for l in legs:
        sh = int(l["shares"])
        eff_out = l["price"] * (1 - slip) if buy else l["price"] * (1 + slip)
        gross += (eff_out - eff_in) * sh if buy else (eff_in - eff_out) * sh
        close_fees += _fee(eff_out * sh, r["commission"], mode, r["min_fee"], fee_rounding)
        if buy:
            close_tax += eff_out * sh * r["sell_tax"]
        else:
            borrow += eff_in * sh * r["borrow_annual"] * max(0, l.get("days_held") or 0) / 365
    total = open_fee + close_fees + open_tax + close_tax + borrow
    return {"gross": gross, "fees": open_fee + close_fees, "sell_tax": open_tax + close_tax, "borrow": borrow,
            "total_cost": total, "net": gross - total, "shares": total_sh,
            "cost_version": COST_VERSIONS[(mode, fee_rounding)] + "+staged-orders"}
