"""2026-12-27 官方總經資料：解析、沿用、央行利率待確認、權限與登錄。樣本檔取自官方原始檔（裁成幾列），測試不連外網。"""
import json
import pathlib
import re
from datetime import date

import pytest

import macro_official as M

ROOT = pathlib.Path(__file__).resolve().parents[1]
DATA = ROOT / "tests" / "data" / "macro"


def _raw(n):
    return (DATA / n).read_bytes()


def _bls(status="REQUEST_SUCCEEDED", drop=()):
    def row(p, v):
        return {"year": p[:4], "period": "M" + p[5:], "periodName": "x", "value": v, "footnotes": [{}]}
    cpi = {"2025-10": "-", "2025-11": "300.000", "2026-10": "309.000", "2026-11": "309.300"}
    un = {"2026-10": "4.1", "2026-11": "4.0"}
    return json.dumps({"status": status, "message": ["daily threshold reached"] if status != "REQUEST_SUCCEEDED" else [], "Results": {"series": [
        {"seriesID": "LNS14000000", "data": [row(p, v) for p, v in un.items()]},
        {"seriesID": "CUUR0000SA0", "data": [row(p, v) for p, v in cpi.items() if p not in drop] + [
            {"year": "2025", "period": "M13", "value": "301", "footnotes": [{}]}]}]}}).encode()


class _Resp:
    """串流回應；一次讀完整份（.content）就算失敗。"""
    status_code = 200

    def __init__(self, body=b"", chunks=None):
        self._c, self.read, self.closed = chunks or [body], 0, False

    @property
    def content(self):
        pytest.fail("不可把整份回應載入記憶體")

    def iter_content(self, n):
        for c in self._c:
            self.read += len(c)
            yield c

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.closed = True


class _Store:
    def __init__(self):
        self.d, self.down = {}, False

    def read_metas(self, keys):
        return ("error", {}) if self.down else ("ok", {k: json.loads(self.d[k]) for k in keys if k in self.d})

    def get_meta(self, k, default=None):
        return json.loads(self.d[k]) if k in self.d else default

    def set_meta(self, k, v):
        self.d[k] = json.dumps(v)
        return not self.down


@pytest.fixture
def env(monkeypatch):
    import state_store
    st = _Store()
    monkeypatch.setattr(state_store, "store", st)
    monkeypatch.setattr(M, "_today", lambda: date(2026, 12, 27))
    monkeypatch.setattr(M, "_crawl", lambda *a, **k: None)
    monkeypatch.setattr(M.requests, "get", lambda *a, **k: pytest.fail("測試不可連外網"))
    monkeypatch.setattr(M.requests, "post", lambda *a, **k: pytest.fail("測試不可連外網"))
    monkeypatch.setattr(M, "FETCH", {
        "ust": lambda: M.parse_ust(_raw("ust.xml")), "nyfed": lambda: M.parse_nyfed(_raw("effr.json")),
        "bls": lambda: M.parse_bls(_bls()), "cbc_fx": lambda: M.parse_cbc_fx(_raw("cbc_fx.json")),
        "cbc_rate": lambda: M.parse_cbc_rate(_raw("cbc_rate.csv")), "tw_cpi": lambda: M.parse_tw_cpi([_raw("tw_cpi.xml")]),
        "tw_unemp": lambda: M.parse_tw_unemp(_raw("tw_unemp.xml")), "tw_signal": lambda: M.parse_tw_signal(_raw("tw_signal.zip"))})
    monkeypatch.setattr(M, "_backup", lambda s: None)          # 這裡只測主要來源；第二來源在 test_bk_macro_1230
    M._reset_for_test()
    yield st
    M._reset_for_test()


# ── 解析：和官方原始檔的數字逐點相同 ──
def test_parse_treasury():
    d = M.parse_ust(_raw("ust.xml"))
    last = {k: v[-1] for k, v in d.items()}
    assert last == {"ust_3m": ["2026-12-24", 4.46], "ust_2y": ["2026-12-24", 4.85], "ust_5y": ["2026-12-24", 4.86],
                    "ust_10y": ["2026-12-24", 5.04], "ust_30y": ["2026-12-24", 5.43]}
    assert dict(map(tuple, d["ust_10y"]))["2026-11-24"] == 4.91


