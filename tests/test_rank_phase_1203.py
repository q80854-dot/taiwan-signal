"""2026-12-03（Codex #285 第 3 輪）：排行榜同一天也要同一個行情階段（盤中快照／收盤）才合併；
類股表現改用排行榜同一份對齊資料。只改顯示，不動掃描與評分。"""
from _appsrc import app_source  # app.py＋scheduled_jobs.py（2026-12-05 拆分後兩檔合讀）
import os
import subprocess
import json

import pytest


@pytest.fixture(autouse=True)
def _no_pre_close(monkeypatch):
    """測試資料用固定日期；「今天 13:33 前」規則另外測，這裡關掉避免受實際時鐘影響。"""
    import stock_universe as su
    monkeypatch.setattr(su, "_today_if_pre_close", lambda: None)


def _dash():
    p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "templates", "dashboard.html")
    return open(p, encoding="utf-8").read()


def _row(code, mk, d, chg, close=10.0, vol=1000, live=False, final=False, t=None, sector="電子"):
    r = {"code": code, "name": code, "market": mk, "quote_date": d, "change_pct": chg, "close": close,
         "volume_lots": vol, "is_etf": False, "sector": sector}
    if live:
        r.update(live=True, live_final=final, live_time=t or "10:31:05")
    return r


_N = 0


def _get(monkeypatch, rows):
    import app as app_module
    import stock_universe as su
    monkeypatch.setattr(su, "build_live_universe", lambda *a, **k: rows)
    monkeypatch.setenv("REQUIRE_LOGIN", "0")
    global _N
    _N += 1                                                   # 同網址有短暫回應快取：每次用不同查詢參數
    return app_module.app.test_client().get(f"/api/market/rankings?t={_N}").get_json()


def test_quote_phase():
    import stock_universe as su
    assert su.quote_phase({"live": True, "live_final": False}) == "intraday"
    assert su.quote_phase({"live": True, "live_final": True}) == "close"
    assert su.quote_phase({}) == "close"
    k = su.dominant_quote_key([{"quote_date": "2026-12-03", "live": True}, {"quote_date": "2026-12-03"}])
    assert k == ("2026-12-03", "close")                     # 同數時收盤優先
    assert su.dominant_quote_key([]) is None


def test_same_day_intraday_and_close_not_merged(monkeypatch):
    rows = [_row(f"11{i:02d}", "TSE", "2026-12-03", 1.0 + i, live=True) for i in range(6)]
    rows += [_row(f"55{i:02d}", "OTC", "2026-12-03", -1.0 - i) for i in range(6)]
    j = _get(monkeypatch, rows)
    assert j["dates"] == {"TSE": "2026-12-03", "OTC": "2026-12-03"}
    assert j["phases"] == {"TSE": "intraday", "OTC": "close"}
    assert j["dates_mismatch"] is True and j["date"] is None
    assert j["heat"] == [] and j["sectors"] == []            # 跨市場合計不混算
    assert j["markets"]["TSE"]["phase"] == "intraday" and j["markets"]["TSE"]["live_time"] == "10:31:05"
    assert j["markets"]["OTC"]["live_time"] is None


def test_within_market_minority_phase_excluded(monkeypatch):
    rows = [_row(f"11{i:02d}", "TSE", "2026-12-03", 1.0, live=True) for i in range(5)]
    rows += [_row("2330", "TSE", "2026-12-03", 9.0)]          # 同日但不同階段的少數列
    j = _get(monkeypatch, rows)
    codes = [r["code"] for r in j["markets"]["TSE"]["gain"]]
    assert "2330" not in codes and len(codes) == 5


def test_close_snapshot_merges_with_official_close(monkeypatch):
    rows = [_row(f"11{i:02d}", "TSE", "2026-12-03", 1.0, close=20, live=True, final=True, t="13:30:00") for i in range(6)]
    rows += [_row(f"55{i:02d}", "OTC", "2026-12-03", -1.0) for i in range(6)]
    j = _get(monkeypatch, rows)
    assert j["dates_mismatch"] is False and j["phase"] == "close" and j["date"] == "2026-12-03"
    sec = {s["sector"]: s for s in j["sectors"]}
    assert sec["電子"]["n"] == 12 and sec["電子"]["up"] == 6 and sec["電子"]["down"] == 6
    assert sec["電子"]["share"] == 100.0
    assert j["heat"] and j["heat"][0]["share"] == sec["電子"]["share"]   # 熱度與類股表現同源


