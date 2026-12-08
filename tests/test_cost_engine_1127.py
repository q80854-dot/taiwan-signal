"""週報 2026-11-27 P1-2：共用成本引擎。(1) 與重構前三份手寫算式逐筆等值（舊結果不被無版本覆寫）；
(2) 規格數值；(3) 分批出場、放空、ETF、滑價不重複扣除。純單元，不需市場資料。"""
import itertools
import pytest
import costs
from config import COMMISSION_RATE as C, SLIPPAGE_RATE as S, SHORT_BORROW_ANNUAL as B, MIN_COMMISSION as M, sell_tax_rate


# ── 重構前的原始算式（逐字保留作對照）──
def legacy_calc_tw_pnl(entry, close, direction, shares, days_held=0, code=None):
    if direction == "buy":
        ee, ex = entry * (1 + S), close * (1 - S); gross = (ex - ee) * shares; bl, sl = ee, ex
    else:
        ee, ex = entry * (1 - S), close * (1 + S); gross = (ee - ex) * shares; bl, sl = ex, ee
    bf = max(M, bl * shares * C); sf = max(M, sl * shares * C)
    tax = sl * shares * sell_tax_rate(code)
    bor = sl * shares * B * max(days_held, 0) / 365 if direction == "sell" else 0
    return round(gross - bf - sf - tax - bor, 0)


def legacy_shadow_pnl(entry, exit_price, direction, shares, days_held=0, code=None):
    T = sell_tax_rate(code); buy = direction == "buy"
    ei = entry * (1 + S) if buy else entry * (1 - S); eo = exit_price * (1 - S) if buy else exit_price * (1 + S)
    gross = (eo - ei) * shares if buy else (ei - eo) * shares
    sleg = eo if buy else ei
    cost = (ei * C + eo * C + sleg * T) * shares
    bor = sleg * shares * B * max(0, days_held) / 365 if not buy else 0
    return gross - cost - bor


def legacy_shadow_net_r(fill, exitp, direction, risk, days_held, code):
    buy = direction == "buy"
    ef = fill * (1 + S) if buy else fill * (1 - S); ee = exitp * (1 - S) if buy else exitp * (1 + S)
    gr = (ee - ef) / risk if buy else (ef - ee) / risk
    sleg = ee if buy else ef
    cps = ef * C + ee * C + sleg * sell_tax_rate(code)
    bps = sleg * B * days_held / 365 if not buy else 0
    return gr - (cps + bps) / risk


CASES = list(itertools.product([12.3, 100.0, 987.0], [0.9, 1.0, 1.13], ["buy", "sell"], [1, 333, 1000, 25000],
                               [0, 7, 45], [None, "2330.TW", "0050"]))


@pytest.mark.parametrize("px,mv,d,sh,days,code", CASES)
def test_refactor_is_numerically_identical(px, mv, d, sh, days, code):
    from backtester import calc_tw_pnl
    from shadow import _shadow_staged_pnl_factory
    ex = px * mv
    assert calc_tw_pnl(px, ex, d, sh, days, code) == legacy_calc_tw_pnl(px, ex, d, sh, days, code)
    assert _shadow_staged_pnl_factory(code)(px, ex, d, sh, days) == pytest.approx(legacy_shadow_pnl(px, ex, d, sh, days, code), abs=1e-6)
    risk = px * 0.05
    assert costs.net_r(px, ex, d, risk, 1, days, code, mode=costs.MODE_RESEARCH) == \
        pytest.approx(legacy_shadow_net_r(px, ex, d, risk, days, code), abs=1e-12)


def test_spec_300_twd_round_trip_fees():
    """單邊 300 元、相同買賣金額：純比例來回 0.855、最低費模式 2 元，差 1.145（未取整、不含稅與滑價）。"""
    kw = dict(slippage_in_price=True, rates={"sell_tax": 0.0})
    prop = costs.trade_cost(300, 300, "buy", 1, mode=costs.MODE_RESEARCH, **kw)
    sized = costs.trade_cost(300, 300, "buy", 1, mode=costs.MODE_SIZED, **kw)
    assert prop["buy_fee"] + prop["sell_fee"] == pytest.approx(0.855)
    assert sized["buy_fee"] + sized["sell_fee"] == pytest.approx(2.0)
    assert (sized["total_cost"] - prop["total_cost"]) == pytest.approx(1.145)


def test_large_notional_min_fee_irrelevant_and_floor_mode():
    a = costs.trade_cost(1000, 1000, "buy", 10000, mode=costs.MODE_RESEARCH, slippage_in_price=True)
    b = costs.trade_cost(1000, 1000, "buy", 10000, mode=costs.MODE_SIZED, slippage_in_price=True)
    assert a["total_cost"] == pytest.approx(b["total_cost"])
    f = costs.trade_cost(811, 811, "buy", 1, mode=costs.MODE_SIZED, fee_rounding="floor", slippage_in_price=True)
    assert f["buy_fee"] == 1 and f["cost_version"] == "cost-sized-floor-v1"   # 811×0.1425%=1.155 → 1
    g = costs.trade_cost(3196, 3196, "buy", 1, mode=costs.MODE_SIZED, fee_rounding="floor", slippage_in_price=True)
    assert g["buy_fee"] == 4                                                    # 4.554 → 4（config 註記的實際成交）
    with pytest.raises(ValueError):
        costs.trade_cost(1, 1, "buy", 1, mode=costs.MODE_RESEARCH, fee_rounding="floor")


