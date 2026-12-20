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

pytestmark = pytest.mark.skipif(not _have_playwright(), reason="需要 node＋playwright")

DEVICES = ["Desktop 1280", "iPad Mini", "iPad Mini landscape", "iPad Pro 11", "iPhone SE", "iPhone 15 Pro",
           "iPhone 15 Pro Max", "Pixel 7", "Galaxy S9+"]
SUM = {"ok": True, "next_scan": {"at": "2099-12-21T06:00:00+08:00", "name": "清晨複掃"}, "index": [],
       "risk": {"per_trade_pct": 2.0, "daily_new_pct": 6.0, "portfolio_hard_cap_pct": 15.0, "max_positions": 5, "exdiv_block_days": 3},
       "final": None,
       "scan": {"universe": 1216, "examined": 1203, "passed": 1174, "date": "2026-12-18 22:05", "data_date": "2026-12-18",
                "found": None, "sent": None, "batch": {"name": "夜間複掃", "final": False}}}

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
        const nav = [...document.querySelectorAll('.side .nav')].filter(vis).filter(e => e.getBoundingClientRect().height < 44).length;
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
