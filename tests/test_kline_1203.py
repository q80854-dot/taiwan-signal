"""2026-12-03 個股 K 線強化與 K 線個人設定（UX-1203-KLINE）。
只改顯示：區間／縮放／平移、DMI、威廉、CCI、PSY、ATR、OBV、SAR、更多均線、對數座標、除權息標記；
設定白名單補 marketPalette 與 kline。指標數值用 Node 跑前端原始碼，再與這裡獨立寫的 Python 公式比對。"""
import json
import math
import os
import re
import shutil
import subprocess

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _dash():
    return open(os.path.join(ROOT, "templates", "dashboard.html"), encoding="utf-8").read()


def _fn(src, start, end_marker="\n}\n"):
    i = src.index(start)
    return src[i:src.index(end_marker, i) + len(end_marker)]


# ── 設定白名單 ──────────────────────────────────────────────

def test_prefs_whitelist_keeps_palette_and_kline():
    import members
    out = members._sanitize_prefs({"marketPalette": "intl", "kline": "5,20,120|dmi|sar|1", "evil": "x"})
    assert out == {"marketPalette": "intl", "kline": "5,20,120|dmi|sar|1"}


def test_prefs_whitelist_rejects_bad_values():
    import members
    out = members._sanitize_prefs({"marketPalette": "<script>", "kline": "<img onerror=1>|MACD"})
    assert "marketPalette" not in out                      # 只收 tw／intl／acc
    assert out["kline"] == "imgonerror1|"                   # 只留數字、小寫字母、逗號、直線（<、>、=、空白、大寫都去掉）
    # 2026-12-24 K1：多了參數段，上限 40 → members._KLINE_MAX（400）；仍有上限
    assert len(members._sanitize_prefs({"kline": "5," * 1000})["kline"]) <= members._KLINE_MAX == 1900


# ── 原始碼層級 ──────────────────────────────────────────────

def test_every_sub_indicator_has_a_drawing_branch():
    s = _dash()
    subs = re.findall(r"\['(\w+)','[^']+'\]", s[s.index("const KL_SUBS="):s.index("\n", s.index("const KL_SUBS="))])
    assert set(subs) == {"macd", "kd", "rsi", "dmi", "wr", "bias", "cci", "psy", "atr", "obv", "vol",
                         "srsi", "mfi", "roc", "trix", "aroon", "pb", "bbw",          # 2026-12-24 K1 新增 7 個
                         "inst", "hv", "cmf", "vr",                                   # 12/27 新增 4 個（畫法在 35g）
                         "rev"}                                                      # 12/28 月營收年增率
    chart = _fn(s, "function v5Chart(){")
    for k in subs:
        if k != "vol":                                      # 成交量是最後的 else
            assert f"sub==='{k}'" in chart + _fn(s, "function klPane2(sub,c){"), k


def test_chart_adds_no_network_requests():
    s = _dash()
    chart = _fn(s, "function v5Chart(){")
    for bad in ("fetch(", "x6Get(", "XMLHttpRequest"):
        assert bad not in chart                             # 指標全用已下載的 K 棒在瀏覽器計算


def test_indicator_calc_cached_per_stock_and_period():
    chart = _fn(_dash(), "function v5Chart(){")
    assert "_v5._calc.k!==ck" in chart and "(_v5.d||{}).code" in chart


def test_wheel_zoom_only_with_modifier_key():
    bind = _fn(_dash(), "function v5KlBind(sv,box){")
    i = bind.index("addEventListener('wheel'")
    seg = bind[i:i + 330]
    assert "m=e.ctrlKey||e.metaKey" in seg and "if(!R||(!m&&!hz&&!_v5._fs))return;" in seg     # 一般滾輪照常捲動頁面（全螢幕除外）
    assert "box._klw" in bind                               # 只掛一次，不會越掛越多


def test_drag_listeners_removed_on_mouseup():
    bind = _fn(_dash(), "function v5KlBind(sv,box){")
    assert "document.removeEventListener('mousemove',onMv)" in bind
    assert "requestAnimationFrame" in bind


