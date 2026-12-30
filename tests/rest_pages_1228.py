"""2026-12-28 登入後第 5 批：每日報告、重大訊息、通知中心、績效、資料更新狀態、個股比較、設定、使用說明、問題回報、方法論，以及到價提醒、我的紀錄、通知面板（templates/dashboard/16f 等）。
用瀏覽器守住：文字不重疊、不出界；有資料的頁面先給一句話與日期；讀取失敗要說清楚並能重試，不停在「載入中」；
沒有結案時不擺一排「—」；一頁不重複發同一支請求；視窗開關後焦點回到原來的按鈕；換帳號會清掉自選股公告。
由 test_ux_devices_1220_browser.py 匯入執行。資料全部虛構（測試股）；需要 node＋playwright，沒有時略過。"""
import json

import pytest

from tests.my_feed_page_1228 import _feed, _it
from tests.market_pages_1228 import _SCAN
from tests.market_pages_1228 import _mocks as _market_mocks
from tests.test_landing_browser import _node

RS_SIZES = [(320, 640), (390, 844), (820, 1048), (1440, 900)]
RS_PAGES = ["report", "news", "events", "freshness", "compare", "settings", "guide", "feedback", "method"]


def _rest_mocks():
    m = _market_mocks()
    day = m["/api/market/daily"]["index"]["dates"][-1]
    prev = m["/api/market/daily"]["index"]["dates"][-2]
    roc = str(int(day[:4]) - 1911) + day[5:7] + day[8:]
    it = lambda label, value, chg, raw, rc: {"label": label, "value": value, "chg": chg, "raw": raw, "raw_chg": rc, "source": "twse"}  # noqa: E731
    news = [{"code": "9001", "name": "測試股A", "market": "TSE", "date": roc, "time": "172000", "subject": "公告本公司董事會決議股利分派（測試公告）", "negative": False},
            {"code": "9002", "name": "測試股B", "market": "TSE", "date": roc, "time": "162100", "subject": "公告本公司重大虧損（測試公告）", "negative": True}]
    rep = {"kind": "postmarket", "date": day, "generated_at": day + "T21:36:00+08:00", "member_view": True, "narrative_source": "rule", "tw_data_date": day, "missing": [],
           "narrative": "（本段由規則自動產生）\n【今日重點摘要】\n今日基調偏向「中性偏多」：外資買超 253 億（測試）。\n【台股收盤】\n加權指數收 38,040.02 點（測試）。",
           "facts": {"sections": [{"id": "taiwan", "title": "台股盤後", "items": [it("加權指數", "38,040.02", "+2.06%", 38040.02, 2.06), it("外資買賣超", "+253 億", "", 253, None)]}], "news": news}}
    ev = lambda k, t, d, hm, tk: {"kind": k, "title": t, "body": "測試內容", "ts": f"{d}T{hm}:00+08:00", "ticker": tk}  # noqa: E731
    fr = lambda k, n, p, d, s="latest": {"key": k, "name": n, "source": "測試來源", "publish": p, "date": d, "expected": day, "status": s, "detail": ""}  # noqa: E731
    m.update({
        "/api/report/postmarket": {"ok": True, "report": rep, "dates": [{"date": day, "kind": "postmarket", "headline": "外資買超（測試）", "twii_chg": 2.06}, {"date": prev, "kind": "postmarket", "headline": "量縮（測試）", "twii_chg": -.4}]},
        "/api/news/watch": {"codes": ["9001"], "news": news[:1], "source_ok": True}, "/api/material_news": {"ok": True, "items": news[1:]},
        "/api/events": {"events": [ev("market", "市場公告（測試）", day, "05:12", ""), ev("watch", "測試股C 收盤大漲（測試）", prev, "14:41", "9003.TW")]},
        "/api/freshness": {"now": day + " 20:10", "calendar": "ok", "version": "t", "late": ["b"], "abnormal": [], "items": [fr("a", "上櫃日行情", "15:30", day), fr("b", "上市日行情", "18:00", prev, "late"), fr("c", "融資餘額", "21:30", prev)]},
        "/api/my/feedback": {"items": [{"id": "a", "status": "done", "status_zh": "已處理", "category_zh": "資料不正確", "at": day + "T10:22:00+08:00", "page": "instrument", "message": "測試回報", "note": "測試回覆"}]},
        "/api/my/alerts": {"alerts": [{"code": "9001", "name": "測試股A", "target": 650, "stop": 560, "fired": {},
                                       "more": [{"side": "target", "price": 680, "fired": day}, {"side": "stop", "price": 540, "fired": None}]}]},
        "/api/me": {"login_enabled": True, "user": {"name": "測試會員甲", "email": "a@example.invalid", "owner": False, "picture": None}},
        "/api/my/feed": _feed("測試會員甲", "a***@example.invalid", unread=2, today=[
            _it("a1", "price", "到價提醒", "9001", "測試股A", "漲到 650.00 元", importance=3, unread=True, time="10:24"), _it("a2", "news", "重大訊息", "9002", "測試股B", "公告本公司重大虧損（測試公告）", unread=True, time="16:21"),
            _it("a3", "revenue", "月營收", "9001", "測試股A", "11 月營收年增 5.0%", importance=1)]),
        "/api/my/notify": {"prefs": {"move_pct": 5, "am": True, "pm": True, "quiet": True, "quiet_from": "22:00", "quiet_to": "07:00", "push_detail": False}, "kinds": [], "move_choices": [3, 5, 7, 9], "day_cap": 12},
        "/api/my/push": {"enabled": False},
        "/api/my/notifications": {"unread": 1, "notes": [{"id": 1, "title": "測試股A 漲到 650", "body": "測試", "code": "9001", "read": False, "kind": "", "at": day + "T13:31:00+08:00"}]},
        "/api/my/records": {"items": [{"code": "9001", "rev": 1, "note": "測試筆記", "q": 2000, "p": 560, "why": [{"d": day, "t": "測試理由", "px": 600, "pd": day}, {"d": day, "t": "<img src=x>", "px": None, "pd": None}]}],
                            "quotes": {"9001": {"name": "測試股A", "price": 612, "quote_date": day}}, "since": {"9001": [{"px": 612, "d": day, "pct": 2.0}, None]}},
    })
    return m


