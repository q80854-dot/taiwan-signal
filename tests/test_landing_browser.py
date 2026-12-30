"""未登入首頁的瀏覽器行為測試（Codex 12/02 複審要求：用行為而非字串驗證）。
需要 node 與 playwright（雲端開發環境有；CI 沒有時自動略過）。探測與執行都在專案根目錄、
都以「node 從 stdin 讀腳本」的方式進行，模組解析位置一致。
涵蓋：舊漏斗＋較新的備援定案、未知場次、HTTP 200 部分失敗保留上一份、完整批次→無紀錄不殘留、
慢請求不重複發、頁面移除後不再發請求、試算器精度／格式／上限。"""
import json
import os
import shutil
import socket
import subprocess
import threading

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _node(script, *args, timeout=600):
    return subprocess.run(["node", "-", *args], input=script, capture_output=True, text=True, timeout=timeout, cwd=ROOT)


def _have_playwright():
    if not shutil.which("node"):
        return False
    try:
        return _node("require('playwright');", timeout=30).returncode == 0
    except Exception:
        return False


pytestmark = pytest.mark.skipif(not _have_playwright(), reason="需要 node＋playwright")

_RISK = {"per_trade_pct": 2.0, "daily_new_pct": 6.0, "portfolio_hard_cap_pct": 15.0, "max_positions": 5, "exdiv_block_days": 3}
_BASE = {"ok": True, "next_scan": {"at": "2099-01-01T00:00:00+08:00", "name": "夜間複掃"}, "index": [], "risk": _RISK, "final": None}
_FUN = {"universe": 1200, "examined": 1190, "passed": 1100}
SC = {
    # 12/1 08:20 定案 3 檔的漏斗，但 12/2 已有 08:55 備援定案 0 檔
    "old_final_new_fallback": dict(_BASE, scan=dict(_FUN, date="2026-12-01 08:36", data_date="2026-11-28", found=5, sent=3,
                                                    batch={"name": "盤前定案", "final": True}),
                                   final={"session": "2026-12-02", "mode": "fallback", "sent": 0, "at": "x"}),
    "final3": dict(_BASE, scan=dict(_FUN, date="2026-12-02 08:36", data_date="2026-12-01", found=5, sent=3,
                                    batch={"name": "盤前定案", "final": True})),
    "unknown_batch": dict(_BASE, scan=dict(_FUN, date="2026-12-02 16:46", data_date="2026-12-02", found=4, sent=None, batch=None)),
    "inferred": dict(_BASE, scan=dict(_FUN, date="2026-12-02 16:46", data_date="2026-12-02", found=4, sent=None,
                                      batch={"name": "盤後初掃", "final": False, "inferred": True})),
    "scan_err": dict(_BASE, scan={"error": True}, final={"error": True}),
    # 同日：08:20 掃描有寫稽核（正式訊號 0），但綜合定案失敗、08:55 備援定案 2 檔
    "same_day_fallback": dict(_BASE, scan=dict(_FUN, date="2026-12-02 08:36", data_date="2026-12-01", found=5, sent=0,
                                               batch={"name": "盤前定案", "final": True}),
                              final={"session": "2026-12-02", "mode": "fallback", "sent": 2, "at": "x"}),
    # 預覽批次＋定案 → 定案讀取失敗（沿用並標示）→ 掃描失敗但定案確實沒有（null 照收）
    "pv_final": dict(_BASE, scan=dict(_FUN, date="2026-12-02 16:46", data_date="2026-12-02", found=4, sent=None,
                                      batch={"name": "盤後初掃", "final": False}),
                     final={"session": "2026-12-02", "mode": "fallback", "sent": 0, "at": "x"}),
    "pv_final_err": dict(_BASE, scan=dict(_FUN, date="2026-12-02 16:46", data_date="2026-12-02", found=4, sent=None,
                                          batch={"name": "盤後初掃", "final": False}), final={"error": True}),
    "scan_err_final_null": dict(_BASE, scan={"error": True}, final=None),
    # 定案摘要讀取失敗：沿用上一次確認的定案（同日備援、較新的備援），判斷不倒退成漏斗數字，文字標「上一次讀到」
    "same_day_ferr": dict(_BASE, scan=dict(_FUN, date="2026-12-02 08:36", data_date="2026-12-01", found=5, sent=0,
                                           batch={"name": "盤前定案", "final": True}), final={"error": True}),
    "old_final_ferr": dict(_BASE, scan=dict(_FUN, date="2026-12-01 08:36", data_date="2026-11-28", found=5, sent=3,
                                            batch={"name": "盤前定案", "final": True}), final={"error": True}),
    "old0_new2": dict(_BASE, scan=dict(_FUN, date="2026-12-01 08:36", data_date="2026-11-28", found=5, sent=0,
                                       batch={"name": "盤前定案", "final": True}),
                      final={"session": "2026-12-02", "mode": "fallback", "sent": 2, "at": "x"}),
    "old0_ferr": dict(_BASE, scan=dict(_FUN, date="2026-12-01 08:36", data_date="2026-11-28", found=5, sent=0,
                                       batch={"name": "盤前定案", "final": True}), final={"error": True}),
    # 12/2 08:20 綜合定案失敗、08:55 備援尚未完成：不可宣稱「已定案、正式訊號 0 檔」
    "pending_0820": dict(_BASE, scan=dict(_FUN, date="2026-12-02 08:36", data_date="2026-12-01", found=5, sent=0, final_confirmed=False,
                                          batch={"name": "盤前定案", "final": True}),
                         final={"session": "2026-12-01", "mode": "final", "sent": 3, "at": "x"}),
    # 12/1 定案（0 檔）→ 隔日掃描與定案都讀取失敗：沿用的舊漏斗不稱「本次」
    "d1_final0": dict(_BASE, scan=dict(_FUN, date="2026-12-01 08:36", data_date="2026-11-28", found=5, sent=0, final_confirmed=True,
                                       batch={"name": "盤前定案", "final": True}),
                      final={"session": "2026-12-01", "mode": "final", "sent": 0, "at": "x"}),
    "both_err": dict(_BASE, scan={"error": True}, final={"error": True}),
    # 08:20 沒完成、08:55 備援已完成（final_confirmed="fallback"）：備援檔數只能取自備援摘要
    "fb_done_ferr": dict(_BASE, scan=dict(_FUN, date="2026-12-02 08:36", data_date="2026-12-01", found=5, sent=0, final_confirmed="fallback",
                                          batch={"name": "盤前定案", "final": True}), final={"error": True}),
    "scan_err_fb2": dict(_BASE, scan={"error": True}, final={"session": "2026-12-02", "mode": "fallback", "sent": 2, "at": "x"}),
    "fb_done_ok": dict(_BASE, scan=dict(_FUN, date="2026-12-02 08:36", data_date="2026-12-01", found=5, sent=0, final_confirmed="fallback",
                                        batch={"name": "盤前定案", "final": True}),
                       final={"session": "2026-12-02", "mode": "fallback", "sent": 2, "at": "x"}),
    "same_day_final3_ferr": dict(_BASE, scan=dict(_FUN, date="2026-12-02 08:36", data_date="2026-12-01", found=5, sent=3,
                                                  batch={"name": "盤前定案", "final": True}), final={"error": True}),
    "none": dict(_BASE, scan={"none": True}, risk={}),
}

