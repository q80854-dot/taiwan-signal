"""12/27 備援事後對帳：只讀已存的官方檔、只比對不改寫；沒有官方檔不說成一致。"""
import json
from datetime import datetime, timedelta, timezone

import pytest

import fallback_recon as fr
from tests.test_weekly_review_1227 import _S

TPE = timezone(timedelta(hours=8))
NOW = datetime(2026, 12, 29, 7, 27, tzinfo=TPE)
BFI = {"stat": "OK", "date": "20261228", "fields": ["單位名稱", "買進金額", "賣出金額", "買賣差額"], "data": [
    ["自營商(自行買賣)", "10", "5", "5,000"], ["自營商(避險)", "1", "2", "-1,000"], ["投信", "9", "1", "8,000"],
    ["外資及陸資(不含外資自營商)", "100", "1", "9,900,000"], ["外資自營商", "0", "0", "0"], ["合計", "1", "1", "9,912,000"]]}


@pytest.fixture
def mem(monkeypatch):
    import state_store
    st = _S()
    monkeypatch.setattr(state_store, "store", st)
    monkeypatch.setattr(fr, "bars", lambda now=None: [])
    return st


def _raw(monkeypatch, files):
    monkeypatch.setattr(fr, "_raw", lambda ds, d: files.get((ds, d)))


def test_note_keeps_one_row_per_day_and_never_raises(mem, monkeypatch):
    assert fr.note("foreign", "20261228", {"foreign": 5, "trust": None, "dealer": float("nan")})
    assert mem.meta[fr.KEY][0]["values"] == {"foreign": 5.0} and mem.meta[fr.KEY][0]["date"] == "2026-12-28"
    assert not fr.note("foreign", "2026-12-28", {"foreign": 5})          # 沒變就不重寫
    assert fr.note("foreign", "2026-12-28", {"foreign": 6}) and len(mem.meta[fr.KEY]) == 1
    assert not fr.note("foreign", "bad", {"foreign": 1}) and not fr.note("foreign", "20261228", {})
    monkeypatch.setattr(type(mem), "read_meta", lambda s, k: ("error", None))
    assert not fr.note("margin", "20261228", {"today": 1}) and len(mem.meta[fr.KEY]) == 1    # 讀不到就不覆蓋舊紀錄


def test_match_mismatch_and_waiting(mem, monkeypatch):
    fr.note("foreign", "20261228", {"foreign": 9900000, "trust": 8000, "dealer": 4000, "total": 9912000})
    _raw(monkeypatch, {})
    assert fr.run(NOW)["checked"] == 0 and mem.meta[fr.KEY][0]["status"] == "wait"
    _raw(monkeypatch, {("inst_amount", "2026-12-28"): json.dumps(BFI, ensure_ascii=False).encode()})
    r = fr.run(NOW)
    assert r["checked"] == 1 and r["fails"] == [] and mem.meta[fr.KEY][0]["status"] == "pass"
    fr.note("foreign", "20261228", {"foreign": 9900000, "trust": -8000})
    r = fr.run(NOW)
    assert len(r["fails"]) == 1 and "投信 備援 -8,000／官方 8,000元" in r["fails"][0]
    assert fr.run(NOW)["fails"] == r["fails"]                             # 還沒送出去：下次再送，不漏報
    fr.mark_told(r["keys"])
    assert fr.run(NOW)["fails"] == []                                     # 送出後只通知一次
    assert mem.meta[fr.KEY][0]["values"]["trust"] == -8000               # 不改寫備援的數字


def test_wrong_day_file_is_not_used(mem, monkeypatch):
    fr.note("foreign", "20261225", {"foreign": 9900000})
    _raw(monkeypatch, {("inst_amount", "2026-12-25"): json.dumps(BFI, ensure_ascii=False).encode()})
    assert fr.run(NOW)["checked"] == 0