RS_JS = r"""
const { chromium } = require('playwright');
(async () => {
  const [base, mocks, sizes, pages] = process.argv.slice(2), M = JSON.parse(require('fs').readFileSync(mocks, 'utf8')), P = JSON.parse(pages), b = await chromium.launch(), out = { scan: {}, say: {}, calls: {} }, errs = [];
  __SCAN__
  const now = new Date(Date.parse(M['/api/market/daily'].date) + 5e7).toISOString();
  const open = async (w, h, theme) => { const ctx = await b.newContext({ viewport: { width: w, height: h }, hasTouch: w < 1200, isMobile: w < 768, colorScheme: theme, reducedMotion: 'reduce' }), p = await ctx.newPage(); p.on('pageerror', e => errs.push(String(e))); p.calls = []; p.down = null;
    await p.clock.setFixedTime(new Date(now)); await p.addInitScript(t => { try { localStorage.setItem('dashTheme', t); localStorage.setItem('dashThemeV3', '1'); } catch (e) {} }, theme);
    await p.route(/fonts\.(googleapis|gstatic)\.com/, r => r.abort());
    await p.route('**/api/**', r => { const u = new URL(r.request().url()); p.calls.push(u.pathname); const x = p.down && p.down.test(u.pathname) ? null : M[u.pathname]; return r.fulfill({ status: x ? 200 : 503, contentType: 'application/json', body: JSON.stringify(x || { ok: false, error: 'load_pending' }) }); });
    await p.goto(base + '/', { waitUntil: 'domcontentloaded' }); await p.waitForFunction(() => typeof frDraw === 'function'); await p.evaluate(() => lzLoad('mkt')); await p.waitForTimeout(500); return p; };
  for (const [w, h] of JSON.parse(sizes)) { const p = await open(w, h, w === 390 || w === 1440 ? 'dark' : 'light');
    for (const id of P) { p.calls.length = 0; await p.evaluate(id => go(id), id); await p.waitForTimeout(650); out.scan[w + ' ' + id] = await p.evaluate(scan);
      if (w === 1440) { out.say[id] = await p.evaluate(() => document.getElementById('phd-d').innerText); out.calls[id] = [...p.calls]; } }
    if (w === 390) { out.perf = await p.evaluate(() => { try { go('perf'); } catch (e) { return String(e); } return [!!document.getElementById('page-perf'), !!document.querySelector('.page.on,.page.active')]; });
      await p.evaluate(() => { go('events'); document.getElementById('nv-bell').focus(); }); await p.evaluate(() => mwAlertOpen('9001', '測試股A', 612)); await p.waitForTimeout(200);
      out.modal = await p.evaluate(() => { const m = document.getElementById('alert-modal'), x = m.querySelector('.box').getBoundingClientRect(); return { open: !m.hidden, inside: x.left >= 0 && x.right <= innerWidth && x.bottom <= innerHeight + 1, v: document.getElementById('am-target').value, focus: document.activeElement.id, h: Math.min(...[...m.querySelectorAll('input,.am-q button,.act .btn')].filter(e => e.offsetParent).map(e => e.offsetHeight)) }; });
      for (let i = 0; i < 14; i++) await p.keyboard.press('Tab'); out.trap = await p.evaluate(() => document.getElementById('alert-modal').contains(document.activeElement));
      await p.keyboard.press('Escape'); out.back = await p.evaluate(() => [document.getElementById('alert-modal').hidden, document.activeElement.id]);
      out.levels = await p.evaluate(async () => { const R = {}, q = k => amMore(k).map(x => +x.value), real = window.fetch; await mwAlertOpen('9001', '測試股A', 660); R.load = [q('t'), q('s')];
        amAdd('t', 720); R.full = [document.getElementById('am-at').hidden, amMore('t').every(x => x.getBoundingClientRect().height >= 44)];
        document.querySelector('#am-ms button').click(); R.drop = [q('s'), document.getElementById('am-as').hidden, document.activeElement.id];
        window.fetch = (u, o) => { if (o && o.method === 'PUT') { R.sent = JSON.parse(o.body); return Promise.resolve(new Response('{"ok":true}')); } return real(u, o); };
        amMore('t')[1].value = 655; await mwAlertSave(); R.blocked = !R.sent; amMore('t')[1].value = 720; await mwAlertSave(); window.fetch = real; R.closed = document.getElementById('alert-modal').hidden;
        const x = document.getElementById('my-alerts-card') || document.body.appendChild(Object.assign(document.createElement('div'), { id: 'my-alerts-card' })); await renderMyAlerts(); R.list = x.textContent.replace(/\s+/g, ' '); return R; });
      await p.evaluate(() => mwAlertOpen('9001', '測試股A', 612)); await p.waitForTimeout(200); if (process.env.RO_SHOT) await p.screenshot({ path: process.env.RO_SHOT + 'alert_levels.png' }); out.lvIn = await p.evaluate(() => { const b = document.querySelector('#alert-modal .box'); return b.scrollWidth <= b.clientWidth; }); await p.evaluate(() => mwAlertClose());
      await p.evaluate(() => document.getElementById('nv-bell').click()); await p.waitForTimeout(400);
      out.menu = await p.evaluate(() => { const L = [...document.querySelectorAll('#mnotif-list .mf-m')]; return { n: L.length, btn: L.every(e => e.tagName === 'BUTTON'), text: document.getElementById('mnotif-menu').innerText }; });
      out.clear = await p.evaluate(() => { const a = !!_newsW; clearPrivateState(); return [a, !!_newsW, document.getElementById('news-watch').innerText.includes('測試股A')]; }); }
    if (w === 820) { p.down = /news\/watch/; await p.evaluate(() => { _newsW = null; go('news'); }); await p.waitForTimeout(500);
      out.part = await p.evaluate(() => { const t = document.getElementById('news-watch').innerText; return [t.includes('自選股公告本次未取得'), t.includes('測試股B')]; });
      p.down = /report|news|feedback|freshness/; await p.evaluate(() => { _x7.rep = null; _x6.c = {}; _x6.t = {}; _newsW = null; _materialNews = []; _frLast = null; }); out.fail = {};
      for (const [id, box] of [['report', 'r7-body'], ['news', 'news-watch'], ['freshness', 'fr-tbody']]) { await p.evaluate(id => go(id), id); await p.waitForTimeout(500); out.fail[id] = await p.evaluate(b => document.getElementById(b).innerText, box); } }
    await p.context().close(); }
  out.errs = errs; await b.close(); console.log(JSON.stringify(out));
})().catch(e => { console.error(e); process.exit(1); });
"""


