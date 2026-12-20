"""2026-12-20 外部工程審查（介面）瀏覽器行為測試：U01 部位試算器、U02 掃描卡五種狀態、U03 回測頁鍵盤操作。
需要 node＋playwright（CI 由獨立的瀏覽器工作安裝；設 REQUIRE_BROWSER=1 時找不到瀏覽器會失敗而不是略過）。
所有 API 都在瀏覽器端攔截回假資料，不連外網、不寫任何資料。"""
import json
import os
import socket
import threading

import pytest

from tests.test_landing_browser import _have_playwright, _node  # noqa: F401

pytestmark = pytest.mark.skipif(not _have_playwright(), reason="需要 node＋playwright")

_RISK = {"per_trade_pct": 2.0, "daily_new_pct": 6.0, "portfolio_hard_cap_pct": 15.0, "max_positions": 5, "exdiv_block_days": 3}
_NEXT = {"at": "2099-12-21T06:00:00+08:00", "name": "清晨複掃"}
_FUN = {"universe": 1216, "examined": 1203, "passed": 1174}
SC = {
    # 公開端點實際的樣子：候選／正式訊號數只給站主（found、sent 都是 null）
    "night": {"ok": True, "next_scan": _NEXT, "index": [], "risk": _RISK, "final": None,
              "scan": dict(_FUN, date="2026-12-18 22:05", data_date="2026-12-18", found=None, sent=None,
                           batch={"name": "夜間複掃", "final": False})},
    "unknown": {"ok": True, "next_scan": _NEXT, "index": [], "risk": _RISK, "final": None,
                "scan": dict(_FUN, date="2026-12-18 22:05", data_date="2026-12-18", found=None, sent=None, batch=None)},
    # 已確認 0 檔（站主視角或日後公開時）：08:20 定案完成，正式訊號 0
    "zero": {"ok": True, "next_scan": _NEXT, "index": [], "risk": _RISK,
             "final": {"session": "2026-12-18", "mode": "final", "sent": 0, "at": "x"},
             "scan": dict(_FUN, date="2026-12-18 08:36", data_date="2026-12-17", found=5, sent=0, final_confirmed=True,
                          batch={"name": "盤前定案", "final": True})},
    "scan_err": {"ok": True, "next_scan": _NEXT, "index": [], "risk": _RISK, "final": None, "scan": {"error": True}},
}

