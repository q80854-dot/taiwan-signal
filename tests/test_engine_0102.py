"""2027-01-02（總帳 271）：抓取與資料處理引擎——只回一部分、欄位換位置、日期不明、讀取失敗都不當成完整的正確資料；來源正常時結果不變。"""
import json
from collections import Counter

import pytest

import accuracy_fix
import cross_check
import data_fetcher as df
import fallback_recon
import fundamentals as fu
import gap_repair
import market_extras
import material_news as mn
import official_bars
import stock_universe as su
import taifex
from crawler import quality, review
from engine import accuracy, parse
from state_store import store


@pytest.fixture
def fresh(monkeypatch):
    monkeypatch.setattr(fu, "_cache", {})
    monkeypatch.setattr(fu, "_otc_margin_good", {})
    monkeypatch.setattr(fu, "_RETRY_SLEEP", 0)
    return monkeypatch


def _m(n, src="twse_web"):
    return {str(1000 + i): {"margin_balance": 1.0, "short_utilization_pct": None, "source": src} for i in range(n)}


# ── 融資融券：只回一部分 ──
def test_listed_margin_partial_file_is_asked_again(fresh):
    got = [_m(1000), _m(400), _m(1000)]
    n = []
    fresh.setattr(fu, "_fetch_twse_margin_short_web", lambda: n.append(1) or got[len(n) - 1])
    fresh.setattr(fu, "_fetch_twse_margin_short", lambda: pytest.fail("不該問 OpenAPI"))
    assert len(fu._margin_tse()) == 1000 and len(n) == 1          # 正常：只問一次
    assert len(fu._margin_tse()) == 1000 and len(n) == 3          # 只回 400：再問一次就完整


def test_listed_margin_still_partial_is_not_given_to_the_scan(fresh):
    from scanner import TWScanEngine as Scanner
    fu._file_short("margin_tse_web", 1000)
    fu._file_short("margin_tse_api", 1000)
    fresh.setattr(fu, "_fetch_twse_margin_short_web", lambda: _m(400))
    fresh.setattr(fu, "_fetch_twse_margin_short", lambda: _m(500, "twse_openapi"))
    fresh.setattr(fu, "_fetch_tpex_margin_short", lambda tries=1: {"6488": {"margin_balance": 1.0, "source": "tpex_openapi"}})
    scan = fu.fetch_margin_short_map()
    assert set(scan) == {"6488"}
    assert Scanner._short_availability({"code": "1900", "ticker": "1900.TW"}, scan) == "unknown"      # 原本會判成不可融券
    assert len(fu.fetch_margin_short_map_display()) == 501                                              # 畫面照樣顯示有的


def test_listed_margin_falls_back_to_a_complete_openapi(fresh):
    fu._file_short("margin_tse_web", 1000)
    fresh.setattr(fu, "_fetch_twse_margin_short_web", lambda: _m(400))
    fresh.setattr(fu, "_fetch_twse_margin_short", lambda: _m(990, "twse_openapi"))
    assert len(fu._margin_tse()) == 990


def test_full_size_record_expires_and_ignores_tiny_files(fresh):
    assert not fu._file_short("x", 10) and store.get_meta(fu._FULL_KEY + "x") is None
    assert not fu._file_short("x", 1000) and fu._file_short("x", 899) and not fu._file_short("x", 900)
    store.set_meta(fu._FULL_KEY + "x", {"n": 1000, "day": "2026-01-02"})
    assert not fu._file_short("x", 500)                            # 完整那次太久以前：不再比，接受新的檔數
    assert not fu._file_short("x", 1000)
    fresh.setattr(store, "read_meta", lambda k: ("error", None))
    assert fu._file_short("x", 500) and not fu._file_short("y", 500)      # 資料庫讀不到：用記憶體那份；完全沒有就不判斷


class _R:
    status_code = 200

    def __init__(self, j):
        self._j = j

    def json(self):
        return self._j


def _otc(n):
    return [{"Date": "1151231", "SecuritiesCompanyCode": str(5000 + i), "MarginPurchaseBalance": "1"} for i in range(n)]


