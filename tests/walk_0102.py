"""1/2 像真人一樣走一遍後的修正：星號不會誤刪、重新整理後持股與設定不會消失、提醒與筆記不會一按就不見。
檔名不以 test_ 開頭：由 tests/test_research_browser.py 匯入執行。"""
from tests.front_review_0101 import MEMBER, OWNER, _page, browser

__all__ = ["test_star_never_turns_an_add_into_a_removal", "test_holdings_and_settings_survive_a_reload", "test_record_dialog_asks_before_losing_text",
           "test_alert_warns_then_saves_and_delete_can_be_undone", "test_unread_news_is_not_zero_and_admin_error_is_not_unconfigured",
           "test_tapping_stars_on_different_stocks_all_send", "test_slow_record_save_does_not_close_another_stocks_editor"]

WL = {"/api/my/watchlist": {"body": {"groups": [{"name": "甲", "count": 1}, {"name": "乙", "count": 1}], "grp": "甲", "view": "quote",
                                     "items": [{"code": "9001", "name": "測試股A", "market": "TSE"}], "mine": {"9001": ["甲"], "9002": ["乙"]}}, "ms": 300}}
STARS = """const mk=()=>p.evaluate(()=>{document.getElementById('content').insertAdjacentHTML('afterbegin','<div id="zz">'+wlStar('9001.TW')+wlStar('9002.TWO')+wlStar('9003.TW')+'</div>')});
const st=()=>p.evaluate(()=>[...document.querySelectorAll('#zz .wl-star')].map(b=>b.getAttribute('aria-pressed')));
const hit=i=>p.evaluate(n=>document.querySelectorAll('#zz .wl-star')[n].click(),i);"""


@browser
def test_star_never_turns_an_add_into_a_removal():
    d = _page(STARS + """await p.evaluate(()=>{_mw.mine=null;_mw.starOk=false;_wl=[]});await mk();const a=await st();await hit(0);await p.waitForTimeout(900);
      const b=await st(),t=await p.evaluate(()=>[...document.querySelectorAll('.toast')].map(x=>x.textContent).join());await hit(2);await p.waitForTimeout(900);return [a,b,t]""", mocks=WL)
    a, b, t = d["out"]
    assert a == ["false"] * 3 and b == ["true", "true", "false"], "清單讀完後，第二個清單裡的也要亮"
    assert "已經在自選股" in t
    assert [x[0] for x in d["sent"] if x[1] == "/api/my/watchlist"] == ["POST"], "畫面上還沒亮的星號，按下去不可以變成移除"
    d = _page(STARS + "await p.evaluate(()=>{_mw.mine=null;_mw.starOk=false;_wl=[]});await mk();await hit(0);await p.waitForTimeout(600);return p.evaluate(()=>document.querySelector('.toast').textContent)",
              mocks={"/api/my/watchlist": {"status": 503, "body": {}}})
    assert "暫時無法讀取" in d["out"] and not [x for x in d["sent"] if x[1] == "/api/my/watchlist"]


REC = {"/api/my/records": {"body": {"items": [{"code": "9001", "note": "原本的筆記", "q": 1000, "p": 50, "rev": 1, "why": []}],
                                    "quotes": {"9001": {"price": 60, "quote_date": "2026-12-31", "name": "測試股A"}}}}}


@browser
def test_holdings_and_settings_survive_a_reload():
    slow = {"/api/me": {"body": MEMBER, "ms": 900}}
    d = _page("await p.waitForTimeout(700);return p.evaluate(()=>document.getElementById('rec-list').innerText)", mocks={**WL, **REC, **slow}, hash_="#watchlist")
    assert "我的持股 1 檔" in d["out"] and "10,000" in d["out"]
    d = _page("await p.waitForTimeout(700);return p.evaluate(()=>document.getElementById('rec-list').innerText)",
              mocks={**WL, "/api/my/records": {"status": 503, "body": {}}, **slow}, hash_="#watchlist")
    assert "暫時無法讀取" in d["out"] and "重新讀取" in d["out"], "讀不到要說，不可以像資料不見了"
    d = _page("await p.waitForTimeout(700);return p.evaluate(()=>document.getElementById('st-root').innerText)", mocks=slow, hash_="#settings")
    assert all(x in d["out"] for x in ("隱私與登入", "登入中的裝置", "下載我的資料"))


@browser
def test_record_dialog_asks_before_losing_text():
    d = _page("""await p.evaluate(()=>recOpen('9001'));await p.waitForTimeout(200);const vis=()=>p.evaluate(()=>!document.getElementById('rec-modal').hidden),o=[];
      const clr=()=>p.evaluate(()=>[...document.querySelectorAll('#rec-modal .act button')][0].click());
      await p.evaluate(()=>recClose());o.push(await vis());
      await p.evaluate(()=>recOpen('9001'));await p.waitForTimeout(200);await p.fill('#rec-note','改到一半');await p.evaluate(()=>recClose());o.push(await vis());
      await p.fill('#rec-note','又改了');await p.evaluate(()=>recClose());o.push(await vis());await p.evaluate(()=>recClose());o.push(await vis());
      await p.evaluate(()=>recOpen('9001'));await p.waitForTimeout(200);o.push(await p.inputValue('#rec-note'));await clr();await p.waitForTimeout(100);
      o.push(await p.evaluate(()=>document.getElementById('rec-msg').textContent));await clr();await p.waitForTimeout(600);return o""", mocks=REC)
    o = d["out"]
    assert o[:4] == [False, True, True, False], "沒改就直接關；改過先提醒一次"
    assert o[4] == "原本的筆記" and "無法復原" in o[5]
    assert len([x for x in d["sent"] if x[1] == "/api/my/records"]) == 1, "清除要按第二次才送出"


