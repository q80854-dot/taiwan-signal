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
    assert len(members._sanitize_prefs({"kline": "5," * 100})["kline"]) <= 40


# ── 原始碼層級 ──────────────────────────────────────────────

def test_every_sub_indicator_has_a_drawing_branch():
    s = _dash()
    subs = re.findall(r"\['(\w+)','[^']+'\]", s[s.index("const KL_SUBS="):s.index("\n", s.index("const KL_SUBS="))])
    assert set(subs) == {"macd", "kd", "rsi", "dmi", "wr", "bias", "cci", "psy", "atr", "obv", "vol"}
    chart = _fn(s, "function v5Chart(){")
    for k in subs:
        if k != "vol":                                      # 成交量是最後的 else
            assert f"sub==='{k}'" in chart, k


def test_chart_adds_no_network_requests():
    s = _dash()
    chart = _fn(s, "function v5Chart(){")
    for bad in ("fetch(", "x6Get(", "XMLHttpRequest"):
        assert bad not in chart                             # 指標全用已下載的 K 棒在瀏覽器計算


def test_indicator_calc_cached_per_stock_and_period():
    chart = _fn(_dash(), "function v5Chart(){")
    assert "_v5._calc.k!==ck" in chart and "(_v5.d||{}).code" in chart


def test_wheel_zoom_only_with_modifier_key():
    chart = _fn(_dash(), "function v5Chart(){")
    i = chart.index("addEventListener('wheel'")
    seg = chart[i:i + 200]
    assert "if(!e.ctrlKey&&!e.metaKey)return;" in seg     # 一般滾輪照常捲動頁面
    assert "box._klw" in chart                              # 只掛一次，不會越掛越多


def test_drag_listeners_removed_on_mouseup():
    chart = _fn(_dash(), "function v5Chart(){")
    assert "document.removeEventListener('mousemove',onMv)" in chart
    assert "requestAnimationFrame" in chart


def test_new_stock_resets_zoom_and_uses_prefs():
    s = _dash()
    render = s[s.index("function v5Render(el,d){"):s.index("function v5Render(el,d){") + 400]
    assert "v5KlInit();" in render
    init = _fn(s, "function v5KlInit(){", "}\n")
    assert "_v5.zn=null" in init and "_v5.zend=0" in init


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
    assert "(_v5.fm||{}).dividend" in seg and "if(i==null)return;" in seg
    assert "catch(e){dvSvg='';}" in seg                     # 標記失敗不影響主圖


def test_settings_page_has_kline_rows():
    s = _dash()
    st = _fn(s, "function stRender(){")
    for t in ("K 線均線", "K 線預設副圖", "K 線預設疊圖", "K 線價格座標"):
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
