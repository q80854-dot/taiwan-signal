"""#64（2026-12-02）：FinMind 額度少算——以官方回報的本小時用量校正本機計數，取較保守者。"""
import time
import finmind_data as fd


def _set_ui(monkeypatch, count, limit, at=None):
    monkeypatch.setattr(fd, "TOKEN", "x")
    t = time.time() if at is None else at
    monkeypatch.setattr(fd, "_UI_SNAP", (count, limit, t) if count is not None else None)
    monkeypatch.setitem(fd._UI, "at", t)
    monkeypatch.setitem(fd._UI, "busy", True)               # 測試中不啟動背景查詢


def test_budget_uses_more_conservative_of_local_and_official(monkeypatch):
    monkeypatch.setattr(fd, "_calls", fd.deque())
    _set_ui(monkeypatch, 500, 600)                       # 官方：已用 500（別的程序也在用）
    assert fd.budget_left() == int(600 * 0.9) - 500      # 本機以為還有 540，實際只剩 40
    _set_ui(monkeypatch, 10, 600)
    assert fd.budget_left() == int(600 * 0.9) - 10      # 上限依官方方案；本機與官方取較少者


def test_stale_or_missing_official_falls_back_to_local(monkeypatch):
    monkeypatch.setattr(fd, "_calls", fd.deque())
    _set_ui(monkeypatch, 590, 600, at=time.time() - 700)    # 刷新失敗超過 10 分鐘：仍沿用，不跳回本機預算（Codex 第 3 輪）
    assert fd.budget_left() == 0
    _set_ui(monkeypatch, 590, 600, at=time.time() - 3700)   # 超過 1 小時：不採用
    assert fd.budget_left() == fd.BUDGET
    _set_ui(monkeypatch, None, None)
    assert fd.budget_left() == fd.BUDGET


def test_refresh_parses_and_rejects_bad_payload(monkeypatch):
    monkeypatch.setattr(fd, "TOKEN", "x")

    class R:
        def __init__(self, code, j): self.status_code, self._j = code, j
        def json(self): return self._j
    seen = {}

    def ok(url, **k):
        seen.update(k)
        return R(200, {"user_count": 123, "api_request_limit": 1600})
    monkeypatch.setattr(fd.requests, "get", ok)
    fd._refresh_official_usage()
    assert fd._UI_SNAP[:2] == (123, 1600) and fd._UI["error"] is None
    assert seen["headers"]["Authorization"] == "Bearer x" and "params" not in seen     # token 不放網址
    monkeypatch.setattr(fd.requests, "get", lambda *a, **k: R(400, {"msg": "請提供 token"}))
    fd._refresh_official_usage()
    assert fd._UI_SNAP[:2] == (123, 1600) and "400" in fd._UI["error"]            # 失敗不清掉仍有效的快照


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


def test_calls_after_snapshot_are_deducted(monkeypatch):
    """快照之後本機送出的請求要從官方餘額扣掉（Codex #64 審查：研究頁不可用光掃描保留額度）。"""
    t0 = time.time() - 10
    _set_ui(monkeypatch, 380, 600, at=t0)
    monkeypatch.setattr(fd, "_calls", fd.deque([t0 + 1] * 30))
    assert fd.budget_left() == int(600 * 0.9) - 380 - 30


def test_thread_start_failure_does_not_raise_or_stick(monkeypatch):
    monkeypatch.setattr(fd, "TOKEN", "x")
    monkeypatch.setitem(fd._UI, "busy", False)
    monkeypatch.setitem(fd._UI, "at", 0.0)

    class Boom:
        def __init__(self, *a, **k): pass
        def start(self): raise RuntimeError("can't start new thread")
    monkeypatch.setattr(fd.threading, "Thread", Boom)
    fd.official_usage()                                     # 不可拋例外
    assert fd._UI["busy"] is False


def test_calls_during_refresh_are_deducted_and_bool_rejected(monkeypatch):
    """查詢途中本機送出的請求也要扣（分界取送出前）；true/false 欄位不可蓋掉有效快照（Codex 第 2 輪）。"""
    monkeypatch.setattr(fd, "TOKEN", "x")
    monkeypatch.setattr(fd, "_calls", fd.deque())

    class R:
        def __init__(self, j): self.status_code, self._j = 200, j
        def json(self): return self._j

    def slow(url, **k):                 # 回應抵達前本機記帳 10 次
        now = time.time()
        fd._calls.extend([now + 0.001] * 10)
        return R({"user_count": 530, "api_request_limit": 600})
    monkeypatch.setattr(fd.requests, "get", slow)
    fd._refresh_official_usage()
    assert fd.budget_left() == 0                           # 540 − 530 − 10 → 0（快照分界若取回應後會得到 10）
    good = fd._UI_SNAP
    monkeypatch.setattr(fd.requests, "get", lambda *a, **k: R({"user_count": False, "api_request_limit": True}))
    fd._refresh_official_usage()
    assert fd._UI_SNAP == good and fd._UI["error"]


