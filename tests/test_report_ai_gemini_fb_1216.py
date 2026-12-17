"""2026-12-16 站主：「盤後市場報告 AI 版為什麼常常沒辦法正常使用」。

實測（Render 日誌）：12/11、12/15、12/16 盤後 AI 全失敗，都是 Gemini 主要模型 503「high demand」或讀取 90 秒逾時；
Claude 贈送額度 12/11 到期後不呼叫、Groq 未設金鑰 → 沒有別家可接。
修正：① 主要模型連續 2 次暫時性失敗時，改試 1 個同金鑰的備用 Gemini 模型（ListModels 自動挑、或 GEMINI_FALLBACK_MODEL 指定），
整體不超過 300 秒；② 盤後 AI 重試由 20、40 分鐘改為第一次產生後 20、40、65、90、115 分鐘，離推播期限不到 10 分鐘
（排程時、開始執行時都查）就不再重試。
"""
import threading
import time
import types
from datetime import datetime, timedelta

import llm
import scheduled_jobs as sj


def _m(name, methods=("generateContent",), out=65536):
    return {"name": f"models/{name}", "supportedGenerationMethods": list(methods), "outputTokenLimit": out}


# ───────── 備用模型挑選 ─────────
def test_pick_fallbacks_filters_special_models_and_orders_newest_first():
    models = [
        _m("gemini-3.8-flash"),                       # 主要模型本身
        _m("gemini-3.8-flash-lite"),
        _m("gemini-3.5-flash"),
        _m("gemini-3.8-flash-preview-09-2026"),       # preview
        _m("gemini-3.8-flash-image"),                 # 圖像
        _m("gemini-3.8-flash-tts"),                   # 語音
        _m("gemini-3.8-pro"),                         # pro（免費配額少、較慢）
        _m("gemini-flash-latest"),                    # 別名
        _m("gemini-3.5-flash-lite", out=2048),        # 輸出上限不夠
        _m("text-embedding-004", methods=("embedContent",)),
        _m("gemma-4-27b-it"),
        "壞資料", {"name": None},
    ]
    got = llm._pick_gemini_fallbacks(models, "gemini-3.8-flash", 4000)
    assert got == ["gemini-3.8-flash-lite", "gemini-3.5-flash"]


def test_pick_fallbacks_same_version_prefers_flash_over_lite():
    models = [_m("gemini-3.5-flash-lite"), _m("gemini-3.5-flash"), _m("gemini-3.8-flash")]
    assert llm._pick_gemini_fallbacks(models, "gemini-3.8-flash", 4000) == ["gemini-3.5-flash", "gemini-3.5-flash-lite"]


def test_pick_fallbacks_bad_output_limit_skipped():
    models = [_m("gemini-3.5-flash", out="x"), _m("gemini-3.5-flash-lite", out=None)]
    assert llm._pick_gemini_fallbacks(models, "gemini-3.8-flash", 4000) == []


def test_pick_fallbacks_rejects_malformed_payloads():
    assert llm._pick_gemini_fallbacks(123, "gemini-3.8-flash", 4000) == []
    assert llm._pick_gemini_fallbacks(None, "gemini-3.8-flash", 4000) == []
    bad = {"name": "models/gemini-3.5-flash", "supportedGenerationMethods": 123, "outputTokenLimit": 65536}
    assert llm._pick_gemini_fallbacks([bad, _m("gemini-3.5-flash-lite")], "models/gemini-3.8-flash", 4000) == \
        ["gemini-3.5-flash-lite"]


# ───────── _gemini：主要模型忙線改試備用 ─────────
class _Clock:
    """假時鐘：每次 _gemini_once 依 cost 秒推進；sleep 也推進。"""
    def __init__(self, monkeypatch):
        self.t = 1000.0
        monkeypatch.setattr(time, "monotonic", lambda: self.t)
        monkeypatch.setattr(time, "sleep", lambda s: self.adv(s))

    def adv(self, s):
        self.t += s


def _calls(monkeypatch, primary_result, fb_result=("AI 報告", None, False), cost=90):
    clock = _Clock(monkeypatch)
    calls = []

    def once(model, s, u, mt, t):
        calls.append((model, t))
        clock.adv(min(cost, t))
        return fb_result if model != "gemini-3.8-flash" else primary_result
    monkeypatch.setattr(llm, "_gemini_once", once)
    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    return calls, clock


