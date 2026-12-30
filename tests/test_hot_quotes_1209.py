"""2026-12-09 站主核准「盤中即時報價 30 秒內」：重點清單熱報價層（realtime.hot_*）、排程、/api/quotes/live、
進行中部位現價、隱私（公開清單設計：會員的要求不影響抓什麼，回應只含公開清單的代號）。
全部離線（MIS、鉅亨都以 monkeypatch 取代）。"""
import time
from datetime import datetime

import pytest
import pytz

import realtime

TZ = pytz.timezone("Asia/Taipei")
TODAY = "2026-12-09"


def _at(h, m, s=0):
    return TZ.localize(datetime(2026, 12, 9, h, m, s))


def _q(code, price=100.0, t="10:15:03", prev=99.0, date=TODAY, vol=1200, **kw):
    d = {"code": code, "price": price, "prev_close": prev, "open": 99.5, "high": 101.0, "low": 99.0,
         "volume_lots": vol, "time": t, "date": date, "limit_up": 108.9, "limit_down": 89.1, "source": "證交所 MIS"}
    d.update(kw)
    return d


@pytest.fixture
def clock(monkeypatch):
    """固定台北時間（預設 12/09 10:15:30 交易日）；回傳設定時間的函式。"""
    st = {"now": _at(10, 15, 30)}
    monkeypatch.setattr(realtime, "now_tpe", lambda: st["now"])
    monkeypatch.setattr(realtime, "_trading_day_open", lambda n=None: True)

    def set_(h, m, s=0):
        st["now"] = _at(h, m, s)
    return set_


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    realtime._hot_rows.clear()
    realtime._hot_brows.clear()
    realtime._hot_bset.clear()
    realtime._hot_pool.update(pairs=[], at=None, day=None)
    realtime._snap_mis_n[0] = 0
    monkeypatch.setattr(realtime, "_cn_fut", None)
    monkeypatch.setitem(realtime._stats, "mis_breaker_until", None)
    for k in realtime._bk_health:
        monkeypatch.setitem(realtime._bk_health[k], "demoted_until", 0.0)
    import scheduled_jobs
    monkeypatch.setitem(scheduled_jobs._HOT_BASE_C, "v", None)
    yield
    realtime._hot_rows.clear()
    realtime._hot_brows.clear()
    realtime._hot_bset.clear()
    realtime._hot_pool.update(pairs=[], at=None, day=None)
    realtime._snap_mis_n[0] = 0


def _mis(rows, calls=None):
    """假的 fetch_mis：記下每次被要求的代號，回 rows 裡有的。"""
    def f(pairs, **k):
        if calls is not None:
            calls.append(sorted(c for c, _m in pairs))
        return {c: dict(rows[c]) for c, _m in pairs if c in rows}
    return f


def _pool(*codes):
    realtime._hot_pool.update(pairs=[(c, "OTC" if c.startswith("6488") else "TSE") for c in codes], at=time.time(), day=TODAY)


def test_hot_window_only_continuous_trading(clock, monkeypatch):
    for hms, ok in (((8, 59, 59), False), ((9, 0, 0), True), ((13, 24, 29), True), ((13, 24, 30), False),
                    ((13, 31, 0), False)):
        clock(*hms)
        assert realtime.hot_window() is ok, hms
    clock(10, 0)
    monkeypatch.setattr(realtime, "_trading_day_open", lambda n=None: False)   # 休市日
    assert realtime.hot_window() is False


def test_pool_ranks_by_trade_value_public_data_only():
    q = {"2330": _q("2330", price=1000.0, vol=30000), "2317": _q("2317", price=200.0, vol=50000),
         "6488": _q("6488", price=500.0, vol=100), "1101": _q("1101", price=40.0, vol=0),        # 沒成交量
         "2454": _q("2454", price=1200.0, vol=9000, date="2026-12-08"),                          # 不是指定日
         "<x>": _q("<x>"), "9999": _q("9999")}                                                    # 怪代號、市場不明
    mk = {"2330": "TSE", "2317": "TSE", "6488": "OTC", "1101": "TSE", "2454": "TSE", "<x>": "TSE"}
    assert realtime.hot_pool_set(q, mk, TODAY) == 3
    assert realtime._hot_pool["pairs"] == [("2330", "TSE"), ("2317", "TSE"), ("6488", "OTC")]
    many = {f"{1000 + i}": _q(f"{1000 + i}", price=10.0 + i, vol=100) for i in range(150)}
    assert realtime.hot_pool_set(many, {c: "TSE" for c in many}, TODAY) == realtime.HOT_POOL_MAX
    assert realtime._hot_pool["pairs"][0] == ("1149", "TSE")
    assert realtime.hot_pool_set({}, {}, TODAY) == 0 and len(realtime._hot_pool["pairs"]) == realtime.HOT_POOL_MAX   # 空的不蓋掉


