"""12/31 勝率診斷（站主專用）：四組比較、三段拆解、損平、停損結構、因子、依數字產生的結論。測試資料皆為虛構。"""
import datetime as dt
import logging
import random
import re

import pytest

import quant_stats as qs
import winrate_diag as W


def _days(n, start=dt.date(2026, 1, 5)):
    out = []
    while len(out) < n:
        if start.weekday() < 5:
            out.append(start.isoformat())
        start += dt.timedelta(1)
    return out


_id = [0]


def row(day, r, kind="candidate", sent=0, status="closed", hold=3, **kw):
    _id[0] += 1
    d = dict(id=_id[0], ticker=f"T{_id[0]}", bar_date=day, kind=kind, direction="buy", status=status, sent=sent, score=80,
             r_multiple=r if status == "closed" else None, result=("sl" if r < 0 else "tp1") if status == "closed" else None,
             champion_r=None, champion_status=None, champion_exit_date=None, bars_held=hold, mfe_r=0.6, mae_r=-1.0, entry=100.0,
             stop=95.0, tp1=107.5, gap_pct=0.0, exit_price=95.0 if r < 0 else 107.5, plan_fillable=None,
             f={"weekly_bias": "bullish"} if status == "closed" else {})
    d.update(kw)
    return d


def market(n_days, ctrl=0.0, screen=0.0, select=0.0, noise=0.3, seed=1, hold=3, sent_per_day=2):
    """已知答案的資料：對照平均 ctrl、候選＝對照＋screen、發出＝候選＋select。"""
    rng = random.Random(seed)
    out = []
    for d in _days(n_days):
        g = lambda m: m + rng.gauss(0, noise)
        out += [row(d, g(ctrl), kind="control", hold=hold) for _ in range(4)] + [row(d, g(ctrl), kind="matched", hold=hold)]
        out += [row(d, g(ctrl + screen), hold=hold, f={"weekly_bias": "bullish", "x": rng.random(), "entry_price": rng.random()})
                for _ in range(6)]
        out += [row(d, g(ctrl + screen + select), sent=1, hold=hold,
                    f={"weekly_bias": "bullish", "x": rng.random(), "entry_price": rng.random()}) for _ in range(sent_per_day)]
        out.append(row(d, g(ctrl), kind="rejected", hold=hold))
    return out


def texts(d, *levels):
    return [c["text"] for c in d["conclusions"] if not levels or c["level"] in levels]


def test_no_signals_says_so():
    d = W.build([row("2026-01-05", 1.0)])
    assert d["ok"] and len(d["conclusions"]) == 1 and d["conclusions"][0]["level"] == "wait" and d["groups"]["sent"]["n"] == 0
    assert W.build([])["data_through"] is None


def test_insufficient_days_gives_no_cause():
    d = W.build(market(20, ctrl=-0.5, select=-0.8))
    rd = d["readiness"]
    assert rd["enough"] is False and rd["short_days"] == rd["need_signal_days"] - 20 == 40 and rd["est_trading_days"] == 40
    assert "還差 40 天" in texts(d, "wait")[0]
    assert not texts(d, "bad", "good", "unclear")                              # 數字再難看也不說原因
    assert d["factors"]["enough"] is False and not any(x["passed"] for x in d["factors"]["items"])


@pytest.mark.parametrize("kw,part", [(dict(ctrl=-0.4), "market"), (dict(screen=-0.4), "screening"), (dict(select=-0.4), "selection")])
def test_attribution_finds_the_right_part(kw, part):
    d = W.build(market(80, **kw))
    a = d["attribution"]
    assert d["readiness"]["enough"] and a["n"] == 160
    assert abs(sum(a[k]["avg_r"] for k in W.PART_ZH) - a["total"]["avg_r"]) < 0.003
    assert abs(a[part]["avg_r"] + 0.4) < 0.1 and a[part]["ci95"][1] < 0
    bad = [t for t in texts(d, "bad") if "拖累" in t]
    assert len(bad) == 1 and W.PART_ZH[part] in bad[0]
    assert all(abs(a[k]["avg_r"]) < 0.1 for k in W.PART_ZH if k != part)


