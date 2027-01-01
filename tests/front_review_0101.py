"""1/1 上線後審查：讀取失敗不可當成沒有、站主頁重新整理不被踢回總覽、上一頁先關視窗、到價提醒不清掉沒看到的設定。
真的開瀏覽器操作。檔名不以 test_ 開頭：由 tests/test_research_browser.py 匯入執行。"""
import json
from pathlib import Path

import pytest

import order_desk as od
from tests.test_landing_browser import _have_playwright, _node
from tests.test_order_desk_1231 import _buy, _ok, _ready, desk, env  # noqa: F401

HTML = Path(__file__).resolve().parents[1] / "templates" / "dashboard.html"
browser = pytest.mark.skipif(not _have_playwright(), reason="需要 node＋playwright")
MEMBER = {"login_enabled": True, "user": {"name": "測試", "email": "a@example.com"}}
OWNER = {"login_enabled": True, "user": {"name": "站主", "email": "o@example.com", "owner": True}}


def _page(body, me=MEMBER, mocks=None, hash_=""):
    """mocks：路徑 → {body, status, ms}；沒有列的 API 一律回空物件。頁面內可用 window.__sent 看送出的寫入。"""
    js = """
const {chromium}=require('playwright');const fs=require('fs');
(async()=>{const b=await chromium.launch();const c=await b.newContext({viewport:{width:390,height:844},isMobile:true,hasTouch:true});
 const p=await c.newPage(),H=fs.readFileSync(process.argv[2],'utf8'),M=%s,ME=%s,sent=[],errs=[];p.on('pageerror',e=>errs.push(String(e)));
 await p.addInitScript(()=>{Object.defineProperty(Navigator.prototype,'onLine',{get:()=>true,configurable:true})});
 await p.route('**/*',async r=>{const q=r.request(),u=new URL(q.url());if(u.pathname==='/')return r.fulfill({contentType:'text/html; charset=utf-8',body:H});
  if(!u.pathname.startsWith('/api/'))return r.fulfill({status:404,body:''});
  if(q.method()!=='GET'){sent.push([q.method(),u.pathname,q.postData()]);await new Promise(z=>setTimeout(z,400));return r.fulfill({contentType:'application/json',body:'{"ok":true}'});}
  const m=M[u.pathname]||(u.pathname==='/api/me'?{body:ME}:{body:{}});if(m.ms)await new Promise(z=>setTimeout(z,m.ms));
  return r.fulfill({status:m.status||200,contentType:m.html?'text/html':'application/json',body:m.html||JSON.stringify(m.body||{})}).catch(()=>{});});
 await p.goto('http://127.0.0.1:9/'+%s);await p.waitForFunction(()=>typeof _meLoaded!=='undefined'&&_meLoaded);
 const out=await (async()=>{%s})();console.log(JSON.stringify({out,sent,errs}));await b.close();})().catch(e=>{console.error(e);process.exit(1)});
""" % (json.dumps(mocks or {}, ensure_ascii=False), json.dumps(me, ensure_ascii=False), json.dumps(hash_), body)
    r = _node(js, str(HTML), timeout=90)
    assert r.returncode == 0, r.stderr[-800:]
    return json.loads(r.stdout.strip().splitlines()[-1])


SLOW_ME = {"/api/me": {"body": OWNER, "ms": 700}}


@browser
def test_owner_page_survives_a_reload():
    d = _page("await p.waitForTimeout(500);return p.evaluate(()=>[window._curPage,location.hash,!!document.querySelector('.toast')])", OWNER, SLOW_ME, "#positions")
    assert d["out"] == ["positions", "#positions", False]
    d = _page("await p.waitForTimeout(500);return p.evaluate(()=>[window._curPage||'overview',location.hash,document.body.innerText.includes('此頁僅限站主使用')])",
              MEMBER, {"/api/me": {"body": MEMBER, "ms": 700}}, "#positions")
    assert d["out"] == ["overview", "#overview", True], "會員開站主頁的連結：提示並留在總覽，網址不留在站主頁"


ALERT = {"code": "9001", "name": "測試股A", "target": 650, "stop": 560}


