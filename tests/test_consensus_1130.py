"""2026-11-30 5 次掃描「08:20 綜合定案」（docs/design/SESSION_CONSENSUS_0820_1130.md）。

以真實掃描主流程依序跑 16:30 → 18:30 → 22:00 → 06:00 → 08:20（資料來源、推播換成假的）：
- 16:30／18:30／22:00／06:00 不推正式訊號，只產生觀察名單（22:00 推一則觀察名單、16:30 每日報告附觀察名單）；
- 08:20 依穩健分數（t 單尾 90% 信賴下界）排序、至少 3 次合格、08:20 仍合格、報酬相關 > 0.7 去除；
- 每檔計算過程寫入 session_consensus；08:20 沒完成時 08:55 以已存候選備援定案。
"""
import math
import random
import zlib

import pytest

import consensus
import scanner as scanner_mod
from scanner import TWScanEngine
from tests.test_scan_5x_1129 import env, _sig, _tk, _TARGET, _PFX   # noqa: F401（env 為 fixture）

SCORES = {  # 各次掃描的分數；None＝那次不合格（沒成為候選）
    "A": [85, 85, 85, 85, 85],
    "B": [90, None, None, None, None],          # 只出現 1 次 → 出現次數不足
    "C": [80, 82, 81, 80, 81],                  # 穩定
    "D": [92, 78, 95, 77, 90],                  # 平均高但忽高忽低 → 穩健分數被壓低
    "E": [84, 84, 84, 84, 84],
    "F": [86, 86, 86, 86, 86],                  # 與 A 報酬高度相關
    "G": [88, 88, 88, 88, None],                # 08:20 不合格
}
SLOTS = [("close", "1630"), ("addon", "1830"), ("addon", "2200"), ("addon", "0600"), ("addon", "0820")]


def _fake_returns(tickers, lookback):
    rng = random.Random(7)
    base = {f"2026-09-{d:02d}": rng.gauss(0, 0.02) for d in range(1, 31)}
    base.update({f"2026-10-{d:02d}": rng.gauss(0, 0.02) for d in range(1, 31)})
    out = {}
    for tk in tickers or []:
        if tk in (_tk("A"), _tk("F")):
            out[tk] = {k: v + (0.0005 if tk == _tk("F") else 0) for k, v in base.items()}
        else:
            r = random.Random(zlib.crc32(tk.encode()))   # 固定種子：hash() 每個程序隨機，曾讓兩檔報酬相同而被相關性去除（CI 偶發失敗）
            out[tk] = {k: r.gauss(0, 0.02) for k in base}
    return out


@pytest.fixture()
def cons(env, monkeypatch):
    import config
    from state_store import store
    monkeypatch.setitem(config.SESSION_CONSENSUS, "enabled", True)
    import stock_universe
    monkeypatch.setattr(stock_universe, "get_scan_batches", lambda batch_size=50: [[_tk(c) for c in "ABCDEFG"]])
    eng = env["eng"]

    def _far(sigs, mo, act=None, pos=None):
        eng._sel_begin(sigs)
        keep = [s for s in sigs if s["ticker"] not in (act or set())]
        eng._sel_mark(keep, "active_dup")
        return sorted(keep, key=lambda x: -x["score"])
    monkeypatch.setattr(eng, "_filter_and_rank", _far)
    monkeypatch.setattr(TWScanEngine, "_returns_for", staticmethod(_fake_returns))
    stats_seen = []
    monkeypatch.setattr(eng, "_push_signals", lambda sigs, mo, st: (env["reports"].append([s["ticker"] for s in sigs]),
                                                                     stats_seen.append(st)))
    import shadow
    shadow.ensure_table()                  # 單獨或分批執行時表還沒建（12/26：原本要靠前面的測試先建好）
    with store._conn() as conn:
        conn.execute("DELETE FROM shadow_selection WHERE ticker LIKE ?", (_PFX + "%",))
    consensus.ensure_table()
    with store._conn() as conn:
        conn.execute("DELETE FROM session_consensus WHERE target_session=?", (_TARGET,))
    env["stats"] = stats_seen
    yield env
    with store._conn() as conn:
        conn.execute("DELETE FROM shadow_selection WHERE ticker LIKE ?", (_PFX + "%",))
        conn.execute("DELETE FROM session_consensus WHERE target_session=?", (_TARGET,))


