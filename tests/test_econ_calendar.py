"""美國財經日曆 econ_calendar（2026-10-27）。

使用者要首頁財經日曆涵蓋美國重要數據、顯示前值/預測值/公佈值，資料來源「兩者結合」
（FMP 主、FRED 備援）。用 mock 驗證：沒金鑰回 no_source（不編造）、FMP 解析正確
（只收美國、UTC→台北、中文對照、數值、重要度）、FRED 只補有對應的官方發布且不覆蓋 FMP。
"""
from datetime import timedelta

import pytest

import econ_calendar as ec


class _Resp:
    def __init__(self, data, code=200):
        self._d = data
        self.status_code = code

    def json(self):
        return self._d


@pytest.fixture(autouse=True)
def _clear(request, monkeypatch):
    monkeypatch.setattr(ec, "_SNAP_META", f"t_{request.node.name}:")        # 測試共用一個資料庫：不拿別的測試存的快照來補
    ec._cache.clear()
    yield
    ec._cache.clear()


def test_no_source_when_no_keys(monkeypatch):
    monkeypatch.delenv("FMP_API_KEY", raising=False)
    monkeypatch.delenv("FRED_API_KEY", raising=False)
    out = ec.fetch_economic_calendar(force=True)
    assert out["status"] == "no_source" and out["events"] == []
    assert out["sources"] == {"fmp": False, "fred": False}


def test_fmp_parse_filter_tz_and_translate(monkeypatch):
    monkeypatch.setenv("FMP_API_KEY", "k")
    monkeypatch.delenv("FRED_API_KEY", raising=False)
    rows = [
        {"date": "2026-10-27 12:15:00", "country": "US", "event": "ADP Employment Change",
         "previous": "1.85", "estimate": None, "actual": None, "impact": "High"},
        {"date": "2026-10-28 12:30:00", "country": "US", "event": "CPI (YoY)",
         "previous": "3.0", "estimate": "3.1", "actual": "3.2", "impact": "High"},
        {"date": "2026-10-28 09:00:00", "country": "EU", "event": "German Ifo",
         "previous": "1", "estimate": "1", "actual": None, "impact": "Medium"},   # 非美國 → 濾掉
    ]
    monkeypatch.setattr(ec.requests, "get", lambda url, **k: _Resp(rows))
    out = ec.fetch_economic_calendar(force=True)
    assert out["status"] == "ok" and out["sources"]["fmp"] is True
    evs = out["events"]
    assert all(e["event"] != "German Ifo" for e in evs)            # 非美國被濾掉
    adp = next(e for e in evs if "ADP" in e["zh"])
    assert adp["time"] == "20:15" and adp["date"] == "2026-10-27"  # UTC 12:15 → 台北 20:15
    assert adp["prev"] == 1.85 and adp["importance"] == "高"
    cpi = next(e for e in evs if "CPI" in e["zh"])
    assert cpi["estimate"] == 3.1 and cpi["actual"] == 3.2 and cpi["time"] == "20:30"


def _route(release_dates=None, obs=None):
    """建立 fake requests.get：依 URL 路由 FRED 三端點（series/observations、series/release、
    releases/dates）。series/release 回傳每個數列所屬 release_id（權威對應）。"""
    sid2rid = {"PAYEMS": 50, "CPIAUCSL": 10, "ICSA": 180, "PCEPI": 54, "RSAFS": 25}

    def fake_get(url, **k):
        p = k.get("params") or {}
        if "series/observations" in url:
            o = obs.get(p.get("series_id"), {"observations": []}) if obs else {"observations": []}
            return _Resp(o(p) if callable(o) else o)       # callable：依 realtime（歷史版本）回不同資料
        if "series/release" in url:
            rid = sid2rid.get(p.get("series_id"))
            return _Resp({"releases": [{"id": rid}]}) if rid else _Resp({"releases": []})
        if "release/dates" in url:
            return _Resp({"release_dates": release_dates or []})
        return _Resp({"Error": "n/a"}, 403)
    return fake_get


