"""2026-12-08 站主核准：MIS 被限流時，盤中全市場快照改用 Yahoo 股市補（只供畫面，不寫入定案日 K）。"""
from datetime import datetime

import pytest
import pytz

import realtime
import yahoo_quotes as yq

TZ = pytz.timezone("Asia/Taipei")

CLASS_HTML = "".join(
    f'<a href="/class-quote?sectorId={sid}&amp;exchange={ex}" class="x">{name}</a>'
    for ex, sid, name in [("TAI", "1", "水泥"), ("TAI", "24", "半導體"), ("TAI", "31", "市認購"), ("TAI", "32", "市認售"),
                          ("TAI", "39", "市牛證"), ("TWO", "165", "櫃認購"), ("TWO", "153", "櫃半導體")]
    + [("TAI", str(100 + i), f"類{i}") for i in range(20)])


def _row(sym, price="24.35", t="2026-12-08T04:12:30Z", vol="5765000"):
    lu, ld = "26.4", "21.6"
    try:
        if float(price) > 26.4:                  # 高價股的假資料：漲跌停跟著成交價走（昨收 24 對不上，會被丟掉）
            lu, ld = str(round(float(price) * 1.1, 1)), str(round(float(price) * 0.9, 1))
    except ValueError:
        pass
    return {"symbol": sym, "symbolName": "x", "price": {"raw": price}, "regularMarketPreviousClose": {"raw": "24.00"},
            "regularMarketOpen": {"raw": "24.1"}, "regularMarketDayHigh": {"raw": "24.5"}, "regularMarketDayLow": {"raw": "24.0"},
            "limitUpPrice": {"raw": lu}, "limitDownPrice": {"raw": ld}, "regularMarketTime": t, "volume": vol}


def test_parse_sectors_skips_warrants():
    lst = yq.parse_sectors(CLASS_HTML)
    names = [n for _e, _s, n in lst]
    assert "水泥" in names and "櫃半導體" in names
    assert not any(k in "".join(names) for k in ("認購", "認售", "牛證"))


def test_parse_row_taipei_time_lots_and_missing_price():
    q = yq.parse_row(_row("1101.TW"), "2026-12-08")
    assert q["code"] == "1101" and q["market"] == "TSE" and q["date"] == "2026-12-08" and q["time"] == "12:12:30"
    assert q["price"] == 24.35 and q["volume_lots"] == 5765 and q["change"] == 0.35
    assert q["source"].startswith("Yahoo")
    n = yq.parse_row(_row("6488.TWO", price="-", t=None, vol="0"), "2026-12-08")
    assert n["price"] is None and n["date"] is None and n["vol_zero"] is True and n["change_pct"] is None
    assert yq.parse_row(_row("^TWII"), "2026-12-08") is None
    assert yq.parse_row(_row("03045P.TW"), "2026-12-08")["code"] == "03045P"   # 只比對要求清單，權證列由呼叫端過濾


class _Resp:
    def __init__(self, code=200, js=None, text=""):
        self.status_code, self._js, self.text = code, js, text

    def json(self):
        if self._js is None:
            raise ValueError("not json")
        return self._js


class _Sess:
    """假 Yahoo。lists=None：指定代號查詢一律失敗（HTTP 500），測試改走類股掃描；給 {代號.市場: 列} 就照代號回。"""
    def __init__(self, pages, fail=False, lists=None):
        self.pages, self.fail, self.urls, self.lists, self.list_urls = pages, fail, [], lists, []

    def get(self, url, **k):
        if url.startswith(yq.LIST_URL):
            self.list_urls.append(url)
            if self.lists is None or self.fail:
                return _Resp(code=500, text="err")
            return _Resp(js=[self.lists[sym] for sym in url[len(yq.LIST_URL):].split(",") if sym in self.lists])
        self.urls.append(url)
        if url == yq.CLASS_URL:
            return _Resp(text=CLASS_HTML)
        if self.fail:
            return _Resp(code=429, text="Too Many Requests")
        return _Resp(js=self.pages.get(url.split("StockServices.getClassQuotes;")[1], {"list": [], "pagination": {"nextOffset": None}}))


def _fresh(monkeypatch):
    monkeypatch.setattr(yq, "_sectors_cache", {"date": None, "list": None})
    monkeypatch.setattr(yq.time, "sleep", lambda s: None)
    monkeypatch.setenv("YAHOO_FALLBACK", "1")
    monkeypatch.setattr(yq, "_block", {"until": 0.0, "why": None})
    monkeypatch.setattr(yq, "_inflight", {"n": 0})
    monkeypatch.setattr(yq, "_absent", {})                # 12/09：找不到代號的記錄每個測試各自從空開始


def test_fetch_market_paginates_stops_early_and_skips_warrant_sectors(monkeypatch):
    _fresh(monkeypatch)
    pages = {"exchange=TAI;offset=0;sectorId=1": {"list": [_row("1101.TW")], "pagination": {"nextOffset": "30"}},
             "exchange=TAI;offset=30;sectorId=1": {"list": [_row("1102.TW")], "pagination": {"nextOffset": None}},
             "exchange=TAI;offset=0;sectorId=24": {"list": [_row("2330.TW", price="2125")], "pagination": {"nextOffset": None}}}
    s = _Sess(pages)
    out = yq.fetch_market(["1101", "1102", "2330"], "2026-12-08", session=s)
    assert set(out) == {"1101", "1102", "2330"} and out["2330"]["price"] == 2125
    assert not any("sectorId=31" in u or "sectorId=165" in u for u in s.urls)
    assert len(s.urls) == 4                      # 類股頁 1 次＋3 頁；全部拿到就不再掃其他類股


def test_fetch_market_page_loop_guard_and_disable(monkeypatch):
    _fresh(monkeypatch)
    loop = {"exchange=TAI;offset=0;sectorId=1": {"list": [_row("1101.TW")], "pagination": {"nextOffset": "0"}}}
    s = _Sess(loop)
    yq.fetch_market(["1101", "9999"], "2026-12-08", session=s, budget_sec=30)
    assert sum("sectorId=1;" in u or u.endswith("sectorId=1") for u in s.urls) == 1   # 同一 offset 不重複翻頁
    monkeypatch.setenv("YAHOO_FALLBACK", "0")
    assert yq.fetch_market(["1101"], "2026-12-08", session=_Sess({})) == {}


