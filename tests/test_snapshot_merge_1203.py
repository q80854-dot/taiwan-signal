"""2026-12-03（MIS 限流事件）：盤中快照每輪照實存最新一輪（不沿用舊報價、不保留舊快照）；
股票涵蓋率只算要求清單內、今天且狀態明確的報價；不足九成畫面標「部分資料」、沒抓到股票時不顯示 0／0；
日報漲跌家數只用今天完整的收盤快照並標示取樣範圍。日 K（day_bars_mis）維持原行為、本次未改。只影響顯示，不影響選股。"""
import json
import os
import re
import shutil
import subprocess
from datetime import datetime

import pytest

import realtime as rt

T = "2026-12-03"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _ts(d, hm):
    return datetime.fromisoformat(f"{d}T{hm}:00+08:00").timestamp()


def _row(price=11, prev=10, vol=5, date=None, vz=None):
    return {"price": price, "prev_close": prev, "volume_lots": vol, "time": "10:00:00", "date": date,
            "vol_zero": (vol == 0) if vz is None else vz}


def _run_snapshot(monkeypatch, uni, rows):
    today = datetime.fromtimestamp(_ts(T, "10:00"), rt.TZ)
    monkeypatch.setattr(rt, "now_tpe", lambda: today)
    monkeypatch.setattr(rt, "fetch_mis", lambda pairs, **k: {c: dict(r, date=r["date"] or T) for c, r in rows.items()})
    monkeypatch.setattr(rt, "fetch_indices", lambda *a, **k: {})
    return rt.snapshot(uni)


def test_coverage_counts_only_requested_today_and_known_rows(monkeypatch):
    uni = [{"code": c, "market": "TSE"} for c in "ABCDEFG"] + [{"code": "Z", "market": "TSE", "is_etf": True}]
    rows = {"A": _row(),                                  # 能判定漲跌
            "B": _row(price=None, vol=0),                 # 確認今日未成交
            "C": _row(prev=None),                         # 有成交但缺昨收：無法判定，不算
            "D": _row(price=None, vol=30),                # 有量缺價：無法判定，不算
            "F": _row(price=None, vol=None),              # 缺量：不能確認未成交，不算
            "G": _row(price=None, vol=0, vz=False),       # 量被截成 0（來源是 0.5）：不是明確的 0，不算
            "E": _row(date="2026-12-02"),                 # 不是今天，不算
            "Z": _row(),                                  # ETF 不算
            "X": _row()}                                  # 不在要求清單，不算
    s = _run_snapshot(monkeypatch, uni, rows)
    assert s["n_stock_req"] == 7 and s["n_stock_today"] == 2 and s["coverage"] == 0.2857
    assert s["coverage"] <= 1
    # 廣度與涵蓋率同一份要求清單：清單外的 X 不算進漲跌家數，ETF 也不算
    assert s["breadth"]["up"] == 1


def test_coverage_never_rounds_up_across_threshold(monkeypatch):
    uni = [{"code": f"{i:04d}", "market": "TSE"} for i in range(2009)]
    rows = {f"{i:04d}": _row() for i in range(1808)}      # 1808／2009 ≈ 0.89995
    s = _run_snapshot(monkeypatch, uni, rows)
    assert s["coverage"] < rt.SNAP_FULL


def test_snap_quality_falls_back_to_completeness():
    assert rt.snap_quality({"completeness": 0.97}) == 0.97                      # 舊格式快照
    assert rt.snap_quality({"coverage": 0.4, "completeness": 1.0, "n_stock_req": 10}) == 0.4
    assert rt.snap_quality({"coverage": None, "completeness": 1.0, "n_stock_req": 0}) is None   # 只有 ETF：未知
    assert rt.snap_quality({}) is None and rt.snap_quality(None) is None


def _take(monkeypatch, new, now_hm, day_bars=None):
    import app as A
    import stock_universe as su
    from state_store import store
    saved = {}
    meta = {"day_bars_mis": day_bars}
    monkeypatch.setattr(su, "build_full_universe", lambda *a, **k: [{"code": "A"}, {"code": "B"}])
    monkeypatch.setattr(rt, "snapshot", lambda uni: dict(new, secs=1, indices={}))
    monkeypatch.setattr(rt, "quality_check", lambda *a, **k: {})
    monkeypatch.setattr(rt, "now_tpe", lambda: datetime.fromtimestamp(_ts(T, now_hm), rt.TZ))
    monkeypatch.setattr(store, "get_meta", lambda k, d=None: meta.get(k) if meta.get(k) is not None else d)
    monkeypatch.setattr(store, "set_meta", lambda k, v: saved.__setitem__(k, v))
    A._take_snapshot(save_live=True, save_bars=True)
    return saved


