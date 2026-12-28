"""2026-12-28 雷達：名單的毛利率、營業利益率、累計 EPS、市值欄位與會員側欄（官方存檔）。
由 tests/test_radar_1220_browser.py 匯入執行。股票是測試用假名，數字只用來驗證換算與畫面。"""
import json

import pytest

from tests.test_landing_browser import _node

DAY = "2026-12-24"


def _rows():
    base = {"sector": "半導體業", "period": "11511", "mk": "TSE", "revenue_yi": 12.0, "yoy": 10.0, "mom": 1.0, "cum_yoy": 8.0, "pe": 15.0, "pb": 2.0,
            "yield": 3.0, "yield_anomaly": False, "has_signal": False}
    return [{**base, "code": "9901", "name": "測試股A", "score": 90, "gm": 45.25, "om": 20.5, "eps": 6.5, "cap": 1234.5},
            {**base, "code": "9902", "name": "測試股B", "score": 80, "gm": 8.04, "om": -3.21, "eps": -0.75, "cap": 45.6, "pe": None},
            {**base, "code": "9903", "name": "測試股C", "score": 70}]


def _official():
    months = [{"period": f"{2024 + (m + 11) // 12}-{(m + 11) % 12 + 1:02d}", "revenue": 100000 + m * 1000 if m != 10 else None, "cum": None,
               "yoy": 5.0 + m if m != 10 else None, "mom": 1.0, "cum_yoy": 9.5} for m in range(24)]
    ps = ["2025Q3", "2025Q4", "2026Q1", "2026Q2", "2026Q3"]
    q = [{"period": p, "gm": g, "om": 20.0, "nm": 15.0, "eps": e, "cum": {"eps": e}, "debt": 40.0, "current": 180.0, "bvps": 30.5, "equity": 1e6, "roe_ytd": 12.3}
         for p, g, e in zip(ps, (40.0, None, 42.0, 43.0, 45.5), (2.0, None, 2.1, 2.2, 2.5))]
    v = lambda c, lo, md, hi: {"cur": c, "min": lo, "median": md, "max": hi, "n": 40, "pctile": None}
    return {"revenue": {"months": months, "ttm": None, "years": [], "from": months[0]["period"]}, "quarters": {"quarters": q, "eps_ttm": {"to": "2026Q3", "value": 8.8}, "years": []},
            "valuation": {"from": "2026-11-02", "to": DAY, "n": 40, "pe": v(15.0, 12.0, 14.0, 18.0), "pb": v(2.0, 1.5, 1.8, 2.2), "yield_pct": None}}



def _cmp():
    q = {"period": "2026Q3", "cum": {"eps": 6.5}, "gm_ytd": 45.25, "om_ytd": 20.5, "debt": 40.0, "bvps": 30.5}
    a = {"info": {"name": "測試股A", "close": 50.0, "quote_date": DAY, "change_pct": 1.0, "sector": "半導體業"}, "board_holding": {"issued": 2e9},
         "valuation": {"pe": 15.0, "pb": 2.0, "yield_pct": 3.0, "date": DAY}, "monthly_revenue": {"yoy_pct": 10.0, "mom_pct": 1.0, "cum_yoy_pct": 8.0, "period": "11511"},
         "fin_series": {"revenue_table": {"months": [{"period": "2026-10", "revenue": 9e5}, {"period": "2026-11", "revenue": 1.2e6}]}, "quarters": {"quarters": [q], "eps_ttm": {"to": "2026Q3", "value": 8.8}}}}
    b = {"info": {"name": "測試股B", "close": 20.0, "quote_date": DAY}, "valuation": {"yield_pct": 18.2},
         "fin_series": {"revenue_table": None, "quarters": {"quarters": [{"period": "2026Q2", "cum": {"eps": -1.5}, "gm_ytd": None, "om_ytd": -3.0, "debt": None}], "eps_ttm": None}}}
    return {"9901": a, "9902": b}


