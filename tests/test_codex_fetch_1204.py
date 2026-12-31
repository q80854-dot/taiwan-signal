"""2026-12-04 Codex 抓資料建議 4～6 項：期交所冷啟動不卡網頁、期貨日期不倒退、官方已最新不打 FinMind；
收盤日 K 只補缺的檔且分母固定；MIS 大批回空陣列記健檢失敗。不影響選股與評分。"""
import scheduled_jobs
import time
from datetime import datetime, timezone

import pytest


# ── 第 4 項：期交所 ──
# 盤後快照已確認 MIS 處理完收盤撮合（Codex 12/08 第 12 輪：補抓前要有這個證據）
_SETTLED_Q = {f"Z{i}": [10, 10, 1, "13:30:00", "2026-12-04"] for i in range(10)}

def test_apply_finmind_skips_when_official_is_current(monkeypatch):
    import taifex as T, finmind_data as fm
    called = []
    monkeypatch.setattr(fm, "futures_inst", lambda days=12: called.append(1) or {"ok": False})
    monkeypatch.setattr(T, "_need_newer", lambda d, now=None: False)
    v = {"futures": {"date": "2026-12-04", "items": {"a": 1}}}
    assert T.apply_finmind(v) is v and called == []


def test_merge_keeps_newer_futures_when_new_fetch_is_older():
    import taifex as T
    old = {"futures": {"date": "2026-12-04", "items": {"x": 1}, "source": "finmind"}, "futures_source": "FinMind（…）"}
    new = {"futures": {"date": "2026-12-03", "items": {"x": 2}}}
    m = T.merge_keep_last(new, old)
    assert m["futures"]["date"] == "2026-12-04" and m["futures_source"] == "FinMind（…）" and m["stale"] == []
    newer = {"futures": {"date": "2026-12-05", "items": {"x": 3}}}
    assert T.merge_keep_last(newer, old)["futures"]["date"] == "2026-12-05"


class _Store:
    def __init__(self, meta):
        self.meta = meta

    def get_meta(self, k, d=None):
        return self.meta.get(k, d)

    def set_meta(self, k, v):
        self.meta[k] = v


def test_summary_cold_start_serves_db_value_without_waiting(monkeypatch):
    import taifex as T
    started = []
    monkeypatch.setattr(T, "_cache", {"ts": 0.0, "v": None})
    monkeypatch.setattr(T, "_refreshing", {"on": False})
    monkeypatch.setattr(T, "fetch_taifex", lambda: (_ for _ in ()).throw(AssertionError("網頁請求不可同步等期交所")))

    class _Th:
        def __init__(self, target=None, name=None, daemon=None):
            pass

        def start(self):
            started.append(1)
    monkeypatch.setattr(T.threading, "Thread", _Th)
    monkeypatch.setattr(T, "_need_newer", lambda d, now=None: True)
    st = _Store({"taifex_last": {"rv": 2, "futures": {"v": 2, "date": "2026-12-03", "items": {"外資及陸資": {"equiv_net_oi": -100}}}}})
    out = T.summary(st)
    assert out["date"] == "2026-12-03" and out["stale"] == ["futures"]      # 照實帶舊日期並標舊資料
    T._cache["v"] = None
    st.meta["taifex_last"]["pcr"] = [{"date": "2026-12-02", "oi_ratio": 1.0}]
    monkeypatch.setattr(T, "_need_newer", lambda d, now=None: False)
    assert T.summary(st)["stale"] == ["pcr"]                                # 其他欄位日期不明：標沿用前次
    assert started == [1]                                                  # 背景只開一條更新


# ── 第 5 項：收盤日 K 只補缺的 ──
def _ts_tpe(hm):
    h, m = map(int, hm.split(":"))
    return datetime(2026, 12, 4, h - 8, m, tzinfo=timezone.utc).timestamp()


