"""2026-12-27 市場環境：總經小卡、殖利率曲線、詳細面板、「現在的環境」的顯示規則。"""
import json
import pathlib
import re
import shutil
import subprocess

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
DASH = ROOT / "templates" / "dashboard"
MAC = (DASH / "34d-macro.js").read_text(encoding="utf-8")
MKT = (DASH / "34-radar-market.js").read_text(encoding="utf-8")
V5 = (DASH / "35-research-v5.js").read_text(encoding="utf-8")
CSS = (DASH / "15l-style-macro.html").read_text(encoding="utf-8")


def _js(expr, d=None, setup="", now="2026-12-27T04:00:00Z"):
    """只載入純函式與常數；畫面元素不存在。now 預設 2026-12-27 台北中午。"""
    if not shutil.which("node"):
        pytest.skip("no node")
    v5 = "\n".join(x for x in V5.splitlines() if re.match(r"const v5(E|F|S|SP|Num|C|Empty|Md)=|function v5(Card|Num)\(", x))
    m = "\n".join(x for x in MKT.splitlines()[:12] if x.startswith(("const x7Wk", "const x7Today", "const x7Add")))
    m += "\n" + "\n".join(x for x in MKT.splitlines() if x.startswith(("const C9_FOMC=", "const C16_CBC=", "const c16Md=", "const c16Dst=")))
    js = (f"Date.now=()=>Date.parse('{now}');" "const window={addEventListener(){}},document={documentElement:{classList:{contains:()=>globalThis.OWN||false}}};"
          "const escH=s=>String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/\"/g,'&quot;'),safeU=u=>/^https?:/.test(u)?u:'#',reBtn='';"
          + v5 + "\n" + m + "\n" + MAC + f"\n_mac.d={json.dumps(d)};{setup}\nconsole.log(JSON.stringify({expr}));")
    r = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr[-1500:]
    return json.loads(r.stdout)


def _e(**k):
    e = {"name": "x", "unit": "%", "freq": "M", "digits": 2, "period": "2026-11", "value": 2.53, "prev": 2.35, "prev_period": "2026-10",
         "spark": [["2026-09", 2.76], ["2026-10", 2.35], ["2026-11", 2.53]], "source": "行政院主計總處", "source_url": "https://data.gov.tw/dataset/6019",
         "fetched_at": 1798300000, "stale": False}
    e.update(k)
    return e


def test_cards_show_value_change_period():
    s = {"tw_cpi_yoy": _e(), "fed_target": _e(freq="S", period="2026-12-23", since="2026-12-10", value=4.25, low=4.0, prev=4.0,
                                             spark=[["2021-12-27", 0.25], ["2026-12-10", 4.25]]),
         "tw_signal": _e(unit="分", digits=0, period="2026-10", value=40, prev=41, light="紅", spark=[["2026-09", 41, "紅"], ["2026-10", 40, "紅"]])}
    a = _js("[macCard('tw_cpi_yoy'),macCard('fed_target'),macCard('tw_signal')]", {"series": s})
    assert "2.53%" in a[0] and "較前月 +0.18 百分點" in a[0] and "11 月資料" in a[0] and 'class="mac-ref"' in a[0]     # 2% 參考線
    assert "4.00–4.25%" in a[1] and "12/10 起" in a[1] and "下次 1/28" in a[1]
    assert "紅燈" in a[2] and "較前月 −1 分" in a[2]
    for h in a:
        assert h.startswith('<button type="button"') and "aria-label=" in h and not re.search(r'class="(up|down)"', h)      # 不套漲跌色


def test_missing_values_become_one_line_instead_of_a_row_of_dashes():
    """12/28：沒取得的指標合成一行說明（八個名字都在），有資料的照樣畫卡。"""
    names = ("聯準會利率", "美國 10 年期殖利率", "美國通膨", "美國失業率", "台灣央行利率", "台灣通膨", "台灣失業率", "台灣景氣燈號")
    h = _js("macCards()", {"series": {"tw_cpi_yoy": _e(value=None, prev=None, period=None, spark=[])}})
    assert h.count('class="mac-c"') == 0 and h.count("尚未取得") == 1 and all(n in h for n in names) and "NaN" not in h and "undefined" not in h
    one = _js("macCards()", {"series": {"tw_cpi_yoy": _e()}})
    assert one.count('class="mac-c"') == 1 and "台灣失業率" in one and one.count("尚未取得") == 1
    assert "總經資料這次沒有載入" in _js("macCards()", None)


