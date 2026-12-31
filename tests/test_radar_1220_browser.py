"""2026-12-20 基本面雷達改版：瀏覽器行為（node＋playwright；CI 沒有時自動略過）。
名單排序（缺值排最後）、自訂條件與移除、點選後摘要各區塊、地圖是 canvas、手機改卡片＋底部面板（點了才抓個股財報）、
無水平捲動、觸控目標 ≥ 44px、輸入框 16px、繪製時間。資料是測試用的假資料，只在瀏覽器裡攔截回應，不碰外部來源。"""
import json
import os
import socket
import threading

import pytest

from tests.test_landing_browser import _have_playwright, _node

pytestmark = pytest.mark.skipif(not _have_playwright(), reason="需要 node＋playwright")

SECTORS = ["半導體業", "電子零組件業", "航運業", "鋼鐵工業", "生技醫療業", "電腦及週邊設備業"]


def _rows(n=240):
    rows = []
    for i in range(n):
        pe = None if i % 9 == 0 else round(6 + (i * 37 % 400) / 10, 1)
        y = None if i % 7 == 0 else round((i * 13 % 90) / 10, 2)
        rows.append({"code": str(1100 + i), "name": f"測試{i:03d}", "sector": SECTORS[i % len(SECTORS)], "period": "11511",
                     "mk": "TSE" if i % 2 else "OTC", "revenue_yi": round(1 + (i * 7 % 300) / 3, 1),
                     "yoy": None if i % 11 == 0 else round(-40 + (i * 29 % 200), 2), "mom": round(-10 + i % 25, 2),
                     "cum_yoy": None if i % 5 == 0 else round(-20 + (i * 17 % 120), 2), "pe": pe,
                     "pb": None if i % 8 == 0 else round(0.6 + (i % 40) / 10, 2), "yield": 18.5 if i == 3 else y,
                     "yield_anomaly": i == 3, "score": 100 - (i % 100), "has_signal": i % 17 == 0})
    return {"kind": "all", "count": n, "rows": rows, "yield_anomaly_pct": 15.0, "generated_at": "2026-12-20 15:30",
            "valuation_dates": {"TSE": "2026-12-18", "OTC": "2026-12-18"}, "valuation_missing_markets": [],
            "valuation_missing_fields": {"pe": [], "yield_pct": [], "pb": []}, "valuation_missing": False, "valuation_stale_markets": []}


def _fm():
    months = [{"ym": f"{2025 + (m + 10) // 12}-{(m + 10) % 12 + 1:02d}", "revenue": 1e9 + m * 5e7, "yoy": 5.0 + m, "mom": 1.0}
              for m in range(13)]
    qd = ["2024-12-31", "2025-03-31", "2025-06-30", "2025-09-30", "2025-12-31", "2026-03-31", "2026-06-30", "2026-09-30"]
    quarters = [{"date": d, "gm": 30 + k, "om": 10 + k / 2, "nm": 8 + k / 3, "eps": 1 + k / 10, "eps_yoy": 12.5} for k, d in enumerate(qd)]

    def met(key, v):
        return {"key": key, "rows": [{"date": "2026-09-30", "period": "2026/Q3", "value": v, "yoy": 5.0}]}
    metrics = [met("gross", 37), met("op", 13.5), met("roe", 3.2), met("roa", 2.0), met("revenue", 100), met("eps", 1.7),
               met("debt_ratio", 40), met("current_ratio", 180), met("equity_ratio", 60), met("ocf", 10), met("fcf", 5),
               met("ocf_ni", 90)]
    return {"revenue": {"ok": True, "months": months, "yoy_3m_avg": 15.0, "ytd_yoy": 12.0},
            "income": {"ok": True, "quarters": quarters, "latest": quarters[-1], "eps_ttm": 6.4},
            "valuation": {"ok": True, "date": "2026-12-18", "n_days": 240,
                          "per": {"cur": 12.0, "min": 9.0, "max": 20.0, "median": 14.0, "n": 240, "pctile": 22},
                          "pbr": {"cur": 1.5, "min": 1.1, "max": 2.4, "median": 1.6, "n": 240, "pctile": 40}},
            "balance": {"ok": True, "latest": {"debt_ratio": 40.0}}, "cashflow": {"ok": True, "quarters": []},
            "indicators": {"ok": True, "industry": "半導體業", "metrics": metrics}}


@pytest.fixture(scope="module")
def server():
    import app as A
    from werkzeug.serving import make_server
    os.environ.setdefault("DISABLE_SCHEDULER", "1")
    s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
    srv = make_server("127.0.0.1", port, A.app, threaded=True)
    t = threading.Thread(target=srv.serve_forever, daemon=True); t.start()
    yield f"http://127.0.0.1:{port}"
    srv.shutdown()