def test_etf_vs_stock_tax_and_short_tax_on_entry_leg_and_borrow():
    s = costs.trade_cost(100, 100, "buy", 1000, code="2330", slippage_in_price=True)
    e = costs.trade_cost(100, 100, "buy", 1000, code="0050", slippage_in_price=True)
    assert s["sell_tax"] == pytest.approx(300) and e["sell_tax"] == pytest.approx(100)
    sh = costs.trade_cost(100, 80, "sell", 1000, days_held=73, code="2330", slippage_in_price=True)
    assert sh["sell_tax"] == pytest.approx(100 * 1000 * 0.003)                  # 稅課在融券賣出（進場）腳
    assert sh["borrow"] == pytest.approx(100 * 1000 * 0.04 * 73 / 365)
    assert sh["gross"] == pytest.approx(20000)
    assert costs.trade_cost(100, 120, "buy", 1000, days_held=73)["borrow"] == 0


def test_slippage_not_double_counted():
    a = costs.trade_cost(100, 110, "buy", 1000)                           # 由引擎套滑價
    b = costs.trade_cost(100 * (1 + S), 110 * (1 - S), "buy", 1000, slippage_in_price=True)   # 已含滑價的成交價
    assert a["net"] == pytest.approx(b["net"])
    assert b["slippage_twd"] == 0 and a["slippage_twd"] > 0


def test_gross_fees_net_reconcile():
    c = costs.trade_cost(57.3, 61.2, "sell", 2000, days_held=11, code="2603")
    assert c["net"] == pytest.approx(c["gross"] - c["buy_fee"] - c["sell_fee"] - c["sell_tax"] - c["borrow"])
    assert c["total_cost"] == pytest.approx(c["buy_fee"] + c["sell_fee"] + c["sell_tax"] + c["borrow"])


def test_net_r_denominator_is_planned_risk_and_size_aware():
    # 實際成交價 101（跳空），分母仍為初始規劃風險 |100−95|=5
    r = costs.net_r(101, 110, "buy", 5.0, 1, mode=costs.MODE_RESEARCH, slippage_in_price=True, rates={"sell_tax": 0, "commission": 0})
    assert r == pytest.approx(9 / 5)
    small = costs.net_r(100, 110, "buy", 5.0, 3, mode=costs.MODE_SIZED)
    big = costs.net_r(100, 110, "buy", 5.0, 3000, mode=costs.MODE_SIZED)
    research = costs.net_r(100, 110, "buy", 5.0, 3, mode=costs.MODE_RESEARCH)
    assert small < big and big == pytest.approx(research, abs=1e-9)          # 小額受最低費拖累；大額與 Research 一致
    assert costs.net_r(100, 110, "buy", 0, 1) is None


def test_staged_orders_charge_entry_min_fee_once():
    legs = [{"price": 105, "shares": 1, "days_held": 3}, {"price": 110, "shares": 1, "days_held": 5},
            {"price": 95, "shares": 1, "days_held": 9}]
    st = costs.staged_trade_cost(100, legs, "buy", mode=costs.MODE_SIZED, slippage_in_price=True)
    per_leg = sum(costs.trade_cost(100, l["price"], "buy", 1, mode=costs.MODE_SIZED, slippage_in_price=True)["net"] for l in legs)
    assert st["gross"] == pytest.approx(10) and st["shares"] == 3
    assert st["net"] - per_leg == pytest.approx(2 * M)          # 逐腳來回會多收 2 次進場最低費
    big = [dict(l, shares=1000) for l in legs]                  # 大額時兩者一致
    st2 = costs.staged_trade_cost(100, big, "buy", mode=costs.MODE_SIZED)
    pl2 = sum(costs.trade_cost(100, l["price"], "buy", 1000, l["days_held"], mode=costs.MODE_SIZED)["net"] for l in big)
    assert st2["net"] == pytest.approx(pl2)


def test_staged_short_remaining_shares_and_borrow_per_leg():
    legs = [{"price": 95, "shares": 1000, "days_held": 10}, {"price": 90, "shares": 2000, "days_held": 30}]
    st = costs.staged_trade_cost(100, legs, "sell", code="2330", mode=costs.MODE_RESEARCH, slippage_in_price=True)
    assert st["gross"] == pytest.approx(5 * 1000 + 10 * 2000)
    assert st["borrow"] == pytest.approx(100 * 1000 * B * 10 / 365 + 100 * 2000 * B * 30 / 365)
    assert st["sell_tax"] == pytest.approx(100 * 3000 * 0.003)


def test_same_fill_sequence_same_output_across_modules():
    """驗收：同一成交序列＋同一成本模式，backtester／shadow／成本引擎輸出一致。"""
    from backtester import calc_tw_pnl
    from shadow import _shadow_staged_pnl_factory
    assert calc_tw_pnl(88.8, 93.1, "buy", 1234, 5, "2317") == round(costs.trade_cost(88.8, 93.1, "buy", 1234, 5, "2317")["net"], 0)
    assert _shadow_staged_pnl_factory("2317")(88.8, 93.1, "buy", 1234, 5) == \
        costs.trade_cost(88.8, 93.1, "buy", 1234, 5, "2317", mode=costs.MODE_RESEARCH)["net"]
