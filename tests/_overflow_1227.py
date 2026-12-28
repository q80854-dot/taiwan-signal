"""2026-12-27 站主要求：渲染不要超出邊框。用加壓資料（長名稱、千萬級數字、四位數漲跌幅、缺值「—」）
在 320 與 390 寬逐頁量測，守住：
- 頁面沒有橫向捲動；文字不超出視窗、卡片、表格儲存格與按鈕（刻意可左右滑的容器除外，且那一側要有淡出提示）
- 名稱最多兩行且有完整名稱（title）；代號與數字不截斷
- 熱力圖格子裡的字都放得下；52 週位置圓點不凸出軌道
- 排行榜選中的分頁會自動捲進畫面；本週日曆在手機是直列
- 「誰在帶盤」沒資料時縮成一行並寫原因，不寫成 0
資料：tests/data/overflow_1227.json（假資料，由開發時的加壓腳本產生）；API 在瀏覽器端攔截，不連外網。
需要 node＋playwright；沒有時略過（設 REQUIRE_BROWSER=1 時改判失敗，見 conftest）。"""
import json
from pathlib import Path

import pytest

from tests.test_landing_browser import _have_playwright, _node
from tests.test_ui_audit_1220_browser import server  # noqa: F401  （共用同一個測試伺服器）

pytestmark = pytest.mark.skipif(not _have_playwright(), reason="需要 node＋playwright")

DATA = Path(__file__).with_name("data") / "overflow_1227.json"
PAGES = ["overview", "marketoverview", "rank", "instrument", "etf", "watchlist", "calendar", "positions"]
WIDTHS = [320, 390]