JS = r"""
const { chromium } = require('playwright');
(async () => {
  const [base, scJson] = process.argv.slice(2);
  const SC = JSON.parse(scJson), out = {};
  const b = await chromium.launch();
  const open = async (vw, first) => {
    const ctx = await b.newContext({ viewport: { width: vw, height: 900 } });
    const p = await ctx.newPage(); const st = { body: JSON.stringify(SC[first]) };
    await p.clock.install();
    await p.route('**/api/me', r => r.fulfill({ contentType: 'application/json', body: JSON.stringify({ login_enabled: true, user: null }) }));
    await p.route('**/api/public/pulse', r => r.fulfill({ contentType: 'application/json', body: '{}' }));
    await p.route('**/api/public/summary', r => r.fulfill({ contentType: 'application/json', body: st.body }));
    await p.goto(base + '/', { waitUntil: 'domcontentloaded' });
    await p.waitForFunction(() => { const e = document.getElementById('lp-scan-date'); return e && !/載入/.test(e.textContent); });
    return [p, st, ctx];
  };
  const next = async (p, st, key) => { const rv = await p.evaluate(() => +(document.getElementById('login-wall').dataset.rv || 0));
    st.body = JSON.stringify(SC[key]); await p.clock.runFor(301000);
    await p.waitForFunction(v => +(document.getElementById('login-wall').dataset.rv || 0) > v, rv, { timeout: 8000 }); };
  const card = p => p.evaluate(() => {
    const t = id => { const e = document.getElementById(id); return e ? e.textContent : null; };
    const vis = id => { const e = document.getElementById(id); return !!(e && !e.hidden && e.getClientRects().length); };
    const desc = k => { const e = document.querySelector(`.lp-fn-row[data-k="${k}"] .lp-fn-l span`); return e ? e.textContent : null; };
    return { h: t('lp-brief-h'), date: t('lp-scan-date'), next: t('lp-next'), bar: (document.querySelector('#login-wall .lp-bar') || {}).textContent,
             dq: vis('lp-dq') ? t('lp-dq') : '', sigk: t('lp-sig-k'), sig: t('lp-sig-n'), sst: t('lp-sig-st'),
             found: t('lp-fn-found'), foundD: desc('found'), sent: t('lp-fn-sent'), sentD: desc('sent'),
             barFirst: ((document.querySelector('#login-wall .lp-bar') || {}).firstElementChild || {}).textContent || '' };
  });
  // ---------- U02：五種狀態 ----------
  let [p, st, ctx] = await open(1280, 'night'); out.night = await card(p);
  await next(p, st, 'scan_err'); out.stale = await card(p); await ctx.close();
  [p, st, ctx] = await open(1280, 'unknown'); out.unknown = await card(p); await ctx.close();
  [p, st, ctx] = await open(1280, 'zero'); out.zero = await card(p); await ctx.close();
  [p, st, ctx] = await open(1280, 'scan_err'); out.err = await card(p); await ctx.close();
  // ---------- U01：部位試算器（桌機與手機寬度） ----------
  for (const vw of [1280, 390]) {
    [p, st, ctx] = await open(vw, 'night');
    const res = {};
    const read = () => p.evaluate(() => {
      const t = id => { const e = document.getElementById(id); return e ? e.textContent : null; };
      const w = document.getElementById('lp-c-warn');
      return { sh: t('lp-c-sh'), lots: t('lp-c-lots'), nv: t('lp-c-nv'), x: t('lp-c-x'), cash: t('lp-c-cash'), err: t('lp-c-err'),
               warn: w && !w.hidden && w.getClientRects().length ? w.textContent : '', note: t('lp-c-note'),
               labels: [...document.querySelectorAll('#lp-cal-out2 span, #lp-cal .lp-cal-out span')].map(e => e.textContent).join('｜') };
    });
    const setv = async (cap, pin, psl) => { for (const [id, v] of [['#lp-c-cap', cap], ['#lp-c-in', pin], ['#lp-c-sl', psl]]) { await p.fill(id, v); } return read(); };
    res.def = await setv('200000', '100', '95');
    res.narrow = await setv('200000', '100', '99.9');
    res.zero = await setv('0', '100', '95');
    res.neg = await setv('-5', '100', '95');
    res.stop = await setv('200000', '100', '100');
    res.nan = await setv('200000', 'abc', '95');
    // 鍵盤輸入：清空停損欄後逐字打入
    await setv('200000', '100', '95');
    await p.focus('#lp-c-sl'); await p.keyboard.press('Control+A'); await p.keyboard.press('Backspace'); await p.keyboard.type('99.9');
    res.kb = await read();
    res.overflow = await p.evaluate(() => { const w = document.getElementById('login-wall'), c = document.getElementById('lp-cal').getBoundingClientRect();
      return { sw: w.scrollWidth, cw: w.clientWidth, right: c.right, vw: innerWidth }; });
    out['calc' + vw] = res; await ctx.close();
  }
  // ---------- U03：回測頁（站主工具；測試直接打開頁面，API 全部攔截） ----------
  {
    const ctx2 = await b.newContext({ viewport: { width: 1280, height: 900 } });
    const q = await ctx2.newPage(); const bt = { n: 0, active: 0, maxActive: 0, codes: [] };
    await q.route('**/api/**', async r => {
      const u = new URL(r.request().url()).pathname;
      if (u === '/api/me') return r.fulfill({ contentType: 'application/json', body: JSON.stringify({ login_enabled: false, user: null }) });
      const m = u.match(/^\/api\/backtest\/(\d{4,6}[A-Z]?)$/);
      if (m) { bt.n++; bt.codes.push(m[1]); bt.active++; bt.maxActive = Math.max(bt.maxActive, bt.active);
        await new Promise(res => setTimeout(res, 700)); bt.active--;
        return r.fulfill({ contentType: 'application/json', body: JSON.stringify({ error: '測試用：資料不足' }) }).catch(() => {}); }
      return r.fulfill({ contentType: 'application/json', body: '{}' }).catch(() => {});
    });
    await q.goto(base + '/', { waitUntil: 'domcontentloaded' });
    await q.waitForFunction(() => typeof go === 'function');
    await q.evaluate(() => { document.documentElement.classList.add('is-owner'); window._ownerOnly = []; go('backtest');
      // 注意：正式畫面上這塊舊版單檔回測區被 15-style-v4.html 的 v7 規則整塊隱藏（#page-backtest>.pad>*:not(.x6)），
      // 實際看得到的是 34 段 b7 卡片；這裡只在測試中把舊版區塊顯示出來，驗證 20-body.html 的語意與行為。
      const st = document.createElement('style'); st.textContent = 'html body #page-backtest>.pad>*:not(.x6){display:block!important}#page-backtest #bt-form{display:flex!important}'; document.head.appendChild(st); });
    const o = {};
    o.chips = await q.evaluate(() => [...document.querySelectorAll('#bt-result .bt-chips > *')].map(e => e.tagName + ':' + e.getAttribute('type')));
    o.label = await q.evaluate(() => { const i = document.getElementById('bt-ticker'), l = i && i.labels && i.labels[0];
      return l ? { txt: l.textContent.trim(), vis: !!l.getClientRects().length && getComputedStyle(l).visibility !== 'hidden' && l.getBoundingClientRect().width > 1 } : null; });
    o.live = await q.evaluate(() => document.getElementById('bt-result').getAttribute('aria-live'));
    // Tab：從輸入欄往後找第一個快捷代號，焦點框要看得到
    await q.focus('#bt-ticker'); o.tabs = [];
    for (let i = 0; i < 6; i++) { await q.keyboard.press('Tab');
      const a = await q.evaluate(() => { const e = document.activeElement; const cs = getComputedStyle(e);
        return { tag: e.tagName, cls: e.className || '', txt: (e.textContent || '').trim().slice(0, 12), ow: cs.outlineStyle + ' ' + cs.outlineWidth }; });
      o.tabs.push(a); if (/bt-chip/.test(a.cls)) break; }
    // 空白鍵按快捷代號 → 發出一個回測
    const n0 = bt.n; await q.keyboard.press('Space'); await q.waitForTimeout(1200); o.space = { n: bt.n - n0, codes: bt.codes.slice(n0) };
    o.err = await q.evaluate(() => document.getElementById('bt-result').textContent);
    // 輸入欄按 Enter → 發出一個回測
    const n1 = bt.n; await q.fill('#bt-ticker', '2317'); await q.focus('#bt-ticker'); await q.keyboard.press('Enter'); await q.waitForTimeout(1200);
    o.enter = { n: bt.n - n1, codes: bt.codes.slice(n1) };
    // 連點執行鍵 3 次 → 只有一個工作
    const n2 = bt.n; bt.maxActive = 0; await q.fill('#bt-ticker', '2454');
    const btn = q.locator('#page-backtest button', { hasText: '執行回測' });
    await btn.click({ clickCount: 1 }); await btn.click({ clickCount: 1, force: true }); await btn.click({ clickCount: 1, force: true });
    await q.waitForTimeout(1500); o.multi = { n: bt.n - n2, maxActive: bt.maxActive };
    // 窄螢幕（390）與 200% 縮放（1280 → 640 CSS px）不超出畫面
    o.fit = {};
    for (const w of [390, 640]) { await q.setViewportSize({ width: w, height: 800 });
      o.fit[w] = await q.evaluate(() => ['bt-form', 'bt-ticker'].map(id => { const e = document.getElementById(id); return e ? Math.round(e.getBoundingClientRect().right) : 9999; })); }
    out.bt = o; await ctx2.close();
  }
  console.log(JSON.stringify(out));
  await b.close();
})().catch(e => { console.error(e); process.exit(1); });
"""


