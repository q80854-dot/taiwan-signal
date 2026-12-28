"""2026-12-28 上線前逐頁找錯：自選股「走勢」與編輯狀態的欄位在平板、手機都不可重疊或被切掉。
資料全部是虛構數字。由 test_ux_devices_1220_browser.py 匯入執行。"""
import json

from tests.test_landing_browser import _node

UQ_ROWS = [{"code": f"90{i:02d}", "name": f"測試股{'ABCD'[i]}", "price": 561.29 + i, "change_pct": 7.17 - i, "change": 40.24, "market": "TSE", "quote_date": "2026-12-24",
            "ma20_gap": -1.0, "pos52": 58 + i, "lo52": 100, "hi52": 900, "vol_ratio": 1.9, "rsi14": 40.3, "spark": [1, 2, 3, 2, 4], "flags": []} for i in range(4)]
UQ_JS = r"""
const { chromium } = require('playwright');
(async () => {
  const [base, rows] = process.argv.slice(2), b = await chromium.launch(), out = {};
  for (const [w, h] of [[390, 844], [820, 1048], [1024, 1240]]) {
    const p = await (await b.newContext({ viewport: { width: w, height: h }, hasTouch: true, reducedMotion: 'reduce' })).newPage();
    await p.route(/fonts\.(googleapis|gstatic)\.com/, r => r.abort());
    const js = (r, o) => r.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(o) });
    await p.route(u => u.pathname === '/api/me', r => js(r, { login_enabled: true, user: { name: '測試', email: 'member@example.test', owner: false, sub: 't1' } }));
    await p.route(u => u.pathname === '/api/my/watchlist', r => js(r, { grp: '我的自選', groups: [{ name: '我的自選', count: 4 }], items: JSON.parse(rows) }));
    await p.goto(base + '/#watchlist', { waitUntil: 'domcontentloaded' });
    await p.waitForFunction(() => typeof go === 'function'); await p.waitForTimeout(700);
    out[w] = await p.evaluate(async rows => {
      const bad = [], wait = ms => new Promise(r => setTimeout(r, ms)), host = document.querySelector('#page-watchlist .wt-t');
      if (!host) return ['沒有表格'];
      const look = tag => { const t = document.querySelector('#page-watchlist .wt-t'); if (!t) return bad.push(tag + ' 沒有表格');
        for (const tr of t.querySelectorAll('tbody tr')) { const cs = [...tr.children].filter(e => e.getClientRects().length), q = cs.map(c => { const r = document.createRange(); r.selectNodeContents(c); return r.getBoundingClientRect(); }).filter(r => r.width);
          for (const r of q) if (r.right > innerWidth + 1) bad.push(tag + ' 出界 ' + Math.round(r.right));
          q.sort((a, z) => a.left - z.left); for (let i = 1; i < q.length; i++) if (q[i].left < q[i - 1].right - 1 && q[i].top < q[i - 1].bottom && q[i - 1].top < q[i].bottom) bad.push(tag + ' 重疊 ' + Math.round(q[i - 1].right - q[i].left)); } };
      look('quote');
      const seg = [...document.querySelectorAll('#page-watchlist .mw-seg')].find(e => e.textContent.trim() === '走勢'); if (seg) { seg.click(); await wait(300); look('trend'); } else bad.push('沒有走勢');
      const ed = [...document.querySelectorAll('#page-watchlist button')].find(e => e.textContent.trim() === '編輯'); if (ed) { ed.click(); await wait(300); look('edit'); } else bad.push('沒有編輯');
      return bad; }, rows);
    await p.close(); }
  await b.close(); console.log(JSON.stringify(out));
})().catch(e => { console.error(e); process.exit(1); });
"""


def test_watchlist_columns_never_overlap(server):
    r = _node(UQ_JS, server, json.dumps(UQ_ROWS))
    assert r.returncode == 0, r.stderr[-3000:]
    assert json.loads(r.stdout.strip().splitlines()[-1]) == {"390": [], "820": [], "1024": []}
