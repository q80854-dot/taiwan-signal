"""12/27 每週學習摘要與提案卡：只整理、只記決定，不改策略。"""
from datetime import datetime

import pytest

import weekly_review as wr
from tests.test_crawler_stage1_1225 import _Store


class _S(_Store):
    def read_meta(self, k):
        return "ok", self.meta.get(k)

    def set_meta(self, k, v):
        super().set_meta(k, v)
        return True


@pytest.fixture
def mem(monkeypatch):
    import state_store
    import quarter_card
    st = _S()
    monkeypatch.setattr(state_store, "store", st)
    monkeypatch.setattr(quarter_card, "build", lambda *a: {})          # 每季成績單另有測試（test_quarter_card_1229.py）
    return st


def _exp(i, verdict, adopted=False):
    return {"id": i, "name": "測試" + i, "verdict": verdict, "note": "", "est": 0.12, "lo": 0.05, "hi": 0.2, "n": 210, "days": 44,
            "need_n": 200, "need_days": 40, "adopted": adopted}


def _rows(n_days, r, start=1, per=3, final=1.0, month=1):
    out = []
    for d in range(start, start + n_days):
        for k in range(per):
            out.append({"kind": "candidate", "direction": "buy", "status": "closed",
                        "bar_date": f"2026-{month + (d - 1) // 28:02d}-{(d - 1) % 28 + 1:02d}", "champion_r": (r + 0.1 * (k - 1)) if k < per * final else None})
    return out


def test_cards_only_when_rules_met():
    exps = [_exp("E01", "supported"), _exp("E08", "supported", True), _exp("E02", "not_significant_after_holm"), _exp("E03", "insufficient")]
    assert [c["id"] for c in wr.cards(exps, {}, {})] == ["expE01"]                 # 已採用且支持＝不用決定；沒過校正＝不提案
    assert [c["id"] for c in wr.cards([_exp("E08", "not_supported", True), _exp("E02", "not_supported")], {}, {})] == ["revE08"]
    assert wr.cards([], {"p": 0.2, "diff": -0.3}, {"spearman": -0.05, "n": 300}) == []
    assert [c["id"] for c in wr.cards([], {"p": 0.01, "diff": -0.3, "recent_avg_r": -0.1, "older_avg_r": 0.2, "recent_n": 40, "older_n": 90},
                                      {"spearman": -0.2, "n": 300})] == ["drift", "score"]
    assert wr.cards([], {"p": 0.01, "diff": 0.3}, {}) == []                          # 變好不用提案


def test_recent_window_skips_days_not_fully_settled():
    rows = _rows(50, 0.2) + _rows(3, -1.0, start=51, final=0.34)                      # 最後 3 天只有先停損的定案
    p = wr.performance(rows)
    assert p["waiting_days"] == 3 and p["recent_n"] == 60 and p["recent_avg_r"] == pytest.approx(0.2, abs=1e-3)
    assert p["p"] is not None and abs(p["diff"]) < 1e-6
    q = wr.performance(_rows(30, 0.3) + _rows(20, -0.4, start=31))
    assert q["diff"] < 0 and q["p"] < 0.05
    e = wr.performance([])
    assert e["recent_avg_r"] is None and e["p"] is None and e["recent_n"] == 0


def _patch(monkeypatch, exps, factors=("a",)):
    import learning
    monkeypatch.setattr(wr, "_experiments", lambda: exps)
    monkeypatch.setattr(learning, "_rows", lambda: [])
    monkeypatch.setattr(learning, "score_calibration", lambda: {"ok": True, "buy": {"n": 5, "note": "樣本不足"}})
    monkeypatch.setattr(learning, "factor_ic_report", lambda: {"ok": True, "daily": {"research": {"buy": {"factors": [
        {"factor": f, "icir": 0.5, "n_days": 30, "significant": True, "derived": False} for f in factors]}}}})


