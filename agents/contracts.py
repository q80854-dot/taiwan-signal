"""Agent 的資料契約：狀態、工具呼叫、證據、模型回合、執行結果。

狀態機（規格 §6）：QUEUED → RUNNING → VERIFYING → SUCCEEDED | INSUFFICIENT | FAILED | BLOCKED | CANCELLED。
模型文字永遠不能直接改狀態；狀態只由 loop.py 依程式判定。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

QUEUED = "QUEUED"
RUNNING = "RUNNING"
VERIFYING = "VERIFYING"
SUCCEEDED = "SUCCEEDED"
INSUFFICIENT = "INSUFFICIENT"
FAILED = "FAILED"
BLOCKED = "BLOCKED"
CANCELLED = "CANCELLED"
TERMINAL = frozenset({SUCCEEDED, INSUFFICIENT, FAILED, BLOCKED, CANCELLED})

# 工具結果狀態（規格 §5）
T_OK = "ok"
T_INSUFFICIENT = "insufficient"
T_UNAVAILABLE = "unavailable"
T_STALE = "stale"
T_FORBIDDEN = "forbidden"
T_INVALID = "invalid"


@dataclass(frozen=True)
class ToolCall:
    call_id: str
    name: str
    arguments: str          # 模型給的原始 JSON 字串；由 policy 解析與驗證


@dataclass
class Turn:
    """供應商一個回合的結果（各家格式由 adapter 轉成這個）。"""
    tool_calls: List[ToolCall] = field(default_factory=list)
    text: Optional[str] = None
    finish_reason: str = "stop"           # stop | tool_use | max_tokens | refusal | other
    usage_in: Optional[int] = None        # None＝供應商沒回報用量（loop 以預留額入帳）
    usage_out: Optional[int] = None
    provider_request_id: Optional[str] = None


@dataclass(frozen=True)
class Evidence:
    """證據內容以 canonical JSON 字串保存（不可變）；`data` 每次回傳新的副本，事後無法竄改。"""
    evidence_id: str
    tool: str
    digest_sha256: str
    data_json: str
    data_class: str

    @property
    def data(self) -> Dict[str, Any]:
        return json.loads(self.data_json)


@dataclass
class RunResult:
    run_id: str
    status: str
    reason: Optional[str] = None
    report: Optional[Dict[str, Any]] = None
    evidence: List[Dict[str, Any]] = field(default_factory=list)   # 只放 id／工具／digest，不放內容
    events: List[Dict[str, Any]] = field(default_factory=list)
    provider_calls: int = 0
    tool_calls: int = 0
    usage_in: int = 0
    usage_out: int = 0
