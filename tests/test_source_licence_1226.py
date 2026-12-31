"""資料來源的使用範圍（2026-12-26 站主指示：沒有對外授權的來源只做站主研究與訓練，不轉傳、不做商業用途，
用之前要驗證資料正確性）。

這裡鎖住三件事：
1. 登錄表裡每個來源都有分級（A 可給會員／B 改管道後可給會員／C 只做站主研究）。
2. 會員看得到、而且有 C 級來源的項目，一定要登記在 MEMBER_C；這張表只能變少，不能悄悄變多。
3. 盤中即時資料（C 級）對會員與訪客維持擋住；出處標示（FRED 指定聲明、CoinGecko、集保結算所）留在畫面上。
"""
import json
import os

import pytest

import crawler
from crawler import history, incidents, ledger, monitor, planner, proposals, registry
from tests.test_crawler_stage1_1225 import _Store

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# 12/26 盤點當下的狀態。要從這裡拿掉項目：把來源換成可給會員的、或把會員端擋住之後，同時改登錄表與這裡。
# 要新增項目：不行。先讓站主決定（這就是這個測試存在的原因）。
PRIMARY_1226 = {"ohlcv", "intraday"}      # 12/26 第一批收掉 vix（OWNER-1226-DATA-SCOPE）
FALLBACK_1226 = {"tse_quote", "inst", "foreign", "margin", "foreign_holding", "taifex_futures"}


def _part(name):
    with open(os.path.join(ROOT, "templates", "dashboard", name), encoding="utf-8") as f:
        return f.read()


@pytest.fixture
def mem(monkeypatch):
    import state_store
    st = _Store()
    monkeypatch.setattr(state_store, "store", st)
    for m in (ledger, planner, history, incidents, proposals):
        m.reset()
    yield st
    for m in (ledger, planner, history, incidents, proposals):
        m.reset()


def test_every_source_has_a_grade():
    for it in registry.ITEMS:
        for s in it["sources"]:
            lic = registry.licence(s["id"])
            assert lic["grade"] in registry.LICENCE_GRADES, (it["key"], s["id"])
            assert lic["label"] == registry.LICENCE_GRADES[lic["grade"]] and lic["basis"]
    assert registry.licence("沒有這個來源") == {"grade": None, "label": "未登記", "basis": ""}
    # 官方開放資料是 A；第三方（FinMind、Yahoo、鉅亨、富果）與即時行情不會被標成可給會員
    assert registry.licence("twse_openapi")["grade"] == "A" and registry.licence("tdcc")["grade"] == "A"
    for sid in ("yahoo_ohlcv", "yahoo_vix", "yahoo_tw", "cnyes", "mis", "fugle_rt", "finmind_inst", "cboe"):
        assert registry.licence(sid)["grade"] == "C", sid
    for it in registry.ITEMS:
        for s in it["sources"]:
            if s["tier"] == "third":
                assert registry.licence(s["id"])["grade"] == "C", s["id"]


def test_member_visible_items_with_research_only_sources_are_registered():
    """會員看得到（含只看得到結果）＋有 C 級來源 → 一定要在 MEMBER_C 寫明現況。"""
    for it in registry.ITEMS:
        member = (registry.audience(it["key"]) or {}).get("member", {}).get("on")
        has_c = any(registry.licence(s["id"])["grade"] == "C" for s in it["sources"])
        if has_c and member in (1, "i", True):
            assert it["key"] in registry.MEMBER_C, f"{it['key']}：有研究級來源而且會員看得到，要先登記並讓站主決定"
    for k, (state, why) in registry.MEMBER_C.items():
        assert k in {i["key"] for i in registry.ITEMS} and state in ("primary", "fallback", "guarded") and why
        assert any(registry.licence(s["id"])["grade"] == "C" for s in registry.get(k)["sources"]), k


def test_member_exposure_can_only_shrink():
    primary = {k for k, v in registry.MEMBER_C.items() if v[0] == "primary"}
    fallback = {k for k, v in registry.MEMBER_C.items() if v[0] == "fallback"}
    assert primary <= PRIMARY_1226, f"新增了會員看得到的研究級主來源：{primary - PRIMARY_1226}"
    assert fallback <= FALLBACK_1226, f"新增了會員會看到的研究級備援：{fallback - FALLBACK_1226}"
    # 主來源是 C 級、會員又看得到的項目，不能只登記成 fallback
    for it in registry.ITEMS:
        if registry.licence(it["sources"][0]["id"])["grade"] == "C" and it["key"] in registry.MEMBER_C:
            assert registry.MEMBER_C[it["key"]][0] in ("primary", "guarded"), it["key"]
    assert len(registry.MEMBER_C_OTHER) <= 4


def test_intraday_stays_owner_only_for_members_and_visitors():
    """盤中即時資料（C 級）：會員與訪客的網頁請求看不到（12/22 起），這條不能被改回去。"""
    import intraday_access
    assert (registry.audience("intraday") or {})["member"]["on"] == 0
    assert (registry.audience("intraday") or {})["visitor"]["on"] == 0
    import app as app_module
    with app_module.app.test_request_context("/api/quotes/live"):      # 網頁請求、不是站主
        tok = intraday_access._LIVE.set(False)
        try:
            assert intraday_access.allowed() is False
            p = intraday_access.restricted_payload(quotes={})
            assert p["restricted"] is True and p.get("quotes") == {} and json.dumps(p)
        finally:
            intraday_access._LIVE.reset(tok)
    src = open(os.path.join(ROOT, "routes", "market.py"), encoding="utf-8").read()
    for fn in ("api_quotes_live", "api_intraday_overview", "api_intraday_kline"):
        body = src.split(f"def {fn}(")[1].split("\n@_core.app.route")[0]
        assert "intraday_access.allowed()" in body, fn


