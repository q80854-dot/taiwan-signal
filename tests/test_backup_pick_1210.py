"""2026-12-10 盤中補位改善（站主 12/10 核准「按照你建議做法來做，除了永豐」）。

12/10 開盤實測（60 檔、每 15 秒）：鉅亨有時間的列延遲中位數 60 秒、最大 279 秒，且約三成時間比上一輪還早；
Yahoo 延遲中位數 1 秒。改為（Codex 審查後的設計）：
1. 鉅亨補到、但成交時間落後鉅亨抓取開始超過 60 秒的代號，補缺價做完後若還有時間，再問 Yahoo（不掃類股、最多 300 檔），
   取成交時間較新的一家；
2. 同一成交狀態（同秒、同累計張數）價格不同 → 那一檔兩邊都不收；這一段不參與來源降級；
3. 備援的成交時間不得早於這一檔當天已採用過的備援成交時間（MIS 的揭示時間不拿來比）。
"""
import realtime
import yahoo_quotes as yq
from tests.test_cnyes_backup_1208 import TODAY, _cq_row, _env, _mis, _uni

MIS_OK = [f"{2000 + i}" for i in range(12)]          # MIS 與鉅亨同秒一致 12 檔：可比足夠，不做抽樣核對
GAP = ["1101", "1102"]
CODES = MIS_OK + GAP


def _y(q, **kw):
    """把一筆鉅亨格式的列當成 Yahoo 回的列（欄位相同，換來源標示）。"""
    return dict(q, source="Yahoo 股市（備援）", volume_shares=1000, **kw)


def _env2(monkeypatch, cn_gap, yahoo, hm=11 * 60):
    mis = {c: _mis(c) for c in MIS_OK}
    cn = {c: _cq_row(c) for c in MIS_OK}
    cn.update(cn_gap)
    calls = []

    called = _env(monkeypatch, hm, mis, cn, yahoo)

    def _yf(want, today, **k):
        calls.append((sorted(want), k.get("sweep", True)))
        return dict(yahoo or {})
    monkeypatch.setattr(yq, "fetch_market", _yf)
    return called, calls


def test_pick_fresher_and_conflict_units():
    a = {"time": "10:59:00", "volume_lots": 100, "price": 10.0}
    assert realtime._pick_fresher(a, {"time": "10:59:50", "volume_lots": 90}) == "b"
    assert realtime._pick_fresher(a, {"time": "10:58:00", "volume_lots": 200}) == "a"
    assert realtime._pick_fresher(a, {"time": "10:59:00", "volume_lots": 120}) == "b"     # 同一秒：累計量較多＝較後面那筆
    assert realtime._pick_fresher(a, {"time": "10:59:00", "volume_lots": 100}) == "a"     # 完全相同：維持鉅亨
    assert realtime._pick_fresher({"time": None}, {"time": "10:59:00"}) == "b"
    assert realtime._pick_fresher({"time": "10:59:00"}, {"time": "bad"}) == "a"
    assert realtime._same_trade_conflict(a, dict(a, price=10.05))
    assert not realtime._same_trade_conflict(a, dict(a, price=10.05, volume_lots=101))   # 同秒不同筆：不算衝突
    assert not realtime._same_trade_conflict(a, dict(a, price=10.05, volume_lots=None))
    assert not realtime._same_trade_conflict(a, dict(a, time="10:59:01", price=10.05))


