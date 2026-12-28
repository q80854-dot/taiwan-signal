"""2026-12-24 K1：K 線「指標」選單、參數設定、新指標（站主：「像 TradingView 一樣可以選擇很多技術分析」）。
只改顯示：不動策略、不動 v5Score；指標全在瀏覽器用同一份 K 棒計算。
公式用 Node 跑前端原始碼（35c 的 KLI），對照手算小陣列；既有指標預設參數下與 v5Calc 逐根一致。"""
import json
import math
import os
import shutil
import socket
import subprocess
import threading

import pytest

from tests._appsrc import dashboard_part

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
needs_node = pytest.mark.skipif(not shutil.which("node"), reason="需要 node")
S = dashboard_part("35-research-v5.js")          # 連同 35a、35b、35c 一起讀
C35C = dashboard_part("35c-kline-indicators.js")
CHART = dashboard_part("35a-research-v5-chart.js")
C35G = dashboard_part("35g-kline-indicators2.js")


def _node(code):
    r = subprocess.run(["node", "-e", code], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def _line(src, start):
    i = src.index(start)
    return src[i:src.index("\n", i) + 1]


def _between(src, a, b):
    i = src.index(a)
    return src[i:src.index(b, i)]


def _fn(src, start, end_marker="\n}\n"):
    i = src.index(start)
    return src[i:src.index(end_marker, i) + len(end_marker)]


LIB = _line(S, "const v5Sma=") + _line(S, "const v5Ema=") + _between(S, "const KLI={", "/* 目前生效的參數")
PREFS = (_line(S, "const KL_MA_ALL=") + _line(S, "const KL_SUBS=") + _line(S, "const KL_SUB_MAX=")
         + "var localStorage={getItem(){return null},setItem(){}};var MyPrefs={};"
         + _between(S, "const KlPrefs={", "function v5KlInit("))


def _kli(expr):
    return _node(LIB + f"process.stdout.write(JSON.stringify({expr}));")


def _close(a, b, tol=1e-9):
    assert len(a) == len(b), (a, b)
    for x, y in zip(a, b):
        if y is None:
            assert x is None, (a, b)
        else:
            assert x is not None and abs(x - y) <= tol * max(1, abs(y)), (a, b)


# ── 新指標：手算小陣列 ─────────────────────────────────────

@needs_node
def test_donchian_hand_calc():
    r = _kli("KLI.dc([1,3,2,5,4],[0,1,1,2,3],3)")
    _close(r["u"], [None, None, 3, 5, 5])
    _close(r["d"], [None, None, 0, 1, 1])
    _close(r["m"], [None, None, 1.5, 3, 3])
    r = _kli("KLI.dc([1,null,2,5],[0,1,1,2],2)")              # 視窗內缺值 → null，不補
    _close(r["u"], [None, None, None, 5])


@needs_node
def test_envelope_hand_calc():
    r = _kli("KLI.env([10,20,30,40],2,5)")
    _close(r["m"], [None, 15, 25, 35])
    _close(r["u"], [None, 15.75, 26.25, 36.75])
    _close(r["d"], [None, 14.25, 23.75, 33.25])


@needs_node
def test_roc_hand_calc_and_zero_base():
    _close(_kli("KLI.roc([10,11,12,9],2)"), [None, None, 20, -18.181818181818183])
    _close(_kli("KLI.roc([0,5,6],1)"), [None, None, 20])      # 基準為 0 → null


@needs_node
def test_mfi_hand_calc_missing_volume_and_flat():
    # 高＝低＝收 → TP＝收。i=2：正流 11×200、負流 10×300；i=3：負流 3000、正流 12×400
    r = _kli("[KLI.mfi([10,11,10,12],[10,11,10,12],[10,11,10,12],[100,200,300,400],2),"
             "KLI.mfi([10,11,10,12],[10,11,10,12],[10,11,10,12],[100,null,300,400],2),"
             "KLI.mfi([10,10,10],[10,10,10],[10,10,10],[1,1,1],2)]")
    _close(r[0], [None, None, 2200 / 5200 * 100, 4800 / 7800 * 100])
    _close(r[1], [None, None, None, 4800 / 7800 * 100])      # 視窗內缺量 → null，不當 0
    _close(r[2], [None, None, None])                         # 正負流都 0（分母 0）→ null


@needs_node
def test_aroon_hand_calc_and_tie_takes_latest():
    r = _kli("[KLI.aroon([1,3,2,2],[1,0,1,1],2),KLI.aroon([2,2,2],[2,2,2],2)]")
    _close(r[0]["u"], [None, None, 50, 0])
    _close(r[0]["d"], [None, None, 50, 0])
    _close(r[1]["u"], [None, None, 100])                     # 同價取最近一根


@needs_node
def test_percent_b_and_bandwidth_hand_calc():
    s = math.sqrt(2 / 3)                                     # [1,2,3] 的母體標準差
    r = _kli("[KLI.pb([1,2,3],3,1),KLI.bbw([1,2,3],3,1),KLI.pb([5,5,5],3,2),KLI.bbw([5,5,5],3,2),KLI.bbw([-1,0,1],3,2)]")
    _close(r[0], [None, None, (1 + s) / (2 * s)])
    _close(r[1], [None, None, 2 * s / 2 * 100])
    _close(r[2], [None, None, None])                         # 上下緣相同（分母 0）→ null
    _close(r[3], [None, None, 0])                            # 帶寬 0 是真實值（中線 5，不是分母 0）
    _close(r[4], [None, None, None])                         # 中線 0（分母 0）→ null


@needs_node
def test_stochrsi_hand_calc_and_flat_rsi():
    # RSI(2) of [10,11,10,12,11] = [—,—,50,83.33,50]；隨機(2)＝[—,—,—,100,0]；K＝SMA2 → 只有最後一根 50；D＝SMA1＝K
    r = _kli("[KLI.rsi([10,11,10,12,11],2),KLI.srsi([10,11,10,12,11],2,2,2,1),KLI.srsi([10,11,12,13],2,2,1,1)]")
    _close(r[0], [None, None, 50, 100 - 100 / 6, 50])
    _close(r[1]["K"], [None, None, None, None, 50])
    _close(r[1]["D"], [None, None, None, None, 50])
    _close(r[2]["K"], [None, None, None, None])               # RSI 一直 100：最高＝最低（分母 0）→ null


@needs_node
def test_ichimoku_shift_forward_and_chikou_back():
    r = _kli("KLI.ichi([1,2,3,4],[1,2,3,4],[1,2,3,4],1,2,2,2)")
    _close(r["t"], [1, 2, 3, 4])
    _close(r["k"], [None, 1.5, 2.5, 3.5])
    _close(r["a"], [None, None, None, 1.75, 2.75, 3.75])     # 先行帶往未來推 2 根（陣列多 2 格）
    _close(r["b"], [None, None, None, 1.5, 2.5, 3.5])
    _close(r["c"], [3, 4, None, None])                       # 遲行帶往過去推 2 根，最後 2 根沒有值


@needs_node
def test_keltner_and_trix_match_independent_python():
    c = [10, 10.5, 10.2, 10.8, 11.1, 10.9, 11.4, 11.8, 11.5, 12.0, 12.4, 12.1]
    h = [x + 0.3 for x in c]
    l = [x - 0.4 for x in c]
    r = _kli(f"[KLI.kc({c},{h},{l},3,2,2),KLI.trix({c},2,2)]")

    def ema_raw(a, n):
        k, e, o = 2 / (n + 1), None, []
        for v in a:
            e = v if e is None else v * k + e * (1 - k)
            o.append(e)
        return o
    e3 = ema_raw(c, 3)
    tr = [None] + [max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1])) for i in range(1, len(c))]
    atr = [None] * len(c)
    atr[2] = (tr[1] + tr[2]) / 2
    for i in range(3, len(c)):
        atr[i] = (atr[i - 1] * 1 + tr[i]) / 2
    exp_m = [None, None] + e3[2:]
    exp_u = [None if exp_m[i] is None or atr[i] is None else exp_m[i] + 2 * atr[i] for i in range(len(c))]
    _close(r[0]["m"], exp_m)
    _close(r[0]["u"], exp_u)
    t3 = ema_raw(ema_raw(ema_raw(c, 2), 2), 2)
    trix = [None] * 4 + [(t3[i] - t3[i - 1]) / t3[i - 1] * 100 for i in range(4, len(c))]   # 3(n−1)+1＝4 根前 → null
    _close(r[1]["t"], trix)
    sig = [None] * 5 + ema_raw(trix[4:], 2)[1:]
    _close(r[1]["s"], sig)