def test_snapshot_updates_pool_from_its_quotes():
    import inspect
    src = inspect.getsource(realtime.snapshot)
    assert "hot_pool_set(quotes, {c: m for c, m in pairs if m}, _today0)" in src
    assert '"hot_pool": {"day": _today0, "pairs": _hp}' in src            # 存進快照，重啟後用它初始化


def test_refresh_fetches_pool_and_base_separately_and_flags_rows(clock, monkeypatch):
    _pool("2330", "2317")
    calls = []
    rows = {c: _q(c) for c in ("2330", "2317", "6488", "1101")}
    monkeypatch.setattr(realtime, "fetch_mis", _mis(rows, calls))
    monkeypatch.setattr(realtime, "_off_cache", {"day": None, "map": {}, "at": 0})
    r = realtime.hot_refresh([("2330", "TSE"), ("6488", "OTC"), ("1101", None), ("<bad>", "TSE")])
    assert calls == [["2317", "2330"], ["6488"]]                 # 公開清單一批；基本清單另一批（已在公開清單的不重抓、市場不明的不問）
    assert r["pool"] == 2 and r["pub_ok"] == 2 and r["base"] == 1 and r["base_ok"] == 1
    assert set(realtime._hot_rows) == {"2330", "2317"} and set(realtime._hot_brows) == {"6488"}   # 兩份分開存
    assert realtime._hot_bset == {"2330", "6488", "1101"}


def test_member_reads_only_pool_rows_owner_also_base(clock, monkeypatch):
    _pool("2330")
    monkeypatch.setattr(realtime, "fetch_mis", _mis({c: _q(c) for c in ("2330", "6488")}))
    realtime.hot_refresh([("6488", "OTC")])
    assert set(realtime.hot_request(["2330", "6488", "9999"])) == {"2330"}
    assert set(realtime.hot_request(["2330", "6488"], owner=True)) == {"2330", "6488"}


def test_requests_change_nothing_fetched_or_returned(clock, monkeypatch):
    """隱私：會員要什麼都不影響下一輪抓什麼，也不影響別人的回應。"""
    _pool("2330", "2317")
    res = []
    for ask in ([], ["6488", "1101", "2330"] * 30):
        realtime._hot_rows.clear()
        calls = []
        monkeypatch.setattr(realtime, "fetch_mis", _mis({c: _q(c) for c in ("2330", "2317", "6488", "1101")}, calls))
        pool0 = list(realtime._hot_pool["pairs"])
        realtime.hot_request(ask)
        realtime.hot_request(ask, owner=False)
        realtime.hot_refresh([])
        assert realtime._hot_pool["pairs"] == pool0
        res.append((calls, sorted(realtime.hot_request(["2330", "2317", "6488"]))))
    assert res[0] == res[1] == ([["2317", "2330"]], ["2317", "2330"])


def test_hot_refresh_accepts_valid_mis_rows_only(clock, monkeypatch):
    rows = {"2330": _q("2330"),
            "2317": _q("2317", date="2026-12-08"),                        # 不是今天
            "2454": _q("2454", t="10:17:00"),                             # 成交時間晚於現在（未來）
            "3008": _q("3008", vol=0)}                                    # 今天沒成交量
    _pool(*rows)
    monkeypatch.setattr(realtime, "fetch_mis", _mis(rows))
    monkeypatch.setattr(realtime, "_off_cache", {"day": None, "map": {}, "at": 0})   # 鉅亨無從核對 → 不用
    r = realtime.hot_refresh([])
    assert r["pub_ok"] == 1 and r["cnyes"] == 0 and "底表" in r["cnyes_skip"]
    got = realtime.hot_get()
    assert set(got) == {"2330"} and got["2330"]["hot_src"] == "mis"


def test_hot_refresh_cnyes_fallback_when_mis_paused(clock, monkeypatch):
    import cnyes_quotes
    _pool("2330", "2317")
    monkeypatch.setitem(realtime._stats, "mis_breaker_until", time.time() + 300)   # MIS 暫停中
    monkeypatch.setattr(realtime, "fetch_mis", lambda *a, **k: pytest.fail("暫停中不敲 MIS"))
    monkeypatch.setattr(realtime, "_off_cache", {"day": TODAY, "map": {"2330": 99.0, "2317": 50.0}, "at": time.time()})
    monkeypatch.setattr(cnyes_quotes, "enabled", lambda: True)
    asked = []

    def fake_fetch(want, today, deadline, record_stats=True):
        assert record_stats is False                                           # 熱報價不寫站主看的鉅亨統計
        asked.append(sorted(want))
        return {"2330": _q("2330", source="鉅亨網（備援）", market="TSE"),
                "2317": _q("2317", price=60.0, prev=60.0, market="TSE")}      # 昨收與官方不符 → 不收
    monkeypatch.setattr(cnyes_quotes, "fetch", fake_fetch)
    r = realtime.hot_refresh([])
    assert asked == [["2317", "2330"]] and r["mis_paused"] is True and r["cnyes"] == 1
    assert set(realtime.hot_get()) == {"2330"} and realtime.hot_get()["2330"]["hot_src"] == "cnyes"
    assert realtime.hot_get(include_backup=False) == {}                      # 只要官方時不回鉅亨列