def test_frontend_uses_aligned_sectors_and_phase_label():
    s = _dash()
    # 2026-12-03：類股表改經 x6Sec(rk)（同一份排行榜對齊資料；日期不同時改用單一市場並標明）
    assert "const _xs=x6Sec(rk)" in s and "_xs.sectors.slice()" in s and "(sec&&sec.sectors)" not in s
    assert "(M.TSE||{}).phase==='close'" in s                 # 只有確認收盤階段才算官方成交占比（缺 phase 也不算）
    a = s.index("function x6RkLbl(rk,m)")
    b = s.index("`:'';}", a) + len("`:'';}")
    js = "const x6Md=d=>d?String(d).replace(/^(\\d{4})(\\d\\d)(\\d\\d)$/,'$1-$2-$3').slice(5).replace('-','/'):'';\n" + s[a:b] + """
const same={date:'2026-12-03',dates_mismatch:false,markets:{TSE:{date:'2026-12-03',phase:'close'},OTC:{date:'2026-12-03',phase:'close'}}};
const mix={date:null,dates_mismatch:true,markets:{TSE:{date:'2026-12-03',phase:'intraday',live_time:'10:31:05'},OTC:{date:'2026-12-03',phase:'close'}}};
console.log(JSON.stringify([x6RkLbl(same,'ALL'),x6RkLbl(mix,'ALL'),x6RkLbl(mix,'TSE'),x6RkLbl(null,'ALL')]));"""
    out = json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=60).stdout)
    assert out == ["12/03", "上市 12/03 盤中 10:31・上櫃 12/03 收盤", "12/03 盤中 10:31", ""]


def test_sector_share_unknown_volume_not_zero(monkeypatch):
    rows = [_row(f"11{i:02d}", "TSE", "2026-12-03", 1.0, vol=None) for i in range(6)]
    rows += [_row(f"55{i:02d}", "OTC", "2026-12-03", -1.0, vol=None, sector="航運") for i in range(6)]
    j = _get(monkeypatch, rows)
    assert all(s["share"] is None for s in j["sectors"]) and j["share_vol_unknown"] == 12
    rows[0]["volume_lots"] = 1000                              # 只有一檔有量：只有它的類股有比重，其他類股留空
    j = _get(monkeypatch, rows)
    sec = {s["sector"]: s["share"] for s in j["sectors"]}
    assert sec["電子"] == 100.0 and sec["航運"] is None and j["share_vol_unknown"] == 11


def test_breadth_same_day_different_phase_not_summed(monkeypatch):
    import stock_universe as su
    rows = [_row(f"11{i:02d}", "TSE", "2026-12-03", 1.0, live=True) for i in range(4)]
    rows += [_row(f"55{i:02d}", "OTC", "2026-12-03", -1.0) for i in range(3)]
    monkeypatch.setattr(su, "build_live_universe", lambda *a, **k: rows)
    b = su.get_market_breadth()
    assert b["dates_mismatch"] is True and b["advancers"] is None
    assert b["tse"]["phase"] == "intraday" and b["otc"]["phase"] == "close"
    assert su.get_sector_performance() == []                   # 舊版產業表也不跨階段合算