def test_fred_release_whitelist_only(monkeypatch):
    # 只列白名單 release_id（含 series/release 動態補出的）；每日資料如 Federal Funds Data 不列。
    monkeypatch.delenv("FMP_API_KEY", raising=False)
    monkeypatch.setenv("FRED_API_KEY", "f")
    from datetime import datetime
    d = (datetime.now(ec._TPE) + timedelta(days=2)).strftime("%Y-%m-%d")
    releases = [
        {"date": d, "release_id": 10, "release_name": "Consumer Price Index"},                 # 靜態白名單 → 列
        {"date": d, "release_id": 180, "release_name": "Unemployment Insurance Weekly Claims"}, # series/release 動態補 → 列
        {"date": d, "release_id": 9999, "release_name": "Federal Funds Data"},                  # 每日資料、非白名單 → 不列
    ]
    monkeypatch.setattr(ec.requests, "get", _route(release_dates=releases))
    out = ec.fetch_economic_calendar(force=True)
    zhs = [e["zh"] for e in out["events"]]
    assert any("CPI" in z for z in zhs)                                   # 白名單 10 → 列
    assert any("初領失業" in z for z in zhs)                               # 動態補 180 → 列
    assert not any("Federal Funds" in e["event"] for e in out["events"])  # 每日資料不列（根因修正）
    assert not any("Obscure" in str(e) for e in out["events"])


def test_fred_free_enrichment_prev_actual(monkeypatch):
    # FMP 付費端點不可用（無金鑰），改以 FRED series/observations 免費補前值/公佈值。
    # ★ 2026-11-29 資料源備援總檢查 A6：本測試原本假設「今天的事件＝已公佈」且「FRED 最新一筆＝本期公佈值」，
    # 這正是要修的 bug（美國數據多在台北晚上才發布；FRED 常晚於官方更新，最新一筆其實是上一期）。
    # 改為與執行時刻無關的確定情境：昨天已發布、且 FRED 已納入本期 → 最新＝公佈、次新＝前值。
    monkeypatch.delenv("FMP_API_KEY", raising=False)
    monkeypatch.setenv("FRED_API_KEY", "f")
    from datetime import datetime
    now = datetime.now(ec._TPE)
    future = (now + timedelta(days=3)).strftime("%Y-%m-%d")
    yday = (now - timedelta(days=1)).strftime("%Y-%m-%d")
    o0 = (now - timedelta(days=31)).strftime("%Y-%m-%d")          # 本期觀測（距發布約一個週期內）
    o1 = (now - timedelta(days=62)).strftime("%Y-%m-%d")
    releases = [
        {"date": future, "release_id": 10, "release_name": "Consumer Price Index"},   # 未來 → 前值=最後公佈、公佈待出
        {"date": yday, "release_id": 50, "release_name": "Employment Situation"},      # 昨天已發布 → 最新=公佈、次新=前值
    ]
    # 歷史版本：公布日（昨天，美東）那天的版本多了本期 o0；前一天的版本最新只到 o1
    def payems(p):
        if p.get("realtime_end", "9999") >= ec._us_release_date({"dt": yday, "date": yday}):
            return {"observations": [{"date": o0, "value": "150"}, {"date": o1, "value": "180"}]}
        return {"observations": [{"date": o1, "value": "175"}]}
    obs = {
        "CPIAUCSL": {"observations": [{"date": "2026-09-01", "value": "3.2"}, {"date": "2026-08-01", "value": "3.0"}]},
        "PAYEMS": payems,
    }
    monkeypatch.setattr(ec.requests, "get", _route(release_dates=releases, obs=obs))
    out = ec.fetch_economic_calendar(force=True)
    evs = out["events"]
    cpi = next(e for e in evs if "CPI" in e["zh"])
    assert cpi["prev"] == 3.2 and cpi["actual"] is None          # 未來事件：前值=最後公佈、公佈值待出
    assert cpi["estimate"] is None and cpi["unit"] == "%（年增）"   # 預測值無免費來源；單位有標
    nfp = next(e for e in evs if "非農" in e["zh"])
    assert nfp["actual"] == 150 and nfp["prev"] == 180           # 已公佈且 FRED 已納入本期（前值＝公布日版本的上一期）
    assert nfp["unit"] == "千人" and nfp["source"] == "FRED"


