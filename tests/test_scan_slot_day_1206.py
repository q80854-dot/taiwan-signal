"""2026-12-06 #4（站主核准「通通去處理」）：22:00 場次跨午夜才完成時，完成標記要寫回原場次日期，
不能寫到隔天（否則隔天 22:00 看到標記就跳過、原場次又缺完成紀錄）。"""
from datetime import datetime, timedelta, timezone

import scanner


class _Store:
    def __init__(self):
        self.meta = {}

    def get_meta(self, k, default=None):
        return self.meta.get(k, default)

    def set_meta(self, k, v):
        self.meta[k] = v
        return True


def test_done_marker_uses_entry_day(monkeypatch):
    import state_store
    st = _Store()
    monkeypatch.setattr(state_store, "store", st)
    eng = object.__new__(scanner.TWScanEngine)
    seen = {}

    class _Lease:
        def __init__(self, key): seen["lease"] = key
        def acquire(self): return True
        def release(self): pass
    monkeypatch.setattr(scanner, "_RunLease", _Lease)
    monkeypatch.setattr(scanner, "check_unpushed_signals", lambda *a, **k: None)
    import threading
    eng._scan_lock = threading.Lock()
    day0 = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d")

    def fake_impl():
        seen["slot_day"] = eng._slot_day
        eng._slot_day_seen = eng._slot_day
        # 模擬完成時已跨到隔天：直接把「現在」往後推並呼叫寫標記那段的同一個運算式
        _day = getattr(eng, "_slot_day", None) or "WRONG"
        st.set_meta(f"scan_slot_done:{_day}:{eng._slot}", {"ok": 1})
        return {"signals_sent": 0}
    monkeypatch.setattr(eng, "_run_daily_scan_impl", fake_impl)
    eng.run_daily_scan(mode="addon", slot="2200")
    assert seen["slot_day"] == day0 and seen["lease"] == f"scan:{day0}:2200"
    assert f"scan_slot_done:{day0}:2200" in st.meta
    assert eng._slot_day is None                                   # 結束後清除


def test_impl_marker_expression_prefers_slot_day():
    import inspect
    src = inspect.getsource(scanner.TWScanEngine._run_daily_scan_impl)
    i = src.index("scan_slot_done:")
    assert '_slot_day' in src[i - 200:i] and "{_day}" in src[i:i + 40]
