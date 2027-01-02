"""個股比較頁（12/27）：只用共同交易日、不補值、代號檢查、頁面登記。"""
import json
import shutil
import subprocess

import pytest

from tests._appsrc import dashboard_part

SRC = dashboard_part("36a-compare.js")


def _node(expr):
    node = shutil.which("node")
    if not node:
        pytest.skip("沒有 node")
    v5 = dashboard_part("35-research-v5.js")
    num = next(x for x in v5.splitlines() if x.startswith("const v5Num="))
    num += "\n" + next(x for x in dashboard_part("30-core.js").splitlines() if x.startswith("function moAgo("))
    pre = ("var window={addEventListener(){}},localStorage={getItem:()=>null,setItem(){}},document={getElementById:()=>null};"
           "var _wl=[],_sessGen=0;function toast(){}\n")
    out = subprocess.run([node, "-e", pre + num + "\n" + SRC + f"\nconsole.log(JSON.stringify({expr}))"],
                         capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr[:500]
    return json.loads(out.stdout)


def test_series_uses_only_common_days_and_rebases_to_first():
    a = "{bars:[{d:'2026-12-01',c:100},{d:'2026-12-02',c:110},{d:'2026-12-03',c:120}]}"
    b = "{bars:[{d:'2026-12-01',c:50},{d:'2026-12-03',c:40}]}"
    r = _node(f"cpSeries([{a},{b}],1)")
    assert r["ds"] == ["2026-12-01", "2026-12-03"]
    assert [round(x, 6) for x in r["p"][0]] == [0, 20]
    assert [round(x, 6) for x in r["p"][1]] == [0, -20]
    assert r["short"] is True


def test_series_range_start_handles_month_end_and_no_overlap():
    a = "{bars:[{d:'2026-02-27',c:1},{d:'2026-02-28',c:1},{d:'2026-03-31',c:2}]}"
    r = _node(f"cpSeries([{a},{a}],1)")
    assert r["from"] == "2026-02-28" and r["ds"][0] == "2026-02-28"
    b = "{bars:[{d:'2025-01-02',c:1},{d:'2025-01-03',c:1}]}"
    assert _node(f"cpSeries([{a},{b}],1)") is None


def test_max_drawdown():
    assert round(_node("cpDd([0,20,-10,5])"), 4) == -25
    assert _node("cpDd([0,1,2])") == 0


def test_inst_sum_needs_five_complete_days():
    # 12/28：改用後端的近 5 日合計（交易日曆必須連續、每天都有數字才給），前端不再自己把 5 列相加
    days = "[{date:'2026-12-01',foreign:1},{date:'2026-12-02',foreign:2},{date:'2026-12-03',foreign:3},{date:'2026-12-04',foreign:4},{date:'2026-12-08',foreign:5}]"
    assert _node(f"cpInst({{inst:{{days:{days},sum5:{{foreign:20}}}}}},'foreign')") == 20
    assert _node(f"cpInst({{inst:{{days:{days},sum5:null}}}},'foreign')") is None
    assert _node(f"cpInst({{inst:{{days:{days},sum5:{{foreign:null}}}}}},'foreign')") is None
    assert _node("cpInst({},'foreign')") is None


def test_codes_are_validated_deduped_and_capped():
    r = _node("cpClean(['2330','2330','00878','2881a','<b>','../x','1','2317','2454','2412'])")
    assert r == ["2330", "00878", "2881A", "2317"]


def test_page_is_registered_and_data_dropped_on_identity_change():
    assert 'id="page-compare"' in dashboard_part("20-body.html")
    assert 'data-go="compare"' in dashboard_part("17-body-pages.html")
    search = dashboard_part("31-search.js")
    assert "['compare','個股比較'" in search and "if(id==='compare')" in search
    assert "'compare'" not in search.split("const _OWN_PAGES=")[1].split("];")[0]
    assert "_cp.s={}" in dashboard_part("37-members-watchlist.js")
    assert "cpHash()" in dashboard_part("38-misc-fundamentals.js")


def test_uses_backend_field_names():
    for k in ("yoy_pct", "mom_pct", "cum_yoy_pct", "yield_pct"):
        assert k in SRC
