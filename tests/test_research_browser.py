"""個股研究頁（v5Render）的瀏覽器行為測試：實際渲染、確認沒有例外退回舊版，
頁首外資／投信連買標籤與合併明細一致，FinMind 載入後會更新（Codex #295 第 3 輪：字串測試漏掉未宣告變數）。"""
import json
import os
import shutil
import socket
import subprocess
import threading

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _node(script, *args, timeout=600):
    return subprocess.run(["node", "-", *args], input=script, capture_output=True, text=True, timeout=timeout, cwd=ROOT)


def _have_playwright():
    if not shutil.which("node"):
        return False
    try:
        return _node("require('playwright');", timeout=30).returncode == 0
    except Exception:
        return False


pytestmark = pytest.mark.skipif(not _have_playwright(), reason="需要 node＋playwright")

JS = r"""
const { chromium } = require('playwright');
(async () => {
  const [base] = process.argv.slice(2);
  const b = await chromium.launch(); const p = await b.newPage();
  const errs = []; p.on('pageerror', e => errs.push(String(e)));
  await p.route('**/api/me', r => r.fulfill({ contentType: 'application/json', body: JSON.stringify({ login_enabled: false, user: null }) }));
  await p.goto(base + '/', { waitUntil: 'domcontentloaded' });
  await p.waitForFunction(() => typeof v5Render === 'function');
  const out = await p.evaluate(async () => {
    const td = ['2026-11-24','2026-11-25','2026-11-26','2026-11-27','2026-11-30','2026-12-01','2026-12-02'];
    const inst = td.slice(-4).map(d => ({ date: d, foreign: 5, trust: 3, dealer: 1, total: 9 }));   // 只有 4 筆也要顯示連買
    const fmDays = td.slice(0, 3).map(d => ({ date: d, foreign: 2, trust: 1, dealer: 1, total: 4 }));
    let release; const gate = new Promise(r => release = r);
    const of = window.fetch;
    window.fetch = (u, o) => {
      if (String(u).includes('/api/finmind/stock/')) return gate.then(() => new Response(JSON.stringify({ failed: [], chips: { ok: true, days: fmDays, streak: { foreign: 3, trust: 3 } } }), { headers: { 'Content-Type': 'application/json' } }));
      return of(u, o);
    };
    const el = document.createElement('div'); document.body.appendChild(el);
    const d = { code: '2330', ticker: '2330.TW', info: { code: '2330', name: '台積電', close: 100, quote_date: '2026-12-02' },
                ohlcv: { dates: [], closes: [], opens: [], highs: [], lows: [], volumes: [] }, inst: { days: inst }, trading_days: td };
    let err = null;
    try { v5Render(el, d); } catch (e) { err = String(e); }
    const before = (document.getElementById('v5-stf') || {}).textContent || null;
    release();
    for (let k = 0; k < 50; k++) { const t = (document.getElementById('v5-stf') || {}).textContent || ''; if (t.includes('7 日')) break; await new Promise(r => setTimeout(r, 100)); }
    const after = (document.getElementById('v5-stf') || {}).textContent || null;
    window.fetch = of;
    // 第二組：20 個連續交易日都買超 → 頁首 20 日、總覽風險卡「外資連續買超 20 日」、系統評分出現（與 v5Score 一致）
    const td20 = []; { const t = new Date('2026-11-03T00:00:00Z'); while (td20.length < 20) { if (t.getUTCDay() % 6) td20.push(t.toISOString().slice(0, 10)); t.setUTCDate(t.getUTCDate() + 1); } }
    window.fetch = (u, o) => String(u).includes('/api/finmind/stock/') ? new Promise(() => {}) : of(u, o);
    el.remove();                                                   // 兩次渲染的頁首 id 相同，先移除第一組
    const el2 = document.createElement('div'); document.body.appendChild(el2);
    let err2 = null;
    try { v5Render(el2, { code: '2317', ticker: '2317.TW', info: { code: '2317', name: '鴻海', close: 200, quote_date: td20[19] },
      ohlcv: { dates: [], closes: [], opens: [], highs: [], lows: [], volumes: [] }, trading_days: td20,
      inst: { days: td20.map(d => ({ date: d, foreign: 9, trust: 4, dealer: 1, total: 14 })) } }); } catch (e) { err2 = String(e); }
    const tag20 = (document.getElementById('v5-stf') || {}).textContent || '';
    const sc = (typeof v5Score === 'function') ? v5Score() : null;
    const hd = document.getElementById('v5-hd-score');
    window.fetch = of;
    return { err, before, after, err2, tag20, chip: sc && sc.chip, tot: sc && sc.tot, hdText: hd ? hd.textContent : null, hdHidden: hd ? hd.hidden : null, body2: el2.textContent };
  });
  out.pageErrors = errs;
  console.log(JSON.stringify(out));
  await b.close();
})().catch(e => { console.error(e); process.exit(1); });
"""


