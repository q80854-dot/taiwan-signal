"""MIS 斷路器（2026-11-12 系統檢查以線上日誌確認）。

線上證據：今日盤中 realtime.fetch_mis 每分鐘「第 1 次、第 2 次」皆 RemoteDisconnected
（第 2 次已是重建的新連線），價格全靠富果備援；每次失敗又會重建 session、多打一次 MIS 首頁，
失敗越多打越兇。昨日同時段只偶發 Read timed out 且第 2 次即成功——今日是證交所主動切斷。
"""
import realtime as rt


def _reset():
    rt._stats.update({"mis_consec_fail": 0, "mis_breaker_until": None, "mis_skipped": 0})
    rt._session = None


class _Sess:
    def __init__(self, fail=True, calls=None):
        self.fail = fail
        self.calls = calls if calls is not None else []
        self.headers = {}

    def get(self, url, **k):
        self.calls.append(url)
        if self.fail:
            raise ConnectionError("Remote end closed connection without response")

        class R:
            status_code = 200
            # 12/06：成功要有資料列（空 msgArray 改算「無資料」，不再重置斷路器）
            def json(self_): return {"msgArray": [{"c": "2330", "z": "1000", "y": "990", "d": "20261204"}]}
        return R()


def test_breaker_trips_after_consecutive_failures_and_skips_requests(monkeypatch):
    _reset()
    calls = []
    monkeypatch.setattr(rt, "_get_session", lambda: _Sess(True, calls))
    monkeypatch.setattr(rt.time, "sleep", lambda s: None)
    rt._fetch_batch(["tse_2330.tw"])
    rt._fetch_batch(["tse_2330.tw"])
    assert rt._mis_breaker_open()                        # 連續 2 批失敗 → 跳閘
    n = len(calls)
    assert rt._fetch_batch(["tse_2330.tw"]) == {}        # 斷路中直接回空
    assert len(calls) == n                               # 不再白打注定失敗的請求
    assert rt._stats["mis_skipped"] == 1


def test_breaker_resets_on_success(monkeypatch):
    _reset()
    monkeypatch.setattr(rt.time, "sleep", lambda s: None)
    monkeypatch.setattr(rt, "_get_session", lambda: _Sess(True))
    rt._fetch_batch(["tse_2330.tw"])
    assert rt._stats["mis_consec_fail"] == 1
    monkeypatch.setattr(rt, "_get_session", lambda: _Sess(False))
    rt._fetch_batch(["tse_2330.tw"])
    assert rt._stats["mis_consec_fail"] == 0 and not rt._mis_breaker_open()


def test_breaker_reopens_probe_after_cooldown(monkeypatch):
    _reset()
    monkeypatch.setattr(rt.time, "sleep", lambda s: None)
    calls = []
    monkeypatch.setattr(rt, "_get_session", lambda: _Sess(True, calls))
    rt._fetch_batch(["a"]); rt._fetch_batch(["a"])
    rt._stats["mis_breaker_until"] = rt.time.time() - 1   # 冷卻結束
    before = len(calls)
    rt._fetch_batch(["a"])
    assert len(calls) > before                           # 冷卻後放一次試探
    assert rt._mis_breaker_open()                        # 試探仍失敗 → 立即再跳閘


def test_fresh_prices_falls_back_to_fugle_and_fails_closed(monkeypatch):
    """斷路中走既有富果備援；兩者皆無 → source_missing 不判斷，不以舊價替代。"""
    _reset()
    rt._stats["mis_breaker_until"] = rt.time.time() + 300
    import pytz as _pz
    from datetime import datetime as _dt
    monkeypatch.setattr(rt, "now_tpe", lambda: _pz.timezone("Asia/Taipei").localize(_dt(2026, 12, 8, 11, 30)))   # 成交時間不可晚於「現在」
    today = rt.now_tpe().strftime("%Y-%m-%d")
    monkeypatch.setattr(rt, "_known_closed_day", lambda n=None: False)   # 12/06：休市日不打富果；測試不受執行日影響
    # 富果列要過逐列檢查（12/08 第 7 輪）、標明市場、昨收等於快照留下的官方昨收（第 8 輪）
    monkeypatch.setattr(rt, "_off_cache", {"day": today, "map": {"2330": 99.0}, "at": 0})
    monkeypatch.setattr(rt, "fetch_fugle",
                        lambda c: {"price": 100.0, "date": today, "time": "11:00:00", "volume_lots": 5, "prev_raw": 99.0,
                                   "market_src": "TSE"} if c == "2330" else None)
    out = rt.fresh_prices([("2330", "TSE"), ("2317", "TSE")])
    assert out["prices"] == {"2330": 100.0}
    assert out["reasons"] == {"2317": "source_missing"}
    _reset()


