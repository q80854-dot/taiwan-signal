"""美編 P3-A（brief §4 動態規格）：動態精修基礎層。

- 動態 token（時長）定義於 ts-tokens；全部動態包在 prefers-reduced-motion:no-preference，
  且整站已有全域 reduce kill（*{animation:none;transition:none}）→ reduce-motion 一律無動作。
- CTA 按壓回饋（translateY 1px、hit area 不縮小）；互動卡 hover opt-in（.ts-hover，hover:hover 守門）；
  行情更新 flash keyframes（備 P3-B，僅確有新值時加類）。
- 禁止清單合規：無連續 requestAnimationFrame（唯一 rAF 為一次性 layout 修正）。
"""
import os
import re


def _dash():
    p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "templates", "dashboard.html")
    return open(p, encoding="utf-8").read()


def test_motion_tokens_defined():
    s = _dash()
    for t in ["--mo-press:", "--mo-hover:", "--mo-tab:", "--mo-flash:500ms", "--mo-ease:"]:
        assert t in s, t


def test_global_reduce_motion_kill_present():
    s = _dash()
    # 全域 reduce-motion 關閉開關（整站尊重）
    assert re.search(r"@media\(prefers-reduced-motion:reduce\)\{\*\{animation:none!important;transition:none!important\}\}", s)


def test_cta_press_no_hit_area_shrink():
    s = _dash()
    # 取實際 CSS 規則（: active 起到該規則收尾），不含註解
    i = s.index("html[data-theme] .btn:active")
    rule = s[i:s.index("}", i) + 1]
    assert "translateY(1px)" in rule and "transition:transform" in rule
    assert "padding" not in rule and "width" not in rule and "height" not in rule   # 只 translate，不縮 hit area


def test_interactive_card_hover_opt_in_and_guarded():
    s = _dash()
    assert ".ts-hover" in s and "hover:hover" in s              # 僅 opt-in＋hover 裝置守門（觸控不依賴）
    i = s.index(".ts-hover:hover")
    assert "translateY(-2px)" in s[i:i + 60]


def test_quote_flash_keyframes_ready_under_no_preference():
    s = _dash()
    # flash 動態在 no-preference 區塊內（reduce-motion 時不觸發）
    mo = s.index("prefers-reduced-motion:no-preference)", s.index("P3-A 動態精修"))
    blk = s[mo:mo + 1200]
    assert "ts-flash-up" in blk and "ts-flash-down" in blk
    assert "var(--c-up-soft)" in blk and "var(--c-down-soft)" in blk


def test_only_oneshot_raf():
    s = _dash()
    # 禁止清單：不得有連續 rAF 迴圈——全檔 requestAnimationFrame 僅 1 處且為一次性 layout 修正
    # 2026-12-02：另允許裝置自適應的「一次性重算節流」（resize／轉向時合併成下一幀重算一次，不會自我重排程）
    # 2026-12-03：K 線拖曳／Ctrl＋滾輪各一處「合併到下一幀重畫一次」，旗標歸零後不會自我重排程
    # 2026-12-06：個股研究文字防遮擋掃描，新增節點時合併到下一幀掃一次（pend 歸零後不自我重排程）
    # 2026-12-06：表格左右捲動提示（.x-sc）同步，多次觸發合併到下一幀算一次（_x9ScQ 歸零後不自我重排程）
    # 2026-12-20：基本面雷達地圖（canvas）尺寸／主題改變時合併到下一幀重畫一次（回呼只畫圖，不自我重排程）
    # 2026-12-28：新外框兩處——頂列在內容捲動時合併到下一幀判斷一次、總覽走勢圖滑動讀值合併到下一幀，都不自我重排程
    assert s.count("requestAnimationFrame") == 9
    assert "if(!r)r=requestAnimationFrame(()=>{r=0;nvTop();});" in s
    n = s.index("if(!raf)raf=requestAnimationFrame(()=>{raf=0;let i=0")
    assert "requestAnimationFrame" not in s[n + 30:s.index("const hide=", n)]
    j = s.index("raf=requestAnimationFrame(()=>{f7MapDraw();")
    assert "requestAnimationFrame" not in s[j + 20:s.index("});", j)]   # 回呼內沒有再排程
    k = s.index("_x9ScQ=requestAnimationFrame(()=>{_x9ScQ=0;x9ScSync();});")
    f = s.index("function x9ScSync()")
    assert "x9ScQ" not in s[f:s.index("var _x9ScQ", f)]             # 同步函式本身不會再排程
    assert "if(add&&!pend)pend=requestAnimationFrame(()=>{pend=0;scan(mroot);});" in s
    assert "if(!raf)raf=requestAnimationFrame(()=>{raf=0;v5Chart();});" in s
    assert "if(!wr)wr=requestAnimationFrame(()=>{wr=0;" in s
    i = s.index("function sched(){if(q)return;q=requestAnimationFrame(function(){q=0;geo();")
    assert "sched()" not in s[i + 60:i + 200]                       # 回呼內不會再呼叫自己（不是迴圈）
