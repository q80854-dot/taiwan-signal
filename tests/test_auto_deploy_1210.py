"""自動部署閘門（scripts/auto_deploy.py）測試：假的 GitHub API，不連網。"""
import datetime as dt
import importlib.util
import os

import pytest

_spec = importlib.util.spec_from_file_location(
    "auto_deploy", os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts", "auto_deploy.py"))
A = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(A)

TPE = A.TPE


def tpe(y, m, d, h, mi):
    return dt.datetime(y, m, d, h, mi, tzinfo=TPE)


def ok_runs():
    return [{"name": n, "status": "completed", "conclusion": "success", "started_at": "2026-12-10T01:00:00Z"}
            for n in ("pytest", "pip-audit", "bandit", "gitleaks")]


class FakeGH:
    def __init__(self, prs=None, runs=None, behind=0, admin=True, last_main="2026-12-11T05:00:00Z", files=None, mergeable=True):
        self.prs = prs if prs is not None else [pr(363)]
        self.runs, self.behind, self.admin, self.last_main = runs or ok_runs(), behind, admin, last_main
        self.files = files or [{"filename": "app.py"}]
        self.mergeable = mergeable
        self.merged, self.comments = [], []

    def call(self, method, path, body=None):
        if path == "/commits/main":
            return {"commit": {"committer": {"date": self.last_main}}}
        if path.startswith("/collaborators/"):
            return {"permission": "admin" if self.admin else "write"}
        if path.startswith("/compare/"):
            return {"behind_by": self.behind}
        if method == "GET" and path.startswith("/pulls/"):
            return {"mergeable": self.mergeable, "mergeable_state": "clean" if self.mergeable else "dirty"}
        if method == "PUT" and path.endswith("/merge"):
            self.merged.append((path, body))
            return {"merged": True}
        if method == "POST" and path.endswith("/comments"):
            self.comments.append((path, body["body"]))
            return {}
        raise AssertionError(path)

    def pages(self, path):
        if path.startswith("/pulls?"):
            return self.prs
        if path.endswith("/events"):
            return [{"event": "labeled", "label": {"name": "auto-deploy"}, "actor": {"login": "owner"}}]
        if path.endswith("/check-runs"):
            return self.runs
        if path.endswith("/comments"):
            return [{"body": b} for _, b in self.comments]
        if path.endswith("/files"):
            return self.files
        raise AssertionError(path)


def pr(n, labels=("auto-deploy",), user="owner", draft=False):
    return {"number": n, "head": {"sha": f"sha{n}"}, "labels": [{"name": l} for l in labels], "user": {"login": user}, "draft": draft}


HOL = {2026: {"2026-12-25"}}


def test_window_rules():
    assert A.window(tpe(2026, 12, 11, 14, 20), HOL)[0]          # 週五 14:20 可以
    assert A.window(tpe(2026, 12, 11, 15, 45), HOL)[0]
    assert not A.window(tpe(2026, 12, 11, 15, 46), HOL)[0]      # 15:46 起不再開始
    assert not A.window(tpe(2026, 12, 11, 14, 19), HOL)[0]
    assert not A.window(tpe(2026, 12, 10, 21, 48), HOL)[0]      # 交易日晚上（今晚的情況）不行
    assert A.window(tpe(2026, 12, 12, 21, 48), HOL)[0]          # 週六任何時間
    assert A.window(tpe(2026, 12, 25, 9, 0), HOL)[0]            # 休市表上的假日
    assert not A.window(tpe(2027, 1, 4, 9, 0), HOL)[0]          # 休市表沒有當年：平日當交易日（保守）


def test_holidays_parsed_from_config():
    h = A.holidays(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "config.py"))
    assert "2026-01-01" in h[2026] and "2026-10-09" in h[2026]


def test_merges_when_everything_ok():
    g = FakeGH()
    assert A.run(g, tpe(2026, 12, 11, 14, 30), HOL) == "merged:363"
    assert g.merged == [("/pulls/363/merge", {"merge_method": "squash", "sha": "sha363"})]


