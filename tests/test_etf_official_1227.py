"""2026-12-27 ETF 官方淨值、費用、配息與上市類股指數。樣本檔取自投信投顧公會原始檔（只留幾列）；測試不連外網。
類股指數的樣本是依既有欄位合成的（證交所 OpenAPI 在開發環境連不上），名稱以正式環境第一次回應為準。"""
import json
import pathlib
import time
from datetime import date

import pytest

import etf_official as E
import sector_index as X

ROOT = pathlib.Path(__file__).resolve().parents[1]
DATA = ROOT / "tests" / "data" / "etf"


def _raw(n):
    return (DATA / f"{n}.csv").read_bytes()


class _Store:
    def __init__(self):
        self.d, self.down, self.writes = {}, False, []

    def read_metas(self, keys):
        return ("error", {}) if self.down else ("ok", {k: json.loads(self.d[k]) for k in keys if k in self.d})

    def read_meta(self, k):
        return ("error", None) if self.down else ("ok", json.loads(self.d[k])) if k in self.d else ("missing", None)

    def set_meta(self, k, v):
        self.writes.append(k)
        self.d[k] = json.dumps(v)
        return not self.down

    def set_meta_many(self, m):
        return all([self.set_meta(k, v) for k, v in m.items()])


def _etf(code, close, d, **kw):
    return {"code": code, "is_etf": True, "close": close, "quote_date": d, "trade_value": 1e6, **kw}


@pytest.fixture
def env(monkeypatch):
    import state_store
    st = _Store()
    st.files = {"nav": _raw("nav"), "fee": _raw("fee"), "div": _raw("div"), "fnav": _raw("fnav")}
    st.uni = [_etf("0050", 89.5, "2026-12-24"), _etf("0056", 44.8, "2026-12-24"), _etf("00679B", 26.4, "2026-12-24")]
    st.urls = []

    def get(url, **_k):
        s = next(k for k, m in E.SOURCES.items() if m["url"] == url)
        st.urls.append(s)
        if isinstance(st.files[s], Exception):
            raise st.files[s]
        return st.files[s]
    monkeypatch.setattr(state_store, "store", st)
    monkeypatch.setattr(E, "_today", lambda: date(2026, 12, 27))
    monkeypatch.setattr(E, "_crawl", lambda *a, **k: None)
    monkeypatch.setattr(E, "_few_ok", lambda: False)          # 前一天有開市：要求完整的檔案（休市日的情況在 test_fetch_0102.py）
    monkeypatch.setattr(E, "_get", get)
    monkeypatch.setattr(E, "_universe", lambda: st.uni)
    monkeypatch.setattr(E, "MIN_NAV", 5)
    monkeypatch.setattr(E, "MIN_ROWS", 3)
    monkeypatch.setattr(E.time, "sleep", lambda s: None)
    monkeypatch.setattr(E.requests, "get", lambda *a, **k: pytest.fail("測試不可連外網"))
    E._reset_for_test()
    X._reset_for_test()
    yield st
    E._reset_for_test()
    X._reset_for_test()


def _one(code):
    return E.attach([{"code": code}])[0]


def _nav_file(day, values):
    head = _raw("nav").decode("utf-8-sig").splitlines()[0]
    ids = {c: v["id"] for c, v in E.parse_nav(_raw("nav")).items()}
    rows = [f"{day},A,x,{ids[c]},F,{c},{v},0,0,AH11,TWD,{c}" for c, v in values.items()]
    return "\r\n".join([head, *rows]).encode("utf-8-sig")


def _div_file(month, cash=0.5):
    lines = _raw("div").decode("utf-8-sig").replace("202611", month).replace("202610", month).splitlines()
    return "\r\n".join([lines[0], *(",".join([*x.split(",")[:-1], str(cash)]) for x in lines[1:])]).encode("utf-8-sig")


# ── 解析：和官方原始檔相同 ──
def test_parse_nav_keeps_each_funds_own_date(env):
    d = E.parse_nav(_raw("nav"))
    assert (d["0050"]["d"], d["0050"]["nav"], d["00679B"]["d"], d["006201"]["nav"]) == ("2026-12-24", 89.08, "2026-12-23", 28.75)
    assert d["00687C"]["ccy"] == "USD" and not any(c.startswith("T") for c in d)
    assert d["00986B"]["nav"] is None and d["00986B"]["id"] == "00600887"      # 官方淨值欄是 *：不補值，仍可對費用與配息


