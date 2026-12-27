"""2026-12-27 個股研究頁改版：共用小圖、法人堆疊、大戶走勢（實際用 node 執行分段檔，不只比對字串）。"""
import json
import os
import subprocess

from tests._appsrc import dashboard_part

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PARTS = ["35-research-v5.js"]     # 連同 35a～35j 一起讀
PRE = """
const el=()=>({style:{},dataset:{},appendChild(){},querySelectorAll:()=>[],classList:{add(){},toggle(){},contains:()=>!!globalThis.OWNER},setAttribute(){}});
globalThis.window=globalThis;globalThis.document={getElementById:()=>null,querySelector:()=>null,querySelectorAll:()=>[],createElement:el,head:el(),documentElement:el(),addEventListener(){}};
globalThis.localStorage={getItem:()=>null,setItem(){}};
globalThis.addEventListener=()=>{};
const escH=s=>String(s).replace(/[&<>"']/g,c=>'&#'+c.charCodeAt(0)+';'),jsA=s=>String(s),escA=s=>String(s),safeU=s=>s;
const wlStar=()=>'',fmtMinguoYM=v=>v,rocP=v=>v,x6Md=v=>v,x6Pct=v=>v,x8Date=v=>String(v||'').slice(0,10),x8ResL=v=>v,v4oAv=()=>'',v3Arr=()=>'',v3MonthsBack=(d,m)=>{const t=new Date(d+'T00:00:00Z');t.setUTCMonth(t.getUTCMonth()-m);return t.toISOString().slice(0,10);};
const todayISO=()=>'2026-12-24';var _me=null,_v3Hist=null,_wl=[];const v3LoadHist=()=>Promise.resolve();
const text=h=>h.replace(/<[^>]+>/g,' ').replace(/\\s+/g,' ');
"""


def run(expr, pre=""):
    """載入個股研究相關分段後執行 expr，回傳 JSON。"""
    src = "\n".join(dashboard_part(p) for p in PARTS)
    p = subprocess.run(["node", "-"], input=PRE + src + "\n" + pre + "\nconsole.log(JSON.stringify(" + expr + "));",
                       capture_output=True, text=True, timeout=60, cwd=ROOT)
    assert p.returncode == 0, p.stderr[-1500:]
    return json.loads(p.stdout.strip().splitlines()[-1])


DAYS = ["2026-12-%02d" % d for d in (17, 18, 21, 22, 23, 24)]


def _inst(skip=()):
    v = {d: (100 * (i - 2), 10, -5) for i, d in enumerate(DAYS)}
    return [{"date": d, "foreign": f, "trust": t, "dealer": e, "total": f + t + e} for d, (f, t, e) in v.items() if d not in skip][::-1]


def _set(**kw):
    d = {"code": "2330", "ticker": "2330.TW", "info": {"code": "2330"}, "trading_days": DAYS, "inst": {"days": _inst()},
         "ohlcv": {"dates": DAYS, "closes": [10, 11, 12, 13, 14, 15]}}
    fm = kw.pop("fm", {"public_only": True})
    d.update(kw)
    return f"_v5.d={json.dumps(d)};_v5.fm={json.dumps(fm)};"


# ── P1-3 法人堆疊 ──
def test_flow_missing_day_is_blank_not_zero():
    r = run("[rsFlowDays(v5Inst(),20).map(x=>[x.date,x.miss||0,x.foreign??null]),_rmQ.length&&_rmQ[0].n,_rmQ[0].rd(3),_rmQ[0].P.length]",
            _set(inst={"days": _inst(skip=("2026-12-22",))}) + "rsFlowC();")
    assert [x[0] for x in r[0]] == DAYS and r[0][3] == ["2026-12-22", 1, None]
    assert r[1] == 6 and "沒有法人資料" in r[2] and r[3] == 2                   # 上：收盤價；下：法人


def test_flow_sentence_and_single_day():
    s = run("text(rsFlowSay(v5Inst()))", _set())
    assert "外資 連 3 買 （+600 張）" in s and "投信 連 6 買 （+60 張）" in s
    one = run("[text(rsFlowC()),_rmQ.length]", _set(ticker="6488.TWO", inst={"days": _inst()[:1]}))
    assert one[1] == 0 and "只提供最新一日" in one[0] and "+300" in one[0]           # 上櫃只有一日：不畫圖，數字照列