@pytest.fixture(scope="module")
def rs(server, tmp_path_factory):  # noqa: F811
    f = tmp_path_factory.mktemp("rs") / "mocks.json"
    f.write_text(json.dumps(_rest_mocks(), ensure_ascii=False), encoding="utf-8")
    r = _node(RS_JS.replace("__SCAN__", _SCAN), server, str(f), json.dumps(RS_SIZES), json.dumps(RS_PAGES))
    assert r.returncode == 0, r.stderr[-3000:]
    return json.loads(r.stdout.strip().splitlines()[-1])


def test_rest_pages_text_never_overlaps_or_leaves_the_screen(rs):
    assert len(rs["scan"]) == len(RS_SIZES) * len(RS_PAGES) and all(v["n"] > 12 for v in rs["scan"].values()), {k: v["n"] for k, v in rs["scan"].items()}
    assert {k: v for k, v in rs["scan"].items() if v["bad"] or v["sw"] > 0 or v["dw"] > 0} == {}
    assert rs["errs"] == []


def test_rest_pages_open_with_the_point_of_the_day(rs):
    assert "38,040.02" in rs["say"]["report"] and "中性偏多" in rs["say"]["report"]
    assert "自選股 2 則" in " ".join(rs["say"]["news"].split()) and "風險用語 1 則" in " ".join(rs["say"]["news"].split())          # 民國日期、六位數時間也認得；自選股裡帶風險用語的那則算在兩邊
    assert "3 件和你的股票有關" in rs["say"]["events"] and "1 件要留意" in rs["say"]["events"] and "上市日行情" in rs["say"]["freshness"]


