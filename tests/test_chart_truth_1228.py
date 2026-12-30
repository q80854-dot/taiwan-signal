"""12/28 站主：圖表照實畫。柱長和數字成正比、從 0 起算；缺的期別留空，不往前擠、不當 0；一價跌停不畫成紅的。"""
import json
import pathlib
import re
import shutil
import subprocess

import pytest

import macro_official

ROOT = pathlib.Path(__file__).resolve().parent.parent
D = ROOT / "templates" / "dashboard"
ALL_JS = {p.name: p.read_text(encoding="utf8") for p in D.glob("*.js")}


def _fn(name, src):
    """取出最上層的 function name(...){...}（到下一個最上層敘述為止）。"""
    s = ALL_JS[src]
    a = s.index("function %s(" % name)
    b = re.search(r"\n(?=(async )?function |const |let |/\*|//|window)", s[a:])
    return s[a:a + b.start()] if b else s[a:]


def _line(prefix, src):
    return next(x for x in ALL_JS[src].splitlines() if x.startswith(prefix))


def _node(js):
    if not shutil.which("node"):
        pytest.skip("沒有 node")
    r = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr[-800:]
    return json.loads(r.stdout)


CORE = "\n".join([_fn("kUp", "30-core.js"), _fn("gapPath", "30-core.js"), _line("const numGap", "30-core.js")])


def test_candle_colour_uses_previous_close_when_open_equals_close():
    out = _node(CORE + """
console.log(JSON.stringify([kUp(90,90,100),kUp(110,110,100),kUp(100,100,100),kUp(100,99,90),kUp(100,101,120),kUp(5,5,null)]))""")
    assert out == [False, True, True, False, True, True]


def test_no_candle_chart_decides_colour_by_open_alone():
    bad = [n for n, s in ALL_JS.items() if re.search(r"\.c>=\w+\.o\?|=>\w\.c>=\w\.o\b|c>=o\)u", s)]
    assert not bad, bad


def test_missing_points_break_the_line_instead_of_becoming_zero():
    out = _node(CORE + _line("const x6Sp", "34-radar-market.js") + "\n" + _fn("v4oLine", "41-overview.js") + """
console.log(JSON.stringify([x6Sp([17000,null,17100,17200]),v4oLine([17000,'',17100,17200],90,30,2),numGap([0,null,'',3])]))""")
    for d in out[:2]:
        assert d.count("M") == 2 and d.count("L") == 1, d      # 缺的那格斷開；第三點仍在自己的位置
        assert "NaN" not in d
    assert out[2] == [0, None, None, 3]


def test_missing_months_and_quarters_leave_a_gap():
    out = _node(_fn("v5Gap", "35-research-v5.js") + _fn("macFill", "34d-macro.js") + _line("const macMiss", "34d-macro.js") + """
const r=v5Gap([{ym:'2025-11'},{ym:'2026-02'}],1,x=>x.ym,ym=>({ym,gap:1}));
const q=v5Gap([{date:'2025-03-31'},{date:'2025-12-31'}],3,x=>x.date,d=>({date:d,gap:1}));
const m=macFill([['2025-09',4.4],['2025-11',4.5]]);
console.log(JSON.stringify([r.map(x=>x.ym),q.map(x=>x.date.slice(0,7)),m,macMiss(m),macFill([['2025-09-01',1],['2025-11-01',2]]).length]))""")
    assert out[0] == ["2025-11", "2025-12", "2026-01", "2026-02"]
    assert out[1] == ["2025-03", "2025-06", "2025-09", "2025-12"]
    assert out[2][1] == ["2025-10", None] and out[3] == ["2025/10"] and out[4] == 2


def test_backtest_histogram_counts_every_trade_once():
    line = re.search(r"const bins=\[.*?hm=Math\.max\(1,\.\.\.hb\);", ALL_JS["34-radar-market.js"]).group(0)
    out = _node("const tr=[-9,-7,-6,-5.9,-1,0,3,9,12,30].map(x=>({pnl_pct:x}));" + line + "console.log(JSON.stringify([bins,hb]))")
    assert sum(out[1]) == 10
    assert out[1][0] == 2                                      # 只有 −9、−7 小於 −6


def test_timeline_bars_are_proportional_from_zero():
    s = ALL_JS["35k-stock-timeline.js"]
    assert "Math.max(18" not in s
    ex = re.search(r"bh=(Math\.abs\(v\|\|0\)\*sc),", s).group(1)
    pre = re.search(r"V=P\.map\(hv\).*?fz=bt\+mnv\*sc;", s, re.S).group(0)
    out = _node("const M=false,TP=7;const go=a=>{const y=0,h=60,P=a,hv=x=>x;const " + pre
                + "return a.map(v=>+(%s).toFixed(3)).concat(+fz.toFixed(3),+bt.toFixed(3));};" % ex
                + "console.log(JSON.stringify([go([10,5,1,null]),go([4,-2])]))")
    a, b = out
    assert a[1] == pytest.approx(a[0] / 2, abs=.01) and a[2] == pytest.approx(a[0] / 10, abs=.01) and a[3] == 0
    assert b[1] == pytest.approx(b[0] / 2, abs=.01) and b[2] == pytest.approx(b[3] - b[1], abs=.01)     # 虧損畫在零線下面


