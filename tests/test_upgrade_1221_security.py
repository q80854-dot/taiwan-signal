"""12/21 外部審查 S03（後台第二層狀態照實顯示）與 S10（AI 與正式策略隔離的靜態保證）。"""
import ast
import os

import pytest

import admin_auth
import health
import protect

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.mark.parametrize("required,pw,status,must", [
    (False, "", "ok", "未啟用"),
    (False, "longenough123", "ok", "未啟用"),
    (True, "longenough123", "ok", "已啟用"),
    (True, "", "fail", "已鎖住"),
])
def test_admin_layer_reports_actual_state(monkeypatch, required, pw, status, must):
    monkeypatch.setattr(admin_auth, "REQUIRED", required)
    monkeypatch.setenv("ADMIN_PASSWORD", pw)
    st, detail = health._admin_layer()
    assert st == status and must in detail
    assert not protect._SENSITIVE.search(detail)      # 不會被外洩攔截換掉
    if not required:
        assert "需另外輸入" not in detail and "鎖死" not in detail and "鎖住" not in detail


# 正式策略模組不得 import LLM／AI 報告／代理原型（LLM 不能影響正式訊號）
_STRATEGY = ["scanner.py", "signal_engine.py", "risk_manager.py", "strategy_version.py", "learning_model.py", "shadow.py"]
_FORBIDDEN = {"llm", "reports", "agents"}


@pytest.mark.parametrize("fn", _STRATEGY)
def test_strategy_modules_do_not_import_llm(fn):
    tree = ast.parse(open(os.path.join(ROOT, fn), encoding="utf-8").read())
    bad = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            bad += [a.name for a in node.names if a.name.split(".")[0] in _FORBIDDEN]
        elif isinstance(node, ast.ImportFrom) and node.module and node.module.split(".")[0] in _FORBIDDEN:
            bad.append(node.module)
    assert not bad, f"{fn} 不可引用 {bad}"
