"""12/30 台股資料的第二個官方入口（backup_tw.py）：主來源這次失敗才問、較舊不覆蓋、被擋就停、主來源正常時輸出不變。
tests/data/tw_1230/ 是 12/30 實際下載的檔案裁剪；公開資訊觀測站的檔沙箱連不到，用 OpenAPI 的欄名自編。"""
import json
import os
import time
from datetime import datetime, timedelta, timezone

import pytest

import backup_sources as bs
import backup_tw as tw
import calendar_company as cc
import company_info as ci
import market_extras as mx
import official_pack as op
import taifex as T
from state_store import store

HERE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "tw_1230")
raw = lambda n: open(os.path.join(HERE, n), "rb").read()
TX = {"futures": "futures.csv", "options": "options.csv", "pcr": "pcr.csv", "large": "large.csv"}
HTML = b"<!DOCTYPE html><html><title>Just a moment...</title></html>"
TODAY = datetime.now(timezone(timedelta(hours=8))).date()
day = lambda n: (TODAY + timedelta(days=n)).strftime("%Y/%m/%d")


class R:
    def __init__(self, content=b"", code=200, headers=None):
        self.content, self.status_code, self.headers = content, code, headers or {}
        self.ok = code < 400

    def json(self):
        return json.loads(self.content)


@pytest.fixture
def net(monkeypatch):
    """備援的連線（engine.client.get）；沒準備回應的網址不該被問到。"""
    from engine import client
    box = {"calls": [], "body": {}}

    def get(url, **k):
        box["calls"].append(url)
        r = next((v for u, v in box["body"].items() if u in url), None)
        assert r is not None, f"不該問 {url}"
        if isinstance(r, Exception):
            raise r
        return r if isinstance(r, R) else R(r)
    monkeypatch.setattr(client, "get", get)
    block = {"until": 0.0, "since": None, "n": 0, "loaded": True}
    monkeypatch.setattr(T, "_web_block", block)
    monkeypatch.setattr(T.block_cooldown, "_save", lambda *a: None)
    monkeypatch.setattr(ci, "_cache", {})
    monkeypatch.setattr(ci, "_PARTIAL", {})
    monkeypatch.setattr(ci, "_RETRY_SLEEP", 0)
    return box


# ── 期交所 ──
def _tx(monkeypatch, primary):
    """primary：{項目路徑片段: 回應或例外}；網站 CSV 與 FinMind 都不該用到。"""
    def get(path, tries=3):
        r = next(v for k, v in primary.items() if k in path)
        if isinstance(r, Exception):
            raise r
        return r
    monkeypatch.setattr(T, "_get", get)
    monkeypatch.setattr(T, "_need_newer", lambda d, now=None: not d)
    monkeypatch.setattr(T, "_tpe_now", lambda: datetime(2026, 12, 30, 9, 0))


DOWN = {"/": RuntimeError("HTTP 503")}


def _files(net):
    net["body"].update({tw.TAIFEX_NAMES[k] + "": raw(f) for k, f in TX.items()})


def test_taifex_failure_uses_the_open_data_file(monkeypatch, net):
    _tx(monkeypatch, DOWN)
    _files(net)
    out = T.fetch_taifex()
    api = T.parse_futures(json.loads(raw("futures_api.json")))
    assert out["futures"] == api and api["date"] == "2026-12-29"             # 和同一天的 OpenAPI 內容一模一樣
    assert out["pcr"] == T.parse_pcr(json.loads(raw("pcr_api.json")))
    assert out["options_date"] == "2026-12-29" and out["options"]["外資及陸資"].keys() == {"call_net_oi", "put_net_oi"}
    assert out["options"]["自營商"]["call_net_oi"] == 8359
    assert out["large"]["date"] == "2026-12-29" and out["large"]["top10_net_pct"] == 14.0
    assert {out[f"{k}_source"] for k in TX} == {"期交所開放資料檔"} and len(out["errors"]) == 4
    asked = lambda: [u for u in net["calls"] if "dataset/14718" not in u]       # 單獨跑時會順便問一次休市表，不算
    n = len(asked())
    T.fetch_taifex()
    assert n == 4 and len(asked()) == 4                                  # 短時間內沿用，不重複抓


