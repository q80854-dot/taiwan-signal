"""12/29 站主截圖：深色模式的反白標籤是白底白字。由 test_radar_1220_browser.py 匯入執行。
- 樣式表裡每一條同時設底色與字色的規則，深淺色各換算一次對比（資料沒出現的狀態也量得到）
- 更新紀錄標題、帳號選單的標籤、跳出訊息、各市場時段文字：直接量畫面上的對比"""
import json
import re
from pathlib import Path

import pytest

from tests.test_landing_browser import _node

# 舊樣式留下、後面有規則改掉的；畫面上的實際顏色由 LIVE 那段量
OVERRIDDEN = {".o-foot", ".btn", ".btn:hover", ".mkt-pill", ".mkt-pill.open", ".ticker", ".o-tag.solid-up", ".o-tag.solid-dn"}

JS = r"""const { chromium } = require('playwright');
(async () => { const b = await chromium.launch(), out = {};
  await Promise.all(['dark', 'light'].map(async theme => {
    const c = await b.newContext({ viewport: { width: 820, height: 1048 }, colorScheme: theme, reducedMotion: 'reduce', serviceWorkers: 'block' }), p = await c.newPage();
    await p.clock.setFixedTime(new Date('2026-12-28T23:00:00Z')); await p.addInitScript(t => { localStorage.setItem('dashTheme', t); localStorage.setItem('dashThemeV3', '1'); }, theme);
    await p.route('**/api/**', r => r.fulfill({ status: 503, contentType: 'application/json', body: '{}' }));
    await p.goto(process.argv[2] + '/', { waitUntil: 'domcontentloaded' }); await p.waitForFunction(() => typeof lzLoad === 'function'); await p.evaluate(() => lzLoad('mkt')); await p.evaluate(() => go('guide'));
    out[theme] = await p.evaluate(() => {
      const cv = document.createElement('canvas').getContext('2d', { willReadFrequently: true });
      const pc = s => { cv.clearRect(0, 0, 1, 1); cv.fillStyle = '#000'; cv.fillStyle = s; cv.fillRect(0, 0, 1, 1); const d = cv.getImageData(0, 0, 1, 1).data; return [d[0], d[1], d[2], d[3] / 255]; };
      const L = c => { const f = v => { v /= 255; return v <= .03928 ? v / 12.92 : Math.pow((v + .055) / 1.055, 2.4); }; return .2126 * f(c[0]) + .7152 * f(c[1]) + .0722 * f(c[2]); };
      const mix = (c, b) => [0, 1, 2].map(i => c[i] * c[3] + b[i] * (1 - c[3])), base = pc(getComputedStyle(document.body).backgroundColor);
      const ratio = (f, g, under) => { const B = mix(g, under), F = mix(f, B), x = L(F), y = L(B); return +((Math.max(x, y) + .05) / (Math.min(x, y) + .05)).toFixed(2); };
      const probe = document.createElement('div'), home = document.getElementById('content'), dark = document.createElement('section'); dark.className = 'sg'; home.appendChild(dark); home.appendChild(probe); const bad = []; let n = 0; const T = document.documentElement.dataset.theme;
      const walk = rs => { for (const r of rs) { if (!r.selectorText) { if (r.cssRules) walk(r.cssRules); continue; }
        const c = r.style.color, g = r.style.backgroundColor || r.style.background || (r.cssText.match(/[{;]\s*background(?:-color)?:([^;}]+)/) || [])[1];
        if (!c || !g || /inherit|currentcolor|transparent|none/i.test(c + g)) continue;
        if ((/data-theme="?dark/.test(r.selectorText) && T !== 'dark') || (/data-theme="?light/.test(r.selectorText) && T === 'dark')) continue;
        (/\.ovk-(hs|hm|mp)/.test(r.selectorText) ? dark : home).appendChild(probe);   /* 只在黑段裡的，用黑段的顏色量 */ probe.style.cssText = ''; probe.style.setProperty('background', g, 'important'); probe.style.setProperty('color', c, 'important'); const q = getComputedStyle(probe); if (q.backgroundImage !== 'none') continue;
        n++; const k = ratio(pc(q.color), pc(q.backgroundColor), probe.parentElement === dark ? [5, 8, 11] : base); if (k < 4.45) bad.push([r.selectorText, k]); } };
      for (const s of document.styleSheets) { if (s.href && !s.href.startsWith(location.origin)) continue; walk(s.cssRules); } probe.remove(); dark.remove();
      const eff = e => { const st = []; for (let x = e; x; x = x.parentElement) { const c = pc(getComputedStyle(x).backgroundColor); if (c[3] > 0) { st.push(c); if (c[3] >= 1) break; } } let b = base; for (const c of st.reverse()) b = mix(c, b); return ratio(pc(getComputedStyle(e).color), [0, 0, 0, 0], b); };
      const live = {}, add = (k, e) => { live[k] = Math.min(live[k] || 99, eff(e)); };
      document.querySelectorAll('#guide-log .panel-body p>b:only-child').forEach(e => add('log', e));
      const m = document.createElement('div'); m.className = 'acct-h'; m.innerHTML = '<b>測試</b><span>x</span><em>站主</em>'; (document.getElementById('acct-menu') || document.body).appendChild(m); m.querySelectorAll('*').forEach(e => add('acct', e)); m.remove();
      toast('測試訊息'); add('toast', document.querySelector('.toast'));
      const pg = document.getElementById('page-marketoverview'), s = document.createElement('div'); s.className = 'ss6'; s.innerHTML = v4oSessions(); pg.appendChild(s); live.sessText = s.innerText; s.querySelectorAll('.nm>span').forEach(e => add('sess', e)); s.remove();
      const t = document.createElement('p'); pg.appendChild(t); for (const k of ['solid-up', 'solid-dn']) { t.innerHTML = `<span class="o-tag ${k}">x</span>`; add('tag', t.firstChild); } t.remove();
      return { n, bad, live }; });
    await c.close(); }));
  console.log(JSON.stringify(out)); await b.close(); })().catch(e => { console.error(e); process.exit(1); });
"""


