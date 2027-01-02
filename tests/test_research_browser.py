"""個股研究頁（v5Render）的瀏覽器行為測試：實際渲染、確認沒有例外退回舊版，
頁首外資／投信連買標籤與合併明細一致，FinMind 載入後會更新（Codex #295 第 3 輪：字串測試漏掉未宣告變數）。"""
import json
import os
import shutil
import socket
import subprocess
import threading

import pytest

pytest.register_assert_rewrite("tests.stock_timeline_1228")   # 個股頁走勢與各段的瀏覽器測試放在另一檔，由這裡收進瀏覽器工作（不必改 CI 設定）
from tests.stock_timeline_1228 import *  # noqa: E402,F401,F403
pytest.register_assert_rewrite("tests.live_quote_page_1230")   # 盤中即時報價，同樣做法
from tests.live_quote_page_1230 import *  # noqa: E402,F401,F403
from tests.offline_page_0101 import *  # noqa: E402,F401,F403
from tests.theme_layout_0101 import *  # noqa: E402,F401,F403
pytest.register_assert_rewrite("tests.notice_page_0102")
from tests.notice_page_0102 import *  # noqa: E402,F401,F403
from tests.front_review_0101 import *  # noqa: E402,F401,F403
from tests.improve_0102 import *  # noqa: E402,F401,F403
from tests.walk_0102 import *  # noqa: E402,F401,F403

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
  await p.waitForFunction(() => typeof lzLoad === 'function'); await p.evaluate(() => lzLoad('stk'));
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
    assert "外資連買 20 日" in o["tag20"] and "外資連續買超：20日" in o["body2"].replace(" ", "")
    assert o["chip"] == 100 and o["tot"] is None        # 12/27 B1：這份假資料只有籌碼一項 → 不給總分
    assert o["hdHidden"] and "系統評分" not in (o["hdText"] or "")      # 沒有總分時，頁首也不顯示評分


