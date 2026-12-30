"""12/28 公告頁「交易限制」（瀏覽器）：日期軸照起訖日定位、沒讀到的市場寫明、不出界。由 test_radar_1220_browser.py 匯入執行。資料虛構。"""
import json
import os

import pytest

from tests.test_landing_browser import _node

R = lambda c, n, mk="TSE", a=None, b=None, **x: {"code": c, "name": n, "market": mk, "from": a, "to": b, **x}
D = {"date": "2026-12-28", "stale": False, "groups": [
    {"key": "disposal", "label": "處置", "others": 3, "fail": [], "items": [
        R("9911", "測試櫃A", "OTC", "2026-12-23", "2026-12-30", reason="連續3個營業日", every=25, detail="* 公布日期：115/12/22* 處置措施：約每25分鐘撮合一次"),
        R("9901", "測試股A", "TSE", "2026-12-21", "2027-01-01", reason="連續三次及當日沖銷標準", measures="第一次處置", every=2, detail="１處置原因\n２處置期間"),
        R("9903", "測試股C", "TSE", "2026-12-29", "2027-01-05", reason="連續五次", every=2, next=True)]},
    {"key": "attention", "label": "注意", "others": 0, "fail": [], "items": [R("9912", "測試櫃B", "OTC", reason="當日週轉率達 5.05%、單一投資人當日賣出占總成交金額 10.35%" * 4, date="2026-12-24")]},
    {"key": "halt", "label": "暫停交易", "others": 26, "fail": ["上櫃"], "items": []},
    {"key": "altered", "label": "變更交易", "others": 0, "fail": [], "items": [R("9913", "測試櫃C", "OTC", every=30), R("9904", "測試股D")]},
    {"key": "margin_stop", "label": "停資停券", "others": 0, "fail": [], "items": []}]}

JS = r"""const { chromium } = require('playwright');
(async () => { const [base, raw, dir] = process.argv.slice(2), b = await chromium.launch(), out = {}, errs = [];
  await Promise.all([['light', 820, 1048], ['dark', 390, 844], ['light', 1440, 900], ['light', 320, 640]].map(async ([theme, w, h]) => {
    const c = await b.newContext({ viewport: { width: w, height: h }, colorScheme: theme, isMobile: w < 768, hasTouch: w < 1000, reducedMotion: 'reduce', serviceWorkers: 'block' }), p = await c.newPage();
    p.on('pageerror', e => errs.push(w + ' ' + e.message)); await p.addInitScript(t => { localStorage.setItem('dashTheme', t); localStorage.setItem('dashThemeV3', '1'); }, theme);
    await p.route('**/api/**', r => r.request().url().includes('/trade-limits') ? r.fulfill({ contentType: 'application/json', body: raw }) : r.fulfill({ status: 503, contentType: 'application/json', body: '{}' }));
    await p.goto(base + '/', { waitUntil: 'domcontentloaded' }); await p.waitForFunction(() => typeof lzLoad === 'function'); await p.evaluate(() => { _newsF = 'limit'; go('news'); });
    await p.waitForSelector('.tl-l li'); const o = out[w] = {};
    const scan = () => p.evaluate(() => { const bad = []; for (const e of document.querySelectorAll('#news-limit *')) { if (e.children.length || !e.textContent.trim() || e.closest('details:not([open])>:not(summary)')) continue; const r = document.createRange(); r.selectNodeContents(e); for (const q of r.getClientRects()) if (q.width && (q.right > innerWidth + 1 || q.left < -1)) { bad.push(e.textContent.slice(0, 20)); break; } } return { bad, over: document.documentElement.scrollWidth - innerWidth }; });
    const snap = async k => { if (dir) { await p.waitForTimeout(80); await p.screenshot({ path: dir + 'tl' + w + k + '.png' }); } };
    o.bar = await p.evaluate(() => [...document.querySelectorAll('.tl-l .tl-x')].map(x => { const X = x.getBoundingClientRect(), f = s => { const q = x.querySelector(s).getBoundingClientRect(); return [(q.left - X.left) / X.width, (q.right - X.left) / X.width]; }; return { b: f('.b'), t: f('.t')[0], nx: !!x.querySelector('.nx') }; }));
    o.rows = await p.evaluate(() => [...document.querySelectorAll('.tl-l li')].map(l => l.innerText.replace(/\s+/g, ' ').trim())); o.say = await p.evaluate(() => document.getElementById('phd-d').innerText); o.foot = await p.evaluate(() => document.querySelector('#news-limit .rs-no').innerText);
    o.k = await p.evaluate(() => [...document.querySelectorAll('.tl-k button')].map(x => x.innerText.replace(/\s+/g, ' '))); o.s0 = await scan(); await snap('m');
    await p.click('.tl-w summary'); o.s1 = await scan();
    for (const k of ['attention', 'altered', 'halt', 'margin_stop']) { await p.evaluate(k => tlSet('k', k), k); o[k] = await p.evaluate(() => document.getElementById('news-limit').innerText.replace(/\s+/g, ' ')); o['s_' + k] = await scan(); if (k === 'attention' || k === 'halt') await snap(k[0]); }
    await c.close(); }));
  { const p = await b.newPage({ colorScheme: 'dark' }); await p.addInitScript(() => { localStorage.setItem('dashTheme', 'dark'); localStorage.setItem('dashThemeV3', '1'); }); await p.route('**/api/**', r => r.fulfill({ status: 503, contentType: 'application/json', body: '{}' }));
    await p.goto(base + '/', { waitUntil: 'domcontentloaded' }); await p.waitForFunction(() => typeof meRetryUI === 'function'); await p.evaluate(() => meRetryUI(1)); await p.waitForSelector('#me-retry');
    out.toast = await p.evaluate(() => { const s = getComputedStyle(document.getElementById('me-retry')), l = c => c.match(/[\d.]+/g).slice(0, 3).reduce((a, v) => a + +v, 0) / 3; return Math.abs(l(s.color) - l(s.backgroundColor)); }); await p.close(); }
  out.errs = errs; console.log(JSON.stringify(out)); await b.close(); })().catch(e => { console.error(e); process.exit(1); });
"""