def test_taifex_normal_never_asks_and_output_is_unchanged(monkeypatch, net):
    fut, pcr = json.loads(raw("futures_api.json")), json.loads(raw("pcr_api.json"))
    txt = lambda f: T.CsvText(raw(f).decode("utf-8-sig"))
    _tx(monkeypatch, {"FuturesContracts": fut, "PutCallRatio": pcr, "CallsAndPuts": txt("options.csv"), "LargeTraders": txt("large.csv")})
    out = T.fetch_taifex()
    out.pop("at")
    rows = T.csv_rows(txt("options.csv"), "options")
    label = "期交所 OpenAPI（CSV 格式）"
    assert out == {"errors": [], "futures": T.parse_futures(fut), "pcr": T.parse_pcr(pcr), "options": T.parse_options(rows),
                   "options_date": "2026-12-29", "options_source": label, "large_source": label,
                   "large": T.parse_large(T.csv_rows(txt("large.csv"), "large"))}
    assert net["calls"] == []


def test_taifex_only_the_failed_item_is_asked(monkeypatch, net):
    fut, pcr = json.loads(raw("futures_api.json")), json.loads(raw("pcr_api.json"))
    _tx(monkeypatch, {"FuturesContracts": fut, "PutCallRatio": pcr, "CallsAndPuts": [], "LargeTraders": T.NoData("只有標題")})
    _files(net)
    out = T.fetch_taifex()
    assert len(net["calls"]) == 2 and out["options"] and out["large"] and "futures_source" not in out


@pytest.mark.parametrize("resp", [R(HTML), R(b"no", 403), R(b"slow", 429), R(HTML, 503, {"cf-mitigated": "challenge"})])
def test_taifex_refusal_stops_the_whole_host(monkeypatch, net, resp):
    _tx(monkeypatch, DOWN)
    net["body"]["data_gov"] = resp
    posts = []
    monkeypatch.setattr(T.requests, "post", lambda *a, **k: posts.append(1))
    asked = lambda: [u for u in net["calls"] if "taifex" in u]                # 休市表備援（data.gov.tw）可能也在問，不算
    T.fetch_taifex()
    T.fetch_taifex()
    assert len(asked()) == 1 and posts == []                             # 其他三個檔、網站 CSV 都不再試
    assert T._web_block["until"] > time.time() and T._web_block["n"] == 1
    T._web_block["until"] = 0.0                                               # 網站那邊的冷卻到了，開放資料檔仍停滿 6 小時
    assert tw.taifex_file("pcr", dict) is None and len(asked()) == 1
    assert bs._mem["host:www.taifex.com.tw"][0] - time.time() > 5.9 * 3600


def test_taifex_cooling_from_website_is_respected(monkeypatch, net):
    _tx(monkeypatch, DOWN)
    T._web_block["until"] = time.time() + 600
    out = T.fetch_taifex()
    assert net["calls"] == [] and not any(out.get(k) for k in TX)


def test_taifex_bad_or_old_file_never_replaces_newer(monkeypatch, net):
    _tx(monkeypatch, DOWN)
    net["body"]["data_gov"] = "日期,別的欄位\n20261229,1\n".encode()
    assert not any(T.fetch_taifex().get(k) for k in TX)                       # 欄位對不上：當失敗
    bs._mem.clear()
    _files(net)
    net["body"].pop("data_gov")
    old = {"futures": {"date": "2026-12-30", "items": {"外資及陸資": {"equiv_net_oi": 1}}, "v": 2}, "options": {"投信": {"call_net_oi": 1}},
           "options_date": "2026-12-30", "pcr": [{"date": "2026-12-30", "oi_ratio": 1, "vol_ratio": 1}], "large": {"date": "2026-12-30"}}
    v = T.merge_keep_last(T.fetch_taifex(), old)
    assert all(v[k] == old[k] for k in old)


# ── 集保 ──
def _tdcc(monkeypatch, r):
    monkeypatch.setattr(ci.source_client, "get", (lambda f: lambda url, **k: r if url == ci.TDCC_DISPERSION_URL else f(url, **k))(ci.source_client.get))


def test_tdcc_backup_gives_the_same_numbers(monkeypatch, net):
    store.set_meta("tdcc_last_good", None)
    _tdcc(monkeypatch, R(raw("tdcc.csv")))
    a = ci.get_dispersion("2330")
    assert net["calls"] == [] and "source" not in a and a["date"] == "20261224"
    ci._cache.clear()
    store.set_meta("tdcc_last_good", None)
    _tdcc(monkeypatch, R(b"", 503))
    net["body"][tw.TDCC_API] = raw("tdcc.json")
    b = ci.get_dispersion("2330")
    assert b.pop("source") == "集保結算所 OpenAPI" and b == a and b["stale"] is False
    assert (a["big_pct"], a["k1000_pct"], a["holders"]) == (86.81, 84.09, 3383316)
    store.set_meta("tdcc_last_good", None)