JS_PROFIT = r"""
const { chromium } = require('playwright');
(async () => {
  const [base] = process.argv.slice(2);
  const b = await chromium.launch(); const p = await b.newPage();
  const errs = []; p.on('pageerror', e => errs.push(String(e)));
  await p.route('**/api/me', r => r.fulfill({ contentType: 'application/json', body: JSON.stringify({ login_enabled: false, user: null }) }));
  await p.goto(base + '/', { waitUntil: 'domcontentloaded' });
  await p.waitForFunction(() => typeof lzLoad === 'function'); await p.evaluate(() => lzLoad('stk'));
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


JS_INDEX = r"""
const { chromium } = require('playwright');
(async () => {
  const [base] = process.argv.slice(2);
  const b = await chromium.launch(); const p = await b.newPage({ viewport: { width: 1200, height: 900 } });
  const errs = []; p.on('pageerror', e => errs.push(String(e)));
  await p.route('**/api/me', r => r.fulfill({ contentType: 'application/json', body: JSON.stringify({ login_enabled: false, user: null }) }));
  await p.goto(base + '/', { waitUntil: 'domcontentloaded' });
  await p.waitForFunction(() => typeof lzLoad === 'function'); await p.evaluate(() => lzLoad('stk'));
  const out = await p.evaluate(() => {
    ['v3-area', 'v3c-src', 'v3c-range-chg'].forEach(id => { const e = document.getElementById(id); if (e) e.removeAttribute('id'); });
    const w = document.createElement('div'); w.style.cssText = 'position:fixed;left:0;top:0;width:800px;z-index:99999;background:#fff';
    w.innerHTML = '<div id="v3c-range-chg"></div><div class="v3-area" id="v3-area" style="height:300px"></div><div id="v3c-src"></div>';
    document.body.appendChild(w);
    // 2025-11-01 ～ 2026-12-02 的平日；缺 2025-11-15～2025-12-31 與整個 2026 年 4 月
    const series = []; const t = new Date('2025-11-01T00:00:00Z'); let c = 20000;
    while (t <= new Date('2026-12-02T00:00:00Z')) {
      const d = t.toISOString().slice(0, 10);
      if (t.getUTCDay() % 6 && !(d > '2025-11-14' && d < '2026-01-01') && d.slice(0, 7) !== '2026-04') series.push({ d, c: c += 10 });
      t.setUTCDate(t.getUTCDate() + 1);
    }
    _v3Hist = { ok: true, source: 'TWSE', series, missing_months: ['2026-04', '2025-12'] }; _v3Rng = 12;   // 刻意不照時間排序，前端要自己排（Codex 第 6、9 輪）
    v3DrawChart();
    const ln = document.querySelector('#v3-area path.ln').getAttribute('d');
    const segs = ln.split('M').filter(Boolean).map(sg => sg.trim().split(' L').map(q => q.split(',').map(Number)));
    const x0 = segs[0][0][0];
    const marEnd = segs[0][segs[0].length - 1][0], mayStart = segs[1] ? segs[1][0][0] : null;
    const r = { rects: document.querySelectorAll('#v3-area rect').length, segs: segs.length, x0, gapW: mayStart - marEnd,
                avgStep: (segs[0][segs[0].length - 1][0] - x0) / (segs[0].length - 1),
                lab: document.getElementById('v3c-range-chg').textContent, src: document.getElementById('v3c-src').textContent,
                gapLab: document.getElementById('v3-area').textContent };
    // 第二組：11 月整月缺、前一筆 10/30（距區間起點 11/02 只差 3 天），近 1 個月 → 仍要標實際起算日
    const s2 = series.filter(p => p.d <= '2026-10-30' || p.d >= '2026-12-01');
    _v3Hist = { ok: true, source: 'TWSE', series: s2, missing_months: ['2026-11'] }; _v3Rng = 1;
    v3DrawChart(); r.lab2 = document.getElementById('v3c-range-chg').textContent;
    // 第三組：春節正常休市（02-12～02-22 無交易），尾日 03-20、近 1 個月起點 02-20 落在假期 → 不算缺資料（Codex 第 5 輪）
    const s3 = []; const t3 = new Date('2026-01-02T00:00:00Z'); let c3 = 20000;
    while (t3 <= new Date('2026-03-20T00:00:00Z')) { const d = t3.toISOString().slice(0, 10);
      if (t3.getUTCDay() % 6 && !(d >= '2026-02-12' && d <= '2026-02-22')) s3.push({ d, c: c3 += 10 }); t3.setUTCDate(t3.getUTCDate() + 1); }
    _v3Hist = { ok: true, source: 'TWSE', series: s3, missing_months: [] }; _v3Rng = 1;
    v3DrawChart(); r.lab3 = document.getElementById('v3c-range-chg').textContent;
    // 第四組：最後一筆 11-30、API 回報 12 月整月缺：來源說明仍要列出 2026-12（Codex 第 7 輪）
    _v3Hist = { ok: true, source: 'TWSE', series: series.filter(p => p.d <= '2026-11-30'), missing_months: ['2026-12', '2026-09'] }; _v3Rng = 1;
    v3DrawChart(); r.src4 = document.getElementById('v3c-src').textContent; r.rects4 = document.querySelectorAll('#v3-area rect').length;
    // 第五組：資料從 2026-01-05 開始、官方回報 2025-12 缺，近 12 個月 → 起點缺資料，不是資料不足（Codex 第 9 輪）
    _v3Hist = { ok: true, source: 'TWSE', series: series.filter(p => p.d >= '2026-01-05'), missing_months: ['2025-12'] }; _v3Rng = 12;
    v3DrawChart(); r.lab5 = document.getElementById('v3c-range-chg').textContent;
    // 第六組：先畫近 12 個月，再切到只剩 1 筆的近 1 個月 → 不顯示載入中、報酬欄不殘留、來源照列缺月
    const s6 = series.filter(p => p.d <= '2026-10-30' || p.d === '2026-12-01');
    _v3Hist = { ok: true, source: 'TWSE', series: s6, missing_months: ['2026-11'] }; _v3Rng = 12; v3DrawChart();
    _v3Rng = 1; v3DrawChart();
    r.area6 = document.getElementById('v3-area').textContent; r.lab6 = document.getElementById('v3c-range-chg').textContent;
    r.src6 = document.getElementById('v3c-src').textContent;
    w.remove();
    return r;
  });
  out.pageErrors = errs;
  console.log(JSON.stringify(out));
  await b.close();
})().catch(e => { console.error(e); process.exit(1); });
"""


def test_index_chart_axis_by_date_with_gaps(server):
    """加權走勢：橫軸依日期配置，缺月留白並標示；區間起點落在缺口時標實際起算日（Codex #285 第 3 輪）。"""
    r = _node(JS_INDEX, server)
    assert r.returncode == 0, r.stderr[-3000:]
    o = json.loads(r.stdout.strip().splitlines()[-1])
    assert not o["pageErrors"], o
    assert o["rects"] == 2 and o["segs"] == 2, o                 # 起點缺口（12 月）與 4 月各一塊；線斷成兩段
    assert o["x0"] > 50, o                                        # 起點缺口留白，第一筆不貼左邊
    assert o["gapW"] > 15 * o["avgStep"], o                       # 4 月缺口按日期留出約一個月寬，不是一格
    assert "2026/01/01 起（區間起點缺資料）" in o["lab"], o
    assert "4月缺資料" in o["gapLab"] and "2025-12、2026-04" in o["src"], o
    assert "2026/12/01 起（區間起點缺資料）" in o["lab2"], o
    assert "近 1 個月" in o["lab3"] and "缺資料" not in o["lab3"], o
    assert "2026-09、2026-12" in o["src4"], o   # 區間外的缺月也列出（第 8 輪）
    assert o["rects4"] == 0 and "區間內缺月" not in o["src4"], o   # 兩個缺月都不在區間內：圖上不畫、也不說圖上斷開
    assert "區間起點缺資料" in o["lab5"] and "資料不足" not in o["lab5"], o
    assert "載入中" not in o["area6"] and "只有 1 個交易日" in o["area6"], o
    assert "%" not in o["lab6"] and "2026-11" in o["src6"], o


