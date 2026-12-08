"""12/09 記憶體改善規劃第 0 步：量測（mem_watch）與健檢門檻改為占容器上限比例。"""
import types

import mem_watch as mw


def test_level_uses_ratio_not_fixed_mb():
    assert mw.level(535, 2048) == "ok"            # 12/08 18:17 誤報的那個值：約 26%
    assert mw.level(1300, 2048) == "warn"         # ≥60%
    assert mw.level(1700, 2048) == "fail"         # ≥80%
    assert mw.level(535, None) == "unknown"       # 讀不到上限：不用固定 MB 門檻猜
    assert mw.level(None, 2048) == "unknown"


def test_container_limit_env_override(monkeypatch):
    monkeypatch.setenv("MEMORY_LIMIT_MB", "2048")
    assert mw.container_limit_mb() == 2048
    monkeypatch.setenv("MEMORY_LIMIT_MB", "abc")
    mw.container_limit_mb()                       # 不可丟例外


def test_job_delta_recorded_only_when_large(monkeypatch):
    mw._recent.clear(); mw._job_start.clear()
    vals = iter([300.0, 310.0, 300.0, 500.0])
    monkeypatch.setattr(mw, "rss_mb", lambda: next(vals))
    ev = types.SimpleNamespace(job_id="small", scheduled_run_times=["t"])
    mw.on_job_submitted(ev); mw.on_job_done(types.SimpleNamespace(job_id="small"))
    assert mw.recent() == []                      # +10 MB 不記
    ev = types.SimpleNamespace(job_id="big", scheduled_run_times=["t"])
    mw.on_job_submitted(ev); mw.on_job_done(types.SimpleNamespace(job_id="big"))
    r = mw.recent()
    assert len(r) == 1 and r[0]["name"] == "big" and r[0]["delta_mb"] == 200 and r[0]["kind"] == "job"
    assert mw._job_start == {}


def test_request_delta_and_teardown_safety(monkeypatch):
    mw._recent.clear()
    vals = iter([100.0, 150.0])
    monkeypatch.setattr(mw, "rss_mb", lambda: next(vals))
    mw.before_request(); mw.after_request("/api/instrument/2330")
    assert mw.recent()[0]["name"] == "/api/instrument/2330" and mw.recent()[0]["kind"] == "request"
    mw.after_request("/x")                        # 沒有 before 的 teardown（例如前面被擋下）不可出錯、不可沿用舊值
    assert len(mw.recent()) == 1


def test_cache_inventory_skips_member_modules_and_estimates(monkeypatch):
    import sys
    fake = types.ModuleType("members_fake")
    fake.__file__ = mw._DIR + "/members_fake.py"
    fake.SECRET = {i: "x" * 100 for i in range(50)}
    big = types.ModuleType("fakebig")
    big.__file__ = mw._DIR + "/fakebig.py"
    big._CACHE = {i: list(range(50)) for i in range(2000)}     # 超過單一容器走訪上限 → 推估
    monkeypatch.setitem(sys.modules, "members_fake", fake)
    monkeypatch.setitem(sys.modules, "fakebig", big)
    monkeypatch.setattr(mw, "_NODE_PER_CONTAINER", 500)
    rows = mw.cache_inventory(top=200, max_age=0)
    names = [r["name"] for r in rows]
    assert not any(n.startswith("members_fake") for n in names)
    row = next(r for r in rows if r["name"] == "fakebig._CACHE")
    assert row["n"] == 2000 and row["estimated"] and row["mb"] > 0


def test_health_memory_check_uses_ratio(monkeypatch):
    import health
    monkeypatch.setattr(mw, "rss_mb", lambda: 535.0)
    monkeypatch.setattr(mw, "container_limit_mb", lambda: 2048.0)
    src = open(health.__file__, encoding="utf-8").read()
    assert "rss > 480" not in src                  # 舊的固定門檻已移除
    d = mw.describe()
    assert d["level"] == "ok" and d["pct"] == 26.1