def test_noise_only_is_unclear():
    d = W.build(market(80, noise=1.0, seed=4))
    assert any("都包含 0" in t for t in texts(d, "unclear")) and not any("拖累" in t for t in texts(d))


def test_long_holding_raises_the_bar():
    a, b = W.build(market(70, ctrl=-0.4, hold=3)), W.build(market(70, ctrl=-0.4, hold=20))
    assert a["readiness"]["enough"] and not b["readiness"]["enough"]             # 同樣 70 天，持有越久獨立行情越少
    assert b["readiness"]["need_signal_days"] >= W.MIN_SEGMENTS * 19


def test_groups_are_same_day_and_follow_current_rule():
    d1, d2 = _days(2)
    rows = [row(d1, 1.0, sent=1), row(d1, -1.0), row(d1, -1.0, score=70), row(d1, -1.0, f={"weekly_bias": "neutral"}),
            row(d1, 0.5, kind="control"), row(d1, 0.7, kind="matched"), row(d1, -0.2, kind="rejected"),
            row(d1, 0, status="pending", sent=1), row(d1, 0, status="pending"),
            row(d2, 9.0), row(d2, 9.0, kind="control"),                         # 那天沒有發出訊號：不列入比較
            row(d1, -5.0, sent=1, direction="sell")]                             # 放空不看
    g = W.build(rows)["groups"]
    assert (g["sent"]["n"], g["pool"]["n"], g["control"]["n"], g["rejected"]["n"]) == (1, 1, 2, 1)
    assert g["sent"]["pending"] == 1 and g["pool"]["pending"] == 1 and g["control"]["avg_r"] == 0.6
    assert g["sent"]["win_rate"] == 100.0 and g["sent"]["win_rate_ci95"] == [None, None]


def test_breakeven_math():
    d = _days(1)[0]
    b = W.build([row(d, 2.0, sent=1)] + [row(d, -1.0, sent=1) for _ in range(3)])["breakeven"]
    assert (b["avg_win_r"], b["avg_loss_r"], b["need_win_rate"], b["actual_win_rate"], b["gap_pp"]) == (2.0, 1.0, 33.3, 25.0, -8.3)
    assert W.build([row(d, -1.0, sent=1)])["breakeven"]["need_win_rate"] is None    # 沒有賺的單：不硬算


def test_stop_split_adds_up_and_skips_mismatched_prices():
    d = _days(1)[0]
    ok = row(d, -1.55, sent=1, gap_pct=1.0, exit_price=94.0, mfe_r=1.2, bars_held=4)   # 買 101、停損 95、開低成交 94
    bad = row(d, -1.1, sent=1, exit_price=47.0, mfe_r=0.1, bars_held=2)                 # 還原基準不一致
    miss = row(d, -1.1, sent=1, exit_price=None, mfe_r=None, bars_held=9)
    s = W.build([ok, bad, miss, row(d, 1.0, sent=1)])["stops"]
    sp = s["loss_split"]
    assert (sp["n"], sp["n_price_basis_mismatch"], sp["n_missing_fields"]) == (1, 1, 1)
    assert (sp["entry_gap"], sp["through_stop"], sp["cost"]) == (-0.2, -0.2, -0.15)
    assert abs(sp["plan"] + sp["entry_gap"] + sp["through_stop"] + sp["cost"] - sp["total"]) < 1e-9
    assert s["share"] == 75.0 and s["reached_one_r"] == 50.0 and s["n_mfe"] == 2 and s["median_days"] == 4


