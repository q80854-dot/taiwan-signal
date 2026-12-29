"""12/30 清晨批次：錯誤原因用中文、還沒有資料的頁面不擺空區塊、短頁面不露出頁首黑底。"""
import os
import re

import pytest

import source_health
from tests._appsrc import dashboard_part

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _html(name):
    with open(os.path.join(ROOT, "templates", "dashboard", name), encoding="utf-8") as f:
        return f.read()


@pytest.mark.parametrize("raw,want", [
    ("Failed to perform, curl: (6) Could not resolve host: query2.finance.yahoo.com. See https://curl.se", "網域解析失敗"),
    ("Failed to perform, curl: (28) Operation timed out after 10001 milliseconds", "連線逾時"),
    ("NameResolutionError: Failed to resolve 'example.invalid'", "網域解析失敗"),
])
def test_curl_errors_have_a_plain_reason(raw, want):
    assert source_health.brief_error(raw) == want


def test_owner_gets_reason_and_raw(monkeypatch):
    import app
    raw = "Failed to perform, curl: (6) Could not resolve host: x.invalid"
    monkeypatch.setattr(source_health, "snapshot", lambda *a, **k: {"sources": [
        {"host": "x.invalid", "name": "測試來源", "state": "down", "last_err": raw}, {"host": "y.invalid", "name": "正常來源", "state": "ok", "last_err": None}], "counts": {}})
    monkeypatch.setattr(app, "_viewer_is_owner", lambda *a, **k: True)
    with app.app.test_request_context("/api/source_health"):
        d = app.api_source_health().get_json()
    assert d["sources"][0]["last_err_brief"] == "網域解析失敗" and d["sources"][0]["last_err"] == raw
    assert "last_err_brief" not in d["sources"][1]
    monkeypatch.setattr(app, "_viewer_is_owner", lambda *a, **k: False)
    with app.app.test_request_context("/api/source_health"):
        m = app.api_source_health().get_json()
    assert m["sources"][0]["last_err"] == "網域解析失敗" and "last_err_brief" not in m["sources"][0]


def test_pages_without_data_have_no_empty_blocks():
    s = dashboard_part("33-signals-holdings.js")
    assert "el.innerHTML=all.length?bar+ks+tb:tb;" in s
    assert "pgSay('history',all.length?" in s and "尚無交易紀錄。'" not in s      # 同一句話不講兩次
    r = dashboard_part("34-radar-market.js")
    assert "(ok?distC+dirC+senC+tC:'')" in r
    assert "last_err_brief||r.last_err" in dashboard_part("42-today-history.js")


def test_short_page_covers_the_header_stage():
    """#content 上方黑底固定 480px；頁面最矮高度加上頁首（至少 64px）要蓋得住。"""
    css = _html("16i-style-stage.html")
    stage = int(re.search(r"no-repeat local 0 0/100% (\d+)px", css).group(1))
    low = int(re.search(r"#content>\.page\.on:not\(#_\)\{min-height:(\d+)px\}", css).group(1))
    assert low + 64 >= stage


def test_day_summary_has_no_dash_joiner():
    with open(os.path.join(ROOT, "explain.py"), encoding="utf-8") as f:
        assert " — " not in re.search(r'"posture":.*?\),', f.read(), re.S).group(0)


# ---------------- 抓取監控：完整度與準時率 ----------------
def _tw(h, m=0, day=29):
    from datetime import datetime, timedelta, timezone
    return datetime(2026, 12, day, h, m, tzinfo=timezone(timedelta(hours=8)))


DAYS = [{"d": f"2026-12-{d}", "kind": "trade"} for d in (21, 22, 23, 24, 28, 29)]
DAILY = {"cadence": "daily", "publish": "15:30"}


def test_completeness_waits_for_publish_time_and_skips_non_daily():
    from crawler import quality
    got = {x["d"]: {"n": 1, "ok": 1, "first_ok": 935} for x in DAYS[:-1]}
    q = quality.item(got, DAYS, DAILY, _tw(9))
    assert (q["complete_pct"], q["trade_days"]) == (100.0, 5)                       # 今天還沒公布，不算缺
    assert quality.item(got, DAYS, DAILY, _tw(16, 31))["complete_pct"] == 83.3        # 過了公布時間＋60 分鐘就算
    assert quality.item(got, DAYS, {"cadence": "daily", "publish": ""}, _tw(23))["complete_pct"] == 100.0
    miss = {**got, "2026-12-23": {"n": 4, "ok": 0, "fail": 4}}
    assert quality.item(miss, DAYS, DAILY, _tw(9))["complete_pct"] == 80.0            # 以前的日子沒拿到照樣算缺
    one = {"2026-12-21": {"n": 1, "ok": 1}}
    assert quality.item(one, DAYS, {"cadence": "event"}, _tw(9))["complete_pct"] is None


