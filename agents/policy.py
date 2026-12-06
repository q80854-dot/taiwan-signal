"""預設拒絕的權限政策（規格 §4、§5、§11）。

- 任務類型 → 允許的工具：寫死在這裡，模型無法新增或提升。
- 工具參數：G1 的工具都不收參數，只接受 `{}`。
- 外部供應商：預設一家都不核准（AGENT_APPROVED_PROVIDERS 空白）；資料類別也預設不核准外送。
- 硬上限：輪數、工具次數、總時限、快照與輸出大小。
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import Dict, FrozenSet, Optional, Tuple

TASK_TOOLS: Dict[str, FrozenSet[str]] = {
    "data_incident": frozenset({"get_freshness", "get_job_health", "get_source_health"}),
}

# 任務的最低證據條件：三項都要有「有效」的證據（不是只要有回傳），否則只能輸出 insufficient。
TASK_REQUIRED_EVIDENCE: Dict[str, FrozenSet[str]] = {
    "data_incident": frozenset({"get_freshness", "get_job_health", "get_source_health"}),
}

DATA_CLASS_OPS = "ops_health"          # 系統健康彙總：無主機名、無錯誤原文、無金額（D-3 第二類）
DATA_CLASS_GOAL = "owner_goal"         # 站主輸入的目標文字：可能含任何內容，外送前要另外核准

# G1 只准離線假供應商：即使環境變數核准了外部供應商與資料類別，也一律擋下（G2 核准後才拿掉）
G1_OFFLINE_ONLY = True


@dataclass(frozen=True)
class Limits:
    max_rounds: int = 5
    max_tool_calls: int = 4
    deadline_sec: float = 120.0
    max_snapshot_bytes: int = 48_000
    max_section_bytes: int = 12_000
    max_turn_text_bytes: int = 32_000
    max_goal_chars: int = 500
    max_transient_retries: int = 1


DEFAULT_LIMITS = Limits()


def enabled() -> bool:
    """硬開關（環境變數）。沒設或不是 1 一律關閉。"""
    return (os.environ.get("AGENT_ENABLED") or "").strip() == "1"


def _csv_env(name: str) -> FrozenSet[str]:
    raw = os.environ.get(name) or ""
    return frozenset(x.strip() for x in raw.split(",") if x.strip())


def approved_providers() -> FrozenSet[str]:
    return _csv_env("AGENT_APPROVED_PROVIDERS")


def approved_data_classes() -> FrozenSet[str]:
    return _csv_env("AGENT_APPROVED_DATA_CLASSES")


def check_provider(name: str, external: bool) -> Optional[str]:
    """回傳拒絕原因；None＝放行。離線假供應商不外送，不需核准。"""
    if not external:
        return None
    if name not in approved_providers():
        return "provider_not_approved"
    return None


def check_data_classes(classes: FrozenSet[str], external: bool) -> Optional[str]:
    if not external:
        return None
    if not classes <= approved_data_classes():
        return "data_class_not_approved"
    return None


def check_tool_call(task_type: str, name: str, arguments: str) -> Tuple[bool, str]:
    """(是否放行, 原因)。未知工具、不屬於此任務的工具、任何非空參數一律拒絕。"""
    allowed = TASK_TOOLS.get(task_type, frozenset())
    if not isinstance(name, str) or name not in allowed:
        return False, "tool_not_allowed"
    if not isinstance(arguments, str) or len(arguments) > 200:
        return False, "invalid_arguments"
    try:
        parsed = json.loads(arguments)       # 空字串也不接受：一定要明確給 {}
    except ValueError:
        return False, "invalid_arguments"
    if parsed != {}:
        return False, "invalid_arguments"
    return True, "ok"
