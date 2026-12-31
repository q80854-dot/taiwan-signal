"""2026-12-31 主機處理器與記憶體控管：只釘住行為，不量快慢（量測數字寫在提交說明）。"""
import gc
import importlib.util
import pathlib
import sys
import threading
import time

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]


@pytest.fixture
def hw(monkeypatch):
    import host_watch
    monkeypatch.setattr(host_watch, "_cpu", {"t": None, "used": 0.0, "now": None, "high": 0, "day": "", "peak": 0.0, "peak_at": None})
    monkeypatch.setattr(host_watch, "_web", {"n": 0})
    monkeypatch.setattr(host_watch, "_defer", {})
    monkeypatch.setattr(host_watch, "cpu_limit", lambda: 1.0)
    return host_watch


def test_gunicorn_sets_switch_interval_in_worker():
    spec = importlib.util.spec_from_file_location("_gconf", ROOT / "gunicorn.conf.py")
    m = importlib.util.module_from_spec(spec)
    old = sys.getswitchinterval()
    try:
        spec.loader.exec_module(m)
        assert sys.getswitchinterval() == old, "載入設定檔本身不改，只在 worker 裡改"
        m.post_fork(None, None)
        assert sys.getswitchinterval() == pytest.approx(0.0005)
    finally:
        sys.setswitchinterval(old)
    assert (m.workers, m.threads, m.max_requests) == (1, 12, 0)


# ── 處理器用量 ──
T0 = 1_798_700_400.0        # 台北 2026-12-31 15:00


def test_cpu_sample_now_peak_and_day_reset(hw):
    assert hw.sample(T0, 100.0) is None, "第一次只有起點，沒有數字"
    assert hw.describe()["cores"] is None
    assert hw.sample(T0 + 60, 130.0) == pytest.approx(0.5)
    assert hw.sample(T0 + 61, 131.0) == pytest.approx(0.5), "間隔太短沿用上一次"
    assert hw.sample(T0 + 120, 136.0) == pytest.approx(0.1)
    assert hw._cpu["peak"] == pytest.approx(0.5) and hw._cpu["peak_at"] == "15:01"
    hw.sample(T0 + 86400, 136.0 + 8628)
    assert hw._cpu["peak"] == pytest.approx(0.1), "換日重新記高點"


def test_describe_hides_yesterdays_peak(hw):
    hw.sample(T0 - 86400 * 30, 0.0)
    hw.sample(T0 - 86400 * 30 + 60, 30.0)
    d = hw.describe()
    assert d["cores"] == 0.5 and d["limit_cores"] == 1.0 and d["pct"] == 50.0
    assert d["peak_cores"] is None and d["peak_at"] is None, "不是今天的高點不當成今天的"


def test_cpu_limit_unknown_is_not_guessed(hw, monkeypatch):
    monkeypatch.setattr(hw, "cpu_limit", lambda: None)
    hw.sample(T0, 0.0)
    hw.sample(T0 + 60, 30.0)
    assert hw.describe()["limit_cores"] is None and hw.describe()["pct"] is None


# ── 忙碌時延後不急的工作 ──
def test_busy_needs_two_high_minutes(hw):
    hw.sample(T0, 0.0)
    hw.sample(T0 + 60, 57.0)
    assert not hw.busy() and not hw.defer("a")
    hw.sample(T0 + 120, 114.0)
    assert hw.busy() and hw.defer("a")
    hw.sample(T0 + 180, 115.0)
    assert not hw.busy() and not hw.defer("a")


def test_defer_has_a_time_limit(hw):
    hw._web["n"] = hw.BUSY_WEB
    assert hw.defer("補抓") and hw.defer("補抓")
    hw._defer["補抓"] -= hw.DEFER_MAX
    assert not hw.defer("補抓"), "連續讓太久就照跑"
    assert hw.defer("補抓"), "跑過一次後重新計時"


def test_only_self_repeating_jobs_are_deferred():
    """掃描、報告、行情、一天一次的工作都不可以因為主機忙而不跑。"""
    import ast
    import scheduled_jobs
    tree = ast.parse(pathlib.Path(scheduled_jobs.__file__).read_text(encoding="utf-8"))
    users = {f.name for f in tree.body if isinstance(f, ast.FunctionDef) and f.name != "_host_defer"
             for n in ast.walk(f) if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "_host_defer"}
    assert users == {"job_gap_repair", "job_data_engine_audit", "job_official_bars_backfill", "job_econ_warm", "_arrivals_kick"}
    for f in ("scanner.py", "signal_engine.py", "risk_manager.py", "data_fetcher.py", "realtime.py", "reports.py"):
        assert "host_watch" not in (ROOT / f).read_text(encoding="utf-8")


def test_gap_repair_waits_when_host_is_busy(hw, monkeypatch):
    import gap_repair
    import scheduled_jobs as sj
    from scanner import scanner
    monkeypatch.setattr(type(scanner), "is_scanning", property(lambda s: False))
    monkeypatch.setattr(sj, "_mem_hold", lambda n: False)
    ran = []
    monkeypatch.setattr(gap_repair, "step", lambda: ran.append(1))
    hw._web["n"] = hw.BUSY_WEB
    sj.job_gap_repair()
    assert not ran
    hw._web["n"] = 0
    sj.job_gap_repair()
    assert ran == [1]


