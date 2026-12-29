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
    assert not out["breakdown_ok"] and out["drops"] is None
    assert out["breakdown_note"] is None            # 對不上的原因屬系統狀態，會員看不到（審查 12/08）
    assert _st(out, "candidates")["n"] == 10
    own = sf.build(A, H, True, _cnt({"chip_below": 3, "sent": 2}))
    assert own["breakdown_note"] == "各關卡明細與掃描紀錄的候選數對不上"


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
    assert m["drops"][-1] == {"key": "other", "label": "其他", "note": "本次未發出", "n": 1}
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
    assert d["label"] == "名額已滿或未入選" and "定案" not in d["note"]     # 會員看中性說法
    own = sf.build(A, h, True, _cnt({"chip_below": 2, "cap_cut": 4}))
    assert next(d for d in own["drops"] if d["key"] == "cap_cut")["label"] == "名額已滿或定案未完成"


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
    appmod._RESP_CACHE.clear()          # 別的測試留下的 /api/state 共用快取不能影響這裡
    _old = store.get_meta("last_scan_audit")
    store.set_meta("last_scan_audit", dict(A, run_id="T-FUN-EP"))
    store.save_scan_history({"scanned": 1, "errors": 0, "signals_found": 0, "signals_sent": 0, "duration_min": 1,
                             "run_id": "T-FUN-EP"})
    try:
        cl = appmod.app.test_client()

        def _as(email):
            sub = "p-" + uuid.uuid4().hex[:8]
            members.upsert_member(sub, email, "測試者")
            cl.set_cookie(members.COOKIE, members.sign({"sub": sub, "exp": int(time.time()) + 3600}))
        # 站主先讀 /api/state（填進 5 秒共用快取），會員再讀：會員拿到的漏斗也不能有站主欄位
        _as("boss@example.com")
        st0 = cl.get("/api/state").get_json()
        assert "ops" not in (st0.get("scan_funnel") or {})
        _as("m-fun@example.com")
        assert cl.get("/api/admin/scan_funnel").status_code == 403
        st = cl.get("/api/state").get_json()
        assert isinstance(st.get("scan_funnel"), dict) and st["scan_funnel"]["breakdown_ok"]
        assert "ops" not in st["scan_funnel"] and "T-FUN-EP" not in str(st["scan_funnel"])
        _as("boss@example.com")
        r = cl.get("/api/admin/scan_funnel")
        assert r.status_code == 200
        f = r.get_json()["funnel"]
        assert f["ops"]["run_id"] == "T-FUN-EP" and f["ops"]["stale_skipped"] == 40
    finally:
        store.set_meta("last_scan_audit", _old)


def test_final_without_recorded_sent_is_not_confirmed():
    h = [{"run_id": "R1", "signals_found": 4, "signals_sent": None}]
    out = sf.build(A, h, False, _cnt({"chip_below": 4}))
    assert not out["breakdown_ok"] and out["drops"] is None and _st(out, "final")["n"] is None


def test_missing_slot_is_not_guessed():
    out = sf.build(dict(A, slot=None), H, True, _cnt({"chip_below": 8, "sent": 2}))
    assert out["role"] is None and not out["breakdown_ok"] and out["stages"][4]["n"] is None


def test_preview_with_sent_rows_hides_breakdown():
    a = dict(A, slot="1630")
    h = [{"run_id": "R1", "signals_found": 5, "signals_sent": 0}]
    out = sf.build(a, h, False, _cnt({"chip_below": 2, "preview_ok": 2, "sent": 1}))
    assert not out["breakdown_ok"] and out["drops"] is None
    ok = sf.build(a, h, False, _cnt({"chip_below": 3, "preview_ok": 2}))
    assert ok["breakdown_ok"] and ok["stages"][4]["label"] == "觀察名單候選" and ok["stages"][4]["n"] == 2


def test_null_status_is_unknown():
    h = [{"run_id": "R1", "signals_found": 3, "signals_sent": 0}]
    out = sf.build(A, h, True, _cnt({"_null": 3}))
    assert not out["breakdown_ok"] and out["breakdown_note"] == "明細含無法辨識的狀態"


def test_member_other_bucket_is_neutral():
    h = [{"run_id": "R1", "signals_found": 3, "signals_sent": 1}]
    out = sf.build(A, h, False, _cnt({"db_unsaved": 2, "sent": 1}))
    d = out["drops"][0]
    assert d["key"] == "other" and "系統" not in d["note"]


def test_cached_selection_counts_rules(monkeypatch):
    import shadow
    calls = []
    res = {"A": None, "B": {}}
    monkeypatch.setattr(shadow, "selection_status_counts", lambda rid: calls.append(rid) or res.get(rid, {"sent": 1}))
    sf._cache.clear()
    assert sf.cached_selection_counts("A") is None and sf.cached_selection_counts("A") is None
    assert calls.count("A") == 2                       # 讀取失敗不快取
    assert sf.cached_selection_counts("B") == {} and sf.cached_selection_counts("B") == {}
    assert calls.count("B") == 1                       # 空結果（確認沒有明細）要快取
    for i in range(10):
        sf.cached_selection_counts(f"R{i}")
    assert len(sf._cache) <= 8
    sf._cache.clear()


