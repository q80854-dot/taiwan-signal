"""官方日線（12/28，official_bars.py）：嚴格解析、存檔規則、回補上限與停手、會員端點、不被策略讀取。全部離線。

樣本欄位依據：STOCK_DAY_ALL、tpex_mainboard_quotes＝stock_universe 既有解析；MI_INDEX 與櫃買指定日期＝
docs/research/F12*（2026-11 研究抓取實際回應的標題與欄名）。沒有從正式站線上驗證過。
"""
import ast
import json
import os
import re
import time
from datetime import datetime, timedelta

import pytest
import requests

import app as app_module
import calendar_events
import index_contrib
import official_bars as ob
import scheduled_jobs
import sector_index
import stock_universe as su
import twse_http
from state_store import store
from tests.test_ui_data_1228 import DS, _get, env, member, owner  # noqa: F401
from tests.test_members import H

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CODES = {"TSE": ["2330", "2881", "0050", "00631L"] + [str(3000 + i) for i in range(996)], "OTC": ["6488"] + [str(7001 + i) for i in range(699)]}


def _roc(d, sep=""):
    y, m, dd = d.split("-")
    return sep.join((str(int(y) - 1911), m, dd))


def _px(day, code, over=None):
    """(開, 高, 低, 收, 漲跌, 股數)；每天漲 1 元。"""
    if over and (day, code) in over:
        return over[(day, code)]
    c = 100.0 + (DS.index(day) if day in DS else 0)
    return c - 1, c + 1, c - 2, c, "1.0000", 4000999


def openapi(market, day, codes=None, over=None):
    k = ob._OPENAPI[market]
    out = []
    for code in codes or CODES[market]:
        o, h, l, c, chg, v = _px(day, code, over)
        out.append(dict(zip(k, (code, str(o), str(h), str(l), str(c), str(v), chg)), Date=_roc(day), Name="x", CompanyName="x"))
    return out


F_TW = ["證券代號", "證券名稱", "成交股數", "成交筆數", "成交金額", "開盤價", "最高價", "最低價", "收盤價", "漲跌(+/-)", "漲跌價差", "本益比"]


def mi_index(day, codes=None, sign="<p style= color:red>+</p>", fields=F_TW, title=None, top=None):
    rows = []
    for code in codes or CODES["TSE"]:
        o, h, l, c, _, v = _px(day, code)
        rows.append([code, "名", f"{v:,}", "10", "1,000", f"{o:,.2f}", f"{h:,.2f}", f"{l:,.2f}", f"{c:,.2f}", sign, "1.00", "12.3"])
    y, m, d = day.split("-")
    return {"stat": "OK", "date": top or day.replace("-", ""), "tables": [
        {"title": f"{int(y) - 1911}年{m}月{d}日 大盤統計資訊", "fields": ["成交統計"], "data": [["x"]]}, {},
        {"title": title or f"{int(y) - 1911}年{m}月{d}日 每日收盤行情(全部(不含權證、牛熊證、可展延牛熊證))", "fields": list(fields), "data": rows}]}


F_TP = ["代號", "名稱", "收盤 ", "漲跌", "開盤 ", "最高 ", "最低", "成交股數  ", " 成交金額(元)", " 成交筆數 "]


def tpex(day, date=None, **kw):
    rows = []
    for code in CODES["OTC"]:
        o, h, l, c, _, v = _px(day, code)
        rows.append([code, "名", f"{c:.2f}", "+1.00 ", f"{o:.2f}", f"{h:.2f}", f"{l:.2f}", f"{v:,}", "1", "1"])
    t = {"title": "上櫃股票每日收盤行情(不含定價)", "date": date or _roc(day, "/"), "fields": F_TP, "data": rows, "totalCount": len(rows)}
    return {"stat": "ok", "date": day.replace("-", ""), "tables": [dict(t, **kw)]}


