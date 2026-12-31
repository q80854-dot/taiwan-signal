"""慢請求紀錄（12/31）：超過 2 秒記一行路由模板，同一支 5 分鐘最多一行。"""
import logging

import mem_watch as mw


def test_slow_request_is_logged_once_per_gap(monkeypatch, caplog):
    monkeypatch.setattr(mw, "_slow", {})
    monkeypatch.setattr(mw, "PERF_ROUTE_MAX", 1)          # 統計表已滿：紀錄仍要看得出是哪個路由
    monkeypatch.setattr(mw, "_perf", {"/x": {"cold": mw._new_hist(), "warm": mw._new_hist(), "cls": dict.fromkeys(mw.PERF_CLASSES, 0)}})
    caplog.set_level(logging.INFO, logger=mw.logger.name)
    t = mw._perf_t0["proc"] + 1000
    try:
        mw._perf_add("/api/x/<code>", 1999, "2xx", t)
        assert not caplog.records, "沒有超過 2 秒不記"
        for i in range(3):
            mw._perf_add("/api/x/<code>", 2500, "2xx", t + i)
        assert len(caplog.records) == 1 and "/api/x/<code> 花 2500 毫秒" in caplog.text
        mw._perf_add("/api/x/<code>", 4000, "2xx", t + mw.SLOW_LOG_GAP)
        assert len(caplog.records) == 2 and "另有 2 次" in caplog.records[-1].getMessage()
    finally:
        with mw._perf_lock:
            mw._perf.pop("/api/x/<code>", None)
