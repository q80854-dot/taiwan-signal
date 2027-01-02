"""2027-01-02：站主驗收量測更嚴謹——scan 改採每日應執行交易日、recon 覆蓋率、drill 時間戳證據、desk 逾期與累積。
標準（門檻）未放寬：逾時仍判未達成、覆蓋不足只降為紀錄不足、逾期只提示不改判定。"""
from datetime import datetime, timedelta, timezone

import acceptance as A

TPE = timezone(timedelta(hours=8))
NOW = datetime(2031, 3, 10, 12, 0, tzinfo=TPE)


def test_drill_reads_db_evidence_over_constant(monkeypatch):
    from state_store import store
    monkeypatch.setattr(A, "DRILLS", ({"date": "2026-12-26", "rto": None, "rpo": None, "note": "基準"},))
    data = [{"date": "2027-01-04", "rto": 12, "rpo": 5, "note": "還原演練", "evidence": "log#1", "at": 1}]
    monkeypatch.setattr(store, "read_meta", lambda k: ("ok", data) if k == A.DRILL_KEY else ("missing", None))
    r = A._drill("rto", 30)(NOW)
    assert r["status"] == "met" and "有存證" in r["how"]
    assert A._drill("rpo", 15)(NOW)["status"] == "met"          # 5 ≤ 15


def test_record_drill_appends_with_timestamp(monkeypatch):
    from state_store import store
    saved = {}
    monkeypatch.setattr(store, "read_meta", lambda k: ("missing", None))
    monkeypatch.setattr(store, "set_meta", lambda k, v: saved.update({k: v}) or True)
    assert A.record_drill({"date": "2027-01-04", "rto": 9, "rpo": 3, "note": "n"})
    row = saved[A.DRILL_KEY][-1]
    assert row["rto"] == 9 and isinstance(row["at"], int) and row["at"] > 0


def test_scan_missing_trading_days_cannot_report_met(monkeypatch):
    from state_store import store
    import freshness

    class C:                                                    # 每場都在 5 分內，但近窗多數交易日完全沒跑
        def execute(self, *a):
            return self

        def fetchall(self):
            return [{"scan_date": f"2031-03-{d:02d}", "duration_min": 2.0, "run_id": f"scan-{d}"} for d in (5, 6)]

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(store, "_conn", lambda: C())
    monkeypatch.setattr(freshness, "is_trading_day", lambda d: d.weekday() < 5)
    s = A.scan(NOW)
    assert s["status"] == "short" and "沒跑" in s["how"] and "最久 2.0 分" in s["value"]


def test_desk_overdue_and_history_are_display_only(monkeypatch):
    from state_store import store
    old = int((NOW - timedelta(days=9)).timestamp())

    def read(k):
        if k == "desk_recon":
            return ("ok", {"s": "ok", "n": 3, "bad": 0, "at": old})
        if k == "desk_recon_log":
            return ("ok", [{"day": "2031-03-01", "n": 2, "s": "ok", "at": old}, {"day": "2031-03-05", "n": 3, "s": "ok", "at": old}])
        return ("missing", None)

    monkeypatch.setattr(store, "read_meta", read)
    r = A.desk(NOW)
    assert r["status"] == "met"                                  # 逾期不改判定
    assert "天前" in r["how"] and "2 個交易日" in r["how"] and "累計核對 5 筆" in r["how"]


__all__ = [
    "test_drill_reads_db_evidence_over_constant",
    "test_record_drill_appends_with_timestamp",
    "test_scan_missing_trading_days_cannot_report_met",
    "test_desk_overdue_and_history_are_display_only",
]