# ── 既有指標：預設參數下與 v5Calc 逐根一致（只有計算期不足的前幾根改成 null）──

def _bars(n=200):
    out, p = [], 100.0
    for i in range(n):
        o = p
        c = o * (1 + 0.03 * math.sin(i * 0.37) + 0.01 * math.cos(i * 1.3))
        h = max(o, c) * (1 + 0.006 + 0.004 * abs(math.sin(i)))
        l = min(o, c) * (1 - 0.006 - 0.004 * abs(math.cos(i)))
        out.append({"d": f"2026-01-{i:03d}", "o": o, "h": h, "l": l, "c": c, "v": 1000 + (i * 37) % 500})
        p = c
    return out


@needs_node
def test_defaults_equal_v5calc():
    b = _bars()
    js = LIB + _fn(S, "function v5Calc(b){") + _line(S, "const KL_MA_ALL=")
    js += f"""const b={json.dumps(b)},I=v5Calc(b),C=b.map(x=>x.c),H=b.map(x=>x.h),L=b.map(x=>x.l),V=b.map(x=>x.v);
    const M=KLI.macd(C,12,26,9),K=KLI.kd(C,H,L,9,3,3),D=KLI.dmi(C,H,L,14),B=KLI.boll(C,20,2);
    process.stdout.write(JSON.stringify({{I,X:{{ma5:KLI.sma(C,5),ma60:KLI.sma(C,60),e12:KLI.ema(C,12),e26:KLI.ema(C,26),bu:B.u,bd:B.d,m20:B.m,
      dif:M.dif,dea:M.dea,osc:M.osc,K:K.K,D:K.D,r6:KLI.rsi(C,6),r14:KLI.rsi(C,14),pdi:D.p,ndi:D.n,adx:D.a,wr:KLI.wr(C,H,L,14),
      obv:KLI.obv(C,V),atr:KLI.wild(KLI.tr(C,H,L),14),cci:KLI.cci(C,H,L,14),psy:KLI.psy(C,12),sar:KLI.sar(C,H,L,.02,.2),bias:KLI.bias(C,20)}}}}));"""
    r = _node(js)
    I, X = r["I"], r["X"]
    pairs = {"ma5": I["m5"], "ma60": I["m60"], "e12": I["e12"], "e26": I["e26"], "bu": I["bu"], "bd": I["bd"], "m20": I["m20"],
             "dif": I["dif"], "dea": I["dea"], "osc": I["osc"], "K": I["K"], "D": I["D"], "r6": I["r6"], "r14": I["r14"],
             "pdi": I["pdi"], "ndi": I["ndi"], "adx": I["adx"], "wr": I["wr"], "obv": I["obv"], "atr": I["atr"],
             "cci": I["cci"], "psy": I["psy"], "sar": I["sar"], "bias": I["bias"]}
    # 計算期不足：EMA12 前 11 根、EMA26 前 25 根、DIF 前 25 根、DEA／OSC 前 33 根、KD 前 8 根 → null（v5Calc 原本從第一根就畫）
    warm = {"e12": 11, "e26": 25, "dif": 25, "dea": 33, "osc": 33, "K": 8, "D": 8}
    for k, ref in pairs.items():
        got = X[k]
        w = warm.get(k, 0)
        assert all(v is None for v in got[:w]), k
        _close(got[w:], ref[w:], 1e-9)


