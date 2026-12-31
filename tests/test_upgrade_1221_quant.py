"""12/21 升級清單：量化／學習報表口徑（只影響影子研究資料與顯示，不動正式策略、config_hash 不變）。

1. flush_rejects：E11 母體 gate_bearish_long（與 gate_regime_missing_long、market_stop）全數保留，不再被每原因 50 筆截斷。
2. 候選前引擎關卡逐原因計數 rej_seen_by_reason（記憶體 stats＋shadow_runs 新欄）。
3. 學習頁 progress 計數口徑一致（matched、distinct_tickers、by_kind_status、total＝各 kind 加總）。
4. /api/strategy/shadow 的凍結日改讀 CHAMPION_SNAPSHOT.frozen_at；原 risk_manager 值另標「風控上限生效日」。
5. 首頁停損率補期間、Wilson CI、策略版本分組、逾期／未成交、停損≠虧損說明。
6. 實驗報表：被擋規則實驗加 score≥75 子群；report 加 Holm 校正後 CI（參考，不改 verdict）。
7. 學習模型評估加 log loss、PR-AUC（只報告，不改晉升閘門）。
8. 17a 表頭「平均 R（Research 單次出場）」。
"""
import datetime as dt
import json
import math
import os

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


# ═══════════════ 1. 被擋樣本全數保留 ═══════════════
def _flush(monkeypatch, reasons):
    import shadow
    kept = {}
    monkeypatch.setattr(shadow, "_insert", lambda rows: kept.setdefault("rows", rows) and len(rows))
    monkeypatch.setattr(shadow, "_fund_features", lambda code, cache: {})
    rej, i = [], 0
    for reason, n in reasons:
        for _ in range(n):
            rej.append({"ticker": f"Q{i}.TW", "code": str(i), "features": {"reject": reason}})
            i += 1
    run = {"rejects": rej, "fund": {}, "stats": {"rej_seen": len(rej), "rej_saved": 0, "secs_capture": 0.0}}
    monkeypatch.setattr(shadow, "_run", run)
    shadow.flush_rejects()
    by = {}
    for r in kept.get("rows", []):
        by[r["features"]["reject"]] = by.get(r["features"]["reject"], 0) + 1
    return by


def test_gate_bearish_long_kept_in_full(monkeypatch):
    import shadow
    by = _flush(monkeypatch, [("gate_bearish_long", 120), ("adx_low", 120)])
    assert by["gate_bearish_long"] == 120
    assert by["adx_low"] == shadow.REJ_PER_REASON == 50


def test_always_keep_reasons_superset_without_touching_stopped_class():
    import shadow
    assert shadow.STOPPED_CLASS_REASONS == ("short_off", "gate_weekly_long", "long_score")   # prior_blocked 定義不變
    ak = shadow.ALWAYS_KEEP_REASONS
    for r in shadow.STOPPED_CLASS_REASONS + ("gate_bearish_long", "gate_regime_missing_long", "market_stop"):
        assert r in ak
    assert len(ak) == len(set(ak))


def test_regime_missing_and_market_stop_kept_in_full(monkeypatch):
    by = _flush(monkeypatch, [("gate_regime_missing_long", 80), ("market_stop", 70), ("vol_low", 90)])
    assert by["gate_regime_missing_long"] == 80 and by["market_stop"] == 70 and by["vol_low"] == 50


# ═══════════════ 2. 逐原因計數 ═══════════════
def test_rej_seen_by_reason_counted_and_persisted():
    import shadow
    from state_store import store
    shadow.ensure_table()
    bd = "2099-12-21"
    with store._conn() as conn:
        conn.execute("DELETE FROM shadow_runs WHERE bar_date=?", (bd,))
    try:
        shadow.begin_run("口徑測試", slot="2200", bar_date=bd)
        for reason, n in (("gate_bearish_long", 3), ("adx_low", 2), ("market_stop", 1)):
            for i in range(n):
                # daily 空 → 只計數、不產生假想單（與真實早退路徑相同）
                shadow.note_reject(f"R{reason}{i}.TW", {}, {}, {}, {}, "buy", 80, reason)
        st = shadow._run["stats"]
        assert st["rej_seen"] == 6
        assert st["rej_seen_by_reason"] == {"gate_bearish_long": 3, "adx_low": 2, "market_stop": 1}
        assert sum(st["rej_seen_by_reason"].values()) == st["rej_seen"]
        shadow.finish_run(universe=0, pre_skipped=0, pre_passed=0)
        with store._conn() as conn:
            row = dict(conn.execute("SELECT rej_seen, rej_seen_by_reason FROM shadow_runs WHERE bar_date=?",
                                    (bd,)).fetchone())
        assert row["rej_seen"] == 6
        assert json.loads(row["rej_seen_by_reason"]) == {"gate_bearish_long": 3, "adx_low": 2, "market_stop": 1}
    finally:
        shadow.discard_run()
        with store._conn() as conn:
            conn.execute("DELETE FROM shadow_runs WHERE bar_date=?", (bd,))


