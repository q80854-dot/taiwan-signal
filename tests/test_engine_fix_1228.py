"""ENGINE-FIX-1228：12/28 嚴格找錯（Codex 兩份審查＋逐條核對）確認的問題，每條一個重現測試。"""
import json
import time
from datetime import date

import pytest

import data_fetcher as df
import inst_fix
import members
import official_pack
import price_alerts
import realtime
import scheduled_jobs as sj
import stock_universe as su
from tests.test_member_alerts import _fresh, _no_mis, _today, _wipe_all_alerts


def _at(monkeypatch, hm, sec=0):
    n = realtime.now_tpe().replace(hour=int(hm[:2]), minute=int(hm[3:]), second=sec, microsecond=0)
    monkeypatch.setattr(realtime, "now_tpe", lambda: n)
    monkeypatch.setattr(realtime, "_trading_day_open", lambda n=None: True)
    monkeypatch.setattr(realtime, "_known_closed_day", lambda n=None: False)
    return n


def _row(price, t, vol=800, **k):
    return {"price": price, "time": t, "volume_lots": vol, "date": _today(), **k}


# ───── 即時報價 ─────
def test_risk_price_rejects_a_frozen_mis_quote(monkeypatch):
    _at(monkeypatch, "11:00")
    monkeypatch.setattr(realtime, "_snapshot_backup_prices", lambda *a, **k: {})
    monkeypatch.setattr(realtime, "fetch_fugle", lambda c: None)
    q = {"v": _row(100.0, "09:01:00")}
    monkeypatch.setattr(realtime, "fetch_mis", lambda pairs: {"9001": q["v"]})
    go = lambda: realtime.fresh_prices([("9001", None)])
    r = go()
    assert r["prices"] == {} and r["reasons"] == {"9001": "stale"}
    q["v"] = _row(100.0, "10:40:00")                 # 20 分鐘沒有新成交：可能只是交易不熱絡，照用
    assert go()["prices"] == {"9001": 100.0}
    q["v"] = _row(100.0, "09:01:00", vol=30)         # 冷門股最後一筆就是現在的價
    assert go()["prices"] == {"9001": 100.0}
    q["v"] = _row(110.0, "09:01:00", limit_up=110.0) # 鎖漲停：沒有新成交是正常的
    assert go()["prices"] == {"9001": 110.0}


def test_risk_price_volume_without_price_can_use_backup(monkeypatch):
    _at(monkeypatch, "11:00")
    monkeypatch.setattr(realtime, "fetch_fugle", lambda c: None)
    monkeypatch.setattr(realtime, "_snapshot_backup_prices", lambda codes, today: {c: (50.0, "yahoo", "10:59:00") for c in codes})
    monkeypatch.setattr(realtime, "fetch_mis", lambda pairs: {"9001": _row(None, None, 56), "9002": _row(None, None, 0, vol_zero=True)})
    r = realtime.fresh_prices([("9001", None), ("9002", None)])
    assert r["prices"] == {"9001": 50.0} and r["reasons"] == {"9002": "no_trade"}


def test_hot_quote_never_goes_back_between_sources(monkeypatch):
    monkeypatch.setattr(realtime, "_demoted", lambda s: False)
    rows = {}
    realtime._hot_put(rows, "9001", _row(99.0, "10:00:10", 900), "cnyes", hot_at=1)
    realtime._hot_put(rows, "9001", _row(101.0, "09:59:40", 890), "mis", hot_at=2)
    assert rows["9001"]["price"] == 99.0 and rows["9001"]["hot_src"] == "cnyes" and rows["9001"]["hot_at"] == 2
    realtime._hot_put(rows, "9001", _row(98.0, "10:00:40", 910), "mis", hot_at=3)
    assert rows["9001"]["price"] == 98.0 and rows["9001"]["hot_src"] == "mis"
    realtime._hot_put(rows, "9001", _row(97.0, "10:00:20", 990), "mis", hot_at=4)     # 時間較舊、量卻較多：先前那筆不可信
    assert rows["9001"]["price"] == 97.0
    monkeypatch.setattr(realtime, "_demoted", lambda s: s == "cnyes")                  # 被判定不可靠的來源不留
    rows = {"9001": dict(_row(99.0, "10:00:10", 900), hot_src="cnyes")}
    realtime._hot_put(rows, "9001", _row(101.0, "09:59:40", 890), "mis", hot_at=5)
    assert rows["9001"]["price"] == 101.0


