"""2026-12-09 盤中備援補位修正（站主 12/09：MIS 缺漏時備援要隨時補得上、資料要正確）。

12/09 正式站實測兩個原因：
1. Yahoo 類股頁本來就是網頁，卻被當成「驗證頁」判定封鎖、整輪冷卻 300 秒（幾乎每輪都發生）。
2. 無漲跌幅限制的 ETF（約 260 檔）來源不給漲跌停價，無從反推參考價＝昨收而整檔不收。
   改以官方除權除息預告表確認今天不在名單上才收；名單取不到、或代號在名單上，照舊不收。
"""
import time

import calendar_events
import realtime
import yahoo_quotes as yq
from tests.test_yahoo_fallback_1208 import CLASS_HTML, _Sess, _fresh, _row

TODAY = "2026-12-08"


class _HtmlResp:
    """有 Content-Type 標頭的假回應（舊測試的假回應沒有標頭，所以沒抓到類股頁被誤判封鎖）。"""
    def __init__(self, text, code=200, ct="text/html; charset=utf-8"):
        self.status_code, self.text, self.headers = code, text, {"Content-Type": ct}

    def json(self):
        raise ValueError("not json")


class _SessHtml(_Sess):
    def get(self, url, **k):
        if url == yq.CLASS_URL:
            self.urls.append(url)
            return _HtmlResp(CLASS_HTML)
        return super().get(url, **k)


class _R:
    def __init__(self, code, headers):
        self.status_code, self.headers = code, headers


# ---- 1. 類股頁不再被誤判封鎖 ----

def test_check_block_html_ok_only_skips_content_type_check():
    yq._check_block(_R(200, {"Content-Type": "text/html"}), html_ok=True)          # 網頁端點回網頁：正常
    for code in (429, 403):                                                        # 明確拒絕照樣擋
        try:
            yq._check_block(_R(code, {"Content-Type": "text/html"}), html_ok=True)
            raise AssertionError("應該擋下")
        except yq.Blocked:
            pass
    try:                                                                           # 資料端點回網頁照樣當驗證頁
        yq._check_block(_R(200, {"Content-Type": "text/html"}))
        raise AssertionError("應該擋下")
    except yq.Blocked:
        pass


def test_sweep_with_html_class_page_is_not_blocked(monkeypatch):
    _fresh(monkeypatch)
    monkeypatch.setattr(yq, "_absent", {})
    pages = {"exchange=TAI;offset=0;sectorId=1": {"list": [_row("1101.TW")], "pagination": {"nextOffset": None}}}
    s = _SessHtml(pages)                                       # 指定代號查詢失敗 → 掃類股；類股頁回 text/html
    out = yq.fetch_market({"1101": "TSE"}, TODAY, session=s)
    assert set(out) == {"1101"}
    assert yq._block["until"] == 0.0 and yq.status()["last_mode"] == "list+sweep"


# ---- 2. 掃完全部類股仍找不到的代號：30 分鐘內不再為它掃類股 ----

def test_absent_codes_skip_sweep_until_expiry(monkeypatch):
    _fresh(monkeypatch)
    monkeypatch.setattr(yq, "_absent", {})
    pages = {"exchange=TAI;offset=0;sectorId=1": {"list": [_row("1101.TW")], "pagination": {"nextOffset": None}}}
    s = _Sess(pages)
    out = yq.fetch_market({"1101": "TSE", "9999": "TSE"}, TODAY, session=s, budget_sec=60)
    assert set(out) == {"1101"} and "9999@TSE" in yq._absent and "1101@TSE" not in yq._absent

    s2 = _Sess(pages)                                          # 下一輪：9999 指定代號查詢照問，但不為它掃類股
    out2 = yq.fetch_market({"9999": "TSE"}, TODAY, session=s2, budget_sec=60)
    assert out2 == {} and len(s2.list_urls) == 1 and s2.urls == []
    assert yq.status()["absent_skipped"] == 1 and yq.status()["last_mode"] == "list"

    yq._absent["9999@TSE"] = time.time() - yq._ABSENT_SEC - 1      # 過期：恢復掃類股
    s3 = _Sess(pages)
    yq.fetch_market({"9999": "TSE"}, TODAY, session=s3, budget_sec=60)
    assert s3.urls and yq.status()["last_mode"] == "list+sweep"


