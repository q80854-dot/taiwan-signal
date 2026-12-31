"""2026-12-06 抓資料稽核批次（UNDONE_1205 §3.3／§3.5、AUDIT_FINDINGS）。

1. 較舊的日行情不覆蓋較新的已存官方行情（Codex #2）
2. MIS 回的不是今天的資料時也問富果；休市日不問（Codex #4）
3. T86 兩來源都失敗：先用資料庫同日資料；網頁才退回較早一天並標 stale（Codex #8）
4. 財經日曆部分來源失敗：依來源沿用上一份成功快照，標來源與時間（Codex #13）
5. MIS 空 msgArray 算「無資料」，不歸零失敗計數／斷路器
6. /api/instruments 讀取失敗明確標 *_error；站主看細節、會員看中性訊息
7. 產業／kind 參數錯誤回 400；空結果明確標示
8. 法人連買依交易日曆逐日判定，缺日標「未確認」（NEW-13）
9. 明年休市日曆未載入時通知站主（DATA-12）
10. 殖利率 0 顯示「0%（未配息）」，與缺資料「—」分開
"""
import os
import time
from datetime import datetime, timedelta, timezone

import pytest

import app as app_module
import data_fetcher as df
import econ_calendar as ec
import realtime as rt
import stock_universe as su
from state_store import store
from tests._appsrc import app_source as _app_source

_TPE = timezone(timedelta(hours=8))
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


# ── 1. 日行情：較新的已存官方行情不被較舊／殘缺的覆蓋 ──
def _rows(market, date, n, **extra):
    return [dict({"code": f"{'1' if market == 'TSE' else '6'}{i:03d}", "market": market, "close": 10.0,
                  "quote_date": date, "is_etf": False}, **extra) for i in range(n)]


def test_keep_newer_market_prefers_newer_prior_date():
    prior = _rows("TSE", "2026-10-16", 20) + _rows("OTC", "2026-10-16", 5)
    fresh = _rows("TSE", "2026-10-15", 20)
    out, why = su._keep_newer_market(fresh, prior, "TSE")
    assert why == "newer_date"
    assert len(out) == 20 and {r["quote_date"] for r in out} == {"2026-10-16"}   # 保留原行情日期
    assert all(r["market"] == "TSE" for r in out)
    assert out[0] is not prior[0]                                                 # 回傳複本，不共用物件


def test_keep_newer_market_same_day_fills_missing_codes():
    prior = _rows("TSE", "2026-10-16", 20)
    out, why = su._keep_newer_market(_rows("TSE", "2026-10-16", 10), prior, "TSE")
    assert why == "filled_same_day" and len(out) == 20
    out2, why2 = su._keep_newer_market(_rows("TSE", "2026-10-16", 19), prior, "TSE")   # 少一檔也補回
    assert why2 == "filled_same_day" and len(out2) == 20
    fresh = _rows("TSE", "2026-10-16", 20)
    fresh[3] = dict(fresh[3], close=None)                                               # 缺收盤價
    out3, why3 = su._keep_newer_market(fresh, prior, "TSE")
    assert why3 == "filled_same_day" and out3[3]["close"] == 10.0 and len(out3) == 20
    out4, why4 = su._keep_newer_market(_rows("TSE", "2026-10-16", 20), prior, "TSE")    # 完全一樣：用新的
    assert why4 is None


def test_keep_newer_market_per_code_newer_row_wins():
    prior = [dict(r, quote_date="2026-12-04") for r in _rows("TSE", "2026-12-04", 2)] + \
            [dict(_rows("TSE", "x", 3)[2], quote_date="2026-12-02")]
    fresh = _rows("TSE", "2026-12-03", 3)
    out, why = su._keep_newer_market(fresh, prior, "TSE")
    by = {r["code"]: r["quote_date"] for r in out}
    assert why == "newer_date" and by == {"1000": "2026-12-04", "1001": "2026-12-04", "1002": "2026-12-03"}


def test_keep_newer_market_same_day_fills_missing_fields_keeps_explicit_zero():
    prior = [dict(r, volume_lots=500, change=0.15, change_pct=1.5) for r in _rows("TSE", "2026-10-16", 2)]
    fresh = [dict(r, volume_lots=0, volume_unknown=True, change_pct=None) for r in _rows("TSE", "2026-10-16", 1)] + \
            [dict(_rows("TSE", "2026-10-16", 2)[1], volume_lots=0, change_pct=0.0)]
    out, why = su._keep_newer_market(fresh, prior, "TSE")
    a, b = out[0], out[1]
    assert why == "filled_same_day"
    assert a["volume_lots"] == 500 and "volume_unknown" not in a and a["change_pct"] == 1.5
    assert a["change"] == 0.15                                           # 漲跌與漲跌幅成對補
    assert b["volume_lots"] == 0 and b["change_pct"] == 0.0              # 這次明確給的 0 保留


def test_fill_same_day_does_not_mix_change_and_pct():
    """獨立複審 12/06：這次漲跌給了 0、漲跌幅缺 → 不拿已存的漲跌幅來補（避免「漲跌 0、漲跌幅 2%」）。"""
    prior = dict(_rows("TSE", "2026-10-16", 1)[0], change=0.2, change_pct=2.0)
    fresh = dict(_rows("TSE", "2026-10-16", 1)[0], change=0.0, change_pct=None)
    out, filled = su._fill_same_day(fresh, prior)
    assert out["change"] == 0.0 and out["change_pct"] is None and filled is False


def test_best_prior_by_market_prefers_newer_store():
    mem = {"stocks": _rows("TSE", "2026-12-03", 3) + _rows("OTC", "2026-12-04", 3)}
    db = {"stocks": _rows("TSE", "2026-12-04", 3) + _rows("OTC", "2026-12-03", 3)}
    best = su._best_prior_by_market([mem, db])
    d = {r["market"]: r["quote_date"] for r in best["stocks"]}
    assert d == {"TSE": "2026-12-04", "OTC": "2026-12-04"}


def test_download_uses_newer_db_copy_over_stale_memory(monkeypatch):
    mem = {"stocks": _rows("TSE", "2026-12-03", 10) + _rows("OTC", "2026-12-03", 10), "sector_map": {},
           "fetched_at": time.time() - 86400 * 3, "phase_marked": True}
    db = {"stocks": _rows("TSE", "2026-12-04", 10) + _rows("OTC", "2026-12-04", 10), "sector_map": {},
          "fetched_at": time.time() - 86400 * 2, "phase_marked": True}
    monkeypatch.setattr(su, "_raw_mem_cache", mem, raising=False)
    monkeypatch.setattr(su, "_raw_mem_cache_at", time.time(), raising=False)
    monkeypatch.setattr(su, "_read_raw_from_disk", lambda: None)
    monkeypatch.setattr(su, "_load_raw_from_db", lambda: db)
    monkeypatch.setattr(su, "_fetch_twse_list", lambda: _rows("TSE", "2026-12-03", 10))
    monkeypatch.setattr(su, "_fetch_tpex_list", lambda: _rows("OTC", "2026-12-03", 10))
    monkeypatch.setattr(su, "_fetch_sector_info", lambda: {})
    saved = []
    monkeypatch.setattr(su, "_save_raw_to_db", lambda payload: saved.append(payload))
    monkeypatch.setattr(su, "_write_raw_to_disk", lambda payload: None)
    raw = su._get_raw_universe(force_refresh=True)
    assert raw["tse_quote_date"] == "2026-12-04" and raw["otc_quote_date"] == "2026-12-04"
    assert saved and {r["quote_date"] for r in saved[0]["stocks"]} == {"2026-12-04"}


def test_keep_newer_market_never_returns_prior_intraday_rows():
    prior = _rows("TSE", "2026-10-16", 9) + [dict(_rows("TSE", "2026-10-17", 10)[9], intraday_base=True)]
    fresh = _rows("TSE", "2026-10-15", 10)
    out, why = su._keep_newer_market(fresh, prior, "TSE")
    assert why == "newer_date" and len(out) == 10
    assert not any(r.get("intraday_base") for r in out)
    last = next(r for r in out if r["code"] == "1009")
    assert last["quote_date"] == "2026-10-15"                                           # 該代號用這次抓到的


def test_keep_newer_market_uses_fresh_when_newer_or_prior_intraday():
    prior = _rows("TSE", "2026-10-16", 20)
    out, why = su._keep_newer_market(_rows("TSE", "2026-10-19", 20), prior, "TSE")
    assert why is None and out[0]["quote_date"] == "2026-10-19"
    intraday = _rows("TSE", "2026-10-16", 20, intraday_base=True)              # 已存的是盤中底表：不拿來擋
    out, why = su._keep_newer_market(_rows("TSE", "2026-10-15", 20), intraday, "TSE")
    assert why is None and out[0]["quote_date"] == "2026-10-15"
    out, why = su._keep_newer_market(_rows("TSE", "2026-10-15", 3), [], "TSE")
    assert why is None and len(out) == 3


