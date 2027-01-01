"""2026-12-20 外部工程審查（介面）瀏覽器行為測試：U01 部位試算器、U02 掃描卡五種狀態、U03 回測頁鍵盤操作。
需要 node＋playwright（CI 由獨立的瀏覽器工作安裝；設 REQUIRE_BROWSER=1 時找不到瀏覽器會失敗而不是略過）。
所有 API 都在瀏覽器端攔截回假資料，不連外網、不寫任何資料。"""
import json
import os
import socket
import threading

import pytest

from tests.test_landing_browser import _have_playwright, _node  # noqa: F401

pytestmark = pytest.mark.skipif(not _have_playwright(), reason="需要 node＋playwright")

_RISK = {"per_trade_pct": 2.0, "daily_new_pct": 6.0, "portfolio_hard_cap_pct": 15.0, "max_positions": 5, "exdiv_block_days": 3}
_NEXT = {"at": "2099-12-21T06:00:00+08:00", "name": "清晨複核"}
_FUN = {"universe": 1216, "examined": 1203, "passed": 1174}
SC = {
    # 公開端點實際的樣子：候選／正式訊號數只給站主（found、sent 都是 null）
    "night": {"ok": True, "next_scan": _NEXT, "index": [], "risk": _RISK, "final": None,
              "scan": dict(_FUN, date="2026-12-18 22:05", data_date="2026-12-18", found=None, sent=None,
                           batch={"name": "夜間複核", "final": False})},
    "unknown": {"ok": True, "next_scan": _NEXT, "index": [], "risk": _RISK, "final": None,
                "scan": dict(_FUN, date="2026-12-18 22:05", data_date="2026-12-18", found=None, sent=None, batch=None)},
    # 已確認 0 檔（站主視角或日後公開時）：08:20 定案完成，正式訊號 0
    "zero": {"ok": True, "next_scan": _NEXT, "index": [], "risk": _RISK,
             "final": {"session": "2026-12-18", "mode": "final", "sent": 0, "at": "x"},
             "scan": dict(_FUN, date="2026-12-18 08:36", data_date="2026-12-17", found=5, sent=0, final_confirmed=True,
                          batch={"name": "盤前定案", "final": True})},
    # 12/26 S19：依權限不公開檔數（公開端點現在的樣子）
    "hidden_pre": {"ok": True, "next_scan": _NEXT, "index": [], "risk": _RISK, "final": None,
                   "scan": dict(_FUN, date="2026-12-18 22:05", data_date="2026-12-18", found=None, sent=None,
                                withheld=["found", "sent"], batch={"name": "夜間複核", "final": False})},
    "hidden_fb": {"ok": True, "next_scan": _NEXT, "index": [], "risk": _RISK,
                  "final": {"session": "2026-12-18", "mode": "fallback", "sent": None, "at": "x"},
                  "scan": dict(_FUN, date="2026-12-18 08:36", data_date="2026-12-17", found=None, sent=None, final_confirmed="fallback",
                               withheld=["found", "sent"], batch={"name": "盤前定案", "final": True})},
    "scan_err": {"ok": True, "next_scan": _NEXT, "index": [], "risk": _RISK, "final": None, "scan": {"error": True}},
}