def test_flow_legend_keeps_at_least_one():
    r = run("[_v5.cfOff,_rmQ[_rmQ.length-1].P.slice(-1)[0].bars.length]",
            _set() + "v5Draw=()=>{};rsFlowTog('foreign');rsFlowTog('trust');rsFlowTog('dealer');rsFlowC();")
    assert r == [{"foreign": True, "trust": True}, 1]


def test_foreign_hold_research_source_is_never_shown():
    assert run("rsHold(_v5.fm)", _set(foreign_holding={"ratio": 41.2, "date": "20261224", "source": "finmind"}))["r"] is None
    assert run("rsHold(_v5.fm)", _set(foreign_holding={"ratio": 41.2, "date": "20261224"})) == {"r": 41.2, "d": "12/24", "c": None}
    src = open(os.path.join(ROOT, "routes", "research.py"), encoding="utf-8").read()
    i = src.index('_resolve("foreign_holding")')
    assert 'if _ro and (out.get("foreign_holding") or {}).get("source") == "finmind"' in src[i:i + 200]   # 後端就不送給會員


def test_backend_gives_sixty_days():
    src = open(os.path.join(ROOT, "routes", "research.py"), encoding="utf-8").read()
    assert "get_inst_dates(limit=65)" in src and "[:60]" in src and "range(100, -1, -1)" in src


# ── 共用小圖 ──
def test_chart_range_and_ticks():
    r = run("""[rmRange({zero:true,stack:true,bars:[{v:[5,null]},{v:[5,-4]}]},2),rmRange({lines:[{v:[null,null]}]},2),rmTicks([-900,8000],3)]""")
    assert r[0][0] < -4 and r[0][1] > 10 and r[1] is None
    assert min(r[2]) <= 0 < max(r[2]) and len(r[2]) >= 3


def test_strip_caps_outliers():
    h = run("[rmStrip([5,10,20,30,80,400],120,v=>String(v)),rmStrip([5,10,20,30,80,400],20,v=>String(v)),rmStrip(null,3,String)]")
    assert "&gt; " in h[0] and "left:100.0%" in h[0] and "第 95 百分位" in h[0]
    assert "&gt; " not in h[1] and h[2] == ""


# ── P1-9 大戶走勢 ──
def test_holder_weeks_break_at_missing_week():
    w = [{"date": "20261204", "big": 60, "k1000": 50}, {"date": "20261211", "big": 61, "k1000": 50}, {"date": "20261225", "big": 62, "k1000": None}]
    r = run(f"v5WkSlots({json.dumps(w)},new Map([['2026-12-10',9],['2026-12-24',12]])).map(x=>[x.miss||0,x.date||null,x.px??null])")
    assert r == [[0, "20261204", None], [0, "20261211", 9], [1, None, None], [0, "20261225", 12]]


# ── P1-4 營收 ──
REV = {"monthly_revenue": {"period": "11511", "revenue": 286400, "revenue_ly": 258000, "cum_revenue": 2913000, "yoy_pct": 11.0, "mom_pct": 4.1, "cum_yoy_pct": 28.9},
       "fin_series": {"revenue": [{"period": "2026-08", "yoy_pct": 5, "mom_pct": 1}, {"period": "2026-09", "yoy_pct": -3, "mom_pct": 1}, {"period": "2026-11", "yoy_pct": 11, "mom_pct": 4.1}], "margin": []}}


def test_revenue_units_and_missing_month():
    r = run("[rsRev(),rsYoySeries(24).map(x=>[x.period,x.yoy_pct]),text(rsRevC()),rsPm(-1),rsPm(1)]", _set(**REV))
    assert r[0]["rev"] == 286.4e6 and r[0]["ym"] == "2026-11"                        # 官方是千元
    assert r[1] == [["2026-08", 5], ["2026-09", -3], ["2026-10", None], ["2026-11", 11]]   # 缺 10 月留空
    assert r[1][-1][0] == r[0]["ym"] and "2025/11" in r[2] and "11 月營收" in r[2]
    assert "down" in r[3] and "up" in r[4]


