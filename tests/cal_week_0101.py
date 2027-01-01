"""2027-01-01：整週檢視、加入行事曆、台美對照——用瀏覽器實際操作。由 tests/test_ui_audit_1220_browser.py 匯入。"""
import json
import pathlib

import pytest

import calendar_ics as ci
from tests.test_landing_browser import _node
from tests.test_cal_macro_0101 import _tu

ROOT = pathlib.Path(__file__).resolve().parents[1]
HTML = ROOT / "templates" / "dashboard.html"
__all__ = ["test_reminder_is_right_in_every_timezone", "test_slow_old_answer_and_old_week", "test_week_ics_and_tw_us"]

CASE = r"""
const {chromium}=require('playwright'),fs=require('fs');const [html,ff]=process.argv.slice(2),F=JSON.parse(fs.readFileSync(ff)),H=fs.readFileSync(html,'utf8');
(async()=>{const b=await chromium.launch();const R={};
await Promise.all([[390,844],[820,1048],[1440,900]].map(async([w,h])=>{const c=await b.newContext({viewport:{width:w,height:h},hasTouch:w<1100,isMobile:w<768,reducedMotion:'reduce'}),p=await c.newPage(),o=R[w]={errs:[],ask:[]};let fail=0;p.on('pageerror',e=>o.errs.push(String(e)));
 await p.clock.setFixedTime(new Date('2026-12-28T06:32:00Z'));
 await p.route('**/*',r=>{const U=new URL(r.request().url()),u=U.pathname,J=(x,s=200)=>r.fulfill({status:s,contentType:'application/json',body:JSON.stringify(x)});if(u==='/')return r.fulfill({contentType:'text/html; charset=utf-8',body:H});if(!u.startsWith('/api/'))return r.fulfill({status:404,body:''});
  if(u==='/api/me')return J({login_enabled:true,user:{id:1,name:'測試會員',email:'a@example.com',status:'approved',is_admin:false}});
  if(u==='/api/calendar/feed'){const a=U.searchParams.get('from'),z=U.searchParams.get('to');return J({...F.feed,from:a,to:z,events:F.feed.events.filter(e=>e.date>=a&&e.date<=z)})}
  if(u==='/api/calendar/event.ics'){o.ask.push(U.search);return fail?J({error:'load_pending'},503):J(F.info[U.searchParams.get('id')]||{},F.info[U.searchParams.get('id')]?200:404)}
  if(u==='/api/macro')return J(F.macro);if(u==='/api/calendar/history')return J({error:'x'},404);if(u==='/api/my/feed')return J({error:'x'},503);return J({})});
 await p.goto('http://127.0.0.1:9/');await p.waitForFunction(()=>typeof _meLoaded!=='undefined'&&_meLoaded&&typeof c7Load==='function');
 await p.evaluate(()=>go('calendar'));await p.waitForFunction(()=>_cx.M&&!_cx.busy);
 const ids=()=>p.evaluate(()=>[...new Set([...document.querySelectorAll('#c7 [data-cx=ev],#cx-main [data-cx=ev]')].map(e=>e.dataset.id).filter(Boolean))].length);
 o.btn=await p.evaluate(()=>{const b=document.querySelector('.cx-wx'),r=b.getBoundingClientRect();return [b.textContent,b.getAttribute('aria-expanded'),Math.round(r.height)]});
 const n0=await ids();await p.click('.cx-wx');await p.waitForTimeout(80);
 o.open=await p.evaluate(()=>[document.querySelector('.cx-wx').textContent,document.querySelector('.cx-wx').getAttribute('aria-expanded'),document.activeElement.classList.contains('cx-wx')]);
 o.more=(await ids())-n0;o.cols=await p.evaluate(()=>document.querySelectorAll('.cx-wk .cx-wc').length);o.over=await p.evaluate(()=>document.documentElement.scrollWidth-innerWidth);
 await p.click('.cx-wx');await p.waitForTimeout(80);o.close=await p.evaluate(()=>document.querySelector('.cx-wx').getAttribute('aria-expanded'));
 await p.evaluate(()=>{_cx.sel='2026-12-28';cxDraw()});
 await p.click('#cx-main [data-cx=ev][data-id*="景氣"]');await p.waitForTimeout(80);await p.locator('[data-cx=ics]').first().click();await p.waitForSelector('.cx-ib');
 o.sheet=await p.evaluate(()=>{const D=document.getElementById('ts-dlg'),A=[...D.querySelectorAll('.cx-ib a')];return {text:D.innerText,href:A.map(a=>a.getAttribute('href')),small:[...D.querySelectorAll('button,a')].filter(x=>x.getBoundingClientRect().height<43.5).map(x=>x.textContent)}});
 const dl=()=>p.evaluate(()=>[...document.querySelectorAll('#ts-dlg .cx-ib a')].map(a=>a.getAttribute('href')));o.cal={};
 for(const [k,n] of [['google','Google'],['samsung','三星'],['android','其他 Android 手機'],['file','Outlook 或其他'],['apple','Apple']]){await p.locator('#ts-dlg .ts-chips button',{hasText:n}).first().click();o.cal[k]=[await dl(),await p.evaluate(()=>document.querySelector('#ts-dlg').innerText),await p.evaluate(()=>document.activeElement.getAttribute('aria-pressed')),await p.evaluate(()=>{const x=document.querySelector('#ts-dlg .ts-db');return x.scrollWidth-x.clientWidth})];}
 await p.locator('#ts-dlg button',{hasText:'開始時'}).click();o.al=[(await dl())[0],await p.evaluate(()=>document.getElementById('cx-ring').textContent)];o.keep=await p.evaluate(()=>[localStorage.getItem('cxCal'),cxCalDef()]);
 o.ua=await p.evaluate(()=>{localStorage.removeItem('cxCal');const A='Mozilla/5.0 (Linux; Android 15; ',T={iphone:'Mozilla/5.0 (iPhone; CPU iPhone OS 26_0 like Mac OS X) AppleWebKit/605.1.15 Version/26.0 Mobile/15E148 Safari/604.1',iphoneChrome:'Mozilla/5.0 (iPhone; CPU iPhone OS 26_0 like Mac OS X) AppleWebKit/605.1.15 CriOS/140.0 Mobile/15E148 Safari/604.1',iphoneLine:'Mozilla/5.0 (iPhone; CPU iPhone OS 26_0 like Mac OS X) AppleWebKit/605.1.15 Mobile/15E148 Safari Line/15.0',ipad:'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 Version/26.0 Safari/605.1.15',galaxy:A+'SM-S931B) AppleWebKit/537.36 SamsungBrowser/28.0 Chrome/130.0 Mobile Safari/537.36',galaxyChrome:A+'SM-S931B) AppleWebKit/537.36 Chrome/140.0 Mobile Safari/537.36',pixel:A+'Pixel 9) AppleWebKit/537.36 Chrome/140.0 Mobile Safari/537.36',xiaomi:A+'24129PN74G) AppleWebKit/537.36 Chrome/140.0 Mobile Safari/537.36',windows:'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/140.0 Safari/537.36'},r={};for(const k in T){Object.defineProperty(navigator,'userAgent',{configurable:true,get:()=>T[k]});r[k]=[cxCalDef(),cxNoSaf()];}delete navigator.userAgent;return r;});
 await p.evaluate(()=>tsSheetClose());fail=1;await p.evaluate(()=>cxIcs(_cx.M.events?.[0]?.id||'x'));await p.waitForTimeout(150);o.bad=await p.evaluate(()=>{const D=document.getElementById('ts-dlg');return [D&&D.offsetParent!==null?D.innerText:'',document.querySelectorAll('#ts-dlg .cx-ib a').length]});await p.evaluate(()=>tsSheetClose());await p.waitForTimeout(60);
 await p.evaluate(()=>go('market'));await p.evaluate(()=>e6Tab('mac'));await p.waitForSelector('#mac-tu table');await p.waitForSelector('#mac-tuc svg');
 const ln=()=>p.evaluate(()=>[...document.querySelectorAll('#mac-tuc svg path[stroke]')].map(x=>x.getAttribute('d')));
 o.rate=await ln();await p.click('#mac-tu [data-k=tu-cpi]');await p.waitForTimeout(60);o.cpi=await ln();o.press=await p.evaluate(()=>[...document.querySelectorAll('#mac-tu .mac-rg button')].map(x=>x.getAttribute('aria-pressed')));
 o.tu=await p.evaluate(()=>{const t=document.getElementById('mac-tu');return {text:t.innerText,over:t.scrollWidth-t.clientWidth,small:[...t.querySelectorAll('button')].filter(x=>x.getBoundingClientRect().height<(innerWidth<1100?43.5:20)).length}});
 await p.click('#mac-tu td button[data-k=us_cpi_yoy]');await p.waitForTimeout(200);o.dlg=await p.evaluate(()=>!!document.querySelector('[aria-modal=true]'));await c.close();}));
console.log(JSON.stringify(R));await b.close()})().catch(e=>{console.error(e);process.exit(1)});
"""


