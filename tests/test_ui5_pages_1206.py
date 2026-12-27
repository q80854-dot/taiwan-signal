"""2026-12-06 UI5：市場環境／市場總覽／每日報告／排行榜／基本面雷達的加強與修正。
- 排行榜：法人買賣超榜加自營商、三大法人合計（證交所 T86，同一份資料），端點加共用快取
- 基本面雷達：股價淨值比（官方 BWIBBU／櫃買）與估值資料日
- 回測：TW50 排行與組合級回測帶 undefined_metrics，畫面顯示「—」
- UI-11：前端讀取失敗不再靜默沿用舊快取（標出沿用時間或「讀取失敗」）
後半段為瀏覽器行為測試（需要 node＋playwright，CI 沒有時自動略過）。"""
import json
import os
import shutil
import socket
import subprocess
import threading

import pytest

import app as A
import backtester
import fundamentals

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HTML = open(os.path.join(ROOT, "templates", "dashboard.html"), encoding="utf-8").read()


# ---------- 後端 ----------
def _reset_ui5_caches():
    A._INST_RANK_CACHE.update(t=0.0, v=None, k=None)
    A._RADAR_CACHE.clear()


def test_inst_rank_dealer_and_total_lists_cached(monkeypatch):
    import data_fetcher, stock_universe
    _reset_ui5_caches()
    calls = {"n": 0}
    data = {"2330": {"name": "台積電", "foreign_net": 100, "trust_net": 5, "total_net": 120, "dealer_net": 15},
            "2317": {"name": "鴻海", "foreign_net": -50, "trust_net": -5, "total_net": -80, "dealer_net": -25},
            "2454": {"name": "聯發科", "foreign_net": 2, "trust_net": 2, "total_net": 3},       # 沒有自營商欄位（資料庫備援）
            "1101": {"name": "台泥", "foreign_net": 0, "trust_net": 0, "total_net": 0, "dealer_net": 0},
            "0050": {"name": "元大台灣50", "foreign_net": 9, "trust_net": 9, "total_net": 99}}

    meta = {"v": {"date": None, "stale": False, "source": None}}

    def flow():
        calls["n"] += 1
        return data, dict(meta["v"])     # 真實函式有快取：同一份資料回同一個物件，日期與來源一起回
    monkeypatch.setattr(data_fetcher, "fetch_institutional_flow_info", flow)
    monkeypatch.setattr(data_fetcher, "inst_status", lambda: {"date": "20261204"})   # 不得拿來補日期
    monkeypatch.setattr(stock_universe, "build_live_universe", lambda *a, **k: [
        {"code": "2330", "name": "台積電", "close": 1000, "change_pct": 1.0, "quote_date": "2026-12-04"},
        {"code": "2317", "name": "鴻海", "close": 200, "change_pct": -1.0, "quote_date": "2026-12-04"},
        {"code": "1101", "name": "台泥", "close": 30, "change_pct": 0.0, "quote_date": "2026-12-04"},
        {"code": "2454", "name": "聯發科", "close": 1300, "change_pct": 0.2, "quote_date": "2026-12-04"},
        {"code": "0050", "name": "元大台灣50", "close": 60, "change_pct": 0.1, "is_etf": True}])
    n_compute = {"n": 0}
    real = A._inst_rank_compute

    def counting(f, info=None):
        n_compute["n"] += 1
        return real(f, info)
    monkeypatch.setattr(A, "_inst_rank_compute", counting)
    with A.app.test_request_context("/api/market/inst-rank"):                               # 這一份沒帶日期 → 標「—」、不快取
        d0 = A.api_market_inst_rank().get_json()
    assert n_compute["n"] == 1 and A._INST_RANK_CACHE["v"] is None and d0["date"] is None
    meta["v"] = {"date": "20261204", "stale": False, "source": "twse_t86"}
    with A.app.test_request_context("/api/market/inst-rank"):
        d = A.api_market_inst_rank().get_json()
    assert [r["code"] for r in d["dealer_buy"]] == ["2330"]                                 # 買超榜只列淨買（>0）
    assert [r["code"] for r in d["dealer_sell"]] == ["2317"]                                # 賣超榜只列淨賣（<0）
    assert d["dealer_buy"][0]["dealer"] == 15 and d["dealer_sell"][0]["dealer"] == -25
    # 沒有自營商欄位的那一檔：不用「合計−外資−投信」推算（四捨五入後可能差 1 張），不列入自營商排行
    assert all(r["code"] != "2454" for k in ("dealer_buy", "dealer_sell") for r in d[k])
    # 有一檔沒有自營商明細（部分缺漏）也要標出，自營商空榜才不會說成「沒有符合條件」（UI5 第 2 輪審查）
    assert [r["dealer"] for r in d["total_buy"] if r["code"] == "2454"] == [None] and d["dealer_missing"] is True
    assert [r["code"] for r in d["total_buy"]] == ["2330", "2454"] and [r["code"] for r in d["total_sell"]] == ["2317"]
    assert all(r["code"] not in ("0050", "1101") for k in ("foreign_buy", "foreign_sell", "total_buy", "total_sell") for r in d[k])
    assert "T86" in d["source"] and d["date"] == "20261204"
    assert "_meta_ok" not in d
    with A.app.test_request_context("/api/market/inst-rank?x=1&y=2"):                       # 查詢參數不影響快取
        A.api_market_inst_rank()
    assert n_compute["n"] == 2


def test_inst_rank_db_stale_copy_labelled(monkeypatch):
    """12/06 併入 fetch5：證交所與 FinMind 都取不到、網頁沿用資料庫較早一天時，照實標資料日、stale 與來源。"""
    import data_fetcher, stock_universe
    _reset_ui5_caches()
    flow = {"2330": {"name": "台積電", "foreign_net": 9, "trust_net": 0, "total_net": 9, "dealer_net": 0}}
    monkeypatch.setattr(data_fetcher, "fetch_institutional_flow_info",
                        lambda: (flow, {"date": "20261203", "stale": True, "source": "db"}))
    monkeypatch.setattr(stock_universe, "build_live_universe", lambda *a, **k: [{"code": "2330", "close": 1000}])
    with A.app.test_request_context("/api/market/inst-rank"):
        d = A.api_market_inst_rank().get_json()
    assert d["foreign_buy"][0]["foreign"] == 9 and d["date"] == "20261203" and d["stale"] is True
    assert d["source_kind"] == "db" and "資料庫已存" in d["source"] and "T86" not in d["source"]


def test_inst_rank_fails_loud_and_labels_finmind(monkeypatch):
    import data_fetcher, stock_universe
    _reset_ui5_caches()
    monkeypatch.setattr(data_fetcher, "fetch_institutional_flow_info", lambda: ({}, {"date": None, "stale": False, "source": None}))
    with A.app.test_request_context("/api/market/inst-rank"):
        rv = A.api_market_inst_rank()
    body, code = (rv[0].get_json(), rv[1]) if isinstance(rv, tuple) else (rv.get_json(), rv.status_code)
    assert code == 503 and body["load_failed"] is True and "foreign_buy" not in body           # 不回空榜冒充成功
    flow = {"2330": {"name": "台積電", "foreign_net": 1, "trust_net": 1, "total_net": 3, "dealer_net": 1}}
    monkeypatch.setattr(stock_universe, "build_live_universe", lambda *a, **k: [{"code": "2330", "close": 1000}])
    out = A._inst_rank_compute(flow, {"date": "20261203", "stale": False, "source": "finmind"})
    assert out["date"] == "20261203" and out["source_kind"] == "finmind" and "FinMind" in out["source"]


def test_t86_dealer_net_from_raw_shares():
    import data_fetcher
    # 外資 1,499 股、投信 1,499 股、合計 3,500 股 → 自營商 502 股＝1 張（各自取整後相減會變成 3−1−1＝1，這裡驗證用股數相減）
    assert data_fetcher._lots(3500 - 1499 - 1499) == data_fetcher._lots(502)
    src = open(os.path.join(ROOT, "data_fetcher.py"), encoding="utf-8").read()
    assert 'dn = _lots(pi(row[18]) - pi(row[4]) - pi(row[10]))' in src
    assert 'dn = (_lots(sum(v.values()) - v["Foreign_Investor"] - v["Investment_Trust"])' in src


def test_val_date_parsing():
    assert fundamentals._val_date("1151204") == "2026-12-04"
    assert fundamentals._val_date("20261204") == "2026-12-04"
    assert fundamentals._val_date("115/12/04") == "2026-12-04"
    for bad in (None, "", "abc", "1151332", "12345"):
        assert fundamentals._val_date(bad) is None


def test_radar_returns_pb_and_valuation_dates(monkeypatch):
    import fundamentals as fd
    from state_store import store
    rev = {"2330": {"name": "台積電", "sector_name": "半導體業", "period": "2026-11", "yoy_pct": 30.0, "cum_yoy_pct": 25.0,
                    "mom_pct": 2.0, "revenue": 3000000, "revenue_ly": 2300000},
           "6488": {"name": "環球晶", "sector_name": "半導體業", "period": "2026-11", "yoy_pct": 12.0, "cum_yoy_pct": 8.0,
                    "mom_pct": 1.0, "revenue": 600000, "revenue_ly": 500000}}
    val = {"2330": {"pe": 20.0, "pb": 5.2, "yield_pct": 1.8, "source": "twse_web", "date": "2026-12-04"},
           "6488": {"pe": 15.0, "pb": "0", "yield_pct": 3.0, "source": "tpex_openapi", "date": None}}
    monkeypatch.setattr(fd, "fetch_monthly_revenue_map", lambda: rev)
    monkeypatch.setattr(fd, "fetch_valuation_map", lambda: val)
    monkeypatch.setattr(fd, "fetch_valuation_map_status", lambda: (val, []))
    monkeypatch.setattr(store, "get_recent_signals", lambda **k: [])
    with A.app.test_request_context("/api/fundamentals_radar?kind=all"):
        d = A.api_fundamentals_radar().get_json()
    by = {r["code"]: r for r in d["rows"]}
    assert by["2330"]["pb"] == 5.2 and by["6488"]["pb"] is None            # 0／空值＝沒有資料，不顯示 0
    assert d["valuation_dates"] == {"TSE": "2026-12-04", "OTC": None}       # 來源沒附日期就是 None（畫面「—」）
    assert d["valuation_missing"] is False