def test_web_requests_are_counted_and_released(hw):
    import app
    seen = []
    app.app.before_request_funcs[None].append(lambda: seen.append(hw._web["n"]))
    try:
        c = app.app.test_client()
        c.get("/healthz")
        c.get("/不存在")
    finally:
        app.app.before_request_funcs[None].pop()
    assert seen and max(seen) == 1 and hw._web["n"] == 0


def test_web_counter_ignores_unpaired_leave(hw):
    t = threading.Thread(target=hw.web_leave)
    t.start()
    t.join()
    assert hw._web["n"] == 0


# ── 垃圾回收與記憶體 ──
def test_settle_freezes_and_still_collects_dropped_objects(hw):
    import weakref

    class X:
        pass
    try:
        a = X()
        a.me = a
        r = weakref.ref(a)
        hw.settle()
        assert gc.get_freeze_count() > 1000
        del a
        gc.collect()
        assert r() is not None, "凍結期間不檢查"
        hw.settle()
        assert r() is None, "下一次整理會先解除，放掉的循環物件收得回來"
    finally:
        gc.unfreeze()


def test_settle_drops_only_expired_bars(hw, monkeypatch):
    import data_fetcher as df
    import mem_watch
    import scheduled_jobs as sj
    now = time.time()
    monkeypatch.setattr(df, "_cache", {"ohlcv_2330.TW_daily": {"data": 1, "ts": now - 7300}, "ohlcv_2317.TW_daily": {"data": 2, "ts": now - 60},
                                       "market_overview": {"data": 3, "ts": 0}})
    monkeypatch.setattr(hw, "_sweeps", [])
    monkeypatch.setattr(mem_watch, "_reclaimers", {})
    monkeypatch.setattr(mem_watch, "_on_ineffective", [])
    sj.wire_memory_relief()
    sj.wire_memory_relief()
    assert hw._sweeps == [sj._reclaim_old_bars], "重複登記只算一次"
    try:
        hw.settle()
    finally:
        gc.unfreeze()
    assert df._effective_ohlcv_ttl() <= 3600, "暫存最長 1 小時，2 小時以上的不會再被讀出"
    assert sorted(df._cache) == ["market_overview", "ohlcv_2317.TW_daily"]


def test_memory_day_peak(monkeypatch):
    import mem_watch
    monkeypatch.setattr(mem_watch, "_day", {"end": 0.0, "mb": 0.0, "at": None})
    d = mem_watch.describe()
    if d["rss_mb"] is None:
        pytest.skip("這個平台讀不到常駐記憶體")
    assert d["day_mb"] >= d["rss_mb"] - 1 and d["day_at"]
    mem_watch._day["mb"] = 99999.0
    assert mem_watch.describe()["day_mb"] == 99999
    mem_watch._day["end"] = 0.0
    assert mem_watch.describe()["day_mb"] < 99999, "換日重新記"


# ── 壓縮好的首頁檔案跨重啟沿用 ──
def test_brotli_reused_after_restart(monkeypatch, tmp_path):
    brotli = pytest.importorskip("brotli")
    import assets
    body = b"/* x */ body{color:red}" * 50
    monkeypatch.setattr(assets, "_load", lambda: {"assets": {"dash.0123456789ab.css": (body, "text/css")}})
    monkeypatch.setattr(assets, "_br", {})
    n = []
    real = brotli.compress
    monkeypatch.setattr(brotli, "compress", lambda *a, **k: n.append(1) or real(*a, **k))
    assert assets.precompress() == 1 and n == [1]
    first = dict(assets._br)
    assets._br.clear()                                       # 重新啟動：記憶體空了
    assert assets.precompress() == 1 and n == [1], "同一版直接取回，不重壓"
    assert assets._br == first and brotli.decompress(first["dash.0123456789ab.css"]) == body
    assert assets.get("dash.0123456789ab.css.br") is None, "壓縮檔對外拿不到"
    # 存的內容和本版對不上：不採用，重新壓並覆蓋
    assets._br["dash.0123456789ab.css"] = real(b"other")
    assets._save_br("dash.0123456789ab.css")
    assets._br.clear()
    assets.precompress()
    assert n == [1, 1] and brotli.decompress(assets._br["dash.0123456789ab.css"]) == body


def test_brotli_works_without_database(monkeypatch):
    pytest.importorskip("brotli")
    import assets

    def boom():
        raise RuntimeError("db")
    monkeypatch.setattr(assets, "_ensure_db", boom)
    monkeypatch.setattr(assets, "_load", lambda: {"assets": {"dash.0123456789ac.js": (b"var a=1;" * 20, "text/javascript")}})
    monkeypatch.setattr(assets, "_br", {})
    assert assets.precompress() == 1


# ── 畫面 ──
def test_card_shows_cpu_and_memory():
    from tests._appsrc import dashboard_part
    s = dashboard_part("40")
    for k in ("peak_cores", "limit_cores", "day_mb", "limit_mb", "處理器：目前", "今日最高"):
        assert k in s
    assert 'out["cpu"] = host_watch.describe()' in (ROOT / "routes/admin.py").read_text(encoding="utf-8")