def test_revenue_single_month_has_no_chart():
    d = dict(REV, fin_series={"revenue": REV["fin_series"]["revenue"][-1:], "margin": []})
    r = run("[text(rsRevC()),_rmQ.length]", _set(**d))
    assert r[1] == 0 and "目前只有 1 個月" in r[0]


# ── P1-5 獲利拆解 ──
def _inc(**y):
    ytd = dict({"date": "2026-09-30", "revenue": 441e8, "gross": 90e8, "op": 44e8, "net": 72e8, "eps": 15.0}, **y)
    return {"public_only": True, "income": {"ok": True, "fallback": "official", "quarters_in_ytd": 3, "kind": "ci", "ytd": ytd, "quarters": []}}


def test_waterfall_adds_up_to_net():
    rows = run("rsFallRows(_v5.fm.income.ytd)", _set(fm=_inc()))
    d = {r["n"]: r["b"] - r["a"] for r in rows}
    assert d["營收"] + d["營業成本"] == d["毛利"] and d["毛利"] + d["營業費用等"] == d["營業利益"]
    assert d["營業利益"] + d["業外與稅"] == d["淨利"] and next(r for r in rows if r["n"] == "業外與稅")["k"] == "add"
    t = run("text(rsFallC())", _set(fm=_inc()))
    assert "2026 年前 3 季累計" in t and "最後留下 16.3 元" in t and "相減" in t


def test_waterfall_skipped_without_gross():
    fm = _inc(gross=None, op=None)
    fm["income"].update(kind="fh", revenue_label="淨收益")
    r = run("[rsFallRows(_v5.fm.income.ytd),rsFallC()]", _set(fm=fm, profitability_quality={"industry_type": "fh"}))
    assert r[0] is None and "rm-f" not in r[1] and "金融保險業沒有毛利" in r[1]
    assert "虧損 <b class=\"down\">1.6 元" in run("rsFallC()", _set(fm=_inc(net=-7e8)))


# ── P1-6 估值位置 ──
def test_valuation_position_card():
    pz = {"sector": "半導體業", "n": 90, "rank_by_pe": [18, 80], "rank_by_yield": [40, 90], "pe_q": [5, 10, 20, 30, 80, 400], "yield_q": [0, 1, 2, 3, 6, 9]}
    t = run("text(rsValC())", _set(peers=pz, valuation={"pe": 12.3, "yield_pct": 2.0}))
    assert "第 18／80 名（由低到高）" in t and "中位 20.0" in t and "便宜" not in t
    t = run("rsValC()", _set(peers=dict(pz, rank_by_pe=None), valuation={"pe": None, "yield_pct": 2.0}))
    assert "官方未提供本益比" in t and t.count('class="rm-st"') == 2 and t.count("本檔 ") == 2   # 沒有本益比就不放點（只剩殖利率：點＋說明文字）


def test_peers_block_quantiles(monkeypatch):
    import app
    import fundamentals
    import stock_universe
    u = [{"code": str(1100 + i), "name": "n", "sector": "水泥工業", "close": 10.0, "change_pct": 0.1 * i, "volume_lots": 10, "quote_date": "2026-12-24"} for i in range(9)]
    monkeypatch.setattr(stock_universe, "build_live_universe", lambda **k: u)
    monkeypatch.setattr(fundamentals, "fetch_valuation_map", lambda: {str(1100 + i): {"pe": float(i), "yield_pct": float(i)} for i in range(9)})
    p = app._peers_block("1103", "水泥工業")
    assert p["pe_q"][0] == 1 and p["pe_q"][2] == p["median_pe"] == 4.5 and p["pe_q"][-1] == 8 and p["rank_by_pe"] == [3, 8]
    assert p["yield_q"][0] == 0 and p["yield_q"][2] == 4                                    # 殖利率 0 是真的 0，要算
    monkeypatch.setattr(stock_universe, "build_live_universe", lambda **k: u[:4])
    assert app._peers_block("1103", "水泥工業")["pe_q"] is None                             # 同業太少不畫


# ── P1-8 ──
def test_tabs_announce_current_and_debt_is_neutral():
    s = dashboard_part("35b-research-v5-data.js")
    assert "setAttribute('aria-current','page')" in s
    i = s.index("const debtC=")
    assert "--chart-down" not in s[i:s.index("經營效率天數", i)]