def test_every_scanner_status_is_known():
    import shadow
    for k in shadow.SELECTION_STATUSES:
        assert k in sf._DROP_KEYS or k in sf._PASS_KEYS, k
    import consensus, inspect
    src = inspect.getsource(consensus)
    import re
    reasons = set(re.findall(r'reason"?\]?\s*=\s*"([a-z_]+)"', src))
    assert {"final_not_qualified", "too_few_scans", "no_lcb", "corr_high"} <= reasons
    for r in reasons:
        assert ("cons_" + r) in sf._DROP_KEYS, r


def test_preview_without_recorded_sent_is_not_confirmed():
    a = dict(A, slot="1630")
    h = [{"run_id": "R1", "signals_found": 1, "signals_sent": None}]
    out = sf.build(a, h, False, _cnt({"preview_ok": 1}))
    assert not out["breakdown_ok"] and out["drops"] is None


def test_round3_sent_conflict_shows_dash_final():
    """同一批：signals_sent=0、明細卻記 sent=2 → 兩份紀錄矛盾，最終數顯示「—」（Codex 第 3 輪）。"""
    h = [{"run_id": "R1", "signals_found": 2, "signals_sent": 0, "errors": 0}]
    out = sf.build(A, h, False, _cnt({"sent": 2}))
    assert not out["breakdown_ok"] and _st(out, "final")["n"] is None


def test_round3_empty_card_only_states_confirmed_result():
    import os
    p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "templates", "dashboard", "33-signals-holdings.js")
    s = open(p, encoding="utf-8").read()
    assert "_sn===0?['今日沒有新訊號','今日已定案，沒有發出新訊號；'+_fp+_trk]" in s
    assert "_tf0.date&&_tf0.date!==x7Today()" in s and "今日定案狀態暫時無法讀取" in s
    assert "訊號清單暫時無法讀取" in s and "今日訊號暫時無法確認" in s
    assert "今日 08:20 已定案（" not in s            # 不再引用可能不同批的漏斗檔數
    assert "if(!(cr&&o.run_id&&String(o.run_id)===String(cr))" in s


def test_round4_sent_conflict_even_when_candidates_mismatch():
    h = [{"run_id": "R1", "signals_found": 3, "signals_sent": 0, "errors": 0}]
    out = sf.build(A, h, False, _cnt({"sent": 2}))
    assert not out["breakdown_ok"] and _st(out, "final")["n"] is None
    ok = sf.build(A, H, False, _cnt({"chip_below": 3, "sent": 2}))     # 候選對不上但最終數一致：最終照記錄
    assert _st(ok, "final")["n"] == 2


# ── 2026-12-08 Codex 第 5 輪 ──
def test_round5_sent_conflict_checked_even_with_unknown_status():
    out = sf.build(A, H, False, _cnt({"weird_new": 8, "sent": 0}))   # 掃描紀錄發 2 檔、明細記 0 檔
    assert not out["breakdown_ok"] and _st(out, "final")["n"] is None
    ok = sf.build(A, H, False, _cnt({"weird_new": 8, "sent": 2}))    # 有未知狀態但最終數一致：照記錄
    assert not ok["breakdown_ok"] and _st(ok, "final")["n"] == 2


def test_round5_missing_breakdown_is_not_conflict():
    out = sf.build(A, H, False, _cnt({}))                            # 沒有明細不是矛盾
    assert not out["breakdown_ok"] and _st(out, "final")["n"] == 2


def test_round5_frontend_today_final_date_and_funnel_pointer():
    import os
    d = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "templates", "dashboard")
    ov = open(os.path.join(d, "42-today-history.js"), encoding="utf-8").read()
    assert "t0.date&&t0.date!==x7Today())?{state:'unknown'}:t0" in ov            # 總覽不把昨日定案說成今日
    sg = open(os.path.join(d, "33-signals-holdings.js"), encoding="utf-8").read()
    assert "F.role==='final'&&F.breakdown_ok&&" in sg                # 漏斗沒有顯示明細就不指向它


def test_round6_missing_breakdown_with_zero_candidates_keeps_final():
    h = [{"run_id": "R1", "signals_found": 0, "signals_sent": 2, "errors": 0}]
    out = sf.build(A, h, False, _cnt({}))
    assert not out["breakdown_ok"] and out["drops"] is None and _st(out, "final")["n"] == 2


def test_round6_legacy_role_also_checks_sent_conflict(monkeypatch):
    monkeypatch.setattr(sf, "_role", lambda slot: "legacy")
    out = sf.build(A, H, False, _cnt({"weird_new": 8, "sent": 0}))
    assert _st(out, "final")["n"] is None


def test_round7_overview_subtitle_unknown_not_called_unfinished():
    import os
    d = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "templates", "dashboard")
    ov = open(os.path.join(d, "42-today-history.js"), encoding="utf-8").read()
    assert "(tf.state==='missing'?'今日正式訊號未完成':'今日定案狀態無法讀取')" in ov