def test_run_once_per_week_and_compare_with_last_week(mem, monkeypatch):
    w1, w2 = datetime(2026, 12, 26, 10, 18, tzinfo=wr.TPE), datetime(2027, 1, 2, 10, 18, tzinfo=wr.TPE)
    _patch(monkeypatch, [_exp("E01", "insufficient")])
    r = wr.run(w1)
    assert r["changes"] == [] and r["prev_week"] is None and r["again"] is False
    assert wr.run(w1) is None                                                          # 週日那次：已完成就不重算
    _patch(monkeypatch, [_exp("E01", "supported")], ("a", "b"))
    r = wr.run(w2)
    assert r["changes"] == ["E01 測試E01：樣本不足 → 支持", "因子 b 變成穩定"]
    s = wr.snapshot()
    assert s["latest"]["week"] == "2026-W53" and len(s["history"]) == 1
    assert "1 張提案卡" in wr.message(r) and "不會自動套用" in wr.message(r)


def test_partial_failure_is_shown_and_retried(mem, monkeypatch):
    now = datetime(2026, 12, 26, 10, 18, tzinfo=wr.TPE)
    _patch(monkeypatch, [_exp("E01", "insufficient")])
    import learning
    monkeypatch.setattr(learning, "factor_ic_report", lambda: {"ok": False, "error": "x"})
    r = wr.run(now)
    assert r["failed"] == ["因子"] and r["factors"] is None and "本週未完成計算：因子" in wr.message(r)
    _patch(monkeypatch, [_exp("E01", "insufficient")])
    r = wr.run(now)
    assert r["failed"] == [] and r["again"] is True and len(mem.get_meta(wr.KEY)) == 1


def test_all_failed_does_not_overwrite(mem, monkeypatch):
    mem.set_meta(wr.KEY, [{"week": "2026-W01", "at": "x", "cards": [], "changes": []}])
    import learning
    bad = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("db"))
    monkeypatch.setattr(wr, "_experiments", bad)
    import quarter_card
    monkeypatch.setattr(quarter_card, "build", bad)
    for f in ("_rows", "score_calibration", "factor_ic_report"):
        monkeypatch.setattr(learning, f, bad)
    with pytest.raises(RuntimeError):
        wr.run(datetime(2026, 12, 26, tzinfo=wr.TPE))
    assert len(mem.get_meta(wr.KEY)) == 1


def test_decide_only_records(mem, monkeypatch):
    import strategy_version
    before = strategy_version.config_hash() if callable(getattr(strategy_version, "config_hash", None)) else None
    _patch(monkeypatch, [_exp("E01", "supported")])
    wr.run(datetime(2026, 12, 26, tzinfo=wr.TPE))
    assert wr.decide("expE01", "approved")["status_zh"] == "同意研究"
    assert wr.snapshot()["latest"]["cards"][0]["status"] == "approved"
    for a in (("expE99", "approved"), ("expE01", "apply")):
        with pytest.raises(ValueError):
            wr.decide(*a)
    if before is not None:
        assert strategy_version.config_hash() == before
    src = open(wr.__file__, encoding="utf-8").read()
    assert "import config" not in src and "strategy_version" not in src                # 不碰策略設定


def test_endpoints_owner_only():
    import app
    c = app.app.test_client()
    import members
    if members.enabled():
        assert c.get("/api/learning/weekly").status_code in (401, 403)
    assert c.post("/api/learning/weekly/decide", json={"id": "x", "status": "approved"}).status_code == 403     # 沒帶 X-TS


def test_experiment_rows_use_the_real_report_shape(monkeypatch):
    import experiments
    monkeypatch.setattr(experiments, "_load_rows", lambda: [])
    ex = wr._experiments()
    assert len(ex) == len(experiments.REGISTRY) + len(experiments.BLOCKED_REGISTRY) + len(experiments.ALT_EXIT_REGISTRY) + 5       # E12～E16
    assert all(e["verdict"] in wr.VERDICT_ZH and e["need_n"] and e["need_days"] for e in ex)
    assert [e["id"] for e in ex if e["adopted"]] == ["E08"] and wr.cards(ex, {}, {}) == []