def test_primary_overloaded_uses_fallback_quick(monkeypatch):
    calls, _ = _calls(monkeypatch, (None, None, "http"))
    monkeypatch.setattr(llm, "_gemini_fallbacks", lambda primary, need, budget_sec=10: ["gemini-3.8-flash-lite"])
    assert llm._gemini("s", "u", 4000, 60, quick=True) == "AI 報告"
    assert [m for m, _ in calls] == ["gemini-3.8-flash", "gemini-3.8-flash", "gemini-3.8-flash-lite"]


def test_primary_timeout_switches_to_fallback_after_two(monkeypatch):
    """一般模式：主要模型逾時 2 次、有備用就改用備用（第 3 次請求給備用），總請求數與原本相同。"""
    calls, clock = _calls(monkeypatch, (None, None, "timeout"))
    monkeypatch.setattr(llm, "_gemini_fallbacks", lambda primary, need, budget_sec=10: ["gemini-3.5-flash"])
    assert llm._gemini("s", "u", 4000, 60) == "AI 報告"
    assert [m for m, _ in calls] == ["gemini-3.8-flash", "gemini-3.8-flash", "gemini-3.5-flash"]
    assert clock.t - 1000.0 <= llm._GEMINI_BUDGET_SEC


def test_no_fallback_keeps_original_three_tries(monkeypatch):
    calls, _ = _calls(monkeypatch, (None, None, "timeout"))
    assert llm._gemini("s", "u", 4000, 60) is None                 # conftest：備用清單為空
    assert [m for m, _ in calls] == ["gemini-3.8-flash"] * 3


def test_total_budget_caps_wait_and_shrinks_timeouts(monkeypatch):
    """每次都逾時、還有 HTTP 退避：整體不超過 300 秒，最後一次的讀取逾時只給剩餘時間。"""
    seq = iter([(None, None, "http"), (None, None, "http"), (None, None, "timeout")])
    clock = _Clock(monkeypatch)
    calls = []

    def once(model, s, u, mt, t):
        calls.append((model, t))
        clock.adv(t)                                               # 每次都等滿逾時
        return next(seq, (None, None, "timeout"))
    monkeypatch.setattr(llm, "_gemini_once", once)
    monkeypatch.setattr(llm, "_gemini_fallbacks", lambda primary, need, budget_sec=10: ["gemini-3.8-flash-lite"])
    assert llm._gemini("s", "u", 4000, 60) is None
    assert clock.t - 1000.0 <= llm._GEMINI_BUDGET_SEC                # 90＋10 退避＋90＋備用 90＝280 秒
    assert [m for m, _ in calls] == ["gemini-3.8-flash"] * 2 + ["gemini-3.8-flash-lite"]
    # 預算較緊時：備用模型的讀取逾時只給剩餘時間（220－190＝30 秒）
    calls.clear()
    clock.t = 1000.0
    seq = iter([(None, None, "http"), (None, None, "http")])
    monkeypatch.setattr(llm, "_GEMINI_BUDGET_SEC", 220)
    assert llm._gemini("s", "u", 4000, 60) is None
    assert calls[-1] == ("gemini-3.8-flash-lite", 30) and clock.t - 1000.0 <= 220


def test_budget_exhausted_skips_fallback(monkeypatch):
    calls, _ = _calls(monkeypatch, (None, None, "timeout"), cost=150)
    monkeypatch.setattr(llm, "_GEMINI_BUDGET_SEC", 300)
    monkeypatch.setattr(llm, "_gemini_once", lambda m, s, u, mt, t: (calls.append((m, t)),
                        time.sleep(150), (None, None, "timeout"))[2])
    monkeypatch.setattr(llm, "_gemini_fallbacks", lambda primary, need, budget_sec=10: ["gemini-3.8-flash-lite"])
    assert llm._gemini("s", "u", 4000, 200) is None
    assert all(m == "gemini-3.8-flash" for m, _ in calls) and len(calls) == 2


