"""G1 離線冒煙測試：合成快照＋假供應商，跑一次 data_incident，印出狀態與報告。

    python scripts/agent_smoke_test.py

0 次外部 API、0 次資料庫存取。只在這個程序裡把 AGENT_ENABLED 設為 1，不影響任何服務。
"""
import json
import os
import sys
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from agents.contracts import ToolCall, Turn          # noqa: E402
from agents.loop import InMemoryBudget, run_task     # noqa: E402
from agents.providers.fake import ScriptedProvider   # noqa: E402
from agents.snapshot import parse_snapshot, strict_json_loads   # noqa: E402

FIXTURE = os.path.join(ROOT, "tests", "agents", "fixtures", "data_incident_synthetic.json")


def _report(messages):
    ids = {}
    for m in reversed(messages):
        if m.get("role") == "tool":
            ids = {r["tool"]: r.get("evidence_id") for r in json.loads(m["content"])}
            break
    rep = {
        "status": "answer",
        "claims": [
            {"type": "dataset_stale", "params": {"dataset": "inst"}, "evidence_id": ids.get("get_freshness"), "asserted": True},
            {"type": "job_problem", "params": {"job": "premarket_report"}, "evidence_id": ids.get("get_job_health"), "asserted": True},
            {"type": "source_degraded", "params": {"source": "twse_web"}, "evidence_id": ids.get("get_source_health"), "asserted": True},
        ],
        "hypotheses": [{"text": "證交所網站連不上，法人資料因此沒更新", "evidence_ids": [ids.get("get_source_health")]}],
        "next_steps": ["確認證交所網站是否恢復"],
    }
    return Turn(text=json.dumps(rep, ensure_ascii=False))


def main() -> int:
    os.environ["AGENT_ENABLED"] = "1"
    with open(FIXTURE, "rb") as f:
        data = strict_json_loads(f.read(48_001), 48_000)   # 與正式解析同一套嚴格規則（重複 key、NaN 都拒收）
    if data.get("synthetic") is not True:
        print("拒絕：冒煙測試只吃合成快照")
        return 2
    # 合成資料的日期固定在 fixture 那天；時鐘也固定在當天台北 09:55，日期與公布時間檢查才會一致
    now = datetime(2026, 12, 7, 1, 55, tzinfo=timezone.utc)
    snap = parse_snapshot(json.dumps(data, ensure_ascii=False).encode("utf-8"), now=now)
    provider = ScriptedProvider([
        Turn(tool_calls=[ToolCall("c1", "get_freshness", "{}"), ToolCall("c2", "get_job_health", "{}"),
                         ToolCall("c3", "get_source_health", "{}")], finish_reason="tool_use"),
        _report,
    ])
    res = run_task(task_type="data_incident", goal="今天資料有沒有問題", snapshot=snap, provider=provider,
                   kill_switch=lambda: False, budget=InMemoryBudget(100_000))
    print(f"狀態：{res.status}（{res.reason}）  供應商呼叫 {res.provider_calls} 次、工具 {res.tool_calls} 次")
    if res.report:
        print(res.report["label"])
        for c in res.report["claims"]:
            print("・" + c["text"])
        for h in res.report["hypotheses"]:
            print("・" + h["text"])
        for s in res.report["next_steps"]:
            print("・" + s)
    return 0 if res.status == "SUCCEEDED" else 1


if __name__ == "__main__":
    sys.exit(main())
