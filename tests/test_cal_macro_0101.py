"""2027-01-01 站主核准的三個小功能：加入手機行事曆（.ics）、整週檢視、台美對照。畫面部分在 tests/cal_week_0101.py。"""
import json
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse

import pytest

import calendar_ics as ci
import calendar_store as cs
from tests.test_macro_ui_1227 import _e, _js
from tests.test_page_use_1229 import H, _as, cl  # noqa: F401

TPE = timezone(timedelta(hours=8))
NOW = datetime(2027, 1, 1, 12, 0, tzinfo=TPE)
SRC = {"name": "美國勞工統計局", "url": "https://www.bls.gov/schedule/"}


def ev(cat="macro", date="2027-01-13", title="CPI 年增率", id="us_cpi:2027-01-13", detail=None, src=None, **k):
    return cs.event(id, date, cat, title, src or SRC, detail, **{"country": "US", "imp": 3, **k})


def unfold(t):
    return t.replace("\r\n ", "")


def prop(t, k):
    return [x.split(":", 1)[1] for x in unfold(t).split("\r\n") if re.match(rf"{k}[;:]", x)]


# ── 檔案內容 ────────────────────────────────────────────────────────────
def test_timed_event_is_utc_and_says_the_end_is_a_placeholder():
    t = ci.ics(ev(time="21:30", period="12 月", prev=2.7, actual=None), "m30", NOW)
    assert prop(t, "DTSTART") == ["20270113T133000Z"] and prop(t, "DTEND") == ["20270113T140000Z"] and "官方只公布開始時刻" in unfold(t) and prop(t, "SUMMARY") == ["美國 CPI 年增率"]
    assert "TRIGGER:-PT30M" in t and "TRANSP:TRANSPARENT" in t and prop(t, "DTSTAMP") == ["20270101T040000Z"]
    assert "2.7" not in t, "前次值等統計數字不放進檔案"
    assert ci.ics(ev(date="2027-01-28", time="03:00", title="聯準會利率決議", cat="cb")).count("DTSTART:20270127T190000Z") == 1      # 台北凌晨＝前一天 UTC


def test_all_day_and_multi_day():
    t = ci.ics(ev("ex", "2027-01-05", "測試股甲 除息", "ex:1", {"cash": 2.5, "yield_pct": 1.81}, code="9901", country="TW"), "eve", NOW)
    assert "DTSTART;VALUE=DATE:20270105" in t and "DTEND;VALUE=DATE:20270106" in t and "TRIGGER:-PT4H" in t
    assert ci.info(ev("hol", "2027-02-04", "休市"), NOW)["alarms"][0][2] == "2027-02-03 20:00"
    assert prop(t, "SUMMARY") == ["測試股甲 除息（9901）"] and "2.5" not in t and "1.81" not in t
    t = ci.ics(ev("disp", "2026-12-28", "測試股丙 開始處置", "disp:1", {"from": "2026-12-28", "to": "2027-01-11"}, code="9903"), now=NOW)
    assert "DTSTART;VALUE=DATE:20261228" in t and "DTEND;VALUE=DATE:20270112" in t and "VALARM" not in t and prop(t, "SUMMARY") == ["測試股丙 處置期間（9903）"]
    t = ci.ics(ev("conf", "2027-01-20", "壞\ud800字", "c:1", {"end": "2027/01/22"}), now=NOW)
    assert ci._last(ev("conf", "2027-02-20", "測試", "c:2", {"end": "2027-02-30"})) == "2027-02-20", "不存在的日期也只算當天"
    assert "DTEND;VALUE=DATE:20270121" in t and "壞字" in t, "資料格式不對就當只有當天，不可以整個失敗"


def test_unknown_time_says_so_instead_of_guessing():
    e = ev("cb", "2027-03-18", "台灣央行利率決議", "tw_cbc:1", tz_note="會後公布", country="TW")
    t = unfold(ci.ics(e, now=NOW))
    assert "DTSTART;VALUE=DATE:20270318" in t and "官方沒有列出確切時刻" in t and "會後公布" in t
    e = ev(detail={"date_note": "暫定"}, time="21:30")
    assert "日期尚未定案" in ci.info(e, NOW)["hint"] and "日期尚未定案" in unfold(ci.ics(e, now=NOW)) and "STATUS:TENTATIVE" in ci.ics(e, now=NOW)
    assert "STATUS" not in ci.ics(ev(time="21:30"), now=NOW) and "METHOD" not in ci.ics(ev(time="21:30"), now=NOW)
    assert ci.span(ev(time="25:99"))["day"] is True, "時刻格式不對就當全天，不可以丟出錯誤"