def test_fred_stale_value_not_shown_as_actual(monkeypatch):
    # ★ A6：已發布但 FRED 尚未納入本期（最新一筆其實是上一期）→ 公佈值留空、該值只當前值，不以舊值冒充。
    monkeypatch.delenv("FMP_API_KEY", raising=False)
    monkeypatch.setenv("FRED_API_KEY", "f")
    from datetime import datetime
    now = datetime.now(ec._TPE)
    yday = (now - timedelta(days=1)).strftime("%Y-%m-%d")
    o0 = (now - timedelta(days=90)).strftime("%Y-%m-%d")          # 太舊：FRED 還沒更新到本期
    o1 = (now - timedelta(days=121)).strftime("%Y-%m-%d")
    releases = [{"date": yday, "release_id": 50, "release_name": "Employment Situation"}]
    # 公布日版本與前一天版本相同（FRED 還沒納入本期）
    obs = {"PAYEMS": {"observations": [{"date": o0, "value": "150"}, {"date": o1, "value": "180"}]}}
    monkeypatch.setattr(ec.requests, "get", _route(release_dates=releases, obs=obs))
    nfp = next(e for e in ec.fetch_economic_calendar(force=True)["events"] if "非農" in e["zh"])
    assert nfp["actual"] is None and nfp["prev"] == 150 and nfp["source"] == "FRED（本期待更新）"


def test_is_released_uses_actual_release_time():
    # ★ A6：有實際發布時刻者，時刻到了才算已公佈；只有日期者等到隔天
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc)
    today = now.astimezone(ec._TPE).strftime("%Y-%m-%d")
    assert ec._is_released({"dt": (now - timedelta(minutes=1)).isoformat(), "date": today}, today)
    assert not ec._is_released({"dt": (now + timedelta(hours=3)).isoformat(), "date": today}, today)
    assert not ec._is_released({"dt": today, "date": today}, today)
    yday = (now - timedelta(days=1)).astimezone(ec._TPE).strftime("%Y-%m-%d")
    assert ec._is_released({"dt": yday, "date": yday}, today)


def test_fomc_only_from_official_schedule(monkeypatch):
    # FOMC 來自 Fed 官方寫死日程，只在決議日出現、不天天寫、無編造數值。
    monkeypatch.delenv("FMP_API_KEY", raising=False)
    monkeypatch.setenv("FRED_API_KEY", "f")
    from datetime import datetime
    d = (datetime.now(ec._TPE) + timedelta(days=1)).strftime("%Y-%m-%d")
    # 給一筆白名單發布讓 sources.fred=True（FOMC 僅在有實際來源時加入）
    releases = [{"date": d, "release_id": 10, "release_name": "Consumer Price Index"}]
    monkeypatch.setattr(ec.requests, "get", _route(release_dates=releases))
    out = ec.fetch_economic_calendar(days_ahead=420, force=True)
    frm, to = out["window"]["from"], out["window"]["to"]
    exp = sorted({datetime.fromisoformat(i).astimezone(ec._TPE).strftime("%Y-%m-%d")
                  for i in ec._FOMC_DECISIONS_UTC
                  if frm <= datetime.fromisoformat(i).astimezone(ec._TPE).strftime("%Y-%m-%d") <= to})
    fomc = [e for e in out["events"] if "FOMC" in e["zh"]]
    assert sorted(e["date"] for e in fomc) == exp                    # 只在官方決議日（換算台北）
    assert len(fomc) == len(set(e["date"] for e in fomc))            # 不重複、不天天寫
    assert all(e["source"] == "Fed" and e["prev"] is None and e["estimate"] is None
               and e["actual"] is None for e in fomc)                # 無編造數值


def test_graceful_on_bad_fmp(monkeypatch):
    monkeypatch.setenv("FMP_API_KEY", "k")
    monkeypatch.delenv("FRED_API_KEY", raising=False)
    from state_store import store
    ec._cache.clear()
    monkeypatch.setattr(store, "get_meta", lambda k, d=None: None)
    monkeypatch.setattr(ec.requests, "get", lambda url, **k: _Resp({"Error Message": "limit"}))
    out = ec.fetch_economic_calendar(force=True)
    # 非 list → 當作這輪抓不到，不崩潰；設了金鑰卻抓不到＝fetch_failed（畫面講「來源暫時抓不到」，不說「暫不提供」）
    assert out["status"] == "fetch_failed" and out["events"] == []


