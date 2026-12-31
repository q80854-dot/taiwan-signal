"""盤中快照：鉅亨網第一備援＋資料審查關卡（2026-12-08 站主核准「照原計畫給會員」）。"""
import json
from datetime import datetime

import pytest
import pytz

import cnyes_quotes as cq
import realtime
import yahoo_quotes as yq

TZ = pytz.timezone("Asia/Taipei")
TODAY = "2026-12-08"


# 盤後快照已確認 MIS 處理完收盤撮合（Codex 12/08 第 12 輪：補抓前要有這個證據）
_SETTLED_Q = {f"Z{i}": [10, 10, 1, "13:30:00", "2026-12-04"] for i in range(10)}

def _ep(h, m, s=0, d=8):
    return int(TZ.localize(datetime(2026, 12, d, h, m, s)).timestamp())


def _raw(code, price=24.35, prev=24.0, t=None, vol=5765.0, lu=26.4, ld=21.6, hi=24.5, lo=24.0, op=24.1, kind="COMMON"):
    x = {"0": f"TWS:{code}:STOCK", "200010": code, "200009": "x", "6": price, "21": prev, "19": op, "12": hi, "13": lo,
         "200007": t if t is not None else _ep(11, 0), "200013": vol, "200061": kind}
    if lu is not None:
        x["75"] = lu
    if ld is not None:
        x["76"] = ld
    return x


# ---- 第一關：逐列自我檢查 ----
def test_parse_row_fields_and_taipei_time():
    q = cq.parse_row(_raw("2330", t=_ep(13, 30)), TODAY)
    assert q["code"] == "2330" and q["date"] == TODAY and q["time"] == "13:30:00"
    assert q["price"] == 24.35 and q["prev_close"] == 24.0 and q["volume_lots"] == 5765 and q["change"] == 0.35
    assert q["source"] == "鉅亨網（備援）" and q["backup_src"] == "cnyes"
    assert cq.parse_row(_raw("2330", t=_ep(13, 30, d=5)), TODAY)["date"] == "2026-12-05"   # 日期照實填


def test_parse_row_rejects_contradictory_rows():
    assert cq.parse_row(_raw("2330", price=27.0), TODAY) is None                # 超出自己給的漲停價
    assert cq.parse_row(_raw("2330", hi=24.0, lo=24.5), TODAY) is None          # 最高 < 最低
    assert cq.parse_row(_raw("2330", price=24.6), TODAY) is None                # 成交價高於最高價
    assert cq.parse_row(_raw("2330", op=21.0), TODAY) is None                   # 開盤價低於跌停價
    bad = _raw("2330")
    bad["200010"] = "2317"
    assert cq.parse_row(bad, TODAY) is None                                     # 代號對不上
    assert cq.parse_row({"0": "TWS:TSE01:INDEX"}, TODAY) is None


def test_parse_row_prev_must_match_limits_else_blank():
    q = cq.parse_row(_raw("2330", prev=23.0), TODAY)                            # 除權息：昨收推不出漲跌停價
    assert q["price"] == 24.35 and q["prev_close"] is None and q["change_pct"] is None
    q = cq.parse_row(_raw("00679B", kind="ETF", lu=None, ld=None, prev=26.21, price=26.37, hi=26.4, lo=26.35, op=26.39), TODAY)
    # 無漲跌幅限制：無從確認昨收是否為今日參考價（除權息日會算錯），漲跌留空；原始昨收仍交官方核對（Claude 審查第 9 輪）
    assert q["prev_close"] is None and q["prev_raw"] == 26.21 and q["no_price_limit"] is True


def test_usable_requires_today_and_volume():
    assert cq.usable(cq.parse_row(_raw("2330"), TODAY), TODAY)
    assert not cq.usable(cq.parse_row(_raw("2330", vol=0), TODAY), TODAY)        # 今天沒量：可能是參考價
    assert not cq.usable(cq.parse_row(_raw("2330", t=_ep(13, 30, d=5)), TODAY), TODAY)


# ---- 抓取：冷卻、失敗停止、期限 ----
class _Resp:
    def __init__(self, code=200, js=None, ct="application/json;charset=UTF-8", headers=None):
        self.status_code, self._js = code, js
        self.headers = {"content-type": ct, **(headers or {})}

    def json(self):
        return self._js


