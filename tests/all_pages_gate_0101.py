"""每一頁 × 深淺兩色的固定檢查（1/1 站主：所有頁面的格式都要正常，不能白底白字、黑底黑字）。由 tests/test_radar_1220_browser.py 匯入執行。
資料全部用「尚未取得」的狀態，量：畫面上每段文字的對比、整頁有沒有比螢幕寬、按鈕與輸入欄有沒有名稱（螢幕報讀用）、有沒有程式錯誤。
帶資料的表格另有各頁自己的測試；訊號、持倉、績效等由資料畫出來的頁面在這裡只看得到空版面。底色是漸層或圖片的文字不在這裡量。"""
import json

import pytest

from tests.test_landing_browser import _node

PAGES = ("overview watchlist marketoverview rank etf market calendar radar compare news report perf positions risk history autopsy "
         "freshness settings method guide events backtest diag signals learning audit health fbadmin members feedback").split()

JS = r"""const { chromium } = require('playwright'), PAGES = JSON.parse(process.argv[3]);
const audit = () => {
  const cv = document.createElement('canvas').getContext('2d', { willReadFrequently: true }), memo = {};
  const pc = s => memo[s] || (() => { cv.clearRect(0, 0, 1, 1); cv.fillStyle = '#000'; cv.fillStyle = s; cv.fillRect(0, 0, 1, 1); const d = cv.getImageData(0, 0, 1, 1).data; return memo[s] = [d[0], d[1], d[2], d[3] / 255]; })();
  const L = c => { const f = v => { v /= 255; return v <= .03928 ? v / 12.92 : Math.pow((v + .055) / 1.055, 2.4); }; return .2126 * f(c[0]) + .7152 * f(c[1]) + .0722 * f(c[2]); };
  const mix = (c, b) => [0, 1, 2].map(i => c[i] * c[3] + b[i] * (1 - c[3])), root = document.querySelector('.page.on') || document.body;
  const vis = e => { const r = e.getBoundingClientRect(); return r.width >= 2 && r.height >= 2 && e.checkVisibility({ opacityProperty: true, visibilityProperty: true }); };
  const nm = e => (e.id ? '#' + e.id : '') + (typeof e.className === 'string' && e.className ? '.' + e.className.trim().split(/\s+/).slice(0, 2).join('.') : '') + '<' + e.tagName.toLowerCase() + '>';
  const low = new Map(), noname = new Set(); let n = 0;
  for (const e of root.querySelectorAll('*')) {
    if (e.matches('script,style,option,noscript') || !vis(e)) continue;
    if (e.matches('button,a[href],input:not([type=hidden]),select,textarea')) {
      const lab = e.labels && e.labels.length, by = (e.getAttribute('aria-labelledby') || '').split(' ').some(i => i && document.getElementById(i));
      if (!((e.getAttribute('aria-label') || '').trim() || by || lab || (e.title || '').trim() || (e.matches('button,a') && (e.textContent.trim() || e.querySelector('img[alt]:not([alt=""]),svg title'))))) noname.add(nm(e)); }
    if (e.closest('svg,[disabled],[aria-disabled=true]') || ![...e.childNodes].some(x => x.nodeType === 3 && x.data.trim())) continue;
    const st = []; let img = 0, op = 1; for (let x = e; x; x = x.parentElement) { const s = getComputedStyle(x); op *= +s.opacity; if (s.backgroundImage !== 'none') { img = 1; break; } const c = pc(s.backgroundColor); if (c[3] > 0) { st.push(c); if (c[3] >= 1) break; } }
    if (img) continue; n++;
    let b = pc(getComputedStyle(document.body).backgroundColor); for (const c of st.reverse()) b = mix(c, b);
    const s = getComputedStyle(e), c = pc(s.color), x = L(mix([c[0], c[1], c[2], c[3] * op], b)), y = L(b), q = (Math.max(x, y) + .05) / (Math.min(x, y) + .05), fs = parseFloat(s.fontSize);
    if (q < (fs >= 24 || (fs >= 18.6 && +s.fontWeight >= 700) ? 3 : 4.5) - .05) low.set(nm(e.parentElement) + ' > ' + nm(e), [+q.toFixed(2), e.textContent.trim().slice(0, 16)]); }
  return { n, low: [...low], noname: [...noname], wide: document.documentElement.scrollWidth - innerWidth };
};
(async () => { const b = await chromium.launch(), out = {};
  await Promise.all(['dark', 'light'].map(async t => {
    const c = await b.newContext({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true, colorScheme: t, reducedMotion: 'reduce', serviceWorkers: 'block' }), p = await c.newPage(), errs = []; let cur = '';
    p.on('pageerror', e => errs.push(cur + ' ' + e.message)); await p.addInitScript(t => { localStorage.setItem('dashTheme', t); localStorage.setItem('dashThemeV3', '1'); }, t);
    await p.route('**/api/**', r => new URL(r.request().url()).pathname === '/api/me' ? r.fulfill({ contentType: 'application/json', body: JSON.stringify({ login_enabled: true, user: { name: '測試', email: 'x@example.com' }, is_owner: true, owner: true }) }) : r.fulfill({ status: 503, contentType: 'application/json', body: '{}' }));
    await p.goto(process.argv[2] + '/', { waitUntil: 'domcontentloaded' }); await p.waitForFunction(() => typeof go === 'function'); await p.waitForTimeout(600); const o = {};
    for (const g of PAGES) { cur = g; await p.evaluate(g => go(g), g); await p.waitForTimeout(220);
      /* 站主頁沒登入會停在驗證畫面：直接打開版面來量（只有本機頁面，沒有資料） */
      await p.evaluate(g => { const x = document.getElementById('page-' + g); if (!x) return; document.querySelectorAll('.page').forEach(y => y.classList.toggle('on', y === x)); for (const i of ['ad-gate']) { const e = document.getElementById(i); if (e) e.style.display = 'none'; } x.querySelectorAll('[id$="-main"]').forEach(e => { e.style.display = ''; e.hidden = false; }); x.querySelectorAll('details').forEach(d => { d.open = true; }); }, g);
      await p.waitForTimeout(60); o[g] = await p.evaluate(audit); }
    out[t] = { o, errs }; await c.close(); }));
  console.log(JSON.stringify(out)); await b.close(); })().catch(e => { console.error(e); process.exit(1); });
"""


@pytest.fixture(scope="module")
def gate(server):  # noqa: F811
    r = _node(JS, server, json.dumps(PAGES), timeout=100)
    assert r.returncode == 0, r.stderr[-3000:]
    return json.loads(r.stdout.strip().splitlines()[-1])


@pytest.mark.parametrize("theme", ["dark", "light"])
def test_every_page_text_is_readable(gate, theme):
    o = gate[theme]["o"]
    assert sum(v["n"] for v in o.values()) > 450 and o["learning"]["n"] > 40 and o["settings"]["n"] > 100, "量到的文字太少，頁面可能沒有打開"
    bad = {g: v["low"] for g, v in o.items() if v["low"]}
    assert bad == {}, bad


@pytest.mark.parametrize("theme", ["dark", "light"])
def test_every_page_fits_and_has_no_script_error(gate, theme):
    assert {g: v["wide"] for g, v in gate[theme]["o"].items() if v["wide"] > 0} == {}
    assert gate[theme]["errs"] == []


def test_every_control_has_a_name(gate):
    bad = {g: v["noname"] for g, v in gate["light"]["o"].items() if v["noname"]}
    assert bad == {}, bad


__all__ = ["gate", "test_every_page_text_is_readable", "test_every_page_fits_and_has_no_script_error", "test_every_control_has_a_name"]
