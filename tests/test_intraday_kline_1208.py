"""2026-12-08 站主：加權指數「當日 K 線」看盤圖（intraday_kline.py、/api/intraday/kline、44-intraday-kline.js）。
重點：官方每 5 秒資料彙整 1 分 K 的切法、累積量不倒退、備援解析的日期／時間檢查、與官方比對、自動選來源的順序、
抓失敗也快取、休市／開盤前給最近交易日並標日期、前端週期合併與缺量顯示「—」。"""
import json
import os
import subprocess
import time
from datetime import datetime, timedelta, timezone

import pytest

import app as A
import data_fetcher
import intraday_kline as ik
import members
import protect
import realtime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TZ = timezone(timedelta(hours=8))
YMD = "20261208"


def _f(v):
    return f"{v:,.2f}"


def _idx(rows, ymd=YMD, stat="OK"):
    return {"stat": stat, "date": ymd, "title": "115年12月08日 每5秒指數統計",
            "fields": ["時間", "發行量加權股價指數", "未含金融保險股指數"],
            "data": [[t, _f(v), "1.00"] for t, v in rows]}


def _stat(rows, ymd=YMD):
    """rows: (時間, 委買筆, 委買張, 委賣筆, 委賣張, 成交筆, 成交張, 成交金額百萬)"""
    return {"stat": "OK", "date": ymd, "title": "115年12月08日每5秒委託成交統計",
            "fields": ["時間", "累積委託買進筆數", "累積委託買進數量", "累積委託賣出筆數", "累積委託賣出數量",
                       "累積成交筆數", "累積成交數量", "累積成交金額"],
            "data": [[r[0]] + [f"{x:,}" for x in r[1:]] for r in rows]}


IDX = [("09:00:00", 100.0), ("09:00:05", 101.0), ("09:00:30", 103.0), ("09:00:55", 99.0),
       ("09:01:00", 98.0), ("09:01:05", 97.5), ("13:29:55", 110.0), ("13:30:00", 111.0)]
STAT = [("09:00:00", 10, 500, 5, 200, 0, 0, 0), ("09:00:05", 20, 600, 8, 250, 4, 40, 300),
        ("09:00:55", 30, 700, 9, 260, 10, 100, 900), ("09:01:05", 40, 650, 12, 240, 12, 130, 1000),   # 委買張數減少（撤單）是正常的
        ("13:29:55", 50, 800, 20, 300, 20, 200, 1500), ("13:30:00", 60, 900, 25, 310, 30, 400, 2500)]


def test_official_minute_bars_exclude_preopen_and_compute_volume():
    d = ik.parse_official(_idx(IDX), _stat(STAT), YMD)
    b = {x[0]: x for x in d["bars"]}
    assert d["ref_0900"] == 100.0 and d["stat_ok"] is True
    # 09:00 那根：09:00:05～09:00:55（09:00:00 是開盤前的值，不算）
    assert b["09:00"][1:5] == [101.0, 103.0, 99.0, 99.0]
    assert b["09:01"][1:5] == [98.0, 98.0, 97.5, 97.5]
    assert b["13:30"][1:5] == [111.0, 111.0, 111.0, 111.0]          # 收盤只有 13:30:00 一筆
    # 量：該分鐘最後一筆累積值減前一分鐘最後一筆（09:00 從 09:00:00 起算）；金額 百萬 → 億
    assert b["09:00"][5:] == [9.0, 100, 10] and b["09:01"][5:] == [1.0, 30, 2] and b["13:30"][5:] == [10.0, 200, 10]
    assert sum(x[5] for x in d["bars"]) == 25.0                     # 與 13:30 累積金額 2500 百萬一致
    assert d["orders"][-1] == ["13:30", 60, 900, 25, 310, 30, 400, 25.0]


