"""2026-12-25 抓取模組第 1 階段：登錄表、紀錄、失敗學習簿、規劃器（影子）、監控端點、驗證頁偵測。"""
import json
import time
from types import SimpleNamespace

import pytest

import crawler
from crawler import ledger, planner, registry, monitor


class _Store:
    def __init__(self):
        self.meta = {}

    def get_meta(self, k, default=None):
        return self.meta.get(k, default)

    def set_meta(self, k, v):
        self.meta[k] = json.loads(json.dumps(v))


@pytest.fixture
def mem(monkeypatch):
    import state_store
    st = _Store()
    monkeypatch.setattr(state_store, "store", st)
    ledger.reset()
    planner.reset()
    yield st
    ledger.reset()
    planner.reset()


def test_registry_sane():
    keys = registry.keys()
    assert len(keys) == len(set(keys))
    for it in registry.ITEMS:
        assert it["sources"], it["key"]
        ids = [s["id"] for s in it["sources"]]
        assert len(ids) == len(set(ids))
        for s in it["sources"]:
            assert s["tier"] in ("official", "third")
    assert set(registry.CANDIDATES) <= set(keys)
    assert registry.independent_backup(registry.get("taifex_futures"))       # 期交所＋FinMind
    assert not registry.independent_backup(registry.get("taifex_options"))   # 只有期交所


def test_freshness_keys_exist():
    import freshness
    fk = {d[0] for d in freshness.DATASETS}
    for it in registry.ITEMS:
        if it.get("freshness"):
            assert it["freshness"] in fk


def test_note_ring_bounded_and_events(mem):
    for i in range(50):
        crawler.note("taifex_options", "taifex_openapi", "ok", as_of="2026-12-24", ms=100)
    snap = ledger.snapshot()
    assert len(snap["rings"]["taifex_options|taifex_openapi"]) == ledger.RING
    crawler.note("taifex_options", "taifex_openapi", "blocked", err="x")
    assert any("被站方驗證擋下" in e["text"] for e in ledger.snapshot()["events"])
    crawler.note("x", "y", "weird")                       # 不認得的狀態記成 error、不丟例外
    assert ledger.snapshot()["last"]["x"]["status"] == "error"


def test_max_pairs_cap(mem, monkeypatch):
    monkeypatch.setattr(ledger, "MAX_PAIRS", 3)
    for i in range(10):
        crawler.note(f"i{i}", "s", "ok")
    assert len(ledger.snapshot()["rings"]) == 3


def test_track_inflight(mem):
    with crawler.track("taifex_pcr", "taifex_openapi"):
        assert ledger.snapshot()["inflight"][0]["item"] == "taifex_pcr"
    assert ledger.snapshot()["inflight"] == []


def test_failbook_persists_and_counts_days(mem):
    crawler.note("taifex_futures", "taifex_web", "blocked", err="Cloudflare")
    ledger.flush(force=True)
    fb = mem.meta["crawler_failbook"]
    e = fb["taifex_futures|taifex_web|blocked"]
    assert e["n"] == 1 and len(e["days"]) == 1 and e["err"] == "Cloudflare"
    # 重開機（記憶體清空）後從資料庫讀回並繼續累計
    ledger._fb.update({"loaded": False, "v": {}})
    crawler.note("taifex_futures", "taifex_web", "blocked")
    assert ledger.failbook()["taifex_futures|taifex_web|blocked"]["n"] == 2
    crawler.note("taifex_futures", "taifex_web", "ok")    # 成功不進失敗簿
    assert len(ledger.failbook()) == 1


