"""財經日曆正確性／時效（2026-11-06）：公布時段短快取判斷、FRED 官方是否已納入本期。
對應使用者回報：公布當下顯示錯值（FMP 初值），過一段時間才恢復正確。"""
from datetime import datetime, timezone
import econ_calendar as ec

_UTC = timezone.utc


# ── _hot_window：美國數據密集公布時段（平日美東 08:25–10:45）──
def test_hot_window_at_830_et_weekday():
    # 2026-11-06 週四，EST(UTC-5)；08:30 ET = 13:30 UTC
    assert ec._hot_window(datetime(2026, 11, 6, 13, 30, tzinfo=_UTC)) is True


def test_hot_window_1000_et_weekday():
    assert ec._hot_window(datetime(2026, 11, 6, 15, 0, tzinfo=_UTC)) is True   # 10:00 ET


def test_not_hot_window_afternoon():
    assert ec._hot_window(datetime(2026, 11, 6, 20, 0, tzinfo=_UTC)) is False  # 15:00 ET


def test_not_hot_window_weekend():
    assert ec._hot_window(datetime(2026, 11, 7, 13, 30, tzinfo=_UTC)) is False  # 週六


# ── _fred_release_values：用 FRED 歷史版本判斷已公布事件的公佈值／前值（2026-12-16 取代 _fred_is_current）──
def _vin(sid, units, rel, a, b):
    d_rel, d_pre = ec._vintage_pair_dates(rel)
    return {(sid, units, d_rel): a, (sid, units, d_pre): b}


def test_new_period_in_fred_gives_first_release_and_revised_prior():
    # 公布日版本多了一期 → 公佈值＝首次公布值、前值＝同版本上一期（修正後前值）
    vin = _vin("PAYEMS", "chg", "2026-12-04",
               [("2026-11-01", 64.0), ("2026-10-01", 119.0), ("2026-09-01", 22.0)],
               [("2026-10-01", 108.0), ("2026-09-01", 22.0)])
    assert ec._fred_release_values("PAYEMS", "chg", "2026-12-04", vin) == ("in", 64.0, 119.0)


def test_pce_two_month_lag_still_detected():
    # PCE：觀測日距公布日約兩個月，舊的「間隔 ≤ 1.6 週期」推估永遠判成尚未納入；歷史版本比對不受影響
    vin = _vin("PCEPI", "pc1", "2026-11-26",
               [("2026-10-01", 2.8), ("2026-09-01", 2.7)], [("2026-09-01", 2.7), ("2026-08-01", 2.6)])
    assert ec._fred_release_values("PCEPI", "pc1", "2026-11-26", vin) == ("in", 2.8, 2.7)


def test_not_yet_ingested_keeps_actual_empty():
    # 公布日版本與前一天相同 → FRED 尚未納入：公佈值留空，前值＝公布前最後一筆
    same = [("2026-11-01", 2.9), ("2026-10-01", 3.0)]
    vin = _vin("CPIAUCNS", "pc1", "2026-12-10", same, list(same))
    assert ec._fred_release_values("CPIAUCNS", "pc1", "2026-12-10", vin) == ("pending", None, 2.9)


def test_revision_of_same_period_uses_previous_estimate_as_prior():
    # GDP 第二次估計：同一期數值改變 → 公佈值＝新估計、前值＝前一次估計
    vin = _vin("A191RL1Q225SBEA", "lin", "2026-11-25",
               [("2026-07-01", 3.1), ("2026-04-01", 3.8)], [("2026-07-01", 2.9), ("2026-04-01", 3.8)])
    assert ec._fred_release_values("A191RL1Q225SBEA", "lin", "2026-11-25", vin) == ("in", 3.1, 2.9)


def test_query_failure_fills_nothing():
    vin = _vin("ICSA", "lin", "2026-12-10", None, [("2026-11-29", 230000.0)])
    assert ec._fred_release_values("ICSA", "lin", "2026-12-10", vin) == ("fail", None, None)


def test_us_release_date_uses_eastern_date():
    # 台北 12/17 03:00＝美東 12/16 14:00：歷史版本要用美東日期
    assert ec._us_release_date({"dt": "2026-12-16T19:00:00+00:00", "date": "2026-12-17"}) == "2026-12-16"
    assert ec._us_release_date({"dt": "2026-12-10", "date": "2026-12-10"}) == "2026-12-10"


def test_same_value_revision_uses_vintage_dates(monkeypatch):
    # GDP 再次估計剛好與前次相同：數值沒變，但 FRED 那天有新版本 → 已公布（公佈值＝前值），不是「尚未取得」
    same = [("2026-07-01", 2.8), ("2026-04-01", 3.8)]
    vin = _vin("A191RL1Q225SBEA", "lin", "2026-11-25", same, list(same))
    monkeypatch.setattr(ec, "_fred_has_vintage", lambda sid, d: d == "2026-11-25")
    assert ec._fred_release_values("A191RL1Q225SBEA", "lin", "2026-11-25", vin) == ("in", 2.8, 2.8)
    monkeypatch.setattr(ec, "_fred_has_vintage", lambda sid, d: False)
    assert ec._fred_release_values("A191RL1Q225SBEA", "lin", "2026-11-25", vin) == ("pending", None, 2.8)


