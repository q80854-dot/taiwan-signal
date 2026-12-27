"""2026-12-05 抓資料第二批（Codex 稽核，代理查證屬實、純顯示或錯誤處理）：
#6 期交所選擇權／P/C／大額交易人不被空值蓋掉資料庫上一份；#14 處置／注意股失敗時沿用資料庫上一份（3 天內、標日期）；
#15 集保失敗真的退避、成功週表持久化；#3 品種清單快取原子寫入、壞檔不拋錯。"""
import json
import os
import time

import pytest


class _Store:
    def __init__(self):
        self.m = {}

    def get_meta(self, k, default=None):
        return self.m.get(k, default)

    def set_meta(self, k, v):
        self.m[k] = json.loads(json.dumps(v))


def test_taifex_last_keeps_previous_legs_when_missing():
    import taifex
    st = _Store()
    st.m["taifex_last"] = {"rv": 2, "futures": {"v": 2, "date": "2026-12-03", "items": {"外資": {"equiv_net_oi": 1}}},
                           "options": {"x": 1}, "options_date": "2026-12-03", "pcr": [{"date": "2026-12-03", "oi_ratio": 1.1}],
                           "large": {"y": 2}}
    data = {"futures": {"v": 2, "date": "2026-12-04", "items": {"外資": {"equiv_net_oi": 2}}}, "options": None, "pcr": [], "large": None}
    assert taifex.update_hist(st, data) == "2026-12-04"
    last = st.m["taifex_last"]
    assert last["futures"]["date"] == "2026-12-04"
    assert last["options"] == {"x": 1} and last["options_date"] == "2026-12-03"
    assert last["pcr"][0]["oi_ratio"] == 1.1 and last["large"] == {"y": 2}
    # 這次有拿到就用新的
    data2 = dict(data, options={"x": 9}, options_date="2026-12-04")
    taifex.update_hist(st, data2)
    assert st.m["taifex_last"]["options"] == {"x": 9} and st.m["taifex_last"]["options_date"] == "2026-12-04"


def test_listed_watch_falls_back_to_last_good(monkeypatch):
    import calendar_events as ce
    import state_store
    st = _Store()
    monkeypatch.setattr(state_store, "store", st)
    ce._cache.clear()
    good = {"stat": "OK", "fields": ["證券代號", "證券名稱", "處置起迄時間", "處置條件"], "data": [["2330", "台積電", "115/12/01～115/12/12", "連續"]]}

    class _R:
        def __init__(self, j): self._j = j
        def json(self): return self._j
    monkeypatch.setattr(ce.requests, "get", lambda url, **k: _R(good if "punish" in url else {"stat": "OK", "fields": [], "data": []}))
    import market_extras
    monkeypatch.setattr(market_extras, "get_flags", lambda: {})
    r = ce.get_listed_watch()
    assert r["disposal"][0]["code"] == "2330" and not r.get("stale")
    ce._cache.clear()

    def boom(url, **k):
        raise TimeoutError("timeout")
    monkeypatch.setattr(ce.requests, "get", boom)
    r = ce.get_listed_watch()
    assert r["disposal"][0]["code"] == "2330" and r["disposal"][0]["stale_as_of"]
    assert any(x.startswith("disposal:") for x in r["stale"]) and r["errors"]
    ce._cache.clear()
    # 格式怪的回應（代號不是數字）不覆蓋上一份好的名單
    bad = {"stat": "OK", "fields": ["證券代號", "證券名稱"], "data": [["<b>x", "?"]]}
    monkeypatch.setattr(ce.requests, "get", lambda url, **k: _R(bad if "punish" in url else {"stat": "OK", "fields": [], "data": []}))
    r = ce.get_listed_watch()
    assert st.m["listed_watch_last_good:disposal"]["items"][0]["code"] == "2330"
    assert all(x["code"] == "2330" for x in r["disposal"]) and r["disposal"][0]["stale_as_of"]   # 怪資料不上畫面，改用前次
    assert any("來源格式不符" in e for e in r["errors"])
    ce._cache.clear()
    # 欄位、資料都空的回應也不覆蓋
    monkeypatch.setattr(ce.requests, "get", lambda url, **k: _R({"stat": "OK", "fields": [], "data": []}))
    ce.get_listed_watch()
    assert st.m["listed_watch_last_good:disposal"]["items"][0]["code"] == "2330"
    ce._cache.clear()


