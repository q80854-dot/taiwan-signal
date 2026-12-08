"""2026-12-08 篩選漏斗完善：各階段與各關卡淘汰數只用同一 run_id 的實際紀錄，對不上就不顯示明細。"""
import scan_funnel as sf

A = {"run_id": "R1", "slot": "0820", "date": "2026-12-08 08:30", "universe": 1900, "examined": 1800,
     "passed": 300, "skipped": 1500, "stale_skipped": 40, "unfinal_skipped": 0, "audited": 50, "mismatch": 0}
H = [{"run_id": "R1", "signals_found": 10, "signals_sent": 2, "errors": 3}]


def _cnt(d):
    return lambda rid: d if rid == "R1" else {}


def _st(out, key):
    return next(s for s in out["stages"] if s["key"] == key)


def test_final_breakdown_matches():
    c = {"active_dup": 1, "chip_below": 3, "sector_dedupe": 2, "cap_cut": 2, "sent": 2}
    out = sf.build(A, H, False, _cnt(c))
    assert out["breakdown_ok"] and out["role"] == "final"
    assert [s["n"] for s in out["stages"]] == [1900, 1800, 300, 10, 2]
    assert [d["key"] for d in out["drops"]] == ["active_dup", "chip_below", "sector_dedupe", "cap_cut"]
    assert "ops" not in out


def test_count_mismatch_hides_breakdown():
    out = sf.build(A, H, False, _cnt({"chip_below": 3, "sent": 2}))
    assert not out["breakdown_ok"] and out["drops"] is None and out["breakdown_note"]
    assert _st(out, "candidates")["n"] == 10


def test_sent_mismatch_hides_breakdown():
    out = sf.build(A, H, False, _cnt({"chip_below": 7, "sent": 3}))
    assert not out["breakdown_ok"]


def test_preview_slot_shows_watchlist_not_zero_final():
    a = dict(A, slot="1630")
    h = [{"run_id": "R1", "signals_found": 5, "signals_sent": 0}]
    out = sf.build(a, h, False, _cnt({"chip_below": 2, "preview_ok": 3}))
    assert out["role"] == "preview" and out["breakdown_ok"]
    last = out["stages"][-1]
    assert last["key"] == "watch" and last["n"] == 3


def test_risk_gate_uses_selection_total():
    h = [{"run_id": "R1", "signals_found": 0, "signals_sent": 0}]
    out = sf.build(A, h, False, _cnt({"risk_gate_skip": 4}))
    assert out["breakdown_ok"] and _st(out, "candidates")["n"] == 4
    assert out["drops"][0]["key"] == "risk_gate_skip"


def test_no_matching_history_is_dash():
    out = sf.build(A, [{"run_id": "OTHER", "signals_found": 9, "signals_sent": 1}], False, _cnt({}))
    assert _st(out, "candidates")["n"] is None and out["stages"][-1]["n"] is None
    assert not out["breakdown_ok"]


def test_counts_read_failure_not_zero():
    out = sf.build(A, H, False, lambda rid: None)
    assert not out["breakdown_ok"] and out["drops"] is None
    assert _st(out, "candidates")["n"] == 10


def test_unknown_status_hides_breakdown():
    out = sf.build(A, H, False, _cnt({"weird": 8, "sent": 2}))
    assert not out["breakdown_ok"]


def test_owner_ops_and_member_hides_system_drop():
    c = {"chip_below": 7, "db_unsaved": 1, "sent": 2}
    m = sf.build(A, H, False, _cnt(c))
    assert m["breakdown_ok"] and "db_unsaved" not in [d["key"] for d in m["drops"]]
    assert m["drops"][-1] == {"key": "other", "label": "其他", "note": "系統處理未完成", "n": 1}
    o = sf.build(A, H, True, _cnt(c))
    assert "db_unsaved" in [d["key"] for d in o["drops"]]
    assert o["ops"]["stale_skipped"] == 40 and o["ops"]["scan_failed"] == 3 and o["ops"]["not_examined"] == 100