def test_official_cumulative_trade_going_backwards_drops_that_row():
    bad = STAT[:3] + [("09:01:05", 40, 650, 12, 240, 9, 90, 800)] + STAT[4:]
    d = ik.parse_official(_idx(IDX), _stat(bad), YMD)
    assert d["stat_ok"] is False
    b = {x[0]: x for x in d["bars"]}
    assert b["09:01"][5] is None and b["09:01"][1] == 98.0           # K 棒照給，量不給（不補）


def test_official_rejects_wrong_day_and_reports_pending():
    assert ik.parse_official(_idx(IDX, ymd="20261205"), None, YMD) is None
    assert ik.parse_official(_idx([], stat="很抱歉，沒有符合條件的資料!"), None, YMD) == {"bars": [], "orders": [], "pending": True}
    d = ik.parse_official(_idx(IDX), None, YMD)                     # 委託成交統計讀不到：K 棒照給、量為 None
    assert d["bars"] and all(x[5] is None for x in d["bars"]) and d["stat_ok"] is False


def test_official_ignores_out_of_session_and_duplicate_times():
    rows = [("08:59:55", 50.0), ("09:00:05", 101.0), ("09:00:05", 999.0), ("09:00:03", 5.0), ("13:30:05", 1.0), ("9:01:00", 2.0)]
    d = ik.parse_official(_idx(rows), None, YMD)
    assert [x[0] for x in d["bars"]] == ["09:00"] and d["bars"][0][1:5] == [101.0] * 4


def _ts(hm, ymd=YMD):
    d = datetime.strptime(ymd + hm, "%Y%m%d%H:%M").replace(tzinfo=TZ)
    return int(d.timestamp())


def _cnyes(rows):
    return {"statusCode": 200, "data": {"t": [_ts(r[0], *r[6:]) for r in rows], "o": [r[1] for r in rows],
                                        "h": [r[2] for r in rows], "l": [r[3] for r in rows], "c": [r[4] for r in rows],
                                        "v": [r[5] for r in rows]}}


def test_cnyes_parse_closing_auction_and_validation():
    rows = [("13:33", 111.0, 111.0, 111.0, 111.0, 1.0e9), ("13:30", 110.0, 110.0, 110.0, 110.0, None),
            ("09:01", 100.0, 102.0, 99.0, 101.0, 2.5e8), ("09:00", 99.0, 100.0, 98.0, 100.0, 5.0e8),
            ("09:02", 101.0, 100.0, 99.0, 101.0, 1e8),                  # 高 < 收：不收
            ("10:00", 100.0, 101.0, 99.0, 100.0, 1e8, "20261205")]       # 不是這一天：不收
    d = ik.parse_cnyes(_cnyes(rows), YMD)
    assert [x[0] for x in d["bars"]] == ["09:00", "09:01", "13:30"]
    assert d["bars"][0][5] == 5.0 and d["bars"][1][5] == 2.5                # 元 → 億元
    assert d["bars"][-1][1:6] == [111.0, 111.0, 111.0, 111.0, 10.0]      # 13:30 改用 13:31～13:35 的收盤競價那筆
    assert ik.parse_cnyes({"statusCode": 200, "data": {"t": [1], "o": []}}, YMD) is None


def test_yahoo_parse_has_no_volume_and_checks_day():
    ts = [_ts("09:00"), _ts("09:01"), _ts("13:31"), _ts("10:00", "20261205")]
    j = {"chart": {"result": [{"timestamp": ts, "indicators": {"quote": [{
        "open": [100.0, 101.0, 1.0, 1.0], "high": [101.0, 102.0, 1.0, 1.0], "low": [99.0, 100.0, 1.0, 1.0],
        "close": [100.5, None, 1.0, 1.0], "volume": [0, 0, 0, 0]}]}}]}}
    d = ik.parse_yahoo(j, YMD)
    assert d["bars"] == [["09:00", 100.0, 101.0, 99.0, 100.5, None, None, None]]   # 量一律 None（Yahoo 的 0 不是真的 0）


