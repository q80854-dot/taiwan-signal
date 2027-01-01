"""存檔和官方不同時自動改正（2027-01-01 站主核准）：先存原值、兩份官方一致才改、抓不到一律不改。"""
import ast
import json
import pathlib
from datetime import datetime, timedelta, timezone

import pytest

import accuracy_fix as af
import data_fetcher as df
import gap_repair
import market_history as mh
from engine import accuracy
from state_store import store

TPE = timezone(timedelta(hours=8))
DAY = "2031-03-05"
NOW = datetime(2031, 3, 6, 7, 27, tzinfo=TPE)
CODES = [str(1101 + i) for i in range(400)]


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    mh.ensure_tables()
    gap_repair._ensure()

    def wipe():
        with store._conn() as c:
            for t in ("inst_daily_otc", "valuation_daily", "display_fill"):
                c.execute(f"DELETE FROM {t}")
        store.set_meta(af.KEY, None)
        store.set_meta(accuracy.KEY, None)
    wipe()
    monkeypatch.setattr(df, "prev_trading_day", lambda n: DAY)
    yield
    wipe()


def _off():
    return {c: (i + 1, 2, 0, i + 3) for i, c in enumerate(CODES)}


def _full(rows):
    return dict(rows)


def _stored():
    with store._conn() as c:
        return {r["code"]: (r["foreign_net"], r["trust_net"], r["dealer_net"], r["total_net"])
                for r in c.execute("SELECT * FROM inst_daily_otc WHERE trade_date=?", (DAY,)).fetchall()}


def _way(monkeypatch, key, fetch):
    monkeypatch.setitem(af.WAYS, key, (fetch, *af.WAYS[key][1:]))


def _run(monkeypatch, off, fetch, key="inst_otc"):
    """只讓一項有官方原始檔，其他項寫「沒有比」。"""
    import fallback_recon
    monkeypatch.setattr(accuracy, "_raw_gap", lambda k, d: "" if k == key else "還沒有官方原始檔")
    monkeypatch.setattr(fallback_recon, "_rows", lambda k, d: off)
    stored, _pick, names, tol = accuracy.SETS[key]
    monkeypatch.setitem(accuracy.SETS, key, (stored, lambda r: r, names, tol))
    _way(monkeypatch, key, fetch)
    return accuracy.run(NOW, fix=af.apply)


def test_wrong_and_missing_rows_become_official_and_originals_are_kept(monkeypatch):
    off = _off()
    bad = _full(off)
    bad["1101"] = (999, 2, 0, 1001)
    del bad["1102"]
    mh._upsert_codes("inst_daily_otc", af.OTC_COLS, DAY, {**bad, "9999": (7, 7, 7, 21)})
    t = _run(monkeypatch, off, lambda d: _full(off))
    got = _stored()
    assert {c: got[c] for c in CODES} == _full(off) and got["9999"] == (7, 7, 7, 21)      # 官方沒有的股票不刪
    assert store.get_meta(af.KEY)[DAY]["inst_otc"] == {"1101": [999, 2, 0, 1001], "1102": None}
    assert "已自動改成官方數字 2 檔" in t and "1101 外資：存檔 999，官方 1" in t and "1102：原本沒有存" in t and "目標 100%" not in t
    it = {x["key"]: x for x in accuracy.view()["items"]}["inst_otc"]
    assert (it["bad"], it["miss"], it["fixed"], it["pct"]) == (0, 0, 2, 100.0)


def _broken(d):
    raise RuntimeError("HTTP 503")


@pytest.mark.parametrize("fetch", [_broken, lambda d: {}, lambda d: _full({c: (v[0] + 5, *v[1:]) for c, v in _off().items()})])
def test_nothing_changes_when_official_copy_is_missing_or_disagrees(monkeypatch, fetch):
    off = _off()
    bad = {**_full(off), "1101": (999, 2, 0, 1001)}
    mh._upsert_codes("inst_daily_otc", af.OTC_COLS, DAY, bad)
    t = _run(monkeypatch, off, fetch)
    assert _stored() == bad and store.get_meta(af.KEY) is None and "沒有自動改寫" in t and "沒有改正的原因：" in t and "已自動改成" not in t


def test_more_than_half_different_is_left_alone(monkeypatch):
    off = _off()
    bad = {c: (v[0] + 1, *v[1:]) for c, v in _full(off).items()}
    mh._upsert_codes("inst_daily_otc", af.OTC_COLS, DAY, bad)
    t = _run(monkeypatch, off, lambda d: pytest.fail("不該重抓"))
    assert _stored() == bad and "超過一半" in t


