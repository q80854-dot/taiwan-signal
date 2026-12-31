"""外資持股比率重抓風暴修正（2026-11-12 系統檢查以線上日誌確認）。

線上證據：freshness 每約 2 分鐘記一次「資料新鮮度補抓：['foreign_holding']」，且
從未出現任何失敗原因——_build_foreign_holding_map 對 HTTP 非 200／stat 非 OK／無資料
一律 continue 不留紀錄，一次最多打 8 個證交所請求；/api/freshness 只要有人開網頁、
有資料落後就每分鐘觸發補抓。來源永遠抓不到 → 一小時數百次請求。
"""
import company_info as ci
import freshness


class _Resp:
    def __init__(self, status=200, payload=None, bad_json=False):
        self.status_code = status
        self.ok = 200 <= status < 300
        self._p = payload
        self._bad = bad_json

    def json(self):
        if self._bad:
            raise ValueError("not json")
        return self._p


import pytest


@pytest.fixture(autouse=True)
def _no_finmind_fallback(monkeypatch):
    """本檔測的是證交所 MI_QFIIS 端點的重試行為與請求次數；2026-12-01 起端點連不上會改問 FinMind
    （見 test_twse_www_fallback_1201.py），這裡把備援固定為「沒有資料」，避免它的請求算進次數。"""
    monkeypatch.setattr(ci, "_foreign_holding_from_finmind", lambda now: {})
    import twse_http                              # 本檔也不測備用主機（見 test_twse_www_fallback_1201.py）
    monkeypatch.setattr(twse_http, "alt_url", lambda url: None)
    import data_fetcher                          # 休市表另外抓，不算進次數（單獨跑時還沒有人抓過）
    monkeypatch.setattr(data_fetcher, "_fetch_official_holiday_set", lambda *a, **k: set())


_OK = {"stat": "OK", "date": "20261111",
       "fields": ["證券代號", "證券名稱", "全體外資及陸資持股比率", "全體外資及陸資投資上限比率"],
       "data": [["2330", "台積電", "72.10", "100.00"], ["2317", "鴻海", "40.50", "100.00"]]}


def test_both_endpoints_broken_stops_after_two_requests_and_logs_reason(monkeypatch, caplog):
    calls = []
    monkeypatch.setattr(ci.requests, "get", lambda url, **k: calls.append(url) or _Resp(404))
    with caplog.at_level("WARNING"):
        m = ci._build_twse_foreign_map()
    assert m == {}                                       # 取不到 → 空，不以推估值替代
    assert len([u for u in calls if "MI_QFIIS" in u]) == 2                               # 兩端點皆失效即停，不再往前打 8 天
    assert "HTTP 404" in caplog.text and "MI_QFIIS" in caplog.text   # 失敗原因留紀錄


def test_current_rwd_endpoint_tried_first_and_walks_back_on_no_data(monkeypatch):
    calls = []

    def fake(url, **k):
        calls.append(url)
        if "/rwd/" in url and len(calls) == 1:
            return _Resp(200, {"stat": "很抱歉，沒有符合條件的資料!"})   # 今日尚未公布
        if "/rwd/" in url:
            return _Resp(200, _OK)
        return _Resp(200, {"stat": "很抱歉，沒有符合條件的資料!"})
    monkeypatch.setattr(ci.requests, "get", fake)
    m = ci._build_twse_foreign_map()
    assert "/rwd/" in calls[0]                           # 現行端點優先
    assert m["2330"]["ratio"] == 72.10 and m["2330"]["date"] == "20261111"


def test_legacy_endpoint_used_when_rwd_broken(monkeypatch):
    monkeypatch.setattr(ci.requests, "get",
                        lambda url, **k: _Resp(500) if "/rwd/" in url else _Resp(200, _OK))
    m = ci._build_twse_foreign_map()
    assert m["2317"]["ratio"] == 40.50                   # 舊端點備援仍可用


def test_non_json_response_marks_endpoint_broken(monkeypatch):
    calls = []
    monkeypatch.setattr(ci.requests, "get", lambda url, **k: calls.append(url) or _Resp(200, bad_json=True))
    assert ci._build_twse_foreign_map() == {}
    assert len(calls) == 2


def test_freshness_cooldown_prevents_hammering(monkeypatch):
    freshness._last_try.clear()
    monkeypatch.setattr(freshness, "status",
                        lambda now=None: {"items": [{"key": "foreign_holding", "status": "late"}]})
    tries = []
    monkeypatch.setattr(ci, "get_foreign_holding", lambda code: tries.append(code) or None)
    import protect
    monkeypatch.setattr(protect, "clear_cache", lambda: None)
    freshness.job_poll()
    freshness.job_poll()
    freshness.job_poll()
    assert tries == ["2330"]                             # 冷卻期內只重抓一次，不再每分鐘重打

    freshness._last_try["foreign_holding"] -= freshness._RETRY_COOLDOWN_SEC + 1
    freshness.job_poll()
    assert len(tries) == 2                               # 冷卻過後才再試


