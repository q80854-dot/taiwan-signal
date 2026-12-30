"""2026-12-20 基本面雷達改版（後端與前端原始檔的靜態檢查）。
瀏覽器行為（排序、手機呈現、無水平捲動、繪製時間）在 tests/test_radar_1220_browser.py。"""
import json
import math
import os
import re

import pytest

import app as A
from tests._appsrc import dashboard_part

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _call(monkeypatch, rev, val, sigs=()):
    import fundamentals as fd
    from state_store import store
    A._RADAR_CACHE.clear()
    monkeypatch.setattr(fd, "fetch_monthly_revenue_map", lambda: rev)
    monkeypatch.setattr(fd, "fetch_valuation_map", lambda: val)
    monkeypatch.setattr(fd, "fetch_valuation_map_status", lambda: (val, []))
    monkeypatch.setattr(store, "get_recent_signals", lambda **k: list(sigs))
    with A.app.test_request_context("/api/fundamentals_radar?kind=all"):
        rv = A.api_fundamentals_radar()
    resp = rv[0] if isinstance(rv, tuple) else rv
    return resp, resp.get_json()


def _rev(code_src, **kw):
    base = {"name": "測試", "sector_name": "半導體業", "period": "11511", "yoy_pct": 30.123456789, "cum_yoy_pct": 25.0,
            "mom_pct": 2.0, "revenue": 3000000, "revenue_ly": 2300000, "source": code_src}
    base.update(kw)
    return base


def test_rows_have_market_rounded_pcts_and_generated_at(monkeypatch):
    rev = {"2330": _rev("twse_openapi"), "6488": _rev("tpex_openapi"), "1111": _rev("mops_sii"),
           "2222": _rev("mops_otc"), "3333": _rev("unknown_src")}
    val = {"2330": {"pe": 20.0, "pb": 5.2, "yield_pct": 1.8, "source": "twse_web", "date": "2026-12-18"},
           "3333": {"pe": 12.0, "pb": 1.1, "yield_pct": 3.0, "source": "tpex_openapi", "date": "2026-12-18"}}
    resp, d = _call(monkeypatch, rev, val)
    by = {r["code"]: r for r in d["rows"]}
    assert by["2330"]["mk"] == "TSE" and by["1111"]["mk"] == "TSE"
    assert by["6488"]["mk"] == "OTC" and by["2222"]["mk"] == "OTC"
    assert by["3333"]["mk"] == "OTC"                     # 月營收來源認不出來 → 看估值來源
    assert by["2330"]["yoy"] == 30.12                     # 官方公告到小數 2 位，傳輸也只留 2 位
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}", d["generated_at"])


def test_market_unknown_is_none_not_guessed(monkeypatch):
    rev = {"4444": _rev("somewhere_else")}
    _, d = _call(monkeypatch, rev, {})
    assert d["rows"][0]["mk"] is None


def test_missing_values_stay_none(monkeypatch):
    rev = {"2330": _rev("twse_openapi", mom_pct=None, cum_yoy_pct=None),
           "2331": _rev("twse_openapi", mom_pct=float("nan"), cum_yoy_pct=float("inf"))}
    _, d = _call(monkeypatch, rev, {})
    for r in d["rows"]:
        assert r["mom"] is None and r["cum_yoy"] is None      # 缺值與 NaN／無限大都是 None，不補 0
        assert r["pe"] is None and r["pb"] is None and r["yield"] is None
    assert "valuation_dates" in d and d["valuation_dates"] == {"TSE": None, "OTC": None}


def test_response_is_compact_utf8_and_size_bounded(monkeypatch):
    rev, val = {}, {}
    for i in range(1500):
        c = str(1000 + i)
        rev[c] = _rev("twse_openapi" if i % 2 else "tpex_openapi", name="電腦週邊測試公司", sector_name="電腦及週邊設備業",
                      yoy_pct=12.345678901234 + i % 200, cum_yoy_pct=7.777777777 + i % 100, mom_pct=-3.33333333333)
        val[c] = {"pe": 15.1, "pb": 1.23, "yield_pct": 4.56, "source": "twse_web" if i % 2 else "tpex_openapi", "date": "2026-12-18"}
    resp, d = _call(monkeypatch, rev, val)
    body = resp.get_data()
    assert resp.mimetype == "application/json"
    assert b"\\u" not in body and "電腦週邊測試公司".encode("utf-8") in body      # 中文直出，不再逐字跳脫
    assert b'": ' not in body and b", " not in body                               # 不留空白
    assert len(d["rows"]) == 1500
    assert len(body) / 1500 < 260, len(body)                                     # 每檔約 230 位元組（改版前約 280）
    assert len(body) < 400_000


