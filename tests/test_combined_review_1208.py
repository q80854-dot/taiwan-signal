"""盤中備援＋今日分時合併後的 Claude 審查修正（2026-12-08）。"""
from datetime import datetime

import pytz

import realtime
import scheduled_jobs

TZ = pytz.timezone("Asia/Taipei")
TODAY = "2026-12-08"


class _St:
    def __init__(self, meta=None, fail=()):
        self.meta = dict(meta or {})
        self.fail = set(fail)
        self.writes = []

    def read_meta(self, k):
        if k in self.fail:
            return "error", None
        return ("ok", self.meta[k]) if k in self.meta else ("missing", None)

    def get_meta(self, k, d=None):
        return self.meta.get(k, d)

    def set_meta(self, k, v):
        self.writes.append(k)
        self.meta[k] = v
        return True


def test_tick_mis_value_beats_backup_in_index_last(monkeypatch):
    # 快照的指數請求失敗、指數卡只剩鉅亨值；每分鐘取點拿到新鮮的 MIS 值 → 指數卡改用 MIS（不用備援取代乾淨官方資料）
    monkeypatch.setattr(realtime, "now_tpe", lambda: TZ.localize(datetime(2026, 12, 8, 11, 5, 10)))
    st = _St({"index_last": {
        "TAIEX": {"price": 23010.0, "date": TODAY, "time": "11:05:00", "source": "cnyes"},
        "OTC": {"price": 300.0, "date": TODAY, "time": "11:00:00"}}})
    scheduled_jobs._merge_index_last(st, {"TAIEX": {"price": 23000.0, "date": TODAY, "time": "11:04:55"}})
    assert st.meta["index_last"]["TAIEX"]["price"] == 23000.0 and not st.meta["index_last"]["TAIEX"].get("source")
    assert st.meta["index_last"]["OTC"]["price"] == 300.0              # 沒抓到的保留舊值


def test_merge_index_last_read_error_does_not_write():
    st = _St({"index_last": {"OTC": {"price": 300.0, "date": TODAY}}}, fail={"index_last"})
    scheduled_jobs._merge_index_last(st, {"TAIEX": {"price": 23000.0, "date": TODAY, "time": "11:00:00"}})
    assert st.writes == []


def test_job_index_tick_writes_index_last(monkeypatch):
    import data_fetcher
    import state_store
    monkeypatch.setattr(realtime, "now_tpe", lambda: TZ.localize(datetime(2026, 12, 8, 11, 0, 30)))
    monkeypatch.setattr(realtime, "market_open", lambda *a: True)
    monkeypatch.setattr(data_fetcher, "get_market_session", lambda *a, **k: {"session": "open"})
    st = _St()
    monkeypatch.setattr(state_store, "store", st)
    seen = {}

    def _fi(fallback=True, deadline=None):
        seen["fallback"] = fallback
        return {"TAIEX": {"name": "加權指數", "price": 23000.0, "prev_close": 22900.0, "change": 100.0,
                          "change_pct": 0.44, "open": 22950.0, "high": 23010.0, "low": 22940.0,
                          "date": TODAY, "time": "11:00:20"},
                "OTC": {"name": "櫃買指數", "price": 299.0, "prev_close": 298.0, "date": "2026-12-05", "time": "13:30:00"}}
    monkeypatch.setattr(realtime, "fetch_indices", _fi)
    scheduled_jobs.job_index_tick()
    assert seen["fallback"] is False                                     # 每分鐘取點不問鉅亨、不用日線
    assert st.meta["index_last"]["TAIEX"]["price"] == 23000.0
    assert "OTC" not in st.meta["index_last"]                            # 前一交易日的值不寫成今天的指數卡
    assert [p[:2] for p in st.meta["index_intraday"]["series"]["TAIEX"]] == [["11:00", 23000.0]]


def test_append_series_skips_backup_source(monkeypatch):
    monkeypatch.setattr(realtime, "now_tpe", lambda: TZ.localize(datetime(2026, 12, 8, 11, 0)))
    st = _St()
    scheduled_jobs._append_index_series(st, {"indices": {"TAIEX": {"price": 1.0, "date": TODAY, "time": "10:59:00",
                                                                   "source": "cnyes"}}})
    assert "index_intraday" not in st.meta                              # 備援值只在指數卡，不進分時線與今日開高低


def test_pulse_series_downsampled_covers_whole_day():
    from tests._appsrc import app_source
    src = app_source()
    assert "series[-80:]" not in src
    series = [[f"{9 + m // 60:02d}:{m % 60:02d}", float(m), "x"] for m in range(271)]
    out = [p[:2] for p in (series if len(series) <= 80 else
                           [series[round(i * (len(series) - 1) / 79)] for i in range(80)])]
    assert len(out) == 80 and out[0] == ["09:00", 0.0] and out[-1] == ["13:30", 270.0]