JS = r"""
const { chromium } = require('playwright'); const A = JSON.parse(process.argv[2]), base = process.argv[3], out = {};
const scan = () => { const vis = e => e.checkVisibility() && getComputedStyle(e).visibility !== 'hidden', q = document.getElementById('f7-side'), bad = [];
  for (const e of q.querySelectorAll('b,small,span,td,th,p,h3')) { if (!vis(e) || e.children.length || !e.textContent.trim() || e.closest('.sr')) continue; const r = e.getBoundingClientRect(); if (r.width && (r.right > innerWidth + 1 || r.left < -1) && !e.closest('.rd-tw')) bad.push(e.textContent.slice(0, 20)); }
  return { over: document.documentElement.scrollWidth - innerWidth, bad }; };
(async () => { const b = await chromium.launch(), errs = [];
  await Promise.all([['light', 820, 1048], ['dark', 390, 844], ['dark', 1440, 900]].map(async ([theme, w, h]) => {
    const c = await b.newContext({ viewport: { width: w, height: h }, colorScheme: theme, hasTouch: w < 1000, isMobile: w < 768, reducedMotion: 'reduce', serviceWorkers: 'block' }), p = await c.newPage();
    p.on('pageerror', e => errs.push(e.message)); await p.addInitScript(t => { localStorage.setItem('dashTheme', t); localStorage.setItem('dashThemeV3', '1'); }, theme);
    await p.route('**/api/**', r => { const u = new URL(r.request().url()).pathname, J = x => r.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(x) });
      if (u === '/api/fundamentals_radar') return J(A.radar);
      if (u.startsWith('/api/finmind/stock/')) return J(u.endsWith('9901') ? { public_only: true, official: A.official, failed: [] } : { public_only: true, official: { revenue: { months: [] }, quarters: { quarters: [] }, valuation: null }, failed: [] });
      return r.fulfill({ status: 503, contentType: 'application/json', body: '{}' }); });
    await p.goto(base + '/', { waitUntil: 'domcontentloaded' }); await p.waitForFunction(() => typeof lzLoad === 'function'); await p.evaluate(() => lzLoad('mkt'));
    await p.evaluate(() => { document.documentElement.classList.remove('is-owner'); go('radar'); }); await p.waitForSelector('#f7-listc tr[data-c]');
    const o = out[w] = {}; await p.click('#f7-listc tr[data-c="9901"]'); await p.waitForSelector('#f7-side .rd-chart svg'); await p.waitForTimeout(350);
    o.side = await p.evaluate(() => document.getElementById('f7-side').innerText); o.hex = await p.$$eval('#f7-side .rd-hex', x => x.length); o.scan = await p.evaluate(scan);
    o.path = await p.$eval('#f7-side .rd-chart path[stroke="var(--ink)"]', e => (e.getAttribute('d').match(/M/g) || []).length); o.bars = await p.$$eval('#f7-side .rd-chart rect', x => x.filter(e => +e.getAttribute('height') > 0).length); o.ax = await p.$$eval('#f7-side .rd-chart text', x => x.map(e => e.textContent));
    if (process.argv[4]) { await p.screenshot({ path: process.argv[4] + w + '.png' }); await p.evaluate(() => { const s = document.querySelector('#f7-side .rd-sb'); (s.scrollHeight > s.clientHeight + 4 ? s : document.getElementById('f7-side')).scrollTop = 520; }); await p.waitForTimeout(80); await p.screenshot({ path: process.argv[4] + w + 'b.png' }); }
    await p.evaluate(() => { f7Sheet(false); _f7.cols = F7_COLS.map(c => c[0]); _f7.sk = 'cap'; _f7.sd = -1; f7Refresh(); });
    o.order = await p.evaluate(() => _f7.L.map(r => r.code)); o.rows = await p.$$eval('#f7-listc tr[data-c]', T => Object.fromEntries(T.map(t => [t.dataset.c, Object.fromEntries([...t.querySelectorAll('td[data-l]')].map(d => [d.dataset.l, d.textContent]))])));
    await p.evaluate(() => f7Pick('9903')); await p.waitForTimeout(250); o.none = await p.evaluate(() => document.getElementById('f7-side').innerText);
    if (w === 1440) { await p.evaluate(() => { _f7.cols = null; f7Refresh(); }); o.wide = await p.evaluate(() => { const t = document.querySelector('.rd-tw'); return t.scrollWidth - t.clientWidth; }); if (process.argv[4]) await p.screenshot({ path: process.argv[4] + 'list.png' }); }
    await c.close(); }));
  await Promise.all([['light', 820, 1048], ['dark', 390, 844]].map(async ([theme, w, h]) => {
    const c = await b.newContext({ viewport: { width: w, height: h }, colorScheme: theme, isMobile: w < 768, hasTouch: true, reducedMotion: 'reduce', serviceWorkers: 'block' }), p = await c.newPage();
    p.on('pageerror', e => errs.push('cp ' + e.message)); await p.addInitScript(t => { localStorage.setItem('dashTheme', t); localStorage.setItem('dashThemeV3', '1'); }, theme);
    await p.route('**/api/**', r => r.fulfill({ status: 503, contentType: 'application/json', body: '{}' }));
    await p.goto(base + '/', { waitUntil: 'domcontentloaded' }); await p.waitForFunction(() => typeof lzLoad === 'function'); await p.evaluate(() => lzLoad('stk'));
    await p.evaluate(D => { const t = Date.now(), B = f => ['2026-12-21', '2026-12-22', '2026-12-23', '2026-12-24'].map((d, i) => ({ d, c: 100 + f * i }));
      for (const [k, d] of Object.entries(D)) _cp.s[k] = { st: 'ok', d, t, bars: B(k === '9901' ? 2 : -1), raw: k === '9902' }; cpLoad = () => {}; _cp.codes = Object.keys(D); go('compare'); cpDraw(); }, A.cmp);
    await p.waitForSelector('.cp-t'); await p.waitForTimeout(250);
    out['cp' + w] = await p.evaluate(() => ({ t: Object.fromEntries([...document.querySelectorAll('.cp-t tbody tr:not(.cp-g)')].map(r => [r.cells[0].innerText, [...r.cells].slice(1).map(c => c.innerText.replace(/\s+/g, ' ').trim())])), over: document.documentElement.scrollWidth - innerWidth }));
    if (process.argv[4]) { await p.evaluate(() => document.querySelector('.cp-t').scrollIntoView()); await p.waitForTimeout(80); await p.screenshot({ path: process.argv[4] + 'cp' + w + '.png' }); } await c.close(); }));
  out.errs = errs; console.log('OUT' + JSON.stringify(out)); await b.close(); })().catch(e => { console.error(e); process.exit(1); });
"""