JS = r"""
const { chromium, devices } = require('playwright');
const fs = require('fs');
(async () => {
  const [base, fx] = process.argv.slice(2);
  const F = JSON.parse(fs.readFileSync(fx, 'utf8'));
  const b = await chromium.launch(); const out = {};
  async function open(devName, theme) {
    const opt = devName === 'desktop' ? { viewport: { width: 1440, height: 900 } } : Object.assign({}, devices[devName]);
    delete opt.defaultBrowserType;
    const ctx = await b.newContext(opt);
    await ctx.addInitScript(t => { try { localStorage.setItem('dashTheme', t); localStorage.setItem('dashThemeV3', '1'); } catch (e) {} }, theme || 'light');
    const p = await ctx.newPage(); const errs = []; p.on('pageerror', e => errs.push(String(e)));
    const fmReq = [];
    await p.route('**/api/**', r => { const u = r.request().url();
      if (u.includes('fundamentals_radar?kind=all')) return r.fulfill({ contentType: 'application/json', body: JSON.stringify(F.radar) });
      if (u.includes('/api/finmind/stock/')) { fmReq.push(u); return r.fulfill({ contentType: 'application/json', body: JSON.stringify(F.fm) }); }
      return r.fulfill({ contentType: 'application/json', body: JSON.stringify(/\/api\/me$/.test(u) ? { login_enabled: false, user: null } : {}) }); });
    await p.goto(base + '/', { waitUntil: 'domcontentloaded' });
    await p.waitForFunction(() => typeof go === 'function' && typeof f7Load === 'function');
    await p.evaluate(() => go('radar'));
    await p.waitForFunction(() => document.querySelectorAll('#f7-listc tr[data-c]').length > 0);
    return { ctx, p, errs, fmReq };
  }
  // ---------- 桌機 ----------
  { const { ctx, p, errs, fmReq } = await open('desktop');
    await p.waitForFunction(() => document.querySelector('#f7-side .rd-chart svg'));
    const o = await p.evaluate(async () => {
      const o = {}, rows = () => [...document.querySelectorAll('#f7-listc tr[data-c]')];
      o.nRows = rows().length; o.canvas = !!document.getElementById('f7-cv'); o.circles = document.querySelectorAll('#f7-mapc circle').length;
      o.nodes = document.querySelectorAll('#page-radar *').length;
      o.sideTxt = document.getElementById('f7-side').textContent;
      o.axes = document.querySelectorAll('#f7-side details.rd-ax').length;
      // 排序：點「本益比」→ 由低到高、沒有本益比的排最後
      document.querySelector('#f7-listc [data-k="pe"]').click();
      const L = _f7.L, pes = L.map(r => r.pe > 0 ? r.pe : null), firstNull = pes.indexOf(null);
      o.peAsc = pes.slice(0, firstNull < 0 ? pes.length : firstNull).every((v, i, a) => !i || a[i - 1] <= v);
      o.peNullLast = firstNull < 0 || pes.slice(firstNull).every(v => v == null);
      o.peSort = document.querySelector('#f7-listc th[aria-sort="ascending"] [data-k="pe"]') !== null;
      document.querySelector('#f7-listc [data-k="pe"]').click();
      o.peDesc = document.querySelector('#f7-listc th[aria-sort="descending"] [data-k="pe"]') !== null && _f7.L[0].pe >= _f7.L[1].pe;
      // 殖利率排序：待核對的異常值不參與（排最後）
      document.querySelector('#f7-listc [data-k="yld"]').click(); if (_f7.sd > 0) document.querySelector('#f7-listc [data-k="yld"]').click();
      o.anomNotTop = _f7.L[0].code !== '1103';
      // 自訂條件：搜尋、產業、本益比上限；條件可從「目前條件」移除
      const q = document.getElementById('f7-q'); q.value = '測試01'; q.dispatchEvent(new Event('input', { bubbles: true }));
      await new Promise(r => setTimeout(r, 300));
      o.qCount = _f7.L.length; o.qAll = _f7.L.every(r => r.name.includes('測試01'));
      o.chip = !!document.querySelector('#f7-rules [data-act="unf"][data-f="q"]');
      document.querySelector('#f7-rules [data-act="unf"][data-f="q"]').click();
      o.qCleared = q.value === '' && _f7.L.length === _x7.f.length;
      const pe = document.querySelector('#f7-tools [data-cf="pe"]'); pe.value = '10'; pe.dispatchEvent(new Event('input', { bubbles: true }));
      await new Promise(r => setTimeout(r, 300));
      o.peMax = _f7.L.length > 0 && _f7.L.every(r => r.pe > 0 && r.pe <= 10);
      o.cnt = document.querySelector('#f7-rules .rd-cnt').textContent;
      document.querySelector('#f7-tools [data-act="clear"]').click();
      // 預設條件切換與點選個股的繪製時間
      const ts = [];
      for (const k of ['growth', 'accel', 'yield', 'value', 'garp', 'all']) { const a = performance.now(); f7Set(k); document.body.offsetHeight; ts.push(performance.now() - a); }
      o.switchMax = Math.max(...ts);
      const tr = rows()[3]; const a = performance.now(); tr.click(); document.body.offsetHeight; o.pickMs = performance.now() - a;
      o.selMarked = tr.classList.contains('sel') && tr.getAttribute('aria-current') === 'true';
      o.hscroll = document.getElementById('content').scrollWidth > document.getElementById('content').clientWidth + 1;
      // 欄位：關掉「累計年增」→ 表頭少一欄，記住選擇
      const n0 = document.querySelectorAll('#f7-listc thead th').length;
      const cb = document.querySelector('#f7-listc [data-col="cum"]'); cb.checked = false; cb.dispatchEvent(new Event('change', { bubbles: true }));
      o.colDrop = n0 - document.querySelectorAll('#f7-listc thead th').length; o.colSaved = (localStorage.getItem('f7Cols') || '').includes('cum') === false;
      return o; });
    await p.waitForTimeout(200);
    o.fmReq = fmReq.length; o.errs = errs; out.desktop = o; await ctx.close(); }
  // ---------- 手機（iPhone、Pixel；深色） ----------
  for (const [dev, theme] of [['iPhone 15 Pro', 'light'], ['Pixel 7', 'dark']]) {
    const { ctx, p, errs, fmReq } = await open(dev, theme);
    await p.waitForTimeout(300);
    const o = await p.evaluate(() => { const o = {}, pg = document.getElementById('page-radar'), c = document.getElementById('content');
      o.hscroll = c.scrollWidth > c.clientWidth + 1 || document.documentElement.scrollWidth > document.documentElement.clientWidth + 1;
      o.theadHidden = getComputedStyle(document.querySelector('#f7-listc thead')).display === 'none';
      o.rowGrid = getComputedStyle(document.querySelector('#f7-listc tbody tr')).display === 'grid';
      o.nRows = document.querySelectorAll('#f7-listc tr[data-c]').length;
      o.mapHidden = document.getElementById('f7-plot').hidden;
      const small = []; pg.querySelectorAll('#f7-pr button,#f7-tools button,#f7-tools summary,#f7-tools input,#f7-tools select,#f7-listc select,#f7-listc summary,.rd-more,.rd-tg').forEach(e => { const r = e.getBoundingClientRect(); if (r.width && r.height < 44) small.push(e.className + ' ' + Math.round(r.height)); });
      o.small = small;
      o.smallFont = [...pg.querySelectorAll('#f7-tools input,#f7-tools select,#f7-listc select')].filter(e => e.getBoundingClientRect().width && parseFloat(getComputedStyle(e).fontSize) < 16).length;
      o.sheetClosed = !document.getElementById('f7-side').classList.contains('open');
      return o; });
    o.fmBefore = fmReq.length;
    await p.locator('#f7-listc tr[data-c]').nth(1).click();
    await p.waitForFunction(() => document.querySelector('#f7-side.open .rd-chart svg'));
    await p.waitForTimeout(400);
    Object.assign(o, await p.evaluate(() => { const s = document.getElementById('f7-side'), r = s.getBoundingClientRect();
      return { sheetOpen: s.classList.contains('open'), role: s.getAttribute('role'), inView: r.top >= 0 && r.bottom <= window.innerHeight + 1 && r.left >= -1 && r.right <= window.innerWidth + 1,
        sheetH: s.scrollWidth > s.clientWidth + 1, closeH: document.querySelector('#f7-side .rd-x').getBoundingClientRect().height,
        onTop: document.elementFromPoint(window.innerWidth / 2, r.top + 40).closest('#f7-side') !== null }; }));
    o.fmAfter = fmReq.length;
    await p.keyboard.press('Escape'); await p.waitForTimeout(350);
    o.escClosed = await p.evaluate(() => !document.getElementById('f7-side').classList.contains('open'));
    o.errs = errs; out[dev] = o; await ctx.close(); }
  // ---------- 平板 ----------
  { const { ctx, p, errs } = await open('iPad Mini');
    const o = await p.evaluate(() => { const c = document.getElementById('content'); return { hscroll: c.scrollWidth > c.clientWidth + 1, theadShown: getComputedStyle(document.querySelector('#f7-listc thead')).display !== 'none' }; });
    await p.locator('#f7-listc tr[data-c]').first().click();
    await p.waitForFunction(() => document.querySelector('#f7-side.open .rd-chart svg')); await p.waitForTimeout(400);
    o.onTop = await p.evaluate(() => { const s = document.getElementById('f7-side').getBoundingClientRect(); const e = document.elementFromPoint(s.left + 30, s.top + 80); return !!(e && e.closest('#f7-side')); });
    o.errs = errs; out.ipad = o; await ctx.close(); }
  console.log(JSON.stringify(out));
  await b.close();
})().catch(e => { console.error(e); process.exit(1); });
"""