def test_cnyes_rules_vol_zero_demoted_and_busy(clock, monkeypatch):
    import cnyes_quotes
    _pool("2330", "1101", "2317")
    rows = {"2330": _q("2330"), "1101": _q("1101", price=None, vol=0, vol_zero=True)}   # 1101：MIS 明確回今天還沒成交
    monkeypatch.setattr(realtime, "fetch_mis", _mis(rows))
    monkeypatch.setattr(realtime, "_off_cache", {"day": TODAY, "map": {"2330": 99.0, "2317": 99.0}, "at": time.time()})
    monkeypatch.setattr(cnyes_quotes, "enabled", lambda: True)
    asked = []
    monkeypatch.setattr(cnyes_quotes, "fetch", lambda want, *a, **k: asked.append(sorted(want)) or {"2317": _q("2317", market="TSE")})
    clock(10, 15, 15)                                                        # 每分鐘的前半輪才問 MIS（12/29 省量）
    r = realtime.hot_refresh([])
    assert asked == [["2317"]] and r["cnyes"] == 1                           # 1101 不問鉅亨

    class _Busy:
        def done(self):
            return False
    monkeypatch.setattr(realtime, "_cn_fut", _Busy())                         # 快照的鉅亨還在抓
    monkeypatch.setattr(cnyes_quotes, "fetch", lambda *a, **k: pytest.fail("不另外送鉅亨"))
    assert "快照的鉅亨" in realtime.hot_refresh([])["cnyes_skip"]
    monkeypatch.setattr(realtime, "_cn_fut", None)
    monkeypatch.setitem(realtime._bk_health["cnyes"], "demoted_until", time.time() + 600)
    assert "降級" in realtime.hot_refresh([])["cnyes_skip"]


def test_hot_refresh_outside_window_or_snapshot_busy_does_nothing(clock, monkeypatch):
    _pool("2330")
    monkeypatch.setattr(realtime, "fetch_mis", lambda *a, **k: pytest.fail("不該抓"))
    clock(13, 26)
    assert realtime.hot_refresh([("2330", "TSE")]).get("skipped")             # 收盤集合競價不更新
    clock(10, 15, 30)
    realtime._snap_mis_n[0] = 1
    assert "快照" in realtime.hot_refresh([("2330", "TSE")])["skipped"]     # 快照 MIS 階段進行中不另外送
    realtime._snap_mis_n[0] = 0
    realtime._hot_pool.update(pairs=[])
    assert realtime.hot_refresh([]).get("skipped")                            # 沒有清單


def test_hot_get_age_and_auction_rules(clock, monkeypatch):
    now = time.time()
    realtime._hot_rows.update({"2330": dict(_q("2330"), hot_at=now - 10, hot_src="mis"),
                               "2317": dict(_q("2317"), hot_at=now - 60, hot_src="mis")})   # 超過 45 秒
    assert set(realtime.hot_get()) == {"2330"}
    assert set(realtime.hot_get(["2317", "2330", "9999"])) == {"2330"}
    clock(13, 27, 0)                                  # 收盤集合競價：競價開始前 45 秒以內開始的那一輪仍可用
    realtime._hot_rows["2330"]["hot_at"] = now - 160  # 13:24:20 開始（競價前 10 秒）
    realtime._hot_rows["2317"]["hot_at"] = now - 260  # 13:22:40 開始（太舊）
    assert set(realtime.hot_get()) == {"2330"}
    clock(13, 30, 0)
    assert realtime.hot_get() == {}                   # 收盤後一律交給快照
    clock(10, 15, 30)
    realtime._hot_rows["2330"].update(hot_at=now, date="2026-12-08")
    assert realtime.hot_get() == {}                   # 不是今天


def test_live_universe_does_not_read_hot_rows(clock, monkeypatch):
    """全市場清單（會員可見）不疊熱報價：否則哪些代號的時間比快照新就洩漏重點清單內容（審查 H1）。"""
    import stock_universe as su
    base = [{"code": "2330", "name": "2330", "market": "TSE", "close": 90.0, "quote_date": "2026-12-08"}]
    snap = {"at": time.time() - 100, "secs": 80,
            "quotes": {"2330": [99.5, 99.0, 1000, "10:10:00", TODAY, 108.9, 89.1, 99.5, 101.0, 99.0]}}
    monkeypatch.setattr(su, "build_full_universe", lambda force_refresh=False: [dict(x) for x in base])
    monkeypatch.setattr(su, "_get_live_snapshot", lambda: snap)
    realtime._hot_rows["2330"] = dict(_q("2330", price=100.5), hot_at=time.time(), hot_src="mis", hot_base=True)
    for ib in (False, True):
        rows = {r["code"]: r for r in su.build_live_universe(include_backup=ib)}
        assert rows["2330"]["close"] == 99.5 and rows["2330"].get("live_time") == "10:10:00"