# ═══════════════ 3. 學習頁計數口徑 ═══════════════
def _lr_rows():
    rows = []
    spec = [("candidate", "closed", 5), ("candidate", "pending", 2), ("control", "closed", 3),
            ("rejected", "closed", 4), ("rejected", "unresolved", 1), ("matched", "pending", 2), ("matched", "closed", 1)]
    i = 0
    for kind, status, n in spec:
        for _ in range(n):
            closed = status == "closed"
            rows.append({"bar_date": f"2026-12-{1 + i % 5:02d}", "ticker": f"T{i % 9}.TW", "kind": kind,
                         "status": status, "direction": "buy", "sent": 0, "score": 70 + i % 10,
                         "result": ("tp1" if i % 2 else "sl") if closed else ("nodata" if status == "unresolved" else None),
                         "r_multiple": (1.0 if i % 2 else -1.0) if closed else None, "f": {}})
            i += 1
    return rows


def test_learning_progress_counts_consistent(monkeypatch):
    import learning
    rows = _lr_rows()
    monkeypatch.setattr(learning, "_rows", lambda: [dict(r) for r in rows])
    p = learning.build_report()["progress"]
    assert p["matched"] == 3
    assert p["distinct_tickers"] == 9
    assert p["rejected_is_sampled"] is True
    bks = p["by_kind_status"]
    assert bks["candidate"] == {"closed": 5, "pending": 2}
    assert bks["matched"] == {"pending": 2, "closed": 1}
    assert bks["rejected"] == {"closed": 4, "unresolved": 1}
    assert p["total"] == len(rows) == sum(sum(v.values()) for v in bks.values())
    assert p["candidates"] + p["controls"] + p["rejected"] + p["matched"] == p["total"]
    assert p["candidates"] == sum(bks["candidate"].values())


# ═══════════════ 4. 凍結日 ═══════════════
def test_strategy_shadow_config_frozen_at_from_snapshot():
    import app as A
    snap = json.load(open(os.path.join(ROOT, "docs", "ai-governance", "CHAMPION_SNAPSHOT.json"), encoding="utf-8"))
    champ = A._strategy_shadow_champion()
    assert champ["config_frozen_at"] == snap["frozen_at"] == "2026-12-02"
    assert champ["risk_limits_effective_at"] == "2026-11-13"        # 原值保留、改標風控上限生效日
    assert champ["config_version"] == "f233cd85a876"
    assert "風控上限生效日" in champ.get("risk_limits_effective_label", "")
    src = open(os.path.join(ROOT, "app.py"), encoding="utf-8").read()
    i = src.index("def api_strategy_shadow")
    assert "_strategy_shadow_champion()" in src[i:i + 1500]


# ═══════════════ 5. 首頁停損率 ═══════════════
def _sig(i, result, ver="champion-f233cd85a876", day=None):
    day = day or (dt.datetime(2026, 11, 20, 1, 0, tzinfo=dt.timezone.utc) + dt.timedelta(days=i % 25))
    rj = {"strategy_version": ver} if ver else {}
    return {"id": i, "code": "2330", "direction": "buy", "result": result,
            "status": "closed" if result in ("tp1", "tp2", "tp3", "sl", "expired") else
            ("unresolved" if result == "unfilled" else "active"),
            "generated_at": day.isoformat(), "raw_json": json.dumps(rj)}


def test_health_stop_rate_detail(monkeypatch):
    import health
    import protect
    import state_store
    rows = ([_sig(i, "sl") for i in range(17)]
            + [_sig(100 + i, "tp1", ver="champion-0ldversion00") for i in range(3)]
            + [_sig(200 + i, "tp2") for i in range(2)]
            + [_sig(300, "expired"), _sig(301, "expired"), _sig(302, "unfilled")]
            # 期間端點：UTC 11/19 17:00＝台北 11/20 01:00；UTC 12/14 20:00＝台北 12/15 04:00
            + [_sig(400, "sl", day=dt.datetime(2026, 11, 19, 17, 0, tzinfo=dt.timezone.utc)),
               _sig(401, "tp3", day=dt.datetime(2026, 12, 14, 20, 0, tzinfo=dt.timezone.utc))])
    monkeypatch.setattr(state_store.store, "get_recent_signals", lambda limit=200, days_back=60, **k: rows)
    out = health.check_strategy()
    c = next(x for x in out if x["name"] == "停損率")
    d = c["detail"]
    assert d.startswith("18／24＝75%")                      # 判定口徑不變（排除 expired／unfilled）
    assert c["status"] == "warn"
    assert "2026-11-20～2026-12-15" in d                    # 台北日期
    lo, hi = health._wilson(18, 24)
    assert 0.5 < lo < 0.75 < hi < 0.9
    assert f"{round(lo * 100)}%～{round(hi * 100)}%" in d and "Wilson" in d
    assert "champion-f233cd85a876 21" in d and "champion-0ldversion00 3" in d
    assert "逾期 2" in d and "未成交 1" in d
    assert "停損不等於虧損（分批停利後停損仍計停利）" in d
    assert protect._SENSITIVE.search(d) is None
    assert protect.mask_internal(d) == d