def test_download_raw_universe_one_side_empty_still_protected(monkeypatch):
    prior = {"stocks": _rows("TSE", "2026-10-16", 10) + _rows("OTC", "2026-10-16", 10),
             "sector_map": {}, "fetched_at": time.time() - 86400 * 30, "phase_marked": True}
    monkeypatch.setattr(su, "_read_raw_from_disk", lambda: None)      # 只比對本測試放的前次清單（不受別的測試留在硬碟／資料庫的影響）
    monkeypatch.setattr(su, "_load_raw_from_db", lambda: None)
    monkeypatch.setattr(su, "_raw_mem_cache", prior, raising=False)
    monkeypatch.setattr(su, "_raw_mem_cache_at", time.time(), raising=False)
    monkeypatch.setattr(su, "_fetch_twse_list", lambda: _rows("TSE", "2026-10-15", 10))
    monkeypatch.setattr(su, "_fetch_tpex_list", lambda: [])                                # 上櫃抓失敗
    monkeypatch.setattr(su, "_fetch_sector_info", lambda: {})
    monkeypatch.setattr(su, "_save_raw_to_db", lambda payload: None)
    monkeypatch.setattr(su, "_write_raw_to_disk", lambda payload: None)
    monkeypatch.setattr(su, "_alert_market_fetch_fail", lambda m, n: None)
    raw = su._get_raw_universe(force_refresh=True)
    assert raw["tse_quote_date"] == "2026-10-16" and raw["tse_kept_prior"] == "newer_date"
    assert raw["otc_quote_date"] == "2026-10-16" and raw["otc_stale"] is True


def test_download_raw_universe_keeps_newer_stored_market(monkeypatch):
    prior = {"stocks": _rows("TSE", "2026-10-16", 10) + _rows("OTC", "2026-10-16", 10),
             "sector_map": {}, "fetched_at": time.time() - 86400 * 30, "phase_marked": True}
    monkeypatch.setattr(su, "_read_raw_from_disk", lambda: None)      # 只比對本測試放的前次清單（不受別的測試留在硬碟／資料庫的影響）
    monkeypatch.setattr(su, "_load_raw_from_db", lambda: None)
    monkeypatch.setattr(su, "_raw_mem_cache", prior, raising=False)
    monkeypatch.setattr(su, "_raw_mem_cache_at", time.time(), raising=False)
    monkeypatch.setattr(su, "_fetch_twse_list", lambda: _rows("TSE", "2026-10-15", 10))   # 上市 API 落後一天
    monkeypatch.setattr(su, "_fetch_tpex_list", lambda: _rows("OTC", "2026-10-19", 10))   # 上櫃較新
    monkeypatch.setattr(su, "_fetch_sector_info", lambda: {})
    monkeypatch.setattr(su, "_save_raw_to_db", lambda payload: None)
    monkeypatch.setattr(su, "_write_raw_to_disk", lambda payload: None)
    raw = su._get_raw_universe(force_refresh=True)
    assert raw["tse_quote_date"] == "2026-10-16" and raw["tse_kept_prior"] == "newer_date" and raw["tse_stale"] is True
    assert raw["otc_quote_date"] == "2026-10-19" and raw["otc_kept_prior"] is None and raw["otc_stale"] is False


# ── 2. 風控現價：MIS 不是今天的資料 → 交易日開盤後也問富果；休市日不問 ──
def test_trading_day_open_respects_holiday_and_open_time(monkeypatch):
    monkeypatch.setattr(df, "_is_tw_market_holiday", lambda n: False)
    assert rt._trading_day_open(datetime(2026, 12, 7, 10, 0, tzinfo=_TPE)) is True     # 週一 10:00
    assert rt._trading_day_open(datetime(2026, 12, 7, 8, 59, tzinfo=_TPE)) is False    # 開盤前
    assert rt._trading_day_open(datetime(2026, 12, 6, 10, 0, tzinfo=_TPE)) is False    # 週日
    monkeypatch.setattr(df, "_is_tw_market_holiday", lambda n: True)
    assert rt._trading_day_open(datetime(2026, 12, 7, 10, 0, tzinfo=_TPE)) is False    # 休市日


def test_fresh_prices_stale_mis_falls_back_to_fugle(monkeypatch):
    import pytz as _pz
    from datetime import datetime as _dt
    monkeypatch.setattr(rt, "now_tpe", lambda: _pz.timezone("Asia/Taipei").localize(_dt(2026, 12, 8, 11, 30)))
    today = rt.now_tpe().strftime("%Y-%m-%d")
    monkeypatch.setattr(rt, "_off_cache", {"day": today, "map": {"2330": 990.0}, "at": 0})     # 富果昨收要等於官方（12/08 第 8 輪）
    monkeypatch.setattr(rt, "_trading_day_open", lambda n=None: True)
    monkeypatch.setattr(rt, "_known_closed_day", lambda n=None: False)
    monkeypatch.setattr(rt, "fetch_mis", lambda pairs: {"2330": {"price": 990.0, "date": "2000-01-03"},
                                                        "2317": {"price": 200.0, "date": "2000-01-03"}})
    calls = []

    def _fg(c):
        calls.append(c)
        return ({"price": 1000.0, "date": today, "time": "11:00:00", "volume_lots": 5, "prev_raw": 990.0, "market_src": "TSE"}
                if c == "2330"
                else {"price": 1.0, "date": "2000-01-03", "time": "11:00:00", "volume_lots": 5})
    monkeypatch.setattr(rt, "fetch_fugle", _fg)
    out = rt.fresh_prices([("2330", "TSE"), ("2317", "TSE")])
    assert out["prices"] == {"2330": 1000.0}
    assert out["reasons"] == {"2317": "stale"}          # 富果也不是今天 → 照樣判 stale，不用舊價
    assert calls == ["2330", "2317"]


def test_fresh_prices_no_fugle_on_holiday(monkeypatch):
    monkeypatch.setattr(rt, "_trading_day_open", lambda n=None: False)
    monkeypatch.setattr(rt, "_known_closed_day", lambda n=None: True)
    monkeypatch.setattr(rt, "fetch_mis", lambda pairs: {"2330": {"price": 990.0, "date": "2000-01-03"}})
    calls = []
    monkeypatch.setattr(rt, "fetch_fugle", lambda c: calls.append(c))
    out = rt.fresh_prices([("2330", "TSE"), ("2317", "TSE")])            # 2317：MIS 完全沒回也不打富果
    assert calls == [] and out["reasons"] == {"2330": "stale", "2317": "source_missing"}


def test_known_closed_day(monkeypatch):
    monkeypatch.setattr(df, "_is_tw_market_holiday", lambda n: False)
    assert rt._known_closed_day(datetime(2026, 12, 6, 10, 0, tzinfo=_TPE)) is True       # 週日
    assert rt._known_closed_day(datetime(2026, 12, 7, 10, 0, tzinfo=_TPE)) is False
    def _boom(n):
        raise RuntimeError("x")
    monkeypatch.setattr(df, "_is_tw_market_holiday", _boom)
    assert rt._known_closed_day(datetime(2026, 12, 7, 10, 0, tzinfo=_TPE)) is False      # 查不到：不擋備援


# ── 5. MIS 空 msgArray：不算成功 ──
class _EmptySess:
    headers = {}

    def get(self, url, **k):
        class R:
            status_code = 200
            def json(self_): return {"msgArray": []}
        return R()


def test_empty_msgarray_small_query_does_not_reset_breaker(monkeypatch):
    rt._session = None
    rt._stats.update({"mis_consec_fail": 1, "mis_breaker_until": None, "last_ok_at": 123.0})
    ok0, nd0 = rt._stats.get("mis_ok", 0), rt._stats.get("mis_nodata", 0)
    monkeypatch.setattr(rt, "_get_session", lambda: _EmptySess())
    monkeypatch.setattr(rt.time, "sleep", lambda s: None)
    assert rt._fetch_batch(["tse_2330.tw"]) == {}
    assert rt._stats["mis_consec_fail"] == 1             # 沒被歸零
    assert rt._stats["last_ok_at"] == 123.0 and rt._stats["mis_ok"] == ok0
    assert rt._stats["mis_nodata"] == nd0 + 1
    rt._stats.update({"mis_consec_fail": 0, "mis_breaker_until": None})