def _bf_setup(monkeypatch, meta, quotes):
    import app as A, realtime, stock_universe
    st = _Store(meta)
    import state_store
    monkeypatch.setattr(state_store, "store", st)
    monkeypatch.setattr(stock_universe, "build_full_universe",
                        lambda: [{"code": c, "market": "L"} for c in ("A", "B", "C", "D")])
    asked = []
    # 固定「現在」＝ 2026-12-04 13:45（正式排程 13:40～16:00 才跑）：final_bar_time_ok 不收晚於現在的成交時間，
    # 不固定的話台北 00:00～13:30 跑測試會失敗（12/09 00:08 CI 實測）
    import pytz as _pz
    from datetime import datetime as _d0
    monkeypatch.setattr(realtime, "now_tpe", lambda: _pz.timezone("Asia/Taipei").localize(_d0(2026, 12, 4, 13, 45)))
    monkeypatch.setattr(realtime, "fetch_mis", lambda pairs, workers=3, **k: asked.append(sorted(c for c, _ in pairs)) or quotes)
    return A, st, asked


def _q(date="2026-12-04", vol=10, time="13:30:00"):
    return {"date": date, "price": 10.0, "open": 9.0, "high": 11.0, "low": 8.5, "volume_lots": vol, "time": time}


def test_backfill_fetches_only_missing_and_keeps_denominator(monkeypatch):
    meta = {"day_bars_mis": {"date": "2026-12-04", "n": 2, "n_req": 4, "bars": {"A": [1, 2, 0.5, 1.5, 3], "B": [1, 1, 1, 1, 1]}},
            "intraday_snapshot": {"quotes": _SETTLED_Q, "at": _ts_tpe("13:35"), "n_stock_req": 4, "coverage": 0.95}}
    A, st, asked = _bf_setup(monkeypatch, meta, {"C": _q(), "D": _q(date="2026-12-03")})
    assert A._backfill_final_bars("2026-12-04") is True
    assert asked == [["C", "D"]]                                          # 只問缺的
    saved = st.meta["day_bars_mis"]
    assert set(saved["bars"]) == {"A", "B", "C"} and saved["n"] == 3 and saved["n_req"] == 4   # D 是舊日期不存
    assert saved["bars"]["A"] == [1, 2, 0.5, 1.5, 3]                      # 已存的不被覆蓋


def test_backfill_per_row_close_rule(monkeypatch):
    """補抓逐檔判斷（Codex＋Claude 12/08 第 8 輪）：13:40 前只補成交時間 13:30 以後的列；
    13:40 以後 MIS 已全部定案，最後成交早於 13:30 的冷門股（收盤沒有成交）也照補，不再整批多數決卡住。"""
    import realtime, pytz
    from datetime import datetime as _dt
    tz = pytz.timezone("Asia/Taipei")
    mk = lambda hm: {"day_bars_mis": {"date": "2026-12-04", "n": 2, "n_req": 4,
                                      "bars": {"A": [1, 2, 0.5, 1.5, 3], "B": [1, 1, 1, 1, 1]}},
                     "intraday_snapshot": {"quotes": _SETTLED_Q, "at": _ts_tpe("13:35"), "n_stock_req": 4, "coverage": 0.95}}
    A, st, asked = _bf_setup(monkeypatch, mk(0), {"C": _q(time="13:24:00"), "D": _q(time="13:30:00")})
    monkeypatch.setattr(realtime, "now_tpe", lambda: tz.localize(_dt(2026, 12, 4, 13, 38)))
    assert A._backfill_final_bars("2026-12-04") is True
    assert set(st.meta["day_bars_mis"]["bars"]) == {"A", "B", "D"}           # C 還停在 13:24：這次不補
    A, st, asked = _bf_setup(monkeypatch, mk(0), {"C": _q(time="13:24:00"), "D": _q(time="13:30:00")})
    monkeypatch.setattr(realtime, "now_tpe", lambda: tz.localize(_dt(2026, 12, 4, 13, 45)))
    assert A._backfill_final_bars("2026-12-04") is True
    assert set(st.meta["day_bars_mis"]["bars"]) == {"A", "B", "C", "D"}      # 13:40 以後：最後成交就是收盤


