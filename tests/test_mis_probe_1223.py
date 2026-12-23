"""2026-12-23 MIS 斷路器半開試探。

正式環境 12/18～12/23：盤中 MIS 只有約 4～5% 時間取得到資料；每次 5 分鐘冷卻結束，快照並行批次、熱報價、指數取點
同時各送一個請求，全部等滿 10 秒逾時才再跳閘。改成冷卻結束後只放一個試探請求：
1. 試探期間其他執行緒照斷路處理（不送）。
2. 試探失敗：只送一次（不重試）就重新冷卻。
3. 試探成功：解除斷路，其他執行緒恢復送出。
4. 試探者沒回報超過期限，別人可以接手；試探權一定會放掉。
"""
import threading
import time

import pytest
import requests

import realtime as rt


@pytest.fixture(autouse=True)
def _reset(monkeypatch):
    monkeypatch.setattr(rt, "_session", None)
    monkeypatch.setattr(rt.time, "sleep", lambda s: None)
    monkeypatch.setattr(rt, "_mis_throttle", lambda: None)
    monkeypatch.setattr(rt, "_mis_health", lambda *a, **k: None)
    for k in ("mis_consec_fail", "mis_breaker_until", "mis_last_trip_at", "mis_trips", "idx_consec_fail"):
        monkeypatch.setitem(rt._stats, k, rt._stats.get(k))
    rt._probe.update(tid=None, at=0.0)
    yield
    rt._probe.update(tid=None, at=0.0)
    rt._stats.update(mis_consec_fail=0, mis_breaker_until=None, idx_consec_fail=0)


def _half_open():
    """跳閘後冷卻已過（還沒有成功過）。"""
    rt._stats.update(mis_consec_fail=2, mis_breaker_until=time.time() - 1, mis_last_trip_at=time.time() - 301,
                     mis_trips=1)


class _TimeoutSess:
    def __init__(self):
        self.calls = 0

    def get(self, *a, **k):
        self.calls += 1
        raise requests.ReadTimeout("Read timed out. (read timeout=10.0)")


class _OkSess:
    def __init__(self):
        self.calls = 0

    def get(self, *a, **k):
        self.calls += 1

        class R:
            status_code = 200
            headers = {"Content-Type": "application/json"}
            text = ""

            def json(self_):
                return {"msgArray": [{"c": "2330", "ex": "tse", "z": "1000", "y": "990", "d": time.strftime("%Y%m%d"),
                                      "t": "10:00:00", "o": "995", "h": "1005", "l": "990", "v": "100", "n": "台積電"}]}
        return R()


def test_cooling_blocks_everyone():
    rt._stats.update(mis_consec_fail=2, mis_breaker_until=time.time() + 200, mis_last_trip_at=time.time())
    assert rt._mis_breaker_open()
    assert rt._probe["tid"] is None                      # 冷卻中不發試探權


def test_half_open_lets_only_one_thread_probe():
    _half_open()
    assert not rt._mis_breaker_open()                    # 這條執行緒拿到試探權
    assert not rt._mis_breaker_open()                    # 同一個流程再問一次仍可送
    other = []
    th = threading.Thread(target=lambda: other.append(rt._mis_breaker_open()))
    th.start(); th.join()
    assert other == [True]                               # 別的執行緒：照斷路處理
    rt._mis_probe_release()
    assert rt._probe["tid"] is None


def test_probe_failure_sends_once_and_recools(monkeypatch):
    _half_open()
    sess = _TimeoutSess()
    monkeypatch.setattr(rt, "_get_session", lambda: sess)
    assert rt._fetch_batch([f"tse_{1000 + i}.tw" for i in range(50)]) == {}
    assert sess.calls == 1                               # 試探不做第二次重試
    assert rt._mis_cooling()                             # 直接重新冷卻
    assert rt._probe["tid"] is None                      # 試探權已放掉


def test_probe_success_closes_breaker_for_everyone(monkeypatch):
    _half_open()
    sess = _OkSess()
    monkeypatch.setattr(rt, "_get_session", lambda: sess)
    out = rt._fetch_batch(["tse_2330.tw"])
    assert "2330" in out
    assert rt._stats["mis_breaker_until"] is None and rt._stats["mis_consec_fail"] == 0
    assert rt._probe["tid"] is None
    other = []
    th = threading.Thread(target=lambda: other.append(rt._mis_breaker_open()))
    th.start(); th.join()
    assert other == [False]                              # 其他執行緒恢復送出


def test_normal_failure_still_retries_once(monkeypatch):
    """沒有跳閘時（正常狀態）維持原本行為：一批失敗會重試一次。"""
    rt._stats.update(mis_consec_fail=0, mis_breaker_until=None)
    sess = _TimeoutSess()
    monkeypatch.setattr(rt, "_get_session", lambda: sess)
    rt._fetch_batch(["tse_2330.tw"])
    assert sess.calls == 2
    assert rt._stats["mis_consec_fail"] == 1 and not rt._mis_breaker_open()


def test_stale_probe_can_be_taken_over():
    _half_open()
    rt._probe.update(tid=-12345, at=time.time() - rt._PROBE_STALE - 1)   # 別的執行緒拿了很久沒回報
    assert not rt._mis_breaker_open()
    assert rt._mis_is_prober()
    rt._mis_probe_release()


def test_probe_not_sent_does_not_trip(monkeypatch):
    """期限已到、根本沒送出：不重新冷卻，只放掉試探權。"""
    _half_open()
    sess = _TimeoutSess()
    monkeypatch.setattr(rt, "_get_session", lambda: sess)
    rt._fetch_batch(["tse_2330.tw"], deadline=time.time() - 5)
    assert sess.calls == 0 and not rt._mis_cooling() and rt._probe["tid"] is None


def test_index_probe_failure_recools(monkeypatch):
    _half_open()
    rt._stats["idx_consec_fail"] = 0
    sess = _TimeoutSess()
    monkeypatch.setattr(rt, "_get_session", lambda: sess)
    rt.fetch_indices(fallback=False)
    assert sess.calls == 1                               # 指數試探也只送一次
    assert rt._mis_cooling() and rt._probe["tid"] is None
