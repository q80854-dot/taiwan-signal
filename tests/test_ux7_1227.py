"""2026-12-27 第十一批介面：會員看不到空的訊號欄位、日曆週末看下週、備援數字不給會員。"""
import json
import re
import shutil
import subprocess

import pytest

import research_access
from tests._appsrc import dashboard_part


def _node(js):
    if not shutil.which("node"):
        pytest.skip("沒有 node")
    r = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=20)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


@pytest.mark.parametrize("key,row", [
    ("margin", {"balance": 3.1e8, "chg_pct": 0.4, "source": "finmind", "date": "20261224"}),
    ("foreign", {"net_buy_twd": 1.2e9, "amounts": {"foreign": 1}, "source": "finmind", "date": "20261224"}),
])
def test_member_never_gets_fallback_numbers(key, row):
    m = {"index": {"twii": {"price": 1.0, "source": "twse"}}, key: dict(row)}
    out = research_access.strip_market(m)
    assert all(v is None for k, v in out[key].items() if k != "source")
    assert key in out["research_only"] and "twii" not in out["research_only"]
    assert m[key] == row                       # 不改傳入的物件（站主、風控共用同一份快取）
    ok = research_access.strip_market({"index": {}, key: dict(row, source="twse")})
    assert ok[key]["date"] == "20261224" and key not in ok["research_only"]


def test_member_never_gets_yahoo_index():
    out = research_access.strip_market({"index": {"twii": {"price": 9.0, "chg": 1.0, "source": "yfinance_5d", "date": "x"},
                                                  "tpex": {"price": 2.0, "source": "tpex_openapi"}}})
    assert out["index"]["twii"] == {"price": None, "chg": None, "source": "research_only", "date": None}
    assert out["index"]["tpex"]["price"] == 2.0


def test_guide_has_member_version_and_owner_terms_hidden():
    g = dashboard_part("20a-")
    assert "html.is-owner .mem-only{display:none!important}" in dashboard_part("13a-")
    mem = g[g.index('<div class="panel mem-only">'):g.index('<div class="panel own-only">')]
    assert mem.count("<p><b>") == 5 and "訊號" not in mem and "持倉" not in mem
    for t in ("評級 甲", "進場區", "停損", "影子追蹤", "有效期"):
        assert re.search(r'<tr class="own-only"><td>' + t, g), t
    for t in ("還原價", "KD", "MACD", "乖離", "本益比", "股價淨值比", "殖利率", "券資比", "千張大戶", "未平倉",
              "等效大台", "P/C 比", "夏普值", "盈虧比", "最大回撤"):
        assert f"<tr><td>{t}" in g, t
    assert "右上角可切換深色" not in g


def test_member_pages_have_no_empty_signal_slots():
    r = dashboard_part("35b-")
    assert "訊號紀錄不對會員公開" not in r
    w = dashboard_part("37-")
    assert "訊號</th>" not in w and "'訊號'" not in w and "${r.signal?`<span class=\"sig-badge" in w     # 12/28：不再有訊號欄；標籤只在後端有給（站主）時才出現
    s = dashboard_part("41-")
    assert "sig=document.documentElement.classList.contains('is-owner')?items.filter(r=>r.signal).length:0" in s and "${sig?b('sig',`有效訊號" in s   # 會員一律 0，不出現這顆


def test_calendar_opens_next_week_on_weekend():
    src = dashboard_part("34-")
    line = re.search(r"const all=c7Events\(\).*?sun=x7Add\(mon,6\);", src, re.S).group(0)
    js = ("const c7Events=()=>[];const x7Add=(d,n)=>new Date(Date.parse(d+'T00:00:00Z')+n*864e5).toISOString().slice(0,10);"
          "const out=[];for(const [d,cw] of [['2026-12-25',null],['2026-12-26',null],['2026-12-27',null],['2026-12-28',null],['2026-12-27',0]]){"
          "const _x7={cw};const x7Today=()=>d;" + line + "out.push([mon,sun,wkL]);}console.log(JSON.stringify(out))")
    assert _node(js) == [["2026-12-21", "2026-12-27", "本週"], ["2026-12-28", "2027-01-03", "下週"],
                         ["2026-12-28", "2027-01-03", "下週"], ["2026-12-28", "2027-01-03", "本週"],
                         ["2026-12-21", "2026-12-27", "本週"]]


def test_misc_wording_and_keyboard():
    st = dashboard_part("38-")
    prev = st[st.index("const prev="):st.index("const prev=") + 900]
    assert "範例股 A" in prev and "不是真實行情" in prev and "台積電" not in prev
    assert "function rowKey(e)" in st
    assert dashboard_part("34-").count('onkeydown="rowKey(event)"') >= 1 and 'onkeydown="rowKey(event)"' in dashboard_part("37-")
    assert "if(!r.ok)throw new Error('HTTP '+r.status);const d=await r.json();" in dashboard_part("39-")
