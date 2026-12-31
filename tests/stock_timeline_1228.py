"""2026-12-28 個股頁「走勢」（templates/dashboard/35k、16d）：價格、事件、量、法人、融資、營收、每股盈餘共用同一條日期軸。
用瀏覽器守住：各尺寸、各種缺資料情況的文字不重疊、不出界；讀取線走到哪天，畫面數字就是那天的資料；
時間軸一檔只讀一次；手機輕滑照常捲動、按住才讀值；鍵盤可移動；K 線、筆記、提醒、比較入口還在。
資料全部是虛構數字。檔名不以 test_ 開頭：由 tests/test_research_browser.py 匯入執行（已在瀏覽器工作的清單內）。"""
import copy
import datetime as dt
import json
import math

import pytest

from tests.test_landing_browser import _have_playwright, _node
from tests.test_ui_audit_1220_browser import server  # noqa: F401  （共用同一個測試伺服器）

pytestmark = pytest.mark.skipif(not _have_playwright(), reason="需要 node＋playwright")
SIZES = [(320, 640), (390, 844), (768, 954), (820, 1048), (1024, 1240), (1280, 800), (1440, 900)]


def _days():
    out, d = [], dt.date(2025, 12, 24)
    while d <= dt.date(2026, 12, 24):
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += dt.timedelta(days=1)
    return out


D = _days()
N = len(D)


def _full():
    c = [round(1800 + 300 * math.sin(i / 23) + i * 1.5, 0) for i in range(N)]
    o = [c[0]] + c[:-1]
    ex = [D[60], D[150], D[-10]]
    rv = [{"period": f"{y}-{m:02d}", "value": 4000.0 + 90 * m, "yoy": 30.0 + m, "mom": 1.0, "pub": f"{y + (m == 12)}-{m % 12 + 1:02d}-10",
           "pub_kind": "deadline", "status": "published"} for y, m in [(2025, 12)] + [(2026, m) for m in range(1, 12)]]
    rv.append({"period": "2026-12", "value": None, "yoy": None, "mom": None, "pub": "2027-01-11", "pub_kind": "deadline", "status": "unpublished"})
    ep = [{"period": f"2026Q{q}", "start": f"2026-{q * 3 - 2:02d}-01", "end": f"2026-{q * 3:02d}-{e}", "value": 20.0 + q, "ytd": None, "pub": p,
           "pub_kind": "deadline", "status": "published"} for q, e, p in ((1, 31, "2026-05-15"), (2, 30, "2026-08-14"), (3, 30, "2026-11-16"))]
    ep.append({"period": "2026Q4", "start": "2026-10-01", "end": "2026-12-31", "value": None, "ytd": None, "pub": "2027-03-31", "pub_kind": "deadline", "status": "unpublished"})
    r = {k: {"pct": 1.5, "taiex": -0.5, "from": D[-n], "ex": k not in ("d1", "d5")} for k, n in (("d1", 2), ("d5", 6), ("m1", 23), ("m3", 66), ("m6", 131), ("ytd", N - 5), ("y1", N))}
    return {"ok": True, "code": "9001", "name": "測試股", "date": D[-1], "quote": {"date": D[-1], "close": c[-1], "change": c[-1] - c[-2], "change_pct": round((c[-1] / c[-2] - 1) * 100, 2)},
            "dates": D, "open": o, "high": [max(a, b) + 20 for a, b in zip(o, c)], "low": [min(a, b) - 20 for a, b in zip(o, c)], "close": c, "adjusted": False, "adj": "none",
            "have": N, "since": D[0], "breaks": ex, "change_pct": [None] + [None if D[i] in ex[:1] else round((c[i] / c[i - 1] - 1) * 100, 2) for i in range(1, N)],
            "volume": [20000 + (i * 7919) % 60000 for i in range(N)], "foreign": [((i * 7919) % 30000) - 15000 for i in range(N)],
            "trust": [((i * 104729) % 6000) - 3000 for i in range(N)], "dealer": [0] * N, "margin": [27000 + (i * 37) % 900 for i in range(N)], "margin_last": None,
            "taiex": [20000 + i * 30 for i in range(N)], "revenue": rv, "eps": ep,
            "events": [{"date": x, "kind": "ex", "text": "除息", "cash": 7.0, "stock": None, "status": "done"} for x in ex]
            + [{"date": D[-22], "kind": "announce", "text": "董事會決議股利分派", "cash": None, "stock": None, "status": "done"}],
            "returns": r, "limits": [], "limits_note": None, "owner_pending": False, "partial": []}


