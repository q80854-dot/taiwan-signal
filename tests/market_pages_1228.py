"""2026-12-28 登入後第 3 批：自選股、市場總覽、市場環境、排行榜、ETF 專區、基本面雷達（templates/dashboard/16e、34f、37d 等）。
用瀏覽器守住：文字不重疊、不出界、沒有水平捲動；頁首先給當天一句話；分頁最多兩排；會員不發國際行情與盤中請求；
自選股在 iPad 直式主要欄位都看得到、標籤不撐高列；缺值不留空洞句子；換帳號會清掉清單的走勢序列。
由 test_ux_devices_1220_browser.py 匯入執行。資料全部虛構（測試股）；需要 node＋playwright，沒有時略過。"""
import json
import math
import re

import pytest

from tests.frame_overview_1228 import JS as _FRAME_JS
from tests.frame_overview_1228 import _daily
from tests.test_landing_browser import _node

MP_SIZES = [(320, 640), (390, 844), (768, 1024), (820, 1048), (1180, 820), (1440, 900)]
MP_PAGES = ["marketoverview", "rank", "watchlist", "etf", "radar", "market"]
_SCAN = _FRAME_JS[_FRAME_JS.index("const scan = "):_FRAME_JS.index("  for (const [w, h] of JSON.parse(sizes))")].replace("getElementById('page-overview')", "getElementById('page-' + _curPage)")


SP = "水泥 食品 塑膠 紡織纖維 電機機械 電器電纜 玻璃陶瓷 造紙 鋼鐵 橡膠 汽車 半導體 電腦及週邊設備 光電 通信網路 電子零組件 電子通路 建材營造 航運 金融保險".split()


