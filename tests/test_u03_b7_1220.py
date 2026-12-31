"""2026-12-20 外部審查 U03：回測頁「正式畫面」的 b7 回測設定卡（34-radar-market.js 產生）要有原生語意。

#380 只改了 20-body.html 的舊版 bt-form，但那塊被 15-style-v4.html 的
`#page-backtest>.pad>*:not(.x6){display:none!important}` 隱藏，使用者實際操作的是 b7 卡片。
本檔驗證 b7 卡片：快捷代號是 <button type="button">、輸入欄有看得到且關聯的 <label>、焦點框看得到、
進度與錯誤寫進固定的 aria-live 狀態區、Enter 可送出、執行中再按不重複發工作、重繪時焦點與輸入不丟失、
觸控裝置按鈕至少 44px 與輸入欄 16px、窄螢幕與 200% 縮放不出現水平捲動。
原始碼斷言不需要瀏覽器；行為測試需要 node＋playwright，所有 API 都在瀏覽器端攔截回假資料，不連外網。"""
import json
import os
import re
import socket
import threading

import pytest

from tests._appsrc import dashboard_part
from tests.test_landing_browser import _have_playwright, _node

JS34 = dashboard_part("34-radar-market.js")
BODY = dashboard_part("20-body.html")
CSS15 = dashboard_part("15-style-v4.html")


def _b7_draw():
    i = JS34.index("function b7Draw(){")
    return JS34[i:JS34.index("\n}\n", i)]


def _set_card():
    d = _b7_draw()
    i = d.index("const set=`")
    return d[i:d.index("</section>`;", i)]


# ---------------- 原始碼斷言（不需瀏覽器） ----------------

def test_b7_quick_codes_are_native_buttons():
    s = _set_card()
    assert 'class="b7-qk" role="group"' in s
    assert re.search(r'<button type="button" class="b7-q"[^>]*onclick="b7Run\(', s), "快捷代號要是原生 button type=button"
    assert not re.search(r"<a(?![^>]*href)[^>]*onclick", _b7_draw()), "不可用沒有 href 的 a 加 onclick"
    assert not re.search(r"<(div|span)[^>]*onclick", s)
    for bid in ("b7-run", "b7-full", "b7-port"):
        assert re.search(rf'<button type="button" id="{bid}"', s), bid
    # 排行榜代號：格子裡放原生按鈕（點擊冒泡到列，仍只呼叫一次 b7Run）
    assert '<button type="button" class="b7-tk"' in _b7_draw()


def test_b7_input_has_visible_label_and_sane_keyboard():
    s = _set_card()
    assert '<label for="b7-t">股票代號</label>' in s
    m = re.search(r"<input id=\"b7-t\"[^>]*>", s)
    assert m, s[:400]
    inp = m.group(0)
    assert "placeholder" not in inp                      # 不靠 placeholder 當標籤
    assert 'inputmode="text"' in inp                    # 代號可能含英文字母（例如 00631L），不用純數字鍵盤
    assert 'autocapitalize="characters"' in inp and 'enterkeyhint="go"' in inp and 'autocomplete="off"' in inp
    assert '<form class="b7-fld" onsubmit="event.preventDefault();b7Run()">' in s   # Enter／手機鍵盤「前往」原生送出（輸入法組字中不誤送）
    assert "onkeydown=\"if(event.key==='Enter')b7Run()\"" not in s


def test_b7_live_region_is_static_and_used():
    m = re.search(r'<div class="x6" id="b7">(.*?)<div class="r-g" id="b7-body">', BODY)
    assert m and 'id="b7-live"' in m.group(1) and 'role="status"' in m.group(1) and 'aria-live="polite"' in m.group(1)
    run = JS34[JS34.index("async function b7Run("):JS34.index("function b7Watch(")]
    assert "b7Say(`正在回測" in run and "b7Say(d.error?`無法回測" in run