def test_otc_margin_partial_is_asked_again_then_dropped(fresh):
    day = fu._taipei_now().strftime("%Y-%m-%d")
    fresh.setattr(fu, "_otc_margin_good", {"date": day, "at": 0, "data": _m(800)})
    shares, box = [], [_otc(300), _otc(800)]
    fresh.setattr(fu.source_client, "get", lambda url, **k: shares.append(k["share"]) or _R(box.pop(0)))
    assert len(fu._fetch_tpex_margin_short(3)) == 800 and shares == [60, 0]      # 第二次真的重問，不拿共用的那一份
    box[:] = [_otc(300)] * 3
    assert fu._fetch_tpex_margin_short(3) == {} and len(fu._margin_part.OTC) == 300
    box[:] = [_otc(800)]
    assert len(fu._fetch_tpex_margin_short(3)) == 800 and fu._margin_part.OTC == {}


# ── 財報比率 ──
def _pq(n, q="115Q3"):
    return {str(1000 + i): {"period": q, "gross_margin_pct": 1.0} for i in range(n)}


def test_income_partial_same_quarter_is_filled_and_not_saved(fresh):
    def _fetch_twse_income_statement_ci():
        return _pq(box.pop(0), *q)
    box, q, saved = [900, 400, 400, 400, 400], [], []
    fresh.setattr(fu, "_pq_keep", lambda key, d: saved.append({k: len(v) for k, v in d.items()}))
    call = lambda: fu._pq_parts_fetch("k", (_fetch_twse_income_statement_ci,), lambda f: f())
    name = "_fetch_twse_income_statement_ci"
    assert call() == ({name: _pq(900)}, [])
    assert call() == ({name: _pq(900)}, [name])                   # 缺的沿用同一季，2 分鐘後再問
    assert call()[1] == [name] and call()[1] == [name] and call() == ({name: _pq(900)}, [])      # 連續 3 次後照平常間隔再問
    assert saved == [{name: 900}, {}, {}, {}, {}]                 # 補過的始終不存檔
    box, q = [50], ["115Q4"]                                      # 換季：新一季家數本來就少，照官方的
    assert call() == ({name: _pq(50, "115Q4")}, [])


def test_listed_income_gets_one_more_try_after_a_blip(fresh):
    import requests
    n = []

    def get(url, **k):
        n.append(1)
        if len(n) == 1:
            raise requests.ReadTimeout("x")
        return _R([{"公司代號": "2330"}])
    fresh.setattr(fu.source_client, "get", get)
    assert fu._income_rows("https://openapi.twse.com.tw/v1/opendata/t187ap06_L_ci") == [{"公司代號": "2330"}] and len(n) == 2


def test_material_news_without_company_codes_is_a_failure(fresh):
    fresh.setattr(fu.source_client, "get", lambda url, **k: _R([{"公司代碼": "2330", "主旨 ": "公告掏空"}]))
    assert fu._fetch_material_news_official() == ({}, False, 0)


# ── 三大法人 ──
HEAD = ["證券代號", "證券名稱", "外陸資買進股數(不含外資自營商)", "外陸資賣出股數(不含外資自營商)", "外陸資買賣超股數(不含外資自營商)",
        "外資自營商買進股數", "外資自營商賣出股數", "外資自營商買賣超股數", "投信買進股數", "投信賣出股數", "投信買賣超股數", "自營商買賣超股數",
        "自營商買進股數(自行買賣)", "自營商賣出股數(自行買賣)", "自營商買賣超股數(自行買賣)", "自營商買進股數(避險)", "自營商賣出股數(避險)",
        "自營商買賣超股數(避險)", "三大法人買賣超股數"]


def _t86(head=HEAD, **cell):
    row = ["2330", "測試股A"] + ["1,000"] * 17
    for k, v in cell.items():
        row[int(k[1:])] = v
    return {"stat": "OK", "date": "20261231", "fields": head, "data": [list(row) for _ in range(3)]}


def test_t86_columns_are_checked_by_name():
    assert df._t86_layout_error(_t86()) == ""
    assert df._t86_layout_error({k: v for k, v in _t86().items() if k != "fields"}) == ""        # 沒有欄名時照原本的做法
    assert "第 5 欄" in df._t86_layout_error(_t86(HEAD[:3] + HEAD[4:5] + HEAD[3:4] + HEAD[5:]))
    assert "大多是空白" in df._t86_layout_error(_t86(c10="-"))


