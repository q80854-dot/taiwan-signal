"""12/30 斷線備援六項：主要來源正常時不問備援、結果不變；抓不到時用上一份或第二個官方來源，而且只會多擋。"""
import datetime as dt
import json

import pytest

import backup_sources as bs
import calendar_events as ce
import data_fetcher as df
import fundamentals as fu
import material_news as mn
from state_store import store

D = lambda n: (ce._tw_taipei_today() + dt.timedelta(days=n)).isoformat()
ADJ = lambda code, act, n, cash="1.5": {"StockId": code, "StockName": "測試", "CorporateAction": act,
                                        "AdjustmentDate": D(n).replace("-", ""), "CashDividend(CapitalRepayment)NTD/share": cash}
# 三種「抓得到回應但不能用」＋逾時：都要當成沒有備援，不能當成沒有事件
BAD = [b"<html>blocked</html>", b"[]", b"{broken", TimeoutError("t")]


@pytest.fixture
def net(monkeypatch):
    """備援來源的回應；預設每一個都不該被問到。"""
    box = {"calls": [], "body": {}}

    def get(url, total=12):
        box["calls"].append(url)
        b = box["body"].get(url)
        if b is None:
            raise AssertionError(f"不該問 {url}")
        if isinstance(b, Exception):
            raise b
        if b[:5] == b"<html":
            raise bs.Refused("html")
        return b
    monkeypatch.setattr(bs, "_get", get)
    return box


# ── 除權息 ──
def _ex(monkeypatch, tw, otc):
    monkeypatch.setattr(ce, "_cache", {})
    monkeypatch.setattr(ce, "_fetch_ex", lambda url, m, meta=None: tw if m == "上市" else otc)
    monkeypatch.setattr(ce, "_save_last_good", lambda *a: None)
    monkeypatch.setattr(ce, "_load_last_good", lambda m, t: (None, None))
    return ce.get_ex_dividend()


ROW = lambda code, n, m: {"date": D(n), "code": code, "name": "測試", "type": "息", "cash": "1", "market": m}


def test_exdiv_normal_never_asks_backup(monkeypatch, net):
    r = _ex(monkeypatch, ([ROW("9001", 1, "上市")], None), ([ROW("9002", 2, "上櫃")], None))
    assert [x["code"] for x in r["items"]] == ["9001", "9002"] and not net["calls"] and "期交所" not in r["source"]


def test_exdiv_outage_adds_futures_adjustments_but_stays_unavailable(monkeypatch, net):
    net["body"][bs.TAIFEX_ADJ] = json.dumps([ADJ("9003", "除息", 1), ADJ("9004", "減資退還現金及除息", 2), ADJ("9005", "現增", 1),
                                             ADJ("9002", "除息", 2), ADJ("9006", "除息", 400), {"StockId": "9007", "CorporateAction": "除息", "AdjustmentDate": "x"}]).encode()
    r = _ex(monkeypatch, ([], "逾時"), ([ROW("9002", 2, "上櫃")], None))
    assert [x["code"] for x in r["items"]] == ["9003", "9002", "9004"]           # 重複、現增、太遠、壞日期都不加
    assert r["unavailable_markets"] and "期交所" in r["source"]                   # 不能因此說「除權息查過了」
    assert next(x for x in r["items"] if x["code"] == "9004")["cash"] == ""       # 減資退還金額不當成股利


@pytest.mark.parametrize("bad", BAD)
def test_exdiv_backup_failure_changes_nothing(monkeypatch, net, bad):
    net["body"][bs.TAIFEX_ADJ] = bad
    r = _ex(monkeypatch, ([], "逾時"), ([ROW("9002", 2, "上櫃")], None))
    assert [x["code"] for x in r["items"]] == ["9002"] and r["unavailable_markets"]
    bs.taifex_ex_dividend()
    assert len(net["calls"]) == 1                                                 # 失敗後一段時間內不再問