def test_improvements_reason_by_kind(mem):
    now = time.time()
    book = {
        "taifex_futures|taifex_web|blocked": {"n": 9, "days": ["2026-12-24", "2026-12-25"], "last": now, "first": now},
        "taifex_options|taifex_openapi|bad": {"n": 1, "days": ["2026-12-25"], "last": now, "first": now},
        "inst|twse_t86|empty": {"n": 2, "days": ["2026-12-25"], "last": now, "first": now},       # 只 1 天：不提
        "margin|twse_margn|error": {"n": 5, "days": ["2026-12-01"], "last": now - 10 * 86400, "first": 0},  # 太舊：不提
    }
    imp = planner.improvements(book, now)
    ks = [(x["item"], x["kind"]) for x in imp]
    assert ("taifex_futures", "blocked") in ks and ("taifex_options", "bad") in ks
    assert ("inst", "empty") not in ks and ("margin", "error") not in ks
    blk = next(x for x in imp if x["kind"] == "blocked")
    assert blk["level"] == "high" and "不繞過" in blk["advice"] and "期交所 OpenAPI" in blk["advice"]
    bad = next(x for x in imp if x["kind"] == "bad")
    assert "診斷包" in bad["advice"]


def test_single_source_advice_uses_candidates(mem):
    now = time.time()
    imp = planner.improvements({"taifex_large|taifex_openapi|error": {"n": 3, "days": ["a", "b"], "last": now}}, now)
    assert "FinMind" in imp[0]["advice"]


def test_score_and_ranking_shadow_only(mem):
    for _ in range(6):
        crawler.note("taifex_futures", "taifex_openapi", "error", err="timeout")
        crawler.note("taifex_futures", "taifex_web", "ok", as_of="2026-12-24", ms=800)
        crawler.note("taifex_futures", "finmind_fut", "ok", as_of="2026-12-24", ms=300)
    rk = planner.ranking("taifex_futures")
    assert rk["suggest"] and "期交所網站 CSV" in rk["suggest"]
    assert "FinMind" not in rk["suggest"].split("前面")[0].split("排到")[0]   # 第三方不會被建議排到官方前面
    # 影子模式：登錄表順序不變
    assert registry.get("taifex_futures")["sources"][0]["id"] == "taifex_openapi"


def test_score_ignores_empty():
    assert planner.score([{"status": "empty"}]) is None
    sc = planner.score([{"status": "ok", "ms": 500}, {"status": "stale", "ms": 500}])
    assert sc["success"] == 1.0 and sc["fresh"] == 0.5


def test_learn_publish_time(mem):
    from datetime import datetime, timedelta, timezone
    tz = timezone(timedelta(hours=8))
    for i, hm in enumerate(["16:10", "16:20", "16:30", "16:40", "16:50"]):
        day = f"2026-12-{10 + i:02d}"
        now = datetime.fromisoformat(f"{day}T{hm}:00").replace(tzinfo=tz)
        st = {"items": [{"key": "taifex", "status": "ok", "date": day, "expected": day}]}
        assert planner.learn_from_freshness(st, now) == ["taifex_futures"]
        assert planner.learn_from_freshness(st, now) == []           # 同一天只記一次
    w = planner.window("taifex_futures")
    assert w["days"] == 5 and w["p50"] == "16:30"
    assert w["suggest"] and "15:30" in w["suggest"]                   # 程式寫 15:30，實際 16:30 → 建議
    assert len(mem.meta["crawler_learn"]["taifex_futures"]) == 5


def test_learn_ignores_late_or_old(mem):
    from datetime import datetime, timedelta, timezone
    now = datetime(2026, 12, 25, 16, 0, tzinfo=timezone(timedelta(hours=8)))
    st = {"items": [{"key": "taifex", "status": "late", "date": "2026-12-24", "expected": "2026-12-25"}]}
    assert planner.learn_from_freshness(st, now) == []


