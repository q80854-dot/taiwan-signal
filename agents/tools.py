"""唯讀工具：只從已驗證的快照取段落，不碰 DB、不連網（PROPOSAL §5；ACCEPTANCE A03、A07、A40）。

每次呼叫都回傳固定格式的信封：
    {"tool", "status", "reason"?, "evidence_id"?, "synthetic", "data"?}
只有 status == "ok" 才會產生證據；其他狀態（insufficient／unavailable／invalid／forbidden）不給資料，
模型拿不到可以「引用」的東西，也就無法憑空寫出結論。
"""
from __future__ import annotations

from datetime import date
from typing import Any, Dict, List

from . import policy
from .contracts import (T_FORBIDDEN, T_INSUFFICIENT, T_INVALID, T_OK, T_UNAVAILABLE, ToolCall)
from .evidence import EvidenceStore, canonical
from .snapshot import Snapshot

TOOL_SECTION: Dict[str, str] = {
    "get_freshness": "freshness",
    "get_job_health": "job_health",
    "get_source_health": "source_health",
}

_DESCRIPTIONS: Dict[str, str] = {
    "get_freshness": "各資料集今天應有的資料日期與實際最新日期，以及交易日曆資訊。不收參數。",
    "get_job_health": "今天各排程工作的狀態（完成、零結果、逾時、缺漏、失敗等）。不收參數。",
    "get_source_health": "各外部資料來源近期的樣本數、失敗數與狀態。不收參數。",
}


def tool_specs(task_type: str) -> List[Dict[str, Any]]:
    """給供應商的工具定義：只列這個任務允許的工具，參數一律是空物件。"""
    names = sorted(policy.TASK_TOOLS.get(task_type, frozenset()))
    return [{"name": n, "description": _DESCRIPTIONS[n],
             "input_schema": {"type": "object", "properties": {}, "additionalProperties": False}}
            for n in names]


def _validity_problem(tool: str, sec: Dict[str, Any]) -> str:
    """段落格式合法但「不足以下結論」的情況；回傳原因，空字串代表可用。"""
    if tool == "get_freshness":
        if sec["calendar"]["source"] != "official":
            return "calendar_not_official"
        year = date.fromisoformat(sec["today"]["date"]).year
        if year not in sec["calendar"]["years_covered"]:
            return "calendar_year_not_covered"
        if not sec["items"]:
            return "no_items"
    elif tool == "get_job_health":
        if sec["db_ok"] is not True:
            return "db_unavailable"
        if sec["trading_day"] is None:
            return "trading_day_unknown"
        if not sec["jobs"]:
            return "no_jobs"
    elif tool == "get_source_health":
        if sum(s["samples"] for s in sec["sources"]) <= 0:
            return "no_samples"
    return ""


def dispatch(task_type: str, call: ToolCall, snapshot: Snapshot, store: EvidenceStore,
             limits: policy.Limits = policy.DEFAULT_LIMITS) -> Dict[str, Any]:
    name = call.name if isinstance(call.name, str) else ""
    ok, reason = policy.check_tool_call(task_type, call.name, call.arguments)
    if not ok:
        status = T_FORBIDDEN if reason == "tool_not_allowed" else T_INVALID
        # 工具名稱來自模型，不回顯（避免把注入字串送回下一輪）；只回固定的原因碼
        return {"tool": name if name in TOOL_SECTION else "unknown", "status": status, "reason": reason,
                "synthetic": snapshot.synthetic}
    sec = snapshot.section(TOOL_SECTION[name])          # 新副本，來自不可變的 canonical 字串
    base = {"tool": name, "synthetic": snapshot.synthetic}
    if sec.get("status") == "unavailable":
        return {**base, "status": T_UNAVAILABLE, "reason": "section_unavailable"}
    if sec.get("status") != "ok":
        return {**base, "status": T_INVALID, "reason": "section_invalid"}
    problem = _validity_problem(name, sec)
    if problem:
        return {**base, "status": T_INSUFFICIENT, "reason": problem}
    if len(canonical(sec).encode("utf-8")) > limits.max_section_bytes:
        return {**base, "status": T_INVALID, "reason": "section_too_large"}
    ev = store.record(name, sec, snapshot.data_class)
    return {**base, "status": T_OK, "evidence_id": ev.evidence_id, "data": ev.data}