def test_parse_new_york_fed():
    d = M.parse_nyfed(_raw("effr.json"))
    assert d["fed_target"][-1] == ["2026-12-23", 4.25] and d["fed_lower"][-1] == ["2026-12-23", 4.0]
    assert d["effr"][-1] == ["2026-12-23", 4.14]


def test_parse_bls_year_over_year_and_missing_month():
    d = M.parse_bls(_bls())
    assert d["us_unemp"] == [["2026-10", 4.1], ["2026-11", 4.0]]
    assert d["us_cpi_yoy"] == [["2026-11", 3.1]]          # 2025-10 官方沒有值（-）→ 2026-10 算不出年增率，不補
    with pytest.raises(M.SourceError):
        M.parse_bls(_bls(status="REQUEST_NOT_PROCESSED"))


def test_parse_taiwan_sources():
    assert M.parse_cbc_fx(_raw("cbc_fx.json"))["usdtwd"][-1] == ["2026-12-24", 33.043]
    assert M.parse_tw_cpi([_raw("tw_cpi.xml")])["tw_cpi_yoy"][-3:] == [["2026-09", 2.76], ["2026-10", 2.35], ["2026-11", 2.53]]
    u = M.parse_tw_unemp(_raw("tw_unemp.xml"))["tw_unemp"]
    assert u[-1] == ["2026-11", 3.31] and all(len(p[0]) == 7 for p in u)      # 全年平均那一列不混進月資料
    assert M.parse_tw_signal(_raw("tw_signal.zip"))["tw_signal"][-1] == ["2026-10", 40, "紅"]


def test_cpi_stream_stops_after_headline_index_and_survives_any_chunk_size():
    raw, used = _raw("tw_cpi.xml"), []

    def chunks(n):
        for i in range(0, len(raw), n):
            used.append(i)
            yield raw[i:i + n]
    want = M.parse_tw_cpi([raw])
    assert M.parse_tw_cpi(chunks(7)) == want
    assert used[-1] + 7 < len(raw)                          # 讀到下一個項目就停，沒有讀完整份


def test_cbc_rate_uses_press_release_after_open_data_stopped():
    r = M.parse_cbc_rate(_raw("cbc_rate.csv"))["cbc_rate"]
    assert r[-2:] == [["2024-03-22", 2.0], ["2026-12-18", 2.125]]
    assert all(u.startswith("https://www.cbc.gov.tw/") for _d, _v, u in M.CBC_DECISIONS)


def test_out_of_range_points_are_dropped_not_fixed():
    assert M._clean("tw_unemp", {"2026-10": (3.35,), "2026-11": (331.0,)}) == [["2026-10", 3.35]]


# ── 抓取與沿用 ──
def test_payload_values_periods_and_no_network(env):
    assert set(M.refresh().values()) == {"ok"}
    d = M.payload()
    s = d["series"]
    assert (s["fed_target"]["low"], s["fed_target"]["value"], s["fed_target"]["since"], s["fed_target"]["prev"]) == (4.0, 4.25, "2026-12-10", 4.0)
    assert (s["cbc_rate"]["value"], s["cbc_rate"]["prev"], s["cbc_rate"]["since"], s["cbc_rate"]["pending"]) == (2.125, 2.0, "2026-12-18", None)
    assert s["tw_signal"]["light"] == "紅" and s["tw_signal"]["value"] == 40
    assert s["us_unemp"]["prev"] == 4.1
    assert s["usdtwd"]["d20"] is not None
    for k, e in s.items():
        assert e["spark"][-1][1] == e["value"], k            # 小圖最後一點＝大數字
        assert e["source"] and e["source_url"].startswith("https://") and e["stale"] is False, k
    c = d["curve"]
    assert c["now"] == {"date": "2026-12-24", "v": [4.46, 4.85, 4.86, 5.04, 5.43]} and c["m1"]["date"] == "2026-11-24"
    assert c["y1"] is None                                   # 樣本沒有一年前的資料就不畫，不拿別天代替
    assert c["spread"] == ["2026-12-24", 0.58]
    json.dumps(d)