def _run(env, i):
    mode, slot = SLOTS[i]
    env["plan"].clear()
    for c, sc in SCORES.items():
        if sc[i] is not None:
            env["plan"][_tk(c)] = _sig(c, sc[i])
    if mode == "close":
        env["eng"].run_daily_scan()
    else:
        env["eng"].run_daily_scan(mode="addon", slot=slot)


def test_five_scans_consensus_end_to_end(cons):
    from state_store import store
    for i in range(4):
        _run(cons, i)
    assert cons["pushed"] == [] and cons["reports"] == [[]]                         # 16:30～06:00 沒有正式訊號
    assert "明日觀察名單" in cons["stats"][0].get("preview_text", "")                  # 16:30 報告附觀察名單
    assert sum("明日觀察名單" in m for m in cons["alerts"]) == 1                       # 只在 22:00 推一則
    assert store.get_meta(f"session_cands:{_TARGET}:0600")["signals"]               # 備援用候選已存
    _run(cons, 4)                                                                    # 08:20 定案
    # 期望：F(86) 入選；A 與 F 相關 >0.7 被去除；E(84)；D 穩健分數 ≈ 86.4 − 1.533×3.71 ≈ 80.7；C ≈ 80.2；上限 4 檔
    assert cons["pushed"] == [_tk("F"), _tk("E"), _tk("D"), _tk("C")]
    sig_d = next(s for s in cons["eng"].signals_today if s["ticker"] == _tk("D"))
    c = sig_d["consensus"]
    assert c["k"] == 5 and c["m"] == 5
    sd = math.sqrt(sum((x - 86.4) ** 2 for x in SCORES["D"]) / 4)
    assert abs(c["lcb"] - (86.4 - 1.533 * sd / math.sqrt(5))) < 0.01                 # t(0.90, 4)=1.533
    assert "綜合定案" in sig_d["reason_full"] and "穩健分數" in sig_d["reason_full"]
    assert any("綜合定案" in m and "Kendall W" in m for m in cons["alerts"])
    with store._conn() as conn:
        rows = {r["ticker"]: dict(r) for r in conn.execute(
            "SELECT * FROM session_consensus WHERE target_session=?", (_TARGET,)).fetchall()}
    assert rows[_tk("A")]["reason"] == "corr_high" and rows[_tk("A")]["max_corr_with"] == _tk("F")
    assert rows[_tk("B")]["reason"] == "final_not_qualified" and rows[_tk("G")]["reason"] == "final_not_qualified"
    assert rows[_tk("F")]["sent"] == 1 and rows[_tk("A")]["sent"] == 0
    assert "__summary__" in rows and store.get_meta(f"consensus_done:{_TARGET}")["sent"] == cons["pushed"]


def test_too_few_scans_when_only_two_done(cons):
    _run(cons, 3)                                                                    # 只有 06:00
    cons["eng"].run_daily_scan(mode="addon", slot="0820")
    assert cons["pushed"] == []                                                      # 出現 2 次 < 3 → 不推


def test_fallback_uses_stored_0600_candidates(cons, monkeypatch):
    for i in range(4):
        _run(cons, i)
    eng = cons["eng"]
    r = eng.run_consensus_fallback()
    assert r["ok"] and r["source"] == "0600" and r["sent"] >= 1
    assert any("備援定案" in m for m in cons["alerts"])
    assert eng.run_consensus_fallback() is None                                      # 已定案不重做


def test_fallback_without_candidates_alerts_and_sends_nothing(cons):
    r = cons["eng"].run_consensus_fallback()
    assert r == {"ok": False, "reason": "no_candidates"} and cons["pushed"] == []
    assert any("沒有可用的觀察名單" in m for m in cons["alerts"])