def test_factor_section_needs_fdr_and_same_sign():
    rng = random.Random(5)
    rows = []
    for i, d in enumerate(_days(80)):
        for _ in range(8):
            good, flip, r = rng.gauss(0, 1), rng.gauss(0, 1), rng.gauss(0, 0.5)
            r += 0.6 * good + (0.6 if i < 45 else -0.6) * flip
            rows.append(row(d, r, hold=2, f={"weekly_bias": "bullish", "good": good, "flip": flip, "junk": rng.random(),
                                              "entry_price": good}))
    f = W._factors(rows)
    by = {x["factor"]: x for x in f["items"]}
    assert "entry_price" not in by and by["good"]["passed"] is True
    assert not by["junk"]["passed"]
    assert by["flip"]["first_half"] > 0 > by["flip"]["second_half"] and not by["flip"]["passed"]     # 後期反向：不算通過
    assert f["n_passed"] == sum(x["passed"] for x in f["items"])


def test_no_factor_passes_is_said_plainly():
    d = W.build(market(80))
    assert d["factors"]["n_tested"] >= 1 and d["factors"]["n_passed"] == 0
    assert any("沒有任何一個通過" in t for t in texts(d))


def test_log_line_has_numbers_only(caplog):
    rows = market(30)
    for r in rows:
        r["name"] = "測試股A"
    with caplog.at_level(logging.INFO, logger="winrate_diag"):
        W.build(rows)
    line = [r.getMessage() for r in caplog.records if r.getMessage().startswith("[WINRATE]")]
    assert len(line) == 1 and "\n" not in line[0]
    assert "測試股" not in line[0] and not re.search(r"\bT\d+\b|\.TW", line[0])
    for k in ("sent:", "pool:", "control:", "rejected:", "attr:", "be:", "stop:", "factor:", "enough=0"):
        assert k in line[0]


def test_reads_only_loaded_columns():
    """learning._LOAD_COLS 沒載入的欄位會悄悄變成空值，這裡確認用到的欄位都在。"""
    import learning
    loaded = {c.strip() for c in learning._LOAD_COLS.split("CASE")[0].split(",") if c.strip()} | {"f"}
    seen = set()

    class R(dict):
        def get(self, k, *a): seen.add(k); return super().get(k, *a)
        def __getitem__(self, k): seen.add(k); return super().__getitem__(k)
    W.build([R(r) for r in market(12)])
    assert seen <= loaded, seen - loaded


def test_endpoint_is_owner_only_and_backgrounded(monkeypatch):
    import app as A
    import req_budget
    import members
    with monkeypatch.context() as m:
        m.setattr(members, "viewer_is_owner", lambda: False)                    # 已登入的一般會員
        with A.app.test_request_context("/api/learning/winrate"):
            r = A.app.make_response(A.app.view_functions["api_learning_winrate"]())
        assert r.status_code == 403 and "groups" not in r.get_data(as_text=True)
    fn = A.app.view_functions["api_learning_winrate"]
    while hasattr(fn, "__wrapped__"):
        fn = fn.__wrapped__
    with A.app.test_request_context("/api/learning/winrate"):
        monkeypatch.setattr(W, "build", lambda: {"ok": True, "schema": W.SCHEMA})
        assert A.app.make_response(fn()).get_json()["schema"] == W.SCHEMA

        def pending(*a, **k):
            raise req_budget.Pending("x", 5.0)
        monkeypatch.setattr(A, "_bounded_payload", pending)
        r = A.app.make_response(fn())
        assert r.status_code == 503 and r.get_json()["code"] == "load_pending"


def test_daily_job_logs_after_settlement_only(monkeypatch):
    import learning
    for f in ("build_report", "score_calibration", "factor_ic_report"):
        monkeypatch.setattr(learning, f, lambda: {"ok": False})
    import scheduled_jobs as sj
    n = []
    monkeypatch.setattr(W, "build", lambda: n.append(1))
    sj.job_shadow_resolve("啟動補結算")
    assert n == []
    sj.job_shadow_resolve("盤後獨立結算")
    assert n == [1]


def test_card_is_stripped_for_members():
    import assets
    html = open("templates/dashboard.html", encoding="utf-8").read()
    assert "loadWinrate" in html and "ad-winrate" in html
    member = assets.strip_owner_only(html)
    assert "_wrHtml" not in member and "api/learning/winrate" not in member


def test_stat_version_is_reported():
    assert W.build(market(5))["stat_ver"] == qs.STAT_VERSION
