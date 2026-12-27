"""p2sec 併入 main（含 UI5）後的審查修正（12/06）：
- Codex 合併審查 MEDIUM-1：法人板塊空回應不進保護層共用快取，資料庫恢復後下一個請求就讀得到。
- Codex 合併審查 MEDIUM-2：歷史報告有幾天讀不到時要標出來，不說成「近 N 份」完整清單。
- UI5 獨立複審 LOW-3／LOW-4／LOW-5：雷達負本益比、缺漏與沿用註記重疊、雷達不進共用快取。
- 全市場清單寫不進資料庫（set_meta 回 False）時留日誌。
"""
import json
import logging
import pathlib
import shutil
import subprocess

import pytest

import app as A
import protect
import reports

ROOT = pathlib.Path(__file__).resolve().parent.parent      # 不依賴執行目錄（Claude 複審 LOW-3）


def _src(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


def test_inst_flow_sectors_empty_not_shared_cached(monkeypatch):
    from state_store import store
    import stock_universe
    import threading
    monkeypatch.setattr(A, "_INST_SECTOR_CACHE", {"t": 0, "v": None, "key": None, "lock": threading.Lock()})   # 失敗時也還原
    monkeypatch.setattr(store, "get_inst_dates", lambda limit=5: [])
    c = A.app.test_client()
    r1 = c.get("/api/market/inst-flow-sectors?days=5")
    assert r1.status_code == 200 and r1.get_json()["dates"] == []
    # 資料庫恢復：下一個請求要讀到新資料，不能拿到共用快取裡的空結果
    monkeypatch.setattr(store, "get_inst_dates", lambda limit=5: ["2026-12-04"])
    monkeypatch.setattr(store, "get_inst_since", lambda d: [
        {"trade_date": "2026-12-04", "code": "1", "foreign_net": 10, "trust_net": 0, "total_net": 10}])
    monkeypatch.setattr(stock_universe, "build_full_universe", lambda: [{"code": "1", "sector": "甲業"}])
    monkeypatch.setattr(store, "get_meta", lambda k, default=None: {"source": "twse_t86"})
    r2 = c.get("/api/market/inst-flow-sectors?days=5")
    assert r2.headers.get("X-Cache") != "HIT" and r2.get_json()["dates"] == ["2026-12-04"]


class _ReadStore:
    def __init__(self, rows):
        self.rows = rows

    def read_meta(self, key):
        v = self.rows.get(key, ("missing", None))
        return v


def test_list_report_dates_marks_read_errors():
    import json
    from datetime import datetime, timedelta
    today = datetime.now(reports.TZ8).date()
    d0, d1 = today.strftime("%Y-%m-%d"), (today - timedelta(days=1)).strftime("%Y-%m-%d")
    rep = json.dumps({"generated_at": "x", "narrative": "【摘要】今天", "facts": {"sections": []}})
    st = {}
    rows = reports.list_report_dates("premarket", days=3, status=st, store=_ReadStore({
        reports._meta_key("premarket", d0): ("ok", rep),
        reports._meta_key("premarket", d1): ("error", None)}))
    assert [r["date"] for r in rows] == [d0] and st.get("failed") is True
    st = {}
    rows = reports.list_report_dates("premarket", days=3, status=st, store=_ReadStore({
        reports._meta_key("premarket", d0): ("ok", rep)}))
    assert len(rows) == 1 and not st.get("failed")                              # 真的沒有存檔不算失敗
    st = {}
    reports.list_report_dates("premarket", days=1, status=st, store=_ReadStore({
        reports._meta_key("premarket", d0): ("ok", "{壞掉")}))
    assert st.get("failed") is True                                             # 存檔內容壞掉也算讀不到
    for bad in ("", "{}", "[]", "null"):                                       # 有這一列但內容是空的或格式不對（Codex R1 MEDIUM）
        st = {}
        rows = reports.list_report_dates("premarket", days=1, status=st, store=_ReadStore({
            reports._meta_key("premarket", d0): ("ok", bad)}))
        assert rows == [] and st.get("failed") is True, bad


def test_api_report_dates_partial_failure_flagged(monkeypatch):
    from state_store import store
    monkeypatch.setattr(reports, "get_report", lambda kind, date=None: {"date": "2026-12-04", "narrative": "x"})

    def fake(kind, status=None, **k):
        status["failed"] = True
        return [{"date": "2026-12-04"}]
    monkeypatch.setattr(reports, "list_report_dates", fake)
    view = A.app.view_functions["api_report"]
    while hasattr(view, "__wrapped__"):
        view = view.__wrapped__
    with A.app.test_request_context("/api/report/premarket?with_dates=1"):
        rv = view("premarket")
    body = rv.get_json()
    assert body["ok"] is True and body["dates"] == [{"date": "2026-12-04"}] and body["dates_load_failed"] is True


def test_report_history_label_partial(monkeypatch):
    src = _src("templates/dashboard/34-radar-market.js")
    assert "dates.length?'部分日期這次讀不到':'日期清單這次讀不到'" in src


def test_radar_negative_pe_pb_shown_as_missing(monkeypatch):
    import fundamentals as fd
    A._RADAR_CACHE.clear()
    rev = {"1101": {"name": "x", "sector_name": "水泥", "period": "11411", "yoy_pct": 30, "cum_yoy_pct": 20,
                    "mom_pct": 2, "revenue": 500000, "revenue_ly": 300000}}
    rev["1102"] = dict(rev["1101"], name="y")
    val = {"1101": {"pe": -5.0, "yield_pct": 2.0, "pb": -1.0, "source": "twse_web", "date": "2026-12-04"},
           "1102": {"pe": 0.0, "yield_pct": 2.0, "pb": 0.0, "source": "twse_web", "date": "2026-12-04"},   # 0 也算沒資料（LOW-2）
           "6488": {"pe": 10.0, "yield_pct": 3.0, "pb": 1.0, "source": "tpex_openapi", "date": "2026-12-04"}}
    monkeypatch.setattr(fd, "fetch_monthly_revenue_map", lambda: rev)
    monkeypatch.setattr(fd, "fetch_valuation_map", lambda: val)
    monkeypatch.setattr(fd, "fetch_valuation_map_status", lambda: (val, []))
    from state_store import store as _st
    monkeypatch.setattr(_st, "get_recent_signals", lambda limit=60, days_back=7: [])
    try:
        j = A.app.test_client().get("/api/fundamentals_radar?kind=all").get_json()
        for code in ("1101", "1102"):
            row = [r for r in j["rows"] if r["code"] == code][0]
            assert row["pe"] is None and row["pb"] is None and row["yield"] == 2.0, code
    finally:
        A._RADAR_CACHE.clear()


def test_radar_not_in_shared_cache_table():
    assert protect._CACHE_TTL.get("/api/fundamentals_radar", "absent") is None


def test_stale_note_skips_markets_already_missing():
    s34 = _src("templates/dashboard/34-radar-market.js")
    s38 = _src("templates/dashboard/38-misc-fundamentals.js")
    html = _src("templates/dashboard.html")
    for frag in ("function f7StaleTxt(k){const ms=f7Miss(k);const m=(_x7.fvs||[]).filter(x=>!ms.includes(x));",
                 "${f7StaleTxt(_x7.fp)}"):
        assert frag in s34 and frag in html, frag
    frag = "{const _ms=(kind==='value'&&d.valuation_missing)?(d.valuation_missing_markets||[]):[];"
    assert frag in s38 and frag in html                                        # 空榜時也排除（Codex R1 LOW）
    frag = "(d.valuation_stale_markets||[]).filter(m=>!_ms.includes(m))"
    assert frag in s38 and frag in html


def test_report_missing_but_partial_dates_note_shown():
    html = _src("templates/dashboard.html")
    assert "+(lt?(rep&&rep.dates_load_failed?'其他日期的報告有幾天這次讀不到，稍後再試。':'')" in html


def test_universe_db_save_false_is_logged(monkeypatch, caplog):
    import stock_universe
    from state_store import store
    monkeypatch.setattr(store, "set_meta", lambda k, v: False)
    with caplog.at_level(logging.WARNING):
        stock_universe._save_raw_to_db({"stocks": []})
    assert any("沒有寫進資料庫" in r.getMessage() for r in caplog.records)


def _node_eval(js):
    r = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


@pytest.mark.skipif(not shutil.which("node"), reason="需要 node")
def test_stale_note_behavior_new_radar():
    """實際執行 f7StaleTxt：已標成讀不到的市場不再說沿用（Claude 複審 LOW-2：原本只比對原始碼字串）。"""
    src = _src("templates/dashboard/34-radar-market.js").splitlines()
    i = next(n for n, l in enumerate(src) if l.startswith("const F7_VAL="))
    j = next(n for n, l in enumerate(src) if l.startswith("function f7StaleTxt("))
    body = "\n".join(src[i:j + 1])
    js = ("let _x7={};" + body + ";const out=[];"
          "_x7={fvf:{pe:['TSE']},fvs:['TSE','OTC']};out.push(f7StaleTxt('value'));"
          "_x7={fvf:{pe:['TSE','OTC']},fvs:['TSE']};out.push(f7StaleTxt('value'));"
          "_x7={fvf:{},fvs:['TSE']};out.push(f7StaleTxt('value'));"
          "_x7={fvf:{pe:['TSE']},fvs:['TSE']};out.push(f7StaleTxt('yield'));"
          "console.log(JSON.stringify(out));")
    out = _node_eval(js)
    assert out[0] == "（上櫃估值這次沒更新，沿用較早的資料）"
    assert out[1] == ""
    assert out[2] == "（上市估值這次沒更新，沿用較早的資料）"
    assert out[3] == "（上市估值這次沒更新，沿用較早的資料）"     # 殖利率不需要本益比欄：上市沒缺漏，照說沿用


@pytest.mark.skipif(not shutil.which("node"), reason="需要 node")
def test_stale_note_behavior_old_radar_empty_list():
    """舊版雷達空榜、上市估值讀不到又沿用：不同時說沿用（Claude 複審 LOW-1／LOW-2）。"""
    line = next(l for l in _src("templates/dashboard/38-misc-fundamentals.js").splitlines()
                if "{const _ms=(kind==='value'&&d.valuation_missing)" in l)
    block = line.strip()
    block = block[:block.index("   /* UI5 第 5 輪")]
    js = ("const res=[];let desc='';const document={getElementById:()=>({textContent:desc})};"
          "const setEl=(id,t)=>{desc=t;};"
          "for(const [kind,d] of [['value',{rows:[],valuation_missing:true,valuation_missing_markets:['TSE'],valuation_stale_markets:['TSE']}],"
          "['value',{rows:[],valuation_missing:true,valuation_missing_markets:['TSE'],valuation_stale_markets:['TSE','OTC']}],"
          "['growth',{rows:[],valuation_missing:true,valuation_missing_markets:['TSE'],valuation_stale_markets:['TSE']}]]){desc='';"
          + block + "res.push(desc);}console.log(JSON.stringify(res));")
    out = _node_eval(js)
    assert out == ["", "（上櫃估值這次沒更新，沿用較早的資料）", "（上市估值這次沒更新，沿用較早的資料）"]
