"""2026-12-28 財經日曆（templates/dashboard/34e、15m）：一句話重點、日期列、時間線、月曆、清單，只讀 /api/calendar/feed。
用瀏覽器守住：各尺寸與深淺色的文字不重疊、不出界；缺值、等待數字、沿用、讀取失敗都照實寫，不補值；
會員只看到這次回應裡自己的自選股事件；同一段日期只讀一次；時間往前走不重畫；鍵盤可換天；總覽用同一份資料。
公司名稱與數字都是虛構。檔名不以 test_ 開頭：由 tests/test_ui_audit_1220_browser.py 匯入執行（已在瀏覽器工作的清單內）。"""
import datetime as dt
import json

import pytest

from tests.test_landing_browser import _have_playwright, _node
from tests.test_ui_audit_1220_browser import server  # noqa: F401  （共用同一個測試伺服器）

pytestmark = pytest.mark.skipif(not _have_playwright(), reason="需要 node＋playwright")
SIZES = [(320, 640), (390, 844), (768, 954), (820, 1048), (1024, 1240), (1440, 900)]
AS_OF = "2026-12-28T07:02:11+08:00"


def _e(cat, d, title, time=None, **k):
    s = k.pop("src", ("測試來源", "https://example.gov/"))
    e = {"id": f"{cat}:{k.get('code') or title}:{d}", "date": d, "time": time, "tz_note": None, "country": "TW", "period": None, "imp": None, "prev": None,
         "est": None, "est_src": None, "actual": None, "unit": "", "digits": 2, "prev_revised": None, "status": "scheduled", "code": None, "name": None,
         "hist_key": None, "mine": False, "stale": False, "cat": cat, "title": title, "detail": {}, "check": {"state": "official", "label": "官方日程", "note": None},
         "source": {"name": s[0], "url": s[1], "as_of": AS_OF}}
    e.update(k)
    return e


def events():
    m = lambda d, t, ti, **k: _e("macro", d, ti, t, **{"unit": "%", "hist_key": "k_" + ti, **k})
    out = [m("2026-12-28", "09:00", "工業生產年增率", period="11 月", imp=2, prev=8.21, prev_revised=8.35, actual=9.02, status="released", detail={"what": "工廠產出變化"}),
           m("2026-12-28", "14:00", "經常性薪資年增率", period="10 月", imp=1, prev=2.71),
           _e("macro", "2026-12-28", "景氣對策信號", "16:00", period="11 月", imp=3, prev=34, unit="分", digits=0, hist_key="k_light",
              detail={"what": "38 分以上紅燈、32～37 黃紅燈、23～31 綠燈、17～22 黃藍燈、16 以下藍燈", "next": {"date": "2027-01-27", "time": "16:00"}}),
           m("2026-12-28", "21:30", "耐用品訂單月增率", period="11 月", imp=2, prev=0.4, country="US", stale=True, hist_key=None),
           _e("macro", "2026-12-29", "經濟諮商會消費者信心", "23:00", period="12 月", imp=2, country="US", detail={"no_value": "數值有授權限制，只列公布時間"}),
           m("2026-12-31", "21:30", "初領失業救濟金", period="12/26 當週", imp=2, prev=21.4, country="US"),
           m("2026-12-31", "21:30", "續領失業救濟金", period="12/19 當週", imp=1, prev=186.8, country="US"),
           m("2027-01-07", "16:00", "CPI 年增率", period="12 月", imp=3, prev=1.98),
           _e("hol", "2027-01-01", "台股休市（開國紀念日）", imp=2, detail={"kind": "closed", "market": "TW"}),
           _e("rev", "2027-01-11", "月營收申報截止", imp=2, period="12 月", detail={"done": 0, "total": 1968, "moved_from": "2027-01-10"}),
           _e("disp", "2026-12-28", "測試股丙 開始處置", code="9903", name="測試股丙", detail={"from": "2026-12-28", "to": "2027-01-11"}),
           _e("ex", "2026-12-29", "測試股甲 除息", code="9901", name="測試股甲", mine=True, detail={"cash": 2.5, "stock": None, "yield_pct": 1.81}),
           _e("conf", "2026-12-30", "測試股名稱很長的那一檔 法說會", "14:00", code="9902", name="測試股名稱很長的那一檔", mine=True, detail={"online": True})]
    out += [_e("ex", "2026-12-29", f"測試股{c} 除息", code=f"99{20 + i}", name=f"測試股{c}", detail={"cash": 1 + i / 10}) for i, c in enumerate("子丑寅卯辰")]
    return sorted(out, key=lambda e: (e["date"], e["time"] or "99"))