def test_health_stop_rate_threshold_unchanged(monkeypatch):
    import health
    import state_store
    rows = [_sig(i, "sl") for i in range(10)] + [_sig(100 + i, "tp1") for i in range(10)]
    monkeypatch.setattr(state_store.store, "get_recent_signals", lambda limit=200, days_back=60, **k: rows)
    c = next(x for x in health.check_strategy() if x["name"] == "停損率")
    assert c["status"] == "ok" and c["detail"].startswith("10／20＝50%")


def test_wilson_known_value():
    import health
    lo, hi = health._wilson(17, 22)
    # 17/22：Wilson 95% ≈ 0.566～0.899
    assert abs(lo - 0.5663) < 0.002 and abs(hi - 0.8988) < 0.002
    assert health._wilson(0, 0) == (None, None)


# ═══════════════ 6. 實驗報表 ═══════════════
def _blocked_rows(n_days=50, per_day=5, seed=7):
    rng = np.random.default_rng(seed)
    rows = []
    for d in range(n_days):
        day = (dt.date(2026, 12, 3) + dt.timedelta(days=d)).isoformat()
        for j in range(per_day):
            score = 70 + (j * 3) % 12                         # 70～81
            rows.append({"bar_date": day, "ticker": f"B{j}.TW", "kind": "rejected", "direction": "buy",
                         "status": "closed", "champion_status": "final", "score": score,
                         "champion_r": float(rng.normal(0.1 if score >= 75 else -0.1, 1.0)),
                         "f": {"reject": "gate_bearish_long"}, "alt": {}})
    return rows


def test_blocked_window_score75_subgroup():
    import experiments as E
    exp = next(e for e in E.BLOCKED_REGISTRY if e["id"] == "E11")
    rows = _blocked_rows()
    out = E._blocked_window(exp, rows, oos=True)
    s = out["score75"]
    hi = [r["champion_r"] for r in rows if r["score"] >= 75]
    assert s["n"] == len(hi) and s["min_score"] == 75
    assert abs(s["avg_r"] - round(sum(hi) / len(hi), 3)) < 1e-9
    lo95, hi95 = s["avg_r_ci95"]
    assert lo95 is not None and lo95 < s["avg_r"] < hi95
    # verdict 照舊只看全體
    rows_wo = [dict(r, score=None) for r in rows]
    out2 = E._blocked_window(exp, rows_wo, oos=True)
    assert out2["verdict"] == out["verdict"] and out2["avg_r_ci95"] == out["avg_r_ci95"]
    assert out2["score75"]["n"] == 0 and out2["score75"]["avg_r"] is None


def test_load_rows_selects_score():
    import experiments as E
    import shadow
    from state_store import store
    shadow.ensure_table()
    with store._conn() as conn:
        conn.execute("DELETE FROM shadow_signals WHERE ticker='SC75.TW'")
        conn.execute("INSERT INTO shadow_signals (bar_date,ticker,kind,direction,score,status,features) "
                     "VALUES ('2099-01-02','SC75.TW','rejected','buy',77,'pending','{}')")
    try:
        r = next(x for x in E._load_rows() if x["ticker"] == "SC75.TW")
        assert r["score"] == 77
    finally:
        with store._conn() as conn:
            conn.execute("DELETE FROM shadow_signals WHERE ticker='SC75.TW'")


def test_report_holm_reference_does_not_change_verdicts(monkeypatch):
    import experiments as E
    rows = _blocked_rows()
    monkeypatch.setattr(E, "_load_rows", lambda: [dict(r) for r in rows])
    rep = E.report()
    assert "holm_reference" in rep
    h = rep["holm_reference"]
    assert h["alpha"] == 0.05 and "參考" in h["note"]
    e11 = next(x for x in rep["experiments"] if x.get("id") == "E11")
    ref = e11["oos"]["daily_rule"]["holm_ref"]               # 1/1 起每天算的舊判定移到 daily_rule，只供對照
    assert ref["family"] == "2026-12-02" and ref["m"] == 1
    lo, hi = e11["oos"]["avg_r_ci95"]
    alo, ahi = ref["ci_adj"]
    assert alo is not None and alo <= lo + 1e-9 and ahi >= hi - 1e-9          # 校正後不會更窄
    e04 = next(x for x in rep["experiments"] if x.get("id") == "E04")
    n_default = sum(1 for e in E.REGISTRY + E.BLOCKED_REGISTRY + E.ALT_EXIT_REGISTRY if not e.get("family"))
    old = e04["oos"]["daily_rule"]["holm_ref"]
    assert old["family"] == "2026-11-12" and old["m"] == n_default == 10
    assert old["ci_adj"] == [None, None]                           # 沒資料就不估
    # 判定不變：與單獨評估一致
    single = E.evaluate_blocked("E11", rows)
    assert e11["oos"]["daily_rule"]["verdict"] == single["oos"]["verdict"]