def test_empty_msgarray_keeps_open_breaker_closed_state(monkeypatch):
    """斷路器冷卻結束後的試探若回空陣列，不可解除跳閘紀錄（不寫 breaker_until=None 以外的成功狀態）。"""
    rt._session = None
    rt._stats.update({"mis_consec_fail": 3, "mis_breaker_until": None})
    monkeypatch.setattr(rt, "_get_session", lambda: _EmptySess())
    monkeypatch.setattr(rt.time, "sleep", lambda s: None)
    rt._fetch_batch([f"tse_{1000 + i}.tw" for i in range(12)])   # 大批次：健檢記失敗
    assert rt._stats["mis_consec_fail"] == 3
    rt._stats.update({"mis_consec_fail": 0, "mis_breaker_until": None})


# ── 3. T86：兩來源都失敗 ──
@pytest.fixture()
def inst_env(monkeypatch):
    monkeypatch.setattr(df, "_inst_before_publish", lambda: False)      # 情境都是公布時間以後；幾點跑測試都一樣
    with store._conn() as conn:
        conn.execute("DELETE FROM inst_daily")
    for k in [k for k in list(df._cache) if str(k).startswith("inst_")]:
        df._cache.pop(k, None)
    df._inst_fail_until.clear(); df._inst_stale.clear(); df._inst_src.clear(); df._inst_used.clear(); df._inst_stale_miss.clear(); df._inst_fail_day.clear(); df._inst_same_miss.clear()
    monkeypatch.setattr(df, "_inst_day", lambda ds: ({}, "error", None))
    yield
    for k in [k for k in list(df._cache) if str(k).startswith("inst_")]:
        df._cache.pop(k, None)
    df._inst_fail_until.clear(); df._inst_stale.clear(); df._inst_src.clear(); df._inst_used.clear(); df._inst_stale_miss.clear(); df._inst_fail_day.clear(); df._inst_same_miss.clear()


def _inst_rows(n=3):
    return {f"A{i}": {"name": f"A{i}", "foreign_net": 100 * (i + 1), "trust_net": 0, "total_net": 100 * (i + 1)}
            for i in range(n)}


def test_t86_both_fail_same_day_db_is_web_only(inst_env):
    """獨立複審 12/06 M1：兩來源都失敗時，資料庫同日資料只給網頁；掃描與指定日期查詢維持原行為（空值），
    網頁放進快取的資料庫來源資料，掃描也不會讀到。"""
    days = df._inst_today_days()
    iso0 = f"{days[0][:4]}-{days[0][4:6]}-{days[0][6:]}"
    store.upsert_inst_daily(iso0, _inst_rows())
    assert df.fetch_institutional_flow(days[0], wait=-1) == {}     # 指定日期：不用資料庫備援
    df._inst_fail_until.clear()
    assert df.fetch_institutional_flow(wait=-1) == {}               # 掃描：不用資料庫備援
    df._inst_fail_until.clear()
    w, wi = df.fetch_institutional_flow_info()                     # 網頁：同日資料庫資料，不標 stale
    assert set(w) == {"A0", "A1", "A2"} and w["A1"]["foreign_net"] == 200 and w["A1"]["signal"] == "buy"
    assert wi == {"date": days[0], "stale": False, "source": "db"}
    assert df._inst_src["inst_today"] == "db" and df._inst_ttl("inst_today") == 180   # 只快取 3 分鐘
    assert df.fetch_institutional_flow(wait=-1) == {}               # 快取裡有網頁那份，掃描仍不拿
    w2, wi2 = df.fetch_institutional_flow_info()                   # 掃描失敗的冷卻期間，網頁照樣拿到同日那份
    assert w2 is w and wi2 == wi


def test_t86_web_gets_same_day_db_after_scan_failed_first(inst_env):
    """Codex 第 4 輪 #2：掃描先遇到兩來源故障（開始冷卻），網頁在冷卻期間仍拿得到資料庫同日資料（不標 stale）。"""
    days = df._inst_today_days()
    store.upsert_inst_daily(f"{days[0][:4]}-{days[0][4:6]}-{days[0][6:]}", _inst_rows())
    assert df.fetch_institutional_flow(wait=-1) == {}
    assert df._inst_fail_until.get("inst_today", 0) > 0
    w, wi = df.fetch_institutional_flow_info()
    assert set(w) == {"A0", "A1", "A2"} and wi == {"date": days[0], "stale": False, "source": "db"}
    assert df.fetch_institutional_flow(wait=-1) == {}               # 掃描仍不拿


def test_t86_same_day_preferred_over_earlier_stale_during_cooldown(inst_env):
    """Codex 第 5 輪 #2：冷卻期間網頁先拿到較早一天，之後同日資料入庫（查無節流過了）→ 改用同日資料。"""
    days = df._inst_today_days()
    store.upsert_inst_daily("2026-10-02", _inst_rows())
    assert df.fetch_institutional_flow(wait=-1) == {}               # 掃描失敗，開始冷卻
    _, wi = df.fetch_institutional_flow_info()
    assert wi["stale"] is True and wi["date"] == "20261002"
    store.upsert_inst_daily(f"{days[0][:4]}-{days[0][4:6]}-{days[0][6:]}", _inst_rows(2))
    df._inst_same_miss.clear()                                      # 60 秒查無節流已過
    w, wi2 = df.fetch_institutional_flow_info()
    assert set(w) == {"A0", "A1"} and wi2 == {"date": days[0], "stale": False, "source": "db"}


def test_t86_cooldown_across_midnight_does_not_use_previous_target(inst_env, monkeypatch):
    """Codex 第 5 輪：冷卻跨過換日時，前一個目標日的資料庫資料不能當成今天的同日資料。"""
    store.upsert_inst_daily("2026-10-12", _inst_rows())
    df._inst_fail_until["inst_today"] = df.time.time() + 180
    df._inst_fail_day["inst_today"] = "20261012"
    monkeypatch.setattr(df, "_inst_today_days", lambda: ["20261013", "20261012"])
    assert df._inst_web_same_day("inst_today") is None


def test_typhoon_pending_dates_written_back_after_load(monkeypatch):
    """Codex 第 5 輪：歷史未載入期間記在記憶體的休市日，之後載入成功時併回歷史清單。"""
    saved = dict(df._typhoon_past)
    writes = {}
    monkeypatch.setattr(store, "read_meta", lambda k: ("ok", ["2026-07-25"]) if k == "typhoon_closure_dates" else ("missing", None))
    monkeypatch.setattr(store, "set_meta", lambda k, v: writes.__setitem__(k, v))
    try:
        df._typhoon_past.clear(); df._typhoon_past.update({"loaded": False, "dates": {"2026-12-07"}})
        df._load_typhoon_past()
        assert df._typhoon_past["loaded"] is True
        assert writes.get("typhoon_closure_dates") == ["2026-07-25", "2026-12-07"]
    finally:
        df._typhoon_past.clear(); df._typhoon_past.update(saved)


def test_typhoon_writeback_failure_keeps_loaded_and_retries(monkeypatch):
    """Codex 第 6 輪：補寫失敗（回 False 或例外）不影響載入狀態（ok 仍為 True），60 秒後再試；
    typhoon_closure 裡有、歷史清單沒有的日子也會補寫。"""
    saved = dict(df._typhoon_past)
    calls = []
    res = {"v": False}
    def fake_set(k, v):
        calls.append(list(v))
        if res["v"] == "raise":
            raise OSError("db down")
        return res["v"]
    monkeypatch.setattr(store, "read_meta", lambda k: ("ok", ["2026-07-25"]) if k == "typhoon_closure_dates"
                        else ("ok", {"date": "2026-09-01", "reason": "typhoon"}))
    monkeypatch.setattr(store, "set_meta", fake_set)
    try:
        df._typhoon_past.clear(); df._typhoon_past.update({"loaded": False, "dates": set()})
        df._load_typhoon_past()
        assert df._typhoon_past["loaded"] is True and df._typhoon_past["ok"] is True
        assert calls == [["2026-07-25", "2026-09-01"]] and df._typhoon_past.get("pending_wb")
        df._load_typhoon_past()                                       # 60 秒內不重寫
        assert len(calls) == 1
        df._typhoon_past["wb_retry"] = 0; res["v"] = "raise"
        df._load_typhoon_past()                                       # 例外：仍 loaded／ok
        assert len(calls) == 2 and df._typhoon_past["ok"] is True and df._typhoon_past["loaded"] is True
        df._typhoon_past["wb_retry"] = 0; res["v"] = True
        df._load_typhoon_past()
        assert len(calls) == 3 and not df._typhoon_past.get("pending_wb")
        df._load_typhoon_past()
        assert len(calls) == 3                                        # 寫成功後不再寫
    finally:
        df._typhoon_past.clear(); df._typhoon_past.update(saved)