def feed(a="2026-10-19", b="2027-06-26", now="2026-12-28T14:32:00+08:00", ev=None, **k):
    ev = events() if ev is None else ev
    src = [{"key": n, "name": n, "status": s, "as_of": AS_OF if s in ("ok", "stale") else None, "next_at": None, "note": t, "cats": []}
           for n, s, t in (("us_fred", "ok", None), ("證交所除權除息預告表", "ok", None), ("主計總處", "ok", None), ("日本央行", "not_configured", None), ("est", "not_configured", None))]
    r = {"from": a, "to": b, "today": now[:10], "now": now, "events": [e for e in ev if a <= e["date"] <= b], "next_event": None,
         "mine_next": [e for e in ev if e["mine"] and e["date"] >= now[:10]][:8], "window": {"from": "2026-10-19", "to": "2027-06-26"}, "counts": {}, "sources": src}
    r.update(k)
    return r


def _fix():
    pub = [dict(e, mine=False) for e in events()]
    bad = feed()
    bad["sources"][1].update(status="stale", note="這次沒有更新，沿用 12/24 17:52 的資料")
    bad["sources"][2].update(status="missing", note="還沒有取得資料")
    pts = [{"period": (dt.date(2024, 12, 1) + dt.timedelta(days=31 * i)).strftime("%Y-%m"), "value": 30 + i % 9, "released_at": None} for i in range(24)]
    # 剛上線：官方名單都還沒抓到，只有本機規則推算的事件（台股休市、申報截止）
    first = feed(ev=[e for e in events() if e["cat"] in ("hol", "rev")], sources=[{"key": k, "name": k, "status": s, "as_of": None, "next_at": None, "note": "還沒有取得資料" if s == "missing" else None, "cats": c}
                 for k, s, c in (("us_fred", "missing", ["macro"]), ("tw_cpi", "missing", ["macro"]), ("ex", "missing", ["ex"]), ("conf", "missing", ["conf"]), ("rules", "ok", ["hol", "rev"]), ("est", "not_configured", ["macro"]))])
    return {"first": first, "std": feed(), "none": feed(ev=pub), "bad": bad, "nomine": feed(ev=pub, mine_unavailable=True), "sat": feed(now="2027-01-02T10:00:00+08:00"),
            "empty": feed(ev=[]), "h": {"key": "k_light", "title": "景氣對策信號", "unit": "分", "digits": 0, "freq": "M", "points": pts, "stale": False, "as_of": AS_OF}}