def test_rest_pages_do_not_repeat_requests(rs):
    for page, limit in {"report": 11, "news": 2, "events": 2, "freshness": 2}.items():
        c = [x for x in rs["calls"][page] if "/market/daily" not in x]
        assert len(c) <= limit and len(c) == len(set(c)), (page, c)


def test_performance_page_is_not_sent_to_members(rs):
    """12/28（OWNER-1228-OK 第 16 項）：績效分析只有站主；會員用舊連結進來不會出現空白頁。"""
    import assets
    from pathlib import Path
    html = (Path(__file__).resolve().parent.parent / "templates/dashboard.html").read_text(encoding="utf-8")
    assert 'id="page-perf"' in html and 'id="page-perf"' not in assets.strip_owner_only(html)   # 測試伺服器沒有開會員登入，送的是站主版
    assert rs["perf"][1] is True, rs["perf"]


def test_price_alert_dialog_keeps_focus_and_gives_it_back(rs):
    m = rs["modal"]
    assert m["open"] and m["inside"] and m["v"] == "650" and m["focus"] == "am-target" and m["h"] >= 44, m
    assert rs["trap"] is True and rs["back"] == [True, "nv-bell"]
    assert rs["menu"]["n"] == 3 and rs["menu"]["btn"] and "漲到 650.00" in rs["menu"]["text"]


def test_several_prices_per_stock(rs):
    """12/29：每個方向最多 3 個價位。已經到過、沒有改的價位（650）不擋儲存；新加的價位仍要在正確的一邊。"""
    v = rs["levels"]
    assert v["load"] == [[680], [540]] and v["full"] == [True, True]
    assert v["drop"] == [[], False, "am-as"] and v["blocked"] is True and v["closed"] is True
    assert v["sent"] == {"code": "9001", "target": "650", "stop": "560", "more": {"target": [680, 720], "stop": []}}
    i = [v["list"].index(x) for x in ("680.00", "（今日已到）", "650.00", "560.00", "540.00")]
    assert i == sorted(i) and rs["lvIn"] is True


def test_switching_account_clears_watchlist_news(rs):
    assert rs["clear"][:2] == [True, False] and rs["clear"][2] is False


def test_failed_pages_say_so_and_never_stay_loading(rs):
    f = rs["fail"]
    assert rs["part"] == [True, True]                                        # 只有一半讀到：照列讀到的，並說明不完整
    assert "重新讀取" in f["report"] and "暫時無法讀取" in f["news"] and "暫時無法讀取" in f["freshness"], f
    assert not any("載入中" in v for v in f.values()), f


__all__ = ["rs"] + [n for n in dir() if n.startswith("test_")]
