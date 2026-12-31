"""2026-12-20 站主要求：未登入首頁在電腦、平板、手機（Android 與 iPhone）都要好用。
用 Playwright 內建裝置描述檔（Chromium 模擬；沙箱沒有 WebKit，iPhone／iPad 的 Safari 引擎沒有實測）逐台檢查：
- 沒有水平捲動
- 觸控裝置上可點的連結與按鈕至少 44px 高、44px 寬（Apple HIG／Material 建議）
- 輸入欄字級至少 16px（iOS 小於 16px 點進去會自動放大頁面）、鍵盤類型（inputmode）合理
- 觸控輸入後試算器結果正確，窄螢幕結果數字不斷行
需要 node＋playwright；沒有時略過（設 REQUIRE_BROWSER=1 時改判失敗，見 conftest）。所有 API 在瀏覽器端攔截回假資料。"""
import json

import pytest

from tests.test_landing_browser import _have_playwright, _node
from tests.test_ui_audit_1220_browser import server  # noqa: F401  （共用同一個測試伺服器）

pytest.register_assert_rewrite("tests.frame_overview_1228")   # 外框與總覽的瀏覽器測試放在另一檔，由這裡收進瀏覽器工作（不必改 CI 設定）
from tests.frame_overview_1228 import *  # noqa: E402,F401,F403
pytest.register_assert_rewrite("tests.market_pages_1228")   # 市場各頁與自選股，同樣做法
from tests.market_pages_1228 import *  # noqa: E402,F401,F403
pytest.register_assert_rewrite("tests.my_feed_page_1228")   # 與我相關、通知設定，同樣做法
from tests.my_feed_page_1228 import *  # noqa: E402,F401,F403
pytest.register_assert_rewrite("tests.rest_pages_1228")   # 其餘會員頁與面板，同樣做法
from tests.rest_pages_1228 import *  # noqa: E402,F401,F403
pytest.register_assert_rewrite("tests.owner_pages_1228")   # 站主頁，同樣做法
from tests.owner_pages_1228 import *  # noqa: E402,F401,F403
pytest.register_assert_rewrite("tests.member_slim_page_1228")   # 會員版網頁，同樣做法
from tests.member_slim_page_1228 import *  # noqa: E402,F401,F403
pytest.register_assert_rewrite("tests.ui_qa_page_1228")   # 上線前逐頁找錯，同樣做法
from tests.ui_qa_page_1228 import *  # noqa: E402,F401,F403
pytest.register_assert_rewrite("tests.lazy_page_1228")   # 用到才載入的程式，同樣做法
from tests.lazy_page_1228 import *  # noqa: E402,F401,F403

from tests.new_member_page_1229 import *  # noqa: E402,F401,F403

from tests.flow_page_1231 import *  # noqa: E402,F401,F403
from tests.a11y_0101 import *  # noqa: E402,F401,F403

pytestmark = pytest.mark.skipif(not _have_playwright(), reason="需要 node＋playwright")

DEVICES = ["Desktop 1280", "iPad Mini", "iPad Mini landscape", "iPad Pro 11", "iPhone SE", "iPhone 15 Pro",
           "iPhone 15 Pro Max", "Pixel 7", "Galaxy S9+"]
SUM = {"ok": True, "next_scan": {"at": "2099-12-21T06:00:00+08:00", "name": "清晨複核"}, "index": [],
       "risk": {"per_trade_pct": 2.0, "daily_new_pct": 6.0, "portfolio_hard_cap_pct": 15.0, "max_positions": 5, "exdiv_block_days": 3},
       "final": None,
       "scan": {"universe": 1216, "examined": 1203, "passed": 1174, "date": "2026-12-18 22:05", "data_date": "2026-12-18",
                "found": None, "sent": None, "batch": {"name": "夜間複核", "final": False}}}

