"""2026-12-04 財經觀察員 #6 #10 #13 #18 #20：標籤、單位與日期照實寫（只改顯示文字，不動分數與門檻）。"""
from _appsrc import app_source, dashboard_part  # app.py＋scheduled_jobs.py（2026-12-05 拆分後兩檔合讀）
import os
import re

HTML = open("templates/dashboard.html", encoding="utf-8").read()


def test_futures_units_and_basis_labelled():
    assert "外資等效大台淨部位（口）" in HTML
    assert "前十大交易人淨部位（口）" in HTML
    assert "<th>大台多單</th><th>大台空單</th><th>大台淨部位</th><th>等效大台</th>" in HTML
    assert "外資臺指選擇權淨未平倉（口）" in HTML
    assert "等效大台＝大台＋小台÷4＋微台÷20" in HTML
    assert "臺股期貨（大台＋小台÷4）所有月份合計" in HTML


def test_index_names_unambiguous():
    assert "['indices','nasdaq','那斯達克綜合']" in HTML
    df = open("data_fetcher.py", encoding="utf-8").read()
    assert '"恒生指數（現貨）", "^HSI"' in df


def test_thresholds_disclosed_and_sentiment_renamed():
    assert "≥120% 標賣權較多、≤70% 標買權較多；外資期貨 ±3 萬口內標接近平衡" in HTML
    assert "['單日情緒分數'," in HTML and "'組成：加權漲跌，美國 VIX，外資金額，融資增減　0–100'" in HTML


def test_sentiment_words_are_descriptive_not_advice():
    for p in ("data_fetcher.py", "telegram_bot.py", "explain.py"):
        s = open(p, encoding="utf-8").read()
        assert "強烈看多" not in s and "強烈看空" not in s, p
        assert "極度樂觀" in s and "極度悲觀" in s, p


def test_sentiment_thresholds_unchanged():
    s = open("data_fetcher.py", encoding="utf-8").read()
    # STRAT-1203-SENTIMENT 後分數與文字移到 sentiment_from_inputs；門檻不變、用詞為氣氛描述
    line = next(l for l in s.splitlines() if l.strip().startswith('zh = "極度樂觀"'))
    assert re.findall(r"score >= ?(\d+)", line) == ["80", "60", "40", "20"]
    code = line.split("#")[0]
    assert "看多" not in code and "看空" not in code


def test_inst_rank_returns_price_date(monkeypatch):
    import app as A
    import data_fetcher, stock_universe
    # 12/06：排行改用 fetch_institutional_flow_info（資料與資料日／來源出自同一個快取項目一起回）
    monkeypatch.setattr(data_fetcher, "fetch_institutional_flow_info",
                        lambda: ({"2330": {"name": "台積電", "foreign_net": 100, "trust_net": 5, "total_net": 120}},
                                 {"date": "20261203", "stale": False, "source": "twse_t86"}))
    monkeypatch.setattr(stock_universe, "build_live_universe",
                        lambda *a, **k: [{"code": "2330", "name": "台積電", "close": 1000, "change_pct": 1.0, "quote_date": "2026-12-04"}])
    with A.app.test_request_context("/api/market/inst-rank"):
        r = A.api_market_inst_rank()
    d = r.get_json()
    assert d["date"] == "20261203" and d["px_date"] == "2026-12-04"
    assert "function irPxNote(d)" in HTML and "irPxNote(mk==='OTC'?{date:d8(O.date),px_date:D.px_date}:ir)" in HTML


def test_radar_discloses_exclusions_and_mixed_periods():
    assert "名單不含金融保險股與單月營收未滿 1 億的公司" in HTML
    assert "function f7Period(A)" in HTML and "月營收 ${f7Period(A)}" in HTML