@pytest.mark.parametrize("have,used", [("20261231", False), ("20261224", True), ("20261218", True)])
def test_tdcc_backup_never_goes_back_in_time(monkeypatch, net, have, used):
    store.set_meta("tdcc_last_good", {"date": have, "map": {"2330": {"big": 1.0, "k1000": 1.0, "small": 1.0, "holders": 1.0}}})
    _tdcc(monkeypatch, R(b"", 503))
    net["body"][tw.TDCC_API] = raw("tdcc.json")
    r = ci.get_dispersion("2330")
    assert (r["date"], r["stale"], r["big_pct"]) == (("20261224", False, 86.81) if used else (have, True, 1.0))
    store.set_meta("tdcc_last_good", None)


@pytest.mark.parametrize("bad", [HTML, b"[]", raw("tdcc.json")[:-40], b'[{"a":"1"}]', TimeoutError("t")])
def test_tdcc_backup_failure_keeps_the_last_copy(monkeypatch, net, bad):
    store.set_meta("tdcc_last_good", {"date": "20261218", "map": {"2330": {"big": 1.0}}})
    _tdcc(monkeypatch, R(b"", 503))
    net["body"][tw.TDCC_API] = bad
    r = ci.get_dispersion("2330")
    assert r["date"] == "20261218" and r["stale"] is True
    ci._cache.clear()
    ci.get_dispersion("2330")
    assert len(net["calls"]) == 1                                             # 30 分鐘內（被擋 6 小時內）不再問
    store.set_meta("tdcc_last_good", None)


# ── 公開資訊觀測站開放資料檔 ──
def _csv(head, *rows):
    return ("\ufeff" + "\r\n".join(",".join(f'"{c}"' for c in r) for r in ([h + " " for h in head], *rows))).encode()


AGM = ("出表日期", "公司代號", "公司名稱", "股東常(臨時)會", "開會日期", "開會地點", "是否改選董監")
api_agm = lambda c, n: {"出表日期": day(0), "公司代號": c, "公司名稱": "測" + c, "股東常(臨時)會": "臨時會", "開會日期": day(n), "開會地點": "甲", "是否改選董監": "否"}


def _agm(monkeypatch, tse, otc):
    def js(url):
        r = tse if url == cc.TWSE_AGM else otc
        if isinstance(r, Exception):
            raise r
        return r
    monkeypatch.setattr(cc, "_json", js)
    return cc._fetch_agm({"rows": [{"c": "9002", "n": "舊", "d": (TODAY + timedelta(days=3)).isoformat(), "m": "OTC", "k": "常會", "pl": None, "el": None}]})


def test_agm_backup_only_for_the_failed_market(monkeypatch, net):
    ok = _agm(monkeypatch, [api_agm("9001", 5)], [api_agm("9003", 6)])
    assert net["calls"] == [] and ok["part"] is None and not any("s" in x for x in ok["rows"])
    net["body"]["t187ap41_O.csv"] = _csv(AGM, (day(0), "9003", "測9003", "臨時會", day(6), "甲", "否"))
    r = _agm(monkeypatch, [api_agm("9001", 5)], RuntimeError("down"))
    assert [{k: v for k, v in x.items() if k != "s"} for x in r["rows"]] == ok["rows"]          # 內容和主來源一樣，只多出處
    assert [x.get("s") for x in r["rows"]] == [None, "mops"] and "公開資訊觀測站" in r["part"]
    monkeypatch.setattr(cc, "rec", lambda s: {"rows": r["rows"]} if s == "agm" else {})
    names = [e["source"]["name"] for e in cc.ev_agm("", "9")]
    assert "證交所" in names[0] and names[1] == "公開資訊觀測站開放資料（股東會彙整表）"


@pytest.mark.parametrize("bad", [HTML, _csv(("代號", "日期"), ("9003", "x")), _csv(AGM), TimeoutError("t"),
                                 _csv(AGM, (day(-30), "9003", "測", "臨時會", day(6), "甲", "否")),        # 檔案一個月沒更新
                                 _csv(AGM, (day(0), "9003", "測", "臨時會", day(-6), "甲", "否"))])       # 手上還有未到的，檔案只剩過去的
def test_agm_bad_backup_keeps_the_last_copy(monkeypatch, net, bad):
    net["body"]["t187ap41_O.csv"] = bad
    r = _agm(monkeypatch, [api_agm("9001", 5)], RuntimeError("down"))
    assert [x["c"] for x in r["rows"]] == ["9001", "9002"] and "上櫃（RuntimeError" in r["part"]


