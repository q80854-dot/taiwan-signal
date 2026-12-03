"""2026-12-03 Codex 審查：MIS 盤後定案日 K（meta day_bars_mis）。
- 成交量缺（None）的列不存、不補 0；get_official_bar 也不把缺量的列當成零成交；
- 同一交易日與既有存檔逐列合併（後抓的批次較少時，先前抓到的股票不會消失）；前一交易日的存檔不併；
- 舊列合理、新列不合理（低 ≤ 開／收 ≤ 高 不成立）時保留舊列；
- 本輪合理列數須同時達 n_ok 與 n_req 的 80% 才寫；
- 讀—併—寫在 store.update_meta_atomic 內完成（兩個工作同時跑也不會互相蓋掉）。
只影響資料存檔，不影響策略、評分與掃描池。"""
import threading
import time
from datetime import datetime

import pytest

import realtime as rt

T = "2026-12-03"
PREV = "2026-12-02"


def _ts(d, hm):
    return datetime.fromisoformat(f"{d}T{hm}:00+08:00").timestamp()


def _q(o=10, h=12, l=9, c=11, v=100, date=T):
    """MIS 精簡報價列：[成交價, 昨收, 張數, 時間, 日期, 漲停, 跌停, 開, 高, 低]。"""
    return [c, 10, v, "13:30:00", date, None, None, o, h, l]


@pytest.fixture
def store():
    from state_store import store as s
    with s._conn() as conn:
        conn.execute("DELETE FROM meta WHERE key=?", ("day_bars_mis",))
    yield s
    with s._conn() as conn:
        conn.execute("DELETE FROM meta WHERE key=?", ("day_bars_mis",))


def _take(monkeypatch, quotes, n_req=None, codes=None, hm="13:35"):
    import app as A
    import stock_universe as su
    codes = codes or sorted(quotes)
    snap = {"at": _ts(T, hm), "n_ok": len(quotes), "n_req": n_req if n_req is not None else len(codes),
            "quotes": quotes, "secs": 1, "indices": {}, "coverage": 1.0, "completeness": 1.0,
            "breadth": {"up": 0, "down": 0, "flat": 0, "no_trade": 0}}
    monkeypatch.setattr(su, "build_full_universe", lambda *a, **k: [{"code": c} for c in codes])
    monkeypatch.setattr(rt, "snapshot", lambda uni: dict(snap))
    monkeypatch.setattr(rt, "quality_check", lambda *a, **k: {})
    monkeypatch.setattr(rt, "now_tpe", lambda: datetime.fromtimestamp(_ts(T, hm), rt.TZ))
    A._take_snapshot(save_live=False, save_bars=True)


def _bars(store):
    return (store.get_meta("day_bars_mis") or {}).get("bars")


def test_missing_volume_row_skipped_not_zero(monkeypatch, store):
    quotes = {f"{i:04d}": _q() for i in range(9)}
    quotes["NOVOL"] = _q(v=None)
    _take(monkeypatch, quotes)                        # 9／10 = 90%，過門檻
    b = _bars(store)
    assert "NOVOL" not in b and len(b) == 9
    assert all(r[4] == 100 for r in b.values())


def test_official_bar_ignores_mis_row_without_volume(monkeypatch):
    import stock_universe as su
    monkeypatch.setattr(su, "_official_index", lambda: {})
    monkeypatch.setattr(su, "_mis_final_bars", lambda: {"date": T, "bars": {"A": [10, 12, 9, 11, None],
                                                                            "B": [10, 12, 9, 11, 0]}})
    assert su.get_official_bar("A") is None                       # 缺量：不捏造 0
    assert su.get_official_bar("B")["volume"] == 0                # 來源明確的 0 照實


def test_same_day_union_keeps_earlier_stocks(monkeypatch, store):
    first = {f"{i:04d}": _q(v=i + 1) for i in range(10)}
    _take(monkeypatch, first, hm="13:35")
    codes = sorted(first)
    second = {c: _q(c=11.5, h=12, v=999) for c in codes[:8]}     # 13:40 限流：只回 8 檔（剛好 80%）
    _take(monkeypatch, second, n_req=10, codes=codes, hm="13:40")
    d = store.get_meta("day_bars_mis")
    assert d["date"] == T and d["n"] == 10 and len(d["bars"]) == 10
    assert all(d["bars"][c][3] == 11.5 and d["bars"][c][4] == 999 for c in codes[:8])   # 新列優先
    assert d["bars"][codes[8]][4] == 9 and d["bars"][codes[9]][4] == 10                 # 先前的保留
    assert d["at"] == _ts(T, "13:40")


