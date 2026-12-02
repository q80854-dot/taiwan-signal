"""#64（2026-12-02）：FinMind 額度少算——以官方回報的本小時用量校正本機計數，取較保守者。"""
import time
import finmind_data as fd


def _set_ui(monkeypatch, count, limit, at=None):
    monkeypatch.setattr(fd, "TOKEN", "x")
    monkeypatch.setitem(fd._UI, "count", count)
    monkeypatch.setitem(fd._UI, "limit", limit)
    monkeypatch.setitem(fd._UI, "at", time.time() if at is None else at)
    monkeypatch.setitem(fd._UI, "busy", False)


def test_budget_uses_more_conservative_of_local_and_official(monkeypatch):
    monkeypatch.setattr(fd, "_calls", fd.deque())
    _set_ui(monkeypatch, 500, 600)                       # 官方：已用 500（別的程序也在用）
    assert fd.budget_left() == int(600 * 0.9) - 500      # 本機以為還有 540，實際只剩 40
    _set_ui(monkeypatch, 10, 600)
    assert fd.budget_left() == int(600 * 0.9) - 10      # 上限依官方方案；本機與官方取較少者


def test_stale_or_missing_official_falls_back_to_local(monkeypatch):
    monkeypatch.setattr(fd, "_calls", fd.deque())
    _set_ui(monkeypatch, 590, 600, at=time.time() - 3600)   # 太舊：不採用
    monkeypatch.setitem(fd._UI, "busy", True)                # 不觸發背景查詢
    assert fd.budget_left() == fd.BUDGET
    _set_ui(monkeypatch, None, None)
    assert fd.budget_left() == fd.BUDGET


def test_refresh_parses_and_rejects_bad_payload(monkeypatch):
    monkeypatch.setattr(fd, "TOKEN", "x")

    class R:
        def __init__(self, code, j): self.status_code, self._j = code, j
        def json(self): return self._j
    monkeypatch.setattr(fd.requests, "get", lambda *a, **k: R(200, {"user_count": 123, "api_request_limit": 1600}))
    fd._refresh_official_usage()
    assert fd._UI["count"] == 123 and fd._UI["limit"] == 1600 and fd._UI["error"] is None
    monkeypatch.setattr(fd.requests, "get", lambda *a, **k: R(400, {"msg": "請提供 token"}))
    fd._refresh_official_usage()
    assert fd._UI["count"] is None and "400" in fd._UI["error"]


def test_research_reserve_respects_official_usage(monkeypatch):
    monkeypatch.setattr(fd, "_calls", fd.deque())
    _set_ui(monkeypatch, int(600 * 0.9) - fd.RESEARCH_RESERVE, 600)
    tok = fd._RESEARCH.set(True)
    try:
        assert fd.reserve_call() is False                # 官方剩餘已到研究保留線 → 研究查詢讓給掃描
    finally:
        fd._RESEARCH.reset(tok)


def test_paid_plan_limit_from_official(monkeypatch):
    """付費方案上限高於預設 600 時，依官方上限計算，不白白浪費額度。"""
    monkeypatch.setattr(fd, "_calls", fd.deque())
    _set_ui(monkeypatch, 100, 1600)
    assert fd.budget_left() == int(1600 * 0.9) - 100
