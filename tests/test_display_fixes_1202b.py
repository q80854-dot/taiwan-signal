"""第三方複測（2026-12-02）顯示層修正：—%、-0、無成交頁首、配色、K 線標籤、漲跌停日期。只影響畫面。"""
import os, re, subprocess, json

SRC = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "templates", "dashboard.html"),
           encoding="utf-8").read()


def _fn(name):
    m = re.search(r"const " + name + r"=\(.*?\};", SRC, re.S)
    assert m, name
    return m.group(0)


def test_number_helpers_no_dash_percent_no_negative_zero():
    js = "\n".join([_fn("v5F"), _fn("v5S"), re.search(r"const v5SP=.*?;\n", SRC).group(0)]) + """
    console.log(JSON.stringify([v5F(-0.001,2),v5S(-0.004,2),v5SP(null,1),v5FP(undefined,1),v5SP(1.234,1),v5FP(-2.5,1),v5S(3,0),v5S(-3,0)]));"""
    out = json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=60).stdout)
    assert out == ["0.00", "0.00", "—", "—", "+1.2%", "-2.5%", "+3", "−3"]


def test_no_raw_percent_suffix_on_helpers():
    assert not re.search(r"\$\{v5[SF]\([^{}]*\)\}%", SRC)
    assert not re.search(r"v5[SF]\((?:[^()]|\([^()]*\))*\)\+'%'", SRC)


def test_no_trade_header_and_limit_date():
    assert "今日尚無成交 · 參考價（昨收）" in SRC and "當日無成交" in SRC
    assert "const ch=info.no_trade_today||info.close==null?null:" in SRC
    assert "交易所即時報價沒有提供漲跌停價" in SRC and " 盤）</small>" in SRC


def test_colors_follow_preference_and_tags_stay_in_chart():
    assert ".r-lv b.u{color:var(--up)}.r-lv b.d{color:var(--down)}" in SRC
    assert "rgba(200,16,46" not in SRC and "rgba(14,159,110" not in SRC
    assert "for(let i=tg.length-1,mx=256;i>=0;i--)" in SRC


def test_no_trade_clears_change():
    import inspect, stock_universe
    assert 's2["change"] = None                 # 沒成交就沒有今天的漲跌' in inspect.getsource(stock_universe)
