# -*- coding: utf-8 -*-
"""12/28 個股頁（ETF）官方淨值、費用、配息：缺的日子留空、沒有值寫原因、讀不到官方資料時退回原本說明。"""
import json
import subprocess
from pathlib import Path

P = Path(__file__).resolve().parent.parent / "templates/dashboard"
STUB = """let _v5={};const v5Num=v=>v==null||v===''||!isFinite(+v)?null:+v,v5E=s=>String(s??'').replace(/[&<>"]/g,c=>'&#'+c.charCodeAt(0)+';'),escH=v5E,safeU=u=>/^https:/.test(u)?u:'#',
v5F=(v,n)=>v==null?'—':(+v).toFixed(n??0),v5FP=(v,n)=>v==null?'—':(+v).toFixed(n??0)+'%',v3Fmt=v=>String(v),x6Md=d=>d.slice(5),etfMon=m=>m?m.slice(0,4)+'/'+(+m.slice(5,7)):'',
v5Card=(c,t,s,b)=>`[${t}|${s}]${b}`,v5Empty=(a,b)=>`<${a}>${b}`;let Q=[];const rmSlot=o=>{Q.push(o);return '#chart'},rmBars=(o,h)=>rmSlot(Object.assign({P:[{bars:o.bars}]},o));
"""


def _run(o, old="OLD"):
    src = (P / "35-research-v5.js").read_text(encoding="utf-8")
    i = src.index("function v5Gap(")
    gap = src[i:src.index("\n", src.index("return o;}", i))]
    js = (STUB + gap + "\n" + (P / "35p-etf-official.js").read_text(encoding="utf-8")
          + f"\nconst h=etTab({json.dumps(o)},{json.dumps(old)});console.log(JSON.stringify({{h,q:Q.map(o=>({{n:o.n,v:o.P.map(p=>(p.lines||p.bars)[0].v),rd:o.rd(1)}}))}}));")
    r = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def _base(**k):
    days = ["2026-12-%02d" % d for d in (16, 17, 18, 21, 22, 23)]
    return {"nav": 26.0, "nav_date": "2026-12-23", "nav_ccy": "TWD", "premium_pct": 0.0, "premium_close": 26.0, "premium_why": None, "why": {"no_nav": "檔案沒有這一檔"},
            "nav_days": days, "nav_history": [[d, 26.0, 0.1] for d in days if d != "2026-12-17"], "fee_pct": 0.04, "fee_month": "2026-11", "fee_12m_pct": None,
            "fee_detail": {"manage": 0.03, "custody": 0.01, "trade": 0, "other": None}, "fee_history": [{"month": m, "total": 0.04} for m in ("2026-08", "2026-10", "2026-11")],
            "div_history": [], "div_n": 0, "div_sum": 0, "status": {"div": {"from": "2026-01", "to": "2026-11"}}, "notes": {}, "labels": {}, "attribution": [{"t": "出處", "u": "https://data.gov.tw/license", "l": "條款"}], **k}


def test_missing_days_and_months_stay_empty():
    r = _run(_base())
    nav, fee = r["q"]
    assert nav["n"] == 6 and nav["v"][0][1] is None and nav["v"][1][1] is None and "淨值 <b>—</b>" in nav["rd"]
    assert fee["n"] == 4 and fee["v"][0] == [0.04, None, 0.04, 0.04]
    assert "其中 1 個交易日沒有存到淨值" in r["h"] and "平價" in r["h"] and "其他" not in r["h"]


def test_no_dividend_is_said_only_when_the_official_file_covers_it():
    assert "這段期間沒有配息" in _run(_base())["h"]
    assert "OLD" in _run(_base(div_n=None, div_why="no_nav"))["h"]              # 官方檔案沒有這一檔：不能說沒有配息


def test_missing_values_say_why_and_source_is_always_shown():
    h = _run(_base(nav=None, nav_history=[], nav_days=[], premium_pct=None, premium_why="no_nav", fee_pct=None, fee_history=[], fee_detail=None))["h"]
    assert "檔案沒有這一檔" in h and "還沒有這一檔的費用資料" in h and "https://data.gov.tw/license" in h


def test_route_adds_trading_day_axis():
    src = (P.parent.parent / "routes/research.py").read_text(encoding="utf-8")
    assert 'eo["nav_days"] = ui_data.flow_days(' in src


def test_same_index_table():
    js = (P / "35p-etf-official.js").read_text(encoding="utf-8")
    L = [{"code": "0092", "name": "測試<二>", "size": 5.123e10, "fee_12m_pct": .25, "premium_pct": -.12, "nav_date": "2026-12-28"},
         {"code": "0091", "name": "測試一", "size": 2.5e9, "fee_12m_pct": .43, "premium_pct": None, "nav_date": "2026-12-25"},
         {"code": "0096K", "name": "測試一美元", "size": None, "fee_12m_pct": None, "premium_pct": None, "nav_date": None}]
    run = lambda rows: subprocess.run(["node", "-e", STUB + "const jsA=v5E,v5SP=(v,n)=>(v>0?'+':v<0?'−':'')+Math.abs(v).toFixed(n)+'%';" + js
                                       + f"\n_v5.d={{code:'0091.TW'}};console.log(etSame({{index:'測試指數',info_date:'2026-12-24',same_index:{json.dumps(rows)}}}));"],
                                      capture_output=True, text=True, timeout=30)
    r = run(L)
    assert r.returncode == 0, r.stderr
    h = r.stdout
    assert "這檔規模排第 2" in h and "費用率最低" not in h                        # 有一檔沒有費用率：不說誰最低
    assert "512 億" in h and "25.0 億" in h and "−0.12%" in h and "測試<二>" not in h
    assert "淨值日 2026/12/25、2026/12/28" in h and h.count("<td>—</td>") == 4 and h.count('class="me"') == 1
    assert "費用率最低的是 測試&#60;二&#62;，0.25%" in run(L[:2]).stdout and run(L[:1]).stdout.strip() == ""
