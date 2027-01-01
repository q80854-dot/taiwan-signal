"""1/2 改善的畫面部分：遲到的回應不動到別的視窗、注音選字不誤送、連按不重複、讀不到不當成沒有。
真的開瀏覽器操作。檔名不以 test_ 開頭：由 tests/test_research_browser.py 匯入執行。"""
import json

from tests.front_review_0101 import _page, browser

S = {"/api/screener": {"body": {"items": [{"code": "9001", "name": "測試股A", "close": 600, "change_pct": 1.0},
                                         {"code": "9002", "name": "測試股B", "close": 50, "change_pct": -1.0}]}}}
TYPE = "await p.evaluate(()=>nvFind());await p.fill('#gs-in','測試');await p.waitForTimeout(700);"
KEY = """const k=(o)=>p.evaluate(o=>document.getElementById('gs-in').dispatchEvent(new KeyboardEvent('keydown',{bubbles:true,cancelable:true,...o})),o),
      st=()=>p.evaluate(()=>{const i=document.getElementById('gs-in'),d=document.getElementById('gs-dd'),R=[...d.querySelectorAll('[role=option]')];
        return [d.getAttribute('role'),i.getAttribute('aria-expanded'),R.length,R.findIndex(r=>r.id===i.getAttribute('aria-activedescendant')&&r.getAttribute('aria-selected')==='true')]});"""


@browser
def test_search_ignores_enter_while_choosing_characters_and_is_readable():
    d = _page(TYPE + KEY + """const a=await st();await k({key:'ArrowDown'});const b=await st();
      await k({key:'Enter',isComposing:true});await k({key:'Enter',keyCode:229});const c=await p.evaluate(()=>location.hash);
      await k({key:'Enter'});await p.waitForTimeout(200);return [a,b,c,await p.evaluate(()=>location.hash)]""", mocks=S)
    a, b, c, e = d["out"]
    assert a == ["listbox", "true", 2, 0] and b[3] == 1, "報讀軟體知道有幾筆、選到哪一筆"
    assert "9002" not in c and "9002" in e


@browser
def test_old_rows_cannot_be_opened_while_a_new_search_is_running():
    d = _page(TYPE + """await p.route('**/api/screener**',async r=>{await new Promise(z=>setTimeout(z,900));r.fulfill({contentType:'application/json',body:'{"items":[]}'}).catch(()=>{})});
      await p.fill('#gs-in','別的');await p.waitForTimeout(60);const d=()=>p.evaluate(()=>{const e=document.getElementById('gs-dd');return [e.getAttribute('aria-busy'),getComputedStyle(e).pointerEvents]});
      await p.evaluate(()=>document.getElementById('gs-in').dispatchEvent(new KeyboardEvent('keydown',{key:'ArrowDown',bubbles:true,cancelable:true})));const a=await d();await p.waitForTimeout(1600);return [a,await d(),await p.evaluate(()=>document.getElementById('gs-dd').textContent)]""", mocks=S)
    assert d["out"][0] == ["true", "none"] and d["out"][1] == [None, "auto"] and "找不到" in d["out"][2]


@browser
def test_late_save_reply_does_not_touch_another_stocks_window():
    d = _page("""await p.evaluate(()=>mwAlertOpen('9001','測試股A',600));await p.waitForTimeout(300);await p.fill('#am-target','700');
      await p.evaluate(()=>{mwAlertSave();mwAlertClose();mwAlertOpen('9002','測試股B',50)});await p.waitForTimeout(250);await p.fill('#am-target','60');await p.waitForTimeout(600);
      return p.evaluate(()=>{const e=document.getElementById('alert-modal'),s=document.getElementById('am-save');return [e.hidden,e.dataset.code,document.getElementById('am-target').value,s.disabled,s.textContent]})""",
              mocks={"/api/my/alerts": {"body": {"alerts": []}}})
    assert d["out"] == [False, "9002", "60", False, "儲存"]
    assert [json.loads(x[2])["code"] for x in d["sent"] if x[1] == "/api/my/alerts"] == ["9001"]