# ── 參數驗證、設定字串 ─────────────────────────────────────

@needs_node
def test_param_validation_rejects_out_of_range():
    r = _node(PREFS + """process.stdout.write(JSON.stringify([KlPrefs.chk('boll',[20,2.5]),KlPrefs.chk('boll',[20,9]),KlPrefs.chk('boll',[20.5,2]),
      KlPrefs.chk('boll',[1,2]),KlPrefs.chk('macd',[26,12,9]),KlPrefs.chk('macd',[12,26,9]),KlPrefs.chk('sar',[0.02,0.2]),KlPrefs.chk('sar',[0.025,0.2]),
      KlPrefs.chk('sar',[0.1,0.1]),KlPrefs.chk('kd',[9,3]),KlPrefs.chk('kd',[9,3,NaN]),KlPrefs.chk('nope',[1]),KlPrefs.chk('ichi',[9,26,52,26]),
      KlPrefs.chk('ema',[2,400]),KlPrefs.chk('ema',[2,401])]));""")
    ok = [x == "" for x in r]
    assert ok == [True, False, False, False, False, True, True, False, True, False, False, False, True, True, False]
    assert "0.5～5" in r[1] and "整數" in r[2] and "慢線" in r[4]


@needs_node
def test_prefs_backward_compatible_and_roundtrip():
    r = _node(PREFS + """const P=s=>KlPrefs.parse(s),T=s=>KlPrefs.str(KlPrefs.parse(s));
      process.stdout.write(JSON.stringify([
        P('5,20,60|macd|ma|0'), P('60,5,20,5,999|kd|boll|1'), T('5,20|vol+macd|boll+ma|1'),
        T('5,7,20,60,120,400|vol+macd+srsi+mfi|ma+ichi+kc|1|kd5,3,3+boll20,2.5+ichi7,22,44,22'),
        P('5|vol|ma|0|boll20,9+kd5,3+zz1,2+macd26,12,9+rsi6,1.5+cci+env20,5,1'),P('5|vol|ma|0|kd5,3,3+kd6,3,3'), T('5|vol|ma|0|boll20,2+kd9,3,3'),
        P('1,401,7.5,8|vol|ma|0'), P('2,3,4,5,6,7,8,9|vol|ma|0'), P(null), P('garbage')]));""")
    old, old2, back, rt, bad, dup, dflt, mas, mas8, none_, junk = r
    assert old["mas"] == [5, 20, 60] and old["subs"] == ["macd"] and old["ovs"] == ["ma"] and old["log"] is False and old["prm"] == {}
    assert old2["mas"] == [5, 20, 60] and old2["subs"] == ["kd"] and old2["log"] is True
    assert back == "5,20|vol+macd|boll+ma|1"                                     # 沒改參數 → 和舊格式一模一樣
    assert rt == "5,7,20,60,120,400|vol+macd+srsi+mfi|ma+ichi+kc|1|boll20,2.5+ichi7,22,44,22+kd5,3,3"   # 參數依固定順序
    assert bad["prm"] == {}                                                      # 超出範圍、數量不對、不認得、小數不合格的整項丟掉
    assert dup["prm"] == {"kd": [5, 3, 3]}                                       # 同一個指標出現兩次只認第一個
    assert dflt == "5|vol|ma|0"                                                  # 跟預設一樣的參數不存
    assert mas["mas"] == [8]                                                     # 均線 2～400 的整數
    assert mas8["mas"] == [2, 3, 4, 5, 6, 7]                                     # 最多 6 條
    assert none_["subs"] == ["vol"] and junk["mas"] == [5, 20, 60]
    assert rt.split("|")[:4] == ["5,7,20,60,120,400", "vol+macd+srsi+mfi", "ma+ichi+kc", "1"]   # 舊版只讀前 4 段，照樣讀得懂


