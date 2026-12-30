"""2026-12-20 站主要求：整體美編質感參考 Apple／Stripe／Linear（克制與一致）。
templates/dashboard/16a-style-polish.html 建立的規則，用瀏覽器逐頁量測守住：
- 字級只用定義好的階梯（11／12／13／14／16／18／20／24／28／32／36／44px，12/28 新外框與總覽另加 15、48，黑段主數字 64／88／112；圖表 SVG 內文字除外）
- 主要卡片圓角一致（桌機 4px（12/28 邊角收直，原 8px）；手機貼齊螢幕兩側、圓角 0）、卡片內距一致（16px）（2026-12-27 改版）
- 深淺色主題的主要文字（頁標、卡片標題與說明、側欄、按鈕、分頁籤、表格、熱力圖、設定頁）對比 ≥ 4.5
- 沒有水平捲動
裝置：桌機 1440、iPad Mini、iPhone 15 Pro、Pixel 7（Chromium 模擬；沙箱沒有 WebKit）。
單人模式（/api/me 回 login_enabled=false）可看到所有頁面；其他 API 在瀏覽器端回 503、外部字型擋掉
（不連外網、不污染程序內快取；量的是外框、標題、空狀態與錯誤狀態）。
需要 node＋playwright；沒有時略過（設 REQUIRE_BROWSER=1 時改判失敗，見 conftest）。"""
import json
from pathlib import Path

import pytest

from tests.test_landing_browser import _have_playwright, _node
from tests.test_ui_audit_1220_browser import server  # noqa: F401  （共用同一個測試伺服器）

pytestmark = pytest.mark.skipif(not _have_playwright(), reason="需要 node＋playwright")

SCALE = [11, 12, 13, 14, 15, 16, 18, 20, 24, 28, 32, 36, 44, 48, 64, 88, 112]   # 64／88／112：黑段主數字專用（12/28）
DEVICES = ["Desktop 1440", "iPad Mini", "iPhone 15 Pro", "Pixel 7"]
THEMES = ["light", "dark"]
# 基本面雷達（radar）另一批改版，不在這裡量
PAGES = ["overview", "signals", "positions", "marketoverview", "market", "rank", "instrument",
         "calendar", "report", "guide", "settings"]