def test_radar_kind_validation_cache_and_failures(monkeypatch):
    import fundamentals as fd
    from state_store import store
    _reset_ui5_caches()
    rev = {"2330": {"name": "台積電", "sector_name": "半導體業", "period": "2026-11", "yoy_pct": 30.0, "cum_yoy_pct": 25.0,
                    "mom_pct": 2.0, "revenue": 3000000, "revenue_ly": 2300000}}
    val = {"9999": {"pe": 10.0, "yield_pct": 3.0, "source": "twse_web", "date": "2026-12-04"},
           "9998": {"pe": 12.0, "yield_pct": 2.0, "source": "tpex_openapi", "date": "2026-12-04"}}
    n = {"sig": 0}

    def sigs(**k):
        import sys
        f = sys._getframe(1)                    # 只數雷達自己的重算；別的測試留下的背景工作也會讀訊號，不可算進來
        while f and f.f_code.co_filename == A.__file__ and f.f_code.co_name.startswith("<"):
            f = f.f_back
        n["sig"] += bool(f) and f.f_code.co_name == "_radar_compute"
        return []
    monkeypatch.setattr(fd, "fetch_monthly_revenue_map", lambda: rev)
    monkeypatch.setattr(fd, "fetch_valuation_map", lambda: val)
    monkeypatch.setattr(fd, "fetch_valuation_map_status", lambda: (val, []))
    monkeypatch.setattr(store, "get_recent_signals", sigs)

    def call(q):
        with A.app.test_request_context(q):
            rv = A.api_fundamentals_radar()
        return (rv[0].get_json(), rv[1]) if isinstance(rv, tuple) else (rv.get_json(), rv.status_code)
    assert call("/api/fundamentals_radar?kind=bogus")[1] == 400
    d, c = call("/api/fundamentals_radar?kind=all")
    assert c == 200 and d["valuation_missing"] is False and d["rows"][0]["pe"] is None
    call("/api/fundamentals_radar?kind=all&_=123")                               # 查詢參數不同、同一份資料 → 吃快取
    assert n["sig"] == 1
    rev2 = dict(rev)
    monkeypatch.setattr(fd, "fetch_monthly_revenue_map", lambda: rev2)          # 月營收換新一份 → 重算
    call("/api/fundamentals_radar?kind=all")
    assert n["sig"] == 2
    empty = {}
    monkeypatch.setattr(fd, "fetch_valuation_map", lambda: empty)              # 估值整批讀不到：照實標示、不快取
    monkeypatch.setattr(fd, "fetch_valuation_map_status", lambda: (empty, []))
    d, c = call("/api/fundamentals_radar?kind=all"); call("/api/fundamentals_radar?kind=all")
    assert c == 200 and d["valuation_missing"] is True and n["sig"] == 4
    monkeypatch.setattr(fd, "fetch_monthly_revenue_map", lambda: {})
    d, c = call("/api/fundamentals_radar?kind=all")
    assert c == 503 and d["load_failed"] is True and d["rows"] == []           # 讀不到不回空榜冒充「沒有符合」

    def boom():
        raise RuntimeError("secret-internal-detail")
    monkeypatch.setattr(fd, "fetch_monthly_revenue_map", boom)
    d, c = call("/api/fundamentals_radar?kind=all")
    assert c == 503 and "secret-internal-detail" not in json.dumps(d, ensure_ascii=False)


def test_inst_flow_sectors_failures_not_cached(monkeypatch):
    from state_store import store
    import stock_universe
    A._INST_SECTOR_CACHE.update(t=0, v=None, key=None)
    monkeypatch.setattr(store, "get_inst_dates", lambda limit=5: [])
    with A.app.test_request_context("/api/market/inst-flow-sectors?days=5"):
        d = A.api_market_inst_flow_sectors().get_json()
    assert d["sectors"] == [] and "暫時讀不到" in d["note"] and A._INST_SECTOR_CACHE["v"] is None
    monkeypatch.setattr(store, "get_inst_dates", lambda limit=5: ["2026-12-04", "2026-12-03"])
    monkeypatch.setattr(store, "get_inst_since", lambda d: [])
    with A.app.test_request_context("/api/market/inst-flow-sectors?days=5"):
        rv = A.api_market_inst_flow_sectors()
    assert rv[1] == 503 and rv[0].get_json()["load_failed"] is True and A._INST_SECTOR_CACHE["v"] is None
    rows = [{"trade_date": "2026-12-04", "code": c, "foreign_net": 10, "trust_net": 0, "total_net": 10} for c in ("1", "2", "3")]
    rows += [{"trade_date": "2026-12-05", "code": c, "foreign_net": 1000, "trust_net": 0, "total_net": 1000} for c in ("1", "2", "3")]   # 查詢之間新入庫的一天
    monkeypatch.setattr(store, "get_inst_since", lambda d: rows)
    monkeypatch.setattr(stock_universe, "build_full_universe", lambda: [{"code": c, "sector": "甲業"} for c in ("1", "2", "3")])
    monkeypatch.setattr(store, "get_meta", lambda k, default=None: {"source": "finmind"} if k.endswith("2026-12-03") else {"source": "twse_t86"})
    with A.app.test_request_context("/api/market/inst-flow-sectors?days=5"):
        d = A.api_market_inst_flow_sectors().get_json()
    assert d["sources"] == {"2026-12-04": "twse_t86", "2026-12-03": "finmind"} and d["sectors"][0]["foreign"] == 30
    A._INST_SECTOR_CACHE.update(t=0, v=None, key=None)

    def boom():
        raise RuntimeError("/secret/path")
    monkeypatch.setattr(stock_universe, "build_full_universe", boom)
    with A.app.test_request_context("/api/market/inst-flow-sectors?days=5"):
        rv = A.api_market_inst_flow_sectors()
    assert rv[1] == 500 and "/secret/path" not in json.dumps(rv[0].get_json(), ensure_ascii=False)


def test_report_db_error_is_503_not_empty(monkeypatch):
    import reports
    from state_store import store
    monkeypatch.setattr(reports, "get_report", lambda kind, date=None: None)
    monkeypatch.setattr(store, "read_meta", lambda k: ("error", None))
    view = A.app.view_functions[[r.endpoint for r in A.app.url_map.iter_rules() if r.rule == "/api/report/<kind>"][0]]
    view = getattr(view, "__wrapped__", view)
    while hasattr(view, "__wrapped__"):
        view = view.__wrapped__
    with A.app.test_request_context("/api/report/postmarket?with_dates=1"):
        rv = view("postmarket")
    body, code = (rv[0].get_json(), rv[1]) if isinstance(rv, tuple) else (rv.get_json(), rv.status_code)
    assert code == 503 and body["load_failed"] is True and body.get("report") is None
    monkeypatch.setattr(store, "read_meta", lambda k: ("ok", '{"date": "2026-12-04"}'))      # 剛才沒讀到、其實有存檔
    with A.app.test_request_context("/api/report/postmarket"):
        rv = view("postmarket")
    assert rv[1] == 503 and rv[0].get_json()["load_failed"] is True
    monkeypatch.setattr(store, "read_meta", lambda k: ("missing", None))                    # 真的沒有 → 照舊回「沒有報告」
    monkeypatch.setattr(reports, "list_report_dates", lambda kind: (_ for _ in ()).throw(RuntimeError("x")))
    with A.app.test_request_context("/api/report/postmarket?with_dates=1"):
        rv = view("postmarket")
    body = rv.get_json()
    assert rv.status_code == 200 and body["report"] is None and body["dates_load_failed"] is True


def test_valuation_web_rows_carry_date(monkeypatch):
    row = ["2330", "台積電", "1000", "1.80", "114", "20.00", "5.20", "115/3"]
    monkeypatch.setattr(fundamentals, "_twse_web_table", lambda *a, **k: ("20261204", [row]))
    out = fundamentals._fetch_twse_valuation_web()
    assert out["2330"]["date"] == "2026-12-04" and out["2330"]["pb"] == 5.2 and out["2330"]["pe"] == 20.0


def test_full_backtest_leaderboard_carries_undefined_metrics(monkeypatch):
    def fake(ticker, **k):
        bad = ticker == "B"
        return {"ticker": ticker, "win_rate": 0 if bad else 50.0, "sharpe": 0 if bad else 1.2, "max_drawdown": 0 if bad else 5.0,
                "total_pnl_twd": 0, "return_pct": 0, "grade": "差", "n_trades": 0 if bad else 4, "n_wins": 0 if bad else 2,
                "n_losses": 0 if bad else 2, "by_direction": {}, "undefined_metrics": ["sharpe", "max_drawdown", "calmar", "annual_return"] if bad else []}
    monkeypatch.setattr(backtester, "backtest_symbol_tw", fake)
    monkeypatch.setattr(backtester.time, "sleep", lambda s: None)
    out = backtester.run_full_backtest_tw(tickers=["A", "B"])
    assert out["n_decided_total"] == 4
    lb = {r["ticker"]: r for r in out["leaderboard"]}
    assert lb["B"]["undefined_metrics"][:2] == ["sharpe", "max_drawdown"] and lb["A"]["undefined_metrics"] == []
    assert lb["B"]["n_wins"] == 0 and lb["B"]["n_losses"] == 0
    assert out["avg_sharpe"] == 1.2 and out["avg_sharpe_basis"] == "defined_only"   # F-09②（#339）：平均夏普只計可定義的股票


def test_portfolio_result_has_undefined_metrics_field():
    src = open(os.path.join(ROOT, "backtester.py"), encoding="utf-8").read()
    i = src.index("def portfolio_backtest_tw(")
    assert '"undefined_metrics": _undefined_metrics(metrics)' in src[i:i + 20000]


def test_frontend_wiring_strings():
    assert "if(!(j&&(j.load_failed||j.equity_curve_basis==='unavailable'))){_x6.c[u]=j;_x6.t[u]=n;}return j;" in HTML      # 原有：失敗回應不寫快取
    assert "function x6FailNote(list)" in HTML
    for k in ("x6FailNote(E6_SRC)", "x6FailNote(M6_SRC)", "x6FailNote(K6_SRC)", "x6FailNote(document.documentElement.classList.contains('is-owner')?R7_SRC:R7_SRC.filter(x=>x[1]!=='/api/positions'))",
              "x6FailNote([['月營收與估值','/api/fundamentals_radar?kind=all']])"):
        assert k in HTML, k
    assert "['db','自營商買超']" in HTML and "['as','三大法人賣超']" in HTML
    assert "serOld=!!(ser&&ser.date&&ser.date!==td)" in HTML and "td=x7Today()" in HTML   # 12/08 搬進 m6IntraBody
    assert "rep&&rep.dates_load_failed?(dates.length?`近 ${dates.length} 份（部分日期這次讀不到）`:'日期清單這次讀不到')" in HTML   # 部分讀不到時照列讀到的（p2sec 合併審查）
    assert "if(ifs&&!(ifs.dates||[]).length)_x6.t['/api/market/inst-flow-sectors?days=5']=0;" in HTML                       # 沿用的舊分時不畫成今日
    assert "then(j=>(j&&typeof j==='object')?((!r.ok&&!j.error)?Object.assign({},j,{error:'http_'+r.status}):j):{error:'bad_response_'+r.status})" in HTML   # 代理回空的 5xx 不說成「尚未產生」
    assert "onclick=\"b7Run('${jsA(String(r.ticker).split('.')[0])}')" in HTML
    assert "ser&&!serOld&&ser.prev" in HTML and ".concat(pv?[[+pv,'昨收',_pvL?'left':'right']]:[])" in HTML   # 12/08 昨收改標在圖上（與其他標籤太近時放左邊）