@needs_node
def test_worst_case_string_within_backend_limit():
    import members
    r = _node(PREFS + """const prm={};Object.entries(KL_PRM).forEach(([k,S])=>{prm[k]=S.p.map(([l,lo,hi,st])=>st>=1?hi-1:Number((hi-st).toFixed(4)));});
      Object.keys(prm).forEach(k=>{const e=KlPrefs.chk(k,prm[k]);if(e)prm[k]=KL_PRM[k].p.map(([l,lo,hi,st],i)=>i===0?lo+1:hi);});
      const p={mas:[395,396,397,398,399,400],subs:['srsi','aroon','trix','bbw'],ovs:KL_OVS.map(x=>x[0]),log:true,prm};
      const s=KlPrefs.str(p);process.stdout.write(JSON.stringify([s,Object.keys(KlPrefs.parse(s).prm).length,Object.keys(KL_PRM).length,KL_STR_MAX]));""")
    s, n_parsed, n_all, fe_max = r
    assert n_parsed == n_all                                  # 每個指標都改參數，全部存得下、讀得回來
    assert len(s) <= fe_max == members._KLINE_MAX             # 前後端上限一致
    assert members._sanitize_prefs({"kline": s})["kline"] == s   # 後端白名單不會改掉任何字元


def test_backend_keeps_plus_and_dot_but_still_filters():
    import members
    out = members._sanitize_prefs({"kline": "5,20,60|vol+macd|ma+boll|0|boll20,2.5"})
    assert out["kline"] == "5,20,60|vol+macd|ma+boll|0|boll20,2.5"           # 之前「+」被濾掉，多選副圖同步後整串失效
    out = members._sanitize_prefs({"kline": "<script>alert(1)</script>|A;B"})
    assert out["kline"] == "scriptalert1script|"                             # <、>、(、)、;、大寫照樣濾掉
    assert len(members._sanitize_prefs({"kline": "9" * 5000})["kline"]) == members._KLINE_MAX