# ── 12/27 個股頁改版複查：背景重畫不搶焦點、換股票回到最新一季、手機同業表看得到價格與淨值比 ──
JS_REVIEW = r"""
const { chromium } = require('playwright');
(async () => {
  const [base] = process.argv.slice(2);
  const b = await chromium.launch(); const p = await b.newPage({ viewport: { width: 360, height: 800 } });
  const errs = []; p.on('pageerror', e => errs.push(String(e)));
  await p.route('**/api/me', r => r.fulfill({ contentType: 'application/json', body: JSON.stringify({ login_enabled: false, user: null }) }));
  await p.goto(base + '/', { waitUntil: 'domcontentloaded' });
  await p.waitForFunction(() => typeof lzLoad === 'function'); await p.evaluate(() => lzLoad('stk'));
  const out = await p.evaluate(async () => {
    const td = ['2026-11-26','2026-11-27','2026-11-30','2026-12-01','2026-12-02'], o = {}, of = window.fetch, tick = () => new Promise(r => setTimeout(r, 60));
    let release; const gate = new Promise(r => release = r);
    const inc = { ok: true, latest: {}, quarters: ['2025-12-31','2026-03-31','2026-06-30','2026-09-30'].map(d => ({ date: d, revenue: 100e8, gross: 40e8, op: 20e8, net: 10e8, eps: 1 })) };
    window.fetch = (u, x) => String(u).includes('/api/finmind/stock/') ? gate.then(() => new Response(JSON.stringify({ failed: [], income: inc }), { headers: { 'Content-Type': 'application/json' } })) : of(u, x);
    const el = document.createElement('div'); document.getElementById('content').appendChild(el);
    document.querySelectorAll('.page').forEach(x => x.style.display = 'none');
    const rows = [{ code: '2801', name: '測試銀行股份', close: 1234.5, change_pct: -1.2, pe: 123.4, pb: 1.21, yield_pct: 4.5, value_yi: 123.4 }, { code: '2802', name: '虧損股', close: 9.9, change_pct: 0.5, pe: null, pb: 0.45, yield_pct: 0, value_yi: 0.4, self: true }];
    const mk = c => ({ code: c, ticker: c + '.TW', info: { code: c, name: '測試', close: 100, quote_date: '2026-12-02' }, ohlcv: { dates: [], closes: [], opens: [], highs: [], lows: [], volumes: [] },
      inst: { days: td.map(d => ({ date: d, foreign: 5, trust: 3, dealer: 1, total: 9 })) }, trading_days: td, peers: { sector: '金融保險業', n_ranked: 2, quote_date: '2026-12-02', phase: 'close', rows } });
    v5Render(el, mk('2330')); await tick();
    v5Set('tab', 'chip');
    const body = () => document.getElementById('v5-body'), dt = () => [...body().querySelectorAll('details')].find(d => d.textContent.includes('看每日明細'));
    dt().open = true;
    const pl = body().querySelector('.rm-pl'); pl.focus(); pl.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowLeft' }));
    const rd0 = body().querySelector('.rm-rd b').textContent;
    release(); for (let k = 0; k < 40 && !_v5.fm; k++) await tick();
    o.fm = !!_v5.fm; o.replaced = !pl.isConnected; o.open = dt().open;
    o.focusChart = document.activeElement === body().querySelector('.rm-pl');
    o.pick = [rd0, body().querySelector('.rm-rd b').textContent];
    dt().querySelector('summary').focus(); v5Draw(); o.focusSummary = document.activeElement === dt().querySelector('summary') && dt().open;
    const lg = () => body().querySelector('.rm-lg button'); lg().focus(); lg().click(); o.focusBtn = document.activeElement === lg() && lg().getAttribute('aria-pressed') === 'false';
    v5Set('tab', 'co');
    const srt = () => body().querySelector('.rs-pe .n button'); srt().focus(); v5Draw(); o.focusPeer = document.activeElement === srt();
    const vis = q => [...body().querySelectorAll('.rs-pe tbody ' + q)].map(e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0 && e.scrollWidth <= e.clientWidth + 1 && r.right <= innerWidth + .5; });
    o.cells = Object.fromEntries(['td.close','td.pb','td.pe','td.yield_pct','td.value_yi','td.change_pct'].map(q => [q, vis(q)]));
    const rc = [...body().querySelector('.rs-pe tbody tr').querySelectorAll('td')].map(e => e.getBoundingClientRect());
    o.overlap = rc.some((a, i) => rc.some((c, j) => j > i && a.left < c.right - .5 && c.left < a.right - .5 && a.top < c.bottom - .5 && c.top < a.bottom - .5));
    o.hscroll = document.documentElement.scrollWidth - innerWidth;
    const q = () => (body().textContent.match(/20\d\d 第 \d 季/) || [])[0];
    v5Set('tab', 'fin'); o.q0 = q(); rsSet('fq', 0); o.q1 = q();
    v5Render(el, mk('2317')); for (let k = 0; k < 40 && !_v5.fm; k++) await tick(); o.q2 = q();
    window.fetch = of; return o;
  });
  out.errs = errs; console.log(JSON.stringify(out)); await b.close();
})().catch(e => { console.error(e); process.exit(1); });
"""


def test_review_fixes_focus_quarter_and_mobile_peers(server):
    r = _node(JS_REVIEW, server, timeout=80)
    assert r.returncode == 0, r.stderr[-3000:]
    o = json.loads(r.stdout.strip().splitlines()[-1])
    assert not o["errs"], o["errs"]
    assert o["fm"] and o["replaced"] and o["open"] and o["focusChart"], o            # 背景資料回來重畫後，焦點與展開都在
    assert o["pick"][0] == o["pick"][1] == "12/01", o["pick"]                        # 小圖停在原本選的那一天
    assert o["focusSummary"] and o["focusBtn"] and o["focusPeer"], o
    assert all(v == [True, True] for v in o["cells"].values()), o["cells"]           # 360px 寬：價格、淨值比都看得到、沒有被切
    assert not o["overlap"] and o["hscroll"] <= 0, o
    assert (o["q0"], o["q1"], o["q2"]) == ("2026 第 3 季", "2025 第 4 季", "2026 第 3 季"), o