def test_non_transient_failure_does_not_try_fallback(monkeypatch):
    """安全過濾、輸出被截斷等非暫時性失敗：換模型也一樣，不白等。"""
    calls, _ = _calls(monkeypatch, (None, None, False))
    monkeypatch.setattr(llm, "_gemini_fallbacks", lambda *a, **k: (_ for _ in ()).throw(AssertionError("不該查備用")))
    assert llm._gemini("s", "u", 4000, 60) is None
    assert len(calls) == 1


def test_fallback_also_fails_hands_to_next_provider(monkeypatch):
    calls, _ = _calls(monkeypatch, (None, None, "http"), fb_result=(None, None, "http"))
    monkeypatch.setattr(llm, "_gemini_fallbacks", lambda primary, need, budget_sec=10: ["gemini-3.8-flash-lite"])
    for k in ("LLM_PROVIDER", "GOOGLE_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", "g")
    monkeypatch.setenv("GROQ_API_KEY", "q")
    monkeypatch.setattr(llm, "_groq", lambda *a: "groq 報告")
    assert llm.complete("s", "u") == "groq 報告"
    assert [m for m, _ in calls] == ["gemini-3.8-flash", "gemini-3.8-flash", "gemini-3.8-flash-lite"]


def test_primary_recovers_no_fallback_lookup(monkeypatch):
    seq = iter([(None, None, "http"), ("OK", None, False)])
    monkeypatch.setattr(llm, "_gemini_once", lambda *a: next(seq))
    monkeypatch.setattr(time, "sleep", lambda s: None)
    monkeypatch.setattr(llm, "_gemini_fallbacks", lambda *a, **k: (_ for _ in ()).throw(AssertionError("不該查備用")))
    assert llm._gemini("s", "u", 4000, 60) == "OK"


# ───────── 備用模型清單：環境變數、ListModels 查詢與快取 ─────────
def test_env_fallback_overrides_discovery_and_normalizes(monkeypatch):
    monkeypatch.setenv("GEMINI_FALLBACK_MODEL", "models/gemini-3.8-flash, models/gemini-x ,gemini-x,gemini-y")
    monkeypatch.setattr(llm, "_discover_gemini_models", lambda **k: (_ for _ in ()).throw(AssertionError("不該查")))
    assert llm._gemini_fallbacks("models/gemini-3.8-flash", 4000) == ["gemini-x"]


def _fake_mono(monkeypatch, t0=5000.0):
    box = {"t": t0}
    monkeypatch.setattr(time, "monotonic", lambda: box["t"])
    return box


def test_discovery_cached_ttl_and_failure_keeps_last_good(monkeypatch):
    clk = _fake_mono(monkeypatch)
    n = []
    res = {"v": [_m("gemini-3.8-flash-lite")]}
    monkeypatch.setattr(llm, "_discover_gemini_models", lambda timeout=10: n.append(1) or res["v"])
    llm._gfb.update(next_at=None, models=None)
    assert llm._gemini_fallbacks("gemini-3.8-flash", 4000) == ["gemini-3.8-flash-lite"]
    clk["t"] += llm._GFB_TTL_OK - 1
    assert llm._gemini_fallbacks("gemini-3.8-flash", 4000) == ["gemini-3.8-flash-lite"]
    assert len(n) == 1                                           # 6 小時內不重查
    clk["t"] += 1                                                # 恰好滿 6 小時 → 重查
    res["v"] = None                                              # 這次查詢失敗
    assert llm._gemini_fallbacks("gemini-3.8-flash", 4000) == ["gemini-3.8-flash-lite"]   # 保留上次成功的清單
    assert len(n) == 2
    clk["t"] += llm._GFB_TTL_FAIL - 1
    llm._gemini_fallbacks("gemini-3.8-flash", 4000)
    assert len(n) == 2                                           # 失敗後 30 分鐘內不重查
    clk["t"] += 1
    llm._gemini_fallbacks("gemini-3.8-flash", 4000)
    assert len(n) == 3


def test_discovery_failure_without_history_gives_no_fallback(monkeypatch):
    _fake_mono(monkeypatch)
    monkeypatch.setattr(llm, "_discover_gemini_models", lambda timeout=10: None)
    llm._gfb.update(next_at=None, models=None)
    assert llm._gemini_fallbacks("gemini-3.8-flash", 4000) == []


