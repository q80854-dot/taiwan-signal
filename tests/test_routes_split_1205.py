"""第 3 階段路由拆分（2026-12-05）：行為不變的保證。

1. 路由表（規則、方法、端點名稱）與拆分前的快照逐筆相同。
2. 搬出去的端點，Flask 實際呼叫的就是 routes/ 模組裡的函式，且 app 模組同名重新匯出。
3. routes/ 模組不得自己持有 app.py 全域的副本：對 app 模組 monkeypatch 必須影響搬出去的端點。
（權限保護沿用原裝飾器與 before_request，另由 tests/test_attack_sim.py 以設定好登入的環境逐一驗證所有路由。）
"""
import ast
import json
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROUTE_MODULES = ("admin", "learning", "backtest", "diagnostics", "market", "research", "public", "trading", "trading_bridge", "stepup")
# 拆分之後才新增的路由（明確列出，其餘必須與拆分前快照完全相同）
ADDED_AFTER_SPLIT = [
    ["/api/calendar/event.ics", ["GET", "HEAD", "OPTIONS"], "api_calendar_ics"],      # 1/1 加入手機行事曆
    ["/api/admin/acceptance", ["GET", "HEAD", "OPTIONS"], "api_admin_acceptance"],   # 12/31 站主驗收表
    ["/api/admin/settings", ["GET", "HEAD", "OPTIONS"], "api_admin_settings"], ["/api/admin/settings", ["OPTIONS", "POST"], "api_admin_settings_set"],   # 12/31 站主可調設定
    ["/api/admin/notice", ["OPTIONS", "POST"], "api_admin_notice"],   # 12/31 站內公告
    ["/api/my/devices", ["GET", "HEAD", "OPTIONS"], "members.my_devices_get"], ["/api/my/devices/logout", ["OPTIONS", "POST"], "members.my_devices_logout"],   # 12/31 登入中的裝置（只有本人）
    ["/api/learning/winrate", ["GET", "HEAD", "OPTIONS"], "api_learning_winrate"],   # 12/31 勝率診斷（站主）
    ["/api/admin/live_quote", ["OPTIONS", "POST"], "live_quote.admin_live_quote"],   # 12/30 盤中即時報價開關（站主）
    ["/api/performance/quarters", ["GET", "HEAD", "OPTIONS"], "api_performance_quarters"],   # 12/29 每季成績單（站主）
    ["/api/admin/page_health", ["GET", "HEAD", "OPTIONS", "POST"], "page_health.page_health"],   # 1/1 站主裝置的畫面錯誤與載入秒數
    ["/api/my/page_use", ["OPTIONS", "POST"], "page_use.hit"], ["/api/admin/page_use", ["GET", "HEAD", "OPTIONS"], "page_use.report"],   # 12/29 各頁使用次數（只有總數）
    ["/api/news/filed", ["GET", "HEAD", "OPTIONS"], "api_news_filed"],   # 12/29 新公布的月營收與季報
    ["/api/news/market", ["GET", "HEAD", "OPTIONS"], "api_news_market"], ["/api/news/detail", ["GET", "HEAD", "OPTIONS"], "api_news_detail"],   # 12/29 全市場公告清單
    ["/api/market/trade-limits", ["GET", "HEAD", "OPTIONS"], "api_market_trade_limits"],   # 12/28 交易限制清單
    ["/api/market/chip-ranks", ["GET", "HEAD", "OPTIONS"], "api_market_chip_ranks"],   # 12/28 籌碼排行
    ["/api/market/price-ranks", ["GET", "HEAD", "OPTIONS"], "api_market_price_ranks"], ["/api/market/breadth-trend", ["GET", "HEAD", "OPTIONS"], "api_market_breadth_trend"],   # 12/28 多日排行、市場廣度
    ["/api/my/feed", ["GET", "HEAD", "OPTIONS"], "members.my_feed_get"], ["/api/my/feed/read", ["OPTIONS", "POST"], "members.my_feed_read"],   # 12/28 與我相關（本人）
    ["/api/my/notify", ["GET", "HEAD", "OPTIONS"], "members.my_notify_get"], ["/api/my/notify", ["OPTIONS", "PUT"], "members.my_notify_put"],
    ["/api/my/push", ["GET", "HEAD", "OPTIONS"], "members.my_push_get"], ["/api/my/push", ["OPTIONS", "POST"], "members.my_push_post"],
    ["/api/my/push", ["DELETE", "OPTIONS"], "members.my_push_delete"], ["/api/my/push/test", ["OPTIONS", "POST"], "members.my_push_test"],
    ["/sw.js", ["GET", "HEAD", "OPTIONS"], "members.service_worker"],
    ["/.well-known/tdmrep.json", ["GET", "HEAD", "OPTIONS"], "tdmrep_json"],   # 12/26 文字與資料探勘權利保留宣告
    ["/apple-touch-icon-precomposed.png", ["GET", "HEAD", "OPTIONS"], "apple_touch_icon"],   # 12/06 iOS 主畫面圖示
    ["/apple-touch-icon.png", ["GET", "HEAD", "OPTIONS"], "apple_touch_icon"],
    ["/hero/<name>", ["GET", "HEAD", "OPTIONS"], "hero_image"],   # 12/28 未登入頁首屏圖
    ["/api/admin/security/headers", ["GET", "HEAD", "OPTIONS"], "api_admin_security_headers"],   # 12/27 連線診斷（站主）
    ["/api/admin/trading/ready", ["GET", "HEAD", "OPTIONS"], "api_admin_trading_ready"],   # 12/31 下單台開通檢查（站主）
    ["/api/admin/security/learn", ["OPTIONS", "POST"], "api_admin_security_learn"],   # 12/27 自我檢查與學習（站主）
    ["/api/diagnostics/proxy_headers", ["GET", "HEAD", "OPTIONS"], "diagnostics_proxy_headers"],   # 12/06 SEC-02 站主唯讀診斷
    ["/api/market/index-contrib", ["GET", "HEAD", "OPTIONS"], "api_market_index_contrib"],   # 12/06 權值股貢獻點數
    ["/api/admin/engine/asof", ["GET", "HEAD", "OPTIONS"], "api_admin_engine_asof"],   # 1/1 當時看得到什麼（站主唯讀）
    ["/api/admin/engine/bars", ["GET", "HEAD", "OPTIONS"], "api_admin_engine_bars"],   # 12/27 異常日 K 明細（站主唯讀）
    ["/api/admin/site-log", ["GET", "HEAD", "OPTIONS"], "api_admin_site_log"],   # 12/29 較早的更新紀錄（站主唯讀）
    ["/api/admin/engine", ["GET", "HEAD", "OPTIONS"], "api_admin_engine"],   # 12/26 資料引擎（站主唯讀）
    ["/api/learning/weekly", ["GET", "HEAD", "OPTIONS"], "api_learning_weekly"],   # 12/27 每週學習摘要（站主）
    ["/api/learning/weekly/decide", ["OPTIONS", "POST"], "api_learning_weekly_decide"],
    ["/api/admin/recon", ["GET", "HEAD", "OPTIONS"], "api_admin_recon"],   # 12/26 數字對照（站主唯讀）
    ["/api/admin/scan_funnel/stocks", ["GET", "HEAD", "OPTIONS"], "api_admin_scan_funnel_stocks"],   # 12/26 漏斗逐檔（站主唯讀）
    ["/api/admin/scan_funnel", ["GET", "HEAD", "OPTIONS"], "api_admin_scan_funnel"],   # 12/08 篩選漏斗站主檢查
    ["/api/my/export", ["GET", "HEAD", "OPTIONS"], "members.my_export"],   # 12/28 下載自己輸入的資料
    ["/api/my/drawings", ["GET", "HEAD", "OPTIONS"], "members.my_drawings_get"],   # 12/26 K 線畫線（本人）
    ["/api/my/drawings", ["OPTIONS", "PUT"], "members.my_drawings_put"],
    ["/api/my/layouts", ["GET", "HEAD", "OPTIONS"], "members.my_layouts_get"],   # 12/26 圖表範本（本人）
    ["/api/my/layouts", ["OPTIONS", "PUT"], "members.my_layouts_put"],
    ["/api/market/daily", ["GET", "HEAD", "OPTIONS"], "api_market_daily"],   # 12/28 新版總覽盤後資料
    ["/api/timeline/<code>", ["GET", "HEAD", "OPTIONS"], "api_timeline"],   # 12/28 個股時間軸
    ["/api/etf", ["GET", "HEAD", "OPTIONS"], "api_etf"],   # 12/27 ETF 專區
    ["/api/calendar/feed", ["GET", "HEAD", "OPTIONS"], "api_calendar_feed"],      # 12/27 財經日曆
    ["/api/calendar/history", ["GET", "HEAD", "OPTIONS"], "api_calendar_history"],
    ["/api/macro", ["GET", "HEAD", "OPTIONS"], "api_macro"],   # 12/27 官方總經資料
    ["/api/macro/<key>", ["GET", "HEAD", "OPTIONS"], "api_macro_history"],
    ["/api/my/records", ["GET", "HEAD", "OPTIONS"], "members.my_records_get"],   # 12/27 個股筆記與持股成本（本人）
    ["/api/my/records", ["OPTIONS", "PUT"], "members.my_records_put"],
    ["/api/intraday/kline", ["GET", "HEAD", "OPTIONS"], "api_intraday_kline"],   # 12/08 加權指數當日 K 線
    ["/api/quotes/live", ["GET", "HEAD", "OPTIONS"], "api_quotes_live"],   # 12/09 重點清單 30 秒報價
    # 12/24 交易安全中心（S 階段：TOTP、交易登入；不下單）
    ["/trading", ["GET", "HEAD", "OPTIONS"], "trading_page"],
    ["/api/trading/status", ["GET", "HEAD", "OPTIONS"], "api_trading_status"],
    ["/api/trading/enroll/start", ["OPTIONS", "POST"], "api_trading_enroll_start"],
    ["/api/trading/enroll/confirm", ["OPTIONS", "POST"], "api_trading_enroll_confirm"],
    ["/api/trading/unlock", ["OPTIONS", "POST"], "api_trading_unlock"],
    ["/api/trading/lock", ["OPTIONS", "POST"], "api_trading_lock"],
    ["/api/trading/recover", ["OPTIONS", "POST"], "api_trading_recover"],
    ["/api/trading/desk", ["GET", "HEAD", "OPTIONS"], "api_trading_desk"],              # 12/31 下單台（模擬券商）
    ["/api/trading/desk/<act>", ["OPTIONS", "POST"], "api_trading_desk_do"],
    ["/api/trading/live", ["GET", "HEAD", "OPTIONS"], "api_trading_live"],              # 12/31 券商執行端：站主看的狀態、帳務、報價
    ["/api/trading/watch", ["OPTIONS", "POST"], "api_trading_watch"],
    ["/bridge/sync", ["DELETE", "GET", "HEAD", "OPTIONS", "PATCH", "POST", "PUT"], "bridge_sync"],   # 執行端專用，只認簽章
    # 12/27 重大操作兩步驟驗證
    ["/auth/owner-code", ["GET", "HEAD", "OPTIONS", "POST"], "members.auth_owner_code"],   # 12/31 站主登入第二關
    ["/op/<tok>", ["GET", "HEAD", "OPTIONS", "POST"], "op_confirm_page"],   # 12/27 重大操作本人確認（信裡的專用連結）
    ["/api/admin/stepup/status", ["GET", "HEAD", "OPTIONS"], "api_admin_stepup_status"],
    ["/api/admin/stepup/verify", ["OPTIONS", "POST"], "api_admin_stepup_verify"],
    ["/api/admin/stepup/enroll/start", ["OPTIONS", "POST"], "api_admin_stepup_enroll_start"],
    ["/api/admin/stepup/enroll/confirm", ["OPTIONS", "POST"], "api_admin_stepup_enroll_confirm"],
    ["/api/admin/stepup/reset", ["OPTIONS", "POST"], "api_admin_stepup_reset"],
    ["/api/admin/crawler", ["GET", "HEAD", "OPTIONS"], "api_admin_crawler"],   # 12/25 抓取模組站主監控
    ["/api/admin/manual_import", ["OPTIONS", "POST"], "api_admin_manual_import"],        # 12/27 站主手動匯入官方檔案
    ["/api/admin/crawler/decide", ["OPTIONS", "POST"], "api_admin_crawler_decide"],        # 12/25 v2 學習提議決定
    ["/api/admin/crawler/tune", ["OPTIONS", "POST"], "api_admin_crawler_tune"],        # 12/31 抓取時間自動調整
    ["/api/admin/crawler/diag/<int:at_ms>", ["GET", "HEAD", "OPTIONS"], "api_admin_crawler_diag"],  # 12/25 v2 診斷包樣本
    ["/api/admin/data-sop", ["GET", "HEAD", "OPTIONS"], "api_admin_data_sop"],    # 12/28 資料作業流程
    ["/api/admin/content-audit", ["GET", "HEAD", "OPTIONS"], "api_admin_content_audit"],    # 12/28 數字核對
    ["/api/admin/content-audit/release", ["OPTIONS", "POST"], "api_admin_content_audit_release"],
    ["/api/admin/crawler/feedback", ["OPTIONS", "POST"], "api_admin_crawler_feedback"],    # 12/25 v2 事件回饋
    ["/api/admin/health_watch", ["OPTIONS", "POST"], "api_admin_health_watch_run"],         # 12/27 立即健檢（原為 GET ?run=1）
    ["/api/admin/security", ["GET", "HEAD", "OPTIONS"], "api_admin_security"],                # 12/26 資安風控面板
    ["/api/admin/security/act", ["OPTIONS", "POST"], "api_admin_security_act"],             # 12/26 資安處置
]


