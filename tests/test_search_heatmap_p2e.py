"""美編 P2-E 收尾（brief §8.4 B07/B08）：熱圖圖例/缺值＋搜尋導覽功能頁分組。

- B07 熱圖：12/28 起類股熱度只在總覽（41b）與市場總覽（34f）各畫一次，排行榜頁看不到的舊熱圖已移除。
- B08 搜尋：全域搜尋加「功能頁」分組，站主專屬頁依 is-owner 過濾；Ctrl+K 快捷鍵不衝突
  （preventDefault）；既有側欄入口保留。
"""
import os


def _dash():
    p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "templates", "dashboard.html")
    return open(p, encoding="utf-8").read()


def test_b08_search_function_pages_grouped():
    s = _dash()
    assert "GS_PAGES" in s and "function gsPages" in s and "function gsGo" in s
    assert "gs-grp" in s and "功能頁" in s and "股票" in s        # 分組標頭
    assert "classList.contains('is-owner')" in s                  # 站主頁過濾
    assert "找不到「" in s and "可以輸入代號" in s                 # 空狀態：白話說明怎麼搜（2026-12-02 改寫）


def test_b08_ctrlk_shortcut_no_conflict():
    s = _dash()
    i = s.index("e.key.toLowerCase()==='k'")
    assert "preventDefault" in s[i - 80:i + 80]                   # Ctrl/Cmd+K 攔截、不與瀏覽器衝突