# ---------- 瀏覽器行為 ----------
def _node(script, *args, timeout=600):
    return subprocess.run(["node", "-", *args], input=script, capture_output=True, text=True, timeout=timeout, cwd=ROOT)


def _have_playwright():
    if not shutil.which("node"):
        return False
    try:
        return _node("require('playwright');", timeout=30).returncode == 0
    except Exception:
        return False


@pytest.fixture(scope="module")
def server():
    from werkzeug.serving import make_server
    os.environ.setdefault("DISABLE_SCHEDULER", "1")
    s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
    srv = make_server("127.0.0.1", port, A.app, threaded=True)
    t = threading.Thread(target=srv.serve_forever, daemon=True); t.start()
    yield f"http://127.0.0.1:{port}"
    srv.shutdown()


JS = r"""
const { chromium } = require('playwright');
(async () => {
  const [base] = process.argv.slice(2);
  const b = await chromium.launch(); const p = await b.newPage();
  const errs = []; p.on('pageerror', e => errs.push(String(e)));
  await p.route('**/api/**', r => r.fulfill({ contentType: 'application/json', body: JSON.stringify({ login_enabled: false, user: null }) }));
  await p.goto(base + '/', { waitUntil: 'domcontentloaded' });
  await p.waitForFunction(() => typeof x6Get === 'function' && typeof k6Draw === 'function');
  const out = await p.evaluate(async () => {
    const o = {}, of = window.fetch; let mode = 'ok';
    window.fetch = (u, opt) => { if (String(u).startsWith('/t/')) { if (mode === 'ok') return Promise.resolve(new Response(JSON.stringify({ v: 1 }), { headers: { 'Content-Type': 'application/json' } })); return Promise.reject(new Error('net')); } return of(u, opt); };
    // UI-11：先成功一次，再失敗 → 回沿用的舊資料，但標「沿用 HH:MM 載入的資料」；沒有舊資料 →「讀取失敗」
    o.first = await x6Get('/t/a', 0); mode = 'fail';
    o.second = await x6Get('/t/a', 0); o.third = await x6Get('/t/b', 0);
    o.note = x6FailNote([['甲', '/t/a'], ['乙', '/t/b'], ['丙', '/t/c']]);
    mode = 'ok'; await x6Get('/t/a', 0); o.noteAfter = x6FailNote([['甲', '/t/a']]);
    // HTTP 200 但 ok:false（來源沒資料）也要標出來
    window.fetch = (u, opt) => String(u).startsWith('/t/') ? Promise.resolve(new Response(JSON.stringify({ ok: false, series: [] }), { headers: { 'Content-Type': 'application/json' } })) : of(u, opt);
    await x6Get('/t/okf', 0); o.okFalse = x6FailNote([['丁', '/t/okf']]); o.okfCached = !!_x6.c['/t/okf'];
    o.okfKeep = await x6Get('/t/a', 0); o.okfKeepNote = x6FailNote([['甲', '/t/a']]);   // 已有成功資料：ok:false 不蓋掉、標「沿用」
    window.fetch = of;
    // 法人板塊：淨買只列正值、淨賣只列負值；和官方交易日比對缺日
    o.ifs = e6IfsHtml({ dates: ['2026-12-04', '2026-12-02'], sectors: [{ sector: '甲業', foreign: 50, trust: 0, dealer: 0, total: 50 }, { sector: '乙業', foreign: 0, trust: 0, dealer: 0, total: 0 }, { sector: '丙業', foreign: -20, trust: 0, dealer: 0, total: -20 }] });
    o.ifsMeta = e6IfsMeta({ dates: ['2026-12-04', '2026-12-02'] }, { series: [{ d: '2026-12-02' }, { d: '2026-12-03' }, { d: '2026-12-04' }] });
    o.ifsLate = e6IfsMeta({ dates: ['2026-12-03', '2026-12-02'], sources: { '2026-12-02': 'finmind' } }, { series: [{ d: '2026-12-02' }, { d: '2026-12-03' }, { d: '2026-12-04' }] });
    o.ifsMetaOk = e6IfsMeta({ dates: ['2026-12-04', '2026-12-03'] }, { series: [{ d: '2026-12-03' }, { d: '2026-12-04' }] });
    // 排行榜：自營商買超
    _x6.k6 = { rk: { markets: {} }, ir: { date: '20261204', px_date: '2026-12-04', dealer_buy: [{ code: '2330', name: '台積電', sector: '半導體業', close: 1000, change_pct: 1, foreign: 100, trust: 5, dealer: 15, total: 120 }] }, is: {}, wl: [] };
    _x6.k = 'db'; _x6.kmk = 'ALL'; k6Draw(); o.k6 = document.getElementById('k6-body').textContent + document.getElementById('k6-src').textContent;
    _x6.k6.ir.source_kind = 'finmind'; k6Draw(); o.k6fm = document.getElementById('k6-src').textContent;
    _x6.k6.ir.source_kind = 'twse_t86'; k6Draw(); o.k6tw = document.getElementById('k6-src').textContent;
    _x6.k6.ir.source_kind = null; k6Draw(); o.k6unk = document.getElementById('k6-src').textContent;
    _x6.k6.ir.source_kind = 'db'; _x6.k6.ir.stale = true; k6Draw(); o.k6db = document.getElementById('k6-src').textContent; _x6.k6.ir.stale = false;
    // UI5 第 3 輪：自營商空榜——缺明細的股票在篩選範圍內才說「缺漏」；選上櫃時先說「只有上市資料」
    const _ir0 = _x6.k6.ir;
    _x6.k6.ir = { date: '20261204', source_kind: 'twse_t86', dealer_buy: [], dealer_sell: [], dealer_missing: true, dealer_missing_codes: { '2454': '半導體業' } };
    _x6.k = 'ds'; _x6.kmk = 'ALL'; _x6.ksec = ''; _x6.kmine = false; k6Draw(); o.dmAll = document.getElementById('k6-body').textContent;
    _x6.ksec = '水泥工業'; k6Draw(); o.dmOtherSec = document.getElementById('k6-body').textContent;
    _x6.ksec = '半導體業'; k6Draw(); o.dmSameSec = document.getElementById('k6-body').textContent; _x6.ksec = '';
    _x6.kmine = true; _x6.k6.wl = ['2330']; k6Draw(); o.dmMineOut = document.getElementById('k6-body').textContent;
    _x6.k6.wl = ['2454']; k6Draw(); o.dmMineIn = document.getElementById('k6-body').textContent; _x6.kmine = false; _x6.k6.wl = [];
    _x6.kmk = 'OTC'; k6Draw(); o.dmOtc = document.getElementById('k6-body').textContent; _x6.kmk = 'ALL';
    _x6.k6.ir.dealer_sell = [{ code: '1101', name: '台泥', sector: '水泥工業', dealer: -500, foreign: 0, trust: 0, total: -500, close: 40, change_pct: 1 }];
    k6Draw(); o.dmPartial = document.getElementById('k6-body').textContent;                         // 第 4 輪：有名單但部分缺明細
    _x6.ksec = '水泥工業'; k6Draw(); o.dmPartialOut = document.getElementById('k6-body').textContent; _x6.ksec = '';
    _x6.k6.ir = _ir0; _x6.k = 'db';
    // 舊版雷達：快速切換頁籤時，較晚回來的舊請求不得改寫說明與表格
    if (document.getElementById('radar-tbody') && document.getElementById('radar-desc')) {
      const of2 = window.fetch; const pend = {};
      window.fetch = (u, opt) => { const m = String(u).match(/kind=(\w+)/); if (m && String(u).includes('fundamentals_radar')) return new Promise(res => { pend[m[1]] = res; }); return of2(u, opt); };
      const pv = fetchRadar('value'); const pg = fetchRadar('growth');
      const mk = (body) => ({ json: async () => body });
      pend.growth(mk({ kind: 'growth', rows: [], empty: true, empty_reason: 'no_match' })); await pg;
      pend.value(mk({ kind: 'value', rows: [{ code: '6488', name: '環球晶', sector: '半導體業', revenue_yi: 10, yoy: 5, mom: 1, cum_yoy: 3, pe: 10, yield: 5, score: 70 }], valuation_missing: true, valuation_missing_markets: ['TSE'] })); await pv;
      o.raceDesc = document.getElementById('radar-desc').textContent; o.raceBody = document.getElementById('radar-tbody').textContent;
      const ps = fetchRadar('growth'); pend.growth(mk({ kind: 'growth', rows: [], empty: true, empty_reason: 'no_match', valuation_stale_markets: ['TSE'] })); await ps;
      o.raceStale = document.getElementById('radar-desc').textContent;                             // 第 5 輪：舊版雷達也標沿用舊值
      window.fetch = of2; o.raceRan = true;
    }
    // 排行榜：法人資料讀取失敗且沒有舊資料 → 不說成「沒有符合條件」
    _x6.fl['/api/market/inst-rank'] = { at: Date.now(), cachedAt: null }; _x6.k6.ir = null; k6Draw(); o.k6fail = document.getElementById('k6-body').innerHTML;
    { const _k0 = _x6.k, _m0 = _x6.kmk; _x6.k = 'ds'; _x6.kmk = 'OTC'; k6Draw(); o.k6failOtc = document.getElementById('k6-body').textContent; _x6.k = _k0; _x6.kmk = _m0; }   // 第 4 輪：上櫃限制先於讀取失敗
    delete _x6.fl['/api/market/inst-rank'];
    // 基本面雷達：讀取失敗
    _x7.f = []; _x7.fErr = true; _x7.fvd = null; f7Draw(); o.f7 = document.getElementById('f7-body').innerHTML; o.f7pr = document.getElementById('f7-pr').textContent + document.getElementById('f7-rules').textContent;
    _x7.f = [{ code: '2330', name: '台積電', sector: '半導體業', period: '2026-11', revenue_yi: 3000, yoy: 30, mom: 2, cum_yoy: 25, pe: 20, pb: 5.2, yield: 1.8, score: 80 }]; _x7.fErr = false; _x7.fvd = { TSE: '2026-12-04', OTC: null }; _x7.sel = '2330'; _x7.fm['2330'] = {};
    f7Draw(); o.f7ok = document.getElementById('f7-body').textContent + document.getElementById('f7-rules').textContent;
    _x6.c['/api/fundamentals_radar?kind=all'] = { rows: [], valuation_missing: true }; _x6.t['/api/fundamentals_radar?kind=all'] = Date.now();
    await f7Load(); o.f7vmT = _x6.t['/api/fundamentals_radar?kind=all'];
    _x6.c['/api/fundamentals_radar?kind=all'] = { rows: [], valuation_missing: false, valuation_stale_markets: ['TSE'] }; _x6.t['/api/fundamentals_radar?kind=all'] = Date.now();
    await f7Load(); o.f7stT = _x6.t['/api/fundamentals_radar?kind=all']; o.f7stS = (_x7.fvs || []).join();          // 第 5 輪：只有沿用舊值也不留瀏覽器快取
    _x6.c['/api/fundamentals_radar?kind=all'] = { rows: [], valuation_missing: true, valuation_missing_markets: ['TSE'], valuation_missing_fields: { pe: ['TSE'], yield_pct: ['TSE'], pb: [] } }; _x6.t['/api/fundamentals_radar?kind=all'] = Date.now();
    await f7Load(); o.f7pbOnly = ['yield', 'value', 'garp', 'growth'].map(k => k + ':' + f7Miss(k).join()).join('|');   // 經 f7Load 實際載入：上市只有淨值比
    _x7.f = [{ code: '2330', name: '台積電', sector: '半導體業', period: '2026-11', revenue_yi: 3000, yoy: 30, mom: 2, cum_yoy: 25, pe: 20, pb: 5.2, yield: 1.8, score: 80 }]; _x7.fErr = false;
    _x7.fvm = true; _x7.fp = 'value'; f7Draw(); o.f7vm = document.getElementById('f7-pr').textContent + document.getElementById('f7-body').textContent; _x7.fvm = false; _x7.fp = 'all';
    // 第 4 輪：逐欄位缺漏——上市只有淨值比（沒有殖利率），高殖利率顯示「—」、低估值照常計數
    _x7.f = [{ code: '2330', name: '台積電', sector: '半導體業', period: '2026-11', revenue_yi: 3000, yoy: 30, mom: 2, cum_yoy: 25, pe: 12, pb: 2, yield: null, score: 80 }];
    _x7.fvm = true; _x7.fvmk = ['TSE']; _x7.fvf = { pe: [], yield_pct: ['TSE'], pb: [] }; _x7.fvs = ['OTC'];
    _x7.fp = 'yield'; f7Draw(); o.f7fy = document.getElementById('f7-pr').textContent + '|' + document.getElementById('f7-rules').textContent + '|' + document.getElementById('f7-body').textContent;
    _x7.fp = 'value'; f7Draw(); o.f7fv = document.getElementById('f7-rules').textContent + '|' + document.getElementById('f7-body').textContent;
    _x7.fvm = false; _x7.fvmk = []; _x7.fvf = null; _x7.fvs = []; _x7.fp = 'all';
    // 每日報告：讀取失敗
    _x7.rep = { st: 0, rep: null }; _x7.rl = {}; r7Draw(); o.r7 = document.getElementById('r7-body').textContent;
    _x7.rep = { st: 200, rep: { ok: false, report: null, dates: [] } }; r7Draw(); o.r7none = document.getElementById('r7-body').textContent;
    _x7.rep = { st: 503, rep: { ok: false, load_failed: true, error: '報告暫時讀不到' } }; r7Draw(); o.r7db = document.getElementById('r7-body').textContent;
    _x7.rep = { st: 503, rep: { error: 'x' } }; r7Draw(); o.r7login = document.getElementById('r7-body').textContent;
    _x7.rep = { st: 503, rep: { error: '伺服器暫時無法處理，請稍後再試', code: 'report_unreadable' } }; r7Draw(); o.r7prot = document.getElementById('r7-body').textContent;
    _x7.rep = { st: 200, rep: { ok: false, report: null, dates: [], dates_load_failed: true } }; r7Draw(); o.r7dfail = document.getElementById('r7-body').textContent;
    // 回測：無法定義的指標顯示「—」
    _x7.cfg = {}; _x7.bt = {}; _x7.btT = '2330';
    _x7.full = { result: { total: 1, n_trades_total: 1, n_decided_total: 0, overall_win_rate: 0, avg_return_pct: 0, avg_sharpe: 0, n_sharpe_undefined: 1, by_direction_aggregate: {}, completed_at: '2026-12-06T00:00:00Z',
      leaderboard: [{ ticker: '9999.TW', n_trades: 0, n_wins: 0, n_losses: 0, win_rate: 0, return_pct: 0, sharpe: 0, max_drawdown: 0, grade: '差', undefined_metrics: ['sharpe', 'max_drawdown'] },
                    { ticker: '8888.TW', n_trades: 0, win_rate: 0, return_pct: 0, sharpe: 0, max_drawdown: 0, grade: '差' },
                    { ticker: '7777.TW', n_trades: 0, n_wins: 0, n_losses: 0, win_rate: 0, return_pct: 0, sharpe: 0, max_drawdown: -0.0, grade: '差', undefined_metrics: ['sharpe'] },
                    { ticker: '6666.TW', n_trades: 3, win_rate: 0, return_pct: 0, sharpe: 0.5, max_drawdown: -1, grade: '差' },
                    { ticker: '5555.TW', n_trades: 2, win_rate: 50, return_pct: 1, sharpe: 0.5, max_drawdown: -1, grade: '中' },
                    { ticker: '4444.TW', n_trades: 3, win_rate: 0, return_pct: -2, sharpe: -0.5, max_drawdown: -2, grade: '差' }],
      details: [{ ticker: '4444.TW', n_trades: 3, n_wins: 0, n_losses: 3 }] } };
    _x7.port = { result: { n_tickers: 1, n_days: 2, n_trades: 0, n_wins: 0, n_losses: 0, max_positions: 5, return_pct: 0, max_drawdown: 0, sharpe: 0, win_rate: 0, max_concurrent: 0, avg_concurrent: 0, max_portfolio_risk_pct: 15, by_direction: { buy: { n_trades: 0, n_wins: 0, n_losses: 0, win_rate: 0 }, sell: { n_trades: 2, n_wins: 1, n_losses: 1, win_rate: 50 } }, metrics_valid: false, undefined_metrics: ['sharpe', 'max_drawdown', 'calmar', 'annual_return'], completed_at: '2026-12-06T00:00:00Z' } };
    b7Draw(); const bb = document.getElementById('b7-body');
    const port = [...bb.querySelectorAll('section')].find(s => (s.querySelector('h2') || {}).textContent === '組合級回測（單一共享帳戶）');
    const full = [...bb.querySelectorAll('section')].find(s => (s.querySelector('h2') || {}).textContent === 'TW50 全市場回測');
    o.portStats = [...port.querySelectorAll('.o-stat')].slice(0, 4).map(x => x.textContent);
    o.lbRow = [...full.querySelectorAll('tbody tr')][0] ? [...[...full.querySelectorAll('tbody tr')].find(t => t.textContent.includes('9999')).querySelectorAll('td')].map(x => x.textContent) : [];
    o.lbOld = [...[...full.querySelectorAll('tbody tr')].find(t => t.textContent.includes('8888')).querySelectorAll('td')].map(x => x.textContent);
    o.portAll = port.textContent;
    o.lbNew0 = [...[...full.querySelectorAll('tbody tr')].find(t => t.textContent.includes('7777')).querySelectorAll('td')].map(x => x.textContent);
    o.fullStats = [...full.querySelectorAll('.o-stat')].slice(0, 4).map(x => x.textContent);
    o.fullTxt = full.textContent;
    o.lbOldZero = [...[...full.querySelectorAll('tbody tr')].find(t => t.textContent.includes('6666')).querySelectorAll('td')].map(x => x.textContent);
    o.lbOldDet = [...[...full.querySelectorAll('tbody tr')].find(t => t.textContent.includes('4444')).querySelectorAll('td')].map(x => x.textContent);
    o.lbOldHalf = [...[...full.querySelectorAll('tbody tr')].find(t => t.textContent.includes('5555')).querySelectorAll('td')].map(x => x.textContent);
    _x7.full.result = Object.assign({}, _x7.full.result, { n_decided_total: undefined, n_trades_total: 5, overall_win_rate: 0, avg_sharpe: null, avg_sharpe_basis: 'defined_only' });
    _x7.full.result.leaderboard = _x7.full.result.leaderboard.filter(x => x.n_wins == null);
    b7Draw(); const full2 = [...document.getElementById('b7-body').querySelectorAll('section')].find(s => (s.querySelector('h2') || {}).textContent === 'TW50 全市場回測');
    o.fullStats2 = [...full2.querySelectorAll('.o-stat')].slice(0, 4).map(x => x.textContent);
    // 均線：區間內缺月 → null；52 週高低：歷史不足 → 不計算
    const ser = []; let d = new Date('2025-11-03T00:00:00Z'), c = 100; while (d <= new Date('2026-12-04T00:00:00Z')) { if (d.getUTCDay() % 6) ser.push({ d: d.toISOString().slice(0, 10), o: c, h: c + 1, l: c - 1, c: c += 0.1 }); d.setUTCDate(d.getUTCDate() + 1); }
    o.ma5 = e6Ma({ series: ser, missing_months: [] }, 5); o.ma240 = e6Ma({ series: ser, missing_months: [] }, 240);
    o.ma240miss = e6Ma({ series: ser, missing_months: ['2026-03'] }, 240); o.ma5miss = e6Ma({ series: ser, missing_months: ['2026-03'] }, 5);
    o.wk = m6Wk52({ series: ser, missing_months: [] }, ser[ser.length - 1]);
    o.wkShort = m6Wk52({ series: ser.slice(-100), missing_months: [] }, ser[ser.length - 1]);
    o.wkMiss = m6Wk52({ series: ser, missing_months: ['2026-05'] }, ser[ser.length - 1]);
    o.margin = m6Margin({ balance: 345678901, chg_pct: 0.42, date: '20261204' }); o.marginNone = m6Margin({ balance: null, chg_pct: null });
    return o;
  });
  out.pageErrors = errs;
  console.log(JSON.stringify(out));
  await b.close();
})().catch(e => { console.error(e); process.exit(1); });
"""


