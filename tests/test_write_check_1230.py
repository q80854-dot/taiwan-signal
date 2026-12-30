"""12/30：資料寫入失敗要回報，引擎隔天複查有缺漏要通知站主一次。"""
import contextlib

import fund_score
import scheduled_jobs as sj
import source_watch
from engine import catalog, observe
from state_store import store

BAR = {"date": "2026-12-29", "open": 1, "high": 2, "low": 1, "close": 2, "volume": 3}


@contextlib.contextmanager
def _broken():
    raise RuntimeError("db down")
    yield


def test_writes_report_success_and_failure(monkeypatch):
    sent = []
    monkeypatch.setattr(source_watch, "_notify", lambda k, kind, text: sent.append((k, kind)) or True)
    source_watch._reset_for_tests()
    row = {"ticker": "9001", "period": "2026-11", "yoy_pct": 1.0, "mom_pct": 2.0, "market": "測試"}
    assert store.upsert_ohlcv_bars("9001.TW", "daily", []) is True
    assert store.upsert_ohlcv_bars("9001.TW", "daily", [BAR]) is True
    assert store.upsert_monthly_revenue_history([row]) is True
    with monkeypatch.context() as m:
        m.setattr(store, "_conn", _broken)
        assert store.upsert_monthly_revenue_history([row]) is False
        assert [store.upsert_ohlcv_bars("9001.TW", "daily", [BAR]) for _ in range(7)] == [False] * 7
    assert sent == [("db_bars", "bad")]                       # 連續失敗只通知一次
    assert store.upsert_ohlcv_bars("9001.TW", "daily", [BAR]) is True
    assert sent[-1] == ("db_bars", "ok")
    source_watch._reset_for_tests()


def test_revenue_history_is_written_again_after_a_failed_write(monkeypatch):
    period = "2031-05"
    rev = {"9001": {"period": "12005", "yoy_pct": 12.5, "mom_pct": 1.0, "source": "測試"}}
    calls = []
    real = store.upsert_monthly_revenue_history
    monkeypatch.setattr(store, "upsert_monthly_revenue_history", lambda rows: calls.append(1) or False)
    fund_score._persist_current_period(rev)
    assert calls and store.get_meta(f"rev_hist_sig_{period}", None) is None
    monkeypatch.setattr(store, "upsert_monthly_revenue_history", real)
    fund_score._persist_current_period(rev)                   # 內容完全相同，仍要補寫
    assert store.get_meta(f"rev_hist_sig_{period}", None)
    assert store.get_revenue_asof("9001", period)["yoy_pct"] == 12.5


def _res(*rows):
    return {"slot": catalog.SLOT_SETTLE, "day": "2026-12-29", "results": list(rows)}


def test_settle_problems_only_lists_new_gaps_and_days_never_obtained(monkeypatch):
    have = {"otc_quote": {"content_hash": "x"}, "margin_otc": {"content_hash": None}}
    monkeypatch.setattr(observe.store, "day", lambda k, d: have.get(k))
    out = observe.settle_problems(_res(
        {"dataset": "tse_quote", "status": "gaps", "missing": 0, "persistent": 1, "codes": ["9001"]},
        {"dataset": "inst_tse", "status": "gaps", "missing": 2, "persistent": 1, "codes": ["9002", "9003", "9004"]},
        {"dataset": "otc_quote", "status": "error"},
        {"dataset": "margin_otc", "status": "error"},
        {"dataset": "inst_otc", "status": "partial"},
        {"dataset": "margin_tse", "status": "complete"}))
    n = {k: catalog.DATASETS[k].name for k in catalog.DATASETS}
    assert out == [f"{n['inst_tse']}少 2 檔（9002、9003）", f"{n['margin_otc']}沒有取得", f"{n['inst_otc']}內容不完整"]
    assert observe.settle_problems({"slot": "0720", "skipped": "holiday", "results": []}) == []


def test_owner_is_told_only_after_the_settle_slot(monkeypatch):
    sent = []
    monkeypatch.setattr(sj, "_mem_hold", lambda *_: False)
    monkeypatch.setattr(sj, "_alert_once", lambda key, msg, *a, **k: sent.append((key, msg, k.get("private"))))
    monkeypatch.setattr(observe, "run_slot", lambda slot: _res({"dataset": "inst_tse", "status": "partial"}))
    sj.job_data_engine(catalog.SLOT_NIGHT)
    assert not [x for x in sent if x[0].startswith("engine_gap")]
    sj.job_data_engine(catalog.SLOT_SETTLE)
    key, msg, private = [x for x in sent if x[0].startswith("engine_gap")][0]
    assert key == "engine_gap_2026-12-29" and private and "內容不完整" in msg