def test_mis_fallback_base_marked_intraday_and_overlaid(monkeypatch):
    """上市 MIS 備援在盤中建的底表要標盤中；收盤後快照要能覆蓋它（Codex 排行榜審查必修 1）。"""
    import datetime as _dt
    import realtime
    import stock_universe as su
    monkeypatch.setattr(su, "_twse_codes_from_valuation", lambda: {"2330": "台積電"})
    monkeypatch.setattr(realtime, "fetch_mis", lambda pairs: {"2330": {"price": 1000.0, "prev_close": 990.0, "volume_lots": 500,
                                                                       "date": "2026-12-03", "open": 995, "high": 1001, "low": 990}})
    monkeypatch.setattr(realtime, "now_tpe", lambda: _dt.datetime(2026, 12, 3, 10, 30))
    rows = su._twse_list_from_mis()
    assert rows[0]["intraday_base"] is True and su.quote_phase(rows[0]) == "intraday"
    monkeypatch.setattr(realtime, "now_tpe", lambda: _dt.datetime(2026, 12, 3, 14, 0))
    assert "intraday_base" not in su._twse_list_from_mis()[0]  # 收盤後抓的 MIS 底表＝收盤
    # 盤中底表＋收盤後快照：快照覆蓋，階段改為收盤
    monkeypatch.setattr(su, "build_full_universe", lambda *a, **k: rows)
    import time as _t
    q = {"2330": [1005.0, 990.0, 800, "13:30:00", "2026-12-03"]}
    monkeypatch.setattr(su, "snap_is_final", lambda *a: False)
    monkeypatch.setattr(su, "_get_live_snapshot", lambda: {"at": rows[0]["base_at"] - 60, "secs": 5, "quotes": q})
    old = su.build_live_universe()                            # 比底表還舊的盤中快照：不倒退覆蓋
    assert old[0]["close"] == 1000.0 and old[0]["intraday_base"] is True
    monkeypatch.setattr(su, "snap_is_final", lambda *a: True)
    monkeypatch.setattr(su, "_get_live_snapshot", lambda: {"at": _t.time() + 60, "secs": 5, "quotes": q})
    live = su.build_live_universe()
    assert live[0]["close"] == 1005.0 and live[0]["volume_lots"] == 800
    assert "intraday_base" not in live[0] and "base_at" not in live[0] and su.quote_phase(live[0]) == "close"


def test_sector_performance_unknown_date_market_not_mixed(monkeypatch):
    import stock_universe as su
    rows = [_row("2330", "TSE", "2026-12-03", 5.0), _row("5536", "OTC", None, -5.0)]
    monkeypatch.setattr(su, "build_live_universe", lambda *a, **k: rows)
    assert su.get_sector_performance() == []                  # 一邊日期不明：不和已知日期混算
    rows[1]["change_pct"] = None                               # 上櫃沒有有效漲跌：只算上市
    assert su.get_sector_performance()[0]["n"] == 1


def test_peers_use_aligned_quote_key():
    import inspect
    import app as A
    src = app_source()
    assert "_pk = dominant_quote_key(same)" in src and '"excluded": len(same) - len(cur)' in src


def test_pre_close_today_rows_are_intraday(monkeypatch):
    """13:33 前標今天的非快照列不可能是收盤（部署前留下、沒有標記的 MIS 備援底表）。"""
    import stock_universe as su
    monkeypatch.setattr(su, "_today_if_pre_close", lambda: "2026-12-03")
    assert su.quote_phase({"quote_date": "2026-12-03"}) == "intraday"
    assert su.quote_phase({"quote_date": "2026-12-02"}) == "close"
    assert su.quote_phase({"quote_date": "2026-12-03", "live": True, "live_final": True}) == "close"


def test_snap_is_final_uses_sample_start():
    import datetime as _dt
    import stock_universe as su
    tz = _dt.timezone(_dt.timedelta(hours=8))
    end = _dt.datetime(2026, 12, 3, 13, 34, tzinfo=tz).timestamp()
    now = _dt.datetime(2026, 12, 3, 14, 0, tzinfo=tz).timestamp()
    assert su.snap_is_final({"at": end, "secs": 0}, now) is True
    assert su.snap_is_final({"at": end, "secs": 120}, now) is False     # 13:32 開始、13:34 完成：仍算盤中


def test_sector_share_includes_rows_without_change(monkeypatch):
    rows = [_row("1101", "TSE", "2026-12-03", 1.0, vol=1000, sector="電子") for _ in range(1)]
    rows += [_row("2603", "OTC", "2026-12-03", 1.0, vol=1000, sector="航運"),
             _row("2609", "OTC", "2026-12-03", None, vol=9000, sector="航運")]   # 缺漲跌幅但成交值已知
    j = _get(monkeypatch, rows)
    sec = {s["sector"]: s["share"] for s in j["sectors"]}
    assert sec["電子"] == 9.1 and sec["航運"] == 90.9 and j["share_vol_unknown"] == 0


def test_sector_performance_keys_from_valid_rows(monkeypatch):
    import stock_universe as su
    rows = [_row("2330", "TSE", "2026-12-03", 5.0), _row("2317", "TSE", "2026-12-02", None), _row("2454", "TSE", "2026-12-02", None)]
    monkeypatch.setattr(su, "build_live_universe", lambda *a, **k: rows)
    r = su.get_sector_performance()
    assert len(r) == 1 and r[0]["n"] == 1 and r[0]["avg_change_pct"] == 5.0


