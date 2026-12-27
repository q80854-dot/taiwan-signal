"""美編 P2-B（brief §8.4 B09）：更新不打擾。

- B09：自選股 60 秒自動更新——使用者聚焦清單內排序選單/按鈕/輸入（搜尋框除外）或
  選取文字時跳過本輪重畫；頁尾顯示最後成功更新時間；搜尋框焦點/游標還原（既有）。
"""
import os


def _dash():
    p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "templates", "dashboard.html")
    return open(p, encoding="utf-8").read()


def test_b09_refresh_not_disturbing():
    s = _dash()
    i = s.index("P2-B B09（更新不打擾）")
    blk = s[i:i + 700]
    assert "document.activeElement" in blk and "SELECT|BUTTON|INPUT" in blk
    assert "getSelection" in blk and "isCollapsed" in blk      # 選取文字時不打斷
    assert "ae.id!=='mw-in'" in blk                             # 搜尋框另有焦點還原、照常更新


def test_b09_last_success_time_visible():
    s = _dash()
    assert "_mw.at=new Date()" in s
    assert "最後成功更新" in s
