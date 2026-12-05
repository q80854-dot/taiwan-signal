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
from config import SYSTEM, TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID, TELEGRAM_FREE_CHANNEL, TELEGRAM_PAID_CHANNEL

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
class _RedactFilter(logging.Filter):
    _pat = _re.compile(r"\d{8,}:[A-Za-z0-9_-]{30,}")
    def filter(self, record):
        try:
            msg = record.getMessage()
            if self._pat.search(msg):
                record.msg = self._pat.sub("<bot-token>", msg)
                record.args = ()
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


def _shared_cache(ttl: float):
    def deco(fn):
        name = fn.__name__

        def _hit(key, now):
            hit = _RESP_CACHE.get(key)
            if hit and now - hit[0] < ttl:
                return Response(hit[1], status=200, mimetype=hit[2], headers=hit[3])
            return None

        @_functools.wraps(fn)
        def wrapper(*a, **kw):
            import time as _t
            # 鍵包含查詢參數（不同市場／排序各自一份）；路徑參數也一併納入
            key = name + "|" + repr(sorted(kw.items())) + "|" + "&".join(
                f"{k}={v}" for k, v in sorted(request.args.items(multi=True)))
            rv = _hit(key, _t.time())
            if rv is not None:
                return rv
            with _RESP_GUARD:
                lk = _RESP_LOCKS.setdefault(key, threading.Lock())
                if len(_RESP_LOCKS) > 512:              # 隨意帶參數的請求不讓鎖表無限長大
                    _RESP_LOCKS.clear(); _RESP_LOCKS[key] = lk
            with lk:
                rv = _hit(key, _t.time())
                if rv is not None:
                    return rv
                rv = app.make_response(fn(*a, **kw))
                if (rv.status_code == 200 and not rv.direct_passthrough and "Set-Cookie" not in rv.headers
                        and not (rv.is_json and isinstance(rv.get_json(silent=True), dict)
                                 and rv.get_json(silent=True).get("ok") is False)):   # 2026-12-04：失敗結果不共用
                    if len(_RESP_CACHE) > 256:
                        # 2026-12-03 資安稽核：原本整張清空——匿名者帶 300 個不同查詢參數就能把站主
                        # /api/learning（重算約 40 秒）等快取一起洗掉。改成先清過期、再清最舊的一半。
                        _now = _t.time()
                        for _k in [k for k, v in list(_RESP_CACHE.items()) if _now - v[0] > 600]:
                            _RESP_CACHE.pop(_k, None)
                        if len(_RESP_CACHE) > 256:
                            for _k, _ in sorted(list(_RESP_CACHE.items()), key=lambda kv: kv[1][0])[:128]:
                                _RESP_CACHE.pop(_k, None)
                    hdr = [(k, v) for k, v in rv.headers.items() if k.lower() not in ("content-length", "content-type", "set-cookie")]
                    _RESP_CACHE[key] = (_t.time(), rv.get_data(), rv.mimetype, hdr)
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
        return super().dumps(_json_clean(obj), **kwargs)


app.json = _SafeJSONProvider(app)

try:
    from apscheduler.schedulers.background import BackgroundScheduler
    from apscheduler.triggers.cron import CronTrigger
    from apscheduler.events import EVENT_JOB_ERROR, EVENT_JOB_MISSED
    import pytz
    TZ_TAIPEI  = pytz.timezone("Asia/Taipei")
    # ★ 2026-12-04（資料新鮮度稽核 B4）：APScheduler 預設 misfire_grace_time 只有 1 秒——執行緒池稍忙，
    # 輪詢／收盤日線／盤中快照等沒個別設定的工作就整場跳過、且不留痕跡。統一給 120 秒寬限並合併積壓；
    # 個別工作有自己設定的（例如 08:20 掃描、盤後報告）仍以個別設定為準。
    scheduler  = BackgroundScheduler(timezone=TZ_TAIPEI,
                                     job_defaults={"misfire_grace_time": 120, "coalesce": True, "max_instances": 1})
    SCHEDULER_OK = True
except ImportError:
    logger.warning("APScheduler 未安裝，排程功能停用")
    SCHEDULER_OK = False

# ── 排程任務 ──
def job_morning_brief():
    # ★ 新增：2026-09-25——同 job_daily_scan 的修正：國定假日當天沒有開盤，
    # 早盤摘要照常推播會誤導使用者以為今天有交易，見 config.py
    # TW_MARKET_HOLIDAYS 的說明。
    from data_fetcher import get_market_session
    if get_market_session().get("session") == "holiday":
        logger.info("⏰ 早盤摘要：今天是國定假日休市，跳過本次推播")
        return
    logger.info("⏰ 早盤摘要")
    try:
        from data_fetcher import fetch_market_overview
        from telegram_bot import send_morning_brief
        send_morning_brief(fetch_market_overview())
    except Exception as e: logger.error(f"job_morning_brief: {e}")

# ★ 新增：2026-10-16——使用者要求每日盤前（08:45 前發佈）／盤後（21:30 後發佈）
# 的詳細市場報告，含美股、原油、匯率、利率等國際數據＋台股盤後，發佈在網頁上。
# 盤前報告排 08:35（早於使用者要求的 08:45），盤後排 21:35（晚於 21:30），國定
# 假日照常產生（國際市場與美股在台股休市日仍有行情，報告仍有價值）。報告內容與
# 發佈邏輯見 reports.py。
# 2026-12-03 使用者：「還有沒有其他方式可以替代…特別是我們盤前跟盤後這個很重要」
# → 準時那一次若所有 AI 都失敗，先照常發佈規則版（數字 100% 來自來源），再重試 AI：
#   盤前 8、16 分鐘後（9:00 開盤前），盤後 20、40 分鐘後；重試成功就換成 AI 版，仍失敗則保留規則版。
#   只在有設定 AI 金鑰時重試，不影響掃描。
# 使用者 12/03：「AI 財報、盤前、盤後的 AI 整理好，到時候可以推播到 TG」
# → 報告一產生就推給站主 Telegram（只送站主本人）；先推規則版、之後 AI 版補上時再推一次「AI 完整版」。
_REPORT_AI_RETRY_MIN = {"premarket": (8, 16), "postmarket": (20, 40)}
_REPORT_LABEL = {"premarket": "盤前", "postmarket": "盤後"}


def _push_report_tg(kind: str, rep) -> bool:
    """把盤前／盤後報告推給站主 Telegram。同一天同一版本（AI／規則）只推一次（跨實例去重）。"""
    try:
        if not rep or not rep.get("narrative"):
            return False
        import html as _h
        import telegram_bot
        from state_store import store
        chat = str(getattr(telegram_bot, "TELEGRAM_CHAT_ID", "") or "")
        if not chat or not getattr(telegram_bot, "TELEGRAM_BOT_TOKEN", ""):
            return False
        src = rep.get("narrative_source")
        if not store.claim_notice(f"report_tg:{kind}:{rep.get('date')}:{src}", 2 * 86400):
            return False
        label = _REPORT_LABEL.get(kind, kind)
        tag = "AI 整理" if src == "ai" else "規則版摘要（AI 暫時無法使用，稍後若有 AI 版會再推一次）"
        head = f"📰 <b>{label}市場報告 {_h.escape(str(rep.get('date') or ''))}</b>\n<i>{_h.escape(tag)}</i>"
        body = _h.escape(str(rep["narrative"]), quote=False)
        tail = "\n\n完整數據：taiwan-signal.onrender.com 每日報告頁"
        # Telegram 單則上限 4096 字；依段落切成多則
        parts, cur = [], head + "\n\n"
        for para in body.split("\n"):
            while len(para) > 3500:
                parts.append(cur); cur = ""
                parts.append(para[:3500]); para = para[3500:]
            if len(cur) + len(para) + 1 > 3500:
                parts.append(cur); cur = ""
            cur += para + "\n"
        parts.append(cur + tail)
        ok = True
        for i, t in enumerate([p for p in parts if p.strip()]):
            ok = telegram_bot.send_message(chat, t) and ok
        logger.info(f"[報告] {kind} {rep.get('date')}（{src}）已推播站主 Telegram：{'成功' if ok else '部分失敗'}")
        return ok
    except Exception as e:
        logger.warning(f"_push_report_tg({kind}): {e}")
        return False


def _schedule_report_ai_retry(kind: str, rep, attempt: int) -> None:
    try:
        import llm
        if not rep or rep.get("narrative_source") != "rule" or not llm.available():
            return
        plan = _REPORT_AI_RETRY_MIN.get(kind, (20, 40))
        if attempt >= len(plan) or not SCHEDULER_OK:
            return
        gap = plan[attempt] - (plan[attempt - 1] if attempt else 0)
        run_at = datetime.now(TZ_TAIPEI) + timedelta(minutes=gap)
        scheduler.add_job(_report_ai_retry, "date", run_date=run_at, args=(kind, rep.get("date"), attempt + 1),
                          id=f"report_ai_retry_{kind}", replace_existing=True, misfire_grace_time=600)
        logger.info(f"[報告] {kind} 目前為規則版，{run_at:%H:%M} 重試 AI（第 {attempt + 1} 次）")
    except Exception as e:
        logger.warning(f"_schedule_report_ai_retry: {e}")


def _report_ai_retry(kind: str, date_str, attempt: int) -> None:
    try:
        import reports
        cur = reports.get_report(kind, date=date_str) if date_str else None
        if not cur or cur.get("narrative_source") != "rule":
            return                                    # 已經是 AI 版（或日期已換），不重做
        if datetime.now(TZ_TAIPEI).strftime("%Y-%m-%d") != date_str:
            return
        rep = reports.build_report(kind)
        logger.info(f"[報告] {kind} AI 重試第 {attempt} 次：{(rep or {}).get('narrative_source')}")
        if (rep or {}).get("narrative_source") == "ai":
            _push_report_tg(kind, rep)
        _schedule_report_ai_retry(kind, rep, attempt)
    except Exception as e:
        logger.warning(f"_report_ai_retry({kind}): {e}")


def job_premarket_report():
    logger.info("⏰ 盤前市場報告")
    try:
        import reports
        rep = reports.build_report("premarket")
        _push_report_tg("premarket", rep)
        _schedule_report_ai_retry("premarket", rep, 0)
    except Exception as e:
        logger.error(f"job_premarket_report: {e}", exc_info=True)
        _job_failed("job_premarket_report", e)

def job_postmarket_report():
    logger.info("⏰ 盤後市場報告")
    try:
        import reports
        rep = reports.build_report("postmarket")
        _push_report_tg("postmarket", rep)
        _schedule_report_ai_retry("postmarket", rep, 0)
    except Exception as e:
        logger.error(f"job_postmarket_report: {e}", exc_info=True)
        _job_failed("job_postmarket_report", e)

def job_report_boot_catchup():
    """部署／重啟後的補發：若今天某份報告的排程時間已過、但 DB 裡還沒有今天這份
    報告，就補產生一次（以日期為 key，重啟多次也只會產生一次，不會重複花 AI 成本）。"""
    try:
        import reports, json as _j
        from state_store import store
        now = datetime.now(TZ_TAIPEI)
        today = now.strftime("%Y-%m-%d")
        mins = now.hour * 60 + now.minute
        plan = [("premarket", 8 * 60 + 35), ("postmarket", 21 * 60 + 35)]
        for kind, sched in plan:
            if mins < sched:
                continue
            raw = store.get_meta(f"report_{kind}_{today}", "")
            if raw:
                continue
            logger.info(f"⏰ 報告補發：{kind}（{today} 排程時間已過但尚無報告）")
            rep = reports.build_report(kind)
            _push_report_tg(kind, rep)
            _schedule_report_ai_retry(kind, rep, 0)
    except Exception as e:
        logger.error(f"job_report_boot_catchup: {e}", exc_info=True)
        _job_failed("job_report_boot_catchup", e)

def job_prune_ohlcv_hourly():
    """2026-11-17：小時 K 只保留 180 天（程式最多讀最近 220 根≈40 個交易日，180 天為 4 倍以上餘裕）。
    日線、週線不清。起因：資料庫 1GB 被 ohlcv_bars 塞滿而停機。"""
    try:
        from state_store import store
        n = store.prune_ohlcv_bars("hourly", 180)
        logger.info(f"job_prune_ohlcv_hourly: 清除 {n} 筆 180 天以前的小時 K")
    except Exception as e:
        logger.warning(f"job_prune_ohlcv_hourly: {e}")


def job_prune_finmind_persist():
    """每週清理 meta 表裡 finmind_data 持久快取（fm:<雜湊>）中 40 天以上沒更新的鍵。
    鍵含查詢起日：短 TTL 每天換新鍵、長 TTL 每月換新鍵，舊鍵只佔資料庫空間、永遠不會再被讀。"""
    try:
        from state_store import store
        n = store.prune_meta_prefix("fm:", 40)
        logger.info(f"job_prune_finmind_persist: 清除 {n} 筆過期的 FinMind 持久快取")
    except Exception as e:
        logger.warning(f"job_prune_finmind_persist: {e}")


def job_rescale_open_once():
    """2026-10-28 使用者要求：把舊規則（單檔 30%）開出的追蹤部位，依新規則（單檔 ≤ 資金÷持倉上限、
    成本合計 ≤ 資金、組合風險 ≤ 6%）縮小股數。只執行一次（meta 旗標），並留下前後對照紀錄與系統通知。"""
    try:
        from state_store import store
        import risk_manager
        key = "rescale_open_2026_10_28"
        if store.get_meta(key):
            return
        rows = store.get_pending_signals()
        plan = risk_manager.plan_rescale(rows)
        done = []
        for p in plan:
            if p["after"] >= 1 and store.resize_signal(p["id"], p["after"], p["risk_twd"], p["risk_pct"], p["position_value"]):
                done.append(p)
        store.set_meta(key, {"at": datetime.now(TZ_TAIPEI).isoformat(timespec="seconds"), "changes": done,
                             "skipped": [p for p in plan if p["after"] < 1]})
        if done:
            msg = "、".join(f"{p['code']} {p['before']:,}→{p['after']:,} 股" for p in done)
            store.add_event("system", "持倉股數已依新部位規則調整", msg)
        logger.info(f"job_rescale_open_once: 調整 {len(done)} 檔 {done}")
    except Exception as e:
        logger.error(f"job_rescale_open_once: {e}", exc_info=True)

def job_premarket_cache_refresh():
    # ★ 新增：2026-09-24——見 data_fetcher.premarket_cache_refresh() 說明。
    # 排在 08:00（早於 09:00 開盤、晚於前一天收盤資料在 yfinance 定案的時間），
    # 讓全市場K線快取在盤前就補到最新並驗證過一次，16:30 正式掃描時才能真正
    # 吃到現成快取、不用重新對外部 API 下載整段歷史。
    # ★ 新增：2026-09-25——國定假日當天沒有新的收盤資料需要補，跳過避免浪費
    # 資源，見 config.py TW_MARKET_HOLIDAYS 的說明。
    from data_fetcher import get_market_session
    if get_market_session().get("session") == "holiday":
        logger.info("⏰ 早盤前K線快取更新：今天是國定假日休市，跳過本次更新")
        return
    logger.info("⏰ 早盤前K線快取更新與完整性檢查")
    try:
        from data_fetcher import premarket_cache_refresh
        from telegram_bot import send_alert
        stats = premarket_cache_refresh()
        msg = (f"🌅 早盤前資料檢查完成\n"
               f"K線快取更新：{stats['success']}/{stats['total']} 檔成功"
               + (f"（{stats['failed_count']} 檔失敗）" if stats['failed_count'] else "") + "\n"
               f"抽樣完整性驗證：{stats['validated']} 檔，{stats['validated_ok']} 檔一致")
        if stats["mismatches"]:
            msg += f"\n⚠️ {len(stats['mismatches'])} 檔快取與最新資料不一致，已記錄於系統日誌，今日訊號請留意：" \
                   + "、".join(m["ticker"] for m in stats["mismatches"][:10])
        # ★ 2026-11-29 資料源備援總檢查 A1：讀到快取也會算「成功」，這裡揭露 Yahoo 實際連線情況
        y_ok, y_down = stats.get("yahoo_ok", 0), stats.get("yahoo_down", 0)
        yahoo_bad = bool(stats.get("yahoo_circuit_open")) or (y_down and y_ok == 0)
        msg += f"\nYahoo 實際連線：成功 {y_ok} 次、連線失敗 {y_down} 次"
        if yahoo_bad:
            msg += "\n⚠️ Yahoo 目前連不上（已熔斷或全數失敗），K 線改用資料庫快取＋官方末棒；週 K／小時 K 可能是舊資料"
        send_alert(msg, "warning" if (stats["mismatches"] or yahoo_bad) else "info")
    except Exception as e:
        logger.error(f"job_premarket_cache_refresh: {e}", exc_info=True)

def job_daily_scan(force=False):
    # ★ 新增：2026-09-25——使用者反映「今天（中秋節）沒開盤」，稽核發現排程
    # 的 CronTrigger 只設 day_of_week="mon-fri"，平日國定假日一樣會照常觸發
    # 全市場掃描（見 config.py TW_MARKET_HOLIDAYS、data_fetcher.py
    # get_market_session() 的說明）。這裡在真正開始掃描前先查一次是否為
    # 國定假日休市日，是的話直接跳過，不浪費一次全市場掃描的資源，也避免
    # watchdog 誤以為「今天沒掃描」而發假警報（job_scan_watchdog 只看
    # last_scan_at 的日期，這裡跳過的話 watchdog 仍可能誤報，需要同步處理，
    # 見 job_scan_watchdog 的對應修正）。
    # ★ 新增：2026-10-23——颱風假（臨時休市）現在也會被 get_market_session() 判成
    # session=="holiday"（見 data_fetcher.refresh_typhoon_state 全自動偵測），所以這道
    # 守門不改一行就自動涵蓋颱風假。掃描前先刷新一次颱風判定，確保 16:30 這個檢查看到的是
    # 最新狀態。force=True（使用者手動「立即掃描」）則略過休市守門照常掃描——「放假但掃描
    # 抓資料能力要繼續存在」就是靠這個 force 參數保留的。
    from data_fetcher import get_market_session, refresh_typhoon_state
    try: refresh_typhoon_state()
    except Exception: pass
    session = get_market_session()
    if session.get("session") == "holiday":
        if not force:
            logger.info(f"⏰ 全市場掃描：今天休市（{session.get('session_zh')}，{session.get('taipei_time')}），"
                        f"跳過本次排程掃描；手動『立即掃描』仍可強制執行")
            return
        logger.info(f"⏰ 全市場掃描：今天休市（{session.get('session_zh')}），但收到手動強制掃描要求 → 照常執行")
    logger.info("⏰ 全市場掃描")
    try:
        # 掃描前先確認官方日行情已更新到今天（沒有就重抓一次）；仍沒更新時，最後一根 K 棒改用 MIS 盤後定案資料
        try:
            from stock_universe import refresh_if_date_stale, get_official_bar
            refresh_if_date_stale()
            _ob = get_official_bar("2330")
            logger.info(f"掃描前官方日 K 檢查：2330 → {_ob}")
        except Exception as _e:
            logger.warning(f"掃描前官方日 K 檢查失敗：{_e}")
        from scanner import scanner
        scanner.run_daily_scan(manual=bool(force))
        try:
            import data_fetcher as _df
            logger.info(f"掃描完成｜官方日 K 套用統計：{_df._obar_stats}")
        except Exception:
            pass
    except Exception as e: logger.error(f"job_daily_scan: {e}", exc_info=True)

def job_premarket_scan():
    """盤前全市場掃描（平日 08:20）：與盤後 16:30 掃描互補——納入隔夜資訊與最新處置／暫停名單，並補抓前一晚失敗的標的。"""
    from data_fetcher import get_market_session
    if get_market_session().get("session") == "holiday":
        logger.info("⏰ 盤前掃描：今天是國定假日休市，跳過")
        return
    logger.info("⏰ 盤前全市場掃描")
    try:
        from scanner import scanner
        scanner.run_daily_scan(mode="premarket")
    except Exception as e:
        logger.error(f"job_premarket_scan: {e}", exc_info=True)

_ADDON_RETRY_MAX = 3


def job_addon_scan(slot: str, attempt: int = 0, reason: str = "排程"):
    """★ 2026-11-29 一天 5 次正式掃描（使用者核准，docs/ops/SCAN_5X_DESIGN_1129.md）：18:30／22:00／06:00 補發掃描。
    比照 08:20 盤前：只推這個交易時段還沒推過的新訊號，已推的不撤回；不寫學習資料。
    休市日跳過；已有掃描在跑時 10 分鐘後重試（最多 3 次），仍不行就告警（原本直接略過）。"""
    from data_fetcher import get_market_session
    if get_market_session().get("session") in ("holiday", "weekend"):
        logger.info(f"⏰ {slot} 補發掃描：今天休市，跳過")
        return
    try:
        from scanner import scanner
        if scanner.is_scanning:
            if attempt < _ADDON_RETRY_MAX:
                logger.warning(f"⏰ {slot} 補發掃描：已有掃描進行中，10 分鐘後重試（第 {attempt + 1} 次）")
                scheduler.add_job(job_addon_scan, "date", args=[slot, attempt + 1, reason],
                                  run_date=datetime.now(TZ_TAIPEI) + __import__("datetime").timedelta(minutes=10),
                                  id=f"addon_retry_{slot}", replace_existing=True)
            else:
                _alert_once(f"addon_busy:{slot}", f"⚠️ {slot} 補發掃描連續 {_ADDON_RETRY_MAX} 次遇到其他掃描進行中，本次未執行", "warning")
            return
        logger.info(f"⏰ {slot} 補發掃描（{reason}）")
        scanner.run_daily_scan(mode="addon", slot=slot)
    except Exception as e:
        logger.error(f"job_addon_scan({slot}): {e}", exc_info=True)


def job_addon_watchdog(slot: str):
    """各補發時段的看門狗：預定時間 50 分鐘後檢查完成標記，沒完成且沒有掃描在跑就補跑一次（每時段每天一次）。"""
    from data_fetcher import get_market_session
    if get_market_session().get("session") in ("holiday", "weekend"):
        return
    try:
        from state_store import store
        from scanner import scanner
        today = datetime.now(TZ_TAIPEI).strftime("%Y-%m-%d")
        if store.get_meta(f"scan_slot_done:{today}:{slot}"):
            return
        if scanner.is_scanning:
            logger.info(f"job_addon_watchdog({slot}): 掃描仍在進行中，不補跑")
            return
        if not store.claim_notice(f"addon_watchdog:{today}:{slot}", 20 * 3600):
            _alert_once(f"addon_missing:{today}:{slot}", f"🚨 {slot} 補發掃描今天（{today}）補跑後仍未完成，請檢查服務狀態", "error")
            return
        logger.error(f"job_addon_watchdog({slot}): 今日 {slot} 掃描未完成，自動補跑一次")
        _alert_once(f"addon_retry:{today}:{slot}", f"🔁 {slot} 補發掃描今天沒有完成，已自動補跑一次", "warning")
        job_addon_scan(slot, attempt=0, reason="看門狗補跑")
    except Exception as e:
        logger.error(f"job_addon_watchdog({slot}): {e}", exc_info=True)


# 補發掃描時段：（時段、開始時、分、開機補跑截止時、分）。截止時間避開下一個正式場次（0600→08:20 定案前；1830→22:00 前）。
_ADDON_SLOTS = (("0600", 6, 0, 8, 10), ("1830", 18, 30, 21, 50), ("2200", 22, 0, 23, 50))


def _addon_catchup_slots(now, done_slots, scanning: bool):
    """純函式（可測）：開機時該補跑的補發時段。條件：平日、時段開始 3 分鐘後到截止時間之間、今天還沒完成、
    本程序沒有掃描在跑。"""
    if now.weekday() >= 5 or scanning:
        return []
    hm = now.hour * 60 + now.minute
    return [slot for slot, h, m, dh, dm in _ADDON_SLOTS
            if h * 60 + m + 3 <= hm <= dh * 60 + dm and slot not in done_slots]


def job_addon_boot_catchup():
    """★ 2026-12-03：部署或重啟打斷補發掃描的補救。12/02 18:30 場次在舊實例掃到一半被部署關機
    （cannot schedule new futures after interpreter shutdown），19:20 看門狗在舊實例補跑又被下一次部署打斷，
    新實例因「今天已補跑過」不再補，該場次整個漏掉。改為新實例開機約 6 分鐘後（舊實例的執行權最多 3 分鐘過期）
    檢查：時段內、今天未完成、沒有掃描在跑 → 補跑一次。跨實例由掃描本身的執行權與完成標記去重；
    休市日不補。"""
    from data_fetcher import get_market_session
    if get_market_session().get("session") in ("holiday", "weekend"):
        return
    try:
        from state_store import store
        from scanner import scanner
        now = datetime.now(TZ_TAIPEI)
        today = now.strftime("%Y-%m-%d")
        done = {slot for slot, *_ in _ADDON_SLOTS if store.get_meta(f"scan_slot_done:{today}:{slot}")}
        for slot in _addon_catchup_slots(now, done, scanner.is_scanning):
            logger.warning(f"job_addon_boot_catchup: 今日 {slot} 補發掃描未完成（可能被部署或重啟打斷），開機後補跑")
            _alert_once(f"addon_boot_catchup:{today}:{slot}",
                        f"🔁 {slot} 補發掃描今天沒有完成（服務重新啟動時被打斷），開機後自動嘗試補跑（若另一台正在跑則由它完成）", "warning")
            job_addon_scan(slot, attempt=0, reason="開機補跑")
            break       # 一次只補一個時段；其餘由各自的看門狗或下次開機處理
    except Exception as e:
        logger.error(f"job_addon_boot_catchup: {e}", exc_info=True)


def job_consensus_fallback():
    """★ 2026-11-30：08:55 檢查 08:20 綜合定案是否完成；沒完成就用已存的觀察名單候選備援定案（見 scanner.run_consensus_fallback）。"""
    from data_fetcher import get_market_session
    if get_market_session().get("session") in ("holiday", "weekend"):
        return
    try:
        from scanner import scanner
        r = scanner.run_consensus_fallback()
        if r:
            logger.warning(f"job_consensus_fallback: {r}")
    except Exception as e:
        logger.error(f"job_consensus_fallback: {e}", exc_info=True)


def job_intraday_check():
    # ★ 新增：2026-09-16——使用者質疑「盤中完全沒有掃描」，稽核後認為「盤中不找
    # 新訊號」本身沒錯（波段策略本來就該用收盤後定案的日K找新進場點，盤中日K還
    # 沒走完，提早用殘缺的K棒找訊號反而容易誤判/來回洗），但「已經推播出去、使用者
    # 正在追蹤的訊號」如果盤中就已經到價，不該悶不吭聲等到隔天才讓使用者知道——
    # 詳細原因見 scanner.py TWScanEngine.__init__ 裡的說明。這裡只做輕量的價格
    # 比對+警示（見 check_intraday_price_alerts），不是另一次全市場掃描，資源成本
    # 很小（只查詢目前追蹤中的幾檔，通常 <5 檔）。
    # ★ 新增：2026-09-25——同 job_daily_scan 的修正，國定假日（平日）要跳過，
    # 見 config.py TW_MARKET_HOLIDAYS 的說明。
    from data_fetcher import get_market_session
    session = get_market_session()
    if session.get("session") == "holiday":
        logger.info(f"⏰ 盤中安全網檢查：今天是國定假日休市，跳過本次檢查")
        return
    import realtime
    if not realtime.market_open():
        return
    logger.info("⏰ 盤中安全網檢查")
    try:
        from scanner import scanner
        scanner.check_intraday_price_alerts()
    except Exception as e: logger.error(f"job_intraday_check: {e}", exc_info=True)

def _append_index_series(store, snap):
    """把當日指數走勢逐筆累積進 meta index_intraday（每輪快照一點，約 5 分鐘一點），供網頁畫當日走勢圖。隔日自動重置。"""
    import realtime
    today = realtime.now_tpe().strftime("%Y-%m-%d")
    cur = store.get_meta("index_intraday") or {}
    if cur.get("date") != today:
        cur = {"date": today, "series": {}, "prev": {}}
    for k, v in (snap.get("indices") or {}).items():
        if not v or v.get("date") != today or not v.get("price"):
            continue
        pts = cur["series"].setdefault(k, [])
        t = str(v.get("time") or "")[:5]
        if pts and pts[-1][0] == t:
            pts[-1][1] = v["price"]
        else:
            pts.append([t, v["price"]])
        _pc = v.get("prev_close")
        # 2026-12-03 外行人首測 #18：曾出現加權指數「昨收 310.92」（櫃買指數的量級）。台股單日漲跌上限 10%，
        # 昨收與現價差超過 11% 視為錯置，不記（前端改用官方日線昨收）。
        if isinstance(_pc, (int, float)) and _pc > 0 and abs(v["price"] / _pc - 1) <= 0.11:
            cur["prev"][k] = _pc
        else:
            cur["prev"].pop(k, None)
    if cur["series"]:
        store.set_meta("index_intraday", cur)


def _take_snapshot(save_live=True, save_bars=False):
    """抓全市場 MIS 快照。save_live：存盤中快照；save_bars：把 13:33 之後的定案 OHLCV 另存（供收盤掃描當官方日 K 用）。"""
    import realtime
    from stock_universe import build_full_universe
    from state_store import store
    _uni = build_full_universe()
    snap = realtime.snapshot(_uni)
    try:
        snap["quality"] = realtime.quality_check(snap["quotes"], _uni)
        _ql = snap["quality"]
        if (_ql.get("mismatch_rate") or 0) > 0.05 or _ql.get("out_of_limit", 0) > 5:
            logger.warning(f"盤中快照品質異常：{_ql}")
    except Exception as _e:
        logger.warning(f"quality_check: {_e}")
    if save_live and snap["n_ok"] > 0:
        # 2026-12-03（MIS 限流事件）：照實存最新一輪（不沿用舊報價、不保留舊快照），涵蓋率不足由畫面標示「部分資料」
        store.set_meta("intraday_snapshot", snap)
        if any((v or {}).get("price") for v in (snap.get("indices") or {}).values()):
            try:
                store.set_meta("index_last", snap["indices"])      # 最後一次成功的指數（供未登入首頁在來源失敗時顯示）
            except Exception as _e:
                logger.warning(f"index_last: {_e}")
        try:
            _append_index_series(store, snap)
        except Exception as _e:
            logger.warning(f"index_intraday: {_e}")
    logger.info(f"盤中快照：要求 {snap['n_req']} 檔、取得 {snap['n_ok']} 檔（完整度 {snap.get('completeness')}，"
                f"股票今日涵蓋 {snap.get('coverage')}）、耗時 {snap['secs']}s、廣度 {snap.get('breadth')}")
    # 回應率（含 ETF）與股票今日涵蓋率各自檢查：任一低於九成都告警（只看涵蓋率會漏掉 ETF 大量沒回的情況）
    # 用原始筆數判斷（不用四捨五入後的比例；89.995% 不可被進位成 90%）；回應率只算要求清單內的回應
    _cm, _cv = snap.get("completeness"), snap.get("coverage")
    _nr, _nk = snap.get("n_req") or 0, snap.get("n_req_ok")
    _low_resp = (_nk * 10 < _nr * 9) if (_nk is not None and _nr) else (_cm is not None and _cm < realtime.SNAP_FULL)
    if _low_resp or (_cv is not None and _cv < realtime.SNAP_FULL):
        logger.warning(f"盤中快照不完整（回應率 {_cm}、股票今日涵蓋率 {_cv}），來源可能限流或不完整")
    if snap["n_ok"] == 0:
        logger.warning(f"盤中快照：證交所 MIS 全部抓不到（{realtime.status().get('last_error')}）")
    _nn = realtime.now_tpe()
    try:
        _mis_low_check(snap, _nn)
    except Exception as _e:
        logger.warning(f"_mis_low_check: {_e}")
    if save_bars and snap["n_ok"] > 0 and _nn.hour * 60 + _nn.minute >= 13 * 60 + 33:   # 收盤定案後才存，盤中不存
        today = _nn.strftime("%Y-%m-%d")
        # 2026-12-03 資料來源稽核：成交量缺值的不存（原本缺值記成 0 張，收盤掃描會把它當成「當天沒量」）
        bars = {c: [q[7], q[8], q[9], q[0], q[2]] for c, q in snap["quotes"].items()
                if len(q) > 9 and q[4] == today and q[0] and q[7] and q[8] and q[9] and q[2] is not None}
        if len(bars) >= 0.8 * snap["n_ok"]:
            # 收盤後每 5 分鐘一輪：後一輪若被限流只拿到少數幾檔，不可把前一輪完整的定案資料整份蓋掉——
            # 同一天的舊資料先保留，再用這一輪有拿到的覆蓋（收盤後的價量是定案值，兩輪相同）
            try:
                _old = store.get_meta("day_bars_mis", None) or {}
                if _old.get("date") == today and isinstance(_old.get("bars"), dict):
                    bars = {**_old["bars"], **bars}
            except Exception as _e:
                logger.warning(f"day_bars_mis 讀取舊資料失敗（照常存這一輪）：{_e}")
            store.set_meta("day_bars_mis", {"date": today, "at": snap["at"], "n": len(bars), "n_req": snap.get("n_req"), "bars": bars})
            logger.info(f"當日定案 OHLCV 已存檔（MIS）：{today} {len(bars)} 檔")
        else:
            logger.warning(f"當日定案 OHLCV 檔數過少（{len(bars)}/{snap['n_ok']}），不存檔")
    return snap