def test_no_change_when_originals_cannot_be_saved(monkeypatch):
    off = _off()
    bad = {**_full(off), "1101": (999, 2, 0, 1001)}
    mh._upsert_codes("inst_daily_otc", af.OTC_COLS, DAY, bad)
    real = store.set_meta
    monkeypatch.setattr(store, "set_meta", lambda k, v: False if k == af.KEY else real(k, v))
    _run(monkeypatch, off, lambda d: _full(off))
    assert _stored() == bad


def _diff(a, b):
    return [i for i, (x, y) in enumerate(zip(a, b)) if x != y]


def test_second_fix_same_day_keeps_first_original_and_old_days_are_never_trimmed(monkeypatch):
    off = _off()
    _way(monkeypatch, "inst_otc", lambda d: _full(off))
    store.set_meta(af.KEY, {f"2032-01-{i:02d}": {"at": 1} for i in range(1, 32)} | {f"2032-02-{i:02d}": {"at": 1} for i in range(1, 21)})
    for v in ((999, 2, 0, 1001), (888, 2, 0, 890)):
        af.apply("inst_otc", DAY, {"1101": v}, off, _diff, lambda: {"1101": v})
    log = store.get_meta(af.KEY)
    assert log[DAY]["inst_otc"]["1101"] == [999, 2, 0, 1001] and len(log) == af.KEEP_DAYS


def test_row_updated_by_someone_else_meanwhile_is_left_alone(monkeypatch):
    off = _off()
    _way(monkeypatch, "inst_otc", lambda d: _full(off))
    with pytest.raises(af.NotFixed):
        af.apply("inst_otc", DAY, {"1101": (999, 2, 0, 1001)}, off, _diff, lambda: {"1101": (120, 2, 0, 122)})
    assert store.get_meta(af.KEY) is None


def test_partly_fixed_says_which_one_and_still_reports_the_other(monkeypatch):
    off = _off()
    mh._upsert_codes("inst_daily_otc", af.OTC_COLS, DAY, {**_full(off), "1101": (999, 2, 0, 1001), "1102": (888, 2, 0, 890)})
    t = _run(monkeypatch, off, lambda d: {**_full(off), "1101": (5, 2, 0, 7)})
    top, rest = t.split("以下資料有數字和官方不同")
    assert "1102 外資：存檔 888" in top and "1101" not in top and "1101 外資：存檔 999" in rest and "1102" not in rest


def test_missing_stock_that_cannot_be_filled_is_reported(monkeypatch):
    off = _off()
    mine = _full(off)
    del mine["1102"]
    mh._upsert_codes("inst_daily_otc", af.OTC_COLS, DAY, mine)
    t = _run(monkeypatch, off, _broken)
    assert "缺 1 檔" in t and "1102" in t
    assert accuracy.run(NOW, fix=af.apply) is None                       # 同一天只說一次


def test_listed_stock_fix_uses_the_approved_recheck(monkeypatch):
    import inst_fix
    asked = []
    monkeypatch.setattr(inst_fix, "recheck", lambda st, d: asked.append(d) or None)
    with pytest.raises(af.NotFixed):
        af.apply("inst_tse", DAY, {"1101": None}, _off(), _diff, dict)
    with pytest.raises(af.NotFixed):
        af.apply("inst_tse", DAY, dict.fromkeys(CODES, (9, 9, 9, 9)), _off(), _diff, dict)      # 超過一半：連重抓都不做
    assert asked == [DAY]


def test_margin_merges_into_the_same_day(monkeypatch):
    off = {c: (i + 10, 1) for i, c in enumerate(CODES)}
    gap_repair._put("margin_stk_otc", DAY, {**{c: [v[0], 1] for c, v in off.items()}, "1101": [5, 1]}, "tpex_openapi")
    _run(monkeypatch, off, lambda d: dict(off), "margin_otc")
    got = gap_repair.filled("margin_stk_otc", DAY)[DAY]
    assert got["1101"] == [10, 1] and len(got) == 400


def test_valuation_blank_pe_is_written_back(monkeypatch):
    off = {**{c: (None, 3.0, 1.2) for c in CODES}, CODES[-1]: (9.0, 3.0, 1.2)}      # 正常的官方檔不會整欄空白
    mh._upsert_codes("valuation_daily", af.VAL_COLS, DAY, {**off, "1101": (15.0, 3.0, 1.2)})
    _run(monkeypatch, off, lambda d: off, "valuation_otc")
    assert mh.valuation_on(("1101",), DAY)
    with store._conn() as c:
        assert c.execute("SELECT pe FROM valuation_daily WHERE code='1101' AND trade_date=?", (DAY,)).fetchone()["pe"] is None


