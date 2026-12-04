"""LIVE15（第三階段審查）：文件漂移——方法論門檻與實際設定對齊。

實際 config：做多 min_score=65、做空 min_score=70。方法論原本只寫「65 分」未區分多/空，
且未連結現行設定版本。修正後須同時列出做多 65／做空 70，並指向設定頁（config_version）。
"""
import os
from config import (THRESH, SHORT_SIGNAL_THRESH, LONG_SIGNAL_THRESH, LONG_REQUIRE_WEEKLY_BULLISH,
                    ENABLE_SHORT_SIGNALS, LONG_BLOCK_IN_BEARISH_REGIME, LONG_BLOCK_WHEN_REGIME_MISSING)


def _dash():
    p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "templates", "dashboard.html")
    return open(p, encoding="utf-8").read()


def test_config_values_are_what_doc_states():
    assert THRESH.get("min_score") == 65
    assert SHORT_SIGNAL_THRESH.get("min_score") == 70


def test_methodology_distinguishes_long_short_and_links_version():
    """12/05 修正：會員看得到的方法論頁原本寫「做多 65 分、做空 ≥70 分」，但 11/12 起正式做多門檻是 75 分＋週線偏多、
    放空不發正式訊號（65 是影子觀察下限）。改成依正式設定值核對文字，設定改了文字沒跟上就會失敗。"""
    s = _dash()
    assert LONG_SIGNAL_THRESH["min_score"] == 75 and LONG_REQUIRE_WEEKLY_BULLISH and not ENABLE_SHORT_SIGNALS
    assert f"<b>做多</b>總分須達 {LONG_SIGNAL_THRESH['min_score']} 分且週線偏多" in s
    assert f"{THRESH['min_score']}～{LONG_SIGNAL_THRESH['min_score'] - 1} 分只記成觀察對照，不發訊號" in s
    assert "<b>做空</b>目前不發正式訊號" in s
    assert LONG_BLOCK_IN_BEARISH_REGIME and LONG_BLOCK_WHEN_REGIME_MISSING
    assert "大盤中期趨勢偏空、或趨勢資料不全時，不發新的做多訊號" in s
    assert "總分達 65 分" not in s and "大盤偏空時提高門檻" not in s
    assert "config_version" in s
    assert "歷史訊號依其產生當時的參數判讀" in s