def test_multi_day_with_a_time_keeps_the_official_start():
    e = ev("conf", "2027-01-05", "測試股乙 法說會", "conf:9", {"end": "2027-01-07"}, code="9902", country="TW", time="14:00")
    i = ci.info(e, NOW)
    assert i["day"] and i["to"] == "2027-01-07" and any("第一天 14:00 開始" in x for x in i["hint"]) and not any("每天" in x for x in i["hint"])


def test_reminders_that_already_passed_are_not_offered():
    K = lambda e, t: [a[0] for a in ci.info(e, datetime.strptime(t, "%Y-%m-%d %H:%M").replace(tzinfo=TPE))["alarms"]]
    a, b = ev(time="21:30"), ev("hol", "2027-01-13", "休市", country="TW")
    assert K(a, "2027-01-12 21:00") == ["m30", "at", "d1", "none"] and K(a, "2027-01-12 21:30") == ["m30", "at", "none"] and K(a, "2027-01-13 21:10") == ["at", "none"]
    assert K(b, "2027-01-13 03:59") == ["eve", "morn", "am", "none"] and K(b, "2027-01-13 15:59") == ["eve", "am", "none"] and K(b, "2027-01-14 03:59") == ["am", "none"] and K(b, "2027-01-14 04:00") == ["none"]
    assert ci.rings(b, "eve").strftime("%Y-%m-%d %H:%M") == "2027-01-12 20:00", "全天的事照裝置時區算，伺服器多留 20 小時，由畫面再濾"


def test_till_agrees_with_over():
    """畫面用 till 判斷能不能再加，伺服器用 over：兩邊要同一個答案。"""
    E = [ev(time="21:30"), ev("hol", "2027-01-13", "休市", country="TW"), ev("cb", "2027-01-13", "利率決議", "b", {"after_meeting": True}, time="21:30"),
         ev("disp", "2027-01-11", "測試股丙 開始處置", "d", {"to": "2027-01-13"}, code="9903", country="TW")]
    for e in E:
        for t in ("2027-01-12 23:59", "2027-01-13 21:29", "2027-01-13 21:30", "2027-01-13 23:59", "2027-01-14 00:00"):
            n = datetime.strptime(t, "%Y-%m-%d %H:%M").replace(tzinfo=TPE)
            assert ci.over(e, n) == (ci.till(e) <= n.timestamp() * 1000), (e["cat"], t)


def test_country_is_not_repeated():
    assert ci.title(ev(title="美國 CPI")) == "美國 CPI" and ci.title(ev(title="歐元區 CPI", country="EU")) == "歐元區 CPI"


def test_escaping_and_folding_cannot_break_out_of_a_line():
    bad = "甲,乙;丙\\丁\r\nBEGIN:VEVENT\u2028" + "很長的名稱" * 30
    t = ci.ics(ev("conf", "2027-01-05", bad, "x\r\nY:1", {"place": "台北\r\nATTACH:http://a"}, code="1", time="14:00", src={"name": "a", "url": "javascript:alert(1)"}), now=NOW)
    L = t.split("\r\n")
    assert all(len(x.encode()) <= 75 for x in L) and t.endswith("\r\n") and "\n" not in t.replace("\r\n", "")
    u = unfold(t).split("\r\n")
    assert u.count("BEGIN:VEVENT") == 1 and not any(x.startswith(("ATTACH", "Y:")) for x in u) and "javascript" not in t
    assert "甲\\,乙\\;丙\\\\丁" in unfold(t)
    for x in L:
        x.encode("utf-8").decode("utf-8")


def test_uid_is_stable_and_hides_the_internal_id():
    a, b = ci.ics(ev(time="21:30"), now=NOW), ci.ics(ev(time="20:30"), now=NOW + timedelta(days=1))
    assert prop(a, "UID") == prop(b, "UID") and "us_cpi" not in a


