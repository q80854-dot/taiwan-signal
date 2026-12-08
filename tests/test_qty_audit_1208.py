"""股數契約上線前唯讀對帳（2026-12-08，站主核准 PR #233 的上線前置）。"""
import pathlib
import qty_audit


def _r(i, lots, px=100.0, risk=500.0):
    return {"id": i, "ticker": f"ZZ{i}.TW", "suggested_lots": lots, "entry_price": px, "stop_loss": 95.0, "risk_twd": risk}


def test_clean_rows_ready():
    res = qty_audit.audit([_r(1, 1000), _r(2, 0)])
    assert res["ready"] and res["unresolved_n"] == 0 and res["status_counts"] == {"ok": 1, "zero": 1}


def test_bad_rows_reported_not_ready():
    res = qty_audit.audit([_r(1, None), _r(2, -5), _r(3, 10.5), _r(4, 1000, px=0), _r(5, 1000, risk=None)])
    assert not res["ready"]
    assert {u["id"] for u in res["unresolved"]} == {1, 2, 3}
    assert [b["id"] for b in res["bad_entry_price"]] == [4]
    assert [m["id"] for m in res["missing_risk_twd"]] == [5]


def test_audit_does_not_mutate_rows():
    rows = [_r(1, 1000)]
    qty_audit.audit(rows)
    assert "qty_unit_schema" not in rows[0] and "suggested_shares" not in rows[0]


def test_boot_audit_is_select_only_and_never_raises(monkeypatch):
    src = pathlib.Path(qty_audit.__file__).read_text(encoding="utf-8")
    body = src.split("def run_boot_audit")[1]
    for kw in ("UPDATE ", "INSERT ", "DELETE ", "ALTER ", "write_meta", "commit("):
        assert kw not in body
    import state_store
    monkeypatch.setattr(state_store.store, "_conn", lambda: (_ for _ in ()).throw(RuntimeError("db down")))
    assert qty_audit.run_boot_audit() is None


def test_boot_audit_runs_against_local_db():
    assert isinstance(qty_audit.run_boot_audit(), dict)


def test_scheduled_once_after_boot():
    from tests._appsrc import app_source
    s = app_source()
    assert "qty_audit_boot" in s and '"date"' in s.split("qty_audit_boot")[0].rsplit("scheduler.add_job", 1)[1]