def _mocks():
    dy = _daily()
    days, day = dy["index"]["dates"], dy["index"]["dates"][-1]
    stk = [{"code": str(9001 + i), "name": "測試股" + chr(65 + i), "sector": dy["sectors"]["items"][i % 12]["name"]} for i in range(20)]
    row = lambda i: {**stk[i], "close": 100 + 7.5 * i, "change_pct": round(6 - i * .7, 2), "change": 1.5, "value_yi": round(180 / (i + 1), 1), "volume_lots": 90000 - 4000 * i,
                     "foreign": 9000 - 900 * i, "trust": 1200 - 130 * i, "dealer": -300 + 40 * i, "total": 9900 - 990 * i}
    R = [row(i) for i in range(20)]
    by = lambda k, d=-1: sorted(R, key=lambda r: d * r[k])
    mk = {"date": day, "phase": "close", "n": 20, "excluded": 0, "live_time": None, "gain": by("change_pct"), "loss": by("change_pct", 1), "value": by("value_yi"), "volume": by("volume_lots")}
    sec = [{"sector": s["name"], "n": 20, "n_change": 20, "avg_change_pct": s["pct"], "up": 12, "down": 6, "share": 8.0} for s in dy["sectors"]["items"]]
    heat = [{"sector": s["name"], "n": 20, "avg": s["pct"], "up": 12, "down": 6, "share": 8.0, "leader": {"code": "9001", "name": "測試股A", "chg": 6.1}, "laggard": {"code": "9002", "name": "測試股B", "chg": -5.2}} for s in dy["sectors"]["items"]]
    st = {"date": day, "phase": "close", "sectors": sec, "heat": heat}
    con = {"code": "9001", "name": "測試股A", "sector": "半導體業", "weight": 12.5, "pct": 1.2, "points": 40.1, "check": "ok", "rank": 1}
    item = lambda i: {**stk[i], "market": "OTC" if i == 8 else "TSE", "price": 100 + 7.5 * i, "change": 1.5, "change_pct": round(4.5 - i, 2), "volume_lots": 85000 - i, "quote_date": day, "live": False,
                      "flags": ["處置"] if i == 3 else [], "flag_details": [{"label": "處置", "level": "fail", "period": "12/22～01/08", "reason": "測試"}] if i == 3 else [],
                      "pe": 20.1, "yield_pct": 3.2, "pb": 2.1, "ma20_gap": 1.2, "pos52": 60, "lo52": 80, "hi52": 200, "vol_ratio": 1.1, "rsi14": 55, "inst_foreign": 1200, "inst_trust": -30, "inst_total": 1170, "f_streak": 4, "t_streak": -1, "mg_bal": 15230, "mg_chg": -320, "mg_date": "2026-12-24", "inst_date": day}
    D60 = days[-60:]
    tx = dy["index"]["closes"][-60:]
    ser = {"ok": True, "date": day, "dates": D60, "taiex": tx, "taiex_pct": .4, "taiex_turnover_x": .77, "inst_dates": D60[-20:], "limits": [], "limits_note": None,
           "market_inst": {"lots": [(-1) ** i * 9000 for i in range(20)], "last_amt": 223.8, "last_date": day},
           "items": {stk[i]["code"]: {"closes": [100 + i + 8 * math.sin((k + i) / 7) for k in range(60)], "adjusted": False, "adj": "none", "have": 60, "since": D60[0], "pct60": 3.2 - i, "pct60_ex": True,
                                      "vol": 85000, "vol_x": 1.1, "vol_date": day, "inst": [(-1) ** k * 800 for k in range(20)], "inst_last": 1165, "inst_date": day} for i in range(9)}}
    news = [{"code": stk[i]["code"], "name": stk[i]["name"], "market": "TSE", "date": day, "time": "17:30", "subject": "公告本公司董事會決議（測試公告）", "category": "股利", "level": "high" if i == 3 else "low"} for i in (0, 3)]
    who = {"外資及陸資": {"tx_long": 21350, "tx_short": 102184, "tx_net_oi": -80834, "equiv_net_oi": -99484}, "投信": {"tx_long": 52810, "tx_short": 3120, "tx_net_oi": 49690, "equiv_net_oi": 50215},
           "自營商": {"tx_long": 11240, "tx_short": 9115, "tx_net_oi": 2125, "equiv_net_oi": 3904}}
    br = {"advancers": 651, "decliners": 321, "unchanged": 105, "limit_up": 18, "limit_down": 1, "total": 1077, "covered": 1077, "phase": "close", "quote_date": day}
    cats = {"tw": "國內股票", "foreign": "國外股票", "bond": "債券"}
    etf = [{"code": f"0{9900 + i}", "name": f"測試 ETF {i}", "cat": list(cats)[i % 3], "kind": "測試", "index": "測試指數", "price": 20 + i, "change_pct": round(3 - i * .2, 2), "value": 9e9 / (i + 1),
            "volume_lots": 1000, "size": 1e11 / (i + 1), "quote_date": day, "market": "TSE", "listed": "2020-01-01", "fx": False, "ex_date": None, "ex_cash": None} for i in range(24)]
    rad = [{**stk[i], "mk": "TSE", "period": "11511", "revenue_yi": 20 + i, "yoy": 60 - 6 * i, "mom": 3.1, "cum_yoy": 12.5, "pe": 8 + 2 * i, "pb": 1.5, "yield": 4.1, "score": 90 - i, "kinds": ["growth"]} for i in range(20)]
    return {
        "/api/me": {"login_enabled": True, "user": {"name": "測試會員", "email": "m@example.invalid", "owner": False, "picture": None, "sub": "t1"}},
        "/api/state": {"market_overview": {"index": {"twii": {"price": 38040.02, "chg": .4, "date": day}, "tpex": {"price": 277.41, "chg": .84, "date": day}}, "research_only": ["vix", "sp500", "dxy"],
                                           "foreign": {"net_buy_twd": 25.3e9, "date": day}, "margin": {"balance": 3.412e8, "chg_pct": .42, "date": day}}, "market_session": {"is_open": False}, "system_status": {"env_score": 95}},
        "/api/market/daily": dy,
        "/api/index/history": {"ok": True, "months": 14, "source": "測試", "missing_months": [], "series": [{"d": d, "o": c, "h": c + 90, "l": c - 90, "c": c, "v": 5e11} for d, c in zip(days, dy["index"]["closes"])]},
        "/api/market/rankings": {"date": day, "dates": {"TSE": day, "OTC": day}, "dates_mismatch": False, "phase": "close", "phases": {"TSE": "close", "OTC": "close"}, "markets": {"TSE": mk, "OTC": mk}, "sectors": sec, "heat": heat, "official_index": {"date": day, "items": [{"name": n + "類指數", "label": n, "change_pct": .3 * i - 3} for i, n in enumerate(SP)],
                                     "spans": {"20": {"from": days[-21], "taiex": 4.2, "items": {n + "類指數": 1.7 * i - 14 for i, n in enumerate(SP)}}}}, "sectors_by_market": {"TSE": st, "OTC": st}},
        "/api/market/inst-flow": {"days": [{"date": d, "foreign": 101200, "trust": -19960, "dealer": 8280, "total": 89520} for d in reversed(days[-20:])], "headline": {"foreign": {"sum5": 365040}, "trust": {"sum5": -53840}, "total": {"sum5": 342280}},
                                  "foreign_amount": {"date": day, "amounts": {"foreign": 25.3e9}}, "latest_date": day},
        "/api/market/breadth-trend": {"market": "TSE", "date": day, "run": 121, "series": [
            {"d": d, "above20": None, "n20": None, "above60": None, "n60": None, "high60": None, "low60": None, "nhl": None} if i == 20 else
            {"d": d, "above20": 500 + 9 * (i % 17), "n20": 1003, "above60": 460 + 7 * (i % 13), "n60": 961, "high60": 11 + i % 9, "low60": 7 + i % 5, "nhl": 955} for i, d in enumerate(D60)]},
        "/api/market/price-ranks": {"kind": "r20_up", "days": 20, "min_lots": 500, "adjusted": 31, "total": 640, "date": day, "dates_mismatch": False, "source": "official",
                                    "markets": {"TSE": {"date": day, "have": 21, "need": 21}, "OTC": {"date": day, "have": 3, "need": 21}},
                                    "items": [{**stk[i], "market": "TSE", "close": 100 + 7.5 * i, "change_pct": 1.2, "volume_lots": 9000, "v": round(48.31 - 2 * i, 2), "over": round(6.13 - i * .2, 2),
                                               "prev": 94.2 + i, "prev_date": days[-9]} for i in range(20)]},
        "/api/market/chip-ranks": {"kind": "mg_up", "group": "mg", "min_lots": 500, "date": day, "dates_mismatch": True, "source": "official", "total": 20,
                                   "markets": {"TSE": {"date": day}, "OTC": {"date": days[-2]}},
                                   "items": [{**stk[i], "market": "TSE", "close": 100 + 7.5 * i, "change_pct": -1.2, "volume_lots": 9000, "v": 12480 - 500 * i, "pct": 8.31 if i else None, "balance": 162480} for i in range(20)]},
        "/api/taifex": {"date": day, "foreign_equiv_net_oi": -99484, "items": who, "large": {"date": day, "top10_net": -12480, "market_oi": 128640}, "options": {}, "options_date": day, "pcr": {"date": day, "oi_ratio": 118.4}, "stale": []},
        "/api/market/turnover": {"ok": True, "days": [{"d": d, "value": 5.8e11 + i * 1e9, "shares": 9.4e9, "trades": 2.2e6} for i, d in enumerate(days[-40:])]},
        "/api/market/breadth": {**br, "date": day, "dates_mismatch": False, "tse": br, "otc": br},
        "/api/market/index-contrib": {"ok": True, "date": day, "computed_at": 1798094100, "points_ok": True, "index": {"close": 38040.02, "change": 768.89, "change_pct": 2.06},
                                      "check": {"status": "pass", "sum_points": 768.4, "official_points": 768.89, "resid": .49, "resid_pct": .06, "included": 1077, "excluded": 0, "warned": 1, "tolerance": 15, "tolerance_warn": 30},
                                      "summary": {"up_points": 859.4, "down_points": -91.0, "up_n": 651, "down_n": 321, "top_weight_sum": 62.98, "top_points_sum": 532.66},
                                      "top_weight": [con] * 6, "gainers": [con] * 6, "losers": [], "sectors": [], "all": [], "sources": []},
        "/api/my/watchlist": {"grp": "我的自選", "groups": [{"name": "我的自選", "count": 9}, {"name": "高股息觀察", "count": 4}], "items": [item(i) for i in range(9)], "series": ser},
        "/api/my/watchlist/news": {"codes": [s["code"] for s in stk[:9]], "source_ok": True, "news": news},
        "/api/my/prefs": {"ok": True, "prefs": {}}, "/api/my/alerts": {"items": []}, "/api/my/notifications": {"items": [], "unread": 0},
        "/api/etf": {"ok": True, "cats": cats, "items": etf, "info_date": day, "quote_date": day, "ex_missing": []},
        "/api/fundamentals_radar": {"ok": True, "count": {"growth": 20}, "generated_at": day + "T18:40:00+08:00", "valuation_dates": {"TSE": day, "OTC": day}, "rows": rad},
        "/api/macro": {"series": {}, "curve": None}, "/api/regime": {"components": {"volatility": {"state": "normal", "label": "正常波動", "annualized_pct": 18.4, "asof": day}}},
    }


