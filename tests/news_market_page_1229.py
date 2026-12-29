"""12/29 公告頁「全市場公告」（瀏覽器）：篩選、展開官方原文、再看下一頁、讀不到時照實說、不出界。由 test_radar_1220_browser.py 匯入執行。資料虛構。"""
import json
import os

import pytest

from tests.test_landing_browser import _node

JS = r"""const { chromium } = require('playwright');
(async () => { const [base, dir] = process.argv.slice(2), b = await chromium.launch(), out = {}, errs = [];
  const it = (i, d, x) => ({ uid: String(i).padStart(24, '0'), code: '99' + String(i % 90 + 10), name: '測試股' + i, market: i % 3 ? '上市' : '上櫃', date: d, time: '17:' + String(59 - i % 50).padStart(2, '0') + ':00', subject: '公告本公司董事會決議第 ' + i + ' 號事項', category: '股利／股東會', level: 'low', ...x });
  const A = [it(1, '2026-12-28', { level: 'high', category: '司法／調查', subject: '公告本公司遭檢調搜索，說明<b>測試</b>'.repeat(4) }), ...Array.from({ length: 49 }, (_, i) => it(i + 2, i < 20 ? '2026-12-28' : '2026-12-25'))], B = [it(50, '2026-12-25'), it(51, '2026-12-24')];
  await Promise.all([['light', 820, 1048], ['dark', 390, 844], ['light', 1440, 900], ['light', 320, 640]].map(async ([theme, w, h]) => {
    const c = await b.newContext({ viewport: { width: w, height: h }, colorScheme: theme, isMobile: w < 768, hasTouch: w < 1000, reducedMotion: 'reduce', serviceWorkers: 'block' }), p = await c.newPage(), U = []; let bad = false, dt = 0;
    p.on('pageerror', e => errs.push(w + ' ' + e.message)); await p.addInitScript(t => { localStorage.setItem('dashTheme', t); localStorage.setItem('dashThemeV3', '1'); }, theme);
    await p.route('**/api/**', r => { const u = new URL(r.request().url()), J = (o, s = 200) => r.fulfill({ status: s, contentType: 'application/json', body: JSON.stringify(o) });
      if (u.pathname === '/api/news/detail') return ++dt === 1 ? J({}, 503) : J({ detail: '1.事實發生日:115/12/28\n2.說明:<img src=x onerror=boom()> 測試內文' + '長'.repeat(300), clause: '第51款', fact_date: '2026-12-28', market: '上市', cut: true });
      if (u.pathname !== '/api/news/market') return J({}, 503); U.push(decodeURIComponent(u.search)); if (bad) return J({}, 503);
      if (u.searchParams.get('cur')) return J({ days: 7, items: B, next: null }); if (u.searchParams.get('q') === '沒有') return J({ days: 7, items: [], counts: [], total: 0, next: null, ok: {}, since: '2026-12-24' });
      return J({ days: 7, items: A, counts: [['司法／調查', 1], ['股利／股東會', 1236]], total: 1237, next: '2026-12-25|17:00:00|9', at: null, ok: { '上市': true, '上櫃': false }, since: '2026-12-24' }); });
    await p.clock.setFixedTime(new Date('2026-12-28T10:00:00+08:00')); await p.goto(base + '/', { waitUntil: 'domcontentloaded' }); await p.waitForFunction(() => typeof lzLoad === 'function'); await p.evaluate(() => { _newsF = 'mkt'; go('news'); }); await p.waitForSelector('.nm-r');
    const o = out[w] = {}, scan = () => p.evaluate(() => { const bad = []; for (const e of document.querySelectorAll('#page-news *')) { if (e.children.length || !e.textContent.trim() || e.closest('[hidden],.o-tabs')) continue; const r = document.createRange(); r.selectNodeContents(e); for (const q of r.getClientRects()) if (q.width && (q.right > innerWidth + 1 || q.left < -1)) { bad.push(e.textContent.slice(0, 20)); break; } } return { bad, over: document.documentElement.scrollWidth - innerWidth }; });
    const snap = async k => { if (dir) { await p.waitForTimeout(80); await p.screenshot({ path: dir + 'nm' + w + k + '.png' }); } }, txt = () => p.evaluate(() => document.getElementById('news-mkt').innerText.replace(/\s+/g, ' '));
    o.cats = await p.evaluate(() => [...document.querySelectorAll('.nm-c button')].map(x => x.innerText)); o.n1 = await p.locator('.nm-r').count(); o.t1 = await txt(); o.say = await p.evaluate(() => document.getElementById('phd-d').innerText); o.s1 = await scan(); await snap('a');
    const F = p.locator('.nm-r .nw-it').first(); await F.click(); await p.waitForFunction(() => /未取得/.test(document.querySelector('.nm-d').innerText)); await F.click(); await F.click(); await p.waitForFunction(() => /事實發生日/.test(document.querySelector('.nm-d').innerText));
    o.d = await p.evaluate(() => document.querySelector('.nm-d').innerText); o.img = await p.locator('#news-mkt img').count(); o.exp = await F.getAttribute('aria-expanded'); o.foc = await p.evaluate(() => document.activeElement.className); o.s2 = await scan(); await snap('b');
    await p.click('#nm-more'); await p.waitForFunction(() => document.querySelectorAll('.nm-r').length > 50); o.n2 = await p.locator('.nm-r').count(); o.more = await p.locator('#nm-more').count(); o.days = await p.evaluate(() => [...document.querySelectorAll('#news-mkt .rs-day>h2')].map(x => x.firstChild.data));
    await p.fill('#nm-q', '沒有'); await p.press('#nm-q', 'Enter'); await p.waitForFunction(() => /沒有符合的公告/.test(document.getElementById('news-mkt').innerText)); o.none = await txt(); o.focq = await p.evaluate(() => document.activeElement.id);
    bad = true; await p.click('#nm-d30'); await p.waitForFunction(() => /暫時無法讀取/.test(document.getElementById('news-mkt').innerText)); o.fail = await txt(); o.U = U; o.s3 = await scan(); await c.close(); }));
  out.errs = errs; console.log(JSON.stringify(out)); await b.close(); })().catch(e => { console.error(e); process.exit(1); });
"""