def _variants():
    full = _full()

    def cut(have):
        m = copy.deepcopy(full)
        for k in ("open", "high", "low", "close", "volume", "change_pct"):
            m[k] = [None] * (N - have) + (m[k][-have:] if have else [])
        m.update(have=have, since=D[-have] if have else None, margin=[None] * N, margin_last={"value": 27570, "date": None}, breaks=[D[-3]] if have else [], events=[])
        for e in m["eps"][:3]:
            e["ytd"], e["value"] = 21.0 * int(e["period"][-1]), None
        return m
    few, none = cut(5), cut(0)
    none.update(foreign=[None] * N, trust=[None] * N, margin_last=None, revenue=[], eps=[], quote=None)
    otc = cut(60)
    otc["market"] = "OTC"
    for k in ("foreign", "trust"):
        otc[k] = [None] * (N - 1) + otc[k][-1:]
    return {"full": full, "few": few, "none": none, "otc": otc}


def _inst(t):
    c = t["close"]
    return {"code": "9001", "ticker": "9001.TW", "info": {"code": "9001", "name": "測試股", "close": c[-1], "change": c[-1] - c[-2], "change_pct": 0.5, "open": c[-2], "high": c[-1] + 20,
            "low": c[-1] - 20, "volume_lots": 14879, "quote_date": D[-1], "quote_source": "證交所", "sector": "半導體業"}, "quote": {"date": D[-1]}, "trading_days": D,
            "ohlcv": {"dates": D, "opens": t["open"], "highs": t["high"], "lows": t["low"], "closes": c, "volumes": t["volume"], "adjusted": False},
            "inst": {"days": [{"date": D[-i], "foreign": t["foreign"][-i], "trust": t["trust"][-i], "dealer": 0, "total": 0} for i in range(1, 61)]},
            "valuation": {"pe": 21.6, "pb": 7.9, "yield_pct": 1.0, "date": D[-1]}, "monthly_revenue": {"period": "11511", "revenue": 561910000, "revenue_ly": 343610000, "yoy_pct": 63.5, "mom_pct": -4.3},
            "fin_series": {"revenue": [{"period": "2026-%02d" % x, "yoy_pct": 20 + x, "mom_pct": 1.0} for x in range(1, 12)], "margin": [{"period": "115Q2", "gross_margin_pct": 63.4, "operating_margin_pct": 55.8}, {"period": "115Q3", "gross_margin_pct": 64.2, "operating_margin_pct": 57.0}]},
            "announcements": {"ok": True, "days": 130, "market": "上市", "items": [{"date": D[-2], "subject": "測試公告", "time": "17:02:11"}]}, "ex_dividend": [], "signal_history": [],
            "peers": {"sector": "半導體業", "n": 90, "median_pe": 24.6, "pe_q": [5, 14, 24.6, 38, 80, 400], "yield_q": [0, 1, 2, 3, 6, 9], "rank_by_pe": [34, 80], "rank_by_yield": [66, 90], "quote_date": D[-1], "rows": []}}


