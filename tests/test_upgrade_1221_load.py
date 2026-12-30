"""2026-12-21 升級批次一：前端／載入三件事（E02、E12、E13）。

- E02：總覽加權指數卡在日線還沒到、後端回 pending、讀取失敗時，開／高／低／量比全是「—」且沒有說明。
       改成分狀態：讀取中（文字）／向證交所讀取中（6～10 秒自動再讀，最多 10 次，只在總覽頁）／讀取失敗（附原因）／
       沿用舊日線（標「沿用 HH:MM 取得的日線」）。
- E12：「N/M 項最新」只代表資料日期到了，不代表來源健康 → 改寫「資料日期 N/M 到齊」。
- E13：策略學習頁等 /api/learning 與 /api/admin/shadow 兩支都回來才顯示（完整重算約 40 秒，首次只看到標題）。
       前端：立刻顯示、各區「讀取中」、兩支各自渲染、失敗只該區顯示錯誤＋重試、load_pending 每 5 秒再試最多 12 次。
       後端：api_learning 改走 _bounded_payload（有上一份就回並標 computed_at＋stale、背景重算；沒有就 503 load_pending）。
"""
import json
import shutil
import subprocess
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from tests._appsrc import dashboard_part

NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="需要 node 執行前端程式")


def _node(code: str):
    r = subprocess.run([NODE, "-e", code], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr + r.stdout
    return json.loads(r.stdout.strip().splitlines()[-1])


# ───────────────────────── E02：總覽加權指數卡 ─────────────────────────
_OV_HARNESS = r"""
const vm=require('vm');
const SRC=%SRC%;
const els={};
const mk=id=>({id,innerHTML:'',textContent:'',style:{},hidden:false,className:'',dataset:{},
  classList:{toggle(){},add(){},remove(){},contains(){return false;}},getContext(){return null;},addEventListener(){}});
const timers=[];
const ctx={console,Math,JSON,Date,Number,String,Array,Object,isFinite,Promise,Intl,setImmediate,
  window:{_curPage:'overview',addEventListener(){}},
  document:{getElementById:id=>els[id]||(els[id]=mk(id)),querySelector:()=>null,querySelectorAll:()=>[],
    documentElement:{classList:{contains:()=>false}},hidden:false,addEventListener(){}},
  setInterval:()=>0,setTimeout:(f,ms)=>{timers.push({f,ms});return timers.length;},clearTimeout:()=>{},
  escH:s=>String(s==null?'':s),safe:(s,d)=>s==null||s===''?(d==null?'—':d):String(s),v5C:()=>'',
  toTaipeiHM:iso=>{if(!iso)return null;const d=new Date(iso);if(isNaN(d.getTime()))return null;const t=new Date(d.getTime()+8*3600e3);
    return String(t.getUTCHours()).padStart(2,'0')+':'+String(t.getUTCMinutes()).padStart(2,'0');}};
vm.createContext(ctx);
vm.runInContext(SRC,ctx);
const run=s=>vm.runInContext(s,ctx);
const html=()=>els['v4o-ix']?els['v4o-ix'].innerHTML:'';
const tick=()=>new Promise(r=>setImmediate(r));
(async()=>{const out={};
%BODY%
process.stdout.write('\n'+JSON.stringify(out));})().catch(e=>{console.error(e&&e.stack||e);process.exit(1);});
"""

_SER = [{"d": f"2026-12-{d:02d}", "o": 100 + d, "h": 110 + d, "l": 90 + d, "c": 105 + d, "v": 1e11 + d}
        for d in range(1, 19)]


def _ov(body: str):
    src = dashboard_part("41-overview.js")
    return _node(_OV_HARNESS.replace("%SRC%", json.dumps(src)).replace("%BODY%", body))


@needs_node
def test_e02_index_card_not_loaded_shows_loading_text_not_bare_dash():
    out = _ov("run('_v3Hist=null');ctx.document.getElementById('v4o-ix');run('v4oIndex()');out.h=html();")
    h = out["h"]
    assert "讀取中" in h, h
    for lab in ("開盤", "最高", "最低", "量比 5 日"):
        assert f"{lab}<b>—</b>" not in h and f'{lab}<b class="">—</b>' not in h, (lab, h)


@needs_node
def test_e02_index_card_pending_explains_and_retries_with_limit_only_on_overview():
    body = r"""
run(`_v3Hist={ok:false,load_failed:true,pending:true,error:'加權指數日線向證交所讀取中，請稍後重試',series:[]}`);
ctx.document.getElementById('v4o-ix');
let loads=0;ctx.__load=()=>{loads++;};
run(`v3LoadHist=async()=>{__load();return _v3Hist;}`);
run('v4oIndex()');out.h=html();out.first=timers.map(t=>t.ms);
run('v4oIndex()');out.afterSecond=timers.length;            // 已排一次就不重複排
// 一直 pending：最多自動再讀 10 次
for(let i=0;i<20&&timers.length;i++){const t=timers.shift();t.f();await tick();await tick();}
out.loads=loads;out.left=timers.length;out.hEnd=html();
// 離開總覽：計時到了也不再讀
run(`_v4oIx.n=0`);run('v4oIndex()');
ctx.window._curPage='market';const t2=timers.shift();if(t2){t2.f();await tick();}
out.loadsAway=loads;
"""
    out = _ov(body)
    assert "加權指數日線向證交所讀取中" in out["h"], out["h"]
    assert len(out["first"]) == 1 and 6000 <= out["first"][0] <= 10000, out["first"]
    assert out["afterSecond"] == 1
    assert 1 <= out["loads"] <= 10, out["loads"]
    assert out["left"] == 0
    assert "加權指數日線向證交所讀取中" in out["hEnd"] or "稍後" in out["hEnd"]
    assert out["loadsAway"] == out["loads"], "不在總覽頁時不應再讀"


@needs_node
def test_e02_index_card_failure_shows_reason():
    out = _ov("run(`_v3Hist={ok:false,error:'HTTP 500 證交所連線逾時',series:[]}`);ctx.document.getElementById('v4o-ix');"
              "run('v4oIndex()');out.h=html();out.t=timers.length;")
    assert "讀取失敗" in out["h"] and "HTTP 500 證交所連線逾時" in out["h"], out["h"]


@needs_node
def test_e02_v3loadhist_network_error_is_reported_not_silent():
    out = _ov("ctx.fetch=async()=>{throw new Error('Failed to fetch');};run('_v3Hist=null');ctx.document.getElementById('v4o-ix');"
              "await run('v3LoadHist()');run('v4oIndex()');out.h=html();")
    assert "讀取失敗" in out["h"] and "Failed to fetch" in out["h"], out["h"]


@needs_node
def test_e02_index_card_stale_daily_is_labeled_with_fetch_time_and_data_unchanged():
    ts = 1766300000            # 後端 _INDEX_LAST_GOOD 的取得時間（epoch 秒）
    hm = datetime.fromtimestamp(ts, timezone(timedelta(hours=8))).strftime("%H:%M")
    body = ("run(`_v3Hist=" + json.dumps({"ok": True, "stale": True, "fetched_at": ts, "series": _SER}) + "`);"
            "ctx.document.getElementById('v4o-ix');run('v4oIndex()');out.h=html();"
            "run(`_v3Hist=" + json.dumps({"ok": True, "series": _SER}) + "`);run('v4oIndex()');out.fresh=html();")
    out = _ov(body)
    assert f"沿用 {hm} 取得的日線" in out["h"], out["h"]
    assert "沿用" not in out["fresh"]
    assert "開盤<b>118.00</b>" in out["fresh"] and "開盤<b>118.00</b>" in out["h"]   # 有資料時數字照舊


# ───────────────────────── E12：資料日期 N/M 到齊 ─────────────────────────
def test_e12_no_more_items_latest_wording():
    for part in ("38-misc-fundamentals.js", "42-today-history.js"):
        assert "項最新" not in dashboard_part(part), part
    s42 = dashboard_part("42-today-history.js")
    i = s42.index("function updateStatusBar(")
    body = s42[i:s42.index("\n}", i)]
    # 12/24 P0-3：「資料日期 9/9 到齊」會被讀成 9 月 9 日，改寫成「資料 9 項中 9 項已更新」（語意不變：只代表資料日期）
    assert "setEl('sb-fresh',L.length?`${L.length} 項中 ${ok} 項已更新`:'暫時無法讀取')" in body   # 12/28：前面的「資料：」寫在版面；空清單不顯示「0 項中 0 項」
    assert "到齊" not in body


@needs_node
def test_e12_sidebar_text_is_data_date_only():
    s = dashboard_part("38-misc-fundamentals.js")
    fn = s[s.index("function sb9Fresh("):s.index("function is9Remember(")]
    code = ("const T={};const setEl=(id,t)=>{T[id]=t;};const document={getElementById:()=>({classList:{toggle(){}}})};"
            + fn + "const r=[];sb9Fresh(0,{items:[{status:'ok'},{status:'unknown'},{status:'ok'}]});r.push(T['sb9-fresh']);"
            "sb9Fresh(0,{items:[{status:'ok'},{status:'ok'}]});r.push(T['sb9-fresh']);"
            "sb9Fresh(1,{items:[{status:'ok'},{status:'late'}]});r.push(T['sb9-fresh']);"
            "process.stdout.write(JSON.stringify(r));")
    r = _node(code)
    assert r[0] == "資料 3 項中 2 項已更新"
    assert r[1] == "資料 2 項中 2 項已更新"          # 不再寫「資料正常」（那是來源健康的語意）
    assert r[2] == "1 項延遲"


# ───────────────────────── E13：策略學習頁（前端） ─────────────────────────
_LRN_HARNESS = r"""
const vm=require('vm');
const SRC=%SRC%;
const els={};
const mk=id=>({id,innerHTML:'',textContent:'',style:{display:'none'},hidden:false});
const timers=[];const rendered=[];
const ctx={console,Math,JSON,Date,Number,String,Array,Object,Promise,setImmediate,
  window:{_curPage:'learning'},
  document:{getElementById:id=>els[id]||(els[id]=mk(id)),querySelectorAll:()=>[]},
  setTimeout:(f,ms)=>{timers.push({f,ms});return timers.length;},
  setHtml:(id,h)=>{ctx.document.getElementById(id).innerHTML=h;},setEl:(id,t)=>{ctx.document.getElementById(id).textContent=t;},
  esc2:s=>String(s==null?'':s),escH:s=>String(s==null?'':s),safe:s=>String(s==null?'':s),
  adGuard:async()=>true,adGate:()=>{rendered.push('gate');},adAuthed:false,adAfter:null,
  loadScoreCalib(){},loadFactorIC(){},loadShadowStrategies(){},tsCtx:()=>Promise.resolve(),tsCtxLine:()=>'',lrnClampSync(){},
  adRender:(d,o)=>rendered.push('both'),adRenderLearning:d=>rendered.push('learning'),adRenderShadow:o=>rendered.push('shadow'),
  adRenderProgress:(d,o)=>rendered.push('progress')};
vm.createContext(ctx);
vm.runInContext(SRC,ctx);
const run=s=>vm.runInContext(s,ctx);
const tick=async(n=4)=>{for(let i=0;i<n;i++)await new Promise(r=>setImmediate(r));};
const resp=(status,body)=>Promise.resolve({ok:status>=200&&status<300,status,json:async()=>body});
(async()=>{const out={};
%BODY%
process.stdout.write('\n'+JSON.stringify(out));})().catch(e=>{console.error(e&&e.stack||e);process.exit(1);});
"""


def _lrn_src():
    s = dashboard_part("39-learning-positions.js")
    a = s.find("/* 12/21 E13")
    if a < 0:
        a = s.index("async function fetchLearning(")
    b = s.index("// ★ 2026-11-11 P2-E §8.5", a)
    return s[a:b]


def _lrn(body: str):
    return _node(_LRN_HARNESS.replace("%SRC%", json.dumps(_lrn_src())).replace("%BODY%", body))


@needs_node
def test_e13_learning_page_shows_main_at_once_and_renders_shadow_while_learning_is_slow():
    body = r"""
ctx.fetch=url=>String(url).startsWith('/api/learning')?new Promise(()=>{}):resp(200,{runs:[],alerts:[]});
run('fetchLearning()');await tick(8);
out.main=els['ad-main'].style.display;out.rendered=rendered.slice();
out.loading=Object.values(els).map(e=>e.innerHTML+e.textContent).join('|');
"""
    out = _lrn(body)
    assert out["main"] == "block", out
    assert "shadow" in out["rendered"] and "learning" not in out["rendered"] and "both" not in out["rendered"]
    assert "讀取中" in out["loading"]


@needs_node
def test_e13_learning_load_pending_retries_every_5s_max_12_only_on_learning_page():
    body = r"""
let n=0;
ctx.fetch=url=>{if(String(url).startsWith('/api/learning')){n++;return resp(503,{code:'load_pending',load_failed:true,pending:true});}
  return resp(200,{runs:[]});};
run('fetchLearning()');await tick(8);
out.first=timers.map(t=>t.ms);
for(let i=0;i<30&&timers.length;i++){const t=timers.shift();t.f();await tick(8);}
out.n=n;out.text=Object.values(els).map(e=>e.innerHTML+e.textContent).join('|');
// 不在策略學習頁：計時到了不再打
const before=n;timers.length=0;run('fetchLearning()');await tick(8);const n1=n;
ctx.window._curPage='overview';for(let i=0;i<5&&timers.length;i++){const t=timers.shift();t.f();await tick(8);}
out.away=n-n1;out.started=n1-before;
"""
    out = _lrn(body)
    assert out["first"] and all(ms == 5000 for ms in out["first"]), out["first"]
    assert out["n"] == 13, out["n"]                # 第一次＋最多 12 次自動再試
    assert "重試" in out["text"]                     # 用完次數後顯示錯誤與重試鍵
    assert out["started"] == 1 and out["away"] == 0


@needs_node
def test_e13_learning_failure_only_affects_its_section():
    body = r"""
ctx.fetch=url=>String(url).startsWith('/api/learning')?resp(500,{error:'統計計算失敗'}):resp(200,{runs:[]});
run('fetchLearning()');await tick(8);
out.main=els['ad-main'].style.display;out.rendered=rendered.slice();
out.text=Object.values(els).map(e=>e.innerHTML+e.textContent).join('|');
"""
    out = _lrn(body)
    assert out["main"] == "block"
    assert "shadow" in out["rendered"]
    assert "統計計算失敗" in out["text"] and "重試" in out["text"]


@needs_node
def test_e13_both_ok_renders_progress_once_both_arrive():
    body = r"""
ctx.fetch=url=>String(url).startsWith('/api/learning')?resp(200,{generated_at:'2026-12-21 10:00:00',progress:{}}):resp(200,{runs:[]});
run('fetchLearning()');await tick(10);
out.rendered=rendered.slice();
"""
    out = _lrn(body)
    assert {"learning", "shadow", "progress"} <= set(out["rendered"]), out


def test_e13_adrender_split_keeps_progress_block_intact():
    s = dashboard_part("39-learning-positions.js")
    for fn in ("function adRenderLearning(d){", "function adRenderShadow(o){", "function adRenderProgress(d,o){"):
        assert fn in s, fn
    i = s.index("function adRenderProgress(d,o){")
    blk = s[i:s.index("\nfunction ", i + 10)]
    assert "o.delivery" in blk and "setHtml('lr-progress'" in blk
    i = s.index("async function fetchLearning(")
    blk = s[i:s.index("\n}", i)]
    assert "Promise.all([fetch('/api/learning'" not in blk


# ───────────────────────── E13：策略學習頁（後端） ─────────────────────────
@pytest.fixture()
def owner(monkeypatch):
    import app as app_module
    import members
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "cid.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "secret-for-test")
    members._ready["ok"] = False
    app_module.app.config["TESTING"] = True
    app_module._RATE.clear()
    app_module._RESP_CACHE.clear()
    c = app_module.app.test_client()
    sub = "u-" + uuid.uuid4().hex[:8]
    members.upsert_member(sub, "owner-default@example.test", "u")
    c.set_cookie(members.COOKIE, members.sign({"sub": sub, "exp": int(time.time()) + 3600}))
    yield c
    app_module._RESP_CACHE.clear()


def _drain():
    import req_budget
    for _ in range(200):
        if not req_budget.status()["inflight"]:
            return
        time.sleep(0.05)


def test_e13_api_learning_cold_start_returns_503_load_pending(owner, monkeypatch):
    import learning
    import req_budget
    monkeypatch.setattr(req_budget, "SCALE", 1.0, raising=False)
    gate = threading.Event()

    def slow():
        gate.wait(15)
        return {"generated_at": "2026-12-21 10:00:00", "progress": {"days": 1}}
    monkeypatch.setattr(learning, "build_report", slow)
    try:
        t0 = time.time()
        r = owner.get("/api/learning")
        dt = time.time() - t0
        assert r.status_code == 503, (r.status_code, r.get_data(as_text=True)[:200])
        assert r.get_json().get("code") == "load_pending"
        assert dt < 9, dt
    finally:
        gate.set()
        _drain()


def test_e13_api_learning_second_request_returns_stale_within_8s(owner, monkeypatch):
    import app as A
    import learning
    import req_budget
    monkeypatch.setattr(req_budget, "SCALE", 1.0, raising=False)
    gate = threading.Event()
    calls = []

    def build():
        calls.append(1)
        if len(calls) == 1:
            return {"generated_at": "2026-12-21 10:00:00", "progress": {"days": 3}}
        gate.wait(15)
        return {"generated_at": "2026-12-21 10:05:00", "progress": {"days": 4}}
    monkeypatch.setattr(learning, "build_report", build)
    try:
        r1 = owner.get("/api/learning")
        assert r1.status_code == 200
        j1 = r1.get_json()
        assert j1["progress"]["days"] == 3 and j1.get("computed_at") and not j1.get("stale")
        # 模擬 60 秒後：回應快取與記住結果的新鮮期都過了
        A._RESP_CACHE.clear()
        for k in list(A._VIEW_LAST):
            ts, v = A._VIEW_LAST[k]
            A._VIEW_LAST[k] = (ts - 120, v)
        t0 = time.time()
        r2 = owner.get("/api/learning")
        dt = time.time() - t0
        assert dt < 8, dt
        assert r2.status_code == 200
        j2 = r2.get_json()
        assert j2.get("stale") is True and j2["computed_at"] == j1["computed_at"]
        assert j2["progress"]["days"] == 3                 # 沿用上一份，資料不變、不造假
        assert len(calls) == 2                              # 背景重算已排入
        # 沿用的回應不可被回應快取記住（背景算完後下一次就拿新的）
        gate.set()
        _drain()
        j3 = owner.get("/api/learning").get_json()
        assert j3["progress"]["days"] == 4 and not j3.get("stale")
    finally:
        gate.set()
        _drain()