def test_inst_cache_pair_mismatch_is_a_miss(inst_env, monkeypatch):
    """Codex 第 4 輪 #1：讀到的資料對不上前後兩次的快取項目時當成沒命中，不用全域來源標記補標。"""
    df._cache_set("inst_today", {"A": {}}, {"info": {"date": "20261012", "stale": False, "source": "twse_t86"}})
    monkeypatch.setattr(df, "_cache_get", lambda k, ttl=None: {"B": {}})
    df._inst_src["inst_today"] = "twse_t86"
    assert df._inst_cache_pair("inst_today") is None


def test_remember_typhoon_does_not_overwrite_history_when_not_loaded(monkeypatch):
    """Codex 第 4 輪 #4：颱風休市歷史讀取失敗時，不把只有今天的集合寫回資料庫。"""
    saved = dict(df._typhoon_past)
    writes = []
    monkeypatch.setattr(df, "_load_typhoon_past", lambda: None)
    monkeypatch.setattr(store, "set_meta", lambda k, v: writes.append(k))
    try:
        df._typhoon_past.update({"loaded": False, "dates": set()})
        df._remember_typhoon_closure("2026-12-07")
        assert writes == [] and "2026-12-07" in df._typhoon_past["dates"]
        df._typhoon_past.update({"loaded": True})
        df._remember_typhoon_closure("2026-12-08")
        assert writes == ["typhoon_closure_dates"]
    finally:
        df._typhoon_past.clear(); df._typhoon_past.update(saved)


def test_t86_scan_refresh_success_replaces_web_db_copy(inst_env, monkeypatch):
    days = df._inst_today_days()
    store.upsert_inst_daily(f"{days[0][:4]}-{days[0][4:6]}-{days[0][6:]}", _inst_rows())
    df.fetch_institutional_flow_info()
    monkeypatch.setattr(df, "_inst_day", lambda ds: ({"Z": {"name": "Z", "foreign_net": 1, "trust_net": 0,
                                                            "total_net": 1, "signal": "neutral"}}, "ok", "twse_t86"))
    assert set(df.fetch_institutional_flow(wait=-1)) == {"Z"}      # 掃描重抓來源成功
    _, wi = df.fetch_institutional_flow_info()
    assert wi["source"] == "twse_t86"


def test_t86_db_rows_with_missing_values_are_skipped(inst_env, monkeypatch):
    rows = {"A0": {"name": "A0", "foreign_net": 100, "trust_net": 0, "total_net": 100},
            "BAD": {"name": "x", "foreign_net": None, "trust_net": 1, "total_net": 1}}
    monkeypatch.setattr(store, "get_inst_day", lambda d: rows)
    assert set(df._inst_from_db("20261012")) == {"A0"}          # 缺值的列不補 0


def test_t86_web_falls_back_to_earlier_db_day_marked_stale(inst_env):
    store.upsert_inst_daily("2026-10-02", _inst_rows())
    d, info = df.fetch_institutional_flow_info()               # 網頁（預設 wait）
    assert set(d) == {"A0", "A1", "A2"}
    assert info == {"date": "20261002", "stale": True, "source": "db"}
    assert df.inst_used_date() == "2026-10-02"                 # 只看 inst_used_date 的呼叫端也標到原資料日
    assert "inst_today" not in df._cache                       # 不寫進共用快取
    # 冷卻期間網頁仍拿同一份 stale；掃描（wait=-1）拿空值，不用較早一天的資料
    d2, info2 = df.fetch_institutional_flow_info()
    assert d2 is d and info2["stale"] is True
    assert df.fetch_institutional_flow(wait=-1) == {}
    df._inst_fail_until.clear()
    assert df.fetch_institutional_flow(wait=-1) == {}


def test_inst_info_travels_with_cache_entry(inst_env, monkeypatch):
    """並行：A 拿到較早一天的 stale 資料後，B 成功刷新；A 手上的日期仍是自己那份的。之後的請求拿到新的日期。"""
    store.upsert_inst_daily("2026-10-02", _inst_rows())
    a, ia = df.fetch_institutional_flow_info()
    monkeypatch.setattr(df, "_inst_day", lambda ds: ({"Z": {"name": "Z", "foreign_net": 1, "trust_net": 0,
                                                            "total_net": 1, "signal": "neutral"}}, "ok", "twse_t86"))
    df._inst_fail_until.clear()
    b, ib = df.fetch_institutional_flow_info()
    assert ia["date"] == "20261002" and ia["stale"] is True
    assert ib["stale"] is False and ib["source"] == "twse_t86" and ib["date"] != "20261002"
    c, ic = df.fetch_institutional_flow_info()                 # 快取命中：資訊出自同一個快取項目
    assert c is b and ic == ib


def test_t86_scan_does_not_take_earlier_day_as_same_day(inst_env, monkeypatch):
    """今天（目標日）查無、往前一天兩來源都失敗：那一天的資料庫資料不算同日，掃描拿空值；網頁拿到並標 stale。"""
    days = df._inst_today_days()
    monkeypatch.setattr(df, "_inst_day", lambda ds: ({}, "empty", None) if ds == days[0] else ({}, "error", None))
    iso1 = f"{days[1][:4]}-{days[1][4:6]}-{days[1][6:]}"
    store.upsert_inst_daily(iso1, _inst_rows())
    d, info = df.fetch_institutional_flow_info(wait=-1)
    assert d == {} and "inst_today" not in df._cache
    w, wi = df.fetch_institutional_flow_info()
    assert set(w) == {"A0", "A1", "A2"} and wi == {"date": days[1], "stale": True, "source": "db"}


def test_t86_web_gets_db_stale_during_scan_cooldown(inst_env):
    store.upsert_inst_daily("2026-10-02", _inst_rows())
    assert df.fetch_institutional_flow(wait=-1) == {}              # 掃描先遇到故障，開始 3 分鐘冷卻
    w, wi = df.fetch_institutional_flow_info()                     # 網頁在冷卻期間仍查得到資料庫較早一天
    assert set(w) == {"A0", "A1", "A2"} and wi["stale"] is True and wi["date"] == "20261002"
    assert df.fetch_institutional_flow(wait=-1) == {}


def test_t86_dated_query_never_uses_earlier_day(inst_env):
    store.upsert_inst_daily("2026-10-02", _inst_rows())
    assert df.fetch_institutional_flow("20261005") == {}


def test_inst_rank_reports_stale_date(inst_env, monkeypatch):
    store.upsert_inst_daily("2026-10-02", _inst_rows())
    monkeypatch.setattr(su, "build_live_universe", lambda *a, **k: [])
    c = app_module.app.test_client()
    j = c.get("/api/market/inst-rank").get_json()
    assert j["stale"] is True and j["date"] == "20261002"


# ── 4. 財經日曆：部分來源失敗時依來源沿用快照 ──
class _Resp:
    def __init__(self, data, code=200):
        self._d, self.status_code = data, code

    def json(self):
        return self._d


@pytest.fixture()
def econ_env(monkeypatch):
    ec._cache.clear()
    for k in ("fmp", "fred"):
        store.set_meta("econ_src_good:" + k, {})
    monkeypatch.setenv("FMP_API_KEY", "k")
    monkeypatch.setenv("FRED_API_KEY", "f")
    monkeypatch.setattr(ec, "_fmp_plan_skip_until", 0, raising=False)
    yield
    ec._cache.clear()
    for k in ("fmp", "fred"):
        store.set_meta("econ_src_good:" + k, {})


def _econ_route(fmp_ok, d):
    fmp_rows = [
        {"date": f"{d} 12:30:00", "country": "US", "event": "CPI (YoY)", "previous": "3.0", "estimate": "3.1",
         "actual": None, "impact": "High"},
        {"date": f"{d} 12:15:00", "country": "US", "event": "ADP Employment Change", "previous": "1.85",
         "estimate": None, "actual": None, "impact": "High"},
    ]

    def fake_get(url, **k):
        if url == ec.FMP_URL:
            return _Resp(fmp_rows) if fmp_ok else _Resp({"Error": "down"}, 500)
        if "release/dates" in url:
            return _Resp({"release_dates": [{"date": d, "release_id": 10, "release_name": "Consumer Price Index"}]})
        if "series/release" in url:
            return _Resp({"releases": []})
        if "series/observations" in url:
            return _Resp({"observations": []})
        return _Resp({}, 404)
    return fake_get


def _cpi_vintage(p, rel_tpe, o0, o1):
    """FRED 歷史版本：公布日（美東）當天起的版本含本期 o0，前一天的版本最新只到 o1。"""
    rel = ec._us_release_date({"dt": f"{rel_tpe}T12:30:00+00:00", "date": rel_tpe})
    if p.get("realtime_end", "9999") >= rel:
        return {"observations": [{"date": o0, "value": "3.3"}, {"date": o1, "value": "3.0"}]}
    return {"observations": [{"date": o1, "value": "3.0"}]}


