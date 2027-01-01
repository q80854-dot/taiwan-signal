"""2026-12-27 財經日曆（12/28 重做畫面後改寫）：數值、等待與過去的判斷、篩選、記憶的內容、收合規則。
畫面本身由 tests/calendar_timeline_1228.py 用瀏覽器量。"""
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


def _run(expr, ev=(), store=None, now="2026-12-28T14:32:00", mobile=False):
    if not shutil.which("node"):
        pytest.skip("no node")
    v5 = "\n".join(x for x in V5.splitlines() if re.match(r"const v5(E|F|S|SP|FP|Num|C|Empty)=|function v5(Card|Num)\(", x))
    v5 = next(x for x in (DASH / "30-core.js").read_text(encoding="utf-8").splitlines() if x.startswith("const escH=")) + "\n" + next(x for x in (DASH / "30-core.js").read_text(encoding="utf-8").splitlines() if x.startswith("const safeU=")) + "\n" + v5
    head = "\n".join(x for x in SRC.splitlines()[:10] if x.startswith(("const x7Wk", "const x7Today", "const x7Add")))
    d = {"from": "2026-12-21", "to": "2027-01-10", "today": now[:10], "now": now + "+08:00", "events": list(ev), "mine_next": [], "sources": []}
    js = (f"const window={{}},S={json.dumps(store or {})};const localStorage={{getItem:k=>k in S?S[k]:null,setItem:(k,v)=>{{S[k]=v}}}};"
          f"const document={{getElementById:()=>null}},stM=()=>{json.dumps(mobile)},_rmQ=[];let _me=null;" + v5 + "\n" + head + "\n" + CAL
          + f"\ncxPut({json.dumps(d)});_cx.sel=_cx.M.today;console.log(JSON.stringify({expr}));")
    r = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr[-1500:]
    return json.loads(r.stdout)


def _e(d, t=None, **k):
    e = {"id": f"{d}{t}{k.get('title', '')}{k.get('code', '')}", "date": d, "time": t, "country": "TW", "cat": "macro", "title": "指標", "imp": 1, "prev": None, "prev_revised": None,
         "actual": None, "unit": "%", "digits": 2, "status": "scheduled", "code": None, "mine": False, "detail": {}, "source": {"name": "來源"}}
    e.update(k)
    return e


def test_diff_matches_the_two_numbers_on_screen():
    """12/30：FRED 換算值帶 6 位小數；相減要用畫面上取整後的兩個數字。"""
    j = json.dumps
    e = _e("2026-12-28", "09:00", digits=1, status="released")
    for prev, act, want in ((2.551, 2.549, "低 0.1"), (2.551, 2.449, "低 0.2"), (2.56, 2.64, "持平"), (-0.04, 0.26, "高 0.3")):
        assert _run(f"cxDiff({j(dict(e, prev=prev, actual=act))})") == want, (prev, act)
    k = _e("2026-12-28", digits=0, unit="千人", status="released", prev=1234.4, actual=2345.6)
    assert _run(f"cxDiff({j(k)})") == "高 1,112"


def test_settlement_only_days_and_rights_issue_text():
    j = json.dumps
    h = _e("2027-02-02", cat="hol", detail={"kind": "closed", "market": "TW", "settle": True})
    assert _run(f"cxFact({j(h)})") == "不交易，但照常辦理交割"
    assert _run(f"cxFact({j(dict(h, detail={'kind': 'closed', 'market': 'TW'}))})") == "不交易，也不交割"
    x = _e("2026-12-04", cat="ex", detail={"type": "權", "cash": None, "stock": None, "sub": 0.01782156, "sub_px": 1217.0})
    assert _run(f"cxFact({j(x)})") == "現金增資每千股可認購 17.82 股，認購價 1,217 元"
    x["detail"].update(sub_px=None)
    assert _run(f"cxFact({j(x)})") == "現金增資每千股可認購 17.82 股"
    x["detail"].update(sub=None)
    assert _run(f"cxFact({j(x)})") == "預告表未列條件"
    x["detail"].update(type="息")
    assert _run(f"cxFact({j(x)})") == "金額尚未公告"


