"""2026-12-28 登入後第 1 批：新外框與總覽（templates/dashboard/16b、16c、38a、41b）。
用瀏覽器守住：文字框兩兩不重疊、不出界、沒有水平捲動（含 iPad 直式與矮視窗）；每一頁都從新導覽到得了；
搜尋、「更多」面板的鍵盤操作；資料讀取中、部分讀到、舊版後端三種狀態照實寫；減少動態時不播動畫。
資料全部是虛構數字，外部字型擋掉。需要 node＋playwright；沒有時略過（REQUIRE_BROWSER=1 時改判失敗）。"""
import json
import math
import re
from pathlib import Path

import pytest

from tests._appsrc import dashboard_part
from tests.test_landing_browser import _have_playwright, _node
from tests.test_ui_audit_1220_browser import server  # noqa: F401  （共用同一個測試伺服器）

pytestmark = pytest.mark.skipif(not _have_playwright(), reason="需要 node＋playwright")

SIZES = [(320, 640), (390, 664), (390, 844), (768, 954), (820, 1048), (1024, 1240), (1180, 690), (1280, 800), (1440, 900), (1920, 1080)]


def _daily():
    days = [f"2026-{m:02d}-{d:02d}" for m in range(1, 13) for d in range(1, 25)]
    closes = [round(20000 + 30 * i + 900 * math.sin(i / 9), 2) for i in range(len(days))]
    names = [("半導體業", "半導體"), ("電子零組件業", "電子零組件"), ("電腦及週邊設備業", "電腦週邊"), ("金融保險", "金融保險"), ("通信網路業", "通信網路"),
             ("其他電子業", "其他電子"), ("航運業", "航運"), ("塑膠工業", "塑膠"), ("鋼鐵工業", "鋼鐵"), ("生技醫療業", "生技醫療"), ("水泥工業", "水泥"), ("造紙工業", "造紙")]
    items = [{"name": n, "label": s, "pct": round(4.4 - i * .8, 2), "amt": round(1500 / (i + 1), 1), "n": 20,
              "closes": [100 + (k * (i + 3)) % 17 for k in range(60)], "pct60": -3.21} for i, (n, s) in enumerate(names)]
    d20 = days[-20:]
    one = lambda k, amt, st: {"lots": [((i * 7919 * k) % 60000) - 30000 for i in range(19)] + [12000 * (1 if amt > 0 else -1)], "amt": [None] * 19 + [amt],
                              "last": {"date": days[-1], "lots": 12000 * (1 if amt > 0 else -1), "amt": amt}, "streak": st}
    br = lambda dt, sc: {"date": dt, "up": 651, "down": 321, "flat": 105, "limit_up": 18, "limit_down": 1, "scope": sc}
    return {"ok": True, "date": days[-1], "index": {"dates": days, "closes": closes, "close": closes[-1], "change": closes[-1] - closes[-2], "change_pct": .4,
                                                    "missing_months": [], "source": "臺灣證券交易所"},
            "turnover": {"date": days[-1], "value": 5883.2, "avg20": 7800, "vs20_pct": -24.6, "avg20_n": 20},
            "breadth": {"tse": br(days[-1], "上市"), "otc": br(days[-2], "上櫃")},
            "sectors": {"date": days[-1], "scope": "上市", "pct_basis": "official_index", "dates": days[-60:], "items": items},
            "inst": {"dates": d20, "foreign": one(1, 253.0, 2), "trust": one(2, -49.9, -3), "dealer": one(3, 20.7, 1), "source": "證交所"},
            "tx": {"dates": days[-60:], "foreign": [None] * 20 + [-99000 - (i * 37) % 900 for i in range(40)], "date": days[-1], "last": -99484, "change": -881, "have": 40, "unit": "口（大台等效）"},
            "limits": [], "limits_note": None, "partial": []}