def test_absent_found_later_by_symbol_query(monkeypatch):
    _fresh(monkeypatch)
    monkeypatch.setattr(yq, "_absent", {"1102@TSE": time.time()})
    s = _Sess({}, lists={"1102.TW": _row("1102.TW")})          # 之後開始成交：指定代號查詢照樣補到
    assert set(yq.fetch_market({"1102": "TSE"}, TODAY, session=s)) == {"1102"}
    assert yq._absent == {}                                    # 查到就清掉，之後漏列時照樣掃類股（Codex 12/09）


def test_absent_is_per_market(monkeypatch):
    _fresh(monkeypatch)
    monkeypatch.setattr(yq, "_absent", {"1101@OTC": time.time()})
    pages = {"exchange=TAI;offset=0;sectorId=1": {"list": [_row("1101.TW")], "pagination": {"nextOffset": None}}}
    s = _Sess(pages)                                           # 上櫃的紀錄不套用到上市查詢
    assert set(yq.fetch_market({"1101": "TSE"}, TODAY, session=s)) == {"1101"} and s.urls


def test_bad_pagination_does_not_mark_absent(monkeypatch):
    for pg in ({"nextOffset": "0"}, {"nextOffset": "abc"}, {}, "x", None, "MISSING"):   # 指回已讀頁、格式怪、欄位缺漏
        _fresh(monkeypatch)
        monkeypatch.setattr(yq, "_absent", {})
        page = {"list": [_row("1101.TW")]}
        if pg != "MISSING":
            page["pagination"] = pg
        pages = {"exchange=TAI;offset=0;sectorId=1": page}
        yq.fetch_market({"1101": "TSE", "9999": "TSE"}, TODAY, session=_Sess(pages), budget_sec=60)
        assert yq._absent == {}, pg


def test_incomplete_sweep_does_not_mark_absent(monkeypatch):
    _fresh(monkeypatch)
    monkeypatch.setattr(yq, "_absent", {})

    class _S(_Sess):
        def get(self, url, **k):
            if "sectorId=24" in url:
                self.urls.append(url)
                from tests.test_yahoo_fallback_1208 import _Resp
                return _Resp(code=500, text="err")
            return super().get(url, **k)
    pages = {"exchange=TAI;offset=0;sectorId=1": {"list": [_row("1101.TW")], "pagination": {"nextOffset": None}}}
    yq.fetch_market({"1101": "TSE", "9999": "TSE"}, TODAY, session=_S(pages), budget_sec=60)
    assert yq._absent == {}                                    # 有類股頁讀取失敗：沒掃完整，不能斷定找不到


def test_older_sweep_does_not_overwrite_newer_hit(monkeypatch):
    """A 開始掃描 → 期間 B 查到並清掉紀錄 → A 掃完回報找不到：不寫回（Codex 12/09 第 2 輪）。"""
    _fresh(monkeypatch)
    monkeypatch.setattr(yq, "_absent", {})
    monkeypatch.setattr(yq, "_absent_hit", {})

    def _scan(*a, **k):
        yq._absent_hit["9999@TSE"] = time.time() + 0.001          # 掃描期間別的呼叫查到
        return {"9999"}
    monkeypatch.setattr(yq, "_scan", _scan)
    yq.fetch_market({"9999": "TSE"}, TODAY, session=_Sess({}), budget_sec=60)
    assert yq._absent == {}