def test_consensus_math_reference_values():
    assert consensus.t_quantile(0.90, 4) == 1.533 and consensus.t_quantile(0.95, 1) == 6.314
    assert consensus.kendall_w([[1, 2, 3, 4]] * 3) == 1.0
    assert consensus.kendall_w([[1, 2, 3, 4], [4, 3, 2, 1]]) == 0.0
    assert consensus.effective_n(4, 0.5) == 1.6 and consensus.effective_n(4, 0.0) == 4.0
    assert abs(consensus.spearman([1, 2, 3, 4], [4, 3, 2, 1]) + 1) < 1e-9
    st = consensus.ticker_stats([80, 82, 81], [1, 2, 3])
    assert st["sd"] == 1.0 and st["slope"] == 0.5 and abs(st["lcb"] - (81 - 1.886 * 1 / math.sqrt(3))) < 0.001



def test_fallback_counts_only_real_scans(cons, monkeypatch):
    """STRAT-1203-FALLBACK（使用者 12/03 核准）：備援沒有真的 08:20 掃描，不能把 06:00 名單再算成一次 08:20。"""
    for i in range(4):
        _run(cons, i)
    seen = {}
    real = consensus.decide

    def _spy(slot_rows, slots_done, *a, **k):
        seen["done"], seen["rows"] = list(slots_done), set(slot_rows)
        return real(slot_rows, slots_done, *a, **k)
    monkeypatch.setattr(consensus, "decide", _spy)
    r = cons["eng"].run_consensus_fallback()
    assert r["ok"] and "0820" not in seen["done"] and "0820" not in seen["rows"]
    assert len(seen["done"]) == 4 and seen["done"][-1] == "0600"
    assert getattr(cons["eng"], "_fallback_src", None) is None


def test_fallback_drops_longs_when_macro_data_missing(cons, monkeypatch):
    """12/06 W08：備援名單來自較早場次，08:55 重驗時大盤／VIX 缺失 → 排除做多候選並通知站主。"""
    import data_fetcher
    for i in range(4):
        _run(cons, i)
    _orig = data_fetcher.fetch_market_overview
    monkeypatch.setattr(data_fetcher, "fetch_market_overview",
                        lambda: dict(_orig(), index={"twii": {"chg": 0.3, "source": "t"}, "vix": {}}))
    r = cons["eng"].run_consensus_fallback()
    assert all(s.get("direction") != "buy" for rep in cons["pushed"] for s in (rep if isinstance(rep, list) else []))
    assert any("排除" in m and "做多" in m for m in cons["alerts"])


# ── 12/26 S04：08:55 備援的停發原因不記成正常零檔（清單的兩個重現案例＋對照）──
def _final_row():
    import jobrun
    return jobrun.rows(jobrun._now().strftime("%Y-%m-%d"), ensure=False).get("final") or {}


def _clear_final():
    import jobrun
    from state_store import store
    jobrun.ensure_table()
    with store._conn() as conn:
        conn.execute("DELETE FROM job_runs WHERE job='final'")


@pytest.mark.parametrize("case,want", [("normal", "ok"), ("risk", "blocked"), ("market", "blocked"), ("session", "blocked"), ("fuse", "zero")])
def test_fallback_records_why_nothing_was_sent(cons, monkeypatch, case, want):
    import data_fetcher
    from state_store import store
    for i in range(4):
        _run(cons, i)
    _clear_final()
    orig = data_fetcher.fetch_market_overview
    if case == "risk":
        monkeypatch.setattr(cons["eng"], "_cash_risk_fit", lambda a, b: ([], "既有部位缺停損風險金額"))
    if case == "market":
        monkeypatch.setattr(data_fetcher, "fetch_market_overview", lambda: dict(orig(), index={}))
    if case == "fuse":
        monkeypatch.setattr(data_fetcher, "fetch_market_overview",
                            lambda: dict(orig(), index={"twii": {"chg": -9.0, "source": "t"}, "vix": {"price": 15, "source": "t"}}))
    if case == "session":
        real = store.read_meta
        monkeypatch.setattr(store, "read_meta", lambda k: ("error", None) if k.startswith("session_sent:") else real(k))
    r = cons["eng"].run_consensus_fallback()
    row = _final_row()
    assert (r["sent"] > 0) == (case == "normal")
    assert row["result"] == want
    if want == "blocked":
        assert row["first_ok_at"] is None                    # 定案成功率不會把它算成準時成功
    if case != "normal":
        assert {"risk": "risk_check_error", "market": "market_data", "session": "session_state_read_error",
                "fuse": "market_stop_buy"}[case] in row["reason"]
    _clear_final()
