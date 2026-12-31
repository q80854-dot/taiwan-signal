"""無障礙自動掃描（2027-01-01）：主要頁面逐頁掃，會員與站主、手機深色與桌機淺色都不可有問題。規則在 tests/data/a11y_scan.js。
由 tests/test_ux_devices_1220_browser.py 匯入執行。"""
from pathlib import Path

import pytest

from tests.front_review_0101 import MEMBER, OWNER, _page, browser

SCAN = (Path(__file__).parent / "data" / "a11y_scan.js").read_text(encoding="utf-8").strip()
R = [{"code": str(9001 + i), "name": f"測試股{i + 1}", "sector": "甲業", "mk": "TSE" if i % 2 else "OTC", "period": "11511", "revenue_yi": 5.0 + i, "yoy": 10.0 + i, "mom": 1.0,
      "cum_yoy": 9.0, "pe": 12.0 + i, "pb": 2.0, "yield": 3.0, "yield_anomaly": False, "score": 60, "has_signal": False, "gm": 30.0, "om": 10.0, "eps": 2.0, "cap": 90.0,
      "m20": i % 2, "m60": 1, "h60": 0, "vr": 1.2, "fs": 3, "ts": -2} for i in range(12)]
POS = [{"code": "9001", "name": "測試股1", "sector": "甲業", "direction": "buy", "entry": 100.0, "last": 105.0, "stop": 95.0, "target1": 120.0, "shares": 1000, "days_held": 3, "status": "open",
        "cushion_pct": 9.5, "r_now": 1.0, "pnl_pct": 5.0}]
DAYS = {"TSE": "2026-12-31", "OTC": "2026-12-31"}
MOCKS = {"/api/fundamentals_radar": {"body": {"kind": "all", "count": 12, "rows": R, "generated_at": "2026-12-31 18:00", "valuation_dates": DAYS, "tech_dates": DAYS, "chip_dates": DAYS}},
         "/api/admin/status": {"body": {"required": True, "configured": True, "authed": True}},
         "/api/positions": {"body": {"positions": POS, "count": 1, "generated_at": "2026-12-31 14:00"}}}
MEM = ["overview", "watchlist", "marketoverview", "rank", "etf", "calendar", "radar", "compare", "news", "report", "settings", "guide", "method", "events", "feedback", "instrument"]
OWN = ["positions", "risk", "history", "autopsy", "signals", "perf", "learning", "audit", "backtest", "health", "members", "freshness"]


def _scan(pages, who, w, h, theme):
    return _page("""const S=%r,o=[];await p.setViewportSize({width:%d,height:%d});await p.evaluate(t=>{document.documentElement.dataset.theme=t},%r);
      for(const g of %r){await p.evaluate(x=>go(x),g);await p.waitForTimeout(450);
        await p.evaluate(()=>document.querySelectorAll('.page.on details').forEach(d=>{d.open=true}));await p.waitForTimeout(80);
        for(const x of await p.evaluate('('+S+')(null)'))o.push([g,...x]);}
      return o;""" % (SCAN, w, h, theme, pages), who, MOCKS)["out"]


@browser
@pytest.mark.parametrize("pages,who,w,h,theme", [(MEM, MEMBER, 390, 844, "dark"), (MEM, MEMBER, 1440, 900, "light"), (OWN, OWNER, 390, 844, "light"), (OWN, OWNER, 1440, 900, "dark")],
                         ids=["member-phone-dark", "member-desktop-light", "owner-phone-light", "owner-desktop-dark"])
def test_pages_have_no_accessibility_problems(pages, who, w, h, theme):
    bad = _scan(pages, who, w, h, theme)
    assert not bad, "\n".join(" | ".join(x) for x in bad)


@browser
def test_owner_tools_and_logged_out_page():
    o = _page("""const S=%r,o=[];for(const [t,w] of [['dark',390],['light',1440]]){await p.setViewportSize({width:w,height:900});await p.evaluate(t=>{document.documentElement.dataset.theme=t;go('diag')},t);await p.waitForTimeout(400);
      for(const v of ['ops','crw','sec']){await p.evaluate(v=>dgView(v),v);await p.waitForTimeout(350);await p.evaluate(()=>document.querySelectorAll('.page.on details').forEach(d=>{d.open=true}));
        for(const x of await p.evaluate('('+S+')(null)'))o.push([t,v,...x]);}}return o;""" % SCAN, OWNER, MOCKS)["out"]
    assert not o, "\n".join(" | ".join(x) for x in o)
    k = _page("""await p.evaluate(()=>{go('diag');dgView('sec')});await p.waitForTimeout(400);const b='.sec-sv .dg-hbtn',f=()=>p.evaluate(()=>[document.querySelector('.sec-sv').dataset.fold,document.querySelector('.sec-sv .dg-hbtn').getAttribute('aria-expanded')]);
      await p.focus(b);await p.keyboard.press('Enter');const a=await f();await p.focus('.sec-sv h3');await p.keyboard.press('Enter');return [a,(await f())[0]]""", OWNER, MOCKS)["out"]
    assert k == [["0", "true"], "1"], "鍵盤按「說明」是開說明，按標題才是收合"
    o = _page("await p.waitForSelector('#login-wall');await p.waitForTimeout(600);return p.evaluate('('+%r+')(document.getElementById(\"login-wall\"))')" % SCAN, {"login_enabled": True, "user": None})["out"]
    assert not o, "\n".join(" | ".join(x) for x in o)


@browser
def test_the_scan_really_catches_problems():
    """故意放進每一種問題，確認掃描抓得到（規則寫壞時不會變成永遠通過）。"""
    bad = """<button id="x1"><svg></svg></button><input id="x2"><div id="x3" onclick="1">點</div><img id="x4" src="data:," width="9" height="9"><p id="x5" style="color:#aaa;background:#fff">淡</p>
      <button id="x6">a<a href="#">b</a></button><table id="x7"><tr><td>1</td></tr><tr><td>2</td></tr></table><button id="x8" aria-describedby="nope">好</button><i id="x9">a</i><i id="x9">b</i>
      <button id="x10" tabindex="3">序</button><div aria-hidden="true"><button id="x11">藏</button></div><canvas id="x12"></canvas>
      <input id="x13" aria-label="有名稱" placeholder="淡字" style="background:#fff"><style>#x13::placeholder{color:#ccc!important}</style>"""
    got = _page("""return await p.evaluate(([h,s])=>{const d=document.createElement('div');d.id='xx';d.style.cssText='position:fixed;inset:0;background:#fff;color:#000;z-index:9999';d.innerHTML=h.replace('onclick="1"','role0 onclick="1"');document.body.append(d);
      return eval('('+s+')')(d)},%r);""" % [bad, SCAN], MEMBER)["out"]
    assert {x[0] for x in got} == {"沒有名稱", "只能用滑鼠點", "圖片沒有說明", "圖形沒有說明", "文字對比不足", "提示字對比不足", "可點的包在可點的裡面", "表格沒有標題格", "關聯對象不存在", "編號重複",
                                   "自訂聚焦順序", "隱藏卻可聚焦"}, got


__all__ = [k for k in dir() if k.startswith("test_")]


@browser
def test_feedback_knows_which_page_it_came_from():
    f = "()=>{go('feedback');return window._fbFrom}"
    assert _page("return p.evaluate(%s)" % f, MEMBER)["out"] == "overview", "剛開網站停在總覽"
    assert _page("await p.evaluate(()=>go('news'));return p.evaluate(%s)" % f, MEMBER)["out"] == "news"