JS = r"""
const { chromium } = require('playwright'), fs = require('fs');
(async () => {
  const [base, file, sizes] = process.argv.slice(2), F = JSON.parse(fs.readFileSync(file, 'utf8')), b = await chromium.launch(), out = { scan: {}, low: {} }, errs = [];
  const open = async (w, h, v, o = {}) => {
    const ctx = await b.newContext({ viewport: { width: w, height: h }, hasTouch: w < 1100, isMobile: w < 768, reducedMotion: 'reduce' }), p = await ctx.newPage(); p.feed = []; p.hist = []; p.st = o;
    await ctx.addInitScript(([t, x]) => { try { localStorage.setItem('dashTheme', t); localStorage.setItem('dashThemeV3', '1'); if (x) localStorage.setItem('cxV', JSON.stringify(x)); } catch (e) {} }, [o.t || 'light', o.cx || null]);
    await p.clock.setFixedTime(new Date('2026-12-28T06:32:00Z')); p.on('pageerror', e => errs.push([v, w, String(e)].join(' ')));
    await p.route(/fonts\.(googleapis|gstatic)\.com/, r => r.abort());
    await p.route('**/api/**', r => { const U = new URL(r.request().url()), u = U.pathname, J = (x, s = 200) => r.fulfill({ status: s, contentType: 'application/json', body: JSON.stringify(x) });
      if (u === '/api/me') return J(o.owner ? { login_enabled: false, user: null } : { login_enabled: true, user: { id: 1, name: '測試會員', email: 'a@example.com', status: 'approved', is_admin: false } });
      if (u === '/api/calendar/feed') { const a = U.searchParams.get('from'), z = U.searchParams.get('to'); p.feed.push(a + '~' + z); if (o.fail) return J({ error: 'x', load_failed: true }, 503); const D = F[v]; return J({ ...D, from: a, to: z, events: D.events.filter(e => e.date >= a && e.date <= z) }); }
      if (u === '/api/calendar/history') { p.hist.push(U.searchParams.get('key')); return U.searchParams.get('key') === 'k_light' ? J(F.h) : J({ error: 'x' }, 404); }
      if (u === '/api/my/watchlist') return J({ items: v === 'none' ? [] : [{ ticker: '9901.TW', code: '9901', name: '測試股甲' }] });
      if (u === '/api/state') return J({ signals: [], market_overview: {} });
      return J({ ok: false, error: 'test' }, 503); });
    await p.goto(base + '/', { waitUntil: 'domcontentloaded' }); await p.waitForFunction(() => typeof c7Load === 'function'); if (o.stay) return p;
    await p.evaluate(() => go('calendar')); await p.waitForFunction(() => typeof _cx !== 'undefined' && (_cx.M || _cx.err) && !_cx.busy, null, { timeout: 15000 }); await p.waitForTimeout(200); return p; };
  /* 文字框兩兩不重疊、不出界、不被自己的格子切掉；對比至少 4.5 */
  const scan = sel => {
    const H = document.querySelector(sel), C = document.getElementById('content'), W = innerWidth, M = [], bad = new Set(), tw = document.createTreeWalker(H, 4);
    while (tw.nextNode()) { const n = tw.currentNode, e = n.parentElement; if (!n.textContent.trim() || e.closest('script,style,.nv-sr,title') || !e.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true })) continue;
      const q = document.createRange(); q.selectNodeContents(n); const B = e.closest('button,li,dd,p'), k = B && B.getBoundingClientRect();
      for (const r of q.getClientRects()) { if (r.width < 2 || r.height < 2) continue; const t = n.textContent.trim().slice(0, 14); if (r.left < -1 || r.right > W + 1) bad.add('出界：' + t); if (k && (r.left < k.left - 1.5 || r.right > k.right + 1.5)) bad.add('超出格子：' + t); M.push({ x: r.left, r: r.right, y: r.top, b: r.bottom, t, e }); } }
    M.forEach((a, i) => { for (const c of M.slice(i + 1)) if (a.e !== c.e && Math.min(a.r, c.r) - Math.max(a.x, c.x) > 1 && Math.min(a.b, c.b) - Math.max(a.y, c.y) > 3) bad.add(a.t + ' × ' + c.t); });
    const cv = document.createElement('canvas').getContext('2d', { willReadFrequently: true }), px = c => { cv.clearRect(0, 0, 1, 1); cv.fillStyle = c; cv.fillRect(0, 0, 1, 1); return [...cv.getImageData(0, 0, 1, 1).data]; }, L = c => { const f = c.slice(0, 3).map(v => (v /= 255) <= .03928 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4); return .2126 * f[0] + .7152 * f[1] + .0722 * f[2]; }, low = new Set();
    for (const m of M) { let x = m.e, o = 1; for (let y = m.e; y; y = y.parentElement) o *= +getComputedStyle(y).opacity; while (x && px(getComputedStyle(x).backgroundColor)[3] < 200) x = x.parentElement; const bg = px(x ? getComputedStyle(x).backgroundColor : '#fff'), f = px(getComputedStyle(m.e).color).map((v, i) => i < 3 ? v * o + bg[i] * (1 - o) : v), a = L(f), c = L(bg), k = (Math.max(a, c) + .05) / (Math.min(a, c) + .05); if (k < 4.5) low.add(m.t + ' ' + k.toFixed(2)); }
    return { n: M.length, bad: [...bad], low: [...low], sw: C.scrollWidth - C.clientWidth }; };
  const T = (p, s = '#c7') => p.evaluate(s => document.querySelector(s).innerText.replace(/\s+/g, ' ').trim(), s);
  for (const [w, h] of JSON.parse(sizes)) for (const t of ['light', 'dark']) { if (t === 'dark' && ![390, 820, 1440].includes(w)) continue;
    const p = await open(w, h, 'std', { t }), k = `${w} ${t}`; out.scan[k + ' 週'] = await p.evaluate(scan, '#c7');
    await p.click('#cx-say [data-cx=go]'); await p.waitForFunction(() => document.querySelector('#cx-x .rm'), null, { timeout: 8000 }); await p.waitForTimeout(150); out.scan[k + ' 展開'] = await p.evaluate(scan, '#c7');
    await p.click('#cx-pick [data-d="2026-12-29"]'); await p.click('[data-cx=grp]'); await p.waitForTimeout(80); out.scan[k + ' 群組'] = await p.evaluate(scan, '#c7');
    for (const v of ['month', 'list']) { await p.click(`[data-cx=view][data-v=${v}]`); await p.waitForFunction(() => !_cx.busy); await p.waitForTimeout(200); out.scan[`${k} ${v}`] = await p.evaluate(scan, '#c7'); }
    { await p.evaluate(() => { document.querySelector('#cx-src details').open = true; }); await p.waitForTimeout(80); out.scan[k + ' 來源'] = await p.evaluate(scan, '#cx-src'); }
    await p.context().close(); }
  /* 內容與請求 */
  { const p = await open(1440, 900, 'std'); out.std = { say: await T(p, '#cx-say'), main: await T(p, '#cx-main'), mine: await T(p, '#cx-my'), src: await T(p, '#cx-src'), feed: [...p.feed] };
    out.rows = await p.evaluate(() => Object.fromEntries([...document.querySelectorAll('#cx-main [data-cx=ev]')].map(b => [b.querySelector('.cx-m b').textContent.trim().split(' ')[0], [...b.querySelectorAll('.cx-v')].map(v => [...v.querySelectorAll('b,small')].map(x => [...x.childNodes].filter(n => n.className !== 'nv-sr').map(n => n.textContent).join('')).join(' '))])));
    out.order = await p.evaluate(() => [...document.querySelectorAll('#cx-main .cx-l>li')].map(l => l.className.includes('cx-now') ? '現在' : l.querySelector('.cx-t').textContent.trim()));
    /* 時間往前走一分鐘：清單的節點還在，不重畫、不重抓 */
    out.keep = await p.evaluate(() => { const n = document.querySelector('#cx-main .cx-l'), c = document.querySelector('.cx-now').textContent; _cx.M.p0 -= 60e3; cxTick(); return [n.isConnected, c, document.querySelector('.cx-now').textContent]; });
    /* 時刻到了、數字還沒來：改寫「等待數字」，不寫「尚未公布」 */
    out.late = await p.evaluate(() => { _cx.M.p0 -= 90 * 60e3; cxDraw(); return document.getElementById('cx-main').innerText.replace(/\s+/g, ' '); }); out.feed1 = p.feed.length;
    await p.evaluate(() => { _cx.M.p0 += 91 * 60e3; cxDraw(); }); await p.click('[data-cx=ev][data-id*="景氣"]'); await p.waitForFunction(() => document.querySelector('#cx-x .rm')); await p.waitForTimeout(100); out.open = await T(p, '#cx-x'); out.hist = [...p.hist];
    await p.click('[data-cx=ev][data-id*="景氣"]'); await p.click('[data-cx=ev][data-id*="景氣"]'); await p.waitForTimeout(100); out.hist2 = p.hist.length;
    await p.click('[data-cx=ev][data-id*="經常性"]'); await p.waitForTimeout(250); out.nohist = await T(p, '#cx-x');
    /* 方向鍵換天，焦點跟著走；跨週會翻頁 */
    await p.focus('#cx-pick [data-d="2026-12-28"]'); await p.keyboard.press('ArrowRight'); await p.waitForTimeout(100); const A = () => p.evaluate(() => [_cx.sel, document.activeElement.dataset.d]); out.right = await A(); await p.keyboard.press('ArrowLeft'); await p.keyboard.press('ArrowLeft'); await p.waitForTimeout(300); out.left = await A();
    /* 篩選與記憶：只存看法與條件，不存任何事件或代號 */
    await p.click('[data-cx=today]'); await p.click('[data-cx=kind][data-v=mine]'); await p.waitForTimeout(80); out.kind = await T(p, '#cx-main'); await p.click('[data-cx=clear]'); await p.click('[data-cx=cond]'); await p.click('[data-cxk=c][data-cxv=US]'); await p.waitForTimeout(80); out.cond = await T(p, '#cx-main'); out.ls = await p.evaluate(() => [localStorage.getItem('cxV'), Object.values(localStorage).join('|')]);
    await p.context().close(); }
  /* 月曆只多抓沒有的日期；清單延長也是 */
  { const p = await open(1440, 900, 'std', { cx: { v: 'month' } }); await p.waitForFunction(() => !_cx.busy && document.querySelectorAll('#cx-pick .cx-c').length === 35); out.month = { feed: [...p.feed], n: await p.evaluate(() => document.querySelectorAll('#cx-pick .cx-c').length) }; await p.click('[data-cx=view][data-v=week]'); await p.waitForTimeout(150); out.month.after = p.feed.length; await p.context().close(); }
  for (const v of ['none', 'nomine', 'bad', 'sat', 'empty', 'first']) { const p = await open(390, 844, v); await p.waitForTimeout(250); out[v] = { say: await T(p, '#cx-say'), all: await T(p), scan: await p.evaluate(scan, '#c7'), sel: await p.evaluate(() => _cx.sel) }; await p.context().close(); }
  /* 第一次就無法讀取：寫原因、可重試，不留假內容；讀過之後失敗：留著舊內容並寫取得時間 */
  { const p = await open(390, 844, 'std', { fail: 1 }); out.fail = await T(p, '#cx-main'); p.st.fail = 0; await p.click('[data-cx=retry]'); await p.waitForFunction(() => _cx.M); await p.waitForTimeout(100); out.retry = await T(p, '#cx-main'); p.st.fail = 1; await p.evaluate(() => cxGet(1)); out.kept = [await T(p, '#cx-er'), (await T(p, '#cx-main')).includes('景氣對策信號')]; await p.context().close(); }
  /* 手機日期列寫「等 N 項」：點開停在那個時刻，全部名稱都看得到 */
  { const p = await open(390, 844, 'std'); const s = '#cx-main .cx-rs [data-n="1"]'; out.many = { txt: (await p.evaluate(s => [...document.querySelectorAll(s)].map(e => e.innerText.replace(/\s+/g, ' ')), s)) };
    await p.click(s); await p.waitForTimeout(500); Object.assign(out.many, { main: await T(p, '#cx-main'), sel: await p.evaluate(() => _cx.sel), open: await p.evaluate(() => _cx.o), scan: await p.evaluate(scan, '#c7'), h1: await p.evaluate(() => [...document.querySelectorAll('#content h1')].filter(e => e.checkVisibility()).map(e => e.textContent.trim())) }); await p.context().close(); }
  /* 展開內容的「比前次」帶單位 */
  { const p = await open(1440, 900, 'std'); out.diff = await p.evaluate(() => { const e = _cx.M, E = Object.values(_cx.D).flatMap(d => d.ev || []).find(x => x.title.startsWith('工業')), f = (u, a, b, g) => { const x = { ...E, unit: u, actual: a, prev: b, prev_revised: null, digits: g }; return cxMore(x).replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' '); }; return { pct: f('%', 9.02, 8.35, 2), pt: f('分', 36, 34, 0), wan: f('萬人', 6.4, 8.1, 1), same: f('%', 2, 2, 2) }; }); await p.context().close(); }
  /* 站主（單人模式）也走同一份 */
  { const p = await open(1440, 900, 'std', { owner: 1 }); out.owner = await T(p, '#cx-my'); await p.context().close(); }
  /* 總覽的本週日曆：同一份資料；進到日曆頁不再抓一次 */
  out.ov = {}; for (const [w, h] of [[390, 844], [1440, 900]]) { const p = await open(w, h, 'std', { stay: 1 }); await p.evaluate(() => cxOv()); await p.waitForTimeout(300); const o = out.ov[w] = { t: await T(p, '#v4o-cal-card'), scan: await p.evaluate(scan, '#v4o-cal-card') }; await p.click(w < 700 ? '#v4o-cal [data-id*="9902"]' : '#v4o-cal .cx-c:nth-child(3)'); await p.waitForTimeout(400); o.go = await p.evaluate(() => [window._curPage, _cx.sel, _cx.o]); o.feed = p.feed.length; await p.context().close(); }
  out.errs = errs; await b.close(); console.log(JSON.stringify(out));
})().catch(e => { console.error(e); process.exit(1); });
"""