def test_profit_period_is_spelled_out():
    q1 = _inc(date="2026-03-31")
    q1["income"]["quarters_in_ytd"] = 1
    assert "2026 年第 1 季" in run("text(rsFallC())", _set(fm=q1)) and "累計 ·" not in run("text(rsFallC(1))", _set(fm=q1))
    own = {"income": {"quarters": [{"date": "2026-09-30", "revenue": 189e8, "gross": 42e8, "op": 20e8, "net": 25e8, "eps": 6.1}]}}
    t = run("text(rsFallC())", _set(fm=own))
    assert "2026 第 3 季" in t and "累計" not in t


# ── P1-1 重點整理 ──
KEY = {"sc": {"tot": 74, "lab": "偏多", "tech": 63, "chip": 90, "fund": 72}, "bull": ["甲", "乙", "丙", "丁"], "risk": ["戊"], "sr": {}, "act": "", "plan": "", "sess": "",
       "rk": [["未列入", "", "注意股", "目前未列入"], ["✕ 警示", "alert", "公司警示", ""], ["一般區間", "", "融資使用率", "3%"]]}


def _key(**kw):
    return run(f"rsKeyC({json.dumps(dict(KEY, **kw))})", _set())


def test_key_card_at_most_three_each_and_alerts_first():
    h = _key()
    top = h.split("<details")[0]
    assert top.count(">▲<") == 3 and "丁" not in top and "丁" in h
    assert top.index("公司警示") < top.index("戊") and "注意股" not in top and "其他檢查正常（2 項）" in h   # 異常先列，正常的收起來


def test_key_card_unknown_is_said_and_no_total_without_data():
    h = _key(rk=[["—", "", "注意股／處置股", "名單暫時讀不到"]], sc={"tot": None, "lab": "—", "tech": 63, "chip": None, "fund": None})
    assert "資料不足，不給總分" in h and "名單暫時讀不到" in h.split("<details")[0] and "其他檢查正常" not in h
    assert "籌碼面需要本頁連續 20 個交易日" in h


def test_overview_shows_alert_and_star_once():
    s = dashboard_part("35b-research-v5-data.js")
    ov = s[s.index("function v5TabOv("):s.index("function v5TabTech(")]
    assert "mwAlertOpen" not in ov and "wlStar" not in ov                                  # 頁首已有，總覽不再重複


# ── P1-7 事件與公告 ──
def test_events_future_first_and_no_duplicates():
    ann = {"ok": True, "days": 30, "items": [{"date": f"2026-12-{d:02d}", "subject": f"公告{d}"} for d in (22, 18, 15, 10, 8, 4)] + [{"date": "2026-12-03", "subject": "受邀參加法人說明會"}]}
    fm = {"public_only": True, "dividend": {"records": [{"ex_cash": "2027-01-05", "pay": "2027-02-01", "cash": 4.5}]}}
    pre = _set(fm=fm, announcements=ann, ex_dividend=[{"date": "2027-01-05", "type": "息", "cash": "4.5"}, {"date": "2026-12-01", "type": "息", "cash": "1"}])
    h = run("rsEventC()", pre)
    fut = h[:h.index("最近公告")]
    assert fut.count("<li>") == 3 and fut.index("01/05") < fut.index("01/10") < fut.index("02/01") and "12/01" not in fut
    assert fut.count("月營收公布") == 1 and h.count("公告22") == 1
    first = h[h.index("最近公告"):h.index("<details")]
    assert first.count("<li>") == 5 and "看其餘 2 則" in h and "法說會" in h
    assert "01/05 除息" in run("rsExTag()", pre)


def test_events_read_failure_is_not_no_event():
    h = run("rsEventC()", _set(announcements={"ok": False, "items": []}, failed_blocks=[{"block": "ex_dividend"}]))
    assert "除權息預告暫時讀不到" in h and "預告表裡沒有這檔" not in h and "重大訊息公告暫時查不到" in h


def test_next_revenue_deadline():
    assert run("['2026-12-10','2026-12-11','2026-12-24','2026-01-05'].map(rsNextRev)") == ["2026-12-10", "2027-01-10", "2027-01-10", "2026-01-10"]