def test_overview_index_tiles_label_close_after_hours_and_prefer_newer_official():
    """市場總覽指數列：收盤後不再標「報價 {抓取時間}」；即時報價日期比官方日線舊時改用官方日線收盤。"""
    i = HTML.index("function m6Draw(){")
    body = HTML[i:i + 4000]
    assert "const twiiLive=(I.twii||{}).price!=null&&!(last.d&&_twD&&_twD<last.d);" in body
    assert "(_open?('報價 '+(_moHM||'最新')):(_twD?x6Md(_twD)+' 收盤':'收盤'))" in body
    assert "['加權指數','TW',twiiV,twiiChg," in body


def test_sector_average_and_inst_scope_labelled():
    """財經 #19 類股漲跌為等權平均；#7 法人張數為全部上市證券加總（含 ETF）。"""
    # 12/28：類股只在市場總覽顯示，漲跌的算法依當次來源照實寫
    for w in ("official_index:'漲跌是證交所類股指數'", "cap_weighted:'漲跌以官方收盤、市值加權估算'", "avg:'漲跌是成分股平均'"):
        assert w in HTML, w
    assert "近 ${dd.length} 個交易日　張（全部證券加總，含 ETF）" in HTML
    # 個股研究的法人卡是本檔 T86 逐檔資料（不是全市場加總），2026-12-06 改正標示
    assert "單位：張　資料到 ${v5Md(IV.latest)}" in HTML
    assert "上市　近 ${days.length} 日　張（全部證券加總，含 ETF）" not in HTML


def test_world_tiles_and_rows_show_data_date():
    """財經 #8：國際行情每格與每列標資料日期。"""
    assert "x.asof?x6Md(x.asof)+'　延遲':null" in HTML
    assert "${x.asof&&x.asof!==wMode?` <small style=\"color:var(--t3);font-size:11px\">${v5E(x6Md(x.asof))}</small>`:''}" in HTML
    assert "資料日 '+v5E(x6Md(wMode))+'（另標日期者為該市場最近交易日）" in HTML


def test_tpex_index_carries_official_date(monkeypatch):
    import data_fetcher as D

    class R:
        status_code = 200
        text = "x"

        def json(self):
            return [{"Date": "20261202", "Close": "310.92"}, {"Date": "20261203", "Close": "324.92"}]

    monkeypatch.setattr(D.requests, "get", lambda *a, **k: R())
    r = D._fetch_tpex_uncached()        # 12/16：_fetch_tpex 加了快取，解析測試直接打未快取版
    assert r["price"] == 324.92 and r["chg_pt"] == 14.0 and r["date"] == "2026-12-03"

    class R7(R):
        def json(self):
            return [{"Date": "1151202", "Close": "310.92"}, {"Date": "1151203", "Close": "324.92"}]

    monkeypatch.setattr(D.requests, "get", lambda *a, **k: R7())
    assert D._fetch_tpex_uncached()["date"] == "2026-12-03"


def test_report_live_sections_carry_their_own_dates():
    """財經 #15：每日報告內即時區塊（技術面、資金與籌碼、類股輪動）各標自己的資料日期；外資來源照實。"""
    assert "function r7Chart(hist,until)" in HTML and "p.d<=until" in HTML   # 12/28：走勢圖截到報告的資料日，橫軸標日期
    assert "'外資及陸資買賣超'+fd" in HTML and "'外資大台淨部位'+md((L.tx||{}).date)" in HTML and "'上市融資餘額'+md(mg.date)" in HTML
    assert "${x6RkLbl(L.rk,'ALL')?'，'+v5E(x6RkLbl(L.rk,'ALL')):''}`" in HTML
    rp = open("reports.py", encoding="utf-8").read()
    assert '"source": fo.get("source") or "twse"' in rp


def test_margin_change_shows_its_date():
    """財經 #17：上市融資金額日增減標出資料日期；證交所連不上、改用轉載時照實寫（12/28 起只在情緒指標顯示一處）。"""
    assert HTML.count("上市融資金額日增減") == 1
    assert "上市融資金額日增減${(mo.margin||{}).date?'（'+v5E(x6Md(mo.margin.date))+((mo.margin||{}).source==='finmind'?'，證交所數字經 FinMind 轉載':'')+'）':''}" in HTML


