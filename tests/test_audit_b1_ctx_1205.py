"""2026-12-05 全系統稽核第 1 批 NEW-14：會員研究額度的「只用快取」要帶進執行緒池裡的背景工作。"""
from concurrent.futures import ThreadPoolExecutor

import app as app_module
import finmind_data as fm


def _flags():
    return fm._RESEARCH.get(), fm._CACHE_ONLY.get()


def test_cache_only_reaches_pool_worker():
    with ThreadPoolExecutor(max_workers=2) as pool:
        got = fm.research_call(lambda: fm.research_submit(pool, _flags).result(), cache_only=True)
    assert got == (True, True)


def test_normal_member_pool_worker_not_restricted():
    with ThreadPoolExecutor(max_workers=2) as pool:
        got = fm.research_call(lambda: fm.research_submit(pool, _flags).result(), cache_only=False)
    assert got == (True, False)


def test_nested_submit_keeps_restriction():
    with ThreadPoolExecutor(max_workers=3) as pool:
        inner = lambda: fm.research_submit(pool, _flags).result()          # noqa: E731
        got = fm.research_call(lambda: fm.research_submit(pool, inner).result(), cache_only=True)
    assert got == (True, True)


def test_old_bug_reproduced_without_helper():
    """對照：直接 pool.submit(research_call, …) 會遺失 cache_only（這是修正前的寫法）。"""
    with ThreadPoolExecutor(max_workers=2) as pool:
        got = fm.research_call(lambda: pool.submit(fm.research_call, _flags).result(), cache_only=True)
    assert got == (True, False)


def test_all_research_pools_use_helper():
    for mod in (fm, app_module):
        src = open(mod.__file__, encoding="utf-8").read()
        assert "submit(research_call" not in src.replace("pool.submit(research_call, fn, *a, cache_only", "")
        assert "submit(_f.research_call" not in src
    assert "research_submit(_POOL, fn, code)" in open(fm.__file__, encoding="utf-8").read()


def test_app_rsubmit_carries_cache_only_into_pool():
    """實際經過 app._rsubmit 與 app 的執行緒池（不是只比對原始碼）。"""
    got = fm.research_call(lambda: app_module._rsubmit(_flags).result(timeout=10), cache_only=True)
    assert got == (True, True)
    got = fm.research_call(lambda: app_module._rsubmit(_flags).result(timeout=10), cache_only=False)
    assert got == (True, False)