# ── 重大訊息 ──
CSV = ('出表日期,發言日期,發言時間,公司代號,公司名稱,主旨,符合條款,事實發生日,說明\n'
       '"1151230","1151229","63812","9001","測試","公告本公司財務\n困難","x","1151229","第一行\n第二行"\n'
       '"1151230","1151229","63812","9002","測試","公告股利","x","1151229","無"\n').encode("utf-8-sig")


class _R:
    def __init__(self, js, code=200):
        self.status_code, self._j, self.headers = code, js, {}

    def json(self):
        if isinstance(self._j, Exception):
            raise self._j
        return self._j


@pytest.fixture
def news(monkeypatch, net):
    monkeypatch.setattr(fu, "_cache", {})
    monkeypatch.setattr(mn, "latest_archived", lambda m, max_days=7: [])
    monkeypatch.setattr(fu, "MATERIAL_NEWS_NEGATIVE_KEYWORDS", ["困難"])
    monkeypatch.setattr(df, "recent_open_days", lambda n: ["20261230", "20261229"])

    def src(js, code=200):
        f = (lambda *a, **k: (_ for _ in ()).throw(js)) if isinstance(js, TimeoutError) else (lambda *a, **k: _R(js, code))
        monkeypatch.setattr(fu.requests, "get", f)
        monkeypatch.setattr(fu.source_client, "get", f) if hasattr(fu, "source_client") else None
    return src, net, monkeypatch


OFF = [{"發言日期": "1151229", "公司代號": "9009", "主旨 ": "公告週轉困難"}]


def test_news_normal_never_asks_backup(news):
    src, net, _ = news
    src(OFF)
    assert fu._fetch_material_news_map() == ({"9009": [{"date": "1151229", "subject": "公告週轉困難"}]}, True) and not net["calls"]


@pytest.mark.parametrize("js,code", [([], 200), ({}, 503), (ValueError("html"), 200), (TimeoutError("t"), 200)])
def test_news_outage_uses_mops_file(news, js, code):
    src, net, _ = news
    src(js, code)
    net["body"][bs.MOPS_NEWS] = CSV
    m, ok = fu._fetch_material_news_map()
    assert ok is True and list(m) == ["9001"] and m["9001"][0]["date"] == "1151229" and "困難" in m["9001"][0]["subject"]


def test_old_mops_file_still_blocks_but_is_not_called_checked(news):
    src, net, _ = news
    src({}, 503)
    net["body"][bs.MOPS_NEWS] = CSV.replace(b"1151230", b"1151130")
    m, ok = fu._fetch_material_news_map()
    assert list(m) == ["9001"] and ok is False


@pytest.mark.parametrize("bad", BAD)
def test_news_both_down_uses_archive_but_does_not_claim_checked(news, bad):
    src, net, mp = news
    src({}, 503)
    net["body"][bs.MOPS_NEWS] = bad
    mp.setattr(mn, "latest_archived", lambda m, max_days=7: [{"code": "9001", "name": "測", "date": "2026-12-29", "time": "", "subject": "財務困難"},
                                                             {"code": "9002", "name": "測", "date": "2026-12-29", "time": "", "subject": "公告"}])
    for _ in range(2):                                         # 第二次走「2 分鐘內不重抓」：名單不能變空
        assert set(fu.fetch_material_news_risk_map()) == {"9001"} and fu.material_news_fetch_ok() is False
    mp.setattr(mn, "latest_archived", lambda m, max_days=7: [])
    fu._cache.clear()
    assert fu.fetch_material_news_risk_map() == {} and fu.material_news_fetch_ok() is False


def test_archive_only_returns_latest_day_within_a_week():
    mn.ensure_table()
    now = dt.datetime.now(mn._TPE)
    day = lambda n: (now - dt.timedelta(days=n)).strftime("%Y-%m-%d")
    with store._conn() as c:
        c.execute("DELETE FROM material_news")
    mn.archive([mn.parse_row({"公司代號": "9001", "發言日期": str(int(day(n)[:4]) - 1911) + day(n)[5:7] + day(n)[8:], "發言時間": "80000", "主旨": f"公告{n}"}, m)
                  for n, m in ((2, "上市"), (3, "上市"), (1, "上櫃"))])
    assert [x["subject"] for x in mn.latest_archived("上市")] == ["公告2"] and mn.latest_archived("上市", 1) == []
    with store._conn() as c:
        c.execute("DELETE FROM material_news")


