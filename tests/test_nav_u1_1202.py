"""2026-12-02 Codex 實作規劃 U1 [09]：主導覽可分享網址、上一頁／下一頁、焦點管理、漢堡選單為原生按鈕。
（實際瀏覽器行為已以 Playwright 驗證：深連結、返回／前進、Enter 換頁後焦點到標題、Esc 關閉並回焦。）"""
import os
import re

SRC = open(os.path.join(os.path.dirname(__file__), "..", "templates", "dashboard.html"), encoding="utf-8").read()


def test_hamburger_is_native_button_with_state():
    # 12/28：漢堡鈕改成頂列與手機底部列的「更多」，都是原生按鈕、帶展開狀態
    more = [t for t in re.findall(r"<button[^>]*>", SRC) if 'data-p="more"' in t]
    assert len(more) == 2
    for t in more:
        assert 'type="button"' in t and 'aria-expanded="false"' in t and 'aria-controls="side"' in t and 'onclick="toggleSide()"' in t, t
    assert "function _sideAria(open)" in SRC


def test_hash_routing_and_history():
    # 12/26：個股頁的網址多帶股票代號（12/27 個股比較頁帶 2～4 檔），其餘頁面照舊；上一頁／下一頁觸發的切換不再推一筆紀錄
    # 12/31：直接帶要去的那一檔與分頁，雷達帶條件；每格紀錄有編號，返回時還原捲動位置（行為見 flow_page_1231.py）
    assert "id==='compare'?cpHash():id==='radar'&&typeof f7Hash==='function'?f7Hash():'#'+id;" in SRC
    assert "if(!fromHist&&location.hash!==h)hsPush(h,id);" in SRC
    assert "window.addEventListener('popstate',e=>{" in SRC and "fromHash();hsBack(y);" in SRC
    assert "/^[a-z0-9]+$/.test(id)&&document.getElementById('page-'+id)" in SRC     # 只接受存在的頁面 id
    assert "location.pathname+location.hash" in SRC                                    # 登入回跳不吃掉頁面


def test_focus_and_escape():
    assert "t.focus({preventScroll:true})" in SRC and "e.key!=='Escape'" in SRC
