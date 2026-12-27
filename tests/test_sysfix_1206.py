"""2026-12-06 全系統檢查（Codex 稽核＋正式站日誌）查證後的修正。每項都先重現原本的錯誤行為，再驗證修正後的行為。"""
import json
import time
import uuid
from datetime import datetime, timedelta, timezone

import pytest

import members
import app as app_module
import protect
import taifex


@pytest.fixture(autouse=True)
def _no_recipient_gate(monkeypatch):
    """這個檔案測投遞帳本的機制（認領、重試、補送），收件人是測試自訂的；
    「只給站主」的收件人政策檢查另見 tests/test_privacy_planb_1206.py。"""
    import delivery as _d
    monkeypatch.setattr(_d, "allowed_recipient_keys", lambda: None)


TZ8 = timezone(timedelta(hours=8))
H = {"X-TS": "1"}


@pytest.fixture()
def cl(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "cid.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "secret-for-test")
    members._ready["ok"] = False
    app_module.app.config["TESTING"] = True
    app_module._RATE.clear()
    return app_module.app.test_client()


def _login(c, email):
    sub = "u-" + uuid.uuid4().hex[:8]
    members.upsert_member(sub, email, "u")
    c.set_cookie(members.COOKIE, members.sign({"sub": sub, "exp": int(time.time()) + 3600}))


# ── Codex #8：盤中走勢 API 在資料庫讀取失敗時要回 503，不能回「今日成功、走勢為空」 ──
def test_intraday_series_db_error_is_503(cl, monkeypatch):
    monkeypatch.setattr(members, "viewer_is_owner", lambda: True)   # 12/22 OWNER-1222-MIS-OWNER-ONLY：盤中資料只給站主
    from state_store import store
    monkeypatch.setattr(store, "read_meta", lambda k: ("error", None))
    _login(cl, "someone@example.com")
    assert cl.get("/api/intraday/series").status_code == 503


def test_intraday_series_missing_is_empty_ok(cl, monkeypatch):
    monkeypatch.setattr(members, "viewer_is_owner", lambda: True)   # 12/22 OWNER-1222-MIS-OWNER-ONLY：盤中資料只給站主
    from state_store import store
    monkeypatch.setattr(store, "read_meta", lambda k: ("missing", None))
    _login(cl, "someone@example.com")
    r = cl.get("/api/intraday/series")
    assert r.status_code == 200 and r.get_json()["series"] == {}


# ── Codex #13：維運 POST 收到合法但非物件的 JSON 要回 400，不能 500 ──
def test_admin_tools_array_body_not_500(cl):
    _login(cl, "owner-default@example.test")
    r = cl.post("/api/admin/tools", json=[1, 2], headers=H)
    assert r.status_code == 400


def test_notify_prefs_array_body_is_400(cl):
    _login(cl, "owner-default@example.test")
    assert cl.post("/api/admin/notify_prefs", json=["x"], headers=H).status_code == 400


def test_webhook_non_string_url_is_400(monkeypatch):
    monkeypatch.setenv("WEBHOOK_ADMIN_SECRET", "s3cret-for-test")
    monkeypatch.delenv("GOOGLE_CLIENT_ID", raising=False)
    members._ready["ok"] = False
    app_module.app.config["TESTING"] = True
    app_module._RATE.clear()
    cl = app_module.app.test_client()
    for body in ([1], {"url": 5}):
        r = cl.post("/api/webhook/set", json=body, headers={"X-Admin-Token": "s3cret-for-test"})
        assert r.status_code == 400, (body, r.status_code)


# ── Codex #7：報告存檔失敗不能回成功 ──
class _Store:
    def __init__(self, fail_keys=()):
        self.fail, self.data = set(fail_keys), {}

    def set_meta(self, k, v):
        if any(k.startswith(f) for f in self.fail):
            return False
        self.data[k] = v
        return True

    def get_meta(self, k, d=None):
        return self.data.get(k, d)


def _patch_report(monkeypatch):
    import reports
    monkeypatch.setattr(reports, "_collect_facts", lambda kind: {"sections": [], "missing": []})
    monkeypatch.setattr(reports, "_ai_narrative", lambda kind, facts: "")
    monkeypatch.setattr(reports, "_rule_narrative", lambda kind, facts: "規則")
    import data_fetcher
    monkeypatch.setattr(data_fetcher, "twse_index_history", lambda m: [])
    return reports


def test_report_save_failure_marked(monkeypatch):
    reports = _patch_report(monkeypatch)
    st = _Store(fail_keys=("report_",))
    rep = reports._build_report_impl("premarket", store=st)
    assert rep["saved"] is False and not st.data


def test_report_latest_not_written_when_dated_key_fails(monkeypatch):
    reports = _patch_report(monkeypatch)
    st = _Store(fail_keys=(reports._meta_key("premarket", datetime.now(TZ8).strftime("%Y-%m-%d")),))
    rep = reports._build_report_impl("premarket", store=st)
    assert rep["saved"] is False and "report_premarket_latest" not in st.data


def test_report_saved_ok(monkeypatch):
    reports = _patch_report(monkeypatch)
    st = _Store()
    rep = reports._build_report_impl("premarket", store=st)
    assert rep["saved"] is True and "report_premarket_latest" in st.data
    assert "saved" not in json.loads(st.data["report_premarket_latest"])     # 旗標不寫進存檔內容


def test_rebuild_endpoint_reports_save_failure(cl, monkeypatch):
    import reports
    monkeypatch.setattr(reports, "build_report", lambda kind: {"kind": kind, "saved": False})
    _login(cl, "owner-default@example.test")
    assert cl.post("/api/report/premarket/rebuild", headers=H).status_code == 503


# ── Codex #6：日線延遲不能把有成交的交易日標成休市 ──
def _postmarket(monkeypatch, probe_reason, resolved):
    reports = _patch_report(monkeypatch)
    import data_fetcher, freshness
    monkeypatch.setattr(freshness, "is_trading_day", lambda d: True)
    monkeypatch.setattr(data_fetcher, "twse_index_history", lambda m: [("2000-01-03", 1.0)])   # 日線停在很久以前
    monkeypatch.setattr(data_fetcher, "refresh_typhoon_state", lambda now=None: probe_reason)
    monkeypatch.setitem(data_fetcher._typhoon_state, "resolved", resolved)

    class _DT(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 4, 21, 35, tzinfo=TZ8)
    monkeypatch.setattr(reports, "datetime", _DT)
    return reports._build_report_impl("postmarket", store=_Store())


def test_daily_lag_with_confirmed_trading_is_not_closed(monkeypatch):
    rep = _postmarket(monkeypatch, None, True)
    assert rep["tw_trading_day"] is True and rep["tw_data_date"] == "2000-01-03"


def test_daily_lag_with_typhoon_is_closed(monkeypatch):
    assert _postmarket(monkeypatch, "typhoon", True)["tw_trading_day"] is False


def test_daily_lag_unknown_probe_keeps_old_behavior(monkeypatch):
    assert _postmarket(monkeypatch, None, False)["tw_trading_day"] is False


# ── Codex #9：研究快照有來源失敗時不寫「今天已完成」 ──
def test_research_snapshot_not_done_on_error(monkeypatch):
    import research_archive
    from state_store import store
    written = {}
    monkeypatch.setattr(store, "set_meta", lambda k, v: written.__setitem__(k, v) or True)
    monkeypatch.setattr(research_archive, "_RETRY_WAIT", 0)     # 12/08：失敗會重試一次，測試不等

    def fetch(url):
        raise RuntimeError("timeout")
    out = research_archive.snapshot(now=datetime(2099, 1, 5, 18, 40, tzinfo=TZ8), fetch=fetch)
    assert out["errors"] > 0 and "research_snapshot_date" not in written


# ── Codex #10：資料集還是空的時候不扣當月自動重試額度 ──
def test_backup_empty_does_not_consume_tries():
    import inspect
    import scheduled_jobs as sj
    src = inspect.getsource(sj)
    i_export = src.index("text, n = shadow.export_csv()")
    i_tries = src.index('store.set_meta(f"learning_backup_tries:{month}"')
    assert i_export < i_tries


# ── Codex #2／#1／#12：排程守門 ──
def test_watchdog_busy_schedules_recheck(monkeypatch):
    import scheduled_jobs as sj
    from scanner import scanner
    import data_fetcher
    monkeypatch.setattr(data_fetcher, "get_market_session", lambda *a, **k: {"session": "post"})
    monkeypatch.setattr(sj, "_close_scan_done", lambda today: False)
    monkeypatch.setattr(type(scanner), "is_scanning", property(lambda self: True), raising=False)
    from state_store import store
    meta = {}
    monkeypatch.setattr(store, "get_meta", lambda k, d=None: meta.get(k, d))
    monkeypatch.setattr(store, "set_meta", lambda k, v: meta.__setitem__(k, v) or True)
    added = []

    class _S:
        def add_job(self, fn, trig, **k):
            added.append((fn, k.get("args")))
    monkeypatch.setattr(sj, "scheduler", _S())
    sj.job_scan_watchdog()
    assert added and added[0][0] is sj.job_scan_watchdog and added[0][1] == [1]
    added.clear()
    alerts = []
    monkeypatch.setattr(sj, "_alert_once", lambda *a, **k: alerts.append(a) or True)
    sj.job_scan_watchdog(sj._WATCHDOG_RECHECK_MAX)
    assert not added and alerts


def test_consensus_fallback_busy_alerts_when_not_done(monkeypatch):
    import scheduled_jobs as sj
    from scanner import scanner
    from state_store import store
    import data_fetcher
    monkeypatch.setattr(data_fetcher, "get_market_session", lambda *a, **k: {"session": "pre"})
    import config
    monkeypatch.setitem(config.SESSION_CONSENSUS, "enabled", True)
    monkeypatch.setattr(type(scanner), "is_scanning", property(lambda self: True), raising=False)
    # 2026-12-06 NEW-05：備援遇占用改回 reason=busy（記待複查）；複查次數用完仍未完成才告警
    monkeypatch.setattr(scanner, "run_consensus_fallback", lambda: {"ok": False, "reason": "busy"})
    monkeypatch.setattr(store, "get_meta", lambda k, d=None: None)
    monkeypatch.setattr(sj, "_FINAL_RECHECK_MAX", 0)
    alerts = []
    monkeypatch.setattr(sj, "_alert_once", lambda *a, **k: alerts.append(a) or True)
    sj.job_consensus_fallback()
    assert alerts and "08:20" in alerts[0][1]


def test_pre_scan_restart_skips_on_holiday(monkeypatch):
    import scheduled_jobs as sj
    import data_fetcher
    import os
    monkeypatch.setattr(data_fetcher, "get_market_session", lambda *a, **k: {"session": "holiday"})
    killed = []
    monkeypatch.setattr(os, "kill", lambda *a: killed.append(a))
    sj.job_pre_scan_restart()
    assert not killed


# ── 正式站日誌：期交所 OpenAPI 回 CSV 時，大額交易人／PCR／選擇權不再整筆遺失 ──
_LARGE_JSON = [
    {"Date": "20261204", "Contract": "TX", "ContractName": "臺股期貨", "SettlementMonth": "999912", "TypeOfTraders": "0",
     "Top5Buy": "50000", "Top5Sell": "13726", "Top10Buy": "60000", "Top10Sell": "43303", "OIOfMarket": "137453"},
    {"Date": "20261204", "Contract": "TX", "ContractName": "臺股期貨", "SettlementMonth": "999912", "TypeOfTraders": "1",
     "Top5Buy": "1", "Top5Sell": "1", "Top10Buy": "1", "Top10Sell": "1", "OIOfMarket": "137453"},
]


def _as_csv(rows, key):
    inv = {v: k for k, v in taifex._CSV_FIELDS[key].items()}
    hdr = list(rows[0].keys())
    out = [",".join(inv[h] for h in hdr)]
    for r in rows:
        r = dict(r)
        r["Date"] = f"{r['Date'][:4]}/{r['Date'][4:6]}/{r['Date'][6:]}"
        out.append(",".join(str(r[h]) for h in hdr))
    return taifex.CsvText("\n".join(out) + "\n")


def test_large_csv_matches_json():
    assert taifex.parse_large(taifex.csv_rows(_as_csv(_LARGE_JSON, "large"), "large")) == taifex.parse_large(_LARGE_JSON)


def test_pcr_csv_parsed():
    rows = [{"Date": "20261204", "PutVolume": "410297", "CallVolume": "414267", "PutCallVolumeRatio%": "99.04",
             "PutOI": "48919", "CallOI": "84482", "PutCallOIRatio%": "57.90"}]
    got = taifex.parse_pcr(taifex.csv_rows(_as_csv(rows, "pcr"), "pcr"))
    assert got == [{"date": "2026-12-04", "oi_ratio": 57.9, "vol_ratio": 99.04}]


def test_options_csv_chinese_callput():
    txt = taifex.CsvText("日期,商品名稱,買賣權別,身份別,未平倉口數買賣淨額\n"
                         "2026/12/04,臺指選擇權,買權,外資,1200\n2026/12/04,臺指選擇權,賣權,外資,-300\n")
    rows = taifex.csv_rows(txt, "options")
    assert taifex.parse_options(rows) == {"外資及陸資": {"call_net_oi": 1200.0, "put_net_oi": -300.0}}
    assert taifex.options_date(rows) == "2026-12-04"


def test_unknown_csv_header_raises_with_headers():
    with pytest.raises(RuntimeError) as e:
        taifex.csv_rows(taifex.CsvText("甲,乙\n1,2\n3,4\n"), "large")
    assert "甲" in str(e.value)


def test_fetch_taifex_large_from_csv(monkeypatch):
    csv_large = _as_csv(_LARGE_JSON, "large")
    monkeypatch.setattr(taifex, "_get", lambda path, tries=3: csv_large if "LargeTraders" in path else [])
    monkeypatch.setattr(taifex, "_need_newer", lambda d, now=None: False)
    out = taifex.fetch_taifex()
    assert out["large"]["top10_net"] == 16697.0 and out.get("large_source") == "期交所 OpenAPI（CSV 格式）"


def test_fetch_taifex_csv_mismatch_is_error_not_silent(monkeypatch):
    bad = _as_csv([dict(_LARGE_JSON[0], Contract="MTX")], "large")
    monkeypatch.setattr(taifex, "_get", lambda path, tries=3: bad if "LargeTraders" in path else [])
    monkeypatch.setattr(taifex, "_need_newer", lambda d, now=None: False)
    out = taifex.fetch_taifex()
    assert out.get("large") is None and any(e.startswith("large:") for e in out["errors"])


# ── 正式站日誌：通知中心的系統警報只遮內部細節片段，不整則換成固定訊息 ──
@pytest.mark.parametrize("raw", [
    "資料庫寫入失敗：psycopg2.OperationalError: connection to server at \"10.0.0.1\", port 5432 failed: FATAL: x",
    "讀檔失敗 FileNotFoundError: /home/render/project/src/x.json",
    'Traceback File "/usr/lib/python3/x.py", line 12 in y',
    "postgresql://u:p@h/db host=abc dbname=d password=zzz",
])
def test_mask_internal_keeps_context(raw):
    out = protect.mask_internal(raw)
    assert not protect._SENSITIVE.search(out) and "〔內部細節已隱藏〕" in out
    assert out != protect._SAFE_ERR                                         # 不是整則被換成固定訊息
    if raw.startswith(("資料庫", "讀檔")):
        assert out[:4] == raw[:4]                                          # 中文說明保留


def test_mask_internal_passthrough():
    assert protect.mask_internal("一般說明") == "一般說明" and protect.mask_internal(None) is None


def test_events_owner_sees_masked_not_replaced(monkeypatch):
    from state_store import store
    monkeypatch.setattr(app_module, "_viewer_is_owner", lambda: True)
    monkeypatch.setattr(store, "get_events", lambda limit=60, public_only=False: [
        {"ts": "2099-01-01", "kind": "system", "title": "🚨 系統警報",
         "body": "盤後報告產生失敗：OperationalError: could not connect to server"}])
    app_module.app.config["TESTING"] = True
    ev = app_module.app.test_client().get("/api/events").get_json()["events"][0]
    assert ev["body"].startswith("盤後報告產生失敗") and protect._SAFE_ERR not in ev["body"]


# ── 正式站日誌：iOS 主畫面圖示不再 404 ──
@pytest.mark.parametrize("path", ["/apple-touch-icon.png", "/apple-touch-icon-precomposed.png"])
def test_apple_touch_icon(cl, path):
    r = cl.get(path)
    assert r.status_code == 200 and r.content_type == "image/png" and r.data[:8] == b"\x89PNG\r\n\x1a\n"


def test_head_links_apple_icon():
    html = open(app_module.os.path.join(app_module.TEMPLATE_DIR, "dashboard.html"), encoding="utf-8").read()
    assert '<link rel="apple-touch-icon" href="/apple-touch-icon.png">' in html


# ── Codex #11／#14／#15：前端 ──
def _js(name):
    from tests._appsrc import dashboard_part
    return dashboard_part(name)   # 12/20 大檔切成同號字母段，一起讀


def test_report_switch_ignores_stale_response():
    src = _js("34-radar-market.js")
    body = src[src.index("async function r7Load"):src.index("function r7Kind")]
    assert body.count("if(seq!==_x7.r7seq)return;") == 2


def test_foreign_missing_shows_dash():
    src = _js("42-today-history.js")
    body = src[src.index("function renderMarketSummary"):src.index("交易歷史", src.index("function renderMarketSummary"))]
    assert "||0" not in body.split("const fnRaw")[1].split(";")[0] and "'—'" in body


def test_history_year_from_taipei():
    assert "year:'numeric'" in _js("30-core.js")
    assert "genP.year" in _js("42-today-history.js") and "getFullYear()}/${genP.month}" not in _js("42-today-history.js")


# ══ 第二批（後端代理＋Codex 第 1 輪審查）══

# ── Codex R1#1：通知中心只對站主的系統警報做片段遮蔽，而且整段原始錯誤（含 IP、帳號）都不能留下 ──
def test_events_system_mask_drops_ip_and_user(monkeypatch):
    from state_store import store
    monkeypatch.setattr(app_module, "_viewer_is_owner", lambda: True)
    raw = ('資料庫寫入失敗：psycopg2.OperationalError: connection to server at "10.20.30.40", port 5432 failed: '
           'FATAL: password authentication failed for user "dbuser_x"')
    monkeypatch.setattr(store, "get_events", lambda limit=60, public_only=False: [
        {"ts": "2099-01-01", "kind": "system", "title": "🚨 系統警報", "body": raw}])
    app_module.app.config["TESTING"] = True
    ev = app_module.app.test_client().get("/api/events").get_json()["events"][0]
    assert ev["body"].startswith("資料庫寫入失敗")
    for leak in ("10.20.30.40", "5432", "dbuser_x", "psycopg2"):
        assert leak not in ev["body"]


def test_mask_internal_cuts_after_first_sensitive_fragment():
    out = protect.mask_internal('任務 A 失敗：could not connect to server at "10.0.0.9" as user "u1"')
    assert out.startswith("任務 A 失敗") and "10.0.0.9" not in out and "u1" not in out


# ── Codex R1#2：logger.exception 的 traceback 也要遮金鑰 ──
def test_redact_filter_covers_traceback():
    import io
    import logging
    buf = io.StringIO()
    h = logging.StreamHandler(buf)
    h.addFilter(app_module._RedactFilter())
    lg = logging.getLogger("redact-test-1206")
    lg.addHandler(h)
    lg.propagate = False
    try:
        raise RuntimeError("GET https://api.example.com/x?api_key=SYNTHETIC123&q=1 failed")
    except RuntimeError:
        lg.exception("upstream failed")
    lg.removeHandler(h)
    out = buf.getvalue()
    assert "SYNTHETIC123" not in out and "api_key=<redacted>" in out and "upstream failed" in out


def test_redact_filter_query_key_in_message():
    rec = app_module.logging.LogRecord("x", 20, __file__, 1, "url=%s", ("https://h/p?token=AAA&b=2",), None)
    app_module._RedactFilter().filter(rec)
    assert "AAA" not in rec.getMessage() and "token=<redacted>" in rec.getMessage()


# ── Codex R1#3：latest 寫失敗時重試一次；仍失敗則 saved=False，排程紀錄為失敗 ──
def test_report_latest_retry_then_ok(monkeypatch):
    reports = _patch_report(monkeypatch)
    st = _Store()
    calls = {"n": 0}
    real = st.set_meta

    def flaky(k, v):
        if k == "report_premarket_latest":
            calls["n"] += 1
            if calls["n"] == 1:
                return False
        return real(k, v)
    st.set_meta = flaky
    rep = reports._build_report_impl("premarket", store=st)
    assert rep["saved"] is True and "report_premarket_latest" in st.data and calls["n"] == 2


def test_build_report_jobrun_failed_when_not_saved(monkeypatch):
    import reports
    import jobrun
    got = []
    monkeypatch.setattr(jobrun, "start", lambda *a, **k: None)
    monkeypatch.setattr(jobrun, "finish", lambda name, status, **k: got.append((name, status, k.get("reason"))))
    monkeypatch.setattr(reports, "_build_report_impl", lambda kind, store=None: {"kind": kind, "saved": False})
    reports.build_report("premarket")
    assert got == [("premarket_report", "failed", "save_failed")]


# ── Codex R1#4：日線落後但今天有交易時，敘述要標明加權指數是哪一天的收盤 ──
def test_rule_narrative_marks_daily_lag():
    import reports
    facts = {"sections": [{"id": "tw", "title": "台股", "items": [
        {"label": "加權指數", "value": "22,000", "chg": "+1.0%", "raw": 22000, "raw_chg": 1.0}]}],
        "tw_closed": False, "tw_data_lag": True, "tw_data_date": "2026-12-03"}
    txt = reports._rule_narrative("postmarket", facts)
    assert "12/03" in txt and "尚未更新" in txt


def test_ai_prompt_mentions_daily_lag(monkeypatch):
    import inspect
    import reports
    src = inspect.getsource(reports._ai_narrative)
    assert 'facts.get("tw_data_lag")' in src


# ── Codex R1#5：08:55 備援呼叫後才變忙（被別的掃描搶走鎖）也要告警 ──
def test_consensus_fallback_busy_after_call_alerts(monkeypatch):
    import scheduled_jobs as sj
    from scanner import scanner
    from state_store import store
    import data_fetcher
    monkeypatch.setattr(data_fetcher, "get_market_session", lambda *a, **k: {"session": "pre"})
    import config
    monkeypatch.setitem(config.SESSION_CONSENSUS, "enabled", True)
    state = {"busy": False}
    monkeypatch.setattr(type(scanner), "is_scanning", property(lambda self: state["busy"]), raising=False)

    def fb():      # 2026-12-06 NEW-04：定案狀態停在待投遞（推播未走完）也算未完成，複查用完後告警
        state["busy"] = True
        return {"ok": True, "final_state": "pending_push"}
    monkeypatch.setattr(scanner, "run_consensus_fallback", fb)
    monkeypatch.setattr(sj, "_FINAL_RECHECK_MAX", 0)
    monkeypatch.setattr(store, "get_meta", lambda k, d=None: None)
    alerts = []
    monkeypatch.setattr(sj, "_alert_once", lambda *a, **k: alerts.append(a) or True)
    sj.job_consensus_fallback()
    assert alerts


# ── Codex R1#6：開機補跑遇到掃描占用也接上看門狗重查，重查次數存資料庫（重啟不歸零） ──
def test_boot_catchup_busy_schedules_watchdog_recheck(monkeypatch):
    import scheduled_jobs as sj
    from scanner import scanner
    from state_store import store
    import data_fetcher
    fixed = datetime(2026, 12, 7, 17, 10, tzinfo=TZ8)

    class _DT(datetime):
        @classmethod
        def now(cls, tz=None):
            return fixed
    monkeypatch.setattr(sj, "datetime", _DT)
    monkeypatch.setattr(data_fetcher, "get_market_session", lambda *a, **k: {"session": "post"})
    monkeypatch.setattr(sj, "_close_scan_done", lambda today: False)
    monkeypatch.setattr(type(scanner), "is_scanning", property(lambda self: True), raising=False)
    meta = {}
    monkeypatch.setattr(store, "get_meta", lambda k, d=None: meta.get(k, d))
    monkeypatch.setattr(store, "set_meta", lambda k, v: meta.__setitem__(k, v) or True)
    added = []

    class _S:
        def add_job(self, fn, trig, **k):
            added.append(fn)
    monkeypatch.setattr(sj, "scheduler", _S())
    sj.job_scan_boot_catchup()
    assert added == [sj.job_scan_watchdog]
    assert meta["scan_watchdog_recheck"] == {"date": "2026-12-07", "n": 1}


def test_watchdog_recheck_count_persisted(monkeypatch):
    import scheduled_jobs as sj
    from state_store import store
    meta = {"scan_watchdog_recheck": {"date": "2026-12-07", "n": sj._WATCHDOG_RECHECK_MAX}}
    monkeypatch.setattr(store, "get_meta", lambda k, d=None: meta.get(k, d))
    monkeypatch.setattr(store, "set_meta", lambda k, v: meta.__setitem__(k, v) or True)
    added, alerts = [], []

    class _S:
        def add_job(self, fn, trig, **k):
            added.append(fn)
    monkeypatch.setattr(sj, "scheduler", _S())
    monkeypatch.setattr(sj, "_alert_once", lambda *a, **k: alerts.append(a) or True)
    sj._watchdog_busy_recheck("2026-12-07", 0)
    assert not added and alerts


# ── Codex R1#7：CSV 只有標題加一筆、末尾無換行也要收；日期或必要欄位缺的列不採用 ──
def test_csv_single_row_without_trailing_newline(monkeypatch):
    text = "日期,賣權成交量,買權成交量,買賣權成交量比率%,賣權未平倉量,買權未平倉量,買賣權未平倉量比率%\n2026/12/04,1,2,50.0,3,4,75.0"

    class _R:
        status_code = 200
        content = text.encode("utf-8")
        headers = {"Content-Type": "text/csv"}

        def json(self):
            raise ValueError
    monkeypatch.setattr(taifex.requests, "get", lambda *a, **k: _R())
    raw = taifex._get("/PutCallRatio", tries=1)
    assert isinstance(raw, taifex.CsvText)
    rows = taifex.csv_rows(raw, "pcr")
    assert rows and rows[0]["Date"] == "20261204"


def test_csv_rows_drop_bad_date_or_missing_required():
    text = ("日期,賣權成交量,買權成交量,買賣權成交量比率%,賣權未平倉量,買權未平倉量,買賣權未平倉量比率%\n"
            ",1,2,50.0,3,4,75.0\n2026/12/04,1,2,50.0,3,4,\n2026/12/03,1,2,50.0,3,4,70.0\n")
    rows = taifex.csv_rows(text, "pcr")
    assert [r["Date"] for r in rows] == ["20261203"]


def test_csv_literal_official_headers():
    # 標題逐字寫死（不由受測的對照表反推），欄名拼錯時這個測試會失敗
    text = ("日期,契約,商品名稱(契約名稱),到期月份(週別),交易人類別,前五大交易人買方,前五大交易人賣方,"
            "前十大交易人買方,前十大交易人賣方,全市場未沖銷部位數\n"
            "2026/12/04,TX,臺股期貨,999912,0,30000,25000,45000,40000,100000\n")
    got = taifex.parse_large(taifex.csv_rows(text, "large"))
    assert got == {"top5_net": 5000, "top10_net": 5000, "market_oi": 100000, "top10_net_pct": 5.0, "date": "2026-12-04"}


# ── Codex R1#8：連線分類看底層例外型別，不靠字串 ──
def test_delivery_connect_classification_by_type(monkeypatch):
    import requests
    import delivery
    from urllib3.exceptions import MaxRetryError, NewConnectionError

    def boom_new(*a, **k):
        raise requests.exceptions.ConnectionError(MaxRetryError(None, "/x", NewConnectionError(None, "refused")))

    def boom_text(*a, **k):
        raise requests.exceptions.ConnectionError("Connection aborted: looks like Failed to resolve but is not")
    import telegram_bot
    monkeypatch.setattr(telegram_bot, "TELEGRAM_BOT_TOKEN", "1:x")
    monkeypatch.setattr(requests, "post", boom_new)
    assert delivery.send_once("1", "t")["result"] == "retryable"
    monkeypatch.setattr(requests, "post", boom_text)
    assert delivery.send_once("1", "t")["result"] == "unknown"


# ── 後端代理 #1：來源健康紀錄的錯誤字串去掉網址參數與 bot token ──
def test_source_health_scrub_error():
    import source_health
    s = source_health.scrub_error("HTTPSConnectionPool(host='api.x.com', port=443): Max retries exceeded with url: "
                                  "/v1/q?api_key=SECRET1&s=2 ; https://api.telegram.org/bot123456789:" + "A" * 35 + "/send")
    assert "SECRET1" not in s and "A" * 35 not in s and "api.x.com" in s


# ── Codex R1#11：月營收去重截斷時保留仍有效的鍵 ──
def test_seen_trim_keeps_active():
    seen = {f"k{i}": 1.0 for i in range(10)}
    out = app_module._seen_trim(seen, {"k0", "k1"}, 3)
    assert "k0" in out and "k1" in out and len(out) <= 3


# ── 後端代理 #6：通知去重表每週清 40 天前的列 ──
def test_prune_notice_log_called_weekly(monkeypatch):
    import scheduled_jobs as sj
    from state_store import store
    called = {}
    monkeypatch.setattr(store, "prune_meta_prefix", lambda p, d: 0)
    monkeypatch.setattr(store, "prune_notice_log", lambda d=40: called.setdefault("d", d) or 0)
    sj.job_prune_finmind_persist()
    assert called["d"] == 40


# ── 後端代理 #7：週六上午也輪詢資料新鮮度 ──
def test_freshness_offhours_includes_saturday():
    import inspect
    src = inspect.getsource(app_module.setup_scheduler)
    line = [x for x in src.splitlines() if 'id="freshness_poll_offhours"' in x][0]
    assert 'day_of_week="mon-sat"' in line


# ── Codex R1#12：融資、融券各自取值，只缺一類不整天丟掉 ──
def test_margin_one_side_missing_keeps_day():
    import inspect
    import finmind_data
    src = inspect.getsource(finmind_data)
    seg = src[src.index('mp, sp, mm = m.get("MarginPurchase")'):][:900]
    assert "if not (mp and sp)" not in seg


# ── Codex R1#13：備份額度用完時不先匯出整份資料 ──
def test_backup_quota_checked_before_export():
    import inspect
    import scheduled_jobs as sj
    src = inspect.getsource(sj)
    i_quota = src.index("tries >= _BACKUP_MAX_TRIES")
    i_export = src.index("text, n = shadow.export_csv()")
    assert i_quota < i_export


# ── Codex R1#14：補發推播前重查截止時間 ──
def test_boot_catchup_rechecks_deadline_before_push():
    import inspect
    import scheduled_jobs as sj
    src = inspect.getsource(sj.job_report_boot_catchup)
    assert "_past_deadline" in src


# ── 前端代理：空值不當 0、休市不顯示交易中、訊號日、資料狀態讀取失敗、頁首時間、週末日曆 ──
def test_overview_formatters_null_is_dash():
    src = _js("41-overview.js")
    for fn in ("const v3Fmt=", "const v3Sgn=", "const v3Cls=", "const v3Arr=", "function v4oPct("):
        seg = src[src.index(fn):][:120]
        assert "v==null||v===''" in seg, fn


def test_tw_session_respects_market_closed():
    assert "window._mktClosed" in _js("41-overview.js").split("function v4oSessions")[1][:2500]


def test_signal_ref_date_uses_trading_bar():
    src = _js("35-research-v5.js")
    assert "x8RefBar(" in src and "x8RefDate(h.generated_at)" not in src


def test_freshness_failure_not_stuck_loading():
    src = _js("42-today-history.js")
    body = src[src.index("async function pollFreshness"):][:600]
    assert "_err:true" in body


def test_page_header_says_opened_at():
    src = _js("31-search.js")
    assert "開啟於" in src and "更新</span>" not in src


def test_weekend_calendar_shows_next_week():
    src = _js("42-today-history.js")
    body = src[src.index("function v4oCal"):][:900]
    assert "wd>=5" in body


def test_position_missing_entry_stop_is_none(monkeypatch):
    monkeypatch.setattr(app_module, "_bars_since", lambda t, g: ({}, []))
    v = app_module._position_view({"id": 1, "ticker": "2330.TW", "direction": "buy", "generated_at": "2026-12-01T01:00:00"})
    assert v["entry"] is None and v["stop"] is None


def test_consensus_fallback_disabled_no_alert(monkeypatch):
    import scheduled_jobs as sj
    import config
    from scanner import scanner
    import data_fetcher
    monkeypatch.setattr(data_fetcher, "get_market_session", lambda *a, **k: {"session": "pre"})
    monkeypatch.setitem(config.SESSION_CONSENSUS, "enabled", False)
    monkeypatch.setattr(type(scanner), "is_scanning", property(lambda self: True), raising=False)
    monkeypatch.setattr(scanner, "run_consensus_fallback", lambda: None)
    alerts = []
    monkeypatch.setattr(sj, "_alert_once", lambda *a, **k: alerts.append(a) or True)
    sj.job_consensus_fallback()
    assert not alerts


# ── Claude 審查 #2：SSL 錯誤（可能已送出）不在迴圈內立即重送 ──
def test_deliver_does_not_immediately_resend_ssl(monkeypatch):
    import delivery
    calls = []

    def sender(chat, text, pm):
        calls.append(1)
        return {"result": "retryable", "error": "ssl:SSLError"}
    monkeypatch.setattr(delivery, "plan", lambda *a, **k: None)
    monkeypatch.setattr(delivery, "sweep_stale", lambda *a, **k: None)
    monkeypatch.setattr(delivery, "_claim", lambda key, tok=None: tok or "tok")
    monkeypatch.setattr(delivery, "_mark_tx", lambda key, tok: True)
    monkeypatch.setattr(delivery, "_finish", lambda *a, **k: None)
    monkeypatch.setattr(delivery, "status_of", lambda key: "retryable")
    monkeypatch.setattr(delivery.time, "sleep", lambda s: None)
    try:
        delivery.deliver("o", "k", "s", "t", recipients=[{"recipient_key": "1"}], sender=sender)
    except Exception:
        pass
    assert len(calls) == 1


# ── Claude 審查 #3／Codex R1#9：重建報告存檔失敗時保留固定代碼，前端依回應顯示 ──
def test_rebuild_save_failed_keeps_code(cl, monkeypatch):
    import reports
    monkeypatch.setattr(reports, "build_report", lambda kind: {"kind": kind, "saved": False})
    _login(cl, "owner-default@example.test")
    r = cl.post("/api/report/premarket/rebuild", headers=H)
    assert r.status_code == 503 and r.get_json().get("code") == "report_save_failed"


def test_rebuild_button_passes_kind_and_checks_response():
    assert "rpRebuild('${_x7.rk==='premarket'?'premarket':'postmarket'}')" in _js("34-radar-market.js")
    core = _js("30-core.js")
    body = core[core.index("async function rpRebuild"):core.index("async function fetchDailyReport")]
    assert "r.ok" in body and "report_save_failed" in body


# ── Claude 審查 #4：盤中走勢讀取失敗不說成「尚未累積」 ──
def test_intraday_failure_not_shown_as_empty():
    assert "今日分時暫時讀不到" in _js("34-radar-market.js")


# ══ Codex 第 2 輪 ══
def _fix_now(monkeypatch, sj, dt):
    class _DT(datetime):
        @classmethod
        def now(cls, tz=None):
            return dt
    monkeypatch.setattr(sj, "datetime", _DT)


def test_past_deadline_crosses_midnight(monkeypatch):
    import scheduled_jobs as sj
    _fix_now(monkeypatch, sj, datetime(2026, 12, 8, 0, 5, tzinfo=TZ8))
    assert sj._past_deadline("postmarket", "2026-12-07")             # 盤後報告日隔天 00:05 已過期
    assert not sj._past_deadline("postmarket", "2026-12-08")
    _fix_now(monkeypatch, sj, datetime(2026, 12, 7, 13, 31, tzinfo=TZ8))
    assert sj._past_deadline("premarket", "2026-12-07") and not sj._past_deadline("postmarket", "2026-12-07")


def test_ai_retry_no_push_after_deadline(monkeypatch):
    import scheduled_jobs as sj
    import reports
    _fix_now(monkeypatch, sj, datetime(2026, 12, 7, 13, 31, tzinfo=TZ8))
    monkeypatch.setattr(reports, "get_report", lambda kind, date=None: {"narrative_source": "rule"})
    built, pushed = [], []
    monkeypatch.setattr(reports, "build_report", lambda kind: built.append(kind) or {"narrative_source": "ai"})
    monkeypatch.setattr(sj, "_push_report_tg", lambda kind, rep: pushed.append(kind))
    sj._report_ai_retry("premarket", "2026-12-07", 1)
    assert not built and not pushed


def test_sync_report_latest_when_stale():
    import scheduled_jobs as sj
    data = {"report_premarket_latest": json.dumps({"date": "2026-12-04"})}

    class _S:
        def get_meta(self, k, d=None):
            return data.get(k, d)

        def set_meta(self, k, v):
            data[k] = v
            return True
    raw = json.dumps({"date": "2026-12-07", "kind": "premarket"})
    sj._sync_report_latest(_S(), "premarket", "2026-12-07", raw)
    assert json.loads(data["report_premarket_latest"])["date"] == "2026-12-07"


def test_rule_narrative_lag_only_on_taiex():
    import reports
    src = open(reports.__file__, encoding="utf-8").read()
    assert "今日官方日線尚未更新" in src and "官方日線尚未更新，以下為" not in src


def test_freshness_compare_skips_error_snapshot():
    src = _js("42-today-history.js")
    assert "_frLast&&!_frLast._err&&d.version!==_frLast.version" in src


def test_holdings_pnl_needs_entry():
    src = _js("33-signals-holdings.js")
    assert "p.last==null?null:p.entry==null?null:" in src and "op.some(p=>p.entry==null)" in src


# 2026-12-08 正式站日誌逐字複製的實際標題（帶「數量」字尾）：之前整批被判為無法辨識
def test_csv_large_headers_with_quantity_suffix_1208():
    text = ("日期,契約,商品名稱(契約名稱),到期月份(週別),交易人類別,前五大交易人買方數量,前五大交易人賣方數量,"
            "前十大交易人買方數量,前十大交易人賣方數量,全市場未沖銷部位數\n"
            "2026/12/05,TX,臺股期貨,999912,0,30000,25000,45000,40000,100000\n")
    got = taifex.parse_large(taifex.csv_rows(text, "large"))
    assert got == {"top5_net": 5000, "top10_net": 5000, "market_oi": 100000, "top10_net_pct": 5.0, "date": "2026-12-05"}


# Codex 12/08 審查：欄數錯位、無效日期、百分比／負值、大額日期不倒退
def test_csv_large_rejects_misaligned_and_bad_values_1208():
    import pytest
    hdr = ("日期,契約,商品名稱(契約名稱),到期月份(週別),交易人類別,前五大交易人買方數量,前五大交易人賣方數量,"
           "前十大交易人買方數量,前十大交易人賣方數量,全市場未沖銷部位數\n")
    # 千分位逗號沒加引號 → 欄數多一欄，整列不採用（不可錯位成 45 口）
    with pytest.raises(RuntimeError):
        taifex.csv_rows(hdr + "2026/12/05,TX,臺股期貨,999912,0,30000,25000,45,000,40000,100000\n", "large")
    assert taifex._iso("20260230") is None
    base = {"Contract": "TX", "SettlementMonth": "999912", "TypeOfTraders": "0", "Date": "20261205",
            "Top5Buy": "1", "Top5Sell": "0", "Top10Buy": "2", "Top10Sell": "0", "OIOfMarket": "100"}
    assert taifex.parse_large([base])["top10_net"] == 2
    assert taifex.parse_large([dict(base, Top10Buy="20%")]) is None
    assert taifex.parse_large([dict(base, OIOfMarket="-100")]) is None
    assert taifex.parse_large([dict(base, Date="20260230")]) is None


def test_merge_keep_last_large_no_regress_1208():
    old = {"rv": 2, "large": {"date": "2026-12-05", "top10_net": 10}}
    new = {"futures": {"items": {"x": 1}, "date": "2026-12-05"}, "large": {"date": "2026-12-04", "top10_net": 3}}
    assert taifex.merge_keep_last(new, old)["large"]["top10_net"] == 10
    new2 = {"futures": {"items": {"x": 1}, "date": "2026-12-05"}, "large": {"date": "2026-12-08", "top10_net": 3}}
    assert taifex.merge_keep_last(new2, old)["large"]["top10_net"] == 3


# Codex 12/08 第 2 輪：NaN／無限大、無效日期列、資料庫端大額日期不倒退
def test_taifex_nan_and_bad_date_rows_1208():
    assert taifex._num("NaN") is None and taifex._num("inf") is None and taifex._num("1,234") == 1234
    base = {"Contract": "TX", "SettlementMonth": "999912", "TypeOfTraders": "0", "Date": "20261205",
            "Top5Buy": "1", "Top5Sell": "0", "Top10Buy": "2", "Top10Sell": "0", "OIOfMarket": "100"}
    assert taifex.parse_large([dict(base, Top10Buy="NaN")]) is None
    fut = taifex.parse_futures([
        {"ContractCode": "臺股期貨", "Item": "外資及陸資", "Date": "20260230", "OpenInterest(Net)": "999"},
        {"ContractCode": "臺股期貨", "Item": "投信", "Date": "20261205", "OpenInterest(Net)": "10"},
        {"ContractCode": "臺股期貨", "Item": "自營商", "Date": "20261204", "OpenInterest(Net)": "77"},
        {"ContractCode": "小型臺指期貨", "Item": "投信", "Date": "20261205", "OpenInterest(Net)": "0"},
        {"ContractCode": "微型臺指期貨", "Item": "投信", "Date": "20261205", "OpenInterest(Net)": "0"}])
    assert fut["date"] == "2026-12-05" and set(fut["items"]) == {"投信"}
    opt = taifex.parse_options([
        {"ContractCode": "臺指選擇權", "Item": "外資及陸資", "CallPut": "CALL", "Date": "20260230", "OpenInterest(Net)": "5"},
        {"ContractCode": "臺指選擇權", "Item": "外資及陸資", "CallPut": "PUT", "Date": "20261205", "OpenInterest(Net)": "6"}])
    assert opt == {"外資及陸資": {"put_net_oi": 6.0}}


def test_update_hist_large_no_regress_in_db_1208():
    class St:
        def __init__(self): self.d = {"taifex_last": {"rv": 2, "futures": {"v": 2, "date": "2026-12-05", "items": {"x": {"equiv_net_oi": 9}}},
                                                       "large": {"date": "2026-12-05", "top10_net": 10}}}
        def get_meta(self, k): return self.d.get(k)
        def set_meta(self, k, v): self.d[k] = v
    st = St()
    data = {"futures": {"v": 2, "date": "2026-12-05", "items": {"外資及陸資": {"equiv_net_oi": 1}}},
            "large": {"date": "2026-12-04", "top10_net": 3}, "pcr": []}
    assert taifex.update_hist(st, data) == "2026-12-05"
    assert st.d["taifex_last"]["large"]["top10_net"] == 10


# Codex 12/08 第 3 輪：整批 NaN 不留日期、選擇權整批無日期不採用、鎖內再比一次大額日期
def test_taifex_round3_1208(monkeypatch):
    fut = taifex.parse_futures([{"ContractCode": "臺股期貨", "Item": "投信", "Date": "20261205", "OpenInterest(Net)": "NaN"}])
    assert fut == {"date": None, "items": {}}
    assert taifex.parse_options([{"ContractCode": "臺指選擇權", "Item": "外資及陸資", "CallPut": "CALL",
                                  "OpenInterest(Net)": "5"}]) == {}
    # 刷新期間另一條執行緒已寫入較新的大額資料：較舊結果最後寫入也不倒退
    newer = {"futures": {"v": 2, "date": "2026-12-05", "items": {"x": {}}}, "large": {"date": "2026-12-05", "top10_net": 10}}
    def fake_fetch():
        taifex._cache["v"] = newer
        return {"futures": {"v": 2, "date": "2026-12-05", "items": {"x": {}}}, "large": {"date": "2026-12-04", "top10_net": 3},
                "errors": []}
    monkeypatch.setattr(taifex, "fetch_taifex", fake_fetch)
    monkeypatch.setattr(taifex, "apply_finmind", lambda v: v)
    monkeypatch.setitem(taifex._cache, "v", None)
    monkeypatch.setitem(taifex._cache, "ts", 0.0)
    v = taifex.get_taifex(force=True)
    assert v["large"]["top10_net"] == 10


# Codex 12/08 第 4 輪：並行刷新缺大額時不清掉快取；選擇權較新一天整批無效時用較早的有效日
def test_taifex_round4_1208(monkeypatch):
    newer = {"futures": {"v": 2, "date": "2026-12-05", "items": {"x": {}}}, "large": {"date": "2026-12-05", "top10_net": 10}}
    def fake_fetch():
        taifex._cache["v"] = newer
        return {"futures": {"v": 2, "date": "2026-12-05", "items": {"x": {}}}, "errors": []}
    monkeypatch.setattr(taifex, "fetch_taifex", fake_fetch)
    monkeypatch.setattr(taifex, "apply_finmind", lambda v: v)
    monkeypatch.setitem(taifex._cache, "v", None)
    monkeypatch.setitem(taifex._cache, "ts", 0.0)
    v = taifex.get_taifex(force=True)
    assert v["large"]["top10_net"] == 10 and "large" in v["stale"]
    # 保留的舊值原本標「沿用前次」：標記跟著保留
    m = taifex.merge_keep_last({"futures": {"v": 2, "date": "2026-12-05", "items": {"x": 1}}, "large": {"date": "2026-12-03"}},
                               {"large": {"date": "2026-12-04"}, "stale": ["large"]})
    assert m["large"]["date"] == "2026-12-04" and m["stale"] == ["large"]
    rows = [{"ContractCode": "臺指選擇權", "Item": "外資及陸資", "CallPut": "CALL", "Date": "20261205", "OpenInterest(Net)": "NaN"},
            {"ContractCode": "臺指選擇權", "Item": "外資及陸資", "CallPut": "CALL", "Date": "20261204", "OpenInterest(Net)": "7"}]
    assert taifex.options_date(rows) == "2026-12-04"
    assert taifex.parse_options(rows) == {"外資及陸資": {"call_net_oi": 7.0}}


# Codex 12/08 第 6 輪：同日較早抓到的結果晚到不覆蓋；冷啟動合併期間快取被換掉時以新快取重新合併
def test_taifex_round6_1208(monkeypatch):
    class St:
        def __init__(self): self.d = {"taifex_last": {"rv": 2, "futures": {"v": 2, "date": "2026-12-05", "items": {"x": {"equiv_net_oi": 9}}},
                                                       "fetched_at": 200.0, "large": {"date": "2026-12-05", "top10_net": 10}},
                                       "taifex_hist": {"2026-12-05": {"equiv": {"x": 9}, "pcr_oi": None}}}
        def get_meta(self, k): return self.d.get(k)
        def set_meta(self, k, v): self.d[k] = v
    st = St()
    old = {"rv": 2, "futures": {"v": 2, "date": "2026-12-05", "items": {"外資及陸資": {"equiv_net_oi": 1}}}, "fetched_at": 100.0,
           "large": {"date": "2026-12-05", "top10_net": 3}, "pcr": []}
    taifex.update_hist(st, old)
    assert st.d["taifex_last"]["large"]["top10_net"] == 10 and st.d["taifex_hist"]["2026-12-05"]["equiv"] == {"x": 9}
    db = {"rv": 2, "futures": {"v": 2, "date": "2026-12-05", "items": {"x": {}}}, "large": {"date": "2026-12-05", "top10_net": 10},
          "stale": ["large"]}
    calls = {"n": 0}
    def fin(v):
        calls["n"] += 1
        if calls["n"] == 1:
            taifex._cache["v"] = db                 # 合併期間網頁冷啟動載入資料庫值
        return v
    monkeypatch.setattr(taifex, "fetch_taifex", lambda: {"futures": {"v": 2, "date": "2026-12-05", "items": {"x": {}}}, "errors": []})
    monkeypatch.setattr(taifex, "apply_finmind", fin)
    monkeypatch.setitem(taifex._cache, "v", None)
    monkeypatch.setitem(taifex._cache, "ts", 0.0)
    v = taifex.get_taifex(force=True)
    assert v["large"]["top10_net"] == 10 and taifex._cache["v"] is v


def test_update_hist_single_lock_no_interleave_1208():
    """Codex 12/08 第 7 輪：較早的同日結果寫完 taifex_last 後，較新的不能插隊；歷史最後必須是較新的值。"""
    import threading, taifex
    paused, resume = threading.Event(), threading.Event()

    class Store:
        def __init__(self): self.values = {}
        def get_meta(self, k): return self.values.get(k)
        def set_meta(self, k, v):
            self.values[k] = v
            if k == "taifex_last" and v.get("fetched_at") == 1:
                paused.set()
                assert resume.wait(3)

    def data(n):
        return {"fetched_at": n, "futures": {"v": 2, "date": "2026-12-08", "items": {"x": {"equiv_net_oi": n}}}}

    s = Store()
    t1 = threading.Thread(target=lambda: taifex.update_hist(s, data(1)))
    t1.start()
    assert paused.wait(3)
    t2 = threading.Thread(target=lambda: taifex.update_hist(s, data(2)))
    t2.start()
    t2.join(0.3)
    assert t2.is_alive()                   # 較新的在等鎖，沒有插隊
    resume.set()
    t1.join(3); t2.join(3)
    assert s.values["taifex_last"]["fetched_at"] == 2
    assert s.values["taifex_hist"]["2026-12-08"]["equiv"] == {"x": 2}


class _MetaStore:
    def __init__(self, values=None, fail_read=(), fail_write=()):
        self.values, self.fail_read, self.fail_write = dict(values or {}), set(fail_read), set(fail_write)

    def get_meta(self, k, d=None):
        return d if k in self.fail_read else self.values.get(k, d)

    def read_meta(self, k):
        if k in self.fail_read:
            return ("error", None)
        return ("ok", self.values[k]) if k in self.values else ("missing", None)

    def set_meta(self, k, v):
        if k in self.fail_write:
            return False
        self.values[k] = v
        return True


def _fut(d, n, fa):
    return {"fetched_at": fa, "futures": {"v": 2, "date": d, "items": {"外資及陸資": {"equiv_net_oi": n}}}}


def test_update_hist_out_of_order_older_day_round8_1208():
    """Codex 12/08 第 8 輪：A（12/07 舊結果）延後，B（12/07 新結果）、C（12/08）先寫，A 最後不可蓋掉 12/07。"""
    import taifex
    s = _MetaStore()
    assert taifex.update_hist(s, _fut("2026-12-07", 2, 20)) == "2026-12-07"
    assert taifex.update_hist(s, _fut("2026-12-08", 3, 30)) == "2026-12-08"
    taifex.update_hist(s, _fut("2026-12-07", 1, 10))
    assert s.values["taifex_hist"]["2026-12-07"]["equiv"] == {"外資及陸資": 2}
    assert s.values["taifex_last"]["futures"]["date"] == "2026-12-08"


def test_update_hist_db_failures_round8_1208():
    import taifex
    old_hist = {"2026-12-05": {"equiv": {"外資及陸資": 5}, "pcr_oi": None}}
    s = _MetaStore({"taifex_hist": dict(old_hist)}, fail_read={"taifex_hist"})
    assert taifex.update_hist(s, _fut("2026-12-08", 3, 30)) is None
    assert s.values["taifex_hist"] == old_hist                        # 讀取失敗：不以只有今天的字典覆蓋
    s = _MetaStore(fail_read={"taifex_last"})
    assert taifex.update_hist(s, _fut("2026-12-08", 3, 30)) is None and "taifex_hist" not in s.values
    s = _MetaStore(fail_write={"taifex_hist"})
    assert taifex.update_hist(s, _fut("2026-12-08", 3, 30)) is None   # 寫入失敗：不回報已更新
    s = _MetaStore(fail_write={"taifex_last"})
    assert taifex.update_hist(s, _fut("2026-12-08", 3, 30)) is None


def test_options_pcr_no_regress_round8_1208():
    import taifex
    old = {"rv": 2, "futures": {"v": 2, "date": "2026-12-08", "items": {"x": {"equiv_net_oi": 1}}}, "options": {"外資及陸資": {"call_net_oi": 8}},
           "options_date": "2026-12-08", "pcr": [{"date": "2026-12-08", "oi_ratio": 120.0}], "stale": []}
    new = {"futures": {"v": 2, "date": "2026-12-08", "items": {"x": {"equiv_net_oi": 1}}}, "options": {"外資及陸資": {"call_net_oi": 7}},
           "options_date": "2026-12-07", "pcr": [{"date": "2026-12-07", "oi_ratio": 100.0}]}
    m = taifex.merge_keep_last(dict(new), old)
    assert m["options_date"] == "2026-12-08" and m["options"]["外資及陸資"]["call_net_oi"] == 8
    assert m["pcr"][-1]["date"] == "2026-12-08"
    s = _MetaStore({"taifex_last": dict(old, fetched_at=1)})
    taifex.update_hist(s, dict(new, fetched_at=2))
    assert s.values["taifex_last"]["options_date"] == "2026-12-08"
    assert s.values["taifex_last"]["pcr"][-1]["date"] == "2026-12-08"


def test_summary_db_newer_than_cache_after_restart_round8_1208(monkeypatch):
    import taifex
    cache = {"futures": {"v": 2, "date": "2026-12-07", "items": {"外資及陸資": {"tx_net_oi": 1, "equiv_net_oi": 1}}},
             "stale": [], "errors": []}
    monkeypatch.setattr(taifex, "_cache", {"ts": 9e18, "v": cache})
    db = {"rv": 2, "futures": {"v": 2, "date": "2026-12-08", "items": {"外資及陸資": {"tx_net_oi": 2, "equiv_net_oi": 2}}}}
    out = taifex.summary(_MetaStore({"taifex_last": db}))
    assert out["date"] == "2026-12-08" and "futures" in out["stale"]
    assert taifex._cache["v"]["futures"]["date"] == "2026-12-08"       # 記憶體快取也更新，之後合併不再倒退


def _tx_keep(seq, today="2026-12-08"):
    """依序把期交所回應丟進畫面用的 m6TxKeep，回傳每次之後畫面會用的那份（12/27：隱藏的舊期權列移除，規則搬到看得到的期權卡）。"""
    import json
    import shutil
    import subprocess
    if not shutil.which("node"):
        pytest.skip("no node")
    js = _js("34b-market-overview-sections.js")
    fn = js[js.index("var _m6Tx=null;"):js.index("/* ---------- 排行榜：條件篩選")]
    code = ("const x7Today=()=>%s;\n" % json.dumps(today)) + fn + (
        "console.log(JSON.stringify(%s.map(t=>m6TxKeep(t))));" % json.dumps(seq))
    r = subprocess.run(["node", "-e", code], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def _tx(date, n=1, **k):
    return dict({"date": date, "items": {"外資及陸資": {"tx_net_oi": n}}}, **k)


def test_frontend_taifex_strip_round8_1208():
    out = _tx_keep([_tx("2026-12-08", 2), _tx("2026-12-07", 1)])
    assert out[1]["date"] == "2026-12-08" and out[1]["items"]["外資及陸資"]["tx_net_oi"] == 2   # 晚到的舊回應不蓋回較舊日期
    # 只有 Put 也顯示；P/C 比、選擇權標示自己的日期
    m6 = _js("34-radar-market.js")
    assert "買權 ${v5S((O['外資及陸資']||{}).call_net_oi)} ／ 賣權 ${v5S((O['外資及陸資']||{}).put_net_oi)}" in m6
    assert "x6OtherDay(tx.pcr&&tx.pcr.date,tx.date)" in m6 and "x6OtherDay(tx.options_date,tx.date)" in m6
    assert "tx:m6TxKeep(tx)" in m6


def test_taifex_round9_1208(monkeypatch):
    import taifex, finmind_data as fm
    # 1) 歷史寫入失敗後，較早的同日結果晚到：補回歷史
    s = _MetaStore(fail_write={"taifex_hist"})
    assert taifex.update_hist(s, _fut("2026-12-08", 2, 20)) is None
    s.fail_write.clear()
    assert taifex.update_hist(s, _fut("2026-12-08", 1, 10)) == "2026-12-08"
    assert "2026-12-08" in s.values["taifex_hist"] and s.values["taifex_last"]["fetched_at"] == 20
    # 2) 同日重抓沒拿到 P/C 比、少一個法人：歷史只補不刪，taifex_last 保留完整期貨
    full = {"fetched_at": 30, "futures": {"v": 2, "date": "2026-12-08", "items": {"外資及陸資": {"equiv_net_oi": 5}, "投信": {"equiv_net_oi": 6}}},
            "pcr": [{"date": "2026-12-08", "oi_ratio": 110.0}]}
    s = _MetaStore()
    taifex.update_hist(s, full)
    part = {"fetched_at": 40, "futures": {"v": 2, "date": "2026-12-08", "items": {"投信": {"equiv_net_oi": 6}}}, "pcr": []}
    taifex.update_hist(s, part)
    h = s.values["taifex_hist"]["2026-12-08"]
    assert h["pcr_oi"] == 110.0 and set(h["equiv"]) == {"外資及陸資", "投信"}
    assert set(s.values["taifex_last"]["futures"]["items"]) == {"外資及陸資", "投信"}
    m = taifex.merge_keep_last(dict(part), dict(full, stale=[]))
    assert set(m["futures"]["items"]) == {"外資及陸資", "投信"}
    # 3) 重啟後期貨同日、選擇權／P/C 較舊：以資料庫較新的為準
    cache = {"futures": full["futures"], "options": {"外資及陸資": {"call_net_oi": 1}}, "options_date": "2026-12-07",
             "pcr": [{"date": "2026-12-07", "oi_ratio": 90.0}], "stale": [], "errors": []}
    monkeypatch.setattr(taifex, "_cache", {"ts": 9e18, "v": cache})
    db = {"rv": 2, "futures": full["futures"], "options": {"外資及陸資": {"call_net_oi": 2}}, "options_date": "2026-12-08",
          "pcr": [{"date": "2026-12-08", "oi_ratio": 110.0}]}
    out = taifex.summary(_MetaStore({"taifex_last": db}))
    assert out["options_date"] == "2026-12-08" and out["pcr"]["date"] == "2026-12-08"
    # 4) FinMind 無效日期不採用
    def get(_, fid, *a):
        return dict(ok=True, stale=False, error=None, rows=[
            dict(institutional_investors=w, long_open_interest_balance_volume=2, short_open_interest_balance_volume=1, date=d)
            for w in ("外資", "投信", "自營商") for d in ("2026-12-08", None)])
    monkeypatch.setattr(fm, "fm_get", get)
    assert fm.futures_inst()["date"] == "2026-12-08"


def test_frontend_taifex_seq_round9_1208():
    # 已顯示過就保留：這次失敗、沒有日期或沒有期貨資料，都沿用上一份；日期較新的一律採用（Codex 12/08 第 10 輪）
    out = _tx_keep([_tx("2026-12-07", 1), None, {"error": "x"}, {"date": "2026-12-08"}, _tx("2026-12-08", 3)])
    assert [o["date"] for o in out] == ["2026-12-07"] * 4 + ["2026-12-08"]
    assert _tx_keep([None]) == [None]


def test_taifex_round10_1208(monkeypatch):
    import taifex, finmind_data as fm
    # HIGH：不存在或未來的日期不採用
    assert not fm._valid_day("2099-02-30") and not fm._valid_day("2026-12-32") and not fm._valid_day("2099-01-02")
    assert fm._valid_day("2026-12-07")
    # 冷啟動：記憶體期貨為空、選擇權／P/C 較舊 → 以資料庫較新的為準
    db = {"rv": 2, "futures": {"v": 2, "date": "2026-12-08", "items": {"外資及陸資": {"tx_net_oi": 1, "equiv_net_oi": 1}}},
          "options": {"外資及陸資": {"call_net_oi": 2}}, "options_date": "2026-12-08",
          "pcr": [{"date": "2026-12-08", "oi_ratio": 110.0}]}
    monkeypatch.setattr(taifex, "get_taifex", lambda *a, **k: {
        "futures": {}, "options": {"外資及陸資": {"call_net_oi": 1}}, "options_date": "2026-12-07",
        "pcr": [{"date": "2026-12-07", "oi_ratio": 90.0}], "errors": []})
    out = taifex.summary(_MetaStore({"taifex_last": db}))
    assert out["date"] == "2026-12-08" and out["options_date"] == "2026-12-08" and out["pcr"]["date"] == "2026-12-08"
    # 歷史寫入失敗後，較舊、只有外資的結果晚到：用 taifex_last 較新的完整資料補
    full = {"fetched_at": 20, "futures": {"v": 2, "date": "2026-12-08", "items": {"外資及陸資": {"equiv_net_oi": 5}, "投信": {"equiv_net_oi": 6}}},
            "pcr": [{"date": "2026-12-08", "oi_ratio": 110.0}]}
    s = _MetaStore(fail_write={"taifex_hist"})
    assert taifex.update_hist(s, full) is None
    s.fail_write.clear()
    taifex.update_hist(s, {"fetched_at": 10, "futures": {"v": 2, "date": "2026-12-08", "items": {"外資及陸資": {"equiv_net_oi": 1}}}})
    h = s.values["taifex_hist"]["2026-12-08"]
    assert h["equiv"] == {"外資及陸資": 5, "投信": 6} and h["pcr_oi"] == 110.0
    # 同日少法人：歷史整份保留完整版本，不混用
    s = _MetaStore()
    taifex.update_hist(s, full)
    taifex.update_hist(s, {"fetched_at": 30, "futures": {"v": 2, "date": "2026-12-08", "items": {"外資及陸資": {"equiv_net_oi": 200}}}})
    assert s.values["taifex_hist"]["2026-12-08"]["equiv"] == {"外資及陸資": 5, "投信": 6}
    assert s.values["taifex_last"]["futures"]["items"]["外資及陸資"]["equiv_net_oi"] == 5


def test_taifex_round11_hist_repair_from_last_1208():
    """Codex 12/08 第 11 輪：歷史寫入失敗後，較早的結果晚到或之後只拿到部分法人，歷史都要補成 taifex_last 的版本。"""
    import taifex
    full = {k: {"equiv_net_oi": n, "tx_net_oi": n} for k, n in (("外資及陸資", 20), ("投信", 2), ("自營商", 3))}

    class St:
        def __init__(self):
            self.d = {"taifex_last": {"rv": 2, "futures": {"v": 2, "date": "2026-12-08", "items": full}, "fetched_at": 20.0,
                                      "pcr": [{"date": "2026-12-08", "oi_ratio": 120}]},
                      "taifex_hist": {"2026-12-08": {"equiv": {"外資及陸資": 10, "投信": 1, "自營商": 1}, "pcr_oi": 99, "fetched_at": 10.0}}}
        def get_meta(self, k): return self.d.get(k)
        def set_meta(self, k, v): self.d[k] = v
    st = St()
    late = {"futures": {"v": 2, "date": "2026-12-08", "items": {k: {"equiv_net_oi": 15} for k in full}}, "fetched_at": 15.0, "pcr": []}
    assert taifex.update_hist(st, late) == "2026-12-08"
    h = st.d["taifex_hist"]["2026-12-08"]
    assert h["equiv"]["外資及陸資"] == 20 and h["pcr_oi"] == 120 and h["fetched_at"] == 20.0
    assert st.d["taifex_last"]["fetched_at"] == 20.0          # 晚到的不蓋 taifex_last
    # 之後只拿到部分法人（較新抓取）：taifex_last 保留完整那份，歷史也用那份，不留舊版
    st2 = St()
    part = {"futures": {"v": 2, "date": "2026-12-08", "items": {"外資及陸資": {"equiv_net_oi": 30}}}, "fetched_at": 30.0, "pcr": []}
    assert taifex.update_hist(st2, part) == "2026-12-08"
    assert st2.d["taifex_hist"]["2026-12-08"]["equiv"]["外資及陸資"] == 20
    assert st2.d["taifex_hist"]["2026-12-08"]["pcr_oi"] == 120


def test_taifex_round11_future_date_and_finmind_stale_1208(monkeypatch):
    import taifex, finmind_data
    from datetime import datetime, timedelta
    fut = (datetime.utcnow() + timedelta(hours=8, days=3)).strftime("%Y%m%d")
    assert taifex._iso(fut) is None and taifex._iso("20261208") == "2026-12-08"
    items = {k: {"equiv_net_oi": 1, "tx_net_oi": 1} for k in ("外資及陸資", "投信", "自營商")}
    monkeypatch.setattr(taifex, "_need_newer", lambda cur: True)
    monkeypatch.setattr(finmind_data, "futures_inst", lambda: {"ok": True, "date": "2026-12-08", "items": items, "stale": True})
    v = taifex.apply_finmind({"futures": {"v": 2, "date": "2026-12-05", "items": items}, "stale": []})
    assert v["futures"]["source"] == "finmind" and "futures" in v["stale"]
    monkeypatch.setattr(finmind_data, "futures_inst", lambda: {"ok": True, "date": "2026-12-08", "items": items, "stale": False})
    v = taifex.apply_finmind({"futures": {"v": 2, "date": "2026-12-05", "items": items}, "stale": ["futures"]})
    assert "futures" not in v["stale"]


def test_frontend_taifex_round11_1208():
    opt = {"外資及陸資": {"call_net_oi": 5}}
    out = _tx_keep([_tx("2026-12-07", options=opt, options_date="2026-12-07", large={"date": "2026-12-07", "top10_net": 9}),
                    _tx("2026-12-08", options={"外資及陸資": {"call_net_oi": 1}}, options_date="2026-12-04", large=None)])
    # 各項獨立比日期、只進不退（第 12 輪）：期貨換新，選擇權與大額交易人沿用較新的那份並保留自己的日期
    assert out[1]["date"] == "2026-12-08" and out[1]["options"] == opt and out[1]["options_date"] == "2026-12-07"
    assert out[1]["large"] == {"date": "2026-12-07", "top10_net": 9}
    assert _tx_keep([_tx("2026-12-08", options=opt)])[0]["options"] is None        # 選擇權日期不明不顯示


def test_taifex_round12_futures_fa_and_future_date_1208(monkeypatch):
    """Codex 12/08 第 12 輪：沿用資料庫期貨時也沿用它的抓取時間；資料庫裡的未來日期不採用。"""
    import taifex
    full = {k: {"equiv_net_oi": n, "tx_net_oi": n} for k, n in (("外資及陸資", 20), ("投信", 2), ("自營商", 3))}

    class St:
        def __init__(self, last): self.d = {"taifex_last": last, "taifex_hist": {}}
        def get_meta(self, k): return self.d.get(k)
        def set_meta(self, k, v): self.d[k] = v
    st = St({"futures": {"v": 2, "date": "2026-12-08", "items": full}, "fetched_at": 10.0})
    part = {"futures": {"v": 2, "date": "2026-12-08", "items": {"外資及陸資": {"equiv_net_oi": 30}}}, "fetched_at": 30.0, "pcr": []}
    taifex.update_hist(st, part)
    assert st.d["taifex_last"]["futures_fa"] == 10.0 and st.d["taifex_last"]["futures"]["items"]["投信"]["equiv_net_oi"] == 2
    full2 = {k: {"equiv_net_oi": v["equiv_net_oi"] + 1, "tx_net_oi": 0} for k, v in full.items()}
    taifex.update_hist(st, {"futures": {"v": 2, "date": "2026-12-08", "items": full2}, "fetched_at": 20.0, "pcr": []})
    assert st.d["taifex_last"]["futures"]["items"]["投信"]["equiv_net_oi"] == 3          # 完整的 20 版不被當成晚到
    assert st.d["taifex_hist"]["2026-12-08"]["equiv"]["投信"] == 3
    # 未來日期
    from datetime import datetime
    monkeypatch.setattr(taifex, "_tpe_now", lambda: datetime(2026, 12, 8, 16, 0))
    st = St({"futures": {"v": 2, "date": "2026-12-30", "items": full}, "fetched_at": 99.0})
    st.d["taifex_hist"] = {"2026-12-30": {"equiv": {"外資及陸資": 1}}}
    assert taifex.update_hist(st, {"futures": {"v": 2, "date": "2026-12-08", "items": full}, "fetched_at": 1.0, "pcr": []}) == "2026-12-08"
    assert st.d["taifex_last"]["futures"]["date"] == "2026-12-08" and "2026-12-30" not in st.d["taifex_hist"]


def test_finmind_futures_rejects_garbage_date_suffix_1208(monkeypatch):
    import finmind_data as fd
    rows = []
    for fid in ("TX", "MTX", "TMF"):
        for who in ("外資", "投信", "自營商"):
            rows.append({"date": "2026-12-07-invalid", "institutional_investors": who,
                         "long_open_interest_balance_volume": 10, "short_open_interest_balance_volume": 5})
    monkeypatch.setattr(fd, "fm_get", lambda *a, **k: {"ok": True, "rows": rows, "stale": False, "error": None})
    assert fd.futures_inst()["ok"] is False


def test_taifex_round13_drop_future_and_backfill_prev_hist_1208(monkeypatch):
    """Codex 12/08 第 13 輪：資料庫各項未來日期逐項剔除；換日前補上前一天缺漏的歷史；FinMind 日期整欄驗證。"""
    import taifex, finmind_data
    from datetime import datetime
    monkeypatch.setattr(taifex, "_tpe_now", lambda: datetime(2026, 12, 8, 16, 0))
    r = taifex._drop_future({"rv": 2, "futures": {"v": 2, "date": "2026-12-08", "items": {"x": {}}}, "options": {"a": 1}, "options_date": "2026-12-30",
                             "large": {"date": "2026-12-30"}, "pcr": [{"date": "2026-12-07"}, {"date": "2026-12-30"}]}, "2026-12-08")
    assert "options" not in r and "large" not in r and [p["date"] for p in r["pcr"]] == ["2026-12-07"] and r["futures"]
    full = {k: {"equiv_net_oi": n, "tx_net_oi": n} for k, n in (("外資及陸資", 20), ("投信", 2), ("自營商", 3))}

    class St:
        def __init__(self): self.d = {"taifex_last": {"rv": 2, "futures": {"v": 2, "date": "2026-12-07", "items": full}, "fetched_at": 5.0,
                                                       "pcr": [{"date": "2026-12-07", "oi_ratio": 88}]}, "taifex_hist": {}}
        def get_meta(self, k): return self.d.get(k)
        def set_meta(self, k, v): self.d[k] = v
    st = St()
    assert taifex.update_hist(st, {"futures": {"v": 2, "date": "2026-12-08", "items": full}, "fetched_at": 9.0, "pcr": []}) == "2026-12-08"
    assert st.d["taifex_hist"]["2026-12-07"]["equiv"]["外資及陸資"] == 20 and st.d["taifex_hist"]["2026-12-07"]["pcr_oi"] == 88
    assert not finmind_data._FM_DAY_RE.fullmatch("2026-12-08Tgarbage") and finmind_data._FM_DAY_RE.fullmatch("2026-12-08 00:00:00")


def test_frontend_taifex_round13_1208():
    fut = _tx_keep([_tx("2026-12-08", pcr={"date": "2026-12-09", "oi_ratio": 1}, pcr_chg_5d=2)])[0]
    assert fut["pcr"] is None and "pcr_chg_5d" not in fut                  # 未來日期的項目不採用
    out = _tx_keep([_tx("2026-12-07", pcr={"date": "2026-12-07", "oi_ratio": 110}, pcr_chg_5d=3), _tx("2026-12-08", pcr_chg_5d=99)])
    assert out[1]["pcr"]["oi_ratio"] == 110 and out[1]["pcr_chg_5d"] == 3   # P/C 比與 5 日變化一起沿用


def test_taifex_round14_1208(monkeypatch):
    """Codex 12/08 第 14 輪：P/C 同日重複列去重、summary 各項各自採用資料庫較新值、未來歷史先清再套上限、FinMind 時間驗證。"""
    import taifex, finmind_data
    from datetime import datetime
    p = taifex.parse_pcr([{"Date": f"2026120{d}", "PutCallOIRatio%": str(100 + d)} for d in (1, 2, 3, 4, 5, 6, 6)])
    assert [x["date"] for x in p] == [f"2026-12-0{d}" for d in range(1, 7)]
    monkeypatch.setattr(taifex, "_tpe_now", lambda: datetime(2026, 12, 8, 16, 0))
    f = {"v": 2, "date": "2026-12-07", "items": {"外資及陸資": {"equiv_net_oi": 1}}}
    monkeypatch.setattr(taifex, "get_taifex", lambda force=False: {"futures": f, "large": {"date": "2026-12-07"}})

    class S:
        def get_meta(self, k):
            return {"rv": 2, "futures": dict(f, date="2026-12-09"), "large": {"date": "2026-12-08", "top10_net": 1}} if k == "taifex_last" else None
    assert taifex.summary(S())["large"]["date"] == "2026-12-08"
    assert not finmind_data._fm_day_ok("2026-12-08T99:99:99") and finmind_data._fm_day_ok("2026-12-08 13:45")


def test_taifex_round15_1208(monkeypatch):
    """Codex 12/08 第 15 輪：換日時前一日歷史比 taifex_last 舊也更新；summary 的 P/C 清單去重。"""
    import taifex
    full = {k: {"equiv_net_oi": n, "tx_net_oi": n} for k, n in (("外資及陸資", 20), ("投信", 2), ("自營商", 3))}

    class St:
        def __init__(self): self.d = {"taifex_last": {"rv": 2, "futures": {"v": 2, "date": "2026-12-07", "items": full}, "fetched_at": 20.0},
                                       "taifex_hist": {"2026-12-07": {"equiv": {"外資及陸資": 10}, "fetched_at": 10.0}}}
        def get_meta(self, k): return self.d.get(k)
        def set_meta(self, k, v): self.d[k] = v
    st = St()
    taifex.update_hist(st, {"futures": {"v": 2, "date": "2026-12-08", "items": full}, "fetched_at": 30.0, "pcr": []})
    assert st.d["taifex_hist"]["2026-12-07"]["equiv"]["外資及陸資"] == 20
    p = [{"date": f"2026-12-0{d}", "oi_ratio": 100 + d} for d in (1, 2, 3, 4, 5, 6, 6)]
    monkeypatch.setattr(taifex, "get_taifex", lambda force=False: {"futures": {"v": 2, "date": "2026-12-06", "items": {}}, "pcr": p})
    assert taifex.summary()["pcr_chg_5d"] == 5


def test_taifex_round16_1208(monkeypatch):
    """Codex 12/08 第 16 輪：舊版在前一天抓到、標成隔天的期貨不採用；沒有版本標記的舊歷史不當 5 日比較基準。"""
    import calendar, taifex
    from datetime import datetime
    fa = float(calendar.timegm(datetime(2026, 12, 7, 7, 0).timetuple()))   # 台北 12/07 15:00 抓取
    r = taifex._drop_future({"futures": {"v": 2, "date": "2026-12-08"}, "fetched_at": fa}, "2026-12-08")
    assert "futures" not in r                                              # 抓取當天 12/07，卻標 12/08
    assert "futures" in taifex._drop_future({"futures": {"v": 2, "date": "2026-12-07"}, "fetched_at": fa}, "2026-12-08")
    assert "futures" in taifex._drop_future({"futures": {"v": 2, "date": "2026-12-08"}, "fetched_at": 20.0}, "2026-12-08")
    days = [f"2026-12-0{d}" for d in range(1, 8)]
    p = [{"date": x, "oi_ratio": 100} for x in days]
    fut = {"v": 2, "date": days[-1], "items": {"外資及陸資": {"equiv_net_oi": -80000}}}
    monkeypatch.setattr(taifex, "get_taifex", lambda force=False: {"futures": fut, "pcr": p})
    monkeypatch.setattr(taifex, "_tpe_now", lambda: datetime(2026, 12, 7, 16, 0))

    class S:
        def __init__(self, v): self.h = {x: dict({"equiv": {"外資及陸資": -70000}}, **({"v": v} if v else {})) for x in days[:-1]}
        def get_meta(self, k): return self.h if k == "taifex_hist" else None
    assert taifex.summary(S(2))["foreign_chg_5d"] == -10000
    assert "foreign_chg_5d" not in taifex.summary(S(None))                 # 舊版歷史（可能混入未來資料）不採用


def test_taifex_round17_1208(monkeypatch):
    """Codex 12/08 第 17 輪：沒有驗證版本標記的期貨（部署前舊版存的）一律不採用；同日舊版歷史不擋、不沿用。"""
    import taifex
    from datetime import datetime
    assert "futures" not in taifex._drop_future({"futures": {"date": "2026-12-07", "items": {"外資及陸資": {}}}}, "2026-12-08")
    assert taifex.parse_futures([])["items"] == {} and "v" not in taifex.parse_futures([])
    monkeypatch.setattr(taifex, "_tpe_now", lambda: datetime(2026, 12, 8, 16, 0))
    full = {k: {"equiv_net_oi": n, "tx_net_oi": n} for k, n in (("外資及陸資", 20), ("投信", 2), ("自營商", 3))}

    class St:
        def __init__(self): self.d = {"taifex_last": {"rv": 2, "futures": {"date": "2026-12-08", "items": full}, "fetched_at": 9e9},
                                       "taifex_hist": {"2026-12-08": {"equiv": {"外資及陸資": -999, "投信": 1, "自營商": 1, "x": 1},
                                                                      "fetched_at": 9e9}}}
        def get_meta(self, k): return self.d.get(k)
        def set_meta(self, k, v): self.d[k] = v
    st = St()
    only = {"外資及陸資": {"equiv_net_oi": 20, "tx_net_oi": 20}}
    assert taifex.update_hist(st, {"futures": {"v": 2, "date": "2026-12-08", "items": only}, "fetched_at": 30.0, "pcr": []}) == "2026-12-08"
    h = st.d["taifex_hist"]["2026-12-08"]
    assert h["v"] == 2 and h["equiv"] == {"外資及陸資": 20}        # 不沿用舊版（未驗證）的整份口數
    assert st.d["taifex_last"]["futures"]["v"] == 2                 # 舊版 taifex_last 期貨已剔除，改存本版驗證的


def test_taifex_round18_1208():
    """Codex 12/08 第 18 輪：整筆紀錄沒有版本標記（部署前舊版存的）時，選擇權、P/C 比、大額交易人也不採用。"""
    import taifex
    legacy = {"options": {"a": 1}, "options_date": "2026-12-08", "large": {"date": "2026-12-08"},
              "pcr": [{"date": "2026-12-08", "oi_ratio": 1}]}
    r = taifex._drop_future(legacy, "2026-12-08")
    assert not any(k in r for k in ("options", "options_date", "large", "pcr"))
    r = taifex._drop_future(dict(legacy, rv=2), "2026-12-08")
    assert r["options"] and r["large"] and r["pcr"]


def test_taifex_claude_review_1208(monkeypatch):
    """Claude 審查 12/08：資料庫沒有可用期貨時冷啟動先放占位、不同步等期交所；新鮮度也不採用舊版紀錄。"""
    import taifex, freshness
    calls = []
    monkeypatch.setattr(taifex, "_cache", {"v": None, "ts": 0.0})
    monkeypatch.setattr(taifex, "fetch_taifex", lambda: calls.append(1) or {"errors": [], "stale": []})
    monkeypatch.setattr(taifex.threading, "Thread", lambda *a, **k: type("T", (), {"start": lambda self: None})())

    class S:
        def get_meta(self, k, d=None):
            return {"futures": {"date": "2026-12-08", "items": {"外資及陸資": {}}}} if k == "taifex_last" else d
    out = taifex.summary(S())
    assert calls == [] and not out.get("date")                  # 沒有同步抓取；畫面照實沒有日期
    monkeypatch.setattr(taifex, "_cache", {"v": None, "ts": 0.0})
    import state_store
    monkeypatch.setattr(state_store, "store", S())
    assert freshness.current_dates().get("taifex") is None      # 舊版（無版本標記）期貨日期不採用
    out = _tx_keep([_tx("2026-12-08", 2), _tx("2026-12-09", 7)])           # 前端也不採用未來日期
    assert out[1]["date"] == "2026-12-08" and _tx_keep([_tx("2026-12-09")]) == [None]


def test_pre_scan_restart_pauses_scheduler_before_kill(monkeypatch):
    """2026-12-20：16:15 主動重啟先暫停排程，避免關閉中的執行緒池再收工作（每天兩筆假錯誤）。"""
    import scheduled_jobs as sj
    import data_fetcher
    import os
    from scanner import scanner
    monkeypatch.setattr(data_fetcher, "get_market_session", lambda *a, **k: {"session": "after_close"})
    monkeypatch.setattr(type(scanner), "is_scanning", property(lambda self: False))
    order = []

    class _S:
        def pause(self): order.append("pause")
        def resume(self): order.append("resume")
    monkeypatch.setattr(sj, "scheduler", _S())
    monkeypatch.setattr(os, "kill", lambda *a: order.append("kill"))
    sj.job_pre_scan_restart()
    assert order[:2] == ["pause", "kill"]
