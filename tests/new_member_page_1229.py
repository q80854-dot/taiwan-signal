"""2026-12-29 還沒有自選股的新會員：總覽只留一行「去加入」，自選股頁不列無關的說明；加了股票、讀取失敗時卡片要回來。
不存在的頁面回總覽，不留整頁空白。由 test_ux_devices_1220_browser.py 匯入執行。"""
import glob
import json
import os
import re

from tests.test_landing_browser import _node

NEW_JS = r"""
const { chromium } = require('playwright');
(async () => {
  const base = process.argv[2], b = await chromium.launch(), out = { err: [] }; let mode = 'empty';
  const p = await (await b.newContext({ viewport: { width: 390, height: 844 }, reducedMotion: 'reduce' })).newPage();
  p.on('pageerror', e => out.err.push(e.message));
  await p.route(/fonts\.(googleapis|gstatic)\.com/, r => r.abort());
  const J = (r, o, s = 200) => r.fulfill({ status: s, contentType: 'application/json', body: JSON.stringify(o) });
  await p.route(u => u.pathname === '/api/me', r => J(r, { login_enabled: true, user: { name: '測試會員', email: 'm@example.test', owner: false } }));
  await p.route(u => u.pathname === '/api/my/watchlist', r => { if (mode === 'fail') return J(r, {}, 500);
    const items = mode === 'one' ? [{ code: '9001', name: '測試股A', price: 10, change_pct: 1, quote_date: '2026-12-24' }] : [];
    return J(r, { items, groups: [{ name: '自選股', count: items.length }], grp: '自選股', pending: [], view: 'quote', series: { ok: false } }); });
  await p.goto(base + '/', { waitUntil: 'domcontentloaded' }); await p.waitForFunction(() => typeof v4oWatch === 'function'); await p.waitForTimeout(1200);
  const card = async m => { mode = m; await p.evaluate(() => v4oWatch()); return p.evaluate(() => document.getElementById('v4o-wl-card').offsetHeight > 0); };
  out.empty = await card('empty'); out.line = await p.evaluate(() => (document.querySelector('#v4o .ov-wl') || {}).textContent || '');
  out.one = await card('one'); await card('empty'); out.fail = await card('fail'); mode = 'empty';
  await p.evaluate(() => go('watchlist')); await p.waitForTimeout(1200); out.wl = await p.evaluate(() => document.getElementById('page-watchlist').innerText);
  await p.evaluate(() => go('nosuchpage')); out.cur = await p.evaluate(() => [document.querySelector('.page.on').id, window._curPage]);
  await b.close(); console.log(JSON.stringify(out));
})().catch(e => { console.error(e); process.exit(1); });
"""


def test_new_member_sees_one_clear_next_step(server):
    r = _node(NEW_JS, server)
    assert r.returncode == 0, r.stderr[-3000:]
    o = json.loads(r.stdout.strip().splitlines()[-1])
    assert o["err"] == []
    assert (o["empty"], o["one"], o["fail"]) == (False, True, True)
    assert "加入自選股" in o["line"]
    assert "準備中，稍後自動補上" not in o["wl"] and "共 0 檔" not in o["wl"] and "上限 100 檔" in o["wl"]
    assert o["cur"] == ["page-overview", "overview"]


def test_every_go_target_exists():
    src = {f: open(f, encoding="utf-8").read() for f in glob.glob(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "templates", "dashboard", "*"))}
    pages = {x for s in src.values() for x in re.findall(r'id="page-([a-z0-9]+)"', s)}
    used = {x for s in src.values() for x in re.findall(r"\bgo\('([a-z0-9]+)'\)", s)}
    assert len(used) > 10 and used <= pages, used - pages


__all__ = ["test_new_member_sees_one_clear_next_step", "test_every_go_target_exists"]
