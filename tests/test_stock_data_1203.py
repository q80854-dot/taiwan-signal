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
    assert "const mrgC=mgd.length>1" in body and "[brkC,brdC,mrgC].filter(Boolean)" in body
    assert "當沖比例逐日" in body


def test_company_tab_insiders_and_market_cap():
    i = HTML.index("function v5TabCo(")
    body = HTML[i:HTML.index("function v5Recent(", i)]
    assert "董監事與經理人持股" in body and "bh.people" in body and "return coC+posC+insC+peC" in body
    assert "市值（估算）" in body and "bh.issued*info.close" in body
    assert "v5E(x.name)" in body and "v5E(x.title)" in body          # 名單文字一律轉義


def test_fin_tab_financing_cashflow_no_zero_fill():
    assert "籌資現金流（四季）<b>${v5Yi(t4s('fin'))}" in HTML
    assert "r.every(x=>x[k]!=null)" in HTML


def test_timeline_has_meeting_announcements():
    i = HTML.index("const ny=new Date(today+'T00:00:00Z')")
    seg = HTML[i - 800:i]
    assert "法說會公告" in seg and "股東會公告" in seg and "d.announcements" in seg