def test_legacy_base_marked_by_fetch_time():
    """部署前留下、沒有 intraday_base 的盤中底表：依抓取時間（台北 13:33 前、行情日期＝抓取當天）補標盤中（Codex 第 4 輪）。"""
    import datetime as _dt
    import stock_universe as su
    tz = _dt.timezone(_dt.timedelta(hours=8))
    am = _dt.datetime(2026, 12, 3, 11, 0, tzinfo=tz).timestamp()
    p = {"fetched_at": am, "stocks": [{"code": "2330", "quote_date": "2026-12-03"},
                                       {"code": "2317", "quote_date": "2026-12-02"}]}
    su._mark_intraday_base(p)
    a, b = p["stocks"]
    assert a["intraday_base"] is True and a["base_at"] == am and su.quote_phase(a) == "intraday"
    assert "intraday_base" not in b and su.quote_phase(b) == "close"
    pm = {"fetched_at": _dt.datetime(2026, 12, 3, 14, 0, tzinfo=tz).timestamp(),
          "stocks": [{"code": "2330", "quote_date": "2026-12-03"}]}
    su._mark_intraday_base(pm)
    assert "intraday_base" not in pm["stocks"][0]                       # 收盤後抓的當日行情維持收盤


def test_legacy_base_overlaid_by_newer_close_snapshot(monkeypatch):
    """補標後的舊底表遇到較新的收盤快照會被覆蓋，階段變成收盤。"""
    import datetime as _dt
    import stock_universe as su
    import realtime
    tz = _dt.timezone(_dt.timedelta(hours=8))
    am = _dt.datetime(2026, 12, 3, 11, 0, tzinfo=tz).timestamp()
    snap_at = _dt.datetime(2026, 12, 3, 13, 40, tzinfo=tz).timestamp()
    p = {"fetched_at": am, "stocks": [{"code": "2330", "market": "TSE", "quote_date": "2026-12-03", "close": 500.0,
                                       "change_pct": 1.0, "volume_lots": 100}]}
    su._mark_intraday_base(p)
    monkeypatch.setattr(su, "build_full_universe", lambda *a, **k: [dict(x) for x in p["stocks"]])
    monkeypatch.setattr(su, "_get_live_snapshot", lambda: {"at": snap_at, "secs": 30,
                        "quotes": {"2330": [510.0, 500.0, 2000, "13:30:00", "2026-12-03"]}})
    monkeypatch.setattr(realtime, "now_tpe", lambda: _dt.datetime(2026, 12, 3, 13, 45, tzinfo=tz))
    import types
    _now = _dt.datetime(2026, 12, 3, 13, 45, tzinfo=tz).timestamp()
    monkeypatch.setattr(su, "time", types.SimpleNamespace(time=lambda: _now))   # 固定時鐘：任何日期單跑都一樣
    r = su.build_live_universe()[0]
    assert r["close"] == 510.0 and r["live"] is True and su.quote_phase(r) == "close"


def test_sector_without_any_change_kept_with_share(monkeypatch):
    """整個類股都缺漲跌幅、但成交值已知：保留該類股與成交比重，平均漲跌留空（Codex 第 4 輪）。"""
    rows = [_row("1101", "TSE", "2026-12-03", 1.0, vol=2000, sector="電子")]
    rows += [_row("2603", "OTC", "2026-12-03", None, vol=8000, sector="航運")]
    j = _get(monkeypatch, rows)
    sec = {s["sector"]: s for s in j["sectors"]}
    assert sec["航運"]["share"] == 80.0 and sec["航運"]["avg_change_pct"] is None and sec["航運"]["n_change"] == 0
    assert sec["電子"]["share"] == 20.0 and sec["電子"]["avg_change_pct"] == 1.0
    assert j["share_vol_unknown"] == 0


def _peers(monkeypatch, rows, code):
    import app as A
    import stock_universe as su
    import fundamentals
    monkeypatch.setattr(su, "build_live_universe", lambda *a, **k: rows)
    monkeypatch.setattr(fundamentals, "fetch_valuation_map", lambda *a, **k: {})
    return A._peers_block(code, "電子")