JS = r"""
const { chromium, devices } = require('playwright');
(async () => {
  const [base, sumJson, listJson] = process.argv.slice(2);
  const out = {}; const b = await chromium.launch();
  for (const name of JSON.parse(listJson)) {
    const d = name === 'Desktop 1280' ? { viewport: { width: 1280, height: 800 } } : devices[name];
    if (!d) { out[name] = { missing: true }; continue; }
    const ctx = await b.newContext({ ...d, deviceScaleFactor: 1 });
    const p = await ctx.newPage();
    await p.route('**/api/me', r => r.fulfill({ contentType: 'application/json', body: JSON.stringify({ login_enabled: true, user: null }) }));
    await p.route('**/api/public/pulse', r => r.fulfill({ contentType: 'application/json', body: '{}' }));
    await p.route('**/api/public/summary', r => r.fulfill({ contentType: 'application/json', body: sumJson }));
    await p.goto(base + '/', { waitUntil: 'domcontentloaded' });
    await p.waitForFunction(() => { const e = document.getElementById('lp-scan-date'); return e && !/載入/.test(e.textContent); });
    const sl = await p.$('#lp-c-sl'); await sl.scrollIntoViewIfNeeded();
    if (d.hasTouch) await sl.tap(); else await sl.click();
    await p.keyboard.press('Control+A'); await p.keyboard.type('99.9'); await p.waitForTimeout(150);
    out[name] = await p.evaluate(() => {
      const de = document.documentElement, w = document.getElementById('login-wall');
      const t = id => (document.getElementById(id) || {}).textContent || '';
      const coarse = matchMedia('(pointer:coarse)').matches;
      const small = [...w.querySelectorAll('a,button,input,[role=button]')].filter(e => {
        const r = e.getBoundingClientRect(), cs = getComputedStyle(e);
        if (!r.width || !r.height || cs.visibility === 'hidden' || cs.display === 'inline') return false;
        if (e.classList.contains('lp-skip') && r.bottom < 0) return false;   // 跳到主要內容：只有鍵盤焦點時才出現
        return r.height < 44 || r.width < 44;
      }).map(e => `${(e.textContent || e.id).trim().slice(0, 12)} ${Math.round(e.getBoundingClientRect().width)}x${Math.round(e.getBoundingClientRect().height)}`);
      const inputs = [...w.querySelectorAll('#lp-cal input')].map(e => ({ fs: parseFloat(getComputedStyle(e).fontSize), im: e.getAttribute('inputmode') }));
      const wrapped = ['lp-c-bud', 'lp-c-sh', 'lp-c-nv', 'lp-c-cash'].filter(id => {
        const e = document.getElementById(id); if (!e) return false;
        const lh = parseFloat(getComputedStyle(e).lineHeight) || parseFloat(getComputedStyle(e).fontSize) * 1.2;
        return e.getBoundingClientRect().height > lh * 1.5;
      });
      return { coarse, vw: de.clientWidth, sw: de.scrollWidth, small, inputs, wrapped,
               sh: t('lp-c-sh'), nv: t('lp-c-nv'), cash: t('lp-c-cash'), warn: t('lp-c-warn') };
    });
    await ctx.close();
  }
  await b.close(); console.log(JSON.stringify(out));
})().catch(e => { console.error(e); process.exit(1); });
"""


@pytest.fixture(scope="module")
def dev(server):  # noqa: F811
    r = _node(JS, server, json.dumps(SUM, ensure_ascii=False), json.dumps(DEVICES))
    assert r.returncode == 0, r.stderr[-3000:]
    return json.loads(r.stdout.strip().splitlines()[-1])


@pytest.mark.parametrize("name", DEVICES)
def test_landing_usable_on_device(dev, name):
    d = dev[name]
    assert not d.get("missing"), f"Playwright 沒有 {name} 的裝置描述檔"
    assert d["sw"] <= d["vw"], (name, "水平捲動", d["sw"], d["vw"])
    assert d["sh"] == "40,000 股" and d["nv"] == "4,000,000 元" and d["cash"] == "2,000 股" and "超過" in d["warn"], (name, d)
    assert d["wrapped"] == [], (name, "試算數字斷行", d["wrapped"])
    for i in d["inputs"]:
        assert i["fs"] >= 16, (name, "輸入欄字級小於 16px，iOS 會自動放大", i)
    assert [i["im"] for i in d["inputs"]] == ["numeric", "decimal", "decimal"], (name, d["inputs"])
    if d["coarse"]:   # 觸控裝置（手機、平板）
        assert d["small"] == [], (name, "觸控目標小於 44px", d["small"])