def test_listed_watch_does_not_touch_shared_twse_backoff():
    """Codex 審查 P1：日曆的處置股抓取不可共用 twse_http 的退避狀態（會影響掃描抓排除名單）。"""
    import inspect
    import calendar_events as ce
    src = inspect.getsource(ce.get_listed_watch)
    assert "twse_http" not in src and "requests.get(url, headers=HEADERS, timeout=15)" in src


def test_company_info_failure_backoff_holds(monkeypatch):
    import company_info as ci
    calls = []

    def fail():
        calls.append(1)
        raise RuntimeError("down")
    monkeypatch.setitem(ci._cache, "tdcc", {"at": 0, "data": {"date": None, "map": {"2330": {"big": 1}}}})
    ci._cache.pop("zz_test", None)
    monkeypatch.setitem(ci._cache, "zz_test", {"at": 0, "data": {"a": {"v": 1}}})
    ci._cached("zz_test", fail)
    ci._cached("zz_test", fail)
    assert len(calls) == 1                            # 2 分鐘內不再重打
    assert ci._cache["zz_test"]["retry_at"] > time.time()
    ci._cache.pop("zz_test", None)


def test_tdcc_cold_start_uses_db_last_good(monkeypatch):
    import company_info as ci
    import state_store
    st = _Store()
    st.m["tdcc_last_good"] = {"date": "20261128", "map": {"2330": {"big": 80.0, "small": 5.0, "k1000": 70.0, "holders": 1}}}
    monkeypatch.setattr(state_store, "store", st)
    monkeypatch.setattr(ci, "_build_dispersion_map", lambda: (_ for _ in ()).throw(RuntimeError("TDCC down")))
    monkeypatch.delitem(ci._cache, "tdcc", raising=False)
    d = ci.get_dispersion("2330")
    assert d and d["date"] == "20261128" and d["big_pct"] == 80.0 and d["stale"] is True
    # 資料庫備份不當成功快取：2 分鐘後重試
    assert ci._cache["tdcc"]["retry_at"] and ci._cache["tdcc"]["retry_at"] - time.time() <= 121
    # 成功時寫入資料庫
    monkeypatch.setattr(ci, "_build_dispersion_map", lambda: {"date": "20261205", "map": {"2330": {"big": 81.0}}})
    ci._cache.pop("tdcc", None)
    assert ci.get_dispersion("2330")["stale"] is False
    assert st.m["tdcc_last_good"]["date"] == "20261205"
    ci._cache.pop("tdcc", None)


def test_raw_universe_write_is_atomic_and_corrupt_file_not_fatal(tmp_path, monkeypatch):
    import stock_universe as su
    p = tmp_path / "raw.json"
    monkeypatch.setattr(su, "RAW_CACHE_PATH", str(p))
    su._write_raw_to_disk({"stocks": [{"code": "2330"}]})
    assert json.loads(p.read_text(encoding="utf-8"))["stocks"][0]["code"] == "2330"
    assert not os.path.exists(str(p) + ".tmp")
    p.write_text('{"stocks": [{"code": "23', encoding="utf-8")       # 寫到一半的壞檔
    assert su._read_raw_from_disk() is None
    p.write_text('{"stocks": ["2330"]}', encoding="utf-8")          # 結構不對
    assert su._read_raw_from_disk() is None
    p.write_text('{"stocks": [{}], "sector_map": {}, "fetched_at": 9e12}', encoding="utf-8")   # 掃描必用欄位缺
    assert su._read_raw_from_disk() is None
    ok = {"stocks": [{"code": "2330", "close": 1.0, "volume_lots": 1, "is_etf": False}], "sector_map": {}}
    p.write_text(json.dumps(ok), encoding="utf-8")
    assert su._read_raw_from_disk() == ok
    assert [x.name for x in tmp_path.iterdir()] == ["raw.json"]      # 沒有殘留暫存檔


