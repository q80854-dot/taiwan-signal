"""12/27 站主核准：保險股比率不計分（STRAT-1227-INSMARGIN）、法人舊資料補正與隔日核對（OWNER-1227-INST-FIX）。"""
import pytest

import data_fetcher as df
import inst_fix
from state_store import store


def _row(f, t, a, name="甲"):
    return {"name": name, "foreign_net": f, "trust_net": t, "total_net": a}


@pytest.fixture
def clean():
    days = ("2026-11-11", "2026-12-02", "2026-12-03", "2026-12-24")
    keys = ("engine_audit", inst_fix.FIX_KEY, inst_fix.RECHECK_KEY)

    def wipe():
        with store._conn() as c:
            c.execute(f"DELETE FROM inst_daily WHERE trade_date IN ({','.join('?' * len(days))})", days)
        for k in keys:
            store.set_meta(k, None)
        df._inst_day_memo.pop("20261224", None)
    wipe()
    yield
    wipe()


def _audit():
    store.upsert_inst_daily("2026-12-02", {"1216": _row(-2982, -16, -2949), "2330": _row(100, 5, 105), "1303": _row(9, 9, 9)})
    store.upsert_inst_daily("2026-11-11", {"2330": _row(1, 2, 3)})
    store.set_meta("engine_audit", {"inst_done": True, "inst": [
        {"date": "2026-12-02", "missing": ["9999"], "extra": [], "changed": [
            {"code": "1216", "db": [-2982, -16, -2949], "official": [-2982, 70, -2863]},
            {"code": "2330", "db": [100, 5, 105], "official": [100, 6, 106]},          # 只差 1 張：不動
            {"code": "1303", "db": [7, 7, 7], "official": [70, 70, 70]}]},              # 現值已和盤點時不同：不動
        {"date": "2026-11-11", "missing": ["1101", "1102"], "extra": [], "changed": []},
        {"date": "2026-12-03", "error": "官方原始檔未保存"}]})


def _raw(f, t, a, name):
    v = [""] * 19
    v[1], v[4], v[10], v[18] = name, f, t, a
    return {str(i): x for i, x in enumerate(v)}


def test_fix_only_two_batches_and_keeps_originals(clean, monkeypatch):
    from engine import observe
    _audit()
    monkeypatch.setattr(observe, "rows_as_of", lambda k, d: {"1101": _raw("1,500,000", "-2,000", "1,498,000", "台泥"),
                                                             "1102": _raw("0", "0", "3,000", "亞泥")})
    out = inst_fix.apply_audit_fix(store)
    assert (out["changed"], out["added"], out["failed"]) == (1, 2, [])
    d = store.get_inst_day("2026-12-02")
    assert inst_fix._vals(d["1216"]) == [-2982, 70, -2863]
    assert inst_fix._vals(d["2330"]) == [100, 5, 105] and inst_fix._vals(d["1303"]) == [9, 9, 9] and "9999" not in d
    g = store.get_inst_day("2026-11-11")
    assert inst_fix._vals(g["1101"]) == [1500, -2, 1498] and g["1101"]["name"] == "台泥" and inst_fix._vals(g["2330"]) == [1, 2, 3]
    rec = store.get_meta(inst_fix.FIX_KEY)
    assert rec["rows"]["2026-12-02"] == {"1216": [[-2982, -16, -2949], [-2982, 70, -2863]]}
    assert rec["rows"]["2026-11-11"]["1101"][0] is None and rec["done"]
    store.upsert_inst_daily("2026-12-02", {"1216": _row(-2982, -16, -2949)})
    assert inst_fix.apply_audit_fix(store) is None                                       # 只做一次


def test_fix_writes_nothing_when_originals_cannot_be_saved(clean, monkeypatch):
    _audit()
    monkeypatch.setattr(inst_fix, "_official_gap", lambda d: {})
    monkeypatch.setattr(store, "set_meta", lambda *a, **k: False)
    with pytest.raises(RuntimeError):
        inst_fix.apply_audit_fix(store)
    assert inst_fix._vals(store.get_inst_day("2026-12-02")["1216"]) == [-2982, -16, -2949]


