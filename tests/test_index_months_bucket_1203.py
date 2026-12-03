"""2026-12-03 資安稽核：/api/index/history 的月數只允許固定幾種，避免逐一要 1～24 個月放大官方請求。"""
import data_fetcher as df


def test_bucket():
    assert [df.index_months_bucket(m) for m in (0, 1, 2, 3, 4, 7, 12, 13, 14, 15, 99, "x")] == \
        [1, 1, 2, 3, 6, 12, 12, 14, 14, 24, 24, 12]
    assert len({df.index_months_bucket(m) for m in range(1, 25)}) == 7