def test_funnel_is_linear_and_no_minimum_bar_length():
    s = ALL_JS["33-signals-holdings.js"]
    assert "Math.sqrt(v/mx)" not in s and "Math.max(14,r*100)" not in s and "Math.max(2,Math.round((Number(d.n)" not in s
    b = ALL_JS["35b-research-v5-data.js"]
    assert "Math.max(1,rv0/rmx" not in b and "Math.max(2,lv/lmx" not in b


def test_equity_curve_on_positions_page_shares_one_date_axis():
    s = ALL_JS["33-signals-holdings.js"]
    assert "eqB=x9Eq(pf,hist)" in s
    assert "i*W/Math.max(1,a.length-1)" not in s


def test_yield_spread_low_comes_from_daily_data():
    s = (ROOT / "macro_official.py").read_text(encoding="utf8")
    assert '"spread_min": min((p for p in sp if p[0] >= y1.isoformat())' in s
    assert "lo=c.spread_min||null" in ALL_JS["34d-macro.js"]
    assert hasattr(macro_official, "_weekly")


def test_revenue_pane_never_shows_a_month_before_its_filing_deadline():
    """月營收年增率副圖：申報期限（次月 10 日，遇假日順延）的隔天起才畫那個月；沒有資料就留空，不拿前一個月頂替。"""
    src = ALL_JS["35g-kline-indicators2.js"]
    fn = src[src.index("const KL_REVX="):src.index("KL_DEF.push(")]
    out = _node(fn + """
const dl=klRevDl(['2026-10-08','2026-10-12','2026-10-13','2026-12-10','2026-12-11'].map(d=>({d})));
console.log(JSON.stringify(['2026-10-12','2026-10-13','2026-12-10','2026-12-11','2026-01-05','2026-01-31','2027-02-15','2027-02-16'].map(d=>klRevPer(d,dl))))""")
    assert out == ["2026-08", "2026-09", "2026-10", "2026-11", "2025-11", "2025-12", "2026-12", "2027-01"]
    # 公告延長的月份和財經日曆同一份
    import calendar_rules
    ext = dict(re.findall(r"'(\d{4}-\d{2})':'(\d{4}-\d{2}-\d{2})'", src[src.index("const KL_REVX="):].split(";")[0]))
    assert ext == {k: v[0] for k, v in calendar_rules.REV_EXT.items()}
    s = ALL_JS["35g-kline-indicators2.js"]
    pane = s[s.index("if(sub==='rev')"):s.index("function klRevPer")]
    assert "k in m?m[k]:null" in pane and "Math.min(0," in pane and "Math.max(0," in pane      # 刻度含 0


# ---------- 12/28 站主：「數字跟數據切勿美化，但是可以做美編」 ----------
def test_no_chart_uses_curve_commands_or_smoothing():
    """資料線只能是點對點的直線（M／L／H／V）。C／Q／S／T 是曲線，會畫出不存在的價位。圖示（固定路徑、沒有資料）不在此限。"""
    curve = re.compile(r"[CQSTcqst]\$\{|['\"`][CQSTcqst]['\"`]\s*[:)+]")
    drawn = 0
    for name, s in ALL_JS.items():
        for m in re.finditer(r'<path[^<>]*?\bd="([^"]*\$\{[^"]*)"', s):
            assert not re.search(r"[CQSTcqst]\$\{", m[1]), (name, m[1][:80])
        for ln in s.splitlines():
            if re.search(r"L\$\{|\?'L':'M'|\?'M':'L'", ln):
                drawn += 1
                hit = curve.search(ln)
                assert not hit, (name, ln[max(0, hit.start() - 40):hit.end() + 40])
        for w in ("bezierCurveTo", "quadraticCurveTo", "catmull", "monotoneX", "lttb"):
            assert w.lower() not in s.lower(), (name, w)
    assert drawn > 12


def _points(vals, h=150):
    """用真的 rmPaint 畫一條線，回傳 SVG 路徑與縱軸範圍，讓測試從圖反推數字。"""
    src = ALL_JS["35i-research-mini.js"]
    r5 = ALL_JS["35-research-v5.js"]
    v5 = "\n".join(x for x in r5.splitlines() if re.match(r"const v5(E|F|S|Num)=", x)) + "\n" + r5[r5.index("const v5Ticks="):r5.index("const v5YAx=")]
    return _node(f"""const escH=String,window={{addEventListener(){{}}}},document={{addEventListener(){{}},querySelectorAll:()=>[]}};{v5}
{src[:src.index("function rmPick(")]}
let out='';const pl={{clientWidth:820,set innerHTML(x){{out=x;}}}},H={{clientWidth:820,querySelector:()=>pl,_i:null}},v={json.dumps(vals)};
H._o={{n:v.length,xl:i=>String(i),P:[{{h:{h},lines:[{{v,c:'red'}}]}}]}};rmPaint(H);
console.log(JSON.stringify([out.match(/<path d="([^"]*)" fill="none" stroke="red"/)[1],rmRange(H._o.P[0],v.length),{h}]));""")


