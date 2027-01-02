"""總帳 282（2027-01-02）記憶體瘦身：分析師共識快取補上寬鬆上限與淘汰。
只測記憶體行為，不連 Yahoo（未命中就跟 TTL 到期一樣重抓，不影響使用）。"""
import data_fetcher as D


def _restore():
    D._ANALYST_CACHE.clear()


def test_analyst_cache_has_cap_and_evicts_oldest():
    _restore()
    try:
        # 塞遠超過上限的筆數，時間戳遞增（越後面越新）
        for i in range(D._ANALYST_CACHE_MAX + 200):
            D._analyst_put(f"T{i:04d}", float(i), {"n_analysts": 3})
        # 永遠不超過上限
        assert len(D._ANALYST_CACHE) <= D._ANALYST_CACHE_MAX
        # 被丟掉的是最舊的：最後塞進去的那批（最新）一定還在
        newest = f"T{D._ANALYST_CACHE_MAX + 199:04d}"
        assert newest in D._ANALYST_CACHE
        # 最舊的一批一定已被淘汰
        assert "T0000" not in D._ANALYST_CACHE
    finally:
        _restore()


def test_analyst_put_below_cap_keeps_everything():
    _restore()
    try:
        for i in range(50):
            D._analyst_put(f"S{i:04d}", float(i), None)
        assert len(D._ANALYST_CACHE) == 50
        # 值照實存（含失敗的 None）
        assert D._ANALYST_CACHE["S0000"] == (0.0, None)
    finally:
        _restore()