@pytest.fixture(scope="module")
def result(server, tmp_path_factory):
    fx = tmp_path_factory.mktemp("radar") / "fx.json"
    fx.write_text(json.dumps({"radar": _rows(), "fm": _fm()}, ensure_ascii=False), encoding="utf-8")
    r = _node(JS, server, str(fx))
    assert r.returncode == 0, r.stderr[-3000:]
    return json.loads(r.stdout.strip().splitlines()[-1])


def test_desktop_list_sort_filter_and_detail(result):
    o = result["desktop"]
    assert not o["errs"], o["errs"]
    assert o["nRows"] == 50 and o["canvas"] and o["circles"] == 0         # 地圖是 canvas，不再每檔一個 SVG 圓點
    assert o["nodes"] < 2500, o["nodes"]
    assert o["peSort"] and o["peAsc"] and o["peNullLast"] and o["peDesc"]
    assert o["anomNotTop"]
    assert o["qCount"] > 0 and o["qAll"] and o["chip"] and o["qCleared"]
    assert o["peMax"] and "符合" in o["cnt"]
    assert o["selMarked"] and not o["hscroll"]
    assert o["colDrop"] == 1 and o["colSaved"]
    for frag in ("與同業比較", "產業中位", "全名單中位", "月營收趨勢", "近 8 季獲利", "估值在近一年的位置", "第 22 百分位", "六面向評估"):
        assert frag in o["sideTxt"], frag
    assert o["axes"] == 6
    assert o["fmReq"] >= 1


