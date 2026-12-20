"""2026-12-20 工程審查 D05：AI 用量以 meta 整份「讀-改-寫」，新舊實例重疊時會互相覆蓋。

這裡用記憶體替身模擬另一個程序（另一台實例）在本程序「讀完、還沒寫回」之間寫入一筆：
舊版本程序寫回時把對方那筆蓋掉，總呼叫次數少算（修前：assert 1 == 2）。
修正後每次呼叫一筆事件＋資料庫原子寫入（INSERT … ON CONFLICT DO NOTHING），不再讀-改-寫 meta；
部署交接期舊版實例照舊寫 meta，新版把 meta（舊版歷史）與事件加總合併顯示，兩邊都算到。
（原 xfail 已拿掉；斷言改看合併後的總數，因為新版用量不再寫進 meta。完整的雙程序驗收見
 tests/test_d05_llm_usage_events_1220.py。）"""
import copy

import llm
from _llm_usage_fake_1220 import FakeUsageEvents


class _RacyStore(FakeUsageEvents):
    """read_meta 回傳當下內容後，立刻模擬「另一個程序」（舊版實例）以讀-改-寫加一次 gemini 呼叫；
    第一次寫事件時，再模擬另一個新版程序同時寫一筆事件。"""
    def __init__(self):
        self.m = {}
        self.race_once = True
        self.ev_race_once = True

    def read_meta(self, k):
        snap = ("ok", copy.deepcopy(self.m[k])) if k in self.m else ("missing", None)
        if self.race_once and k == "llm_usage":
            self.race_once = False
            other = copy.deepcopy(self.m.get(k) or {})
            llm._apply_usage(other, "2026-12-20", "gemini", {"calls": 1, "in": 1, "out": 1})
            self.m[k] = other                      # 另一台（舊版）實例先寫回
        return snap

    def insert_llm_usage_events(self, events):
        if self.ev_race_once:
            self.ev_race_once = False
            other = llm._new_usage_event(llm.datetime.now(llm.timezone.utc), "gemini", "g", 1, 1)
            super().insert_llm_usage_events([other])   # 另一個新版程序同時寫入
        return super().insert_llm_usage_events(events)

    def get_meta(self, k, d=None):
        return copy.deepcopy(self.m.get(k, d))

    def set_meta(self, k, v):
        self.m[k] = copy.deepcopy(v)
        return True


def test_d05_cross_process_overlap_loses_usage(monkeypatch):
    import state_store
    fs = _RacyStore()
    monkeypatch.setattr(state_store, "store", fs)
    monkeypatch.setattr(llm, "_pending_usage", {}, raising=False)
    llm._record_usage("gemini", "g", 1, 1)         # 本程序一筆＋舊版程序一筆＋另一新版程序一筆＝應為 3
    llm.usage()                                     # 第一次讀取時舊版程序插隊寫 meta（這次讀到的是插隊前的快照）
    assert fs.m["llm_usage"]["total"]["gemini"]["calls"] == 1    # 舊版實例寫的沒有被新版蓋掉
    assert len(fs.ev) == 2                                       # 兩個新版程序的事件都在
    u = llm.usage()
    assert u["total"]["gemini"]["calls"] == 3
    assert "unknown" not in u and llm.pending_usage_count() == 0