def _client(monkeypatch, owner):
    import app as app_module
    import members
    import stock_universe as su
    monkeypatch.setattr(su, "build_full_universe", lambda *a, **k: [{"code": "2330", "market": "TSE"},
                                                                     {"code": "6488", "market": "OTC"},
                                                                     {"code": "2317", "market": "TSE"}])
    app_module.app.config["TESTING"] = True
    monkeypatch.setattr(app_module, "_viewer_is_owner", lambda: owner, raising=False)
    monkeypatch.setattr(members, "viewer_is_owner", lambda: owner)
    return app_module.app.test_client()


def _seed_rows():
    now = time.time()
    _pool("2330")
    realtime._hot_rows["2330"] = dict(_q("2330", price=101.0), hot_at=now - 5, hot_src="mis")
    realtime._hot_brows["6488"] = dict(_q("6488"), hot_at=now - 5, hot_src="cnyes")
    realtime._hot_bset.add("6488")


def test_api_member_gets_pool_rows_only_and_nothing_registered(clock, monkeypatch):
    cl = _client(monkeypatch, owner=False)
    _seed_rows()
    rows0 = {k: dict(v) for k, v in realtime._hot_rows.items()}
    pool0 = list(realtime._hot_pool["pairs"])
    j = cl.get("/api/quotes/live", headers={"X-LQ-Codes": "2330,6488,9999,<x>,2330"}).get_json()
    # 12/22 OWNER-1222-MIS-OWNER-ONLY：取得授權前會員拿不到任何盤中報價，只拿說明與證交所連結
    assert j["ok"] is False and j["restricted"] is True and j["quotes"] == {} and j["market_open"] is True
    assert j["link"].startswith("https://mis.twse.com.tw/")
    assert realtime._hot_rows == rows0 and realtime._hot_pool["pairs"] == pool0   # 只讀：不登記、不改任何狀態
    assert cl.get("/api/quotes/live?codes=2330").get_json()["quotes"] == {}     # 代號只收標頭（不放網址）


def test_api_owner_also_gets_base_rows_and_closed_market(clock, monkeypatch):
    cl = _client(monkeypatch, owner=True)
    _seed_rows()
    j = cl.get("/api/quotes/live", headers={"X-LQ-Codes": "2330,6488"}).get_json()
    assert set(j["quotes"]) == {"2330", "6488"} and j["quotes"]["6488"]["source"] == "鉅亨網（備援）"
    clock(14, 0)
    j = cl.get("/api/quotes/live", headers={"X-LQ-Codes": "2330,6488"}).get_json()
    assert j["market_open"] is False and j["quotes"] == {}


def test_position_view_uses_hot_price_for_open_positions(clock, monkeypatch):
    import app as app_module
    monkeypatch.setattr(app_module, "_bars_since", lambda t, g: ({"closes": [95.0], "highs": [96.0], "lows": [94.0],
                                                                 "dates": ["2026-12-08"], "current_price": 95.0}, [0]))
    realtime._hot_rows["2330"] = dict(_q("2330", price=100.5), hot_at=time.time(), hot_src="mis")
    r = {"id": 1, "ticker": "2330.TW", "code": "2330", "direction": "buy", "entry_price": 98.0, "stop_loss": 94.0,
         "result": "pending", "generated_at": "2026-12-08T08:20:00+08:00"}
    v = app_module._position_view(r)
    assert v["last"] == 100.5 and v["last_date"] == TODAY and v["last_time"] == "10:15:03" and v["last_source"] == "證交所 MIS"
    v = app_module._position_view(dict(r, result="win"))         # 已結案：維持原本的日 K 價
    assert v["last"] == 95.0 and "last_time" not in v