def test_sweep_hit_clears_and_blocks_older_absent(monkeypatch):
    """B 由類股掃描查到：清掉 A 剛寫的找不到，並記下查到時間，讓更早開始的 A 不能再寫回（Codex 12/09 第 3 輪）。"""
    _fresh(monkeypatch)
    monkeypatch.setattr(yq, "_absent", {"1101@TSE": time.time()})
    monkeypatch.setattr(yq, "_absent_hit", {})
    yq._absent.clear()                                         # 這輪要掃（不在找不到名單）
    pages = {"exchange=TAI;offset=0;sectorId=1": {"list": [_row("1101.TW")], "pagination": {"nextOffset": None}}}

    real_scan = yq._scan

    def _scan(*a, **k):
        yq._absent["1101@TSE"] = time.time()                  # 掃描期間別的呼叫（較早開始）寫了找不到
        return real_scan(*a, **k)
    monkeypatch.setattr(yq, "_scan", _scan)
    out = yq.fetch_market({"1101": "TSE"}, TODAY, session=_Sess(pages), budget_sec=60)
    assert set(out) == {"1101"} and "1101@TSE" not in yq._absent and "1101@TSE" in yq._absent_hit


def test_sweep_deadline_does_not_mark_absent(monkeypatch):
    _fresh(monkeypatch)
    monkeypatch.setattr(yq, "_absent", {})
    out: dict = {}
    left = yq._scan(_Sess({}), yq._Pacer(0), TODAY, {"9999"}, out, time.time() + 1, {"fails": 0}, {})
    assert left == set()


# ---- 3. 無漲跌幅 ETF 的參考價確認 ----

def test_no_limit_marker_parsing():
    assert yq._no_limit({"raw": "-", "fmt": "-", "sort": None}) and yq._no_limit(None) and yq._no_limit("")
    assert not yq._no_limit({"raw": "0"}) and not yq._no_limit({"raw": "26.4"}) and not yq._no_limit("abc")
    x = _row("00646.TW", price="75")
    x["limitUpPrice"] = x["limitDownPrice"] = {"raw": "-", "fmt": "-", "sort": None}
    q = yq.parse_row(x, TODAY)
    assert q["no_price_limit"] is True and q["ref_mismatch"] is True and q["prev_close"] is None and q["prev_raw"] == 24.0
    y = _row("00646.TW", price="75")
    y["limitUpPrice"] = {"raw": "0"}                           # 看不懂的值：不算「沒有漲跌停」
    assert yq.parse_row(y, TODAY)["no_price_limit"] is False


def _etf(code="00646", price=24.3, prev=24.0, **kw):
    q = {"code": code, "price": price, "open": price, "high": price, "low": price, "prev_close": None, "prev_raw": prev,
         "ref_mismatch": True, "no_price_limit": True, "limit_up": None, "limit_down": None, "date": TODAY,
         "change": None, "change_pct": None}
    q.update(kw)
    return q


def _chk():
    return {"checked": 0, "bad": 0}


def test_no_limit_etf_accepted_when_not_on_exdiv_list(monkeypatch):
    monkeypatch.setattr(realtime, "_exdiv_today", {"day": TODAY, "codes": {"0056"}})
    q, c = _etf(), _chk()
    assert realtime._prev_ok("00646", q, {"00646": 24.0}, c)
    assert q["prev_close"] == 24.0 and q["change"] == 0.3 and q["change_pct"] == 1.25 and q["nolimit_ref_ok"] is True
    assert c["checked"] == 1 and c["bad"] == 0 and c["nolimit_etf"] == 1


