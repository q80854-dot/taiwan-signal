"""12/30 站主截圖：淺色模式的選單、帳號、通知有字看不見。由 test_radar_1220_browser.py 匯入執行。
- 黑段（頂列、選單、總覽上半、.sg）裡的每一個顏色變數，深淺色主題要算出同一個顏色
- 選單、帳號、通知打開時，每一段文字都要讀得到
- 內容很短的頁面，頁尾要貼著畫面底部；總經面板遇到空的歷史資料不可出錯"""
import json
import re

from tests.test_landing_browser import _node

JS = r"""const { chromium } = require('playwright');
(async () => { const b = await chromium.launch(), out = {};
  await Promise.all(['dark', 'light'].map(async theme => {
    const c = await b.newContext({ viewport: { width: 1440, height: 900 }, colorScheme: theme, reducedMotion: 'reduce', serviceWorkers: 'block' }), p = await c.newPage(), errs = [];
    p.on('pageerror', e => errs.push(String(e).slice(0, 200)));
    await p.clock.setFixedTime(new Date('2026-12-28T23:00:00Z')); await p.addInitScript(t => { localStorage.setItem('dashTheme', t); localStorage.setItem('dashThemeV3', '1'); }, theme);
    await p.route('**/api/**', r => r.fulfill({ status: 503, contentType: 'application/json', body: '{}' }));
    await p.route('**/api/macro/**', r => r.fulfill({ status: 200, contentType: 'application/json', body: '{"points":[]}' }));
    await p.goto(process.argv[2] + '/', { waitUntil: 'domcontentloaded' }); await p.waitForFunction(() => typeof lzLoad === 'function'); await p.evaluate(() => lzLoad('mkt'));
    const res = await p.evaluate(async () => {
      const cv = document.createElement('canvas').getContext('2d', { willReadFrequently: true });
      const pc = s => { cv.clearRect(0, 0, 1, 1); cv.fillStyle = '#000'; cv.fillStyle = s; cv.fillRect(0, 0, 1, 1); const d = cv.getImageData(0, 0, 1, 1).data; return [d[0], d[1], d[2], d[3] / 255]; };
      const L = c => { const f = v => { v /= 255; return v <= .03928 ? v / 12.92 : Math.pow((v + .055) / 1.055, 2.4); }; return .2126 * f(c[0]) + .7152 * f(c[1]) + .0722 * f(c[2]); };
      const mix = (c, g) => [0, 1, 2].map(i => c[i] * c[3] + g[i] * (1 - c[3])), wait = t => new Promise(r => setTimeout(r, t));
      const names = new Set(); const walk = rs => { for (const r of rs) { if (r.style) for (const k of r.style) if (k.startsWith('--')) names.add(k); if (r.cssRules) walk(r.cssRules); } };
      for (const s of document.styleSheets) if (!s.href || s.href.startsWith(location.origin)) walk(s.cssRules);
      const host = document.createElement('section'); host.className = 'sg'; const i = document.createElement('i'); host.appendChild(i); document.getElementById('page-overview').appendChild(host);
      const tok = {}; for (const n of names) { const raw = getComputedStyle(host).getPropertyValue(n).trim(); if (!raw || !CSS.supports('color', raw)) continue; i.style.color = `var(${n})`; tok[n] = getComputedStyle(i).color; } host.remove();
      const dim = root => { const o = []; for (const e of root.querySelectorAll('*')) { if (![...e.childNodes].some(n => n.nodeType === 3 && n.data.trim()) || !e.checkVisibility({ opacityProperty: true, visibilityProperty: true })) continue;
          const st = []; for (let x = e; x; x = x.parentElement) { const c = pc(getComputedStyle(x).backgroundColor); if (c[3] > 0) st.push(c); if (c[3] >= 1 || x === root) break; }
          let g = [5, 8, 11]; for (const c of st.reverse()) g = mix(c, g); const f = mix(pc(getComputedStyle(e).color), g), x = L(f), y = L(g), k = (Math.max(x, y) + .05) / (Math.min(x, y) + .05);
          if (k < 4.4) o.push([e.textContent.trim().slice(0, 20), +k.toFixed(1)]); } return o; };
      toggleSide(); await wait(350); const side = document.getElementById('side'), menu = { n: side.querySelectorAll('a').length, bad: dim(side) }; closeSide(); await wait(350);
      go('perf'); await wait(400); const f = document.getElementById('statusbar').getBoundingClientRect(), foot = [Math.round(f.bottom), innerHeight];
      go('market'); await wait(200); _mac.d = { series: { fed_target: { value: 3.5, freq: 'S', period: '2026-09-17', digits: 2, unit: '%' } } }; macOpen('fed_target'); await wait(300);
      const dlg = (document.getElementById('mac-dlg') || {}).textContent || ''; macClose(); return { tok, menu, foot, dlg }; });
    out[theme] = { ...res, errs }; await c.close(); }));
  console.log(JSON.stringify(out)); await b.close(); })().catch(e => { console.error(e); process.exit(1); });
"""


def test_stage_reads_the_same_in_both_themes(server):  # noqa: F811
    r = _node(JS, server)
    assert r.returncode == 0, r.stderr[-1500:]
    d = json.loads(r.stdout.strip().splitlines()[-1])
    a, b = d["dark"]["tok"], d["light"]["tok"]
    # 熱力圖的底色與字色是成對的一組（--hm-*、--hr*、--hg*、--hu*、--hd*、--h0*），各主題自己一組就讀得到
    diff = {k: (a.get(k), v) for k, v in b.items() if k in a and a[k] != v and not re.match(r"--h(m-[ud]\d[bf]|[rgud]\dt?|0t?)$", k)}
    assert len(b) > 60 and not diff, diff          # 黑段少換一個變數＝淺色模式「深字配黑底」
    for t in ("dark", "light"):
        x = d[t]
        assert x["menu"]["n"] >= 20 and not x["menu"]["bad"], (t, x["menu"])
        assert x["foot"][0] >= x["foot"][1] - 2, (t, x["foot"])      # 頁尾下緣不高於畫面底部＝下面不留空
        assert "聯準會" in x["dlg"] and "歷史資料這次沒有載入" in x["dlg"], (t, x["dlg"][:200])
        assert not [e for e in x["errs"] if "503" not in e], (t, x["errs"])


__all__ = ["test_stage_reads_the_same_in_both_themes"]