def test_job_base_pairs_resolve_market_and_drop_unknown(monkeypatch):
    import scheduled_jobs as sj
    import stock_universe as su
    from state_store import store
    monkeypatch.setattr(store, "get_open_signals", lambda *a, **k: [{"ticker": "6488.TWO", "code": "6488"}])
    monkeypatch.setattr(sj, "_hot_site_watchlist", lambda st: [{"ticker": "2330.TW", "code": "2330"}, {"ticker": "0000.TW", "code": "0000"}])
    import members
    monkeypatch.setattr(members, "owner_watch_codes", lambda: {"2317"})
    monkeypatch.setattr(su, "build_full_universe", lambda *a, **k: [{"code": "2330", "market": "TSE"},
                                                                     {"code": "6488", "market": "OTC"},
                                                                     {"code": "2317", "market": "TSE"}])
    out = sj._hot_base_pairs_read()
    assert ("6488", "OTC") in out and ("2330", "TSE") in out and ("2317", "TSE") in out
    assert all(c != "0000" for c, _ in out)                      # 不在全市場清單的代號不問

    def boom(*a, **k):
        raise RuntimeError("x")
    monkeypatch.setattr(su, "build_full_universe", boom)
    assert sj._hot_base_pairs_read() == [("6488", "OTC")]             # 讀不到清單：市場別不明的這一輪不問（不讓請求加倍）
    monkeypatch.setattr(su, "build_full_universe", lambda *a, **k: [])
    out, ok = sj._hot_base_pairs_status()
    assert out == [("6488", "OTC")] and ok is False                    # 全市場清單（含備援）是空的：不當成成功、不清空
    monkeypatch.setattr(su, "build_full_universe", lambda *a, **k: [{"code": "6488", "market": "OTC"}])

    def wl_boom(st):
        raise RuntimeError("db")
    monkeypatch.setattr(sj, "_hot_site_watchlist", wl_boom)
    out, ok = sj._hot_base_pairs_status()
    assert ok is False                                                 # 站內自選股讀不到：不當成完整清單


def test_job_hot_quotes_log_cadence_and_quiet_missed(monkeypatch, caplog):
    import logging
    import scheduled_jobs as sj
    assert "hot_quotes" in sj._MISSED_QUIET and not hasattr(sj, "_hot_filler_pairs")
    monkeypatch.setattr(realtime, "hot_window", lambda n=None: True)
    monkeypatch.setattr(sj, "_hot_base_pairs", lambda: [])
    monkeypatch.setattr(sj, "_hot_holiday", lambda: False)
    monkeypatch.setattr(sj, "_hot_seed_pool", lambda: None)
    monkeypatch.setattr(realtime, "hot_refresh", lambda *a: {"pool": 100, "pub_ok": 0, "base": 3, "base_ok": 0, "cnyes": 0})
    monkeypatch.setitem(sj._HOT_LOG, "zero", 0)
    warned = []
    with caplog.at_level(logging.WARNING):
        for _ in range(21):
            sj.job_hot_quotes()
            if "一檔都沒取到" in caplog.text:
                warned.append(sj._HOT_LOG["zero"])
                caplog.clear()
    assert warned == [2, 10, 20]
    monkeypatch.setattr(realtime, "hot_refresh", lambda *a: {"pool": 100, "pub_ok": 0, "base": 3, "base_ok": 1, "cnyes": 0})
    sj.job_hot_quotes()
    assert sj._HOT_LOG["zero"] == 0


def test_job_seeds_empty_pool_from_last_snapshot(monkeypatch):
    """Codex 第 3 輪：資料庫裡的快照 quotes 是陣列列，改存算好的公開清單（hot_pool），重啟後直接載入。"""
    import scheduled_jobs as sj
    from state_store import store
    snap = {"quotes": {"2330": [1000.0, 990.0, 20000, "13:30:00", "2026-12-08"]},
            "hot_pool": {"day": "2026-12-08", "pairs": [["2330", "TSE"], ["6488", "OTC"], ["<x>", "TSE"], ["2317", None]]}}
    monkeypatch.setattr(store, "get_meta", lambda k, d=None: snap if k == "intraday_snapshot" else d)
    monkeypatch.setitem(sj._HOT_SEED, "at", 0.0)
    sj._hot_seed_pool()
    assert realtime._hot_pool["pairs"] == [("2330", "TSE"), ("6488", "OTC")] and realtime._hot_pool["day"] == "2026-12-08"
    monkeypatch.setattr(store, "get_meta", lambda *a, **k: pytest.fail("已有清單就不再讀"))
    sj._hot_seed_pool()
    assert realtime.hot_pool_load([["1101", "TSE"]], TODAY) == 0      # 已有清單：不蓋掉（快照剛算好的優先）


def test_pool_published_before_base_and_independent_of_it(clock, monkeypatch):
    """Codex 第 3 輪 H1：公開清單抓完立刻發布；基本清單成敗、快慢不改變公開列。"""
    _pool("2330")
    seen = {}
    res = []
    for base_ok in (True, False):
        realtime._hot_rows.clear(); realtime._hot_brows.clear()

        def f(pairs, **k):
            cs = [c for c, _m in pairs]
            if cs == ["6488"]:
                seen["pub_at_base_time"] = dict(realtime._hot_rows)
                return {"6488": _q("6488")} if base_ok else {}
            return {c: _q(c) for c in cs}
        monkeypatch.setattr(realtime, "fetch_mis", f)
        monkeypatch.setattr(realtime, "_off_cache", {"day": None, "map": {}, "at": 0})
        realtime.hot_refresh([("6488", "OTC")])
        assert set(seen["pub_at_base_time"]) == {"2330"}                     # 基本清單開始抓之前公開列已發布
        res.append({c: (r["price"], r["hot_at"]) for c, r in realtime.hot_request(["2330", "6488"]).items()})
    assert set(res[0]) == set(res[1]) == {"2330"}