def test_cbc_rate_not_confirmed_shows_dash():
    h = _js("macCard('cbc_rate')", {"series": {"cbc_rate": _e(freq="S", digits=3, value=None, last_known=2.125, prev=2.0, pending="2027-03-18", since="2026-12-18", period="2026-12-18")}})
    assert "<b>—</b>" in h and "待確認 3/18 會議決議" in h and "上次 2.125%" in h


def test_curve_shape_labels_and_missing_lines():
    assert _js("[-0.01,0,0.5,0.51,null].map(macShape)") == ["倒掛", "平坦", "平坦", "正斜率", "—"]
    c = {"tenors": ["3 個月", "2 年", "5 年", "10 年", "30 年"], "now": {"date": "2026-12-24", "v": [4.46, 4.85, 4.86, 5.04, 5.43]},
         "m1": {"date": "2026-11-24", "v": [4.36, 4.63, 4.69, 4.91, 5.3]}, "y1": None, "spread": ["2026-12-24", 0.58], "spread_y1": [["2026-11-24", 0.55], ["2026-12-24", 0.58]]}
    h = _js("macCurve()", {"series": {}, "curve": c})
    assert "+0.58 個百分點" in h and "正斜率" in h and "11/24" in h and "較早日期的資料尚未取得" in h
    assert "不能拿來預測哪一天" in h
    assert "殖利率資料尚未取得" in _js("macCurve()", {"series": {}, "curve": None})


def test_history_ranges_and_year_ago():
    pts = [[f"{y}-{m:02d}", y - 2000 + m / 10] for y in range(2015, 2027) for m in range(1, 13)][:-1]
    e = json.dumps(_e(points=pts, value=pts[-1][1]))
    r = _js(f"(()=>{{const e={e};return [macCut(e,1).length,macCut(e,5)[0][0],macCut(e,0).length,macYa(e),macRngs(e).map(x=>x[0])]}})()")
    assert r == [13, "2021-11", len(pts), ["2025-11", 25 + 1.1], [1, 5, 0]]
    s = json.dumps(_e(freq="S", period="2026-12-23", since="2026-12-10", value=4.25, points=[["2021-12-01", 0.25], ["2025-12-11", 3.75], ["2026-12-10", 4.25]]))
    r = _js(f"(()=>{{const e={s};return [macCut(e,1),macYa(e)]}})()")
    assert r == [[["2025-12-23", 3.75], ["2026-12-10", 4.25]], ["2025-12-11", 3.75]]
    d = json.dumps(_e(freq="D", period="2026-12-24", points=[["2025-11-01", 4.0], ["2026-12-24", 5.0]]))
    assert _js(f"macYa({d})") is None                        # 一年前那幾天沒有資料，不拿更早的代替


def test_axis_ticks_cover_range():
    for lo, hi in ((0, 4.9), (3.7, 4.3), (31.1, 33.3), (1.18, 2.2), (0, 44)):
        t = _js(f"macTicks({lo},{hi})")["t"]
        assert 2 <= len(t) <= 6 and all(lo - 1e-6 <= x <= hi + 1e-6 for x in t)


def test_panel_accessibility_and_no_forecast():
    assert "aria-modal" in MAC and "Escape" in MAC and "macKey" in MAC
    assert "市場預測值沒有可公開使用的來源，這裡只和前值比較" in MAC
    assert "requestAnimationFrame" not in MAC and "_error" not in MAC and "<!--" not in MAC
    assert "prefers-reduced-motion" in CSS


def test_no_prediction_or_advice_words():
    for w in ("預期", "可望", "將會", "適合買", "適合進場", "看好", "看壞", "優於"):
        assert w not in MAC, w


# ---------- 現在的環境 ----------
def _env(series=None, spread=None, vol=None, vix="void 0"):
    d = {"series": series or {}, "curve": {"spread": spread} if spread else None}
    rg = {"components": {"volatility": vol}} if vol else None
    return _js(f"(()=>{{const r=macEnv(_mac.d,{json.dumps(rg)},{vix});return {{r:Object.fromEntries(r.map(x=>[x.n,x])),say:macEnvSay(r)}}}})()", d)


def _ust(now, before):
    return {"ust_10y": _e(freq="D", period="2026-12-24", value=now, d20=["2026-11-25", before])}


@pytest.mark.parametrize("before,tag", [(4.89, "上升"), (4.90, "持平"), (5.18, "持平"), (5.19, "下降")])
def test_env_rate_boundaries(before, tag):
    got = _env(_ust(5.04, before))["r"]["資金成本"]
    assert got["tag"] == tag and got["at"] == "2026-12-24"