def test_prior_day_bars_not_merged(monkeypatch, store):
    store.set_meta("day_bars_mis", {"date": PREV, "at": _ts(PREV, "13:35"), "n": 2,
                                    "bars": {"OLD1": [10, 12, 9, 11, 5], "OLD2": [10, 12, 9, 11, 6]}})
    _take(monkeypatch, {f"{i:04d}": _q() for i in range(5)})
    d = store.get_meta("day_bars_mis")
    assert d["date"] == T and d["n"] == 5 and "OLD1" not in d["bars"] and "OLD2" not in d["bars"]


def test_invalid_new_row_does_not_replace_valid_old(monkeypatch, store):
    codes = [f"{i:04d}" for i in range(10)]
    store.set_meta("day_bars_mis", {"date": T, "at": _ts(T, "13:35"), "n": 2,
                                    "bars": {"0000": [10, 12, 9, 11, 50],
                                             "BAD": [10, 9, 12, 11, 5],         # 舊列本身不合理（高 < 低）：丟掉
                                             "NOV": [10, 12, 9, 11, None]}})    # 舊列缺量：丟掉
    new = {c: _q() for c in codes}
    new["0000"] = _q(o=13, h=12, l=9, c=11, v=77)                              # 開 > 高：不合理
    _take(monkeypatch, new, codes=codes)                                       # 合理 9／10，過門檻
    b = _bars(store)
    assert b["0000"] == [10, 12, 9, 11, 50]
    assert "BAD" not in b and "NOV" not in b
    assert len(b) == 10


@pytest.mark.parametrize("n_valid,n_ok,n_req,ok", [
    (8, 10, 10, True),          # 剛好 80%
    (7, 10, 10, False),         # 未達 n_ok 的 80%
    (8, 8, 11, False),          # 達 n_ok（100%）但未達 n_req 的 80%（8／11 < 80%）
    (8, 9, 10, True),
    (79, 100, 99, False),       # 79／100 < 80%：不可四捨五入放行
])
def test_eighty_percent_gate(monkeypatch, store, n_valid, n_ok, n_req, ok):
    codes = [f"{i:04d}" for i in range(max(n_ok, n_req))]
    quotes = {c: (_q() if i < n_valid else _q(v=None)) for i, c in enumerate(codes[:n_ok])}
    _take(monkeypatch, quotes, n_req=n_req, codes=codes[:n_req] if n_req >= n_ok else codes)
    d = store.get_meta("day_bars_mis")
    if ok:
        assert d and len(d["bars"]) == n_valid
    else:
        assert d is None


def test_gate_failure_keeps_existing_same_day(monkeypatch, store):
    codes = [f"{i:04d}" for i in range(10)]
    _take(monkeypatch, {c: _q() for c in codes}, hm="13:35")
    _take(monkeypatch, {c: _q(v=1) for c in codes[:3]}, n_req=10, codes=codes, hm="13:40")   # 3／10：不寫
    d = store.get_meta("day_bars_mis")
    assert d["n"] == 10 and all(r[4] == 100 for r in d["bars"].values())


def test_no_bars_saved_before_1333(monkeypatch, store):
    _take(monkeypatch, {f"{i:04d}": _q() for i in range(5)}, hm="13:30")
    assert store.get_meta("day_bars_mis") is None


def test_update_meta_atomic_serializes_concurrent_merges(store):
    """兩個工作同時讀—併—寫：沒有鎖時後寫者會蓋掉先寫者；有鎖時兩邊的股票都要留下。"""
    import app as A
    barrier = threading.Barrier(2)

    def run(code):
        barrier.wait()

        def fn(old):
            time.sleep(0.2)                               # 讀到舊值後拖一下，放大競態
            return A._merge_day_bars(old, {code: [10, 12, 9, 11, 1]}, T, 0)[0]
        store.update_meta_atomic("day_bars_mis", fn)
    th = [threading.Thread(target=run, args=(c,)) for c in ("A", "B")]
    [t.start() for t in th]
    [t.join() for t in th]
    assert set(_bars(store)) == {"A", "B"}


def test_update_meta_atomic_fn_none_or_error_does_not_write(store):
    store.set_meta("day_bars_mis", {"date": T, "bars": {"A": [10, 12, 9, 11, 1]}})
    assert store.update_meta_atomic("day_bars_mis", lambda old: None) is None

    def boom(old):
        raise RuntimeError("x")
    assert store.update_meta_atomic("day_bars_mis", boom) is None
    assert set(_bars(store)) == {"A"}


def test_config_hash_unchanged():
    import strategy_version
    assert strategy_version.config_hash()[:12] == "f233cd85a876"