JS = r"""
const { chromium } = require('playwright');
(async () => {
  const [base, scJson] = process.argv.slice(2);
  const SC = JSON.parse(scJson), out = {};
  const b = await chromium.launch();
  const ctx = await b.newContext({ viewport: { width: 1280, height: 900 } });
  const open = async (first) => {
    const p = await ctx.newPage(); const st = { body: JSON.stringify(SC[first]), n: 0, active: 0, maxActive: 0, delay: 0 };
    await p.clock.install();
    await p.route('**/api/me', r => r.fulfill({ contentType: 'application/json', body: JSON.stringify({ login_enabled: true, user: null }) }));
    await p.route('**/api/public/pulse', r => r.fulfill({ contentType: 'application/json', body: '{}' }));
    await p.route('**/api/public/summary', async r => {
      st.n++; st.active++; st.maxActive = Math.max(st.maxActive, st.active);
      if (st.delay) await new Promise(res => setTimeout(res, st.delay));
      st.active--; await r.fulfill(st.status ? { status: st.status, body: 'x' } : { contentType: 'application/json', body: st.body }).catch(() => {});   // 回應時才取內容
    });
    await p.goto(base + '/', { waitUntil: 'domcontentloaded' });
    await p.waitForFunction(() => { const e = document.getElementById('lp-scan-date'); return e && !/載入/.test(e.textContent); });
    return [p, st];
  };
  const snap = p => p.evaluate(() => { const t = id => (document.getElementById(id) || {}).textContent || '';
    return { badge: t('lp-batch'), mini: t('lp-mini'), sigk: t('lp-sig-k'), sig: t('lp-sig-n'), sst: t('lp-sig-st'), sent: t('lp-fn-sent'), date: t('lp-scan-date'), note: t('lp-fn-note'), pt: t('lp-sp-pt') }; });
  // 5 分鐘後換成下一份回應，等到 DOM 有變化
  // 換下一份回應：等頁面實際重畫（#login-wall 的 data-rv 遞增）；逾時直接失敗
  const next = async (p, st, key) => { const rv = await p.evaluate(() => +(document.getElementById('login-wall').dataset.rv || 0));
    st.body = JSON.stringify(SC[key]); await p.clock.fastForward(301000);   // 快轉：到期的計時器各觸發一次，不逐格跑動畫（12/27，原本全檔約 5 分鐘）
    await p.waitForFunction(v => +(document.getElementById('login-wall').dataset.rv || 0) > v, rv, { timeout: 8000 }); };

  let [p, st] = await open('old_final_new_fallback'); out.oldNew = await snap(p); await p.close();
  [p, st] = await open('unknown_batch'); out.unknown = await snap(p); await p.close();
  [p, st] = await open('inferred'); out.inferred = await snap(p); await p.close();

  [p, st] = await open('same_day_fallback'); out.sameDay = await snap(p);
  await next(p, st, 'same_day_ferr'); out.sameDayFerr = await snap(p);
  await next(p, st, 'same_day_final3_ferr'); out.sameDayStale = await snap(p); await p.close();
  [p, st] = await open('old_final_new_fallback'); await next(p, st, 'old_final_ferr'); out.oldNewFerr = await snap(p); await p.close();
  [p, st] = await open('pending_0820'); out.pending = await snap(p); await p.close();
  [p, st] = await open('d1_final0'); await next(p, st, 'both_err'); out.bothErr = await snap(p); await p.close();
  [p, st] = await open('pending_0820'); await next(p, st, 'fb_done_ferr'); out.fbFerr = await snap(p);
  await next(p, st, 'fb_done_ok'); out.fbOk = await snap(p); await p.close();
  // 整筆請求失敗（HTTP 500）：用上一份重畫並標示
  [p, st] = await open('d1_final0'); st.status = 500; await next(p, st, 'd1_final0'); out.http500 = await snap(p); await p.close();
  [p, st] = await open('same_day_fallback'); st.status = 500; await next(p, st, 'same_day_fallback'); out.http500fb = await snap(p); await p.close();
  [p, st] = await open('none'); st.status = 500; await next(p, st, 'none'); out.http500none = await snap(p); await p.close();
  // 08:20 尚未完成 → 掃描讀取失敗、但同日備援 2 檔讀到了
  [p, st] = await open('pending_0820'); await next(p, st, 'scan_err_fb2'); out.pendFb = await snap(p); await p.close();
  [p, st] = await open('old0_new2'); await next(p, st, 'old0_ferr'); out.old0Ferr = await snap(p); await p.close();
  [p, st] = await open('pv_final_err'); out.firstFerr = await snap(p); await p.close();
  [p, st] = await open('pv_final'); out.pv = await snap(p);
  await next(p, st, 'pv_final_err'); out.pvErr = await snap(p);
  await next(p, st, 'scan_err_final_null'); out.pvNull = await snap(p); await p.close();

  [p, st] = await open('final3'); out.first = await snap(p);
  await next(p, st, 'scan_err'); out.err = await snap(p);
  await next(p, st, 'none'); out.none = await snap(p);
  // 慢請求：回應要 1.5 秒，期間計時器多次到期也只能有一筆在途
  st.delay = 1500; st.body = JSON.stringify(SC.final3); st.maxActive = 0; const n0 = st.n;
  for (let i = 0; i < 3; i++) { await p.clock.runFor(301000); await p.waitForTimeout(100); }
  out.slowStarted = st.n - n0;                       // 延遲中的請求確實已送出
  await p.waitForTimeout(1800); out.maxActive = st.maxActive;
  // 試算器
  const setv = async (id, v) => { await p.fill(id, v); await p.dispatchEvent(id, 'input'); };
  const calc = async (cap, pin, psl) => { await setv('#lp-c-cap', cap); await setv('#lp-c-in', pin); await setv('#lp-c-sl', psl);
    return { sh: await p.textContent('#lp-c-sh'), bud: await p.textContent('#lp-c-bud'), err: await p.textContent('#lp-c-err') }; };
  out.calc = await calc('200000', '100.01', '100');
  out.calcComma = await calc('200,000', '100.01', '100');
  out.calcBadSep = await calc('2 00,,000', '100.01', '100');
  out.calcHuge = await calc('4503599627370496', '100.01', '100');
  out.calcSmall = await calc('0.50', '100.01', '100');
  out.calcBlank = await calc('', '100', '95');
  out.calcStop = await calc('200000', '100', '100');
  // 頁面移除：在途回應回來後不再更新、也不再發請求
  st.delay = 800; await p.clock.runFor(301000); await p.waitForTimeout(50);
  st.body = JSON.stringify(SC.none); const inflightAtRemove = st.active;   // 在途回應若被套用會畫出「尚無紀錄」
  const wallRef = await p.evaluateHandle(() => document.getElementById('login-wall'));
  await p.evaluate(() => document.getElementById('login-wall').remove());
  await p.waitForTimeout(1200); const before = st.n;
  out.removedInflight = inflightAtRemove;
  out.removedDomDate = await wallRef.evaluate(w => (w.querySelector('#lp-scan-date') || {}).textContent || '');
  await p.clock.runFor(900000); await p.waitForTimeout(300);
  out.afterRemove = st.n - before;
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
    r = _node(JS, server, json.dumps(SC, ensure_ascii=False))
    assert r.returncode == 0, r.stderr[-3000:]
    o = json.loads(r.stdout.strip().splitlines()[-1])
    # 舊的 12/1 定案漏斗＋較新的 12/2 備援 0 檔：頁首與說明以較新的定案為準
    assert "12/2" in o["oldNew"]["mini"] and "正式訊號 0 檔" in o["oldNew"]["mini"].replace(" ", " ")
    assert o["oldNew"]["sig"] == "0" and "備援" in o["oldNew"]["sst"] and "08:55 備援定案" in o["oldNew"]["note"]
    # 未知場次、推定場次：不暗示已知順序
    assert "定案狀態未確認的掃描" in o["unknown"]["mini"] and o["unknown"]["sent"] == "未確認"
    assert "盤後初掃（推定）" in o["inferred"]["mini"] and o["inferred"]["sent"] == "未確認"
    # 完整批次 → HTTP 200 部分失敗：保留上一份並標示
    assert o["first"]["sig"] == "3" and "正式訊號 3 檔" in o["first"]["mini"]
    assert o["err"]["sig"] == "3" and "上一次讀到" in o["err"]["date"]
    # → 尚無紀錄：不殘留 3 檔；風控設定空的時候沿用上一份
    assert o["none"]["mini"] == "查看掃描摘要" and o["none"]["sig"] == "—" and o["none"]["sent"] == "—" and o["none"]["pt"] == "2%"
    # 同時間只有一筆摘要請求
    assert o["maxActive"] == 1
    # 試算器
    assert o["calc"]["sh"] == "400,000 股" and o["calc"]["err"] == "" and o["calcComma"]["sh"] == "400,000 股"
    assert o["calcBadSep"]["sh"] == "—" and "格式" in o["calcBadSep"]["err"]
    assert o["calcHuge"]["sh"] == "—" and "上限" in o["calcHuge"]["err"]
    assert o["calcSmall"]["bud"] == "0.01 元" and o["calcSmall"]["sh"] == "1 股"
    assert o["calcBlank"]["sh"] == "—" and "帳戶資金" in o["calcBlank"]["err"]
    assert "停損價需低於進場價" in o["calcStop"]["err"]
    assert o["afterRemove"] == 0
    assert o["removedInflight"] == 1 and "尚無掃描紀錄" not in o["removedDomDate"]   # 移除後回來的回應不套用
    # 同日 08:55 備援：正式訊號以備援為準，漏斗保留原掃描數字
    assert o["sameDay"]["sig"] == "2" and "正式訊號 2 檔" in o["sameDay"]["mini"].replace("\u00a0", " ")
    assert "08:55 備援定案為準" in o["sameDay"]["note"] and o["sameDay"]["sent"] == "未完成" and "未完成定案" in o["sameDay"]["badge"]
    # 定案摘要讀取失敗：沿用上一次確認的結果（不倒退成漏斗數字），全部標「上一次讀到」、不替本次下結論
    for k in ("sameDayFerr", "sameDayStale"):
        assert o[k]["sig"] == "2" and "未完成定案" in o[k]["badge"] and o[k]["sent"] == "未完成", k
        assert "上一次讀到" in o[k]["mini"] and "上一次讀到" in o[k]["note"] and "以 08:55 備援定案為準" not in o[k]["note"], k
    assert o["oldNewFerr"]["sig"] == "0" and "12/2" in o["oldNewFerr"]["mini"] and "上一次讀到" in o["oldNewFerr"]["mini"]
    assert "12/1 盤前定案" in o["oldNewFerr"]["note"] and "本次" not in o["oldNewFerr"]["note"]
    # 08:20 綜合定案尚未完成：不宣稱已定案；最近一次已完成的定案另外標日期
    pd = o["pending"]
    assert pd["sigk"] == "本批初步候選" and pd["sig"] == "5" and "定案尚未完成" in pd["badge"] and pd["sent"] == "尚未完成"
    assert "12/1" in pd["mini"] and "正式訊號 3 檔" in pd["mini"].replace("\u00a0", " ") and "正式訊號 0" not in pd["note"]
    # 掃描與定案都讀取失敗：沿用的舊漏斗標「上一次讀到」，不稱「本次」
    be = o["bothErr"]
    assert "本次" not in be["note"] and "12/1 盤前定案" in be["note"] and "上一次讀到的盤前定案（12/1）" in be["mini"]
    # 08:55 備援已完成但備援摘要讀不到：不拿這批的 0 充數
    ff = o["fbFerr"]
    assert ff["sig"] == "5" and ff["sigk"] == "本批初步候選" and "備援結果暫時讀不到" in ff["badge"] and "正式訊號 0" not in ff["mini"]
    fo = o["fbOk"]
    assert fo["sig"] == "2" and "未完成定案" in fo["badge"] and fo["sent"] == "未完成" and "08:55 備援定案為準" in fo["note"]
    # HTTP 500：沿用上一份並標示，不稱本次／最近一次
    h5 = o["http500"]
    assert "本次" not in h5["note"] and "上一次讀到" in h5["mini"] and "上一次讀到" in h5["date"]
    h5f = o["http500fb"]
    assert "最近一次盤前定案" not in h5f["note"] and "上一次讀到的盤前定案" in h5f["note"] and "上一次讀到" in h5f["mini"]
    hn = o["http500none"]   # 「尚無紀錄」之後整筆失敗：不再沿用「尚無紀錄／第一次掃描完成後」
    assert "暫時讀不到" in hn["date"] and "尚無掃描紀錄" not in hn["date"] and "第一次掃描完成後" not in hn["note"] and "暫時讀不到" in hn["note"]
    pf = o["pendFb"]
    assert pf["sig"] == "2" and "尚未完成" not in pf["sst"] and "未完成定案" in pf["badge"] and pf["sent"] == "未完成"
    # 12/1 漏斗 0 檔＋12/2 備援 2 檔 → 讀取失敗：0 檔明確歸給 12/1，不寫「本次」
    assert o["old0Ferr"]["sig"] == "2" and "上一次讀到" in o["old0Ferr"]["mini"] and o["old0Ferr"]["sent"] == "0"
    assert "12/2 08:55 備援定案（上一次讀到）" in o["old0Ferr"]["sst"]
    assert "12/1 盤前定案有 5 檔初步候選" in o["old0Ferr"]["note"] and "本次" not in o["old0Ferr"]["note"]
    # 第一次載入定案就讀取失敗：照實說讀不到
    assert "摘要暫時讀不到" in o["firstFerr"]["note"]
    # 定案讀取失敗：沿用並標示；之後成功讀到 null：不再顯示舊定案
    assert "正式訊號 0 檔" in o["pv"]["mini"].replace("\u00a0", " ") and "上一次" not in o["pv"]["mini"]
    assert "上一次讀到" in o["pvErr"]["mini"] and "上一次讀到" in o["pvErr"]["note"]
    assert "盤前定案（12/2" not in o["pvNull"]["mini"] and "備援定案" not in o["pvNull"]["note"]
    assert o["slowStarted"] >= 1