def test_fetch_market_stops_after_three_failures(monkeypatch):
    _fresh(monkeypatch)
    s = _Sess({}, fail=True)                     # 代號查詢 500 → 改掃類股；類股回 429（明確拒絕）→ 立刻停，且跨輪冷卻
    assert yq.fetch_market(["1101"], "2026-12-08", session=s) == {}
    assert len(s.list_urls) == 1 and len(s.urls) == 1 + 1
    assert yq._block["until"] > yq.time.time() and "429" in yq._block["why"]
    s2 = _Sess({}, fail=True)
    assert yq.fetch_market(["1101"], "2026-12-08", session=s2) == {}
    assert s2.list_urls == [] and s2.urls == [] and yq._stats["last_mode"] == "blocked"   # 冷卻中：一個請求都不送


def test_fetch_market_stops_after_three_plain_failures(monkeypatch):
    _fresh(monkeypatch)

    class _S500(_Sess):
        def get(self, url, **k):
            if url.startswith(yq.LIST_URL) or url == yq.CLASS_URL:
                return super().get(url, **k)
            self.urls.append(url)
            return _Resp(code=500, text="err")
    s = _S500({})
    assert yq.fetch_market(["1101"], "2026-12-08", session=s) == {}
    assert len(s.urls) == 1 + 3                  # 一般錯誤（不是拒絕）：類股頁＋連續 3 次失敗就停
    assert yq._block["until"] == 0.0


def test_blocked_retry_after_and_html_challenge(monkeypatch):
    _fresh(monkeypatch)

    class _R:
        def __init__(self, code, headers):
            self.status_code, self.headers = code, headers
    for r, sec in [(_R(429, {"Retry-After": "900"}), 900), (_R(403, {}), yq._BLOCK_SEC),
                   (_R(200, {"Content-Type": "text/html; charset=utf-8"}), yq._BLOCK_SEC)]:
        try:
            yq._check_block(r)
            raise AssertionError("應該擋下")
        except yq.Blocked as e:
            assert e.args[1] == sec
    yq._check_block(_R(200, {"Content-Type": "application/json"}))
    yq._check_block(_R(500, {}))                 # 一般錯誤交給呼叫端計數


def test_inflight_cap_refuses_new_requests(monkeypatch):
    _fresh(monkeypatch)
    monkeypatch.setattr(yq, "_inflight", {"n": yq._POOL_MAX})
    try:
        yq._get(object(), "https://x", yq.time.time() + 30)
        raise AssertionError("應該拒絕")
    except RuntimeError as e:
        assert "卡著" in str(e)
    assert yq._inflight["n"] == yq._POOL_MAX


def test_price_outside_limits_rejected_and_wide_candidates():
    x = dict(_row("1101.TW"), price={"raw": "30"})     # 漲停 26.4，成交 30：欄位矛盾
    q = yq.parse_row(x, "2026-12-08")
    assert q["price"] is None and not yq.usable(q, "2026-12-08")
    assert yq.prev_matches_limits(10.0, 11.0, 9.0) and yq.prev_matches_limits(1.0, 1.1, 0.9)
    assert yq._is_zero(yq.Decimal("1e-400")) is False and yq._is_zero(yq.Decimal("0")) is True


