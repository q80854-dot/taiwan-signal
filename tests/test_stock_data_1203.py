"""2026-12-03 個股研究資料補齊（使用者：「尽量能补齐的资料就补齐…有一些资料我们也没有放上去」）：
- 股權分散：大戶是 ≥400 張（集保分級 12–15），另給千張以上（分級 15）；前端不再把 ≥400 張標成「千張以上」。
- 董監持股：會員端不再被隱私過濾器誤刪（欄位名 shares 與站主部位撞名）；新增內部人名單（兼任合併）。
- 融資融券趨勢卡獨立顯示；籌資／投資現金流；當沖比例逐日；市值；法說會／股東會公告進事件時間軸。"""
import members
import company_info

HTML = open("templates/dashboard.html", encoding="utf-8").read()


def test_insider_people_merges_titles_and_computes_pct():
    rows = [("董事長本人", "甲", 7_656_724.0, 1_600_000.0), ("總經理本人", "甲", 7_656_724.0, 1_600_000.0),
            ("董事本人", "乙", 100_000.0, None), ("副總經理本人", "丙", None, None), ("董事本人", "", 5.0, 0.0),
            ("董事本人", "甲", 50.0, 0.0)]          # 同名不同持股＝不同人，不合併
    out = company_info._insider_people(rows, 25_932_364_970.0)
    assert out[0]["name"] == "甲" and out[0]["title"] == "董事長、總經理"
    assert out[0]["pledge_pct"] == 20.9 and out[0]["pct"] == 0.03
    assert [x["name"] for x in out] == ["甲", "乙", "甲", "丙"]
    assert out[1]["pledge_pct"] is None and out[3]["pct"] is None
    assert company_info._insider_people(rows, None)[0]["pct"] is None       # 沒有分母不給比率


def test_insider_people_limit():
    rows = [("副總經理本人", f"人{i}", float(i), 0.0) for i in range(60)]
    out = company_info._insider_people(rows, 1e9, limit=40)
    assert len(out) == 40 and out[0]["shares"] == 59.0


def test_board_holding_survives_member_privacy_filter():
    payload = {"board_holding": {"ratio": 6.5, "shares": 1_685_966_205.0, "people": [{"name": "甲", "shares": 1.0}]},
               "signal_history": [{"suggested_shares": 1000, "risk_twd": 5000, "score": 80}]}
    out = members._strip(payload)
    assert out["board_holding"]["shares"] == 1_685_966_205.0
    assert out["board_holding"]["people"][0]["shares"] == 1.0
    assert out["signal_history"][0] == {"score": 80}           # 站主部位欄位照樣移除


def test_dispersion_labels_match_definition():
    assert "千張以上 ${v5FP(dp.big_pct" not in HTML and "<span>≥1,000 張</span>" not in HTML
    assert "400 張以上 ${v5FP(dp.big_pct,1)}" in HTML and "dp.k1000_pct" in HTML
    assert "<span>≥400 張</span>" in HTML


def test_chip_tab_margin_card_independent_and_daytrade_series():
    i = HTML.index("function v5TabChip(")
    body = HTML[i:HTML.index("function _v5IsFund(", i)]
    assert "const mrgC=mgd.length>1" in body and "const mC=mrgC||mgC" in body
    assert "當沖比例逐日" in body


def test_company_tab_insiders_and_market_cap():
    i = HTML.index("function v5TabCo(")
    body = HTML[i:HTML.index("function v5Recent(", i)]
    assert "董監事與經理人持股" in body and "bh.people" in body and "return rsPeerC()+coC+insC" in body
    assert "市值（估算）" in body and "bh.issued*info.close" in body
    assert "v5E(x.name)" in body and "v5E(x.title)" in body          # 名單文字一律轉義


def test_fin_tab_financing_cashflow_no_zero_fill():
    # 2026-12-06：四季加總改用 v5T4——依季別連續往前取 4 季，任一季缺值（或不連續）就回傳 null（顯示 —），不補 0
    assert "籌資現金流<b>${v5Yi(t4('fin'))}" in HTML
    assert "for(let j=0;j<4;j++){const v=bad[k]?null:by[k];if(v==null)return null;s+=v;k=v5PrevQ(k);}" in HTML   # 行為測試見 test_research_helpers_1206


