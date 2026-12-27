"""2026-12-27 財經日曆：重要性只看事件本身、篩選、列表列、較前值、手機收合。"""
import json
import pathlib
import re
import shutil
import subprocess

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
DASH = ROOT / "templates" / "dashboard"
SRC = (DASH / "34-radar-market.js").read_text(encoding="utf-8")
CAL = (DASH / "34e-calendar.js").read_text(encoding="utf-8")
V5 = (DASH / "35-research-v5.js").read_text(encoding="utf-8")


def _run(expr, cal=None, ec=None, wl=(), store=None, owner=False, now="2026-12-27T04:00:00Z"):
    if not shutil.which("node"):
        pytest.skip("no node")
    v5 = "\n".join(x for x in V5.splitlines() if re.match(r"const v5(E|F|S|SP|FP|Num|C|Empty)=|function v5(Card|Num)\(", x))
    head = "\n".join(x for x in SRC.splitlines()[:10] if x.startswith(("const x7Wk", "const x7Today", "const x7Add")))
    ev = SRC[SRC.index("// 聯準會官網 FOMC 行事曆"):SRC.index("// 12/26 FRED API 使用條款要求")]
    js = (f"Date.now=()=>Date.parse({json.dumps(now)});const window={{addEventListener(){{}}}},S={json.dumps(store or {})};"
          "const localStorage={getItem:k=>k in S?S[k]:null,setItem:(k,v)=>{S[k]=v},removeItem:k=>{delete S[k]}};"
          f"const document={{documentElement:{{classList:{{contains:()=>{json.dumps(owner)}}}}},querySelector:()=>null}};"
          "const jsA=String,escH=String;function c7Draw(){}\n" + v5 + "\n" + head + "\n" + ev + "\n" + CAL
          + f"\nvar _x7={{c:{{ec:{json.dumps(ec)},cal:{json.dumps(cal or {})},s:null,wl:new Set({json.dumps(list(wl))})}}}};"
          "const all=c7Events().map((e,i)=>{e._i=i;return e;});_x7.all=all;"
          f"console.log(JSON.stringify({expr}));")
    r = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr[-1500:]
    return json.loads(r.stdout)


CALD = {"ex": {"items": [{"date": "2026-12-29", "code": "2330", "name": "甲", "type": "息", "cash": 5, "mine": False},
                         {"date": "2026-12-29", "code": "9001", "name": "乙", "type": "權息", "cash": 1}]},
        "conferences": {"items": [{"date": "2026-12-30", "code": "2330", "name": "甲", "announced": "2026-12-20"}]},
        "holidays": {"dates": ["2027-01-01"], "names": {}, "us_dates": ["2027-01-01"]}}
EC = {"status": "ok", "events": [
    {"date": "2026-12-30", "time": "21:30", "importance": "高", "zh": "美國初領失業金人數", "prev": 221000, "actual": None, "unit": "人"},
    {"date": "2026-12-28", "time": "21:30", "importance": "中", "zh": "美國耐久財訂單（月增）", "prev": 0.4, "actual": 0.6, "unit": "%"}]}


def test_watchlist_stock_events_are_not_important():
    ex = _run("all.filter(e=>['ex','conf'].includes(e.cat)).map(e=>[e.cc,e.imp,!!e.mine,c7Imp(e),c7Mine(e)])", CALD, EC, ["2330"])
    assert len(ex) == 3
    for code, imp, mine, marks, tag in ex:
        assert imp == 0 and marks == "" and mine == (code == "2330")
        assert ("自選" in tag) == mine
    assert "c10-hi" not in SRC and ">重要<" not in SRC


def test_importance_marks_have_text_alternative():
    a = _run("all.filter(e=>e.cat==='macro'&&e.date>='2026-12-28'&&e.nums).map(e=>c7Imp(e))", CALD, EC)
    assert sorted(x.count('class="on"') for x in a) == [2, 3] and all("aria-label=\"重要性" in x for x in a)


def test_filters_combine():
    q = "(f=>{_x7.flt=Object.assign({cf:'all',hi:false,mine:false,rg:''},f);return all.filter(e=>e.date>='2026-12-28'&&e.date<='2027-01-03'&&c7Hit(e)).map(e=>e.cat+e.cc);})"
    r = _run(f"[{q}({{hi:true}}),{q}({{mine:true}}),{q}({{cf:'fh',rg:'US'}}),{q}({{cf:'mc',rg:'TW'}}),{q}({{cf:'ex',mine:true}})]", CALD, EC, ["2330"])
    assert r == [["macroUS"], ["ex2330", "conf2330"], ["holUS"], [], ["ex2330"]]