@pytest.fixture(scope="module")
def ctr(server):  # noqa: F811
    r = _node(JS, server)
    assert r.returncode == 0, r.stderr[-3000:]
    return json.loads(r.stdout.strip().splitlines()[-1])


@pytest.mark.parametrize("theme", ["dark", "light"])
def test_every_filled_rule_is_readable(ctr, theme):
    o = ctr[theme]
    assert o["n"] > 200                                            # 真的有量到樣式
    bad = [x for x in o["bad"] if x[0] not in OVERRIDDEN]
    assert bad == [], bad


@pytest.mark.parametrize("theme", ["dark", "light"])
def test_highlighted_labels_are_readable(ctr, theme):
    v = ctr[theme]["live"]
    assert " 開盤" in v["sessText"] and "後開盤" not in v["sessText"]                               # 早上 07:00：開盤前倒數
    assert all(v[k] >= 4.45 for k in ("log", "acct", "toast", "sess", "tag")), v


def test_no_fixed_white_text_on_theme_fill():
    """底色用會跟主題變的變數、字色寫死白色＝另一個主題會看不見。熱力圖深格的底色深淺色都是深的，除外。"""
    bad = []
    for f in sorted(Path("templates/dashboard").glob("1*.html")):
        for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", f.read_text(encoding="utf-8")):
            if re.search(r"background(?:-color)?:var\(", body) and re.search(r"(?<![-\w])color:#fff(?![0-9a-fA-F])", body):
                if not re.search(r"\.ticker|\.ovk-hm", sel):
                    bad.append((f.name, sel.strip()[-60:]))
    assert bad == []


__all__ = ["ctr", "test_every_filled_rule_is_readable", "test_highlighted_labels_are_readable", "test_no_fixed_white_text_on_theme_fill"]