@pytest.mark.skipif(not _have_playwright(), reason="需要 node＋playwright")
def test_pages_behaviour_in_browser(server):
    r = _node(JS, server)
    assert r.returncode == 0, r.stderr[-3000:]
    o = json.loads(r.stdout.strip().splitlines()[-1])
    assert not o["pageErrors"], o["pageErrors"]
    assert o["first"] == {"v": 1} and o["second"] == {"v": 1} and o["third"] is None
    assert "甲：沿用" in o["note"] and "載入的資料" in o["note"] and "乙：讀取失敗" in o["note"] and "丙" not in o["note"]
    assert o["noteAfter"] == ""                                                   # 再次成功就不再標示
    assert "丁：讀取失敗" in o["okFalse"]
    assert "甲業" in o["ifs"] and "丙業" in o["ifs"] and "乙業" not in o["ifs"]       # 0 不列入淨買／淨賣
    assert "中間缺 1 天" in o["ifsMeta"] and "缺" not in o["ifsMetaOk"] and "近 2 個交易日" in o["ifsMetaOk"]
    assert "FinMind" in o["k6fm"]
    assert "資料庫已存" in o["k6db"] and "沿用已存的較早資料" in o["k6db"] and "證交所三大法人買賣超" not in o["k6db"], o["k6db"]
    assert "證交所" in o["k6tw"] and "證交所" not in o["k6unk"] and "來源 —" in o["k6unk"]           # 來源不明不標成證交所
    assert o["okfCached"] is False and o["okfKeep"] == {"v": 1} and "甲：沿用" in o["okfKeepNote"]
    assert "12/04 法人資料尚未入庫" in o["ifsLate"] and "12/02 為 FinMind 轉載備援" in o["ifsLate"]
    assert "自營商（張）" in o["k6"] and "+15" in o["k6"] and "自營商＝三大法人合計−外資−投信" in o["k6"] and "12/04" in o["k6"]
    assert "排行資料讀取失敗" in o["k6fail"] and "<b>沒有符合條件的股票</b>" not in o["k6fail"]
    assert "自營商排行暫時沒有資料" in o["dmAll"]                                       # 全市場：缺明細
    assert "自營商排行暫時沒有資料" not in o["dmOtherSec"] and "沒有符合條件" in o["dmOtherSec"]   # 缺的股票不在這個產業
    assert "自營商排行暫時沒有資料" in o["dmSameSec"]
    assert "自營商排行暫時沒有資料" not in o["dmMineOut"] and "自營商排行暫時沒有資料" in o["dmMineIn"]
    assert "台泥" in o["dmPartial"] and "名單可能不完整" in o["dmPartial"], o["dmPartial"][:300]
    assert "台泥" in o["dmPartialOut"] and "名單可能不完整" not in o["dmPartialOut"]               # 缺明細的股票不在篩選範圍內
    assert "只有上市資料" in o["dmOtc"] and "自營商排行暫時沒有資料" not in o["dmOtc"]      # 上櫃說明優先
    assert "上市估值這次沒更新，沿用較早的資料" in o.get("raceStale", ""), o.get("raceStale")
    assert o.get("raceRan") and "單月年增 ≥ 20%" in o["raceDesc"] and "上市估值暫時讀不到" not in o["raceDesc"], o.get("raceDesc")
    assert "環球晶" not in o["raceBody"]                                                 # 舊請求不蓋掉目前頁籤的表格
    assert "基本面資料讀取失敗" in o["f7"] and "<b>沒有符合條件的股票</b>" not in o["f7"]
    assert "0 檔" not in o["f7pr"] and "— 檔" in o["f7pr"]                         # 讀取失敗不顯示「0 檔」
    assert "淨值比" in o["f7ok"] and "5.20" in o["f7ok"] and "上市 12/04・上櫃 —" in o["f7ok"]
    assert "報告讀取失敗" in o["r7"] and "還沒有產生" not in o["r7"]
    assert "報告讀取失敗" not in o["r7none"]                                       # 真的沒有報告時維持原本說法
    assert "報告讀取失敗" in o["r7db"]                                             # 資料庫讀不到（503＋load_failed）
    assert "報告讀取失敗" in o["r7prot"]                                           # 正式環境經保護層改寫後只剩 code
    assert "報告讀取失敗" not in o["r7login"] and "本機" not in o["r7login"]        # 不對會員透露部署細節
    assert "其他日期的清單這次讀不到" in o["r7dfail"]
    assert "只有上市資料" in o["k6failOtc"] and "排行資料讀取失敗" not in o["k6failOtc"] and "部分資料這次讀取失敗" in o["k6failOtc"], o["k6failOtc"]
    assert o["f7stT"] == 0 and o["f7stS"] == "TSE"
    assert o["f7pbOnly"] == "yield:TSE|value:TSE|garp:TSE|growth:", o["f7pbOnly"]
    assert o["f7vmT"] == 0                                                         # 估值缺漏的結果不在瀏覽器快取
    assert "估值資料暫時讀不到" in o["f7vm"] and "低估值— 檔" in o["f7vm"], o["f7vm"][:300]
    fy_pr, fy_rules, fy_body = o["f7fy"].split("|", 2)
    assert "高殖利率— 檔" in fy_pr and "低估值1 檔" in fy_pr, fy_pr      # 逐欄位判斷
    assert "符合 — 檔" in fy_rules and "上市估值暫時讀不到，名單只含上櫃公司" in fy_rules, fy_rules
    assert "上櫃估值這次沒更新，沿用較早的資料" in fy_rules and "估值資料暫時讀不到" in fy_body and "不代表沒有符合條件" in fy_body
    assert "符合 1 檔" in o["f7fv"] and "估值暫時讀不到" not in o["f7fv"], o["f7fv"][:300]                          # 低估值只要本益比，上市有
    assert o["portStats"][1].endswith("—") and o["portStats"][2].endswith("—") and o["portStats"][3].endswith("—"), o["portStats"]
    assert o["lbRow"][2] == "—" and o["lbRow"][4] == "—" and o["lbRow"][5] == "—" and o["lbRow"][6] == "—", o["lbRow"]
    assert "以 0 計入平均" in o["fullTxt"]                                  # 舊版結果（沒有 metrics_basis）註明舊口徑
    assert o["lbOld"][2] == "—" and o["lbOld"][4] == "—" and o["lbOld"][5] == "—", o["lbOld"]   # 舊存檔沒有 undefined_metrics
    assert "— / 50.0%" in o["portAll"]
    assert o["lbOldDet"][2] == "0.0%", o["lbOldDet"]                                  # details 有勝負筆數：真的 0% 照實顯示
    assert o["lbOldZero"][2] == "—" and o["lbOldHalf"][2] == "50.0%", (o["lbOldZero"], o["lbOldHalf"])   # 舊存檔勝率 0 無法分辨 → 「—」
    assert o["fullStats2"][0].endswith("—") and o["fullStats2"][2].endswith("—"), o["fullStats2"]       # 舊結果整體勝率 0、平均夏普 null → 「—」
    assert o["lbNew0"][4] == "—" and o["lbNew0"][5] == "—", o["lbNew0"]                      # 零交易：回撤也顯示「—」
    assert o["fullStats"][0].endswith("—") and o["fullStats"][3].endswith("— / —"), o["fullStats"]                                                         # 做多沒有交易 → 勝率「—」
    assert o["ma5"] and o["ma240"] and o["ma240miss"] is None and o["ma5miss"] is not None
    assert "52 週最高" in o["wk"] and "不計算" not in o["wk"]
    assert "2025/12/" in o["wk"], o["wk"]                                          # 跨年的高低點日期加上年份
    assert "日線歷史不滿 52 週" in o["wkShort"] and "2026-05 官方資料暫缺" in o["wkMiss"]
    assert "3,456.8 億" in o["margin"] and "+0.42%" in o["margin"] and o["marginNone"].count("—") == 2