MP_JS = r"""
const { chromium } = require('playwright');
(async () => {
  const [base, mocks, sizes, pages] = process.argv.slice(2), M = JSON.parse(require('fs').readFileSync(mocks, 'utf8')), P = JSON.parse(pages), b = await chromium.launch(), out = { scan: {}, say: {}, rows: {}, calls: [] }, errs = [], cut = d => new Date(Date.parse(d) + 1.4e8).toISOString();
  __SCAN__
  const now = cut(M['/api/market/daily'].date);
  const open = async (w, h, theme) => { const ctx = await b.newContext({ viewport: { width: w, height: h }, hasTouch: w < 1200, isMobile: w < 768, colorScheme: theme, reducedMotion: 'reduce' }), p = await ctx.newPage(); p.on('pageerror', e => errs.push(String(e))); p.calls = [];
    await p.clock.setFixedTime(new Date(now)); await p.addInitScript(t => { try { localStorage.setItem('dashTheme', t); localStorage.setItem('dashThemeV3', '1'); } catch (e) {} }, theme);
    await p.route(/fonts\.(googleapis|gstatic)\.com/, r => r.abort());
    await p.route('**/api/**', r => { const u = new URL(r.request().url()); p.calls.push(u.pathname + u.search); const x = M[u.pathname]; return r.fulfill({ status: x ? 200 : 503, contentType: 'application/json', body: JSON.stringify(x || { ok: false, error: 'test' }) }); });
    await p.goto(base + '/', { waitUntil: 'domcontentloaded' }); await p.waitForFunction(() => typeof mwDraw === 'function'); await p.evaluate(() => lzLoad('mkt')); await p.waitForTimeout(500); return p; };
  for (const [w, h] of JSON.parse(sizes)) { const p = await open(w, h, w === 390 || w === 1440 ? 'dark' : 'light');
    for (const id of P) { await p.evaluate(id => go(id), id); await p.waitForTimeout(650); const k = w + ' ' + id; out.scan[k] = await p.evaluate(scan);
      if (w === 820) out.say[id] = await p.evaluate(() => document.getElementById('phd-d').innerText);
      out.rows[k] = await p.evaluate(() => { const H = document.getElementById('page-' + _curPage), T = [...H.querySelectorAll('.m6-nav,.k6-rt,.mp-who,.f7-pr,#e6-tabs,.mw-tabs,.mw-segs')].filter(e => e.checkVisibility()); return new Set(T.flatMap(e => [...e.children].filter(c => c.checkVisibility()).map(c => Math.round(c.getBoundingClientRect().top / 12)))).size; }); }
    await p.evaluate(() => { go('watchlist'); return mwView('chips'); }); await p.waitForTimeout(350);   /* 12/29 自選股「籌碼」 */
    (out.chips = out.chips || {})[w] = [await p.evaluate(scan), await p.evaluate(() => ({ th: [...document.querySelectorAll('.wt-t thead th')].map(e => e.innerText.trim()).filter(Boolean), r: document.querySelector('.wt-t tbody tr:not(.ix)').innerText.replace(/\s+/g, ' '), t: document.getElementById('watchlist-container').innerText.replace(/\s+/g, ' ') }))];
    if (process.env.CHIP_SHOT) await p.screenshot({ path: process.env.CHIP_SHOT + 'chip' + w + '.png' }); await p.evaluate(() => { mwSortSel('mg_chg'); }); out.chips[w].push(await p.evaluate(scan), await p.evaluate(() => document.querySelector('.wt-t tbody tr:not(.ix)').innerText.replace(/\s+/g, ' '))); await p.evaluate(() => mwView('quote')); await p.waitForTimeout(200);
    if (w === 390 || w === 820) { await p.evaluate(() => go('radar')); await p.waitForTimeout(500);
      (out.rad = out.rad || {})[w] = await p.evaluate(() => { const T = document.querySelector('.rd-t'), H = () => [...document.querySelectorAll('.rd-t thead button')].map(e => e.dataset.k), a = H(), tr = [...T.querySelectorAll('tbody tr')], s = T.querySelector('tr.sel');
        const r = { cols: a, h: Math.max(...tr.map(e => e.offsetHeight)), foot: document.getElementById('f7-foot').innerText, cells: s ? [...new Set([...s.children].map(e => getComputedStyle(e).backgroundColor))] : [], frame: s ? getComputedStyle(s).backgroundColor : '' };
        r.when = [f7When('2026-12-24T10:40:00Z'), f7When('2026-12-24 18:40'), f7When('2026-12-24')]; return r; }); }
    if (w === 390 || w === 820) { const q = (out.pr = out.pr || {})[w] = {}; await p.evaluate(() => { go('rank'); k6Set('k', 'gain'); }); await p.waitForTimeout(300);
      for (const [k, t] of [['g20', '20 日'], ['hi', '新高新低'], ['vr', '量比'], ['mg', '融資增減']]) { await p.locator('#page-rank :is(.k6-rt,.mp-who) button', { hasText: new RegExp('^' + t + '$') }).click(); await p.waitForTimeout(350);
        q[k] = { scan: await p.evaluate(scan), ...await p.evaluate(() => ({ mask: getComputedStyle(document.querySelector('.k6-rt')).maskImage, on: [...document.querySelectorAll('#page-rank :is(.k6-rt,.mp-who) button.on')].map(e => e.innerText.trim()), say: document.getElementById('phd-d').innerText, src: document.getElementById('k6-src').innerText,
          th: [...document.querySelectorAll('.k6-t thead th')].map(e => e.innerText.trim()).filter(Boolean), r1: document.querySelector('.k6-t tbody tr').innerText.replace(/\s+/g, ' ') })) }; }
      q.wait = await p.evaluate(() => { _x6.k6.pr = { kind: 'vr', days: 20, items: [], markets: { TSE: { date: '2026-12-28', have: 9, need: 21 } } }; k6Draw(); return document.getElementById('k6-body').innerText; });
      await p.evaluate(() => go('marketoverview')); await p.waitForTimeout(500); q.brd = await p.evaluate(() => document.getElementById('m6-brd').innerText);
      const S = async t => { await p.locator('#m6-sec-tab button', { hasText: new RegExp('^' + t + '$') }).click(); await p.waitForTimeout(200); return await p.evaluate(() => document.getElementById('mo-sector').innerText.replace(/\s+/g, ' ')); };
      q.sp = [await S('20 日'), await p.evaluate(scan), await p.evaluate(() => { const r = [...document.querySelectorAll('.mp-r.sp:not(.hd)')].find(e => e.innerText.includes('水泥')), P = r.querySelector('.mp-p').getBoundingClientRect(), f = e => { const b = r.querySelector(e).getBoundingClientRect(); return ((b.left + b.width / 2 - P.left) / P.width * 2 - 1); }; return [f('.d'), f('.w'), document.querySelectorAll('.mp-r.sp:not(.hd)').length]; }), await S('60 日')]; await S('當天'); }
    out.calls.push(...p.calls); if (w === 820) {
      await p.evaluate(() => go('watchlist')); await p.waitForTimeout(300);
      out.wl = await p.evaluate(() => { const t = document.querySelector('.wt-t'), W = innerWidth, q = s => [...t.querySelectorAll(s)].map(e => e.getBoundingClientRect()), tg = [...t.querySelectorAll('.tg')].find(e => e.children.length > 2), R = [...tg.children].map(e => e.getBoundingClientRect());
        return { cols: [...t.querySelectorAll('thead th')].map(e => e.innerText.trim()).filter(Boolean).length, right: Math.max(...q('th,td').map(r => r.right)) <= W, tags: [...tg.children].map(e => e.innerText.trim()), h: R.slice(1).map(r => Math.round(r.height)), top: R.slice(1).map(r => Math.round(r.top)),
          rowH: [...new Set([...t.querySelectorAll('tbody tr:not(.ix)')].map(e => Math.round(e.getBoundingClientRect().height)))], feed: document.querySelector('#wlx-p-news .hd').innerText }; });
      out.clear = await p.evaluate(() => { const a = !!wlSer(); clearPrivateState(); return [a, !!(typeof _mw !== 'undefined' && _mw.ser)]; });
      await p.evaluate(() => go('marketoverview')); await p.waitForTimeout(500);
      out.fold = await p.evaluate(() => { const e = document.getElementById('mo-inst'), a = [e.tagName, e.open, e.querySelector('summary').innerText.replace(/\s+/g, ' ')]; m6Nav('mo-inst'); return [...a, e.open]; });
      out.contrib = await p.evaluate(() => { const T = () => document.getElementById('ic-b').innerText.replace(/\s+/g, ' '), full = T(); _ic.d = { ok: true, date: _ic.d.date, computed_at: 1, points_ok: true, index: { close: 38040.02 }, check: { status: 'pass' }, summary: {}, top_weight: _ic.d.top_weight }; icDraw(); return [full, T()]; });
      await p.evaluate(() => go('etf')); await p.waitForTimeout(500);
      out.etf = await p.evaluate(() => { const T = () => [[...document.querySelectorAll('.etf-t thead th')].map(e => e.className.split(' ')[0]), [...document.querySelectorAll('#etf-b .mp-no')].at(-1).innerText], a = T(); _etf.d.items[5].nav = 21.5; _etf.d.items[5].premium_pct = .3; etfList(); const c = T(); _etf.k = 'fee_12m_pct'; etfList(); return [a, c, _etf.k]; });
      await p.evaluate(() => go('marketoverview')); await p.waitForTimeout(300);
      await p.evaluate(() => { _x6.m = { ..._x6.m, dy: { ..._x6.m.dy, sectors: { ..._x6.m.dy.sectors, pct_basis: null, items: _x6.m.dy.sectors.items.map(x => ({ ...x, pct: null })) } }, rk: null }; m6SecPaint(); });
      out.nosec = await p.evaluate(() => document.getElementById('mo-sector').innerText); }
    await p.context().close(); }
  out.errs = errs; await b.close(); console.log(JSON.stringify(out));
})().catch(e => { console.error(e); process.exit(1); });
"""