@browser
def test_adding_a_stock_twice_quickly_sends_once():
    d = _page("await p.evaluate(()=>Promise.all([mwAdd('9001','測試股A'),mwAdd('9001','測試股A')]).catch(()=>{}));return 1", mocks={"/api/my/watchlist": {"body": {"groups": ["自選"], "grp": "自選", "items": []}}})
    assert len([x for x in d["sent"] if x[:2] == ["POST", "/api/my/watchlist"]]) == 1


@browser
def test_lost_connection_while_adding_is_not_silent():
    d = _page("""await p.route('**/api/my/watchlist',r=>r.request().method()==='POST'?r.abort():r.fallback());
      await p.evaluate(()=>mwAdd('9001','測試股A').catch(()=>{}));return p.evaluate(()=>document.body.innerText.includes('不確定有沒有加入'))""",
              mocks={"/api/my/watchlist": {"body": {"groups": ["自選"], "grp": "自選", "items": []}}})
    assert d["out"] is True


FEED = {"as_of": "2027-01-02T09:00:00+08:00", "date": "2027-01-02", "days": 30, "upcoming": [], "read": [], "missing": [], "off": [], "coverage": {"stocks": 1}}


@browser
def test_slow_feed_does_not_bring_back_unread_marks():
    item = {"id": "a1", "kind": "news", "kind_name": "重大訊息", "title": "測試", "date": "2027-01-02", "unread": True, "code": "9001", "name": "測試股A"}
    d = _page("""await p.waitForTimeout(600);await p.route('**/api/my/feed/read',r=>r.fulfill({contentType:'application/json',body:%s}));
      return p.evaluate(async()=>{_mf.busy=null;const old=mfLoad();await new Promise(z=>setTimeout(z,50));await mfRead(['a1']);const a=_mf.d.unread;await old;return [a,_mf.d.unread]})"""
              % json.dumps(json.dumps({**FEED, "today": [], "read": [{**item, "unread": False}], "unread": 0}, ensure_ascii=False)),
              mocks={"/api/my/feed": {"ms": 500, "body": {**FEED, "today": [item], "unread": 1}}})
    assert d["out"] == [0, 0]


@browser
def test_marking_several_read_ends_with_the_final_list():
    item = lambda i, u: {"id": i, "kind": "news", "kind_name": "重大訊息", "title": "測試", "date": "2027-01-02", "unread": u, "code": "9001", "name": "測試股A"}
    d = _page("""await p.waitForTimeout(400);const S=%s;let done=0;
      await p.route('**/api/my/feed?**',r=>r.fulfill({contentType:'application/json',body:JSON.stringify({...S,today:[],unread:2-done})}));
      await p.route('**/api/my/feed/read',async r=>{const a=r.request().postData().includes('a1');await new Promise(z=>setTimeout(z,a?300:50));done++;const u=2-done;r.fulfill({contentType:'application/json',body:JSON.stringify({...S,today:[],unread:u})})});
      return p.evaluate(async()=>{const a=mfRead(['a1']);await new Promise(z=>setTimeout(z,20));await Promise.all([a,mfRead(['a2'])]);await new Promise(z=>setTimeout(z,200));return _mf.d.unread})"""
              % json.dumps(FEED, ensure_ascii=False), mocks={"/api/my/feed": {"body": {**FEED, "today": [item("a1", True), item("a2", True)], "unread": 2}}})
    assert d["out"] == 0


@browser
def test_rank_says_watchlist_was_not_read():
    row = {"code": "9001", "name": "測試股A", "market": "TSE", "close": 600, "change_pct": 1.0, "value_yi": 9, "volume_lots": 100, "sector": "半導體"}
    rk = {"date": "2026-12-31", "phase": "close", "markets": {"TSE": {"date": "2026-12-31"}}, "gainers": [row], "losers": [], "value": [row], "volume": [row]}
    d = _page("await p.waitForTimeout(900);await p.evaluate(()=>{_x6.kmine=true;k6Draw()});return p.evaluate(()=>[_x6.k6.wl,document.getElementById('page-rank').innerText])",
              mocks={"/api/market/rankings": {"body": rk}, "/api/my/watchlist": {"status": 500}}, hash_="#rank")
    assert d["out"][0] is None and "自選股暫時無法讀取" in d["out"][1] and "沒有符合條件" not in d["out"][1]


__all__ = [n for n in dir() if n.startswith("test_")]
