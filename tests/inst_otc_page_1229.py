"""12/29 排行頁：上櫃法人（瀏覽器）。同日混排、不同日分開並標各自日期、讀不到照實說。由 test_radar_1220_browser.py 匯入執行。資料虛構。"""
import json
import os

import pytest

from tests.test_landing_browser import _node

JS = r"""const { chromium } = require('playwright');
(async () => { const [base] = process.argv.slice(2), b = await chromium.launch(), out = {}, errs = [];
  const R = (c, n, f) => ({ code: c, name: n, sector: '半導體業', close: 50, change_pct: 1.2, foreign: f, trust: 1, dealer: 2, total: f + 3, n_days: 3 });
  const T = [R('9901', '測試股A', 900), R('9902', '測試股B', 300)], O = [R('9911', '測試櫃A', 500)], N = [R('9903', '測試股C', -900), R('9904', '測試股D', -100)], ON = [R('9912', '測試櫃B', -400)];
  let mode = 'same';
  const c = await b.newContext({ viewport: { width: 820, height: 1048 }, reducedMotion: 'reduce', serviceWorkers: 'block' }), p = await c.newPage(); p.on('pageerror', e => errs.push(e.message));
  await p.route('**/api/**', r => { const u = new URL(r.request().url()), J = (o, s = 200) => r.fulfill({ status: s, contentType: 'application/json', body: JSON.stringify(o) }); if (u.pathname === '/api/market/inst-flow') { const D = (f, d) => ({ date: d, foreign: f, trust: 1, dealer: 2, total: f + 3 }); return J({ days: [D(111, '2026-12-28'), D(112, '2026-12-25')], headline: { foreign: { sum5: 7777 }, trust: { sum5: 5 } }, otc: { days: [D(-222, '2026-12-28')], headline: { foreign: { sum5: null }, trust: { sum5: null } } } }); }
    if (u.pathname === '/api/market/inst-streak') { const K = (c, n, d) => ({ ...R(c, n, 1), f_streak: d, t_streak: 0, f_cum: d * 10, f_today: 5, t_today: 0 }); return J({ days: 9, latest: '2026-12-28', foreign_buy: [K('9901', '測試股A', 6), K('9902', '測試股B', 2)], trust_buy: [], otc: mode === 'bad' ? { failed: true } : { days: 4, latest: mode === 'diff' ? '2026-12-25' : '2026-12-28', foreign_buy: [K('9911', '測試櫃A', 4)], trust_buy: [] } }); }
    if (u.pathname !== '/api/market/inst-rank') return J({}, 503);
    const n = +u.searchParams.get('days') || 1, otc = mode === 'bad' ? { failed: true } : n === 5 ? { date: '2026-12-28', have: 4, insufficient: true } : { date: mode === 'diff' ? '2026-12-25' : '2026-12-28', from: n > 1 ? '2026-12-24' : '2026-12-28', foreign_buy: O, foreign_sell: ON };
    return J({ date: n > 1 ? '2026-12-28' : '20261228', from: n > 1 ? '2026-12-24' : undefined, days: n, px_date: '20261228', source_kind: 'twse_t86', foreign_buy: T, foreign_sell: N, dealer_missing_codes: {}, otc }); });
  await p.goto(base + '/', { waitUntil: 'domcontentloaded' }); await p.waitForFunction(() => typeof lzLoad === 'function'); await p.evaluate(() => lzLoad('mkt'));
  const go = (m, x) => { mode = m; return p.evaluate(async x => { Object.keys(_x6.fl || {}).forEach(k => delete _x6.fl[k]); if (typeof x6C !== 'undefined') try { x6C.clear(); } catch (e) {} Object.assign(_x6, { kmk: 'ALL', kper: 1, k: 'fb', ksec: '', kval: 0, kmine: false, kso: null }, x); location.hash = ''; go('rank'); await k6Load(); return { t: document.getElementById('k6-body').innerText.replace(/\s+/g, ' '), c: [...document.querySelectorAll('.k6-t .nm small')].map(e => e.textContent.split(' ')[0]), g: [...document.querySelectorAll('.k6-t .gp')].map(e => e.innerText.trim()), say: document.getElementById('phd-d') ? document.getElementById('phd-d').innerText : '' }; }, x); };
  for (const [k, m, x] of [['same', 'same', {}], ['sell', 'same', { k: 'fs' }], ['otc', 'same', { kmk: 'OTC' }], ['cum', 'same', { kper: 3 }], ['short', 'same', { kper: 5 }], ['shortO', 'same', { kper: 5, kmk: 'OTC' }], ['st', 'same', { k: 'fst', kmk: 'OTC' }], ['stA', 'same', { k: 'fst' }]]) out[k] = await go(m, x);
  await p.reload({ waitUntil: 'domcontentloaded' }); await p.waitForFunction(() => typeof lzLoad === 'function'); await p.evaluate(() => lzLoad('mkt')); out.diff = await go('diff', {}); out.diffO = await go('diff', { kmk: 'OTC' }); out.stD = await go('diff', { k: 'fst' });
  await p.reload({ waitUntil: 'domcontentloaded' }); await p.waitForFunction(() => typeof lzLoad === 'function'); await p.evaluate(() => lzLoad('mkt')); out.bad = await go('bad', {}); out.badO = await go('bad', { kmk: 'OTC' }); out.stB = await go('bad', { k: 'fst' }); out.stBO = await go('bad', { k: 'fst', kmk: 'OTC' });
  for (const w of [820, 1440]) { await p.setViewportSize({ width: w, height: 1000 }); await p.evaluate(() => { _x6.iMk = 'TSE'; go('marketoverview'); }); await p.waitForSelector('#mo-inst #mo-inst-tab', { state: 'attached' }); if (w < 1200) await p.evaluate(() => { const d = document.getElementById('mo-inst'); if (d.tagName === 'DETAILS') d.open = true; });
    const T = () => p.evaluate(() => document.getElementById('mo-inst').innerText.replace(/\s+/g, ' ')), a = await T(); await p.click('#mo-inst-tab [data-k=OTC]'); out['ov' + w] = [a, await T(), await p.evaluate(() => document.documentElement.scrollWidth - innerWidth)]; if (process.argv[3]) await (await p.$('#mo-inst')).screenshot({ path: process.argv[3] + 'inst' + w + '.png' }); }
  out.errs = errs; console.log(JSON.stringify(out)); await b.close(); })().catch(e => { console.error(e); process.exit(1); });
"""


