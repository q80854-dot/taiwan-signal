"""學習／模型端點（/api/learning/*）——2026-12-05 第 3 階段自 app.py 搬出（行為不變）。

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

__all__ = ['api_learning', 'api_learning_factor_ic', 'api_learning_ablation', 'api_learning_experiments', 'api_learning_backfill_champion_r', 'api_learning_score_calibration', 'api_learning_train', 'api_learning_backup_now', 'api_learning_compete', 'api_learning_models', 'api_learning_explain', 'api_learning_challengers', 'api_learning_promote', 'api_learning_weekly', 'api_learning_winrate', 'api_learning_weekly_decide', 'api_performance_quarters']

@_core.app.route("/api/learning")
@_core.members.owner_required
@_core.admin_auth.admin_required
@_core._shared_cache(60)     # 站主專用、內容與看的人無關；完整重算約 40 秒，1 分鐘內共用同一份（按重新整理最多晚 1 分鐘）
def api_learning():
    # ★ 2026-12-21 E13：完整重算約 40 秒，原本網頁執行緒一路陪等，策略學習頁首次只看到標題。改走 _bounded_payload：
    # 背景重算（同一時間只一份），網頁最多等 5 秒；有上一份結果就回那一份並標 stale（computed_at＝那一份算好的時間），
    # 沒有就回 503 load_pending（前端每 5 秒自動再試）。結果內容與計算方式不變。
    import req_budget as _rb
    from datetime import datetime, timedelta, timezone
    try:
        import learning

        def _build():
            out = learning.build_report()
            if isinstance(out, dict):
                out = dict(out, computed_at=datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M:%S"))
            return out
        try:
            out, lg = _core._bounded_payload("learning_report", _build, 5.0, fresh_ttl=60.0,
                                             ok=lambda v: isinstance(v, dict) and not v.get("error"))
        except _rb.Pending:
            return _core._pending_response("策略學習統計")
        if lg and isinstance(out, dict):
            out = dict(out, stale=True)
            _core._no_resp_cache()
        return jsonify(out)
    except Exception as e:
        _core.logger.error(f"api_learning: {e}", exc_info=True); return jsonify({"error": str(e)}), 500


@_core.app.route("/api/learning/factor_ic")
@_core.members.owner_required
@_core.admin_auth.admin_required
def api_learning_factor_ic():
    """站主：因子增量驗證（Rank IC/ICIR）——量化哪些因子真有預測力、哪些只是重複計分。
    純研究、不改評分；多空分開、附樣本數與 BH-FDR 顯著性。"""
    try:
        import learning
        return jsonify(learning.factor_ic_report())
    except Exception as e:
        _core.logger.error(f"api_learning_factor_ic: {e}", exc_info=True); return jsonify({"error": str(e)}), 500


@_core.app.route("/api/learning/ablation")
@_core.members.owner_required
@_core.admin_auth.admin_required
def api_learning_ablation():
    """站主：因子 ablation——逐一拿掉單一因子重訓，看樣本外淨期望 R 有沒有變差，判斷因子
    值不值得接入正式策略。純研究、walk-forward、多空分開；資料不足時誠實回報 insufficient。"""
    try:
        import learning_model
        direction = (request.args.get("direction") or "buy").strip().lower()
        if direction not in ("buy", "sell"):
            direction = "buy"
        # 12/31：逐一移除因子重訓要數十秒，改在背景算（網頁最多等 5 秒，之後回 503 load_pending、前端再試）；結果留 1 小時
        import req_budget as _rb
        try:
            out, lg = _core._bounded_payload(f"learning_ablation:{direction}",
                                             lambda: learning_model.factor_ablation(direction=direction), 5.0,
                                             fresh_ttl=3600.0, ok=lambda v: isinstance(v, dict) and not v.get("error"))
        except _rb.Pending:
            return _core._pending_response("因子移除測試")
        if lg and isinstance(out, dict):
            out = dict(out, stale=True)
            _core._no_resp_cache()
        return jsonify(out)
    except Exception as e:
        _core.logger.error(f"api_learning_ablation: {e}", exc_info=True); return jsonify({"error": str(e)}), 500


@_core.app.route("/api/learning/winrate")
@_core.members.owner_required
@_core.admin_auth.admin_required
def api_learning_winrate():
    """站主：勝率診斷（12/31）——發出的訊號與同日候選、隨機對照、被擋下的比較，拆解虧損來自哪一段。
    只讀影子紀錄、不改任何訊號。背景計算，網頁最多等 5 秒；結果留 10 分鐘。"""
    try:
        import req_budget as _rb
        import winrate_diag
        try:
            out, lg = _core._bounded_payload("learning_winrate", winrate_diag.build, 5.0, fresh_ttl=600.0,
                                             ok=lambda v: isinstance(v, dict) and v.get("ok"))
        except _rb.Pending:
            return _core._pending_response("勝率診斷")
        if lg and isinstance(out, dict):
            out = dict(out, stale=True)
            _core._no_resp_cache()
        return jsonify(out)
    except Exception as e:
        _core.logger.error(f"api_learning_winrate: {e}", exc_info=True)
        return jsonify({"error": "勝率診斷計算失敗，請稍後再試"}), 500


@_core.app.route("/api/learning/experiments")
@_core.members.owner_required
@_core.admin_auth.admin_required
def api_learning_experiments():
    """站主：預先登錄的 Challenger 影子實驗（E01 行情濾網、E02 避免追高）。只評估、不改正式訊號、
    不寫設定、不自動升級；探索期與樣本外分開回報，樣本外不足時誠實回 insufficient。"""
    try:
        import experiments
        return jsonify(experiments.report())
    except Exception as e:
        _core.logger.error(f"api_learning_experiments: {e}", exc_info=True); return jsonify({"error": str(e)}), 500


@_core.app.route("/api/learning/backfill_champion_r", methods=["POST"])
@_core.owner_action("backfill_champion_r")    # 2026-12-20 資安稽核：補 X-TS；owner_action 內含站主檢查與後台第二層密碼
def api_learning_backfill_champion_r():
    """站主：一次性回填 champion_r（Shadow 雙軌上線前就結案的候選）。只用真實訊號價位＋真實歷史
    K 棒重算，缺資料留 NULL、不猜；不改其他欄位；冪等可重跑。純研究、不碰 Champion。"""
    try:
        import shadow
        return jsonify(shadow.backfill_champion_r())
    except Exception as e:
        _core.logger.error(f"api_learning_backfill_champion_r: {e}", exc_info=True); return jsonify({"error": str(e)}), 500


@_core.app.route("/api/learning/score_calibration")
@_core.members.owner_required
@_core.admin_auth.admin_required
def api_learning_score_calibration():
    """站主：分數↔淨R 校準——規則分數提高有沒有換到更好的淨 R（Spearman＋分桶，多空分開）。
    純研究、不改評分；排除退化(bad_risk)列、誠實揭露樣本數。"""
    try:
        import learning
        return jsonify(learning.score_calibration())
    except Exception as e:
        _core.logger.error(f"api_learning_score_calibration: {e}", exc_info=True); return jsonify({"error": str(e)}), 500


@_core.app.route("/api/learning/train", methods=["POST"])      # 12/27：會寫入資料，改用 POST 並留站主操作紀錄（備份、競賽同）
@_core.owner_action("learning_train")
def api_learning_train():
    """站主：用已累積 shadow 資料訓練暖啟動勝率模型並回報評估（交叉驗證 AUC vs 規則基準、
    十分位勝率/平均 R、重要特徵）。只訓練＋評估＋存模型係數，不改即時訊號。"""
    try:
        import learning_model
        out = learning_model.train_and_eval()
        if out.get("ok"):
            _core.logger.info(f"勝率模型訓練：n={out['n']} AUC={out.get('model_auc')} "
                        f"基準(規則分數)={out.get('baseline_auc_rule_score')} 提升={out.get('auc_lift')}")
        else:
            _core.logger.info(f"勝率模型訓練略過：{out.get('reason')}（n={out.get('n')}）")
        return jsonify(out)
    except Exception as e:
        _core.logger.error(f"api_learning_train: {e}", exc_info=True); return jsonify({"error": str(e)}), 500


@_core.app.route("/api/learning/backup", methods=["POST"])
@_core.owner_action("learning_backup")
@_core.stepup.required("備份學習資料並寄出")
def api_learning_backup_now():
    """站主：立即執行一次策略學習資料備份並寄送（Gmail 優先，未設 SMTP 退回 Telegram）。
    用於「現在先備份」；每月 1 號仍會自動執行。回報就緒度與送出管道。"""
    try:
        import shadow
        ov = shadow.overview() or {}
        meta = ov.get("meta") or {}
        res = _core.job_learning_backup(send=True, force=True)
        notes = {"gmail": "已寄到 Gmail。", "telegram": "Gmail 未寄出（或未設定），已改送站主 Telegram。",
                 "failed": "Gmail 與 Telegram 都沒有送達，請看站主告警。", "busy": "剛剛已經在備份，請 1 分鐘後再試。",
                 "none": "目前沒有資料可備份。", "skipped": "本月已備份完成。", "error": "備份過程出錯，請看站主告警。"}
        return jsonify({"ok": res in ("gmail", "telegram", "skipped"), "result": res,
                        "total": meta.get("total"), "first_d": meta.get("first_d"), "last_d": meta.get("last_d"),
                        "channel": res if res in ("gmail", "telegram") else None,
                        "note": notes.get(res, "備份結果不明，請看伺服器日誌。")})
    except Exception as e:
        _core.logger.error(f"api_learning_backup_now: {e}", exc_info=True); return jsonify({"error": str(e)}), 500


@_core.app.route("/api/learning/compete", methods=["POST"])
@_core.owner_action("learning_compete")
def api_learning_compete():
    """站主：多模型競賽——同一批 shadow 資料、同一套時序 walk-forward，比較多種特徵組合／
    正則強度，產出排行榜。只評估比較，不改 champion、不自動晉升（維持暫停自動進化）。"""
    try:
        import learning_model
        # 12/31：多了對照設定，資料多時要二、三十秒：背景跑、網頁最多等 20 秒，等不到再按一次就拿得到結果
        return _core._owner_bounded("多模型競賽", "learning_compete", lambda: learning_model.run_competition())
    except Exception as e:
        _core.logger.error(f"api_learning_compete: {e}", exc_info=True); return jsonify({"error": str(e)}), 500


@_core.app.route("/api/learning/models")
@_core.members.owner_required
@_core.admin_auth.admin_required
def api_learning_models():
    """站主：模型版本管理——列出歷次訓練的版本摘要與排行榜（依 out-of-fold AUC）。"""
    try:
        import learning_model
        return jsonify(learning_model.list_model_versions())
    except Exception as e:
        _core.logger.error(f"api_learning_models: {e}", exc_info=True); return jsonify({"error": str(e)}), 500


@_core.app.route("/api/learning/explain")
@_core.members.owner_required
@_core.admin_auth.admin_required
def api_learning_explain():
    """站主：AI 決策解釋——用現行 champion 模型解釋最近一筆 shadow 訊號的各特徵貢獻。"""
    try:
        import learning_model
        return jsonify(learning_model.explain_latest())
    except Exception as e:
        _core.logger.error(f"api_learning_explain: {e}", exc_info=True); return jsonify({"error": str(e)}), 500


@_core.app.route("/api/learning/challengers")
@_core.members.owner_required
@_core.admin_auth.admin_required
def api_learning_challengers():
    """站主：半自動挑戰者評估（方案 B）——Purged+Embargo walk-forward＋獨立 holdout，排名並給
    「是否建議晉升」。只評估，不自動晉升、不影響即時訊號。"""
    try:
        import learning_model
        return jsonify(learning_model.run_challengers())
    except Exception as e:
        _core.logger.error(f"api_learning_challengers: {e}", exc_info=True); return jsonify({"error": str(e)}), 500


@_core.app.route("/api/learning/weekly")
@_core.members.owner_required
@_core.admin_auth.admin_required
def api_learning_weekly():
    """站主：每週學習摘要與提案卡（只讀，排程每週六產生）。"""
    try:
        import weekly_review
        return jsonify(weekly_review.snapshot())
    except Exception as e:
        _core.logger.warning(f"api_learning_weekly: {e}")
        return jsonify({"error": "每週學習摘要暫時無法讀取"}), 503


@_core.app.route("/api/performance/quarters")
@_core.members.owner_required
@_core.admin_auth.admin_required
def api_performance_quarters():
    """站主：每季成績單（已結案訊號的淨報酬對照 0050 含息報酬；只讀，不影響策略）。"""
    try:
        import quarter_card
        return jsonify(quarter_card.snapshot())
    except Exception as e:
        _core.logger.warning(f"api_performance_quarters: {type(e).__name__}: {e}")
        return jsonify({"error": "每季成績單暫時無法讀取", "load_failed": True}), 503


@_core.app.route("/api/learning/weekly/decide", methods=["POST"])
@_core.owner_action("weekly_decide")
def api_learning_weekly_decide():
    """站主對提案卡的決定（同意研究／不採用／改回待決定）。只記錄，不改任何策略設定。"""
    import weekly_review
    b = request.get_json(silent=True)
    b = b if isinstance(b, dict) else {}
    try:
        return jsonify(weekly_review.decide(str(b.get("id") or "")[:20], str(b.get("status") or "")))
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        _core.logger.warning(f"api_learning_weekly_decide: {e}")
        return jsonify({"error": "決定沒有存成功，請再按一次"}), 503


@_core.app.route("/api/learning/promote", methods=["POST"])
@_core.members.owner_required
@_core.admin_auth.admin_required
@_core.audit_kept("learning_promote")
@_core.stepup.required("採用新的學習模型")
def api_learning_promote():
    """站主手動採用某挑戰者為新 champion（方案 B）。需通過資料關卡才會寫入；champion 僅供 shadow
    平行記錄與解釋，不影響即時訊號。CSRF：需 X-TS 標頭。"""
    if request.headers.get("X-TS") != "1":
        return jsonify({"error": "請求來源不正確"}), 403
    try:
        import learning_model
        data = _core.request_safety.json_body()
        cid = data.get("config_id")
        cid = cid.strip() if isinstance(cid, str) else ""
        eid = data.get("evaluation_id")
        eid = eid.strip() if isinstance(eid, str) else ""
        if not cid:
            return jsonify({"error": "config_id 必填"}), 400
        if not eid:     # 2026-12-20 審查 M05：採用必須綁定站主看過的那份評估
            return jsonify({"error": "缺少評估編號，請先按「挑戰者評估」看完結果再採用"}), 400
        out = learning_model.promote_champion(cid, evaluation_id=eid)
        if out.get("ok"):
            return jsonify(out), 200
        return jsonify(out), (409 if out.get("code") in ("stale_evaluation", "busy") else 400)
    except Exception as e:
        _core.logger.error(f"api_learning_promote: {e}", exc_info=True); return jsonify({"error": "採用失敗"}), 500