@browser
def test_alert_warns_then_saves_and_delete_can_be_undone():
    al = {"/api/my/alerts": {"body": {"alerts": [{"code": "9001", "name": "測試股A", "target": 650, "stop": 560, "price": 600, "quote_date": "2026-12-31", "live": False,
                                                 "more": [{"side": "target", "price": 680, "fired": None}]}]}}}
    d = _page("""await p.evaluate(()=>{document.body.insertAdjacentHTML('beforeend',document.getElementById('my-alerts-card')?'':'<div id="my-alerts-card"></div>');return renderMyAlerts()});
      await p.evaluate(()=>[...document.querySelectorAll('#my-alerts-card .ma-act button')][0].click());await p.waitForTimeout(300);const cur=await p.evaluate(()=>document.getElementById('am-cur').textContent);
      await p.fill('#am-target','590');await p.evaluate(()=>mwAlertSave());await p.waitForTimeout(150);const t=await p.evaluate(()=>[...document.querySelectorAll('.toast')].pop().textContent);
      await p.evaluate(()=>mwAlertSave());await p.waitForTimeout(600);
      await p.evaluate(()=>myAlertDel('9001'));await p.waitForTimeout(600);await p.evaluate(()=>document.querySelector('.toast.has-act button').click());await p.waitForTimeout(600);return [cur,t]""", mocks=al)
    cur, t = d["out"]
    assert cur == "12/31 收盤 600.00" and "可能馬上就通知" in t and "12/31 收盤" in t
    s = [x for x in d["sent"] if x[1] == "/api/my/alerts"]
    assert [x[0] for x in s] == ["PUT", "DELETE", "PUT"] and '"target":650' in s[2][2] and "680" in s[2][2] and '"stop":560' in s[2][2]


@browser
def test_unread_news_is_not_zero_and_admin_error_is_not_unconfigured():
    d = _page("await p.waitForTimeout(700);return p.evaluate(()=>(document.querySelector('.wlx-sum')||{}).innerText||'')",
              mocks={**WL, "/api/my/watchlist/news": {"status": 503, "body": {}}}, hash_="#watchlist")
    assert "近 7 天公告 —" in d["out"].replace("\n", " ")
    d = _page("await p.evaluate(()=>adGuard(()=>0));await p.waitForTimeout(200);return p.evaluate(()=>document.getElementById('ad-gate').style.display)", me=OWNER,
              mocks={"/api/admin/status": {"status": 500, "body": {"error": "x"}}})
    assert d["out"] != "block"



@browser
def test_tapping_stars_on_different_stocks_all_send():
    d = _page(STARS + """await p.evaluate(()=>{_mw.mine={};_mw.starOk=true;_wl=[]});await mk();
      await p.evaluate(()=>{toggleMyStar('9001.TW');toggleMyStar('9002.TWO');toggleMyStar('9003.TW')});await p.waitForTimeout(900);return 1""",
              mocks={"/api/my/watchlist": {"body": {"groups": [], "grp": "自選股", "items": [], "mine": {}}, "ms": 500}})
    sent = sorted(x[2] for x in d["sent"] if x[1] == "/api/my/watchlist" and x[0] == "POST")
    assert len(sent) == 3 and all(c in "".join(sent) for c in ("9001", "9002", "9003")), "連點不同股票的星號，每一檔都要送出"


@browser
def test_slow_record_save_does_not_close_another_stocks_editor():
    recs = {"/api/my/records": {"body": {"items": [{"code": "9001", "note": "甲筆記", "rev": 1, "why": []},
                                                   {"code": "9002", "note": "", "rev": 1, "why": []}], "quotes": {}}}}
    d = _page("""await p.evaluate(()=>recOpen('9001'));await p.waitForTimeout(150);await p.fill('#rec-note','甲改了');
      const save=p.evaluate(()=>recSave());await p.waitForTimeout(60);
      await p.evaluate(()=>{recClose(1);recOpen('9002')});await p.waitForTimeout(150);await p.fill('#rec-note','乙正在打字');
      await save;await p.waitForTimeout(700);
      return p.evaluate(()=>[document.getElementById('rec-modal').hidden,document.getElementById('rec-modal').dataset.code,document.getElementById('rec-note').value])""",
              mocks={"/api/my/records": {"body": recs["/api/my/records"]["body"], "ms": 500}})
    assert d["out"] == [False, "9002", "乙正在打字"], "甲存得比較慢才回來時，不可以把正在編輯乙的視窗關掉"