def test_cross_check_against_official_and_mis():
    off = [["09:00", 1, 1, 1, 100.0], ["09:01", 1, 1, 1, 101.0]]
    assert ik.cross_check([["09:00", 1, 1, 1, 100.1]], off)["status"] == "pass"
    assert ik.cross_check([["09:00", 1, 1, 1, 90.0], ["09:01", 1, 1, 1, 91.0]], off)["status"] == "pass"   # 2 根內容忍
    bad = [[f"09:{i:02d}", 1, 1, 1, 90.0] for i in range(10)]
    assert ik.cross_check(bad, [[f"09:{i:02d}", 1, 1, 1, 100.0] for i in range(10)])["status"] == "fail"
    assert ik.cross_check([["10:00", 1, 1, 1, 100.0]], None, {"price": 100.2, "time": "10:00:31"})["status"] == "pass"
    assert ik.cross_check([["10:00", 1, 1, 1, 100.0]], None, {"price": 101.0, "time": "10:00:31"})["status"] == "fail"
    assert ik.cross_check([["10:00", 1, 1, 1, 100.0]], None, None)["status"] == "unknown"


@pytest.fixture
def fake(monkeypatch):
    ik._cache.clear()
    calls = []

    def mk(src, bars, extra=None):
        def f(ymd):
            calls.append(src)
            if isinstance(bars, Exception):
                raise bars
            return dict({"bars": bars}, **(extra or {}))
        monkeypatch.setitem(ik._FETCH, src, f)
    monkeypatch.setattr(ik, "prev_compare", lambda p: None)
    yield mk, calls
    ik._cache.clear()


def _bars(last_hm, base=100.0):
    m0, m1 = 540, int(last_hm[:2]) * 60 + int(last_hm[3:])
    return [[f"{m // 60:02d}:{m % 60:02d}", base, base + 1, base - 1, base, 1.0, 10, 1] for m in range(m0, m1 + 1)]


NOW = datetime(2026, 12, 8, 10, 30, 20, tzinfo=TZ)


def test_auto_prefers_fresh_official_and_does_not_touch_backups(fake):
    mk, calls = fake
    mk("official", _bars("10:30"), {"orders": [["10:30", 1, 2, 3, 4, 5, 6, 7.0]], "stat_ok": True})
    mk("cnyes", _bars("10:30"))
    mk("yahoo", _bars("10:30"))
    d = ik.build(YMD, "auto", now=NOW)
    assert d["source"] == "official" and d["fresh"] and d["orders"] and calls == ["official"]


def test_auto_falls_back_to_cnyes_when_official_pending_and_skips_yahoo(fake):
    mk, calls = fake
    mk("official", [], {"pending": True, "orders": []})
    mk("cnyes", _bars("10:29"))
    mk("yahoo", _bars("10:30"))
    d = ik.build(YMD, "auto", now=NOW)
    assert d["source"] == "cnyes" and d["orders"] is None and calls == ["official", "cnyes"]
    assert d["sources"]["official"]["pending"] is True and "yahoo" not in d["sources"]


def test_auto_skips_backup_that_disagrees_with_mis_and_stale_backup(fake):
    mk, calls = fake
    mk("official", [], {"pending": True})
    mk("cnyes", _bars("10:30", base=200.0))                         # 與 MIS 差很多
    mk("yahoo", _bars("10:30"))
    d = ik.build(YMD, "auto", mis={"price": 100.0, "time": "10:30:05"}, now=NOW)
    assert d["source"] == "yahoo" and d["sources"]["cnyes"]["check"]["status"] == "fail"
    ik._cache.clear()
    mk("cnyes", _bars("10:00"))                                     # 落後 30 分鐘：不夠新
    mk("yahoo", RuntimeError("HTTP 429"))
    d = ik.build(YMD, "auto", now=NOW)
    assert d["source"] == "cnyes" and d["fresh"] is False           # 都不夠新：選最新的一份並標非即時


