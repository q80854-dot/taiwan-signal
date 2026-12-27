"""2026-12-27 個股研究頁改版：共用小圖、法人堆疊、大戶走勢（實際用 node 執行分段檔，不只比對字串）。"""
import json
import os
import subprocess

from tests._appsrc import dashboard_part

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PARTS = ["35-research-v5.js"]     # 連同 35a～35j 一起讀
PRE = """
const el=()=>({style:{},dataset:{},appendChild(){},querySelectorAll:()=>[],classList:{add(){},toggle(){},contains:()=>!!globalThis.OWNER},setAttribute(){}});
globalThis.window=globalThis;globalThis.document={getElementById:()=>null,querySelector:()=>null,querySelectorAll:()=>[],createElement:el,head:el(),documentElement:el(),addEventListener(){}};
globalThis.localStorage={getItem:()=>null,setItem(){}};
globalThis.addEventListener=()=>{};
const escH=s=>String(s).replace(/[&<>"']/g,c=>'&#'+c.charCodeAt(0)+';'),jsA=s=>String(s),escA=s=>String(s),safeU=s=>s;
const wlStar=()=>'',fmtMinguoYM=v=>v,rocP=v=>v,x6Md=v=>v,x6Pct=v=>v,x8Date=v=>String(v||'').slice(0,10),x8ResL=v=>v,v4oAv=()=>'',v3Arr=()=>'',v3MonthsBack=(d,m)=>{const t=new Date(d+'T00:00:00Z');t.setUTCMonth(t.getUTCMonth()-m);return t.toISOString().slice(0,10);};
const todayISO=()=>'2026-12-24';var _me=null,_v3Hist=null,_wl=[];const v3LoadHist=()=>Promise.resolve();
const text=h=>h.replace(/<[^>]+>/g,' ').replace(/\\s+/g,' ');
"""


def run(expr, pre=""):
    """載入個股研究相關分段後執行 expr，回傳 JSON。"""
    src = "\n".join(dashboard_part(p) for p in PARTS)
    p = subprocess.run(["node", "-"], input=PRE + src + "\n" + pre + "\nconsole.log(JSON.stringify(" + expr + "));",
                       capture_output=True, text=True, timeout=60, cwd=ROOT)
    assert p.returncode == 0, p.stderr[-1500:]
    return json.loads(p.stdout.strip().splitlines()[-1])


DAYS = ["2026-12-%02d" % d for d in (17, 18, 21, 22, 23, 24)]


def _inst(skip=()):
    v = {d: (100 * (i - 2), 10, -5) for i, d in enumerate(DAYS)}
    return [{"date": d, "foreign": f, "trust": t, "dealer": e, "total": f + t + e} for d, (f, t, e) in v.items() if d not in skip][::-1]


def _set(**kw):
    d = {"code": "2330", "ticker": "2330.TW", "info": {"code": "2330"}, "trading_days": DAYS, "inst": {"days": _inst()},
         "ohlcv": {"dates": DAYS, "closes": [10, 11, 12, 13, 14, 15]}}
    fm = kw.pop("fm", {"public_only": True})
    d.update(kw)
    return f"_v5.d={json.dumps(d)};_v5.fm={json.dumps(fm)};"


# ── P1-3 法人堆疊 ──
def test_flow_missing_day_is_blank_not_zero():
    r = run("[rsFlowDays(v5Inst(),20).map(x=>[x.date,x.miss||0,x.foreign??null]),_rmQ.length&&_rmQ[0].n,_rmQ[0].rd(3),_rmQ[0].P.length]",
            _set(inst={"days": _inst(skip=("2026-12-22",))}) + "rsFlowC();")
    assert [x[0] for x in r[0]] == DAYS and r[0][3] == ["2026-12-22", 1, None]
    assert r[1] == 6 and "沒有法人資料" in r[2] and r[3] == 2                   # 上：收盤價；下：法人


def test_flow_sentence_and_single_day():
    s = run("text(rsFlowSay(v5Inst()))", _set())
    assert "外資 連 3 買 （+600 張）" in s and "投信 連 6 買 （+60 張）" in s
    one = run("[text(rsFlowC()),_rmQ.length]", _set(ticker="6488.TWO", inst={"days": _inst()[:1]}))
    assert one[1] == 0 and "只提供最新一日" in one[0] and "+300" in one[0]           # 上櫃只有一日：不畫圖，數字照列


def test_flow_legend_keeps_at_least_one():
    r = run("[_v5.cfOff,_rmQ[_rmQ.length-1].P.slice(-1)[0].bars.length]",
            _set() + "v5Draw=()=>{};rsFlowTog('foreign');rsFlowTog('trust');rsFlowTog('dealer');rsFlowC();")
    assert r == [{"foreign": True, "trust": True}, 1]


def test_foreign_hold_research_source_is_never_shown():
    assert run("rsHold(_v5.fm)", _set(foreign_holding={"ratio": 41.2, "date": "20261224", "source": "finmind"}))["r"] is None
    assert run("rsHold(_v5.fm)", _set(foreign_holding={"ratio": 41.2, "date": "20261224"})) == {"r": 41.2, "d": "12/24", "c": None}
    src = open(os.path.join(ROOT, "routes", "research.py"), encoding="utf-8").read()
    i = src.index('_resolve("foreign_holding")')
    assert 'if _ro and (out.get("foreign_holding") or {}).get("source") == "finmind"' in src[i:i + 200]   # 後端就不送給會員


def test_backend_gives_sixty_days():
    src = open(os.path.join(ROOT, "routes", "research.py"), encoding="utf-8").read()
    assert "get_inst_dates(limit=65)" in src and "[:60]" in src and "range(100, -1, -1)" in src


# ── 共用小圖 ──
def test_chart_range_and_ticks():
    r = run("""[rmRange({zero:true,stack:true,bars:[{v:[5,null]},{v:[5,-4]}]},2),rmRange({lines:[{v:[null,null]}]},2),rmTicks([-900,8000],3)]""")
    assert r[0][0] < -4 and r[0][1] > 10 and r[1] is None
    assert min(r[2]) <= 0 < max(r[2]) and len(r[2]) >= 3


def test_strip_caps_outliers():
    h = run("[rmStrip([5,10,20,30,80,400],120,v=>String(v)),rmStrip([5,10,20,30,80,400],20,v=>String(v)),rmStrip(null,3,String)]")
    assert "&gt; " in h[0] and "left:100.0%" in h[0] and "第 95 百分位" in h[0]
    assert "&gt; " not in h[1] and h[2] == ""


# ── P1-9 大戶走勢 ──
def test_holder_weeks_break_at_missing_week():
    w = [{"date": "20261204", "big": 60, "k1000": 50}, {"date": "20261211", "big": 61, "k1000": 50}, {"date": "20261225", "big": 62, "k1000": None}]
    r = run(f"v5WkSlots({json.dumps(w)},new Map([['2026-12-10',9],['2026-12-24',12]])).map(x=>[x.miss||0,x.date||null,x.px??null])")
    assert r == [[0, "20261204", None], [0, "20261211", 9], [1, None, None], [0, "20261225", 12]]