def test_tablet_overview_no_orphan_cards_and_logout_label_not_cut():
    """設計觀察員 #28／#1：平板總覽落單卡片改滿版；登出鈕名字放獨立 span，平板只顯示「登出」。"""
    assert "@media(min-width:761px) and (max-width:1100px){#v4o>.o-c4:not(:has(+ .o-c4)):not(.o-c4 + .o-c4)" in HTML
    assert "html:not(.force-mobile) #login-btn .lb-nm{display:none}" in HTML
    assert "nm.className='lb-nm';nm.textContent='　'+String(_me.user.name||'').slice(0,8)" in HTML


def test_source_notes_truthful_about_finmind_and_yahoo():
    """財經觀察員 #16：市場脈動與資金卡照實標示 FinMind 轉載與 Yahoo VIX，不再只寫官方。"""
    assert "'資料來源：證交所、櫃買中心、期交所（每格標註資料日期）'" not in HTML
    # 12/28：總覽改讀盤後資料，來源列在頁尾（ovdSrc）；經 FinMind 轉載時照實寫。總覽不放情緒分數（分數只在市場環境）
    i = HTML.index("function ovdSrc(")
    assert "三大法人這次經 FinMind 轉載官方數字" in HTML[i:i + 900] and "/finmind/i.test(" in HTML[i:i + 900]
    ov = dashboard_part("41b-overview-daily.js")
    assert "sentiment" not in ov and "}上市成交 <b>" in ov          # 成交金額寫明只含上市
    assert "source==='finmind'?'，證交所數字經 FinMind 轉載':''" in HTML          # 市場環境的融資一格


def test_breadcrumbs_match_sidebar_groups_and_rail_fade():
    """設計觀察員 #30／#25：麵包屑分組與選單一致（12/28 左側選單改成頂列＋「更多」面板，不再有側欄淡出）。"""
    import re
    panel = dashboard_part("17-body-pages.html")
    panel = panel[panel.index('id="side"'):]
    panel = panel[:panel.index("</nav>")] if "</nav>" in panel else panel
    meta = dict(re.findall(r'"(\w+)": ?\["([^"]+)"', HTML[HTML.index("const PAGE_META={"):].split("\n", 1)[0]))
    meta.update(re.findall(r'"(\w+)": ?\["([^"]+)"', HTML[HTML.index("Object.assign(PAGE_META,{"):].split("\n", 1)[0]))      # 站主工具（只送給站主）
    n = 0
    for g, body in re.findall(r"<section[^>]*><h2>([^<]+)</h2>(.*?)</section>", panel, re.S):
        for k in re.findall(r'data-go="(\w+)"', body):
            if k == "overview":
                continue
            assert meta.get(k) == g, (k, meta.get(k), g)      # 12/30：每一頁的分類都要和選單同一組
            n += 1
    assert n >= 25, n


def test_accent_stripe_follows_card_corners():
    """設計觀察員 #16：重點卡頂部色條改 inset 陰影，不再是內縮 22px 的脫離直條。"""
    assert ".o-dark{background:var(--s1);color:var(--ink);box-shadow:inset 0 3px 0 var(--acc),var(--card-sh)" in HTML
    assert ".o-dark::before{content:'';position:absolute;left:22px" not in HTML


def test_pill_selects_have_no_inner_border():
    """設計觀察員 #15：膠囊裡的下拉選單不再被全域 .content select 規則加上第二圈框。"""
    assert ".content .r-sel select{border:0!important;background-color:transparent!important" in HTML


def test_desktop_top_bar_does_not_repeat_page_title():
    """設計觀察員 #10：桌機（≥1024）有頁首大標時，頂列頁名隱藏（左區塊 12/28 隨新外框移除）；手機與無頁首的頁不受影響。"""
    assert ("@media(min-width:1024px){html[data-theme]:not(.force-mobile) body:has(#phd:not([hidden])) #page-title{display:none!important}}") in HTML