def test_t86_with_moved_columns_is_rejected(monkeypatch):
    monkeypatch.setattr(df, "_INST_RETRY_PAUSE", 0)
    monkeypatch.setattr(df.twse_http, "get_both", lambda *a, **k: _R(_t86(HEAD[:3] + HEAD[4:5] + HEAD[3:4] + HEAD[5:])))
    assert df._inst_try("20261231") == ({}, "error")
    monkeypatch.setattr(df.twse_http, "get_both", lambda *a, **k: _R(_t86()))
    res, st = df._inst_try("20261231")
    assert st == "ok" and res["2330"]["foreign_net"] == 1


def test_inst_backup_counts_every_differing_stock_once():
    base = {"date": "2026-12-31", "ok": True, "n_common": 100, "foreign_match": 99, "trust_match": 99, "total_match": 100}
    assert cross_check._inst_backup({**base, "n_bad": 2})["n_bad"] == 2
    assert cross_check._inst_backup(base)["n_bad"] == 1                        # 舊紀錄
    assert cross_check._inst_backup({**base, "n_common": 0})["skip"]


def test_cross_check_does_not_renotify_when_history_is_unreadable(monkeypatch):
    monkeypatch.setattr(cross_check, "CHECKS", ())
    monkeypatch.setattr(store, "read_meta", lambda k: ("error", None))
    monkeypatch.setattr(store, "set_meta", lambda *a: pytest.fail("不可覆蓋"))
    with pytest.raises(RuntimeError):
        cross_check.daily()


# ── 掛牌總表、借券、重大訊息、選擇權 ──
def _list(n, close=10.0):
    return {f"{1000 + i}.TW": {"market": "TSE", "close": close, "master_source": "twse_openapi_stock_day_all"} for i in range(n)}


def test_listing_partial_market_counts_as_missing(monkeypatch):
    monkeypatch.setitem(su._master, "map", _list(1000))
    monkeypatch.setitem(su._master, "short", {})
    assert su._master_whole(_list(950), {"TSE", "OTC"}) == {"TSE", "OTC"}
    for _ in range(6):
        assert su._master_whole(_list(400), {"TSE", "OTC"}) == {"OTC"}
    assert su._master_whole(_list(400), {"TSE", "OTC"}) == {"TSE", "OTC"}      # 連續 6 次都這樣：接受


def test_short_balance_without_a_date_is_not_stored():
    row = ["2330", "測試股A"] + ["1,000"] * 12
    j = {"stat": "OK", "date": "20261231", "data": [[str(1000 + i)] + row[1:] for i in range(600)]}
    assert len(market_extras._short_rows(j, "2026-12-31", {})) == 600
    assert market_extras._short_rows({**j, "date": ""}, "2026-12-31", {}) == {}


def test_news_partly_unreadable_is_completed_from_the_backup(monkeypatch):
    import backup_sources
    a = {"code": "1101", "date": "2026-12-31", "time": "10:00:00", "subject": "甲"}
    b = {**a, "code": "1102"}

    def official(market):
        return [a], mn.PART
    monkeypatch.setattr(mn, "_fetch_official", official)
    monkeypatch.setattr(mn, "parse_row", lambda d, m: dict(d))
    monkeypatch.setattr(backup_sources, "listed_news", lambda: [a, b])
    c = {**a, "subject": "同一秒的另一則"}
    monkeypatch.setattr(backup_sources, "listed_news", lambda: [{**a, "subject": " 甲 "}, b, c])
    assert mn.fetch_feed("上市") == ([a, {**b, "backup": True}, {**c, "backup": True}], True)
    monkeypatch.setattr(backup_sources, "listed_news", lambda: [])
    assert mn.fetch_feed("上市") == ([a], False)                    # 備援也沒有：有的照存，不算更新成功
    monkeypatch.setattr(mn, "_fetch_official", lambda m: ([a], True))
    monkeypatch.setattr(backup_sources, "listed_news", lambda: pytest.fail("正常時不問備援"))
    assert mn.fetch_feed("上市") == ([a], True)