def test_interaction_layer_bound_once_and_reads_current_state():
    s = _dash()
    chart = _fn(s, "function v5Chart(){")
    assert "if(sv&&+sv.dataset.w===W&&+sv.dataset.h===Ht){" in chart            # 同寬度只換圖形內容，不重建操作層
    assert chart.count("v5KlBind(") == 1
    bind = _fn(s, "function v5KlBind(sv,box){")
    assert "const R=_v5._r" in bind                         # 每次事件都讀目前畫面，不用舊閉包
    assert "{passive:false}" in bind and "T.m='scroll'" in bind   # 上下滑交給頁面捲動
    assert "touch-action:pan-y" in s


def test_crosshair_updates_legends_without_redraw():
    s = _dash()
    xat = _fn(s, "function v5XAt(sv,cxp,cyp){", "}}\n")
    assert "v5Chart(" not in xat                            # 移動游標不重畫整張圖
    assert "R.legAt(i)" in xat and "R.slegAt(i)" in xat and "R.ib(i,1)" in xat
    chart = _fn(s, "function v5Chart(){")
    assert "a[i]==null?'—'" in chart                        # 那一根沒有數值就顯示「—」，不補值


def test_new_stock_keeps_dates_and_uses_prefs():     # 12/26 站主：換股換週期保留所選日期（原本是縮放歸位）
    s = _dash()
    render = s[s.index("function v5Render(el,d){"):s.index("function v5Render(el,d){") + 400]
    assert "v5KlInit();" in render
    init = _fn(s, "function v5KlInit(){", "}\n")
    assert "v5Keep();" in init and "if(g==='per'){_v5.ys=null;v5Keep();}" in s     # 12/27：換週期時價格軸恢復自動


def test_kline_prefs_synced_and_reset():
    s = _dash()
    apply_ = s[s.index("  apply(){const p=this._server||{};"):s.index("  set(patch){")]
    assert "KlPrefs.set(KlPrefs.parse(p.kline),true)" in apply_
    kp = s[s.index("const KlPrefs={"):s.index("function v5KlInit(")]
    assert "if(!fromServer)" in kp and "MyPrefs.set({kline:s})" in kp
    assert "KlPrefs.set(Object.assign({},KlPrefs.DEF" in s   # 「恢復全部預設」也還原 K 線


def test_dividend_markers_from_real_records_only():
    chart = _fn(_dash(), "function v5Chart(){")
    seg = chart[chart.index("let dvSvg=''"):chart.index("// 副圖")]
    assert "(_v5.fm||{}).dividend" in seg and "i==null?null" in seg   # K 線上找不到那天就不畫
    assert "catch(e){dvSvg='';}" in seg                     # 標記失敗不影響主圖


def test_settings_page_has_kline_rows():
    s = _dash()
    st = _fn(s, "function setPgDraw(el){")
    for t in ("sec('K 線'", "row('均線'", "預設副圖", "預設疊圖", "價格座標"):
        assert t in st
    assert "至少保留一條均線" in s


# ── 指標數值：Node 跑前端原始碼，與 Python 獨立公式比對 ──────────

def _bars(n=160):
    out, p = [], 100.0
    for i in range(n):
        o = p
        c = o * (1 + 0.03 * math.sin(i * 0.37) + 0.01 * math.cos(i * 1.3))
        h = max(o, c) * (1 + 0.006 + 0.004 * abs(math.sin(i)))
        l = min(o, c) * (1 - 0.006 - 0.004 * abs(math.cos(i)))
        out.append({"d": f"2026-01-{i:03d}", "o": o, "h": h, "l": l, "c": c, "v": 1000 + (i * 37) % 500})
        p = c
    return out