def test_parse_fee_total_is_official_and_share_classes_share_one_fund(env):
    ids = {c: v["id"] for c, v in E.parse_nav(_raw("nav")).items()}
    d = E.parse_fee(_raw("fee"), ids)
    assert d["0050"] == [["2026-11", 0.01135, 0.00014, 0.00565, 0.00223, 0.00333]]
    assert d["00687B"] == d["00687C"] and d["00687B"][0][1] == 0.01273


def test_parse_div_and_month_coverage(env, monkeypatch):
    ids = {c: v["id"] for c, v in E.parse_nav(_raw("nav")).items()}
    d = E.parse_div(_raw("div"), ids)
    assert d["rows"]["00690"] == [["2026-11-17", 2.0, "TWD", "2026-12-04"]] and d["months"] == ["2026-11"] and d["unmapped"] == []
    monkeypatch.setattr(E, "_today", lambda: date(2026, 11, 20))                # 當月還沒過完：不算涵蓋
    assert E.parse_div(_raw("div"), ids)["months"] == []
    del ids["00690"]
    assert len(E.parse_div(_raw("div"), ids)["unmapped"]) == 1


@pytest.mark.parametrize("bad", [b"<html>blocked</html>", b"\xa4\xa4\xa4\xe5", "日期,基金統編\r\n1,2".encode()])
def test_wrong_content_is_rejected(env, bad):
    with pytest.raises(E.SourceError):
        E.parse_nav(bad)


def test_truncated_file_does_not_replace_last_good(env, monkeypatch):
    E.refresh()
    monkeypatch.setattr(E, "MIN_NAV", 50)
    assert "只解析出" in E.refresh(["nav"])["nav"]
    r = _one("0050")
    assert r["nav"] == 89.08 and E.info()["status"]["nav"]["stale"] is True


# ── 折溢價：只用同一天、新臺幣計價 ──
def test_premium_only_same_day_and_twd(env):
    env.uni.append(_etf("00687C", 9.0, "2026-12-23"))
    assert E.refresh() == {"nav": "ok", "fee": "ok", "div": "ok", "fnav": "ok"}
    a, b, c, z = _one("0050"), _one("00679B"), _one("00687C"), _one("00636K")
    assert (a["premium_pct"], a["premium_close"], a["premium_why"]) == (0.47, 89.5, None)          # (89.5-89.08)/89.08
    assert b["nav_date"] == "2026-12-23" and (b["premium_pct"], b["premium_why"]) == (None, "no_close")   # 收盤是 12/24
    assert (c["premium_pct"], c["premium_why"]) == (None, "fx")
    assert (z["nav"], z["premium_why"], z["div_why"], z["div_sum"]) == (None, "no_nav", "no_nav", None)
    assert set(E.WHY) >= {"no_close", "fx", "no_nav", "split", "no_data"} and "自行計算" in E.info()["labels"]["premium"]


def test_late_nav_pairs_with_stored_close(env):
    E.refresh(["nav"])
    env.uni = [_etf("00679B", 27.0, "2026-12-28")]
    env.files["nav"] = _nav_file("20261224", {c: 26.0 for c in ("0050", "0056", "00679B", "00690", "006201")})
    E.refresh(["nav"])
    r = _one("00679B")
    assert (r["nav_date"], r["premium_close"], r["premium_pct"]) == ("2026-12-24", 26.4, 1.54)     # 用 12/24 存下的收盤，不是 12/28
    assert E.detail("00679B")["nav_history"] == [["2026-12-23", 26.3033, None], ["2026-12-24", 26.0, 1.54]]


def test_close_fills_in_later_and_is_not_wiped(env):
    uni, env.uni = env.uni, []
    E.refresh(["nav"])
    assert _one("0050")["premium_why"] == "no_close"
    env.uni = uni
    E.refresh(["nav"])                                      # 隔天早上官方收盤到了
    assert _one("0050")["premium_pct"] == 0.47
    env.uni = []
    env.d.pop(E._CLOSES)
    E.refresh(["nav"])
    assert _one("0050")["premium_pct"] == 0.47