def test_failure_keeps_old_value_with_its_own_period(env):
    M.refresh()
    M.FETCH["tw_cpi"] = lambda: (_ for _ in ()).throw(M.SourceError("HTTP 503"))
    r = M.refresh("tw")
    assert r["tw_cpi"].startswith("SourceError") and r["tw_unemp"] == "ok" and "ust" not in r
    s = M.payload()["series"]
    assert (s["tw_cpi_yoy"]["value"], s["tw_cpi_yoy"]["period"], s["tw_cpi_yoy"]["stale"]) == (2.53, "2026-11", True)
    assert s["tw_unemp"]["stale"] is False


def test_never_fetched_is_null_not_guess(env):
    s = M.payload()["series"]
    assert all(e["value"] is None and e["period"] is None and e["spark"] == [] for e in s.values())
    assert M.payload()["curve"] is None and M.payload()["at"] is None


def test_partial_source_marks_stale_and_keeps_the_rest(env):
    M.refresh()
    M.FETCH["bls"] = lambda: {"us_unemp": [["2026-12", 4.2]], "us_cpi_yoy": []}
    assert "us_cpi_yoy" in M.refresh("us")["bls"]
    s = M.payload()["series"]
    assert s["us_unemp"]["value"] == 4.2 and s["us_cpi_yoy"]["value"] == 3.1 and s["us_cpi_yoy"]["stale"] is True


def test_missing_month_is_not_called_previous_month(env):
    """10 月缺值：11 月不可拿 9 月當「前月」。"""
    M.refresh()
    M.FETCH["tw_unemp"] = lambda: {"tw_unemp": [["2026-09", 3.4], ["2026-11", 3.3]]}
    with M._lock:
        M._mem["tw_unemp"]["series"]["tw_unemp"] = [["2026-09", 3.4]]
    M.refresh("tw")
    e = M.payload()["series"]["tw_unemp"]
    assert (e["value"], e["period"], e["prev"], e["prev_period"]) == (3.3, "2026-11", None, None)
    for a, b in (("2025-12", "2026-01"), ("2026-02", "2026-03")):                 # 跨年、短月份照樣找得到前月
        with M._lock:
            M._mem["tw_unemp"]["series"]["tw_unemp"] = [[a, 3.4], [b, 3.3]]
        assert M.payload()["series"]["tw_unemp"]["prev_period"] == a


def test_partial_failure_survives_restart_with_original_time(env, monkeypatch):
    notes = []
    monkeypatch.setattr(M, "_crawl", lambda s, st, **k: notes.append((s, st)))
    now = [1_798_300_000.0]
    monkeypatch.setattr(M.time, "time", lambda: now[0])
    M.refresh("us")
    now[0] += 86400
    M.FETCH["bls"] = lambda: {"us_unemp": [["2026-12", 4.2]], "us_cpi_yoy": []}
    M.refresh("us")
    assert notes[-1] == ("bls", "empty")                                         # 抓取紀錄不寫成功
    for restart in (False, True):
        if restart:
            M._reset_for_test()
        s = M.payload()["series"]
        assert s["us_cpi_yoy"]["stale"] is True and s["us_cpi_yoy"]["fetched_at"] == 1_798_300_000
        assert s["us_unemp"]["stale"] is False and s["us_unemp"]["fetched_at"] == 1_798_386_400
    now[0] += 20 * 3600                                                           # CPI 已 44 小時沒拿到：站主要知道
    assert any("36 小時" in p and "us_cpi_yoy" in p for p in M.problems())