# ── 休市表 ──
@pytest.fixture
def hol(monkeypatch, net):
    monkeypatch.setattr(df, "_cache", {})
    monkeypatch.setattr(df, "_holiday_fail_until", 0.0)
    monkeypatch.setattr(df, "network_allowed", lambda: True)

    def src(js, code=200):
        df._holiday_fail_until = 0.0
        df._cache.clear()
        monkeypatch.setattr(df.requests, "get", lambda *a, **k: _R(js, code))
    return src, net


def _cal(year, off):
    d, out = dt.date(year, 1, 1), ["西元日期,星期,是否放假,備註"]
    while d.year == year:
        out.append(f"{d:%Y%m%d},x,{2 if d.weekday() > 4 or d.isoformat() in off else 0},")
        d += dt.timedelta(days=1)
    return "\r\n".join(out).encode("utf-8-sig")


def _weekdays(year, n):
    d, out = dt.date(year, 3, 1), []
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += dt.timedelta(days=1)
    return out


OFFICIAL = [{"Name": "開國紀念日", "Date": "1160101", "Weekday": "五", "Description": ""}]


def test_holiday_normal_never_asks_backup_and_is_kept(hol):
    src, net = hol
    src(OFFICIAL)
    assert df._fetch_official_holiday_set() == {"2027-01-01"} and not net["calls"]
    assert store.get_meta(df._HOLIDAY_LAST_KEY) == ["2027-01-01"]


def test_holiday_outage_uses_last_copy_plus_office_calendar(hol, monkeypatch):
    src, net = hol
    src(OFFICIAL)
    df._fetch_official_holiday_set()
    y = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=8)).year
    off, url = _weekdays(y, 12), "https://www.dgpa.gov.tw/f.csv"
    name = f"{y - 1911}年中華民國政府行政機關辦公日曆表"
    net["body"] = {bs.CALENDAR_META: json.dumps({"result": {"distribution": [
        {"resourceDescription": name, "resourceDownloadUrl": url}, {"resourceDescription": name + "_Google行事曆專用", "resourceDownloadUrl": "x"}]}}).encode(),
        url: _cal(y, off)}
    src({}, 503)
    got = df._fetch_official_holiday_set()
    assert got == {"2027-01-01"} | set(off)
    assert df._fetch_official_holiday_set() == got and len(net["calls"]) == 2                 # 冷卻中沿用，不重問
    assert df.holiday_calendar_source() == "static" and df.tw_holiday_calendar()["source"][str(y)] != "official"
    src(OFFICIAL)
    assert df._fetch_official_holiday_set() == {"2027-01-01"} and not df._holiday_back          # 官方恢復就不用備援


@pytest.mark.parametrize("bad", BAD)
def test_holiday_everything_down_falls_back_to_builtin(hol, bad):
    src, net = hol
    net["body"][bs.CALENDAR_META] = bad
    src({}, 503)
    assert df._fetch_official_holiday_set() is None
    assert df._is_national_holiday(dt.datetime(2027, 1, 1)) is True and df._is_national_holiday(dt.datetime(2027, 1, 4)) is False


def test_office_calendar_rejects_incomplete_files():
    good = _cal(2026, _weekdays(2026, 12))
    assert len(bs.parse_office_calendar(good, 2026)) == 12
    for b in (good[:3000], _cal(2026, []), _cal(2025, _weekdays(2025, 12))):
        with pytest.raises(ValueError):
            bs.parse_office_calendar(b, 2026)


