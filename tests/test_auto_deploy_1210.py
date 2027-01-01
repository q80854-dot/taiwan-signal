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
            for n in ("pytest", "pip-audit", "browser", "bandit", "gitleaks")]


class FakeGH:
    def __init__(self, prs=None, runs=None, behind=0, admin=True, last_main="2026-12-11T05:00:00Z", files=None, mergeable=True,
                 label_at="2026-12-10T01:00:00Z", pushes=None):
        self.prs = prs if prs is not None else [pr(363)]
        self.runs, self.behind, self.admin, self.last_main = runs or ok_runs(), behind, admin, last_main
        self.files = files or [{"filename": "app.py"}]
        self.mergeable = mergeable
        self.merged, self.comments = [], []
        self.late = {}                       # 檢查期間才變的欄位（標籤、版本…）
        self.label_at = label_at
        # 預設：每個 PR 的分支在加標籤前（00:00Z）推送過一次，推送的版本就是 head
        self.pushes = pushes if pushes is not None else [
            {"type": "PushEvent", "created_at": "2026-12-10T00:00:00Z",
             "payload": {"ref": f"refs/heads/b{p['number']}", "head": p["head"]["sha"]}} for p in self.prs]

    def call(self, method, path, body=None):
        if path == "/commits/main":
            return {"commit": {"committer": {"date": self.last_main}}}
        if path.startswith("/collaborators/"):
            return {"permission": "admin" if self.admin else "write"}
        if path.startswith("/compare/"):
            return {"behind_by": self.behind}
        if method == "GET" and path.startswith("/pulls/"):
            p = next(x for x in self.prs if str(x["number"]) == path.split("/")[2])
            return {**p, "state": "open", "mergeable": self.mergeable, "mergeable_state": "clean" if self.mergeable else "dirty", **self.late}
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
        if path == "/events":
            return self.pushes
        if path.endswith("/events"):
            return [{"event": "labeled", "label": {"name": "auto-deploy"}, "actor": {"login": "owner"},
                     "created_at": self.label_at}]
        if path.endswith("/check-runs"):
            return self.runs
        if path.endswith("/comments"):
            return [{"body": b} for _, b in self.comments]
        if path.endswith("/files"):
            return self.files
        raise AssertionError(path)


def pr(n, labels=("auto-deploy",), user="owner", draft=False, fork=False):
    return {"number": n, "head": {"sha": f"sha{n}", "ref": f"b{n}",
                                  "repo": {"full_name": "evil/taiwan-signal" if fork else "q/taiwan-signal"}},
            "base": {"ref": "main", "repo": {"full_name": "q/taiwan-signal"}},
            "labels": [{"name": l} for l in labels], "user": {"login": user}, "draft": draft}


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


@pytest.mark.parametrize("late", [
    {"labels": [{"name": "auto-deploy"}, {"name": "hold"}]}, {"labels": []}, {"draft": True}, {"state": "closed"},
    {"head": {"sha": "newer"}}, {"base": {"ref": "other"}}])
def test_state_is_read_again_right_before_merging(late):
    """1/2：列出清單之後、合併之前，站主加了 hold、拿掉標籤或有新推送，就不合併。"""
    g = FakeGH()
    g.late = late
    A.run(g, tpe(2026, 12, 11, 14, 30), HOL)
    assert g.merged == []


def test_label_put_back_by_someone_else_is_not_the_same_approval():
    g, n = FakeGH(), []
    real = g.pages

    def pages(path):
        if path.endswith("/events") and path != "/events":
            n.append(1)
            if len(n) > 1:
                g.label_at = "2026-12-11T06:29:00Z"
        return real(path)
    g.pages = pages
    A.run(g, tpe(2026, 12, 11, 14, 30), HOL)
    assert g.merged == [] and len(n) > 1


def test_no_labeled_pr():
    assert A.run(FakeGH(prs=[pr(5, labels=())]), tpe(2026, 12, 12, 10, 0), HOL) == "none"


def test_dry_run_never_merges():
    g = FakeGH()
    assert A.run(g, tpe(2026, 12, 11, 14, 30), HOL, dry=True) == "would_merge:363" and not g.merged and not g.comments


# ── 2026-12-24 黑帽審查：批准要綁定程式碼版本 ──
NOW = None


def _now():
    return tpe(2026, 12, 11, 14, 30)


def test_push_after_label_is_not_merged():
    """攻擊：站主看過加標籤後，有人在部署時段前再推一個新提交。"""
    g = FakeGH(pushes=[
        {"type": "PushEvent", "created_at": "2026-12-10T00:00:00Z", "payload": {"ref": "refs/heads/b363", "head": "old"}},
        {"type": "PushEvent", "created_at": "2026-12-10T02:00:00Z", "payload": {"ref": "refs/heads/b363", "head": "sha363"}}])
    assert A.run(g, _now(), HOL) == "none_ready"
    assert not g.merged and "重新加上" in g.comments[0][1]


def test_label_after_last_push_is_merged():
    g = FakeGH()
    assert A.run(g, _now(), HOL) == "merged:363"


def test_old_ci_commit_pushed_after_label_still_blocked():
    """攻擊：把別處早就跑過 CI 的提交推上來（CI 時間比標籤早），推送事件的時間仍在標籤之後。"""
    g = FakeGH(runs=[dict(r, started_at="2026-12-09T00:00:00Z") for r in ok_runs()], pushes=[
        {"type": "PushEvent", "created_at": "2026-12-10T03:00:00Z", "payload": {"ref": "refs/heads/b363", "head": "sha363"}}])
    assert A.run(g, _now(), HOL) == "none_ready" and not g.merged


def test_missing_or_lagging_push_event_fails_closed():
    assert A.run(FakeGH(pushes=[]), _now(), HOL) == "none_ready"
    lag = FakeGH(pushes=[{"type": "PushEvent", "created_at": "2026-12-10T00:00:00Z",
                          "payload": {"ref": "refs/heads/b363", "head": "something-else"}}])
    assert A.run(lag, _now(), HOL) == "none_ready" and not lag.merged
    other = FakeGH(pushes=[{"type": "PushEvent", "created_at": "2026-12-10T00:00:00Z",
                            "payload": {"ref": "refs/heads/other", "head": "sha363"}}])
    assert A.run(other, _now(), HOL) == "none_ready"


def test_fork_pr_never_auto_deploys():
    g = FakeGH(prs=[pr(363, fork=True)])
    assert A.run(g, _now(), HOL) == "none_ready"
    assert not g.merged and "fork" in g.comments[0][1]


def test_commit_date_is_ignored():
    """提交上的日期可以偽造：只看 GitHub 伺服器的推送事件時間。"""
    src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts", "auto_deploy.py"),
               encoding="utf-8").read()
    body = src.split("def label_binds_head")[1].split("\ndef ")[0]
    assert "PushEvent" in body and "committer" not in body and "started_at" not in body