def test_snapshot_carries_licence(mem, monkeypatch):
    import freshness
    monkeypatch.setattr(freshness, "status", lambda *a, **k: {"items": []})
    crawler.note("vix", "yahoo_vix", "ok", as_of="2026-12-24")
    d = monitor.snapshot()
    by = {i["key"]: i for i in d["items"]}
    assert all(s["licence"]["grade"] in ("A", "B", "C") for i in d["items"] for s in i["sources"])
    assert by["vix"]["member_c"]["state"] == "guarded" and by["taiex"]["member_c"]["state"] == "guarded"
    assert by["tdcc"]["member_c"] is None and by["otc_quote"]["member_c"] is None
    assert d["licence_note"] and d["member_c_other"] == registry.MEMBER_C_OTHER
    json.dumps(d)


def test_every_research_only_item_says_how_it_is_verified():
    """站主規則：研究級來源用之前要和官方資料比對。有 C 級來源的項目都要登記怎麼驗證（沒有比對就照實寫沒有）。"""
    for it in registry.ITEMS:
        has_c = any(registry.licence(s["id"])["grade"] == "C" for s in it["sources"])
        v = registry.verify(it["key"])
        assert bool(v) == has_c, it["key"]
        if v:
            assert v["method"] in ("scan", "cross", "later", "none") and v["how"]
    assert registry.verify("ohlcv")["method"] == "scan" and registry.verify("taifex_futures")["method"] == "cross"


def test_verify_result_comes_from_real_records_only(mem, monkeypatch):
    import freshness
    monkeypatch.setattr(freshness, "status", lambda *a, **k: {"items": []})
    by = {i["key"]: i for i in monitor.snapshot()["items"]}
    # 還沒有掃描稽核：結果是 None（畫面寫「還沒有比對紀錄」），不推定為正確
    assert by["ohlcv"]["verify"]["result"] is None and by["vix"]["verify"]["result"] is None
    assert by["tdcc"]["verify"] is None
    from crawler import review
    # 掃描自己的收盤核對比的是已換成官方值的那一根，不可拿來說 Yahoo 正確
    mem.set_meta("last_scan_audit", {"date": "2026-12-24 18:30", "recon_checked": 1800, "recon_fixed": 0})
    assert {i["key"]: i for i in monitor.snapshot()["items"]}["ohlcv"]["verify"]["result"] is None
    zero = {"checked": 100, "appended": 10, "held": 1, "mismatch": 4}
    review.note_scan("2026-12-24", zero, {"checked": 1960, "appended": 60, "held": 11, "mismatch": 6,
                                          "samples": [["1101.TW", "2026-12-24", 30.1, 30.3, "twse"], ["1102.TW", "2026-12-23", 1, 2, "twse"]]})
    by = {i["key"]: i for i in monitor.snapshot()["items"]}
    r = by["ohlcv"]["verify"]["result"]
    assert r == {"at": "2026-12-24", "checked": 1800, "diff": 2,
                 "samples": [{"ticker": "1101.TW", "research": 30.1, "official": 30.3, "date": "2026-12-24"}]}
    assert by["vix"]["verify"]["method"] == "none" and by["vix"]["verify"]["result"] is None
    assert review.note_scan("2026-12-25", zero, zero) is None and review.note_scan("", zero, {**zero, "checked": 900}) is None      # 這一場沒有比到


def test_monitor_page_shows_usage_scope():
    drawer, qual, grid, mon = (_part("40c-crawler-drawer.js"), _part("40d-crawler-quality.js"),
                               _part("40b-crawler-grid.js"), _part("40a-crawler-monitor.js"))
    assert "使用範圍" in drawer and "_crwLicDetail(i)" in drawer
    assert "function _crwLicDetail(" in qual and "function _crwLicOther(" in qual
    assert "會員看得到研究級來源" in grid and "_crwLicOther(d)" in mon
    body = _part("20e-body-diag-members.html")
    assert 'id="crw-lic-other"' in body and "只做站主研究與訓練" in body
    css = _part("15d-style-crawler.html")
    assert '.crw-lic[data-g="C"]' in css
    # 分級用字母＋文字標示，不只靠顏色
    assert "l.grade+'　'+l.label" in qual
    assert "function _crwVerify(" in qual and "_crwVerify(i.verify)" in qual and "還沒有比對紀錄" in qual


def test_attribution_is_on_member_pages():
    cal = _part("34-radar-market.js")
    assert "This product uses the FRED® API but is not endorsed or certified by the Federal Reserve Bank of St. Louis." in cal
    assert "fred.stlouisfed.org/docs/api/terms_of_use.html" in cal
    assert "Automatic Data Processing, Inc. via FRED" in cal
    assert "it.source==='coingecko'" in cal and "Powered by" in cal and "coingecko.com" in cal
    page = _part("34e-calendar.js")                                         # 12/28 重做後的財經日曆頁尾：用到 FRED 就直接顯示，不收合
    src = page[page.index("function cxSrc()"):page.index("// ---------- 控制列與畫面")]
    assert "_FRED_NOTE" in src and src.index("${_FRED_NOTE}") < src.index("<details")
    assert "集保結算所" in _part("35b-research-v5-data.js")