@pytest.fixture()
def clean(monkeypatch):
    import freshness
    monkeypatch.setattr(ob, "_now", lambda: datetime(2026, 12, 24, 20, 0, tzinfo=ob._TPE))
    monkeypatch.setattr(freshness, "is_trading_day", lambda d, holiday=None: d.weekday() < 5 and d.strftime("%Y-%m-%d") != "2026-12-25")
    ob._ensure()
    ob._warned.clear()

    def wipe():
        with store._conn() as c:
            c.execute("DELETE FROM official_daily_bars")
            c.execute("DELETE FROM meta WHERE key IN (?,?)", (ob.META, sector_index.META))
    wipe()
    yield
    wipe()


def _row(market, day):
    with store._conn() as c:
        r = c.execute("SELECT * FROM official_daily_bars WHERE market=? AND bar_date=?", (market, day)).fetchone()
        return dict(r) if r else None


# ───────── 解析 ─────────
def test_openapi_round_trip_keeps_official_numbers(clean):
    over = {(DS[-1], "2330"): (99.5, 101, 98.05, 100, "X0.00", 1), (DS[-1], "2881"): ("--", "--", "--", "--", "--", 0),
            (DS[-1], "0050"): (100, 100, 100, 100, "-2.5", 12345678901), (DS[-1], "00631L"): (10, 10, 10, 10, "", 5)}
    assert ob.record("TSE", "openapi", openapi("TSE", DS[-1], over=over)) == "saved"
    got, days = ob.load({"TSE": ["2330", "2881", "0050", "00631L", "9999"]}, DS[-5])
    b = {c: x[DS[-1]] for c, x in got["TSE"].items()}
    assert days == {"TSE": {DS[-1]}} and "9999" not in b
    assert b["2330"] == (99.5, 101.0, 98.05, 100.0, 1, "x")
    assert b["2881"].close is None and b["2881"].volume == 0                     # 沒有成交：價格留空，不補前一天
    assert b["0050"].ref == 102.5 and b["0050"].volume == 12345678901 and b["00631L"].ref is None
    r = _row("TSE", DS[-1])
    assert r["source"] == "twse_openapi" and r["n"] == 1000 and r["first_at"] == r["updated_at"]


def test_dated_reports_parse_and_refuse_anything_unexpected(clean):
    d = DS[-3]
    a, b = ob.parse_mi_index(mi_index(d), d), ob.parse_tpex_day(tpex(d), d)
    assert a["2330"] == ob.parse_openapi("TSE", openapi("TSE", d))[1]["2330"] and len(a) == 1000 and b["6488"] == a["2330"]
    assert ob.parse_mi_index(mi_index(d, sign="<p>X</p>"), d)["2330"][4] == "x"
    assert ob.parse_mi_index(mi_index(d, sign="<p style= color:green>-</p>"), d)["2330"][4] == a["2330"][0] + 100
    F2 = [x.replace("收盤價", "收盤") for x in F_TW]
    for bad in (mi_index(d, fields=F2), mi_index(d, top=DS[-2].replace("-", "")), mi_index(d, title="115年01月02日 每日收盤行情"),
                mi_index(d, fields=F_TW[:-1]), {"stat": "系統忙碌"}, [], dict(mi_index(d), tables=[])):
        with pytest.raises(ob.FormatChanged):
            ob.parse_mi_index(bad, d)
    for bad in (tpex(d, date=_roc(DS[-2], "/")), tpex(d, title="上櫃股票行情"), tpex(d, totalCount=3), tpex(d, fields=["代號"] * 10), {"stat": "error"}):
        with pytest.raises(ob.FormatChanged):
            ob.parse_tpex_day(bad, d)
    with pytest.raises(ob.NoData):
        ob.parse_mi_index({"stat": "很抱歉，沒有符合條件的資料!"}, d)
    with pytest.raises(ob.NoData):
        ob.parse_tpex_day(tpex(d, data=[], totalCount=0), d)


def test_csv_and_json_reports_equal_openapi(clean):
    d = DS[-1]
    want = ob.parse_openapi("TSE", openapi("TSE", d))
    f = ["證券代號", "證券名稱", "成交股數", "成交金額", "開盤價", "最高價", "最低價", "收盤價", "漲跌價差", "成交筆數"]
    rows = [[c, "名", "4,000,999", "1", *(str(x) for x in _px(d, c)[:4]), "1.00", "9"] for c in CODES["TSE"]]
    text = ",".join(["日期", *f]) + "\n" + "\n".join(",".join(f'"{x}"' for x in [_roc(d), *r]) for r in rows)
    assert ob.parse_twse_csv(text) == want
    assert ob.parse_twse_report({"stat": "OK", "date": d.replace("-", ""), "fields": f, "data": rows}) == want