@pytest.fixture(scope="module")
def mp(server, tmp_path_factory):  # noqa: F811
    f = tmp_path_factory.mktemp("mp") / "mocks.json"          # 假資料超過單一參數長度上限，用檔案傳
    f.write_text(json.dumps(_mocks(), ensure_ascii=False), encoding="utf-8")
    r = _node(MP_JS.replace("__SCAN__", _SCAN), server, str(f), json.dumps(MP_SIZES), json.dumps(MP_PAGES))
    assert r.returncode == 0, r.stderr[-3000:]
    return json.loads(r.stdout.strip().splitlines()[-1])


def test_market_pages_text_never_overlaps_or_leaves_the_screen(mp):
    assert len(mp["scan"]) == len(MP_SIZES) * len(MP_PAGES) and all(v["n"] > 40 for v in mp["scan"].values()), {k: v["n"] for k, v in mp["scan"].items()}
    assert {k: v for k, v in mp["scan"].items() if v["bad"] or v["sw"] > 0 or v["dw"] > 0} == {}
    assert mp["errs"] == []


def test_market_pages_start_with_one_dated_sentence_and_at_most_two_tab_rows(mp):
    assert {k for k, v in mp["say"].items() if not re.search(r"\d+/\d+|\d{4} 年 \d+ 月", v)} == set(), mp["say"]
    assert {k: v for k, v in mp["rows"].items() if v > 2} == {}