# ── 登入後各頁（2026-12-20 第二輪）：單人模式（login_enabled=false）可看到所有頁面 ──
IN_DEVICES = ["iPhone SE", "Pixel 7", "iPad Mini"]
IN_PAGES = ["overview", "instrument", "history", "rank", "marketoverview", "calendar", "guide", "watchlist",
            "settings", "freshness", "health", "fbadmin", "backtest", "learning", "diag"]

JS_IN = r"""
const { chromium, devices } = require('playwright');
(async () => {
  const [base, devJson, pagesJson] = process.argv.slice(2);
  const out = {}; const b = await chromium.launch();
  for (const name of JSON.parse(devJson)) {
    const ctx = await b.newContext({ ...devices[name], deviceScaleFactor: 1 });
    const p = await ctx.newPage();
    await p.route('**/api/me', r => r.fulfill({ contentType: 'application/json', body: JSON.stringify({ login_enabled: false, user: null }) }));
    await p.goto(base + '/', { waitUntil: 'domcontentloaded' });
    await p.waitForFunction(() => typeof go === 'function'); await p.waitForTimeout(800);
    // 固定帶入一檔訊號：表格裡的名稱按鈕也要量到（12/30：沒有訊號時量不到，曾漏掉 20px 高的按鈕）
    await p.evaluate(() => v4oSignal({ active_signals: [{ code: '9001', name: '測試股A', direction: 'buy', current_price: 16903.36, stop_loss: 16000, tp1: 17931.52, entry_zone_low: 16800, entry_zone_high: 16900, change_pct: 1.2, generated_at: '2026-12-18T08:20:00+08:00' }] }));
    out[name] = {};
    for (const id of JSON.parse(pagesJson)) {
      await p.evaluate(id => go(id), id); await p.waitForTimeout(400);
      out[name][id] = await p.evaluate(id => {
        const pg = document.getElementById('page-' + id), de = document.documentElement;
        if (!pg || !pg.classList.contains('on')) return { missing: true };
        const vis = e => { const r = e.getBoundingClientRect(), s = getComputedStyle(e); return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'inline'; };
        const small = [...pg.querySelectorAll('a[href],a[onclick],button,input:not([type=hidden]):not([type=checkbox]):not([type=radio]),select,[role=button],[role=tab],summary')]
          .filter(vis).filter(e => e.getBoundingClientRect().height < 44)
          .map(e => `${(e.textContent || e.id).trim().slice(0, 10)} ${Math.round(e.getBoundingClientRect().height)}px`);
        const inp = [...pg.querySelectorAll('input:not([type=checkbox]):not([type=radio]):not([type=hidden]),select,textarea')]
          .filter(vis).map(e => `${e.id || e.className} ${getComputedStyle(e).fontSize}`).filter(s => parseFloat(s.split(' ').pop()) < 16);
        const nav = [...document.querySelectorAll('.nvt a, .nvt button, .nvb .tab, .nv-sub a')].filter(vis).filter(e => e.getBoundingClientRect().height < 44).length;
        return { coarse: matchMedia('(pointer:coarse)').matches, vw: de.clientWidth, sw: de.scrollWidth, small, inp, nav };
      }, id);
    }
    await ctx.close();
  }
  await b.close(); console.log(JSON.stringify(out));
})().catch(e => { console.error(e); process.exit(1); });
"""


@pytest.fixture(scope="module")
def dev_in(server):  # noqa: F811
    r = _node(JS_IN, server, json.dumps(IN_DEVICES), json.dumps(IN_PAGES))
    assert r.returncode == 0, r.stderr[-3000:]
    return json.loads(r.stdout.strip().splitlines()[-1])