# ── 選單：搜尋、清單完整、鍵盤 ─────────────────────────────

@needs_node
def test_search_by_chinese_english_and_abbrev():
    js = (PREFS + "var _v5={ovs:['ma'],subs:['vol']};" + _between(C35C, "const KL_CAT=", "/* ── 「指標」選單")
          + "const q=(t,c)=>klSearch(t,c||'all').map(o=>o.k);"
          + "process.stdout.write(JSON.stringify([q('布林'),q('boll'),q('BB'),q('一目'),q('ichimoku'),q('KD'),q('  rsi '),q(''),q('','on'),q('','vola'),q('沒有這個')]));")
    r = _node(js)
    assert set(r[0]) == set(r[1]) == set(r[2]) == {"boll", "pb", "bbw"}
    assert r[3] == r[4] == ["ichi"]
    assert "kd" in r[5] and "rsi" in r[6] and "srsi" in r[6]
    assert len(r[7]) == 26 and r[8] == ["ma", "vol"] and set(r[9]) == {"boll", "dc", "kc", "atr", "pb", "bbw"}
    assert r[10] == []


def test_menu_lists_every_indicator_and_every_param_spec():
    import re
    subs = re.findall(r"\['(\w+)','[^']+'\]", _line(S, "const KL_SUBS="))
    ovs = re.findall(r"\['(\w+)','[^']+'\]", _line(S, "const KL_SUB_MAX=").split("KL_OVS=")[1])
    defs = re.findall(r"\{k:'(\w+)',w:'(ov|sub)'", C35C + C35G)
    assert {k for k, w in defs if w == "sub"} == set(subs) and {k for k, w in defs if w == "ov"} == set(ovs)
    prm = re.findall(r"^  (\w+):\{d:\[", _between(S, "const KL_PRM={", "\n};"), re.M)
    assert set(prm) <= set(subs) | set(ovs)
    for k in ("ichi", "dc", "kc", "env", "srsi", "mfi", "roc", "trix", "aroon", "pb", "bbw"):
        assert k in prm, k
    for k in subs:
        if k != "vol":
            assert f"sub==='{k}'" in CHART + C35G, k                 # 每個副圖都有畫法


def test_menu_keyboard_and_dialog_semantics():
    menu = _between(C35C, "function v5KliOpen(", "function klSubMaxNow(")
    assert "setAttribute('aria-modal','true')" in menu and "role','dialog'" in menu
    assert "e.key==='Escape'" in menu and "e.key!=='Tab'" in menu      # Esc 關閉、Tab 在對話框內循環
    assert "r.focus()" in menu                                         # 關閉後焦點回到原本的按鈕
    lst = _between(C35C, "function v5KliList(", "function v5KliForm(")
    assert 'aria-pressed="${on}"' in lst and "aria-disabled" in lst and "副圖已滿" in lst
    css = dashboard_part("15e-style-kline-ind.html")
    assert "@media (max-width:640px)" in css and ".kli-dlg{top:auto;bottom:0;left:0;right:0;transform:none;width:100%" in css


