"""個股研究、財報、AI 報告與新聞端點（/api/instruments/*、/api/fundamentals*、/api/stock_report、/api/report、/api/finmind/* 等）——2026-12-20 全面稽核「拆分大檔」自 app.py 搬出（行為不變）。

· 函式本體逐字搬移；原本直接使用的 app.py 全域名稱一律改成 `_core.名稱`，在「呼叫當下」才向 app 模組查找，
  所以測試或程式對 app 模組 monkeypatch／重新綁定的值照樣生效（與 routes/backtest.py 相同做法）。
· 路由仍以 `@_core.app.route(...)` 註冊在同一個 Flask app 上，端點名稱、方法與裝飾器順序都與拆分前相同；
  路由表由 tests/test_routes_split_1205.py 逐筆比對拆分前的快照。
· 本模組由 app.py 在檔案後段匯入（匯入即註冊）。不要從其他地方先行匯入本模組（app 尚未載入時會直接拒絕）。
"""
import sys as _sys
if "app" not in _sys.modules:   # 先匯入本模組會讓 app 載入到一半就回頭讀本模組而失敗，所以直接拒絕
    raise ImportError("routes.* 只能由 app.py 載入：請先 import app")
import app as _core  # noqa: E402
from flask import jsonify, request

__all__ = ['api_fundamentals', 'api_fundamentals_radar', 'api_news_watch', 'api_news_market', 'api_news_filed', 'api_news_detail', 'api_material_news', 'api_report', 'api_report_rebuild', 'api_stock_report', 'api_finmind_stock', 'api_finmind_market', 'api_finmind_status', 'api_instrument', 'api_timeline']


@_core.app.route("/api/fundamentals/<code>")
def api_fundamentals(code: str):
    import req_budget as _rb
    try:
        from fund_score import build_fundamental_profile
        # 12/20 載入效能：故障注入時原本超過 2 分鐘。背景組裝（同一檔同一時間只一份），最多等 5 秒；
        # 等不到回上一次成功的（標 stale）或 503 可重試
        c, deep = code.split(".")[0].upper(), request.args.get("deep") == "1" and _core.research_access.allowed()      # deep 會用到研究級來源：只給站主
        try:
            out, lg = _core._bounded_payload(f"fund:{c}:{int(deep)}", lambda: build_fundamental_profile(c, deep=deep),
                                             _core._FUND_WAIT, ok=lambda v: isinstance(v, dict) and not v.get("error"))
        except _rb.Pending:
            return _core._pending_response("基本面資料")
        if lg and isinstance(out, dict):
            out = dict(out, stale=True, stale_fetched_at=lg.get("fetched_at"))
            _core._no_resp_cache()
        return jsonify(out)
    except Exception as e:
        _core.logger.error(f"api_fundamentals: {e}"); return jsonify({"error": str(e)}), 500


@_core.app.route("/api/fundamentals_radar")
def api_fundamentals_radar():
    """營收動能榜：不看 K 線，直接用月營收＋估值在全市場找基本面轉強的公司。
    12/06 UI5：kind 只收四種（其他回 400，不各自重算）；每種 120 秒快取、只存成功結果、同時進來只算一次；
    月營收讀不到回 503＋load_failed（不回空榜）；錯誤訊息不回傳內部例外內容。"""
    import time as _t
    kind = request.args.get("kind", "growth")
    if kind not in _core._RADAR_KINDS:
        return jsonify({"error": "kind 參數不正確", "valid_kinds": sorted(_core._RADAR_KINDS)}), 400
    # 只用本端點自己的 120 秒快取（會比對底層資料是否換新）；保護層 300 秒共用快取不比對底層，
    # 估值換成沿用舊值後仍可能回舊結果，所以這個端點一律不進共用快取（UI5 第 6 輪審查）
    _core.protect.skip_shared_cache()
    import req_budget as _rb
    try:
        from fundamentals import fetch_monthly_revenue_map, fetch_valuation_map_status

        def _src():
            return fetch_monthly_revenue_map(), fetch_valuation_map_status()
        # 12/20 載入效能：重啟後第一次打開雷達，月營收＋估值要等外部來源（本機實測 40 秒），前端 15 秒就放棄、整頁空白。
        # 改成背景抓（同一時間只一份），網頁最多等 _RADAR_WAIT 秒；等不到回上一次算好的名單（照原本整理時間標示、標 stale），
        # 沒有就回 503 load_pending，前端自動再試
        try:
            _h = _core._RADAR_CACHE.get(kind)
            _have = _h and _t.time() - _h[0] < _core._VIEW_STALE_MAX
            # 12/31：手上有上一份、而且剛有人等不到 → 不再重新等滿，先給上一份（照實標整理時間），背景照抓
            _wait = _rb.HAVE_S if _have and _rb.slow_lately("radar:src") else _core._RADAR_WAIT
            rev, (val, vfail) = _rb.run("radar:src", _src, _wait)   # 估值表與「這份表抓取時失敗的市場」出自同一個快取項目（UI5 第 4 輪審查）
        except _rb.Pending:
            h = _core._RADAR_CACHE.get(kind)
            if h and _t.time() - h[0] < _core._VIEW_STALE_MAX:
                _core._mark_stale()        # 12/22：沿用上一份名單 → X-Data-Stale
                return _core._radar_resp(dict(h[1], stale=True, stale_fetched_at=h[0]))
            return _core._pending_response("月營收與估值")
    except Exception as e:
        _core.logger.error(f"api_fundamentals_radar: {e}")
        return jsonify({"error": "基本面資料暫時無法取得", "load_failed": True, "rows": []}), 503
    if not rev:
        return jsonify({"error": "月營收資料暫時無法讀取", "load_failed": True, "rows": []}), 503

    def _hit():
        h = _core._RADAR_CACHE.get(kind)    # (時間, 回應, 月營收物件, 估值物件)：底層資料換新一份就重算
        return h[1] if h and h[2] is rev and h[3] is val and _t.time() - h[0] < 120 else None
    out = _hit()
    if out is not None:
        return _core._radar_resp(out, kind=kind)
    with _core._RADAR_LOCK:
        out = _hit()
        if out is not None:
            return _core._radar_resp(out, kind=kind)
        out, code = _core._radar_compute(kind, rev, val)
        if code == 200:
            # 這次抓取失敗、沿用較早估值的市場：照常顯示，但標出來，結果也不快取（底層 2 分鐘後重試）
            # 冷啟動抓不到、手上也沒有舊值的市場是「缺漏」不是「沿用」，不列進來（UI5 第 5 輪審查）
            _no_rows = set(_core._valuation_missing_markets(val))
            out["valuation_stale_markets"] = [mk for mk, nm in (("TSE", "上市"), ("OTC", "上櫃"))
                                              if nm in (vfail or []) and mk not in _no_rows]
            if not out.get("valuation_missing") and not out["valuation_stale_markets"]:     # 估值缺漏或沿用舊值的結果不快取，下一個請求就重抓
                _core._RADAR_CACHE[kind] = (_t.time(), out, rev, val)
            return _core._radar_resp(out)
        return _core._radar_resp(out, code)


@_core.app.route("/api/news/watch")
def api_news_watch():
    """我的持倉／觀察清單／今日訊號相關的最新公告（含非負面）。
    ★ 2026-12-03 自選股隱私：站主看自己的追蹤清單；其他會員只看自己的自選股＋公開的有效訊號，看不到站主加了哪些。"""
    try:
        import material_news
        # 2026-12-03 使用者：「自選股的部分，你要去偵測看誰的自選股是什麼，而去公告什麼」——會員只看自己的自選股
        codes = _core._watched_codes() if _core._viewer_is_owner() else _core._member_own_codes()
        # 12/30：改讀每 15 分鐘巡檢存下的公告（上市＋上櫃）。原本即時抓的那份只有上市，上櫃自選股一直看不到公告
        rows, down = material_news.watch_rows(codes, limit=40)
        return jsonify({"codes": sorted(codes), "news": rows, "source_ok": not down, "down": down, "days": material_news.WATCH_DAYS})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@_core.app.route("/api/news/market")
def api_news_market():
    """全市場公告（上市＋上櫃，本站每天存下的官方重大訊息）：日期範圍、分類、搜尋、一次一頁。只讀資料庫，不向外抓。"""
    import material_news
    a = request.args
    try:
        out = material_news.listing(a.get("days", 7, type=int) or 7, a.get("cat", ""), a.get("q", ""), a.get("cur", ""))
        if not a.get("cur"):
            st = material_news.status()
            lp = st.get("last_poll") or {}
            out.update(at=lp.get("at"), ok=lp.get("ok") or {}, since=st.get("archive_since"))
        return jsonify(out)
    except Exception as e:
        _core.logger.warning(f"news-market: {type(e).__name__}: {str(e)[:120]}")
        return jsonify({"error": "公告暫時無法讀取", "load_failed": True}), 503


