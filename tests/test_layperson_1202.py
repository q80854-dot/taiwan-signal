"""2026-12-02 外行人第一眼檢查：首頁零檔、風險試算語意、手機試看入口、狀態說法一致、市場觀察不給進場指令。"""
import os

import explain

SRC = open(os.path.join(os.path.dirname(__file__), "..", "templates", "dashboard.html"), encoding="utf-8").read()


def test_landing_zero_and_risk_semantics():
    assert "本次沒有符合全部條件的股票——寧可不發，也不硬湊" in SRC          # 0 檔不再顯示鎖頭與「登入查看」
    assert "試算：每筆交易最多虧多少" in SRC and "不是費用" in SRC          # 4,000 元不會被看成收費
    assert "#login-wall .lw-hero .lw-row .lw-btn+.lw-btn{display:inline-flex" in SRC   # 手機也保留「看今日訊號」


def test_status_wording_consistent():
    assert "今日正式訊號未完成" in SRC and "你的持倉與通知：沒有待辦" in SRC
    assert "_tfTxt" in SRC and "今日已定案：沒有符合條件的訊號" in SRC       # 訊號頁頁首與總覽同一結論
    assert "無資料≠正常" not in SRC                                        # 晦澀說法改白話


def test_market_observation_not_directive_without_signals():
    out = explain.daily_summary_text([], {"sentiment_score": 62, "market_status": "normal"}, {"scanned": 100})
    assert out["posture"].startswith("市場觀察：") and "不建議另外找股票進場" in out["posture"]
    assert "選強勢股" not in out["posture"]


def test_touch_targets_and_terms():
    assert '<style id="ux-layfix">' in SRC and ".x6-ctb{height:auto;min-height:44px}" in SRC
    assert 'class="wl-star"' in SRC and "aria-pressed" in SRC and "加入自選股" in SRC
    assert 'M6 16V11a6 6 0 1 1 12 0v5l2 2H4z' in SRC                          # 通知用鈴鐺
