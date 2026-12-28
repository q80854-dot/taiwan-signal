"""2026-12-28 載入速度：個股、市場、日曆的程式第一次用到才載入（瀏覽器行為，由 test_ux_devices_1220_browser 收進瀏覽器工作）。"""
import json

from tests.test_landing_browser import _node

LAZY_JS = r"""
const { chromium, devices } = require('playwright');
(async () => {
  const base = process.argv[2], b = await chromium.launch(), out = {};
  const D = Object.assign({}, devices['iPhone 13']); delete D.defaultBrowserType;
  async function open(hash, opt = {}) {
    const p = await (await b.newContext(D)).newPage(), js = [], err = [];
    p.on('pageerror', e => err.push(String(e)));
    p.on('request', r => { if (r.resourceType() === 'script') js.push(r.url()); });
    if (opt.fail) { let n = 0; await p.route('**/assets/dash.*.js', r => (n++ === 0 ? r.continue() : r.abort())); }
    await p.goto(base + '/' + hash, { waitUntil: 'load' }); await p.waitForTimeout(700);
    return { p, js, err };
  }
  const ready = (p, k) => p.waitForFunction(x => _lz[x] && _lz[x].ok, k, { timeout: 8000 });
  { // 首頁只載主程式；點個股才多載一個檔，而且只載一次
    const { p, js, err } = await open('');
    const n0 = js.length, before = await p.evaluate(() => typeof v5Draw);
    await p.evaluate(() => goToInstrument('2330')); const wait = await p.evaluate(() => document.getElementById('inst-result').textContent.trim());
    await ready(p, 'stk'); await p.evaluate(() => goToInstrument('2317')); await p.waitForTimeout(600);
    out.home = { n0, before, after: await p.evaluate(() => typeof v5Draw), n1: js.length, wait, err };
    for (const id of ['stocks', 'compare', 'marketoverview', 'marketenv', 'rankings', 'etf', 'radar', 'report', 'calendar']) { await p.evaluate(x => go(x), id); await p.waitForTimeout(250); }
    await p.waitForTimeout(500);
    out.all = { n: js.length, page: await p.evaluate(() => _curPage), err, fail: await p.evaluate(() => document.querySelectorAll('.lz-fail').length) };
  }
  { // 直接打開比較頁的連結：代號要留著
    const { p, err } = await open('#compare/2330,2317'); await ready(p, 'stk'); await p.waitForTimeout(300);
    out.cmp = { codes: await p.evaluate(() => _cp.codes), chips: await p.evaluate(() => document.getElementById('cp-chips').textContent), err };
  }
  { // 還沒載入就換帳號、存指標設定，都不能出錯
    const { p, err } = await open('');
    await p.evaluate(() => { v5KlInit(); if (typeof _lay !== 'undefined') throw new Error('不該已載入'); });
    out.early = { err };
  }
  { // 檔案抓不到：重試一次後說明並給按鈕，不會一直停在讀取中
    const { p } = await open('', { fail: 1 }); await p.evaluate(() => goToInstrument('2330')); await p.waitForTimeout(2600);
    out.fail = await p.evaluate(() => ({ t: (document.querySelector('#page-instrument .lz-fail') || {}).textContent || '', b: !!document.querySelector('#page-instrument .lz-fail button'), left: document.getElementById('inst-result').textContent }));
  }
  console.log(JSON.stringify(out)); await b.close();
})().catch(e => { console.error(e); process.exit(1); });
"""


def test_page_scripts_load_on_first_use_1228(server):  # noqa: F811
    r = _node(LAZY_JS, server, timeout=120)
    assert r.returncode == 0, r.stderr[-3000:]
    o = json.loads(r.stdout.strip().splitlines()[-1])
    h = o["home"]
    assert (h["n0"], h["before"], h["after"], h["n1"]) == (1, "undefined", "function", 2) and "查詢中" in h["wait"] and not h["err"], h
    assert o["all"]["n"] == 4 and o["all"]["page"] == "calendar" and not o["all"]["err"] and o["all"]["fail"] == 0, o["all"]
    assert o["cmp"]["codes"] == ["2330", "2317"] and "2330" in o["cmp"]["chips"] and not o["cmp"]["err"], o["cmp"]
    assert not o["early"]["err"]
    assert "沒有載入完成" in o["fail"]["t"] and o["fail"]["b"] and "查詢中" not in o["fail"]["left"], o["fail"]