def test_desktop_draw_time(result):
    o = result["desktop"]
    assert o["switchMax"] < 150, o["switchMax"]       # 本機約 25ms；CI 機器較慢，留寬
    assert o["pickMs"] < 100, o["pickMs"]


@pytest.mark.parametrize("dev", ["iPhone 15 Pro", "Pixel 7"])
def test_phone_cards_sheet_and_touch(result, dev):
    o = result[dev]
    assert not o["errs"], o["errs"]
    assert not o["hscroll"]
    assert o["theadHidden"] and o["rowGrid"] and o["nRows"] == 25 and not o["mapHidden"]      # 12/28：每頁都是先圖後表，手機的地圖也直接看得到
    assert o["small"] == [], o["small"]
    assert o["smallFont"] == 0
    assert o["sheetClosed"] and o["fmBefore"] == 0                      # 沒點之前不抓個股財報
    assert o["sheetOpen"] and o["role"] == "dialog" and o["inView"] and not o["sheetH"] and o["onTop"]
    assert o["closeH"] >= 44 and o["fmAfter"] == 1
    assert o["escClosed"]


def test_tablet_table_and_sheet_above_sidebar(result):
    o = result["ipad"]
    assert not o["errs"], o["errs"]
    assert not o["hscroll"] and o["theadShown"] and o["onTop"]


# 2026-12-28 ETF 專區官方欄位的瀏覽器測試寫在 etf_columns_1228.py；從這裡帶進來跑，CI 的瀏覽器工作清單不用改
pytest.register_assert_rewrite("tests.etf_columns_1228")
from tests.etf_columns_1228 import *  # noqa: E402,F401,F403


from tests.radar_official_1228 import *  # noqa: E402,F401,F403  （12/28 官方財報欄位與會員側欄）
from tests.inst_otc_page_1229 import *  # noqa: E402,F401,F403  12/29 排行：上櫃法人
from tests.news_market_page_1229 import *  # noqa: E402,F401,F403  12/29 公告頁全市場公告
from tests.news_filed_page_1229 import *  # noqa: F401,F403,E402  12/29 公告頁「新公布營收財報」
from tests.trade_limits_page_1228 import *  # noqa: E402,F401,F403  12/28 公告頁交易限制
from tests.text_contrast_1229 import *  # noqa: E402,F401,F403  12/29 反白標籤與所有填色規則的字色對比
from tests.all_pages_gate_0101 import *  # noqa: E402,F401,F403  1/1 每一頁深淺兩色的可讀性、寬度、控制項名稱
from tests.stage_tokens_1230 import *  # noqa: E402,F401,F403  12/30 黑段深淺色同一組顏色、選單可讀、頁尾貼底