JS = r"""
const { chromium } = require('playwright'), fs = require('fs');
(async () => {
  const [base, file, sizes] = process.argv.slice(2), F = JSON.parse(fs.readFileSync(file, 'utf8')), b = await chromium.launch(), out = { scan: {}, text: {} }, errs = [];
  const open = async (w, h, v, o = {}) => {
    const ctx = await b.newContext({ viewport: { width: w, height: h }, hasTouch: w < 1100, isMobile: w < 768 }), p = await ctx.newPage(); p.calls = [];
    p.on('pageerror', e => errs.push(v + ' ' + w + ' ' + String(e)));
    await p.route(/fonts\.(googleapis|gstatic)\.com/, r => r.abort());
    await p.route('**/api/**', r => { const u = new URL(r.request().url()).pathname, J = (x, s = 200) => r.fulfill({ status: s, contentType: 'application/json', body: JSON.stringify(x) }); p.calls.push(u);
      if (u === '/api/me') return J(o.user ? { login_enabled: true, user: { id: 1, name: '測試會員', email: 'a@example.com' } } : { login_enabled: false, user: null });
      if (u === '/api/state') return J({ signals: [], market_overview: {} });
      if (u.startsWith('/api/timeline/')) { const n = p.calls.filter(x => x === u).length; return v === 'err' ? J({ ok: false }, 500) : o.wait && n === 1 ? J({ ok: false, code: 'load_pending' }, 503) : J(F.tl[v]); }
      if (u.startsWith('/api/instruments/')) return J(F.inst);
      if (u.startsWith('/api/finmind/stock/')) return J({ public_only: true, failed: [] });
      return J({ ok: false, error: 'test' }, 503); });
    await p.goto(base + '/', { waitUntil: 'domcontentloaded' }); await p.waitForFunction(() => typeof goToInstrument === 'function' && typeof lzStub === 'function'); await p.evaluate(() => goToInstrument('9001'));
    await p.waitForFunction(() => _v5.tl && (_v5.tl.st !== 'load'), null, { timeout: 15000 }); await p.waitForTimeout(350); return p; };
  /* 文字框兩兩不重疊、不出界；霧面底下與讀取線的黑底標籤除外（它們本來就蓋在上面，被蓋的刻度由程式收掉） */
  const scan = () => {
    const H = document.querySelector('.st-wrap2'), C = document.getElementById('content'), W = innerWidth, M = [], bad = new Set(), tw = document.createTreeWalker(H, 4);
    while (tw.nextNode()) { const n = tw.currentNode, e = n.parentElement; if (!n.textContent.trim() || e.closest('script,style,.nv-sr,title') || !e.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true })) continue;
      let sc = null; for (let x = e; x && x !== H; x = x.parentElement) if (/auto|scroll/.test(getComputedStyle(x).overflowX)) sc = x;
      const q = document.createRange(); q.selectNodeContents(n);
      for (const r of q.getClientRects()) { if (r.width < 2 || r.height < 2) continue; if (!sc && (r.left < -1 || r.right > W + 1)) bad.add('出界：' + n.textContent.trim().slice(0, 14)); M.push({ x: r.left, r: r.right, y: r.top, b: r.bottom, t: n.textContent.trim().slice(0, 14), e }); } }
    M.forEach((a, i) => { for (const c of M.slice(i + 1)) if (a.e !== c.e && Math.min(a.r, c.r) - Math.max(a.x, c.x) > 1 && Math.min(a.b, c.b) - Math.max(a.y, c.y) > 3) bad.add(a.t + ' × ' + c.t); });
    return { n: M.length, bad: [...bad], sw: C.scrollWidth - C.clientWidth }; };
  for (const [w, h] of JSON.parse(sizes)) for (const v of ['full', 'few', 'none', 'otc', 'err']) { if (v !== 'full' && ![320, 820, 1280].includes(w)) continue;
    const p = await open(w, h, v), k = v + ' ' + w; out.scan[k] = await p.evaluate(scan); out.text[k] = await p.evaluate(() => document.getElementById('st-tl').innerText);
    if (v === 'full') for (const i of [150, 0, 251]) { await p.evaluate(i => { const T = _v5.tl; T.go(Math.max(T.o ?? 0, i)); }, i); out.scan[k + ' @' + i] = await p.evaluate(scan); }
    for (const t of ['chip', 'fin', 'news', 'co']) if (v === 'full' || v === 'none') { await p.evaluate(t => v5Set('tab', t), t); await p.waitForTimeout(120); out.scan[k + ' ' + t] = await p.evaluate(scan); if (t === 'fin' || t === 'news') out.text[k + ' ' + t] = await p.evaluate(() => document.querySelector('.st-wrap2').innerText); }
    await p.context().close(); }
  /* 讀值＝當天資料；句子換日不會推動版面；請求只有一次 */
  { const p = await open(1440, 900, 'full'), R = out.read = [];
    for (const i of [N(F), 200, 150, 60]) R.push(await p.evaluate(i => { const T = _v5.tl; T.go(i); const el = document.querySelector('.st-ch'), g = a => (el.querySelector('.st-l-' + a) || {}).textContent || ''; return { i, say: document.getElementById('st-say').textContent, top: Math.round(el.getBoundingClientRect().top), aria: [el.getAttribute('role'), el.getAttribute('aria-valuetext')], oh: el.querySelector('.st-oh').textContent, all: el.innerText.replace(/\s+/g, ' '), pt: el.querySelector('.st-pt').textContent, dt: el.querySelector('.st-dt').textContent }; }, i));
    await p.focus('.st-ch'); await p.evaluate(() => _v5.tl.go(200)); await p.keyboard.press('ArrowLeft'); out.left = await p.evaluate(() => _v5.tl.at); await p.keyboard.press('ArrowRight'); await p.keyboard.press('ArrowRight'); out.right = await p.evaluate(() => _v5.tl.at);
    for (const t of ['tech', 'chip', 'ov', 'fin', 'ov']) { await p.evaluate(t => v5Set('tab', t), t); await p.waitForTimeout(80); } await p.click('.st-rr [data-k=m3]'); await p.waitForTimeout(80);
    out.calls = p.calls.filter(u => u.startsWith('/api/timeline')).length; out.range = await p.evaluate(() => [document.querySelector('.st-rr [data-k=m3]').getAttribute('aria-pressed'), document.querySelectorAll('.st-ch').length]); await p.context().close(); }
  /* 重啟後資料還沒載入：自動再讀，不留空白 */
  { const p = await open(1280, 800, 'full', { wait: 1 }); out.wait = await p.evaluate(() => [_v5.tl.st, !!document.querySelector('.st-ch')]); await p.context().close(); }
  /* 手機：輕滑是捲動、不改讀值；按住才讀值、頁面不動 */
  { const p = await open(390, 844, 'full'), c = await p.context().newCDPSession(p), T = (type, x, y) => c.send('Input.dispatchTouchEvent', { type, touchPoints: type === 'touchEnd' ? [] : [{ x, y }] }), S = () => p.evaluate(() => [_v5.tl.at, Math.round(document.getElementById('content').scrollTop || document.scrollingElement.scrollTop)]);
    const box = await p.evaluate(() => { const r = document.querySelector('.st-ch').getBoundingClientRect(); return [r.left, r.top]; }), y = Math.min(box[1] + 120, 700), a = await S();
    await T('touchStart', 200, y); for (let k = 1; k <= 8; k++) { await T('touchMove', 200, y - k * 30); await p.waitForTimeout(8); } await T('touchEnd'); let s1 = await S(); for (let k = 0; k < 20; k++) { await p.waitForTimeout(150); const z = await S(); if (z[1] === s1[1] && k > 1) break; s1 = z; }   /* 等慣性捲動停下 */
    let y2 = 0; for (let k = 0; k < 3; k++) {   /* 頁面還在補內容時圖會移動：按下前重新量位置，沒按到圖就放開再按一次 */
      y2 = await p.evaluate(() => { const r = document.querySelector('.st-ch').getBoundingClientRect(); return Math.max(r.top + 60, 200); });
      await T('touchStart', 200, y2); if (await p.waitForFunction(() => _v5.tl.at !== null, null, { timeout: 1500 }).then(() => 1, () => 0)) break; if (k < 2) await T('touchEnd'); }
    await T('touchMove', 150, y2 + 4); await p.waitForTimeout(40); await T('touchMove', 110, y2 + 6); await p.waitForTimeout(60); const s2 = await S(); await T('touchEnd'); out.touch = [a, s1, s2]; await p.context().close(); }
  /* 既有工具入口（登入會員） */
  { const p = await open(1280, 800, 'full', { user: 1 }); out.acts = await p.evaluate(() => document.querySelector('.r-act').innerText.replace(/\s+/g, ' ')); await p.evaluate(() => v5Set('tab', 'tech')); await p.waitForTimeout(300); out.tech = await p.evaluate(() => document.querySelector('.st-wrap2').innerText.replace(/\s+/g, ' ').slice(0, 900)); await p.context().close(); }
  /* 走勢下面：會員與站主各看到什麼；手機先給一行、點開才有內容；「中位」的字對準刻度 */
  out.who = {}; for (const [k, w, h, u] of [['member', 1280, 800, 1], ['owner', 1280, 800, 0], ['phone', 390, 844, 1]]) { const p = await open(w, h, 'full', { user: u });
    out.who[k] = await p.evaluate(() => ({ t: document.body.innerText, h: document.getElementById('content').scrollHeight, f: [...document.querySelectorAll('.st-fold')].map(d => [d.open, d.querySelector('summary span').innerText]) }));
    if (k === 'phone') { await p.evaluate(() => document.querySelectorAll('.st-fold').forEach(d => { d.open = true; })); await p.waitForTimeout(200); out.scan['full 390 展開'] = await p.evaluate(scan); out.who.open = await p.evaluate(() => document.querySelector('.st-wrap2').innerText); }
    out.who[k].mid = await p.evaluate(() => [...document.querySelectorAll('.rm-sl')].map(e => { const a = e.querySelector('span').getBoundingClientRect(), t = e.parentElement.querySelector('u').getBoundingClientRect(); return Math.abs((a.left + a.right) / 2 - (t.left + t.right) / 2); }));
    await p.context().close(); }
  out.errs = errs; await b.close(); console.log(JSON.stringify(out));
  function N(F) { return F.tl.full.dates.length - 1; }
})().catch(e => { console.error(e); process.exit(1); });
"""


