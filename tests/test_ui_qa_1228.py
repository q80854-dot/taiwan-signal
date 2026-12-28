"""2026-12-28 上線前逐頁找錯：把找到並修好的畫面問題守住（樣式與程式原文；版面實測在 ui_qa_page_1228.py）。"""
import re

import assets
import research_access
from tests._appsrc import dashboard_part

SRC = open(assets.SRC, encoding="utf-8").read()


def test_member_market_has_no_vix_based_score():
    m = {"index": {}, "sentiment_score": 61, "sentiment_zh": "偏多", "sentiment_missing": [], "vix": {"value": 18}}
    out = research_access.strip_market(m)
    assert out["sentiment_hidden"] is True and not {"sentiment_score", "sentiment_zh", "sentiment_missing"} & set(out)
    assert m["sentiment_score"] == 61                       # 不可改到站主共用的那一份
    assert "sentiment_hidden" not in research_access.strip_market({"index": {}})


def test_fullscreen_uses_one_history_entry():
    js = dashboard_part("35a-x.js")
    assert "history.pushState({p:'instrument',fs:1}" in js and "v5Fs(false,1)" in js


def test_funds_do_not_show_company_fields():
    js = dashboard_part("35b-x.js")
    assert "fund?'基金概況':'公司概況'" in js and "fm.is_fund||_v5IsFund()" in js


def test_no_financial_data_is_one_line_not_a_page_of_blanks():
    assert "季報、資產負債與現金流量" in dashboard_part("35b-x.js")


def test_landing_faq_keeps_its_own_colour_in_dark_theme():
    assert not re.search(r"html\[data-theme=dark\] summary\{", SRC) and ":not(#login-wall *)>summary" in SRC


def test_position_marker_cannot_leave_the_bar():
    js = dashboard_part("33-x.js")
    assert js.count("Math.max(0,Math.min(100,p.") >= 2