def _snap(quotes, n_req, at, coverage):
    return {"at": at, "n_ok": len(quotes), "n_req": n_req, "quotes": quotes, "coverage": coverage,
            "completeness": len(quotes) / n_req, "breadth": {"up": 0, "down": 0, "flat": 0, "no_trade": 0}}


def test_partial_snapshot_saved_as_is(monkeypatch):
    """不保留舊快照、不混合新舊報價：最新一輪照實存，由畫面標示部分資料。"""
    new = _snap({"A": [11, 10, 5, "10:05:00", T, None, None, None, None, None]}, 2, _ts(T, "10:05"), 0.5)
    saved = _take(monkeypatch, new, "10:05")
    assert saved["intraday_snapshot"]["coverage"] == 0.5 and saved["intraday_snapshot"]["n_ok"] == 1
    assert "day_bars_mis" not in saved                                        # 盤中不存日 K


def test_overview_reports_coverage_fields(monkeypatch):
    import app as A
    import protect
    from state_store import store
    snap = dict(_snap({}, 1000, _ts(T, "10:00"), 0.42), indices={}, n_stock_req=900, n_stock_today=378)
    monkeypatch.setattr(rt, "now_tpe", lambda: datetime.fromtimestamp(_ts(T, "10:02"), rt.TZ))   # 固定時鐘（不依執行日）
    monkeypatch.setattr(app_module_tz(), "TZ_TAIPEI", None, raising=False)    # 無排程環境：不可依賴 TZ_TAIPEI
    monkeypatch.setattr(store, "get_meta", lambda k, d=None: snap if k == "intraday_snapshot" else d)
    protect.clear_cache()
    A.app.config["TESTING"] = True
    j = A.app.test_client().get("/api/intraday/overview?t=cov").get_json()
    protect.clear_cache()
    assert j["coverage"] == 0.42 and j["n_stock_req"] == 900 and j["n_stock_today"] == 378 and j["snap_time"] == "10:00"
    assert "latest_attempt" not in j


def app_module_tz():
    import app
    return app


def _strip_html(overview):
    if not shutil.which("node"):
        pytest.skip("no node")
    html = open(os.path.join(ROOT, "templates", "dashboard.html"), encoding="utf-8").read()
    i = html.index("async function fetchLiveStrip(){")
    fn = html[i:html.index("\nasync function fetchMarketBreadth(", i)]
    # 備援來源說明的共用小函式（2026-12-08，定義在檔案開頭）一併帶入
    j = html.index("function _bkAny(")
    fn = html[j:html.index("\n", html.index("function _bkBr(", j))] + "\n" + fn
    js = """
const els={};function mk(){return {hidden:true,innerHTML:''};}
globalThis.document={getElementById:id=>(els[id]=els[id]||mk())};
const safe=s=>String(s??''),_fmtN=(v,d)=>v==null?'—':Number(v).toFixed(d),_sg=(v,d)=>Number(v).toFixed(d);
const sparkSvg=()=> '',todayISO=()=> '2026-12-03';let _liveStripT=1,_liveStripMs=0;
const _liveStripTick=()=>{};globalThis.setInterval=()=>1;globalThis.clearInterval=()=>{};   // 12/16：輪詢節奏改由 _liveStripMs 控制
const OV=__OV__;
globalThis.fetch=async u=>({json:async()=>u.includes('overview')?OV:{series:{}}});
""".replace("__OV__", json.dumps(overview)) + fn + ";fetchLiveStrip().then(()=>console.log(JSON.stringify(els['live-strip'])));"
    out = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


IDX = {"TAIEX": {"name": "加權指數", "price": 23000, "change": 10, "change_pct": 0.1, "prev_close": 22990, "date": T, "time": "10:00"}}


def test_live_strip_partial_note_without_breadth():
    """沒抓到任何股票（家數全 0）：不顯示 0／0，但「部分資料」提示照樣出現。"""
    ov = {"ok": True, "fresh": True, "market_open": True, "indices": IDX, "coverage": 0.0,
          "n_stock_req": 900, "n_stock_today": 0, "breadth": {"up": 0, "down": 0, "flat": 0}}
    el = _strip_html(ov)
    assert el["hidden"] is False
    assert "市場廣度" not in el["innerHTML"]
    assert "部分資料：股票只取得 0／900 檔的當日報價" in el["innerHTML"]