def test_fix_failed_day_is_retried_and_first_original_kept(clean, monkeypatch):
    _audit()
    monkeypatch.setattr(inst_fix, "_official_gap", lambda d: {})
    real = store.upsert_inst_daily
    monkeypatch.setattr(store, "upsert_inst_daily", lambda d, r: 0)
    assert inst_fix.apply_audit_fix(store)["failed"] == ["2026-12-02"]
    assert "done" not in store.get_meta(inst_fix.FIX_KEY)
    monkeypatch.setattr(store, "upsert_inst_daily", real)
    assert inst_fix.apply_audit_fix(store)["failed"] == []
    assert store.get_meta(inst_fix.FIX_KEY)["rows"]["2026-12-02"]["1216"][0] == [-2982, -16, -2949]


def _t86(monkeypatch, rows, date="20261224", st="ok"):
    n = {"n": 0}

    def f(ymd):
        n["n"] += 1
        df._inst_tls.date = date
        return rows, st
    monkeypatch.setattr(df, "_inst_try", f)
    return n


def test_recheck_updates_only_differences_and_memo(clean, monkeypatch):
    base = {f"{i:04d}": _row(1, 2, 3) for i in range(1100, 2200)}
    store.upsert_inst_daily("2026-12-24", {**{k: v for k, v in base.items() if k != "1100"}, "00999": _row(5, 5, 5)})
    df._inst_day_memo["20261224"] = dict(base)
    off = dict(base, **{"1500": _row(1, 60, 61)})
    n = _t86(monkeypatch, off)
    r = inst_fix.recheck(store, "2026-12-24")
    assert (r["changed"], r["added"]) == (1, 1)
    d = store.get_inst_day("2026-12-24")
    assert inst_fix._vals(d["1500"]) == [1, 60, 61] and "1100" in d and "00999" in d             # 官方沒有的列不刪
    assert df._inst_day_memo["20261224"]["1500"]["trust_net"] == 60
    log = store.get_meta(inst_fix.RECHECK_KEY)["2026-12-24"]
    assert log["rows"]["1500"] == [[1, 2, 3], [1, 60, 61]] and log["rows"]["1100"][0] is None
    assert inst_fix.recheck(store, "2026-12-24") is None and n["n"] == 1                            # 核對過就不再抓


@pytest.mark.parametrize("rows,date,st", [
    ({"2330": _row(9, 9, 9)}, "20261224", "ok"),                                                  # 只拿到一部分
    ({f"{i:04d}": _row(9, 9, 9) for i in range(1100, 2200)}, "20261223", "ok"),                   # 別天的報表
    ({}, None, "error"),
])
def test_recheck_never_writes_bad_responses(clean, monkeypatch, rows, date, st):
    store.upsert_inst_daily("2026-12-24", {"2330": _row(1, 2, 3)})
    _t86(monkeypatch, rows, date, st)
    assert inst_fix.recheck(store, "2026-12-24") == {"day": "2026-12-24", "ok": False}
    assert inst_fix._vals(store.get_inst_day("2026-12-24")["2330"]) == [1, 2, 3]
    assert not store.get_meta(inst_fix.RECHECK_KEY)                                              # 之後還會再試


def test_fix_waits_for_complete_audit_and_readable_originals(clean, monkeypatch):
    _audit()
    a = store.get_meta("engine_audit")
    store.set_meta("engine_audit", {"inst": a["inst"]})                                          # 盤點還沒跑完
    assert inst_fix.apply_audit_fix(store) is None and not store.get_meta(inst_fix.FIX_KEY)
    store.set_meta("engine_audit", a)
    monkeypatch.setattr(inst_fix, "_official_gap", lambda d: {"1101": _row(1, 1, 2)})            # 1102 的原始檔讀不到
    out = inst_fix.apply_audit_fix(store)
    assert (out["added"], out["unread"]) == (1, 1) and "done" not in store.get_meta(inst_fix.FIX_KEY)
    monkeypatch.setattr(inst_fix, "_official_gap", lambda d: {"1101": _row(1, 1, 2), "1102": _row(0, 0, 3)})
    out = inst_fix.apply_audit_fix(store)
    assert (out["added"], out["unread"]) == (2, 0) and store.get_meta(inst_fix.FIX_KEY)["done"]