def test_multi_day_rankings_and_breadth(mp):
    """12/28：漲跌幅可看 5／20／60 日，另有創 60 日新高新低、量比；天數不夠要寫出來，不給較短期間的數字。"""
    for w, q in mp["pr"].items():
        for k in ("g20", "hi", "vr"):
            assert not q[k]["scan"]["bad"] and q[k]["scan"]["sw"] <= 0 and q[k]["scan"]["dw"] <= 0, (w, k, q[k]["scan"])
            assert re.search(r"\d+/\d+.*收盤", q[k]["say"]) and "上櫃連續的官方收盤只有 3 天" in q[k]["src"] and "31 檔" in q[k]["src"]
        assert q["g20"]["on"] == ["漲幅", "20 日"] and "20 日漲跌幅" in " ".join(q["g20"]["th"]) and "48.31" in q["g20"]["r1"]
        assert q["hi"]["on"] == ["新高新低", "創 60 日新高"] and "6.13" in q["hi"]["r1"] and (w == "390" or "94.2" in q["hi"]["r1"])
        assert "量比" in " ".join(q["vr"]["th"]) and "目前上市有 9 天" in q["wait"] and "21 個交易日" in q["wait"]
        assert "市場廣度" in q["brd"] and "1 個交易日沒有官方收盤存檔" in q["brd"] and "分母不同" in q["brd"]


