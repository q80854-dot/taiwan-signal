"""A2 security_master 純邏輯單元測試（2026-11-17）。不碰正式資料、不連網。
用法：python tests/security_master_check.py（在 research/pipeline 下執行）。任何斷言失敗 → 非零結束碼。
檔名不以 _test.py 結尾，避免被網站 CI 的 pytest 收集。"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import security_master as sm
FAILS = []
def check(c, label):
    print(("PASS " if c else "FAIL ") + label); (None if c else FAILS.append(label))

E = lambda s, st, r, rt, rec=True, unp=False: {"start_date": s, "start_time": st, "resume_date": r, "resume_time": rt, "resume_recorded": rec, "date_unparsable": unp}
# 日期解析
check(sm.parse_date("115/11/13") == "2026-11-13" and sm.parse_date("89-12-21") == "2000-12-21" and sm.parse_date("2026-11-13") == "2026-11-13", "parse_date 民國／西元")
check(sm.parse_date("-") is None and sm.parse_date("115/02/30") is None and sm.parse_date("abc") is None, "parse_date 無效回 None")
check(sm.parse_time("8:00") == (8, 0) and sm.parse_time("-") is None, "parse_time")
check(sm.parse_date("1000929") == "2011-09-29" and sm.parse_date("20110929") == "2011-09-29", "parse_date 民國 7 碼 yyymmdd 與西元 8 碼")
check(sm.parse_time("80000") == (8, 0) and sm.parse_time("173000") == (17, 30) and sm.parse_time("999999") is None, "parse_time HMMSS／無效 999999")
check(sm.num_state("1,000") == "positive" and sm.num_state("0") == "zero" and sm.num_state("--") == "missing" and sm.num_state(None) == "missing", "成交量三態")
# a～f
ev = E("2026-01-05", (8, 0), "2026-01-07", (8, 0))
check(sm.day_relation(ev, "2026-01-04") == "none" and sm.day_relation(ev, "2026-01-08") == "none", "a 區間外 none")
check(sm.day_relation(E("2026-01-05", None, None, None, rec=False), "2026-03-01") == "end_unknown", "b 未記載復牌 end_unknown")
check(sm.day_relation(ev, "2026-01-06") == "on_date", "c 中間日 on_date")
check(sm.day_relation(E("2026-01-05", (10, 0), "2026-01-05", (11, 0)), "2026-01-05") == "on_date", "d 同日起復 on_date")
check(sm.day_relation(E("2026-01-05", (14, 0), "2026-01-07", (8, 0)), "2026-01-05") == "on_date_session_dependent", "e 收盤後開始 session_dependent")
check(sm.day_relation(E("2026-01-05", None, "2026-01-07", (8, 0)), "2026-01-05") == "on_date", "e 缺開始時刻 on_date")
check(sm.day_relation(ev, "2026-01-07") == "on_date_session_dependent", "f 開盤前復牌 session_dependent")
check(sm.day_relation(E("2026-01-05", (8, 0), "2026-01-07", None), "2026-01-07") == "on_date", "f 缺復牌時刻 on_date（Codex 第 4 輪例）")
check(sm.day_relation(E(None, None, "2026-01-07", None, unp=True), "2026-01-07") == "excluded_unparsable", "日期解析失敗退出逐日計算")
# 日狀態
check(sm.halt_status_for_day(["on_date_session_dependent"], False) == "halt_event_on_date", "session_dependent 保守視為 on_date")
check(sm.halt_status_for_day(["end_unknown", "on_date"], False) == "halt_event_on_date", "優先順序：on_date 高於 end_unknown")
check(sm.halt_status_for_day([], False) == "coverage_unknown" and sm.halt_status_for_day([], True) == "no_official_record_in_verified_scope", "無事件依涵蓋")
check(sm.halt_status_for_day([], True, unparsable_in_range=True) == "coverage_unknown", "解析失敗範圍內不得輸出無官方紀錄")
check(sm.halt_status_for_day(["on_date"], True) != "halted_full_day_confirmed", "時段未核對不輸出 full_day_confirmed")
# 事件連結
segs = {("tpex", "1111"): {"segment_id": "tpex:1111:obs1", "first_seen": "2010-01-04", "last_seen": "2015-01-05"},
        ("twse", "2222"): {"segment_id": "twse:2222:obs1", "first_seen": "2010-01-04", "last_seen": "2026-11-13"},
        ("tpex", "2222"): {"segment_id": "tpex:2222:obs1", "first_seen": "2008-01-02", "last_seen": "2009-12-31"}}
check(sm.link_event("tpex", "1111", segs, "2016-01-04") == ("tpex:1111:obs1", "after_last_seen"), "連結 after_last_seen")
check(sm.link_event("twse", "1111", segs, "2012-01-04") == (None, "no_segment"), "已知市場無區段 no_segment")
check(sm.link_event(None, "2222", segs, "2012-01-04") == (None, "link_conflict"), "供應商事件兩市場皆有 link_conflict")
check(sm.link_event(None, "1111", segs, "2012-01-04") == ("tpex:1111:obs1", "in_segment|market_inferred"), "供應商事件唯一市場 market_inferred")
# 涵蓋初始化
check(sm.coverage_init(False, 0) == "none" and sm.coverage_init(True, 0) == "zero_rows_unverified" and sm.coverage_init(True, 5) == "partial_or_unverified", "涵蓋初始化")
# 轉板無中間交易日
cal = ["2015-01-05", "2015-01-06", "2015-01-07"]
check(sm.transfer_gap(cal, "2015-01-05", "2015-01-06") is None, "轉板無中間交易日不產生區間")
check(sm.transfer_gap(cal, "2015-01-05", "2015-01-08") == ("2015-01-06", "2015-01-07"), "轉板中間區間")
# 停牌列配對（櫃買 2020 起分列）
rows = [{"code": "2718", "name": "x", "s_date_raw": "113/02/21", "s_time_raw": "8:00", "r_date_raw": "-", "r_time_raw": "-", "src": "a"},
        {"code": "2718", "name": "x", "s_date_raw": "-", "s_time_raw": "-", "r_date_raw": "113/02/22", "r_time_raw": "8:00", "src": "a"},
        {"code": "3333", "name": "y", "s_date_raw": "113/03/01", "s_time_raw": "8:00", "r_date_raw": "-", "r_time_raw": "-", "src": "a"},
        {"code": "4444", "name": "z", "s_date_raw": "-", "s_time_raw": "-", "r_date_raw": "113/03/02", "r_time_raw": "8:00", "src": "a"},
        {"code": "5555", "name": "w", "s_date_raw": "113/03/05", "s_time_raw": "9:00", "r_date_raw": "113/03/06", "r_time_raw": "8:00", "src": "b"}]
ev = {e["code"]: e for e in sm.pair_halt_rows(rows)}
check(ev["2718"]["resume_recorded"] and ev["2718"]["resume_date"] == "2024-02-22" and ev["2718"]["pairing"] == "paired_rows", "分列配對")
check(ev["3333"]["resume_recorded"] is False, "只有停牌列 → 未記載復牌")
check(ev["4444"]["date_unparsable"] and ev["4444"]["pairing"] == "resume_row_without_start", "只有復牌列 → 起點無法解析")
check(ev["5555"]["resume_recorded"] and not ev["5555"]["date_unparsable"], "同列起復")
# 第 2 次實作（Codex 實作審查第 1 輪）：配對歧義、日期先後、重複列、事件市場
R = lambda c, sd, rd, src="x", cat="": {"code": c, "name": c, "category": cat, "s_date_raw": sd, "s_time_raw": "8:00" if sd != "-" else "-",
                                         "r_date_raw": rd, "r_time_raw": "8:00" if rd != "-" else "-", "src": src}
ev = sm.pair_halt_rows([R("7777", "113/01/02", "-"), R("7777", "113/01/05", "-"), R("7777", "-", "113/01/08")])
check(any(e.get("pairing") == "resume_row_ambiguous" for e in ev) and sum(1 for e in ev if e.get("pairing") == "start_row" and not e["resume_recorded"]) == 2,
      "兩筆未結停牌遇一筆復牌 → 歧義不配對")
ev = sm.pair_halt_rows([R("8888", "113/03/10", "-"), R("8888", "-", "113/03/01")])
check(any(e.get("pairing") == "resume_row_without_start" for e in ev), "復牌日早於停牌日 → 不配對")
ev = sm.pair_halt_rows([R("9999", "113/03/10", "113/03/11"), R("9999", "113/03/10", "113/03/11")])
check(len(ev) == 1 and sm.pair_halt_rows.last_duplicates == 1, "完全相同列去重並計數")
ev = sm.pair_halt_rows([R("1234", "112/12/28", "-", "a"), R("1234", "-", "113/01/03", "b")])
check(ev[0]["pairing"] == "paired_rows" and ev[0]["resume_date"] == "2024-01-03", "跨年配對")
ev = sm.pair_halt_rows([R("6885", "112/12/21", "-", cat="興櫃－一般板"), R("6885", "-", "112/12/22", cat="上櫃股票")])
check(not any(e.get("pairing") == "paired_rows" for e in ev) and any(e.get("pairing") == "resume_row_without_start" and e["category_raw"] == "上櫃股票" for e in ev)
      and any(e.get("pairing") == "start_row" and e["category_raw"] == "興櫃－一般板" and not e["resume_recorded"] for e in ev), "跨類別（興櫃停牌、上櫃復牌）不配對")
ev = sm.pair_halt_rows([R("5555", "108/12/30", "-", cat=""), R("5555", "-", "109/01/02", cat="上櫃股票")])
check(not any(e.get("pairing") == "paired_rows" for e in ev), "空白類別對已知類別不配對")
ev = sm.pair_halt_rows([R("4444", "109/03/02", "-", cat="上櫃股票"), R("4444", "-", "109/03/03", cat="上櫃股票")])
check(ev[0]["pairing"] == "paired_rows" and sm.event_market_of("tpex", ev[0]["category_raw"]) == "tpex", "同類別可配對且事件市場正確")
check(sm.event_market_of("tpex", "興櫃－一般板") == "emerging" and sm.event_market_of("tpex", "上櫃股票") == "tpex"
      and sm.event_market_of("tpex", "") == "tpex_board_unknown" and sm.event_market_of("twse", "") == "twse", "事件市場區分來源機構與類別")
print("全部通過" if not FAILS else f"失敗 {len(FAILS)} 項：{FAILS}")
sys.exit(1 if FAILS else 0)