def test_report_unreadable_code_survives_protect_5xx_rewrite():
    """UI5 審查 12/06 #1：正式環境的保護層會改寫 5xx 內容；report_unreadable 代碼要留下，前端才能顯示「報告讀取失敗」。"""
    import protect
    from flask import jsonify
    with A.app.test_request_context("/api/report/postmarket"):
        resp = jsonify({"ok": False, "load_failed": True, "code": "report_unreadable", "error": "報告暫時讀不到"})
        resp.status_code = 503
        out = protect.after(resp)
        body = out.get_json()
    assert out.status_code == 503 and body.get("code") == "report_unreadable" and "報告暫時讀不到" not in json.dumps(body, ensure_ascii=False)


def test_inst_rank_unknown_source_not_labelled_t86(monkeypatch):
    """UI5 合併審查（Codex 12/06）：來源不明時 source_kind 為 None，不預設成證交所 T86。"""
    import data_fetcher, stock_universe
    flow = {"2330": {"name": "台積電", "foreign_net": 1, "trust_net": 1, "total_net": 3, "dealer_net": 1}}
    monkeypatch.setattr(data_fetcher, "inst_status", lambda: {})
    monkeypatch.setattr(stock_universe, "build_live_universe", lambda *a, **k: [{"code": "2330", "close": 1000}])
    out = A._inst_rank_compute(flow, {"date": "20261204", "stale": False, "source": None})
    assert out["source_kind"] is None and "T86" not in out["source"] and out["source"].startswith("—")
    # 這一份沒帶日期，而最近一次抓取狀態是另一份 T86 資料：仍不得冠到這一份上
    monkeypatch.setattr(data_fetcher, "inst_status", lambda: {"date": "20261204", "source": "twse_t86"})
    out = A._inst_rank_compute(flow, {})
    assert out["source_kind"] is None and out["date"] is None and out["_meta_ok"] is False