# ── tables[*].fields/data 格式相容（#205 推定；線上日誌後更正：實際根因為 selectType，見下方） ──
_NEW_FMT = {"stat": "OK", "date": "20261111",
            "tables": [{"title": "外資及陸資投資持股統計",
                        "fields": ["證券代號", "證券名稱", "全體外資及陸資持股比率", "全體外資及陸資投資上限比率"],
                        "data": [["2330", "台積電", "72.10", "100.00"], ["2454", "聯發科", "55.20", "100.00"]]}]}


def test_new_tables_format_is_parsed(monkeypatch):
    calls = []

    def fake(url, **k):
        calls.append(url)
        if len(calls) <= 2:
            return _Resp(200, {"stat": "查詢日期大於可查詢最大日期，請重新查詢!"})   # 今日尚未公布
        return _Resp(200, _NEW_FMT)
    monkeypatch.setattr(ci.requests, "get", fake)
    m = ci._build_twse_foreign_map()
    assert m["2330"]["ratio"] == 72.10 and m["2454"]["ratio"] == 55.20      # 新格式能解析
    assert m["2330"]["date"] == "20261111"


def test_stat_ok_without_any_table_logs_response_shape(monkeypatch, caplog):
    monkeypatch.setattr(ci.requests, "get",
                        lambda url, **k: _Resp(200, {"stat": "OK", "date": "20261111", "title": "x", "notes": []}))
    with caplog.at_level("WARNING"):
        assert ci._build_twse_foreign_map() == {}
    assert "stat=OK 但無資料列" in caplog.text
    assert "'notes'" in caplog.text and "'title'" in caplog.text            # 頂層欄位名稱可見


def test_old_top_level_format_still_parsed(monkeypatch):
    monkeypatch.setattr(ci.requests, "get", lambda url, **k: _Resp(200, _OK))
    assert ci._build_twse_foreign_map()["2317"]["ratio"] == 40.50        # 舊格式相容


# ── #205 上線後線上日誌（2026-11-12 05:13Z）的真實回應：頂層欄位
# ['data','date','fields','notes','selectType','stat','title','total']，stat=OK、data 為空，
# 兩端點、11-09～11-11 皆同 → selectType=ALL 查不到資料，屬查詢參數問題。 ──
_EMPTY_REAL = {"stat": "OK", "date": "20261111", "title": "115年11月11日 外資及陸資投資持股統計",
               "fields": _OK["fields"], "data": [], "notes": [], "selectType": "ALL", "total": 0}


def test_empty_data_with_all_falls_back_to_other_select_type(monkeypatch):
    calls = []

    def fake(url, **k):
        calls.append(url)
        if "20261112" in url:
            return _Resp(200, {"stat": "查詢日期大於可查詢最大日期，請重新查詢!"})
        if "selectType=ALLBUT0999" in url:
            return _Resp(200, dict(_OK, selectType="ALLBUT0999", total=2))
        return _Resp(200, _EMPTY_REAL)
    import datetime as _d
    class _FixedDT(_d.datetime):
        @classmethod
        def now(cls, tz=None):
            return _d.datetime(2026, 11, 12, 5, 0, tzinfo=_d.timezone.utc)
    monkeypatch.setattr(_d, "datetime", _FixedDT)
    monkeypatch.setattr(ci.requests, "get", fake)
    m = ci._build_twse_foreign_map()
    assert m["2330"]["ratio"] == 72.10                       # 換分類代碼後取得真實資料
    assert any("selectType=ALLBUT0999" in u for u in calls)


def test_all_select_types_empty_stops_early_and_logs_total(monkeypatch, caplog):
    calls = []

    def fake(url, **k):
        calls.append(url)
        if "20261112" in url:
            return _Resp(200, {"stat": "查詢日期大於可查詢最大日期，請重新查詢!"})
        return _Resp(200, _EMPTY_REAL)
    import datetime as _d
    class _FixedDT(_d.datetime):
        @classmethod
        def now(cls, tz=None):
            return _d.datetime(2026, 11, 12, 5, 0, tzinfo=_d.timezone.utc)
    monkeypatch.setattr(_d, "datetime", _FixedDT)
    monkeypatch.setattr(ci.requests, "get", fake)
    with caplog.at_level("WARNING"):
        assert ci._build_twse_foreign_map() == {}         # 仍空 → 回空，不以推估值替代
    # 今日未公布 1 次 + 11-11 現行端點兩種分類各 1 次；不再重打舊端點、不再往前 8 天
    assert len(calls) == 3
    assert "total=0" in caplog.text and "外資及陸資投資持股統計" in caplog.text
