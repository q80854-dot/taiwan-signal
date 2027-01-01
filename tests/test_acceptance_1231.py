"""12/31 站主驗收表：13 項標準不可被程式放寬；沒量過、讀不到、紀錄不夠久都不能寫成達成。"""
from datetime import datetime, timedelta, timezone

import pytest

import acceptance as A
import uptime as U

TPE = timezone(timedelta(hours=8))
NOW = datetime(2026, 12, 31, 12, 0, tzinfo=TPE)


class Mem:
    def __init__(self):
        self.d, self.ok = {}, True

    def set_meta(self, k, v):
        if self.ok:
            self.d[k] = v
        return self.ok

    def list_meta_prefix(self, p):
        return ("ok", {k: v for k, v in self.d.items() if k.startswith(p)}) if self.ok else ("error", {})

    def prune_meta_prefix(self, p, n):
        return 0


@pytest.fixture(autouse=True)
def _reset():
    U._mine.update(d="", bits=0, pruned="", last=None)
    yield
    U._mine.update(d="", bits=0, pruned="", last=None)


def test_standards_are_the_owners():
    assert [(k, t) for k, _, t, _ in A.ROWS] == [
        ("up", "≥ 99.9%"), ("ontime", "≥ 99.5%"), ("recon", "≥ 99.9%"), ("home", "95% 在 3 秒內"), ("api", "95% 在 1 秒內"),
        ("scan", "5 分鐘內"), ("final", "≥ 99%"), ("push", "≥ 98%"), ("rto", "30 分鐘內"), ("rpo", "15 分鐘內"),
        ("vuln", "0 個"), ("tests", "全部通過"), ("desk", "差 0 股 0 元")]
    import ops_center as o
    assert (o.SLO_API_TARGET_MS, o.SLO_PUSH_TARGET_PCT) == (3000, 98)


def test_uptime_counts_missing_minutes_and_merges_restarts(monkeypatch):
    m = Mem()
    t0 = datetime(2026, 12, 31, 9, 0, tzinfo=TPE)
    for i in range(60):
        U.tick(t0 + timedelta(minutes=i), m)
    monkeypatch.setattr(U, "_PROC", "p2")          # 換版：新程序 09:55 開始（重疊 5 分鐘），10:10 起斷 3 分鐘
    U._mine.update(d="", bits=0, last=None)
    for i in range(55, 120):
        if i not in (70, 71, 72):
            U.tick(t0 + timedelta(minutes=i), m)
    h = U.history(30, t0 + timedelta(minutes=120), m)
    assert (h["total"], h["down"], h["since"]) == (120, 3, "2026-12-31")


def test_uptime_failed_write_and_whole_missing_day(monkeypatch):
    m = Mem()
    d = datetime(2026, 12, 29, 23, 59, tzinfo=TPE)
    assert U.tick(d, m) is True
    m.ok = False
    assert U.tick(datetime(2026, 12, 31, 0, 0, tzinfo=TPE), m) is False
    with pytest.raises(RuntimeError):
        U.history(30, NOW, m)
    m.ok = True
    U.tick(datetime(2026, 12, 31, 0, 1, tzinfo=TPE), m)
    h = U.history(30, datetime(2026, 12, 31, 0, 2, tzinfo=TPE), m)
    assert [(x["date"], x["total"], x["down"]) for x in h["days"]] == [("2026-12-29", 1, 0), ("2026-12-30", 1440, 1440), ("2026-12-31", 2, 1)]


def test_uptime_tick_drift_over_a_minute_mark_is_not_downtime():
    """每 60 秒跳一次，剛好跨過整分時中間那一分鐘也在運作；真的停超過 90 秒就照算中斷。"""
    m, at = Mem(), lambda *a: datetime(*a, tzinfo=TPE)
    for t in (at(2026, 12, 30, 23, 57, 59, 990000), at(2026, 12, 30, 23, 58, 59, 995000), at(2026, 12, 31, 0, 0, 0, 1000), at(2026, 12, 31, 0, 1, 0, 2000)):
        assert U.tick(t, m)
    h = U.history(30, at(2026, 12, 31, 0, 2, 0), m)
    assert [(x["total"], x["down"]) for x in h["days"]] == [(3, 0), (2, 0)]
    U.tick(at(2026, 12, 31, 0, 2, 59), m), U.tick(at(2026, 12, 31, 0, 4, 40), m)      # 相隔 101 秒：00:03 真的沒有紀錄
    assert U.history(30, at(2026, 12, 31, 0, 5, 0), m)["down"] == 1


