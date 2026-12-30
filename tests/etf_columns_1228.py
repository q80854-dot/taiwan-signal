"""2026-12-28 ETF 專區的官方淨值、折溢價、費用率、配息（templates/dashboard/47-etf.js）：
剛上線還沒有資料、只拿到一部分、資料齊全三種情況，各尺寸都不重疊、不出界；每一欄寫資料期，缺的照市場寫明，不補值、不換算殖利率。
官方欄位由 etf_official 的正式程式產生，數字與名稱都是虛構。檔名不以 test_ 開頭：由 tests/test_radar_1220_browser.py 匯入執行。"""
import copy
import json
import time

import pytest

from tests.market_pages_1228 import _SCAN
from tests.test_landing_browser import _have_playwright, _node
from tests.test_ui_audit_1220_browser import server  # noqa: F401  （共用同一個測試伺服器）

pytestmark = pytest.mark.skipif(not _have_playwright(), reason="需要 node＋playwright")
SIZES = [(320, 640), (390, 844), (768, 954), (820, 1048), (1024, 1240), (1440, 900)]
DAY = "2026-12-28"


def _items():
    cats = ["tw", "foreign", "bond"]
    return [{"code": f"00{900 + i}", "name": f"測試 ETF {i}" + (" 名稱比較長的那一檔" if i == 3 else ""), "cat": cats[i % 3], "kind": "測試", "index": "測試指數", "price": 20 + i,
             "change_pct": round(3 - i * .3, 2), "value": 9e9 / (i + 1), "volume_lots": 1000, "size": 1e11 / (i + 1) if i % 4 != 3 else None, "quote_date": DAY,
             "market": "OTC" if i % 4 == 3 else "TSE", "listed": "2020-01-01", "fx": i == 5, "ex_date": None, "ex_cash": None} for i in range(16)]


def states():
    """用正式的 etf_official.info()／attach() 產生三種狀態。"""
    import etf_official as eo
    now, it = time.time(), _items()
    codes = [r["code"] for r in it]
    nav = {c: {"id": f"{i:08d}", "ccy": "USD" if i == 5 else "TWD", "d": "2026-12-24" if i % 3 == 1 else DAY, "nav": round((20 + i) * (1.004 if i % 2 else .996), 2),
               "close": None if i == 6 else 20.0 + i, "split": "2026-12-15" if i == 4 else None} for i, c in enumerate(codes) if i not in (7, 9)}
    ids = {c: v["id"] for c, v in nav.items()}
    one = lambda x: {"at": now, "t": now, "err": None, **x}
    fee = lambda y: one({"period": "2026-11", "items": {c: {"row": ["2026-10" if i == 2 else "2026-11", .036, .01, .02, .003, .003], "y": .43 if y and i != 8 else None} for i, c in enumerate(codes) if c in nav}})
    div = lambda a: one({"period": "2026-11", "from": a, "to": "2026-11", "months": [], "unmapped": [], "items": {codes[0]: {"ex": ["2026-11-18", .5, "TWD", None], "n": 1, "sum": .5, "ccy": "TWD", "first": "2026-11-18"},
                                                                                                                        codes[4]: {"ex": ["2026-11-20", .7, "TWD", None], "n": 1, "sum": .7, "ccy": "TWD", "first": "2026-11-20"}}})
    n = one({"items": nav, "ids": ids, "period": DAY})
    old, st, out = dict(eo._mem), dict(eo._state), {}
    try:
        eo._state.update(loaded=True, tried=now)
        for k, m in {"empty": {}, "first": {"nav": n, "fee": fee(False)}, "month": {"nav": n, "fee": fee(False), "div": div("2026-11")}, "full": {"nav": {**n, "err": "HTTP 500"}, "fee": fee(True), "div": div("2025-12")}}.items():
            eo._mem.clear()
            eo._mem.update(m)
            rows = copy.deepcopy(it)
            eo.attach(rows)
            out[k] = {"items": rows, "cats": {"tw": "國內股票", "foreign": "國外股票", "bond": "債券"}, "official": json.loads(json.dumps(eo.info())), "info_date": DAY, "info_stale": False, "info_pending": False, "ex_missing": []}
    finally:
        eo._mem.clear()
        eo._mem.update(old)
        eo._state.clear()
        eo._state.update(st)
    out["down"] = {**out["empty"], "items": it, "official": None}
    return out