JS = r"""
const { chromium, devices } = require('playwright');
(async () => {
  const [base, devJson, themeJson, pagesJson, scaleJson] = process.argv.slice(2);
  const SCALE = JSON.parse(scaleJson); const out = {}; const b = await chromium.launch();
  for (const dn of JSON.parse(devJson)) for (const th of JSON.parse(themeJson)) {
    const d = dn === 'Desktop 1440' ? { viewport: { width: 1440, height: 900 } } : devices[dn];
    const ctx = await b.newContext({ ...d, deviceScaleFactor: 1 });
    await ctx.addInitScript(t => { try { localStorage.setItem('dashThemeV3', '1'); localStorage.setItem('dashTheme', t); } catch (e) {} }, th);
    const p = await ctx.newPage();
    // 其他 API 一律在瀏覽器端回 503：不讓測試伺服器去抓外部資料、寫進程序內快取（會污染後面跑的後端測試），
    // 量的是頁面外框、標題、空狀態與錯誤狀態；有資料時的樣子由開發時對照截圖檢查
    // （Playwright 後註冊的路由先比對：/api/me 由下一行處理，其餘都落到這裡）
    await p.route('**/api/**', r => r.fulfill({ status: 503, contentType: 'application/json', body: '{"ok":false,"error":"test"}' }));
    await p.route('**/api/me', r => r.fulfill({ contentType: 'application/json', body: JSON.stringify({ login_enabled: false, user: null }) }));
    await p.route(/fonts\.(googleapis|gstatic)\.com/, r => r.abort());
    await p.goto(base + '/', { waitUntil: 'domcontentloaded' });
    await p.waitForFunction(() => typeof go === 'function'); await p.waitForTimeout(800);
    const key = dn + '|' + th; out[key] = {};
    for (const id of JSON.parse(pagesJson)) {
      await p.evaluate(id => go(id), id); await p.waitForTimeout(700);
      out[key][id] = await p.evaluate(([id, SCALE]) => {
        const pg = document.getElementById('page-' + id), de = document.documentElement;
        if (!pg || !pg.classList.contains('on')) return { missing: true };
        const cv = document.createElement('canvas'); cv.width = cv.height = 1; const cx = cv.getContext('2d', { willReadFrequently: true });
        const rgba = c => { cx.clearRect(0, 0, 1, 1); cx.fillStyle = '#000'; cx.fillStyle = c; cx.fillRect(0, 0, 1, 1); return [...cx.getImageData(0, 0, 1, 1).data]; };
        const lum = ([r, g, b]) => { const f = v => { v /= 255; return v <= .03928 ? v / 12.92 : Math.pow((v + .055) / 1.055, 2.4); }; return .2126 * f(r) + .7152 * f(g) + .0722 * f(b); };
        // 12/28：頁首到 480px 是 #content 用背景圖畫的黑段（帶一點光），computed backgroundColor 無法讀取；確認背景圖真的有這個黑，再當成底色
        const ct = document.getElementById('content'), dark = getComputedStyle(ct).backgroundImage.includes('rgb(5, 8, 11)'), band = dark ? ct.getBoundingClientRect().top - ct.scrollTop + 480 : -1e9;
        const bgOf = e => { const st = []; for (let n = e; n; n = n.parentElement) { if (n.contains(ct) && e.getBoundingClientRect().bottom <= band) { st.push([5, 8, 11, 255]); break; } const c = rgba(getComputedStyle(n).backgroundColor); if (c[3] > 0) { st.push(c); if (c[3] === 255) break; } }
          let acc = rgba(getComputedStyle(document.body).backgroundColor); if (acc[3] < 255) acc = [255, 255, 255, 255];
          for (const c of st.reverse()) { const a = c[3] / 255; acc = [0, 1, 2].map(i => c[i] * a + acc[i] * (1 - a)); } return acc; };
        const vis = e => { const r = e.getBoundingClientRect(), s = getComputedStyle(e); return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && +s.opacity > 0.5; };
        const own = e => [...e.childNodes].some(n => n.nodeType === 3 && n.textContent.trim());
        const roots = [pg, document.querySelector('.nvt'), document.querySelector('.nvb'), document.querySelector('.nv-sub'), document.querySelector('.nvf')].filter(Boolean);
        const fs = new Set(), offScale = [];
        for (const r of roots) for (const e of [r, ...r.querySelectorAll('*')]) {
          if (!own(e) || e.closest('svg') || !vis(e)) continue;
          const v = parseFloat(getComputedStyle(e).fontSize); if (!v) continue;   // 平板側欄收合時分組標題以 font-size:0 隱藏
          fs.add(v);
          if (!SCALE.includes(v)) offScale.push(`${v}px ${e.className || e.tagName}「${e.textContent.trim().slice(0, 8)}」`);
        }
        // 主要文字對比（行內指定顏色的圖表圖例除外）
        const SEL = '.phd h1,.phd p,.o-ch h2,.o-mt,.panel-title,.o-empty b,.o-empty p,.o-lk,.btn,.tab,.st-t,.st-d,.st-sc,.tbl td,.tbl th,.x6-t span,.x6-t b,.cx-m b,.cx-m small,.cx-v b,.cx-tp,.ic-bd,.o-av,.o-tag';
        const low = [];
        const chk = e => { if (!own(e) || !vis(e) || e.closest('svg')) return; const cs = getComputedStyle(e), fg = rgba(cs.color); if (fg[3] < 128) return;
          const bg = bgOf(e), a = lum(fg), c = lum(bg), cr = (Math.max(a, c) + .05) / (Math.min(a, c) + .05);
          if (cr < 4.5) low.push(`${(e.className || e.tagName).toString().slice(0, 24)}「${e.textContent.trim().slice(0, 8)}」${cr.toFixed(2)}`); };
        pg.querySelectorAll(SEL).forEach(e => { chk(e); e.querySelectorAll(':scope > span, :scope > b, :scope > small').forEach(chk); });
        document.querySelectorAll('.nvt a, .nvt button, .nvb .tab, .nv-sub a, .nvf span, .nvf b').forEach(chk);
        // 主要卡片：圓角、標題列左右內距一致
        // 手機總覽的「市場」區塊刻意做成無底色的橫滑區（不是卡片），只量有底色的卡片
        // 12/28：滿版黑段（往左右鋪滿、直角）不是卡片，不量圓角與髮絲線
        const flat = e => getComputedStyle(e).borderImageSource !== 'none';
        const solid = e => rgba(getComputedStyle(e).backgroundColor)[3] > 0;
        const cards = [...pg.querySelectorAll('.o-card,.panel,.st-card')].filter(vis).filter(solid).filter(e => !flat(e));
        const rad = [...new Set(cards.map(e => getComputedStyle(e).borderTopLeftRadius))];
        const pads = [...new Set([...pg.querySelectorAll('.o-card>.o-ch')].filter(vis).filter(e => solid(e.parentElement) && !flat(e.parentElement)).map(e => getComputedStyle(e).paddingLeft))];
        return { vw: de.clientWidth, sw: de.scrollWidth, offScale: offScale.slice(0, 12), low: low.slice(0, 12), rad, pads, ncards: cards.length,
                 cardSh: getComputedStyle(cards[0] || pg).boxShadow };
      }, [id, SCALE]);
    }
    await ctx.close();
  }
  await b.close(); console.log(JSON.stringify(out));
})().catch(e => { console.error(e); process.exit(1); });
"""


