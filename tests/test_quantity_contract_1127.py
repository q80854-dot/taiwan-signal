"""週報 2026-11-27 P1-1：股數／張數資料契約回歸測試（純單元，不需市場資料）。"""
import math
import pytest
import quantity as q
from quantity import resolve_shares, SCHEMA_DB_ROW as DB, SCHEMA_ENGINE as EN


@pytest.mark.parametrize("rec,schema,exp", [
    ({"suggested_shares": 1}, None, 1),
    ({"suggested_shares": 999}, None, 999),
    ({"suggested_shares": 1000, "suggested_lots": 1.0}, EN, 1000),
    ({"suggested_lots": 1.5}, EN, 1500),             # 1.5 張
    ({"suggested_lots": 0.999}, EN, 999),
    ({"suggested_lots": 2500}, DB, 2500),            # 舊版 DB 欄位實存股數
    ({"suggested_shares": 2500, "suggested_lots": 2500}, DB, 2500),
])
def test_resolves_by_schema_not_magnitude(rec, schema, exp):
    r = resolve_shares(rec, schema)
    assert r.status == "ok" and r.shares == exp


def test_same_value_different_schema_differs_and_unknown_fails_closed():
    assert resolve_shares({"suggested_lots": 1}, EN).shares == 1000
    assert resolve_shares({"suggested_lots": 1}, DB).shares == 1
    r = resolve_shares({"suggested_lots": 1})           # 不依大小猜
    assert r.status == "unknown_unit" and r.shares is None and not r.trusted


def test_missing_vs_zero():
    assert resolve_shares({}).status == "missing"
    z = resolve_shares({"suggested_shares": 0})
    assert z.status == "zero" and z.shares == 0 and z.trusted
    assert resolve_shares({"suggested_lots": 0}, DB).status == "zero"


@pytest.mark.parametrize("rec,schema", [
    ({"suggested_shares": -5}, None),
    ({"suggested_shares": float("nan")}, None),
    ({"suggested_shares": math.inf}, None),
    ({"suggested_shares": 10.5}, None),
    ({"suggested_shares": True}, None),
    ({"suggested_shares": "abc"}, None),
    ({"suggested_lots": 1.5}, DB),                       # DB 欄位存股數，不可能是 1.5 股
    ({"suggested_lots": 0.0005}, EN),                    # 0.5 股
])
def test_invalid_rejected(rec, schema):
    r = resolve_shares(rec, schema)
    assert r.status == "invalid" and r.shares is None


def test_conflict_rejected_and_unknown_schema():
    assert resolve_shares({"suggested_shares": 100, "suggested_lots": 1}, EN).status == "conflict"
    assert resolve_shares({"suggested_shares": 1000, "suggested_lots": 1}, DB).status == "conflict"
    assert resolve_shares({"suggested_shares": 1, "qty_unit_schema": "v9"}).status == "unknown_unit"


def test_with_share_units_marks_schema_and_does_not_truncate():
    from state_store import with_share_units
    r = with_share_units({"id": "a", "suggested_lots": 2500})
    assert r["qty_unit_schema"] == DB and r["suggested_shares"] == 2500
    bad = with_share_units({"id": "b", "suggested_lots": 1.5})
    assert bad.get("suggested_shares") is None and resolve_shares(bad).status == "invalid"


def test_save_shares_never_writes_lots_as_shares_or_fabricates():
    from state_store import _save_shares
    assert _save_shares({"suggested_shares": 1500, "suggested_lots": 1.5}) == 1500
    assert _save_shares({"suggested_lots": 1.5}) == 1500          # 記憶體訊號：張→股（舊碼會寫 1.5）
    assert _save_shares({}) is None                                # 舊碼會捏造 1 股
    assert _save_shares({"suggested_shares": 100, "suggested_lots": 1}) is None


# ── 資金／風險檢查（scanner._cash_risk_fit）──
def _new_sig(ticker="2330", px=100.0, stop=95.0, shares=1000, direction="buy"):
    return {"ticker": ticker, "entry_price": px, "stop_loss": stop, "direction": direction,
            "suggested_shares": shares, "suggested_lots": round(shares / 1000, 3),
            "qty_unit_schema": EN, "risk_twd": shares * abs(px - stop)}


