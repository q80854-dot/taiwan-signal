"""12/30 盤中即時報價在瀏覽器裡的行為。檔名不以 test_ 開頭：由 tests/test_research_browser.py 匯入執行。
行情來自 tests/fugle_sim.py（虛構數字、測試股代號），時間固定在 2026-12-30 10:31。"""
import json

import pytest

from tests.test_landing_browser import _have_playwright, _node
from tests.test_ui_audit_1220_browser import server  # noqa: F401  （共用同一個測試伺服器）

JS = r"""
const { chromium } = require('playwright'); const readline = require('readline');
(async () => {
  const [base, ws] = process.argv.slice(2); const b = await chromium.launch(); const R = {};
  const ctx = await b.newContext({ viewport: { width: 390, height: 844 }, hasTouch: true });
  await ctx.addInitScript(`{const D=Date,off=${Date.parse('2026-12-30T10:31:12+08:00')}-D.now();window.Date=class extends D{constructor(...a){a.length?super(...a):super(D.now()+off)}static now(){return D.now()+off}}}`);
  const p = await ctx.newPage(); const errs = [], sent = [];
  p.on('pageerror', e => errs.push(String(e.stack || e).slice(0, 400)));
  p.on('request', r => { sent.push(r.url() + ' ' + (r.postData() || '') + JSON.stringify(r.headers())); });
  let me = { login_enabled: true, user: { name: '測試', email: 'a@b.c', owner: false }, terms_version: '', live: ws };
  await p.route('**/api/**', r => { const u = new URL(r.request().url()).pathname;
    const j = u === '/api/me' ? me : u === '/api/my/watchlist' ? { ok: true, groups: [], limits: {}, items: [1,2,3,4,5,6,7].map(i => ({ code: '900' + i, market: 'TSE', name: '測試股' + 'ABCDEFG'[i - 1] })) } : null;
    return r.fulfill({ status: j ? 200 : 503, contentType: 'application/json', body: JSON.stringify(j || { error: '測試' }) }); });
  await p.goto(base + '/', { waitUntil: 'domcontentloaded' }); await p.waitForFunction(() => window._meLoaded && _me.user);
  await p.evaluate(() => go('marketoverview')); await p.waitForFunction(() => typeof _lv !== 'undefined');
  const st = () => p.evaluate(() => ({ st: _lv.st, msg: _lv.msg, subs: Object.keys(_lv.subs).sort(), bad: _lv.bad }));
  R.nokey = await p.evaluate(() => ({ st: _lv.st, box: (document.getElementById('lv-mo') || {}).hidden !== false }));
  // 金鑰錯誤：說清楚、不存
  await p.evaluate(() => lvSetup()); await p.fill('#lv-k', 'WRONG'); await p.click('#ts-dlg footer .primary');
  await p.waitForFunction(() => /沒有接受/.test(document.getElementById('lv-m').textContent));
  R.wrong = await p.evaluate(() => [localStorage.getItem('ts_lv'), sessionStorage.getItem('ts_lv'), _lv.k]);
  // 正確：存在這個分頁
  await p.fill('#lv-k', 'KEY5'); await p.click('#ts-dlg footer .primary');
  await p.waitForFunction(() => _lv.st === 'on' && Object.keys(_lv.subs).length === 4 && _lv.b.IX0043);
  await p.waitForTimeout(600);
  R.mo = await st(); R.moText = await p.evaluate(() => document.getElementById('lv-mo').innerText);
  R.store = await p.evaluate(() => [localStorage.getItem('ts_lv'), !!sessionStorage.getItem('ts_lv')]);
  // 換到自選股：先取消再訂新的，不超過 5 個
  await p.evaluate(() => { _wl = [1,2,3,4,5,6,7].map(i => ({ code: '900' + i, name: '測試股' + 'ABCDEFG'[i - 1] })); go('watchlist'); });
  await p.waitForFunction(() => Object.keys(_lv.subs).length === 5 && Object.keys(_lv.subs).every(k => /900/.test(k)) && Object.keys(_lv.q).length === 5);
  await p.waitForTimeout(600); R.wl = await st(); R.wlText = await p.evaluate(() => document.getElementById('lv-wl').innerText);
  // 個股：價格用最後成交價（不是含試撮的 lastPrice 999），漲跌自己算；沒成交的分鐘不補點
  await p.evaluate(() => { window._curPage = 'instrument'; const r = document.getElementById('inst-result'); document.querySelectorAll('.page').forEach(x => x.classList.toggle('on', x.id === 'page-instrument'));
    r.innerHTML = '<div id="lv-stk" data-c="9001"></div>'; lvPage(); });
  await p.waitForFunction(() => _lv.b['9001'] && _lv.q['9001'] && document.querySelector('#lv-stk svg'));
  await p.waitForTimeout(500);
  R.stk = await p.evaluate(() => { const q = _lv.q['9001'], L = _lv.b['9001'].L, e = document.getElementById('lv-stk'); return { p: q.p, ref: q.ref, text: e.innerText, n: L.length, last: L[L.length - 1].m,
    rows: e.querySelectorAll('.lv-bk tr').length, over: document.documentElement.scrollWidth - innerWidth, small: [...e.querySelectorAll('button')].filter(x => x.getBoundingClientRect().height < 44).length }; });
  await p.evaluate(() => lvKind('k')); R.k = await p.evaluate(() => ({ rects: document.querySelectorAll('#lv-stk svg rect').length, need: _lv.b['9001'].L.filter(x => x.o !== x.c).length }));
  const ask = (() => { const rl = readline.createInterface({ input: process.stdin }); const it = rl[Symbol.asyncIterator](); return async t => { console.log('ASK ' + t); await it.next(); }; })();
  // 舊資料晚到：不蓋掉新的
  await ask('old'); await p.waitForTimeout(500); R.old = await p.evaluate(() => [_lv.q['9001'].p, _lv.q['9001'].up]);
  await ask('new'); await p.waitForFunction(u => _lv.q['9001'].up > u, R.old[1]); await p.waitForTimeout(600);
  R.now = await p.evaluate(() => [_lv.q['9001'].p, _lv.q['9001'].w, document.querySelector('#lv-stk .lv-w')?.textContent]);
  // 斷線：自動連回並重新訂閱
  await ask('drop'); await p.waitForFunction(() => _lv.st === 'retry'); R.retry = await p.evaluate(() => { lvDraw(); return document.querySelector('#lv-stk .lv-st').textContent; });
  await p.waitForFunction(() => _lv.st === 'on' && Object.keys(_lv.subs).length === 2, null, { timeout: 15000 }); R.back = await st();
  // 富果沒有的代號：只有那一檔標示，不影響連線
  await p.evaluate(() => { _wl = [{ code: '1111', name: '測試股X' }, { code: '9002', name: '測試股B' }]; window._curPage = 'watchlist'; lvPage(); });
  await p.waitForFunction(() => _lv.bad['aggregates|1111'] && _lv.q['9002']); await p.waitForTimeout(500);
  R.unk = await st(); R.unkText = await p.evaluate(() => document.getElementById('lv-wl').innerText);
  // 換金鑰輸入錯：說明原因，原本能用的接回去
  await p.evaluate(() => { _wl = [{ code: '9002', name: '測試股B' }]; lvPage(); lvSetup(); }); await p.fill('#lv-k', 'WRONG'); await p.click('#ts-dlg footer .primary');
  await p.waitForFunction(() => /沒有接受/.test(document.getElementById('lv-m').textContent));
  await p.waitForFunction(() => _lv.k === 'KEY5' && _lv.st === 'on' && _lv.subs['aggregates|9002'], null, { timeout: 15000 }); await p.evaluate(() => tsSheetClose());
  // 換日：昨天的走勢不和今天的價格放在一起；較舊的整份快照不蓋掉較新的
  R.day = await p.evaluate(() => { const q = _lv.q['9002']; _lv.b['9002'] = { date: q.date, L: [{ ms: 2, v: 5 }] };
    _lv.b['9002'].date = '2026-12-29'; lvMsg({ event: 'data', channel: 'aggregates', data: { date: '2026-12-30', symbol: '9002', closePrice: q.p, lastUpdated: (q.up || 0) + 9e6 } }); return !_lv.b['9002']; });
  // 沒有要看的頁面就放掉連線；站主關閉後立刻停止並清空
  await p.evaluate(() => { window._curPage = 'settings'; lvPage(); }); R.idle = await p.evaluate(() => [_lv.ws, _lv.st]);
  await p.evaluate(() => { window._curPage = 'watchlist'; lvPage(); }); await p.waitForFunction(() => _lv.st === 'on' && _lv.q['9002'], null, { timeout: 15000 });
  me = { ...me, live: '' }; await p.evaluate(() => loadMe(true).then(lvPage)); R.revoked = await p.evaluate(() => [_lv.ws, _lv.st, Object.keys(_lv.q).length]);
  me = { ...me, live: ws }; await p.evaluate(() => loadMe(true).then(lvPage)); await p.waitForFunction(() => _lv.st === 'on', null, { timeout: 15000 });
  // 登出：金鑰與連線都清掉
  await p.evaluate(() => clearPrivateState()); R.out = await p.evaluate(() => [localStorage.getItem('ts_lv'), sessionStorage.getItem('ts_lv'), _lv.k, _lv.ws, _lv.st]);
  R.leak = sent.filter(x => /KEY5|WRONG/.test(x)).length; R.errs = errs;
  console.log('END ' + JSON.stringify(R)); await b.close(); process.exit(0);
})().catch(e => { console.error(e); process.exit(1); });
"""


