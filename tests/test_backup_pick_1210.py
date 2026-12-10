"""2026-12-10 盤中補位改善（站主 12/10 核准「按照你建議做法來做，除了永豐」）。

12/10 開盤實測（60 檔、每 15 秒）：鉅亨有時間的列延遲中位數 60 秒、最大 279 秒，且約三成時間比上一輪還早；
Yahoo 延遲中位數 1 秒。改為（Codex 審查後的設計）：
1. 鉅亨補到、但成交時間落後鉅亨抓取開始超過 60 秒的代號，補缺價（含富果）做完後若還有時間，依成交量順序每 50 檔
   一批問 Yahoo（不掃類股、最多 300 檔；第一段抽樣已拿到的 Yahoo 列直接用），取成交時間較新的一家；
2. 同秒價不同、或 Yahoo 時間較新但累計張數倒退 → 保留鉅亨並計數；這一段不剔除、不參與來源降級；13:24:30 後不比；
3. 備援的成交時間不得早於這一檔當天已採用過的備援成交時間（MIS 的揭示時間不拿來比）。
"""
import time
from datetime import datetime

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
    monkeypatch.setattr(yq, "_stats", dict(yq._stats, last_error=None, last_mode=None))
    monkeypatch.setattr(yq, "_block", {"until": 0.0, "why": None})

    def _yf(want, today, **k):
        calls.append((sorted(want), k.get("sweep", True)))
        yq._stats["last_sent"] = len(want)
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
    assert realtime._same_sec_diff(a, dict(a, price=10.05))
    assert realtime._same_sec_diff(a, dict(a, price=10.05, volume_lots=101))
    assert not realtime._same_sec_diff(a, dict(a, time="10:59:01", price=10.05))
    assert not realtime._same_sec_diff(a, dict(a))
    d = realtime._pick_decide
    assert d(a, {"time": "10:59:50", "volume_lots": 120, "price": 10.1}) == "yahoo"
    assert d(a, {"time": "10:59:50", "volume_lots": 99, "price": 10.1}) == "yahoo"        # 差 1 張：截整張誤差，容許
    assert d(a, {"time": "10:59:50", "volume_lots": 98, "price": 10.1}) == "vol_back"     # 時間較新、累計量倒退
    assert d(a, {"time": "10:59:00", "volume_lots": 120, "price": 10.1}) == "same_sec_diff"
    assert d(a, {"time": "10:58:00", "volume_lots": 90, "price": 10.1}) == "cnyes"


def test_yahoo_newer_replaces_lagging_cnyes(monkeypatch):
    cn_gap = {"1101": _cq_row("1101", t="10:58:00"), "1102": _cq_row("1102", t="10:59:40")}
    yh = {"1101": _y(_cq_row("1101", price=24.4, t="10:59:50")), "1102": _y(_cq_row("1102", price=24.3, t="10:59:59"))}
    _c, calls = _env2(monkeypatch, cn_gap, yh)
    snap = realtime.snapshot(_uni(CODES))
    assert calls == [(["1101"], False)]                             # 只問落後超過 60 秒的，且不掃類股
    assert set(snap["quotes_yahoo"]) == {"1101"} and snap["quotes_yahoo"]["1101"][0] == 24.4
    assert set(snap["quotes_cnyes"]) == {"1102"}
    bc = snap["backup_check"]
    assert bc["pick"] == {"reused": 0, "selected": 1, "asked": 1, "got": 2, "yahoo_newer": 1, "same_sec_diff": 0,
                          "vol_back": 0, "yahoo_newer_final": 1}                     # 沒要求的 1102 不採用
    assert bc["cnyes"]["used"] == 1
    assert not realtime._demoted("cnyes") and not realtime._demoted("yahoo")


def test_older_yahoo_keeps_cnyes(monkeypatch):
    cn_gap = {"1101": _cq_row("1101", t="10:58:00")}
    yh = {"1101": _y(_cq_row("1101", price=24.4, t="10:57:00"))}
    _env2(monkeypatch, cn_gap, yh)
    snap = realtime.snapshot(_uni(CODES))
    assert set(snap["quotes_cnyes"]) == {"1101"} and snap["quotes_yahoo"] == {}
    assert snap["backup_check"]["pick"]["yahoo_newer"] == 0


def test_same_second_diff_and_volume_back_keep_cnyes(monkeypatch):
    cn_gap = {"1101": _cq_row("1101", t="10:58:00"), "1102": _cq_row("1102", t="10:58:00", volume_lots=1200)}
    yh = {"1101": _y(_cq_row("1101", price=24.4, t="10:58:00")),               # 同秒價不同：不判誰錯，維持鉅亨
          "1102": _y(_cq_row("1102", price=24.4, t="10:59:30", volume_lots=1000))}     # 時間較新、累計量卻少 200 張
    _env2(monkeypatch, cn_gap, yh)
    snap = realtime.snapshot(_uni(CODES))
    assert set(snap["quotes_cnyes"]) == set(GAP) and snap["quotes_yahoo"] == {}
    assert snap["quotes_cnyes"]["1101"][0] == 24.35 and snap["quotes_cnyes"]["1102"][0] == 24.35
    pk = snap["backup_check"]["pick"]
    assert (pk["same_sec_diff"], pk["vol_back"], pk["yahoo_newer"]) == (1, 1, 0)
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