def test_filter_choice_is_remembered_and_validated():
    r = _run("(()=>{c7FltSet('cf','ex');c7FltSet('hi',true);const a=S.c7Flt;_x7.flt=null;const b=c7Flt();c7FltClear();return [a,b,S.c7Flt===undefined,c7FltOn()]})()")
    assert json.loads(r[0]) == {"cf": "ex", "hi": True, "mine": False, "rg": ""}
    assert r[1] == json.loads(r[0]) and r[2] is True and r[3] is False
    for bad in ('{"cf":"<img>","hi":"x","rg":"JP"}', "not json", "null"):
        assert _run("c7Flt()", store={"c7Flt": bad}) == {"cf": "all", "hi": False, "mine": False, "rg": ""}


def test_row_shows_previous_and_actual_and_diff_is_neutral():
    rows = _run("all.filter(e=>e.nums).map(e=>c7Row(e,x=>x.date<'2026-12-29'))", CALD, EC)
    done = next(x for x in rows if "耐久財" in x)
    wait = next(x for x in rows if "初領" in x)
    assert "前值" in done and "0.40%" in done and "0.60%" in done and "▲ 0.20%" not in done and "▲ 0.20" in done
    assert "待公布" in wait and "尚未取得" not in wait and 'class="up"' not in done
    late = _run("all.filter(e=>e.nums).map(e=>c7Row(e,()=>true))", CALD, EC)
    assert any("尚未取得" in x and "待公布" not in x for x in late)
    assert _run("[{nums:1,p:1,a:1,u:'%'},{nums:1,p:2,a:1.5,u:'%（年增）'},{nums:1,p:1,a:null,u:''}].map(e=>c7Diff(e,1))") == ["和前值相同", "▼ 0.50 個百分點", ""]


def test_day_counter_and_no_seconds_countdown():
    assert _run("['2026-12-27','2026-12-28','2027-01-08'].map(d=>c7Days({date:d},'2026-12-27'))") == ["今天", "明天", "還有 12 天"]
    assert "c7Cd" not in SRC and "cdT" not in SRC


def test_empty_state_warning_and_sources_stay_visible():
    assert "目前篩選下沒有事件" in SRC and "清除篩選" in SRC and "c7FltClear()" in SRC
    assert "main=c16Warn+" in SRC                                         # 來源讀不到的警示不受篩選影響
    body = SRC[SRC.index("function c11Src(fold)"):SRC.index("// 這一週超出美國總經資料的時間窗時明講")]
    vis = body[body.index("return fold?"):body.index("<details")]
    assert "_FRED_NOTE" in vis and "st" in vis                             # 指定聲明與沿用說明不可收進展開區


def test_fold_keeps_title_and_body():
    h = _run("c7Fold(v5Card('','營收','截止 1/11','<div class=\"o-lbl\">內容</div>'))")
    assert h.startswith('<details class="o-card c7-fold"><summary>') and h.endswith("</details>")
    assert "營收" in h.split("</summary>")[0] and "內容" in h.split("</summary>")[1] and "section" not in h


def test_group_panel_puts_watchlist_first_then_time():
    mk = lambda c, t: {"date": "2026-12-30", "code": c, "name": "公司" + c, "time": t, "announced": "2026-12-20"}
    items = [mk("1101", "14:00"), mk("2330", "15:00"), mk("1102", ""), mk("2317", "10:00"), mk("1103", "14:00"), mk("1104", "09:00")]
    want = ["2317", "2330", "1104", "1101", "1103", "1102"]
    for seq in (items, items[::-1], items[3:] + items[:3]):
        got = _run("(()=>{let h='';macShell=()=>({set innerHTML(v){h=v},querySelector:()=>({focus(){}})});c7Grp('conf','2026-12-30');"
                   "return [...h.matchAll(/o-mono\">(\\d{4})</g)].map(m=>m[1])})()", {"conferences": {"items": seq}}, EC, ["2330", "2317"])
        assert got[:3] == want[:3] and set(got[3:5]) == {"1101", "1103"} and got[5] == "1102", got


def test_wording_never_judges_against_forecast():
    for w in ("優於預期", "低於預期", "高於預期", "不如預期"):
        assert w not in SRC and w not in CAL
