"""2026-12-03（資安稽核 #1）：單一會員不能把全站共用的 FinMind 研究額度用完。"""
import app as appmod
import finmind_data as fm


def _as(monkeypatch, sub, owner=False):
    monkeypatch.setattr(appmod.members, "viewer_is_owner", lambda: owner)
    monkeypatch.setattr(appmod.members, "current_member", lambda: {"sub": sub} if sub else None)


def test_member_cap_distinct_codes(monkeypatch):
    appmod._member_fm_seen.clear()
    _as(monkeypatch, "m1")
    n = appmod._MEMBER_FM_CODES_PER_HOUR
    assert not any(appmod._member_fm_cache_only(f"{1000+i}") for i in range(n))
    assert appmod._member_fm_cache_only("2330") is True          # 第 n+1 檔新股 → 只用快取
    assert appmod._member_fm_cache_only("1000") is False         # 已查過的重看不受限
    _as(monkeypatch, "m2")
    assert appmod._member_fm_cache_only("2330") is False         # 每位會員各自計
    _as(monkeypatch, "owner", owner=True)
    assert not any(appmod._member_fm_cache_only(f"{3000+i}") for i in range(n + 5))   # 站主不受限


def test_cache_only_blocks_new_requests_and_inherits(monkeypatch):
    seen = {}

    def inner():
        seen["outer"] = fm._CACHE_ONLY.get()
        seen["reserve"] = fm.reserve_call()
        seen["budget_ok"] = fm.research_budget_ok()
        return fm.research_call(lambda: fm._CACHE_ONLY.get())     # 巢狀呼叫沿用

    seen["nested"] = fm.research_call(inner, cache_only=True)
    assert seen == {"outer": True, "reserve": False, "budget_ok": False, "nested": True}
    assert fm._CACHE_ONLY.get() is False                           # 離開後恢復