@browser
def test_price_alert_cannot_be_saved_before_the_old_one_is_read():
    d = _page("""await p.evaluate(()=>mwAlertOpen('9001','測試股A',600));await p.waitForTimeout(300);
      return p.evaluate(async()=>{const s=document.getElementById('am-save'),t=document.getElementById('am-target');const x=[s.disabled,t.disabled];s.click();mwAlertSave();return [...x,document.getElementById('am-cur').textContent]})""",
              mocks={"/api/my/alerts": {"status": 500, "body": {"error": "x"}}})
    assert d["out"][:2] == [True, True] and "暫時無法讀取" in d["out"][2] and "重新讀取" in d["out"][2]
    assert not [x for x in d["sent"] if x[1] == "/api/my/alerts"], "沒讀到原設定就不可送出"
    d = _page("""await p.evaluate(()=>{mwAlertOpen('9001','測試股A',600)});await p.waitForTimeout(200);const a=await p.evaluate(()=>document.getElementById('am-target').disabled);
      await p.waitForTimeout(1200);await p.fill('#am-target','700');await p.waitForTimeout(600);const v=await p.inputValue('#am-target'),s=await p.inputValue('#am-stop');
      await p.click('#am-save');await p.waitForTimeout(600);return [a,v,s]""", mocks={"/api/my/alerts": {"ms": 900, "body": {"alerts": [ALERT]}}})
    assert d["out"] == [True, "700", "560"]
    b = json.loads([x for x in d["sent"] if x[1] == "/api/my/alerts"][0][2])
    assert (b["target"], b["stop"]) == ("700", "560"), "另一個方向的提醒要一起保留"


@browser
def test_alert_list_and_rank_say_when_they_could_not_read():
    d = _page("""return p.evaluate(async()=>{if(!document.getElementById('my-alerts-card')){const e=document.createElement('div');e.id='my-alerts-card';document.body.appendChild(e)}
      await renderMyAlerts();return [document.getElementById('my-alerts-card').textContent,await k6Watch()]})""",
              mocks={"/api/my/alerts": {"status": 500}, "/api/my/watchlist": {"status": 500}})
    assert "暫時無法讀取" in d["out"][0] and d["out"][1] is None


@browser
def test_overview_cards_do_not_wait_for_state():
    d = _page("await p.waitForTimeout(900);return p.evaluate(()=>[document.getElementById('v4o-wl').innerText,_v4o.loaded])",
              mocks={"/api/state": {"ms": 20000}, "/api/my/watchlist": {"body": {"items": [{"code": "9001", "ticker": "9001.TW", "name": "測試股A", "price": 100, "change_pct": 1.2}]}}})
    assert "測試股A" in d["out"][0] and d["out"][1] == 1


@browser
def test_back_closes_the_more_panel_and_menus_first():
    d = _page("""const R=[],st=()=>p.evaluate(()=>[window._curPage,document.getElementById('side').classList.contains('open'),!!document.querySelector('.acct-menu.on')]);
      await p.evaluate(()=>go('watchlist'));await p.waitForTimeout(200);await p.evaluate(()=>toggleSide());await p.waitForTimeout(150);R.push(await st());
      await p.evaluate(()=>history.back());await p.waitForTimeout(400);R.push(await st());
      await p.evaluate(()=>acctToggle());await p.waitForTimeout(200);R.push(await st());
      await p.evaluate(()=>history.back());await p.waitForTimeout(400);R.push(await st());
      await p.evaluate(()=>history.back());await p.waitForTimeout(400);R.push(await st());return R""")
    assert d["out"][0] == ["watchlist", True, False]
    assert d["out"][1] == ["watchlist", False, False], "面板開著時按上一頁只關面板"
    assert d["out"][2] == ["watchlist", False, True]
    assert d["out"][3] == ["watchlist", False, False], "帳號與通知選單也一樣"
    assert d["out"][4][0] == "overview", "關掉之後，上一頁照常用"