def test_same_second_volume_gap_of_a_quiet_stock_is_not_an_error():
    def chk(va, vb, t="11:00:05"):
        return realtime._same_time_check({"9001": _row(10.0, t, va)}, {"9001": _row(10.1, t, vb)}, _today())
    assert chk(34, 56)["bad"] == 0 and chk(34, 56)["soft"] == 1       # 一筆 22 張就差五成
    assert chk(34, 560)["bad"] == 1                                    # 差 10 倍：單位錯誤
    assert chk(5000, 9000)["bad"] == 1                                 # 大量股同一秒不會差這麼多


def test_closing_trade_stays_usable_for_new_alerts(monkeypatch):
    _at(monkeypatch, "13:33")
    monkeypatch.setattr(realtime, "_hot_arows", {"9001": dict(_row(99.0, "13:30:00"), hot_at=time.time() - 150, hot_src="mis"),
                                                 "9002": dict(_row(99.0, "13:24:00"), hot_at=time.time() - 150, hot_src="mis")})
    assert set(realtime.alert_get(["9001", "9002"])) == {"9001"}


# ───── 會員到價提醒 ─────
def _alert(monkeypatch, sub, target):
    _wipe_all_alerts()
    _fresh(sub)
    members.set_alert(sub, "9001", "測試股", "TSE", target, None)
    _no_mis(monkeypatch)


def test_alert_ignores_a_frozen_quote_and_older_ticks(monkeypatch):
    _at(monkeypatch, "11:00")
    _alert(monkeypatch, "ef-a", "103")
    snap = lambda p, t, v=2000: {"quotes": {"9001": [p, 98.0, v, t, _today(), 107.0, 88.0]}, "at": time.time()}
    assert members.check_member_alerts(snap=snap(105.0, "10:30:00")) == 0          # 活躍股停在 30 分鐘前
    assert members.check_member_alerts(snap=snap(99.0, "10:59:50", 2100)) == 0
    assert members.check_member_alerts(snap=snap(105.0, "10:59:20", 2050)) == 0    # 比已看過的成交舊：不拿來判斷
    assert members.check_member_alerts(snap=snap(104.0, "10:59:55", 2110)) == 1


def test_alert_takes_the_later_trade_of_the_same_second(monkeypatch):
    _at(monkeypatch, "11:00")
    _alert(monkeypatch, "ef-b", "100")
    monkeypatch.setattr(realtime, "alert_get", lambda codes=None, **k: {"9001": [dict(_row(99.0, "10:59:50", 800), hot_src="mis")]})
    snap = {"quotes": {"9001": [101.0, 98.0, 801, "10:59:50", _today(), 107.0, 88.0]}, "at": time.time()}
    assert members.check_member_alerts(snap=snap) == 1


def test_high_before_the_alert_was_set_does_not_count(monkeypatch):
    day, s = _today(), lambda h, m, x=0: h * 3600 + m * 60 + x
    price_alerts._roll("reset")
    price_alerts.publish([("9001", "TSE", "up", 104.0)])
    _at(monkeypatch, "10:03", 10)
    q = lambda p, h, t, v: {"price": p, "open": 100.0, "high": h, "low": 99.0, "volume_lots": v, "time": t}
    price_alerts.observe("9001", "mis", q(102.0, 103.0, "09:59:00", 300), s(10, 3, 10), day)
    _at(monkeypatch, "10:03", 40)
    price_alerts.observe("9001", "mis", q(101.0, 105.0, "10:03:30", 400), s(10, 3, 40), day)
    assert price_alerts.touched("9001", "up", 104.0, s(10, 0)) is None               # 可能是設定前的 09:59:30 到的
    assert price_alerts.touched("9001", "up", 104.0, None)                           # 開盤前就設好的照算


def test_two_edits_in_one_second_are_different_versions(monkeypatch):
    _alert(monkeypatch, "ef-c", "100")
    def raw():
        with members._store()._conn() as c:
            return c.execute("SELECT fired FROM member_alerts WHERE sub='ef-c'").fetchone()["fired"]
    a = raw()
    members.set_alert("ef-c", "9001", "測試股", "TSE", "105", None)
    assert raw() != a and "." in json.loads(raw())["_set"]["target"]