RACE = r"""
const {chromium}=require('playwright'),fs=require('fs');const [html,ff]=process.argv.slice(2),F=JSON.parse(fs.readFileSync(ff)),H=fs.readFileSync(html,'utf8');
(async()=>{const b=await chromium.launch(),p=await (await b.newContext({viewport:{width:1440,height:900}})).newPage(),ask=[],errs=[];p.on('pageerror',e=>errs.push(String(e)));
 await p.clock.install({time:new Date('2026-12-28T06:32:00Z')});
 await p.route('**/*',r=>{const U=new URL(r.request().url()),u=U.pathname,J=(x,s=200)=>r.fulfill({status:s,contentType:'application/json',body:JSON.stringify(x)});if(u==='/')return r.fulfill({contentType:'text/html; charset=utf-8',body:H});if(!u.startsWith('/api/'))return r.fulfill({status:404,body:''});
  if(u==='/api/me')return J({login_enabled:true,user:{id:1,name:'測試會員',email:'a@example.com',status:'approved',is_admin:false}});
  if(u==='/api/calendar/feed'){const a=U.searchParams.get('from'),z=U.searchParams.get('to');ask.push([a,z]);return J({...F.feed,from:a,to:z,events:F.feed.events.filter(e=>e.date>=a&&e.date<=z)})}
  if(u==='/api/my/feed')return J({error:'x'},503);return J({})});
 await p.goto('http://127.0.0.1:9/');await p.waitForFunction(()=>typeof _meLoaded!=='undefined'&&_meLoaded&&typeof c7Load==='function');
 await p.evaluate(()=>go('calendar'));await p.waitForFunction(()=>_cx.M&&!_cx.busy);
 const race=await p.evaluate(()=>{const d='2026-12-28',B={today:d,from:d,to:d,now:'2026-12-28T14:32:00+08:00',sources:[]},q1=++_cxN,q2=++_cxN;cxPut({...B,events:[{id:'n',date:d,title:'新'}]},q2);cxPut({...B,events:[{id:'o',date:d,title:'舊'}]},q1);return [_cx.D[d].ev.map(e=>e.id),_cx.M.q===q2]});
 await p.evaluate(()=>cxGet(1));await p.waitForFunction(()=>!_cx.busy);
 const n=ask.length;await p.evaluate(()=>cxNav(1));await p.waitForFunction(()=>!_cx.busy);await p.clock.runFor(6*60e3);await p.waitForFunction(()=>!_cx.busy);const m=ask.length;await p.evaluate(()=>cxNav(-1));await p.waitForFunction(()=>!_cx.busy);
 const back=ask.slice(m);console.log(JSON.stringify({race,n,m,back,errs}));await b.close()})().catch(e=>{console.error(e);process.exit(1)});
"""