_MIS_LOW = {"streak": 0}


def _mis_low_check(snap, now):
    """2026-12-04 稽核 B10：盤中（09:05～13:30）連續兩輪（約 10 分鐘）股票涵蓋率低於五成或全部抓不到，
    立即通知站主（原本只靠每小時健檢才會發現）。恢復後歸零；30 分鐘內同一狀況只通知一次。"""
    hm = now.hour * 60 + now.minute
    if hm < 9 * 60 + 5 or hm > 13 * 60 + 30:
        _MIS_LOW["streak"] = 0          # 時段外歸零，前一天收盤前的不足不會延續到隔天
        return
    cv = snap.get("coverage")
    low = snap.get("n_ok", 0) == 0 or (cv is not None and cv < 0.5)
    _MIS_LOW["streak"] = _MIS_LOW["streak"] + 1 if low else 0
    if _MIS_LOW["streak"] >= 2:
        _alert_once("mis_snapshot_low",
                    f"盤中即時報價連續 {_MIS_LOW['streak']} 輪不足（取得 {snap.get('n_ok', 0)}/{snap.get('n_req', 0)} 檔，"
                    f"股票今日涵蓋率 {cv if cv is not None else '—'}）。\n"
                    "影響：會員看到的盤中報價標示為「部分資料」，盤中檢查與到價提醒可能延遲。\n"
                    "系統處置：每 5 分鐘自動重抓，MIS 斷路器會自動降速重試。\n"
                    "建議：看 Render log「盤中快照」字樣與證交所 MIS 是否限流。",
                    "warning", ttl_sec=1800)


def job_intraday_snapshot():
    """盤中每 5 分鐘：用證交所 MIS（官方即時）抓全市場報價，整份存進資料庫（meta intraday_snapshot）。
    13:33 之後的那一輪（13:35）同時存當日定案 OHLCV。"""
    import realtime
    if not realtime.market_open():
        return
    from data_fetcher import get_market_session
    if get_market_session().get("session") == "holiday":
        return
    try:
        _n = realtime.now_tpe()
        _take_snapshot(save_live=True, save_bars=(_n.hour * 60 + _n.minute >= 13 * 60 + 33))
    except Exception as e:
        logger.error(f"job_intraday_snapshot: {e}", exc_info=True)
    # 會員到價提醒：盤中（本工作每 5 分鐘、已排除假日）順便檢查一次，到價就寫會員站內通知。
    try:
        import members
        members.check_member_alerts()
    except Exception as e:
        logger.warning(f"job_intraday_snapshot: 會員到價提醒檢查失敗 {e}")


def _final_bars_today(today: str) -> bool:
    """今天的定案日 K 已存且夠完整（≥ 要求檔數九成；正常日約 97～99%）。只存到一部分（MIS 限流時常見，
    例：12/01 13:40 只拿到 791/2335 檔、14:10 才補到 2286 檔）仍算未完成，繼續重抓合併。"""
    try:
        from state_store import store
        m = store.get_meta("day_bars_mis", None) or {}
        req = m.get("n_req") or 0
        return m.get("date") == today and req > 0 and (m.get("n") or 0) >= 0.9 * req
    except Exception:
        return False


def _backfill_final_bars(today: str) -> bool:
    """2026-12-04 Codex 抓資料建議第 5 項：今天已存一部分定案日 K、而且收盤後的全市場快照已完整（日報漲跌家數用得到）時，
    只對「還沒存到的代號」打 MIS，不再整批 2,000 多檔重抓（限流時整批重抓反而更容易再被擋）。
    分母固定用第一次存檔時的要求檔數，不因補抓檔數少而變小。回傳 True＝已用補抓處理；False＝照舊整批快照。"""
    import realtime, time as _t
    from state_store import store
    from stock_universe import build_full_universe
    old = store.get_meta("day_bars_mis", None) or {}
    if old.get("date") != today or not isinstance(old.get("bars"), dict) or not old.get("bars") or not old.get("n_req"):
        return False
    live = store.get_meta("intraday_snapshot", None) or {}
    try:
        _lt = datetime.fromtimestamp(float(live.get("at") or 0), tz=timezone.utc) + timedelta(hours=8)
    except Exception:
        return False
    _q = realtime.snap_quality(live)
    if _lt.strftime("%Y-%m-%d") != today or _lt.hour * 60 + _lt.minute < 13 * 60 + 33 or _q is None or _q < realtime.SNAP_FULL:
        return False                    # 盤後快照還不完整：照舊整批抓（同時更新日報用的收盤快照）
    have = old["bars"]
    _uni = [s for s in build_full_universe() if s.get("code")]
    if abs(len(_uni) - old["n_req"]) > 0.02 * old["n_req"]:
        return False                    # 代號清單和第一次存檔時差太多（例如當時缺一個市場）：分母對不上，照舊整批抓
    pairs = [(s["code"], s.get("market")) for s in _uni if s["code"] not in have]
    if not pairs:
        return True
    quotes = realtime.fetch_mis(pairs)
    add = {c: [q.get("open"), q.get("high"), q.get("low"), q.get("price"), q.get("volume_lots")]
           for c, q in quotes.items()
           if c not in have and q.get("date") == today and q.get("price") and q.get("open") and q.get("high")
           and q.get("low") and q.get("volume_lots") is not None}
    if add:
        bars = {**have, **add}
        store.set_meta("day_bars_mis", {"date": today, "at": _t.time(), "n": len(bars), "n_req": old["n_req"], "bars": bars})
    logger.info(f"當日定案 OHLCV 補抓（只抓缺的）：{today} 缺 {len(pairs)} 檔、MIS 回 {len(quotes)} 檔、新增 {len(add)} 檔，"
                f"合計 {len(have) + len(add)}/{old['n_req']}")
    return True


def job_final_bars():
    """收盤後補抓當日定案 OHLCV。2026-12-04 稽核 B7：原本只在 13:40、14:10 各試一次、失敗也不通知；
    改為 13:40～16:10 每 10 分鐘檢查，今天的定案資料已存就什麼都不做（不多打 MIS），
    沒存才補抓；16:00 之後仍沒有就通知站主（16:30 掃描前還有時間人工處理）。"""
    import realtime
    n = realtime.now_tpe()
    if n.weekday() > 4:
        return
    hm = n.hour * 60 + n.minute
    if hm < 13 * 60 + 40 or hm > 16 * 60 + 10:
        return
    from data_fetcher import get_market_session
    if get_market_session().get("session") == "holiday":
        return
    today = n.strftime("%Y-%m-%d")
    if _final_bars_today(today):
        return
    try:
        if not _backfill_final_bars(today):
            _take_snapshot(save_live=True, save_bars=True)
    except Exception as e:
        logger.error(f"job_final_bars: {e}", exc_info=True)
    if hm >= 16 * 60 and not _final_bars_today(today):
        _alert_once(f"final_bars_missing:{today}",
                    f"今日（{today}）收盤定案日 K 到 {n.strftime('%H:%M')} 仍未存齊（證交所 MIS 盤後快照取得不足九成）。\n"
                    "影響：16:30 收盤掃描會改用其他來源或缺少今日價量。\n"
                    "系統處置：13:40 起每 10 分鐘自動重抓，16:10 前仍會再試。\n"
                    "建議：看 Render log 的「當日定案 OHLCV」字樣；必要時於後台手動觸發快照。",
                    "warning", ttl_sec=6 * 3600)


def job_finmind_warm():
    """預先抓 FinMind 大盤／期貨資料並補記期貨籌碼歷史，使用者開網站時直接命中快取。"""
    try:
        import finmind_data as finmind, taifex
        from state_store import store
        r = finmind.warm_market()
        _d = taifex.update_hist(store, taifex.get_taifex(force=True))
        logger.info(f"FinMind 預抓：{r}；期貨籌碼歷史日期 {_d}；剩餘額度 {finmind.budget_left()}")
    except Exception as e:
        logger.error(f"job_finmind_warm: {e}", exc_info=True)


_OFFHOURS_LAST = {}


def _offhours_skip(key: str, min_gap_s: int) -> bool:
    """2026-11-14（使用者同意第一批清理）：預熱工作在週末與台北 22:00～07:30 仍照白天頻率打外部 API，
    沒有使用者也在跑。非交易時段改成同一工作至少隔 min_gap_s 秒才跑一次；平日白天照原頻率不變
    （國定假日平日仍當白天處理，寧可多跑）。回傳 True＝這次略過。"""
    now = datetime.now(TZ_TAIPEI)
    off = now.weekday() >= 5 or now.hour >= 22 or (now.hour * 60 + now.minute) < 7 * 60 + 30
    if not off:
        return False
    import time as _tm
    t = _tm.time()
    if t - _OFFHOURS_LAST.get(key, 0) < min_gap_s:
        return True
    _OFFHOURS_LAST[key] = t
    return False


def job_warm_instrument():
    """預熱個股研究頁會用到的資料（估值、月營收、重大訊息、掃描池），避免部署或重啟後第一位使用者等一兩分鐘。"""
    if _offhours_skip("warm_instrument", 3600):
        return
    import time as _t
    t0 = _t.time()
    done = []
    steps = (("估值", lambda: __import__("fundamentals").fetch_valuation_map()),
             ("月營收", lambda: __import__("fundamentals").fetch_monthly_revenue_map()),
             ("重大訊息", lambda: __import__("fundamentals").fetch_material_news_risk_map()),
             ("股票清單", lambda: __import__("stock_universe").get_stock_info_any("2330.TW")),
             ("獲利品質", lambda: __import__("fundamentals").get_profitability_quality("2330")),
             # ★ 2026-12-02：公司概況／董監持股／外資持股（上市＋上櫃全表）第一次建表要 10～20 秒，
             # 個股頁每區塊只等幾秒，第一位使用者會看到空白 → 一併預熱。
             ("上櫃獲利品質", lambda: __import__("fundamentals").fetch_profitability_quality_map_otc()),
             ("公司概況", lambda: __import__("company_info").get_profile("2330")),
             ("董監持股", lambda: __import__("company_info").get_board_holding("2330")),
             ("外資持股", lambda: __import__("company_info").get_foreign_holding("2330")),
             ("經營效率", lambda: __import__("finmind").efficiency_days("2330")),
             ("法人目標價", lambda: __import__("data_fetcher").fetch_analyst_consensus("2330.TW")))
    for name, fn in steps:
        try:
            fn()
            done.append(f"{name}:{_t.time() - t0:.0f}s")
        except Exception as e:
            logger.warning(f"job_warm_instrument {name}: {e}")
    logger.info("個股頁預熱：" + "，".join(done))


def job_positions_warm():
    """2026-12-04 速度：盤中每 4 分鐘先算一次部位頁、再讀一次會員自選股的日 K（讓這些日 K 快取保持在 5 分鐘有效期內），
    會員打開部位頁、自選股卡片時不必等 Yahoo 補當天 K 線（12/04 實測 6.6～7.3 秒）。只在盤中跑；失敗只寫 log，下一輪再試。"""
    import realtime
    if not realtime.market_open():
        return
    try:
        data = _positions_payload()
        _POS_CACHE.update(at=_time.time(), data=data)
    except Exception as e:
        logger.warning(f"job_positions_warm: {e}")
    try:                                              # 會員自選股卡片用的日 K（全站去重，最多 80 檔）
        members.warm_watch_ohlcv(80)
    except Exception as e:
        logger.warning(f"job_positions_warm watchlist: {e}")


def job_watch_ohlcv_warm_offhours():
    """2026-12-05 速度：收盤後與週末，日 K 快取 1 小時過期，之後第一位打開自選股卡片的會員要等 Yahoo
    逐檔補資料（12/04 晚間實測 5～15 秒）。盤中由 positions_warm 處理；這裡在其他時段每 20 分鐘跑一次，
    已存放超過 30 分鐘的先換新（快取 1 小時，換新永遠早於過期）。掃描進行中不跑（不和掃描搶 Yahoo）；
    週末與休市日日 K 不會變，只補已過期的、不提前換新（減少 Yahoo 請求）。"""
    now = datetime.now(TZ_TAIPEI)
    try:
        import realtime
        if realtime.market_open():
            return
    except Exception:
        pass
    try:
        from scanner import scanner
        if scanner.is_scanning:
            return
    except Exception:
        pass
    m = now.hour * 60 + now.minute
    if any(s <= m < s + 15 for s in (8 * 60 + 20, 16 * 60 + 30, 18 * 60 + 30)):   # 掃描剛開始、旗標還沒立起的備援
        return
    try:
        from data_fetcher import get_market_session
        closed_day = get_market_session().get("session") in ("holiday", "weekend")
    except Exception:
        closed_day = now.weekday() >= 5
    try:
        members.warm_watch_ohlcv(80, refresh_older_than=0 if closed_day else 1800)
    except Exception as e:
        logger.warning(f"job_watch_ohlcv_warm_offhours: {e}")


# 2026-12-04：12/1 的每月備份寄 Gmail 時在傳送途中被斷線（Server not connected）——未壓縮的 CSV 約 18～26MB，
# 附件 base64 後超過 Gmail 單封約 25MB 上限；系統改送 Telegram 後就記為本月完成，沒有告知站主、也不再補寄 Gmail。
# 改為：附件一律壓成 zip（CSV 數字為主、空欄多，約剩 1/8）；壓縮後仍超過上限就不寄並告警；
# Gmail 與 Telegram 分開記錄，Gmail 失敗一定告警，開機補做只補 Gmail（Telegram 本月送過就不重送）；每月自動嘗試次數有上限。
_BACKUP_GMAIL_MAX_BYTES = 17 * 1024 * 1024     # base64 含換行約 ×1.37 → 約 24.4MB，留在 Gmail 25MB 以內
_BACKUP_MAX_TRIES = 3
_backup_last_err = {"err": ""}


def _backup_smtp_configured() -> bool:
    return bool(os.environ.get("BACKUP_SMTP_USER", "").strip() and os.environ.get("BACKUP_SMTP_PASS", "").strip())


def _zip_backup(text: str, inner_name: str) -> bytes:
    import io
    import zipfile
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        z.writestr(inner_name, text.encode("utf-8"))
    return buf.getvalue()


def _smtp_err_text(e: Exception) -> str:
    """錯誤摘要只記型別、SMTP 代碼與遮掉信箱的訊息（收件／寄件被拒的例外會夾帶信箱，不寫進日誌與告警）。"""
    import re
    import smtplib
    if isinstance(e, (smtplib.SMTPRecipientsRefused, smtplib.SMTPSenderRefused)):
        return type(e).__name__ + (f" {getattr(e, 'smtp_code', '')}".rstrip())
    if isinstance(e, smtplib.SMTPResponseException):
        return f"{type(e).__name__} {e.smtp_code}"
    return re.sub(r"\S+@\S+", "<信箱>", f"{type(e).__name__}: {str(e)[:120]}")


def _send_backup_email(data: bytes, filename: str, subject: str, body: str) -> bool:
    """用 Gmail SMTP 寄出每月備份（含附件）。需環境變數 BACKUP_SMTP_USER／BACKUP_SMTP_PASS
    （Gmail 應用程式密碼），收件者 BACKUP_EMAIL_TO（未設則寄給自己）。未設則回 False。
    以「伺服器收下郵件」（send_message 成功）為成功界線；之後關閉連線出錯不算失敗（避免誤判後重寄）。
    失敗原因摘要放在 _backup_last_err["err"]（供告警使用）。"""
    _backup_last_err["err"] = ""
    user = os.environ.get("BACKUP_SMTP_USER", "").strip()
    pwd = os.environ.get("BACKUP_SMTP_PASS", "").strip()
    to = os.environ.get("BACKUP_EMAIL_TO", "").strip() or user
    if not (user and pwd and to):
        _backup_last_err["err"] = "未設定 Gmail 寄件帳號"
        return False
    host = os.environ.get("BACKUP_SMTP_HOST", "").strip() or "smtp.gmail.com"
    try:
        port = int(os.environ.get("BACKUP_SMTP_PORT", "465") or "465")
        import smtplib
        import ssl
        from email.message import EmailMessage
        msg = EmailMessage()
        msg["From"], msg["To"], msg["Subject"] = user, to, subject
        msg.set_content(body)
        if filename.endswith(".zip"):
            msg.add_attachment(data, maintype="application", subtype="zip", filename=filename)
        else:
            msg.add_attachment(data, maintype="text", subtype="csv", filename=filename)
        # 明確驗證伺服器憑證（smtplib 未給 context 時不驗證）；大附件上傳單次操作最多等 120 秒
        s = smtplib.SMTP_SSL(host, port, timeout=120, context=ssl.create_default_context())
        try:
            s.login(user, pwd)
            s.send_message(msg)
        finally:
            try:
                s.quit()
            except Exception:
                s.close()
        return True
    except Exception as e:
        _backup_last_err["err"] = _smtp_err_text(e)
        logger.warning(f"_send_backup_email: {_backup_last_err['err']}")
        return False


def job_learning_backup(send: bool = True, force: bool = False) -> str:
    """策略學習資料保全：每月把 shadow_signals 匯出備份（異地，Render DB 之外多一份），
    並在日誌印出「資料就緒度」（總筆數／已結算／日期範圍）供判斷能否開始訓練。
    送出優先 Gmail（zip 附件）；Gmail 未設定或失敗才退回站主 Telegram。send=False 只記錄就緒度、不送
    （開機時用，避免每次部署都寄）。force=True（站主按「立即備份」）不受本月已完成、嘗試次數與自動執行鎖限制，
    也不計入嘗試次數。備份只送站主：Gmail 寄給 BACKUP_EMAIL_TO（未設則寄回寄件帳號本人），Telegram 只送 TELEGRAM_CHAT_ID。
    回傳結果：gmail／telegram／failed／busy／skipped／state_error／none（無資料）／log_only／error。"""
    lock_key = None
    try:
        import shadow
        ov = shadow.overview() or {}
        meta = ov.get("meta") or {}
        summary = ov.get("summary") or {}
        closed = sum((d.get("closed") or 0) for d in summary.values())
        logger.info(f"策略學習資料就緒度：總 {meta.get('total')} 筆、已結算 {closed}、"
                    f"日期 {meta.get('first_d')}～{meta.get('last_d')}、特徵約 {meta.get('feat_bytes')} bytes")
        if not send:
            return "log_only"
        from state_store import store
        now = datetime.now(TZ_TAIPEI)
        month = now.strftime("%Y-%m")
        # 排程與開機補做、新舊實例同時觸發時只跑一次；站主手動另用短鎖（擋連點），不被自動鎖擋住
        lock_key = f"backup_manual:{month}" if force else f"backup_run:{month}"
        if not store.claim_notice(lock_key, 60 if force else 600):
            lock_key = None
            logger.info("策略學習資料備份：已有一次在執行，這次略過")
            return "busy"
        states = {k: store.read_meta(k) for k in ("learning_backup_gmail_month", "learning_backup_done_month",
                                                  f"learning_backup_tries:{month}")}
        if any(st == "error" for st, _ in states.values()) and not force:
            logger.warning("策略學習資料備份：讀不到備份狀態（資料庫錯誤），這次不自動寄送以免重複")
            return "state_error"
        gmail_done = states["learning_backup_gmail_month"][1] == month
        done = states["learning_backup_done_month"][1] == month
        try:
            tries = int(states[f"learning_backup_tries:{month}"][1] or 0)
        except (TypeError, ValueError):
            tries = 0
        smtp = _backup_smtp_configured()
        try_gmail = smtp and (force or not gmail_done)
        try_tg = not done or (force and not smtp)   # Telegram 只當退路；本月已送達（或 Gmail 已成功）就不重送
        if not (try_gmail or try_tg):
            return "skipped"
        if not force:
            if tries >= _BACKUP_MAX_TRIES:
                logger.warning(f"策略學習資料備份：{month} 已自動嘗試 {tries} 次，不再自動重試（可到後台按「立即備份」）")
                return "skipped"
            if not store.set_meta(f"learning_backup_tries:{month}", str(tries + 1)):
                logger.warning("策略學習資料備份：嘗試次數寫不進資料庫，這次不自動寄送（避免失去重試上限）")
                return "state_error"
        text, n = shadow.export_csv()
        if not n:
            return "none"
        ds = now.strftime("%Y%m%d")
        zname = f"shadow_signals_{ds}.zip"
        data = _zip_backup(text, f"shadow_signals_{ds}.csv")
        raw_mb = len(text.encode("utf-8")) / 1048576
        del text
        zip_mb = len(data) / 1048576
        caption = (f"策略學習資料每月備份：{n} 筆（{meta.get('first_d')}～{meta.get('last_d')}），"
                   f"zip 壓縮檔 {zip_mb:.1f} MB（解壓後 CSV {raw_mb:.1f} MB）")
        gmail_err = ""
        if try_gmail:
            if len(data) > _BACKUP_GMAIL_MAX_BYTES:
                gmail_err = f"壓縮後 {zip_mb:.1f} MB，超過 Gmail 附件上限"
            elif _send_backup_email(data, zname, "台股系統｜策略學習資料每月備份", caption):
                logger.info(f"策略學習資料備份已寄送 Gmail（{n} 筆，zip {zip_mb:.1f} MB）")
                if not store.set_meta("learning_backup_gmail_month", month):
                    logger.warning("策略學習資料備份：Gmail 已寄出，但寫不進「本月已寄」紀錄（之後開機可能重寄一次）")
                _backup_mark_done(month)
                return "gmail"
            else:
                gmail_err = _backup_last_err.get("err") or "原因不明"
            logger.warning(f"策略學習資料備份：Gmail 未寄出（{gmail_err}）")
        tg_ok = None
        if try_tg:
            try:
                from config import TELEGRAM_CHAT_ID
            except Exception:
                TELEGRAM_CHAT_ID = None
            if TELEGRAM_CHAT_ID:
                import telegram_bot as tg
                tg_ok = tg.send_document(str(TELEGRAM_CHAT_ID), data, zname, caption=caption)
                logger.info(f"策略學習資料備份{'已送達' if tg_ok else '傳送失敗'} Telegram（{n} 筆，zip {zip_mb:.1f} MB）")
                if tg_ok:
                    _backup_mark_done(month)
            else:
                tg_ok = False
                logger.warning("策略學習資料備份：未設 Telegram，無法退回送出（資料仍在 DB＋可後台下載）")
        has_offsite = bool(tg_ok) or done
        if try_gmail:
            tail = ("已改送站主 Telegram。" if tg_ok else
                    "本月稍早已送達站主 Telegram。" if done else
                    "Telegram 也沒有送達，本月尚無異地備份（資料仍在資料庫）。")
            _alert_once(f"backup_gmail_failed:{month}",
                        f"策略學習資料每月備份寄 Gmail 失敗（{gmail_err}）。{tail}"
                        f"系統會在之後的開機時自動補寄 Gmail（每月最多自動 {_BACKUP_MAX_TRIES} 次）；"
                        f"也可到後台按「立即備份」，或直接下載。", "warning" if has_offsite else "error",
                        ttl_sec=12 * 3600)
        elif tg_ok is False:
            _alert_once(f"backup_failed:{month}", f"策略學習資料每月備份送出失敗（未設定 Gmail、Telegram 傳送失敗），"
                                                f"本月尚無異地備份；資料仍在資料庫，可到後台手動下載。", "error", ttl_sec=6 * 3600)
        return "telegram" if tg_ok else "failed"
    except Exception as e:
        logger.warning(f"job_learning_backup: {e}")
        _job_failed("job_learning_backup", e)
        return "error"
    finally:
        if lock_key:                                   # 跑完就釋放鎖（中途被砍掉的實例由 10 分鐘逾時釋放）
            try:
                from state_store import store as _st
                with _st._conn() as conn:
                    conn.execute("DELETE FROM notice_log WHERE k=?", (lock_key,))
            except Exception:
                pass


def _backup_mark_done(month: str):
    try:
        from state_store import store
        store.set_meta("learning_backup_done_month", month)
    except Exception as e:
        logger.warning(f"_backup_mark_done: {e}")


def job_learning_backup_boot():
    """★ 2026-11-29 資料源備援總檢查 A10：開機時若本月 1 日 18:20 已過、但本月備份尚未成功（例如排程時剛好停機），
    補做一次；其餘情況只記錄就緒度（不寄送，避免每次部署都寄）。
    2026-12-04：有設 Gmail 時以「Gmail 已寄出」為準——Telegram 已送達但 Gmail 沒寄出的月份也會補寄 Gmail
    （Telegram 不重送；每月嘗試次數由 job_learning_backup 控管）。"""
    try:
        from state_store import store
        now = datetime.now(TZ_TAIPEI)
        month = now.strftime("%Y-%m")
        due = now.day > 1 or (now.hour * 60 + now.minute) >= 18 * 60 + 20
        key = "learning_backup_gmail_month" if _backup_smtp_configured() else "learning_backup_done_month"
        if due and (store.get_meta(key, "") or "") != month:
            logger.info(f"⏰ 每月備份補做：{month} 尚未成功{'寄出 Gmail' if key.endswith('gmail_month') else '備份'}")
            return job_learning_backup(send=True)
    except Exception as e:
        logger.warning(f"job_learning_backup_boot: {e}")
    return job_learning_backup(send=False)


# 處理站主私人自選股的排程：失敗通知只寫錯誤型別，不帶例外內容（可能夾帶股票代號或公告主旨；2026-12-03 自選股隱私）
_PRIVATE_JOBS = {"job_news_watch", "job_revenue_watch"}


def _job_failed(name: str, e: Exception):
    """★ 2026-11-29 資料源備援總檢查 A5：各排程自己 try/except 吞掉例外時，全域監聽器 _on_job_error 收不到，
    站主就不會知道。這裡統一補告警（同工作＋同錯誤型別 30 分鐘一則）。"""
    try:
        _detail = "（處理自選股的工作，不列例外內容）" if name in _PRIVATE_JOBS else str(e)[:200]
        _alert_once(f"joberr:{name}:{type(e).__name__}",
                    f"排程工作「{name}」執行失敗\n{type(e).__name__}：{_detail}\n（30 分鐘內同類錯誤只通知一次；完整堆疊見 Render log）",
                    "error", ttl_sec=1800)
    except Exception:
        pass


def job_econ_warm():
    """預熱首頁美國財經日曆（FMP＋FRED），讓訪客開首頁直接命中快取；未設金鑰時直接略過。"""
    if _offhours_skip("econ_warm", 7200):
        return
    try:
        import econ_calendar
        if not (econ_calendar._fmp_key() or econ_calendar._fred_key()):
            return
        d = econ_calendar.fetch_economic_calendar(force=True)
        logger.info(f"財經日曆已預熱：{len(d.get('events', []))} 筆（來源 {d.get('sources')}）")
    except Exception as e:
        logger.warning(f"job_econ_warm: {e}")


def job_market_overview_warm():
    """★ 2026-11-06（載入加速）：背景預熱大盤總覽快取。
    fetch_market_overview() 快取僅 300 秒，冷掉時 /api/state（每頁每 30 秒輪詢）會同步打 4 個外部
    API（指數／外資／regime／融資）數秒，造成每約 5 分鐘一次的頁面卡頓。這裡每 4 分鐘背景刷新
    （略短於 TTL），讓 /api/state 永遠讀到熱快取、不再同步冷抓。純預熱、失敗吞例外。"""
    if _offhours_skip("market_overview_warm", 1800):
        return
    try:
        from data_fetcher import fetch_market_overview
        fetch_market_overview()
    except Exception as e:
        logger.warning(f"job_market_overview_warm: {e}")


def job_llm_usage_flush():
    try:
        import llm
        if llm.has_pending_usage() and llm.flush_pending_usage():
            logger.info("AI 用量暫存已補寫進資料庫")
    except Exception as e:
        logger.warning(f"AI 用量補寫失敗（下次再試）：{e}")


def job_world_warm():
    """預熱首頁全球市場看板（指數期貨／全球指數／商品／外匯／債券），讓訪客開首頁直接命中快取。"""
    try:
        from data_fetcher import fetch_world_board
        b = fetch_world_board(force=True)
        ok = sum(1 for g in ("futures", "indices", "commodities", "fx", "bonds") for it in b.get(g, []) if it.get("ok"))
        logger.info(f"全球市場看板已預熱：{ok} 個標的有資料")
    except Exception as e:
        logger.warning(f"job_world_warm: {e}")
        b = None
    # 2026-12-03 使用者：全球／台股／加密貨幣重大波動 → 站主與會員都看得到的市場公告（見 market_alerts.py）
    try:
        import market_alerts
        n = market_alerts.run(b)
        if n:
            logger.info(f"全球市場重大波動公告：{n} 則")
    except Exception as e:
        logger.warning(f"market_alerts: {type(e).__name__}")


def job_market_extras():
    """證交所補充資料：交易限制旗標（暫停/變更交易、停資停券…）與融券／借券賣出餘額歷史。"""
    try:
        import market_extras
        from state_store import store
        f = market_extras.get_flags(force=True)
        logger.info(f"補充資料旗標：{market_extras.status().get('counts')} 錯誤 {f.get('errors')}")
        market_extras.update_short_hist(store)
        import taifex
        _d = taifex.update_hist(store, taifex.get_taifex(force=True))
        logger.info(f"期交所籌碼已更新：{_d}")
    except Exception as e:
        logger.error(f"job_market_extras: {e}", exc_info=True)


