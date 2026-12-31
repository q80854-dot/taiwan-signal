"""1/1 上線後審查：讀取失敗不可當成沒有、站主頁重新整理不被踢回總覽、上一頁先關視窗、到價提醒不清掉沒看到的設定。
真的開瀏覽器操作。檔名不以 test_ 開頭：由 tests/test_research_browser.py 匯入執行。"""
import json
from pathlib import Path

import pytest

from tests.test_landing_browser import _have_playwright, _node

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


__all__ = [n for n in dir() if n.startswith("test_")]