@browser
def test_owner_signal_page_counts_and_day_query_form():
    """近 30 天筆數不受表格只列 10 筆影響；月勝率看是否淨獲利；手機數字鍵盤打的日期會補上連字號；官方後來新增的欄位也列得出來。"""
    d = _page("""await p.waitForTimeout(600);return p.evaluate(async()=>{const o={},now=Date.now();go('signals');await new Promise(r=>setTimeout(r,500));
      const sg=Array.from({length:14},(_,i)=>({ticker:'9'+(100+i)+'.TW',code:'9'+(100+i),name:'測試股'+i,direction:'buy',generated_at:new Date(now-i*864e5).toISOString(),result:i<12?'pending':'tp1'}));
      const rt=[{generated_at:'2026-12-02T01:00:00Z',result:'tp1',profit_flag:false,pnl_twd:-50},{generated_at:'2026-12-03T01:00:00Z',result:'sl',profit_flag:true,pnl_twd:80}];
      _x8.s={st:{active_signals:[]},sg,pf:{closed:2,total:2,win_rate:50,wins:1,losses:1,recent_trades:rt}};s8Draw();const t=document.getElementById('s8-body');
      o.cnt=(t.innerText.match(/近 30 天\\s*14 筆\\s*持有中 12/)||[''])[0]!=='';o.rows=t.querySelectorAll('.s8-t tbody tr').length;o.mon=!!t.querySelector('[title="2026-12 1/2"]');
      _x8.sd='2026-12-01';_x8.s={st:{active_signals:[]},sg:[],sgErr:1,pf:null};s8Draw();o.unk=document.getElementById('s8-body').innerText.includes('訊號檔數 —')||document.getElementById('s8-bar').innerText.includes('訊號檔數 —');
      const h=document.createElement('div');h.innerHTML=_engAsofForm([{key:'inst_tse',name:'測試'}]);document.body.append(h);const f=h.querySelector('form');f.day.value='20261230';f.at.value='2026-12-31T08:00';
      const F=window.fetch;let u='';window.fetch=x=>{u=String(x);return Promise.resolve(new Response(JSON.stringify({error:'測試'}),{status:400}));};await engAsof(f);f.day.value='202611';const a=u;await engAsof(f);window.fetch=F;o.q=[a.includes('day=2026-12-30'),u.includes('day=2026-11&')];
      o.add=_engAsof({state:'ok',name:'測試',day:'2026-12-30',code:'9001',then:{row:{'0 甲':1},kept:true,since:'',n_rows:1},now:{row:{'0 甲':1,'1 乙':2},kept:true,since:''},changed:[{field:'1 乙',now:2}]}).includes('乙');return o;})""", OWNER)
    assert d["out"] == {"cnt": True, "rows": 10, "mon": True, "unk": True, "q": [True, True], "add": True}, d


@browser
def test_back_closes_the_open_dialog_first():
    d = _page("""const R=[],st=()=>p.evaluate(()=>[window._curPage,location.hash,document.getElementById('alert-modal').hidden,!!document.querySelector('dialog[open]')]);
      await p.evaluate(()=>go('watchlist'));await p.waitForTimeout(150);await p.evaluate(()=>mwAlertOpen('9001','測試股A',600));await p.waitForTimeout(200);
      await p.evaluate(()=>history.back());await p.waitForTimeout(400);R.push(await st());
      await p.evaluate(()=>tsSheet('測試','<p>內容</p>',{}));await p.waitForTimeout(150);await p.evaluate(()=>history.back());await p.waitForTimeout(400);R.push(await st());
      await p.evaluate(()=>history.back());await p.waitForTimeout(400);R.push(await st());return R""", mocks={"/api/my/alerts": {"body": {"alerts": []}}})
    assert d["out"][0] == ["watchlist", "#watchlist", True, False]
    assert d["out"][1] == ["watchlist", "#watchlist", True, False], "關掉視窗後，上一頁還是可以照常用"
    assert d["out"][2][0] == "overview"


@browser
def test_new_list_is_created_once():
    d = _page("""await p.evaluate(()=>{const i=document.createElement('input');i.id='mw-gn';i.value='清單甲';document.body.appendChild(i);mwNewGroup(1);mwNewGroup(1);mwNewGroup(1)});await p.waitForTimeout(700);return 1""")
    assert len([x for x in d["sent"] if x[1] == "/api/my/groups"]) == 1


@browser
def test_signals_page_shows_unknown_not_zero():
    d = _page("""await p.evaluate(async()=>{go('signals');await s8Load()});await p.waitForTimeout(300);return p.evaluate(()=>document.getElementById('page-signals').innerText)""", OWNER,
              {k: {"status": 500} for k in ("/api/state", "/api/signals", "/api/performance", "/api/summary/today")})
    t = d["out"]
    assert "尚未掃描" not in t and "已平倉 0 筆" not in t and "0 筆　持有中" not in t and "多 0" not in t and "還沒有掃描紀錄" not in t
    assert "暫時無法讀取" in t