def test_mops_mismatch_logs_headers_not_content(net, caplog):
    net["body"]["t187ap41_L.csv"] = _csv(("代號", "新欄位"), ("9003", "內容不可出現"))
    assert tw.mops_table("t187ap41", "TSE") is None
    assert "新欄位" in caplog.text and "內容不可出現" not in caplog.text


def test_mops_refusal_stops_every_file_on_that_host(net):
    net["body"]["mopsfin"] = R(b"", 403)
    for t in tw.MOPS_NEED:
        assert tw.mops_table(t, "TSE") is None and tw.mops_table(t, "OTC") is None
    assert len(net["calls"]) == 1


PROF = ("出表日期", "公司代號", "公司名稱", "公司簡稱", "產業別", "董事長", "上櫃日期", "實收資本額", "已發行普通股數或TDR原股發行股數")
BOARD = ("出表日期", "資料年月", "公司代號", "公司名稱", "職稱", "姓名", "目前持股", "設質股數")
L3 = [{"公司代號": "9001", "公司簡稱": "甲", "產業別": "24", "已發行普通股數或TDR原股發行股數": "1000"}]
O3 = [{"SecuritiesCompanyCode": "9002", "CompanyName": "乙", "SecuritiesIndustryCode": "24", "IssueShares": "2000", "DateOfListing": "20200102"}]
L11 = [{"資料年月": "11511", "公司代號": "9001", "職稱": "董事長本人", "姓名": "A", "目前持股": "100", "設質股數": "10"}]
O11 = [{"資料年月": "11511", "公司代號": "9002", "職稱": "董事本人", "姓名": "B", "目前持股": "500", "設質股數": "0"}]
prof_o = lambda ind="24": _csv(PROF, (day(0), "9002", "乙公司", "乙", ind, "C", "2020/1/2", "20,000", "2,000"))


def _ci(monkeypatch, down=()):
    api = {ci.TWSE_INFO_URL: L3, ci.TPEX_INFO_URL: O3, ci.TWSE_BOARD_URL: L11, ci.TPEX_BOARD_URL: O11}

    def get(url, *a, **k):
        if url in down:
            raise RuntimeError("HTTP 503")
        return api[url]
    monkeypatch.setattr(ci, "_get_json", get)


def test_profile_and_board_backup(monkeypatch, net):
    _ci(monkeypatch)
    p, b = ci.get_profile("9002"), ci.get_board_holding("9002")
    assert net["calls"] == [] and "source" not in p and "source" not in b and b["ratio"] == 25.0
    ci._cache.clear()
    _ci(monkeypatch, (ci.TPEX_INFO_URL, ci.TPEX_BOARD_URL))
    net["body"].update({"t187ap03_O.csv": prof_o(), "t187ap11_O.csv": _csv(BOARD, (day(0), "115/11", "9002", "乙", "董事本人", "B", "500", "0"))})
    p2, b2 = ci.get_profile("9002"), ci.get_board_holding("9002")
    assert (p2["industry"], p2["issued_shares"], p2["listed"], p2["market"]) == ("24", 2000.0, "20200102", "OTC")
    assert p2["source"] == b2.pop("source") == "公開資訊觀測站開放資料檔" and b2 == b
    assert "source" not in ci.get_profile("9001") and "source" not in ci.get_board_holding("9001")
    assert ci._cache["profile"]["retry_at"] is None and "t187ap03_O" not in bs._mem             # 不另外留一份在記憶體


def test_profile_and_board_backup_rejected(monkeypatch, net):
    _ci(monkeypatch)
    ci.get_board_holding("9002")
    for v in ci._cache.values():
        v["at"], v["retry_at"] = 0, None
    _ci(monkeypatch, (ci.TPEX_INFO_URL, ci.TPEX_BOARD_URL))
    net["body"].update({"t187ap03_O.csv": prof_o("半導體業"), "t187ap11_O.csv": _csv(BOARD, (day(0), "115/10", "9002", "乙", "董事本人", "B", "999", "0"))})
    p, b = ci.get_profile("9002"), ci.get_board_holding("9002")
    assert p["stale"] is True and p["industry"] == "24"                       # 產業別不是代碼：不採用，沿用上一份
    assert b["stale"] is True and b["shares"] == 500.0 and b["period"] == "2026-11"      # 備援期別比較舊：不覆蓋


