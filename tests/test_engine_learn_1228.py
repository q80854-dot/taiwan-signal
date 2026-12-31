"""抓取引擎的學習（12/28）：只記錄、不改抓取。學到的時間要準、樣本不夠不下結論、讀不到不可蓋掉舊紀錄。"""
import json
from datetime import datetime, timedelta, timezone

import pytest

import freshness
from crawler import cards, effect, jobmem, learn_store, ledger, planner, proposals, starts

TZ = timezone(timedelta(hours=8))
FRI, MON = "2026-12-18", "2026-12-21"


def _t(day, hm):
    return datetime.fromisoformat(f"{day}T{hm}:00").replace(tzinfo=TZ)


def _st(date, key="inst"):
    return {"items": [{"key": key, "status": "ok", "date": date, "expected": date}]}


@pytest.fixture
def env(monkeypatch):
    """乾淨的學習狀態＋真的資料庫（測試用 SQLite）；結束後清掉。"""
    from state_store import store
    monkeypatch.setattr(freshness, "_holiday_strict", lambda d: False)
    mods = (planner, proposals, jobmem, ledger)

    def clean():
        for m in mods:
            m.reset()
        for k in ("crawler_learn", "crawler_learn_open", "crawler_proposals"):
            store.set_meta(k, {})
        with learn_store._db() as c:
            c.execute("DELETE FROM learn_daily")
            c.execute("DELETE FROM learn_job_run")
    clean()
    yield store
    clean()


# ── 公布時間 ──
def test_records_the_interval_between_miss_and_hit(env):
    for hm in ("15:00", "15:05", "15:10"):
        assert planner.learn_from_freshness(_st(FRI), _t(MON, hm), tried={"inst"}) == []
    assert planner.learn_from_freshness(_st(MON), _t(MON, "15:15"), tried={"inst"}) == ["inst"]
    assert planner._load()["inst"] == [[MON, 915, 910, 910, 3]]
    assert env.get_meta("crawler_learn")["inst"] == [[MON, 915, 910, 910, 3]]
    r = learn_store.daily(starts.LEARNER, "inst")[0]
    assert (r["hit"], r["miss"], r["tries"], r["fb"], r["start"]) == (915, 910, 3, 3, None)      # 白試 3 次；還沒有學到的起點


def test_seen_without_trying_is_not_a_miss(env):
    planner.learn_from_freshness(_st(FRI), _t(MON, "15:00"))
    planner.learn_from_freshness(_st(MON), _t(MON, "15:05"))
    assert planner._load()["inst"] == [[MON, 905, None, 900, 0]]                                 # 沒有試過：不能說「15:00 還沒有」


def test_connection_failure_is_not_a_miss(env, monkeypatch):
    rows = {"inst|t86": [{"status": "error", "at": 100.0}]}
    monkeypatch.setattr(ledger, "snapshot", lambda: {"rings": rows})
    planner.learn_from_freshness(_st(FRI), _t(MON, "15:00"), tried={"inst"}, since=50.0)
    assert planner._learn_mem["open"]["inst"][MON].get("miss") is None
    rows["inst|t86"].append({"status": "empty", "at": 101.0})
    planner.learn_from_freshness(_st(FRI), _t(MON, "15:05"), tried={"inst"}, since=50.0)
    assert planner._learn_mem["open"]["inst"][MON]["miss"] == 905


def test_first_look_already_there_is_unknown_not_a_hit(env):
    assert planner.learn_from_freshness(_st(MON), _t(MON, "17:00")) == []
    assert planner.learn_from_freshness(_st(FRI), _t(MON, "17:05"), tried={"inst"}) == []        # 快取倒退再回來也不算剛到
    assert planner.learn_from_freshness(_st(MON), _t(MON, "17:10")) == []
    assert not planner._load().get("inst")


def test_next_morning_arrival_counts_from_the_data_day(env):
    planner.learn_from_freshness(_st(FRI), _t(MON, "23:55"), tried={"inst"})
    planner.learn_from_freshness(_st(FRI), _t("2026-12-22", "00:00"), tried={"inst"})
    planner.learn_from_freshness(_st(MON), _t("2026-12-22", "00:20"), tried={"inst"})
    assert planner._load()["inst"][-1][:3] == [MON, 1460, 1440]
    assert planner._hm(1460) == "隔天 00:20"


def test_closed_day_and_unknown_calendar_record_nothing(env, monkeypatch):
    monkeypatch.setattr(freshness, "_holiday_strict", lambda d: True)
    planner.learn_from_freshness(_st(FRI), _t(MON, "15:00"), tried={"inst"})

    def boom(d):
        raise RuntimeError("unknown")
    monkeypatch.setattr(freshness, "_holiday_strict", boom)
    planner.learn_from_freshness(_st(FRI), _t(MON, "15:05"), tried={"inst"})
    assert not planner._learn_mem["open"]