# ── 停班判定：重啟時資料庫剛好讀不到 ──
def test_closure_is_read_again_when_database_was_down(monkeypatch):
    import state_store
    box = {"st": "error"}

    class S:
        def read_meta(self, k):
            return (box["st"], None if box["st"] == "error" else {"date": "2026-12-30", "reason": "typhoon", "source": "mis"})
    monkeypatch.setattr(state_store, "store", S())
    monkeypatch.setattr(df, "_dgpa_check", lambda now: None)
    monkeypatch.setattr(df, "_is_national_holiday", lambda now: False)
    monkeypatch.setattr(df, "_market_probe_today", lambda now: None)
    df._reset_typhoon_state()
    df._typhoon_state.pop("reload", None)
    now = dt.datetime(2026, 12, 30, 7, 0)
    assert df.refresh_typhoon_state(now) is None
    box["st"] = "ok"
    assert df.refresh_typhoon_state(now) == "typhoon"
    df._reset_typhoon_state()


# ── VIX ──
NOW = dt.datetime(2026, 11, 29, 22, 0, tzinfo=dt.timezone.utc)          # 應有收盤日 2026-11-27
VIX = lambda asof, src="cboe": {"price": 23.5, "prev": 21.0, "chg": 11.9, "chg_pt": 2.5, "source": src, "asof": asof}


@pytest.fixture
def vix(monkeypatch):
    import finmind_data as fd
    asked = []
    box = {"rows": []}
    monkeypatch.setattr(df, "_yf_history", lambda *a, **k: None)
    monkeypatch.setattr(df.requests, "get", lambda *a, **k: _R({}, 503))
    monkeypatch.setattr(fd, "fm_get", lambda *a, **k: asked.append(a) or {"rows": box["rows"], "ok": bool(box["rows"])})
    return monkeypatch, box, asked


def test_vix_normal_result_unchanged_and_kept(vix):
    mp, _, asked = vix
    mp.setattr(df, "_fetch_vix_sources", lambda now=None: VIX("2026-11-27"))
    assert df._fetch_vix(NOW) == VIX("2026-11-27") and not asked
    assert store.get_meta(df._VIX_LAST_KEY) == VIX("2026-11-27")


def test_vix_outage_uses_saved_close_only_for_the_expected_day(vix):
    _, _, asked = vix
    store.set_meta(df._VIX_LAST_KEY, VIX("2026-11-27"))
    assert df._fetch_vix(NOW)["price"] == 23.5 and not asked
    store.set_meta(df._VIX_LAST_KEY, VIX("2026-11-25"))
    assert df._fetch_vix(NOW) is None and len(asked) == 1


@pytest.mark.parametrize("rows,want", [
    ([{"date": "2026-11-25", "Close": 21.0}, {"date": "2026-11-27", "Close": 23.5}], 23.5),
    ([{"date": "2026-11-24", "Close": 21.0}, {"date": "2026-11-25", "Close": 23.5}], None),       # 晚一天
    ([{"date": "2026-11-24", "Close": 21.0}, {"date": "2026-11-27", "Close": 23.5}], None),       # 缺前一個交易日（11/26 感恩節休市）
    ([{"date": "2026-11-27", "Close": 23.5}], None),                                             # 沒有前一日，漲跌算不出來
    ([{"date": "2026-11-25", "Close": 21.0}, {"date": "2026-11-27", "Close": 235.0}], None), ([], None)])
def test_vix_finmind_must_match_the_expected_day(vix, rows, want):
    vix[1]["rows"] = rows
    v = df._fetch_vix(NOW)
    assert (v and v["price"]) == want and (v is None or (v["source"], v["prev"]) == ("finmind", 21.0))


# ── 三大法人 ──
def _inst(n):
    return {str(1000 + i): {"name": "測", "foreign_net": 1, "trust_net": 2, "total_net": 3, "dealer_net": 0, "signal": ""} for i in range(n)}


