"""2026-12-28 與我相關：通知頁、右上角面板、總覽的通知、通知設定（templates/dashboard/37e、16f）。
用瀏覽器守住：各尺寸文字不重疊、不出界；三個地方的未讀數相同；換帳號、登出立刻清空，前一個帳號還沒回來的請求作廢；
沒有推播金鑰就沒有任何推播按鈕；讀不到、沿用舊資料、沒有事件三種說法分得清楚；達標的股票才列、缺值寫「—」。
由 test_ux_devices_1220_browser.py 匯入執行。資料全部虛構（測試股）；需要 node＋playwright，沒有時略過。"""
import json

import pytest

from tests.market_pages_1228 import _SCAN
from tests.test_landing_browser import _node

MF_SIZES = [(320, 640), (390, 844), (820, 1048), (1180, 820), (1440, 900)]
DAY = "2026-12-28"


def _it(i, kind, kn, code, name, title, **o):
    return {"id": i, "kind": kind, "kind_name": kn, "code": code, "name": name, "title": title, "detail": "", "date": DAY, "time": "", "end": None, "importance": 2, "source": "公開資訊觀測站",
            "as_of": DAY + "T05:10:00+00:00", "stale": False, "held": None, "unread": False, "read": False, "lines": None, "tab": "co", "url": None, **o}


def _feed(who, mail, **o):
    return {"account": {"name": who, "email_masked": mail}, "date": DAY, "days": 30, "as_of": DAY + "T14:20:00+08:00", "unread": 0, "off": [], "next": None, "missing": [],
            "coverage": {"watch": 3, "holdings": 1, "alerts": 1, "stocks": 3}, "today": [], "upcoming": [], "read": [], **o}


def _mocks():
    long = "名稱很長的測試公司股份有限公司-KY"
    up = [_it("b1", "ex", "除權息", "9901", "測試股A", "除息", importance=3, unread=True, date="2026-12-30", detail="每股現金股利 2.5 元", held=123456789),
          _it("b2", "conf", "法說會", "9902", long, "法說會", date="2026-12-29", time="14:30", url="https://mops.twse.com.tw/mops/web/index")]
    a = _feed("測試會員甲", "a***@example.invalid", unread=4, off=["重要經濟數據"], next=up[1], upcoming=up, today=[
        _it("a1", "watch", "處置股、注意股", "9901", "測試股A", "列為處置股", importance=3, unread=True, date="2026-12-22", end="2026-12-31", detail="處置期間 12/22 到 12/31", source="證交所", held=123456789),
        _it("a2", "price", "到價提醒", "9902", long, "已觸及你設的價位", importance=3, unread=True, time="10:24", detail="你設的上漲提醒價 1,050 元。觸及的那一筆成交在 10:24。", source="你設定的到價提醒", tab="tech"),
        _it("a3", "close", "收盤後彙整", None, None, "2 檔收盤有變化", unread=True, time=None, as_of=DAY, lines=[
            {"code": "9901", "name": "測試股A", "close": 102, "pct": 6.25, "text": "外資連續 5 個交易日買超"}, {"code": "9905", "name": "測試股E", "close": None, "pct": None, "text": "收盤資料還沒有取得"}]),
        _it("a4", "news", "重大訊息", "9903", "測試股C", "公告本公司董事會決議召開股東常會<b>x</b>", time="13:40", url="javascript:alert(1)"),
        _it("a5", "revenue", "月營收", "9901", "測試股A", "11 月營收 120.0 億元，年增 5.0%", importance=1, stale=True, as_of="2026-12-26")],
        read=[_it("c1", "news", "重大訊息", "9901", "測試股A", "公告 11 月自結損益", date="2026-12-24", time="17:02", read=True)],
        missing=[{"kind": "quarter", "name": "季報", "note": "季報還沒有取得", "state": "missing"}, {"kind": "ex", "name": "除權息", "note": "除權息預告表最近一次成功是 12/26", "state": "stale"}])
    kinds = [{"key": k, "name": n, "on": True, "default": True, "close": k == "move", "ready": True, "when": "列入彙整"} for k, n in (("price", "到價提醒"), ("news", "重大訊息"), ("move", "收盤漲跌幅"), ("macro", "重要經濟數據"))]
    b = _feed("測試會員乙", "b***@example.invalid", unread=1, today=[_it("z1", "news", "重大訊息", "9988", "乙的測試股", "公告取得土地", unread=True)])
    return {"A": a, "B": b, "empty": _feed("測試會員甲", "a***@example.invalid"), "gap": _feed("測試會員甲", "a***@example.invalid", missing=a["missing"]),
            "none": _feed("測試會員甲", "a***@example.invalid", coverage={"watch": 0, "holdings": 0, "alerts": 0, "stocks": 0}),
            "notify": {"prefs": {"move_pct": 5, "am": True, "pm": True, "quiet": True, "quiet_from": "22:00", "quiet_to": "07:00", "push_detail": False}, "kinds": kinds, "move_choices": [3, 5, 7, 9], "day_cap": 12},
            "push": {"enabled": True, "public_key": "x", "max": 5, "devices": []},
            "events": [{"ts": DAY + "T02:00:00+00:00", "kind": "market", "title": "全球市場重大波動", "body": "測試指數單日下跌"}, {"ts": DAY + "T01:00:00+00:00", "kind": "news", "title": "舊格式的自選股重大訊息", "body": ""}]}