def test_yahoo_newer_replaces_lagging_cnyes(monkeypatch):
    cn_gap = {"1101": _cq_row("1101", t="10:58:00"), "1102": _cq_row("1102", t="10:59:40")}
    yh = {"1101": _y(_cq_row("1101", price=24.4, t="10:59:50")), "1102": _y(_cq_row("1102", price=24.3, t="10:59:59"))}
    _c, calls = _env2(monkeypatch, cn_gap, yh)
    snap = realtime.snapshot(_uni(CODES))
    assert calls == [(["1101"], False)]                             # 只問落後超過 60 秒的，且不掃類股
    assert set(snap["quotes_yahoo"]) == {"1101"} and snap["quotes_yahoo"]["1101"][0] == 24.4
    assert set(snap["quotes_cnyes"]) == {"1102"}
    bc = snap["backup_check"]
    assert bc["pick"] == {"asked": 1, "got": 2, "yahoo_newer": 1, "conflict": 0, "yahoo_newer_final": 1}   # 沒要求的 1102 不採用
    assert bc["cnyes"]["used"] == 1
    assert not realtime._demoted("cnyes") and not realtime._demoted("yahoo")


def test_older_yahoo_keeps_cnyes(monkeypatch):
    cn_gap = {"1101": _cq_row("1101", t="10:58:00")}
    yh = {"1101": _y(_cq_row("1101", price=24.4, t="10:57:00"))}
    _env2(monkeypatch, cn_gap, yh)
    snap = realtime.snapshot(_uni(CODES))
    assert set(snap["quotes_cnyes"]) == {"1101"} and snap["quotes_yahoo"] == {}
    assert snap["backup_check"]["pick"]["yahoo_newer"] == 0


def test_same_trade_conflict_drops_both_without_demoting(monkeypatch):
    cn_gap = {"1101": _cq_row("1101", t="10:58:00"), "1102": _cq_row("1102", t="10:58:00")}
    yh = {"1101": _y(_cq_row("1101", price=24.4, t="10:58:00")),   # 同秒、同量、價格不同：不知道誰對
          "1102": _y(_cq_row("1102", t="10:58:00"))}               # 完全一致：維持鉅亨
    _env2(monkeypatch, cn_gap, yh)
    snap = realtime.snapshot(_uni(CODES))
    assert "1101" not in snap["quotes_cnyes"] and "1101" not in snap["quotes_yahoo"]
    assert "1102" in snap["quotes_cnyes"]
    assert snap["backup_check"]["pick"]["conflict"] == 1
    assert not realtime._demoted("cnyes") and not realtime._demoted("yahoo")


def test_flag_off_skips_second_yahoo_call(monkeypatch):
    monkeypatch.setenv("BACKUP_FRESH_PICK", "0")
    cn_gap = {"1101": _cq_row("1101", t="10:58:00"), "1102": _cq_row("1102", t="10:58:00")}
    _c, calls = _env2(monkeypatch, cn_gap, {"1101": _y(_cq_row("1101", price=24.4, t="10:59:50"))})
    snap = realtime.snapshot(_uni(CODES))
    assert calls == [] and set(snap["quotes_cnyes"]) == set(GAP) and "pick" not in snap["backup_check"]


def test_pick_skipped_when_little_time_left(monkeypatch):
    cn_gap = {"1101": _cq_row("1101", t="10:58:00")}
    _c, calls = _env2(monkeypatch, cn_gap, {"1101": _y(_cq_row("1101", price=24.4, t="10:59:50"))})
    monkeypatch.setattr(realtime, "_past", lambda dl, margin=0.0: margin >= 60.0)
    snap = realtime.snapshot(_uni(CODES))
    assert all(sw for _w, sw in calls) and set(snap["quotes_cnyes"]) == {"1101"}   # 剩不到 60 秒：不做第二段


def test_yahoo_demoted_after_pick_restores_cnyes(monkeypatch):
    cn_gap = {"1101": _cq_row("1101", t="10:58:00")}
    _env2(monkeypatch, cn_gap, {"1101": _y(_cq_row("1101", price=24.4, t="10:59:50"))})
    orig = realtime._pick_round

    def _pr(*a, **k):
        orig(*a, **k)
        realtime._demote("yahoo", "測試：選完後才降級")
    monkeypatch.setattr(realtime, "_pick_round", _pr)
    snap = realtime.snapshot(_uni(CODES))
    assert snap["quotes_yahoo"] == {} and set(snap["quotes_cnyes"]) == {"1101"}
    assert snap["quotes_cnyes"]["1101"][0] == 24.35 and snap["backup_check"]["pick"]["yahoo_newer_final"] == 0


