"""K 線畫線的儲存（12/26）：每人每檔各自一份、互相看不到、兩台裝置不會默默互蓋、刪帳號一起刪。"""
import json
import time
import uuid

import pytest

import app as appmod
import drawings
import members
from tests._appsrc import app_source, dashboard_part
from tests.test_kline_indicators_1224 import _between, _node, needs_node

H = {"X-TS": "1"}
TL = {"t": "tl", "p": [["2026-12-01", 100.0], ["2026-12-20", 110.5]], "c": 1, "w": 2, "r": 99.5}


@pytest.fixture
def two(monkeypatch):
    monkeypatch.setattr(members, "enabled", lambda: True)
    members.ensure_tables()
    out = []
    for i in range(2):
        sub, cl = "d-" + uuid.uuid4().hex[:8], appmod.app.test_client()
        members.upsert_member(sub, sub + "@example.com", "測試")
        cl.set_cookie(members.COOKIE, members.sign({"sub": sub, "exp": int(time.time()) + 3600}))
        out.append((sub, cl))
    return out


def put(cl, code, rev, items):
    return cl.put("/api/my/drawings", json={"code": code, "rev": rev, "items": items}, headers=H)


def test_isolated_per_member_and_per_code(two):
    (a, ca), (b, cb) = two
    assert ca.get("/api/my/drawings?code=2330").get_json() == {"rev": 0, "items": []}
    assert put(ca, "2330", 0, [TL]).get_json() == {"ok": True, "rev": 1}
    assert ca.get("/api/my/drawings?code=2330").get_json() == {"rev": 1, "items": [TL]}
    assert cb.get("/api/my/drawings?code=2330").get_json()["items"] == [] and ca.get("/api/my/drawings?code=2317").get_json()["items"] == []
    # 帶別人的識別參數沒有作用
    assert cb.get(f"/api/my/drawings?code=2330&sub={a}").get_json()["items"] == []
    cb.put("/api/my/drawings", json={"code": "2330", "rev": 1, "items": [], "sub": a}, headers=H)
    assert ca.get("/api/my/drawings?code=2330").get_json()["items"] == [TL]


def test_login_and_header_required(monkeypatch, two):
    cl = appmod.app.test_client()
    assert cl.get("/api/my/drawings?code=2330").status_code == 401 and put(cl, "2330", 0, []).status_code == 401
    assert two[0][1].put("/api/my/drawings", json={"code": "2330", "rev": 0, "items": []}).status_code == 403   # 少了防跨站標頭


def test_second_device_conflict_never_overwrites(two):
    _, cl = two[0]
    put(cl, "2330", 0, [TL])
    assert put(cl, "2330", 1, [TL, TL]).get_json()["rev"] == 2
    r = put(cl, "2330", 1, [])                                     # 另一台還停在第 1 版
    assert r.status_code == 409 and r.get_json()["rev"] == 2 and len(r.get_json()["items"]) == 2
    assert put(cl, "2330", 0, []).status_code == 409                # 以為還沒有資料的裝置也一樣
    assert len(cl.get("/api/my/drawings?code=2330").get_json()["items"]) == 2
    assert put(cl, "2330", 2, []).get_json()["rev"] == 3


@pytest.mark.parametrize("bad", [
    {"t": "zz", "p": [["2026-12-01", 1]]}, {"t": "tl", "p": [["2026-12-01", 1]]}, {"t": "h", "p": [["2026-13-01", 1]]},
    {"t": "h", "p": [["2026-12-01", -1]]}, {"t": "h", "p": [["2026-12-01", "5"]]}, {"t": "h", "p": [["2026-12-01", True]]},
    {"t": "h", "p": [["2026-12-01", 1]], "c": 9}, {"t": "h", "p": [["2026-12-01", 1]], "w": 0},
    {"t": "txt", "p": [["2026-12-01", 1]]}, {"t": "txt", "p": [["2026-12-01", 1]], "x": "字" * 81}, "x", None])
def test_bad_shape_rejects_whole_save(two, bad):
    _, cl = two[0]
    put(cl, "2330", 0, [TL])
    r = put(cl, "2330", 1, [TL, bad])
    assert r.status_code == 400 and r.get_json()["error"]
    assert cl.get("/api/my/drawings?code=2330").get_json() == {"rev": 1, "items": [TL]}


def test_limits_and_unknown_fields_dropped(two, monkeypatch):
    _, cl = two[0]
    assert put(cl, "2330", 0, [TL] * 51).status_code == 400
    assert put(cl, "23<0", 0, []).status_code == 400 and put(cl, "2330", True, []).status_code == 400
    x = drawings.clean([dict(TL, evil="<b>"), {"t": "txt", "p": [["2026-12-01", 1]], "x": "\u202e a\x00b\n"}])
    assert "evil" not in x[0] and x[1]["x"] == "ab"
    assert len(json.dumps(drawings.clean([{"t": "txt", "p": [["2026-12-01", 1]], "x": "字" * 80}] * 50), ensure_ascii=False).encode()) <= drawings.MAX_BYTES
    monkeypatch.setattr(drawings, "MAX_CODES", 1)
    assert put(cl, "2330", 0, [TL]).status_code == 200 and put(cl, "2317", 0, [TL]).status_code == 400
    assert put(cl, "2330", 1, [TL]).status_code == 200