@pytest.fixture(scope="module")
def st_m(server, tmp_path_factory):  # noqa: F811
    tl = _variants()
    f = tmp_path_factory.mktemp("st") / "fx.json"
    f.write_text(json.dumps({"tl": tl, "inst": _inst(tl["full"])}), encoding="utf-8")
    r = _node(JS, server, str(f), json.dumps(SIZES))
    assert r.returncode == 0, r.stderr[-3000:]
    return json.loads(r.stdout.strip().splitlines()[-1]), tl


def test_text_never_overlaps_or_leaves_the_screen(st_m):
    o, _ = st_m
    assert not o["errs"], o["errs"]
    bad = {k: (v["bad"], v["sw"]) for k, v in o["scan"].items() if v["bad"] or v["sw"] > 1}
    assert not bad, "\n".join(f"{k}: {v}" for k, v in bad.items())
    assert min(v["n"] for v in o["scan"].values()) > 15


def test_reading_line_shows_exactly_that_day(st_m):
    o, tl = st_m
    t = tl["full"]
    for r in o["read"]:
        i = r["i"]
        for k in ("open", "high", "low", "close"):
            assert f"{t[k][i]:,.0f}" in r["oh"], (i, k, r["oh"])
        assert r["pt"] == f"{t['close'][i]:,.0f}" and f"{t['volume'][i]:,}" in r["all"] and f"{t['margin'][i]:,}" in r["all"]
        assert f"{abs(t['foreign'][i]):,}" in r["all"] and f"{abs(t['trust'][i]):,}" in r["all"]
        a = dt.date.fromisoformat(D[i])
        assert f"{a.month}/{a.day}" in r["dt"] and f"{a.month}/{a.day}" in r["say"] and f"收 {t['close'][i]:,.0f}" in r["say"]
        assert r["aria"][0] == "slider" and f"{a.month}/{a.day}" in r["aria"][1]
        assert not any(w in r["say"] for w in ("建議", "可望", "預期", "看好", "看壞"))
    ex = next(r for r in o["read"] if r["i"] == 60)
    assert "除息 7 元" in ex["say"] and "不比漲跌" in ex["say"]                  # 官方沒給參考價的除息日，不拿前一天收盤硬比
    assert "除息 7 元" in next(r for r in o["read"] if r["i"] == 150)["say"]
    assert len({r["top"] for r in o["read"]}) == 1                               # 換日時圖的位置不跳動
    assert o["left"] == D[199] and o["right"] == D[201]


