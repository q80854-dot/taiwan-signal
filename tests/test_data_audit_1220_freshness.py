"""2026-12-20 工程審查 D01／D02／D03：資料新鮮度的日期判斷、盤中指數覆蓋與交易日曆可信度。

D01：嚴格解析日期；分「格式不合法」「超過台北當地今天（未來日期）」「提前正常發布」「正常」「落後」「未知」。
     未來日期不可判 ok；但比應有日期新、且不超過今天的資料是「提前公布」，仍算最新。
D02：盤中指數不可只取多個指數的最大日期；最舊的必要指數決定燈號，並逐一列出各指數日期與最近成功時間。
     交易時段內快照停止更新要看得出來；休市日不因時間經過一直告警。既有「未知＝黃燈」保留。
D03：休市查詢失敗時不默默當成交易日，回「日曆不確定」；now_tpe() 不再是「台北牆上時間卻標 UTC」。
全部離線：日曆、資料庫都用替身。"""
import time
from datetime import datetime, timedelta, timezone

import pytest

import freshness

TPE = timezone(timedelta(hours=8))
NOHOL = lambda d: False          # noqa: E731


@pytest.fixture(autouse=True)
def _calendar_ok(monkeypatch):
    """預設日曆可讀、只有週末休市（個別測試再換成會失敗的日曆）。舊版沒有這個函式，raising=False。"""
    monkeypatch.setattr(freshness, "_holiday_strict", NOHOL, raising=False)
    monkeypatch.setattr(freshness, "_is_holiday", NOHOL)


def _item(st, key):
    return next(i for i in st["items"] if i["key"] == key)


# ───────── D01 日期分類 ─────────
def test_d01_future_date_is_not_ok():
    """審查重現：12/18（週五）18:05，傳入盤中資料日 12/21（下週一）→ 舊版字串比較回 ok。"""
    now = datetime(2026, 12, 18, 18, 5, tzinfo=TPE)
    it = _item(freshness.status(now, {"intraday": "2026-12-21"}), "intraday")
    assert it["status"] != "ok"
    assert it["status"] == "abnormal" and it["detail"] == "future"


@pytest.mark.parametrize("bad", ["2026-13-40", "20261218", "2026/12/18", "garbage", "２０２６-１２-１８",
                                 "2026-12-18\n", "2026-12-18T09:00"])
def test_d01_invalid_format_is_flagged(bad):
    now = datetime(2026, 12, 18, 18, 5, tzinfo=TPE)
    it = _item(freshness.status(now, {"inst": bad}), "inst")
    assert it["status"] == "abnormal" and it["detail"] == "invalid", (bad, it)


def test_d01_early_publication_is_ok():
    """T86 常在 16:17 就公布（表列 16:30）：16:20 拿到今天的資料＝提前公布，仍算最新，不是異常。"""
    now = datetime(2026, 12, 18, 16, 20, tzinfo=TPE)
    it = _item(freshness.status(now, {"inst": "2026-12-18"}), "inst")
    assert it["expected"] == "2026-12-17"
    assert it["status"] == "ok" and it["detail"] == "early"


def test_d01_friday_weekend_premarket_and_late():
    fri = datetime(2026, 12, 18, 19, 0, tzinfo=TPE)
    sat = datetime(2026, 12, 19, 12, 0, tzinfo=TPE)
    mon_pre = datetime(2026, 12, 21, 8, 0, tzinfo=TPE)
    it = _item(freshness.status(fri, {"tse_quote": "2026-12-18"}), "tse_quote")
    assert (it["status"], it["detail"]) == ("ok", "normal")
    it = _item(freshness.status(sat, {"tse_quote": "2026-12-18"}), "tse_quote")
    assert (it["status"], it["detail"], it["expected"]) == ("ok", "normal", "2026-12-18")
    it = _item(freshness.status(mon_pre, {"inst": "2026-12-18"}), "inst")       # 週一盤前：應有上週五
    assert (it["status"], it["detail"]) == ("ok", "normal")
    it = _item(freshness.status(mon_pre, {"inst": "2026-12-17"}), "inst")
    assert (it["status"], it["detail"]) == ("late", "behind")
    it = _item(freshness.status(mon_pre, {"inst": None}), "inst")
    assert (it["status"], it["detail"]) == ("unknown", "missing")