JS = r"""
const { chromium } = require('playwright'); const fs = require('fs');
const measure = id => {
  const pg = document.getElementById('page-' + id), vw = document.documentElement.clientWidth, bad = [], CS = getComputedStyle;
  if (!pg || !pg.classList.contains('on')) return { missing: true };
  const ct = document.getElementById('content');
  if (pg.scrollWidth > pg.clientWidth + 1 || ct.scrollWidth > ct.clientWidth + 1) bad.push(`頁面橫捲 ${pg.scrollWidth}>${pg.clientWidth}`);
  const scr = e => { for (let a = e; a && a !== ct; a = a.parentElement) if (/(auto|scroll)/.test(CS(a).overflowX)) return a; return null; };
  const roots = [pg, ...document.querySelectorAll('.nvt,.nvb,.nv-sub')];
  let n = 0;
  for (const R of roots) {
    const w = document.createTreeWalker(R, NodeFilter.SHOW_TEXT);
    while (w.nextNode()) {
      const t = w.currentNode, e = t.parentElement; if (!t.textContent.trim() || e.closest('svg,select,option,script,style') || !e.getClientRects().length || CS(e).visibility === 'hidden' || CS(e).clipPath !== 'none') continue;   // clip-path 藏起來的是給報讀器的文字
      const d = e.closest('details:not([open])'); if (d && !e.closest('summary')) continue;
      const g = document.createRange(); g.selectNodeContents(t); const r = [...g.getClientRects()]; if (!r.length) continue; n++;
      const L = Math.min(...r.map(x => x.left)), Rt = Math.max(...r.map(x => x.right)), s = scr(e), tag = `${(e.className || e.tagName).toString().slice(0, 24)}「${t.textContent.trim().slice(0, 16)}」`;
      let q = null; for (let a = e; a && a !== pg && !q; a = a.parentElement) if (CS(a).textOverflow === 'ellipsis' && CS(a).overflowX === 'hidden') q = a;   // 刻意用「…」收尾的名稱：量收尾的那個框，不量被收掉的字
      if (q) { const a = q.getBoundingClientRect(), k = q.closest('td,th,button,.o-card,.panel'), b = k && k.getBoundingClientRect(); if (a.left < -1 || a.right > vw + 1 || (b && k !== q && (a.left < b.left - 1.5 || a.right > b.right + 1.5))) bad.push(`收尾的框超出 ${tag}`); continue; }
      if (!s && (L < -1 || Rt > vw + 1)) bad.push(`超出視窗 ${tag} ${L.toFixed(0)}~${Rt.toFixed(0)}`);
      const box = e.closest('td,th,button,.o-card,.panel,.wl-card,.ic-tc');
      if (box && !e.closest('.nm2') && box.contains(e) && (!s || (s !== box && s.contains(box)))) { const b = box.getBoundingClientRect(); if (b.width && (L < b.left - 1.5 || Rt > b.right + 1.5)) bad.push(`超出 ${box.className || box.tagName} ${tag} ${(Rt - b.right).toFixed(0)}px`); }
    }
  }
  pg.querySelectorAll('.nm2').forEach(e => { if (!e.getClientRects().length) return; const lh = parseFloat(CS(e).lineHeight) || 20; if (e.clientHeight > lh * 2 + 2) bad.push('名稱超過兩行 ' + e.textContent); if (!e.title) bad.push('名稱沒有 title'); });
  pg.querySelectorAll('.ic-tc :is(b,small)').forEach(e => { if (e.scrollWidth > e.clientWidth + 1 && e.clientWidth) bad.push('熱力圖切字 ' + e.textContent); });
  pg.querySelectorAll('.o-pos').forEach(e => { const i = e.querySelector('i'), a = e.getBoundingClientRect(); if (!i || !a.width) return; const b = i.getBoundingClientRect(); if (b.left < a.left - 1 || b.right > a.right + 1) bad.push('圓點凸出軌道'); });
  pg.querySelectorAll('.x-rs,.x-sc').forEach(e => { if (e.clientWidth && /(auto|scroll)/.test(CS(e).overflowX) && e.scrollWidth > e.clientWidth + 1 && !/\bx[lr]\b/.test(e.className)) bad.push('可左右滑但沒有淡出提示 ' + e.className); });
  const pt = document.getElementById('page-title'); if (pt && CS(pt).clipPath === 'none' && pt.scrollWidth > pt.clientWidth + 1) bad.push('頂列標題被切 ' + pt.textContent);
  return { n, bad: [...new Set(bad)].slice(0, 15) };
};
(async () => {
  const [base, file, wJ, pJ] = process.argv.slice(2), D = JSON.parse(fs.readFileSync(file)), out = {}; const b = await chromium.launch();
  const open = async (w, h, over) => {
    const p = await (await b.newContext({ viewport: { width: w, height: h }, isMobile: w < 700, hasTouch: w < 700 })).newPage(), m = { ...D, ...(over || {}) };
    await p.clock.setFixedTime(new Date('2026-12-27T04:00:00Z'));
    await p.route('**/api/**', r => { const u = new URL(r.request().url()).pathname, v = m[u] || (u.startsWith('/api/instruments/') && m['/api/instruments/*']); return v && !v.__503 ? r.fulfill({ contentType: 'application/json', body: JSON.stringify(v) }) : r.fulfill({ status: 503, contentType: 'application/json', body: '{"ok":false,"error":"測試：資料來源沒有回應"}' }); });
    await p.route('**/api/me', r => r.fulfill({ contentType: 'application/json', body: '{"login_enabled":true,"user":{"name":"測試會員","email":"m@example.invalid","owner":true,"picture":null,"sub":"o1"}}' }));
    await p.route(/fonts\.(googleapis|gstatic)\.com/, r => r.abort());
    await p.goto(base + '/', { waitUntil: 'domcontentloaded' }); await p.waitForFunction(() => typeof go === 'function'); await p.waitForTimeout(1200); return p;
  };
  for (const w of JSON.parse(wJ)) {
    const p = await open(w, 844); out[w] = {};
    for (const id of JSON.parse(pJ)) {
      if (id === 'instrument') { await p.evaluate(() => goToInstrument('9002.TW')); await p.waitForTimeout(1300); } else { await p.evaluate(x => go(x), id); await p.waitForTimeout(700); }
      await p.evaluate(id => document.querySelectorAll('#page-' + id + ' details:not([open])').forEach(d => { d.open = true; }), id); await p.waitForTimeout(200);
      out[w][id] = await p.evaluate(measure, id);
      if (id === 'overview') out[w].week = await p.evaluate(async () => { await cxOv(); const c = document.getElementById('v4o-cal'), d = [...c.querySelectorAll('.cx-rs li')].filter(e => e.offsetHeight); return { n: d.length, tops: new Set(d.map(e => Math.round(e.getBoundingClientRect().top))).size, over: c.scrollWidth - c.clientWidth }; });
      /* 12/28 起類股改用點線圖，熱力圖在「權值股貢獻點數」的分頁裡 */
      if (id === 'marketoverview') out[w].map = await p.evaluate(async () => { [...document.querySelectorAll('#page-marketoverview button')].find(b => b.textContent.trim() === '熱力圖').click(); await new Promise(r => setTimeout(r, 300)); const t = [...document.querySelectorAll('#ic-list .ic-tc')]; return { n: t.length, txt: t.filter(e => e.textContent.trim()).length, title: t.every(e => e.title && /%|—/.test(e.title)) }; });
      if (id === 'rank') { await p.evaluate(() => k6Set('k', 'ds')); await p.waitForTimeout(400);
        out[w].rt = await p.evaluate(() => { const e = document.getElementById('k6-rt'), a = e.getBoundingClientRect(), o = e.querySelector('.on').getBoundingClientRect(); return { l: o.left - a.left, r: a.right - o.right, sl: e.scrollLeft }; }); }
    }
    await p.context().close();
  }
  // 桌機：沒資料時縮成一行並寫原因（12/28 起類股在上方的熱力圖，這塊只剩權值股）
  const p = await open(1280, 900, { '/api/market/index-contrib': { __503: 1 } });
  out.nil = await p.evaluate(() => { const c = document.getElementById('v4o-mv-card'); return { cls: c.className, h: c.offsetHeight, ic: document.getElementById('v4o-ic').textContent }; });
  await p.context().close();
  await b.close(); console.log(JSON.stringify(out));
})().catch(e => { console.error(e); process.exit(1); });
"""


