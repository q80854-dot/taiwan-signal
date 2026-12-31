"""基本面雷達：儲存篩選條件（12/27）。伺服器白名單、容量、帳號同步不互相覆蓋。"""
import json
import shutil
import subprocess

import pytest

import members
from tests._appsrc import dashboard_part

RADAR = dashboard_part("34a-radar.js")
MARKET = dashboard_part("34-radar-market.js")
MEMBERS = dashboard_part("37-members-watchlist.js")


def test_server_keeps_only_known_fields():
    row = {"n": "半導體<b>", "p": "growth", "s": "半導體業", "m": "TSE", "y": 30, "e": float("nan"), "d": float("inf"),
           "k": "yoy", "o": -1, "evil": "x"}
    assert members._sanitize_prefs({"radar": [row, {"n": ""}, 5, {"n": "空的", "p": "<1>", "m": "X", "y": True}]})["radar"] == [
        {"n": "半導體b", "p": "growth", "s": "半導體業", "m": "TSE", "y": 30, "k": "yoy", "o": -1}, {"n": "空的", "p": "all"}]


def test_every_number_condition_survives_the_server():
    """畫面能設的條件，存到帳號後都要讀得回來；代號由前端清單直接取，兩邊漏改一邊就會失敗。"""
    import re
    codes = re.findall(r"\['\w+','[^']+',[01],'[^']*','[^']+','(\w)','[^']+'\]", _block(RADAR, "const F7_C=[", "const f7CN"))
    assert len(codes) == 16 and set(codes) == set(members._RADAR_NUM)
    row = {"n": "全部", "p": "all", **{k: i / 2 + .5 for i, k in enumerate(codes)}}
    assert members._sanitize_prefs({"radar": [row]})["radar"] == [row]


FILT = ("var _me=null,_x7={fp:'all'},_f7={c:{}},_x7f=0;var v5F=(v)=>v,v5FP=v=>v,v5E=x=>x,v5S=x=>x,v5Yld=x=>x,x6Pct=x=>x,x6Md=x=>x,sb9Mobile=()=>false,localStorage={getItem:()=>null};\n"
        "const F7_P=[['all','全部','',()=>true]];\n")


def test_missing_column_is_not_shown_as_zero_matches():
    """有設的條件整欄沒資料時顯示「—」並說明，不寫成符合 0 檔；只缺一個市場時照列另一個市場並註明。"""
    js = FILT.replace("const F7_P=", "const f7MkName=m=>m==='TSE'?'上市':'上櫃',f7NA=()=>false;\nconst F7_P=") + _block(RADAR, "function f7Med(", "function f7When(") + _block(RADAR, "function f7Filt(", "/* 排序：") + _block(RADAR, "const F7_C=[", "const f7CN") + """
      _x7.f=[...Array(4)].map((_,i)=>({code:'T'+i,sector:'甲',mk:i%2?'TSE':'OTC',fs:i%2?3:null,ts:null}));
      const t=(c,mk)=>{_f7.c=c;_f7.mk=mk||'';return [f7NaNow(_x7.f),f7NoTxt(),f7Filt().length];};
      console.log(JSON.stringify([t({fs:2}),t({fs:2},'TSE'),t({fs:2},'OTC'),t({ts:1}),t({}),f7Cap('fs',15),f7Cap('yoy',15)]));"""
    assert _run(js) == [[False, "（上櫃外資連買資料暫時無法讀取）", 2], [False, "", 2], [True, "（外資連買資料暫時無法讀取）", 0], [True, "（投信連買資料暫時無法讀取）", 0], [False, "", 4], 10, 15]


def test_number_conditions_filter_and_missing_data_never_matches():
    """沒有資料、虧損沒有本益比、殖利率待核對的公司，都不算符合條件。"""
    js = FILT + _block(RADAR, "function f7Med(", "function f7When(") + _block(RADAR, "function f7Filt(", "const f7Tie=") + _block(RADAR, "const F7_C=[", "const f7CN") + """
      _x7.f=[...Array(6)].map((_,i)=>({code:'T'+i,sector:'甲',pe:10,pb:1,yoy:10,cum_yoy:20,gm:30,om:10,eps:2,cap:100,yield:4}));
      Object.assign(_x7.f[0],{gm:null,pe:null,pb:0,yield:20,yield_anomaly:true});Object.assign(_x7.f[1],{gm:55,pe:5,cap:900,eps:-1});
      const t=c=>f7Filt({fp:'all',c}).map(r=>r.code).join();
      console.log(JSON.stringify([t({gm:40}),t({gm:0}),t({pe:5}),t({pb:5}),t({per:0.6}),t({cap:500,gm:50}),t({eps:0}),t({yld:3}),t({yld:3,cum:21}),t({})]))"""
    rest = "T1,T2,T3,T4,T5"
    assert _run(js) == ["T1", rest, "T1", rest, "T1", "T1", "T0,T2,T3,T4,T5", rest, "", "T0," + rest]