def test_kpi_value_hierarchy():
    """設計觀察員 #7：KPI 數字放大一級並不換行；卡片標題 16px。"""
    assert ".h8-v{font:600 clamp(22px,1.8vw,26px)/1.25 var(--sans);letter-spacing:-.02em;font-variant-numeric:tabular-nums;white-space:nowrap}" in HTML
    assert ".o-ch h2{margin:0;font:600 16px/22px var(--sans)}" in HTML


def test_watchlist_row_alert_icon_is_svg_and_keyboard_usable():
    """設計觀察員 #12：自選股列到價提醒鈕改線條鬧鐘圖示（與頂列一致），可用鍵盤觸發。"""
    assert ')">🔔</span>' not in HTML
    assert '<span class="mw-bell" role="button" tabindex="0" title="到價提醒" aria-label="到價提醒" onkeydown=' in HTML


def test_equity_curve_has_axis_ticks_and_dates():
    """設計觀察員 #11：資金曲線加上 Y 軸刻度（上中下）與起訖日期，文字放 HTML 疊層不被拉伸。"""
    assert "const yt=[hi,(hi+lo)/2,lo].map(v=>v5F(v,(hi-lo)<10?1:0))" in HTML
    assert 'vector-effect="non-scaling-stroke"/></svg>${ax}</div>${dx}' in HTML


def test_radar_scatter_discloses_clamped_points_and_tick_not_clipped():
    """設計觀察員 #11：成長×估值地圖超出範圍的公司數寫在說明、滑過標示；手機最右刻度靠右。
    12/20 雷達改版：地圖改用 canvas 繪製（34a-radar.js f7MapDraw／f7Tip），同樣的規則換成對應寫法。"""
    assert "cl:r.yoy>150||r.yoy<-50||r.pe>45" in HTML
    assert "${p.cl?'<br><small>超出圖表範圍，畫在邊緣</small>':''}" in HTML
    assert "edg?'超出範圍：'+edg:''" in HTML
    assert "g.textAlign=X(v)>=R0-1?'right':'center'" in HTML


def test_signal_mini_chart_tags_are_html_and_spaced():
    """設計觀察員 #11：訊號卡 K 線的價位標籤放 HTML 疊層（不被拉伸），相鄰標籤至少錯開 16px。"""
    assert "if(tg[i].yy-tg[i-1].yy<16)tg[i].yy=tg[i-1].yy+16" in HTML
    assert 'aria-label="${v5E(s.name)} 近 ${N} 日 K 線與進出場價位">${svg}</svg>${tags}</div>' in HTML
    assert 'text-anchor="end" style="font:500 11px var(--mono);fill:${c}">${t} · ${v5F(v)}</text>' not in HTML


def test_watchlist_warn_uses_text_glyph():
    """設計觀察員 #12：自選股警示框不用彩色表情符號；12/28 起整站的圖示一律用文字或線條，連 ⚠ 也不用。"""
    assert "<b>警示中（${it.length} 檔）</b>" in HTML


def test_firstlook_p2_wording_1204():
    # 外行人首測 P2 #21／#25／#30：會員頁不出現裸資料集代號、到價提醒不用彩色表情、夏普值用詞一致
    assert "x9Kpi('Sharpe'" not in HTML and "['夏普值',w.sharpe" in HTML
    assert "今日已到 ✅" not in HTML and "今日已破 ⚠️" not in HTML
    assert "提醒價離${near}" in HTML
    assert "TWSE T86、BFI82U、MI_MARGN" not in HTML
    assert "證交所 T86（僅上市）" not in HTML
    src = app_source()
    assert "MI_5MINS_HIST（加權指數每日開高低收）" not in src


def test_firstlook_p2_28_no_recent_chips_beside_title():
    # 首測 #28：個股標題旁的「最近查詢」膠囊像相關標籤，與上方最近查詢列重複 → 移除
    assert '<div class="r-recent">' not in HTML


def test_firstlook_p2_26_short_mobile_title():
    assert "window.innerWidth<=640&&({method:'方法論與風險'})[id]" in HTML
