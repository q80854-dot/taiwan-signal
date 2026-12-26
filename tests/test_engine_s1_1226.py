"""資料引擎階段 1（止血）：分批讀影子資料、記憶體處置要驗證、補跑後再確認、快取上限、寫入失敗不當成功。"""
import json
import random

import pytest

import scheduled_jobs as sj
from state_store import store

COLS = ("bar_date ticker code name kind direction score entry stop size_cat sent features status result r_multiple "
        "mfe_r mae_r bars_held gap_pct r10 r20 created_at champion_status champion_r champion_exit_date tp1_before_sl "
        "alt_exits expire_days").split()


@pytest.fixture
def seeded():
    import shadow
    shadow.ensure_table()
    R = random.Random(7)
    n = 900
    with store._conn() as c:
        c.execute("DELETE FROM shadow_signals")
        for i in range(n):
            day = f"2026-11-{14 + i * 14 // n:02d}"
            kind = R.choices(["candidate", "rejected", "control", "matched"], [6, 2, 1, 1])[0]
            st = R.choices(["closed", "pending", "unresolved"], [8, 1, 1])[0]
            r = round(R.gauss(0.05, 1.1), 3) if st == "closed" else None
            f = {k: round(R.gauss(20, 30), 2) for k in ("adx_value", "rsi_value", "vol_ratio", "ret20", "atr_pct", "f_score")}
            f.update(dow=R.randint(0, 4), month=11, chase_level=R.choice(["low", "mid", "high"]), reject=R.choice(["a", "b"]))
            if kind == "matched":
                f["match_for"] = [f"{1101 + R.randint(0, n)}.TW"]
            row = dict(bar_date=day, ticker=f"{1101 + i}.TW", code=str(1101 + i), name="測試", kind=kind,
                       direction=R.choice(["buy", "buy", "sell"]), score=R.randint(65, 95), entry=100.0, stop=95.0,
                       size_cat="大", sent=R.randint(0, 1), features=json.dumps(f) if i % 97 else "壞掉", status=st,
                       result=R.choice(["tp1", "sl", "expired"]) if r is not None else "nodata", r_multiple=r, mfe_r=1.0,
                       mae_r=-0.5, bars_held=5, gap_pct=0.2, r10=R.gauss(0, 1), r20=R.gauss(0, 1),
                       created_at=f"{day}T10:{i % 60:02d}:00.{i:06d}", champion_status="final" if r is not None else None,
                       champion_r=r, champion_exit_date="2026-12-20", tp1_before_sl=1, alt_exits='{"x": 1}', expire_days=20)
            c.execute(f"INSERT INTO shadow_signals({','.join(COLS)}) VALUES({','.join('?' * len(COLS))})",
                      tuple(row[k] for k in COLS))
    yield n
    with store._conn() as c:
        c.execute("DELETE FROM shadow_signals")


# ── 分批讀 ──
@pytest.mark.parametrize("chunk", [1, 7, 900, 5000])
def test_iter_rows_every_row_once(seeded, chunk):
    import shadow
    ids = [r["id"] for r in shadow.iter_rows("id, ticker", chunk=chunk)]
    assert len(ids) == seeded == len(set(ids)) and ids == sorted(ids)
    got = list(shadow.iter_rows("ticker, kind", "kind=? AND status=?", ("candidate", "closed"), chunk=chunk))
    assert got and all(r["kind"] == "candidate" for r in got)


def _old_load():
    with store._conn() as conn:
        rs = [dict(r) for r in conn.execute("SELECT * FROM shadow_signals ORDER BY bar_date, id").fetchall()]
    for r in rs:
        try:
            r["f"] = json.loads(r.get("features") or "{}")
        except Exception:
            r["f"] = {}
        r.pop("features", None)
    return rs


def test_learning_reports_identical_to_full_read(seeded, monkeypatch):
    """三份研究報告：分批、只取需要欄位的讀法，和原本整張讀逐值相同。"""
    import learning
    monkeypatch.setattr(learning, "N_BOOT", 50)

    def run(rows):
        monkeypatch.setattr(learning, "_rows", lambda: rows)
        rep = learning.build_report()
        rep.pop("generated_at")
        return [rep, learning.score_calibration(), learning.factor_ic_report()]
    new, old = learning._load(), _old_load()
    assert len(new) == len(old) == seeded
    assert run(new) == run(old)


