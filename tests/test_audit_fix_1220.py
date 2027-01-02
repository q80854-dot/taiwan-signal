"""2026-12-20 全面稽核（Codex×2＋代理）查證後的修正。每項先說明原本的錯誤情境，再驗證修正後的行為。"""
import threading
import time

import pytest
from flask import jsonify

import app as A
import protect
import scheduled_jobs as SJ
import stock_universe as SU


@pytest.fixture()
def client():
    A.app.config["TESTING"] = True
    protect.clear_cache()
    yield A.app.test_client()
    protect.clear_cache()


def test_cache_fill_lock_single_flight(client, monkeypatch):
    """效能 M5：快取到期時多個請求同時沒命中，原本各自重算；現在同一鍵只算一次，其他人拿快取。"""
    rule = next(r for r in A.app.url_map.iter_rules() if r.rule == "/api/public/pulse")
    calls = []

    def slow_view(*a, **k):
        calls.append(1)
        time.sleep(0.4)
        return jsonify(ok=True, n=len(calls))
    monkeypatch.setitem(A.app.view_functions, rule.endpoint, slow_view)
    out = []
    ths = [threading.Thread(target=lambda: out.append(client.get("/api/public/pulse").get_json())) for _ in range(4)]
    for t in ths:
        t.start()
    for t in ths:
        t.join(10)
    assert len(out) == 4 and all(o and o.get("ok") for o in out)
    assert len(calls) == 1, f"同一快取鍵應只重算一次，實際 {len(calls)} 次"
    assert not protect._fill_locks, "用完的重算鎖要從表上移除（人數歸零）"


def test_stock_report_busy_does_not_charge_quota(monkeypatch):
    """Codex ops#15：原本先扣次數才檢查忙碌，忙碌被拒也算一次。現在忙碌時不扣。"""
    charged = []
    monkeypatch.setattr(A, "_report_build_quota", lambda *a, **k: charged.append(1) or True)
    sem = A._RPT_BUILD_SEM
    assert sem.acquire(blocking=False) and sem.acquire(blocking=False)
    try:
        from tests._appsrc import app_source
        src = app_source()
        i = src.index("if not _RPT_BUILD_SEM.acquire(blocking=False):")
        j = src.index("if not _report_build_quota():", i - 2000)
        assert j > i, "必須先取得產生名額，再扣次數"
    finally:
        sem.release(); sem.release()


def test_backfill_claim_is_atomic():
    """Codex ops#14：檢查與標記分開做，連點兩下會同時跑兩份回填。"""
    A._backfill_running.clear()
    res = []
    ths = [threading.Thread(target=lambda: res.append(A._backfill_try_claim())) for _ in range(8)]
    for t in ths:
        t.start()
    for t in ths:
        t.join()
    try:
        assert res.count(True) == 1
    finally:
        A._backfill_running.clear()


def test_max_instances_listener_alerts_low_freq_only(monkeypatch):
    """Codex ops#8：上一輪沒跑完、這一輪被略過時原本不告警。"""
    sent = []
    monkeypatch.setattr(SJ, "_alert_once", lambda k, m, lv, ttl_sec=0, **kw: sent.append(k))
    ev = type("E", (), {"job_id": "postmarket_report", "scheduled_run_time": "21:35"})()
    SJ._on_job_max_instances(ev)
    ev2 = type("E", (), {"job_id": "hot_quotes", "scheduled_run_time": "10:00"})()
    SJ._on_job_max_instances(ev2)
    assert sent == ["jobbusy:postmarket_report"]


def test_listing_master_failure_cooldown_after_close(monkeypatch):
    """Codex ops#4：收盤後 TTL 只有 30 分鐘，失敗時以 6 小時倒推 at，下一次查詢立刻又重抓。"""
    n = []
    monkeypatch.setattr(SU, "_master_fetch", lambda: n.append(1) or {})
    monkeypatch.setattr(SU, "_master_ttl", lambda m: 1800)
    old = dict(SU._master)
    try:
        SU._master.update(loaded=True, map={"2330.TW": {"market": "TSE", "quote_date": "2026-12-18"}},
                          at=time.time() - 7200, qd="2026-12-18", retry_at=0)
        SU.listing_master()
        SU.listing_master()
        SU.listing_master()
        assert len(n) == 1, f"失敗後冷卻期內不應重抓，實際抓了 {len(n)} 次"
    finally:
        SU._master.clear(); SU._master.update(old)


def test_raw_universe_waiters_share_failed_attempt(monkeypatch):
    """Codex ops#3：第一個執行緒下載失敗回舊快取時，排隊的執行緒原本會各自再下載一次。"""
    n = []

    def slow_fail():
        n.append(1)
        time.sleep(0.3)
        return {"stocks": [], "fetched_at": 0, "fetch_ok": False}
    monkeypatch.setattr(SU, "_download_raw_universe", slow_fail)
    monkeypatch.setattr(SU, "_raw_mem_cache", None)
    ths = [threading.Thread(target=SU._download_raw_universe_once) for _ in range(5)]
    for t in ths:
        t.start()
        time.sleep(0.02)
    for t in ths:
        t.join(5)
    assert len(n) == 1