MF_JS = r"""
const { chromium } = require('playwright');
(async () => {
  const [base, file, sizes] = process.argv.slice(2), M = JSON.parse(require('fs').readFileSync(file, 'utf8')), b = await chromium.launch(), out = { scan: {}, text: {} }, errs = [];
  __SCAN__
  const user = n => ({ login_enabled: true, user: { name: n, email: n + '@example.invalid', owner: false, picture: null } });
  /* 等設定內容真的出現，不用固定秒數（CI 機器慢時會還沒載完） */
  const setReady = p => p.waitForFunction(() => /交易日/.test((document.getElementById('mf-set') || {}).innerText || ''));
  const open = async (w, h, o = {}) => { const ctx = await b.newContext({ viewport: { width: w, height: h }, hasTouch: w < 1200, isMobile: w < 768, reducedMotion: 'reduce' }), p = await ctx.newPage(); p.on('pageerror', e => errs.push(String(e.stack).slice(0, 300)));
    p.S = { feed: 'A', who: 'A', wait: 0, push: 0, posts: [], calls: [], me: 1, ...o };
    await p.clock.install({ time: new Date('2026-12-28T06:20:00Z') });
    await p.addInitScript(t => { try { localStorage.setItem('dashTheme', t); localStorage.setItem('dashThemeV3', '1'); } catch (e) {} }, w === 390 || w === 1440 ? 'dark' : 'light');
    await p.route(/fonts\.(googleapis|gstatic)\.com/, r => r.abort());
    await p.route('**/api/**', async r => { const u = new URL(r.request().url()).pathname, S = p.S, J = (x, s = 200) => r.fulfill({ status: s, contentType: 'application/json', body: JSON.stringify(x) }).catch(() => {}); S.calls.push(r.request().method() + ' ' + u);
      if (u === '/api/me') return J(S.solo ? { login_enabled: false, user: null } : S.me ? user(S.who) : { login_enabled: true, user: null });
      if (u === '/api/my/feed') { const f = S.feed; if (S.wait) await new Promise(k => setTimeout(k, S.wait)); return f === 'fail' ? J({ error: '與你相關的事件暫時無法讀取' }, 503) : J(M[f]); }
      if (u === '/api/my/feed/read') { const q = JSON.parse(r.request().postData()); S.posts.push(q); const F = JSON.parse(JSON.stringify(M[S.feed])); for (const k of ['today', 'upcoming']) F[k] = F[k].filter(x => { const hit = !q.ids || q.ids.includes(x.id); if (hit && x.unread) F.unread--; if (hit) { x.read = true; x.unread = false; F.read.unshift(x); } return !hit; }); return J(F); }
      if (u === '/api/my/notifications') return J({ unread: 3, notes: [{ id: 'n' }] });
      if (u === '/api/my/notify') { if (r.request().method() === 'PUT') { S.posts.push(JSON.parse(r.request().postData())); return J({ ok: true, prefs: M.notify.prefs, kinds: M.notify.kinds }); } return J(M.notify); }
      if (u === '/api/my/push') return J(S.push ? M.push : { enabled: false });
      if (u === '/api/events') return J({ events: M.events });
      if (u === '/api/state') return J({ signals: [], market_overview: {} });
      return J({ ok: false, error: '測試沒有這份資料' }, 503); });
    await p.goto(base + '/', { waitUntil: 'domcontentloaded' }); await p.waitForFunction(() => typeof mfLoad === 'function' && _meLoaded); await p.evaluate(() => go('events')); await p.waitForTimeout(450); return p; };
  const T = (p, id) => p.evaluate(id => { const e = document.getElementById(id); return e ? e.innerText.replace(/\s+/g, ' ').trim() : ''; }, id);
  const nums = p => p.evaluate(() => [document.getElementById('nv-bell').getAttribute('aria-label'), _mf.d && _mf.d.unread, document.getElementById('mnotif-cnt').textContent, document.getElementById('bell-cnt').textContent, document.getElementById('ev-count-badge').textContent, window._v4oUnread]);
  for (const [w, h] of JSON.parse(sizes)) { const p = await open(w, h);
    for (const t of ['today', 'upcoming', 'read', 'mkt']) { await p.evaluate(t => { mfTab(t); if (t === 'today') mfLines('a3'); }, t); await p.waitForTimeout(60); out.scan[w + ' ' + t] = await p.evaluate(scan); }
    const box = await p.evaluate(() => { document.getElementById('nv-bell').click(); const m = document.getElementById('mnotif-menu'), r = m.getBoundingClientRect(); return [r.left >= 0, r.right <= innerWidth, r.bottom <= innerHeight, m.scrollWidth <= m.clientWidth]; }); out.scan[w + ' menu'] = { box };
    await p.evaluate(() => { nvMenusOff(); go('settings'); }); await setReady(p); out.scan[w + ' settings'] = await p.evaluate(scan);
    if (w < 1200) { await p.evaluate(() => go('events')); await p.evaluate(() => mfTab('today')); await p.waitForTimeout(60); out.touch = (out.touch || []).concat(await p.evaluate(() => [...document.querySelectorAll('.mf-tabs button,.mf-ha .btn,.mf-a :is(a,button),.mf-tl select')].filter(e => e.checkVisibility() && e.getBoundingClientRect().height < 43.5).map(e => innerWidth + ' ' + e.innerText))); }
    await p.context().close(); }
  { const p = await open(1440, 900); out.nums = await nums(p); out.text.today = await T(p, 'mf-root'); out.text.say = await T(p, 'phd-d');
    out.html = await p.evaluate(() => [document.querySelectorAll('#mf-root .mf-t b b').length, [...document.querySelectorAll('#mf-root a')].map(a => a.getAttribute('href'))]);
    out.order = await p.evaluate(() => [...document.querySelectorAll('#mf-root .mf-g')].map(e => e.firstChild.textContent));
    await p.evaluate(() => mfTab('upcoming')); out.up = await p.evaluate(() => { const D = () => [...document.querySelectorAll('#mf-root .mf-w b')].map(e => e.innerText); const a = D(); mfBy('date'); return [a, D()]; }); out.text.up = await T(p, 'mf-root');
    await p.evaluate(() => mfTab('today')); await p.evaluate(() => mfLines('a3')); out.lines = await p.evaluate(() => document.querySelector('.mf-ln').innerText.replace(/\s+/g, ' ')); out.p0 = p.S.posts.length;
    await p.click('#nv-bell'); out.text.menu = await T(p, 'mnotif-menu'); out.p1 = p.S.posts.length;
    await p.evaluate(() => nvMenusOff()); await p.click('#mf-root [data-f=ra1]'); await p.waitForTimeout(200); out.after = await nums(p); out.posts = p.S.posts;
    await p.evaluate(() => mfTab('mkt')); out.text.mkt = await T(p, 'mf-root');
    const feeds = () => p.S.calls.filter(c => c === 'GET /api/my/feed').length, n0 = feeds(); await p.clock.runFor(121000); await p.waitForTimeout(100); out.poll = [feeds() - n0, p.S.calls.filter(c => c === 'GET /api/my/notifications').length];
    await p.evaluate(() => go('settings')); await setReady(p); out.text.set = await T(p, 'mf-set'); await p.click('#mf-set .mf-sw'); await p.waitForFunction(() => (document.getElementById('mf-sm') || {}).innerText?.startsWith('已儲存')); out.saved = [p.S.posts.at(-1), await T(p, 'mf-sm')];
    out.nopush = await p.evaluate(() => /mfPush(On|Off|Test)/.test(document.body.innerHTML)) || p.S.calls.some(c => /POST \/api\/my\/push/.test(c));
    await p.context().close(); }
  { const p = await open(1440, 900, { push: 1 }); await p.evaluate(() => go('settings')); await setReady(p); await p.waitForFunction(() => document.getElementById('mf-set').innerText.includes('手機與瀏覽器通知')); out.text.push = await T(p, 'mf-set'); await p.context().close(); }
  for (const f of ['empty', 'gap', 'none', 'fail']) { const p = await open(1440, 900, { feed: f }); out.text[f] = await T(p, 'phd-d') + '｜' + await T(p, 'mf-root'); await p.context().close(); }
  { const p = await open(1440, 900, { solo: 1 }); out.solo = [await p.evaluate(() => [document.getElementById('mf-root').hidden, document.getElementById('ev9').hidden, document.getElementById('mnotif-h').hidden]), p.S.calls.filter(c => c.includes('/api/my/feed'))]; await p.context().close(); }
  /* 換帳號：甲的畫面與還在路上的請求，都不能留給乙 */
  { const p = await open(1440, 900); const seen = () => p.evaluate(() => ['mf-root', 'mnotif-list', 'mnotif-who', 'v4o-nt', 'mf-set'].map(i => (document.getElementById(i) || {}).textContent || '').join('｜') + '｜' + document.getElementById('phd-d').textContent + '｜' + document.getElementById('nv-bell').getAttribute('aria-label'));
    await p.click('#nv-bell'); await p.waitForTimeout(80); const a = await seen(); p.S.wait = 400;
    out.swap = await p.evaluate(() => { mfLoad(); clearPrivateState(); return [_mf.d, _mfT, document.getElementById('mf-root').innerHTML, document.getElementById('mnotif-list').innerHTML, document.getElementById('nv-bell').getAttribute('aria-label')]; });
    await p.waitForTimeout(700); out.late = await p.evaluate(() => _mf.d); out.seen = [a, await seen()];
    p.S.wait = 0; p.S.who = 'B'; p.S.feed = 'B'; await p.reload({ waitUntil: 'domcontentloaded' }); await p.waitForFunction(() => typeof mfLoad === 'function' && _meLoaded); await p.evaluate(() => go('events')); await p.waitForTimeout(400); await p.click('#nv-bell'); out.b = await seen(); out.bn = await nums(p);
    out.store = await p.evaluate(() => JSON.stringify(localStorage) + JSON.stringify(sessionStorage));
    await p.context().close(); }
  out.errs = errs; await b.close(); console.log(JSON.stringify(out));
})().catch(e => { console.error(e); process.exit(1); });
"""