@pytest.mark.parametrize("name", IN_DEVICES)
def test_logged_in_pages_touch_friendly(dev_in, name):
    """登入後各頁在手機、平板：沒有水平捲動、輸入框 ≥16px（避免 iPhone 自動放大）、按鈕／分頁籤／側欄 ≥44px。"""
    bad = {}
    for pid, d in dev_in[name].items():
        assert not d.get("missing"), (name, pid, "頁面沒有切換成功")
        assert d["coarse"], name
        issues = []
        if d["sw"] > d["vw"]:
            issues.append(f"水平捲動 {d['sw']}>{d['vw']}")
        if d["inp"]:
            issues.append(f"輸入框字級小於 16px {d['inp']}")
        if d["small"]:
            issues.append(f"觸控目標小於 44px {d['small'][:6]}")
        if d["nav"]:
            issues.append(f"側欄項目小於 44px ×{d['nav']}")
        if issues:
            bad[pid] = issues
    assert bad == {}, (name, bad)


# ── 2026-12-26 站主回報：手機上「系統工具」頁很難讀（實測約 42 個畫面長，維運中心的值被擠成一個字一行）。
# 重排後的行為：分區切換一次只顯示一區、長的值換到標題下方、抓取監控每份資料一列、次要區塊預設收合。
JS_DIAG = r"""
const { chromium } = require('playwright');
(async () => {
  const [base] = process.argv.slice(2);
  const b = await chromium.launch(); const out = {};
  const LONG = '無法讀取｜目前 —｜期間 —｜樣本 —｜排程紀錄無法讀取（資料庫）；這是一段很長的說明文字，用來確認手機上不會被擠成一個字一行';
  const ops = { at: '2026-12-26 14:00:00', age_s: 1, counts: { ok: 1, fail: 1 }, cards: [
    { title: '正式網站', state: 'fail', scope: '服務健康度', facts: [['站內心跳檢查', '需要處理'], ['08:20 正式訊號定案成功率（目標 ≥ 99%，近 30 個交易日、08:58 前完成）', LONG]] },
    { title: '資料庫', state: 'ok', scope: '容量與連線', facts: [['往返時間', '1 ms']] }] };
  const day = (k) => ({ d: '2026-12-' + String(13 + k).padStart(2, '0'), md: '12/' + (13 + k), wd: '一', kind: 'trade' });
  const item = (key, name, st) => ({ key, name, category: '行情', importance: 'critical', use: '用途說明', cadence: 'daily', publish: '16:30',
    health: { st, why: st === 'warn' ? '最近 1 次抓取失敗，之前成功過' : '' }, history: Array.from({ length: 14 }, () => ({ st: 'ok' })), ok_rate14: 83,
    sources: [{ id: 'a', name: '官方' }], audience: {}, last: {}, last_ok: {} });
  const crw = { at: 1798264800, boot_at: 1798264000, health: { score: 55, counts: {}, verdict: '大致正常' }, slo: [], incidents: [], proposals: {}, groups: ['行情'],
    days: Array.from({ length: 14 }, (_, k) => day(k)), items: [item('tse_quote', '上市日行情', 'warn'), item('otc_quote', '上櫃日行情', 'ok')], hosts: [], cross: {} };
  for (const [name, w] of [['phone', 390], ['tablet', 820], ['desktop', 1280]]) {
    const ctx = await b.newContext({ viewport: { width: w, height: 844 }, isMobile: w < 700, hasTouch: w < 700 });
    const p = await ctx.newPage(); const errs = []; p.on('pageerror', e => errs.push(String(e).slice(0, 160)));
    await p.route('**/api/admin/ops', r => r.fulfill({ contentType: 'application/json', body: JSON.stringify(ops) }));
    await p.route('**/api/admin/crawler', r => r.fulfill({ contentType: 'application/json', body: JSON.stringify(crw) }));
    await p.goto(base + '/', { waitUntil: 'domcontentloaded' });
    // 身分確認（/api/me）前一律視為會員，站主頁會被擋下；慢的機器上不等就會永遠停在原頁
    await p.waitForFunction(() => typeof go === 'function' && typeof dgView === 'function' && !(window._ownerOnly || []).includes('diag'));
    await p.evaluate(() => { go('diag'); fetchCrawler(true); });
    await p.waitForSelector('#ops-grid .ops-card'); await p.waitForSelector('#crw-panel tr.crw-row', { state: 'attached' });
    const vis = () => p.evaluate(() => [...new Set([...document.querySelectorAll('#page-diag [data-dg]')].filter(e => e.getClientRects().length).map(e => e.dataset.dg))]);
    const r = { nav: await p.evaluate(() => { const n = document.getElementById('dg-nav'); return { shown: !!n.getClientRects().length, keys: [...n.querySelectorAll('button')].map(x => x.dataset.dgv) }; }) };
    r.visFirst = await vis();
    r.ops = await p.evaluate(() => { const cs = [...document.querySelectorAll('#ops-grid .ops-card')]; const dd = cs[0].querySelectorAll('dd')[1];
      const narrow = [...document.querySelectorAll('#ops-grid dd')].filter(e => e.getClientRects().length && e.textContent.length > 6 && e.getBoundingClientRect().width < 70).length;
      return { narrow, long: cs[0].querySelectorAll('.ops-kv.long').length, segs: cs[0].querySelectorAll('.ops-kv.long .ops-seg').length,
               ddW: Math.round(dd.getBoundingClientRect().width), ddH: Math.round(dd.getBoundingClientRect().height), card0Body: !!cs[0].querySelector('dl').getClientRects().length,
               card1Body: !!cs[1].querySelector('dl').getClientRects().length }; });
    if (r.nav.shown) {
      await p.click('#ops-grid .ops-card:nth-child(2) h4');
      r.card1Open = await p.evaluate(() => !!document.querySelectorAll('#ops-grid .ops-card')[1].querySelector('dl').getClientRects().length);
      await p.click('#dg-nav button[data-dgv="crw"]');
      r.visCrw = await vis();
      r.crw = await p.evaluate(() => { const rows = [...document.querySelectorAll('#crw-panel tr.crw-row')]; const box = document.getElementById('crw-q-h').closest('.crw-box');
        const grid = document.getElementById('crw-grid-h').closest('.crw-box'); const intro = document.getElementById('crw-introd');
        return { rowH: rows.map(x => Math.round(x.getBoundingClientRect().height)), hidden: !rows[0].querySelector('td[data-l="來源"]').getClientRects().length,
                 why: [!!rows[0].querySelector('td[data-l="狀態"] small').getClientRects().length, !!rows[1].querySelector('td[data-l="狀態"] small').getClientRects().length],
                 qFold: box.dataset.fold, qBody: !!document.getElementById('crw-q').getClientRects().length, gridFold: grid.dataset.fold,
                 help: !!grid.querySelector('.crw-help').getClientRects().length, hbtn: !!grid.querySelector('.dg-hbtn'), introOpen: intro.open, sw: document.documentElement.scrollWidth }; });
      await p.click('#crw-q-h');
      r.qOpen = await p.evaluate(() => !!document.getElementById('crw-q').getClientRects().length);
      await p.click('#crw-grid-h ~ .dg-hbtn');
      r.helpOpen = await p.evaluate(() => !!document.getElementById('crw-grid-h').closest('.crw-box').querySelector('.crw-help').getClientRects().length);
      await p.click('#crw-panel tr.crw-row');
      r.drawer = await p.evaluate(() => !document.getElementById('crw-drawer').hidden);
    } else {
      r.crw = await p.evaluate(() => ({ introOpen: document.getElementById('crw-introd').open, src: !!document.querySelector('#crw-panel tr.crw-row td[data-l="來源"]').getClientRects().length,
        qBody: !!document.getElementById('crw-q').getClientRects().length, help: !!document.querySelector('#crw-panel .crw-box > .crw-help').getClientRects().length }));
    }
    r.todo = await p.evaluate(async () => { const el = document.getElementById('dg-todo'), c = document.querySelector('#ops-grid .ops-card'); c.dataset.fold = '1';
      const text = el.innerText, first = document.querySelector('#page-diag .pad').firstElementChild === el && el.getClientRects().length > 0;
      el.querySelector('[data-dgo=ops]').click(); return { text, first, jump: { view: document.getElementById('page-diag').dataset.dgv, open: c.dataset.fold } }; });
    r.errs = errs; out[name] = r; await ctx.close();
  }
  console.log(JSON.stringify(out)); await b.close();
})().catch(e => { console.error(e); process.exit(1); });
"""