def test_frontend_onclick_codes_use_jsA():
    """資安 L6：股票代號放進 onclick 的 JS 字串時要用 jsA（只留英數），HTML 跳脫在屬性裡會被解碼回引號。"""
    import pathlib
    d = pathlib.Path("templates/dashboard")
    txt = "".join(p.read_text(encoding="utf-8") for p in d.glob("3[0-6]*.js") if "members" not in p.name)
    for bad in ("f7Pick('${v5E(", "goToInstrument('${v5E(", "mwAlertOpen('${v5E(", "mwAlertOpen('${safe(",
                "value='${escH(x.code)}'", "loadStockReport('${code}'"):
        assert bad not in txt, bad


def test_owner_only_changelog_stripped_for_non_owner(monkeypatch):
    """UI 稽核 #2：站主內部更新紀錄原本送給所有人、只用 CSS 藏。非站主的首頁要在伺服器端拿掉，且不可被共用快取。"""
    import assets
    for shell in ("1", "0"):
        monkeypatch.setenv("DASH_SPLIT_SHELL", shell)
        pub, e1 = assets.page(owner=False)
        own, e2 = assets.page(owner=True)
        assert b"owner-only:start" not in pub
        assert 'id="guide-log"'.encode() in own and 'id="guide-log"'.encode() not in pub
        assert e1 != e2 and len(own) - len(pub) > 5_000
    monkeypatch.setattr(A, "_viewer_is_owner", lambda: False)
    c = A.app.test_client()
    r = c.get("/")
    assert r.status_code == 200 and b"owner-only:start" not in r.data and b'id="guide-log"' not in r.data
    assert "private" in r.headers.get("Cache-Control", "") and "Cookie" in r.headers.get("Vary", "")
    monkeypatch.setattr(A, "_viewer_is_owner", lambda: True)
    assert b'id="guide-log"' in c.get("/").data


def test_owner_only_markers_balanced_in_fragments():
    import pathlib
    txt = "".join(p.read_text(encoding="utf-8") for p in sorted(pathlib.Path("templates/dashboard").glob("*.html")))
    assert txt.count("<!--owner-only:start") == txt.count("<!--owner-only:end-->") >= 1


def test_daily_summary_labels_old_market_data_date():
    """UI 稽核 #3：休市日把前一交易日的市場數據寫成今天；要標資料日期，休市標題要說明。"""
    import explain
    from datetime import datetime, timedelta, timezone
    today = datetime.now(timezone(timedelta(hours=8)))
    old = (today - timedelta(days=2)).strftime("%Y-%m-%d")
    mo = {"index": {"twii": {"chg": 0.44, "source": "y", "date": old}}, "foreign": {"net_buy_twd": 2e10}}
    r = explain.daily_summary_text([], mo, {"market_closed": True})
    assert r["headline"].startswith("今天休市")
    assert r["market"].startswith(f"（{int(old[5:7])}/{int(old[8:10])} 收盤資料）")
    mo["index"]["twii"]["date"] = today.strftime("%Y-%m-%d")
    r = explain.daily_summary_text([], mo, {})
    assert "收盤資料" not in r["market"] and r["headline"] == "今天的掃描還沒完成"


def test_quote_falls_back_to_listing_master(monkeypatch, client):
    """Codex 12/20 審查：研究清單排除今天沒成交的冷門標的，不能只憑它回 404；掛牌總表有的代號照常查報價。"""
    import realtime
    uni = [{"code": f"{1000 + i}", "market": "TSE"} for i in range(600)]
    monkeypatch.setattr(SU, "build_full_universe", lambda *a, **k: uni)
    monkeypatch.setitem(SU._master, "map", {"00999B.TWO": {"code": "00999B", "market": "OTC", "name": "冷門"}})
    seen = []
    monkeypatch.setattr(realtime, "get_quote", lambda c, mk=None: seen.append((c, mk)) or {"price": 1.0})
    r = client.get("/api/quote/00999B")
    assert r.status_code == 200 and seen == [("00999B", "OTC")]
    assert client.get("/api/quote/9999Z").status_code == 404          # 兩份表都沒有：不打外部來源
    monkeypatch.setitem(SU._master, "map", None)                       # 掛牌總表還沒載入：不擅自判定不存在
    seen.clear()
    client.get("/api/quote/9999Z")
    assert seen == [("9999Z", None)]


def test_max_instances_alert_shows_scheduled_times(monkeypatch):
    from datetime import datetime, timezone
    sent = []
    monkeypatch.setattr(SJ, "_alert_once", lambda k, m, lv, ttl_sec=0, **kw: sent.append(m))
    ev = type("E", (), {"job_id": "postmarket_report", "scheduled_run_times": [datetime(2026, 12, 21, 13, 35, tzinfo=timezone.utc)]})()
    SJ._on_job_max_instances(ev)
    assert "預定：12/21 21:35" in sent[0]