JS = r"""
const { chromium } = require('playwright');
(async () => {
  const [base, dailyJson, sizes, pagesJson] = process.argv.slice(2), daily = JSON.parse(dailyJson), b = await chromium.launch(), out = { size: {}, state: {} };
  const errs = [];
  const open = async (w, h, dl, o = {}) => {
    const ctx = await b.newContext({ viewport: { width: w, height: h }, hasTouch: w < 1100, isMobile: w < 768, ...o }), p = await ctx.newPage();
    p.on('pageerror', e => errs.push(String(e))); p.calls = [];
    await p.route(/fonts\.(googleapis|gstatic)\.com/, r => r.abort());
    await p.route('**/api/**', r => { const u = new URL(r.request().url()).pathname; p.calls.push(u); const J = (x, status = 200) => r.fulfill({ status, contentType: 'application/json', body: JSON.stringify(x) });
      if (u === '/api/me') return J({ login_enabled: false, user: null });
      if (u === '/api/state' && dl.mkb) return J({ market_overview: { index: { twii: { price: 38040.02, chg: 2.06, date: '2026-12-24' }, tpex: { price: 277.41, chg: .84, date: '2026-12-24' }, vix: { price: 14.82, chg: -5.48, date: '2026-12-24' }, sp500: { price: 7430.93, chg: .71, date: '2026-12-24' }, dxy: { price: 106.06, chg: .29, date: '2026-12-24' } }, foreign: { net_buy_twd: 12.3e9, date: '20261224' } } });
      if (u === '/api/index/history' && dl.hist) return J(dl.hist);
      if (u === '/api/market/daily') return J(dl.body || dl, dl.status || 200);
      if (u === '/api/market/breadth' && dl.status === 404) return J({ tse: { covered: 1000, advancers: 600, decliners: 300, unchanged: 100, limit_up: 3, limit_down: 1, quote_date: '2026-12-24' }, otc: {} });
      return J({ ok: false, error: 'test' }, 503); });
    await p.goto(base + '/', { waitUntil: 'domcontentloaded' }); await p.waitForFunction(() => typeof ovdLoad === 'function'); await p.waitForTimeout(900); return p; };
  const scan = () => {
    const C = document.getElementById('content'), L = [], bad = new Set(), W = innerWidth;
    const clip = (e, r) => { let l = r.left, t = r.top, R = r.right, B = r.bottom; for (let x = e; x && x !== C && x !== document.body; x = x.parentElement) { const c = getComputedStyle(x);
      if (c.overflowX !== 'visible' || c.overflowY !== 'visible' || c.clipPath !== 'none') { const q = x.getBoundingClientRect(); l = Math.max(l, q.left); R = Math.min(R, q.right); t = Math.max(t, q.top); B = Math.min(B, q.bottom); if (c.clipPath === 'inset(50%)') R = l; } } return { x: l, y: t, r: R, b: B }; };
    for (const H of [document.getElementById('page-overview'), document.getElementById('nvt'), document.getElementById('tabbar'), document.querySelector('.nvf')]) {
      const M = [], tw = document.createTreeWalker(H, 4);
      while (tw.nextNode()) { const n = tw.currentNode, e = n.parentElement; if (!n.textContent.trim() || e.closest('script,style,svg') || !e.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true })) continue;
        const q = document.createRange(); q.selectNodeContents(n);
        for (const r of q.getClientRects()) { const c = clip(e, r); if (c.r - c.x < 2 || c.b - c.y < 2) continue; if (c.x < -1 || c.r > W + 1) bad.add('出界：' + n.textContent.trim().slice(0, 12)); M.push({ ...c, t: n.textContent.trim().slice(0, 12), e }); } }
      M.forEach((a, i) => { for (const c of M.slice(i + 1)) if (a.e !== c.e && Math.min(a.r, c.r) - Math.max(a.x, c.x) > 1 && Math.min(a.b, c.b) - Math.max(a.y, c.y) > 3) bad.add(a.t + ' × ' + c.t); }); L.push(...M); }
    return { n: L.length, bad: [...bad], sw: C.scrollWidth - C.clientWidth, dw: document.documentElement.scrollWidth - W };
  };
  for (const [w, h] of JSON.parse(sizes)) { const p = await open(w, h, daily); out.size[w + 'x' + h] = await p.evaluate(scan);
    if (w === 820) { out.market = p.calls.filter(u => u.startsWith('/api/market') || u.startsWith('/api/index') || u === '/api/taifex' || u === '/api/world');
      out.text = await p.evaluate(() => document.getElementById('v4o').innerText); out.ticks = await p.evaluate(() => [...document.querySelectorAll('.v3-yax .tk')].filter(e => e.style.visibility !== 'hidden').length); out.lines = await p.evaluate(() => document.querySelectorAll('#v3-area .gl').length); }
    await p.context().close(); }
  // 狀態
  for (const [k, d] of [['pending', { status: 503, body: { ok: false, code: 'load_pending' } }], ['error', { status: 500, body: { ok: false, error: 'HTTP 500' } }], ['old', { status: 404, body: {} }],
    ['partial', { ...daily, sectors: null, inst: null, partial: ['sectors', 'inst'] }]]) { const p = await open(1280, 800, d); await p.waitForTimeout(400); out.state[k] = await p.evaluate(() => document.getElementById('v4o').innerText); await p.context().close(); }
  // K 線：缺成交金額、和大字不同天
  const bar = (d, v) => ({ d, o: 100, h: 110, l: 90, c: 105, v }), mk = (v, n) => ({ ok: true, months: 14, source: 'x', missing_months: [], series: Array.from({ length: n }, (_, i) => bar('2026-12-' + String(24 - n + 1 + i).padStart(2, '0'), v)) });
  out.k = {}; for (const [k, v] of [['none', null], ['zero', 0], ['have', 5883.2e8]]) { const p = await open(1280, 800, { body: daily, hist: mk(v, 20) }); await p.click('#v4o-tr-card button:has-text("K 線")'); await p.waitForTimeout(700); out.k[k] = await p.evaluate(() => document.getElementById('v4o-ix').innerText.replace(/\s+/g, ' ')); await p.context().close(); }
  { const p = await open(1280, 800, { body: daily, hist: mk(1e11, 20) }); out.k.other = await p.evaluate(() => { _v3Hist = { ok: true, series: [{ d: '2026-12-22', o: 1, h: 2, l: 1, c: 2, v: 1e11 }, { d: '2026-12-23', o: 1, h: 2, l: 1, c: 2, v: 1e11 }, { d: '2026-12-24', c: 3 }] }; v4oIndex(); return document.getElementById('v4o-ix').innerText.replace(/\s+/g, ' '); }); await p.context().close(); }
  // 頂部市場列：放不下的整項不顯示，看得到的都完整；「與你有關」的箭頭和文字同一列、在最右邊
  out.mkb = {}; out.arrow = {}; for (const [w, h] of [[320, 640], [390, 844], [768, 954], [820, 1048], [1024, 1240], [1280, 800], [1440, 900]]) { const p = await open(w, h, { body: daily, mkb: 1 });
    out.arrow[w] = await p.evaluate(() => { _v4o.wlSt = 'ok'; _v4o.wlFull = [{ code: '9001', name: '測試股名稱很長的那一檔', change_pct: -6.21, quote_date: '2026-12-24' }, { code: '9002', name: '測試股乙', change_pct: 1.2, quote_date: '2026-12-24' }]; v4oSum(); const b = document.querySelector('#v4o .ov-wl'), i = b.querySelector('i').getBoundingClientRect(), r = b.getBoundingClientRect(), t = [...b.querySelectorAll(':scope>span')].map(e => e.getBoundingClientRect()); return [Math.round(r.right - i.right) <= 8, i.bottom <= r.bottom && i.top >= r.top, t.every(x => x.right <= i.left)]; });
    await p.evaluate(() => { go('news'); mkbFit(); }); out.mkb[w] = await p.evaluate(() => { const m = document.getElementById('mkb'), R = m.getBoundingClientRect(), B = [...m.querySelectorAll('button')], V = B.filter(b => getComputedStyle(b).visibility !== 'hidden'); return { all: B.length, n: V.length, cut: V.filter(b => { const r = b.getBoundingClientRect(); return r.right > R.right + 1 || r.bottom > R.bottom + 1; }).length }; }); await p.context().close(); }
  // 財經日曆週表：比畫面寬時寫明右邊還有哪幾天，捲到底就收掉
  { const p = await open(820, 1048, daily); out.cal = await p.evaluate(async () => { const P = document.getElementById('page-calendar'); go('calendar'); P.innerHTML = '<div class="pad"><p id="c7-more" hidden></p><section class="c7-week o-card c7-board" onscroll="c7More()"><div class="c7-grid">' + ['週一 · 今天', '週二', '週三', '週四', '週五', '週末'].map(t => '<div class="c7-col"><div class="c7-h"><span>' + t + '</span></div></div>').join('') + '</div></section></div>'; c7More(); const b = P.querySelector('.c7-board'), m = document.getElementById('c7-more'), o = [m.hidden, m.textContent, b.tabIndex]; b.scrollLeft = 9999; await new Promise(r => setTimeout(r, 200)); return [...o, m.textContent, b.classList.contains('more')]; }); await p.context().close(); }
  // 鍵盤與導覽
  { const p = await open(1280, 800, daily, { reducedMotion: 'reduce' }), K = out.key = {}, A = () => p.evaluate(() => document.activeElement.id || document.activeElement.dataset.go || document.activeElement.className);
    await p.focus('.nv-m a[data-go=watchlist]'); await p.keyboard.press('/'); await p.waitForTimeout(150); K.find = await A(); await p.keyboard.type('9001'); await p.keyboard.press('Escape'); await p.waitForTimeout(100);
    K.findClosed = await p.evaluate(() => !document.getElementById('nvq').open); K.back = await A();
    await p.focus('#nv-more'); await p.keyboard.press('Enter'); await p.waitForTimeout(150); K.more = await p.evaluate(() => [document.getElementById('nv-more').getAttribute('aria-expanded'), document.getElementById('content').inert, !!document.activeElement.closest('#side')]);
    K.trans = await p.evaluate(() => getComputedStyle(document.getElementById('side')).transitionDuration);
    K.reach = await p.evaluate(() => [...document.querySelectorAll('#side [data-go],.nv-m [data-go]')].map(e => e.dataset.go));
    await p.keyboard.press('Escape'); await p.waitForTimeout(100); K.moreBack = [await A(), await p.evaluate(() => document.getElementById('content').inert)];
    await p.focus('.v3-plot'); await p.keyboard.press('ArrowLeft'); await p.keyboard.press('ArrowLeft'); K.read = await p.evaluate(() => document.getElementById('v3c-rd').textContent); await p.keyboard.press('Escape'); K.readEnd = await p.evaluate(() => document.getElementById('v3c-rd').textContent);
    K.pages = {}; for (const id of JSON.parse(pagesJson)) K.pages[id] = await p.evaluate(id => { go(id); const s = document.getElementById('nv-sub'); return [document.getElementById('page-' + id).classList.contains('on'), document.querySelectorAll('.nv-m [aria-current=page],.nv-m .on').length, s.hidden || !!s.querySelector('[aria-current=page]')]; }, id);
    await p.context().close(); }
  // 每頁內容離螢幕兩側都要有邊距（平板、桌機；手機的滿版卡片是原本設計）
  out.gut = {}; for (const [w, h] of [[820, 1048], [1440, 900]]) { const p = await open(w, h, daily); for (const id of JSON.parse(pagesJson)) { const r = await p.evaluate(id => { go(id); const P = document.getElementById('page-' + id);
      const L = [...P.querySelectorAll('.pad>*')].filter(e => e.checkVisibility() && e.getBoundingClientRect().height > 0).map(e => e.getBoundingClientRect()); return L.length ? [Math.min(...L.map(r => r.left)), innerWidth - Math.max(...L.map(r => r.right))] : null; }, id);
      if (r && (r[0] < 20 || r[1] < 20)) out.gut[w + ' ' + id] = r; } await p.context().close(); }
  out.errs = errs; await b.close(); console.log(JSON.stringify(out));
})().catch(e => { console.error(e); process.exit(1); });
"""
PAGES = ["overview", "watchlist", "instrument", "compare", "marketoverview", "market", "rank", "etf", "radar", "calendar", "signals", "positions", "risk",
         "history", "autopsy", "report", "news", "perf", "freshness", "events", "settings", "guide", "feedback", "method", "learning", "audit",
         "backtest", "health", "diag", "fbadmin", "members"]