@_core.app.route("/api/news/filed")
def api_news_filed():
    """新公布的月營收或季報清單（依本站取得日）。只讀資料庫；公司名稱用既有清單，等不到就先只給代號。"""
    import filed_list
    import req_budget as _rb

    def names():
        from stock_universe import build_full_universe
        try:
            uni = _rb.run("full_universe_names", build_full_universe, 4)
        except Exception as e:
            _core.logger.info(f"news-filed 名稱：{type(e).__name__}")
            return {}
        return {str(s.get("code")): {"name": s.get("name"), "sector": s.get("sector")} for s in uni or []}
    try:
        return jsonify(filed_list.listing(request.args.get("kind", ""), request.args.get("day", ""), names))
    except Exception as e:
        _core.logger.warning(f"news-filed: {type(e).__name__}: {str(e)[:120]}")
        return jsonify({"error": "清單暫時無法讀取", "load_failed": True}), 503


@_core.app.route("/api/news/detail")
def api_news_detail():
    """一則公告的官方原文。"""
    import material_news
    try:
        r = material_news.detail_of(request.args.get("id", ""))
    except Exception as e:
        _core.logger.warning(f"news-detail: {type(e).__name__}: {str(e)[:120]}")
        return jsonify({"error": "公告內文暫時無法讀取", "load_failed": True}), 503
    return jsonify(r) if r else (jsonify({"error": "找不到這則公告"}), 404)


@_core.app.route("/api/material_news")
@_core._shared_cache(60)
def api_material_news():
    """★ 新增：2026-09-29——公開版「重大訊息公告」清單，給前端獨立面板用。
    跟 /api/diagnostics/quality_and_news 不同：這裡把 code 解析成公司名稱、
    攤平成單一時間序列 list 並依日期排序，前端不用自己再組資料結構。
    資料源見 fundamentals.py：TWSE OpenAPI t187ap04_L（上市公司重大訊息），
    只保留主旨命中負面關鍵字的筆數（見 MATERIAL_NEWS_NEGATIVE_KEYWORDS），
    僅涵蓋上市（無對應的上櫃公開資料源）。"""
    import req_budget
    try:
        from fundamentals import fetch_material_news_risk_map, material_news_fetch_ok, MATERIAL_NEWS_NEGATIVE_KEYWORDS
        from stock_universe import build_universe
        import req_budget as _rb
        # 12/20 載入效能：背景抓（與 /api/state 徽章同一份、同一時間只抓一次），最多等 5 秒；
        # 等不到 → 上一次抓到的清單（每則帶自己的公告日期，另標 stale）；沒有就 503 可重試
        _stale_at = None
        try:
            news_map = _rb.run("material_news_risk_map", fetch_material_news_risk_map, _core._NEWS_WAIT)
            ok = material_news_fetch_ok()
        except _rb.Pending:
            import fundamentals as _fu
            _e0 = _fu._cache.get("material_news_risk_map")
            if not (isinstance(_e0, dict) and isinstance(_e0.get("data"), dict)):
                return _core._pending_response("重大訊息")
            news_map, ok, _stale_at = _e0["data"], (_fu._cache.get("material_news_fetch_ok") or {}).get("data") is True, _e0.get("ts")
            _core._mark_stale()            # 12/22：沿用上一份 → X-Data-Stale
        name_map = {}
        try:
            for s in build_universe():
                name_map[s.get("code", "")] = s.get("name", "")
        except Exception as _e:
            _core.logger.warning(f"api_material_news: build_universe 讀取失敗，名稱將以代號代替: {_e}")
        items = []
        for code, entries in news_map.items():
            name = name_map.get(code, "")
            for e in entries:
                items.append({
                    "code": code,
                    "name": name or code,
                    "ticker": f"{code}.TW",
                    "date": e.get("date", ""),
                    "subject": e.get("subject", ""),
                    # 12/27：主旨命中的關鍵字（命中不等於有問題，只是提醒去看內容）
                    "hits": [k for k in MATERIAL_NEWS_NEGATIVE_KEYWORDS if k in (e.get("subject") or "")],
                })
        items.sort(key=lambda x: x.get("date", ""), reverse=True)
        return jsonify({
            "ok": ok,
            **({"stale": True, "stale_fetched_at": _stale_at} if _stale_at else {}),
            "count": len(items),
            "items": items[:80],
            "source": "TWSE OpenAPI t187ap04_L · 僅上市公司，近期揭露（非全歷史）",
            # 12/27：這份清單的範圍。上櫃公告本站另有逐日存檔（個股頁、自選股公告看得到），但不在這份清單裡
            "scope": {"markets": ["上市"], "otc_in_list": False, "otc_archived": True,
                      "text": "只含上市公司最近一批重大訊息；上櫃公司的公告請看個股頁或自選股公告"},
            "keywords": list(MATERIAL_NEWS_NEGATIVE_KEYWORDS),
        })
    except req_budget.Pending:                    # 12/28：股票清單還在讀 → 讀取中，不是程式錯誤
        return _core._pending_response("重大訊息")
    except Exception as e:
        _core.logger.error(f"api_material_news: {e}")
        return jsonify({"error": str(e), "ok": False, "count": 0, "items": []}), 500


# ★ 新增：2026-10-16——每日盤前／盤後市場報告（登入後可看，見 reports.py）。
@_core.app.route("/api/report/<kind>")
@_core.members.login_required
def api_report(kind):
    if kind not in ("premarket", "postmarket"):
        return jsonify({"error": "unknown report"}), 404
    try:
        import reports, re as _re
        d = request.args.get("date", "")
        d = d if _re.fullmatch(r"\d{4}-\d{2}-\d{2}", d or "") else None
        rep = reports.get_report(kind, date=d)
        import research_access
        if rep and not research_access.allowed():       # 12/27 B5：會員版拿掉國際段落，敘述改由規則產生
            rep = reports.member_view(rep)
        if not rep:
            # 12/06 UI5（UI-11）：get_report 讀取失敗也回 None；資料庫讀不到時回 503，不說成「這一天沒有報告」
            from state_store import store as _st
            _rs, _rv = _st.read_meta(reports._meta_key(kind, d) if d else f"report_{kind}_latest")
            if _rs == "error" or (_rs == "ok" and _rv):    # 讀取失敗，或剛才沒讀到但其實有存檔（暫時性失敗）
                return jsonify({"ok": False, "load_failed": True, "code": "report_unreadable", "error": "報告暫時無法讀取"}), 503
        dates_failed = False
        if request.args.get("with_dates") == "1":
            try:
                _dst = {}
                dates = reports.list_report_dates(kind, status=_dst)
                dates_failed = bool(_dst.get("failed"))     # 有幾天讀不到：清單照列讀得到的，另標讀取不完整（p2sec 合併審查 MEDIUM）
            except Exception:
                dates, dates_failed = [], True
        else:
            dates = None
        if not rep:
            if dates is not None:
                return jsonify({"ok": False, "report": None, "dates": dates, "dates_load_failed": dates_failed,
                                "msg": "這一天沒有報告（盤前約每日 08:35、盤後約 21:35 自動產生）"})
            return jsonify({"ok": False, "report": None,
                            "msg": "報告尚未產生（盤前約每日 08:35、盤後約 21:35 自動產生）"})
        out = {"ok": True, "report": rep}
        if dates is not None:
            out["dates"] = dates
            out["dates_load_failed"] = dates_failed
        return jsonify(out)
    except Exception as e:
        _core.logger.error(f"api_report({kind}): {e}", exc_info=True)
        return jsonify({"ok": False, "error": "報告載入失敗"}), 500


@_core.app.route("/api/report/<kind>/rebuild", methods=["POST"])
@_core.owner_action("report_rebuild")
def api_report_rebuild(kind):
    """站主專用：立即重建報告（不必等排程），方便驗證與補發。"""
    if kind not in ("premarket", "postmarket"):
        return jsonify({"error": "unknown report"}), 404
    try:
        import reports
        rep = reports.build_report(kind)
        if rep is not None and rep.get("saved") is False:
            # 5xx 內容會被 protect 換成通用訊息，只留白名單代碼；前端依 code 顯示「存檔失敗」
            return jsonify({"ok": False, "code": "report_save_failed", "error": "報告已產生但存檔失敗，請稍後再試"}), 503
        return jsonify({"ok": True, "report": rep})
    except Exception as e:
        _core.logger.error(f"api_report_rebuild({kind}): {e}", exc_info=True)
        return jsonify({"ok": False, "error": "報告重建失敗"}), 500