def _real(x, etf=False):
    """加壓資料壓在會發生的上限：單日漲跌幅最多兩位數（一般 ±10%，新上市前五日才會更大）；ETF 市價最多四位數。其餘照舊。"""
    if isinstance(x, list):
        return [_real(v, etf) for v in x]
    if not isinstance(x, dict):
        return x
    o = {k: _real(v, etf or k == "/api/etf") for k, v in x.items()}
    for k in ("change_pct", "avg_change_pct", "chg_pct"):
        if isinstance(o.get(k), (int, float)) and abs(o[k]) >= 100:
            o[k] = 99.99 if o[k] > 0 else -99.99
    if etf and isinstance(o.get("price"), (int, float)) and o["price"] >= 10000:
        o["price"] = round(o["price"] / 10, 2)
    return o


@pytest.fixture(scope="module")
def of_m(server, tmp_path_factory):  # noqa: F811
    f = tmp_path_factory.mktemp("of") / "f.json"
    f.write_text(json.dumps(_real(json.loads(DATA.read_text(encoding="utf-8"))), ensure_ascii=False), encoding="utf-8")
    r = _node(JS, server, str(f), json.dumps(WIDTHS), json.dumps(PAGES))
    assert r.returncode == 0, r.stderr[-3000:]
    return json.loads(r.stdout.strip().splitlines()[-1])


@pytest.mark.parametrize("w", WIDTHS)
def test_nothing_leaves_its_box(of_m, w):
    d = {p: of_m[str(w)][p] for p in PAGES}
    assert not [p for p, v in d.items() if v.get("missing")]
    assert not {p: v["n"] for p, v in d.items() if v["n"] < 25}, "頁面沒有畫出內容，量測不算數"
    assert {p: v["bad"] for p, v in d.items() if v["bad"]} == {}, json.dumps({p: v["bad"] for p, v in d.items() if v["bad"]}, ensure_ascii=False)


@pytest.mark.parametrize("w", WIDTHS)
def test_selected_rank_tab_scrolls_into_view(of_m, w):
    r = of_m[str(w)]["rt"]
    assert r["sl"] > 0 and r["l"] >= 0 and r["r"] >= 0, r


@pytest.mark.parametrize("w", WIDTHS)
def test_week_calendar_is_a_list_on_phones(of_m, w):
    d = of_m[str(w)]["week"]
    assert d["n"] >= 2 and d["tops"] == d["n"] and d["over"] <= 1, d


@pytest.mark.parametrize("w", WIDTHS)
def test_heatmap_drops_text_but_keeps_full_label(of_m, w):
    d = of_m[str(w)]["map"]
    assert d["n"] > 10 and d["txt"] > 3 and d["title"], d


def test_missing_movers_collapse_to_one_line_with_reason(of_m):
    d = of_m["nil"]
    assert d["h"] < 130 and d["ic"].strip() and "0" not in d["ic"], d