@pytest.mark.parametrize("latest,tag,lv", [(2.2, "升溫", "高於 2%"), (2.19, "持平", "高於 2%"), (1.81, "持平", "低於 2%"), (1.8, "降溫", "低於 2%"), (2.0, "持平", "正好 2%")])
def test_env_inflation_boundaries(latest, tag, lv):
    sp = [["2026-08", 2.0], ["2026-09", 2.0], ["2026-10", 2.0], ["2026-11", latest]]
    r = _env({"tw_cpi_yoy": _e(value=latest, spark=sp)})["r"]
    assert r["台灣通膨"]["tag"] == tag and lv in r["台灣通膨"]["why"]
    assert r["美國通膨"]["tag"] is None


def test_env_inflation_crosses_year_and_refuses_gaps():
    ok = [["2025-10", 3.0], ["2025-11", 3.0], ["2025-12", 3.0], ["2026-01", 3.5]]
    assert _env({"us_cpi_yoy": _e(value=3.5, period="2026-01", spark=ok)})["r"]["美國通膨"]["tag"] == "升溫"
    r = _env({"us_cpi_yoy": _e(value=3.5, period="2026-01", spark=ok[:1] + ok[2:])})["r"]["美國通膨"]
    assert r["tag"] == "高於 2%" and "前 3 個月資料不全" in r["why"]


@pytest.mark.parametrize("now,tag", [(32.32, "走貶"), (32.31, "穩定"), (31.69, "穩定"), (31.68, "走升")])
def test_env_twd_boundaries(now, tag):
    y1 = {"lo": ["2026-02-26", 31.0], "hi": ["2026-11-25", 33.0]}
    r = _env({"usdtwd": _e(unit="元", digits=3, freq="D", period="2026-12-24", value=now, d20=["2026-11-25", 32.0], y1=y1)})["r"]["新台幣"]
    assert r["tag"] == tag and "一年區間" in r["why"]


def test_env_curve_volatility_and_owner_vix():
    v = {"state": "normal", "label": "正常波動", "annualized_pct": 18.4, "asof": "2026-12-24"}
    m = _env(spread=["2026-12-24", -0.01], vol=v)
    assert m["r"]["殖利率曲線"]["tag"] == "倒掛" and m["r"]["台股波動"]["tag"] == "正常波動" and m["r"]["台股波動"]["at"] == "2026-12-24"
    assert "美國 VIX" not in m["r"]                                                            # 會員沒有這一列
    for p, t in ((19.9, "平穩"), (20, "偏高"), (30, "恐慌")):
        assert _env(vix=json.dumps({"price": p, "asof": "2026-12-23"}))["r"]["美國 VIX"]["tag"] == t
    h = _js("[macEnvCard(),(globalThis.OWN=true,macEnvCard())]", None, "var _x6={e:{st:{market_overview:{index:{vix:{price:18}}}}}};")
    assert "VIX" not in h[0] and "VIX" in h[1]


def test_env_sentence_needs_three_and_names_missing():
    assert _env()["say"] == "資料不足，先看下方各項。"
    two = _env(_ust(5.04, 4.9), ["2026-12-24", 0.58])["say"]
    assert two == "資料不足，先看下方各項。"
    s = dict(_ust(5.04, 4.9), tw_cpi_yoy=_e(spark=[["2026-08", 2.5], ["2026-09", 2.5], ["2026-10", 2.5], ["2026-11", 2.53]]))
    say = _env(s, ["2026-12-24", 0.58])["say"]
    assert say.startswith("美債殖利率近一個月大致持平；殖利率曲線正斜率；台灣通膨持平、高於 2%。")
    assert "美國通膨、新台幣、台股波動：資料未取得。" in say


