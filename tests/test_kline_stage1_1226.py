"""K 線第 1 階段（12/26）：同一指標多組、線的顏色與粗細、全螢幕。只改顯示，不動評分與策略。"""
import json

import members
from tests._appsrc import dashboard_part
from tests.test_kline_indicators_1224 import C35C, CHART, LIB, PREFS, _between, _node, needs_node

S = dashboard_part("35-research-v5.js")


@needs_node
def test_instances_and_styles_roundtrip_and_survive_backend():
    s = "5,20,60|macd+rsi+rsi.2|ma+boll+boll.2|0||boll.2,60,2.5+rsi.2,21,50|ma20,0,1,3+rsi.2,0,3,3"
    out = _node(PREFS + f"const p=KlPrefs.parse({json.dumps(s)});process.stdout.write(JSON.stringify([p,KlPrefs.str(p)]));")
    p, back = out
    assert back == s and p["subs"] == ["macd", "rsi", "rsi.2"] and p["ovs"] == ["ma", "boll", "boll.2"]
    assert p["prm"] == {"boll.2": [60, 2.5], "rsi.2": [21, 50]} and p["sty"] == {"ma20/0": [1, 3], "rsi.2/0": [3, 3]}
    assert members._sanitize_prefs({"kline": s})["kline"] == s


@needs_node
def test_bad_tokens_dropped_and_removed_instance_cleaned():
    s = ("5|rsi+obv.2+ichi.2+rsi.4+zz.2|ma+ichi.2|0||rsi.2,0,14+rsi.3,7+obv.2,3+kd.2,5,3,3"
         "|rsi,9,1,1+rsi,0,9,1+zz,0,1,1+ma999,0,1,1+rsi,1,2,0+kd.2,0,1,1")
    p, back = _node(PREFS + f"const p=KlPrefs.parse({json.dumps(s)});process.stdout.write(JSON.stringify([p,KlPrefs.str(p)]));")
    assert p["subs"] == ["rsi"] and p["ovs"] == ["ma"]                     # 一目、能量潮不能加組，第 4 組不收
    assert back == "5|rsi|ma|0|||rsi,1,2,0"                                 # 沒在用的組別，參數與樣式不留


@needs_node
def test_worst_case_with_instances_within_limit():
    r = _node(PREFS + """const prm={},sty={},subs=['srsi','srsi.2','srsi.3','macd'],ovs=[];
      KL_OVS.forEach(([k])=>{ovs.push(k);if(klMulti(k))ovs.push(k+'.2',k+'.3');});
      Object.entries(KL_PRM).forEach(([k,S])=>{prm[k]=S.p.map(([l,lo,hi,st])=>st>=1?hi-1:Number((hi-st).toFixed(4)));if(KlPrefs.chk(k,prm[k]))delete prm[k];});
      [...subs,...ovs].filter(klIdOk).forEach(k=>{if(prm[klB(k)])prm[k]=prm[klB(k)];});
      [395,396,397,398,399,400].forEach(n=>sty['ma'+n+'/0']=[8,3]);[...subs,...ovs].forEach(k=>{if(k!=='ma')(KL_LN[klB(k)]||[]).forEach((_,i)=>sty[k+'/'+i]=[8,3]);});
      const p={mas:[395,396,397,398,399,400],subs,ovs,log:true,prm,sty},s=KlPrefs.str(p),q=KlPrefs.parse(s);
      process.stdout.write(JSON.stringify([s,Object.keys(sty).length,Object.keys(q.sty).length,q.ovs.length===ovs.length,KL_STR_MAX]));""")
    s, want, got, ovs_ok, mx = r
    assert len(s) <= mx == members._KLINE_MAX and got == want and ovs_ok, len(s)
    assert members._sanitize_prefs({"kline": s})["kline"] == s


@needs_node
def test_second_group_computes_with_its_own_params():
    code = (LIB + PREFS + "var _v5={prm:{'rsi.2':[3,5]},_calc:{X:{}}};" + _between(C35C, "function klP(", "/* 均線顏色")
            + "const all=Array.from({length:60},(_,i)=>{const c=100+Math.sin(i/3)*8+i*.1;return {c,h:c+1,l:c-1,v:10};});"
            + "const a=v5KlX(all,'rsi'),b=v5KlX(all,'rsi.2'),C=all.map(x=>x.c);"
            + "process.stdout.write(JSON.stringify([a.a[59]===KLI.rsi(C,6)[59],b.a[59]===KLI.rsi(C,3)[59],b.b[59]===KLI.rsi(C,5)[59]]));")
    assert _node(code) == [True, True, True]


def test_every_indicator_has_line_names_and_settings_keep_groups():
    ln = _between(S, "const KL_LN={", "};")
    for k in ("ma", "ema", "boll", "macd", "kd", "rsi", "dmi", "vol", "aroon", "bbw"):
        assert f"{k}:[" in ln, k
    assert "p.ovs=klOvSort(p.ovs)" in dashboard_part("38-misc-fundamentals.js")      # 設定頁切換疊圖不會洗掉第 2、3 組


def test_fullscreen_scales_main_chart_and_can_always_exit():
    assert "MH=fs?v5FsH(box,subs.length*ST):_nar?Math.min(360,vo.m||240):vo.m||340,YB=12+MH" in CHART   # 12/27：桌機加高，可拖曳調整
    for old in ("*240", "py<=252", "318:276", 'y="255"', "(314-vh)"):
        assert old not in CHART, old
    assert "e.key==='Escape'&&_v5._fs" in CHART and "addEventListener('popstate',()=>{if(_v5._fs)" in CHART
    css = dashboard_part("15e-style-kline-ind.html")
    assert ".o-card.kl-fs{position:fixed;inset:0" in css and "env(safe-area-inset-top" in css