def job_research_snapshot(reason="排程"):
    """2026-11-13：研究用官方資料每日快照（停牌、處置、注意股、全額交割、產業別、股權分散）。
    公開 API 只給當天／當週；每天原樣存一份，從今天起累積歷史。純研究、不影響訊號（見 research_archive）。"""
    try:
        import research_archive
        r = research_archive.snapshot()
        logger.info(f"⏰ 研究資料快照（{reason}）：新存 {r['saved']}、未變 {r['unchanged']}、失敗 {r['errors']}｜{r['sources']}")
    except Exception as e:
        logger.error(f"job_research_snapshot: {e}", exc_info=True)


def job_research_snapshot_boot():
    """重啟後補做：平日 18:40 之後、今天尚未快照才執行（不在盤中或掃描時段補）。"""
    try:
        import research_archive
        now = datetime.now(TZ_TAIPEI)
        if now.weekday() < 5 and (now.hour, now.minute) >= (18, 40) and not research_archive.done_today(now):
            job_research_snapshot("啟動補做")
    except Exception as e:
        logger.error(f"job_research_snapshot_boot: {e}", exc_info=True)


def job_refresh_universe_if_stale():
    """官方日行情的日期若落後（例如 16:00 抓到時證交所還沒更新），收盤後每小時補抓。"""
    try:
        from stock_universe import refresh_if_date_stale
        if refresh_if_date_stale():
            logger.info("官方日行情日期過期，已重新下載")
    except Exception as e:
        logger.error(f"job_refresh_universe_if_stale: {e}")


def job_typhoon_watch():
    # ★ 新增：2026-10-23——全自動颱風／天災臨時休市偵測的背景探測點（見
    # data_fetcher.refresh_typhoon_state）。平日盤中到盤後每 15 分鐘問一次官方即時行情，
    # 判定今天到底有沒有實際開盤交易；判定結果快取整天，請求路徑只讀不探測。
    try:
        from data_fetcher import refresh_typhoon_state
        refresh_typhoon_state()
    except Exception as e:
        logger.warning(f"job_typhoon_watch: {e}")


def job_freshness_poll():
    try:
        # 先刷新颱風休市判定：若今日為臨時休市，freshness 的「應有日期」會自動退回上一個
        # 交易日，不再把「今天沒有資料」誤判成落後／抓取失敗而發假警報。
        from data_fetcher import refresh_typhoon_state
        try: refresh_typhoon_state()
        except Exception: pass
        import freshness
        res = freshness.job_poll() or {}
        _alert_overdue(res.get("overdue") or [])
    except Exception as e:
        logger.warning(f"job_freshness_poll: {e}")


_overdue_prev = set()


def _alert_overdue(items):
    """★ 2026-12-04（資料新鮮度稽核 B1）：官方公布時間過了 90 分鐘仍沒抓到的資料，主動通知站主（原本只寫 log）。
    每種資料每個應有日期最多通知一次（6 小時內），新的落後項目會另外通知；會員端不顯示。
    連續兩輪輪詢都落後才通知（剛重啟時記憶體快取還空著，第一輪會誤判成沒有資料）。"""
    global _overdue_prev
    cur = {f"{it.get('key')}:{it.get('expected')}" for it in (items or [])}
    prev, _overdue_prev = _overdue_prev, cur
    for it in items or []:
        if f"{it.get('key')}:{it.get('expected')}" not in prev:
            continue
        try:
            h = it.get("late_min", 0) // 60
            _alert_once(f"late:{it.get('key')}:{it.get('expected')}",
                        f"資料落後：{it.get('name')}\n"
                        f"應有 {it.get('expected')}，目前 {it.get('date') or '無'}（已超過官方公布時間 {h} 小時 {it.get('late_min', 0) % 60} 分）\n"
                        f"來源：{it.get('source')}\n"
                        f"系統處置：每 5 分鐘自動重抓（含備援來源）；畫面照實標示資料日期，不以舊資料充當當日。",
                        "warning", ttl_sec=6 * 3600)
        except Exception as e:
            logger.warning(f"_alert_overdue: {e}")


def job_privacy_purge():
    try:
        import members
        members.purge_expired(force=True)
    except Exception as e:
        logger.warning(f"privacy purge: {type(e).__name__}")


def job_daily_health_report():
    """★ 2026-12-01 使用者要求「每日偵測然後回報 TG」：每天 08:40 發一則系統日報（正常也發，
    讓站主分得出「沒事」與「監測本身壞了」）。內容：健檢總結、異常／留意項目、證交所備用主機測試、
    今日 08:20 綜合定案狀態。"""
    try:
        import health
        from state_store import store
        h = health.run_health()
        cnt = h.get("counts", {})
        verdict = h.get("verdict")
        head = {"ok": "✅ 全部正常", "warn": "⚠️ 有留意事項", "fail": "🚨 有異常"}.get(verdict, str(verdict))
        lines = [f"📋 每日系統健檢（{h.get('generated_at', '')[:16]}）",
                 f"整體：{head}（正常 {cnt.get('ok', 0)}、留意 {cnt.get('warn', 0)}、異常 {cnt.get('fail', 0)}、"
                 f"無法檢查 {cnt.get('unknown', 0)}）"]
        for lvl, mark in (("fail", "🚨 異常"), ("warn", "⚠️ 留意"), ("unknown", "❔ 無法檢查")):
            items = [i for sec in h.get("sections", []) for i in sec.get("items", []) if i.get("status") == lvl]
            if items:
                lines.append(f"{mark}：")
                lines += [f"• {i.get('name')}：{str(i.get('detail'))[:140]}" for i in items[:6]]
                if len(items) > 6:
                    lines.append(f"• …另 {len(items) - 6} 項（詳見網頁）")
        p = store.get_meta("twse_alt_probe", None) or {}
        if p.get("at"):
            t = datetime.fromtimestamp(float(p["at"]), TZ_TAIPEI).strftime("%m/%d %H:%M")
            ms = "、".join(f"{i.get('ms')}ms" for i in p.get("items") or [])
            lines.append(f"🔁 證交所備用主機 wwwc：{'連線正常' if p.get('ok') else '連線失敗'}（{t} 測試，{ms}）")
        else:
            lines.append("🔁 證交所備用主機 wwwc：尚未測試")
        today = datetime.now(TZ_TAIPEI).strftime("%Y-%m-%d")
        if datetime.now(TZ_TAIPEI).weekday() < 5:
            cd = store.get_meta(f"consensus_done:{today}", None)
            if isinstance(cd, dict):
                lines.append(f"📊 今日 08:20 綜合定案：已完成，推出 {len(cd.get('sent') or [])} 檔")
            else:
                lines.append("📊 今日 08:20 綜合定案：尚未完成（08:55 會備援定案；若是休市日可忽略）")
        _notify_owner("\n".join(lines), "error" if verdict == "fail" else ("warning" if verdict == "warn" else "info"))
        return {"ok": True, "verdict": verdict}
    except Exception as e:
        logger.error(f"job_daily_health_report: {e}", exc_info=True)
        _notify_owner(f"🚨 每日系統健檢本身執行失敗：{e}", "error")
        return {"ok": False, "error": str(e)}


def job_twse_alt_probe():
    """證交所備用主機 wwwc.twse.com.tw 自我測試（主站正常時不會用到它，定期確認它連得上）。"""
    try:
        import twse_http
        from state_store import store
        prev_ok = (store.get_meta("twse_alt_probe_state", None) or {}).get("ok")
        r = twse_http.probe()
        if not r["ok"]:
            bad = "；".join(f"{i['name']}：{i.get('err') or ('HTTP ' + str(i.get('http')))}" for i in r["items"] if not i["ok"])
            _alert_once("twse_alt_probe", f"⚠️ 證交所備用主機 wwwc 測試失敗（主站正常時不影響資料，但主站故障時會少一層備援）：{bad}",
                        "warning", ttl_sec=6 * 3600)
        elif prev_ok is False:
            _notify_owner("✅ 證交所備用主機 wwwc 測試已恢復正常。", "info")
        store.set_meta("twse_alt_probe_state", {"ok": r["ok"], "at": r["at"]})
    except Exception as e:
        logger.warning(f"job_twse_alt_probe: {e}")


def job_collect_inst():
    """收盤後把當天三大法人買賣超存進資料庫（T86 約 16:00 後陸續公布，晚上再補一次）。"""
    try:
        from data_fetcher import backfill_inst_daily
        from state_store import store
        backfill_inst_daily(store, want_days=30)
    except Exception as e:
        logger.warning(f"job_collect_inst: {e}")


def job_refresh_universe():
    logger.info("⏰ 品種清單更新")
    try:
        from stock_universe import refresh_universe_daily
        refresh_universe_daily()
    except Exception as e: logger.error(f"job_refresh_universe: {e}")

def _last_scan_tpe_date() -> str:
    """最近一次「完成」的盤後掃描日（台北時間 YYYY-MM-DD）。last_scan_at 存 UTC ISO，
    重啟後由資料庫還原；只有掃描真正跑完才會寫入，被砍掉的掃描不會寫。取不到回空字串。"""
    try:
        from scanner import scanner
        raw = scanner.last_scan_at or ""
        if not raw:
            return ""
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(TZ_TAIPEI).strftime("%Y-%m-%d")
    except Exception:
        return ""


def _close_scan_done(today: str) -> bool:
    """★ 2026-12-05 稽核 NEW-06：今日 16:30 盤後掃描是否「整個跑完」。原本看 last_scan_at 的日期，但它在
    入帳、推播、結算之前就寫入，掃描在那之後被中斷仍會被當成完成，看門狗與開機補跑都不會補。改看掃描最後一步
    才寫的場次完成標記 scan_slot_done:{today}:1630（各補發場次的看門狗本來就看這個）。"""
    try:
        from state_store import store
        st, v = store.read_meta(f"scan_slot_done:{today}:1630")
        if st != "error":
            return bool(v)
    except Exception:
        pass
    return _last_scan_tpe_date() == today      # 資料庫暫時讀不到：退回舊判斷，避免誤報並白白消耗補跑額度


_SCAN_AUTORETRY_MAX = 2      # 每日自動補跑上限：防止「掃描→崩潰→重啟→補跑→崩潰」無限迴圈


def _try_autoretry_scan(today: str, reason: str) -> bool:
    """★ 2026-11-12：當日盤後掃描未完成時自動補跑一次（背景執行）。回傳是否已啟動補跑。
    背景：2026-11-11 16:40 一次部署把進行中的掃描（第 22/27 批）砍掉，當天訊號、影子收集、
    結算全部遺失；原本 watchdog 只發警示不補跑。推播只在掃描最後一步發出，被砍掉的掃描
    不會推出任何訊號，所以補跑不會造成重複推播。run_daily_scan 自帶非阻塞鎖，不會雙跑。"""
    try:
        from scanner import scanner
        from state_store import store
        if scanner.is_scanning:
            return False
        st = store.get_meta("scan_autoretry", {}) or {}
        n = int(st.get("n", 0)) if st.get("date") == today else 0
        if n >= _SCAN_AUTORETRY_MAX:
            logger.error(f"_try_autoretry_scan: 今日（{today}）已自動補跑 {n} 次仍未完成，停止補跑避免迴圈")
            return False
        store.set_meta("scan_autoretry", {"date": today, "n": n + 1, "reason": reason,
                                          "at": datetime.now(TZ_TAIPEI).isoformat(timespec="seconds")})
        threading.Thread(target=job_daily_scan, daemon=True, name="scan-autoretry").start()
        logger.warning(f"_try_autoretry_scan: 今日盤後掃描未完成，已自動補跑（第 {n + 1} 次，原因：{reason}）")
        return True
    except Exception as e:
        logger.error(f"_try_autoretry_scan: {e}", exc_info=True)
        return False


def job_unpushed_boot_check(attempt: int = 0, soon_used: int = 0):
    """開機對帳。attempt＝開機後第幾次（首次為 0），soon_used＝已用掉幾次 11 分鐘重查。
    還有未滿 10 分鐘、暫不判定的批次（例如舊實例在交接期間剛寫入）、資料庫暫時讀不到、或通知送不出去時，
    11 分鐘後再查（最多 4 次）；只剩另一台持有通知租約（它可能已在交接時被砍掉）時，等租約到期後再查。
    兩者同時出現時先照 11 分鐘。從開機首次起算總共最多 6 次，之後交給下一場掃描開始時的對帳（Codex 12/05 第4～6輪）。"""
    try:
        from scanner import scan_unpushed, UNPUSHED_NOTICE_LEASE_SEC
        r = scan_unpushed("開機對帳")
        if attempt >= 5:                                   # 已是第 6 次
            return
        soon = soon_used < 4 and (r["waiting"] or not r["read_ok"] or r.get("retry"))
        if not soon and not r.get("held"):
            return
        from datetime import timedelta as _td
        delay = 660 if soon else UNPUSHED_NOTICE_LEASE_SEC + 60
        scheduler.add_job(job_unpushed_boot_check, "date", run_date=datetime.now(TZ_TAIPEI) + _td(seconds=delay),
                          args=[attempt + 1, soon_used + (1 if soon else 0)], id="unpushed_boot_check",
                          replace_existing=True)
    except Exception as e:
        logger.error(f"job_unpushed_boot_check: {e}", exc_info=True)


def job_scan_boot_catchup():
    """★ 2026-11-12：啟動時補跑被砍掉的盤後掃描。條件：交易日、台北 16:35～21:00、
    今日盤後掃描尚未完成、目前沒有掃描在跑。典型情境＝部署／重啟剛好砍掉進行中的掃描。"""
    try:
        now = datetime.now(TZ_TAIPEI)
        if now.weekday() >= 5:
            return
        hm = now.hour * 60 + now.minute
        if not (16 * 60 + 35 <= hm <= 21 * 60):
            return
        from data_fetcher import get_market_session
        if get_market_session().get("session") == "holiday":
            return
        today = now.strftime("%Y-%m-%d")
        if _close_scan_done(today):
            return
        if _try_autoretry_scan(today, "啟動補跑（疑似部署／重啟砍掉掃描）"):
            try:
                from telegram_bot import send_alert
                send_alert(f"🔁 系統重啟後偵測到今日（{today}）盤後掃描未完成，已自動補跑（背景執行，完成後照常推播）", "warning")
            except Exception:
                pass
    except Exception as e:
        logger.error(f"job_scan_boot_catchup: {e}", exc_info=True)


def job_shadow_resolve(reason: str = "排程"):
    """★ 2026-11-12：影子／策略結算與掃描解耦。原本 shadow.resolve_pending() 只在盤後掃描的
    最後一步呼叫，掃描一被砍（部署、崩潰）就整天不結算——2026-11-11 起「已結算 8156」三十多小時
    不動、逾期卡單修正也遲遲無法生效，即此原因。本工作只讀資料庫既有日 K 快取（不對外連線、
    不改訊號決策、可重複執行），於啟動後與每日盤後獨立執行。掃描進行中則跳過（由掃描收尾結算）。"""
    try:
        from scanner import scanner
        if scanner.is_scanning:
            logger.info(f"⏰ 影子結算（{reason}）：掃描進行中，交由掃描收尾結算，本次跳過")
            return
        import shadow
        try:
            import jobrun
            jobrun.start("shadow_settle")
        except Exception:
            pass
        r = shadow.resolve_pending()
        logger.info(f"⏰ 影子結算（{reason}）完成：{r}")
        try:
            import jobrun
            jobrun.finish("shadow_settle", "ok", detail=f"{reason}")
        except Exception:
            pass
        try:
            # ★ 2026-11-12（S-P0-01）：Champion 軌定案——最後一腿真的出場或到期才寫 champion_r；
            # 並以真實 K 棒重驗舊值（舊值保留於 champion_r_legacy）。只讀資料庫、冪等。
            logger.info(f"⏰ Champion 軌定案（{reason}）完成：{shadow.finalize_champion_tracks()}")
        except Exception as e:
            logger.warning(f"job_shadow_resolve finalize_champion_tracks: {e}")
        try:
            logger.info(f"⏰ 出場 Challenger 定案（{reason}）完成：{shadow.finalize_alt_exit_tracks()}")
        except Exception as e:
            logger.warning(f"job_shadow_resolve finalize_alt_exit_tracks: {e}")
        try:     # ★ 2026-12-02：挑戰者策略（新量化）候選，與影子資料同一套結算
            import challenger
            logger.info(f"⏰ 挑戰者策略結算（{reason}）完成：{challenger.resolve_pending()}")
        except Exception as e:
            logger.warning(f"job_shadow_resolve challenger: {e}")
        try:
            logger.info(f"⏰ 影子資料品質（{reason}）：{shadow.data_quality_counts()}")
        except Exception as e:
            logger.warning(f"job_shadow_resolve data_quality_counts: {e}")
        try:
            logger.info(f"⏰ 影子血緣（{reason}，近 5 日依版本計數）：{shadow.lineage_summary()}")
        except Exception as e:
            logger.warning(f"job_shadow_resolve lineage_summary: {e}")
        # ★ 2026-11-13：影子資料品質門檻（全部應為 0）。未達標寫 ERROR、留事件，並每天最多推播一次。
        try:
            _slo = shadow.slo_report()
            if _slo["ok"]:
                logger.info(f"⏰ 影子資料品質門檻（{reason}）：全數達標 {_slo['counts']}")
            else:
                logger.error(f"⏰ 影子資料品質門檻（{reason}）未達標：{_slo['breaches']}")
                from state_store import store as _st
                _today = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d")
                if _st.get_meta("shadow_slo_alert_date", "") != _today:
                    _st.set_meta("shadow_slo_alert_date", _today)
                    _st.add_event("risk", "影子追蹤資料品質未達標", f"未達標項目與筆數：{_slo['breaches']}")
                    try:
                        from telegram_bot import send_alert
                        send_alert(f"⚠️ 影子追蹤資料品質未達標\n{_slo['breaches']}", "warning")
                    except Exception as e:
                        logger.warning(f"影子資料品質通知推播失敗: {e}")
        except Exception as e:
            logger.warning(f"job_shadow_resolve slo_report: {e}")
        try:
            from strategies import store as _ss
            logger.info(f"⏰ 策略假想訊號結算（{reason}）完成：{_ss.resolve_pending()}")
        except Exception as e:
            logger.warning(f"job_shadow_resolve strategies: {e}")
    except Exception as e:
        logger.error(f"job_shadow_resolve: {e}", exc_info=True)


def job_scan_watchdog():
    # ★ 新增：2026-09-16——稽核時發現過一次長達 5.5 天（2026-09-03 17:00 UTC～
    # 2026-09-09 03:34 UTC）完全無 log 的服務停擺，期間 3 個交易日完全沒有掃描
    # /推播，而且是使用者自己發現的，系統本身完全沒有機制會主動通知——這正是
    # 「資訊更新速度」問題裡最嚴重的一種：不是慢，是整個停了都不知道。這裡在
    # 每日 16:30 掃描理論上早該完成的時間點（17:00）自我檢查一次：如果
    # scanner.last_scan_at 的日期不是今天，代表當天的排程掃描沒有實際跑完
    # （不管是 process 被平台重啟、程式卡死、還是排程器本身失效），主動推播
    # 一則警示給機主，讓這類問題幾分鐘內就能被發現，不用再等好幾天才注意到。
    # 註：這個 watchdog 本身仍跑在同一個 process 內，如果整個 process 直接
    # 掛掉（像上次那樣），watchdog 也不會觸發——那種情況要靠 Render
    # healthCheckPath 設定讓平台自動偵測並重啟，兩者互補、缺一不可。
    # ★ 新增：2026-09-25——同 job_daily_scan 的修正：國定假日當天 job_daily_scan
    # 會主動跳過（見上方說明），這裡如果不一起跳過，watchdog 會誤以為「今天
    # 掃描沒跑」而發假警報。用同一份 config.py TW_MARKET_HOLIDAYS 判斷。
    from data_fetcher import get_market_session
    if get_market_session().get("session") == "holiday":
        logger.info("⏰ 排程健康檢查：今天是國定假日休市，今日本就不會有掃描，跳過本次檢查")
        return
    logger.info("⏰ 排程健康檢查")
    try:
        from scanner import scanner
        from telegram_bot import send_alert
        today = datetime.now(TZ_TAIPEI).strftime("%Y-%m-%d")
        done  = _close_scan_done(today)
        # ★ 2026-11-12：掃描仍在進行中＝慢、不是沒跑，原本會誤報「沒有執行」，改為只記錄不告警
        if not done and scanner.is_scanning:
            logger.info("job_scan_watchdog: 今日掃描仍在進行中（尚未跑完），不告警")
            return
        if not done:
            # ★ 2026-11-12：原本只發警示、要人手動補跑（2026-11-11 掃描被部署砍掉即因此整天遺失）。
            # 改為自動補跑一次（每日上限 _SCAN_AUTORETRY_MAX），警示內容同步說明是否已補跑。
            retried = _try_autoretry_scan(today, "17:00 看門狗偵測未完成")
            msg = (
                f"🚨 排程異常：預定 16:30 的每日掃描今天（{today}）沒有跑完\n"
                f"上次盤後掃描產生結果的時間：{scanner.last_scan_at or '從未執行過'}（之後的入帳、推播、結算步驟不一定跑完）\n"
                + ("✅ 已自動補跑今日掃描（背景執行，完成後照常推播）" if retried else
                   "⚠️ 今日自動補跑已達上限仍未完成，請檢查 Render 服務狀態或至網站手動觸發「立即掃描」")
            )
            logger.error(f"job_scan_watchdog: 今日掃描未完成，last_scan_at={scanner.last_scan_at}，自動補跑={retried}")
            send_alert(msg, "error")
        else:
            logger.info(f"job_scan_watchdog: 今日掃描已正常執行 last_scan_at={scanner.last_scan_at}")
    except Exception as e:
        logger.error(f"job_scan_watchdog: {e}", exc_info=True)

def job_pre_scan_restart():
    # ★ 新增：2026-09-18——2026-09-03 已發生過一次、2026-09-18 又重演的同一種
    # 故障：本服務是 Render 0.5c/512MB 方案，即使 data_fetcher._cache 已經加了
    # 400 筆上限（見 2026-09-03 那次修正），實測用 Render memory_usage 指標
    # 確認：2026-09-18 08:25（當天掃描都還沒開始）常駐記憶體就已經
    # 512,888,830 bytes，而 512MB 方案的實際上限是 536,870,900 bytes——閒置時
    # 就已經用掉約 95%，掃描一開始再疊加（yfinance/pandas 大量 DataFrame 物件
    # 造成的 CPython/glibc malloc 記憶體碎片化，不是 _cache 字典本身能解釋的，
    # gc.collect() 也無法讓 glibc 把已釋放但碎片化的記憶體真的還給作業系統），
    # 15 分鐘內就衝破上限，Render 平台直接把整個 container 判定超限、強制重啟
    # ——這次是 08:45（掃描才跑到 18 批中的第 10~11 批），當天所有已找到的
    # 訊號（含好幾檔 A 級）全部遺失、沒有推播到 Telegram，使用者只收到 17:00
    # job_scan_watchdog 事後才發出的異常警示。
    #
    # 治本地重寫整個掃描的記憶體使用方式風險太高（本機沒有能重現 880 檔即時
    # 行情負載的測試環境可驗證改動是否安全），這裡改用業界常見、風險低很多的
    # 作法：讓 gunicorn 這個唯一的 worker process，在每天掃描「開始之前」
    # （16:15——refresh_universe 16:00 已跑完、daily_scan 16:30 還沒開始的
    # 安全空檔）自己送 SIGTERM 結束自己。gunicorn master 偵測到 worker 程序
    # 消失後會自動生一個全新 worker（跟 gunicorn 內建 --timeout/--max-requests
    # 的自我回收機制原理完全一樣），讓 16:30 的掃描從乾淨的記憶體基準（實測
    # 重啟後約 98MB）開始跑，而不是從已經逼近上限的 ~490MB 開始，大幅拉開
    # OOM 前的安全餘裕。若 16:15 當下剛好有掃描正在進行中（例如使用者從
    # 網站手動觸發「立即掃描」），則跳過本次重啟，避免腰斬正在跑的掃描。
    logger.info("⏰ 掃描前記憶體重置檢查")
    try:
        from scanner import scanner
        if scanner.is_scanning:
            logger.warning("job_pre_scan_restart: 目前有掃描正在進行中，跳過本次重啟")
            return
        logger.info("job_pre_scan_restart: 主動重啟 worker 以重置記憶體基準（16:30 掃描前）")
        try:    # 標記為「預定重啟」，讓重啟後的 job_boot_restart_notice 不要誤報成異常重啟
            import time as _t
            from state_store import store as _st
            _st.set_meta("planned_restart_ts", _t.time())
        except Exception as _e:
            logger.warning(f"job_pre_scan_restart: 寫入預定重啟旗標失敗（不影響重啟）：{_e}")
        os.kill(os.getpid(), signal.SIGTERM)
    except Exception as e:
        logger.error(f"job_pre_scan_restart: {e}", exc_info=True)

# ★ 2026-11-04（Phase 1 維運：錯誤監控與告警）——run_health() 已是完整的資料品質/系統健檢，
# 但只是「頁面要你去看」。這裡加主動監控：排程定時跑健檢，verdict=fail 時主動 Telegram 通知站主
# （去重＋節流：新發生的異常立即通知、持續異常每 6 小時最多再提醒一次、恢復正常通知一次），
# 讓資料來源掛掉/排程停擺/DB 異常等能第一時間被看見，而不是等到開頁面才發現。
_HEALTH_WATCH_KEY = "health_watch_state"
_HEALTH_ALERT_THROTTLE_SEC = 6 * 3600
_HEALTH_WARN_RENOTIFY_SEC = 12 * 3600


def _notify_owner(message: str, level: str = "info"):
    """送系統通知給站主（Telegram 優先，另寫入網頁通知中心）。失敗不拋出。"""
    try:
        import telegram_bot
        telegram_bot.send_alert(message, level)
    except Exception as e:
        logger.warning(f"_notify_owner: {e}")


def _alert_once(key: str, message: str, level: str = "error", ttl_sec: int = 1800) -> bool:
    """★ 2026-11-05：去重告警。ttl_sec 秒內同一 key 只發一次 Telegram（跨實例共用 DB 去重），
    避免反覆失敗的狀況把站主的 Telegram 洗版。send_alert 本身無節流，所以凡是「可能短時間
    內重複觸發」的自動告警都該走這裡。去重判斷失敗時寧可發送（不漏告警）。回傳是否實際發送。"""
    try:
        from state_store import store
        if not store.claim_notice("alert:" + key, ttl_sec):
            logger.info(f"_alert_once: {key} 於 {ttl_sec}s 內已通知過，略過重複")
            return False
    except Exception as e:
        logger.warning(f"_alert_once 去重失敗（仍照常發送）：{e}")
    _notify_owner(message, level)
    return True


def _on_job_error(event):
    """★ 2026-11-05（主動告警更完善）：排程器全域監聽器。任何排程工作丟出未捕捉例外時，
    主動 Telegram 通知站主——補上「工作各自 try/except 才會通知、沒包到的例外只進 log」的缺口。
    去重：同一工作＋同一錯誤型別 30 分鐘最多一則（盤中檢查等每分鐘工作若持續失敗也不會洗版）。"""
    try:
        jid = getattr(event, "job_id", "?")
        exc = getattr(event, "exception", None)
        if exc is None:
            return
        etype = type(exc).__name__
        msg = (f"排程工作「{jid}」執行失敗\n"
               f"{etype}：{str(exc)[:200]}\n"
               f"（30 分鐘內同類錯誤只通知一次；完整堆疊見 Render log）")
        _alert_once(f"joberr:{jid}:{etype}", msg, "error", ttl_sec=1800)
    except Exception as e:
        logger.warning(f"_on_job_error: {e}")


# 每分鐘／每幾分鐘的暖快取工作漏一次下一輪就補上，不需要通知站主
_MISSED_QUIET = {"intraday_check", "heartbeat", "market_overview_warm", "world_warm", "warm_instrument", "econ_warm", "positions_warm", "watch_ohlcv_warm",
                 # 高頻、下一輪就會再跑，且另有資料落後／MIS 不足告警把關的工作：漏一輪不通知（避免主機忙時洗版）
                 "scheduler_tick", "intraday_snapshot", "final_bars", "freshness_poll", "freshness_poll_offhours",
                 "typhoon_watch", "news_watch", "revenue_watch"}


def _on_job_missed(event):
    """★ 2026-12-04（資料新鮮度稽核 B4）：排程工作超過寬限時間仍沒能開始（執行緒池塞住、主機暫停）時通知站主。
    原本只監聽「執行失敗」，整場沒跑到只會在 log 留一行 "was missed by"。同一工作 1 小時最多一則。"""
    try:
        jid = getattr(event, "job_id", "?")
        logger.warning(f"排程工作「{jid}」錯過預定時間（{getattr(event, 'scheduled_run_time', '?')}）")
        if jid in _MISSED_QUIET:
            return
        _alert_once(f"jobmissed:{jid}",
                    f"排程工作「{jid}」錯過預定時間、這一輪沒有執行\n"
                    f"預定：{getattr(event, 'scheduled_run_time', '?')}\n"
                    f"可能原因：主機忙碌或剛重啟。資料類工作下一輪輪詢會補抓；若是掃描或報告請到系統檢查頁確認。",
                    "warning", ttl_sec=3600)
    except Exception as e:
        logger.warning(f"_on_job_missed: {e}")


def _restart_notice_due(now, planned_ts, now_ts) -> bool:
    """純函式（可測）：此次啟動是否該通知站主「交易時段非預定重啟」。
    條件：平日、落在盤前掃描（08:15–08:50）或盤後掃描（16:15–16:45）時段、且非剛剛的預定重啟
    （job_pre_scan_restart 在 16:15 SIGTERM 前會寫 planned_restart_ts）。這兩個時段重啟最可能
    造成訊號在掃描中途遺失（見 job_pre_scan_restart 說明的 2026-09-18 OOM 事件）。"""
    if now.weekday() >= 5:
        return False
    if planned_ts and (now_ts - float(planned_ts) < 300):
        return False                                     # 剛剛是 16:15 的預定重啟，不通知
    hm = (now.hour, now.minute)
    return ((8, 15) <= hm <= (8, 50)) or ((16, 15) <= hm <= (16, 45))


def job_boot_restart_notice():
    """★ 2026-11-05：每次啟動約 30 秒後檢查——若是交易掃描時段的非預定重啟（例如 OOM），
    立即 Telegram 通知站主，而不是等 17:00 的 watchdog 事後才發現。去重：10 分鐘一則。"""
    try:
        from state_store import store
        import time as _t
        planned = store.get_meta("planned_restart_ts", 0) or 0
        now = datetime.now(TZ_TAIPEI)
        if planned and (_t.time() - float(planned) < 300):
            store.set_meta("planned_restart_ts", 0)       # 預定重啟：清旗標、不通知
            logger.info("job_boot_restart_notice: 預定重啟，略過通知")
            return
        if _restart_notice_due(now, planned, _t.time()):
            _alert_once("boot_unexpected",
                        (f"⚠️ 服務在掃描時段（{now.strftime('%H:%M')}）重新啟動了（非預定）。\n"
                         f"若當下正在掃描，部分訊號可能未完成推播；請留意稍後的盤後報告是否完整，"
                         f"必要時至網站手動觸發「立即掃描」。"),
                        "warning", ttl_sec=600)
    except Exception as e:
        logger.warning(f"job_boot_restart_notice: {e}")


