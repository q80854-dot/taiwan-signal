"""診斷端點（/api/diagnostics*）——2026-12-05 第 3 階段自 app.py 搬出（行為不變）。

· 函式本體逐字搬移；原本直接使用的 app.py 全域名稱一律改成 `_core.名稱`，在「呼叫當下」才向 app 模組查找，
  所以測試或程式對 app 模組 monkeypatch／重新綁定的值（例如 `app._viewer_is_owner`、`app.datetime`）照樣生效。
· 路由仍以 `@_core.app.route(...)` 註冊在同一個 Flask app 上，端點名稱（函式名）、方法與裝飾器順序都與拆分前相同；
  路由表由 tests/test_routes_split_1205.py 逐筆比對拆分前的快照。
· 本模組由 app.py 在檔案後段匯入（匯入即註冊），此時 app 模組上方的全域都已定義。不要從其他地方先行匯入本模組（app 尚未載入時會直接拒絕）。
"""
import sys as _sys
if "app" not in _sys.modules:   # 先匯入本模組會讓 app 載入到一半就回頭讀本模組而失敗，所以直接拒絕（Codex 12/05）
    raise ImportError("routes.* 只能由 app.py 載入：請先 import app")
import app as _core  # noqa: E402  由 app.py 後段匯入；app 已在 sys.modules（見 app.py 的 setdefault）
from flask import jsonify, request

__all__ = ['api_diagnostics_inst_raw', 'api_diag_finmind', 'api_diag_finmind_inst', 'diagnostics_universe_thresholds', 'diagnostics_fundamentals_extra', 'diagnostics_quality_and_news', 'diagnostics_pending_signals', 'diagnostics', 'diagnostics_proxy_headers']

@_core.app.route("/api/diagnostics/inst_raw")
@_core.members.owner_required
@_core.admin_auth.admin_required
def api_diagnostics_inst_raw():
    """站主專用：檢視最新一日 inst_daily 原始存檔（法人張數加總＋前 N 檔），
    用來人工核對張數口徑是否正確。預設前 20 檔，可用 ?top=N 調整（上限 100）。"""
    try:
        from state_store import store
        top = request.args.get("top", type=int) or 20
        top = max(1, min(int(top), 100))
        return jsonify(store.get_inst_raw_debug(top))
    except Exception as e:
        _core.logger.error(f"api_diagnostics_inst_raw: {e}", exc_info=True)
        return jsonify({"error": str(e)}), 500


