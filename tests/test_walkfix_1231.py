"""12/31 畫面走查：站主下單台入口只送站主、掃描未完成不寫 0 個訊號、沒有平倉樣本不顯示最大回撤、
搜尋別名與查無結果的說法、自選股移到或加到另一個清單時不會弄丟股票。"""
import json
import re
import shutil
import subprocess

import pytest

import assets
import explain
from tests._appsrc import dashboard_part

SRC = open(assets.SRC, encoding="utf-8").read()
MEM = assets.strip_owner_only(SRC)


def _fn(src, name):
    """取出最上層函式的整段原始碼（結尾是行首的 }，或同一行結束）。"""
    m = re.search(rf"^(?:async )?function {name}\((?:[^\n]*\}}$|.*?^\}})", src, re.M | re.S)
    assert m, name
    return m.group(0)


def _node(js):
    if not shutil.which("node"):
        pytest.skip("沒有 node")
    r = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr[-800:]
    return json.loads(r.stdout)


# ── 3 站主找得到下單台，會員端沒有任何字樣 ──
def test_trading_entry_is_sent_to_owner_only():
    menu = dashboard_part("17-body-pages.html")
    assert re.search(r'<!--owner-only:start--><a class="nv-i own-only" href="/trading"[^>]*><span>下單台</span>(?:<small>[^<]*</small>)?</a><!--owner-only:end-->', menu)
    assert "['trading','下單台'" in SRC
    for w in ("下單台", "/trading", "'trading'"):
        assert w not in MEM, w


# ── 5 掃描未完成 ──
def test_unfinished_scan_is_not_reported_as_zero_signals():
    r = explain.daily_summary_text([], {}, {})
    txt = r["headline"] + r["posture"] + "".join(r["points"])
    assert r["headline"] == "今天的掃描還沒完成"
    assert "0 個訊號" not in txt and "無符合條件" not in txt and "沒有正式訊號，" not in txt
    assert r["counts"] == {"signals": 0, "buy": 0, "sell": 0, "scanned": None}


def test_finished_and_closed_days_keep_their_wording():
    done = explain.daily_summary_text([], {}, {"scanned": 150})
    assert done["headline"] == "今日掃描 150 檔，產生 0 個訊號（做多 0、做空 0）" and "今日無符合條件的新訊號，維持觀望" in done["points"]
    assert "休市" in explain.daily_summary_text([], {}, {"market_closed": True})["headline"]
    one = explain.daily_summary_text([{"direction": "buy", "score": 80, "code": "9001"}], {}, {"scanned": 150})
    assert "今日訊號全部為做多，沒有做空訊號" in one["points"] and "清一色" not in "".join(one["points"])


# ── 17 沒有平倉樣本 ──
def test_drawdown_and_days_are_blank_without_samples():
    s = dashboard_part("33-signals-holdings.js")
    m = re.search(r"最大回撤 \$\{(!\(\(pf\.closed\|\|0\)>0\).*?)\}", s)
    assert m, "持倉頁的最大回撤要先看有沒有已平倉樣本"
    d = re.search(r"<td>\$\{(p\.days_held==null.*?)\}</td>", s)
    out = _node("const v5FP=(v,n)=>(+v).toFixed(n)+'%';const f=pf=>(" + m.group(1) + "),g=p=>(" + d.group(1) + ");"
                "console.log(JSON.stringify([f({closed:0,max_drawdown:0}),f({max_drawdown:0}),f({closed:4,max_drawdown:0}),g({}),g({days_held:0})]))")
    assert out[:2] == ["—", "—"] and re.fullmatch(r"[-−]?0\.0%", out[2]) and out[3:] == ["—", "0 天"], out


# ── 21 搜尋 ──
def test_search_aliases_and_code_detection():
    s = dashboard_part("31-search.js")
    pages = re.search(r"const GS_PAGES=\[.*?^\];", s, re.M | re.S).group(0)
    code = re.search(r"^const gsCode=.*$", s, re.M).group(0)
    q = ["CPI", "通膨", "非農", "失業率", "利率", "FOMC", "gdp"]
    out = _node("const document={documentElement:{classList:{contains:()=>false}}};" + pages + _fn(s, "gsPages") + "\n" + code +
                f";console.log(JSON.stringify({{p:{json.dumps(q)}.map(x=>gsPages(x).map(y=>y[0])),t:gsPages('下單').length,"
                "c:['2330','００５０','00631L','2330.tw','FOMC','CPI','安泰','233'].map(gsCode)}))")
    assert all("calendar" in p for p in out["p"]), out
    assert "market" in out["p"][0] and "market" in out["p"][4]
    assert out["t"] == 0                                                 # 會員搜不到站主的頁
    assert out["c"] == ["2330", "0050", "00631L", "2330", "", "", "", ""]


def test_not_found_text_mentions_delisting_only_for_codes():
    s = dashboard_part("31-search.js")
    a, b = re.search(r"\$\{isCode\?`(找不到代號.*?)`:`(找不到.*?)`\}</div>", s).groups()
    assert "可能已下市或尚未掛牌" in a and "下市" not in b


# ── 23 移到、加到另一個清單 ──
@pytest.mark.parametrize("v,post,dele,calls,word", [
    ("m:觀察", 200, 200, ["POST 觀察", "DELETE 自選股"], "已移到「觀察」"),
    ("a:觀察", 200, 200, ["POST 觀察"], "已加到「觀察」"),
    ("m:觀察", 400, 200, ["POST 觀察"], "仍在「自選股」"),               # 目的清單滿了：不從原清單移除
    ("m:觀察", 0, 200, ["POST 觀察"], "仍在「自選股」"),                 # 斷線
    ("m:觀察", 200, 500, ["POST 觀察", "DELETE 自選股"], "兩個清單都有"),
    ("m:自選股", 200, 200, [], ""),
])
def test_move_adds_first_and_never_loses_the_stock(v, post, dele, calls, word):
    s = dashboard_part("37-members-watchlist.js")
    out = _node("""let _sessGen=1,_mw={grp:'自選股',data:{items:[{code:'9001',name:'測試股A'}]}},_v4o={},T=[],C=[],TS_H={};
const toast=x=>T.push(x),mwDraw=()=>{},loadMyStarList=()=>{},mwFetch=async()=>true;
const fetch=async(u,o)=>{const b=JSON.parse(o.body);C.push(o.method+' '+b.grp);const st=o.method==='POST'?%d:%d;if(!st)throw 1;return {ok:st===200,json:async()=>st===200?{ok:true}:{error:'每個清單最多 100 檔'}}};
let _mwMv=false;%s
mwMove(%s,'9001').then(()=>console.log(JSON.stringify({C,T,busy:_mwMv})));""" % (post, dele, _fn(s, "mwMove"), json.dumps(v)))
    assert out["C"] == calls and not out["busy"]
    assert word in "".join(out["T"]) and len(out["T"]) == (1 if calls else 0)


def test_move_menu_escapes_list_names():
    s = dashboard_part("37d-watchlist-table.js")
    assert 'value="${p}:${escA(g.name)}"' in s and "「${esc2(g.name)}」" in s and "mwMove(this.value,'${jsA(r.code)}')" in s


# ── 24、4 會員看到的字 ──
def test_member_text_does_not_mention_the_owner_view():
    for w in ("目前僅站主可見", "（僅站主可見）"):
        assert w not in MEM
    nm = dashboard_part("34k-news-market.js")
    assert "<i>高風險</i>" in nm and '<i class="m">留意</i>' in nm