def test_unreadable_store_never_overwrites_history(env, monkeypatch):
    env.set_meta("crawler_learn", {"inst": [[FRI, 900, 895, 895, 1]]})
    planner._learn_mem.update({"loaded": False, "v": {}, "open": {}})
    monkeypatch.setattr(planner, "_read", lambda k: (False, None))
    planner.learn_from_freshness(_st(FRI), _t(MON, "15:00"), tried={"inst"})
    assert planner.learn_from_freshness(_st(MON), _t(MON, "15:05")) == []
    assert env.get_meta("crawler_learn")["inst"] == [[FRI, 900, 895, 895, 1]]


def test_old_format_only_helps_near_not_learning(env):
    env.set_meta("crawler_learn", {"inst": [[f"2026-12-{d}", 965] for d in (15, 16, 17)]})
    planner._learn_mem.update({"loaded": False, "v": {}, "open": {}})
    assert planner.near("inst", _t(MON, "16:05")) and not planner.near("inst", _t(MON, "12:00"))
    assert planner.window("inst") is None                                                        # 記得偏晚的舊紀錄不拿來下結論


def test_near_handles_next_day_arrivals(env):
    planner._load()["inst"] = [[f"2026-12-{d}", 1460, 1455, 1455, 2] for d in (15, 16, 17)]
    assert planner.near("inst", _t(MON, "00:20")) and not planner.near("inst", _t(MON, "15:00"))


def test_first_try_matches_the_real_schedule():
    from stock_universe import EARLY_QUOTE_FROM
    assert freshness.first_try("tse_quote") == "%02d:%02d" % EARLY_QUOTE_FROM
    assert all(freshness.fixed_try(k) == freshness.first_try(k) for k, *_ in freshness.DATASETS)      # 沒有調整紀錄時兩者相同
    assert freshness.first_try("inst") == freshness.EARLY_TRY["inst"] and freshness.first_try("otc_quote") == "15:30"


# ── 幾點開始抓 ──
def test_learned_start_uses_only_earlier_days_and_keeps_a_margin():
    assert starts.learned([960] * 4) is None
    ln = starts.learned([960, 965, 970, 962, 968])
    assert ln["start"] <= 940 and ln["median"] == 965
    assert starts.learned([820] * 5)["start"] == starts.CLOSE                                    # 不會早於收盤
    r = starts.compare(965, 960, 13, [960, 965, 970, 962, 968], 900, 990)
    assert r["fb"] == 13 and r["lb"] < r["fb"] and r["late"] == 0 and r["unk"] == 0


def test_earlier_than_anyone_tried_is_unknown_not_a_win():
    r = starts.compare(900, None, 0, [900] * 6, 900, 990)
    assert r["start"] < 900 and r["unk"] > 0


# ── 工作記憶體 ──
def test_job_memory_needs_enough_runs_then_judges(env):
    for i in range(jobmem.MIN_RUNS):
        jobmem._saved.clear()
        jobmem.after("big", jobmem.before("big", 500, 2000), 500, 900, 5, _t(MON, "16:00"))
    assert jobmem.expect("big") == {"p95": 400.0, "n": 10} and jobmem.expect("other") is None
    pre = jobmem.before("big", 1150, 2000)
    assert pre["pred"] is True and pre["fixed"] is False                                         # 1150+400 會超過 1500；固定做法（60%）沒抓到
    jobmem.after("big", pre, 1150, 1560, 5, _t(MON, "17:00"))
    assert jobmem.flush(_t(MON, "17:05")) >= 10
    d = learn_store.daily("jobmem")[0]
    assert d["runs"] == 11 and d["l_hit"] == 1 and d["f_miss"] == 1 and d["real"] == 1


def test_job_memory_survives_restart_and_write_failure(env, monkeypatch):
    for i in range(12):
        jobmem._saved.clear()
        jobmem.after("big", jobmem.before("big", 500, 2000), 500, 600, 5, _t(MON, "16:00"))
    real = learn_store.add_runs

    def boom(*a):
        raise RuntimeError("db")
    monkeypatch.setattr(learn_store, "add_runs", boom)
    assert jobmem.flush(_t(MON, "16:10")) == 0
    monkeypatch.setattr(learn_store, "add_runs", real)
    assert jobmem.flush(_t(MON, "16:20")) == 12                                                  # 沒寫成功的下次補寫
    jobmem.reset()
    jobmem._st["loaded"] = False
    monkeypatch.setattr(jobmem, "_now", lambda: _t(MON, "18:00"))
    jobmem.load()
    assert jobmem.expect("big")["n"] == 12