def test_econ_partial_failure_merges_last_good_snapshot(econ_env, monkeypatch):
    d = (datetime.now(ec._TPE) + timedelta(days=3)).strftime("%Y-%m-%d")
    monkeypatch.setattr(ec.requests, "get", _econ_route(True, d))
    first = ec.fetch_economic_calendar(force=True)
    assert "stale_sources" not in first
    monkeypatch.setattr(ec.requests, "get", _econ_route(False, d))   # FMP 失敗、FRED 成功
    out = ec.fetch_economic_calendar(force=True)
    assert out["status"] == "ok" and out["sources"] == {"fmp": False, "fred": True}
    assert "fmp" in out["stale_sources"]
    cpi = next(e for e in out["events"] if "CPI" in e["zh"])
    assert cpi["prev"] == 3.0 and cpi["estimate"] == 3.1             # 同一事件只補這次缺的欄位
    assert set(cpi["stale_fields"]) == {"prev", "estimate"} and cpi["stale_from"]["source"] == "FMP"
    assert not any("ADP" in e["zh"] for e in out["events"])           # 本輪沒有的事件不整筆加回
    assert "_src" not in cpi and "_fmp_vals" not in cpi and "_fred_set" not in cpi
    c, fresh = ec._cache_age_ok()
    assert fresh                                                       # 有沿用：仍可用，但 TTL 縮短
    ec._cache["econ"] = (time.time() - 601, c[1])
    assert ec._cache_age_ok()[1] is False


def test_econ_snapshot_too_old_not_used(econ_env, monkeypatch):
    d = (datetime.now(ec._TPE) + timedelta(days=3)).strftime("%Y-%m-%d")
    monkeypatch.setattr(ec.requests, "get", _econ_route(True, d))
    ec.fetch_economic_calendar(force=True)
    ec._cache["src_good"]["fmp"]["at"] = time.time() - 13 * 3600
    old = store.get_meta("econ_src_good:fmp"); old["at"] = time.time() - 13 * 3600
    store.set_meta("econ_src_good:fmp", old)                                   # 資料庫那份也超過 12 小時
    monkeypatch.setattr(ec.requests, "get", _econ_route(False, d))
    out = ec.fetch_economic_calendar(force=True)
    assert "stale_sources" not in out
    assert not any("ADP" in e["zh"] for e in out["events"])


def test_econ_fred_filled_actual_survives_fred_failure(econ_env, monkeypatch):
    """FRED 官方資料庫填入的公布值存進 FRED 快照；下一輪 FRED 失敗、FMP 仍沒有公布值時補回並標來源。"""
    now = datetime.now(ec._TPE)
    yday = (now - timedelta(days=1)).strftime("%Y-%m-%d")
    o0 = (now - timedelta(days=31)).strftime("%Y-%m-%d"); o1 = (now - timedelta(days=62)).strftime("%Y-%m-%d")
    fmp_rows = [{"date": f"{yday} 12:30:00", "country": "US", "event": "CPI (YoY)", "previous": "3.0",
                 "estimate": "3.1", "actual": None, "impact": "High"}]

    def route(fred_ok):
        def fake_get(url, **k):
            if url == ec.FMP_URL:
                return _Resp(fmp_rows)
            if not fred_ok:
                return _Resp({}, 500)
            p = k.get("params") or {}
            if "release/dates" in url:
                return _Resp({"release_dates": [{"date": yday, "release_id": 10, "release_name": "Consumer Price Index"}]})
            if "series/release" in url:
                return _Resp({"releases": [{"id": 10}]} if p.get("series_id") == "CPIAUCNS" else {"releases": []})
            if "series/observations" in url:
                if p.get("series_id") == "CPIAUCNS":
                    return _Resp(_cpi_vintage(p, yday, o0, o1))
                return _Resp({"observations": []})
            return _Resp({}, 404)
        return fake_get
    monkeypatch.setattr(ec.requests, "get", route(True))
    first = ec.fetch_economic_calendar(force=True)
    c1 = next(e for e in first["events"] if "CPI" in e["zh"])
    assert c1["actual"] == 3.3
    ec._cache.pop("vintage", None); ec._cache.pop("recent", None)   # 抓過的版本會記住；兩份都清掉才是「這輪 FRED 失敗」
    monkeypatch.setattr(ec.requests, "get", route(False))
    out = ec.fetch_economic_calendar(force=True)
    c2 = next(e for e in out["events"] if "CPI" in e["zh"])
    assert c2["actual"] == 3.3 and c2["stale_fields"] == ["actual"] and c2["stale_from"]["source"] == "FRED"
    assert c2["estimate"] == 3.1 and "fred" in out["stale_sources"]


def test_econ_fred_obs_failure_keeps_previous_fred_snapshot(econ_env, monkeypatch):
    """FRED 發布日曆成功、觀測值查詢失敗：不存缺值的 FRED 快照，並用上一份補回公布值。"""
    now = datetime.now(ec._TPE)
    yday = (now - timedelta(days=1)).strftime("%Y-%m-%d")
    o0 = (now - timedelta(days=31)).strftime("%Y-%m-%d"); o1 = (now - timedelta(days=62)).strftime("%Y-%m-%d")
    monkeypatch.delenv("FMP_API_KEY")

    def route(obs_ok):
        def fake_get(url, **k):
            p = k.get("params") or {}
            if "release/dates" in url:
                return _Resp({"release_dates": [{"date": yday, "release_id": 10, "release_name": "Consumer Price Index"}]})
            if "series/release" in url:
                return _Resp({"releases": [{"id": 10}]} if p.get("series_id") == "CPIAUCNS" else {"releases": []})
            if "series/observations" in url:
                if not obs_ok:
                    return _Resp({}, 503)
                if p.get("series_id") == "CPIAUCNS":
                    return _Resp(_cpi_vintage(p, yday, o0, o1))
                return _Resp({"observations": []})
            return _Resp({}, 404)
        return fake_get
    monkeypatch.setattr(ec.requests, "get", route(True))
    ec.fetch_economic_calendar(force=True)
    at0 = ec._cache["src_good"]["fred"]["at"]
    ec._cache.pop("vintage", None); ec._cache.pop("recent", None)   # 抓過的版本會記住；兩份都清掉才是「這輪查詢失敗」
    monkeypatch.setattr(ec.requests, "get", route(False))
    out = ec.fetch_economic_calendar(force=True)
    cpi = next(e for e in out["events"] if "CPI" in e["zh"])
    assert cpi["actual"] == 3.3 and "actual" in cpi["stale_fields"] and cpi["stale_from"]["source"] == "FRED"
    assert ec._cache["src_good"]["fred"]["at"] == at0                          # 沒被缺值的這輪覆蓋
    assert store.get_meta("econ_src_good:fred")["at"] == at0


def test_econ_fred_obs_failure_with_empty_schedule_still_fills(econ_env, monkeypatch):
    """FRED 發布排程成功回空、觀測值查詢失敗：FMP 的同一事件仍用 FRED 快照補公布值。"""
    now = datetime.now(ec._TPE)
    yday = (now - timedelta(days=1)).strftime("%Y-%m-%d")
    zh = ec._match("CPI (YoY)")[0]
    store.set_meta("econ_src_good:fred", {"at": time.time() - 60, "events": [
        {"date": yday, "zh": zh, "prev": None, "estimate": None, "actual": 3.3, "unit": "%"}]})
    ec._cache.pop("src_good", None)
    fmp_rows = [{"date": f"{yday} 12:30:00", "country": "US", "event": "CPI (YoY)", "previous": "3.0",
                 "estimate": "3.1", "actual": None, "impact": "High"}]

    def fake_get(url, **k):
        if url == ec.FMP_URL:
            return _Resp(fmp_rows)
        if "release/dates" in url:
            return _Resp({"release_dates": []})
        if "series/release" in url:
            return _Resp({"releases": []})
        if "series/observations" in url:
            return _Resp({}, 503)
        return _Resp({}, 404)
    monkeypatch.setattr(ec.requests, "get", fake_get)
    out = ec.fetch_economic_calendar(force=True)
    cpi = next(e for e in out["events"] if e["zh"] == zh)
    assert cpi["actual"] == 3.3 and cpi["stale_fields"] == ["actual"] and cpi["stale_from"]["source"] == "FRED"