def test_code_leaving_pool_disappears_for_members_regardless_of_base(clock, monkeypatch):
    """Codex 第 3 輪 M2：離開公開清單的代號，會員立刻拿不到（不論它在不在基本清單、基本清單有沒有抓到）。"""
    _pool("2330", "2317")
    monkeypatch.setattr(realtime, "fetch_mis", _mis({c: _q(c) for c in ("2330", "2317")}))
    realtime.hot_refresh([])
    assert set(realtime.hot_request(["2330", "2317"])) == {"2330", "2317"}
    _pool("2330")                                                             # 2317 跌出前 100
    for base in ([], [("2317", "TSE")]):
        realtime.hot_refresh(base)
        assert set(realtime.hot_request(["2330", "2317"])) == {"2330"}
    assert set(realtime.hot_request(["2317"], owner=True)) == {"2317"}       # 站主：仍在基本清單
    realtime.hot_refresh([])
    assert realtime.hot_request(["2317"], owner=True) == {}                  # 離開基本清單也不再回


def test_base_list_read_after_pool_backup_and_time_boxed(clock, monkeypatch):
    """Codex 第 4 輪：基本清單在公開清單發布後才讀；整輪時間不夠就不抓。
    12/27：公開清單這一輪 MIS 沒回時，基本清單直接問鉅亨（同一套核對），不再等一次 MIS 逾時。"""
    import cnyes_quotes
    _pool("2330")
    monkeypatch.setitem(realtime._stats, "mis_breaker_until", None)
    monkeypatch.setattr(realtime, "_off_cache", {"day": TODAY, "map": {"2330": 99.0, "6488": 99.0}, "at": time.time()})
    monkeypatch.setattr(cnyes_quotes, "enabled", lambda: True)
    asked = []
    monkeypatch.setattr(cnyes_quotes, "fetch", lambda want, *a, **k: asked.append(sorted(want)) or {
        c: _q(c, market="OTC" if c == "6488" else "TSE", prev_raw=99.0 if c == "6488" else 95.0) for c in want})
    calls = []
    monkeypatch.setattr(realtime, "fetch_mis", _mis({}, calls))              # MIS 沒回
    seen = {}

    def base():
        seen["pool_calls_before_base"] = list(calls)
        return [("6488", "OTC")]
    clock(10, 15, 15)                                                        # 每分鐘的前半輪才問 MIS（12/29 省量）
    r = realtime.hot_refresh(base)
    assert seen["pool_calls_before_base"] == [["2330"]] and calls == [["2330"]]
    assert asked == [["2330"], ["6488"]] and r["pub_ok"] == 0 and r["base_ok"] == 1      # 2330 昨收對不上官方：照樣不收
    assert realtime.hot_request(["6488"], owner=True)["6488"]["hot_src"] == "cnyes" and realtime.hot_request(["6488"]) == {}
    calls.clear()
    t_real = time.time
    monkeypatch.setattr(realtime, "fetch_mis", lambda pairs, **k: calls.append(sorted(c for c, _ in pairs)) or
                        realtime.time.sleep(0) or {})
    seq = iter([0.0] + [realtime._HOT_ROUND - 2.0] * 50)
    monkeypatch.setattr(realtime.time, "time", lambda: 1_000_000.0 + next(seq))
    r = realtime.hot_refresh([("6488", "OTC")])
    monkeypatch.setattr(realtime.time, "time", t_real)
    assert calls == [["2330"]] and r["base_skipped"] is True                    # 剩不到 4 秒：基本清單這一輪不抓


def test_owner_gets_valid_pub_row_when_newer_base_row_is_demoted(clock, monkeypatch):
    now = time.time()
    _pool("2330")
    realtime._hot_rows["2330"] = dict(_q("2330", price=100.0), hot_at=now - 10, hot_src="mis")
    realtime._hot_brows["2330"] = dict(_q("2330", price=100.5), hot_at=now - 2, hot_src="cnyes")
    realtime._hot_bset.add("2330")
    assert realtime.hot_request(["2330"], owner=True)["2330"]["price"] == 100.5
    monkeypatch.setitem(realtime._bk_health["cnyes"], "demoted_until", now + 600)
    assert realtime.hot_request(["2330"], owner=True)["2330"]["price"] == 100.0
    assert realtime.hot_get(["2330"])["2330"]["price"] == 100.0


def test_non_finite_numbers_rejected():
    assert realtime._num("Infinity") is None and realtime._num("nan") is None and realtime._num("-inf") is None
    assert realtime._num("12.5") == 12.5