def test_timeline_has_meeting_announcements():
    """法說會、股東會由公告標題認出（實際執行見 test_stock_ui_1227）。"""
    i = HTML.index("function rsEventC()")
    seg = HTML[i:HTML.index("function rsVal()", i)]
    assert "法說會" in seg and "股東會" in seg and "d.announcements" in seg


# ───────── #78 會員自選股收盤大漲大跌（每人只看自己的） ─────────
def _mv(code, pct, qd, etf=False, traded=True, close=100.0):
    chg = round(close - close / (1 + pct / 100), 2)
    return {"code": code, "name": "測" + code, "change_pct": pct, "quote_date": qd, "traded_on_quote_date": traded,
            "close": close, "change": chg, "is_etf": etf, "inst_type": "ETF" if etf else "股票"}


def test_watch_move_events_thresholds(monkeypatch):
    import app as app_module
    import stock_universe as su
    from datetime import datetime, timedelta, timezone
    today = datetime.now(timezone(timedelta(hours=8))).date().isoformat()
    old = (datetime.now(timezone(timedelta(hours=8))).date() - timedelta(days=9)).isoformat()
    m = {"a.TW": _mv("1111", 7.5, today), "b.TW": _mv("2222", -9.8, today), "c.TW": _mv("3333", 5.0, today),
         "d.TW": _mv("0050", 4.2, today, etf=True), "e.TW": _mv("4444", 8.0, old), "f.TW": _mv("5555", 30.0, today),
         "g.TW": _mv("6666", 8.0, today, traded=False), "h.TW": _mv("7777", 8.0, today)}
    monkeypatch.setitem(su._master, "map", m)
    ev = app_module._member_watch_move_events({"1111", "2222", "3333", "0050", "4444", "5555", "6666"})
    t = {e["ticker"]: e["title"] for e in ev}
    assert set(t) == {"1111", "2222", "0050"}                   # 7777 不在本人清單；其他未達門檻／太舊／異常／未成交
    assert "收盤大漲 +7.50%" in t["1111"] and "跌停附近" in t["2222"] and "收盤大漲" in t["0050"]
    assert all(e["kind"] == "watch" for e in ev)
    assert app_module._member_watch_move_events(set()) == []


def test_watch_move_events_no_fetch_when_cache_cold(monkeypatch):
    import app as app_module
    import stock_universe as su
    monkeypatch.setitem(su._master, "map", None)
    monkeypatch.setattr(su, "_master_fetch", lambda: (_ for _ in ()).throw(AssertionError("不可對外抓")))
    assert app_module._member_watch_move_events({"2330"}) == []


def test_events_endpoint_uses_own_codes_once(monkeypatch):
    import app as app_module
    calls = []
    monkeypatch.setattr(app_module, "_viewer_is_owner", lambda: False)
    monkeypatch.setattr(app_module, "_member_own_codes", lambda: calls.append(1) or {"2330"})
    monkeypatch.setattr(app_module, "_member_watch_news_events", lambda limit=20, codes=None: [])
    monkeypatch.setattr(app_module, "_member_watch_move_events",
                        lambda codes: [{"ts": "2099-01-01T05:30:00+00:00", "kind": "watch", "title": "x", "ticker": "2330"}]
                        if codes == {"2330"} else [])
    app_module.app.config["TESTING"] = True
    j = app_module.app.test_client().get("/api/events").get_json()
    assert j["events"][0]["kind"] == "watch" and len(calls) == 1


def test_notification_center_member_wording():
    assert "watch:'自選股異動'" in HTML and "全球市場重大波動公告，以及你的自選股重大訊息" in HTML


def test_performance_benchmark_uses_shared_date_axis():
    i = HTML.index("function x9Eq(")
    body = HTML[i:HTML.index("async function p9Load(", i)]
    assert "xd=s=>((ts(s)-t0)/span*W)" in body and "ln(bv,bD)" in body and "ln(ev,eD)" in body
    assert "i*W/Math.max(1,a.length-1)" not in body          # 不再依點數平均分布