# 12/27：會寫入資料的三個站主端點由 GET 改成 POST（拆分前的快照檔保持原樣，在這裡記錄差異）
NOW_POST = {"/api/learning/train", "/api/learning/backup", "/api/learning/compete"}


def _want_routes():
    with open(os.path.join(ROOT, "tests", "fixtures", "route_table_pre_split3.json"), encoding="utf-8") as f:
        old = [[r, ["OPTIONS", "POST"], e] if r in NOW_POST else [r, m, e] for r, m, e in json.load(f)]
        return sorted(old + ADDED_AFTER_SPLIT)


def test_route_table_identical_to_pre_split_snapshot(tmp_path):
    code = (
        "import sys, os, json\n"
        "sys.path.insert(0, %r)\n"
        "import config; config.SYSTEM['db_path'] = %r\n"
        "import app\n"
        "rules = sorted([r.rule, sorted(r.methods), r.endpoint] for r in app.app.url_map.iter_rules())\n"
        "print('OK ' + json.dumps(rules, separators=(',', ':')))\n"
        "sys.stdout.flush(); os._exit(0)\n" % (ROOT, str(tmp_path / "t.db")))
    env = {k: v for k, v in os.environ.items() if k not in ("DATABASE_URL", "TELEGRAM_BOT_TOKEN", "PUBLIC_URL")}
    env.update(DB_PATH=str(tmp_path / "t.db"), DISABLE_SCHEDULER="1")
    r = subprocess.run([sys.executable, "-c", code], cwd=str(tmp_path), env=env, capture_output=True, text=True,
                       timeout=180)
    line = [x for x in r.stdout.splitlines() if x.startswith("OK ")]
    assert line, r.stderr[-2000:]
    got = json.loads(line[0][3:])
    assert got == _want_routes()