def test_diag_raw_only_from_batches_done_in_time(monkeypatch):
    import threading
    gate = threading.Event()

    def fb(part, deadline=None, raw=None):
        if part[0].startswith("tse_1000"):
            raw["1000"] = {"t": "x"}
            return {"1000": _q("1000")}
        gate.wait(3)
        raw["1050"] = {"t": "late"}
        return {}
    monkeypatch.setattr(realtime, "_fetch_batch", fb)
    raw = {}
    out = realtime.fetch_mis([(f"{1000 + i}", "TSE") for i in range(100)], deadline=time.time() + 1.6, raw=raw)
    gate.set()
    time.sleep(0.1)
    assert set(out) == {"1000"} and raw == {"1000": {"t": "x"}}


def test_scheduler_wiring_and_frontend():
    from tests._appsrc import app_source
    src = app_source()
    assert 'scheduler.add_job(job_hot_quotes, CronTrigger(hour="9-13", minute="*", second="15,45"' in src
    html = open("templates/dashboard.html", encoding="utf-8").read()
    assert "fetch('/api/quotes/live',{cache:'no-store',headers:{'X-LQ-Codes':cs.join(',')},signal:ac.signal})" in html   # 代號放標頭；12 秒逾時
    k = html.index("async function lqTick(now){")
    assert html.index("if(_lq.busy)return;", k) > html.index("if(!lqOpen(ck)){", k)   # 收盤換回與補讀不被進行中的請求卡住（Codex 第 7 輪）
    assert "X-LQ-Key" not in html and "function lqLbl(" in html and "鉅亨備援" in html
    assert "s.lq_date=h.date" in html and "lqToday()" in html                 # 報價日期不是今天時標日期
    assert "c.m>=540&&c.m<810" in html and "lqDrop(_v4o.wl,q)" in html        # 13:30 換回收盤資料；不再回的代號逐檔換回
    assert "Date.now()-_lq.rl<60000" in html and "[822,816].find(" in html   # 重讀卡片每分鐘最多一次；13:36、13:42 收盤快照後各再讀
    assert "_lq.pc[td+due]" in html                                             # 晚到只補最新一次（Codex 第 5 輪）
    assert "if(!open||!lqOpen(lqClock()))return;" in html                     # 13:30 前送出、之後才回來的回應不套用
    i = html.index("const due=ck.wd&&_lq.used===td")
    assert i < html.index("else if(_lq.mv)lqReload();")   # 先判斷補讀，再一般重讀
    assert "if(lqDrop(_v4o.wl,{},1))v4oWlDraw();" in html                    # 收盤先逐檔換回原本卡片資料
    assert "setInterval(()=>lqTick(false),15000)" in html
    import protect
    assert "/api/quotes/live" in protect.MEMBER_GET_RULES
    assert "/api/quotes/live" not in protect._CACHE_TTL          # 依查詢代號而異：不進共用快取


def test_cnyes_fetch_without_stats_leaves_owner_stats_untouched(monkeypatch):
    import cnyes_quotes
    monkeypatch.setattr(cnyes_quotes, "enabled", lambda: True)
    monkeypatch.setitem(cnyes_quotes._block, "until", time.time() + 60)
    monkeypatch.setitem(cnyes_quotes._block, "why", "測試")
    s0 = dict(cnyes_quotes._stats)
    assert cnyes_quotes.fetch({"2330": "TSE"}, TODAY, time.time() + 5, record_stats=False) == {}
    assert cnyes_quotes._stats == s0


def test_demoted_cnyes_rows_hidden_immediately(clock, monkeypatch):
    """M7：快照判定鉅亨不可靠後，已存的鉅亨熱價不再回。"""
    realtime._hot_rows["2330"] = dict(_q("2330"), hot_at=time.time(), hot_src="cnyes")
    assert set(realtime.hot_get()) == {"2330"}
    monkeypatch.setitem(realtime._bk_health["cnyes"], "demoted_until", time.time() + 600)
    assert realtime.hot_get() == {}


def test_status_has_no_request_info(clock, monkeypatch):
    _pool("2330")
    realtime.hot_request(["2330", "6488"])
    st = realtime.hot_status()
    assert st["pool_n"] == 1 and not {"n_want", "n_views", "slots", "last_req", "last_n"} & set(st)


def test_redact_strips_query_codes():
    e = RuntimeError("Max retries exceeded with url: /stock/api/getStockInfo.jsp?ex_ch=tse_2330.tw|otc_6488.tw&json=1 (x)")
    assert "2330" not in realtime._redact(e) and "6488" not in realtime._redact(e)


def test_job_skips_on_holiday(monkeypatch):
    import scheduled_jobs as sj
    monkeypatch.setattr(realtime, "hot_window", lambda n=None: True)
    monkeypatch.setattr(sj, "_hot_holiday", lambda: True)
    monkeypatch.setattr(realtime, "hot_refresh", lambda *a, **k: pytest.fail("休市不抓"))
    sj.job_hot_quotes()