def test_chip_ranking_and_multi_day_sector_strength(mp):
    """12/28：融資增減照實寫出沒列入的市場；類股 20 日的點和線照數值定位，沒有基準日就寫明，不用別天代替。"""
    for w, q in mp["pr"].items():
        m = q["mg"]
        assert not m["scan"]["bad"] and m["scan"]["sw"] <= 0 and m["scan"]["dw"] <= 0, (w, m["scan"])
        assert m["on"] == ["融資增減", "增加"] and "融資增減（張）" in " ".join(m["th"]) and "+12,480" in m["r1"] and "上櫃的資料日是" in m["src"] and "融資增加最多" in m["say"]
        assert m["mask"] == "none"                                                       # 遮罩會把滿版黑底一起裁掉
        t, scan, (dot, line, n), wait = q["sp"]
        assert not scan["bad"] and scan["sw"] <= 0 and scan["dw"] <= 0, (w, scan)
        assert "比加權強" in t and n == len(SP) and abs(dot - (-14 / 20)) < .02 and abs(line - 4.2 / 20) < .02, (dot, line)
        assert "還算不出 60 日漲跌" in wait


def test_member_pages_never_ask_for_world_or_intraday_data(mp):
    bad = [c for c in mp["calls"] if c.startswith(("/api/world", "/api/intraday", "/api/quote"))]
    assert bad == []
    wl = [c for c in mp["calls"] if c.split("?")[0] == "/api/my/watchlist"]
    assert wl and any("series=1" in c for c in wl) and not any(c.startswith("/api/instruments") for c in mp["calls"])     # 走勢序列跟著清單請求一起回來


