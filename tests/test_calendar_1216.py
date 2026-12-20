"""2026-12-16 財經日曆修正：正確性（官方規則查證後）與資料來源。

- 期交所：月契約＝交割月份第三個週三、週三／週五到期週選擇權；最後交易日遇休市順延至次一營業日
- 月營收：每月 10 日前（證交法第 36 條），期限末日遇假日順延；金管會公告延長者依公告（116 年 1 月營收延至 2/15）
- FOMC：2027 年日程（聯準會官網）、美東 14:00 公布＝台北隔天 02:00／03:00
- 台灣央行理監事會 2026 年日程（央行新聞稿）
- 週次改 ISO（12/14 那週是第 51 週）
- /api/calendar 附台股休市日（官方休市表＋靜態清單）與美股例行休市日
"""
import json
import pathlib
import re
import shutil
import subprocess

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SRC = (ROOT / "templates" / "dashboard" / "34-radar-market.js").read_text(encoding="utf-8")


def _cal_js():
    head = "\n".join(l for l in SRC.splitlines()[:10] if l.startswith(("const x7Wk", "const x7Today", "const x7Add")))
    a = SRC.index("// 聯準會官網 FOMC 行事曆")
    b = SRC.index("// 美國重要指標一句話說明")
    return head + "\n" + SRC[a:b]


def _events(holidays, now_utc="2026-12-16T09:37:00Z", us=None):
    if not shutil.which("node"):
        pytest.skip("no node")
    cal = {"ex": {"items": []}, "holidays": {"dates": holidays, "names": {}, "us_dates": us or []}}
    js = (f"Date.now=()=>Date.parse({json.dumps(now_utc)});const v5F=(v,d)=>Number(v).toFixed(d);"
          + _cal_js()
          + f";var _x7={{c:{{ec:null,cal:{json.dumps(cal)},s:null,wl:new Set()}}}};"
          "console.log(JSON.stringify({ev:c7Events(),wk:['2026-12-14','2027-01-04','2027-01-01'].map(c16Wk)}))")
    r = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


HOL = ["2026-12-25", "2027-01-01", "2027-02-02", "2027-02-03", "2027-02-04", "2027-02-05",
       "2027-02-08", "2027-02-09", "2027-02-10", "2027-03-01"]


def _find(evs, pred):
    return [e for e in evs if pred(e)]


def test_friday_weekly_option_shifts_after_holiday():
    evs = _events(HOL)["ev"]
    fri = _find(evs, lambda e: e["cc"] == "TXO" and "週五" in e["t"])
    dates = {e["date"] for e in fri}
    assert "2026-12-25" not in dates and "2026-12-28" in dates          # 行憲紀念日休市 → 順延到週一
    e = next(e for e in fri if e["date"] == "2026-12-28")
    assert "原訂 12/25 休市，順延至 12/28" in e["note"]
    assert "2026-12-18" in dates and "2027-01-08" in dates               # 一般週五照常


def test_wednesday_weekly_skips_monthly_third_wednesday():
    evs = _events(HOL)["ev"]
    wed = {e["date"] for e in evs if e["cc"] == "TXO" and "週三" in e["t"]}
    assert "2026-12-16" not in wed and "2026-12-23" in wed and "2026-12-30" in wed
    tx = {e["date"] for e in evs if e["cc"] == "TX"}
    assert {"2026-12-16", "2027-01-20", "2027-02-17"} <= tx            # 第三個週三
    assert all(e["time"] == "13:30" for e in evs if e["cat"] == "fut")


def test_monthly_settlement_holiday_shift():
    evs = _events(HOL + ["2027-01-20"])["ev"]                             # 假設第三個週三休市
    tx = next(e for e in evs if e["cc"] == "TX" and e["date"].startswith("2027-01"))
    assert tx["date"] == "2027-01-21" and "順延" in tx["note"]


def test_without_holiday_table_says_not_checked():
    evs = _events([])["ev"]
    tx = next(e for e in evs if e["cc"] == "TX" and e["date"] == "2026-12-16")
    assert "休市表暫時讀不到" in tx["note"]
    assert not _find(evs, lambda e: e["cat"] == "hol")