def test_on_time_counts_days_that_never_arrived():
    from crawler import scoring
    daily = {x["d"]: {"n": 9, "ok": 0, "fail": 9} for x in DAYS[:4]}
    daily["2026-12-28"] = {"n": 1, "ok": 1, "first_ok": 940}
    daily["2026-12-29"] = {"n": 1, "ok": 0, "empty": 1}
    it = {**DAILY, "_daily": daily}
    v = {x["key"]: x for x in scoring.slo([it], DAYS, _tw(9))}["on_time"]
    assert v["value"] == 20.0 and v["series"] == [0.0, 0.0, 0.0, 0.0, 100.0, None]
    late = {x["key"]: x for x in scoring.slo([it], DAYS, _tw(17))}["on_time"]
    assert late["series"][-1] == 0.0


# ---------------- 學習頁 ----------------
def test_model_version_keeps_counting_past_50(monkeypatch):
    import learning_model
    import state_store
    box = {}

    class Store:
        def read_meta(self, k):
            return ("ok", box[k]) if k in box else ("missing", None)

        def set_meta(self, k, v):
            box[k] = v
            return True
    monkeypatch.setattr(state_store, "store", Store())
    for _ in range(53):
        learning_model._save_version_safe({"n": 1, "model_auc": 0.5, "trained_at": learning_model._now_tw()})
    vs = [h["version"] for h in box[learning_model.HISTORY_KEY]]
    assert len(vs) == 50 and vs[-1] == 53 and len(set(vs)) == 50


def test_learning_times_and_labels():
    with open(os.path.join(ROOT, "learning_model.py"), encoding="utf-8") as f:
        assert "time.strftime(" not in f.read()       # 一律台北時間
    s = dashboard_part("39-learning-positions.js")
    assert "v.trained_at.replace(' ','T')+'+08:00'" in s      # 沒帶時區的字串要當台北時間，不看瀏覽器時區
    assert "x.status==='unresolved'?`無法結算" in s and "<th>觸及停利率</th></tr></thead><tbody>${rows}" in s


# ---------------- 日曆、自選股、個股 ----------------
def test_settlement_only_days_are_marked():
    import calendar_rules
    names = {"2027-02-02": "市場無交易，僅辦理結算交割作業。", "2027-02-04": "農曆除夕"}
    ev = {e["date"]: e["detail"] for e in calendar_rules.closures({"dates": ["2027-02-02", "2027-02-03", "2027-02-04"], "names": names}, "2027-01-01", "2027-03-01")
          if e["detail"].get("kind") == "closed"}
    assert ev["2027-02-02"]["settle"] and ev["2027-02-03"]["settle"] and "settle" not in ev["2027-02-04"]     # 2/3：沒有官方名稱，用內建清單


def test_rights_issue_terms_are_read():
    import calendar_sources
    r = {"Date": "1151204", "Code": "9001", "Name": "測試股A", "Exdividend": "權", "StockDividendRatio": "", "SubscriptionRatio": "0.01782156",
         "SubscriptionPricePerShare": "1217.0000", "CashDividend": "0"}
    x = calendar_sources.parse_ex([r], "TSE")[0]
    assert (x["sub"], x["sub_px"], x["cash"], x["stock"]) == (0.01782156, 1217.0, None, None)
    x = calendar_sources.parse_ex([{"ExRrightsExDividendDate": "1151204", "Date": "1151204", "Code": "9002", "CashDividend": "1.5"}], "OTC")[0]
    assert x["sub"] is None and x["sub_px"] is None and x["cash"] == 1.5


def test_cpi_uses_the_published_basis():
    import econ_calendar
    assert econ_calendar._FRED_SERIES["消費者物價指數（CPI）"][:2] == ("CPIAUCNS", "pc1")       # 未季調＝勞工統計局公布年增率的口徑


def test_watchlist_valuation_carries_its_date():
    with open(os.path.join(ROOT, "members.py"), encoding="utf-8") as f:
        assert '"val_date": v.get("date")' in f.read()
    s = dashboard_part("37d-watchlist-table.js")
    assert "官方每日收盤後的估值${wlVd(rows)}" in s
    fn = re.search(r"const wlVd=L=>\{.*?\n", s).group(0)
    import json
    import subprocess
    js = ("const ovIso=d=>/^\\d{4}-/.test(d||'')?d:'',x6Md=d=>d.slice(5).replace('-','/');" + fn
          + "const r=(m,d)=>({market:m,val_date:d});console.log(JSON.stringify([wlVd([r('TSE','2026-12-29'),r('OTC','2026-12-29')]),"
            "wlVd([r('TSE','2026-12-24'),r('OTC','2026-12-29')]),wlVd([r('TSE',null)])]))")
    out = json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30, check=True).stdout)
    assert out == ["（12/29）", "（上市 12/24、上櫃 12/29）", ""]


def test_margin_card_does_not_mix_two_sources():
    s = dashboard_part("35b-research-v5-data.js")
    assert "m0=v5Num(mg.margin)==null&&v5Num(mg.short)==null?d.margin||{}:{}" in s
    assert "mgOff=mgAlt||" in s and "mg.date&&!mgAlt?" in s and "官方最新一期（未附日期）" in s