def test_google_link_only_goes_to_google_with_public_text():
    u = urlparse(ci.google(ev(time="21:30", prev=2.7)))
    q = parse_qs(u.query)
    assert (u.scheme, u.netloc) == ("https", "calendar.google.com") and q["dates"] == ["20270113T133000Z/20270113T140000Z"] and q["text"] == ["美國 CPI 年增率"]
    assert "2.7" not in u.query
    assert parse_qs(urlparse(ci.google(ev("hol", "2027-02-04", "休市", country="TW"))).query)["dates"] == ["20270204/20270205"]


def test_past_events_cannot_be_added():
    assert ci.over(ev(date="2026-12-31"), NOW) and ci.over(ev(date="2027-01-01", time="11:59"), NOW)
    assert not ci.over(ev(date="2027-01-01", time="12:01"), NOW) and not ci.over(ev(date="2027-01-01"), NOW)
    assert not ci.over(ev("disp", "2026-12-28", "處置", detail={"to": "2027-01-04"}), NOW), "處置還沒結束就可以加"


# ── 端點 ────────────────────────────────────────────────────────────────
@pytest.fixture()
def fixed(monkeypatch):
    E = [ev(time="21:30"), ev(date="2026-12-30", id="old:1"), ev("cb", "2027-01-22", "日本央行利率決議", "boj_rate:2027-01-22", country="JP")]
    monkeypatch.setattr(cs, "_now", lambda: NOW)
    monkeypatch.setattr(cs, "_events", lambda now: {"events": E, "window": {}})
    return E


def test_endpoint_member(cl, fixed):  # noqa: F811
    _as(cl)
    g = lambda q: cl.get("/api/calendar/event.ics?" + q, headers=H)
    r = g("id=us_cpi:2027-01-13&al=d1")
    assert r.status_code == 200 and r.content_type == "text/calendar; charset=utf-8" and "TRIGGER:-P1D" in r.get_data(as_text=True)
    assert r.headers["Content-Disposition"].startswith("inline") and "no-store" in r.headers["Cache-Control"]
    assert g("id=us_cpi:2027-01-13&dl=1").headers["Content-Disposition"] == 'attachment; filename="event.ics"'
    j = g("id=us_cpi:2027-01-13&info=1").get_json()
    assert j["title"] == "美國 CPI 年增率" and j["time"] == "21:30" and [a[:3] for a in j["alarms"]] == [["m30", "30 分鐘前", "2027-01-13 21:00"], ["at", "開始時", "2027-01-13 21:30"], ["d1", "前一天同一時刻", "2027-01-12 21:30"], ["none", "不提醒", None]]
    assert [g(q).status_code for q in ("id=none", "", "id=old:1", "id=us_cpi:2027-01-13&al=eve", "id=boj_rate:2027-01-22")] == [404, 404, 410, 400, 404]


def test_endpoint_unreadable_store_is_503_not_missing(cl, fixed, monkeypatch):  # noqa: F811
    _as(cl)
    monkeypatch.setattr(cs, "_events", lambda now: None)
    assert cl.get("/api/calendar/event.ics?id=us_cpi:2027-01-13", headers=H).status_code == 503


def test_endpoint_needs_login(cl, fixed):  # noqa: F811
    assert cl.get("/api/calendar/event.ics?id=us_cpi:2027-01-13").status_code == 401


# ── 台美對照 ────────────────────────────────────────────────────────────
def _tu(**k):
    s = {"cbc_rate": _e(freq="S", digits=3, period="2026-12-31", since="2024-03-22", value=2.0, prev=1.875, spark=[["2022-01-01", 1.125], ["2024-03-22", 2.0]]),
         "fed_target": _e(freq="S", period="2026-12-30", since="2026-12-10", value=3.75, low=3.5, prev=4.0, spark=[["2022-01-01", 0.25], ["2026-12-10", 3.75]]),
         "tw_cpi_yoy": _e(), "us_cpi_yoy": _e(digits=1, period="2026-12", value=2.9, prev=2.7, prev_period="2026-11", spark=[["2026-09", 3.0], ["2026-11", 2.7], ["2026-12", 2.9]])}
    s.update(k)
    return {"series": s}


def _g(k, d):
    return _js(f"macTuGap(MAC_TU.find(r=>r[0]==='{k}'))", d, now="2027-01-14T04:00:00Z")