@pytest.fixture(scope="module")
def mf(server, tmp_path_factory):  # noqa: F811
    f = tmp_path_factory.mktemp("mf") / "mocks.json"
    f.write_text(json.dumps(_mocks(), ensure_ascii=False), encoding="utf-8")
    r = _node(MF_JS.replace("__SCAN__", _SCAN), server, str(f), json.dumps(MF_SIZES))
    assert r.returncode == 0, r.stderr[-3000:]
    return json.loads(r.stdout.strip().splitlines()[-1])


def test_my_feed_text_never_overlaps_or_leaves_the_screen(mf):
    pages = {k: v for k, v in mf["scan"].items() if "box" not in v}
    assert len(pages) == len(MF_SIZES) * 5 and all(v["n"] > 5 for v in pages.values()), {k: v["n"] for k, v in pages.items()}
    assert {k: v for k, v in pages.items() if v["bad"] or v["sw"] > 0 or v["dw"] > 0} == {}
    assert {k: v["box"] for k, v in mf["scan"].items() if "box" in v and v["box"] != [True] * 4} == {}
    assert mf["touch"] == [] and mf["errs"] == []


def test_my_feed_page_bell_panel_and_overview_share_one_unread_count(mf):
    assert mf["nums"] == ["通知，5 則未讀", 4, "4", "1", "5", 5]                       # 4 則與我相關＋1 則市場公告；舊格式的自選股消息不重複算
    assert mf["after"][:3] == ["通知，4 則未讀", 3, "3"] and mf["posts"][0] == {"ids": ["a1"]}
    assert mf["p0"] == 0 and mf["p1"] == 0                                         # 展開彙整、打開面板都不會自動標成已讀