@pytest.fixture(scope="module")
def m(server):  # noqa: F811
    r = _node(JS, server, json.dumps(_daily(), ensure_ascii=False), json.dumps(SIZES), json.dumps(PAGES))
    assert r.returncode == 0, r.stderr[-3000:]
    return json.loads(r.stdout.strip().splitlines()[-1])


def test_text_never_overlaps_or_leaves_the_screen(m):
    assert len(m["size"]) == len(SIZES) and all(v["n"] > 60 for v in m["size"].values()), {k: v["n"] for k, v in m["size"].items()}
    assert {k: v for k, v in m["size"].items() if v["bad"] or v["sw"] > 0 or v["dw"] > 0} == {}
    assert m["errs"] == []


def test_overview_reads_one_daily_source_and_labels_scope_unit_date(m):
    assert m["market"].count("/api/market/daily") == 1
    assert not {"/api/index/history", "/api/market/turnover", "/api/market/breadth", "/api/market/rankings", "/api/market/inst-flow", "/api/taifex", "/api/world"} & set(m["market"])
    t = m["text"]
    for s in ("上市成交", "上市", "上櫃", "12/23", "連 2 天買超", "連 3 天賣超", "近 20 日買賣超（張）", "近 40 日（口）", "面積是成交金額"):
        assert s in t, s
    assert m["lines"] >= 3 and m["ticks"] >= m["lines"] - 1          # 每條格線都標數字，只有被目前價蓋到的那一條可以不標


