"""12/31 操作流程：分享點得到、返回回到原位置、個股兩份資料同時抓、移除可復原、提醒不重複送、條件寫進網址、斷線提示。
在真的瀏覽器裡用攔截的假資料操作，不連外部。"""
import json
import re
from pathlib import Path

import pytest

from tests.test_landing_browser import _have_playwright, _node
from tests.test_ui_audit_1220_browser import server  # noqa: F401

JS = r"""
const {chromium}=require('playwright');(async()=>{const b=await chromium.launch(),p=await b.newPage({viewport:{width:390,height:844},isMobile:true,hasTouch:true}),o={err:[]};
p.on('pageerror',e=>o.err.push(String(e).slice(0,160)));
const n={};let wl=[...'ABCDEFGHJKLM'].map((x,i)=>({code:String(9001+i),name:'測試股'+x,market:'TSE'}));
const rows=wl.map((x,i)=>({code:x.code,name:x.name,mk:'TSE',sector:'測試業',yoy:i*5,score:50+i,period:'2026-11'}));
const J=(r,d,s=200)=>r.fulfill({status:s,contentType:'application/json',body:JSON.stringify(d)});
await p.route('**/*',async r=>{const u=new URL(r.request().url()),m=r.request().method(),k=m+' '+u.pathname;if(u.hostname!=='127.0.0.1')return r.abort();n[k]=(n[k]||0)+1;
 if(u.pathname==='/api/me')return J(r,{login_enabled:true,user:{name:'測試',email:'t@example.com'}});
 if(u.pathname==='/api/my/watchlist'){if(m!=='GET')return J(r,{ok:true});return J(r,{ok:true,grp:'自選股',groups:[{name:'自選股',count:wl.length}],items:wl});}
 if(u.pathname==='/api/my/alerts'){if(m==='PUT'){await new Promise(z=>setTimeout(z,300));return J(r,{ok:true});}return J(r,{ok:true,items:[]});}
 if(u.pathname==='/api/fundamentals_radar')return J(r,{ok:true,count:rows.length,rows});
 return r.continue();});
const wt=t=>p.waitForTimeout(t),pos=()=>p.evaluate(()=>document.getElementById('content').scrollTop+scrollY);
await p.goto(process.argv[2]);await wt(1500);
/* 返回位置：同一頁撐高後捲下去，換頁再返回 */
await p.evaluate(()=>{const s=document.createElement('style');s.textContent='#page-method{min-height:4000px}';document.head.appendChild(s);go('method');const c=document.getElementById('content');if(c.scrollHeight-c.clientHeight>50)c.scrollTop=900;else scrollTo(0,900);});await wt(100);
await p.evaluate(()=>go('settings'));await wt(200);o.top=await pos();await p.goBack();await wt(400);o.back=await pos();o.pg=await p.evaluate(()=>_curPage);
/* 分享選單每一個按鈕中間點到的都是自己 */
o.z=await p.evaluate(()=>{const f=(s,h)=>{const d=document.createElement('div');d.innerHTML=h;document.querySelector('#page-instrument').appendChild(d);const v=+getComputedStyle(d.querySelector(s)).zIndex;d.remove();return v;};return [f('.r-mn','<div class="r-act open"><span class="r-mn">x</span></div>'),f('.r-stick','<div class="r-stick">x</div>')];});
/* 個股：兩份資料同時送出 */
o.pre=await p.evaluate(async()=>{const L=[],f=window.fetch;window.fetch=(u,i)=>{if(/instruments|timeline/.test(u)){L.push(String(u));return new Promise(()=>{});}return f(u,i);};goToInstrument('9001');await new Promise(r=>setTimeout(r,900));window.fetch=f;return L;});
o.hash=await p.evaluate(()=>location.hash);
/* 雷達：條件寫進網址，重新整理後還在；按鈕寫檔數 */
await p.evaluate(()=>go('radar'));await wt(900);
await p.evaluate(()=>{document.querySelector('#f7-tools .rd-adv').open=true;const i=document.querySelector('[data-cf=yoy]');i.value='30';i.dispatchEvent(new Event('input',{bubbles:true}));});await wt(400);
o.go=await p.evaluate(()=>[document.querySelector('.rd-go').textContent,document.querySelector('.rd-go').offsetHeight,location.hash]);
await p.evaluate(()=>document.querySelector('.rd-go').click());o.closed=await p.evaluate(()=>!document.querySelector('.rd-adv').open);
await p.reload();await wt(1800);o.kept=await p.evaluate(()=>[document.querySelector('[data-cf=yoy]').value,f7Filt().length]);
/* 復原與提醒 */
await p.evaluate(()=>go('watchlist'));await wt(900);n['POST /api/my/watchlist']=0;
await p.evaluate(()=>{mwRemove('9003')});await wt(300);const B=p.locator('.toast button');o.undo=[await B.textContent(),(await B.boundingBox()).height];await B.click();await wt(400);o.re=n['POST /api/my/watchlist'];
await p.evaluate(()=>mwAlertOpen('9001','測試股A',100));await wt(300);await p.evaluate(()=>{document.getElementById('am-target').value='120';const s=document.getElementById('am-save');s.click();s.click();s.click();});await wt(700);o.put=n['PUT /api/my/alerts'];
/* 檢視切換：資料還沒到就先換選中；失敗回到原本 */
o.seg=await p.evaluate(async()=>{const f=window.fetch,V=Object.keys(MW_VIEWS),a=_mw.view,to=V.find(v=>v!==a);window.fetch=(u,i)=>/my\/watchlist/.test(u)?new Promise(r=>setTimeout(()=>r(new Response('{}',{status:503,headers:{'Content-Type':'application/json'}})),200)):f(u,i);
 const w=mwView(to),mid=document.querySelector('.mw-segs .mw-seg.on').getAttribute('onclick').includes(to);await w;window.fetch=f;return [mid,_mw.view===a,!!_mw.data];});
await p.evaluate(()=>dispatchEvent(new Event('offline')));o.off=await p.evaluate(()=>{const e=document.getElementById('net-warn');return !!e&&!e.hidden;});
console.log(JSON.stringify(o));await b.close();})().catch(e=>{console.error(e);process.exit(1);});
"""


