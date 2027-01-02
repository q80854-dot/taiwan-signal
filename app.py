"""
app.py — Flask 主應用 v1.2
修正：改用 send_from_directory 繞過 Jinja2 解析 dashboard.html
"""
import sys, os, signal, logging, threading, warnings
from datetime import datetime, timezone, timedelta

# ★ 2026-11-12 可觀測性：yfinance 內部對 pandas 3.x 的 inplace 棄用警告，每次抓價噴約 12 行，
# 全市場掃描時每秒數十行，把真正的錯誤（掃描崩潰、結算失敗）完全淹沒在日誌裡。
# 只過濾「yfinance 模組發出、訊息為 inplace 棄用」這一類，我們自己程式碼的警告照常顯示。
# ★ 2026-12-03：yfinance 匯入時會在過濾清單最前面插入 filterwarnings('default', DeprecationWarning, '^yfinance')，
# 蓋掉先設的忽略規則（正式站日誌仍每檔噴 12 行）。所以先匯入 yfinance，再把忽略規則插到最前面。
try:
    import yfinance as _yf_for_warnings  # noqa: F401
except Exception:
    pass
warnings.filterwarnings("ignore", message=r"The inplace keyword in DataFrame\.\w+ is deprecated",
                        module=r"yfinance")
from flask import Flask, Response, jsonify, request, send_from_directory
from flask import g as _flask_g
from config import SYSTEM, TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID, TELEGRAM_FREE_CHANNEL

logging.basicConfig(
    level=getattr(logging, SYSTEM["log_level"], logging.INFO),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

# ★ 2026-10-10：資料來源連線檢測——在任何對外抓取之前包住 requests.get/post 計時記錄
try:
    import source_health
    source_health.install()
except Exception as _e:
    logger.warning(f"source_health 啟用失敗：{_e}")


# ★ 2026-10-06：日誌一律遮蔽 Telegram Bot Token（原本 Webhook 網址會連 token 一起寫進日誌）
import re as _re
import redact
import request_safety
import intraday_access  # 2026-12-22 盤中即時資料只給站主
import research_access  # 2026-12-26 研究級來源只給站主（OWNER-1226-DATA-SCOPE）
class _RedactFilter(logging.Filter):
    """日誌遮蔽：規則在 redact.py（12/27 起與告警共用，另涵蓋環境變數裡的金鑰值與連線字串）。"""
    def _clean(self, s):
        return redact.text(s, "<redacted>")

    def filter(self, record):
        try:
            msg = record.getMessage()
            clean = self._clean(msg)
            if clean != msg:
                record.msg = clean
                record.args = ()
            # 12/06 Codex 審查：logger.exception／exc_info=True 附上的 traceback 也會印出例外訊息裡的網址金鑰。
            # 先把例外格式化成文字並遮蔽，放進 exc_text（Formatter 看到已有 exc_text 就直接沿用、不再重新格式化）。
            if record.exc_info and not record.exc_text:
                record.exc_text = logging.Formatter().formatException(record.exc_info)
            if record.exc_text:
                record.exc_text = self._clean(record.exc_text)
            if record.stack_info:
                record.stack_info = self._clean(record.stack_info)
        except Exception:
            pass
        return True
for _h in logging.getLogger().handlers:
    _h.addFilter(_RedactFilter())

TEMPLATE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "templates")
app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 256 * 1024     # 請求內容上限 256KB，避免被塞超大請求
app.config["JSON_AS_ASCII"] = False

# ★ 2026-12-03 速度稽核：大盤廣度、排行榜、重大訊息、未登入首頁彙總這幾支「每個人看到都一樣」的公開 API，
# 原本每個請求都從全市場約 2300 檔重算一次（同時有人開首頁時一起卡 30 秒以上）。這裡把成功的回應存幾十秒，
# 同一時間只讓一個請求去算（single-flight），其他請求等它算完直接拿結果。只用在不看登入者身分、
# 不帶查詢參數的端點；失敗（非 200）不快取。
import functools as _functools
_RESP_CACHE: dict = {}
_RESP_LOCKS: dict = {}
_RESP_GUARD = threading.Lock()


def _args_key() -> tuple:
    """查詢參數的快取鍵：依名稱排序，同名的多個值保留原始順序（2026-12-06 V2 W04）。"""
    return tuple((k, tuple(request.args.getlist(k))) for k in sorted(request.args.keys()))


def _no_resp_cache():
    """★ 2026-12-20 載入效能：這一次的回應是「背景還在抓、先回已存的舊資料」或「暫時讀不到」，
    兩層回應快取（_shared_cache 與 protect）都不留，下一個請求就拿背景抓好的新資料。"""
    try:
        from flask import g as _g
        _g._rc_nocache = True
    except Exception:
        pass
    try:
        protect.skip_shared_cache()
    except Exception:
        pass


def _mark_stale():
    """★ 2026-12-22：這一次回的是「沿用上一份成功的資料」（stale）。除了不進兩層回應快取（_no_resp_cache），
    另由 _stale_header（after_request）在 2xx 回應加 X-Data-Stale: 1——mem_watch 的延遲統計據此分出 2xx_stale
    （大於 256KB 的回應不掃內文，只能靠這個標頭），站外工具也不用解析 JSON 就知道是舊資料。"""
    try:
        from flask import g as _g
        _g._data_stale = True
    except Exception:
        pass
    _no_resp_cache()


def _stale_header(resp):
    try:
        from flask import g as _g
        if getattr(_g, "_data_stale", False) and 200 <= resp.status_code < 300:
            resp.headers["X-Data-Stale"] = "1"
    except Exception:
        pass
    return resp


def _no_resp_cache_flag() -> bool:
    try:
        from flask import g as _g
        return bool(getattr(_g, "_rc_nocache", False))
    except Exception:
        return False


_RESP_CACHE_MAX_BYTES = 40 * 1024 * 1024      # 12/27：原本只限筆數；帶大量不同參數時記憶體會一直長


def _resp_cache_trim():
    """共用回應快取的總大小上限：超過就從最舊的開始丟，直到剩一半。"""
    items = list(_RESP_CACHE.items())
    total = sum(len(v[1]) for _, v in items)
    if total <= _RESP_CACHE_MAX_BYTES:
        return
    for k, v in sorted(items, key=lambda kv: kv[1][0]):
        _RESP_CACHE.pop(k, None)
        total -= len(v[1])
        if total <= _RESP_CACHE_MAX_BYTES // 2:
            return


def _says_failed(rv) -> bool:
    """回應內容是不是 {"ok": false, …}。12/31：沒有 "ok" 這個字的不必解析（原本每份大回應要解析兩次）。"""
    if not rv.is_json or b'"ok"' not in rv.get_data():
        return False
    j = rv.get_json(silent=True)
    return isinstance(j, dict) and j.get("ok") is False


def _shared_cache(ttl: float):
    def deco(fn):
        name = (fn.__module__, fn.__qualname__)      # 不同模組的同名函式不共用（2026-12-06 V2 W04）

        def _hit(key, now):
            hit = _RESP_CACHE.get(key)
            if hit and now - hit[0] < ttl:
                return Response(hit[1], status=200, mimetype=hit[2], headers=hit[3])
            return None

        @_functools.wraps(fn)
        def wrapper(*a, **kw):
            import time as _t
            # 鍵包含查詢參數（不同市場／排序各自一份）；路徑參數也一併納入。
            # 2026-12-06 V2 W04（TS-001）：原本把參數串成 "k=v&k=v" 字串，值裡含 & 或 = 時
            # 不同請求會得到同一個鍵（?a=1&b=2 與 ?a=1%26b%3D2）。改成結構化 tuple，名稱與值各自是一個元素。
            # 只排序參數名稱；同名多值保留原始順序（端點多用 .get() 取第一個值，?a=2&a=1 與 ?a=1&a=2 結果不同）。
            # ★ 2026-12-22：盤中即時資料只給站主 → 內容可能依看的人不同，鍵加上「看不看得到」
            key = (name, repr(a), tuple((k, repr(v)) for k, v in sorted(kw.items())), _args_key(), intraday_access.role_tag())
            rv = _hit(key, _t.time())
            if rv is not None:
                return rv
            # 2026-12-06 V2 W04（TS-002）：原本鎖表超過 512 就整表 clear()，正在計算中的鎖會被清掉，
            # 同 key 的下一個請求拿到新鎖而重複計算。改成引用計數：有人在用才留著，最後一個用完就移除，
            # 鎖表大小永遠等於「目前在途的不同 key 數」，不需要上限也不會清掉別人正在用的鎖。
            with _RESP_GUARD:
                ent = _RESP_LOCKS.get(key)
                if ent is None:
                    ent = _RESP_LOCKS[key] = [threading.Lock(), 0]
                ent[1] += 1
            try:
                # ★ 2026-12-27：等別人算同一份資料有上限（規則與 protect 相同，見 protect.wait_fill）
                old = _RESP_CACHE.get(key)
                old = old if old and _t.time() - old[0] < ttl + protect.FILL_STALE_MAX else None
                if protect.wait_fill(ent[0], old is not None):
                    try:
                        return _compute(key, a, kw)
                    finally:
                        ent[0].release()
                if old is None:
                    return protect.busy_pending()
                _no_resp_cache()               # 上一份不再放進快取（不會越用越舊）
                return protect.stale_headers(Response(old[1], status=200, mimetype=old[2], headers=old[3]), old[0])
            finally:
                with _RESP_GUARD:
                    ent[1] -= 1
                    if ent[1] <= 0 and _RESP_LOCKS.get(key) is ent:
                        _RESP_LOCKS.pop(key, None)

        wrapper._shared_cache_ttl = ttl      # 2026-12-06 V2 W01／W04：路由政策表用來辨識哪些端點有共用快取

        def _compute(key, a, kw):
            import time as _t
            rv = _hit(key, _t.time())
            if rv is not None:
                return rv
            rv = app.make_response(fn(*a, **kw))
            if (rv.status_code == 200 and not rv.direct_passthrough and "Set-Cookie" not in rv.headers
                    and not _no_resp_cache_flag()                 # 2026-12-20：沿用舊資料的回應不共用（見 _no_resp_cache）
                    and not _says_failed(rv)):   # 2026-12-04：失敗結果不共用
                if len(_RESP_CACHE) > 256:
                    # 2026-12-03 資安稽核：原本整張清空——匿名者帶 300 個不同查詢參數就能把站主
                    # /api/learning（重算約 40 秒）等快取一起洗掉。改成先清過期、再清最舊的一半。
                    _now = _t.time()
                    for _k in [k for k, v in list(_RESP_CACHE.items()) if _now - v[0] > 600]:
                        _RESP_CACHE.pop(_k, None)
                    if len(_RESP_CACHE) > 256:
                        for _k, _ in sorted(list(_RESP_CACHE.items()), key=lambda kv: kv[1][0])[:128]:
                            _RESP_CACHE.pop(_k, None)
                hdr = [(k, v) for k, v in rv.headers.items()
                       if k.lower() not in ("content-length", "content-type", "set-cookie", "x-data-stale")]   # 12/22：stale 標頭不隨快取重播
                _RESP_CACHE[key] = (_t.time(), rv.get_data(), rv.mimetype, hdr)
                _resp_cache_trim()
            return rv
        return wrapper
    return deco


# 2026-10-07：指標算不出來時（例如新上市 ETF 的 K 線不足）會產生 NaN，Python 會把它輸出成 JSON 裡的
# 「NaN」，但那不是合法 JSON，瀏覽器 JSON.parse 會直接失敗，整個個股頁就變成「沒有任何資料」
# （00631L、0050 就是這樣）。這裡全站統一把 NaN／無限大轉成 null。
import math as _math
from flask.json.provider import DefaultJSONProvider as _DJP


def _json_clean(o):
    if isinstance(o, float):
        return o if _math.isfinite(o) else None
    if isinstance(o, dict):
        return {k: _json_clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_json_clean(v) for v in o]
    try:                                    # numpy 純量（float32 等）
        import numpy as _np
        if isinstance(o, _np.generic):
            return _json_clean(o.item())
        if isinstance(o, _np.ndarray):
            return _json_clean(o.tolist())
    except Exception:
        pass
    return o


class _SafeJSONProvider(_DJP):
    def dumps(self, obj, **kwargs):
        # 12/31 效能：原本每個回應都先用 Python 整份複製一次來找 NaN（雷達、績效這種大回應要 5～9 毫秒）。
        # 改成先直接輸出；遇到 NaN／無限大（ValueError）或 numpy 型別（TypeError）才走原本的清理，輸出內容相同。
        if "allow_nan" not in kwargs:
            try:
                return super().dumps(obj, allow_nan=False, **kwargs)
            except (ValueError, TypeError):
                pass
        return super().dumps(_json_clean(obj), **kwargs)


app.json = _SafeJSONProvider(app)

def _slot_done_finalized(v):
    """08:20 場次完成標記能否當成「已定案」：2026-12-06 NEW-04 起，掃描跑完但定案未完成（入帳失敗／推播未走完）時
    標記帶 final_state（非 done），不可當成已定案；沒有 final_state 的舊標記照舊。回傳原值或 None。"""
    if not isinstance(v, dict):
        return None
    return v if v.get("final_state") in (None, "done") else None


def _final_rechecking(read, today: str, now) -> bool:
    """NEW-05：08:55 備援記了「待複查」或定案狀態待續做，且還在定案時窗內（至 09:30）→ 仍在處理中，
    首頁不顯示「沒完成」、心跳不報 finalize_missing（Codex R1#9）。read(key) 回 meta 值或 None。"""
    try:
        from scheduled_jobs import _final_window_end_dt
        if now > _final_window_end_dt(now):
            return False
        st = read(f"consensus_state:{today}")
        if isinstance(st, dict) and st.get("state") in ("decided", "persist_failed", "pending_push"):
            return True
        return isinstance(read(f"consensus_recheck:{today}"), dict)
    except Exception:
        return False


# ── 排程工作本體在 scheduled_jobs.py（2026-12-05 拆分）；這裡重新匯出同名，供路由、站主端點與既有測試使用 ──
# （_overdue_prev 不匯出：它在 scheduled_jobs 內以 global 重新綁定，這裡的副本會過期。）
from scheduled_jobs import (  # noqa: F401
    BackgroundScheduler, CronTrigger, EVENT_JOB_ERROR, EVENT_JOB_MISSED, pytz, TZ_TAIPEI, scheduler, SCHEDULER_OK,
    job_morning_brief, _REPORT_AI_RETRY_MIN, _REPORT_LABEL, _REPORT_PART_LIMIT, _tg_len, _clusters, _split_report, _push_report_tg, _resume_report_ai_retry, _resend_unsent, _tell_owner_or_keep, _mark_planned_restart, _UNSENT, _schedule_report_ai_retry, _schedule_report_ai_retry_inner,
    _report_ai_retry, _report_ai_gave_up, _tw_market_closed_today, job_premarket_report, job_postmarket_report, job_report_boot_catchup, job_prune_ohlcv_hourly,
    job_weekly_review, job_fallback_recon, _check_accuracy, accuracy_boot_catchup, job_prune_finmind_persist, job_rescale_open_once, job_premarket_cache_refresh, job_daily_scan, _warm_scan_events, _check_scan_inputs, job_premarket_scan,
    _ADDON_RETRY_MAX, job_addon_scan, job_addon_watchdog, _ADDON_SLOTS, _addon_catchup_slots, job_addon_boot_catchup,
    job_consensus_fallback, job_final_boot_catchup, _final_catchup_action, _final_recheck_needed, _scan_lease_busy, _autoretry_run, _autoretry_verify, _mem_hold, _host_defer, _arrivals_kick, _reclaim_old_bars, _reclaim_loaded, _mem_relief_failed, wire_memory_relief, _final_window_end_dt, _schedule_notice_retry, job_notice_retry, _consensus_enabled, _schedule_done_reread, job_consensus_done_reread,
    job_intraday_check, _append_index_series, _merge_index_last, _INDEX_LAST_LOCK, job_index_tick, job_index_backfill, read_index_intraday, _INDEX_SERIES_LOCK, _take_snapshot, _auction_keeps_old, _MIS_LOW, _mis_low_check, _snapshot_users_ok, _hot_alerts_kick,
    job_intraday_snapshot, job_hot_quotes, _hot_base_pairs, _hot_base_refresh, _hot_base_pairs_read, _hot_base_pairs_status, _hot_site_watchlist, _hot_holiday, _hot_seed_pool, _final_bars_today, _close_seen_update, _backfill_final_bars, job_final_bars, job_finmind_warm, _OFFHOURS_LAST,
    _offhours_skip, job_warm_instrument, job_warm_research_maps, job_watch_ohlcv_warm_offhours, _BACKUP_GMAIL_MAX_BYTES, _BACKUP_MAX_TRIES,
    _backup_last_err, _backup_smtp_configured, _zip_backup, _smtp_err_text, _send_backup_email, job_learning_backup,
    _backup_mark_done, job_learning_backup_boot, _PRIVATE_JOBS, _job_failed, _job_failed_repeat, job_econ_warm, job_macro_official, job_calendar, job_etf_official, job_market_overview_warm,
    job_llm_usage_flush, job_op_confirm_sweep, job_order_desk, job_order_desk_close, job_desk_alerts, job_security_check, job_security_learn, job_security_weekly, job_vuln_watch, job_release_origin, job_security_boot, job_world_warm, job_market_extras, job_research_snapshot, job_research_snapshot_boot, job_data_engine, job_data_engine_audit,
    job_refresh_universe_if_stale, _keep_sector_index, job_official_bars_backfill, job_revenue_backfill, job_gap_repair, job_price_ranks, job_typhoon_watch, job_freshness_poll, job_freshness_quick, _alert_overdue,
    _other_jobs_running, _drain_jobs,
    job_privacy_purge, _HOLIDAY_CAL_ALERT_TTL, _HOLIDAY_CAL_SENT, _check_holiday_calendar, job_daily_health_report, job_twse_alt_probe, job_member_events, job_member_close, job_member_notify, job_collect_inst, _BRIEF_KEY, _brief_hold, _brief_take, job_inst_recheck, job_inst_fix_once, job_refresh_universe,
    _last_scan_tpe_date, _close_scan_done, _SCAN_AUTORETRY_MAX, _try_autoretry_scan, job_unpushed_boot_check,
    job_scan_boot_catchup, job_shadow_resolve, job_scan_watchdog, job_pre_scan_restart, _HEALTH_WATCH_KEY,
    _HEALTH_ALERT_THROTTLE_SEC, _HEALTH_WARN_RENOTIFY_SEC, _notify_owner, _notify_owner_now, _alert_once, _when, _on_job_error, _MISSED_QUIET,
    _on_job_missed, _on_job_max_instances, _restart_notice_due, job_boot_restart_notice, job_health_watch, _scheduler_tick,
    _past_deadline, _sync_report_latest, _watchdog_busy_recheck, _REPORT_DEADLINE_MIN, _WATCHDOG_RECHECK_MAX,
    _report_gate_key, _report_version, _report_db_retry, _report_gate_error_alert, _report_ledger_items, _report_ledger_on, _build_report_for_push, _report_snap_key, _report_seg_no,
    _report_ledger_plan, _report_ledger_start, _report_gap, _report_ledger_process, _report_window, _report_retry_one,
    job_report_delivery_retry, _report_expired_after_claim, _report_seconds_left, _report_unclear_expired,
    _report_deadline_at, _report_deadline_ts, _bounded, _alert_owner_bounded, _report_db_call, _report_late_commit,
)


def job_positions_warm():
    """2026-12-04 速度：盤中每 4 分鐘先算一次部位頁、再讀一次會員自選股的日 K（讓這些日 K 快取保持在 5 分鐘有效期內），
    會員打開部位頁、自選股卡片時不必等 Yahoo 補當天 K 線（12/04 實測 6.6～7.3 秒）。只在盤中跑；失敗只寫 log，下一輪再試。"""
    import realtime
    if not realtime.market_open():
        return
    try:
        import req_budget as _rb
        _rb.run("positions", _rb.web_job(_positions_refresh), 120.0)     # 1/2：和網頁共用同一個工作，不會各算一份
    except Exception as e:
        logger.warning(f"job_positions_warm: {type(e).__name__}: {e}")
    try:                                              # 會員自選股卡片用的日 K（全站去重，最多 80 檔）
        members.warm_watch_ohlcv(80)
    except Exception as e:
        logger.warning(f"job_positions_warm watchlist: {e}")


def setup_scheduler():
    if not SCHEDULER_OK: return
    # 2026-12-05 拆分後排程器物件在 scheduled_jobs，同一程序內只有一個。直接執行 `python app.py` 時，
    # health.py 的 `import app` 會讓本檔以 app 模組名再跑一次 create_app()；已在執行就不重複註冊／啟動。
    if getattr(scheduler, "running", False):
        logger.info("排程器已在執行，略過重複設定")
        return
    # ★ 2026-11-11：測試環境不啟動背景排程器。app 於 import 時即 create_app()，排程器的 boot/
    # interval 暖機工作（market_overview_warm、market_extras、finmind_warm 等）會在數十秒後觸發，
    # 與測試並行時會呼叫到測試 monkeypatch 的函式（如 fetch_valuation_map），污染斷言計數，
    # 造成 test_watchlist_views 等間歇性 CI flake（本機無外網不易重現）。pytest 在 sys.modules 中
    # 必有 'pytest'，據此關閉；正式部署（gunicorn）不受影響。
    import sys as _sys
    if "pytest" in _sys.modules or os.getenv("DISABLE_SCHEDULER") == "1":
        logger.info("偵測到測試環境（pytest）或 DISABLE_SCHEDULER=1，略過背景排程器啟動")
        return
    # ★ 新增：2026-09-24——早盤前K線快取更新+完整性檢查，見 job_premarket_cache_refresh()
    # 說明。排在 08:00，早於 08:45 的早盤摘要與 09:00 開盤，晚於前一天收盤資料在
    # yfinance 定案的時間。
    scheduler.add_job(job_premarket_cache_refresh, CronTrigger(hour=8, minute=0, day_of_week="mon-fri", timezone=TZ_TAIPEI), id="premarket_cache_refresh", replace_existing=True, misfire_grace_time=600)
    scheduler.add_job(job_premarket_scan,   CronTrigger(hour=8,  minute=20, day_of_week="mon-fri", timezone=TZ_TAIPEI), id="premarket_scan",   replace_existing=True, max_instances=1, coalesce=True,
                      misfire_grace_time=120)   # ★ 2026-12-03（SRE）：預設 1 秒寬限，執行緒池稍塞就會整場漏跑；120 秒仍遠早於 08:55 備援
    # ★ 2026-11-29 一天 5 次正式掃描：06:00（美股收盤後）、18:30（三大法人公布後）、22:00（融資公布後）補發掃描，
    # 各自 50 分鐘後看門狗補跑一次。08:20 盤前與 16:30 盤後維持原排程。
    # ★ 2026-11-30：08:20 綜合定案沒完成時，08:55 用已存候選備援定案
    scheduler.add_job(job_consensus_fallback, CronTrigger(hour=8, minute=55, day_of_week="mon-fri", timezone=TZ_TAIPEI),
                      id="consensus_fallback", replace_existing=True, max_instances=1, coalesce=True, misfire_grace_time=240)
    for _slot, _h, _m, _wh, _wm in (("0600", 6, 0, 6, 50), ("1830", 18, 30, 19, 20), ("2200", 22, 0, 22, 50)):
        scheduler.add_job(job_addon_scan, CronTrigger(hour=_h, minute=_m, day_of_week="mon-fri", timezone=TZ_TAIPEI),
                          args=[_slot], id=f"addon_scan_{_slot}", replace_existing=True, max_instances=1, coalesce=True,
                          misfire_grace_time=1800)
        scheduler.add_job(job_addon_watchdog, CronTrigger(hour=_wh, minute=_wm, day_of_week="mon-fri", timezone=TZ_TAIPEI),
                          args=[_slot], id=f"addon_watchdog_{_slot}", replace_existing=True, max_instances=1, coalesce=True,
                          misfire_grace_time=1800)
    scheduler.add_job(job_morning_brief,    CronTrigger(hour=8,  minute=45, day_of_week="mon-fri", timezone=TZ_TAIPEI), id="morning_brief",    replace_existing=True, misfire_grace_time=300)
    # ★ 新增：2026-10-16——每日盤前報告 08:35（早於 08:45）、盤後報告 21:35（晚於 21:30），見 job_*_report()
    scheduler.add_job(job_premarket_report,  CronTrigger(hour=8,  minute=35, day_of_week="mon-fri", timezone=TZ_TAIPEI), id="premarket_report",  replace_existing=True, max_instances=1, coalesce=True, misfire_grace_time=1800)
    scheduler.add_job(job_postmarket_report, CronTrigger(hour=21, minute=35, day_of_week="mon-fri", timezone=TZ_TAIPEI), id="postmarket_report", replace_existing=True, max_instances=1, coalesce=True, misfire_grace_time=1800)
    # ★ 新增：2026-09-16——盤中安全網，查已追蹤訊號是否到價，見 job_intraday_check() 說明。
    # ★ 調整：2026-09-19——使用者反映盤中只查4次（10/11/12/13點整）太少、涵蓋不到
    # 9:00-10:00開盤這一小時、也涵蓋不到13:00-13:30收盤前這半小時，而且兩次檢查
    # 間隔長達1小時，反應太慢。改成 09:00-13:30 全交易時段每30分鐘查一次（共10次：
    # 9:00/9:30/10:00/10:30/11:00/11:30/12:00/12:30/13:00/13:30），完整涵蓋開盤到
    # 收盤。這仍然只是「現價 vs 已追蹤訊號的SL/TP」輕量比對（通常<5檔），不是重新
    # 掃描全市場找新訊號——為什麼不能在盤中重新掃描找新訊號，見 scanner.py
    # check_intraday_price_alerts() 開頭的說明。
    scheduler.add_job(job_intraday_check,   CronTrigger(hour="9-13", minute="*", day_of_week="mon-fri", timezone=TZ_TAIPEI), id="intraday_check", replace_existing=True, max_instances=1, coalesce=True)
    # 2026-12-30：由整分第 0 秒改到第 22 秒（12/30 日誌：整分送出的 MIS 請求常整批逾時；也避開 :00 到價檢查、:07 指數、:15 熱報價）
    scheduler.add_job(job_intraday_snapshot, CronTrigger(hour="9-13", minute="*/5", second=22, day_of_week="mon-fri", timezone=TZ_TAIPEI), id="intraday_snapshot", replace_existing=True, max_instances=1, coalesce=True)
    # 2026-12-09 站主核准「盤中即時報價 30 秒內」：重點清單（畫面要求的代號最多 100 檔＋進行中訊號與站主自選股最多 50 檔，每輪最多 150 檔）
    # 每 30 秒更新（:15、:45 秒，錯開每分鐘 :00 的到價檢查與 :07、:37 的指數取點；工作內只在 09:00～13:24:30 交易日執行）
    scheduler.add_job(job_hot_quotes, CronTrigger(hour="9-13", minute="*", second="15,45", day_of_week="mon-fri", timezone=TZ_TAIPEI), id="hot_quotes", replace_existing=True, max_instances=1, coalesce=True, misfire_grace_time=10)
    # 2026-12-08 今日分時即時化：每分鐘取一次指數（站主原選每 20 秒，同日 MIS 限流後改回每分鐘；加權＋櫃買合併 1 個 MIS 請求，走全域節流與斷路）
    # 2026-12-16 站主核准改為每 30 秒嘗試取點（每分鐘 :07、:37 秒：避開 :00 的到價檢查與 5 分鐘快照、:15／:45 的熱報價同時啟動），
    # 每分鐘多 1 個 MIS 請求；分時線仍每分鐘一點（同分鐘以較新取點為準）。上一輪未完成（max_instances=1）或延遲超過 15 秒時該輪略過
    scheduler.add_job(job_index_tick, CronTrigger(hour="9-13", minute="*", second="7,37", day_of_week="mon-fri", timezone=TZ_TAIPEI), id="index_tick", replace_existing=True, max_instances=1, coalesce=True, misfire_grace_time=15)
    # 2026-12-08 站主「沒抓到的部分補齊」：收盤後用證交所官方每 5 秒指數把今日分時整條換掉（13:40～15:50，工作內判斷時間與是否已完成）
    scheduler.add_job(job_index_backfill, CronTrigger(hour="13-15", minute="*/10", second=20, day_of_week="mon-fri", timezone=TZ_TAIPEI), id="index_backfill", replace_existing=True, max_instances=1, coalesce=True)
    scheduler.add_job(job_final_bars, CronTrigger(hour="13-16", minute="*/10", day_of_week="mon-fri", timezone=TZ_TAIPEI), id="final_bars", replace_existing=True, max_instances=1, coalesce=True)
    scheduler.add_job(job_market_extras, CronTrigger(hour="8,17,21", minute=45, day_of_week="mon-fri", timezone=TZ_TAIPEI), id="market_extras", replace_existing=True, max_instances=1, coalesce=True)
    scheduler.add_job(job_finmind_warm, CronTrigger(hour="8,14,15,16,17,18,20,22", minute=50, day_of_week="mon-fri", timezone=TZ_TAIPEI), id="finmind_warm", replace_existing=True, max_instances=1, coalesce=True)
    # 2026-11-13：研究用官方資料每日快照（盤後 18:40，避開 16:10～17:30 掃描時段）
    scheduler.add_job(job_research_snapshot, CronTrigger(hour=18, minute=40, day_of_week="mon-fri", timezone=TZ_TAIPEI), id="research_snapshot", replace_existing=True, max_instances=1, coalesce=True, misfire_grace_time=3 * 3600)
    # 2026-12-08 站主核准 PR #233 的上線前置：開機 150 秒後跑一次股數契約唯讀對帳，結果寫進日誌（只 SELECT）
    import qty_audit
    scheduler.add_job(qty_audit.run_boot_audit, "date", run_date=datetime.now(TZ_TAIPEI) + __import__("datetime").timedelta(seconds=150), id="qty_audit_boot", replace_existing=True)
    scheduler.add_job(job_research_snapshot_boot, "date", run_date=datetime.now(TZ_TAIPEI) + __import__("datetime").timedelta(seconds=300), id="research_snapshot_boot", replace_existing=True)
    scheduler.add_job(job_finmind_warm, "date", run_date=datetime.now(TZ_TAIPEI) + __import__("datetime").timedelta(seconds=90), id="finmind_warm_boot", replace_existing=True)
    scheduler.add_job(job_market_extras, "date", run_date=datetime.now(TZ_TAIPEI) + __import__("datetime").timedelta(seconds=45), id="market_extras_boot", replace_existing=True)
    # 12/26 資料引擎階段 2（只記錄、預設關閉；見 engine/__init__.py）。不寫正式資料表，掃描與網頁都不讀它的結果
    from engine import observe as _eng, prof as _prof
    if _eng.enabled():
        from engine.catalog import SLOTS as _slots
        for _s in _slots:
            scheduler.add_job(job_data_engine, CronTrigger(hour=int(_s[:2]), minute=57 if _s == "2250" else int(_s[2:]), day_of_week="mon-sat", timezone=TZ_TAIPEI), args=[_s], id=f"data_engine_{_s}", replace_existing=True, max_instances=1, coalesce=True, misfire_grace_time=1800)
        scheduler.add_job(job_data_engine_audit, CronTrigger(hour="0-5", minute="11,41", timezone=TZ_TAIPEI), id="data_engine_audit", replace_existing=True, max_instances=1, coalesce=True)
    if _prof.enabled():
        logging.getLogger("apscheduler.executors.default").addFilter(_prof.quiet)      # 每 10 秒一次的「開始／完成」不寫日誌
        scheduler.add_job(_prof.tick, "interval", seconds=10, id="data_engine_prof", replace_existing=True, max_instances=1, coalesce=True)
    # 全球市場看板：全球/美股在台灣晚上到清晨才交易，所以不分平日假日、全天每 10 分鐘預熱一次；開機後 75 秒先暖一次。
    scheduler.add_job(job_world_warm, "interval", minutes=10, id="world_warm", replace_existing=True, max_instances=1, coalesce=True)
    # ★ 12/05 稽核 F-06：AI 用量暫存（資料庫暫時讀寫失敗時留在記憶體）每 5 分鐘補寫；沒有暫存時不碰資料庫
    scheduler.add_job(job_llm_usage_flush, "interval", minutes=5, id="llm_usage_flush", replace_existing=True, max_instances=1, coalesce=True)
    scheduler.add_job(job_op_confirm_sweep, "interval", minutes=5, id="op_confirm_sweep", replace_existing=True, max_instances=1, coalesce=True)
    # 12/31 下單台（模擬券商，預設關閉）：08:20 定案與 08:55 備援各看一次；同一個訊號只處理一次
    scheduler.add_job(job_order_desk, CronTrigger(hour=8, minute="42,58", day_of_week="mon-fri", timezone=TZ_TAIPEI), id="order_desk", replace_existing=True, max_instances=1, coalesce=True, misfire_grace_time=600)
    scheduler.add_job(job_desk_alerts, "interval", seconds=60, id="desk_alerts", replace_existing=True, max_instances=1, coalesce=True)
    scheduler.add_job(job_order_desk_close, CronTrigger(hour=14, minute=37, second=20, day_of_week="mon-fri", timezone=TZ_TAIPEI), id="order_desk_close", replace_existing=True, max_instances=1, coalesce=True, misfire_grace_time=3600)
    # 12/27 資安自我檢查（站主）：每天清晨一次，上線後 10 分鐘再一次；只讀、不連外
    scheduler.add_job(job_security_check, CronTrigger(hour=5, minute=26, timezone=TZ_TAIPEI), id="security_check", replace_existing=True, max_instances=1, coalesce=True, misfire_grace_time=6 * 3600)
    # 弱點比對：只送套件名稱與版本到 OSV.dev（免金鑰、有逾時），查不到就標「今天沒查到」
    scheduler.add_job(job_vuln_watch, CronTrigger(hour=5, minute=29, timezone=TZ_TAIPEI), id="vuln_watch", replace_existing=True, max_instances=1, coalesce=True, misfire_grace_time=6 * 3600)
    # 升級來源核對：只讀 GitHub 公開資料；這一版有結論後就不再連線
    scheduler.add_job(job_release_origin, "interval", minutes=20, id="release_origin", replace_existing=True, max_instances=1, coalesce=True)
    # 資安觀察：計數寫入與平常值；週日 10:33 一頁週報（只給站主），之後 3 次只補送沒送成功的
    scheduler.add_job(job_security_learn, "interval", minutes=10, id="security_learn", replace_existing=True, max_instances=1, coalesce=True)
    scheduler.add_job(job_security_weekly, CronTrigger(day_of_week="sun", hour="10,13,16,19", minute=33, timezone=TZ_TAIPEI), id="security_weekly", replace_existing=True, max_instances=1, coalesce=True, misfire_grace_time=6 * 3600)
    scheduler.add_job(job_security_boot, "date", run_date=datetime.now(TZ_TAIPEI) + __import__("datetime").timedelta(seconds=600), id="security_boot", replace_existing=True, misfire_grace_time=3600)
    # ★ 2026-11-06（載入加速）：大盤總覽每 4 分鐘背景預熱（快取 TTL 300s），避免 /api/state 冷抓卡頓。
    scheduler.add_job(job_market_overview_warm, "interval", minutes=4, id="market_overview_warm", replace_existing=True, max_instances=1, coalesce=True)
    scheduler.add_job(job_market_overview_warm, "date", run_date=datetime.now(TZ_TAIPEI) + __import__("datetime").timedelta(seconds=50), id="market_overview_warm_boot", replace_existing=True)
    scheduler.add_job(job_world_warm, "date", run_date=datetime.now(TZ_TAIPEI) + __import__("datetime").timedelta(seconds=75), id="world_warm_boot", replace_existing=True)
    # 財經日曆：每 30 分鐘預熱一次（FMP 免費版有每日次數上限，快取 1 小時、預熱頻率保守）＋開機後 90 秒暖一次。
    scheduler.add_job(job_learning_backup, CronTrigger(day=1, hour=18, minute=20, timezone=TZ_TAIPEI), id="learning_backup", replace_existing=True, misfire_grace_time=6 * 3600, coalesce=True, max_instances=1)
    scheduler.add_job(job_learning_backup_boot, "date", run_date=datetime.now(TZ_TAIPEI) + __import__("datetime").timedelta(seconds=160), id="learning_backup_boot", replace_existing=True)
    # Phase 1 維運：定時健檢＋異常主動告警（交易日 09:17／13:17／17:17 台北，分別對應開盤後、盤中、收盤後）
    # ★ 2026-11-05：健檢頻率由 3 次/日改為交易時段每 2 小時（09–21:17）。有 6 小時告警節流，
    # 非崩潰型異常（資料來源持續掛、DB 異常等）能更快被看見而不會因此洗版。
    # ★ 2026-12-01 使用者要求即時回報：改為每小時、全天候（含假日；原本平日 9～21 點每 2 小時、假日 3 次，夜間掃描時段沒人看）
    # ★ 2026-12-02 Codex 實作規劃 M2：每分鐘排程器心跳（站外心跳 5 分鐘內就能發現排程器停擺）
    scheduler.add_job(_scheduler_tick, "interval", minutes=1, id="scheduler_tick", replace_existing=True,
                      next_run_time=datetime.now(TZ_TAIPEI) + timedelta(seconds=3),      # 開機就先跑一次：重啟只花幾秒時，可用率不多扣一分鐘
                      max_instances=1, coalesce=True, misfire_grace_time=60)
    scheduler.add_job(job_health_watch, CronTrigger(minute=17, timezone=TZ_TAIPEI), id="health_watch", replace_existing=True, max_instances=1, coalesce=True, misfire_grace_time=1800)
    scheduler.add_job(job_daily_health_report, CronTrigger(hour=8, minute=40, timezone=TZ_TAIPEI), id="daily_health_report", replace_existing=True, max_instances=1, coalesce=True, misfire_grace_time=3600)
    # 2026-12-03 獨立審查：過期登入紀錄（90 天）與回饋（365 天）原本只在有人登入時才清，改成每天固定清一次。
    scheduler.add_job(job_privacy_purge, CronTrigger(hour=3, minute=23, timezone=TZ_TAIPEI), id="privacy_purge", replace_existing=True, max_instances=1, coalesce=True, misfire_grace_time=6 * 3600)
    # ★ 2026-11-29 資料源備援總檢查 A5：週末也健檢（原本週末停機或資料庫爆滿要到週一 09:17 才會知道）
    # ★ 2026-11-05：啟動後檢查是否為交易時段的非預定重啟（OOM），是則主動通知站主。
    scheduler.add_job(job_addon_boot_catchup, "date", run_date=datetime.now(TZ_TAIPEI) + __import__("datetime").timedelta(seconds=360),
                      id="addon_boot_catchup", replace_existing=True)
    # ★ 2026-12-06 NEW-05：開機補掃加入 08:20 盤前掃描／08:55 定案備援（只在定案時窗內、休市日不跑）
    scheduler.add_job(job_final_boot_catchup, "date", run_date=datetime.now(TZ_TAIPEI) + __import__("datetime").timedelta(seconds=370),
                      id="final_boot_catchup", replace_existing=True)
    # ★ 2026-12-06 SYS-02：服務重啟後把卡在「執行中」的孤兒回測標成失敗（15 分鐘後，舊實例已關閉）
    scheduler.add_job(_mark_orphan_backtests, "date", run_date=datetime.now(TZ_TAIPEI) + __import__("datetime").timedelta(seconds=900),
                      id="orphan_backtests", replace_existing=True)
    scheduler.add_job(job_boot_restart_notice, "date", run_date=datetime.now(TZ_TAIPEI) + __import__("datetime").timedelta(seconds=30), id="boot_restart_notice", replace_existing=True)
    scheduler.add_job(job_econ_warm, "interval", minutes=30, id="econ_warm", replace_existing=True, max_instances=1, coalesce=True)
    scheduler.add_job(job_econ_warm, "date", run_date=datetime.now(TZ_TAIPEI) + __import__("datetime").timedelta(seconds=90), id="econ_warm_boot", replace_existing=True)
    # 12/27 官方總經資料：07:36 美國（財政部、紐約聯準銀行、BLS 前一晚的數字）、17:41 台灣（央行匯率、主計總處、國發會）；避開掃描與整點、每 5 分鐘的工作
    scheduler.add_job(job_macro_official, CronTrigger(hour=7, minute=36, second=20, timezone=TZ_TAIPEI), args=["us"], id="macro_us", replace_existing=True, max_instances=1, coalesce=True, misfire_grace_time=3 * 3600)
    scheduler.add_job(job_macro_official, CronTrigger(hour=17, minute=41, second=20, timezone=TZ_TAIPEI), args=["tw"], id="macro_tw", replace_existing=True, max_instances=1, coalesce=True, misfire_grace_time=3 * 3600)
    scheduler.add_job(job_macro_official, "date", run_date=datetime.now(TZ_TAIPEI) + __import__("datetime").timedelta(seconds=510), args=["", True], id="macro_boot", replace_existing=True)
    # 12/27 ETF 官方淨值、費用、配息：20:14 三份都抓；07:14 再抓一次淨值（補前一晚才公布的淨值與官方收盤）；避開掃描、報告與每 5 分鐘的工作
    scheduler.add_job(job_etf_official, CronTrigger(hour=20, minute=14, second=20, timezone=TZ_TAIPEI), id="etf_official", replace_existing=True, max_instances=1, coalesce=True, misfire_grace_time=3600)
    scheduler.add_job(job_etf_official, CronTrigger(hour=7, minute=14, second=20, timezone=TZ_TAIPEI), args=["nav"], id="etf_nav", replace_existing=True, max_instances=1, coalesce=True, misfire_grace_time=1800)
    scheduler.add_job(job_etf_official, "date", run_date=datetime.now(TZ_TAIPEI) + __import__("datetime").timedelta(seconds=555), args=["", True], id="etf_boot", replace_existing=True)
    # 財經日曆：只跑「該抓而還沒抓」的來源；開機 105 秒後補一輪過期的
    scheduler.add_job(job_calendar, CronTrigger(minute="2-59/5", second=50, timezone=TZ_TAIPEI), id="calendar_sources", replace_existing=True, max_instances=1, coalesce=True)
    scheduler.add_job(job_calendar, "date", run_date=datetime.now(TZ_TAIPEI) + __import__("datetime").timedelta(seconds=105), id="calendar_boot", replace_existing=True)
    scheduler.add_job(job_warm_instrument, "date", run_date=datetime.now(TZ_TAIPEI) + __import__("datetime").timedelta(seconds=20), id="warm_instrument_boot", replace_existing=True)
    scheduler.add_job(job_inst_fix_once, "date", run_date=datetime.now(TZ_TAIPEI) + __import__("datetime").timedelta(seconds=420), id="inst_fix_once", replace_existing=True)
    scheduler.add_job(job_inst_recheck, CronTrigger(hour="5,7", minute=44, day_of_week="mon-fri", timezone=TZ_TAIPEI), id="inst_recheck", replace_existing=True, misfire_grace_time=600, coalesce=True, max_instances=1)
    scheduler.add_job(job_rescale_open_once, "date", run_date=datetime.now(TZ_TAIPEI) + __import__("datetime").timedelta(seconds=60), id="rescale_open_once", replace_existing=True)
    # ★ 2026-12-06 W10b：站主報告逐段投遞的重試。12/06 複審 #8：只在 REPORT_DELIVERY_LEDGER=1 時註冊
    # （沒開時排程數維持 64），並在啟動時預先建好快照表（使用時不跑 DDL）。
    # 盤前 08:35～13:30、盤後 21:35～24:00 每 10 分鐘；00 點那幾輪只檢查前一天盤後報告是否過期未送完。
    if _report_ledger_on():
        try:
            import delivery as _dl
            _dl.ensure_report_snapshots()
        except Exception as e:
            logger.warning(f"建立 report_snapshots 表失敗（第一次使用時再試）: {e}")
        scheduler.add_job(job_report_delivery_retry, CronTrigger(hour="0,8-13,21-23", minute="*/10", timezone=TZ_TAIPEI),
                          id="report_delivery_retry", replace_existing=True, max_instances=1, coalesce=True,
                          misfire_grace_time=300)
    scheduler.add_job(job_report_boot_catchup, "date", run_date=datetime.now(TZ_TAIPEI) + __import__("datetime").timedelta(seconds=120), id="report_boot_catchup", replace_existing=True)
    # ★ 2026-11-12：結算與掃描解耦＋被砍掉的掃描自動補跑（見 job_shadow_resolve／job_scan_boot_catchup）
    scheduler.add_job(lambda: job_shadow_resolve("啟動補結算"), "date", run_date=datetime.now(TZ_TAIPEI) + __import__("datetime").timedelta(seconds=210), id="shadow_resolve_boot", replace_existing=True)
    # ★ 2026-12-05 稽核 SYS-10：正式訊號已入帳、推播前被中斷 → 開機約 11 分鐘後對帳並通知站主（見 scanner.check_unpushed_signals）
    scheduler.add_job(job_unpushed_boot_check, "date", run_date=datetime.now(TZ_TAIPEI) + __import__("datetime").timedelta(seconds=660), id="unpushed_boot_check", replace_existing=True)
    scheduler.add_job(job_scan_boot_catchup, "date", run_date=datetime.now(TZ_TAIPEI) + __import__("datetime").timedelta(seconds=240), id="scan_boot_catchup", replace_existing=True)
    scheduler.add_job(lambda: job_shadow_resolve("盤後獨立結算"), CronTrigger(hour=17, minute=25, day_of_week="mon-fri", timezone=TZ_TAIPEI), id="shadow_resolve_daily", replace_existing=True, misfire_grace_time=3600, coalesce=True, max_instances=1)
    scheduler.add_job(job_warm_instrument, "interval", minutes=20, id="warm_instrument", replace_existing=True, max_instances=1, coalesce=True)
    # ★ 2026-12-09 Step 2：除權息預告表、顯示用融資融券表到期前提前換新（第一次開個股頁不再等 3～7 秒）
    scheduler.add_job(job_warm_research_maps, "interval", minutes=10, id="warm_research_maps", replace_existing=True,
                      max_instances=1, coalesce=True, next_run_time=datetime.now(TZ_TAIPEI) + __import__("datetime").timedelta(seconds=45))
    scheduler.add_job(job_positions_warm, CronTrigger(hour="9-13", minute="*/4", day_of_week="mon-fri", timezone=TZ_TAIPEI), id="positions_warm", replace_existing=True, max_instances=1, coalesce=True)
    scheduler.add_job(job_watch_ohlcv_warm_offhours, CronTrigger(hour="7-21", minute="5,25,45", timezone=TZ_TAIPEI), id="watch_ohlcv_warm", replace_existing=True, max_instances=1, coalesce=True)
    scheduler.add_job(job_refresh_universe_if_stale, CronTrigger(hour="15-21", minute=35, day_of_week="mon-fri", timezone=TZ_TAIPEI), id="refresh_universe_stale", replace_existing=True, max_instances=1, coalesce=True)
    # 12/28 官方日線回補：每晚 02、03 時，每分鐘最多一個請求、整晚最多 40 個（official_bars.py）。分鐘避開同時段的
    # 健檢（17）、新聞（8,23,38,53）、資料引擎（11,41）、資料補抓（0,20,40）、個資清理（03:23）、週日 03:47；補完就不再連線
    scheduler.add_job(job_official_bars_backfill, CronTrigger(hour="2,3", minute="1-6,13-15,25-35,43-46,48-51,55-58", second=50, timezone=TZ_TAIPEI), id="official_bars_backfill", replace_existing=True, max_instances=1, coalesce=True, misfire_grace_time=30)
    # 2026-10-08：各資料是否已更新到應有日期，沒到就只重抓那一種（freshness.py）。
    # 原本只跑 14:00–22:00，過 22:00 就停到隔天早上——證交所 STOCK_DAY_ALL（上市日行情）與期交所三大法人
    # 這兩個官方端點常比別人晚公布（甚至拖到深夜／長假前後），落在這個空窗就要等隔天或靠有人開頁面才補。
    # 改為平日「全天候持續追」：公布／收盤時段（14:00–23:59）每 5 分鐘；其餘時段（含盤中與清晨）每 20 分鐘。
    # job_poll 只有在某項真的落後時才會打官方 API，沒落後時只讀快取／資料庫，成本極低，所以放寬排程很安全。
    # 颱風／天災臨時休市：平日 05:00–21:45 每 15 分鐘自動偵測一次（11:00 前看人事行政總處停班公告，之後看官方行情；內部節流＋判定後整天沿用），
    # 另開機後 60 秒先探一次，讓剛啟動的 worker 也盡快知道今天是否休市。
    scheduler.add_job(job_typhoon_watch, CronTrigger(hour="5-21", minute="3,18,33,48", day_of_week="mon-fri", timezone=TZ_TAIPEI), id="typhoon_watch", replace_existing=True, max_instances=1, coalesce=True)
    scheduler.add_job(job_typhoon_watch, "date", run_date=datetime.now(TZ_TAIPEI) + __import__("datetime").timedelta(seconds=60), id="typhoon_watch_boot", replace_existing=True)
    scheduler.add_job(job_freshness_poll, CronTrigger(hour="14-23", minute="*/5", day_of_week="mon-fri", timezone=TZ_TAIPEI), id="freshness_poll", replace_existing=True, max_instances=1, coalesce=True)
    scheduler.add_job(job_freshness_quick, CronTrigger(hour="14-21", minute="1-59/2", second=45, day_of_week="mon-fri", timezone=TZ_TAIPEI), id="freshness_quick", replace_existing=True, max_instances=1, coalesce=True)
    # 12/27：晚 30 秒，不和 :00 的到價檢查、快照擠在同一秒（同時啟動的數量由 tests/test_schedule_table_1227.py 限制）
    # 12/06 系統檢查：週五深夜才公布的資料（融資、外資持股、日行情常拖到 23:55 後）原本整個週末都不會再抓，改含週六上午
    scheduler.add_job(job_freshness_poll, CronTrigger(hour="0-13", minute="*/20", second=30, day_of_week="mon-sat", timezone=TZ_TAIPEI), id="freshness_poll_offhours", replace_existing=True, max_instances=1, coalesce=True)
    scheduler.add_job(lambda: __import__("freshness").log_summary(force=True), "date",
                      run_date=datetime.now(TZ_TAIPEI) + __import__("datetime").timedelta(seconds=150), id="freshness_boot_log", replace_existing=True)
    scheduler.add_job(job_revenue_watch, CronTrigger(day="1-15", hour="8-23", minute="*/10", second=40, timezone=TZ_TAIPEI), id="revenue_watch", replace_existing=True, misfire_grace_time=600, coalesce=True, max_instances=1)
    # ★ 2026-11-30：公告全天、週末都會發（官方 API 只留最新一批），改為每天 24 小時每 15 分鐘巡一次並存檔
    scheduler.add_job(job_news_watch, CronTrigger(minute="8,23,38,53", timezone=TZ_TAIPEI), id="news_watch", replace_existing=True,
                      max_instances=1, coalesce=True, misfire_grace_time=600)
    scheduler.add_job(job_news_watch, "date", run_date=datetime.now(TZ_TAIPEI) + __import__("datetime").timedelta(seconds=100),
                      id="news_watch_boot", replace_existing=True)
    scheduler.add_job(job_refresh_universe, CronTrigger(hour=16, minute=0,  day_of_week="mon-fri", timezone=TZ_TAIPEI), id="refresh_universe", replace_existing=True, misfire_grace_time=3600, coalesce=True, max_instances=1)
    # ★ 新增：2026-09-18——見 job_pre_scan_restart() 說明，在每日掃描前主動
    # 重啟一次 worker、重置記憶體基準，預防跟 2026-09-03/2026-09-18 同一種
    # 掃描到一半被 Render 平台強制重啟、訊號整批遺失的問題。
    scheduler.add_job(job_pre_scan_restart, CronTrigger(hour=16, minute=15, day_of_week="mon-fri", timezone=TZ_TAIPEI), id="pre_scan_restart",  replace_existing=True)
    # ★ 2026-10-15：盤後關鍵排程補上 misfire_grace_time／coalesce／max_instances。
    # 原本這些工作沒有設定，APScheduler 預設 misfire_grace_time=1 秒——若觸發當下 worker 正忙
    # （長請求、掃描中）或正在重啟（16:15 會主動重啟一次），這次觸發會被「丟棄」而非延後執行，
    # 造成當天盤後資料／掃描整個沒跑。設定寬限 1 小時後，稍晚也會補跑，不再因為剛好卡住就整天漏掉。
    scheduler.add_job(job_daily_scan,       CronTrigger(hour=16, minute=30, day_of_week="mon-fri", timezone=TZ_TAIPEI), id="daily_scan",       replace_existing=True, misfire_grace_time=3600, coalesce=True, max_instances=1)
    scheduler.add_job(job_scan_watchdog,    CronTrigger(hour=17, minute=0,  day_of_week="mon-fri", timezone=TZ_TAIPEI), id="scan_watchdog",   replace_existing=True, misfire_grace_time=3600, coalesce=True, max_instances=1)
    scheduler.add_job(job_twse_alt_probe, CronTrigger(hour=8, minute=5, day_of_week="mon-fri", timezone=TZ_TAIPEI), id="twse_alt_probe", replace_existing=True, misfire_grace_time=1800, coalesce=True, max_instances=1)
    # 12/28：會員早上彙整（每人每個交易日最多一則，沒有事不發）；第二次是補第一次讀不到官方資料的情況
    scheduler.add_job(job_member_events, CronTrigger(hour=7, minute=43, second=20, day_of_week="mon-fri", timezone=TZ_TAIPEI), id="member_events", replace_existing=True, misfire_grace_time=1500, coalesce=True, max_instances=1)
    scheduler.add_job(job_member_events, CronTrigger(hour=8, minute=12, second=20, day_of_week="mon-fri", timezone=TZ_TAIPEI), args=[True], id="member_events_retry", replace_existing=True, misfire_grace_time=2700, coalesce=True, max_instances=1)
    # 12/28：會員收盤後彙整：官方收盤與法人都公布後；前兩次沒齊就等，20:56 是最後一次
    scheduler.add_job(job_member_close, CronTrigger(hour="18,19", minute=56, second=20, day_of_week="mon-fri", timezone=TZ_TAIPEI), id="member_close", replace_existing=True, misfire_grace_time=1500, coalesce=True, max_instances=1)
    scheduler.add_job(job_member_close, CronTrigger(hour=20, minute=56, second=20, day_of_week="mon-fri", timezone=TZ_TAIPEI), args=[True], id="member_close_last", replace_existing=True, misfire_grace_time=3600, coalesce=True, max_instances=1)
    # 12/28：重要公告與安靜時段後的手機通知，每 10 分鐘看一次；15:45–16:15 不跑（記憶體最高的時段），所以 15 點、16 點另外排
    for _id, _h, _m in (("member_notify", "0-14,17-23", "3-59/10"), ("member_notify_15", "15", "3-43/10"), ("member_notify_16", "16", "23-53/10")):
        scheduler.add_job(job_member_notify, CronTrigger(hour=_h, minute=_m, second=35, timezone=TZ_TAIPEI), id=_id, replace_existing=True, misfire_grace_time=300, coalesce=True, max_instances=1)
    scheduler.add_job(job_collect_inst, CronTrigger(hour="17,19", minute=40, day_of_week="mon-fri", timezone=TZ_TAIPEI), id="collect_inst", replace_existing=True, misfire_grace_time=3600, coalesce=True, max_instances=1)
    # 2026-11-14 記憶體／磁碟稽核：每週清一次 FinMind 持久快取中 40 天以上沒更新的鍵（之後不可能再被讀到）
    scheduler.add_job(job_prune_ohlcv_hourly, CronTrigger(day_of_week="sun", hour=3, minute=47, timezone=TZ_TAIPEI),
                      id="prune_ohlcv_hourly", replace_existing=True, max_instances=1, coalesce=True, misfire_grace_time=6 * 3600)
    scheduler.add_job(job_gap_repair, CronTrigger(hour="0,1,4,23", minute="2-35/3", second=25, timezone=TZ_TAIPEI),
                      id="gap_repair", replace_existing=True, max_instances=1, coalesce=True, misfire_grace_time=120)
    scheduler.add_job(job_price_ranks, CronTrigger(hour="5,14,17,20,23", minute=52, second=40, timezone=TZ_TAIPEI),
                      id="price_ranks", replace_existing=True, max_instances=1, coalesce=True, misfire_grace_time=1800)
    scheduler.add_job(job_revenue_backfill, CronTrigger(hour=4, minute=37, second=15, timezone=TZ_TAIPEI),
                      id="revenue_backfill", replace_existing=True, max_instances=1, coalesce=True, misfire_grace_time=3600)
    # 12/27：每週學習摘要與提案卡（站主）；週六算，週日只補沒算完的
    # 12/27 備援事後對帳：官方晚上公布、資料引擎夜間存檔，早上再比（週六補週五）
    scheduler.add_job(job_fallback_recon, CronTrigger(day_of_week="mon-sat", hour=7, minute=27, timezone=TZ_TAIPEI),
                      id="fallback_recon", replace_existing=True, max_instances=1, coalesce=True, misfire_grace_time=3600)
    scheduler.add_job(job_weekly_review, CronTrigger(day_of_week="sat,sun", hour=10, minute=18, timezone=TZ_TAIPEI),
                      id="weekly_review", replace_existing=True, max_instances=1, coalesce=True, misfire_grace_time=6 * 3600)
    scheduler.add_job(job_prune_finmind_persist, CronTrigger(day_of_week="sun", hour=3, minute=23, timezone=TZ_TAIPEI),
                      id="prune_finmind_persist", replace_existing=True, max_instances=1, coalesce=True, misfire_grace_time=6 * 3600)
    # ★ 2026-11-05：全域排程錯誤告警——任何排程工作拋出未捕捉例外都主動 Telegram 通知站主
    # （_on_job_error 內建去重，30 分鐘同類只一則）。補上「只有自己 try/except 的工作才會通知」的缺口。
    try:
        scheduler.add_listener(_on_job_error, EVENT_JOB_ERROR)
        scheduler.add_listener(_on_job_missed, EVENT_JOB_MISSED)
        from apscheduler.events import EVENT_JOB_MAX_INSTANCES
        scheduler.add_listener(_on_job_max_instances, EVENT_JOB_MAX_INSTANCES)
    except Exception as e:
        logger.warning(f"排程錯誤告警 listener 註冊失敗：{e}")
    # ★ 2026-12-09 記憶體改善規劃第 0 步（站主核准）：量測每個排程工作前後的記憶體，每 30 分鐘記一行概況。只記日誌、不改行為。
    try:
        import mem_watch
        from apscheduler.events import EVENT_JOB_SUBMITTED, EVENT_JOB_EXECUTED
        import scheduled_jobs as _sj
        _sj.wire_memory_relief()                      # 12/26 資料引擎階段 1：記憶體處置要驗證是否有效
        scheduler.add_listener(mem_watch.on_job_submitted, EVENT_JOB_SUBMITTED)
        scheduler.add_listener(mem_watch.on_job_done, EVENT_JOB_EXECUTED | EVENT_JOB_ERROR | EVENT_JOB_MISSED)
        scheduler.add_job(mem_watch.log_summary, "interval", minutes=30, id="mem_summary", replace_existing=True,
                          max_instances=1, coalesce=True)
        # 2026-12-24 第一批：首頁 API 延遲分布每 10 分鐘寫進 meta（服務水準目標跨部署累計）
        scheduler.add_job(mem_watch.flush_daily, "interval", minutes=10, id="perf_daily_flush", replace_existing=True,
                          max_instances=1, coalesce=True)
        # 2026-12-24 站主核准（OWNER-1224-C-DECISIONS ③）：市場狀態研究分類，交易日 19:10（只研究顯示，不影響訊號）
        import regime_research
        scheduler.add_job(regime_research.job_regime_research,
                          CronTrigger(hour=19, minute=10, day_of_week="mon-fri", timezone=TZ_TAIPEI),
                          id="regime_research", replace_existing=True, max_instances=1, coalesce=True, misfire_grace_time=1800)
    except Exception as e:
        logger.warning(f"記憶體量測 listener 註冊失敗：{e}")
    scheduler.start()
    logger.info("✅ 排程器已啟動")

# ── Routes ──
LANDING_HERO_V = "1228a"      # 未登入頁首屏圖的版本，要和前端 37-members-watchlist.js 的 LP_IMG_V 相同（測試會比對）


@app.route("/")
def index():
    """★ 改用 send_from_directory，完全繞過 Jinja2 解析
    ★ 2026-12-02 Codex 實作規劃 P2：DASH_SPLIT_SHELL=1 時改送「首頁殼」（CSS／主程式拆成帶雜湊、可長期快取的檔案，見 assets.py）；
    未開啟時維持原本整份內嵌版。"""
    # 2026-12-20 UI 稽核：站主內部更新紀錄只送給站主（非站主版本在伺服器端拿掉），所以首頁依身分不同，
    # 回應標 private＋Vary: Cookie，中間快取不可共用。
    owner = _viewer_is_owner()

    def _priv(r):
        r.headers["Cache-Control"] = "private, no-cache"
        r.headers["Vary"] = "Cookie"
        try:   # 12/28：還沒登入的訪客先抓首屏主圖（只抓符合螢幕方向的那一張）；已登入的人看不到這張圖，不送
            if members.enabled() and not request.cookies.get(members.COOKIE):
                for n, m in (("d", "not all and (max-aspect-ratio: 1/1)"), ("m", "(max-aspect-ratio: 1/1)")):
                    r.headers.add("Link", f'</hero/ridge-{n}.avif?v={LANDING_HERO_V}>; rel=preload; as=image; type="image/avif"; media="{m}"; fetchpriority=high')
        except Exception as e:
            logger.debug(f"index: 首屏圖預載標頭略過：{type(e).__name__}")
        return r
    try:
        import assets
        body, etag = assets.page(owner=owner)
        _flask_g.csp_scripts = assets.inline_script_hashes(body, etag)
        if request.if_none_match and request.if_none_match.contains(etag):
            r = Response(status=304)
            r.set_etag(etag)
            return _priv(r)
        r = Response(body, mimetype="text/html")
        r.set_etag(etag)
        return _priv(r)
    except Exception as e:
        logger.warning(f"index: 首頁讀取失敗，改直接讀檔：{e}")
        _flask_g.csp_scripts = None
    try:
        if not owner:
            import assets
            with open(os.path.join(TEMPLATE_DIR, "dashboard.html"), encoding="utf-8") as f:
                return _priv(Response(assets.strip_owner_only(f.read()), mimetype="text/html"))
        return _priv(send_from_directory(TEMPLATE_DIR, "dashboard.html"))
    except Exception as e:
        logger.error(f"Dashboard error: {e}")
        return (
            f"<h1 style='color:#00d47e;font-family:system-ui;padding:20px'>"
            f"🇹🇼 台股波段智慧交易系統 v{SYSTEM['version']}</h1>"
            f"<p style='padding:0 20px;color:#e6edf3;font-family:system-ui'>"
            f"網頁暫時無法載入，請稍後重新整理。</p>"     # 2026-12-03 資安稽核：不把內部錯誤訊息送給訪客（完整錯誤只寫日誌）
        ), 503


@app.route("/assets/<name>")
def static_asset(name):
    """★ 2026-12-02 P2：首頁拆出的 CSS／JS。檔名含內容雜湊，內容永不改變 → immutable 長期快取。
    本版沒有時從資料庫取另一版（部署交接時新舊頁面都拿得到自己的檔案）。"""
    try:
        import assets
        v = assets.get(name)
    except Exception as e:
        logger.warning(f"static_asset({name}): {e}")
        v = None
    if not v:
        r = Response("not found", status=404, mimetype="text/plain")
        r.headers["Cache-Control"] = "no-store"
        return r
    body, ctype = v
    br = assets.brotli_of(name) if request.accept_encodings.quality("br") > 0 else None      # 12/27：預先壓好的版本（內容相同，傳輸約少 3 成）
    r = Response(br or body, content_type=ctype)
    if br:
        r.headers["Content-Encoding"] = "br"
    r.headers["Vary"] = "Accept-Encoding"
    r.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    return r


def _db_today_signals():
    """記憶體清單為空（剛重啟/部署）時，從資料庫還原最近一個訊號日的訊號，確保網頁與 TG 一致。"""
    try:
        import json as _j
        from state_store import store, normalize_legacy_inst_signal
        rows = store.get_recent_signals(limit=60, days_back=7)
        if not rows: return []
        from state_store import tpe_date_of as _tpd
        day = _tpd(rows[0].get("generated_at"))          # 臺北日期
        out = []
        for r in rows:
            if _tpd(r.get("generated_at")) != day: continue
            try: d = _j.loads(r.get("raw_json") or "{}")
            except Exception: d = {}
            d.update({k: r.get(k) for k in ("id","ticker","code","name","direction","score","grade","entry_price","stop_loss","tp1","tp2","tp3","sl_pct","status","result","generated_at") if r.get(k) is not None})
            # 部位大小以 DB 欄位為準（2026-10-28 依新規則調整股數後，raw_json 仍是發訊號當下的舊數字）
            if r.get("suggested_lots") is not None:
                d["suggested_shares"] = int(r["suggested_lots"])
                d["suggested_lots"] = round(int(r["suggested_lots"]) / 1000, 3)
                for k in ("risk_twd", "risk_pct", "position_value"):
                    if r.get(k) is not None:
                        d[k] = r[k]
            # inst_signal 取自 raw_json（上面的欄位同步清單不含它），這裡同樣做舊單位校正，
            # 否則 2026-10-10 換算修正之前產生的訊號卡會顯示「股」量級的數字卻標成「張」。
            out.append(normalize_legacy_inst_signal(d))
        return out
    except Exception as e:
        logger.warning(f"_db_today_signals: {e}"); return []

def _bars_since(ticker, gen_date):
    from data_fetcher import fetch_ohlcv
    data = fetch_ohlcv(ticker, "daily") or {}
    ds = data.get("dates", [])
    idx = [i for i, d in enumerate(ds) if d and d > gen_date]
    return data, idx

def _position_view(r, bars: bool = True):
    """單筆訊號的生命週期：R倍數、離停損緩衝、持有天數、MAE/MFE、移動停損建議。
    bars=False（已結案清單）：只回訊號表的欄位，不抓價格；結案後的現價與出場紀錄無關。"""
    entry = r.get("entry_price") or r.get("current_price") or 0
    sl = r.get("stop_loss") or 0
    buy = r.get("direction") == "buy"
    gen = (r.get("generated_at") or "")[:10]
    try:                                            # 臺北時間的「訊號日」，與結算同一規則（盤前訊號當天即可進場）
        from scanner import TWScanEngine as _SE
        gen = _SE._signal_ref_date(r) or gen
    except Exception:
        pass
    out = {"id": r.get("id"), "ticker": r.get("ticker"), "code": r.get("code"), "name": r.get("name"),
           "direction": r.get("direction"), "score": r.get("score"), "grade": r.get("grade"),
           # 12/06 前端檢查：缺進場價或停損價時回 None（畫面顯示「—」），不回 0（原本顯示成「停損 0.00」）
           "entry": entry or None, "stop": sl or None, "tp1": r.get("tp1"), "tp2": r.get("tp2"), "tp3": r.get("tp3"),
           "generated_at": r.get("generated_at"), "result": r.get("result"), "status": r.get("status"),
           "pnl_pct": r.get("pnl_pct"), "pnl_twd": r.get("pnl_twd"),
           "sector": r.get("sector"), "risk_twd": r.get("risk_twd"), "risk_pct": r.get("risk_pct"),
           # 單位治本（TS-DATA-001）：一律以明確的 suggested_shares（股）為準，退回歷史遺留的
           # suggested_lots（實存股數）；shares＝股數、lots＝張數（÷1000）
           "shares": (_sh := r.get("suggested_shares") if r.get("suggested_shares") is not None else r.get("suggested_lots")),
           "lots": round((_sh or 0) / 1000, 3) if _sh is not None else None}
    risk = abs(entry - sl) if entry and sl else 0
    out["risk_per_share"] = round(risk, 2)
    if not bars:
        return out
    try:
        data, idx = _bars_since(r.get("ticker"), gen)
        closes, highs, lows = data.get("closes", []), data.get("highs", []), data.get("lows", [])
        # ★ 2026-12-05 稽核 NEW-08：取不到價格時原本退回進場價，畫面顯示成「損益 0%、距停損正常」。
        # 改為現價留空（前端顯示「—」）、不計算損益／R／距停損／觸停；有價格時附上該價格所屬的日 K 日期。
        last = data.get("current_price") or (closes[-1] if closes else None)
        _ld = (data.get("dates") or [None])[-1] if last is not None else None
        # 2026-12-09 站主核准：進行中部位盤中改用重點清單的 30 秒熱報價（MIS；MIS 暫停時鉅亨備援並標來源），
        # 比日 K 快取新。只影響畫面上的現價、損益、距停損；結算與風控仍各走原本的路徑。
        if r.get("result") in ("pending", None):
            try:
                import realtime as _rt
                _hc = str(r.get("code") or "")
                _h = _rt.hot_get([_hc]).get(_hc) if _hc else None
            except Exception:
                _h = None
            if _h and _h.get("price"):
                last, _ld = _h["price"], _h.get("date")
                out["last_time"] = _h.get("time")
                out["last_source"] = "證交所 MIS" if _h.get("hot_src") == "mis" else "鉅亨網（備援）"
        # 持有期間除權息或分割過：進場價是當時的價，損益沒有把股利算進去 → 畫面標「未計股利」（只標示，不換算、不動停損與結算）
        _pc = next((closes[i] for i in range(min(len(closes), len(data.get("dates") or [])) - 1, -1, -1)
                    if data["dates"][i] and data["dates"][i] <= gen and closes[i]), None)
        _pr = r.get("current_price") or r.get("entry_price")
        out["ex_rights"] = bool(_pc and _pr and 0.003 < abs(_pc / _pr - 1) and 0.1 < _pc / _pr < 10)
        out["last"] = last
        out["last_date"] = _ld
        out["price_unavailable"] = last is None
        out["days_held"] = len(idx)
        if idx and entry:
            hh = max(highs[i] for i in idx); ll = min(lows[i] for i in idx)
            fav = (hh - entry) if buy else (entry - ll)
            adv = (entry - ll) if buy else (hh - entry)
            out["mfe_pct"] = round(fav / entry * 100, 2)
            out["mae_pct"] = round(-max(adv, 0) / entry * 100, 2)
            if risk:
                out["mfe_r"] = round(fav / risk, 2); out["mae_r"] = round(-max(adv, 0) / risk, 2)
        if entry and last is not None:          # 12/05 RISK-02：缺停損價時損益百分比照算（R 才需要停損）
            out["pnl_now_pct"] = round(((last - entry) if buy else (entry - last)) / entry * 100, 2)
        if entry and risk and last is not None:
            move = (last - entry) if buy else (entry - last)
            out["r_now"] = round(move / risk, 2)
            out["cushion_pct"] = round(((last - sl) if buy else (sl - last)) / last * 100, 2) if last else None
            # ★ 2026-11-11 LIVE01：現價已到/穿越停損 → 標記 breached（已觸停、待盤後結算確認），
            # 不可與「近停損」混為一談、也不可用「距停損≈0%」暗示安全。breach_pct＝穿越幅度。
            if last and sl:
                breached = (last <= sl) if buy else (last >= sl)
                out["breached"] = bool(breached)
                if breached:
                    out["breach_pct"] = round(abs(last - sl) / sl * 100, 2)
            # 進度條：停損(0) → 進場 → TP1
            tp1 = r.get("tp1") or 0
            if tp1:
                span = (tp1 - sl) if buy else (sl - tp1)
                cur = (last - sl) if buy else (sl - last)
                out["progress"] = round(max(0, min(1, cur / span)), 3) if span else 0
                ent = (entry - sl) if buy else (sl - entry)
                out["entry_mark"] = round(max(0, min(1, ent / span)), 3) if span else 0
            # 動態停損建議：已達 +1R 抬到成本；已達 +2R 鎖 +1R
            sug, why = None, ""
            mfe_r = out.get("mfe_r", 0) or 0
            if r.get("result") == "pending":
                if mfe_r >= 2: sug, why = (entry + risk if buy else entry - risk), "已曾達 +2R，建議停損上移鎖定 +1R"
                elif mfe_r >= 1: sug, why = entry, "已曾達 +1R，建議停損上移至成本價（保本）"
            if sug: out["stop_suggest"] = round(sug, 2); out["stop_suggest_why"] = why
    except Exception as e:
        # 12/05 隱私審查：例外原文只進紀錄，回應給通用說明（/api/positions 會員也看得到）
        logger.warning(f"_position_view {r.get('code')}: {e}")
        out["error"] = "部位即時計算暫時失敗"
    return out

def _ann_days(since) -> int:
    """重大訊息存檔實際涵蓋的天數（最多 30）。存檔才開始幾天時，不能宣稱「近 30 天沒有公告」（Codex 最終審查）。"""
    try:
        import datetime as _d
        d0 = _d.date.fromisoformat(str(since)[:10])
        today = (_d.datetime.now(_d.timezone.utc) + _d.timedelta(hours=8)).date()
        return max(1, min(30, (today - d0).days + 1))
    except Exception:
        return 0


def _material_news_coverage(ticker):
    """★ 2026-11-11 LIVE19：重大訊息公告來源僅涵蓋上市（TWSE）；上櫃(.TWO)無對應公開源。
    上櫃個股回 covered=False（未查核/unknown），前端須明示『未涵蓋≠無風險』，不可當成無公告。"""
    is_otc = str(ticker or "").upper().endswith(".TWO")
    return {
        "covered": not is_otc,
        "market": "上櫃" if is_otc else "上市",
        "source": "TWSE OpenAPI t187ap04_L（重大訊息公告，僅涵蓋上市）",
        "note": ("本檔為上櫃，重大訊息公告來源未涵蓋；此處無命中代表『未查核』而非『無風險』。"
                 if is_otc else "本檔為上市，已查核重大訊息風險關鍵字。"),
    }


def _pick_tracked_signal(history, active_signal):
    """★ 2026-11-11 LIVE09：從個股歷史訊號挑出「仍在追蹤（未結案）」的既有訊號。
    history 依 generated_at DESC；取最近一筆 status!='closed' 且 result 為 pending/active/None 者。
    若它就是今日新訊號(active_signal) 本身，回 None（不重覆標示）。"""
    tracked = next((s for s in (history or [])
                    if s.get("status") != "closed"
                    and s.get("result") in (None, "pending", "active")), None)
    if tracked and active_signal and tracked.get("id") == active_signal.get("id"):
        return None
    return tracked


def _autopsy_one(r):
    """停損解剖：為什麼這筆被洗出去。"""
    entry = r.get("entry_price") or 0
    sl = r.get("stop_loss") or 0
    buy = r.get("direction") == "buy"
    gen = (r.get("generated_at") or "")[:10]
    try:                                            # ★ 2026-12-02（Codex 第 4 輪）：與結算用同一個「訊號日」（盤前訊號當天即可進場）
        from scanner import TWScanEngine as _SE
        gen = _SE._signal_ref_date(r) or gen
    except Exception:
        pass
    tags = []
    try:
        import json as _j
        raw = _j.loads(r.get("raw_json") or "{}")
    except Exception:
        raw = {}
    sl_atr = raw.get("sl_atr"); sl_pct = r.get("sl_pct") or (abs(entry - sl) / entry * 100 if entry else 0)
    if sl_atr is not None and sl_atr < 1.2: tags.append(("停損過窄", f"停損僅 {sl_atr} ATR，一般日內波動即可觸發"))
    elif sl_atr is None and sl_pct and sl_pct < 2.5: tags.append(("停損偏窄", f"停損僅 {sl_pct:.1f}%，疑似過窄"))
    ext = raw.get("ext_atr"); lvl = raw.get("chase_level")
    # ★ 2026-11-11 LIVE20：改描述性措辭（可量測），不下「尾段」這種事後因果判斷
    if lvl == "high" or (ext is not None and ext > 2.5): tags.append(("追高進場（離均線遠）", f"進場時收盤離 20 日線 {ext} ATR（chase_level={lvl}）"))
    after = None
    try:
        data, idx = _bars_since(r.get("ticker"), gen)
        ds, op, hi, lo, cl = data.get("dates", []), data.get("opens", []), data.get("highs", []), data.get("lows", []), data.get("closes", [])
        # ★ 2026-12-02（Codex 第 8 輪）：Yahoo 還原價遇除權息／分割會整段調整；比照結算，把 K 棒換回訊號當時的價格單位
        _sc = next((cl[i] for i in range(len(ds) - 1, -1, -1) if ds[i] and ds[i] <= gen and i < len(cl) and cl[i]), None)
        _rc = r.get("current_price") or r.get("entry_price")
        if _sc and _rc:
            _s = _sc / _rc
            if 0.003 < abs(_s - 1) and 0.1 < _s < 10:
                _f = lambda a: [(x / _s if x else x) for x in a]
                op, hi, lo, cl = _f(op), _f(hi), _f(lo), _f(cl)
                tags.append(("價格已還原比對", f"期間有除權息或股本變動（比例 {_s:.4f}），K 棒已換回訊號當時的價格單位"))
        hit = touch = None
        from execution import exit_blocked_by_limit as _blk
        for i in idx:
            if (buy and lo[i] <= sl) or ((not buy) and hi[i] >= sl):
                if touch is None:
                    touch = i
                _bar = {"open": op[i] if i < len(op) else None, "high": hi[i], "low": lo[i], "close": cl[i]}
                if _blk("buy" if buy else "sell", _bar, cl[i - 1] if i > 0 else None):
                    continue                        # ★ 2026-12-02（Codex 第 7 輪）：一價鎖死無法成交，與結算一樣順延到可成交日
                hit = i; break
        if touch is not None and hit is not None and touch != hit:
            tags.append(("一價鎖死順延", f"{ds[touch]} 觸及停損 {sl} 但一價鎖死無法成交，順延到 {ds[hit]} 才出場"))
        if hit is not None:
            o = op[hit] if hit < len(op) else None
            _pp = r.get("pnl_pct")
            if _pp is not None and _pp > 0:
                # ★ 2026-12-02（Codex 第 3 輪）：觸價日與實際成交不同（例如一價鎖死順延），費後反而獲利 → 照實分開寫
                tags.append(("觸及停損但費後獲利", f"{ds[hit] if hit < len(ds) else ''} 觸及停損 {sl}；結算成交價 {r.get('close_price')}"
                                                   f"（可能因一價鎖死順延到可成交日），費後 {_pp:+.2f}%"))
            elif o and ((buy and o < sl) or ((not buy) and o > sl)):
                tags.append(("跳空穿越", f"開盤 {o} 已越過停損 {sl}，實際成交較差"))
            # ★ LIVE20：描述觀察事實，不加「進場位置不佳」等因果判斷
            if (touch if touch is not None else hit) == idx[0]: tags.append(("首根可進場日 K 即觸價", "訊號後第一根可進場的 K 棒即觸及停損價"))
            later = [cl[j] for j in range(hit + 1, len(cl))]
            n_after = len(later)
            if later:
                rec = (max(later) if buy else min(later))
                if (buy and rec > entry) or ((not buy) and rec < entry):
                    # 事後觀察，非因果結論：回到進場價之外不等於「不停損即獲利」（未計重新進場成本、時間與後續再下跌風險）
                    tags.append(("停損後曾回到進場價之外",
                                 f"停損後觀察 {n_after} 根 K 棒，期間收盤{'最高' if buy else '最低'} {rec} 曾回到進場價 {entry} 之外；"
                                 f"僅為事後觀察、未計重新進場成本與時間，不等於不停損即獲利"))
            after = {"stop_date": ds[hit], "last": cl[-1] if cl else None, "bars_after": n_after}
    except Exception:
        pass
    # ★ LIVE20：無可檢項目時給中性描述，不宣稱「正常虧損」這種因果結論
    if not tags: tags.append(("未命中可檢項目",
                              "未命中上述可檢結構項（停損過窄／追高／跳空／隔日停損／停損後回到進場價）；此為描述、非「正常虧損」的因果判定"))
    return {"id": r.get("id"), "name": r.get("name"), "code": r.get("code"), "direction": r.get("direction"),
            "score": r.get("score"), "entry": entry, "stop": sl, "close_price": r.get("close_price"),
            "pnl_pct": r.get("pnl_pct"), "pnl_twd": r.get("pnl_twd"), "generated_at": r.get("generated_at"),
            "tags": [{"tag": t, "why": w} for t, w in tags], "after": after}

import concurrent.futures as _cf
_OV_POOL = _cf.ThreadPoolExecutor(max_workers=2, thread_name_prefix="ov")


def _overview_with_timeout(fn, timeout: float = 20.0, key: str = None):
    """★ 2026-11-29 資料源備援總檢查 A12：市場總覽冷快取時要連多個外部來源（部分沒有熔斷），來源卡住時
    整個 /api/state 會被拖住。加總逾時：超時這一區標成資料錯誤，頁面其他區塊照常回應；背景仍會抓完並寫入快取。
    ★ 2026-12-20 載入效能：給 key 時改走 req_budget（同一份同一時間只抓一次）：原本每個逾時的請求都再排一個新的
    fetch_market_overview，來源卡住時 2 條背景執行緒排滿、後面的請求一個疊一個。"""
    try:
        if key:
            import req_budget as _rb
            try:
                return _rb.run(key, fn, timeout)
            except _rb.Pending:
                raise _cf.TimeoutError()
        return _OV_POOL.submit(fn).result(timeout=timeout)
    except _cf.TimeoutError:
        logger.warning(f"api_state: 市場總覽超過 {timeout:.0f} 秒未回應，本次先回傳其餘欄位")
        return {"can_trade": False, "market_status": "data_error", "data_error_reason": "overview_timeout"}
    except Exception as e:
        logger.warning(f"api_state: 市場總覽失敗（{type(e).__name__}），本次先回傳其餘欄位")
        return {"can_trade": False, "market_status": "data_error", "data_error_reason": f"overview_error:{type(e).__name__}"}


# ★ 2026-12-09 記憶體／效能計畫 Step 2a（站主核准）：/api/state 背景刷新（stale-while-revalidate）。
# 正式站日誌：快取剛過期的那一次請求要同步等「市場總覽」1–2 秒、「重大訊息」約 1 秒，每 5～15 分鐘卡一次。
# 改成：快取過期但還在「可沿用期間」（TTL 的 2 倍）內 → 先回上一次的資料、背景單飛重抓；
# 超過可沿用期間或完全沒有資料（開機、掃描開始清快取）→ 照舊同步抓（市場總覽仍有 20 秒總逾時）。
# 資料誠實：沿用的市場總覽帶著它自己的 fetched_at（前端「資料 HH:MM（N 分鐘前）」徽章照實顯示），
# 另加 stale_sec；重大訊息徽章另回 material_news_stale_sec。
import threading as _threading
_SWR_RUNNING: set = set()
_SWR_LOCK = _threading.Lock()


def _swr_refresh(key: str, fn) -> bool:
    """同一份資料同一時間只排一個背景重抓（排進 _OV_POOL）；已有在跑的就不再排。回傳是否有排入。"""
    with _SWR_LOCK:
        if key in _SWR_RUNNING:
            return False
        _SWR_RUNNING.add(key)

    def _run():
        try:
            fn()
        except Exception as e:
            logger.warning(f"背景重抓 {key} 失敗（下次請求再試）：{type(e).__name__}: {e}")
        finally:
            with _SWR_LOCK:
                _SWR_RUNNING.discard(key)
    try:
        _OV_POOL.submit(_run)
        return True
    except Exception as e:   # 程序關閉中等情況：釋放旗標，呼叫端照舊回沿用資料
        with _SWR_LOCK:
            _SWR_RUNNING.discard(key)
        logger.warning(f"背景重抓 {key} 無法排入：{e}")
        return False


# ★ 2026-12-20 載入效能稽核：多來源組裝的端點（個股研究、FinMind 補充、日曆…）由背景組裝，網頁最多等 budget 秒。
# 同一份（key）同一時間只組裝一次；組裝成功的結果記住（最多 _VIEW_LAST_MAX 份）：
#   · fresh_ttl 秒內直接回（前端逾時後重試時，背景剛組好的結果馬上拿得到）；
#   · 背景超時時回上一次成功的結果，另標 stale＋fetched_at（各欄位仍帶自己的資料日期，不會被當成今天）；
#   · 沒有可回的就丟 req_budget.Pending，端點回 503＋load_failed（明確的「暫時讀不到」，不回空殼或假值）。
_VIEW_LAST: dict = {}
_VIEW_LAST_LOCK = _threading.Lock()
_VIEW_LAST_MAX = 40
_VIEW_STALE_MAX = 6 * 3600


def _bounded_payload(key: str, build, budget: float, fresh_ttl: float = 60.0, stale_max: float = _VIEW_STALE_MAX,
                     ok=None, weak=None):
    """回傳 (payload, 沿用資訊或 None)。build() 在背景執行（帶網頁情境與 contextvars）；ok(payload) 為 False 的結果
    照樣回給這一次請求，但不記住（例如帶 error 的回應）。weak(payload) 為 True＝主要內容這次沒讀到（12/30）：
    只當 15 秒新的，也不蓋掉還能用的上一份，來源恢復後很快就會換成完整的。"""
    import req_budget as _rb
    now = _time.time()
    with _VIEW_LAST_LOCK:
        lg = _VIEW_LAST.get(key)
    if lg and now - lg[0] < (min(fresh_ttl, 15.0) if weak and weak(lg[1]) else fresh_ttl):
        return lg[1], None
    lg = lg if (lg and now - lg[0] < stale_max) else None
    inner = _rb.web_job(build)

    def _job():
        v = inner()
        keep = lg and weak and weak(v) and not weak(lg[1])       # 手上那份是完整的：這次沒讀到主要內容就不換
        if (ok is None or ok(v)) and not keep:
            with _VIEW_LAST_LOCK:
                _VIEW_LAST[key] = (_time.time(), v)
                while len(_VIEW_LAST) > _VIEW_LAST_MAX:
                    _VIEW_LAST.pop(min(_VIEW_LAST, key=lambda k: _VIEW_LAST[k][0]), None)
        return v
    try:
        return _rb.run(key, _job, budget, join_budget=0.0 if lg else budget), None
    except _rb.Pending:
        if lg:
            _mark_stale()          # 12/22：回應加 X-Data-Stale: 1，且不進回應快取（呼叫端不必各自記得）
            return lg[1], {"stale": True, "fetched_at": lg[0]}
        raise


_KEPT_BEGAN: dict = {}                  # 記憶體裡那份研究統計是什麼時候開始算的


def _kept_report(what: str, key: str, build, fresh_ttl: float, budget: float = 5.0):
    """站主的研究統計端點（1/2）：背景重算；重算好之前先回上一份（記憶體或資料庫存下的，見 kept.py）並標 stale，
    computed_at＝那一份算好的時間。完全沒有上一份才回 503 load_pending。"""
    import kept
    import req_budget as _rb
    done = kept.settled(key)
    with _VIEW_LAST_LOCK:
        lg = _VIEW_LAST.get(key)
        if done and (not lg or _KEPT_BEGAN.get(key, 0.0) < done[0]):      # 記憶體裡那份在收盤結算重算之前就開始算：換成結算後的
            lg = _VIEW_LAST[key] = done
            _KEPT_BEGAN[key] = done[0]
    have = lg if lg and _time.time() - lg[0] < _VIEW_STALE_MAX else None
    old = None if have else kept.get(key)
    ok = lambda v: isinstance(v, dict) and not v.get("error") and v.get("ok", True)

    def _job():
        began = _time.time()
        v = build()
        if ok(v):
            new = kept.settled(key)
            if new and new[0] > began:                     # 算到一半收盤結算已經重算過：用那一份
                return new[1]
            v = kept.stamp(v)
            kept.put(key, v, began)
            _KEPT_BEGAN[key] = began
        return v
    try:
        out, lg = _bounded_payload(key, _job, 1.0 if (have or old) else budget, fresh_ttl=fresh_ttl, ok=ok)
    except _rb.Pending:
        if not old:
            return _pending_response(what)
        out, lg = old[1], {"stale": True}
    except Exception as e:                                 # 重算失敗：有上一份就先給上一份
        if not (have or old):
            raise
        logger.warning(f"{key} 重算失敗，沿用上一份：{type(e).__name__}: {str(e)[:120]}")
        out, lg = (have or old)[1], {"stale": True}
    if (have or old) and not ok(out):
        logger.warning(f"{key} 重算沒有結果，沿用上一份")
        out, lg = (have or old)[1], {"stale": True}
    if lg and isinstance(out, dict):
        out = dict(out, stale=True)
        _mark_stale()
        _no_resp_cache()
    return jsonify(out)


def _owner_bounded(what: str, key: str, fn, budget: float = 20.0):
    """站主的診斷／單檔回測（12/27）：要抓外部來源、可能跑好幾分鐘。改在背景跑、網頁最多等 budget 秒，
    等不到回 503 load_pending，再按一次就拿得到背景跑完的結果（成功結果保留 2 分鐘；更久以前的不沿用）。"""
    import req_budget as _rb
    try:
        v, _lg = _bounded_payload(key, fn, budget, fresh_ttl=120, stale_max=0,
                                  ok=lambda x: isinstance(x, dict) and not x.get("error"))
    except _rb.Pending:
        return _pending_response(what)
    return jsonify(v)


def _single_backtest(what: str, key: str, fn):
    """單檔回測（12/27）：同時最多 2 個（_SINGLE_BT_SEM）；名額由背景工作自己拿、跑完才還，網頁先回應後不會多開。"""
    def _job():
        if not _SINGLE_BT_SEM.acquire(blocking=False):
            return {"error": _SINGLE_BT_BUSY["error"], "_busy": True}
        try:
            return fn()
        finally:
            _SINGLE_BT_SEM.release()
    r = _owner_bounded(what, key, _job, budget=45.0)
    j = r.get_json(silent=True) if isinstance(r, Response) else None
    return (jsonify(_SINGLE_BT_BUSY), 503) if isinstance(j, dict) and j.get("_busy") else r


def _pending_response(what: str):
    """背景還在抓、手上也沒有可沿用的資料：503＋load_failed＋pending（前端顯示「讀取中，稍後重試」）。
    錯誤代碼 load_pending 列在 protect 的可回傳代碼中，5xx 換成固定訊息時仍保留，前端據此顯示可重試狀態。"""
    _no_resp_cache()
    return jsonify({"error": f"{what}暫時無法讀取（外部來源回應慢，背景繼續讀取），請稍後重試",
                    "load_failed": True, "pending": True, "code": "load_pending"}), 503, {"Retry-After": "2"}      # 前端據此自動再試一次


def _overview_for_state():
    """/api/state 用的市場總覽：新鮮 → 直接回；過期但在 2 倍 TTL 內 → 回上一次的資料（加 stale_sec）並背景重抓；
    其餘 → 同步抓（_overview_with_timeout）。只給畫面用；掃描與風控仍直接呼叫 fetch_market_overview()。"""
    import data_fetcher as _df
    ttl = _df._overview_ttl()
    fresh = _df._cache_get("market_overview", ttl)
    if fresh:
        return fresh
    e = _df._cache.get("market_overview")
    age = (_time.time() - e["ts"]) if isinstance(e, dict) and e.get("ts") else None
    if age is not None and age < 2 * ttl and isinstance(e.get("data"), dict) and e["data"]:
        _swr_refresh("market_overview", _df.fetch_market_overview)
        return dict(e["data"], stale_sec=int(age))
    return _overview_with_timeout(_df.fetch_market_overview, _OV_COLD_WAIT, key="market_overview_cold")


def _material_news_for_state():
    """/api/state 側邊欄徽章用的重大訊息（數量＋是否抓成功）。快取過期但在 2 倍 TTL 內 → 回上一次的結果並背景重抓。
    回傳 (risk_map, ok, stale_sec 或 None)。"""
    import fundamentals as _fu
    fresh = _fu._cache_get("material_news_risk_map")
    if fresh is not None:
        return fresh, _fu.material_news_fetch_ok(), None
    e = _fu._cache.get("material_news_risk_map")
    ttl = _fu._TTL_OVERRIDE.get("material_news_risk_map", _fu._CACHE_TTL_SEC)
    age = (_time.time() - e["ts"]) if isinstance(e, dict) and e.get("ts") else None
    last_ok = (_fu._cache.get("material_news_fetch_ok") or {}).get("data")   # 最近一次抓取的結果（不看期限）
    if age is not None and age < 2 * ttl and isinstance(e.get("data"), dict) and last_ok is True:
        # 只有「最近一次抓取是成功的」才沿用；最近一次失敗就照舊走同步路徑（2 分鐘內不重打、回報失敗）
        _swr_refresh("material_news_risk_map", _fu.fetch_material_news_risk_map)
        return e["data"], True, int(age)
    # ★ 2026-12-20 載入效能：冷快取時原本同步抓（故障注入：證交所／櫃買逾時，/api/state 要等數十秒）。
    # 改成背景抓（同一時間只一份），最多等 3 秒（請求開頭已預先排入時只再等 0.5 秒）；等不到這次徽章回「讀取失敗」狀態（ok=False，與抓取失敗同一處理，
    # 前端不顯示 0 則），背景抓完下一次 /api/state 就有數量。
    import req_budget as _rb
    try:
        # 已由 _material_news_prefetch 在請求一開始排入（與市場總覽同時進行）時，這裡最多再等 0.5 秒，兩段等待不相加
        m = _rb.run("material_news_risk_map", _fu.fetch_material_news_risk_map, _NEWS_STATE_WAIT, join_budget=0.5)
    except _rb.Pending:
        return {}, False, None
    return m, _fu.material_news_fetch_ok(), None


_NEWS_STATE_WAIT = 3.0

# ★ 2026-12-20 載入效能：routes/*.py 各端點等外部來源的上限（秒；路由模組只放函式，常數放這裡，呼叫當下以 _core.名稱 讀取）
_QUOTE_WAIT = 5.0
_IK_WAIT = 5.0
_EXTRAS_WAIT = 5.0
_CAL_WAIT = 5.0
_FUND_WAIT = 5.0
_RADAR_WAIT = 8.0     # 基本面雷達：月營收＋估值（全市場）
_NEWS_WAIT = 5.0
_FMSTOCK_WAIT = 5.0
_FMMARKET_WAIT = 5.0
_INSTR_WAIT = 8.0       # 2026-12-20：個股研究頁最多等幾秒（冷快取正常約 3～5 秒；來源卡住時原本 2 分鐘以上）


def _material_news_prefetch():
    """/api/state 一開始呼叫：重大訊息快取完全沒有（冷啟動）時先排背景抓取（同一時間只一份），
    等到後面 _material_news_for_state 要用時多半已抓完，兩段等待不相加。快取還在（含可沿用期間）就什麼都不做。"""
    try:
        import fundamentals as _fu
        if _fu._cache.get("material_news_risk_map") is None:
            import req_budget as _rb
            _rb.kick("material_news_risk_map", _fu.fetch_material_news_risk_map)
    except Exception:
        pass
_OV_COLD_WAIT = 5.0          # 2026-12-20：市場總覽冷快取（沒有可沿用的資料）時，網頁最多等幾秒（原本 20 秒）


import time as _time   # 下方 1600 行附近也會 import；這裡先載入供計時使用
_PERF_CACHE = {"t": 0.0, "v": None}


def _perf_summary_cached(store, ttl: float = 60.0):
    """★ 2026-12-09 Step 2：/api/state 的勝率統計（每次 30～86 ms 的資料庫查詢）快取 60 秒。
    統計只在訊號結算時才變，晚 1 分鐘顯示可接受；這次查詢期間資料庫有讀取錯誤就不快取（下次再查）。"""
    now = _time.time()
    if _PERF_CACHE["v"] is not None and now - _PERF_CACHE["t"] < ttl:
        return _PERF_CACHE["v"]
    v = store.get_performance_summary()
    if store.last_read_error_at < now and v.get("equity_curve_basis") != "unavailable":
        _PERF_CACHE.update(t=now, v=v)
    return v

_PROC_START = _time.time()
_STATE_TIMING = {"n": 0, "slow": 0, "recent": []}   # 程序內統計（最近 50 筆分段耗時），站主診斷用
_STATE_SLOW_MS = 800


def _state_timing_note(seg: dict, total_ms: float):
    """★ 2026-12-02 Codex 實作規劃 P1：/api/state 分段計時。慢請求（>800ms）一律記日誌，其餘每 50 次抽樣一次，
    用來確認冷啟動 14 秒到底卡在哪一段（外部來源、資料庫、序列化），再決定快照怎麼做。"""
    try:
        _STATE_TIMING["n"] += 1
        rec = {"at": int(_time.time()), "up_s": int(_time.time() - _PROC_START), "total_ms": round(total_ms),
               **{k: round(v) for k, v in seg.items()}}
        _STATE_TIMING["recent"] = (_STATE_TIMING["recent"] + [rec])[-50:]
        slow = total_ms > _STATE_SLOW_MS
        if slow:
            _STATE_TIMING["slow"] += 1
        if slow or _STATE_TIMING["n"] % 50 == 1:
            logger.info("api_state timing " + " ".join(f"{k}={v}" for k, v in rec.items()))
    except Exception:
        pass


def _today_final_status(store) -> dict:
    """★ 2026-12-02 Codex 實作規劃 U2 [10]：總覽「今天正式訊號是否已定案」。只讀兩個完成標記，不對外連線。
    state：closed（休市）／pending（未到 08:20）／running（08:20～08:59 尚未完成）／done（已定案，sent 檔數，0＝合法零筆）
          ／missing（09:00 後仍未完成）／unknown（讀不到）。"""
    try:
        now = datetime.now(TZ_TAIPEI)
        today = now.strftime("%Y-%m-%d")
        try:
            import freshness
            trading = bool(freshness.is_trading_day(now))
        except Exception:
            trading = None
        if trading is False:
            return {"date": today, "state": "closed"}
        # ★ 12/05 Codex 審查：資料庫讀取失敗時 get_meta 回預設值，原本會被判成「沒有完成」（會員看到「今日沒有正式訊號」）。
        # 改用 read_meta 分辨「確定沒有」與「讀不到」：任一標記讀到就算定案；兩個都確定不存在才算沒完成，其餘回 unknown。
        read_err = False
        fin = None
        for key in (f"consensus_done:{today}", f"scan_slot_done:{today}:0820"):
            st_k, v = store.read_meta(key)
            if st_k == "error":
                read_err = True
            elif isinstance(v, dict) and (key.startswith("consensus_done") or _slot_done_finalized(v)):
                fin = v
                break
        if isinstance(fin, dict):
            sent = fin.get("sent")
            n = len(sent) if isinstance(sent, list) else (int(sent) if isinstance(sent, (int, float)) else None)
            return {"date": today, "state": "done", "sent": n, "mode": fin.get("mode"), "at": fin.get("at")}
        hm = now.hour * 60 + now.minute
        st = "pending" if hm < 8 * 60 + 20 else ("running" if hm < 9 * 60 else "missing")
        if st == "missing" and _final_rechecking(lambda k: store.read_meta(k)[1], today, now):
            st = "running"
        if read_err and st == "missing":
            return {"date": today, "state": "unknown"}
        return {"date": today, "state": st}
    except Exception as e:
        logger.warning(f"_today_final_status: {e}")
        return {"state": "unknown"}


def _market_for_display(market):
    """2026-12-03（資管稽核 P0）：給畫面用的大盤資料副本，不改內部物件（內部的 source=error 仍供
    「資料錯誤 → 停止產生新訊號」的保護判斷使用）。
    ① 加權指數所有來源都失敗時，內部用 0 佔位；畫面改為 None，顯示「—」而不是「0.00／+0.00%」。
    ② 情緒分數的輸入缺值時（計算時以中性處理），列出缺了哪幾項，畫面註明，不讓分數看起來是完整資料算的。
       （分數本身的算法屬選股流程的一部分，未經核准不改。）"""
    try:
        if not isinstance(market, dict):
            return market
        m = dict(market)
        ix = dict(m.get("index") or {})
        tw = ix.get("twii") or {}
        if tw.get("source") == "error":
            ix["twii"] = dict(tw, price=None, prev=None, chg=None, chg_pt=None)
        # ★ 2026-12-03（第一眼觀察員 P1）：任何指數／報價出現 ≤0（來源暫時回空時的佔位）一律不顯示成 0.00
        for _k, _v in list(ix.items()):
            if isinstance(_v, dict):
                _p = _v.get("price")
                if isinstance(_p, (int, float)) and _p <= 0:
                    ix[_k] = dict(_v, price=None, chg=None, chg_pt=None)
                _pv = (ix[_k] or {}).get("prev")
                if isinstance(_pv, (int, float)) and _pv <= 0:
                    ix[_k] = dict(ix[_k], prev=None, chg=None, chg_pt=None)
        m["index"] = ix
        miss = []
        if tw.get("source") == "error" or tw.get("chg") is None:
            miss.append("加權指數漲跌")
        if (ix.get("vix") or {}).get("price") is None:
            miss.append("VIX")
        if (m.get("foreign") or {}).get("net_buy_twd") is None:
            miss.append("外資買賣超")
        if (m.get("margin") or {}).get("chg_pct") is None:
            miss.append("融資餘額變化")
        m["sentiment_missing"] = miss
        # ★ 2026-12-26 OWNER-1226-DATA-SCOPE：會員與訪客不拿研究級來源的報價（VIX、美股、美元指數、黃金、比特幣）；
        # 缺值清單在拿掉之前先算好，所以會員不會看到「缺 VIX」這種不實的說明。情緒分數是合成後的 0–100，不含原始報價。
        if not research_access.allowed():
            m = research_access.strip_market(m)
        return m
    except Exception:
        # 整理失敗時不能把原始物件（含研究級報價）原樣交給會員
        try:
            return market if research_access.allowed() else research_access.strip_market(market)
        except Exception:
            return {}

@app.route("/api/state")
@_shared_cache(5)       # 2026-12-04：內容與看的人無關（會員欄位由 after_request 移除）；同時進來的請求只算一次（實測一次載入重算 4 次）
def api_state():
    _t_req = _time.time()
    _pc = _time.perf_counter
    seg, t0 = {}, _pc()

    def _lap(name, _t=[t0]):
        now = _pc()
        seg[name] = (now - _t[0]) * 1000
        _t[0] = now
    try:
        from scanner      import scanner
        from data_fetcher import fetch_market_overview, get_market_session
        from state_store  import store
        from risk_manager import get_system_status
        _lap("import")
        _material_news_prefetch()          # 12/20：重大訊息冷快取時先在背景開抓，和下面的市場總覽同時進行（不相加）
        market   = _overview_for_state()
        _lap("overview")
        session  = get_market_session()
        _lap("session")
        scan_st  = scanner.get_status()
        _lap("scanner_status")
        perf     = _perf_summary_cached(store)
        _lap("performance_db")
        sys_stat = get_system_status(market)
        _lap("system_status")
        # ★ 新增：2026-09-29——使用者反饋「資料量太少，希望包含重大訊息公告」。
        # fundamentals.fetch_material_news_risk_map() 有 6 小時記憶體快取
        # （見 fundamentals.py），這裡只是讀快取算個數，不會對外重抓，跟
        # /api/diagnostics/quality_and_news 已經在用的呼叫一樣輕量，可以放
        # 進每 30 秒被前端輪詢一次的 /api/state 不會拖慢回應。完整清單另外走
        # /api/material_news（見下方），這裡只回傳數量+狀態給側邊欄徽章用。
        news_stale = None
        try:
            _news_map, news_ok, news_stale = _material_news_for_state()
            news_count = sum(len(v) for v in _news_map.values())
        except Exception as _e:
            logger.warning(f"api_state: material_news 讀取失敗（不影響其餘欄位）: {_e}")
            news_count, news_ok = 0, False
        _lap("material_news")
        active = (scan_st["signals"] or _db_today_signals())[:15]
        _lap("signals_db_fallback")
        hist, audit = store.get_scan_history(5), store.get_meta("last_scan_audit")
        _lap("history_audit")
        # ★ 2026-12-08 篩選漏斗完善：同一 run_id 的各階段與各關卡淘汰數（只有計數，不含個股）
        try:
            import scan_funnel
            # /api/state 有 5 秒共用快取、不分看的人：這裡一律組「會員版」（owner=False），
            # 站主才看的系統狀態走 /api/admin/scan_funnel（Codex 12/08 諮詢指出）
            funnel = scan_funnel.build(audit, hist, False, scan_funnel.cached_selection_counts)
        except Exception as _e:
            logger.warning(f"api_state: 篩選漏斗組裝失敗（前端改用舊欄位）: {_e}")
            funnel = None
        _lap("scan_funnel")
        today_final = _today_final_status(store)
        _lap("today_final")
        resp = jsonify({
            "version":        SYSTEM["version"],
            "system_name":    SYSTEM["name"],
            "scan_count":     scan_st["scan_count"],
            "signal_count":   scan_st["signal_count"],
            "last_scan_time": scan_st["last_scan_at"],
            "active_signals": active,
            "market_overview":_market_for_display(market),
            "market_session": session,
            "win_rate":       {k: v for k, v in perf.items() if k != "recent_trades"},   # 12/31：逐筆交易每 30 秒送一次但畫面沒用到，績效頁另外讀 /api/performance
            "system_status":  sys_stat,
            "sentiment_score":market.get("sentiment_score"),            # 缺資料為 None（前端顯示「—」），不補 50
            "sentiment_zh":   market.get("sentiment_zh") or "—",
            "scan_history":   hist,
            "scan_audit":     audit,
            "scan_funnel":    funnel,
            "material_news_count": news_count,
            "material_news_ok":    news_ok,
            "material_news_stale_sec": news_stale,   # 非 None：徽章數量是上一次抓到的結果（幾秒前），背景正在重抓
            "today_final":         today_final,
            # ★ 2026-11-29 資料源備援總檢查 A7：本次回應期間資料庫有讀取失敗 → 勝率、訊號清單等可能是「讀不到」的假空值
            "db_ok":               store.last_read_error_at < _t_req,
            "partial_numbers":     store.last_read_error_at >= _t_req,     # 12/30：會員看得到的中性旗標（db_ok 只給站主）
        })
        _lap("serialize")
        _state_timing_note(seg, (_pc() - t0) * 1000)
        return resp
    except Exception as e:
        logger.error(f"api_state: {e}"); return jsonify({"error": str(e)}), 500


# ── 管理後台（策略學習）：需密碼登入，見 admin_auth.py ──
import admin_auth
# ★ 2026-12-09 記憶體改善規劃第 0 步：記錄單一請求期間記憶體增加 ≥20 MB 的路徑（只記路徑，不記查詢字串與使用者）。
# 放在最前面註冊＝最先執行；結束用 teardown（例外時也會跑），讀 /proc 一次約數十微秒。
import mem_watch as _mem_watch
_mem_watch.set_proc_start(_PROC_START)          # 12/21 F01：開機 10 分鐘內的請求算「冷」
app.before_request(_mem_watch.before_request)
# 12/21 F01：伺服器端延遲分布（依路由模板）。after_request 只記狀態類別；最先註冊＝最後執行，看到的是其他層改寫後的回應
app.after_request(_mem_watch.note_response)
import op_trace
app.after_request(op_trace.note)   # 12/27 站主帳號的使用足跡（只記路由與次數；會員略過），被回報「不是我」時當證據
# 12/22：沿用舊資料的回應加 X-Data-Stale: 1。註冊在 note_response 之後＝比它先執行，延遲統計看得到這個標頭
app.after_request(_stale_header)
app.teardown_request(lambda _exc: _mem_watch.after_request(request.path, _exc))
app.before_request(admin_auth.guard)
import members
import op_confirm  # noqa: F401  12/27 重大操作本人確認、凍結與證據保全
import stepup  # noqa: F401  12/27 重大操作兩步驟驗證（預設關閉）；路由用 _core.stepup.required
app.register_blueprint(members.bp)
# 2026-12-06（Codex 第 9 輪）：啟動時就建好會員表並補 gen 欄位，不留到第一個登入請求才跑 DDL。
# 失敗不擋啟動（資料庫暫時連不上時，第一個會員請求會再試一次，與改版前相同）。
try:
    members.ensure_tables()
except Exception as _e:
    logger.warning(f"members.ensure_tables at startup: {type(_e).__name__}")
# 12/21 外部審查 R07：記下這一版（commit）第一次開機的時間（meta deploy_seen:<commit>，已有就不覆寫）。
# 取不到 commit（本機、測試）就不寫；失敗不擋啟動。
try:
    import ops_center as _ops_center_boot
    _ops_center_boot.record_deploy_seen((os.environ.get("RENDER_GIT_COMMIT") or "")[:12] or None)
except Exception as _e:
    logger.warning(f"record_deploy_seen at startup: {type(_e).__name__}")
import feedback
app.register_blueprint(feedback.bp)   # 問題回報（會員送出、站主管理）
import live_quote
app.register_blueprint(live_quote.bp)    # 盤中即時報價開關（12/30）
import page_use
app.register_blueprint(page_use.bp)   # 各頁每天使用次數（只有總數）
import page_health
app.register_blueprint(page_health.bp)   # 站主裝置的畫面錯誤與載入秒數
app.before_request(members.gate)   # 登入牆：登入功能啟用後，/api/* 需登入（沒設 GOOGLE_CLIENT_ID／SECRET 時整個功能關閉）
app.before_request(request_safety.require_object)   # 寫入端點的本體必須是 JSON 物件（12/27）


def _intraday_bind():
    """★ 2026-12-22 OWNER-1222-MIS-OWNER-ONLY：記下這個請求看不看得到盤中即時資料（背景組裝工作沿用同一個值）。"""
    if request.path == "/healthz":        # 12/27：健康檢查不看身分（帶登入 cookie 時原本會去讀資料庫）
        return
    from flask import g as _g
    _g._ia_token = intraday_access.bind_request()


def _intraday_unbind(_exc):
    from flask import g as _g
    tok = getattr(_g, "_ia_token", None)
    if tok is not None:
        intraday_access.reset(tok)


app.before_request(_intraday_bind)
app.teardown_request(_intraday_unbind)
app.after_request(admin_auth.after)
import protect
protect.install(app)   # 流量湧入防護：全域限流、參數檢查、短時間快取、重端點並行上限、5xx 不外洩內容
app.after_request(members.scrub_private)   # 一般會員移除本金相關欄位（註冊在 protect 之後＝在快取寫入之前執行）


def _scrub_member_watch_stats(resp):
    """★ 2026-12-03 自選股隱私：站主的會員統計不列出「哪些股票被多少會員加入」，也不列出每位會員的自選股檔數與分組數
    （對照個人檔數變化就能推敲他加了什麼）。只保留不含股票、不對應到個人的整體統計。處理失敗時不回原始內容（fail-closed）。"""
    if request.path != "/api/admin/members" or resp.status_code != 200:
        return resp
    try:
        j = resp.get_json(silent=True)
        if not isinstance(j, dict):
            raise ValueError("unexpected body")
        j.pop("popular_watch", None)
        # 整體的自選股統計（總檔數、人數、平均、最多、分組數）在會員少時也能從前後差異推回個人檔數，一併不列
        for k in ("watch_total", "watch_users", "watch_none", "watch_avg", "watch_max", "groups_total"):
            j.pop(k, None)
        for m in j.get("members") or []:
            if isinstance(m, dict):
                m.pop("watch", None)
                m.pop("groups", None)
        resp.set_data(__import__("json").dumps(j, ensure_ascii=False))
    except Exception as e:
        logger.warning(f"_scrub_member_watch_stats: {type(e).__name__}")
        return Response('{"error":"會員統計暫時無法顯示"}', status=500, mimetype="application/json")
    return resp


app.after_request(_scrub_member_watch_stats)
app.after_request(lambda resp: _db_down_503(resp))     # 函式定義在後面，呼叫當下才查
import last_good
app.after_request(last_good.serve)     # 12/31：註冊在會員過濾與 protect 之後＝比它們先執行，頂替的內容照樣走過所有過濾


# ★ 2026-11-04（第三方 brief §3 權限 / §4#4）：敏感「寫入」操作（掃描、回填、重跑回測、資料刷新、
# 報告重建）的縱深防禦。原本這些端點僅靠 before_request 的 members.gate 擋（非機主的寫入一律 403），
# 這裡再加路由層 owner_required＋審計 log（只記動作、路徑與機主識別雜湊前綴，不記 email/IP/任何敏感值），
# 讓敏感操作「誰在何時做了什麼」有跡可循，且就算 gate 被誤設也不會放行。
from functools import wraps as _wraps


def _audit(action: str):
    try:
        import hashlib
        m = getattr(request, "member", None)
        if m is None and members.enabled():
            m = members.current_member()
        who = "owner"
        if m and m.get("email"):
            who = "u" + hashlib.sha256(m["email"].encode()).hexdigest()[:10]
        logger.info(f"[AUDIT] action={action} path={request.path} method={request.method} who={who}")
    except Exception:
        pass


def audit_kept(name: str):
    """站主操作紀錄（本體在 owner_audit.kept）。"""
    import owner_audit
    return owner_audit.kept(name)


def owner_action(name: str):
    """機主專屬敏感寫入：owner_required（非機主 403）＋審計 log。"""
    def deco(f):
        kept = audit_kept(name)(f)

        @_wraps(f)
        def inner(*a, **k):
            # ★ 12/05 稽核 SEC-11：站主寫入動作也要求自訂標頭 X-TS（跨站表單／圖片無法帶），與會員寫入一致
            if request.headers.get("X-TS") != "1":
                return jsonify({"error": "缺少必要的請求標頭"}), 403
            _audit(name)
            return kept(*a, **k)
        # 2026-12-20 資安稽核：站主敏感寫入（強制掃描、補發、回測、重建報告）也要過後台第二層密碼
        # （ADMIN_AUTH_REQUIRED=1 時生效；沒開時 admin_required 直接放行，行為不變）
        return members.owner_required(admin_auth.admin_required(inner))
    return deco


# ════════════════════════════════════════════════
# 基礎防護：健康檢查、安全標頭、頻率限制、錯誤處理
# ★ 新增：2026-10-06（第 1 層地基）
# ════════════════════════════════════════════════
import time as _time
from collections import deque as _deque

_CSP = ("default-src 'self'; "
        "script-src 'self' 'unsafe-inline'; "
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
        "font-src https://fonts.gstatic.com data:; "
        "img-src 'self' data: blob:; connect-src 'self'; worker-src 'self'; "
        "object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'self'")


def _page_csp() -> str:
    """12/27：頁面端點有交代自己的內嵌腳本（flask.g.csp_scripts）時，<script> 只允許那幾段的雜湊與本站檔案（12/28：圖表套件已不再使用）；
    沒有交代的頁面照舊。按鈕上的 onclick 屬性還沒改寫，先用 script-src-attr 維持原樣。
    不認得 -elem／-attr 的舊瀏覽器會用 script-src，行為不變。回復方式：環境變數 CSP_SCRIPT_HASH=0。"""
    hs = getattr(_flask_g, "csp_scripts", None)
    if hs is None or os.environ.get("CSP_SCRIPT_HASH", "1").strip() == "0":
        return _CSP
    base = next(d for d in _CSP.split("; ") if d.startswith("script-src "))
    elem = " ".join(["script-src-elem"] + [x for x in base.split()[1:] if x != "'unsafe-inline'"] + list(hs))
    return _CSP.replace(base, f"{base}; {elem}; script-src-attr 'unsafe-inline'")


_RATE = {}                    # ip -> 近 60 秒的請求時間
_RATE_LIMIT = 300             # 每個 IP 每分鐘最多 300 次 /api 請求（網頁一次載入約 20 次）
_ERR_ALERT = {}               # 「方法 路由樣板 例外類型」-> 上次告警時間（15 分鐘內同一鍵只通知一次）
_ERR_ALERT_LOCK = threading.Lock()
_ERR_ALERT_HOURLY = 6         # 每小時最多送幾則未預期錯誤告警（不同鍵合計）


def _client_ip():
    return request_safety.client_ip()


# ★ 2026-11-29 機構級審查：移除舊版 _rate_guard（before_request）。它與 protect.first_guard
# 重複（protect 為 240/分鐘、排在最前），且保留了「來源表超過 5000 筆就整張清空」的舊漏洞——
# 攻擊者湊滿 5000 個來源即可把所有人的計數歸零。限流統一由 protect.py 負責（已修正為只清過期鍵）。
# _RATE 保留為空 dict 僅供既有測試夾具呼叫 .clear()，不再被任何請求路徑使用。


@app.after_request
def _security_headers(resp):
    h = resp.headers
    h.setdefault("X-Content-Type-Options", "nosniff")
    h.setdefault("X-Frame-Options", "SAMEORIGIN")
    h.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    h.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=(), payment=()")
    h.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    h.setdefault("Cross-Origin-Opener-Policy", "same-origin")
    h.setdefault("Cross-Origin-Resource-Policy", "same-origin")
    h.setdefault("X-Permitted-Cross-Domain-Policies", "none")
    # 12/26 站主要求「防止資料被抓去做 AI 訓練或被其他平台轉載」：全站宣告保留文字與資料探勘權利（TDM Reservation Protocol），
    # 並請遵守 X-Robots-Tag 的爬蟲不要把內容拿去訓練；資料端點另外不收錄、不留存。公開頁仍可被搜尋引擎收錄。
    h.setdefault("tdm-reservation", "1")
    if request.path.startswith(("/api/", "/auth/")):
        h.setdefault("X-Robots-Tag", "noindex, nofollow, noarchive, noai, noimageai")
        h["Cache-Control"] = "no-store"          # 帶登入狀態的回應不讓瀏覽器或中間代理快取
        h.pop("Server", None)
        if request.path == "/api/state" and resp.status_code == 200:      # 12/31：開著的舊分頁靠這個知道網站已更新（前端 pgVer）
            try:
                import assets
                owner = _viewer_is_owner()
                h["X-Page"] = ("o" if owner else "m") + assets.page(owner=owner)[1][:12]
            except Exception as e:
                logger.debug(f"頁面版本標頭略過：{type(e).__name__}")
    else:
        h.setdefault("X-Robots-Tag", "noai, noimageai")
    if "text/html" in (resp.content_type or ""):
        csp, live = _page_csp(), live_quote.csp_source() if request.path == "/" else ""     # 12/30：有開放盤中報價的人，首頁才允許連到富果
        h.setdefault("Content-Security-Policy", csp.replace("connect-src 'self'", f"connect-src 'self' {live}") if live else csp)
        # 應用殼（dashboard.html）每次都重新驗證，避免瀏覽器用 12 小時舊快取、部署後看不到新版
        # 12/20：首頁依身分不同（站主專屬段落只給站主），保留 index() 設的 private
        # 12/24 交易安全中心：本身設 no-store 的頁面（/trading）維持不快取
        if "no-store" not in h.get("Cache-Control", ""):
            h["Cache-Control"] = "private, no-cache" if "private" in h.get("Cache-Control", "") else "no-cache"
    return resp


@app.route("/healthz")
def healthz():
    """輕量健康檢查：不碰資料庫與外部資料源，只代表程序活著。
    ★ 2026-11-13（外部審查 P0「無法證明程式碼版本＝正式執行版本」）：附上部署中的 commit 與策略版本，
    任何人都能核對線上跑的是不是 main 的那一版。commit 取自平台注入的環境變數，取不到就回 None，不猜。"""
    import os as _os
    _cfg = None
    try:
        import strategy_version as _sv
        _cfg = _sv.config_hash()[:12]
    except Exception:
        pass
    return jsonify({"ok": True, "t": int(_time.time()),
                    "commit": (_os.environ.get("RENDER_GIT_COMMIT") or "")[:12] or None, "config_version": _cfg})


_HEARTBEAT_SCHED_STALE_MIN = 130     # 健檢每小時 :17 跑一次；超過 2 小時 10 分沒跑＝排程器停了
_HEARTBEAT_FINAL_DUE = (9, 0)        # 08:20 定案、08:55 備援；09:00 仍沒有完成標記＝今天正式定案沒完成
_HEARTBEAT_TICK_STALE_MIN = 5        # 每分鐘的排程器心跳超過 5 分鐘沒更新＝排程器停了


def _heartbeat_snapshot() -> dict:
    """心跳判斷（站外監測 /api/public/heartbeat 與站主維運中心共用）。回傳完整內容（含原因代碼）；
    授權、脫敏與 HTTP 狀態碼由各呼叫端處理。read_errors＝資料庫讀取失敗的項目（此時判斷依據不完整）。"""
    from state_store import store
    problems, read_errors = [], []
    now = datetime.now(TZ_TAIPEI)
    today = now.strftime("%Y-%m-%d")

    def _rm(key):
        st, v = store.read_meta(key)
        if st == "error":
            read_errors.append(key.split(":")[0])
        return v if st == "ok" else None

    hw = _rm(_HEALTH_WATCH_KEY)
    hw = hw if isinstance(hw, dict) else {}       # 格式不對（例如被寫成陣列）當沒有健檢紀錄，不讓端點回 500
    age_min = None
    try:
        age_min = round((datetime.now(timezone.utc) - datetime.fromisoformat(hw.get("checked_at"))).total_seconds() / 60)
    except Exception:
        pass
    tick_min = None
    try:
        import jobrun
        _tk = _rm(jobrun.TICK_KEY) or {}       # 與 jobrun.tick_age_min() 同算法，但讀取失敗會記進 read_errors
        tick_min = round((datetime.now(timezone.utc) - datetime.fromisoformat(_tk["at"])).total_seconds() / 60, 1)
    except Exception:
        pass
    if tick_min is not None:
        if tick_min > _HEARTBEAT_TICK_STALE_MIN:
            problems.append("scheduler_stale")      # 每分鐘的排程器心跳停了
    elif age_min is None or age_min > _HEARTBEAT_SCHED_STALE_MIN:
        problems.append("scheduler_stale")          # 新版心跳尚無紀錄時，退回看每小時健檢
    if hw.get("verdict") == "fail":
        problems.append("health_fail")              # 站內健檢異常（Telegram 也壞掉時，這是第二條通知管道）
    trading = None
    final = None
    cal_src = None
    try:
        import freshness
        import data_fetcher as _df
        _c0 = _df.holiday_calendar_source()
        trading = freshness.is_trading_day(now)
        # 交易日判斷前後都是官方表，才算這次用的是官方表（中間到期或剛補回都保守標內建清單）
        cal_src = "official" if _c0 == "official" and _df.holiday_calendar_source() == "official" else "static"
    except Exception:
        pass
    if trading:
        final = _rm(f"consensus_done:{today}") or _slot_done_finalized(_rm(f"scan_slot_done:{today}:0820"))
        if (now.hour, now.minute) >= _HEARTBEAT_FINAL_DUE and not final and not _final_rechecking(_rm, today, now):
            problems.append("finalize_missing")     # 今天 08:20 正式定案（含 08:55 備援）沒完成
    return {"ok": not problems, "problems": problems, "at": now.isoformat(timespec="seconds"),
            "trading_day": trading, "scheduler_checked_min_ago": age_min, "scheduler_tick_min_ago": tick_min,
            "health_verdict": hw.get("verdict"),
            "finalize_done_today": (bool(final) if trading else None),
            "finalize_mode": (final or {}).get("mode") if isinstance(final, dict) else None,
            "read_errors": read_errors, "calendar_source": cal_src}


_HB_AUTH_LAST = {"via": None, "at": None}      # 最近一次帶正確金鑰的站外監測用哪種方式（header／query）；只在記憶體


def _heartbeat_token_ok() -> bool:
    """心跳金鑰檢查：標頭（新，建議）或網址參數 ?key=（舊，相容）。未設 HEARTBEAT_TOKEN＝一律不通過。"""
    import hmac as _hm
    tok = os.environ.get("HEARTBEAT_TOKEN", "")
    if not tok:
        return False
    hdr, kind = request.headers.get("X-Heartbeat-Token"), "header"
    if hdr is None:
        auth = request.headers.get("Authorization", "")
        if auth[:7].lower() == "bearer ":
            hdr, kind = auth[7:].strip(), "bearer"
    via = None
    if hdr is not None and _hm.compare_digest(str(hdr).encode(), tok.encode()):
        via = kind
    elif "key" in request.args and _hm.compare_digest(str(request.args.get("key", "")).encode(), tok.encode()):
        via = "query"
    if via:
        _HB_AUTH_LAST.update(via=via, at=_time.time())
    return via is not None


# 2026-12-06 系統檢查：iOS「加入主畫面」與 Safari 會固定要 /apple-touch-icon(-precomposed).png，原本 404。
# 與 /favicon.ico 同一個標誌（12/28 換新標誌，形狀見 brand.py），180×180 PNG，內嵌避免另外放靜態檔。
_APPLE_ICON_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAALQAAAC0CAMAAAAKE/YAAAAAwFBMVEX0+Pn0zlrzzVnyzFnxzFnuylnsyVnsyFjqx1jpxljnxVjlxFjkwlfhwVfgwFfc"
    "vVbWuVbMslTFrVPAqlO9p1K7p1K2o1KzoVGRoaeklk+Ui02PiEyMhUyJhEuFgUuAfUt7ekpyd1dedX1ddHxdc3ttcEhrb0dma0dfZkZeZkZdZkZdZUZK"
    "YmxSXUVKWERKWENEVEM+UEI2TEkuSVUxRkApQkMnQD8kPT8iPD8fOj4dOD4cNz4ZNj4WND0TMj0SMT3LD6rxAAADK0lEQVR42u3ca0/iUBAGYI8sCoJy"
    "W1GuNu6CFxaBUCiUyvz/f7XRD5rszimnxtK3yTvfCU8mcHrmAieSwzghmmiiiSaaaKKJJppoookmmmiiiSaaaKKJJppoookmmmiiiSaa6JTQqz/2WH7l"
    "3aPAX8xnbxGkhr4/scdtMq4/ueu0yuYjJujo6fCmYv4JaPR+2qkaJZ5x0duhKkbO9M6zkXEzPakZkzP0qm1MztB7r2Tyht60jMkb2q+Z7NC/P433CR7j"
    "07IxEJlOcNV4PDW5Qz+4mMHQbmYs9IubGQq9rpjcoV+bJn/orskf+slBW2tev8UMBR1cxHLb3tzfpl/YJkR37OCr7jQ6UjWeDL2wki+Gu+O1EJKhGxZy"
    "sRuIgKLHFnN1cdxmTRJ0eKmb677goge6uREILjrQy6v2ToDRff2zEQowenOmnhsLQUbriR4JMlpPdEug0T3N/MOHRofnGror0GhPM1dCaPS+lua3MCW0"
    "evev77HR6vXuQaDRczXRr1mh3UItWMYCjV4XtPL1FRvdT/noSAO903pK1QgbPdISPRBsdF0xF1bY6KmW6I5go9XB2wwb7avFrGCju6k/WL4fvdVq8EqE"
    "jb7TEt0XaLT6YCmssdHeMc67b0ZH6lRobn/B8vOq+ysrtJropkCjI7VP+oSNVo+O2h4avVa7Sp5Ao9Uq6zyERqvlrOkJNFrtG5xtoNHqt/BQxZIxeq6V"
    "4Ka0RUaH+mbVUIDRO31R8FCiM0VvLLPZQ4nOEu3XLUP7CBe9sIxmzaOgooPumcXsMBbKBr0dWJcbXcZCGaA345uYVd2eoKG3/tz7GbvrcxmioGfvO1LN"
    "wzu6xkwFBe2y/ZWkTYqFbu3zh646tjqQ0Kcvkjv0qfPIEAjtPubEQScYZKGgi0l+hAWCvorbUrqN+cVJhuhG7FkHiS704q/9iOj6oQU2PHRxcHBmj4Yu"
    "dhzu/FjoUs/psoGEbo4cN/uzQT//By5fD91XBAHQ9XZvnGzhNRt0MPuIr+znLmP+lWCVGholiCaaaKKJJppoookmmmiiiSaaaKKJJppoookmmmiiiSaa"
    "aKKJJjpB/AU9kbnb76ZhZgAAAABJRU5ErkJggg==")


def _redact(text: str) -> str:
    """送到 Telegram 的錯誤訊息先遮蔽金鑰（規則在 redact.py，日誌與所有告警共用）。"""
    return redact.text(text)


@app.errorhandler(Exception)
def _unhandled(e):
    from werkzeug.exceptions import HTTPException
    if isinstance(e, HTTPException):
        if e.code == 405 and request.path.startswith("/api/"):     # 12/27：更新前就開著的頁面會用舊的方式呼叫，要看得懂該怎麼做
            resp = e.get_response()                                # 保留 Allow 標頭
            resp.data, resp.mimetype = jsonify({"error": "頁面已更新，請重新整理後再試"}).data, "application/json"
            return resp
        return e
    import req_budget as _rbx
    if isinstance(e, _rbx.Pending):          # 12/27：外部來源還在讀（各端點沒有自己處理時）→ 503 可重試，不是程式錯誤
        return _pending_response("資料")
    import db_guard
    db_down = db_guard.is_down_error(e)
    if db_down:
        logger.error(f"資料庫暫時不能用 {request.method} {request.url_rule.rule if request.url_rule else request.path}: {type(e).__name__}")
    else:
        logger.exception(f"未處理的錯誤 {request.method} {request_safety.printable(request.path)}: {request_safety.printable(e)}")
    try:
        # 12/16 系統審查：原本以實際路徑去重，帶參數的端點（/api/x/<code>）換一個代號就是新鍵，告警會洗版、字典只增不減，
        # 而且在請求執行緒內同步送出（Telegram 重試＋SMTP 可佔住執行緒數十秒）。
        # 改以路由樣板＋例外類型去重、加鎖、過期即清、每小時最多 _ERR_ALERT_HOURLY 則，送出改到背景執行緒。
        now = _time.time()
        rule = getattr(request.url_rule, "rule", None) or "（沒有對應的端點）"      # 通知只寫端點樣板，不寫請求帶來的字
        key = "資料庫暫時不能用" if db_down else f"{request.method} {rule} {type(e).__name__}"    # 資料庫斷線時每個端點都會出錯，只通知一次
        msg = f"網站發生未預期錯誤\n{request.method} {rule}\n{type(e).__name__}: {_redact(str(e))[:160]}"
        send = False
        with _ERR_ALERT_LOCK:
            for k in [k for k, t in _ERR_ALERT.items() if now - t > 3600]:
                _ERR_ALERT.pop(k, None)
            recent = sum(1 for t in _ERR_ALERT.values() if now - t <= 3600)
            if now - _ERR_ALERT.get(key, 0) > 900 and recent < _ERR_ALERT_HOURLY:
                _ERR_ALERT[key] = now
                send = True
        if send:
            def _bg(m=msg):
                try:
                    from telegram_bot import send_alert
                    send_alert(m, "error")
                except Exception:
                    pass
            threading.Thread(target=_bg, daemon=True, name="err-alert").start()
    except Exception:
        pass
    if db_down:
        return _db_down_response()
    if request.path.startswith("/api/"):
        return jsonify({"error": "伺服器發生錯誤，已通知管理員"}), 500
    return "伺服器發生錯誤", 500


def _db_down_response():
    """★ 2026-12-27：資料庫暫時不能用 → 503＋Retry-After（可重試），不回 500，也不回看起來正常的空資料。"""
    if request.path.startswith("/api/"):
        r = jsonify({"error": "資料庫暫時無法讀取，請稍後再試", "code": "db_unavailable"})
    else:
        r = Response("網站暫時忙碌，請稍後重新整理", mimetype="text/plain; charset=utf-8")
    r.status_code = 503
    r.headers["Retry-After"] = "5"
    r.headers["Cache-Control"] = "no-store"
    return r


def _db_down_503(resp):
    """after_request：端點自己接住例外、回了 500，但原因是資料庫用不了 → 同樣改成 503＋Retry-After。
    註冊在 protect 之後＝比它先執行（protect 保留代碼 db_unavailable）。只改 500，不動其他狀態。"""
    try:
        from flask import g as _g
        if resp.status_code == 500 and getattr(_g, "_db_down", False) and request.path.startswith("/api/"):
            return _db_down_response()
    except Exception:
        pass
    return resp


# ★ 2026-12-02 挑戰者策略（新量化）影子並行：docs/design/CHALLENGER_INTERFACE_1202.md
@app.route("/api/public/challenger/upload", methods=["POST"])
def api_challenger_upload():
    """新量化每日上傳候選清單（只記錄、不推播）。未設 CHALLENGER_UPLOAD_TOKEN＝功能關閉（回 403）。
    權限：Authorization: Bearer <CHALLENGER_UPLOAD_TOKEN>（常數時間比較）；本體上限 256KB、一次最多 200 筆。"""
    import challenger
    if not challenger.upload_enabled():
        return jsonify({"error": "功能未啟用"}), 403        # 寫入端點拒絕一律 401／403（test_attack_sim）
    if not challenger.token_ok(request.headers.get("Authorization", "")):
        return jsonify({"error": "unauthorized"}), 401
    if (request.content_length or 0) > challenger.MAX_BODY_BYTES:
        return jsonify({"error": f"本體超過 {challenger.MAX_BODY_BYTES // 1024}KB"}), 413
    payload = request.get_json(silent=True)
    if payload is None:
        return jsonify({"error": "本體必須是 JSON"}), 400
    try:
        from stock_universe import get_stock_info_any

        def _ref(tk):
            info = get_stock_info_any(tk) or {}
            return info.get("close") or None
        res = challenger.ingest(payload, ref_close=_ref)
        return jsonify(res), (200 if res.get("ok") else 422)
    except Exception as e:
        logger.error(f"api_challenger_upload: {e}", exc_info=True)
        return jsonify({"error": "處理失敗"}), 500


@app.route("/api/health")
def api_health():
    import req_budget as _rb
    try:
        import health
        # ★ 2026-12-20 載入效能：健康檢查會實際連各來源；來源卡住時原本超過 2 分鐘。背景跑（同一時間只一份），最多等 8 秒，
        # 等不到回上一次的結果（標 stale＋取得時間）或 503 可重試
        try:
            out, lg = _bounded_payload("health", health.run_health, _HEALTH_WAIT, fresh_ttl=30.0)
        except _rb.Pending:
            return _pending_response("健康檢查")
        if lg and isinstance(out, dict):
            out = dict(out, stale=True, stale_fetched_at=lg.get("fetched_at"))
        return jsonify(out)
    except Exception as e:
        logger.error(f"api_health: {e}"); return jsonify({"error": str(e)}), 500


def _ops_context() -> dict:
    """維運中心需要的 app 內部狀態（程序啟動時間、首頁資料耗時、心跳、版本）。只讀。"""
    ctx = {"commit": (os.environ.get("RENDER_GIT_COMMIT") or "")[:12] or None, "config_version": None,
           "proc_start": _PROC_START, "uptime_s": _time.time() - _PROC_START,
           "state_n": _STATE_TIMING["n"], "state_slow": _STATE_TIMING["slow"], "state_p95_ms": None, "heartbeat": None}
    try:
        import strategy_version as _sv
        ctx["config_version"] = _sv.config_hash()[:12]
    except Exception:
        pass
    tot = sorted(r["total_ms"] for r in list(_STATE_TIMING["recent"]))
    if tot:
        ctx["state_p95_ms"] = tot[min(len(tot) - 1, int(0.95 * len(tot)))]
    try:
        ctx["heartbeat"] = _heartbeat_snapshot()      # 內含 calendar_source：心跳判斷交易日時實際用的日曆
    except Exception as e:
        logger.warning(f"_ops_context heartbeat: {e}")       # 留 None → 卡片標「讀不到」
    # OD-1205-11：站外監測帶金鑰的方式（只回方式與時間，不回金鑰）
    ctx["hb_auth"] = {"token_set": bool(os.environ.get("HEARTBEAT_TOKEN")), **_HB_AUTH_LAST}
    return ctx


@app.route("/api/signal_check/<key>")
def api_signal_check(key):
    try:
        import health
        return jsonify(health.check_signal(key, owner=members.viewer_is_owner()))   # 12/05 稽核 NEW-01
    except Exception as e:
        logger.error(f"api_signal_check: {e}"); return jsonify({"error": str(e)}), 500


@app.route("/api/settings")
def api_settings():
    """唯讀：目前生效的策略與風控參數，附白話說明。調整需改程式碼並部署，避免無帳號機制下被任意竄改。"""
    from config import THRESH, SHORT_SIGNAL_THRESH, SHORT_MAX_SENTIMENT, CIRCUIT_BREAKER, MAX_RISK_PER_TRADE, MAX_DAILY_RISK, MAX_PORTFOLIO_RISK, MAX_SIMULTANEOUS_POSITIONS, ACCOUNT_BALANCE_TWD, SWING_PARAMS
    from config import (LONG_SIGNAL_THRESH as _LONG_T, LONG_REQUIRE_WEEKLY_BULLISH as _LONG_WEEKLY,
                        ENABLE_SHORT_SIGNALS as _SHORT_ON)
    try:
        from fund_score import fund_adjustment  # noqa
    except Exception:
        pass
    import risk_manager as _rm
    _rb = _rm.risk_basis()
    g = lambda k, v, note: {"key": k, "value": v, "note": note}
    return jsonify({"groups": [
        {"title": "進場門檻", "items": [
            g("做多最低分數（正式訊號）", _LONG_T.get("min_score"), "最終分數達此分才發正式訊號（2026-11-12 由 65 提高；依 2020–2026 重播的樣本外證據）"),
            g("做多週線條件", "須偏多" if _LONG_WEEKLY else "不限", "週線不是偏多的做多不發正式訊號（原本只扣 2 分）"),
            g("影子觀察下限", THRESH.get("min_score"), "達此分但未達正式門檻的做多，只記成假想單追蹤結果，不發訊號"),
            g("做多最低 ADX", THRESH.get("min_adx"), "趨勢強度，低於此值視為盤整不進場"),
            g("做多最低量比", THRESH.get("min_vol_ratio"), "今日量／均量"),
            g("最低風報比 (TP1)", THRESH.get("min_rr"), "到第一目標的獲利／停損風險"),
            g("放空正式訊號", "開放" if _SHORT_ON else "停發", "2026-11-12 起停發：重播 1,305 筆放空在兩個期間皆顯著虧損。通過全部放空關卡者仍記成假想單追蹤"),
            g("做空最低分數", SHORT_SIGNAL_THRESH.get("min_score"), "放空關卡保留（供假想單判定「若開放會不會發」）：門檻更高且週線必須偏空"),
            g("做空允許的大盤情緒上限", SHORT_MAX_SENTIMENT, "大盤情緒分數低於此值才允許做空")]},
        {"title": "掃描池", "items": [
            g("最低收盤價", 5, "元；低於此價不掃"),
            g("最低單日成交量", THRESH.get("min_avg_volume"), "張；流動性門檻")]},
        {"title": "資金與風控", "items": [
            g("帳戶本金（試算用）", ACCOUNT_BALANCE_TWD, "TWD；建議張數依此計算，請至環境變數 ACCOUNT_BALANCE_TWD 改成你的實際本金"),
            g("單筆預算（每筆上限）", f"{MAX_RISK_PER_TRADE*100:.1f}%", "每筆停損時最多虧本金的比例（歷史訊號顯示的是該筆產生當時的實算風險%，非一律等於此上限）"),
            # ★ 2026-12-06 OD-D05（站主確認正式口徑）：6% 未平倉風險上限＝實際硬閘；15%＝組合風險警示（不擋單）
            g("未平倉風險上限（實際硬閘）", f"{_rb.get('open_risk_cap_pct', MAX_DAILY_RISK*100):.1f}%",
              "發訊號前：既有未平倉部位的停損風險＋新訊號風險合計不得超過；超過時縮小建議股數或不發"),
            g("單日虧損熔斷", f"{MAX_DAILY_RISK*100:.1f}%", "單日（台北時間午夜起算）已實現虧損達此比例即暫停新訊號，"
              "延續到下一個交易日的盤前場次（遇週末、休市日順延）；虧損紀錄無法讀取時同樣暫停"),
            g("組合風險警示門檻", f"{MAX_PORTFOLIO_RISK*100:.0f}%", "所有進行中部位『最壞同時停損』總和超過時在組合風險面板警示，不擋新訊號（正式發訊以未平倉風險上限控管）"),
            g("同時持倉上限", MAX_SIMULTANEOUS_POSITIONS, "達上限即暫停發新訊號"),
            g("單日最多訊號", CIRCUIT_BREAKER.get("max_daily_signals"), "避免一天塞太多單"),
            g("訊號有效天數", CIRCUIT_BREAKER.get("signal_expire_days"), "日曆天；超過仍有未出場部位即以收盤結案。2026-11-12 由 15 天延長為 60 天（停損與分批停利不變）；在此之前發出的訊號維持 15 天")]},
        {"title": "停損停利（依市值規模）", "items": [
            g(k, f"停損 {v['sl_atr_mult']} ATR；TP1 {v['tp1_rr']}R／TP2 {v['tp2_rr']}R／TP3 {v['tp3_rr']}R", "") for k, v in SWING_PARAMS.items()]},
        {"title": "基本面加減分（做多）", "items": [
            g("基本面 ≥80", "+5", "月營收／獲利／估值綜合分"), g("≥65", "+3", ""), g("≥50", "+1", ""),
            g("≥35", "−3", ""), g("≥20", "−7", ""), g("<20", "−12", "基本面明顯轉弱的標的降低排序")]},
    ], "risk_basis": _rb,
       "note": f"參數為唯讀（config_version {_rb.get('config_version') or '—'}，凍結日 {_rb.get('effective_at') or '—'}）。"
               "風控各上限（單筆預算／未平倉風險上限／單日虧損熔斷／組合風險警示門檻）語意不同、各頁一律引用同一來源、不各自硬編。"
               "調整前需有足夠的結案樣本，經站主核准並留下紀錄後才改程式部署。"})


@app.route("/api/audit")
def api_audit():
    try:
        import audit
        return jsonify(audit.get_audit(refresh=request.args.get("refresh") == "1"))
    except Exception as e:
        logger.error(f"api_audit: {e}"); return jsonify({"error": str(e)}), 500


def _viewer_is_owner() -> bool:
    """目前瀏覽者是否為站主（登入功能關閉＝單人模式時由會員模組回報）。判斷失敗一律當成非站主（寧可少給）。"""
    try:
        return bool(members.viewer_is_owner())
    except Exception:
        return False


# ★ 2026-12-03 自選股隱私（使用者要求）：誰加了哪些自選股、這些股票的重大訊息／警示／月營收通知，
# 只有加的人自己看得到。一般會員的通知中心只列全站公開的類別（state_store.PUBLIC_EVENT_SQL，在資料層先篩再取筆數）。


@app.route("/api/events")
def api_events():
    from state_store import store
    from execution import relabel_exit_text
    try:
        lim = max(1, min(int(request.args.get("limit", 60) or 60), 500))
    except ValueError:
        lim = 60
    owner = _viewer_is_owner()
    try:
        evs = store.get_events(limit=lim, public_only=not owner, strict=True)
    except Exception as e:
        return _db_unreadable("公告", e)
    if not owner:
        for e in evs:
            e.pop("id", None)          # 全站流水號的缺號會透露中間有幾則私人通知
        # 2026-12-03 使用者：會員的通知中心＝全站市場公告＋「自己」自選股的重大訊息（依本人清單即時篩，不寫入共用通知表）
        _own = _member_own_codes()
        evs = sorted(evs + _member_watch_news_events(codes=_own) + _member_watch_move_events(_own),
                     key=lambda e: e.get("ts") or "", reverse=True)[:lim]
    from protect import mask_internal
    for e in evs:                                   # 舊紀錄「停利一＋停損」顯示為「停利一＋保本出場」（資料庫原文不改）
        if e.get("kind") == "result":
            e["title"] = relabel_exit_text(e.get("title"), e.get("body"))
        # 12/06：站主的系統警報原文可能夾帶內部錯誤細節；只遮該片段（含其後整段原始錯誤），不讓整則被換成固定訊息
        # （資料庫原文不改）。其餘類別與會員看到的內容維持原本的整段攔截（protect 回應淨化）。
        if owner and e.get("kind") == "system":
            e["title"], e["body"] = mask_internal(e.get("title")), mask_internal(e.get("body"))
    return jsonify({"events": evs, **({"watch_news_unread": True} if getattr(_flask_g, "watch_news_unread", False) else {})})


# ── 2026-11-28 全站資安稽核：自選股寫入消毒（防儲存型 XSS；只清輸入、不改既有正常行為）──
_WL_TICKER_RE = _re.compile(r"^[0-9A-Za-z][0-9A-Za-z.\-]{0,15}$")

def _wl_scrub(v, limit: int) -> str:
    """自由文字欄位（名稱／備註）消毒：移除控制字元與 HTML/屬性危險字元、收斂空白、限長。"""
    s = _re.sub(r"[\x00-\x1f\x7f]", "", str(v or ""))
    s = _re.sub(r"[<>&\"'\\]", "", s)
    return _re.sub(r"\s+", " ", s).strip()[:limit]

@app.route("/api/watchlist", methods=["GET", "POST", "DELETE"])
def api_watchlist():
    from state_store import store
    if request.method == "GET":
        return jsonify({"watchlist": store.watchlist_get()})
    if request.headers.get("X-TS") != "1":     # 2026-12-24 資安 PR-B：寫入也要求自訂標頭（擋跨站觸發），與其他寫入一致
        return jsonify({"error": "請求來源不正確"}), 403
    j = request_safety.json_body()
    t = j.get("ticker") or request.args.get("ticker") or ""
    t = t.strip() if isinstance(t, str) else "?"          # 不是文字（數字、陣列、物件）：下面的格式檢查會回 400
    if not t: return jsonify({"error": "ticker required"}), 400
    if not _WL_TICKER_RE.match(t):
        return jsonify({"error": "invalid ticker"}), 400
    if request.method == "POST":
        code = _re.sub(r"[^0-9A-Za-z]", "", str(j.get("code") or ""))[:8]
        name = _wl_scrub(j.get("name"), 40)
        note = _wl_scrub(j.get("note"), 200)
        store.watchlist_add(t, code, name, note)
    else:
        store.watchlist_remove(t)
    return jsonify({"watchlist": store.watchlist_get()})

@app.route("/api/watchlist/cards")
def api_watchlist_cards():
    """登入功能關閉（單人模式）時，總覽自選股卡改讀站內自選股，欄位與 /api/my/watchlist?view=cards 相同。"""
    from state_store import store
    import members as _m
    items = []
    for w in store.watchlist_get() or []:
        t = str(w.get("ticker") or "")
        c = str(w.get("code") or t.split(".")[0]).upper()
        if c:
            items.append({"code": c, "name": w.get("name", ""), "market": "OTC" if t.upper().endswith(".TWO") else "TSE"})
    return jsonify({"items": _m.build_rows(items[:12], "cards")})


def _research_short(p) -> bool:
    """ETF 放空（代號 00 開頭的空單）：只算研究用途，與績效統計同一判斷。"""
    return p.get("direction") == "sell" and str(p.get("code") or "").startswith("00")


def _account_aggregates(views, balance, realized=0.0):
    """★ 2026-11-11 LIVE02：帳戶概況聚合，把多單資產與空單名目分開，不混為「淨權益」。
    - 多單：買進＝持有資產，佔用現金（成本）；long_market_value＝現價市值。
    - 空單：賣空＝名目曝險/負債方向，不佔用買進現金（保證金另計，本系統未模擬）；
      short_notional＝現價名目，不計入持股市值，也不從可用現金扣除。
    - cash_available＝帳戶資金＋已實現損益合計−多單成本（空單名目不佔現金）。2026-12-09 站主回報：原本沒加已實現損益，
      可用現金＋持股市值會跟權益曲線對不起來；realized＝None（讀取失敗）時現金與帳戶淨值都留空，不當成 0。
    - equity_total＝帳戶資金＋已實現＋未實現（帳戶淨值）。ETF 放空只算研究用途，已實現不計入，
      未實現也不計入帳戶淨值（Codex 第 4 輪 B2；unrealized_pnl 欄位照舊含全部部位）。
    - unrealized_pnl／cur_risk 皆依方向正確計算。"""
    long_mv = short_notional = long_cost = short_entry_notional = 0.0
    unreal = unreal_acct = cur_risk = 0.0
    n_long = n_short = 0
    # ★ 2026-12-05 稽核 NEW-08：任一部位取不到現價 → 依現價計算的合計（市值、空單名目、未實現損益、目前風險）
    # 留空，不拿進場價代替；成本與檔數照算。price_missing＝取不到現價的檔數。
    missing = sum(1 for p in views if p.get("last") is None)
    # ★ 2026-12-05 稽核 RISK-02：缺停損價 → 目前風險未知（原本多單會算成整個市值、空單算成 0），合計留空
    no_stop = sum(1 for p in views if not p.get("stop"))
    # ★ 2026-12-06（Codex 審查 MEDIUM）：缺進場價 → 不當成 0 元成本（否則可用現金會等於全部本金），依進場價算的合計留空
    no_entry_l = sum(1 for p in views if p.get("direction") == "buy" and not p.get("entry"))
    no_entry_s = sum(1 for p in views if p.get("direction") != "buy" and not p.get("entry"))
    # ★ 2026-12-09（Codex 第 5 輪）：缺股數不當成 0 股（否則成本、市值都少算，可用現金與淨值看似完整）
    no_sh_l = sum(1 for p in views if p.get("direction") == "buy" and p.get("shares") is None)
    no_sh_s = sum(1 for p in views if p.get("direction") != "buy" and p.get("shares") is None)
    # 帳戶淨值只看實際計入的部位（ETF 放空是研究用途，它缺現價不該讓淨值留空）
    _acct = [p for p in views if not _research_short(p)]
    acct_gap = any(p.get("last") is None or not p.get("entry") or p.get("shares") is None for p in _acct)
    # 方向不明（不是 buy 也不是 sell）：分不出多空，依方向計算的金額全部留空（Codex 第 6、7 輪）
    bad_dir = sum(1 for p in views if p.get("direction") not in ("buy", "sell"))
    for p in views:
        sh = p.get("shares") or 0
        entry = p.get("entry") or 0
        last = p.get("last") if p.get("last") is not None else entry
        stop = p.get("stop") or 0
        buy = p.get("direction") == "buy"
        if buy:
            long_mv += last * sh; long_cost += entry * sh; n_long += 1
        else:
            short_notional += last * sh; short_entry_notional += entry * sh; n_short += 1
        _u = ((last - entry) if buy else (entry - last)) * sh
        unreal += _u
        if not _research_short(p):
            unreal_acct += _u
        cur_risk += max(0.0, ((last - stop) if buy else (stop - last))) * sh
    if bad_dir:
        return {"long_market_value": None, "short_notional": None, "long_cost": None, "short_entry_notional": None,
                "cash_available": None, "realized_pnl_total": None if realized is None else round(realized, 0),
                "equity_total": None, "unrealized_pnl": None, "cur_risk": None,
                "n_long": n_long, "n_short": n_short - bad_dir, "direction_missing": bad_dir,
                "price_missing": missing, "stop_missing": no_stop, "entry_missing": no_entry_l + no_entry_s}
    return {
        "long_market_value": None if (missing or no_sh_l) else round(long_mv, 0),
        "short_notional": None if (missing or no_sh_s) else round(short_notional, 0),
        "long_cost": None if (no_entry_l or no_sh_l) else round(long_cost, 0),
        "short_entry_notional": None if (no_entry_s or no_sh_s) else round(short_entry_notional, 0),
        "cash_available": (round(balance + realized - long_cost, 0)
                           if (balance and not (no_entry_l or no_sh_l) and realized is not None) else None),
        "realized_pnl_total": None if realized is None else round(realized, 0),
        "equity_total": (round(balance + realized + unreal_acct, 0)
                         if (balance and realized is not None and not acct_gap) else None),
        "unrealized_pnl": None if (missing or no_entry_l or no_entry_s or no_sh_l or no_sh_s) else round(unreal, 0),
        "cur_risk": None if (missing or no_stop or no_sh_l or no_sh_s) else round(cur_risk, 0),
        "n_long": n_long, "n_short": n_short,
        "price_missing": missing, "stop_missing": no_stop, "entry_missing": no_entry_l + no_entry_s,
    }


# 2026-12-04 速度：前端有 8 處會讀 /api/positions（角標、總覽、部位頁…），一開頁常同時打好幾次；
# 實測 12/04 11:40 兩個同時的請求各花 6.9／7.3 秒（每筆部位各查一次日 K，盤中快取 5 分鐘到期就要重抓）。
# protect 的回應快取（20 秒、站主與會員分開）只在第一個請求算完後才生效，同時進來的請求仍各算一次。
# 改成同時進來的請求只算一次、結果共用 15 秒（站主與會員共用同一份計算；站主本金欄位仍由 members.scrub_private
# 逐次移除）。價格來源本身就是 5 分鐘快取的日 K，多十幾秒不改變資料新鮮度等級。
_POS_TTL = 15.0
_POS_CACHE = {"at": 0.0, "data": None}
_POS_WAIT = 8.0        # 1/2：網頁最多等 8 秒；等不到回「讀取中」，前端稍後再查，畫面沿用的那份會標幾點載入


def _positions_refresh():
    data = _positions_payload()
    _POS_CACHE.update(at=_time.time(), data=data)
    return data


@app.route("/api/positions")
def api_positions():
    if _POS_CACHE["data"] is not None and _time.time() - _POS_CACHE["at"] < _POS_TTL:
        return jsonify(_POS_CACHE["data"])
    import req_budget as _rb
    try:                                              # 同時進來的請求共用同一個背景工作，不各算一份、也不無限期排隊
        return jsonify(_rb.run("positions", _rb.web_job(_positions_refresh), _POS_WAIT))
    except _rb.Pending:
        return _pending_response("持倉資料")
    except Exception as e:
        # ★ 12/05 Codex 審查：資料庫讀不到時原本回空清單（200）且快取 30 秒 → 會員看到「目前沒有進行中的訊號」。
        # 改回 503、不快取，前端顯示「載入失敗」
        logger.error(f"api_positions: 持倉資料讀取失敗: {e}")
        return jsonify({"error": "持倉資料暫時無法讀取", "code": "positions_unreadable"}), 503


def _positions_payload():
    from state_store import store
    rows = store.get_recent_signals(limit=60, days_back=30, strict=True)
    open_rows = store.get_open_signals(strict=True)      # ★ 2026-12-03：未平倉不設日期窗（持有期 60 天）
    closed = [r for r in rows if r.get("result") not in ("pending", None, "unfilled")]   # 未成交不算出場紀錄
    from config import ACCOUNT_BALANCE_TWD, MAX_SIMULTANEOUS_POSITIONS
    # account_balance 只給站主（members._PRIVATE_KEYS 會對一般會員移除）；前端用它算資金使用率，
    # 不再從 risk_twd ÷ risk_pct 反推（四捨五入後會出現 499,371 這種錯誤本金）
    # ★ 2026-12-03 速度稽核：原本逐筆依序算（每筆可能要等一次 K 線查詢，最多約 60 筆、實測 40 秒），
    # 改成最多 6 筆同時算，結果順序不變
    # ★ 12/31：已結案的 30 筆只列進出場紀錄，不再逐檔抓日 K（原本占了四分之三的時間與查詢）
    with _cf.ThreadPoolExecutor(max_workers=6, thread_name_prefix="posview") as _ex:
        open_views = list(_ex.map(_position_view, open_rows))
    return {"open": open_views,
            "closed": [_position_view(r, bars=False) for r in closed[:30]],
            "account": _account_aggregates(open_views, ACCOUNT_BALANCE_TWD, store.realized_pnl_total()[1]),
            "account_balance": ACCOUNT_BALANCE_TWD, "max_positions": MAX_SIMULTANEOUS_POSITIONS}

@app.route("/api/risk/portfolio")
@members.owner_required
def api_risk_portfolio():
    """站主：組合風險儀表板（第三方 brief §4#3）——最壞同時停損、曝險、產業集中度、方向曝險、
    大盤下跌情境壓力測試。唯讀分析、不下單。因含帳戶本金百分比,限機主。"""
    try:
        from state_store import store
        import risk_manager
        try:
            open_rows = store.get_open_signals(strict=True)      # ★ 2026-12-03：未平倉不設日期窗
        except Exception:
            return jsonify({"error": "持倉資料暫時無法讀取", "code": "positions_unreadable"}), 503   # 12/05：不可當成沒有持倉
        return jsonify(risk_manager.portfolio_risk(open_rows))
    except Exception as e:
        logger.error(f"api_risk_portfolio: {e}", exc_info=True)
        return jsonify({"error": "無法計算組合風險"}), 500


@app.route("/api/paper")
@members.owner_required
def api_paper():
    """站主：Paper 帳戶模擬（Phase 5）——把系統實際發出並已結算的訊號，依『持倉/現金上限』模擬
    「每筆都照做」的帳戶權益曲線與交易紀錄。沿用已結算 pnl（分批出場＋成本），只加組合入場容量
    會計，修正既有 realized 曲線高估的問題。純模擬、非實盤、需樣本累積。因含帳戶本金，限機主。"""
    try:
        import paper
        r = paper.paper_report(limit=500)
        return jsonify(r), (503 if r.get("unavailable") else 200)
    except Exception as e:
        logger.error(f"api_paper: {e}", exc_info=True)
        return jsonify({"error": "無法計算 Paper 帳戶"}), 500


@app.route("/api/autopsy")
@_shared_cache(300)   # 12/16 系統審查：停損紀錄一天才變幾次；原本每次開頁都重算（最多 20 檔各抓一次 K 線）
def api_autopsy():
    from state_store import store
    try:
        rows = store.get_recent_signals(limit=100, days_back=60, strict=True)
    except Exception as e:
        return _db_unreadable("停損紀錄", e)
    sl = [r for r in rows if r.get("result") == "sl"]
    # 各筆獨立（只讀 K 線），以小型執行緒池並行（與 /api/positions 同作法），順序照原本
    with _cf.ThreadPoolExecutor(max_workers=4, thread_name_prefix="autopsy") as _ex:
        cases = list(_ex.map(_autopsy_one, sl[:20]))
    agg = {}
    for c in cases:
        for t in c["tags"]: agg[t["tag"]] = agg.get(t["tag"], 0) + 1
    closed = [r for r in rows if r.get("result") not in ("pending", None, "unfilled")]   # 未成交不算出場紀錄
    _lp = [float(r["pnl_pct"]) for r in sl if isinstance(r.get("pnl_pct"), (int, float)) and r["pnl_pct"] < 0]
    return jsonify({"cases": cases, "tag_counts": agg, "stop_count": len(sl), "closed_count": len(closed),
                    "avg_loss_pct": (sum(_lp) / len(_lp)) if _lp else None, "avg_loss_n": len(_lp),
                    "total_signals": len(rows),
                    "note": "樣本偏小時（已結案 < 20 筆）統計僅供參考，不宜據此過度調參。"})


def _valid_sector(sec: str) -> bool:
    """產業參數是否為官方產業分類表（證交所／櫃買共用的兩碼代碼對照）裡的名稱、系統用的「其他／未分類」，
    或目前全市場清單裡實際出現的產業名稱（產業下拉選單的來源，避免合法選項被擋）。"""
    try:
        from stock_universe import INDUSTRY_CODE_MAP
        if sec in set(INDUSTRY_CODE_MAP.values()) | {"其他", "未分類"}:
            return True
    except Exception:
        pass
    try:
        from stock_universe import build_live_universe
        return any((s.get("sector") or "") == sec for s in build_live_universe())
    except Exception:
        return False


# ★ 2026-11-11 LIVE13：現金殖利率異常上限。台股正常現金殖利率罕見 >15%，超過多為資料問題
# （除權息基準／面額變更／拆分／幣別／單位錯置）。顯示層隔離：標示待核對、不當高殖利率、
# 不進「高殖利率」篩選。2026-11-12 使用者核准後計分面同步隔離（fund_score._valuation），
# 門檻常數移到 config.YIELD_ANOMALY_PCT（入 Champion 變更控管），此處引用同一來源。
from config import YIELD_ANOMALY_PCT


_RADAR_KINDS = ("growth", "accel", "value", "all")
_RADAR_CACHE = {}
_RADAR_LOCK = threading.Lock()
# 12/20 基本面雷達改版：月營收來源（證交所／櫃買 OpenAPI、公開資訊觀測站上市／上櫃）與估值來源對應到市場別
_RADAR_SRC_MK = {"twse_openapi": "TSE", "mops_sii": "TSE", "twse_web": "TSE",
                 "tpex_openapi": "OTC", "mops_otc": "OTC"}


def _radar_pct(x):
    """雷達回應的百分比欄位：官方公告到小數 2 位，傳輸也只留 2 位（原本 15 位小數，整包 37 萬位元組有三成是尾數）。
    缺值、NaN、無限大一律回 None（畫面顯示「—」，不補值）。"""
    try:
        if x is None:
            return None
        x = float(x)
        return round(x, 2) if _math.isfinite(x) else None
    except (TypeError, ValueError):
        return None


_RADAR_BODY = {}        # kind -> (名單物件, 編好的內容)；12/31：同一份名單 120 秒內不重新編碼（全市場一次約 7 毫秒）


def _radar_resp(out, code=200, kind=None):
    """12/20 雷達改版：回應改成 UTF-8 直出、不留空白。原本中文逐字跳脫成 \\uXXXX（每字 6 位元組），
    全市場名單 1,300 多檔的名稱與產業就佔掉一成多；內容與欄位完全相同，只是編碼較精簡。"""
    import json as _json
    h = _RADAR_BODY.get(kind) if kind else None
    if h and h[0] is out:
        body = h[1]
    else:
        body = _json.dumps(out, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if kind:
            _RADAR_BODY[kind] = (out, body)
    return app.response_class(body, status=code, mimetype="application/json")


def _radar_compute(kind, rev, val):
    try:
        from fund_score import _growth, _valuation
        from state_store import store
        sig_codes = {r.get("code") for r in store.get_recent_signals(limit=60, days_back=7)}
        rows = []
        for code, r in rev.items():
            yoy, cum, mom, amt = r.get("yoy_pct"), r.get("cum_yoy_pct"), r.get("mom_pct"), r.get("revenue")
            if yoy is None or amt is None or amt < 100000:   # 單月營收 < 1 億（千元為單位）不列入
                continue
            # 基期太小（去年同月 < 0.8 億）或年增超過 300%，多半是一次性認列（營建案交屋、
            # 處分資產），不是可持續的成長，成長類榜單排除，避免榜首被極端值洗版。
            if "金融" in (r.get("sector_name") or ""):   # 金融保險業營收隨證券／投資損益波動，年增率不具可比性
                continue
            base = r.get("revenue_ly")
            if kind in ("growth", "accel", "all") and ((base is not None and base < 80000) or yoy > 300):
                continue
            v = val.get(code) or {}
            pe, y, pb = v.get("pe"), v.get("yield_pct"), v.get("pb")
            try: pe = float(pe) if pe not in (None, "", "-") else None
            except Exception: pe = None
            try: y = float(y) if y not in (None, "", "-") else None
            except Exception: y = None
            try: pb = float(pb) if pb not in (None, "", "-") and float(pb) > 0 else None   # 12/06 UI5：股價淨值比（官方 BWIBBU／櫃買，0 或空＝無資料）
            except Exception: pb = None
            pe, y, pb = (None if (x is not None and not _math.isfinite(x)) else x for x in (pe, y, pb))   # NaN／無限大當成沒資料，也不寫進 JSON（UI5 第 4 輪）
            from fundamentals import valuation_value_ok as _vok
            # 本益比 0 或負數也當成沒資料（淨值比上面已處理）：表格、側欄、前端篩選看到的是同一個值（UI5 複審 LOW-3；雷達分數照舊用原始估值）
            pe = pe if _vok("pe", pe) else None
            if not _vok("yield_pct", y):    # 負的殖利率也算沒資料：顯示、篩選、雷達分數用同一個值（UI5 第 5 輪審查；超過異常上限的照舊顯示並標待核對）
                y = None
            # ★ LIVE13：殖利率異常（>15%）隔離——不得當作高殖利率條件（顯示仍保留原值並標示待核對）
            y_anom = (y is not None and y > YIELD_ANOMALY_PCT)
            y_ok = (y if (y is not None and not y_anom) else None)
            ok = False
            if kind == "growth":  ok = yoy >= 20 and (cum is None or cum >= 10)
            elif kind == "accel": ok = yoy >= 15 and cum is not None and (yoy - cum) >= 8 and (mom is None or mom > 0)
            elif kind == "value": ok = yoy > 0 and pe is not None and 0 < pe <= 15 and (y_ok or 0) >= 4
            elif kind == "all": ok = True   # 2026-10-28 基本面雷達（Design 定稿）：前端自行套用六種預設篩選
            if not ok: continue
            g = _growth(r, []); vv = _valuation(dict(v, yield_pct=y) if v else v)   # 雷達分數用清理後的殖利率（只影響這個頁面，正式掃描不經過這裡）
            lite = round((g["got"] + (vv["got"] if vv else 0)) / (g["max"] + (vv["max"] if vv else 0)) * 100) if g else None
            rows.append({"code": code, "name": r.get("name"), "sector": r.get("sector_name"), "period": r.get("period"),
                         # 12/20：市場別取自月營收來源（沒有再看估值來源）；兩者都認不出來就是 None，畫面不標
                         "mk": _RADAR_SRC_MK.get(r.get("source")) or _RADAR_SRC_MK.get(v.get("source")),
                         "revenue_yi": round(amt / 100000, 1), "yoy": _radar_pct(yoy), "mom": _radar_pct(mom), "cum_yoy": _radar_pct(cum),
                         "pe": pe, "pb": pb, "yield": y, "yield_anomaly": y_anom, "score": lite, "has_signal": code in sig_codes})
        # ★ LIVE13：value 排序改用已隔離異常的 yield（異常值不得把自己排到高殖利率榜首）
        def _sort_key(x):
            yv = x.get("yield")
            yv = None if (yv is not None and yv > YIELD_ANOMALY_PCT) else yv
            return ((x.get("score") or 0), (x.get("yoy") if kind != "value" else yv) or 0)
        rows.sort(key=_sort_key, reverse=True)
        _resp = {"kind": kind, "count": len(rows), "rows": rows[:(3000 if kind == "all" else 60)],   # ★ 2026-12-02：all 原上限 400，前端各條件只能在前 400 檔裡篩，「符合 N 檔」失真
                 "yield_anomaly_pct": YIELD_ANOMALY_PCT,
                 # 12/20：這份名單實際算出來的時間（台北），畫面標「名單整理於」；端點快取最多 120 秒
                 "generated_at": (datetime.now(timezone.utc) + timedelta(hours=8)).strftime("%Y-%m-%d %H:%M"),
                 "valuation_dates": _valuation_dates(val), "valuation_missing_markets": _valuation_missing_markets(val)}
        # 上市或上櫃其中一個市場整批沒有估值（例如冷啟動時證交所抓不到）也算缺漏：估值條件顯示「—」，
        # 不把只剩一個市場的名單當成完整結果（UI5 合併審查 12/06，Claude 複審）
        if kind == "value":    # 低估值榜要同一檔同時有本益比和殖利率才能判斷（UI5 第 3 輪審查）；殖利率超過異常上限的不算（第 4 輪）
            _resp["valuation_missing_markets"] = _valuation_missing_markets(val, need=("pe", "yield_pct"), yield_cap=YIELD_ANOMALY_PCT)
        elif kind == "all":    # 12/28：毛利率、營業利益率、累計每股盈餘、市值只供顯示與排序，不影響上面的分數與條件
            import radar_extra
            _ex = radar_extra.get()
            for x in rows:
                x.update(_ex["rows"].get(str(x["code"])) or {})
            _resp["fin_period"], _resp["cap_dates"] = _ex["period"], _ex["cap_dates"]
            _resp["tech_dates"], _resp["chip_dates"] = _ex["tech_dates"], _ex["chip_dates"]
            # 新版雷達各條件要的欄位不同：逐欄位列出整批沒有有效值的市場，前端依條件判斷（UI5 第 4 輪審查）
            _resp["valuation_missing_fields"] = {f: _valuation_missing_markets(val, need=(f,), yield_cap=YIELD_ANOMALY_PCT)
                                                 for f in ("pe", "yield_pct", "pb")}
            _resp["valuation_missing_markets"] = sorted(set(_resp["valuation_missing_fields"]["pe"])
                                                        | set(_resp["valuation_missing_fields"]["yield_pct"]))
        _resp["valuation_missing"] = bool(_resp["valuation_missing_markets"])
        if not rows:   # 12/06 fetch5：空結果標示原因（月營收讀不到時上層已回 503，這裡只剩估值缺漏或真的沒有符合）
            _resp["empty"] = True
            _resp["empty_reason"] = "no_valuation_data" if (kind == "value" and _resp["valuation_missing"]) else "no_match"
        return _resp, 200
    except Exception as e:
        logger.error(f"api_fundamentals_radar: {e}"); return {"error": "基本面資料暫時無法取得", "load_failed": True}, 500

def _radar_rows_now():
    """收盤後通知用（my_radar）：同步抓月營收與估值，算一份和雷達頁相同的名單。只有排程會呼叫。"""
    from fundamentals import fetch_monthly_revenue_map, fetch_valuation_map_status
    rev = fetch_monthly_revenue_map()
    if not rev:
        return None
    val, vfail = fetch_valuation_map_status()
    out, code = _radar_compute("all", rev, val)
    return dict(out, valuation_stale_markets=list(vfail or [])) if code == 200 else None


import my_radar as _my_radar
_my_radar.SOURCE["rows"] = _radar_rows_now


def _valuation_missing_markets(val, need=None, yield_cap=None):
    """估值表裡整批沒有資料的市場（TSE／OTC）。本益比、殖利率、淨值比都沒有有效值的列不算有資料（UI5 第 2 輪審查 12/06）。
    need：這個榜必須「同一列」同時具備的欄位（低估值榜要本益比和殖利率），沒給就是任一欄有效即可（UI5 第 3 輪審查）。
    有效值判斷與取數層共用 fundamentals.valuation_value_ok（UI5 第 4 輪審查）。"""
    from fundamentals import valuation_value_ok

    def _ok(v, f):
        return valuation_value_ok(f, (v or {}).get(f), yield_cap=yield_cap)
    have = {(v or {}).get("source") for v in (val or {}).values()
            if (all(_ok(v, f) for f in need) if need else any(_ok(v, f) for f in ("pe", "yield_pct", "pb")))}
    return [mk for mk, srcs in (("TSE", ("twse_web", "twse_openapi")), ("OTC", ("tpex_openapi",)))
            if not have.intersection(srcs)]


def _valuation_dates(val):
    """12/06 UI5：本益比／殖利率／淨值比各市場的資料日（取多數檔所在日期）；來源沒附日期就回 None，畫面顯示「—」。"""
    from collections import Counter
    out = {}
    for mk, srcs in (("TSE", ("twse_web", "twse_openapi")), ("OTC", ("tpex_openapi",))):
        c = Counter((v or {}).get("date") for v in (val or {}).values()
                    if (v or {}).get("source") in srcs and (v or {}).get("date"))
        out[mk] = c.most_common(1)[0][0] if c else None
    return out


def _news_row_ts(r) -> str:
    """官方重大訊息日期（民國 1151202）與時間（142320）→ UTC ISO，給通知中心排序與未讀判斷；格式不對回空字串。"""
    a, t = str(r.get("date") or ""), str(r.get("time") or "").replace(":", "").zfill(6)
    try:
        if len(a) == 7 and a.isdigit():
            y, m, d = int(a[:3]) + 1911, int(a[3:5]), int(a[5:])
        else:
            y, m, d = (int(x) for x in a.replace("/", "-")[:10].split("-"))
        hh, mm, ss = (int(t[:2]), int(t[2:4]), int(t[4:6])) if t.isdigit() else (0, 0, 0)
        tw = datetime(y, m, d, hh, mm, ss, tzinfo=timezone(timedelta(hours=8)))
        return tw.astimezone(timezone.utc).isoformat()
    except (TypeError, ValueError):
        return ""


def _member_watch_news_events(limit: int = 20, codes=None) -> list:
    """目前登入會員「自己」自選股的重大訊息，轉成通知中心格式。未登入或沒有自選股回空。"""
    try:
        codes = _member_own_codes() if codes is None else codes
        if not codes:
            return []
        import material_news
        rows, down = material_news.watch_rows(codes, limit=limit)      # 12/30：上市＋上櫃，讀存檔、不向外抓
        if down:                   # 有市場沒讀到公告：回應要說得出來，不可看起來像「自選股沒有公告」
            _flask_g.watch_news_unread = True
        out = []
        for r in rows:
            ts = _news_row_ts(r)
            if ts:
                out.append({"ts": ts, "kind": "news", "title": f"{r.get('name') or ''}（{r['code']}）重大訊息",
                            "body": str(r.get("subject") or "")[:120], "ticker": r["code"]})
        out.sort(key=lambda e: e["ts"], reverse=True)
        return out[:limit]
    except Exception as e:
        logger.warning(f"_member_watch_news_events: {type(e).__name__}")
        return []


# 2026-12-03 使用者（#78）：會員自選股暴漲暴跌，每人只看到自己的。
# 用官方收盤日行情（掛牌總表，與個股頁、搜尋共用的記憶體快取）；這裡只讀快取、不觸發對外抓取，
# 快取還沒建好就不產生（寧可少，不猜）。股票 ±7%、ETF／ETN ±4% 起算；超過 ±10.5%（非新上市漲跌幅限制內不可能）不發。
_WATCH_MOVE_PCT = {"stock": 7.0, "fund": 4.0}
_WATCH_MOVE_MAX_AGE_DAYS = 5


def _member_watch_move_events(codes) -> list:
    try:
        if not codes:
            return []
        import stock_universe as su
        m = su._master.get("map") or {}
        if not m:
            return []
        today = datetime.now(timezone(timedelta(hours=8))).date()
        out = []
        for v in m.values():
            c = str(v.get("code") or "")
            if c not in codes:
                continue
            pct, qd = v.get("change_pct"), str(v.get("quote_date") or "")[:10]
            if pct is None or not v.get("traded_on_quote_date"):
                continue
            try:
                age = (today - datetime.strptime(qd, "%Y-%m-%d").date()).days
            except ValueError:
                continue
            if not 0 <= age <= _WATCH_MOVE_MAX_AGE_DAYS:
                continue
            fund = bool(v.get("is_etf")) or v.get("inst_type") in ("ETF", "ETN")
            if abs(pct) < _WATCH_MOVE_PCT["fund" if fund else "stock"] or abs(pct) > 10.5:
                continue
            up = pct > 0
            lim = (not fund) and abs(pct) >= 9.5
            word = ("收盤漲停附近" if up else "收盤跌停附近") if lim else ("收盤大漲" if up else "收盤大跌")
            out.append({"ts": f"{qd}T05:30:00+00:00", "kind": "watch",
                        "title": f"{v.get('name') or c}（{c}）{word} {pct:+.2f}%",
                        "body": f"{qd} 官方收盤 {v.get('close')} 元，漲跌 {v.get('change'):+g} 元。你的自選股。"
                                if v.get("close") is not None and v.get("change") is not None else f"{qd} 官方收盤。你的自選股。",
                        "ticker": c})
        out.sort(key=lambda e: e["ts"], reverse=True)
        return out[:20]
    except Exception as e:
        logger.warning(f"_member_watch_move_events: {type(e).__name__}")
        return []


def _member_own_codes():
    """目前登入會員「自己的」自選股代號（全部分組），只依目前登入者查詢；沒登入、讀不到一律回空集合（寧可少給，不猜）。
    12/31 效能：原本借用整個「自選股重大訊息」端點只為了拿代號，每次多查 30 天公告與巡檢狀態（3 次查詢）再組一次 JSON。"""
    try:
        if not members.enabled() or not members.current_member():
            return set()
        return set(members.viewer_watch_codes() or ())
    except Exception as e:
        logger.warning(f"_member_own_codes: {type(e).__name__}")
        return set()


def _watched_codes():
    from state_store import store
    codes = {w.get("code") or (w.get("ticker") or "").split(".")[0] for w in store.watchlist_get()}
    try:   # ★ 2026-11-30：站主的會員自選股清單（多組）也納入重大訊息推播
        import members as _mb
        codes |= set(_mb.owner_watch_codes() or set())
    except Exception as e:
        logger.warning(f"_watched_codes owner_watch_codes: {e}")
    for r in store.get_recent_signals(limit=60, days_back=10):
        if r.get("result") == "pending" and r.get("status") == "active":
            codes.add(r.get("code"))
    return {c for c in codes if c}

_NEWS_LEVEL_ZH = {"high": "🚨 高風險", "medium": "⚠️ 留意", "low": "ℹ️"}


def job_news_watch():
    """每 15 分鐘巡一次重大訊息（上市＋上櫃官方，見 material_news.py）：全部存檔；自選股（站主各組清單、
    單人模式觀察清單）與有效訊號的公司有新公告就推播並記進通知中心。
    ★ 2026-11-30：改用 material_news（修正證交所「主旨 」欄位讀不到、新增上櫃、分類與存檔）。
    第一次啟用時資料庫是空的，當下這一批只存檔不推播，避免一次湧入。"""
    try:
        import material_news
        from state_store import store
        first = not store.get_meta("material_news_seeded")
        res = material_news.poll()
        if first and any(res["ok"].values()):
            store.set_meta("material_news_seeded", {"at": datetime.now(TZ_TAIPEI).isoformat(), "n": len(res["new"])})
            logger.info(f"job_news_watch: 首次建檔 {len(res['new'])} 則，不推播")
            return
        # ★ 2026-12-01：單次逾時常見（12/01 18:30 櫃買逾時一次，18:45 即恢復且來源一次回 88 筆、涵蓋多日，不會漏），
        # 改為同一來源「連續 2 次（約 30 分鐘）」失敗才通知，並寫明是哪個市場；恢復時通知一次。
        streak = store.get_meta("news_feed_fail_streak", None) or {}
        bad = [k for k, ok in res["ok"].items() if not ok]
        streak = {k: (int(streak.get(k, 0)) + 1 if k in bad else 0) for k in res["ok"]}
        store.set_meta("news_feed_fail_streak", streak)
        down = [k for k in bad if streak[k] >= 2]
        if down:
            _alert_once("news_feed_down", f"⚠️ 重大訊息來源連續 {max(streak[k] for k in down)} 次讀取失敗：{'、'.join(down)}"
                        f"（約 {15 * max(streak[k] for k in down)} 分鐘；這段期間自選股公告可能漏掉，系統每 15 分鐘會再試）",
                        "warning", ttl_sec=6 * 3600)
            store.set_meta("news_feed_alerted", True)
        elif not bad and store.get_meta("news_feed_alerted", False):
            _notify_owner("✅ 重大訊息來源已恢復正常（上市、上櫃皆可讀取）。", "info")
            store.set_meta("news_feed_alerted", False)
        _fx = None
        try:
            # 共用的市場旗標先讀一次（在任何私人比對與投遞之前），後面的自選股警示沿用這一份，
            # 不在私人投遞之後再讀（更新時間不受站主清單內容或私人投遞耗時影響）
            import market_extras as _mx
            _fx = _mx.get_flags() or {}
        except Exception as _e:
            logger.warning(f"job_news_watch flags: {type(_e).__name__}")
        codes = _watched_codes()
        fresh = [r for r in res["new"] if r["code"] in codes]
        fresh.sort(key=lambda r: {"high": 0, "medium": 1}.get(r["level"], 2))
        # 12/16 系統審查：poll 已把本輪公告全部標成已讀，原本只有前 10 則寫通知中心，其餘永久遺失。
        # 改為通知中心寫入前 _WATCH_EVENT_CAP 則、Telegram 逐則推前 10 則，超過的另送一則摘要。
        for i, r in enumerate(fresh[:_WATCH_EVENT_CAP]):
            tag = _NEWS_LEVEL_ZH.get(r["level"], "")
            tk = r["code"] + (".TWO" if r["market"] == "上櫃" else ".TW")
            try:
                store.add_event("news", f"{r['name']}（{r['code']}）{r['category']}", r["subject"][:120], tk)
                if i < _WATCH_TG_CAP:
                    from telegram_bot import send_alert
                    send_alert(f"{tag} 自選股重大訊息｜{r['name']}（{r['code']}，{r['market']}）\n"
                               f"【{r['category']}】{r['subject'][:200]}\n{r['date']} {r['time'][:5]}",
                               "warning" if r["level"] == "high" else "info", web_event=False, private=True)
            except Exception as e:
                logger.warning(f"job_news_watch TG: {e}")
        _watch_overflow_note(len(fresh), "自選股重大訊息")
        if res["new"]:
            logger.info(f"job_news_watch: 新公告 {len(res['new'])} 則")   # 不記自選股命中數（可對照推回清單）
        if datetime.now(TZ_TAIPEI).strftime("%H:%M") < "00:16":
            material_news.prune()
        _watch_flag_alerts(codes, _fx)
    except Exception as e:
        logger.error(f"job_news_watch: {e}", exc_info=True)
        _job_failed("job_news_watch", e)


_WATCH_TG_CAP = 10        # 自選股公告／警示：Telegram 逐則推送上限
_WATCH_EVENT_CAP = 50     # 通知中心單輪寫入上限


def _watch_overflow_note(n: int, what: str):
    """單輪超過 Telegram 逐則上限時送一則摘要（只給站主），避免多出來的被靜默略過。"""
    if n <= _WATCH_TG_CAP:
        return
    shown = min(n, _WATCH_EVENT_CAP)
    try:
        from telegram_bot import send_alert
        send_alert(f"⚠️ 本輪另有 {n - _WATCH_TG_CAP} 則{what}未逐則推送；通知中心已列出 {shown} 則"
                   + (f"（共 {n} 則，超過 {_WATCH_EVENT_CAP} 則的部分請到網站查看）" if n > _WATCH_EVENT_CAP else "") + "。",
                   "warning", web_event=False, private=True)
    except Exception as e:
        logger.warning(f"_watch_overflow_note: {type(e).__name__}")


def _seen_load(raw) -> dict:
    """已通知鍵 → 首次通知時間（秒）。舊格式是排序過的清單，轉成時間 0（視為最舊）。"""
    if isinstance(raw, dict):
        return {str(k): float(v or 0) for k, v in raw.items()}
    return {str(k): 0.0 for k in (raw or [])}


def _seen_trim(seen: dict, keep_keys, limit: int) -> dict:
    """12/06 系統檢查：原本依字串排序（或任意順序）截斷，仍在名單上的事件可能被丟掉，之後每輪都被當成新事件重推。
    改為「本輪仍有效的鍵一律保留＋其餘依首次通知時間保留最新的」。"""
    out = {k: seen[k] for k in keep_keys if k in seen}
    for k, v in sorted(seen.items(), key=lambda kv: kv[1], reverse=True):
        if len(out) >= limit:
            break
        out.setdefault(k, v)
    return out


def _watch_flag_alerts(codes, fx=None):
    """★ 2026-11-30：自選股（與有效訊號）新被列入處置／注意／變更交易／暫停交易／停資停券時，推 Telegram 並說明原因。
    以「代號＋警示類別＋期間」為一個事件，同一事件只推一次；第一次啟用只建檔不推（避免把既有名單一次推出）。
    名單來源見 members.flag_details（皆為證交所／櫃買中心官方名單）。"""
    try:
        import market_extras
        import members as _mb
        from stock_universe import watch_codes
        from state_store import store
        # 呼叫端已先讀好就沿用；否則照常讀取（不論清單是否為空，共用旗標更新時間不可透露站主清單是否為空）
        if fx is None:
            fx = market_extras.get_flags() or {}
        if not codes or not fx.get("date"):
            return
        st, had = store.read_meta("watch_flags_seen")
        if st == "error":                          # 不知道哪些通知過：這一輪不比對，下一輪再看，避免整批重發
            logger.warning("自選股警示：已通知清單無法讀取，這一輪略過")
            return
        seen = _seen_load(had or [])
        first = not store.get_meta("watch_flags_seeded")
        now_ts, active = _time.time(), set()
        names = {}
        for k in ("twse_disposal", "otc_disposal", "twse_attention", "otc_attention"):
            for c, v in (fx.get(k) or {}).items():
                names.setdefault(c, v.get("name") or "")
        fresh = []
        _watch = watch_codes()
        for c in sorted(codes):
            for f in _mb.flag_details(c, fx, _watch):
                key = f"{c}|{f['key']}|{f.get('period', '')}"
                active.add(key)
                if key not in seen:
                    seen[key] = now_ts
                    fresh.append((c, f))
        store.set_meta("watch_flags_seen", _seen_trim(seen, active, 800))
        if first:
            store.set_meta("watch_flags_seeded", {"at": datetime.now(TZ_TAIPEI).isoformat(), "n": len(fresh)})
            return
        from telegram_bot import send_alert
        # 12/16 系統審查：原本依代號排序取前 10 則，處置／暫停交易（fail）可能被注意股擠掉，第 11 則起已標成已通知卻沒送。
        # 改為 fail 優先（同級維持代號順序）、每則獨立 try、通知中心寫入前 _WATCH_EVENT_CAP 則，超過 10 則另送摘要。
        fresh.sort(key=lambda cf: 0 if cf[1].get("level") == "fail" else 1)
        for i, (c, f) in enumerate(fresh[:_WATCH_EVENT_CAP]):
            nm = names.get(c) or ""
            msg = (f"{'🚨' if f['level'] == 'fail' else '⚠️'} 自選股警示｜{nm}（{c}）列入「{f['label']}」"
                   + (f"\n期間：{f['period']}" if f.get("period") else "")
                   + (f"\n原因：{f['reason']}" if f.get("reason") else "")
                   + (f"\n措施：{f['measures']}" if f.get("measures") else ""))
            try:
                store.add_event("risk", f"{nm}（{c}）列入{f['label']}", (f.get("reason") or "")[:120], c)
                if i < _WATCH_TG_CAP:
                    send_alert(msg, "warning", web_event=False, private=True)
            except Exception as e:
                logger.warning(f"_watch_flag_alerts item: {type(e).__name__}")
        _watch_overflow_note(len(fresh), "自選股警示")
    except Exception as e:
        logger.warning(f"_watch_flag_alerts: {e}")


@app.route("/api/watchlist/news")
def api_watchlist_news():
    """單人模式（登入關閉）時，站內自選股的重大訊息（owner-only，見 members._OWNER_ONLY_GET 的 /api/watchlist）。"""
    try:
        import material_news
        from state_store import store
        codes = {w.get("code") or (w.get("ticker") or "").split(".")[0] for w in store.watchlist_get()}
        try:
            days = max(1, min(int(request.args.get("days", 30) or 30), 365))
        except ValueError:
            days = 30
        level = request.args.get("level") or None
        return jsonify({"codes": sorted(codes), "news": material_news.query(codes, days, level),
                        **material_news.status()})
    except Exception as e:
        logger.error(f"api_watchlist_news: {e}", exc_info=True)
        return jsonify({"error": "暫時無法讀取重大訊息"}), 500


def job_revenue_watch():
    """公告期（每月 1～15 日）每 10 分鐘重抓全市場月營收；持倉／觀察清單／有效訊號的公司有新一期就通知。"""
    try:
        from fundamentals import refresh_monthly_revenue, fetch_monthly_revenue_map
        from state_store import store
        changed = refresh_monthly_revenue()
        try:
            from fund_score import _persist_current_period
            _persist_current_period(fetch_monthly_revenue_map())
        except Exception as e:
            logger.warning(f"job_revenue_watch persist: {e}")
        if not changed:
            return
        logger.info(f"job_revenue_watch: {len(changed)} 檔營收有新一期")
        codes = _watched_codes()
        seen = _seen_load(store.get_meta("rev_seen", []))
        now_ts = _time.time()
        for r in changed:
            if r["code"] not in codes:
                continue
            key = f"{r['code']}|{r['period']}"
            if key in seen:
                continue
            seen[key] = now_ts
            p = str(r["period"]); ym = f"{int(p[:-2]) + 1911}/{p[-2:]}"
            yoy = r.get("yoy_pct")
            amt = f"{r['revenue'] / 100000:.1f} 億" if r.get("revenue") else "—"
            body = f"{ym} 營收 {amt}，年增 {yoy:+.1f}%" if yoy is not None else f"{ym} 營收 {amt}"
            store.add_event("revenue", f"{r['name']}（{r['code']}）公布 {ym} 月營收", body, r["code"] + ".TW")
            try:
                from telegram_bot import send_alert
                send_alert(f"{r['name']}（{r['code']}）{body}", "info", web_event=False, private=True)
            except Exception as e:
                logger.warning(f"job_revenue_watch TG: {e}")
        # 12/06 Codex 審查：截斷時保留「追蹤中公司、目前最新一期」的鍵，避免來源暫時少回某檔、下一輪又被當成新公布
        try:
            rmap = fetch_monthly_revenue_map() or {}
            active = {f"{c}|{v.get('period')}" for c, v in rmap.items() if c in codes and isinstance(v, dict)}
        except Exception:
            active = set()
        active |= {f"{r['code']}|{r['period']}" for r in changed if r["code"] in codes}
        store.set_meta("rev_seen", _seen_trim(seen, active, 400))
    except Exception as e:
        logger.error(f"job_revenue_watch: {e}", exc_info=True)
        _job_failed("job_revenue_watch", e)


@app.route("/api/revenue/refresh", methods=["POST"])
@owner_action("revenue_refresh")
def api_revenue_refresh():
    """個股研究頁的『立即更新營收』：重抓全市場月營收（限流：同一時間最多每 60 秒一次）。"""
    import time as _t
    global _rev_refresh_ts
    if _t.time() - _rev_refresh_ts < 60:
        return jsonify({"ok": False, "error": "剛更新過，請稍候 1 分鐘"}), 429
    _rev_refresh_ts = _t.time()
    try:
        from fundamentals import refresh_monthly_revenue, revenue_status
        ch = refresh_monthly_revenue()
        return jsonify({"ok": True, "changed": len(ch), "status": revenue_status()})
    except Exception as e:
        logger.error(f"api_revenue_refresh: {e}"); return jsonify({"ok": False, "error": str(e)}), 500


_rev_refresh_ts = 0.0


def _db_unreadable(what: str, e):
    """資料庫這次讀不到：503＋固定代碼 db_unavailable，不回空清單（空清單的意思是「真的沒有」），也不進任何回應快取。"""
    logger.error(f"{what}讀取失敗: {type(e).__name__}: {e}")
    return _db_down_response()


def _live06_pnl_view(r):
    """★ 2026-11-11 LIVE06：事件與收益分欄、缺報價不 fallback 0%。
    已實現損益（pnl_pct/pnl_twd）只對『已結案』有意義；pending/追蹤中沒有已實現損益，
    資料表的 DEFAULT 0 會被誤顯成『0.0% 報酬』，這裡一律改回 None（前端顯示『—／不可計算』）。
    另附 result_event（出場事件，如達目標1）與 profit_flag（實際是否淨獲利）——達目標不等於淨獲利。"""
    r = dict(r)
    closed = (r.get("status") == "closed")
    r["result_event"] = r.get("result")
    if closed:
        twd = r.get("pnl_twd")
        r["profit_flag"] = (twd > 0) if twd is not None else None
    else:
        # pending/active：沒有已實現損益，不可用 DEFAULT 0 冒充 0% 報酬
        r["pnl_pct"] = None
        r["pnl_twd"] = None
        r["profit_flag"] = None
    return r


@app.route("/api/signals")
def api_signals():
    from state_store import store
    limit     = int(request.args.get("limit", 20))
    direction = request.args.get("direction", "")
    sector    = request.args.get("sector", "")
    try:
        signals = store.get_recent_signals(limit=limit * 2, strict=True)
    except Exception as e:
        return _db_unreadable("訊號紀錄", e)
    if direction: signals = [s for s in signals if s.get("direction") == direction]
    if sector:    signals = [s for s in signals if s.get("sector") == sector]
    signals = [_live06_pnl_view(s) for s in signals[:limit]]
    for s in signals:
        s.pop("raw_json", None)      # 12/31：訊號原文畫面沒有用到，卻占一半大小（需要的欄位已在讀取時取出）
    return jsonify({"signals": signals, "count": len(signals)})


@app.route("/api/explain/signal")
def api_explain_signal():
    """AI 解釋訊號（#5）：把某檔訊號的評分依據翻成白話。code 指定代號，否則取最近一筆。
    純規則整理、不接外部 LLM、不虛構數字；供訊號卡「為什麼？」展開使用。"""
    from state_store import store
    import explain as _explain
    code = (request.args.get("code") or "").strip()
    try:
        signals = store.get_recent_signals(limit=60, strict=True)
    except Exception as e:
        return _db_unreadable("訊號紀錄", e)
    sig = None
    if code:
        direction = (request.args.get("direction") or "").strip()
        for s in signals:
            if str(s.get("code")) == code and (not direction or s.get("direction") == direction):
                sig = s; break
    elif signals:
        sig = signals[0]
    if not sig:
        # 2026-12-03 外行人首測 #10：查無說明是正常的「空結果」，回 200（原本 404 會在瀏覽器主控台留下紅色錯誤）
        return jsonify({"ok": False, "reason": "not_found"})
    if not _viewer_is_owner():
        # 12/05 Codex 審查 P1：說明文字會把股數、風險金額（可反推本金）串成句子，scrub_private 只拿掉欄位、
        # 拿不掉句子裡的數字 → 非站主先移除私有欄位再產生說明（只剩風報比、停損／目標百分比等公開資訊）
        sig = {k: v for k, v in sig.items() if k not in members._PRIVATE_KEYS}
    return jsonify(_explain.explain_signal_text(sig))


@app.route("/api/summary/today")
def api_summary_today():
    """AI 當日摘要（#5）：把今日掃描結果＋大盤環境翻成白話摘要。市場資料缺則標暫無。"""
    from state_store import store
    import explain as _explain
    # 2026-12-03 外行人首測 #11：原本取近 30 天最新 60 筆，標題卻寫「今日產生 N 個訊號」→ 只算今天（臺北日期）產生的
    from state_store import tpe_date_of
    _today = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d")
    try:
        signals = [s for s in store.get_recent_signals(limit=60, days_back=2, strict=True)
                   if tpe_date_of(s.get("generated_at")) == _today]
    except Exception as e:
        return _db_unreadable("今日訊號", e)
    try:
        mo = _overview_for_state()       # 12/16：與 /api/state 同一套 SWR＋20 秒上限，不讓頁面同步冷抓
        if mo.get("market_status") == "data_error" and not mo.get("twii"):
            mo = {}
    except Exception as e:
        logger.warning(f"api_summary_today 市場資料取得失敗（摘要標暫無）: {e}")
        mo = {}
    scanned = None
    try:
        hist = store.get_scan_history(1)
        if hist and str(hist[0].get("scan_date") or "")[:10] == _today:     # 不是今天的掃描就不寫成「今日掃描」
            scanned = hist[0].get("scanned")
    except Exception:
        pass
    closed = False
    try:
        closed = _tw_market_closed_today()
    except Exception:
        pass
    return jsonify(_explain.daily_summary_text(signals, mo, {"scanned": scanned, "market_closed": closed}))

@app.route("/api/strategy/version")
@members.owner_required
@admin_auth.admin_required
def api_strategy_version():
    """站主：Champion 策略版本與凍結雜湊（治理 TS-GOV-001）。顯示當前生效的策略/風控常數與
    config_hash；用於訊號可回溯與偵測正式策略參數變更。純顯示，不改任何值。"""
    try:
        import strategy_version
        return jsonify(strategy_version.version_info())
    except Exception as e:
        logger.error(f"api_strategy_version: {e}", exc_info=True); return jsonify({"error": str(e)}), 500


def _champion_frozen_at():
    """CHAMPION_SNAPSHOT.json 的 frozen_at（策略常數凍結日）。讀不到回 None（不猜）。"""
    import json as _json
    try:
        p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "docs", "ai-governance", "CHAMPION_SNAPSHOT.json")
        with open(p, encoding="utf-8") as fh:
            v = (_json.load(fh) or {}).get("frozen_at")
        return str(v)[:10] if v else None
    except Exception as e:
        logger.warning(f"_champion_frozen_at: {e}")
        return None


def _strategy_shadow_champion():
    """影子策略展示端點的 Champion 區塊。★ 2026-12-21：原本把 risk_manager._RISK_EFFECTIVE_AT（2026-11-13，
    風控上限生效日）當成「參數凍結日」顯示，但策略常數最後一次核准凍結是 CHAMPION_SNAPSHOT.frozen_at（2026-12-02）。
    config_frozen_at 改讀快照；風控值另標 risk_limits_effective_at。effective_at 暫留相容（＝風控上限生效日），
    前端改接 config_frozen_at 後可移除。"""
    import strategy_version as _sv
    champ = {"strategy_version": _sv.strategy_version(), "config_version": _sv.config_hash()[:12],
             "config_frozen_at": _champion_frozen_at(),
             "config_frozen_label": "策略參數凍結日（CHAMPION_SNAPSHOT）"}
    try:
        from risk_manager import risk_basis as _rb
        _eff = (_rb() or {}).get("effective_at")
    except Exception:
        _eff = None
    champ["risk_limits_effective_at"] = _eff
    champ["risk_limits_effective_label"] = "風控上限生效日"
    champ["effective_at"] = _eff
    return champ


@app.route("/api/strategy/shadow")
@members.owner_required
@admin_auth.admin_required
def api_strategy_shadow():
    """站主：影子策略展示（§8.5）。純研究唯讀——把各 shadow 策略（未接線上）的假想單用
    Champion 同口徑分批出場結算，與正式 Champion 版本並排呈現；口徑不同、明說不可直接比較；
    每個假設附編號/預訂指標/驗收/證據與結論狀態；樣本不足一律保留為資料不足，不下結論。
    **不授權切換正式策略、不碰 Champion、不改 config_hash。**"""
    try:
        import strategies.store as _ss
        ov = _ss.overview()
        champ = _strategy_shadow_champion()
        # 12/05 拆分後審查：主機是 UTC，原本 time.strftime 會顯示成早 8 小時；一律用臺北時間
        return jsonify({"ok": True, "champion": champ, "shadow": ov,
                        "as_of": datetime.now(TZ_TAIPEI).strftime("%Y-%m-%d %H:%M:%S"),
                        "compare_caveat": "正式 Champion 與影子策略『不可直接比較』：Champion 是實際發出並線上運行的"
                        "策略；影子策略僅離線記錄假想單、未接線上。表中 avg_champion_r 是把各策略選股用 Champion "
                        "同一套出場規則結算的『共同量尺』淨 R，不是各策略自有出場的績效，也不等於 Champion 本身的"
                        "線上績效（見績效頁）。樣本期間與筆數不同者更不可比。"})
    except Exception as e:
        logger.error(f"api_strategy_shadow: {e}", exc_info=True); return jsonify({"ok": False, "error": str(e)}), 500


_REGIME_WAIT = 5.0
_HEALTH_WAIT = 8.0


@app.route("/api/regime")
@_shared_cache(60)     # ★ 2026-12-03（SRE）：原本每次約 1 秒重算；內容與看的人無關
def api_regime():
    """市場狀態 baseline（趨勢／波動／流動性，可解釋規則）。研究/顯示用，不接線上決策。"""
    import req_budget as _rb
    try:
        import regime
        # ★ 2026-12-20 載入效能：故障注入（Yahoo／證交所逾時）時原本超過 2 分鐘。背景計算（同一時間只一份），最多等 5 秒；
        # 等不到回上一次成功的（標 stale＋取得時間）或 503 可重試
        try:
            out, lg = _bounded_payload("regime", regime.regime_snapshot, _REGIME_WAIT,
                                       ok=lambda v: isinstance(v, dict) and v.get("ok") is not False)
        except _rb.Pending:
            return _pending_response("市場狀態")
        if lg and isinstance(out, dict):
            out = dict(out, stale=True, stale_fetched_at=lg.get("fetched_at"))
            _no_resp_cache()
        return jsonify(out)
    except Exception as e:
        logger.error(f"api_regime: {e}", exc_info=True); return jsonify({"ok": False, "error": str(e)}), 500


_pool_cache = {"ts": 0, "v": None}


def _scan_pool_breadth():
    """掃描池（流動性 ≥ 門檻的上市＋上櫃）用我們自己的日線資料算的漲跌家數。
    與官方全市場統計不同：官方 OpenAPI 上市常晚一天更新，這裡兩個市場一定是同一個交易日；
    使用還原價，除權息日的漲跌幅可能與官方（用參考價）略有出入，僅供同日口徑的市場強弱參考。"""
    import time as _t
    if _pool_cache["v"] and _t.time() - _pool_cache["ts"] < 300:
        return _pool_cache["v"]
    from state_store import store
    data = store.get_daily_closes_recent(10)
    if not data:
        return None
    # 取『多數股票所在的最新日期』：盤中只有持倉／訊號股會多一根今日 K 棒，不能用 max 當全市場日期
    from collections import Counter as _C
    _cnt = _C(v[-1][0] for v in data.values() if v)
    if not _cnt:
        return None
    # 2026-12-07 Codex 第 3 輪：日期候選另設絕對下限（至少 30 檔或為最多數的日期），
    #   避免資料很少時幾檔持倉股多出的今日 K 棒就把統計日期拉到今天（stale 又變回透露追蹤檔數）。
    _mx = max(_cnt.values())
    _ok = [d for d, c in _cnt.items() if c >= 0.5 * _mx and c >= 30]
    if not _ok:
        return None     # （第 5 輪）不足 30 檔的日期都不採用：資料太少時不算（前端顯示「—」），也不會露出追蹤檔數
    latest = max(_ok)
    up = down = flat = lu = ld = n = stale = 0
    for t, rows in data.items():
        if rows and rows[-1][0] > latest:
            # ★ 2026-12-07 隱私方案 B（Codex 第 2 輪）：盤中持倉／訊號股多出的今日 K 棒原本被算進 stale，
            #   會員可由 stale 推出本站追蹤幾檔。改成截到 latest 照常計入，stale 只剩真的落後的股票。
            rows = [r for r in rows if r[0] <= latest]
        if len(rows) < 2: continue
        if rows[-1][0] != latest:
            stale += 1; continue
        p, c = rows[-2][1], rows[-1][1]
        if not p or p <= 0: continue
        chg = (c / p - 1) * 100; n += 1
        if chg > 0.0001: up += 1
        elif chg < -0.0001: down += 1
        else: flat += 1
        if chg >= 9.5: lu += 1
        elif chg <= -9.5: ld += 1
    v = {"date": latest[:10], "n": n, "advancers": up, "decliners": down, "unchanged": flat,
         "limit_up": lu, "limit_down": ld, "stale": stale,
         "adv_ratio": round(up / n * 100, 1) if n else None}
    _pool_cache.update(ts=_t.time(), v=v)
    return v


def _rk_value(s):
    """成交值（元）：有證交所／櫃買官方成交金額就用官方；盤中即時快照沒有成交金額，才用 收盤價 × 成交股數 估算。
    ★ 2026-12-04 財經觀察員 A2：原本一律估算，與官方差到 4～7%（例：致茂 12/02 官方 96.5 億、估算 89.6 億）。"""
    tv = s.get("trade_value")
    if tv:
        return float(tv), False
    c, v = s.get("close") or 0, s.get("volume_lots") or 0
    return c * v * 1000, True


def _rk_row(s):
    c, v = s.get("close") or 0, s.get("volume_lots") or 0
    val, est = _rk_value(s)
    na = bool(s.get("volume_unknown"))     # 12/27：備援列沒有成交量時留空，不顯示成 0 張、0 億
    return {"code": s.get("code"), "name": s.get("name"), "sector": s.get("sector") or "", "market": s.get("market"),
            "close": c, "change_pct": s.get("change_pct"), "volume_lots": None if na else int(v),
            "value_yi": None if na and not s.get("trade_value") else round(val / 1e8, 2), "value_est": est, "is_etf": bool(s.get("is_etf")),
            "backup": bool(s.get("live_source")), "backup_src": _BK_SRC.get(s.get("live_source"))}   # 價量來自備援（MIS 報價不足時），畫面標示來源


def _turnover_cmp(st):
    """上市成交統計最新一日，和前一交易日、前 20 個交易日平均比較要用的數字（元／股／筆）。缺任何一天就回 None，不推估。"""
    if not st:
        return None
    import market_history
    d = max(st)
    return {"date": d, **market_history.compare(d, st, ("value", "shares", "trades"))}


def _breadth_cmp(b):
    """漲跌家數和前一交易日、前 20 個交易日平均比較要用的數字：{tse, otc, all}。
    歷史取自每天收盤存的 breadth_daily；最新一筆不是收盤（盤中）、歷史不足或讀不到 → 對應欄位為 None。
    all 只在上市、上櫃同一天同一階段時才有，歷史也只用兩邊都有的日子。"""
    import market_history as mh
    from datetime import datetime as _dt, timedelta as _td
    F = mh.BREADTH_FIELDS
    out = {"tse": None, "otc": None, "all": None}
    try:
        H = {}
        for k, mk in (("tse", "TSE"), ("otc", "OTC")):
            x = b.get(k) or {}
            if x.get("phase") != "close" or not x.get("quote_date"):
                continue
            since = (_dt.strptime(x["quote_date"], "%Y-%m-%d") - _td(days=60)).strftime("%Y-%m-%d")
            H[k] = mh.breadth_history(mk, since)
            out[k] = {"date": x["quote_date"], **mh.compare(x["quote_date"], H[k], F)}
        if len(H) == 2 and not b.get("dates_mismatch") and out["tse"]["date"] == out["otc"]["date"]:
            both = {d: {f: H["tse"][d][f] + H["otc"][d][f] for f in F} for d in set(H["tse"]) & set(H["otc"])}
            out["all"] = {"date": out["tse"]["date"], **mh.compare(out["tse"]["date"], both, F)}
    except Exception as e:
        logger.warning(f"_breadth_cmp: {type(e).__name__}")
        return {"tse": None, "otc": None, "all": None}
    return out


# ───────── 排行榜第三欄與爆量榜（2026-12-27）─────────
def _rank_extra():
    """排行榜每列可選的第三欄：外資、投信、三大法人（張）與本益比。只讀資料庫與已在記憶體的快取，不連外。
    上市法人＝inst_daily（證交所 T86）；上櫃法人＝櫃買中心最新一日的存檔。轉載來源（FinMind）寫入的那一天只給站主。
    查不到的股票留 None：官方日報只列當天有法人進出的股票，沒列到不等於買賣超 0。各市場的資料日期另外回傳。"""
    inst, d_inst = {"TSE": {}, "OTC": {}}, {"TSE": None, "OTC": None}
    try:
        from state_store import store
        ds = store.get_inst_dates(limit=3)
        st_, meta = store.read_metas(["inst_partial"] + [f"inst_source:{d}" for d in ds])
        for d in ds if st_ == "ok" else []:        # 只抓到一部分的日子不用；往前找最近一個可用的日子，日期照實回傳
            src = (meta.get(f"inst_source:{d}") or {}).get("source")
            if d in (meta.get("inst_partial") or {}) or (src == "finmind" and not research_access.allowed()):
                continue
            inst["TSE"] = {c: (v["foreign_net"], v["trust_net"], v["total_net"])
                           for c, v in (store.get_inst_day(d) or {}).items()}
            d_inst["TSE"] = d if inst["TSE"] else None
            break
    except Exception as e:
        logger.warning(f"_rank_extra 上市法人: {type(e).__name__}")
    try:
        import market_history
        d, m = market_history.otc_inst_latest()
        inst["OTC"], d_inst["OTC"] = {c: (v["foreign"], v["trust"], v["total"]) for c, v in m.items()}, d
    except Exception as e:
        logger.warning(f"_rank_extra 上櫃法人: {type(e).__name__}")
    pe, d_pe = _pe_cached()
    return {"inst": inst, "pe": pe, "dates": {"inst": d_inst, "pe": d_pe}}


def _pe_cached():
    """記憶體裡的官方估值表（不觸發抓取）：({代號: 本益比}, {市場: 資料日})。沒有本益比（虧損等）不收。"""
    import fundamentals
    pe, dates = {}, {"TSE": None, "OTC": None}
    for c, v in ((fundamentals._cache.get("valuation_map") or {}).get("data") or {}).items():
        mk = "OTC" if str(v.get("source") or "").startswith("tpex") else "TSE"
        if fundamentals.valuation_value_ok("pe", v.get("pe")):
            pe[c] = v["pe"]
        dates[mk] = max(filter(None, (dates[mk], v.get("date"))), default=None)
    return pe, dates


def _rank_extra_of(extra, code, mk):
    f, t, a = extra["inst"][mk].get(code) or (None, None, None)
    return {"foreign": f, "trust": t, "inst_total": a, "pe": extra["pe"].get(code)}


SURGE_RULE = {"min_volume_lots": 1000, "base_days": 5, "min_ratio": 2.0, "top": 20,
              "scope": "上市、上櫃股票各自排名，不含 ETF",
              "formula": "當日成交量 ÷ 前 5 個交易日平均成交量",
              "note": "只用官方收盤成交量；當日成交量要達 1,000 張、且為 5 日均量的 2 倍以上才列入"}
_SURGE_BASE = {}              # 基期日期 → (寫入版本, 讀取時間, {代號: {日期: 張數}})
_SURGE_TTL = 600              # 同一組基期最久沿用幾秒
_SURGE_LOCK = threading.Lock()


def _surge_base(days):
    """前幾個交易日的官方成交量。那幾天的成交量有補檔或更正（store.ov_rev 變了）就重讀，不沿用舊值。"""
    from state_store import store
    k = tuple(days)
    with _SURGE_LOCK:
        rev = tuple(store.ov_rev.get(d, 0) for d in k)      # 先記版本再讀：讀的同時有人寫入，下次會重讀
        hit = _SURGE_BASE.get(k)
        if hit and hit[0] == rev and _time.time() - hit[1] < _SURGE_TTL:
            return hit[2]
        by = {}
        with store._conn() as conn:
            for r in conn.execute(f"SELECT code,bar_date,lots FROM official_volume WHERE bar_date IN ({','.join('?' * len(k))})",
                                  k).fetchall():
                by.setdefault(r["code"], {})[r["bar_date"]] = int(r["lots"])
        _SURGE_BASE.pop(k, None)
        while len(_SURGE_BASE) > 2:
            _SURGE_BASE.pop(next(iter(_SURGE_BASE)))
        _SURGE_BASE[k] = (rev, _time.time(), by)
        return by


def _rank_surge(L, date, phase):
    """爆量榜：(列, 說明)。基期五天缺任何一天的全市場成交量、或今天還沒收盤 → 列為 None 並說明原因，不拿較少天數湊。
    個別股票五天裡有一天沒有成交量紀錄（新上市、停牌）就不列入。"""
    if not date or phase != "close":
        return None, {"date": date, "base": None, "reason": "收盤資料出來後才計算"}
    try:
        import market_history
        n = SURGE_RULE["base_days"]
        days = market_history.prev_days(date, n)
        if len(days) < n:
            return None, {"date": date, "base": None, "reason": "查不到前 5 個交易日"}
        info = {"date": date, "base": [days[-1], days[0]], "reason": None}
        base = _surge_base(days)
        stocks = [s for s in L if not s.get("is_etf")]
        miss = [d for d in days if sum(1 for s in stocks if d in base.get(s.get("code"), {})) < 300]
        if miss:
            return None, {**info, "reason": f"缺 {miss[-1]} 的全市場成交量"}
        rows = []
        for s in stocks:
            v, b = s.get("volume_lots"), base.get(s.get("code"), {})
            if s.get("volume_unknown") or (v or 0) < SURGE_RULE["min_volume_lots"] or len(b) < n:
                continue
            avg = sum(b.values()) / n
            if avg > 0 and v / avg >= SURGE_RULE["min_ratio"]:
                rows.append({**_rk_row(s), "vol_ratio": round(v / avg, 2), "avg_vol_5d": round(avg)})
        rows.sort(key=lambda r: -r["vol_ratio"])
        return rows[:SURGE_RULE["top"]], info
    except Exception as e:
        logger.warning(f"_rank_surge: {type(e).__name__}")
        return None, {"date": date, "base": None, "reason": "成交量歷史暫時無法讀取"}


def _rank_val_yi(u):
    """法人排行用的成交值（億）：成交量未知或沒有成交就留空，不寫成 0。"""
    if u.get("volume_unknown") or (u.get("volume_lots") is None and not u.get("trade_value")) or not u.get("close"):
        return None
    return round(_rk_value(u)[0] / 1e8, 2)


def _rank_vol(u):
    """法人排行用的成交量（張）：未知就留空，不寫成 0。"""
    return None if u.get("volume_unknown") else u.get("volume_lots")


def _rk_sector_tables(uni):
    """產業熱度＋類股表現（同一份對齊資料；平均漲跌與成交比重同源）。回傳 (heat, sectors, vol_unknown)。"""
    by, by_all = {}, {}
    for s in uni:
        if s.get("is_etf"):
            continue
        by_all.setdefault(s.get("sector") or "其他", []).append(s)       # 成交比重：同一份對齊資料的全部列
        if s.get("change_pct") is not None:
            by.setdefault(s.get("sector") or "其他", []).append(s)       # 平均漲跌：只用有漲跌幅的列
    # 成交比重：只用成交量已知的列；分母為 0 或未知時比重留空，不寫成 0%（Codex 排行榜審查）
    _vk = lambda s: s.get("volume_lots") is not None and not s.get("volume_unknown") and s.get("close")
    tot = sum(_rk_value(s)[0] for L in by_all.values() for s in L if _vk(s))
    vol_unknown = sum(1 for L in by_all.values() for s in L if not _vk(s))
    _share = lambda L: (round(sum(_rk_value(s)[0] for s in L if _vk(s)) / tot * 100, 1)
                        if tot > 0 and any(_vk(s) for s in L) else None)
    heat = []
    for sec, L in by.items():
        if len(L) < 5 or sec == "其他":
            continue
        liq = [s for s in L if (s.get("volume_lots") or 0) >= 500] or L
        lead = max(liq, key=lambda s: s["change_pct"])
        lag = min(liq, key=lambda s: s["change_pct"])     # 領跌（弱勢排行用；不能拿最大漲幅那檔當領跌）
        heat.append({"sector": sec, "n": len(L), "avg": round(sum(s["change_pct"] for s in L) / len(L), 2),
                     "up": sum(1 for s in L if s["change_pct"] > 0), "down": sum(1 for s in L if s["change_pct"] < 0),
                     "share": _share(by_all.get(sec, L)),
                     # 價格來自盤中備援時帶來源名稱，畫面標示（Claude 審查 12/08）
                     "leader": {"code": lead["code"], "name": lead["name"], "chg": lead["change_pct"],
                                "src": _BK_SRC.get(lead.get("live_source"))},
                     "laggard": {"code": lag["code"], "name": lag["name"], "chg": lag["change_pct"],
                                 "src": _BK_SRC.get(lag.get("live_source"))}})
    heat.sort(key=lambda x: -x["avg"])
    # 類股表現（全部類股；與熱度同一份對齊資料，漲跌與成交比重同源）
    # 以全部列分組：整個類股都缺漲跌幅時仍保留成交比重，平均漲跌留空（Codex 排行榜審查第 4 輪）
    sectors = []
    for sec, LA in by_all.items():
        L = by.get(sec, [])
        sectors.append({"sector": sec, "n": len(LA), "n_change": len(L),
                        "avg_change_pct": round(sum(s["change_pct"] for s in L) / len(L), 2) if L else None,
                        "up": sum(1 for s in L if s["change_pct"] > 0), "down": sum(1 for s in L if s["change_pct"] < 0),
                        "share": _share(LA)})
    sectors.sort(key=lambda x: -(x["share"] if x["share"] is not None else -1))
    return heat, sectors, vol_unknown


_INST_RANK_CACHE = {"t": 0.0, "v": None, "k": None}
_INST_RANK_LOCK = threading.Lock()


def _inst_rank_compute(flow, info=None):
    from stock_universe import build_live_universe
    info = info or {}
    f_date, f_src = info.get("date") or None, info.get("source") or None
    if f_src not in ("finmind", "twse_t86", "db"):
        f_src = None
    if f_date is None:
        f_src = None             # 日期無法確認時來源也標「—」（UI5 合併審查 12/06）
    meta_ok = f_date is not None and f_src is not None
    # 缺日期時日期與來源都標「—」、結果不快取。不用 inst_status()：那是最近一次抓取的狀態，可能是另一份資料
    # （UI5 合併審查第 2 輪 12/06）。
    px = {s.get("code"): s for s in build_live_universe(include_backup=True)}
    pe, pe_dates = _pe_cached()
    rows = []
    for code, v in flow.items():
        u = px.get(code) or {}
        if u.get("is_etf") or not u.get("close"):
            continue
        fo, tr, to = v.get("foreign_net", 0), v.get("trust_net", 0), v.get("total_net", 0)
        de = v.get("dealer_net")    # 股數相減後換算（inst_dealer）。沒有這個值（12/27 加欄位以前存的日子只有各自進位的張數）：
        # 不用相減推算（可能差 1 張，淨額 0 會被排進買超或賣超），顯示「—」、不列入自營商排行（UI5 合併審查 12/06）
        rows.append({"code": code, "name": v.get("name") or u.get("name"), "sector": u.get("sector") or "",
                     "close": u.get("close"), "change_pct": u.get("change_pct"),
                     "backup": bool(u.get("live_source")), "backup_src": _BK_SRC.get(u.get("live_source")),
                     "foreign": fo, "trust": tr, "dealer": de, "total": to,
                     "value_yi": _rank_val_yi(u), "value_est": _rk_value(u)[1], "volume_lots": _rank_vol(u), "pe": pe.get(code)})

    def top(k, buy):
        L = [r for r in rows if r.get(k) is not None and (r[k] > 0 if buy else r[k] < 0)]
        return sorted(L, key=lambda r: r[k], reverse=buy)[:20]
    # 2026-12-04 財經觀察員 #13：收盤價／漲跌取自即時母體，日期可能晚於 T86（13:30～約 16:00 之間是不同天），
    # 另外回傳股價日期，前端與法人日期不同時分開標示。
    from collections import Counter
    _pd = Counter((px.get(r["code"]) or {}).get("quote_date") for r in rows if (px.get(r["code"]) or {}).get("quote_date"))
    px_date = _pd.most_common(1)[0][0] if _pd else None
    src = ("FinMind 轉載（證交所 T86 暫時取不到時的備援）" if f_src == "finmind"
           else "證交所 T86 三大法人買賣超日報" if f_src == "twse_t86"
           else "資料庫已存的三大法人日報（證交所與 FinMind 暫時都取不到時沿用）" if f_src == "db"
           else "—")   # 來源不明時寫「—」，不預設成 T86（UI5 審查 12/06）
    return {"date": f_date, "px_date": px_date, "pe_date": pe_dates["TSE"], "n": len(rows),
            "foreign_buy": top("foreign", True), "foreign_sell": top("foreign", False),
            "trust_buy": top("trust", True), "trust_sell": top("trust", False),
            "dealer_buy": top("dealer", True), "dealer_sell": top("dealer", False),
            "total_buy": top("total", True), "total_sell": top("total", False),
            "source": src + "（僅上市，單位：張）", "source_kind": f_src,
            "stale": bool(info.get("stale")),
            # 這份資料有任何一檔沒有自營商明細（全部或部分缺），自營商空榜改說明缺漏（UI5 第 2 輪審查 12/06）；
            # 缺的是哪幾檔（代號→產業），前端套用產業／自選股篩選後據此判斷缺的股票在不在範圍內（第 3 輪）
            "dealer_missing": any(r["dealer"] is None for r in rows),
            "dealer_missing_codes": {r["code"]: r["sector"] for r in rows if r["dealer"] is None},
            "_meta_ok": meta_ok}


INST_CUM_DAYS = (3, 5, 10, 20)
_INST_CUM_CACHE = {}          # 天數 → (到期時間, 結果)；只存成功結果，每種身分 4 筆


def _inst_cum_compute(n: int):
    """最近 n 個連續交易日的法人買賣超累計（張，僅上市、不含 ETF）。中間缺任何一天就不湊合計，回報實際連續幾天。
    資料庫只存有法人進出的股票；某檔在區間內少幾天，照實標出有資料的天數，不補 0。"""
    from state_store import store
    from stock_universe import build_live_universe
    raw = store.get_inst_dates(limit=n + 1)
    st_, meta = store.read_metas(["inst_partial"] + [f"inst_source:{d}" for d in raw])
    if not raw or st_ != "ok":
        return {"error": "法人資料暫時無法讀取", "load_failed": True}
    # 只抓到一部分的日子不算完整；轉載來源（FinMind）寫進來的日子只有站主可以用——兩種都當成缺那一天，不湊合計
    bad = set(meta.get("inst_partial") or {})
    if not research_access.allowed():
        bad |= {d for d in raw if (meta.get(f"inst_source:{d}") or {}).get("source") == "finmind"}
    dates = [d for d in raw if d not in bad]
    if not dates:
        return {"days": n, "date": None, "have": 0, "insufficient": True, "missing_day": raw[0]}
    chain, gap = _inst_trading_chain(dates)
    if len(chain) < n:
        return {"days": n, "date": chain[0], "have": len(chain), "insufficient": True, "missing_day": gap}
    chain = chain[:n]
    tot = store.get_inst_sums(chain)
    if not tot:
        return {"error": "法人資料暫時無法讀取", "load_failed": True}
    px = {s.get("code"): s for s in build_live_universe(include_backup=True)}
    pe, pe_dates = _pe_cached()
    rows = []
    for r in tot:
        u = px.get(r["code"]) or {}
        if u.get("is_etf") or not u.get("close"):
            continue
        f, t, a = int(r["f"] or 0), int(r["t"] or 0), int(r["a"] or 0)
        rows.append({"code": r["code"], "name": u.get("name"), "sector": u.get("sector") or "", "close": u.get("close"),
                     "change_pct": u.get("change_pct"), "backup": bool(u.get("live_source")),
                     "backup_src": _BK_SRC.get(u.get("live_source")),
                     "foreign": f, "trust": t, "dealer": int(r["d"] or 0), "total": a, "n_days": int(r["n"]),
                     "value_yi": _rank_val_yi(u), "value_est": _rk_value(u)[1], "volume_lots": _rank_vol(u), "pe": pe.get(r["code"])})
    from collections import Counter
    pd_ = Counter((px.get(r["code"]) or {}).get("quote_date") for r in rows if (px.get(r["code"]) or {}).get("quote_date"))
    out = {"days": n, "date": chain[0], "from": chain[-1], "px_date": pd_.most_common(1)[0][0] if pd_ else None, "pe_date": pe_dates["TSE"],
           "n": len(rows), "source": "證交所三大法人買賣超日報，逐日累加（僅上市，單位：張）"}
    for k in ("foreign", "trust", "dealer", "total"):
        out[k + "_buy"] = sorted((r for r in rows if r[k] > 0), key=lambda r: -r[k])[:20]
        out[k + "_sell"] = sorted((r for r in rows if r[k] < 0), key=lambda r: r[k])[:20]
    return out


def _inst_otc_rank(n: int = 1) -> dict:
    """上櫃法人買賣超排行（12/29）：櫃買中心每天的存檔，最近 n 個連續交易日累計（1＝單日），股票不含 ETF。
    與上市同規則：中間缺一天就不湊合計。只讀資料庫，讀不到回 failed，不影響上市那一半。"""
    try:
        import market_history as mh
        from stock_universe import build_live_universe
        dates = mh.otc_inst_dates(n + 1)
        if not dates:
            return {"date": None, "have": 0, "insufficient": True}
        chain = [dates[0]] if n == 1 else _inst_trading_chain(dates)[0][:n]
        if len(chain) < n:
            return {"date": chain[0], "have": len(chain), "insufficient": True}
        px = {s.get("code"): s for s in build_live_universe(include_backup=True)}
        pe, _ = _pe_cached()
        rows = []
        for r in mh.otc_inst_sums(chain):
            u = px.get(r["code"]) or {}
            if u.get("is_etf") or not u.get("close") or None in (r["f"], r["t"], r["a"]):
                continue
            rows.append({"code": r["code"], "name": u.get("name"), "sector": u.get("sector") or "", "close": u.get("close"),
                         "change_pct": u.get("change_pct"), "backup": bool(u.get("live_source")),
                         "backup_src": _BK_SRC.get(u.get("live_source")), "foreign": int(r["f"]), "trust": int(r["t"]),
                         "dealer": int(r["d"]), "total": int(r["a"]), "n_days": int(r["n"]), "value_yi": _rank_val_yi(u),
                         "value_est": _rk_value(u)[1], "volume_lots": _rank_vol(u), "pe": pe.get(r["code"])})
        out = {"date": chain[0], "from": chain[-1], "n": len(rows), "source": "櫃買中心三大法人買賣超日報（單位：張）"}
        for k in ("foreign", "trust", "dealer", "total"):
            out[k + "_buy"] = sorted((r for r in rows if r[k] > 0), key=lambda r: -r[k])[:20]
            out[k + "_sell"] = sorted((r for r in rows if r[k] < 0), key=lambda r: r[k])[:20]
        return out
    except Exception as e:
        logger.warning(f"_inst_otc_rank: {type(e).__name__}")
        return {"failed": True}


import threading as _th
_INST_FLOW_CACHE = {"t": 0, "v": None, "lock": _th.Lock()}


_INST_SECTOR_CACHE = {"m": {}, "lock": _th.Lock()}      # m：{(市場, 天數): (時間, 回應)}，最多 6 份


import threading as _th
_INST_STREAK_CACHE = {"t": 0, "v": None, "lock": _th.Lock()}


def _inst_streak_lists(rows, chain, gap, px):
    """連買／連賣名單：上市（inst_daily）與上櫃（inst_daily_otc）共用同一套規則。rows 為 chain 期間的逐日逐檔列。"""
    by = {}
    for r in rows:
        by.setdefault(r["code"], {})[r["trade_date"]] = r
    out = []
    for code, dd in by.items():
        u = px.get(code) or {}
        if u.get("is_etf") or not u.get("close"):
            continue
        rec = {"code": code, "name": u.get("name") or next(iter(dd.values())).get("name"),
               "sector": u.get("sector") or "", "close": u.get("close"), "change_pct": u.get("change_pct")}
        for key, tag in (("foreign_net", "f"), ("trust_net", "t")):
            # 新到舊。該檔當天沒有列（或欄位缺值）＝不知道，不當 0：連買遇到就停，標未確認（12/06 Codex 審查）
            seq = [(dd.get(d) or {}).get(key) for d in chain]
            v0 = seq[0]
            sign = 1 if (v0 or 0) > 0 else -1 if (v0 or 0) < 0 else 0
            n = 0; cum = 0; hit_unknown = False
            if sign:
                for v in seq:
                    if v is None:
                        hit_unknown = True
                        break
                    if (v > 0) == (sign > 0) and v != 0:
                        n += 1; cum += v
                    else:
                        break
            rec[tag + "_streak"] = n * sign
            rec[tag + "_cum"] = cum
            # 連買一路延續到缺口（資料庫缺的交易日、該檔缺列的那天，或可用資料的最舊一天）：實際天數可能更長，標未確認
            rec[tag + "_unconfirmed"] = bool(sign and (hit_unknown or n == len(chain)))
            _f5 = seq[:5]                                                   # 不足 5 個連續交易日或有缺值時不湊合計
            rec[tag + "_5d"] = sum(_f5) if len(chain) >= 5 and all(v is not None for v in _f5) else None
            rec[tag + "_today"] = v0
        out.append(rec)
    def top(tag, sign):
        c = [r for r in out if r[tag + "_streak"] * sign >= 2]
        c.sort(key=lambda r: (abs(r[tag + "_streak"]), abs(r[tag + "_cum"])), reverse=True)
        return c[:30]
    return {"days": len(chain), "dates": chain[:5], "latest": chain[0], "missing_day": gap,
            "foreign_buy": top("f", 1), "foreign_sell": top("f", -1),
            "trust_buy": top("t", 1), "trust_sell": top("t", -1)}


def _inst_streak_compute():
    try:
        from state_store import store
        from stock_universe import build_full_universe
        dates = store.get_inst_dates(limit=30)            # 新到舊
        px = {s.get("code"): s for s in build_full_universe()}
        otc = _inst_streak_otc(px)
        if not dates:
            return {"days": 0, "dates": [], "msg": "尚未累積資料", "otc": otc}
        # 12/06（NEW-13）：依交易日曆逐日判定。資料庫缺某個交易日時，原本直接跳過那天、把前後兩天當成連續，
        # 連買天數會跨過不知道買賣的那一天。改成只用「從最新一天往前、逐日都有資料」的那一段；
        # 連買一路延續到缺口前就停，標「未確認」（缺的那天可能中斷，也可能延續）。只影響排行榜顯示，不影響選股。
        chain, gap = _inst_trading_chain(dates)
        return {**_inst_streak_lists(store.get_inst_since(chain[-1]), chain, gap, px), "otc": otc}
    except Exception as e:
        return {"error": str(e)}


def _inst_streak_otc(px):
    """上櫃法人連買（12/29）：櫃買中心每天的存檔。讀不到回 failed，不影響上市那一半。"""
    try:
        import market_history as mh
        dates = mh.otc_inst_dates(30)
        if not dates:
            return {"days": 0, "latest": None}
        chain, gap = _inst_trading_chain(dates)
        return _inst_streak_lists(mh.otc_inst_rows(chain[-1]), chain, gap, px)
    except Exception as e:
        logger.warning(f"_inst_streak_otc: {type(e).__name__}")
        return {"failed": True}


def _inst_trading_chain(dates):
    """dates：資料庫已有的法人資料日（新到舊，YYYY-MM-DD）。從最新一天往前逐個交易日比對，
    回傳 (連續都有資料的日期清單（新到舊）, 第一個缺資料的交易日或 None)。查不到交易日曆時保守只用最新一天。"""
    from datetime import datetime as _dt, timedelta as _td
    chain = [dates[0]]
    try:
        from finmind_data import _tday
        for d in dates[1:]:
            want = _dt.strptime(chain[-1], "%Y-%m-%d") - _td(days=1)
            for _ in range(15):                                   # 往前找上一個交易日（跳過週末、休市日）
                if _tday(want):
                    break
                want -= _td(days=1)
            w = want.strftime("%Y-%m-%d")
            if w != d:
                return chain, w
            chain.append(d)
        return chain, None
    except Exception as e:
        logger.warning(f"_inst_trading_chain: {type(e).__name__}")
        return chain, ("unknown" if len(dates) > 1 else None)   # 判斷不了是否連續：只用最新一天，其餘當缺口


_re_lq = _re.compile(r"[0-9A-Z]{4,6}")


# 2026-12-20 資安／效能稽核：單檔報價每個沒命中快取的代號都要排一次全站共用的 MIS 節流（1.7 秒一個請求），
# 原本不限同時數量，輪換代號即可讓 12 條網頁執行緒全卡在節流排隊。改為：不在全市場清單的代號直接 404（不打外部），
# 同時對外查詢最多 _QUOTE_CONC 個，等不到名額就回「暫時抓不到」，不佔住執行緒。
_QUOTE_CONC = 2
_QUOTE_SEM = threading.BoundedSemaphore(_QUOTE_CONC)
_QUOTE_WAIT_SEC = 3.0


def _scan_batch_kind(a: dict):
    """公開首頁用：這批掃描屬於哪一場（盤後初掃／晚間複掃／夜間複掃／清晨複掃／盤前定案）。
    掃描稽核有記 slot 就用；舊紀錄依完成時間推定（各場掃描約 15–20 分鐘完成），推定時標 inferred。"""
    names = {"1630": "盤後初篩", "1830": "晚間複核", "2200": "夜間複核", "0600": "清晨複核", "0820": "盤前定案"}
    slot = str(a.get("slot") or "")
    if slot in names:
        return {"slot": slot, "name": names[slot], "final": slot == "0820", "inferred": False}
    if slot:
        return None                       # 有記錄但不認得的場次：不推定
    try:
        hh, mm = map(int, str(a.get("date") or "")[11:16].split(":"))
        t = hh * 60 + mm
    except Exception:
        return None
    for lo, hi, sl in ((16 * 60 + 30, 18 * 60 + 30, "1630"), (18 * 60 + 30, 22 * 60, "1830"), (22 * 60, 24 * 60, "2200"),
                       (0, 6 * 60, "2200"), (6 * 60, 8 * 60 + 20, "0600"), (8 * 60 + 20, 10 * 60, "0820")):
        if lo <= t < hi:
            # 推定的場次只用來標示，不當成正式定案（正式訊號數必須有確認的定案場次才顯示；Codex 首頁審查第 3 輪）
            return {"slot": sl, "name": names[sl], "final": False, "inferred": True}
    return None


def _next_scan_info(now=None):
    """公開首頁：下一次排程掃描（交易日才有；國定假日依 freshness.is_trading_day 排除）。"""
    from datetime import timedelta as _td
    import freshness
    now = now or freshness.now_tpe()
    names = {"0600": "清晨複核", "0820": "盤前定案", "1630": "盤後初篩", "1830": "晚間複核", "2200": "夜間複核"}
    for dd in range(0, 10):
        day = (now + _td(days=dd)).replace(hour=0, minute=0, second=0, microsecond=0)
        if not freshness.is_trading_day(day):
            continue
        for slot in ("0600", "0820", "1630", "1830", "2200"):
            at = day.replace(hour=int(slot[:2]), minute=int(slot[2:]))
            if at > now:
                return {"slot": slot, "name": names[slot], "at": at.strftime("%Y-%m-%dT%H:%M:00+08:00")}
    return None


def _latest_final_public(now=None):
    """最近一次已完成的盤前定案（含 08:55 備援）。由今天（台北）往前找最多 10 個日曆日的 consensus_done 標記。
    回傳 {"session","mode":"final"|"fallback","sent"(檔數),"at"}；找不到回 None；資料庫讀取失敗則拋例外。"""
    import freshness
    from datetime import timedelta as _td
    from state_store import store
    now = now or freshness.now_tpe()
    for i in range(10):
        d = now - _td(days=i)
        if i == 0 and now.hour * 60 + now.minute < 8 * 60 + 20:
            continue                                   # 今天還沒到定案時間：不可能有今天的定案
        if not freshness.is_trading_day(d):
            continue
        key = d.strftime("%Y-%m-%d")
        st, m = store.read_meta(f"consensus_done:{key}")
        if st == "error":
            raise RuntimeError(f"consensus_done:{key} 讀取失敗")
        if not isinstance(m, dict):
            continue
        sent = m.get("sent")
        mode = str(m.get("mode") or "")
        return {"session": key, "mode": "final" if mode == "final" else ("fallback" if mode.startswith("fallback") else None),
                "sent": len(sent) if isinstance(sent, list) else None, "at": m.get("at")}
    return None


# ★ 新增：2026-10-16——個股 AI 財報／基本面整理（登入可看）。預設回傳今天已產生
# 的快取；帶 ?build=1 時即時產生一次（會呼叫 AI，當日快取避免重複花成本）。路徑刻意
# 不放在 /api/instruments/ 之下，避免 protect.first_guard 的代號格式檢查把帶子路徑的
# 網址誤判成格式錯誤而在登入檢查前先回 400。
_RPT_BUILDS: dict = {}
_RPT_LOCK = threading.Lock()


_RPT_BUILD_SEM = threading.BoundedSemaphore(2)   # 2026-12-03 資安稽核：同時最多 2 份在產生（每份可能跑 90 秒以上）


def _report_build_quota(per_ip: int = 6, total: int = 60, per_member: int = 6, per_member_day: int = 15) -> bool:
    """每小時：每個來源 IP 6 份、每位會員 6 份（2026-12-03 資安稽核：多開 IP 就能用光全站額度 → 再加會員別上限）、
    全站 60 份；另每位會員每天 15 份（2026-12-03 資安稽核：避免單人整天持續消耗付費模型額度）。
    站主只受 IP 上限，不受全站與會員別上限（會員用量不會把站主擋在外面）。"""
    import time as _t
    try:
        import protect
        ip = protect._ip()
    except Exception:
        ip = request.remote_addr or "?"
    owner = _viewer_is_owner()
    sub = ""
    try:
        sub = (members.current_member() or {}).get("sub") or ""
    except Exception:
        pass
    keys = ["ip:" + ip] + (["sub:" + sub, "day:" + sub] if (sub and not owner) else [])
    lim = lambda k: per_member if k.startswith("sub:") else per_member_day if k.startswith("day:") else per_ip
    now = _t.time()
    with _RPT_LOCK:
        for k in list(_RPT_BUILDS):
            win = 86400 if k.startswith("day:") else 3600
            _RPT_BUILDS[k] = [x for x in _RPT_BUILDS[k] if now - x < win]
            if not _RPT_BUILDS[k]:
                _RPT_BUILDS.pop(k)
        if not owner and sum(len(v) for k, v in _RPT_BUILDS.items() if k.startswith("ip:")) >= total:
            return False
        for k in keys:
            if len(_RPT_BUILDS.get(k, [])) >= lim(k):
                return False
        for k in keys:
            _RPT_BUILDS.setdefault(k, []).append(now)
        return True


_BK_SRC = {"cnyes": "鉅亨網", "yahoo": "Yahoo", "fugle": "富果"}     # 盤中備援來源的畫面名稱（2026-12-08）


def _snap_time_label(at):
    if not at:
        return None
    import realtime
    t = datetime.fromtimestamp(at, realtime.TZ)
    return t.strftime("%H:%M") if t.date() == realtime.now_tpe().date() else f"{t.month}/{t.day} {t:%H:%M}"


@app.route("/api/freshness")
def api_freshness():
    """各資料目前的日期與應有日期（只讀快取／資料庫）。網頁每分鐘查一次，版本變了就自動重新載入。"""
    try:
        import freshness
        st = freshness.status()
        if st.get("late"):
            freshness.kick_background()      # 有人在看、且有資料落後：立刻在背景補抓（每分鐘最多一次）
        return jsonify(st)
    except Exception as e:
        return jsonify({"error": str(e)}), 500


_PRIVATE_DELIVERY_HOSTS = {"api.telegram.org"}


@app.route("/api/source_health")
def api_source_health():
    """各外部資料來源（依主機分類）的連線健康：最近成功率、延遲、最後成功時間。"""
    try:
        import source_health
        snap = source_health.snapshot()
        # 12/06：只給錯誤類別。12/30：站主也一樣——原始錯誤字串帶主機與連線細節，會被外洩攔截整段換掉，反而看不到原因；原文在日誌
        snap["sources"] = [({**r, "last_err": source_health.brief_error(r["last_err"])} if r.get("last_err") else r) for r in snap.get("sources", [])]
        if not _viewer_is_owner():
            # 2026-12-03 自選股隱私：Telegram 只用來投遞（含只送站主本人的自選股公告／警示），
            # 它的請求次數與最後請求時間會隨站主自選股命中而變動，一般會員看不到這一列。
            src = [r for r in snap.get("sources", []) if r.get("host") not in _PRIVATE_DELIVERY_HOSTS]
            snap = {**snap, "sources": src,
                    "counts": {k: sum(1 for r in src if r.get("state") == k)
                               for k in ("ok", "warn", "down", "limited", "unknown")}}
        return jsonify(snap)
    except Exception as e:
        return jsonify({"error": str(e)}), 500


_MEMBER_FM_CODES_PER_HOUR = 15          # 每位會員每小時可觸發 FinMind 新查詢的「不同個股」數；同一檔重看不計
_member_fm_seen = {}                     # sub -> {code: 首次查詢時間}
_member_fm_lock = _th.Lock()


def _member_fm_cache_only(code) -> bool:
    """2026-12-03（資安稽核 #1）：一般會員本小時已查過 N 檔不同個股、這次又是新的一檔 → 本次只用快取／官方資料。
    站主、單人模式不受限。只影響 FinMind 補充資料，官方資料照常顯示。"""
    try:
        if members.viewer_is_owner():
            return False
        sub = (members.current_member() or {}).get("sub")
        if not sub:
            return False
        import time as _t
        now, c = _t.time(), str(code or "").upper()[:12]
        with _member_fm_lock:
            seen = {k: v for k, v in (_member_fm_seen.get(sub) or {}).items() if now - v < 3600}
            if c in seen:
                _member_fm_seen[sub] = seen
                return False
            if len(seen) >= _MEMBER_FM_CODES_PER_HOUR:
                _member_fm_seen[sub] = seen
                return True
            seen[c] = now
            _member_fm_seen[sub] = seen
            if len(_member_fm_seen) > 5000:          # 防止長期累積
                for k in [k for k, v in _member_fm_seen.items() if not v][:1000]:
                    _member_fm_seen.pop(k, None)
            return False
    except Exception:
        return False


def _research_ctx(fn):
    """個股研究頁的請求在「研究情境」下執行：FinMind 查詢遵守研究保留額度，被拒時不動選股掃描共用的狀態。"""
    import functools

    @functools.wraps(fn)
    def _w(*a, **k):
        import finmind_data as _f
        code = k.get("code") or k.get("ticker") or (a[0] if a else "")
        co = _member_fm_cache_only(code)
        if co:
            # ★ 12/05 稽核 NEW-03：這位會員本小時額度已用完，這次是降級（只用快取／官方）的回應；
            #   回應快取的鍵只分站主／會員，寫進去會讓還有額度的其他會員拿到降級版 → 這次不寫入共用快取
            try:
                from flask import g as _g
                _g._pc_key = None
            except Exception:
                pass
        return _f.research_call(fn, *a, cache_only=co, **k)
    return _w


@app.route("/api/usage")
@members.owner_required
def api_usage():
    """站主：外部 API 用量彙總——AI token（各家累積與今日）、FinMind 額度、記憶體。"""
    out = {}
    try:
        import llm
        rep = llm.usage_report()                      # ★ 12/05 F-06：補寫＋讀取＋花費出自同一份快照
        u, claude_usd = rep["usage"], rep["claude_usd"]
        today = (datetime.now(timezone.utc) + timedelta(hours=8)).strftime("%Y-%m-%d")
        known = isinstance(u, dict)                   # 讀不到時顯示「暫時讀不到」，不顯示成 0
        u = u if known else {}
        out["llm"] = {"provider": llm.provider_name(), "available": llm.available(), "usage_unknown": not known,
                      "total": u.get("total", {}), "today": (u.get("by_day", {}) or {}).get(today, {}),
                      "by_day": u.get("by_day", {}), "last": u.get("last"),
                      "claude_month_usd": claude_usd, "claude_budget_usd": llm._anthropic_budget_usd(),
                      "pending_unwritten": rep["pending"],
                      # 2026-12-20 D05：待補（尚未寫進資料庫）的用量事件筆數；None＝不明
                      "pending_count": rep.get("pending_count"), "events": u.get("events"),
                      "quality": u.get("quality")}
    except Exception as e:
        out["llm_error"] = str(e)
    try:
        import finmind_data as finmind
        out["finmind"] = finmind.status()
    except Exception as e:
        out["finmind_error"] = str(e)
    try:
        import resource
        out["memory_rss_mb"] = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1)
    except Exception:
        pass
    return jsonify(out)


@app.route("/api/db_stats")
@members.owner_required
def api_db_stats():
    """資料庫用量：各表筆數與大小、meta 各鍵大小、K 線覆蓋檔數與日期範圍（只有計數，不含內容）。"""
    from state_store import store, USE_PG
    out = {"engine": "postgres" if USE_PG else "sqlite", "tables": [], "meta_top": []}
    try:
        with store._conn() as conn:
            if USE_PG:
                out["db_bytes"] = conn.execute("SELECT pg_database_size(current_database()) AS b").fetchone()["b"]
                names = [r["t"] for r in conn.execute("SELECT relname AS t FROM pg_stat_user_tables").fetchall()]
            else:
                names = [r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
            for t in names:
                try:
                    n = conn.execute(f'SELECT COUNT(*) AS n FROM "{t}"').fetchone()["n"]
                    b = conn.execute("SELECT pg_total_relation_size(?::regclass) AS b", (t,)).fetchone()["b"] if USE_PG else None
                    out["tables"].append({"table": t, "rows": n, "bytes": b})
                except Exception as e:
                    out["tables"].append({"table": t, "error": str(e)})
            out["tables"].sort(key=lambda x: -(x.get("bytes") or x.get("rows") or 0))
            for r in conn.execute("SELECT key, LENGTH(value) AS b FROM meta ORDER BY 2 DESC LIMIT 12").fetchall():
                out["meta_top"].append({"key": r["key"], "bytes": r["b"]})
            try:
                r = conn.execute("SELECT COUNT(DISTINCT ticker) AS n, MIN(bar_date) AS a, MAX(bar_date) AS z FROM ohlcv_bars WHERE tf_key='daily'").fetchone()
                out["ohlcv_daily"] = {"tickers": r["n"], "from": r["a"], "to": r["z"]}
            except Exception:
                pass
    except Exception as e:
        out["error"] = str(e)
    return jsonify(out)


_long_hist_cache = {}
from concurrent.futures import ThreadPoolExecutor as _TPE
_INST_POOL = _TPE(max_workers=8)


def _long_history(t):
    """K 線圖用的長歷史（約 5 年日線，還原價）。與掃描共用的 fetch_ohlcv 分開，避免影響掃描快取；
    30 分鐘快取。失敗回 None（前端退回使用一年資料）。"""
    import time as _t
    c = _long_hist_cache.get(t)
    if c and _t.time() - c[0] < 1800:
        return c[1]
    try:
        from data_fetcher import _yf_history
        h = _yf_history(t, period="5y", interval="1d", auto_adjust=True)
        if h is None or h.empty:
            return None
        h = h.dropna(subset=["Open", "High", "Low", "Close"])
        d = {"dates": [i.strftime("%Y-%m-%d") for i in h.index], "adjusted": True,
             "opens": [round(float(x), 2) for x in h["Open"]], "highs": [round(float(x), 2) for x in h["High"]],
             "lows": [round(float(x), 2) for x in h["Low"]], "closes": [round(float(x), 2) for x in h["Close"]],
             # 缺量保留為 None（前端顯示「—」、量價分布不計入），真正的 0 量仍為 0（Codex 第 8 輪 #3）
             "volumes": [None if x != x else int(float(x) // 1000) for x in h["Volume"]]}
        bad = sum(1 for i in range(len(d["dates"])) if d["highs"][i] < d["lows"][i]
                  or not (d["lows"][i] - 1e-6 <= d["closes"][i] <= d["highs"][i] + 1e-6))
        n_fm = 0
        try:   # Yahoo 偶爾晚一天更新：用 FinMind 把最新交易日接上去
            import finmind_data as finmind
            n_fm = finmind.append_to_series(d, t.split(".")[0])
        except Exception as _e:
            logger.warning(f"_long_history finmind {t}: {_e}")
        d["quality"] = {"bars": len(d["dates"]), "bad_ohlc": bad, "zero_volume": sum(1 for v in d["volumes"] if v == 0),
                        "source": "Yahoo Finance 日線（還原價，已含除權息調整）" + (f"；最新 {n_fm} 根由 FinMind 補上" if n_fm else "")}
        _long_hist_cache[t] = (_t.time(), d)
        # 2026-11-14 記憶體稽核：每檔約 288KB、原本永不刪除——清掉過期的，最多留 40 檔
        for _k in [k for k, v in list(_long_hist_cache.items()) if _t.time() - v[0] >= 1800]:
            _long_hist_cache.pop(_k, None)
        while len(_long_hist_cache) > 40:
            _long_hist_cache.pop(min(_long_hist_cache, key=lambda k: _long_hist_cache[k][0]), None)
        return d
    except Exception as e:
        logger.warning(f"_long_history {t}: {e}")
        return None


def _rsubmit(fn, *a):
    """把工作丟到執行緒池時，讓工作本身也在研究情境下執行（contextvars 不會自動帶進執行緒池）。"""
    import finmind_data as _f
    return _f.research_submit(_INST_POOL, fn, *a)      # 12/05 NEW-14：連「只用快取」一起帶進池內


def _peers_block(code, sec):
    """同產業比較（研究頁）：同（日期, 行情階段）的同業依成交值排序，附估值排名。抽出成函式以便測試。"""
    from stock_universe import build_live_universe, dominant_quote_key, quote_phase
    import fundamentals as _fund
    vm = _fund.fetch_valuation_map()
    same = [x for x in build_live_universe(include_backup=True) if x.get("sector") == sec and not x.get("is_etf") and x.get("close")]
    # 2026-12-03（Codex 排行榜審查）：成交值排序、平均漲跌與名次只用同一個（日期, 行情階段）的同業，
    # 不把昨日收盤與今日盤中混在一起；估值排名（官方估值表）仍用全產業
    _pk = dominant_quote_key(same)
    cur = [x for x in same if _pk and (x.get("quote_date"), quote_phase(x)) == _pk]   # 沒有可對齊分組就不做行情比較
    # 成交值可計算的列才排成交值、才算進「成交值前 N 檔」（缺量不當 0，也不佔名額；Codex 排行榜審查第 4 輪）
    # 今天尚無成交（close 只是昨收參考價）或成交量其實未知的列：不排成交值、不顯示為現價（Codex 第 5 輪）
    _trd = lambda x: not (x.get("no_trade_today") or x.get("price_is_ref") or x.get("no_trade_date"))
    ranked = sorted([x for x in cur if x.get("volume_lots") is not None and not x.get("volume_unknown") and _trd(x)],
                    key=lambda x: -_rk_value(x)[0])
    top = ranked[:8] if ranked else (cur or same)[:8]
    n_ranked = min(8, len(ranked))
    if code not in [x.get("code") for x in top]:
        top += [x for x in same if x.get("code") == code]
    chg = [x["change_pct"] for x in cur if x.get("change_pct") is not None]
    _me = next((x for x in cur if x.get("code") == code), None)
    rank = (sorted(chg, reverse=True).index(_me["change_pct"]) + 1
            if _me is not None and _me.get("change_pct") is not None else None)
    # 同業定位：用整個產業（非只前 8 名）算本檔在本益比／殖利率的排名，零額外抓取（same、vm 都已在手）。
    # 只排「有該指標」的同業，標清楚母體 n；本益比取正值（虧損無本益比不納入），由低到高（第 1＝最便宜）；
    # 殖利率由高到低（第 1＝最高）。資料全來自官方估值表，不推估。
    import statistics as _stats
    _self = vm.get(code) or {}
    self_pe, self_yield = _self.get("pe"), _fund.yield_shown(_self)
    # 12/28：上市、上櫃的估值表各自更新，一邊沿用舊的時候不混著排名；以本檔的資料日為準，日期不同的留空
    _vday = _self.get("date")
    _vsame = lambda c: (vm.get(c) or {}).get("date") == _vday or not _vday
    _pev = lambda c: (vm.get(c) or {}).get("pe") if _vsame(c) else None
    pes = sorted(v for v in (_pev(x.get("code")) for x in same) if v and v > 0)
    # 12/28：超過上限的殖利率是待核對值，不進排名與中位數；官方明寫 0.00（未配息）的上市股要算進去，和上櫃一致
    _yd = lambda c: _fund.yield_shown(vm.get(c)) if _vsame(c) else None
    yds = sorted((v for v in (_yd(x.get("code")) for x in same) if v is not None and v <= YIELD_ANOMALY_PCT), reverse=True)

    import content_audit
    _pbv = lambda c: None if not _vsame(c) or "pb" in content_audit.held_fields(c) else (vm.get(c) or {}).get("pb")

    def _rk(arr, val):
        return [arr.index(val) + 1, len(arr)] if (val is not None and val in arr) else None

    # 12/28：同業一起看月營收年增率、累計每股盈餘與毛利率。只拿「同一個月、同一季」相比，期別不同的列留空並標明；讀不到就不給
    rev_p, yoy, ytd, ytd_p = None, {}, {}, None
    try:
        rm = _fund.fetch_monthly_revenue_map() or {}
        _rs = {x["code"]: rm[x["code"]] for x in same if x.get("code") in rm and rm[x["code"]].get("yoy_pct") is not None
               and (rm[x["code"]].get("revenue_ly") is None or rm[x["code"]]["revenue_ly"] > 0)}        # 去年同月是 0 或負數：年增率沒有意義
        if _rs:
            rev_p = max(r.get("period") or "" for r in _rs.values())          # 最新一個月；還沒申報的公司不拿上個月來比
            if sum(r.get("period") == rev_p for r in _rs.values()) < 0.5 * len(_rs):
                rev_p = _stats.mode(r.get("period") or "" for r in _rs.values())
            yoy = {c: r["yoy_pct"] for c, r in _rs.items() if r.get("period") == rev_p and "yoy" not in content_audit.held_fields(c)}
    except Exception as e:
        logger.warning(f"peers 月營收：{type(e).__name__}")
    try:
        import fin_history
        _lc = fin_history.latest_cumulative([x.get("code") for x in top])
        if _lc:
            ytd_p = (_lc.get(str(code)) or {}).get("period") or _stats.mode(r["period"] for r in _lc.values())
            ytd = {c: r for c, r in _lc.items() if r["period"] == ytd_p}
    except Exception as e:
        logger.warning(f"peers 財報：{type(e).__name__}")

    def _fin(c):
        r, h = ytd.get(str(c)) or {}, content_audit.held_fields(c) if c in ytd else set()
        return {"rev_yoy": yoy.get(c), "eps_ytd": None if "eps" in h else r.get("eps"),
                "gm_ytd": None if "gross" in h else fin_history.ratio(r.get("gross"), r.get("revenue"), 1) if r else None}

    def _q(arr):                          # 12/27 位置圖：最低、25%、中位、75%、95%、最高（線性內插）；不到 5 檔不給
        a = sorted(arr)
        if len(a) < 5:
            return None
        def at(p):
            i = p * (len(a) - 1)
            k = int(i)
            return round(a[k] + (a[min(k + 1, len(a) - 1)] - a[k]) * (i - k), 2)
        return [at(p) for p in (0, .25, .5, .75, .95, 1)]
    return {"sector": sec, "n": len(same), "avg_change_pct": round(sum(chg) / len(chg), 2) if chg else None,
                    "rank_by_change": rank, "n_change": len(chg), "n_ranked": n_ranked,
                    "quote_date": _pk[0] if _pk else None, "phase": _pk[1] if _pk else None,
                    "excluded": len(same) - len(cur),
                    "self_pe": self_pe, "self_yield": self_yield,
                    "rank_by_pe": _rk(pes, self_pe), "rank_by_yield": _rk(yds, self_yield),
                    "median_pe": round(_stats.median(pes), 2) if pes else None,
                    "median_yield": round(_stats.median(yds), 2) if yds else None,
                    "pe_q": _q(pes), "yield_q": _q(yds),
                    "rev_period": f"{int(rev_p[:-2]) + 1911}-{rev_p[-2:]}" if rev_p and rev_p.isdigit() else None, "ytd_period": ytd_p,
                    "rank_by_yoy": _rk(sorted(yoy.values(), reverse=True), yoy.get(str(code))),
                    "median_yoy": round(_stats.median(yoy.values()), 1) if len(yoy) >= 3 else None,
                    "rows": [{"code": x.get("code"), "name": x.get("name"), "market": x.get("market"),
                              # 行情時間不同的列不顯示價格（避免把別的時點價格放進同一欄）
                              "close": x.get("close") if (_pk and (x.get("quote_date"), quote_phase(x)) == _pk and _trd(x)) else None,
                              "change_pct": x.get("change_pct") if (_pk and (x.get("quote_date"), quote_phase(x)) == _pk) else None,
                              "value_yi": (round(_rk_value(x)[0] / 1e8, 2)
                                           if x.get("volume_lots") is not None and not x.get("volume_unknown") and _trd(x) and (_pk and (x.get("quote_date"), quote_phase(x)) == _pk) else None),
                              "pe": _pev(x.get("code")),
                              "yield_pct": _yd(x.get("code")), "yield_anomaly": (_yd(x.get("code")) or 0) > YIELD_ANOMALY_PCT,
                              "pb": _pbv(x.get("code")), "self": x.get("code") == code, **_fin(x.get("code")),
                              "backup": bool(x.get("live_source")), "backup_src": _BK_SRC.get(x.get("live_source")),
                              "other_time": not _pk or (x.get("quote_date"), quote_phase(x)) != _pk}
                             for x in top]}


def _inst_flow_mark_partial(days):
    """2026-12-03（會員頁查證）：某交易日只存到部分個股時（例如官方全市場檔尚未寫入、只有零星個股先寫進來），
    把那幾檔加總當成「全市場」會與官方金額口徑嚴重矛盾（實例：外資 −656 張 vs 官方外資買超 +343.8 億）。
    規則：以近 10 個交易日個股數的中位數為基準，當日個股數 < 90% 者標記 partial，四個數值改為 None
    （畫面顯示「—」、n 日合計自動不計），保留 n 供說明。不推估、不補值。"""
    try:
        ns = sorted(int(d.get("n") or 0) for d in days[:11] if int(d.get("n") or 0) > 0)
        if len(ns) < 3:
            return days
        med = ns[len(ns) // 2]
        out = []
        for d in days:
            n = int(d.get("n") or 0)
            if n < 0.9 * med:
                d = dict(d, foreign=None, trust=None, dealer=None, total=None, partial=True, n_expected=med)
            out.append(d)
        return out
    except Exception:
        return days


def _inst_window_sum(seq, n, k):
    """研究頁法人 n 日合計（seq 由新到舊）：須滿 n 筆、每筆有值，且在交易日曆上連續（與 sec_chips 相同規則）。"""
    w = seq[:n]
    if len(w) < n or any(x.get(k) is None for x in w):
        return None
    try:
        from finmind_data import _chips_window_complete
        if not _chips_window_complete([str(x.get("date"))[:10] for x in reversed(w)]):
            return None
    except Exception:
        return None
    return sum(x[k] for x in w)


def _inst_streak(seq, k):
    """連買／連賣天數（seq 由新到舊）。缺值或 0 就停；兩筆之間在交易日曆上不連續也停（中間缺的那天不知道買還是賣）。
    Codex #285 第 3 輪、獨立審查 #294：原本缺值當 0、也不檢查交易日連續。只影響研究頁顯示。"""
    from datetime import datetime as _dt, timedelta as _td
    try:
        import freshness as _fr
        from finmind_data import _tday
    except Exception:
        _fr = None
    n, sg, prev = 0, 0, None
    for x in seq:
        v = x.get(k)
        if v is None or v == 0 or (sg and (v > 0) != (sg > 0)):
            break
        d = str(x.get("date") or "")[:10]
        if prev is not None:
            try:
                want = _dt.strptime(prev, "%Y-%m-%d") - _td(days=1)
                for _ in range(15):                       # 往前找上一個交易日
                    if _fr is None or _tday(want):
                        break
                    want -= _td(days=1)
                if _fr is None or want.strftime("%Y-%m-%d") != d:
                    break
            except Exception:
                break
        sg = sg or (1 if v > 0 else -1)
        n += 1
        prev = d
    return n * sg


# 12/06：個股研究頁各區塊讀取失敗的中文名稱（failed_blocks 用；前端列出「哪幾塊讀取失敗」，不把失敗顯示成 0）
_INSTR_BLOCK_LABEL = {
    "info": "基本資料", "quote": "即時報價", "ohlcv": "日線行情", "fundamentals": "基本面",
    "profitability_quality": "獲利品質", "valuation": "估值", "monthly_revenue": "月營收", "revenue_status": "營收公布狀態",
    "fundamental_profile": "基本面評分", "inst": "三大法人", "peers": "同業比較", "margin": "融資融券",
    "material_news": "重大訊息", "announcements": "公告", "ex_dividend": "除權息", "company_profile": "公司概況",
    "foreign_holding": "外資持股", "dispersion": "股權分散", "board_holding": "董監持股", "efficiency_days": "經營效率",
    "analyst_consensus": "分析師共識", "news_items": "個股新聞", "fin_series": "財務指標走勢",
    "indicator_reading": "技術指標解讀", "active_signal": "目前訊號", "signal_history": "歷史訊號",
    "data_sources": "資料來源說明", "vol_official": "官方成交量", "trading_days": "交易日曆", "flags": "交易旗標",
}
_INSTR_NEUTRAL_ERR = "暫時無法取得，請稍後再試"


def _instrument_errors(out: dict, owner: bool) -> None:
    """把 /api/instruments 各區塊的讀取失敗整理成明確欄位（就地修改）：
    - 每個失敗區塊都有 <區塊>_error；站主看得到原始錯誤（截短），會員只看中性提示，不含內部細節。
    - 巢狀的錯誤（flags.errors／flags.short_error、各區塊的 .error）一併整理成頂層 <區塊>_error；
      會員拿到的是複本（這些 dict／list 可能是模組快取裡的同一個物件，不能就地改）。
    - failed_blocks：[{block, label[, detail（只給站主）]}]，前端據此標「讀取失敗」，不把缺的值當 0。"""
    fl = out.get("flags")
    if isinstance(fl, dict):
        _fe = [str(x) for x in (fl.get("errors") or [])]
        if fl.get("short_error"):
            _fe.append(f"short: {fl.get('short_error')}")
        if fl.get("error"):
            _fe.append(str(fl.get("error")))
        if _fe:
            out.setdefault("flags_error", "; ".join(_fe))
            if not owner:
                fl = dict(fl, errors=[], partial=True)
                if "short_error" in fl:
                    fl["short_error"] = _INSTR_NEUTRAL_ERR
                if fl.get("error"):
                    fl["error"] = _INSTR_NEUTRAL_ERR
                out["flags"] = fl
    for blk in ("revenue_status", "fundamental_profile", "announcements"):
        v = out.get(blk)
        if isinstance(v, dict) and v.get("error"):
            out.setdefault(blk + "_error", str(v.get("error")))
            if not owner:
                out[blk] = dict(v, error=_INSTR_NEUTRAL_ERR)
    errs = []
    for k in list(out.keys()):
        if not k.endswith("_error"):
            continue
        blk = k[:-len("_error")]
        raw = str(out.get(k) or "讀取失敗")[:300]
        out[k] = raw if owner else _INSTR_NEUTRAL_ERR
        e = {"block": blk, "label": _INSTR_BLOCK_LABEL.get(blk, blk)}
        if owner:
            e["detail"] = raw
        errs.append(e)
    out["failed_blocks"] = errs


@app.route("/api/scan/force", methods=["POST"])
@owner_action("force_scan")
def api_force_scan():
    # ★ 修正：2026-09-03——scanner.run_daily_scan() 現在有掃描鎖，重複觸發時
    # 會直接跳過而不是疊加執行；這裡先檢查狀態，讓使用者連點按鈕時看到清楚的
    # 「掃描進行中」訊息，而不是誤以為又開始了一次新的掃描。
    try:
        from scanner import scanner
        if scanner.is_scanning:
            return jsonify({"status": "already_scanning"})
    except Exception:
        pass
    # 手動「立即掃描」：force=True，即使今天休市（颱風假/國定假日）也照常掃描——
    # 這是「放假但掃描抓資料能力要繼續存在」的入口。
    threading.Thread(target=lambda: job_daily_scan(force=True), daemon=True).start()
    return jsonify({"status": "scanning_started"})

@app.route("/api/performance")
def api_performance():
    from state_store import store
    out = store.get_performance_summary()
    for t in out.get("recent_trades") or []:
        t.pop("raw_json", None)      # 同 /api/signals
    if out.get("load_failed") or out.get("equity_curve_basis") == "unavailable":   # 曲線讀不到也不快取（Codex 第 5 輪）
        from flask import g as _g
        _g._pc_key = None     # 讀取失敗的結果不進伺服器快取，下一次請求重新讀資料庫
    return jsonify(out)

# ★ 2026-11-29 機構級審查（後端穩健）：單檔回測／walk-forward 在請求執行緒內跑 CPU 重工，
# 唯一 worker 下少量並發即可吃滿 CPU、撞 120s 逾時把整個 worker 殺掉。限制同時最多 2 個
# （前端是「先回測、再按鈕跑 walk-forward」依序呼叫，正常使用不受影響）；額滿回 503 請稍候。
# 例外不再把內部錯誤字串回給用戶端（比照全域錯誤處理器），完整堆疊只記在伺服器端。
import threading as _bt_threading
_SINGLE_BT_SEM = _bt_threading.BoundedSemaphore(2)
_SINGLE_BT_BUSY = {"error": "目前已有回測在執行，請稍候 10～30 秒再試"}


def _bt_ticker(ticker: str) -> str:
    """回測用代號：沒帶後綴時查全市場清單判斷上市（.TW）或上櫃（.TWO）。
    ★ 2026-12-04 SWE 觀察員 #8：原本一律補 .TW，上櫃股（例 6488）送去抓 6488.TW 沒資料、回測失敗。"""
    t = (ticker or "").strip().upper()
    if "." in t:
        return t
    try:
        from stock_universe import get_stock_info_any
        if get_stock_info_any(t + ".TW", include_inactive=True) is None and \
                get_stock_info_any(t + ".TWO", include_inactive=True) is not None:
            return t + ".TWO"
    except Exception:
        pass
    return t + ".TW"


# ═══ 背景回測共用：工作權、run_id、終態判定、結果寫入（2026-12-20 外部工程審查 B01～B06）═══
# · B04：路由先在鎖內取得工作權（_bt_try_claim）、拿到 run_id 後才啟動執行緒；啟動失敗釋放。原本路由只查旗標、
#   背景執行緒開始後才設旗標，連點兩下可能兩次都回 started。
# · B01：每個工作有 run_id；完整結果與完成狀態在同一筆交易寫入（store.set_meta_many）。結果寫不進去＝工作失敗，
#   不顯示完成，並以站主告警通知；上一個成功報告保留，讀取 API 只把它標成「上次成功」。
# · B02：終態分 ok／ok_no_trades／partial／insufficient_data／failed；回測函式回 {"error": ...} 時狀態不是 done。
# · B03：完整股票池來源回空清單時不改跑台灣 50，回報「來源無資料」並記錄請求範圍與實際範圍。
# · B05：進度固定 requested／processed／succeeded／insufficient／failed／skipped，完成時分母不縮小。
# · B06：報表標頭；缺的一律 "unknown"，舊報告讀取時也不以現在的設定回填。
# 回測引擎（backtester.py）若提供 coverage／RESULT_SCHEMA 等新欄位就採用，沒有就退回舊行為並標 unknown。
_BT_KINDS = {   # 種類 → (執行中旗標的全域名稱, 進度鍵, 結果鍵)
    "full": ("_full_backtest_running", "full_backtest_progress", "full_backtest_result"),
    "portfolio": ("_portfolio_backtest_running", "portfolio_backtest_progress", "portfolio_backtest_result"),
    "compare": ("_compare_backtest_running", "compare_backtest_progress", "compare_backtest_result"),
    "short_gate_validation": ("_short_gate_validation_running", "short_gate_validation_progress",
                              "short_gate_validation_result"),
    "short_gate_validation_bear": ("_short_gate_validation_bear_running", "short_gate_validation_bear_progress",
                                   "short_gate_validation_bear_result"),
    "partial_exit": ("_partial_exit_bt_running", "partial_exit_bt_progress", "partial_exit_bt_result"),
    "ablation": ("_ablation_bt_running", "ablation_bt_progress", "ablation_bt_result"),
}
_BT_CLAIM_LOCK = threading.Lock()
_BT_ACTIVE = {}          # 種類 → 本程序正在跑的 run_id
_BT_LOCAL_FAIL = {}      # 種類 → 連「失敗狀態」都寫不進資料庫時，留在本程序的終態（讀取 API 以此覆蓋卡住的 running）
_BT_OK_OUTCOMES = ("ok", "ok_no_trades", "partial")
_BT_COUNT_FIELDS = ("requested", "processed", "succeeded", "insufficient", "failed", "skipped")
_BT_HEADER_FIELDS = ("run_id", "code_sha", "config_hash", "data_snapshot_id", "universe_asof", "cost_version",
                     "execution_version", "cut_off", "result_schema")
_BT_ITEMS_CAP = 200      # 進度裡最多列幾檔「沒有成功」的代號與原因（完整股票池可能上千檔）
_TPE_TZ = timezone(timedelta(hours=8))


class _BtSourceEmpty(Exception):
    """股票池來源明確回空清單（B03）：不改跑預設清單。"""


def _bt_event(kind):
    return globals()[_BT_KINDS[kind][0]]


def _bt_try_claim(kind):
    """在鎖內「檢查是否在跑＋標記在跑」，回傳 (是否取得, run_id)。沒取得時 run_id 是正在跑的那一輪。"""
    import uuid as _uuid
    ev = _bt_event(kind)
    with _BT_CLAIM_LOCK:
        if ev.is_set():
            return False, _BT_ACTIVE.get(kind) or "unknown"
        ev.set()
        rid = f"{kind}-{datetime.now(_TPE_TZ).strftime('%Y%m%d-%H%M%S')}-{_uuid.uuid4().hex[:6]}"
        _BT_ACTIVE[kind] = rid
        return True, rid


def _bt_release(kind, run_id=None):
    with _BT_CLAIM_LOCK:
        cur = _BT_ACTIVE.get(kind)
        if run_id is None or cur is None or cur == run_id:
            _BT_ACTIVE.pop(kind, None)
            _bt_event(kind).clear()


def _bt_start(kind, target, args):
    """路由用：先取得工作權再開執行緒，回傳 (是否新啟動, run_id)。執行緒啟動失敗時釋放工作權並拋出。"""
    ok, rid = _bt_try_claim(kind)
    if not ok:
        return False, rid
    try:
        threading.Thread(target=target, args=args, kwargs={"run_id": rid, "claimed": True}, daemon=True).start()
    except Exception:
        _bt_release(kind, rid)
        raise
    return True, rid


def _bt_mod_attr(mod, name):
    try:
        import importlib as _il
        v = getattr(_il.import_module(mod), name, None)
        return str(v) if v not in (None, "") else "unknown"
    except Exception:
        return "unknown"


def _bt_header_start(run_id):
    """工作開始時就確定的標頭欄位（程式版本、策略設定雜湊、成本／成交模型版本、結果格式）。"""
    try:
        import strategy_version as _sv
        cfg = _sv.config_hash()[:12] or "unknown"
    except Exception:
        cfg = "unknown"
    return {"run_id": run_id, "code_sha": (os.environ.get("RENDER_GIT_COMMIT") or "").strip() or "unknown",
            "config_hash": cfg, "data_snapshot_id": "unknown", "universe_asof": "unknown",
            "cost_version": _bt_mod_attr("costs", "COST_VERSION"),
            "execution_version": _bt_mod_attr("execution", "EXECUTION_VERSION"),
            "cut_off": "unknown", "result_schema": _bt_mod_attr("backtester", "RESULT_SCHEMA")}


def _bt_header_of(result):
    """讀取時的標頭：有存就照存的（缺欄補 unknown）；舊報告沒有標頭 → 全部 unknown，不用現在的設定回填。"""
    h = result.get("report_header") if isinstance(result, dict) else None
    h = h if isinstance(h, dict) else {}
    out = {k: (h.get(k) if h.get(k) not in (None, "") else "unknown") for k in _BT_HEADER_FIELDS}
    if out["run_id"] == "unknown" and isinstance(result, dict) and result.get("run_id"):
        out["run_id"] = result["run_id"]
    return out


def _bt_int(v):
    try:
        return None if v is None or isinstance(v, bool) else int(v)
    except Exception:
        return None


class _BtJob:
    """一輪背景回測的狀態：run_id、請求範圍、進度回呼看到的處理數。"""

    def __init__(self, kind, run_id, universe_mode=None, extra=None):
        _flag, self.prog_key, self.res_key = _BT_KINDS[kind]
        self.kind, self.run_id, self.universe_mode = kind, run_id, universe_mode
        self.extra = dict(extra or {})
        self.started_at = datetime.now(timezone.utc).isoformat()
        self.header = _bt_header_start(run_id)
        self.tickers = None           # 實際交給回測函式的清單（None＝由回測函式取預設清單）
        self.seen = {"requested": None, "processed": None, "ticker": ""}

    def base(self):
        d = {"run_id": self.run_id, "kind": self.kind, "started_at": self.started_at}
        if self.universe_mode is not None:
            d["universe_mode"] = self.universe_mode
            d["universe_requested"] = self.universe_mode
        d.update(self.extra)
        return d

    def resolve_universe(self):
        """完整股票池才在這裡展開；tw50 傳 None 讓回測函式取歷史成分股。來源回空清單不改跑台灣 50（B03）。"""
        if self.universe_mode != "full":
            return None
        from stock_universe import build_universe
        uni = build_universe()
        self.header["universe_asof"] = datetime.now(_TPE_TZ).strftime("%Y-%m-%d %H:%M")
        self.tickers = [s["ticker"] for s in (uni or []) if isinstance(s, dict) and s.get("ticker")]
        if not self.tickers:
            raise _BtSourceEmpty("來源無資料：完整即時掃描池（build_universe）回傳 0 檔，本次未執行，也未改跑台灣 50")
        return self.tickers

    def running(self, done, total, ticker, **more):
        from state_store import store
        self.seen.update(requested=total, processed=done, ticker=ticker)
        d = dict(self.base(), status="running", done=done, total=total, ticker=ticker,
                 requested=total, processed=done, succeeded=None, insufficient=None, failed=None, skipped=None)
        d.update(more)
        store.set_meta(self.prog_key, d)

    def cb(self, done, total, ticker):
        self.running(done, total, ticker)


def _bt_coverage(job, result, succeeded):
    """完成時的分母與分類。回測引擎有 coverage 就照用；沒有就用請求清單／進度回呼推得到的部分，推不到的標 None。"""
    c = result.get("coverage") if isinstance(result, dict) else None
    if isinstance(c, dict):
        out = {k: _bt_int(c.get(k)) for k in _BT_COUNT_FIELDS}
        items = [{"ticker": x.get("ticker"), "status": x.get("status"), "reason": x.get("reason") or ""}
                 for x in (c.get("items") or []) if isinstance(x, dict) and x.get("status") not in ("ok", "succeeded", "no_signal")]   # 無成交＝有效樣本，不列為未成功
        source = "engine"
    else:
        req = len(job.tickers) if job.tickers is not None else _bt_int(job.seen.get("requested"))
        if req is None and isinstance(result, dict):
            ur = result.get("universe_requested")
            req = _bt_int(ur) if not isinstance(ur, (list, tuple)) else len(ur)
        proc = _bt_int(job.seen.get("processed"))
        if job.tickers is not None and not job.tickers:
            proc = 0
        out = {"requested": req, "processed": proc, "succeeded": succeeded,
               "insufficient": None, "failed": None, "skipped": None}
        items = []
        nd = result.get("universe_no_data") if isinstance(result, dict) else None
        if isinstance(nd, (list, tuple)):
            items = [{"ticker": t, "status": "unclassified",
                      "reason": "沒有日線、日線不足或載入失敗（回測引擎未細分原因）"} for t in nd]
        source = "app_fallback"
    if out["requested"] is not None and out["processed"] is not None and out["processed"] > out["requested"]:
        out["requested"] = out["processed"]
    known = [out[k] for k in ("succeeded", "insufficient", "failed", "skipped")]
    if out["requested"] is not None and all(v is not None for v in known):
        out["unclassified"] = max(0, out["requested"] - sum(known))
    elif out["requested"] is not None and out["succeeded"] is not None:
        out["unclassified"] = max(0, out["requested"] - out["succeeded"]
                                  - sum(v for v in known[1:] if v is not None))
    else:
        out["unclassified"] = None
    out["items_total"] = len(items)
    out["items"] = items[:_BT_ITEMS_CAP]
    out["coverage_source"] = source
    return out


def _bt_outcome(result, cov, n_trades):
    """回傳 (終態, 錯誤說明)。終態：ok／ok_no_trades／partial／insufficient_data／failed。"""
    if not isinstance(result, dict):
        return "failed", "回測函式回傳格式不正確"
    if "error" in result:
        e = str(result.get("error") or "未知錯誤")
        if e.startswith("來源無資料") or "資料不足" in e or "數據不足" in e:
            return "insufficient_data", e
        return "failed", e
    if cov.get("succeeded") == 0:
        if (cov.get("failed") or 0) > 0 and not (cov.get("insufficient") or 0):
            return "failed", "沒有任何標的完成回測（全部失敗）"
        return "insufficient_data", "沒有任何標的完成回測（有效 0 檔）"
    if any((cov.get(k) or 0) > 0 for k in ("insufficient", "failed", "unclassified")):
        return "partial", None
    if n_trades == 0:
        return "ok_no_trades", None
    return "ok", None


def _bt_snapshot_diff(prev, res):
    """和上一份成功報告比對輸入資料：股票池範圍相同才由呼叫端拿來比。回傳 None＝沒有可比的上一份。"""
    a, b = (prev or {}).get("data_snapshot_items"), (res or {}).get("data_snapshot_items")
    if not (isinstance(a, dict) and isinstance(b, dict) and a and b):
        return None
    ph, rh = prev.get("report_header") or {}, res.get("report_header") or {}
    changed = sorted(k for k in a.keys() & b.keys() if a[k] != b[k])
    return {"prev_run_id": prev.get("run_id"), "same_data": prev.get("data_snapshot_id") == res.get("data_snapshot_id"),
            "same_code": ph.get("code_sha") == rh.get("code_sha"), "same_config": ph.get("config_hash") == rh.get("config_hash"),
            "prev_cut_off": ph.get("cut_off"), "cut_off": rh.get("cut_off"), "n_changed": len(changed), "changed": changed[:10], "n_added": len(b.keys() - a.keys()), "n_removed": len(a.keys() - b.keys())}


def _bt_finish(job, result, succeeded=None, n_trades=None):
    """寫入終態。成功類（ok／ok_no_trades／partial）結果與進度同一筆交易寫入；失敗類只寫進度、不覆蓋上一個成功報告。"""
    from state_store import store
    cov = _bt_coverage(job, result, succeeded)
    outcome, err = _bt_outcome(result, cov, n_trades)
    req, proc = cov.get("requested"), cov.get("processed")
    prog = dict(job.base(), status="done" if outcome in _BT_OK_OUTCOMES else "error", outcome=outcome,
                done=proc if proc is not None else 0, total=req if req is not None else 0, ticker="",
                finished_at=datetime.now(timezone.utc).isoformat(), **cov)
    if job.tickers is not None:
        prog["universe_actual_count"] = len(job.tickers)
    if err:
        prog["error"] = err
    if outcome in _BT_OK_OUTCOMES:
        hdr = dict(job.header)
        hdr["data_snapshot_id"] = str(result.get("data_snapshot_id") or "unknown")
        if result.get("universe_asof"):
            hdr["universe_asof"] = str(result["universe_asof"])
        cut = result.get("cut_off")
        if not cut and isinstance(result.get("dates"), list) and result["dates"]:
            cut = result["dates"][-1]
        hdr["cut_off"] = str(cut) if cut else "unknown"
        for k in ("result_schema", "cost_version", "execution_version"):
            if result.get(k):
                hdr[k] = str(result[k])
        res = dict(result, run_id=job.run_id, report_header=hdr, outcome=outcome,
                   coverage_summary={k: cov.get(k) for k in _BT_COUNT_FIELDS + ("unclassified",)})
        if job.universe_mode is not None:
            res["universe_requested"] = res.get("universe_requested", job.universe_mode)
            res["universe_requested_mode"] = job.universe_mode
        if job.tickers is not None:
            res["universe_actual_count"] = len(job.tickers)
        try:
            _prev = store.get_meta(job.res_key, None)
            if isinstance(_prev, dict) and _prev.get("universe_requested_mode") == res.get("universe_requested_mode"):
                res["snapshot_diff"] = _bt_snapshot_diff(_prev, res)
        except Exception as e:
            logger.warning(f"_bt_finish 資料快照比對失敗（不影響結果）：{type(e).__name__}")
        if store.set_meta_many({job.res_key: res, job.prog_key: prog}):
            return outcome
        prog = dict(prog, status="error", outcome="failed", write_failed=True,
                    error="結果寫入資料庫失敗，本次回測未保存（上一個成功報告仍保留，可重新執行）")
        why = "回測已算完，但結果寫入資料庫失敗"
    else:
        why = None
    if not store.set_meta(job.prog_key, prog):
        _BT_LOCAL_FAIL[job.kind] = dict(prog, status="error", outcome=prog.get("outcome", "failed"),
                                        write_failed=True, local_only=True)
        why = (why + "，連失敗狀態也寫不進去") if why else "回測結束，但狀態寫入資料庫失敗"
    if why:
        try:
            _alert_once(f"btjob_write:{job.kind}",
                        f"⚠️ 背景回測（{job.kind}）{why}。\nrun_id：{job.run_id}\n畫面不會顯示為完成，上一個成功報告仍保留；"
                        f"請確認資料庫狀態後重新執行。", "error", ttl_sec=1800, private=True)
        except Exception as e:
            logger.warning(f"_bt_finish 告警失敗：{e}")
    return prog.get("outcome")


def _bt_execute(job, compute, succeeded_of=None, trades_of=None):
    """執行一輪：compute(job) 回傳回測結果；例外視為 failed。結束一定釋放工作權。"""
    from state_store import store
    try:
        try:
            store.set_meta(job.prog_key, dict(job.base(), status="running", done=0, total=0, ticker="",
                                              requested=None, processed=0, succeeded=None, insufficient=None,
                                              failed=None, skipped=None))
            result = compute(job)
        except _BtSourceEmpty as e:
            result = {"error": str(e)}
        except Exception as e:
            logger.error(f"背景回測 {job.kind}（{job.run_id}）失敗：{e}", exc_info=True)
            result = {"error": f"運算失敗：{type(e).__name__}：{str(e)[:200]}"}
        ok = isinstance(result, dict) and "error" not in result
        succ = None
        if ok and succeeded_of:
            succ = _bt_int(succeeded_of(result))
        elif not ok:
            succ = 0
        trades = _bt_int(trades_of(result)) if (ok and trades_of) else None
        try:
            return _bt_finish(job, result, succ, trades)
        except Exception as e:
            logger.error(f"背景回測 {job.kind} 收尾失敗：{e}", exc_info=True)
            _BT_LOCAL_FAIL[job.kind] = dict(job.base(), status="error", outcome="failed", local_only=True,
                                            error=f"收尾失敗：{type(e).__name__}")
            try:
                _alert_once(f"btjob_write:{job.kind}", f"⚠️ 背景回測（{job.kind}）收尾失敗：{type(e).__name__}。"
                            f"\nrun_id：{job.run_id}", "error", ttl_sec=1800, private=True)
            except Exception:
                pass
            return "failed"
    finally:
        _bt_release(job.kind, job.run_id)


def _bt_read(kind):
    """讀取 API 共用：只有進度是 done 且與結果的 run_id 一致時，才把結果當成「本輪完成」回傳；
    其餘情況結果只放在 last_success（上一個成功報告），畫面標「上次成功」。"""
    from state_store import store
    _flag, pk, rk = _BT_KINDS[kind]
    progress = store.get_meta(pk, None)
    result = store.get_meta(rk, None)
    lf = _BT_LOCAL_FAIL.get(kind)
    if lf and (not isinstance(progress, dict) or progress.get("run_id") == lf.get("run_id")):
        progress = lf                       # 資料庫裡還卡在這一輪的 running：以本程序記住的失敗終態為準
    if not isinstance(progress, dict):
        progress = {"status": "never_run"}
    cur = last = None
    if isinstance(result, dict) and "error" not in result:      # 舊版曾把錯誤結果存進結果鍵：不當成成功報告
        res = dict(result, run_id=result.get("run_id") or "unknown", report_header=_bt_header_of(result))
        if progress.get("status") == "done" and progress.get("run_id") and result.get("run_id") \
                and progress["run_id"] == result["run_id"]:
            cur = res
        else:
            last = res
    st = progress.get("status")
    if cur is not None:
        state = "done"
    elif st == "running":
        state = "running"
    elif st == "done":
        state = "unverified"                # 進度說完成，但與結果對不上（或舊版存檔沒有 run_id）
    elif st in ("error", "failed"):
        state = "failed"
    elif st == "never_run" and last is None:
        state = "never_run"
    else:
        state = "unknown"
    return {"progress": progress, "result": cur, "last_success": last, "state": state}


# ★ 新增：2026-09-19——使用者要求對整套策略（含做多/做空兩個方向）做「非常
# 詳細的檢測並測驗」，不能只靠邏輯推演回答「可不可行」，需要真的拿歷史資料跑
# 一次回測。backtester.run_full_backtest_tw() 原本就有、但從沒接過路由，直接
# 同步呼叫的話（TW50共50檔，每檔序列fetch+計算+1秒間隔）跑完可能要好幾分鐘，
# 會超過 gunicorn 120秒逾時被砍斷。這裡比照 job_daily_scan 的背景執行緒模式：
# /run 立刻回傳、實際工作丟到背景執行緒跑，進度跟最終結果都寫進 state_store
# 的 meta（get_meta/set_meta 本來就有，last_scan_at 也是這樣做持久化的），
# /result 隨時可以查目前進度或拿到已完成的結果，不用整個request卡住等。
_full_backtest_running = threading.Event()

# ★ 修正：2026-09-29（跨AI覆核，ChatGPT指出「回測股票池 vs 即時掃描池不一致」，
# 經驗證確實屬實）——原本這裡永遠只回測寫死的TW50這50檔，但scanner.py即時
# 掃描的是全市場1000+檔，回測數字跟即時系統實際在做的事情根本不是同一件事。
# 現在加一個 universe 參數：預設仍是 "tw50"（維持原本速度快、適合快速迭代
# 驗證單一因子改動的用途，不改變既有呼叫端行為），但可以傳 universe=full
# 改成回測 stock_universe.build_universe() 回傳的「今天」完整即時掃描池
# （1000+檔），跟即時系統用同一份股票池，解決「兩邊池子不一樣」這個問題。
# 誠實的限制：build_universe()用的是「現在」的股票清單套用到過去的回測期間，
# 過去曾經下市/被剔除的股票依然不會出現在裡面（存活者偏差本身沒有完全解決，
# 需要歷史每日真實成分股清單這種目前系統沒有的資料源才能徹底解決），這裡回
# 傳的 result 會明確標註 universe_mode 跟這個限制，不能讓使用者誤以為
# universe=full 就是「完全沒有偏差」的回測。
def _run_full_backtest_bg(min_score, universe_mode="tw50", run_id=None, claimed=False):
    if not claimed:
        ok, run_id = _bt_try_claim("full")
        if not ok:
            return
    job = _BtJob("full", run_id, universe_mode=universe_mode)

    def _compute(job):
        from backtester import run_full_backtest_tw
        tickers = job.resolve_universe()   # tw50 → None（run_full_backtest_tw 內部取歷史成分股）；full 回空清單直接報「來源無資料」
        result = run_full_backtest_tw(tickers=tickers, min_score=min_score, progress_cb=job.cb)
        if isinstance(result, dict) and "error" not in result:
            result["universe_mode"] = universe_mode
            result["universe_note"] = ("回測範圍：今天的完整即時掃描池（約" + str(len(tickers or [])) + "檔，跟scanner.py即時系統同一份股票池）。"
                                        "但仍套用「現在」的清單到過去日期，曾經下市/被剔除的股票不會出現，存活者偏差未完全消除。"
                                        if universe_mode == "full" else
                                        "回測範圍：台灣50成分股（優先用各日期當時的歷史成分股，載入失敗才退回靜態清單；實際檔數以結果為準），跟即時系統實際掃描的1000+檔股票池不是同一份，僅供快速驗證策略邏輯用，不代表即時系統的真實績效分佈。")
        return result
    outcome = _bt_execute(job, _compute, succeeded_of=lambda r: r.get("total"), trades_of=lambda r: r.get("n_trades_total"))
    logger.info(f"[BT] 批量回測結束（universe={universe_mode}，run_id={run_id}）：{outcome}")


# ★ 新增：2026-11-04——組合級回測（單一共享帳戶、同時持倉上限、未平倉風險上限、逐日）。
# 沿用 full_backtest 的背景執行緒＋state_store meta 輪詢模式（跑完整股票池×逐日，必定超過
# gunicorn 逾時，不能同步做）。
_portfolio_backtest_running = threading.Event()

def _run_portfolio_backtest_bg(min_score, universe_mode="tw50", run_id=None, claimed=False):
    if not claimed:
        ok, run_id = _bt_try_claim("portfolio")
        if not ok:
            return
    job = _BtJob("portfolio", run_id, universe_mode=universe_mode)

    def _compute(job):
        from backtester import portfolio_backtest_tw
        tickers = job.resolve_universe()
        result = portfolio_backtest_tw(tickers=tickers, min_score=min_score, progress_cb=job.cb)
        if isinstance(result, dict) and "error" not in result:
            result["universe_mode"] = universe_mode
        return result
    outcome = _bt_execute(job, _compute, succeeded_of=lambda r: r.get("n_tickers"), trades_of=lambda r: r.get("n_trades"))
    logger.info(f"[PortBT] 組合級回測結束（universe={universe_mode}，run_id={run_id}）：{outcome}")


# ★ 新增：2026-09-24——使用者要求「用這次新增的東西（K線快取／總經加權／基本面
# 硬性過濾）做詳細回測，跟過去策略比較勝率有沒有提升」。沿用上面 full_backtest
# 的背景執行緒＋state_store meta 輪詢模式（同樣道理：這次要跑兩輪TW50回測，
# 時間是full_backtest的兩倍，一定會超過gunicorn逾時，不能同步做）。
_compare_backtest_running = threading.Event()

def _run_compare_backtest_bg(min_score, run_id=None, claimed=False):
    if not claimed:
        ok, run_id = _bt_try_claim("compare")
        if not ok:
            return
    job = _BtJob("compare", run_id)

    def _compute(job):
        from backtester import run_comparison_backtest_tw
        result = run_comparison_backtest_tw(min_score=min_score, progress_cb=job.cb)
        c = (result.get("comparison") or {}) if isinstance(result, dict) else {}
        logger.info(f"[BT] 策略比較回測完成：勝率 {c.get('win_rate_before')}% → {c.get('win_rate_after')}%")
        return result
    _bt_execute(job, _compute)


def _research_bt_offline():
    """2026-11-14（使用者同意第一批清理）：研究用全量回測（新舊對照、放空關卡驗證、分批出場、
    因子消融）會在網站 512MB 的程序裡跑 TW50 全量回測，有撐爆記憶體的風險，功能也與離線的
    research/champion_replay.py 重疊。預設停用、改在研究環境離線跑；已存的結果仍可用 result 端點讀取。
    確有需要可暫設環境變數 RESEARCH_BACKTEST_ONLINE=1 開啟。"""
    if os.environ.get("RESEARCH_BACKTEST_ONLINE", "").strip() == "1":
        return None
    return jsonify({"status": "disabled",
                    "note": "研究用全量回測已改為離線執行（research/），避免佔用網站記憶體；已存結果仍可讀取"}), 410


# ★ 新增：2026-09-28——item 3（walk-forward/OOS 驗證放空分層閘門，ChatGPT/
# Perplexity 都建議先驗證新閘門有沒有效，再動 alpha_score）。沿用 compare_backtest
# 同一套背景執行緒＋state_store meta 輪詢模式（同樣要跑兩輪TW50回測，一定會
# 超過 gunicorn 逾時）。
_short_gate_validation_running = threading.Event()

def _run_short_gate_validation_bg(min_score, run_id=None, claimed=False):
    if not claimed:
        ok, run_id = _bt_try_claim("short_gate_validation")
        if not ok:
            return
    job = _BtJob("short_gate_validation", run_id)

    def _compute(job):
        from backtester import run_short_gate_validation_tw
        result = run_short_gate_validation_tw(min_score=min_score, progress_cb=job.cb)
        c = result.get("comparison", {}) if isinstance(result, dict) else {}
        logger.info(f"[BT] 放空分層閘門驗證完成：放空筆數 {c.get('sell_n_trades_before',0)} → {c.get('sell_n_trades_after',0)}，"
                    f"勝率 {c.get('sell_win_rate_before',0)}% → {c.get('sell_win_rate_after',0)}%")
        return result
    _bt_execute(job, _compute)


# ★ 新增：2026-09-29——item：涵蓋真實空頭期間。上面 short_gate_validation 的
# 樣本被 production fetch_ohlcv() 綁死在近1年（幾乎全程bullish regime），
# ChatGPT/Perplexity都指出「放空筆數0」這個結果沒辦法區分「閘門真的有效」
# 還是「近1年根本沒出現過空頭條件」。這裡用 backtester.run_short_gate_
# validation_tw_period()（抓長期歷史、只截到指定期間）跑2022年台股真實空頭，
# 同一套背景執行緒＋state_store meta輪詢模式（50檔×長期歷史抓取+雙輪回測，
# 一定超過 gunicorn 逾時）。
_short_gate_validation_bear_running = threading.Event()

def _run_short_gate_validation_bear_bg(min_score, period_start, period_end, run_id=None, claimed=False):
    if not claimed:
        ok, run_id = _bt_try_claim("short_gate_validation_bear")
        if not ok:
            return
    job = _BtJob("short_gate_validation_bear", run_id, extra={"period_start": period_start, "period_end": period_end})

    def _compute(job):
        from backtester import run_short_gate_validation_tw_period
        result = run_short_gate_validation_tw_period(min_score=min_score, period_start=period_start,
                                                     period_end=period_end, progress_cb=job.cb)
        c = result.get("comparison", {}) if isinstance(result, dict) else {}
        logger.info(f"[BT] 空頭期間({period_start}~{period_end})放空分層閘門驗證完成：放空筆數 "
                    f"{c.get('sell_n_trades_before',0)} → {c.get('sell_n_trades_after',0)}，"
                    f"勝率 {c.get('sell_win_rate_before',0)}% → {c.get('sell_win_rate_after',0)}%")
        return result
    _bt_execute(job, _compute)


# ★ 新增：2026-09-24——使用者看到第一版比較回測（只有TWII一項）差異很小之後，
# 明確要求「用真實資料回測，不要假數據，能補的都補上」。融資餘額、個股月營收
# 這兩項都查證出有真實的官方歷史資料來源可以回填（見 data_fetcher.
# backfill_margin_history() / fundamentals.backfill_monthly_revenue_history()
# 的說明），但這兩個回填都要對 TWSE/MOPS 發出幾百次逐日/逐月請求，一定會超過
# gunicorn 逾時，所以比照 full_backtest / compare_backtest 同一套「背景執行緒
# ＋ state_store meta 輪詢進度」模式，兩個回填包在同一個背景工作裡依序執行
# （先融資、再月營收），一次觸發即可，不用管理兩條獨立的背景執行緒。
_backfill_running = threading.Event()
_backfill_claim = threading.Lock()   # 12/20 系統稽核：「檢查是否在跑＋標記在跑」要一起做，連點兩下才不會同時跑兩份回填


def _backfill_try_claim() -> bool:
    with _backfill_claim:
        if _backfill_running.is_set():
            return False
        _backfill_running.set()
        return True


def _run_backfill_bg(margin_days_back, revenue_months_back, claimed=False):
    if not claimed and not _backfill_try_claim():
        return
    try:
        from state_store import store
    except Exception:
        _backfill_running.clear()       # 取得執行權後的任何失敗都要放掉（12/20 Codex 審查）
        raise
    try:
        from data_fetcher import backfill_margin_history
        from fundamentals import backfill_monthly_revenue_history
        store.set_meta("backfill_progress", {"status": "running", "stage": "margin", "done": 0, "total": 0, "item": ""})
        def _cb_margin(done, total, item):
            store.set_meta("backfill_progress", {"status": "running", "stage": "margin", "done": done, "total": total, "item": item})
        margin_result = backfill_margin_history(days_back=margin_days_back, progress_cb=_cb_margin)
        store.set_meta("backfill_margin_result", margin_result)
        store.set_meta("backfill_progress", {"status": "running", "stage": "monthly_revenue", "done": 0, "total": 0, "item": ""})
        def _cb_rev(done, total, item):
            store.set_meta("backfill_progress", {"status": "running", "stage": "monthly_revenue", "done": done, "total": total, "item": item})
        revenue_result = backfill_monthly_revenue_history(months_back=revenue_months_back, progress_cb=_cb_rev)
        store.set_meta("backfill_revenue_result", revenue_result)
        store.set_meta("backfill_progress", {"status": "done", "stage": "done", "done": 1, "total": 1, "item": ""})
        logger.info(f"[BACKFILL] 完成：融資 {margin_result.get('days_fetched',0)}天、"
                    f"月營收 {revenue_result.get('total_rows_upserted',0)}筆（{revenue_result.get('months_fetched',0)}個月）")
    except Exception as e:
        logger.error(f"_run_backfill_bg: {e}", exc_info=True)
        store.set_meta("backfill_progress", {"status": "error", "error": str(e)})
    finally:
        _backfill_running.clear()

@app.route("/api/backfill/run", methods=["POST"])
@owner_action("backfill_run")
def api_backfill_run():
    margin_days_back = request.args.get("margin_days_back", default=400, type=int)
    revenue_months_back = request.args.get("revenue_months_back", default=15, type=int)
    if not _backfill_try_claim():
        return jsonify({"status": "already_running"})
    try:
        threading.Thread(target=_run_backfill_bg, args=(margin_days_back, revenue_months_back),
                         kwargs={"claimed": True}, daemon=True).start()
    except Exception:
        _backfill_running.clear()
        raise
    return jsonify({"status": "started", "margin_days_back": margin_days_back, "revenue_months_back": revenue_months_back,
                     "note": "依序回填融資餘額歷史(TWSE MI_MARGN)、個股月營收歷史(MOPS)，會需要一段時間"
                             "（融資約幾百次逐日請求、月營收約幾十次逐月請求，中間都有延遲避免對官方站造成負擔），"
                             "用 /api/backfill/result 查進度"})

@app.route("/api/backfill/result")
def api_backfill_result():
    from state_store import store
    return jsonify({
        "progress": store.get_meta("backfill_progress", {"status": "never_run"}),
        "margin_result": store.get_meta("backfill_margin_result", None),
        "revenue_result": store.get_meta("backfill_revenue_result", None),
    })

# ★ 新增：2026-09-26——稽核報告中長期項目「真正的分批出場回測邏輯」。比照
# 上面 full_backtest/compare_backtest/backfill 同一套「背景執行緒＋
# state_store meta 輪詢進度」模式（TW50全市場分批出場回測時間跟一般全市場
# 回測差不多量級，仍會超過gunicorn同步逾時）。
_partial_exit_bt_running = threading.Event()

def _run_partial_exit_bt_bg(min_score, run_id=None, claimed=False):
    if not claimed:
        ok, run_id = _bt_try_claim("partial_exit")
        if not ok:
            return
    job = _BtJob("partial_exit", run_id)

    def _compute(job):
        from backtester import run_full_backtest_tw_partial
        return run_full_backtest_tw_partial(min_score=min_score, progress_cb=job.cb)
    _bt_execute(job, _compute, succeeded_of=lambda r: r.get("total"), trades_of=lambda r: r.get("n_trades_total"))


# ★ 新增：2026-09-26——稽核報告中長期項目「因子/評分消融分析」。同樣比照
# 背景執行緒＋輪詢模式（baseline + 7個因子＝8輪全市場回測，時間約為單次
# full_backtest的8倍）。
_ablation_bt_running = threading.Event()

def _run_ablation_bt_bg(min_score, run_id=None, claimed=False):
    if not claimed:
        ok, run_id = _bt_try_claim("ablation")
        if not ok:
            return
    job = _BtJob("ablation", run_id)

    def _compute(job):
        from backtester import run_factor_ablation_tw

        def _cb(stage_idx, total_stages, detail):   # 因子消融以「輪」計進度（baseline＋7 個因子）
            job.running(stage_idx, total_stages, "", stage=stage_idx, total_stages=total_stages, detail=detail)
        return run_factor_ablation_tw(min_score=min_score, progress_cb=_cb)
    _bt_execute(job, _compute)


# ★ 2026-12-06 SYS-02：背景回測的進度存在 meta，執行中被部署／重啟砍掉時永遠停在「running」，頁面一直顯示執行中、
# 也無從判斷要不要重跑。開機 15 分鐘後（舊實例已關閉）檢查：本程序沒在跑、且進度超過 _ORPHAN_STALE_MIN 分鐘沒更新的，
# 標成失敗並註明「服務重新啟動而中斷」。只改進度狀態，不動已存的結果。
_ORPHAN_STALE_MIN = 10


def _bg_job_events():
    return {
        "full_backtest_progress": _full_backtest_running,
        "portfolio_backtest_progress": _portfolio_backtest_running,
        "compare_backtest_progress": _compare_backtest_running,
        "short_gate_validation_progress": _short_gate_validation_running,
        "short_gate_validation_bear_progress": _short_gate_validation_bear_running,
        "backfill_progress": _backfill_running,
        "partial_exit_bt_progress": _partial_exit_bt_running,
        "ablation_bt_progress": _ablation_bt_running,
    }


def _mark_orphan_backtests(now=None) -> list:
    """回傳被標成失敗的進度鍵。"""
    from state_store import store
    now = now or datetime.now(timezone.utc)
    marked = []
    for key, ev in _bg_job_events().items():
        try:
            if ev.is_set():
                continue                                   # 本程序正在跑
            st, cur, ts = store.read_meta_with_ts(key)          # 值與更新時間同一次讀取
            if st != "ok" or not isinstance(cur, dict) or cur.get("status") != "running":
                continue
            try:
                at = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
                if at.tzinfo is None:
                    at = at.replace(tzinfo=timezone.utc)
            except Exception:
                continue                                   # 讀不到更新時間：不確定，不動
            if (now - at).total_seconds() < _ORPHAN_STALE_MIN * 60:
                continue                                   # 最近還有更新：可能是另一台仍在跑
            new = dict(cur, status="error", orphaned=True, outcome="failed",   # 12/20 B02：與背景回測共用的終態欄位
                       error="服務重新啟動，背景工作在執行中被中斷（未完成），請重新執行")
            if store.update_meta_if_unchanged(key, new, ts):     # 期間被寫成 done／新進度就不覆蓋（Codex R1#11）
                marked.append(key)
        except Exception as e:
            logger.warning(f"_mark_orphan_backtests({key}): {e}")
    if marked:
        logger.warning(f"_mark_orphan_backtests: 已把中斷的背景工作標成失敗：{marked}")
    return marked


# ── Telegram Webhook ──
_TG_WEBHOOK_PATH = "/webhook/telegram"


def _tg_webhook_secret() -> str:
    """Telegram webhook 的驗證憑證（放在 X-Telegram-Bot-Api-Secret-Token 標頭，不放網址）。
    ★ 資安（2026-12-02 Codex 審查 [28]）：原本 webhook 網址是 /webhook/<Bot token>，Render 的「請求日誌」
    會記下完整路徑＝token 明文（應用程式日誌的遮蔽過濾器管不到平台層）。改為固定路徑＋標頭憑證：
    優先用環境變數 TELEGRAM_WEBHOOK_SECRET；未設時由 Bot token 以 HMAC 衍生（不可逆推回 token）。"""
    import hashlib
    import hmac as _hmac
    s = _re.sub(r"[^A-Za-z0-9_-]", "", (os.environ.get("TELEGRAM_WEBHOOK_SECRET") or "").strip())[:128]
    if s:
        return s
    if not TELEGRAM_BOT_TOKEN:
        return ""
    return _hmac.new(TELEGRAM_BOT_TOKEN.encode(), b"taiwan-signal-webhook-v1", hashlib.sha256).hexdigest()[:48]


@app.route(_TG_WEBHOOK_PATH, methods=["POST"])
def telegram_webhook():
    # 2026-10-08 攻擊模擬：沒設 TELEGRAM_BOT_TOKEN 時不能變成開放端點
    sec = _tg_webhook_secret()
    if not sec:
        return jsonify({"error": "not found"}), 404
    if not request_safety.same_text(request.headers.get("X-Telegram-Bot-Api-Secret-Token"), sec):
        return jsonify({"error": "forbidden"}), 403
    try:
        import telegram_bot as _tb
        import tg_commands
        update  = request.get_json()
        msg     = update.get("message", {})
        chat_id = str(msg.get("chat", {}).get("id", ""))
        if _tb.too_old(msg) or _tb.seen_update(update):  # 重啟後補送的舊問題、Telegram 重送的同一則：不處理
            return jsonify({"ok": True})
        try:
            reply = _tb.handle_update(update)
        except Exception:
            _tb.forget_update(update)                    # 1/1：處理時出錯就取消登記，Telegram 重送時會再處理一次
            raise
        if reply and chat_id:
            if _tb._owner_dm(msg):                       # 站主查詢：可以連問兩次；第一次使用或看說明時附上快速按鈕
                t = str(msg.get("text") or "").strip()
                _tb.send_reply(chat_id, reply, tg_commands.keyboard() if t.startswith("/start") or tg_commands.name_of(t) == "help" else None)
            elif _tb.stranger_quota(chat_id):
                _tb.send_message(chat_id, reply)
    except Exception as e:
        logger.error(f"telegram_webhook: {e}")
    return jsonify({"ok": True})

def _webhook_url_ok(url: str) -> bool:
    """★ F-03（2026-11-04）：Webhook 目標網址必須是 HTTPS 且不得指向內部位址（loopback、
    私有網段、link-local、雲端 metadata 169.254.169.254 等），避免被設成內部/惡意端點。
    解析主機名的所有 IP 逐一檢查；無法解析一律拒絕。"""
    try:
        import ipaddress
        import socket
        from urllib.parse import urlparse
        u = urlparse(url or "")
        if u.scheme != "https" or not u.hostname:
            return False
        try:
            infos = socket.getaddrinfo(u.hostname, None)
        except Exception:
            return False
        for info in infos:
            ip = ipaddress.ip_address(info[4][0])
            if (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved
                    or ip.is_multicast or ip.is_unspecified):
                return False
        return True
    except Exception:
        return False


@app.route("/api/webhook/set", methods=["POST"])
@audit_kept("webhook_set")
def set_webhook():
    # ★ 修正：2026-09-03——這個路由原本任何人都能呼叫，可以把機器人的 webhook
    # 重新指向任意網址，等於能劫持所有使用者傳給 bot 的訊息（包含 /start 訂閱、
    # 未來若有付費指令等）。加一層極簡驗證：呼叫者必須在 header 帶出跟
    # TELEGRAM_BOT_TOKEN 相同的值，才允許變更 webhook（機主自己已經知道這組
    # token，一般訪客不會知道）。
    # ★ F-03（2026-11-04）：補上網址白名單式驗證（HTTPS＋非內部位址），並把對外錯誤
    # 改為固定訊息，不再回傳 str(e)（避免內部細節外洩）。
    # ★ F-03（2026-11-04 續）：改用「獨立管理密鑰」WEBHOOK_ADMIN_SECRET，不再把 Bot Token 本身
    # 當成管理憑證（降低 token 外洩面）；未設 WEBHOOK_ADMIN_SECRET 時回退為 Bot Token 以維持相容。
    _secret = (os.environ.get("WEBHOOK_ADMIN_SECRET") or "").strip() or (TELEGRAM_BOT_TOKEN or "")
    auth = request.headers.get("X-Admin-Token", "")
    if not _secret or not request_safety.same_text(auth, _secret):
        return jsonify({"error": "unauthorized"}), 401
    data = request.get_json(silent=True)
    data = data if isinstance(data, dict) else {}
    url = data.get("url")
    url = url.strip() if isinstance(url, str) else ""
    if not url:
        return jsonify({"error": "url 必填"}), 400
    if not _webhook_url_ok(url):
        return jsonify({"error": "網址不合法：僅接受 HTTPS 且非內部位址的網址"}), 400
    # ★ 2026-12-03 資安稽核：只允許指回本站（RENDER_EXTERNAL_URL 或 WEBHOOK_ALLOWED_HOSTS 列出的主機），
    # 避免管理密鑰外洩時，Bot 的所有訊息與 webhook 驗證標頭被轉到別人的網站
    from urllib.parse import urlsplit as _us
    _allowed = {h.strip().lower() for h in (os.environ.get("WEBHOOK_ALLOWED_HOSTS") or "").split(",") if h.strip()}
    _own = (_us(os.environ.get("RENDER_EXTERNAL_URL", "")).hostname or "").lower()
    if _own:
        _allowed.add(_own)
    if _allowed and (_us(url).hostname or "").lower() not in _allowed:
        return jsonify({"error": "網址不合法：只能指向本站"}), 400
    try:
        from telegram_bot import set_webhook as _sw
        return jsonify({"ok": _sw(f"{url.rstrip('/')}{_TG_WEBHOOK_PATH}", secret_token=_tg_webhook_secret())})
    except Exception as e:
        logger.error(f"set_webhook: {e}")
        return jsonify({"error": "設定失敗，請稍後再試"}), 500

@app.route("/api/test/telegram", methods=["POST"])
@owner_action("test_telegram")          # 2026-12-20 資安稽核：補 X-TS（防跨站請求）與後台第二層密碼
def test_telegram():
    # ★ F-02（2026-11-04）：補上站主專屬縱深防禦（原本僅依賴 before_request 的集中登入牆）。
    from telegram_bot import send_alert
    send_alert(f"✅ 系統測試 {SYSTEM['name']} v{SYSTEM['version']} 運行正常", "info")
    return jsonify({"status": "sent"})

@app.route("/health")
def health():
    return jsonify({"status": "ok", "version": SYSTEM["version"], "timestamp": datetime.now(timezone.utc).isoformat()})


# ── 路由分檔（2026-12-05 第 3 階段，行為不變）──────────────────────────────
# 站主管理、學習、回測、診斷端點搬到 routes/ 底下；匯入即以 @_core.app.route 註冊到同一個 Flask app。
# 以 `python app.py` 直接執行時本模組名稱是 __main__，先登記成 "app"，路由模組的 `import app` 才會拿到同一個模組。
sys.modules.setdefault("app", sys.modules[__name__])
import routes.admin as _routes_admin  # noqa: E402  （用私有別名，避免遮蔽根目錄的 learning 等同名模組）
import routes.learning as _routes_learning  # noqa: E402
import routes.backtest as _routes_backtest  # noqa: E402
import routes.diagnostics as _routes_diagnostics  # noqa: E402
# 2026-12-20 全面稽核「拆分大檔」：市場行情、個股研究、公開端點也搬到 routes/（做法同上，行為不變）
import routes.market as _routes_market  # noqa: E402
import routes.research as _routes_research  # noqa: E402
import routes.public as _routes_public  # noqa: E402
import routes.trading as _routes_trading  # noqa: E402  （12/24 交易安全中心 S 階段）
import routes.trading_bridge as _routes_trading_bridge  # noqa: E402  （12/31 券商執行端連線）
import routes.stepup as _routes_stepup  # noqa: E402  （12/27 重大操作兩步驟驗證）
import importlib as _importlib
for _rm in (_routes_admin, _routes_learning, _routes_backtest, _routes_diagnostics,
            _routes_market, _routes_research, _routes_public, _routes_trading, _routes_trading_bridge, _routes_stepup):   # 同名重新匯出，`app.api_xxx` 照舊可用
    if not all(_rn in app.view_functions for _rn in _rm.__all__):
        # importlib.reload(app) 會建立新的 Flask app，但已快取的路由模組不會重跑裝飾器 → 重新載入讓路由掛到新 app 上（Codex 12/05）
        _importlib.reload(_rm)
    for _rn in _rm.__all__:
        globals()[_rn] = getattr(_rm, _rn)
del _rm, _rn

# ── 啟動 ──


def create_app():
    os.makedirs("instance", exist_ok=True)
    try:   # ★ 2026-12-02 P2：本版首頁資產先寫進資料庫，部署交接時另一台也拿得到
        import assets
        assets.persist()
        _pc = threading.Timer(20, assets.precompress)      # 開機工作先跑完再壓（約 3 秒 CPU）
        _pc.daemon = True
        _pc.start()
    except Exception as e:
        logger.warning(f"assets.persist 失敗（不影響服務）: {e}")
    setup_scheduler()
    webhook_url = os.getenv("RENDER_EXTERNAL_URL", "")
    if webhook_url and TELEGRAM_BOT_TOKEN:
        try:
            from telegram_bot import set_webhook
            set_webhook(f"{webhook_url.rstrip('/')}{_TG_WEBHOOK_PATH}", secret_token=_tg_webhook_secret())
            from telegram_bot import register_commands
            threading.Thread(target=register_commands, name="tg-commands", daemon=True).start()      # 不佔開機時間
        except Exception as e: logger.warning(f"Webhook 設定失敗: {e}")
    logger.info(f"✅ {SYSTEM['name']} v{SYSTEM['version']} 啟動")
    return app

app = create_app()

# ── 官方成交量歷史回補（背景、單飛、失敗容忍）──────────────────────
_ov_bf_lock = __import__("threading").Lock()
_ov_bf_tried = {}


def _backfill_official_volume(code, is_otc, months=4):
    """證交所 STOCK_DAY／櫃買 st43 逐月抓個股官方成交量（張）寫入 official_volume。失敗只記 log。"""
    import time as _t, requests as _rq
    from datetime import datetime as _dt, timedelta as _td, timezone as _tz
    from state_store import store as _st
    rows = []
    now = _dt.now(_tz.utc).replace(tzinfo=None) + _td(hours=8)
    y, m = now.year, now.month
    hdr = {"User-Agent": "Mozilla/5.0 (compatible; TaiwanSignal/1.0)"}
    for _ in range(months):
        try:
            if not is_otc:
                r = _rq.get("https://www.twse.com.tw/exchangeReport/STOCK_DAY",
                            params={"response": "json", "date": f"{y}{m:02d}01", "stockNo": code},
                            headers=hdr, timeout=(5, 15))
                for x in (r.json().get("data") or []):
                    yy, mm, dd = x[0].split("/")
                    rows.append((code, f"{int(yy)+1911}-{mm}-{dd}", int(x[1].replace(",", "")) // 1000))
            else:
                # ★ 2026-12-02：櫃買舊端點 st43_result.php 已下線（302 轉 /errors，線上回 HTML），改用新版官網 JSON：
                # /www/zh-tw/afterTrading/tradingStock，欄位「成交張數」（張），日期為民國年。
                r = _rq.get("https://www.tpex.org.tw/www/zh-tw/afterTrading/tradingStock",
                            params={"code": code, "date": f"{y}/{m:02d}/01", "id": "", "response": "json"},
                            headers=hdr, timeout=(5, 15))
                _tb = ((r.json().get("tables") or [{}])[0]) or {}
                _f = [str(x).replace(" ", "") for x in (_tb.get("fields") or [])]
                _iv = _f.index("成交張數") if "成交張數" in _f else 1
                for x in (_tb.get("data") or []):
                    yy, mm, dd = x[0].split("/")
                    rows.append((code, f"{int(yy)+1911}-{mm}-{dd}", int(float(str(x[_iv]).replace(",", "")))))
        except _rq.exceptions.JSONDecodeError:
            # ★ 2026-11-12：回應非 JSON＝端點失效或被擋（線上 5013 每個月份都「Expecting value」）。
            # 剩餘月份打同一端點只會一樣失敗，直接停止並記下實際狀態，避免對官方來源重複請求。
            # 只攔 JSON 解碼錯誤：單筆資料數字格式異常（ValueError）仍沿用下方「記錄後試下個月」。
            logger.warning(f"official volume backfill {code} {y}-{m}: 回應非 JSON（HTTP {r.status_code}，"
                           f"{r.headers.get('Content-Type', '?')}），{'櫃買 tradingStock' if is_otc else '證交所 STOCK_DAY'}"
                           f" 端點疑似失效或被擋，停止本次回補")
            break
        except Exception as e:
            logger.warning(f"official volume backfill {code} {y}-{m}: {e}")
        m -= 1
        if m == 0:
            m = 12; y -= 1
        _t.sleep(0.6)
    if rows:
        try:
            _st.upsert_official_volumes(rows)
            logger.info(f"official volume backfill {code}: {len(rows)} days")
        except Exception as e:
            logger.warning(f"upsert official volume {code}: {e}")


def _kick_backfill(code, ticker, n_have):
    import time as _t, threading as _th
    if n_have >= 60 or _t.time() - _ov_bf_tried.get(code, 0) < 6 * 3600:
        return
    _ov_bf_tried[code] = _t.time()
    def _run():
        if _ov_bf_lock.acquire(blocking=False):
            try:
                _backfill_official_volume(code, ticker.endswith(".TWO"))
            finally:
                _ov_bf_lock.release()
    _th.Thread(target=_run, daemon=True).start()


def _warm_caches():
    """部署／重啟後第一位訪客原本要等約 35 秒（冷快取要同時抓大盤、國際指數、全市場清單）。
    啟動後背景先抓一次，讓使用者打開網頁時已經是暖的。失敗不影響服務。"""
    import time as _t
    _t.sleep(5)
    for name, fn in _WARM_STEPS:
        t0 = _t.time()
        try:
            fn(); logger.info(f"預熱完成：{name}（{_t.time() - t0:.1f}s）")
        except Exception as e:
            logger.warning(f"預熱失敗 {name}: {e}")
        _t.sleep(0.5)            # 依序、間隔抓：不對證交所連發（證交所有頻率限制）
    __import__("host_watch").settle()      # 12/31：預熱好的長駐物件移出垃圾回收的檢查範圍，縮短之後每次停頓


# ★ 2026-12-20 載入效能：重啟後記憶體快取全空，首頁／總覽／市場總覽第一位訪客要等外部來源。開機背景依序預先填好
# 最常用、與身分無關的快取（每一步都是原本端點會呼叫的同一個函式，失敗只記日誌）。
# 不碰 MIS：盤中即時報價由既有排程負責（MIS 有節流與斷路器規則，見 CLAUDE.md），這裡只抓官方日資料。
_WARM_STEPS = (
    ("last_good", lambda: __import__("last_good").restore()),       # 12/31 上次存下的市場資料（只讀資料庫一次）
    ("security_strict", lambda: __import__("security_center").restore()),   # 12/26 重啟後還原未到期的嚴格防護（只讀資料庫一次）
    ("official_holidays", lambda: __import__("data_fetcher")._fetch_official_holiday_set()),   # 幾乎每個端點都會判斷交易日
    ("market_overview", lambda: __import__("data_fetcher").fetch_market_overview()),
    ("universe", lambda: __import__("stock_universe").build_full_universe()),
    ("index_history_14", lambda: __import__("data_fetcher").twse_index_history(14)),      # 總覽／市場總覽加權指數走勢
    ("index_history_2", lambda: __import__("data_fetcher").twse_index_history(2)),        # 未登入首頁（過去月份已在上一步快取）
    ("index_history_1", lambda: __import__("data_fetcher").twse_index_history(1)),
    ("market_stats", lambda: __import__("data_fetcher").twse_market_stats(2)),           # 成交金額／量比
    ("material_news", lambda: __import__("fundamentals").fetch_material_news_risk_map()),  # /api/state 側欄徽章
    ("calendar", lambda: __import__("calendar_events").get_ex_dividend()),
    ("listed_watch", lambda: __import__("calendar_events").get_listed_watch()),
    # 基本面雷達：月營收＋估值（全市場）。冷抓本機實測 40 秒，不預熱的話部署後第一位打開雷達的人要等（12/20）
    ("radar_revenue", lambda: __import__("fundamentals").fetch_monthly_revenue_map()),
    ("radar_valuation", lambda: __import__("fundamentals").fetch_valuation_map_status()),
    ("official_pack", lambda: __import__("official_pack").warm()),       # 會員個股頁的官方資料包（12/27）
    ("macro_official", lambda: __import__("macro_official")._load()),       # 官方總經資料：只從資料庫讀回，不連外
    ("calendar_store", lambda: __import__("calendar_store").warm()),        # 財經日曆：從資料庫讀回並整理好，不連外
    ("etf_official", lambda: __import__("etf_official")._load()),           # ETF 官方淨值、費用、配息：只從資料庫讀回，不連外
    ("tdcc_history", lambda: __import__("company_info").refresh_dispersion_history()),   # 大戶持股每週表：只讀資料庫留存的原始檔
)

# ★ 2026-12-01：測試環境（pytest）不啟動開機背景工作，比照 setup_scheduler()。這些執行緒在 import 後
# 5～90 秒才動作（預熱、法人回補、證交所備用主機測試），會在之後的測試執行中途打出請求，
# 被其他測試 monkeypatch 的 requests.get 計入，造成偶發失敗（12/01 test_finmind_level_denied 即此）。
import sys as _boot_sys
_BOOT_THREADS = "pytest" not in _boot_sys.modules and os.getenv("DISABLE_SCHEDULER") != "1"
try:
    if not _BOOT_THREADS:
        raise RuntimeError("測試環境：略過開機背景工作")
    import threading as _wth
    _wth.Thread(target=_warm_caches, daemon=True).start()
    def _inst_boot():
        import time as _t2
        _t2.sleep(90)
        job_collect_inst()
        accuracy_boot_catchup()
    _wth.Thread(target=_inst_boot, daemon=True).start()

    def _twse_alt_probe_boot():
        # 部署啟動後測一次證交所備用主機 wwwc（見 twse_http.probe）
        import time as _t3
        _t3.sleep(45)
        job_twse_alt_probe()
    _wth.Thread(target=_twse_alt_probe_boot, daemon=True).start()
except Exception:
    pass


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=SYSTEM["web_port"], debug=False)