@pytest.fixture(scope="module")
def nmp(server):  # noqa: F811
    r = _node(JS, server, os.environ.get("RO_SHOT", ""))
    assert r.returncode == 0, r.stderr[-3000:]
    return json.loads(r.stdout.strip().splitlines()[-1])


def test_news_market_page(nmp):
    assert nmp["errs"] == []
    for w in ("820", "390", "1440", "320"):
        o = nmp[w]
        for k in ("s1", "s2", "s3"):
            assert o[k]["bad"] == [] and o[k]["over"] <= 0, (w, k, o[k])
        assert o["cats"] == ["全部 1,237", "司法／調查 1", "股利／股東會 1,236"] and o["n1"] == 50
        assert "留意" in o["t1"] and "上櫃公司的公告最近一次沒有抓到" in o["t1"] and "前段沒有資料" in o["t1"] and "2026/12/24 開始" in o["t1"]
        assert "1,237 則" in " ".join(o["say"].split())
        assert "測試內文" in o["d"] and "只留前 3,000 字" in o["d"] and o["img"] == 0 and o["exp"] == "true" and "nw-it" in o["foc"]
        assert o["n2"] == 51 and o["more"] == 0 and o["days"] == ["12/28", "12/25", "12/24"]       # 重複的一則不會列兩次
        assert "近 7 天沒有和「沒有」有關的公告" in o["none"] and o["focq"] == "nm-q"
        assert "不代表沒有公告" in o["fail"] and "沒有符合的公告" not in o["fail"]
        assert o["U"][0] == "?days=7" and o["U"][-1] == "?days=30&q=沒有"


__all__ = ["nmp", "test_news_market_page"]
