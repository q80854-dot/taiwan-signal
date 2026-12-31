"""12/30 固定斷線測試（一）：總經、財經日曆、ETF 官方資料的每一個來源 × 四種斷法。
要求：上一份的內容與取得時間都不變、留下失敗原因，重啟後從資料庫讀回來仍是同一份。新增來源會自動納入。"""
import time

import pytest
import requests
import requests.adapters as ra

import calendar_store as cs
import etf_official as eo
import macro_official as mo
from state_store import store

HTML = b"<!DOCTYPE html><html><title>Attention Required</title><body>captcha</body></html>"
MODES = {"timeout": None, "503": (503, b"Service Unavailable"), "empty": (200, b"[]"), "blank": (200, b""), "html": (200, HTML)}
OWN = {"conf", "news", "revenue", "holidays"}      # 由本站資料庫或上層函式整理，不直接連外（休市表另在 test_outage_core_1230 測）
KEEP = ("rows", "series", "extra", "at", "period")
OLD = 1790000000                                   # 上一份的取得時間


@pytest.fixture
def down(monkeypatch):
    def use(mode):
        def send(self, request, **k):
            if mode == "timeout":
                raise requests.exceptions.ReadTimeout("read timed out")
            r = requests.Response()
            r.status_code, r._content = MODES[mode]
            r._content_consumed, r.url, r.request = True, request.url, request
            r.headers["Content-Type"] = "text/html"
            return r
        monkeypatch.setattr(ra.HTTPAdapter, "send", send)
    monkeypatch.setattr(time, "sleep", lambda s: None)
    monkeypatch.setenv("FRED_API_KEY", "test")
    monkeypatch.setenv("BLS_API_KEY", "test")
    from engine import client
    client.reset()
    import calendar_macro
    store.set_meta(mo._BLS_DAY, None)              # 「今天送過了」的登記：清掉才會真的去抓
    monkeypatch.setattr(calendar_macro, "_quota", lambda *a, **k: True)
    import econ_calendar
    econ_calendar._cache.clear()                   # 前面的測試留在記憶體的美國總經資料：不清掉就不會真的去抓
    for m in (cs, eo, mo):
        m._reset_for_test()
    yield use
    econ_calendar._cache.clear()
    store.set_meta(mo._BLS_DAY, None)
    client.reset()
    for m in (cs, eo, mo):
        m._reset_for_test()


def _cal():
    from calendar_sources import SOURCES
    return [s for s, m in SOURCES.items() if m.get("fetch") and s not in OWN]


def _persist(s):
    from calendar_sources import SOURCES
    return (SOURCES.get(s) or {}).get("persist", True)


FRAMES = {"calendar": (cs, cs.META, _cal, lambda: cs.load(True)), "etf": (eo, eo._META, lambda: list(eo.SOURCES), lambda: eo._load(True)),
          "macro": (mo, mo._META, lambda: list(mo.SOURCES), lambda: mo._load(True))}


@pytest.mark.parametrize("mode", list(MODES))
@pytest.mark.parametrize("frame", list(FRAMES))
def test_every_source_keeps_its_last_copy(down, monkeypatch, frame, mode):
    m, meta, names, load = FRAMES[frame]
    seed = {}
    for s in names():
        seed[s] = {"at": OLD, "t": OLD, "err": None, "fails": 0, "n": 1, "period": "2026-11", "rows": [{"date": "2026-11-05", "k": "x", "code": "0050", "p": "2026-10"}],
                   "series": {k: [["2026-11", 1.0]] for k in ("a", "nav")}}
        if frame == "macro":
            seed[s]["series"] = {k: [["2026-11-05", 1.0]] for k, v in mo.SERIES.items() if v[3] == s}
        if s == "us_fred_more":                          # 只有原始機關給的數列會存進資料庫（FRED 的條款限制儲存）
            seed[s]["extra"] = {"via": {"a": "機關", "nav": "機關"}, "log": {}}
        store.set_meta(meta + s, seed[s])
    try:
        down(mode)
        out = m.refresh(only=names()) if frame != "macro" else m.refresh()
        bad = [(s, "沒有真的去抓") for s in names() if out.get(s) in (None, "skip")]
        for when in ("剛斷線", "重啟後"):
            if when == "重啟後":
                m._reset_for_test()
                assert load()
            for s in names():
                now = m._mem.get(s) or {}
                if out.get(s) == "ok" or any(now.get(k) != seed[s].get(k) for k in KEEP):
                    bad.append((when, s, out.get(s), {k: str(now.get(k))[:80] for k in KEEP if now.get(k) != seed[s].get(k)}))
                elif not now.get("err") and (when == "剛斷線" or _persist(s)):
                    bad.append((when, s, out.get(s), "沒有留下失敗原因"))
        assert not bad, "\n".join(map(str, bad))
    finally:
        for s in names():
            store.set_meta(meta + s, None)