def test_fetch_indices_skips_mis_while_breaker_open(monkeypatch):
    """斷路中指數不再對 MIS 各試 2 次，直接走既有官方日線備援（標 stale，非盤中即時）。"""
    _reset()
    rt._stats["mis_breaker_until"] = rt.time.time() + 300
    calls = []
    monkeypatch.setattr(rt, "_get_session", lambda: _Sess(True, calls))
    try:
        rt.fetch_indices()
    except Exception:
        pass                                             # 備援來源在測試環境可能不可用，這裡只驗證不打 MIS
    assert calls == []
    _reset()


# ── 2026-12-02：全域節流（每 5 秒約 3 個請求）＋漸進式斷路 ──
def test_global_throttle_spaces_requests_across_threads(monkeypatch):
    import threading
    _reset()
    stamps = []

    class S:
        headers = {}
        def get(self, url, **k):
            stamps.append(rt.time.time())

            class R:
                status_code = 200
                def json(self_): return {"msgArray": []}
            return R()
    monkeypatch.setattr(rt, "_get_session", lambda: S())
    monkeypatch.setattr(rt, "_MIS_MIN_INTERVAL", 0.15)
    ts = [threading.Thread(target=rt._fetch_batch, args=(["tse_2330.tw"],)) for _ in range(4)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    stamps.sort()
    gaps = [b - a for a, b in zip(stamps, stamps[1:])]
    assert len(stamps) == 4 and min(gaps) >= 0.14                     # 並行也不會同時打出去


def test_breaker_cooldown_grows_and_resets(monkeypatch):
    _reset()
    rt._stats["mis_trips"] = 0
    from datetime import datetime as _dt
    monkeypatch.setattr(rt, "now_tpe", lambda: rt.TZ.localize(_dt(2026, 12, 4, 20, 0)))   # 盤外
    monkeypatch.setattr(rt, "_get_session", lambda: _Sess(fail=True))
    monkeypatch.setattr(rt.time, "sleep", lambda s: None)
    cools = []
    for _ in range(5):
        rt._stats["mis_breaker_until"] = None
        rt._stats["mis_consec_fail"] = rt._MIS_TRIP_AFTER - 1
        t0 = rt.time.time()
        rt._fetch_batch(["tse_2330.tw"])
        cools.append(round((rt._stats["mis_breaker_until"] - t0) / 60))
    assert cools == [5, 10, 20, 30, 30]                                 # 5→10→20→30 分鐘封頂
    monkeypatch.setattr(rt, "_get_session", lambda: _Sess(fail=False))
    rt._stats["mis_breaker_until"] = None
    rt._fetch_batch(["tse_2330.tw"])
    # 2026-12-03：成功後連續失敗歸零，但跳閘次數保留到距上次跳閘超過 1 小時（否則漸進式冷卻永遠是第 1 次）
    assert rt._stats["mis_consec_fail"] == 0 and rt._stats["mis_trips"] == 5
    rt._stats["mis_last_trip_at"] = rt.time.time() - 3700
    rt._fetch_batch(["tse_2330.tw"])
    assert rt._stats["mis_trips"] == 0


def test_mis_200_non_json_counts_as_failure(monkeypatch):
    """MIS 被限流時回 HTTP 200 但內容是 HTML：要記成失敗（健檢與斷路都要看得到），不能當成功。"""
    _reset()
    rt._stats["mis_trips"] = 0
    rec = []
    monkeypatch.setattr(rt, "_mis_health", lambda ok, t0, code=None, err=None: rec.append(ok))
    monkeypatch.setattr(rt.time, "sleep", lambda s: None)

    class _Html:
        headers = {}
        def get(self, url, **k):
            class R:
                status_code = 200
                def json(self_): raise ValueError("Expecting value: line 22 column 1")
            return R()
    monkeypatch.setattr(rt, "_get_session", lambda: _Html())
    rt._stats["mis_consec_fail"] = rt._MIS_TRIP_AFTER - 1
    assert rt._fetch_batch(["tse_2330.tw"]) == {}
    assert rec and not any(rec)                       # 兩次嘗試都記失敗
    assert rt._mis_breaker_open()                    # 與連線失敗一樣會跳閘


def test_breaker_cooldown_capped_at_5min_during_session(monkeypatch):
    """2026-12-04：盤中漸進冷卻拉到 30 分鐘，09:00～10:16 快照全部 0 檔；盤中改為封頂 5 分鐘（只跳過一輪）。"""
    from datetime import datetime as _dt
    _reset()
    rt._stats["mis_trips"] = 0
    monkeypatch.setattr(rt, "now_tpe", lambda: rt.TZ.localize(_dt(2026, 12, 4, 9, 40)))
    monkeypatch.setattr(rt, "_get_session", lambda: _Sess(fail=True))
    monkeypatch.setattr(rt.time, "sleep", lambda s: None)
    cools = []
    for _ in range(4):
        rt._stats["mis_breaker_until"] = None
        rt._stats["mis_consec_fail"] = rt._MIS_TRIP_AFTER - 1
        t0 = rt.time.time()
        rt._fetch_batch(["tse_2330.tw"])
        cools.append(round((rt._stats["mis_breaker_until"] - t0) / 60))
    assert cools == [5, 5, 5, 5]


def test_no_send_when_breaker_tripped_while_waiting_for_throttle(monkeypatch):
    """2026-12-04（Codex）：排隊等節流時別的執行緒剛跳閘，等完不可再送出。"""
    _reset()
    calls = []
    monkeypatch.setattr(rt, "_get_session", lambda: _Sess(False, calls))
    monkeypatch.setattr(rt, "_mis_throttle", lambda: rt._stats.update({"mis_breaker_until": rt.time.time() + 300}))
    assert rt._fetch_batch(["tse_2330.tw"]) == {} and calls == []


def test_young_session_not_rebuilt_on_failure(monkeypatch):
    """2026-12-04（Codex）：限流時每次失敗都重建 session 會多打 MIS 首頁；同一個 session 未滿 5 分鐘不重建。"""
    _reset()
    s = _Sess(fail=True)
    monkeypatch.setattr(rt, "_mis_throttle", lambda: None)
    monkeypatch.setattr(rt.time, "sleep", lambda x: None)
    monkeypatch.setattr(rt, "_session", s)
    monkeypatch.setattr(rt, "_session_at", rt.time.time())
    rt._fetch_batch(["tse_2330.tw"])
    assert rt._session is s
    monkeypatch.setattr(rt, "_session_at", rt.time.time() - 400)
    rt._stats.update({"mis_consec_fail": 0, "mis_breaker_until": None})
    rebuilt = []
    monkeypatch.setattr(rt, "_get_session", lambda: rt._session or rebuilt.append(1) or s)
    rt._fetch_batch(["tse_2330.tw"])
    assert rebuilt                                       # 用超過 5 分鐘的 session 失敗後會重建

def test_fetch_indices_goes_through_throttle(monkeypatch):
    _reset()
    n, req = [], []
    monkeypatch.setattr(rt, "_mis_throttle", lambda: n.append(1))
    sess = _Sess(fail=False)
    _get = sess.get
    sess.get = lambda *a, **k: (req.append(1), _get(*a, **k))[1]
    monkeypatch.setattr(rt, "_get_session", lambda: sess)
    rt.fetch_indices(fallback=False)
    assert req and len(n) >= len(req)                    # 2026-12-08：加權＋櫃買合併成 1 個請求；每次請求前都先經過全域節流


def test_preopen_trip_does_not_block_session_beyond_5min(monkeypatch):
    """2026-12-04 審查：08:58 盤外跳閘（漸進冷卻 20 分鐘）時，進入盤中後最多只停到「最後一次跳閘後 5 分鐘」。"""
    from datetime import datetime as _dt
    _reset()
    now = rt.time.time()
    rt._stats["mis_last_trip_at"] = now - 360            # 6 分鐘前（08:58）跳閘
    rt._stats["mis_breaker_until"] = now + 14 * 60       # 盤外漸進冷卻還剩 14 分鐘
    monkeypatch.setattr(rt, "now_tpe", lambda: rt.TZ.localize(_dt(2026, 12, 7, 9, 4)))
    assert rt._mis_breaker_open() is False               # 盤中：已超過 5 分鐘 → 放行
    monkeypatch.setattr(rt, "now_tpe", lambda: rt.TZ.localize(_dt(2026, 12, 6, 9, 4)))   # 週日
    assert rt._mis_breaker_open() is True                # 盤外照舊
    rt._stats["mis_last_trip_at"] = now - 120            # 2 分鐘前才跳閘：盤中也要等滿 5 分鐘
    monkeypatch.setattr(rt, "now_tpe", lambda: rt.TZ.localize(_dt(2026, 12, 7, 9, 4)))
    assert rt._mis_breaker_open() is True
    _reset()