@pytest.fixture(scope="module")
def iop(server):  # noqa: F811
    r = _node(JS, server, os.environ.get("RO_SHOT", ""))
    assert r.returncode == 0, r.stderr[-3000:]
    return json.loads(r.stdout.strip().splitlines()[-1])


def test_inst_rank_with_otc(iop):
    o = iop
    assert o["errs"] == []
    assert o["same"]["c"] == ["9901", "9911", "9902"] and o["same"]["g"] == [] and "上櫃：12/28，櫃買中心" in o["same"]["t"]
    assert o["sell"]["c"] == ["9903", "9912", "9904"]                                # 賣超由大到小
    assert o["otc"]["c"] == ["9911"] and "上市：" not in o["otc"]["t"] and "12/28" in o["otc"]["say"]
    assert o["cum"]["c"] == ["9901", "9911", "9902"] and "上櫃：12/24～12/28" in o["cum"]["t"]
    assert o["short"]["c"] == ["9901", "9902"] and "存檔連續只有 4 個交易日，還算不出 5 日累計，這裡只有上市" in o["short"]["t"]
    assert o["shortO"]["c"] == [] and "還算不出 5 日累計" in o["shortO"]["t"]
    assert o["st"]["c"] == ["9911"] and "上櫃：12/28，櫃買中心（存檔連續 4 個交易日）" in o["st"]["t"] and "12/28" in o["st"]["say"]
    assert o["stA"]["c"] == ["9901", "9911", "9902"] and o["stA"]["g"] == []
    assert o["stD"]["c"] == ["9901", "9902", "9911"] and "法人資料日不同" in o["stD"]["t"] and "上櫃：12/25" in o["stD"]["t"]
    assert o["stB"]["c"] == ["9901", "9902"] and "上櫃：資料暫時無法讀取" in o["stB"]["t"] and "資料暫時無法讀取" in o["stBO"]["t"] and o["stBO"]["c"] == []
    d = o["diff"]
    assert d["c"] == ["9901", "9902", "9911"] and len(d["g"]) == 2 and "12/28" in d["g"][0] and "12/25" in d["g"][1] and "法人資料日不同" in d["t"]
    assert "12/25" in o["diffO"]["say"]
    assert o["bad"]["c"] == ["9901", "9902"] and "上櫃：資料暫時無法讀取，這裡只有上市" in o["bad"]["t"]
    assert o["badO"]["c"] == [] and "上櫃法人排行暫時沒有名單" in o["badO"]["t"]

    for w in ("820", "1440"):
        a, b, over = o["ov" + w]
        assert "+111" in a and "+7,777" in a and "-222" not in a and "−222" not in a and over <= 0
        assert "上櫃 · 近 1 個交易日" in b and "222" in b and "+7,777" not in b.split("上櫃 · 近")[1] and "金額" not in b


__all__ = ["iop", "test_inst_rank_with_otc"]