def test_only_official_closes_are_used():
    good = _etf("0050", 89.5, "2026-12-24")
    bad = [dict(good, code=f"00{i}", **k) for i, k in enumerate((
        {"live": True, "live_final": True}, {"intraday_base": True}, {"phase_unknown": True}, {"price_is_ref": True},
        {"trade_value": None}, {"trade_value": 0}, {"close": None}, {"quote_date": None}, {"is_etf": False}), 50)]
    assert E.official_closes([good, *bad, {"code": "2330", "close": 1, "quote_date": "2026-12-24", "trade_value": 1}]) == {"2026-12-24": {"0050": 89.5}}


# ── 費用率 ──
def test_fee_is_not_annualised_until_twelve_months(env):
    E.refresh()
    r = _one("0050")
    assert (r["fee_pct"], r["fee_month"], r["fee_12m_pct"]) == (0.01135, "2026-11", None)
    lab = E.info()["labels"]["fee"]
    assert "含交易成本" in lab and "內扣" not in json.dumps(E.info(), ensure_ascii=False)
    d = E.detail("00690")["fee_detail"]
    assert d["total"] == 0.04368 and d["parts_match"] is False             # 官方合計和細項相加不同：照官方合計，並標出來
    raw = _raw("fee").decode("utf-8-sig")
    for m in [f"2026{i:02d}" for i in range(1, 11)] + ["202512"]:
        env.files["fee"] = raw.replace("202611", m).encode("utf-8-sig")
        assert E.refresh(["fee"])["fee"] == "ok"
    r = _one("0050")
    assert r["fee_month"] == "2026-11" and r["fee_12m_pct"] == round(0.01135 * 12, 5)


# ── 配息累計 ──
def test_dividend_sum_reports_start_month_and_zero_is_not_missing(env):
    E.refresh()
    a, b = _one("00690"), _one("0050")
    assert (a["div_sum"], a["div_n"], a["div_from"], a["div_to"]) == (2.0, 1, "2026-11", "2026-11")
    assert (a["last_ex_date"], a["last_ex_cash"]) == ("2026-11-17", 2.0)
    assert (b["div_sum"], b["div_n"], b["last_ex_date"], b["div_why"]) == (0.0, 0, None, None)      # 這段期間沒配息，不是沒資料
    i = E.info()
    assert i["status"]["div"]["full"] is False and "自 2026-11 起" in i["labels"]["div"]


def test_dividend_window_rolls_and_gap_restarts(env, monkeypatch):
    months = [f"2026{m:02d}" for m in range(1, 13)] + ["202701"]
    monkeypatch.setattr(E, "_today", lambda: date(2027, 2, 20))
    E.refresh(["nav"])
    for m in months:
        env.files["div"] = _div_file(m)
        assert E.refresh(["div"])["div"] == "ok"
    r = _one("00690")
    assert (r["div_from"], r["div_to"], r["div_n"], r["div_sum"]) == ("2026-02", "2027-01", 12, 6.0)
    assert E.info()["status"]["div"]["full"] and E.info()["labels"]["div"] == "近 12 個月配息"
    assert E.run_start(["2026-06", "2026-07", "2026-09", "2026-10"]) == "2026-09"      # 漏一個月就重算，不硬湊
    assert E.run_start([]) is None and E._prev_month("2026-01") == "2025-12" and E._prev_month("2026-12", -1) == "2027-01"


def test_dividend_not_summed_across_split(env):
    env.files["nav"] = _nav_file("20261110", {c: 100.0 for c in ("0050", "0056", "00690", "006201", "00679B")})
    E.refresh(["nav"])
    env.files["nav"] = _nav_file("20261224", {"0050": 25.0, "0056": 101.0, "00690": 25.0, "006201": 99.0, "00679B": 100.0})
    E.refresh()
    r = _one("00690")
    assert (r["div_sum"], r["div_why"], r["last_ex_cash"]) == (None, "split", 2.0)
    assert _one("006201")["div_sum"] == 0.9


# ── 抓取規則、沿用、保留期限 ──
def test_sources_fail_independently_and_keep_old_values(env):
    E.refresh()
    env.files["fee"] = E.SourceError("HTTP 500")
    out = E.refresh()
    assert out["nav"] == out["div"] == "ok" and "HTTP 500" in out["fee"]
    s = E.info()["status"]
    assert s["fee"]["stale"] and not s["nav"]["stale"] and _one("0050")["fee_pct"] == 0.01135
    E._reset_for_test()                                     # 重啟後讀回，仍標沿用
    assert E.info()["status"]["fee"]["stale"] and _one("0050")["nav"] == 89.08


