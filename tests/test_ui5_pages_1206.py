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
def test_inst_rank_dealer_and_total_lists_cached(monkeypatch):
    import data_fetcher, stock_universe
    calls = {"n": 0}

    def flow():
        calls["n"] += 1
        return {"2330": {"name": "台積電", "foreign_net": 100, "trust_net": 5, "total_net": 120},
                "2317": {"name": "鴻海", "foreign_net": -50, "trust_net": -5, "total_net": -80},
                "0050": {"name": "元大台灣50", "foreign_net": 9, "trust_net": 9, "total_net": 99}}
    monkeypatch.setattr(data_fetcher, "fetch_institutional_flow", flow)
    monkeypatch.setattr(data_fetcher, "inst_status", lambda: {"date": "20261204"})
    monkeypatch.setattr(stock_universe, "build_live_universe", lambda: [
        {"code": "2330", "name": "台積電", "close": 1000, "change_pct": 1.0, "quote_date": "2026-12-04"},
        {"code": "2317", "name": "鴻海", "close": 200, "change_pct": -1.0, "quote_date": "2026-12-04"},
        {"code": "0050", "name": "元大台灣50", "close": 60, "change_pct": 0.1, "is_etf": True}])
    with A.app.test_request_context("/api/market/inst-rank"):
        d = A.api_market_inst_rank().get_json()
    assert [r["code"] for r in d["dealer_buy"]] == ["2330", "2317"]
    assert d["dealer_buy"][0]["dealer"] == 15 and d["dealer_sell"][0]["dealer"] == -25    # 合計−外資−投信
    assert [r["code"] for r in d["total_buy"]] == ["2330", "2317"] and d["total_sell"][0]["code"] == "2317"
    assert all(r["code"] != "0050" for r in d["total_buy"])                                 # ETF 照舊不列入
    assert "T86" in d["source"]
    with A.app.test_request_context("/api/market/inst-rank"):
        A.api_market_inst_rank()
    assert calls["n"] == 1                                                                   # 第二次吃共用快取
    assert getattr(A.api_market_inst_rank, "_shared_cache_ttl", None) == 60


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
    monkeypatch.setattr(store, "get_recent_signals", lambda **k: [])
    with A.app.test_request_context("/api/fundamentals_radar?kind=all"):
        d = A.api_fundamentals_radar().get_json()
    by = {r["code"]: r for r in d["rows"]}
    assert by["2330"]["pb"] == 5.2 and by["6488"]["pb"] is None            # 0／空值＝沒有資料，不顯示 0
    assert d["valuation_dates"] == {"TSE": "2026-12-04", "OTC": None}       # 來源沒附日期就是 None（畫面「—」）
    assert getattr(A.api_fundamentals_radar, "_shared_cache_ttl", None) == 120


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
    lb = {r["ticker"]: r for r in out["leaderboard"]}
    assert lb["B"]["undefined_metrics"][:2] == ["sharpe", "max_drawdown"] and lb["A"]["undefined_metrics"] == []
    assert lb["B"]["n_wins"] == 0 and lb["B"]["n_losses"] == 0
    assert out["n_sharpe_undefined"] == 1 and out["avg_sharpe"] == 0.6       # 平均值計算不變，只另外註明


def test_portfolio_result_has_undefined_metrics_field():
    src = open(os.path.join(ROOT, "backtester.py"), encoding="utf-8").read()
    i = src.index("def portfolio_backtest_tw(")
    assert '"undefined_metrics": _undefined_metrics(metrics)' in src[i:i + 20000]