def test_econ_merge_prefers_newer_db_snapshot(econ_env):
    ec._cache["src_good"] = {"fmp": {"at": time.time() - 3600, "events": [{"date": "2026-12-10", "zh": "x", "prev": 1.0}]}}
    store.set_meta("econ_src_good:fmp", {"at": time.time() - 60, "events": [{"date": "2026-12-10", "zh": "x", "prev": 2.0}]})
    evs = [{"date": "2026-12-10", "zh": "x", "prev": None, "estimate": None, "actual": None}]
    got = ec._merge_source_snapshots(evs, {"fmp"}, "2026-12-01", "2026-12-31")
    assert evs[0]["prev"] == 2.0 and "fmp" in got


def test_econ_snapshot_save_does_not_overwrite_newer(econ_env):
    newer = {"at": time.time() + 100, "events": [{"date": "2099-01-01", "zh": "x"}]}
    assert store.set_meta_if_newer("econ_src_good:fmp", newer, newer["at"])     # 別的實例剛存了更新的一份
    ec._save_source_snapshots({"fmp": [{"date": "2099-01-02", "zh": "y"}], "fred": []})
    assert store.get_meta("econ_src_good:fmp")["events"][0]["zh"] == "x"      # 較新的不被覆蓋
    assert ec._cache["src_good"]["fmp"]["events"][0]["zh"] == "x"
    assert store.get_meta("econ_src_good:fred")["events"] == []               # 各來源分開存


def test_econ_fred_failure_returns_none(monkeypatch):
    monkeypatch.setenv("FRED_API_KEY", "f")
    monkeypatch.setattr(ec.requests, "get", lambda url, **k: _Resp({}, 500))
    assert ec._fred_future_releases("2026-01-01", "2026-01-10") is None
    monkeypatch.delenv("FRED_API_KEY")
    assert ec._fred_future_releases("2026-01-01", "2026-01-10") == []     # 沒設金鑰＝沒有來源，不算失敗


# ── 6. 個股研究：讀取失敗明確標示，站主／會員分流 ──
def test_instrument_errors_owner_sees_detail():
    rs = {"error": "Timeout: finmind 503"}
    out = {"valuation": None, "valuation_error": "KeyError: 'x'", "revenue_status": rs, "trading_days": []}
    app_module._instrument_errors(out, True)
    assert out["valuation_error"] == "KeyError: 'x'"
    blocks = {e["block"]: e for e in out["failed_blocks"]}
    assert blocks["valuation"]["label"] == "估值" and blocks["valuation"]["detail"] == "KeyError: 'x'"
    assert blocks["revenue_status"]["detail"] == "Timeout: finmind 503"


def test_instrument_errors_member_neutral_and_no_cache_mutation():
    rs = {"error": "Timeout: finmind 503", "status": "?"}
    out = {"valuation_error": "KeyError: secret_internal_path", "vol_official_days": None,
           "vol_official_error": "OperationalError: db", "revenue_status": rs}
    app_module._instrument_errors(out, False)
    assert out["valuation_error"] == app_module._INSTR_NEUTRAL_ERR
    assert out["vol_official_error"] == app_module._INSTR_NEUTRAL_ERR
    assert out["revenue_status"]["error"] == app_module._INSTR_NEUTRAL_ERR
    assert rs["error"] == "Timeout: finmind 503"                       # 原物件（可能是模組快取）不被改
    assert all("detail" not in e for e in out["failed_blocks"])
    assert "secret_internal_path" not in str(out)
    assert out["vol_official_days"] is None                            # 失敗不是 0


def test_instrument_flags_errors_redacted_for_member():
    shared_errors = ["twse_disposal: ConnectionError host=openapi.twse.com.tw"]
    fl = {"flags": [], "errors": shared_errors, "short_error": "OperationalError: db locked"}
    out = {"flags": fl}
    app_module._instrument_errors(out, False)
    assert out["flags"]["errors"] == [] and out["flags"]["partial"] is True
    assert out["flags"]["short_error"] == app_module._INSTR_NEUTRAL_ERR
    assert out["flags_error"] == app_module._INSTR_NEUTRAL_ERR
    assert "openapi.twse.com.tw" not in str(out) and "locked" not in str(out)
    assert fl["errors"] is shared_errors and shared_errors                    # 快取物件不被改
    assert {"block": "flags", "label": "交易旗標"} in out["failed_blocks"]
    own = {"flags": {"flags": [], "errors": list(shared_errors)}, "announcements": {"error": "boom"}}
    app_module._instrument_errors(own, True)
    assert "openapi.twse.com.tw" in own["flags_error"] and own["announcements_error"] == "boom"


def test_instrument_valuation_source_failure_marked(monkeypatch):
    import fundamentals as fd
    monkeypatch.setattr(fd, "_fetch_twse_valuation_web", lambda: None)
    monkeypatch.setattr(fd, "_fetch_twse_valuation", lambda: None)
    monkeypatch.setattr(fd, "_fetch_tpex_valuation", lambda: {"6488": {"pe": 10, "source": "tpex_openapi"}})
    fd._cache.pop("valuation_map", None)
    vm, failed = fd.fetch_valuation_map_status()
    assert "2330" not in vm and failed == ["上市"]
    assert fd.fetch_valuation_map_status()[1] == ["上市"]                 # 快取命中：失敗市場跟著同一份表
    assert fd.fetch_valuation_map() is vm
    fd._cache.pop("valuation_map", None)
    src = _app_source()   # 12/20 路由拆到 routes/，改讀 app 全部原始碼
    assert 'out["valuation_error"] = f"估值來源（{_mk}）本次抓取失敗"' in src
    assert '除權息來源（{_mk}）本次抓取失敗' in src


def test_instrument_revenue_all_sources_failed_marked_in_source():
    src = _app_source()   # 12/20 路由拆到 routes/，改讀 app 全部原始碼
    assert 'out["monthly_revenue_error"] = "月營收來源本次抓取失敗' in src


def test_instrument_failure_paths_not_zero_in_source():
    src = _app_source()   # 12/20 路由拆到 routes/，改讀 app 全部原始碼
    assert 'out["vol_official_days"] = None' in src and 'out["vol_official_days"] = 0' not in src
    assert '_instrument_errors(out, _viewer_is_owner())' in src


# ── 7. 參數驗證與空結果標示 ──
def test_screener_unknown_sector_400(monkeypatch):
    monkeypatch.setattr(su, "build_live_universe", lambda *a, **k: [{"code": "2330", "sector": "半導體業"}])
    c = app_module.app.test_client()
    r = c.get("/api/screener?sector=" + "不存在的產業")
    assert r.status_code == 400 and r.get_json()["error"] == "未知的產業類別"
    r = c.get("/api/screener?min_price=abc")
    assert r.status_code == 400
    for bad in ("min_price=NaN", "max_chg_pct=inf", "limit=abc", "limit=0"):
        assert c.get("/api/screener?" + bad).status_code == 400, bad


def test_screener_empty_result_marked(monkeypatch):
    monkeypatch.setattr(su, "screen_universe", lambda f: [])
    monkeypatch.setattr(su, "get_universe_data_meta", lambda: {"sector_data_ok": True})
    c = app_module.app.test_client()
    j = c.get("/api/screener?sector=" + "半導體業").get_json()
    assert j["count"] == 0 and j["empty"] is True and j["empty_reason"] == "no_match"
    monkeypatch.setattr(su, "get_universe_data_meta", lambda: {"sector_data_ok": False})
    j = c.get("/api/screener?sector=" + "水泥工業").get_json()
    assert j["empty_reason"] == "sector_data_unavailable"
    monkeypatch.setattr(su, "get_universe_data_meta", lambda: {"fetch_ok": False, "tse_quote_date": None, "otc_quote_date": None})
    monkeypatch.setattr(su, "raw_known_failed", lambda: True)          # 12/28：是否整份抓不到改看手上的結果，不另外下載
    j = c.get("/api/screener?q=2330").get_json()
    assert j["empty_reason"] == "no_universe_data"


def test_valid_sector_accepts_live_universe_names(monkeypatch):
    monkeypatch.setattr(su, "build_live_universe", lambda *a, **k: [{"code": "9", "sector": "新產業名"}])
    assert app_module._valid_sector("半導體業") and app_module._valid_sector("未分類")
    assert app_module._valid_sector("新產業名") and not app_module._valid_sector("亂打的")