def test_overview_states_are_truthful(m):
    s = m["state"]
    assert "類股資料讀取中" in s["pending"] and "漲跌家數讀取中" in s["pending"] and "未取得" not in s["pending"]
    assert "類股資料未取得" in s["error"] and "再試一次" in s["error"]
    assert "類股資料這次沒讀到，稍後自動再讀" in s["partial"] and "上市成交" in s["partial"] and "—" in s["partial"]
    assert "600 漲" in s["old"] and "上櫃" not in s["old"].split("類股")[0]


def test_navigation_reaches_every_page_and_keyboard_works(m):
    k = m["key"]
    assert k["find"] == "gs-in" and k["findClosed"] and k["back"] == "watchlist"
    assert k["more"] == ["true", True, True] and k["moreBack"] == ["nv-more", False] and k["trans"] in ("0s", "0s, 0s, 0s")
    assert "26/" in k["read"] and k["readEnd"] == ""
    assert set(PAGES) <= set(k["reach"])
    assert {p: v for p, v in k["pages"].items() if v != [True, 1, True]} == {}


def test_every_page_keeps_side_margins_on_tablet_and_desktop(m):
    assert m["gut"] == {}


def test_kline_figures_show_dash_and_their_own_date(m):
    k = m["k"]
    assert "成交 —" in k["none"] and "成交 —" in k["zero"] and "0 億" not in k["none"].replace("5,883 億", "") and " 0 億" not in k["zero"]
    assert "成交 5,883 億" in k["have"]
    assert "開高低、成交、量比為 12/23 官方日線" in k["other"] and "上方主數值是 12/24 收盤" in k["other"]