@pytest.fixture(scope="module")
def server():
    from werkzeug.serving import make_server
    os.environ.setdefault("DISABLE_SCHEDULER", "1")
    import app as A
    s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
    srv = make_server("127.0.0.1", port, A.app, threaded=True)
    t = threading.Thread(target=srv.serve_forever, daemon=True); t.start()
    yield f"http://127.0.0.1:{port}"
    srv.shutdown()


@pytest.fixture(scope="module")
def ui(server):
    r = _node(JS, server, json.dumps(SC, ensure_ascii=False))
    assert r.returncode == 0, r.stderr[-3000:]
    return json.loads(r.stdout.strip().splitlines()[-1])


def test_u03_backtest_keyboard_and_single_job(ui):
    o = ui["bt"]
    assert o["chips"] == ["BUTTON:button"] * 4, o["chips"]
    assert o["label"] and "股票代號" in o["label"]["txt"] and o["label"]["vis"], o["label"]
    assert o["live"] == "polite"
    last = o["tabs"][-1]
    assert "bt-chip" in last["cls"] and not last["ow"].startswith("none"), o["tabs"]   # Tab 到得了，焦點框看得到
    assert o["space"] == {"n": 1, "codes": ["2330"]} and "資料不足" in o["err"]
    assert o["enter"] == {"n": 1, "codes": ["2317"]}
    assert o["multi"]["n"] == 1 and o["multi"]["maxActive"] == 1, o["multi"]          # 連點只發一個工作
    assert all(r <= 390 for r in o["fit"]["390"]) and all(r <= 640 for r in o["fit"]["640"]), o["fit"]
