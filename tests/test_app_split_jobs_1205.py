"""2026-12-05 app.py 拆分第二階段：排程工作本體搬到 scheduled_jobs.py。守住三件事：
1. scheduled_jobs 不 import app（app 是組裝點；反向依賴會變成循環匯入）。
2. app 重新匯出的名稱和 scheduled_jobs 裡的是同一個物件（站主手動觸發端點、health.py 讀 app.scheduler 都照舊）。
3. setup_scheduler 仍在 app.py，用到的工作都找得到。"""
import ast
import inspect
import os

import app
import scheduled_jobs

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_scheduled_jobs_does_not_import_app():
    tree = ast.parse(open(os.path.join(ROOT, "scheduled_jobs.py"), encoding="utf-8").read())
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            assert all(a.name.split(".")[0] != "app" for a in n.names), ast.dump(n)
        if isinstance(n, ast.ImportFrom):
            assert (n.module or "").split(".")[0] != "app", ast.dump(n)


def test_reexports_are_same_objects():
    tree = ast.parse(open(os.path.join(ROOT, "scheduled_jobs.py"), encoding="utf-8").read())
    defined = [n.name for n in tree.body if isinstance(n, ast.FunctionDef)]
    assert len(defined) > 60
    for name in defined:
        assert getattr(app, name) is getattr(scheduled_jobs, name), name
    for name in ("scheduler", "SCHEDULER_OK", "TZ_TAIPEI", "_HEALTH_WATCH_KEY", "_MISSED_QUIET", "_ADDON_SLOTS"):
        assert getattr(app, name) is getattr(scheduled_jobs, name), name


def test_setup_scheduler_stays_in_app_and_references_resolve():
    assert app.setup_scheduler.__module__ == "app"
    assert app.job_positions_warm.__module__ == "app"          # 依賴持倉路由快取，留在 app.py
    src = inspect.getsource(app.setup_scheduler)
    used = {n.id for n in ast.walk(ast.parse(src)) if isinstance(n, ast.Name) and n.id.startswith("job_")}
    assert len(used) > 40
    for name in used:
        assert callable(getattr(app, name, None)), name


def test_logger_name_unchanged():
    """Render 日誌格式含 %(name)s；拆分後排程工作的日誌名稱仍是 app。"""
    assert scheduled_jobs.logger.name == "app"


def _names_app_imports_from_jobs():
    tree = ast.parse(open(os.path.join(ROOT, "app.py"), encoding="utf-8").read())
    for n in tree.body:
        if isinstance(n, ast.ImportFrom) and n.module == "scheduled_jobs":
            return [a.name for a in n.names]
    raise AssertionError("app.py 沒有 from scheduled_jobs import (...)")