@_core.app.route("/api/stock_report/<code>")
@_core.members.login_required
def api_stock_report(code):
    code = (code.split(".")[0] or "").strip()
    if not code.isdigit():
        return jsonify({"ok": False, "error": "代號格式不正確"}), 400
    try:
        import reports
        rep = reports.get_stock_report(code)
        # ★ 2026-12-17 站主「AI 財報一直錯誤」：AI 失敗時存下的規則版會被當天快取住，之後按「重新產生」也只拿回
        # 同一份規則版、不會再試 AI。今天已存的是規則版時，按產生就重新試一次（仍受下面的次數上限）；AI 版照舊用快取。
        if rep and request.args.get("build") == "1" and rep.get("narrative_source") != "ai":
            rep = None
        if not rep and request.args.get("build") == "1":
            # 2026-12-03 資安稽核：產生報告會耗用共用額度；要求網頁自己的 X-TS 標頭，
            # 別的網站無法用連結或圖片讓已登入的人在不知情下觸發（跨站請求帶不了自訂標頭）
            if request.headers.get("X-TS") != "1":
                return jsonify({"ok": False, "error": "請從網頁上的按鈕產生"}), 403
            # ★ 2026-12-03 資安稽核：產生報告會呼叫外部模型（共用額度）。只接受股票清單裡真的有的代號，
            # 並限制每個來源每小時 6 份、全站每小時 60 份，避免被拿來大量消耗模型額度
            try:
                from stock_universe import get_stock_info_any
                if not (get_stock_info_any(f"{code}.TW", include_inactive=True)
                        or get_stock_info_any(f"{code}.TWO", include_inactive=True)):
                    return jsonify({"ok": False, "error": "找不到這個代號"}), 404
            except Exception as _e:
                _core.logger.warning(f"api_stock_report 代號檢查失敗（照常產生）：{_e}")
            # 12/20 系統稽核：先確認有空位再扣次數。原本先扣次數才檢查忙碌，忙碌被拒也算一次，重試幾次就把額度用光
            if not _core._RPT_BUILD_SEM.acquire(blocking=False):
                return jsonify({"ok": False, "error": "目前有其他報告正在產生，請稍候 1～2 分鐘再試"}), 429
            try:
                if not _core._report_build_quota():
                    return jsonify({"ok": False, "error": "產生次數已達上限，請稍後再試"}), 429
                rep = reports.build_stock_report(code)
            finally:
                _core._RPT_BUILD_SEM.release()
        if not rep:
            return jsonify({"ok": False, "report": None, "msg": "尚未產生，點『產生 AI 財報整理』即可"})
        return jsonify({"ok": True, "report": rep})
    except Exception as e:
        _core.logger.error(f"api_stock_report({code}): {e}", exc_info=True)
        return jsonify({"ok": False, "error": "財報整理產生失敗"}), 500


@_core.app.route("/api/finmind/stock/<code>")
@_core._research_ctx
def api_finmind_stock(code: str):
    """個股研究的 FinMind 補充資料：籌碼、融資券、借券、外資持股、估值位置、營收、三表、股利、新聞＋白話解讀。"""
    import req_budget as _rb
    try:
        import finmind_data as finmind
        # 12/20 載入效能：背景組裝（同一檔同一時間只一份），最多等 5 秒；等不到回上一次成功的（標 stale）或 503 可重試
        # 12/27 OWNER-1226-DATA-SCOPE：會員與訪客只給官方公開資料（不查 FinMind），和站主版分開存
        _own = _core.research_access.allowed()
        key = (f"fmstock:{str(code).upper()}:{'co' if finmind._CACHE_ONLY.get() else 'full'}" if _own
               else f"fmstock-public:{str(code).upper()}")

        def _public():                 # 12/28：附上站內存好的官方營收、逐季財報、估值歷史，雷達側欄用
            import fin_history
            p = finmind.public_pack(code)
            return p if p.get("error") or p.get("is_fund") else dict(p, official=fin_history.brief(p["code"]))
        try:
            out, lg = _core._bounded_payload(key, lambda: finmind.stock_pack(code) if _own else _public(), _core._FMSTOCK_WAIT,
                                             ok=lambda v: isinstance(v, dict) and not v.get("error"))
        except _rb.Pending:
            return _core._pending_response("個股補充資料")
        if lg:
            out = dict(out, stale=True, stale_fetched_at=lg.get("fetched_at"))
            _core._no_resp_cache()
        if not out.get("error"):
            import content_audit
            out = content_audit.apply_pack(str(code).strip().upper(), out)
        return jsonify(out), (400 if out.get("error") else 200)
    except Exception as e:
        _core.logger.warning(f"api_finmind_stock {code}: {e}")
        return jsonify({"error": "資料暫時無法取得"}), 500


@_core.app.route("/api/finmind/market")
def api_finmind_market():
    """大盤三大法人、融資融券、台指期（日盤／夜盤）、期貨三大法人。
    12/27 OWNER-1226-DATA-SCOPE：整包都是 FinMind，只給站主；會員的期貨與選擇權籌碼看 /api/taifex（期交所）。"""
    if not _core.research_access.allowed():
        return jsonify(_core.research_access.restricted_payload())
    import req_budget as _rb
    try:
        import finmind_data as finmind
        # 12/20 載入效能：故障注入時原本要等約 60 秒。背景組裝，最多等 5 秒；等不到回上一次成功的（標 stale）或 503 可重試
        try:
            out, lg = _core._bounded_payload("fmmarket", finmind.market_pack, _core._FMMARKET_WAIT,
                                             ok=lambda v: isinstance(v, dict) and not v.get("error"))
        except _rb.Pending:
            return _core._pending_response("大盤籌碼資料")
        if lg:
            out = dict(out, stale=True, stale_fetched_at=lg.get("fetched_at"))
            _core._no_resp_cache()
        return jsonify(out)
    except Exception as e:
        _core.logger.warning(f"api_finmind_market: {e}")
        return jsonify({"error": "資料暫時無法取得"}), 500


@_core.app.route("/api/finmind/status")
@_core.admin_auth.admin_required
def api_finmind_status():
    import finmind_data as finmind
    return jsonify(finmind.status())


@_core.app.route("/api/instruments/<ticker>")
@_core._research_ctx
def api_instrument(ticker: str):
    """個股研究頁的主要資料（組裝見 _instrument_build）。
    ★ 2026-12-20 載入效能：故障注入（外部來源逾時）時這一頁原本超過 2 分鐘才回。改由背景組裝（同一檔同一時間只組一次），
    網頁最多等 _INSTR_WAIT 秒（app.py）；等不到 → 上一次成功組好的這一檔（標 stale＋fetched_at；報價、K 線各自帶資料日期），
    沒有就 503＋load_failed（前端顯示可重試）。背景組好的結果 60 秒內重試直接拿到。"""
    import finmind_data as _fmd
    import req_budget as _rb
    # 12/22 OWNER-1222-MIS-OWNER-ONLY：會員版不含 MIS 盤中報價，與站主版分開存
    key = f"instrument:{ticker.upper()}:{'co' if _fmd._CACHE_ONLY.get() else 'full'}:{_core.intraday_access.role_tag()}"
    try:
        out, lg = _core._bounded_payload(key, lambda: _instrument_build(ticker), _core._INSTR_WAIT,
                                         weak=lambda v: isinstance(v, dict) and bool(v.get("ohlcv_error")))
    except _rb.Pending:
        return _core._pending_response("個股資料")
    out = dict(out)                       # 共用的組裝結果：下面就地整理錯誤欄位前先複製（巢狀欄位由 _instrument_errors 自行複製）
    if lg:
        out.update(stale=True, stale_fetched_at=lg.get("fetched_at"))
        _core._no_resp_cache()
    _core._instrument_errors(out, _core._viewer_is_owner())
    import content_audit                  # 12/28 顯示前核對：官方數字彼此對不上的欄位先不顯示（只改這次回應的複本）
    out = content_audit.apply_instrument(str(ticker).upper().split(".")[0], out)
    _core.logger.info(f"instrument timing {out.get('ticker')}: {out.get('timing')}")
    return jsonify(out)


def _margin_series(store, code: str, ticker: str) -> list:
    """每季利潤率：上市快照（代號）與上櫃快照（代號@OTC）選一份，不混用。
    比「最新一個有數字的季度」，較新的那份優先；一樣新就用現在所屬市場的。整份都沒有數字就回空（Codex 複查 6）。"""
    otc = str(ticker).upper().endswith(".TWO")
    best, best_q = [], None
    for key in ([f"{code}@OTC", code] if otc else [code, f"{code}@OTC"]):
        rows = store.get_quarterly_margin_series(key, 12) or []
        qs = []
        for r in rows:
            y, _, q = str(r.get("period") or "").partition("Q")
            if y.isdigit() and q.isdigit() and (r.get("gross_margin_pct") is not None or r.get("operating_margin_pct") is not None):
                qs.append((int(y), int(q)))
        if qs and (best_q is None or max(qs) > best_q):
            best, best_q = rows, max(qs)
    return best


