"""1/1 站主截圖：策略學習頁手機版欄位被擠到一字一行；帳號主題晚到時畫布留著舊顏色；連點兩下整頁放大。真的開瀏覽器量。
檔名不以 test_ 開頭：由 tests/test_research_browser.py 匯入執行。"""
import json
from pathlib import Path

import pytest

from tests.test_landing_browser import _have_playwright, _node

HTML = Path(__file__).resolve().parents[1] / "templates" / "dashboard.html"
browser = pytest.mark.skipif(not _have_playwright(), reason="需要 node＋playwright")


def _page(body, theme="light", width=390):
    js = """
const {chromium}=require('playwright');const fs=require('fs');
(async()=>{const b=await chromium.launch();const c=await b.newContext({viewport:{width:%d,height:844},isMobile:%s,hasTouch:true});
 await c.addInitScript(t=>{try{localStorage.setItem('dashTheme',t);localStorage.setItem('dashThemeV3','1')}catch(e){}},%s);
 const p=await c.newPage(),H=fs.readFileSync(process.argv[2],'utf8');
 await p.route('**/*',r=>{const u=new URL(r.request().url());if(u.pathname==='/')return r.fulfill({contentType:'text/html; charset=utf-8',body:H});return r.fulfill({status:u.pathname.startsWith('/api/')?200:404,contentType:'application/json',body:'{}'});});
 await p.goto('http://127.0.0.1:9/');await p.waitForFunction(()=>typeof applyThemeMode==='function');
 const out=await (async()=>{%s})();console.log(JSON.stringify(out));await b.close();})().catch(e=>{console.error(e);process.exit(1)});
""" % (width, "true" if width < 900 else "false", json.dumps(theme), body)
    r = _node(js, str(HTML), timeout=90)
    assert r.returncode == 0, r.stderr[-800:]
    return json.loads(r.stdout.strip().splitlines()[-1])


@browser
def test_numbers_and_dates_stay_on_one_line_in_learning_tables():
    d = _page("""return p.evaluate(()=>{document.querySelectorAll('.page').forEach(x=>x.classList.toggle('on',x.id==='page-learning'));document.getElementById('ad-main').style.display='';
      document.getElementById('page-learning').style.display='block';document.querySelectorAll('.lrn-g').forEach(x=>x.classList.remove('lrn-hide'));
      const f=document.getElementById('factor-ic');f.innerHTML='<div style="overflow-x:auto"><table class="tbl"><thead><tr>'+['因子','ICIR','平均日IC','有效天數','正IC天數','t','FDR p','判定'].map(x=>`<th>${x}</th>`).join('')+'</tr></thead><tbody>'
        +['foreign_5d_lots','breakout_strength_20d'].map(n=>'<tr>'+[n,'-0.208','-0.082','67','39%','-2.2','0.031','樣本不足'].map(x=>`<td>${x}</td>`).join('')+'</tr>').join('')+'</tbody></table></div>';
      document.getElementById('ad-recent').innerHTML='<tr>'+['2026-12-25','測試股A 1000.TW','候選','多','88.6','100','95','追蹤中'].map(x=>`<td>${x}</td>`).join('')+'</tr>';
      const bad=[],r=document.createRange();document.querySelectorAll('#factor-ic td,#ad-recent td').forEach(t=>{r.selectNodeContents(t);if(new Set([...r.getClientRects()].map(x=>Math.round(x.top))).size>1)bad.push(t.textContent)});
      return {bad,wide:document.documentElement.scrollWidth}})""")
    assert d["bad"] == [] and d["wide"] <= 390


@browser
def test_canvas_is_redrawn_when_the_account_theme_arrives_late():
    d = _page("""return p.evaluate(async()=>{const seen=[];window._curPage='radar';window.f7MapDraw=()=>seen.push(document.documentElement.dataset.theme);
      applyThemeMode('dark',true);await new Promise(z=>setTimeout(z,50));applyThemeMode('dark',true);await new Promise(z=>setTimeout(z,50));return seen})""")
    assert d == ["dark"], "換主題要重畫一次；沒有換就不重畫"


@browser
def test_double_tap_does_not_zoom_but_charts_keep_their_own_rule():
    d = _page("""return p.evaluate(()=>{const g=(c)=>{const e=document.createElement('div');e.className=c;document.body.appendChild(e);return getComputedStyle(e).touchAction};
      return [getComputedStyle(document.body).touchAction,g('wk-c'),g('r-kx'),document.querySelector('meta[name=viewport]').content]})""")
    assert d[0] == "manipulation" and d[1] == "manipulation" and d[2] == "pan-y"
    assert "user-scalable" not in d[3] and "maximum-scale" not in d[3], "兩指放大要保留"


__all__ = [n for n in dir() if n.startswith("test_")]