def job_health_watch():
    """定時健檢＋異常主動告警。回傳摘要（也供 /api/admin/health_watch 手動觸發檢視）。"""
    try:
        import health
        from state_store import store
        h = health.run_health()
        verdict = h.get("verdict")
        fails = [f"{i.get('name')}：{i.get('detail')}"
                 for sec in h.get("sections", []) for i in sec.get("items", []) if i.get("status") == "fail"]
        st, prev_state = store.read_meta(_HEALTH_WATCH_KEY)
        prev_state = prev_state if (st == "ok" and isinstance(prev_state, dict)) else {}
        prev, last_alert = prev_state.get("verdict"), prev_state.get("last_alert_at")
        now = datetime.now(timezone.utc)
        should_alert = False
        if verdict == "fail":
            if prev != "fail" or not last_alert:
                should_alert = True                       # 新發生的異常：立即通知
            else:
                try:
                    should_alert = (now - datetime.fromisoformat(last_alert)).total_seconds() > _HEALTH_ALERT_THROTTLE_SEC
                except Exception:
                    should_alert = True                   # 持續異常：每 6 小時最多再提醒一次
        recovered = (prev == "fail" and verdict != "fail")
        if should_alert:
            _notify_owner("🚨 系統健檢異常（fail {n}）：\n{body}".format(
                n=h.get("counts", {}).get("fail", 0), body="\n".join("• " + f for f in fails[:8])), "error")
        elif recovered:
            # ★ 2026-12-02 Codex 審查 [06]：fail 降為 warn 時原本也寫「恢復正常」，會讓人以為全部沒事
            if verdict == "ok":
                _notify_owner("✅ 系統健檢已恢復正常。", "info")
            else:
                _notify_owner(f"🟡 異常（fail）已解除，但仍有留意項目（目前狀態 {verdict}）；詳見網頁「系統健檢」。", "info")
        # ★ 2026-12-01 使用者要求「一旦抓到問題就即時回報」：原本只有 fail 會通知，warn／unknown（留意、檢查無法完成，
        # 例如三大法人取不到、證交所備用主機連不上）要等人上網頁才看得到。改為「新出現」的留意項目立即通知一次；
        # 同一項 12 小時內不重複，消失後再出現會再通知。異常（fail）照原規則。
        warns = {f"{i.get('name')}": i.get("detail") for sec in h.get("sections", []) for i in sec.get("items", [])
                 if i.get("status") in ("warn", "unknown")}
        seen = prev_state.get("warn_seen") if isinstance(prev_state.get("warn_seen"), dict) else {}
        new_warns = []
        for name in warns:
            try:
                last = datetime.fromisoformat(seen[name]) if name in seen else None
            except Exception:
                last = None
            if last is None or (now - last).total_seconds() > _HEALTH_WARN_RENOTIFY_SEC:
                new_warns.append(name)
        if new_warns:
            _notify_owner("⚠️ 系統留意事項（新出現，{n} 項）：\n{body}\n（詳見網頁「系統健檢」；12 小時內同一項不重複通知）".format(
                n=len(new_warns), body="\n".join(f"• {k}：{str(warns[k])[:160]}" for k in new_warns[:8])), "warning")
        warn_seen = {k: (now.isoformat() if k in new_warns else seen.get(k, now.isoformat())) for k in warns}
        store.set_meta(_HEALTH_WATCH_KEY, {
            "verdict": verdict, "fail_count": h.get("counts", {}).get("fail", 0),
            "checked_at": now.isoformat(), "warn_seen": warn_seen,
            "last_alert_at": now.isoformat() if should_alert else last_alert})
        logger.info(f"job_health_watch: verdict={verdict} fails={len(fails)} alerted={should_alert}")
        return {"ok": True, "verdict": verdict, "fails": len(fails), "alerted": should_alert, "recovered": recovered,
                "new_warns": new_warns}
    except Exception as e:
        logger.error(f"job_health_watch: {e}", exc_info=True)
        return {"ok": False, "error": str(e)}


def _scheduler_tick():
    try:
        import jobrun
        jobrun.tick()
    except Exception as e:
        logger.warning(f"_scheduler_tick: {e}")


def setup_scheduler():
    if not SCHEDULER_OK: return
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
    scheduler.add_job(job_intraday_snapshot, CronTrigger(hour="9-13", minute="*/5", day_of_week="mon-fri", timezone=TZ_TAIPEI), id="intraday_snapshot", replace_existing=True, max_instances=1, coalesce=True)
    scheduler.add_job(job_final_bars, CronTrigger(hour="13-16", minute="*/10", day_of_week="mon-fri", timezone=TZ_TAIPEI), id="final_bars", replace_existing=True, max_instances=1, coalesce=True)
    scheduler.add_job(job_market_extras, CronTrigger(hour="8,17,21", minute=45, day_of_week="mon-fri", timezone=TZ_TAIPEI), id="market_extras", replace_existing=True, max_instances=1, coalesce=True)
    scheduler.add_job(job_finmind_warm, CronTrigger(hour="8,14,15,16,17,18,20,22", minute=50, day_of_week="mon-fri", timezone=TZ_TAIPEI), id="finmind_warm", replace_existing=True, max_instances=1, coalesce=True)
    # 2026-11-13：研究用官方資料每日快照（盤後 18:40，避開 16:10～17:30 掃描時段）
    scheduler.add_job(job_research_snapshot, CronTrigger(hour=18, minute=40, day_of_week="mon-fri", timezone=TZ_TAIPEI), id="research_snapshot", replace_existing=True, max_instances=1, coalesce=True, misfire_grace_time=3 * 3600)
    scheduler.add_job(job_research_snapshot_boot, "date", run_date=datetime.now(TZ_TAIPEI) + __import__("datetime").timedelta(seconds=300), id="research_snapshot_boot", replace_existing=True)
    scheduler.add_job(job_finmind_warm, "date", run_date=datetime.now(TZ_TAIPEI) + __import__("datetime").timedelta(seconds=90), id="finmind_warm_boot", replace_existing=True)
    scheduler.add_job(job_market_extras, "date", run_date=datetime.now(TZ_TAIPEI) + __import__("datetime").timedelta(seconds=45), id="market_extras_boot", replace_existing=True)
    # 全球市場看板：全球/美股在台灣晚上到清晨才交易，所以不分平日假日、全天每 10 分鐘預熱一次；開機後 75 秒先暖一次。
    scheduler.add_job(job_world_warm, "interval", minutes=10, id="world_warm", replace_existing=True, max_instances=1, coalesce=True)
    # ★ 12/05 稽核 F-06：AI 用量暫存（資料庫暫時讀寫失敗時留在記憶體）每 5 分鐘補寫；沒有暫存時不碰資料庫
    scheduler.add_job(job_llm_usage_flush, "interval", minutes=5, id="llm_usage_flush", replace_existing=True, max_instances=1, coalesce=True)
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
                      max_instances=1, coalesce=True, misfire_grace_time=60)
    scheduler.add_job(job_health_watch, CronTrigger(minute=17, timezone=TZ_TAIPEI), id="health_watch", replace_existing=True, max_instances=1, coalesce=True, misfire_grace_time=1800)
    scheduler.add_job(job_daily_health_report, CronTrigger(hour=8, minute=40, timezone=TZ_TAIPEI), id="daily_health_report", replace_existing=True, max_instances=1, coalesce=True, misfire_grace_time=3600)
    # 2026-12-03 獨立審查：過期登入紀錄（90 天）與回饋（365 天）原本只在有人登入時才清，改成每天固定清一次。
    scheduler.add_job(job_privacy_purge, CronTrigger(hour=3, minute=23, timezone=TZ_TAIPEI), id="privacy_purge", replace_existing=True, max_instances=1, coalesce=True, misfire_grace_time=6 * 3600)
    # ★ 2026-11-29 資料源備援總檢查 A5：週末也健檢（原本週末停機或資料庫爆滿要到週一 09:17 才會知道）
    # ★ 2026-11-05：啟動後檢查是否為交易時段的非預定重啟（OOM），是則主動通知站主。
    scheduler.add_job(job_addon_boot_catchup, "date", run_date=datetime.now(TZ_TAIPEI) + __import__("datetime").timedelta(seconds=360),
                      id="addon_boot_catchup", replace_existing=True)
    scheduler.add_job(job_boot_restart_notice, "date", run_date=datetime.now(TZ_TAIPEI) + __import__("datetime").timedelta(seconds=30), id="boot_restart_notice", replace_existing=True)
    scheduler.add_job(job_econ_warm, "interval", minutes=30, id="econ_warm", replace_existing=True, max_instances=1, coalesce=True)
    scheduler.add_job(job_econ_warm, "date", run_date=datetime.now(TZ_TAIPEI) + __import__("datetime").timedelta(seconds=90), id="econ_warm_boot", replace_existing=True)
    scheduler.add_job(job_warm_instrument, "date", run_date=datetime.now(TZ_TAIPEI) + __import__("datetime").timedelta(seconds=20), id="warm_instrument_boot", replace_existing=True)
    scheduler.add_job(job_rescale_open_once, "date", run_date=datetime.now(TZ_TAIPEI) + __import__("datetime").timedelta(seconds=60), id="rescale_open_once", replace_existing=True)
    scheduler.add_job(job_report_boot_catchup, "date", run_date=datetime.now(TZ_TAIPEI) + __import__("datetime").timedelta(seconds=120), id="report_boot_catchup", replace_existing=True)
    # ★ 2026-11-12：結算與掃描解耦＋被砍掉的掃描自動補跑（見 job_shadow_resolve／job_scan_boot_catchup）
    scheduler.add_job(lambda: job_shadow_resolve("啟動補結算"), "date", run_date=datetime.now(TZ_TAIPEI) + __import__("datetime").timedelta(seconds=210), id="shadow_resolve_boot", replace_existing=True)
    # ★ 2026-12-05 稽核 SYS-10：正式訊號已入帳、推播前被中斷 → 開機約 11 分鐘後對帳並通知站主（見 scanner.check_unpushed_signals）
    scheduler.add_job(job_unpushed_boot_check, "date", run_date=datetime.now(TZ_TAIPEI) + __import__("datetime").timedelta(seconds=660), id="unpushed_boot_check", replace_existing=True)
    scheduler.add_job(job_scan_boot_catchup, "date", run_date=datetime.now(TZ_TAIPEI) + __import__("datetime").timedelta(seconds=240), id="scan_boot_catchup", replace_existing=True)
    scheduler.add_job(lambda: job_shadow_resolve("盤後獨立結算"), CronTrigger(hour=17, minute=25, day_of_week="mon-fri", timezone=TZ_TAIPEI), id="shadow_resolve_daily", replace_existing=True, misfire_grace_time=3600, coalesce=True, max_instances=1)
    scheduler.add_job(job_warm_instrument, "interval", minutes=20, id="warm_instrument", replace_existing=True, max_instances=1, coalesce=True)
    scheduler.add_job(job_positions_warm, CronTrigger(hour="9-13", minute="*/4", day_of_week="mon-fri", timezone=TZ_TAIPEI), id="positions_warm", replace_existing=True, max_instances=1, coalesce=True)
    scheduler.add_job(job_watch_ohlcv_warm_offhours, CronTrigger(hour="7-21", minute="5,25,45", timezone=TZ_TAIPEI), id="watch_ohlcv_warm", replace_existing=True, max_instances=1, coalesce=True)
    scheduler.add_job(job_refresh_universe_if_stale, CronTrigger(hour="15-21", minute=35, day_of_week="mon-fri", timezone=TZ_TAIPEI), id="refresh_universe_stale", replace_existing=True, max_instances=1, coalesce=True)
    # 2026-10-08：各資料是否已更新到應有日期，沒到就只重抓那一種（freshness.py）。
    # 原本只跑 14:00–22:00，過 22:00 就停到隔天早上——證交所 STOCK_DAY_ALL（上市日行情）與期交所三大法人
    # 這兩個官方端點常比別人晚公布（甚至拖到深夜／長假前後），落在這個空窗就要等隔天或靠有人開頁面才補。
    # 改為平日「全天候持續追」：公布／收盤時段（14:00–23:59）每 5 分鐘；其餘時段（含盤中與清晨）每 20 分鐘。
    # job_poll 只有在某項真的落後時才會打官方 API，沒落後時只讀快取／資料庫，成本極低，所以放寬排程很安全。
    # 颱風／天災臨時休市：平日 09:00–21:00 每 15 分鐘自動偵測一次（內部節流＋判定後整天沿用），
    # 另開機後 60 秒先探一次，讓剛啟動的 worker 也盡快知道今天是否休市。
    scheduler.add_job(job_typhoon_watch, CronTrigger(hour="9-21", minute="*/15", day_of_week="mon-fri", timezone=TZ_TAIPEI), id="typhoon_watch", replace_existing=True, max_instances=1, coalesce=True)
    scheduler.add_job(job_typhoon_watch, "date", run_date=datetime.now(TZ_TAIPEI) + __import__("datetime").timedelta(seconds=60), id="typhoon_watch_boot", replace_existing=True)
    scheduler.add_job(job_freshness_poll, CronTrigger(hour="14-23", minute="*/5", day_of_week="mon-fri", timezone=TZ_TAIPEI), id="freshness_poll", replace_existing=True, max_instances=1, coalesce=True)
    scheduler.add_job(job_freshness_poll, CronTrigger(hour="0-13", minute="*/20", day_of_week="mon-fri", timezone=TZ_TAIPEI), id="freshness_poll_offhours", replace_existing=True, max_instances=1, coalesce=True)
    scheduler.add_job(lambda: __import__("freshness").log_summary(force=True), "date",
                      run_date=datetime.now(TZ_TAIPEI) + __import__("datetime").timedelta(seconds=150), id="freshness_boot_log", replace_existing=True)
    scheduler.add_job(job_revenue_watch, CronTrigger(day="1-15", hour="8-23", minute="*/10", timezone=TZ_TAIPEI), id="revenue_watch", replace_existing=True, misfire_grace_time=600, coalesce=True, max_instances=1)
    # ★ 2026-11-30：公告全天、週末都會發（官方 API 只留最新一批），改為每天 24 小時每 15 分鐘巡一次並存檔
    scheduler.add_job(job_news_watch, CronTrigger(minute="*/15", timezone=TZ_TAIPEI), id="news_watch", replace_existing=True,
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
    scheduler.add_job(job_collect_inst, CronTrigger(hour="17,19", minute=40, day_of_week="mon-fri", timezone=TZ_TAIPEI), id="collect_inst", replace_existing=True, misfire_grace_time=3600, coalesce=True, max_instances=1)
    # 2026-11-14 記憶體／磁碟稽核：每週清一次 FinMind 持久快取中 40 天以上沒更新的鍵（之後不可能再被讀到）
    scheduler.add_job(job_prune_ohlcv_hourly, CronTrigger(day_of_week="sun", hour=3, minute=47, timezone=TZ_TAIPEI),
                      id="prune_ohlcv_hourly", replace_existing=True, max_instances=1, coalesce=True, misfire_grace_time=6 * 3600)
    scheduler.add_job(job_prune_finmind_persist, CronTrigger(day_of_week="sun", hour=3, minute=23, timezone=TZ_TAIPEI),
                      id="prune_finmind_persist", replace_existing=True, max_instances=1, coalesce=True, misfire_grace_time=6 * 3600)
    scheduler.add_job(lambda: logger.debug("❤️ 心跳"), "interval", hours=1, id="heartbeat")
    # ★ 2026-11-05：全域排程錯誤告警——任何排程工作拋出未捕捉例外都主動 Telegram 通知站主
    # （_on_job_error 內建去重，30 分鐘同類只一則）。補上「只有自己 try/except 的工作才會通知」的缺口。
    try:
        scheduler.add_listener(_on_job_error, EVENT_JOB_ERROR)
        scheduler.add_listener(_on_job_missed, EVENT_JOB_MISSED)
    except Exception as e:
        logger.warning(f"排程錯誤告警 listener 註冊失敗：{e}")
    scheduler.start()
    logger.info("✅ 排程器已啟動")

# ── Routes ──
@app.route("/")
def index():
    """★ 改用 send_from_directory，完全繞過 Jinja2 解析
    ★ 2026-12-02 Codex 實作規劃 P2：DASH_SPLIT_SHELL=1 時改送「首頁殼」（CSS／主程式拆成帶雜湊、可長期快取的檔案，見 assets.py）；
    未開啟時維持原本整份內嵌版。"""
    try:
        import assets
        if assets.shell_enabled():
            body, etag = assets.page()
            if request.if_none_match and request.if_none_match.contains(etag):
                r = Response(status=304)
                r.set_etag(etag)
                return r
            r = Response(body, mimetype="text/html")
            r.set_etag(etag)
            return r
    except Exception as e:
        logger.warning(f"index: 首頁殼失敗，改送原本內嵌版：{e}")
    try:
        return send_from_directory(TEMPLATE_DIR, "dashboard.html")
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
    r = Response(body, content_type=ctype)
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

def _position_view(r):
    """單筆訊號的生命週期：R倍數、離停損緩衝、持有天數、MAE/MFE、移動停損建議。"""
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
           "entry": entry, "stop": sl, "tp1": r.get("tp1"), "tp2": r.get("tp2"), "tp3": r.get("tp3"),
           "generated_at": r.get("generated_at"), "result": r.get("result"), "status": r.get("status"),
           "pnl_pct": r.get("pnl_pct"), "pnl_twd": r.get("pnl_twd"),
           "sector": r.get("sector"), "risk_twd": r.get("risk_twd"), "risk_pct": r.get("risk_pct"),
           # 單位治本（TS-DATA-001）：一律以明確的 suggested_shares（股）為準，退回歷史遺留的
           # suggested_lots（實存股數）；shares＝股數、lots＝張數（÷1000）
           "shares": (_sh := r.get("suggested_shares") if r.get("suggested_shares") is not None else r.get("suggested_lots")),
           "lots": round((_sh or 0) / 1000, 3) if _sh is not None else None}
    risk = abs(entry - sl) if entry and sl else 0
    out["risk_per_share"] = round(risk, 2)
    try:
        data, idx = _bars_since(r.get("ticker"), gen)
        closes, highs, lows = data.get("closes", []), data.get("highs", []), data.get("lows", [])
        # ★ 2026-12-05 稽核 NEW-08：取不到價格時原本退回進場價，畫面顯示成「損益 0%、距停損正常」。
        # 改為現價留空（前端顯示「—」）、不計算損益／R／距停損／觸停；有價格時附上該價格所屬的日 K 日期。
        last = data.get("current_price") or (closes[-1] if closes else None)
        out["last"] = last
        out["last_date"] = (data.get("dates") or [None])[-1] if last is not None else None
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
        today = (_d.datetime.utcnow() + _d.timedelta(hours=8)).date()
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


def _overview_with_timeout(fn, timeout: float = 20.0):
    """★ 2026-11-29 資料源備援總檢查 A12：市場總覽冷快取時要連多個外部來源（部分沒有熔斷），來源卡住時
    整個 /api/state 會被拖住。加總逾時：超時這一區標成資料錯誤，頁面其他區塊照常回應；背景仍會抓完並寫入快取。"""
    try:
        return _OV_POOL.submit(fn).result(timeout=timeout)
    except _cf.TimeoutError:
        logger.warning(f"api_state: 市場總覽超過 {timeout:.0f} 秒未回應，本次先回傳其餘欄位")
        return {"can_trade": False, "market_status": "data_error", "data_error_reason": "overview_timeout"}
    except Exception as e:
        logger.warning(f"api_state: 市場總覽失敗（{type(e).__name__}），本次先回傳其餘欄位")
        return {"can_trade": False, "market_status": "data_error", "data_error_reason": f"overview_error:{type(e).__name__}"}


import time as _time   # 下方 1600 行附近也會 import；這裡先載入供計時使用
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
            elif isinstance(v, dict):
                fin = v
                break
        if isinstance(fin, dict):
            sent = fin.get("sent")
            n = len(sent) if isinstance(sent, list) else (int(sent) if isinstance(sent, (int, float)) else None)
            return {"date": today, "state": "done", "sent": n, "mode": fin.get("mode"), "at": fin.get("at")}
        hm = now.hour * 60 + now.minute
        st = "pending" if hm < 8 * 60 + 20 else ("running" if hm < 9 * 60 else "missing")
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
        return m
    except Exception:
        return market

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
        market   = _overview_with_timeout(fetch_market_overview)
        _lap("overview")
        session  = get_market_session()
        _lap("session")
        scan_st  = scanner.get_status()
        _lap("scanner_status")
        perf     = store.get_performance_summary()
        _lap("performance_db")
        sys_stat = get_system_status(market)
        _lap("system_status")
        # ★ 新增：2026-09-29——使用者反饋「資料量太少，希望包含重大訊息公告」。
        # fundamentals.fetch_material_news_risk_map() 有 6 小時記憶體快取
        # （見 fundamentals.py），這裡只是讀快取算個數，不會對外重抓，跟
        # /api/diagnostics/quality_and_news 已經在用的呼叫一樣輕量，可以放
        # 進每 30 秒被前端輪詢一次的 /api/state 不會拖慢回應。完整清單另外走
        # /api/material_news（見下方），這裡只回傳數量+狀態給側邊欄徽章用。
        try:
            from fundamentals import fetch_material_news_risk_map, material_news_fetch_ok
            _news_map = fetch_material_news_risk_map()
            news_count = sum(len(v) for v in _news_map.values())
            news_ok = material_news_fetch_ok()
        except Exception as _e:
            logger.warning(f"api_state: material_news 讀取失敗（不影響其餘欄位）: {_e}")
            news_count, news_ok = 0, False
        _lap("material_news")
        active = (scan_st["signals"] or _db_today_signals())[:15]
        _lap("signals_db_fallback")
        hist, audit = store.get_scan_history(5), store.get_meta("last_scan_audit")
        _lap("history_audit")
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
            "win_rate":       perf,
            "system_status":  sys_stat,
            "sentiment_score":market.get("sentiment_score"),            # 缺資料為 None（前端顯示「—」），不補 50
            "sentiment_zh":   market.get("sentiment_zh") or "—",
            "scan_history":   hist,
            "scan_audit":     audit,
            "material_news_count": news_count,
            "material_news_ok":    news_ok,
            "today_final":         today_final,
            # ★ 2026-11-29 資料源備援總檢查 A7：本次回應期間資料庫有讀取失敗 → 勝率、訊號清單等可能是「讀不到」的假空值
            "db_ok":               store.last_read_error_at < _t_req,
        })
        _lap("serialize")
        _state_timing_note(seg, (_pc() - t0) * 1000)
        return resp
    except Exception as e:
        logger.error(f"api_state: {e}"); return jsonify({"error": str(e)}), 500


@app.route("/api/admin/deliveries")
def api_admin_deliveries():
    """★ 2026-12-02 Codex 實作規劃 D1：推播投遞帳本（站主專屬讀取）。?status=unknown 可只看結果不確定的。"""
    try:
        import delivery
        st = request.args.get("status")
        st = st if st in delivery.STATUSES else None
        lim = max(1, min(int(request.args.get("limit", 100) or 100), 500))
        return jsonify({"counts": delivery.counts_by_status(), "rows": delivery.recent(lim, st)})
    except Exception as e:
        logger.warning(f"api_admin_deliveries: {e}")
        return jsonify({"error": "投遞紀錄暫時讀不到"}), 503


@app.route("/api/admin/jobs")
def api_admin_jobs():
    """★ 2026-12-02 Codex 實作規劃 M2：今天關鍵排程的應執行／完成狀態（站主專屬讀取）。"""
    try:
        import jobrun
        st = jobrun.status()
        st["scheduler_tick_min_ago"] = jobrun.tick_age_min()
        return jsonify(st)
    except Exception as e:
        logger.warning(f"api_admin_jobs: {e}")
        return jsonify({"error": "排程紀錄暫時讀不到"}), 503


@app.route("/api/admin/perf")
def api_admin_perf():
    """★ 2026-12-02 Codex 實作規劃 P1：站主看 /api/state 分段耗時（最近 50 筆）與掃描資源觀測。/api/admin/ 為站主專屬讀取路徑。"""
    try:
        from scanner import resource_snapshot
        res = resource_snapshot()
    except Exception:
        res = None
    rec = list(_STATE_TIMING["recent"])
    tot = sorted(r["total_ms"] for r in rec)
    p95 = tot[min(len(tot) - 1, int(0.95 * len(tot)))] if tot else None
    return jsonify({"state_requests": _STATE_TIMING["n"], "state_slow": _STATE_TIMING["slow"], "state_p95_ms_recent": p95,
                    "state_recent": rec[-20:], "uptime_s": int(_time.time() - _PROC_START), "resources": res})


# ── 管理後台（策略學習）：需密碼登入，見 admin_auth.py ──
import admin_auth
app.before_request(admin_auth.guard)
import members
app.register_blueprint(members.bp)
import feedback
app.register_blueprint(feedback.bp)   # 問題回報（會員送出、站主管理）
app.before_request(members.gate)   # 登入牆：登入功能啟用後，/api/* 需登入（沒設 GOOGLE_CLIENT_ID／SECRET 時整個功能關閉）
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


def owner_action(name: str):
    """機主專屬敏感寫入：owner_required（非機主 403）＋審計 log。"""
    def deco(f):
        @_wraps(f)
        def inner(*a, **k):
            # ★ 12/05 稽核 SEC-11：站主寫入動作也要求自訂標頭 X-TS（跨站表單／圖片無法帶），與會員寫入一致
            if request.headers.get("X-TS") != "1":
                return jsonify({"error": "缺少必要的請求標頭"}), 403
            _audit(name)
            return f(*a, **k)
        return members.owner_required(inner)
    return deco


# ════════════════════════════════════════════════
# 基礎防護：健康檢查、安全標頭、頻率限制、錯誤處理
# ★ 新增：2026-10-06（第 1 層地基）
# ════════════════════════════════════════════════
import time as _time
from collections import deque as _deque

_CSP = ("default-src 'self'; "
        "script-src 'self' 'unsafe-inline' https://cdnjs.cloudflare.com; "
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
        "font-src https://fonts.gstatic.com data:; "
        "img-src 'self' data: blob:; connect-src 'self'; "
        "object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'self'")
_RATE = {}                    # ip -> 近 60 秒的請求時間
_RATE_LIMIT = 300             # 每個 IP 每分鐘最多 300 次 /api 請求（網頁一次載入約 20 次）
_ERR_ALERT = {}               # path -> 上次告警時間（15 分鐘內同一路徑只通知一次）


def _client_ip():
    # ★ 2026-10-15 資安稽核 M2：改用可信的最右段（非用戶端可偽造的最左段）當頻率限制鍵。
    xff = request.headers.get("X-Forwarded-For", "")
    return (request.headers.get("CF-Connecting-IP")
            or (xff.split(",")[-1].strip() if xff else "")
            or request.remote_addr or "?")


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
    if request.path.startswith(("/api/", "/auth/")):
        h["Cache-Control"] = "no-store"          # 帶登入狀態的回應不讓瀏覽器或中間代理快取
        h.pop("Server", None)
    if "text/html" in (resp.content_type or ""):
        h.setdefault("Content-Security-Policy", _CSP)
        # 應用殼（dashboard.html）每次都重新驗證，避免瀏覽器用 12 小時舊快取、部署後看不到新版
        h["Cache-Control"] = "no-cache"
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
        final = _rm(f"consensus_done:{today}") or _rm(f"scan_slot_done:{today}:0820")
        if (now.hour, now.minute) >= _HEARTBEAT_FINAL_DUE and not final:
            problems.append("finalize_missing")     # 今天 08:20 正式定案（含 08:55 備援）沒完成
    return {"ok": not problems, "problems": problems, "at": now.isoformat(timespec="seconds"),
            "trading_day": trading, "scheduler_checked_min_ago": age_min, "scheduler_tick_min_ago": tick_min,
            "health_verdict": hw.get("verdict"),
            "finalize_done_today": (bool(final) if trading else None),
            "finalize_mode": (final or {}).get("mode") if isinstance(final, dict) else None,
            "read_errors": read_errors, "calendar_source": cal_src}


@app.route("/api/public/heartbeat")
def public_heartbeat():
    """★ 2026-12-02 Codex 審查 [05][06]：給站外監測（UptimeRobot 等）用的「今天該做的事有沒有做完」。
    /healthz 只代表程序活著；程序活著但排程器停了、或 08:20 正式定案沒完成時，/healthz 仍是 200，站內告警也可能發不出去。
    這裡回 200＝正常；503＝需要處理（problems 列出原因代碼）。只回狀態，不含任何訊號內容、持倉或個資。"""
    body = _heartbeat_snapshot()
    body.pop("read_errors", None)               # 站外監測的回應內容維持修改前的欄位
    body.pop("calendar_source", None)
    problems = body["problems"]
    # 2026-12-03 隱私稽核（使用者：系統有什麼問題只有站主看得到）：站外監測只需要 HTTP 狀態碼（200／503）；
    # 細節（原因代碼、排程器分鐘數）只給站主，或帶 HEARTBEAT_TOKEN 的監測服務（?key=）。
    _tok = os.environ.get("HEARTBEAT_TOKEN", "")
    import hmac as _hm
    if not (_viewer_is_owner() or (_tok and _hm.compare_digest(str(request.args.get("key", "")), _tok))):
        body = {"ok": not problems}
    return jsonify(body), (503 if problems else 200)


@app.route("/manifest.webmanifest")
def manifest():
    import json as _j
    icon = "data:image/svg+xml," + ("%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E%3Crect width='32' height='32' rx='6' fill='%230b1f3a'/%3E%3Cpath d='M6 22l6-8 5 5 9-12' stroke='%23e5484d' stroke-width='3' fill='none' stroke-linecap='round' stroke-linejoin='round'/%3E%3C/svg%3E")
    m = {"name": "台股波段智慧交易系統", "short_name": "台股波段", "start_url": "/", "display": "standalone",
         "background_color": "#0b1f3a", "theme_color": "#0b1f3a", "lang": "zh-TW",
         "icons": [{"src": icon, "sizes": "any", "type": "image/svg+xml", "purpose": "any"}]}
    return (_j.dumps(m, ensure_ascii=False), 200, {"Content-Type": "application/manifest+json; charset=utf-8", "Cache-Control": "public, max-age=86400"})


@app.route("/robots.txt")
def robots_txt():
    return ("User-agent: *\nDisallow: /api/\nAllow: /\nSitemap: " + request.url_root.rstrip("/") + "/sitemap.xml\n", 200, {"Content-Type": "text/plain; charset=utf-8", "Cache-Control": "public, max-age=86400"})


