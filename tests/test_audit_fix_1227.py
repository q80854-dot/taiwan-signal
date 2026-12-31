# -*- coding: utf-8 -*-
"""12/27 整體分析後的資料正確性修正。"""
import math

import pytest

import stock_universe as su


def _row(code, mk="TSE", close=50.0, vol=5000):
    return {"code": code, "ticker": code + (".TW" if mk == "TSE" else ".TWO"), "name": "測" + code, "market": mk, "close": close,
            "open": close, "high": close, "low": close, "volume_lots": vol, "trade_value": 1.0, "change": 0.0, "change_pct": 0.0,
            "sector": "", "is_etf": False, "size_cat": "", "scan_priority": 9, "quote_date": "2026-12-24"}


@pytest.fixture
def raw(monkeypatch):
    monkeypatch.setattr(su, "_refresh_blacklist_if_stale", lambda sync=False: None)
    monkeypatch.setattr(su, "_fetch_twse_list", lambda: [_row("1111"), _row("2222"), _row("3333")])
    monkeypatch.setattr(su, "_fetch_tpex_list", lambda: [_row("4444", "OTC"), _row("5555", "OTC")])
    monkeypatch.setattr(su, "_fetch_sector_info", lambda: {})
    for n in ("_read_raw_from_disk", "_load_raw_from_db"):
        monkeypatch.setattr(su, n, lambda: None)
    for n in ("_write_raw_to_disk", "_save_raw_to_db"):
        monkeypatch.setattr(su, n, lambda p: None)
    monkeypatch.setattr(su, "_persist_official_volumes", lambda r: None)
    monkeypatch.setattr(su, "_raw_mem_cache", None)
    monkeypatch.setattr(su, "_raw_mem_cache_at", 0.0)

    def go(black, other=()):
        monkeypatch.setattr(su, "BLACKLIST_CODES", set(black))
        monkeypatch.setattr(su, "_BLK_OTHER_ONLY", set(other))
        monkeypatch.setattr(su, "_WATCH_COMPLETE", bool(black))
        p = su._download_raw_universe()
        monkeypatch.setattr(su, "_get_raw_universe", lambda force_refresh=False: p)
        return p
    return go


def test_restricted_stocks_stay_in_full_list_but_not_in_scan_pool(raw, monkeypatch):
    raw({"2222", "4444", "5555"}, other={"5555"})
    full = {s["code"]: s for s in su.build_full_universe()}
    assert set(full) == {"1111", "2222", "3333", "4444", "5555"}
    assert full["2222"]["is_disposal_or_attention"] is True and full["4444"]["is_disposal_or_attention"] is True
    assert full["5555"]["is_disposal_or_attention"] is False       # 只列變更交易，不是處置／注意股
    assert all("blk_at_fetch" not in s for s in full.values())
    assert {s["code"] for s in su.build_universe()} == {"1111", "3333"}
    assert {c for c, s in full.items() if s["in_scan_universe"]} == {"1111", "3333"}      # 個股頁的「掃描池」跟著實際情況
    # 名單當天解除：這份清單用到底仍不進掃描池（與修正前相同），下一次下載才恢復
    monkeypatch.setattr(su, "BLACKLIST_CODES", {"9999"})
    assert {s["code"] for s in su.build_universe()} == {"1111", "3333"}


def test_scan_pool_same_as_before_when_same_day_cache_exists(raw, monkeypatch):
    """原本：下載時在名單內的不收，但同日已存那份有它 → 補回；解除後會在掃描池。現在要一模一樣，且名單內的仍查得到。"""
    p = raw(set())
    monkeypatch.setattr(su, "_raw_mem_cache", p)
    q = raw({"2222"})
    assert {s["code"] for s in su.build_universe()} == {"1111", "3333", "4444", "5555"}
    monkeypatch.setattr(su, "BLACKLIST_CODES", {"9999"})
    assert "2222" in {s["code"] for s in su.build_universe()}
    # 一開始就在名單內：兩個市場都抓失敗、沿用上一份時仍留在全站清單，也仍不進掃描池
    monkeypatch.setattr(su, "_raw_mem_cache", None)
    monkeypatch.setattr(su, "_raw_mem_cache", raw({"2222"}))
    monkeypatch.setattr(su, "_fetch_twse_list", lambda: [])
    monkeypatch.setattr(su, "_alert_market_fetch_fail", lambda *a: None)
    raw(set())
    assert "2222" in {s["code"] for s in su.build_full_universe()} and "2222" not in {s["code"] for s in su.build_universe()}
    monkeypatch.setattr(su, "_fetch_tpex_list", lambda: [])
    raw(set())
    assert "2222" in {s["code"] for s in su.build_full_universe()}


def test_unknown_list_is_not_reported_as_clear(raw, monkeypatch):
    raw(set())
    monkeypatch.setattr(su, "BLACKLIST_CODES", {"9999"})           # 只讀到變更交易、處置與注意名單都讀不到：仍是「不知道」
    assert all(s["is_disposal_or_attention"] is None for s in su.build_full_universe())
    monkeypatch.setattr(su, "listing_master", lambda: {"2222.TW": {"code": "2222"}})
    assert su.listed_not_in_today("2222.TW")["is_disposal_or_attention"] is None
    monkeypatch.setattr(su, "BLACKLIST_CODES", {"2222"})
    assert su.listed_not_in_today("2222.TW")["is_disposal_or_attention"] is True