@pytest.fixture
def inst(monkeypatch):
    box = {"day": ({}, "error", None), "db": {}}
    today = df._open_in_last_weekdays(4)[0]          # 休市日跑測試時，最近一個交易日才是掃描會問的日子
    for k in ("_cache",):
        monkeypatch.setattr(df, k, {})
    monkeypatch.setattr(df, "_inst_day", lambda ds: box["day"])
    monkeypatch.setattr(df, "_inst_from_db", lambda ds: box["db"] if ds == today else {})
    monkeypatch.setattr(df, "_inst_before_publish", lambda: False)
    df._inst_fail_until.clear() if hasattr(df._inst_fail_until, "clear") else None
    store.set_meta("inst_partial", {})
    yield box, today
    store.set_meta("inst_partial", {})
    for m in (df._inst_src, df._inst_few, df._inst_used):
        m.clear()


def test_scan_normal_never_reads_database(inst, monkeypatch):
    box, _ = inst
    monkeypatch.setattr(df, "_inst_from_db", lambda ds: pytest.fail("來源正常時不該讀資料庫"))
    box["day"] = (_inst(1350), "ok", "twse_t86")
    assert df.fetch_institutional_flow(wait=-1) == _inst(1350)


def test_scan_outage_reads_the_complete_same_day_batch(inst):
    box, today = inst
    box["db"] = _inst(1350)
    assert len(df.fetch_institutional_flow(wait=-1)) == 1350 and df._inst_used["inst_today"] == today
    box["db"] = _inst(400)                                        # 資料庫那份也不完整：照原本規則，當作沒有
    df._cache.clear(); df._inst_src.clear()
    df._inst_fail_until.clear() if hasattr(df._inst_fail_until, "clear") else None
    assert df.fetch_institutional_flow(wait=-1) == {}


def test_morning_scan_after_restart_uses_the_previous_trading_day(inst, monkeypatch):
    box, today = inst
    prev = df.recent_open_days(3)
    prev = next(d for d in prev if d < df._tpe_today_str())
    monkeypatch.setattr(df, "_inst_before_publish", lambda: True)
    monkeypatch.setattr(df, "_open_in_last_weekdays", lambda n: [df._tpe_today_str(), prev])
    asked = []
    monkeypatch.setattr(df, "_inst_from_db", lambda ds: asked.append(ds) or (_inst(1350) if ds == prev else {}))
    monkeypatch.setattr(df, "_inst_day_memo", {})
    assert len(df.fetch_institutional_flow(wait=-1)) == 1350 and df._inst_used["inst_today"] == prev and asked == [prev]
    monkeypatch.setattr(df, "_inst_before_publish", lambda: False)        # 15:00 後今天的資料應該有了：不拿前一天頂替
    df._cache.clear()
    df._inst_fail_until.clear()
    assert df.fetch_institutional_flow(wait=-1) == {}


def test_partial_batch_does_not_replace_a_fuller_one(monkeypatch):
    class S:
        rows, wrote, meta = _inst(1350), [], {}

        def get_inst_day(self, iso):
            return self.rows

        def upsert_inst_daily(self, iso, res):
            self.wrote.append(len(res))
            return len(res)

        def get_meta(self, k, d=None):
            return self.meta.get(k, d)

        def set_meta(self, k, v):
            self.meta[k] = v
            return True
    s = S()
    box = {"n": 600}
    monkeypatch.setattr(df, "_inst_day", lambda ds: (_inst(box["n"]), "ok", "twse_t86"))
    df.collect_inst_daily("20261230", s)
    assert s.wrote == [] and "2026-12-30" not in s.meta.get("inst_partial", {})     # 600 檔不蓋 1,350 檔；完整的那份也不被記成不完整
    box["n"] = 1340
    df.collect_inst_daily("20261230", s)
    assert s.wrote == [1340]                                      # 完整的一批照常寫
    s.rows, box["n"] = {}, 600
    df.collect_inst_daily("20261230", s)
    assert s.wrote == [1340, 600]                                 # 還沒有資料時，部分的先存（原本就這樣）