def test_diag_page_sections_folding_and_todo_1226(server):
    r = _node(JS_DIAG, server)
    assert r.returncode == 0, r.stderr[-3000:]
    o = json.loads(r.stdout.strip().splitlines()[-1])
    ph, dk = o["phone"], o["desktop"]
    assert ph["errs"] == [] and dk["errs"] == []
    # 手機：分區切換出現，一次只顯示一區（預設第一區＝總覽）
    assert ph["nav"]["shown"] and ph["nav"]["keys"][:4] == ["ops", "sec", "set", "crw"] and {"tools", "diag"} <= set(ph["nav"]["keys"])
    assert ph["visFirst"] == ["ops"] and ph["visCrw"] == ["crw"]
    # 維運中心：長的值換到標題下方、佔滿整行（原本寬度只剩一個字、高度上千像素）；正常的卡片先收起、點標題展開
    assert ph["ops"]["ddW"] > 200 and ph["ops"]["ddH"] < 160
    assert ph["ops"]["card0Body"] is True and ph["ops"]["card1Body"] is False and ph["card1Open"] is True
    # 抓取監控：每份資料一列（來源等細節收進抽屜）、只有有問題的列顯示原因、次要區塊預設收合、說明收進按鈕
    assert max(ph["crw"]["rowH"]) <= 120 and ph["crw"]["hidden"] is True and ph["crw"]["why"] == [True, False]
    assert ph["crw"]["qFold"] == "1" and ph["crw"]["qBody"] is False and ph["qOpen"] is True
    assert ph["crw"]["gridFold"] == "0" and ph["crw"]["help"] is False and ph["crw"]["hbtn"] is True and ph["helpOpen"] is True
    assert ph["crw"]["introOpen"] is False and ph["crw"]["sw"] <= 390 and ph["drawer"] is True
    # 平板與桌機（12/28 起）：同樣分區切換、有事的攤開、說明收進按鈕；表格欄位都在
    for d in (o["tablet"], dk):
        assert d["errs"] == [] and d["nav"]["shown"] and d["visFirst"] == ["ops"] and d["visCrw"] == ["crw"]
        assert d["ops"]["card0Body"] is True and d["ops"]["card1Body"] is False and d["card1Open"] is True
        assert d["crw"]["qBody"] is False and d["qOpen"] is True and d["crw"]["help"] is False and d["helpOpen"] is True and d["drawer"] is True
    assert dk["crw"]["hidden"] is False
    # 最上面先列「需要處理的事」：異常的卡片在裡面，正常的不列；按「查看」會切到那一區並攤開
    for name in ("phone", "tablet", "desktop"):
        t = o[name]["todo"]
        assert t["first"] and "正式網站" in t["text"] and "資料庫" not in t["text"], name
        assert t["jump"] == {"view": "ops", "open": "0"}, name
    # 站主 12/26 截圖：桌機與平板寬度同樣會被擠成一個字一行（原本只修了手機）。任何寬度都不可以有超過 6 個字、寬度卻不到 70px 的數值；
    # 用「｜」分段的長數值換到標題下方、一段一行
    for name in ("phone", "tablet", "desktop"):
        assert o[name]["ops"]["narrow"] == 0 and o[name]["ops"]["ddW"] > 200 and o[name]["ops"]["ddH"] < 160, name
        assert o[name]["ops"]["long"] == 1 and o[name]["ops"]["segs"] == 4, name


