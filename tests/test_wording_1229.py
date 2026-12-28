"""12/29 內容用詞與圖表刻度：重點句只寫數字與門檻、欄位名稱寫明期別、圖有刻度與起訖。"""
import json
import re

import finmind_data
from tests._appsrc import dashboard_part
from tests.test_landing_browser import _node

GUESS = ("布局", "軋空", "斷頭", "散戶", "看空意願", "較不穩", "被迫賣出", "存股")


def _pack():
    days = [{"date": f"2026-12-{d:02d}", "margin_chg": 10} for d in (21, 22, 23, 24, 28)]
    return {"chips": {"ok": True, "sum5": {"total": -1200, "foreign": -1000, "trust": 100, "dealer": -300},
                      "streak": {"foreign": 0, "trust": 4}, "days": [{"date": x["date"]} for x in days]},
            "margin": {"ok": True, "latest": {"ratio": 18.2, "margin_chg": 10}, "days": days, "margin_use_pct": 66.0, "date": "2026-12-28"},
            "income": {"ok": True, "latest": {"date": "2026-09-30", "gm": 40.0, "om": 20.0, "eps": 1.5}, "quarters": []}}


def test_insights_state_numbers_and_thresholds_without_guessing_motives(monkeypatch):
    monkeypatch.setattr(finmind_data, "_chips_window_complete", lambda ds: True)
    t = "\n".join(str(x) for x in finmind_data.insights(_pack()))
    assert not [w for w in GUESS if w in t]
    assert "投信連續買超 4 天。" in t and "券資比 18.2%" in t and "達 15% 以上" in t and "融資使用率 66.0%" in t and "達 60% 以上" in t
    assert "融資近 5 日增加 50 張，三大法人同期賣超 1,200 張。" in t
    assert "2026 年第 3 季毛利率 40.0%、營業利益率 20.0%" in t


def test_quarter_name_is_not_guessed_for_odd_month():
    assert finmind_data._q_zh("2026-12-31") == "2026 年第 4 季" and "季" not in finmind_data._q_zh("2026-08-31")


def test_stock_page_names_periods_and_plain_terms():
    t = dashboard_part("35b-research-v5-data.js") + dashboard_part("35j-research-cards.js")
    for bad in ("大戶與散戶", "財報體質體檢", "營業 CF", " pt</span>", "每季利潤率", "可能被迫賣出", "官方開放資料沒有提供，所以不顯示"):
        assert bad not in t, bad
    for ok in ("單月月增", "單月年增", "單季獲利率", "營業現金流÷淨利", "業外損益與所得稅"):
        assert ok in t, ok


def _out(js):
    r = _node(js)
    assert r.returncode == 0, r.stderr
    return r.stdout


def _fn(src, name):
    i = src.index(f"function {name}(")
    return src[i:re.compile(r"\n(?=function |const |/\*|async )").search(src, i).start()]


def test_order_ratio_scale_matches_line_and_never_overlaps():
    js = _fn(dashboard_part("44-intraday-kline.js"), "k8Tk")
    r = json.loads(_out("const v5F=(v,d)=>v.toFixed(d);" + js + """
const y=(v,lo,hi)=>+(36-(v-lo)/(hi-lo)*32).toFixed(1);
console.log(JSON.stringify([k8Tk(.8,1.2,y(1,.8,1.2)),k8Tk(.99,1.2,y(1,.99,1.2)),k8Tk(1.1,1.3,null)]));"""))
    g = [re.findall(r"top:([\d.]+)%\">([\d.]+)<", x) for x in r]
    assert g[0] == [("10.0", "1.20"), ("90.0", "0.80"), ("50.0", "1.00")]
    assert [v for _, v in g[1]] == ["1.20", "1.00"]          # 0.99 離 1 太近，只留 1
    assert [v for _, v in g[2]] == ["1.30", "1.10"]


def test_report_index_line_breaks_only_when_a_stretch_is_missing():
    js = _fn(dashboard_part("34-radar-market.js"), "r7Chart")
    r = json.loads(_out("""const v5E=String,v5F=v=>String(v),v5FP=v=>v+'%',v5Ticks=()=>[],x6Md=d=>d.slice(5);
""" + js + """
const mk=(skip)=>{const o=[];let t=Date.UTC(2026,0,1),i=0;while(o.length<70){const d=new Date(t);t+=864e5;i++;if(d.getUTCDay()%6===0||(i>60&&i<=60+skip))continue;o.push({d:d.toISOString().slice(0,10),c:100+o.length%7});}return {series:o};};
const seg=h=>{const m=[...r7Chart(h,'2099-01-01').matchAll(/<path d="([^"]*)" fill="none"/g)].map(x=>x[1]);return m.map(d=>(d.match(/M/g)||[]).length);};
console.log(JSON.stringify([seg(mk(0)),seg(mk(10)),seg(mk(40))]));"""))
    assert r[0] == [1, 1] and r[1] == [1, 1]                 # 週末、連假：直接連到下一個交易日
    assert r[2] == [2, 2]                                     # 整段漏抓：收盤線與均線都斷開


def test_macro_cards_show_span_of_drawn_points():
    m = dashboard_part("34d-macro.js")
    assert "${macSpark(k,e)}</span>${macAxis(k,e)}" in m
