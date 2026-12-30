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