@app.route("/privacy")
@app.route("/terms")
def legal_page():
    """★ 2026-12-03（全站檢視：/terms、/privacy 原本 404）：服務條款與隱私說明獨立頁，版本與登入同意紀錄共用。"""
    from flask import render_template
    import members as _m
    kind = "privacy" if request.path.rstrip("/") == "/privacy" else "terms"
    title = "隱私說明" if kind == "privacy" else "服務條款"
    desc = "台股波段蒐集哪些個人資料、保存多久與如何刪除。" if kind == "privacy" else "台股波段的服務內容、非投資建議聲明與使用規範。"
    html = render_template("legal.html", kind=kind, title=title, desc=desc, ver=_m.TERMS_VERSION,
                           login_days=_m.LOGIN_EVENTS_KEEP_DAYS, fb_years=_m.FEEDBACK_KEEP_DAYS // 365)
    return (html, 200, {"Content-Type": "text/html; charset=utf-8", "Cache-Control": "public, max-age=3600"})


@app.route("/sitemap.xml")
def sitemap_xml():
    base = request.url_root.rstrip("/")
    urls = "".join(f"<url><loc>{base}{p}</loc></url>" for p in ("/", "/terms", "/privacy"))
    body = f'<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{urls}</urlset>'
    return (body, 200, {"Content-Type": "application/xml; charset=utf-8", "Cache-Control": "public, max-age=86400"})


@app.route("/favicon.ico")
def favicon_ico():
    svg = ("<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'><rect width='32' height='32' rx='6' fill='#0b1f3a'/>"
           "<path d='M6 22l6-8 5 5 9-12' stroke='#e5484d' stroke-width='3' fill='none' stroke-linecap='round' stroke-linejoin='round'/></svg>")
    return (svg, 200, {"Content-Type": "image/svg+xml", "Cache-Control": "public, max-age=604800"})


@app.errorhandler(Exception)
def _unhandled(e):
    from werkzeug.exceptions import HTTPException
    if isinstance(e, HTTPException):
        return e
    logger.exception(f"未處理的錯誤 {request.method} {request.path}: {e}")
    try:
        now = _time.time()
        if now - _ERR_ALERT.get(request.path, 0) > 900:
            _ERR_ALERT[request.path] = now
            from telegram_bot import send_alert
            send_alert(f"網站發生未預期錯誤\n{request.method} {request.path}\n{type(e).__name__}: {str(e)[:160]}", "error")
    except Exception:
        pass
    if request.path.startswith("/api/"):
        return jsonify({"error": "伺服器發生錯誤，已通知管理員"}), 500
    return "伺服器發生錯誤", 500


@app.route("/api/admin/status")
def api_admin_status():
    return admin_auth.status()


@app.route("/api/admin/login", methods=["POST"])
def api_admin_login():
    return admin_auth.login()


@app.route("/api/admin/ping", methods=["POST"])
def api_admin_ping():
    return admin_auth.ping()


@app.route("/api/admin/logout", methods=["POST"])
def api_admin_logout():
    return admin_auth.logout()


@app.route("/api/learning")
@members.owner_required
@admin_auth.admin_required
@_shared_cache(60)     # 站主專用、內容與看的人無關；完整重算約 40 秒，1 分鐘內共用同一份（按重新整理最多晚 1 分鐘）
def api_learning():
    try:
        import learning
        return jsonify(learning.build_report())
    except Exception as e:
        logger.error(f"api_learning: {e}", exc_info=True); return jsonify({"error": str(e)}), 500


@app.route("/api/learning/factor_ic")
@members.owner_required
@admin_auth.admin_required
def api_learning_factor_ic():
    """站主：因子增量驗證（Rank IC/ICIR）——量化哪些因子真有預測力、哪些只是重複計分。
    純研究、不改評分；多空分開、附樣本數與 BH-FDR 顯著性。"""
    try:
        import learning
        return jsonify(learning.factor_ic_report())
    except Exception as e:
        logger.error(f"api_learning_factor_ic: {e}", exc_info=True); return jsonify({"error": str(e)}), 500


@app.route("/api/learning/ablation")
@members.owner_required
@admin_auth.admin_required
def api_learning_ablation():
    """站主：因子 ablation——逐一拿掉單一因子重訓，看樣本外淨期望 R 有沒有變差，判斷因子
    值不值得接入正式策略。純研究、walk-forward、多空分開；資料不足時誠實回報 insufficient。"""
    try:
        import learning_model
        direction = (request.args.get("direction") or "buy").strip().lower()
        if direction not in ("buy", "sell"):
            direction = "buy"
        return jsonify(learning_model.factor_ablation(direction=direction))
    except Exception as e:
        logger.error(f"api_learning_ablation: {e}", exc_info=True); return jsonify({"error": str(e)}), 500


@app.route("/api/learning/experiments")
@members.owner_required
@admin_auth.admin_required
def api_learning_experiments():
    """站主：預先登錄的 Challenger 影子實驗（E01 行情濾網、E02 避免追高）。只評估、不改正式訊號、
    不寫設定、不自動升級；探索期與樣本外分開回報，樣本外不足時誠實回 insufficient。"""
    try:
        import experiments
        return jsonify(experiments.report())
    except Exception as e:
        logger.error(f"api_learning_experiments: {e}", exc_info=True); return jsonify({"error": str(e)}), 500


@app.route("/api/learning/backfill_champion_r", methods=["POST"])
@members.owner_required
@admin_auth.admin_required
def api_learning_backfill_champion_r():
    """站主：一次性回填 champion_r（Shadow 雙軌上線前就結案的候選）。只用真實訊號價位＋真實歷史
    K 棒重算，缺資料留 NULL、不猜；不改其他欄位；冪等可重跑。純研究、不碰 Champion。"""
    try:
        import shadow
        return jsonify(shadow.backfill_champion_r())
    except Exception as e:
        logger.error(f"api_learning_backfill_champion_r: {e}", exc_info=True); return jsonify({"error": str(e)}), 500


@app.route("/api/learning/score_calibration")
@members.owner_required
@admin_auth.admin_required
def api_learning_score_calibration():
    """站主：分數↔淨R 校準——規則分數提高有沒有換到更好的淨 R（Spearman＋分桶，多空分開）。
    純研究、不改評分；排除退化(bad_risk)列、誠實揭露樣本數。"""
    try:
        import learning
        return jsonify(learning.score_calibration())
    except Exception as e:
        logger.error(f"api_learning_score_calibration: {e}", exc_info=True); return jsonify({"error": str(e)}), 500


@app.route("/api/learning/train")
@members.owner_required
@admin_auth.admin_required
def api_learning_train():
    """站主：用已累積 shadow 資料訓練暖啟動勝率模型並回報評估（交叉驗證 AUC vs 規則基準、
    十分位勝率/平均 R、重要特徵）。只訓練＋評估＋存模型係數，不改即時訊號。"""
    if request.headers.get("X-TS") != "1":      # 2026-12-03 資安稽核：會寫入資料的動作要求自訂標頭（擋跨站觸發）
        return jsonify({"error": "需要由網站按鈕觸發"}), 403
    try:
        import learning_model
        out = learning_model.train_and_eval()
        if out.get("ok"):
            logger.info(f"勝率模型訓練：n={out['n']} AUC={out.get('model_auc')} "
                        f"基準(規則分數)={out.get('baseline_auc_rule_score')} 提升={out.get('auc_lift')}")
        else:
            logger.info(f"勝率模型訓練略過：{out.get('reason')}（n={out.get('n')}）")
        return jsonify(out)
    except Exception as e:
        logger.error(f"api_learning_train: {e}", exc_info=True); return jsonify({"error": str(e)}), 500


@app.route("/api/learning/backup")
@members.owner_required
@admin_auth.admin_required
def api_learning_backup_now():
    """站主：立即執行一次策略學習資料備份並寄送（Gmail 優先，未設 SMTP 退回 Telegram）。
    用於「現在先備份」；每月 1 號仍會自動執行。回報就緒度與送出管道。"""
    if request.headers.get("X-TS") != "1":      # 2026-12-03 資安稽核：會寄出資料的動作要求自訂標頭（擋跨站觸發）
        return jsonify({"error": "需要由網站按鈕觸發"}), 403
    try:
        import shadow
        ov = shadow.overview() or {}
        meta = ov.get("meta") or {}
        res = job_learning_backup(send=True, force=True)
        notes = {"gmail": "已寄到 Gmail。", "telegram": "Gmail 未寄出（或未設定），已改送站主 Telegram。",
                 "failed": "Gmail 與 Telegram 都沒有送達，請看站主告警。", "busy": "剛剛已經在備份，請 1 分鐘後再試。",
                 "none": "目前沒有資料可備份。", "skipped": "本月已備份完成。", "error": "備份過程出錯，請看站主告警。"}
        return jsonify({"ok": res in ("gmail", "telegram", "skipped"), "result": res,
                        "total": meta.get("total"), "first_d": meta.get("first_d"), "last_d": meta.get("last_d"),
                        "channel": res if res in ("gmail", "telegram") else None,
                        "note": notes.get(res, "備份結果不明，請看伺服器日誌。")})
    except Exception as e:
        logger.error(f"api_learning_backup_now: {e}", exc_info=True); return jsonify({"error": str(e)}), 500


@app.route("/api/learning/compete")
@members.owner_required
@admin_auth.admin_required
def api_learning_compete():
    """站主：多模型競賽——同一批 shadow 資料、同一套時序 walk-forward，比較多種特徵組合／
    正則強度，產出排行榜。只評估比較，不改 champion、不自動晉升（維持暫停自動進化）。"""
    if request.headers.get("X-TS") != "1":      # 2026-12-03 資安稽核：會寫入競賽紀錄，要求自訂標頭
        return jsonify({"error": "需要由網站按鈕觸發"}), 403
    try:
        import learning_model
        out = learning_model.run_competition()
        return jsonify(out)
    except Exception as e:
        logger.error(f"api_learning_compete: {e}", exc_info=True); return jsonify({"error": str(e)}), 500


@app.route("/api/learning/models")
@members.owner_required
@admin_auth.admin_required
def api_learning_models():
    """站主：模型版本管理——列出歷次訓練的版本摘要與排行榜（依 out-of-fold AUC）。"""
    try:
        import learning_model
        return jsonify(learning_model.list_model_versions())
    except Exception as e:
        logger.error(f"api_learning_models: {e}", exc_info=True); return jsonify({"error": str(e)}), 500


@app.route("/api/learning/explain")
@members.owner_required
@admin_auth.admin_required
def api_learning_explain():
    """站主：AI 決策解釋——用現行 champion 模型解釋最近一筆 shadow 訊號的各特徵貢獻。"""
    try:
        import learning_model
        return jsonify(learning_model.explain_latest())
    except Exception as e:
        logger.error(f"api_learning_explain: {e}", exc_info=True); return jsonify({"error": str(e)}), 500


@app.route("/api/learning/challengers")
@members.owner_required
@admin_auth.admin_required
def api_learning_challengers():
    """站主：半自動挑戰者評估（方案 B）——Purged+Embargo walk-forward＋獨立 holdout，排名並給
    「是否建議晉升」。只評估，不自動晉升、不影響即時訊號。"""
    try:
        import learning_model
        return jsonify(learning_model.run_challengers())
    except Exception as e:
        logger.error(f"api_learning_challengers: {e}", exc_info=True); return jsonify({"error": str(e)}), 500


@app.route("/api/learning/promote", methods=["POST"])
@members.owner_required
@admin_auth.admin_required
def api_learning_promote():
    """站主手動採用某挑戰者為新 champion（方案 B）。需通過資料關卡才會寫入；champion 僅供 shadow
    平行記錄與解釋，不影響即時訊號。CSRF：需 X-TS 標頭。"""
    if request.headers.get("X-TS") != "1":
        return jsonify({"error": "請求來源不正確"}), 403
    try:
        import learning_model
        data = request.get_json(silent=True) or {}
        cid = (data.get("config_id") or "").strip()
        if not cid:
            return jsonify({"error": "config_id 必填"}), 400
        out = learning_model.promote_champion(cid)
        return jsonify(out), (200 if out.get("ok") else 400)
    except Exception as e:
        logger.error(f"api_learning_promote: {e}", exc_info=True); return jsonify({"error": "採用失敗"}), 500


@app.route("/api/admin/shadow")
@members.owner_required
@admin_auth.admin_required
def api_admin_shadow():
    try:
        import shadow
        return jsonify(shadow.overview())
    except Exception as e:
        logger.error(f"api_admin_shadow: {e}", exc_info=True); return jsonify({"error": str(e)}), 500


@app.route("/api/diagnostics/inst_raw")
@members.owner_required
@admin_auth.admin_required
def api_diagnostics_inst_raw():
    """站主專用：檢視最新一日 inst_daily 原始存檔（法人張數加總＋前 N 檔），
    用來人工核對張數口徑是否正確。預設前 20 檔，可用 ?top=N 調整（上限 100）。"""
    try:
        from state_store import store
        top = request.args.get("top", type=int) or 20
        top = max(1, min(int(top), 100))
        return jsonify(store.get_inst_raw_debug(top))
    except Exception as e:
        logger.error(f"api_diagnostics_inst_raw: {e}", exc_info=True)
        return jsonify({"error": str(e)}), 500


@app.route("/api/admin/tools", methods=["GET"])
@members.owner_required
@admin_auth.admin_required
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
        import resource
        out["memory_mb"] = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1)  # Linux: KB→MB
    except Exception: pass
    try:
        if scheduler:
            for j in scheduler.get_jobs():
                nr = getattr(j, "next_run_time", None)
                out["jobs"].append({"id": j.id, "next": nr.strftime("%Y-%m-%d %H:%M") if nr else None})
    except Exception: pass
    return jsonify(out)


@app.route("/api/admin/tools", methods=["POST"])
@members.owner_required
@admin_auth.admin_required
def api_admin_tools_run():
    """站主一鍵維運動作。都是對既有功能的包裝，不改資料、可重複執行。"""
    if request.headers.get("X-TS") != "1":
        return jsonify({"error": "請求來源不正確"}), 403
    action = str((request.get_json(silent=True) or {}).get("action") or "")
    import data_fetcher as _df
    try:
        if action == "clear_cache":
            n = len(_df._cache)
            _df._cache_clear_all()
            return jsonify({"ok": True, "msg": f"已清除記憶體快取 {n} 筆（下次查詢會重抓最新）"})
        if action == "refresh_universe":
            from stock_universe import refresh_universe_daily
            threading.Thread(target=refresh_universe_daily, daemon=True).start()
            return jsonify({"ok": True, "msg": "已在背景重抓上市＋上櫃品種清單"})
        if action == "warm_finmind":
            threading.Thread(target=job_finmind_warm, daemon=True).start()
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
                logger.warning(f"resolve_shadow strategies: {_e}")
            return jsonify({"ok": True, "msg": _msg})
        if action == "scan":
            from scanner import scanner
            if scanner.is_scanning:
                return jsonify({"ok": False, "msg": "目前已有掃描在進行中"})
            threading.Thread(target=lambda: job_daily_scan(force=True), daemon=True).start()
            return jsonify({"ok": True, "msg": "已開始全市場掃描（背景執行，完成後會更新訊號）"})
        return jsonify({"error": "未知的動作"}), 400
    except Exception as e:
        logger.error(f"api_admin_tools_run {action}: {e}", exc_info=True)
        return jsonify({"error": str(e)}), 500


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


@app.route("/api/admin/challenger")
@members.owner_required
@admin_auth.admin_required
def api_admin_challenger():
    try:
        import challenger
        return jsonify({"upload_enabled": challenger.upload_enabled(), "strategies": challenger.summary()})
    except Exception as e:
        logger.error(f"api_admin_challenger: {e}", exc_info=True); return jsonify({"error": str(e)}), 500


@app.route("/api/admin/challenger/export.csv")
@members.owner_required
@admin_auth.admin_required
def api_admin_challenger_export():
    try:
        import challenger
        from flask import Response
        st = (request.args.get("strategy") or "").strip().lower() or None
        body, n = challenger.export_csv(st)
        fn = f"challenger_{st or 'all'}_{datetime.now().strftime('%Y%m%d')}.csv"
        return Response(body, mimetype="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="{fn}"', "X-Rows": str(n)})
    except Exception as e:
        logger.error(f"api_admin_challenger_export: {e}", exc_info=True); return jsonify({"error": str(e)}), 500


@app.route("/api/admin/shadow/export.csv")
@members.owner_required
@admin_auth.admin_required
def api_admin_export():
    try:
        import shadow
        from flask import Response
        kind = request.args.get("kind") or None
        status = request.args.get("status") or None
        if kind == "selection":       # ★ 2026-11-29：最後一層挑選紀錄
            body, n = shadow.export_selection_csv()
            fn = f"shadow_selection_{datetime.now().strftime('%Y%m%d')}.csv"
            return Response(body, mimetype="text/csv; charset=utf-8",
                            headers={"Content-Disposition": f'attachment; filename="{fn}"', "X-Rows": str(n)})
        if kind not in (None, "candidate", "rejected", "control", "matched") or status not in (None, "pending", "closed"):
            return jsonify({"error": "參數錯誤"}), 400
        body, n = shadow.export_csv(kind, status)
        fn = f"shadow_{kind or 'all'}_{status or 'all'}_{datetime.now().strftime('%Y%m%d')}.csv"
        return Response(body, mimetype="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="{fn}"', "X-Rows": str(n)})
    except Exception as e:
        logger.error(f"api_admin_export: {e}", exc_info=True); return jsonify({"error": str(e)}), 500


@app.route("/api/health")
def api_health():
    try:
        import health
        return jsonify(health.run_health())
    except Exception as e:
        logger.error(f"api_health: {e}"); return jsonify({"error": str(e)}), 500


@app.route("/api/admin/health_watch")
@members.owner_required
@admin_auth.admin_required
def api_admin_health_watch():
    """站主：健檢主動告警的最近狀態；?run=1 可立即跑一次健檢（異常時會依節流規則發 Telegram，供測試）。"""
    try:
        from state_store import store
        if request.args.get("run") == "1":
            if request.headers.get("X-TS") != "1":     # 2026-12-03 資安稽核：會發告警的動作要求自訂標頭
                return jsonify({"error": "需要由網站按鈕觸發"}), 403
            return jsonify({"ran": True, "result": job_health_watch(),
                            "state": store.get_meta(_HEALTH_WATCH_KEY)})
        return jsonify({"ran": False, "state": store.get_meta(_HEALTH_WATCH_KEY),
                        "note": "每交易日 09:17／13:17／17:17（台北）自動健檢；異常會主動 Telegram 通知站主。"})
    except Exception as e:
        logger.error(f"api_admin_health_watch: {e}", exc_info=True); return jsonify({"error": "無法讀取健檢狀態"}), 500


@app.route("/api/admin/notify_prefs", methods=["GET", "POST"])
@members.owner_required
@admin_auth.admin_required
def api_admin_notify_prefs():
    """站主：通知偏好細化（只影響逐檔訊號推播，不影響每日總結報告）。
    GET 回目前設定；POST（需 X-TS）更新 {min_grade:A/B/C, direction:all/buy/sell, watchlist_only:bool}。"""
    from state_store import store
    default = {"min_grade": "C", "direction": "all", "watchlist_only": False}
    if request.method == "POST":
        if request.headers.get("X-TS") != "1":
            return jsonify({"error": "請求來源不正確"}), 403
        data = request.get_json(silent=True) or {}
        mg = data.get("min_grade"); d = data.get("direction")
        prefs = {"min_grade": mg if mg in ("A", "B", "C") else "C",
                 "direction": d if d in ("all", "buy", "sell") else "all",
                 "watchlist_only": bool(data.get("watchlist_only"))}
        store.set_meta("notify_prefs", prefs)
        _audit("notify_prefs_update")
        return jsonify({"ok": True, "prefs": prefs})
    return jsonify(store.get_meta("notify_prefs") or default)


@app.route("/api/admin/backup/verify", methods=["POST"])
@members.owner_required
@admin_auth.admin_required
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
        rec = ops_center.backup_record(res, _time.time())
        try:
            res["recorded"] = bool(store.set_meta(ops_center.BACKUP_VERIFY_KEY, rec))
        except Exception as e:
            logger.warning(f"backup verify record: {e}")
            res["recorded"] = False
        ops_center.clear_cache()               # 維運中心下次刷新就看到這次結果
        return jsonify(res)
    except Exception as e:
        logger.error(f"api_admin_backup_verify: {e}", exc_info=True); return jsonify({"error": "還原驗證失敗"}), 500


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
    return ctx


@app.route("/api/admin/ops")
@members.owner_required
@admin_auth.admin_required
def api_admin_ops():
    """2026-12-04 站主維運中心：8 張卡片集中顯示服務、排程、資料庫、資安、模型、資料品質、測試、部署狀態。
    只讀記憶體與資料庫，整段在「不對外連線」模式下執行；20 秒內重複刷新共用同一份結果，同時刷新只算一次。"""
    try:
        import ops_center
        return jsonify(ops_center.snapshot(_ops_context))
    except Exception as e:
        logger.warning(f"api_admin_ops: {e}")
        return jsonify({"error": "維運中心暫時讀不到"}), 503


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
            g("單日新增上限", f"{MAX_DAILY_RISK*100:.1f}%", "當日所有『新』單的風險總和上限（與組合硬上限語意不同）"),
            g("組合硬上限", f"{MAX_PORTFOLIO_RISK*100:.0f}%", "所有進行中部位『最壞同時停損』總和的硬上限，超過即暫停新單、不動既有部位"),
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
               "風控三上限（單筆預算／單日新增／組合硬上限）語意不同、各頁一律引用同一來源、不各自硬編。"
               "要調整請先和我討論依據（需有足夠的結案樣本），再改程式碼部署。"})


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
    evs = store.get_events(limit=lim, public_only=not owner)
    if not owner:
        for e in evs:
            e.pop("id", None)          # 全站流水號的缺號會透露中間有幾則私人通知
        # 2026-12-03 使用者：會員的通知中心＝全站市場公告＋「自己」自選股的重大訊息（依本人清單即時篩，不寫入共用通知表）
        _own = _member_own_codes()
        evs = sorted(evs + _member_watch_news_events(codes=_own) + _member_watch_move_events(_own),
                     key=lambda e: e.get("ts") or "", reverse=True)[:lim]
    for e in evs:                                   # 舊紀錄「停利一＋停損」顯示為「停利一＋保本出場」（資料庫原文不改）
        if e.get("kind") == "result":
            e["title"] = relabel_exit_text(e.get("title"), e.get("body"))
    return jsonify({"events": evs})


@app.route("/api/world")
def api_world():
    """首頁全球市場看板（指數期貨／全球指數／商品／外匯／債券）。讀快取，由排程預熱。"""
    try:
        from data_fetcher import fetch_world_board
        return jsonify(fetch_world_board())
    except Exception as e:
        logger.warning(f"api_world: {e}")
        return jsonify({"error": str(e)}), 500


@app.route("/api/econ-calendar")
def api_econ_calendar():
    """首頁美國財經日曆（FMP＋FRED，兩者結合）。讀快取，由排程預熱；未設金鑰回 status=no_source。"""
    try:
        import econ_calendar
        return jsonify(econ_calendar.fetch_economic_calendar())
    except Exception as e:
        logger.warning(f"api_econ_calendar: {e}")
        return jsonify({"error": str(e)}), 500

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
    j = request.get_json(silent=True) or {}
    t = (j.get("ticker") or request.args.get("ticker") or "").strip()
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


def _account_aggregates(views, balance):
    """★ 2026-11-11 LIVE02：帳戶概況聚合，把多單資產與空單名目分開，不混為「淨權益」。
    - 多單：買進＝持有資產，佔用現金（成本）；long_market_value＝現價市值。
    - 空單：賣空＝名目曝險/負債方向，不佔用買進現金（保證金另計，本系統未模擬）；
      short_notional＝現價名目，不計入持股市值，也不從可用現金扣除。
    - cash_available＝帳戶資金−多單成本（空單名目不佔現金）。
    - unrealized_pnl／cur_risk 皆依方向正確計算。"""
    long_mv = short_notional = long_cost = short_entry_notional = 0.0
    unreal = cur_risk = 0.0
    n_long = n_short = 0
    # ★ 2026-12-05 稽核 NEW-08：任一部位取不到現價 → 依現價計算的合計（市值、空單名目、未實現損益、目前風險）
    # 留空，不拿進場價代替；成本與檔數照算。price_missing＝取不到現價的檔數。
    missing = sum(1 for p in views if p.get("last") is None)
    # ★ 2026-12-05 稽核 RISK-02：缺停損價 → 目前風險未知（原本多單會算成整個市值、空單算成 0），合計留空
    no_stop = sum(1 for p in views if not p.get("stop"))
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
        unreal += ((last - entry) if buy else (entry - last)) * sh
        cur_risk += max(0.0, ((last - stop) if buy else (stop - last))) * sh
    return {
        "long_market_value": None if missing else round(long_mv, 0),
        "short_notional": None if missing else round(short_notional, 0),
        "long_cost": round(long_cost, 0),
        "short_entry_notional": round(short_entry_notional, 0),
        "cash_available": round(balance - long_cost, 0) if balance else None,
        "unrealized_pnl": None if missing else round(unreal, 0),
        "cur_risk": None if (missing or no_stop) else round(cur_risk, 0),
        "n_long": n_long, "n_short": n_short,
        "price_missing": missing, "stop_missing": no_stop,
    }


# 2026-12-04 速度：前端有 8 處會讀 /api/positions（角標、總覽、部位頁…），一開頁常同時打好幾次；
# 實測 12/04 11:40 兩個同時的請求各花 6.9／7.3 秒（每筆部位各查一次日 K，盤中快取 5 分鐘到期就要重抓）。
# protect 的回應快取（20 秒、站主與會員分開）只在第一個請求算完後才生效，同時進來的請求仍各算一次。
# 改成同時進來的請求只算一次、結果共用 15 秒（站主與會員共用同一份計算；站主本金欄位仍由 members.scrub_private
# 逐次移除）。價格來源本身就是 5 分鐘快取的日 K，多十幾秒不改變資料新鮮度等級。
_POS_TTL = 15.0
_POS_CACHE = {"at": 0.0, "data": None}
_POS_LOCK = threading.Lock()