def test_unpaid_dividend_zero_is_not_turned_into_blank(monkeypatch):
    """只換不同的那幾欄：存的是 0（未配息）、重抓是空白時，不因為本益比要改就把 0 一起蓋掉。"""
    off = {**{c: (10.0, None, 1.2) for c in CODES}, CODES[-1]: (10.0, 2.0, 1.2)}
    mh._upsert_codes("valuation_daily", af.VAL_COLS, DAY, {**{c: (10.0, 0.0, 1.2) for c in CODES}, CODES[-1]: (10.0, 2.0, 1.2), "1101": (15.0, 0.0, 1.2)})
    _run(monkeypatch, off, lambda d: off, "valuation_otc")
    with store._conn() as c:
        r = c.execute("SELECT pe, yield_pct FROM valuation_daily WHERE code='1101' AND trade_date=?", (DAY,)).fetchone()
    assert (r["pe"], r["yield_pct"]) == (10.0, 0.0)


def test_raw_rows_and_refetch_use_the_same_columns():
    """原始檔的一列和重抓的一列，欄位數要一樣，寫進去的每一欄才都核對過。"""
    k = {n: "12,000" for n in accuracy._F_OTC}
    assert accuracy.SETS["inst_otc"][1](k) == (12, 12, -12, 12) and len(af.OTC_COLS) == len(accuracy.SETS["inst_otc"][2])
    row = {f"f{i}": str(i) for i in range(12)}
    assert accuracy.SETS["margin_tse"][1](row) == (6.0, 5.0)


def test_fetchers_only_take_the_asked_day(monkeypatch):
    import fundamentals as fu
    import official_pack as op
    r = lambda c, d: {"SecuritiesCompanyCode": c, "Date": d, "MarginPurchaseBalance": "12", "MarginPurchaseBalancePreviousDay": "10"}
    monkeypatch.setattr(op, "_get_list", lambda *a, **k: [r("6488", "1200305"), r("5347", "1200304")])
    assert af._margin_otc(DAY) == {"6488": (12, 10)}
    monkeypatch.setattr(op, "_tpex_inst_rows", lambda: {c: {"date": d, "foreign": 1, "trust": 2, "dealer": 3, "total": 6} for c, d in (("6488", DAY), ("5347", "2031-03-04"))})
    assert af._inst_otc(DAY) == {"6488": (1, 2, 3, 6)}
    monkeypatch.setattr(fu, "_fetch_tpex_valuation", lambda: {"6488": {"pe": 10.0, "yield_pct": 1.0, "pb": 2.0, "date": DAY},
                                                              "5347": {"pe": 9.0, "yield_pct": 1.0, "pb": 2.0, "date": "2031-03-04"}})
    assert af._valuation_otc(DAY) == {"6488": (10.0, 1.0, 2.0)}


def test_scan_code_never_touches_the_fixed_tables():
    root = pathlib.Path(af.__file__).parent
    for f in ("scanner.py", "signal_engine.py", "risk_manager.py", "fund_score.py", "backtest.py"):
        p = root / f
        if not p.exists():
            continue
        src = p.read_text(encoding="utf-8")
        assert not any(w in src for w in ("accuracy_fix", "inst_daily_otc", "valuation_daily", "margin_stk_", "market_history")), f
    assert {n.name for n in ast.parse((root / "accuracy_fix.py").read_text(encoding="utf-8")).body if isinstance(n, ast.FunctionDef)} >= {"apply"}
    assert set(af.WAYS) | {"inst_tse"} == set(accuracy.SETS) and json.dumps(sorted(af.WAYS))


def test_a_whole_empty_official_column_never_wipes_what_we_have(monkeypatch):
    """官方改了欄位名稱時那一欄整欄讀不到：就算不同的不到一半，也不可以拿來把存檔清成空白。"""
    off = {c: (i + 1, None, 0, i + 3) for i, c in enumerate(CODES)}
    with pytest.raises(af.NotFixed, match="一整欄沒有數字"):
        af.apply("inst_otc", DAY, {"1101": (1, 2, 0, 3)}, off, _diff, lambda: pytest.fail("不該往下走"))


def test_revenue_check_from_another_day_is_not_counted_as_today():
    import time
    old = store.get_meta("cross_check")
    row = {"key": "revenue", "basis": "2026-11", "checked": 900, "n_bad": 0, "skip": "", "bad": []}
    try:
        store.set_meta("cross_check", {"at": time.time() - 60, "rows": [row]})
        assert accuracy._others(DAY)["revenue"]["skip"] == ""
        store.set_meta("cross_check", {"at": time.time() - 86400, "rows": [row]})
        assert accuracy._others(DAY)["revenue"]["skip"] == "這次沒有核對"
    finally:
        store.set_meta("cross_check", old)