def test_taifex_db_readback_marks_carried_legs_stale(monkeypatch):
    """Codex 審查：記憶體空＋期貨抓不到時從資料庫補，選擇權等沿用的項目也要標「沿用前次」；這次有拿到的用新的。"""
    import taifex
    st = _Store()
    st.m["taifex_last"] = {"rv": 2, "futures": {"v": 2, "date": "2026-12-03", "items": {"外資及陸資": {"equiv_net_oi": 1}}},
                           "options": {"x": 1}, "options_date": "2026-12-03", "pcr": [{"date": "2026-12-03", "oi_ratio": 1.1}],
                           "large": None}
    monkeypatch.setitem(taifex._cache, "v", {"futures": {}, "pcr": [], "options": None, "large": None, "errors": ["x"]})
    monkeypatch.setattr(taifex, "get_taifex", lambda *a, **k: {"futures": {}, "pcr": [{"date": "2026-12-04", "oi_ratio": 0.9}], "errors": ["x"]})
    out = taifex.summary(st)
    assert out["date"] == "2026-12-03" and out["options"] == {"x": 1} and out["pcr"]["oi_ratio"] == 0.9
    assert out["stale"] == ["futures", "options"]
    # 記憶體已沿用的項目（標了 stale），從資料庫補期貨時不能把標記洗掉
    monkeypatch.setattr(taifex, "get_taifex", lambda *a, **k: {"futures": {}, "options": {"x": 5}, "stale": ["options"], "errors": ["x"]})
    out = taifex.summary(st)
    assert out["options"] == {"x": 5} and set(out["stale"]) == {"futures", "options", "pcr"}


def test_tdcc_truncated_rows_not_shown_as_zero(monkeypatch):
    import company_info as ci
    csv_text = ("資料日期,證券代號,持股分級,人數,股數,占集保庫存數比例%\n"
                "20261204,9999,17,1234,100000,100.00\n"
                "20261204,2330,1,100,10,1.50\n20261204,2330,12,5,10,2.00\n20261204,2330,15,9,10,70.00\n20261204,2330,17,999,10,100.00\n")

    class _R:
        ok = True
        content = csv_text.encode("utf-8")
    monkeypatch.setattr(ci.requests, "get", lambda *a, **k: _R())
    m = ci._build_dispersion_map()["map"]
    assert m["9999"]["big"] is None and m["9999"]["small"] is None and m["9999"]["k1000"] is None
    assert m["2330"]["big"] is None and m["2330"]["small"] is None        # 級距沒到齊（只有 1、12、15）也不算
    full = "".join(f"20261204,2317,{i},1,1,{p}\n" for i, p in zip(range(1, 18), [1, 2, 3, 4, 5, 5, 5, 5, 5, 5, 5, 10, 10, 10, 25, 0, 100]))
    _R.content = (csv_text + full).encode("utf-8")
    m = ci._build_dispersion_map()["map"]
    assert m["2317"]["big"] == 55.0 and m["2317"]["k1000"] == 25.0 and m["2317"]["small"] == 6.0


def test_tdcc_warm_cache_failure_reports_stale(monkeypatch):
    import company_info as ci
    monkeypatch.setitem(ci._cache, "tdcc", {"at": 0, "data": {"date": "20261128", "map": {"2330": {"big": 80.0}}}})
    monkeypatch.setattr(ci, "_build_dispersion_map", lambda: (_ for _ in ()).throw(RuntimeError("down")))
    d = ci.get_dispersion("2330")
    assert d["big_pct"] == 80.0 and d["stale"] is True
    ci._cache.pop("tdcc", None)


def test_watch_card_per_key_status():
    s = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "templates", "dashboard.html"), encoding="utf-8").read()
    assert "處置 ${wEk('disposal')?'—':wn} · 注意 ${wEk('attention')?'—':an}" in s
    assert "wErr=wEk('disposal')&&wEk('attention')&&!wn&&!an" in s
    assert "(wOtc?'（上櫃暫時讀不到）':'')" in s
    assert "(wSt?`（上市沿用 ${v5E(wSt)} 名單）`:'')" in s                   # 財經日曆的處置／注意卡標沿用日期
    assert "(DP.stale?'（沿用前次資料）':'')" in s and "(dp.stale?'（沿用前次）':'')" in s
    assert "${dp.big_pct!=null&&dp.small_pct!=null?" in s                  # 散戶缺值不畫分布條
    assert "(x.stale_as_of?'（沿用 '" in s                                  # 個股頁近期事件也標沿用