def test_radar_bad_kind_400_and_empty_marked(monkeypatch):
    import fundamentals as fd
    monkeypatch.setattr(fd, "fetch_monthly_revenue_map", lambda: {})
    monkeypatch.setattr(fd, "fetch_valuation_map", lambda: {})
    monkeypatch.setattr(fd, "fetch_valuation_map_status", lambda: ({}, []))
    monkeypatch.setattr(store, "get_recent_signals", lambda limit=60, days_back=7: [])
    c = app_module.app.test_client()
    assert c.get("/api/fundamentals_radar?kind=bogus").status_code == 400
    r = c.get("/api/fundamentals_radar?kind=growth")       # 12/06 併入 UI5：月營收讀不到回 503（不回空榜）；
    assert r.status_code == 503 and r.get_json().get("error") and "rows" not in r.get_json()   # 經保護層改寫成通用錯誤，前端依 HTTP 狀態顯示讀取失敗
    rev = {"1101": {"name": "x", "sector_name": "水泥", "period": "11411", "yoy_pct": 30, "cum_yoy_pct": 20,
                    "mom_pct": 2, "revenue": 500000, "revenue_ly": 300000}}
    monkeypatch.setattr(fd, "fetch_monthly_revenue_map", lambda: rev)
    j = c.get("/api/fundamentals_radar?kind=value").get_json()
    assert j["count"] == 0 and j["empty_reason"] == "no_valuation_data"


# ── 8. 法人連買：依交易日曆逐日 ──
@pytest.fixture()
def streak_client(monkeypatch):
    app_module._INST_STREAK_CACHE["v"] = None
    with store._conn() as conn:
        conn.execute("DELETE FROM inst_daily")
    import finmind_data
    monkeypatch.setattr(finmind_data, "_tday", lambda d: d.weekday() < 5)
    uni = [{"code": c, "name": c, "close": 50.0, "change_pct": 1.0, "sector": "半導體", "is_etf": False}
           for c in ("AAA", "BBB")]
    monkeypatch.setattr(su, "build_full_universe", lambda *a, **k: uni)
    yield app_module.app.test_client()
    app_module._INST_STREAK_CACHE["v"] = None


def _day(d, **net):
    store.upsert_inst_daily(d, {c: {"name": c, "foreign_net": f, "trust_net": t, "total_net": f + t}
                                for c, (f, t) in net.items()})


def test_streak_stops_at_missing_trading_day_and_marks_unconfirmed(streak_client):
    for d in ("2026-10-01", "2026-10-02", "2026-10-06", "2026-10-07"):   # 10-05（週一）缺資料
        _day(d, AAA=(100, 0), BBB=(50, 0))
    j = streak_client.get("/api/market/inst-streak").get_json()
    assert j["missing_day"] == "2026-10-05" and j["days"] == 2
    a = next(r for r in j["foreign_buy"] if r["code"] == "AAA")
    assert a["f_streak"] == 2 and a["f_unconfirmed"] is True             # 不跨過缺的那天
    assert a["f_5d"] is None                                               # 不足 5 個連續交易日不湊合計


def test_streak_stock_missing_row_is_unknown_not_zero(streak_client):
    for d in ("2026-09-30", "2026-10-01", "2026-10-02", "2026-10-05", "2026-10-06"):
        if d == "2026-10-02":
            _day(d, BBB=(10, 0))                                          # AAA 這天缺列（其他股票有資料）
        else:
            _day(d, AAA=(100, 0), BBB=(10, 0))
    j = streak_client.get("/api/market/inst-streak").get_json()
    assert j["missing_day"] is None and j["days"] == 5
    a = next(r for r in j["foreign_buy"] if r["code"] == "AAA")
    assert a["f_streak"] == 2 and a["f_unconfirmed"] is True and a["f_5d"] is None
    b = next(r for r in j["foreign_buy"] if r["code"] == "BBB")
    assert b["f_streak"] == 5 and b["f_unconfirmed"] is True and b["f_5d"] == 50   # 走到最舊一天：下限


def test_streak_across_weekend_is_continuous(streak_client):
    _day("2026-09-30", AAA=(-100, 0))                                      # 更早一天賣超：連買確定從 10-01 開始
    for d in ("2026-10-01", "2026-10-02", "2026-10-05"):                 # 中間是週末，連續
        _day(d, AAA=(100, 0))
    j = streak_client.get("/api/market/inst-streak").get_json()
    assert j["missing_day"] is None and j["days"] == 4
    a = next(r for r in j["foreign_buy"] if r["code"] == "AAA")
    assert a["f_streak"] == 3 and a["f_unconfirmed"] is False


def test_streak_reaching_oldest_available_day_is_unconfirmed(streak_client):
    for d in ("2026-12-01", "2026-12-02"):
        _day(d, AAA=(100, 0))
    j = streak_client.get("/api/market/inst-streak").get_json()
    a = next(r for r in j["foreign_buy"] if r["code"] == "AAA")
    assert a["f_streak"] == 2 and a["f_unconfirmed"] is True           # 再往前沒有資料：天數是下限


def test_streak_change_does_not_touch_scanner():
    src = open(os.path.join(_ROOT, "scanner.py"), encoding="utf-8").read()
    assert "_inst_trading_chain" not in src and "inst-streak" not in src


# ── 9. 明年休市日曆 ──
def test_holiday_calendar_status(monkeypatch):
    monkeypatch.setattr(df, "_fetch_official_holiday_set", lambda: None)
    st = df.holiday_calendar_status(datetime(2030, 11, 3, 9, 0, tzinfo=_TPE))
    assert st == {"year": 2031, "check": True, "static": False, "official": None}
    monkeypatch.setattr(df, "_fetch_official_holiday_set", lambda: {"2031-01-01"})
    assert df.holiday_calendar_status(datetime(2030, 11, 3, tzinfo=_TPE))["official"] is True
    called = []
    monkeypatch.setattr(df, "_fetch_official_holiday_set", lambda: called.append(1))
    st = df.holiday_calendar_status(datetime(2030, 10, 3, tzinfo=_TPE))
    assert st["check"] is False and called == []                         # 11 月前不檢查也不連線


def _patch_send(monkeypatch, ok=True):
    import telegram_bot
    sent = []
    def _sa(m, level="info", **k):
        assert k.get("private") is True and k.get("web_event") is False      # 只給站主、不寫全站系統通知
        sent.append((m, level))
        return ok
    monkeypatch.setattr(telegram_bot, "send_alert", _sa)
    return sent


def test_holiday_calendar_alert_once_per_week(monkeypatch):
    import scheduled_jobs as sj
    monkeypatch.setattr(df, "_fetch_official_holiday_set", lambda: None)
    sent = _patch_send(monkeypatch)
    yr = 2040 + int(time.time()) % 50
    now = datetime(yr, 11, 20, 8, 40, tzinfo=_TPE)
    assert sj._check_holiday_calendar(now) is True
    assert sj._check_holiday_calendar(now) is False                       # 一週內不重複
    assert len(sent) == 1 and str(yr + 1) in sent[0][0] and sent[0][1] == "warning"
    assert isinstance(sent[0][0], str)
    assert sj._check_holiday_calendar(datetime(yr, 10, 20, tzinfo=_TPE)) is False   # 11 月前不通知
    monkeypatch.setattr(store, "claim_notice", lambda key, ttl_sec=600: True)          # 資料庫去重失敗（放行）
    assert sj._check_holiday_calendar(now) is False and len(sent) == 1               # 本實例仍守住每週一次


def test_holiday_calendar_alert_retries_when_delivery_fails(monkeypatch):
    import scheduled_jobs as sj
    monkeypatch.setattr(df, "_fetch_official_holiday_set", lambda: None)
    yr = 2100 + int(time.time()) % 50
    now = datetime(yr, 11, 20, 8, 40, tzinfo=_TPE)
    sent = _patch_send(monkeypatch, ok=False)                                 # 所有管道都失敗
    assert sj._check_holiday_calendar(now) is False and len(sent) == 1
    sent2 = _patch_send(monkeypatch, ok=True)                                 # 管道恢復：下一次照樣送
    assert sj._check_holiday_calendar(now) is True and len(sent2) == 1


def test_holiday_calendar_no_alert_when_static_loaded(monkeypatch):
    import scheduled_jobs as sj
    sent = _patch_send(monkeypatch)
    monkeypatch.setattr(df, "_fetch_official_holiday_set", lambda: None)
    assert sj._check_holiday_calendar(datetime(2026, 11, 20, tzinfo=_TPE)) is False   # 2027 已在靜態表
    assert sent == []


# ── 10. 殖利率 0 ──
def _seg(name):
    from tests._appsrc import dashboard_part
    return dashboard_part(name)   # 12/20 大檔切成同號字母段，一起讀


def test_zero_yield_labelled_not_dash():
    v5 = _seg("35-research-v5.js")
    assert "const v5Yld=" in v5 and "0%（未配息）" in v5
    assert "yl:v5Num(v.yield_pct)" in v5 and "v5Num(val.yield_pct)??" not in v5      # 12/27：不逐欄拿備援的舊殖利率湊
    assert "v5Yld(" in _seg("34-radar-market.js")      # 12/28：38 的舊雷達名單已移除，名單只剩 34 這一份
    built = open(os.path.join(_ROOT, "templates", "dashboard.html"), encoding="utf-8").read()
    assert "const v5Yld=" in built and "v5ErrNote()" in built