def test_my_feed_sorts_by_importance_and_says_where_data_came_from(mf):
    t = mf["text"]
    assert mf["order"] == ["要留意", "一般", "其他"] and mf["up"] == [["12/30（三）", "12/29（二）"], ["12/29（二）", "12/30（三）"]]
    assert "目前有 5 件和你的股票有關，其中 2 件要留意" in t["say"] and "12/29（二）名稱很長的測試公司股份有限公司-KY法說會" in t["say"]
    for w in ("測試會員甲 a***@example.invalid", "持有 123,456,789 股", "還有 3 天", "沿用 12/26 的資料", "資料時間 12/28 13:10", "本次無法讀取：季報還沒有取得", "沿用較早的資料：除權息預告表最近一次成功是 12/26", "你關閉的類別：重要經濟數據"):
        assert w in t["today"], w
    assert mf["html"] == [0, []]                                                   # 標題不當成 HTML；不是 https 的連結不放
    assert "測試股E 9905 收盤資料還沒有取得 — —" in mf["lines"] and "+6.25" in mf["lines"]
    assert "全球市場重大波動" in t["mkt"] and "舊格式" not in t["mkt"]


def test_my_feed_tells_empty_missing_and_failed_apart(mf):
    t = mf["text"]
    assert "今天沒有和你的股票有關的事件" in t["empty"] and "無法讀取" not in t["empty"]
    assert "有部分資料本次無法讀取" in t["gap"] and "今天沒有相關事件。" not in t["gap"]
    assert "加入自選股" in t["none"] and "與你相關的事件暫時無法讀取。重新讀取" in t["fail"]
    assert mf["solo"] == [[True, False, True], []]                                 # 單人模式：只有系統紀錄，不問個人端點


