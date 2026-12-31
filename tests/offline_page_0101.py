"""斷網說明頁（1/1）：連不上或網站重啟時看到說明，恢復後自己回到網站；不儲存任何回應，一般使用不受影響。
檔名不以 test_ 開頭：由 tests/test_research_browser.py 匯入執行（已在瀏覽器工作的清單內）。"""
import json

import pytest

import webpush
from tests.test_landing_browser import _have_playwright, _node

SCRIPT = r"""
const { chromium } = require('playwright'), http = require('http'), SW = JSON.parse(process.argv[2]);
let code = 200, hits = 0; const socks = new Set();
const make = () => { const s = http.createServer((q, r) => {
  if (q.url === '/sw.js') { r.writeHead(200, { 'Content-Type': 'text/javascript' }); return r.end(SW); }
  if (q.url === '/healthz') { r.writeHead(code); return r.end('ok'); }
  if (q.url === '/api/x') { r.writeHead(code, { 'Content-Type': 'application/json' }); return r.end('{"a":1}'); }
  hits++; r.writeHead(q.url === '/lost' ? 404 : code, { 'Content-Type': 'text/html' }); r.end('<title>站</title><p id=ok>網站內容</p>'); });
  s.on('connection', c => { socks.add(c); c.on('close', () => socks.delete(c)); }); return s; };
(async () => {
  let s = make(); await new Promise(r => s.listen(0, '127.0.0.1', r)); const port = s.address().port, U = `http://127.0.0.1:${port}/`, out = {};
  const b = await chromium.launch(), c = await b.newContext({ viewport: { width: 390, height: 844 } }), p = await c.newPage(), errs = []; p.on('pageerror', e => errs.push(e.message));
  await p.goto(U); await p.evaluate(async () => { await navigator.serviceWorker.register('/sw.js', { scope: '/' }); await navigator.serviceWorker.ready; });
  await p.waitForFunction(() => navigator.serviceWorker.controller); await p.reload(); out.normal = await p.locator('#ok').count();
  code = 502; await p.reload(); out.gateway = await p.locator('h1').textContent(); out.api = await p.evaluate(async () => (await fetch('/api/x')).status);
  code = 503; await p.goto(U); out.own503 = await p.locator('#ok').count();   /* 網站自己的 503 照原樣顯示 */
  code = 200; s.close(); socks.forEach(x => x.destroy()); await new Promise(r => setTimeout(r, 200));
  await p.goto(U).catch(() => {}); out.down = await p.locator('h1').textContent(); out.wide = await p.evaluate(() => document.documentElement.scrollWidth); out.btn = (await p.locator('#b').boundingBox()).height;
  s = make(); await new Promise(r => s.listen(port, '127.0.0.1', r)); const t = Date.now(); await p.waitForSelector('#ok', { timeout: 15000 }); out.back = Date.now() - t;
  out.caches = await p.evaluate(async () => (await caches.keys()).length + (await indexedDB.databases()).length); out.errs = errs;
  await b.close(); s.close(); socks.forEach(x => x.destroy()); console.log(JSON.stringify(out));
})().catch(e => { console.error(e); process.exit(1); });
"""


@pytest.mark.skipif(not _have_playwright(), reason="需要 node＋playwright")
def test_offline_page_shows_and_comes_back():
    r = _node(SCRIPT, json.dumps(webpush.sw_js()), timeout=90)
    assert r.returncode == 0, r.stderr[-600:]
    o = json.loads(r.stdout.strip().splitlines()[-1])
    assert o["normal"] == 1 and o["own503"] == 1 and o["api"] == 502, "平常與網站自己的回應都不改"
    assert o["gateway"] == o["down"] == "暫時連不上網站" and o["wide"] <= 390 and o["btn"] >= 44
    assert o["back"] < 12000 and o["caches"] == 0 and o["errs"] == []


def test_offline_page_can_be_turned_off(monkeypatch):
    assert "'fetch'" in webpush.sw_js()
    monkeypatch.setenv("OFFLINE_PAGE", "0")
    assert "'fetch'" not in webpush.sw_js() and "'push'" in webpush.sw_js()


__all__ = ["test_offline_page_shows_and_comes_back", "test_offline_page_can_be_turned_off"]