def test_typhoon_reset_keeps_unwritten_dates(monkeypatch):
    """Codex 第 7 輪 #1：換日時，還沒寫回資料庫的休市日留在記憶體，資料庫恢復後補寫，不被當成交易日。"""
    saved = dict(df._typhoon_past)
    writes = {}
    try:
        df._typhoon_past.clear(); df._typhoon_past.update({"loaded": True, "ok": True, "dates": {"2026-12-07"},
                                                           "pending_wb": True})
        df._reset_typhoon_state()
        assert df._typhoon_past["loaded"] is False and "2026-12-07" in df._typhoon_past["dates"]
        monkeypatch.setattr(store, "read_meta", lambda k: ("ok", ["2026-07-25"]) if k == "typhoon_closure_dates"
                            else ("missing", None))
        monkeypatch.setattr(store, "set_meta", lambda k, v: writes.__setitem__(k, v) or True)
        df._load_typhoon_past()
        assert writes.get("typhoon_closure_dates") == ["2026-07-25", "2026-12-07"]
        assert "2026-12-07" in df._typhoon_past["dates"]
        # 已寫回（沒有待補寫）時，換日照常清空、改從資料庫重新載入
        df._reset_typhoon_state()
        assert df._typhoon_past["dates"] == set()
    finally:
        df._typhoon_past.clear(); df._typhoon_past.update(saved)


def test_typhoon_bad_closure_date_not_merged_into_history(monkeypatch):
    """Codex 第 7 輪 #2：typhoon_closure 的日期格式不對時不併入歷史、不寫回，下次載入不會整份被拒。"""
    saved = dict(df._typhoon_past)
    writes = []
    monkeypatch.setattr(store, "read_meta", lambda k: ("ok", ["2026-07-25"]) if k == "typhoon_closure_dates"
                        else ("ok", {"date": "bad-date", "reason": "typhoon"}))
    monkeypatch.setattr(store, "set_meta", lambda k, v: writes.append(list(v)) or True)
    try:
        df._typhoon_past.clear(); df._typhoon_past.update({"loaded": False, "dates": {"also-bad"}})
        df._load_typhoon_past()
        assert df._typhoon_past["loaded"] is True and "bad-date" not in df._typhoon_past["dates"]
        assert all("bad" not in d for w in writes for d in w)
    finally:
        df._typhoon_past.clear(); df._typhoon_past.update(saved)


def test_mis_override_removes_today_from_persisted_history(monkeypatch):
    """Codex 第 8 輪 #2：官方行情確認今天有成交時，歷史清單裡的今天也移除並寫回，不被當成休市日。"""
    from datetime import datetime as _dt
    import realtime
    saved_p, saved_s = dict(df._typhoon_past), dict(df._typhoon_state)
    now = _dt(2026, 12, 7, 11, 30)          # 週一
    today = now.strftime("%Y-%m-%d")
    mem = {"typhoon_closure_dates": ["2026-07-25", today],
           "typhoon_closure": {"date": today, "reason": "typhoon", "source": "dgpa"}}
    monkeypatch.setattr(store, "read_meta", lambda k: ("ok", mem.get(k)) if k in mem else ("missing", None))
    monkeypatch.setattr(store, "get_meta", lambda k, d=None: mem.get(k, d))
    monkeypatch.setattr(store, "set_meta", lambda k, v: mem.__setitem__(k, v) or True)
    monkeypatch.setattr(df, "_fetch_official_holiday_set", lambda: set())
    monkeypatch.setattr(df, "_closure_notify", lambda *a, **k: None)
    monkeypatch.setattr(realtime, "fetch_mis", lambda *a, **k: {"2330": {"code": "2330", "date": today, "price": 1.0}})
    try:
        df._typhoon_past.clear(); df._typhoon_past.update({"loaded": False, "dates": set()})
        df._typhoon_state.update({"date": None, "reason": None, "resolved": False, "last_probe": 0.0})
        assert df.refresh_typhoon_state(now) is None
        assert today not in mem["typhoon_closure_dates"] and "2026-07-25" in mem["typhoon_closure_dates"]
        assert mem["typhoon_closure"]["source"] == "mis_override"
    finally:
        df._typhoon_past.clear(); df._typhoon_past.update(saved_p)
        df._typhoon_state.clear(); df._typhoon_state.update(saved_s)


def _mis_override_env(monkeypatch, today, mem, read_state):
    import realtime
    monkeypatch.setattr(store, "read_meta",
                        lambda k: ("error", None) if read_state["fail"] else (("ok", mem.get(k)) if k in mem else ("missing", None)))
    monkeypatch.setattr(store, "get_meta", lambda k, d=None: mem.get(k, d))
    def _set(k, v):
        if read_state.get("write_fail") and k == "typhoon_closure_dates":
            return False
        mem[k] = v
        return True
    monkeypatch.setattr(store, "set_meta", _set)
    monkeypatch.setattr(df, "_fetch_official_holiday_set", lambda: set())
    monkeypatch.setattr(df, "_closure_notify", lambda *a, **k: None)
    monkeypatch.setattr(realtime, "fetch_mis", lambda *a, **k: {"2330": {"code": "2330", "date": today, "price": 1.0}})


def test_mis_override_survives_history_read_failure(monkeypatch):
    """Codex 第 9 輪 #1：行情推翻當下歷史讀不到，之後讀到時仍把今天從歷史扣掉並寫回。"""
    from datetime import datetime as _dt
    saved_p, saved_s = dict(df._typhoon_past), dict(df._typhoon_state)
    now = _dt(2026, 12, 7, 11, 30); today = "2026-12-07"
    mem = {"typhoon_closure_dates": ["2026-07-25", today],
           "typhoon_closure": {"date": today, "reason": "typhoon", "source": "dgpa"}}
    st = {"fail": True}
    _mis_override_env(monkeypatch, today, mem, st)
    try:
        df._typhoon_past.clear(); df._typhoon_past.update({"loaded": False, "dates": set()})
        df._typhoon_state.update({"date": None, "reason": None, "resolved": False, "last_probe": 0.0})
        assert df.refresh_typhoon_state(now) is None
        assert df._typhoon_past["loaded"] is False
        st["fail"] = False; df._typhoon_past.pop("retry", None)
        df._load_typhoon_past()
        assert today not in df._typhoon_past["dates"] and today not in mem["typhoon_closure_dates"]
    finally:
        df._typhoon_past.clear(); df._typhoon_past.update(saved_p)
        df._typhoon_state.clear(); df._typhoon_state.update(saved_s)


def test_mis_override_survives_writeback_failure_across_day_change(monkeypatch):
    """Codex 第 9 輪 #2：移除寫回失敗後換日重新載入，不會把已確認有成交的日子加回來。"""
    from datetime import datetime as _dt
    saved_p, saved_s = dict(df._typhoon_past), dict(df._typhoon_state)
    now = _dt(2026, 12, 7, 11, 30); today = "2026-12-07"
    mem = {"typhoon_closure_dates": ["2026-07-25", today],
           "typhoon_closure": {"date": today, "reason": "typhoon", "source": "dgpa"}}
    st = {"fail": False, "write_fail": True}
    _mis_override_env(monkeypatch, today, mem, st)
    try:
        df._typhoon_past.clear(); df._typhoon_past.update({"loaded": False, "dates": set()})
        df._typhoon_state.update({"date": None, "reason": None, "resolved": False, "last_probe": 0.0})
        assert df.refresh_typhoon_state(now) is None
        assert today in mem["typhoon_closure_dates"] and df._typhoon_past.get("pending_wb")
        df._reset_typhoon_state()                                   # 換日
        st["write_fail"] = False
        df._load_typhoon_past()
        assert today not in df._typhoon_past["dates"]                # 記憶體立刻扣掉；資料庫等 60 秒重試
        df._typhoon_past["wb_retry"] = 0
        df._load_typhoon_past()
        assert mem["typhoon_closure_dates"] == ["2026-07-25"]
        # 程序重啟（記憶體清空）：typhoon_closure 的 mis_override 標記仍讓今天不算休市
        mem["typhoon_closure_dates"] = ["2026-07-25", today]
        df._typhoon_past.clear(); df._typhoon_past.update({"loaded": False, "dates": set()})
        df._load_typhoon_past()
        assert today not in df._typhoon_past["dates"] and mem["typhoon_closure_dates"] == ["2026-07-25"]
    finally:
        df._typhoon_past.clear(); df._typhoon_past.update(saved_p)
        df._typhoon_state.clear(); df._typhoon_state.update(saved_s)