@pytest.fixture(scope="module")
def tlp(server):  # noqa: F811
    r = _node(JS, server, json.dumps(D, ensure_ascii=False), os.environ.get("RO_SHOT", ""))
    assert r.returncode == 0, r.stderr[-3000:]
    return json.loads(r.stdout.strip().splitlines()[-1])


def test_trade_limits_page(tlp):
    assert tlp["errs"] == []
    for w in ("820", "390", "1440", "320"):
        o = tlp[w]
        for k in ("s0", "s1", "s_attention", "s_altered", "s_halt", "s_margin_stop"):
            assert o[k]["bad"] == [] and o[k]["over"] <= 0, (w, k, o[k])
        assert o["k"] == ["3 處置", "1 注意", "— 暫停交易", "2 變更交易", "0 停資停券"]          # 沒讀到的寫「—」，不寫 0
        n = 16                                                                              # 12/21～1/5 共 16 天
        for got, (a, b) in zip(o["bar"], [(2, 10), (0, 12), (8, 16)]):
            assert abs(got["b"][0] - a / n) < .012 and abs(got["b"][1] - b / n) < .012 and abs(got["t"] - 7.5 / n) < .012, (w, got)
        assert [x["nx"] for x in o["bar"]] == [False, False, True]
        assert "約每 25 分鐘撮合一次" in o["rows"][0] and "12/23～12/30" in o["rows"][0] and "還沒開始" in o["rows"][2]
        assert "處置 2 檔 變更交易 2 檔 停資停券 0 檔" in " ".join(o["say"].split()) and "暫停交易" not in o["say"]
        assert "另有 3 檔權證或可轉債" in o["foot"]
        assert "上櫃名單本次未取得" in o["halt"] and "不代表沒有" in o["halt"] and "目前沒有暫停交易的股票" not in o["halt"]
        assert "目前沒有停資停券的股票" in o["margin_stop"] and "約每 30 分鐘撮合一次" in o["altered"]


def test_reconnect_note_is_readable_in_dark_mode(tlp):
    assert tlp["toast"] > 150                                    # 深色模式底色是淺的，字要跟著變深


__all__ = ["test_reconnect_note_is_readable_in_dark_mode", "tlp", "test_trade_limits_page"]