def test_explicit_source_is_honoured_and_errors_reported(fake):
    mk, calls = fake
    mk("official", _bars("10:30"), {"stat_ok": True})
    mk("yahoo", RuntimeError("HTTP 429（限流）"))
    d = ik.build(YMD, "yahoo", now=NOW)
    assert d["source"] == "yahoo" and d["bars"] == [] and "429" in d["sources"]["yahoo"]["error"]


def test_failures_are_cached_and_old_bars_kept(fake, monkeypatch):
    mk, calls = fake
    mk("cnyes", RuntimeError("timeout"))
    ik.get_source("cnyes", YMD)
    ik.get_source("cnyes", YMD)
    assert calls == ["cnyes"]                                       # 失敗也快取，不連續打
    ik._cache.clear()
    mk("cnyes", _bars("09:05"))
    ik.get_source("cnyes", YMD)
    ik._cache[("cnyes", YMD)]["at"] = 0                             # 過期
    mk("cnyes", RuntimeError("timeout"))
    v = ik.get_source("cnyes", YMD)
    assert len(v["bars"]) == 6 and v["stale_error"] == "timeout"    # 抓失敗不丟上一份好的


def test_fresh_rules():
    assert ik._fresh(_bars("10:28"), YMD, NOW) is True
    assert ik._fresh(_bars("10:26"), YMD, NOW) is False
    after = datetime(2026, 12, 8, 15, 0, tzinfo=TZ)
    assert ik._fresh(_bars("13:29"), YMD, after) is False and ik._fresh(_bars("13:30"), YMD, after) is True


