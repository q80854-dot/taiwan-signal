"""回測端點（/api/backtest/*）——2026-12-05 第 3 階段自 app.py 搬出（行為不變）。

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

__all__ = ['api_backtest', 'api_walkforward', 'api_backtest_full_run', 'api_backtest_config', 'api_backtest_full_result', 'api_backtest_portfolio_run', 'api_backtest_portfolio_result', 'api_backtest_compare_run', 'api_backtest_compare_result', 'api_backtest_short_gate_validation_run', 'api_backtest_short_gate_validation_result', 'api_backtest_short_gate_validation_bear_run', 'api_backtest_short_gate_validation_bear_result', 'api_backtest_partial_exit_run', 'api_backtest_partial_exit_result', 'api_backtest_ablation_run', 'api_backtest_ablation_result']

@_core.app.route("/api/backtest/<ticker>")
def api_backtest(ticker: str):
    if not _core._SINGLE_BT_SEM.acquire(blocking=False):
        return jsonify(_core._SINGLE_BT_BUSY), 503
    try:
        from backtester import backtest_symbol_tw
        t = _core._bt_ticker(ticker)
        return jsonify(backtest_symbol_tw(t))
    except Exception:
        _core.logger.exception(f"api_backtest {ticker}")
        return jsonify({"error": "回測失敗，請稍後再試"}), 500
    finally:
        _core._SINGLE_BT_SEM.release()


@_core.app.route("/api/backtest/<ticker>/walkforward")
def api_walkforward(ticker: str):
    if not _core._SINGLE_BT_SEM.acquire(blocking=False):
        return jsonify(_core._SINGLE_BT_BUSY), 503
    try:
        from backtester import walk_forward_backtest_tw
        t = _core._bt_ticker(ticker)
        return jsonify(walk_forward_backtest_tw(t))
    except Exception:
        _core.logger.exception(f"api_walkforward {ticker}")
        return jsonify({"error": "樣本外測試失敗，請稍後再試"}), 500
    finally:
        _core._SINGLE_BT_SEM.release()


@_core.app.route("/api/backtest/full/run", methods=["POST"])
@_core.owner_action("backtest_full_run")
def api_backtest_full_run():
    if _core._full_backtest_running.is_set():
        return jsonify({"status": "already_running"})
    min_score = request.args.get("min_score", default=65.0, type=float)
    universe_mode = request.args.get("universe", default="tw50", type=str)
    if universe_mode not in ("tw50", "full"):
        return jsonify({"error": "universe 參數必須是 tw50 或 full"}), 400
    _core.threading.Thread(target=_core._run_full_backtest_bg, args=(min_score, universe_mode), daemon=True).start()
    note = "TW50 成分股（實際檔數以完成結果為準），背景執行" if universe_mode == "tw50" else "完整即時掃描池（約1000+檔，跟scanner.py同一份股票池），背景執行，檔數較多會明顯較慢"
    return jsonify({"status": "started", "min_score": min_score, "universe": universe_mode,
                     "note": f"{note}，用 /api/backtest/full/result 查進度"})


@_core.app.route("/api/backtest/config")
def api_backtest_config():
    """2026-10-28 績效回測頁（Design 定稿）左側「回測設定」：顯示回測實際使用的參數（站主，路徑前綴已限站主）。"""
    import config as C
    import risk_manager as _rm
    rb = _rm.risk_basis()
    try:   # ★ 12/05 稽核 NEW-09：組合級回測與正式發訊實際用的是「未平倉風險上限」，不是 15% 組合風險警示門檻
        open_cap = round(_rm.open_risk_cap() * 100, 2)
    except Exception:
        open_cap = None
    # ★ 2026-11-11 LIVE03：單日新增與組合上限分開命名；portfolio_risk_pct＝15% 組合風險警示門檻（OD-D05：只警示、不擋單）。
    return jsonify({"initial_balance": C.ACCOUNT_BALANCE_TWD, "risk_per_trade_pct": round(C.MAX_RISK_PER_TRADE * 100, 2),
                    "daily_new_risk_pct": rb["daily_new_pct"], "portfolio_risk_pct": rb["portfolio_hard_cap_pct"],
                    "risk_basis": rb, "commission_rate_pct": round(C.COMMISSION_RATE * 100, 4),
                    "min_commission": C.MIN_COMMISSION, "tax_sell_pct": round(C.TAX_RATE_SELL * 100, 3),
                    "slippage_pct": round(getattr(C, "SLIPPAGE_RATE", 0) * 100, 3), "default_min_score": 65.0,
                    "open_risk_cap_pct": open_cap})


@_core.app.route("/api/backtest/full/result")
def api_backtest_full_result():
    from state_store import store
    return jsonify({
        "progress": store.get_meta("full_backtest_progress", {"status": "never_run"}),
        "result": store.get_meta("full_backtest_result", None),
    })


@_core.app.route("/api/backtest/portfolio/run", methods=["POST"])
@_core.owner_action("backtest_portfolio_run")
def api_backtest_portfolio_run():
    if _core._portfolio_backtest_running.is_set():
        return jsonify({"status": "already_running"})
    min_score = request.args.get("min_score", default=65.0, type=float)
    universe_mode = request.args.get("universe", default="tw50", type=str)
    if universe_mode not in ("tw50", "full"):
        return jsonify({"error": "universe 參數必須是 tw50 或 full"}), 400
    _core.threading.Thread(target=_core._run_portfolio_backtest_bg, args=(min_score, universe_mode), daemon=True).start()
    note = "TW50 成分股" if universe_mode == "tw50" else "完整即時掃描池（約1000+檔，明顯較慢）"
    return jsonify({"status": "started", "min_score": min_score, "universe": universe_mode,
                    "note": f"組合級回測（{note}），背景執行，用 /api/backtest/portfolio/result 查進度"})


@_core.app.route("/api/backtest/portfolio/result")
def api_backtest_portfolio_result():
    from state_store import store
    return jsonify({
        "progress": store.get_meta("portfolio_backtest_progress", {"status": "never_run"}),
        "result": store.get_meta("portfolio_backtest_result", None),
    })


@_core.app.route("/api/backtest/compare/run", methods=["POST"])
@_core.owner_action("backtest_compare_run")
def api_backtest_compare_run():
    off = _core._research_bt_offline()
    if off:
        return off
    if _core._compare_backtest_running.is_set():
        return jsonify({"status": "already_running"})
    min_score = request.args.get("min_score", default=65.0, type=float)
    _core.threading.Thread(target=_core._run_compare_backtest_bg, args=(min_score,), daemon=True).start()
    return jsonify({"status": "started", "min_score": min_score,
                     "note": "TW50成分股，新舊策略各跑一輪（約為 full/run 兩倍時間），用 /api/backtest/compare/result 查進度"})


@_core.app.route("/api/backtest/compare/result")
def api_backtest_compare_result():
    from state_store import store
    return jsonify({
        "progress": store.get_meta("compare_backtest_progress", {"status": "never_run"}),
        "result": store.get_meta("compare_backtest_result", None),
    })


@_core.app.route("/api/backtest/short_gate_validation/run", methods=["POST"])
@_core.owner_action("backtest_short_gate_validation_run")
def api_backtest_short_gate_validation_run():
    off = _core._research_bt_offline()
    if off:
        return off
    if _core._short_gate_validation_running.is_set():
        return jsonify({"status": "already_running"})
    min_score = request.args.get("min_score", default=65.0, type=float)
    _core.threading.Thread(target=_core._run_short_gate_validation_bg, args=(min_score,), daemon=True).start()
    return jsonify({"status": "started", "min_score": min_score,
                     "note": "TW50成分股，新舊放空邏輯各跑一輪，用 /api/backtest/short_gate_validation/result 查進度"})


@_core.app.route("/api/backtest/short_gate_validation/result")
def api_backtest_short_gate_validation_result():
    from state_store import store
    return jsonify({
        "progress": store.get_meta("short_gate_validation_progress", {"status": "never_run"}),
        "result": store.get_meta("short_gate_validation_result", None),
    })


@_core.app.route("/api/backtest/short_gate_validation_bear/run", methods=["POST"])
@_core.owner_action("backtest_short_gate_validation_bear_run")
def api_backtest_short_gate_validation_bear_run():
    off = _core._research_bt_offline()
    if off:
        return off
    if _core._short_gate_validation_bear_running.is_set():
        return jsonify({"status": "already_running"})
    min_score = request.args.get("min_score", default=65.0, type=float)
    period_start = request.args.get("period_start", default="2022-01-01", type=str)
    period_end = request.args.get("period_end", default="2022-12-31", type=str)
    _core.threading.Thread(target=_core._run_short_gate_validation_bear_bg, args=(min_score, period_start, period_end), daemon=True).start()
    return jsonify({"status": "started", "min_score": min_score, "period_start": period_start, "period_end": period_end,
                     "note": "TW50成分股，用長期歷史截到指定期間，新舊放空邏輯各跑一輪，用 /api/backtest/short_gate_validation_bear/result 查進度"})


@_core.app.route("/api/backtest/short_gate_validation_bear/result")
def api_backtest_short_gate_validation_bear_result():
    from state_store import store
    return jsonify({
        "progress": store.get_meta("short_gate_validation_bear_progress", {"status": "never_run"}),
        "result": store.get_meta("short_gate_validation_bear_result", None),
    })


@_core.app.route("/api/backtest/partial_exit/run", methods=["POST"])
@_core.owner_action("backtest_partial_exit_run")
def api_backtest_partial_exit_run():
    off = _core._research_bt_offline()
    if off:
        return off
    if _core._partial_exit_bt_running.is_set():
        return jsonify({"status": "already_running"})
    min_score = request.args.get("min_score", default=65.0, type=float)
    _core.threading.Thread(target=_core._run_partial_exit_bt_bg, args=(min_score,), daemon=True).start()
    return jsonify({"status": "started", "min_score": min_score,
                     "note": "TW50成分股，用真正的「各1/3分批出場＋保本移動停損」模擬（非單一出場價簡化模型），"
                             "背景執行，用 /api/backtest/partial_exit/result 查進度"})


@_core.app.route("/api/backtest/partial_exit/result")
def api_backtest_partial_exit_result():
    from state_store import store
    return jsonify({
        "progress": store.get_meta("partial_exit_bt_progress", {"status": "never_run"}),
        "result": store.get_meta("partial_exit_bt_result", None),
    })


@_core.app.route("/api/backtest/ablation/run", methods=["POST"])
@_core.owner_action("backtest_ablation_run")
def api_backtest_ablation_run():
    off = _core._research_bt_offline()
    if off:
        return off
    if _core._ablation_bt_running.is_set():
        return jsonify({"status": "already_running"})
    min_score = request.args.get("min_score", default=65.0, type=float)
    _core.threading.Thread(target=_core._run_ablation_bt_bg, args=(min_score,), daemon=True).start()
    return jsonify({"status": "started", "min_score": min_score,
                     "note": "逐一關閉EMA/半年線/RSI/MACD/量增/ADX/週線confirm 共7個評分因子各跑一次全市場回測，"
                             "量化每個因子對勝率的邊際貢獻，約為單次full_backtest的8倍時間，"
                             "背景執行，用 /api/backtest/ablation/result 查進度"})


@_core.app.route("/api/backtest/ablation/result")
def api_backtest_ablation_result():
    from state_store import store
    return jsonify({
        "progress": store.get_meta("ablation_bt_progress", {"status": "never_run"}),
        "result": store.get_meta("ablation_bt_result", None),
    })