def test_stops_when_refused(env):
    env.files["nav"] = E.SourceError("HTTP 403")
    assert list(E.refresh()) == ["nav", "fnav"] and env.urls == ["nav", "fnav"]      # 公會那台停手；集保是另一台主機，照抓


def test_fee_needs_nav_mapping_first(env):
    assert "還沒有淨值檔" in E.refresh(["fee"])["fee"] and E.problems()


def test_database_down_does_not_overwrite_history(env):
    E.refresh()
    n = len(env.writes)
    E._reset_for_test()
    env.down = True
    with pytest.raises(E.SourceError):
        E.refresh()
    assert len(env.writes) == n and E.info() is None


def test_history_is_bounded(env, monkeypatch):
    E.refresh(["nav"])
    k = E._HIST + "0050"
    env.d[k] = json.dumps({"nav": [[date.fromordinal(738000 + i).isoformat(), 10.0, None] for i in range(450)]})
    E.refresh(["nav"])
    h = json.loads(env.d[k])["nav"]
    assert len(h) == E.NAV_KEEP and h[-1][:2] == ["2026-12-24", 89.08]
    rows = [[f"{y}-{m:02d}", 1] for y in range(2022, 2027) for m in range(1, 13)]
    kept = E._keep_months("x", rows)
    assert len(kept) == E.MONTH_KEEP and kept[-1][0] == "2026-12"
    # 容量：說明寫的上限（一檔 18 KB）要成立
    full = {"nav": [["2026-12-24", 1000.1234, 1000.15]] * 400, "fee": [["2026-11", 0.01135, 0.00014, 0.00565, 0.00223, 0.00333]] * 36,
            "div": [["2026-11-17", 0.123, "TWD", "2026-12-04"]] * 36}
    assert len(json.dumps(full)) < 18_500


def test_unchanged_file_does_not_rewrite_history(env):
    E.refresh()
    env.writes.clear()
    E.refresh()
    assert not [w for w in env.writes if w.startswith(E._HIST)]


def test_stops_updating_is_reported_and_boot_skips_fresh(env, monkeypatch):
    E.refresh()
    assert E.problems() == [] and set(E.refresh(max_age_h=26).values()) == {"skip"}
    monkeypatch.setattr(E, "_today", lambda: date(2027, 1, 12))
    assert E.info()["status"]["nav"]["stale"] and any("停在 2026-12-24" in p for p in E.problems())


def test_download_is_capped_and_identifies_honestly(monkeypatch):
    class R:
        status_code = 200

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

        def iter_content(self, n):
            while True:
                yield b"x" * n
    seen = {}
    monkeypatch.setattr(E.requests, "get", lambda url, **k: seen.update(k) or R())
    with pytest.raises(E.SourceError):
        E._get("https://x", cap=200_000)
    assert seen["stream"] is True and "Mozilla" not in seen["headers"]["User-Agent"]


# ── 端點 ──
def test_etf_endpoint_has_official_fields_and_never_fetches(env, monkeypatch):
    import app as A
    import calendar_events
    import etf_info
    import stock_universe
    E.refresh()
    env.urls.clear()
    monkeypatch.setattr(stock_universe, "build_live_universe", lambda **k: [dict(u, name="x", market="TSE") for u in env.uni])
    monkeypatch.setattr(etf_info, "get_info", lambda: {"date": "2026-12-25", "funds": {}, "stale": False})
    monkeypatch.setattr(calendar_events, "get_ex_dividend", lambda *a, **k: {"items": []})
    f = A.app.view_functions["api_etf"]
    f = getattr(f, "__wrapped__", f)
    with A.app.test_request_context("/api/etf"):
        d = f().get_json()
    r = {x["code"]: x for x in d["items"]}["0050"]
    assert r["nav"] == 89.08 and r["premium_pct"] == 0.47 and r["price"] == 89.5 and r["ex_date"] is None
    o = d["official"]
    assert o["source"] == "投信投顧公會（政府資料開放授權條款第 1 版）" and "證券期貨局" in o["attribution"][0]["t"] and env.urls == []
    monkeypatch.setattr(E, "info", lambda: None)            # 官方資料讀不到：行情照常
    with A.app.test_request_context("/api/etf"):
        d = f().get_json()
    assert d["official"] is None and len(d["items"]) == 3


