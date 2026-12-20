"""2026-12-20 工程審查 D05（未修，僅保留重現）：AI 用量以 meta 整份「讀-改-寫」，新舊實例重疊時會互相覆蓋。

這裡用記憶體替身模擬另一個程序（另一台實例）在本程序「讀完、還沒寫回」之間寫入一筆：
本程序寫回時把對方那筆蓋掉，總呼叫次數少算。改成每次呼叫一筆事件＋資料庫原子寫入
（INSERT … ON CONFLICT DO NOTHING）後，這個測試應該通過，屆時拿掉 xfail。"""
import copy

import pytest

import llm


class _RacyStore:
    """read_meta 回傳當下內容後，立刻模擬「另一個程序」以同樣的讀-改-寫加一次 gemini 呼叫。"""
    def __init__(self):
        self.m = {}
        self.race_once = True

    def read_meta(self, k):
        snap = ("ok", copy.deepcopy(self.m[k])) if k in self.m else ("missing", None)
        if self.race_once and k == "llm_usage":
            self.race_once = False
            other = copy.deepcopy(self.m.get(k) or {})
            llm._apply_usage(other, "2026-12-20", "gemini", {"calls": 1, "in": 1, "out": 1})
            self.m[k] = other                      # 另一台實例先寫回
        return snap

    def get_meta(self, k, d=None):
        return copy.deepcopy(self.m.get(k, d))

    def set_meta(self, k, v):
        self.m[k] = copy.deepcopy(v)
        return True


@pytest.mark.xfail(strict=True, reason="D05 未處理：用量仍為整份讀改寫，跨程序會互相覆蓋")
def test_d05_cross_process_overlap_loses_usage(monkeypatch):
    import state_store
    fs = _RacyStore()
    monkeypatch.setattr(state_store, "store", fs)
    monkeypatch.setattr(llm, "_pending_usage", {}, raising=False)
    monkeypatch.setattr(llm, "_pending_last", None, raising=False)
    llm._record_usage("gemini", "g", 1, 1)         # 本程序一筆＋另一程序一筆＝應為 2
    assert fs.m["llm_usage"]["total"]["gemini"]["calls"] == 2