def _run_calc(bars):
    node = shutil.which("node")
    if not node:
        pytest.skip("node 不在")
    s = _dash()
    js = s[s.index("const v5Sma="):s.index("\n", s.index("const v5Ema=")) + 1]
    js += _fn(s, "function v5Calc(b){")
    js += s[s.index("const KL_MA_ALL="):s.index("\n", s.index("const KL_MA_ALL=")) + 1]
    js += f"const I=v5Calc({json.dumps(bars)});process.stdout.write(JSON.stringify(I));"
    r = subprocess.run([node, "-e", js], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def _wilder(a, n):
    o, s, cnt, prev = [None] * len(a), 0.0, 0, None
    for i, v in enumerate(a):
        if v is None:
            continue
        if prev is None:
            s += v
            cnt += 1
            if cnt == n:
                prev = s / n
                o[i] = prev
        else:
            prev = (prev * (n - 1) + v) / n
            o[i] = prev
    return o


def test_indicator_values_match_reference():
    b = _bars()
    I = _run_calc(b)
    C = [x["c"] for x in b]
    H = [x["h"] for x in b]
    L = [x["l"] for x in b]
    V = [x["v"] for x in b]
    n = len(b)
    close = lambda a, e: a is not None and e is not None and abs(a - e) <= 1e-6 * max(1, abs(e))

    # 威廉 %R(14)
    for i in range(13, n):
        hh, ll = max(H[i - 13:i + 1]), min(L[i - 13:i + 1])
        assert close(I["wr"][i], (hh - C[i]) / (hh - ll) * -100), i
    assert I["wr"][12] is None
    # PSY(12)
    for i in range(12, n):
        up = sum(1 for j in range(i - 11, i + 1) if C[j] > C[j - 1])
        assert close(I["psy"][i], up / 12 * 100)
    # OBV
    ob = 0
    for i in range(n):
        if i and C[i] > C[i - 1]:
            ob += V[i]
        elif i and C[i] < C[i - 1]:
            ob -= V[i]
        assert close(I["obv"][i], ob)
    # ATR(14)（Wilder）
    tr = [None] + [max(H[i] - L[i], abs(H[i] - C[i - 1]), abs(L[i] - C[i - 1])) for i in range(1, n)]
    atr = _wilder(tr, 14)
    assert all((a is None and e is None) or close(a, e) for a, e in zip(I["atr"], atr))
    # CCI(14)
    tp = [(H[i] + L[i] + C[i]) / 3 for i in range(n)]
    for i in range(13, n):
        m = sum(tp[i - 13:i + 1]) / 14
        md = sum(abs(x - m) for x in tp[i - 13:i + 1]) / 14
        assert close(I["cci"][i], (tp[i] - m) / (0.015 * md))
    # DMI／ADX(14)
    pdm = [None] + [(H[i] - H[i - 1]) if (H[i] - H[i - 1]) > (L[i - 1] - L[i]) and (H[i] - H[i - 1]) > 0 else 0 for i in range(1, n)]
    ndm = [None] + [(L[i - 1] - L[i]) if (L[i - 1] - L[i]) > (H[i] - H[i - 1]) and (L[i - 1] - L[i]) > 0 else 0 for i in range(1, n)]
    sp, sn = _wilder(pdm, 14), _wilder(ndm, 14)
    pdi = [sp[i] / atr[i] * 100 if atr[i] and sp[i] is not None else None for i in range(n)]
    ndi = [sn[i] / atr[i] * 100 if atr[i] and sn[i] is not None else None for i in range(n)]
    dx = [None if p is None or q is None or p + q == 0 else abs(p - q) / (p + q) * 100 for p, q in zip(pdi, ndi)]
    adx = _wilder(dx, 14)
    for k, ref in (("pdi", pdi), ("ndi", ndi), ("adx", adx)):
        assert all((a is None and e is None) or close(a, e) for a, e in zip(I[k], ref)), k
    assert I["adx"][-1] is not None and 0 <= I["adx"][-1] <= 100
    # 均線 120 與 240（資料只有 160 根：240 全部留空，不拿不足的天數硬算）
    assert close(I["ma"]["120"][-1], sum(C[-120:]) / 120)
    assert all(v is None for v in I["ma"]["240"])


def test_sar_stays_on_correct_side_of_price():
    b = _bars()
    I = _run_calc(b)
    sar = I["sar"]
    assert sar[0] is None and all(v is not None for v in sar[1:])
    # SAR 在每根 K 棒都位於當日高低區間之外（多頭在下、空頭在上），反轉當天則跳到前一段極值
    flips = 0
    for i in range(2, len(b)):
        below = sar[i] <= b[i]["l"] + 1e-9
        above = sar[i] >= b[i]["h"] - 1e-9
        prev_below = sar[i - 1] <= b[i - 1]["l"] + 1e-9
        assert below or above, i
        if below != prev_below:
            flips += 1
    assert flips >= 2                                       # 測試資料有漲有跌，SAR 至少翻轉兩次


# ── 重疊／渲染（使用者：「價格兩個重疊」「K 棒、趨勢線被遮擋」是嚴重問題） ──────────

def test_chart_text_not_inflated_by_global_min_font_rule():
    # 全站有一條「行內字級 9～11px 一律放大成 12.5px」的規則；K 線圖的標籤若用行內字級，會被放大而超出底色框
    s = _dash()
    chart = _fn(s, "function v5Chart(){")
    assert not re.search(r"font-size:(9|9\.5|10|10\.5|11)px", chart)
    assert ".r-kx text.kt{font-size:10.5px" in s and ".r-kx text.kd{font-size:10px}" in s


def test_chart_canvas_matches_display_width():
    # 畫布寬＝容器實際內寬、高固定 450：縮放 1:1，文字不被拉寬或壓扁（手機原本被壓成 320 高）
    s = _dash()
    chart = _fn(s, "function v5Chart(){")
    assert "const W=Math.max(300,Math.round(_cw))" in chart and "paddingLeft" in chart
    assert ".r-kx{height:320px}" not in s
    assert "if(window.innerWidth===w0)return;" in s          # 只在寬度改變時才重畫，而且有防抖


def test_crosshair_hides_nearby_tags_and_dates():
    xat = _fn(_dash(), "function v5XAt(sv,cxp,cyp){", "}}\n")
    assert "#v5-g [data-ky]" in xat and "Math.abs(+el.dataset.ky-py)<17" in xat
    assert "#v5-g [data-kx]" in xat
    assert "setAttribute('textLength','52')" in xat           # 十字線價格太長就壓進框內


def test_dividend_markers_merge_when_too_close():
    chart = _fn(_dash(), "function v5Chart(){")
    seg = chart[chart.index("let dvSvg=''"):chart.index("// 副圖")]
    assert "q.x-c.x<(wOf(c)+wOf(q))/2+3" in seg               # 兩個標記間距不夠就合併，不互相蓋住
    assert "畫面太擠合併顯示" in seg


def test_tag_and_tick_spacing_rules_present():
    chart = _fn(_dash(), "function v5Chart(){")
    assert "data-ky=" in chart and "data-kx=" in chart
    assert "textLength=\"52\"" in chart                       # 標籤字估寬超過框就壓縮，不超框


def test_prefs_only_synced_for_logged_in_and_merged():
    s = _dash()
    kp = s[s.index("const KlPrefs={"):s.index("function v5KlInit(")]
    assert "MyPrefs._server&&MyPrefs._server.kline!==s" in kp    # 未登入或值沒變就不送伺服器
    save = _fn(s, "function v5KlSave(){", "}\n")
    assert "const p=KlPrefs.get()" in save                       # 只改副圖／疊圖／座標，保留均線設定
    init = _fn(s, "function v5KlInit(){", "}\n")
    assert "_v5._calc=null" in init                              # 換股票一定重算指標


def test_weekly_monthly_drop_partial_first_bucket():
    s = _dash()
    bars = _fn(s, "function v5Bars(per,dd){")
    assert "if(out.length>1)out.shift();" in bars                # 第一根週／月 K 資料不完整，不畫


def test_ma_list_deduped_and_sorted():
    node = shutil.which("node")
    if not node:
        pytest.skip("node 不在")
    s = _dash()
    js = s[s.index("const KL_MA_ALL="):s.index("\n", s.index("const KL_MA_ALL=")) + 1]
    js += s[s.index("const KL_SUBS="):s.index("\n", s.index("const KL_SUBS=")) + 1]
    kp = s[s.index("const KlPrefs={"):s.index("function v5KlInit(")]
    js += "var localStorage={getItem(){return null},setItem(){}};var MyPrefs={};" + kp
    js += s[s.index("const KL_SUB_MAX="):s.index("\n", s.index("const KL_SUB_MAX=")) + 1]
    js += ("process.stdout.write(JSON.stringify([KlPrefs.parse('60,5,20,5,999|kd|boll|1'),KlPrefs.parse('5|vol+macd+kd+rsi|ma+boll+evil|0'),"
           "KlPrefs.parse('5|none|none|0'),KlPrefs.parse(null),KlPrefs.str(KlPrefs.parse('5,20|vol+macd|boll+ma|1'))]));")
    r = subprocess.run([node, "-e", js], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    old, multi, empty, dflt, back = json.loads(r.stdout)
    assert old["mas"] == [5, 20, 60] and old["subs"] == ["kd"] and old["ovs"] == ["boll"] and old["log"] is True   # 舊格式照樣讀
    # 2026-12-24 K1：設定最多存 4 個副圖（桌機 4 個、手機畫前 3 個）；不認得的疊圖丟掉
    assert multi["subs"] == ["vol", "macd", "kd", "rsi"] and multi["ovs"] == ["ma", "boll"]
    assert empty["subs"] == [] and empty["ovs"] == []                                 # 使用者可以全部關掉
    assert dflt["subs"] == ["vol"] and dflt["ovs"] == ["ma"]                           # 12/27 站主：預設乾淨，只有均線＋成交量
    assert back == "5,20|vol+macd|boll+ma|1"


def test_multi_pane_layout_and_controls():
    # 使用者 12/03：「TradingView 一次可以套用 2 個以上…成交量加 MACD、布林通道搭配 MACD」
    s = _dash()
    chart = _fn(s, "function v5Chart(){")
    assert "panes=subs.map(" in chart and "pane(k,s0,s1)" in chart           # 每個副圖各自一塊
    assert 'viewBox="0 0 ${W} ${Ht}"' in chart and "height:${Ht}px" in chart   # 高度依副圖數量
    # 12/27：加入、移動在指標視窗；副圖標題右邊只留調整與移除（可用鍵盤）
    assert "v5SubDel(${j})" in chart and "v5KliOpen('${P.k}')" in chart and 'role="button" tabindex="0"' in chart
    assert "往上移" in s and "往下移" in s and "v5SubMove(${sj},${d})" in s
    xat = _fn(s, "function v5XAt(sv,cxp,cyp){", "}}\n")
    assert "R.panes.some(" in xat and "R.Ht" in xat                         # 十字線涵蓋每個副圖
    assert "function v5SubAdd(k)" in s and "KL_SUB_MAX" in s


def test_sar_flip_starts_beyond_prior_two_bars():
    b = _bars()
    I = _run_calc(b)
    sar = I["sar"]
    for i in range(2, len(b)):
        below, prev_below = sar[i] <= b[i]["l"] + 1e-9, sar[i - 1] <= b[i - 1]["l"] + 1e-9
        if below and not prev_below:            # 轉多：SAR 不得高於前兩根的低點
            assert sar[i] <= min(b[i]["l"], b[i - 1]["l"]) + 1e-9
        if (not below) and prev_below:          # 轉空：SAR 不得低於前兩根的高點
            assert sar[i] >= max(b[i]["h"], b[i - 1]["h"]) - 1e-9