def test_no_audit_returns_none():
    assert sf.build(None, H, True, _cnt({})) is None


def test_selection_counts_roundtrip():
    import shadow
    shadow.record_selection([{"run_id": "T-FUN-1", "ticker": "1101.TW", "status": "chip_below"},
                             {"run_id": "T-FUN-1", "ticker": "1102.TW", "status": "sent"},
                             {"run_id": "T-FUN-1", "ticker": "1103.TW", "status": "chip_below"}])
    assert shadow.selection_status_counts("T-FUN-1") == {"chip_below": 2, "sent": 1}
    assert shadow.selection_status_counts("T-FUN-NONE") == {}
    assert shadow.selection_status_counts(None) is None


def test_member_state_has_funnel_without_ops():
    import members
    out = members._strip_internal({"scan_funnel": sf.build(A, H, False, _cnt({"chip_below": 8, "sent": 2}))})
    f = out["scan_funnel"]
    assert f["breakdown_ok"] and "ops" not in f and "R1" not in str(f)


def test_consensus_reasons_are_named():
    c = {"cons_too_few_scans": 3, "cons_corr_high": 1, "cons_other": 1, "cap_cut": 3, "sent": 2}
    out = sf.build(A, H, False, _cnt(c))
    assert out["breakdown_ok"]
    keys = [d["key"] for d in out["drops"]]
    assert keys == ["cons_too_few_scans", "cons_corr_high", "cons_other", "cap_cut"]
    assert next(d for d in out["drops"] if d["key"] == "cap_cut")["label"] == "名額上限"


def test_final_all_capcut_zero_sent_is_ambiguous_label():
    h = [{"run_id": "R1", "signals_found": 6, "signals_sent": 0}]
    out = sf.build(A, h, False, _cnt({"chip_below": 2, "cap_cut": 4}))
    d = next(d for d in out["drops"] if d["key"] == "cap_cut")
    assert d["label"] == "名額已滿或定案未完成"


def test_all_drop_keys_known_to_scanner_statuses():
    import shadow
    known = set(shadow.SELECTION_STATUSES) | {"preview_ok"}
    for k, _, _ in sf.DROP_STAGES:
        assert k in known or k.startswith("cons_"), k


def test_owner_endpoint_and_member_denied(monkeypatch):
    import time, uuid
    import members, app as appmod
    from state_store import store
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "cid.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "secret-for-test")
    monkeypatch.setenv("OWNER_EMAILS", "boss@example.com")
    members._ready["ok"] = False
    appmod.app.config["TESTING"] = True
    appmod._RATE.clear()
    store.set_meta("last_scan_audit", dict(A, run_id="T-FUN-EP"))
    store.save_scan_history({"scanned": 1, "errors": 0, "signals_found": 0, "signals_sent": 0, "duration_min": 1,
                             "run_id": "T-FUN-EP"})
    try:
        cl = appmod.app.test_client()

        def _as(email):
            sub = "p-" + uuid.uuid4().hex[:8]
            members.upsert_member(sub, email, "測試者")
            cl.set_cookie(members.COOKIE, members.sign({"sub": sub, "exp": int(time.time()) + 3600}))
        _as("m-fun@example.com")
        assert cl.get("/api/admin/scan_funnel").status_code == 403
        st = cl.get("/api/state").get_json()
        assert "ops" not in (st.get("scan_funnel") or {}) and "T-FUN-EP" not in str(st.get("scan_funnel"))
        _as("boss@example.com")
        r = cl.get("/api/admin/scan_funnel")
        assert r.status_code == 200
        f = r.get_json()["funnel"]
        assert f["ops"]["run_id"] == "T-FUN-EP" and f["ops"]["stale_skipped"] == 40
    finally:
        store.set_meta("last_scan_audit", None)