def test_watchlist_chips_columns(mp):
    """12/29：自選股「籌碼」有連續天數與融資增減；資料日和法人不同天時寫在附註；手機第二行跟著排序欄；四種寬度都不重疊、不出界。"""
    for w, (s1, t, s2, r2) in mp["chips"].items():
        for x in (s1, s2):
            assert not x["bad"] and x["sw"] <= 0 and x["dw"] <= 0, (w, x)
        assert "連續天數從那一天往前數" in t["t"] and "融資是 12/24 餘額與較前一交易日的增減" in t["t"], w
        assert "−320" in r2, (w, r2)
        if int(w) < 768:
            assert "張，連買 4 日" in t["r"], (w, t["r"])
        if int(w) >= 768:
            assert "融資增減（張）" in "".join(t["th"]) and "連買 4 日" in t["r"] and "餘額 15,230" in t["r"] and "連賣" not in t["r"], (w, t)   # 1 天不寫「連」


def test_watchlist_on_ipad_keeps_columns_and_row_height(mp):
    w = mp["wl"]
    assert w["cols"] == 7 and w["right"]
    assert w["tags"] == ["9004", "處置", "公告 1"] and w["h"] == [20, 20] and len(set(w["top"])) == 1
    assert max(w["rowH"]) <= 62, w["rowH"]
    assert "9001 上市" in w["feed"] and "TSE" not in w["feed"]