def test_account_delete_removes_drawings_and_read_failure_is_503(two, monkeypatch):
    sub, cl = two[0]
    put(cl, "2330", 0, [TL])
    monkeypatch.setattr(drawings, "load", lambda *a: (_ for _ in ()).throw(RuntimeError("x")))
    assert cl.get("/api/my/drawings?code=2330").status_code == 503       # 讀不到不可回空的，否則會把原本的蓋掉
    assert "member_drawings" in members.MEMBER_TABLES
    members.delete_member_data(sub)
    with members._store()._conn() as c:
        assert c.execute("SELECT 1 FROM member_drawings WHERE sub=?", (sub,)).fetchone() is None


LAY = {"n": "短線", "k": "5,20|vol|ma|0", "per": "d", "zn": 66, "cmp": {"id": "TAIEX", "n": "加權"}}


def test_layouts_isolated_limited_and_not_counted_as_stock(two, monkeypatch):
    (_, ca), (_, cb) = two
    lay = lambda c, rev, items: c.put("/api/my/layouts", json={"rev": rev, "items": items}, headers=H)
    monkeypatch.setattr(drawings, "MAX_CODES", 1)
    assert lay(ca, 0, [LAY]).get_json() == {"ok": True, "rev": 1}
    assert put(ca, "2330", 0, [TL]).status_code == 200                     # 範本不佔畫線的檔數上限
    assert ca.get("/api/my/layouts").get_json() == {"rev": 1, "items": [LAY]} and cb.get("/api/my/layouts").get_json()["items"] == []
    assert lay(ca, 0, []).status_code == 409 and lay(ca, 1, [LAY, LAY]).status_code == 400
    for bad in ({"k": "<b>"}, {"k": None}, {"per": "x"}, {"zn": 5}, {"zn": True}, {"cmp": {"id": "<x>"}}, {"n": ""}, {"n": "字" * 21}):
        assert lay(ca, 1, [dict(LAY, **bad)]).status_code == 400, bad
    assert lay(ca, 1, [dict(LAY, n=str(i)) for i in range(11)]).status_code == 400
    assert lay(ca, 1, [dict(LAY, zn=0, cmp=None)]).get_json()["rev"] == 2
    assert ca.get("/api/my/drawings?code=__LAYOUTS").status_code == 400


def test_no_owner_read_path():
    assert "member_drawings" not in app_source() and "drawings" not in app_source().replace("member_drawings", "")


D35 = dashboard_part("35d-kline-draw.js")
GEO = "const DR_FIB=[0,.236,.382,.5,.618,.786,1];" + _between(D35, "const DR={", "/* 畫面狀態")
BARS = ("const B=['2026-12-01','2026-12-02','2026-12-04','2026-12-07'].map((d,i)=>({d,o:10+i,h:12+i,l:9+i,c:11+i}));"
        "const W=[{k:'2026-11-30',d:'2026-12-04'},{k:'2026-12-07',d:'2026-12-11'}];const R={x0:0,x1:100,y0:0,y1:100,Y:v=>100-v,f:v=>String(+v.toFixed(2))};")


@needs_node
def test_anchor_date_maps_to_bar_and_never_guesses():
    out = _node(GEO + BARS + "process.stdout.write(JSON.stringify([['2026-12-01','2026-12-03','2026-12-07','2026-11-30','2026-12-08'].map(d=>DR.idx(B,d)),"
                "['2026-11-29','2026-12-01','2026-12-04','2026-12-08','2026-12-12'].map(d=>DR.idx(W,d))]));")
    assert out == [[0, 2, 3, -1, -1], [-1, 0, 0, 1, -1]]        # 沒有資料的日期回 -1（不畫），不湊到最近一根