class _Sess:
    def __init__(self, fn):
        self.fn, self.headers, self.calls = fn, {}, []

    def get(self, url, timeout=None, **k):
        self.calls.append(url)
        return self.fn(url)

    def close(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


@pytest.fixture(autouse=True)
def _fixed_clock(monkeypatch):
    """指數在 13:24:30～13:30:30 抓的一律不收。這裡固定成 11:00，否則測試剛好在那段時間執行就會失敗（12/27 CI）。"""
    monkeypatch.setattr(cq, "_sec_now", lambda: 11 * 3600)
    monkeypatch.setattr(cq, "_hm_now", lambda: 11 * 60)


def _with_sess(monkeypatch, fn):
    s = _Sess(fn)
    monkeypatch.setattr(cq.requests, "Session", lambda: s)
    monkeypatch.setenv("CNYES_FALLBACK", "1")
    return s


def test_fetch_batches_and_sets_market(monkeypatch):
    def fn(url):
        codes = [p.split(":")[1] for p in url.rsplit("/", 1)[1].split(",")]
        return _Resp(js={"statusCode": 200, "data": [_raw(c) for c in codes]})
    s = _with_sess(monkeypatch, fn)
    want = {f"{1000 + i}": ("OTC" if i % 2 else "TSE") for i in range(130)}
    out = cq.fetch(want, TODAY, realtime.time.time() + 60)
    assert len(out) == 130 and len(s.calls) == 3 and out["1001"]["market"] == "OTC"


def test_fetch_429_blocks_across_rounds(monkeypatch):
    s = _with_sess(monkeypatch, lambda url: _Resp(429, headers={"Retry-After": "600"}))
    assert cq.fetch({"2330": "TSE"}, TODAY, realtime.time.time() + 60) == {}
    assert cq.status()["blocked_why"] == "HTTP 429" and cq._block["until"] - realtime.time.time() > 590
    n = len(s.calls)
    assert cq.fetch({"2330": "TSE"}, TODAY, realtime.time.time() + 60) == {} and len(s.calls) == n   # 冷卻中不送


def test_fetch_html_challenge_blocks(monkeypatch):
    _with_sess(monkeypatch, lambda url: _Resp(200, ct="text/html"))
    assert cq.fetch({"2330": "TSE"}, TODAY, realtime.time.time() + 60) == {}
    assert "不是 JSON" in cq.status()["blocked_why"]


def test_fetch_stops_after_consecutive_failures(monkeypatch):
    monkeypatch.setattr(cq, "_WORKERS", 1)
    s = _with_sess(monkeypatch, lambda url: _Resp(500))
    cq.fetch({f"{1000 + i}": "TSE" for i in range(600)}, TODAY, realtime.time.time() + 60)
    assert len(s.calls) == cq._FAIL_STOP and cq.status()["last_mode"] == "stopped"


def test_fetch_respects_deadline(monkeypatch):
    s = _with_sess(monkeypatch, lambda url: _Resp(js={"statusCode": 200, "data": []}))
    assert cq.fetch({"2330": "TSE"}, TODAY, realtime.time.time() + 1) == {} and s.calls == []


def test_fetch_indices_only_today(monkeypatch):
    rows = [{"0": "TWS:TSE01:INDEX", "6": 38976.81, "21": 38886.28, "12": 39253.95, "13": 38243.98, "200007": _ep(13, 33, 15)},
            {"0": "TWS:OTC01:INDEX", "6": 304.39, "21": 300.13, "12": 305.99, "13": 291.67, "200007": _ep(13, 33, d=5)}]
    _with_sess(monkeypatch, lambda url: _Resp(js={"statusCode": 200, "data": rows}))
    out = cq.fetch_indices(TODAY)
    assert set(out) == {"TAIEX"} and out["TAIEX"]["time"] == "13:33:15" and out["TAIEX"]["change"] == 90.53


# ---- snapshot：備援順序與審查關卡 ----
UNI = [{"code": c, "market": "TSE", "close": 24.0, "quote_date": "2026-12-07", "volume_lots": v}
       for c, v in (("1101", 100), ("1102", 300), ("2330", 900), ("2317", 500))]


def _uni(codes):
    """有官方上一交易日收盤（24.0）的底表：備援列必須逐檔核對官方昨收才收（Codex 12/08 第 7 輪）。"""
    return [{"code": c, "market": "TSE", "close": 24.0, "quote_date": "2026-12-07"} for c in codes]


def _cq_row(code, price=24.35, t="11:00:00", prev=24.0, **kw):
    q = cq.parse_row(_raw(code, price=price, prev=prev), TODAY)
    q.update(time=t, market="TSE", **kw)
    return q


def _env(monkeypatch, hm, mis, cnyes, yahoo=None, prev_day="2026-12-07"):
    monkeypatch.setenv("CNYES_FALLBACK", "1")
    monkeypatch.setattr(realtime, "now_tpe", lambda: TZ.localize(datetime(2026, 12, 8, hm // 60, hm % 60)))
    monkeypatch.setattr(realtime, "fetch_mis", lambda pairs, **k: dict(mis))
    monkeypatch.setattr(realtime, "fetch_indices", lambda *a, **k: {})
    monkeypatch.setattr("freshness.expected_date", lambda h, now=None, **k: prev_day)
    called = {}

    def _cf(want, today, deadline):
        called["cnyes"] = sorted(want)
        return dict(cnyes)
    monkeypatch.setattr(cq, "fetch", _cf)

    def _yf(want, today, **k):
        called["yahoo"] = sorted(want)
        return dict(yahoo or {})
    monkeypatch.setattr(yq, "fetch_market", _yf)
    return called


def _mis(code, price=24.35, t="11:00:00", **kw):
    return {"code": code, "price": price, "prev_close": 24.0, "volume_lots": 5765, "time": t, "date": TODAY, **kw}


def test_cnyes_fills_gaps_before_yahoo(monkeypatch):
    mis = {"2330": _mis("2330")}
    cn = {"2330": _cq_row("2330"), "1101": _cq_row("1101"), "1102": _cq_row("1102")}
    called = _env(monkeypatch, 11 * 60, mis, cn, {"2317": yq.parse_row({"symbol": "2317.TW"}, TODAY)})
    snap = realtime.snapshot(UNI)
    assert called["cnyes"] == ["1101", "1102", "2317", "2330"]          # 鉅亨與 MIS 同時抓全部代號
    assert set(snap["quotes_cnyes"]) == {"1101", "1102"}               # 只補 MIS 缺的
    # Yahoo 只補鉅亨也沒有的 2317；MIS 只回 1 檔、無法跟 MIS 核對，所以同一個請求順便抽鉅亨補的代號給 Yahoo 核對
    assert called["yahoo"] == ["1101", "1102", "2317"] and snap["quotes_yahoo"] == {}
    assert set(snap["quotes"]) == {"2330"} and snap["n_cnyes"] == 2     # quotes 只放 MIS（乾淨優先）
    assert snap["breadth"]["n_cnyes"] == 2


def test_mis_today_row_without_price_is_a_gap_but_confirmed_zero_is_not(monkeypatch):
    mis = {"1101": _mis("1101", price=None), "1102": _mis("1102", price=None, volume_lots=0, vol_zero=True),
           "2330": _mis("2330"), "2317": _mis("2317")}
    _env(monkeypatch, 11 * 60, mis, {"1101": _cq_row("1101"), "1102": _cq_row("1102")})
    snap = realtime.snapshot(UNI)
    assert set(snap["quotes_cnyes"]) == {"1101"}                        # MIS 確認今天零成交的不補


def test_same_time_mismatch_with_mis_demotes_cnyes(monkeypatch):
    codes = [f"{1000 + i}" for i in range(40)]
    uni = _uni(codes)
    mis = {c: _mis(c) for c in codes[:30]}
    cn = {c: _cq_row(c, price=(24.4 if i < 3 else 24.35)) for i, c in enumerate(codes)}   # 3/30 同時間價格不同 > 5%
    _env(monkeypatch, 11 * 60, mis, cn)
    snap = realtime.snapshot(uni)
    assert snap["quotes_cnyes"] == {} and snap["backup_check"]["cnyes"]["demoted"] is True
    assert "與 MIS 同時間成交價不符 3/30" in snap["backup_check"]["cnyes"]["why"]
    # 降級期間：即使這一輪核對正常也不用；期滿且核對通過自動恢復
    _env(monkeypatch, 11 * 60, mis, {c: _cq_row(c) for c in codes})
    assert realtime.snapshot(uni)["quotes_cnyes"] == {}
    realtime._bk_health["cnyes"]["demoted_until"] = 0
    assert len(realtime.snapshot(uni)["quotes_cnyes"]) == 10


def test_different_trade_time_is_not_compared(monkeypatch):
    codes = [f"{1000 + i}" for i in range(40)]
    uni = _uni(codes)
    mis = {c: _mis(c, t="11:00:05") for c in codes[:30]}
    cn = {c: _cq_row(c, price=24.4) for c in codes}                     # 時間不同，價格不同是正常的
    _env(monkeypatch, 11 * 60, mis, cn)
    snap = realtime.snapshot(uni)
    assert len(snap["quotes_cnyes"]) == 10 and snap["backup_check"]["cnyes"]["same_time"]["n"] == 0


def test_official_prev_mass_mismatch_demotes_cnyes(monkeypatch):
    uni = [{"code": f"{1000 + i}", "market": "TSE", "close": 24.0, "quote_date": "2026-12-07"} for i in range(40)]
    cn = {u["code"]: _cq_row(u["code"], prev=(24.1 if i < 3 else 24.0)) for i, u in enumerate(uni)}
    for i in range(3):
        cn[f"{1000 + i}"]["prev_close"] = 24.1                            # 昨收與官方 24.0 不符
    _env(monkeypatch, 11 * 60, {}, cn)
    snap = realtime.snapshot(uni)
    assert snap["quotes_cnyes"] == {} and "昨收與官方不符 3/40" in snap["backup_check"]["cnyes"]["why"]


def test_single_prev_mismatch_drops_only_that_row(monkeypatch):
    cn = {c: _cq_row(c) for c in ("1101", "1102", "2330", "2317")}
    cn["1102"].update(prev_close=30.0, prev_raw=30.0)
    _env(monkeypatch, 11 * 60, {}, cn)
    assert set(realtime.snapshot(UNI)["quotes_cnyes"]) == {"1101", "2330", "2317"}


def test_prev_check_cannot_be_skipped_by_blank_prev(monkeypatch):
    """來源昨收因推不出漲跌停被留空，仍用原始昨收核對官方（Codex 12/08 第 7 輪）；官方沒有這檔就不收。"""
    cn = {c: _cq_row(c) for c in ("1101", "1102", "2330", "2317")}
    cn["1101"].update(prev_close=None, prev_raw=23.5)                    # 原始昨收 23.5 ≠ 官方 24.0
    cn["1102"].update(prev_close=None)                                   # 原始昨收 24.0 = 官方：價格照收、漲跌留空
    _env(monkeypatch, 11 * 60, {}, cn)
    snap = realtime.snapshot(UNI + [{"code": "9999", "market": "TSE"}])
    assert set(snap["quotes_cnyes"]) == {"1102", "2330", "2317"}
    cn2 = {"9999": _cq_row("9999")}
    _env(monkeypatch, 11 * 60, {}, cn2)
    snap = realtime.snapshot([{"code": "9999", "market": "TSE"}])        # 官方沒有昨收：無從核對，不收
    assert snap["quotes_cnyes"] == {} and "不可用" in snap["backup_check"]["off_prev"]


def test_trial_period_rows_rejected(monkeypatch):
    # 成交時間落在收盤集合競價（13:25～13:30）的列不收
    assert not realtime._row_ok(_cq_row("1101", t="13:27:00"), TODAY, 13 * 60 + 25)
    assert realtime._row_ok(_cq_row("1102", t="13:24:59"), TODAY, 13 * 60 + 25)
    assert not realtime._row_ok(_cq_row("1102", t="08:59:59"), TODAY, 13 * 60 + 25)
    # 抓取期間在收盤集合競價：來源的成交價可能已是試撮價而時間仍停在 13:24，整輪鉅亨不收（Claude 審查 12/08）
    cn = {"1101": _cq_row("1101", t="13:24:50"), "1102": _cq_row("1102", t="13:24:59")}
    _env(monkeypatch, 13 * 60 + 28, {}, cn)
    snap = realtime.snapshot(UNI)
    assert snap["quotes_cnyes"] == {} and "集合競價" in snap["backup_check"]["cnyes"]["skipped"]


def test_after_close_requires_each_row_to_be_closing_trade(monkeypatch):
    """13:30 後逐檔判斷（Codex／Claude 12/08 第 7 輪）：只收成交時間 13:30:00 以後的列；其他列（來源還沒處理收盤、
    或沒有收盤成交的冷門股）寧可顯示「—」，不拿盤中舊成交當收盤價。小批次也一樣。"""
    codes = [f"{1000 + i}" for i in range(20)]
    uni = _uni(codes)
    _env(monkeypatch, 13 * 60 + 31, {}, {c: _cq_row(c, t="13:24:50") for c in codes})
    assert realtime.snapshot(uni)["quotes_cnyes"] == {}                  # 來源還沒處理收盤撮合：不當收盤價
    cn = {c: _cq_row(c, t=("13:30:00" if i < 15 else "12:10:00")) for i, c in enumerate(codes)}
    _env(monkeypatch, 13 * 60 + 31, {}, cn)
    snap = realtime.snapshot(uni)
    assert set(snap["quotes_cnyes"]) == set(codes[:15])                 # 不用一半股票替另一半背書
    _env(monkeypatch, 13 * 60 + 34, {}, {"1000": _cq_row("1000", t="13:30:00"), "1001": _cq_row("1001", t="13:24:30")})
    assert set(realtime.snapshot(_uni(["1000", "1001"]))["quotes_cnyes"]) == {"1000"}


def test_consensus_with_yahoo_when_mis_down(monkeypatch):
    codes = [f"{1000 + i}" for i in range(20)]
    uni = _uni(codes)
    cn = {c: _cq_row(c) for c in codes}
    ok = {c: dict(cn[c], source="Yahoo 股市（備援）", volume_shares=1000) for c in codes}
    called = _env(monkeypatch, 11 * 60, {}, cn, ok)
    snap = realtime.snapshot(uni)
    assert len(called["yahoo"]) == 20 and len(snap["quotes_cnyes"]) == 20     # MIS 沒回：抽 Yahoo 核對鉅亨
    assert snap["backup_check"]["consensus"] == {"n": 20, "bad": 0, "eg": [], "conf": [], "soft": 0}
    assert snap["backup_check"]["cnyes"]["verified"] is True
    bad = {c: dict(ok[c], price=24.4 if i < 2 else 24.35) for i, c in enumerate(codes)}
    _env(monkeypatch, 11 * 60, {}, cn, bad)
    snap = realtime.snapshot(uni)
    assert snap["quotes_cnyes"] == {} and snap["quotes_yahoo"] == {}            # 兩邊對不上又沒有 MIS 可判斷：都不用
    assert realtime._bk_health["cnyes"]["why"].startswith("與 Yahoo")
    assert snap["backup_check"]["cnyes"]["used"] == 0 and snap["backup_check"]["cnyes"]["demoted"] is True


def test_coverage_mis_and_breadth_mis_exclude_backups(monkeypatch):
    mis = {"2330": dict(_mis("2330"), prev_close=24.0)}
    _env(monkeypatch, 11 * 60, mis, {c: _cq_row(c) for c in ("1101", "1102", "2317")})
    snap = realtime.snapshot(UNI)
    assert snap["coverage"] == 1.0 and snap["coverage_mis"] == 0.25 and snap["n_stock_today_mis"] == 1
    assert snap["breadth"]["up"] == 4 and snap["breadth_mis"]["up"] == 1
    assert realtime.snap_quality(snap, mis_only=True) == 0.25 and realtime.snap_quality(snap) == 1.0


def test_outside_window_no_backup_calls(monkeypatch):
    called = _env(monkeypatch, 14 * 60 + 5, {}, {"1101": _cq_row("1101")})
    snap = realtime.snapshot(UNI)
    assert "cnyes" not in called and "yahoo" not in called and snap["n_cnyes"] == 0


def test_fetch_mis_deadline_skips_unsent_batches(monkeypatch):
    sent = []
    monkeypatch.setattr(realtime, "_fetch_batch", lambda part, *a: sent.append(part) or {})
    monkeypatch.setattr(realtime, "_get_session", lambda: None)
    realtime.fetch_mis([(f"{1000 + i}", "TSE") for i in range(120)], deadline=realtime.time.time() - 1)
    assert sent == []
    realtime.fetch_mis([(f"{1000 + i}", "TSE") for i in range(120)], deadline=realtime.time.time() + 60)
    assert len(sent) == 3


def test_fetch_indices_uses_cnyes_before_stale_official(monkeypatch):
    monkeypatch.setattr(realtime, "_mis_breaker_open", lambda: True)
    monkeypatch.setattr(realtime, "now_tpe", lambda: TZ.localize(datetime(2026, 12, 8, 11, 0)))
    monkeypatch.setenv("CNYES_FALLBACK", "1")
    monkeypatch.setattr(cq, "fetch_indices", lambda today, deadline=None: {
        "TAIEX": {"name": "加權指數", "price": 38976.81, "prev_close": 38886.28, "date": today, "time": "11:00:00",
                  "source": cq.SOURCE}})
    import data_fetcher
    monkeypatch.setattr(data_fetcher, "_fetch_tpex", lambda: {"price": 300.0, "prev": 299.0})
    monkeypatch.setattr(data_fetcher, "_fetch_twii", lambda: pytest.fail("加權已由鉅亨補到，不該再抓官方日線"))
    out = realtime.fetch_indices()
    assert out["TAIEX"]["source"] == cq.SOURCE and not out["TAIEX"].get("stale") and out["OTC"]["stale"] is True


def test_index_last_only_today_non_stale_and_keeps_others(monkeypatch):
    import scheduled_jobs

    class _St:
        def __init__(self):
            self.meta = {"index_last": {"OTC": {"price": 300.0, "date": "2026-12-05"}}}

        def get_meta(self, k, d=None):
            return self.meta.get(k, d)

        def set_meta(self, k, v):
            self.meta[k] = v
    st = _St()
    import state_store
    monkeypatch.setattr(state_store, "store", st)
    monkeypatch.setattr(realtime, "now_tpe", lambda: TZ.localize(datetime(2026, 12, 8, 11, 0)))
    snap = {"n_req": 0, "n_ok": 0, "secs": 1, "quotes": {}, "indices": {
        "TAIEX": {"price": 38000.0, "date": None, "stale": True}}}
    monkeypatch.setattr(realtime, "snapshot", lambda uni: snap)
    monkeypatch.setattr(realtime, "quality_check", lambda *a, **k: {})
    monkeypatch.setattr("stock_universe.build_full_universe", lambda *a, **k: [])
    monkeypatch.setattr(scheduled_jobs, "_mis_low_check", lambda *a: None)
    scheduled_jobs._take_snapshot(save_live=True)
    assert st.meta["index_last"] == {"OTC": {"price": 300.0, "date": "2026-12-05"}}     # 官方日線備援不寫
    snap["indices"] = {"TAIEX": {"price": 38976.81, "date": TODAY, "source": cq.SOURCE}}
    scheduled_jobs._take_snapshot(save_live=True)
    assert st.meta["index_last"]["TAIEX"]["price"] == 38976.81 and st.meta["index_last"]["OTC"]["date"] == "2026-12-05"


def test_pulse_prefers_todays_last_index_over_stale_snapshot(monkeypatch):
    import app as app_mod
    from state_store import store
    monkeypatch.setattr(realtime, "now_tpe", lambda: TZ.localize(datetime(2026, 12, 8, 11, 0)))
    monkeypatch.setattr(realtime, "market_open", lambda *a: True)
    store.set_meta("intraday_snapshot", {"indices": {"TAIEX": {"price": 38000.0, "prev_close": 37900.0, "stale": True}}})
    store.set_meta("index_last", {"TAIEX": {"price": 38976.81, "prev_close": 38886.28, "date": TODAY, "time": "10:55:00",
                                            "source": cq.SOURCE}})
    j = app_mod.app.test_client().get("/api/public/pulse").get_json()
    assert j["price"] == 38976.81 and j["stale"] is False and j["feed"] == cq.SOURCE and j["source"] == "index_last"
    store.set_meta("index_last", {"TAIEX": {"price": 38500.0, "prev_close": 38400.0, "date": "2026-12-05"}})
    import protect
    protect.clear_cache()
    app_mod._RESP_CACHE.clear()
    j = app_mod.app.test_client().get("/api/public/pulse").get_json()
    assert j["price"] == 38500.0 and j["stale"] is True and j["date"] == "2026-12-05"   # 都不是今天：照實標舊資料與日期
    # 同一天：較新的成交時間勝出（快照 10:50 不可蓋過最後成功的 11:00；Codex 12/08 第 7 輪）
    store.set_meta("intraday_snapshot", {"indices": {"TAIEX": {"price": 38100.0, "prev_close": 37900.0, "date": TODAY,
                                                               "time": "10:50:00"}}})
    store.set_meta("index_last", {"TAIEX": {"price": 38200.0, "prev_close": 37900.0, "date": TODAY, "time": "11:00:00"}})
    protect.clear_cache()
    app_mod._RESP_CACHE.clear()
    j = app_mod.app.test_client().get("/api/public/pulse").get_json()
    assert j["price"] == 38200.0 and j["stale"] is False
    # 昨天的值沒標 stale 也不可勝過今天的值
    store.set_meta("intraday_snapshot", {"indices": {"TAIEX": {"price": 38100.0, "prev_close": 37900.0, "date": "2026-12-05",
                                                               "time": "13:30:00"}}})
    protect.clear_cache()
    app_mod._RESP_CACHE.clear()
    j = app_mod.app.test_client().get("/api/public/pulse").get_json()
    assert j["price"] == 38200.0


def test_backup_labels_present_in_frontend_and_api():
    from tests._appsrc import app_source
    src = app_source()
    assert '"cnyes": "鉅亨網"' in src and '"src": _BK_SRC.get(lead.get("live_source"))' in src
    js34 = open("templates/dashboard/34-radar-market.js", encoding="utf-8").read()
    # 12/28：市場環境的類股排行（領漲／領跌）移除，與市場總覽重複；排行頁每列照樣標出備援來源
    assert "r.backup?'，'+v5E(r.backup_src||'Yahoo')+' 備援價':''" in js34
    js31 = open("templates/dashboard/31-search.js", encoding="utf-8").read()
    assert "cnyes:'鉅亨網'" in js31 and "備援價" in js31
    # 12/27：看不到的舊篩選結果移除；新的「條件篩選」逐檔標出價格來自哪個備援來源
    js34b = open("templates/dashboard/34b-market-overview-sections.js", encoding="utf-8").read()
    assert "K6F_BK[r.live_source]+' 備援價'" in js34b and "cnyes:'鉅亨'" in js34b


def test_breadth_counts_backup_rows(monkeypatch):
    import stock_universe as su
    rows = [dict(code="1101", market="TSE", change_pct=1.0, quote_date=TODAY, live_source="cnyes"),
            dict(code="1102", market="TSE", change_pct=-1.0, quote_date=TODAY)]
    monkeypatch.setattr(su, "build_live_universe", lambda **k: rows)
    b = su.get_market_breadth()
    assert b["n_backup"] == 1 and b["tse"]["n_backup"] == 1


def test_report_uses_mis_only_breadth():
    src = open("reports.py", encoding="utf-8").read()
    assert '_sn.get("breadth_mis" if _mis_only else "breadth")' in src and '_sn.get("coverage_mis")' in src


# ---- 第 7 輪（Codex＋Claude 12/08）補測 ----
def test_same_second_volume_mismatch_counts_as_bad():
    a = {"1101": _mis("1101", volume_lots=500)}
    b = {"1101": dict(_cq_row("1101"), volume_lots=5000)}                 # 同秒同價但量差 10 倍：單位錯誤
    chk = realtime._same_time_check(a, b, TODAY)
    assert chk["n"] == 1 and chk["bad"] == 1 and "量" in chk["eg"][0]


def test_too_many_bad_thresholds():
    tm = realtime._too_many_bad
    assert tm({"n": 19, "bad": 2}) and tm({"n": 9, "bad": 2})
    assert not tm({"n": 15, "bad": 1})       # 單一檔不符不停用整個來源（那一檔逐檔剔除；Claude 審查 12/08 第 8 輪）
    assert not tm({"n": 30, "bad": 1}) and not tm({"n": 50, "bad": 2}) and not tm({"n": 5, "bad": 0})


def test_row_ok_checks_one_sided_limits_and_range():
    r = _cq_row("1101")
    assert realtime._row_ok(r, TODAY, 11 * 60)
    assert not realtime._row_ok(dict(r, limit_up=None, limit_down=24.4), TODAY, 11 * 60)   # 只知跌停、成交價低於跌停
    assert not realtime._row_ok(dict(r, limit_down=None, limit_up=24.3), TODAY, 11 * 60)   # 只知漲停、成交價高於漲停
    assert not realtime._row_ok(dict(r, high=24.2), TODAY, 11 * 60)                       # 成交價高於最高
    assert not realtime._row_ok(dict(r, volume_lots=0), TODAY, 11 * 60)                   # 今天沒量
    assert not realtime._row_ok(dict(r, date="2026-12-05"), TODAY, 11 * 60)


def test_parse_row_one_sided_limit_rejects():
    assert cq.parse_row(_raw("2330", price=27.0, ld=None), TODAY) is None
    assert cq.parse_row(_raw("2330", price=21.0, op=21.0, lo=21.0, lu=None), TODAY) is None


def test_cnyes_busy_previous_round_not_queued(monkeypatch):
    import concurrent.futures as cf
    _env(monkeypatch, 11 * 60, {}, {"1101": _cq_row("1101")})
    pending = cf.Future()                                                 # 上一輪還沒結束
    monkeypatch.setattr(realtime, "_cn_fut", pending)
    snap = realtime.snapshot(UNI)
    assert snap["quotes_cnyes"] == {} and "還沒結束" in snap["backup_check"]["cnyes"]["skipped"]
    pending.set_result({})


def test_cnyes_data_not_list_is_failure():
    with pytest.raises(RuntimeError):
        cq._get(_Sess(lambda url: _Resp(js={"statusCode": 200, "data": {"x": 1}})), ["TWS:2330:STOCK"])


def test_cnyes_indices_reject_preopen_and_unclosed(monkeypatch):
    rows = [{"0": "TWS:TSE01:INDEX", "6": 38976.81, "21": 38886.28, "200007": _ep(8, 59)},
            {"0": "TWS:OTC01:INDEX", "6": 304.39, "21": 300.13, "200007": _ep(13, 24, 20)}]
    _with_sess(monkeypatch, lambda url: _Resp(js={"statusCode": 200, "data": rows}))
    monkeypatch.setattr(cq, "_hm_now", lambda: 11 * 60)
    assert set(cq.fetch_indices(TODAY)) == {"OTC"}                        # 09:00 前不是盤中指數
    rows[1]["200007"] = _ep(13, 27, 0)
    assert cq.fetch_indices(TODAY) == {}                                  # 收盤集合競價期間的值不收（Codex 第 9 輪）
    rows[1]["200007"] = _ep(13, 24, 20)
    monkeypatch.setattr(cq, "_hm_now", lambda: 13 * 60 + 31)
    assert cq.fetch_indices(TODAY) == {}                                  # 13:30 後還停在收盤前：不收


def test_fetch_indices_prefers_cnyes_today_over_mis_yesterday(monkeypatch):
    class _R:
        status_code = 200

        def json(self):
            # 加權與櫃買合併成一次請求（今日分時合併後）：兩列一起回
            return {"msgArray": [{"c": "t00", "z": "38500.00", "y": "38400.00", "d": "20261205", "t": "13:30:00",
                                  "n": "加權", "ex": "tse"},
                                 {"c": "o00", "z": "300.00", "y": "299.00", "d": "20261205", "t": "13:30:00",
                                  "n": "櫃買", "ex": "otc"}]}

    class _S:
        def get(self, url, **k):
            return _R()
    monkeypatch.setattr(realtime, "_mis_breaker_open", lambda: False)
    monkeypatch.setattr(realtime, "_mis_throttle", lambda: None)
    monkeypatch.setattr(realtime, "_get_session", lambda: _S())
    monkeypatch.setattr(realtime, "now_tpe", lambda: TZ.localize(datetime(2026, 12, 8, 11, 0)))
    monkeypatch.setenv("CNYES_FALLBACK", "1")
    monkeypatch.setattr(cq, "fetch_indices", lambda today, deadline=None: {
        "TAIEX": {"name": "加權指數", "price": 38976.81, "prev_close": 38886.28, "date": today, "time": "11:00:00",
                  "source": cq.SOURCE}})
    out = realtime.fetch_indices()
    assert out["TAIEX"]["source"] == cq.SOURCE and out["TAIEX"]["date"] == TODAY
    assert out["OTC"]["date"] == "2026-12-05"                             # 鉅亨沒有：用 MIS 前一交易日的值，照實帶日期


def test_index_series_never_goes_back_in_time():
    import scheduled_jobs

    class _St:
        def __init__(self):
            self.meta = {}

        def get_meta(self, k, d=None):
            return self.meta.get(k, d)

        def set_meta(self, k, v):
            self.meta[k] = v
    st = _St()
    import pytest as _p
    mp = _p.MonkeyPatch()
    mp.setattr(realtime, "now_tpe", lambda: TZ.localize(datetime(2026, 12, 8, 11, 0)))
    try:
        scheduled_jobs._append_index_series(st, {"indices": {"TAIEX": {"price": 2.0, "date": TODAY, "time": "11:00:00"}}})
        scheduled_jobs._append_index_series(st, {"indices": {"TAIEX": {"price": 1.0, "date": TODAY, "time": "10:50:00"}}})
        scheduled_jobs._append_index_series(st, {"indices": {"TAIEX": {"price": 3.0, "date": None, "stale": True}}})
        # 今日分時合併後：點依時間插入（較早分鐘的 MIS 值放回該分鐘、不接在後面）；日線備援（stale）不記
        assert [p[:2] for p in st.meta["index_intraday"]["series"]["TAIEX"]] == [["10:50", 1.0], ["11:00", 2.0]]
    finally:
        mp.undo()


def test_mis_close_done_batch_rule():
    late = {f"{i}": {"price": 1.0, "time": "13:30:00", "date": TODAY} for i in range(8)}
    early = {f"e{i}": {"price": 1.0, "time": "13:24:00", "date": TODAY} for i in range(4)}
    assert realtime.mis_close_done({**late, **early}, TODAY)
    assert not realtime.mis_close_done({**{k: dict(v, time="13:24:00") for k, v in late.items()}, **early}, TODAY)
    assert not realtime.mis_close_done(dict(list(late.items())[:3]), TODAY)        # 列數太少無從判斷
    slim = {c: [1.0, 1.0, 5, "13:30:00", TODAY] for c in "abcdefghijk"}
    assert realtime.mis_close_done(slim, TODAY)


def test_mis_low_backup_fills_logs_no_alert_1224(monkeypatch, caplog):
    """2026-12-24 站主指示：MIS 不足但備援補滿時不發通知，只記日誌（MIS 涵蓋率照實寫進日誌）。"""
    import scheduled_jobs
    sent = []
    monkeypatch.setattr(scheduled_jobs, "_alert_once", lambda key, msg, *a, **k: sent.append(msg))
    scheduled_jobs._MIS_LOW["streak"] = 0
    snap = {"n_req": 100, "n_ok": 100, "n_mis_today": 100, "coverage": 1.0, "coverage_mis": 0.2, "n_cnyes": 80}
    now = TZ.localize(datetime(2026, 12, 8, 11, 0))
    with caplog.at_level("WARNING"):
        scheduled_jobs._mis_low_check(snap, now)
        scheduled_jobs._mis_low_check(snap, now)
    assert sent == [] and "MIS 股票涵蓋率 0.2" in caplog.text and "備援已補上，不通知" in caplog.text


def test_fugle_take_is_atomic_and_reserves(monkeypatch):
    monkeypatch.setattr(realtime, "_fugle_calls", realtime.collections.deque())
    ok = sum(1 for _ in range(100) if realtime.fugle_take(30))
    assert ok == realtime.FUGLE_PER_MIN - 30
    assert realtime.fugle_room(0) and not realtime.fugle_take(30)


def test_fetch_fugle_rejects_wrong_symbol_and_string_isclose(monkeypatch):
    monkeypatch.setenv("FUGLE_API_KEY", "x")
    monkeypatch.setattr(realtime, "_fugle_calls", realtime.collections.deque())
    us = lambda h, m: _ep(h, m) * 1_000_000
    body = {"symbol": "1101", "date": TODAY, "isClose": "false", "closePrice": 99.0, "closeTime": us(13, 30),
            "lastTrade": {"price": 25.0, "time": us(11, 0)}, "previousClose": 24.0, "exchange": "TPEx",
            "total": {"tradeVolume": 10}}

    class _R:
        status_code = 200

        def __init__(self, b):
            self.b = b

        def json(self):
            return self.b
    monkeypatch.setattr(realtime.requests, "get", lambda *a, **k: _R(body))
    q = realtime.fetch_fugle("1101")
    assert q["price"] == 25.0 and q["is_close"] is False and q["market_src"] == "OTC"   # 字串 "false" 不算已收盤
    monkeypatch.setattr(realtime.requests, "get", lambda *a, **k: _R(dict(body, symbol="2330")))
    assert realtime.fetch_fugle("1101") is None                                          # 回的不是要求的代號


def test_fugle_fill_rejects_zero_volume_out_of_range_and_wrong_market(monkeypatch):
    monkeypatch.setenv("FUGLE_API_KEY", "x")
    monkeypatch.setattr(realtime, "now_tpe", lambda: TZ.localize(datetime(2026, 12, 8, 11, 0)))
    monkeypatch.setattr(realtime, "_FUGLE_GAP", 0)
    base = {"price": 24.35, "prev_close": 24.0, "prev_raw": 24.0, "date": TODAY, "time": "11:00:00", "high": 24.5,
            "low": 24.0, "volume_lots": 10, "is_close": False}
    rows = {"1101": dict(base, volume_lots=0), "1102": dict(base, high=24.0, low=23.9),
            "2330": dict(base, market_src="OTC"), "2317": dict(base, market_src="TSE"),
            "2303": dict(base)}                                          # 2303：回應沒標市場（Codex 12/08 第 8 輪：不收）
    monkeypatch.setattr(realtime, "fetch_fugle", lambda c, st=None, reserve=None: dict(rows[c], code=c))
    monkeypatch.setattr(realtime, "FUGLE_SNAP_MAX", 10)
    out, chk = realtime._fugle_fill(UNI, ["1101", "1102", "2330", "2317", "2303"], {c: "TSE" for c in rows}, TODAY,
                                    realtime.time.time() + 100, {c: 24.0 for c in rows})
    assert set(out) == {"2317"}


def test_yahoo_bond_etf_volume_left_blank():
    q = yq.parse_row({"symbol": "00679B.TWO", "price": "26.3", "volume": "1230000", "regularMarketTime": "2026-12-08T03:00:00Z",
                      "holdingType": "ETF"}, TODAY)
    assert q["volume_lots"] is None and q["volume_shares"] == 1230000.0
    assert realtime._row_ok(dict(q, time="11:00:00"), TODAY, 11 * 60)        # 仍可判斷今天有成交


def test_yahoo_cancel_before_start_releases_inflight(monkeypatch):
    import concurrent.futures as cf
    n0 = yq._inflight["n"]

    class _Pool:
        def submit(self, *a, **k):
            return cf.Future()                                            # 永遠不開始
    monkeypatch.setattr(yq, "_pool", _Pool())
    with pytest.raises(RuntimeError):
        yq._get(None, "http://x", realtime.time.time() + 1.2)
    assert yq._inflight["n"] == n0


# ---- 第 8 輪（Codex＋Claude 12/08）補測 ----
def test_capped_returns_default_without_waiting():
    import threading
    ev = threading.Event()
    t0 = realtime.time.time()
    assert realtime._capped(lambda: ev.wait(5) or {"x": 1}, t0 + 0.2, {}, "測試") == {}
    assert realtime.time.time() - t0 < 1.5                       # 呼叫端不被卡住
    ev.set()
    assert realtime._capped(lambda: {"x": 1}, realtime.time.time() + 2, {}, "測試") == {"x": 1}
    assert realtime._capped(lambda: 1 / 0, realtime.time.time() + 2, "d", "測試") == "d"


def test_fetch_mis_deadline_does_not_wait_for_stuck_batch(monkeypatch):
    import threading
    ev = threading.Event()

    def _fb(part, deadline=None):
        if part[0].startswith("tse_A"):
            ev.wait(5)                                          # 卡住的批次
            return {}
        return {part[0]: {"code": part[0], "price": 1.0}}
    monkeypatch.setattr(realtime, "_fetch_batch", _fb)
    monkeypatch.setattr(realtime, "BATCH", 1)
    t0 = realtime.time.time()
    out = realtime.fetch_mis([("A", "TSE"), ("B", "TSE")], deadline=t0 + 1.5)
    el = realtime.time.time() - t0
    ev.set()
    assert el < 3 and list(out) == ["tse_B.tw"]


def test_row_ok_rejects_future_time_and_open_out_of_range():
    r = _cq_row("1101", t="11:00:00")
    assert realtime._row_ok(r, TODAY, 11 * 60)
    assert not realtime._row_ok(dict(r, time="11:05:00"), TODAY, 11 * 60)      # 成交時間在檢查當下之後
    assert not realtime._row_ok(dict(r, time="14:29:00"), TODAY, 13 * 60 + 30)  # 13:30 當下不可收 14:29
    assert realtime._row_ok(dict(r, time="11:01:30"), TODAY, 11 * 60)           # 容許 1 分鐘時鐘差
    assert not realtime._row_ok(dict(r, open=24.6), TODAY, 11 * 60)             # 開盤價高於最高
    assert realtime._row_ok(dict(r, time="11:00:00"), TODAY, 13 * 60 + 31, close_rule=False)


def test_prev_ok_exdiv_and_price_band():
    q = _cq_row("1101")
    chk = {"checked": 0, "bad": 0}
    assert realtime._prev_ok("1101", q, {"1101": 24.0}, chk) and chk == {"checked": 1, "bad": 0}
    chk = {"checked": 0, "bad": 0}
    assert not realtime._prev_ok("1101", dict(q, prev_raw=23.0), {"1101": 24.0}, chk)    # 除權息參考價：不收、不算錯
    assert chk["bad"] == 0 and chk["checked"] == 0 and chk["exdiv"] == 1
    assert not realtime._prev_ok("1101", dict(q, prev_raw=25.0), {"1101": 24.0}, chk) and chk["bad"] == 1
    chk = {"checked": 0, "bad": 0}
    assert not realtime._prev_ok("1101", dict(q, price=26.6, high=26.6), {"1101": 24.0}, chk)   # 超過 +10.5%
    assert chk["band"] == 1 and chk["bad"] == 0


def test_official_prev_excludes_intraday_base(monkeypatch):
    monkeypatch.setattr("freshness.expected_date", lambda h, now=None, **k: "2026-12-07")
    monkeypatch.setattr(realtime, "now_tpe", lambda: TZ.localize(datetime(2026, 12, 8, 11, 0)))
    uni = _uni(["1101", "1102", "1103"])
    uni[1]["intraday_base"] = True
    uni[2]["phase_unknown"] = True
    assert realtime._official_prev_closes(uni, TODAY) == {"1101": 24.0}


def test_same_time_volume_rules():
    a = {"1101": _mis("1101", volume_lots=5765), "1102": _mis("1102", volume_lots=5765),
         "1103": _mis("1103", volume_lots=5765, price=24.4)}
    b = {"1101": dict(_cq_row("1101"), volume_lots=5768),             # 同秒不同筆：不可比
         "1102": dict(_cq_row("1102"), volume_lots=57650),            # 差 10 倍：單位錯誤
         "1103": dict(_cq_row("1103"), volume_lots=5765)}             # 同量不同價：不符
    chk = realtime._same_time_check(a, b, TODAY)
    assert chk["n"] == 2 and chk["bad"] == 2 and sorted(chk["conf"]) == ["1102", "1103"]


def test_single_conflict_row_dropped_without_demoting(monkeypatch):
    codes = ["1101"] + [f"2{i:03d}" for i in range(20)]
    mis = {c: _mis(c) for c in codes[1:]}
    mis["1101"] = _mis("1101", price=None)                          # MIS 有量缺價：要補
    cn = {c: _cq_row(c) for c in codes}
    cn["1101"] = dict(_cq_row("1101"), time="10:59:00")
    mis["1101"].update(time="10:59:00", price=None)
    # 2000：與 MIS 同秒同量但價格不同 → 確定不符（MIS 有價的代號不會在缺口內；計入不符統計，單檔不降級整個來源）
    cn["2000"] = _cq_row("2000", price=24.4)
    _env(monkeypatch, 11 * 60, mis, cn)
    snap = realtime.snapshot(_uni(codes))
    chk = snap["backup_check"]["cnyes"]
    assert chk["same_time"]["bad"] == 1 and not chk["demoted"]           # 只有 1 檔不符：不停用整個來源
    assert set(snap["quotes_cnyes"]) == {"1101"}


def test_round_crossing_1330_rechecks_before_merge(monkeypatch):
    mis = {"2330": _mis("2330")}
    cn = {"1101": _cq_row("1101", t="13:20:00"), "1102": _cq_row("1102", t="13:30:00")}
    _env(monkeypatch, 13 * 60 + 23, mis, cn)
    seq = iter([13 * 60 + 23] + [13 * 60 + 31] * 20)                  # 審查鉅亨時 13:23，合併前已過 13:30
    monkeypatch.setattr(realtime, "_hm_now", lambda: next(seq))
    monkeypatch.setattr(realtime, "_auction_hit", lambda s, e: False)
    snap = realtime.snapshot(_uni(["2330", "1101", "1102"]))
    # 1102 的 13:30 在 13:23 審查時是「未來時間」被擋；1101 在 13:23 放行、合併前照收盤規則重審剔除
    assert "1101" not in snap["quotes_cnyes"]
    assert snap["backup_check"]["final_recheck"]["after"][0] == 0


def test_auction_hit_uses_whole_interval():
    at = lambda h, m, s=0: TZ.localize(datetime(2026, 12, 8, h, m, s))
    assert realtime._auction_hit(at(13, 24), at(13, 31))               # 兩端都在外、中間跨過集合競價
    assert realtime._auction_hit(at(13, 26), at(13, 27))
    assert not realtime._auction_hit(at(13, 10), at(13, 20))
    assert not realtime._auction_hit(at(13, 31), at(13, 33))


def test_fresh_prices_fugle_needs_official_prev_and_market(monkeypatch):
    monkeypatch.setattr(realtime, "now_tpe", lambda: TZ.localize(datetime(2026, 12, 8, 11, 0)))
    monkeypatch.setattr(realtime, "fetch_mis", lambda pairs, **k: {})
    monkeypatch.setattr(realtime, "_trading_day_open", lambda n=None: True)
    monkeypatch.setattr(realtime, "_known_closed_day", lambda n=None: False)
    row = {"code": "1101", "price": 24.35, "prev_close": 24.0, "prev_raw": 24.0, "volume_lots": 10, "time": "10:59:00",
           "date": TODAY, "high": 24.5, "low": 24.0, "market_src": "TSE"}
    monkeypatch.setattr(realtime, "fetch_fugle", lambda c, *a, **k: dict(row))
    monkeypatch.setattr(realtime, "_off_cache", {"day": TODAY, "map": {"1101": 24.0}, "at": 0})
    assert realtime.fresh_prices([("1101", "TSE")])["prices"] == {"1101": 24.35}
    monkeypatch.setattr(realtime, "_off_cache", {"day": TODAY, "map": {"1101": 23.0}, "at": 0})     # 昨收對不上
    assert realtime.fresh_prices([("1101", "TSE")])["prices"] == {}
    monkeypatch.setattr(realtime, "_off_cache", {"day": "2026-12-07", "map": {"1101": 24.0}, "at": 0})   # 不是今天的底表
    assert realtime.fresh_prices([("1101", "TSE")])["prices"] == {}
    monkeypatch.setattr(realtime, "_off_cache", {"day": TODAY, "map": {"1101": 24.0}, "at": 0})
    row["market_src"] = None                                                                          # 沒標市場
    assert realtime.fresh_prices([("1101", "TSE")])["prices"] == {}
    row["market_src"] = "TSE"
    realtime._demote("fugle", "測試")
    assert realtime.fresh_prices([("1101", "TSE")])["prices"] == {}


def test_fetch_fugle_requires_symbol_and_quota(monkeypatch):
    monkeypatch.setenv("FUGLE_API_KEY", "x")
    sent = []

    class _R:
        status_code = 200

        def json(self):
            return {"date": TODAY, "exchange": "TWSE", "lastTrade": {"price": 25.0, "time": 1}}
    monkeypatch.setattr(realtime.requests, "get", lambda *a, **k: sent.append(1) or _R())
    assert realtime.fetch_fugle("1101") is None                       # 沒標代號：無從確認身分
    monkeypatch.setattr(realtime, "_fugle_calls", realtime.collections.deque([realtime.time.time()] * 60))
    sent.clear()
    st = {}
    assert realtime.fetch_fugle("1101", st) is None and st["status"] == "local_limit" and sent == []


def test_breaker_counts_single_full_timeout_but_not_cut_one(monkeypatch):
    """只換這個模組自己的時鐘，時間在「送出請求」那一刻才前進：別的執行緒或寫紀錄讀時間，不影響結果。"""
    import types
    import requests as _rq
    t = {"now": 100.0, "cost": 9.5}

    class _S:
        def get(self, *a, **k):
            t["now"] += t["cost"]
            raise _rq.Timeout("逾時")
    monkeypatch.setattr(realtime, "_get_session", lambda: _S())
    monkeypatch.setattr(realtime, "_mis_throttle", lambda: None)
    monkeypatch.setattr(realtime, "time", types.SimpleNamespace(time=lambda: t["now"], sleep=lambda s: None))
    realtime._stats.update(mis_consec_fail=0, mis_breaker_until=None)
    # 剩 12 秒：第一次完整逾時（10 秒讀取上限未被壓短），之後來不及重試 → 仍算一次實際失敗
    realtime._fetch_batch(["tse_1101.tw"], deadline=112.0)
    assert realtime._stats["mis_consec_fail"] == 1
    realtime._stats.update(mis_consec_fail=0)
    t.update(now=108.0, cost=4.0)                                      # 剩 4 秒：逾時被壓短，不算
    realtime._fetch_batch(["tse_1101.tw"], deadline=112.0)
    assert realtime._stats["mis_consec_fail"] == 0


def test_index_series_same_minute_keeps_newer_second(monkeypatch):
    import scheduled_jobs

    class _St:
        def __init__(self):
            self.meta = {}

        def get_meta(self, k, d=None):
            return self.meta.get(k, d)

        def set_meta(self, k, v):
            self.meta[k] = v
    st = _St()
    monkeypatch.setattr(realtime, "now_tpe", lambda: TZ.localize(datetime(2026, 12, 8, 11, 1)))
    scheduled_jobs._append_index_series(st, {"indices": {"TAIEX": {"price": 2.0, "date": TODAY, "time": "11:00:50"}}})
    scheduled_jobs._append_index_series(st, {"indices": {"TAIEX": {"price": 1.0, "date": TODAY, "time": "11:00:05"}}})
    assert [p[:2] for p in st.meta["index_intraday"]["series"]["TAIEX"]] == [["11:00", 2.0]]


def test_fetch_indices_prefers_newer_cnyes_over_lagging_mis(monkeypatch):
    monkeypatch.setattr(realtime, "now_tpe", lambda: TZ.localize(datetime(2026, 12, 8, 11, 0)))
    monkeypatch.setattr(realtime, "_mis_breaker_open", lambda: False)
    monkeypatch.setattr(realtime, "_mis_throttle", lambda: None)

    class _R:
        status_code = 200

        def __init__(self, ex):
            self.ex = ex

        def json(self):
            return {"msgArray": [{"c": c, "n": "x", "z": "100", "y": "99", "t": "09:01:00",
                                  "d": "20261208", "h": "101", "l": "98", "o": "99", "v": "1"}
                                 for c in ("t00", "o00") if c in self.ex]}

    class _S:
        def get(self, url, params=None, **k):
            return _R(params["ex_ch"])
    monkeypatch.setattr(realtime, "_get_session", lambda: _S())
    monkeypatch.setattr(realtime, "parse_mis_row", lambda r: {"code": r["c"], "price": 100.0, "prev_close": 99.0, "change": 1.0,
                                                              "change_pct": 1.0, "high": 101, "low": 98,
                                                              "time": r["t"], "date": TODAY})
    monkeypatch.setattr(cq, "fetch_indices", lambda today, deadline=None: {
        "TAIEX": {"price": 110.0, "prev_close": 99.0, "date": TODAY, "time": "10:59:30", "source": cq.SOURCE},
        "OTC": {"price": 120.0, "prev_close": 99.0, "date": TODAY, "time": "11:05:00", "source": cq.SOURCE}})   # 未來時間：不收
    out = realtime.fetch_indices()
    assert out["TAIEX"]["price"] == 110.0 and out["OTC"]["price"] == 100.0


def test_cnyes_all_rows_unusable_not_reported_ok(monkeypatch):
    monkeypatch.setenv("CNYES_FALLBACK", "1")
    monkeypatch.setattr(cq, "_get", lambda sess, syms, end=None: [{}])
    cq.fetch(["1101"], TODAY, realtime.time.time() + 30)
    assert cq._stats["last_mode"] == "bad"


def test_overview_uses_newer_index_last_and_pulse_keeps_today_data_date(monkeypatch):
    import app as app_mod
    import protect
    from state_store import store
    monkeypatch.setattr(realtime, "now_tpe", lambda: TZ.localize(datetime(2026, 12, 8, 11, 0)))
    monkeypatch.setattr(realtime, "market_open", lambda *a: True)
    store.set_meta("intraday_snapshot", {"at": realtime.time.time(), "indices": {
        "TAIEX": {"price": 38100.0, "prev_close": 37900.0, "date": TODAY, "time": "10:50:00", "source": cq.SOURCE}}})
    store.set_meta("index_last", {"TAIEX": {"price": 38200.0, "prev_close": 37900.0, "date": TODAY, "time": "11:00:00"}})
    c = app_mod.app.test_client()
    with app_mod.app.test_request_context("/api/intraday/overview"):
        j = app_mod.api_intraday_overview.__wrapped__().get_json() if hasattr(app_mod.api_intraday_overview, "__wrapped__") \
            else app_mod.api_intraday_overview().get_json()
    assert j["indices"]["TAIEX"]["price"] == 38200.0                     # 市場總覽卡片不倒退到 10:50
    # 收盤後：快照是今天的官方日線（data_date 今天），證交所歷史只到昨天 → 不可被昨天蓋掉
    monkeypatch.setattr(realtime, "market_open", lambda *a: False)
    store.set_meta("intraday_snapshot", {"indices": {"TAIEX": {"price": 38300.0, "prev_close": 37900.0, "stale": True,
                                                               "data_date": TODAY}}})
    store.set_meta("index_last", {})
    monkeypatch.setattr("data_fetcher.twse_index_history", lambda n: [["2026-12-05", 0, 0, 0, 37900.0],
                                                                      ["2026-12-07", 0, 0, 0, 38000.0]])
    protect.clear_cache()
    app_mod._RESP_CACHE.clear()
    j = c.get("/api/public/pulse").get_json()
    assert j["price"] == 38300.0


def test_take_snapshot_saves_only_rows_after_1330_before_1340(monkeypatch):
    import scheduled_jobs

    class _St:
        def __init__(self):
            self.meta = {}

        def get_meta(self, k, d=None):
            return self.meta.get(k, d)

        def set_meta(self, k, v):
            self.meta[k] = v
    st = _St()
    import state_store
    monkeypatch.setattr(state_store, "store", st)
    monkeypatch.setattr(realtime, "now_tpe", lambda: TZ.localize(datetime(2026, 12, 8, 13, 35)))
    row = lambda t: [24.35, 24.0, 10, t, TODAY, None, None, 24.1, 24.5, 24.0]
    quotes = {f"L{i}": row("13:30:00") for i in range(9)}
    quotes["E"] = row("13:24:00")
    snap = {"n_req": 10, "n_ok": 10, "n_mis": 10, "secs": 1, "quotes": quotes, "indices": {}, "at": 1.0}
    monkeypatch.setattr(realtime, "snapshot", lambda uni: snap)
    monkeypatch.setattr(realtime, "quality_check", lambda *a, **k: {})
    monkeypatch.setattr("stock_universe.build_full_universe", lambda *a, **k: [])
    monkeypatch.setattr(scheduled_jobs, "_mis_low_check", lambda *a: None)
    scheduled_jobs._take_snapshot(save_live=False, save_bars=True)
    assert set(st.meta["day_bars_mis"]["bars"]) == {f"L{i}" for i in range(9)}    # E 還停在 13:24：留給 13:40 補抓


# ── Claude 審查第 9 輪 ──
def test_fetch_fugle_uses_reference_price_exdiv_rejected(monkeypatch):
    monkeypatch.setenv("FUGLE_API_KEY", "x")
    monkeypatch.setattr(realtime, "_fugle_calls", realtime.collections.deque())
    us = lambda h, m: _ep(h, m) * 1_000_000
    body = {"symbol": "1101", "date": TODAY, "lastTrade": {"price": 23.2, "time": us(11, 0)},
            "previousClose": 24.0, "referencePrice": 23.0, "exchange": "TWSE", "total": {"tradeVolume": 10}}

    class _R:
        status_code = 200

        def __init__(self, b):
            self.b = b

        def json(self):
            return self.b
    monkeypatch.setattr(realtime.requests, "get", lambda *a, **k: _R(body))
    q = realtime.fetch_fugle("1101")
    assert q["prev_close"] == 23.0 and q["change_pct"] == 0.87          # 以參考價計算（官方口徑）
    chk = {"checked": 0, "bad": 0}
    assert not realtime._prev_ok("1101", q, {"1101": 24.0}, chk) and chk["exdiv"] == 1   # 除權息日不採用
    monkeypatch.setattr(realtime.requests, "get", lambda *a, **k: _R({k_: v for k_, v in body.items() if k_ != "referencePrice"}))
    q = realtime.fetch_fugle("1101")
    assert q["prev_close"] is None and q["change_pct"] is None          # 沒有參考價：不拿未調整昨收冒充
    assert not realtime._prev_ok("1101", q, {"1101": 24.0}, {"checked": 0, "bad": 0})


def test_stale_batch_gate():
    start = TZ.localize(datetime(2026, 12, 8, 11, 30))
    stuck = {f"1{i:03d}": dict(_mis(f"1{i:03d}"), time="09:30:00", volume_lots=1000) for i in range(30)}
    assert "停滯" in realtime._stale_batch(stuck, start, TODAY)
    fresh = {c: dict(q, time="11:29:40") for c, q in stuck.items()}
    assert realtime._stale_batch(fresh, start, TODAY) is None
    few = dict(list(stuck.items())[:4])
    assert realtime._stale_batch(few, start, TODAY) is None              # 活躍股太少：無從判斷
    thin = {c: dict(q, volume_lots=50) for c, q in stuck.items()}
    assert realtime._stale_batch(thin, start, TODAY) is None             # 冷門股最後成交本來就可能很久以前
    assert realtime._stale_batch(stuck, TZ.localize(datetime(2026, 12, 8, 13, 26)), TODAY) is None   # 收盤集合競價後不判斷


def test_snapshot_skips_stale_cnyes_batch(monkeypatch):
    codes = [f"1{i:03d}" for i in range(30)]
    cn = {c: _cq_row(c, t="09:30:00") for c in codes}
    _env(monkeypatch, 11 * 60 + 30, {}, cn)
    snap = realtime.snapshot(_uni(codes))
    assert not snap.get("quotes_cnyes") and "停滯" in snap["backup_check"]["cnyes"]["skipped"]


def test_breaker_counts_real_failure_when_no_time_to_retry(monkeypatch):
    clock = {"t": 100.0}
    monkeypatch.setattr(realtime.time, "time", lambda: clock["t"])
    monkeypatch.setattr(realtime.time, "sleep", lambda s: None)
    monkeypatch.setattr(realtime, "_mis_throttle", lambda: None)
    monkeypatch.setattr(realtime, "_mis_breaker_open", lambda: False)
    monkeypatch.setitem(realtime._stats, "mis_consec_fail", 0)

    class _S:
        def get(self, *a, **k):
            clock["t"] = 111.0                                          # 第一次：HTTP 503，之後只剩 0.5 秒
            r = type("R", (), {"status_code": 503, "close": lambda self: None})()
            return r
    monkeypatch.setattr(realtime, "_get_session", lambda: _S())
    realtime._fetch_batch(["tse_1101.tw"], deadline=111.5)
    assert realtime._stats["mis_consec_fail"] == 1                     # 來不及重試也要計入真正的失敗


def test_same_time_small_volume_not_unit_error():
    a = {"1101": _mis("1101", volume_lots=1)}
    b = {"1101": dict(_cq_row("1101"), volume_lots=2)}
    chk = realtime._same_time_check(a, b, TODAY)
    assert chk["n"] == 0 and chk["bad"] == 0                            # 1 對 2 張：不可比，不判單位錯誤


def test_cnyes_no_limit_fields_prev_blank():
    q = cq.parse_row(_raw("00679B", lu=None, ld=None, kind="ETF"), TODAY)
    assert q and q["prev_close"] is None and q["prev_raw"] == 24.0 and q.get("change") is None


def test_pulse_returns_data_date_for_daily_fallback(monkeypatch):
    import app as app_mod
    from state_store import store
    monkeypatch.setattr(realtime, "now_tpe", lambda: TZ.localize(datetime(2026, 12, 8, 11, 0)))
    monkeypatch.setattr(realtime, "market_open", lambda: True)
    store.set_meta("intraday_snapshot", {"date": TODAY, "at": 0, "indices": {
        "TAIEX": {"price": 38000.0, "prev_close": 37900.0, "date": None, "data_date": "2026-12-05",
                  "stale": True, "source": "證交所日線"}}})
    store.set_meta("index_last", {})
    j = app_mod.app.test_client().get("/api/public/pulse").get_json()
    assert j["date"] == "2026-12-05" and j["stale"] is True


# ── Codex 審查第 9 輪（第 10 輪修正） ──
def test_parse_mis_row_trade_price_needs_trade_time():
    base = {"c": "1101", "n": "x", "ex": "tse", "z": "-", "y": "24.0", "d": "20261208", "t": "13:30:00", "v": "100"}
    q = realtime.parse_mis_row(dict(base, trade={"z": "24.35"}))
    assert q["price"] == 24.35 and q["time"] is None           # 價格取自最近成交卻沒有成交時間：不拿這一盤的 t 冒充
    q = realtime.parse_mis_row(dict(base, trade={"z": "24.35", "t": "11:02:03"}))
    assert q["time"] == "11:02:03"
    q = realtime.parse_mis_row(dict(base, z="24.4"))
    assert q["time"] == "13:30:00"


def test_prev_ok_rejects_ref_mismatch_without_counting_bad():
    q = _cq_row("1101", ref_mismatch=True)
    chk = {"checked": 0, "bad": 0}
    assert not realtime._prev_ok("1101", q, {"1101": 24.0}, chk)
    assert chk["bad"] == 0 and chk["exdiv"] == 1
    # 昨收本身就不符時照舊算來源錯誤（ref_mismatch 不能拿來掩護錯的昨收）
    chk = {"checked": 0, "bad": 0}
    assert not realtime._prev_ok("1101", dict(q, prev_raw=25.0), {"1101": 24.0}, chk) and chk["bad"] == 1


def test_cnyes_and_yahoo_flag_ref_mismatch():
    q = cq.parse_row(_raw("1101", prev=24.0, lu=25.3, ld=20.7), TODAY)      # 漲跌停由 23.0 推得：今天參考價≠昨收
    assert q["ref_mismatch"] is True
    assert cq.parse_row(_raw("1101"), TODAY)["ref_mismatch"] is False


def test_get_quote_fugle_today_needs_checks(monkeypatch):
    monkeypatch.setattr(realtime, "now_tpe", lambda: TZ.localize(datetime(2026, 12, 8, 11, 0)))
    monkeypatch.setattr(realtime, "fetch_mis", lambda pairs, **k: {})
    monkeypatch.setattr(realtime, "_cache", {})
    monkeypatch.setattr(realtime, "_bk_health", {k: dict(v, demoted_until=0) for k, v in realtime._bk_health.items()})
    monkeypatch.setattr(realtime, "_off_cache", {"day": TODAY, "map": {"1101": 24.0}, "at": 0})
    row = {"code": "1101", "price": 24.35, "prev_close": 24.0, "prev_raw": 24.0, "volume_lots": 10, "time": "10:59:00",
           "date": TODAY, "high": 24.5, "low": 24.0, "market_src": "TSE"}
    monkeypatch.setattr(realtime, "fetch_fugle", lambda c, *a, **k: dict(row))
    assert realtime.get_quote("1101", "TSE")["price"] == 24.35
    realtime._cache.clear()
    assert realtime.get_quote("1101", "OTC") is None                         # 市場不符
    realtime._cache.clear()
    row["market_src"] = "OTC"
    assert realtime.get_quote("1101")["market_src"] == "OTC"                 # 底表不知道市場：來源有標就可用
    realtime._cache.clear()
    row["market_src"] = "TSE"
    monkeypatch.setattr(realtime, "_off_cache", {"day": TODAY, "map": {"1101": 23.0}, "at": 0})
    assert realtime.get_quote("1101", "TSE") is None                         # 昨收對不上官方
    realtime._cache.clear()
    monkeypatch.setattr(realtime, "_off_cache", {"day": TODAY, "map": {"1101": 24.0}, "at": 0})
    assert realtime.get_quote("1101", "TSE") is not None
    realtime._cache.clear()
    row["time"] = "11:30:00"                                                 # 未來時間
    assert realtime.get_quote("1101", "TSE") is None


def test_is_timeout_sees_wrapped_read_timeout():
    import socket
    import requests

    class ReadTimeoutError(Exception):
        pass
    inner = ReadTimeoutError("read timed out")
    wrapped = requests.ConnectionError(inner)
    assert realtime._is_timeout(wrapped)
    try:
        try:
            raise socket.timeout("x")
        except socket.timeout as e:
            raise requests.ConnectionError("conn") from e
    except requests.ConnectionError as e:
        assert realtime._is_timeout(e)
    assert realtime._is_timeout(requests.Timeout("t"))
    assert not realtime._is_timeout(requests.ConnectionError("refused"))
    assert not realtime._is_timeout(ValueError("x"))


def test_yahoo_partial_list_response_reports_missing_codes(monkeypatch):
    monkeypatch.setattr(yq, "_block", {"until": 0.0, "why": None})
    monkeypatch.setattr(yq, "_inflight", {"n": 0})

    class _R:
        status_code = 200

        def __init__(self, js):
            self.js = js
            self.text = json.dumps(js)
            self.headers = {}

        def json(self):
            return self.js
    t = "2026-12-08T03:00:00Z"
    row = {"symbol": "1101.TW", "symbolName": "x", "price": {"raw": "24.35"}, "regularMarketPreviousClose": {"raw": "24.00"},
           "regularMarketOpen": {"raw": "24.1"}, "regularMarketDayHigh": {"raw": "24.5"}, "regularMarketDayLow": {"raw": "24.0"},
           "limitUpPrice": {"raw": "26.4"}, "limitDownPrice": {"raw": "21.6"}, "regularMarketTime": t, "volume": "5765000"}
    monkeypatch.setattr(yq, "_get", lambda sess, url, end: _R([row]))
    monkeypatch.setattr(yq, "_json", lambda r: r.js)

    class _P:
        def wait(self):
            pass
    out, st = {}, {"fails": 0}
    import time as _t
    failed = yq._by_symbols(None, _P(), TODAY, {"1101", "1102"}, {}, out, _t.time() + 60, st)
    assert "1102" in failed and "1101" not in failed                     # 沒回來的代號交給類股掃描


def test_backfill_settled_uses_request_time_not_finish_time(monkeypatch):
    """13:39 送出、13:41 才完成的補抓：仍視為未定案，成交時間早於 13:30 的列不補（Codex 12/08 第 9 輪）。"""
    from datetime import timezone
    from tests.test_codex_fetch_1204 import _bf_setup, _q, _ts_tpe
    meta = {"day_bars_mis": {"date": "2026-12-04", "n": 2, "n_req": 4,
                             "bars": {"A": [1, 2, 0.5, 1.5, 3], "B": [1, 1, 1, 1, 1]}},
            "intraday_snapshot": {"quotes": _SETTLED_Q, "at": _ts_tpe("13:35"), "n_stock_req": 4, "coverage": 0.95}}
    A, st, asked = _bf_setup(monkeypatch, meta, {})
    clock = {"hm": (13, 39)}
    monkeypatch.setattr(realtime, "now_tpe", lambda: TZ.localize(datetime(2026, 12, 4, *clock["hm"])))

    def _fm(pairs, **k):
        clock["hm"] = (13, 41)
        return {"C": _q(time="13:24:00"), "D": _q(time="13:30:00")}
    monkeypatch.setattr(realtime, "fetch_mis", _fm)
    assert A._backfill_final_bars("2026-12-04") is True
    assert set(st.meta["day_bars_mis"]["bars"]) == {"A", "B", "D"}


def test_take_snapshot_settled_uses_started_at(monkeypatch):
    import scheduled_jobs

    class _St:
        def __init__(self):
            self.meta = {}

        def get_meta(self, k, d=None):
            return self.meta.get(k, d)

        def set_meta(self, k, v):
            self.meta[k] = v
    st = _St()
    import state_store
    monkeypatch.setattr(state_store, "store", st)
    monkeypatch.setattr(realtime, "now_tpe", lambda: TZ.localize(datetime(2026, 12, 8, 13, 41)))
    row = lambda t: [24.35, 24.0, 10, t, TODAY, None, None, 24.1, 24.5, 24.0]
    quotes = {f"L{i}": row("13:30:00") for i in range(9)}
    quotes["E"] = row("13:24:00")
    snap = {"n_req": 10, "n_ok": 10, "n_mis": 10, "secs": 1, "quotes": quotes, "indices": {},
            "started_at": _ep(13, 39), "at": _ep(13, 41)}
    monkeypatch.setattr(realtime, "snapshot", lambda uni: snap)
    monkeypatch.setattr(realtime, "quality_check", lambda *a, **k: {})
    monkeypatch.setattr("stock_universe.build_full_universe", lambda *a, **k: [])
    monkeypatch.setattr(scheduled_jobs, "_mis_low_check", lambda *a: None)
    scheduled_jobs._take_snapshot(save_live=False, save_bars=True)
    assert set(st.meta["day_bars_mis"]["bars"]) == {f"L{i}" for i in range(9)}    # 13:39 送出：E 不當收盤
    st.meta.clear()
    snap["started_at"] = _ep(13, 40, 5)
    scheduled_jobs._take_snapshot(save_live=False, save_bars=True)
    assert "E" in st.meta["day_bars_mis"]["bars"]                                  # 13:40 以後送出：已全部定案


# ── Codex 第 10 輪＋Claude 審查第 10 輪（第 11 輪修正） ──
def test_bar_ok_rejects_inconsistent_ohlc():
    assert realtime.bar_ok(100, 103, 98, 101, 1000)
    assert not realtime.bar_ok(100, 103, 98, 105, 1000)                 # 收盤高於最高
    assert not realtime.bar_ok(97, 103, 98, 101, 1000)                  # 開盤低於最低
    assert not realtime.bar_ok(100, 103, 98, 101, None)
    assert not realtime.bar_ok(0, 103, 98, 101, 1)


def test_take_snapshot_skips_unknown_time_and_inconsistent_bars(monkeypatch):
    import scheduled_jobs

    class _St:
        def __init__(self):
            self.meta = {}

        def get_meta(self, k, d=None):
            return self.meta.get(k, d)

        def set_meta(self, k, v):
            self.meta[k] = v
    st = _St()
    import state_store
    monkeypatch.setattr(state_store, "store", st)
    monkeypatch.setattr(realtime, "now_tpe", lambda: TZ.localize(datetime(2026, 12, 8, 13, 45)))
    row = lambda t, c=24.35, h=24.5: [c, 24.0, 10, t, TODAY, None, None, 24.1, h, 24.0]
    quotes = {f"L{i}": row("13:30:00") for i in range(10)}
    quotes["N"] = row(None)                                                # 成交時間不明
    quotes["X"] = row("13:30:00", c=25.0, h=24.5)                          # 收盤高於最高
    snap = {"n_req": 12, "n_ok": 12, "n_mis": 12, "secs": 1, "quotes": quotes, "indices": {},
            "started_at": _ep(13, 45), "at": _ep(13, 45)}
    monkeypatch.setattr(realtime, "snapshot", lambda uni: snap)
    monkeypatch.setattr(realtime, "quality_check", lambda *a, **k: {})
    monkeypatch.setattr("stock_universe.build_full_universe", lambda *a, **k: [])
    monkeypatch.setattr(scheduled_jobs, "_mis_low_check", lambda *a: None)
    scheduled_jobs._take_snapshot(save_live=False, save_bars=True)
    assert set(st.meta["day_bars_mis"]["bars"]) == {f"L{i}" for i in range(10)}


def test_backfill_skips_unknown_time_after_1340(monkeypatch):
    from tests.test_codex_fetch_1204 import _bf_setup, _q, _ts_tpe
    meta = {"day_bars_mis": {"date": "2026-12-04", "n": 3, "n_req": 4,
                             "bars": {"A": [1, 2, 0.5, 1.5, 3], "B": [1, 1, 1, 1, 1], "C": [1, 1, 1, 1, 1]}},
            "intraday_snapshot": {"quotes": _SETTLED_Q, "at": _ts_tpe("13:35"), "n_stock_req": 4, "coverage": 0.95}}
    A, st, asked = _bf_setup(monkeypatch, meta, {"D": _q(time=None)})
    monkeypatch.setattr(realtime, "now_tpe", lambda: TZ.localize(datetime(2026, 12, 4, 13, 45)))
    assert A._backfill_final_bars("2026-12-04") is True
    assert "D" not in st.meta["day_bars_mis"]["bars"]


def test_get_quote_rejects_future_dated_fugle(monkeypatch):
    monkeypatch.setattr(realtime, "now_tpe", lambda: TZ.localize(datetime(2026, 12, 8, 11, 0)))
    monkeypatch.setattr(realtime, "fetch_mis", lambda pairs, **k: {})
    monkeypatch.setattr(realtime, "_cache", {})
    row = {"code": "1101", "price": 24.35, "prev_close": 24.0, "prev_raw": 24.0, "volume_lots": 10, "time": "10:59:00",
           "date": "2026-12-09", "market_src": "TSE"}
    monkeypatch.setattr(realtime, "fetch_fugle", lambda c, *a, **k: dict(row))
    assert realtime.get_quote("1101", "TSE") is None
    realtime._cache.clear()
    row["date"] = "2026-12-05"                                             # 較舊的日期照實帶回（畫面標日期）
    assert realtime.get_quote("1101", "TSE")["date"] == "2026-12-05"


def test_row_fresh_rejects_single_stale_active_stock():
    start = TZ.localize(datetime(2026, 12, 8, 11, 0))
    assert not realtime._row_fresh({"volume_lots": 800, "time": "10:00:00"}, start)
    assert realtime._row_fresh({"volume_lots": 800, "time": "10:55:00"}, start)
    assert realtime._row_fresh({"volume_lots": 100, "time": "10:00:00"}, start)          # 冷門股：最後成交本來就可能很久以前
    assert realtime._row_fresh({"volume_lots": 800, "time": "10:00:00"}, TZ.localize(datetime(2026, 12, 8, 13, 35)))


def test_no_limits_means_reference_unverified():
    q = cq.parse_row(_raw("1101", lu=None, ld=None), TODAY)
    assert q["ref_mismatch"] is True
    chk = {"checked": 0, "bad": 0}
    assert not realtime._prev_ok("1101", q, {"1101": 24.0}, chk) and chk["checked"] == 0 and chk["exdiv"] == 1
    from tests.test_yahoo_fallback_1208 import _row
    y = dict(_row("1101.TW"))
    y.pop("limitUpPrice"); y.pop("limitDownPrice")
    assert yq.parse_row(y, TODAY)["ref_mismatch"] is True
    assert cq.parse_row(_raw("00679B"), TODAY)["volume_lots"] is None        # 債券 ETF 量單位未驗證：留空


def test_cnyes_indices_rejected_when_fetched_during_auction(monkeypatch):
    t = _ep(13, 24, 29)
    monkeypatch.setattr(cq, "_get", lambda *a, **k: [{"0": "TWS:TSE01:INDEX", "200007": t, "6": 23010, "21": 23000}])
    monkeypatch.setattr(cq, "_hm_now", lambda: 13 * 60 + 27)
    monkeypatch.setenv("CNYES_FALLBACK", "1")
    assert cq.fetch_indices(TODAY) == {}
    monkeypatch.setattr(cq, "_hm_now", lambda: 13 * 60 + 20)
    assert cq.fetch_indices(TODAY)["TAIEX"]["price"] == 23010


def test_fetch_indices_after_close_keeps_mis_final(monkeypatch):
    monkeypatch.setattr(realtime, "now_tpe", lambda: TZ.localize(datetime(2026, 12, 8, 13, 36)))
    monkeypatch.setattr(realtime, "_mis_breaker_open", lambda: False)
    monkeypatch.setattr(realtime, "_mis_throttle", lambda: None)

    class _R:
        status_code = 200

        def json(self):
            return {"msgArray": [{"c": "t00", "t": "13:30:00"}, {"c": "o00", "t": "13:30:00"}]}   # 兩個指數同一請求

    class _S:
        def get(self, url, params=None, **k):
            return _R()
    monkeypatch.setattr(realtime, "_get_session", lambda: _S())
    monkeypatch.setattr(realtime, "parse_mis_row", lambda r: {"code": r.get("c"), "price": 23000.0, "prev_close": 22900.0, "change": 100.0,
                                                              "change_pct": 0.44, "high": 23050, "low": 22900,
                                                              "time": "13:30:00", "date": TODAY})
    asked = []
    monkeypatch.setattr(cq, "fetch_indices", lambda today, deadline=None: asked.append(1) or {
        "TAIEX": {"price": 23012.5, "date": TODAY, "time": "13:35:00", "source": cq.SOURCE}})
    out = realtime.fetch_indices()
    assert out["TAIEX"]["price"] == 23000.0 and not out["TAIEX"].get("source") and asked == []


def test_index_last_mis_final_beats_backup(monkeypatch):
    import scheduled_jobs

    class _St:
        def __init__(self):
            self.meta = {"index_last": {"TAIEX": {"price": 23012.5, "date": TODAY, "time": "13:35:00", "source": cq.SOURCE}}}

        def get_meta(self, k, d=None):
            return self.meta.get(k, d)

        def set_meta(self, k, v):
            self.meta[k] = v
    st = _St()
    import state_store
    monkeypatch.setattr(state_store, "store", st)
    monkeypatch.setattr(realtime, "now_tpe", lambda: TZ.localize(datetime(2026, 12, 8, 13, 50)))
    snap = {"n_req": 0, "n_ok": 0, "secs": 1, "quotes": {}, "indices": {
        "TAIEX": {"price": 23000.0, "date": TODAY, "time": "13:30:00"}}}
    monkeypatch.setattr(realtime, "snapshot", lambda uni: snap)
    monkeypatch.setattr(realtime, "quality_check", lambda *a, **k: {})
    monkeypatch.setattr("stock_universe.build_full_universe", lambda *a, **k: [])
    monkeypatch.setattr(scheduled_jobs, "_mis_low_check", lambda *a: None)
    scheduled_jobs._take_snapshot(save_live=True)
    assert st.meta["index_last"]["TAIEX"]["price"] == 23000.0                  # 官方收盤取代備援
    series = st.meta["index_intraday"]["series"]["TAIEX"]
    assert series[-1][:2] == ["13:30", 23000.0]


# ── Codex 12/08 第 11 輪 ──────────────────────────────────────────
def test_round11_hms_and_final_bar_time():
    import realtime
    from datetime import datetime
    assert realtime.hms_sec("13:30:00") == 48600 and realtime.hms_sec("13:3a:00") is None
    assert realtime.hms_sec("25:00:00") is None and realtime.hms_sec("13:60:00") is None and realtime.hms_sec("") is None
    now = datetime(2026, 12, 8, 13, 45)
    ok = realtime.final_bar_time_ok
    assert ok("13:30:00", False, 9000, now=now)                       # 13:30 以後照收
    assert not ok("13:20:00", False, 10, now=now)                     # 13:40 前，早於 13:30 不收
    assert ok("13:20:00", True, 10, now=now)                          # 13:40 後冷門股照收
    assert not ok("13:20:00", True, 9000, 100, 110, 90, now=now)      # 13:40 後活躍股早於 13:30 不收（收盤前快取）
    assert not ok("13:20:00", True, 9000, 110, 110, 90, now=now)      # 鎖漲停也不例外（第 12 輪：無法證明收盤沒有撮合，留缺）
    assert not ok("13:50:00", True, 10, now=now)                      # 晚於現在
    assert not ok("08:59:00", True, 10, now=now) and not ok("1330", True, 10, now=now)


def test_round11_mis_close_done_rejects_bad_time():
    import realtime
    rows = {str(i): {"price": 10, "time": "zz:zz:zz", "date": "2026-12-08"} for i in range(10)}
    assert not realtime.mis_close_done(rows, "2026-12-08")
    rows = {str(i): {"price": 10, "time": "13:30:00", "date": "2026-12-08"} for i in range(10)}
    assert realtime.mis_close_done(rows, "2026-12-08")


def test_round11_backfill_active_precl_cache_skipped(monkeypatch):
    """活躍股不足 5 檔時，13:40 後回收盤前快取（13:20）的活躍股不可寫進定案日 K。"""
    import scheduled_jobs, realtime, time as _t
    from datetime import datetime
    import state_store, stock_universe
    today = "2026-12-08"

    class St:
        def __init__(self):
            self.d = {"day_bars_mis": {"date": today, "bars": {"9999": [1, 1, 1, 1, 1]}, "n_req": 3},
                      "intraday_snapshot": {"at": 0, "quotes": {f"Z{i}": [10, 10, 1, "13:30:00", today] for i in range(10)}}}
        def get_meta(self, k, default=None): return self.d.get(k, default)
        def set_meta(self, k, v): self.d[k] = v
    st = St()
    from datetime import timezone, timedelta
    st.d["intraday_snapshot"]["at"] = datetime(2026, 12, 8, 13, 36, tzinfo=timezone(timedelta(hours=8))).timestamp()
    monkeypatch.setattr(state_store, "store", st)
    monkeypatch.setattr(realtime, "snap_quality", lambda *a, **k: 1.0)
    monkeypatch.setattr(stock_universe, "build_full_universe", lambda: [{"code": "9999"}, {"code": "2330"}, {"code": "1101"}])
    monkeypatch.setattr(realtime, "now_tpe", lambda: datetime(2026, 12, 8, 13, 45))
    q = lambda t, v, p=100: {"date": today, "price": p, "open": 99, "high": 101, "low": 98, "volume_lots": v, "time": t,
                             "limit_up": 110, "limit_down": 90}
    monkeypatch.setattr(realtime, "fetch_mis", lambda pairs, deadline=None: {"2330": q("13:20:00", 30000), "1101": q("13:10:00", 50)})
    assert scheduled_jobs._backfill_final_bars(today) is True
    bars = st.d["day_bars_mis"]["bars"]
    assert "2330" not in bars and "1101" in bars


def test_round11_index_rank_prefers_official_final():
    import realtime
    off = {"date": "2026-12-08", "price": 23000, "time": "13:30:00"}
    cn = {"date": "2026-12-08", "price": 23010, "time": "13:33:10", "source": "cnyes"}
    assert realtime.index_rank(off) > realtime.index_rank(cn)
    assert realtime.index_rank({"date": "2026-12-09", "price": 1, "time": "09:01:00", "source": "cnyes"}) > realtime.index_rank(off)


def test_round11_series_official_final_not_overridden(monkeypatch):
    import scheduled_jobs, realtime
    from datetime import datetime
    monkeypatch.setattr(realtime, "now_tpe", lambda: datetime(2026, 12, 8, 13, 45))

    class St:
        def __init__(self): self.d = {}
        def get_meta(self, k, default=None): return self.d.get(k, default)
        def set_meta(self, k, v): self.d[k] = v
    st = St()
    scheduled_jobs._append_index_series(st, {"indices": {"TAIEX": {"date": "2026-12-08", "price": 23000, "time": "13:30:00"}}})
    scheduled_jobs._append_index_series(st, {"indices": {"TAIEX": {"date": "2026-12-08", "price": 23010, "time": "13:35:00", "source": "cnyes"}}})
    assert st.d["index_intraday"]["series"]["TAIEX"][-1][:2] == ["13:30", 23000]   # 備援值不進分時線


def test_round11_fresh_windows_cover_1324():
    import realtime
    from datetime import datetime
    q = {"volume_lots": 9000, "time": "13:05:00", "date": "2026-12-08"}
    assert not realtime._row_fresh(q, datetime(2026, 12, 8, 13, 24, 20))   # 13:24:00～13:24:30 不再有空檔


# ── Codex 12/08 第 12 輪 ──────────────────────────────────────────
def test_round12_hms_ascii_only():
    import realtime
    assert realtime.hms_sec("13:3²:00") is None and realtime.hms_sec("１３:30:00") is None


def test_round12_index_fresh():
    import realtime
    from datetime import datetime
    n = datetime(2026, 12, 8, 11, 30)
    assert realtime.index_fresh({"date": "2026-12-08", "time": "11:25:00"}, n)
    assert not realtime.index_fresh({"date": "2026-12-08", "time": "09:10:00"}, n)       # 同日但落後 10 分鐘以上
    assert not realtime.index_fresh({"date": "2026-12-08", "time": "11:31:00"}, n)       # 晚於現在
    assert not realtime.index_fresh({"date": "2026-12-08", "time": "11:25:00", "stale": True}, n)
    assert realtime.index_fresh({"date": "2026-12-08", "time": "13:30:00"}, datetime(2026, 12, 8, 14, 0))


def test_round12_backfill_requires_snapshot_settled_and_no_time_regress(monkeypatch):
    import scheduled_jobs, realtime, state_store, stock_universe
    from datetime import datetime, timezone, timedelta
    today = "2026-12-08"

    class St:
        def __init__(self, quotes):
            self.d = {"day_bars_mis": {"date": today, "bars": {"9999": [1, 1, 1, 1, 1]}, "n_req": 3},
                      "intraday_snapshot": {"quotes": quotes,
                                            "at": datetime(2026, 12, 8, 13, 36, tzinfo=timezone(timedelta(hours=8))).timestamp()}}
        def get_meta(self, k, default=None): return self.d.get(k, default)
        def set_meta(self, k, v): self.d[k] = v
    monkeypatch.setattr(realtime, "snap_quality", lambda *a, **k: 1.0)
    monkeypatch.setattr(stock_universe, "build_full_universe", lambda: [{"code": "9999"}, {"code": "1101"}, {"code": "1102"}])
    monkeypatch.setattr(realtime, "now_tpe", lambda: datetime(2026, 12, 8, 13, 45))
    q = lambda t: {"date": today, "price": 100, "open": 99, "high": 101, "low": 98, "volume_lots": 50, "time": t}
    monkeypatch.setattr(realtime, "fetch_mis", lambda pairs, deadline=None: {"1101": q("13:10:00"), "1102": q("13:10:00")})
    # 盤後快照多數列仍在 13:30 前：MIS 收盤沒確認，不走補抓
    st = St({f"Z{i}": [10, 10, 1, "13:20:00", today] for i in range(10)})
    monkeypatch.setattr(state_store, "store", st)
    assert scheduled_jobs._backfill_final_bars(today) is False
    # 已確認收盤，但 1102 在快照裡的成交時間（13:15）比補抓的（13:10）晚：補抓的是舊快取，不收
    qs = {f"Z{i}": [10, 10, 1, "13:30:00", today] for i in range(10)}
    qs["1102"] = [100, 100, 50, "13:15:00", today]
    st = St(qs)
    monkeypatch.setattr(state_store, "store", st)
    assert scheduled_jobs._backfill_final_bars(today) is True
    bars = st.d["day_bars_mis"]["bars"]
    assert "1101" in bars and "1102" not in bars


def test_round12_cnyes_index_rejected_on_prev_mismatch_or_stale():
    from pathlib import Path
    src = Path("realtime.py").read_text(encoding="utf-8")
    assert "if not index_fresh(v, _n):" in src and "if k in out and not (_mp and _cp and abs(float(_mp) - float(_cp)) <= 0.005):" in src


def test_round12_overview_marks_index_final_official():
    from pathlib import Path
    from tests._appsrc import app_source
    src = app_source()          # 12/20 路由拆到 routes/，改讀 app 全部原始碼
    assert "final_official=realtime.index_final_official(v)" in src and "or not realtime.index_fresh(v)" in src
    _assert_intraday_index_values_only_shown_with_their_time()


def _assert_intraday_index_values_only_shown_with_their_time():
    """12/27：原本顯示盤中指數值的隱藏區塊（live-strip）移除，畫面不再用 /api/intraday/overview 的 indices；
    還看得到的當日數值（市場總覽分時卡）要寫明是盤中快照、取點時間，以及官方日線公布後改以日線為準。"""
    from pathlib import Path
    js = {p.name: p.read_text(encoding="utf-8") for p in Path("templates/dashboard").glob("*.js")}
    m6 = js["34-radar-market.js"]
    assert "開高低${done?'收':'與現價'}為今日證交所盤中快照" in m6 and "取點'" in m6 and "官方日線公布後改以日線為準" in m6
    assert "（非今日）" in m6
    for n in ("36-market-overview.js", "44-intraday-kline.js", "34-radar-market.js"):
        assert "d.indices" not in js[n] and "ov.indices" not in js[n], n
    assert "'<span style=\"color:var(--warn)\">非即時</span>'" in js["44-intraday-kline.js"]


# ── Codex 12/08 第 13 輪 ──────────────────────────────────────────
def test_round13_index_fresh_base_does_not_reset_at_auction():
    import realtime
    from datetime import datetime
    x = {"date": "2026-12-08", "time": "13:00:00"}
    assert not realtime.index_fresh(x, datetime(2026, 12, 8, 13, 24, 31))   # 競價開始後不恢復成即時
    assert not realtime.index_fresh(x, datetime(2026, 12, 8, 14, 0))
    assert realtime.index_fresh({"date": "2026-12-08", "time": "13:30:00"}, datetime(2026, 12, 8, 14, 0))


def test_round13_series_official_final_clears_all_post_close_backup(monkeypatch):
    import scheduled_jobs, realtime
    from datetime import datetime
    monkeypatch.setattr(realtime, "now_tpe", lambda: datetime(2026, 12, 8, 13, 45))

    class St:
        def __init__(self): self.d = {}
        def get_meta(self, k, default=None): return self.d.get(k, default)
        def set_meta(self, k, v): self.d[k] = v
    st = St()
    for t, src in (("13:20:00", None), ("13:30:10", "cnyes"), ("13:34:00", "cnyes")):
        v = {"date": "2026-12-08", "price": 100, "time": t}
        if src:
            v["source"] = src
        scheduled_jobs._append_index_series(st, {"indices": {"TAIEX": v}})
    scheduled_jobs._append_index_series(st, {"indices": {"TAIEX": {"date": "2026-12-08", "price": 101, "time": "13:31:00"}}})
    # 今日分時合併後：備援值一律不進分時線；盤外（13:30:00 以後）的成交時間也不記，收盤後由證交所官方每 5 秒指數整條回補
    assert [p[:2] for p in st.d["index_intraday"]["series"]["TAIEX"]] == [["13:20", 100]]


def test_round13_snapshot_merge_keeps_confirmed_close():
    from pathlib import Path
    src = Path("scheduled_jobs.py").read_text(encoding="utf-8")
    assert "if c in _late or c not in _old[\"bars\"]" in src
    _assert_intraday_index_values_only_shown_with_their_time()


# ── Codex 第 14 輪 ──
def test_round14_full_refetch_does_not_write_older_cache_than_seen(monkeypatch):
    """13:35 已看到某檔 13:30 成交，13:41 全量重抓回 13:20 的快取：不寫成定案日 K。"""
    import scheduled_jobs, state_store

    class _St:
        def __init__(self): self.meta = {}
        def get_meta(self, k, d=None): return self.meta.get(k, d)
        def set_meta(self, k, v): self.meta[k] = v
    st = _St()
    monkeypatch.setattr(state_store, "store", st)
    monkeypatch.setattr(realtime, "now_tpe", lambda: TZ.localize(datetime(2026, 12, 8, 13, 41)))
    row = lambda t: [24.35, 24.0, 10, t, TODAY, None, None, 24.1, 24.5, 24.0]
    quotes = {f"L{i}": row("13:30:00") for i in range(9)}
    quotes["E"] = row("13:20:00")
    st.meta["mis_close_seen"] = {"date": TODAY, "t": {"E": 13 * 3600 + 30 * 60}}
    snap = {"n_req": 10, "n_ok": 10, "n_mis": 10, "secs": 1, "quotes": quotes, "indices": {},
            "started_at": _ep(13, 40, 5), "at": _ep(13, 41)}
    monkeypatch.setattr(realtime, "snapshot", lambda uni: snap)
    monkeypatch.setattr(realtime, "quality_check", lambda *a, **k: {})
    monkeypatch.setattr("stock_universe.build_full_universe", lambda *a, **k: [])
    monkeypatch.setattr(scheduled_jobs, "_mis_low_check", lambda *a: None)
    scheduled_jobs._take_snapshot(save_live=False, save_bars=True)
    assert "E" not in st.meta["day_bars_mis"]["bars"] and "L0" in st.meta["day_bars_mis"]["bars"]
    assert st.meta["mis_close_seen"]["t"]["E"] == 13 * 3600 + 30 * 60    # 紀錄不倒退
    assert st.meta["mis_close_seen"]["t"]["L0"] == 13 * 3600 + 30 * 60


def test_round14_index_rank_prefers_fresh_official_and_post_close_needs_final():
    import realtime
    from datetime import datetime
    import unittest.mock as m
    with m.patch.object(realtime, "now_tpe", lambda: datetime(2026, 12, 8, 11, 5, 10)):
        mis = {"date": "2026-12-08", "time": "11:04:55", "price": 1}
        cn = {"date": "2026-12-08", "time": "11:05:00", "price": 2, "source": "cnyes"}
        assert realtime.index_rank(mis) > realtime.index_rank(cn)        # 新鮮的官方值勝過時間晚幾秒的備援
    assert not realtime.index_fresh({"date": "2026-12-08", "time": "13:22:00"}, datetime(2026, 12, 8, 13, 35))
    assert realtime.index_fresh({"date": "2026-12-08", "time": "13:30:00"}, datetime(2026, 12, 8, 13, 35))


def test_round14_series_purges_backup_even_if_final_is_later(monkeypatch):
    import scheduled_jobs, realtime
    from datetime import datetime
    monkeypatch.setattr(realtime, "now_tpe", lambda: datetime(2026, 12, 8, 13, 45))

    class St:
        def __init__(self): self.d = {}
        def get_meta(self, k, default=None): return self.d.get(k, default)
        def set_meta(self, k, v): self.d[k] = v
    st = St()
    scheduled_jobs._append_index_series(st, {"indices": {"TAIEX": {"date": "2026-12-08", "price": 100, "time": "13:20:00"}}})
    scheduled_jobs._append_index_series(st, {"indices": {"TAIEX": {"date": "2026-12-08", "price": 99, "time": "13:30:40", "source": "cnyes"}}})
    scheduled_jobs._append_index_series(st, {"indices": {"TAIEX": {"date": "2026-12-08", "price": 101, "time": "13:31:00"}}})
    # 今日分時合併後：備援值一律不進分時線；盤外（13:30:00 以後）的成交時間也不記，收盤後由證交所官方每 5 秒指數整條回補
    assert [p[:2] for p in st.d["index_intraday"]["series"]["TAIEX"]] == [["13:20", 100]]


def test_round14_row_ok_rejects_future_seconds():
    q = {"date": TODAY, "price": 24.35, "volume_lots": 10, "time": "11:01:59", "high": 24.5, "low": 24.0}
    assert not realtime._row_ok(q, TODAY, 11 * 60, now_sec=11 * 3600 + 1)
    assert realtime._row_ok(dict(q, time="11:00:05"), TODAY, 11 * 60, now_sec=11 * 3600 + 1)   # 10 秒時鐘差內


def test_round14_cnyes_index_rejects_request_overlapping_auction(monkeypatch):
    import cnyes_quotes as cq
    seq = iter([13 * 3600 + 24 * 60 + 35, 13 * 3600 + 24 * 60 + 45])
    monkeypatch.setattr(cq, "_sec_now", lambda: next(seq))
    monkeypatch.setattr(cq, "enabled", lambda: True)
    monkeypatch.setattr(cq, "_blocked", lambda: False)
    monkeypatch.setattr(cq, "_get", lambda *a, **k: [{"0": "TWS:TSE01:INDEX"}])
    assert cq.fetch_indices(TODAY) == {}


def test_round14_frontend_renders_each_index_tile():
    # 12/27：加權、櫃買各自一張小卡（市場總覽最上面一列），缺一個只有那張顯示「—」
    from tests._appsrc import dashboard_part
    js = dashboard_part("34-radar-market.js")
    assert "['加權指數','TW',twiiV,twiiChg," in js and "['櫃買指數','TW',(I.tpex||{}).price" in js
    assert "${v==null?'—':v5F(v,dg)}" in js


# ── Claude 審查 12/08（第 14 輪修正後） ──
def test_close_seen_read_error_fails_closed():
    """mis_close_seen 讀取失敗：丟例外（呼叫端不存日 K），也不覆寫紀錄。"""
    import scheduled_jobs

    class _St:
        def __init__(self): self.writes = []
        def read_meta(self, k): return ("error", None)
        def set_meta(self, k, v): self.writes.append(k)
    st = _St()
    try:
        scheduled_jobs._close_seen_update(st, TODAY, {"X": [1, 1, 1, "13:20:00", TODAY]})
        assert False, "應丟例外"
    except RuntimeError:
        pass
    assert st.writes == []


def test_close_seen_merges_dict_rows_from_backfill():
    import scheduled_jobs

    class _St:
        def __init__(self): self.d = {}
        def read_meta(self, k): return ("ok", self.d[k]) if k in self.d else ("missing", None)
        def set_meta(self, k, v): self.d[k] = v
    st = _St()
    prior = scheduled_jobs._close_seen_update(st, TODAY, {"X": {"date": TODAY, "time": "13:30:00"}})
    assert prior == {} and st.d["mis_close_seen"]["t"]["X"] == 13 * 3600 + 30 * 60
    prior = scheduled_jobs._close_seen_update(st, TODAY, {"X": {"date": TODAY, "time": "13:20:00"}})
    assert prior["X"] == 13 * 3600 + 30 * 60 and st.d["mis_close_seen"]["t"]["X"] == 13 * 3600 + 30 * 60


def test_frontend_post_close_stale_index_labelled():
    _assert_intraday_index_values_only_shown_with_their_time()