# ── API ──
@pytest.fixture
def cl(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "cid.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "secret-for-test")
    monkeypatch.setenv("OWNER_EMAILS", "boss@example.com")
    monkeypatch.setenv("REQUIRE_LOGIN", "1")
    monkeypatch.setitem(members._ready, "ok", False)
    monkeypatch.setitem(A.app.config, "TESTING", True)
    monkeypatch.setattr(protect, "RATE_LIMIT", 10 ** 6)
    protect.clear_cache()
    members.upsert_member("m-k8", "m-k8@example.com", "測試者")
    c = A.app.test_client()
    c.set_cookie(members.COOKIE, members.sign({"sub": "m-k8", "exp": int(time.time()) + 3600}))
    yield c
    protect.clear_cache()


def test_api_member_can_read_and_date_rules(cl, monkeypatch, fake):
    mk, calls = fake
    seen = []

    def off(ymd):
        seen.append(ymd)
        return {"bars": _bars("13:30") if ymd == "20261205" else _bars("10:30"), "stat_ok": True}
    monkeypatch.setitem(ik._FETCH, "official", off)
    monkeypatch.setattr(data_fetcher, "prev_trading_day", lambda now: (now - timedelta(days=3 if now.weekday() == 0 else 1)).strftime("%Y-%m-%d"))
    # 盤中（週二 10:30）：今天
    monkeypatch.setattr(realtime, "now_tpe", lambda: NOW)
    monkeypatch.setattr(data_fetcher, "get_market_session", lambda: {"session": "open"})
    j = cl.get("/api/intraday/kline").get_json()
    assert j["ok"] and j["date"] == "2026-12-08" and j["is_today"] is True and j["source"] == "official"
    # 開盤前（週二 08:30）：最近一個交易日（週一 12/07），標非今日
    ik._cache.clear()
    monkeypatch.setattr(realtime, "now_tpe", lambda: datetime(2026, 12, 8, 8, 30, tzinfo=TZ))
    j = cl.get("/api/intraday/kline?source=official").get_json()
    assert j["date"] == "2026-12-07" and j["is_today"] is False
    # 休市日（週六）：前一個交易日 12/05（週五）
    monkeypatch.setattr(realtime, "now_tpe", lambda: datetime(2026, 12, 12, 11, 0, tzinfo=TZ))
    monkeypatch.setattr(data_fetcher, "get_market_session", lambda: {"session": "weekend"})
    j = cl.get("/api/intraday/kline?source=bogus").get_json()
    assert j["date"] == "2026-12-11" and j["requested"] == "auto"


def test_api_notices_only_public_market_events_of_that_day(cl, monkeypatch, fake):
    mk, calls = fake
    mk("official", _bars("10:30"), {"stat_ok": True})
    monkeypatch.setattr(realtime, "now_tpe", lambda: NOW)
    monkeypatch.setattr(data_fetcher, "get_market_session", lambda: {"session": "open"})
    from state_store import store
    ts = (NOW - timedelta(minutes=5)).astimezone(timezone.utc).isoformat()
    ev = [{"ts": ts, "kind": "market", "title": "加權指數急跌", "body": "b"},
          {"ts": "2026-12-07T01:00:00+00:00", "kind": "market", "title": "昨天的", "body": ""}]
    got = {}

    def ge(limit=60, public_only=False):
        got["public_only"] = public_only
        return ev
    monkeypatch.setattr(store, "get_events", ge)
    j = cl.get("/api/intraday/kline").get_json()
    assert got["public_only"] is True and [n["title"] for n in j["notices"]] == ["加權指數急跌"] and j["notices"][0]["time"] == "10:25"


def test_route_is_member_get_and_not_shared_cached():
    assert "/api/intraday/kline" in protect.MEMBER_GET_RULES
    assert "/api/intraday/kline" not in protect._CACHE_TTL          # 回應隨 source 參數不同；模組自己有快取


# ── 前端：週期合併、指標、缺量顯示 ──
def _js(code):
    with open(os.path.join(ROOT, "templates", "dashboard", "44-intraday-kline.js"), encoding="utf-8") as f:
        src = f.read()
    stub = "const localStorage={getItem:()=>null,setItem:()=>{}};"
    r = subprocess.run(["node", "-e", stub + src + code], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_frontend_aggregate_5min_and_volume_gap():
    bars = [["09:00", 10, 12, 9, 11, 1, 10, 1], ["09:01", 11, 13, 10, 12, 2, 20, 1], ["09:04", 12, 12, 8, 9, None, None, None],
            ["09:05", 9, 9, 9, 9, 1, 1, 1], ["13:30", 20, 20, 20, 20, 5, 5, 5]]
    out = _js(f"process.stdout.write(JSON.stringify(k8Agg({json.dumps(bars)},5)))")
    assert [(b["t"], b["o"], b["h"], b["l"], b["c"], b["v"]) for b in out] == [
        ("09:00", 10, 13, 8, 9, None), ("09:05", 9, 9, 9, 9, 1), ("13:30", 20, 20, 20, 20, 5)]   # 缺一分鐘量 → 整段「—」


def test_frontend_indicators_warmup_and_values():
    out = _js("const c=[...Array(40)].map((_,i)=>100+i);process.stdout.write(JSON.stringify({ma:k8Sma(c,5),m:k8Macd(c),r:k8Rsi(c,6),"
              "k:k8Kd(c.map(x=>({h:x+1,l:x-1,c:x})))}))")
    assert out["ma"][3] is None and out["ma"][4] == 102
    assert out["m"][24]["dif"] is None and out["m"][25]["dif"] is not None and out["m"][32]["dea"] is None and out["m"][33]["dea"] is not None
    assert out["r"][5] is None and out["r"][6] == 100                # 只漲不跌 RSI=100
    assert out["k"][7] is None and out["k"][8]["k"] > 50


def test_dashboard_built_with_kline_and_card_title():
    with open(os.path.join(ROOT, "templates", "dashboard.html"), encoding="utf-8") as f:
        html = f.read()
    assert "function k8Html(" in html and "加權指數 · 當日 K 線" in html and "#m6-kcard.k8-on .m6-line{display:none}" in html