def test_uptime_window_counts_an_outage_at_its_start():
    m = Mem()
    for d in ("2026-12-01", "2026-12-31"):
        m.d[f"{U.PREFIX}{d}:x"] = {"date": d, "b": format(((1 << 1440) - 1) ^ ((1 << 600) - 1), "x")}       # 兩天都是 10:00 才開始有紀錄
    h = U.history(1, datetime(2026, 12, 31, 12, 0, tzinfo=TPE), m)
    assert (h["total"], h["down"]) == (720, 600)
    del m.d[f"{U.PREFIX}2026-12-01:x"]
    assert U.history(1, datetime(2026, 12, 31, 12, 0, tzinfo=TPE), m)["down"] == 0      # 從那天才開始記錄的不算


def test_minute_that_waited_for_the_database_is_not_counted(monkeypatch):
    m = Mem()
    clock = iter([0.0, 40.0, 100.0, 100.1])
    monkeypatch.setattr(U.time, "monotonic", lambda: next(clock))
    t0 = datetime(2026, 12, 31, 9, 0, tzinfo=TPE)
    assert U.tick(t0, m) is False and U.tick(t0 + timedelta(minutes=1), m) is True
    assert int(next(iter(m.d.values()))["b"], 16) == 1 << 541


def test_first_tick_runs_right_after_boot():
    from tests._appsrc import app_source
    s = app_source()
    assert "next_run_time=datetime.now(TZ_TAIPEI) + timedelta(seconds=3)" in s[s.index('id="scheduler_tick"'):][:200]


@pytest.mark.parametrize("down,days,want", [(0, 3, "short"), (43, 30, "met"), (44, 30, "missed"), (44, 3, "missed")])
def test_uptime_budget(monkeypatch, down, days, want):
    n = days * 1440
    monkeypatch.setattr(U, "history", lambda *a, **k: {"since": "2026-12-01", "total": n, "up": n - down, "down": down, "days": [{}] * days})
    assert A.up(NOW)["status"] == want


def test_judge_uses_exact_numbers():
    assert A._judge(995, 1000, 99.5, True) == "met" and A._judge(994, 1000, 99.5, True) == "missed"
    assert A._judge(999, 1000, 99.9, False) == "short" and A._judge(9989, 10000, 99.9, True) == "missed"


def test_unmeasured_or_broken_is_never_met(monkeypatch):
    def boom(now):
        raise RuntimeError("x")
    monkeypatch.setattr(A, "ROWS", tuple((k, n, t, boom) for k, n, t, _ in A.ROWS))
    d = A.build(NOW)
    assert d["met"] == 0 and {x["status"] for x in d["rows"]} == {"unk"} and all(x["value"] == "—" for x in d["rows"])


def test_drills_only_count_when_measured(monkeypatch):
    monkeypatch.setattr(A, "DRILLS", ({"date": "2026-12-26", "rto": None, "rpo": None, "note": "n"},))
    assert A._drill("rto", 30)(NOW)["status"] == "none"
    monkeypatch.setattr(A, "DRILLS", ({"date": "2027-01-01", "rto": 12, "rpo": 20, "note": "n"},))
    assert A._drill("rto", 30)(NOW)["status"] == "met" and A._drill("rpo", 15)(NOW)["status"] == "missed"


def test_every_row_runs_against_the_real_database():
    """每一項真的跑一次查詢（SQLite 或 Postgres）：空資料時不可以寫成達成，也不可以是程式錯誤造成的無法讀取。"""
    d = {}
    for key, _n, _t, fn in A.ROWS:
        d[key] = fn(datetime.now(TPE))
    assert set(d) == {k for k, *_ in A.ROWS}
    assert d["desk"]["status"] in ("none", "met", "missed", "unk") and d["rpo"]["status"] == "none"