def test_timeline_is_read_once_and_retries_while_loading(st_m):
    o, _ = st_m
    assert o["calls"] == 1 and o["range"] == ["true", 1] and o["wait"] == ["ok", True]


def test_missing_rows_say_why_instead_of_looking_broken(st_m):
    t = st_m[0]["text"]
    assert "官方收盤價自" in t["few 1280"] and "起有資料" in t["few 1280"] and "只有最新一期 27,570 張" in t["few 1280"]
    for w in ("這段期間沒有官方收盤價可畫", "目前沒有官方逐日資料", "目前沒有官方融資資料"):
        assert w in t["none 1280"]
    assert "上櫃股目前只有最新一日的官方資料" in t["otc 1280"] and "暫時無法讀取" in t["err 1280"]
    assert "未還原除權息" in t["full 1280"] and "未公布" in t["full 1280"]
    assert "2026 第 3 季" in t["full 1280 fin"] and "23.00 元" in t["full 1280 fin"] and "法定期限 2027/3/31" in t["full 1280 fin"]
    assert "除息" in t["full 1280 news"] and "沒有股利公告或除權息紀錄" in t["none 1280 news"]


def test_touch_scrolls_unless_held(st_m):
    a, s1, s2 = st_m[0]["touch"]
    assert s1[1] > a[1] + 60 and s1[0] == a[0]            # 輕滑：頁面有捲、讀值沒變
    assert s2[1] == s1[1] and s2[0] != s1[0]              # 按住再移：讀值改變、頁面不動