def test_sub_pane_limit_phone_3_desktop_4():
    assert "KL_SUB_MAX=3,KL_SUB_MAX_D=4" in S
    assert "const subMax=_nar?KL_SUB_MAX:KL_SUB_MAX_D" in CHART
    assert "只在桌機顯示" in CHART                                     # 手機上多存的副圖會註明，不是默默消失


def test_no_network_and_score_untouched():
    chart = _fn(CHART, "function v5Chart(){")
    for bad in ("fetch(", "x6Get(", "XMLHttpRequest"):
        assert bad not in chart and bad not in C35C
    score = dashboard_part("35b-research-v5-data.js")
    i = score.index("function v5Score(")
    body = score[i:score.index("\n}\n", i)]
    assert "KLI." not in body and "v5KlX(" not in body and "klP(" not in body     # 新指標不影響評分
    assert "I=b.length>30?v5Calc(b):null" in score
    assert "--chart-up" in CHART and "var(--chart-down)" in C35C                 # 雲帶顏色跟著漲跌配色變數


# ── 瀏覽器：打開選單、搜尋、加入、參數驗證、Esc ─────────────────

def _have_playwright():
    if not shutil.which("node"):
        return False
    try:
        return subprocess.run(["node", "-e", "require('playwright')"], capture_output=True, timeout=30, cwd=ROOT).returncode == 0
    except Exception:
        return False


BJS = r"""
const { chromium } = require('playwright');
(async () => {
  const [base] = process.argv.slice(2);
  const b = await chromium.launch();
  const out = {};
  for (const [tag, vp] of [['desk', {width: 1280, height: 900}], ['mob', {width: 390, height: 844}]]) {
    const p = await b.newPage({ viewport: vp });
    const errs = []; p.on('pageerror', e => errs.push(String(e)));
    await p.addInitScript(() => { try { localStorage.removeItem('dashKline'); } catch (e) {} });
    await p.route('**/api/me', r => r.fulfill({ contentType: 'application/json', body: JSON.stringify({ login_enabled: false, user: null }) }));
    await p.goto(base + '/', { waitUntil: 'domcontentloaded' });
    await p.waitForFunction(() => typeof lzLoad === 'function'); await p.evaluate(() => lzLoad('stk'));   // 12/28 分頁程式第一次用到才載入
    await p.waitForFunction(() => typeof v5Render === 'function');
    await p.evaluate(() => {
      const dates = [], c = [], o = [], h = [], l = [], v = []; let px = 100; const t = new Date('2026-01-05T00:00:00Z');
      for (let i = 0; i < 220; i++) { while (t.getUTCDay() % 6 === 0) t.setUTCDate(t.getUTCDate() + 1);
        dates.push(t.toISOString().slice(0, 10)); t.setUTCDate(t.getUTCDate() + 1);
        const op = px, cl = op * (1 + 0.02 * Math.sin(i * 0.4)); o.push(op); c.push(cl); h.push(Math.max(op, cl) * 1.01); l.push(Math.min(op, cl) * 0.99); v.push(1000 + i); px = cl; }
      const el = document.createElement('div'); el.style.width = '100%'; document.body.prepend(el);
      document.querySelectorAll('.page').forEach(x => x.classList.remove('active'));
      v5Render(el, { code: '2330', ticker: '2330.TW', info: { code: '2330', name: '台積電', close: c[219], quote_date: dates[219] },
        ohlcv: { dates, closes: c, opens: o, highs: h, lows: l, volumes: v }, trading_days: dates.slice(-20), inst: { days: [] } });
      v5Set('tab', 'tech');   // 12/28：K 線圖移到「K 線」分頁
    });
    await p.click('.v5-ctl .kli-open');
    const r = {};
    r.open = await p.evaluate(() => { const d = document.getElementById('kli-dlg'); const b = d.getBoundingClientRect(); return { rows: d.querySelectorAll('.kli-row').length, w: Math.round(b.width), focus: document.activeElement.id }; });
    await p.fill('#kli-q', 'BB');
    r.bb = await p.evaluate(() => [...document.querySelectorAll('#kli-list .kli-row')].map(x => x.dataset.k));
    await p.fill('#kli-q', '');
    await p.click('#kli-dlg [data-k="macd"] .kli-tg');                   // 「常用」分頁就有
    await p.click('#kli-dlg .kli-cat [data-cat="all"]');
    r.all = await p.evaluate(() => document.querySelectorAll('#kli-list .kli-row').length);
    await p.click('#kli-dlg [data-k="ichi"] .kli-tg');
    await p.focus('#kli-dlg [data-k="srsi"] .kli-tg'); await p.keyboard.press('Enter');
    await p.click('#kli-dlg [data-k="mfi"] .kli-tg', { force: true });   // 手機上副圖已滿（aria-disabled），硬按也加不進去
    r.full = await p.evaluate(() => (document.getElementById('kli-ft') || {}).textContent || '');
    r.added = await p.evaluate(() => ({ ovs: _v5.ovs, subs: _v5.subs, ls: localStorage.getItem('dashKline'), panes: (_v5._r || {}).panes.length, ns: _v5._r.NS - _v5._r.N }));
    await p.click('#kli-dlg [data-k="boll"] .kli-gear');
    await p.fill('#kli-dlg [data-k="boll"] .kli-pf input >> nth=1', '9');
    await p.click('#kli-dlg [data-k="boll"] .kli-ok');
    r.bad = await p.evaluate(() => [(document.querySelector('#kli-dlg [data-k="boll"] .kli-err') || {}).textContent || '', JSON.stringify(_v5.prm)]);
    await p.fill('#kli-dlg [data-k="boll"] .kli-pf input >> nth=1', '2.5');
    await p.click('#kli-dlg [data-k="boll"] .kli-ok');
    r.good = await p.evaluate(() => localStorage.getItem('dashKline'));
    await p.keyboard.press('Escape');
    r.closed = await p.evaluate(() => !document.getElementById('kli-dlg') && !document.body.classList.contains('kli-on'));
    r.legend = await p.evaluate(() => { _v5._lgAll = 1; v5Chart(); return (document.getElementById('v5-ovl') || {}).textContent || ''; });   // 手機先收合，展開再看
    r.errs = errs; out[tag] = r; await p.close();
  }
  console.log(JSON.stringify(out));
  await b.close();
})().catch(e => { console.error(e); process.exit(1); });
"""