def test_peers_rank_only_known_value(monkeypatch):
    """缺量、成交量未知、今天尚無成交（昨收參考價）的同業不排成交值、不顯示為現價（Codex 第 4、5 輪）。"""
    rows = [_row("2330", "TSE", "2026-12-03", 1.0, close=500, vol=1000),
            _row("2317", "TSE", "2026-12-03", 2.0, close=100, vol=None),
            dict(_row("2454", "TSE", "2026-12-03", 1.0, close=900, vol=0), volume_unknown=True),
            dict(_row("3008", "TSE", "2026-12-03", None, close=2000, vol=0), no_trade_today=True)]
    p = _peers(monkeypatch, rows, "3008")
    assert p["n_ranked"] == 1 and p["rows"][0]["code"] == "2330"
    by = {r["code"]: r for r in p["rows"]}
    assert by["3008"]["close"] is None and by["3008"]["value_yi"] is None      # 本檔昨收參考價不當現價
    assert by["2330"]["close"] == 500 and by["2330"]["value_yi"] == 5.0


def test_peers_no_known_value_labels_unranked(monkeypatch):
    rows = [dict(_row("2330", "TSE", "2026-12-03", 1.0, close=500, vol=0), no_trade_today=True)]
    p = _peers(monkeypatch, rows, "2330")
    assert p["n_ranked"] == 0 and p["rows"][0]["close"] is None


def test_peers_frontend_label():
    s = _dash()
    assert "pz.n_ranked?'成交值前 '" in s and "無法依成交值排序" in s
    assert "pz.phase==='intraday'?'現價':pz.phase==='close'?'收盤':'價格'" in s
    assert "rest.some(x=>x.share==null)?null" in s                 # 熱力圖尾組未知比重不當 0%


def test_mis_unknown_volume_flag_counts_as_unknown(monkeypatch):
    """MIS 備援成交量未知：掃描池仍是 0（不改選股），排行成交比重列為未知（Codex 第 5 輪）。"""
    import stock_universe as su
    import realtime
    monkeypatch.setattr(su, "_twse_codes_from_valuation", lambda: {"2330": "台積電"})
    monkeypatch.setattr(realtime, "fetch_mis", lambda *a, **k: {"2330": {"price": 510.0, "prev_close": 500.0,
                        "volume_lots": None, "date": "2026-12-02"}})
    r = su._twse_list_from_mis()[0]
    assert r["volume_lots"] == 0 and r["volume_unknown"] is True
    rows = [dict(_row("1101", "TSE", "2026-12-03", 1.0, vol=1000)),
            dict(_row("5501", "OTC", "2026-12-03", 1.0, vol=0, sector="航運"), volume_unknown=True)]
    j = _get(monkeypatch, rows)
    sec = {x["sector"]: x["share"] for x in j["sectors"]}
    assert j["share_vol_unknown"] == 1 and sec["航運"] is None and sec["電子"] == 100.0


def test_legacy_payload_written_after_cut_phase_unknown():
    """舊快取 13:33～14:00 寫入：分不出盤中或收盤，標「階段不明」自成一組（Codex 第 11 輪）；13:33 前寫入才標盤中；
    新版下載的 payload 不再推估。"""
    import datetime as _dt
    import stock_universe as su
    tz = _dt.timezone(_dt.timedelta(hours=8))
    fa = _dt.datetime(2026, 12, 3, 13, 34, tzinfo=tz).timestamp()
    p = {"fetched_at": fa, "stocks": [{"code": "2330", "quote_date": "2026-12-03"}]}
    su._mark_intraday_base(p)
    assert p["stocks"][0].get("phase_unknown") is True and "intraday_base" not in p["stocks"][0]
    assert su.quote_phase(p["stocks"][0]) == "unknown"
    p0 = {"fetched_at": _dt.datetime(2026, 12, 3, 13, 32, tzinfo=tz).timestamp(),
          "stocks": [{"code": "2330", "quote_date": "2026-12-03"}]}
    su._mark_intraday_base(p0)
    assert p0["stocks"][0]["intraday_base"] is True
    p2 = {"fetched_at": fa, "phase_marked": True, "stocks": [{"code": "2330", "quote_date": "2026-12-03"}]}
    su._mark_intraday_base(p2)
    assert "intraday_base" not in p2["stocks"][0]