def test_stocks_without_a_trade_have_blank_volume_in_daily_report(clean):
    """12/28 正式環境：證交所每日報表對當天沒成交的 16 檔，價格與成交量都留空，原本被當成錯誤，整份不存。"""
    d, quiet = DS[-1], CODES["TSE"][5:21]
    rows = openapi("TSE", d)
    for r in rows:
        if r["Code"] in quiet:
            r.update({k: "" for k in ("OpeningPrice", "HighestPrice", "LowestPrice", "ClosingPrice", "TradeVolume")}, Change="0.0000")
    _, got = ob.parse_openapi("TSE", rows)
    assert len(got) == 1000 and all(got[c] == (None, None, None, None, None, 0) for c in quiet)
    assert ob.record("TSE", "openapi", rows) == "saved"
    rows[0].update(TradeVolume="")                                                   # 有價格卻沒有成交量：這一檔不收
    assert rows[0]["Code"] not in ob.parse_openapi("TSE", rows)[1]


def test_warrants_are_skipped_and_bad_rows_limited(clean):
    d = DS[-1]
    _, rows = ob.parse_openapi("TSE", openapi("TSE", d, codes=CODES["TSE"] + ["030001", "700123", "910322", "2881A"]))
    assert "030001" not in rows and "700123" not in rows and "910322" in rows and "2881A" in rows
    one = {(d, "2330"): (100, 90, 80, 85, "1", 1)}                                  # 最高價低於開盤價
    assert "2330" not in ob.parse_openapi("TSE", openapi("TSE", d, over=one))[1]    # 那一檔不收
    many = {(d, c): (100, 90, 80, 85, "1", 1) for c in CODES["TSE"][:20]}
    with pytest.raises(ob.FormatChanged):
        ob.parse_openapi("TSE", openapi("TSE", d, over=many))
    with pytest.raises(ob.FormatChanged):
        ob.parse_openapi("TSE", openapi("TSE", d) + openapi("TSE", DS[-2])[:30])    # 混了兩天
    mixed = openapi("TSE", d)
    mixed[0]["Date"], mixed[1]["Date"] = "", _roc(DS[-2])
    day, rows = ob.parse_openapi("TSE", mixed)
    assert day == d and "2330" not in rows and "2881" not in rows and len(rows) == 998      # 日期不明或不同天的列不收


# ───────── 存檔規則 ─────────
def test_save_rules(clean, monkeypatch, caplog):
    d, codes = DS[-2], CODES["TSE"]
    t = {"h": 20}
    monkeypatch.setattr(ob, "_now", lambda: datetime(2026, 12, 24, t["h"], 0, tzinfo=ob._TPE))
    rec = lambda day, **k: ob.record("TSE", "openapi", openapi("TSE", day, **k))  # noqa: E731
    assert rec(d) == "saved" and rec(d) == "same"
    first = _row("TSE", d)
    t["h"] = 21
    assert rec(d, codes=codes[:-10]).startswith("rejected") and _row("TSE", d) == first                       # 檔數變少不覆蓋
    assert rec(d, over={(d, "2330"): (1, 2, 1, 2, "1", 9)}) == "updated"
    r = _row("TSE", d)
    assert r["first_at"] == first["first_at"] and r["updated_at"] > first["updated_at"]                        # 第一次取得時間保留
    assert rec(DS[-1], codes=codes[:899]).startswith("rejected")                                              # 筆數不足
    assert ob.save("TSE", DS[-1], ob.parse_openapi("TSE", openapi("TSE", d, over={(d, "2330"): (1, 2, 1, 2, "1", 9)}))[1], "x") \
        .startswith("rejected:內容和")                                                                         # 換了日期的舊資料
    assert rec("2026-12-20").startswith("rejected") and rec("2026-12-28").startswith("rejected")               # 週日、未來
    t["h"] = 12
    assert rec("2026-12-24").startswith("rejected")                                                           # 當天還沒收盤
    caplog.clear()
    ob._warned.clear()
    assert ob.record("TSE", "openapi", [{"Code": "2330"}]) is None and ob.record("TSE", "openapi", [{"Code": "2330"}]) is None
    assert len([x for x in caplog.records if "這次不存" in x.message]) == 1                                    # 一天只警告一次


