"""2026-12-02 Codex 實作規劃 U1 [09]：主導覽可分享網址、上一頁／下一頁、焦點管理、漢堡選單為原生按鈕。
（實際瀏覽器行為已以 Playwright 驗證：深連結、返回／前進、Enter 換頁後焦點到標題、Esc 關閉並回焦。）"""
import os

SRC = open(os.path.join(os.path.dirname(__file__), "..", "templates", "dashboard.html"), encoding="utf-8").read()


def test_hamburger_is_native_button_with_state():
    assert '<button type="button" class="hamburger" id="hamburger"' in SRC
    assert 'aria-expanded="false" aria-controls="side"' in SRC
    assert 'data-p="more" onclick="toggleSide()" aria-label="更多" aria-expanded="false" aria-controls="side"' in SRC
    assert "function _sideAria(open)" in SRC


def test_hash_routing_and_history():
    # 12/26：個股頁的網址多帶股票代號（12/27 個股比較頁帶 2～4 檔），其餘頁面照舊；上一頁／下一頁觸發的切換不再推一筆紀錄
    assert "const h=id==='instrument'?instHashOf(instShown()):id==='compare'?cpHash():'#'+id;" in SRC
    assert "if(!fromHist&&location.hash!==h)history.pushState({p:id},'',h);" in SRC
    assert "window.addEventListener('popstate',fromHash)" in SRC
    assert "/^[a-z0-9]+$/.test(id)&&document.getElementById('page-'+id)" in SRC     # 只接受存在的頁面 id
    assert "location.pathname+location.hash" in SRC                                    # 登入回跳不吃掉頁面


def test_focus_and_escape():
    assert "t.focus({preventScroll:true})" in SRC and "e.key!=='Escape'" in SRC
