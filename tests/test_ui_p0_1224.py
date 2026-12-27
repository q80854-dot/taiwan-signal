"""2026-12-24 介面 P0（依 docs/design/COMMERCIAL_GAP_1224.md）：只改呈現，不動評分方法與策略。"""
import json
import os
import shutil
import subprocess

import pytest

from tests._appsrc import dashboard_part

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
needs_node = pytest.mark.skipif(not shutil.which("node"), reason="需要 node")


def _node(code):
    r = subprocess.run(["node", "-e", code], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def _fn(src, name):
    i = src.index("function " + name + "(")
    j = src.index("\n}", i)
    return src[i:j + 2]


# P0-1 區間按鈕帶報酬率
def test_range_buttons_show_period_return_from_same_bars():
    s = dashboard_part("35a-research-v5-chart.js")
    assert "const _rgRet=n=>" in s and "all[L-1-n]" in s and "b>0" in s     # 同一份 K 線、基準為 0 不算
    assert "btn(rgCur===n,rgCur===n&&!_nar?_rgLab(n,t):t," in s              # 12/27：只在選到的區間印漲跌（手機不印），畫面不擠
    css = dashboard_part("15-style-v4.html")
    assert ".r-tl button .rg-r{" in css and ".r-tl button.on .rg-r{color:inherit" in css


# P0-2 頁首評分
@needs_node
def test_header_score_html_and_missing_parts():
    s = dashboard_part("35b-research-v5-data.js")
    code = "const v5E=x=>String(x);" + _fn(s, "v5HdScore") + (
        "process.stdout.write(JSON.stringify([v5HdScore({tot:53,lab:'中性',tech:36,chip:null,fund:82}),"
        "v5HdScore({tot:null}),v5HdScore(null)]));")
    a, b, c = _node(code)
    assert "<strong>53</strong>" in a and "中性" in a and "<em>—</em>" in a and "width:0%" in a
    assert "<em>36</em>" in a and "<em>82</em>" in a and "width:82%" in a
    assert b == "" and c == ""
    assert 'class="r-hsc" id="v5-hd-score"' in s


# P0-3 不會被讀成日期
def test_freshness_wording_not_date_like():
    for part in ("38-misc-fundamentals.js", "42-today-history.js"):
        t = dashboard_part(part)
        assert "項中 ${ok} 項已更新" in t, part
        assert "到齊`" not in t, part


# P0-4 未讀數只算非系統類
@needs_node
def test_unread_excludes_system_only():
    s = dashboard_part("39-learning-positions.js")
    code = ("let _events=[{ts:'3',kind:'system'},{ts:'3',kind:'market'},{ts:'3'},{ts:'1',kind:'watch'}];"
            + "let me=null;const evMine=e=>!!me&&/^(news|watch|revenue)$/.test(e&&e.kind||'');" + _fn(s, "evIsSys") + _fn(s, "evUnreadMkt")
            + "process.stdout.write(JSON.stringify([evUnreadMkt('2'),evUnreadMkt('0')]));")
    assert _node(code) == [2, 3]          # 沒有分類的照算；只排除明確的 system
    assert "/^(news|watch|revenue)$/.test(e&&e.kind||'')" in dashboard_part("37e-my-feed.js")   # 12/28：登入後自選股的消息算在「與我相關」，這裡不重複算
    assert _node(code.replace("let me=null", "let me={}")) == [2, 2]
    assert "const n=evUnreadMkt(seen);" in s
    assert "unread=evUnreadMkt(seen)" in dashboard_part("42-today-history.js")
    assert "unread=evUnreadMkt(seen)" in dashboard_part("33-signals-holdings.js")


# P0-5 對帳狀態中性
def test_index_contrib_gaps_label_is_neutral():
    s = dashboard_part("43-index-contrib.js")
    assert "'資料來源不全'" not in s
    assert "對帳一致 · 缺 " in s and "d.warn_reason==='gaps'" in s


# 防詐提醒
def test_anti_fraud_notice_on_login_and_trading():
    lw = dashboard_part("37-members-watchlist.js")
    assert 'class="lp-safe" role="note"' in lw and "驗證碼" in lw and "165" in lw
    tr = open(os.path.join(ROOT, "templates", "trading.html"), encoding="utf-8").read()
    assert 'class="fraud" role="note"' in tr and "備援碼" in tr and "Telegram" in tr