def _snap_env(monkeypatch, hm, mis, yahoo):
    monkeypatch.setattr(realtime, "now_tpe", lambda: TZ.localize(datetime(2026, 12, 8, hm // 60, hm % 60)))
    monkeypatch.setattr(realtime, "fetch_mis", lambda pairs, workers=3, **k: dict(mis))
    monkeypatch.setattr(realtime, "fetch_indices", lambda *a, **k: {})
    monkeypatch.setattr(realtime, "_load_exdiv_today", lambda today: set())   # 12/09：除權息名單不連網
    monkeypatch.setattr("freshness.expected_date", lambda h, now=None, **k: "2026-12-07")
    called = {}

    called["t_start"] = realtime.time.time()

    def _fm(want, today, **k):
        called["deadline"] = k.get("deadline")
        called["want"] = sorted(want)
        return dict(yahoo)
    monkeypatch.setattr(yq, "fetch_market", _fm)
    return called


def _yq(code, date="2026-12-08", price=24.35):
    q = yq.parse_row(_row(f"{code}.TW", price=str(price)), "2026-12-08")
    q["date"] = date
    q["time"] = "10:58:30"          # 早於快照測試的「現在」（11:00）且落後不到 10 分鐘（活躍股單檔新鮮度；Codex 12/08 第 8、10 輪）
    return q


# 底表帶官方上一交易日收盤 24.0：備援列必須逐檔核對官方昨收才收（Codex 12/08 第 7 輪）
UNI = [{"code": c, "market": "TSE", "close": 24.0, "quote_date": "2026-12-07"} for c in ("1101", "1102", "2330", "2317")]


def test_snapshot_fills_missing_from_yahoo_and_marks_source(monkeypatch):
    mis = {"2330": {"code": "2330", "price": 2125.0, "prev_close": 2100.0, "volume_lots": 1, "time": "12:00:00",
                    "date": "2026-12-08", "source": "證交所 MIS"}}
    called = _snap_env(monkeypatch, 11 * 60, mis, {"1101": _yq("1101"), "1102": _yq("1102", date="2026-12-05")})
    snap = realtime.snapshot(UNI)
    assert called["want"] == ["1101", "1102", "2317"]            # 只補 MIS 沒回的
    assert snap["n_yahoo"] == 1 and snap["n_mis"] == 1 and snap["n_mis_today"] == 1
    # quotes 只放 MIS；Yahoo 補的另放 quotes_yahoo（其他讀快照的程式預設看不到 Yahoo）
    assert "1101" not in snap["quotes"] and snap["quotes_yahoo"]["1101"][0] == 24.35 and len(snap["quotes"]["2330"]) == 11
    assert "1102" not in snap["quotes_yahoo"]                      # 不是今天的不收
    assert called["deadline"] is not None and called["deadline"] - called["t_start"] <= 231


def test_snapshot_no_yahoo_when_mis_ok_or_after_close(monkeypatch):
    mis = {c: {"code": c, "price": 10.0, "prev_close": 10.0, "volume_lots": 1, "time": "12:00:00", "date": "2026-12-08"}
           for c in ("1101", "1102", "2330", "2317")}
    called = _snap_env(monkeypatch, 11 * 60, mis, {"2317": _yq("2317")})
    assert realtime.snapshot(UNI)["n_yahoo"] == 0 and "want" not in called    # MIS 全部有今天報價：不叫 Yahoo
    called = _snap_env(monkeypatch, 14 * 60 + 5, {}, {"2317": _yq("2317")})
    assert realtime.snapshot(UNI)["n_yahoo"] == 0 and "want" not in called    # 14:00 之後不補
    called = _snap_env(monkeypatch, 13 * 60 + 35, {}, {"2317": dict(_yq("2317"), time="13:30:00")})
    snap = realtime.snapshot(UNI)                                             # 收盤後到 14:00：畫面照補收盤價
    assert snap["n_yahoo"] == 1 and snap["quotes"] == {} and "2317" in snap["quotes_yahoo"]
    # 收盤後來源還沒處理收盤撮合（成交時間停在 13:2x 前）：不可當收盤價（Codex 12/08 第 6 輪）
    _snap_env(monkeypatch, 13 * 60 + 35, {}, {"2317": dict(_yq("2317"), time="13:20:00")})
    assert realtime.snapshot(UNI)["n_yahoo"] == 0


def test_final_bars_exclude_yahoo_rows(monkeypatch):
    import scheduled_jobs

    class _St:
        def __init__(self):
            self.meta = {}

        def get_meta(self, k, d=None):
            return self.meta.get(k, d)

        def set_meta(self, k, v):
            self.meta[k] = v
            return True
    st = _St()
    import state_store
    monkeypatch.setattr(state_store, "store", st)
    import stock_universe
    monkeypatch.setattr(stock_universe, "build_full_universe", lambda *a, **k: UNI)
    snap = {"at": 0, "n_req": 4, "n_ok": 4, "n_missing": 0, "secs": 1, "breadth": {}, "indices": {}, "coverage": 1.0,
            "completeness": 1.0, "n_req_ok": 4, "n_mis": 3, "n_mis_today": 3, "n_yahoo": 1,
            "quotes": {c: [10.0, 10.0, 5, "13:30:00", "2026-12-08", 11.0, 9.0, 10.0, 10.5, 9.5] for c in ("1101", "1102", "2330")},
            "quotes_yahoo": {"2317": [10.0, 10.0, 5, "13:30:00", "2026-12-08", 11.0, 9.0, 10.0, 10.5, 9.5]}}
    monkeypatch.setattr(realtime, "snapshot", lambda uni: snap)
    monkeypatch.setattr(realtime, "now_tpe", lambda: TZ.localize(datetime(2026, 12, 8, 13, 40)))
    monkeypatch.setattr(scheduled_jobs, "_mis_low_check", lambda *a: None)
    scheduled_jobs._take_snapshot(save_live=False, save_bars=True)
    assert set(st.meta["day_bars_mis"]["bars"]) == {"1101", "1102", "2330"}


def test_no_alert_when_yahoo_fills_1224(monkeypatch, caplog):
    """2026-12-24 站主指示：備援補到九成以上，使用者畫面正常，不發通知（12/22～12/23 每 30 分鐘誤發一次）。"""
    import scheduled_jobs
    sent = []
    monkeypatch.setattr(scheduled_jobs, "_alert_once", lambda key, msg, *a, **k: sent.append(msg))
    monkeypatch.setitem(scheduled_jobs._MIS_LOW, "streak", 0)
    snap = {"n_ok": 2300, "n_req": 2306, "coverage": 0.97, "n_mis": 0, "n_mis_today": 0, "n_yahoo": 2300, "mis_skipped": True}
    now = TZ.localize(datetime(2026, 12, 8, 11, 0))
    with caplog.at_level("WARNING"):
        scheduled_jobs._mis_low_check(snap, now)
        scheduled_jobs._mis_low_check(snap, now)
    assert sent == [] and "備援補 2300 檔" in caplog.text
    assert scheduled_jobs._snapshot_users_ok(snap) == (True, "")


def test_non_json_error_records_type_and_title_only(monkeypatch):
    class R:
        status_code = 200
        headers = {"Content-Type": "text/html; charset=utf-8"}
        text = "<html><head><title>Request Rejected</title></head><body>support id 12345 token=abc</body></html>"

        def json(self):
            raise ValueError("x")
    monkeypatch.setattr(realtime, "_get_session", lambda: type("S", (), {"get": lambda self, *a, **k: R()})())
    monkeypatch.setattr(realtime, "_mis_throttle", lambda: None)
    monkeypatch.setattr(realtime.time, "sleep", lambda s: None)
    monkeypatch.setitem(realtime._stats, "mis_breaker_until", None)
    monkeypatch.setitem(realtime._stats, "mis_consec_fail", 0)
    realtime._fetch_batch(["tse_2330.tw"])
    err = realtime._stats["last_error"]
    assert "Request Rejected" in err and "text/html" in err and "token=abc" not in err and "12345" not in err
    monkeypatch.setitem(realtime._stats, "mis_breaker_until", None)
    assert realtime._MIS_COOLDOWN_MAX_SESSION == 300          # 盤中冷卻不動（與風控取價共用斷路器，Codex 12/08）


def test_fetch_market_only_today_trades_and_no_overwrite(monkeypatch):
    _fresh(monkeypatch)
    pages = {"exchange=TAI;offset=0;sectorId=1": {"list": [_row("1101.TW", t="2026-12-05T05:30:00Z"),
                                                           _row("1102.TW", price="-")],
                                                  "pagination": {"nextOffset": None}},
             "exchange=TAI;offset=0;sectorId=24": {"list": [_row("1101.TW", price="25"), _row("2330.TW")],
                                                   "pagination": "weird"},
             "exchange=TAI;offset=0;sectorId=100": {"list": [_row("2330.TW", t="2026-12-05T05:30:00Z")],
                                                    "pagination": {"nextOffset": None}}}
    out = yq.fetch_market(["1101", "1102", "2330"], "2026-12-08", session=_Sess(pages), budget_sec=30)
    assert out["1101"]["price"] == 25                 # 舊日列不算、也不讓它停止搜尋；後面的今日列才收
    assert out["2330"]["date"] == "2026-12-08"         # 今日列不被後面的舊列覆蓋
    assert "1102" not in out                           # 今天沒成交價不收


def test_fetch_market_bad_numbers_and_deadline(monkeypatch):
    _fresh(monkeypatch)
    bad = dict(_row("1101.TW"), volume="Infinity", regularMarketPreviousClose={"raw": "-3"})
    pages = {"exchange=TAI;offset=0;sectorId=1": {"list": [bad, _row("1102.TW")], "pagination": {"nextOffset": None}}}
    out = yq.fetch_market(["1101", "1102"], "2026-12-08", session=_Sess(pages))
    assert "1101" not in out and out["1102"]["price"] == 24.35      # 量是無限大（等於不知道）：不收
    q = yq.parse_row(bad, "2026-12-08")
    assert q["volume_lots"] is None and q["prev_close"] is None
    s = _Sess(pages)
    assert yq.fetch_market(["1101"], "2026-12-08", session=s, deadline=yq.time.time() - 1) == {}
    assert not any("getClassQuotes" in u for u in s.urls)   # 已過期：不送報價請求


# ---- Claude 審查 12/08 第 2 輪 ----

def test_parse_sectors_param_order_and_nested_name():
    html = ('<a class="a" href="/class-quote?exchange=TAI&amp;sectorId=40"><span>半導體</span></a>'
            '<a href="/class-quote?sectorId=99&exchange=TWO"><div><b>上櫃認購</b></div></a>')
    assert yq.parse_sectors(html) == [("TAI", "40", "半導體")]


def test_parse_row_time_formats_and_utc_day_cross():
    q = yq.parse_row(_row("2330.TW", t="2026-12-08T05:18:53.120Z"), "2026-12-08")
    assert (q["date"], q["time"]) == ("2026-12-08", "13:18:53")
    q = yq.parse_row(_row("2330.TW", t="2026-12-08T13:18:53+08:00"), "2026-12-08")
    assert (q["date"], q["time"]) == ("2026-12-08", "13:18:53")
    q = yq.parse_row(_row("2330.TW", t="2026-12-07T16:30:00Z"), "2026-12-08")
    assert (q["date"], q["time"]) == ("2026-12-08", "00:30:00")
    assert yq.parse_row(_row("2330.TW", t="2026-12-08T05:18:53"), "2026-12-08")["date"] is None   # 沒時區不猜


def test_prev_close_dropped_when_not_matching_limits():
    # 除權息日：漲跌停以參考價 20 計（22／18），Yahoo 昨收 24 對不上 → 昨收留空、漲跌不算
    x = dict(_row("1101.TW"), limitUpPrice={"raw": "22"}, limitDownPrice={"raw": "18"}, price={"raw": "21"})
    q = yq.parse_row(x, "2026-12-08")
    assert q["prev_close"] is None and q["change_pct"] is None and q["price"] == 21
    assert yq.parse_row(_row("1101.TW"), "2026-12-08")["prev_close"] == 24.0     # 一致時照用


def test_usable_needs_volume_today():
    assert yq.usable(yq.parse_row(_row("1101.TW"), "2026-12-08"), "2026-12-08")
    assert not yq.usable(yq.parse_row(_row("1101.TW", vol="0"), "2026-12-08"), "2026-12-08")   # 今天時間但沒量
    q = yq.parse_row(_row("1101.TW", vol="500"), "2026-12-08")                                   # 零股：不到 1 張
    assert yq.usable(q, "2026-12-08") and q["volume_lots"] == 0 and q["vol_zero"] is False


def test_fetch_market_stops_when_all_wanted_codes_seen(monkeypatch):
    _fresh(monkeypatch)
    pages = {"exchange=TAI;offset=0;sectorId=1": {"list": [_row("1101.TW", vol="0"), _row("1102.TW")],
                                                  "pagination": {"nextOffset": None}}}
    s = _Sess(pages)
    out = yq.fetch_market(["1101", "1102"], "2026-12-08", session=s)
    assert set(out) == {"1102"}
    assert sum("getClassQuotes" in u for u in s.urls) == 1        # 兩檔都回過了（一檔沒量）：不再掃其他類股


def test_snapshot_skips_yahoo_when_no_time_left(monkeypatch):
    called = _snap_env(monkeypatch, 11 * 60, {}, {"1101": _yq("1101")})
    t = [1000.0]
    monkeypatch.setattr(realtime.time, "time", lambda: t[0])
    monkeypatch.setattr(realtime, "fetch_mis", lambda pairs, workers=3, **k: (t.__setitem__(0, 1215.0), {})[1])
    snap = realtime.snapshot(UNI)
    assert "want" not in called and snap["n_yahoo"] == 0          # MIS 已耗 215 秒：剩不到 20 秒就不叫 Yahoo


def test_snapshot_fetches_indices_before_yahoo(monkeypatch):
    order = []
    _snap_env(monkeypatch, 11 * 60, {}, {})
    monkeypatch.setattr(realtime, "fetch_indices", lambda *a, **k: order.append("idx") or {})
    monkeypatch.setattr(yq, "fetch_market", lambda *a, **k: order.append("yahoo") or {})
    realtime.snapshot(UNI)
    assert order == ["idx", "yahoo"]


def test_live_universe_backup_only_when_requested(monkeypatch):
    import stock_universe as su
    base = [{"code": c, "market": "TSE", "close": 10.0, "quote_date": "2026-12-05"} for c in ("1101", "2330")]
    monkeypatch.setattr(su, "build_full_universe", lambda force_refresh=False: [dict(x) for x in base])
    monkeypatch.setattr(realtime, "now_tpe", lambda: TZ.localize(datetime(2026, 12, 8, 11, 0)))
    row = [11.0, 10.0, 5, "11:00:00", "2026-12-08", 11.0, 9.0, 10.0, 11.0, 10.0]
    monkeypatch.setattr(su, "_get_live_snapshot", lambda: {"at": 1, "secs": 1, "quotes": {"2330": list(row)},
                                                           "quotes_yahoo": {"1101": list(row)}})
    plain = {r["code"]: r for r in su.build_live_universe()}
    assert plain["1101"]["close"] == 10.0 and not plain["1101"].get("live")       # 預設只用 MIS 官方
    assert plain["2330"]["close"] == 11.0 and "live_source" not in plain["2330"]
    shown = {r["code"]: r for r in su.build_live_universe(include_backup=True)}
    assert shown["1101"]["close"] == 11.0 and shown["1101"]["live_source"] == "yahoo"
    assert "live_source" not in shown["2330"]


def test_frontend_and_overview_label_yahoo_source():
    from tests._appsrc import app_source
    src = app_source()
    assert '"n_yahoo": len(yahoo_codes(snap))' in src
    js = open("templates/dashboard/36-market-overview.js", encoding="utf-8").read()
    assert "檔由 Yahoo 股市" in js and "檔由富果" in js and "檔由鉅亨網" in js
    k8 = open("templates/dashboard/44-intraday-kline.js", encoding="utf-8").read()     # 12/27：說明從隱藏區塊移到看得到的盤中看盤欄
    assert "${_bkList(ov)}備援補" in k8 and "漲跌家數含其中 ${_bkBr(ov)} 檔股票" in k8
    assert "(+d.n_cnyes_breadth||0)+(+d.n_yahoo_breadth||0)+(+d.n_fugle_breadth||0)" in js
    assert "MIS 限流，其中" not in js + k8                              # 只知道 MIS 報價不足，不一定是限流


# ---- Codex 審查 12/08 第 2 輪 ----

def test_prev_must_reproduce_both_limits():
    assert yq.prev_matches_limits(100.0, 110.0, 90.0)
    assert not yq.prev_matches_limits(101.0, 110.0, 90.0)           # 參考價其實是 100：昨收 101 不收
    assert not yq.prev_matches_limits(100.0, 110.0, None)           # 缺一邊無法確認
    assert yq.prev_matches_limits(9.5, 10.45, 8.55)                 # 跨 10 元升降單位
    assert yq.prev_matches_limits(2140.0, 2350.0, 1930.0)           # 12/08 台積電實測
    assert yq.prev_matches_limits(40.0, 44.0, 36.0)
    q = yq.parse_row(dict(_row("1101.TW"), regularMarketPreviousClose={"raw": "24.2"}), "2026-12-08")
    assert q["prev_close"] is None and q["change_pct"] is None and q["price"] == 24.35


def test_old_format_snapshot_isolated_by_default(monkeypatch):
    import stock_universe as su
    base = [{"code": c, "market": "TSE", "close": 10.0, "quote_date": "2026-12-05"} for c in ("1101", "2330")]
    monkeypatch.setattr(su, "build_full_universe", lambda force_refresh=False: [dict(x) for x in base])
    monkeypatch.setattr(realtime, "now_tpe", lambda: TZ.localize(datetime(2026, 12, 8, 11, 0)))
    row = [11.0, 10.0, 5, "11:00:00", "2026-12-08", 11.0, 9.0, 10.0, 11.0, 10.0]
    monkeypatch.setattr(su, "_get_live_snapshot", lambda: {"at": 1, "secs": 1, "quotes": {"2330": list(row),
                                                                                         "1101": list(row) + ["yahoo"]}})
    plain = {r["code"]: r for r in su.build_live_universe()}
    assert plain["1101"]["close"] == 10.0 and plain["2330"]["close"] == 11.0
    shown = {r["code"]: r for r in su.build_live_universe(include_backup=True)}
    assert shown["1101"]["live_source"] == "yahoo"


def test_early_stop_waits_for_valid_row_on_later_page(monkeypatch):
    _fresh(monkeypatch)
    pages = {"exchange=TAI;offset=0;sectorId=1": {"list": [_row("1101.TW", t="2026-12-05T05:30:00Z")],
                                                  "pagination": {"nextOffset": 30}},
             "exchange=TAI;offset=30;sectorId=1": {"list": [_row("1101.TW", price="25")], "pagination": {"nextOffset": None}}}
    out = yq.fetch_market(["1101"], "2026-12-08", session=_Sess(pages))
    assert out["1101"]["price"] == 25


def test_expired_deadline_skips_cold_sector_page(monkeypatch):
    _fresh(monkeypatch)
    s = _Sess({})
    assert yq.fetch_market(["1101"], "2026-12-08", session=s, deadline=yq.time.time() + 5) == {}
    assert s.urls == []                                           # 剩不到一個請求的時間：連類股頁都不抓


def test_volume_raw_object_and_bad_pagination(monkeypatch):
    q = yq.parse_row(dict(_row("1101.TW"), volume={"raw": 5765000}), "2026-12-08")
    assert q["volume_lots"] == 5765 and yq.usable(q, "2026-12-08")
    _fresh(monkeypatch)
    closed = []
    pages = {"exchange=TAI;offset=0;sectorId=1": {"list": [_row("1101.TW")], "pagination": {"nextOffset": float("inf")}}}
    sess = _Sess(pages)
    monkeypatch.setattr(yq.requests, "Session", lambda: type("S", (), {"get": sess.get, "close": lambda self: closed.append(1)})())
    out = yq.fetch_market(["1101", "1102"], "2026-12-08")
    assert out["1101"]["price"] == 24.35 and closed == [1]        # 分頁值異常：保留已抓到的、連線有關


def test_sectors_single_quoted_href():
    assert yq.parse_sectors("<a href='/class-quote?sectorId=40&exchange=TAI'>半導體</a>") == [("TAI", "40", "半導體")]


def test_breadth_traded_without_prev_is_unknown_not_no_trade():
    b = realtime.compute_breadth({"1101": {"date": "2026-12-08", "price": 10.0, "prev_close": None},
                                  "1102": {"date": "2026-12-08", "price": None, "prev_close": 10.0, "vol_zero": True},
                                  "1103": {"date": "2026-12-08", "price": None, "prev_close": 10.0, "volume_lots": 5},
                                  "1104": {"date": "2026-12-08", "price": None, "prev_close": 10.0}}, today="2026-12-08")
    assert b["unknown"] == 3 and b["no_trade"] == 1              # 只有確認 0 量才算沒成交；有量缺價、價量都缺是未知


def test_ranking_rows_carry_backup_flag():
    import app as A
    assert A._rk_row({"code": "1101", "close": 10, "volume_lots": 1, "live_source": "yahoo"})["backup"] is True
    assert A._rk_row({"code": "1101", "close": 10, "volume_lots": 1})["backup"] is False


# ---- Codex 審查 12/08 第 3 輪 ----

def test_prev_ambiguous_reference_rejected():
    assert not yq.prev_matches_limits(92.0, 101.0, 82.8)          # 91.9 與 92.0 都推出 101.0／82.8：無法確定
    assert not yq.prev_matches_limits(91.9, 101.0, 82.8)


def test_market_must_match_when_given(monkeypatch):
    _fresh(monkeypatch)
    pages = {"exchange=TAI;offset=0;sectorId=1": {"list": [_row("1101.TWO"), _row("1102.TW")], "pagination": {"nextOffset": None}}}
    out = yq.fetch_market({"1101": "TSE", "1102": "TSE"}, "2026-12-08", session=_Sess(pages))
    assert set(out) == {"1102"}                                   # 1101 要的是上市，上櫃列不收


def test_slow_body_cut_at_deadline(monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(yq.time, "time", lambda: clock[0])

    class R:
        status_code = 200
        closed = False

        def iter_content(self, n):
            for _ in range(10):
                clock[0] += 5                                     # 每塊 5 秒，慢速回傳
                yield b"x"

        def close(self):
            R.closed = True
    sess = type("S", (), {"get": lambda self, url, **k: R()})()
    import pytest
    with pytest.raises(RuntimeError):
        yq._get(sess, "u", 1012.0)
    assert R.closed and clock[0] <= 1020                          # 超過期限就中止，不等整份讀完


def test_overview_reports_yahoo_counts_and_breadth_freshness(monkeypatch):
    import app as A
    import state_store
    _o = {"close": 24.0, "quote_date": "2026-12-07"}
    uni = [{"code": "1101", "market": "TSE", **_o}, {"code": "1102", "market": "TSE", **_o},
           {"code": "0050", "market": "TSE", "is_etf": True, **_o}, {"code": "2330", "market": "TSE", **_o}]
    nop = dict(_yq("1102"), prev_close=None)
    _snap_env(monkeypatch, 11 * 60, {}, {"1101": _yq("1101"), "1102": nop, "0050": _yq("0050")})
    snap = realtime.snapshot(uni)
    assert snap["n_yahoo"] == 3 and snap["breadth"]["n_yahoo"] == 1 and snap["breadth"]["unknown"] == 1
    snap["at"] = realtime.time.time()
    monkeypatch.setattr(state_store, "store", type("St", (), {"get_meta": lambda self, k, d=None: snap if k == "intraday_snapshot" else d})())
    monkeypatch.setattr(realtime, "now_tpe", lambda: datetime.now(TZ))
    with A.app.test_request_context("/api/intraday/overview"):
        d = A.api_intraday_overview().get_json()
    assert d["n_yahoo"] == 3 and d["n_yahoo_breadth"] == 1 and d["breadth_fresh"] is True and d["fresh"] is False


# ---- 無縫銜接（站主 12/08）＋ Codex 第 4 輪 ----

def test_symbol_batches_fill_only_missing_and_no_sweep(monkeypatch):
    _fresh(monkeypatch)
    monkeypatch.setattr(yq, "_BATCH", 2)
    lists = {"1101.TW": _row("1101.TW"), "1102.TW": _row("1102.TW"), "6488.TW": _row("6488.TWO", price="541")}
    s = _Sess({}, lists=lists)
    out = yq.fetch_market({"1101": "TSE", "1102": "TSE", "6488": "TSE"}, "2026-12-08", session=s)
    assert set(out) == {"1101", "1102"}                           # 6488 要上市，Yahoo 回上櫃：不收
    assert len(s.list_urls) == 2 and s.urls == []                 # 兩批指定代號查詢；成功就不掃類股
    assert yq.status()["last_mode"] == "list"


def test_symbol_batch_failure_falls_back_to_sweep(monkeypatch):
    _fresh(monkeypatch)
    pages = {"exchange=TAI;offset=0;sectorId=1": {"list": [_row("1101.TW")], "pagination": {"nextOffset": None}}}
    s = _Sess(pages)                                              # 指定代號查詢失敗
    out = yq.fetch_market({"1101": "TSE"}, "2026-12-08", session=s)
    assert set(out) == {"1101"} and yq.status()["last_mode"] == "list+sweep"


def test_snapshot_fills_even_small_gap(monkeypatch):
    mis = {c: {"code": c, "price": 10.0, "prev_close": 10.0, "volume_lots": 1, "time": "11:00:00", "date": "2026-12-08"}
           for c in ("1101", "1102", "2330")}
    called = _snap_env(monkeypatch, 11 * 60, mis, {"2317": _yq("2317")})
    snap = realtime.snapshot(UNI)
    assert called["want"] == ["2317"] and snap["n_yahoo"] == 1     # MIS 只漏 1 檔也當輪補上（無縫銜接）


def test_prev_must_be_on_price_grid():
    assert not yq.prev_matches_limits(10.19, 11.2, 9.18, False)   # 10 元以上跳 0.05：10.19 不是合法價位
    assert yq.prev_matches_limits(10.2, 11.2, 9.18, False)


def test_explicit_zero_volume_only():
    assert yq._is_zero("0") and yq._is_zero(0) and yq._is_zero({"raw": "0"}) and yq._is_zero("0.00")
    assert not yq._is_zero("0,,0") and not yq._is_zero("1e-400") and not yq._is_zero(None) and not yq._is_zero("-")


def test_get_hard_deadline_even_when_headers_hang(monkeypatch):
    import threading
    ev = threading.Event()
    sess = type("S", (), {"get": lambda self, url, **k: ev.wait(5) or None})()
    import pytest
    t = yq.time.time()
    with pytest.raises(RuntimeError):
        yq._get(sess, "u", t + 1.5)
    assert yq.time.time() - t < 3                                 # 對方卡住不回標頭：到期就不等
    ev.set()


def test_yahoo_codes_dedupes_old_and_new_format():
    import stock_universe as su
    r = [1, 1, 1, "10:00:00", "2026-12-08", None, None, None, None, None]
    snap = {"quotes": {"1101": r + ["yahoo"], "2330": r}, "quotes_yahoo": {"1101": r, "1102": r}}
    assert su.yahoo_codes(snap) == {"1101", "1102"} and su.yahoo_codes(None) == set()



# ---- 2026-12-08 站主要求「無縫銜接、不可有錯」：官方昨收逐檔核對、試撮時段不收、富果第三層 ----

def test_trade_time_window_rejects_trial_periods():
    ok = realtime._trade_time_ok
    assert ok("09:00:00") and ok("12:12:30") and ok("13:24:59") and ok("13:30:00") and ok("13:30") and ok("14:30:00")
    assert not ok("08:59:59") and not ok("13:25:00") and not ok("13:29:59") and not ok("14:31:00")
    assert not ok(None) and not ok("") and not ok("9:00") and not ok("abc")


def _uni_with_official(prev_day="2026-12-07"):
    return [{"code": c, "market": "TSE", "close": 24.0, "quote_date": prev_day, "volume_lots": v}
            for c, v in (("1101", 100), ("1102", 300), ("2330", 900), ("2317", 500))]


def test_official_prev_close_check_drops_mismatched_rows(monkeypatch):
    called = _snap_env(monkeypatch, 11 * 60, {}, {"1101": _yq("1101"), "1102": dict(_yq("1102"), prev_close=30.0, prev_raw=30.0)})
    monkeypatch.setattr("freshness.expected_date", lambda hm, now=None, **k: "2026-12-07")
    snap = realtime.snapshot(_uni_with_official())
    assert "1101" in snap["quotes_yahoo"] and "1102" not in snap["quotes_yahoo"]      # 昨收 30 ≠ 官方 24：整列不收
    assert snap["backup_check"]["yahoo"]["prev"] == {"checked": 2, "bad": 1}


def test_official_prev_check_skips_stale_baseline(monkeypatch):
    _snap_env(monkeypatch, 11 * 60, {}, {"1102": dict(_yq("1102"), prev_close=30.0, prev_raw=30.0)})
    monkeypatch.setattr("freshness.expected_date", lambda hm, now=None, **k: "2026-12-07")
    snap = realtime.snapshot(_uni_with_official(prev_day="2026-12-04"))     # 底表不是上一交易日：無從核對
    # Codex 12/08 第 7 輪：核對不可被跳過 → 無從核對就不收（寧缺勿錯），並在審查紀錄寫明原因
    assert snap["quotes_yahoo"] == {} and snap["backup_check"]["yahoo"]["prev"]["checked"] == 0
    assert snap["backup_check"]["yahoo"]["prev"]["unverified"] == 1 and "不可用" in snap["backup_check"]["off_prev"]


def test_mass_mismatch_discards_whole_yahoo_round(monkeypatch):
    uni = [{"code": f"{1000 + i}", "market": "TSE", "close": 24.0, "quote_date": "2026-12-07"} for i in range(40)]
    yahoo = {u["code"]: dict(_yq(u["code"]), prev_close=(30.0 if i < 3 else 24.0), prev_raw=(30.0 if i < 3 else 24.0)) for i, u in enumerate(uni)}
    _snap_env(monkeypatch, 11 * 60, {}, yahoo)
    monkeypatch.setattr("freshness.expected_date", lambda hm, now=None, **k: "2026-12-07")
    snap = realtime.snapshot(uni)
    assert snap["n_yahoo"] == 0 and snap["quotes_yahoo"] == {}       # 3/40 > 5%：這一輪 Yahoo 整批不用


def test_yahoo_row_in_closing_auction_rejected(monkeypatch):
    assert not realtime._row_ok(dict(_yq("1101"), time="13:27:10"), "2026-12-08", 11 * 60)
    # 抓取期間在收盤集合競價：成交價可能已是試撮價而時間未變，整輪 Yahoo 不收（Claude 審查 12/08 第 7 輪）
    _snap_env(monkeypatch, 13 * 60 + 27, {}, {"1101": dict(_yq("1101"), time="13:27:10"), "1102": _yq("1102")})
    snap = realtime.snapshot(UNI)
    assert snap["quotes_yahoo"] == {} and "集合競價" in snap["backup_check"]["yahoo_skipped"]


def test_fugle_fills_leftovers_by_volume_and_skips_trial(monkeypatch):
    _snap_env(monkeypatch, 11 * 60, {}, {"1101": _yq("1101")})
    monkeypatch.setattr("freshness.expected_date", lambda hm, now=None, **k: "2026-12-07")
    monkeypatch.setenv("FUGLE_API_KEY", "dummy")
    monkeypatch.setattr(realtime, "FUGLE_SNAP_MAX", 2)
    monkeypatch.setattr(realtime.time, "sleep", lambda s: None)
    asked = []

    def _ff(code, st=None, reserve=None):
        asked.append(code)
        st["status"] = 200
        return {"code": code, "price": 25.0, "prev_close": 24.0 if code != "2317" else 99.0, "volume_lots": 12,
                "time": "11:00:00", "date": "2026-12-08", "source": "富果 Fugle（備援）", "market_src": "TSE"}
    monkeypatch.setattr(realtime, "fetch_fugle", _ff)
    snap = realtime.snapshot(_uni_with_official())
    assert asked == ["2330", "2317"]                     # Yahoo 已補 1101；剩下的依成交量大到小、最多 2 檔
    assert set(snap["quotes_fugle"]) == {"2330"}          # 2317 昨收對不上官方：不收
    assert snap["n_fugle"] == 1 and snap["quotes"] == {} and snap["quotes_fugle"]["2330"][0] == 25.0


def test_fugle_stops_on_429(monkeypatch):
    _snap_env(monkeypatch, 11 * 60, {}, {})
    monkeypatch.setenv("FUGLE_API_KEY", "dummy")
    monkeypatch.setattr(realtime.time, "sleep", lambda s: None)
    asked = []

    def _ff(code, st=None, reserve=None):
        asked.append(code)
        st["status"] = 429
        return None
    monkeypatch.setattr(realtime, "fetch_fugle", _ff)
    assert realtime.snapshot(UNI)["n_fugle"] == 0 and len(asked) == 1


def test_fetch_fugle_uses_real_trade_fields(monkeypatch):
    """富果：價格與時間一律取真正成交的欄位（Codex 12/08 第 6 輪）。lastPrice／lastUpdated 在試撮時會變，不能當成交。"""
    monkeypatch.setenv("FUGLE_API_KEY", "dummy")

    class _R:
        status_code = 200

        def __init__(self, js):
            self._js = js

        def json(self):
            return self._js
    us = lambda h, m, s=0: int(TZ.localize(datetime(2026, 12, 8, h, m, s)).timestamp() * 1e6)
    base = {"symbol": "1101", "exchange": "TWSE", "date": "2026-12-08", "previousClose": 24.0, "lastPrice": 26.0,
            "lastUpdated": us(13, 27)}
    get = lambda js: monkeypatch.setattr(realtime.requests, "get", lambda *a, **k: _R(js))
    get(dict(base, isTrial=True))
    assert realtime.fetch_fugle("1101") is None                         # 沒有真正成交：不拿試撮價
    get(dict(base, isTrial=True, lastTrade={"price": 24.5, "time": us(13, 24, 58)}))
    q = realtime.fetch_fugle("1101")
    assert q["price"] == 24.5 and q["time"] == "13:24:58"               # 時間是成交時間，不是 lastUpdated（13:27）
    get(dict(base, lastTrade={"price": 25.5, "time": us(11, 0)}))
    assert realtime.fetch_fugle("1101")["price"] == 25.5                # 非試撮也用最後一筆成交，不用 lastPrice
    get(dict(base, isClose=True, closePrice=25.0, closeTime=us(13, 30), lastTrade={"price": 25.5, "time": us(13, 24)}))
    q = realtime.fetch_fugle("1101")
    assert q["price"] == 25.0 and q["time"] == "13:30:00" and q["is_close"] is True
    get(dict(base, date="2026-12-08", lastTrade={"price": 25.5, "time": us(11, 0) - 86400 * 10 ** 6}))
    assert realtime.fetch_fugle("1101") is None                         # 成交時間的日期與 date 不同：不收
    st = {}
    monkeypatch.setattr(realtime.requests, "get", lambda *a, **k: type("R", (), {"status_code": 429})())
    assert realtime.fetch_fugle("1101", st) is None and st["status"] == 429


def test_fugle_after_close_needs_is_close(monkeypatch):
    _snap_env(monkeypatch, 13 * 60 + 40, {}, {})
    monkeypatch.setenv("FUGLE_API_KEY", "dummy")
    monkeypatch.setattr(realtime.time, "sleep", lambda s: None)
    rows = {"1101": dict(is_close=False), "1102": dict(is_close=True)}
    monkeypatch.setattr(realtime, "fetch_fugle", lambda c, st=None, reserve=None: (st.update(status=200) or None) if c not in rows else
                        (st.update(status=200) or dict(code=c, price=25.0, prev_close=24.0, volume_lots=3, time="13:30:00",
                                                       date="2026-12-08", market_src="TSE", **rows[c])))
    snap = realtime.snapshot(UNI)
    assert set(snap["quotes_fugle"]) == {"1102"}


def test_fugle_shared_limiter_reserves_room(monkeypatch):
    monkeypatch.setattr(realtime, "_fugle_calls", realtime.collections.deque([realtime.time.time()] * 31))
    assert not realtime.fugle_room(30) and realtime.fugle_room(0)
    _snap_env(monkeypatch, 11 * 60, {}, {})
    monkeypatch.setenv("FUGLE_API_KEY", "dummy")
    asked = []
    monkeypatch.setattr(realtime.requests, "get", lambda *a, **k: asked.append(a) or pytest.fail("額度不足不該送出"))
    snap = realtime.snapshot(UNI)
    assert asked == [] and snap["n_fugle"] == 0        # 額度只剩保留給單檔報價／風控的部分：快照不補（查額度與記帳同一把鎖）


def test_universe_marks_fugle_rows_and_counts(monkeypatch):
    import stock_universe as su
    r = [25.0, 24.0, 12, "11:00:00", "2026-12-08", None, None, None, None, None]
    snap = {"at": 1, "secs": 0, "quotes": {}, "quotes_yahoo": {"1101": r}, "quotes_fugle": {"2330": r}}
    monkeypatch.setattr(su, "build_full_universe", lambda *a, **k: [dict(code=c, close=24.0, quote_date="2026-12-07") for c in ("1101", "2330", "2317")])
    monkeypatch.setattr(su, "_get_live_snapshot", lambda: snap)
    monkeypatch.setattr(realtime, "now_tpe", lambda: TZ.localize(datetime(2026, 12, 8, 11, 0)))
    rows = {x["code"]: x for x in su.build_live_universe(include_backup=True)}
    assert rows["1101"].get("live_source") == "yahoo" and rows["2330"].get("live_source") == "fugle"
    assert rows["2330"]["close"] == 25.0 and "live_source" not in rows["2317"]
    base = {x["code"]: x for x in su.build_live_universe()}
    assert base["2330"]["close"] == 24.0                 # 預設路徑（會員、風控）看不到備援


def test_round14_symbol_old_day_row_still_sweeps(monkeypatch):
    """Codex 12/08 第 14 輪：指定代號查詢回昨日的列，不算查詢完成，照樣交給類股掃描找今天的報價。"""
    _fresh(monkeypatch)
    pages = {"exchange=TAI;offset=0;sectorId=1": {"list": [_row("1101.TW")], "pagination": {"nextOffset": None}}}
    s = _Sess(pages, lists={"1101.TW": _row("1101.TW", t="2026-12-07T05:30:00Z")})
    out = yq.fetch_market({"1101": "TSE"}, "2026-12-08", session=s)
    assert set(out) == {"1101"} and s.urls                         # 類股頁補到今天的報價