def test_gap_uses_the_same_month_not_the_latest_of_each():
    assert _g("cpi", _tu()) == {"d": 0.2, "p": "2026-11", "near": True}, "美國已有 12 月、台灣只到 11 月：用 11 月相減（2.7−2.53）"
    assert _g("rate", _tu()) == {"d": 1.75, "p": ""}
    assert _g("une", _tu()) == {"w": "兩邊都尚未取得"} and _g("une", _tu(tw_unemp=_e())) == {"w": "缺一邊，不計算"}
    assert _g("cpi", _tu(us_cpi_yoy=_e(spark=[["2026-12", 2.9]], period="2026-12"))) == {"w": "沒有共同月份，不計算"}
    assert _g("rate", _tu(cbc_rate=_e(freq="S", value=None, last_known=2.0, pending="2027-03-18", spark=[["2024-03-22", 2.0]]))) == {"w": "會議結果待確認，不計算"}, "不拿舊利率相減"
    assert _g("rate", _tu(fed_target=_e(freq="S", value=3.75, stale=True, spark=[["2022-01-01", 0.25]]))) == {"w": "有一邊沿用舊資料，不計算"}


def test_table_text_and_missing_side():
    h = _js("macTwus()", _tu(), setup="const rmLine=o=>'<i class=rm></i>';", now="2027-01-14T04:00:00Z")
    assert "美國高 1.75" in h and "都用 2026 年 11 月" in h and "<b>美國高 0.2</b>" in h and "兩邊都尚未取得" in h and "相差不到 0.1" not in h
    for w in ("NaN", "undefined", "null"):
        assert w not in h
    h = _js("macTwus()", _tu(tw_unemp=_e(value=3.3, prev=3.4)), setup="const rmLine=o=>'<i class=rm></i>';", now="2027-01-14T04:00:00Z")
    assert "缺一邊，不計算" in h and "尚未取得" in h
    h = _js("macTwus()", _tu(us_cpi_yoy=_e(digits=1, value=2.5, prev=2.4, spark=[["2026-10", 2.4], ["2026-11", 2.5]])), setup="const rmLine=o=>'<i class=rm></i>';", now="2027-01-14T04:00:00Z")
    assert "相差不到 0.1" in h and "相同" not in h.split("<details")[0], "2.53 和 2.5 不一樣，不可以寫相同"
    assert "尚未取得" in _js("macTwus()", {"series": {}}) and "這次沒有載入" in _js("macTwus()", None)


def test_monthly_series_keeps_gaps_and_steps_stop_at_what_is_confirmed():
    d = _js("macTuData(MAC_TU[1])", _tu(), now="2027-01-14T04:00:00Z")
    i = d["k"].index("2026-10")
    assert d["b"][i] is None and d["a"][i] == 2.35 and d["k"][-1] == "2026-12" and d["a"][-1] is None
    m = _js("[...macMo(_mac.d.series.fed_target)]", _tu(), now="2027-01-14T04:00:00Z")
    assert dict(map(tuple, m))["2026-11"] == 0.25 and m[-1] == ["2027-01", 3.75]
    e = _e(freq="S", period="2026-12-31", since="2024-03-22", value=None, pending="2027-03-18", spark=[["2024-03-22", 2.0]])
    assert _js("[...macMo(_mac.d.series.cbc_rate)]", {"series": {"cbc_rate": e}}, now="2027-03-20T04:00:00Z")[-1][0] == "2027-02"
    s = _e(freq="S", period="2026-10-30", stale=True, value=3.75, spark=[["2026-01-10", 3.75]])
    assert _js("[...macMo(_mac.d.series.fed_target)]", {"series": {"fed_target": s}}, now="2027-01-14T04:00:00Z")[-1][0] == "2026-10"


def test_core_cpi_is_served_from_official_series_only():
    import calendar_macro as cm
    import macro_official as mo
    assert cm._FROM["us_core_cpi"] == "us_bls" and cm._FROM["tw_core_cpi"] == "tw_stat", "不是研究級來源，會員可看"
    e = mo._more_entry("us_core_cpi")
    assert json.dumps(e, ensure_ascii=False) and e["unit"] == "%"
    t = mo._more_attribution({"us_core_cpi": {"value": 1, "source": "BLS"}})
    assert t == [], "美國來源不可以列在台灣開放資料的出處裡"
