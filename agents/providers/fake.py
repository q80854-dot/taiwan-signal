"""離線假供應商：照劇本回應，並記錄每次收到的 payload（測試用來檢查外送內容）。"""
from __future__ import annotations

import copy
import json
import threading
from typing import Any, Callable, Dict, List, Optional, Sequence, Union

from ..contracts import Turn
from .base import BadResponse

Step = Union[Turn, BaseException, Callable[[List[Dict[str, Any]]], Turn]]


class ScriptedProvider:
    """劇本的每一步可以是：一個 Turn、一個要拋出的例外，或一個「看 messages 決定回應」的函式。

    劇本用完還被呼叫 → BadResponse（不會自己編回應）。
    """

    def __init__(self, script: Sequence[Step], *, name: str = "fake", external: bool = False,
                 on_call: Optional[Callable[[], None]] = None):
        self.name = name
        self.external = external
        self._script = list(script)
        self._on_call = on_call
        self._lock = threading.Lock()
        self.calls = 0
        self.payloads: List[str] = []
        self.timeouts: List[float] = []

    def next_turn(self, messages, tools, timeout):
        with self._lock:
            self.calls += 1
            self.payloads.append(json.dumps({"messages": messages, "tools": tools}, ensure_ascii=False, default=str))
            self.timeouts.append(timeout)
            step = self._script.pop(0) if self._script else None
        if self._on_call is not None:
            self._on_call()
        if step is None:
            raise BadResponse("script_exhausted")
        if isinstance(step, BaseException):
            raise step
        if callable(step) and not isinstance(step, Turn):
            return step(copy.deepcopy(messages))
        return copy.deepcopy(step)