def test_expired_snapshot_keeps_lower_known_limit(monkeypatch):
    """快照過期後舊用量不計，但曾確認的較低官方上限仍採用（Codex 第 5 輪）。"""
    monkeypatch.setattr(fd, "_calls", fd.deque())
    _set_ui(monkeypatch, 200, 300, at=time.time() - 3700)
    assert fd.budget_left() == int(300 * 0.9)
    _set_ui(monkeypatch, 200, 1600, at=time.time() - 3700)   # 較高的上限過期後不再沿用，回到預設
    assert fd.budget_left() == fd.BUDGET


def test_status_reports_effective_limit(monkeypatch):
    monkeypatch.setattr(fd, "TOKEN", "x")
    monkeypatch.setattr(fd, "_calls", fd.deque())
    _set_ui(monkeypatch, 0, 200, at=time.time() - 3700)
    st = fd.status()
    assert st["hourly_limit"] == 200 and st["hourly_limit_source"] == "official_expired" and st["budget_left"] == 180


def test_left_reads_snapshot_once(monkeypatch):
    """背景刷新在判斷途中換掉快照，也不可混用兩代（Codex 第 8、9 輪）。"""
    monkeypatch.setattr(fd, "TOKEN", "x")
    real = fd._official_left

    def run(new_snap):
        monkeypatch.setattr(fd, "_UI_SNAP", None)
        monkeypatch.setattr(fd, "_calls", fd.deque())

        def swap(raw=fd._UNSET, now=None):
            r = real(raw, now)
            fd._UI_SNAP = new_snap                       # 判斷途中發布新快照
            return r
        monkeypatch.setattr(fd, "_official_left", swap)
        first = fd._left_locked()
        monkeypatch.setattr(fd, "_official_left", real)
        return first, fd._left_locked()

    first, after = run((300, 300, time.time()))          # 新快照：已用完
    assert first == fd.BUDGET and after <= 0             # 這次整個用「無快照」，下一次才用新的
    first, after = run((0, 1600, time.time()))           # 新快照：上限較高
    assert first == fd.BUDGET and after == int(1600 * 0.9)   # 不可混成 1600×0.9 再扣舊的
    monkeypatch.setattr(fd, "_UI_SNAP", None)


def test_anonymous_fallback_uses_free_limit(monkeypatch):
    """token 被拒改走免登入時，不可沿用付費方案上限（Codex 第 12 輪）。"""
    monkeypatch.setattr(fd, "TOKEN", "x")
    _set_ui(monkeypatch, 0, 1600)
    monkeypatch.setattr(fd, "_calls", fd.deque([time.time()] * fd.ANON_BUDGET))
    monkeypatch.setattr(fd, "_token_bad_until", time.time() + 600)
    monkeypatch.setattr(fd, "_cache", {})
    sent = []
    monkeypatch.setattr(fd.requests, "get", lambda *a, **k: sent.append(1))
    r = fd.fm_get("TaiwanStockPER", "2330", "2026-10-01")
    assert sent == [] and not r.get("ok")


def test_reserve_call_anon_uses_free_limit(monkeypatch):
    monkeypatch.setattr(fd, "TOKEN", "x")
    _set_ui(monkeypatch, 0, 1600)
    monkeypatch.setattr(fd, "_calls", fd.deque([time.time()] * fd.ANON_BUDGET))
    assert fd.reserve_call("anon") is False and fd.reserve_call("header") is True


def test_token_denied_and_anon_capped_trips_breaker(monkeypatch):
    """帶 token 都被 402 拒、免登入又已到免費上限：暫停 5 分鐘，不再每次浪費兩次請求（獨立審查 #291）。"""
    monkeypatch.setattr(fd, "TOKEN", "x")
    monkeypatch.setattr(fd, "HOURLY_LIMIT", 600)
    monkeypatch.setattr(fd, "BUDGET", 540)                      # 有 token 時的預設預算
    monkeypatch.setattr(fd, "_calls", fd.deque([time.time()] * 300))
    monkeypatch.setattr(fd, "_blocked_until", 0)
    monkeypatch.setattr(fd, "_token_bad_until", 0)
    monkeypatch.setattr(fd, "_cache", {})
    monkeypatch.setattr(fd, "_pset", lambda *a, **k: None, raising=False)
    monkeypatch.setattr(fd.time, "sleep", lambda s: None)
    sent = []

    class R:
        status_code = 402
        def json(self): return {"status": 402, "msg": "Requests reach the upper limit"}
    monkeypatch.setattr(fd.requests, "get", lambda *a, **k: (sent.append(1), R())[1])
    first = fd.fm_get("TaiwanStockPER", "2330", "2026-10-01")
    for _ in range(9):
        r = fd.fm_get("TaiwanStockPER", "2330", "2026-10-01")
    assert len(sent) == 2 and fd._blocked_until > time.time()
    assert "402" in (first.get("error") or "") and "暫停" in (r.get("error") or "")   # 第一次回報實際原因，之後暫停