def test_tables_are_bounded(env, monkeypatch):
    monkeypatch.setattr(learn_store, "RUN_PER_JOB", 5)
    monkeypatch.setattr(learn_store, "RUN_MAX", 7)
    row = {"run_day": MON, "run_at": MON, "before_mb": 1, "after_mb": 2, "delta_mb": 1, "secs": 1, "shared": 0}
    learn_store.add_runs([dict(row, job=j) for j in "ab" for _ in range(9)], {})
    learn_store.put_daily("start", "x", "2026-01-01", {"a": 1})
    learn_store.prune("2026-12-01", "2026-06-01")
    with learn_store._db() as c:
        assert c.execute("SELECT COUNT(*) AS n FROM learn_job_run").fetchone()["n"] == 7
    assert learn_store.daily("start") == []


def test_mem_watch_wires_before_and_after(env, monkeypatch):
    import mem_watch
    got = []
    monkeypatch.setattr(mem_watch, "rss_mb", lambda: 500.0)
    monkeypatch.setattr(jobmem, "after", lambda *a, **k: got.append(a[0]))
    ev = type("E", (), {"job_id": "j1", "scheduled_run_times": ["t"], "scheduled_run_time": "t", "code": 4096})
    mem_watch.on_job_submitted(ev)
    mem_watch.on_job_done(ev)
    mem_watch.on_job_submitted(ev)
    mem_watch.on_job_done(type("E", (ev,), {"code": mem_watch._JOB_MISSED}))                     # 錯過沒跑的不算一次
    assert got == ["j1"]


# ── 學習卡與提議 ──
def _start_rows(n, lb=1, late=0):
    d0 = datetime(2026, 11, 2)
    for i in range(n):
        learn_store.put_daily("start", "inst", (d0 + timedelta(days=i)).strftime("%Y-%m-%d"),
                              {"hit": 965, "miss": 960, "tries": 10, "n": 9, "pub": 990, "fixed": 900, "fb": 10, "median": 965, "start": 940,
                               "lb": lb, "late": late, "unk": 0})


def _card(key, **kw):
    return next(c for c in cards.build(**kw) if c["key"] == key)


def test_card_never_concludes_early(env):
    assert _card("start")["state"] == "collecting"
    _start_rows(19)
    assert _card("start")["state"] == "collecting"
    _start_rows(20)
    assert _card("start")["state"] == "ready"
    _start_rows(20, lb=9)
    assert _card("start")["state"] == "lost"
    _start_rows(20, lb=1, late=30)
    assert _card("start")["state"] == "lost"                                                     # 比較晚拿到就不算贏


def test_card_says_unreadable_instead_of_guessing(env, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("db")
    monkeypatch.setattr(learn_store, "daily", boom)
    c = _card("start")
    assert c["state"] == "unknown" and c["have"] is None


def test_approved_proposal_measures_only_after_the_setting_changes(env, monkeypatch):
    _start_rows(20)
    cs = cards.build()
    p = next(x for x in proposals.build([], [], cs)["open"] if x["item"] == "learn_start")
    proposals.decide(p["id"], "approved", "", None, p)
    proposals.track_effect("2026-11-30")
    after = lambda: next(x for x in proposals.build([], [], cards.build())["decided"] if x["id"] == p["id"])["after"]   # noqa: E731
    assert after()["state"] == "waiting"
    old = effect.setting
    monkeypatch.setattr(effect, "setting", lambda *a, **k: old(*a, **k) + "x")
    proposals.track_effect("2026-12-01")
    assert after()["state"] == "collecting"
    for d in range(2, 8):
        learn_store.put_daily("start", "inst", f"2026-12-0{d}", {"hit": 965, "tries": 2})
    assert after()["state"] == "better" and "10 次 → 2 次" in after()["text"]


def test_learning_never_changes_fetching():
    """掃描、會員頁都不可以讀學習紀錄；抓取只透過 crawler.tune 在核准範圍內調時間（12/31，見 test_engine_tune_1231）。"""
    import os
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    allow = {"crawler", "tests", "docs", "templates", ".git", "node_modules"}
    for dp, dn, fn in os.walk(root):
        dn[:] = [d for d in dn if d not in allow]
        for f in fn:
            if f.endswith(".py") and f not in ("mem_watch.py", "freshness.py"):
                s = open(os.path.join(dp, f), encoding="utf-8").read()
                assert "import tune" not in s or os.path.relpath(os.path.join(dp, f), root) in ("engine/client.py", "routes/admin.py"), f
                assert "learn_store" not in s and "jobmem" not in s and "import starts" not in s, f
    assert jobmem.MODE == "只記錄"


def test_snapshot_carries_cards_and_is_json(env):
    from crawler import monitor
    s = monitor.snapshot()
    assert [c["key"] for c in s["cards"]] == ["publish", "start", "jobmem", "range", "order"]
    json.dumps(s, ensure_ascii=False)