def test_whole_failure_survives_restart_then_clears(env):
    M.refresh()
    ok = M.FETCH["tw_cpi"]
    M.FETCH["tw_cpi"] = lambda: (_ for _ in ()).throw(M.SourceError("HTTP 503"))
    M.refresh("tw")
    M._reset_for_test()
    s = M.payload()["series"]
    assert s["tw_cpi_yoy"]["stale"] is True and s["tw_cpi_yoy"]["value"] == 2.53 and s["tw_unemp"]["stale"] is False
    M.FETCH["tw_cpi"] = ok
    M.refresh("tw")
    M._reset_for_test()
    assert M.payload()["series"]["tw_cpi_yoy"]["stale"] is False


def test_curve_carries_stale(env):
    M.refresh()
    assert M.payload()["curve"]["stale"] is False
    M.FETCH["ust"] = lambda: (_ for _ in ()).throw(M.SourceError("HTTP 503"))
    M.refresh("us")
    assert M.payload()["curve"]["stale"] is True


def test_other_process_update_is_picked_up(env, monkeypatch):
    """新舊實例並存時，另一個程序寫進資料庫的新資料要讀得到；期限內不重讀、資料庫讀不到就照用手上的。"""
    M.refresh()
    k = M._META + "tw_unemp"
    rec = json.loads(env.d[k])
    rec["t"] += 10
    rec["series"]["tw_unemp"].append(["2026-12", 3.9])
    env.d[k] = json.dumps(rec)
    M._state["tried"] = M.time.time()
    assert M.payload()["series"]["tw_unemp"]["period"] != "2026-12"
    M._state["tried"] -= M._RELOAD + 1
    env.down = True
    assert M.payload()["series"]["tw_unemp"]["value"] is not None
    env.down = False
    M._state["tried"] -= M._RELOAD + 1
    assert M.payload()["series"]["tw_unemp"]["value"] == 3.9


@pytest.mark.parametrize("verb", ["get", "post"])
def test_download_stops_at_limit(env, monkeypatch, verb):
    big = _Resp(chunks=[b"x" * 1_000_000] * 50)
    seen = {}
    monkeypatch.setattr(M.requests, verb, lambda url, **k: seen.update(k) or big)
    with pytest.raises(M.SourceError, match="上限"):
        M._get("https://example.com/x") if verb == "get" else M._fetch_bls()
    assert seen["stream"] is True and big.read <= 9_000_000 and big.closed


def test_reload_from_database_after_restart(env):
    M.refresh()
    M._reset_for_test()
    assert M.payload()["series"]["ust_10y"]["value"] == 5.04
    assert M.refresh(max_age_h=26) == {s: "skip" for s in M.SOURCES}      # 開機補抓：剛抓過的不重抓


def test_round_trip_with_real_state_store(env, tmp_path, monkeypatch):
    import state_store
    from state_store import StateStore
    monkeypatch.setattr(state_store, "DB_PATH", str(tmp_path / "m.db"), raising=False)
    monkeypatch.setattr(state_store, "store", StateStore())
    assert set(M.refresh().values()) == {"ok"}
    M._reset_for_test()
    assert M.payload()["series"]["tw_signal"]["light"] == "紅"


def test_database_down_does_not_overwrite_history(env):
    env.down = True
    with pytest.raises(M.SourceError):
        M.refresh()
    assert M.payload() is None


def test_bls_asks_once_per_day_even_after_restart(env, monkeypatch):
    n = []

    monkeypatch.setattr(M.requests, "post", lambda url, json=None, **k: n.append(json) or _Resp(_bls(status="REQUEST_NOT_PROCESSED")))
    with pytest.raises(M.SourceError):
        M._fetch_bls()
    assert M._fetch_bls() is None and len(n) == 1             # 額度用完也不再送
    assert n[0]["seriesid"] == ["LNS14000000", "CUUR0000SA0"]
    monkeypatch.setattr(M, "_today", lambda: date(2026, 12, 28))
    with pytest.raises(M.SourceError):
        M._fetch_bls()
    assert len(n) == 2


