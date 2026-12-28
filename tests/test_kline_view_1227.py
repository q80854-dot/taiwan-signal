"""K 線第 4 階段（12/27）：圖形種類、刻度、成交量分布、型態、缺口、回放、季 K、顯示設定。
公式用 Node 跑前端原始碼，對照手算的小例子。"""
import drawings
import members
from tests._appsrc import dashboard_part
from tests.test_kline_indicators_1224 import LIB, PREFS, S, _between, _fn, _line, _node, needs_node

F = dashboard_part("35f-kline-view.js")
CHART = dashboard_part("35a-research-v5-chart.js")
V = (LIB + _line(dashboard_part("30-core.js"), "function kUp(") + "\n" + _line(S, "const v5Num=") + _between(S, "const v5Ticks=", "const v5TkF=")
     + _between(F, "const KLV={", "/* 和指標一樣依同一份"))


def _v(expr, pre=""):
    return _node(V + pre + f"process.stdout.write(JSON.stringify({expr}));")


@needs_node
def test_heikin_ashi_by_hand():
    a = _v("KLV.ha([{d:'a',o:10,h:14,l:8,c:12,v:1},{d:'b',o:12,h:15,l:11,c:14,v:2}])")
    assert (a[0]["o"], a[0]["c"], a[0]["h"], a[0]["l"]) == (11, 11, 14, 8)
    assert (a[1]["o"], a[1]["c"], a[1]["h"], a[1]["l"]) == (11, 13, 15, 11) and a[1]["v"] == 2


@needs_node
def test_volume_profile_keeps_total_and_finds_heaviest_price():
    p, tot = _v("(()=>{const p=KLV.vp([{o:1,c:2,h:10,l:0,v:100},{o:5,c:4,h:5,l:4,v:300}],10);return [p,p.s.reduce((a,b)=>a+b,0)];})()")
    assert abs(tot - 400) < 1e-6 and p["poc"] == 4 and p["a"] <= 4 <= p["z"]
    assert abs(sum(p["s"][p["a"]:p["z"] + 1])) >= 280                       # 至少涵蓋七成
    assert _v("KLV.vp([{o:1,c:2,h:3,l:1,v:0},{o:1,c:2,h:3,l:1,v:null}],10)") is None      # 沒有量就不畫，不補假值


@needs_node
def test_price_ticks_are_round_and_inside():
    for lo, hi, n in ((436.2, 482.9, 6), (9.13, 11.82, 5), (1010, 2310, 6)):
        t = _v(f"KLV.pt({lo},{hi},{n},false)")
        step = {round(b - a, 6) for a, b in zip(t, t[1:])}
        assert len(step) == 1 and 3 <= len(t) <= 14 and lo <= t[0] and t[-1] <= hi, t
    t = _v("KLV.pt(20,900,6,true)")
    assert t[0] >= 20 and t[-1] <= 900 and len(t) >= 4 and t == sorted(t)


@needs_node
def test_time_ticks_sit_on_period_starts_without_overlap():
    pre = """const b=[];for(let t=Date.UTC(2025,10,3);t<Date.UTC(2026,2,20);t+=864e5){const g=new Date(t).getUTCDay();if(g&&g<6)b.push({d:new Date(t).toISOString().slice(0,10)});}"""
    r = _v("KLV.tt(b,i=>i*7,50,0,9999).map(t=>[b[t.i].d,t.w,t.i])", pre)
    assert ["2026-01-01", 5] in [x[:2] for x in r]
    assert all((b[2] - a[2]) * 7 >= 50 for a, b in zip(r, r[1:]))
    assert _v("[KLV.tl('2026-01-02',5,'d'),KLV.tl('2026-03-02',3,'d'),KLV.tl('2026-04-01',4,'q'),KLV.tl('2026-03-09',2,'d')]") == ["2026", "3月", "Q2", "03/09"]


@needs_node
def test_patterns_need_a_prior_trend():
    pre = """const dn=[...Array(20)].map((_,i)=>({d:'x',o:101-i,c:100-i,h:101.3-i,l:99.7-i,v:1})),last=dn[19];
      const eng=[...dn,{d:'y',o:last.c-.2,c:last.o+.6,h:last.o+.8,l:last.c-.4,v:1}];
      const flat=[...Array(20)].map((_,i)=>({d:'x',o:100.5-(i%2),c:99.5+(i%2),h:101,l:99,v:1})),fe=[...flat,{d:'y',o:99,c:101.5,h:101.6,l:98.9,v:1}];"""
    r = _v("[KLV.pat(eng).filter(p=>p.i===20),KLV.pat(fe).filter(p=>p.i===20&&p.s>0&&p.t==='吞')]", pre)
    assert [(p["s"], p["n"]) for p in r[0]] == [(1, "多頭吞噬")] and r[1] == []