TZ = r"""
const {chromium}=require('playwright'),fs=require('fs');const [html,ff]=process.argv.slice(2),F=JSON.parse(fs.readFileSync(ff)),H=fs.readFileSync(html,'utf8');
(async()=>{const b=await chromium.launch(),R={};
await Promise.all(['Asia/Taipei','Asia/Tokyo','America/New_York'].map(async z=>{const c=await b.newContext({viewport:{width:390,height:844},hasTouch:true,isMobile:true,timezoneId:z,reducedMotion:'reduce'}),p=await c.newPage(),o=R[z]={errs:[]};p.on('pageerror',e=>o.errs.push(String(e)));
 await p.clock.install({time:new Date('2027-01-09T11:30:00Z')});
 await p.route('**/*',r=>{const U=new URL(r.request().url()),u=U.pathname,J=(x,s=200)=>r.fulfill({status:s,contentType:'application/json',body:JSON.stringify(x)});if(u==='/')return r.fulfill({contentType:'text/html; charset=utf-8',body:H});if(!u.startsWith('/api/'))return r.fulfill({status:404,body:''});
  if(u==='/api/me')return J({login_enabled:true,user:{id:1,name:'測試會員',email:'a@example.com',status:'approved',is_admin:false}});
  if(u==='/api/calendar/feed')return J({today:'2027-01-09',from:U.searchParams.get('from'),to:U.searchParams.get('to'),now:'2027-01-09T19:30:00+08:00',sources:[],events:F.events.filter(e=>e.date>=U.searchParams.get('from')&&e.date<=U.searchParams.get('to'))});
  if(u==='/api/calendar/event.ics'&&U.searchParams.get('info'))return J(F.info[U.searchParams.get('id')]);if(u==='/api/calendar/event.ics'){o.nav=(o.nav||0)+1;return r.fulfill({status:204,body:''})}
  return J({error:'x'},503)});
 await p.goto('http://127.0.0.1:9/');await p.waitForFunction(()=>typeof _meLoaded!=='undefined'&&_meLoaded&&typeof c7Load==='function');await p.evaluate(()=>go('calendar'));await p.waitForFunction(()=>_cx.M&&!_cx.busy);
 const open=async id=>{await p.evaluate(x=>{localStorage.setItem('cxCal','apple');cxIcs(x)},id);await p.waitForSelector('.cx-ib')},st=()=>p.evaluate(()=>[_cxI.on,document.getElementById('cx-ring').textContent,document.querySelector('#ts-dlg .cx-ib a').getAttribute('href')]),pick=t=>p.locator('#ts-dlg .ts-chips button',{hasText:t}).first().click();
 await open('day');o.opt=await p.evaluate(()=>cxAls().map(a=>a[0]));o.day=await st();
 await pick('當天早上');await pick('Google');await pick('三星');o.sam=(await st())[0];await pick('Apple');o.kept=await st();await p.evaluate(()=>tsSheetClose());await p.waitForTimeout(60);
 await open('timed');o.timed=await st();await p.evaluate(()=>{const a=document.querySelector('#ts-dlg .cx-ib a');a.click()});await p.waitForTimeout(60);o.n1=o.nav||0;
 await p.clock.setFixedTime(new Date('2027-01-09T12:05:00Z'));await p.evaluate(()=>document.querySelector('#ts-dlg .cx-ib a').click());await p.waitForTimeout(60);o.late=await st();o.n2=o.nav||0;await p.evaluate(()=>{_cxI.al='m30';cxIcsR(1);cxIcsAl('m30')});o.pick=await st();
 await p.clock.setFixedTime(new Date('2027-01-09T12:31:00Z'));await p.evaluate(()=>{_cxI.w='google';cxIcsR(0);window.__ok=cxIcsGo(1)});o.gone=await p.evaluate(()=>[window.__ok,document.querySelector('#ts-dlg').innerText,document.querySelectorAll('#ts-dlg .cx-ib').length]);await p.evaluate(()=>tsSheetClose());await p.waitForTimeout(60);
 await p.evaluate(()=>{_cx.sel='2027-01-11';cxDraw()});await p.click('#cx-main [data-cx=grp]');await p.waitForTimeout(60);
 o.grp=await p.evaluate(()=>{const B=[...document.querySelectorAll('.cx-gl .cx-gi')];return [B.length,B.every(x=>x.getBoundingClientRect().height>=43.5),document.documentElement.scrollWidth-innerWidth]});await p.click('.cx-gl .cx-gi');await p.waitForSelector('.cx-ib');o.gt=await p.evaluate(()=>_cxI.d.id);
 await c.close();}));console.log(JSON.stringify(R));await b.close()})().catch(e=>{console.error(e);process.exit(1)});
"""