def test_discovery_skipped_when_budget_too_small(monkeypatch):
    _fake_mono(monkeypatch)
    monkeypatch.setattr(llm, "_discover_gemini_models", lambda timeout=10: (_ for _ in ()).throw(AssertionError("不該查")))
    llm._gfb.update(next_at=None, models=None)
    assert llm._gemini_fallbacks("gemini-3.8-flash", 4000, budget_sec=1) == []


def test_concurrent_refresh_queries_once_and_late_failure_cannot_overwrite(monkeypatch):
    """兩條執行緒同時發現快取過期：只查一次；之後的失敗查詢也不會蓋掉成功清單。"""
    llm._gfb.update(next_at=None, models=None)
    gate, entered, n = threading.Event(), threading.Event(), []

    def slow(timeout=10):
        n.append(1)
        entered.set()
        gate.wait(5)
        return [_m("gemini-3.8-flash-lite")]
    monkeypatch.setattr(llm, "_discover_gemini_models", slow)
    out = []
    th = [threading.Thread(target=lambda: out.append(llm._gemini_fallbacks("gemini-3.8-flash", 4000))) for _ in range(2)]
    th[0].start()
    entered.wait(5)
    th[1].start()
    time.sleep(0.05)
    gate.set()
    for t in th:
        t.join(5)
    assert len(n) == 1 and out == [["gemini-3.8-flash-lite"]] * 2
    llm._gfb["next_at"] = 0.0                                    # 過期，下一次查詢失敗
    monkeypatch.setattr(llm, "_discover_gemini_models", lambda timeout=10: None)
    assert llm._gemini_fallbacks("gemini-3.8-flash", 4000) == ["gemini-3.8-flash-lite"]


def test_discovery_sends_key_in_header_not_url_and_validates_shape(monkeypatch):
    import requests
    monkeypatch.setenv("GEMINI_API_KEY", "secret-key")
    seen = {}

    def get(url, headers=None, params=None, timeout=None, allow_redirects=True):
        seen.update(url=url, headers=headers, timeout=timeout, redirects=allow_redirects)
        return types.SimpleNamespace(status_code=200, json=lambda: {"models": [_m("gemini-3.8-flash-lite")]})
    monkeypatch.setattr(requests, "get", get)
    assert llm._discover_gemini_models()[0]["name"] == "models/gemini-3.8-flash-lite"
    assert "secret-key" not in seen["url"] and seen["headers"]["x-goog-api-key"] == "secret-key"
    assert seen["timeout"] <= 10 and seen["redirects"] is False
    for payload in ({"models": 123}, [1, 2], {"nope": 1}):
        monkeypatch.setattr(requests, "get", lambda *a, _p=payload, **k: types.SimpleNamespace(status_code=200, json=lambda: _p))
        assert llm._discover_gemini_models() is None
    monkeypatch.setattr(requests, "get", lambda *a, **k: types.SimpleNamespace(status_code=403, json=lambda: {}))
    assert llm._discover_gemini_models() is None
    monkeypatch.setattr(requests, "get", lambda *a, **k: (_ for _ in ()).throw(requests.Timeout("x")))
    assert llm._discover_gemini_models() is None


# ───────── 盤後 AI 重試排程 ─────────
class _Now:
    def __init__(self, monkeypatch, now):
        self.now = now
        box = self

        class _DT(datetime):
            @classmethod
            def now(cls, tz=None):
                return box.now
        monkeypatch.setattr(sj, "datetime", _DT)


def _sched(monkeypatch, now):
    jobs = []
    monkeypatch.setattr(sj, "SCHEDULER_OK", True)
    monkeypatch.setattr(sj.scheduler, "add_job", lambda fn, trig, **k: jobs.append(k))
    monkeypatch.setattr(llm, "available", lambda: True)
    return jobs, _Now(monkeypatch, now)


RULE = {"date": "2026-12-16", "narrative_source": "rule"}