def test_failed_fetch_falls_back_to_last_good(monkeypatch):
    """2026-10-29：已設金鑰但這次抓取失敗 → 沿用最近一次成功的資料（標 stale），不讓頁面變空。"""
    import time as _t
    monkeypatch.setenv("FMP_API_KEY", "k")
    monkeypatch.delenv("FRED_API_KEY", raising=False)
    ec._cache.clear()
    day = (ec.datetime.now(ec._UTC) + timedelta(days=1)).strftime("%Y-%m-%d")
    good = {"events": [{"date": day, "zh": "PCE"}], "status": "ok", "sources": {"fmp": True, "fred": False}, "at": _t.time()}
    ec._cache["econ_good"] = (_t.time(), good)
    monkeypatch.setattr(ec.requests, "get", lambda url, **k: _Resp({"Error Message": "limit"}))
    out = ec.fetch_economic_calendar(force=True)
    assert out["status"] == "ok" and out.get("stale") is True
    assert [(e["date"], e["zh"]) for e in out["events"]] == [(e["date"], e["zh"]) for e in good["events"]]
    assert out["events"][0]["stale_from"]["at"] > 0                    # 註明是幾點取得的


def test_long_outage_keeps_official_dates_only(monkeypatch):
    """12/30：FRED 連續超過 12 小時連不上，日程不可變空白；21 天內沿用官方排定日期，還沒公布的項目不帶舊的前值。"""
    import time as _t
    from state_store import store
    monkeypatch.setenv("FRED_API_KEY", "k")
    monkeypatch.delenv("FMP_API_KEY", raising=False)
    day = lambda n: (ec.datetime.now(ec._UTC) + timedelta(days=n)).strftime("%Y-%m-%d")
    at = _t.time() - 17 * 3600
    evs = [{"date": day(-90), "zh": "太舊", "actual": 1.0, "prev": 1.0, "estimate": None, "source": "FRED"},
           {"date": day(-1), "zh": "已公布", "actual": 2.5, "prev": 2.4, "estimate": None, "source": "FRED"},
           {"date": day(2), "zh": "未公布", "actual": None, "prev": 21.6, "estimate": None, "source": "FRED"}]
    good = {"events": evs, "status": "ok", "sources": {"fmp": False, "fred": True}, "at": at}
    monkeypatch.setattr(store, "get_meta", lambda k, d=None: dict(good) if k == "econ_last_good" else None)

    def down(url, **k):
        raise ec.requests.exceptions.ReadTimeout("timeout")
    monkeypatch.setattr(ec.requests, "get", down)
    ec._cache.clear()
    out = ec.fetch_economic_calendar(force=True)
    assert out["status"] == "ok" and out["stale"] is True and out["at"] == at      # 取得時間是舊的那一次，不是現在
    kept = [e for e in out["events"] if not e.get("official_date")]        # 官方年度日程補的日期另外測（test_fred_backup_1230）
    assert [(e["zh"], e["actual"], e["prev"]) for e in kept] == [("已公布", 2.5, 2.4), ("未公布", None, None)]
    assert all(e["stale_from"]["at"] == at for e in kept)
    import calendar_sources as cs
    from calendar_store import SourceError
    with pytest.raises(SourceError):                                   # 日曆頁不可把沿用的資料記成剛抓到
        cs._fetch_us_fred({})
    good["at"] = _t.time() - 22 * 86400
    ec._cache.clear()
    monkeypatch.setattr(ec, "_add_official", lambda *a: 0)
    assert ec.fetch_economic_calendar(force=True)["status"] == "fetch_failed"      # 超過 21 天又沒有官方日程：照實說抓不到
    ec._cache.clear()


def test_et_release_handles_dst():
    # ★ 2026-11-04：公佈時刻須依美東夏令/冬令正確換算成 UTC／台北時間
    # 冬令（11/1 後 EST=UTC-5）：08:30 ET → 13:30 UTC → 21:30 台北
    u, t = ec._et_release("2026-11-05", 8, 30)
    assert (u.hour, u.minute) == (13, 30)
    assert t.strftime("%H:%M") == "21:30"
    # 夏令（EDT=UTC-4）：08:30 ET → 12:30 UTC → 20:30 台北
    u2, t2 = ec._et_release("2026-07-29", 8, 30)
    assert (u2.hour, u2.minute) == (12, 30)
    assert t2.strftime("%H:%M") == "20:30"
    # 關鍵指標都有已知發布時刻（不再是「全日」）
    for z in ("非農就業人數（NFP）", "初領失業救濟金人數", "消費者物價指數（CPI）",
              "生產者物價指數（PPI）", "零售銷售"):
        assert z in ec._RELEASE_TIME_ET