# ── 小項 ──
def test_valuation_markets_are_cached_separately(monkeypatch):
    calls, down = [], {"OTC"}

    def rows(mk):
        calls.append(mk)
        return {} if mk in down else {("9001" if mk == "TSE" else "9002"): {"date": "2026-12-29", "pe": 10.0, "pb": 1.0, "yield": 1.0, "source": mk}}
    monkeypatch.setattr(op, "_valuation_map", rows)
    monkeypatch.setattr(op, "_VAL_CACHE", {})
    assert op.valuation("9001")["per"] == {"cur": 10.0} and op.valuation("9002") is None and calls == ["TSE", "OTC"]
    down.clear()
    op._VAL_CACHE["fail_OTC"]["at"] -= op._FAIL_TTL + 1                       # 只重抓失敗那個市場，不必等另一個的 30 分鐘
    assert op.valuation("9002")["per"] == {"cur": 10.0} and calls == ["TSE", "OTC", "OTC"]


DAYS = ("2026-12-18", "2026-12-21", "2026-12-22", "2026-12-23", "2026-12-24", "2026-12-28", "2026-12-29")      # 12/25 休市
hist = lambda ds: {d: {"9001": [1000 * (DAYS.index(d) + 1), 2000 * (DAYS.index(d) + 1), 0, 0]} for d in ds}


@pytest.mark.parametrize("skip,want", [((), (5, 10.0)), (("2026-12-23",), (5, 10.0)),            # 中間缺一天不影響頭尾相減
                                       (("2026-12-21",), None), (("2026-12-18", "2026-12-21"), (4, 8.0)),       # 缺基準日；剛開始累積
                                       (DAYS[1:6], None)])
def test_short_change_needs_the_exact_day(skip, want):
    s = mx.short_summary(hist([d for d in DAYS if d not in skip]), "9001", 100)
    assert (s.get("chg_days"), s.get("sbl_short_chg_lots")) == (want or (None, None))
    assert s["date"] == "2026-12-29" and s["sbl_short_lots"] == 14.0


def test_sources_are_registered():
    from crawler import registry, speed
    for u, want in ((tw.TAIFEX_FILE + tw.TAIFEX_NAMES["large"], ("taifex_large", "taifex_opendata")), (tw.TDCC_API, ("tdcc", "tdcc_api")),
                    (tw.MOPS_FILE + "t187ap41_O.csv", ("cal_agm", "mops_agm_csv"))):
        assert speed.classify(u) == want and registry.licence(want[1])["grade"] == "A"
    assert "tdcc" not in registry.CANDIDATES


# ── 12/30 複查補上 ──
def test_tdcc_backup_newer_but_much_smaller_is_not_used(monkeypatch, net):
    n = len(json.loads(raw("tdcc.json").decode("utf-8-sig")))
    store.set_meta("tdcc_last_good", {"date": "20261218", "map": {str(1000 + i): {"big": 1.0} for i in range(n)}})      # 檔案裡的檔數一定比列數少
    _tdcc(monkeypatch, R(b"", 503))
    net["body"][tw.TDCC_API] = raw("tdcc.json")
    assert ci.get_dispersion("1000")["date"] == "20261218"
    store.set_meta("tdcc_last_good", None)


def test_json_rows_never_drops_a_row_silently():
    assert [r["a"] for r in tw.json_rows(b'[{"a":"1"},{"a":"2"}]')] == ["1", "2"]
    for bad in (b'[{"a":"1"},{"a":"2"]', b'[{"a":"x{y"},{"a":"2"}]'):
        with pytest.raises(ValueError):
            list(tw.json_rows(bad))


@pytest.mark.parametrize("made", ["", "不明"])
def test_mops_file_without_a_readable_date_is_not_used(net, made):
    net["body"]["t187ap03_O.csv"] = _csv(PROF, (made, "9002", "乙公司", "乙", "24", "C", "2020/1/2", "20,000", "2,000"))
    assert tw.mops_table("t187ap03", "OTC") is None


def test_half_broken_primary_does_not_mix_with_backup(monkeypatch, net):
    _ci(monkeypatch)
    ok = ci._get_json
    monkeypatch.setattr(ci, "_get_json", lambda url, *a, **k: O11 + ["壞列"] if url == ci.TPEX_BOARD_URL else ok(url))
    net["body"]["t187ap11_O.csv"] = _csv(BOARD, (day(0), "115/11", "9002", "乙", "董事本人", "B2", "700", "0"))
    assert ci.get_board_holding("9002")["shares"] == 700.0                    # 只算備援那一份，不是 500＋700