def test_same_day_options_never_lose_a_side():
    full = {"options": {"外資": {"call_net_oi": 1, "put_net_oi": 2}, "投信": {"call_net_oi": 3, "put_net_oi": 4}}, "options_date": "2026-12-31"}
    half = {"options": {"外資": {"call_net_oi": 9}}, "options_date": "2026-12-31"}
    assert taifex.merge_keep_last(dict(half), full)["options"] == full["options"]
    assert taifex.merge_keep_last({**half, "options_date": "2027-01-04"}, full)["options"] == half["options"]      # 新的一天照用
    new = {**full, "options": {**full["options"], "投信": {"call_net_oi": 5, "put_net_oi": 4}}}
    assert taifex.merge_keep_last(dict(new), full)["options"] == new["options"]                                    # 同一天的更正照用


# ── 分析與處理 ──
def test_margin_fix_merges_inside_one_transaction():
    gap_repair._ensure()
    gap_repair._put("margin_stk_tse", "2026-12-31", {"1101": [1, 2], "1102": [3, 4]}, "t")
    accuracy_fix._put_margin("TSE")("2026-12-31", {"1101": (9, 2)})
    assert gap_repair.one_day("margin_stk_tse", "2026-12-31") == {"1101": [9, 2], "1102": [3, 4]}
    assert accuracy._margin("margin_stk_tse", "2026-12-31") == {"1101": (9, 2), "1102": (3, 4)}
    gap_repair.merge("margin_stk_tse", "2026-12-30", {"1101": [5, 6]}, "t")
    assert gap_repair.one_day("margin_stk_tse", "2026-12-30") == {"1101": [5, 6]} and gap_repair.one_day("x", "2026-12-30") == {}


def test_accuracy_says_when_the_database_cannot_be_read(monkeypatch):
    monkeypatch.setattr(store, "read_meta", lambda k: ("error", None))
    out = accuracy._others("2026-12-31")
    assert set(out) == {"price", "volume", "revenue"} and all(v["skip"] == "資料庫這次讀不到" for v in out.values())


def test_accuracy_compare_counts_and_samples():
    mine = {str(1000 + i): (1, 2) for i in range(30)}
    r = accuracy.compare(mine, {c: (1, 3) for c in mine}, ("今", "前"), 0)
    assert (r["rows"], r["n"], r["bad"], len(r["samples"])) == (30, 60, 30, accuracy.SAMPLES) and r["samples"][0] == "1000 前：存檔 2，官方 3"


def test_backup_review_divides_by_what_was_really_compared(monkeypatch):
    res = fallback_recon.compare({"a": 1, "b": 2, "c": 3, "d": 4}, {"a": 1, "b": 99})
    row = {"status": "fail", "item": "margin", "date": "2026-12-31", "values": {"a": 1, "b": 2, "c": 3, "d": 4}, "diffs": res["diffs"], "n": res["n"]}
    monkeypatch.setattr(store, "get_meta", lambda k, d=None: [row] if k == fallback_recon.KEY else None)
    assert review.collect()["finmind_margin"] == {"2026-12-31": [2, 1]}


def test_dates_that_do_not_exist_are_rejected():
    assert parse.to_date("1151231") == "2026-12-31" and parse.to_date("20280229") == "2028-02-29"
    assert parse.to_date("20260230") is None and parse.to_date("20261301") is None and parse.to_date("") is None


def test_speed_change_uses_unrounded_medians(monkeypatch):
    days = [{"d": f"2026-12-{i:02d}", "kind": "trade"} for i in (28, 29)]
    vals = {"2026-12-28": [100.5], "2026-12-29": [101.5]}
    monkeypatch.setattr(quality, "_ms", lambda cells: [x for c in cells for x in vals[c["d"]]])
    monkeypatch.setattr(quality, "_counts", lambda cells: {"n": 0, "ok": 0, "empty": 0, "ck": Counter(), "x": Counter(), "reasons": Counter()})
    monkeypatch.setattr(quality, "_reason_rows", lambda *a: [])
    assert quality.item({d["d"]: {"d": d["d"]} for d in days}, days)["speed_change_pct"] == 1.0


def test_one_day_rule_is_unchanged():
    assert official_bars._one_day(["a"] * 99 + ["b"]) == "a"
    for bad in (["a"] * 98 + ["b"] * 2, [], [None]):
        with pytest.raises(official_bars.FormatChanged):
            official_bars._one_day(bad)
