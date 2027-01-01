"""12/24 穩定度（站主：「先把穩定度做好」）。
依據：Render 日誌 12/24 17:48 站主開策略學習頁，/api/learning、score_calibration、factor_ic 同時各自讀整張
shadow_signals，常駐記憶體 384→1511 MB，之後停在約 1.27 GB（≥60% 告警）；櫃買中心主機晚間讀取逾時、被重置連線，
重大訊息（上櫃）連兩輪失敗告警。"""
import threading
import time

import pytest
import requests


# ── 策略學習：同時呼叫只讀一份、過期放掉、不留原始 JSON ──
def test_concurrent_rows_load_once_and_share(monkeypatch):
    import learning
    calls = []

    def slow_load():
        calls.append(1)
        time.sleep(0.3)
        return [{"kind": "candidate", "f": {}}]

    monkeypatch.setattr(learning, "_load", slow_load)
    monkeypatch.setattr(learning, "_ROWS_TTL", 30.0)
    got = []
    ts = [threading.Thread(target=lambda: got.append(learning._rows())) for _ in range(4)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len(calls) == 1, "四個同時呼叫只能讀一次資料庫"
    assert len(got) == 4 and all(g is got[0] for g in got), "要共用同一批列，不各自留一份"


def test_rows_cache_expires_and_is_dropped(monkeypatch):
    import learning
    n = [0]

    def load():
        n[0] += 1
        return [{"kind": "candidate", "f": {}}]

    monkeypatch.setattr(learning, "_load", load)
    monkeypatch.setattr(learning, "_ROWS_TTL", 0.05)
    learning._rows()
    time.sleep(0.1)
    learning._drop_rows()
    assert "all" not in learning._rows_cache, "過期後要放掉，不讓整份列一直佔著記憶體"
    learning._rows()
    assert n[0] == 2


def test_load_parses_features_and_drops_raw_json(monkeypatch):
    import learning
    import shadow
    # 12/26 階段 1：改由 shadow.iter_rows 分批讀
    monkeypatch.setattr(shadow, "iter_rows", lambda *a, **k: iter(
        [{"kind": "candidate", "features": '{"mom20": 1.5}'}, {"kind": "rejected", "features": "壞掉"}]))
    rs = learning._load()
    assert rs[0]["f"] == {"mom20": 1.5} and "features" not in rs[0]
    assert rs[1]["f"] == {} and "features" not in rs[1], "解析失敗照舊給空 dict"


def test_learning_module_never_reads_raw_features_after_load():
    import pathlib
    src = pathlib.Path(__file__).resolve().parents[1].joinpath("learning.py").read_text(encoding="utf-8")
    body = src.split("def _rows():", 1)[1]
    assert '"features"' not in body and "'features'" not in body, "_load 已丟掉原始 features，後面只能讀 r['f']"


# ── 記憶體歸還 ──
def test_trim_is_safe_and_rate_limited(monkeypatch):
    import mem_watch
    mem_watch._trim["last"] = 0.0
    r1 = mem_watch.trim()
    assert r1 is None or isinstance(r1, float)
    assert mem_watch.trim() is None, "60 秒內不重複呼叫"


def test_big_delta_triggers_trim(monkeypatch):
    import mem_watch
    hit = []
    monkeypatch.setattr(mem_watch, "trim", lambda force=False: hit.append(1))
    mem_watch._record("request", "/api/learning", 300.0, 300.0 + mem_watch.TRIM_MB, 5.0)
    time.sleep(0.1)
    assert hit, "單一請求增量 ≥ TRIM_MB 要請 glibc 歸還記憶體"
    hit.clear()
    mem_watch._record("request", "/x", 300.0, 330.0, 1.0)
    time.sleep(0.1)
    assert not hit


# ── 櫃買中心：連線錯誤再試一次 ──
class _Resp:
    status_code = 200

    def json(self):
        return []


def test_material_news_retries_once_on_connection_error(monkeypatch):
    import material_news as mn
    seq = [requests.ConnectionError("Connection reset by peer"), _Resp()]

    def fake_get(url, headers=None, timeout=None, **k):
        if url != mn.TPEX_URL:          # requests.get 是全程序共用，別的測試留下的背景執行緒不能拿走這裡的回應
            raise requests.ConnectionError("other")
        v = seq.pop(0)
        if isinstance(v, Exception):
            raise v
        return v

    monkeypatch.setattr(mn.requests, "get", fake_get)
    monkeypatch.setattr(mn, "RETRY_WAIT", 0.0)
    rows, ok = mn._fetch_official("上櫃")      # 只看主要來源的重試；空清單改問備援在 test_bk_news_1230.py
    assert ok and rows == [] and not seq


def test_material_news_two_failures_still_fail(monkeypatch):
    import material_news as mn
    n = [0]

    def fake_get(url, headers=None, timeout=None):
        n[0] += url == mn.TPEX_URL      # requests.get 是全程序共用，別的測試留下的背景執行緒抓其他網址不能算進來
        raise requests.ReadTimeout("Read timed out")

    monkeypatch.setattr(mn.requests, "get", fake_get)
    monkeypatch.setattr(mn, "RETRY_WAIT", 0.0)
    rows, ok = mn.fetch_feed("上櫃")
    assert not ok and rows == [] and n[0] == 2, "兩次都失敗照舊算失敗，不補資料"


def test_material_news_http_error_not_retried(monkeypatch):
    import material_news as mn
    n = [0]

    class _Bad:
        status_code = 503

    def fake_get(url, headers=None, timeout=None):
        n[0] += url == mn.TPEX_URL      # requests.get 是全程序共用，別的測試留下的背景執行緒抓其他網址不能算進來
        return _Bad()

    monkeypatch.setattr(mn.requests, "get", fake_get)
    rows, ok = mn.fetch_feed("上櫃")
    assert not ok and n[0] == 1


def test_market_extras_retries_tpex_only(monkeypatch):
    import market_extras as me
    from engine import client          # 12/27：OpenAPI 改走共用抓取入口
    calls = []

    def fake_get(url, headers=None, timeout=None):
        calls.append(url)
        if len(calls) == 1:
            raise requests.ReadTimeout("Read timed out")
        return _Resp()

    monkeypatch.setattr(client, "get", fake_get)
    monkeypatch.setattr(me, "TPEX_RETRY_WAIT", 0.0)
    assert me._get(me.TPEX + "tpex_disposal_information") == []
    assert len(calls) == 2
    calls.clear()

    def always_fail(url, headers=None, timeout=None):
        calls.append(url)
        raise requests.ReadTimeout("x")

    monkeypatch.setattr(client, "get", always_fail)
    with pytest.raises(requests.Timeout):
        me._get("https://openapi.twse.com.tw/v1/SBL/TWT96U")
    assert len(calls) == 1, "非櫃買網址照舊（證交所有自己的備用主機機制）"