def _fit(sigs, positions):
    from scanner import TWScanEngine as TaiwanStockScanner
    return TaiwanStockScanner._cash_risk_fit(sigs, positions)


def test_lots_1_with_missing_shares_counts_100000_not_100():
    """週報假設情境：股價 100、張數 1、shares 缺。舊 fallback 占用 100 元；現在依 schema 正確占用 100,000，
    無 schema 則 fail closed。"""
    from config import ACCOUNT_BALANCE_TWD as BAL
    pos_engine = {"id": "p1", "entry_price": 100.0, "stop_loss": 95.0, "suggested_lots": 1, "qty_unit_schema": EN, "risk_twd": 5000}
    # 新單需要 (BAL-100000)+1 元以上的現金才會被下修：用整個餘額測
    big = _new_sig(px=100.0, stop=99.0, shares=int(BAL // 100))
    kept, err = _fit([big], [pos_engine])
    assert err is None and kept[0]["suggested_shares"] == int((BAL - 100000) // 100)
    kept, err = _fit([_new_sig()], [{"id": "p2", "entry_price": 100.0, "stop_loss": 95.0, "suggested_lots": 1, "risk_twd": 5000}])
    assert kept == [] and "unknown_unit" in err


@pytest.mark.parametrize("bad", [
    {"id": "x", "entry_price": 100.0, "stop_loss": 95.0, "qty_unit_schema": DB, "risk_twd": 1},             # 缺
    {"id": "x", "entry_price": 100.0, "stop_loss": 95.0, "suggested_shares": -1, "risk_twd": 1},            # 負
    {"id": "x", "entry_price": 100.0, "stop_loss": 95.0, "suggested_shares": 10, "suggested_lots": 99, "qty_unit_schema": DB},  # 衝突
    {"id": "x", "entry_price": None, "stop_loss": 95.0, "suggested_shares": 10, "risk_twd": 1},             # 進場價缺
])
def test_unresolvable_position_blocks_new_risk(bad):
    kept, err = _fit([_new_sig()], [bad])
    assert kept == [] and err


def test_zero_share_position_is_allowed_and_occupies_nothing():
    kept, err = _fit([_new_sig(shares=100)], [{"id": "z", "entry_price": 100.0, "stop_loss": 95.0,
                                               "suggested_shares": 0, "qty_unit_schema": DB, "risk_twd": 0}])
    assert err is None and kept[0]["suggested_shares"] == 100


def test_missing_risk_twd_is_not_treated_as_zero():
    """缺 risk_twd 不可當 0。原 11/27 版本以股數×停損距離重算；12/06 站主核准 W08(b) 改為更保守的
    fail-closed（本次新訊號不發、通知站主），以較晚核准的 W08(b) 為準。"""
    from config import ACCOUNT_BALANCE_TWD as BAL
    from risk_manager import open_risk_cap
    cap = BAL * open_risk_cap()
    pos = {"id": "r", "entry_price": 100.0, "stop_loss": 90.0, "suggested_shares": int(cap // 10), "qty_unit_schema": DB}
    kept, err = _fit([_new_sig(shares=10)], [pos])
    assert kept == [] and err and "risk_twd" in err


def test_short_and_long_mixed_short_proceeds_not_free_cash():
    from config import ACCOUNT_BALANCE_TWD as BAL
    short = {"id": "s", "direction": "sell", "entry_price": 100.0, "stop_loss": 105.0,
             "suggested_shares": int(BAL // 100), "qty_unit_schema": DB, "risk_twd": 0}
    kept, err = _fit([_new_sig(shares=10)], [short])              # 放空占滿現金 → 新多單沒有現金
    assert err is None and kept == []


def test_same_batch_multiple_orders_share_one_risk_budget_boundary():
    from config import ACCOUNT_BALANCE_TWD as BAL
    from risk_manager import open_risk_cap
    cap = BAL * open_risk_cap()
    n = int(cap // 5)                                               # 每股風險 5：剛好用滿上限
    a, b = _new_sig("A", shares=n), _new_sig("B", shares=10)
    kept, err = _fit([a, b], [])
    assert err is None and [s["ticker"] for s in kept] == ["A"]   # 邊界：剛好等於上限允許；第二筆無額度
    assert sum(s["risk_twd"] for s in kept) <= cap


def test_fit_to_cash_rejects_invalid_quantity():
    from signal_engine import fit_to_cash
    assert fit_to_cash({"entry_price": 100.0, "stop_loss": 95.0}, 1e6, 1e6) is None
    assert fit_to_cash({"entry_price": 100.0, "stop_loss": 95.0, "suggested_shares": 10, "suggested_lots": 5}, 1e6, 1e6) is None
    assert fit_to_cash({"entry_price": 0, "stop_loss": 95.0, "suggested_shares": 10}, 1e6, 1e6) is None


def test_portfolio_risk_reports_unresolved_instead_of_silently_dropping():
    import risk_manager as rm
    out = rm.portfolio_risk([{"id": 7, "code": "2330", "suggested_lots": 3, "entry_price": 600, "stop_loss": 570}],
                            balance=1_000_000)
    assert out["n"] == 0 and out["qty_unresolved"][0]["status"] == "unknown_unit"


def test_scanner_and_risk_panel_agree_on_same_position():
    """驗收：同一持倉在 scanner（資金占用）與 risk（組合曝險）計算一致。"""
    import risk_manager as rm
    from state_store import with_share_units
    row = with_share_units({"id": 9, "code": "2317", "suggested_lots": 2000, "entry_price": 100.0,
                            "stop_loss": 95.0, "direction": "buy", "risk_twd": 10000})
    pr = rm.portfolio_risk([dict(row)], balance=1_000_000)
    assert pr["worst_case_loss"] == 10000
    assert q.shares_or_raise(dict(row)) * row["entry_price"] == 200000


# ═══════ 12/08 移植後獨立審查修正 ═══════
def test_fit_to_cash_marks_engine_schema_so_save_never_nulls():
    """LOW-3：DB 列（db_row_v1）送進 fit_to_cash 縮股後，suggested_lots 已是張數，schema 必須改標 engine_v1。"""
    from signal_engine import fit_to_cash
    from state_store import _save_shares
    sig = {"ticker": "ZZQ1.TW", "direction": "buy", "entry_price": 100.0, "stop_loss": 95.0,
           "suggested_shares": 1000, "suggested_lots": 1000, "qty_unit_schema": DB}
    out = fit_to_cash(sig, 50000, 10 ** 9)
    assert out["suggested_shares"] == 500 and out["qty_unit_schema"] == "engine_v1"
    assert _save_shares(out) == 500


def test_portfolio_risk_unresolved_only_is_not_reported_as_empty():
    """MEDIUM-1：只有股數無法解析的部位時，不可回成「目前無開倉部位」。"""
    from risk_manager import portfolio_risk
    d = portfolio_risk([{"id": 1, "ticker": "ZZQ2.TW", "entry_price": 100.0, "stop_loss": 95.0,
                         "suggested_lots": None, "suggested_shares": None, "qty_unit_schema": DB, "risk_twd": 500}])
    assert d["n"] == 0 and d["worst_case_incomplete"] is True and d["qty_unresolved"]
    assert d["qty_unresolved"][0]["code"] == "ZZQ2.TW" and "目前無開倉部位" not in d["message"]
    js = open("templates/dashboard/39-learning-positions.js", encoding="utf-8").read()
    assert "(d.qty_unresolved||[]).length" in js


def test_settlement_quarantine_alerts_owner_once(monkeypatch):
    """LOW-MEDIUM-2：結算隔離（股數不明或 0）要通知站主，且同一筆只通知一次。"""
    import scanner, state_store, telegram_bot
    from quantity import resolve_shares
    sent, seen = [], set()
    monkeypatch.setattr(state_store.store, "claim_notice", lambda k, ttl=600: (k not in seen) and not seen.add(k))
    monkeypatch.setattr(telegram_bot, "send_alert", lambda msg, *a, **k: sent.append((msg, k)))
    sig = {"id": "q1", "ticker": "ZZQ3.TW", "suggested_lots": 0, "qty_unit_schema": DB}
    qr = resolve_shares(sig)
    scanner._alert_qty_quarantine(sig, qr)
    scanner._alert_qty_quarantine(sig, qr)
    assert len(sent) == 1 and "為 0" in sent[0][0] and sent[0][1].get("private") is True