@pytest.mark.browser
def test_reminder_is_right_in_every_timezone(tmp_path):
    """全天的事照手機所在地的時間提醒；有時刻的照台北時間。畫面寫的時間、給的選項與檔案要一致。"""
    from datetime import datetime, timedelta, timezone
    now = datetime(2027, 1, 9, 19, 30, tzinfo=timezone(timedelta(hours=8)))
    E = lambda i, cat, d, t, tm=None, **k: {"id": i, "cat": cat, "date": d, "title": t, "time": tm, "country": "TW", "detail": {}, "source": {"name": "測試來源"}, "imp": 2, **k}
    day, timed = E("day", "hol", "2027-01-10", "測試休市"), E("timed", "macro", "2027-01-09", "測試數據", "20:30")
    conf = [E(f"c{i}", "conf", "2027-01-11", f"測試股{x} 法說會", "14:00", code=f"990{i}", name=f"測試股{x}") for i, x in enumerate("甲乙丙丁")]
    f = tmp_path / "f.json"
    f.write_text(json.dumps({"events": [day, timed, *conf], "info": {e["id"]: ci.info(e, now) for e in [day, timed, *conf]}}, ensure_ascii=False))
    r = _node(TZ, str(HTML), str(f), timeout=100)
    assert r.returncode == 0, r.stderr[-1500:]
    R = json.loads(r.stdout.strip().splitlines()[-1])
    assert {z: o["opt"] for z, o in R.items()} == {"Asia/Taipei": ["eve", "am", "none"], "Asia/Tokyo": ["am", "none"], "America/New_York": ["eve", "morn", "am", "none"]}
    for z, o in R.items():
        assert o["errs"] == [], (z, o["errs"])
        assert "手機所在地的時間" in o["day"][1] and ("2027/1/9" in o["day"][1]) == (o["day"][0] == "eve"), (z, o["day"])
        assert o["sam"] != "am" and o["kept"][0] == "am" and "08:00" in o["kept"][1] and o["kept"][2].endswith("al=am"), (z, "切換行事曆不可改掉原本選的提醒", o["sam"], o["kept"])
        assert o["timed"][0] == "m30" and "20:00 提醒（台北時間）" in o["timed"][1] and o["n1"] == 1, (z, o["timed"], o["n1"])
        assert o["late"][0] == "at" and "已經過了" in o["late"][1] and "20:30" in o["late"][1] and o["n2"] == 1, (z, "過了就不可以送出舊的提醒", o["late"], o["n2"])
        assert o["pick"][0] == "at" and "已經過了" in o["pick"][1], (z, "點到剛過期的提醒要說明，不可以默默換掉", o["pick"])
        assert o["gone"][0] is False and "這個事件已經過了" in o["gone"][1] and o["gone"][2] == 0, (z, "事件過了，任何一種行事曆都不可以再加", o["gone"])
        assert o["grp"][0] == 4 and o["grp"][1] and o["grp"][2] <= 0 and o["gt"] == "c0", (z, o["grp"], o["gt"])


