"""Agent 執行迴圈（PROPOSAL §6；ACCEPTANCE A01–A04、A09、A10、A21、A22、A33）。

狀態只由這裡的程式決定，模型文字不能改狀態。每一次「外送」（呼叫供應商、重試、發布結果）之前
都重新讀停用開關；讀開關出錯一律當作已停用。開關在供應商回覆期間被打開時，回覆直接丟棄。
"""
from __future__ import annotations

import json
import os
import threading
import time
import uuid
from typing import Any, Callable, Dict, List, Optional

from . import policy
from .contracts import (BLOCKED, CANCELLED, FAILED, INSUFFICIENT, SUCCEEDED, RunResult, ToolCall, Turn)
from .evidence import EvidenceStore
from .providers.base import ProviderError
from .snapshot import Snapshot
from .tools import dispatch, tool_specs
from .validator import validate

PROMPT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "prompts")
TASK_PROMPTS = {"data_incident": "data_incident_v1"}
DEFAULT_RESERVE_TOKENS = 8_000            # 每次呼叫先預留的 token 數（G2 改成依模型定價換算的金額）


def load_prompt(version: str) -> str:
    with open(os.path.join(PROMPT_DIR, version + ".txt"), encoding="utf-8") as f:
        return f.read()


class InMemoryBudget:
    """G1 的記憶體預算（G2 換成 DB 單列原子 UPDATE）。先預留、回覆後依實際用量結算。"""

    def __init__(self, cap_tokens: int):
        self.cap = int(cap_tokens)
        self.spent = 0
        self.reserved = 0
        self._lock = threading.Lock()

    def reserve(self, n: int) -> bool:
        with self._lock:
            if self.spent + self.reserved + n > self.cap:
                return False
            self.reserved += n
            return True

    def settle(self, reserved: int, actual: int) -> None:
        with self._lock:
            self.reserved -= reserved
            self.spent += max(0, int(actual))


class IdempotencyRegistry:
    """同一個 key 只能跑一次（G1 在記憶體；G2 換成 DB 唯一鍵）。"""

    def __init__(self):
        self._keys = set()
        self._lock = threading.Lock()

    def claim(self, key: str) -> bool:
        with self._lock:
            if key in self._keys:
                return False
            self._keys.add(key)
            return True


MAX_CALLS_PER_TURN = 8


_BAD = object()
MAX_INFLIGHT_PROVIDER_CALLS = 2            # 跨 run 共用：忽略逾時、仍卡住的呼叫最多佔這麼多名額
_INFLIGHT = threading.BoundedSemaphore(MAX_INFLIGHT_PROVIDER_CALLS)


def _usage(turn: Any):
    """回傳 (已知用量合計, 是否完整)。

    - 不是 Turn → None（費用未知，以預留額入帳）。
    - 任一欄有值但不是非負整數（字串、負數、布林、小數）→ _BAD：回覆不可信，run 失敗。非法優先於缺值。
    - 任一欄為 None → 不完整：以「預留額」與「已知小計」較大者入帳。
    """
    if not isinstance(turn, Turn):
        return None
    total, complete = 0, True
    for v in (turn.usage_in, turn.usage_out):
        if v is None:
            complete = False
            continue
        if not isinstance(v, int) or isinstance(v, bool) or v < 0:
            return _BAD
        total += v
    return total, complete


def _call_with_deadline(provider: Any, messages, specs, deadline: float, clock: Callable[[], float],
                        kill_switch: Callable[[], bool]):
    """在背景執行緒呼叫供應商，最多等到絕對截止時間（供應商不理會 timeout 時，迴圈仍能準時結束）。

    真正送出前在執行緒內再查一次停用開關與剩餘時間，並把「最新」剩餘時間交給供應商。
    回傳 (結果, 值, 是否已送出)；結果為 ok／error／timeout／not_sent／busy／start_failed。
    逾時的執行緒不會被殺掉，但回覆不會被讀取；它佔用的併發名額要等它真的結束才釋放。
    """
    if not _INFLIGHT.acquire(blocking=False):
        return "busy", None, False
    box: Dict[str, Any] = {}

    def target():
        try:
            if _killed(kill_switch):
                box["not_sent"] = "kill_switch"
                return
            rem = deadline - clock()
            if rem <= 0:
                box["not_sent"] = "deadline"
                return
            box["sent"] = True
            box["turn"] = provider.next_turn(messages, specs, rem)
        except BaseException as e:          # noqa: BLE001 — 任何錯誤都交給迴圈判定
            box["error"] = e
        finally:
            _INFLIGHT.release()
    t = threading.Thread(target=target, name="agent-provider-call", daemon=True)
    try:
        t.start()
    except Exception:
        _INFLIGHT.release()
        return "start_failed", None, False
    t.join(max(0.0, deadline - clock()))
    if t.is_alive():
        return "timeout", None, bool(box.get("sent", True))
    if "not_sent" in box:
        return "not_sent", box["not_sent"], False
    if "error" in box:
        return "error", box["error"], True
    return "ok", box.get("turn"), True