def test_learning_reads_only_loaded_columns(seeded, monkeypatch):
    """以後新增分組若用到沒載入的欄位，結果會悄悄變成空值；這裡直接擋下。"""
    import learning
    cols, others = set(), set()

    class F(dict):
        def get(self, k, *a):
            others.add(k)
            return super().get(k, *a)

    class Row(dict):
        def get(self, k, *a):
            cols.add(k)
            return super().get(k, *a)

        def __getitem__(self, k):
            cols.add(k)
            return super().__getitem__(k)
    monkeypatch.setattr(learning, "N_BOOT", 20)
    rows = [Row(r, f=r["f"] if r["kind"] == "candidate" and r["status"] == "closed" else F(r["f"])) for r in learning._load()]
    monkeypatch.setattr(learning, "_rows", lambda: rows)
    learning.build_report(); learning.score_calibration(); learning.factor_ic_report()
    loaded = {c.strip() for c in learning._LOAD_COLS.split("CASE")[0].split(",") if c.strip()} | {"f"}
    assert cols <= loaded, f"用到沒載入的欄位：{cols - loaded}"
    assert others <= {"reject"}, f"非已結算候選的列只載入 reject，但用到：{others}"


@pytest.mark.parametrize("target", ["research", "champion"])
def test_learning_model_dataset_identical(seeded, target, monkeypatch):
    import learning_model as lm
    monkeypatch.setattr(lm, "MIN_SAMPLES", 10)
    new = lm.build_dataset("buy", target)
    r = "r_multiple" if target == "research" else "champion_r"
    with store._conn() as c:
        old = [dict(x) for x in c.execute(
            f"SELECT score, {r} AS r_multiple, features FROM shadow_signals WHERE status='closed' AND kind='candidate' "
            f"AND direction='buy' AND {r} IS NOT NULL ORDER BY bar_date, created_at").fetchall()]
    assert new["ok"] and new["n"] == len(old)
    for (fnum, sc), o in zip(new["parsed"], old):
        try:
            f = json.loads(o["features"])
        except Exception:
            f = {}
        assert fnum == {k: float(v) for k, v in f.items() if k not in lm._EXCLUDE_KEYS and not isinstance(v, str)}
        assert sc == o["score"]


def test_matched_control_and_experiments_identical(seeded):
    import experiments
    import shadow
    with store._conn() as c:
        rows = [dict(x) for x in c.execute("SELECT * FROM shadow_signals ORDER BY id").fetchall()]
    assert shadow.matched_control_report() == shadow.matched_control_report(rows)
    got = experiments._load_rows()
    want = [r for r in rows if r["kind"] in ("candidate", "rejected")]
    assert len(got) == len(want) and all("features" not in r and r["alt"] == {"x": 1} for r in got)
    assert [r["bar_date"] for r in got] == sorted(r["bar_date"] for r in want)


# ── 回測歷史快取上限 ──
def test_long_history_cache_is_bounded(monkeypatch):
    import backtester as bt
    monkeypatch.setattr(bt, "_long_hist_cache", {})
    for i in range(bt._LONG_HIST_MAX + 25):
        bt._long_hist_put(f"k{i}", {"n": i})
    assert len(bt._long_hist_cache) == bt._LONG_HIST_MAX
    assert "k0" not in bt._long_hist_cache and bt._long_hist_cache[f"k{bt._LONG_HIST_MAX + 24}"]["n"] == bt._LONG_HIST_MAX + 24
    bt._long_hist_put("k30", {"n": -1})                   # 更新已存在的不清別人
    assert len(bt._long_hist_cache) == bt._LONG_HIST_MAX


# ── 法人寫入 ──
def test_inst_write_failure_reports_zero_and_not_ok(monkeypatch):
    import data_fetcher as df
    day = "2026-01-05"
    rows = {"2330": {"name": "a", "foreign_net": 1, "trust_net": 1, "total_net": 2},
            "2317": {"name": "b", "foreign_net": "壞值", "trust_net": 1, "total_net": 2}}
    assert store.upsert_inst_daily(day, rows) == 0
    assert store.get_inst_day(day) == {}, "整批回復，不留半套"
    monkeypatch.setattr(df, "_inst_day", lambda d: (rows, "ok", "twse"))
    store.delete_meta(f"inst_source:{day}")
    assert df.collect_inst_daily("20260105", store) == (0, "error")
    assert store.get_meta(f"inst_source:{day}", None) is None