def test_missing_apscheduler_keeps_site_bootable(monkeypatch):
    """缺 APScheduler／pytz 時，拆分前只停用排程、網站照常啟動；拆分後 app.py 匯入的每個名稱都要有佔位值。"""
    import importlib.util
    import sys
    for mod in ("apscheduler", "apscheduler.schedulers.background", "apscheduler.triggers.cron",
                "apscheduler.events", "pytz"):
        monkeypatch.setitem(sys.modules, mod, None)          # 匯入時觸發 ImportError
    spec = importlib.util.spec_from_file_location("_sj_noaps", os.path.join(ROOT, "scheduled_jobs.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.SCHEDULER_OK is False
    missing = [n for n in _names_app_imports_from_jobs() if not hasattr(mod, n)]
    assert not missing, missing
    assert mod.TZ_TAIPEI is not None
    from datetime import datetime, timedelta
    assert mod.TZ_TAIPEI.utcoffset(datetime(2026, 12, 5)) == timedelta(hours=8)


def test_missing_apscheduler_full_app_import_in_subprocess(tmp_path):
    """Codex 12/05：真的 import app（不只 scheduled_jobs）——缺 APScheduler／pytz 時網站照常建立、路由齊全。"""
    import subprocess
    import sys
    code = (
        "import sys, os\n"
        "for m in ('apscheduler','apscheduler.schedulers.background','apscheduler.triggers.cron','apscheduler.events','pytz'):\n"
        "    sys.modules[m] = None\n"
        "sys.path.insert(0, %r)\n"
        "import config; config.SYSTEM['db_path'] = %r\n"
        "import app\n"
        "import json\n"
        "rules = sorted((r.rule, ','.join(sorted(r.methods)), r.endpoint) for r in app.app.url_map.iter_rules())\n"
        "print('OK', app.SCHEDULER_OK, len(rules), json.dumps(rules, separators=(',', ':')))\n"
        "sys.stdout.flush(); os._exit(0)\n" % (ROOT, str(tmp_path / "t.db")))
    env = {k: v for k, v in os.environ.items() if k not in ("DATABASE_URL", "TELEGRAM_BOT_TOKEN", "PUBLIC_URL")}
    env["DB_PATH"] = str(tmp_path / "t.db")
    r = subprocess.run([sys.executable, "-c", code], cwd=str(tmp_path), env=env, capture_output=True, text=True,
                       timeout=180)
    line = [x for x in r.stdout.splitlines() if x.startswith("OK ")]
    assert line, r.stderr[-2000:]
    import json
    _, ok, n, rules_missing = line[0].split(" ", 3)
    assert ok == "False", "缺套件組必須真的停用排程支援"
    env2 = dict(env, DISABLE_SCHEDULER="1")                  # 正常匯入時不啟動排程（不跑任何開機工作）
    code2 = code.replace("for m in ('apscheduler','apscheduler.schedulers.background','apscheduler.triggers.cron',"
                         "'apscheduler.events','pytz'):\n    sys.modules[m] = None\n", "")
    assert code2 != code
    r = subprocess.run([sys.executable, "-c", code2], cwd=str(tmp_path), env=env2, capture_output=True, text=True,
                       timeout=180)
    line2 = [x for x in r.stdout.splitlines() if x.startswith("OK ")]
    assert line2, r.stderr[-2000:]
    _, ok2, n2, rules_normal = line2[0].split(" ", 3)
    assert ok2 == "True", "正常組必須真的啟用排程支援（否則兩組都停用也會相同）"
    # 直接逐筆比對排序後的路由（規則、方法、端點），不靠雜湊或數量（Codex 12/05 第4輪）
    assert json.loads(rules_missing) == json.loads(rules_normal), "缺套件時的路由表必須與正常時完全相同"
    assert int(n) == int(n2) == len(app.app.url_map._rules)


def test_overdue_prev_not_reexported():
    """_overdue_prev 在 scheduled_jobs 以 global 重新綁定，app 的副本會過期，所以不重新匯出。"""
    assert "_overdue_prev" not in _names_app_imports_from_jobs()


def _run_setup(monkeypatch, running):
    import sys
    calls = []

    class _Sched:
        def add_job(self, *a, **k):
            calls.append(k.get("id"))

        def __getattr__(self, n):
            return lambda *a, **k: calls.append(n)
    s = _Sched()
    s.running = running
    monkeypatch.delitem(sys.modules, "pytest", raising=False)
    monkeypatch.delenv("DISABLE_SCHEDULER", raising=False)
    monkeypatch.setattr(app, "SCHEDULER_OK", True)           # 一定走到「已在執行」判斷，不靠停用分支空過
    monkeypatch.setattr(app, "scheduler", s)
    try:
        app.setup_scheduler()
    finally:
        import pytest as _p  # noqa: F401  （放回 sys.modules，monkeypatch 也會還原）
    return calls


# 拆分前（adf8e67 的父提交）實際註冊的 64 個排程 id；新增或移除排程時要同步更新這份清單
_BASELINE_JOB_IDS = set("""release_origin desk_alerts order_desk order_desk_close member_close member_close_last member_notify member_notify_15 member_notify_16 official_bars_backfill revenue_backfill gap_repair price_ranks calendar_sources calendar_boot etf_official etf_nav etf_boot macro_us macro_tw macro_boot security_learn security_weekly vuln_watch security_check security_boot op_confirm_sweep inst_fix_once inst_recheck qty_audit_boot fallback_recon weekly_review member_events member_events_retry mem_summary perf_daily_flush regime_research warm_research_maps hot_quotes 
    addon_boot_catchup addon_scan_0600 addon_scan_1830 addon_scan_2200 addon_watchdog_0600
    addon_watchdog_1830 addon_watchdog_2200 boot_restart_notice collect_inst consensus_fallback
    daily_health_report daily_scan econ_warm econ_warm_boot final_bars finmind_warm
    finmind_warm_boot freshness_boot_log freshness_poll freshness_poll_offhours freshness_quick health_watch
    intraday_check intraday_snapshot learning_backup learning_backup_boot llm_usage_flush
    market_extras market_extras_boot market_overview_warm market_overview_warm_boot morning_brief
    news_watch news_watch_boot positions_warm postmarket_report pre_scan_restart
    premarket_cache_refresh premarket_report premarket_scan privacy_purge prune_finmind_persist
    prune_ohlcv_hourly refresh_universe refresh_universe_stale report_boot_catchup rescale_open_once
    research_snapshot research_snapshot_boot revenue_watch scan_boot_catchup scan_watchdog
    scheduler_tick shadow_resolve_boot shadow_resolve_daily twse_alt_probe typhoon_watch
    typhoon_watch_boot unpushed_boot_check warm_instrument warm_instrument_boot watch_ohlcv_warm
    world_warm world_warm_boot
""".split()) | {"final_boot_catchup", "orphan_backtests", "index_tick", "index_backfill"}   # 2026-12-06 NEW-05 開機補掃 08:20、SYS-02 孤兒回測；12/08 每分鐘指數取點


def test_setup_scheduler_first_load_registers_all_jobs(monkeypatch):
    """首次載入（排程器尚未啟動）必須照常註冊全部排程並啟動，不可被重入判斷誤擋。
    逐一比對 id 集合（Codex 12/05 第4輪：只比數量時，換掉一個 id 仍會通過）。
    REPORT_DELIVERY_LEDGER 沒開時 68 個（12/08 新增 index_tick、index_backfill；W10b 12/06 複審 #8；P0 租約 12/06 新增 final_boot_catchup、orphan_backtests）。"""
    monkeypatch.delenv("REPORT_DELIVERY_LEDGER", raising=False)
    calls = _run_setup(monkeypatch, running=False)
    ids = sorted(c for c in calls if c not in ("start", "add_listener") and c)
    assert "start" in calls
    assert len(_BASELINE_JOB_IDS) == 107   # 12/31 +desk_alerts（下單台通知補送）、 +order_desk、+order_desk_close（下單台與收盤核對，模擬券商）； 12/28 +price_ranks（多日排行）、+gap_repair（畫面歷史缺漏補抓）、+revenue_backfill（月營收歷史往前補）、+member_close×2、+member_notify×3（會員收盤後彙整與重要公告）、+official_bars_backfill；12/27 +calendar_sources、+calendar_boot（財經日曆）、+etf_official、+etf_nav、+etf_boot（ETF 官方淨值、費用、配息）、+macro_us、+macro_tw、+macro_boot（官方總經資料）、+security_learn（資安觀察寫入與平常值）、+security_weekly（資安週報）、+vuln_watch（套件弱點比對）、+security_check、+security_boot（資安自我檢查）、+op_confirm_sweep（重大操作確認補寄）、+inst_fix_once、+inst_recheck（法人舊資料補正與隔日核對）、+fallback_recon（備援事後對帳）、+weekly_review（每週學習摘要）、+member_events×2（自選股事件提醒）；12/26 −heartbeat（只寫除錯日誌，清掉）；12/08 +qty_audit_boot（股數契約唯讀對帳）；12/09 +mem_summary（記憶體概況）、+warm_research_maps（個股頁全市場表預熱）、+hot_quotes（重點清單 30 秒報價）；12/24 +perf_daily_flush（首頁 API 延遲跨部署累計）、+regime_research（市場狀態研究分類）
    assert len(ids) == len(set(ids)), "排程 id 重複"
    assert set(ids) == _BASELINE_JOB_IDS, (sorted(set(ids) - _BASELINE_JOB_IDS), sorted(_BASELINE_JOB_IDS - set(ids)))


def test_setup_scheduler_registers_report_retry_only_when_ledger_on(monkeypatch):
    """W10b 12/06 複審 #8：REPORT_DELIVERY_LEDGER=1 時才多註冊 report_delivery_retry（69 個）。"""
    monkeypatch.setenv("REPORT_DELIVERY_LEDGER", "1")
    calls = _run_setup(monkeypatch, running=False)
    ids = sorted(c for c in calls if c not in ("start", "add_listener") and c)
    assert len(ids) == len(set(ids)) == len(_BASELINE_JOB_IDS) + 1 == 108
    assert set(ids) == _BASELINE_JOB_IDS | {"report_delivery_retry"}


def test_setup_scheduler_skips_when_already_running(monkeypatch):
    """直接執行 python app.py 時 health.py 會再 import app 一次；排程器已在跑就不重複註冊。"""
    assert _run_setup(monkeypatch, running=True) == []


def test_market_rankings_is_reexported_not_copied():
    """2027-01-02 排行計算拆到 market_rankings.py：app 取到的是同一個函式與同一份快取，且該模組不反過來 import app。"""
    import market_rankings as mr
    tree = ast.parse(open(os.path.join(ROOT, "market_rankings.py"), encoding="utf-8").read())
    mods = [a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names] + \
           [n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)]
    assert "app" not in mods
    names = [n.name for n in tree.body if isinstance(n, ast.FunctionDef)]
    names += [t.id for n in tree.body if isinstance(n, ast.Assign) for t in n.targets if isinstance(t, ast.Name) and t.id not in ("_th", "logger")]
    assert len(names) >= 30
    for k in names:
        assert getattr(app, k) is getattr(mr, k), k