def test_rewound_cnyes_dropped_and_filled_by_yahoo(monkeypatch):
    _env2(monkeypatch, {"1101": _cq_row("1101", t="10:59:00")}, {})
    realtime.snapshot(_uni(CODES))                                  # 第一輪：鉅亨補 1101，記下 10:59:00
    assert realtime._last_tick["sec"]["1101"] == 10 * 3600 + 59 * 60
    cn_gap = {"1101": _cq_row("1101", t="10:58:30")}                 # 第二輪：鉅亨回比上一輪還舊的成交
    _c, calls = _env2(monkeypatch, cn_gap, {"1101": _y(_cq_row("1101", price=24.4, t="10:59:30"))}, hm=11 * 60 + 5)
    snap = realtime.snapshot(_uni(CODES))
    assert snap["quotes_cnyes"] == {} and snap["quotes_yahoo"]["1101"][0] == 24.4
    assert snap["backup_check"]["rewind"]["cnyes"] == 1
    assert calls[0] == (["1101", "1102"], True)                     # 倒退被剔除後變缺口：第一段 Yahoo 照常補（含類股掃描）


def test_mis_display_time_not_used_for_rewind(monkeypatch):
    mis = {c: _mis(c, t="11:00:05") for c in CODES}
    _env(monkeypatch, 11 * 60, mis, {})
    realtime.snapshot(_uni(CODES))
    assert realtime._last_tick["sec"] == {}                         # MIS 的 t 是揭示時間，不記
    _env2(monkeypatch, {"1101": _cq_row("1101", t="11:00:00")}, {}, hm=11 * 60 + 5)
    assert "1101" in realtime.snapshot(_uni(CODES))["quotes_cnyes"]


def test_commit_ticks_atomic_and_day_guard():
    D, OLD, NEW = "2026-12-10", "2026-12-09", "2026-12-11"
    d = {"1101": {"date": D, "time": "10:59:30"}}
    assert realtime._commit_ticks(D, d) == 0 and realtime._last_tick["sec"]["1101"] == 10 * 3600 + 59 * 60 + 30
    late = {"1101": {"date": D, "time": "10:59:00"}, "1102": {"date": D, "time": "10:00:00"}}
    assert realtime._commit_ticks(D, late) == 1 and set(late) == {"1102"}               # 就地剔除較舊的
    assert realtime._last_tick["sec"]["1101"] == 10 * 3600 + 59 * 60 + 30                # 只往後推
    stale = {"1101": {"date": OLD, "time": "09:01:00"}}
    assert realtime._commit_ticks(OLD, stale) == 0 and realtime._last_tick["day"] == D   # 較舊交易日的遲到呼叫不改紀錄
    assert realtime._commit_ticks(NEW, {"1101": {"date": NEW, "time": "09:01:00"}}) == 0
    assert realtime._last_tick == {"day": NEW, "sec": {"1101": 9 * 3600 + 60}}
    kept, n = realtime._drop_rewind({"1101": {"time": "09:00:30"}}, D)                  # 不同天的紀錄不拿來比
    assert n == 0 and "1101" in kept


def test_fetch_market_sweep_false_never_scans(monkeypatch):
    monkeypatch.setenv("YAHOO_FALLBACK", "1")
    monkeypatch.setattr(yq, "_block", {"until": 0.0, "why": None})
    monkeypatch.setattr(yq, "_by_symbols", lambda *a, **k: {"1101"})   # 指定代號查詢全部失敗

    def _no_scan(*a, **k):
        raise AssertionError("不該掃類股")
    monkeypatch.setattr(yq, "_scan", _no_scan)
    assert yq.fetch_market(["1101"], TODAY, session=object(), sweep=False) == {}