# ── 補跑後再確認 ──
@pytest.fixture
def retry_env(monkeypatch):
    from scanner import scanner
    alerts = []
    monkeypatch.setattr(sj, "_alert_once", lambda k, m, *a, **kw: alerts.append((k, m)) or True)
    monkeypatch.setattr(scanner, "last_skip_reason", None, raising=False)
    day = "2099-02-03"
    store.set_meta("scan_autoretry", {"date": day, "n": 1})
    store.delete_meta(f"scan_slot_done:{day}:1630")
    yield day, alerts
    store.delete_meta("scan_autoretry"); store.delete_meta(f"scan_slot_done:{day}:1630")


def test_autoretry_incomplete_alerts(retry_env, monkeypatch):
    day, alerts = retry_env
    monkeypatch.setattr(sj, "job_daily_scan", lambda: None)
    sj._autoretry_run(day)
    assert len(alerts) == 1 and day in alerts[0][1] and "未完成" in alerts[0][1]
    assert store.get_meta("scan_autoretry")["verified"] is False


def test_autoretry_exception_alerts(retry_env, monkeypatch):
    day, alerts = retry_env

    def boom():
        raise RuntimeError("x")
    monkeypatch.setattr(sj, "job_daily_scan", boom)
    sj._autoretry_run(day)
    assert len(alerts) == 1 and "RuntimeError" in alerts[0][1]


def test_autoretry_completed_is_quiet(retry_env, monkeypatch):
    day, alerts = retry_env
    monkeypatch.setattr(sj, "job_daily_scan", lambda: store.set_meta(f"scan_slot_done:{day}:1630", {"at": 1}))
    sj._autoretry_run(day)
    assert not alerts and store.get_meta("scan_autoretry")["verified"] is True


def test_autoretry_lease_held_is_not_failure(retry_env, monkeypatch):
    from scanner import scanner
    day, alerts = retry_env
    monkeypatch.setattr(sj, "job_daily_scan", lambda: setattr(scanner, "last_skip_reason", "lease_held"))
    sj._autoretry_run(day)
    assert not alerts and store.get_meta("scan_autoretry")["n"] == 0


# ── 記憶體處置與驗證 ──
@pytest.fixture
def mw(monkeypatch):
    import mem_watch as m
    monkeypatch.setattr(m, "_relief", {"last": 0.0, "hold_until": 0.0, "busy": False})
    monkeypatch.setattr(m, "_reclaimers", {})
    monkeypatch.setattr(m, "_on_ineffective", [])
    m._relief_log.clear()
    monkeypatch.setattr(m, "container_limit_mb", lambda: 1000.0)
    monkeypatch.setattr(m, "trim", lambda force=False: None)
    m.fake = {"rss": 700.0}
    monkeypatch.setattr(m, "rss_mb", lambda: m.fake["rss"])
    return m


def test_relief_effective(mw):
    hit = []
    mw.on_ineffective(hit.append)
    mw.register_reclaimer("c", lambda: mw.fake.update(rss=400.0))
    r = mw.relieve("t", wait=0)
    assert r["effective"] and r["before_mb"] == 700 and r["after_mb"] == 400 and r["steps"] == ["c"]
    assert not hit and not mw.hold_low_priority()


def test_relief_ineffective_holds_and_notifies_once_per_gap(mw):
    hit = []
    mw.on_ineffective(hit.append)
    r = mw.relieve("t", wait=0)
    assert r["effective"] is False and len(hit) == 1 and mw.hold_low_priority()
    assert mw.relieve("t", wait=0) is None, "30 分鐘內不重複處置"
    mw.fake["rss"] = 300.0
    assert not mw.hold_low_priority(), "降回來就提早解除"


def test_relief_noop_when_normal_or_unknown(mw, monkeypatch):
    mw.fake["rss"] = 300.0
    assert mw.relieve("t", wait=0) is None
    mw.fake["rss"] = None
    assert mw.relieve("t", wait=0) is None and not mw.hold_low_priority()


def test_reclaimer_failure_does_not_stop_relief(mw):
    mw.register_reclaimer("bad", lambda: 1 / 0)
    mw.register_reclaimer("good", lambda: mw.fake.update(rss=100.0))
    assert mw.relieve("t", wait=0)["steps"] == ["good"]


def test_wire_registers_only_rebuildable_caches(mw):
    sj.wire_memory_relief()
    assert set(mw._reclaimers) == {"策略學習共用列", "回測長期歷史"}
    for fn in mw._reclaimers.values():
        fn()