def _instrument_build(ticker: str) -> dict:
    """★ 新增：2026-09-29——個股研究頁的主要資料來源，把已經存在、但分散在
    各個模組的資料聚合成一份回應：基本資料（stock_universe）、日線行情+
    技術指標（data_fetcher.fetch_ohlcv + indicators.calc_all_indicators，
    跟 scanner.py 產生訊號用的是同一套計算）、基本面（get_profitability_
    quality/估值/月營收）、重大訊息公告、目前有效訊號、近期歷史訊號。任一
    區塊失敗只影響那個區塊（優雅降級，其餘照常回傳），不會因為某個資料源
    掛掉就整頁失敗。
    ★ 修正：2026-09-29——使用者反映「查詢限制在200張(成交量門檻)以內」——
    原本用 get_stock_info()（查 build_universe() 的掃描池，受 config.py
    THRESH['min_avg_volume'] 200張門檻限制）取基本資料，代表成交量沒有到
    200張的股票（尤其是大多數上櫃小型股）完全查不到。改用不設門檻的
    get_stock_info_any()（查 build_full_universe()，涵蓋全部上市＋上櫃
    股票），查詢範圍不再受掃描池門檻限制。同時使用者要求要能清楚看到每一
    塊資料的來源/正確性，所以加了 data_sources 區塊、in_scan_universe／
    is_disposal_or_attention 旗標。"""
    raw = ticker.upper()
    had_suffix = "." in raw
    t = raw if had_suffix else raw + ".TW"
    code = t.split(".")[0]
    out = {"ticker": t, "code": code}
    _T0 = __import__("time").time()
    def _tk(k):
        out.setdefault("timing", {})[k] = round(__import__("time").time() - _T0, 1)
    try:
        from stock_universe import get_stock_info_any
        info = get_stock_info_any(t, include_inactive=True)
        info = dict(info) if info else None     # ★ 2026-12-02（Codex 最終審查）：複製一份，頁首報價更新不可改到全市場共用索引（challenger 參考價等）
        # 使用者只輸入代號、不帶 .TW/.TWO 後綴時，這裡預設先猜 .TW（上市），但
        # 很多股票其實是上櫃（.TWO），猜錯會導致整頁查無資料。build_full_universe()
        # 同時涵蓋上市+上櫃全部股票，所以猜 .TW 沒找到、使用者原本又沒指定後綴時，
        # 改猜 .TWO 再試一次；兩次都沒有才真的代表這檔不存在於 TWSE/TPEX 公開清單
        # （例如下市、代號輸入錯誤）。
        if info is None and not had_suffix:
            t2 = code + ".TWO"
            info2 = get_stock_info_any(t2, include_inactive=True)
            info2 = dict(info2) if info2 else None
            if info2 is not None:
                t = t2; info = info2
                out["ticker"] = t
        if info and not _core.intraday_access.allowed() and (
                info.get("intraday_base") or info.get("phase_unknown") or info.get("live")):
            # 12/22 OWNER-1222-MIS-OWNER-ONLY：底表這一列是 MIS 備援抓的盤中值 → 會員版價格留空，不拿來充數
            info.update({k: None for k in ("close", "change", "change_pct", "open", "high", "low", "volume_lots")
                         if k in info}, live_hidden=True)
        out["info"] = info
        if info is None:
            try:
                import company_info
                out["emerging"] = [x for x in company_info.find_emerging(code) if x["code"] == code]
            except Exception:
                pass
    except Exception as e:
        out["info"] = None; out["info_error"] = str(e); out["info_failed"] = True       # 前端只看旗標，不讀錯誤原文
    try:
        import market_extras
        from state_store import store as _st2
        out["flags"] = market_extras.stock_flags(code, (out.get("info") or {}).get("volume_lots"), _st2)
    except Exception as e:
        out["flags"] = {"flags": [], "error": str(e)}
    try:
        # Codex #285 第 3 輪：法人「近 5／20 日合計」要確認交易日連續——給前端近 100 天的交易日曆（只讀本機假日表；12/27 起法人明細有 60 個交易日）
        import freshness as _fr
        from datetime import timedelta as _td
        _t0 = _fr.now_tpe().replace(hour=0, minute=0, second=0, microsecond=0)
        from finmind_data import _tday as _tdy
        out["trading_days"] = [(_t0 - _td(days=k)).strftime("%Y-%m-%d") for k in range(100, -1, -1)
                               if _tdy(_t0 - _td(days=k))]
    except Exception as e:
        out["trading_days"] = None      # 查不到日曆：前端退回原本的日曆天近似
        out["trading_days_error"] = f"{type(e).__name__}: {e}"
    # 2026-10-08：官方日行情（上市）常晚一天更新，研究頁會停在前一天。改抓證交所 MIS 這一檔的最新成交，
    # 日期較新就以 MIS 為準（收盤後為當日定案價），官方數字保留在 info.official 供對照。
    _q = None
    _mis_applied = False
    try:
        import realtime
        _inf = out.get("info") or {}
        # 12/22 OWNER-1222-MIS-OWNER-ONLY：會員與訪客不查 MIS（頁首維持官方日行情與它的資料日期）
        _q = realtime.get_quote(code, _inf.get("market")) if _core.intraday_access.allowed() else None
        if _inf.get("price_is_ref") and not _inf.get("no_trade_today") and not _inf.get("no_trade_date"):
            # 備援列沒有成交價、close 只是昨收，且不確定有沒有成交：頁首價格與漲跌留空（第 18 輪）
            _inf.update({"close": None, "change": None, "change_pct": None})
        _qd0 = _inf.get("quote_date") or ""
        if _inf.get("no_trade_today") and _qd0 != realtime.now_tpe().strftime("%Y-%m-%d"):
            # 「今日尚無成交」只對今天成立；較早日期的列改標「那一天無成交」，價格仍只是參考價（Codex 第 12 輪）
            _inf.update({"no_trade_today": False, "no_trade_date": _qd0 or None})
        # 同一天但頁首沒有有效成交（價格空白、或掛牌表標未成交）時，已選出的成交報價也要接手（Codex #291 第 7 輪）
        _hdr_empty = bool(_inf) and (_inf.get("close") is None or _inf.get("no_trade_today") or _inf.get("no_trade_date") or (
            _inf.get("from_master") and not _inf.get("traded_on_quote_date")))
        if _q and _q.get("price") and _q.get("date") and _inf and (_q["date"] > _qd0 or (_q["date"] == _qd0 and _hdr_empty)):
            _inf["official"] = {k: _inf.get(k) for k in ("close", "change_pct", "volume_lots", "quote_date")}
            _inf.update({"close": _q["price"], "change_pct": _q.get("change_pct"), "change": _q.get("change"),
                         "volume_lots": _q.get("volume_lots"),   # MIS 沒給量就留空，不沿用前一天的量（Codex 最終審查）
                         "quote_date": _q["date"], "quote_time": _q.get("time"), "quote_source": _q.get("source"),
                         "live": bool(_q.get("live")), "from_master": False, "traded_on_quote_date": True,
                         "no_trade_today": False, "no_trade_date": None, "quote_applied": True, "price_is_ref": False})
            _mis_applied = True
        elif (_q and _inf and _q.get("price") is None and _q.get("volume_lots") == 0   # 只有明確 0 張才算「尚無成交」；缺量不下結論（第 14、16 輪）
              and _q.get("date") == realtime.now_tpe().strftime("%Y-%m-%d")
              and (_q["date"] > _qd0 or (_q["date"] == _qd0 and _hdr_empty))):
            # 盤中 MIS 確認「今天還沒有成交」：頁首不可拿舊收盤＋舊漲跌冒充今天（Codex #291 第 2 輪）。
            # 價格只當參考價（昨收）顯示，漲跌留空
            # 日期標成 MIS 今天；價格是 MIS 給的昨收（參考價，沒有就留空）；今天沒有開高低，不沿用更早那天的（Codex 第 5 輪）
            _inf["official"] = {k: _inf.get(k) for k in ("close", "change_pct", "volume_lots", "quote_date")}
            _inf.update({"no_trade_today": True, "no_trade_date": None, "change": None, "change_pct": None, "volume_lots": 0,
                         # MIS 沒給昨收時，只保留「同一天」已確認的參考價（清單已標尚無成交）；其他情況留空
                         "close": _q.get("prev_close") or (_inf.get("close") if (_inf.get("no_trade_today") and _qd0 == _q["date"]) else None),
                         "quote_date": _q["date"],
                         "open": None, "high": None, "low": None, "from_master": False, "quote_source": _q.get("source"),
                         "quote_applied": True})
        elif (_q and _inf and (_inf.get("no_trade_today") or _inf.get("no_trade_date")) and _q.get("price") is None
              and (_q.get("volume_lots") or 0) > 0 and _q.get("date") == _qd0):
            # 同日標「尚無成交」但報價已有成交量（只是這一盤缺價）：撤銷標記，價格與漲跌留空，量照實（Codex #291 第 15 輪）
            _inf.update({"no_trade_today": False, "no_trade_date": None, "close": None, "change": None, "change_pct": None,
                         "volume_lots": _q.get("volume_lots"), "quote_applied": True,
                         "live": bool(_q.get("live")), "quote_time": _q.get("time"), "quote_source": _q.get("source")})
        out["quote"] = _q
        if not _core.intraday_access.allowed():
            out["quote_restricted"] = {"note": _core.intraday_access.NOTE, "link": _core.intraday_access.MIS_PAGE}
    except Exception as e:
        out["quote_error"] = str(e)
    try:
        # ★ 2026-12-02（第三方審查／Codex 根因 3）：頁首仍停在較舊交易日（例：12/01 2,280），但官方已有較新一天收盤
        # （12/02 2,310）→ 用官方日行情（未還原）的收盤、官方漲跌、開高低與張數「整組」更新，日期一起換；只影響畫面。
        _inf = out.get("info") or {}
        if _inf and not _inf.get("live"):
            import finmind_data as _fmd
            _ob = _fmd.latest_official_bar(code)
            _qd = _inf.get("quote_date") or ""
            # 較新的官方交易日一律接手；同一天但頁首來自非盤中的 MIS 快照時，也由官方定案收盤整組接手
            # 今天尚無成交、官方日線還停在更早的日子：不接手（無法確認那天就是昨收，寧可留空）
            _nt_older = _inf.get("no_trade_today") and _ob and _ob["date"] < ((_q or {}).get("date") or "")
            # 頁首同一天卻沒有有效成交（掛牌表標無成交、或價格空白）時，官方同日日線有成交就整組接手
            _same_day_empty = bool(_ob) and _ob["date"] == _qd and (_inf.get("close") is None or _inf.get("no_trade_today") or _inf.get("no_trade_date") or (
                _inf.get("from_master") and not _inf.get("traded_on_quote_date")))
            if _ob and not _ob.get("stale") and not _nt_older and (
                    _ob["date"] > _qd or (_ob["date"] == _qd and (_mis_applied or _same_day_empty))):
                if not _mis_applied:
                    _inf["official"] = {k: _inf.get(k) for k in ("close", "change_pct", "volume_lots", "quote_date")}
                _inf.update({"close": _ob["close"], "change": _ob["change"], "change_pct": _ob["change_pct"],
                             "open": _ob["open"], "high": _ob["high"], "low": _ob["low"],
                             "volume_lots": _ob["volume_lots"], "quote_date": _ob["date"],
                             "quote_source": "證交所／櫃買官方日行情（經 FinMind）", "live": False, "header_official": True, "quote_time": None,
                             "from_master": False, "traded_on_quote_date": True, "no_trade_today": False, "no_trade_date": None, "price_is_ref": False,
                             "quote_applied": False})
    except Exception as e:
        _core.logger.warning(f"latest_official_bar {code}: {e}")
    try:
        from data_fetcher import fetch_ohlcv
        from state_store import store as _dbs
        # 5 年長歷史與一年日線互不相依，原本串行（冷快取時合計近 20 秒），改成同時抓。
        _fut_long = _core._rsubmit(_core._long_history, t)
        try:
            from data_fetcher import fill_from_finmind
            fill_from_finmind(t)
        except Exception as _e:
            _core.logger.warning(f"fill_from_finmind {t}: {_e}")
        ohlcv = fetch_ohlcv(t, "daily")
        if not ohlcv and out.get("info") and _core.research_access.allowed():
            # 12/27（Codex 複查 1）：這份備援取自研究級來源，只給站主；會員沒有可用的日線就照實沒有
            try:   # Yahoo 沒有這檔（ETN、冷門新掛牌）→ FinMind 官方日行情，「只給畫面用」，不寫進掃描共用的行情表
                from data_fetcher import display_ohlcv_from_finmind
                ohlcv = display_ohlcv_from_finmind(t)
            except Exception as _e:
                _core.logger.warning(f"display_ohlcv_from_finmind {t}: {_e}")
        _tk("fill_and_ohlcv")
        try:   # 收盤後 K 線（Yahoo）還沒有今天這根時，用 MIS 當日定案的開高低收補上，指標才會是最新的
            import realtime as _rt
            if (ohlcv and ohlcv.get("dates") and _q and _q.get("price") and _q.get("open") and _q.get("high")
                    and _q.get("low") and _q.get("date") and _q["date"] > ohlcv["dates"][-1] and not _rt.market_open()):
                ohlcv = dict(ohlcv)
                for k, v in (("dates", _q["date"]), ("opens", _q["open"]), ("highs", _q["high"]), ("lows", _q["low"]),
                             ("closes", _q["price"]), ("volumes", _q.get("volume_lots") or 0)):
                    if isinstance(ohlcv.get(k), list):
                        ohlcv[k] = ohlcv[k] + [v]
                ohlcv["appended_mis_bar"] = _q["date"]
                # ★ 2026-11-12 逐棒階段 2：MIS 盤後定案補棒＝末棒血緣同步（收盤後、定案）
                ohlcv.update({"last_bar_final": 1, "last_bar_session": "regular",
                              "last_bar_source": str(_q.get("source") or "mis"),
                              "last_bar_source_time": None})
        except Exception as _e:
            _core.logger.warning(f"append MIS bar {t}: {_e}")
        # adjusted：是否為還原價（Yahoo 還原日線 True；交易所原始日行情 False）。複製一份再加，不動掃描共用的快取
        out["ohlcv"] = dict(ohlcv, adjusted=ohlcv.get("adjusted") is not False) if ohlcv else ohlcv
        if ohlcv:
            from indicators import calc_all_indicators
            out["indicators"] = calc_all_indicators(ohlcv)
        else:
            out["indicators"] = None
        try:
            # ★ 2026-10-15：原本等最多 45 秒，Yahoo 若變慢或回 401（偶發）會把整個個股研究頁
            # 拖到二十幾秒、前端等不到就中斷（production 實測 /api/instruments 499）。5 年長歷史只用於
            # K 線圖，拿不到時前端會自動退回一年日線，所以這裡縮短等待上限，確保整頁能快速回應。
            out["ohlcv_long"] = _fut_long.result(timeout=12)
            _tk("long_history")
        except Exception as _e:
            _core.logger.warning(f"ohlcv_long {t}: {_e}"); out["ohlcv_long"] = None
        if not out.get("ohlcv") and out.get("ohlcv_long") and len(out["ohlcv_long"].get("closes") or []) >= 20:
            # 備援：一年日線抓不到時，改用長歷史最近 250 根，避免 K 線整個空白
            _L = out["ohlcv_long"]
            _o = {k: (v[-250:] if isinstance(v, list) else v) for k, v in _L.items() if k != "quality"}
            _c = _o["closes"]
            _o.update({"source": "long_history_fallback", "tf_key": "daily", "bar_count": len(_c), "ticker": t,
                       "current_price": _c[-1], "prev_close": _c[-2] if len(_c) > 1 else _c[-1],
                       "change_pct": round((_c[-1] / _c[-2] - 1) * 100, 2) if len(_c) > 1 and _c[-2] else 0})
            out["ohlcv"] = _o
            try:
                from indicators import calc_all_indicators
                out["indicators"] = calc_all_indicators(dict(_o, volumes=[v or 0 for v in _o["volumes"]]))   # 指標計算維持原本缺量當 0 的行為
            except Exception as _e2:
                _core.logger.warning(f"fallback indicators {t}: {_e2}")
        if not out.get("ohlcv") and _dbs.read_meta("schema_probe")[0] == "error":
            # 12/30 斷線演練：資料庫這時讀不到、別處也沒有 → 標成「讀取失敗」，不讓空白看起來像這檔沒有日線
            out["ohlcv_error"] = "日線行情讀取失敗（資料庫暫時讀不到）"
        try:
            from state_store import store as _st
            ov = _st.get_official_volumes(code)
            n_ov = 0
            # ★ 2026-12-04 SWE 觀察員 #7：fetch_ohlcv／長歷史回傳的是快取裡的同一份 dict；直接寫入會改到掃描共用的快取，
            # 讓掃描的量能輸入取決於「有沒有人剛好看過這檔」。先複製一份再改，只影響這次回應。
            for _k in ("ohlcv", "ohlcv_long"):
                if isinstance(out.get(_k), dict):
                    out[_k] = dict(out[_k])
            for _o in (out.get("ohlcv"), out.get("ohlcv_long")):
                if not _o or not _o.get("dates"):
                    continue
                vols = list(_o.get("volumes") or [])
                flags = [0] * len(vols)
                for i, d_ in enumerate(_o["dates"]):
                    if d_ in ov and i < len(vols):
                        vols[i] = ov[d_]; flags[i] = 1
                _o["volumes"] = vols; _o["vol_official"] = flags
            n_ov = len(ov)
            out["vol_official_days"] = n_ov
            _core._kick_backfill(code, t, n_ov)
        except Exception as _e:
            out["vol_official_days"] = None          # 12/06：讀取失敗不是「0 天」
            out["vol_official_error"] = f"{type(_e).__name__}: {_e}"
    except Exception as e:
        out["ohlcv"] = None; out["indicators"] = None; out["ohlcv_error"] = str(e)
    try:
        from fundamentals import get_profitability_quality, fetch_monthly_revenue_map
        _tk("before_fundamentals")
        # 12/06：估值、月營收、獲利品質各自讀取，任一失敗只標那一塊（原本同一個 try，一塊失敗其餘也一起消失）
        try:
            out["profitability_quality"] = get_profitability_quality(code, include_otc=True)   # 顯示用：含上櫃
        except Exception as _e:
            out["profitability_quality"] = None; out["profitability_quality_error"] = f"{type(_e).__name__}: {_e}"
        _tk("profitability_quality")
        try:
            # 估值抓取函式遇來源失敗不丟例外（該市場沿用舊值，沒有舊值就缺）：依市場標示「抓取失敗」，
            # 與「來源正常但查無這檔」分開；估值表與失敗市場出自同一個快取項目（12/06 Codex 審查）
            from fundamentals import fetch_valuation_map_status
            _vm, _vfail = fetch_valuation_map_status()
            out["valuation"] = _vm.get(code)
            if out["valuation"]:                    # 複本上加畫面用欄位，不動共用快取（評分讀的是原欄位）
                from fundamentals import yield_shown
                _y = yield_shown(out["valuation"])
                out["valuation"] = {**out["valuation"], "yield_pct": _y, "yield_anomaly": (_y or 0) > _core.YIELD_ANOMALY_PCT}
            if out["valuation"] is None:
                _mk = "上櫃" if str(t).upper().endswith(".TWO") else "上市"
                if _mk in _vfail:
                    out["valuation_error"] = f"估值來源（{_mk}）本次抓取失敗"
        except Exception as _e:
            out["valuation"] = None; out["valuation_error"] = f"{type(_e).__name__}: {_e}"
        try:
            _rm = fetch_monthly_revenue_map()
            out["monthly_revenue"] = _rm.get(code)
            if not _rm:
                # 月營收抓取函式在上市、上櫃與公開資訊觀測站都取不到時回空表（不丟例外）：標讀取失敗，不當成「沒有營收」
                out["monthly_revenue_error"] = "月營收來源本次抓取失敗（上市、上櫃與公開資訊觀測站都取不到）"
        except Exception as _e:
            out["monthly_revenue"] = None; out["monthly_revenue_error"] = f"{type(_e).__name__}: {_e}"
        try:
            from fundamentals import revenue_status
            out["revenue_status"] = revenue_status(code)
        except Exception as _e:
            out["revenue_status"] = {"error": str(_e)}
        try:
            from fund_score import build_fundamental_profile
            out["fundamental_profile"] = build_fundamental_profile(code)
            _tk("fund_profile")
        except Exception as _e:
            out["fundamental_profile"] = {"error": str(_e)}
    except Exception as e:
        out["fundamentals_error"] = str(e)
    _tk("fundamentals_done")
    try:   # 三大法人近 60 個交易日（T86，僅上市；張）。合計與連買只看最前面幾筆，不受長度影響
        import inst_dealer
        import ui_data
        from state_store import store as _st3
        from finmind_data import _valid_raw_date as _vrd
        dates = [x for x in (_st3.get_inst_dates(limit=65) or []) if _vrd(x)][:60]   # 先驗證日期再決定視窗與最新市場日
        bk = ui_data.backup_days(dates) if dates else set()      # 1/2：證交所沒給、由轉載來源補上的日子：會員當成缺那一天；站主照看，但來源要寫明
        if bk and not _core.research_access.allowed():
            dates = [x for x in dates if x not in bk]
        if dates:
            rows = [r for r in _st3.get_inst_since(dates[-1], code=code)
                    if r.get("code") == code and _vrd(r.get("trade_date")) and r["trade_date"] in dates]   # 日期不合法的列不採用（明細、合計、連買同一批）
            seq = [{"date": r["trade_date"], "foreign": r["foreign_net"], "trust": r["trust_net"],
                    "dealer": inst_dealer.of(r),       # 和買賣超排行同一個算法；缺值就留空，不當 0
                    "total": r["total_net"]} for r in sorted(rows, key=lambda r: r["trade_date"], reverse=True)]
            if seq and seq[0]["date"] < dates[:20][-1]:
                seq = []                 # 最近 20 個交易日都沒有這一檔（例如已轉上櫃）：照舊視為沒有資料，由下方補位
            out["inst"] = {"days": seq, "latest_market_date": dates[0],
                           # 這幾天的自營商由已進位的張數推算，最多差 1 張（加欄位以前存的日子）
                           "dealer_derived": sorted(r["trade_date"] for r in rows if inst_dealer.derived(r)) if seq else [],
                           "sum5": {k: _core._inst_window_sum(seq, 5, k) for k in ("foreign", "trust", "dealer", "total")},
                           "sum20": {k: _core._inst_window_sum(seq, 20, k) for k in ("foreign", "trust", "dealer", "total")},
                           "streak": {k: _core._inst_streak(seq, k) for k in ("foreign", "trust")},
                           "source": "證交所 T86 三大法人買賣超日報（僅上市；單位：張）。自營商欄含外資自營商（＝合計−外資−投信）"
                                     + (f"；其中 {'、'.join(sorted(bk & set(dates)))} 證交所沒有取到，由 FinMind 補上" if bk & set(dates) else "")}
    except Exception as e:
        out["inst_error"] = str(e)
    # 12/28：上櫃三大法人每天存一份官方檔（12/27 起）。會員版直接用；站主版累積滿 20 天後也改用官方，之前沿用下面的研究級來源
    try:
        if not (out.get("inst") or {}).get("days") and str(t).upper().endswith(".TWO"):
            import market_history as _mh
            _ot = [{"date": r["d"], "foreign": r["foreign_net"], "trust": r["trust_net"], "dealer": r["dealer_net"], "total": r["total_net"]}
                   for r in reversed(_mh.otc_inst_series(code, 95))]
            if _ot and (len(_ot) >= 20 or not _core.research_access.allowed()):
                out["inst"] = {"days": _ot[:60], "latest_market_date": _ot[0]["date"], "archive_from": _ot[-1]["date"],
                               "sum5": {k: _core._inst_window_sum(_ot, 5, k) for k in ("foreign", "trust", "dealer", "total")},
                               "sum20": {k: _core._inst_window_sum(_ot, 20, k) for k in ("foreign", "trust", "dealer", "total")},
                               "streak": {k: _core._inst_streak(_ot, k) for k in ("foreign", "trust")},
                               "source": "櫃買中心三大法人買賣超（本站每日存檔；單位：張）。自營商欄含外資自營商（＝合計−外資−投信）"}
    except Exception as e:
        _core.logger.warning(f"otc_inst_series {code}: {type(e).__name__}")
    # ★ 2026-10-15：上櫃(.TWO)個股或上市但 DB 尚無該檔 T86 時，改用 FinMind 個股法人補上（需 FINMIND_TOKEN）。
    # FinMind 同時涵蓋上市與上櫃；嚴格對應機構名稱，認不出就不輸出，確保不顯示錯誤數字。市場級「全體法人資金流向」
    # 仍只用證交所 T86 加總（口徑單一），這裡只補「個股」研究頁的逐日買賣超。
    try:
        if not (out.get("inst") or {}).get("days") and _core.research_access.allowed():   # 12/27：會員版不用轉載資料；上櫃由官方資料補（public_pack）
            import finmind
            from finmind_data import _valid_raw_date as _vrd2
            fdays = [x for x in (finmind.institutional(code, days=20) or []) if _vrd2(x.get("date"))]
            if fdays:
                # 市場最新日取「全市場 T86」與這檔兩者較新的，畫面才看得出這檔落後
                _lmd = max(str((out.get("inst") or {}).get("latest_market_date") or ""), str(fdays[0]["date"])[:10])
                out["inst"] = {"days": fdays, "latest_market_date": _lmd,
                               # 天數不足、任一日缺值或交易日不連續：該欄合計留空，不把缺值當 0
                               "sum5": {k: _core._inst_window_sum(fdays, 5, k) for k in ("foreign", "trust", "dealer", "total")},
                               "sum20": {k: _core._inst_window_sum(fdays, 20, k) for k in ("foreign", "trust", "dealer", "total")},
                               "streak": {k: _core._inst_streak(fdays, k) for k in ("foreign", "trust")},
                               "source": "FinMind 個股三大法人買賣超（單位：張；上市/上櫃皆有）"}
    except Exception as e:
        out.setdefault("inst_error", str(e))
    try:   # 同產業比較：同產業成交金額前 8 名（含本檔），附本益比／殖利率
        _inf = out.get("info") or {}
        sec = _inf.get("sector")
        if sec and sec not in ("其他", "未分類"):
            out["peers"] = _core._peers_block(code, sec)
    except Exception as e:
        out["peers_error"] = str(e)
    # ★ 2026-10-15 加速：以下各區塊是彼此獨立、各自對外抓取（除權息、公司概況、
    # 外資持股、集保分散、董監持股、個股新聞）的 I/O，原本逐一串行等待，冷快取時
    # 合計可達十餘秒。改成同時送進執行緒池並行抓取，再各自取回；任一失敗仍優雅降級、
    # 不影響其他區塊，且不改變任何資料內容或正確性，只縮短等待時間。
    def _ex_div():
        from calendar_events import get_ex_dividend
        _ed = get_ex_dividend(days=60) or {}
        # 12/06（Codex 審查）：這檔所屬市場的除權息來源失敗、又沒有可沿用的預告表時，不當成「沒有除權息」
        _mk = "上櫃" if str(t).upper().endswith(".TWO") else "上市"
        if _mk in (_ed.get("unavailable_markets") or []):
            _det = "；".join(e for e in (_ed.get("errors") or []) if str(e).startswith(_mk)) or "來源無回應"
            raise RuntimeError(f"除權息來源（{_mk}）本次抓取失敗：{_det}")
        return [x for x in (_ed.get("items") or []) if x.get("code") == code]
    def _profile():
        import company_info; return company_info.get_profile(code)
    def _foreign():
        import company_info; return company_info.get_foreign_holding(code)
    def _disp():
        import company_info; return company_info.get_dispersion(code)
    def _board():
        import company_info; return company_info.get_board_holding(code)
    def _news():
        import finmind; return finmind.news(code)
    def _efficiency():
        import finmind; return finmind.efficiency_days(code)
    def _analyst():
        import data_fetcher; return data_fetcher.fetch_analyst_consensus(t)
    _jobs = {"ex_dividend": _ex_div, "company_profile": _profile, "foreign_holding": _foreign,
             "dispersion": _disp, "board_holding": _board, "news_items": _news,
             "efficiency_days": _efficiency, "analyst_consensus": _analyst}
    # ★ 2026-12-26 OWNER-1226-DATA-SCOPE：分析師共識的來源只供站主研究。會員與訪客不查、不回數值，
    # 另在 research_only 列出這一項，畫面據此寫明原因（不顯示成「這檔沒有分析師覆蓋」）。
    # 在這裡（組裝執行緒，帶著請求的身分）先判斷好；子工作跑在執行緒池，拿不到請求的身分。
    # 12/27：個股新聞與經營效率天數取自 FinMind，同一條規則處理。
    _ro = [] if _core.research_access.allowed() else ["analyst_consensus", "news_items", "efficiency_days"]
    for _k in _ro:
        _jobs.pop(_k, None)
    out["research_only"] = list(_ro)
    _futs = {k: _core._rsubmit(fn) for k, fn in _jobs.items()}
    # ★ 2026-10-16 加速：每個子區塊最多等 _SECT 秒就先回，不讓最慢的一塊（集保分散／
    # 董監持股／外資持股這些較慢的官方端點）把整頁拖到 20 幾秒（手機 4G 常在載完前就逾時、
    # 整頁空白）。逾時的區塊這次先留空，但背景執行緒會跑完並寫入快取，使用者下次打開就有了，
    # 不會永久遺失資料（符合「不要錯誤資訊」：寧可這次先空、下次補上，也不顯示錯的）。
    def _resolve(key, default=None, timeout=12):
        if key in _ro:                      # 只供站主研究的項目：沒有送出查詢，值留空（不是錯誤）
            out[key] = default
            return
        try:
            out[key] = _futs[key].result(timeout=timeout)
        except Exception as e:
            out[key] = default; out[key + "_error"] = str(e) or type(e).__name__   # 逾時的 str(e) 是空字串
    _resolve("ex_dividend", [])
    try:
        from fundamentals import fetch_margin_short_map_display   # 顯示用（重試＋部分失敗短快取），掃描用的不動
        out["margin"] = fetch_margin_short_map_display().get(code)
    except Exception as e:
        out["margin_error"] = str(e)
    _tk("inst20_done")
    try:
        from fundamentals import fetch_material_news_risk_map
        out["material_news"] = fetch_material_news_risk_map().get(code, [])
        # ★ 2026-11-11 LIVE19：重大訊息來源僅涵蓋上市（TWSE）；上櫃(.TWO)無對應公開源。
        # 上櫃個股的空清單是「未涵蓋(unknown)」，不可被解讀為「無公告/無風險」。
        out["material_news_coverage"] = _core._material_news_coverage(t)
    except Exception as e:
        out["material_news"] = []; out["material_news_error"] = str(e)
        out["material_news_coverage"] = {"covered": False, "market": None,
                                         "note": "重大訊息查核失敗，暫列未涵蓋(unknown)"}
    try:
        # ★ 2026-12-02：個股頁「公告」改用重大訊息完整存檔（上市＋上櫃、所有公告、近 30 天），
        # 原本的 material_news 只有「命中負面關鍵字的上市公告」，上櫃與一般公告永遠空白卻顯示「沒有公告」。
        import material_news as _mn
        _st = _mn.status() or {}
        _poll = (_st.get("last_poll") or {}).get("ok") or {}
        _mk = "上櫃" if t.upper().endswith(".TWO") else "上市"
        out["announcements"] = {
            "items": [{"date": r.get("date"), "time": r.get("time"), "subject": r.get("subject"),
                       "category": r.get("category"), "level": r.get("level"),
                       "detail": str(r.get("detail") or "").strip()[:2500] or None, "cut": len(str(r.get("detail") or "").strip()) > 2500}
                      for r in _mn.query([code], days=30, limit=30)],
            "ok": bool(_poll.get(_mk)), "market": _mk, "since": _st.get("archive_since"), "days": _core._ann_days(_st.get("archive_since"))}
    except Exception as e:
        out["announcements"] = {"items": [], "ok": False, "error": type(e).__name__}
    try:   # 12/28：這一檔的法說會（從公告內文整理出來的日期、時間）與下一次月營收法定期限（遇休市順延）
        import material_news as _mn2
        out["conferences"] = [{k: x.get(k) for k in ("date", "end", "time", "announced", "changed")}
                              for x in _mn2.conferences_cached()["items"] if x["code"] == code][-6:]
    except Exception as e:
        _core.logger.warning(f"conferences {code}: {type(e).__name__}")
        out["conferences"] = None
    try:
        import ui_data as _ud
        out["revenue_next"] = _ud.next_revenue_deadline()
    except Exception as e:
        _core.logger.warning(f"revenue_next: {type(e).__name__}")
        out["revenue_next"] = None
    try:   # 2026-12-27：最近事件一行（除權息、處置／注意、重大訊息、月營收期限）；只讀快取與資料庫，不連外
        import stock_events
        _ev = stock_events.nearest({code: "OTC" if t.upper().endswith(".TWO") else "TSE"}).get(code) or {}
        out["events"], out["event"], out["events_unavailable"] = _ev.get("events"), _ev.get("event"), _ev.get("unavailable")
    except Exception as e:
        _core.logger.warning(f"stock_events {code}: {type(e).__name__}")
        out["events"], out["event"], out["events_unavailable"] = None, None, ["全部"]
    if code.startswith("00"):   # 12/27 ETF：官方淨值、折溢價、費用、配息（只讀排程已存的內容，不連外）
        try:
            import etf_official
            eo = out["etf_official"] = etf_official.detail(code)
            if eo:                      # 淨值走勢的日期軸用官方交易日，缺的日子前端才留得出空白；日曆確認不到回 None
                import ui_data
                eo["nav_days"] = ui_data.flow_days([{"d": r[0]} for r in eo["nav_history"]], n=120)
        except Exception as e:
            _core.logger.warning(f"etf_official {code}: {type(e).__name__}: {str(e)[:150]}")
            out["etf_official"] = None
        try:                            # 12/28 這檔 ETF 怎麼運作（類型、倍數、和指數的差距）；只讀已存的內容
            import etf_profile
            out["etf_profile"] = etf_profile.profile(code, (out.get("info") or {}).get("name") or "", "OTC" if t.upper().endswith(".TWO") else "TSE")
        except Exception as e:
            _core.logger.warning(f"etf_profile {code}: {type(e).__name__}: {str(e)[:150]}")
            out["etf_profile"] = None
    # ★ 2026-10-11：個股研究延伸資料（使用者要求）——公司概況、外資（機構）持股比率、
    # 集保股權分散（大戶／散戶）、技術指標白話解讀。逐項優雅降級，缺就不顯示。
    # （2026-10-15：以上四項與個股新聞已於前面並行送出，這裡只取回結果。）
    _resolve("company_profile")
    _resolve("foreign_holding")
    if _ro and (out.get("foreign_holding") or {}).get("source") == "finmind":
        out["foreign_holding"] = None    # 證交所端點連不上時的備援值取自研究級來源：會員版留空
    _resolve("dispersion")
    _resolve("board_holding")
    _resolve("efficiency_days")
    _resolve("analyst_consensus")
    try:   # 財務指標時間序列：月營收年增率＋季毛利率／營益率，皆取自本系統自官方 TWSE 綜合損益表解析、已累積的 DB 歷史。
        # ★ 2026-10-12：FinMind 衍生財務比率（EPS/ROE/ROA/淨利率/流動比率/股東權益比率/自由現金流）在未能確認
        # FinMind 綜合損益表 type 欄位實際名稱前，用別名比對會對到錯誤科目、算出錯誤數字（使用者回報廣達毛利率、
        # 股東權益比率等明顯錯誤）。「寧可沒有，也不要錯」——本批先停用 FinMind 衍生財務比率，只保留自有驗證資料；
        # 待以實際 API 回應核對欄位、並用已知個股（如廣達毛利率約個位數）驗證無誤後再重新開啟。
        from state_store import store as _stfs
        # 月營收年增率：優先用 DB 歷史，並補上「當期」最新一筆（避免近一兩個月還沒進歷史表而斷掉）
        rev = _stfs.get_monthly_revenue_series(code, 24)
        try:   # 補上最新一兩期：當期月營收是民國「資料年月」(如 '11509')，轉成 'YYYY-MM' 才能接在歷史序列後
            cur = out.get("monthly_revenue") or {}
            cp, cy = str(cur.get("period") or ""), cur.get("yoy_pct")
            if cp.isdigit() and len(cp) >= 5 and cy is not None:
                iso = f"{int(cp[:-2]) + 1911}-{cp[-2:]}"
                if not rev or rev[-1]["period"] != iso:
                    rev = rev + [{"period": iso, "yoy_pct": cy, "mom_pct": cur.get("mom_pct")}]
        except Exception:
            pass
        try:                          # 12/27：月營收金額（千元），每月從官方彙總存一份；讀不到留 None
            import market_history
            rev_amt = market_history.revenue_series(code, 24)
        except Exception as _e:
            _core.logger.warning(f"revenue_series {code}: {type(_e).__name__}")
            rev_amt = None
        import fin_history
        try:                          # 12/28：近 36 個月營收表、年營收、近 12 月合計（金額來自官方，百分比由金額重算）
            _amt = market_history.revenue_series(code, 96) if rev_amt is not None else []
            rev_tab = fin_history.revenue_view(_amt, _stfs.get_monthly_revenue_series(code, 36))
        except Exception as _e:
            _core.logger.warning(f"revenue_view {code}: {type(_e).__name__}: {str(_e)[:120]}")
            rev_tab = None
        try:                          # 12/28：逐季財報（每季存一份官方累計，相鄰兩季相減得單季）
            quarters = fin_history.quarters(code)
        except Exception as _e:
            _core.logger.warning(f"fin_history {code}: {type(_e).__name__}: {str(_e)[:120]}")
            quarters = None
        try:                          # 12/28：估值歷史（官方每日，12/27 起累積）
            from config import YIELD_ANOMALY_PCT as _ycap
            val_hist = fin_history.valuation_view(market_history.valuation_series(code), _ycap)
        except Exception as _e:
            _core.logger.warning(f"valuation_view {code}: {type(_e).__name__}")
            val_hist = None
        try:                          # 12/28：不同產業看不同的數字；金融業的損益結構（只供顯示，不進評分）
            import industry_view
            out["industry_view"] = industry_view.current(code, (out.get("info") or {}).get("sector"))
        except Exception as _e:
            _core.logger.warning(f"industry_view {code}: {type(_e).__name__}: {str(_e)[:120]}")
            out["industry_view"] = None
        out["fin_series"] = {"revenue": rev, "revenue_amount": rev_amt, "revenue_table": rev_tab, "quarters": quarters, "valuation": val_hist,
                             # 保險業比率不適用；上櫃的季度快照另存在「代號@OTC」（12/27）
                             "margin": [] if (out.get("profitability_quality") or {}).get("industry_type") == "ins"
                             else _margin_series(_stfs, code, t)}
    except Exception as e:
        out["fin_series"] = None; out["fin_series_error"] = str(e)
    _resolve("news_items")   # 個股新聞（FinMind，選用）；已於前面並行送出
    try:
        from indicators import interpret
        out["indicator_reading"] = interpret(out.get("indicators"))
    except Exception as e:
        out["indicator_reading"] = None; out["indicator_reading_error"] = str(e)
    # 內部人交易／分析師評級：台股無穩定的免費逐檔來源，抓不到就不放（不顯示佔版面的空區塊）。
    _tk("news_done")
    try:
        from scanner import scanner
        live = [s for s in scanner.get_status().get("signals", []) if s.get("ticker") == t]
        out["active_signal"] = live[0] if live else None
    except Exception as e:
        out["active_signal"] = None; out["active_signal_error"] = str(e)
    _tk("signal_done")
    try:
        from state_store import store
        history = [s for s in store.get_recent_signals(limit=300, days_back=180) if s.get("ticker") == t]
        for h in history[:20]:                      # 實際出場日（結算時存在 raw_json；舊紀錄沒有就留空，不拿 closed_at 冒充）
            if not h.get("exit_date"):
                try:
                    _rj = __import__("json").loads(h.get("raw_json") or "{}") or {}
                    h["exit_date"] = _rj.get("exit_date")
                    _ee = _rj.get("exit_estimated")
                    h["exit_estimated"] = ("stale" if _ee is True else _ee) or None
                except Exception:
                    h["exit_date"] = None
        out["signal_history"] = history[:20]
        # ★ 2026-11-11 LIVE09：區分「今日新訊號(active)」與「仍在追蹤的既有訊號(tracked，非今日新發但未結案)」。
        # 避免個股頁顯示「無有效訊號」卻在事件/持倉看到此股仍被追蹤的矛盾（active 僅指本日掃描新訊號）。
        out["tracked_signal"] = _core._pick_tracked_signal(history, out.get("active_signal"))
    except Exception as e:
        out["signal_history"] = []; out["signal_history_error"] = str(e); out["tracked_signal"] = None
    # ★ 新增：2026-09-29——使用者要求「保證資料來源的正確性以及準確度」，把每
    # 一塊資料實際的來源、更新頻率、已知限制明白列出來，不要讓使用者自己猜。
    try:
        from stock_universe import get_universe_data_meta
        meta = get_universe_data_meta()
        out["data_sources"] = {
            "quote_and_sector": {
                "quote_source": meta["quote_source"],
                "sector_source": meta["sector_source"],
                "sector_data_ok": meta["sector_data_ok"],
                "fetched_at": meta["fetched_at"],
                "update_freq": "每日一次（收盤後），非即時盤中報價",
                "scan_universe_threshold": meta["scan_universe_threshold"],
                # ★ 修正：2026-09-29——使用者回報「個股研究的資料有錯誤（上漲/
                # 下跌）」。根因：這裡原本一律顯示 meta["quote_trading_date"]——
                # 這是「優先取 TWSE 上市日期」的全市場代表日期，但 TWSE（上市）
                # 跟 TPEX（上櫃）兩邊官方資料目前不是同一天更新（TWSE 卡在假期
                # 前、TPEX 已經是今天），查詢一檔上櫃(.TWO)股票時，這檔股票自己
                # 的 info.quote_date 其實是正確、最新的日期，但頁面卻顯示了
                # TWSE 那個（對這檔股票而言是錯的）全市場日期，讓使用者以為看到
                # 的是舊資料，或反過來以為新資料是舊的——兩種情況都會被誤會成
                # 「資料算錯了」。修正：優先使用這檔股票自己的 info.quote_date
                # （來源同一份 stock_universe 資料，只是沒有被混用到別的交易所日
                # 期），查無 info 時才退回全市場代表日期。
                "quote_trading_date": ((out.get("info") or {}).get("quote_date")) or meta.get("quote_trading_date"),
                # 上市/上櫃兩邊「全市場」各自最新的資料日期＋是否不一致，供前端在
                # 兩邊確實不同天時額外示警（例如查上市股卻想順便知道上櫃那邊落後）。
                "tse_quote_date": meta.get("tse_quote_date"),
                "otc_quote_date": meta.get("otc_quote_date"),
                "dates_mismatch": meta.get("dates_mismatch", False),
            },
            "technical_indicators": {
                "source": "yfinance 日線 OHLCV，計算方式與每日訊號掃描（scanner.py）完全相同",
                "note": "K線根數不足（EMA長期均線需120根以上）時 indicators.valid=false，各子指標亦可能個別缺資料",
            },
            "fundamentals": {
                "valuation_source": (out.get("valuation") or {}).get("source", "twse_openapi／tpex_openapi（本益比/殖利率/股價淨值比）"),
                "monthly_revenue_source": (out.get("monthly_revenue") or {}).get("source", "twse_openapi／tpex_openapi（月營收）"),
                "note": "估值與營收資料可能落後（非即時），實際期間以回傳的 period 欄位為準",
            },
            "material_news": {"source": "TWSE OpenAPI t187ap04_L、櫃買中心 mopsfin_t187ap04_O（重大訊息公告，本站逐日累積，非全歷史）"},
        }
    except Exception as e:
        out["data_sources_error"] = str(e)
    _tk("total")
    return out


@_core.app.route("/api/timeline/<code>")
@_core._shared_cache(120)         # 鍵含身分（intraday_access.role_tag），站主與會員分開存
def api_timeline(code: str):
    """2026-12-28 個股時間軸：同一組交易日對齊的價、量、法人、融資，加上月營收、每股盈餘、股利與各期間漲跌幅（見 ui_data.py）。"""
    import req_budget as _rb
    try:
        import ui_data
        from stock_universe import get_stock_info_any
        t = code.upper()
        info = next((x for x in (get_stock_info_any(k, include_inactive=True) for k in ([t] if "." in t else [t + ".TW", t + ".TWO"])) if x), None)
        if not info:
            return jsonify({"ok": False, "error": "查無此代號"}), 404
        out, full = ui_data.timeline(info)
        if out.get("stale"):
            _core._mark_stale()
        elif not full:
            _core._no_resp_cache()
        return jsonify(out)
    except _rb.Pending:
        return _core._pending_response("個股時間軸")
    except Exception as e:
        _core.logger.warning(f"api_timeline: {type(e).__name__}: {str(e)[:120]}")
        return jsonify({"ok": False, "error": "個股時間軸暫時無法讀取"}), 500