def test_frontend_wiring_strings():
    assert "if(!(j&&j.load_failed)){_x6.c[u]=j;_x6.t[u]=n;}return j;" in HTML      # 原有：失敗回應不寫快取
    assert "function x6FailNote(list)" in HTML
    for k in ("x6FailNote(E6_SRC)", "x6FailNote(M6_SRC)", "x6FailNote(K6_SRC)", "x6FailNote(R7_SRC)",
              "x6FailNote([['月營收與估值','/api/fundamentals_radar?kind=all']])"):
        assert k in HTML, k
    assert "['db','自營商買超']" in HTML and "['as','三大法人賣超']" in HTML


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
    window.fetch = of;
    // 排行榜：自營商買超
    _x6.k6 = { rk: { markets: {} }, ir: { date: '20261204', px_date: '2026-12-04', dealer_buy: [{ code: '2330', name: '台積電', sector: '半導體業', close: 1000, change_pct: 1, foreign: 100, trust: 5, dealer: 15, total: 120 }] }, is: {}, wl: [] };
    _x6.k = 'db'; _x6.kmk = 'ALL'; k6Draw(); o.k6 = document.getElementById('k6-body').textContent + document.getElementById('k6-src').textContent;
    // 排行榜：法人資料讀取失敗且沒有舊資料 → 不說成「沒有符合條件」
    _x6.fl['/api/market/inst-rank'] = { at: Date.now(), cachedAt: null }; _x6.k6.ir = null; k6Draw(); o.k6fail = document.getElementById('k6-body').innerHTML;
    delete _x6.fl['/api/market/inst-rank'];
    // 基本面雷達：讀取失敗
    _x7.f = []; _x7.fErr = true; _x7.fvd = null; f7Draw(); o.f7 = document.getElementById('f7-body').innerHTML;
    _x7.f = [{ code: '2330', name: '台積電', sector: '半導體業', period: '2026-11', revenue_yi: 3000, yoy: 30, mom: 2, cum_yoy: 25, pe: 20, pb: 5.2, yield: 1.8, score: 80 }]; _x7.fErr = false; _x7.fvd = { TSE: '2026-12-04', OTC: null }; _x7.sel = '2330'; _x7.fm['2330'] = {};
    f7Draw(); o.f7ok = document.getElementById('f7-body').textContent + document.getElementById('f7-rules').textContent;
    // 每日報告：讀取失敗
    _x7.rep = { st: 0, rep: null }; _x7.rl = {}; r7Draw(); o.r7 = document.getElementById('r7-body').textContent;
    _x7.rep = { st: 200, rep: { ok: false, report: null, dates: [] } }; r7Draw(); o.r7none = document.getElementById('r7-body').textContent;
    // 回測：無法定義的指標顯示「—」
    _x7.cfg = {}; _x7.bt = {}; _x7.btT = '2330';
    _x7.full = { result: { total: 1, n_trades_total: 0, overall_win_rate: 0, avg_return_pct: 0, avg_sharpe: 0, n_sharpe_undefined: 1, by_direction_aggregate: {}, completed_at: '2026-12-06T00:00:00Z',
      leaderboard: [{ ticker: '9999.TW', n_trades: 0, n_wins: 0, n_losses: 0, win_rate: 0, return_pct: 0, sharpe: 0, max_drawdown: 0, grade: '差', undefined_metrics: ['sharpe', 'max_drawdown'] }] } };
    _x7.port = { result: { n_tickers: 1, n_days: 2, n_trades: 0, n_wins: 0, n_losses: 0, max_positions: 5, return_pct: 0, max_drawdown: 0, sharpe: 0, win_rate: 0, max_concurrent: 0, avg_concurrent: 0, max_portfolio_risk_pct: 15, by_direction: {}, metrics_valid: false, undefined_metrics: ['sharpe', 'max_drawdown', 'calmar', 'annual_return'], completed_at: '2026-12-06T00:00:00Z' } };
    b7Draw(); const bb = document.getElementById('b7-body');
    const port = [...bb.querySelectorAll('section')].find(s => (s.querySelector('h2') || {}).textContent === '組合級回測（單一共享帳戶）');
    const full = [...bb.querySelectorAll('section')].find(s => (s.querySelector('h2') || {}).textContent === 'TW50 全市場回測');
    o.portStats = [...port.querySelectorAll('.o-stat')].slice(0, 4).map(x => x.textContent);
    o.lbRow = [...full.querySelectorAll('tbody tr td')].map(x => x.textContent);
    o.fullTxt = full.textContent;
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
    assert "自營商（張）" in o["k6"] and "+15" in o["k6"] and "自營商＝三大法人合計−外資−投信" in o["k6"] and "12/04" in o["k6"]
    assert "排行資料讀取失敗" in o["k6fail"] and "<b>沒有符合條件的股票</b>" not in o["k6fail"]
    assert "基本面資料讀取失敗" in o["f7"] and "<b>沒有符合條件的股票</b>" not in o["f7"]
    assert "淨值比" in o["f7ok"] and "5.20" in o["f7ok"] and "上市 12/04・上櫃 —" in o["f7ok"]
    assert "報告讀取失敗" in o["r7"] and "還沒有產生" not in o["r7"]
    assert "報告讀取失敗" not in o["r7none"]                                       # 真的沒有報告時維持原本說法
    assert o["portStats"][1].endswith("—") and o["portStats"][2].endswith("—") and o["portStats"][3].endswith("—"), o["portStats"]
    assert o["lbRow"][2] == "—" and o["lbRow"][4] == "—" and o["lbRow"][5] == "—" and o["lbRow"][6] == "—", o["lbRow"]
    assert "其中 1 檔無法計算、以 0 計入" in o["fullTxt"]
    assert o["ma5"] and o["ma240"] and o["ma240miss"] is None and o["ma5miss"] is not None
    assert "52 週最高" in o["wk"] and "不計算" not in o["wk"]
    assert "日線歷史不滿 52 週" in o["wkShort"] and "2026-05 官方資料暫缺" in o["wkMiss"]
    assert "3,456.8 億" in o["margin"] and "+0.42%" in o["margin"] and o["marginNone"].count("—") == 2