@app.route("/api/positions")
def api_positions():
    if _POS_CACHE["data"] is not None and _time.time() - _POS_CACHE["at"] < _POS_TTL:
        return jsonify(_POS_CACHE["data"])
    with _POS_LOCK:                                   # 同時進來的請求排隊等第一個算完，直接共用結果
        if _POS_CACHE["data"] is not None and _time.time() - _POS_CACHE["at"] < _POS_TTL:
            return jsonify(_POS_CACHE["data"])
        try:
            data = _positions_payload()
        except Exception as e:
            # ★ 12/05 Codex 審查：資料庫讀不到時原本回空清單（200）且快取 30 秒 → 會員看到「目前沒有進行中的訊號」。
            # 改回 503、不快取，前端顯示「載入失敗」
            logger.error(f"api_positions: 持倉資料讀取失敗: {e}")
            return jsonify({"error": "持倉資料暫時讀不到", "code": "positions_unreadable"}), 503
        _POS_CACHE.update(at=_time.time(), data=data)
    return jsonify(data)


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
    _all = list(open_rows) + list(closed[:30])
    with _cf.ThreadPoolExecutor(max_workers=6, thread_name_prefix="posview") as _ex:
        _views = list(_ex.map(_position_view, _all))
    open_views = _views[:len(open_rows)]
    return {"open": open_views,
            "closed": _views[len(open_rows):],
            "account": _account_aggregates(open_views, ACCOUNT_BALANCE_TWD),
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
            return jsonify({"error": "持倉資料暫時讀不到", "code": "positions_unreadable"}), 503   # 12/05：不可當成沒有持倉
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
        return jsonify(paper.paper_report(limit=500))
    except Exception as e:
        logger.error(f"api_paper: {e}", exc_info=True)
        return jsonify({"error": "無法計算 Paper 帳戶"}), 500


@app.route("/api/autopsy")
def api_autopsy():
    from state_store import store
    rows = store.get_recent_signals(limit=100, days_back=60)
    sl = [r for r in rows if r.get("result") == "sl"]
    cases = [_autopsy_one(r) for r in sl[:20]]
    agg = {}
    for c in cases:
        for t in c["tags"]: agg[t["tag"]] = agg.get(t["tag"], 0) + 1
    closed = [r for r in rows if r.get("result") not in ("pending", None, "unfilled")]   # 未成交不算出場紀錄
    _lp = [float(r["pnl_pct"]) for r in sl if isinstance(r.get("pnl_pct"), (int, float)) and r["pnl_pct"] < 0]
    return jsonify({"cases": cases, "tag_counts": agg, "stop_count": len(sl), "closed_count": len(closed),
                    "avg_loss_pct": (sum(_lp) / len(_lp)) if _lp else None, "avg_loss_n": len(_lp),
                    "total_signals": len(rows),
                    "note": "樣本偏小時（已結案 < 20 筆）統計僅供參考，不宜據此過度調參。"})


@app.route("/api/fundamentals/<code>")
def api_fundamentals(code: str):
    try:
        from fund_score import build_fundamental_profile
        return jsonify(build_fundamental_profile(code.split(".")[0], deep=request.args.get("deep") == "1"))
    except Exception as e:
        logger.error(f"api_fundamentals: {e}"); return jsonify({"error": str(e)}), 500

# ★ 2026-11-11 LIVE13：現金殖利率異常上限。台股正常現金殖利率罕見 >15%，超過多為資料問題
# （除權息基準／面額變更／拆分／幣別／單位錯置）。顯示層隔離：標示待核對、不當高殖利率、
# 不進「高殖利率」篩選。2026-11-12 使用者核准後計分面同步隔離（fund_score._valuation），
# 門檻常數移到 config.YIELD_ANOMALY_PCT（入 Champion 變更控管），此處引用同一來源。
from config import YIELD_ANOMALY_PCT


@app.route("/api/fundamentals_radar")
def api_fundamentals_radar():
    """營收動能榜：不看 K 線，直接用月營收＋估值在全市場找基本面轉強的公司。"""
    try:
        from fundamentals import fetch_monthly_revenue_map, fetch_valuation_map
        from fund_score import _growth, _valuation
        from state_store import store
        kind = request.args.get("kind", "growth")
        rev = fetch_monthly_revenue_map(); val = fetch_valuation_map()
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
            pe, y = v.get("pe"), v.get("yield_pct")
            try: pe = float(pe) if pe not in (None, "", "-") else None
            except Exception: pe = None
            try: y = float(y) if y not in (None, "", "-") else None
            except Exception: y = None
            # ★ LIVE13：殖利率異常（>15%）隔離——不得當作高殖利率條件（顯示仍保留原值並標示待核對）
            y_anom = (y is not None and y > YIELD_ANOMALY_PCT)
            y_ok = (y if (y is not None and not y_anom) else None)
            ok = False
            if kind == "growth":  ok = yoy >= 20 and (cum is None or cum >= 10)
            elif kind == "accel": ok = yoy >= 15 and cum is not None and (yoy - cum) >= 8 and (mom is None or mom > 0)
            elif kind == "value": ok = yoy > 0 and pe is not None and 0 < pe <= 15 and (y_ok or 0) >= 4
            elif kind == "all": ok = True   # 2026-10-28 基本面雷達（Design 定稿）：前端自行套用六種預設篩選
            if not ok: continue
            g = _growth(r, []); vv = _valuation(v)
            lite = round((g["got"] + (vv["got"] if vv else 0)) / (g["max"] + (vv["max"] if vv else 0)) * 100) if g else None
            rows.append({"code": code, "name": r.get("name"), "sector": r.get("sector_name"), "period": r.get("period"),
                         "revenue_yi": round(amt / 100000, 1), "yoy": yoy, "mom": mom, "cum_yoy": cum,
                         "pe": pe, "yield": y, "yield_anomaly": y_anom, "score": lite, "has_signal": code in sig_codes})
        # ★ LIVE13：value 排序改用已隔離異常的 yield（異常值不得把自己排到高殖利率榜首）
        def _sort_key(x):
            yv = x.get("yield")
            yv = None if (yv is not None and yv > YIELD_ANOMALY_PCT) else yv
            return ((x.get("score") or 0), (x.get("yoy") if kind != "value" else yv) or 0)
        rows.sort(key=_sort_key, reverse=True)
        return jsonify({"kind": kind, "count": len(rows), "rows": rows[:(3000 if kind == "all" else 60)],   # ★ 2026-12-02：all 原上限 400，前端各條件只能在前 400 檔裡篩，「符合 N 檔」失真
                        "yield_anomaly_pct": YIELD_ANOMALY_PCT})
    except Exception as e:
        logger.error(f"api_fundamentals_radar: {e}"); return jsonify({"error": str(e)}), 500

@app.route("/api/news/watch")
def api_news_watch():
    """我的持倉／觀察清單／今日訊號相關的最新公告（含非負面）。
    ★ 2026-12-03 自選股隱私：站主看自己的追蹤清單；其他會員只看自己的自選股＋公開的有效訊號，看不到站主加了哪些。"""
    try:
        from fundamentals import fetch_all_news_rows_with_status
        # 2026-12-03 使用者：「自選股的部分，你要去偵測看誰的自選股是什麼，而去公告什麼」——會員只看自己的自選股
        codes = _watched_codes() if _viewer_is_owner() else _member_own_codes()
        all_rows, source_ok = fetch_all_news_rows_with_status()
        rows = [r for r in all_rows if r["code"] in codes]
        rows.sort(key=lambda r: (r.get("date", ""), r.get("time", "")), reverse=True)
        # ★ 2026-11-29 資料源備援總檢查 A8：回傳來源狀態，讓前端區分「來源讀不到」與「今天沒有公告」
        return jsonify({"codes": sorted(codes), "news": rows[:40], "source_ok": bool(source_ok)})
    except Exception as e:
        return jsonify({"error": str(e)}), 500

def _news_row_ts(r) -> str:
    """官方重大訊息日期（民國 1151202）與時間（142320）→ UTC ISO，給通知中心排序與未讀判斷；格式不對回空字串。"""
    a, t = str(r.get("date") or ""), str(r.get("time") or "").zfill(6)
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
        from fundamentals import fetch_all_news_rows_with_status
        rows, _ok = fetch_all_news_rows_with_status()
        out = []
        for r in rows:
            if r.get("code") in codes:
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
    """目前登入會員「自己的」自選股代號（全部分組）。經會員模組的本人公告端點取得（只依目前登入者查詢），
    任何錯誤或非 200 一律回空集合（寧可少給，不猜）。"""
    try:
        rv = app.view_functions["members.my_watch_news"]()
        resp, status = (rv[0], rv[1] if len(rv) > 1 and isinstance(rv[1], int) else None) if isinstance(rv, tuple) else (rv, None)
        if (status or getattr(resp, "status_code", 200)) != 200:
            return set()
        j = resp.get_json(silent=True) or {}
        return {str(c) for c in (j.get("codes") or []) if c}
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
        for r in fresh[:10]:
            tag = _NEWS_LEVEL_ZH.get(r["level"], "")
            tk = r["code"] + (".TWO" if r["market"] == "上櫃" else ".TW")
            store.add_event("news", f"{r['name']}（{r['code']}）{r['category']}", r["subject"][:120], tk)
            try:
                from telegram_bot import send_alert
                send_alert(f"{tag} 自選股重大訊息｜{r['name']}（{r['code']}，{r['market']}）\n"
                           f"【{r['category']}】{r['subject'][:200]}\n{r['date']} {r['time'][:5]}",
                           "warning" if r["level"] == "high" else "info", web_event=False, private=True)
            except Exception as e:
                logger.warning(f"job_news_watch TG: {e}")
        if res["new"]:
            logger.info(f"job_news_watch: 新公告 {len(res['new'])} 則")   # 不記自選股命中數（可對照推回清單）
        if datetime.now(TZ_TAIPEI).strftime("%H:%M") < "00:16":
            material_news.prune()
        _watch_flag_alerts(codes, _fx)
    except Exception as e:
        logger.error(f"job_news_watch: {e}", exc_info=True)
        _job_failed("job_news_watch", e)


def _watch_flag_alerts(codes, fx=None):
    """★ 2026-11-30：自選股（與有效訊號）新被列入處置／注意／變更交易／暫停交易／停資停券時，推 Telegram 並說明原因。
    以「代號＋警示類別＋期間」為一個事件，同一事件只推一次；第一次啟用只建檔不推（避免把既有名單一次推出）。
    名單來源見 members.flag_details（皆為證交所／櫃買中心官方名單）。"""
    try:
        import market_extras
        import members as _mb
        from stock_universe import BLACKLIST_CODES
        from state_store import store
        # 呼叫端已先讀好就沿用；否則照常讀取（不論清單是否為空，共用旗標更新時間不可透露站主清單是否為空）
        if fx is None:
            fx = market_extras.get_flags() or {}
        if not codes or not fx.get("date"):
            return
        seen = set(store.get_meta("watch_flags_seen", []) or [])
        first = not store.get_meta("watch_flags_seeded")
        names = {}
        for k in ("twse_disposal", "otc_disposal", "twse_attention", "otc_attention"):
            for c, v in (fx.get(k) or {}).items():
                names.setdefault(c, v.get("name") or "")
        fresh = []
        for c in sorted(codes):
            for f in _mb.flag_details(c, fx, BLACKLIST_CODES):
                key = f"{c}|{f['key']}|{f.get('period', '')}"
                if key not in seen:
                    seen.add(key)
                    fresh.append((c, f))
        store.set_meta("watch_flags_seen", sorted(seen)[-800:])
        if first:
            store.set_meta("watch_flags_seeded", {"at": datetime.now(TZ_TAIPEI).isoformat(), "n": len(fresh)})
            return
        from telegram_bot import send_alert
        for c, f in fresh[:10]:
            nm = names.get(c) or ""
            msg = (f"{'🚨' if f['level'] == 'fail' else '⚠️'} 自選股警示｜{nm}（{c}）列入「{f['label']}」"
                   + (f"\n期間：{f['period']}" if f.get("period") else "")
                   + (f"\n原因：{f['reason']}" if f.get("reason") else "")
                   + (f"\n措施：{f['measures']}" if f.get("measures") else ""))
            store.add_event("risk", f"{nm}（{c}）列入{f['label']}", (f.get("reason") or "")[:120], c)
            send_alert(msg, "warning", web_event=False, private=True)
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
        seen = set(store.get_meta("rev_seen", []) or [])
        for r in changed:
            if r["code"] not in codes:
                continue
            key = f"{r['code']}|{r['period']}"
            if key in seen:
                continue
            seen.add(key)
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
        store.set_meta("rev_seen", list(seen)[-400:])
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


@app.route("/api/material_news")
@_shared_cache(60)
def api_material_news():
    """★ 新增：2026-09-29——公開版「重大訊息公告」清單，給前端獨立面板用。
    跟 /api/diagnostics/quality_and_news 不同：這裡把 code 解析成公司名稱、
    攤平成單一時間序列 list 並依日期排序，前端不用自己再組資料結構。
    資料源見 fundamentals.py：TWSE OpenAPI t187ap04_L（上市公司重大訊息），
    只保留主旨命中負面關鍵字的筆數（見 MATERIAL_NEWS_NEGATIVE_KEYWORDS），
    僅涵蓋上市（無對應的上櫃公開資料源）。"""
    try:
        from fundamentals import fetch_material_news_risk_map, material_news_fetch_ok
        from stock_universe import build_universe
        news_map = fetch_material_news_risk_map()
        ok = material_news_fetch_ok()
        name_map = {}
        try:
            for s in build_universe():
                name_map[s.get("code", "")] = s.get("name", "")
        except Exception as _e:
            logger.warning(f"api_material_news: build_universe 讀取失敗，名稱將以代號代替: {_e}")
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
                })
        items.sort(key=lambda x: x.get("date", ""), reverse=True)
        return jsonify({
            "ok": ok,
            "count": len(items),
            "items": items[:80],
            "source": "TWSE OpenAPI t187ap04_L · 僅上市公司，近期揭露（非全歷史）",
        })
    except Exception as e:
        logger.error(f"api_material_news: {e}")
        return jsonify({"error": str(e), "ok": False, "count": 0, "items": []}), 500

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
    signals   = store.get_recent_signals(limit=limit * 2)
    if direction: signals = [s for s in signals if s.get("direction") == direction]
    if sector:    signals = [s for s in signals if s.get("sector") == sector]
    signals = [_live06_pnl_view(s) for s in signals[:limit]]
    return jsonify({"signals": signals, "count": len(signals)})


@app.route("/api/explain/signal")
def api_explain_signal():
    """AI 解釋訊號（#5）：把某檔訊號的評分依據翻成白話。code 指定代號，否則取最近一筆。
    純規則整理、不接外部 LLM、不虛構數字；供訊號卡「為什麼？」展開使用。"""
    from state_store import store
    import explain as _explain
    code = (request.args.get("code") or "").strip()
    signals = store.get_recent_signals(limit=60)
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
    signals = [s for s in store.get_recent_signals(limit=60, days_back=2)
               if tpe_date_of(s.get("generated_at")) == _today]
    try:
        from data_fetcher import fetch_market_overview
        mo = fetch_market_overview()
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
    return jsonify(_explain.daily_summary_text(signals, mo, {"scanned": scanned}))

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
        import strategy_version as _sv
        ov = _ss.overview()
        champ = {"strategy_version": _sv.strategy_version(), "config_version": _sv.config_hash()[:12]}
        try:
            from risk_manager import risk_basis as _rb
            champ["effective_at"] = (_rb() or {}).get("effective_at")
        except Exception:
            champ["effective_at"] = None
        import time as _t
        return jsonify({"ok": True, "champion": champ, "shadow": ov,
                        "as_of": _t.strftime("%Y-%m-%d %H:%M:%S"),
                        "compare_caveat": "正式 Champion 與影子策略『不可直接比較』：Champion 是實際發出並線上運行的"
                        "策略；影子策略僅離線記錄假想單、未接線上。表中 avg_champion_r 是把各策略選股用 Champion "
                        "同一套出場規則結算的『共同量尺』淨 R，不是各策略自有出場的績效，也不等於 Champion 本身的"
                        "線上績效（見績效頁）。樣本期間與筆數不同者更不可比。"})
    except Exception as e:
        logger.error(f"api_strategy_shadow: {e}", exc_info=True); return jsonify({"ok": False, "error": str(e)}), 500


@app.route("/api/regime")
@_shared_cache(60)     # ★ 2026-12-03（SRE）：原本每次約 1 秒重算；內容與看的人無關
def api_regime():
    """市場狀態 baseline（趨勢／波動／流動性，可解釋規則）。研究/顯示用，不接線上決策。"""
    try:
        import regime
        return jsonify(regime.regime_snapshot())
    except Exception as e:
        logger.error(f"api_regime: {e}", exc_info=True); return jsonify({"ok": False, "error": str(e)}), 500


@app.route("/api/market")
def api_market():
    try:
        from data_fetcher import fetch_market_overview
        return jsonify(_market_for_display(fetch_market_overview()))   # ★ 2026-12-03：與 /api/state 同一套顯示保護
    except Exception as e: return jsonify({"error": str(e)}), 500

@app.route("/api/index/history")
@_shared_cache(120)     # 2026-12-04：每日收盤序列；同時進來的請求只算一次（實測兩個並行請求各 8 秒）
def api_index_history():
    """★ 新增：2026-10-23——總覽頁「加權指數走勢」面積圖。只用 TWSE 官方加權指數
    每日收盤（MI_5MINS_HIST），不估算、不補值；抓不到就回 ok=false 讓前端顯示原因。"""
    try:
        months = int(request.args.get("months", 12) or 12)
    except (TypeError, ValueError):
        months = 12
    from data_fetcher import index_months_bucket
    months = index_months_bucket(months)       # ★ 2026-12-03：只允許固定幾種月數
    try:
        from data_fetcher import twse_index_history, twse_market_value
        pts = twse_index_history(months)
        try:
            val = twse_market_value(2)   # 成交金額（元），只補近兩個月，其餘留 None
        except Exception:
            val = {}
        import data_fetcher as _df
        _mm = _df._index_missing_months(pts, max(1, min(months, 24))) if pts else []   # 由同一份序列算，不會配錯
        return jsonify({"ok": bool(pts), "months": max(1, min(months, 24)),
                        "missing_months": [f"{m[:4]}-{m[4:]}" for m in _mm],     # 官方暫時查不到的月份（前端斷線並註明）
                        "source": "臺灣證券交易所（加權指數每日開高低收、市場成交金額）",
                        "series": [{"d": d, "o": o, "h": h, "l": l, "c": c, "v": val.get(d)} for d, o, h, l, c in pts]})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e), "series": []}), 500

@app.route("/api/market/turnover")
@_shared_cache(120)     # 2026-12-04：每日成交統計；同時進來的請求只算一次
def api_market_turnover():
    """2026-10-28 市場總覽／市場環境（Design 定稿）：上市每日成交金額、股數、筆數（TWSE FMTQIK），近兩個月，舊到新。"""
    try:
        from data_fetcher import twse_market_stats
        st = twse_market_stats(2)
        return jsonify({"ok": bool(st), "source": "臺灣證券交易所 FMTQIK（上市）",
                        "days": [{"d": k, **st[k]} for k in sorted(st)]})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e), "days": []}), 500


@app.route("/api/universe")
def api_universe():
    try:
        from stock_universe import build_universe, get_sector_count
        universe = build_universe()
        return jsonify({"count": len(universe), "sectors": get_sector_count()})
    except Exception as e: return jsonify({"error": str(e)}), 500

@app.route("/api/market/breadth")
@_shared_cache(30)
def api_market_breadth():
    """使用者要求「市場總覽頁」，這裡是漲跌家數/漲跌停家數，資料來自
    stock_universe.get_market_breadth()（用 build_full_universe() 既有快取
    算，不額外打 API，涵蓋全部上市＋上櫃股票，不受掃描池200張門檻限制——見
    該函式 2026-09-29 修正說明）。附上 data_sources 讓使用者能核對資料來源
    與更新時間（使用者要求要能明確看到資料來源正確性）。"""
    try:
        from stock_universe import get_market_breadth, get_universe_data_meta
        result = get_market_breadth()
        result["data_sources"] = get_universe_data_meta()
        try:
            result["pool"] = _scan_pool_breadth()
        except Exception as e:
            logger.warning(f"_scan_pool_breadth: {e}")
        return jsonify(result)
    except Exception as e: return jsonify({"error": str(e)}), 500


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
    latest = max(d for d, c in _cnt.items() if c >= 0.5 * max(_cnt.values()))
    up = down = flat = lu = ld = n = stale = 0
    for t, rows in data.items():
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


@app.route("/api/market/sectors")
def api_market_sectors():
    """產業當日漲跌排行，同樣用 build_full_universe() 既有快取算，見
    stock_universe.get_sector_performance()。"""
    try:
        from stock_universe import get_sector_performance, get_universe_data_meta
        return jsonify({"sectors": get_sector_performance(), "data_sources": get_universe_data_meta()})
    except Exception as e: return jsonify({"error": str(e)}), 500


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
    return {"code": s.get("code"), "name": s.get("name"), "sector": s.get("sector") or "", "market": s.get("market"),
            "close": c, "change_pct": s.get("change_pct"), "volume_lots": int(v),
            "value_yi": round(val / 1e8, 2), "value_est": est, "is_etf": bool(s.get("is_etf"))}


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
                     "leader": {"code": lead["code"], "name": lead["name"], "chg": lead["change_pct"]},
                     "laggard": {"code": lag["code"], "name": lag["name"], "chg": lag["change_pct"]}})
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


@app.route("/api/market/rankings")
@_shared_cache(30)
def api_market_rankings():
    """排行榜（漲幅／跌幅／成交金額／成交量，上市＋上櫃分開）＋產業熱度（每產業平均漲跌、領漲股、成交金額占比）。
    全部由 build_full_universe() 既有快取算出，不額外打外部 API。"""
    try:
        from stock_universe import build_live_universe, get_universe_data_meta, dominant_quote_key, quote_phase
        uni0 = [s for s in build_live_universe() if s.get("close") and not s.get("no_trade_today") and not s.get("no_trade_date")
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
            val = lambda s: _rk_value(s)[0]
            out[mk] = {
                "gain": [_rk_row(s) for s in sorted(liquid, key=lambda s: -s["change_pct"])[:20]],
                "loss": [_rk_row(s) for s in sorted(liquid, key=lambda s: s["change_pct"])[:20]],
                # 成交量未知或為 0 的列不上成交值／成交量榜（Codex 第 3 輪）
                "value": [_rk_row(s) for s in sorted([x for x in L if (x.get("volume_lots") or 0) > 0], key=lambda s: -val(s))[:20]],
                "volume": [_rk_row(s) for s in sorted([x for x in L if (x.get("volume_lots") or 0) > 0], key=lambda s: -(s.get("volume_lots") or 0))[:20]],
                "n": len(L), "date": mk_date.get(mk), "phase": mk_phase.get(mk),
                "excluded": sum(1 for s in uni0 if s.get("market") == mk) - len(L),   # 因日期或行情階段不同而未列入的檔數
                "live_time": max((s.get("live_time") or "" for s in L), default="") or None if mk_phase.get(mk) == "intraday" else None,
            }
        heat, sectors, vol_unknown = _rk_sector_tables(uni)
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
                h_m, s_m, vu_m = _rk_sector_tables(Lm)
                by_mk[mk] = {"date": mk_date.get(mk), "phase": mk_phase.get(mk), "heat": h_m, "sectors": s_m,
                             "share_vol_unknown": vu_m}
        return jsonify({"date": mk_date.get("TSE") if same else None, "phase": mk_phase.get("TSE") if same else None,
                        "dates": mk_date, "phases": mk_phase, "dates_mismatch": not same,
                        "markets": out, "heat": heat, "sectors": sectors, "share_vol_unknown": vol_unknown if same else None,
                        "sectors_by_market": by_mk,
                        "data_sources": get_universe_data_meta()})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/market/inst-rank")
def api_market_inst_rank():
    """三大法人買賣超排行（T86，僅上市）。資料量大，與主排行分開載入。"""
    try:
        from data_fetcher import fetch_institutional_flow, inst_status
        from stock_universe import build_live_universe
        flow = fetch_institutional_flow() or {}
        meta = inst_status() or {}
        px = {s.get("code"): s for s in build_live_universe()}
        rows = []
        for code, v in flow.items():
            u = px.get(code) or {}
            if u.get("is_etf") or not u.get("close"):
                continue
            rows.append({"code": code, "name": v.get("name") or u.get("name"), "sector": u.get("sector") or "",
                         "close": u.get("close"), "change_pct": u.get("change_pct"),
                         "foreign": v.get("foreign_net", 0), "trust": v.get("trust_net", 0), "total": v.get("total_net", 0)})
        top = lambda k, rev: sorted(rows, key=lambda r: r[k], reverse=rev)[:20]
        # 2026-12-04 財經觀察員 #13：收盤價／漲跌取自即時母體，日期可能晚於 T86（13:30～約 16:00 之間是不同天），
        # 另外回傳股價日期，前端與法人日期不同時分開標示。
        from collections import Counter
        _pd = Counter((px.get(r["code"]) or {}).get("quote_date") for r in rows if (px.get(r["code"]) or {}).get("quote_date"))
        px_date = _pd.most_common(1)[0][0] if _pd else None
        return jsonify({"date": meta.get("date"), "px_date": px_date, "n": len(rows),
                        "foreign_buy": top("foreign", True), "foreign_sell": top("foreign", False),
                        "trust_buy": top("trust", True), "trust_sell": top("trust", False)})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


import threading as _th
_INST_FLOW_CACHE = {"t": 0, "v": None, "lock": _th.Lock()}


@app.route("/api/market/inst-flow")
def api_market_inst_flow():
    """全體法人資金流向（像股市同學會）：全市場（上市）三大法人逐日淨買賣超加總。
    資料來源為我們每日累積的 T86 全市場逐股明細，於此依交易日加總，單位為「張」，
    不另外推估金額（避免與價格換算產生的誤差）。另附最新一日 BFI82U 官方外資
    買賣『金額』作為對照（金額與張數本就是兩種口徑，分開標示、不混用）。"""
    import time as _t
    _c = _INST_FLOW_CACHE
    if _c["v"] is not None and _t.time() - _c["t"] < 300:
        return jsonify(_c["v"])
    with _c["lock"]:
        if _c["v"] is not None and _t.time() - _c["t"] < 300:
            return jsonify(_c["v"])
        try:
            from state_store import store
            days = _inst_flow_mark_partial(store.get_market_inst_flow(limit=60))   # 新到舊
            # 2026-12-03（第三方複測 M1）：累積不足 n 個交易日、或中間缺一天時，「n 日合計」留空，
            # 不把 2 天的加總標成 5 日；沒有資料時單日也留空，不寫成 0 張（與研究頁同一規則）
            def _sum(key, n):
                return _inst_window_sum(days, n, key)
            headline = {k: {"d1": days[0][k] if days else None, "sum5": _sum(k, 5), "sum20": _sum(k, 20)}
                        for k in ("foreign", "trust", "dealer", "total")}
            # 官方 BFI82U 三大法人買賣金額（最新一日，金額口徑；與上方張數並列顯示，供規模對照）
            foreign_amt = None
            try:
                from data_fetcher import fetch_foreign_total_flow
                ft = fetch_foreign_total_flow() or {}
                if ft.get("net_buy_twd") is not None:
                    foreign_amt = {"date": ft.get("date"), "net_buy_twd": ft.get("net_buy_twd"),
                                   "amounts": ft.get("amounts")}   # {foreign,trust,dealer,total} 元，官方非估算
            except Exception:
                pass
            resp = {"days": days, "headline": headline, "latest_date": days[0]["date"] if days else None,
                    "n_days": len(days), "foreign_amount": foreign_amt,
                    "source": "證交所 T86 全市場（上市）三大法人買賣超，依交易日加總（單位：張）。自營商含外資自營商（＝合計−外資−投信）"}
            _c["v"] = resp; _c["t"] = _t.time()
            return jsonify(resp)
        except Exception as e:
            return jsonify({"error": str(e)}), 500


_INST_SECTOR_CACHE = {"t": 0, "v": None, "key": None, "lock": _th.Lock()}


@app.route("/api/market/inst-flow-sectors")
def api_market_inst_flow_sectors():
    """法人資金流向板塊圖：把已累積的全市場（上市）T86 逐股三大法人買賣超，近 days 日
    依「產業板塊」加總，看三大法人的錢流進／流出哪些板塊（單位：張）。
    外資／投信直接加總；自營商＝三大法人合計 − 外資 − 投信（與 T86 定義一致，不臆測）。
    產業分類取自官方上市產業別（查無分類者歸「其他」，不納入板塊圖，避免雜訊）。"""
    import time as _t
    try:
        days = int(request.args.get("days", 5))
    except Exception:
        days = 5
    days = max(1, min(days, 20))
    _c = _INST_SECTOR_CACHE
    if _c["v"] is not None and _c["key"] == days and _t.time() - _c["t"] < 300:
        return jsonify(_c["v"])
    with _c["lock"]:
        if _c["v"] is not None and _c["key"] == days and _t.time() - _c["t"] < 300:
            return jsonify(_c["v"])
        try:
            from state_store import store
            from stock_universe import build_full_universe
            dates = store.get_inst_dates(limit=days)      # 新到舊
            if not dates:
                resp = {"days": days, "dates": [], "latest_date": None, "unit": "張", "sectors": [],
                        "note": "尚未累積足夠的三大法人（T86）資料"}
                _c.update(t=_t.time(), v=resp, key=days)
                return jsonify(resp)
            min_date = min(dates)
            rows = store.get_inst_since(min_date)
            sect = {s["code"]: (s.get("sector") or "其他") for s in build_full_universe()}
            agg = {}
            for r in rows:
                sec = sect.get(r["code"], "其他")
                a = agg.setdefault(sec, {"foreign": 0, "trust": 0, "total": 0, "codes": set()})
                a["foreign"] += int(r.get("foreign_net") or 0)
                a["trust"] += int(r.get("trust_net") or 0)
                a["total"] += int(r.get("total_net") or 0)
                a["codes"].add(r["code"])
            sectors = []
            for sec, v in agg.items():
                if sec == "其他" or len(v["codes"]) < 3:      # 分類不明或樣本太少不畫，避免誤導
                    continue
                sectors.append({"sector": sec, "foreign": v["foreign"], "trust": v["trust"],
                                "dealer": v["total"] - v["foreign"] - v["trust"], "total": v["total"],
                                "n": len(v["codes"])})
            sectors.sort(key=lambda x: x["foreign"], reverse=True)   # 以外資淨額排序（主力資金流向）
            resp = {"days": days, "dates": dates, "latest_date": dates[0], "unit": "張",
                    "n_sectors": len(sectors), "sectors": sectors,
                    "source": "證交所 T86 全市場（上市）三大法人買賣超，依產業板塊加總（單位：張）。產業別取自官方上市分類。"}
            _c.update(t=_t.time(), v=resp, key=days)
            return jsonify(resp)
        except Exception as e:
            return jsonify({"error": str(e)}), 500


@app.route("/api/market/inst-streak")
def api_market_inst_streak():
    """外資／投信連續買超、賣超排行（依累積的多日資料計算；僅上市、不含 ETF）。"""
    import time as _t
    _c = _INST_STREAK_CACHE
    if _c["v"] is not None and _t.time() - _c["t"] < 120:
        return jsonify(_c["v"])
    with _c["lock"]:
        if _c["v"] is not None and _t.time() - _c["t"] < 120:
            return jsonify(_c["v"])
        resp = _inst_streak_compute()
        if "error" in resp:
            return jsonify(resp), 500
        _c["v"] = resp; _c["t"] = _t.time()
        return jsonify(resp)


import threading as _th
_INST_STREAK_CACHE = {"t": 0, "v": None, "lock": _th.Lock()}


def _inst_streak_compute():
    try:
        from state_store import store
        from stock_universe import build_full_universe
        dates = store.get_inst_dates(limit=30)            # 新到舊
        if not dates:
            return {"days": 0, "dates": [], "msg": "尚未累積資料"}
        rows = store.get_inst_since(dates[-1])
        by = {}
        for r in rows:
            by.setdefault(r["code"], {})[r["trade_date"]] = r
        px = {s.get("code"): s for s in build_full_universe()}
        out = []
        for code, dd in by.items():
            u = px.get(code) or {}
            if u.get("is_etf") or not u.get("close"):
                continue
            rec = {"code": code, "name": u.get("name") or next(iter(dd.values())).get("name"),
                   "sector": u.get("sector") or "", "close": u.get("close"), "change_pct": u.get("change_pct")}
            for key, tag in (("foreign_net", "f"), ("trust_net", "t")):
                seq = [(dd.get(d) or {}).get(key, 0) or 0 for d in dates]      # 新到舊，缺日視為 0
                sign = 1 if seq[0] > 0 else -1 if seq[0] < 0 else 0
                n = 0; cum = 0
                if sign:
                    for v in seq:
                        if (v > 0) == (sign > 0) and v != 0:
                            n += 1; cum += v
                        else:
                            break
                rec[tag + "_streak"] = n * sign
                rec[tag + "_cum"] = cum
                rec[tag + "_5d"] = sum(seq[:5])
                rec[tag + "_today"] = seq[0]
            out.append(rec)
        def top(tag, sign):
            c = [r for r in out if r[tag + "_streak"] * sign >= 2]
            c.sort(key=lambda r: (abs(r[tag + "_streak"]), abs(r[tag + "_cum"])), reverse=True)
            return c[:30]
        return {"days": len(dates), "dates": dates[:5], "latest": dates[0],
                "foreign_buy": top("f", 1), "foreign_sell": top("f", -1),
                "trust_buy": top("t", 1), "trust_sell": top("t", -1)}
    except Exception as e:
        return {"error": str(e)}


@app.route("/api/quote/<code>")
def api_quote(code):
    """單一檔盤中即時報價（官方：證交所 MIS；備援：富果）。抓不到就明講抓不到，不拿舊資料充數。"""
    try:
        import realtime
        from stock_universe import build_full_universe
        c = code.split(".")[0].upper()
        mk = None
        for s in build_full_universe():
            if s.get("code") == c:
                mk = s.get("market"); break
        q = realtime.get_quote(c, mk)
        if not q:
            _b = {"ok": False, "code": c, "error": "即時報價暫時抓不到"}
            if _viewer_is_owner():
                _b["status"] = realtime.status()      # 來源健康與斷路器狀態只給站主
            return jsonify(_b), 200
        q["ok"] = True
        q["market_open"] = realtime.market_open()
        return jsonify(q)
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


def _scan_batch_kind(a: dict):
    """公開首頁用：這批掃描屬於哪一場（盤後初掃／晚間複掃／夜間複掃／清晨複掃／盤前定案）。
    掃描稽核有記 slot 就用；舊紀錄依完成時間推定（各場掃描約 15–20 分鐘完成），推定時標 inferred。"""
    names = {"1630": "盤後初掃", "1830": "晚間複掃", "2200": "夜間複掃", "0600": "清晨複掃", "0820": "盤前定案"}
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
    names = {"0600": "清晨複掃", "0820": "盤前定案", "1630": "盤後初掃", "1830": "晚間複掃", "2200": "夜間複掃"}
    for dd in range(0, 10):
        day = (now + _td(days=dd)).replace(hour=0, minute=0, second=0, microsecond=0)
        if not freshness.is_trading_day(day):
            continue
        for slot in ("0600", "0820", "1630", "1830", "2200"):
            at = day.replace(hour=int(slot[:2]), minute=int(slot[2:]))
            if at > now:
                return {"slot": slot, "name": names[slot], "at": at.strftime("%Y-%m-%dT%H:%M:00+08:00")}
    return None


@app.route("/api/public/summary")
@_shared_cache(30)
def api_public_summary():
    """2026-10-28 未登入首頁（Design 定稿 Main.dc.html）用：只公開彙總數字，不含任何個股名稱或價位。
    掃描漏斗（全市場→預篩→通過→初步候選→最終訊號）、最近一次盤前定案（含備援）、加權指數近 20 日開高低收、
    風控設定、下一次排程。多數讀快取；加權日線快取未命中時會向證交所取數。
    2026-12-02 起不回傳績效（使用者要求未登入頁移除規則追蹤結果）。"""
    out = {"ok": True}
    try:
        out["next_scan"] = _next_scan_info()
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
                       "batch": _scan_batch_kind(a), "data_date": a.get("expected_bar_date"),
                       "universe": _ok(a.get("universe")), "examined": _ok(a.get("examined")), "passed": _ok(a.get("passed")),
                       "found": _ok((h or {}).get("signals_found")), "sent": _ok((h or {}).get("signals_sent")),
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
        out["scan"] = {"error": True}; logger.warning(f"public summary scan: {e}")   # 讀取失敗，與「沒有紀錄」分開
    # ★ 2026-12-02（Codex 首頁複審）：08:55 備援定案不寫掃描稽核，漏斗看不到 → 另外公開「最近一次盤前定案」的
    #   場次日、方式（例行／備援）與正式訊號檔數（只有數字，不含個股）。讀不到就是 None，不拿漏斗的數字代替。
    try:
        out["final"] = _latest_final_public()
    except Exception as e:
        out["final"] = {"error": True}; logger.warning(f"public summary final: {e}")   # 讀取失敗≠沒有定案
    try:   # 還沒有掃描紀錄時，涵蓋標的改用上市櫃完整清單檔數（已快取）
        from stock_universe import build_full_universe
        out["listed"] = len(build_full_universe() or [])
    except Exception:
        out["listed"] = None
    # ★ 2026-12-02 使用者：未登入頁移除規則追蹤結果 → 公開摘要不再回傳績效（登入後的績效頁不受影響）
    try:
        from data_fetcher import twse_index_history
        out["index"] = [{"d": d, "o": o, "h": h, "l": l, "c": c} for d, o, h, l, c in twse_index_history(2)][-20:]
    except Exception as e:
        out["index"] = []; logger.warning(f"public summary index: {e}")
    try:
        # ★ 2026-11-11 LIVE03：改用風控三上限的單一事實來源（單筆/單日新增/組合硬上限各自命名、不混用）。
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


@app.route("/api/public/research-snapshots")
def api_public_research_snapshots():
    """2026-11-13：研究用官方資料快照清單（只列中繼資料）。內容全為證交所／櫃買中心／集保的公開資料
    （政府資料開放授權），不含任何使用者或訊號資訊。"""
    try:
        import research_archive
        lim = max(1, min(int(request.args.get("limit", 500)), 2000))
        rows = research_archive.index(lim)
        if not _viewer_is_owner():
            # 2026-12-03 隱私稽核：抓取失敗列與原始錯誤字串屬系統狀態，只給站主；公開清單只列可下載的成功快照
            rows = [{k: v for k, v in r.items() if k != "error"} for r in rows if (r.get("status") or "ok") == "ok"]
        return jsonify({"ok": True, "license": "政府資料開放授權條款；來源：臺灣證券交易所、證券櫃檯買賣中心、臺灣集中保管結算所",
                        "snapshots": rows})
    except Exception as e:
        logger.error(f"api_public_research_snapshots: {e}")
        return jsonify({"ok": False}), 500


@app.route("/api/public/research-snapshots/<int:snap_id>")
def api_public_research_snapshot(snap_id):
    """單一快照的原始內容（與來源抓到的位元組完全相同）。"""
    try:
        import research_archive
        body, src = research_archive.content(snap_id)
        if body is None:
            return jsonify({"ok": False, "error": "not_found"}), 404
        mt = "text/csv; charset=utf-8" if src.startswith("tdcc") else "application/json; charset=utf-8"
        return Response(body, mimetype=mt.split(";")[0], headers={"Content-Type": mt})
    except Exception as e:
        logger.error(f"api_public_research_snapshot: {e}")
        return jsonify({"ok": False}), 500


@app.route("/api/public/pulse")
def api_public_pulse():
    """未登入首頁用：只公開加權指數的最近快照與當日走勢（唯讀、讀快取、不打外部來源）。其餘資料都要登入。"""
    try:
        import realtime, time as _t
        from state_store import store
        snap = store.get_meta("intraday_snapshot") or {}
        idx = snap.get("indices") or {}
        src, snap_time = "intraday_snapshot", snap.get("time")
        if not any((v or {}).get("price") for v in idx.values()):
            idx = store.get_meta("index_last") or {}            # 即時來源失敗時退回最後一次成功的指數
            src, snap_time = "index_last", None                 # 備援時不沿用快照時間
        name = "TAIEX" if "TAIEX" in idx else next(iter(idx), None)
        v = idx.get(name) or {}
        cur = store.get_meta("index_intraday") or {}
        today = realtime.now_tpe().strftime("%Y-%m-%d")
        series = (cur.get("series") or {}).get(name, []) if cur.get("date") == today else []
        prev = v.get("prev_close")
        price = v.get("price")
        vdate = v.get("date")
        # ★ 2026-10-28：收盤後以證交所官方當日收盤為準（盤中快照可能停在最後一次輪詢，例如 10:30），
        # 避免側欄／首頁顯示的加權指數與總覽 K 線的官方收盤不一致。
        price_type = "snapshot"                                   # 盤中或備援快照；官方收盤取到才改 official_close
        if not realtime.market_open() and name == "TAIEX":
            try:
                from data_fetcher import twse_index_history
                pts = twse_index_history(1) or []
                if pts and pts[-1][0] >= (vdate or ""):
                    vdate, price = pts[-1][0], pts[-1][4]
                    prev = pts[-2][4] if len(pts) > 1 else prev
                    price_type, src, snap_time = "official_close", "twse_MI_5MINS_HIST", None
            except Exception:
                pass
        chg = round(price - prev, 2) if price is not None and prev else None
        pct = round(chg / prev * 100, 2) if chg is not None and prev else None
        from data_fetcher import get_market_session
        sess = get_market_session()
        return jsonify({"ok": bool(v), "name": name, "price": price, "prev": prev, "chg": chg, "pct": pct,
                        "date": vdate, "price_type": price_type, "source": src,
                        "as_of": (v.get("time") or snap_time) if price_type == "snapshot" else None,
                        "series": series[-80:], "market_open": realtime.market_open(),
                        "session": sess.get("session"), "session_zh": sess.get("session_zh")})
    except Exception:
        return jsonify({"ok": False})


# ★ 新增：2026-10-16——每日盤前／盤後市場報告（登入後可看，見 reports.py）。
@app.route("/api/report/<kind>")
@members.login_required
def api_report(kind):
    if kind not in ("premarket", "postmarket"):
        return jsonify({"error": "unknown report"}), 404
    try:
        import reports, re as _re
        d = request.args.get("date", "")
        d = d if _re.fullmatch(r"\d{4}-\d{2}-\d{2}", d or "") else None
        rep = reports.get_report(kind, date=d)
        if request.args.get("with_dates") == "1":
            try:
                dates = reports.list_report_dates(kind)
            except Exception:
                dates = []
        else:
            dates = None
        if not rep:
            if dates is not None:
                return jsonify({"ok": False, "report": None, "dates": dates,
                                "msg": "這一天沒有報告（盤前約每日 08:35、盤後約 21:35 自動產生）"})
            return jsonify({"ok": False, "report": None,
                            "msg": "報告尚未產生（盤前約每日 08:35、盤後約 21:35 自動產生）"})
        out = {"ok": True, "report": rep}
        if dates is not None:
            out["dates"] = dates
        return jsonify(out)
    except Exception as e:
        logger.error(f"api_report({kind}): {e}", exc_info=True)
        return jsonify({"ok": False, "error": "報告載入失敗"}), 500


@app.route("/api/report/<kind>/rebuild", methods=["POST"])
@owner_action("report_rebuild")
def api_report_rebuild(kind):
    """站主專用：立即重建報告（不必等排程），方便驗證與補發。"""
    if kind not in ("premarket", "postmarket"):
        return jsonify({"error": "unknown report"}), 404
    try:
        import reports
        rep = reports.build_report(kind)
        return jsonify({"ok": True, "report": rep})
    except Exception as e:
        logger.error(f"api_report_rebuild({kind}): {e}", exc_info=True)
        return jsonify({"ok": False, "error": "報告重建失敗"}), 500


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


@app.route("/api/stock_report/<code>")
@members.login_required
def api_stock_report(code):
    code = (code.split(".")[0] or "").strip()
    if not code.isdigit():
        return jsonify({"ok": False, "error": "代號格式不正確"}), 400
    try:
        import reports
        rep = reports.get_stock_report(code)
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
                logger.warning(f"api_stock_report 代號檢查失敗（照常產生）：{_e}")
            if not _report_build_quota():
                return jsonify({"ok": False, "error": "產生次數已達上限，請稍後再試"}), 429
            if not _RPT_BUILD_SEM.acquire(blocking=False):
                return jsonify({"ok": False, "error": "目前有其他報告正在產生，請稍候 1～2 分鐘再試"}), 429
            try:
                rep = reports.build_stock_report(code)
            finally:
                _RPT_BUILD_SEM.release()
        if not rep:
            return jsonify({"ok": False, "report": None, "msg": "尚未產生，點『產生 AI 財報整理』即可"})
        return jsonify({"ok": True, "report": rep})
    except Exception as e:
        logger.error(f"api_stock_report({code}): {e}", exc_info=True)
        return jsonify({"ok": False, "error": "財報整理產生失敗"}), 500


def _snap_time_label(at):
    if not at:
        return None
    import realtime
    t = datetime.fromtimestamp(at, realtime.TZ)
    return t.strftime("%H:%M") if t.date() == realtime.now_tpe().date() else f"{t.month}/{t.day} {t:%H:%M}"


@app.route("/api/intraday/overview")
def api_intraday_overview():
    """盤中市場總覽：指數、漲跌家數、漲跌停家數，皆來自最近一次官方即時快照；超過 10 分鐘就標示過期。"""
    try:
        import realtime, time as _t
        from state_store import store
        snap = store.get_meta("intraday_snapshot") or {}
        at = snap.get("at")
        age = round(_t.time() - at) if at else None
        today = realtime.now_tpe().strftime("%Y-%m-%d")
        idx = snap.get("indices") or {}
        from stock_universe import snap_is_final
        final = bool(at and snap_is_final(snap, _t.time()))
        fresh = bool(at and age is not None and age <= 600 and any((v or {}).get("date") == today for v in idx.values()))
        if final and any((v or {}).get("date") == today for v in idx.values()):
            fresh = True
        return jsonify({"ok": bool(snap), "fresh": fresh, "final": final, "age_secs": age, "market_open": realtime.market_open(),
                        "indices": idx, "breadth": snap.get("breadth"), "n_ok": snap.get("n_ok"),
                        "n_req": snap.get("n_req"), "completeness": snap.get("completeness"),
                        "coverage": realtime.snap_quality(snap) if snap else None,
                        "n_stock_req": snap.get("n_stock_req"), "n_stock_today": snap.get("n_stock_today"),
                        # 取樣時間；快照不是今天的就連日期一起顯示（跨日沿用的舊快照不能看起來像今天）
                        "snap_time": _snap_time_label(at),
                        "snap_today": (datetime.fromtimestamp(at, realtime.TZ).date() == realtime.now_tpe().date()) if at else None,
                        "quality": snap.get("quality")})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.route("/api/intraday/series")
def api_intraday_series():
    """當日指數走勢（每 5 分鐘一點，從開盤累積；隔日重置）。"""
    try:
        import realtime
        from state_store import store
        cur = store.get_meta("index_intraday") or {}
        today = realtime.now_tpe().strftime("%Y-%m-%d")
        if cur.get("date") != today:
            return jsonify({"ok": True, "date": today, "series": {}, "prev": {}})
        return jsonify({"ok": True, "date": today, "series": cur.get("series", {}), "prev": cur.get("prev", {})})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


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


@app.route("/api/diagnostics/finmind")
@members.owner_required
def api_diag_finmind():
    """站主診斷：FinMind 財報三張表的實際欄位與最新一期原始列（供核對欄位、重新啟用財務比率）。
    路徑在 /api/diagnostics/ 之下，已由 members.gate 限站主存取。"""
    try:
        import finmind
        return jsonify(finmind.schema_probe(request.args.get("code", "2382")))
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/diagnostics/finmind-inst")
@members.owner_required
def api_diag_finmind_inst():
    """站主診斷：FinMind 個股法人資料的實際機構名稱(name)與最新一期原始列，
    用來核對『外資／投信／自營商』名稱是否如預期（供放心採用上櫃個股法人）。"""
    try:
        import finmind
        return jsonify(finmind.institutional_probe(request.args.get("code", "2330")))
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/taifex")
def api_taifex():
    """期交所籌碼：外資／投信／自營商期貨未平倉（大台等效）、臺指選擇權、Put/Call 比、大額交易人。"""
    try:
        import taifex
        from state_store import store
        out = taifex.summary(store)
        # 2026-12-04 Codex 審查：原始抓取錯誤（含上游回應類型與開頭）只給站主；會員只知道「部分資料暫時抓不到」
        if isinstance(out, dict) and out.get("errors") and not _viewer_is_owner():
            out = dict(out)
            out["errors"] = []
            out["partial"] = True
        return jsonify(out)
    except Exception as e:
        logger.warning(f"/api/taifex 失敗：{e}")
        return jsonify({"error": "期交所資料暫時無法取得，稍後會自動重試"}), 500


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


@app.route("/api/finmind/stock/<code>")
@_research_ctx
def api_finmind_stock(code: str):
    """個股研究的 FinMind 補充資料：籌碼、融資券、借券、外資持股、估值位置、營收、三表、股利、新聞＋白話解讀。"""
    try:
        import finmind_data as finmind
        out = finmind.stock_pack(code)
        return jsonify(out), (400 if out.get("error") else 200)
    except Exception as e:
        logger.warning(f"api_finmind_stock {code}: {e}")
        return jsonify({"error": "資料暫時無法取得"}), 500


@app.route("/api/admin/data_gaps")
@members.owner_required
def api_admin_data_gaps():
    """站主：個股研究資料缺漏自動偵測統計（近 1 小時／24 小時）：主來源失敗、官方補上、仍缺。"""
    import official_pack
    return jsonify({"h1": official_pack.stats(3600), "h24": official_pack.stats(86400)})


@app.route("/api/finmind/market")
def api_finmind_market():
    """大盤三大法人、融資融券、台指期（日盤／夜盤）、期貨三大法人。"""
    try:
        import finmind_data as finmind
        return jsonify(finmind.market_pack())
    except Exception as e:
        logger.warning(f"api_finmind_market: {e}")
        return jsonify({"error": "資料暫時無法取得"}), 500


@app.route("/api/finmind/status")
@admin_auth.admin_required
def api_finmind_status():
    import finmind_data as finmind
    return jsonify(finmind.status())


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
                      "pending_unwritten": rep["pending"]}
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


