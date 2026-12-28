"""12/28 滿版黑段主圖（市場體質、月營收）：換了版面，數字和刻度的規則不能變。"""
import json
import re

from test_chart_truth_1228 import ALL_JS, CORE, D, _fn, _line, _node

STAGE = (D / "16i-style-stage.html").read_text(encoding="utf8")
HS = "const v5Num=v=>v==null||v===''||!isFinite(+v)?null:+v,v5E=x=>x,v5F=(v,d)=>v==null?'—':(+v).toFixed(d),x6Md=x=>x;" + CORE + "\n".join(
    [_fn(n, "34g-health-stage.js") for n in ("hsLine", "hsBars", "hsWhy")])


def test_health_lines_skip_missing_closes_instead_of_counting_them_as_zero():
    out = _node(HS + """
const S=[...Array(80)].map((_,i)=>({d:'d'+i,c:i===70?null:100}));
const t=hsWhy('趨勢',{hist:{series:S}})[0],m=hsWhy('動能',{hist:{series:S}})[0];
console.log(JSON.stringify([t,m,hsWhy('廣度',{brd:{advancers:3,decliners:2}}),hsWhy('廣度',{brd:{advancers:3}}),hsBars([0,0])]))""")
    trend, mom, brd, half, flat = out
    assert "NaN" not in trend + mom
    ys = {y for y in re.findall(r",(\d+\.\d+)", mom)}
    assert len(ys) == 1, ys                      # 每天都是 100：缺的那天不可以掉到 −100%
    assert mom.count("L") and len(re.findall(r'class="p" d="[^"]*M[^"]*M', mom)) == 1     # 缺的那天斷開
    assert brd[2] == "平盤 —" and half is None and flat == ""


def test_revenue_axis_label_equals_the_gridline_value():
    """刻度 2.5 不可以標成 2。"""
    s = ALL_JS["35o-revenue-stage.js"]
    a = s.index("fy:v=>U.f(v)") + len("fy:v=>U.f(v)")
    f = s[a:s.index("}", a)]
    out = _node("const f=x=>x%s;console.log(JSON.stringify(['2.50','600','600.0','0.05','1,200.00','0'].map(f)))" % f)
    assert out == ["2.5", "600", "600", "0.05", "1,200", "0"]


def test_revenue_last_year_amount_is_the_one_used_for_yoy():
    s = ALL_JS["35o-revenue-stage.js"]
    assert "x.ly!=null?rfK(x.ly):R0[a]" in s


def test_zero_line_is_always_labelled_and_axis_years_do_not_collide():
    s = ALL_JS["35i-research-mini.js"]
    assert "if(v!==0&&y<T+5||y>T+ph+1)return;" in s
    assert "ml?ml+o.xl(i)" in s


def test_stage_keeps_fullscreen_chart_and_menus_usable():
    assert ".sg:not(.kl-fs):not(#_){padding" in STAGE          # 全螢幕 K 線自己管安全區
    assert "overflow:hidden" not in next(x for x in STAGE.splitlines() if "border-image:conic-gradient" in x)   # 黑段不裁切選單
    assert "<!--" not in ALL_JS["34g-health-stage.js"] + ALL_JS["35o-revenue-stage.js"]