# ── UI5 合併審查（12/06 Codex＋Claude 複審）──
def test_radar_one_market_valuation_missing_marked_and_not_cached(monkeypatch):
    import fundamentals as fd
    _reset_ui5_caches()
    rev = {"1101": {"name": "x", "sector_name": "水泥", "period": "11411", "yoy_pct": 30, "cum_yoy_pct": 20,
                    "mom_pct": 2, "revenue": 500000, "revenue_ly": 300000}}
    only_otc = {"6488": {"pe": 10.0, "yield_pct": 3.0, "source": "tpex_openapi", "date": "2026-12-04"}}   # 證交所整批抓不到
    monkeypatch.setattr(fd, "fetch_monthly_revenue_map", lambda: rev)
    monkeypatch.setattr(fd, "fetch_valuation_map", lambda: only_otc)
    monkeypatch.setattr(fd, "fetch_valuation_map_status", lambda: (only_otc, []))
    from state_store import store as _st
    monkeypatch.setattr(_st, "get_recent_signals", lambda limit=60, days_back=7: [])
    c = A.app.test_client()
    r = c.get("/api/fundamentals_radar?kind=all")
    j = r.get_json()
    assert r.status_code == 200 and j["valuation_missing"] is True and j["valuation_missing_markets"] == ["TSE"]
    assert "all" not in A._RADAR_CACHE                                         # 伺服器端不快取
    r2 = c.get("/api/fundamentals_radar?kind=all")
    assert r2.headers.get("X-Cache") != "HIT"                                  # 保護層共用快取也不留
    r = c.get("/api/fundamentals_radar?kind=bogus")
    assert r.status_code == 400 and r.get_json()["valid_kinds"] == ["accel", "all", "growth", "value"]


def test_inst_rank_cache_keyed_by_meta_and_unknown_date_hides_source(monkeypatch):
    import data_fetcher, stock_universe
    _reset_ui5_caches()
    data = {"2330": {"name": "台積電", "foreign_net": 1, "trust_net": 1, "total_net": 3}}
    meta = {"v": {"date": None, "stale": False, "source": "twse_t86"}}
    monkeypatch.setattr(data_fetcher, "fetch_institutional_flow_info", lambda: (data, dict(meta["v"])))
    monkeypatch.setattr(stock_universe, "build_live_universe", lambda *a, **k: [
        {"code": "2330", "name": "台積電", "close": 1000, "change_pct": 1.0, "quote_date": "2026-12-04"}])

    def get():
        with A.app.test_request_context("/api/market/inst-rank"):
            return A.api_market_inst_rank().get_json()
    d = get()
    assert d["date"] is None and d["source"].startswith("—") and d["source_kind"] is None   # 日期不明：來源也不寫證交所
    assert A._INST_RANK_CACHE["v"] is None
    meta["v"] = {"date": "20261204", "stale": False, "source": "twse_t86"}
    assert get()["source_kind"] == "twse_t86"
    meta["v"] = {"date": "20261203", "stale": True, "source": "db"}               # 同一份資料物件、標示不同：不得命中舊快取
    d = get()
    assert d["source_kind"] == "db" and d["stale"] is True and d["date"] == "20261203"
    assert d["dealer_missing"] is True and d["dealer_buy"] == [] and d["dealer_sell"] == []    # 資料庫備援沒有自營商欄位


# ── UI5 第 2 輪審查（12/06 Codex）──
def test_inst_fm_without_dealer_rows_gives_none_not_zero(monkeypatch):
    import data_fetcher, finmind_data, stock_universe
    monkeypatch.setattr(stock_universe, "_get_raw_universe", lambda: {"stocks": [
        {"code": "2330", "name": "台積電", "market": "TSE"}, {"code": "2317", "name": "鴻海", "market": "TSE"}]})
    rows = [{"stock_id": "2330", "date": "2026-12-04", "name": "Foreign_Investor", "buy": 5000, "sell": 1000},
            {"stock_id": "2330", "date": "2026-12-04", "name": "Investment_Trust", "buy": 2000, "sell": 0},
            {"stock_id": "2317", "date": "2026-12-04", "name": "Foreign_Investor", "buy": 3000, "sell": 0},
            {"stock_id": "2317", "date": "2026-12-04", "name": "Investment_Trust", "buy": 0, "sell": 1000},
            {"stock_id": "2317", "date": "2026-12-04", "name": "Dealer_self", "buy": 2000, "sell": 0},
            {"stock_id": "2317", "date": "2026-12-04", "name": "Dealer_Hedging", "buy": 0, "sell": 1000}]
    monkeypatch.setattr(finmind_data, "fm_get", lambda *a, **k: {"ok": True, "rows": rows})
    res, st = data_fetcher._inst_fm("20261204")
    assert st == "ok"
    assert res["2330"]["dealer_net"] is None and res["2330"]["total_net"] == 6     # 沒有自營商類別：None，不是 0
    assert res["2317"]["dealer_net"] == 1                                           # 有自營商類別：照算


def test_inst_rank_unknown_meta_not_in_shared_cache(monkeypatch):
    import data_fetcher, stock_universe
    _reset_ui5_caches()
    data = {"2330": {"name": "台積電", "foreign_net": 1, "trust_net": 1, "total_net": 3, "dealer_net": 1}}
    monkeypatch.setattr(data_fetcher, "fetch_institutional_flow_info",
                        lambda: (data, {"date": None, "stale": False, "source": "twse_t86"}))
    monkeypatch.setattr(stock_universe, "build_live_universe", lambda *a, **k: [
        {"code": "2330", "name": "台積電", "close": 1000, "change_pct": 1.0, "quote_date": "2026-12-04"}])
    c = A.app.test_client()
    r1 = c.get("/api/market/inst-rank")
    r2 = c.get("/api/market/inst-rank")
    assert r1.status_code == 200 and r1.get_json()["date"] is None
    assert r2.headers.get("X-Cache") != "HIT"                                 # 日期不明的結果：保護層共用快取也不留


def test_radar_value_rows_all_blank_count_as_missing_and_empty_reason(monkeypatch):
    import fundamentals as fd
    _reset_ui5_caches()
    rev = {"1101": {"name": "x", "sector_name": "水泥", "period": "11411", "yoy_pct": 30, "cum_yoy_pct": 20,
                    "mom_pct": 2, "revenue": 500000, "revenue_ly": 300000}}
    # 上市的列都在，但本益比、殖利率、淨值比全是空值：算整批缺漏
    val = {"1101": {"pe": None, "yield_pct": None, "pb": None, "source": "twse_web", "date": "2026-12-04"},
           "6488": {"pe": 30.0, "yield_pct": 1.0, "pb": 2.0, "source": "tpex_openapi", "date": "2026-12-04"}}
    monkeypatch.setattr(fd, "fetch_monthly_revenue_map", lambda: rev)
    monkeypatch.setattr(fd, "fetch_valuation_map", lambda: val)
    monkeypatch.setattr(fd, "fetch_valuation_map_status", lambda: (val, []))
    from state_store import store as _st
    monkeypatch.setattr(_st, "get_recent_signals", lambda limit=60, days_back=7: [])
    c = A.app.test_client()
    j = c.get("/api/fundamentals_radar?kind=value").get_json()
    assert j["valuation_missing_markets"] == ["TSE"] and j["valuation_missing"] is True
    assert j["empty"] is True and j["empty_reason"] == "no_valuation_data"   # 只剩一個市場有估值：不說成「沒有符合」
    val["1101"].update(pe=40.0, yield_pct=1.0)                                 # 上市有估值、真的沒有符合
    _reset_ui5_caches()
    j = c.get("/api/fundamentals_radar?kind=value&_=2").get_json()
    assert j["valuation_missing"] is False and j["empty_reason"] == "no_match"


def test_round2_frontend_wiring():
    js = open(os.path.join(ROOT, "templates", "dashboard", "34-radar-market.js"), encoding="utf-8").read()
    i_otc = js.index("instOnly&&_x6.kmk==='OTC'?v5Empty(")
    i_dm = js.index("kd.dealer_missing&&x6DealerGapInView(kd)?v5Empty(")
    assert i_otc < i_dm                                                        # 上櫃說明優先於自營商缺漏說明
    assert "部分或全部股票沒有自營商明細" in js and "_x7.fvmk=" in js
    m = open(os.path.join(ROOT, "templates", "dashboard", "38-misc-fundamentals.js"), encoding="utf-8").read()
    assert "d.empty_reason==='no_valuation_data'" in m
    assert "部分或全部股票沒有自營商明細" in HTML and "d.empty_reason==='no_valuation_data'" in HTML


# ── UI5 第 3 輪審查（12/06 Codex）──
def test_inst_fm_foreign_dealer_only_counts_as_dealer(monkeypatch):
    import data_fetcher, finmind_data, stock_universe
    monkeypatch.setattr(stock_universe, "_get_raw_universe", lambda: {"stocks": [{"code": "2330", "name": "台積電", "market": "TSE"}]})
    rows = [{"stock_id": "2330", "date": "2026-12-04", "name": "Foreign_Investor", "buy": 1000, "sell": 0},
            {"stock_id": "2330", "date": "2026-12-04", "name": "Investment_Trust", "buy": 2000, "sell": 0},
            {"stock_id": "2330", "date": "2026-12-04", "name": "Foreign_Dealer_Self", "buy": 4000, "sell": 0}]
    monkeypatch.setattr(finmind_data, "fm_get", lambda *a, **k: {"ok": True, "rows": rows})
    res, st = data_fetcher._inst_fm("20261204")
    assert st == "ok" and res["2330"]["dealer_net"] == 4 and res["2330"]["total_net"] == 7
    rows[2] = {"stock_id": "2330", "date": "2026-12-04", "name": "Dealer_self", "buy": 500, "sell": 500}   # 有明細、淨額 0
    res, _ = data_fetcher._inst_fm("20261204")
    assert res["2330"]["dealer_net"] == 0


def test_inst_rank_dealer_missing_codes_with_sector(monkeypatch):
    import stock_universe
    flow = {"2330": {"name": "台積電", "foreign_net": 1, "trust_net": 1, "total_net": 3, "dealer_net": 1},
            "1101": {"name": "台泥", "foreign_net": 1, "trust_net": 1, "total_net": 2}}
    monkeypatch.setattr(stock_universe, "build_live_universe", lambda *a, **k: [
        {"code": "2330", "close": 1000, "sector": "半導體業"}, {"code": "1101", "close": 40, "sector": "水泥工業"}])
    out = A._inst_rank_compute(flow, {"date": "20261204", "source": "twse_t86"})
    assert out["dealer_missing"] is True and out["dealer_missing_codes"] == {"1101": "水泥工業"}


def test_valuation_missing_markets_validity_and_need():
    val = {"1": {"pb": 0.0, "pe": None, "yield_pct": None, "source": "twse_openapi"},     # PB=0 不算有效
           "2": {"pe": 30.0, "yield_pct": 1.0, "pb": 2.0, "source": "tpex_openapi"}}
    assert A._valuation_missing_markets(val) == ["TSE"]
    val["1"] = {"pb": 2.0, "pe": None, "yield_pct": None, "source": "twse_web"}          # 只有 PB
    assert A._valuation_missing_markets(val) == []
    assert A._valuation_missing_markets(val, need=("pe", "yield_pct")) == ["TSE"]          # 低估值榜要同一檔有 PE 和殖利率
    val["1"] = {"pb": None, "pe": 12.0, "yield_pct": 0.0, "source": "twse_web"}          # 殖利率 0＝未配息，有效
    assert A._valuation_missing_markets(val, need=("pe", "yield_pct")) == []