def test_no_limit_etf_rejected_cases(monkeypatch):
    off = {"00646": 24.0, "2330": 24.0}
    cases = [
        ({"day": TODAY, "codes": {"00646"}}, "00646", {}),            # 今天除權息：參考價不是昨收
        ({"day": TODAY, "codes": None}, "00646", {}),                 # 名單取不到：無法確認
        ({"day": "2026-12-05", "codes": set()}, "00646", {}),         # 名單不是今天的
        ({"day": TODAY, "codes": set()}, "2330", {}),                 # 不是 ETF
        ({"day": TODAY, "codes": set()}, "00646", {"no_price_limit": False}),   # 只是漲跌停價缺漏
        ({"day": TODAY, "codes": set()}, "00646", {"limit_up": 26.4}),          # 只給一邊
    ]
    for xd, code, kw in cases:
        monkeypatch.setattr(realtime, "_exdiv_today", xd)
        q, c = _etf(code=code, **kw), _chk()
        assert not realtime._prev_ok(code, q, off, c), (xd, code, kw)
        assert c.get("exdiv") == 1 and c["checked"] == 0 and q["prev_close"] is None


def test_no_limit_etf_still_checked_against_official_prev_and_band(monkeypatch):
    monkeypatch.setattr(realtime, "_exdiv_today", {"day": TODAY, "codes": set()})
    q, c = _etf(prev=24.5), _chk()                                     # 來源昨收與官方不符：照舊計入不符
    assert not realtime._prev_ok("00646", q, {"00646": 24.0}, c) and c["bad"] == 1
    q, c = _etf(price=27.0), _chk()                                    # 超出昨收 ±10.5%：不收
    assert not realtime._prev_ok("00646", q, {"00646": 24.0}, c) and c["band"] == 1 and q["prev_close"] is None
    q, c = _etf(prev=23.0), _chk()                                     # 來源昨收比官方低（除權息換算）：不收
    assert not realtime._prev_ok("00646", q, {"00646": 24.0}, c) and c["exdiv"] == 1


def test_load_exdiv_today(monkeypatch):
    base = {"items": [{"date": TODAY, "code": "00919"}, {"date": "2026-12-10", "code": "0056"}], "errors": [],
            "as_of": TODAY, "stale_markets": [], "unavailable_markets": [],
            "parse": {"上市": {"rows": 59, "skipped": 0}, "上櫃": {"rows": 67, "skipped": 0}}}
    monkeypatch.setattr(calendar_events, "get_ex_dividend", lambda days=21: dict(base))
    assert realtime._load_exdiv_today(TODAY) == {"00919"}
    bad = [dict(unavailable_markets=["上櫃"]), dict(error="上市: x"), dict(as_of="2026-12-07"),
           dict(errors=["上櫃 HTTP 500"]), dict(stale_markets=["上櫃（沿用 2026-12-05）"]),       # 沿用舊表不接受（Codex 12/09）
           dict(parse={"上市": {"rows": 59, "skipped": 1}, "上櫃": {"rows": 67, "skipped": 0}}),  # 有列解析不出來
           dict(parse={"上市": {"rows": 0, "skipped": 0}, "上櫃": {"rows": 67, "skipped": 0}}),   # 官方空表
           dict(parse={"上市": {"rows": 59, "skipped": 0}}), dict(parse=None)]
    for kw in bad:
        monkeypatch.setattr(calendar_events, "get_ex_dividend", lambda days=21, kw=kw: dict(base, **kw))
        assert realtime._load_exdiv_today(TODAY) is None, kw

    def _boom(days=21):
        raise RuntimeError("x")
    monkeypatch.setattr(calendar_events, "get_ex_dividend", _boom)
    assert realtime._load_exdiv_today(TODAY) is None


def test_fetch_ex_parse_stats_keep_items(monkeypatch):
    class _R:
        status_code = 200

        def json(self):
            return [{"Date": "1151209", "Code": "00919", "Name": "x"}, {"Date": "壞", "Code": "0056", "Name": "y"},
                    {"Date": "1151210", "Code": "", "Name": "z"}, {"Date": "1151209", "Code": None, "Name": "n"}]
    monkeypatch.setattr(calendar_events.requests, "get", lambda *a, **k: _R())
    meta: dict = {}
    rows, err = calendar_events._fetch_ex("u", "上市", meta)
    assert err is None and [r["code"] for r in rows] == ["00919", "", "None"]  # 名單內容與原本相同
    assert meta == {"上市": {"rows": 4, "skipped": 3}}                         # 代號 null 也算解析失敗（Codex 第 2 輪）
    assert calendar_events._fetch_ex("u", "上市") == (rows, None)              # 不給 meta 也照舊