def test_final_snapshot_overrides_legacy_base_written_late(monkeypatch):
    """舊快取 13:32 取樣、13:38 才寫入（base_at＝寫入時間）；13:35 開始的收盤快照仍要覆蓋（Codex 第 6 輪）。"""
    import datetime as _dt
    import types
    import stock_universe as su
    import realtime
    tz = _dt.timezone(_dt.timedelta(hours=8))
    ts = lambda h, m: _dt.datetime(2026, 12, 3, h, m, tzinfo=tz).timestamp()
    p = {"fetched_at": ts(13, 38), "stocks": [{"code": "2330", "market": "TSE", "quote_date": "2026-12-03",
                                               "close": 500.0, "change_pct": 1.0, "volume_lots": 100}]}
    su._mark_intraday_base(p)
    monkeypatch.setattr(su, "build_full_universe", lambda *a, **k: [dict(x) for x in p["stocks"]])
    monkeypatch.setattr(su, "_get_live_snapshot", lambda: {"at": ts(13, 36), "secs": 60,
                        "quotes": {"2330": [510.0, 500.0, 2000, "13:30:00", "2026-12-03"]}})
    monkeypatch.setattr(realtime, "now_tpe", lambda: _dt.datetime(2026, 12, 3, 13, 40, tzinfo=tz))
    monkeypatch.setattr(su, "time", types.SimpleNamespace(time=lambda: ts(13, 40)))
    r = su.build_live_universe()[0]
    assert r["close"] == 510.0 and su.quote_phase(r) == "close"


def test_prior_rows_marked_before_reuse(monkeypatch):
    """單一市場抓取失敗、沿用舊快取列時，先補標盤中與未知量（Codex 第 6 輪）。"""
    import datetime as _dt
    import stock_universe as su
    tz = _dt.timezone(_dt.timedelta(hours=8))
    prior = {"fetched_at": _dt.datetime(2026, 12, 3, 13, 38, tzinfo=tz).timestamp(),
             "stocks": [{"code": "2330", "market": "TSE", "quote_date": "2026-12-03", "close": 500.0,
                         "change_pct": 1.0, "volume_lots": 0}]}
    out = su._mark_intraday_base(prior)
    r = out["stocks"][0]
    assert r["phase_unknown"] is True and r["volume_unknown"] is True       # 13:38 寫入：階段不明
    import inspect
    assert "prior = _mark_intraday_base(" in inspect.getsource(su._download_raw_universe)


def test_legacy_zero_volume_with_trade_is_unknown():
    import stock_universe as su
    p = {"fetched_at": 0, "stocks": [{"code": "1", "change_pct": 1.0, "volume_lots": 0},
                                     {"code": "4", "change_pct": 1.0, "volume_lots": 0.0},   # 官方零股成交 400 股→0.0 張：已知量
                                     {"code": "2", "change_pct": None, "volume_lots": 0, "no_trade_today": True},
                                     {"code": "3", "change_pct": 1.0, "volume_lots": 5}]}
    su._mark_intraday_base(p)
    a, d, b, c = p["stocks"]
    assert a.get("volume_unknown") is True and "volume_unknown" not in b and "volume_unknown" not in c
    assert "volume_unknown" not in d


def test_snapshot_missing_price_and_volume_keeps_traded_base(monkeypatch):
    """收盤快照對已成交的股票回傳缺價缺量：不可改成「今日無成交」，保留底表（Codex 第 7 輪）。"""
    import datetime as _dt
    import types
    import stock_universe as su
    import realtime
    tz = _dt.timezone(_dt.timedelta(hours=8))
    ts = lambda h, m: _dt.datetime(2026, 12, 3, h, m, tzinfo=tz).timestamp()
    base = [{"code": "2330", "market": "TSE", "quote_date": "2026-12-03", "close": 500.0, "change_pct": 1.0,
             "volume_lots": 800, "intraday_base": True, "base_at": ts(13, 32)}]
    monkeypatch.setattr(su, "build_full_universe", lambda *a, **k: [dict(x) for x in base])
    monkeypatch.setattr(su, "_get_live_snapshot", lambda: {"at": ts(13, 36), "secs": 60,
                        "quotes": {"2330": [None, 495.0, None, None, "2026-12-03"]}})
    monkeypatch.setattr(realtime, "now_tpe", lambda: _dt.datetime(2026, 12, 3, 13, 40, tzinfo=tz))
    monkeypatch.setattr(su, "time", types.SimpleNamespace(time=lambda: ts(13, 40)))
    r = su.build_live_universe()[0]
    assert r["close"] == 500.0 and r["volume_lots"] == 800 and not r.get("no_trade_today")
    # 第 8 輪：MIS 底表缺昨收（漲跌幅 None）但有成交價，仍要保留底表
    base[0]["change_pct"] = None
    r = su.build_live_universe()[0]
    assert r["close"] == 500.0 and r["volume_lots"] == 800 and not r.get("no_trade_today")