def test_env_refuses_stale_numbers():
    """這次沒有更新到的舊數字照列（附日期），但不產生方向標籤，也不進摘要。"""
    y1 = {"lo": ["2026-02-26", 31.0], "hi": ["2026-11-25", 33.0]}
    sp = [["2026-08", 2.0], ["2026-09", 2.0], ["2026-10", 2.0], ["2026-11", 2.9]]
    s = {"ust_10y": dict(_ust(5.04, 4.5)["ust_10y"], stale=True), "us_cpi_yoy": _e(value=2.9, spark=sp, stale=True), "tw_cpi_yoy": _e(value=2.9, spark=sp, stale=True),
         "usdtwd": _e(unit="元", digits=3, freq="D", period="2026-12-24", value=32.9, d20=["2026-11-25", 32.0], y1=y1, stale=True)}
    d = {"series": s, "curve": {"spread": ["2026-12-24", 0.58], "stale": True}}
    vol = {"components": {"volatility": {"state": "normal", "label": "正常波動", "annualized_pct": 18.4, "asof": "2026-11-30"}}}
    r = _js(f"(()=>{{const r=macEnv(_mac.d,{json.dumps(vol)},{{price:18,asof:'2026-11-30'}});return [r,macEnvSay(r)]}})()", d)
    assert len(r[0]) == 7
    for x in r[0]:
        assert x["tag"] is None and "這次沒有更新到，不判斷" in x["why"] and x["at"], x["n"]
    assert r[1] == "資料不足，先看下方各項。"
    s["tw_cpi_yoy"]["stale"] = s["us_cpi_yoy"]["stale"] = False
    d["curve"]["stale"] = False
    say = _js("macEnvSay(macEnv(_mac.d,null,void 0))", d)
    assert "資金成本、新台幣：這次沒有更新到，不判斷。" in say and "走貶" not in say and "台股波動：資料未取得。" in say


def test_stale_curve_and_fx_are_marked():
    c = {"stale": True, "tenors": ["3 個月", "10 年"], "now": {"date": "2026-12-10", "v": [4.4, 5.0]}, "m1": None, "y1": None, "spread": ["2026-12-10", 0.6], "spread_y1": []}
    h = _js("[macCurve(),macFx()]", {"curve": c, "series": {"usdtwd": _e(unit="元", digits=3, freq="D", period="2026-12-10", value=32.1, stale=True)}})
    assert "12/10　沿用" in h[0] and "最近一筆（12/10）" in h[0] and "現在（" not in h[0] and "12/10　沿用" in h[1]


def test_threshold_uses_unrounded_change():
    """32.000 → 32.319 是 0.996875%，沒到 1%；文字也不可四捨五入成 +1.00%。"""
    for now, tag in ((32.319, "穩定"), (31.681, "穩定"), (32.32, "走貶"), (31.68, "走升")):
        r = _env({"usdtwd": _e(unit="元", digits=3, freq="D", period="2026-12-24", value=now, d20=["2026-11-25", 32.0])})["r"]["新台幣"]
        assert r["tag"] == tag and ("1.00%" in r["why"]) == (tag != "穩定"), r
    sp = [["2026-08", 2.0], ["2026-09", 2.1], ["2026-10", 2.11], ["2026-11", 2.267]]       # 差 0.197：持平，不寫 +0.20
    r = _env({"tw_cpi_yoy": _e(value=2.267, spark=sp)})["r"]["台灣通膨"]
    assert r["tag"] == "持平" and "+0.197" in r["why"]


def test_change_label_names_the_date_when_days_are_missing():
    f = lambda p, q: _js("macChg('usdtwd',_mac.d)", _e(unit="元", digits=3, freq="D", period=p, value=32.5, prev=32.4, prev_period=q))
    assert f("2026-12-21", "2026-12-18").startswith("較前一日") and f("2026-12-21", "2026-12-11").startswith("較 12/11 ")


@pytest.mark.parametrize("now,fed,cbc", [
    ("2026-12-09T18:59:00Z", "下次 12/10", "下次 12/17"),      # 台北 12/10 02:59，冬令 03:00 才公布
    ("2026-12-09T19:01:00Z", "下次 1/28", "下次 12/17"),
    ("2026-06-17T18:01:00Z", "下次 7/30", "今日會後公布"),     # 夏令 02:00；6/18 是央行會議日
    ("2026-12-17T16:01:00Z", "下次 1/28", "下次 3/18")])
def test_next_date_respects_release_time(now, fed, cbc):
    assert _js("[macNext('fed_target'),macNext('cbc_rate')]", None, now=now) == [fed, cbc]


def test_next_us_release_skips_todays_finished_event():
    ev = [{"zh": "消費者物價指數（CPI）年增", "date": d, "time": "21:30", "actual": None} for d in ("2027-01-13", "2026-12-27")]
    s = f"_mac.ec={json.dumps({'events': ev})};"
    assert _js("macNext('us_cpi_yoy')", None, s, now="2026-12-27T13:29:00Z") == "下次 12/27"
    assert _js("macNext('us_cpi_yoy')", None, s, now="2026-12-27T13:31:00Z") == "下次 1/13"