@_core.app.route("/api/diagnostics/finmind")
@_core.members.owner_required
def api_diag_finmind():
    """站主診斷：FinMind 財報三張表的實際欄位與最新一期原始列（供核對欄位、重新啟用財務比率）。
    路徑在 /api/diagnostics/ 之下，已由 members.gate 限站主存取。"""
    try:
        import finmind
        code = str(request.args.get("code", "2382"))[:10]
        return _core._owner_bounded("FinMind 診斷", f"diag:finmind:{code}", lambda: finmind.schema_probe(code))
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@_core.app.route("/api/diagnostics/finmind-inst")
@_core.members.owner_required
def api_diag_finmind_inst():
    """站主診斷：FinMind 個股法人資料的實際機構名稱(name)與最新一期原始列，
    用來核對『外資／投信／自營商』名稱是否如預期（供放心採用上櫃個股法人）。"""
    try:
        import finmind
        code = str(request.args.get("code", "2330"))[:10]
        return _core._owner_bounded("FinMind 法人診斷", f"diag:finmind-inst:{code}", lambda: finmind.institutional_probe(code))
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@_core.app.route("/api/diagnostics/universe_thresholds")
def diagnostics_universe_thresholds():
    """★ 新增：2026-09-26——唯讀診斷端點，回答「均量門檻調到多少張，全市場掃描
    會多納入幾檔股票」，供使用者在真正調整 config.py THRESH['min_avg_volume']
    （目前500張）之前先看到實際影響範圍，不用用猜的。見 stock_universe.py
    get_volume_threshold_distribution() 的說明。"""
    try:
        from stock_universe import get_volume_threshold_distribution
        return _core._owner_bounded("成交量門檻分布", "diag:universe_thresholds", get_volume_threshold_distribution)
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@_core.app.route("/api/diagnostics/fundamentals_extra")
def diagnostics_fundamentals_extra():
    """★ 新增：2026-09-27——使用者要求補上「估值面(本益比/股價淨值比/殖利率) +
    獲利品質」與「融券餘額 + 當沖比例（籌碼面風險）」。這兩塊的資料擷取層
    （fundamentals.fetch_valuation_map() / fetch_margin_short_map() /
    fetch_market_daytrading_overlay()，見該檔案說明與檔尾 TODO）已經打通，
    但還沒接進 signal_engine.py 的評分邏輯（設計方向留待使用者確認）。這個
    唯讀診斷端點讓人可以直接看到目前抓得到什麼資料、涵蓋幾檔股票，不用等
    評分邏輯接上才能檢視。query string 可傳 ?code=2330 只看單一檔。"""
    try:
        from fundamentals import fetch_valuation_map, fetch_margin_short_map, fetch_market_daytrading_overlay
        code = (request.args.get("code") or "").strip()

        def _build():
            valuation = fetch_valuation_map()
            margin_short = fetch_margin_short_map()
            overlay = fetch_market_daytrading_overlay()
            if code:
                return {
                    "code": code,
                    "valuation": valuation.get(code),
                    "margin_short": margin_short.get(code),
                    "market_daytrading_overlay": overlay,
                }
            return {
                "valuation_coverage": len(valuation),
                "margin_short_coverage": len(margin_short),
                "market_daytrading_overlay": overlay,
                "sample_codes": list(valuation.keys())[:5],
            }
        return _core._owner_bounded("估值與融券診斷", f"diag:fund_extra:{code[:10]}", _build)
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@_core.app.route("/api/diagnostics/quality_and_news")
def diagnostics_quality_and_news():
    """★ 新增：2026-09-28——使用者要求補上「獲利品質(毛利率/營業利益率趨勢)」
    跟「重大訊息公告(紅旗關鍵字)」，已接進 scanner.py 的評分邏輯（加減分，
    非硬性排除，理由見該檔案對應段落）。這個唯讀診斷端點讓人可以直接看到
    目前抓得到什麼資料、涵蓋幾檔股票，不用等下一次掃描才能檢視。query
    string 可傳 ?code=2330 只看單一檔。"""
    try:
        from fundamentals import fetch_profitability_quality_map, get_profitability_quality, fetch_material_news_risk_map
        code = (request.args.get("code") or "").strip()

        def _build():
            news = fetch_material_news_risk_map()
            if code:
                # 只有帶 ?code= 查單一檔時才呼叫 get_profitability_quality()
                # 做資料庫讀寫算趨勢——不帶 code 的整體檢視絕對不能對全市場
                # 900+ 檔都做一次，那是這次上線後修掉的效能問題（見
                # fundamentals.py fetch_profitability_quality_map() 的說明）。
                return {
                    "code": code,
                    "profitability_quality": get_profitability_quality(code),
                    "material_news_risk": news.get(code),
                }
            quality = fetch_profitability_quality_map()  # 只抓資料+快取，不碰DB
            return {
                "profitability_quality_coverage": len(quality),
                "material_news_risk_hits": len(news),
                "sample_quality_codes": list(quality.keys())[:5],
                "sample_news_codes": list(news.keys())[:5],
                "note": "profitability_quality_coverage 是當期資料覆蓋率，不含季度趨勢；"
                        "trend 只在帶 ?code= 查單一檔時才會計算並寫入資料庫。",
            }
        return _core._owner_bounded("獲利品質與重大訊息診斷", f"diag:quality_news:{code[:10]}", _build)
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@_core.app.route("/api/diagnostics/pending_signals")
def diagnostics_pending_signals():
    """★ 新增：2026-09-27——原本是臨時診斷端點，用來查清楚使用者回報的「已有14個
    持倉，暫停新增（上限5）」是不是逾期平倉邏輯失效。查證結果：不是——14筆訊號
    生成當時全部只有3天，遠低於 signal_expire_days=15，本來就還不該被強制平倉；
    真正原因是 run_daily_scan() 裡「單次掃描最多新增幾筆」原本只受
    TELEGRAM_CONFIG["max_signals_per_day"] 限制，跟 MAX_SIMULTANEOUS_POSITIONS
    完全脫鉤，已在 scanner.py 修正（見該檔案 run_daily_scan() 的說明）。這個端點
    留下來當常駐診斷用，方便之後隨時查目前未平倉訊號清單跟各自的天數，不用再
    另外寫一次。"""
    try:
        from state_store import store
        from datetime import datetime, timezone
        pending = store.get_pending_signals()
        now = datetime.now(timezone.utc)
        out = []
        for sig in pending:
            gen_at = sig.get("generated_at", "")
            age_days = None
            try:
                gen_dt = datetime.fromisoformat(gen_at.replace("Z", "+00:00"))
                if gen_dt.tzinfo is None:
                    gen_dt = gen_dt.replace(tzinfo=timezone.utc)
                age_days = (now - gen_dt).days
            except Exception:
                pass
            out.append({
                "id": sig.get("id"), "ticker": sig.get("ticker"), "code": sig.get("code"),
                "direction": sig.get("direction"), "status": sig.get("status"), "result": sig.get("result"),
                "stop_loss": sig.get("stop_loss"), "generated_at": gen_at, "age_days": age_days,
            })
        return jsonify({"count": len(out), "signals": out})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@_core.app.route("/api/diagnostics")
