"""少點幾下（12/27）：搜尋框預設清單、上一檔／下一檔、提醒快捷換算、排行榜表頭排序。"""
import json
import re
import shutil
import subprocess

import pytest

from tests._appsrc import dashboard_part

SEARCH = dashboard_part("31-search.js")
RANK = dashboard_part("34-radar-market.js")
MEMBERS = dashboard_part("37-members-watchlist.js")


def _run(js):
    node = shutil.which("node")
    if not node:
        pytest.skip("沒有 node")
    out = subprocess.run([node, "-e", js], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr[:500]
    return json.loads(out.stdout)


def _line(src, start):
    return next(x for x in src.splitlines() if x.startswith(start))


def _block(src, start, end):
    i = src.index(start)
    return src[i:src.index(end, i)]


@pytest.mark.parametrize("v,code,up,want", [
    (9.991, "1101", True, 10.0), (9.991, "1101", False, 9.99),
    (33.33, "2002", True, 33.35), (33.33, "2002", False, 33.3),
    (66.66, "2002", True, 66.7), (333.3, "2454", False, 333.0), (333.3, "2454", True, 333.5),
    (777.7, "2330", True, 778), (1122.7, "2330", True, 1125), (1057.3, "2330", False, 1055),
    (48.123, "0050", True, 48.13), (61.01, "0050", True, 61.05), (61.01, "020000", False, 61.0),
    (100, "2330", True, 100),
])
def test_alert_shortcut_rounds_to_price_tick(v, code, up, want):
    js = _line(MEMBERS, "function pxTick(") + f"\nconsole.log(JSON.stringify(pxTick({v},'{code}',{str(up).lower()})))"
    assert _run(js) == want


def test_rank_sort_cycles_and_keeps_missing_last():
    js = ("var _x6={},document={getElementById:()=>null};function k6Draw(){}\n"
          + _line(dashboard_part("35-research-v5.js"), "const v5Num=") + "\n"
          + _block(RANK, "function k6Set(", "function k6Rows(")
          + "\nconst L=[{close:5},{close:null},{close:9},{close:1}],f=()=>k6Ord(L).map(r=>r.close),o=[f()];"
            "k6Sort('close');o.push(f());k6Sort('close');o.push(f());k6Sort('close');o.push(f());"
            "k6Sort('close');k6Set('k','loss');o.push(_x6.kso);console.log(JSON.stringify(o))")
    assert _run(js) == [[5, None, 9, 1], [9, 5, 1, None], [1, 5, 9, None], [5, None, 9, 1], None]


NAV = ("var _wl=[{code:'2330',name:'台積電'},{code:'2317',name:'鴻海'},{code:'2454',name:'<b>'}],TITLES={};"
       "const esc2=s=>String(s).replace(/</g,'&lt;'),jsA=s=>s;\n"
       + _block(SEARCH, "var _insNav=null;", "function goToInstrument("))


def test_prev_next_follows_source_list_then_watchlist():
    r = _run(NAV + "_insNav={a:['1101','2330','9999'],n:'排行榜'};const a=insNavHtml('2330');_insNav=null;"
                   "console.log(JSON.stringify([a,insNavHtml('2317'),insNavHtml('2330'),insNavHtml('5555')]))")
    assert "goToInstrument('1101')" in r[0] and "goToInstrument('9999')" in r[0] and "排行榜 <b>2／3</b>" in r[0]
    assert "goToInstrument('2330')" in r[1] and "自選股 <b>2／3</b>" in r[1] and "&lt;b>" in r[1]   # 名稱有跳脫
    assert "上一檔" not in r[2] and "下一檔" in r[2]                                          # 第一檔沒有上一檔
    assert r[3] == ""                                                                       # 不在任何清單就不顯示


def test_single_stock_list_shows_no_navigation():
    assert _run(NAV + "_wl=[{code:'2330'}];console.log(JSON.stringify(insNavHtml('2330')))") == ""


def test_idle_search_list_dedupes_and_hides_when_empty():
    js = ("var _wl=[{code:'2330',name:'台積電'},{code:'2317',name:'鴻海'},{code:\"x');alert(1)//\",name:'壞資料'}],"
          "_gsItems,_gsSel,_gsState,on=null,R='[{\"c\":\"2330\",\"n\":\"台積電\"}]';"
          "const localStorage={getItem:()=>R},esc2=String,jsA=String,dd={innerHTML:'',classList:{add(){on=true},remove(){on=false}}},gsAria=()=>{};\n"
          + _block(SEARCH, "function gsIdle(", "function gsPick(")
          + "\ngsIdle(dd);const o=[on,_gsItems.map(x=>x.code),dd.innerHTML.includes('alert')];_wl=[];R='壞掉的內容';gsIdle(dd);"
            "o.push(on,_gsItems.length,_gsState);console.log(JSON.stringify(o))")
    assert _run(js) == [True, ["2330", "2317"], False, False, 0, ""]


def test_navigation_list_is_cleared_on_sign_out():
    body = _block(MEMBERS, "function clearPrivateState()", "\n}")
    assert "_insNav=null" in body and "setHtml('gs-dd','')" in body


def test_rank_headers_are_buttons_with_sort_state():
    assert re.search(r'aria-sort="\$\{', RANK) and 'class="k6-h"' in RANK


def test_query_card_only_hidden_while_a_stock_is_shown():
    css, js = dashboard_part("15i-style-compare.html"), dashboard_part("32-research.js")
    assert '.is9:has(+#inst-result[data-code]:not([data-code=""]))' in css and ".is9:has(+#inst-result .inst-skel)" in css
    assert "el.dataset.code=''" in js                       # 換股票時先清空；失敗就會是空的，查詢卡回來
    body = dashboard_part("20-body.html")
    assert re.search(r'id="is9-hot">.*?</div>\s*</div>\s*<div id="inst-result"', body, re.S)   # 兩者必須相鄰，選擇器才有效