def test_d01_source_allowed_to_lead_is_not_future(monkeypatch):
    """有些來源合法地標成下一個交易日（例：期交所夜盤）。只有登記為可超前的資料才放行，且最多到下一個交易日。"""
    monkeypatch.setattr(freshness, "MAY_LEAD_TRADING_DAYS", {"taifex": 1}, raising=False)
    fri = datetime(2026, 12, 18, 20, 0, tzinfo=TPE)
    it = _item(freshness.status(fri, {"taifex": "2026-12-21"}), "taifex")      # 下一個交易日（週一）
    assert (it["status"], it["detail"]) == ("ok", "early")
    it = _item(freshness.status(fri, {"taifex": "2026-12-22"}), "taifex")      # 超過下一個交易日
    assert (it["status"], it["detail"]) == ("abnormal", "future")
    it = _item(freshness.status(fri, {"inst": "2026-12-21"}), "inst")          # 沒登記的照樣算未來日期
    assert (it["status"], it["detail"]) == ("abnormal", "future")


def test_d01_abnormal_listed_and_not_counted_as_late():
    now = datetime(2026, 12, 18, 18, 5, tzinfo=TPE)
    st = freshness.status(now, {"intraday": "2026-12-21", "inst": "x"})
    assert set(st["abnormal"]) == {"intraday", "inst"}
    assert "intraday" not in st["late"]


# ───────── D02 盤中指數 ─────────
class _SnapStore:
    def __init__(self, snap):
        self.snap = snap

    def get_meta(self, k, d=None):
        return self.snap if k == "intraday_snapshot" else d

    def read_meta(self, k):
        return ("missing", None)

    def get_inst_dates(self, limit=1):
        return []


def _snap(taiex=None, otc=None, at=None):
    ix = {}
    if taiex:
        ix["TAIEX"] = {"name": "加權指數", "date": taiex, "time": "13:30:00"}
    if otc:
        ix["OTC"] = {"name": "櫃買指數", "date": otc, "time": "13:30:00"}
    return {"indices": ix, "at": at}


def test_d02_oldest_required_index_decides(monkeypatch):
    import state_store
    monkeypatch.setattr(state_store, "store", _SnapStore(_snap("2026-12-18", "2026-12-17", time.time())))
    d = freshness.current_dates()
    assert d["intraday"] == "2026-12-17"          # 舊版取最大值 → 12/18，把櫃買落後遮住


def test_d02_missing_required_index_is_unknown(monkeypatch):
    import state_store
    monkeypatch.setattr(state_store, "store", _SnapStore(_snap("2026-12-18", None, time.time())))
    assert freshness.current_dates()["intraday"] is None       # 缺一個必要指數＝未知（黃燈），不拿另一個充數
    monkeypatch.setattr(state_store, "store", _SnapStore(_snap(None, None, None)))
    assert freshness.current_dates()["intraday"] is None


def test_d02_parts_and_last_success_listed(monkeypatch):
    import state_store
    at = datetime(2026, 12, 18, 13, 35, tzinfo=TPE).timestamp()
    monkeypatch.setattr(state_store, "store", _SnapStore(_snap("2026-12-18", "2026-12-17", at)))
    now = datetime(2026, 12, 18, 19, 0, tzinfo=TPE)
    it = _item(freshness.status(now), "intraday")
    assert it["status"] == "late" and it["date"] == "2026-12-17"
    parts = {p["key"]: p for p in it["parts"]}
    assert parts["TAIEX"]["date"] == "2026-12-18" and parts["OTC"]["date"] == "2026-12-17"
    assert it["last_success"] == "2026-12-18 13:35"