def test_daily_download_saves_without_extra_requests_and_skips_mis(clean, monkeypatch):
    calls = []

    class R:
        status_code, text = 200, ""

        def __init__(self, j):
            self._j = j

        def json(self):
            return self._j

    def fake(url, **k):
        calls.append(url)
        return R(openapi("OTC" if "tpex" in url else "TSE", DS[-1]))
    monkeypatch.setattr(su.requests, "get", fake)
    monkeypatch.setattr(su, "_expected_latest_date", lambda now=None: DS[-1])
    assert len(su._fetch_twse_list()) == 1000 and len(su._fetch_tpex_list()) == 700 and len(calls) == 2
    assert _row("TSE", DS[-1])["n"] == 1000 and _row("OTC", DS[-1])["source"] == "tpex_openapi"
    monkeypatch.setattr(ob, "record", lambda *a: 1 / 0)                            # 存檔壞掉不影響清單
    assert len(su._fetch_twse_list()) == 1000
    src = open(su.__file__, encoding="utf-8").read()
    mis = src[src.index("def _twse_list_from_mis"):src.index("def _twse_list_from_report")]
    assert "_keep_official" not in mis and src.count("_keep_official(") == 5


def test_size_per_year_is_small(clean):
    import random
    rnd = random.Random(7)

    def rows(n):
        out = {}
        for i in range(n):
            c = int(rnd.lognormvariate(3.8, 1) * 100) + 500
            o, h, l = (c + rnd.randint(-3, 3) * c // 200 for _ in range(3))
            out[str(1101 + i)] = (c, o, max(c, o, h, l), min(c, o, h, l), c + rnd.randint(-9, 9) * c // 200, int(rnd.lognormvariate(13, 2)))
        return out
    day = sum(len(b) for n in (1390, 1023) for b in ob._pack(rows(n))[0])
    print(f"每日 {day / 1024:.1f} KB，每年 {day * 245 / 1048576:.1f} MB")
    assert day * 245 < 25 * 1048576 * 0.8


# ───────── 回補 ─────────
@pytest.fixture()
def bf(clean, monkeypatch):
    monkeypatch.delenv("OFFICIAL_BARS_BACKFILL", raising=False)
    monkeypatch.delenv("OFFICIAL_BARS_OTC_BACKFILL", raising=False)
    s = {"t": 1000.0, "now": datetime(2026, 12, 25, 2, 0, tzinfo=ob._TPE), "urls": [], "reply": None}
    monkeypatch.setattr(ob, "_now", lambda: s["now"])
    monkeypatch.setattr(ob.time, "time", lambda: s["t"])
    monkeypatch.setattr(twse_http, "_down_until", 0.0)

    class R:
        headers = {}

        def __init__(self, code, body):
            self.status_code, self.content = code, body if isinstance(body, bytes) else json.dumps(body).encode()

    def get(url, **k):
        assert k["allow_redirects"] is False and k["timeout"]
        s["urls"].append(url)
        x = s["reply"](url) if s["reply"] else (200, mi_index(re.sub(r".*date=(\d{4})(\d\d)(\d\d).*", r"\1-\2-\3", url)))
        if isinstance(x, Exception):
            raise x
        return R(*x)
    monkeypatch.setattr(requests, "get", get)

    def step(dt=60):
        s["t"] += dt
        return ob.backfill_step()
    s["step"] = step
    return s


def _dates(s):
    return [re.search(r"date=(\d{8})", u).group(1) for u in s["urls"]]


def test_backfill_near_to_far_quota_gap_and_resume(bf):
    ob.save("TSE", DS[-2], ob.parse_openapi("TSE", openapi("TSE", DS[-2]))[1], "twse_openapi")
    assert bf["step"]()["state"] == "ok" and bf["step"](19)["state"] == "gap" and bf["step"](1)["state"] == "ok"
    assert _dates(bf) == [DS[-1].replace("-", ""), DS[-3].replace("-", "")]                   # 已存的跳過；由近到遠
    assert all("type=ALLBUT0999" in u and "tpex" not in u for u in bf["urls"])                # 上櫃預設不送請求
    for _ in range(50):
        bf["step"]()
    assert len(bf["urls"]) == ob.NIGHT_MAX and bf["step"]()["state"] == "quota"
    assert _dates(bf) == sorted(_dates(bf), reverse=True) and _row("TSE", DS[-41]) and not _row("TSE", DS[-42])
    bf["now"] += timedelta(days=1)                                                             # 隔天（週六凌晨）從停下的地方接著
    assert bf["step"]()["state"] == "ok" and bf["urls"][-1].count(DS[-42].replace("-", "")) == 1
    assert _row("TSE", DS[-2])["source"] == "twse_openapi" and _row("TSE", DS[-3])["source"] == "twse_mi_index"


def test_backfill_stops_after_two_failures_and_when_blocked(bf, caplog):
    bf["reply"] = lambda u: requests.ConnectTimeout("x")
    assert bf["step"]()["state"] == "error" and bf["step"]()["state"] == "cooldown" and len(bf["urls"]) == 1
    assert bf["step"](twse_http.COOLDOWN)["stop"]                                              # 冷卻過後再失敗一次＝當晚停
    assert all("www.twse.com.tw" in u for u in bf["urls"])                                     # 回補不走備用主機
    assert bf["step"]()["state"] == "stopped" and len(bf["urls"]) == 2
    ob._reset_for_test()                                                                       # 重啟也不會重新計次
    assert bf["step"]()["state"] == "stopped" and len(bf["urls"]) == 2
    for reply in ((307, b""), (403, b"x"), (429, b""), (200, b"<html>challenge-platform</html>")):
        bf["now"] += timedelta(days=1)
        bf["reply"] = lambda u, r=reply: r
        n = len(bf["urls"])
        assert bf["step"](86400)["state"] == "blocked" and bf["step"]()["state"] == "stopped" and len(bf["urls"]) == n + 1
    with store._conn() as c:
        assert c.execute("SELECT COUNT(*) AS n FROM official_daily_bars").fetchone()["n"] == 0


def test_backfill_no_data_and_changed_format(bf):
    bf["reply"] = lambda u: (200, {"stat": "很抱歉，沒有符合條件的資料!"}) if DS[-1].replace("-", "") in u else (
        200, mi_index(re.sub(r".*date=(\d{4})(\d\d)(\d\d).*", r"\1-\2-\3", u)))
    assert bf["step"]()["state"] == "empty" and bf["step"]()["state"] == "ok"                  # 沒資料的日子同一晚不重問
    bf["now"] += timedelta(days=1)
    assert bf["step"]()["state"] == "empty"
    bf["now"] += timedelta(days=1)
    bf["step"]()
    assert _dates(bf)[-1] == DS[-3].replace("-", "")                                           # 兩晚都沒有就不再問
    bf["now"] += timedelta(days=1)
    bf["reply"] = lambda u: (200, {"stat": "OK", "date": "20261222", "tables": [{"title": "改版了", "fields": [], "data": []}]})
    assert bf["step"]()["state"] == "bad" and bf["step"]()["stop"] and not _row("TSE", DS[-4])


def test_backfill_switches_and_finishes(bf, monkeypatch):
    monkeypatch.setenv("OFFICIAL_BARS_BACKFILL", "off")
    assert bf["step"]()["state"] == "off" and not bf["urls"]
    monkeypatch.setenv("OFFICIAL_BARS_BACKFILL", "on")
    monkeypatch.setenv("OFFICIAL_BARS_OTC_BACKFILL", "on")
    bf["reply"] = lambda u: (200, (tpex if "tpex" in u else mi_index)(re.sub(r".*date=(\d{4})/?(\d\d)/?(\d\d).*", r"\1-\2-\3", u)))
    assert [bf["step"]()["market"] for _ in range(4)] == ["TSE", "OTC", "TSE", "OTC"]
    assert _row("OTC", DS[-1])["n"] == 700
    monkeypatch.setattr(ob, "GOAL", 2)
    assert bf["step"]()["state"] == "done" and len(bf["urls"]) == 4


def test_backfill_job_is_registered_quietly_and_skips_during_scan(monkeypatch):
    from scanner import scanner
    called = []
    monkeypatch.setattr(ob, "backfill_step", lambda: called.append(1))
    monkeypatch.setattr(scheduled_jobs, "_mem_hold", lambda n: False)
    monkeypatch.setattr(type(scanner), "is_scanning", property(lambda self: True))
    scheduled_jobs.job_official_bars_backfill()
    assert not called
    monkeypatch.setattr(type(scanner), "is_scanning", property(lambda self: False))
    scheduled_jobs.job_official_bars_backfill()
    assert called and "official_bars_backfill" in scheduled_jobs._MISSED_QUIET
    told = []
    monkeypatch.setattr(scheduled_jobs, "_job_failed_repeat", lambda n, e, within: told.append(n))
    monkeypatch.setattr(ob, "backfill_step", lambda: 1 / 0)
    scheduled_jobs.job_official_bars_backfill()
    assert told == ["job_official_bars_backfill"]


# ───────── 會員端點 ─────────
@pytest.fixture()
def bars(clean, member):  # noqa: F811
    """最近 70 個交易日；2330 在倒數第 10 天除息（不比價）。"""
    ex = DS[-10]
    for d in DS[-70:]:
        for m in ("TSE", "OTC"):
            over = {(d, "2330"): (50, 51, 49, 50, "X0.00", 4000999)} if d == ex and m == "TSE" else None
            assert ob.record(m, "openapi", openapi(m, d, over=over)) == "saved"
    return dict(member, ex=ex)


def test_member_timeline_reads_official_unadjusted(bars, monkeypatch):
    j = _get(bars["c"], "/api/timeline/2330")
    i = {d: k for k, d in enumerate(j["dates"])}
    assert j["adj"] == "none" and j["adjusted"] is False and j["have"] == 70 and j["since"] == DS[-70]
    assert j["close"][i[DS[-2]]] == _px(DS[-2], "2330")[3] and j["open"][i[DS[-2]]] == _px(DS[-2], "2330")[0]
    assert j["close"][i[DS[-71]]] is None and "ohlc" not in j["limits"] and "margin" in j["limits"]
    assert bars["ex"] in j["breaks"]
    assert j["change_pct"][i[bars["ex"]]] is None and j["change_pct"][i[DS[-71]]] is None              # 官方標「X」＝不比漲跌；沒存檔的日子留空
    k = i[DS[-2]]
    assert abs(j["change_pct"][k] - (j["close"][k] / j["close"][k - 1] - 1) * 100) < 0.02             # 平常日＝照前一天收盤
    r = j["returns"]
    assert r["d5"]["ex"] is False and r["d5"]["pct"] is not None and r["d1"]["ex"] is False
    assert r["m1"]["ex"] is True and r["m1"]["pct"] is not None                                # 跨除權息：給數字並標未還原
    assert r["y1"]["pct"] is None and r["y1"]["ex"] is None                                    # 沒有存到就沒有
    j = _get(bars["c"], "/api/timeline/6488")
    assert j["have"] == 70 and j["breaks"] == [] and j["returns"]["m1"]["ex"] is False


def test_announced_ex_date_marks_return_even_without_reference(bars, monkeypatch):
    monkeypatch.setattr(calendar_events, "_load_last_good", lambda name, today: ([{"code": "6488", "date": DS[-3], "type": "息", "cash": "2.0"}], None))
    j = _get(bars["c"], "/api/timeline/6488")
    assert [e["date"] for e in j["events"] if e["kind"] == "ex"] == [DS[-3]]
    assert j["breaks"] == [DS[-3]] and j["returns"]["d5"]["ex"] is True


def test_member_watchlist_and_search_closes(bars):
    c = bars["c"]
    for t in ("2330", "6488"):
        assert c.post("/api/my/watchlist", json={"code": t}, headers=H).status_code == 200
    s = _get(c, "/api/my/watchlist?series=1")["series"]
    a, b = s["items"]["2330"], s["items"]["6488"]
    assert s["limits"] == [] and s["limits_note"] is None and "stored" not in a
    assert None not in a["closes"] and a["have"] == 61 and a["since"] == DS[-61] and a["adj"] == "none"
    assert a["pct60"] is not None and a["pct60_ex"] is True and b["pct60_ex"] is False
    j = _get(c, "/api/screener?q=2330&spark=1")
    assert j["items"][0]["have"] == 61 and j["items"][0]["pct60_ex"] is True and j["spark"]["limits"] == []


def test_missing_day_is_null_and_unknown_not_false(bars):
    with store._conn() as c:
        c.execute("DELETE FROM official_daily_bars WHERE market='OTC' AND bar_date=?", (DS[-4],))
    j = _get(bars["c"], "/api/timeline/6488")
    assert j["close"][-4] is None and j["have"] == 69 and "ohlc" not in j["limits"]
    assert j["returns"]["d5"]["pct"] is not None and j["returns"]["d5"]["ex"] is None          # 中間缺一天：無法判斷，不說沒有


def test_owner_keeps_adjusted_history(clean, owner):  # noqa: F811
    ob.record("TSE", "openapi", openapi("TSE", DS[-2]))
    j = _get(owner["c"], "/api/timeline/2330")
    assert j["adj"] == "back" and j["close"][-2] == 139.0 and j["limits"] == [] and j["breaks"] == [] and j["returns"]["m1"]["ex"] is False


# ───────── 類股指數 ─────────
def test_sector_index_saved_by_post_close_jobs(clean, monkeypatch):
    sector_index._reset_for_test()
    fetched = []

    def fetch(kind):
        fetched.append(kind)
        store.set_meta(sector_index.META, {"d": [DS[-1]], "t": [1], "s": {}, "last": {"date": DS[-1]}})
    monkeypatch.setattr(index_contrib, "_fetch_index", fetch)
    monkeypatch.setattr(su, "_expected_latest_date", lambda now=None: DS[-1])
    monkeypatch.setattr(su, "refresh_if_date_stale", lambda: False)
    monkeypatch.setattr(su, "refresh_universe_daily", lambda: None)
    scheduled_jobs.job_refresh_universe()
    scheduled_jobs.job_refresh_universe_if_stale()                                             # 已存就不再連線
    assert fetched == ["openapi"]


# ───────── 不被策略讀取 ─────────
READERS = {"cross_check.py", "quarter_card.py", "engine/adjcmp.py", "official_bars.py", "radar_extra.py", "gap_repair.py", "price_ranks.py", "chip_ranks.py", "ui_data.py", "reasons.py", "my_notify.py", "stock_universe.py", "scheduled_jobs.py"}


def _py_files():
    for base, dirs, files in os.walk(ROOT):
        dirs[:] = [d for d in dirs if d not in ("tests", "docs", "node_modules", "__pycache__") and not d.startswith(".")]
        yield from (os.path.join(base, f) for f in files if f.endswith(".py"))


def test_only_display_code_touches_official_bars():
    """掃描、選股、評分、風控、回測、結算、影子策略都不可讀這張表；新增使用者要先改這裡並經過審查。"""
    seen = set()
    for p in _py_files():
        src, rel = open(p, encoding="utf-8").read(), os.path.relpath(p, ROOT)
        if re.search(r"\bofficial_bars\b(?!_)|official_daily_bars", src) and re.search(r"import official_bars|official_daily_bars|from official_bars", src):
            seen.add(rel)
    assert seen == READERS
    used = {}
    for rel in ("stock_universe.py", "scheduled_jobs.py"):
        tree = ast.parse(open(os.path.join(ROOT, rel), encoding="utf-8").read())
        used[rel] = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == "official_bars"}
    assert used == {"stock_universe.py": {"record"}, "scheduled_jobs.py": {"backfill_step"}}        # 只寫不讀
    for rel in ("scanner.py", "signal_engine.py", "risk_manager.py", "shadow.py", "challenger.py", "backtester.py", "data_fetcher.py", "scheduled_jobs.py"):
        assert not re.search(r"\bui_data\b", open(os.path.join(ROOT, rel), encoding="utf-8").read()), rel     # 也不可繞道顯示層