def test_altered_only_codes_are_separated(monkeypatch):
    import market_extras as mx
    import twse_http

    class R:
        status_code = 200

        def __init__(self, c): self.c = c

        def json(self): return {"stat": "OK", "fields": ["證券代號"], "data": [[self.c]]}
    monkeypatch.setattr(twse_http, "get", lambda url, **k: R("1001" if url == su.TWSE_PUNISH_URL else "1002"))
    monkeypatch.setattr(su, "_blk_save", lambda *a: None)
    monkeypatch.setattr(mx, "hard_exclude_codes", lambda: {"1001", "2001"})
    monkeypatch.setattr(mx, "otc_watch_codes", lambda: {"3001"})
    monkeypatch.setattr(mx, "get_flags", lambda force=False: {"errors": []})
    monkeypatch.setattr(su, "_keep_notice", lambda got, *a: got)      # 注意股沿用上一份另有測試（test_scan_watch_1230.py）
    monkeypatch.setattr(su, "_BLK_OTHER_ONLY", set())
    codes = su._fetch_disposal_and_attention_codes()
    assert codes == {"1001", "1002", "2001", "3001"}               # 掃描排除範圍不變
    monkeypatch.setattr(su, "BLACKLIST_CODES", codes)
    assert su.watch_codes() == {"1001", "1002", "3001"} and su._WATCH_COMPLETE is True
    # 下一次全部讀不到：沿用舊名單，分類也要沿用（不能把變更交易說成處置股）
    monkeypatch.setattr(twse_http, "get", lambda url, **k: (_ for _ in ()).throw(OSError()))
    monkeypatch.setattr(su, "_blk_load", lambda *a, **k: set())
    monkeypatch.setattr(su, "_fetch_watch_codes_openapi", lambda *a, **k: None)
    monkeypatch.setattr(mx, "otc_watch_codes", lambda: set())
    monkeypatch.setattr(mx, "hard_exclude_codes", lambda: set())
    monkeypatch.setattr(mx, "get_flags", lambda force=False: {"errors": ["上櫃處置注意: x"]})
    su._blacklist_do_refresh()
    assert su.watch_codes() == {"1001", "1002", "3001"} and su._watch_flag("2001") is False
    # 只剩暫停交易讀得到：其他代號要說不知道
    monkeypatch.setattr(mx, "hard_exclude_codes", lambda: {"2001"})
    su._blacklist_do_refresh()
    assert su._watch_flag("2330") is None


# ───────── 財報與融資 ─────────
def _off(monkeypatch, **c):
    import official_pack as op
    monkeypatch.setattr(op, "_cache", {k: {"at": 9e12, "data": v} for k, v in c.items()})
    return op


def _fin(kind, **k):
    return dict({"公司代號": "1", "年度": "115", "季別": "3", "_kind": kind, "_market": "L", "本期淨利（淨損）": "10",
                 "基本每股盈餘（元）": "1"}, **k)


def test_conglomerate_and_broker_columns(monkeypatch):
    op = _off(monkeypatch, income={"1409": _fin("mim", 收入="100", 支出="90"), "6005": _fin("bd", 收益="200", 營業利益="50")})
    a, b = op.income("1409"), op.income("6005")
    assert (a["ytd"]["revenue"], a["ytd"]["nm"], a["revenue_label"], a["kind"]) == (100000, 10.0, "收入", "mim")
    assert (b["ytd"]["op"], b["ytd"]["om"], b["revenue_label"]) == (50000, 25.0, "收益")


def test_margin_row_without_short_balance_is_kept(monkeypatch):
    import official_pack as op
    monkeypatch.setattr(op, "_MARGIN_CACHE", {})
    monkeypatch.setattr(op, "_get_list", lambda *a, **k: [{"股票代號": "0053", "融資今日餘額": "590", "融資前日餘額": "580", "融資限額": "1000",
                                                           "融券今日餘額": "", "融券前日餘額": ""}])
    m = op.margin("0053", "TSE")
    la = m["latest"]
    assert (la["margin"], la["margin_chg"], la["short"], la["short_chg"], la["ratio"], m["margin_use_pct"]) == (590, 10, None, None, None, 59.0)