@pytest.fixture(scope="module")
def cx_m(server, tmp_path_factory):  # noqa: F811
    f = tmp_path_factory.mktemp("cx") / "f.json"
    f.write_text(json.dumps(_fix(), ensure_ascii=False), encoding="utf-8")
    r = _node(JS, server, str(f), json.dumps(SIZES), timeout=170)
    assert r.returncode == 0, r.stderr[-3000:]
    o = json.loads(r.stdout.strip().splitlines()[-1])
    assert not o["errs"], o["errs"]
    return o


def test_calendar_text_never_overlaps_or_leaves_its_box(cx_m):
    S = {**cx_m["scan"], **{k: cx_m[k]["scan"] for k in ("none", "nomine", "bad", "sat", "empty", "first", "many")}, **{f"總覽 {w}": v["scan"] for w, v in cx_m["ov"].items()}}
    assert len(S) >= 50 and all(v["n"] > 3 for v in S.values())
    assert {k: v["bad"] for k, v in S.items() if v["bad"]} == {}
    assert {k: v["sw"] for k, v in S.items() if v["sw"] > 0} == {}
    assert {k: v["low"] for k, v in S.items() if v["low"]} == {}


def test_calendar_first_screen_says_what_when_and_yours(cx_m):
    s = cx_m["std"]
    assert "今天 16:00 台灣 景氣對策信號" in s["say"] and "週五 台股休市" in s["say"] and "明天 測試股甲 除息" in s["say"]
    assert s["feed"] == ["2026-12-28~2027-01-10"]                         # 只有一個請求，連下一週一起
    assert "測試會員 的自選股" in s["mine"] and "測試股甲 除息" in s["mine"] and "測試股子" not in s["mine"]
    assert "沒有授權清楚的市場預估來源" in s["src"] and "3／3 個正常" in s["src"]     # 未啟用的不算進分母
    assert cx_m["order"][:5] == ["09:00", "14:00", "現在", "16:00", "21:30"]


