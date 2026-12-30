"""12/28 使用說明「數字怎麼算」：說明要和程式實際的算法一致，改了算法這裡會擋下來。"""
import re

import chip_ranks
import config
import fin_history as fh
import price_ranks
from tests._appsrc import dashboard_part

HTML = dashboard_part("20a-body-guide.html")
SEC = HTML[HTML.index('id="guide-calc"'):HTML.index('id="guide-faq"')]
ROWS = {t: (b, s or "") for t, b, s in re.findall(r"<dt>(.*?)</dt><dd><b>(.*?)</b>(?:<span>(.*?)</span>)?</dd>", SEC)}


def test_windows_and_limits_match_the_code():
    assert price_ranks.RET == (5, 20, 60) and "5／20／60 日漲跌（排行榜）" in ROWS
    assert price_ranks.HL == 60 and "前 60 個交易日" in ROWS["創 60 日新高、新低"][0]
    assert price_ranks.VOL == 20 and "前 20 個交易日" in ROWS["量比（排行榜）、成交量比平常"][0]
    assert "vol[-6:-1]) / 5" in open("members.py", encoding="utf-8").read() and "再往前 5 個交易日" in ROWS["量比 5 日（自選股、加權指數）"][0]
    assert config.YIELD_ANOMALY_PCT == 15 and "超過 15%" in ROWS["殖利率"][1]
    assert chip_ranks.MARGIN_KIND and "前一個交易日餘額" in ROWS["融資增減"][0]


def test_statement_formulas_match_the_code():
    q = lambda rev, gross, eps, np_: {"revenue": rev, "gross": gross, "op": gross / 2, "net": np_, "net_parent": np_, "eps": eps, "equity_parent": 1000.0, "liabilities": 400.0, "assets": 1600.0}
    v = fh.quarter_view({"2025Q3": q(300., 90., 3., 60.), "2025Q4": q(400., 140., 5., 100.), "2026Q1": q(100., 20., 1., 20.), "2026Q2": q(200., 50., 2., 40.), "2026Q3": q(300., 99., 4., 80.)})
    x = v["quarters"][-1]
    assert abs(x["gm"] - 49) < .01 and abs(x["gm_ytd"] - 33) < .01                          # 單季＝累計相減；累計＝年初到這一季
    assert abs(v["years"][0]["gm"] - 35) < .01 and v["years"][0]["year"] == 2025             # 全年＝第 4 季累計
    assert v["eps_ttm"] == {"to": "2026Q3", "value": 6.0}                                    # 4 ＋ 5 − 3
    assert abs(x["roe_ytd"] - 8) < .01 and abs(x["debt"] - 25) < .01                         # 沒有換算成一年
    assert ROWS["每股盈餘（近四季）"][0] == "今年累計 ＋ 去年全年 − 去年同期累計" and "沒有換算成一年" in ROWS["股東權益報酬率"][1]


def test_two_volume_ratios_are_not_labelled_the_same():
    w, o = dashboard_part("37d-watchlist-table.js"), dashboard_part("41-overview.js")
    assert "['vol_ratio','量比 5 日'," in w and o.count("'前一日量比 5 日':'量比 5 日'") >= 2
    assert len(ROWS) == SEC.count("<dt>") >= 30 and not re.search(r"容易拉回|勝率|必漲|建議買", SEC)
    assert "越容易拉回" not in HTML