@app.route("/api/market_extras")
def api_market_extras():
    """交易限制旗標與借券／融券歷史的狀態（資料筆數、錯誤、最近日期）。"""
    import market_extras
    from state_store import store
    f = market_extras.get_flags()
    h = store.get_meta("short_hist") or {}
    return jsonify({"status": market_extras.status(), "date": f.get("date"), "errors": f.get("errors"),
                    "halt": f.get("halt"), "altered": f.get("altered"), "margin_stop": len(f.get("margin_stop") or {}),
                    "short_hist_days": sorted(h.keys())})


@app.route("/api/quote_status")
def api_quote_status():
    """即時報價來源健康狀態＋最近一次盤中快照的時間與檔數。"""
    try:
        import realtime
        from state_store import store
        snap = store.get_meta("intraday_snapshot") or {}
        _probe = request.args.get("probe")
        if _probe and not _viewer_is_owner():
            # 2026-12-03 資安稽核：probe 每次直接打證交所 MIS（不經節流），會員可輪換代號洗請求、
            # 佔住全站執行緒或害伺服器 IP 被封鎖 → 只給站主診斷用
            return jsonify({"error": "此功能僅限站主使用", "forbidden": True}), 403
        if _probe:
            return jsonify({"probe": realtime.probe(_probe.split(".")[0].upper(), request.args.get("market"))})
        _qs = (snap.get("quotes") or {})
        import data_fetcher as _df
        if not _viewer_is_owner():                  # 2026-12-03 隱私稽核：來源健康、斷路器計數只給站主
            return jsonify({"market_open": realtime.market_open(), "snapshot_at": snap.get("at")})
        return jsonify({"source": realtime.status(), "market_open": realtime.market_open(),
                        "official_bars": _df._obar_stats,
                        "snapshot_priced": sum(1 for v in _qs.values() if v and v[0]),
                        "snapshot_at": snap.get("at"), "snapshot_n": snap.get("n_ok"),
                        "snapshot_secs": snap.get("secs")})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/analysis/foreign-flow")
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