def test_detail_is_json_and_attached_only_to_etfs(env):
    E.refresh()
    d = json.loads(json.dumps(E.detail("00690")))
    assert d["div_history"] == [{"ex_date": "2026-11-17", "cash": 2.0, "ccy": "TWD", "pay_date": "2026-12-04"}]
    assert d["fee_history"][0]["month"] == "2026-11" and d["history_failed"] is False and d["attribution"]
    src = (ROOT / "routes" / "research.py").read_text(encoding="utf-8")
    assert 'if code.startswith("00"):' in src and "etf_official.detail(code)" in src


def test_registry_schedule_and_isolation():
    from crawler import registry, speed
    for m in E.SOURCES.values():
        assert registry.licence(m["sid"])["grade"] == "A" and "顯名" in registry.licence(m["sid"])["basis"]
        assert speed.classify(m["url"]) == (m["item"], m["sid"]) and registry.audience(m["item"])["member"]["on"] == 1
    from requests.models import PreparedRequest
    p = PreparedRequest()
    p.prepare_url(E.SOURCES["fee"]["url"], None)
    assert speed.classify(p.url) == ("etf_fee", "sitca_fee")               # 實際送出的網址是百分號編碼
    for f in ("scanner.py", "signal_engine.py", "risk_manager.py", "strategy_version.py", "data_fetcher.py", "regime.py"):
        t = (ROOT / f).read_text(encoding="utf-8")
        assert "etf_official" not in t and "sector_index" not in t, f


def test_job_passes_source_and_swallows_errors(monkeypatch):
    import scheduled_jobs as J
    calls = []
    monkeypatch.setattr(J, "_mem_hold", lambda n: False)
    monkeypatch.setattr(E, "refresh", lambda only=None, max_age_h=0: calls.append((only, max_age_h)) or {})
    monkeypatch.setattr(E, "problems", lambda: ["投信投顧公會「x」還沒有成功抓過（HTTP 500）"])
    sent = []
    monkeypatch.setattr(J, "_alert_once", lambda k, t, *a, **kw: sent.append(k))
    J.job_etf_official()
    J.job_etf_official("nav")
    J.job_etf_official("", True)
    assert calls == [(None, 0), (["nav", "fnav"], 0), (None, 26)] and "HTTP" not in sent[0]
    monkeypatch.setattr(E, "refresh", lambda *a, **k: 1 / 0)
    J.job_etf_official()                                       # 失敗不往外丟


# ── 上市類股指數 ──
NAMES = ["水泥", "食品", "塑膠", "半導體", "光電", "航運", "金融保險", "電子", "鋼鐵", "汽車", "其他電子"]


def _mi(d="1151224", tx=(40000.0, "+", 400.0), extra=(), names=NAMES, pct_signed=True):
    def row(name, close, sg, pts):
        chg = pts if sg == "+" else -pts
        p = round(chg / (close - chg) * 100, 2)
        return {"日期": d, "指數": name, "收盤指數": f"{close:,.2f}", "漲跌": sg, "漲跌點數": f"{pts:,.2f}",
                "漲跌百分比": str(p if pct_signed else abs(p)), "特殊處理註記": ""}
    out = [row("發行量加權股價指數", *tx), row("寶島股價指數", 100.0, "+", 1.0), row("水泥類報酬指數", 300.0, "+", 3.0)]
    out += [row(n + "類指數", 1000.0 + i, "-" if i % 2 else "+", 10.0) for i, n in enumerate(names)]
    return out + list(extra)


def test_sector_parse_takes_price_indices_only():
    p = X.parse(_mi())
    assert p["date"] == "2026-12-24" and p["taiex"] == [40000.0, 1.01] and len(p["items"]) == len(NAMES)
    assert p["items"]["水泥類指數"] == [1000.0, 1.01] and p["items"]["食品類指數"] == [1001.0, -0.99]
    assert X.parse(_mi(pct_signed=False)) == p                              # 百分比沒帶負號時，方向看符號欄


def test_sector_parse_skips_unknown_and_inconsistent_rows():
    bad = [{"日期": "1151224", "指數": "壞掉類指數", "收盤指數": "--", "漲跌": "", "漲跌點數": "", "漲跌百分比": ""},
           {"日期": "1151224", "指數": "矛盾類指數", "收盤指數": "100", "漲跌": "+", "漲跌點數": "1", "漲跌百分比": "-1.01"},
           {"日期": "1151224", "指數": "差太多類指數", "收盤指數": "100", "漲跌": "+", "漲跌點數": "1", "漲跌百分比": "9.9"}, "x", {"a": 1}]
    assert set(X.parse(_mi(extra=bad))["items"]) == {n + "類指數" for n in NAMES}
    assert X.parse(_mi(names=NAMES[:3])) is None                            # 太少：當成格式變了
    for junk in (None, {}, [], [1], _mi()[1:]):
        assert X.parse(junk) is None


