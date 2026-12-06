"""受治理的研究 Agent（G1：離線原型）。

站主 2026-12-05 核准 G1：只在 agents/ 內新增程式，純離線（假供應商＋合成快照），
0 次外部 API、0 次資料庫存取、不改任何既有檔案、不碰 Champion。
設計與驗收見 docs/agents/（AGENT_PROPOSAL.md、AGENT_ACCEPTANCE_MATRIX.md）。

本套件刻意**不** import requests／httpx／urllib／socket／anthropic，也不 import
scanner、signal_engine、risk_manager、telegram_bot、delivery（tests/agents/test_static.py 把關）。
"""

AGENT_VERSION = "g1-0.1"
POLICY_VERSION = "policy-g1-1"
