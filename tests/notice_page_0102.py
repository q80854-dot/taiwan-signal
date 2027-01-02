"""通知頁（2027-01-02）：系統通知重點放最前面、長內容先收起、同一天同一件事合成一列。由 tests/test_research_browser.py 匯入執行。"""
from tests.front_review_0101 import MEMBER, OWNER, _page, browser


def _ev(ts, title, body, kind="system"):
    return {"ts": ts, "kind": kind, "title": title, "body": body, "ticker": ""}


EVENTS = {"/api/events": {"body": {"events": [
    _ev("2027-01-04T08:30:00+00:00", "留意｜資料來源", "櫃買中心來源連不上\n影響：會晚一點"),
    _ev("2027-01-04T07:30:00+00:00", "留意｜資料來源", "櫃買中心來源連不上\n影響：會晚一點"),
    _ev("2027-01-04T07:00:00+00:00", "留意｜資料來源", "櫃買中心來源連不上\n影響：別的說明"),
    _ev("2027-01-04T06:30:00+00:00", "需要處理｜主機", "<b>檢查</b>\n" + "\n".join(f"第 {i} 行" for i in range(1, 9))),
    _ev("2027-01-03T06:30:00+00:00", "🚨 系統警報", "⚠️ 舊格式的通知"),
    _ev("2027-01-03T05:30:00+00:00", "市場公告標題", "公告第一行\n公告第二行", "market")]}}, "/api/my/feed": {"status": 503}}

READ = """await p.waitForFunction(()=>document.querySelectorAll('.ev-it').length>0);
return p.evaluate(()=>({n:[...document.querySelectorAll('.ev-it')].map(x=>[x.querySelector('.ev-lv')?.textContent||'',x.querySelector('b').firstChild.textContent,x.querySelector('.ev-n')?.textContent||'',
  x.querySelector('summary')?.textContent||'',x.querySelector('p')?.textContent||'']),old:[...document.querySelectorAll('.ev-it details')].filter(x=>x.textContent.includes('較早')).flatMap(x=>[...x.children].map(y=>y.textContent)),tags:document.querySelectorAll('.ev-it b b').length,wide:document.documentElement.scrollWidth<=innerWidth}))"""


@browser
def test_system_notices_lead_with_the_point():
    d = _page(READ, OWNER, EVENTS, "#events")
    n = d["out"]["n"]
    assert d["errs"] == [] and d["out"]["tags"] == 0 and d["out"]["wide"] and len(n) == 4
    assert n[0] == ["留意｜資料來源", "櫃買中心來源連不上", "15:00 起共 3 次", "較早 1 則的內容", "影響：會晚一點"]
    assert d["out"]["old"] == ["較早 1 則的內容", "15:00\n影響：別的說明"], "內文不同的要看得到"
    assert n[1][:2] == ["需要處理｜主機", "<b>檢查</b>"] and n[1][3] == "其餘 4 行" and n[1][4] == "第 1 行\n第 2 行\n第 3 行\n第 4 行"
    assert n[2][:2] == ["系統警報", "舊格式的通知"]
    assert n[3] == ["", "市場公告標題", "", "", "公告第一行\n公告第二行"]


@browser
def test_member_notices_are_unchanged():
    d = _page(READ, MEMBER, {**EVENTS, "/api/events": {"body": {"events": EVENTS["/api/events"]["body"]["events"][-1:]}}}, "#events")
    assert d["errs"] == [] and d["out"]["n"][0] == ["", "市場公告標題", "", "", "公告第一行\n公告第二行"]


@browser
def test_chart_dialogs_share_one_frame():
    """指標選單、圖表範本、圖表設定共用同一個外框（2027-01-02 合併重複）：開關、標題、焦點與 Esc 都要正常，不會疊兩個。"""
    d = _page("""return p.evaluate(async()=>{v5KlInit();const out=[],z=()=>new Promise(r=>setTimeout(r,80));
      const b=document.createElement('button');b.id='from';b.textContent='x';document.querySelector('#content').prepend(b);
      for(const f of [()=>v5KliOpen(),()=>v5LayOpen(),()=>klvOpen()]){
        const real=[...document.querySelectorAll('button')].find(x=>x.offsetParent);real.focus();const from=document.activeElement===real;
        try{f();}catch(e){out.push(String(e));continue;}await z();
        const g=document.getElementById('kli-dlg'),n=document.querySelectorAll('.kli-dlg').length,k=document.querySelectorAll('.kli-back').length;
        const inside=g.contains(document.activeElement),role=g.getAttribute('role'),h=document.getElementById(g.getAttribute('aria-labelledby')).textContent;
        g.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true,cancelable:true}));await z();
        out.push([h,role,n,k,from,inside,!!document.getElementById('kli-dlg'),!!document.getElementById('kli-back'),document.activeElement===real]);}
      return out;});""", OWNER, {"/api/my/feed": {"status": 503}}, "#events")
    want = ["dialog", 1, 1, True, True, False, False, True]
    assert d["out"] == [[h] + want for h in ("技術指標", "圖表範本", "圖表設定")]


__all__ = [k for k in dict(globals()) if k.startswith("test_")]
