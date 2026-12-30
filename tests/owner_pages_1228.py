"""2026-12-28 登入後第 5 批的站主頁：手機、平板都不超出畫面；會員數字與說明分兩行；投遞時間是台北時間；
會員拿到的頁面沒有站主樣式。由 test_ux_devices_1220_browser.py 匯入執行。資料全部虛構；需要 node＋playwright，沒有時略過。"""
import json
import os

from tests.test_landing_browser import _node

OW_PAGES = ["signals", "positions", "risk", "history", "autopsy", "learning", "backtest", "diag", "health", "audit", "members", "fbadmin"]
OW_MOCKS = {
    "/api/admin/members": {"total": 128, "new_today": 2, "new_7d": 9, "new_30d": 31, "active_today": 22, "active_7d": 64, "active_30d": 97, "fails_24h": 3, "disabled": 1,
                           "members": [{"name": "測試會員", "email": "member@example.test", "created": "2026-11-02", "last_login": "2026-12-21", "logins": 13, "sub": "t1", "owner": False}],
                           "events": [], "series": [], "hours": [0] * 24, "fail_reasons": {}, "devices": {}},
    "/api/admin/deliveries": {"counts": {"unknown": 1}, "rows": [{"id": 1, "occurrence_key": "2026-12-24 08:20", "subject_key": "9001.TW 做多", "recipient_key": "owner", "roles": "站主",
                                                                 "status": "unknown", "error": "逾時（測試）", "updated_at": "2026-12-24T00:21:00+00:00"}], "report_incomplete": [], "reports": {"counts": {}}},
}
OW_JS = r"""
const { chromium } = require('playwright');
(async () => {
  const [base, pages, mocks] = process.argv.slice(2), P = JSON.parse(pages), M = JSON.parse(mocks), b = await chromium.launch(), out = { over: {} };
  for (const w of [320, 390, 820]) {
    const p = await (await b.newContext({ viewport: { width: w, height: 900 }, hasTouch: true, isMobile: w < 768, reducedMotion: 'reduce' })).newPage();
    await p.route(/fonts\.(googleapis|gstatic)\.com/, r => r.abort());
    for (const k in M) await p.route(u => u.pathname === k, r => r.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(M[k]) }));
    await p.goto(base + '/', { waitUntil: 'domcontentloaded' });
    await p.waitForFunction(() => typeof go === 'function' && typeof owT === 'function' && !(window._ownerOnly || []).includes('diag'));
    for (const id of P) { await p.evaluate(id => go(id), id); await p.waitForTimeout(700);
      const x = await p.evaluate(() => { const c = document.getElementById('content'), W = innerWidth, o = [];
        for (const e of c.querySelectorAll('*')) { const r = e.getBoundingClientRect(); if (!r.width || !r.height || e.closest('svg') || (r.right <= W + 1 && r.left >= -1)) continue;
          let q = e.parentElement, s = 0; while (q && q !== c) { if (/auto|scroll|hidden|clip/.test(getComputedStyle(q).overflowX)) { s = 1; break; } q = q.parentElement; }
          if (!s) o.push((e.id || e.className || e.tagName) + ' ' + Math.round(r.left) + '~' + Math.round(r.right)); }
        return (c.scrollWidth > c.clientWidth ? ['捲動寬 ' + c.scrollWidth] : []).concat(o.slice(0, 3)); });
      if (x.length) out.over[w + ' ' + id] = x;
      if (w === 390 && id === 'members') out.kpi = await p.evaluate(() => [...document.querySelectorAll('.mem-k')].map(e => e.querySelector('b').getBoundingClientRect().bottom <= e.querySelector('span').getBoundingClientRect().top + 1));
      if (w === 390 && id === 'health') out.dl = await p.evaluate(() => document.getElementById('dl-panel').innerText); }
    await p.context().close(); }
  await b.close(); console.log(JSON.stringify(out));
})().catch(e => { console.error(e); process.exit(1); });
"""


def test_owner_pages_fit_phone_and_tablet(server):
    r = _node(OW_JS, server, json.dumps(OW_PAGES), json.dumps(OW_MOCKS))
    assert r.returncode == 0, r.stderr[-3000:]
    o = json.loads(r.stdout.strip().splitlines()[-1])
    assert o["over"] == {}
    assert len(o["kpi"]) == 5 and all(o["kpi"])                       # 數字在上、說明在下
    assert "12/24 08:21" in o["dl"] and "00:21" not in o["dl"]        # 帳本存 UTC，畫面是台北時間


def test_member_page_has_no_owner_style():
    import assets
    with open(os.path.join(os.path.dirname(__file__), "..", "templates", "dashboard.html"), encoding="utf-8") as fh:
        m = assets.strip_owner_only(fh.read())
    assert m.count("</head>") == 1 and ".ow-td" not in m and ".mem-kpi{" not in m and ".crw-card{" not in m


__all__ = [n for n in dir() if n.startswith("test_")]