@pytest.fixture(scope="module")
def server():
    from werkzeug.serving import make_server
    os.environ.setdefault("DISABLE_SCHEDULER", "1")
    import app as A
    s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
    srv = make_server("127.0.0.1", port, A.app, threaded=True)
    t = threading.Thread(target=srv.serve_forever, daemon=True); t.start()
    yield f"http://127.0.0.1:{port}"
    srv.shutdown()


@pytest.mark.skipif(not _have_playwright(), reason="需要 node＋playwright")
def test_indicator_menu_in_browser(server):
    r = subprocess.run(["node", "-", server], input=BJS, capture_output=True, text=True, timeout=300, cwd=ROOT)
    assert r.returncode == 0, r.stderr[-2000:]
    out = json.loads(r.stdout.strip().splitlines()[-1])
    for tag, x in out.items():
        assert x["errs"] == [], (tag, x["errs"])
        assert x["open"]["rows"] == 7 and x["all"] == 33 and x["open"]["focus"] == "kli-q", tag
        assert set(x["bb"]) == {"boll", "pb", "bbw"}, tag
        assert "ichi" in x["added"]["ovs"] and x["added"]["ns"] == 26, tag          # 雲帶往未來推 26 根
        assert "倍數" in x["bad"][0] and x["bad"][1] == "{}", tag                    # 不合法不套用
        assert x["good"].endswith("|boll20,2.5"), tag
        assert x["closed"], tag
        assert "轉換" in x["legend"] and "先行A" in x["legend"], tag
    assert out["desk"]["added"]["subs"] == ["vol", "macd", "srsi", "mfi"] and out["desk"]["added"]["panes"] == 4
    assert out["mob"]["added"]["subs"] == ["vol", "macd", "srsi"] and out["mob"]["added"]["panes"] == 3   # 手機 3 個，第 4 個加不進去
    assert "副圖已滿" in out["mob"]["full"] and "桌機可到 4 個" in out["mob"]["full"]                    # 說明原因
    assert out["mob"]["open"]["w"] == 390 and out["desk"]["open"]["w"] < 700                            # 手機全寬
