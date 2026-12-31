"""站主管理端點（/api/admin/*）——2026-12-05 第 3 階段自 app.py 搬出（行為不變）。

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
from flask import g, jsonify, request

__all__ = ['api_admin_acceptance', 'api_admin_settings', 'api_admin_settings_set', 'api_admin_notice', 'api_admin_manual_import', 'api_admin_deliveries', 'api_admin_data_sop', 'api_admin_jobs', 'api_admin_perf', 'api_admin_status', 'api_admin_login', 'api_admin_ping', 'api_admin_logout', 'api_admin_shadow', 'api_admin_tools', 'api_admin_tools_run', 'api_admin_challenger', 'api_admin_challenger_export', 'api_admin_export', 'api_admin_health_watch', 'api_admin_health_watch_run', 'api_admin_notify_prefs', 'api_admin_backup_verify', 'api_admin_ops', 'api_admin_data_gaps', 'api_admin_delivery_resend', 'api_admin_crawler', 'api_admin_crawler_feedback', 'api_admin_crawler_decide', 'api_admin_crawler_tune', 'api_admin_crawler_diag', 'api_admin_security', 'api_admin_security_act', 'api_admin_security_headers', 'api_admin_trading_ready', 'api_admin_security_learn', 'api_admin_content_audit', 'api_admin_content_audit_release']


def _body():
    b = request.get_json(silent=True)
    return {k: v for k, v in b.items() if isinstance(v, str)} if isinstance(b, dict) else {}


def _sec():
    import security_center
    return security_center


@_core.app.route("/api/admin/deliveries")
def api_admin_deliveries():
    """★ 2026-12-02 Codex 實作規劃 D1：推播投遞帳本（站主專屬讀取）。?status=unknown 可只看結果不確定的。"""
    try:
        import delivery
        st = request.args.get("status")
        st = st if st in delivery.STATUSES else None
        lim = max(1, min(int(request.args.get("limit", 100) or 100), 500))
        # W10b：訊號區塊只看訊號（設計 3.7 (a)）；站主報告另列統計與未完成的段落，站主確認後可逐段補送
        out = {"counts": delivery.counts_by_status(category="signal"),
               "rows": delivery.recent(lim, st, category="signal")}
    except Exception as e:
        _core.logger.warning(f"api_admin_deliveries: {e}")
        return jsonify({"error": "投遞紀錄暫時無法讀取"}), 503
    # 12/06 二審 #5：報告區塊各自降級（例如舊表缺 resend_of），不讓正式訊號的管理查詢跟著 503
    try:
        out["reports"] = {"counts": delivery.counts_by_status(category="report"),
                          "rows": delivery.recent(lim, st, category="report")}
    except Exception as e:
        _core.logger.warning(f"api_admin_deliveries reports: {e}")
        out["reports"] = {"counts": {}, "rows": [], "error": "報告投遞紀錄暫時無法讀取"}
    try:
        out["report_incomplete"] = delivery.report_incomplete()
    except Exception as e:
        _core.logger.warning(f"api_admin_deliveries report_incomplete: {e}")
        # 欄位名不含 _error：前端只讀中文訊息欄位（tests/test_review_fix_1204b.py 的約定）
        out["report_incomplete"], out["report_incomplete_unavailable"] = [], "報告未完成段落暫時無法讀取"
    # 2026-12-21 外部審查 E11／R01：帳本口徑的推播結果摘要（接受／結果不明／拒收／待送、接受率）。
    # ?since=／?until=（YYYY-MM-DD，台北交易日）可限定時間窗；讀不到只降級這一塊（不回假值、不讓整個查詢 503）
    try:
        out["ledger_summary"] = delivery.ledger_summary(category="signal", since=request.args.get("since"),
                                                        until=request.args.get("until"))
    except Exception as e:
        _core.logger.warning(f"api_admin_deliveries ledger_summary: {e}")
        out["ledger_summary"], out["ledger_summary_unavailable"] = None, "投遞帳本摘要暫時無法讀取"
    return jsonify(out)


@_core.app.route("/api/admin/jobs")
def api_admin_jobs():
    """★ 2026-12-02 Codex 實作規劃 M2：今天關鍵排程的應執行／完成狀態（站主專屬讀取）。"""
    try:
        import jobrun
        st = jobrun.status()
        st["scheduler_tick_min_ago"] = jobrun.tick_age_min()
        return jsonify(st)
    except Exception as e:
        _core.logger.warning(f"api_admin_jobs: {e}")
        return jsonify({"error": "排程紀錄暫時無法讀取"}), 503


@_core.app.route("/api/admin/scan_funnel")
def api_admin_scan_funnel():
    """★ 2026-12-08 篩選漏斗（站主版）：多帶批次代號、資料過期／未收盤／掃描錯誤／抽驗與「未入帳」原因。"""
    try:
        import scan_funnel
        from state_store import store
        st, audit = store.read_meta("last_scan_audit")
        hst, hist = store.read_scan_history(5)
        if st != "ok" or hst != "ok":
            return jsonify({"error": "掃描紀錄暫時無法讀取"}), 503
        return jsonify({"funnel": scan_funnel.build(audit, hist, True, scan_funnel.cached_selection_counts)})
    except Exception as e:
        _core.logger.warning(f"api_admin_scan_funnel: {e}")
        return jsonify({"error": "篩選漏斗暫時無法讀取"}), 503


@_core.app.route("/api/admin/scan_funnel/stocks")
@_core.members.owner_required
def api_admin_scan_funnel_stocks():
    """2026-12-26 漏斗逐檔（站主專用，只讀）：?run_id= 這批每一關的股票；?code= 一檔股票近 10 個資料日停在哪一關。"""
    import re
    code = (request.args.get("code") or "").strip().upper()
    rid = (request.args.get("run_id") or "").strip()
    if code and not re.fullmatch(r"[0-9]{4,6}[A-Z]?", code):
        return jsonify({"error": "請輸入 4 到 6 碼的股票代號"}), 400
    if not code and not re.fullmatch(r"[A-Za-z0-9_-]{4,64}", rid):
        return jsonify({"error": "缺少掃描批次"}), 400
    try:
        import scan_funnel
        return jsonify(scan_funnel.why(code) if code else scan_funnel.stocks(rid))
    except Exception as e:
        _core.logger.warning(f"api_admin_scan_funnel_stocks: {e}")
        return jsonify({"error": "逐檔紀錄暫時無法讀取"}), 503


@_core.app.route("/api/admin/perf")
def api_admin_perf():
    """★ 2026-12-02 Codex 實作規劃 P1：站主看 /api/state 分段耗時（最近 50 筆）與掃描資源觀測。/api/admin/ 為站主專屬讀取路徑。"""
    try:
        from scanner import resource_snapshot
        res = resource_snapshot()
    except Exception:
        res = None
    rec = list(_core._STATE_TIMING["recent"])
    tot = sorted(r["total_ms"] for r in rec)
    p95 = tot[min(len(tot) - 1, int(0.95 * len(tot)))] if tot else None
    out = {"state_requests": _core._STATE_TIMING["n"], "state_slow": _core._STATE_TIMING["slow"], "state_p95_ms_recent": p95,
           "state_recent": rec[-20:], "uptime_s": int(_core._time.time() - _core._PROC_START), "resources": res}
    # 12/21 外部審查 F01：伺服器端延遲分布（依路由模板，冷／暖分開，含狀態類別）。讀不到就給 None 與原因，不給空物件冒充「沒有請求」
    try:
        import mem_watch
        sp = mem_watch.perf_snapshot()
        out["routes"] = sp.pop("routes")
        out["server_perf"] = sp
    except Exception as e:
        _core.logger.warning(f"api_admin_perf routes: {type(e).__name__}")
        out["routes"], out["server_perf"] = None, {"error": "延遲分布暫時無法讀取"}
    try:
        import req_budget
        out["req_budget_stats"] = req_budget.status()      # 背景抓取：進行中的鍵、開始／合併／等不到次數
    except Exception:
        out["req_budget_stats"] = None
    try:
        import protect
        out["protect_stats"] = dict(protect.STATS)         # 短快取命中、限流、忙碌、參數錯誤、封鎖次數
    except Exception:
        out["protect_stats"] = None
    return jsonify(out)


@_core.app.route("/api/admin/status")
def api_admin_status():
    return _core.admin_auth.status()


@_core.app.route("/api/admin/login", methods=["POST"])
def api_admin_login():
    return _core.admin_auth.login()


@_core.app.route("/api/admin/ping", methods=["POST"])
def api_admin_ping():
    # 2026-12-24 資安 PR-B：會順延／結束後台登入的請求也要求自訂標頭（跨站表單帶不了），與其他站主動作一致
    if _core.request.headers.get("X-TS") != "1":
        return _core.jsonify({"error": "請求來源不正確"}), 403
    return _core.admin_auth.ping()


@_core.app.route("/api/admin/logout", methods=["POST"])
def api_admin_logout():
    if _core.request.headers.get("X-TS") != "1":
        return _core.jsonify({"error": "請求來源不正確"}), 403
    return _core.admin_auth.logout()


@_core.app.route("/api/admin/shadow")
@_core.members.owner_required
@_core.admin_auth.admin_required
def api_admin_shadow():
    try:
        import shadow
        return jsonify(shadow.overview())
    except Exception as e:
        _core.logger.error(f"api_admin_shadow: {e}", exc_info=True); return jsonify({"error": str(e)}), 500


@_core.app.route("/api/admin/recon")
@_core.members.owner_required
@_core.admin_auth.admin_required
def api_admin_recon():
    """2026-12-26 數字對照（站主專用，只讀）：掃描場次、待結算、兩種 R 值口徑各自算的是什麼。"""
    try:
        import recon
        return jsonify(recon.build())
    except Exception as e:
        _core.logger.warning(f"api_admin_recon: {e}")
        return jsonify({"error": "數字對照暫時無法讀取"}), 503


@_core.app.route("/api/admin/tools", methods=["GET"])
@_core.members.owner_required
@_core.admin_auth.admin_required
def api_admin_tools():
    """站主系統工具狀態：記憶體、記憶體快取筆數、最後掃描、市場時段、排程下次執行時間。
    讓站主一眼看到系統現況，搭配 POST 動作可自行處理故障（重抓、清快取、重掃、重判休市）。"""
    import data_fetcher as _df
    out = {"market": None, "cache_entries": None, "last_scan": None, "scanning": None, "memory_mb": None, "jobs": []}
    try: out["market"] = _df.get_market_session()
    except Exception: pass
    try: out["cache_entries"] = len(_df._cache)
    except Exception: pass
    try:
        from scanner import scanner
        out["last_scan"] = scanner.last_scan_at
        out["scanning"] = bool(scanner.is_scanning)
    except Exception: pass
    try:
        # 12/09：原本用 ru_maxrss（開機以來「最高」值）當目前記憶體；改成目前 RSS，另附上限、占比、最高值
        import mem_watch
        _m = mem_watch.describe()
        out["memory_mb"] = _m["rss_mb"]
        out["memory"] = _m
        import host_watch
        out["cpu"] = host_watch.describe()                 # 12/31：處理器目前值、今日高點、上限
        out["memory_relief"] = mem_watch.relief_history(5)  # 記憶體處置紀錄：處置前後與是否有效（12/26 階段 1）
        out["memory_recent"] = mem_watch.recent(8)          # 單一排程工作／請求期間增加 ≥20 MB 的紀錄
        out["memory_caches"] = mem_watch.cache_inventory(8)  # 前 8 大記憶體快取（會員模組不列入）
    except Exception: pass
    try:
        if _core.scheduler:
            for j in _core.scheduler.get_jobs():
                nr = getattr(j, "next_run_time", None)
                out["jobs"].append({"id": j.id, "next": nr.strftime("%Y-%m-%d %H:%M") if nr else None})
    except Exception: pass
    return jsonify(out)


@_core.app.route("/api/admin/tools", methods=["POST"])
@_core.members.owner_required
@_core.admin_auth.admin_required
@_core.audit_kept("tools")
def api_admin_tools_run():
    """站主一鍵維運動作。都是對既有功能的包裝，不改資料、可重複執行。"""
    if request.headers.get("X-TS") != "1":
        return jsonify({"error": "請求來源不正確"}), 403
    _body = request.get_json(silent=True)
    action = str((_body if isinstance(_body, dict) else {}).get("action") or "")
    if action in ("clear_cache", "refresh_universe", "warm_finmind", "recheck_holiday", "resolve_shadow", "revoke_admin_sessions", "scan"):
        g.audit_name = "revoke_admin_sessions" if action == "revoke_admin_sessions" else "tools_" + action
    import data_fetcher as _df
    try:
        if action == "clear_cache":
            n = len(_df._cache)
            _df._cache_clear_all()
            return jsonify({"ok": True, "msg": f"已清除記憶體快取 {n} 筆（下次查詢會重抓最新）"})
        if action == "refresh_universe":
            from stock_universe import refresh_universe_daily
            _core.threading.Thread(target=refresh_universe_daily, daemon=True).start()
            return jsonify({"ok": True, "msg": "已在背景重抓上市＋上櫃品種清單"})
        if action == "warm_finmind":
            _core.threading.Thread(target=_core.job_finmind_warm, daemon=True).start()
            return jsonify({"ok": True, "msg": "已在背景預熱 FinMind 大盤／期貨資料"})
        if action == "recheck_holiday":
            _df.refresh_typhoon_state()
            return jsonify({"ok": True, "msg": "已重新判定今日市場狀態：" + (_df.get_market_session().get("session_zh") or "")})
        if action == "resolve_shadow":
            # ★ 2026-11-12：只用資料庫既有日K快取重跑影子／策略結算，不對外連線、不改訊號決策，
            # 盤中亦可安全執行。用於「卡住的追蹤紀錄」在不等盤後全市場掃描的情況下立即離開佇列。
            import shadow as _sh
            _r = _sh.resolve_pending()
            _msg = (f"影子追蹤結算完成：檢查 {_r.get('rows', 0)} 筆、"
                    f"新結案 {_r.get('closed', 0)} 筆、"
                    f"逾期無K棒 {_r.get('unresolved', 0)} 筆、"
                    f"訊號日後無新K棒 {_r.get('no_new_bars', 0)} 筆、"
                    f"風險退化 {_r.get('bad_risk', 0)} 筆")
            try:
                from strategies import store as _ss
                _r2 = _ss.resolve_pending()
                _msg += f"；策略假想訊號新結案 {_r2.get('closed', 0)} 筆"
            except Exception as _e:
                _core.logger.warning(f"resolve_shadow strategies: {_e}")
            return jsonify({"ok": True, "msg": _msg})
        if action == "revoke_admin_sessions":
            # ★ 2026-12-06 OD-1205-08（TS-005）：手動撤銷所有後台登入（含目前這一個；cookie 外洩或換裝置時用）
            if not _core.admin_auth.revoke_all():
                return jsonify({"ok": False, "error": "撤銷失敗（資料庫無法寫入），請稍後再試"}), 503
            _core._audit("revoke_admin_sessions")
            _r = jsonify({"ok": True, "msg": "已登出所有後台登入（含這個瀏覽器）；下次進後台頁面需要重新輸入密碼"
                                             if _core.admin_auth.REQUIRED else
                                             "已更換後台登入世代（目前未啟用後台密碼，ADMIN_AUTH_REQUIRED 不是 1）"})
            _r.delete_cookie(_core.admin_auth.COOKIE, path="/")
            return _r
        if action == "scan":
            from scanner import scanner
            if scanner.is_scanning:
                return jsonify({"ok": False, "msg": "目前已有掃描在進行中"})
            _core.threading.Thread(target=lambda: _core.job_daily_scan(force=True), daemon=True).start()
            return jsonify({"ok": True, "msg": "已開始全市場掃描（背景執行，完成後會更新訊號）"})
        return jsonify({"error": "未知的動作"}), 400
    except Exception as e:
        _core.logger.error(f"api_admin_tools_run {action}: {e}", exc_info=True)
        return jsonify({"error": str(e)}), 500


@_core.app.route("/api/admin/challenger")
@_core.members.owner_required
@_core.admin_auth.admin_required
def api_admin_challenger():
    try:
        import challenger
        return jsonify({"upload_enabled": challenger.upload_enabled(), "strategies": challenger.summary()})
    except Exception as e:
        _core.logger.error(f"api_admin_challenger: {e}", exc_info=True); return jsonify({"error": str(e)}), 500


@_core.app.route("/api/admin/challenger/export.csv")
@_core.members.owner_required
@_core.admin_auth.admin_required
@_core.stepup.required("匯出挑戰者策略資料")
def api_admin_challenger_export():
    try:
        import challenger
        from flask import Response
        st = (request.args.get("strategy") or "").strip().lower() or None
        body, n = challenger.export_csv(st)
        fn = f"challenger_{st or 'all'}_{_core.datetime.now(_core.TZ_TAIPEI).strftime('%Y%m%d')}.csv"
        return Response(body, mimetype="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="{fn}"', "X-Rows": str(n)})
    except Exception as e:
        _core.logger.error(f"api_admin_challenger_export: {e}", exc_info=True); return jsonify({"error": str(e)}), 500


@_core.app.route("/api/admin/shadow/export.csv")
@_core.members.owner_required
@_core.admin_auth.admin_required
@_core.stepup.required("匯出影子策略資料")
def api_admin_export():
    try:
        import shadow
        from flask import Response
        kind = request.args.get("kind") or None
        status = request.args.get("status") or None
        if kind == "selection":       # ★ 2026-11-29：最後一層挑選紀錄
            body, n = shadow.export_selection_csv()
            fn = f"shadow_selection_{_core.datetime.now(_core.TZ_TAIPEI).strftime('%Y%m%d')}.csv"
            return Response(body, mimetype="text/csv; charset=utf-8",
                            headers={"Content-Disposition": f'attachment; filename="{fn}"', "X-Rows": str(n)})
        if kind not in (None, "candidate", "rejected", "control", "matched") or status not in (None, "pending", "closed"):
            return jsonify({"error": "參數錯誤"}), 400
        # ★ 2026-11-27（週報 P2-5，站主 12/08 核准）：可選日期範圍（嚴格 YYYY-MM-DD）＋可重現性中繼資料
        # （schema、截止時間、commit、筆數、SHA-256）。只放在回應標頭，不輸出 token／憑證／帳戶識別資料。
        import os as _os, re as _re, hashlib as _hl
        dfrom, dto = request.args.get("from") or None, request.args.get("to") or None
        for _d in (dfrom, dto):
            if _d is not None:
                # 只收 ASCII 數字的真實日期（全形數字、2026-13-45 一律拒絕；#233 審查 LOW-5）
                try:
                    if not _re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", _d):
                        raise ValueError
                    _core.datetime.strptime(_d, "%Y-%m-%d")
                except ValueError:
                    return jsonify({"error": "日期格式須為 YYYY-MM-DD"}), 400
        if dfrom and dto and dfrom > dto:
            return jsonify({"error": "from 不可晚於 to"}), 400
        body, n = shadow.export_csv(kind, status, dfrom, dto)
        _now = _core.datetime.now(_core.TZ_TAIPEI)
        fn = f"shadow_{kind or 'all'}_{status or 'all'}_{_now.strftime('%Y%m%d')}.csv"
        return Response(body, mimetype="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="{fn}"', "X-Rows": str(n),
                                 "X-Schema-Version": shadow.EXPORT_SCHEMA_VERSION,
                                 "X-Cutoff": _now.isoformat(timespec="seconds"),
                                 "X-Date-Range": f"{dfrom or '-'}..{dto or '-'}",
                                 "X-Commit": (_os.getenv("RENDER_GIT_COMMIT") or "unknown")[:40],
                                 "X-Checksum-SHA256": _hl.sha256(body.encode("utf-8")).hexdigest(),
                                 "Cache-Control": "no-store"})
    except Exception as e:
        _core.logger.error(f"api_admin_export: {e}", exc_info=True); return jsonify({"error": str(e)}), 500


@_core.app.route("/api/admin/health_watch")
@_core.members.owner_required
@_core.admin_auth.admin_required
def api_admin_health_watch():
    """站主：健檢主動告警的最近狀態（只讀；立即執行一次是下面的 POST）。"""
    if "run" in request.args:       # 更新前就開著的頁面才會這樣呼叫：回純文字，那一版頁面會顯示「健檢執行失敗」，不會看起來像做完了
        return _core.app.response_class("頁面已更新，請重新整理後再試", status=409, mimetype="text/plain")
    try:
        from state_store import store
        return jsonify({"ran": False, "state": store.get_meta(_core._HEALTH_WATCH_KEY),
                        "note": "每交易日 09:17／13:17／17:17（台北）自動健檢；異常會主動 Telegram 通知站主。"})
    except Exception as e:
        _core.logger.error(f"api_admin_health_watch: {e}", exc_info=True); return jsonify({"error": "無法讀取健檢狀態"}), 500


@_core.app.route("/api/admin/health_watch", methods=["POST"])
@_core.owner_action("health_watch_run")
def api_admin_health_watch_run():
    """站主：立即跑一次健檢（異常時會依節流規則發 Telegram）。12/27 從 GET ?run=1 改成 POST，並留站主操作紀錄。"""
    try:
        from state_store import store
        return jsonify({"ran": True, "result": _core.job_health_watch(), "state": store.get_meta(_core._HEALTH_WATCH_KEY)})
    except Exception as e:
        _core.logger.error(f"api_admin_health_watch_run: {e}", exc_info=True); return jsonify({"error": "健檢沒有完成，請稍後再試"}), 500


@_core.app.route("/api/admin/notify_prefs", methods=["GET", "POST"])
@_core.members.owner_required
@_core.admin_auth.admin_required
@_core.audit_kept("notify_prefs_update")
@_core.stepup.required("變更通知設定", when=lambda: request.method == "POST")
def api_admin_notify_prefs():
    """站主：通知偏好細化（只影響逐檔訊號推播，不影響每日總結報告）。
    GET 回目前設定；POST（需 X-TS）更新 {min_grade:A/B/C, direction:all/buy/sell, watchlist_only:bool}。"""
    from state_store import store
    default = {"min_grade": "C", "direction": "all", "watchlist_only": False}
    if request.method == "POST":
        if request.headers.get("X-TS") != "1":
            return jsonify({"error": "請求來源不正確"}), 403
        data = request.get_json(silent=True)
        if not isinstance(data, dict) or not data:          # 空物件會把設定全部改回預設，不接受
            return jsonify({"error": "格式錯誤：需為 JSON 物件"}), 400
        mg = data.get("min_grade"); d = data.get("direction")
        prefs = {"min_grade": mg if mg in ("A", "B", "C") else "C",
                 "direction": d if d in ("all", "buy", "sell") else "all",
                 "watchlist_only": bool(data.get("watchlist_only"))}
        store.set_meta("notify_prefs", prefs)
        _core._audit("notify_prefs_update")
        return jsonify({"ok": True, "prefs": prefs})
    return jsonify(store.get_meta("notify_prefs") or default)


@_core.app.route("/api/admin/backup/verify", methods=["POST"])
@_core.members.owner_required
@_core.admin_auth.admin_required
@_core.audit_kept("backup_verify")
def api_admin_backup_verify():
    """站主：備份還原驗證——匯出備份 CSV→解析→載入臨時 SQLite，確認筆數一致、可還原。不動正式資料。
    2026-12-04 維運中心：改為 POST＋X-TS（只能由網站按鈕觸發；重新整理網址、預抓不會重跑），並記下這次結果
    （資料庫卡片顯示）；結果有沒有存下來照實回 recorded。"""
    if request.headers.get("X-TS") != "1":
        return jsonify({"error": "需要由網站按鈕觸發"}), 403
    try:
        import shadow
        import ops_center
        from state_store import store
        res = shadow.verify_backup()
        rec = ops_center.backup_record(res, _core._time.time())
        try:
            res["recorded"] = bool(store.set_meta(ops_center.BACKUP_VERIFY_KEY, rec))
        except Exception as e:
            _core.logger.warning(f"backup verify record: {e}")
            res["recorded"] = False
        ops_center.clear_cache()               # 維運中心下次刷新就看到這次結果
        return jsonify(res)
    except Exception as e:
        _core.logger.error(f"api_admin_backup_verify: {e}", exc_info=True); return jsonify({"error": "還原驗證失敗"}), 500


@_core.app.route("/api/admin/ops")
@_core.members.owner_required
@_core.admin_auth.admin_required
def api_admin_ops():
    """2026-12-04 站主維運中心：8 張卡片集中顯示服務、排程、資料庫、資安、模型、資料品質、測試、部署狀態。
    只讀記憶體與資料庫，整段在「不對外連線」模式下執行；20 秒內重複刷新共用同一份結果，同時刷新只算一次。"""
    try:
        import ops_center
        return jsonify(ops_center.snapshot(_core._ops_context))
    except Exception as e:
        _core.logger.warning(f"api_admin_ops: {e}")
        return jsonify({"error": "維運中心暫時無法讀取"}), 503


@_core.app.route("/api/admin/acceptance")
@_core.members.owner_required
@_core.admin_auth.admin_required
def api_admin_acceptance():
    """2026-12-31 站主驗收表：站主訂的 13 項標準與目前實際數字。只讀資料庫與記憶體，不對外連線。"""
    try:
        import acceptance
        return jsonify(acceptance.view())
    except Exception as e:
        _core.logger.warning(f"api_admin_acceptance: {type(e).__name__}")
        return jsonify({"error": "驗收表暫時無法讀取"}), 503


@_core.app.route("/api/admin/data_gaps")
@_core.members.owner_required
def api_admin_data_gaps():
    """站主：個股研究資料缺漏自動偵測統計（近 1 小時／24 小時）：主來源失敗、官方補上、仍缺。"""
    import official_pack
    return jsonify({"h1": official_pack.stats(3600), "h24": official_pack.stats(86400)})


@_core.app.route("/api/admin/crawler")
@_core.members.owner_required
@_core.admin_auth.admin_required
def api_admin_crawler():
    """2026-12-25 抓取模組監控（站主專用）：每項資料的日期與應有日期、目前用哪個來源、是否在用備援、單一來源、
    處理中的抓取、學到的公布時間、來源排名建議、診斷包。只讀記憶體與資料庫，不對外連線；等待上限 5 秒，
    等不到回上一份（標 stale），都沒有回 503 load_pending。"""
    try:
        import crawler.monitor as _cm
        out, lg = _core._bounded_payload("admin_crawler", _cm.snapshot, 5.0, fresh_ttl=15.0)
        if lg:
            out = dict(out, stale=True, fetched_at=lg.get("fetched_at"))
        return jsonify(out)
    except Exception as e:
        if type(e).__name__ == "Pending":
            return _core._pending_response("抓取監控")
        _core.logger.warning(f"api_admin_crawler: {e}")
        return jsonify({"error": "抓取監控暫時無法讀取"}), 503


@_core.app.route("/api/admin/engine")
@_core.members.owner_required
@_core.admin_auth.admin_required
def api_admin_engine():
    """2026-12-26 資料引擎（站主專用，只讀）：各資料日的完整性、官方前後版本差異、資料盤點結果、掃描剖析。"""
    try:
        from engine import observe, prof, report, store as es
        from state_store import store
        if not (observe.enabled() or prof.enabled()):         # 未啟用時不建表、不讀寫任何東西
            return jsonify({"enabled": False, "profile_enabled": False})
        out = report.summary()
        if request.args.get("full") == "1":                   # 逐檔明細（畫面只用彙整）
            out["full"] = {"days": es.days(120), "changes": es.changes(100), "audit": store.get_meta("engine_audit", None),
                           "scan_profile": store.get_meta("engine_scan_profile", None)}
        return jsonify(out)
    except Exception as e:
        _core.logger.warning(f"api_admin_engine: {e}")
        return jsonify({"error": "資料引擎紀錄暫時無法讀取"}), 503


@_core.app.route("/api/admin/site-log")
@_core.members.owner_required
@_core.admin_auth.admin_required
def api_admin_site_log():
    """較早的站主更新紀錄（2026-12-25 以前）：點開才讀，不放進每次載入的頁面。"""
    import os
    with open(os.path.join(_core.app.root_path, "templates", "site_log_archive.html"), encoding="utf-8") as f:
        return jsonify({"html": f.read()})


@_core.app.route("/api/admin/engine/bars")
@_core.members.owner_required
@_core.admin_auth.admin_required
def api_admin_engine_bars():
    """2026-12-27 異常日 K 明細（站主專用，只讀、按下才查）：不合理的逐根列出，非交易日的依日期彙總。不修改任何資料。"""
    try:
        from engine import audit
        return jsonify(audit.bar_detail())
    except Exception as e:
        _core.logger.warning(f"api_admin_engine_bars: {type(e).__name__}: {e}")
        return jsonify({"error": "明細暫時查不到，請稍後再試"}), 503


@_core.app.route("/api/admin/engine/asof")
@_core.members.owner_required
@_core.admin_auth.admin_required
def api_admin_engine_asof():
    """2027-01-01 當時看得到什麼（站主專用，只讀）：某份官方資料在某個時刻的版本，和目前的版本對照。"""
    try:
        from engine import asof, observe
        if not observe.enabled():
            return jsonify({"error": "資料引擎沒有啟用，沒有紀錄可查"}), 400
        g = lambda k: (request.args.get(k) or "")[:40]
        return jsonify(asof.look(g("ds"), g("day"), g("at"), g("code")))
    except ValueError:
        return jsonify({"error": "請選資料，並填資料日與時刻"}), 400
    except Exception as e:
        _core.logger.warning(f"api_admin_engine_asof: {type(e).__name__}: {e}")
        return jsonify({"error": "紀錄暫時查不到，請稍後再試"}), 503


def _crawler_view_expire():
    """站主按了回饋／決定後，監控頁下一次讀取要看到新狀態：把 15 秒內的暫存標成過期（仍保留當沿用備份）。"""
    try:
        with _core._VIEW_LAST_LOCK:
            lg = _core._VIEW_LAST.get("admin_crawler")
            if lg:
                _core._VIEW_LAST["admin_crawler"] = (lg[0] - 3600.0 if lg[0] > 3600 else 0.0, lg[1])
    except Exception:
        pass


@_core.app.route("/api/admin/crawler/feedback", methods=["POST"])
@_core.owner_action("crawler_feedback")
def api_admin_crawler_feedback():
    """站主對抓取事件的回饋（已知道／預期內／誤報／真問題）。只影響監控頁之後怎麼顯示與提議，不改正式抓取與資料。"""
    try:
        from crawler import incidents
        b = _core.request_safety.json_body()
        iid, label = str(b.get("id") or "")[:16], str(b.get("label") or "")
        if not iid.isalnum() or label not in incidents.LABELS:
            return jsonify({"error": "參數不正確"}), 400
        r = incidents.set_feedback(iid, label, str(b.get("note") or ""))
        _crawler_view_expire()
        return jsonify({"ok": True, "label_zh": incidents.LABELS[label], "at": r["at"]})
    except Exception as e:
        _core.logger.warning(f"api_admin_crawler_feedback: {e}")
        return jsonify({"error": "回饋沒有存成功"}), 503


@_core.app.route("/api/admin/crawler/decide", methods=["POST"])
@_core.owner_action("crawler_decide")
@_core.stepup.required("採納抓取學習提議", when=lambda: _body().get("status") == "approved")
def api_admin_crawler_decide():
    """站主對學習提議的決定（同意／不採用／改回待決定）。只記錄決定；正式改動要經 PR、測試、部署。"""
    try:
        import time as _time
        import crawler.monitor as _cm
        from crawler import proposals
        b = _core.request_safety.json_body()
        pid, st = str(b.get("id") or "")[:16], str(b.get("status") or "")
        if not pid.isalnum() or st not in ("approved", "rejected", "pending"):
            return jsonify({"error": "參數不正確"}), 400
        pr = b.get("pr")
        pr = int(pr) if isinstance(pr, (int, str)) and str(pr).isdigit() and 0 < int(pr) < 10 ** 6 else None
        # ★ 12/26 健檢：原本每按一次就在請求執行緒裡重跑整份監控快照（讀資料庫、休市表），改為先用監控頁剛拿到的那份
        p = None
        with _core._VIEW_LAST_LOCK:
            lg = _core._VIEW_LAST.get("admin_crawler")
        # 只用 10 分鐘內的暫存（站主按完決定後暫存會被標成過期，下一次就重新算）
        cached = lg[1] if lg and isinstance(lg[1], dict) and _time.time() - lg[0] < 600 else None
        if cached:
            pr_ = cached.get("proposals") or {}
            p = next((x for x in (pr_.get("open") or []) + (pr_.get("decided") or []) if x.get("id") == pid), None)
        if not p:
            snap = _cm.snapshot()
            p = proposals.find(pid, snap["items"], snap["incidents"], snap.get("cards"), snap.get("review"))
        if not p:
            return jsonify({"error": "找不到這則提議（條件可能已消失）"}), 404
        r = proposals.decide(pid, st, str(b.get("note") or ""), pr, p)
        _crawler_view_expire()
        return jsonify({"ok": True, "status_zh": proposals.STATUS_ZH[st], "at": r["at"]})
    except Exception as e:
        _core.logger.warning(f"api_admin_crawler_decide: {e}")
        return jsonify({"error": "決定沒有存成功"}), 503


@_core.app.route("/api/admin/crawler/tune", methods=["POST"])
@_core.owner_action("engine_tune")
@_core.stepup.required("開啟抓取自動調整", when=lambda: _body().get("mode") == "auto")
def api_admin_crawler_tune():
    """自動調整抓取時間：切換模式（mode）或把一項恢復成固定值（reset）。"""
    try:
        from crawler import tune
        b = _body()
        try:
            ok = tune.reset_param(b["reset"]) if "reset" in b else tune.set_mode(b.get("mode") or "")
        except ValueError:
            return jsonify({"error": "參數不正確，或這一項目前就是固定值"}), 400
        if not ok:
            return jsonify({"error": "設定沒有存成功"}), 503
        _crawler_view_expire()
        return jsonify({"ok": True})
    except Exception as e:
        _core.logger.warning(f"api_admin_crawler_tune: {e}")
        return jsonify({"error": "設定沒有存成功"}), 503


@_core.app.route("/api/admin/data-sop", methods=["GET"])
@_core.members.owner_required
def api_admin_data_sop():
    """資料作業流程的目前狀態：每種資料到了沒、核對結果、下一步。只讀記憶體與已存紀錄。"""
    import data_sop
    try:
        return jsonify(data_sop.board())
    except Exception as e:
        _core.logger.warning(f"api_admin_data_sop: {e}")
        return jsonify({"error": "狀態暫時無法讀取"}), 503


@_core.app.route("/api/admin/content-audit", methods=["GET"])
@_core.members.owner_required
def api_admin_content_audit():
    """數字核對：哪些官方數字彼此對不上、會員端先不顯示哪些。只讀記憶體。"""
    import content_audit
    try:
        import cross_check
        return jsonify({**content_audit.owner_view(), "cross": cross_check.view()})
    except Exception as e:
        _core.logger.warning(f"api_admin_content_audit: {e}")
        return jsonify({"error": "核對結果暫時無法讀取"}), 503


@_core.app.route("/api/admin/content-audit/release", methods=["POST"])
@_core.owner_action("content_audit_release")
@_core.stepup.required("放行核對不一致的數字", when=lambda: _core.request_safety.json_body().get("on") is not False)
def api_admin_content_audit_release():
    """站主放行（或收回）某一檔某一欄目前這個值。官方改數字或換一期就自動失效。不改任何資料。"""
    import content_audit
    b = _core.request_safety.json_body()
    code, field, vid = str(b.get("code") or ""), str(b.get("field") or ""), str(b.get("id") or "")
    if not (code.isalnum() and len(code) <= 6 and field in content_audit.FIELDS and vid.isalnum() and len(vid) == 12):
        return jsonify({"error": "參數不正確"}), 400
    try:
        ok = content_audit.release(code, field, vid, b.get("on") is not False)
    except Exception as e:
        _core.logger.warning(f"api_admin_content_audit_release: {e}")
        return jsonify({"error": "沒有存成功，請再試一次"}), 503
    return jsonify({"ok": True}) if ok else (jsonify({"error": "這個數字剛才已經變了，請重新整理再看"}), 409)


@_core.app.route("/api/admin/manual_import", methods=["POST"])
@_core.owner_action("manual_import")
@_core.stepup.required("匯入官方檔案", when=lambda: bool(request.args.get("sha")))
def api_admin_manual_import():
    """站主手動匯入官方 CSV（12/27 決定 A5）：不帶 sha＝只檢查並回差異；帶預覽時的 sha＝確認寫入。本體就是檔案內容。"""
    import manual_import
    from state_store import store
    sha = str(request.args.get("sha") or "")
    if not sha:
        g.audit_name = "manual_import_preview"
    request.max_content_length = manual_import.MAX_BYTES        # 只有這一個端點放寬（其他維持 256KB）
    if (request.content_length or 0) > manual_import.MAX_BYTES:
        return jsonify({"error": "檔案超過 4 MB"}), 413
    try:
        raw = request.get_data(cache=False)
        return jsonify(manual_import.apply(store, raw, sha) if sha else manual_import.preview(store, raw))
    except manual_import.Bad as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        if getattr(e, "code", None) == 413:
            return jsonify({"error": "檔案超過 4 MB"}), 413
        _core.logger.warning(f"api_admin_manual_import: {type(e).__name__}: {e}")
        return jsonify({"error": "匯入沒有完成。請稍後重新選同一個檔案，檢查結果會列出還差哪些"}), 503


@_core.app.route("/api/admin/crawler/diag/<int:at_ms>")
@_core.members.owner_required
@_core.admin_auth.admin_required
def api_admin_crawler_diag(at_ms):
    """診斷包的失敗樣本（已去除金鑰、信箱、權杖等敏感字樣，最多 2 KB）。只給站主。"""
    try:
        from state_store import store
        import crawler.registry as _reg
        for d in reversed(list(store.get_meta("crawler_diag") or [])):
            if int(round(float(d.get("at") or 0) * 1000)) == at_ms:
                return jsonify({"at": d.get("at"), "kind": d.get("kind"), "code": d.get("code"), "ctype": d.get("ctype"),
                                "detail": d.get("detail"), "sample": d.get("sample") or "",
                                "item": _reg.get(d.get("item") or "").get("name", d.get("item")),
                                "source": _reg.source_name(d.get("item") or "", d.get("source") or "")})
        return jsonify({"error": "找不到這份診斷包（可能已被較新的取代）"}), 404
    except Exception as e:
        _core.logger.warning(f"api_admin_crawler_diag: {e}")
        return jsonify({"error": "診斷包暫時無法讀取"}), 503


@_core.app.route("/api/admin/security")
@_core.members.owner_required
@_core.admin_auth.admin_required
def api_admin_security():
    """2026-12-26 資安風控面板（站主專用）：必要控制、近期異常、本站防護狀態、處置紀錄。只回數字與狀態，不回 IP。"""
    try:
        import security_center
        out, lg = _core._bounded_payload("admin_security", security_center.snapshot, 5.0, fresh_ttl=5.0)
        if lg:
            out = dict(out, stale=True, fetched_at=lg.get("fetched_at"))
        return jsonify(out)
    except Exception as e:
        if type(e).__name__ == "Pending":
            return _core._pending_response("資安風控")
        _core.logger.warning(f"api_admin_security: {e}")
        return jsonify({"error": "資安風控暫時無法讀取"}), 503


@_core.app.route("/api/admin/security/act", methods=["POST"])
@_core.owner_action("security_act")
@_core.stepup.required(lambda: _sec().ACTIONS[_body()["action"]], when=lambda: _body().get("action") in _sec().TWO_STEP)
def api_admin_security_act():
    """站主處置：嚴格防護開關、解除封鎖、解除後台鎖定、登出所有後台。每次都記稽核並通知站主本人。"""
    import security_center
    b = _core.request_safety.json_body()
    action = str(b.get("action") or "")
    try:
        r = security_center.act(action, b.get("hours"), who=b.get("who"), mode=b.get("mode"), target=b.get("target"))
    except ValueError as e:
        return jsonify({"ok": False, "error": str(e)}), 400
    except Exception as e:
        _core.logger.warning(f"api_admin_security_act {action[:20]}: {e}")
        return jsonify({"ok": False, "error": "處置沒有完成，請稍後再試"}), 503
    g.audit_name = "security_" + action
    try:
        with _core._VIEW_LAST_LOCK:
            _core._VIEW_LAST.pop("admin_security", None)
    except Exception:
        pass
    resp = jsonify(r)
    if action == "revoke_admin" and r.get("ok"):
        resp.delete_cookie(_core.admin_auth.COOKIE, path="/")
    return resp, (200 if r.get("ok") else 503)


def _mask_ip(s):
    """只留網段：203.0.113.9 → 203.0.x.x；IPv6 留前兩段。不是位址就回「（無法辨識）」。"""
    import ipaddress
    try:
        ip = ipaddress.ip_address((s or "").strip().strip("[]"))
    except ValueError:
        return "（無法辨識）"
    p = ip.exploded.split("." if ip.version == 4 else ":")
    return ".".join(p[:2]) + ".x.x" if ip.version == 4 else ":".join(p[:2]) + ":…"


@_core.app.route("/api/admin/trading/ready")
@_core.members.owner_required
@_core.admin_auth.admin_required
def api_admin_trading_ready():
    """下單台能不能打開；不能時逐項說缺哪一步（只回有沒有，不回設定值）。只有站主本人、後台已登入才問得到。"""
    try:
        import trading_auth
        r = jsonify(trading_auth.ready((_core.members.current_member() or {}).get("sub")))
        r.headers["Cache-Control"] = "no-store"
        return r
    except Exception as e:
        _core.logger.warning(f"api_admin_trading_ready: {type(e).__name__}")
        return jsonify({"error": "暫時無法確認"}), 503


@_core.app.route("/api/admin/security/headers")
@_core.members.owner_required
@_core.admin_auth.admin_required
def api_admin_security_headers():
    """12/27 連線診斷（站主專用、唯讀）：只反映這一次請求，只回標頭名稱與遮掉後半段的位址，不回任何標頭內容。不快取、不保存。"""
    xff = [x for x in request.headers.get("X-Forwarded-For", "").split(",") if x.strip()][:10]
    resp = jsonify({"names": sorted({k for k, _ in request.headers.items()}, key=str.lower)[:60],
                    "hops": [_mask_ip(x) for x in xff], "used": _mask_ip(_core.protect._ip())})
    resp.headers["Cache-Control"] = "no-store"
    return resp


@_core.app.route("/api/admin/security/learn", methods=["POST"])
@_core.owner_action("security_learn")
def api_admin_security_learn():
    """12/27 自我檢查與學習：fp＝把一筆可疑來源標成誤報（只記下來，不改規則）；check＝現在跑一次自我檢查（只讀）。"""
    b = _body()
    act = b.get("action")
    if act not in ("fp", "check"):
        return jsonify({"ok": False, "error": "不支援的動作"}), 400
    g.audit_name = "security_learn_" + act
    try:
        if act == "fp":
            import security_events
            if not security_events.mark_fp(b.get("target") or ""):
                return jsonify({"ok": False, "error": "找不到這一筆，或已經標記過"}), 404
            msg = "已標成誤報，並解除這個來源。學到的定義造成的會停用；內建規則只提出建議。"
        else:
            r = _core.job_security_check("manual")
            if not r:
                return jsonify({"ok": False, "error": "檢查沒有跑完，請稍後再試"}), 503
            n = {s: sum(i["s"] == s for i in r["items"]) for s in ("fail", "warn", "unk")}
            odd = [f"{n[s]} 項{t}" for s, t in (("fail", "沒通過"), ("warn", "要留意"), ("unk", "無法確認")) if n[s]]
            msg = "檢查完成，" + ("、".join(odd) if odd else "全部通過")
    except Exception as e:
        _core.logger.warning(f"api_admin_security_learn: {type(e).__name__}")
        return jsonify({"ok": False, "error": "沒有完成，請稍後再試"}), 503
    with _core._VIEW_LAST_LOCK:
        _core._VIEW_LAST.pop("admin_security", None)
    return jsonify({"ok": True, "msg": msg})


@_core.app.route("/api/admin/deliveries/<int:row_id>/resend", methods=["POST"])
@_core.owner_action("delivery_resend")
def api_admin_delivery_resend(row_id):
    """站主確認「結果不確定／被拒」的那一筆後手動補發（不會自動重送）。"""
    try:
        import delivery
        r = delivery.resend(row_id)
        return jsonify(r), (200 if r.get("ok") else 409)
    except Exception as e:
        _core.logger.warning(f"api_admin_delivery_resend: {e}")
        return jsonify({"error": "補發失敗"}), 503


@_core.app.route("/api/admin/settings")
@_core.members.owner_required
@_core.admin_auth.admin_required
def api_admin_settings():
    """站主可調的系統設定與站內公告（12/31）。"""
    import site_settings
    return jsonify(site_settings.view())


def _site_save(fn):
    try:
        return jsonify(dict(fn(), ok=True))
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        _core.logger.warning(f"site_settings save: {type(e).__name__}")
        return jsonify({"error": "沒有存成功，請稍後再試"}), 503


@_core.app.route("/api/admin/settings", methods=["POST"])
@_core.owner_action("site_setting")
@_core.stepup.required("變更系統設定")
def api_admin_settings_set():
    import site_settings
    b = _core.request_safety.json_body()
    return _site_save(lambda: site_settings.put(str(b.get("k") or ""), b.get("v")))


@_core.app.route("/api/admin/notice", methods=["POST"])
@_core.owner_action("site_notice")
@_core.stepup.required("張貼站內公告", when=lambda: _body().get("act") != "end")
def api_admin_notice():
    """張貼或收回站內公告：登入的會員都看得到。"""
    import site_settings
    b = _core.request_safety.json_body()
    if b.get("act") == "end":
        g.audit_name = "site_notice_end"
        return _site_save(lambda: site_settings.end_notice(str(b.get("id") or "")))
    return _site_save(lambda: site_settings.post_notice(b.get("t"), b.get("b"), b.get("days")))