def test_market_bar_and_watchlist_row_are_never_cut(m):
    assert {w: v for w, v in m["mkb"].items() if v["cut"] or not v["n"]} == {}
    assert m["mkb"]["390"]["n"] >= 2 and m["mkb"]["1280"]["n"] == m["mkb"]["1280"]["all"] == 6
    assert {w: v for w, v in m["arrow"].items() if v != [True, True, True]} == {}


def test_calendar_week_says_there_is_more_to_the_right(m):
    hidden, text, tab, end, more = m["cal"]
    assert hidden is False and "週五" in text and "週末" in text and tab == 0 and "往左滑" in end and more is False


def test_owner_entries_stay_owner_only():
    s = dashboard_part("17-body-pages.html")
    s = s[s.index('id="side"'):s.index('id="content"')]
    for go in ("signals", "positions", "risk", "history", "autopsy", "learning", "audit", "backtest", "health", "diag", "fbadmin", "members"):
        tag = re.search(r'<button[^>]*data-go="%s"' % go, s).group(0)
        assert "own-only" in tag, go


def test_head_closes_exactly_once_so_styles_are_split_out():
    """後端用頁首結尾標籤把樣式抽成 dash.css；註解裡多寫一個，後面的樣式就會留在每次都重抓的頁面裡。"""
    html = (Path(__file__).resolve().parents[1] / "templates" / "dashboard.html").read_text(encoding="utf-8")
    assert html.count("</head>") == 1
    assert "<style" not in html[html.index("</head>"):html.index("<script", html.index("</head>"))]