def test_empty_list_is_kept_so_deleting_all_works():
    assert members._sanitize_prefs({"radar": []}) == {"radar": []}
    assert members._sanitize_prefs({"radar": "x"}) == {"radar": []}


def test_largest_prefs_still_fit_the_column_limit():
    """超過上限會被截斷成壞掉的 JSON，下次讀出來整份設定都不見。"""
    big = {"n": "名" * 30, "p": "growthgrowth", "s": "產" * 30, "m": "TSE", **{k: -99999.99 for k in members._RADAR_NUM},
           "k": "abcdefghij", "o": 1}
    p = members._sanitize_prefs({"kline": "9" * 3000, "radar": [big] * 20, "sort": {"k": "a" * 40, "d": 1}, "marketPalette": "intl",
                                 **{k: "字" * 80 for k in ("view", "sort_dir", "theme", "default_grp", "mobile", "density")}})
    assert len(p["radar"]) == members._RADAR_MAX
    assert len(json.dumps(p, ensure_ascii=False)) < members._PREF_MAX_BYTES


def _run(js):
    node = shutil.which("node")
    if not node:
        pytest.skip("沒有 node")
    out = subprocess.run([node, "-e", js], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr[:600]
    return json.loads(out.stdout)


def _block(src, start, end):
    i = src.index(start)
    return src[i:src.index(end, i)]


PREFS = ("var _mw={},window={},localStorage={setItem(){}},TS_H={},sent=[],reply={ok:true,status:200};function toast(){}\n"
         "let fetch=async(u,o)=>{if(o.method==='PUT')sent.push(JSON.parse(o.body).prefs);return reply;};\n"
         + _block(MEMBERS, "const MyPrefs={", "try{MyPrefs.load();}catch(e){}"))


def test_sync_sends_only_changed_keys_and_retries_failed_ones():
    js = PREFS + """(async()=>{MyPrefs._server={theme:'dark',radar:[{n:'舊'}]};
      MyPrefs.set({theme:'light'});clearTimeout(MyPrefs._t);await MyPrefs._flush();
      reply={ok:false,status:500};MyPrefs.set({radar:[]});clearTimeout(MyPrefs._t);await MyPrefs._flush();
      reply={ok:true,status:200};MyPrefs.set({kline:'5'});clearTimeout(MyPrefs._t);await MyPrefs._flush();
      console.log(JSON.stringify([sent,MyPrefs._dirty]));})()"""
    assert _run(js) == [[{"theme": "light"}, {"radar": []}, {"radar": [], "kline": "5"}], None]


SAVED = ("var _me={user:{}},_x7={fp:'growth',f:[]},_f7={q:'',sec:'半導體業',mk:'',c:{yoy:30,pe:null},sk:'yoy',sd:-1},msg=[],put=[],loads=0;"
         "function toast(t){msg.push(t)}var secS=x=>x,f7MkName=x=>x,f7SvDrawn=0,localStorage={getItem:()=>null,setItem(){}};\n"
         "var MyPrefs={_ok:true,_server:{},_loaded:true,load(){loads++},set(p){put.push(p);Object.assign(this._server,p)}};\n"
         + _block(MARKET, "const F7_P=[", "const F7_VAL=") + "\n"
         + _block(RADAR, "const F7_SV=8;", "function f7SvDraw()"))


def test_saved_entry_round_trips_and_matches_server_whitelist():
    now = _run(SAVED + "const x=f7SvNow('成長');console.log(JSON.stringify([x,f7SvSt(x),f7SvName()]))")
    assert members._clean_radar([now[0]]) == [now[0]]
    assert now[1] == {"fp": "growth", "sec": "半導體業", "mk": "", "c": {"yoy": 30}}
    assert now[2].startswith("半導體業") and len(now[2]) <= 12


def test_refuses_to_save_before_account_list_is_known():
    r = _run(SAVED + "MyPrefs._ok=false;MyPrefs._server=null;console.log(JSON.stringify([f7SvPut([{n:'新'}]),put,loads,msg.length]))")
    assert r == [False, [], 1, 1]
    clear = _block(MEMBERS, "function clearPrivateState()", "\n}")
    assert "MyPrefs._ok=false;MyPrefs._server=null;MyPrefs._dirty=null" in clear


def test_home_page_choice_whitelist_matches_both_sides():
    """打開網站先看哪一頁（12/31）：伺服器只收畫面上有的那幾頁，兩邊清單要相同。"""
    import re
    misc = dashboard_part("38-misc-fundamentals.js")
    front = re.findall(r"\['(\w+)','[^']+'\]", misc.split("const HOME_PG=[", 1)[1].split("];", 1)[0])
    assert tuple(front) == members._PREF_HOME
    assert members._sanitize_prefs({"home": "watchlist"}) == {"home": "watchlist"}
    for bad in ("diag", "x' onclick=", 1, None, True):
        assert "home" not in members._sanitize_prefs({"home": bad})