# ── 首屏文字不可互相疊到（2026-12-28 站主 iPad 直式回報：指數標籤疊在登入說明上） ──
HERO_SIZES = [(320, 568), (375, 553), (375, 667), (390, 664), (390, 844), (430, 740), (507, 950), (744, 1000), (768, 900),
              (768, 954), (820, 1048), (820, 1180), (834, 1060), (1024, 1240), (1024, 768), (1133, 630), (1180, 690),
              (1280, 720), (1440, 900), (1920, 1080), (844, 390)]
JS_HERO = r"""
const { chromium } = require('playwright');
(async () => {
  const [base, sumJson, pulseJson, sizes] = process.argv.slice(2);
  const b = await chromium.launch(), p = await b.newPage(), out = {};
  const j = (u, body) => p.route(u, r => r.fulfill({ contentType: 'application/json', body }));
  await j('**/api/me', JSON.stringify({ login_enabled: true, user: null })); await j('**/api/public/pulse', pulseJson); await j('**/api/public/summary', sumJson);
  await p.goto(base + '/', { waitUntil: 'domcontentloaded' });
  await p.waitForFunction(() => /\d/.test((document.getElementById('lp-ix-ch') || {}).textContent || ''));
  for (const [w, h] of JSON.parse(sizes)) {
    await p.setViewportSize({ width: w, height: h }); await p.waitForTimeout(150);
    out[w + 'x' + h] = await p.evaluate(() => {
      const H = document.querySelector('.lp-hero'), end = H.getBoundingClientRect().bottom, L = [];
      const box = (r, t, g) => { if (r.width > 2) L.push({ x: r.left, y: r.top, r: r.right, b: r.bottom, t, g }); };
      const tw = document.createTreeWalker(H, 4);
      while (tw.nextNode()) { const n = tw.currentNode, e = n.parentElement; if (!n.textContent.trim()) continue;
        const g = e.closest('.lp-mk,.lp-yr span,.lp-now,h1,.lp-lede,.lp-cta a,.lp-cta button,.lp-note,.lp-hb p') || e, q = document.createRange(); q.selectNodeContents(n);
        for (const r of q.getClientRects()) box(r, n.textContent.trim().slice(0, 10), g); }
      for (const e of H.querySelectorAll('.lp-cta a,.lp-cta button')) box(e.getBoundingClientRect(), '按鈕', e);
      const bad = new Set();
      L.forEach((a, i) => { const year = /^20\d\d$/.test(a.t);
        if (!year && (a.x < 0 || a.r > innerWidth + 1) || a.b > end + 1) bad.add('出界：' + a.t);
        for (const c of L.slice(i + 1)) if (a.g !== c.g && Math.min(a.r, c.r) - Math.max(a.x, c.x) > 1 && Math.min(a.b, c.b) - Math.max(a.y, c.y) > 2) bad.add(a.t + ' × ' + c.t); });
      return { bad: [...bad], n: L.length };
    });
  }
  await b.close(); console.log(JSON.stringify(out));
})().catch(e => { console.error(e); process.exit(1); });
"""


def test_landing_hero_text_never_overlaps_1228(server):  # noqa: F811
    pulse = {"ok": True, "name": "TAIEX", "date": "2026-12-24", "price": 38040.02, "prev": 37271.13, "chg": 768.89, "pct": 2.06,
             "price_type": "official_close", "market_open": False, "live_restricted": True, "series": [], "stale": False,
             "as_of": None, "feed": None, "session": "pre_market", "session_zh": "盤前", "source": "twse_MI_5MINS_HIST"}
    s = dict(SUM, index=[{"d": "2026-12-23", "o": 38658.49, "h": 38658.49, "l": 37263.14, "c": 37271.13},
                         {"d": "2026-12-24", "o": 37460.48, "h": 38215.63, "l": 37460.48, "c": 38040.02}])
    r = _node(JS_HERO, server, json.dumps(s, ensure_ascii=False), json.dumps(pulse, ensure_ascii=False), json.dumps(HERO_SIZES))
    assert r.returncode == 0, r.stderr[-3000:]
    out = json.loads(r.stdout.strip().splitlines()[-1])
    assert len(out) == len(HERO_SIZES) and all(v["n"] > 8 for v in out.values()), out
    assert {k: v["bad"] for k, v in out.items() if v["bad"]} == {}
