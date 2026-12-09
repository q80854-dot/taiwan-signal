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
    assert set(out) == {"1101"} and "9999" in yq._absent and "1101" not in yq._absent

    s2 = _Sess(pages)                                          # 下一輪：9999 指定代號查詢照問，但不為它掃類股
    out2 = yq.fetch_market({"9999": "TSE"}, TODAY, session=s2, budget_sec=60)
    assert out2 == {} and len(s2.list_urls) == 1 and s2.urls == []
    assert yq.status()["absent_skipped"] == 1 and yq.status()["last_mode"] == "list"

    yq._absent["9999"] = time.time() - yq._ABSENT_SEC - 1      # 過期：恢復掃類股
    s3 = _Sess(pages)
    yq.fetch_market({"9999": "TSE"}, TODAY, session=s3, budget_sec=60)
    assert s3.urls and yq.status()["last_mode"] == "list+sweep"


def test_absent_found_later_by_symbol_query(monkeypatch):
    _fresh(monkeypatch)
    monkeypatch.setattr(yq, "_absent", {"1102": time.time()})
    s = _Sess({}, lists={"1102.TW": _row("1102.TW")})          # 之後開始成交：指定代號查詢照樣補到
    assert set(yq.fetch_market({"1102": "TSE"}, TODAY, session=s)) == {"1102"}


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
            "as_of": TODAY, "stale_markets": [], "unavailable_markets": []}
    monkeypatch.setattr(calendar_events, "get_ex_dividend", lambda days=21: dict(base))
    assert realtime._load_exdiv_today(TODAY) == {"00919"}
    monkeypatch.setattr(calendar_events, "get_ex_dividend", lambda days=21: dict(base, unavailable_markets=["上櫃"]))
    assert realtime._load_exdiv_today(TODAY) is None
    monkeypatch.setattr(calendar_events, "get_ex_dividend", lambda days=21: dict(base, error="上市: x"))
    assert realtime._load_exdiv_today(TODAY) is None
    monkeypatch.setattr(calendar_events, "get_ex_dividend", lambda days=21: dict(base, as_of="2026-12-07"))
    assert realtime._load_exdiv_today(TODAY) is None

    def _boom(days=21):
        raise RuntimeError("x")
    monkeypatch.setattr(calendar_events, "get_ex_dividend", _boom)
    assert realtime._load_exdiv_today(TODAY) is None


# ---- 4. 快照整合：MIS 缺 ETF 時由 Yahoo 補上；名單當天只載入一次；取不到時照舊不補 ----

def _etf_yq():
    from tests.test_yahoo_fallback_1208 import _yq
    q = _yq("00646")
    q.update(code="00646", prev_close=None, ref_mismatch=True, no_price_limit=True, limit_up=None, limit_down=None)
    return q


def _snap(monkeypatch, loader):
    from tests.test_yahoo_fallback_1208 import UNI, _snap_env
    mis = {c: {"code": c, "price": 24.0, "prev_close": 24.0, "volume_lots": 1, "time": "10:59:00", "date": TODAY}
           for c in ("1101", "1102", "2330", "2317")}
    _snap_env(monkeypatch, 11 * 60, mis, {"00646": _etf_yq()})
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