def test_d02_stalled_in_morning_session_is_late():
    """當日上午停止更新：快照日期是今天，但 10:00 之後就沒再成功 → 11:00 不可顯示「最新」。"""
    now = datetime(2026, 12, 18, 11, 0, tzinfo=TPE)
    at = datetime(2026, 12, 18, 10, 0, tzinfo=TPE).timestamp()
    dates = {"intraday": "2026-12-18", "_detail": {"intraday": {"at": at, "parts": []}}}
    it = _item(freshness.status(now, dates), "intraday")
    assert (it["status"], it["detail"]) == ("late", "stalled")
    at2 = datetime(2026, 12, 18, 10, 55, tzinfo=TPE).timestamp()               # 5 分鐘前剛更新：正常
    dates = {"intraday": "2026-12-18", "_detail": {"intraday": {"at": at2, "parts": []}}}
    assert _item(freshness.status(now, dates), "intraday")["status"] == "ok"


def test_d02_market_closed_does_not_keep_alerting():
    """休市日（週末／國定假日）：快照停在上一個交易日收盤，不因時間經過變成落後或停滯。"""
    at = datetime(2026, 12, 18, 13, 35, tzinfo=TPE).timestamp()
    dates = {"intraday": "2026-12-18", "_detail": {"intraday": {"at": at, "parts": []}}}
    for now in (datetime(2026, 12, 19, 11, 0, tzinfo=TPE), datetime(2026, 12, 20, 23, 0, tzinfo=TPE)):
        it = _item(freshness.status(now, dates), "intraday")
        assert it["status"] == "ok", (now, it)
    hol = lambda d: d.strftime("%Y-%m-%d") == "2026-12-21"     # noqa: E731  週一國定假日
    it = _item(freshness.status(datetime(2026, 12, 21, 11, 0, tzinfo=TPE), dates, holiday=hol), "intraday")
    assert it["status"] == "ok"


# ───────── D03 日曆與時區 ─────────
def _boom(d):
    raise RuntimeError("官方休市表與靜態清單都沒有涵蓋該年度")


def test_d03_calendar_failure_is_uncertain_not_trading_day(monkeypatch):
    monkeypatch.setattr(freshness, "_holiday_strict", _boom, raising=False)
    now = datetime(2026, 12, 18, 19, 0, tzinfo=TPE)
    st = freshness.status(now, {"inst": "2026-12-18", "taifex": "2026-12-17"})
    assert st.get("calendar") == "uncertain"
    for k in ("inst", "taifex"):
        it = _item(st, k)
        assert it["status"] == "unknown" and it["detail"] == "calendar_uncertain" and it["expected"] is None
    assert freshness.overdue(now, st["items"]) == []          # 應有日期未知：不發逾時告警


def test_d03_calendar_failure_still_flags_future_and_invalid(monkeypatch):
    monkeypatch.setattr(freshness, "_holiday_strict", _boom, raising=False)
    now = datetime(2026, 12, 18, 19, 0, tzinfo=TPE)
    st = freshness.status(now, {"inst": "2026-12-25", "taifex": "bad"})
    assert (_item(st, "inst")["status"], _item(st, "inst")["detail"]) == ("abnormal", "future")
    assert (_item(st, "taifex")["status"], _item(st, "taifex")["detail"]) == ("abnormal", "invalid")


def test_d03_now_tpe_wall_clock_is_taipei():
    # 牆上時間＝台北時間；時區標籤也必須是 UTC+8（12/20 呼叫端盤點後改正，見 tests/test_now_tpe_1220.py）
    raw = freshness.now_tpe()
    n = raw.replace(tzinfo=None)
    ref = datetime.now(timezone.utc).astimezone(TPE).replace(tzinfo=None)
    assert abs((n - ref).total_seconds()) < 5
    assert raw.utcoffset() == timedelta(hours=8)
    assert abs((raw - datetime.now(timezone.utc)).total_seconds()) < 5     # 與真正的 UTC 時間是同一瞬間


