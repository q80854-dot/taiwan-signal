"""12/30 站主核准先準備的五項修正：除息日補接 K 棒、當沖比重取最新一天、法人只來一部分、估值與財報比率重啟後可讀回、負淨值 ROE。"""
import datetime as dt

import pytest

import calendar_events
import data_fetcher as df
import finmind_data
import fund_score
import fundamentals as fu
import stock_universe as su
from state_store import store

DAY, PREV = "2026-12-30", "2026-12-29"
NOW = dt.datetime(2026, 12, 30, 16, 30)


# ───────── ① 除權息日補接官方 K 棒 ─────────
@pytest.fixture
def bar(monkeypatch):
    wrote, box = [], {"last": None, "ob": None, "ex": []}
    monkeypatch.setattr(su, "get_official_bar", lambda c: box["ob"])
    monkeypatch.setattr(store, "get_cached_ohlcv_bars", lambda *a, **k: [box["last"]] if box["last"] else [])
    monkeypatch.setattr(store, "upsert_ohlcv_bars", lambda t, k, b: wrote.append(b[0]["close"]))
    monkeypatch.setattr(calendar_events, "get_ex_dividend", lambda days=60: {"items": [{"code": c, "date": DAY} for c in box["ex"]]})
    monkeypatch.setattr(df, "prev_trading_day", lambda now: PREV)
    monkeypatch.setattr(df, "_OBAR_HELD_KEY", f"held_{id(wrote)}")
    monkeypatch.setattr(df, "_obar_held", {"load": True, "days": {}})
    monkeypatch.setattr(df, "_exdiv_day", {"day": None, "codes": frozenset(), "at": 0.0})
    monkeypatch.setattr(df, "_obar_stats", {"checked": 0, "replaced": 0, "appended": 0, "held": 0, "mismatch": 0, "by_source": {}, "samples": [], "at": None})

    def run(close, change="same", src="OpenAPI", last=(PREV, 100.0), ex=(), day=DAY):
        wrote.clear()
        df._exdiv_day.update(day=None)
        chg = {} if src == "MIS" else {"change": close - 100.0 if change == "same" else change}
        box.update(ob={"date": day, "open": close, "high": close, "low": close, "close": close, "volume": 10, "source": src, **chg},
                   last={"bar_date": last[0], **dict.fromkeys(("open", "high", "low", "close"), last[1]), "volume": 1} if last else None, ex=list(ex))
        df._apply_official_bar("9001.TW")
        return list(wrote)
    return run


def test_normal_day_still_appends(bar):
    assert bar(103.0) == [103.0] and bar(90.0) == [90.0]                    # 跌停也照接
    assert bar(103.0, src="MIS") == [103.0]                    # 只有盤後即時報價、名單上沒有
    assert bar(50.0, last=None) == [50.0]


@pytest.mark.parametrize("kw", [dict(ex=["9001"], change=None), dict(ex=["9001"], src="MIS"),
                                dict(change=1.0),                              # 參考價 94 不是 100
                                dict(change=0.0)])                              # 開放資料除息日價差寫 0
def test_ex_dividend_day_is_not_appended_as_a_drop(bar, kw):
    assert bar(95.0, **kw) == [] and df._obar_stats["held"] == 1 and df._obar_stats["appended"] == 0


def test_capital_reduction_is_held_but_a_missing_change_column_is_not(bar):
    assert bar(103.0, change=None) == [103.0]                                # 只是漲跌欄缺值：照接，不讓整個市場停掉
    assert bar(160.0, change=None) == []                                     # 不比價、價差 60%


def test_same_day_is_checked_again_when_the_change_column_arrives(bar):
    assert bar(108.0, ex=["9001"]) == [] and bar(108.0) == [108.0]


def test_same_day_replace_is_unchanged(bar):
    assert bar(95.0, change=None, ex=["9001"], last=(DAY, 95.5)) == [95.0]


def test_day_after_is_still_held_until_adjusted_prices_arrive(bar):
    assert bar(95.0, ex=["9001"], change=None) == []
    df._obar_held.update(load=True, days={})                                 # 重啟
    nxt = "2026-12-31"
    assert bar(96.0, change=1.0, day=nxt) == []                               # 還原價還停在 12/29：不能把 12/31 直接接上去
    assert bar(96.0, change=1.0, day=nxt, last=(DAY, 95.0)) == [96.0]         # 還原價更新到除息日之後恢復


def test_finmind_fill_stops_at_an_ex_dividend_day(bar, monkeypatch):
    bar(103.0)                                                               # 快取最後一根：12/29 收 100
    got, bars = [], lambda ref: [{"date": DAY, "close": 95.0, "change": 95.0 - ref}, {"date": "2026-12-31", "close": 96.0, "change": 1.0}]
    monkeypatch.setattr(df, "prev_trading_day", lambda now: {DAY: PREV, "2026-12-31": DAY}[now.strftime("%Y-%m-%d")])
    monkeypatch.setattr(store, "get_ohlcv_last_date", lambda *a: PREV)
    monkeypatch.setattr(store, "upsert_ohlcv_bars", lambda t, k, b: got.extend(x["close"] for x in b))
    for ref, n in ((94.0, 0), (100.0, 2)):
        monkeypatch.setattr(finmind_data, "newer_bars", lambda c, l, r=ref: bars(r))
        assert df.fill_from_finmind("9001.TW") == n and len(got) == n