JS = r"""
const { chromium } = require('playwright');
(async () => {
  const [base, scJson] = process.argv.slice(2);
  const SC = JSON.parse(scJson), out = {};
  const b = await chromium.launch();
  const open = async (vw, first) => {
    const ctx = await b.newContext({ viewport: { width: vw, height: 900 } });
    const p = await ctx.newPage(); const st = { body: JSON.stringify(SC[first]) };
    await p.clock.install();
    await p.route('**/api/me', r => r.fulfill({ contentType: 'application/json', body: JSON.stringify({ login_enabled: true, user: null }) }));
    await p.route('**/api/public/pulse', r => r.fulfill({ contentType: 'application/json', body: '{}' }));
    await p.route('**/api/public/summary', r => r.fulfill({ contentType: 'application/json', body: st.body }));
    await p.goto(base + '/', { waitUntil: 'domcontentloaded' });
    await p.waitForFunction(() => { const e = document.getElementById('lp-scan-date'); return e && !/載入/.test(e.textContent); });
    return [p, st, ctx];
  };
  const next = async (p, st, key) => { const rv = await p.evaluate(() => +(document.getElementById('login-wall').dataset.rv || 0));
    st.body = JSON.stringify(SC[key]); await p.clock.runFor(301000);
    await p.waitForFunction(v => +(document.getElementById('login-wall').dataset.rv || 0) > v, rv, { timeout: 8000 }); };
  const card = p => p.evaluate(() => {
    const t = id => { const e = document.getElementById(id); return e ? e.textContent : null; };
    const vis = id => { const e = document.getElementById(id); return !!(e && !e.hidden && e.getClientRects().length); };
    const desc = k => { const e = document.querySelector(`.lp-fn-row[data-k="${k}"] .lp-fn-l span`); return e ? e.textContent : null; };
    return { h: t('lp-brief-h'), date: t('lp-scan-date'), next: t('lp-next'), bar: (document.querySelector('#login-wall .lp-bar') || {}).textContent,
             dq: vis('lp-dq') ? t('lp-dq') : '', sigk: t('lp-sig-k'), sig: t('lp-sig-n'), sst: t('lp-sig-st'),
             found: t('lp-fn-found'), foundD: desc('found'), sent: t('lp-fn-sent'), sentD: desc('sent'),
             barFirst: ((document.querySelector('#login-wall .lp-bar') || {}).firstElementChild || {}).textContent || '' };
  });
  // ---------- U02：五種狀態 ----------
  let [p, st, ctx] = await open(1280, 'night'); out.night = await card(p);
  await next(p, st, 'scan_err'); out.stale = await card(p); await ctx.close();
  [p, st, ctx] = await open(1280, 'unknown'); out.unknown = await card(p); await ctx.close();
  [p, st, ctx] = await open(1280, 'hidden_pre'); out.hiddenPre = await card(p); await ctx.close();
  [p, st, ctx] = await open(1280, 'hidden_fb'); out.hiddenFb = await card(p); await ctx.close();
  [p, st, ctx] = await open(1280, 'zero'); out.zero = await card(p); await ctx.close();
  [p, st, ctx] = await open(1280, 'scan_err'); out.err = await card(p); await ctx.close();
  // ---------- U01：部位試算器（桌機與手機寬度） ----------
  for (const vw of [1280, 390]) {
    [p, st, ctx] = await open(vw, 'night');
    const res = {};
    const read = () => p.evaluate(() => {
      const t = id => { const e = document.getElementById(id); return e ? e.textContent : null; };
      const w = document.getElementById('lp-c-warn');
      return { fit: t('lp-c-fit'), sh: t('lp-c-sh'), lots: t('lp-c-lots'), nv: t('lp-c-nv'), x: t('lp-c-x'), cash: t('lp-c-cash'), err: t('lp-c-err'),
               warn: w && !w.hidden && w.getClientRects().length ? w.textContent : '', note: t('lp-c-note'),
               labels: [...document.querySelectorAll('#lp-cal-out2 span, #lp-cal .lp-cal-out span')].map(e => e.textContent).join('｜') };
    });
    const setv = async (cap, pin, psl) => { for (const [id, v] of [['#lp-c-cap', cap], ['#lp-c-in', pin], ['#lp-c-sl', psl]]) { await p.fill(id, v); } return read(); };
    res.def = await setv('200000', '100', '95');
    res.narrow = await setv('200000', '100', '99.9');
    res.zero = await setv('0', '100', '95');
    res.neg = await setv('-5', '100', '95');
    res.stop = await setv('200000', '100', '100');
    res.nan = await setv('200000', 'abc', '95');
    // 鍵盤輸入：清空停損欄後逐字打入
    await setv('200000', '100', '95');
    await p.focus('#lp-c-sl'); await p.keyboard.press('Control+A'); await p.keyboard.press('Backspace'); await p.keyboard.type('99.9');
    res.kb = await read();
    res.overflow = await p.evaluate(() => { const w = document.getElementById('login-wall'), c = document.getElementById('lp-cal').getBoundingClientRect();
      return { sw: w.scrollWidth, cw: w.clientWidth, right: c.right, vw: innerWidth }; });
    out['calc' + vw] = res; await ctx.close();
  }
  // ---------- 12/26 S15：市場脈動各來源各自顯示，一個來源不回應時其他格照常出現（12/27：改成三格，慢的來源換成三大法人歷史；12/28：後端沒有 /api/market/daily 時退回原本幾支，各區塊仍各自先出現） ----------
  {
    const ctx3 = await b.newContext({ viewport: { width: 1280, height: 900 } }); const q = await ctx3.newPage(); let free;
    const hold = new Promise(r => { free = r; });
    const J = { '/api/me': { login_enabled: false, user: null }, '/api/market/breadth': { tse: { covered: 1000, advancers: 600, decliners: 300, unchanged: 100, quote_date: '2026-12-18' }, otc: {} },
      '/api/market': { index: {}, foreign: { date: '20261218', amounts: { foreign: 1e10, trust: 1e9, dealer: -1e9, total: 1e10 } }, margin: {}, regime: {}, sentiment_score: 55, sentiment_zh: '中性' } };
    await q.route('**/api/**', async r => { const u = new URL(r.request().url()).pathname;
      if (u === '/api/market/daily') return r.fulfill({ status: 404, contentType: 'application/json', body: '{"ok":false}' });
      if (u === '/api/market/inst-flow') { await hold; return r.fulfill({ contentType: 'application/json', body: JSON.stringify({ days: [{ date: '2026-12-18', foreign: 5 }, { date: '2026-12-17', foreign: -3 }] }) }).catch(() => {}); }
      return r.fulfill({ contentType: 'application/json', body: JSON.stringify(J[u] || {}) }).catch(() => {}); });
    await q.goto(base + '/', { waitUntil: 'domcontentloaded' }); await q.waitForFunction(() => typeof ovdLoad === 'function' && document.getElementById('v9p-b'));
    const txt = () => q.evaluate(() => document.getElementById('ovk-day').textContent + '｜' + document.getElementById('v9p-b').textContent);
    await q.waitForTimeout(1500);
    out.pulse = { early: await txt() }; free(); await q.waitForTimeout(800); out.pulse.done = await txt(); await ctx3.close();
  }
  // ---------- U03：回測頁（站主工具；測試直接打開頁面，API 全部攔截） ----------
  {
    const ctx2 = await b.newContext({ viewport: { width: 1280, height: 900 } });
    const q = await ctx2.newPage(); const bt = { n: 0, active: 0, maxActive: 0, codes: [] };
    await q.route('**/api/**', async r => {
      const u = new URL(r.request().url()).pathname;
      if (u === '/api/me') return r.fulfill({ contentType: 'application/json', body: JSON.stringify({ login_enabled: false, user: null }) });
      const m = u.match(/^\/api\/backtest\/(\d{4,6}[A-Z]?)$/);
      if (m) { bt.n++; bt.codes.push(m[1]); bt.active++; bt.maxActive = Math.max(bt.maxActive, bt.active);
        await new Promise(res => setTimeout(res, 700)); bt.active--;
        return r.fulfill({ contentType: 'application/json', body: JSON.stringify({ error: '測試用：資料不足' }) }).catch(() => {}); }
      return r.fulfill({ contentType: 'application/json', body: '{}' }).catch(() => {});
    });
    await q.goto(base + '/', { waitUntil: 'domcontentloaded' });
    await q.waitForFunction(() => typeof go === 'function');
    await q.evaluate(() => { document.documentElement.classList.add('is-owner'); window._ownerOnly = []; go('backtest');
      // 注意：正式畫面上這塊舊版單檔回測區被 15-style-v4.html 的 v7 規則整塊隱藏（#page-backtest>.pad>*:not(.x6)），
      // 實際看得到的是 34 段 b7 卡片；這裡只在測試中把舊版區塊顯示出來，驗證 20-body.html 的語意與行為。
      const st = document.createElement('style'); st.textContent = 'html body #page-backtest>.pad>*:not(.x6){display:block!important}#page-backtest #bt-form{display:flex!important}'; document.head.appendChild(st); });
    // 開頁時 b7Load 會自動回測一次 2330（quiet）；先等它送出並結束，否則慢機器上會被算進下面「按一下」的次數
    for (let i = 0; i < 200 && !(bt.n >= 1 && bt.active === 0); i++) await q.waitForTimeout(50);
    if (bt.n !== 1 || bt.active) throw new Error('開頁的自動回測沒有剛好完成一次：' + JSON.stringify(bt));
    const o = {};
    o.chips = await q.evaluate(() => [...document.querySelectorAll('#bt-result .bt-chips > *')].map(e => e.tagName + ':' + e.getAttribute('type')));
    o.label = await q.evaluate(() => { const i = document.getElementById('bt-ticker'), l = i && i.labels && i.labels[0];
      return l ? { txt: l.textContent.trim(), vis: !!l.getClientRects().length && getComputedStyle(l).visibility !== 'hidden' && l.getBoundingClientRect().width > 1 } : null; });
    o.live = await q.evaluate(() => document.getElementById('bt-result').getAttribute('aria-live'));
    // Tab：從輸入欄往後找第一個快捷代號，焦點框要看得到
    await q.focus('#bt-ticker'); o.tabs = [];
    for (let i = 0; i < 6; i++) { await q.keyboard.press('Tab');
      const a = await q.evaluate(() => { const e = document.activeElement; const cs = getComputedStyle(e);
        return { tag: e.tagName, cls: e.className || '', txt: (e.textContent || '').trim().slice(0, 12), ow: cs.outlineStyle + ' ' + cs.outlineWidth }; });
      o.tabs.push(a); if (/bt-chip/.test(a.cls)) break; }
    // 空白鍵按快捷代號 → 發出一個回測
    const n0 = bt.n; await q.keyboard.press('Space'); await q.waitForTimeout(1200); o.space = { n: bt.n - n0, codes: bt.codes.slice(n0) };
    o.err = await q.evaluate(() => document.getElementById('bt-result').textContent);
    // 輸入欄按 Enter → 發出一個回測
    const n1 = bt.n; await q.fill('#bt-ticker', '2317'); await q.focus('#bt-ticker'); await q.keyboard.press('Enter'); await q.waitForTimeout(1200);
    o.enter = { n: bt.n - n1, codes: bt.codes.slice(n1) };
    // 連點執行鍵 3 次 → 只有一個工作
    const n2 = bt.n; bt.maxActive = 0; await q.fill('#bt-ticker', '2454');
    const btn = q.locator('#page-backtest button', { hasText: '執行回測' });
    await btn.click({ clickCount: 1 }); await btn.click({ clickCount: 1, force: true }); await btn.click({ clickCount: 1, force: true });
    await q.waitForTimeout(1500); o.multi = { n: bt.n - n2, maxActive: bt.maxActive };
    // 窄螢幕（390）與 200% 縮放（1280 → 640 CSS px）不超出畫面
    o.fit = {};
    for (const w of [390, 640]) { await q.setViewportSize({ width: w, height: 800 });
      o.fit[w] = await q.evaluate(() => ['bt-form', 'bt-ticker'].map(id => { const e = document.getElementById(id); return e ? Math.round(e.getBoundingClientRect().right) : 9999; })); }
    out.bt = o; await ctx2.close();
  }
  console.log(JSON.stringify(out));
  await b.close();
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
    r = _node(JS, server, json.dumps(SC, ensure_ascii=False))
    assert r.returncode == 0, r.stderr[-3000:]
    return json.loads(r.stdout.strip().splitlines()[-1])


def test_u01_calculator_shows_notional_and_cash_cap(ui):
    for vw in (1280, 390):
        c = ui[f"calc{vw}"]
        d = c["def"]   # 200,000／100／95 → 風險股數 800，名目 80,000（0.4 倍），現金上限 2,000 股，不提醒
        assert d["sh"] == "800 股" and d["nv"] == "80,000 元" and "0.4 倍" in d["x"] and d["cash"] == "2,000 股", d
        assert d["warn"] == "" and d["err"] == "" and d["fit"] == "800 股"
        n = c["narrow"]  # 審查重現值：停損 99.9 → 40,000 股、名目 400 萬（20 倍）、現金上限 2,000 股 → 明顯提醒
        assert n["sh"] == "40,000 股" and n["lots"] == "40 張" and n["nv"] == "4,000,000 元" and "20 倍" in n["x"], n
        assert n["fit"] == "2,000 股", n                                    # 12/26 S15：主數字取風險股數與現金上限較小者
        assert n["cash"] == "2,000 股" and "超過" in n["warn"] and "2,000 股" in n["warn"] and "20 倍" in n["warn"], n
        assert "可成交" not in n["warn"] + n["labels"] + n["note"]           # 現金上限不是可成交股數
        assert "未計費用" in n["labels"] and "手續費" in n["note"]           # 費用尚未納入要寫清楚
        assert n == c["kb"], (n, c["kb"])                                     # 鍵盤逐字輸入結果一致
        for k, why in (("zero", "大於 0"), ("neg", "格式"), ("stop", "停損價需低於進場價"), ("nan", "格式")):
            v = c[k]
            assert v["fit"] == "—" and v["sh"] == "—" and v["nv"] == "—" and v["cash"] in ("—",) and v["x"] == "" and v["warn"] == "", (k, v)
            assert why in v["err"], (k, v)
        assert c["overflow"]["sw"] <= c["overflow"]["cw"] and c["overflow"]["right"] <= c["overflow"]["vw"], c["overflow"]


def test_u02_scan_card_states(ui):
    n = ui["night"]   # 尚未定案（夜間複掃）：數字旁直接標「本批數量尚未確認」
    assert n["sent"] == "未定案" and "本批數量尚未確認" in n["sentD"] and n["found"] == "—" and "本批數量尚未確認" in n["foundD"]
    assert n["sig"] == "—" and "本批數量尚未確認" in n["sst"]
    assert "資料交易日 12/18" in n["h"] and "下次排程" in n["barFirst"] and "清晨複核" in n["barFirst"]   # 主標題先給資料交易日、下一場次
    assert n["dq"].replace("\u00a0", " ").find("已取得日線 1,203/1,216") >= 0 and "上一次" not in n["dq"]
    s = ui["stale"]   # 保留上一批：沿用並標示
    assert "上次取得" in s["date"] and "上次取得" in s["dq"] and "已取得日線 1,203/1,216" in s["dq"] and "資料交易日 12/18" in s["h"]
    u = ui["unknown"]  # 未確認
    assert u["sent"] == "未確認" and "本批數量尚未確認" in u["sst"] and "定案狀態未確認" in u["sst"]
    z = ui["zero"]     # 已確認 0：照實顯示 0，不加「尚未確認」
    assert z["sig"] == "0" and z["sent"] == "0" and "尚未確認" not in z["sst"] + z["sentD"] + z["foundD"], z
    assert "資料交易日 12/17" in z["h"]
    e = ui["err"]      # 資料來源失敗：不顯示日線數字、不顯示資料交易日
    assert "暫時無法讀取" in e["date"] and e["dq"] == "" and "資料交易日" not in e["h"] and e["sig"] == "—"


def test_s15_pulse_cards_do_not_wait_for_slow_source(ui):
    e, d = ui["pulse"]["early"], ui["pulse"]["done"]
    assert "600 漲" in e and "300 跌" in e and "三大法人買賣超讀取中" in e, e      # 三大法人歷史還沒回應，漲跌家數已顯示
    assert "單位張" in d and "連續" in d and "買超 1 天" in d and "三大法人買賣超讀取中" not in d, d


def test_s19_hidden_counts_are_not_called_unavailable(ui):
    for k, st in (("hiddenPre", "未定案"), ("hiddenFb", "備援定案")):
        c = ui[k]
        assert c["sig"] == st and c["found"] == c["sent"] == "不公開" and "限站主查看" in c["sentD"] + c["foundD"], c
        assert not any(w in c["sst"] + c["sentD"] + c["foundD"] for w in ("無法讀取", "尚未確認")), c


def test_u03_backtest_keyboard_and_single_job(ui):
    o = ui["bt"]
    assert o["chips"] == ["BUTTON:button"] * 4, o["chips"]
    assert o["label"] and "股票代號" in o["label"]["txt"] and o["label"]["vis"], o["label"]
    assert o["live"] == "polite"
    last = o["tabs"][-1]
    assert "bt-chip" in last["cls"] and not last["ow"].startswith("none"), o["tabs"]   # Tab 到得了，焦點框看得到
    assert o["space"] == {"n": 1, "codes": ["2330"]} and "資料不足" in o["err"]
    assert o["enter"] == {"n": 1, "codes": ["2317"]}
    assert o["multi"]["n"] == 1 and o["multi"]["maxActive"] == 1, o["multi"]          # 連點只發一個工作
    assert all(r <= 390 for r in o["fit"]["390"]) and all(r <= 640 for r in o["fit"]["640"]), o["fit"]


# 2026-12-28 財經日曆的瀏覽器測試寫在 calendar_timeline_1228.py；從這裡帶進來跑，CI 的瀏覽器工作清單不用改
pytest.register_assert_rewrite("tests.calendar_timeline_1228")
from tests.calendar_timeline_1228 import *  # noqa: E402,F401,F403
pytest.register_assert_rewrite("tests.cal_week_0101")
from tests.cal_week_0101 import *  # noqa: E402,F401,F403  （2027-01-01 整週檢視、加入行事曆、台美對照）