@pytest.fixture(scope="module")
def server():
    from werkzeug.serving import make_server
    os.environ.setdefault("DISABLE_SCHEDULER", "1")
    import app as A
    s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
    srv = make_server("127.0.0.1", port, A.app, threaded=True)
    t = threading.Thread(target=srv.serve_forever, daemon=True); t.start()
    yield f"http://127.0.0.1:{port}"
    srv.shutdown()


def test_v5_render_header_streak_updates_after_finmind(server):
    r = _node(JS, server)
    assert r.returncode == 0, r.stderr[-3000:]
    o = json.loads(r.stdout.strip().splitlines()[-1])
    assert o["err"] is None, o["err"]                                       # 不可丟例外退回舊版
    assert not o["pageErrors"], o["pageErrors"]
    assert "外資連買 4 日" in o["before"] and "投信連買 4 日" in o["before"]   # 4 筆也顯示
    assert "外資連買 7 日" in o["after"] and "投信連買 7 日" in o["after"]     # FinMind 補上前 3 日後更新
    assert o["err2"] is None, o["err2"]
    assert "外資連買 20 日" in o["tag20"] and "外資連續買超20 日" in o["body2"].replace(" ", "").replace("買超20", "買超20 ")
    assert o["chip"] == 100 and o["tot"] is not None                       # 籌碼滿分；頁首評分與 v5Score 一致
    assert not o["hdHidden"] and f"系統評分 {o['tot']}" in (o["hdText"] or "")


JS_PROFIT = r"""
const { chromium } = require('playwright');
(async () => {
  const [base] = process.argv.slice(2);
  const b = await chromium.launch(); const p = await b.newPage();
  const errs = []; p.on('pageerror', e => errs.push(String(e)));
  await p.route('**/api/me', r => r.fulfill({ contentType: 'application/json', body: JSON.stringify({ login_enabled: false, user: null }) }));
  await p.goto(base + '/', { waitUntil: 'domcontentloaded' });
  await p.waitForFunction(() => typeof v5Render === 'function');
  const out = await p.evaluate(async () => {
    const of = window.fetch;
    const quarters = [{ date: '2026-03-31', gross: 500e8, op: 490e8, net: -1e8, eps: 0.5 }, { date: '2026-06-30', gross: 4e8, op: -3e8, net: -2e8, eps: -0.8 }];
    window.fetch = (u, o) => String(u).includes('/api/finmind/stock/')
      ? Promise.resolve(new Response(JSON.stringify({ failed: [], income: { ok: true, quarters, latest: {} } }), { headers: { 'Content-Type': 'application/json' } }))
      : of(u, o);
    const el = document.createElement('div'); document.body.appendChild(el);
    let err = null;
    try { v5Render(el, { code: '2330', ticker: '2330.TW', info: { code: '2330', name: '台積電', close: 100, quote_date: '2026-12-02' },
      ohlcv: { dates: [], closes: [], opens: [], highs: [], lows: [], volumes: [] } }); } catch (e) { err = String(e); }
    for (let k = 0; k < 30 && !(_v5.fm && _v5.fm.income); k++) await new Promise(r => setTimeout(r, 100));
    try { v5Set('tab', 'fin'); } catch (e) { err = err || String(e); }
    await new Promise(r => setTimeout(r, 200));
    // 用實際座標：負值柱必須在零軸（上下兩區的分界）之下，且看得到（高度 > 0）
    let neg = 0, wrongSide = 0; const hs = {};
    el.querySelectorAll('div[title]').forEach(col => {
      if (!/毛利|營業利益|稅後淨利/.test(col.title)) return;
      const [up, dn] = col.children; if (!up || !dn) return;
      const axis = dn.getBoundingClientRect().top, bu = up.querySelector('i').getBoundingClientRect(), bd = dn.querySelector('i').getBoundingClientRect();
      if (bd.height > 0) { neg++; if (bd.top < axis - 0.5) wrongSide++; }
      if (bu.height > 0 && bu.bottom > axis + 0.5) wrongSide++;
      if (!(col.title.split(' ')[0] in hs)) hs[col.title.split(' ')[0]] = bu.height || -bd.height;   // 第一季
    });
    window.fetch = of;
    return { err, neg, wrongSide, hs };
  });
  out.pageErrors = errs;
  console.log(JSON.stringify(out));
  await b.close();
})().catch(e => { console.error(e); process.exit(1); });
"""


def test_profit_chart_draws_losses_below_zero(server):
    r = _node(JS_PROFIT, server)
    assert r.returncode == 0, r.stderr[-3000:]
    o = json.loads(r.stdout.strip().splitlines()[-1])
    assert o["err"] is None and not o["pageErrors"], o
    assert o["neg"] >= 3 and o["wrongSide"] == 0                     # 三個負值（含 −1 億小額虧損）都在零軸下方且看得到
    hs = o["hs"]                                                     # 第一季：毛利 500、營業利益 490、稅後淨利 −1 億
    assert hs["毛利"] > hs["營業利益"] + 1 and hs["稅後淨利"] < 0, hs  # 兩根正柱不被截成同高，小額虧損仍畫在下方