def test_member_pack_absent_is_not_failure(monkeypatch):
    import finmind_data as fd
    op = _off(monkeypatch, income={"6488": _fin("ci", _market="O", 營業收入="5")}, dividend={"2330": [{}]})
    monkeypatch.setattr(op, "_MARGIN_CACHE", {"TSE": {"at": 9e12, "data": {"2330": 1}}, "OTC": {"at": 9e12, "data": {"6488": 1}}})
    monkeypatch.setattr(op, "fill", lambda code, out, market=None: [out.__setitem__(k, {"ok": True}) for k in ("chips", "foreign_hold", "valuation", "revenue", "income", "balance", "margin")
                                                                     if code == "6488"] and [])
    monkeypatch.setattr(fd, "insights", lambda p: [])
    p = fd.public_pack("6488")
    assert p["failed"] == [] and p["retry_after"] is None and "櫃買中心" in p["dividend"]["none"]
    q = fd.public_pack("2881A")
    assert not {"income", "balance", "revenue", "valuation", "dividend", "margin"} & set(q["failed"])
    # 股利表這次重抓失敗、只剩舊表：舊表沒有不代表現在沒有
    op._cache["dividend"]["retry_at"] = 9e12
    assert "dividend" in fd.public_pack("6488")["failed"]
    # 融資表過期、這次沒抓到新的：同上
    op._MARGIN_CACHE["TSE"]["at"] = 0
    assert "margin" in fd.public_pack("2881A")["failed"]
    # 股利表根本沒讀到：是失敗，要再試
    op._cache.pop("dividend")
    assert "dividend" in fd.public_pack("6488")["failed"] and fd.public_pack("6488")["retry_after"] == 60


def test_financial_wording_from_official_kind():
    import finmind_data as fd
    base = {"revenue": {"ok": True, "latest": {"ym": "2026-11", "yoy": -71.1}}}
    assert fd.insights(base)[0]["level"] == "warn"
    f = fd.insights(dict(base, income={"ok": False, "kind": "fh"}))[0]
    assert f["level"] == "info" and "波動大" in f["text"]


def test_dividend_text_with_missing_stock_dividend():
    import finmind_data as fd
    t = fd.insights({"dividend": {"ok": True, "summary": {"latest_year": "114", "latest_cash": 0, "latest_stock": None, "consecutive_cash": 0}}})
    assert t[-1]["text"] == "最近配發年度未配發現金股利。"


def test_insurer_single_quarter_ratio_display_only(monkeypatch):
    import fundamentals as f
    from state_store import store
    info = {"period": "115Q3", "industry_type": "ins", "source": "twse_openapi_ins", "revenue": 300.0, "gross_profit": -500.0,
            "operating_income": 900.0, "net_income": 5.0, "gross_margin_pct": None, "operating_margin_pct": None}
    monkeypatch.setattr(f, "fetch_profitability_quality_map", lambda: {"2851": dict(info)})
    store.save_quarterly_margin("2851", "115Q2", None, None, 200.0, -300.0, 600.0)
    show = f.get_profitability_quality("2851", include_otc=True)
    assert show.get("gross_margin_pct_single_q") is None and show.get("operating_margin_pct_single_q") is None
    assert f.get_profitability_quality("2851", strategy=True).get("operating_margin_pct_single_q") is None   # 評分也不用（站主 12/27 核准）


# ───────── K 棒與法人 ─────────
def test_nan_bars_are_skipped():
    import pandas as pd
    import data_fetcher as df
    h = pd.DataFrame({"Open": [1, 1, 1], "High": [2, 2, math.nan], "Low": [1, 1, math.nan], "Close": [1.5, math.nan, math.nan],
                      "Volume": [1000, 1000, math.nan]}, index=pd.to_datetime(["2026-12-22", "2026-12-23", "2026-12-24"]))
    assert [r["date"] for r in df._yf_rows_to_bars(h)] == ["2026-12-22"]


def test_partial_inst_day_is_refetched(monkeypatch):
    import data_fetcher as df

    class S:
        def __init__(self): self.m, self.days = {}, {}
        def upsert_inst_daily(self, iso, r): self.days[iso] = len(r); return len(r)
        def set_meta(self, k, v): self.m[k] = v; return True
        def get_meta(self, k, d=None): return self.m.get(k, d)
        def get_inst_dates(self, limit=60): return list(self.days)
        def get_inst_day(self, iso): return {str(i): {} for i in range(self.days.get(iso, 0))}
    s, size = S(), {"n": 200}
    calls = []

    def day(d):
        calls.append(d)
        return {str(i): {} for i in range(size["n"])}, "ok", "twse_t86"
    monkeypatch.setattr(df, "_inst_day", day)
    monkeypatch.setattr(df.time, "sleep", lambda x: None)
    monkeypatch.setattr(df, "_is_tw_market_holiday", lambda d: False)
    df.backfill_inst_daily(s, want_days=2)
    assert len(calls) == 2 and len(s.m["inst_partial"]) == 2
    size["n"] = 1300
    df.backfill_inst_daily(s, want_days=2)
    assert len(calls) == 4 and s.m["inst_partial"] == {}           # 補齊後移除，不再重抓
    df.backfill_inst_daily(s, want_days=2)
    assert len(calls) == 4
    # 一直只有一部分：最多抓 6 次就停，不會每天無限重抓；結果要說出來
    s.days.clear(); calls.clear(); size["n"] = 800
    for _ in range(9):
        r = df.backfill_inst_daily(s, want_days=2)
    assert len(calls) == 12 and r["partial"] == 2


def test_foreign_currency_etf_value_not_ranked():
    import etf_info as e
    import inspect
    src = inspect.getsource(e)
    assert '"value": None if fx else s.get("trade_value")' in src
