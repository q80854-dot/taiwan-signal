"""證據：canonical JSON → sha256；evidence_id 由伺服器產生（模型無法偽造）。"""
from __future__ import annotations

import hashlib
import json
from typing import Any, Dict, Optional

from .contracts import Evidence


def canonical(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(obj: Any) -> str:
    return hashlib.sha256(canonical(obj).encode("utf-8")).hexdigest()


class EvidenceStore:
    """單一 run 的證據庫（G1 在記憶體；G2 寫 agent_artifacts）。"""

    def __init__(self, run_id: str):
        self.run_id = run_id
        self._by_id: Dict[str, Evidence] = {}

    def record(self, tool: str, data: Dict[str, Any], data_class: str) -> Evidence:
        text = canonical(data)
        dg = hashlib.sha256(text.encode("utf-8")).hexdigest()
        eid = "ev_" + hashlib.sha256(f"{self.run_id}|{tool}|{dg}".encode("utf-8")).hexdigest()[:16]
        ev = Evidence(evidence_id=eid, tool=tool, digest_sha256=dg, data_json=text, data_class=data_class)
        self._by_id[eid] = ev
        return ev

    def get(self, evidence_id: Any) -> Optional[Evidence]:
        return self._by_id.get(evidence_id) if isinstance(evidence_id, str) else None

    def latest_for_tool(self, tool: str) -> Optional[Evidence]:
        found = [e for e in self._by_id.values() if e.tool == tool]
        return found[-1] if found else None

    def tools(self):
        return {e.tool for e in self._by_id.values()}

    def summary(self):
        return [{"evidence_id": e.evidence_id, "tool": e.tool, "digest_sha256": e.digest_sha256}
                for e in self._by_id.values()]