@pytest.fixture(scope="module")
def ro(server):
    import os
    data = {"radar": {"kind": "all", "count": 3, "rows": _rows(), "yield_anomaly_pct": 15.0, "generated_at": f"{DAY} 15:30", "valuation_dates": {"TSE": DAY, "OTC": DAY},
                      "valuation_missing_markets": [], "valuation_missing": False, "valuation_stale_markets": [], "fin_period": "2026Q3", "cap_dates": {"TSE": DAY}}, "official": _official(), "cmp": _cmp()}
    r = _node(JS, json.dumps(data), server, os.environ.get("RO_SHOT", ""), timeout=150)
    assert r.returncode == 0, r.stderr[-3000:]
    return json.loads(r.stdout.split("OUT", 1)[1])


def test_radar_list_shows_official_finance_columns(ro):
    assert not ro["errs"], ro["errs"]
    for w in ("820", "390", "1440"):
        o = ro[w]
        assert o["order"] == ["9901", "9902", "9903"]                               # 市值大到小，沒有市值的排最後
        a, b, c = (o["rows"][k] for k in ("9901", "9902", "9903"))
        assert (a["毛利率"], a["營業利益率"], a["累計 EPS"], a["市值（億）"]) == ("45.3%", "20.5%", "6.50", "1,235")
        assert (b["毛利率"], b["營業利益率"], b["累計 EPS"], b["市值（億）"]) == ("8.0%", "-3.2%", "-0.75", "45.6")
        assert {c[k] for k in ("毛利率", "營業利益率", "累計 EPS", "市值（億）")} == {"—"}
    assert ro["1440"]["wide"] <= 0                                                   # 桌機預設欄位一屏放得下


def test_member_side_panel_uses_official_history(ro):
    for w in ("820", "390", "1440"):
        o, t = ro[w], ro[w]["side"]
        assert o["hex"] == 0 and "六面向" not in t and "FinMind" not in t
        for frag in ("財報重點", "2026 Q3 累計", "2026 Q3 季末", "單季獲利", "月營收趨勢", "估值區間", "已累積 40 天", "滿 120 天才算百分位", "1,235 億"):
            assert frag in t, (w, frag)
        assert "年增 +25.0%・近四季 8.80 元" in t                                    # 2.5 ÷ 去年同季 2.0
        assert o["path"] == 2 and o["bars"] == 23                                    # 中間缺一個月：線斷開、不補柱子
        assert o["scan"]["over"] <= 0 and not o["scan"]["bad"], (w, o["scan"])
        assert o["ax"][:3] == ["最高 1.2 億", "+28%", "0%"]                                 # 兩種單位各有刻度
        n = o["none"]
        assert "財報重點" in n and "單季獲利" not in n and "估值區間" not in n and "null" not in n and "undefined" not in n and "NaN" not in n


def test_compare_table_shows_finance_side_by_side(ro):
    for w in ("cp820", "cp390"):
        t = ro[w]["t"]
        assert t["市值"] == ["1,000 億", "—"] and t["單月營收"] == ["12 億 2026-11", "—"]
        assert t["每股盈餘（累計）"] == ["6.50 2026 Q3 累計", "-1.50 2026 Q2 累計"]             # 季別不同：各自標明
        assert t["近四季每股盈餘"] == ["8.80 到 2026 Q3", "—"] and t["毛利率（累計）"][1] == "—" and t["負債比率"] == ["40.0% 2026 Q3 季末", "—"]
        assert "待核對" in t["殖利率"][1] and "待核對" not in t["殖利率"][0]
        assert "未還原除權息" in t["同期最大跌幅"][1] and "未還原" not in t["同期最大跌幅"][0]
        assert ro[w]["over"] <= 0


__all__ = ["ro"] + [n for n in dir() if n.startswith("test_")]