def test_diff_uses_revised_previous_and_never_guesses():
    j = json.dumps
    a = _e("2026-12-28", "09:00", prev=8.21, prev_revised=8.35, actual=9.02, status="released")
    assert _run(f"cxDiff({j(a)})") == "高 0.67"
    assert _run(f"cxDiff({j(dict(a, actual=8.35))})") == "持平"
    assert _run(f"cxDiff({j(dict(a, actual=-1.0))})") == "低 9.35"
    for miss in ({"actual": None}, {"prev": None, "prev_revised": None}, {"status": "awaiting"}):
        assert _run(f"cxDiff({j(dict(a, **miss))})") == "—"
    assert _run(f"cxVal(null,{j(a)})") == "—" and _run(f"cxVal(0,{j(a)})") == "0.00%"     # 0 是數值，缺值才寫「—」


def test_past_time_without_number_is_waiting_not_unpublished():
    j = json.dumps
    assert _run(f"cxAct({j(_e('2026-12-28', '14:00'))})") == ["等待數字", "w"]
    assert _run(f"cxAct({j(_e('2026-12-28', '16:00'))})") == ["尚未公布", "n"]
    assert _run(f"cxAct({j(_e('2026-12-24', '16:00'))})") == ["等待數字", "w"]
    assert _run(f"cxAct({j(_e('2026-12-28', '14:00', cat='cb', detail={'after_meeting': True}))})") == ["尚未公布", "n"]
    assert _run(f"cxAct({j(_e('2026-12-28', '14:00', detail={'no_value': '只列時間'}))})")[0] == "不列數值"


def test_filters_combine_and_watchlist_is_not_important_by_itself():
    ev = [_e("2026-12-28", "16:00", imp=3), _e("2026-12-28", cat="ex", code="9901", title="甲 除息", mine=True, imp=None), _e("2026-12-28", cat="ex", code="9902", title="乙 除息", imp=None),
          _e("2026-12-28", "21:30", country="US", imp=2), _e("2026-12-28", cat="hol", title="台股休市", imp=2)]
    q = "((k,c,t)=>{Object.assign(_cx,{k,c,t});return cxEv('2026-12-28').map(e=>e.cat+(e.code||e.country));})"
    assert _run(f"[{q}('all',[],[]).length,{q}('hi',[],[]),{q}('mine',[],[]),{q}('all',['US'],[]),{q}('all',[],['ex']),{q}('mine',['US'],[])]", ev) == [
        5, ["macroTW", "holTW"], ["ex9901"], ["macroUS"], ["ex9901", "ex9902"], []]


def test_choice_is_remembered_and_validated():
    keep = "[_cx.v,_cx.k,_cx.c,_cx.t]"
    assert _run(keep, store={"cxV": '{"v":"month","k":"hi","c":["US","XX"],"t":["ex","__proto__","<img>"]}'}) == ["month", "hi", ["US"], ["ex"]]
    for bad in ('{"v":"<img>","k":9,"c":"US","t":{}}', "not json", "null"):
        assert _run(keep, store={"cxV": bad}) == ["week", "all", [], []]
    # 展開整週也會記住；不是 true 的內容一律當成沒展開
    assert _run("_cx.w", store={"cxV": '{"v":"week","w":true}'}) is True
    assert [_run("_cx.w", store={"cxV": x}) for x in ('{"v":"week"}', '{"w":"<img>"}', '{"w":1}')] == [False, False, False]


def test_company_events_fold_but_own_stocks_never_do():
    ev = [_e("2026-12-28", cat="ex", code=str(9910 + i), name=f"公司{i}", title=f"公司{i} 除息", imp=None, mine=i == 4) for i in range(6)]
    h = _run("cxDayH('2026-12-28')", ev)
    assert "除權息 5 檔" in h and h.count('data-cx="ev"') == 1 and "公司4 除息" in h
    h = _run("cxDayH('2026-12-28')", ev[:2])
    assert "除權息 2 檔" not in h and h.count('data-cx="ev"') == 2            # 不到三筆就直接列


def test_titles_are_escaped():
    h = _run("cxDayH('2026-12-28')+cxSay()", [_e("2026-12-28", "16:00", imp=3, title="<img src=x onerror=1>")])
    assert "<img" not in h and "&lt;img" in h


def test_wording_never_judges_against_forecast():
    for w in ("優於預期", "低於預期", "高於預期", "不如預期"):
        assert w not in SRC and w not in CAL