def test_postmarket_retry_plan_is_anchored_to_first_report(monkeypatch):
    """每次 AI 撰寫各耗 6 分鐘：重試仍落在第一次產生後 20、40、65、90、115 分鐘，不越排越晚。"""
    assert sj._REPORT_AI_RETRY_MIN["postmarket"] == (20, 40, 65, 90, 115)
    assert sj._REPORT_AI_RETRY_MIN["premarket"] == (8, 16)       # 盤前不變
    base = datetime(2026, 12, 16, 21, 38, tzinfo=sj.TZ_TAIPEI)
    jobs, clk = _sched(monkeypatch, base)
    sj._schedule_report_ai_retry("postmarket", RULE, 0)
    runs = []
    while jobs:
        k = jobs.pop()
        runs.append(k["run_date"])
        kind, d, attempt, base_iso = k["args"]
        clk.now = k["run_date"] + timedelta(minutes=6)            # 這次撰寫花 6 分鐘、仍是規則版
        sj._schedule_report_ai_retry(kind, RULE, attempt, datetime.fromisoformat(base_iso))
    assert runs == [base + timedelta(minutes=m) for m in (20, 40, 65, 90, 115)]   # 23:33 仍在期限內


def test_missed_slot_is_skipped_not_burst(monkeypatch):
    base = datetime(2026, 12, 16, 21, 38, tzinfo=sj.TZ_TAIPEI)
    jobs, _ = _sched(monkeypatch, base + timedelta(minutes=45))  # 第 1 次重試拖到 22:23 才結束（40 分那格已過）
    sj._schedule_report_ai_retry("postmarket", RULE, 1, base)
    assert jobs[0]["run_date"] == base + timedelta(minutes=65) and jobs[0]["args"][2] == 3


def test_retry_deadline_guard_boundaries(monkeypatch):
    base = datetime(2026, 12, 16, 21, 55, tzinfo=sj.TZ_TAIPEI)   # 115 分＝23:50，恰好離 24:00 十分鐘 → 允許
    jobs, clk = _sched(monkeypatch, base + timedelta(minutes=100))
    sj._schedule_report_ai_retry("postmarket", RULE, 4, base)
    assert len(jobs) == 1 and jobs[0]["run_date"].strftime("%H:%M:%S") == "23:50:00"
    jobs.clear()
    base2 = base + timedelta(seconds=1)                          # 23:50:01 → 不排
    sj._schedule_report_ai_retry("postmarket", RULE, 4, base2)
    assert jobs == []


def _retry_env(monkeypatch, now):
    import reports
    built = []
    _Now(monkeypatch, now)
    monkeypatch.setattr(sj, "SCHEDULER_OK", False)
    monkeypatch.setattr(reports, "get_report", lambda kind, date=None: dict(RULE))
    monkeypatch.setattr(sj, "_build_report_for_push", lambda kind: built.append(kind) or dict(RULE))
    return built


def test_retry_run_skips_when_started_late(monkeypatch):
    """原訂 23:50、排程延遲到 23:51 才開始：離期限不到 10 分鐘，不開始撰寫。"""
    built = _retry_env(monkeypatch, datetime(2026, 12, 16, 23, 51, tzinfo=sj.TZ_TAIPEI))
    sj._report_ai_retry("postmarket", "2026-12-16", 5, "2026-12-16T21:55:00+08:00")
    assert built == []
    built = _retry_env(monkeypatch, datetime(2026, 12, 16, 23, 50, tzinfo=sj.TZ_TAIPEI))
    sj._report_ai_retry("postmarket", "2026-12-16", 5, "2026-12-16T21:55:00+08:00")
    assert built == ["postmarket"]                               # 恰好 10 分鐘仍可撰寫
    built = _retry_env(monkeypatch, datetime(2026, 12, 17, 0, 1, tzinfo=sj.TZ_TAIPEI))
    sj._report_ai_retry("postmarket", "2026-12-16", 5, None)
    assert built == []                                           # 已跨午夜


def test_retry_bad_base_falls_back_to_now(monkeypatch):
    now = datetime(2026, 12, 16, 22, 0, tzinfo=sj.TZ_TAIPEI)
    _retry_env(monkeypatch, now)
    jobs = []
    monkeypatch.setattr(sj, "SCHEDULER_OK", True)
    monkeypatch.setattr(sj.scheduler, "add_job", lambda fn, trig, **k: jobs.append(k))
    monkeypatch.setattr(llm, "available", lambda: True)
    sj._report_ai_retry("postmarket", "2026-12-16", 1, "不是時間")
    assert jobs and jobs[0]["run_date"] == now + timedelta(minutes=40)