@browser
def test_html_error_page_is_not_shown_as_a_program_error():
    d = _page("""return p.evaluate(async()=>{let m='';try{await (await fetch('/api/audit')).json()}catch(e){m=e.message}return [m,_me.user&&1]})""",
              mocks={"/api/audit": {"status": 500, "html": "<h1>Internal Server Error</h1>"}})
    assert d["out"][0] == "網站暫時沒有正常回應，請稍後再試"


@browser
def test_expired_login_rechecks_identity_once():
    d = _page("""let n=0;await p.route('**/api/me',r=>{n++;return r.fulfill({contentType:'application/json',body:JSON.stringify(ME)})});
      await p.evaluate(async()=>{for(let i=0;i<3;i++)await fetch('/api/market/rankings')});await p.waitForTimeout(300);return n""", mocks={"/api/market/rankings": {"status": 401}})
    assert d["out"] == 1


@browser
def test_financials_say_when_they_could_not_read():
    d = _page("""return p.evaluate(async()=>{await lzLoad('stk');const el=document.createElement('div');document.body.appendChild(el);
      v5Render(el,{code:'9002',ticker:'9002.TW',info:{code:'9002',name:'測試股B',close:100,quote_date:'2026-12-31'},ohlcv:{dates:[],closes:[],opens:[],highs:[],lows:[],volumes:[]}});
      await new Promise(z=>setTimeout(z,500));v5Set('tab','fin');return [el.innerText.includes('財報暫時無法讀取'),el.innerText.includes('載入中')]})""",
              mocks={"/api/finmind/stock/9002": {"status": 500}})
    assert d["out"] == [True, False]



@browser
def test_reload_keeps_the_chosen_tab():
    d = _page("""await p.evaluate(()=>{e6Tab('mac');window._newsF='all';_x7.rk='premarket';_x6.k='loss';_x6.kper=20});await p.reload();await p.waitForFunction(()=>typeof _meLoaded!=='undefined'&&_meLoaded);
      const a=await p.evaluate(()=>[_x6.etab,window._newsF,_x7.rk,_x6.k,_x6.kper,document.querySelector('#e6-tabs .tab.on').dataset.t]);
      await p.goto('http://127.0.0.1:9/?x=1');const q=await p.evaluate(()=>[_x6.etab,window._newsF||null,_x7.rk]);return [a,q]""")
    assert d["out"][0] == ["mac", "all", "premarket", "loss", 20, "mac"]
    assert d["out"][1] == ["all", None, "postmarket"], "不是重新整理就從預設開始"


@browser
def test_radar_and_portfolio_risk_say_when_they_failed():
    d = _page("""await p.evaluate(()=>go('radar'));await p.waitForFunction(()=>!document.getElementById('f7-wait')&&document.getElementById('page-radar').innerText.includes('重新讀取'),null,{timeout:16000});
      return p.evaluate(()=>document.getElementById('page-radar').innerText.includes('正在讀取全市場'))""", mocks={"/api/fundamentals_radar": {"status": 500}})
    assert d["out"] is False
    for st, seen in ((500, True), (403, False)):
        d = _page("""await p.evaluate(()=>go('positions'));await p.evaluate(()=>renderPortfolioRisk());await p.waitForTimeout(300);
          return p.evaluate(()=>{const b=document.getElementById('pos-risk');return !b.hidden&&b.innerText.includes('組合風險暫時無法讀取')})""", OWNER, {"/api/risk/portfolio": {"status": st}})
        assert d["out"] is seen, st