def test_existing_contract_kept(monkeypatch):
    rev = {"2330": _rev("twse_openapi")}
    val = {"2330": {"pe": 20.0, "pb": 5.2, "yield_pct": 18.0, "source": "twse_web", "date": "2026-12-18"}}
    _, d = _call(monkeypatch, rev, val)
    r = d["rows"][0]
    for k in ("code", "name", "sector", "period", "revenue_yi", "yoy", "mom", "cum_yoy", "pe", "pb", "yield",
              "yield_anomaly", "score", "has_signal"):
        assert k in r, k
    assert r["yield_anomaly"] is True and d["yield_anomaly_pct"] == 15.0
    with A.app.test_request_context("/api/fundamentals_radar?kind=bogus"):
        rv = A.api_fundamentals_radar()
    assert rv[1] == 400


def test_radar_pct_helper():
    assert A._radar_pct(None) is None and A._radar_pct(float("nan")) is None and A._radar_pct("x") is None
    assert A._radar_pct(1.005) in (1.0, 1.01) and A._radar_pct(-0.004) == 0 and A._radar_pct("12.3456") == 12.35
    assert math.isfinite(A._radar_pct(1e300))


# ---------------- 前端原始檔 ----------------

def _css_selectors(css):
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    out, depth, buf, stack = [], 0, "", []
    for ch in css:
        if ch == "{":
            sel = buf.strip()
            if sel.startswith("@"):
                stack.append("at")
            else:
                stack.append("rule")
                out.append(sel)
            buf = ""
        elif ch == "}":
            if stack:
                stack.pop()
            buf = ""
        elif ch == ";" and (not stack or stack[-1] == "at"):
            buf = ""
        else:
            buf += ch
    return out


def test_radar_styles_scoped_to_page():
    s = dashboard_part("15c-style-radar.html")
    css = s[s.index("<style"):s.rindex("</style>")]
    css = css[css.index(">") + 1:]
    sels = _css_selectors(css)
    assert len(sels) > 80
    for sel in sels:
        for part in sel.split(","):
            assert part.strip().startswith("#page-radar"), part     # 只動雷達頁，不改共用樣式


def test_radar_touch_and_input_rules_present():
    s = dashboard_part("15c-style-radar.html")
    assert "@media(pointer:coarse),(max-width:1099px)" in s and "min-height:44px" in s and "font-size:16px" in s


def test_go_radar_no_longer_fetches_hidden_old_board():
    s = dashboard_part("31-search.js")
    assert "fetchRadar(" not in s and "fetchRadar" not in dashboard_part("38-misc-fundamentals.js")   # 12/28 舊區塊整段移除
    assert "if(id==='radar'){try{f7Load();}" in s


def test_map_is_canvas_not_per_stock_svg():
    s = dashboard_part("34-radar-market.js")
    i, j = s.index("function f7MapDraw("), s.index("// ---------- 個股摘要")
    body = s[i:j]
    assert "getContext('2d')" in body and "<circle" not in body
    assert '<canvas id="f7-cv"' in s


def test_detail_sections_label_source_and_period():
    s = dashboard_part("34-radar-market.js")
    for frag in ("FinMind 月營收（彙整公開資訊觀測站）", "FinMind 綜合損益表（彙整公開資訊觀測站）", "FinMind 每日估值（彙整證交所）",
                 "有效資料未滿 5 檔不算中位數", "月營收歷史暫時無法讀取（顯示「—」，不代表沒有營收）"):
        assert frag in s, frag
    # 沒有資料排序永遠在最後，不當 0
    assert "if(xn||yn)return xn&&yn?f7Tie(a[1],b[1]):xn?1:-1;" in s


def test_mobile_detail_lazy():
    s = dashboard_part("34-radar-market.js")
    assert "if(f7Mob()&&!_f7.sheet)return;" in s          # 手機／平板面板關著不抓個股財報
    assert "f7Draw();if(!f7Mob())f7Pick(_x7.sel,true);" in s


@pytest.mark.parametrize("name", ["34a-radar.js", "15c-style-radar.html"])
def test_new_parts_utf8_lf(name):
    with open(os.path.join(ROOT, "templates", "dashboard", name), "rb") as f:
        b = f.read()
    assert not b.startswith(b"\xef\xbb\xbf") and b"\r" not in b and b.endswith(b"\n")
    b.decode("utf-8")


def test_strategy_hash_untouched():
    import strategy_version as sv
    assert sv.config_hash()[:12] == "f233cd85a876"