def test_calendar_fills_release_time(monkeypatch):
    # FRED 來源原本只給日期；修正後應補上實際公佈時刻（台北 HH:MM）與 time_et
    monkeypatch.setenv("FMP_API_KEY", "")
    monkeypatch.setenv("FRED_API_KEY", "k")
    monkeypatch.setattr(ec, "_fmp_events", lambda f, t: None)
    # 一筆未來的 CPI 發布（release_id 10 已在白名單）
    future = (ec.datetime.now(ec._UTC) + timedelta(days=3)).strftime("%Y-%m-%d")
    monkeypatch.setattr(ec, "_fred_future_releases", lambda f, t, r=None: [(future, 10, "Consumer Price Index")])
    monkeypatch.setattr(ec, "_fred_series_release", lambda sid: None)
    monkeypatch.setattr(ec, "_fred_obs_latest", lambda sid, units="lin", n=4: [])
    out = ec.fetch_economic_calendar(force=True)
    cpi = [e for e in out["events"] if e["zh"] == "消費者物價指數（CPI）"]
    assert cpi and cpi[0]["time"] and cpi[0]["time"] != ""     # 不再是全日
    assert cpi[0].get("time_et") == "08:30 ET"


def test_employment_report_adds_unemployment_rate_and_new_series(monkeypatch):
    # 2026-12-16：就業報告（release 50）同時列出失業率；GDP、JOLTS 由 series/release 問出所屬發布並帶入重要度
    monkeypatch.delenv("FMP_API_KEY", raising=False)
    monkeypatch.setenv("FRED_API_KEY", "f")
    from datetime import datetime
    d = (datetime.now(ec._TPE) + timedelta(days=4)).strftime("%Y-%m-%d")
    sid2rid = {"ICSA": 180, "PCEPI": 54, "RSAFS": 9, "A191RL1Q225SBEA": 53, "JTSJOL": 192,
               "ADPMNUSNERSA": 194, "INDPRO": 13, "HOUST": 27, "PERMIT": 27, "HSN1F": 97, "BOPGSTB": 51}
    asked = []

    def fake_get(url, **k):
        p = k.get("params") or {}
        if "series/release" in url:
            asked.append(p.get("series_id"))
            rid = sid2rid.get(p.get("series_id"))
            return _Resp({"releases": [{"id": rid}]} if rid else {"releases": []})
        if "release/dates" in url:
            return _Resp({"release_dates": [{"date": d, "release_id": r, "release_name": n} for r, n in
                                            ((50, "Employment Situation"), (53, "Gross Domestic Product"),
                                             (192, "Job Openings and Labor Turnover Survey"),
                                             (27, "New Residential Construction"))]})
        if "series/observations" in url:
            return _Resp({"observations": [{"date": "2026-11-01", "value": "4.6"}]})
        return _Resp({}, 404)
    monkeypatch.setattr(ec.requests, "get", fake_get)
    evs = ec.fetch_economic_calendar(force=True)["events"]
    by = {e["zh"]: e for e in evs if e["date"] == d}
    assert {"非農就業人數（NFP）", "失業率", "GDP 國內生產毛額", "JOLTS 職位空缺"} <= set(by)
    assert by["失業率"]["time"] == by["非農就業人數（NFP）"]["time"] and by["失業率"]["unit"] == "%"
    assert by["JOLTS 職位空缺"]["importance"] == "中" and by["GDP 國內生產毛額"]["importance"] == "高"
    # 2026-12-17：同一份報告（New Residential Construction）的兩個頭條數據都列，各自帶單位
    assert by["新屋開工"]["unit"] == "千戶（年率）" and by["營建許可"]["importance"] == "低"
    assert "UNRATE" not in asked and "PPIFIS" not in asked          # 已在靜態白名單的不必再問
    n = len(asked)
    ec._cache.pop("econ", None)
    ec.fetch_economic_calendar(force=True)
    assert len(asked) == n                                          # 所屬發布一天內沿用，不每次重問