def test_ontime_scan_and_vuln_from_records(monkeypatch):
    from engine import store as es
    from state_store import store
    import vuln_watch
    es.ensure()
    now = datetime(2031, 3, 10, 12, 0, tzinfo=TPE)
    put = lambda k, d, at: es.set_day(k, d, status="ok", first_seen_at=at, checked_at=at or d)
    put("tse_quote", "2031-03-05", "2031-03-05T17:50:00+08:00")
    put("otc_quote", "2031-03-05", "2031-03-06T07:20:00+08:00")
    put("inst_tse", "2031-03-05", None)
    put("taifex_futures", "2031-03-05", "2031-03-06T07:20:00+08:00")
    with store._conn() as c:
        for i, (m, r) in enumerate(((4.2, "scan-a"), (6.1, "scan-b"), (99, "add1830-c"))):
            c.execute("INSERT INTO scan_history(scan_date,scanned,signals_found,signals_sent,duration_min,errors,created_at,run_id) VALUES(?,?,?,?,?,?,?,?)",
                      ("2031-03-05", 1, 0, 0, m, 0, "2031-03-05", r))
    try:
        x = A.ontime(now)
        assert x["status"] == "missed" and "（1／9）" in x["value"], "隔天才抓到、沒抓到、整天沒有紀錄（3/6、3/7）都不算準時；期交所不算在內"
        s = A.scan(now)
        assert s["status"] == "missed" and "最久 6.1 分" in s["value"] and s["period"] == "2 場"
        it = lambda **k: {"scope": "prod", "sev": "HIGH", "kev": 0, **k}
        monkeypatch.setattr(vuln_watch, "summary", lambda *a: {"ok": True, "today": True, "part": [], "n": 9, "items": [it(), it(scope="ci"), it(sev="LOW"), it(sev="LOW", kev=1)]})
        assert A.vuln(now)["value"] == "2 個"
        monkeypatch.setattr(vuln_watch, "summary", lambda *a: {"ok": True, "today": True, "part": [], "n": 9, "items": [it(sev=""), it(sev="", scope="ci"), it(sev="LOW")]})
        assert (A.vuln(now)["status"], A.vuln(now)["value"]) == ("unk", "1 個未評級"), "還沒評級的不能當成沒有重大弱點"
        monkeypatch.setattr(vuln_watch, "summary", lambda *a: {"ok": True, "today": False, "part": [], "n": 9, "items": []})
        assert A.vuln(now)["status"] == "unk" and A.vuln(now.replace(hour=5))["status"] == "met", "每天 05:29 比對：之後要是當天的，之前先看昨天的"
        monkeypatch.setattr(vuln_watch, "summary", lambda *a: {"ok": False, "part": [], "n": 0, "items": []})
        assert A.vuln(now)["status"] == "unk"
    finally:
        with es._db() as c:
            c.execute("DELETE FROM engine_day WHERE data_date=?", ("2031-03-05",))
        with store._conn() as c:
            c.execute("DELETE FROM scan_history WHERE scan_date=?", ("2031-03-05",))


def test_desk_row_uses_only_the_brief(monkeypatch):
    import inspect
    from state_store import store
    import order_desk
    assert "import order_desk" not in inspect.getsource(A)
    monkeypatch.setattr(order_desk, "verified", lambda: {"ok": 0, "at": 5, "n": 3, "bad": ["2330：不同"]})
    b = order_desk.recon_brief()
    assert b == {"s": "bad", "n": 3, "bad": 1, "at": 5} and "2330" not in str(b)
    monkeypatch.setattr(order_desk, "verified", lambda: {"ok": 0, "at": 5, "n": 3, "bad": ["x"], "read": 1})
    assert order_desk.recon_brief()["s"] == "unk"
    for v, want in ((None, "none"), ({"s": "ok", "n": 3, "bad": 0, "at": 5}, "met"), (b, "missed"), ({"s": "unk", "n": 0, "bad": 0, "at": 0}, "unk")):
        monkeypatch.setattr(store, "read_meta", lambda k, v=v: ("ok" if v else "missing", v))
        assert A.desk(NOW)["status"] == want
