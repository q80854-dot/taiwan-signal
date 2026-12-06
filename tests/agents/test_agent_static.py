"""A30、A31、A37：agents/ 的 import 邊界（靜態檢查，不執行程式）。"""
import ast
import os

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
AGENTS = os.path.join(ROOT, "agents")

FORBIDDEN = {
    # A37：G1 不得有任何網路／SDK
    "requests", "httpx", "urllib", "urllib3", "socket", "http", "aiohttp", "anthropic", "openai",
    "google", "ssl", "smtplib", "ftplib", "subprocess", "multiprocessing",
    # A30／A31：不碰推播、正式掃描、Champion、DB
    "telegram_bot", "delivery", "scanner", "signal_engine", "risk_manager", "app", "scheduled_jobs",
    "state_store", "db", "psycopg2", "sqlite3", "members", "config", "strategy_version", "jobrun",
}
ALLOWED_PROJECT = {"freshness"}          # 只取 DATASETS 常數


def _py_files():
    for d, _, files in os.walk(AGENTS):
        for f in files:
            if f.endswith(".py"):
                yield os.path.join(d, f)


def _imports(path):
    tree = ast.parse(open(path, encoding="utf-8").read(), path)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                yield a.name.split(".")[0], node.lineno
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0 and node.module:
                yield node.module.split(".")[0], node.lineno
        elif isinstance(node, ast.Call):
            fn = node.func
            if isinstance(fn, ast.Name) and fn.id in ("__import__", "exec", "eval", "compile", "import_module"):
                yield "<dynamic:" + fn.id + ">", node.lineno
            elif isinstance(fn, ast.Attribute) and fn.attr in ("__import__", "import_module"):
                yield "<dynamic:" + fn.attr + ">", node.lineno


def test_agents_has_no_forbidden_imports():
    bad = []
    for p in _py_files():
        for mod, line in _imports(p):
            if mod in FORBIDDEN or mod.startswith("<dynamic"):
                bad.append(f"{os.path.relpath(p, ROOT)}:{line} {mod}")
    assert not bad, bad


def test_agents_project_imports_are_whitelisted():
    import sys
    stdlib = set(sys.stdlib_module_names)
    extra = []
    for p in _py_files():
        for mod, line in _imports(p):
            if mod in stdlib or mod == "__future__" or mod in ALLOWED_PROJECT:
                continue
            extra.append(f"{os.path.relpath(p, ROOT)}:{line} {mod}")
    assert not extra, extra


def test_importing_agents_does_not_pull_production_modules():
    import subprocess
    import sys
    code = ("import sys; import agents.loop, agents.providers.fake; "
            "bad = [m for m in ('scanner','signal_engine','risk_manager','telegram_bot','delivery','app',"
            "'requests','httpx','anthropic','state_store','config') if m in sys.modules]; print(','.join(bad))")
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "", out.stdout


def test_job_labels_match_jobrun_expected():
    import jobrun
    from agents.snapshot import JOB_LABELS
    assert set(JOB_LABELS) == set(jobrun.EXPECTED)


def test_dataset_labels_follow_freshness():
    import freshness
    from agents.snapshot import DATASET_LABELS
    assert set(DATASET_LABELS) == {d[0] for d in freshness.DATASETS}
    # 合成快照、冒煙腳本與測試依賴的代碼必須真的存在（來源若刪掉這些代碼要立刻知道）
    assert {"tse_quote", "inst", "margin", "intraday", "otc_quote", "foreign", "taifex",
            "foreign_holding", "scan"} <= set(DATASET_LABELS)


def test_config_hash_unchanged():
    """A13／A31：Champion 設定雜湊不變（完整雜湊與 _TRACKED 內容由 test_champion_freeze 對照快照）。"""
    import strategy_version
    assert strategy_version.config_hash().startswith("f233cd85a876")