def test_recent_vintages_not_cached(monkeypatch):
    # 近兩天的版本不記住（FRED 入庫延遲、日期回填時才不會卡在舊版本）；更早的才記
    from datetime import datetime, timedelta
    ec._cache.clear()
    monkeypatch.setenv("FRED_API_KEY", "f")
    calls = []

    class R:
        status_code = 200

        def json(self):
            return {"observations": [{"date": "2026-11-01", "value": "1"}]}
    monkeypatch.setattr(ec.requests, "get", lambda url, **k: calls.append(k["params"]["realtime_end"]) or R())
    today = datetime.now(ec._ET)
    recent = (today - timedelta(days=1)).strftime("%Y-%m-%d")
    old = (today - timedelta(days=5)).strftime("%Y-%m-%d")
    for d in (recent, recent, old, old):
        ec._fred_obs_asof("X", "lin", d)
    assert calls == [recent, old]                                         # 12/30：近兩天的短暫記住（昨天 1 小時），不是每次都重問
    for h in list(ec._cache["recent"]):
        ec._cache["recent"][h] = (ec._cache["recent"][h][0] - 3700, ec._cache["recent"][h][1])
    ec._fred_obs_asof("X", "lin", recent)
    ec._fred_obs_asof("X", "lin", old)
    assert calls == [recent, old, recent]                                 # 時間到重問；更早的不再問
    ec._cache.clear()


def test_release_dates_per_release_and_fallback(monkeypatch):
    """2026-12-17：只問白名單內每個發布（fred/release/dates），不一次抓全部發布（63 天時間窗會逾時）；
    單一發布失敗時沿用最近一次成功的官方排程，全部失敗且沒有可沿用的才回 None。"""
    monkeypatch.setenv("FRED_API_KEY", "f")
    ec._cache.pop("reldates", None)
    asked = []
    fail = set()

    class R:
        def __init__(self, rid):
            self.rid = rid
            self.status_code = 500 if rid in fail else 200

        def json(self):
            return {"release_dates": [{"release_id": self.rid, "date": "2026-12-17"},
                                      {"release_id": self.rid, "date": "2027-03-01"},      # 時間窗外 → 不收
                                      {"release_id": 9999, "date": "2026-12-18"}]}         # 別的發布 → 不收

    def fake_get(url, **k):
        assert "fred/release/dates" in url and "releases/dates" not in url
        asked.append(k["params"]["release_id"])
        return R(k["params"]["release_id"])
    monkeypatch.setattr(ec.requests, "get", fake_get)
    out = ec._fred_future_releases("2026-12-01", "2026-12-31", [180, 10])
    assert sorted(asked) == [10, 180]
    assert out == [("2026-12-17", 10, ""), ("2026-12-17", 180, "")]
    asked.clear()
    ec._fred_future_releases("2026-12-01", "2026-12-31", [180, 10])
    assert not asked                                                   # 12/30：20 小時內問過的不再問
    for r in (10, 180):
        ec._cache["reldates"][r] = (ec._cache["reldates"][r][0] - 21 * 3600,) + ec._cache["reldates"][r][1:]
    fail.add(180)
    out = ec._fred_future_releases("2026-12-01", "2026-12-31", [180, 10])
    assert ("2026-12-17", 180, "") in out                              # 這輪失敗：沿用上次成功的排程
    fail.update({10})
    ec._cache["reldates"] = {}
    assert ec._fred_future_releases("2026-12-01", "2026-12-31", [180, 10]) is None   # 全失敗又沒得沿用


def test_snapshot_merge_skips_different_units(monkeypatch):
    snap = {"at": __import__("time").time() - 60,
            "events": [{"date": "2026-12-10", "zh": "JOLTS 職位空缺", "actual": 7.67, "unit": ""}]}
    monkeypatch.setattr(ec, "_snapshot_for", lambda src: snap)
    evs = [{"date": "2026-12-10", "zh": "JOLTS 職位空缺", "prev": 7600.0, "estimate": None, "actual": None, "unit": "千人"}]
    ec._merge_source_snapshots(evs, {"fmp"}, "2026-12-01", "2026-12-31")
    assert evs[0]["actual"] is None                                      # FMP 百萬 vs FRED 千人：不互補
    evs = [{"date": "2026-12-10", "zh": "JOLTS 職位空缺", "prev": None, "estimate": None, "actual": None, "unit": ""}]
    ec._merge_source_snapshots(evs, {"fmp"}, "2026-12-01", "2026-12-31")
    assert evs[0]["actual"] == 7.67                                      # 單位相同（都未標）照常補回
