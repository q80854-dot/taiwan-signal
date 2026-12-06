"""G1 測試共用資料與劇本工具：產生「先叫三個工具，再依回傳的 evidence_id 寫報告」的假供應商步驟。"""
import copy
import json
from datetime import datetime, timezone

from agents.contracts import ToolCall, Turn

NOW = datetime(2026, 12, 7, 2, 0, tzinfo=timezone.utc)          # 台北 10:00（週一）

BASE_SNAPSHOT = {
    "schema_version": "1",
    "generated_at": "2026-12-07T01:55:00+00:00",
    "synthetic": True,
    "data_class": "ops_health",
    "freshness": {
        "status": "ok",
        "today": {"date": "2026-12-07", "is_trading_day": True},
        "calendar": {"source": "official", "years_covered": [2026]},
        "items": [
            {"dataset": "tse_quote", "expected_date": "2026-12-04", "observed_date": "2026-12-04"},
            {"dataset": "inst", "expected_date": "2026-12-04", "observed_date": "2026-12-03"},
            {"dataset": "margin", "expected_date": "2026-12-04", "observed_date": None},
        ],
    },
    "job_health": {
        "status": "ok", "db_ok": True, "date": "2026-12-07", "trading_day": True,
        "jobs": [
            {"job": "final", "state": "done", "attempts": 1},
            {"job": "premarket_report", "state": "late", "attempts": 2},
            {"job": "close_scan", "state": "pending", "attempts": 0},
        ],
    },
    "source_health": {
        "status": "ok", "observed_since": "2026-12-07T00:00:00+00:00",
        "sources": [
            {"code": "twse_openapi", "state": "ok", "samples": 20, "failures": 0},
            {"code": "twse_web", "state": "down", "samples": 12, "failures": 12},
        ],
    },
}


def snap_dict(**overrides):
    d = copy.deepcopy(BASE_SNAPSHOT)
    for k, v in overrides.items():
        d[k] = v
    return d


def snap_bytes(d=None):
    return json.dumps(d if d is not None else BASE_SNAPSHOT, ensure_ascii=False).encode("utf-8")




def call_all_tools():
    return Turn(tool_calls=[ToolCall("c1", "get_freshness", "{}"), ToolCall("c2", "get_job_health", "{}"),
                            ToolCall("c3", "get_source_health", "{}")], finish_reason="tool_use",
                usage_in=100, usage_out=20)


def evidence_ids(messages):
    """從最後一則工具結果取出 tool → evidence_id。"""
    for m in reversed(messages):
        if m.get("role") == "tool":
            return {r["tool"]: r.get("evidence_id") for r in json.loads(m["content"])}
    return {}


def report_step(build):
    """build(ids) -> dict；回傳一個看 messages 決定最終報告的劇本步驟。"""
    def step(messages):
        ids = evidence_ids(messages)
        return Turn(text=json.dumps(build(ids), ensure_ascii=False), finish_reason="stop", usage_in=200, usage_out=80)
    return step


def good_report(ids):
    return {
        "status": "answer",
        "claims": [
            {"type": "dataset_stale", "params": {"dataset": "inst"}, "evidence_id": ids["get_freshness"], "asserted": True},
            {"type": "dataset_missing", "params": {"dataset": "margin"}, "evidence_id": ids["get_freshness"], "asserted": True},
            {"type": "job_problem", "params": {"job": "premarket_report"}, "evidence_id": ids["get_job_health"], "asserted": True},
            {"type": "source_degraded", "params": {"source": "twse_web"}, "evidence_id": ids["get_source_health"], "asserted": True},
        ],
        "hypotheses": [{"text": "證交所網站連不上，導致法人資料沒更新", "evidence_ids": [ids["get_source_health"], ids["get_freshness"]]}],
        "next_steps": ["檢查證交所網站是否恢復"],
    }