def test_only_one_pr_per_run():
    g = FakeGH(prs=[pr(1), pr(2)])
    assert A.run(g, tpe(2026, 12, 11, 14, 30), HOL) == "merged:1" and len(g.merged) == 1


@pytest.mark.parametrize("kw,expect", [
    (dict(), "outside_window"),
])
def test_outside_window_does_nothing(kw, expect):
    g = FakeGH(**kw)
    assert A.run(g, tpe(2026, 12, 11, 10, 0), HOL) == expect and not g.merged


def test_cooldown_after_recent_main_change():
    g = FakeGH(last_main="2026-12-11T06:25:00Z")  # 14:25 台北
    assert A.run(g, tpe(2026, 12, 11, 14, 30), HOL) == "cooldown" and not g.merged


@pytest.mark.parametrize("runs,why", [
    ([r for r in ok_runs() if r["name"] != "pytest"], "沒有 pytest"),
    ([dict(r, conclusion="failure") if r["name"] == "pytest" else r for r in ok_runs()], "pytest 失敗"),
    ([dict(r, status="in_progress", conclusion=None) if r["name"] == "pip-audit" else r for r in ok_runs()], "pip-audit 還在跑"),
    (ok_runs() + [{"name": "other", "status": "completed", "conclusion": "failure", "started_at": "x"}], "其他檢查失敗"),
])
def test_ci_must_be_green(runs, why):
    g = FakeGH(runs=runs)
    assert A.run(g, tpe(2026, 12, 11, 14, 30), HOL) == "none_ready" and not g.merged, why


def test_advisory_failures_do_not_block_and_latest_rerun_counts():
    runs = [dict(r, conclusion="failure") if r["name"] == "bandit" else r for r in ok_runs()]
    runs.append({"name": "pytest", "status": "completed", "conclusion": "failure", "started_at": "2026-12-09T00:00:00Z"})  # 舊的一次失敗
    g = FakeGH(runs=runs)
    assert A.run(g, tpe(2026, 12, 11, 14, 30), HOL) == "merged:363"


def test_label_must_come_from_admin():
    g = FakeGH(admin=False)
    assert A.run(g, tpe(2026, 12, 11, 14, 30), HOL) == "none_ready" and not g.merged


def test_behind_main_is_not_merged_and_comments_once():
    g = FakeGH(behind=3)
    for _ in range(2):
        assert A.run(g, tpe(2026, 12, 11, 14, 30), HOL) == "none_ready"
    assert not g.merged and len(g.comments) == 1 and "Update branch" in g.comments[0][1]


def test_dependabot_behind_asks_for_rebase():
    g = FakeGH(prs=[pr(316, user="dependabot[bot]")], behind=1)
    A.run(g, tpe(2026, 12, 12, 10, 0), HOL)
    assert g.comments and "@dependabot rebase" in g.comments[0][1]


def test_draft_hold_and_workflow_changes_are_skipped():
    assert A.run(FakeGH(prs=[pr(1, draft=True)]), tpe(2026, 12, 12, 10, 0), HOL) == "none_ready"
    assert A.run(FakeGH(prs=[pr(1, labels=("auto-deploy", "hold"))]), tpe(2026, 12, 12, 10, 0), HOL) == "none_ready"
    g = FakeGH(files=[{"filename": ".github/workflows/tests.yml"}])
    assert A.run(g, tpe(2026, 12, 12, 10, 0), HOL) == "none_ready" and not g.merged and g.comments


def test_not_mergeable_is_skipped():
    assert A.run(FakeGH(mergeable=False), tpe(2026, 12, 12, 10, 0), HOL) == "none_ready"


def test_no_labeled_pr():
    assert A.run(FakeGH(prs=[pr(5, labels=())]), tpe(2026, 12, 12, 10, 0), HOL) == "none"


def test_dry_run_never_merges():
    g = FakeGH()
    assert A.run(g, tpe(2026, 12, 11, 14, 30), HOL, dry=True) == "would_merge:363" and not g.merged and not g.comments