@needs_node
def test_snap_and_measure_and_geometry():
    out = _node(GEO + BARS + """const L=(t,p,P)=>DR.geo({t,p},P,R).L.map(l=>l.slice(0,4));
      const fib=DR.geo({t:'fib',p:[['a',80],['b',20]]},[[10,20],[50,80]],R);
      process.stdout.write(JSON.stringify({snap:[DR.snap(B[0],88.5,v=>100-v,5),DR.snap(B[0],70,v=>100-v,5)],
        rul:DR.rul([['2026-12-01',10],['2026-12-07',12]],B),ray:L('ray',[],[[10,50],[20,40]]),rayL:L('ray',[],[[50,50],[40,50]]),rayV:L('ray',[],[[50,50],[50,40]]),
        ch:L('ch',[],[[0,50],[50,40],[50,20]]),fib:fib.T.map(t=>t[2]),
        ok:[DR.ok2('rect',['a',1],['b',1]),DR.ok2('fib',['a',1],['b',1]),DR.ok2('tl',['a',1],['b',1]),DR.ok2('ch',['a',1],['a',2])],wrap:DR.wrap('一二三ab四',36)}));""")
    assert out["snap"] == [12, None] and out["rul"] == {"dv": 2, "pc": pytest.approx(20), "n": 3, "days": 6}
    assert out["ray"] == [[10, 50, 100, -40]] and out["rayL"] == [[50, 50, 0, 50]] and out["rayV"] == [[50, 50, 50, 0]]
    assert out["ch"][1] == [0, 30, 50, 20]                       # 另一側通過第三點、斜率相同
    assert out["fib"][0].startswith("0%") and out["fib"][0].endswith("20") and out["fib"][2].endswith("42.92") and out["fib"][-1].endswith("80")
    assert out["ok"] == [False, False, True, False] and "".join(out["wrap"]) == "一二三ab四" and out["wrap"][0] == "一二三"


def test_front_never_overwrites_unread_or_conflicting_copy_and_escapes_text():
    assert "st.st='err'" in D35 and "if(!st||st.st!=='ok')return;" in D35      # 讀不到就不能畫
    assert "if(!st.dirty||st.busy||st.conf)return;" in D35                       # 衝突沒決定前不存
    assert ">${v5E(t[2])}</text>" in D35 and 'value="${v5E(_dr.ask.x' in D35
    assert "v5DrClear()" in dashboard_part("37-members-watchlist.js")            # 換帳號時清掉畫面上的內容


D35E = dashboard_part("35e-kline-compare.js")


@needs_node
def test_compare_line_uses_only_common_days():
    out = _node(_between(D35E, "function cmpLine(", "function v5CmpNow(") + """const b=[['a',50],['b',100],['c',110],['d',120]].map(([d,c])=>({d,c}));
      const r=cmpLine(b,{b:200,d:220});process.stdout.write(JSON.stringify([r.d,r.a.map(x=>x&&+x.toFixed(6)),r.pc(3),r.pc(2),r.own(3),r.own(0),cmpLine(b,{z:1})]));""")
    assert out[0] == "b" and out[1] == [None, 100, None, 110] and out[2] == pytest.approx(10) and out[3] is None
    assert out[4] == pytest.approx(20) and out[5] is None and out[6] is None


@needs_node
def test_keep_dates_across_period_and_stock():
    code = (GEO + "var _v5={},BY={};const v5Bars=p=>BY[p];" + _between(D35E, "function v5Keep(){", "/* ── 疊加比較")
            + """const D=[],W=[];for(let i=0;i<700;i++){const d=new Date(Date.UTC(2024,7,26)+i*864e5),w=d.getUTCDay();if(w===0||w===6)continue;const s=d.toISOString().slice(0,10);D.push({d:s});
        if(w===1)W.push({k:s,d:s});W[W.length-1].d=s;}BY={d:D,w:W};const out=[];
      const run=(vw,per,pv)=>{_v5={per,_vw:vw,_pv:pv};v5Keep();return [_v5.zn,_v5.zend];};
      /* 畫面最右一格（含留白 mg 格）是哪一天 */
      const last=(vw,per)=>{const [n,z]=run(vw,per),A=BY[per];return A[A.length-1-z+v5Mg(n)].d;};
      const v={per:'d',zn:60,a:'2026-02-02',b:'2026-04-24'},v0={per:'d',zn:66,a:'2026-04-01',b:null};
      out.push(run({per:'d',zn:null,a:'2026-03-02',b:null},'w'),run({per:'d',zn:1e9,a:'2025-01-06',b:null},'w'),run(v,'w'),last(v,'w'),run(v,'d')[0],last(v,'d'),run(null,'d'));
      const pv={};const w=run(v0,'w',pv);out.push(w,run({per:'w',zn:w[0],a:'2025-10-01',b:null},'d',pv));
      out.push(run({per:'d',zn:60,a:'2020-01-01',b:'2020-04-24'},'d')[1]===D.length-60);process.stdout.write(JSON.stringify(out));""")
    a, b, c, cl, dn, dl, f, w0, back, old = _node(code)
    assert a == [None, 0] and b == [1e9, 0] and f == [None, 0]
    assert c[0] == 40 and cl == dl == "2026-04-24" and dn == 60        # 換週期最少看 40 根，右緣仍停在同一天
    assert w0 == [40, 0] and back == [66, 0]                             # 換回來恢復原本的根數
    assert old                                                          # 比資料還早的日期：停在最舊一段