@app.route("/api/calendar")
def api_calendar():
    """近期除權息＋處置／注意股，並標出與目前持倉／觀察清單重疊者。"""
    try:
        from calendar_events import get_ex_dividend, get_listed_watch
        from state_store import store
        # ★ 2026-12-03 冷快取時兩組官方來源原本依序抓（各最多 15 秒），實測 22:32 超過 15 秒、前端逾時拿不到日曆；
        # 兩組互不相依，改成同時抓：等待時間＝較慢的那組，而不是相加。快取與資料來源不變。
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=2) as _px:
            _fe, _fw = _px.submit(get_ex_dividend), _px.submit(get_listed_watch)
            ex = _fe.result() or {}
            wt = _fw.result() or {}
        mine = set()
        try:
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
        return jsonify({"ex": ex, "watch": wt, "revenue": rv})
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route("/api/screener")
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
    try:
        from stock_universe import screen_universe, get_universe_data_meta
        from scanner import scanner
        filters = {
            "q": request.args.get("q"),
            "sector": request.args.get("sector"),
            "size_cat": request.args.get("size_cat"),
        }
        for k in ("min_price","max_price","min_chg_pct","max_chg_pct","min_volume_lots"):
            v = request.args.get(k)
            if v not in (None, ""):
                try: filters[k] = float(v)
                except ValueError: pass
        limit = int(request.args.get("limit", 100))
        results = screen_universe(filters)
        # 標記目前有沒有對應的有效訊號，讓篩選結果可以直接跳去個股研究頁看訊號原因
        signal_tickers = {s.get("ticker") for s in scanner.get_status().get("signals", [])}
        for s in results:
            s["has_signal"] = s.get("ticker") in signal_tickers
        extra = {}
        if filters.get("q") and not results:
            try:   # 上市櫃／ETF 都找不到時，查是不是興櫃（只用來給明確提示，不提供分析）
                import company_info
                extra["emerging"] = company_info.find_emerging(filters["q"])
            except Exception as _e:
                logger.warning(f"find_emerging: {_e}")
        return jsonify({"count": len(results), "total_matched": len(results), "items": results[:limit],
                         "data_sources": get_universe_data_meta(), **extra})
    except Exception as e: return jsonify({"error": str(e)}), 500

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
        d = {"dates": [i.strftime("%Y-%m-%d") for i in h.index],
             "opens": [round(float(x), 2) for x in h["Open"]], "highs": [round(float(x), 2) for x in h["High"]],
             "lows": [round(float(x), 2) for x in h["Low"]], "closes": [round(float(x), 2) for x in h["Close"]],
             "volumes": [int(float(x) // 1000) for x in h["Volume"].fillna(0)]}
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
    from fundamentals import fetch_valuation_map
    vm = fetch_valuation_map()
    same = [x for x in build_live_universe() if x.get("sector") == sec and not x.get("is_etf") and x.get("close")]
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
    self_pe, self_yield = _self.get("pe"), _self.get("yield_pct")
    pes = sorted(v for v in ((vm.get(x.get("code")) or {}).get("pe") for x in same) if v and v > 0)
    yds = sorted((v for v in ((vm.get(x.get("code")) or {}).get("yield_pct") for x in same) if v is not None), reverse=True)

    def _rk(arr, val):
        return [arr.index(val) + 1, len(arr)] if (val is not None and val in arr) else None
    return {"sector": sec, "n": len(same), "avg_change_pct": round(sum(chg) / len(chg), 2) if chg else None,
                    "rank_by_change": rank, "n_change": len(chg), "n_ranked": n_ranked,
                    "quote_date": _pk[0] if _pk else None, "phase": _pk[1] if _pk else None,
                    "excluded": len(same) - len(cur),
                    "self_pe": self_pe, "self_yield": self_yield,
                    "rank_by_pe": _rk(pes, self_pe), "rank_by_yield": _rk(yds, self_yield),
                    "median_pe": round(_stats.median(pes), 2) if pes else None,
                    "median_yield": round(_stats.median(yds), 2) if yds else None,
                    "rows": [{"code": x.get("code"), "name": x.get("name"), "market": x.get("market"),
                              # 行情時間不同的列不顯示價格（避免把別的時點價格放進同一欄）
                              "close": x.get("close") if (_pk and (x.get("quote_date"), quote_phase(x)) == _pk and _trd(x)) else None,
                              "change_pct": x.get("change_pct") if (_pk and (x.get("quote_date"), quote_phase(x)) == _pk) else None,
                              "value_yi": (round(_rk_value(x)[0] / 1e8, 2)
                                           if x.get("volume_lots") is not None and not x.get("volume_unknown") and _trd(x) and (_pk and (x.get("quote_date"), quote_phase(x)) == _pk) else None),
                              "pe": (vm.get(x.get("code")) or {}).get("pe"),
                              "yield_pct": (vm.get(x.get("code")) or {}).get("yield_pct"),
                              "pb": (vm.get(x.get("code")) or {}).get("pb"), "self": x.get("code") == code,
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


@app.route("/api/instruments/<ticker>")
@_research_ctx
def api_instrument(ticker: str):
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
        out["info"] = info
        if info is None:
            try:
                import company_info
                out["emerging"] = [x for x in company_info.find_emerging(code) if x["code"] == code]
            except Exception:
                pass
    except Exception as e:
        out["info"] = None; out["info_error"] = str(e)
    try:
        import market_extras
        from state_store import store as _st2
        out["flags"] = market_extras.stock_flags(code, (out.get("info") or {}).get("volume_lots"), _st2)
    except Exception as e:
        out["flags"] = {"flags": [], "error": str(e)}
    try:
        # Codex #285 第 3 輪：法人「近 5／20 日合計」要確認交易日連續——給前端近 60 天的交易日曆（只讀本機假日表）
        import freshness as _fr
        from datetime import timedelta as _td
        _t0 = _fr.now_tpe().replace(hour=0, minute=0, second=0, microsecond=0)
        from finmind_data import _tday as _tdy
        out["trading_days"] = [(_t0 - _td(days=k)).strftime("%Y-%m-%d") for k in range(60, -1, -1)
                               if _tdy(_t0 - _td(days=k))]
    except Exception:
        out["trading_days"] = None      # 查不到日曆：前端退回原本的日曆天近似
    # 2026-10-08：官方日行情（上市）常晚一天更新，研究頁會停在前一天。改抓證交所 MIS 這一檔的最新成交，
    # 日期較新就以 MIS 為準（收盤後為當日定案價），官方數字保留在 info.official 供對照。
    _q = None
    _mis_applied = False
    try:
        import realtime
        _inf = out.get("info") or {}
        _q = realtime.get_quote(code, _inf.get("market"))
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
        logger.warning(f"latest_official_bar {code}: {e}")
    try:
        from data_fetcher import fetch_ohlcv
        # 5 年長歷史與一年日線互不相依，原本串行（冷快取時合計近 20 秒），改成同時抓。
        _fut_long = _rsubmit(_long_history, t)
        try:
            from data_fetcher import fill_from_finmind
            fill_from_finmind(t)
        except Exception as _e:
            logger.warning(f"fill_from_finmind {t}: {_e}")
        ohlcv = fetch_ohlcv(t, "daily")
        if not ohlcv and out.get("info"):
            try:   # Yahoo 沒有這檔（ETN、冷門新掛牌）→ FinMind 官方日行情，「只給畫面用」，不寫進掃描共用的行情表
                from data_fetcher import display_ohlcv_from_finmind
                ohlcv = display_ohlcv_from_finmind(t)
            except Exception as _e:
                logger.warning(f"display_ohlcv_from_finmind {t}: {_e}")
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
            logger.warning(f"append MIS bar {t}: {_e}")
        out["ohlcv"] = ohlcv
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
            logger.warning(f"ohlcv_long {t}: {_e}"); out["ohlcv_long"] = None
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
                out["indicators"] = calc_all_indicators(_o)
            except Exception as _e2:
                logger.warning(f"fallback indicators {t}: {_e2}")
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
            _kick_backfill(code, t, n_ov)
        except Exception as _e:
            out["vol_official_days"] = 0
    except Exception as e:
        out["ohlcv"] = None; out["indicators"] = None; out["ohlcv_error"] = str(e)
    try:
        from fundamentals import get_profitability_quality, fetch_valuation_map, fetch_monthly_revenue_map
        _tk("before_fundamentals")
        out["profitability_quality"] = get_profitability_quality(code, include_otc=True)   # 顯示用：含上櫃
        _tk("profitability_quality")
        out["valuation"] = fetch_valuation_map().get(code)
        out["monthly_revenue"] = fetch_monthly_revenue_map().get(code)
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
    try:   # 三大法人近 20 個交易日（T86，僅上市；張）
        from state_store import store as _st3
        from finmind_data import _valid_raw_date as _vrd
        dates = [x for x in (_st3.get_inst_dates(limit=25) or []) if _vrd(x)][:20]   # 先驗證日期再決定視窗與最新市場日
        if dates:
            rows = [r for r in _st3.get_inst_since(dates[-1], code=code)
                    if r.get("code") == code and _vrd(r.get("trade_date"))]   # 日期不合法的列不採用（明細、合計、連買同一批）
            seq = [{"date": r["trade_date"], "foreign": r["foreign_net"], "trust": r["trust_net"],
                    # 自營商＝合計−外資−投信；任一缺值就留空，不把缺值當 0
                    "dealer": (None if None in (r["total_net"], r["foreign_net"], r["trust_net"])
                               else r["total_net"] - r["foreign_net"] - r["trust_net"]),
                    "total": r["total_net"]} for r in sorted(rows, key=lambda r: r["trade_date"], reverse=True)]
            out["inst"] = {"days": seq, "latest_market_date": dates[0],
                           "sum5": {k: _inst_window_sum(seq, 5, k) for k in ("foreign", "trust", "dealer", "total")},
                           "sum20": {k: _inst_window_sum(seq, 20, k) for k in ("foreign", "trust", "dealer", "total")},
                           "streak": {k: _inst_streak(seq, k) for k in ("foreign", "trust")},
                           "source": "證交所 T86 三大法人買賣超日報（僅上市；單位：張）。自營商欄含外資自營商（＝合計−外資−投信）"}
    except Exception as e:
        out["inst_error"] = str(e)
    # ★ 2026-10-15：上櫃(.TWO)個股或上市但 DB 尚無該檔 T86 時，改用 FinMind 個股法人補上（需 FINMIND_TOKEN）。
    # FinMind 同時涵蓋上市與上櫃；嚴格對應機構名稱，認不出就不輸出，確保不顯示錯誤數字。市場級「全體法人資金流向」
    # 仍只用證交所 T86 加總（口徑單一），這裡只補「個股」研究頁的逐日買賣超。
    try:
        if not (out.get("inst") or {}).get("days"):
            import finmind
            from finmind_data import _valid_raw_date as _vrd2
            fdays = [x for x in (finmind.institutional(code, days=20) or []) if _vrd2(x.get("date"))]
            if fdays:
                out["inst"] = {"days": fdays, "latest_market_date": fdays[0]["date"],
                               # 天數不足、任一日缺值或交易日不連續：該欄合計留空，不把缺值當 0
                               "sum5": {k: _inst_window_sum(fdays, 5, k) for k in ("foreign", "trust", "dealer", "total")},
                               "sum20": {k: _inst_window_sum(fdays, 20, k) for k in ("foreign", "trust", "dealer", "total")},
                               "streak": {k: _inst_streak(fdays, k) for k in ("foreign", "trust")},
                               "source": "FinMind 個股三大法人買賣超（單位：張；上市/上櫃皆有）"}
    except Exception as e:
        out.setdefault("inst_error", str(e))
    try:   # 同產業比較：同產業成交金額前 8 名（含本檔），附本益比／殖利率
        _inf = out.get("info") or {}
        sec = _inf.get("sector")
        if sec and sec not in ("其他", "未分類"):
            out["peers"] = _peers_block(code, sec)
    except Exception as e:
        out["peers_error"] = str(e)
    # ★ 2026-10-15 加速：以下各區塊是彼此獨立、各自對外抓取（除權息、公司概況、
    # 外資持股、集保分散、董監持股、個股新聞）的 I/O，原本逐一串行等待，冷快取時
    # 合計可達十餘秒。改成同時送進執行緒池並行抓取，再各自取回；任一失敗仍優雅降級、
    # 不影響其他區塊，且不改變任何資料內容或正確性，只縮短等待時間。
    def _ex_div():
        from calendar_events import get_ex_dividend
        return [x for x in (get_ex_dividend(days=60).get("items") or []) if x.get("code") == code]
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
    _futs = {k: _rsubmit(fn) for k, fn in _jobs.items()}
    # ★ 2026-10-16 加速：每個子區塊最多等 _SECT 秒就先回，不讓最慢的一塊（集保分散／
    # 董監持股／外資持股這些較慢的官方端點）把整頁拖到 20 幾秒（手機 4G 常在載完前就逾時、
    # 整頁空白）。逾時的區塊這次先留空，但背景執行緒會跑完並寫入快取，使用者下次打開就有了，
    # 不會永久遺失資料（符合「不要錯誤資訊」：寧可這次先空、下次補上，也不顯示錯的）。
    def _resolve(key, default=None, timeout=12):
        try:
            out[key] = _futs[key].result(timeout=timeout)
        except Exception as e:
            out[key] = default; out[key + "_error"] = str(e)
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
        out["material_news_coverage"] = _material_news_coverage(t)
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
                       "category": r.get("category"), "level": r.get("level")}
                      for r in _mn.query([code], days=30, limit=30)],
            "ok": bool(_poll.get(_mk)), "market": _mk, "since": _st.get("archive_since"), "days": _ann_days(_st.get("archive_since"))}
    except Exception as e:
        out["announcements"] = {"items": [], "ok": False, "error": type(e).__name__}
    # ★ 2026-10-11：個股研究延伸資料（使用者要求）——公司概況、外資（機構）持股比率、
    # 集保股權分散（大戶／散戶）、技術指標白話解讀。逐項優雅降級，缺就不顯示。
    # （2026-10-15：以上四項與個股新聞已於前面並行送出，這裡只取回結果。）
    _resolve("company_profile")
    _resolve("foreign_holding")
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
        out["fin_series"] = {"revenue": rev,
                             "margin": _stfs.get_quarterly_margin_series(code, 12)}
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
        out["tracked_signal"] = _pick_tracked_signal(history, out.get("active_signal"))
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
            "material_news": {"source": "TWSE OpenAPI t187ap04_L（重大訊息公告，僅涵蓋上市、非全歷史；上櫃無對應公開資料源）"},
        }
    except Exception as e:
        out["data_sources_error"] = str(e)
    _tk("total")
    logger.info(f"instrument timing {t}: {out['timing']}")
    return jsonify(out)

@app.route("/api/admin/deliveries/<int:row_id>/resend", methods=["POST"])
@owner_action("delivery_resend")
def api_admin_delivery_resend(row_id):
    """站主確認「結果不確定／被拒」的那一筆後手動補發（不會自動重送）。"""
    try:
        import delivery
        r = delivery.resend(row_id)
        return jsonify(r), (200 if r.get("ok") else 409)
    except Exception as e:
        logger.warning(f"api_admin_delivery_resend: {e}")
        return jsonify({"error": "補發失敗"}), 503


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
    if out.get("load_failed"):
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


@app.route("/api/backtest/<ticker>")
def api_backtest(ticker: str):
    if not _SINGLE_BT_SEM.acquire(blocking=False):
        return jsonify(_SINGLE_BT_BUSY), 503
    try:
        from backtester import backtest_symbol_tw
        t = _bt_ticker(ticker)
        return jsonify(backtest_symbol_tw(t))
    except Exception:
        logger.exception(f"api_backtest {ticker}")
        return jsonify({"error": "回測失敗，請稍後再試"}), 500
    finally:
        _SINGLE_BT_SEM.release()

@app.route("/api/backtest/<ticker>/walkforward")
def api_walkforward(ticker: str):
    if not _SINGLE_BT_SEM.acquire(blocking=False):
        return jsonify(_SINGLE_BT_BUSY), 503
    try:
        from backtester import walk_forward_backtest_tw
        t = _bt_ticker(ticker)
        return jsonify(walk_forward_backtest_tw(t))
    except Exception:
        logger.exception(f"api_walkforward {ticker}")
        return jsonify({"error": "樣本外測試失敗，請稍後再試"}), 500
    finally:
        _SINGLE_BT_SEM.release()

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
def _run_full_backtest_bg(min_score, universe_mode="tw50"):
    from state_store import store
    if _full_backtest_running.is_set():
        return
    _full_backtest_running.set()
    try:
        from backtester import run_full_backtest_tw
        if universe_mode == "full":
            from stock_universe import build_universe
            tickers = [s["ticker"] for s in build_universe()]
        else:
            tickers = None  # None → run_full_backtest_tw 內部退回 get_tw50_components()
        store.set_meta("full_backtest_progress", {"status": "running", "done": 0, "total": 0, "ticker": "", "universe_mode": universe_mode})
        def _cb(done, total, ticker):
            store.set_meta("full_backtest_progress", {"status": "running", "done": done, "total": total, "ticker": ticker, "universe_mode": universe_mode})
        result = run_full_backtest_tw(tickers=tickers, min_score=min_score, progress_cb=_cb)
        result["universe_mode"] = universe_mode
        result["universe_note"] = ("回測範圍：今天的完整即時掃描池（約" + str(len(tickers or [])) + "檔，跟scanner.py即時系統同一份股票池）。"
                                    "但仍套用「現在」的清單到過去日期，曾經下市/被剔除的股票不會出現，存活者偏差未完全消除。"
                                    if universe_mode == "full" else
                                    "回測範圍：台灣50成分股（優先用各日期當時的歷史成分股，載入失敗才退回靜態清單；實際檔數以結果為準），跟即時系統實際掃描的1000+檔股票池不是同一份，僅供快速驗證策略邏輯用，不代表即時系統的真實績效分佈。")
        store.set_meta("full_backtest_result", result)
        store.set_meta("full_backtest_progress", {"status": "done", "done": result.get("total", 0), "total": result.get("total", 0), "ticker": "", "universe_mode": universe_mode})
        logger.info(f"[BT] 批量回測完成（universe={universe_mode}），共 {result.get('total',0)} 檔有效結果")
    except Exception as e:
        logger.error(f"_run_full_backtest_bg: {e}", exc_info=True)
        store.set_meta("full_backtest_progress", {"status": "error", "error": str(e)})
    finally:
        _full_backtest_running.clear()

@app.route("/api/backtest/full/run", methods=["POST"])
@owner_action("backtest_full_run")
def api_backtest_full_run():
    if _full_backtest_running.is_set():
        return jsonify({"status": "already_running"})
    min_score = request.args.get("min_score", default=65.0, type=float)
    universe_mode = request.args.get("universe", default="tw50", type=str)
    if universe_mode not in ("tw50", "full"):
        return jsonify({"error": "universe 參數必須是 tw50 或 full"}), 400
    threading.Thread(target=_run_full_backtest_bg, args=(min_score, universe_mode), daemon=True).start()
    note = "TW50 成分股（實際檔數以完成結果為準），背景執行" if universe_mode == "tw50" else "完整即時掃描池（約1000+檔，跟scanner.py同一份股票池），背景執行，檔數較多會明顯較慢"
    return jsonify({"status": "started", "min_score": min_score, "universe": universe_mode,
                     "note": f"{note}，用 /api/backtest/full/result 查進度"})

@app.route("/api/backtest/config")
def api_backtest_config():
    """2026-10-28 績效回測頁（Design 定稿）左側「回測設定」：顯示回測實際使用的參數（站主，路徑前綴已限站主）。"""
    import config as C
    import risk_manager as _rm
    rb = _rm.risk_basis()
    try:   # ★ 12/05 稽核 NEW-09：組合級回測與正式發訊實際用的是「未平倉風險上限」，不是 15% 組合硬上限
        open_cap = round(_rm.open_risk_cap() * 100, 2)
    except Exception:
        open_cap = None
    # ★ 2026-11-11 LIVE03：單日新增與組合硬上限分開命名；portfolio_risk_pct 原誤用單日 6%，改回真正組合硬上限 15%。
    return jsonify({"initial_balance": C.ACCOUNT_BALANCE_TWD, "risk_per_trade_pct": round(C.MAX_RISK_PER_TRADE * 100, 2),
                    "daily_new_risk_pct": rb["daily_new_pct"], "portfolio_risk_pct": rb["portfolio_hard_cap_pct"],
                    "risk_basis": rb, "commission_rate_pct": round(C.COMMISSION_RATE * 100, 4),
                    "min_commission": C.MIN_COMMISSION, "tax_sell_pct": round(C.TAX_RATE_SELL * 100, 3),
                    "slippage_pct": round(getattr(C, "SLIPPAGE_RATE", 0) * 100, 3), "default_min_score": 65.0,
                    "open_risk_cap_pct": open_cap})


@app.route("/api/backtest/full/result")
def api_backtest_full_result():
    from state_store import store
    return jsonify({
        "progress": store.get_meta("full_backtest_progress", {"status": "never_run"}),
        "result": store.get_meta("full_backtest_result", None),
    })


# ★ 新增：2026-11-04——組合級回測（單一共享帳戶、同時持倉上限、組合風險硬上限、逐日）。
# 沿用 full_backtest 的背景執行緒＋state_store meta 輪詢模式（跑完整股票池×逐日，必定超過
# gunicorn 逾時，不能同步做）。
_portfolio_backtest_running = threading.Event()

def _run_portfolio_backtest_bg(min_score, universe_mode="tw50"):
    from state_store import store
    if _portfolio_backtest_running.is_set():
        return
    _portfolio_backtest_running.set()
    try:
        from backtester import portfolio_backtest_tw
        if universe_mode == "full":
            from stock_universe import build_universe
            tickers = [s["ticker"] for s in build_universe()]
        else:
            tickers = None
        store.set_meta("portfolio_backtest_progress", {"status": "running", "done": 0, "total": 0, "ticker": "", "universe_mode": universe_mode})
        def _cb(done, total, ticker):
            store.set_meta("portfolio_backtest_progress", {"status": "running", "done": done, "total": total, "ticker": ticker, "universe_mode": universe_mode})
        result = portfolio_backtest_tw(tickers=tickers, min_score=min_score, progress_cb=_cb)
        result["universe_mode"] = universe_mode
        store.set_meta("portfolio_backtest_result", result)
        store.set_meta("portfolio_backtest_progress", {"status": "done", "done": result.get("n_tickers", 0), "total": result.get("n_tickers", 0), "ticker": "", "universe_mode": universe_mode})
        logger.info(f"[PortBT] 組合級回測完成（universe={universe_mode}），{result.get('n_tickers',0)} 檔／{result.get('n_trades',0)} 筆交易")
    except Exception as e:
        logger.error(f"_run_portfolio_backtest_bg: {e}", exc_info=True)
        store.set_meta("portfolio_backtest_progress", {"status": "error", "error": str(e)})
    finally:
        _portfolio_backtest_running.clear()

@app.route("/api/backtest/portfolio/run", methods=["POST"])
@owner_action("backtest_portfolio_run")
def api_backtest_portfolio_run():
    if _portfolio_backtest_running.is_set():
        return jsonify({"status": "already_running"})
    min_score = request.args.get("min_score", default=65.0, type=float)
    universe_mode = request.args.get("universe", default="tw50", type=str)
    if universe_mode not in ("tw50", "full"):
        return jsonify({"error": "universe 參數必須是 tw50 或 full"}), 400
    threading.Thread(target=_run_portfolio_backtest_bg, args=(min_score, universe_mode), daemon=True).start()
    note = "TW50 成分股" if universe_mode == "tw50" else "完整即時掃描池（約1000+檔，明顯較慢）"
    return jsonify({"status": "started", "min_score": min_score, "universe": universe_mode,
                    "note": f"組合級回測（{note}），背景執行，用 /api/backtest/portfolio/result 查進度"})

@app.route("/api/backtest/portfolio/result")
def api_backtest_portfolio_result():
    from state_store import store
    return jsonify({
        "progress": store.get_meta("portfolio_backtest_progress", {"status": "never_run"}),
        "result": store.get_meta("portfolio_backtest_result", None),
    })

# ★ 新增：2026-09-24——使用者要求「用這次新增的東西（K線快取／總經加權／基本面
# 硬性過濾）做詳細回測，跟過去策略比較勝率有沒有提升」。沿用上面 full_backtest
# 的背景執行緒＋state_store meta 輪詢模式（同樣道理：這次要跑兩輪TW50回測，
# 時間是full_backtest的兩倍，一定會超過gunicorn逾時，不能同步做）。
_compare_backtest_running = threading.Event()

def _run_compare_backtest_bg(min_score):
    from state_store import store
    if _compare_backtest_running.is_set():
        return
    _compare_backtest_running.set()
    try:
        from backtester import run_comparison_backtest_tw
        store.set_meta("compare_backtest_progress", {"status": "running", "done": 0, "total": 0, "ticker": ""})
        def _cb(done, total, ticker):
            store.set_meta("compare_backtest_progress", {"status": "running", "done": done, "total": total, "ticker": ticker})
        result = run_comparison_backtest_tw(min_score=min_score, progress_cb=_cb)
        store.set_meta("compare_backtest_result", result)
        store.set_meta("compare_backtest_progress", {"status": "done", "done": 1, "total": 1, "ticker": ""})
        logger.info(f"[BT] 策略比較回測完成：勝率 {result['comparison']['win_rate_before']}% → {result['comparison']['win_rate_after']}%")
    except Exception as e:
        logger.error(f"_run_compare_backtest_bg: {e}", exc_info=True)
        store.set_meta("compare_backtest_progress", {"status": "error", "error": str(e)})
    finally:
        _compare_backtest_running.clear()

def _research_bt_offline():
    """2026-11-14（使用者同意第一批清理）：研究用全量回測（新舊對照、放空關卡驗證、分批出場、
    因子消融）會在網站 512MB 的程序裡跑 TW50 全量回測，有撐爆記憶體的風險，功能也與離線的
    research/champion_replay.py 重疊。預設停用、改在研究環境離線跑；已存的結果仍可用 result 端點讀取。
    確有需要可暫設環境變數 RESEARCH_BACKTEST_ONLINE=1 開啟。"""
    if os.environ.get("RESEARCH_BACKTEST_ONLINE", "").strip() == "1":
        return None
    return jsonify({"status": "disabled",
                    "note": "研究用全量回測已改為離線執行（research/），避免佔用網站記憶體；已存結果仍可讀取"}), 410


@app.route("/api/backtest/compare/run", methods=["POST"])
@owner_action("backtest_compare_run")
def api_backtest_compare_run():
    off = _research_bt_offline()
    if off:
        return off
    if _compare_backtest_running.is_set():
        return jsonify({"status": "already_running"})
    min_score = request.args.get("min_score", default=65.0, type=float)
    threading.Thread(target=_run_compare_backtest_bg, args=(min_score,), daemon=True).start()
    return jsonify({"status": "started", "min_score": min_score,
                     "note": "TW50成分股，新舊策略各跑一輪（約為 full/run 兩倍時間），用 /api/backtest/compare/result 查進度"})

@app.route("/api/backtest/compare/result")
def api_backtest_compare_result():
    from state_store import store
    return jsonify({
        "progress": store.get_meta("compare_backtest_progress", {"status": "never_run"}),
        "result": store.get_meta("compare_backtest_result", None),
    })

# ★ 新增：2026-09-28——item 3（walk-forward/OOS 驗證放空分層閘門，ChatGPT/
# Perplexity 都建議先驗證新閘門有沒有效，再動 alpha_score）。沿用 compare_backtest
# 同一套背景執行緒＋state_store meta 輪詢模式（同樣要跑兩輪TW50回測，一定會
# 超過 gunicorn 逾時）。
_short_gate_validation_running = threading.Event()

def _run_short_gate_validation_bg(min_score):
    from state_store import store
    if _short_gate_validation_running.is_set():
        return
    _short_gate_validation_running.set()
    try:
        from backtester import run_short_gate_validation_tw
        store.set_meta("short_gate_validation_progress", {"status": "running", "done": 0, "total": 0, "ticker": ""})
        def _cb(done, total, ticker):
            store.set_meta("short_gate_validation_progress", {"status": "running", "done": done, "total": total, "ticker": ticker})
        result = run_short_gate_validation_tw(min_score=min_score, progress_cb=_cb)
        store.set_meta("short_gate_validation_result", result)
        store.set_meta("short_gate_validation_progress", {"status": "done", "done": 1, "total": 1, "ticker": ""})
        c = result.get("comparison", {})
        logger.info(f"[BT] 放空分層閘門驗證完成：放空筆數 {c.get('sell_n_trades_before',0)} → {c.get('sell_n_trades_after',0)}，"
                    f"勝率 {c.get('sell_win_rate_before',0)}% → {c.get('sell_win_rate_after',0)}%")
    except Exception as e:
        logger.error(f"_run_short_gate_validation_bg: {e}", exc_info=True)
        store.set_meta("short_gate_validation_progress", {"status": "error", "error": str(e)})
    finally:
        _short_gate_validation_running.clear()

@app.route("/api/backtest/short_gate_validation/run", methods=["POST"])
@owner_action("backtest_short_gate_validation_run")
def api_backtest_short_gate_validation_run():
    off = _research_bt_offline()
    if off:
        return off
    if _short_gate_validation_running.is_set():
        return jsonify({"status": "already_running"})
    min_score = request.args.get("min_score", default=65.0, type=float)
    threading.Thread(target=_run_short_gate_validation_bg, args=(min_score,), daemon=True).start()
    return jsonify({"status": "started", "min_score": min_score,
                     "note": "TW50成分股，新舊放空邏輯各跑一輪，用 /api/backtest/short_gate_validation/result 查進度"})

@app.route("/api/backtest/short_gate_validation/result")
def api_backtest_short_gate_validation_result():
    from state_store import store
    return jsonify({
        "progress": store.get_meta("short_gate_validation_progress", {"status": "never_run"}),
        "result": store.get_meta("short_gate_validation_result", None),
    })

# ★ 新增：2026-09-29——item：涵蓋真實空頭期間。上面 short_gate_validation 的
# 樣本被 production fetch_ohlcv() 綁死在近1年（幾乎全程bullish regime），
# ChatGPT/Perplexity都指出「放空筆數0」這個結果沒辦法區分「閘門真的有效」
# 還是「近1年根本沒出現過空頭條件」。這裡用 backtester.run_short_gate_
# validation_tw_period()（抓長期歷史、只截到指定期間）跑2022年台股真實空頭，
# 同一套背景執行緒＋state_store meta輪詢模式（50檔×長期歷史抓取+雙輪回測，
# 一定超過 gunicorn 逾時）。
_short_gate_validation_bear_running = threading.Event()

def _run_short_gate_validation_bear_bg(min_score, period_start, period_end):
    from state_store import store
    if _short_gate_validation_bear_running.is_set():
        return
    _short_gate_validation_bear_running.set()
    try:
        from backtester import run_short_gate_validation_tw_period
        store.set_meta("short_gate_validation_bear_progress", {"status": "running", "done": 0, "total": 0, "ticker": ""})
        def _cb(done, total, ticker):
            store.set_meta("short_gate_validation_bear_progress", {"status": "running", "done": done, "total": total, "ticker": ticker})
        result = run_short_gate_validation_tw_period(min_score=min_score, period_start=period_start,
                                                       period_end=period_end, progress_cb=_cb)
        store.set_meta("short_gate_validation_bear_result", result)
        store.set_meta("short_gate_validation_bear_progress", {"status": "done", "done": 1, "total": 1, "ticker": ""})
        c = result.get("comparison", {})
        logger.info(f"[BT] 空頭期間({period_start}~{period_end})放空分層閘門驗證完成：放空筆數 "
                    f"{c.get('sell_n_trades_before',0)} → {c.get('sell_n_trades_after',0)}，"
                    f"勝率 {c.get('sell_win_rate_before',0)}% → {c.get('sell_win_rate_after',0)}%")
    except Exception as e:
        logger.error(f"_run_short_gate_validation_bear_bg: {e}", exc_info=True)
        store.set_meta("short_gate_validation_bear_progress", {"status": "error", "error": str(e)})
    finally:
        _short_gate_validation_bear_running.clear()

@app.route("/api/backtest/short_gate_validation_bear/run", methods=["POST"])
@owner_action("backtest_short_gate_validation_bear_run")
def api_backtest_short_gate_validation_bear_run():
    off = _research_bt_offline()
    if off:
        return off
    if _short_gate_validation_bear_running.is_set():
        return jsonify({"status": "already_running"})
    min_score = request.args.get("min_score", default=65.0, type=float)
    period_start = request.args.get("period_start", default="2022-01-01", type=str)
    period_end = request.args.get("period_end", default="2022-12-31", type=str)
    threading.Thread(target=_run_short_gate_validation_bear_bg, args=(min_score, period_start, period_end), daemon=True).start()
    return jsonify({"status": "started", "min_score": min_score, "period_start": period_start, "period_end": period_end,
                     "note": "TW50成分股，用長期歷史截到指定期間，新舊放空邏輯各跑一輪，用 /api/backtest/short_gate_validation_bear/result 查進度"})

@app.route("/api/backtest/short_gate_validation_bear/result")
def api_backtest_short_gate_validation_bear_result():
    from state_store import store
    return jsonify({
        "progress": store.get_meta("short_gate_validation_bear_progress", {"status": "never_run"}),
        "result": store.get_meta("short_gate_validation_bear_result", None),
    })

# ★ 新增：2026-09-24——使用者看到第一版比較回測（只有TWII一項）差異很小之後，
# 明確要求「用真實資料回測，不要假數據，能補的都補上」。融資餘額、個股月營收
# 這兩項都查證出有真實的官方歷史資料來源可以回填（見 data_fetcher.
# backfill_margin_history() / fundamentals.backfill_monthly_revenue_history()
# 的說明），但這兩個回填都要對 TWSE/MOPS 發出幾百次逐日/逐月請求，一定會超過
# gunicorn 逾時，所以比照 full_backtest / compare_backtest 同一套「背景執行緒
# ＋ state_store meta 輪詢進度」模式，兩個回填包在同一個背景工作裡依序執行
# （先融資、再月營收），一次觸發即可，不用管理兩條獨立的背景執行緒。
_backfill_running = threading.Event()

def _run_backfill_bg(margin_days_back, revenue_months_back):
    from state_store import store
    if _backfill_running.is_set():
        return
    _backfill_running.set()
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
    if _backfill_running.is_set():
        return jsonify({"status": "already_running"})
    margin_days_back = request.args.get("margin_days_back", default=400, type=int)
    revenue_months_back = request.args.get("revenue_months_back", default=15, type=int)
    threading.Thread(target=_run_backfill_bg, args=(margin_days_back, revenue_months_back), daemon=True).start()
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

def _run_partial_exit_bt_bg(min_score):
    from state_store import store
    if _partial_exit_bt_running.is_set():
        return
    _partial_exit_bt_running.set()
    try:
        from backtester import run_full_backtest_tw_partial
        store.set_meta("partial_exit_bt_progress", {"status": "running", "done": 0, "total": 0, "ticker": ""})
        def _cb(done, total, ticker):
            store.set_meta("partial_exit_bt_progress", {"status": "running", "done": done, "total": total, "ticker": ticker})
        result = run_full_backtest_tw_partial(min_score=min_score, progress_cb=_cb)
        store.set_meta("partial_exit_bt_result", result)
        store.set_meta("partial_exit_bt_progress", {"status": "done", "done": result.get("total", 0), "total": result.get("total", 0), "ticker": ""})
    except Exception as e:
        logger.error(f"_run_partial_exit_bt_bg: {e}", exc_info=True)
        store.set_meta("partial_exit_bt_progress", {"status": "error", "error": str(e)})
    finally:
        _partial_exit_bt_running.clear()

@app.route("/api/backtest/partial_exit/run", methods=["POST"])
@owner_action("backtest_partial_exit_run")
def api_backtest_partial_exit_run():
    off = _research_bt_offline()
    if off:
        return off
    if _partial_exit_bt_running.is_set():
        return jsonify({"status": "already_running"})
    min_score = request.args.get("min_score", default=65.0, type=float)
    threading.Thread(target=_run_partial_exit_bt_bg, args=(min_score,), daemon=True).start()
    return jsonify({"status": "started", "min_score": min_score,
                     "note": "TW50成分股，用真正的「各1/3分批出場＋保本移動停損」模擬（非單一出場價簡化模型），"
                             "背景執行，用 /api/backtest/partial_exit/result 查進度"})

@app.route("/api/backtest/partial_exit/result")
def api_backtest_partial_exit_result():
    from state_store import store
    return jsonify({
        "progress": store.get_meta("partial_exit_bt_progress", {"status": "never_run"}),
        "result": store.get_meta("partial_exit_bt_result", None),
    })

# ★ 新增：2026-09-26——稽核報告中長期項目「因子/評分消融分析」。同樣比照
# 背景執行緒＋輪詢模式（baseline + 7個因子＝8輪全市場回測，時間約為單次
# full_backtest的8倍）。
_ablation_bt_running = threading.Event()

def _run_ablation_bt_bg(min_score):
    from state_store import store
    if _ablation_bt_running.is_set():
        return
    _ablation_bt_running.set()
    try:
        from backtester import run_factor_ablation_tw
        store.set_meta("ablation_bt_progress", {"status": "running", "stage": 0, "total_stages": 0, "detail": ""})
        def _cb(stage_idx, total_stages, detail):
            store.set_meta("ablation_bt_progress", {"status": "running", "stage": stage_idx, "total_stages": total_stages, "detail": detail})
        result = run_factor_ablation_tw(min_score=min_score, progress_cb=_cb)
        store.set_meta("ablation_bt_result", result)
        store.set_meta("ablation_bt_progress", {"status": "done", "stage": 8, "total_stages": 8, "detail": ""})
    except Exception as e:
        logger.error(f"_run_ablation_bt_bg: {e}", exc_info=True)
        store.set_meta("ablation_bt_progress", {"status": "error", "error": str(e)})
    finally:
        _ablation_bt_running.clear()

@app.route("/api/backtest/ablation/run", methods=["POST"])
@owner_action("backtest_ablation_run")
def api_backtest_ablation_run():
    off = _research_bt_offline()
    if off:
        return off
    if _ablation_bt_running.is_set():
        return jsonify({"status": "already_running"})
    min_score = request.args.get("min_score", default=65.0, type=float)
    threading.Thread(target=_run_ablation_bt_bg, args=(min_score,), daemon=True).start()
    return jsonify({"status": "started", "min_score": min_score,
                     "note": "逐一關閉EMA/半年線/RSI/MACD/量增/ADX/週線confirm 共7個評分因子各跑一次全市場回測，"
                             "量化每個因子對勝率的邊際貢獻，約為單次full_backtest的8倍時間，"
                             "背景執行，用 /api/backtest/ablation/result 查進度"})

@app.route("/api/backtest/ablation/result")
def api_backtest_ablation_result():
    from state_store import store
    return jsonify({
        "progress": store.get_meta("ablation_bt_progress", {"status": "never_run"}),
        "result": store.get_meta("ablation_bt_result", None),
    })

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
    import hmac as _hmac
    sec = _tg_webhook_secret()
    if not sec:
        return jsonify({"error": "not found"}), 404
    if not _hmac.compare_digest(request.headers.get("X-Telegram-Bot-Api-Secret-Token", ""), sec):
        return jsonify({"error": "forbidden"}), 403
    try:
        from telegram_bot import handle_update, send_message
        update  = request.get_json()
        msg     = update.get("message", {})
        chat_id = str(msg.get("chat", {}).get("id", ""))
        reply   = handle_update(update)
        if reply and chat_id: send_message(chat_id, reply)
    except Exception as e: logger.error(f"telegram_webhook: {e}")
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
    import hmac as _hmac
    _secret = (os.environ.get("WEBHOOK_ADMIN_SECRET") or "").strip() or (TELEGRAM_BOT_TOKEN or "")
    auth = request.headers.get("X-Admin-Token", "")
    if not _secret or not _hmac.compare_digest(auth, _secret):
        return jsonify({"error": "unauthorized"}), 401
    data = request.get_json(silent=True) or {}
    url = (data.get("url") or "").strip()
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
@members.owner_required
def test_telegram():
    # ★ F-02（2026-11-04）：補上站主專屬縱深防禦（原本僅依賴 before_request 的集中登入牆）。
    from telegram_bot import send_alert
    send_alert(f"✅ 系統測試 {SYSTEM['name']} v{SYSTEM['version']} 運行正常", "info")
    return jsonify({"status": "sent"})

@app.route("/health")
def health():
    return jsonify({"status": "ok", "version": SYSTEM["version"], "timestamp": datetime.now(timezone.utc).isoformat()})

@app.route("/api/diagnostics/universe_thresholds")
def diagnostics_universe_thresholds():
    """★ 新增：2026-09-26——唯讀診斷端點，回答「均量門檻調到多少張，全市場掃描
    會多納入幾檔股票」，供使用者在真正調整 config.py THRESH['min_avg_volume']
    （目前500張）之前先看到實際影響範圍，不用用猜的。見 stock_universe.py
    get_volume_threshold_distribution() 的說明。"""
    try:
        from stock_universe import get_volume_threshold_distribution
        return jsonify(get_volume_threshold_distribution())
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/diagnostics/fundamentals_extra")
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
        valuation = fetch_valuation_map()
        margin_short = fetch_margin_short_map()
        overlay = fetch_market_daytrading_overlay()
        if code:
            return jsonify({
                "code": code,
                "valuation": valuation.get(code),
                "margin_short": margin_short.get(code),
                "market_daytrading_overlay": overlay,
            })
        return jsonify({
            "valuation_coverage": len(valuation),
            "margin_short_coverage": len(margin_short),
            "market_daytrading_overlay": overlay,
            "sample_codes": list(valuation.keys())[:5],
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/diagnostics/quality_and_news")
def diagnostics_quality_and_news():
    """★ 新增：2026-09-28——使用者要求補上「獲利品質(毛利率/營業利益率趨勢)」
    跟「重大訊息公告(紅旗關鍵字)」，已接進 scanner.py 的評分邏輯（加減分，
    非硬性排除，理由見該檔案對應段落）。這個唯讀診斷端點讓人可以直接看到
    目前抓得到什麼資料、涵蓋幾檔股票，不用等下一次掃描才能檢視。query
    string 可傳 ?code=2330 只看單一檔。"""
    try:
        from fundamentals import fetch_profitability_quality_map, get_profitability_quality, fetch_material_news_risk_map
        code = (request.args.get("code") or "").strip()
        news = fetch_material_news_risk_map()
        if code:
            # 只有帶 ?code= 查單一檔時才呼叫 get_profitability_quality()
            # 做資料庫讀寫算趨勢——不帶 code 的整體檢視絕對不能對全市場
            # 900+ 檔都做一次，那是這次上線後修掉的效能問題（見
            # fundamentals.py fetch_profitability_quality_map() 的說明）。
            return jsonify({
                "code": code,
                "profitability_quality": get_profitability_quality(code),
                "material_news_risk": news.get(code),
            })
        quality = fetch_profitability_quality_map()  # 只抓資料+快取，不碰DB
        return jsonify({
            "profitability_quality_coverage": len(quality),
            "material_news_risk_hits": len(news),
            "sample_quality_codes": list(quality.keys())[:5],
            "sample_news_codes": list(news.keys())[:5],
            "note": "profitability_quality_coverage 是當期資料覆蓋率，不含季度趨勢；"
                    "trend 只在帶 ?code= 查單一檔時才會計算並寫入資料庫。",
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/diagnostics/pending_signals")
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


@app.route("/api/diagnostics")
def diagnostics():
    def chk(m):
        try: __import__(m); return "✅ 已安裝"
        except: return "❌ 未安裝"
    # ★ 修正：2026-08-30——使用者反覆問「FUGLE_API_KEY 到底有沒有生效」，之前完全沒有
    #   任何一個地方可以直接查證，只能翻 log、看有沒有出現 fugle 來源的資料，很不透明。
    #   這裡直接檢查金鑰是否存在，並且實際打一次富果 API 驗證金鑰真的能用（不是只檢查
    #   環境變數有沒有設定——設定了但打錯字、額度用完、金鑰失效這些情況，只檢查「有沒有
    #   設定」是看不出來的）。金鑰本身不外洩，只回傳有效/無效的判斷結果。
    fugle_key_set = bool(os.getenv("FUGLE_API_KEY", ""))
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
        "telegram_chat_id_set":      bool(TELEGRAM_CHAT_ID),
        "telegram_free_channel_set": bool(TELEGRAM_FREE_CHANNEL),
        "telegram_paid_channel_set": bool(TELEGRAM_PAID_CHANNEL),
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
    return jsonify({
        "python":           sys.version[:20],
        "yfinance":         chk("yfinance"),
        "apscheduler":      chk("apscheduler"),
        "requests":         chk("requests"),
        "flask":            chk("flask"),
        "telegram_token":   bool(TELEGRAM_BOT_TOKEN),
        **telegram_status,
        "fugle_api_key":    fugle_status,
        "ohlcv_cache":      ohlcv_cache_status,
        "macro_backfill":   macro_backfill_status,
        "template_dir":     TEMPLATE_DIR,
        "template_exists":  os.path.exists(os.path.join(TEMPLATE_DIR, "dashboard.html")),
        "scheduler_running":SCHEDULER_OK and scheduler.running if SCHEDULER_OK else False,
        "scheduled_jobs":  [j.id for j in scheduler.get_jobs()] if SCHEDULER_OK and scheduler.running else [],
    })

# ── 啟動 ──
def create_app():
    os.makedirs("instance", exist_ok=True)
    try:   # ★ 2026-12-02 P2：本版首頁資產先寫進資料庫，部署交接時另一台也拿得到
        import assets
        assets.persist()
    except Exception as e:
        logger.warning(f"assets.persist 失敗（不影響服務）: {e}")
    setup_scheduler()
    webhook_url = os.getenv("RENDER_EXTERNAL_URL", "")
    if webhook_url and TELEGRAM_BOT_TOKEN:
        try:
            from telegram_bot import set_webhook
            set_webhook(f"{webhook_url.rstrip('/')}{_TG_WEBHOOK_PATH}", secret_token=_tg_webhook_secret())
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
    hdr = {"User-Agent": "Mozilla/5.0"}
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
    for name, fn in (("market_overview", lambda: __import__("data_fetcher").fetch_market_overview()),
                     ("universe", lambda: __import__("stock_universe").build_full_universe()),
                     ("calendar", lambda: __import__("calendar_events").get_ex_dividend())):
        try:
            fn(); logger.info(f"預熱完成：{name}")
        except Exception as e:
            logger.warning(f"預熱失敗 {name}: {e}")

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