def test_exdiv_store_never_downgrades(monkeypatch):
    realtime._exdiv_store(TODAY, {"00919"})
    realtime._exdiv_store(TODAY, None)                          # 之後某次逾時：不蓋掉已確認的名單
    assert realtime._exdiv_today["codes"] == {"00919"}
    realtime._exdiv_store(TODAY, {"0056"})                      # 再次確認：聯集，只會更嚴
    assert realtime._exdiv_today["codes"] == {"00919", "0056"}
    realtime._exdiv_store("2026-12-09", None)                   # 換日：前一天的名單不沿用
    assert realtime._exdiv_today["day"] == "2026-12-09" and realtime._exdiv_today["codes"] is None


def test_exdiv_confirmed_time_uses_source_fetch_time(monkeypatch):
    """沿用 50 分鐘前抓的快取：確認時間記 50 分鐘前，10 分鐘後就重新確認（Codex 12/09 第 2 輪）。"""
    realtime._exdiv_src["at"] = time.time() - 3000
    realtime._exdiv_store(TODAY, {"00919"})
    assert abs(realtime._exdiv_today["at"] - (time.time() - 3000)) < 5
    calls = []
    monkeypatch.setattr(realtime, "_load_exdiv_today", lambda today: calls.append(1) or {"00919"})
    realtime._ensure_exdiv(TODAY, 1.0)
    assert calls == []                                          # 還在一小時內
    realtime._exdiv_today["at"] = time.time() - 3601
    realtime._exdiv_src["at"] = None
    realtime._ensure_exdiv(TODAY, 1.0)
    assert calls == [1]


def test_ensure_exdiv_waits_briefly_and_loads_in_background(monkeypatch):
    import threading
    gate = threading.Event()
    monkeypatch.setattr(realtime, "_load_exdiv_today", lambda today: gate.wait(5) and {"00919"})
    t0 = time.time()
    realtime._ensure_exdiv(TODAY, 0.2)
    assert time.time() - t0 < 1.5 and realtime._exdiv_today["codes"] is None   # 沒等到就先走，不拖住快照
    realtime._ensure_exdiv(TODAY, 0.0)                          # 已有載入在跑：不重複開
    gate.set()
    realtime._exdiv_job["th"].join(2)
    assert realtime._exdiv_today["codes"] == {"00919"}


def test_split_after_suspension_has_no_official_prev():
    """ETF 分割／反分割前都會停止買賣數日：底表最後收盤不是上一交易日，不拿來核對，備援列無從核對就不收。"""
    import freshness
    uni = [{"code": "00631L", "close": 200.0, "quote_date": "2026-12-01"},
           {"code": "00646", "close": 24.0, "quote_date": "2026-12-07"}]
    import pytest
    mp = pytest.MonkeyPatch()
    try:
        mp.setattr(freshness, "expected_date", lambda h, now=None, **k: "2026-12-07")
        off = realtime._official_prev_closes(uni, TODAY)
    finally:
        mp.undo()
    assert off == {"00646": 24.0}
    realtime._exdiv_today.update(day=TODAY, codes=set())
    c = _chk()
    assert not realtime._prev_ok("00631L", _etf(code="00631L", price=200.0, prev=200.0), off, c) and c["unverified"] == 1


# ---- 4. 快照整合：MIS 缺 ETF 時由 Yahoo 補上；名單當天只載入一次；取不到時照舊不補 ----

def _etf_yq():
    from tests.test_yahoo_fallback_1208 import _yq
    q = _yq("00646")
    q.update(code="00646", prev_close=None, ref_mismatch=True, no_price_limit=True, limit_up=None, limit_down=None)
    return q


