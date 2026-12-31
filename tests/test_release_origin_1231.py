"""12/31 升級來源核對：走過 PR、檢查全過、內容相同才算通過；查不到不當成通過，也不冤枉。"""
import copy

import pytest

import control_room as cr
import release_origin as ro
import scheduled_jobs as sj
from state_store import store

SHA, HEAD, REPO = "a" * 40, "b" * 40, "o/r"


def _run(name, con="success", st="completed", app="github-actions"):
    return {"name": name, "status": st, "conclusion": con if st == "completed" else None, "app": {"slug": app}}


@pytest.fixture
def gh():
    d = {f"{REPO}/commits/{SHA}/pulls": [{"number": 7, "merged_at": "2026-12-31T00:00:00Z", "merge_commit_sha": SHA, "base": {"ref": "main"}, "head": {"sha": HEAD}}],
         f"{REPO}/commits/{HEAD}/check-runs?per_page=100": {"total_count": 5, "check_runs": [_run(n) for n in ro.NEED] + [_run("bandit", "neutral")]},
         f"{REPO}/commits/{SHA}": {"commit": {"tree": {"sha": "t1"}}}, f"{REPO}/commits/{HEAD}": {"commit": {"tree": {"sha": "t1"}}}}
    return copy.deepcopy(d)


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    def wipe():
        for k in store.list_meta_prefix(ro.PREFIX)[1]:
            store.delete_meta(k)
        store.release_notice("alert:" + ro.PREFIX + SHA[:12])
    wipe()
    monkeypatch.setenv("RENDER_GIT_COMMIT", SHA)
    monkeypatch.setenv("RENDER_GIT_REPO_SLUG", REPO)
    yield
    wipe()


def _s(gh):
    return ro.check(SHA, REPO, gh.__getitem__)


CK = f"{REPO}/commits/{HEAD}/check-runs?per_page=100"


def test_normal_release_passes(gh):
    assert _s(gh) == {"s": "ok", "d": "經過 PR 合併，檢查全過，內容相同", "pr": 7}


@pytest.mark.parametrize("edit,s,word", [
    (lambda g: g[CK]["check_runs"][0].update(conclusion="failure"), "fail", "pytest"),
    (lambda g: g[CK]["check_runs"].pop(1), "unk", "沒有全部讀到"),
    (lambda g: (g[CK]["check_runs"].pop(1), g[CK].update(total_count=4)), "none", "browser"),
    (lambda g: g[CK]["check_runs"][0].update(app={"slug": "someone"}), "none", "pytest"),
    (lambda g: g[CK]["check_runs"][0].update(conclusion="skipped"), "none", "pytest"),
    (lambda g: g[CK]["check_runs"][0].update(status="in_progress", conclusion=None), "unk", "還沒跑完"),
    (lambda g: g[f"{REPO}/commits/{SHA}"]["commit"]["tree"].update(sha="t2"), "fail", "不同"),
    (lambda g: g[f"{REPO}/commits/{SHA}/pulls"][0].update(merged_at=None), "none", "直接改 main"),
    (lambda g: g[f"{REPO}/commits/{SHA}/pulls"][0].update(merge_commit_sha="c" * 40), "none", "直接改 main"),
    (lambda g: g.update({f"{REPO}/commits/{SHA}/pulls": [{"x": 1, "merged_at": "y"}]}), "unk", "欄位"),
])
def test_each_way_it_can_go_wrong(gh, edit, s, word):
    edit(gh)
    r = _s(gh)
    assert r["s"] == s and word in r["d"], r


def test_unreachable_is_unsure_and_gives_up_after_a_while():
    def down(_):
        raise ro.Unsure("連不上 GitHub")
    assert all(ro.run(down)["s"] == "unk" for _ in range(ro.TRIES))
    assert ro.run(down) is None and cr.release_block(SHA[:12]) == "", "查不到不當成有問題"


def test_rate_limit_waits_as_told_and_never_uses_up_the_tries(gh):
    def busy(_):
        raise ro.Busy(900)
    t = 1_000_000.0
    for i in range(ro.TRIES + 3):
        r = ro.run(busy, t)
        assert (r["s"], r["tries"]) == ("unk", 0) and "限制查詢" in r["d"]
        assert ro.run(busy, t + 800) is None, "還沒到時間不可再問"
        t += 900
    assert ro.run(gh.__getitem__, t)["s"] == "ok"


