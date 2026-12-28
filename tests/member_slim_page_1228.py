"""2026-12-28 會員版網頁：不含站主專用的版面與程式後，每一個會員頁都要能正常打開、沒有程式錯誤；
資料還在讀取時看得到載入中的底條也算正常（完全空白才算錯）。
站主若拿到會員版，會自動重新載入一次、而且只有一次。由 test_ux_devices_1220_browser.py 匯入執行。"""
import json
import os
import re
import tempfile

import assets
from tests.test_landing_browser import _node

MB_JS = r"""
const { chromium } = require('playwright'), fs = require('fs');
(async () => {
  const [base, shell, me, pages] = process.argv.slice(2), html = fs.readFileSync(shell, 'utf8'), b = await chromium.launch(), out = { err: [], blank: [] };
  const p = await (await b.newContext({ viewport: { width: 1280, height: 900 }, reducedMotion: 'reduce' })).newPage(); let loads = 0;
  p.on('pageerror', e => out.err.push((out.at || '') + ' ' + e.message)); p.on('console', m => { if (m.type() === 'error' && /ReferenceError|TypeError/.test(m.text())) out.err.push((out.at || '') + ' ' + m.text()); });
  await p.route(/fonts\.(googleapis|gstatic)\.com/, r => r.abort());
  await p.route(u => u.pathname === '/', r => { loads++; r.fulfill({ status: 200, contentType: 'text/html; charset=utf-8', body: html }); });
  await p.route(u => u.pathname === '/api/me', r => r.fulfill({ status: 200, contentType: 'application/json', body: me }));
  await p.goto(base + '/', { waitUntil: 'domcontentloaded' });
  await p.waitForFunction(() => typeof go === 'function' && window._curPage !== undefined || typeof go === 'function');
  await p.waitForTimeout(1500);
  for (const id of JSON.parse(pages)) { out.at = id; await p.evaluate(id => go(id), id); await p.waitForTimeout(250);
    const ok = await p.waitForFunction(id => { const e = document.getElementById('page-' + id); return e && e.classList.contains('on') && (e.innerText.trim().length > 0 || [...e.querySelectorAll('.skel')].some(x => x.offsetHeight > 0)); }, id, { timeout: 9000 }).catch(() => 0); if (!ok) out.blank.push(id); }
  out.at = '站主頁'; await p.evaluate(() => { for (const id of _OWN_PAGES) go(id); }); await p.waitForTimeout(300);
  out.cur = await p.evaluate(() => (document.querySelector('.page.on') || {}).id); out.loads = loads;
  await b.close(); console.log(JSON.stringify(out));
})().catch(e => { console.error(e); process.exit(1); });
"""
MB_PAGES = ["overview", "marketoverview", "market", "rank", "radar", "watchlist", "calendar", "etf", "compare", "news", "events", "report",
            "perf", "freshness", "feedback", "method", "guide", "settings", "instrument"]


def _run(server, me):
    with tempfile.TemporaryDirectory() as d:
        f = os.path.join(d, "member.html")
        with open(f, "wb") as fh:
            fh.write(assets.page(owner=False)[0])
        r = _node(MB_JS, server, f, json.dumps(me), json.dumps(MB_PAGES))
    assert r.returncode == 0, r.stderr[-3000:]
    return json.loads(r.stdout.strip().splitlines()[-1])


def test_member_shell_every_page_opens_without_errors(server):
    o = _run(server, {"login_enabled": True, "user": {"name": "測試會員", "email": "member@example.test", "owner": False, "sub": "t1"}})
    assert o["err"] == [] and o["blank"] == []
    assert o["cur"] == "page-" + MB_PAGES[-1] and o["loads"] == 1      # 會員點不進站主頁，畫面留在原地


def test_owner_with_member_shell_reloads_only_once(server):
    o = _run(server, {"login_enabled": True, "user": {"name": "站主", "email": "owner@example.test", "owner": True, "sub": "t0"}})
    assert o["loads"] == 2 and o["err"] == []


def test_member_and_owner_get_their_own_files():
    own, mem = (assets.page(owner=x)[0].decode() for x in (True, False))
    rx = r"/assets/(dash\.[0-9a-f]{12}\.(?:css|js))"
    a, b = re.findall(rx, own), re.findall(rx, mem)
    assert len(a) == len(b) == 2 and not set(a) & set(b)
    for n in a + b:
        assert assets.get(n)
    assert 'id="page-diag"' in own and 'id="page-diag"' not in mem and 'id="page-signals"' not in mem
    js = assets.get(b[1])[0].decode()
    assert "function fetchDiag" not in js and "function loadMembersPage" not in js and "/api/admin/crawler" not in js
    assert "function fetchDiag" in assets.get(a[1])[0].decode()


__all__ = [n for n in dir() if n.startswith("test_")]