def test_moved_views_are_route_module_functions():
    import app
    import importlib
    for name in ROUTE_MODULES:
        mod = importlib.import_module(f"routes.{name}")
        assert mod.__all__, name
        for fn_name in mod.__all__:
            fn = getattr(mod, fn_name)
            assert getattr(app, fn_name) is fn, fn_name
            # 端點名稱＝函式名；Flask 註冊的 view 是（可能經裝飾器包過的）同一個函式
            view = app.app.view_functions[fn_name]
            inner = view
            while hasattr(inner, "__wrapped__"):
                inner = inner.__wrapped__
            assert inner.__code__ is fn.__code__ or getattr(fn, "__wrapped__", None) is not None or view is fn, fn_name


def test_route_modules_hold_no_copies_of_app_globals():
    """模組層級只允許：docstring、import app as _core、from flask import …、__all__、函式定義。"""
    for name in ROUTE_MODULES:
        path = os.path.join(ROOT, "routes", f"{name}.py")
        tree = ast.parse(open(path, encoding="utf-8").read())
        for node in tree.body:
            if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
                continue
            if isinstance(node, ast.Import):
                assert [(a.name, a.asname) for a in node.names] in ([("app", "_core")], [("sys", "_sys")]), \
                    (name, ast.unparse(node))
                continue
            if isinstance(node, ast.If) and "_sys.modules" in ast.unparse(node.test):   # 載入順序防護
                assert all(isinstance(b, ast.Raise) for b in node.body), name
                continue
            if isinstance(node, ast.ImportFrom):
                assert node.module == "flask", (name, ast.unparse(node))
                continue
            if isinstance(node, ast.Assign) and [t.id for t in node.targets if isinstance(t, ast.Name)] == ["__all__"]:
                continue
            assert isinstance(node, ast.FunctionDef), (name, ast.unparse(node)[:80])