def test_radar_value_pb_only_market_reports_no_valuation_data(monkeypatch):
    import fundamentals as fd
    _reset_ui5_caches()
    rev = {"1101": {"name": "x", "sector_name": "水泥", "period": "11411", "yoy_pct": 30, "cum_yoy_pct": 20,
                    "mom_pct": 2, "revenue": 500000, "revenue_ly": 300000}}
    val = {"1101": {"pe": None, "yield_pct": None, "pb": 2.0, "source": "twse_web", "date": "2026-12-04"},
           "6488": {"pe": 30.0, "yield_pct": 1.0, "pb": 2.0, "source": "tpex_openapi", "date": "2026-12-04"}}
    monkeypatch.setattr(fd, "fetch_monthly_revenue_map", lambda: rev)
    monkeypatch.setattr(fd, "fetch_valuation_map", lambda: val)
    monkeypatch.setattr(fd, "fetch_valuation_map_status", lambda: (val, []))
    from state_store import store as _st
    monkeypatch.setattr(_st, "get_recent_signals", lambda limit=60, days_back=7: [])
    j = A.app.test_client().get("/api/fundamentals_radar?kind=value").get_json()
    assert j["valuation_missing_markets"] == ["TSE"] and j["empty_reason"] == "no_valuation_data"


def test_valuation_fetch_all_blank_web_falls_back_and_marks_failed(monkeypatch):
    import fundamentals as fd
    monkeypatch.setattr(fd, "_cache", {k: v for k, v in fd._cache.items() if k != "valuation_map"})   # 換一份新的快取：測試寫進去的假估值不會留給後面的測試（複審 LOW-1）
    monkeypatch.setattr(fd, "_fetch_twse_valuation_web", lambda: {"1101": {"pe": None, "yield_pct": None, "pb": None, "source": "twse_web"}})
    called = []
    monkeypatch.setattr(fd, "_fetch_twse_valuation", lambda: called.append(1) or {})
    monkeypatch.setattr(fd, "_fetch_tpex_valuation", lambda: {"6488": {"pe": 30.0, "yield_pct": 1.0, "pb": 2.0, "source": "tpex_openapi"}})
    data, failed = fd.fetch_valuation_map_status()
    assert called == [1] and failed == ["上市"] and "1101" not in data                     # 全空批次改走 OpenAPI，仍空就算失敗（短 TTL 重試）


# ---- UI5 第 4 輪（Codex＋Claude 複審）----

def test_valuation_value_ok_shared_rule():
    import fundamentals as fd
    ok = fd.valuation_value_ok
    assert ok("pe", 12.0) and ok("pe", "12.3") and ok("pb", 0.5) and ok("yield_pct", 0) and ok("yield_pct", 0.0)
    assert not ok("pe", 0) and not ok("pe", -3) and not ok("pb", 0) and not ok("yield_pct", -1)
    assert not ok("pe", float("nan")) and not ok("yield_pct", float("inf")) and not ok("pe", None) and not ok("pe", "-")
    assert not ok("pe", True) and not ok("pe", "abc")
    assert ok("yield_pct", 15.0, yield_cap=15) and not ok("yield_pct", 16.0, yield_cap=15)
    blank = {"1": {"pe": None, "pb": None, "yield_pct": -1.0}, "2": {"pe": float("nan"), "yield_pct": None}}
    assert not fd._valuation_has_values(blank)
    assert not fd._valuation_has_values({"1": {"pe": None, "yield_pct": None, "pb": 6.1}})      # 只有淨值比
    assert not fd._valuation_has_values({"1": {"pe": 0, "yield_pct": 3.0, "pb": 6.1}})          # 本益比整欄無效
    assert fd._valuation_has_values({"1": {"pe": 12.0, "yield_pct": None}})                       # 殖利率整欄空由雷達逐欄位標示


def test_valuation_web_pb_only_uses_openapi(monkeypatch):
    import fundamentals as fd
    monkeypatch.setattr(fd, "_cache", {k: v for k, v in fd._cache.items() if k != "valuation_map"})
    monkeypatch.setattr(fd, "_fetch_twse_valuation_web", lambda: {"2330": {"pe": None, "yield_pct": None, "pb": 6.1, "source": "twse_web"}})
    monkeypatch.setattr(fd, "_fetch_twse_valuation", lambda: {"2330": {"pe": 20.0, "yield_pct": 1.8, "pb": 6.0, "source": "twse_openapi"}})
    monkeypatch.setattr(fd, "_fetch_tpex_valuation", lambda: {"6488": {"pe": 30.0, "yield_pct": 1.0, "pb": 2.0, "source": "tpex_openapi"}})
    data, failed = fd.fetch_valuation_map_status()
    assert failed == [] and data["2330"]["pe"] == 20.0 and data["2330"]["source"] == "twse_openapi"   # 不把上市整批當成虧損


def test_valuation_failed_market_keeps_old_then_adopts_new(monkeypatch):
    import fundamentals as fd
    import time as _t
    monkeypatch.setattr(fd, "_cache", {k: v for k, v in fd._cache.items() if k != "valuation_map"})
    tw = {"v": {"2330": {"pe": 20.0, "yield_pct": 1.8, "pb": 6.0, "source": "twse_web"}}}
    monkeypatch.setattr(fd, "_fetch_twse_valuation_web", lambda: tw["v"])
    monkeypatch.setattr(fd, "_fetch_twse_valuation", lambda: {})
    monkeypatch.setattr(fd, "_fetch_tpex_valuation", lambda: {"6488": {"pe": 30.0, "yield_pct": 1.0, "pb": 2.0, "source": "tpex_openapi"}})
    data, failed = fd.fetch_valuation_map_status()
    assert failed == [] and data["2330"]["pe"] == 20.0
    fd._cache["valuation_map"]["ts"] = 0                                        # 讓快取過期
    tw["v"] = {"2330": {"pe": None, "yield_pct": None, "pb": None, "source": "twse_web"}}
    data, failed = fd.fetch_valuation_map_status()
    ent = fd._cache["valuation_map"]
    ttl = fd._TTL_OVERRIDE.get("valuation_map", fd._CACHE_TTL_SEC)
    assert failed == ["上市"] and data["2330"]["pe"] == 20.0                     # 失敗：沿用上次的值
    assert _t.time() - ent["ts"] > ttl - fd._PARTIAL_RETRY_SEC - 5             # 短 TTL：約 2 分鐘後就重試
    ent["ts"] = 0
    tw["v"] = {"2330": {"pe": 21.0, "yield_pct": 1.7, "pb": 6.2, "source": "twse_web"}}
    data, failed = fd.fetch_valuation_map_status()
    assert failed == [] and data["2330"]["pe"] == 21.0                          # 恢復後採用新資料


def _radar_get(monkeypatch, rev, val, failed=(), kind="all", n=None):
    import fundamentals as fd
    from state_store import store as _st
    monkeypatch.setattr(fd, "fetch_monthly_revenue_map", lambda: rev)
    monkeypatch.setattr(fd, "fetch_valuation_map", lambda: val)
    monkeypatch.setattr(fd, "fetch_valuation_map_status", lambda: (val, list(failed)))

    def sigs(**k):
        if n is not None:
            n["sig"] += 1
        return []
    monkeypatch.setattr(_st, "get_recent_signals", sigs)
    return A.app.test_client().get(f"/api/fundamentals_radar?kind={kind}")


_REV1 = {"1101": {"name": "台泥", "sector_name": "水泥工業", "period": "2026-11", "yoy_pct": 30, "cum_yoy_pct": 20,
                  "mom_pct": 2, "revenue": 500000, "revenue_ly": 300000}}


def test_radar_all_reports_missing_fields_per_market(monkeypatch):
    _reset_ui5_caches()
    val = {"1101": {"pe": None, "yield_pct": None, "pb": 2.0, "source": "twse_web", "date": "2026-12-04"},
           "6488": {"pe": 30.0, "yield_pct": 1.0, "pb": 2.0, "source": "tpex_openapi", "date": "2026-12-04"}}
    n = {"sig": 0}
    j = _radar_get(monkeypatch, _REV1, val, n=n).get_json()
    assert j["valuation_missing_fields"] == {"pe": ["TSE"], "yield_pct": ["TSE"], "pb": []}
    assert j["valuation_missing"] is True and j["valuation_missing_markets"] == ["TSE"]
    _radar_get(monkeypatch, _REV1, val, n=n)
    assert n["sig"] == 2 and "all" not in A._RADAR_CACHE                      # 缺欄位的結果不快取
    val["1101"].update(pe=12.0)                                                # 上市有本益比、沒有殖利率
    _reset_ui5_caches()
    j = _radar_get(monkeypatch, _REV1, val).get_json()
    assert j["valuation_missing_fields"]["pe"] == [] and j["valuation_missing_fields"]["yield_pct"] == ["TSE"]


def test_radar_value_split_rows_and_anomaly_yield_count_as_missing(monkeypatch):
    _reset_ui5_caches()
    otc = {"6488": {"pe": 30.0, "yield_pct": 1.0, "pb": 2.0, "source": "tpex_openapi", "date": "2026-12-04"}}
    split = dict(otc, **{"1": {"pe": 12.0, "yield_pct": None, "source": "twse_web"}, "2": {"pe": None, "yield_pct": 5.0, "source": "twse_web"}})
    j = _radar_get(monkeypatch, _REV1, split, kind="value").get_json()
    assert j["valuation_missing_markets"] == ["TSE"] and j["empty_reason"] == "no_valuation_data"   # 不同列的欄位不能湊在一起
    _reset_ui5_caches()
    anom = dict(otc, **{"1101": {"pe": 12.0, "yield_pct": 16.0, "pb": 1.0, "source": "twse_web", "date": "2026-12-04"}})
    j = _radar_get(monkeypatch, _REV1, anom, kind="value").get_json()
    assert j["valuation_missing_markets"] == ["TSE"] and j["empty_reason"] == "no_valuation_data"   # 唯一一筆殖利率是異常值