def test_calendar_rows_state_missing_waiting_and_stale(cx_m):
    r = cx_m["rows"]
    assert r["工業生產年增率"] == ["8.35% 修正前 8.21%", "9.02%", "高 0.67"]
    assert r["經常性薪資年增率"] == ["2.71%", "等待數字", "—"]               # 時刻已過、還沒有數字
    assert r["景氣對策信號"] == ["34 分", "尚未公布", "—"]
    assert "沿用 12/28" in cx_m["std"]["main"]
    assert cx_m["late"].count("等待數字") == 2 and cx_m["keep"][0] is True and cx_m["keep"][1:] == ["14:32", "14:33"] and cx_m["feed1"] == 1
    for w in ("優於預期", "低於預期", "高於預期", "不如預期"):
        assert w not in json.dumps(cx_m, ensure_ascii=False)


def test_calendar_detail_shows_history_and_source(cx_m):
    assert "近 24 期" in cx_m["open"] and "1/27（三） 16:00" in cx_m["open"] and "測試來源，12/28 07:02 取得" in cx_m["open"]
    assert cx_m["hist"] == ["k_light"] and cx_m["hist2"] == 1               # 再點開不重抓
    assert "還沒有存到歷史數值" in cx_m["nohist"]


def test_calendar_keyboard_filters_and_what_is_remembered(cx_m):
    assert cx_m["right"] == ["2026-12-29"] * 2 and cx_m["left"] == ["2026-12-27"] * 2
    assert "都不符合目前的篩選" in cx_m["kind"]
    assert "耐用品訂單" in cx_m["cond"] and "景氣對策信號" not in cx_m["cond"]
    assert json.loads(cx_m["ls"][0]) == {"v": "week", "w": False, "k": "all", "c": ["US"], "t": []}     # w：有沒有展開整週（2027-01-01）
    assert "9901" not in cx_m["ls"][1] and "測試股" not in cx_m["ls"][1]     # 自選股事件不落地
    assert any(x.startswith("2026-11-30~") for x in cx_m["month"]["feed"]) and cx_m["month"]["n"] == 35
    assert cx_m["month"]["after"] == len(cx_m["month"]["feed"]) <= 2       # 切回週不再抓；另一次是總覽卡片先送出的