def test_sector_record_accumulates_and_payload(env):
    assert X.payload() is None
    X._reset_for_test()
    assert X.record(_mi()) is True and X.record(_mi()) is False             # 同一天內容相同不重寫
    d = X.payload()
    it = {i["label"]: i for i in d["items"]}
    assert (d["date"], d["days"], d["since"], d["history"]) == ("2026-12-24", 1, "2026-12-24", None)
    assert it["半導體"]["vs_taiex"] == round(it["半導體"]["change_pct"] - 1.01, 2) and it["半導體"]["name"] == "半導體類指數"
    for i in range(1, 20):
        assert X.record(_mi(d=f"11601{i:02d}", names=NAMES + ["新增"] if i == 19 else NAMES))
    d = X.payload()
    assert d["days"] == 20 and len(d["history"]["dates"]) == 20
    assert d["history"]["closes"]["新增類指數"][:19] == [None] * 19            # 之前沒有的不補
    assert X.record(_mi(d="1151223")) and X.payload()["date"] == "2027-01-19"   # 較舊的一天只補歷史，不蓋掉最新值


def test_sector_record_never_breaks_caller(env, monkeypatch):
    env.down = True
    assert X.record(_mi()) is False and env.writes == []
    import index_contrib as ic

    class R:
        status_code = 200

        def json(self):
            return _mi()
    urls = []
    monkeypatch.setattr(ic, "_get", lambda u, **k: urls.append(u) or R())
    monkeypatch.setattr(X, "parse", lambda r: 1 / 0)
    assert ic._fetch_index("openapi")["close"] == 40000.0 and len(urls) == 1  # 類股指數出錯不影響加權指數，也沒有多連線


# ── 12/28 期貨信託 ETF（集保結算所）─────────────────────────────────
def test_futures_nav_file_keeps_only_listed_etfs():
    d = E.parse_fnav(_raw("fnav"))
    assert set(d) == {"00635U", "00642U", "00674R", "00682U", "00683L", "00693U", "00738U", "00763U"}      # 沒有上市的黃金基金不收
    r = d["00635U"]["rows"]
    assert len(r) == 19 and r[0] == ["2026-11-30", 37.26] and r[-1] == ["2026-12-24", 37.07] and d["00635U"]["ccy"] == "TWD"
    few = b"\n".join(x for x in _raw("fnav").splitlines() if not x.split(b",")[1:2] or x.split(b",")[1][:5] in ("基金代碼".encode()[:5], b"00635"))
    with pytest.raises(E.SourceError):
        E.parse_fnav(few)


def test_futures_etf_nav_premium_and_reasons(env):
    env.uni = [_etf("00635U", 37.2, "2026-12-24"), _etf("0050", 89.5, "2026-12-24")]
    E.refresh()
    o = E.detail("00635U")
    assert (o["nav"], o["nav_date"], o["premium_pct"]) == (37.07, "2026-12-24", round((37.2 - 37.07) / 37.07 * 100, 2))
    assert len(o["nav_history"]) == 19 and o["fee_pct"] is None and o["fee_why"] == o["div_why"] == "fut" and o["div_n"] is None
    assert o["status"]["nav"]["period"] == "2026-12-24" and "集保結算所" in o["attribution"][0]["t"]
    assert E.detail("0050")["fee_why"] is None
    env.files["fnav"] = E.SourceError("HTTP 500")                       # 集保失敗：公會的照常，期貨 ETF 沿用並標示
    out = E.refresh()
    assert out["nav"] == "ok" and "HTTP 500" in out["fnav"]
    o = E.detail("00635U")
    assert o["nav"] == 37.07 and o["status"]["nav"]["stale"] and not E.detail("0050")["status"]["nav"]["stale"]


def test_futures_nav_survives_when_the_other_source_never_worked(env):
    env.files["nav"] = E.SourceError("HTTP 500")
    env.uni = [_etf("00635U", 37.2, "2026-12-24")]
    E.refresh()
    assert E.detail("00635U")["premium_pct"] is not None and E.detail("0050")["premium_why"] == "no_data"
