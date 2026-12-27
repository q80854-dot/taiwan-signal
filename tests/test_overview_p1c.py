"""美編 P1-C（VISUAL_DESIGN_PLAN P1-C／brief §4 總覽）：總覽重排＋今日狀態卡＋即時/日線分區時間。

- 12/27 起：上＝今天的盤、加權圖、誰在動；中＝脈動、待辦（#v4o-attn）、訊號、持倉；下＝自選股、日曆。
- 需處理定義重用持倉頁同一套（breached／cushion<3／stop_suggest），不另創門檻。
- 加權指數卡：即時主數值標「報價 HH:MM」、日線標「{日期} 收盤」；開高低昨收標明日線時點。
"""
import os
import re


def _dash():
    p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "templates", "dashboard.html")
    return open(p, encoding="utf-8").read()


def test_overview_answers_first_then_attention_then_lists():
    s = _dash()
    v4o = s[s.index('<div class="v4o" id="v4o">'):s.index('id="positioning-note"')]
    # 12/28 改版：先大盤（數字＋走勢圖）、類股熱力圖、法人，再來是與自己有關的（通知、待辦、訊號、持倉、自選股），最後帶盤個股與日曆
    order = [v4o.index(f'aria-label="{x}"') for x in
             ("加權指數", "類股", "三大法人與外資期貨", "與你有關", "通知", "今日狀態", "今日訊號", "持倉追蹤", "自選股", "今天誰在帶盤", "本週財經日曆")]
    assert order == sorted(order)
    assert v4o.count('id="v4o-sig"') == 1 and v4o.count('id="v4o-pos"') == 1   # 卡片只搬家、不重複


def test_attention_reuses_positions_page_definitions():
    s = _dash()
    i = s.index("function v4oAttn")
    blk = s[i:i + 3000]
    assert "p.breached" in blk and "待盤後結算確認" in blk
    assert "p.cushion_pct!=null&&p.cushion_pct<3" in blk          # 與持倉頁同一門檻
    assert "stop_suggest" in blk
    assert "未取得" in blk and "載入中" in blk                      # 缺資料誠實呈現
    assert "已是最新" in blk and "尚未更新" in blk                  # 資料可信狀態


def test_index_card_separates_live_vs_daily_asof():
    s = _dash()
    i = s.index("const ixLive=ix.price!=null")
    blk = s[i:i + 600]
    assert "報價 '+(toTaipeiHM(mo.fetched_at)" in blk              # 即時→報價 HH:MM
    assert "收盤'" in blk                                          # 日線→{日期} 收盤
    # 2026-12-02（第三方審查）：主數值、漲跌、昨收統一為同一交易日；註解改白話（不再出現工程用語）
    assert "開高低、成交、量比為 ${dt} 官方日線" in s and "上方主數值是較新的即時報價" in s
