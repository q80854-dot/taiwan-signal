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


def test_empty_list_is_kept_so_deleting_all_works():
    assert members._sanitize_prefs({"radar": []}) == {"radar": []}
    assert members._sanitize_prefs({"radar": "x"}) == {"radar": []}


def test_largest_prefs_still_fit_the_column_limit():
    """超過上限會被截斷成壞掉的 JSON，下次讀出來整份設定都不見。"""
    big = {"n": "名" * 30, "p": "growthgrowth", "s": "產" * 30, "m": "TSE", "y": -99999.99, "e": -99999.99, "d": -99999.99,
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
    assert now[1] == {"fp": "growth", "sec": "半導體業", "mk": "", "c": {"yoy": 30, "pe": None, "yld": None}}
    assert now[2].startswith("半導體業") and len(now[2]) <= 12


def test_refuses_to_save_before_account_list_is_known():
    r = _run(SAVED + "MyPrefs._ok=false;MyPrefs._server=null;console.log(JSON.stringify([f7SvPut([{n:'新'}]),put,loads,msg.length]))")
    assert r == [False, [], 1, 1]
    clear = _block(MEMBERS, "function clearPrivateState()", "\n}")
    assert "MyPrefs._ok=false;MyPrefs._server=null;MyPrefs._dirty=null" in clear
