"""12/29：FRED 連續沒有回應就先停，不再十幾個數列一個接一個各等 12 秒（16:16～16:19 正式環境日誌）。"""
import pytest
import requests

from engine import client

U = "https://api.stlouisfed.org/fred/series/observations"


@pytest.fixture(autouse=True)
def _clean():
    client.reset()
    yield
    client.reset()


def _down(calls, exc=requests.ReadTimeout):
    def get(url, **k):
        calls.append(url)
        raise exc("Read timed out")
    return get


@pytest.mark.parametrize("exc", [requests.ReadTimeout, requests.ConnectTimeout, requests.ConnectionError])
def test_stops_after_three_then_probes_once(monkeypatch, exc):
    calls, t = [], [1000.0]
    monkeypatch.setattr(client.time, "monotonic", lambda: t[0])
    monkeypatch.setattr(requests, "get", _down(calls, exc))
    for _ in range(3):
        with pytest.raises(exc):
            client.get(U, params={"series_id": "X"}, timeout=12)
    for _ in range(10):
        with pytest.raises(client.Stopped) as e:
            client.get(U, params={"series_id": "X"}, timeout=12)
        assert e.value.kind == "down" and "api_key" not in str(e.value)
    assert len(calls) == 3
    t[0] += 181                                   # 時間到放行；再失敗一次就再停
    with pytest.raises(exc):
        client.get(U, timeout=12)
    with pytest.raises(client.Stopped):
        client.get(U, timeout=12)
    assert len(calls) == 4


def test_any_answer_resets_the_count(monkeypatch):
    ok = requests.Response()
    ok.status_code, ok._content = 500, b"{}"
    seq = [requests.ReadTimeout("x"), requests.ReadTimeout("x"), ok, requests.ReadTimeout("x"), requests.ReadTimeout("x"), ok]

    def get(url, **k):
        x = seq.pop(0)
        if isinstance(x, Exception):
            raise x
        return x
    monkeypatch.setattr(requests, "get", get)
    for _ in range(6):
        try:
            client.get(U, timeout=12)
        except requests.ReadTimeout:
            pass
    assert not seq


def test_other_hosts_are_not_paused(monkeypatch):
    """官方盤後資料不在名單內：逾時照樣每次都試。"""
    calls = []
    monkeypatch.setattr(requests, "get", _down(calls))
    for _ in range(6):
        with pytest.raises(requests.ReadTimeout):
            client.get("https://www.tpex.org.tw/openapi/v1/x", timeout=1)
    assert len(calls) == 6 and set(client.HOST_TRIP) == {"api.stlouisfed.org"}


def test_calendar_modules_share_the_pause(monkeypatch):
    """財經日曆先發現沒回應，另一個模組也不再送；訊息不含網址與金鑰。"""
    import calendar_macro as cm
    import econ_calendar as ec
    calls = []
    monkeypatch.setattr(requests, "get", _down(calls))
    monkeypatch.setattr(ec, "_fred_key", lambda: "k" * 32)
    assert [ec._fred_series_release(s) for s in ("A", "B", "C", "D", "E")] == [None] * 5
    assert len(calls) == 3
    with pytest.raises(cm.SourceError, match="暫停中"):
        cm._get(U, params={"api_key": "k" * 32})
    assert len(calls) == 3


def test_calendar_macro_failures_count(monkeypatch):
    import calendar_macro as cm
    calls = []
    monkeypatch.setattr(requests, "get", _down(calls))
    for _ in range(5):
        with pytest.raises(cm.SourceError):
            cm._get(U)
    assert len(calls) == 3


def test_pause_doubles_until_the_cap_and_recovers(monkeypatch):
    """12/30：一直沒恢復就停更久，最多 4 小時（12/31 由 1 小時改）；一有回應就恢復正常。"""
    calls, t = [], [1000.0]
    monkeypatch.setattr(client.time, "monotonic", lambda: t[0])
    monkeypatch.setattr(requests, "get", _down(calls))
    for _ in range(3):
        with pytest.raises(requests.ReadTimeout):
            client.get(U, timeout=12)
    waits = []
    for _ in range(9):
        t0, n = t[0], len(calls)
        while len(calls) == n:
            t[0] += 30
            with pytest.raises(requests.RequestException):
                client.get(U, timeout=12)
        waits.append(t[0] - t0)
    assert waits == [180, 360, 720, 1440, 2880, 5760, 11520, 14400, 14400]
    ok = requests.Response()
    ok.status_code, ok._content = 200, b"{}"
    monkeypatch.setattr(requests, "get", lambda url, **k: calls.append(url) or ok)
    t[0] += 14401
    n = len(calls)
    for _ in range(5):
        client.get(U, timeout=12)
    assert len(calls) == n + 5 and not client._down_round


def test_only_one_probe_goes_out_and_parallel_failures_count_once(monkeypatch):
    t = [1000.0]
    monkeypatch.setattr(client.time, "monotonic", lambda: t[0])
    for _ in range(8):                             # 同時送出的八個一起失敗：只停一輪的時間
        client.note(U, False)
    assert client._down_until["api.stlouisfed.org"] == 1180.0
    t[0] += 181
    sent = []

    def slow(url, **k):
        sent.append(url)
        for _ in range(4):                         # 第一個還沒有結果，其他請求先不送
            with pytest.raises(client.Stopped) as e:
                client.guarded(slow, U)
            assert e.value.kind == "down"
        raise requests.ReadTimeout("x")
    with pytest.raises(requests.ReadTimeout):
        client.guarded(slow, U)
    assert len(sent) == 1


def test_panel_shows_a_readable_reason(monkeypatch):
    """面板的失敗原因：站主與會員都看得懂，不會被外洩攔截換成「系統暫時無法取得資料」。"""
    import app
    import source_health as sh
    app.app.config["TESTING"] = True
    monkeypatch.setattr(sh, "_hosts", {})
    sh.record(U, False, 12052, None, "HTTPSConnectionPool(host='api.stlouisfed.org', port=443): Read timed out. (read timeout=12)")
    for owner in (True, False):
        monkeypatch.setattr(app, "_viewer_is_owner", lambda o=owner: o)
        with app.app.test_request_context("/api/source_health"):
            row = app.app.process_response(app.api_source_health()).get_json()["sources"][0]
        assert row["last_err"] == "讀取逾時（對方回應太慢，常見於限流）" and row["name"] == "聯準銀行 FRED 資料庫"