# ───── 收盤與日 K ─────
def _live(monkeypatch, quote, hm="13:35"):
    n = _at(monkeypatch, hm)
    base = [{"code": "9001", "close": 94.0, "open": 93.0, "high": 95.0, "low": 92.0, "volume_lots": 100, "quote_date": "2000-01-01"}]
    monkeypatch.setattr(su, "build_full_universe", lambda force_refresh=False: base)
    monkeypatch.setattr(su, "_get_live_snapshot", lambda: {"at": n.timestamp(), "secs": 0, "quotes": {"9001": quote}})
    monkeypatch.setattr(su, "snap_is_final", lambda snap, now: hm >= "13:33")
    return su.build_live_universe()[0]


def test_close_is_only_marked_final_after_the_closing_auction(monkeypatch):
    t = _today()
    assert _live(monkeypatch, [101.0, 94.0, 801, "13:24:59", t, None, None, 96.0, 101.0, 96.0])["live_final"] is False
    assert _live(monkeypatch, [99.0, 94.0, 900, "13:30:00", t, None, None, 96.0, 101.0, 96.0])["live_final"] is True
    assert _live(monkeypatch, [99.0, 94.0, 20, "11:00:00", t, None, None, 96.0, 101.0, 96.0])["live_final"] is True      # 冷門股收盤沒成交


def test_live_row_does_not_mix_two_days(monkeypatch):
    r = _live(monkeypatch, [101.0, 94.0, 801, "10:00:00", _today(), None, None, 96.0, 101.0, 96.0], "10:01")
    assert (r["open"], r["high"], r["low"], r["close"]) == (96.0, 101.0, 96.0, 101.0)
    r = _live(monkeypatch, [101.0, 94.0, 801, "10:00:00", _today()], "10:01")
    assert r["open"] is None and r["high"] is None and r["low"] is None
    r = _live(monkeypatch, [None, 94.0, None, None, _today()], "10:01")              # 缺價又缺量＝沒拿到，不是零成交
    assert r["quote_date"] == "2000-01-01" and r["close"] == 94.0 and "no_trade_today" not in r


def test_official_bar_never_comes_from_an_intraday_base(monkeypatch):
    t = _today()
    row = {"code": "9001", "quote_date": t, "open": 98.0, "high": 100.0, "low": 97.0, "close": 99.0, "volume_lots": 500}
    monkeypatch.setattr(su, "_today_if_pre_close", lambda: None)
    monkeypatch.setattr(su, "_mis_final_bars", lambda: {"date": t, "bars": {"9001": [98.0, 103.0, 97.0, 102.0, 900]}})
    monkeypatch.setattr(su, "_official_index", lambda: {"9001": dict(row, intraday_base=True)})
    b = su.get_official_bar("9001")
    assert (b["close"], b["source"]) == (102.0, "MIS")
    monkeypatch.setattr(su, "_official_index", lambda: {"9001": row})
    assert su.get_official_bar("9001")["source"] == "OpenAPI"


def test_same_numbers_still_turn_a_provisional_bar_final(monkeypatch):
    from state_store import store
    tk, d = "9071.TW", "2026-12-24"
    bar = {"date": d, "open": 98.0, "high": 100.0, "low": 97.0, "close": 99.0, "volume": 500}
    monkeypatch.setattr(su, "get_official_bar", lambda c: dict(bar, source="OpenAPI"))
    store.upsert_ohlcv_bars(tk, "daily", [dict(bar, is_final=0, source="yfinance")])
    df._apply_official_bar(tk)
    r = store.get_cached_ohlcv_bars(tk, "daily", limit=1)[0]
    assert r["is_final"] == 1 and r["source"] == "OpenAPI"