def test_calendar_empty_unavailable_and_failed_states(cx_m):
    assert "還沒有加自選股" in cx_m["none"]["say"] and "去加自選股" in cx_m["none"]["all"]
    assert "自選股本次無法讀取" in cx_m["nomine"]["say"] and "還沒有加自選股" not in cx_m["nomine"]["all"]
    assert "沿用 12/24 17:52" in cx_m["bad"]["all"] and "還沒有取得資料" in cx_m["bad"]["all"] and "1／3 個正常" in cx_m["bad"]["all"]
    assert cx_m["sat"]["say"].startswith("財經日曆： 下週") and "12/28" not in cx_m["sat"]["sel"] and cx_m["sat"]["sel"] == "2027-01-04"
    assert "沒有重要的公布" in cx_m["empty"]["say"] and "這天沒有排定的事件" in cx_m["empty"]["all"]
    assert "無法讀取" in cx_m["fail"] and "現在重試" in cx_m["fail"] and "景氣對策信號" in cx_m["retry"]
    assert "這次沒有更新成功，畫面是 14:32 取得的內容" in cx_m["kept"][0] and cx_m["kept"][1] is True
    assert "你的自選股" in cx_m["owner"] and "測試股甲" in cx_m["owner"]


def test_calendar_first_day_does_not_claim_there_is_nothing(cx_m):
    f = cx_m["first"]
    assert "公布日程還沒有取得齊全" in f["say"] and "沒有重要的公布" not in f["say"] and "沒有排定的事件" not in f["say"]
    assert "台股休市" in f["say"] or "台股休市" in f["all"]
    assert "還沒取得齊全" in f["say"] and "有 4 個來源還沒有取得資料" in f["all"]
    assert "還有名單沒取得，目前沒有找到這天的事件" in f["all"] and "這天沒有排定的事件" not in f["all"]


def test_calendar_has_one_heading_units_and_full_names(cx_m):
    m, d = cx_m["many"], cx_m["diff"]
    assert len(m["h1"]) == 1 and m["h1"][0].startswith("財經日曆")
    assert m["txt"] and all("等 " in t for t in m["txt"]), m["txt"]
    assert m["open"] is None and m["sel"] == "2026-12-31" and "初領失業救濟金" in m["main"] and "續領失業救濟金" in m["main"]
    assert "比前次 高 0.67 個百分點" in d["pct"] and "比前次 高 2 分" in d["pt"] and "比前次 低 1.7 萬人" in d["wan"] and "比前次 持平" in d["same"]


def test_overview_week_uses_the_same_feed(cx_m):
    for w, d in cx_m["ov"].items():
        assert "12/28 – 1/3" in d["t"] and "景氣對策信號" in d["t"] and "測試股甲 除息" in d["t"] and "你的自選股 2 件" in d["t"], w
        assert d["go"][:2] == ["calendar", "2026-12-30"] and d["feed"] == 1, d
    assert cx_m["ov"]["390"]["go"][2] and cx_m["ov"]["1440"]["go"][2] is None


__all__ = ["cx_m"] + [k for k in dir() if k.startswith("test_")]