def test_my_feed_polls_lightly(mf):
    assert mf["poll"][0] <= 1 and mf["poll"][1] >= 3                                # 兩分鐘內只在標過已讀後重抓一次整份，其餘只問很小的一份


def test_my_feed_settings_save_and_push_stays_hidden_without_a_key(mf):
    t = mf["text"]
    assert "交易日 7:43" in t["set"] and "一天最多 12 則" in t["set"] and "手機與瀏覽器通知" not in t["set"] and mf["nopush"] is False
    assert mf["saved"][0] == {"am": False} and mf["saved"][1].startswith("已儲存 ")
    assert "手機與瀏覽器通知" in t["push"] and "安靜時段" in t["push"]


def test_my_feed_is_wiped_at_once_when_the_account_changes(mf):
    assert mf["swap"] == [None, None, "", "", "通知"] and mf["late"] is None          # 立刻清空；甲還沒回來的請求回來後直接丟掉
    assert "測試股A" in mf["seen"][0] and not any(w in mf["seen"][1] for w in ("測試", "example.invalid", "9901"))
    assert "乙的測試股" in mf["b"] and not any(w in mf["b"] for w in ("測試會員甲", "a***", "測試股A", "9901")) and mf["bn"][1] == 1
    assert not any(w in mf["store"] for w in ("測試股", "9901", "9988", "example.invalid"))      # 不寫進瀏覽器儲存空間


__all__ = ["mf"] + [n for n in dir() if n.startswith("test_")]