# ── P1-2 頁首 ──
def test_header_three_numbers():
    pz = {"median_pe": 24.6}
    h = run("text(rsHead3(_v5.d,'1 張','2 億',66))", _set(peers=pz, valuation={"pe": 21.4, "yield_pct": 2.35}))
    assert "成交量" in h and "21.4" in h and "中位 24.6" in h and "殖利率" in h
    h = run("text(rsHead3(_v5.d,'1 張','2 億',66))", _set(valuation={"pe": None}, info={"code": "0050"}))
    assert "成交值" in h and "52 週位置" in h and "本益比" not in h
    s = dashboard_part("35b-research-v5-data.js")
    assert "規模<b>" not in s and "${_own?`<div class=\"o-stat\">掃描池" in s


def test_header_pe_same_as_card():
    assert run("rsPe()", _set(valuation={"pe": None}, fm={"valuation": {"per": {"cur": 29.5}}})) == 29.5
    assert run("rsPe()", _set(valuation={"pe": 20.1}, fm={"valuation": {"per": {"cur": 29.5}}})) == 20.1


# ── P2-5 期間報酬 ──
def test_period_return_blank_when_history_too_short():
    r = run("rsRet(_B).rows.map(x=>[x.n,x.a==null?null:+x.a.toFixed(2)])",
            "const _B=[['2026-11-20',100],['2026-12-17',110],['2026-12-24',121]].map(([d,c])=>({d,c}));")
    assert r == [["1 週", 10.0], ["1 個月", 21.0], ["3 個月", None], ["6 個月", None], ["今年以來", None], ["1 年", None]]


# ── P2-3 同業比較 ──
ROWS = [{"code": "1101", "name": "甲", "close": 10, "change_pct": 1.0, "pe": 20, "pb": 1, "yield_pct": 0, "value_yi": 9},
        {"code": "1102", "name": "乙", "close": 20, "change_pct": -2.0, "pe": None, "pb": 2, "yield_pct": 3, "value_yi": 5},
        {"code": "1103", "name": "丙<b>", "close": None, "change_pct": None, "pe": 8, "pb": 3, "yield_pct": 5, "value_yi": None, "self": True, "other_time": True}]
CP = "globalThis._cp={codes:['1101']};globalThis.CP_MAX=4;globalThis.cpRead=()=>{};"


def test_peer_sort_puts_missing_last_both_ways():
    ids = "rsPeerSort(%s,{k:'pe',d:%d}).map(x=>x.code)"
    assert run("[" + ids % (json.dumps(ROWS), 1) + "," + ids % (json.dumps(ROWS), -1) + "]") == [["1103", "1101", "1102"], ["1101", "1103", "1102"]]
    assert run(f"rsPeerSort({json.dumps(ROWS)},null).map(x=>x.code)") == ["1101", "1102", "1103"]


def test_peer_card_rank_compare_and_keyboard():
    pz = {"sector": "水泥工業", "n_ranked": 3, "quote_date": "2026-12-24", "phase": "close", "rank_by_change": 2, "n_change": 7, "avg_change_pct": 0.4, "rows": ROWS}
    h = run("rsPeerC()", _set(peers=pz) + CP + "_v5.ps={k:'pe',d:1};")
    assert "第 <b>2</b>／7 名" in h and "+0.40%" in h
    assert h.count("<tr") == 4 and h.count('type="button" onclick="goToInstrument') == 3      # 每列名稱是按鈕，鍵盤可到
    assert 'aria-sort="ascending"' in h and h.count("rsCmp(") == 3 and h.count(">已加入<") == 1 and "丙<b>" not in h
    assert "行情時間不同" in h and "0%" in h


def test_company_tab_peers_first_and_people_folded():
    s = dashboard_part("35b-research-v5-data.js")
    assert "return rsPeerC()+coC+insC;" in s and "看名單（${pp.length} 位）" in s


def test_owner_is_told_when_revenue_history_failed():
    off = {"fallback": "official"}
    assert "歷史這次取不到" in run("rsRevC()", _set(fm={"revenue": off}, **REV))
    assert "歷史這次取不到" not in run("rsRevC()", _set(fm={"public_only": True, "revenue": off}, **REV))


def test_overview_marks_reused_holder_data():
    dp = {"big_pct": 84.1, "date": "20261225"}
    assert "（12/25）" in run("rsFlowMini()", _set(dispersion=dp))
    assert "（12/25，沿用前次）" in run("rsFlowMini()", _set(dispersion=dict(dp, stale=True)))