def test_backfill_falls_back_to_full_when_close_snapshot_incomplete(monkeypatch):
    meta = {"day_bars_mis": {"date": "2026-12-04", "n": 1, "n_req": 4, "bars": {"A": [1, 1, 1, 1, 1]}},
            "intraday_snapshot": {"quotes": _SETTLED_Q, "at": _ts_tpe("13:35"), "n_stock_req": 4, "coverage": 0.4}}
    A, st, asked = _bf_setup(monkeypatch, meta, {})
    assert A._backfill_final_bars("2026-12-04") is False and asked == []
    meta["intraday_snapshot"] = {"quotes": _SETTLED_Q, "at": _ts_tpe("13:20"), "n_stock_req": 4, "coverage": 0.99}   # 盤中的不算收盤快照
    assert A._backfill_final_bars("2026-12-04") is False
    meta["intraday_snapshot"] = {"quotes": _SETTLED_Q, "at": _ts_tpe("13:40"), "n_stock_req": 4, "coverage": 0.99}
    meta["day_bars_mis"] = {"date": "2026-12-03", "n": 4, "n_req": 4, "bars": {"A": [1, 1, 1, 1, 1]}}   # 昨天的不算
    assert A._backfill_final_bars("2026-12-04") is False and asked == []


def test_job_final_bars_uses_backfill_first(monkeypatch):
    from tests.test_data_reliability_1204 import _final_setup
    A, calls, sent = _final_setup(monkeypatch, 14, 0, False)
    monkeypatch.setattr(scheduled_jobs, "_backfill_final_bars", lambda d: True)
    A.job_final_bars()
    assert calls == []
    monkeypatch.setattr(scheduled_jobs, "_backfill_final_bars", lambda d: False)
    A.job_final_bars()
    assert len(calls) == 1


# ── 第 9 項：MIS 大批回空陣列不再記成功（先觀察，不計入斷路）──
def test_mis_empty_big_batch_recorded_as_failure_without_tripping(monkeypatch):
    import realtime as rt, source_health
    rec = []
    monkeypatch.setattr(source_health, "record", lambda url, ok, ms, code=None, err=None, hint=None: rec.append(ok) if url == rt.MIS_URL else None)      # 背景查休市表的連線也會記到這裡
    monkeypatch.setattr(rt, "_mis_throttle", lambda: None)

    class R:
        status_code = 200
        def json(self_): return {"msgArray": []}

    class S:
        headers = {}
        def get(self_, url, **k): return R()
    monkeypatch.setattr(rt, "_get_session", lambda: S())
    rt._stats.update({"mis_consec_fail": 0, "mis_breaker_until": None, "mis_empty": 0})
    big = [f"tse_{i}.tw" for i in range(20)]
    for _ in range(3):
        assert rt._fetch_batch(big) == {}
    assert rec == [False, False, False] and rt._stats["mis_empty"] == 3
    assert not rt._mis_breaker_open() and rt._stats["mis_consec_fail"] == 0
    rec.clear()
    rt._fetch_batch(["tse_9999.tw"])                    # 單檔查詢（可能代號無效）照舊不算失敗
    assert rec == []                                    # 12/06：也不算成功（不記健檢、不重置斷路器，見 test_fetch5_1206）


def test_update_hist_does_not_regress_db_futures_date():
    import taifex as T
    st = _Store({"taifex_last": {"rv": 2, "futures": {"v": 2, "date": "2026-12-04", "items": {"外資及陸資": {"equiv_net_oi": 1}}}}})
    T.update_hist(st, {"futures": {"v": 2, "date": "2026-12-03", "items": {"外資及陸資": {"equiv_net_oi": 2}}}, "pcr": []})
    assert st.meta["taifex_last"]["futures"]["date"] == "2026-12-04"
    T.update_hist(st, {"futures": {"v": 2, "date": "2026-12-05", "items": {"外資及陸資": {"equiv_net_oi": 3}}}, "pcr": []})
    assert st.meta["taifex_last"]["futures"]["date"] == "2026-12-05"


def test_backfill_full_when_universe_size_changed(monkeypatch):
    meta = {"day_bars_mis": {"date": "2026-12-04", "n": 2, "n_req": 2, "bars": {"A": [1, 1, 1, 1, 1], "B": [1, 1, 1, 1, 1]}},
            "intraday_snapshot": {"quotes": _SETTLED_Q, "at": _ts_tpe("13:40"), "n_stock_req": 4, "coverage": 0.99}}
    A, st, asked = _bf_setup(monkeypatch, meta, {})
    assert A._backfill_final_bars("2026-12-04") is False and asked == []     # 當時只要求 2 檔、現在清單 4 檔
