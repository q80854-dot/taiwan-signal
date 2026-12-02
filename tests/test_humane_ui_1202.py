"""2026-12-02 符合人性的操作（Codex device_human B1／B3／B4）：
B1 背景每 30 秒更新時，若使用者正在打字、選取文字、捲動或開著選單，延後套用（最多 60 秒），重畫前後保留捲動位置。
B3 連線失敗不再每 30 秒跳英文錯誤，改一條固定白話提示＋畫面資料時間＋「立即重試」，恢復網路自動重抓。
B4 「立即掃描」防連點，依伺服器回應判斷成功與否。
"""
import os
import re


def _dash():
    p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "templates", "dashboard.html")
    return open(p, encoding="utf-8").read()


def _fn(s, name):
    i = s.index(name)
    return s[i:s.index("\n}\n", i) + 3]


def test_b1_defer_refresh_while_user_busy():
    s = _dash()
    busy = _fn(s, "function userBusy(){")
    for k in ("'typing'", "'selecting'", "'scrolling'", "'menu'"):
        assert k in busy, k
    assert "a.id!=='gs-in'||a.value" in busy           # 空白的搜尋框不算正在打字（不然永遠不更新）
    fs = _fn(s, "async function fetchState(){")
    assert "_ui.rendered&&userBusy()" in fs and "_applyState(_state)" in fs
    fl = _fn(s, "function _flushPending(){")
    assert "60000" in fl                                # 最多延後 60 秒，不會永遠不更新


def test_b1_scroll_position_preserved():
    s = _dash()
    ap = _fn(s, "function _applyState(d){")
    assert "scrollTop" in ap and "window.scrollTo(0,wy)" in ap and "renderAll(d)" in ap


def test_b3_plain_network_banner_not_english_toast():
    s = _dash()
    fs = _fn(s, "async function fetchState(){")
    assert "netWarn(true)" in fs and "toast(" not in fs   # 不再每 30 秒跳 toast
    assert "25000" in fs                                  # 請求逾時，不會永遠卡住
    assert "const my=++_ui.seq" in fs and "if(my!==_ui.seq)return;" in fs   # 慢回來的舊請求不覆蓋新畫面
    nw = _fn(s, "function netWarn(on){")
    assert "_ui.shownAt" in nw                            # 顯示的是畫面實際套用資料的時間
    assert "目前沒有網路連線" in nw and "暫時連不上伺服器" in nw and "立即重試" in nw and "台北" in nw
    assert "window.addEventListener('online'" in s


def test_b4_force_scan_debounce_and_real_result():
    s = _dash()
    fs = _fn(s, "async function forceScan(){")
    assert "if(_forceScanBusy)return" in fs and "if(!r.ok)" in fs and "'X-TS':'1'" in fs
    assert re.search(r"只有站主可以啟動掃描", fs)
