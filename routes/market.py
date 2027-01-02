"""市場行情與盤中端點（/api/market*、/api/intraday/*、/api/quote*、/api/taifex、/api/calendar、/api/screener 等）——2026-12-20 全面稽核「拆分大檔」自 app.py 搬出（行為不變）。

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

__all__ = ['api_calendar_ics', 'api_market_price_ranks', 'api_market_chip_ranks', 'api_market_trade_limits', 'api_market_breadth_trend', 'api_etf', 'api_macro', 'api_macro_history', 'api_world', 'api_econ_calendar', 'api_calendar_feed', 'api_calendar_history', 'api_market', 'api_index_history', 'api_market_turnover', 'api_universe', 'api_market_breadth', 'api_market_index_contrib', 'api_market_sectors', 'api_market_rankings', 'api_market_inst_rank', 'api_market_inst_flow', 'api_market_inst_flow_sectors', 'api_market_inst_streak', 'api_quotes_live', 'api_quote', 'api_intraday_overview', 'api_intraday_series', 'api_intraday_kline', 'api_taifex', 'api_market_extras', 'api_quote_status', 'api_analysis_foreign_flow', 'api_calendar', 'api_screener', 'api_market_daily']


@_core.app.route("/api/world")
def api_world():
    """首頁全球市場看板（指數期貨／全球指數／商品／外匯／債券）。讀快取，由排程預熱。"""
    import req_budget as _rb
    if not _core.research_access.allowed():       # ★ 2026-12-26 OWNER-1226-DATA-SCOPE：國際行情來源只供站主研究
        return jsonify(_core.research_access.restricted_payload())
    try:
        from data_fetcher import fetch_world_board_web
        d = fetch_world_board_web()
        if d.get("stale"):
            _core._mark_stale()   # 舊整板（標 stale）不進回應快取、加 X-Data-Stale（12/22），背景抓好後下一次請求就拿新的
        return jsonify(d)
    except _rb.Pending:
        return _core._pending_response("國際行情")
    except Exception as e:
        _core.logger.warning(f"api_world: {e}")
        return jsonify({"error": str(e)}), 500


@_core.app.route("/api/econ-calendar")
def api_econ_calendar():
    """首頁美國財經日曆（FMP＋FRED，兩者結合）。讀快取，由排程預熱；未設金鑰回 status=no_source。
    12/27：最多等 4 秒（背景繼續抓）；等不到用上一次成功的內容並標 stale，沒有就回 503 load_pending。"""
    import req_budget as _rb
    try:
        import econ_calendar
        d, lg = _core._bounded_payload("econ-calendar", econ_calendar.fetch_economic_calendar, 4.0, fresh_ttl=0,
                                       stale_max=18 * 3600,        # 1/2：半天沒人看也還有上一份可先給（原本 6 小時，第一位會看到讀不到）
                                       ok=lambda v: v.get("status") == "ok")
        return jsonify({**d, **lg} if lg else d)
    except _rb.Pending:
        return _core._pending_response("財經日曆")
    except Exception as e:
        _core.logger.warning(f"api_econ_calendar: {e}")
        return jsonify({"error": str(e)}), 500


@_core.app.route("/api/market")
def api_market():
    try:
        # ★ 2026-12-03：與 /api/state 同一套顯示保護；12/16 改走同一套 SWR＋20 秒上限（不讓頁面同步冷抓）
        return jsonify(_core._market_for_display(_core._overview_for_state()))
    except Exception as e: return jsonify({"error": str(e)}), 500


@_core.app.route("/api/index/history")
@_core._shared_cache(120)     # 2026-12-04：每日收盤序列；同時進來的請求只算一次（實測兩個並行請求各 8 秒）
def api_index_history():
    """★ 新增：2026-10-23——總覽頁「加權指數走勢」面積圖。只用 TWSE 官方加權指數
    每日收盤（MI_5MINS_HIST），不估算、不補值；抓不到就回 ok=false 讓前端顯示原因。"""
    try:
        months = int(request.args.get("months", 12) or 12)
    except (TypeError, ValueError):
        months = 12
    from data_fetcher import index_months_bucket
    months = index_months_bucket(months)       # ★ 2026-12-03：只允許固定幾種月數
    import req_budget as _rb
    import time as _t
    try:
        from data_fetcher import twse_index_history_web, twse_market_stats_web, _INDEX_WEB_WAIT
        # 12/20 載入效能：最多等 4 秒（背景繼續抓）；等不到用上一次成功的日線（stale＋取得時間；每點帶自己的日期）。
        # 成交金額先在背景開抓、和日線同時進行，兩段等待不相加
        _t0 = _t.time()
        try:
            twse_market_stats_web(2, budget=0.0)
        except Exception:
            pass
        try:
            pts, lg = twse_index_history_web(months)
        except _rb.Pending:
            _core._no_resp_cache()
            return jsonify({"ok": False, "load_failed": True, "pending": True, "months": max(1, min(months, 24)),
                            "error": "加權指數日線向證交所讀取中，請稍後重試", "series": []})
        try:
            st, _ = twse_market_stats_web(2, budget=max(0.0, _INDEX_WEB_WAIT - (_t.time() - _t0)))
            val = {k: v["value"] for k, v in (st or {}).items()}   # 成交金額（元），只補近兩個月，其餘留 None
        except Exception:
            val = {}
        import data_fetcher as _df
        _mm = _df._index_missing_months(pts, max(1, min(months, 24))) if pts else []   # 由同一份序列算，不會配錯
        if lg:
            _core._mark_stale()            # 12/22：沿用上一份 → X-Data-Stale，不進回應快取
        return jsonify({"ok": bool(pts), "months": max(1, min(months, 24)),
                        **({"stale": True, "fetched_at": lg.get("fetched_at")} if lg else {}),
                        "missing_months": [f"{m[:4]}-{m[4:]}" for m in _mm],     # 官方暫時查不到的月份（前端斷線並註明）
                        "source": "臺灣證券交易所（加權指數每日開高低收、市場成交金額）",
                        "series": [{"d": d, "o": o, "h": h, "l": l, "c": c, "v": val.get(d)} for d, o, h, l, c in pts]})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e), "series": []}), 500


@_core.app.route("/api/market/daily")
@_core._shared_cache(60)
def api_market_daily():
    """2026-12-28 新版總覽：加權指數一年收盤、成交金額、漲跌家數、類股、三大法人、外資台指期一次給完（全部官方盤後，見 ui_data.py）。"""
    import req_budget as _rb
    try:
        import ui_data
        out, full = ui_data.market_daily(_core._inst_flow_mark_partial, _core._inst_streak)
        if out.get("stale"):
            _core._mark_stale()
        elif not full:
            _core._no_resp_cache()        # 有區塊這次沒讀到：下一個請求再試，不沿用缺一塊的結果
        return jsonify(out)
    except _rb.Pending:
        return _core._pending_response("盤後資料")
    except Exception as e:
        _core.logger.warning(f"api_market_daily: {type(e).__name__}: {str(e)[:120]}")
        return _core._pending_response("盤後資料")      # 1/2：來源讀不到是暫時的，回 503（可重試），不算程式錯誤


@_core.app.route("/api/market/turnover")
@_core._shared_cache(120)     # 2026-12-04：每日成交統計；同時進來的請求只算一次
def api_market_turnover():
    """2026-10-28 市場總覽／市場環境（Design 定稿）：上市每日成交金額、股數、筆數（TWSE FMTQIK），近兩個月，舊到新。"""
    import req_budget as _rb
    try:
        from data_fetcher import twse_market_stats_web
        # 12/20 載入效能：最多等 4 秒（背景繼續抓）；等不到用上一次成功的資料（每列帶自己的交易日，另標 stale）
        try:
            st, lg = twse_market_stats_web(2)
        except _rb.Pending:
            _core._no_resp_cache()
            return jsonify({"ok": False, "load_failed": True, "pending": True, "days": [],
                            "error": "成交統計向證交所讀取中，請稍後重試"})
        if lg:
            _core._mark_stale()            # 12/22：沿用上一份 → X-Data-Stale，不進回應快取
        return jsonify({"ok": bool(st), "source": "臺灣證券交易所 FMTQIK（上市）", "cmp": _core._turnover_cmp(st),
                        **({"stale": True, "fetched_at": lg.get("fetched_at")} if lg else {}),
                        "days": [{"d": k, **st[k]} for k in sorted(st)]})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e), "days": []}), 500


@_core.app.route("/api/universe")
def api_universe():
    import req_budget
    try:
        from stock_universe import build_universe, get_sector_count
        universe = build_universe()
        return jsonify({"count": len(universe), "sectors": get_sector_count()})
    except req_budget.Pending:                    # 12/28：股票清單還在讀 → 讀取中，不是程式錯誤
        return _core._pending_response("股票名單")
    except Exception as e: return jsonify({"error": str(e)}), 500


@_core.app.route("/api/market/breadth")
@_core._shared_cache(30)
def api_market_breadth():
    """使用者要求「市場總覽頁」，這裡是漲跌家數/漲跌停家數，資料來自
    stock_universe.get_market_breadth()（用 build_full_universe() 既有快取
    算，不額外打 API，涵蓋全部上市＋上櫃股票，不受掃描池200張門檻限制——見
    該函式 2026-09-29 修正說明）。附上 data_sources 讓使用者能核對資料來源
    與更新時間（使用者要求要能明確看到資料來源正確性）。"""
    import req_budget
    try:
        from stock_universe import get_market_breadth, get_universe_data_meta
        result = get_market_breadth()
        result["data_sources"] = get_universe_data_meta()
        result["cmp"] = _core._breadth_cmp(result)
        try:
            result["pool"] = _core._scan_pool_breadth()
        except Exception as e:
            _core.logger.warning(f"_scan_pool_breadth: {e}")
        return jsonify(result)
    except req_budget.Pending:                    # 12/28：股票清單還在讀 → 讀取中，不是程式錯誤
        return _core._pending_response("漲跌家數")
    except Exception as e: return jsonify({"error": str(e)}), 500


@_core.app.route("/api/market/index-contrib")
def api_market_index_contrib():
    """權值股監控：上市個股對加權指數的貢獻點數（2026-12-06 站主要求）。
    全部用證交所官方資料計算，逐筆檢核並與官方指數漲跌點數對帳；見 index_contrib.py 的說明。
    不加 _shared_cache：模組內已有快取且請求端不阻塞（_shared_cache 的同鍵鎖會讓過期時的第一個請求卡住其他請求）。"""
    try:
        import index_contrib
        d = index_contrib.get()
        # 12/08 稽核：「計算中」改回 202。原本回 503，protect 會把 5xx 內容整段換成固定訊息，
        # computing 旗標被吃掉，前端只顯示「伺服器暫時無法處理」、也不會提示稍後自動重試；日誌每次冷啟動都記一筆 5xx。
        if not d.get("ok") and d.get("computing"):
            return jsonify(d), 202
        return jsonify(d), (200 if d.get("ok") else 503)
    except Exception as e:
        _core.logger.warning(f"api_market_index_contrib: {e}")
        return jsonify({"ok": False, "error": "暫時無法計算"}), 503


@_core.app.route("/api/market/sectors")
def api_market_sectors():
    """產業當日漲跌排行，同樣用 build_full_universe() 既有快取算，見
    stock_universe.get_sector_performance()。"""
    import req_budget
    try:
        from stock_universe import get_sector_performance, get_universe_data_meta
        return jsonify({"sectors": get_sector_performance(), "data_sources": get_universe_data_meta()})
    except req_budget.Pending:                    # 12/28：股票清單還在讀 → 讀取中，不是程式錯誤
        return _core._pending_response("類股表現")
    except Exception as e: return jsonify({"error": str(e)}), 500


@_core.app.route("/api/market/rankings")
@_core._shared_cache(30)
def api_market_rankings():
    """排行榜（漲幅／跌幅／成交金額／成交量，上市＋上櫃分開）＋產業熱度（每產業平均漲跌、領漲股、成交金額占比）。
    全部由 build_full_universe() 既有快取算出，不額外打外部 API。"""
    import req_budget
    try:
        from stock_universe import build_live_universe, get_universe_data_meta, dominant_quote_key, quote_phase
        uni0 = [s for s in build_live_universe(include_backup=True) if s.get("close") and not s.get("no_trade_today") and not s.get("no_trade_date")
                and not s.get("price_is_ref")]   # 參考價（昨收）不上今天的榜
        out = {}
        # 2026-12-02（第三方審查／Codex 根因 2）：每個市場只用「多數股票所在的那個交易日」，
        # 不再把 12/01 的上市與 12/02 的上櫃混在一起、再貼一個全市場最大日期當標題
        # 2026-12-03（Codex #285 第 3 輪）：同一天也要同一個行情階段（盤中快照／收盤），不混排
        mk_key = {mk: dominant_quote_key([s for s in uni0 if s.get("market") == mk]) for mk in ("TSE", "OTC")}
        mk_date = {mk: (mk_key[mk] or (None,))[0] for mk in mk_key}
        mk_phase = {mk: (mk_key[mk] or (None, None))[1] for mk in mk_key}
        uni = [s for s in uni0 if mk_key.get(s.get("market"))
               and (s.get("quote_date"), quote_phase(s)) == mk_key[s.get("market")]]
        for mk in ("TSE", "OTC"):
            L = [s for s in uni if s.get("market") == mk]
            liquid = [s for s in L if (s.get("volume_lots") or 0) >= 500 and s.get("change_pct") is not None and not s.get("is_etf")]
            val = lambda s: _core._rk_value(s)[0]
            out[mk] = {
                "gain": [_core._rk_row(s) for s in sorted(liquid, key=lambda s: -s["change_pct"])[:20]],
                "loss": [_core._rk_row(s) for s in sorted(liquid, key=lambda s: s["change_pct"])[:20]],
                # 成交量未知或為 0 的列不上成交值／成交量榜（Codex 第 3 輪）
                "value": [_core._rk_row(s) for s in sorted([x for x in L if (x.get("volume_lots") or 0) > 0], key=lambda s: -val(s))[:20]],
                "volume": [_core._rk_row(s) for s in sorted([x for x in L if (x.get("volume_lots") or 0) > 0], key=lambda s: -(s.get("volume_lots") or 0))[:20]],
                "n": len(L), "date": mk_date.get(mk), "phase": mk_phase.get(mk),
                "excluded": sum(1 for s in uni0 if s.get("market") == mk) - len(L),   # 因日期或行情階段不同而未列入的檔數
                "live_time": max((s.get("live_time") or "" for s in L), default="") or None if mk_phase.get(mk) == "intraday" else None,
            }
        extra = _core._rank_extra()       # 12/27：第三欄可選的法人買賣超、本益比；以及爆量榜
        for mk in ("TSE", "OTC"):
            L = [s for s in uni if s.get("market") == mk]
            out[mk]["surge"], out[mk]["surge_info"] = _core._rank_surge(L, mk_date.get(mk), mk_phase.get(mk))
            for k in ("gain", "loss", "value", "volume", "surge"):
                for r in out[mk][k] or []:
                    r.update(_core._rank_extra_of(extra, r["code"], mk))
        heat, sectors, vol_unknown = _core._rk_sector_tables(uni)
        # 兩邊日期或階段不明、或不一致，都不算同一份資料
        # 行情階段不明（舊快取 13:33～14:00 寫入）時，即使兩邊同為「不明」也不算同一份（可能一邊盤中、一邊收盤；
        # Codex 最終交叉檢查 2026-12-03）
        same = (bool(mk_key.get("TSE")) and mk_key.get("TSE") == mk_key.get("OTC")
                and mk_phase.get("TSE") in ("intraday", "close"))
        if not same:
            heat, sectors = [], []   # 產業熱度、類股表現跨上市櫃計算；兩市場日期或行情階段不同時不混算
        # 2026-12-03：兩市場日期不同時，原本類股相關區塊整片空白；改為另外提供「各市場自己」的類股表（同一市場
        # 內日期與階段一致），畫面標明「僅上市／僅上櫃」與各自日期，不跨日混算
        by_mk = {}
        for mk in ("TSE", "OTC"):
            Lm = [x for x in uni if x.get("market") == mk]
            if Lm and mk_phase.get(mk) in ("intraday", "close"):
                h_m, s_m, vu_m = _core._rk_sector_tables(Lm)
                by_mk[mk] = {"date": mk_date.get(mk), "phase": mk_phase.get(mk), "heat": h_m, "sectors": s_m,
                             "share_vol_unknown": vu_m}
        try:                                     # 12/27 上市官方類股指數：只讀已存的內容
            import sector_index
            official_index = sector_index.payload()
        except Exception as e:
            _core.logger.warning(f"sector_index: {type(e).__name__}")
            official_index = None
        return jsonify({"official_index": official_index,
                        "date": mk_date.get("TSE") if same else None, "phase": mk_phase.get("TSE") if same else None,
                        "dates": mk_date, "phases": mk_phase, "dates_mismatch": not same,
                        "markets": out, "heat": heat, "sectors": sectors, "share_vol_unknown": vol_unknown if same else None,
                        "sectors_by_market": by_mk, "extra_dates": extra["dates"], "surge_rule": _core.SURGE_RULE,
                        "data_sources": get_universe_data_meta()})
    except req_budget.Pending:                    # 12/28：股票清單還在讀 → 讀取中，不是程式錯誤
        return _core._pending_response("排行榜")
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@_core.app.route("/api/market/price-ranks")
def api_market_price_ranks():
    """多日漲跌幅、創 60 日新高新低、量比的前 20 名（官方收盤，排程算好存起來，這裡只讀）。"""
    import price_ranks
    kind, mk, sec = request.args.get("kind") or "", request.args.get("market") or "ALL", (request.args.get("sector") or "")[:20]
    if kind not in price_ranks.KINDS or mk not in ("ALL", "TSE", "OTC"):
        return jsonify({"error": "參數不對"}), 400
    try:
        return jsonify(price_ranks.ranking(kind, mk, sec))
    except Exception as e:
        _core.logger.warning(f"price-ranks: {type(e).__name__}")
        return jsonify({"error": "排行暫時無法讀取", "load_failed": True}), 503


@_core.app.route("/api/market/trade-limits")
def api_market_trade_limits():
    """交易限制清單：處置、注意、變更交易、暫停交易、停資停券（證交所、櫃買中心官方名單；和自選股警示同一份）。"""
    import market_extras
    import trade_limits
    from freshness import now_tpe
    try:
        f, st = market_extras.get_flags_web()
        if st["state"] in ("pending", "unavailable"):
            return _core._pending_response("交易限制名單")
        if st["state"] == "stale":
            _core._mark_stale()
        return jsonify({"date": st["date"], "stale": st["state"] == "stale", "groups": trade_limits.view(f, now_tpe().strftime("%Y-%m-%d"))})
    except Exception as e:
        _core.logger.warning(f"trade-limits: {type(e).__name__}: {str(e)[:120]}")
        return jsonify({"error": "交易限制名單暫時無法讀取", "load_failed": True}), 503


@_core.app.route("/api/market/chip-ranks")
def api_market_chip_ranks():
    """法人買賣超占成交量、融資增減、千張大戶每週增減的前 20 名（官方資料，排程算好存起來，這裡只讀）。"""
    import chip_ranks
    kind, mk, sec = request.args.get("kind") or "", request.args.get("market") or "ALL", (request.args.get("sector") or "")[:20]
    if kind not in chip_ranks.KINDS or mk not in ("ALL", "TSE", "OTC"):
        return jsonify({"error": "參數不對"}), 400
    try:
        return jsonify(chip_ranks.ranking(kind, mk, sec))
    except Exception as e:
        _core.logger.warning(f"chip-ranks: {type(e).__name__}")
        return jsonify({"error": "排行暫時無法讀取", "load_failed": True}), 503


@_core.app.route("/api/market/breadth-trend")
def api_market_breadth_trend():
    """上市每天站上 20／60 日均線、創 60 日新高新低的家數（官方收盤，只讀存檔）。"""
    import price_ranks
    try:
        return jsonify(price_ranks.trend("TSE"))
    except Exception as e:
        _core.logger.warning(f"breadth-trend: {type(e).__name__}")
        return jsonify({"error": "市場廣度暫時無法讀取", "load_failed": True}), 503


@_core.app.route("/api/market/inst-rank")
def api_market_inst_rank():
    """三大法人買賣超排行（上市：T86；上櫃：櫃買中心存檔，放在 otc）。資料量大，與主排行分開載入。
    12/06 UI5：①加自營商、三大法人合計榜；②買超榜只列淨買（>0）、賣超榜只列淨賣（<0）；③端點自己的 60 秒快取
    （鍵是「這一份法人資料」本身，不吃查詢參數；只存成功結果；同時進來只算一次）；④資料日與來源取自這一份法人資料，
    備援來源照實標示；⑤法人資料讀不到回 503＋load_failed，不回空榜；錯誤訊息不回傳內部例外內容。"""
    import req_budget
    import time as _t
    try:
        nd = int(request.args.get("days") or 1)
    except ValueError:
        nd = 1
    if nd in _core.INST_CUM_DAYS:                # 12/27：多日累計（其他值一律當單日）
        key = (nd, _core.intraday_access.role_tag(), _core.research_access.allowed())          # 價格欄是否含盤中值依看的人不同
        with _core._INST_RANK_LOCK:
            hit = _core._INST_CUM_CACHE.get(key)
            if hit and _t.time() < hit[0]:
                return jsonify(hit[1])
            try:
                resp = _core._inst_cum_compute(nd)
            except Exception as e:
                _core.logger.warning(f"api_market_inst_rank days={nd}: {type(e).__name__}")
                resp = {"load_failed": True}
            if resp.get("load_failed"):
                return jsonify({"error": "法人排行暫時無法取得", "load_failed": True}), 503
            resp["otc"] = _core._inst_otc_rank(nd)
            _core._INST_CUM_CACHE[key] = (_t.time() + 60, resp)
            return jsonify(resp)
    try:
        from data_fetcher import fetch_institutional_flow_info_web
        # 12/06 fetch5：資料與它的資料日／來源／stale 出自同一個快取項目一起回傳（不另外查最近一次抓取狀態）
        # 12/20 載入效能：最多等 5 秒（背景繼續抓），等不到先回已存的資料（標原資料日期與 stale），沒有就 503
        flow, info = fetch_institutional_flow_info_web()
        flow, info = flow or {}, dict(info or {})
    except Exception as e:
        _core.logger.warning(f"api_market_inst_rank: {e}")
        flow = {}
    if not flow:
        return jsonify({"error": "法人資料暫時無法讀取", "load_failed": True}), 503
    if info.get("source") == "finmind" and not _core.research_access.allowed():      # 12/27：轉載備援只供站主，會員等官方資料
        _core.protect.skip_shared_cache()
        return jsonify({"error": "官方法人資料暫時無法讀取", "load_failed": True}), 503
    c = _core._INST_RANK_CACHE
    mk = (info.get("date"), info.get("source"), bool(info.get("stale")),     # 同一份資料、同一組標示才算命中（UI5 合併審查 12/06）
          _core.intraday_access.role_tag())          # 12/22：價格欄是否含盤中即時值依看的人不同，分開存
    if c["v"] is not None and c["k"] is flow and c.get("m") == mk and _t.time() - c["t"] < 60:
        return jsonify(c["v"])
    with _core._INST_RANK_LOCK:
        if c["v"] is not None and c["k"] is flow and c.get("m") == mk and _t.time() - c["t"] < 60:
            return jsonify(c["v"])
        try:
            resp = _core._inst_rank_compute(flow, info)
        except req_budget.Pending:                    # 12/28：股票清單還在讀 → 讀取中，不是程式錯誤
            return _core._pending_response("三大法人排行")
        except Exception as e:
            _core.logger.warning(f"api_market_inst_rank: {e}")
            return jsonify({"error": "法人排行暫時無法取得", "load_failed": True}), 503
        resp["otc"] = _core._inst_otc_rank()                    # 12/29：上櫃另附一份（自己的資料日），前端日期相同才合併排名
        if resp.pop("_meta_ok", False):            # 這一份資料帶著日期與來源才快取；缺日期（不應發生）只回這一次
            c.update(v=resp, t=_t.time(), k=flow, m=mk)  # 留著這一份的參照（以物件本身比對，不用 id）與標示
        else:
            _core.protect.skip_shared_cache()            # 保護層的共用快取也不留（UI5 第 2 輪審查 12/06）
        return jsonify(resp)


def _inst_flow_headline(days):
    return {k: {"d1": days[0][k] if days else None, "sum5": _core._inst_window_sum(days, 5, k), "sum20": _core._inst_window_sum(days, 20, k)}
            for k in ("foreign", "trust", "dealer", "total")}


def _inst_flow_view(resp):
    """依看的人整理：FinMind 轉載補的日子只給站主，會員那天留空等官方資料（和總覽、法人排行同一規則，12/27）；
    來源讀不到時不當成官方資料給會員。"""
    if _core.research_access.allowed():
        return jsonify(resp)
    if not resp.get("source_ok"):
        _core.protect.skip_shared_cache()
        return jsonify({"error": "官方法人資料暫時無法讀取", "load_failed": True}), 503
    if (resp.get("foreign_amount") or {}).get("relay"):
        resp = dict(resp, foreign_amount=None)
    if not any(d.get("relay") for d in resp["days"]):
        return jsonify(resp)
    days = [dict(d, foreign=None, trust=None, dealer=None, total=None) if d.get("relay") else d for d in resp["days"]]
    return jsonify(dict(resp, days=days, headline=_inst_flow_headline(days)))


@_core.app.route("/api/market/inst-flow")
def api_market_inst_flow():
    """全體法人資金流向（像股市同學會）：全市場（上市）三大法人逐日淨買賣超加總。
    資料來源為我們每日累積的 T86 全市場逐股明細，於此依交易日加總，單位為「張」，
    不另外推估金額（避免與價格換算產生的誤差）。另附最新一日 BFI82U 官方外資
    買賣『金額』作為對照（金額與張數本就是兩種口徑，分開標示、不混用）。"""
    import time as _t
    _c = _core._INST_FLOW_CACHE
    if _c["v"] is not None and _t.time() - _c["t"] < 300:
        return _inst_flow_view(_c["v"])
    with _c["lock"]:
        if _c["v"] is not None and _t.time() - _c["t"] < 300:
            return _inst_flow_view(_c["v"])
        try:
            from state_store import store
            days = _core._inst_flow_mark_partial(store.get_market_inst_flow(limit=60))   # 新到舊
            st, src = store.read_metas(["inst_partial"] + [f"inst_source:{d['date']}" for d in days])       # 哪幾天不齊、哪幾天是 FinMind 轉載補的
            if st == "ok":
                part = src.get("inst_partial") or {}
                days = [dict(d, foreign=None, trust=None, dealer=None, total=None, partial=True) if d["date"] in part else d for d in days]
                days = [dict(d, relay=True) if (src.get(f"inst_source:{d['date']}") or {}).get("source") == "finmind" else d for d in days]
            # 2026-12-03（第三方複測 M1）：累積不足 n 個交易日、或中間缺一天時，「n 日合計」留空，
            # 不把 2 天的加總標成 5 日；沒有資料時單日也留空，不寫成 0 張（與研究頁同一規則）
            headline = _inst_flow_headline(days)
            # 官方 BFI82U 三大法人買賣金額（最新一日，金額口徑；與上方張數並列顯示，供規模對照）
            foreign_amt = None
            _ft_pending = False
            try:
                # 12/20 載入效能：最多等 3 秒（背景繼續抓）；等不到用最近一次成功的那份（帶它自己的日期）或留空
                from data_fetcher import fetch_foreign_total_flow_web
                ft = fetch_foreign_total_flow_web() or {}
                _ft_pending = bool(ft.get("_pending"))
                if ft.get("net_buy_twd") is not None:
                    foreign_amt = {"date": ft.get("date"), "net_buy_twd": ft.get("net_buy_twd"),
                                   "amounts": ft.get("amounts")}   # {foreign,trust,dealer,total} 元，官方非估算
                    if ft.get("stale"):
                        foreign_amt["stale"] = True
                    if ft.get("source") == "finmind":
                        foreign_amt["relay"] = True
            except Exception:
                pass
            resp = {"days": days, "headline": headline, "latest_date": days[0]["date"] if days else None,
                    "n_days": len(days), "foreign_amount": foreign_amt, "source_ok": st == "ok",
                    "source": "證交所 T86 全市場（上市）三大法人買賣超，依交易日加總（單位：張）。自營商含外資自營商（＝合計−外資−投信）"}
            try:                                             # 12/29：上櫃另列（櫃買中心存檔），不和上市相加；讀不到標 failed
                import market_history
                od = market_history.otc_inst_flow(20)
                resp["otc"] = {"days": od, "headline": {k: {"sum5": _core._inst_window_sum(od, 5, k)} for k in ("foreign", "trust")}}
            except Exception as e:
                _core.logger.warning(f"inst-flow otc: {type(e).__name__}")
                resp["otc"] = {"failed": True}
            # 外資金額還在背景抓：只快取 30 秒（不讓留空的對照欄位沿用 5 分鐘）
            _c["v"] = resp; _c["t"] = _t.time() - (270 if _ft_pending or st != "ok" else 0)
            return _inst_flow_view(resp)
        except Exception as e:
            return jsonify({"error": str(e)}), 500


@_core.app.route("/api/market/inst-flow-sectors")
def api_market_inst_flow_sectors():
    """類股法人買賣超：已存檔的逐股三大法人買賣超，近 days 個交易日（1、5、20）依官方產業別加總（單位：張）。
    market=TSE 用證交所 T86 存檔，OTC 用櫃買中心存檔，兩個市場各看各的、不相加。自營商口徑見 inst_dealer。
    查無分類、ETF、少於 3 檔的產業不列。加總在資料庫做，不把逐日明細讀進記憶體。"""
    import req_budget
    import time as _t
    try:
        days = int(request.args.get("days", 5))
    except ValueError:
        days = 5
    days = days if days in (1, 5, 20) else 5
    otc = (request.args.get("market") or "").upper() == "OTC"
    own = _core.research_access.allowed()                 # 會員與站主看到的日子可能不同：分開存
    mk, key = ("上櫃" if otc else "上市"), ("OTC" if otc else "TSE", days, own)
    _c = _core._INST_SECTOR_CACHE
    hit = _c["m"].get(key)
    if hit and _t.time() - hit[0] < 300:
        return jsonify(hit[1])
    with _c["lock"]:
        hit = _c["m"].get(key)
        if hit and _t.time() - hit[0] < 300:
            return jsonify(hit[1])
        try:
            from state_store import store
            from stock_universe import build_full_universe
            if otc:
                import market_history as mh
                dates = mh.otc_inst_dates(days)
            else:
                dates = store.get_inst_dates(limit=days)      # 新到舊
                if dates and not own:                          # 轉載來源補上的日子不給會員；畫面會寫出缺哪一天
                    import ui_data
                    ok = ui_data._allowed_days(dates)
                    dates = [d for d in dates if d in ok]
            if not dates:
                # 12/06 UI5：資料庫讀取失敗時 get_inst_dates 也回空，分不出來，所以不快取、文字不說死
                _core.protect.skip_shared_cache()     # 共用快取也不留：資料庫恢復後下一個請求就讀得到（p2sec 合併審查 MEDIUM）
                return jsonify({"days": days, "market": key[0], "dates": [], "latest_date": None, "unit": "張", "sectors": [],
                                "note": f"尚未累積足夠的{mk}三大法人資料，或資料暫時無法讀取"})
            rows = mh.otc_inst_sums(dates) if otc else store.get_inst_sums(dates)     # 只加總列出的這幾天
            if not rows:        # 有日期卻讀不到明細＝讀取失敗，不回空榜
                return jsonify({"error": "法人板塊資料暫時無法讀取", "load_failed": True}), 503
            srcs, part = {}, {}
            if not otc:
                for d in dates:     # 各日入庫來源（證交所 T86／FinMind 備援）；沒記錄的不猜
                    try:
                        srcs[d] = (store.get_meta(f"inst_source:{d}", None) or {}).get("source")
                    except Exception:
                        srcs[d] = None
                part = store.get_meta("inst_partial", None) or {}      # 官方當天只給到一部分股票的日子：照加，但要標出來
            sect = {s["code"]: s.get("sector") for s in build_full_universe() if not s.get("is_etf")}
            agg = {}
            for r in rows:
                sec = sect.get(r["code"])
                if not sec or sec in ("其他", "ETF"):
                    continue
                a = agg.setdefault(sec, {"foreign": 0, "trust": 0, "dealer": 0, "total": 0, "n": 0})
                for k, f in (("foreign", "f"), ("trust", "t"), ("dealer", "d"), ("total", "a")):
                    a[k] += int(r[f] or 0)
                a["n"] += 1
            sectors = [{"sector": sec, **v} for sec, v in agg.items() if v["n"] >= 3]      # 樣本太少不畫，避免誤導
            sectors.sort(key=lambda x: x["foreign"], reverse=True)
            resp = {"days": days, "market": key[0], "dates": dates, "latest_date": dates[0], "unit": "張",
                    "n_sectors": len(sectors), "sectors": sectors, "sources": srcs, "partial": [d for d in dates if d in part],
                    "source": ("櫃買中心三大法人買賣超日報" if otc else "證交所 T86 三大法人買賣超") + f"（{mk}），依官方產業別加總（單位：張）。"}
            _c["m"][key] = (_t.time(), resp)
            return jsonify(resp)
        except req_budget.Pending:                    # 12/28：股票清單還在讀 → 讀取中，不是程式錯誤
            return _core._pending_response("類股法人買賣超")
        except Exception as e:
            _core.logger.warning(f"api_market_inst_flow_sectors: {type(e).__name__}")
            return jsonify({"error": "法人板塊資料暫時無法取得", "load_failed": True}), 500


@_core.app.route("/api/market/inst-streak")
def api_market_inst_streak():
    """外資／投信連續買超、賣超排行（依累積的多日資料計算，不含 ETF；上櫃放在 otc）。"""
    import time as _t
    _c, own = _core._INST_STREAK_CACHE, _core.research_access.allowed()      # 會員與站主看到的日子可能不同：分開存
    def hit():                                           # 一次取出同一份（時間與內容綁在一起），同時有人更新也不會拿到另一種身分的內容
        x = (_c["v"] or {}).get(own)
        return x[1] if x and _t.time() - x[0] < 120 else None
    if got := hit():
        return jsonify(got)
    with _c["lock"]:
        if got := hit():
            return jsonify(got)
        import req_budget
        try:
            resp = _core._inst_streak_compute()
        except req_budget.Pending:
            return _core._pending_response("股票名單")
        if "error" in resp:
            return jsonify(resp), 500
        _c["v"] = {**(_c["v"] or {}), own: (_t.time(), resp)}
        return jsonify(resp)


@_core.app.route("/api/quotes/live")
def api_quotes_live():
    """2026-12-09 站主核准「盤中即時報價 30 秒內」：畫面（自選股卡、總覽）每 30 秒要的即時報價。
    只讀不寫（realtime.hot_request）：會員只拿「公開清單」（最近一輪全市場快照今日成交值前 100 檔）裡的代號，
    站主另外拿基本清單（進行中訊號、站主自選股）。要求的代號不登記、不影響抓什麼，回應與別人的要求無關（每人自選股彼此不可見）；
    清單外的代號不回，畫面維持 5 分鐘快照。一次最多 60 檔，代號只收 4～6 碼英數字。
    不讀全市場清單（Codex 第 5 輪：快取失效時會員請求會觸發清單下載）；回不回只看排程已發布的兩份清單。
    代號放在請求標頭 X-LQ-Codes（不放網址：平台的請求日誌可能記下網址參數，自選股內容不能進日誌）。
    不在盤中回 market_open=false。"""
    import realtime
    if not _core.intraday_access.allowed():       # ★ 2026-12-22 OWNER-1222-MIS-OWNER-ONLY：盤中即時資料只給站主
        return jsonify(_core.intraday_access.restricted_payload(quotes={}, market_open=realtime.market_open()))
    codes = []
    for x in (request.headers.get("X-LQ-Codes") or "")[:1000].split(",")[:60]:
        c = x.strip().split(".")[0].upper()
        if _core._re_lq.fullmatch(c) and c not in codes:
            codes.append(c)
    live = realtime.hot_window()
    now = _core._time.time()
    out = {}
    hv = realtime.hot_request(codes, owner=_core._viewer_is_owner()) if codes else {}
    for c, h in hv.items():
        p, pv = h.get("price"), h.get("prev_close")
        out[c] = {"price": p, "prev_close": pv,
                  "change": round(p - pv, 4) if p and pv else None,
                  "change_pct": round((p / pv - 1) * 100, 2) if p and pv else None,
                  "volume_lots": h.get("volume_lots"), "time": h.get("time"), "date": h.get("date"),
                  "src": h.get("hot_src"), "source": "證交所 MIS" if h.get("hot_src") == "mis" else "鉅亨網（備援）",
                  "age_sec": max(0, int(now - (h.get("hot_at") or now)))}
    return jsonify({"ok": True, "market_open": live, "at": now, "quotes": out})


@_core.app.route("/api/quote/<code>")
def api_quote(code):
    """單一檔盤中即時報價（官方：證交所 MIS；備援：富果）。抓不到就明講抓不到，不拿舊資料充數。"""
    import req_budget
    try:
        import realtime
        from stock_universe import build_full_universe
        c = code.split(".")[0].upper()
        if not _core.intraday_access.allowed():       # ★ 2026-12-22 OWNER-1222-MIS-OWNER-ONLY：盤中即時資料只給站主
            return jsonify(_core.intraday_access.restricted_payload(code=c))
        if not _core._re.fullmatch(r"[0-9A-Z]{4,6}", c):
            return jsonify({"ok": False, "code": c, "error": "代號格式不正確"}), 404
        mk = None
        _uni = build_full_universe() or []
        for s in _uni:
            if s.get("code") == c:
                mk = s.get("market"); break
        master_ok = False
        if mk is None:
            # 研究清單排除今天沒成交的冷門標的；再查官方掛牌總表（只用已載入的表，不在請求裡觸發下載）（12/20 Codex 審查）
            try:
                import stock_universe as _su
                if _su._master.get("map"):
                    master_ok = True
                    _v = _su.listed_not_in_today(f"{c}.TW") or _su.listed_not_in_today(f"{c}.TWO")
                    if _v:
                        mk = _v.get("market")
            except Exception:
                master_ok = False
        if mk is None and len(_uni) >= 500 and master_ok:   # 清單與掛牌總表都正常卻找不到：不是上市櫃代號，不打外部來源
            return jsonify({"ok": False, "code": c, "error": "查無此代號"}), 404
        if not _core._QUOTE_SEM.acquire(timeout=_core._QUOTE_WAIT_SEC):
            return jsonify({"ok": False, "code": c, "error": "即時報價查詢忙碌，請稍後再試"}), 200
        # ★ 2026-12-20 載入效能：MIS／備援逾時時這一頁原本超過 2 分鐘。背景查（同一檔同一時間只一份），最多等 5 秒，
        # 等不到照實回「暫時抓不到」（pending，不拿舊價充數，與抓不到時同一處理）
        import req_budget as _rb
        try:
            q = _rb.run(f"quote:{c}:{mk}", lambda: realtime.get_quote(c, mk), _core._QUOTE_WAIT)
        except _rb.Pending:
            _core._no_resp_cache()
            return jsonify({"ok": False, "code": c, "pending": True, "error": "即時報價來源回應較慢，請稍後再試"}), 200
        finally:
            _core._QUOTE_SEM.release()
        if not q:
            _b = {"ok": False, "code": c, "error": "即時報價暫時無法取得"}
            if _core._viewer_is_owner():
                _b["status"] = realtime.status()      # 來源健康與斷路器狀態只給站主
            return jsonify(_b), 200
        q["ok"] = True
        q["market_open"] = realtime.market_open()
        return jsonify(q)
    except req_budget.Pending:                    # 12/28：股票清單還在讀 → 讀取中，不是程式錯誤
        return _core._pending_response("報價")
    except Exception as e:
        _core.logger.warning(f"api_quote: {type(e).__name__}")
        return jsonify({"ok": False, "error": "即時報價暫時無法取得"}), 500


@_core.app.route("/api/intraday/overview")
def api_intraday_overview():
    """盤中市場總覽：指數、漲跌家數、漲跌停家數，來自最近一次盤中快照（證交所 MIS；MIS 限流時部分個股由 Yahoo 股市備援補，
    n_yahoo 標示檔數，畫面照實標出來源）；超過 10 分鐘就標示過期。"""
    try:
        import realtime, time as _t
        from state_store import store
        if not _core.intraday_access.allowed():       # ★ 2026-12-22 OWNER-1222-MIS-OWNER-ONLY：盤中即時資料只給站主
            return jsonify(_core.intraday_access.restricted_payload(market_open=realtime.market_open()))
        snap = store.get_meta("intraday_snapshot") or {}
        at = snap.get("at")
        age = round(_t.time() - at) if at else None
        idx = dict(snap.get("indices") or {})
        # 與未登入首頁同一套新舊比較：快照這一輪較舊（例如鉅亨 10:50）時改用最後一次成功的較新值（MIS 11:00），
        # 市場總覽卡片不倒退（Codex 12/08 第 8 輪）
        try:
            _last = store.get_meta("index_last") or {}
            for _k, _lv in _last.items():
                if isinstance(_lv, dict) and _lv.get("price") and _k in ("TAIEX", "OTC"):
                    _sv = idx.get(_k) or {}
                    if not _sv.get("price") or realtime.index_rank(_lv) > realtime.index_rank(_sv):
                        idx[_k] = _lv
        except Exception as _e:
            _core.logger.warning(f"api_intraday_overview index_last: {_e}")
        from stock_universe import snap_is_final, yahoo_codes
        final = bool(at and snap_is_final(snap, _t.time()))
        _live_ix = lambda v: realtime.index_fresh(v or {})       # 日期是今天、不是日線、盤中成交時間不落後 10 分鐘（Codex 12/08 第 12 輪）
        # 各指數自己標是否為官方（MIS）收盤定案值：快照在收盤後拍，不代表每個指數都是官方收盤（Codex 12/08 第 12 輪）
        # 逐指數另標是否即時（合併後選出的值各自判斷；Codex 12/08 第 13 輪）
        idx = {k: (dict(v, final_official=realtime.index_final_official(v), fresh=realtime.index_fresh(v)) if isinstance(v, dict) else v)
               for k, v in idx.items()}
        _six = (snap.get("indices") or {}).values()      # 「即時」只看這一輪快照本身（補上的最後成功值可能是較早的）
        fresh = bool(at and age is not None and age <= 600 and any(_live_ix(v) for v in _six))
        if final and any(_live_ix(v) for v in (snap.get("indices") or {}).values()):
            fresh = True
        return jsonify({"ok": bool(snap), "fresh": fresh, "final": final, "age_secs": age, "market_open": realtime.market_open(),
                        "indices": idx, "breadth": snap.get("breadth"), "n_ok": snap.get("n_ok"),
                        "n_req": snap.get("n_req"), "completeness": snap.get("completeness"),
                        "coverage": realtime.snap_quality(snap) if snap else None,
                        "n_stock_req": snap.get("n_stock_req"), "n_stock_today": snap.get("n_stock_today"),
                        # 備援（鉅亨、Yahoo、富果）：快照補了幾檔、其中實際算進漲跌家數的股票幾檔（2026-12-08）
                        "n_mis_today": snap.get("n_mis_today"),
                        # 新格式 quotes_yahoo＋舊格式第 11 欄標 yahoo 的列都算、去重，與 live_status 同一算法（Codex 第 4、5 輪）
                        "n_cnyes": len(snap.get("quotes_cnyes") or {}),
                        "n_cnyes_breadth": (snap.get("breadth") or {}).get("n_cnyes") or 0,
                        "n_yahoo": len(yahoo_codes(snap)), "n_fugle": len(snap.get("quotes_fugle") or {}),
                        "n_fugle_breadth": (snap.get("breadth") or {}).get("n_fugle") or 0,
                        "n_yahoo_breadth": (snap.get("breadth") or {}).get("n_yahoo") or 0,
                        # 廣度自己的新鮮度（快照是今天、10 分鐘內，或今日收盤定案）；指數全缺時畫面用它判斷（Codex 第 3 輪）
                        # 還要有可判定漲跌的股票，才算「廣度是新的」（全部未知時不標盤中即時；Codex 第 4 輪）
                        "breadth_fresh": bool(at and (final or (age is not None and age <= realtime.snap_max_age()))
                                              and _core.datetime.fromtimestamp(at, realtime.TZ).date() == realtime.now_tpe().date()
                                              and sum((snap.get("breadth") or {}).get(k) or 0 for k in ("up", "down", "flat")) > 0),
                        # 取樣時間；快照不是今天的就連日期一起顯示（跨日沿用的舊快照不能看起來像今天）
                        "snap_time": _core._snap_time_label(at),
                        "snap_today": (_core.datetime.fromtimestamp(at, realtime.TZ).date() == realtime.now_tpe().date()) if at else None,
                        "quality": snap.get("quality")})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@_core.app.route("/api/intraday/series")
def api_intraday_series():
    """當日指數走勢（盤中每分鐘取點，走勢圖每分鐘一點、同一分鐘以較新取點為準；從開盤累積，隔日重置）。"""
    try:
        import realtime
        from state_store import store
        if not _core.intraday_access.allowed():       # ★ 2026-12-22 OWNER-1222-MIS-OWNER-ONLY：盤中即時資料只給站主
            return jsonify(_core.intraday_access.restricted_payload(market_open=realtime.market_open()))
        # 12/06 系統檢查：資料庫讀取失敗要回 503，不能當成「今天還沒有走勢」回空序列
        st, cur = store.read_meta("index_intraday")
        if st == "error":
            return jsonify({"ok": False, "error": "盤中走勢暫時無法讀取，請稍後再試"}), 503
        cur = cur if isinstance(cur, dict) else {}
        today = realtime.now_tpe().strftime("%Y-%m-%d")
        # trading_day：今天是否開市（官方休市表與颱風判定）；prev_td：前一個交易日（跳過週末與國定假日），
        # 前端用來核對昨收是不是前一交易日的收盤（2026-12-08 Codex 第 3 輪：連假後不誤判）
        import data_fetcher as _dfm
        _sess = _dfm.get_market_session().get("session")
        cal = {"trading_day": _sess not in ("weekend", "holiday"), "prev_td": _dfm.prev_trading_day(realtime.now_tpe())}
        if cur.get("date") != today:
            return jsonify({"ok": True, "date": today, "series": {}, "prev": {}, "last": {},
                            "market_open": realtime.market_open(), **cal})
        # last：各指數今天最新一筆 MIS 即時開盤／最高／最低／現價與取點時間（分時卡在官方日線公布前顯示）
        return jsonify({"ok": True, "date": today, "series": cur.get("series", {}), "prev": cur.get("prev", {}),
                        "last": cur.get("last", {}), "official": cur.get("official", {}),
                        "market_open": realtime.market_open(), **cal})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


def _ik_notices(store, want):
    """當日 K 線頁附帶的全站市場公告（kind='market'，會員與站主都看得到的公開通知）。"""
    import realtime
    notices = []
    try:
        for e in store.get_events(limit=30, public_only=True):
            try:
                t = _core.datetime.fromisoformat(str(e.get("ts"))).astimezone(realtime.TZ)
            except (TypeError, ValueError):
                continue
            if e.get("kind") == "market" and t.strftime("%Y-%m-%d") == want:
                notices.append({"time": t.strftime("%H:%M"), "title": str(e.get("title") or "")[:120],
                                "body": str(e.get("body") or "")[:240]})
    except Exception as _e:
        _core.logger.warning(f"api_intraday_kline notices: {_e}")
    return notices[:6]


@_core.app.route("/api/intraday/kline")
def api_intraday_kline():
    """加權指數當日 1 分 K（2026-12-08 站主：今日分時做成完整看盤的當日 K 線圖，官方與備援可即時切換）。
    source=auto|official|cnyes|yahoo；見 intraday_kline.py。開盤前（09:00 前）與休市日給「最近一個交易日」並標日期。
    另附今天（或該交易日）的全站市場公告（kind='market'，會員與站主都看得到的公開通知；不含任何自選股或系統內容）。"""
    try:
        import intraday_kline as ik, realtime
        import data_fetcher as _dfm
        from state_store import store
        # ★ 2026-12-22 OWNER-1222-MIS-OWNER-ONLY：K 線只給站主；會員仍拿得到下面的全站市場公告（公開通知，非行情資料）
        _restricted = not _core.intraday_access.allowed()
        src = (request.args.get("source") or "auto").strip().lower()
        if src not in ("auto",) + ik.SOURCES:
            src = "auto"
        now = realtime.now_tpe()
        trading = _dfm.get_market_session().get("session") not in ("weekend", "holiday")
        prev_td = _dfm.prev_trading_day(now)
        if trading and now.hour * 60 + now.minute >= 9 * 60:
            ymd, prev = now.strftime("%Y%m%d"), prev_td
        else:
            if not prev_td:
                return jsonify({"ok": False, "error": "交易日曆暫時無法讀取，請稍後再試"}), 503
            ymd = prev_td.replace("-", "")
            prev = _dfm.prev_trading_day(_core.datetime.strptime(prev_td, "%Y-%m-%d").replace(tzinfo=realtime.TZ))
        want = f"{ymd[:4]}-{ymd[4:6]}-{ymd[6:8]}"
        if _restricted:
            d = _core.intraday_access.restricted_payload(market_open=realtime.market_open(), date=want,
                                                         is_today=ymd == now.strftime("%Y%m%d"), trading_day=trading)
            d["notices"] = _ik_notices(store, want)
            return jsonify(d)
        mis = None
        try:
            _l = (store.get_meta("index_last") or {}).get("TAIEX")
            if isinstance(_l, dict) and _l.get("date") == want and not _l.get("source"):
                mis = _l                                   # 只拿證交所 MIS 自己的值當比對基準（備援值不拿來驗備援）
        except Exception as _e:
            _core.logger.warning(f"api_intraday_kline index_last: {_e}")
        # ★ 2026-12-20 載入效能：故障注入（官方與備援來源逾時）時原本要等約 44 秒。背景組裝（同一天同一來源同時只一份），
        # 最多等 5 秒；等不到 → 上一次成功的同一天 K 線（每根帶自己的時間，另標 stale＋取得時間），沒有就 503 可重試
        import req_budget as _rb
        _pv = (prev or "").replace("-", "") or None
        try:
            d, _lg = _core._bounded_payload(f"ik:{ymd}:{src}", lambda: ik.build(ymd, src, mis=mis, prev_ymd=_pv, now=now),
                                            _core._IK_WAIT, fresh_ttl=10.0, stale_max=1800,
                                            ok=lambda v: isinstance(v, dict) and bool(v.get("ok")))
        except _rb.Pending:
            return _core._pending_response("當日 K 線")
        d = dict(d)
        if _lg:
            d.update(stale=True, stale_fetched_at=_lg.get("fetched_at"))
            _core._no_resp_cache()
        d["is_today"] = ymd == now.strftime("%Y%m%d")
        d["trading_day"] = trading
        d["market_open"] = realtime.market_open()
        d["notices"] = _ik_notices(store, want)
        return jsonify(d)
    except Exception as e:
        _core.logger.warning(f"api_intraday_kline: {e}")
        return jsonify({"ok": False, "error": "當日 K 線暫時無法讀取，請稍後再試"}), 500


@_core.app.route("/api/taifex")
def api_taifex():
    """期交所籌碼：外資／投信／自營商期貨未平倉（大台等效）、臺指選擇權、Put/Call 比、大額交易人。"""
    try:
        import taifex
        from state_store import store
        # 12/27：FinMind 補的期貨數字只給站主；會員版連同五日變化、判讀文字都只用期交所的數字算
        out = taifex.summary(store, official_only=not _core.research_access.allowed())
        # 2026-12-04 Codex 審查：原始抓取錯誤（含上游回應類型與開頭）只給站主；會員只知道「部分資料暫時抓不到」
        if isinstance(out, dict) and out.get("errors") and not _core._viewer_is_owner():
            out = dict(out)
            out["errors"] = []
            out["partial"] = True
        import ui_data
        try:                                    # 12/28 籌碼走勢：融資餘額和期貨同一條時間軸；讀不到是 None，不影響期貨
            out = dict(out, margin_history=ui_data.margin_history())
        except Exception as e:
            _core.logger.warning(f"/api/taifex 融資走勢：{type(e).__name__}")
            out = dict(out, margin_history=None)
        try:                                    # 三份資料合併後的官方交易日：缺的日子前端才留得出空白
            out["flow_days"] = ui_data.flow_days(out.get("history"), out.get("margin_history"))
        except Exception as e:
            _core.logger.warning(f"/api/taifex 日期軸：{type(e).__name__}")
            out["flow_days"] = None
        return jsonify(out)
    except Exception as e:
        _core.logger.warning(f"/api/taifex 失敗：{e}")
        return jsonify({"error": "期交所資料暫時無法取得，稍後會自動重試"}), 500


@_core.app.route("/api/market_extras")
def api_market_extras():
    """交易限制旗標與借券／融券歷史的狀態（資料筆數、錯誤、最近日期）。"""
    import market_extras
    import req_budget as _rb
    from state_store import store
    # ★ 2026-12-20 載入效能：故障注入（10 個官方來源逾時）時原本超過 2 分鐘。背景抓（同一時間只一份），最多等 5 秒；
    # 等不到 → 記憶體裡上一份或資料庫最後一份全部成功的名單（帶它自己的 date，另標 pending），都沒有就 503 可重試
    _pending = False
    try:
        f = _rb.run("market_extras_flags", market_extras.get_flags, _core._EXTRAS_WAIT)
    except _rb.Pending:
        f = market_extras._cache.get("v") or market_extras._load_last_good()
        if not f:
            return _core._pending_response("交易限制名單")
        _pending = True
        _core._mark_stale()                # 12/22：沿用上一份名單 → X-Data-Stale
    h = store.get_meta("short_hist") or {}
    st = market_extras.status()
    errs = f.get("errors")
    if not _core._viewer_is_owner():
        # 2026-12-20 資安稽核：原始例外字串（主機、連接埠、逾時）只給站主；會員只知道「有來源讀取失敗」
        errs = ["部分官方來源暫時讀取失敗"] if errs else errs
        if isinstance(st, dict) and st.get("last_error"):
            st = dict(st, last_error="部分官方來源暫時讀取失敗")
    return jsonify({"status": st, "date": f.get("date"), "errors": errs, **({"pending": True, "stale": True} if _pending else {}),
                    "halt": f.get("halt"), "altered": f.get("altered"), "margin_stop": len(f.get("margin_stop") or {}),
                    "short_hist_days": sorted(h.keys())})


@_core.app.route("/api/quote_status")
def api_quote_status():
    """即時報價來源健康狀態＋最近一次盤中快照的時間與檔數。"""
    try:
        import realtime
        from state_store import store
        snap = store.get_meta("intraday_snapshot") or {}
        _probe = request.args.get("probe")
        if _probe and not _core._viewer_is_owner():
            # 2026-12-03 資安稽核：probe 每次直接打證交所 MIS（不經節流），會員可輪換代號洗請求、
            # 佔住全站執行緒或害伺服器 IP 被封鎖 → 只給站主診斷用
            return jsonify({"error": "此功能僅限站主使用", "forbidden": True}), 403
        if _probe:
            return jsonify({"probe": realtime.probe(_probe.split(".")[0].upper(), request.args.get("market"))})
        _qs = (snap.get("quotes") or {})
        import data_fetcher as _df
        if not _core._viewer_is_owner():                  # 2026-12-03 隱私稽核：來源健康、斷路器計數只給站主
            return jsonify({"market_open": realtime.market_open(), "snapshot_at": snap.get("at")})
        return jsonify({"source": realtime.status(), "market_open": realtime.market_open(),
                        "official_bars": _df._obar_stats,
                        "snapshot_priced": sum(1 for v in _qs.values() if v and v[0]),
                        "snapshot_at": snap.get("at"), "snapshot_n": snap.get("n_ok"),
                        "snapshot_secs": snap.get("secs"), "snapshot_yahoo": snap.get("n_yahoo"),
                        "snapshot_cnyes": snap.get("n_cnyes"), "snapshot_fugle": snap.get("n_fugle"),
                        "backup_check": snap.get("backup_check"),
                        "cnyes": __import__("cnyes_quotes").status(),
                        "yahoo": __import__("yahoo_quotes").status(),
                        "alerts": __import__("price_alerts").status(),     # 到價檢查落後幾秒（只有檔數與秒數）
                        "hot": realtime.hot_status()})          # 2026-12-09 重點清單 30 秒報價（只給站主）
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@_core.app.route("/api/analysis/foreign-flow")
def api_analysis_foreign_flow():
    """外資買賣超門檻檢驗（研究用）。第一次呼叫會在背景計算（約 5～8 分鐘），之後讀取快取結果；加 ?rerun=1 重算。"""
    try:
        import analysis_foreign as af
        st = af.status()
        if request.args.get("rerun") == "1" or (not st["result"] and not st["state"]["running"]):
            af.start(); st = af.status()
        return jsonify(st)
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@_core.app.route("/api/calendar")
def api_calendar():
    """近期除權息＋處置／注意股，並標出與目前持倉／觀察清單重疊者。"""
    try:
        from calendar_events import get_ex_dividend, get_listed_watch, stored_fallback
        from state_store import store
        import req_budget as _rb
        # ★ 2026-12-03 冷快取時兩組官方來源原本依序抓（各最多 15 秒），實測 22:32 超過 15 秒、前端逾時拿不到日曆；
        # 兩組互不相依，改成同時抓：等待時間＝較慢的那組，而不是相加。快取與資料來源不變。
        def _both():
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(max_workers=2) as _px:
                _fe, _fw = _px.submit(get_ex_dividend), _px.submit(get_listed_watch)
                return _fe.result() or {}, _fw.result() or {}
        # ★ 2026-12-20 載入效能：故障注入（官方來源逾時）時這一頁超過 2 分鐘。改成背景抓（同一時間只一份），最多等 5 秒；
        # 等不到 → 記憶體快取（過期也照用）或資料庫最後一份成功的名單（照實標沿用日期、pending），不回空名單冒充「沒有除權息」
        try:
            ex, wt = _rb.run("calendar_ex_watch", _both, _core._CAL_WAIT)
        except _rb.Pending:
            ex, wt = stored_fallback()
            _core._mark_stale()            # 12/22：沿用快取／資料庫最後一份 → X-Data-Stale
        # ★ 2026-12-07 Codex 第 2 輪 HIGH：calendar_events 回的是共用快取物件，原地寫 mine 會讓站主與會員並行請求
        #   互相污染（會員拿到站主的 mine=true）。每次請求先複製一份再標記。
        import copy as _copy
        ex, wt = _copy.deepcopy(ex), _copy.deepcopy(wt)
        mine = set()
        try:
            # ★ 2026-12-07 隱私方案 B（Claude 審查 HIGH）：「與持倉重疊」等於透露本站持倉是哪幾檔 → 只有站主標記；
            #   會員一律 mine=false（外層快取依角色分開存）。角色判斷失敗時當成會員（fail-closed）。
            try:
                import members as _mb
                _own = bool(_mb.viewer_is_owner())
            except Exception:
                _own = False
            if _own:
                for p in store.get_open_signals():
                    mine.add(str(p.get("ticker", "")).split(".")[0])
        except Exception:
            pass
        for x in ex.get("items", []):
            x["mine"] = x["code"] in mine
        for k in ("disposal", "attention"):
            for x in wt.get(k, []):
                x["mine"] = x["code"] in mine
        try:   # 2026-10-28 財經日曆：月營收公布進度（已公布家數／應公布家數、期別、法定期限）
            from fundamentals import revenue_status
            rv = revenue_status()
        except Exception:
            rv = None
        try:   # 2026-12-16 財經日曆：台股休市日（期權結算、營收截止遇休市順延；月曆標休市）
            from data_fetcher import tw_holiday_calendar
            hol = tw_holiday_calendar()
        except Exception:
            hol = None
        try:   # 2026-12-27 法說會：取自本站已存檔的官方重大訊息；讀不到回 None，前端照實說明
            import material_news as _mn
            conf = _mn.conferences_cached()
        except Exception as e:
            _core.logger.warning(f"calendar conferences: {type(e).__name__}")
            conf = None
        return jsonify({"ex": ex, "watch": wt, "revenue": rv, "holidays": hol, "conferences": conf})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


def _cal_owner() -> bool:
    """日曆上只給站主看的項目用；判斷不出身分就當成會員。"""
    try:
        import members
        return bool(members.viewer_is_owner())
    except Exception:
        return False


@_core.app.route("/api/calendar/feed")
def api_calendar_feed():
    """財經日曆（12/27）：排程已存好的事件，請求中不連外。mine 依目前登入者自己的自選股逐人計算，所以不進任何共用快取。"""
    from datetime import timedelta
    try:
        import calendar_store as cs
        import members
        now = cs._now()
        try:
            a = _core.datetime.strptime(request.args["from"], "%Y-%m-%d") if request.args.get("from") else None
            b = _core.datetime.strptime(request.args["to"], "%Y-%m-%d") if request.args.get("to") else None
            a = a or (_core.datetime(now.year, now.month, now.day) if not b else b - timedelta(days=13))
            b = b or a + timedelta(days=13)
        except (ValueError, OverflowError):         # OverflowError：9999-12-31 再往後推 13 天，超出日期範圍
            return jsonify({"error": "日期格式要是 YYYY-MM-DD"}), 400
        if not 0 <= (b - a).days < cs.MAX_DAYS:
            return jsonify({"error": f"一次最多查 {cs.MAX_DAYS} 天，而且結束日不能早於開始日"}), 400
        codes = members.viewer_watch_codes()
        d = cs.feed(a.strftime("%Y-%m-%d"), b.strftime("%Y-%m-%d"), codes or set(), now, owner=_cal_owner())
        _core._no_resp_cache()
        if d is None:
            return jsonify({"error": "財經日曆暫時無法讀取，請稍後再試", "load_failed": True}), 503
        if codes is None:                       # 自選股讀不到：事件照給，但不可讓畫面以為「沒有相關」
            d["mine_unavailable"] = True
        r = jsonify(d)
        r.headers["Cache-Control"] = "private, no-store"
        return r
    except Exception as e:
        _core.logger.warning(f"api_calendar_feed: {type(e).__name__}: {str(e)[:150]}")
        return jsonify({"error": "財經日曆暫時無法讀取，請稍後再試", "load_failed": True}), 500


@_core.app.route("/api/calendar/history")
def api_calendar_history():
    """財經日曆單一指標的最近幾期（12/27）；沒有這個鍵回 404。"""
    try:
        import calendar_store as cs
        d = cs.history(str(request.args.get("key") or "")[:40], owner=_cal_owner())
        if d is None or (d and not d["points"]):
            return jsonify({"error": "歷史數值暫時無法讀取，請稍後再試", "load_failed": True}), 503
        if not d:
            return jsonify({"error": "沒有這個指標"}), 404
        return jsonify(d)
    except Exception as e:
        _core.logger.warning(f"api_calendar_history: {type(e).__name__}: {str(e)[:150]}")
        return jsonify({"error": "歷史數值暫時無法讀取，請稍後再試", "load_failed": True}), 500


@_core.app.route("/api/calendar/event.ics")
def api_calendar_ics():
    """把日曆上的一件事加入手機行事曆（2027-01-01）。info=1 先回名稱、時間與可選的提醒給畫面確認；否則回 .ics。
    只有日期與名稱等公開內容，不含行情與統計數字；請求中不連外。"""
    import calendar_ics
    try:
        import calendar_store as cs
        now = cs._now()
        e = cs.find(str(request.args.get("id") or "")[:300], now, owner=_cal_owner())
        if e is None:
            return jsonify({"error": "財經日曆暫時無法讀取，請稍後再試", "load_failed": True}), 503
        if not e:
            return jsonify({"error": "找不到這個事件，日期可能已經更改"}), 404
        if calendar_ics.over(e, now):
            return jsonify({"error": "這個事件已經過了"}), 410
        al = request.args.get("al") or "none"
        if al not in calendar_ics.alarms(e, now):
            return jsonify({"error": "這個提醒時間已經過了，請重新選擇"}), 400
        if request.args.get("info"):
            r = jsonify(calendar_ics.info(e, now))
        else:
            r = _core.app.response_class(calendar_ics.ics(e, al, now), content_type="text/calendar; charset=utf-8")
            # iPhone／iPad／Mac 用 inline，Safari 會直接開「加入行事曆」；其他裝置要存成檔案再打開（dl=1）
            r.headers["Content-Disposition"] = f'{"attachment" if request.args.get("dl") else "inline"}; filename="event.ics"'
        r.headers["Cache-Control"] = "private, no-store"
        return r
    except Exception as x:
        _core.logger.warning(f"api_calendar_ics: {type(x).__name__}")               # 不記事件編號：可能帶使用者點的股票代號
        return jsonify({"error": "這次無法產生行事曆檔，請稍後再試", "load_failed": True}), 500


@_core.app.route("/api/macro")
@_core._shared_cache(60)
def api_macro():
    """官方總經資料（12/27）：只讀已存的結果，不連外；抓取由排程負責。全部來自可公開使用的官方來源，會員可看。"""
    try:
        import macro_official
        d = macro_official.payload()
        if d is None:
            _core._no_resp_cache()
            return jsonify({"error": "總經資料暫時無法讀取，請稍後再試", "load_failed": True}), 503
        return jsonify(d)
    except Exception as e:
        _core.logger.warning(f"api_macro: {type(e).__name__}: {str(e)[:150]}")
        return jsonify({"error": "總經資料暫時無法讀取，請稍後再試", "load_failed": True}), 500


@_core.app.route("/api/macro/<key>")
def api_macro_history(key):
    """單一總經指標的完整歷史（白名單鍵，其餘 404）。"""
    try:
        import macro_official
        d = macro_official.history(key)
        if d is None:
            return jsonify({"error": "總經資料暫時無法讀取，請稍後再試", "load_failed": True}), 503
        if not d:
            return jsonify({"error": "沒有這個指標"}), 404
        return jsonify(d)
    except Exception as e:
        _core.logger.warning(f"api_macro_history: {type(e).__name__}: {str(e)[:150]}")
        return jsonify({"error": "總經資料暫時無法讀取，請稍後再試", "load_failed": True}), 500


@_core.app.route("/api/etf")
@_core._shared_cache(30)
def api_etf():
    """ETF 專區（12/27）：價格與成交沿用全站同一份官方行情，基本資料取自證交所開放資料，近期除息取自財經日曆同一份名單。"""
    import req_budget
    try:
        import calendar_events
        import etf_info
        import req_budget as _rb
        from stock_universe import build_live_universe
        # 12/27：兩個外部來源先一起在背景開始，和行情同時進行（原本三段依序等，最壞 12 秒以上）
        _rb.kick("etf_info", etf_info.get_info)
        _rb.kick("calendar_ex", calendar_events.get_ex_dividend)
        uni = build_live_universe(include_backup=True)
        try:
            info = _rb.run("etf_info", etf_info.get_info, 3.0)
        except _rb.Pending:                      # 等不到就先給行情，分類與規模下次補上；前端照實說明
            info = {"date": None, "funds": {}, "stale": True, "pending": True}
        try:
            ex = _rb.run("calendar_ex", calendar_events.get_ex_dividend, 1.5)
        except Exception:
            ex = None
        if ex is None or info.get("stale"):
            _core._no_resp_cache()
        rows, official = etf_info.rows(uni, info, (ex or {}).get("items") or []), None
        try:                                     # 12/27 淨值、費用、配息：只讀排程已存的內容；讀不到就不附，行情照常顯示
            import etf_official
            official = etf_official.info()
            if official:
                etf_official.attach(rows)
        except Exception as e:
            _core.logger.warning(f"api_etf official: {type(e).__name__}: {str(e)[:150]}")
        ret = None
        try:                                     # 12/29 含息報酬：排程算好的，這裡只讀；資料日和這一列的價格不同天就不附
            import price_ranks
            p = price_ranks.etf_returns()
            for r in rows:
                z = (p["items"].get(r["market"]) or {}).get(r["code"])
                if z and p["dates"].get(r["market"]) == r["quote_date"]:
                    r.update(zip(("tr5", "tr20", "tr60"), z))
            ret = {"dates": p["dates"], "days": p["days"]} if any(p["items"].values()) else None
        except Exception as e:
            _core.logger.warning(f"api_etf returns: {type(e).__name__}: {str(e)[:150]}")
            _core._no_resp_cache()
        if official is None:
            _core._no_resp_cache()
        return jsonify({"items": rows, "returns": ret, "cats": etf_info.CATS, "official": official,
                        "info_date": info.get("date"), "info_stale": bool(info.get("stale")), "info_pending": bool(info.get("pending")),
                        "ex_missing": ["上市", "上櫃"] if ex is None else ex.get("unavailable_markets") or []})
    except req_budget.Pending:                    # 12/28：股票清單還在讀 → 讀取中，不是程式錯誤
        return _core._pending_response("ETF 資料")
    except Exception as e:
        _core.logger.warning(f"api_etf: {type(e).__name__}: {str(e)[:150]}")
        return jsonify({"error": "ETF 資料暫時無法讀取，請稍後再試", "load_failed": True}), 500


@_core.app.route("/api/screener")
def api_screener():
    """市場總覽頁的股票篩選器。只支援 stock_universe.py 既有欄位（代號/名稱/
    產業/市值分類/價格/漲跌幅/成交量），不支援 RSI/MACD/均線這類技術指標篩選
    ——對全市場 1000+ 檔即時算技術指標成本太高，現有掃描架構只對候選訊號的
    幾十檔算（見 scanner.py），這裡先不做，避免每次篩選都變成一次重量級全
    市場運算。
    ★ 修正：2026-09-29——改用不設門檻的 screen_universe()（見該函式說明），
    查詢範圍涵蓋全部上市＋上櫃股票，不再受掃描池200張成交量門檻限制。每筆
    結果額外附上 in_scan_universe（是否會被每日訊號掃描納入候選）、
    is_disposal_or_attention（是否為目前列管的處置/注意股）兩個旗標，讓使用
    者篩到成交量很低或列管中的股票時，能清楚知道這點、不會誤以為是一般股票。"""
    import req_budget as _rb
    try:
        from stock_universe import kick_listing, listing_ready, raw_known_failed, screen_universe, get_universe_data_meta
        from scanner import scanner
        filters = {
            "q": request.args.get("q"),
            "sector": request.args.get("sector"),
            "size_cat": request.args.get("size_cat"),
        }
        # 12/06：產業參數驗證——不在官方產業分類表裡的名稱回 400（原本照樣回 200、0 筆，看起來像「沒有符合的股票」）
        _sec = (filters.get("sector") or "").strip()
        filters["sector"] = _sec
        if _sec and not _core._valid_sector(_sec):
            return jsonify({"error": "未知的產業類別", "sector": _sec[:40]}), 400
        for k in ("min_price","max_price","min_chg_pct","max_chg_pct","min_volume_lots"):
            v = request.args.get(k)
            if v not in (None, ""):
                try:
                    filters[k] = float(v)
                    if not _core._math.isfinite(filters[k]):
                        raise ValueError
                except ValueError:
                    return jsonify({"error": f"{k} 需為數字"}), 400
        try:
            limit = int(request.args.get("limit", 100))
            if limit < 1:
                raise ValueError
        except ValueError:
            return jsonify({"error": "limit 需為正整數"}), 400
        # 12/27 排行榜「條件篩選」：可指定排序，截前 limit 檔才是真正的前幾名；缺值排最後，不當 0
        _sort = request.args.get("sort") or ""
        _keys = {"chg_desc": (lambda s: s.get("change_pct"), -1), "chg_asc": (lambda s: s.get("change_pct"), 1),
                 "vol_desc": (lambda s: s.get("volume_lots"), -1),
                 "val_desc": (lambda s: _core._rk_value(s)[0] if s.get("close") is not None and s.get("volume_lots") is not None else None, -1)}
        if _sort and _sort not in _keys:
            return jsonify({"error": "不支援的排序方式"}), 400
        if filters.get("q"):
            kick_listing()
        results = screen_universe(filters)
        if _sort:
            _kf, _sg = _keys[_sort]
            results = sorted(results, key=lambda s: (_kf(s) is None, (_kf(s) or 0) * _sg))
        # 標記目前有沒有對應的有效訊號，讓篩選結果可以直接跳去個股研究頁看訊號原因
        signal_tickers = {s.get("ticker") for s in scanner.get_status().get("signals", [])}
        for s in results:
            s["has_signal"] = s.get("ticker") in signal_tickers
        extra = {}
        if filters.get("q") and not results and not raw_known_failed() and not listing_ready():          # 整份行情都沒抓到時照舊走下面的 no_universe_data
            # 12/27：掛牌總表還沒讀到（今天沒成交的標的都在這張表）→ 不能說「查無此股」，回讀取中讓前端再試
            return _core._pending_response("股票名單")
        if filters.get("q") and not results:
            try:   # 上市櫃／ETF 都找不到時，查是不是興櫃（只用來給明確提示，不提供分析）
                import company_info
                extra["emerging"] = company_info.find_emerging(filters["q"])
            except Exception as _e:
                extra["emerging_pending"] = True         # 興櫃名單這次沒讀到：不能確定不是興櫃股票
                _core._no_resp_cache()
                _core.logger.warning(f"find_emerging: {type(_e).__name__}")
        _meta = get_universe_data_meta()
        if not results:   # 12/06：空結果明確標示原因（產業分類資料暫缺時不說成「沒有這類股票」）
            extra["empty"] = True
            extra["empty_reason"] = ("no_universe_data" if (_meta.get("fetch_ok") is False and not
                                                         (_meta.get("tse_quote_date") or _meta.get("otc_quote_date")))
                                     else "sector_data_unavailable" if (_sec and not _meta.get("sector_data_ok"))
                                     else "no_match")
        items = results[:limit]
        if request.args.get("spark") == "1" and (filters.get("q") or "").strip():     # 12/28 搜尋：前幾檔附 60 日走勢、名稱相符的類股
            import ui_data
            items, extra["spark"] = ui_data.search_series(items)
            extra["sectors"] = ui_data.sector_matches(filters["q"])
            if not extra["spark"]["ok"]:
                _core._no_resp_cache()
        return jsonify({"count": len(results), "total_matched": len(results), "items": items,
                         "data_sources": _meta, **extra})
    except _rb.Pending:                          # 12/28：完全沒有清單、來源又卡住 → 讀取中（前端會再試），不是程式錯誤
        return _core._pending_response("股票名單")
    except Exception as e: return jsonify({"error": str(e)}), 500