def test_rank_price_header_follows_market_phase():
    """成交值排行價格欄名依實際行情階段：單一市場讀該市場，全市場兩邊不同時用「價格」（Codex 第 10 輪）。"""
    import json
    import pathlib
    import re
    import shutil
    import subprocess
    if not shutil.which("node"):
        import pytest
        pytest.skip("no node")
    html = (pathlib.Path(__file__).resolve().parents[1] / "templates" / "dashboard.html").read_text(encoding="utf-8")
    fn = re.search(r"function x6PxHd\(rk,mk\)\{.*?\n.*?\n  return [^\n]*\}", html).group(0)
    rk = {"phase": None, "dates_mismatch": False, "markets": {"TSE": {"phase": "intraday"}, "OTC": {"phase": "close"}}}
    rk2 = {"phase": "intraday", "dates_mismatch": False, "markets": {"TSE": {"phase": "intraday"}, "OTC": {"phase": "intraday"}}}
    js = fn + f";const rk={json.dumps(rk)},rk2={json.dumps(rk2)};" \
         "console.log(JSON.stringify([x6PxHd(rk,'TSE'),x6PxHd(rk,'OTC'),x6PxHd(rk,'ALL'),x6PxHd(rk2,'ALL'),x6PxHd(null,'ALL')]))"
    out = json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30).stdout)
    assert out == ["現價", "收盤", "價格", "現價", "價格"]


def test_phase_unknown_rows_not_merged_with_close(monkeypatch):
    """舊快取 13:40 寫入的上市列（階段不明）不與上櫃收盤合算（Codex 第 11 輪）。"""
    import stock_universe as su
    monkeypatch.setattr(su, "_today_if_pre_close", lambda: None)          # 收盤後
    rows = [dict(_row("2330", "TSE", "2026-12-03", 1.0), phase_unknown=True),
            _row("6488", "OTC", "2026-12-03", 2.0)]
    j = _get(monkeypatch, rows)
    assert j["markets"]["TSE"]["phase"] == "unknown" and j["markets"]["OTC"]["phase"] == "close"
    assert j["dates_mismatch"] is True


def test_rankings_page_price_header_uses_phase_label():
    """排行榜頁（k6Draw）的價格欄名也依行情階段標示，不寫死「收盤」（Codex 第 12 輪）。"""
    import pathlib
    html = (pathlib.Path(__file__).resolve().parents[1] / "templates" / "dashboard.html").read_text(encoding="utf-8")
    i = html.index("function k6Draw(")
    body = html[i:html.index("\nfunction ", i + 10)]
    assert "['close',instOnly?'收盤':x6PxHd(rk,_x6.kmk)" in body
    assert "['close','收盤'" not in body


def test_both_markets_phase_unknown_not_merged(monkeypatch):
    """兩市場都是階段不明（舊快取）時也不合併排序，舊版頁面不標成收盤（Codex 最終交叉檢查）。"""
    rows = [dict(_row("2330", "TSE", "2026-12-03", 1.0), phase_unknown=True),
            dict(_row("6488", "OTC", "2026-12-03", 2.0), phase_unknown=True)]
    j = _get(monkeypatch, rows)
    assert j["phases"] == {"TSE": "unknown", "OTC": "unknown"}
    assert j["dates_mismatch"] is True and j["date"] is None and j["phase"] is None
    assert j["heat"] == [] and j["sectors"] == []
    s = _dash()
    assert "d.phase==='close'?' 收盤':''" in s and "行情暫時分不出盤中或收盤" in s