def test_panel_history_is_refetched_when_card_is_newer():
    setup = ("var calls=[];function x6Get(u,t){calls.push([u,t]);return new Promise(()=>{});}macShell=()=>({querySelector:()=>null});macPanel=()=>{};"
             "const H=o=>({...o,points:[]});")
    e = _e()
    run = lambda h: _js(f"(()=>{{_mac.h.tw_cpi_yoy=H({json.dumps(h)});macOpen('tw_cpi_yoy');return [calls,!!_mac.h.tw_cpi_yoy]}})()", {"series": {"tw_cpi_yoy": e}}, setup)
    assert run(e) == [[], True]
    for k, v in (("period", "2026-10"), ("fetched_at", 1), ("stale", True)):
        assert run(dict(e, **{k: v})) == [[["/api/macro/tw_cpi_yoy", 0]], False], k


def test_env_not_wired_to_decisions():
    fac = MKT[MKT.index("function e6Factors()"):MKT.index("const E6_SRC=")]
    assert "_mac" not in fac and "macEnv" not in fac
    for f in ("scanner.py", "signal_engine.py", "risk_manager.py", "strategy_version.py"):
        assert "macro_official" not in (ROOT / f).read_text(encoding="utf-8"), f


# ---------- 版面：分頁、移除與收合 ----------
TOOLS = (DASH / "17a-body-pages-tools.html").read_text(encoding="utf-8")


def test_tabs_and_sections():
    tabs = re.search(r'id="e6-tabs">(.*?)</div>', TOOLS, re.S).group(1)
    assert re.findall(r'data-t="(\w+)"', tabs) == ["all", "mac", "flow"]                    # 12/28：類股併回市場總覽
    draw = MKT[MKT.index("function e6Draw(){"):]
    for gone in ("成交值前 10", "類股熱力圖", "加權指數均線'", "三大法人大台淨部位"):
        assert gone not in draw, gone
    out = draw[draw.index("el.innerHTML=x6FailNote(E6_SRC)"):draw.index("macDraw();")]
    assert "flow:()=>seC+ifC" in out and "macSec()" in out                              # 成交、漲跌家數、類股只留在市場總覽
    assert "/api/market/rankings" not in MKT[MKT.index("async function e6Load"):MKT.index("function e6Factors")]
    assert "ifC" not in out.split("||(()=>")[1]      # 預設頁不顯示板塊與類股


def test_ma_sentence():
    ser = [{"d": f"d{i:03d}", "c": 100 + i} for i in range(250)]
    fn = MKT[MKT.index("function e6Ma("):MKT.index("/* 法人板塊的日期")]
    v5 = "\n".join(x for x in V5.splitlines() if re.match(r"const v5(E|F|S|SP|Num|C|Empty)=|function v5(Card|Num)\(", x))
    if not shutil.which("node"):
        pytest.skip("no node")
    js = f"const escH=String;{v5}\n{fn}\nconsole.log(JSON.stringify([e6MaSay({{series:{json.dumps(ser)}}}),e6MaSay(null),e6MaSay({{series:{json.dumps(ser[:30])}}})]))"
    r = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr[-800:]
    a = json.loads(r.stdout)
    assert a == ["加權指數 349，站上 6／6 條均線", "加權指數日線暫時無法讀取", "加權指數 129，站上 3／3 條均線"]


def test_sector_link_works_without_target():
    setup = ("const calls=[];const go=x=>calls.push(x);document.getElementById=()=>null;")
    assert _js("(macSec(),[calls,window._moTo])", None, setup) == [["marketoverview"], "mo-sector"]
    assert _js("(macSec(),calls)", None, setup + "var moGo=x=>calls.push('mo:'+x);") == ["mo:mo-sector"]


def test_dead_blocks_removed():
    allsrc = "".join(p.read_text(encoding="utf-8") for p in DASH.iterdir())
    for x in ("market-env-body", "cat-advice-body", "universe-body", "fetchUniverse", "function renderMarket("):
        assert x not in allsrc, x


def test_ranges_never_claim_more_history_than_available():
    def rng(first, last):
        return _js(f"macRngs({json.dumps(_e(freq='D', period=last, points=[[first, 1.0], [last, 2.0]]))}).map(x=>x[0])")
    assert rng("2025-01-02", "2026-12-24") == [1, 0]                 # 約 2 年：不給「5 年」
    assert rng("2021-12-01", "2026-12-23") == [1, 5]
    assert rng("2026-09-01", "2026-12-24") == [0]
    e = json.dumps(_e(freq="D", period="2026-12-24", points=[["2025-01-02", 1.0], ["2026-12-24", 2.0]]))
    assert _js(f"[macSpan({e},0),macSpan({e},1)]") == ["2025 年 1 月以來", "近 1 年"]
