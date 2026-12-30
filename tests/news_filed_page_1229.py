"""12/29 公告頁「新公布營收財報」（瀏覽器）：排序、換日期、沒有數字的排最後、讀不到時照實說、不出界。由 test_radar_1220_browser.py 匯入執行。資料虛構。"""
import json
import os

import pytest

from tests.test_landing_browser import _node

JS = r"""const { chromium } = require('playwright');
(async () => { const [base, dir] = process.argv.slice(2), b = await chromium.launch(), out = {}, errs = [];
  const R = (i, x) => ({ code: '99' + String(i).padStart(2, '0'), name: '測試股份名稱' + i, sector: '電腦及週邊設備業', period: '2026-11', revenue: 1234567890 * (i + 1), yoy: i * 3 - 90, mom: -i, streak: i % 5, ...x });
  const A = Array.from({ length: 70 }, (_, i) => R(i + 1)).concat([R(80, { yoy: null, mom: null, revenue: null, name: '', sector: '' })]);
  const Q = [{ code: '9901', name: '測試股A', sector: '半導體業', period: '2026Q3', eps: 12.5, eps_ly: 10 }, { code: '9902', name: '測試股B', sector: '', period: '2026Q3', eps: -0.5, eps_ly: null }];
  await Promise.all([['light', 820, 1048], ['dark', 390, 844], ['light', 1440, 900], ['light', 320, 640]].map(async ([theme, w, h]) => {
    const c = await b.newContext({ viewport: { width: w, height: h }, colorScheme: theme, isMobile: w < 768, hasTouch: w < 1000, reducedMotion: 'reduce', serviceWorkers: 'block' }), p = await c.newPage(), U = []; let bad = false;
    p.on('pageerror', e => errs.push(w + ' ' + e.message)); await p.addInitScript(t => { localStorage.setItem('dashTheme', t); localStorage.setItem('dashThemeV3', '1'); }, theme);
    await p.route('**/api/**', r => { const u = new URL(r.request().url()), J = (o, s = 200) => r.fulfill({ status: s, contentType: 'application/json', body: JSON.stringify(o) });
      if (u.pathname !== '/api/news/filed') return J({}, 503); U.push(decodeURIComponent(u.search)); if (bad === 1) return J({}, 503); if (bad) return J({ kind: 'revenue', days: [], day: null, since: '2026-12-24', items: [] });
      if (u.searchParams.get('kind') === 'quarter') return J({ kind: 'quarter', days: [{ day: '2026-12-28', n: 2 }], day: '2026-12-28', items: Q });
      const d = u.searchParams.get('day'); return J({ kind: 'revenue', days: [{ day: '2026-12-28', n: 71 }, { day: '2026-12-10', n: 1 }], day: d || '2026-12-28', since: '2026-12-24', items: d === '2026-12-10' ? [R(5)] : A }); });
    await p.clock.setFixedTime(new Date('2026-12-28T10:00:00+08:00')); await p.goto(base + '/', { waitUntil: 'domcontentloaded' }); await p.waitForFunction(() => typeof lzLoad === 'function'); await p.evaluate(() => { _newsF = 'filed'; go('news'); }); await p.waitForSelector('.nf-r');
    const o = out[w] = {}, scan = () => p.evaluate(() => { const bad = []; for (const e of document.querySelectorAll('#news-filed *')) { if (e.children.length || !e.textContent.trim()) continue; const r = document.createRange(); r.selectNodeContents(e); for (const q of r.getClientRects()) if (q.width && (q.right > innerWidth + 1 || q.left < -1)) { bad.push(e.textContent.slice(0, 20)); break; } } return { bad, over: document.documentElement.scrollWidth - innerWidth }; });
    const snap = async k => { if (dir) { await p.waitForTimeout(80); await p.screenshot({ path: dir + 'nf' + w + k + '.png' }); } }, txt = () => p.evaluate(() => document.getElementById('news-filed').innerText.replace(/\s+/g, ' ')), codes = () => p.evaluate(() => [...document.querySelectorAll('.nf-r')].map(x => x.innerText.match(/99\d\d/)[0]));
    o.t1 = await txt(); o.c1 = await codes(); o.say = await p.evaluate(() => document.getElementById('phd-d').innerText); o.s1 = await scan(); await snap('a');
    await p.click('#nf-more'); o.c2 = await codes(); await p.click('#nf-s2'); o.c3 = (await codes()).slice(0, 2); o.foc = await p.evaluate(() => document.activeElement.id);
    await p.click('#nf-d1'); await p.waitForFunction(() => document.querySelectorAll('.nf-r').length === 1); await p.click('#nf-k1'); await p.waitForFunction(() => /EPS/.test(document.querySelector('.nf-r')?.innerText || '')); o.t2 = await txt(); o.s2 = await scan(); await snap('b');
    bad = 1; await p.click('#nf-k0'); await p.waitForFunction(() => /暫時無法讀取/.test(document.getElementById('news-filed').innerText)); o.fail = await txt(); bad = 2; await p.evaluate(() => nfLoad(1)); await p.waitForFunction(() => /還沒有新的/.test(document.getElementById('news-filed').innerText)); o.none = await txt(); o.U = U; await c.close(); }));
  out.errs = errs; console.log(JSON.stringify(out)); await b.close(); })().catch(e => { console.error(e); process.exit(1); });
"""


@pytest.fixture(scope="module")
def nfp(server):  # noqa: F811
    r = _node(JS, server, os.environ.get("RO_SHOT", ""))
    assert r.returncode == 0, r.stderr[-3000:]
    return json.loads(r.stdout.strip().splitlines()[-1])


def test_newly_filed_page(nfp):
    assert nfp["errs"] == []
    for w in ("820", "390", "1440", "320"):
        o = nfp[w]
        for k in ("s1", "s2"):
            assert o[k]["bad"] == [] and o[k]["over"] <= 0, (w, k, o[k])
        assert "2026 年 11 月營收，71 家；可以比較的 70 家裡，40 家比去年同期成長" in o["t1"] and "本站取得的日子" in o["t1"] and "71" in o["say"]
        assert len(o["c1"]) == 60 and o["c1"][0] == "9970" and len(o["c2"]) == 71 and o["c2"][-1] == "9980"      # 沒有數字的排最後
        assert o["c3"] == ["9901", "9902"] and o["foc"] == "nf-s2"
        assert "前 3 季 EPS 12.50 元" in o["t2"] and "+2.50 元" in o["t2"] and "-0.50 元" in o["t2"].replace("−", "-") and "undefined" not in o["t1"] + o["t2"]
        assert "不代表沒有新公布" in o["fail"]
        assert o["U"] == ["?kind=revenue", "?kind=revenue&day=2026-12-10", "?kind=quarter", "?kind=revenue", "?kind=revenue"]
        assert "2026/12/24 開始記錄後，還沒有新的月營收" in o["none"] and "更早公布的不在這份清單" in o["none"]


__all__ = ["nfp", "test_newly_filed_page"]