def test_live_strip_full_coverage_shows_breadth_without_note():
    ov = {"ok": True, "fresh": True, "market_open": True, "indices": IDX, "coverage": 0.97, "snap_time": "10:00",
          "n_stock_req": 900, "n_stock_today": 873, "breadth": {"up": 500, "down": 300, "flat": 73}}
    el = _strip_html(ov)
    assert "上漲 500" in el["innerHTML"] and "部分資料" not in el["innerHTML"]
    assert "報價取樣 10:00" in el["innerHTML"]


def test_live_strip_partial_with_breadth_says_counts_are_partial():
    ov = {"ok": True, "fresh": True, "market_open": True, "indices": IDX, "coverage": 0.5,
          "n_stock_req": 900, "n_stock_today": 450, "breadth": {"up": 200, "down": 200, "flat": 50}}
    el = _strip_html(ov)
    assert "上漲 200" in el["innerHTML"] and "漲跌家數只算這些" in el["innerHTML"]


def test_parse_mis_row_marks_only_explicit_zero_volume():
    base = {"c": "1101", "n": "台泥", "ex": "tse", "z": "-", "y": "30", "d": "20261203"}
    r = rt.parse_mis_row(dict(base, v="0.5"))
    assert r["volume_lots"] == 0 and r["vol_zero"] is False            # 既有落盤轉換不變，但不算明確的 0
    assert rt.parse_mis_row(dict(base, v="0"))["vol_zero"] is True
    assert rt.parse_mis_row(dict(base, v="0.00"))["vol_zero"] is True
    assert rt.parse_mis_row(dict(base, v="-"))["vol_zero"] is False
    for odd in ("1e-400", "0,,0", "-0", ""):
        assert rt.parse_mis_row(dict(base, v=odd))["vol_zero"] is False, odd


def test_overview_marks_snapshot_from_previous_day(monkeypatch):
    import app as A
    import protect
    from state_store import store
    snap = dict(_snap({}, 1000, _ts("2026-12-02", "10:00"), 0.5), indices=IDX, n_stock_req=900, n_stock_today=450)
    monkeypatch.setattr(rt, "now_tpe", lambda: datetime.fromtimestamp(_ts(T, "09:30"), rt.TZ))
    monkeypatch.setattr(store, "get_meta", lambda k, d=None: snap if k == "intraday_snapshot" else d)
    protect.clear_cache()
    A.app.config["TESTING"] = True
    j = A.app.test_client().get("/api/intraday/overview?t=xday").get_json()
    protect.clear_cache()
    assert j["snap_time"] == "12/2 10:00" and j["snap_today"] is False
    el = _strip_html(dict(j, ok=True, fresh=False))
    assert "報價取樣 12/2 10:00（非今日）" in el["innerHTML"] and "今日報價" not in el["innerHTML"]


def test_market_source_row_distinguishes_unknown_and_legacy():
    html = open(os.path.join(ROOT, "templates", "dashboard.html"), encoding="utf-8").read()
    i = html.index("function renderMoSourceNote(ds){")
    seg = html[i:i + 4000]
    assert "lv.n_stock_req!=null?" in seg and "股票涵蓋率不適用" in seg           # 新版：只有 ETF 時不冒充完整度
    assert "回應率 ${lv.completeness!=null?(Math.floor(lv.completeness*1000)/10)" in seg   # 舊版：無條件捨去，不會 89.99→90.0


def test_breadth_limit_counts_unknown_when_limit_prices_missing():
    q = {c: {"date": T, "price": 11, "prev_close": 10, "limit_up": None, "limit_down": None} for c in "ABC"}
    b = rt.compute_breadth(q, T)
    assert b["up"] == 3 and b["limit_known"] == 0
    el = _strip_html({"ok": True, "fresh": True, "indices": IDX, "breadth": dict(b, scope="股票"), "coverage": 1.0,
                      "n_stock_req": 3, "n_stock_today": 3, "snap_time": "13:35", "snap_today": True})
    assert "漲停 <b style=\"color:var(--up)\">—</b>" in el["innerHTML"]


def test_low_response_alert_uses_raw_counts(monkeypatch, caplog):
    """要求 2009 檔、只回 1808 檔股票（ETF 全缺）：回應率 89.995% 不可被進位成 90% 而漏報。"""
    import logging
    new = dict(_snap({"A": [11, 10, 5, "10:05:00", T, None, None, None, None, None]}, 2009, _ts(T, "10:05"), 1.0),
               completeness=0.9, n_req_ok=1808, n_stock_req=1808, n_stock_today=1808)
    with caplog.at_level(logging.WARNING):
        _take(monkeypatch, new, "10:05")
    assert any("盤中快照不完整" in r.message for r in caplog.records)
