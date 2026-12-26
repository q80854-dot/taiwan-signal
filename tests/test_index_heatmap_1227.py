"""權值股熱力圖（12/27）：面積和權重成正比、不重疊、不漏檔；沒有漲跌資料不上色。"""
import json
import re
import shutil
import subprocess

import pytest

from tests._appsrc import dashboard_part

SRC = dashboard_part("43-index-contrib.js")


def _run(expr, pre=""):
    node = shutil.which("node")
    if not node:
        pytest.skip("沒有 node")
    js = ("var matchMedia=()=>({matches:false}),v4oE=x=>String(x).replace(/</g,'&lt;'),jsA=x=>x,v3Fmt=(v,d)=>Number(v).toFixed(d);\n"
          + SRC + "\n" + pre + f"\nconsole.log(JSON.stringify({expr}))")
    out = subprocess.run([node, "-e", js], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr[:600]
    return json.loads(out.stdout)


def test_area_matches_weight_and_fills_box_without_overlap():
    w = [43.2, 4.1, 3.3, 2.0, 1.1, 1.1, 0.9, 0.4, 0.2, 21.7]
    t = _run(f"icTree({w},800,400)")
    k = 800 * 400 / sum(w)
    for v, c in zip(w, t):
        assert c["w"] * c["h"] == pytest.approx(v * k, rel=1e-6)
        assert c["x"] >= -1e-6 and c["y"] >= -1e-6 and c["x"] + c["w"] <= 800.001 and c["y"] + c["h"] <= 400.001
    for i, a in enumerate(t):
        for b in t[i + 1:]:
            ox = min(a["x"] + a["w"], b["x"] + b["w"]) - max(a["x"], b["x"])
            oy = min(a["y"] + a["h"], b["y"] + b["h"]) - max(a["y"], b["y"])
            assert ox < 1e-6 or oy < 1e-6


def test_bad_input_draws_nothing():
    assert _run("[icTree([],1,1),icTree([0,0],10,10),icTree([1],0,10)]") == [[], [], []]


def test_missing_change_is_dash_and_uncoloured_and_coverage_is_stated():
    pre = ("const el={clientWidth:800,innerHTML:''},all=[['2330','台積電',40,1.5,9],['2317','<鴻海',5,null,null],['2454','聯發科',4,0,0]];"
           "for(let i=0;i<60;i++)all.push([String(5000+i),'股'+i,.5,-1,0]);icMap(el,{all});")
    h = _run("el.innerHTML", pre)
    cells = re.findall(r'<button[^>]*class="ic-tc".*?</button>', h, re.S)
    assert len(cells) == 40 and "權重前 40 檔，合計占指數 67.5%" in h
    by = {re.search(r'title="([^ ，　]+)', c).group(1): c for c in cells}
    assert "--o-cu" in by["台積電"] and "+1.50%" in by["台積電"]
    assert "color-mix" not in by["&lt;鴻海"] and "無資料" in by["&lt;鴻海"] and "—" in by["&lt;鴻海"]
    assert "color-mix" not in by["聯發科"]