def test_revenue_deadline_shifts_and_fsc_extension():
    evs = _events(HOL)["ev"]
    rev = {e["date"]: e for e in evs if e["cat"] == "rev"}
    assert "2026-12-10" in rev and rev["2026-12-10"]["t"] == "11 月營收公布截止"
    assert "2027-01-11" in rev and "順延" in rev["2027-01-11"]["note"]   # 1/10 週日 → 1/11
    assert "2027-02-15" in rev and "金管會" in rev["2027-02-15"]["note"] # 116 年 1 月營收延長
    assert rev["2027-02-15"]["t"] == "1 月營收公布截止"


def test_fomc_2027_and_taipei_time():
    evs = _events(HOL)["ev"]
    fomc = {e["date"]: e for e in evs if e["t"] == "美國 FOMC 利率決議"}
    assert fomc["2027-01-28"]["time"] == "03:00"                          # 1/27 14:00 EST
    assert fomc["2027-03-18"]["time"] == "02:00"                          # 3/17 14:00 EDT
    assert "點陣圖" in fomc["2027-03-18"]["note"] and "點陣圖" not in fomc["2027-01-28"]["note"]
    assert not _find(evs, lambda e: "FOMC" in e["t"] and e["date"] == "2027-12-16")   # 2027 年沒有 12 月會議


def test_taiwan_central_bank_meeting():
    evs = _events(HOL)["ev"]
    cbc = next(e for e in evs if "理監事" in e["t"] and e["date"] == "2026-12-17")
    assert cbc["cat"] == "cb" and cbc["time"] == "14:00" and cbc["imp"] == 3


def test_holiday_events_and_iso_week():
    out = _events(HOL, us=["2026-12-25", "2027-01-18"])
    hol = _find(out["ev"], lambda e: e["cat"] == "hol")
    assert any(e["date"] == "2026-12-25" and e["cc"] == "TW" for e in hol)
    assert any(e["date"] == "2027-01-18" and e["cc"] == "US" for e in hol)
    assert out["wk"] == [51, 1, 53]


def test_past_event_without_actual_not_labelled_pending():
    a = SRC.index("const evH=e=>{")
    body = SRC[a:SRC.index("\n", SRC.index("return `<article", a))]
    assert "na=gone(e)?'尚未取得':'待公布'" in body


def test_api_calendar_includes_holidays(monkeypatch):
    import data_fetcher as df
    monkeypatch.setattr(df, "_fetch_official_holiday_set", lambda: None)
    out = df.tw_holiday_calendar()
    assert "2026-12-25" in out["dates"] and "2027-02-10" in out["dates"]
    assert out["source"]["2026"] == "static"
    assert "2026-12-25" in out["us_dates"] and "2027-01-18" in out["us_dates"]   # 聖誕節、馬丁路德金紀念日
    assert re.search(r'"holidays": hol', __import__("tests._appsrc", fromlist=["app_source"]).app_source())


# ── 審查修正（12/16 第 2 輪）──
def test_weekly_contracts_shifted_onto_same_day_are_merged():
    evs = _events(HOL)["ev"]
    feb11 = [e for e in evs if e["cc"] == "TXO" and e["date"] == "2027-02-11"]
    assert len(feb11) == 1 and "3 個" in feb11[0]["t"]                     # 2/3、2/5、2/10 春節休市都順延到 2/11
    assert "以期交所公告為準" in feb11[0]["note"] and "2/3、2/5、2/10" in feb11[0]["note"]


def test_revenue_card_reads_roc_period():
    # /api/calendar 的 revenue.expected_period 是民國格式（fundamentals.expected_revenue_period，如 11511）
    assert "/^\\d{5}$/.test(ep)?[+ep.slice(0,3)+1911,+ep.slice(3,5)]" in SRC


def test_cbc_meeting_not_gone_until_day_ends():
    assert "until:'23:59'" in SRC and "(e.until||e.time)<=hm" in SRC


def test_holiday_calendar_includes_previous_year(monkeypatch):
    import datetime as _dt
    import data_fetcher as df
    monkeypatch.setattr(df, "_fetch_official_holiday_set", lambda: None)
    out = df.tw_holiday_calendar(_dt.datetime(2027, 1, 5, 9, 0, tzinfo=_dt.timezone(_dt.timedelta(hours=8))))
    assert "2026-12-25" in out["dates"] and "2026" in out["source"]          # 一月時仍看得到去年 12/25