JS = r"""
const { chromium } = require('playwright'), fs = require('fs');
(async () => {
  const [base, file, sizes] = process.argv.slice(2), F = JSON.parse(fs.readFileSync(file, 'utf8')), b = await chromium.launch(), out = { scan: {} }, errs = [];
  __SCAN__
  for (const v of Object.keys(F)) for (const [w, h] of JSON.parse(sizes)) { if (!['first', 'full'].includes(v) && w !== 820) continue;
    const c = await b.newContext({ viewport: { width: w, height: h }, hasTouch: w < 1200, isMobile: w < 768, reducedMotion: 'reduce' }), p = await c.newPage(); p.on('pageerror', e => errs.push(v + w + e)); await p.clock.setFixedTime(new Date('2026-12-28T07:00:00Z'));
    await p.route(/fonts\.(googleapis|gstatic)\.com/, r => r.abort());
    await p.route('**/api/**', r => { const u = new URL(r.request().url()).pathname, J = (x, s = 200) => r.fulfill({ status: s, contentType: 'application/json', body: JSON.stringify(x) }); return u === '/api/me' ? J({ login_enabled: true, user: { name: '測試會員', email: 'm@example.invalid' } }) : u === '/api/etf' ? J(F[v]) : J({ ok: false }, 503); });
    await p.goto(base + '/', { waitUntil: 'domcontentloaded' }); await p.waitForFunction(() => typeof etfLoad === 'function'); await p.evaluate(() => go('etf')); await p.waitForSelector('.etf-t'); await p.waitForTimeout(200);
    for (const k of w < 768 ? await p.evaluate(() => [...document.querySelectorAll('#etf-k option')].map(o => o.value)) : ['value']) { await p.evaluate(k => etfSort2(k), k); await p.waitForTimeout(40); out.scan[`${v} ${w} ${k}`] = await p.evaluate(scan); }
    if (w === 820) out[v] = await p.evaluate(() => ({ head: [...document.querySelectorAll('.etf-t thead th')].map(e => e.innerText.replace(/\s+/g, ' ').trim()), foot: document.getElementById('etf-b').innerText, sub: document.getElementById('etf-m').innerText,
      rows: Object.fromEntries([...document.querySelectorAll('.etf-t tbody tr')].map(r => [r.querySelector('small').textContent.slice(0, 5), Object.fromEntries([...r.cells].map(c => [c.className.split(' ')[0], c.innerText.replace(/\s+/g, ' ').trim()]))])),
      tip: [...document.querySelectorAll('.etf-t tbody td [title]')].map(e => e.title), link: [...document.querySelectorAll('#etf-b .mp-no a')].map(a => a.href), css: [...document.querySelectorAll('td.etf-nav small')].some(e => /up|down/.test(e.className)) }));
    await c.close(); }
  out.errs = errs; await b.close(); console.log(JSON.stringify(out));
})().catch(e => { console.error(e); process.exit(1); });
"""


@pytest.fixture(scope="module")
def etf_m(server, tmp_path_factory):  # noqa: F811
    f = tmp_path_factory.mktemp("etf") / "f.json"
    f.write_text(json.dumps(states(), ensure_ascii=False), encoding="utf-8")
    r = _node(JS.replace("__SCAN__", _SCAN), server, str(f), json.dumps(SIZES), timeout=170)
    assert r.returncode == 0, r.stderr[-3000:]
    return json.loads(r.stdout.strip().splitlines()[-1])


def test_etf_official_columns_fit_every_size(etf_m):
    assert etf_m["errs"] == [] and len(etf_m["scan"]) > 20
    bad = {k: v for k, v in etf_m["scan"].items() if v["bad"] or v["sw"] > 0 or v["dw"] > 0}
    assert not bad, json.dumps(bad, ensure_ascii=False)


def test_etf_first_day_without_history_says_so(etf_m):
    e, f, d = etf_m["empty"], etf_m["first"], etf_m["down"]
    assert len(e["head"]) == len(d["head"]) and not [h for h in e["head"] if "淨值" in h or "費用率" in h or "配息" in h]
    assert "淨值與折溢價、費用率、配息的官方資料還沒有取得" in e["foot"]
    assert "本次無法讀取，稍後會自動再試" in d["foot"]                                   # 無法讀取和還沒取得，說法不同
    assert [h for h in f["head"] if "淨值" in h] == ["淨值 折溢價 12/28"] and [h for h in f["head"] if "費用率" in h] == ["費用率 2026/11 單月"]
    assert "配息的官方資料還沒有取得" in f["foot"] and not [h for h in f["head"] if "配息" in h]


def test_etf_each_value_has_its_own_date_and_reason(etf_m):
    r = etf_m["month"]["rows"]
    assert r["00900"]["etf-nav"] == "19.92 溢價 0.40%" and r["00901"]["etf-nav"] == "21.08 折價 0.38% 12/24"         # 淨值日和多數不同就寫在自己那一列
    assert r["00905"]["etf-nav"].startswith("25.10 USD 折溢價 —") and r["00906"]["etf-nav"].endswith("折溢價 —") and r["00907"]["etf-nav"] == "—"
    assert r["00902"]["etf-fee_12m_pct"] == "0.036% 2026/10" and r["00900"]["etf-fee_12m_pct"] == "0.036%"
    assert r["00900"]["etf-div_sum"] == "0.50 元 1 次" and r["00901"]["etf-div_sum"] == "沒有配息" and r["00904"]["etf-div_sum"] == "—" and r["00907"]["etf-div_sum"] == "—"
    assert any("分割或合併" in t for t in etf_m["month"]["tip"]) and any("不是新臺幣計價" in t for t in etf_m["month"]["tip"])
    assert etf_m["month"]["css"] is False and "是 12/28 收盤" in etf_m["month"]["sub"]


def test_etf_foot_names_gaps_stale_period_and_licence(etf_m):
    m, f = etf_m["month"], etf_m["full"]
    assert "淨值缺上市 1 檔、上櫃 1 檔" in m["foot"] and "不換算殖利率" in m["foot"] and [h for h in m["head"] if "配息" in h] == ["配息 2026/11 當月"]
    assert [h for h in f["head"] if "費用率" in h] == ["費用率 12 個月 到 2026/11"] and [h for h in f["head"] if "配息" in h] == ["配息 2025/12 ～2026/11"]
    assert f["rows"]["00900"]["etf-fee_12m_pct"] == "0.43%" and f["rows"]["00908"]["etf-fee_12m_pct"] == "—"      # 沒滿 12 個月不拿單月混進來
    assert "淨值這次沒有更新，沿用 12/28 的資料" in f["foot"] and "沿用" not in m["foot"].split("官方檔案沒有收錄")[0].split("規模估算")[1]
    for x in (m, f):
        assert "政府資料開放授權條款第 1 版" in x["foot"] and x["link"] == ["https://data.gov.tw/license"] and "殖利率" not in " ".join(x["head"])


__all__ = ["etf_m"] + [k for k in dir() if k.startswith("test_")]