def test_monkeypatch_on_app_reaches_moved_route(monkeypatch):
    """搬出去的端點在呼叫當下才向 app 查名字：替換 app 上的全域要生效（拆分前的測試都靠這個）。"""
    import app
    import routes.admin as ra
    marker = {"n": 98765, "slow": 0, "recent": [{"total_ms": 4321, "parts": {}}]}
    monkeypatch.setattr(app, "_STATE_TIMING", marker)
    with app.app.test_request_context("/api/admin/perf"):
        rv = ra.api_admin_perf()
    body = (rv[0] if isinstance(rv, tuple) else rv).get_json()
    assert body["state_requests"] == 98765 and body["state_p95_ms_recent"] == 4321, body


def _run(tmp_path, body):
    code = ("import sys, os\n"
            "sys.path.insert(0, %r)\n"
            "import config; config.SYSTEM['db_path'] = %r\n" % (ROOT, str(tmp_path / "t.db"))) + body + \
           "\nsys.stdout.flush(); os._exit(0)\n"
    env = {k: v for k, v in os.environ.items() if k not in ("DATABASE_URL", "TELEGRAM_BOT_TOKEN", "PUBLIC_URL")}
    env.update(DB_PATH=str(tmp_path / "t.db"), DISABLE_SCHEDULER="1")
    r = subprocess.run([sys.executable, "-c", code], cwd=str(tmp_path), env=env, capture_output=True, text=True,
                       timeout=180)
    out = [x for x in r.stdout.splitlines() if x.startswith("OK ")]
    assert out, r.stderr[-2000:]
    return out[0][3:]