def test_cbc_rate_blank_until_meeting_result_confirmed(env, monkeypatch):
    M.refresh()
    monkeypatch.setattr(M, "_today", lambda: date(2027, 3, 18))
    assert M.payload()["series"]["cbc_rate"]["value"] == 2.125          # 開會當天仍是現行利率
    monkeypatch.setattr(M, "_today", lambda: date(2027, 3, 19))
    e = M.payload()["series"]["cbc_rate"]
    assert e["value"] is None and e["pending"] == "2027-03-18" and e["last_known"] == 2.125
    assert any("2027-03-18" in p for p in M.problems())


def test_frozen_file_is_flagged(env, monkeypatch):
    M.refresh()
    monkeypatch.setattr(M, "_today", lambda: date(2027, 3, 20))
    assert M.payload()["series"]["tw_cpi_yoy"]["stale"] is True
    assert any("檔案網址可能換了" in p for p in M.problems())


def test_curve_uses_nearest_earlier_day_only(env):
    pts = [["2025-12-24", 4.0], ["2026-12-24", 5.0]]
    assert M._at(pts, date(2025, 12, 26)) == ["2025-12-24", 4.0]
    assert M._at(pts, date(2025, 12, 23)) is None and M._at(pts, date(2026, 3, 1)) is None


# ── 端點、權限、登錄 ──
def test_endpoints_and_member_whitelist(env):
    import app as A
    import protect
    assert {"/api/macro", "/api/macro/<key>"} <= set(protect.MEMBER_GET_RULES)
    M.refresh()
    with A.app.test_request_context("/api/macro/tw_signal"):
        h = A.app.view_functions["api_macro_history"]("tw_signal").get_json()
        assert h["points"][-1] == ["2026-10", 40, "紅"] and "spark" not in h
        body, code = A.app.view_functions["api_macro_history"]("../etc")
        assert code == 404
    src = (ROOT / "macro_official.py").read_text(encoding="utf-8")
    assert "stlouisfed" not in src and "mis.twse" not in src and "yahoo" not in src.lower()


def test_meeting_dates_match_calendar():
    js = (ROOT / "templates" / "dashboard" / "34-radar-market.js").read_text(encoding="utf-8")
    assert re.findall(r"'([\d-]+)'", re.search(r"const C16_CBC=\[(.*?)\]", js).group(1)) == M.CBC_MEETINGS
    assert M.CBC_CONFIRMED in M.CBC_MEETINGS


def test_registry_and_attribution():
    from crawler import registry, speed
    for s, m in M.SOURCES.items():
        assert m["sid"] in {x["id"] for x in registry.get(m["item"])["sources"]}, s
        assert registry.licence(m["sid"])["grade"] == "A" and registry.category(m["item"]) == "總經"
    assert speed.classify(M.URL_UST.format(y=2026)) == ("macro_ust", "us_treasury")
    assert speed.classify(M.URL_TW_SIGNAL) == ("macro_tw_signal", "ndc")
    t = "".join(a["t"] for a in M.attribution())
    for w in ("中央銀行", "行政院主計總處", "國家發展委員會", "政府資料開放授權條款", "U.S. Bureau of Labor Statistics",
              "not responsible for publication", "does not sanction or endorse", "no liability", "not affiliated"):
        assert w in t, w


def test_not_wired_into_strategy():
    for f in ("scanner.py", "signal_engine.py", "risk_manager.py", "strategy_version.py", "data_fetcher.py", "regime.py"):
        assert "macro_official" not in (ROOT / f).read_text(encoding="utf-8"), f


def test_bls_uses_the_owner_key_when_set(monkeypatch):
    """12/31：有自己的金鑰就用第 2 版，額度不和同一個對外 IP 的其他人共用；沒設照舊。"""
    monkeypatch.delenv("BLS_API_KEY", raising=False)
    assert M.bls_ask({"seriesid": ["A"]}) == (M.URL_BLS, {"seriesid": ["A"]})
    monkeypatch.setenv("BLS_API_KEY", " k1 ")
    url, body = M.bls_ask({"seriesid": ["A"]})
    assert url == "https://api.bls.gov/publicAPI/v2/timeseries/data/" and body == {"seriesid": ["A"], "registrationkey": "k1"}