@needs_node
def test_gap_kept_until_filled():
    g = _v("KLV.gap([{h:10,l:9},{h:13,l:11},{h:14,l:12},{h:13,l:9.5},{h:9,l:8}])")
    assert g == [{"i": 4, "lo": 9, "hi": 9.5, "s": -1}]            # 第 1 個缺口（10～11）在第 4 根補上了


@needs_node
def test_view_prefs_roundtrip_defaults_and_bad_values():
    r = _node(PREFS + """const g=v=>KlPrefs.parse('5|vol|ma|0||||'+v).vo;
      const p=KlPrefs.parse('5|vol|ma|0||||tha+vp+pc+nohl+m420+s120'),q=KlPrefs.parse('5,20|vol+macd|boll+ma|1');
      process.stdout.write(JSON.stringify([p.vo,KlPrefs.parse(KlPrefs.str(p)).vo,q.vo,KlPrefs.str(q),g('tevil+m99+s999+zz'),KlPrefs.str(p)]));""")
    vo, back, old, olds, bad, s = r
    assert vo == {"t": "ha", "hl": 0, "vp": 1, "pa": 0, "gp": 0, "pc": 1, "m": 420, "s": 120} == back
    assert old == bad == {"t": "k", "hl": 1, "vp": 0, "pa": 0, "gp": 0, "pc": 0, "m": 0, "s": 0}   # 舊格式與亂值都回預設
    assert olds == "5,20|vol+macd|boll+ma|1" and members._sanitize_prefs({"kline": s})["kline"] == s


@needs_node
def test_replay_never_shows_later_days_and_quarters_group():
    bars = _fn(S, "function v5Bars(per,dd){")
    code = """var _v5={rp:null,d:{ohlcv:[],ohlcv_long:[]}};const R=[];for(let t=Date.UTC(2025,0,2);t<Date.UTC(2026,8,30);t+=864e5){const g=new Date(t).getUTCDay();if(g&&g<6)R.push(new Date(t).toISOString().slice(0,10));}
      const f=k=>R.map((_,i)=>k+i);_v5.d.ohlcv_long=_v5.d.ohlcv={dates:R,opens:f(100),highs:f(102),lows:f(99),closes:f(101),volumes:R.map(()=>10)};""" + _line(S, "const v5Num=") + bars
    out = _node(code + """const q=v5Bars('q');_v5.rp={d:'2026-02-10'};const D=v5Bars('d'),W=v5Bars('w'),M=v5Bars('m');
      process.stdout.write(JSON.stringify([q.map(x=>x.k||x.d),D[D.length-1].d,M[M.length-1].c===D[D.length-1].c,W[W.length-1].c===D[D.length-1].c,q.length]));""")
    assert out[1] == "2026-02-10" and out[2] is True and out[3] is True and out[4] == 6    # 第一季資料不完整，不畫


def test_replay_hides_future_levels_and_drawings_keep_real_last_day():
    assert "const lv=per==='d'&&!_v5.rp?" in CHART                    # 支撐、壓力是用最新資料算的，回放時不畫
    assert "klvFull('d')" in dashboard_part("35d-kline-draw.js") and "b=klvFull('d')" in dashboard_part("35b-research-v5-data.js")
    assert "window._curPage!=='instrument'" in F and "document.hidden" in F       # 離開頁面就停


def test_layout_accepts_quarter():
    ok = drawings.clean_layouts([{"n": "季", "k": "5|vol|ma|0", "per": "q"}], lambda s: s)
    assert ok and ok[0]["per"] == "q"


def test_estimates_are_labelled():
    assert "（估算）" in F and "沒有逐筆成交資料" in F and "不代表買賣建議" in F and "平均 K 是計算值" in F


def test_default_chart_is_clean_and_controls_fit_one_row():
    """站主 12/27：「不要讓人家看得太眼花繚亂，有需要的話再去新增」。"""
    v5, chart, dlg = (dashboard_part(x) for x in ("35-research-v5.js", "35a-research-v5-chart.js", "35c-kline-indicators.js"))
    assert "DEF:{mas:[5,20,60],ovs:['ma'],subs:['vol']" in v5              # 預設只有均線＋成交量
    ctl = chart[chart.index("const ctl="):chart.index("const foot=")]
    for x in ("zoom", "ovTg", "subSel", "cmpSel", "goTo"):
        assert x not in ctl, x                                              # 上面那一列不放這些
    assert "const KL_FAV=['ma','boll','vol','kd','macd','rsi','inst'];" in dlg and "cat:'fav'" in dlg