@pytest.mark.browser
def test_slow_old_answer_and_old_week(tmp_path):
    from tests.calendar_timeline_1228 import feed
    f = tmp_path / "f.json"
    f.write_text(json.dumps({"feed": feed()}, ensure_ascii=False))
    r = _node(RACE, str(HTML), str(f), timeout=100)
    assert r.returncode == 0, r.stderr[-1500:]
    d = json.loads(r.stdout.strip().splitlines()[-1])
    assert d["errs"] == [] and d["race"] == [["n"], True], ("先送出、後回來的舊資料不可以蓋掉新的", d)
    assert d["back"] and d["back"][0][0] == "2026-12-28", ("離開超過 5 分鐘再回來：這一週要重新取得", d)


@pytest.mark.browser
def test_week_ics_and_tw_us(tmp_path):
    from tests.calendar_timeline_1228 import events, feed          # 這兩個檔會互相匯入，用到時才取
    f = tmp_path / "f.json"
    f.write_text(json.dumps({"feed": feed(), "macro": {**_tu(), "curve": None, "attribution": [], "at": 1}, "info": {e["id"]: ci.info(e) for e in events()}}, ensure_ascii=False))
    r = _node(CASE, str(HTML), str(f), timeout=100)
    assert r.returncode == 0, r.stderr[-1500:]
    for w, o in json.loads(r.stdout.strip().splitlines()[-1]).items():
        assert o["errs"] == [], (w, o["errs"])
        assert o["btn"][:2] == ["展開整週", "false"] and o["open"] == ["收合整週", "true", True] and o["close"] == "false", (w, o["btn"], o["open"])
        assert int(w) > 1100 or o["btn"][2] >= 44, (w, "觸控高度", o["btn"])
        assert (o["cols"] == 7 if int(w) > 1100 else o["more"] > 0) and o["over"] <= 0, (w, o["more"], o["cols"], o["over"])
        s = o["sheet"]
        assert "台灣 景氣對策信號" in s["text"] and "16:00" in s["text"] and s["small"] == [], (w, s)
        assert s["href"][0].startswith(("https://calendar.google.com/", "/api/calendar/event.ics")), (w, s["href"])
        c = o["cal"]
        assert all(x[2] == "true" and x[3] <= 0 for x in c.values()), (w, "焦點留在選的那一個、不溢出")
        assert len(c["google"][0]) == 1 and c["google"][0][0].startswith("https://calendar.google.com/") and "新增通知" in c["google"][1] and "提醒（台北時間）" not in c["google"][1]
        for k in ("samsung", "android"):
            assert c[k][0][0].startswith("https://calendar.google.com/") and "dl=1" in c[k][0][1] and "al=m30" in c[k][0][1] and "會在 2026/12/28（一） 15:30 提醒" in c[k][1], c[k]
        assert "dl=1" in c["file"][0][0] and "dl=1" not in c["apple"][0][0] and "al=m30" in c["apple"][0][0]
        assert o["al"][0].endswith("al=at") and "16:00 提醒" in o["al"][1] and o["keep"] == ["apple", "apple"], (w, o["al"], o["keep"])
        assert o["ua"] == {"iphone": ["apple", False], "iphoneChrome": ["apple", True], "iphoneLine": ["apple", True], "ipad": ["apple", False],
                           "galaxy": ["samsung", False], "galaxyChrome": ["samsung", False], "pixel": ["google", False],
                           "xiaomi": ["google", False], "windows": ["google", False]}, o["ua"]
        assert o["bad"][1] == 0 and "undefined" not in o["bad"][0], "讀不到就說明，不給會壞掉的按鈕"
        for d in o["rate"]:
            v = [tuple(map(float, x.split())) for x in d.replace("M", "|").replace("L", "|").split("|") if x]
            assert all(a[0] == b[0] or a[1] == b[1] for a, b in zip(v, v[1:])), "利率在兩次會議之間不變：只能有水平與垂直線"
        assert o["cpi"][1].count("M") == 2, "美國缺 10 月：線要斷開"
        assert o["press"].count("true") == 1 and o["tu"]["over"] <= 0 and o["tu"]["small"] == 0 and o["dlg"], (w, o["press"], o["tu"])
        assert "缺的月份斷開" in o["tu"]["text"] and "NaN" not in o["tu"]["text"]
