"""未登入首頁的瀏覽器行為測試（Codex 12/02 複審要求：用行為而非字串驗證）。
需要 node 與 playwright（雲端開發環境有；CI 沒有時自動略過）。
涵蓋：完整批次→無紀錄的重畫不殘留、HTTP 200 部分失敗保留上一份、頁面移除後不再發請求、
試算器 100.01−100 精度與輸入檢查。"""
import json
import os
import shutil
import socket
import subprocess
import tempfile
import threading

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _have_playwright():
    if not shutil.which("node"):
        return False
    try:
        r = subprocess.run(["node", "-e", "require('playwright')"], capture_output=True, timeout=20)
        return r.returncode == 0
    except Exception:
        return False


pytestmark = pytest.mark.skipif(not _have_playwright(), reason="需要 node＋playwright")

_BASE = {"ok": True, "next_scan": {"at": "2099-01-01T00:00:00+08:00", "name": "夜間複掃"},
         "index": [], "risk": {"per_trade_pct": 2.0, "daily_new_pct": 6.0, "portfolio_hard_cap_pct": 15.0,
                               "max_positions": 5, "exdiv_block_days": 3}, "final": None}
FINAL = dict(_BASE, scan={"date": "2026-12-02 08:36", "data_date": "2026-12-01", "universe": 1200, "examined": 1190,
                          "passed": 1100, "found": 5, "sent": 3, "batch": {"name": "盤前定案", "final": True}})
NONE = dict(_BASE, scan={"none": True}, risk={})
ERR = dict(_BASE, scan={"error": True})

JS = r"""
const { chromium } = require('playwright');
(async () => {
  const [base, F, N, E] = process.argv.slice(2);
  const out = {};
  const b = await chromium.launch();
  const p = await (await b.newContext({ viewport: { width: 1280, height: 900 } })).newPage();
  let body = F, n = 0;
  await p.clock.install();
  await p.route('**/api/me', r => r.fulfill({ contentType: 'application/json', body: JSON.stringify({ login_enabled: true, user: null }) }));
  await p.route('**/api/public/pulse', r => r.fulfill({ contentType: 'application/json', body: '{}' }));
  await p.route('**/api/public/summary', r => { n++; r.fulfill({ contentType: 'application/json', body }); });
  await p.goto(base + '/', { waitUntil: 'domcontentloaded' });
  await p.waitForSelector('#lp-fn-sent');
  await p.clock.runFor(1500);
  const snap = () => p.evaluate(() => ({ mini: document.getElementById('lp-mini').textContent,
    sig: document.getElementById('lp-sig-n').textContent, sent: document.getElementById('lp-fn-sent').textContent,
    date: document.getElementById('lp-scan-date').textContent, pt: document.getElementById('lp-sp-pt').textContent }));
  out.first = await snap();
  body = E; await p.clock.runFor(301000); await p.waitForTimeout(200);
  out.err = await snap();
  body = N; await p.clock.runFor(301000); await p.waitForTimeout(200);
  out.none = await snap();
  // 試算器
  body = F; await p.clock.runFor(301000); await p.waitForTimeout(200);
  const setv = async (id, v) => { await p.fill(id, v); await p.dispatchEvent(id, 'input'); };
  await setv('#lp-c-cap', '200000'); await setv('#lp-c-in', '100.01'); await setv('#lp-c-sl', '100');
  out.calc = { sh: await p.textContent('#lp-c-sh'), err: await p.textContent('#lp-c-err') };
  await setv('#lp-c-cap', '');
  out.calcBlank = { sh: await p.textContent('#lp-c-sh'), err: await p.textContent('#lp-c-err') };
  // 頁面移除後不再發請求
  await p.evaluate(() => document.getElementById('login-wall').remove());
  const before = n; await p.clock.runFor(700000); await p.waitForTimeout(200);
  out.afterRemove = n - before;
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


def test_landing_refresh_and_calculator_behaviour(server):
    d = tempfile.mkdtemp()
    js = os.path.join(d, "lw.js")
    open(js, "w", encoding="utf-8").write(JS)
    r = subprocess.run(["node", js, server, json.dumps(FINAL), json.dumps(NONE), json.dumps(ERR)],
                       capture_output=True, text=True, timeout=180, cwd=d)
    assert r.returncode == 0, r.stderr[-2000:]
    o = json.loads(r.stdout.strip().splitlines()[-1])
    assert "正式訊號 3 檔" in o["first"]["mini"] and o["first"]["sig"] == "3" and o["first"]["sent"] == "3"
    # HTTP 200 但掃描區塊失敗：保留上一份並標示
    assert o["err"]["sig"] == "3" and "上一次讀到" in o["err"]["date"]
    # 換成「尚無紀錄」：不殘留上一批的 3 檔；風控設定空的時候沿用上一份
    assert o["none"]["mini"] == "查看掃描摘要" and o["none"]["sig"] == "—" and o["none"]["sent"] == "—"
    assert o["none"]["pt"] == "2%"
    # 試算器：200,000×2%＝4,000 元；每股風險 0.01 元 → 400,000 股（浮點不可少算成 399,999）
    assert o["calc"]["sh"] == "400,000 股" and o["calc"]["err"] == ""
    assert o["calcBlank"]["sh"] == "—" and "帳戶資金" in o["calcBlank"]["err"]
    assert o["afterRemove"] == 0