def test_importing_route_module_first_is_refused_cleanly(tmp_path):
    """Codex 12/05：先匯入路由模組要明確拒絕，且不能留下半套狀態；之後正常 import app 仍有全部路由。"""
    out = _run(tmp_path,
               "try:\n    import routes.admin\n    first = 'imported'\nexcept ImportError:\n    first = 'refused'\n"
               "import app\n"
               "print('OK', first, len(list(app.app.url_map.iter_rules())))")
    first, n = out.split()
    assert first == "refused"
    assert int(n) == len(_want_routes())


def test_reload_app_keeps_moved_routes(tmp_path):
    """Codex 12/05：importlib.reload(app) 建立新 Flask app 時，搬出去的路由也要掛上去（與拆分前相同）。"""
    out = _run(tmp_path,
               "import importlib, app\nold = app.app\nimportlib.reload(app)\n"
               "print('OK', app.app is not old, 'api_admin_jobs' in app.app.view_functions, "
               "'diagnostics' in app.app.view_functions, len(list(app.app.url_map.iter_rules())))")
    new_app, has_admin, has_diag, n = out.split()
    assert new_app == "True" and has_admin == "True" and has_diag == "True"
    assert int(n) == len(_want_routes())


def test_shadow_as_of_and_export_names_use_taipei_time():
    """12/05 拆分後審查：主機是 UTC；影子策略 as_of 與匯出檔名日期一律用臺北時間（原本早 8 小時／凌晨差一天）。"""
    import re
    src = open(os.path.join(ROOT, "routes", "admin.py"), encoding="utf-8").read()
    assert "datetime.now()" not in src
    assert len(re.findall(r"_core\.datetime\.now\(_core\.TZ_TAIPEI\)\.strftime\('%Y%m%d'\)", src)) == 2
    # 12/08 #233 移植：影子匯出的檔名與 X-Cutoff 共用同一個臺北時間 _now
    assert "_now = _core.datetime.now(_core.TZ_TAIPEI)" in src and "_now.strftime('%Y%m%d')" in src
    app_src = open(os.path.join(ROOT, "app.py"), encoding="utf-8").read()
    i = app_src.index("def api_strategy_shadow")
    body = app_src[i:app_src.index("\ndef ", i + 10)]
    assert '"as_of": datetime.now(TZ_TAIPEI).strftime(' in body and "strftime(\"%Y-%m-%d %H:%M:%S\")" in body
    assert "_t.strftime" not in body