def test_exdiv_list_failure_keeps_the_old_rule(bar, monkeypatch):
    monkeypatch.setattr(calendar_events, "get_ex_dividend", lambda days=60: 1 / 0)
    assert bar(103.0) == [103.0]


# ───────── ② 上櫃當沖比重 ─────────
@pytest.mark.parametrize("order", [1, -1])
def test_daytrading_uses_the_latest_date(monkeypatch, order):
    rows = [{"Date": d, "DayTradingVolumeOfTheMarket": v} for d, v in (("1151228", "40%"), ("1151229", "41%"), ("1151230", "42%"))][::order]
    monkeypatch.setattr(fu, "_cache", {})
    monkeypatch.setattr(fu.source_client, "get", lambda *a, **k: type("R", (), {"status_code": 200, "json": lambda s: rows})())
    r = fu.fetch_market_daytrading_overlay()
    assert (r["date"], r["volume_pct_of_market"]) == ("1151230", 42.0)
    fu._cache.clear()
    rows[:] = [{"Date": "", "DayTradingVolumeOfTheMarket": "9%"}]
    assert fu.fetch_market_daytrading_overlay() == {}


# ───────── ③ 三大法人只來一部分 ─────────
def test_partial_inst_batch():
    assert [df.inst_partial({str(i): 1 for i in range(n)}) for n in (0, 1, 999, 1000, 1330)] == [False, True, True, False, False]


# ───────── ④ 估值、財報比率重啟後讀回 ─────────
@pytest.fixture
def cold(monkeypatch):
    box = {"tw": {}, "tp": {}, "now": NOW}
    monkeypatch.setattr(fu, "_cache", {})
    monkeypatch.setattr(fu, "_history_save", lambda *a, **k: None)
    monkeypatch.setattr(fu, "_taipei_now", lambda: box["now"])
    monkeypatch.setattr("freshness.is_trading_day", lambda d, *a: d.weekday() < 5)
    monkeypatch.setattr(fu, "_fetch_twse_valuation_web", lambda: box["tw"])
    monkeypatch.setattr(fu, "_fetch_twse_valuation", lambda: {})
    monkeypatch.setattr(fu, "_fetch_tpex_valuation", lambda: box["tp"])
    return box                                    # 存進資料庫的那份每個測試各用各的（conftest._no_shared_leftovers）


def _v(pe, src="twse_web", day=PREV):
    return {"pe": pe, "pb": 1.0, "yield_pct": 2.0, "date": day, "source": src}


def test_valuation_survives_restart_with_its_own_date(cold):
    cold.update(tw={"9001": _v(12.0)}, tp={"9002": _v(20.0, "tpex_openapi")})
    normal = fu._valuation_entry()
    assert normal["failed"] == [] and normal["data"]["9001"] == _v(12.0)                       # 來源正常：內容和以前一樣
    fu._cache.clear(); cold.update(tw={}, tp={"9002": _v(21.0, "tpex_openapi", DAY)})
    e = fu._valuation_entry()
    assert e["failed"] == ["上市"] and e["data"]["9001"] == dict(_v(12.0), stale=True) and e["data"]["9002"]["pe"] == 21.0
    fu._cache.clear(); cold.update(tp={}, now=NOW + dt.timedelta(days=12))
    assert fu._valuation_entry()["data"] == {}                                                  # 超過 5 個交易日不用


def test_small_valuation_batch_does_not_replace_the_full_one(cold):
    cold.update(tw={f"9{i:03d}": _v(10.0) for i in range(10)})
    fu._valuation_entry(); fu._cache.clear()
    cold.update(tw={"9001": _v(11.0, day=DAY)})
    fu._valuation_entry()
    assert len(store.get_meta(fu._VAL_LAST_KEY + "上市")) == 10


def test_profitability_parts_survive_restart(cold, monkeypatch):
    monkeypatch.setattr(fu, "_pq_none", lambda fn, m: False)

    def ci(): ...
    def ins(): ...
    a, b = {"9001": {"period": "115Q3"}}, {"9002": {"period": "115Q3"}}
    ans = {"ci": a, "ins": b}
    run = lambda: fu._pq_parts_fetch("pq_parts_L", (ci, ins), lambda fn: ans.get(fn.__name__) or {})
    assert run() == ({"ci": a, "ins": b}, [])
    fu._cache.clear(); ans.pop("ci"); ans["ins"] = b2 = {"9002": {"period": "115Q4"}}; cold["now"] += dt.timedelta(days=10)
    assert run() == ({"ci": a, "ins": b2}, ["ci"])                                              # 抓到的那一類照用新的，抓不到的讀回上一份
    fu._cache.clear(); ans.clear(); cold["now"] += dt.timedelta(days=6)
    assert run() == ({"ins": b2}, ["ci", "ins"])                                                # ci 上次成功已是 16 天前：不用


# ───────── ⑤ 負淨值的 ROE ─────────
@pytest.mark.parametrize("neg,status", [(False, "good"), (True, "unknown")])
def test_negative_equity_roe_is_not_scored(monkeypatch, neg, status):
    rows = [{"period": f"2026Q{i}", "value": 9.0, **({"neg_equity": True} if neg and i == 4 else {})} for i in (1, 2, 3, 4)]
    monkeypatch.setattr(finmind_data, "sec_indicators", lambda c: {"ok": True, "industry": "其他", "metrics": [{"key": "roe", "rows": rows}]})
    it = next(i for i in fund_score.build_quality("9001")["items"] if i["label"].startswith("ROE"))
    assert it["status"] == status and (it["value"] == "—") is neg