def test_existing_tools_stay_reachable(st_m):
    o, _ = st_m
    for w in ("到價提醒", "筆記", "比較", "分享"):
        assert w in o["acts"]
    for w in ("技術線圖", "指標", "畫線", "設定"):
        assert w in o["tech"]


def test_sections_below_the_chart_by_role(st_m):
    """訊號、掃描池與國際行情來源只有站主看得到；沒有資料的段落只留一行。"""
    w = st_m[0]["who"]
    for x in ("掃描池", "本檔歷史訊號", "尚未觸發訊號", "VIX", "國際行情"):
        assert x not in w["member"]["t"] and x not in w["phone"]["t"] and x in w["owner"]["t"], x
    assert "近 180 天沒有訊號" in w["owner"]["t"]
    for x in ("行情與估值", "重點整理", "月營收年增率", "單季獲利率", "估值在同業的位置", "事件與公告"):
        assert x in w["member"]["t"] and x in w["owner"]["t"], x


def test_one_number_per_fact(st_m):
    """同一個月的月增、同業中位在整頁只有一個值；歷史表的舊值（+1.0%）不會出現在最新一期。"""
    t = st_m[0]["who"]["member"]["t"]
    assert "月增 −4.3%" in t and "月增 +1.0%" not in t
    assert "同業中位 24.6" in t and "中位 24.6" in t.replace("同業中位 24.6", "")


def test_median_label_sits_on_its_tick(st_m):
    for k in ("member", "phone"):
        g = st_m[0]["who"][k]["mid"]
        assert len(g) == 2 and max(g) < 2, (k, g)


def test_phone_sections_start_as_one_line(st_m):
    w = st_m[0]["who"]
    f = w["phone"]["f"]
    assert len(f) >= 6 and not any(o for o, _ in f) and all(s.strip() for _, s in f)      # 都收合，而且都寫了一行重點
    assert w["phone"]["h"] < 2600 and not w["member"]["f"]
    assert "今年 1～11 月" not in w["phone"]["t"] and "股價淨值比" in w["open"]


__all__ = ["st_m"] + [k for k in dir() if k.startswith("test_")]