def test_rate_limit_stops_after_a_week_and_does_not_forget_the_first_miss(gh):
    def busy(_):
        raise ro.Busy(900)
    miss = {**gh, f"{REPO}/commits/{SHA}/pulls": []}
    assert ro.run(miss.__getitem__, 1000.0)["s"] == "none"
    r = ro.run(busy, 3000.0)
    assert r["s"] == "none" and cr.release_block(SHA[:12]) == "", "被限流不可算成第二次找不到"
    assert ro.run(busy, 1000.0 + ro.GIVE_UP + 1) is None
    assert ro.run(miss.__getitem__, 5000.0)["s"] == "fail"


@pytest.mark.parametrize("code,h,wait", [(429, {}, 3600), (429, {"Retry-After": "5"}, 600), (429, {"Retry-After": "900"}, 900),
                                         (403, {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "1"}, 600), (429, {"Retry-After": "999999"}, 7200)])
def test_reads_the_wait_from_github(monkeypatch, code, h, wait):
    import requests
    r = requests.Response(); r.status_code = code; r.headers.update(h)
    monkeypatch.setattr(requests, "get", lambda *a, **k: r)
    with pytest.raises(ro.Busy) as e:
        ro._get("o/r/commits/x")
    assert e.value.wait == wait
    r.status_code, r.headers = 403, requests.structures.CaseInsensitiveDict()
    with pytest.raises(ro.Unsure) as e:
        ro._get("o/r/commits/x")
    assert not isinstance(e.value, ro.Busy)


def test_optional_token_goes_only_to_github_and_never_into_results(monkeypatch):
    import requests
    seen = []

    def get(url, headers, **k):
        seen.append((url, headers.get("Authorization"), k["allow_redirects"]))
        r = requests.Response(); r.status_code = 401
        return r
    monkeypatch.setattr(requests, "get", get)
    monkeypatch.setenv("GITHUB_READ_TOKEN", " tok123 ")
    r = ro.run(None, 1000.0)
    assert seen == [(f"https://api.github.com/repos/{REPO}/commits/{SHA}/pulls", "Bearer tok123", False)]
    assert r["s"] == "unk" and "權杖" in r["d"] and "tok123" not in repr(r)
    monkeypatch.delenv("GITHUB_READ_TOKEN")
    ro.run(None, 9000.0)
    assert seen[1][1] is None


def test_direct_push_needs_two_looks_then_alerts_once_and_blocks_auto(gh, monkeypatch):
    gh[f"{REPO}/commits/{SHA}/pulls"] = []
    monkeypatch.setattr(ro, "_get", gh.__getitem__)
    sent, up = [], [RuntimeError, False, True]

    def tell(t, *a, **k):
        x = up.pop(0)
        if x is RuntimeError:
            raise x
        sent.append((t, k))
        return x
    monkeypatch.setattr(sj, "_notify_owner", tell)
    monkeypatch.setattr(sj, "_job_failed", lambda *a, **k: None)
    sj.job_release_origin()
    assert not sent and cr.release_block(SHA[:12]) == ""
    sj.job_release_origin()                                   # 第一次通知時出錯
    sj.job_release_origin()                                   # 第二次沒有送到
    sj.job_release_origin()                                   # 補送
    sj.job_release_origin()
    assert len(sent) == 2 and sent[0][1]["private"] and "Rollback" in sent[1][0]
    assert "來源核對" in cr.release_block(SHA[:12]) and "來源核對" in cr.release_block(check=True)


def test_done_versions_do_not_ask_again_and_show_in_the_panel(gh):
    assert ro.run(gh.__getitem__)["s"] == "ok"
    assert ro.run(lambda p: pytest.fail("不該再連線")) is None
    store.set_meta("deploy_seen:" + SHA[:12], {"at": 1.0})
    try:
        x = next(i for i in cr.upgrades(50)["list"] if i["ver"] == SHA[:12])
        assert x["src"] == {"s": "ok", "d": "經過 PR 合併，檢查全過，內容相同", "pr": 7}
    finally:
        store.delete_meta("deploy_seen:" + SHA[:12])


def test_local_run_does_nothing(monkeypatch):
    monkeypatch.delenv("RENDER_GIT_COMMIT")
    assert ro.run(lambda p: pytest.fail("不該連線")) is None