def test_d03_cross_midnight_weekend_and_long_holiday():
    # 週五 23:59 → 週六 00:01：上市日行情（18:00）應有日期都是週五
    a = datetime(2026, 12, 18, 23, 59, tzinfo=TPE)
    b = datetime(2026, 12, 18, 16, 1, tzinfo=timezone.utc).astimezone(TPE)      # 台北週六 00:01
    assert freshness.expected_date("18:00", a, NOHOL) == "2026-12-18"
    assert freshness.expected_date("18:00", b, NOHOL) == "2026-12-18"
    # 連假：週一、週二國定假日 → 週三上午仍應是上週五
    hol = lambda d: d.strftime("%Y-%m-%d") in ("2026-12-21", "2026-12-22")      # noqa: E731
    assert freshness.expected_date("18:00", datetime(2026, 12, 23, 9, 0, tzinfo=TPE), hol) == "2026-12-18"
    # 臨時停市（颱風）當天：日曆判為休市 → 應有日期是前一個交易日，盤中快照不因停市告警
    typhoon = lambda d: d.strftime("%Y-%m-%d") == "2026-12-18"                  # noqa: E731
    at = datetime(2026, 12, 17, 13, 35, tzinfo=TPE).timestamp()
    dates = {"intraday": "2026-12-17", "_detail": {"intraday": {"at": at, "parts": []}}}
    it = _item(freshness.status(datetime(2026, 12, 18, 11, 0, tzinfo=TPE), dates, holiday=typhoon), "intraday")
    assert it["status"] == "ok" and it["expected"] == "2026-12-17"


def test_d03_other_callers_keep_lenient_calendar():
    """其他呼叫端（掃描目標日、首頁下一場次）維持原本 is_trading_day 的寬鬆行為，不因這次修改改變判斷。"""
    import inspect
    assert "holiday: Callable[[datetime], bool] = _is_holiday" in inspect.getsource(freshness.is_trading_day)


# ───────── 維運中心資料卡：日期異常與日曆不確定不可算成「已更新」 ─────────
def _ops_stubs(monkeypatch, fr):
    import freshness as F
    import source_health
    import official_pack
    monkeypatch.setattr(F, "status", lambda: fr)
    monkeypatch.setattr(source_health, "snapshot", lambda: {"sources": [{"host": "x", "state": "ok"}], "counts": {"ok": 1}})
    monkeypatch.setattr(source_health, "classify_down", lambda sh: {"crit": [], "off": [], "opt": [], "bak": []})
    monkeypatch.setattr(official_pack, "stats", lambda w: {"missing_rate": None})


def test_ops_data_card_counts_abnormal(monkeypatch):
    import ops_center
    items = [{"name": "A", "status": "ok"}, {"name": "B", "status": "abnormal", "date": "2026-12-21",
                                               "detail_text": "日期超過台北今天（未來日期）"}]
    _ops_stubs(monkeypatch, {"items": items, "calendar": "ok"})
    c = ops_center._card("data", "資料品質", "")
    ops_center.card_data(c, {})
    assert ["資料時效", "已更新 1、落後 0、未知 0、日期異常 1"] in c["facts"]
    assert c["state"] == "warn" and "日期不合理" in c["note"]


def test_ops_data_card_calendar_uncertain(monkeypatch):
    import ops_center
    items = [{"name": n, "status": "unknown", "detail": "calendar_uncertain"} for n in "AB"]
    _ops_stubs(monkeypatch, {"items": items, "calendar": "uncertain"})
    c = ops_center._card("data", "資料品質", "")
    ops_center.card_data(c, {})
    assert c["state"] == "unk" and "交易日曆" in c["note"]