@pytest.fixture(scope="module")
def m(server):  # noqa: F811
    r = _node(JS, server, json.dumps(DEVICES), json.dumps(THEMES), json.dumps(PAGES), json.dumps(SCALE))
    assert r.returncode == 0, r.stderr[-3000:]
    return json.loads(r.stdout.strip().splitlines()[-1])


def _each(m, name):
    for th in THEMES:
        for pid, d in m[f"{name}|{th}"].items():
            assert not d.get("missing"), (name, th, pid, "頁面沒有切換成功")
            yield th, pid, d


@pytest.mark.parametrize("name", DEVICES)
def test_font_sizes_on_scale(m, name):
    bad = {f"{th}/{pid}": d["offScale"] for th, pid, d in _each(m, name) if d["offScale"]}
    assert bad == {}, (name, "字級不在階梯上", bad)


@pytest.mark.parametrize("name", DEVICES)
def test_cards_radius_and_padding_consistent(m, name):
    want_pad = "16px"
    want_rad = "0px" if name in ("iPhone 15 Pro", "Pixel 7") else "4px"
    bad = {}
    for th, pid, d in _each(m, name):
        issues = []
        if d["rad"] and d["rad"] != [want_rad]:
            issues.append(f"卡片圓角 {d['rad']}（應為 {want_rad}）")
        if d["pads"] and d["pads"] != [want_pad]:
            issues.append(f"卡片標題列內距 {d['pads']}（應為 {want_pad}）")
        if d["ncards"] and "0px 0px 0px 1px" not in d["cardSh"]:
            issues.append(f"卡片缺少髮絲線 {d['cardSh']}")
        if issues:
            bad[f"{th}/{pid}"] = issues
    assert bad == {}, (name, bad)


@pytest.mark.parametrize("name", DEVICES)
def test_text_contrast_aa(m, name):
    bad = {f"{th}/{pid}": d["low"] for th, pid, d in _each(m, name) if d["low"]}
    assert bad == {}, (name, "文字對比低於 4.5", bad)


@pytest.mark.parametrize("name", DEVICES)
def test_no_horizontal_scroll(m, name):
    bad = {f"{th}/{pid}": (d["sw"], d["vw"]) for th, pid, d in _each(m, name) if d["sw"] > d["vw"]}
    assert bad == {}, (name, "水平捲動", bad)


def test_polish_layer_rules_present():
    """樣式段在 </head> 前載入，觸控規則（44px／16px）沒有被這一段覆蓋。"""
    from tests._appsrc import dashboard_part
    css = dashboard_part("16a-style-polish.html")
    parts = sorted((Path(__file__).resolve().parents[1] / "templates" / "dashboard").glob("16*.html"))
    assert [p.name for p in parts if "</head>" in p.read_text(encoding="utf-8")] == [parts[-1].name]      # 只在最後一段樣式的結尾
    assert parts[-1].read_text(encoding="utf-8").rstrip().endswith("</head>")
    assert css.rstrip().endswith("</style>")
    frame = dashboard_part("16b-style-frame.html")        # 12/28：外框層蓋過圓角；觸控高度只加大、不縮小
    assert "--rad-card:4px" in frame and "min-height:44px" in frame and "prefers-reduced-motion:reduce" in frame
    assert "min-height" not in css, "美編層不可設定 min-height（會削弱觸控目標 44px 規則）"
    for token in ("--ty-11:11px", "--ty-44:44px", "--rad-card:8px", "--rad-inset:6px", "--rad-sm:4px", "--card-px:16px"):
        assert token in css
    assert "prefers-reduced-motion:reduce" in css


# 2026-12-27 不超出邊框的量測寫在 _overflow_1227.py；從這裡帶進來跑，CI 的瀏覽器工作清單不用改
from tests._overflow_1227 import (  # noqa: E402,F401
    of_m, test_heatmap_drops_text_but_keeps_full_label, test_missing_movers_collapse_to_one_line_with_reason,
    test_nothing_leaves_its_box, test_selected_rank_tab_scrolls_into_view, test_week_calendar_is_a_list_on_phones)
