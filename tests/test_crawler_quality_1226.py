"""12/26 站主要求：資料品質與效率分析（正確率、完整度、錯誤原因、速度、白抓）、每份資料誰看得到。"""
import json

import pytest

import crawler
from crawler import history, incidents, ledger, monitor, planner, proposals, quality, registry
from tests.test_crawler_stage1_1225 import _Store


@pytest.fixture
def mem(monkeypatch):
    import state_store
    st = _Store()
    monkeypatch.setattr(state_store, "store", st)
    for m in (ledger, planner, history, incidents, proposals):
        m.reset()
    yield st
    for m in (ledger, planner, history, incidents, proposals):
        m.reset()


def _days(*kinds):
    return [{"d": f"2026-12-{10 + i:02d}", "kind": k} for i, k in enumerate(kinds)]


def test_history_counts_failure_reasons(mem):
    crawler.note("taifex_futures", "taifex_web", "blocked", err="cf")
    crawler.note("taifex_futures", "taifex_web", "error", err="timeout")
    crawler.note("taifex_futures", "taifex_web", "error", err="timeout")
    crawler.note("taifex_futures", "taifex_web", "bad", err="html")
    c = list(history.daily("taifex_futures").values())[0]
    assert c["fail"] == 4 and c["blocked"] == 1
    assert c["k"] == {"blocked": 1, "error": 2, "bad": 1}


def test_quality_item_numbers_are_real_counts():
    days = _days("trade", "trade", "weekend", "trade", "trade")
    daily = {
        "2026-12-11": {"n": 4, "ok": 1, "empty": 2, "stale": 0, "fail": 1, "blocked": 0, "k": {"error": 1},
                       "ms": [3000], "ck": "pass"},
        "2026-12-13": {"n": 2, "ok": 0, "empty": 0, "stale": 0, "fail": 2, "blocked": 2, "k": {"blocked": 2}},
        "2026-12-14": {"n": 2, "ok": 2, "empty": 0, "stale": 0, "fail": 0, "ms": [1000, 1000], "ck": "warn"},
    }
    q = quality.item(daily, days)
    assert q["attempts"] == 8 and q["ok"] == 3 and q["success_pct"] == 37.5
    assert q["wasted"] == 5 and q["wasted_pct"] == 62.5
    # 完整度從第一筆紀錄（12/11）起算：12/11、12/13、12/14 三個交易日，拿到 2 天；12/10 沒開始記錄不算
    assert q["trade_days"] == 3 and q["got_days"] == 2 and q["complete_pct"] == 66.7
    # 正確率：校驗 2 天都沒失敗（1 天需人工確認）
    assert q["checked_days"] == 2 and q["accuracy_pct"] == 100.0 and q["pass_pct"] == 50.0 and q["warn_days"] == 1
    r = {x["kind"]: x for x in q["reasons"]}
    assert r["empty"]["n"] == 2 and r["blocked"]["n"] == 2 and r["error"]["n"] == 1
    assert sum(x["n"] for x in q["reasons"]) == q["wasted"]
    assert "不繞過" in r["blocked"]["action"]
    # 耗時：後半段 1000ms 對前半段 3000ms → 快了
    assert q["ms_p50"] == 1000 and q["ms_p50_prev"] == 3000 and q["speed_change_pct"] < 0


def test_quality_no_data_is_dash_not_zero():
    q = quality.item({}, _days("trade", "trade"))
    assert q["attempts"] == 0
    for k in ("success_pct", "accuracy_pct", "complete_pct", "wasted_pct", "ms_p50", "speed_change_pct"):
        assert q[k] is None, k


def test_old_records_without_reason_are_labelled_not_guessed():
    q = quality.item({"2026-12-10": {"n": 3, "ok": 0, "fail": 3, "blocked": 1}}, _days("trade"))
    r = {x["kind"]: x["n"] for x in q["reasons"]}
    assert r == {"blocked": 1, "other": 2}


def test_audience_registered_for_every_item_and_matches_access_rules():
    for it in registry.ITEMS:
        a = registry.audience(it["key"])
        assert a, it["key"]
        assert a["owner"]["on"] == 1
        for w in ("visitor", "member"):
            assert a[w]["on"] in (0, 1, "i") and a[w]["where"]
    # 盤中即時報價只給站主（OWNER-1222-MIS-OWNER-ONLY）
    mis = registry.audience("intraday")
    assert mis["visitor"]["on"] == 0 and mis["member"]["on"] == 0
    # 訪客只拿得到 /api/public：直接看得到的只有加權指數與颱風休市狀態
    assert {i["key"] for i in registry.ITEMS if registry.audience(i["key"])["visitor"]["on"] == 1} == {"taiex", "typhoon"}


def test_snapshot_has_quality_audience_site_guard(mem, monkeypatch):
    import freshness
    monkeypatch.setattr(freshness, "status", lambda *a, **k: {"items": []})
    crawler.note("taifex_futures", "taifex_web", "blocked", err="cf")
    crawler.note("taifex_futures", "finmind_fut", "ok", as_of="2026-12-24")
    d = monitor.snapshot()
    it = next(i for i in d["items"] if i["key"] == "taifex_futures")
    assert it["quality"]["attempts"] == 2 and it["audience"]["member"]["on"] == 1
    assert d["quality"]["attempts"] >= 2 and "reasons" in d["quality"]
    assert d["site_guard"]["rate_limit"] and "audience_note" in d
    assert all("_daily" not in i for i in d["items"])
    json.dumps(d)


def test_dashboard_has_audience_column_and_quality_section():
    from tests._appsrc import dashboard_part
    html = dashboard_part("20e-body-diag-members.html")
    s = html.index("<!--owner-only:start（資料抓取")
    e = html.index("<!--owner-only:end-->", s)
    block = html[s:e]
    for needle in ('id="crw-q"', 'id="crw-own-note"', 'data-f="member"', 'data-f="owner"'):
        assert needle in block, needle
    js = dashboard_part("40b-crawler-grid.js")
    assert "誰看得到" in js and 'colspan="8"' in js and 'colspan="7"' not in js
    q = dashboard_part("40d-crawler-quality.js")
    assert "function _crwQuality" in q and "escH(" in q
    assert "_crwQuality" in dashboard_part("40a-crawler-monitor.js")