def _turn_shape_problem(turn: Turn, limits: policy.Limits) -> Optional[str]:
    """整個回合的結構與大小（文字＋所有工具呼叫欄位）在分派前就先檢查。"""
    if turn.text is not None and not isinstance(turn.text, str):
        return "provider_bad_shape"
    calls = turn.tool_calls
    if calls is None:
        calls = turn.tool_calls = []
    if not isinstance(calls, list):
        return "provider_bad_shape"
    if len(calls) > MAX_CALLS_PER_TURN:
        return "too_many_tool_calls"
    size = len((turn.text or "").encode("utf-8", "surrogatepass"))
    for c in calls:
        if not isinstance(c, ToolCall):
            return "provider_bad_shape"
        for v in (c.call_id, c.name, c.arguments):
            if isinstance(v, str):
                size += len(v.encode("utf-8", "surrogatepass"))
            elif v is not None:
                size += len(repr(v)[:limits.max_turn_text_bytes + 1])
    if size > limits.max_turn_text_bytes:
        return "output_too_large"
    return None


def _killed(kill_switch: Callable[[], bool]) -> bool:
    try:
        return bool(kill_switch())
    except Exception:
        return True                                    # 讀不到開關＝視為已停用（fail-closed）


def run_task(*, task_type: str, goal: str, snapshot: Snapshot, provider: Any,
             kill_switch: Callable[[], bool], budget: InMemoryBudget,
             limits: policy.Limits = policy.DEFAULT_LIMITS,
             clock: Callable[[], float] = time.monotonic,
             run_id: Optional[str] = None, idempotency_key: Optional[str] = None,
             registry: Optional[IdempotencyRegistry] = None,
             allow_real_snapshot: bool = False,
             reserve_tokens: int = DEFAULT_RESERVE_TOKENS) -> RunResult:
    res = RunResult(run_id=run_id or uuid.uuid4().hex, status="RUNNING")
    started = clock()
    deadline = started + limits.deadline_sec

    def event(kind: str, **kw):
        res.events.append({"kind": kind, "t": round(clock() - started, 3), **kw})

    def finish(status: str, reason: str, report: Optional[Dict[str, Any]] = None) -> RunResult:
        res.status, res.reason, res.report = status, reason, report
        event("finish", status=status, reason=reason)
        return res

    # ── 開跑前的關卡：任何一關不過都不呼叫供應商 ──
    if not policy.enabled():
        return finish(BLOCKED, "agent_disabled")
    if task_type not in policy.TASK_TOOLS or task_type not in TASK_PROMPTS:
        return finish(BLOCKED, "unknown_task")
    if not isinstance(goal, str) or not goal.strip():
        return finish(BLOCKED, "invalid_goal")
    if len(goal) > limits.max_goal_chars:
        return finish(BLOCKED, "goal_too_long")
    if not snapshot.synthetic and not allow_real_snapshot:
        return finish(BLOCKED, "real_snapshot_not_allowed")
    external = bool(getattr(provider, "external", True))
    pname = getattr(provider, "name", "")
    pname = pname if isinstance(pname, str) else ""
    reason = policy.check_provider(pname, external)
    if reason:
        return finish(BLOCKED, reason)
    # 外送的不只是快照：站主的目標文字也會送出，所以兩個資料類別都要核准
    reason = policy.check_data_classes(frozenset({snapshot.data_class, policy.DATA_CLASS_GOAL}), external)
    if reason:
        return finish(BLOCKED, reason)
    if external and policy.G1_OFFLINE_ONLY:
        return finish(BLOCKED, "external_provider_not_allowed_in_g1")
    if idempotency_key is not None:
        if registry is None or not registry.claim(idempotency_key):
            return finish(BLOCKED, "duplicate")
    if _killed(kill_switch):
        return finish(CANCELLED, "kill_switch")

    prompt_version = TASK_PROMPTS[task_type]
    try:
        system_prompt = load_prompt(prompt_version)
    except OSError:
        return finish(FAILED, "prompt_missing")
    store = EvidenceStore(res.run_id)
    specs = tool_specs(task_type)
    allowed_tools = policy.TASK_TOOLS[task_type]
    # 目標當資料傳，不當指令；模型看到的是 JSON 字串
    messages: List[Dict[str, Any]] = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": json.dumps({"task_type": task_type, "goal_data": goal}, ensure_ascii=False)},
    ]
    event("start", task_type=task_type, provider=pname, external=external, prompt_version=prompt_version)

    final_text: Optional[str] = None
    for round_no in range(1, limits.max_rounds + 1):
        turn: Optional[Turn] = None
        attempts = 0
        while True:
            if _killed(kill_switch):
                return finish(CANCELLED, "kill_switch")
            remaining = deadline - clock()
            if remaining <= 0:
                return finish(FAILED, "deadline")
            if not budget.reserve(reserve_tokens):
                return finish(BLOCKED, "budget_exhausted")
            attempts += 1
            outcome, value, sent = _call_with_deadline(provider, messages, specs, deadline, clock, kill_switch)
            if sent:
                res.provider_calls += 1
            if not sent and outcome != "timeout":
                budget.settle(reserve_tokens, 0)                 # 沒送出：釋放預留額
                if outcome == "not_sent" and value == "kill_switch":
                    return finish(CANCELLED, "kill_switch")
                if outcome == "not_sent":
                    return finish(FAILED, "deadline")
                if outcome == "busy":
                    return finish(FAILED, "provider_busy")
                return finish(FAILED, "provider_error")
            # 已送出（或狀態不明）：先結算、再看停用開關與時限，最後才判斷回覆本身
            used = _usage(value) if outcome == "ok" else None
            bad_usage = used is _BAD
            known = used[0] if isinstance(used, tuple) else 0
            complete = isinstance(used, tuple) and used[1]
            budget.settle(reserve_tokens, known if complete else max(reserve_tokens, known))
            if isinstance(used, tuple):
                res.usage_in += value.usage_in or 0
                res.usage_out += value.usage_out or 0
            if outcome == "error":
                event("provider_error", round=round_no, error=type(value).__name__,
                      transient=isinstance(value, ProviderError) and bool(value.transient))
            if _killed(kill_switch):                         # 開關已打開：丟棄這次回覆或錯誤
                return finish(CANCELLED, "kill_switch")
            if outcome == "timeout" or clock() > deadline:
                return finish(FAILED, "deadline")
            if outcome == "error":
                if isinstance(value, ProviderError) and value.transient and attempts <= limits.max_transient_retries:
                    continue
                return finish(FAILED, "provider_error")      # 不重試其他錯誤、不改用別家
            if not isinstance(value, Turn) or bad_usage:
                return finish(FAILED, "provider_error")
            if known > reserve_tokens:
                event("budget_overrun", round=round_no)
                return finish(FAILED, "usage_over_reservation")
            turn = value
            break
        if turn.finish_reason == "max_tokens":
            return finish(FAILED, "truncated")
        if turn.finish_reason not in ("stop", "tool_use"):
            return finish(FAILED, "provider_" + ("refusal" if turn.finish_reason == "refusal" else "other"))
        shape = _turn_shape_problem(turn, limits)
        if shape:
            return finish(FAILED, shape)
        if (turn.finish_reason == "tool_use") != bool(turn.tool_calls):   # 終止原因與內容必須一致
            return finish(FAILED, "provider_bad_shape")
        calls = turn.tool_calls
        if not calls:
            final_text = turn.text
            break
        results, echoed = [], []
        for i, call in enumerate(calls, 1):
            sid = f"r{round_no}c{i}"                           # 伺服器產生的識別碼；模型給的 call_id 不回送
            name = call.name if isinstance(call.name, str) and call.name in allowed_tools else "unknown"
            echoed.append({"call_id": sid, "name": name})
            if res.tool_calls >= limits.max_tool_calls:
                event("policy_denial", round=round_no, reason="tool_call_limit")
                results.append({"call_id": sid, "tool": name, "status": "forbidden", "reason": "tool_call_limit"})
                continue
            res.tool_calls += 1
            env = dispatch(task_type, call, snapshot, store, limits)
            if env.get("reason") in ("tool_not_allowed", "invalid_arguments"):
                event("policy_denial", round=round_no, reason=env["reason"])
            else:
                event("tool", round=round_no, tool=env["tool"], status=env["status"],
                      reason=env.get("reason"), evidence_id=env.get("evidence_id"))
            results.append({"call_id": sid, **env})
        messages.append({"role": "assistant", "tool_calls": echoed})
        messages.append({"role": "tool", "content": json.dumps(results, ensure_ascii=False)})
    else:
        return finish(FAILED, "max_rounds")

    # ── 驗證與發布 ──
    res.status = "VERIFYING"
    status, why, report = validate(final_text, store, task_type, synthetic=snapshot.synthetic,
                                   prompt_version=prompt_version, limits=limits)
    res.evidence = store.summary()
    if _killed(kill_switch):                            # 發布前最後一次檢查
        return finish(CANCELLED, "kill_switch")
    if clock() > deadline:                              # 驗證拖過時限也不發布
        return finish(FAILED, "deadline")
    if status == SUCCEEDED:
        return finish(SUCCEEDED, why, report)
    if status == INSUFFICIENT:
        return finish(INSUFFICIENT, why, report)
    return finish(FAILED, why)
