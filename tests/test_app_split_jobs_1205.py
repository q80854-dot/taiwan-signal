"""2026-12-05 app.py 拆分第二階段：排程工作本體搬到 scheduled_jobs.py。守住三件事：
1. scheduled_jobs 不 import app（app 是組裝點；反向依賴會變成循環匯入）。
2. app 重新匯出的名稱和 scheduled_jobs 裡的是同一個物件（站主手動觸發端點、health.py 讀 app.scheduler 都照舊）。
3. setup_scheduler 仍在 app.py，用到的工作都找得到。"""
import ast
import inspect
import os

import app
import scheduled_jobs

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_scheduled_jobs_does_not_import_app():
    tree = ast.parse(open(os.path.join(ROOT, "scheduled_jobs.py"), encoding="utf-8").read())
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            assert all(a.name.split(".")[0] != "app" for a in n.names), ast.dump(n)
        if isinstance(n, ast.ImportFrom):
            assert (n.module or "").split(".")[0] != "app", ast.dump(n)


def test_reexports_are_same_objects():
    tree = ast.parse(open(os.path.join(ROOT, "scheduled_jobs.py"), encoding="utf-8").read())
    defined = [n.name for n in tree.body if isinstance(n, ast.FunctionDef)]
    assert len(defined) > 60
    for name in defined:
        assert getattr(app, name) is getattr(scheduled_jobs, name), name
    for name in ("scheduler", "SCHEDULER_OK", "TZ_TAIPEI", "_HEALTH_WATCH_KEY", "_MISSED_QUIET", "_ADDON_SLOTS"):
        assert getattr(app, name) is getattr(scheduled_jobs, name), name


def test_setup_scheduler_stays_in_app_and_references_resolve():
    assert app.setup_scheduler.__module__ == "app"
    assert app.job_positions_warm.__module__ == "app"          # 依賴持倉路由快取，留在 app.py
    src = inspect.getsource(app.setup_scheduler)
    used = {n.id for n in ast.walk(ast.parse(src)) if isinstance(n, ast.Name) and n.id.startswith("job_")}
    assert len(used) > 40
    for name in used:
        assert callable(getattr(app, name, None)), name


def test_logger_name_unchanged():
    """Render 日誌格式含 %(name)s；拆分後排程工作的日誌名稱仍是 app。"""
    assert scheduled_jobs.logger.name == "app"