def diagnostics():
    def chk(m):
        try: __import__(m); return "✅ 已安裝"
        except: return "❌ 未安裝"
    # ★ 修正：2026-08-30——使用者反覆問「FUGLE_API_KEY 到底有沒有生效」，之前完全沒有
    #   任何一個地方可以直接查證，只能翻 log、看有沒有出現 fugle 來源的資料，很不透明。
    #   這裡直接檢查金鑰是否存在，並且實際打一次富果 API 驗證金鑰真的能用（不是只檢查
    #   環境變數有沒有設定——設定了但打錯字、額度用完、金鑰失效這些情況，只檢查「有沒有
    #   設定」是看不出來的）。金鑰本身不外洩，只回傳有效/無效的判斷結果。
    fugle_key_set = bool(_core.os.getenv("FUGLE_API_KEY", ""))
    fugle_status = "⚠️ 未設定 FUGLE_API_KEY"
    if fugle_key_set:
        try:
            # ★ 修正：2026-08-30——改用專門的 fugle_key_diagnostic()，用「2330」這個沒有
            #   爭議的真實股票代碼單獨測金鑰本身有沒有效，不再跟 TAIEX/TPEx 這兩個指數
            #   代碼是否被富果接受混在一起判斷，避免誤導。同時把實際 HTTP 狀態碼顯示出來。
            from realtime import fugle_key_diagnostic
            _test = fugle_key_diagnostic()
            fugle_status = ("✅ " if _test["ok"] else "❌ ") + _test["detail"]
        except Exception as e:
            fugle_status = f"❌ 金鑰已設定，但檢測過程發生錯誤：{e}"
    # ★ 修正：2026-09-03——使用者反映「訊號網站看得到、Telegram 卻收不到」，但
    #   之前 /api/diagnostics 完全沒有揭露 Telegram 端的設定狀態（TELEGRAM_CHAT_ID
    #   有沒有設定、訂閱名單裡有幾個人、admin 名單裡有沒有真的包含機主自己）。
    #   這裡補上這些資訊（不外洩實際 chat_id 數值，只回傳布林值/數量），
    #   讓機主自己就能查證設定是否正確，不用再靠翻 log 用猜的。
    telegram_status = {
        "telegram_chat_id_set":      bool(_core.TELEGRAM_CHAT_ID),
        "telegram_free_channel_set": bool(_core.TELEGRAM_FREE_CHANNEL),
    }
    try:
        from telegram_bot import get_subscriber_counts
        telegram_status["subscribers"] = get_subscriber_counts()
    except Exception as e:
        telegram_status["subscribers"] = f"❌ 讀取失敗：{e}"
    # ★ 新增：2026-09-24——讓K線持久化快取「有沒有真的在運作」可以直接從
    # 網站查證，不用翻資料庫。見 state_store.get_ohlcv_cache_stats()。
    try:
        from state_store import store
        ohlcv_cache_status = store.get_ohlcv_cache_stats()
    except Exception as e:
        ohlcv_cache_status = {"error": str(e)}
    # ★ 新增：2026-09-24——同理，讓融資餘額/月營收歷史回填「到底有沒有真的
    # 回填到資料」也能直接從網站查證。
    try:
        from state_store import store
        margin_dates = store.get_margin_chg_dates_covered()
        revenue_periods = store.get_monthly_revenue_periods_covered()
        macro_backfill_status = {
            "margin_days_covered": len(margin_dates),
            "margin_date_range": [margin_dates[0], margin_dates[-1]] if margin_dates else [],
            "revenue_months_covered": len(revenue_periods),
            "revenue_period_range": [revenue_periods[0], revenue_periods[-1]] if revenue_periods else [],
        }
    except Exception as e:
        macro_backfill_status = {"error": str(e)}
    # ★ 2026-12-20 工程審查 D04：風控每日虧損兩個來源的狀態（只讀、不通知；本端點只給站主）
    try:
        import health
        risk_daily_loss = health.risk_daily_loss_status()
    except Exception as e:
        _core.logger.warning(f"diagnostics risk_daily_loss: {e}")
        risk_daily_loss = {"state": "unknown"}
    return jsonify({
        "risk_daily_loss":  risk_daily_loss,
        "python":           _core.sys.version[:20],
        "yfinance":         chk("yfinance"),
        "apscheduler":      chk("apscheduler"),
        "requests":         chk("requests"),
        "flask":            chk("flask"),
        "telegram_token":   bool(_core.TELEGRAM_BOT_TOKEN),
        **telegram_status,
        "fugle_api_key":    fugle_status,
        "ohlcv_cache":      ohlcv_cache_status,
        "macro_backfill":   macro_backfill_status,
        "template_dir":     _core.TEMPLATE_DIR,
        "template_exists":  _core.os.path.exists(_core.os.path.join(_core.TEMPLATE_DIR, "dashboard.html")),
        "scheduler_running":_core.SCHEDULER_OK and _core.scheduler.running if _core.SCHEDULER_OK else False,
        "scheduled_jobs":  [j.id for j in _core.scheduler.get_jobs()] if _core.SCHEDULER_OK and _core.scheduler.running else [],
    })


