"""2026-12-26 手機操作與版面：個股網址、失敗重試、總覽順序、自選股一列一檔、訊號卡、公告清單。"""
import json
import re
import shutil
import subprocess

import pytest

from tests._appsrc import dashboard_part

needs_node = pytest.mark.skipif(not shutil.which("node"), reason="需要 node")


def _node(code):
    r = subprocess.run(["node", "-e", code], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_instrument_hash_only_accepts_safe_codes():
    s = dashboard_part("38-misc-fundamentals.js")
    i = s.index("INST_CODE=")
    rx = s[i + len("INST_CODE="):]
    rx = rx[:rx.index("/", 1) + 1]
    if not shutil.which("node"):
        pytest.skip("需要 node")
    got = _node(f"const r={rx};console.log(JSON.stringify(['2330','00878','00632R','../x','<b>','2330\\n','',\"1');alert(1)//\"].map(x=>r.test(x))))")
    assert got == [True, True, True, False, False, False, False, False]


@needs_node
def test_stale_note_prints_quote_time_in_taipei():
    s = dashboard_part("35-research-v5.js")
    line = next(x for x in s.split("\n") if x.startswith("const staleAt="))
    got = _node(line + "console.log(JSON.stringify([staleAt(1798093800),staleAt('12/24 13:30'),staleAt(null)]))")
    assert got[0] == "12/24 14:30" and got[1] == "12/24 13:30" and got[2] == ""


def test_failures_offer_retry():
    assert "failBox(" in dashboard_part("32-research.js")
    assert "failBox(" in dashboard_part("37-members-watchlist.js")
    assert "重試" in dashboard_part("34-radar-market.js")
    assert "_srv" in dashboard_part("31-search.js") and "_srv" in dashboard_part("32-research.js")


def test_overview_mobile_order_targets_existing_cards():
    """12/27：手機順序＝一句話、大盤圖、脈動、（站主：待辦、訊號、持倉）、自選股、誰在動、日曆；排序規則不指到不存在的卡片。"""
    css, body = dashboard_part("15g-style-uiux.html"), dashboard_part("17-body-pages.html")
    ids = set(re.findall(r"#(v4o-[a-z-]+|v9p)\{order:", css + dashboard_part("15j-style-market-overview.html")))
    assert ids, "手機排序規則不見了"
    for cid in ids | {"v4o-top", "v4o-tr-card", "v4o-mv-card", "v9p", "v4o-attn-card", "v4o-nt-card", "v4o-wl-card"}:
        assert body.count(f'id="{cid}"') == 1, cid


def test_watchlist_card_has_volume_once_and_bell_in_expanded_area():
    s = dashboard_part("37-members-watchlist.js")
    assert s.count("${cardSub(r)}") == 1                                       # 12/28：手機和桌機同一張表，次要資訊只出現一次
    assert 'aria-label="到價提醒"' in s and "mwAlertOpen(" in dashboard_part("41-overview.js").split("function wlxDetail(r){")[1].split("function wlxFlagTags")[0]   # 展開區也能設提醒


def test_signal_card_first_and_numbers_from_same_variables():
    s = dashboard_part("33-signals-holdings.js")
    assert "(s?main+calc+s8SumCard()+fnC:s8SumCard()+fnC+main+calc)+recC+pfC" in s
    plan = s[s.index("const plan="):]
    plan = plan[:plan.index("\n")]
    # 和部位計算卡同一組變數；缺值顯示「—」，不補數字
    assert "v5F(px)" in plan and "v5F(stp)" in plan and "sh!=null?v5F(sh,0):'—'" in plan and "s.tp1?v5F(s.tp1):'—'" in plan
    assert s.index("<div data-plan></div>") < s.index("${s8K(s,")


def test_contribution_list_can_be_expanded():
    s = dashboard_part("43-index-contrib.js")
    assert "_ic.full=true;icDrawList()" in s and "顯示全部 ${rows.length} 檔" in s


def test_news_page_is_a_clickable_list():
    html, js = dashboard_part("17a-body-pages-tools.html"), dashboard_part("40-diagnostics.js")
    assert 'id="news-filter"' in html and 'id="news-list"' in html
    assert "news-list" in js


def test_mobile_kline_tools_collapsed_and_tabbar_has_instrument():
    js, body = dashboard_part("35a-research-v5-chart.js"), dashboard_part("17-body-pages.html")
    # 12/27：手機、桌機同一套：上面一列（週期、指標、畫線、設定），區間與縮放在圖的下面，其他工具收進設定
    assert "const ctl=v5Tl('per',KL_PER,per)+(_nar?''" in js and "getElementById('v5-foot')" in js
    assert "kl-more" not in js
    vo = dashboard_part("35f-kline-view.js")
    assert "klvRpOn()" in vo and "v5LayOpen()" in vo and "v5CmpSet(this.value)" in vo and "klvGoto(this.value)" in vo
    i = body.index('id="tabbar"')
    bar = body[i:body.index("</nav>", i)]
    assert [p.split('"')[0] for p in bar.split('data-p="')[1:]] == ["overview", "watchlist", "instrument", "marketoverview", "more"]   # 12/28：今日訊號只有站主有，移到「更多」


def test_kline_legend_and_sticky_anchor_use_different_ids():
    """分頁列的定位點曾和 K 線數值列同名（v5-top），縮放 K 線時數值寫到分頁列上方。"""
    import re
    src = "".join(dashboard_part(f) for f in ("35-research-v5.js",))
    ids = re.findall(r'id="(v5-[a-z0-9-]+)"', src)
    dup = sorted({i for i in ids if ids.count(i) > 1})
    assert "v5-top" not in dup and "v5-stk0" in ids and "v5-stk0" not in dup, dup
    assert "getElementById('v5-stk0')" in src