def test_radar_nan_values_not_in_json(monkeypatch):
    _reset_ui5_caches()
    val = {"1101": {"pe": float("nan"), "yield_pct": float("inf"), "pb": 1.0, "source": "twse_web", "date": "2026-12-04"},
           "6488": {"pe": 30.0, "yield_pct": 1.0, "pb": 2.0, "source": "tpex_openapi", "date": "2026-12-04"}}
    r = _radar_get(monkeypatch, _REV1, val)
    body = r.get_data(as_text=True)
    assert r.status_code == 200 and "NaN" not in body and "Infinity" not in body
    row = [x for x in r.get_json()["rows"] if x["code"] == "1101"][0]
    assert row["pe"] is None and row["yield"] is None and row["yield_anomaly"] is False      # 無限大不能被標成異常高殖利率


def test_radar_stale_market_marked_and_not_cached(monkeypatch):
    _reset_ui5_caches()
    val = {"1101": {"pe": 12.0, "yield_pct": 5.0, "pb": 1.0, "source": "twse_web", "date": "2026-12-03"},
           "6488": {"pe": 30.0, "yield_pct": 1.0, "pb": 2.0, "source": "tpex_openapi", "date": "2026-12-04"}}
    n = {"sig": 0}
    r1 = _radar_get(monkeypatch, _REV1, val, failed=["上市"], n=n)
    r2 = _radar_get(monkeypatch, _REV1, val, failed=["上市"], n=n)
    j = r1.get_json()
    assert r1.status_code == 200 and r2.status_code == 200 and j["valuation_stale_markets"] == ["TSE"]
    assert j["valuation_missing"] is False and n["sig"] == 2 and r2.headers.get("X-Cache") != "HIT"   # 沿用舊值的結果不快取
    _reset_ui5_caches()
    _radar_get(monkeypatch, _REV1, val, n=n); r4 = _radar_get(monkeypatch, _REV1, val, n=n)
    assert n["sig"] == 3 and r4.get_json()["valuation_stale_markets"] == []                    # 完整資料照常命中快取


def test_inst_rank_meta_cases_recompute_or_hit(monkeypatch):
    import data_fetcher, stock_universe
    n = {"u": 0}

    def uni(*a, **k):
        n["u"] += 1
        return [{"code": "2330", "name": "台積電", "close": 1000, "change_pct": 1.0, "quote_date": "2026-12-04"}]
    data = {"2330": {"name": "台積電", "foreign_net": 1, "trust_net": 1, "total_net": 3, "dealer_net": 1}}
    monkeypatch.setattr(stock_universe, "build_live_universe", uni)
    c = A.app.test_client()
    for meta, expect_hit in (({"date": None, "stale": False, "source": "twse_t86"}, False),
                             ({"date": "2026-12-04", "stale": False, "source": None}, False),
                             ({"date": "2026-12-04", "stale": False, "source": "twse_t86"}, True)):
        _reset_ui5_caches(); n["u"] = 0
        monkeypatch.setattr(data_fetcher, "fetch_institutional_flow_info", lambda m=meta: (data, m))
        r1, r2 = c.get("/api/market/inst-rank"), c.get("/api/market/inst-rank")
        assert r1.status_code == 200 and r2.status_code == 200, meta
        assert n["u"] == (1 if expect_hit else 2), (meta, n)                    # 日期或來源不明：第二次重新計算


def test_r5_cold_start_failed_market_is_missing_not_stale(monkeypatch):
    """第 5 輪：抓取失敗但手上沒有舊值的市場，是缺漏不是沿用（兩位審查員都重現）。"""
    _reset_ui5_caches()
    val = {"6488": {"pe": 30.0, "yield_pct": 1.0, "pb": 2.0, "source": "tpex_openapi", "date": "2026-12-04"}}
    j = _radar_get(monkeypatch, _REV1, val, failed=["上市"]).get_json()
    assert j["valuation_stale_markets"] == [] and j["valuation_missing_markets"] == ["TSE"] and j["valuation_missing"] is True
    _reset_ui5_caches()
    val["1101"] = {"pe": 12.0, "yield_pct": 5.0, "pb": 1.0, "source": "twse_web", "date": "2026-12-03"}
    j = _radar_get(monkeypatch, _REV1, val, failed=["上市"]).get_json()
    assert j["valuation_stale_markets"] == ["TSE"]                             # 真的有舊值才標沿用


def test_r5_negative_yield_hidden_and_not_scored(monkeypatch):
    """第 5 輪 Codex：殖利率 -1 不顯示、不計入雷達分數（與沒有殖利率的同一檔分數相同）。"""
    otc = {"6488": {"pe": 30.0, "yield_pct": 1.0, "pb": 2.0, "source": "tpex_openapi", "date": "2026-12-04"}}
    _reset_ui5_caches()
    neg = dict(otc, **{"1101": {"pe": 12.0, "yield_pct": -1.0, "pb": 2.0, "source": "twse_web", "date": "2026-12-04"}})
    row = [x for x in _radar_get(monkeypatch, _REV1, neg).get_json()["rows"] if x["code"] == "1101"][0]
    _reset_ui5_caches()
    none = dict(otc, **{"1101": {"pe": 12.0, "yield_pct": None, "pb": 2.0, "source": "twse_web", "date": "2026-12-04"}})
    row0 = [x for x in _radar_get(monkeypatch, _REV1, none).get_json()["rows"] if x["code"] == "1101"][0]
    assert row["yield"] is None and row["score"] == row0["score"]
    _reset_ui5_caches()
    zero = dict(otc, **{"1101": {"pe": 12.0, "yield_pct": 0.0, "pb": 2.0, "source": "twse_web", "date": "2026-12-04"}})
    rowz = [x for x in _radar_get(monkeypatch, _REV1, zero).get_json()["rows"] if x["code"] == "1101"][0]
    assert rowz["yield"] == 0.0                                                # 0＝未配息，照實顯示


def test_r5_all_yield_missing_only_marks_missing_and_not_cached(monkeypatch):
    """第 5 輪 Claude 複審 M3／M4：上市只缺殖利率（或殖利率全是異常值）也算缺漏，結果不快取。"""
    otc = {"6488": {"pe": 30.0, "yield_pct": 1.0, "pb": 2.0, "source": "tpex_openapi", "date": "2026-12-04"}}
    for y in (None, 16.0):
        _reset_ui5_caches()
        val = dict(otc, **{"1101": {"pe": 12.0, "yield_pct": y, "pb": 2.0, "source": "twse_web", "date": "2026-12-04"}})
        n = {"sig": 0}
        r1 = _radar_get(monkeypatch, _REV1, val, n=n)
        r2 = _radar_get(monkeypatch, _REV1, val, n=n)
        j = r1.get_json()
        assert r1.status_code == 200 and r2.status_code == 200
        assert j["valuation_missing_fields"]["yield_pct"] == ["TSE"] and j["valuation_missing"] is True
        assert n["sig"] == 2 and "all" not in A._RADAR_CACHE


def test_r5_frontend_stale_note_in_old_radar():
    import pathlib
    src = pathlib.Path("templates/dashboard/38-misc-fundamentals.js").read_text(encoding="utf-8")
    assert "valuation_stale_markets" in src and "沿用較早的資料" in src


def test_r5_health_warns_when_valuation_market_failed(monkeypatch):
    """第 5、6 輪：估值某市場抓壞（沿用舊值或缺漏）時健檢給 warn；兩個市場都抓不到、表是空的也要列出市場。"""
    import fundamentals as fd
    import health
    monkeypatch.setattr(fd, "_cache", {k: v for k, v in fd._cache.items() if k != "valuation_map"})
    monkeypatch.setattr(fd, "fetch_monthly_revenue_map", lambda: {str(i): {"period": "2026-10"} for i in range(1600)})
    monkeypatch.setattr(fd, "material_news_fetch_ok", lambda: True)
    monkeypatch.setattr(fd, "fetch_material_news_risk_map", lambda: {})
    big = {str(1000 + i): {"pe": 10.0, "yield_pct": 2.0, "pb": 1.0, "source": "tpex_openapi"} for i in range(1600)}
    monkeypatch.setattr(fd, "_fetch_twse_valuation_web", lambda: {})
    monkeypatch.setattr(fd, "_fetch_twse_valuation", lambda: {})
    monkeypatch.setattr(fd, "_fetch_tpex_valuation", lambda: big)

    def item():
        return [i for i in health.check_fundamentals() if i["name"] == "本益比／淨值比／殖利率"][0]
    it = item()
    assert it["status"] == "warn" and "上市" in it["detail"] and "沿用較早的資料或缺漏" in it["detail"]
    monkeypatch.setattr(fd, "_cache", {k: v for k, v in fd._cache.items() if k != "valuation_map"})
    monkeypatch.setattr(fd, "_fetch_tpex_valuation", lambda: {})
    it = item()                                                                  # 冷啟動兩個市場都抓不到：表是空的
    assert it["status"] == "warn" and "上市" in it["detail"] and "上櫃" in it["detail"], it
    monkeypatch.setattr(fd, "fetch_valuation_map_status", lambda: (big, []))
    assert item()["status"] == "ok"


def test_r6_radar_never_uses_shared_cache_and_recomputes_on_new_table(monkeypatch):
    """第 6 輪 Codex：保護層 300 秒共用快取不比對底層資料，雷達一律不進共用快取；底層表換新立刻重算。"""
    _reset_ui5_caches()
    val = {"1101": {"pe": 12.0, "yield_pct": 5.0, "pb": 1.0, "source": "twse_web", "date": "2026-12-04"},
           "6488": {"pe": 30.0, "yield_pct": 1.0, "pb": 2.0, "source": "tpex_openapi", "date": "2026-12-04"}}
    n = {"sig": 0}
    r1 = _radar_get(monkeypatch, _REV1, val, n=n)
    r2 = _radar_get(monkeypatch, _REV1, val, n=n)
    assert n["sig"] == 1 and r2.headers.get("X-Cache") != "HIT"                 # 本端點自己的快取命中，不是保護層
    val2 = dict(val)
    r3 = _radar_get(monkeypatch, _REV1, val2, failed=["上市"], n=n)
    assert n["sig"] == 2 and r3.get_json()["valuation_stale_markets"] == ["TSE"] and r3.headers.get("X-Cache") != "HIT"
    import inspect
    src = inspect.getsource(A.api_fundamentals_radar)
    assert src.index("protect.skip_shared_cache()") < src.index("fetch_valuation_map_status()")


def test_r6_sidebar_pe_and_yield_anomaly():
    import pathlib
    js = pathlib.Path("templates/dashboard/34-radar-market.js").read_text(encoding="utf-8")
    assert "r.pe>0&&r.pe<=15?80:r.pe>0?40:null" in js  # 12/06：缺本益比不當 0 分
    assert "本益比<b>${r.pe>0?" in js
    assert "殖利率<b>${r.yield!=null?(r.yield_anomaly?" in js