@pytest.mark.skipif(not _have_playwright(), reason="需要 node＋playwright")
def test_live_quote_in_browser(server, monkeypatch, tmp_path):  # noqa: F811
    pytest.importorskip("websockets")
    import subprocess

    import live_quote
    from tests.fugle_sim import BASE, US, Sim, aggregate
    from tests.test_landing_browser import ROOT
    s = Sim({"KEY5": 5}, conns=1)
    monkeypatch.setenv("LIVE_WS_URL", s.url)
    monkeypatch.setattr(live_quote, "mode", lambda: "all")          # 安全標頭由真的首頁送出：沒放行的話瀏覽器會擋下連線
    f = tmp_path / "t.js"
    f.write_text(JS, encoding="utf-8")
    import os
    import shutil
    npm = subprocess.run([shutil.which("npm") or "npm", "root", "-g"], capture_output=True, text=True).stdout.strip()
    env = dict(os.environ, NODE_PATH=os.pathsep.join(x for x in (os.environ.get("NODE_PATH"), str(ROOT) + "/node_modules", npm) if x))
    with open(tmp_path / "err", "w+") as err:
        pr = subprocess.Popen(["node", str(f), server, s.url], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=err, text=True, cwd=ROOT, env=env)
        r = None
        for line in pr.stdout:
            if line.startswith("ASK "):
                k = line.split()[1]
                if k == "old":
                    s.push("aggregates", aggregate("9001", 0, closePrice=1.0, lastUpdated=US(BASE) - 5_000_000))
                elif k == "new":
                    s.push("aggregates", {"date": "2026-12-30", "symbol": "9001", "closePrice": 200.0, "lastUpdated": US(BASE) + 1_000_000})
                else:
                    s.drop()
                pr.stdin.write("\n")
                pr.stdin.flush()
            elif line.startswith("END "):
                r = json.loads(line[4:])
        pr.wait(20)
        err.seek(0)
        assert r, err.read()[-2500:]
    s.close()
    assert r["errs"] == [] and r["leak"] == 0                         # 金鑰沒有出現在任何送給本站的請求
    assert r["nokey"]["st"] == "off" and r["nokey"]["box"]
    assert r["wrong"] == [None, None, None] and r["store"] == [None, True]
    assert r["mo"]["subs"] == ["aggregates|IX0001", "aggregates|IX0043", "candles|IX0001", "candles|IX0043"]
    assert "加權指數" in r["moText"] and "櫃買指數" in r["moText"] and "10:31" in r["moText"] and "張" not in r["moText"]
    assert r["wl"]["subs"] == [f"aggregates|900{i}" for i in range(1, 6)] and not r["wl"]["bad"]
    assert "同時可以看 5 檔" in r["wlText"] and "測試股F" not in r["wlText"]
    a = aggregate("9001")
    k = r["stk"]
    assert k["p"] == a["closePrice"] != a["lastPrice"] and "999" not in k["text"] and "+9.90" not in k["text"]
    d = a["closePrice"] - a["referencePrice"]
    assert f"{'+' if d > 0 else '−'}{abs(d):.2f}（" in k["text"]
    from tests.fugle_sim import candles
    assert k["n"] == len(candles("9001")) < 92 and k["last"] == 631 and k["rows"] == 10
    assert k["over"] <= 0 and k["small"] == 0
    assert r["k"]["rects"] == r["k"]["need"]
    assert r["old"][0] == a["closePrice"]
    assert r["now"][0] == 200.0 and len(r["now"][1]) == 2 and "最高" in r["now"][2]      # 對不上的數字照顯示並標出來，不擅自改掉
    assert "重新連線" in r["retry"] and r["back"]["subs"] == ["aggregates|9001", "candles|9001"]
    assert r["unk"]["subs"] == ["aggregates|9002"] and r["unk"]["st"] == "on" and "富果沒有提供這一檔" in r["unkText"]
    assert r["day"] and r["idle"] == [None, "off"] and r["revoked"] == [None, "off", 0]
    assert r["out"] == [None, None, None, None, "off"]


__all__ = ["test_live_quote_in_browser"]