def test_holm_alpha_steps():
    import experiments as E
    est = [{"key": "a", "family": "f", "est": 1.0, "lo": 0.5, "hi": 1.5},
           {"key": "b", "family": "f", "est": 0.1, "lo": -0.5, "hi": 0.7},
           {"key": "c", "family": "f", "est": 0.6, "lo": 0.2, "hi": 1.0}]
    out = E._holm_reference(est)
    m = {k: v for k, v in out.items()}
    assert all(v["m"] == 3 for v in m.values())
    assert m["a"]["rank"] == 1 and abs(m["a"]["alpha_adj"] - 0.05 / 3) < 1e-12
    assert m["c"]["rank"] == 2 and abs(m["c"]["alpha_adj"] - 0.05 / 2) < 1e-12
    assert m["b"]["rank"] == 3
    assert m["a"]["reject"] is True and m["c"]["reject"] is True and m["b"]["reject"] is False
    lo, hi = m["a"]["ci_adj"]
    assert lo < 0.5 and hi > 1.5                                             # m=3 → 比原 95% 區間寬


# ═══════════════ 7. 學習模型評估 ═══════════════
def test_log_loss_and_pr_auc_helpers():
    import learning_model as lm
    p = np.array([0.9, 0.8, 0.3, 0.2]); y = np.array([1, 0, 1, 0])
    ll = lm._log_loss(p, y)
    exp = -np.mean([math.log(0.9), math.log(0.2), math.log(0.3), math.log(0.8)])
    assert abs(ll - exp) < 1e-9
    # 平均精確度：依分數排序 1,0,1,0 → (1/1 + 2/3)/2
    assert abs(lm._pr_auc(p, y) - (1 + 2 / 3) / 2) < 1e-9
    assert lm._pr_auc(np.array([0.1, 0.2]), np.array([0, 0])) is None
    assert lm._log_loss(np.array([0.0, 1.0]), np.array([1, 0])) < 40               # 夾值避免 inf


class _MemStore:
    def __init__(self): self.box = {}
    def read_meta(self, k): return ("ok", self.box[k]) if k in self.box else ("missing", None)
    def get_meta(self, k, default=None): return self.box.get(k, default)
    def set_meta(self, k, v): self.box[k] = v; return True


def _lm_rows(n=600, seed=3):
    rng = np.random.default_rng(seed)
    rows = []
    for i in range(n):
        x = float(rng.standard_normal())
        d = dt.date(2026, 1, 1) + dt.timedelta(days=i * 150 // n)
        rows.append({"bar_date": d.isoformat(), "exit_date": (d + dt.timedelta(days=3)).isoformat(),
                     "score": x * 0.8 + 0.5 * float(rng.standard_normal()),
                     "r_multiple": x + 0.4 * float(rng.standard_normal()), "kind": "candidate",
                     "features": json.dumps({"f_norm": x})})
    return rows


def test_train_and_eval_reports_log_loss_and_pr_auc(monkeypatch):
    import learning_model as lm
    import state_store
    monkeypatch.setattr(state_store, "store", _MemStore())
    monkeypatch.setattr(lm, "_rows", lambda direction="buy", target="research": _lm_rows())
    out = lm.train_and_eval(persist=False)
    assert out["ok"]
    assert out["log_loss"] is not None and 0 < out["log_loss"] < 1.0
    assert out["pr_auc"] is not None and 0 < out["pr_auc"] <= 1
    assert 0 < out["pr_auc_base_rate"] < 1                                       # 驗證段正例比例（PR-AUC 隨機基準）
    assert out["base_pr_auc"] is not None
    assert out["dated"]["log_loss"] is not None and out["dated"]["pr_auc"] is not None
    assert out["legacy_count_based"]["log_loss"] is not None


# ═══════════════ 8. 表頭 ═══════════════
def test_learning_groups_header_says_research_single_exit():
    s = open(os.path.join(ROOT, "templates", "dashboard", "17a-body-pages-tools.html"), encoding="utf-8").read()
    i = s.index('id="lr-edge"')
    blk = s[i:i + 1200]
    assert "<th>平均 R（Research 單次出場）</th>" in blk