def test_phase1_sample_row_reused_not_refetched(monkeypatch):
    """MIS 全缺 → 鉅亨補全部、第一段 Yahoo 抽樣核對。第一段已拿到較新的 Yahoo 列直接用；問過的代號不再問（Codex 12/10 第 2 輪）。"""
    cn = {c: _cq_row(c, t="10:58:00") for c in CODES}
    yh = {"1101": _y(_cq_row("1101", price=24.4, t="10:59:55"))}
    calls = []
    _env(monkeypatch, 11 * 60, {}, cn, yh)
    monkeypatch.setattr(yq, "_stats", dict(yq._stats, last_error=None, last_mode=None))
    monkeypatch.setattr(yq, "_block", {"until": 0.0, "why": None})
    monkeypatch.setattr(yq, "fetch_market", lambda want, today, **k: calls.append((sorted(want), k.get("sweep", True))) or dict(yh))
    snap = realtime.snapshot(_uni(CODES))
    assert calls == [(sorted(CODES), True)]                          # 只有第一段一次
    assert snap["quotes_yahoo"]["1101"][0] == 24.4 and snap["quotes_yahoo"]["1101"][3] == "10:59:55"
    pk = snap["backup_check"]["pick"]
    assert (pk["reused"], pk["selected"], pk["yahoo_newer"], pk["yahoo_newer_final"]) == (1, 0, 1, 1)


def _direct(monkeypatch, n, chk=None, now=(11, 0, 0)):
    cn_use = {f"{3000 + i}": _cq_row(f"{3000 + i}", t="10:50:00") for i in range(n)}
    vol_of = {c: i for i, c in enumerate(cn_use)}                   # 代號越大成交量越大
    sent = []
    monkeypatch.setattr(yq, "_block", {"until": 0.0, "why": None})
    monkeypatch.setattr(realtime, "now_tpe", lambda: realtime.TZ.localize(datetime(2026, 12, 8, *now)))

    def _fm(want, today, **k):
        sent.append((list(want), k.get("ordered"), k.get("sweep")))
        yq._stats["last_sent"] = 50
        return {}
    monkeypatch.setattr(yq, "fetch_market", _fm)
    chk = chk if chk is not None else {}
    realtime._pick_round(cn_use, {}, {}, chk, {}, TODAY, time.time() + 100, {}, {"checked": 0, "bad": 0},
                         datetime(2026, 12, 8, 11, 0, 0) if now[:3] < (13, 24, 30) else datetime(2026, 12, 8, *now), vol_of)
    return chk.get("pick"), sent


def test_pick_one_ordered_call_by_volume(monkeypatch):
    pk, sent = _direct(monkeypatch, 120)
    assert len(sent) == 1                                            # 一次呼叫：沿用 fetch_market 的節流與連續失敗上限
    want, ordered, sweep = sent[0]
    assert ordered is True and sweep is False
    assert want == [f"{3000 + i}" for i in range(119, -1, -1)]       # 依成交量由大到小（300 檔上限內全給）
    assert (pk["selected"], pk["asked"], pk["got"]) == (120, 50, 0)  # asked＝實際送出的檔數


def test_fetch_market_ordered_sends_in_given_order(monkeypatch):
    monkeypatch.setenv("YAHOO_FALLBACK", "1")
    monkeypatch.setattr(yq, "_block", {"until": 0.0, "why": None})
    monkeypatch.setattr(yq, "_GAP", 0.0)
    urls = []

    class _R:
        status_code = 500
    monkeypatch.setattr(yq, "_get", lambda sess, url, end, **k: urls.append(url) or _R())
    want = {c: "TSE" for c in [f"{9000 - i}" for i in range(120)]}   # 代號由大到小給
    yq.fetch_market(want, TODAY, session=object(), sweep=False, ordered=True)
    assert len(urls) == 3 and urls[0].endswith(",".join(f"{9000 - i}.TW" for i in range(50)))
    assert yq.status()["last_sent"] == 120
    urls.clear()
    yq.fetch_market(want, TODAY, session=object(), sweep=False)       # 預設照舊依代號排序
    assert urls[0].endswith(",".join(f"{c}.TW" for c in sorted(want)[:50]))


def test_pick_skips_fetch_on_phase1_error_or_after_auction_start(monkeypatch):
    pk, sent = _direct(monkeypatch, 5, chk={"yahoo": {"err": "Yahoo 拒絕（HTTP 429）"}})
    assert sent == [] and "skipped" in pk and pk["asked"] == 0
    pk, sent = _direct(monkeypatch, 5, now=(13, 24, 30))
    assert sent == [] and pk["selected"] == 0                        # 鉅亨抓取開始在收盤集合競價起：不比新舊
    pk, sent = _direct(monkeypatch, 5, now=(13, 24, 20))            # 富果做完已接近集合競價：剩 10 秒不夠送一批
    assert sent == [] and pk["selected"] == 5 and "skipped" in pk
    pk, sent = _direct(monkeypatch, 5, now=(13, 24, 17, 300000))    # 剩 12.7 秒、扣 1 秒緩衝後不到一個請求的 12 秒：不送
    assert sent == [] and "skipped" in pk
    pk, sent = _direct(monkeypatch, 5, now=(13, 24, 16, 0))          # 剩 14 秒、扣緩衝 13 秒：送
    assert len(sent) == 1