def test_failed_rebuild_does_not_append_the_official_tail(monkeypatch):
    import pandas as pd
    from state_store import store
    tk = "9072.TW"
    days = [d.strftime("%Y-%m-%d") for d in pd.bdate_range(end=realtime.now_tpe().date(), periods=30)]
    store.upsert_ohlcv_bars(tk, "daily", [{"date": d, "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0, "volume": 10} for d in days[:-1]])
    calls = []
    monkeypatch.setattr(df, "YFINANCE_OK", True)
    monkeypatch.setattr(df, "_apply_official_bar", lambda t: calls.append(t))
    new = pd.DataFrame({"Open": 95.0, "High": 96.0, "Low": 94.0, "Close": 95.0, "Volume": 10}, index=pd.DatetimeIndex(days[-5:]))
    full = {"ok": False}
    monkeypatch.setattr(df, "_yf_history", lambda t, period=None, start=None, **k: new if start else (new if full["ok"] else None))
    df._fetch_ohlcv_incremental(tk, "daily")
    assert calls == []                                        # 新基準抓不到：整串維持舊的，也不接新的一根
    full["ok"] = True
    df._fetch_ohlcv_incremental(tk, "daily")
    assert calls == [tk]


# ───── 法人、日曆、引擎 ─────
def test_dealer_only_difference_is_written():
    mine = {"9001": {"name": "測試股", "foreign_net": 0, "trust_net": 0, "total_net": 1, "dealer_net": 1},
            "9002": {"name": "測試股", "foreign_net": 1, "trust_net": 0, "total_net": 1, "dealer_net": None}}
    off = {"9001": {"foreign_net": 0, "trust_net": 0, "total_net": 1, "dealer_net": 0},
           "9002": {"foreign_net": 1, "trust_net": 0, "total_net": 1, "dealer_net": 0}}
    assert inst_fix.compare(mine, off) == {}
    assert {c: r["dealer_net"] for c, r in inst_fix.dealer_only(mine, off).items()} == {"9001": 0, "9002": 0}
    assert inst_fix.dealer_only(off, off) == {}


def test_otc_dealer_uses_the_same_definition(monkeypatch):
    monkeypatch.setattr(official_pack, "_get_list", lambda u: [{
        "SecuritiesCompanyCode": "9003", "Date": "1151228",
        "Foreign Investors include Mainland Area Investors (Foreign Dealers excluded)-Difference": "10000",
        "ForeignDealers-Difference": "2000", "SecuritiesInvestmentTrustCompanies-Difference": "1000",
        "Dealers-Difference": "3000", "TotalDifference": "16000"}])
    import market_history
    monkeypatch.setattr(market_history, "save_otc_inst", lambda out: None)
    r = official_pack._tpex_inst_map()["9003"]
    assert r["dealer"] == 5 and r["foreign"] + r["trust"] + r["dealer"] == r["total"]


def test_partial_institutional_table_is_retried_soon(monkeypatch):
    monkeypatch.setattr(df, "_inst_used", {"inst_today": realtime.now_tpe().strftime("%Y%m%d")})
    monkeypatch.setattr(df, "_inst_src", {"inst_today": "twse_t86"})
    monkeypatch.setattr(df, "_inst_few", {"inst_today": True})
    assert df._inst_ttl("inst_today") == 180
    df._inst_few["inst_today"] = False
    assert df._inst_ttl("inst_today") == 6 * 3600


def test_revenue_deadline_matches_the_calendar():
    from engine import expect
    assert expect.filing_deadline("2027-01", lambda d: True) == date(2027, 2, 15)
    assert expect.filing_deadline("2026-12", lambda d: True) == date(2027, 1, 10)


def test_newest_version_without_a_raw_file_is_not_replaced_by_an_old_one(monkeypatch):
    from engine import catalog, observe, parse, store
    class P:
        rows = {"x": {"a": "1"}}
    monkeypatch.setattr(catalog, "get", lambda k: None)
    monkeypatch.setattr(parse, "parse", lambda ds, b: P)
    monkeypatch.setattr(store, "body", lambda sha: b"x" if sha else None)
    cap = lambda h, sha: {"content_hash": h, "body_sha": sha}
    seen = {"v": [cap("A", "s1"), cap("B", None)]}
    monkeypatch.setattr(store, "captures", lambda *a: seen["v"])
    assert observe.rows_as_of("inst_tse", "2026-12-28") is None
    seen["v"] = [cap("A", None), cap("B", "s2"), cap("B", None)]
    assert observe.rows_as_of("inst_tse", "2026-12-28") == P.rows


def test_carried_exdividend_rows_keep_their_own_date(monkeypatch):
    import calendar_sources as src
    import requests
    old = {"at": 1000, "rows": [{"c": "9004", "n": "測試股", "d": "2099-01-05", "m": "OTC", "ty": "息", "cash": 1.0, "stock": None}]}
    class R:
        status_code = 200
        def json(self):
            return []
    def get(url, **k):
        if "tpex" in url:
            raise OSError("x")
        return R()
    monkeypatch.setattr(requests, "get", get)
    monkeypatch.setattr(src, "_closes", lambda: {})
    got = src._fetch_ex(old)
    assert got["rows"][0]["st"] == 1000 and got["part"]
    monkeypatch.setattr(src, "rec", lambda k: {"at": 2000000000, "rows": got["rows"]} if k == "ex" else {})
    monkeypatch.setattr(src, "stale", lambda k: False)
    e = src._ev_ex("2099-01-01", "2099-12-31")[0]
    assert e["source"]["as_of"] == src.iso(1000) and e["stale"] is True


def test_market_total_is_unknown_when_a_dealer_part_is_missing():
    rows = [["外資及陸資(不含外資自營商)", "0", "0", "300"], ["投信", "0", "0", "20"], ["自營商(自行買賣)", "0", "0", "5"], ["自營商(避險)", "0", "0", "7"]]
    assert df.parse_bfi82u_amounts(rows) == {"foreign": 300, "trust": 20, "dealer": 12, "total": 332}
    rows[3][3] = "--"
    got = df.parse_bfi82u_amounts(rows)
    assert got["dealer"] is None and got["total"] is None and got["foreign"] == 300      # 少一項就是未知，不把剩下的當成合計


# ───── 獨立複查（12/28 下午）找到的，前面修正造成或沒修完的 ─────
def test_same_tick_from_the_second_source_confirms_a_thinly_traded_price(monkeypatch):
    _at(monkeypatch, "11:00")
    monkeypatch.setattr(realtime, "_snapshot_backup_prices", lambda *a, **k: {})
    monkeypatch.setattr(realtime, "_off_cache", {"day": _today(), "map": {"9001": 94.0}})
    monkeypatch.setattr(realtime, "_demoted", lambda s: False)
    monkeypatch.setattr(realtime, "_row_ok", lambda *a, **k: True)
    monkeypatch.setattr(realtime, "_prev_ok", lambda *a, **k: True)
    monkeypatch.setattr(realtime, "_fugle_mk_ok", lambda *a: True)
    monkeypatch.setattr(realtime, "fetch_mis", lambda pairs: {"9001": _row(95.0, "10:20:00")})
    f = {"t": "10:20:00"}
    monkeypatch.setattr(realtime, "fetch_fugle", lambda c: _row(95.0, f["t"], trades=5, code="9001"))
    assert realtime.fresh_prices([("9001", "TSE")])["prices"] == {"9001": 95.0}
    f["t"] = "10:10:00"                                                              # 比 MIS 還舊的不換
    assert realtime.fresh_prices([("9001", "TSE")])["reasons"] == {"9001": "stale"}


def test_frozen_price_is_still_rejected_in_the_closing_auction(monkeypatch):
    monkeypatch.setattr(realtime, "_snapshot_backup_prices", lambda *a, **k: {})
    monkeypatch.setattr(realtime, "fetch_fugle", lambda c: None)
    monkeypatch.setattr(realtime, "fetch_mis", lambda pairs: {"9001": _row(100.0, "09:01:00"), "9002": _row(50.0, "13:24:20")})
    for hm in ("13:24", "13:25", "13:29"):
        _at(monkeypatch, hm, 40)
        assert realtime.fresh_prices([("9001", "TSE"), ("9002", "TSE")])["prices"] == {"9002": 50.0}


def test_a_frozen_feed_does_not_ask_the_second_source_for_every_position(monkeypatch):
    _at(monkeypatch, "11:00")
    asked = []
    monkeypatch.setattr(realtime, "_snapshot_backup_prices", lambda codes, today: {c: (9.0, "cnyes", "10:59:00") for c in codes})
    monkeypatch.setattr(realtime, "fetch_fugle", lambda c: asked.append(c))
    pairs = [(str(9000 + i), "TSE") for i in range(40)]
    monkeypatch.setattr(realtime, "fetch_mis", lambda p: {c: _row(10.0, "09:30:00") for c, _m in p})
    assert len(realtime.fresh_prices(pairs)["prices"]) == 40 and len(asked) == realtime._RISK_LAG_ASK


def test_a_kept_quote_keeps_the_time_it_was_really_seen(monkeypatch):
    monkeypatch.setattr(realtime, "_demoted", lambda s: False)
    rows = {}
    realtime._hot_put(rows, "9001", _row(99.0, "10:00:10", 900), "cnyes", hot_at=100, hot_got=105)
    for k in range(3):                           # MIS 的張數算到較晚的揭示時間：不同來源只看成交時間
        realtime._hot_put(rows, "9001", _row(101.0, "09:59:40", 905), "mis", hot_at=200 + k, hot_got=205)
    r = rows["9001"]
    assert (r["price"], r["hot_at"], r["seen_at"], r["hot_got"]) == (99.0, 202, 100, 105)


def test_thinly_traded_backup_quote_still_reaches_the_alert(monkeypatch):
    _at(monkeypatch, "11:00")
    _alert(monkeypatch, "ef-e", "103")
    row = [105.0, 98.0, 800, "10:45:00", _today(), None, None, 100.0, 106.0, 99.0]
    assert members.check_member_alerts(snap={"quotes": {}, "quotes_cnyes": {"9001": row + [900]}, "at": time.time()}) == 0
    assert members.check_member_alerts(snap={"quotes": {}, "quotes_cnyes": {"9001": row + [5]}, "at": time.time()}) == 1


def test_limit_locked_stock_without_a_closing_trade_is_still_a_close(monkeypatch):
    r = _live(monkeypatch, [110.0, 100.0, 5000, "13:10:00", _today(), 110.0, 90.0, 105.0, 110.0, 105.0], "13:45")
    assert r["live_final"] is True
    assert _live(monkeypatch, [109.0, 100.0, 5000, "13:10:00", _today(), 110.0, 90.0, 105.0, 110.0, 105.0], "13:45")["live_final"] is False


def test_mis_built_list_is_never_written_as_an_official_bar(monkeypatch):
    _at(monkeypatch, "13:34")
    monkeypatch.setattr(su, "_twse_codes_from_valuation", lambda: {"9001": "測試股"})
    monkeypatch.setattr(realtime, "fetch_mis", lambda p, **k: {"9001": _row(99.0, "13:24:59", prev_close=94.0, open=98.0, high=100.0, low=97.0)})
    base = su._twse_list_from_mis()
    monkeypatch.setattr(su, "_official_index", lambda: {"9001": base[0]})
    monkeypatch.setattr(su, "_mis_final_bars", lambda: {"date": _today(), "bars": {"9001": [98.0, 103.0, 97.0, 102.0, 900]}})
    b = su.get_official_bar("9001")
    assert (b["close"], b["source"]) == (102.0, "MIS")


def test_otc_dealer_history_uses_one_definition(monkeypatch):
    import market_history
    rows = [{"d": "2026-12-24", "foreign_net": 10, "trust_net": 1, "dealer_net": 3, "total_net": 16},      # 以前存的：不含外資自營商
            {"d": "2026-12-28", "foreign_net": 10, "trust_net": 1, "dealer_net": 5, "total_net": 16},
            {"d": "2026-12-29", "foreign_net": None, "trust_net": 1, "dealer_net": 5, "total_net": 16}]
    monkeypatch.setattr(market_history, "_series", lambda *a: [dict(r) for r in rows])
    assert [r["dealer_net"] for r in market_history.otc_inst_series("9001")] == [5, 5, 5]


def test_alerted_code_keeps_its_latest_trade_until_tomorrow():
    price_alerts._roll("2000-01-03")
    price_alerts.publish([("9001", "TSE", "up", 104.0)])
    assert price_alerts.behind("9001", 36000, 100, "2000-01-03", "mis") is False
    price_alerts.publish([])                                                          # 已通知，離開清單
    assert price_alerts.behind("9001", 35900, 90, "2000-01-03", "cnyes") is True
    price_alerts._roll("reset")