def test_line_can_be_read_back_to_the_exact_numbers():
    """從畫出來的線反推每一點，要和原始數字一樣（誤差只來自 0.1 像素的取整）；點數不多不少，缺的那天斷開。"""
    vals = [5.24, 5.3, 5.38, 5.37, None, 5.41, 5.41, 5.42, 5.43, 5.12, 5.55]
    d, (lo, hi), h = _points(vals)
    assert not re.search(r"[A-KN-Zabcdefghijkmnopqrstuvwxyz]", d), d
    pts = [(m[0], float(m[1]), float(m[2])) for m in re.findall(r"([ML])(-?[\d.]+) (-?[\d.]+)", d)]
    real = [v for v in vals if v is not None]
    assert len(pts) == len(real) and [p[0] for p in pts].count("M") == 2 and pts[4][0] == "M"
    for (_c, _x, y), v in zip(pts, real):
        assert abs(hi - y / h * (hi - lo) - v) <= (hi - lo) / h * .051 + 1e-9, (v, y)
    step = (pts[-1][1] - pts[0][1]) / (len(vals) - 1)
    assert abs(pts[4][1] - pts[3][1] - 2 * step) < .2                              # 缺一天，橫軸就空一天


def test_watchlist_line_keeps_missing_days_as_gaps():
    r = _node(f"{CORE}\n{_fn('wlxSpark', '41-overview.js')}\nconsole.log(JSON.stringify(wlxSpark({{spark:[10,12,null,11,13]}})))")
    d = re.search(r' d="([^"]*)"', r)[1]
    assert d.count("M") == 2 and "96" in d and "72" in d, d


def test_no_bar_has_a_made_up_minimum_length():
    """柱長、條長只能是「數值÷最大值」。不加最小長度（小的看起來會比實際大）、不為了留縫減 1px。"""
    pat = re.compile(r"Math\.max\((?:\.[3-9]\d*|[1-9](?:\.\d+)?),(?:Math\.min\(\d+,)?(?:Math\.abs\((?!(?:PY|yo|y)\b|PY\()[a-z.]+\)|v|nv|w|Number\(r\.pct\)\|\|0)(?:\)|\*|/|,)")
    hits = [(n, m[0]) for n, s in ALL_JS.items() if n[:2] not in ("32",) for m in pat.finditer(s)]
    assert not hits, hits
    src = ALL_JS["35i-research-mini.js"]
    assert "hh=yb-ya;" in src and "99.4" not in src


def test_missing_trading_day_is_an_empty_slot_not_squeezed():
    fn = _fn("v5DayGap", "35b-research-v5-data.js")
    js = "const _v5={d:{trading_days:['2026-12-21','2026-12-22','2026-12-23','2026-12-24']}};%s;" % fn
    rows = [{"date": "2026-12-21", "r": 5}, {"date": "2026-12-22", "r": 6}, {"date": "2026-12-24", "r": 7}]
    assert _node(js + "console.log(JSON.stringify([v5DayGap(%s,'r'),v5DayGap(%s,'r')]))" % (
        json.dumps(rows), json.dumps(rows + [{"date": "2026-12-26", "r": 8}]))) == [[5, 6, None, 7], [5, 6, 7, 8]]


def test_compare_against_index_does_not_bridge_missing_days():
    d = _node(f"{_line('const v5Num=', '35-research-v5.js')}\n{_fn('wlRel', '37d-watchlist-table.js')}\n"
              "console.log(JSON.stringify(wlRel([10,11,null,12,13],[100,101,102,103,104])))")
    a = re.search(r'class="a" d="([^"]*)"', d)[1]
    assert a.count("M") == 2 and a.count("L") == 2, a


def test_layout_error_does_not_fall_back_to_the_old_charts():
    s = ALL_JS["32a-research-kline-fin.js"]
    body = s[s.index("function renderInstrument(d){"):]
    assert "klInit(" not in body and "finChartInit(" not in body and "x6-fail" in body


def test_unread_stock_is_not_called_unknown():
    """清單這次沒讀到時要說沒讀到，不可說成查無這個代號；前端只看旗標，不讀錯誤原文。"""
    import pathlib
    root = pathlib.Path(__file__).resolve().parents[1]
    js = (root / "templates" / "dashboard" / "32a-research-kline-fin.js").read_text(encoding="utf-8")
    body = js[js.index("function renderInstrument"):]
    assert body.index("d.info_failed") < body.index("查無 ${safe(d.code)}") and "info_" + "error" not in js
    assert 'out["info_failed"] = True' in (root / "routes" / "research.py").read_text(encoding="utf-8")