@_core.app.route("/api/diagnostics/proxy_headers")
@_core.members.owner_required
@_core.admin_auth.admin_required
def diagnostics_proxy_headers():
    """★ 12/05 稽核 SEC-02（2026-12-06）：站主專用、唯讀。顯示「這一次請求」到達應用程式時實際帶的代理相關標頭，
    用來確認 Render（與前面若有的 Cloudflare）怎麼附加 X-Forwarded-For 等標頭，之後才能統一 client_ip() 的判斷。
    本次只顯示、不改任何來源 IP 判斷。只回代理相關標頭的值；其餘標頭只列名稱。
    Cookie、Authorization 與名稱含 token／key／secret／password／session／auth 的標頭一律只回「已遮蔽」，絕不回值。"""
    proxy_names = ("X-Forwarded-For", "X-Forwarded-Proto", "X-Forwarded-Host", "X-Forwarded-Port", "X-Real-IP",
                   "Forwarded", "Via", "CF-Connecting-IP", "CF-IPCountry", "CF-Ray", "CF-Visitor", "True-Client-IP",
                   "X-Request-Start", "Rndr-Id", "X-Render-Origin-Server", "X-Client-IP", "X-Cluster-Client-IP")
    secretish = ("cookie", "authorization", "token", "key", "secret", "password", "session", "auth")

    def _masked(name):
        n = name.lower()
        return any(s in n for s in secretish)
    got = {}
    for name in proxy_names:
        v = request.headers.get(name)
        if v is not None:
            got[name] = "（已遮蔽）" if _masked(name) else v[:300]
    xff = request.headers.get("X-Forwarded-For", "")
    segs = [x.strip() for x in xff.split(",")] if xff else []
    others = sorted({k for k, _ in request.headers.items()} - set(proxy_names), key=str.lower)
    try:
        picks = {"protect._ip（全域限流、封鎖）": _core.protect._ip(),
                 "admin_auth._ip（後台密碼失敗鎖定）": _core.admin_auth._ip(),
                 "app._client_ip": _core._client_ip()}
    except Exception as e:
        picks = {"error": type(e).__name__}
    return jsonify({
        "note": "唯讀診斷：只反映這一次請求。請用不同網路（手機行動網路、家用網路）各開一次比對；本端點不改任何判斷。",
        "remote_addr": request.remote_addr,
        "proxy_headers": got,
        "xff_segments": segs[:20],
        "xff_count": len(segs),
        "current_choice": picks,
        "other_header_names": [(k + "（值已遮蔽）") if _masked(k) else k for k in others][:60],
    })