def test_b7_run_guards_against_duplicate_jobs():
    run = JS34[JS34.index("async function b7Run("):JS34.index("function b7Watch(")]
    assert run.index("if(_x7.btLoading)") < run.index("fetch(")
    st = JS34[JS34.index("async function b7Start("):JS34.index("function b7Full(")]
    assert "if(_x7[sk])return;" in st and st.index("if(_x7[sk])return;") < st.index("fetch(")
    # 執行中按鈕用 aria-disabled（disabled 會把鍵盤焦點踢掉）
    assert "' aria-disabled=\"true\"'" in _set_card() and "' disabled'" not in _set_card()


def test_b7_focus_and_touch_styles():
    assert re.search(r"\.b7-q:focus-visible[^{]*\{outline:2px solid", CSS15)
    m = re.search(r"@media\(pointer:coarse\)\{\.b7-q\{min-height:44px\}(.*?)\}\}", CSS15, re.S)
    assert m, "觸控裝置要放大回測卡的按鈕"
    blk = m.group(1)
    assert "height:44px!important" in blk and "font-size:16px" in blk and ".b7-tk{min-height:44px" in blk


# ---------------- 瀏覽器行為測試 ----------------

JS = r"""
const pw = require('playwright');
(async () => {
  const [base] = process.argv.slice(2);
  const out = {};
  const trades = Array.from({ length: 6 }, (_, i) => ({ bar_in: i * 10, bar_out: i * 10 + 5, direction: 'buy', shares: 1000, entry: 100, close: 101, sl: 95,
    pnl_twd: i % 2 ? 900 : -600, pnl_pct: i % 2 ? 0.9 : -0.6, hold_days: 5, result: i % 2 ? 'target1' : 'stop', score: 70 }));
  const BT = t => t === '9999' ? { error: '測試用：資料不足' } : { n_trades: 6, n_wins: 3, n_losses: 3, win_rate: 50, return_pct: 1.5, annual_return: 1.5, max_drawdown: -2,
    sharpe: 0.5, avg_hold_days: 5, completed_at: '2026-12-20T06:00:00Z', equity_curve: [100, 101, 100, 102], trades, by_direction: {} };
  const LB = ['2330.TW', '2317.TW'].map(t => ({ ticker: t, n_trades: 5, n_wins: 3, n_losses: 2, win_rate: 60, return_pct: 2, sharpe: 0.5, max_drawdown: -3, grade: 'B' }));
  const FULL = { progress: { status: 'done' }, result: { total: 2, n_trades_total: 10, completed_at: '2026-12-19T10:00:00Z', leaderboard: LB, details: [], overall_win_rate: 60, avg_return_pct: 2, avg_sharpe: 0.5, by_direction_aggregate: {} } };
  const open = async (browser, desc) => {
    const ctx = await browser.newContext(desc); const p = await ctx.newPage();
    const st = { n: 0, codes: [], active: 0, maxActive: 0, post: 0 };
    await p.route('**/api/**', async r => {
      const u = new URL(r.request().url()).pathname;
      const J = o => r.fulfill({ contentType: 'application/json', body: JSON.stringify(o) }).catch(() => {});
      if (u === '/api/me') return J({ login_enabled: false, user: null });
      if (u === '/api/backtest/config') return J({ default_min_score: 60, initial_balance: 1000000 });
      if (u === '/api/backtest/full/result') return J(FULL);
      if (u === '/api/backtest/portfolio/result') return J({ progress: { status: 'never_run' } });
      if (u === '/api/backtest/full/run' || u === '/api/backtest/portfolio/run') { st.post++; await new Promise(res => setTimeout(res, 500)); return J({ status: 'started' }); }
      const m = u.match(/^\/api\/backtest\/([0-9A-Z]+)$/);
      if (m) { st.n++; st.codes.push(m[1]); st.active++; st.maxActive = Math.max(st.maxActive, st.active);
        await new Promise(res => setTimeout(res, 600)); st.active--; return J(BT(m[1])); }
      return J({});
    });
    await p.goto(base + '/', { waitUntil: 'domcontentloaded' });
    await p.waitForFunction(() => typeof go === 'function');
    await p.evaluate(() => { document.documentElement.classList.add('is-owner'); window._ownerOnly = []; go('backtest'); });
    await p.waitForFunction(() => document.getElementById('b7-t') && window._x7 && !_x7.btLoading && _x7.bt && _x7.bt.n_trades != null, null, { timeout: 20000 });
    await p.waitForTimeout(300);
    return [p, st, ctx];
  };
  const live = p => p.evaluate(() => (document.getElementById('b7-live') || {}).textContent || '');
  const idle = p => p.waitForFunction(() => !_x7.btLoading, null, { timeout: 10000 });
  const has = async (p, sel) => (await p.locator(sel).count()) > 0;   // 舊版沒有這些元素時記成失敗結果，不讓整個腳本逾時
  // 連點：用滑鼠座標實際連點三下（locator.click 遇到重繪會自動重試，可能等工作結束才補點，測不出連點）
  const tripleClick = async (p, loc) => { await loc.scrollIntoViewIfNeeded(); const b = await loc.boundingBox();
    for (let i = 0; i < 3; i++) { await p.mouse.click(b.x + b.width / 2, b.y + b.height / 2); await p.waitForTimeout(60); } };
  const chrome = await pw.chromium.launch();
  // ---------- 鍵盤與連點（桌機 1280） ----------
  {
    const [p, st] = await open(chrome, { viewport: { width: 1280, height: 900 } });
    const o = {};
    o.label = await p.evaluate(() => { const i = document.getElementById('b7-t'), l = i.labels && i.labels[0];
      return l ? { txt: l.textContent.trim(), vis: l.getBoundingClientRect().width > 1 && getComputedStyle(l).visibility !== 'hidden' } : null; });
    o.quick = await p.evaluate(() => [...document.querySelectorAll('#b7-body .b7-qk > *')].map(e => e.tagName + ':' + e.getAttribute('type')));
    o.live = await p.evaluate(() => { const e = document.getElementById('b7-live'); return e ? [e.getAttribute('role'), e.getAttribute('aria-live'), !document.getElementById('b7-body').contains(e)] : null; });
    // Tab：輸入欄 → 第一個快捷代號，焦點框看得到
    await p.focus('#b7-t'); await p.keyboard.press('Tab');
    o.tab = await p.evaluate(() => { const e = document.activeElement, cs = getComputedStyle(e); return { id: e.id, ow: cs.outlineStyle, w: parseFloat(cs.outlineWidth) }; });
    // 空白鍵按快捷代號 → 一個回測；完成後狀態區讀出結果，焦點留在同一顆按鈕
    let n0 = st.n; await p.keyboard.press('Space'); await p.waitForTimeout(150);
    o.liveStart = await live(p); await idle(p); await p.waitForTimeout(200);
    o.space = { n: st.n - n0, codes: st.codes.slice(n0) }; o.liveDone = await live(p);
    o.focusAfter = await p.evaluate(() => document.activeElement.id);
    // 輸入欄按 Enter → 一個回測；錯誤也讀出
    n0 = st.n; await p.fill('#b7-t', '9999'); await p.focus('#b7-t'); await p.keyboard.press('Enter'); await idle(p); await p.waitForTimeout(200);
    o.enter = { n: st.n - n0, codes: st.codes.slice(n0) }; o.liveErr = await live(p);
    o.errCard = await p.evaluate(() => document.getElementById('b7-body').textContent.includes('測試用：資料不足'));
    // Enter 連按三次、執行鍵連點三次、快捷代號連點 → 各只發一個
    n0 = st.n; st.maxActive = 0; await p.fill('#b7-t', '2454'); await p.focus('#b7-t');
    await p.keyboard.press('Enter'); await p.keyboard.press('Enter'); await p.keyboard.press('Enter'); await idle(p);
    o.enter3 = { n: st.n - n0, max: st.maxActive };
    n0 = st.n; st.maxActive = 0; await p.fill('#b7-t', '2881');
    await tripleClick(p, p.locator('#b7-body button.btn.lg')); await idle(p);   // 不用文字定位：執行中文字會變成「回測中…」
    o.click3 = { n: st.n - n0, max: st.maxActive, codes: st.codes.slice(n0) };
    n0 = st.n; st.maxActive = 0;
    if (await has(p, '#b7-q-2317')) { await tripleClick(p, p.locator('#b7-q-2317')); await idle(p); o.quick3 = { n: st.n - n0, max: st.maxActive, codes: st.codes.slice(n0) }; }
    else o.quick3 = null;
    // 排行榜代號按鈕：Enter → 一個回測（按鈕點擊冒泡到列，不重複）
    n0 = st.n;
    if (await has(p, '#b7-lb-2317')) { await p.focus('#b7-lb-2317'); await p.keyboard.press('Enter'); await idle(p); o.lb = { n: st.n - n0, codes: st.codes.slice(n0) }; }
    else o.lb = null;
    // 台灣 50 成分股回測連點 → 只送一個啟動請求
    const p0 = st.post; await tripleClick(p, p.locator('#b7-body button', { hasText: '執行台灣 50 成分股回測' }));
    await p.waitForTimeout(900); o.full = st.post - p0;
    // 輪詢重繪時：打到一半的代號與焦點不丟失
    await p.fill('#b7-t', '00631'); await p.focus('#b7-t'); await p.evaluate(() => b7Draw());
    o.redraw = await p.evaluate(() => ({ id: document.activeElement.id, v: document.getElementById('b7-t').value }));
    // 窄螢幕 390 與 200% 縮放（1280 → 640 CSS px）：沒有水平捲動，設定卡控制項都在畫面內
    o.fit = {};
    for (const w of [390, 640]) { await p.setViewportSize({ width: w, height: 800 }); await p.waitForTimeout(200);
      o.fit[w] = await p.evaluate(() => { const de = document.documentElement, card = document.getElementById('b7-t').closest('section');
        return { sw: de.scrollWidth, cw: de.clientWidth, right: Math.max(...[...card.querySelectorAll('button,input,label')].map(e => e.getBoundingClientRect().right)) }; }); }
    out.kb = o;
  }
  // ---------- 觸控裝置：44px 觸控目標、16px 輸入欄、無水平捲動 ----------
  let wk = null; try { wk = await pw.webkit.launch(); } catch (e) { wk = null; }
  out.webkit = !!wk;
  for (const [name, browser] of [['iPhone SE', wk || chrome], ['iPad Mini', wk || chrome], ['Pixel 7', chrome], ['Galaxy S9+', chrome]]) {
    const desc = Object.assign({}, pw.devices[name]); delete desc.defaultBrowserType;
    const [p, st, ctx] = await open(browser, desc);
    out[name] = await p.evaluate(() => {
      const de = document.documentElement, inp = document.getElementById('b7-t'), card = inp.closest('section');
      const ctl = [...document.querySelectorAll('#b7-body button, #b7-body input')].filter(e => e.getClientRects().length);
      return { sw: de.scrollWidth, cw: de.clientWidth, font: parseFloat(getComputedStyle(inp).fontSize),
        small: ctl.filter(e => { const b = e.getBoundingClientRect(); return b.width < 44 || b.height < 44; }).map(e => (e.id || e.tagName) + ' ' + Math.round(e.getBoundingClientRect().width) + 'x' + Math.round(e.getBoundingClientRect().height)),
        trunc: [...card.querySelectorAll('button,label')].filter(e => e.scrollWidth > e.clientWidth + 1).map(e => e.textContent.trim()) };
    });
    // 觸控點快捷代號 → 一個回測
    const n0 = st.n;
    // 觸控裝置沒有滑鼠；無頭瀏覽器的游標若停在左側圖示列，側欄會展開蓋住按鈕，先移到內容區並等側欄收合
    { const v = p.viewportSize(); await p.mouse.move(v.width - 20, 300); }
    await p.waitForTimeout(450);
    if (await has(p, '#b7-q-2317')) { await p.locator('#b7-q-2317').tap(); await idle(p); out[name].tap = st.n - n0; } else out[name].tap = null;
    await ctx.close();
  }
  console.log(JSON.stringify(out));
  await chrome.close(); if (wk) await wk.close();
})().catch(e => { console.error(e); process.exit(1); });
"""