def test_ai_version_or_no_llm_never_schedules(monkeypatch):
    jobs, _ = _sched(monkeypatch, datetime(2026, 12, 16, 21, 38, tzinfo=sj.TZ_TAIPEI))
    sj._schedule_report_ai_retry("postmarket", {"date": "2026-12-16", "narrative_source": "ai"}, 0)
    monkeypatch.setattr(llm, "available", lambda: False)
    sj._schedule_report_ai_retry("postmarket", RULE, 0)
    assert jobs == []


# ───────── Codex 第 2 輪：補測 ─────────
def test_redirect_resets_streak(monkeypatch):
    """模型淘汰換名後，新模型第一次 503 不算「連續 2 次」，不立刻換備用。"""
    seq = iter([(None, "gemini-3.9-flash", False), (None, None, "http"), ("OK", None, False)])
    calls = []
    monkeypatch.setattr(llm, "_gemini_once", lambda m, s, u, mt, t: (calls.append(m), next(seq))[1])
    _Clock(monkeypatch)
    monkeypatch.setattr(llm, "_gemini_fallbacks", lambda *a, **k: (_ for _ in ()).throw(AssertionError("不該換備用")))
    assert llm._gemini("s", "u", 4000, 60) == "OK"
    assert calls == ["gemini-3.8-flash", "gemini-3.9-flash", "gemini-3.9-flash"]


def test_malformed_list_keeps_last_good_cache(monkeypatch):
    import requests
    monkeypatch.setattr(requests, "get", lambda *a, **k: types.SimpleNamespace(
        status_code=200, json=lambda: {"models": [None, 123, {"unexpected": True}]}))
    assert llm._discover_gemini_models() is None
    for bad in ([{"name": "", "supportedGenerationMethods": [123]}], [{"name": "models/", "supportedGenerationMethods": ["x"]}],
                [{"name": "gemini-x", "supportedGenerationMethods": ["generateContent"]}],
                [{"name": "models/gemini-x", "supportedGenerationMethods": []}]):
        monkeypatch.setattr(requests, "get", lambda *a, _b=bad, **k: types.SimpleNamespace(status_code=200, json=lambda: {"models": _b}))
        assert llm._discover_gemini_models() is None
    monkeypatch.setattr(requests, "get", lambda *a, **k: types.SimpleNamespace(status_code=200, json=lambda: {"models": []}))
    assert llm._discover_gemini_models() == []                   # 格式正常但沒有模型：算成功（空清單）
    clk = _fake_mono(monkeypatch)
    llm._gfb.update(next_at=0.0, models=[_m("gemini-3.8-flash-lite")])
    monkeypatch.setattr(requests, "get", lambda *a, **k: types.SimpleNamespace(
        status_code=200, json=lambda: {"models": [None, 123]}))
    assert llm._gemini_fallbacks("gemini-3.8-flash", 4000) == ["gemini-3.8-flash-lite"]
    assert llm._gfb["next_at"] == clk["t"] + llm._GFB_TTL_FAIL


def test_refresh_lock_wait_is_bounded(monkeypatch):
    """別條執行緒正在查清單：等不到鎖就沿用現有清單，不無限等待。"""
    llm._gfb.update(next_at=0.0, models=[_m("gemini-3.5-flash")])
    monkeypatch.setattr(llm, "_discover_gemini_models", lambda timeout=10: (_ for _ in ()).throw(AssertionError("不該查")))
    assert llm._gfb_refresh_lock.acquire(timeout=1)
    try:
        t0 = time.monotonic()
        assert llm._gemini_fallbacks("gemini-3.8-flash", 4000, budget_sec=0.3) == ["gemini-3.5-flash"]
        assert time.monotonic() - t0 < 2
    finally:
        llm._gfb_refresh_lock.release()


