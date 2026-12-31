"""免登入公開端點（/api/public/*、manifest、robots、sitemap、隱私頁、圖示）——2026-12-20 全面稽核「拆分大檔」自 app.py 搬出（行為不變）。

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
from flask import Response, g, jsonify, request

__all__ = ['public_heartbeat', 'manifest', 'robots_txt', 'tdmrep_json', 'legal_page', 'sitemap_xml', 'favicon_ico', 'apple_touch_icon', 'hero_image', 'api_public_summary', 'api_public_research_snapshots', 'api_public_research_snapshot', 'api_public_pulse']


@_core.app.route("/api/public/heartbeat")
def public_heartbeat():
    """★ 2026-12-02 Codex 審查 [05][06]：給站外監測（UptimeRobot 等）用的「今天該做的事有沒有做完」。
    /healthz 只代表程序活著；程序活著但排程器停了、或 08:20 正式定案沒完成時，/healthz 仍是 200，站內告警也可能發不出去。
    這裡回 200＝正常；503＝需要處理（problems 列出原因代碼）。只回狀態，不含任何訊號內容、持倉或個資。"""
    body = _core._heartbeat_snapshot()
    body.pop("read_errors", None)               # 站外監測的回應內容維持修改前的欄位
    body.pop("calendar_source", None)
    problems = body["problems"]
    # 2026-12-03 隱私稽核（使用者：系統有什麼問題只有站主看得到）：站外監測只需要 HTTP 狀態碼（200／503）；
    # 細節（原因代碼、排程器分鐘數）只給站主，或帶 HEARTBEAT_TOKEN 的監測服務。
    # ★ 2026-12-06 OD-1205-11（站主核准）：金鑰放在網址（?key=）會進存取紀錄。新增標頭 X-Heartbeat-Token（或
    #   Authorization: Bearer）；既有 ?key= 繼續相容，站外監測不用立刻改。站主維運中心顯示最近一次用的是哪一種。
    if not (_core._viewer_is_owner() or _core._heartbeat_token_ok()):
        body = {"ok": not problems}
    return jsonify(body), (503 if problems else 200)


@_core.app.route("/manifest.webmanifest")
def manifest():
    import json as _j
    import brand
    icon = brand.icon_data_uri(small=False, radius=0)
    m = {"name": "台股波段智慧交易系統", "short_name": "台股波段", "id": "/", "start_url": "/", "scope": "/", "display": "standalone",
         "background_color": brand.NAVY, "theme_color": brand.NAVY, "lang": "zh-TW",
         "icons": [{"src": icon, "sizes": "any", "type": "image/svg+xml", "purpose": "any"},
                   # 12/31 手機安裝成 App 需要固定尺寸的 PNG；底色滿版、圖形在中央，系統裁成圓形也不會切到
                   *({"src": f"/hero/icon-{n}.png", "sizes": f"{n}x{n}", "type": "image/png", "purpose": p} for n in (192, 512) for p in ("any", "maskable"))]}
    return (_j.dumps(m, ensure_ascii=False), 200, {"Content-Type": "application/manifest+json; charset=utf-8", "Cache-Control": "public, max-age=86400"})


@_core.app.route("/robots.txt")
def robots_txt():
    """12/26：明列不允許的 AI 訓練／AI 搜尋爬蟲（名單與 protect.AI_BOTS 同一份，伺服器端也會擋）；一般搜尋引擎只收錄公開頁。"""
    import protect as _p
    ai = "".join(f"User-agent: {n}\n" for n in (*_p.AI_BOTS, *_p.AI_ROBOTS_ONLY)) + "Disallow: /\n\n"
    body = (ai + "User-agent: *\nDisallow: /api/\nDisallow: /auth/\nAllow: /\n"
            + "Sitemap: " + _core.members._base_url() + "/sitemap.xml\n")
    return (body, 200, {"Content-Type": "text/plain; charset=utf-8", "Cache-Control": "public, max-age=86400"})


@_core.app.route("/.well-known/tdmrep.json")
def tdmrep_json():
    """12/26 文字與資料探勘（TDM）權利保留宣告（W3C TDM Reservation Protocol）：全站內容保留，不同意拿去做資料探勘或 AI 訓練。
    回應標頭另有 tdm-reservation: 1（見 app._security_headers）。"""
    import json as _j
    return (_j.dumps([{"location": "/", "tdm-reservation": 1}]), 200,
            {"Content-Type": "application/json; charset=utf-8", "Cache-Control": "public, max-age=86400"})


@_core.app.route("/privacy")
@_core.app.route("/terms")
def legal_page():
    """★ 2026-12-03（全站檢視：/terms、/privacy 原本 404）：服務條款與隱私說明獨立頁，版本與登入同意紀錄共用。"""
    from flask import render_template
    import members as _m
    kind = "privacy" if request.path.rstrip("/") == "/privacy" else "terms"
    title = "隱私說明" if kind == "privacy" else "服務條款"
    desc = "台股波段蒐集哪些個人資料、保存多久與如何刪除。" if kind == "privacy" else "台股波段的服務內容、非投資建議聲明與使用規範。"
    html = render_template("legal.html", kind=kind, title=title, desc=desc, ver=_m.TERMS_VERSION,
                           login_days=_m.LOGIN_EVENTS_KEEP_DAYS, fb_years=_m.FEEDBACK_KEEP_DAYS // 365)
    g.csp_scripts = ()          # 這一頁沒有任何內嵌腳本
    return (html, 200, {"Content-Type": "text/html; charset=utf-8", "Cache-Control": "public, max-age=3600"})


@_core.app.route("/sitemap.xml")
def sitemap_xml():
    base = _core.members._base_url()
    urls = "".join(f"<url><loc>{base}{p}</loc></url>" for p in ("/", "/terms", "/privacy"))
    body = f'<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{urls}</urlset>'
    return (body, 200, {"Content-Type": "application/xml; charset=utf-8", "Cache-Control": "public, max-age=86400"})


@_core.app.route("/favicon.ico")
def favicon_ico():
    import brand
    svg = brand.icon_svg()
    return (svg, 200, {"Content-Type": "image/svg+xml", "Cache-Control": "public, max-age=604800"})


@_core.app.route("/apple-touch-icon.png")
@_core.app.route("/apple-touch-icon-precomposed.png")
def apple_touch_icon():
    import base64 as _b64
    return (_b64.b64decode(_core._APPLE_ICON_B64), 200, {"Content-Type": "image/png", "Cache-Control": "public, max-age=604800"})


@_core.app.route("/hero/<name>")
def hero_image(name):
    """12/28 未登入頁首屏的山脊圖（依加權指數每日收盤事先算好的圖檔，不在伺服器上繪製）。只給固定的檔名；12/31 加上安裝成 App 用的兩張圖示。
    網址帶版本參數，換圖時一起改，所以可以長期快取。"""
    from flask import abort, send_from_directory
    kinds = {"ridge-d.avif": "image/avif", "ridge-m.avif": "image/avif", "ridge-d.webp": "image/webp", "ridge-m.webp": "image/webp",
             "icon-192.png": "image/png", "icon-512.png": "image/png"}
    if name not in kinds:
        abort(404)
    r = send_from_directory(_core.os.path.join(_core.TEMPLATE_DIR, "hero"), name, mimetype=kinds[name])
    r.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    return r


@_core.app.route("/api/public/summary")
@_core._shared_cache(30)
def api_public_summary():
    """2026-10-28 未登入首頁（Design 定稿 Main.dc.html）用：只公開彙總數字，不含任何個股名稱或價位。
    掃描漏斗（全市場→預篩→通過→初步候選→最終訊號）、最近一次盤前定案（含備援）、加權指數近 20 日開高低收、
    風控設定、下一次排程。多數讀快取；加權日線快取未命中時會向證交所取數。
    2026-12-02 起不回傳績效（使用者要求未登入頁移除規則追蹤結果）。"""
    out = {"ok": True}
    import time as _time
    _t_idx0 = _time.time()
    try:   # 12/20 載入效能：加權日線先在背景開始抓（快取新鮮時直接回），下面讀清單、資料庫的時間一起算進它的等待上限
        from data_fetcher import twse_index_history_web
        twse_index_history_web(2, budget=0.0)
    except Exception:
        pass
    try:
        out["next_scan"] = _core._next_scan_info()
    except Exception:
        out["next_scan"] = None
    try:
        from state_store import store
        # ★ 2026-12-02（Codex 首頁複審）：讀取失敗與「沒有紀錄」分開——讀取失敗回 error，前端保留上一份畫面
        _st, a = store.read_meta("last_scan_audit")
        if _st == "error":
            raise RuntimeError("last_scan_audit 讀取失敗")
        a = a if isinstance(a, dict) else {}
        # ★ 2026-12-02（Codex 首頁審查）：五個階段必須是同一批掃描。前三個取自掃描稽核、後兩個取自掃描紀錄，
        # 以 run_id 對上同一批才一起公開；對不上時候選／正式訊號留空，不拿另一批的數字湊成漏斗。
        _hs, hist = store.read_scan_history(5)
        if _hs == "error":
            raise RuntimeError("scan_history 讀取失敗")   # 沒有稽核時也一樣：讀不到≠沒有紀錄
        rid = a.get("run_id")
        h = next((x for x in hist if rid and x.get("run_id") == rid), None)
        _ok = lambda v: int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0 and float(v).is_integer() else None
        out["scan"] = {"date": a.get("date"), "run_id_matched": bool(h),
                       "batch": _core._scan_batch_kind(a), "data_date": a.get("expected_bar_date"),
                       "universe": _ok(a.get("universe")), "examined": _ok(a.get("examined")), "passed": _ok(a.get("passed")),
                       # ★ 2026-12-07 隱私方案 B（Codex 審查）：候選／正式訊號檔數只給站主，公開摘要不再回傳（前端顯示「—」）
                       # 12/26 S19：withheld 告訴前端「依權限不公開」，和「未定案」「讀取失敗」分開顯示
                       "found": None, "sent": None, "withheld": ["found", "sent"],
                       "duration_min": (h or {}).get("duration_min")} if a else {"none": True}   # none＝確實還沒有掃描紀錄
        # ★ 2026-12-02（Codex 首頁複審第 9 輪）：08:20 這批的綜合定案是否真的完成（consensus_done:場次日）。
        #   綜合計算失敗時掃描仍會寫稽核，前端不能只憑場次名稱就宣稱「已定案、正式訊號 N 檔」。
        #   True＝08:20 這批完成綜合定案；"fallback"＝這批沒完成、改由 08:55 備援定案（正式訊號數看 final 摘要）；
        #   False＝尚未完成；None＝讀取失敗（狀態未確認）
        if a and (out["scan"].get("batch") or {}).get("final"):
            _sd = str(a.get("date") or "")[:10]
            _cs, _cv = store.read_meta(f"consensus_done:{_sd}") if len(_sd) == 10 else ("error", None)
            _md = str((_cv or {}).get("mode") or "") if isinstance(_cv, dict) else ""
            out["scan"]["final_confirmed"] = (None if _cs == "error" else False if _cs == "missing"
                                              else True if _md == "final" else "fallback" if _md.startswith("fallback") else None)
    except Exception as e:
        out["scan"] = {"error": True}; _core.logger.warning(f"public summary scan: {e}")   # 讀取失敗，與「沒有紀錄」分開
    # ★ 2026-12-02（Codex 首頁複審）：08:55 備援定案不寫掃描稽核，漏斗看不到 → 另外公開「最近一次盤前定案」的
    #   場次日、方式（例行／備援）與正式訊號檔數（只有數字，不含個股）。讀不到就是 None，不拿漏斗的數字代替。
    try:
        out["final"] = _core._latest_final_public()
        if isinstance(out["final"], dict):
            out["final"]["sent"] = None    # ★ 2026-12-07 隱私方案 B：正式訊號檔數只給站主
    except Exception as e:
        out["final"] = {"error": True}; _core.logger.warning(f"public summary final: {e}")   # 讀取失敗≠沒有定案
    try:   # 還沒有掃描紀錄時，涵蓋標的改用上市櫃完整清單檔數（已快取）
        from stock_universe import build_full_universe
        out["listed"] = len(build_full_universe() or [])
    except Exception:
        out["listed"] = None
    # ★ 2026-12-02 使用者：未登入頁移除規則追蹤結果 → 公開摘要不再回傳績效（登入後的績效頁不受影響）
    try:
        # 12/20 載入效能：最多等 4 秒（背景繼續抓）；等不到用上一次成功的日線（每點帶自己的日期，另標 index_stale），
        # 什麼都沒有就留空並標 index_pending（前端顯示讀取中／稍後重試，不畫假的走勢）
        import req_budget as _rb
        import data_fetcher as _df
        try:
            _left = max(0.0, _df._INDEX_WEB_WAIT - (_time.time() - _t_idx0))
            _pts, _lg = _df.twse_index_history_web(2, budget=_left)
        except _rb.Pending:
            _pts, _lg = [], None
            out["index_pending"] = True
            _core._no_resp_cache()
        if _lg:
            out["index_stale"] = True
            out["index_fetched_at"] = _lg.get("fetched_at")
            _core._mark_stale()            # 12/22：指數走勢沿用上一份 → X-Data-Stale
        out["index"] = [{"d": d, "o": o, "h": h, "l": l, "c": c} for d, o, h, l, c in _pts][-40:]   # 12/27：未登入頁的可操作 K 線要 20 日均線，給近兩個月
    except Exception as e:
        out["index"] = []; _core.logger.warning(f"public summary index: {e}")
    try:
        # ★ 2026-11-11 LIVE03：改用風控上限的單一事實來源（單筆／未平倉風險上限／組合風險警示門檻各自命名、不混用）。
        import risk_manager as _rm
        out["risk"] = _rm.risk_basis()
        out["risk"].pop("account_balance_twd", None)   # 2026-12-03 隱私稽核：公開端點不得含站主本金
        try:
            from config import EVENT_EXDIV_BLOCK_DAYS as _exd
            out["risk"]["exdiv_block_days"] = int(_exd)      # 公開首頁風控規格表用（系統實際設定）
        except Exception:
            pass
    except Exception:
        out["risk"] = {}
    return jsonify(out)


@_core.app.route("/api/public/research-snapshots")
def api_public_research_snapshots():
    """2026-11-13：研究用官方資料快照清單（只列中繼資料）。內容全為證交所／櫃買中心／集保的公開資料
    （政府資料開放授權），不含任何使用者或訊號資訊。"""
    if not _core._viewer_is_owner():      # 12/24 站主決定：會員與訪客不可匯出／下載資料（只有站主）
        return jsonify({"ok": False, "error": "owner_only"}), 403
    try:
        import research_archive
        lim = max(1, min(int(request.args.get("limit", 500)), 2000))
        rows = research_archive.index(lim)
        if not _core._viewer_is_owner():
            # 2026-12-03 隱私稽核：抓取失敗列與原始錯誤字串屬系統狀態，只給站主；公開清單只列可下載的成功快照
            rows = [{k: v for k, v in r.items() if k != "error"} for r in rows if (r.get("status") or "ok") == "ok"]
        return jsonify({"ok": True, "license": "政府資料開放授權條款；來源：臺灣證券交易所、證券櫃檯買賣中心、臺灣集中保管結算所",
                        "snapshots": rows})
    except Exception as e:
        _core.logger.error(f"api_public_research_snapshots: {e}")
        return jsonify({"ok": False}), 500


@_core.app.route("/api/public/research-snapshots/<int:snap_id>")
def api_public_research_snapshot(snap_id):
    """單一快照的原始內容（與來源抓到的位元組完全相同）。"""
    if not _core._viewer_is_owner():      # 12/24 站主決定：會員與訪客不可匯出／下載資料（只有站主）
        return jsonify({"ok": False, "error": "owner_only"}), 403
    try:
        import research_archive
        body, src = research_archive.content(snap_id)
        if body is None:
            return jsonify({"ok": False, "error": "not_found"}), 404
        mt = "text/csv; charset=utf-8" if src.startswith("tdcc") else "application/json; charset=utf-8"
        return Response(body, mimetype=mt.split(";")[0], headers={"Content-Type": mt})
    except Exception as e:
        _core.logger.error(f"api_public_research_snapshot: {e}")
        return jsonify({"ok": False}), 500


@_core.app.route("/api/public/pulse")
def api_public_pulse():
    """未登入首頁用：只公開加權指數的最近快照與當日走勢（唯讀、讀快取、不打外部來源）。其餘資料都要登入。"""
    try:
        import realtime, time as _t
        from state_store import store
        snap = store.get_meta("intraday_snapshot") or {}
        idx = snap.get("indices") or {}
        last = store.get_meta("index_last") or {}
        today = realtime.now_tpe().strftime("%Y-%m-%d")
        src, snap_time = "intraday_snapshot", snap.get("time")
        name = "TAIEX" if ("TAIEX" in idx or "TAIEX" in last) else next(iter(idx), None) or next(iter(last), None)
        v = idx.get(name) or {}
        lv = last.get(name) if isinstance(last.get(name), dict) else {}
        # 依各自的資料日期挑最新的值（Codex／Claude 審查 12/08）：快照這一輪的值是官方日線備援（stale、沒有日期）
        # 或沒有值，而最後一次成功的指數是今天的 → 用最後一次成功的值；都不是今天就照實標舊資料
        # 依（資料日期、是否即時、成交時間）比新舊，較新的才用（Codex 12/08 第 7 輪：同日 11:00 勝過 10:50、今天勝過昨天）
        _rank = realtime.index_rank
        if lv.get("price") and (not v.get("price") or _rank(lv) > _rank(v)):
            v, src, snap_time = lv, "index_last", None          # 備援時不沿用快照時間
        cur = store.get_meta("index_intraday") or {}
        series = (cur.get("series") or {}).get(name, []) if cur.get("date") == today else []
        # ★ 2026-12-22 OWNER-1222-MIS-OWNER-ONLY：盤中即時資料（MIS 快照、分時）只給站主；訪客與會員只看官方收盤
        # （證交所 MI_5MINS_HIST，照實標資料日期），盤中走勢不給
        _live_ok = _core.intraday_access.allowed()
        if not _live_ok:
            v, src, snap_time, series, name = {}, None, None, [], "TAIEX"
        prev = v.get("prev_close")
        price = v.get("price")
        vdate = v.get("date") or v.get("data_date")   # 日線備援只帶 data_date：照實回傳資料日期（Claude 審查第 9 輪）
        # ★ 2026-10-28：收盤後以證交所官方當日收盤為準（盤中快照可能停在最後一次輪詢，例如 10:30），
        # 避免側欄／首頁顯示的加權指數與總覽 K 線的官方收盤不一致。
        kept = False
        price_type = "snapshot"                                   # 盤中或備援快照；官方收盤取到才改 official_close
        if (not realtime.market_open() or not _live_ok) and name == "TAIEX":
            try:
                # 12/20 載入效能：最多等 4 秒；等不到就維持上面的快照值（它自己的日期與 stale 照實回傳）
                import req_budget as _rb
                from data_fetcher import twse_index_history_web
                try:
                    got = twse_index_history_web(1)
                except Exception as e:       # 還在抓（Pending）或這次抓失敗：都改用存下的那份
                    if not isinstance(e, _rb.Pending):
                        _core.logger.warning(f"首頁加權收盤這次沒有取得：{type(e).__name__}")
                    got = ()
                import last_good             # 12/31：重啟後官方檔還沒抓到時，用上次存下的官方收盤（日期照實、stale）
                pts, kept = last_good.index_close((got[0] if got else None) or [], len(got) > 1 and bool(got[1]))
                # 比較基準含日線備援的資料日期（data_date）：昨天的官方收盤不可蓋掉今天的值（Codex 12/08 第 8 輪）
                if pts and pts[-1][0] >= (vdate or v.get("data_date") or ""):
                    vdate, price = pts[-1][0], pts[-1][4]
                    prev = pts[-2][4] if len(pts) > 1 else prev
                    price_type, src, snap_time = "official_close", "twse_MI_5MINS_HIST", None
            except Exception:
                pass
        chg = round(price - prev, 2) if price is not None and prev else None
        pct = round(chg / prev * 100, 2) if chg is not None and prev else None
        from data_fetcher import get_market_session
        sess = get_market_session()
        # 12/22：訪客版 v 為空、只有官方收盤（price_type=official_close）時也算有資料，否則首頁會略過整個指數
        return jsonify({"ok": bool(v) or (price_type == "official_close" and price is not None), "name": name, "price": price, "prev": prev, "chg": chg, "pct": pct,
                        "date": vdate, "price_type": price_type, "source": src,
                        # 不是今天的即時值（官方日線備援、或最後成功值是前幾天的）：照實標示，畫面不可當成今天盤中
                        # 同日但成交時間落後 10 分鐘以上的盤中值也不算即時（Codex 12/08 第 12 輪）
                        "stale": (kept and price_type == "official_close") or price_type == "snapshot" and bool(v) and (bool(v.get("stale")) or (vdate or "") != today
                                                                         or not realtime.index_fresh(v)),
                        "feed": v.get("source") if price_type == "snapshot" else None,
                        "as_of": (v.get("time") or snap_time) if price_type == "snapshot" else None,
                        # 今日分時改每分鐘一點後（全天約 271 點），平均抽 80 點、保留首尾，仍涵蓋全天（不是只剩最後 80 分鐘；
                        # 合併審查 12/08）；回傳維持 [時間, 點位]
                        "series": [p[:2] for p in (series if len(series) <= 80 else
                                                   [series[round(i * (len(series) - 1) / 79)] for i in range(80)])],
                        "market_open": realtime.market_open(),
                        **({} if _live_ok else {"live_restricted": True, "link": _core.intraday_access.MIS_PAGE}),
                        "session": sess.get("session"), "session_zh": sess.get("session_zh")})
    except Exception:
        return jsonify({"ok": False})