@pytest.fixture(scope="module")
def flow(server):  # noqa: F811
    if not _have_playwright():
        pytest.skip("沒有 Playwright")
    r = _node(JS, server)
    assert r.returncode == 0, r.stderr[-1500:]
    return json.loads(r.stdout.strip().splitlines()[-1])


def test_back_returns_to_where_the_reader_was(flow):
    assert flow["top"] == 0 and flow["pg"] == "method" and abs(flow["back"] - 900) <= 3, flow


def test_share_menu_sits_above_the_stock_tabs(flow):
    assert flow["z"][0] > flow["z"][1], flow["z"]


def test_stock_and_timeline_are_requested_together(flow):
    assert len(flow["pre"]) == 2 and flow["hash"] == "#instrument/9001", flow


def test_radar_conditions_survive_reload(flow):
    text, h, hsh = flow["go"]
    assert text == "看 6 檔" and h >= 44 and "y=30" in hsh and flow["closed"]
    assert flow["kept"] == ["30", 6], flow["kept"]


def test_undo_and_single_alert_request(flow):
    assert flow["undo"][0] == "復原" and flow["undo"][1] >= 44 and flow["re"] == 1 and flow["put"] == 1, flow


def test_view_switch_answers_at_once_and_falls_back(flow):
    assert flow["seg"] == [True, True, True] and flow["off"] and not flow["err"], flow


def test_no_message_asks_the_reader_to_reload_by_hand():
    for f in (Path(__file__).parent.parent / "templates" / "dashboard").glob("*.js"):
        assert not re.search("稍後重新整理", f.read_text(encoding="utf-8")), f.name


__all__ = [n for n in dir() if n.startswith("test_") or n == "flow"]
