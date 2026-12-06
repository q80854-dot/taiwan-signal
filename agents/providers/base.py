"""供應商介面（PROPOSAL P4：指定單一供應商、不自動改用其他家）。

各家 SDK 的 adapter（G2 以後才寫）都要把回應轉成 contracts.Turn，並把錯誤轉成下面的例外。
`transient=True` 的錯誤 loop 最多重試一次；其他錯誤直接 FAILED(provider_error)。
"""
from __future__ import annotations

from typing import Any, Dict, List, Protocol

from ..contracts import Turn


class ProviderError(Exception):
    transient = False


class ProviderTimeout(ProviderError):
    transient = True


class RateLimited(ProviderError):
    transient = True


class ServerError(ProviderError):
    transient = True


class BadResponse(ProviderError):
    transient = False


class Provider(Protocol):
    name: str
    external: bool          # True＝會把資料送出本機（需要 policy 核准供應商與資料類別）

    def next_turn(self, messages: List[Dict[str, Any]], tools: List[Dict[str, Any]], timeout: float) -> Turn:
        ...