def test_recheck_keeps_first_originals_when_log_save_fails(clean, monkeypatch):
    base = {f"{i:04d}": _row(1, 2, 3, "舊名") for i in range(1100, 2200)}
    store.upsert_inst_daily("2026-12-24", base)
    _t86(monkeypatch, {**base, "1500": _row(1, 60, 61, "新名")})
    real, n = store.set_meta, {"n": 0}

    def flaky(k, v):
        n["n"] += k == inst_fix.RECHECK_KEY
        return False if k == inst_fix.RECHECK_KEY and n["n"] == 2 else real(k, v)                # 資料寫成功，但「已核對」沒存成功
    monkeypatch.setattr(store, "set_meta", flaky)
    inst_fix.recheck(store, "2026-12-24")
    assert store.get_meta(inst_fix.RECHECK_KEY)["2026-12-24"]["done"] is False
    inst_fix.recheck(store, "2026-12-24")
    log = store.get_meta(inst_fix.RECHECK_KEY)["2026-12-24"]
    assert log["done"] is True and log["changed"] == 1 and log["rows"]["1500"] == [[1, 2, 3], [1, 60, 61]]
    assert store.get_inst_day("2026-12-24")["1500"]["name"] == "舊名"                             # 只改數字


def test_insurer_margins_do_not_score(monkeypatch):
    import fund_score
    import fundamentals as f
    q = {"industry_type": "ins", "margins_na": "x", "operating_margin_pct": None, "gross_margin_pct": None}
    assert fund_score._profit(q) is None                       # 獲利面不計分，也不進分母
    info = {"period": "115Q3", "industry_type": "ins", "source": "twse_openapi_ins", "revenue": 300.0, "gross_profit": -500.0,
            "operating_income": 900.0, "net_income": 5.0, "gross_margin_pct": None, "operating_margin_pct": None, "margins_na": "x"}
    monkeypatch.setattr(f, "fetch_profitability_quality_map", lambda: {"2851": dict(info)})
    store.save_quarterly_margin("2851", "115Q2", None, None, 200.0, -300.0, 600.0)
    q = f.get_profitability_quality("2851", strategy=True)
    assert all(q.get(k) is None for k in ("operating_margin_pct_single_q", "gross_margin_chg", "operating_margin_chg"))
    src = open("scanner.py", encoding="utf-8").read()
    i = src.index('q.get("margins_na")')
    assert '"not_applicable"' in src[i:i + 120]                 # 不寫成「本次無法取得」


def test_reconcile_refuses_suspicious_mass_overwrite(clean, monkeypatch):
    """2027-01-02 資安自審：重疊檔夠多、而「既有列要被改掉」超過一半（像單位由股變張），不改、保留原值、通知站主。"""
    import scheduled_jobs
    mine = {f"{4000 + i}": _row(600, 600, 1200) for i in range(250)}
    store.upsert_inst_daily("2026-12-03", mine)
    off = {c: _row(1, 1, 2) for c in mine}                       # 全部都不同（600 張→1 張）
    alerts = []
    monkeypatch.setattr(scheduled_jobs, "_alert_once", lambda *a: alerts.append(a))
    r = inst_fix.reconcile(store, "2026-12-03", off, inst_fix.RECHECK_KEY)
    assert r["ok"] is False and r["suspect"] is True and r["overlap"] == 250
    assert inst_fix._vals(store.get_inst_day("2026-12-03")["4000"]) == [600, 600, 1200]    # 原值沒被動
    assert alerts and "2026-12-03" in alerts[0][0]
    # 只差幾檔（像正常修訂）照樣會改
    off2 = {**{c: _row(600, 600, 1200) for c in mine}, "4000": _row(601, 601, 1202)}
    r2 = inst_fix.reconcile(store, "2026-12-03", off2, inst_fix.RECHECK_KEY)
    assert r2["ok"] is True and inst_fix._vals(store.get_inst_day("2026-12-03")["4000"]) == [601, 601, 1202]