def test_expires_as_no_official_not_pass(mem, monkeypatch):
    fr.note("margin", "20261201", {"today": 1})
    _raw(monkeypatch, {})
    fr.run(NOW)
    assert mem.meta[fr.KEY][0]["status"] == "no_official"
    assert fr.compare({"a": 1}, {"b": 1})["status"] == "none"


def test_bar_compare():
    b = {"open": 10, "high": 11, "low": 9.5, "close": 10.5, "volume": 1234}
    r = {"OpeningPrice": "10.0000", "HighestPrice": "11.0000", "LowestPrice": "9.5000", "ClosingPrice": "10.5000", "TradeVolume": "1234567"}
    assert fr._bar_diffs(b, r, fr._Q["tse_quote"]) == []
    assert [x["k"] for x in fr._bar_diffs(dict(b, close=10.4, volume=1300), r, fr._Q["tse_quote"])] == ["close", "volume"]
    assert fr._bar_diffs(b, dict(r, OpeningPrice="--"), fr._Q["tse_quote"]) is None      # 官方沒有成交價＝不能比


def test_bars_reads_only_finmind_rows(monkeypatch):
    from state_store import store as st
    now = datetime(2031, 1, 3, 7, 27, tzinfo=TPE)                       # 用遠期日期，不和其他測試的資料混在一起
    mk = lambda **k: dict({"date": "2031-01-02", "open": 10, "high": 11, "low": 9.5, "close": 10.5, "volume": 1000, "is_final": 1}, **k)
    st.upsert_ohlcv_bars("2330.TW", "daily", [mk(source="finmind")])
    st.upsert_ohlcv_bars("6488.TWO", "daily", [mk(source="finmind", close=12)])
    st.upsert_ohlcv_bars("2317.TW", "daily", [mk(source="mis")])
    st.upsert_ohlcv_bars("9999.TW", "daily", [mk(source="finmind")])
    q = {"tse_quote": {"2330": {"OpeningPrice": "10", "HighestPrice": "11", "LowestPrice": "9.5", "ClosingPrice": "10.5", "TradeVolume": "1000000"}},
         "otc_quote": {"6488": {"Open": "10", "High": "11", "Low": "9.5", "Close": "10.5", "TradingShares": "1000000"}}}
    monkeypatch.setattr(fr, "_rows", lambda ds, d: q.get(ds, {}) if d == "2031-01-02" else {})
    try:
        x = fr.bars(now)[0]
    finally:
        with st._conn() as c:
            c.execute("DELETE FROM ohlcv_bars WHERE bar_date='2031-01-02'")
    assert (x["n"], x["same"], x["diff"], x["wait"]) == (3, 1, 1, 1) and x["bad"][0]["code"] == "6488"


def test_snapshot_error_is_visible(mem, monkeypatch):
    assert fr.snapshot() == {"items": [], "bars": [], "bars_at": None}
    monkeypatch.setattr(type(mem), "read_meta", lambda s, k: ("error", None))
    assert fr.snapshot() == {"error": True}


def _job(monkeypatch, n, ok):
    import scheduled_jobs as sj
    sent, told = [], []
    r = {"checked": n, "bars": [], "keys": [f"bar:2026-12-28:{1000 + i}" for i in range(n)], "fails": [f"日 K {1000 + i} 2026-12-28：x" for i in range(n)]}
    monkeypatch.setattr(fr, "run", lambda: r)
    monkeypatch.setattr(fr, "mark_told", told.append)
    monkeypatch.setattr(sj, "_notify_owner", lambda m, *a, **k: sent.append(m) or ok)
    sj.job_fallback_recon()
    return sent[0], told, r


def test_job_marks_only_after_delivery_and_lists_every_code(monkeypatch):
    msg, told, r = _job(monkeypatch, 12, True)
    assert told == [r["keys"]] and all(str(1000 + i) in msg for i in range(12)) and "另外 4 筆" in msg
    _, told, _ = _job(monkeypatch, 2, False)
    assert told == []
