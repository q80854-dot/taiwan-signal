"""未登入首頁：公開 API 不重複送、登入牆下不輪詢 pulse、倒數寫成「幾小時幾分後」（2026-12-06 全系統檢查 #8、#10）。
需要 node＋playwright；沒有時略過。"""
import json
import os
import socket
import threading

import pytest

from tests.test_landing_browser import _have_playwright, _node, ROOT  # noqa: F401

pytestmark = pytest.mark.skipif(not _have_playwright(), reason="需要 node＋playwright")

JS = r"""
const { chromium } = require('playwright');
(async () => {
  const base = process.argv[2]; const b = await chromium.launch(); const p = await b.newPage(); const n = {};
  await p.clock.install();
  await p.route('**/api/**', async r => {
    const u = new URL(r.request().url()).pathname; n[u] = (n[u] || 0) + 1;
    if (u === '/api/me') return r.fulfill({ contentType: 'application/json', body: JSON.stringify({ login_enabled: true, user: null }) });
    if (u === '/api/public/summary') return r.fulfill({ contentType: 'application/json', body: JSON.stringify({ ok: true,
      next_scan: { at: new Date(Date.now() + 23 * 3600e3 + 14e3).toISOString(), name: '清晨複核' }, index: [], risk: { per_trade_pct: 2 }, final: null, scan: { none: true } }) });
    if (u === '/api/public/pulse') return r.fulfill({ contentType: 'application/json', body: JSON.stringify({ ok: true, session: 'weekend' }) });
    return r.continue();
  });
  await p.goto(base + '/', { waitUntil: 'domcontentloaded' });
  await p.waitForFunction(() => { const e = document.getElementById('lp-next'); return e && /下次排程/.test(e.textContent); });
  await p.waitForTimeout(1500);
  const load = { ...n }; const txt = await p.evaluate(() => document.getElementById('lp-next').textContent);
  await p.clock.runFor(180000); await p.waitForTimeout(500);
  const later = { ...n };
  await p.clock.runFor(150000); await p.waitForTimeout(800);   // 超過 5 分鐘：掃描摘要照常更新
  console.log(JSON.stringify({ load, later, end: n, txt })); await b.close();
})();
"""


@pytest.fixture(scope="module")
def server():
    from werkzeug.serving import make_server
    os.environ.setdefault("DISABLE_SCHEDULER", "1")
    import app as A
    s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
    srv = make_server("127.0.0.1", port, A.app, threaded=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{port}"
    srv.shutdown()


def test_landing_public_requests_not_duplicated_and_countdown_wording(server):
    r = _node(JS, server, timeout=240)
    assert r.returncode == 0, r.stderr[-3000:]
    o = json.loads(r.stdout.strip().splitlines()[-1])
    assert o["load"].get("/api/public/pulse") == 1, o
    assert o["load"].get("/api/public/summary") == 1, o
    assert o["later"].get("/api/public/pulse") == 1, o          # 登入牆下不每分鐘輪詢
    assert o["end"].get("/api/public/summary") == 2, o          # 5 分鐘一次的更新仍在
    assert "（23 小時 0 分後）" in o["txt"] and "｜" not in o["txt"], o["txt"]


JS_CSP = r"""
const { chromium } = require('playwright');
(async () => {
  const base = process.argv[2]; const b = await chromium.launch(); const out = {};
  for (const path of ['/', '/privacy', '/op/x.y']) {
    const p = await b.newPage(); const msg = [];
    p.on('console', m => { if (/Content Security Policy/i.test(m.text())) msg.push(m.text().slice(0, 200)); });
    await p.addInitScript(() => { window.__v = []; document.addEventListener('securitypolicyviolation', e => window.__v.push(e.effectiveDirective)); });
    const res = await p.goto(base + path, { waitUntil: 'load' }); await p.waitForTimeout(800);
    const o = await p.evaluate(path => { if (path !== '/') return { v: window.__v }; const x = document.createElement('button'); x.setAttribute('onclick', 'window.__c=7'); document.body.appendChild(x); x.click(); x.remove();
      return { v: window.__v, main: typeof go, c: window.__c || 0 }; }, path);
    out[path] = { msg: [...msg], status: res.status(), ...o };
    if (path === '/') {      // 對照：沒列在清單裡的腳本區塊不會執行
      out.extra = await p.evaluate(() => { const s = document.createElement('script'); s.textContent = 'window.__x=1'; document.body.appendChild(s); return window.__x || 0; }); }
    await p.close();
  }
  console.log(JSON.stringify(out)); await b.close();
})();
"""


def test_pages_load_without_policy_errors(server):
    """12/27：內嵌腳本改用雜湊允許清單後，頁面照常載入、按鈕照常可按。"""
    r = _node(JS_CSP, server, timeout=240)
    assert r.returncode == 0, r.stderr[-3000:]
    o = json.loads(r.stdout.strip().splitlines()[-1])
    assert o["/"]["msg"] == [] and o["/"]["v"] == [] and o["/"]["main"] == "function" and o["/"]["c"] == 7, o
    assert o["/privacy"]["msg"] == [] and o["/privacy"]["v"] == [], o
    assert o["/op/x.y"]["msg"] == [] and o["/op/x.y"]["v"] == [], o
    assert o["extra"] == 0, o