def test_monitor_snapshot_shape(mem, monkeypatch):
    import freshness
    monkeypatch.setattr(freshness, "status", lambda *a, **k: {"items": [
        {"key": "taifex", "status": "ok", "date": "2026-12-24", "expected": "2026-12-24"}]})
    crawler.note("taifex_futures", "finmind_fut", "ok", as_of="2026-12-24")
    crawler.note("taifex_futures", "taifex_web", "blocked", err="cf")
    d = monitor.snapshot()
    it = next(i for i in d["items"] if i["key"] == "taifex_futures")
    assert it["date"] == "2026-12-24" and it["status"] == "ok"
    assert it["last"]["status"] == "blocked"
    assert d["summary"]["failures"] == 1 and d["improvements"]
    opt = next(i for i in d["items"] if i["key"] == "taifex_options")
    assert opt["candidates"] and not opt["independent_backup"]
    assert "影子模式" in d["mode"]
    json.dumps(d)


def test_using_backup_flag(mem, monkeypatch):
    import freshness
    monkeypatch.setattr(freshness, "status", lambda *a, **k: {"items": []})
    crawler.note("taifex_futures", "finmind_fut", "ok", as_of="2026-12-24")
    it = next(i for i in monitor.snapshot()["items"] if i["key"] == "taifex_futures")
    assert it["using_backup"] is True


def test_diagnose_scrubbed_dedup_and_capped(mem):
    crawler.diagnose("news_tse", "twse_openapi_news", "bad", sample=b"<html>token=abcdef123</html>" * 200,
                     code=200, ctype="text/html", detail="不是 JSON")
    crawler.diagnose("news_tse", "twse_openapi_news", "bad", sample=b"x")     # 6 小時內同一種只存一份
    lst = mem.meta["crawler_diag"]
    assert len(lst) == 1 and len(lst[0]["sample"]) <= 2048 and lst[0]["code"] == 200
    for i in range(70):
        crawler.diagnose(f"i{i}", "s", "bad", sample="x")
    assert len(mem.meta["crawler_diag"]) == ledger.DIAG_MAX


def _resp(code=200, ct="text/html", body=b""):
    return SimpleNamespace(status_code=code, headers={"Content-Type": ct}, content=body, ok=code < 400)


def test_block_page_detection():
    import source_health as sh
    assert sh.block_page(_resp(body=b"<title>Just a moment...</title>"))
    assert sh.block_page(_resp(body="<p>因為安全性考量，您的連線已被拒絕</p>".encode("utf-8")))
    assert sh.block_page(_resp(body=b"<html>normal page</html>")) is None
    assert sh.block_page(_resp(ct="application/json", body=b'["Just a moment"]')) is None   # 資料本身不檢查


def test_install_wrapper_marks_block_page_failed(monkeypatch):
    import requests
    import source_health as sh
    calls = []
    monkeypatch.setattr(sh, "record", lambda url, ok, ms, code=None, err=None: calls.append((ok, code, err)))
    fake = lambda url, *a, **k: _resp(body=b"<title>Just a moment...</title>")   # noqa: E731
    monkeypatch.setattr(requests, "get", fake)
    monkeypatch.setattr(requests, "post", fake)
    monkeypatch.setattr(requests, "_sh_installed", False, raising=False)
    monkeypatch.setattr(sh, "_installed", False)
    sh.install()
    requests.get("https://example.gov.tw/x")
    assert calls and calls[-1][0] is False and "驗證" in str(calls[-1][2])
    requests.get("https://example.gov.tw/y", stream=True)       # 串流回應不讀內容
    assert calls[-1][0] is True


def test_material_news_non_json_is_failure_and_noted(mem, monkeypatch):
    import material_news as mn
    monkeypatch.setattr(mn, "_get", lambda url, market: SimpleNamespace(
        status_code=200, headers={"Content-Type": "text/html"}, content=b"<html>blocked</html>",
        json=lambda: (_ for _ in ()).throw(ValueError("no json"))))
    rows, ok = mn.fetch_feed("上市")
    assert rows == [] and ok is False
    assert ledger.snapshot()["last"]["news_tse"]["status"] == "bad"
    assert mem.meta["crawler_diag"][-1]["item"] == "news_tse"