_LAST: dict = {}


def _snap(monkeypatch, loader):
    from tests.test_yahoo_fallback_1208 import UNI, _snap_env
    mis = {c: {"code": c, "price": 24.0, "prev_close": 24.0, "volume_lots": 1, "time": "10:59:00", "date": TODAY}
           for c in ("1101", "1102", "2330", "2317")}
    _LAST["called"] = _snap_env(monkeypatch, 11 * 60, mis, {"00646": _etf_yq()})
    calls = []
    monkeypatch.setattr(realtime, "_load_exdiv_today", lambda today: calls.append(today) or loader())
    uni = UNI + [{"code": "00646", "market": "TSE", "close": 24.0, "quote_date": "2026-12-07"}]
    return uni, calls


def test_snapshot_fills_no_limit_etf_and_loads_list_once(monkeypatch):
    uni, calls = _snap(monkeypatch, lambda: {"0056"})
    snap = realtime.snapshot(uni)
    row = snap["quotes_yahoo"].get("00646")
    assert row and row[0] == 24.35 and row[1] == 24.0             # 價格、補回的官方昨收
    realtime.snapshot(uni)
    assert calls == [TODAY]                                       # 當天成功載入後沿用，不再每輪問


def test_snapshot_skips_no_limit_etf_when_list_unavailable(monkeypatch):
    uni, calls = _snap(monkeypatch, lambda: None)
    snap = realtime.snapshot(uni)
    assert "00646" not in snap["quotes_yahoo"]
    realtime.snapshot(uni)
    assert calls == [TODAY, TODAY]                                # 取不到：下一輪再試


def test_snapshot_blocked_list_does_not_hold_yahoo(monkeypatch):
    """名單載入卡住：快照只等設定的秒數，Yahoo 照常送出，這輪 ETF 不收（Codex 12/09 第 2 輪）。"""
    import threading
    gate = threading.Event()
    uni, calls = _snap(monkeypatch, lambda: gate.wait(5) and {"0056"})
    monkeypatch.setattr(realtime, "_EXDIV_WAIT", 0.3)
    t0 = time.time()
    snap = realtime.snapshot(uni)
    assert time.time() - t0 < 3 and "00646" not in snap["quotes_yahoo"]
    assert "00646" in _LAST["called"]["want"]                    # Yahoo 照常送出
    gate.set()


# ---- 2026-12-16：類股掃描沒掃完（期限到、分頁欄位異常）仍未找到的代號：暫緩 10 分鐘不再掃類股，但不寫成「找不到」 ----

def test_incomplete_sweep_defers_without_marking_absent(monkeypatch):
    _fresh(monkeypatch)
    monkeypatch.setattr(yq, "_absent", {})
    monkeypatch.setattr(yq, "_deferred", {})
    pages = {"exchange=TAI;offset=0;sectorId=1": {"list": [_row("1101.TW")]}}     # 缺 pagination：不算掃完整
    s = _Sess(pages)
    out = yq.fetch_market({"1101": "TSE", "9999": "TSE"}, TODAY, session=s, budget_sec=60)
    assert set(out) == {"1101"}
    assert "9999@TSE" not in yq._absent and "9999@TSE" in yq._deferred
    s2 = _Sess(pages)                                          # 下一輪：指定代號照問，不為它掃類股
    out2 = yq.fetch_market({"9999": "TSE"}, TODAY, session=s2, budget_sec=60)
    assert out2 == {} and len(s2.list_urls) == 1 and s2.urls == []
    yq._deferred["9999@TSE"] -= yq._DEFER_SEC + 1                # 暫緩到期：恢復掃類股
    s3 = _Sess(pages)
    yq.fetch_market({"9999": "TSE"}, TODAY, session=s3, budget_sec=60)
    assert s3.urls != []