def test_switching_account_clears_watchlist_series(mp):
    assert mp["clear"] == [True, False]


def test_market_overview_folds_and_missing_values_leave_no_hollow_sentences(mp):
    assert mp["fold"][:2] == ["DETAILS", False] and "外資 5 日 +365,040 張" in mp["fold"][2] and mp["fold"][3] is True
    full, bare = mp["contrib"]
    assert "合計權重 62.98%" in full and "成分股 1,077 檔" in full.replace("1077", "1,077") and "注意 1 檔" in full
    assert not re.search(r"— ?%|— 點|注意 檔|成分股 檔|前 — ", bare) and "依前一日市值權重排序的前 6 檔。" in bare, bare
    assert "漲跌尚未取得" in mp["nosec"]


def test_radar_phone_rows_are_two_lines_and_empty_column_is_dropped(mp):
    m, t = mp["rad"]["390"], mp["rad"]["820"]
    assert m["cols"] == ["code", "yoy", "pe", "yld", "score"] and m["h"] <= 80, m
    assert "per" not in t["cols"] and {"rev", "cum", "pe"} <= set(t["cols"])           # 各產業有效資料不到 5 檔，算不出「本益比 / 產業」就不列
    assert len(m["cells"]) == 1 and m["frame"] not in ("", "rgba(0, 0, 0, 0)", "transparent")   # 選到的那一檔：整列一個淺底色，不是一格一格
    assert "18:40" in m["foot"] and "T18" not in m["foot"] and "+08:00" not in m["foot"]
    assert m["when"] == ["12/24 18:40", "12/24 18:40", "12/24"]


def test_etf_columns_without_any_value_are_not_listed(mp):
    (cols, foot), (cols2, foot2), key = mp["etf"]
    assert not {"etf-nav", "etf-fee_12m_pct", "etf-div_sum"} & set(cols) and "官方淨值、折溢價、費用率與配息本次無法讀取" in foot
    assert "etf-nav" in cols2 and "etf-fee_12m_pct" not in cols2 and "費用率、配息的官方資料還沒有取得" in foot2 and "淨值與折溢價" not in foot2      # 有任何一檔有值才出現
    assert key == "value"                                                               # 排序不會停在沒列出的欄位


__all__ = ["mp"] + [n for n in dir() if n.startswith("test_")]