# ── Codex 第 5 輪 ──
def test_base_read_skipped_when_round_time_used_up(clock, monkeypatch):
    """讀基本清單（資料庫、全市場清單）也算在 27 秒內：剩不到 4 秒就不讀，沿用上一輪的基本清單。"""
    _pool("2330")
    monkeypatch.setitem(realtime._stats, "mis_breaker_until", None)
    monkeypatch.setattr(realtime, "fetch_mis", lambda pairs, **k: {})
    realtime._hot_bset.add("6488")
    seq = iter([0.0] + [realtime._HOT_ROUND - 3.0] * 50)
    t_real = time.time
    monkeypatch.setattr(realtime.time, "time", lambda: 1_000_000.0 + next(seq))
    called = []
    r = realtime.hot_refresh(lambda: called.append(1) or [("6488", "OTC")])
    monkeypatch.setattr(realtime.time, "time", t_real)
    assert called == [] and r["base_skipped"] is True and "6488" in realtime._hot_bset


def _sync_threads(monkeypatch, sj):
    class T:
        def __init__(self, target=None, **k):
            self.t = target

        def start(self):
            self.t()
    monkeypatch.setattr(sj.threading, "Thread", T)


def test_base_pairs_background_refresh_and_cache(monkeypatch):
    """排程只讀快取；到期時背景更新（Codex 第 6 輪），60 秒內不重讀。"""
    import scheduled_jobs as sj
    n = []
    monkeypatch.setattr(sj, "_hot_base_pairs_status", lambda: n.append(1) or ([("2330", "TSE")], True))
    monkeypatch.setattr(sj, "_HOT_BASE_C", {"at": 0.0, "v": None, "ok": False, "busy": False})
    started = []

    class Lazy:                                          # 背景執行緒還沒跑完：這一輪回空
        def __init__(self, target=None, **k):
            started.append(target)

        def start(self):
            pass
    monkeypatch.setattr(sj.threading, "Thread", Lazy)
    assert sj._hot_base_pairs() == [] and len(started) == 1
    assert sj._hot_base_pairs() == [] and len(started) == 1        # 更新中：不重複啟動
    started[0]()
    assert sj._hot_base_pairs() == [("2330", "TSE")] and len(n) == 1
    _sync_threads(monkeypatch, sj)
    sj._hot_base_pairs()
    assert len(n) == 1                                              # 60 秒內不重讀
    sj._HOT_BASE_C["at"] = time.time() - 61
    sj._hot_base_pairs()
    assert len(n) == 2


def test_base_pairs_partial_failure_keeps_last_good(monkeypatch):
    import scheduled_jobs as sj
    _sync_threads(monkeypatch, sj)
    monkeypatch.setattr(sj, "_HOT_BASE_C", {"at": 0.0, "v": [("2330", "TSE")], "ok": True, "busy": False})
    monkeypatch.setattr(sj, "_hot_base_pairs_status", lambda: ([], False))   # 資料庫暫時斷線回空
    sj._hot_base_pairs()
    assert sj._hot_base_pairs() == [("2330", "TSE")]
    assert time.time() - sj._HOT_BASE_C["at"] >= 49 and sj._HOT_BASE_C["busy"] is False   # 10 秒後再試


def test_base_pairs_status_flags_swallowed_db_error(monkeypatch):
    import scheduled_jobs as sj
    from state_store import store
    import stock_universe as su

    def gos():
        store.last_read_error_at = time.time() + 1          # 讀取函式吞掉錯誤、回空清單
        return []
    monkeypatch.setattr(store, "get_open_signals", gos)
    monkeypatch.setattr(sj, "_hot_site_watchlist", lambda st: [])
    monkeypatch.setattr(su, "build_full_universe", lambda: [{"code": "2330", "market": "TSE"}])
    monkeypatch.setattr(store, "last_read_error_at", 0.0, raising=False)
    out, ok = sj._hot_base_pairs_status()
    assert out == [] and ok is False


def test_hot_get_accepts_one_shot_iterator(clock):
    now = time.time()
    realtime._hot_rows["2330"] = dict(_q("2330", price=100.0), hot_at=now - 10, hot_src="mis")
    realtime._hot_brows["2330"] = dict(_q("2330", price=100.5), hot_at=now - 2, hot_src="mis")
    assert realtime.hot_get(iter(["2330"]))["2330"]["price"] == 100.5


def test_endpoint_does_not_build_universe(monkeypatch):
    """會員請求不觸發全市場清單下載：端點只檢查代號格式，回不回由已發布清單決定。"""
    import app as app_module
    import stock_universe as su
    from _appsrc import app_source
    src = app_source()          # 12/20 路由搬到 routes/market.py
    body = src[src.index("def api_quotes_live"):src.index("@app.route", src.index("def api_quotes_live"))]
    assert "build_full_universe" not in body and "_re_lq.fullmatch(c)" in body
    assert app_module._re_lq.fullmatch("00679B") and not app_module._re_lq.fullmatch("2330'") and not app_module._re_lq.fullmatch("")