def test_material_news_ok_noted(mem, monkeypatch):
    import material_news as mn
    monkeypatch.setattr(mn, "_get", lambda url, market: SimpleNamespace(status_code=200, headers={}, json=lambda: []))
    rows, ok = mn.fetch_feed("上櫃")
    assert ok is True and ledger.snapshot()["last"]["news_otc"]["status"] == "ok"


def test_taifex_openapi_outcomes_noted(mem, monkeypatch):
    import taifex
    def fake_get(path):
        if "Futures" in path and "Large" not in path:
            raise taifex.NoData("尚未公布")
        if "PutCall" in path:
            raise taifex.Blocked("cf")
        raise RuntimeError("timeout")
    monkeypatch.setattr(taifex, "_get", fake_get)
    monkeypatch.setattr(taifex, "fetch_futures_web", lambda day: (_ for _ in ()).throw(taifex.Blocked("冷卻中")))
    out = taifex.fetch_taifex()
    last = ledger.snapshot()["last"]
    assert last["taifex_pcr"]["status"] == "blocked"
    assert last["taifex_options"]["status"] == "error"
    assert last["taifex_futures"]["source"] == "taifex_web" and last["taifex_futures"]["status"] == "blocked"
    rings = ledger.snapshot()["rings"]
    assert rings["taifex_futures|taifex_openapi"][-1]["status"] == "empty"
    assert out["errors"]


def test_crawler_never_imports_strategy():
    import pathlib
    root = pathlib.Path(__file__).resolve().parents[1] / "crawler"
    src = "".join(p.read_text(encoding="utf-8") for p in root.glob("*.py"))
    for bad in ("scanner", "signal_engine", "risk_manager", "strategy_version"):
        assert f"import {bad}" not in src and f"from {bad}" not in src
    for bad in ("curl_cffi", "cloudscraper", "impersonate", "undetected", "verify=False"):
        assert bad not in src


def test_admin_crawler_route_owner_only():
    import pathlib
    src = (pathlib.Path(__file__).resolve().parents[1] / "routes" / "admin.py").read_text(encoding="utf-8")
    head = src.split("def api_admin_crawler")[0].rsplit('@_core.app.route("/api/admin/crawler")', 1)[1]
    assert "@_core.members.owner_required" in head and "@_core.admin_auth.admin_required" in head
    body = src.split("def api_admin_crawler")[1].split("@_core.app.route")[0]
    assert "_bounded_payload" in body and "_pending_response" in body


def test_admin_crawler_member_403_anon_401(monkeypatch):
    import app as A
    import members
    import protect
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "cid.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "secret-for-test")
    monkeypatch.setenv("OWNER_EMAILS", "boss@example.com")
    monkeypatch.setenv("REQUIRE_LOGIN", "1")
    monkeypatch.setitem(members._ready, "ok", False)
    monkeypatch.setitem(A.app.config, "TESTING", True)
    A._RATE.clear()
    monkeypatch.setattr(protect, "RATE_LIMIT", 10 ** 6)
    protect.clear_cache()
    c = A.app.test_client()
    assert c.get("/api/admin/crawler").status_code == 401
    members.upsert_member("m-crawler-1225", "m-crawler-1225@example.com", "測試者")
    c.set_cookie(members.COOKIE, members.sign({"sub": "m-crawler-1225", "exp": int(time.time()) + 3600}))
    assert c.get("/api/admin/crawler").status_code == 403
    protect.clear_cache()


def test_dashboard_panel_present():
    from tests._appsrc import dashboard_part
    html = dashboard_part("20e-body-diag-members.html")
    assert 'id="crw-panel"' in html and 'id="crw-imp"' in html
    js = dashboard_part("40a-crawler-monitor.js")
    assert "/api/admin/crawler" in js and "escH(" in js
    assert "innerHTML=d." not in js