@pytest.fixture(scope="module")
def server():
    from werkzeug.serving import make_server
    os.environ.setdefault("DISABLE_SCHEDULER", "1")
    import app as A
    s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
    srv = make_server("127.0.0.1", port, A.app, threaded=True)
    t = threading.Thread(target=srv.serve_forever, daemon=True); t.start()
    yield f"http://127.0.0.1:{port}"
    srv.shutdown()


@pytest.fixture(scope="module")
def ui(server):
    if not _have_playwright():
        if os.environ.get("REQUIRE_BROWSER") == "1":
            pytest.fail("REQUIRE_BROWSER=1 但找不到 node＋playwright")
        pytest.skip("需要 node＋playwright")
    r = _node(JS, server)
    assert r.returncode == 0, r.stderr[-3000:]
    return json.loads(r.stdout.strip().splitlines()[-1])


def test_b7_keyboard_live_region_and_single_job(ui):
    o = ui["kb"]
    assert o["label"] == {"txt": "股票代號", "vis": True}, o["label"]
    assert o["quick"] == ["BUTTON:button"] * 4, o["quick"]
    assert o["live"] == ["status", "polite", True], o["live"]
    assert o["tab"]["id"] == "b7-q-2330" and o["tab"]["ow"] != "none" and o["tab"]["w"] >= 2, o["tab"]
    assert o["space"] == {"n": 1, "codes": ["2330"]}, o["space"]
    assert "正在回測" in o["liveStart"] and "回測完成" in o["liveDone"], (o["liveStart"], o["liveDone"])
    assert o["focusAfter"] == "b7-q-2330", o["focusAfter"]                    # 重繪後焦點留在原按鈕
    assert o["enter"] == {"n": 1, "codes": ["9999"]} and "無法回測" in o["liveErr"] and "資料不足" in o["liveErr"] and o["errCard"]
    assert o["enter3"] == {"n": 1, "max": 1}, o["enter3"]
    assert o["click3"]["n"] == 1 and o["click3"]["max"] == 1 and o["click3"]["codes"] == ["2881"], o["click3"]
    assert o["quick3"] == {"n": 1, "max": 1, "codes": ["2317"]}, o["quick3"]
    assert o["lb"] == {"n": 1, "codes": ["2317"]}, o["lb"]
    assert o["full"] == 1, o["full"]
    assert o["redraw"] == {"id": "b7-t", "v": "00631"}, o["redraw"]
    for w in ("390", "640"):
        f = o["fit"][w]
        assert f["sw"] <= f["cw"] and f["right"] <= int(w), (w, f)


@pytest.mark.parametrize("dev", ["iPhone SE", "iPad Mini", "Pixel 7", "Galaxy S9+"])
def test_b7_touch_devices(ui, dev):
    d = ui[dev]
    assert d["sw"] <= d["cw"], d                       # 無水平捲動
    assert d["font"] >= 16, d                          # iOS 小於 16px 聚焦時會自動放大
    assert d["small"] == [], d["small"]                # 按鈕、輸入欄至少 44×44
    assert d["trunc"] == [], d["trunc"]
    assert d["tap"] == 1, d