def test_premarket_retries_unchanged_at_morning(monkeypatch):
    """盤前 08:35 產生：仍在 08:43、08:51 重試 2 次（期限 13:30，不受 10 分鐘保護影響）。"""
    base = datetime(2026, 12, 16, 8, 36, tzinfo=sj.TZ_TAIPEI)
    jobs, clk = _sched(monkeypatch, base)
    rule = {"date": "2026-12-16", "narrative_source": "rule"}
    sj._schedule_report_ai_retry("premarket", rule, 0)
    runs = []
    while jobs:
        k = jobs.pop()
        runs.append(k["run_date"])
        clk.now = k["run_date"] + timedelta(minutes=3)
        sj._schedule_report_ai_retry("premarket", rule, k["args"][2], datetime.fromisoformat(k["args"][3]))
    assert runs == [base + timedelta(minutes=8), base + timedelta(minutes=16)]


def test_retry_args_roundtrip_through_callback(monkeypatch):
    """排程的 4 個參數原樣交給 _report_ai_retry，基準時間保留下來。"""
    import reports
    base = datetime(2026, 12, 16, 21, 38, tzinfo=sj.TZ_TAIPEI)
    jobs, clk = _sched(monkeypatch, base)
    monkeypatch.setattr(reports, "get_report", lambda kind, date=None: dict(RULE))
    monkeypatch.setattr(sj, "_build_report_for_push", lambda kind: dict(RULE))
    sj._schedule_report_ai_retry("postmarket", RULE, 0)
    k = jobs.pop()
    clk.now = k["run_date"] + timedelta(minutes=4)
    sj._report_ai_retry(*k["args"])
    assert jobs[0]["run_date"] == base + timedelta(minutes=40) and jobs[0]["args"][3] == base.isoformat()


def test_skip_rule_boundary_and_naive_base(monkeypatch):
    base = datetime(2026, 12, 16, 21, 38, tzinfo=sj.TZ_TAIPEI)
    jobs, _ = _sched(monkeypatch, base + timedelta(minutes=20) - timedelta(seconds=50))   # 下一格還有 50 秒：照排
    sj._schedule_report_ai_retry("postmarket", RULE, 0, base)
    assert jobs[0]["args"][2] == 1
    jobs.clear()
    _Now(monkeypatch, base + timedelta(minutes=20))                                        # 已到時間：跳下一格
    sj._schedule_report_ai_retry("postmarket", RULE, 0, base)
    assert jobs[0]["args"][2] == 2
    # 沒有時區的基準時間：改以現在為準，不中斷重試
    now = datetime(2026, 12, 16, 22, 0, tzinfo=sj.TZ_TAIPEI)
    _retry_env(monkeypatch, now)
    jobs2 = []
    monkeypatch.setattr(sj, "SCHEDULER_OK", True)
    monkeypatch.setattr(sj.scheduler, "add_job", lambda fn, trig, **k: jobs2.append(k))
    sj._report_ai_retry("postmarket", "2026-12-16", 1, "2026-12-16T21:38:00")
    assert jobs2 and jobs2[0]["run_date"] == now + timedelta(minutes=40)


# ───────── 2026-12-17：Gemini 思考 token 算在輸出上限內，4000 常被截斷 ─────────
def test_gemini_output_cap_raised_for_thinking(monkeypatch):
    seen = []
    monkeypatch.setattr(llm, "_gemini_once", lambda m, s, u, mt, t: (seen.append(mt), ("OK", None, False))[1])
    assert llm._gemini("s", "u", 4000, 60) == "OK"
    assert seen == [16000]
    seen.clear()
    assert llm._gemini("s", "u", 20000, 60) == "OK"
    assert seen == [20000]                                      # 呼叫端要更多就照給


def test_gemini_request_body_uses_raised_cap(monkeypatch):
    import requests
    body = {}

    def post(url, headers=None, json=None, timeout=None):
        body.update(json)
        return types.SimpleNamespace(status_code=200, text="", json=lambda: {
            "candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": "報告"}]}}]})
    monkeypatch.setattr(requests, "post", post)
    monkeypatch.setattr(llm, "_record_usage", lambda *a, **k: None)
    assert llm._gemini("s", "u", 4000, 60) == "報告"
    assert body["generationConfig"]["maxOutputTokens"] == 16000