@browser
def test_trading_page_keeps_the_ticket_when_status_cannot_be_read(desk, tmp_path):      # noqa: F811
    """網站重啟時狀態讀不到：不可說成身分失效、不可清掉填到一半的下單票；恢復前不能新增委託。登入真的失效才清空。"""
    _ready("semi")
    _ok(_buy(100, 50))
    v = od.view()
    v["names"] = {"1001": "測試股A"}
    v["pos"] = [{**(v["pos"][0] if v["pos"] else {"code": "1001", "qty": 100, "cost": 5000, "avg": 50.0, "even": 50.3}), "last": 55.5, "day": "2026-12-31", "pnl": 520, "pct": 10.4, "stop": 47.5, "at_stop": -250}]
    f = tmp_path / "desk.json"
    f.write_text(json.dumps(v, ensure_ascii=False, default=str), encoding="utf-8")
    js = """
const {chromium}=require('playwright');const fs=require('fs');const H=fs.readFileSync(process.argv[2],'utf8').replace(/{{[^}]*}}/g,'x'),D=JSON.parse(fs.readFileSync(process.argv[3]));
(async()=>{const b=await chromium.launch();const c=await b.newContext({viewport:{width:390,height:844},isMobile:true,hasTouch:true}),p=await c.newPage();let st=200;const posts=[],errs=[];p.on('pageerror',e=>errs.push(String(e)));
 await p.addInitScript(()=>{const S=window.setInterval;window.setInterval=(f,ms)=>{if(ms===30000)window.__re=f;return S(f,ms)}});
 const un={enrolled:true,unlocked:true,expires_in:600,abs_left:7000,audit_ok:true,audit_head:"#1",recovery_left:2};
 await p.route('**/*',r=>{const u=new URL(r.request().url());if(r.request().method()==='POST'){posts.push(u.pathname);return r.fulfill({json:{}});}
  if(u.pathname==='/trading')return r.fulfill({contentType:'text/html; charset=utf-8',body:H});if(u.pathname==='/api/trading/status')return r.fulfill({status:st,json:st===200?un:{}});
  if(u.pathname==='/api/trading/desk')return r.fulfill({json:D});return r.fulfill({status:404,body:''});});
 await p.goto('http://127.0.0.1:9/trading');await p.waitForSelector('#desk:not([hidden])');await p.fill('#p-ticker','1001');await p.fill('#p-price','50');
 const see=()=>p.evaluate(()=>({desk:!document.getElementById('desk').hidden,t:document.getElementById('p-ticker').value,p:document.getElementById('p-price').value,late:!document.getElementById('late').hidden,halt:!document.getElementById('d-halt').hidden,say:document.getElementById('state').innerText}));
 const out={};st=502;await p.evaluate(()=>window.__re());await p.waitForTimeout(150);out.down=await see();posts.length=0;await p.evaluate(()=>document.getElementById('p-btn').click());await p.waitForTimeout(150);out.posts=posts.slice();out.msg=await p.evaluate(()=>document.getElementById('msg').innerText);
 st=200;await p.evaluate(()=>window.__re());await p.waitForTimeout(200);out.back=await see();
 await p.evaluate(()=>[...document.querySelectorAll('#v-tabs button')].find(x=>x.innerText.startsWith('持股')).click());await p.waitForTimeout(100);
 out.hold=await p.evaluate(()=>{const t=document.querySelector('.hold'),w=innerWidth,r=[...t.querySelectorAll('td')].filter(x=>x.checkVisibility()).map(x=>x.getBoundingClientRect());return [r.length,r.every(x=>x.right<=w+1),t.innerText.includes('賣出'),[...t.querySelectorAll('td[data-h]')].map(x=>x.dataset.h)]});
 if(process.env.SHOT)await p.screenshot({path:process.env.SHOT,fullPage:true});
 st=401;await p.evaluate(()=>window.__re());await p.waitForTimeout(150);out.gone=await see();
 console.log(JSON.stringify({out,errs}));await b.close();})().catch(e=>{console.error(e);process.exit(1)});
"""
    r = _node(js, str(HTML.with_name("trading.html")), str(f), timeout=90)
    assert r.returncode == 0, r.stderr[-800:]
    d = json.loads(r.stdout.strip().splitlines()[-1])
    o = d["out"]
    assert not d["errs"], d["errs"]
    assert o["down"]["desk"] and o["down"]["late"] and o["down"]["halt"] and (o["down"]["t"], o["down"]["p"]) == ("1001", "50") and "失效" not in o["down"]["say"]
    assert "/api/trading/desk/propose" not in o["posts"], o["posts"]
    assert "先不送出" in o["msg"], (o["msg"], o["posts"])
    assert o["back"]["desk"] and not o["back"]["late"] and o["back"]["t"] == "1001"
    assert o["hold"][0] == 8 and o["hold"][1] and o["hold"][2] and o["hold"][3] == ["股數", "成本均價", "損益兩平", "最近收盤", "未實現損益", "停損價"]
    assert not o["gone"]["desk"] and o["gone"]["t"] == "" and "失效" in o["gone"]["say"]


__all__ = [n for n in dir() if n.startswith("test_")] + ["desk", "env"]
