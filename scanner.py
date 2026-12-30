"""
scanner.py — 全市場掃描引擎 v1.0
每日 16:30 盤後觸發，批次掃描 1000+ 檔台股
"""
import time, logging, threading, concurrent.futures, gc
from datetime import datetime, timezone, timedelta
from typing import List, Dict, Optional

logger = logging.getLogger(__name__)

from config import SIGNAL_THRESHOLDS as THRESH, CIRCUIT_BREAKER as CB, SYSTEM, TELEGRAM_CONFIG, \
    CORRELATION_GROUPS, MAX_PER_CORRELATION_GROUP, is_earnings_season


def _correlation_group_key(sector: str, ticker: str = "") -> str:
    """★ 新增：2026-09-16——把 sig["sector"] 這個字串對應到 CORRELATION_GROUPS
    裡定義的相關性群組（見 config.py 註解）。不在任何群組內的 sector 視為
    自成一組，不會跟其他未分組的 sector 共用曝險上限。

    ★ 修正：2026-09-18——使用者反映「這幾天訊號一直失敗/一直是0個」，稽核發現
    2026-09-17 全市場掃描 815 檔、193 檔通過評分門檻，_filter_and_rank() 卻把
    193 檔全部濾成 0 檔推播。追出來的高度可疑成因：sector 抓取失敗時（
    stock_universe._fetch_sector_info() 打 TWSE 產業分類 API，這個專案已經
    證實這類 TWSE 端點會 404/失敗，見 2026-08-30 同產業去重那次的對應防呆）
    原本的寫法會讓所有「不明產業」的候選全部落進同一個共用的「其他」桶，
    跟 MAX_PER_CORRELATION_GROUP（=2）比較——如果剛好有 2 筆既有持倉的
    sector 資料本身就是空字串（例如 ETF 類标的常常沒有明確產業分類），這個
    「其他」桶在還沒看任何一檔新候選之前就已經滿了，之後所有 sector 同樣
    抓取失敗的新候選，不管分數多高，全部會被判定「曝險已滿」直接跳過——而
    這個「曝險已滿」的判斷其實是假的，因為我們根本不知道這些標的實際上是
    不是真的同產業/高度連動，只是「不知道」而已。「不知道」不該被當成
    「已知且相同」來共用同一個曝險上限。這裡把不明 sector 的 fallback 改成
    用 ticker 讓每一檔自成一組（等於對「不明產業」的標的完全不設相關性上限
    ——沒有可靠的分類資訊時，寧可不限制，也不要用假分組誤傷彼此完全無關的
    候選）。"""
    for grp in CORRELATION_GROUPS:
        if sector in grp:
            return "|".join(grp)
    # ★ 修正：2026-09-24——這裡原本只把「空字串」sector 視為不明產業、給每檔
    # 自己的 key，但 stock_universe.build_universe() 實際上從來不會塞空字串
    # ——sector_map.get(s["code"], "其他") 找不到分類時，預設值就是字面上的
    # 「其他」這個字串（不是空字串）。結果就是真正常見的情況（TWSE 產業分類
    # API 沒有 ETF/部分 OTC 標的的資料，預設落到「其他」）完全沒被這個 if
    # 擋到，這些互不相干的標的還是全部共用同一個「其他」曝險桶，跟這次修正
    # 想解決的問題一模一樣，只是換了個字串觸發不到判斷式。這裡把「其他」也
    # 視為不明產業一併處理。
    if not sector or sector == "其他":
        return f"__unknown_sector__:{ticker}" if ticker else "其他"
    return sector

# ★ 修正：2026-09-03——重大 bug：_check_market_status() 之前會直接
# `THRESH["min_score"] = min(75, THRESH["min_score"] + 5)`，但 THRESH 就是
# config.py 裡 SIGNAL_THRESHOLDS 這個「同一個」dict 物件，被 scanner.py /
# signal_engine.py / backtester.py 三個檔案共用匯入。gunicorn worker 是長駐
# process、不會每天重啟，代表這個+5是「永久疊加、永不歸零」的：只要哪天
# 大盤偏弱觸發過一次 caution，門檻就從 65 變 70，下次又是 caution 天，
# 又變 75（觸頂），從此之後即使大盤恢復正常，門檻也永遠卡在 75，比原本
# 設計高 10 分，等於長期悄悄篩掉更多本來合格的訊號，且完全沒有任何 log
# 或機制會把它調回來。修正方式：每次開始新的一次掃描時，先把 min_score
# 重置回這個原始基準值，當次掃描如果偵測到大盤偏弱才臨時往上調，下一次
# 掃描又會重新從基準值開始，不會跨天累積。
_BASE_MIN_SCORE = THRESH["min_score"]


_ORPHANS = set()            # ★ 2026-12-02 Codex 實作規劃 P1：逾時後仍在背景跑的工作（觀測用，決定要不要加在途上限）
_ORPHANS_LOCK = threading.Lock()
_ORPHAN_PEAK = {"n": 0}


def _track_orphan(fut):
    with _ORPHANS_LOCK:
        _ORPHANS.add(fut)
        _ORPHAN_PEAK["n"] = max(_ORPHAN_PEAK["n"], len(_ORPHANS))

    def _done(f):
        with _ORPHANS_LOCK:
            _ORPHANS.discard(f)
    fut.add_done_callback(_done)


def resource_snapshot() -> Dict:
    """執行緒數、逾時仍在跑的工作數（含峰值）、常駐記憶體 MB。只讀，失敗回 None 欄位。"""
    rss = None
    try:
        with open("/proc/self/status") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    rss = round(int(line.split()[1]) / 1024)
                    break
    except Exception:
        pass
    with _ORPHANS_LOCK:
        n = len(_ORPHANS)
    return {"threads": threading.active_count(), "orphans_alive": n, "orphans_peak": _ORPHAN_PEAK["n"], "rss_mb": rss}


def _orphan_alert_threshold() -> int:
    import os
    try:
        return max(1, int(os.environ.get("ORPHAN_ALERT_THRESHOLD") or 8))
    except Exception:
        return 8


_ORPHAN_ALERT_COOLDOWN_SEC = 6 * 3600
_ORPHAN_ALERT_LAST = {"ts": 0.0}


def _orphan_alert(rs: Dict, background: bool = True) -> bool:
    """★ 12/05 稽核 F-04：逾時後仍在背景跑的工作只有計數、沒人看到。本次掃描峰值達門檻就告警站主。
    - 只告警，不限流、不改掃描。
    - 只送站主本人（private=True），網頁通知中心的系統類別會員看不到。
    - 6 小時冷卻，避免數字一變就再送；在背景執行緒送出，不拖延掃描完成。回傳是否已排入告警。"""
    try:
        peak, alive, thr = int(rs.get("orphans_peak") or 0), int(rs.get("orphans_alive") or 0), _orphan_alert_threshold()
        if peak < thr:
            return False
        now = time.time()
        with _ORPHANS_LOCK:
            if now - _ORPHAN_ALERT_LAST["ts"] < _ORPHAN_ALERT_COOLDOWN_SEC:
                return False
            _ORPHAN_ALERT_LAST["ts"] = now
        rss = rs.get("rss_mb")
        msg = (f"⚠️ 掃描逾時的背景工作偏多：本次峰值 {peak} 條、掃描結束時仍有 {alive} 條在跑（門檻 {thr}）\n"
               f"影響：會多占執行緒與記憶體（目前執行緒 {rs.get('threads')}、記憶體 {rss if rss is not None else '—'} MB），"
               f"網站可能變慢；掃描結果不受影響（逾時的個股已略過或晚到補收）。\n"
               f"建議：看日誌哪些來源逾時；若連續出現，再評估是否加在途上限（需另行核准）。6 小時內不再重複通知。")

        def _send():
            try:
                from telegram_bot import send_alert
                send_alert(msg, "warning", private=True)
            except Exception as e:
                logger.warning(f"逾時背景工作告警送出失敗：{e}")
        if background:
            threading.Thread(target=_send, name="orphan-alert", daemon=True).start()
        else:
            _send()
        return True
    except Exception as e:
        logger.warning(f"逾時背景工作告警失敗（不影響掃描）：{e}")
        return False


# ★ 2026-12-05 稽核 SYS-10：正式訊號「已入帳、推播前」的對帳標記。08:20 定案（含 08:55 備援）先寫資料庫、
# 再推播；中間若被部署或重啟打斷，訊號已在資料庫（網站看得到），但 Telegram 沒推，而且定案完成標記已寫，
# 不會再跑一次。入帳前寫下標記、推播步驟結束後清除；之後（開機或下一場掃描開始時）看到超過
# PUSH_PENDING_STALE_SEC 仍未清除的標記，就通知站主。不自動補發：推播是否已部分送出無法確定，與投遞帳本
# 「結果不明不自動重送」的原則一致。
def _alert_qty_quarantine(sig: Dict, qr) -> None:
    """進行中訊號股數無法可信解析或為 0：結算會隔離它、它也不會自己到期。每筆訊號只通知站主一次（30 天內）。"""
    try:
        from state_store import store
        sid = sig.get("id") or f"{sig.get('ticker')}:{sig.get('generated_at')}"
        if store.claim_notice(f"alert:qty_quarantine:{sid}", 30 * 86400):
            from telegram_bot import send_alert
            send_alert(f"⚠️ 進行中訊號 {sig.get('name') or ''}（{sig.get('code') or sig.get('ticker') or sid}）股數"
                       f"{'為 0' if qr.status == 'zero' else '無法解析（' + str(qr.status) + '）'}，系統不會自動結算或到期，"
                       f"仍計入持倉檔數。請到網站確認並手動處理。", "warning", private=True)
    except Exception as e:
        logger.warning(f"_alert_qty_quarantine: {e}")


def _alert_unresolvable(sig: Dict) -> None:
    """缺停損價（或代號、方向）的進行中訊號無法自動結算：每筆訊號只通知站主一次（30 天內）。"""
    try:
        from state_store import store
        sid = sig.get("id") or f"{sig.get('ticker')}:{sig.get('generated_at')}"
        miss = [n for k, n in (("ticker", "代號"), ("direction", "方向"), ("stop_loss", "停損價")) if not sig.get(k)]
        logger.warning(f"_resolve_pending_signals: 訊號 {sid} 缺{'、'.join(miss)}，無法自動結算")
        if store.claim_notice(f"alert:unresolvable:{sid}", 30 * 86400):
            from telegram_bot import send_alert
            send_alert(f"⚠️ 進行中訊號 {sig.get('name') or ''}（{sig.get('code') or sig.get('ticker') or sid}）缺{'、'.join(miss)}，"
                       f"系統無法自動結算，風險面板也無法計算它的停損風險。請到網站確認並手動處理。", "warning", private=True)
    except Exception as e:
        logger.warning(f"_alert_unresolvable: {e}")


def _alert_no_entry_price(sig: Dict, gen_date: str, limit_days: int) -> None:
    """S01：超過到期日＋寬限仍沒有任何有效開盤價 → 無法確認進場，也就無法結算。每筆只通知站主一次（30 天內）。"""
    try:
        age = (datetime.now(timezone(timedelta(hours=8))).date() - datetime.strptime(gen_date, "%Y-%m-%d").date()).days
        if age < limit_days:
            return
        from state_store import store
        sid = sig.get("id") or f"{sig.get('ticker')}:{sig.get('generated_at')}"
        if store.claim_notice(f"alert:no_entry_price:{sid}", 30 * 86400):
            from telegram_bot import send_alert
            send_alert(f"⚠️ 進行中訊號 {sig.get('name') or ''}（{sig.get('code') or sig.get('ticker') or sid}）從 {gen_date} 起"
                       f"沒有任何有效開盤價，無法確認進場，系統不結算、仍占一個持倉名額。請到網站確認並手動處理。", "warning", private=True)
    except Exception as e:
        logger.warning(f"_alert_no_entry_price: {e}")


# 一批一個鍵 signal_push_pending:{run_id}。各批只寫、只刪自己的鍵，部署交接時新舊實例同時寫入也不會互相覆寫
# （原本單一鍵／單一字典要「讀出、合併、整包寫回」，兩台交錯時後寫者會蓋掉先寫者）。
PUSH_PENDING_PREFIX = "signal_push_pending:"
PUSH_PENDING_STALE_SEC = 600      # 入帳到推播通常幾秒內完成；未滿 10 分鐘可能是另一台正在推播，不判定
# 「未推播通知」的登記是租約，不是長期去重：通知成功就刪標記（不會再被對帳通知），所以只需擋住
# 「同一時間兩台一起通知」。程序在登記後、送出前被砍掉，租約到期後對帳可以接手，不會永遠無人通知（Codex 12/05 第3輪）
UNPUSHED_NOTICE_LEASE_SEC = 1800


def _push_pending_mark(run_id: str, slot: str, signals: List[Dict]) -> None:
    if not signals:
        return
    try:
        from state_store import store
        ok = store.set_meta(PUSH_PENDING_PREFIX + str(run_id), {
            "run_id": run_id, "slot": slot, "at": datetime.now(timezone.utc).isoformat(),
            "tickers": [s.get("ticker") for s in signals][:50],
            "names": [f"{s.get('name') or ''}（{s.get('code') or s.get('ticker') or ''}）" for s in signals][:20],
        })
        if not ok:
            logger.error(f"待推播標記寫入失敗（run_id={run_id}）：這批若在推播前被中斷，將無法自動發現")
    except Exception as e:
        logger.warning(f"寫入待推播標記失敗（不影響掃描）: {e}")


def _push_pending_clear(run_id: str) -> None:
    try:
        from state_store import store
        store.delete_meta(PUSH_PENDING_PREFIX + str(run_id))
    except Exception as e:
        logger.warning(f"清除待推播標記失敗: {e}")


_PUSH_STATUS_ZH = {
    "skipped": "今天這個時段已推播過，這批新訊號沒有推送（例如 08:20 定案失敗、改由 08:55 備援定案）",
    "partial": "有訊號沒送達任何對象",
    "terminal": "有訊號沒送達任何對象（帳本不會自動重送）",
    "error": "推播途中出錯，可能只送出一部分",
}


def _push_pending_narrow(run_id: str, signals: List[Dict], status: str) -> None:
    """推播回報後已知原因（以及 partial 時是哪幾檔沒送達）：寫回待推播標記，入帳時間不變。
    即時通知若送不出去，之後的對帳才會列對名單與原因，不會退回整批（Codex 12/05 第5輪）。"""
    try:
        from state_store import store
        key = PUSH_PENDING_PREFIX + str(run_id)
        cur = store.get_meta(key)
        if not isinstance(cur, dict) or not cur:
            return
        cur = dict(cur, reason=status,
                   tickers=[s.get("ticker") for s in signals][:50],
                   names=[f"{s.get('name') or ''}（{s.get('code') or s.get('ticker') or ''}）" for s in signals][:20])
        # 只更新還在的標記：另一台若剛對帳完並刪除，不可把它插回去（否則會重複通知）
        if not store.update_meta_existing(key, cur):
            logger.warning(f"待推播標記沒有更新（已被刪除或寫入失敗；若仍在，對帳會列出整批）run_id={run_id}")
    except Exception as e:
        logger.warning(f"更新待推播標記失敗（對帳仍會列出整批）: {e}")


_RESUME_NOTE = "08:55 定案備援會依投遞帳本補送還沒送出的（已送達或狀態不明的不會重送）。"
_RESUME_NOTE_RECHECK = "定案時窗內的複查會依投遞帳本補送還沒送出的（已送達或狀態不明的不會重送）。"


def _notify_unpushed_now(run_id: str, slot: str, signals: List[Dict], status: str, resume_note: Optional[str] = None,
                         guard=None) -> None:
    """推播回報不是 sent／dup 時當場私訊站主（不等下一次對帳，08:55 備援的下一次對帳要到盤後）。
    與對帳共用同一個去重鍵，同一批只通知一次；通知送不出去就撤銷登記、保留標記，交給對帳再試。
    名單是空的＝這批沒有任何訊號入帳成功（入帳失敗另有告警），沒有「已入帳未推播」的訊號，清除標記，
    免得對帳把沒入帳的標的誤報成推播中斷（Codex 12/05 第 8 輪）。"""
    if not signals:
        _push_pending_clear(run_id)
        return
    _push_pending_narrow(run_id, signals, status)
    claimed, key = False, f"alert:unpushed:{run_id}"
    try:
        from state_store import store
        from telegram_bot import send_alert
        if not store.claim_notice(key, UNPUSHED_NOTICE_LEASE_SEC):
            return
        claimed = True
        names = "、".join(f"{s.get('name') or ''}（{s.get('code') or s.get('ticker') or ''}）" for s in signals[:20])
        ok = send_alert(f"🚨 {slot} 場次有 {len(signals)} 筆正式訊號未確認推播完成"
                        f"（{_PUSH_STATUS_ZH.get(status, status)}）：{names}\n"
                        f"這些訊號已寫入資料庫，請到網站「今日訊號」確認；"
                        + (resume_note or "Telegram 沒有自動補發（避免重複）。"),
                        "error", private=True, guard=guard)      # 正式掃描途中失去執行權就不送（第 7 輪 Codex HIGH-3）
        if ok is False:
            store.release_notice(key)
            logger.warning(f"未推播訊號即時通知送不出去，保留標記交給對帳（run_id={run_id}）")
            return
        _push_pending_clear(run_id)
    except Exception as e:
        if claimed:         # 已登記卻沒送出：撤銷登記，讓對帳不必等租約到期
            try:
                store.release_notice(key)
            except Exception:
                pass
        logger.warning(f"未推播訊號即時通知失敗（標記保留，交給對帳）: {e}")


def _batch_age(b: Dict, now: datetime) -> float:
    try:
        at = datetime.fromisoformat(str(b.get("at")).replace("Z", "+00:00"))
        if at.tzinfo is None:
            at = at.replace(tzinfo=timezone.utc)
        return (now - at).total_seconds()
    except Exception:
        return PUSH_PENDING_STALE_SEC          # 時間讀不到：視為已過期，寧可多通知一次


def scan_unpushed(where: str, now: Optional[datetime] = None) -> Dict:
    """對帳一次：超過 PUSH_PENDING_STALE_SEC 的待推播批次各通知站主一次並刪除；未滿時間的保留。
    回傳 {"read_ok", "found", "waiting", "held", "retry"}，讓開機對帳用同一次讀取的結果決定要不要稍後再查：
    held＝另一台持有通知租約（它若中途被砍掉，要等租約到期才能接手）；retry＝通知送不出去、標記保留。"""
    res = {"read_ok": False, "found": 0, "waiting": 0, "held": 0, "retry": 0}
    try:
        from state_store import store
        st, rows = store.list_meta_prefix(PUSH_PENDING_PREFIX)
        if st != "ok":
            return res
        res["read_ok"] = True
        now = now or datetime.now(timezone.utc)
        for key, cur in rows.items():
            if not isinstance(cur, dict) or not cur:
                store.delete_meta(key)
                continue
            if _batch_age(cur, now) < PUSH_PENDING_STALE_SEC:
                res["waiting"] += 1
                continue
            res["found"] += 1
            rid = cur.get("run_id") or key[len(PUSH_PENDING_PREFIX):]
            names = "、".join(cur.get("names") or []) or "、".join(str(t) for t in (cur.get("tickers") or []))
            n = len(cur.get("tickers") or [])
            logger.error(f"scan_unpushed({where}): {cur.get('slot')} 場次 {n} 筆訊號未確認推播完成 run_id={rid}")
            if not store.claim_notice(f"alert:unpushed:{rid}", UNPUSHED_NOTICE_LEASE_SEC):
                # 另一台正在通知（租約未到期）：不刪標記，讓通知成功的那台刪；對方送不出去會撤銷登記，
                # 對方中途被砍掉則租約到期後由下一輪對帳接手。不因「放太久」就刪，否則可能一次都沒通知到站主
                res["held"] += 1
                continue
            try:
                from telegram_bot import send_alert
                reason = cur.get("reason")
                ok = send_alert(f"🚨 {cur.get('slot')} 場次有 {n} 筆正式訊號未確認推播完成"
                                + (f"（{_PUSH_STATUS_ZH.get(reason, reason)}）：{names}\n"
                                   f"這些訊號已寫入資料庫，請到網站「今日訊號」確認；Telegram 沒有自動補發（避免重複）。"
                                   if reason else
                                   f"（服務可能在入帳或推播途中被中斷）：{names}\n"
                                   f"這些訊號可能已寫入資料庫（部分或全部），請到網站「今日訊號」確認；"
                                   f"Telegram 沒有自動補發（無法確定是否已部分送出，避免重複）。"), "error", private=True)
                if ok is False:          # 三個管道都沒收下（None＝舊介面／測試替身，視為已送）
                    raise RuntimeError("所有通知管道都送不出去")
            except Exception as e:
                # 通知沒送出：撤銷去重登記、保留標記，下一輪對帳再試（不能讓這批訊號就此無人知道）
                logger.warning(f"未推播訊號通知失敗，保留標記下輪再試: {e}")
                store.release_notice(f"alert:unpushed:{rid}")
                res["retry"] += 1
                continue
            store.delete_meta(key)
        return res
    except Exception as e:
        logger.warning(f"scan_unpushed({where}): {e}")
        return res


def check_unpushed_signals(where: str, now: Optional[datetime] = None) -> bool:
    """回傳是否發現過期（推播沒完成）的批次。"""
    return scan_unpushed(where, now)["found"] > 0


LEASE_TTL_SEC = 180
LEASE_RENEW_SEC = 60
# ★ 2026-12-06 F-05／SYS-03（站主核准）：取得執行權遇資料庫錯誤時重試 3 次（兩次間隔如下），仍失敗就拒絕執行並通知站主；
# 續約連續失敗、距上次確認持有已接近 TTL（留 LEASE_SAFETY_SEC 安全餘裕）就視為失去執行權、停止寫入。
LEASE_ACQUIRE_ATTEMPTS = 3
LEASE_ACQUIRE_RETRY_DELAYS = (2, 5)
LEASE_SAFETY_SEC = 15
# 2026-12-06（稽核代理補充）：掃描卡住時租約會被無限續約、看門狗以為「還在跑」。持有超過這個時間就通知站主一次
# （不中斷：慢不等於壞；交給站主判斷）。正常一場掃描遠低於此（各場看門狗在 30～50 分鐘後檢查）。
LEASE_LONG_HOLD_SEC = 90 * 60
_mono = time.monotonic           # 測試可替換（不要替換全域 time.monotonic）
_ACQ_ERR_ALERTED: Dict[str, float] = {}


FINAL_STATE_READ_RETRY_DELAYS = (1.5, 1.5)    # 08:20 開跑前讀定案狀態遇錯：重讀 2 次（共 3 次）


class FinalStateWriteError(RuntimeError):
    """08:20 定案結果寫不進持久狀態：不入帳、不推播（fail-closed），交給 08:55 備援（Codex R1#3）。"""


class LeaseLostError(RuntimeError):
    """執行權已失去（被接手或續約失敗超過 TTL）：本次掃描中止，不再寫入、不推播（F-05）。"""


def _lease_alert(msg: str, notice_key: Optional[str] = None, ttl: int = 6 * 3600) -> bool:
    """執行權相關告警（只給站主）。notice_key 有值時跨實例去重；資料庫故障時去重登記會放行（寧可多一則）。
    回傳是否已通知（含「別台已通知過」）；所有管道都沒收下時撤銷去重登記、回 False，讓呼叫端稍後再試。"""
    claimed = False
    try:
        from state_store import store
        if notice_key:
            if not store.claim_notice(notice_key, ttl):
                return True
            claimed = True
        from telegram_bot import send_alert
        if send_alert(msg, "error", private=True) is False:
            raise RuntimeError("所有通知管道都沒收下")
        return True
    except Exception as e:
        logger.warning(f"執行權告警推播失敗: {e}")
        if claimed:
            try:
                store.release_notice(notice_key)
            except Exception:
                pass
        return False


def _instance_id() -> str:
    import os
    import socket
    return f"{os.environ.get('RENDER_INSTANCE_ID') or socket.gethostname()}:{os.getpid()}"


class _RunLease:
    """★ 2026-12-02 Codex 審查 [01]：跨實例執行權。同一個掃描時段（日期＋時段）同時只有一台能跑；
    持有期間背景每 60 秒續約，程序被砍掉時 3 分鐘後失效，讓看門狗／補跑接手。
    寫入正式訊號前再確認一次仍是持有者（fence），避免租約被接手後舊的那台還寫入、推播。
    ★ 2026-12-06 F-05：取得時資料庫出錯重試 3 次仍失敗即拒絕（acquire_error=True）；續約出錯時以「上次確認持有的時間」
    判斷，超過 TTL（減安全餘裕）就視為失去執行權（lost=True，之後不會再恢復）。"""

    def __init__(self, key: str):
        import uuid
        self.key = key
        self.holder = f"{_instance_id()}:{uuid.uuid4().hex[:8]}"
        self.lost = False
        self.acquire_error = False
        self._ok_at = None            # 上次確認仍持有（取得／續約成功）時的 _mono()
        self._acq_at = None
        self._long_alerted = False
        self._stop = threading.Event()
        self._t = None

    def acquire(self) -> bool:
        from state_store import store
        for i in range(LEASE_ACQUIRE_ATTEMPTS):
            t0 = _mono()
            st = store.acquire_lease_status(self.key, self.holder, LEASE_TTL_SEC)
            if st == "ok":
                self._ok_at = self._acq_at = t0
                self._t = threading.Thread(target=self._loop, daemon=True, name=f"lease-{self.key}")
                self._t.start()
                return True
            if st == "held":
                return False
            if i < LEASE_ACQUIRE_ATTEMPTS - 1:
                time.sleep(LEASE_ACQUIRE_RETRY_DELAYS[min(i, len(LEASE_ACQUIRE_RETRY_DELAYS) - 1)])
        self.acquire_error = True
        msg = (f"🛑 取得執行權失敗：{self.key}（資料庫連線異常，重試 {LEASE_ACQUIRE_ATTEMPTS} 次）。"
               f"為避免部署交接時兩台各寫一筆，本次不執行；看門狗／備援稍後會再試，請檢查資料庫狀態。")
        logger.error(msg)
        # 資料庫故障中：不靠資料庫去重，改在本程序內同一把租約 30 分鐘最多通知一次
        last = _ACQ_ERR_ALERTED.get(self.key)
        if last is None or _mono() - last >= 1800:
            _ACQ_ERR_ALERTED[self.key] = _mono()
            if not _lease_alert(msg):
                _ACQ_ERR_ALERTED.pop(self.key, None)      # 沒送出：不節流，下次再試（Codex R2#11）
        return False

    def _renew(self) -> bool:
        """續約一次並更新狀態；回傳是否仍持有。"""
        if self.lost:
            return False
        from state_store import store
        t0 = _mono()
        st = store.renew_lease_status(self.key, self.holder, LEASE_TTL_SEC)
        if st == "ok":
            self._ok_at = t0
            return True
        if st == "lost":
            self.lost = True
            logger.error(f"執行權 {self.key} 已被其他實例接手或已逾期（本機續約失敗）")
            return False
        t1 = _mono()                 # 以呼叫返回後的時間判斷（資料庫呼叫可能卡很久才失敗；Codex R1#2）
        since = t1 - (self._ok_at if self._ok_at is not None else t1)
        if since >= LEASE_TTL_SEC - LEASE_SAFETY_SEC:
            self.lost = True
            msg = (f"🛑 執行權 {self.key}：續約連續失敗已 {int(since)} 秒（超過租約期限），視為失去執行權，"
                   f"本次不再寫入、不推播；看門狗／備援會接手。請檢查資料庫狀態。")
            logger.error(msg)
            _lease_alert(msg)
            return False
        logger.warning(f"執行權 {self.key} 續約失敗（資料庫錯誤），距上次確認 {int(since)} 秒，仍在期限內")
        return True

    def overdue(self) -> bool:
        """不等背景續約返回：距上次確認持有已超過 TTL−安全邊際（續約呼叫卡住時 lost 還來不及設）→ 視為失去（Codex R2#1）。"""
        if self.lost:
            return True
        if self._ok_at is not None and _mono() - self._ok_at >= LEASE_TTL_SEC - LEASE_SAFETY_SEC:
            self.lost = True
            logger.error(f"執行權 {self.key}：距上次確認持有已超過租約期限（續約未返回），視為失去執行權")
            return True
        return False

    def _check_long_hold(self):
        if self._long_alerted or self._acq_at is None:
            return
        held = _mono() - self._acq_at
        if held >= LEASE_LONG_HOLD_SEC:
            self._long_alerted = True
            msg = (f"⚠️ 執行權 {self.key} 已持續持有 {int(held // 60)} 分鐘（上限 {LEASE_LONG_HOLD_SEC // 60} 分鐘），"
                   f"掃描可能卡住；租約仍持續續約，看門狗會以為還在跑。請到維運中心確認，必要時重新啟動服務。")
            logger.error(msg)
            if not _lease_alert(msg, notice_key=f"alert:lease_long:{self.key}", ttl=24 * 3600):
                self._long_alerted = False           # 沒送出：下一次續約（約 1 分鐘後）再試（Codex R1#12）

    def _loop(self):
        while not self._stop.wait(LEASE_RENEW_SEC):
            if not self._renew():
                return
            self._check_long_hold()

    def still_held(self) -> bool:
        return self._renew()

    def release(self):
        self._stop.set()
        try:
            from state_store import store
            store.release_lease(self.key, self.holder)
        except Exception:
            pass


class TWScanEngine:

    def __init__(self):
        self.signals_today: List[Dict] = []
        self._tl_target = threading.local()      # 每個執行緒這一輪固定的進場日（第 8 輪 HIGH-2）
        self.scan_count:    int        = 0
        # ★ 修正：2026-09-18——last_scan_at 原本只存在記憶體裡，process 一
        # 重啟（不管是部署、還是 2026-09-03/2026-09-18 那種被平台強制重啟的
        # 情況）就歸零，job_scan_watchdog() 因此在重啟後的第一次檢查會誤判
        # 成「最後一次掃描時間：從未執行過」——即使前幾天掃描明明都正常跑完，
        # 只是process換了一個新的而已。這裡啟動時改成從 DB 的 meta 表讀回
        # 上次真正掃描完成的時間，讓這個狀態能跨越 process 重啟存活，
        # watchdog 的警示訊息才會準確反映「真的有多久沒掃描」，而不是「這個
        # process活了多久」。用 try/except 包住，DB 在啟動當下還沒準備好時
        # 不影響其餘啟動流程。
        self.last_scan_at:  str        = ""
        try:
            from state_store import store
            self.last_scan_at = store.get_meta("last_scan_at", "") or ""
        except Exception as e:
            logger.warning(f"TWScanEngine.__init__: 讀取 last_scan_at 失敗（不影響啟動）: {e}")
        self.scan_errors:   List[str]  = []
        # ★ 修正：2026-10-05——使用者回報「今日訊號 Telegram 有推、網頁卻完全沒有」。
        # 根因：signals_today 只存在記憶體，Render 每次部署/重啟/休眠喚醒 process 就
        # 歸零，網頁讀的 /api/state 就變成 0 筆，但訊號早已寫進資料庫、TG 也早就推出去
        # 了。這裡啟動時從 DB 還原「最近一次掃描日」的訊號，讓網頁與 TG 看到同一份事實。
        try:
            from state_store import store as _st
            import json as _json
            recent = _st.get_recent_signals(limit=60, days_back=7)
            if recent:
                from state_store import tpe_date_of as _tpd
                latest_day = _tpd(recent[0].get("generated_at"))      # 臺北日期（UTC 會把 06:00 掃描算成前一天）
                restored = []
                for r in recent:
                    if _tpd(r.get("generated_at")) != latest_day:
                        continue
                    try:
                        d = _json.loads(r.get("raw_json") or "{}")
                    except Exception:
                        d = {}
                    if not d:
                        d = dict(r)
                    d["status"] = r.get("status", d.get("status", "active"))
                    d["result"] = r.get("result", d.get("result", "pending"))
                    restored.append(d)
                self.signals_today = restored
                logger.info(f"TWScanEngine: 從資料庫還原 {len(restored)} 筆最近一次掃描（{latest_day}）的訊號")
        except Exception as e:
            logger.warning(f"TWScanEngine.__init__: 還原今日訊號失敗（不影響啟動）: {e}")
        # ★ 修正：2026-09-03——原本 run_daily_scan() 沒有任何「正在掃描中」的鎖，
        # 如果排程的每日掃描（16:30）跟手動觸發的 /api/scan/force（或使用者連點
        # 兩次網站上的「立即掃描」按鈕）同時執行，兩個掃描會同時打相同的資料來源
        # API、同時寫入 self.signals_today / SQLite，訊號可能重複推播兩次到
        # Telegram，且更容易把上游 API 打到限流。這裡加一個簡單的執行鎖，掃描
        # 進行中時直接跳過，不會排隊等待（避免使用者連點時卡住一堆執行緒）。
        self._scan_lock:    threading.Lock = threading.Lock()
        # ★ 新增：2026-09-16——使用者質疑「盤中完全沒有掃描」是否合理。查證業界
        # 波段(swing)作法後，「盤前+盤後各檢查一次」本身是常見、正常的節奏，並非
        # 這裡設計有誤；但那個節奏的前提是「使用者在券商那邊真的掛了停損限價單」，
        # 券商會在盤中價格觸及時自動執行，不需要系統盯盤。這個專案目前只是「訊號
        # 推播」，不會幫使用者自動下單（FUBON_CONFIG.auto_trade=False），使用者是否
        # 真的在自己券商那邊掛了對應的停損單，系統無從得知也無法強制。也就是說，
        # 如果使用者沒有另外掛停損單、只靠這個 Bot 的訊息操作，原本的設計會讓「今天
        # 盤中已經跌破停損」這件事，要等到「明天」盤後掃描（用明天的日K高低點回頭
        # 判斷）才會發現、推播——足足慢了一個交易日，這段時間帳戶已經暴露在遠超過
        # 原訂 2% 的風險之下都不會有任何提醒。這裡加一層「盤中安全網」：只做價格比對
        # +即時警示，不寫入資料庫、不影響 _resolve_pending_signals() 既有的權威結算
        # 邏輯（那個仍然用日K高低點判斷，維持跟回測一致的績效計算方式），純粹是讓
        # 使用者能在當天、而不是隔天才知道「這筆訊號已經到價」。同一筆訊號同一天只
        # 警示一次，避免每小時洗版。
        self._intraday_alerted: Dict = {"date": "", "ids": set()}

    @property
    def is_scanning(self) -> bool:
        return self._scan_lock.locked()

    # 掃描模式："close"＝盤後 16:30 正式掃描；"premarket"＝盤前 08:20 掃描（用昨日收盤日 K＋隔夜資訊與最新處置／暫停名單）。
    # 盤前模式不寫 last_scan_at（避免掩蓋 17:00 看門狗對盤後掃描的檢查）、不佔用「今日盤後報告已送出」旗標，只推新訊號與簡短摘要。
    _mode = "close"
    # ★ 2026-11-29 一天 5 次正式掃描（使用者核准，見 docs/ops/SCAN_5X_DESIGN_1129.md）：
    # "addon"＝18:30／22:00／06:00 補發掃描，行為比照盤前（只推這個交易時段還沒推過的新訊號、不寫學習資料）。
    _slot = "1630"

    @property
    def _is_addon(self) -> bool:
        return self._mode in ("premarket", "addon")

    _lease: Optional[_RunLease] = None
    _skip_tls = threading.local()

    @property
    def last_skip_reason(self) -> Optional[str]:
        """本執行緒最近一次 run_daily_scan 的略過原因（各執行緒各自一份，避免別的觸發覆蓋；Codex R2#9）。"""
        return getattr(self._skip_tls, "v", None)

    @last_skip_reason.setter
    def last_skip_reason(self, v):
        self._skip_tls.v = v

    def run_daily_scan(self, mode: str = "close", slot: Optional[str] = None, manual: bool = False) -> Optional[Dict]:
        """manual＝站主手動「立即掃描」：不因「今天這個時段已完成」而跳過，但仍要取得跨實例執行權。"""
        self.last_skip_reason = None       # 看門狗據此判斷「被執行權擋下」不扣自動重試額度（Codex R1#10）
        if not self._scan_lock.acquire(blocking=False):
            logger.warning("run_daily_scan: 已有掃描正在進行中，本次觸發跳過")
            self.last_skip_reason = "busy"
            return None
        lease = None
        _pinned, _prev_pin = False, None
        try:
            # 這一輪固定進場日（第 8 輪 HIGH-2）。放在 try 裡：算日期出錯也會走 finally 釋放掃描鎖（第 9 輪 HIGH-2）
            _prev_pin = self._pin_target(self.target_session())
            _pinned = True
            mode = mode if mode in ("close", "premarket", "addon") else "close"
            slot_r = slot or {"close": "1630", "premarket": "0820"}.get(mode, "addon")
            today = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d")
            try:
                from state_store import store
                if not manual and store.get_meta(f"scan_slot_done:{today}:{slot_r}"):
                    logger.warning(f"run_daily_scan: {today} {slot_r} 已完成（可能由另一個實例執行），本次排程觸發跳過")
                    self.last_skip_reason = "slot_done"
                    return None
            except Exception as e:
                logger.warning(f"run_daily_scan: 讀取時段完成標記失敗（{e}），照常執行")
            lease = _RunLease(f"scan:{today}:{slot_r}")
            if not lease.acquire():
                if lease.acquire_error:      # F-05：資料庫故障無法確認執行權 → 拒絕（已通知站主），不再放行
                    logger.error(f"run_daily_scan: {today} {slot_r} 無法取得執行權（資料庫錯誤），本次不執行")
                    self.last_skip_reason = "lease_error"
                else:
                    logger.warning(f"run_daily_scan: {today} {slot_r} 已由另一個實例執行中（部署交接期間），本次跳過")
                    self.last_skip_reason = "lease_held"
                lease = None
                return None
            # 取得執行權後再讀一次完成標記：另一台（看門狗或開機補跑）可能在我們第一次檢查後才跑完並釋放執行權
            # （Codex 最終交叉檢查 2026-12-03）
            try:
                from state_store import store
                if not manual and store.get_meta(f"scan_slot_done:{today}:{slot_r}"):
                    logger.warning(f"run_daily_scan: {today} {slot_r} 取得執行權時已由另一個實例完成，本次跳過")
                    self.last_skip_reason = "slot_done"
                    return None
            except Exception as e:
                logger.warning(f"run_daily_scan: 取得執行權後讀取完成標記失敗（{e}），照常執行")
            if not manual and self._final_already_decided(slot_r):
                self.last_skip_reason = "final_decided"
                return None
            self._lease = lease
            self._mode, self._slot = mode, slot_r
            self._slot_day = today      # 2026-12-06 #4：完成標記寫回進場時的日期（22:00 場次跨午夜才跑完也記在原場次）
            check_unpushed_signals(f"{slot_r} 掃描開始")   # SYS-10：上一批入帳後未推播完成 → 通知站主
            job = None
            try:
                import jobrun
                job = jobrun.SLOT_JOB.get(slot_r)
                if job:
                    jobrun.start(job)
            except Exception:
                job = None
            try:
                res = self._run_daily_scan_impl()
            except (LeaseLostError, FinalStateWriteError) as e:
                # F-05：失去執行權 → 中止，不寫完成標記、不推播（接手的那台或看門狗／備援會完成這個場次）
                # NEW-04：定案結果寫不進持久狀態 → 同樣中止（尚未入帳、推播），交給 08:55 備援
                logger.error(f"run_daily_scan: {today} {slot_r} 中止：{e}")
                self.last_skip_reason = "lease_lost" if isinstance(e, LeaseLostError) else "state_write_error"
                if job:
                    jobrun.finish(job, "failed", reason=self.last_skip_reason)
                return None
            except Exception as e:
                if job:
                    jobrun.finish(job, "failed", reason=type(e).__name__)
                raise
            if job:
                sent = (res or {}).get("signals_sent") if isinstance(res, dict) else None
                _rs, _why = ("zero" if sent == 0 else "ok") if res else "failed", None if res else "no_result"
                if res and sent == 0:                    # S04：停發原因與正常零檔分開
                    if slot_r == "0820" and getattr(self, "_cons_calc_failed", False):
                        _rs, _why = "failed", "consensus_calc_error"
                    elif getattr(self, "_stop_reason", None):
                        _rs, _why = self._stop_reason
                jobrun.finish(job, _rs, reason=_why, detail=f"sent={sent}" if sent is not None else None)
            return res
        finally:
            self._mode = "close"
            self._slot = "1630"
            self._slot_day = None
            self._lease = None
            try:
                try:
                    if _pinned:
                        self._pin_target(_prev_pin)
                finally:
                    if lease:
                        lease.release()        # 還原固定日期出錯也照樣釋放執行權（第 10 輪 LOW）
            finally:
                self._scan_lock.release()      # 清理出錯也一定釋放掃描鎖（第 9 輪 HIGH-2）

    @staticmethod
    def _market_stop_reason(market_overview):
        """S04：大盤資料讓新訊號停發的原因（只供排程紀錄）。讀不到或缺關鍵欄位＝blocked；熔斷正常觸發＝zero。"""
        try:
            from risk_manager import check_market_circuit_breaker
            mo = market_overview if isinstance(market_overview, dict) else {}
            if mo.get("market_status") == "data_error":
                return ("blocked", "market_data")
            mc = check_market_circuit_breaker(mo)
            if mc.get("action") == "stop_buy":
                return ("zero", "market_stop_buy")
            return None if mc.get("data_available") is True else ("blocked", "market_data")
        except Exception as e:
            logger.warning(f"_market_stop_reason: {type(e).__name__}")
            return ("blocked", "market_data")

    @staticmethod
    def _jobrun_final(result, reason=None, detail=None):
        try:
            import jobrun
            jobrun.finish("final", result, reason=reason, detail=detail)
        except Exception:
            pass

    def _final_already_decided(self, slot_r: str) -> bool:
        """08:20 定案場次（非手動）：這個進場日已有定案狀態或完成標記（含讀不到）→ 不重新定案，交給 08:55 備援依狀態續做。
        開機補跑／看門狗與原掃描交錯時，避免在已入帳或已推播之後又以新行情重新定案（Codex R1#5）。"""
        try:
            from config import SESSION_CONSENSUS as C
            if not C.get("enabled") or slot_r != C.get("final_slot", "0820"):
                return False
            from state_store import store
            target = self._cur_target()
            for i in range(len(FINAL_STATE_READ_RETRY_DELAYS) + 1):
                s1, v1 = store.read_meta(f"consensus_done:{target}")
                s2, v2 = store.read_meta(self.CSTATE_PREFIX + target)
                if "error" not in (s1, s2) or i >= len(FINAL_STATE_READ_RETRY_DELAYS):
                    break
                # 暫時性讀取錯誤：稍候重讀，不因一次失敗就整場跳過 08:20（獨立複審 R4 LOW）
                logger.warning(f"run_daily_scan: 讀取 {target} 定案狀態失敗，{FINAL_STATE_READ_RETRY_DELAYS[i]} 秒後重讀")
                time.sleep(FINAL_STATE_READ_RETRY_DELAYS[i])
        except Exception as e:
            s1, v1, s2, v2, target = "error", None, "error", None, "?"
            logger.warning(f"讀取定案狀態失敗: {e}")
        if "error" in (s1, s2):
            logger.error(f"run_daily_scan: 讀不到 {target} 的定案狀態，08:20 定案不重跑（交給 08:55 備援）")
            return True
        if v1 or v2:
            logger.warning(f"run_daily_scan: {target} 已有定案紀錄（{(v2 or {}).get('state') if isinstance(v2, dict) else 'done'}），"
                           f"08:20 定案不重跑（交給 08:55 備援依狀態續做）")
            return True
        return False

    def _lease_lost(self) -> bool:
        """背景續約已判定失去執行權（不碰資料庫）。入帳、推播、寫完成標記的每一步之前都看一次（Codex R1#2）。"""
        lease = self._lease
        if lease is None:
            return False
        ov = getattr(lease, "overdue", None)
        return bool(ov()) if callable(ov) else bool(lease.lost)

    def _lease_guard(self) -> bool:
        """投遞層每次傳送前呼叫：本實例仍持有執行權才可送（Codex 第 5 輪 HIGH）。"""
        return not self._lease_lost()

    def _lease_fence(self, where: str, abort: bool = False) -> bool:
        """寫入正式訊號前確認仍持有執行權、且正式環境確實接著 Postgres；任一不成立本次不寫、不推，並告警。
        abort=True（掃描主流程）：失去執行權時告警後拋 LeaseLostError，整場中止（F-05：不寫完成標記、不推摘要）。"""
        try:
            from state_store import prod_db_misconfigured
            bad_db = prod_db_misconfigured()
        except Exception:
            bad_db = False
        lease = self._lease
        if not bad_db and (lease is None or lease.still_held()):
            return True
        msg = (f"🛑 {where}：正式環境沒有設定 DATABASE_URL（退回本機 SQLite），本次不寫入、不推播正式訊號" if bad_db else
               f"🛑 {where}：本機已失去執行權（另一個實例接手），本次不寫入、不推播正式訊號，避免重複")
        logger.error(msg)
        try:
            from telegram_bot import send_alert
            send_alert(msg, "warning", private=True)      # 系統告警只給站主（Codex R1#13）
        except Exception:
            pass
        if abort and not bad_db:
            raise LeaseLostError(f"{where}：失去執行權")
        return False

    # ───────── 交易時段（同一個進場日的 5 次掃描共用上限與「已推過」清單）─────────
    @staticmethod
    def target_session(now=None) -> str:
        """這次掃描的訊號是給哪一個交易日進場用的（YYYY-MM-DD）。中午前＝今天（今天是交易日時），
        中午後＝下一個交易日。06:00／08:20 對應今天；16:30／18:30／22:00 對應下一個交易日。"""
        import freshness
        now = now or freshness.now_tpe()
        d = now
        if now.hour < 12 and freshness.is_trading_day(d):
            return d.strftime("%Y-%m-%d")
        for _ in range(20):
            d = d + timedelta(days=1)
            if freshness.is_trading_day(d):
                break
        return d.strftime("%Y-%m-%d")

    def _cur_target(self) -> str:
        """這一輪（掃描或 08:55 備援／複查）的進場日：入口固定一次，跑到一半跨過中午也不換。
        帳本鍵、待通知、完成標記都用它，避免跨中午續送時換成下一個交易日而重送（P0 租約 Codex 第 8 輪 HIGH-2）。
        用執行緒區域變數：同一台的掃描與備援在不同執行緒，各自固定。"""
        tl = getattr(self, "_tl_target", None)
        v = getattr(tl, "v", None) if tl is not None else None
        return v or self.target_session()

    def _pin_target(self, v: Optional[str]) -> Optional[str]:
        """設定這個執行緒的固定進場日，回傳原本的值（巢狀呼叫時還原用）。"""
        if getattr(self, "_tl_target", None) is None:
            self._tl_target = threading.local()
        prev = getattr(self._tl_target, "v", None)
        self._tl_target.v = v
        return prev

    @staticmethod
    def _session_state(store, target: str) -> Dict:
        try:
            # ★ 2026-12-26 S04：get_meta 會把資料庫錯誤吞成「沒有值」，讀不到的旗標永遠不會亮 → 改用會回報錯誤的 read_meta
            _rs, st = store.read_meta(f"session_sent:{target}")
        except Exception as e:
            _rs, st = "error", None
            logger.warning(f"讀取交易時段已推清單失敗（{e}），視為讀不到")
        if _rs == "error":
            return {"tickers": {}, "reminded": [], "_read_error": True}
        st = st if isinstance(st, dict) else {}
        st.setdefault("tickers", {})
        st.setdefault("reminded", [])
        return st

    # ───────── 最後一層挑選紀錄（只記錄，不影響決策；見 shadow.record_selection）─────────
    def _sel_begin(self, signals):
        try:
            self._sel = {s.get("ticker"): {"raw": s.get("score"), "status": None, "sig": s} for s in signals or []}
            self._sel_live = set(self._sel)
        except Exception:
            self._sel, self._sel_live = {}, set()

    def _sel_mark(self, signals, stage):
        """signals＝這一關之後還留著的；從上一關到這一關消失的標的記為 stage。"""
        try:
            cur = {s.get("ticker") for s in signals or []}
            for tk in self._sel_live - cur:
                if tk in self._sel and self._sel[tk]["status"] is None:
                    self._sel[tk]["status"] = stage
            self._sel_live &= cur
        except Exception:
            pass

    def _sel_flush(self, run_id, target, final_ranked):
        try:
            import shadow
            rank = {s.get("ticker"): i + 1 for i, s in enumerate(final_ranked or [])}
            rows = []
            for tk, v in (getattr(self, "_sel", None) or {}).items():
                sg = v["sig"]
                rows.append({"run_id": run_id, "scan_slot": self._slot, "target_session": target,
                             "bar_date": self._exp_bar_date, "ticker": tk, "code": sg.get("code"), "name": sg.get("name"),
                             "direction": sg.get("direction"), "raw_score": v["raw"], "final_score": sg.get("score"),
                             "chase_pen": sg.get("chase_pen"),
                             "rank_score": (sg.get("score") or 0) - (sg.get("chase_pen") or 0),
                             "chip_adj": sg.get("chip_adj"), "quality_adj": sg.get("quality_adj"),
                             "fund_adj": sg.get("fund_adj"), "sector": sg.get("sector"),
                             "final_rank": rank.get(tk), "status": v["status"] or "sent"})
            n = shadow.record_selection(rows)
            logger.info(f"最後一層挑選紀錄：{n} 筆（{self._slot}）")
        except Exception as e:
            logger.warning(f"最後一層挑選紀錄失敗（不影響掃描）: {e}")
        self._sel, self._sel_live = {}, set()

    # ───────── 08:20 綜合定案（consensus.py；設計見 docs/design/SESSION_CONSENSUS_0820_1130.md）─────────
    _SLOT_ORDER = ["1630", "1830", "2200", "0600", "0820"]

    def _consensus_role(self) -> str:
        try:
            from config import SESSION_CONSENSUS as C
        except Exception:
            return "legacy"
        if not C.get("enabled"):
            return "legacy"
        return "final" if self._slot == C.get("final_slot", "0820") else "preview"

    def _session_scans(self, target: str) -> List[str]:
        try:
            from state_store import store
            return list((store.get_meta(f"session_scans:{target}") or {}).get("slots") or [])
        except Exception:
            return []

    def _session_scan_done(self, target: str, run_id: str):
        try:
            from state_store import store
            st = store.get_meta(f"session_scans:{target}") or {}
            slots = [x for x in (st.get("slots") or []) if x != self._slot] + [self._slot]
            slots.sort(key=lambda x: self._SLOT_ORDER.index(x) if x in self._SLOT_ORDER else 99)
            runs = dict(st.get("runs") or {})
            runs[self._slot] = run_id
            store.set_meta(f"session_scans:{target}", {"slots": slots, "runs": runs})
        except Exception as e:
            logger.warning(f"記錄交易時段掃描完成失敗: {e}")

    def _session_slot_rows(self, target: str, exclude_slot: Optional[str] = None) -> Dict:
        """這個交易時段各次掃描（每個時段取最後一次執行）的每檔狀態與排序分數，來源 shadow_selection。"""
        import shadow
        from state_store import store
        shadow.ensure_table()
        with store._conn() as conn:
            rows = [dict(r) for r in conn.execute(
                "SELECT run_id, scan_slot, ticker, status, rank_score FROM shadow_selection WHERE target_session=? ORDER BY id",
                (target,)).fetchall()]
        latest = {}
        for r in rows:
            latest[r["scan_slot"]] = r["run_id"]
        out = {}
        for r in rows:
            sl = r["scan_slot"]
            if sl == exclude_slot or r["run_id"] != latest.get(sl):
                continue
            out.setdefault(sl, {})[r["ticker"]] = {"status": r["status"], "rank_score": r["rank_score"]}
        return out

    def _current_slot_rows(self) -> Dict:
        out = {}
        for tk, v in (getattr(self, "_sel", None) or {}).items():
            sg = v["sig"]
            out[tk] = {"status": v["status"] or "ok",
                       "rank_score": (sg.get("score") or 0) - (sg.get("chase_pen") or 0)}
        return out

    @staticmethod
    def _returns_for(tickers, lookback: int) -> Dict:
        import consensus
        from state_store import store
        out = {}
        for tk in tickers or []:
            if not tk or tk in out:
                continue
            try:
                bars = store.get_cached_ohlcv_bars(tk, "daily", limit=int(lookback) + 1)
                out[tk] = consensus.log_returns({str(b.get("bar_date"))[:10]: b.get("close") for b in bars})
            except Exception:
                out[tk] = {}
        return out

    def _consensus_run(self, target, final_qualified, active_positions, with_corr=True):
        import consensus
        from config import SESSION_CONSENSUS as C
        slot_rows = self._session_slot_rows(target, exclude_slot=self._slot)
        done = [x for x in self._session_scans(target) if x != self._slot]
        # ★ 2026-12-03（使用者核准 STRAT-1203-FALLBACK）：08:55 備援沒有真的 08:20 掃描，候選是 06:00（或更早）已存的名單；
        # 原本仍把它當成一次「08:20 掃描」加進去，等於同一次掃描算兩次（k 與一致性被灌高）。備援只用真的有跑完的掃描。
        if not getattr(self, "_fallback_src", None):
            slot_rows[self._slot] = self._current_slot_rows()
            done.append(self._slot)
        done.sort(key=lambda x: self._SLOT_ORDER.index(x) if x in self._SLOT_ORDER else 99)
        cand = [s.get("ticker") for s in final_qualified][:60]
        rets = self._returns_for(cand, C.get("corr_lookback", 60)) if with_corr else {}
        held = self._returns_for([p.get("ticker") for p in (active_positions or [])], C.get("corr_lookback", 60)) if with_corr else {}
        return consensus.decide(slot_rows, done, self._slot, final_qualified, rets, held, C)

    def _consensus_preview(self, filtered, target, base_cap):
        """觀察名單：不推正式訊號。存下通過全部關卡的候選（08:20 失敗時備援用），組出觀察名單文字。"""
        from config import SESSION_CONSENSUS as C
        from state_store import store
        for s in filtered:
            v = (getattr(self, "_sel", None) or {}).get(s.get("ticker"))
            if v is not None and v["status"] is None:
                v["status"] = "preview_ok"
        try:
            top = [dict(x) for x in filtered[: int(C.get("store_top", 30))]]
            store.set_meta(f"session_cands:{target}:{self._slot}",
                           {"at": datetime.now(timezone.utc).isoformat(), "bar_date": self._exp_bar_date,
                            "base_cap": base_cap, "signals": top})
        except Exception as e:
            logger.warning(f"儲存觀察名單候選失敗（08:20 備援將無此時段資料）: {e}")
        try:
            _, records, summary = self._consensus_run(target, filtered, [], with_corr=False)
            rows = sorted([r for r in records if r["final_ok"]],
                          key=lambda r: (-r["k"], -(r["lcb"] if r["lcb"] is not None else (r["mean"] or 0))))[:8]
            names = {s.get("ticker"): (s.get("name") or s.get("code")) for s in filtered}
            lines = [f"{i + 1}. {names.get(r['ticker'], r['ticker'])}（{str(r['ticker']).split('.')[0]}）"
                     f" 已合格 {r['k']}/{summary['m']} 次・平均 {r['mean']:.1f}" for i, r in enumerate(rows)]
            self._preview_text = (f"👀 明日觀察名單（尚未定案；{self._SLOT_ZH.get(self._slot, self._slot) if self._slot in self._SLOT_ZH else '盤後 16:30'}，"
                                  f"已完成 {summary['m']} 次掃描）\n" + ("\n".join(lines) if lines else "目前沒有合格候選")
                                  + f"\n正式訊號於 08:20 依各次掃描綜合計算後推出。")
        except Exception as e:
            logger.warning(f"觀察名單計算失敗（不影響掃描）: {e}")
        return []

    def _consensus_pool(self, filtered, target, active_positions):
        """08:20 定案：依穩健分數排序、去除出現次數不足／08:20 不合格／報酬相關過高者。上限與資金由後續流程處理。"""
        try:
            picked, records, summary = self._consensus_run(target, filtered, active_positions)
        except Exception as e:
            logger.error(f"綜合定案計算失敗，本次不發正式訊號（fail-closed）: {e}", exc_info=True)
            self._cons_calc_failed = True      # 備援據此回可複查的原因，不把失敗當成「零訊號定案」（Codex R2#3）
            try:
                from telegram_bot import send_alert
                send_alert(f"🛑 08:20 綜合定案計算失敗，本次不發正式訊號：{type(e).__name__}: {str(e)[:160]}", "error",
                           private=True)
            except Exception:
                pass
            return []
        rec = {r["ticker"]: r for r in records}
        pk = {s.get("ticker") for s in picked}
        for s in filtered:
            tk = s.get("ticker")
            v = (getattr(self, "_sel", None) or {}).get(tk)
            if tk not in pk and v is not None and v["status"] is None:
                v["status"] = "cons_" + ((rec.get(tk) or {}).get("reason") or "other")
        for s in picked:
            c = s.get("consensus") or {}
            s["reason_full"] = (s.get("reason_full") or "") + (
                f"\n【綜合定案】{c.get('m')} 次掃描中 {c.get('k')} 次合格；平均 {c.get('mean')}±{c.get('se')}（標準誤）、"
                f"穩健分數 {c.get('lcb')}（t 單尾 90% 信賴下界）"
                + (f"；與 {c.get('max_corr_with')} 報酬相關 {c.get('max_corr')}" if c.get("max_corr") is not None else "")
                + (f"；分數趨勢 {c.get('slope'):+.1f}／次" if c.get("slope") is not None else ""))
        self._cons_pending = (target, records, summary)
        return picked

    def _consensus_finish(self, target, sent_signals, mode="final"):
        """定案後留存（session_consensus）並組推播摘要。"""
        self._cons_text = None
        self._cons_summary = None
        if not self._cons_pending:
            return
        import consensus
        from state_store import store
        _t, records, summary = self._cons_pending
        sent = [s.get("ticker") for s in sent_signals or []]
        picked = [r["ticker"] for r in records if r["eligible"]]
        consensus.save(target, mode, records, summary, picked, sent)
        # ★ 2026-12-06 NEW-04（站主核准）：完成標記 consensus_done 改在「入帳全部成功且推播走完」後才寫
        # （_consensus_mark_done）。原本入帳失敗也照寫，08:55 備援因此跳過。
        self._cons_summary = summary
        w = summary.get("kendall_w")
        self._cons_text = (f"🧮 綜合定案（{'備援：' if mode != 'final' else ''}{summary.get('m')} 次掃描：{'、'.join(summary.get('slots_done') or [])}）\n"
                           f"候選 {summary.get('candidates')} 檔 → 符合一致性 {summary.get('eligible')} 檔 → 去除高相關後 {summary.get('picked')} 檔 → 推出 {len(sent)} 檔"
                           + (f"\n掃描間排名一致性 Kendall W＝{w}（{summary.get('w_n')} 檔）{'，⚠️ 這次排名不穩定' if w is not None and w < 0.5 else ''}" if w is not None else "")
                           + (f"\n推出訊號的有效獨立部位數 ≈ {summary.get('effective_n')}（平均相關 {summary.get('mean_pair_corr')}）" if summary.get("effective_n") is not None else ""))
        self._cons_pending = None

    # ───────── 08:20 定案持久狀態（2026-12-06 NEW-04，站主核准）─────────
    # consensus_state:{進場日} = {"state", "mode", "slot", "run_id", "signals"（定案結果，完整訊號）, "unsaved"（入帳失敗的 id）,
    #                            "push", "summary", "at"}
    #   decided        已定案、尚未確認入帳（程序可能死在入帳途中）
    #   persist_failed 有訊號入帳失敗（unsaved）；已入帳的照常推播
    #   pending_push   全部入帳，推播尚未確認走完
    #   done           入帳與推播都走完；同時寫 consensus_done（舊有的完成標記，首頁／健檢／備援都看它）
    # 08:55 備援依狀態續做：只補入帳還沒入帳的（以 id 查資料庫，不重複入帳）、推播走投遞帳本（已送達／狀態不明的不重送）。
    CSTATE_PREFIX = "consensus_state:"
    CSTATE_RESUMABLE = ("decided", "persist_failed", "pending_push")

    def _cstate_set(self, target: str, state: str, **fields) -> bool:
        """回傳是否寫入成功（讀不到舊狀態也算失敗，避免覆蓋掉別台寫的定案結果）。"""
        try:
            from state_store import store
            st, cur = store.read_meta(self.CSTATE_PREFIX + target)
            if st == "error":
                raise RuntimeError("讀取既有定案狀態失敗")
            cur = dict(cur) if isinstance(cur, dict) else {}
            cur.update(fields)
            cur.update(state=state, at=datetime.now(timezone.utc).isoformat())
            if store.set_meta(self.CSTATE_PREFIX + target, cur):
                return True
            logger.error(f"定案狀態 {state} 寫入失敗（{target}）：08:55 備援可能無法依狀態續做")
        except Exception as e:
            logger.error(f"寫入定案狀態 {state} 失敗（{target}）: {e}")
        return False

    def _consensus_mark_done(self, target: str, mode: str, sent: List, summary=None, push: str = "sent") -> bool:
        """先寫 consensus_done（首頁／健檢／備援都看它）再把狀態標 done；完成標記寫不進去就不標 done（Codex R1#3）。
        push="partial"：有訊號沒送達、但帳本已是終局（不會再重送），定案照樣完成（獨立複審 R4）。"""
        from state_store import store
        ok = False
        try:
            ok = bool(store.set_meta(f"consensus_done:{target}", {"at": datetime.now(timezone.utc).isoformat(),
                                                                  "mode": mode, "sent": list(sent or []),
                                                                  "summary": summary or {}, "push": push}))
        except Exception as e:
            logger.warning(f"寫入定案完成標記失敗: {e}")
        if not ok:
            logger.error(f"定案完成標記寫入失敗（{target}）：狀態留在待推播，由 08:55 備援再確認")
            return False
        self._cstate_set(target, "done", mode=mode, push=push)
        return True

    def _notice_once(self, kind: str, slot: Optional[str] = None) -> Optional[str]:
        """同一進場日（同一場次）同一種告警只發一次：回傳已登記的去重鍵，已發過回 None。資料庫故障時放行（寧可多一則）。"""
        key = f"push_notice:{self._cur_target()}:{slot or getattr(self, '_slot', '') or ''}:{kind}"
        try:
            from state_store import store
            return key if store.claim_notice(key, 20 * 3600) else None
        except Exception:
            return key

    @staticmethod
    def _notice_release(key: Optional[str]):
        try:
            if key:
                from state_store import store
                store.release_notice(key)
        except Exception:
            pass

    def _push_terminal_notice(self, push_st: str, slot: str, sess: Optional[str] = None):
        """推播回 terminal：列出沒送達任何人、帳本也不會再重送的訊號，私訊站主。逐檔去重（同一進場日、場次每檔一次），
        後來才變成終局的另一檔仍會通知；送不出去時記成待通知，08:55 備援／複查時重送（Codex 第 5 輪 MEDIUM）。"""
        if push_st != "terminal":
            return
        self._notify_items("terminal", slot, list(getattr(self, "_last_terminal", None) or []), sess=sess)

    PENDING_NOTICE_PREFIX = "push_notice_pending:"

    def _notice_text(self, kind: str, slot: str, labels: List[str], sess: Optional[str] = None) -> str:
        """sess：這則通知所屬的進場日。補送可能延到隔天才送出，帶上日期避免站主當成當天的投遞失敗（P0 租約第 15 輪）。"""
        t = self._notice_text_body(kind, slot, labels)
        return f"{t}\n（{sess} 進場的場次）" if sess else t      # 放結尾：開頭的符號（⚠️／❔）維持一眼可辨

    def _notice_text_body(self, kind: str, slot: str, labels: List[str]) -> str:
        zh = self._SLOT_ZH.get(slot, slot)
        L = "、".join(labels[:20])
        if kind == "terminal":
            return (f"⚠️ {zh}：{len(labels)} 檔正式訊號沒有確認送達任何收件人，投遞帳本不會自動重送（送出後狀態不明、"
                    f"被 Telegram 拒絕、或依通知偏好沒有收件人）：{L}\n訊號已入帳；請到網站「站主 → 投遞紀錄」確認，必要時手動補發。")
        if kind == "unknown":
            return (f"❔ {len(labels)} 檔訊號送出後沒有收到 Telegram 確認（可能已送達，也可能沒有）：{L}\n"
                    "系統不會自動重送（避免重複推播）。請到網站「站主 → 投遞紀錄」確認；確定沒收到再按補發。")
        if kind == "owner_miss":
            return (f"⚠️ 盤前：你本人（站主）未收到 {len(labels)} 檔訊號：{L}\n"
                    f"頻道或其他管理員可能已收到。請檢查是否封鎖了 bot、或 TELEGRAM_CHAT_ID 設定。")
        if kind == "rejected":
            return (f"⚠️ {zh}：{len(labels)} 檔訊號有站主以外的收件人（例如付費頻道）被 Telegram 拒收：{L}\n"
                    "帳本不會自動重送；請到網站「站主 → 投遞紀錄」確認頻道設定與 bot 權限，必要時手動補發。")
        return f"⚠️ {zh}：{kind}：{L}"

    NOTICE_BATCH = 20        # 一則通知最多列幾檔（訊息只列這些，去重也只登記這些）

    def _pending_key(self, sess: str, kind: str, slot: str, label: str) -> str:
        return f"{self.PENDING_NOTICE_PREFIX}{sess}:{kind}|{slot or ''}|{label}"

    NOTICE_SEND_BUDGET_SEC = 150   # 一則通知的傳送期限：過了就不再發起新的 HTTP／寄信（第 9 輪 M6）
    NOTICE_TX_SEC = 240      # 傳送中的短期認領：認領者傳送途中被砍，4 分鐘後別人可接手（P0 租約第 7 輪；
                             # 第 9 輪 M6：必須長於「傳送期限＋最後一次 HTTP 15 秒或寄信 20 秒」，且短於 5 分鐘複查間隔；
                             # 第 8 輪 M6：原 15 分鐘會晚於 09:25 最後一次複查。一則通知含 Telegram 退避與備援信最多約 2 分鐘）

    def _done_key(self, sess: str, kind: str, slot: str, label: str) -> str:
        return f"push_notice_done:{sess}:{kind}|{slot or ''}|{label}"

    def _notice_sent(self, store, sess: str, kind: str, slot: str, lb: str) -> Optional[bool]:
        """這一檔是否已送出：完成標記，或待通知列上記了「已送出、完成標記待補寫」（第 8 輪 M3）。
        回傳 True／False，讀取失敗回 None。"""
        s1, v1 = store.read_meta(self._done_key(sess, kind, slot, lb))
        if s1 == "ok" and v1:
            return True
        s2, v2 = store.read_meta(self._pending_key(sess, kind, slot, lb))
        if s2 == "ok" and isinstance(v2, dict) and v2.get("sent_unconfirmed"):
            return True
        if "error" in (s1, s2):
            return None
        return False

    def _notice_finalize(self, store, sess: str, kind: str, slot: str, lb: str) -> bool:
        """已確認送出：寫完成標記（重試）後刪待通知。完成標記寫不進去時，把待通知列改記成「已送出」，
        之後只補寫完成標記、不再重送（第 8 輪 M3：原本照刪待通知，完成標記又沒寫成，短期認領到期後會重送）。
        回傳 True＝完成標記已寫入。"""
        for i in range(3):
            try:
                if store.set_meta(self._done_key(sess, kind, slot, lb), True) is not False:
                    self._pending_drop(sess, kind, slot, [lb])
                    return True
            except Exception as e:
                logger.warning(f"通知完成標記寫入失敗: {e}")
            if i < 2:
                time.sleep(0.5 * (i + 1))
        try:
            if store.set_meta(self._pending_key(sess, kind, slot, lb),
                              {"kind": kind, "slot": slot or "", "label": lb, "sent_unconfirmed": True}) is not False:
                logger.error(f"{kind} 通知已送出但完成標記寫不進資料庫，待通知改記為已送出（之後只補寫標記）：{lb}")
                return False
        except Exception as e:
            logger.warning(f"待通知改記已送出失敗: {e}")
        logger.error(f"{kind} 通知已送出，但完成標記與待通知都寫不進資料庫；資料庫恢復前若再補送可能重複一則：{lb}")
        return False

    def _notify_items(self, kind: str, slot: str, labels: List[str], persist: bool = True, sess: Optional[str] = None) -> bool:
        """逐檔去重的私訊站主（同一進場日、場次、通知種類，每一檔只通知一次）。
        順序：先逐檔記成待通知（persist=True）→ 已送過（完成標記）就略過 → 用 15 分鐘的短期認領決定誰送 →
        送出成功寫完成標記、刪待通知；送不出去釋放認領、留著待通知給 _flush_pending_notices 重送。
        P0 租約第 7 輪：原本用 20 小時的去重鍵當「傳送中」，送到一半被砍會讓待通知卡到隔天；改成短期認領＋完成標記。
        超過 NOTICE_BATCH 檔分批送，每批只登記實際列在訊息裡的檔（第 6 輪）。
        sess：待通知所屬的進場日；重送時沿用待通知列上的日期，不在跨中午後改用下一個交易日（第 7 輪 Claude LOW-5）。
        回傳 True＝沒有要送、或全部已確認送出／已由別人處理；False＝有檔沒送出。
        待通知寫不進去、送也送不出去時設 self._notice_lost（呼叫端據此不把定案記成完成，第 7 輪 Codex MEDIUM）。"""
        labels = [x for x in dict.fromkeys(labels or []) if isinstance(x, str) and x]
        if not labels:
            return True
        sess = sess or self._cur_target()
        from state_store import store
        all_ok = True
        for i in range(0, len(labels), self.NOTICE_BATCH):
            batch = labels[i:i + self.NOTICE_BATCH]
            unsaved = []
            if persist:                          # 送之前先記待通知（送成功才刪）：認領者被砍時別人仍看得到
                _b = []
                for lb in batch:
                    try:
                        if self._notice_sent(store, sess, kind, slot, lb):
                            self._notice_finalize(store, sess, kind, slot, lb)   # 已送出：不覆蓋「已送出」列（第 8 輪 M3）
                            continue
                    except Exception:
                        pass
                    _b.append(lb)
                batch = _b
                for lb in batch:
                    try:
                        # 不存在才建立：不覆蓋別台剛改記的「已送出」列（第 9 輪 M3）。已存在＝已有待通知，算已記下
                        if store.insert_meta_if_absent(self._pending_key(sess, kind, slot, lb),
                                                       {"kind": kind, "slot": slot or "", "label": lb}) is None:
                            unsaved.append(lb)
                    except Exception as e:
                        logger.warning(f"待通知紀錄寫入失敗: {e}")
                        unsaved.append(lb)
            new, keys = [], []
            _t0 = time.time()        # 傳送期限從這一批第一筆認領之前起算：最早那筆認領到期前一定停手（第 10 輪 M1）
            for lb in batch:
                # 先認領再查是否已送出：兩台同時進來時，後認領的一定看得到先送的那一台寫下的完成標記（第 8 輪 M3 競態）
                k = f"push_notice_tx:{sess}:{slot or ''}:{kind}:{lb}"
                try:
                    got = store.claim_notice(k, self.NOTICE_TX_SEC)
                except Exception:
                    got, k = True, None          # 資料庫故障時放行（寧可多一則）
                if not got:                      # 另一個實例正在送：待通知留著，對方送成功會刪
                    if persist and lb in unsaved:
                        # 我這邊的待通知沒寫進去、對方又可能送失敗或被砍：不能當成已處理（第 8 輪 M5）
                        all_ok = False
                        self._notice_lost = True
                    continue
                try:
                    _sent = self._notice_sent(store, sess, kind, slot, lb)
                except Exception:
                    _sent = None                  # 讀不到：照送（寧可多一則，不漏）
                if _sent:
                    self._notice_release(k)
                    self._notice_finalize(store, sess, kind, slot, lb)     # 已送過：補寫標記、清掉殘留的待通知
                    continue
                new.append(lb)
                keys.append(k)
            if not new:
                continue
            ok = False
            _dl = _t0 + self.NOTICE_SEND_BUDGET_SEC

            def _g(_dl=_dl):         # 仍持有執行權、且還在傳送期限內（第 9 輪 M6：認領到期前一定停手，不與接手者重疊）
                return self._lease_guard() and time.time() < _dl
            try:
                from telegram_bot import send_alert
                ok = send_alert(self._notice_text(kind, slot, new, sess=sess), "warning", private=True,
                                guard=_g) is not False     # 失去執行權就不送，留待通知給接手者（第 7 輪 H3）
            except Exception as e:
                logger.warning(f"{kind} 通知送不出去: {e}")
            if ok:
                for lb in new:
                    self._notice_finalize(store, sess, kind, slot, lb)   # 標記寫不進去時不釋放認領、改記已送出（第 8 輪 M3）
                continue
            all_ok = False
            for k in keys:
                self._notice_release(k)
            lost = [lb for lb in new if lb in unsaved] if persist else []
            if lost:         # 送不出去、也記不進待通知：只能靠呼叫端保留續做狀態重建（資料庫與 Telegram 同時故障）
                self._notice_lost = True
                logger.error(f"{kind} 通知送不出去，待通知也寫不進資料庫：{'、'.join(lost)}")
        return all_ok

    @staticmethod
    def _unconfirmed_row(v) -> bool:
        """格式正確、且記為「已送出、完成標記待補寫」的待通知列。"""
        return isinstance(v, dict) and bool(v.get("sent_unconfirmed")) and isinstance(v.get("kind"), str) \
            and isinstance(v.get("label"), str) and bool(v["kind"]) and bool(v["label"])

    def _pending_drop(self, sess: str, kind: str, slot: str, labels: List[str]):
        """確認送出後刪掉這幾檔的待通知。"""
        try:
            from state_store import store
            for lb in labels:
                store.delete_meta(self._pending_key(sess, kind, slot, lb))
        except Exception as e:
            logger.warning(f"待通知紀錄刪除失敗: {e}")

    def _flush_pending_notices(self, sess: str) -> bool:
        """重送之前送不出去的終局通知。回傳 True＝仍有待通知、或讀不到待通知（呼叫端據此繼續複查；
        資料庫讀取失敗不可當成沒事，P0 租約 Codex 第 6 輪 MEDIUM）。任何例外都當成「仍有待通知」（第 7 輪 Claude LOW-6）。"""
        try:
            from state_store import store
            st, rows = store.list_meta_prefix(self.PENDING_NOTICE_PREFIX + sess + ":")
            if st == "error":
                return True
            groups = {}
            for v in (rows or {}).values():
                if isinstance(v, dict) and isinstance(v.get("kind"), str) and isinstance(v.get("label"), str) \
                        and v["kind"] and v["label"]:
                    if v.get("sent_unconfirmed"):        # 已送出、只差完成標記：補寫，不重送（第 8 輪 M3）
                        if not self._notice_finalize(store, sess, v["kind"], str(v.get("slot") or ""), v["label"]):
                            logger.warning(f"已送出通知的完成標記仍寫不進資料庫（不重送、不算待通知）：{v['label']}")
                        continue
                    groups.setdefault((v["kind"], str(v.get("slot") or "")), []).append(v["label"])
            if not groups:
                # 只剩「已送出、完成標記待補寫」的列：通知已送到，不算待通知（第 9 輪 M3：原本會一直複查並誤報送不出去）
                return any(not self._unconfirmed_row(v) for v in (rows or {}).values())
            left = False
            for (kind, slot), labels in groups.items():
                if not self._notify_items(kind, slot, labels, persist=False, sess=sess):
                    left = True
            # 別人正在送的那幾檔不會在這裡刪：再讀一次，仍有剩就繼續複查（對方送成功會自己刪；被砍則 15 分鐘後可接手）
            st2, rows2 = store.list_meta_prefix(self.PENDING_NOTICE_PREFIX + sess + ":")
            if st2 == "error" or any(not self._unconfirmed_row(v) for v in (rows2 or {}).values()):
                left = True
            return left
        except Exception as e:
            logger.warning(f"待通知重送失敗: {e}")
            return True

    def _cstate_after_push(self, target: str, mode: str, push_st: str, sent_tickers: List, summary=None) -> str:
        """推播後更新定案狀態：入帳全部成功＋推播走完 → done（寫 consensus_done）；否則保留待續做狀態。"""
        unsaved = [x.get("id") for x in (getattr(self, "_last_unsaved", None) or [])]
        if unsaved:
            self._cstate_set(target, "persist_failed", push=push_st, summary=summary)
            return "persist_failed"
        # terminal＝沒送達的那幾檔在帳本已是終局（unknown／rejected／沒有收件人），續做也補不回來 → 定案照樣完成，
        # 另由 _push_terminal_notice 私訊站主一次（獨立複審 R4：原本會停在 pending_push 一直複查到 09:30）
        # 站主以外有人拒收、站主本人那一份終局沒收到、或有收件人狀態不明，都記 partial（第 6 輪 MEDIUM：不能記成全數送達）
        if getattr(self, "_notice_lost", False):
            # 終局／未送達通知送不出去、待通知也寫不進資料庫：不記完成，留 pending_push 讓複查重跑時再通知（第 7 輪 Codex M7）
            self._cstate_set(target, "pending_push", push=push_st, summary=summary)
            return "pending_push"
        _partial = push_st == "terminal" or any(getattr(self, a, None) for a in ("_last_rejected", "_last_owner_miss", "_last_unknowns"))
        if push_st in ("sent", "dup", "terminal") and self._consensus_mark_done(
                target, mode, sent_tickers, summary, push="partial" if _partial else "sent"):
            return "done"
        self._cstate_set(target, "pending_push", push=push_st, summary=summary)
        return "pending_push"

    def _session_note_delivered(self, deliveries: Dict):
        """把 Telegram 是否送達記進這個交易時段的已推清單（22:00 補標影子資料的送達狀態用）。"""
        try:
            from state_store import store
            tgt = self._cur_target()
            st = self._session_state(store, tgt)
            if st.get("_read_error"):
                return
            changed = False
            for t, ok in (deliveries or {}).items():
                if t in st["tickers"]:
                    st["tickers"][t]["delivered"] = bool(ok)
                    changed = True
            if changed:
                self._session_save(store, tgt, st)
        except Exception as e:
            logger.warning(f"記錄送達狀態失敗: {e}")

    @staticmethod
    def _session_save(store, target: str, st: Dict):
        try:
            st = {k: v for k, v in st.items() if not k.startswith("_")}
            store.set_meta(f"session_sent:{target}", st)
        except Exception as e:
            logger.warning(f"寫入交易時段已推清單失敗: {e}")

    def _risk_gate(self, store) -> Dict:
        """掃描前的風控閘門。回傳 {skip, hc_mode, hc_record, msgs, risk_unknown}。

        ★ 2026-11-12（Q-P0-06）fail-closed：風控所需的狀態「讀不到」時不得放行新訊號。
        原本只判斷 exceeded：當日虧損狀態讀取失敗（unavailable）、持倉清單讀取失敗（被當成 0 個
        持倉）、或檢查本身丟例外，掃描都照常產生並推播新訊號。審查報告以為下游的
        risk_manager.run_all_checks 會擋，但該函式在正式流程從未被呼叫。
        skip=True 時影子追蹤照常記錄、既有部位照常結算，只停新訊號；極高信心例外（hc_mode）
        只在「單純持倉滿額、且風險狀態已知」時才可能開啟。"""
        out = {"skip": False, "hc_mode": False, "hc_record": {}, "msgs": [], "risk_unknown": False}
        try:
            from risk_manager import check_daily_loss_limit, check_max_positions
            _ps_status, active_signals = store.read_pending_signals()
            daily_loss = check_daily_loss_limit()
            max_pos    = check_max_positions(active_signals)
            if _ps_status != "ok":
                out["skip"] = True; out["risk_unknown"] = True
                out["msgs"].append("🔴 未平倉部位暫時無法讀取（資料庫），無法確認持倉與風險上限，為安全起見暫停新增訊號")
            if daily_loss.get("unavailable"):
                out["skip"] = True; out["risk_unknown"] = True
                out["msgs"].append(daily_loss.get("message", "🔴 風控狀態暫時無法讀取，為安全起見暫停新增訊號"))
            if daily_loss.get("exceeded"):
                out["skip"] = True
                out["msgs"].append(daily_loss.get("message", "今日虧損達上限"))
            if max_pos.get("exceeded"):
                out["skip"] = True
                out["msgs"].append(max_pos.get("message", "持倉數達上限"))
            if out["skip"] and max_pos.get("exceeded") and not daily_loss.get("exceeded") and not out["risk_unknown"]:
                try:
                    from risk_manager import high_conf_record
                    out["hc_record"] = high_conf_record(store.get_closed_trades(limit=200))
                    out["hc_mode"] = bool(out["hc_record"].get("perfect"))
                    logger.info(f"持倉滿額：極高信心例外 {'開啟' if out['hc_mode'] else '關閉'}（已平倉 {out['hc_record'].get('n')} 筆、獲利 {out['hc_record'].get('wins')} 筆）")
                except Exception as e:
                    out["hc_mode"] = False; out["hc_record"] = {}
                    logger.warning(f"極高信心例外判斷失敗（視為關閉）: {e}")
        except Exception as e:
            logger.error(f"risk_manager 熔斷檢查失敗，風險狀態未知，本次掃描不產生新訊號（fail-closed）: {e}", exc_info=True)
            out = {"skip": True, "hc_mode": False, "hc_record": {}, "risk_unknown": True,
                   "msgs": ["🔴 風控檢查失敗，風險狀態未知，為安全起見暫停新增訊號（既有部位照常結算）"]}
        return out

    @staticmethod
    def _cash_risk_fit(final_signals, active_positions):
        """發訊前的最後一道資金與風險檢查：把每筆新訊號的股數壓到「剩餘現金」與「剩餘風險額度」以內，
        放不下 1 股（放空為 1 張）者不發。回傳 (通過的訊號, 錯誤訊息或 None)。

        ★ 2026-11-13（外部審查 P0）fail-closed：原本整段包在 try/except 裡，任何例外只記一行
        「資金上限檢查失敗（不影響其餘流程）」就照常儲存並推播——等於最關鍵的一道防線壞掉時，
        尚未通過資金限制的訊號照發。現在只要這道檢查丟例外，本次新訊號一律清空並回報原因。
        風險上限取 risk_manager.open_risk_cap()，與組合回測用同一個定義。"""
        try:
            from signal_engine import fit_to_cash
            from config import ACCOUNT_BALANCE_TWD
            from risk_manager import open_risk_cap
            # ★ 2026-12-06 W08（站主核准 OD-1205-03 (b)，V17）：既有部位缺停損風險金額（risk_twd）時，原本當 0，
            # 新單可用的風險額度被高估。改為拒絕計算：丟出例外走下方 fail-closed（本次新訊號不發，呼叫端通知站主）。
            from risk_manager import _finite as _fin
            _miss = [p.get("ticker") or p.get("code") or "?" for p in (active_positions or []) if _fin(p.get("risk_twd")) is None]
            if _miss:
                raise ValueError(f"既有部位缺停損風險金額（risk_twd）：{', '.join(map(str, _miss[:10]))}"
                                 f"{' 等' if len(_miss) > 10 else ''}，無法計算剩餘風險額度")
            # ★ 2026-11-27（週報 P1-1，站主 12/08 核准上線）：既有部位的股數改由 quantity 依 schema 解析（不再以 `or`
            # 退回單位不明的 suggested_lots）；任何一筆數量／進場價無法可信解析＝占用未知 → 拋例外走下方 fail-closed。
            # 放空部位同樣以「進場價×股數」扣減可用現金（融券賣出所得不視為自由現金，保守口徑）。
            from quantity import shares_or_raise
            _cash, _used_risk = ACCOUNT_BALANCE_TWD, 0.0
            for p in (active_positions or []):
                _sh = shares_or_raise(p)
                _px = float(p.get("entry_price") or 0)
                if _sh > 0 and not (_px > 0):
                    raise ValueError(f"部位 {p.get('id') or p.get('ticker')} 進場價無效（{p.get('entry_price')!r}），占用現金未知")
                _cash -= _px * _sh
                _rk = _fin(p.get("risk_twd"))               # 上面已確認每一筆都有有限的 risk_twd
                # ★ 2026-12-26 S02：負的停損風險會把額度「加回來」；風險 0 又沒有停損價＝風險未知。兩者都拒絕計算
                if _rk < 0 or (_rk == 0 and "stop_loss" in p and not (_fin(p.get("stop_loss")) or 0) > 0):
                    raise ValueError(f"部位 {p.get('id') or p.get('ticker')} 停損風險金額無效（{p.get('risk_twd')!r}），剩餘風險額度未知")
                _used_risk += _rk
            # 全部未平倉＋新單的停損風險合計上限：扣掉既有部位的停損風險後才是新單可用的額度
            _risk_left = ACCOUNT_BALANCE_TWD * open_risk_cap() - _used_risk
            _kept = []
            for _s in final_signals:
                _before = _s.get("suggested_shares")
                _s2 = fit_to_cash(_s, _cash, _risk_left)
                if _s2 is None:
                    logger.info(f"[{_s.get('ticker')}] 剩餘現金 {_cash:,.0f}／剩餘風險額度 {_risk_left:,.0f} 不足買進 1 股，本次不發訊號")
                    continue
                if _s2.get("suggested_shares") != _before:
                    logger.info(f"[{_s.get('ticker')}] 建議股數依剩餘現金由 {_before} 下修為 {_s2.get('suggested_shares')}")
                _cash -= (_s2.get("entry_price") or _s2.get("current_price") or 0) * (_s2.get("suggested_shares") or 0)
                # ★ 2026-12-26 S02：以最後股數 × 價差扣額度（不取整、不信任欄位）；算不出來就整批不發
                _px2 = _fin(_s2.get("entry_price") or _s2.get("current_price")); _sl2 = _fin(_s2.get("stop_loss"))
                _n2 = _fin(_s2.get("suggested_shares"))
                if not _px2 or not _sl2 or not _n2 or _n2 <= 0 or _px2 == _sl2:
                    raise ValueError(f"新訊號 {_s2.get('ticker')} 的停損風險無法計算")
                _risk_left -= _n2 * abs(_px2 - _sl2)
                _kept.append(_s2)
            return _kept, None
        except Exception as e:
            logger.error(f"資金／風險上限檢查失敗，本次新訊號全部不發（fail-closed）: {e}", exc_info=True)
            return [], f"{type(e).__name__}: {e}"[:200]

    def _run_daily_scan_impl(self) -> Dict:
        start_time = time.time()
        # ★ 2026-11-12 scan_run_id（LIVE07 完整版）：每次掃描產生唯一 run_id，寫入本批每筆訊號
        # （raw_json 與記憶體 dict）、scan_history 與 last_scan_audit——漏斗/訊號卡可按 run_id
        # 確定性綁定同一批，不再靠日期推測。純血緣 metadata，不參與任何決策。
        import uuid as _uuid
        run_id = (f"{'pre' if self._mode == 'premarket' else ('add' + self._slot) if self._is_addon else 'scan'}-"
                  f"{datetime.now(timezone(timedelta(hours=8))).strftime('%Y%m%d-%H%M%S')}-{_uuid.uuid4().hex[:6]}")
        logger.info(f"═══ 開始每日全市場掃描 ═══（run_id={run_id}）")
        self._sel, self._sel_live = {}, set()      # 最後一層挑選紀錄：每次掃描重新開始

        from stock_universe import get_scan_batches, get_stock_info
        from data_fetcher   import fetch_all_timeframes, fetch_market_overview, fetch_stock_institutional, _cache_clear_all
        from signal_engine  import generate_signal_tw
        from state_store    import store

        # ★ 修正：2026-09-03——每次全市場掃描開始前先清空 data_fetcher 的記憶體內快取，
        # 避免同一小時內重複手動觸發掃描時，快取跨多次掃描疊加造成記憶體壓力
        # （詳見 data_fetcher._cache_clear_all 註解，這是 Render 512MB 方案上
        # instance 在掃描中途被平台自動重啟的主要懷疑原因）。
        try:
            _cache_clear_all()
        except Exception as e:
            logger.warning(f"_cache_clear_all: {e}")

        # 0. 結算舊訊號（見 _resolve_pending_signals 說明）
        logger.info("Step 0/5: 結算舊訊號的停損/停利...")
        try:
            self._resolve_pending_signals()
        except Exception as e:
            logger.error(f"_resolve_pending_signals: {e}", exc_info=True)

        # 1. 市場總覽
        logger.info("Step 1/5: 抓取市場環境...")
        try:
            market_overview = self._call_with_timeout(self._MARKET_OVERVIEW_TIMEOUT_SEC, fetch_market_overview)
        except concurrent.futures.TimeoutError:
            # ★ 2026-11-12 策略檢查（fail-closed）：原本逾時就以空字典繼續——can_trade 預設 True、
            # 大盤熔斷與外資賣超檢查因缺資料全部視為正常，做多訊號等於在「完全不知道大盤狀況」下
            # 照常產生（data_fetcher 對「抓到但資料異常」已標 data_error 擋單，唯獨逾時這條路漏掉）。
            # 改為明確標成 data_error：本次不產生新訊號；既有部位照常結算。
            logger.error(f"fetch_market_overview 逾時（{self._MARKET_OVERVIEW_TIMEOUT_SEC}秒），"
                         f"市場狀態未知，本次不產生新訊號（fail-closed）")
            market_overview = {"can_trade": False, "market_status": "data_error",
                               "data_error_reason": "fetch_market_overview_timeout"}
        except Exception as e:
            # ★ 2026-11-29 資料源備援總檢查 A12：原本只接住逾時，其他例外會讓整次掃描中斷（影子追蹤、統計、
            # 過期告警都不會執行）。改為同樣 fail-closed：本次不產生新訊號，其餘流程照常。
            logger.error(f"fetch_market_overview 失敗（{type(e).__name__}: {e}），市場狀態未知，本次不產生新訊號（fail-closed）",
                         exc_info=True)
            market_overview = {"can_trade": False, "market_status": "data_error",
                               "data_error_reason": f"fetch_market_overview_error:{type(e).__name__}"}
        self._check_market_status(market_overview)

        # ★ 新增：2026-09-16——risk_manager.check_daily_loss_limit() / check_max_positions()
        # 這兩個熔斷檢查先前雖然定義完整，但稽核發現整個專案裡「從來沒有任何地方呼叫」，
        # 只在 /api/state 給網站顯示一個數字，今日虧損真的超過帳戶 6% 上限、或活躍持倉數
        # 真的達到上限時，系統仍然會繼續產生並推播新訊號——熔斷保護形同虛設。這裡在批次
        # 掃描開始前實際檢查一次：任一熔斷觸發就跳過本次 Step 2/3（不產生新訊號），但
        # Step 0 的舊訊號結算、Step 5 的（空）推播仍正常執行，並推播一則警示讓機主知道
        # 今天為什麼沒有新訊號，而不是誤以為系統掛了。
        # ★ 2026-11-12（Q-P0-06）：風控閘門抽成 _risk_gate()，狀態未知一律 fail-closed（見該函式）。
        gate = self._risk_gate(store)
        skip_new_signals = gate["skip"]
        # ★ 2026-12-26 S04：這一輪「為什麼沒有新訊號」。(結果, 原因)；結果 blocked＝資料或系統無法確認而停發，
        # zero＋原因＝規則正常執行後主動停發。都沒有＝正常零檔。只供排程紀錄，不影響任何判斷。
        self._stop_reason = None
        if skip_new_signals:
            self._stop_reason = ("blocked", "risk_unknown") if gate.get("risk_unknown") else ("zero", "risk_limit")
        else:
            self._stop_reason = self._market_stop_reason(market_overview)
        hc_mode = gate["hc_mode"]       # 僅因「持倉滿額」被擋時，允許極高信心例外（見 risk_manager.high_conf_ok）
        hc_record = gate["hc_record"]
        block_msgs = gate["msgs"]
        try:
            if skip_new_signals:
                logger.warning(f"風控熔斷觸發，本次掃描跳過產生新訊號：{'；'.join(block_msgs)}")
                # ★ 修正：2026-09-29——見下面 _push_signals() 「今日已推播過一次
                # 盤後集結報告就跳過重複推播」的同一個修正說明——這則風控熔斷
                # 警示是同一次完整掃描流程裡、比 _push_signals 更早的一步，如果
                # 當天稍早已經整套跑過一次（不管是手動立即掃描還是排程/重啟
                # 重疊），這裡也會因為條件同樣成立而重複發一次一模一樣的熔斷
                # 警示——這正是使用者截圖裡「已有13個持倉，暫停新增」訊息連續
                # 出現兩次的根因。用同一個 daily_report_sent_date 旗標判斷「今天
                # 是否已經跑過一次完整報告」，是的話這則警示也一併跳過，不需要
                # 額外開一個旗標。
                already_reported_today = self._is_addon   # 補發掃描（含盤前）不重複發熔斷警示
                try:
                    from state_store import store as _store
                    _today = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d")   # 與寫入旗標同用臺北日期
                    already_reported_today = already_reported_today or _store.get_meta("daily_report_sent_date", "") == _today
                except Exception as e:
                    logger.warning(f"風控熔斷通知：讀取今日是否已推播旗標失敗（{e}），保守起見照常推播")
                if already_reported_today:
                    logger.warning("風控熔斷通知：今天稍早已經推播過一次完整報告（含此警示的內容），本次視為重複觸發，跳過")
                else:
                    try:
                        from telegram_bot import send_alert
                        send_alert("🛑 風控熔斷，今日暫停產生新訊號\n" + "\n".join(block_msgs), "warning")
                    except Exception as e:
                        logger.warning(f"風控熔斷通知推播失敗: {e}")
        except Exception as e:
            logger.warning(f"風控熔斷通知流程失敗（不影響閘門結果，新訊號仍依閘門決定）: {e}")

        # 2. 品種清單
        logger.info("Step 2/5: 建立掃描清單...")
        # ★ 2026-10-05：風控熔斷時仍照常掃描，但只做「影子追蹤」(shadow.py) 累積學習資料，
        # 不產生、不推播任何實際訊號（見掃描後 all_signals 被清空）。
        try:
            batches = get_scan_batches(batch_size=SYSTEM["scan_batch_size"])
        except Exception as e:
            # ★ A12：建立掃描清單失敗（例如快取檔損毀）原本無聲中止，現在先告警再中止（17:00 看門狗會補跑）
            try:
                from telegram_bot import send_alert
                send_alert(f"🛑 建立掃描清單失敗，本次掃描中止：{type(e).__name__}: {str(e)[:200]}", "error")
            except Exception:
                pass
            raise
        total_tickers = sum(len(b) for b in batches)
        if skip_new_signals:
            logger.warning("風控熔斷中：本次只做影子追蹤（記錄候選與對照組），不產生實際訊號")
        logger.info(f"共 {total_tickers} 檔，分 {len(batches)} 批")

        # 3. 批次掃描
        logger.info("Step 3/5: 開始批次掃描...")
        # 三大法人資料先抓一次（單一航班＋快取）；失敗時各檔直接略過法人加減分，不再每檔各等一次逾時
        # ★ 2026-12-01 修正：預載結果固定成「本次掃描的快照」，各檔只查這份快照、掃描途中不再連網重抓。
        # 原本各檔呼叫 fetch_stock_institutional()：預載失敗只冷卻 3 分鐘，掃描（約 20 分鐘）途中每 3 分鐘
        # 就有一檔重抓 T86、在鎖內等逾時約 80 秒，同時其他 7 個執行緒卡在同一把鎖上，超過單檔 25 秒上限
        # → 12/01 08:20 掃描 92 檔逾時（日誌：inst_flow 失敗 5 次，間隔約 4.4 分鐘）。
        # 快照也讓同一次掃描所有股票用同一份法人資料（原本快取 15 分鐘到期時，可能前半用昨天、後半用今天）。
        _inst, _inst_dropped = {}, False
        try:
            from data_fetcher import fetch_institutional_flow, inst_partial, inst_status
            _inst = fetch_institutional_flow(wait=-1) or {}
            logger.info(f"三大法人預載：{len(_inst)} 檔 {inst_status()}")
            if inst_partial(_inst):
                # 12/30（站主核准先準備）：只拿到一部分時，有的股票加減分、有的沒有，名次會因此改變。整批不用，等同取不到
                _n, _inst, _inst_dropped = len(_inst), {}, True
                logger.error(f"三大法人只拿到 {_n} 檔（平常 1,300 檔以上），本次掃描不使用法人加減分")
                try:
                    from telegram_bot import send_alert
                    send_alert(f"⚠️ 三大法人資料不完整：只有 {_n} 檔，本次掃描沒有使用法人加減分", "warning")
                except Exception as e:
                    logger.warning(f"法人不完整通知推播失敗: {e}")
        except Exception as _e:
            logger.warning(f"三大法人預載失敗: {_e}")

        def _inst_snapshot(code, date_str=None, _m=_inst):
            return _m.get(code, {})
        all_signals   = []
        scanned_count = 0
        error_count   = 0
        self._late_futs = {}
        scanned_ok    = set()      # ★ 2026-11-29：確實掃描成功（非逾時／錯誤）的標的，分數下修提醒只對這些判斷
        # ★ 2026-11-12 掃描錯誤逐類別明細（LIVE14 缺口補齊）：按類型（逾時/例外類名）與市場
        # （上市/上櫃）聚計、記受影響標的（上限 30 檔）——健檢可逐類別呈現，不再只有總數。
        err_detail = {"timeout": 0, "exception": 0, "by_exc": {}, "by_market": {}, "tickers": []}

        def _rec_err(kind, tk, exc=None):
            err_detail[kind] = err_detail.get(kind, 0) + 1
            mk = "上櫃" if str(tk).endswith(".TWO") else ("上市" if str(tk).endswith(".TW") else "其他")
            err_detail["by_market"][mk] = err_detail["by_market"].get(mk, 0) + 1
            if exc is not None:
                nm = type(exc).__name__
                err_detail["by_exc"][nm] = err_detail["by_exc"].get(nm, 0) + 1
            if len(err_detail["tickers"]) < 30:
                err_detail["tickers"].append(str(tk))

        # ★ 修正：2026-09-03——原本這裡是完全序列化：一檔一檔掃、每檔掃完固定
        # sleep(scan_delay_sec=1.5秒)，860 檔光是這個刻意的延遲就佔了約 21.5
        # 分鐘，加上 fetch_all_timeframes() 內部週/日/時三個時間週期之間也各
        # sleep 0.3 秒，是全市場掃描要跑快 40 分鐘的主因（實測延遲佔比超過
        # 一半，真正花在對外部 API 請求/運算的時間反而是少數）。改成有限並行：
        # 同一批次內最多同時處理 _SCAN_CONCURRENCY 檔，每檔之間仍保留一個小的
        # 啟動間隔（SYSTEM["scan_delay_sec"]，已同步調降，見 config.py 說明），
        # 避免瞬間對 yfinance/TWSE 打出
        # 一大串同時發生的請求（這個專案先前就吃過 Yahoo/TPEx bot 防護的虧，
        # 這裡刻意保守，不做無限制平行）。每檔本身仍然透過
        # _scan_single_with_timeout 內部的獨立逾時保護（25秒不回應就放棄），
        # 所以就算某一檔真的卡住，也不會拖住整批、更不會拖住整個 process
        # （跟先前修的全站凍結是同一個保護機制，這裡只是把它包進並行工作）。
        _SCAN_CONCURRENCY = 8
        # ★ 2026-11-29 影子學習資料改由 22:00 寫入（config.SHADOW_SAMPLE_SLOT）；22:00 沒完成時隔天 06:00 代寫。
        # 其他時段不寫，避免同一資料日被重複抽樣、污染策略學習的樣本。
        self._sample_tag = None
        try:
            import shadow
            from config import SHADOW_SAMPLE_SLOT
            if self._slot == SHADOW_SAMPLE_SLOT:
                # 同一資料日已有收集紀錄（例如 22:00 收集已寫入、還沒寫完成標記就被打斷，之後補跑）就不再寫一次
                # （Codex 最終交叉檢查 2026-12-03）
                if shadow.has_run_for(self._expected_bar_date(), default=False):
                    logger.warning(f"{SHADOW_SAMPLE_SLOT} 影子收集：這個資料日已有收集紀錄（補跑），本次不重複寫入")
                else:
                    self._sample_tag = SHADOW_SAMPLE_SLOT
            elif SHADOW_SAMPLE_SLOT == "2200" and self._slot == "0600" and not shadow.has_run_for(self._expected_bar_date()):
                self._sample_tag = "0600_fallback"
                logger.warning("前一晚 22:00 影子收集沒有完成，本次 06:00 掃描代寫（sample_slot=0600_fallback）")
            if self._sample_tag:
                shadow.begin_run("熔斷中僅影子追蹤" if skip_new_signals else "", slot=self._sample_tag,
                                 bar_date=self._expected_bar_date())
            else:
                shadow.discard_run()
        except Exception as e:
            logger.warning(f"影子追蹤初始化失敗（不影響掃描）: {e}")
        with self._pre_lock:
            self._ctrl = []
            self._pre = {"skipped": 0, "passed": 0, "audited": 0, "mismatch": 0,
                         "recon_checked": 0, "recon_fixed": 0, "recon_samples": [],
                         "stale_skipped": 0, "stale_samples": []}
        self._exp_bar_date = self._expected_bar_date()
        logger.info(f"本次掃描應有的最新日 K 日期：{self._exp_bar_date or '無法判定'}（最後一根早於此日的標的不產生訊號）")
        for batch_idx, batch in enumerate(batches):
            logger.info(f"批次 {batch_idx+1}/{len(batches)}（{len(batch)} 檔，同時 {_SCAN_CONCURRENCY} 檔）")
            with concurrent.futures.ThreadPoolExecutor(max_workers=_SCAN_CONCURRENCY) as pool:
                futures = {}
                for ticker in batch:
                    fut = pool.submit(self._scan_single_with_timeout, ticker, market_overview,
                                       fetch_all_timeframes, _inst_snapshot,
                                       generate_signal_tw, get_stock_info)
                    futures[fut] = ticker
                    time.sleep(SYSTEM["scan_delay_sec"])
                for fut in concurrent.futures.as_completed(futures):
                    ticker = futures[fut]
                    try:
                        sig = fut.result()
                        if sig:
                            all_signals.append(sig)
                        scanned_count += 1
                        scanned_ok.add(ticker)
                    except concurrent.futures.TimeoutError:
                        error_count += 1
                        _rec_err("timeout", ticker)
                        logger.warning(f"[{ticker}] 掃描逾時（{self._SCAN_SINGLE_TIMEOUT_SEC}秒），放棄這檔繼續下一檔")
                    except Exception as e:
                        # 2026-12-03 稽核：程式正在關閉（部署重啟）時，剩下每一檔都會秒回
                        # 「cannot schedule new futures after interpreter shutdown」。原本當成單檔錯誤繼續，
                        # 結果把只掃了一部分的結果當成完整掃描存檔。改為整次中止，交給開機補跑重做。
                        if isinstance(e, RuntimeError) and "interpreter shutdown" in str(e):
                            logger.warning(f"程式關閉中，掃描中止於 {ticker}（已掃 {scanned_count} 檔），不存成完整結果")
                            raise
                        error_count += 1
                        _rec_err("exception", ticker, e)
                        logger.warning(f"[{ticker}] 掃描錯誤: {e}")
            if batch_idx < len(batches) - 1:
                time.sleep(2)
            # ★ 修正：2026-09-03——每批次結束主動觸發一次 gc，儘早回收
            # yfinance/pandas 呼叫產生的暫時物件，降低 512MB 方案上長時間
            # 掃描（30+ 分鐘、1000+ 檔）累積的記憶體壓力。
            gc.collect()

        # ★ 2026-12-01：逾時標的的晚到結果（見 _scan_single_with_timeout）
        if self._late_futs:
            recovered = self._collect_late_results()
            for tk, sig in recovered.items():
                if sig:
                    all_signals.append(sig)
                scanned_count += 1
                scanned_ok.add(tk)
                error_count -= 1
                err_detail["timeout"] = max(0, err_detail.get("timeout", 0) - 1)
                mk = "上櫃" if str(tk).endswith(".TWO") else ("上市" if str(tk).endswith(".TW") else "其他")
                if err_detail["by_market"].get(mk):
                    err_detail["by_market"][mk] -= 1
                    if not err_detail["by_market"][mk]:
                        err_detail["by_market"].pop(mk)
                if tk in err_detail["tickers"]:
                    err_detail["tickers"].remove(tk)
            err_detail["late_recovered"] = len(recovered)
            logger.info(f"逾時晚到結果回收：{len(self._late_futs)} 檔逾時，{len(recovered)} 檔在寬限 {self._LATE_GRACE_SEC} 秒內完成並納入"
                        + (f"（{'、'.join(recovered)}）" if recovered else ""))
            self._late_futs = {}

        # 影子追蹤：記錄所有候選與對照組（學習資料），再決定是否真的往下產生實際訊號
        try:
            import shadow
            if self._sample_tag:
                shadow.capture_candidates(all_signals, market_overview)
                shadow.flush_controls(list(self._ctrl))
                shadow.flush_rejects()
                shadow.record_cutover(self._exp_bar_date, self._sample_tag)
                # 這個交易時段稍早（16:30／18:30）已推的訊號，當時還沒有候選列可標記，這裡補標推送與送達
                _st0 = self._session_state(store, self._cur_target())
                _prev = list((_st0.get("tickers") or {}).keys())
                if _prev:
                    shadow.backfill_session_marks(_prev, self._exp_bar_date,
                                                  {t: bool(v.get("delivered")) for t, v in _st0["tickers"].items()})
        except Exception as e:
            logger.warning(f"影子追蹤記錄失敗（不影響掃描）: {e}")
        # ★ 2026-11-29 分數下修提醒（不撤回）：這個交易時段稍早已推過的訊號，這次重算後不再符合或分數下降 ≥5
        _target = self._cur_target()
        _sess = self._session_state(store, _target)
        _reminders = []
        # 行情過期而被略過的標的也會回 None：過期比例 ≥5% 時（資料問題，不是訊號變差）不發提醒，避免誤報
        _stale_share = int(self._pre.get("stale_skipped", 0)) / max(1, total_tickers)
        if self._is_addon and not skip_new_signals and market_overview.get("can_trade", True) \
                and not _sess.get("_read_error") and _stale_share < 0.05:
            _reminders = self._score_drop_reminders(_sess, all_signals, scanned_ok)
        if skip_new_signals and not hc_mode and all_signals:
            # 風控熔斷：候選照樣記一筆「risk_gate_skip」，之後才知道熔斷期間錯過了什麼
            self._sel_begin(all_signals)
            self._sel_mark([], "risk_gate_skip")
        if skip_new_signals:
            if hc_mode:
                from risk_manager import high_conf_ok
                all_signals = [x for x in all_signals if high_conf_ok(x, hc_record)]
                for x in all_signals:
                    x["over_cap_exception"] = True
            else:
                all_signals = []

        # 4. 過濾排序
        logger.info("Step 4/5: 過濾與排序...")
        # ★ 新增：2026-09-16——使用者要求逐一核對歷史訊號實際結果時發現：群益台灣
        # 精選高息(00919.TW) 在 09-10、09-14、09-15 被連續推薦了三次 buy，全友
        # (2305.TW) 09-09、09-11、09-14、09-15 被推薦了四次——不是系統認為這檔
        # 特別好才連續強調，是舊評分公式讓大量候選同分，「今天恰好又擠進前2名」
        # 純屬巧合；就算評分公式已經修正，同一檔標的只要連續幾天都符合門檻，
        # 沒有機制阻止它每天都被重複推播，使用者等於在同一檔還沒平倉的部位上
        # 被反覆提醒「進場」，容易誤以為是三個獨立、加倍確認的機會，實際上是
        # 同一個部位的風險被重複計入。這裡在排序前先排除「目前已有未平倉/未結算
        # 訊號」的標的，同一檔要等前一筆訊號觸及停損/停利/逾期平倉後，才會再次
        # 出現在候選名單中。
        try:
            _pst, _pending = store.read_pending_signals()
            if _pst != "ok":
                raise RuntimeError("未平倉訊號清單讀取失敗")
            active_tickers = {s.get("ticker") for s in _pending}
            # ★ 新增：2026-09-16——連同已在手上、尚未平倉的訊號的 sector 一起
            # 傳給 _filter_and_rank()，讓相關性群組上限（MAX_PER_CORRELATION_GROUP）
            # 是「含既有持倉」的真實曝險計算，而不是只看今天新掃出來的候選，
            # 否則今天新增2檔半導體訊號時，系統不會知道你手上可能已經有2檔
            # 半導體部位還沒平倉，等於上限形同虛設。
            # ★ 修正：2026-09-18——原本只傳 sector 字串，_correlation_group_key()
            # 拿不到 ticker，sector 抓取失敗（空字串）的既有持倉全部會被歸進
            # 同一個共用的「其他」桶，見 _correlation_group_key() 說明的那個
            # bug。這裡改傳完整的 _pending（含 ticker），讓 fallback 能用
            # ticker 讓每筆不明產業的持倉自成一組。
            active_positions = _pending
        except Exception as e:
            # ★ 2026-11-12（Q-P0-06）：讀不到既有持倉時，名額／資金／組合風險上限都無從計算，
            # 不可當成「沒有持倉」放行——本次不發新訊號（原本以空清單繼續）。
            logger.error(f"取得未平倉訊號清單失敗，無法計算持倉與風險上限，本次不產生新訊號（fail-closed）: {e}")
            active_tickers = set()
            active_positions = []
            all_signals = []
        filtered = self._filter_and_rank(all_signals, market_overview, active_tickers, active_positions)
        # ★ 修正：2026-09-27——使用者回報系統顯示「已有14個持倉，暫停新增（上限5）」，
        # 查證後發現這不是 _resolve_pending_signals() 逾期平倉邏輯失效（14筆訊號查
        # 出來全部只有3天，遠低於 signal_expire_days=15，本來就還不該被強制平倉），
        # 而是這裡的一個真正的bug：check_max_positions() 熔斷只在「整次掃描開始前」
        # 檢查一次未平倉數是否已經 >= MAX_SIMULTANEOUS_POSITIONS（見上方 Step 2/5
        # 之前的檢查），如果開始時数字還沒到上限（例如剩4個名額），熔斷不會觸發，
        # 掃描就會照常進行到這裡——但這裡原本只用 TELEGRAM_CONFIG["max_signals_
        # per_day"]（10）去截斷，跟 MAX_SIMULTANEOUS_POSITIONS（5）完全是兩個不
        # 相關的數字，等於「這次掃描最多推播幾則」跟「總共最多能有幾個未平倉部位」
        # 之間沒有任何關聯。2026-09-24 那次掃描開始時未平倉數還沒到5，但當天篩選後
        # 找到的候選一路推到 max_signals_per_day=10 這個上限，一次性把未平倉數從個位數
        # 推高到14，之後熔斷才在「已經超標」的狀態下持續擋住後續所有掃描——換句話說，
        # 熔斷本身沒壞，是「單次掃描可以新增幾筆」原本就沒有真正跟持倉上限掛勾。這裡
        # 補上第二層真正的上限：這次最多只能再新增 (MAX_SIMULTANEOUS_POSITIONS -
        # 目前未平倉數) 筆，兩個上限取較小值，之後不管單次掃描候選再多，未平倉數永遠
        # 不會超過 MAX_SIMULTANEOUS_POSITIONS。
        from config import MAX_SIMULTANEOUS_POSITIONS
        remaining_slots = max(0, MAX_SIMULTANEOUS_POSITIONS - len(active_positions))
        signal_cap = min(TELEGRAM_CONFIG["max_signals_per_day"], remaining_slots)
        if hc_mode:
            signal_cap = 1     # 例外：持倉滿額時每次最多只通知 1 檔
        # ★ 新增：2026-10-05——弱勢市場降載。9/30、10/1 當時市場情緒分數僅 32（偏空）、
        # 外資連續賣超，系統卻在兩天內連推 6 檔做多，且全部同方向、同時進場，等於把
        # 同一個「大盤再下殺」風險重複押了 6 次。情緒 < 40 時單次最多 2 檔，< 50 最多 3
        # 檔，把部位曝險隨大盤環境往下收，而不是只靠訊號分數（分數貼頂、沒有鑑別力）。
        # ★ 2026-12-03 使用者核准（STRAT-1203-SENTIMENT）：情緒分數缺資料時不再當 50 分（中性），
        # 改用「缺的項目以最不利計」的保守下限；連下限都沒有就當最弱（單次最多 2 檔）。
        _sv = market_overview.get("sentiment_score")
        if _sv is None:
            _sv = market_overview.get("sentiment_floor")
        try:
            _sent = float(_sv) if _sv is not None else 0.0
        except Exception:
            _sent = 0.0
        _regime_cap = 2 if _sent < 40 else 3 if _sent < 50 else signal_cap
        if _regime_cap < signal_cap:
            logger.info(f"run_daily_scan: 市場情緒 {_sent:.0f}（偏弱），單次訊號上限由 {signal_cap} 降為 {_regime_cap}")
            signal_cap = _regime_cap
        # ★ 2026-11-29 每個交易時段合計上限（暫行，統計研究完成前）：5 次掃描合計不超過「2 × 單次上限」，
        # 與原本 16:30＋08:20 兩次的總量相同；每次再扣掉這個時段已推過的檔數。讀不到已推清單時本次不發（fail-closed）。
        _base_cap = min(TELEGRAM_CONFIG["max_signals_per_day"], _regime_cap)
        _sent_n = len(_sess.get("tickers") or {})
        _sess_left = 0 if _sess.get("_read_error") else max(0, 2 * _base_cap - _sent_n)
        if _sess_left < signal_cap:
            logger.info(f"run_daily_scan: 交易時段 {_target} 已推 {_sent_n} 檔，合計上限 {2 * _base_cap}，"
                        f"本次上限由 {signal_cap} 降為 {_sess_left}")
            signal_cap = _sess_left
        # ★ 2026-11-30 08:20 綜合定案（docs/design/SESSION_CONSENSUS_0820_1130.md）：
        # preview（16:30／18:30／22:00／06:00）只產生觀察名單；final（08:20）依各次掃描的穩健分數與報酬相關定案。
        self._preview_text = None
        self._cons_pending = None
        self._cons_calc_failed = False
        _role = self._consensus_role()
        if _role == "final" and not hc_mode:
            # 08:20 是這個交易時段唯一一次正式推送：上限＝時段合計（2 × 單次上限，與原本 16:30＋08:20 兩次總量相同），
            # 仍受剩餘持倉名額限制。
            signal_cap = min(remaining_slots, _sess_left)
            logger.info(f"run_daily_scan: 08:20 綜合定案，本次上限 {signal_cap}（時段合計剩 {_sess_left}、持倉名額剩 {remaining_slots}）")
        _pool = filtered
        if _role == "preview":
            _pool = self._consensus_preview(filtered, _target, _base_cap)
        elif _role == "final":
            _pool = self._consensus_pool(filtered, _target, active_positions)
        final_signals = _pool[:signal_cap]
        self._sel_mark(final_signals, "cap_cut")
        # ★ 新增：2026-10-28——資金上限：所有追蹤部位的進場成本合計不得超過帳戶資金。
        # ★ 2026-11-13（外部審查 P0）fail-closed：見 _cash_risk_fit()。這道檢查出錯時不得照常發訊號。
        final_signals, _fit_err = self._cash_risk_fit(final_signals, active_positions)
        self._sel_mark(final_signals, "cash_risk")
        if _sess.get("_read_error") and not (self._stop_reason or ("",))[0] == "blocked":
            self._stop_reason = ("blocked", "session_state_read_error")
        if _fit_err:
            self._stop_reason = ("blocked", "risk_check_error")
            try:
                store.add_event("risk", "資金／風險上限檢查失敗，本次不發新訊號",
                                f"原因：{_fit_err}。為安全起見本次掃描的新訊號全部不發（既有部位照常結算、影子追蹤照常記錄）。")
            except Exception as e:
                logger.warning(f"寫入風控事件失敗: {e}")
            try:
                from telegram_bot import send_alert
                send_alert("🛑 資金／風險上限檢查失敗，本次不發新訊號\n原因：" + _fit_err, "warning")
            except Exception as e:
                logger.warning(f"資金檢查失敗通知推播失敗: {e}")
        if len(filtered) > signal_cap:
            logger.info(
                f"run_daily_scan: 篩選後 {len(filtered)} 檔候選，但持倉上限只剩 "
                f"{remaining_slots} 個名額（{len(active_positions)}/{MAX_SIMULTANEOUS_POSITIONS} 已佔用），"
                f"本次只取分數最高的 {len(final_signals)} 檔，其餘留到下次未平倉數降低後再掃"
            )

        # ★ 2026-12-02 Codex 實作規劃：執行權確認要在 shadow.mark_sent 之前，否則失去執行權時影子資料仍被標成「已發」
        if not self._lease_fence(f"{self._slot} 掃描", abort=True):
            final_signals = []
        try:
            import shadow
            shadow.mark_sent([x.get("ticker") for x in final_signals], bar_date=self._exp_bar_date)
        except Exception as e:
            logger.warning(f"shadow.mark_sent: {e}")
        # ★ 2026-11-29：訊號帶上所用總經／籌碼資料的日期與掃描時段（16:30 用前一交易日法人／融資為設計如此）
        try:
            from data_fetcher import inst_status as _ist
            _inst_d = None if _inst_dropped else (_ist() or {}).get("date")
        except Exception:
            _inst_d = None
        for _s in final_signals:
            _s["scan_slot"] = self._slot
            _s["target_session"] = _target
            _s["inst_date"] = _inst_d
            _s["margin_date"] = (market_overview.get("margin") or {}).get("date")
            _s["foreign_date"] = (market_overview.get("foreign") or {}).get("date")
        for _s in final_signals:                      # run_id 血緣：記憶體 dict＋save_signal raw_json 同步帶
            _s["scan_run_id"] = run_id
        # ★ 2026-11-12 逐棒資料契約階段 2（LIVE10）：每筆訊號附「產生當下所用末根日K」的定案狀態
        # 與來源（讀快取最後一棒，與訊號引擎用的是同一條快取路徑）。舊棒無紀錄＝None，不猜。
        _bar_sum = {"final": 0, "provisional": 0, "unknown": 0}
        for _s in final_signals:
            try:
                _b = (store.get_cached_ohlcv_bars(_s.get("ticker", ""), "daily", limit=1) or [{}])[0]
                _s["bar_date_used"] = _b.get("bar_date")
                _s["bar_final"] = _b.get("is_final")
                _s["bar_source"] = _b.get("source")
                _bar_sum["final" if _b.get("is_final") == 1
                         else "provisional" if _b.get("is_final") == 0 else "unknown"] += 1
            except Exception:
                _s["bar_date_used"] = _s["bar_final"] = _s["bar_source"] = None
                _bar_sum["unknown"] += 1
        if self._is_addon:
            # 補發掃描：網頁「今日訊號」累加，不覆蓋稍早已推的訊號
            _new = {x.get("ticker") for x in final_signals}
            self.signals_today = [x for x in (self.signals_today or []) if x.get("ticker") not in _new] + final_signals
        else:
            self.signals_today = final_signals
        self.scan_count   += 1
        _now_iso = datetime.now(timezone.utc).isoformat()
        if self._is_addon:
            try:
                store.set_meta("last_premarket_scan_at", _now_iso)
            except Exception as e:
                logger.warning(f"寫回 last_premarket_scan_at 失敗: {e}")
        else:
            self.last_scan_at = _now_iso
        # ★ 修正：2026-09-18——同步寫回 DB meta 表，見 __init__() 說明，讓
        # job_scan_watchdog() 在 process 重啟後也能讀到「真正」的上次掃描
        # 時間，不會誤報「從未執行過」。
        if not self._is_addon:
            try:
                store.set_meta("last_scan_at", self.last_scan_at)
            except Exception as e:
                logger.warning(f"寫回 last_scan_at 失敗（不影響本次掃描結果）: {e}")

        if final_signals and not self._lease_fence(f"{self._slot} 掃描（寫入前）", abort=True):
            final_signals = []
        # NEW-04：08:20 定案先記「定案結果」，入帳後記「入帳失敗／待投遞」，推播走完才算完成（08:55 備援依狀態續做）
        _final_state = _role == "final" and self._cons_pending is not None
        self._last_unsaved, self._last_dups = [], []
        if _final_state:
            if not self._cstate_set(_target, "decided", mode="final", slot=self._slot, run_id=run_id,
                                    signals=final_signals, unsaved=[], push=None):
                # 寫不進「定案結果」：不入帳、不推播（fail-closed），08:55 備援以已存候選定案（Codex R1#3）
                _lease_alert(f"🛑 {_target} 08:20 定案結果寫不進資料庫，本次不入帳、不推播；08:55 備援會以已存候選重新定案")
                raise FinalStateWriteError("定案結果寫入失敗")
        _push_pending_mark(run_id, self._slot, final_signals)     # SYS-10：推播步驟結束後清除
        _decided = list(final_signals)
        final_signals = self._persist_final_signals(final_signals)
        if getattr(self, "_persist_aborted", False):
            raise LeaseLostError("入帳途中失去執行權")
        if _final_state:
            self._cstate_set(_target, "persist_failed" if self._last_unsaved else "pending_push",
                             signals=[x for x in _decided if x not in self._last_dups],
                             unsaved=[x.get("id") for x in self._last_unsaved])
        self._sel_mark(final_signals, "db_unsaved")
        self._sel_flush(run_id, _target, filtered)
        self._consensus_finish(_target, final_signals, mode="final")
        # ★ 2026-11-29：記錄這個交易時段已推過的訊號（後續掃描只補發、合計上限、分數下修提醒都靠它）
        if not _sess.get("_read_error"):
            for _s in final_signals:
                _sess["tickers"][_s.get("ticker")] = {"score": _s.get("score"), "slot": self._slot,
                                                      "name": _s.get("name") or _s.get("code")}
            self._session_save(store, _target, _sess)

        stats = {
            "scanned":       scanned_count,
            "errors":        error_count,
            "signals_found": len(all_signals),
            "signals_sent":  len(final_signals),
            "duration_min":  round((time.time() - start_time) / 60, 1),
            "duration_sec":  round(time.time() - start_time, 1),
            "run_id":        run_id,
            "errors_detail": err_detail if error_count else None,   # 無錯誤存 NULL、不存空殼
        }
        if self._preview_text:
            stats["preview_text"] = self._preview_text
        if getattr(self, "_cons_text", None):
            stats["consensus_text"] = self._cons_text
        store.save_scan_history(stats)
        try:
            _stale = int(self._pre.get("stale_skipped", 0))
            if _stale:
                _share = _stale / max(1, total_tickers)
                _msg = (f"本次掃描有 {_stale}/{total_tickers} 檔的最後一根日 K 早於應有日期 {self._exp_bar_date}，"
                        f"已略過不產生訊號。樣本：{self._pre.get('stale_samples')}")
                (logger.error if _share >= 0.2 else logger.warning)(_msg)
                if _share >= 0.2:
                    store.add_event("risk", "行情資料過期，多數標的未產生訊號", _msg[:500])
                    try:
                        from telegram_bot import send_alert
                        send_alert(f"⚠️ 行情資料過期：{_stale}/{total_tickers} 檔的日 K 不是 {self._exp_bar_date}，本次已略過這些標的", "warning")
                    except Exception as e:
                        logger.warning(f"行情過期通知推播失敗: {e}")
        except Exception as e:
            logger.warning(f"行情過期統計失敗（不影響掃描結果）: {e}")
        try:
            pre = dict(self._pre)
            tot = pre["skipped"] + pre["passed"]
            store.set_meta("last_scan_audit", {
                "run_id": run_id,
                "slot": getattr(self, "_slot", None),   # 2026-12-02：只記是哪一場掃描（公開首頁標示批次用），不影響任何計算
                "date": datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M"),
                "universe": total_tickers, "examined": tot, "skipped": pre["skipped"], "passed": pre["passed"],
                "skip_rate": round(pre["skipped"] / tot * 100, 1) if tot else None,
                "audited": pre["audited"], "mismatch": pre["mismatch"],
                "recon_checked": pre["recon_checked"], "recon_fixed": pre["recon_fixed"],
                "recon_samples": pre["recon_samples"], "duration_sec": stats["duration_sec"],
                # ★ 2026-11-13：最後一根日 K 早於應有日期而被略過的標的（stale bar fail-closed）
                "expected_bar_date": self._exp_bar_date, "stale_skipped": pre.get("stale_skipped", 0),
                "unfinal_skipped": pre.get("unfinal_skipped", 0),   # 2026-11-14：盤中未收盤日 K 而略過的標的
                "stale_samples": pre.get("stale_samples", []),
                # ★ 2026-11-12 逐棒階段 2：本批訊號所用末棒定案統計（unknown＝舊棒無紀錄，誠實列出）
                "bar_final_summary": _bar_sum,
            })
        except Exception as e:
            logger.warning(f"寫入掃描稽核失敗: {e}")

        # 5. 推播
        logger.info("Step 5/5: 推播訊號...")
        self._notice_lost = False          # 每一輪重新計算「通知送不出也存不了」（第 7 輪 M7）
        self._last_deliveries = {}
        if self._is_addon:
            _push_st = self._push_premarket(final_signals, stats, reminders=_reminders, slot=self._slot)
        else:
            _push_st = self._push_signals(final_signals, market_overview, stats) or "sent"   # 個別失敗另有私訊
        # 失去執行權就什麼都不再送（含漏推告警與終局通知），留給接手者依投遞帳本續做（P0 租約 Codex 第 6 輪 HIGH）
        if self._lease_lost():
            raise LeaseLostError("推播途中失去執行權")      # 不寫定案完成／時段完成標記（Codex R1#2）
        # 只有確定走完推播才清除對帳標記；被略過、沒送達或中途出錯就當場私訊站主（送不出去留給對帳）（Codex 12/05）
        if _push_st in ("sent", "dup", "terminal"):
            _push_pending_clear(run_id)
            self._push_terminal_notice(_push_st, self._slot, sess=_target)
        else:
            _notify_unpushed_now(run_id, self._slot, self._unpushed_targets(final_signals, _push_st), _push_st,
                                 resume_note=_RESUME_NOTE if _final_state else None, guard=self._lease_guard)
        if self._lease_lost():
            raise LeaseLostError("推播途中失去執行權")      # 不寫定案完成／時段完成標記（Codex R1#2）
        _final_st = None
        if _role == "final" and getattr(self, "_cons_calc_failed", False):
            _final_st = "calc_error"        # 綜合定案計算失敗：不是「零訊號定案」，首頁／心跳不可當成已定案（Codex R2#3）
        if _final_state:
            _final_st = self._cstate_after_push(_target, "final", _push_st, [x.get("ticker") for x in final_signals],
                                                getattr(self, "_cons_summary", None))

        try:
            import shadow
            if not self._is_addon:
                shadow.resolve_pending()
            if self._sample_tag:
                _p = dict(self._pre)
                shadow.finish_run(universe=total_tickers, pre_skipped=_p.get("skipped"), pre_passed=_p.get("passed"))
        except Exception as e:
            logger.warning(f"影子追蹤結算失敗（不影響掃描）: {e}")

        # ★ 2026-11-11 策略引擎 2b-2：結算 standalone 策略假想訊號（純研究、獨立表，不影響掃描）。
        try:
            if not self._is_addon:
                from strategies import store as _strat_store
                _sr = _strat_store.resolve_pending()
                if _sr.get("closed"):
                    logger.info(f"策略 shadow 結算：新結案 {_sr['closed']} 筆")
        except Exception as e:
            logger.warning(f"策略 shadow 結算失敗（不影響掃描）: {e}")

        try:
            _rs = resource_snapshot()
            stats["resources"] = _rs
            logger.info("掃描資源觀測 " + " ".join(f"{k}={v}" for k, v in _rs.items()))
            _orphan_alert(_rs)
            with _ORPHANS_LOCK:
                _ORPHAN_PEAK["n"] = len(_ORPHANS)        # 峰值以「每次掃描」為單位重新起算
        except Exception:
            pass
        logger.info(
            f"═══ 掃描完成 ═══\n"
            f"  掃描：{scanned_count} 檔（錯誤：{error_count}）\n"
            f"  發現：{len(all_signals)} → 篩選後：{len(final_signals)}\n"
            f"  耗時：{stats['duration_sec']} 秒"
        )
        if self._lease_lost():
            raise LeaseLostError("寫完成標記前失去執行權")
        self._session_scan_done(_target, run_id)
        try:   # ★ 2026-11-29：每個排程時段的完成標記（各時段看門狗用）
            _day = getattr(self, "_slot_day", None) or datetime.now(timezone(timedelta(hours=8))).strftime('%Y-%m-%d')
            store.set_meta(f"scan_slot_done:{_day}:{self._slot}",
                           {"at": datetime.now(timezone.utc).isoformat(), "run_id": run_id,
                            "target": _target, "sent": len(final_signals),
                            # NEW-04：掃描跑完但定案未完成時帶 final_state，首頁／健檢不可把它當成已定案
                            **({"final_state": _final_st} if _final_st else {})})
        except Exception as e:
            logger.warning(f"寫入掃描時段完成標記失敗: {e}")
        return stats

    def run_consensus_fallback(self) -> Optional[Dict]:
        """08:55 備援／複查入口。定案（或續做）在這一輪走完之後再看一次待通知：這一輪才產生、又送不出去的終局通知
        也要讓排程繼續複查（P0 租約 Codex 第 6 輪 MEDIUM：原本同一輪回 final_state=done，排程就不再複查）。"""
        _tgt = self.target_session()
        _prev_pin = self._pin_target(_tgt)      # 備援／複查這一輪固定進場日（第 8 輪 HIGH-2；未取鎖，出錯直接拋出）
        # 記下這一輪實際固定的進場日（執行緒區域）：排程端在同一執行緒交接補送時用同一個，
        # 不再自己呼叫 target_session()——跑到一半跨過中午時會換成下一個交易日（第 15 輪 MEDIUM）
        self._tl_target.last_fallback = _tgt
        try:
            return self._run_consensus_fallback_outer()
        finally:
            self._pin_target(_prev_pin)

    def last_fallback_target(self) -> Optional[str]:
        """這個執行緒上一次 run_consensus_fallback 固定的進場日（沒有就回 None）。"""
        tl = getattr(self, "_tl_target", None)
        return getattr(tl, "last_fallback", None) if tl is not None else None

    def _run_consensus_fallback_outer(self) -> Optional[Dict]:
        r = self._run_consensus_fallback_inner()
        try:
            if (r is None or (isinstance(r, dict) and r.get("final_state") == "done")) \
                    and self._flush_pending_notices(self._cur_target()):
                out = dict(r or {})
                out.update(ok=False, reason="notice_pending")
                return out
        except Exception as e:
            logger.warning(f"run_consensus_fallback: 待通知檢查失敗: {e}")
        return r

    def _run_consensus_fallback_inner(self) -> Optional[Dict]:
        """★ 2026-11-30：08:20 綜合定案沒有完成時（08:55 檢查），用已存的最近一次觀察名單候選（優先 06:00）定案。
        不重新掃描、不抓新行情；風控閘門、名額、資金、風險上限照舊。沒有任何已存候選就不推並告警（不用舊資料硬湊）。
        ★ 2026-12-06 NEW-04／NEW-05（站主核准）：
        · 08:20 已定案但入帳失敗或推播沒走完（consensus_state）→ 依狀態續做（_consensus_resume），不重新定案。
        · 原掃描還在跑（本機鎖或另一台持有執行權）→ 回 {"ok": False, "reason": "busy"}，由排程記「待複查」後在定案時窗內有限次數複查
          （原本回 None 直接放棄）。資料庫故障取不到執行權 → reason="lease_error"，同樣複查。
        回傳 None＝已完成或未啟用，不需複查。"""
        from config import SESSION_CONSENSUS as C
        from state_store import store
        if not C.get("enabled"):
            return None
        target = self._cur_target()
        _r0, _st0 = store.read_meta(self.CSTATE_PREFIX + target)
        _rd, _done = store.read_meta(f"consensus_done:{target}")
        if "error" in (_r0, _rd):
            # 讀不到定案狀態：不能判斷是要續做還是重新定案 → 不動作，記待複查（Codex R1#3）
            logger.error("08:20 定案備援：讀不到定案狀態，記待複查")
            return {"ok": False, "reason": "state_read_error"}
        _st0 = _st0 if isinstance(_st0, dict) else {}
        if _st0.get("state") not in self.CSTATE_RESUMABLE:
            # 12/05 SYS-10：08:20 已定案但推播沒完成時，在這裡就會發現。待續做的批次不在這裡通知（續做會補送，結束時再對帳）
            check_unpushed_signals("08:55 備援檢查")
        _np = self._flush_pending_notices(target)      # 之前送不出去的終局通知（Codex 第 5 輪 MEDIUM）
        if _done:
            return {"ok": False, "reason": "notice_pending"} if _np else None
        if not self._scan_lock.acquire(blocking=False):
            logger.warning("08:20 定案備援：掃描仍在進行中，記待複查")
            return {"ok": False, "reason": "busy"}
        today = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d")
        lease = _RunLease(f"scan:{today}:{C.get('final_slot', '0820')}")   # 與 08:20 掃描同一把：兩者不會同時定案
        if not lease.acquire():
            self._scan_lock.release()
            if lease.acquire_error:
                logger.error("08:20 定案備援：無法取得執行權（資料庫錯誤），記待複查")
                return {"ok": False, "reason": "lease_error"}
            logger.warning("08:20 定案備援：另一個實例正在執行 08:20 掃描或備援，記待複查")
            return {"ok": False, "reason": "busy"}
        self._lease = lease
        try:
            import jobrun
            jobrun.start("final")
        except Exception:
            pass
        _rd, _done = store.read_meta(f"consensus_done:{target}")   # 取得執行權後再確認一次（可能剛被另一台完成）
        _r1, _st = store.read_meta(self.CSTATE_PREFIX + target)    # 取得執行權後重讀（原掃描可能剛寫完新狀態）
        _st = _st if isinstance(_st, dict) else {}
        if _done or "error" in (_rd, _r1) or _st.get("state") == "done":
            if not _done and _rd != "error" and _r1 != "error":
                # 狀態已 done 但完成標記不見（不應發生）：補寫完成標記，不重新定案
                self._consensus_mark_done(target, _st.get("mode") or "final", [], _st.get("summary"))
            self._lease = None
            lease.release()
            self._scan_lock.release()
            if "error" in (_rd, _r1):
                logger.error("08:20 定案備援：取得執行權後讀不到定案狀態，記待複查")
                return {"ok": False, "reason": "state_read_error"}
            return None
        if _st.get("state") in self.CSTATE_RESUMABLE:
            try:
                return self._consensus_resume(store, target, _st)
            except Exception as e:
                logger.error(f"_consensus_resume: {e}", exc_info=True)
                self._jobrun_final("failed", type(e).__name__)
                return {"ok": False, "reason": str(e)[:120], "final_state": _st.get("state")}
            finally:
                self._mode, self._slot = "close", "1630"
                self._lease = None
                lease.release()
                self._scan_lock.release()
        try:
            self._mode, self._slot = "addon", C.get("final_slot", "0820")
            src, cands = None, None
            for sl in (C.get("fallback_slot", "0600"), "2200", "1830", "1630"):
                _rc, c = store.read_meta(f"session_cands:{target}:{sl}")
                if _rc == "error":
                    # 讀不到較新的候選：不往下用較舊的，也不當成沒有候選（Codex R2#2）→ 記待複查
                    logger.error(f"08:20 定案備援：讀不到 {sl} 候選（資料庫錯誤），記待複查")
                    self._jobrun_final("failed", "cands_read_error")
                    return {"ok": False, "reason": "cands_read_error"}
                if isinstance(c, dict) and c.get("signals") is not None:
                    src, cands = sl, c
                    break
            from telegram_bot import send_alert
            if not cands:
                send_alert(f"🛑 08:20 綜合定案沒有完成，也沒有可用的觀察名單資料（{target}），今天不推正式訊號", "error",
                           private=True)
                self._jobrun_final("blocked", "no_candidates")
                return {"ok": False, "reason": "no_candidates"}
            gate = self._risk_gate(store)
            st, pending = store.read_pending_signals()
            if gate["skip"] or st != "ok":
                send_alert("🛑 08:20 定案備援：風控閘門未通過或持倉讀不到，今天不推正式訊號\n" + "\n".join(gate["msgs"]), "warning",
                           private=True)
                self._jobrun_final("blocked", "risk_gate")
                return {"ok": False, "reason": "risk_gate"}
            held = {p.get("ticker") for p in pending}
            qualified = [x for x in (cands.get("signals") or []) if x.get("ticker") not in held]
            _stop = None                              # S04：(結果, 原因)，見 _run_daily_scan_impl
            # ★ 2026-12-06 W08：備援名單可能來自較早的場次，用現在的大盤／VIX 重驗多單硬閘門；無法確認就不發多單
            if any(x.get("direction") == "buy" for x in qualified):
                try:
                    from data_fetcher import fetch_market_overview
                    from risk_manager import check_market_circuit_breaker
                    _mc = check_market_circuit_breaker(self._call_with_timeout(self._MARKET_OVERVIEW_TIMEOUT_SEC, fetch_market_overview))
                except Exception as e:
                    _mc = {"data_available": False, "message": f"大盤資料取得失敗：{e}"}
                if _mc.get("action") == "stop_buy" or _mc.get("data_available") is not True:
                    _nb = sum(1 for x in qualified if x.get("direction") == "buy")
                    qualified = [x for x in qualified if x.get("direction") != "buy"]
                    _stop = ("zero", "market_stop_buy") if _mc.get("action") == "stop_buy" else ("blocked", "market_data")
                    send_alert(f"⚠️ 08:55 備援定案：大盤／VIX {'觸發熔斷' if _mc.get('action') == 'stop_buy' else '資料不完整'}，"
                               f"排除 {_nb} 檔做多候選（{_mc.get('message') or ''}）", "warning", private=True)
            self._exp_bar_date = cands.get("bar_date")
            self._sel = {x.get("ticker"): {"raw": x.get("score"), "status": None, "sig": x} for x in qualified}
            self._sel_live = set(self._sel)
            self._cons_pending = None
            self._fallback_src = src                  # 讓綜合定案只用真的有跑完的掃描（不把備援當一次 08:20 掃描）
            self._cons_calc_failed = False
            try:
                picked = self._consensus_pool(qualified, target, pending)
            finally:
                self._fallback_src = None
            if self._cons_calc_failed:
                self._jobrun_final("failed", "consensus_calc_error")
                return {"ok": False, "reason": "consensus_calc_error"}
            sess = self._session_state(store, target)
            base = int(cands.get("base_cap") or 0)
            from config import MAX_SIMULTANEOUS_POSITIONS
            cap = 0 if sess.get("_read_error") else max(0, min(2 * base - len(sess.get("tickers") or {}),
                                                              MAX_SIMULTANEOUS_POSITIONS - len(pending)))
            final, err = self._cash_risk_fit(picked[:cap], pending)
            final = [] if err else final
            if sess.get("_read_error"):
                _stop = ("blocked", "session_state_read_error")
            if err:
                _stop = ("blocked", "risk_check_error")
            if err:   # 2026-12-06：備援路徑原本只記 log，比照正式路徑通知站主
                try:
                    from telegram_bot import send_alert
                    send_alert("🛑 08:55 備援定案：資金／風險上限檢查失敗，本次不發新訊號\n原因：" + err, "warning", private=True)
                except Exception as e:
                    logger.warning(f"備援資金檢查失敗通知推播失敗: {e}")
            import uuid as _uuid
            run_id = f"fb{src}-{datetime.now(timezone(timedelta(hours=8))).strftime('%Y%m%d-%H%M%S')}-{_uuid.uuid4().hex[:6]}"
            for x in final:
                x["scan_run_id"], x["scan_slot"], x["target_session"] = run_id, f"fallback_{src}", target
            if not self._lease_fence("08:20 定案備援"):
                return {"ok": False, "reason": "lease_lost"}
            # NEW-04：備援定案也記持久狀態（定案結果→入帳→待投遞→完成），之後的複查可依狀態續做
            self._last_unsaved, self._last_dups = [], []
            if not self._cstate_set(target, "decided", mode=f"fallback_{src}", slot=self._slot, run_id=run_id,
                                    signals=final, unsaved=[], push=None):
                _lease_alert(f"🛑 {target} 08:55 備援定案結果寫不進資料庫，本次不入帳、不推播，稍後複查")
                self._jobrun_final("failed", "state_write_error")
                return {"ok": False, "reason": "state_write_error"}
            _push_pending_mark(run_id, f"fallback_{src}", final)   # SYS-10：推播步驟結束後清除
            _decided = list(final)
            final = self._persist_final_signals(final)
            if self._persist_aborted:
                self._jobrun_final("failed", "lease_lost")
                return {"ok": False, "reason": "lease_lost", "final_state": "decided"}
            self._cstate_set(target, "persist_failed" if self._last_unsaved else "pending_push",
                             signals=[x for x in _decided if x not in self._last_dups],
                             unsaved=[x.get("id") for x in self._last_unsaved])
            if not sess.get("_read_error"):
                for x in final:
                    sess["tickers"][x.get("ticker")] = {"score": x.get("score"), "slot": f"fallback_{src}",
                                                        "name": x.get("name") or x.get("code")}
                self._session_save(store, target, sess)
            try:
                import shadow
                shadow.mark_sent([x.get("ticker") for x in final], bar_date=self._exp_bar_date)
            except Exception as e:
                logger.warning(f"備援 mark_sent: {e}")
            self._consensus_finish(target, final, mode=f"fallback_{src}")
            stats = {"scanned": len(qualified), "duration_min": 0, "run_id": run_id,
                     "consensus_text": (self._cons_text or "") + f"\n⚠️ 08:20 掃描未完成，本次以 {src} 已存候選備援定案（行情同前一交易日收盤）"}
            self._notice_lost = False          # 每一輪重新計算「通知送不出也存不了」（第 7 輪 M7）
            self._last_deliveries = {}
            _push_st = self._push_premarket(final, stats, slot=self._slot)
            if self._lease_lost():
                self._jobrun_final("failed", "lease_lost")
                return {"ok": False, "reason": "lease_lost", "final_state": "pending_push"}
            if _push_st in ("sent", "dup", "terminal"):
                _push_pending_clear(run_id)
                self._push_terminal_notice(_push_st, self._slot, sess=target)
            else:
                _notify_unpushed_now(run_id, f"08:55 備援（{src}）", self._unpushed_targets(final, _push_st), _push_st,
                                     resume_note=_RESUME_NOTE_RECHECK, guard=self._lease_guard)
            _fs = self._cstate_after_push(target, f"fallback_{src}", _push_st, [x.get("ticker") for x in final],
                                          getattr(self, "_cons_summary", None))
            _res, _why = ("ok" if final else "zero") if _fs == "done" else "failed", f"fallback_{src}"
            if _res == "zero" and _stop:              # S04：資料不足或檢查失敗而停發，不記成正常零檔
                _res, _why = _stop[0], f"{_stop[1]}（fallback_{src}）"
            self._jobrun_final(_res, _why,
                               f"final={len(final)} push={_push_st} state={_fs}")
            return {"ok": True, "source": src, "sent": len(final), "push": _push_st, "final_state": _fs}
        except Exception as e:
            logger.error(f"run_consensus_fallback: {e}", exc_info=True)
            self._jobrun_final("failed", type(e).__name__)
            return {"ok": False, "reason": str(e)[:120]}
        finally:
            self._mode, self._slot = "close", "1630"
            self._lease = None
            lease.release()
            self._scan_lock.release()

    def _consensus_resume(self, store, target: str, st: Dict) -> Dict:
        """NEW-04：依持久狀態續做 08:20（或備援）定案，不重新定案。呼叫端已持有本機鎖與 08:20 執行權。
        · 只補入帳資料庫裡還沒有的訊號（以 id 查詢；讀不到就不動作，避免重複入帳）
        · 推播走投遞帳本（同一進場日的 final 場次鍵）：已送達、已拒絕、狀態不明的都不重送；不重送摘要
        · 入帳全部成功且推播走完才寫 consensus_done"""
        from config import SESSION_CONSENSUS as C
        from telegram_bot import send_alert
        state0 = st.get("state")
        mode = st.get("mode") or "final"
        slot = C.get("final_slot", "0820")
        self._mode, self._slot = "addon", slot
        run_id = st.get("run_id") or f"resume-{datetime.now(timezone(timedelta(hours=8))).strftime('%Y%m%d-%H%M%S')}"
        sigs = [x for x in (st.get("signals") or []) if isinstance(x, dict) and x.get("id")]
        rs, existing = store.existing_signal_ids([x["id"] for x in sigs])
        if rs != "ok":
            send_alert(f"🛑 08:20 定案續做：讀不到資料庫確認哪些訊號已入帳（{target}），本次不動作，稍後複查", "error", private=True)
            self._jobrun_final("failed", "resume_read_error")
            return {"ok": False, "reason": "resume_read_error", "final_state": state0}
        to_save = [x for x in sigs if x["id"] not in existing]
        if not self._lease_fence("08:20 定案續做"):
            return {"ok": False, "reason": "lease_lost", "final_state": state0}
        self._last_unsaved, self._last_dups = [], []
        self._persist_aborted = False
        saved_new = self._persist_final_signals(to_save) if to_save else []
        if self._persist_aborted:
            self._jobrun_final("failed", "lease_lost")
            return {"ok": False, "reason": "lease_lost", "final_state": state0}
        saved = [x for x in sigs if x["id"] in existing] + saved_new
        self._cstate_set(target, "persist_failed" if self._last_unsaved else "pending_push",
                         signals=[x for x in sigs if x not in self._last_dups],
                         unsaved=[x.get("id") for x in self._last_unsaved])
        if saved_new:
            sess = self._session_state(store, target)
            if not sess.get("_read_error"):
                for x in saved_new:
                    sess["tickers"][x.get("ticker")] = {"score": x.get("score"), "slot": x.get("scan_slot") or slot,
                                                        "name": x.get("name") or x.get("code")}
                self._session_save(store, target, sess)
            _new = {x.get("ticker") for x in saved_new}
            self.signals_today = [x for x in (self.signals_today or []) if x.get("ticker") not in _new] + saved_new
        self._notice_lost = False          # 每一輪重新計算「通知送不出也存不了」（第 7 輪 M7）
        self._last_deliveries = {}
        # 續做用自己的對帳批次號（與原批次不同，Codex R2#8）；同一進場日多次續做共用同一個（不帶時分秒），
        # 未推播通知不會每 5 分鐘換新鍵重發（獨立複審 R4）
        orig_run_id = run_id
        run_id = f"{run_id}-resume"
        if saved:
            _push_pending_mark(run_id, slot, saved)
        _push_pending_clear(orig_run_id)     # 原批次的待推播標記由本次（續做批次）接手，避免補送成功後仍誤報（Codex R3#4）
        if saved:
            push_st = self._push_premarket(saved, {}, slot=slot, resume=True)
        else:
            push_st = "sent"
        if self._lease_lost():
            self._jobrun_final("failed", "lease_lost")
            return {"ok": False, "reason": "lease_lost", "final_state": state0}
        if push_st in ("sent", "dup", "terminal"):
            _push_pending_clear(run_id)
            self._push_terminal_notice(push_st, slot, sess=target)
        else:
            _notify_unpushed_now(run_id, "08:20 定案續做", self._unpushed_targets(saved, push_st), push_st,
                                 resume_note=_RESUME_NOTE_RECHECK, guard=self._lease_guard)
        fs = self._cstate_after_push(target, mode, push_st, [x.get("ticker") for x in saved], st.get("summary"))
        _nk = self._notice_once(f"resume_{'done' if fs == 'done' else 'pending'}", slot)   # 同一進場日每種結果只通知一次
        try:
            if _nk and send_alert(f"🔁 {target} 08:20 定案續做（原狀態：{state0}）：補入帳 {len(saved_new)} 檔"
                                  + (f"、仍有 {len(self._last_unsaved)} 檔入帳失敗" if self._last_unsaved else "")
                                  + f"；依投遞帳本補送 {len(saved)} 檔（已送達的不重送）→ "
                                  + (("定案完成" + (f"；其中 {len(getattr(self, '_last_terminal', None) or [])} 檔沒有確認送達任何收件人，"
                                                    "帳本不會自動重送，請到投遞紀錄確認" if push_st == "terminal" else "")
                                                 # 終局之外的拒收／狀態不明／站主未收到也一併列出（第 7 輪 Codex M9）
                                                 + ("".join(f"；其中 {len(getattr(self, a, None) or [])} 檔{t}" for a, t in (
                                                        ("_last_unknowns", "部分收件人狀態不明"),
                                                        ("_last_rejected", "有站主以外的收件人被拒收"),
                                                        ("_last_owner_miss", "你本人（站主）沒收到"))
                                                        if getattr(self, a, None))))
                                     if fs == "done" else "尚未完成，稍後複查"), "info", private=True,
                                  guard=self._lease_guard) is False:
                self._notice_release(_nk)
        except Exception as e:
            self._notice_release(_nk)
            logger.warning(f"定案續做通知失敗: {e}")
        check_unpushed_signals("08:55 定案續做後")
        self._jobrun_final("ok" if fs == "done" else "failed", f"resume_{state0}",
                           f"saved_new={len(saved_new)} push={push_st} state={fs}")
        return {"ok": fs == "done", "resumed": state0, "saved_new": len(saved_new), "sent": len(saved),
                "push": push_st, "final_state": fs}

    @staticmethod
    def _score_drop_reminders(sess: Dict, all_signals: List[Dict], scanned_ok: set) -> List[Dict]:
        """這個交易時段稍早已推過的訊號，這次重算後「不再符合條件」或「分數下降 ≥5」→ 產生提醒（不撤回）。
        只對這次確實掃描成功的標的判斷（逾時／錯誤不算不符合）；同一檔同一時段只提醒一次。"""
        out = []
        now_by = {x.get("ticker"): x for x in all_signals or []}
        reminded = set(sess.get("reminded") or [])
        for tk, info in (sess.get("tickers") or {}).items():
            if tk in reminded or tk not in scanned_ok:
                continue
            old = info.get("score")
            cur = now_by.get(tk)
            if cur is None:
                out.append({"ticker": tk, "name": info.get("name"), "old": old, "new": None,
                            "why": "這次重算已不符合進場條件"})
            elif old is not None and cur.get("score") is not None and float(old) - float(cur["score"]) >= 5:
                out.append({"ticker": tk, "name": info.get("name"), "old": old, "new": cur.get("score"),
                            "why": f"分數由 {old} 降為 {cur.get('score')}"})
        for r in out:
            reminded.add(r["ticker"])
        sess["reminded"] = sorted(reminded)
        return out

    @staticmethod
    def _signal_expire_days(sig) -> int:
        """這筆正式訊號適用的到期天數：產生時寫進 raw_json 的 expire_days；讀不到者＝舊訊號，用舊規則。"""
        from config import LEGACY_SIGNAL_EXPIRE_DAYS
        try:
            import json as _json
            raw = sig.get("raw_json")
            raw = _json.loads(raw) if isinstance(raw, str) else (raw or {})
            v = int(sig.get("expire_days") or raw.get("expire_days") or 0)
            return v if v > 0 else LEGACY_SIGNAL_EXPIRE_DAYS
        except Exception:
            return LEGACY_SIGNAL_EXPIRE_DAYS

    @staticmethod
    def _entry_bars(bars, sig_close, today=None):
        """S01：找出進場日，回傳 (進場日起的 K 棒, 進場前一根收盤, 順延說明, 不結算原因)。
        · 進場日＝訊號日後第一根有有效開盤價的 K 棒（10/07 規則不變）
        · 訊號日後第一根有成交（最高／最低／收盤有效）卻缺開盤價＝資料缺漏，不是沒開盤：先等來源補齊；
          7 個日曆天內沒補，才順延到下一根有效開盤，並留下說明
        · 整根無效（停牌、無成交）照原規則往後找，不算缺漏
        · 沒有任何有效開盤價：不結算"""
        import execution as _ex
        from risk_manager import _finite
        def _op(b):
            v = _finite(b.get("open"))
            return v if v and v > 0 else None
        if not bars:
            return [], sig_close, None, None
        k = next((i for i, b in enumerate(bars) if _op(b) and _ex.bar_ok(b)), None)
        gap = next((b for b in (bars if k is None else bars[:k]) if _ex.bar_ok(b)), None)
        if gap is not None:
            today = today or datetime.now(timezone(timedelta(hours=8))).date()
            try:
                age = (today - datetime.strptime(str(gap["bar_date"])[:10], "%Y-%m-%d").date()).days
            except ValueError:
                age = 0
            if k is not None and age < TWScanEngine._STALE_PRICE_GRACE_DAYS:
                return [], sig_close, None, f"{gap['bar_date']} 有成交但缺開盤價，等來源補齊"
        if k is None:
            return [], sig_close, None, "沒有任何有效開盤價"
        prev = next((b["close"] for b in reversed(bars[:k]) if _ex.bar_ok(b)), sig_close)
        note = f"{gap['bar_date']} 缺開盤價，進場順延至 {bars[k]['bar_date']}" if gap is not None else None
        return bars[k:], prev, note, None

    _STALE_PRICE_GRACE_DAYS = 7   # 到期後等待「到期日當天或之後」K 棒的寬限（日曆天）

    @staticmethod
    def _signal_ref_date(sig: Dict) -> str:
        """結算用的「訊號日」：此日之後的日 K 才算訊號發出後的行情。

        ★ 2026-11-12 策略檢查：原本直接取 generated_at（UTC）的日期。盤後 16:30 掃描（UTC 08:30，
        同一天）沒問題；但盤前 08:20 掃描的訊號是用『前一交易日收盤』產生、當天開盤即可進場，
        其 generated_at 的日期卻是『當天』——結算因此從『隔天』才開始看，把實際進場的那一整天
        （可能已觸停損或停利）整個跳過，進場價也錯用隔天開盤。
        改為以臺北時間判定：開盤前（< 09:00）產生的訊號，訊號日＝前一日（當天的 K 棒算訊號後）；
        09:00 之後產生者，訊號日＝當天（當天的 K 棒在訊號前已發生，不得當成訊號後行情）。"""
        ga = sig.get("generated_at") or ""
        try:
            dt = datetime.fromisoformat(ga.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            tpe = dt.astimezone(timezone(timedelta(hours=8)))
            if tpe.hour < 9:
                return (tpe.date() - timedelta(days=1)).isoformat()
            return tpe.date().isoformat()
        except Exception:
            return ga[:10]

    def _resolve_pending_signals(self):
        """
        ★ 新增：2026-09-03——稽核程式碼時發現 state_store.update_signal_result()／
        risk_manager.record_signal_loss() 兩個函式都定義了，但整個專案裡從來沒有
        任何地方呼叫過。實際後果：
          1. 網站首頁跟 /api/performance 顯示的「勝率」，因為資料庫裡每一筆訊號的
             status 永遠停在 'active'、result 永遠停在 'pending'，
             get_performance_summary() 算出來的 closed 永遠是 0，勝率永遠顯示 0%——
             不是策略真的沒有任何一筆訊號到價，是這個數字從頭到尾沒有被算過。
          2. risk_manager.check_daily_loss_limit()「今日虧損超過帳戶 6% 就停止產生
             新訊號」這個熔斷保護，因為虧損從沒被記錄過，永遠不會觸發，形同虛設。
        這裡在每次全市場掃描開始前，把資料庫裡還沒平倉的舊訊號抓出來，用該檔股票
        「訊號產生日之後」的日線最高/最低價，判斷有沒有先觸及停損、或先觸及
        停利一/二/三，用第一次發生的那天結算平倉（同一天內停損跟停利都被觸及時，
        保守優先判定停損，跟 backtester.py 既有的回測邏輯一致，避免高估績效）。
        找到就寫回資料庫、算真實損益（含手續費/證交稅，跟回測用同一套 calc_tw_pnl），
        虧損的話計入當日虧損上限，並且推播一則簡短通知給機主，讓機主知道自己追蹤的
        某檔訊號已經到價，不用自己每天盯盤核對。
        """
        from state_store import store
        from data_fetcher import fetch_ohlcv
        from backtester   import simulate_staged_exit

        pending = store.get_pending_signals()
        if not pending:
            return
        resolved = 0
        for sig in pending:
            try:
                ticker = sig.get("ticker")
                direction = sig.get("direction")
                sl, tp1, tp2, tp3 = sig.get("stop_loss"), sig.get("tp1"), sig.get("tp2"), sig.get("tp3")
                if not ticker or not direction or not sl:
                    _alert_unresolvable(sig)      # ★ 2026-12-05 稽核 RISK-02：原本默默跳過，永遠不結算也沒人知道
                    continue
                gen_date = self._signal_ref_date(sig)
                try:
                    data = self._call_with_timeout(self._SCAN_SINGLE_TIMEOUT_SEC, fetch_ohlcv, ticker, "daily")
                except concurrent.futures.TimeoutError:
                    logger.warning(f"_resolve_pending_signals: {ticker} 資料抓取逾時，跳過本次結算")
                    continue
                if not data:
                    continue
                dates = data.get("dates", []); highs = data.get("highs", []); lows = data.get("lows", [])
                opens = data.get("opens") or []; closes = data.get("closes") or []
                # 2026-10-07：訊號收盤後才產生，最早只能隔天開盤進場，進場價用「訊號日後第一根開盤」。
                # 2026-10-09：結算改為忠實模擬推播的操作計畫（TP1/TP2/TP3 各出 1/3、TP1 後停損移至成本），
                # 不再「碰到第一個目標就全部出場」，讓績效代表使用者實際照做的策略（見 backtester.simulate_staged_exit）。
                bars = []; _sig_close = None
                for i, d in enumerate(dates):
                    if not d or d <= gen_date:
                        if d and i < len(closes) and closes[i]:
                            _sig_close = closes[i]      # 訊號日（含）以前最後一根收盤：判定漲跌停鎖死的基準
                        continue
                    bars.append({"bar_date": d, "open": opens[i] if i < len(opens) else None,
                                 "high": highs[i], "low": lows[i],
                                 "close": closes[i] if i < len(closes) else lows[i]})
                # ★ 2026-12-06 W09（站主核准 OD-1205-04 (a)，V14／N01）：最後一根明確標為未定案（盤中暫定價，
                # last_bar_final == 0）時不拿來結算，避免盤中手動掃描以暫定低點／高點提前結案；None（未知）維持現行。
                # 前面已定案的 K 棒照常判斷，只是最後這一根等收盤定案後的下一次掃描再算。
                if bars and dates and data.get("last_bar_final") == 0 and bars[-1]["bar_date"] == dates[-1]:
                    bars = bars[:-1]
                # ★ 2026-11-14（稽核 BUG-1，使用者同意修正）：fetch_ohlcv 是 Yahoo 還原價（auto_adjust），
                # 持有期內一遇除權息，訊號日之後、除息日之前的 K 棒會整段被往下調，但存的停損／停利是
                # 當時的未還原價——直接比會冒出假停損、漏掉停利、損益也錯。比照 shadow._rescale：以
                # 「訊號日 K 現值 ÷ 當時記錄的收盤」為比例，把 K 棒換回訊號當時的價格單位（與 shadow 同口徑）。
                _ref_close = sig.get("current_price") or sig.get("entry_price")
                if _sig_close and _ref_close:
                    _s = _sig_close / _ref_close
                    # ★ 2026-11-29 F2（使用者核准）：原本限 ±40%，分割／大額配股／減資（Yahoo 記為 Stock Splits，
                    # 例：6669 2026-09-02 ×2.98）會被靜默略過、以錯的價格單位結算。比例 s 正好是這段期間的累積
                    # 調整係數，不論原因為何縮放皆正確；只排除明顯垃圾資料（s 不在 0.1～10）。大比例留警告以便稽核。
                    if abs(_s - 1) >= 0.4:
                        logger.warning(f"_resolve_pending_signals: {ticker} 大幅還原比例 {_s:.4f}（疑分割／配股／減資）"
                                       + ("，已縮放" if 0.1 < _s < 10 else "，超出合理範圍視為資料異常、不縮放"))
                    if 0.003 < abs(_s - 1) and 0.1 < _s < 10:
                        bars = [dict(b, **{k: (b[k] / _s if b.get(k) else b.get(k)) for k in ("open", "high", "low", "close")})
                                for b in bars]
                        _sig_close = _ref_close
                        logger.info(f"_resolve_pending_signals: {ticker} 還原價比例 {_s:.4f}（除權息），K 棒已換回訊號當時價格單位")
                # ★ 2026-12-26 S01：先確認進場，才判斷出場。原本找到第一個有開盤價的交易日後，仍把更早的 K 棒一起送進
                # 模擬器（進場前就出場）；完全沒有開盤價時更以計畫價結案。改為只送進場日（含）之後的 K 棒，沒有有效開盤價就不結算。
                bars, _prev_close, _entry_note, _wait = self._entry_bars(bars, _sig_close)
                if _wait:
                    logger.warning(f"_resolve_pending_signals: {ticker} {_wait}，本次不結算")
                    if _wait == "沒有任何有效開盤價":
                        _alert_no_entry_price(sig, gen_date, self._signal_expire_days(sig) + self._STALE_PRICE_GRACE_DAYS)
                    continue
                if _entry_note:
                    logger.warning(f"_resolve_pending_signals: {ticker} {_entry_note}")
                sim_entry = entry = bars[0]["open"] if bars else None
                # ★ 2026-11-27（週報 P1-1）：原本缺股數時以 `or 1` 捏造 1 股結算。改依 schema 解析；
                # 無法可信解析者隔離（不結算、記錄原因），由下次掃描的資金檢查 fail closed 提示人工處理。
                from quantity import resolve_shares as _resolve_shares
                _qr = _resolve_shares(sig)
                if not _qr.trusted or not _qr.shares:
                    logger.error(f"_resolve_pending_signals: {sig.get('id')} {ticker} 數量無法解析（{_qr.status}：{_qr.reason}），隔離不結算")
                    _alert_qty_quarantine(sig, _qr)   # 12/08 #233 審查：隔離列不會自己到期，股數 0 也不會觸發資金檢查告警 → 通知站主一次
                    continue
                shares = _qr.shares
                if not bars or not entry:
                    continue
                # ★ 2026-12-03（使用者核准 STRAT-1203-UNFILLED）：進場當日買不到（鎖漲停）或開盤已越過目標 1／
                # 已穿過停損＝計畫失效，記為「未成交」、不計績效。規則與回測 backtester._bt_fill_valid 相同。
                if sim_entry:
                    _fb = bars[0]
                    from backtester import _bt_fill_valid
                    import execution as _ex0
                    if _fb is not None and tp1 and sl and not _bt_fill_valid(direction, sim_entry, sl, tp1, _fb, _prev_close):
                        if _ex0.entry_blocked_by_limit(direction, _fb, _prev_close):
                            _why = "進場當日一價鎖" + ("漲停，買不到" if direction == "buy" else "跌停，空不到")
                        elif (direction == "buy" and sim_entry >= tp1) or (direction != "buy" and sim_entry <= tp1):
                            _why = f"開盤價 {sim_entry:.2f} 已越過目標 1（{tp1:.2f}），計畫失效"
                        else:
                            _why = f"開盤價 {sim_entry:.2f} 已穿過停損（{sl:.2f}），計畫失效"
                        if store.mark_signal_unfilled(sig["id"], _why, sim_entry, _fb.get("bar_date")):
                            logger.info(f"_resolve_pending_signals: {ticker} 未成交：{_why}")
                            try:
                                store.add_event("result", f"{sig.get('name','')}（{sig.get('code','')}）未成交",
                                                f"{_why}；不計入績效", ticker)
                            except Exception:
                                pass
                        continue
                # ★ 2026-11-12：到期天數以「這筆訊號產生時記錄的」為準（raw_json.expire_days）；沒有紀錄的
                # 舊訊號適用當時的 15 天。規則改為 60 天後，已經發出去的訊號不會被悄悄延長。
                expire_days = self._signal_expire_days(sig)
                # ★ 2026-11-09 Phase B：把到期窗傳入模擬器，到期日之後才觸及的停利/停損不再計入
                # （look-ahead 修正）；仍由下方 aged_out 閘門決定「尚未到期、未出場」者留 pending。
                # prev_close：鎖跌停賣不掉／鎖漲停補不回的日子不成交、出場順延（Q-P0-07，execution v3）
                sim = simulate_staged_exit(bars, entry, sl, tp1, tp2, tp3, direction, shares, gen_date,
                                           expire_days=expire_days, prev_close=_prev_close,
                                           code=ticker)   # 2026-11-14 BUG-5：ETF 證交稅 0.1%（原本未傳 code，一律套 0.3%）
                if not sim:
                    continue
                has_open_leg = any(l["stage"] == "expired" for l in sim["legs"])   # 仍有未出場的 1/3
                try:
                    gen_dt = datetime.strptime(gen_date, "%Y-%m-%d")
                except ValueError:
                    gen_dt = None
                _age_days = (datetime.now(timezone.utc).replace(tzinfo=None) - gen_dt).days if gen_dt else 0
                aged_out = bool(gen_dt) and _age_days >= expire_days
                # 尚有未出場部位且還沒到期：留在 pending，下次掃描有新 K 棒再結算（避免提早以現價結清）
                if has_open_leg and not aged_out:
                    continue
                # ★ 2026-11-12 策略檢查（S-P1-02，正式訊號）：已過到期日，但補上的 expired 腿所用 K 棒
                # 還沒到到期日＝資料在到期前停更（或只是到期日落在假日、下一根尚未入庫）。此時的
                # 「最後收盤」是過期價，不是到期價——先等新 K 棒；超過寬限仍等不到才以最後可得收盤價
                # 結算，並在事件與通知明講「資料停更」（部位不能永久佔住名額，但也不假裝是正常到期）。
                import execution as _ex
                stale_price = False
                _forced = bool(sim.get("legs")) and bool(sim["legs"][-1].get("estimated"))
                _est_locked = _forced and sim["legs"][-1].get("estimated") == "locked"   # 有最新行情但一價鎖死無法成交
                if _est_locked and gen_dt and expire_days:
                    # ★ 2026-12-02（Codex 第 10 輪）：最後一根鎖死的 K 棒若早於到期日，表示到期時已沒有有效行情 → 歸為資料停更
                    try:
                        _last_d = datetime.strptime(str(sim["legs"][-1].get("bar_date") or sim.get("exit_date") or "")[:10], "%Y-%m-%d")
                        if (_last_d - gen_dt).days < expire_days:
                            _est_locked = False
                    except ValueError:
                        _est_locked = False
                if _ex.staged_open_at_end(sim, gen_date, expire_days) or _forced:
                    # ★ 2026-12-02（Codex 第 8 輪）：到期當根仍一價鎖死，模擬器以該根收盤補估算腿——同樣先等下一根可成交的 K 棒
                    if _age_days < expire_days + self._STALE_PRICE_GRACE_DAYS:
                        logger.info(f"_resolve_pending_signals: {ticker} 已到期但"
                                    + ("最後一根 K 棒一價鎖死無法成交" if _est_locked else "尚無到期日之後的 K 棒")
                                    + "，暫不結算（等待可成交的 K 棒）")
                        continue
                    stale_price = "locked" if _est_locked else "stale"
                result, close_price, pnl, pnl_pct = sim["result"], sim["exit_price"], sim["pnl"], sim["pnl_pct"]
                _closed_at = datetime.now(timezone.utc).isoformat()   # F-03：signals 表與每日虧損紀錄共用同一個結案時間
                if not store.update_signal_result(sig["id"], result, close_price, pnl, pnl_pct, exit_date=sim.get("exit_date"),
                                                  exit_estimated=stale_price, closed_at=_closed_at):
                    # 另一個實例已先結案（或寫入失敗）：不重複記虧損、不發事件與通知（Codex 第 5 輪）
                    logger.info(f"_resolve_pending_signals: {ticker} 已由其他實例結案或寫入失敗，略過通知")
                    continue
                if pnl < 0:
                    from risk_manager import record_signal_loss
                    record_signal_loss(pnl, closed_at=_closed_at)
                resolved += 1
                # 目標之後的停損段＝保本／移動停損，不寫成「停損」；觸發價與成交價分開寫（使用者 12/02、Codex 第 3 輪）
                _legs_zh = _ex.leg_labels(sim["legs"], entry=entry, sl=sl, tp1=sig.get("tp1"))
                if _entry_note:
                    _legs_zh += f"（{_entry_note}）"
                if result == "sl" and pnl > 0:
                    _legs_zh += "（費後淨獲利）"            # 例如一價鎖死、隔日以高於進場價成交
                if stale_price == "locked":
                    _legs_zh += "（一價鎖死無法成交：寬限期滿，以最後收盤價估算結算）"
                elif stale_price:
                    _legs_zh += "（資料停更：以最後可得收盤價結算，非到期日價格）"
                try:
                    store.add_event("result", f"{sig.get('name','')}（{sig.get('code','')}）{_legs_zh}",
                                    f"均價 {close_price:.2f}｜分批損益合計 {pnl:+,.0f} 元（{pnl_pct:+.1f}%）", ticker)
                except Exception:
                    pass
                try:
                    from telegram_bot import send_alert
                    _icon = "🔴" if pnl < 0 else ("🎯" if result == "tp3" else "✅")   # 圖示依實際損益，不依出場代碼
                    send_alert(
                        f"{sig.get('name','')}（{sig.get('code','')}）{_icon} 分批出場：{_legs_zh}\n"
                        f"均價 {close_price:.2f}｜損益合計 {pnl:+,.0f} 元（{pnl_pct:+.1f}%）",
                        "warning" if pnl < 0 else "info",
                    )
                except Exception as e:
                    logger.warning(f"_resolve_pending_signals 通知失敗 {sig.get('id')}: {e}")
            except Exception as e:
                logger.warning(f"_resolve_pending_signals {sig.get('id')}: {e}")
        if resolved:
            logger.info(f"平倉結算：{resolved} 筆訊號已達停損/停利")

    # ★ 2026-11-29 資料源備援總檢查 A2：安全網抓不到現價時原本只記 log，站主不知道盤中停損停利監看「失明」。
    # 每分鐘檢查一次：連續 10 次一檔都抓不到、或某幾檔連續 15 次抓不到，當天各告警一次（跨實例去重）。
    _BLIND_ALL_N = 10
    _BLIND_TICKER_N = 15

    def _persist_final_signals(self, final_signals):
        """寫入資料庫並記錄網頁通知；回傳成功入帳的訊號（只有這些才推播）。"""
        from state_store import store
        # ★ 2026-11-29 資料源備援 B2：寫入資料庫失敗的訊號不推播。原本 save_signal 的回傳值被忽略，
        # 磁碟滿或資料庫唯讀時會「推播了、資料庫卻沒有」，下一輪風控少算持倉與資金、盤中安全網也不監看它。
        _unsaved, _dups = [], []
        self._persist_aborted = False
        for sig in list(final_signals):
            if self._lease_lost():
                # 失去執行權：其餘不寫（不算入帳失敗；接手的那台或備援依定案狀態續做）
                self._persist_aborted = True
                _rest = final_signals[final_signals.index(sig):]
                final_signals = [x for x in final_signals if x not in _rest]
                logger.error(f"入帳途中失去執行權，其餘 {len(_rest)} 筆不寫入")
                break
            if not store.save_signal(sig):
                # ★ 2026-12-06 F-05：被業務唯一鍵擋下＝另一台已寫入同一進場日同檔同方向 → 本機不入帳、不推播（不算故障）
                if store.signal_session_taken(sig) is True:
                    _dups.append(sig)
                else:
                    _unsaved.append(sig)
                continue
            # 網頁通知中心：與 TG 推播同步記錄（即使 TG 推播失敗/被去重擋掉，網頁也看得到）
            try:
                store.add_event(
                    "signal",
                    f"{sig.get('name','')}（{sig.get('code','')}）{'做多' if sig.get('direction')=='buy' else '做空'}訊號 {sig.get('score')} 分{'（超過持倉上限的例外通知）' if sig.get('over_cap_exception') else ''}",
                    f"進場 {sig.get('entry_price')}｜停損 {sig.get('stop_loss')}{('（%s%%）' % sig.get('sl_pct')) if sig.get('sl_pct') is not None else ''}｜TP1 {sig.get('tp1')}｜追高風險 {({'low':'低','mid':'中','high':'高'}).get(sig.get('chase_level'), '—')}",
                    sig.get("ticker", ""),
                )
            except Exception as e:
                logger.warning(f"寫入網頁通知事件失敗（不影響訊號）: {e}")
        self._last_unsaved = list(_unsaved)              # NEW-04：08:20 定案據此記「入帳失敗」狀態，備援續做
        self._last_dups = list(_dups)
        if _dups:
            final_signals = [x for x in final_signals if x not in _dups]
            self.signals_today = [x for x in (self.signals_today or []) if x not in _dups]
            _dn = "、".join(f"{x.get('name','')}（{x.get('code','')}）" for x in _dups[:10])
            logger.error(f"{len(_dups)} 筆訊號已由另一個實例入帳（同一進場日同檔同方向），本機不重複入帳、不推播：{_dn}")
            try:
                from telegram_bot import send_alert
                send_alert(f"⚠️ {len(_dups)} 筆新訊號已由另一個實例入帳，本機不重複入帳、不推播（部署交接期間兩台同時執行）：{_dn}",
                           "warning", private=True)
            except Exception as e:
                logger.warning(f"重複入帳告警推播失敗: {e}")
        if _unsaved:
            final_signals = [x for x in final_signals if x not in _unsaved]
            self.signals_today = [x for x in (self.signals_today or []) if x not in _unsaved]   # 網頁「今日訊號」也不顯示沒入帳的
            _names = "、".join(f"{x.get('name','')}（{x.get('code','')}）" for x in _unsaved[:10])
            logger.error(f"{len(_unsaved)} 筆訊號寫入資料庫失敗，已暫停推播：{_names}")
            try:
                from telegram_bot import send_alert
                send_alert(f"🛑 {len(_unsaved)} 筆新訊號未能寫入資料庫，已暫停推播（避免風控漏算持倉）：{_names}\n"
                           f"請檢查資料庫狀態（磁碟、連線）；恢復後下次掃描會重新評估。", "error",
                           private=True)            # 系統告警只給站主（Codex R3#3）
            except Exception as e:
                logger.warning(f"寫入失敗告警推播失敗: {e}")
        return final_signals

    def _intraday_blind_track(self, today, tickers, prices):
        try:
            from state_store import store
            st = getattr(self, "_blind", None)
            if not st or st.get("date") != today:
                st = self._blind = {"date": today, "all": 0, "per": {}}
            if not prices:
                st["all"] += 1
            else:
                st["all"] = 0
            for t in tickers:
                st["per"][t] = 0 if t in prices else st["per"].get(t, 0) + 1
            msgs = []
            if st["all"] >= self._BLIND_ALL_N:
                msgs.append(("all", f"🙈 盤中停損停利安全網已連續 {st['all']} 分鐘抓不到任何即時報價"
                                    f"（MIS 與富果備援皆失敗），目前 {len(tickers)} 檔未平倉部位無法即時監看，請留意手動盯盤。"))
            stuck = sorted(t for t, n in st["per"].items() if n >= self._BLIND_TICKER_N)
            if stuck and st["all"] < self._BLIND_ALL_N:
                msgs.append(("some:" + ",".join(stuck), f"🙈 盤中安全網：{len(stuck)} 檔連續 {self._BLIND_TICKER_N} 分鐘以上抓不到即時報價，"
                                                       f"這些部位目前無法即時監看：{', '.join(stuck[:20])}"))
            for key, msg in msgs:
                if store.claim_notice(f"alert:intraday_blind:{today}:{key}", 86400):
                    from telegram_bot import send_alert
                    send_alert(msg, "warning")
        except Exception as e:
            logger.warning(f"_intraday_blind_track: {e}")

    def check_intraday_price_alerts(self):
        """
        ★ 新增：2026-09-16——盤中安全網，見 __init__ 裡的說明。設計成排程呼叫
        （09:00-13:30 盤中；★ 2026-09-19 起改為每30分鐘一次，見 app.py
        setup_scheduler() 說明），只做「現價 vs 已記錄的 SL/TP」比對跟即時
        Telegram 警示，完全不寫資料庫、不呼叫 update_signal_result()——真正的
        結算（含損益計算、寫回 status=closed）仍然只在 _resolve_pending_signals()
        裡、用隔天的日K高低點做，兩者不會互相干擾或重複計入績效。

        ★ 為什麼「盤中掃描」不是「盤中重新找新訊號」：這個波段策略的訊號（指標、
        進出場價位）都是用「已經走完收盤的日K」算出來的。盤中的日K還沒收盤，
        當下看到的高低點、均線、乖離都還會隨盤中價格持續變動——用這種還沒定案的
        殘缺K棒去跑訊號邏輯，同一檔股票很可能上午算出買進訊號、下午行情一動又
        不符合條件，一天內訊號自己打自己臉（來回洗），這比「盤中沒有新訊號」更
        傷。所以目前的作法是：現有已追蹤部位的即時狀態做到隨時可見（本函式），
        但「找新的進場訊號」仍然只在收盤後用當天定案的日K跑一次
        （job_daily_scan，16:30 CST）。要盤中也能找新訊號，需要先設計一套專門
        給「未收盤K棒」用的訊號邏輯，不能直接沿用現有日K邏輯。
        """
        from state_store import store
        import realtime
        today = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d")
        if self._intraday_alerted.get("date") != today:
            self._intraday_alerted = {"date": today, "ids": set()}
        pending = store.get_pending_signals()
        if not pending:
            logger.info("check_intraday_price_alerts: 目前無未平倉訊號，跳過本次盤中檢查")
            return
        tickers = list({s["ticker"] for s in pending if s.get("ticker")})
        # 2026-10-07：現價只用官方即時（MIS，備援富果）且資料日期必須是今天；抓不到/過期就不判斷（fail closed），
        # 不再退回 Yahoo（延遲且是還原價，拿來比停損會誤報或漏報）。
        try:
            pairs = [(t, "OTC" if t.upper().endswith(".TWO") else None) for t in tickers]
            fp = realtime.fresh_prices(pairs)
            by_code = fp["prices"]
            prices = {t: by_code[t.split(".")[0].upper()] for t in tickers if t.split(".")[0].upper() in by_code}
            if fp["reasons"]:
                logger.info(f"check_intraday_price_alerts: 未納入比對 {fp['reasons']}")
            _bk_src = fp.get("sources") or {}     # 2026-12-17：用了快照備援價的代號（警示訊息註明來源）
            if _bk_src:
                logger.info(f"check_intraday_price_alerts: {len(_bk_src)} 檔改用盤中快照備援價 {_bk_src}")
        except Exception as e:
            logger.warning(f"check_intraday_price_alerts: 批次抓現價失敗: {e}")
            self._intraday_blind_track(today, tickers, {})
            return
        self._intraday_blind_track(today, tickers, prices)
        # ★ 新增：2026-09-18——使用者反映「盤中資訊根本沒有跳出來」。稽核發現這個
        # 函式原本「沒異常就完全沉默」：抓不到現價、現價字典整包是空的、或現價
        # 抓到了但沒有任何一檔真的觸及SL/TP，三種情況在log裡完全一樣（什麼都不
        # 印），事後沒辦法分辨「今天盤中真的很平靜」還是「這個安全網其實根本沒
        # 在運作」。這裡不管有沒有觸發警示，都先記清楚「要查幾檔、實際查到幾檔」，
        # 之後才好判斷問題出在資料源還是真的沒事發生。
        logger.info(f"check_intraday_price_alerts: 追蹤 {len(tickers)} 檔，成功取得現價 {len(prices)} 檔")
        if not prices:
            logger.warning(
                "check_intraday_price_alerts: fetch_batch_current_prices 回傳空結果，"
                "本次無法比對現價（可能是資料源逾時/被擋，不代表盤中真的沒有變化）"
            )
            return
        missing = [t for t in tickers if t not in prices]
        if missing:
            logger.warning(f"check_intraday_price_alerts: 以下 {len(missing)} 檔沒有抓到現價，本次未納入比對: {missing}")
        alerted = 0
        for sig in pending:
            sig_id = sig.get("id")
            ticker = sig.get("ticker")
            if not sig_id or sig_id in self._intraday_alerted["ids"] or ticker not in prices:
                continue
            price = prices[ticker]
            direction = sig.get("direction")
            sl, tp1 = sig.get("stop_loss"), sig.get("tp1")
            _bs = _bk_src.get(str(ticker).split(".")[0].upper())
            _src_note = (f"\n（價格來源：{ {'cnyes': '鉅亨網', 'yahoo': 'Yahoo 股市', 'fugle': '富果'}.get(_bs['src'], _bs['src']) }備援，"
                         f"成交時間 {_bs['time']}；證交所即時報價暫時抓不到）") if _bs else ""
            hit_sl = sl and ((direction == "buy" and price <= sl) or (direction == "sell" and price >= sl))
            hit_tp1 = tp1 and ((direction == "buy" and price >= tp1) or (direction == "sell" and price <= tp1))
            if not (hit_sl or hit_tp1):
                continue
            self._intraday_alerted["ids"].add(sig_id)
            try:  # 跨實例／重啟去重：同一訊號同一種到價警示，一天只發一次
                from state_store import store as _st
                if not _st.claim_notice(f"intra:{sig_id}:{'sl' if hit_sl else 'tp'}:{today}", 86400):
                    continue
            except Exception:
                pass
            alerted += 1
            try:
                from telegram_bot import send_alert
                if hit_sl:
                    send_alert(
                        f"🔴 盤中警示：{sig.get('name','')}（{sig.get('code','')}）現價 {price:.2f} 已觸及停損 {sl:.2f}\n"
                        f"若尚未在券商端設定停損單，請儘速確認部位" + _src_note, "warning")
                else:
                    send_alert(
                        f"✅ 盤中警示：{sig.get('name','')}（{sig.get('code','')}）現價 {price:.2f} 已觸及 TP1 {tp1:.2f}\n"
                        f"可考慮依原計畫分批出場" + _src_note, "info")
            except Exception as e:
                logger.warning(f"check_intraday_price_alerts 通知失敗 {sig_id}: {e}")
        if alerted:
            logger.info(f"check_intraday_price_alerts: 本次盤中檢查發出 {alerted} 則警示")

        # ★ 新增：2026-09-18——見上方說明，使用者反映盤中除了早上「請留意止損位」
        # 這句制式提醒外，整天完全看不到任何實際數字，只有真的觸及SL/TP才會
        # 收到訊息。原本固定只在中午12:00送一次現況總覽。
        # ★ 調整：2026-09-19——使用者反映「隨時盤中都要有掃描」，中午一次頻率不夠。
        # 現在檢查頻率已提高到每30分鐘一次（見本函式開頭說明），但現況總覽若
        # 也跟著每30分鐘推播（一天10次）容易變成疲勞轟炸；改成整點才送
        # （9:00/10:00/11:00/12:00/13:00）另外收盤前的13:30固定也送一次，
        # 一天共6次，30分鐘的檢查頻率仍然照跑、只是不是每次都額外推播總覽——
        # SL/TP真的被觸及的警示（上面那段）則不受此限制，任何一次30分鐘檢查
        # 發現到價都會立刻推播。
        now_tw = datetime.now(timezone.utc) + timedelta(hours=8)
        if now_tw.minute == 0 or (now_tw.hour == 13 and now_tw.minute == 30):
            try:
                from telegram_bot import send_intraday_digest
                send_intraday_digest(pending, prices)
            except Exception as e:
                logger.warning(f"check_intraday_price_alerts: 盤中現況總覽推播失敗: {e}")

    _SCAN_SINGLE_TIMEOUT_SEC = 25
    _pre_lock = threading.Lock()
    _pre = {"skipped": 0, "passed": 0, "audited": 0, "mismatch": 0, "recon_checked": 0, "recon_fixed": 0, "recon_samples": [],
            "stale_skipped": 0, "stale_samples": []}
    _exp_bar_date = None        # 本次掃描應有的最新日 K 日期（每次掃描開始時設定）；None＝尚未設定（單元測試等直接呼叫的情形）
    _STALE_UNKNOWN = "__unknown__"   # 無法判定應有日期：一律視為過期（fail-closed）

    @classmethod
    def _expected_bar_date(cls):
        """這次掃描「應該已經有」的最新日 K 日期：交易日收盤後＝今天；盤前、假日＝上一個交易日。
        無法判定時回傳 _STALE_UNKNOWN，使所有標的都被視為過期、不產生訊號（fail-closed）。"""
        try:
            import freshness
            return freshness.expected_date("13:35")
        except Exception as e:
            logger.error(f"無法判定應有的最新日 K 日期，本次掃描不產生任何訊號（fail-closed）: {e}", exc_info=True)
            return cls._STALE_UNKNOWN

    @staticmethod
    def _bar_is_stale(daily, expected) -> bool:
        """★ 2026-11-13（外部審查：stale bar 必須 fail-closed）最後一根日 K 是否早於應有日期。
        行情來源延遲、或官方日 K 沒補上時，最後一根會停在前一個交易日；用它算出來的訊號，進場價與停損
        都是舊的。expected 為 None（未設定）時不判斷；為 _STALE_UNKNOWN 或資料沒有日期時一律視為過期。"""
        if expected is None:
            return False
        dates = (daily or {}).get("dates") or []
        last = str(dates[-1])[:10] if dates else ""
        if expected == TWScanEngine._STALE_UNKNOWN or not last:
            return True
        return last < expected
    _ctrl = []
    _PRE_AUDIT_RATE = 0.05   # 被日線預判跳過的股票，隨機抽 5% 仍跑完整流程自我驗證
    _MARKET_OVERVIEW_TIMEOUT_SEC = 45

    @staticmethod
    def _call_with_timeout(timeout_sec, fn, *args, **kwargs):
        """
        ★ 新增：2026-09-03——這次修正上線後實測手動觸發一次全市場掃描，跑到約
        批次 15/18 附近，Render 服務整個凍結超過 30 分鐘，連 /health 都打不通，
        等於「單一次資料抓取卡住」直接讓整個網站掛掉。因為 gunicorn 只有 1 個
        worker，data_fetcher.py 裡好幾個 yfinance 呼叫完全沒有設定任何逾時
        （yf.Ticker(...).history(...) 沒有 timeout 參數），一旦某次請求連線
        建立了但對方遲遲不回應（不是連線被拒絕、不是逾時例外——是真的卡住不動、
        不拋錯、log 也完全靜默），Python 會無限期等待，連帶整個 process 都被
        卡死。這裡提供一個共用的逾時包裝：把呼叫丟到獨立執行緒跑，最多等
        timeout_sec 秒，逾時就直接放棄、拋出 TimeoutError 讓呼叫端可以繼續
        下一步，不等底層卡住的執行緒真的結束（它是背景執行緒，不會阻止
        process 退出，最壞情況只是背景多一條卡住的執行緒，總比整個網站掛掉好）。
        """
        executor = concurrent.futures.ThreadPoolExecutor(max_workers=1)
        try:
            future = executor.submit(fn, *args, **kwargs)
            try:
                return future.result(timeout=timeout_sec)
            except concurrent.futures.TimeoutError:
                _track_orphan(future)
                raise
        finally:
            executor.shutdown(wait=False)

    # ★ 2026-12-01：逾時的那幾檔，掃描結束時再等一下它們「晚到的結果」（同一次執行，不重跑、沒有重複副作用）。
    # 12/01 18:30 掃描 3 檔逾時，日誌顯示都在 25 秒上限後 3～12 秒內算完，結果卻被丟掉。
    _LATE_GRACE_SEC = 45

    def _scan_single_with_timeout(self, ticker, market_overview, fetch_tf, fetch_inst, gen_signal, get_info) -> Optional[Dict]:
        executor = concurrent.futures.ThreadPoolExecutor(max_workers=1)
        try:
            future = executor.submit(self._scan_single, ticker, market_overview, fetch_tf, fetch_inst, gen_signal, get_info)
            try:
                return future.result(timeout=self._SCAN_SINGLE_TIMEOUT_SEC)
            except concurrent.futures.TimeoutError:
                _track_orphan(future)
                late = getattr(self, "_late_futs", None)
                if late is not None:
                    late[ticker] = future
                raise
        finally:
            executor.shutdown(wait=False)

    def _collect_late_results(self, deadline_sec: Optional[float] = None) -> Dict[str, Optional[Dict]]:
        """回收逾時標的的晚到結果：在總共 deadline_sec 秒內等它們完成。回傳 {ticker: 訊號或 None}（只含成功完成的）。"""
        late = getattr(self, "_late_futs", None) or {}
        end = time.time() + (self._LATE_GRACE_SEC if deadline_sec is None else deadline_sec)
        out = {}
        for tk, fut in list(late.items()):
            try:
                out[tk] = fut.result(timeout=max(0.0, end - time.time()))
            except Exception:
                continue
        return out

    def _reconcile_last_bar(self, ticker, stock_info, daily):
        """最新一根日K的收盤價，和證交所／櫃買中心官方收盤資料（股票池來源）逐檔核對。
        只在「兩邊是同一個交易日」時比對；差異超過 0.3% 以官方收盤價為準（進出場價位以官方為準），
        並記錄筆數與樣本。成交量不覆寫：Yahoo 的量與官方有系統性差異，但歷史均量也是同一來源，
        只換最後一根會讓量比失真，差異改在「資料稽核」頁揭露。"""
        try:
            qd = stock_info.get("quote_date")
            oc = stock_info.get("close")
            dates = daily.get("dates") or []
            if not (qd and oc and dates and dates[-1] == qd):
                return daily
            with self._pre_lock:
                self._pre["recon_checked"] += 1
            cur = daily["closes"][-1]
            if oc > 0 and abs(cur - oc) / oc > 0.003:
                d2 = dict(daily)
                d2["closes"] = list(daily["closes"]); d2["closes"][-1] = oc
                d2["current_price"] = oc
                prev = d2["closes"][-2] if len(d2["closes"]) > 1 else oc
                d2["change_pct"] = round((oc - prev) / prev * 100, 2) if prev else 0
                with self._pre_lock:
                    self._pre["recon_fixed"] += 1
                    if len(self._pre["recon_samples"]) < 8:
                        self._pre["recon_samples"].append({"ticker": ticker, "yahoo": cur, "official": oc, "date": qd})
                logger.warning(f"[RECON] {ticker} {qd} Yahoo收盤 {cur} ≠ 官方 {oc}，改用官方")
                return d2
        except Exception as e:
            logger.warning(f"_reconcile_last_bar {ticker}: {e}")
        return daily

    def _scan_single(self, ticker, market_overview, fetch_tf, fetch_inst, gen_signal, get_info) -> Optional[Dict]:
        stock_info = get_info(ticker)
        if not stock_info: return None
        # ★ 掃描加速（無損，且持續自我驗證）：先只抓日線做預判。週線只會「扣分或確認」、
        # 小時線最多只「加 10 分」，所以日線單獨算出 direction=none，最終一定是 none；
        # 日線分數 +10 仍低於門檻，也一定過不了。符合這兩種的股票不再重複抓週線／小時線。
        # 為了不讓這個推論只靠「我說它無損」，每次掃描都對被跳過的股票隨機抽 5% 仍跑完整流程，
        # 若抽驗到任何一檔其實會成為訊號，記為 mismatch 並在日誌與網頁「資料稽核」頁顯示。
        from data_fetcher import fetch_ohlcv
        from signal_engine import check_multi_timeframe_tw
        import random
        daily = fetch_ohlcv(ticker, "daily")
        if not daily: return None
        if self._bar_is_stale(daily, self._exp_bar_date):
            # 最後一根日 K 不是應有的那一天：不產生訊號、也不進影子追蹤（舊價位算出來的假想單同樣不可信）
            with self._pre_lock:
                self._pre["stale_skipped"] += 1
                if len(self._pre["stale_samples"]) < 8:
                    self._pre["stale_samples"].append({"ticker": ticker, "last_bar": ((daily.get("dates") or [None])[-1]),
                                                       "expected": self._exp_bar_date})
            return None
        # ★ 2026-11-14（稽核 BUG-7，使用者同意修正）：盤中（台北 09:00–13:35）手動「立即掃描」時，Yahoo 可能已帶入
        # 今天尚未收盤的殘缺日 K（日期晚於應有日期）。用它算出的訊號基於未定案價格——一律略過（fail-closed）。
        _dts = daily.get("dates") or []
        if (self._exp_bar_date and self._exp_bar_date != self._STALE_UNKNOWN and _dts
                and str(_dts[-1])[:10] > self._exp_bar_date):
            with self._pre_lock:
                self._pre["unfinal_skipped"] = self._pre.get("unfinal_skipped", 0) + 1
            return None
        daily = self._reconcile_last_bar(ticker, stock_info, daily)
        pre = check_multi_timeframe_tw({"daily": daily})
        try:
            import shadow as _shd
            _shd.tally(stock_info, daily)
        except Exception:
            pass
        if pre.get("direction") == "none" or pre.get("score", 0) + 10 < THRESH["min_score"]:
            with self._pre_lock:
                self._pre["skipped"] += 1
            try:
                import shadow
                shadow.maybe_control(ticker, stock_info, daily, pre, market_overview, self._ctrl, self._pre_lock)
            except Exception:
                pass
            if random.random() < self._PRE_AUDIT_RATE:
                full_tf = fetch_tf(ticker)
                if full_tf:
                    full_tf["daily"] = daily
                    code_ = stock_info.get("code", ticker.replace(".TW","").replace(".TWO",""))
                    sig_ = gen_signal(ticker, stock_info, full_tf, market_overview, fetch_inst(code_))
                    with self._pre_lock:
                        self._pre["audited"] += 1
                        if sig_:
                            self._pre["mismatch"] += 1
                            logger.error(f"[PREFILTER-AUDIT] {ticker} 被日線預判跳過，但完整流程會產生訊號！")
            return None
        with self._pre_lock:
            self._pre["passed"] += 1
        tf_data = fetch_tf(ticker)
        if not tf_data: return None
        tf_data["daily"] = daily
        code = stock_info.get("code", ticker.replace(".TW","").replace(".TWO",""))
        inst_data = fetch_inst(code)
        # ★ 2026-11-11 策略引擎 2b-2：standalone 策略 shadow 平行記錄（純研究）。只在通過預篩的
        # 股票上跑、重用已抓好的 tf_data（零額外抓取）。整段全包 try/except——任何策略錯誤只記
        # debug、絕不中斷真實掃描；STRATEGY_SHADOW=0 可即時關閉。不碰 gen_signal 決策/風控/推播。
        import os
        if os.environ.get("STRATEGY_SHADOW", "1") != "0":
            try:
                from strategies.runner import run_and_record
                _bd = (daily.get("dates") or [None])[-1]
                if _bd:
                    run_and_record(_bd[:10], ticker, stock_info, tf_data, market_overview, inst_data)
            except Exception as e:
                logger.debug(f"策略 shadow 記錄 {ticker}（不影響掃描）: {e}")
        return gen_signal(ticker, stock_info, tf_data, market_overview, inst_data)

    def _check_market_status(self, market_overview: Dict):
        # ★ 修正：2026-08-30——market_status/twii_chg 缺資料時原本直接安靜當成
        #   "normal"/0%，跟「大盤真的正常」沒有任何區別，會讓下面「大盤重挫只
        #   掃空單」「大盤偏弱提高門檻」這兩層保護在資料層失敗時悄悄失效。
        if "market_status" not in market_overview:
            logger.warning("_check_market_status: market_overview 缺少 market_status，當作 normal 處理")
        status   = market_overview.get("market_status","normal")
        twii_chg = market_overview.get("index",{}).get("twii",{}).get("chg",0)
        # 每次掃描先重置回基準值，才不會跨天永久疊加（見上方模組層級註解）
        THRESH["min_score"] = _BASE_MIN_SCORE
        if status == "stop":
            # ★ 2026-11-12：原訊息寫「本次只掃空單」，但 can_trade=False 實際上多空皆停（放空從未在
            # 重挫日發出過）。訊息改為與實際行為一致；是否開放重挫日放空屬策略決策，另行評估。
            logger.warning(f"大盤重挫 {twii_chg:.1f}%，本次暫停所有新訊號（多空皆停），影子追蹤照常記錄")
        elif status == "data_error":
            # ★ 修正：2026-09-26（稽核 finding #2）——大盤指數資料抓不到時的新狀態，
            # 見 data_fetcher.fetch_market_index() 的說明。can_trade 已經在
            # fetch_market_overview() 被設成 False，signal_engine.generate_signal_tw()
            # 會直接因此擋掉所有新訊號（見該函式 can_trade 檢查），這裡只需要留下
            # 明確的 log，方便事後排查「今天為什麼完全沒訊號」時一眼看出是資料問題
            # 而不是策略本身沒找到機會。
            _why = market_overview.get("data_error_reason") or "twii.source=='error'"
            logger.warning(f"大盤資料異常（{_why}），本次暫停所有新倉")
            if _why == "vix_unavailable":
                try:
                    from state_store import store as _st
                    if _st.claim_notice("alert:vix_unavailable", 3 * 3600):
                        from telegram_bot import send_alert
                        send_alert("VIX 無法取得最新收盤（Yahoo、CBOE 官方皆失敗），依風控設定本次暫停新單；"
                                   "既有部位照常追蹤。", level="warning")
                except Exception as _e:
                    logger.warning(f"VIX 告警送出失敗：{_e}")
        elif status == "caution":
            logger.warning(f"大盤偏弱 {twii_chg:.1f}%，提高門檻")
        # ★ 2026-12-03（STRAT-1203-REGIMEGAP）：大盤中期趨勢資料不全時新的做多會被擋（signal_engine）；
        # 告訴站主（Telegram 只給站主，3 小時最多一次），以免誤以為策略沒找到機會。
        try:
            from config import LONG_BLOCK_WHEN_REGIME_MISSING as _blk
        except Exception:
            _blk = False
        if _blk and status not in ("stop", "data_error") and not (market_overview.get("regime") or {}).get("available"):
            logger.warning("大盤中期趨勢資料不全，本次不發新的做多（fail-closed）")
            try:
                from state_store import store as _st
                if _st.claim_notice("alert:regime_missing", 3 * 3600):
                    from telegram_bot import send_alert
                    send_alert("大盤中期趨勢資料（加權指數 20／60 日均線）這次取不到，依使用者 12/03 核准的規則，"
                               "本次不發新的做多訊號；既有部位照常追蹤。資料恢復後下次掃描自動恢復。", level="warning")
            except Exception as _e:
                logger.warning(f"大盤趨勢缺資料告警送出失敗：{_e}")
        # ★ 新增：2026-09-16——B1財報密集期保護（見 config.py is_earnings_season()
        # 註解）。跟大盤 caution 的門檻提升「取較大值、不相加」——過去
        # THRESH["min_score"] += 5 曾經造成永久疊加的重大bug（見上方模組層級
        # 註解），這裡刻意沿用同一個教訓：即使大盤 caution 跟財報密集期同時
        # 成立，也只提高一次門檻，不會讓兩個原因疊加出一個更誇張的門檻。
        bump = 5 if status == "caution" else 0
        earnings = is_earnings_season()
        if earnings["in_season"]:
            logger.warning(f"財報密集申報期（最近一個法定截止日 {earnings['deadline']}，"
                            f"剩 {earnings['days_left']} 天），提高門檻並於訊號中提示")
            bump = max(bump, 5)
        if bump:
            THRESH["min_score"] = min(75, _BASE_MIN_SCORE + bump)

    @staticmethod
    def _short_availability(sig: Dict, margin_short_map: Dict) -> str:
        """放空券源判定（Q-P0-07）：回傳 ok／not_marginable／no_quota／unknown。
        只在「該市場的融券資料這次有成功取得」時才判定；沒取到回 unknown，不因缺資料誤擋。"""
        sources = {v.get("source") for v in (margin_short_map or {}).values()}
        # 2026-12-03 DATA-1203-SCANFRESH：上市可能來自證交所網站版（twse_web，當天公布）或 OpenAPI
        src = {"tpex_openapi"} if str(sig.get("ticker", "")).upper().endswith(".TWO") else {"twse_openapi", "twse_web"}
        if not (src & sources):
            return "unknown"
        ms = margin_short_map.get(sig.get("code", ""))
        if ms is None:
            return "not_marginable"
        try:
            if float(ms.get("short_utilization_pct") or 0) >= 100:
                return "no_quota"
        except Exception:
            pass
        return "ok"

    @staticmethod
    def _rank_key(sig: Dict):
        """★ 2026-12-31 B1（站主核准 OWNER-1231-QUANT7）：排序鍵＝分數扣追高（高的在前），同分再依代號（小的在前）。
        原本同分時誰先掃完誰在前，同一批資料重跑可能留下不同的股票。分數與其他規則不變；
        代號順序與 consensus.decide 的最後次序鍵相同。"""
        return -(sig["score"] - sig.get("chase_pen", 0)), str(sig.get("ticker") or "")

    def _filter_and_rank(self, signals: List[Dict], market_overview: Dict, active_tickers: Optional[set] = None,
                          active_positions: Optional[List[Dict]] = None) -> List[Dict]:
        # 分數在本函式會再被籌碼／獲利品質／基本面調整；重新過濾時做多須用正式發訊門檻（75），
        # 不是影子觀察下限（65）——見 signal_engine.min_score_for。
        from signal_engine import min_score_for as _min_score_for
        # ★ 新增：2026-09-18——使用者反映訊號連續好幾天是0個，稽核 09-17 的
        # log 發現「發現：193 → 篩選後：0」，但這個函式原本除了「相關性群組
        # 排除」跟「重複標的排除」各自的log，沒有印出每個階段各自的存活數量，
        # 事後很難判斷是哪一關把候選清空的。這裡在函式開頭跟每個階段後都印一次
        # 數量，之後同樣情況發生時，從log就能直接看出是哪一關的問題。
        logger.info(f"_filter_and_rank: 輸入 {len(signals)} 檔候選")
        if not signals: return []
        self._sel_begin(signals)
        if active_tickers:
            before = len(signals)
            signals = [s for s in signals if s.get("ticker") not in active_tickers]
            self._sel_mark(signals, "active_dup")
            removed = before - len(signals)
            if removed:
                logger.info(f"_filter_and_rank: 排除 {removed} 檔已有未平倉訊號的重複標的（見上方新增說明），剩 {len(signals)} 檔")
        # ★ 修正：2026-09-26（稽核 finding #7，文件化澄清，邏輯不變）——這裡寫的是
        # 「大盤重挫時只留做空訊號」，但 config.py 的 ENABLE_SHORT_SIGNALS 目前是
        # False，signal_engine.check_multi_timeframe_tw() 在這個開關關閉時，一開始
        # 就不會產生 direction=="sell" 的訊號（見該檔案該函式），所以這一行實際
        # 的效果是「大盤重挫時清空所有訊號」，不是字面上看起來的「只做空」。這是
        # 目前正確、預期中的保守行為（大盤重挫时暫停一切新倉），保留這行是為了
        # ENABLE_SHORT_SIGNALS 未來重新開啟時，這裡不用再改一次就能自動變回
        # 「只留空單」的原始設計意圖；只是這裡留言澄清，避免日後誤以為這是漏掉
        # 開發、忘記寫多單過濾的bug。
        if market_overview.get("market_status") == "stop":
            signals = [s for s in signals if s["direction"] == "sell"]
            self._sel_mark(signals, "market_stop")

        # ★ 新增：2026-09-24——使用者要求波段訊號不能只看技術面，個股基本面
        # （月營收年增率）明顯衰退時要硬性排除，不管技術分數多高。放在同產業
        # 去重「之前」執行，避免一檔基本面地雷因為技術分數最高、先佔走該產業
        # 的去重名額，把真正該入選的同產業其他標的擠掉。找不到營收資料的標的
        # （新股、資料源當天失敗）一律不擋，理由見 fundamentals.py 說明。
        try:
            from fundamentals import fetch_monthly_revenue_map, check_fundamental_hard_filter
            revenue_map = fetch_monthly_revenue_map()
            before = len(signals)
            fundamentally_blocked = []
            kept = []
            data_missing_count = 0
            for sig in signals:
                chk = check_fundamental_hard_filter(sig.get("code", ""), revenue_map, sector=sig.get("sector"))
                if chk["blocked"]:
                    fundamentally_blocked.append(f"{sig.get('ticker')}（{chk['reason']}）")
                else:
                    # ★ 新增：2026-09-28——見 fundamentals.py check_fundamental_hard_filter()
                    # 的說明：ChatGPT/Perplexity 都把「fail-open 時無法分辨『查過沒事』
                    # 跟『根本沒查到』」列為高優先風險。這裡把 data_missing 明確標在訊號
                    # 上（推播文字＋一個獨立欄位），讓使用者自己判斷要不要對這種訊號
                    # 更保守，而不是讓它看起來跟「已通過月營收檢查」的訊號一模一樣。
                    sig["revenue_check"] = ("not_applicable" if chk.get("not_applicable")
                                            else "data_missing" if chk.get("data_missing") else "passed")
                    if chk.get("data_missing"):
                        data_missing_count += 1
                        sig["reason_full"] = sig.get("reason_full", "") + \
                            "\n⚠️【月營收】資料無法取得，本檔本次未經過本業衰退檢查（非「已確認正常」）"
                    kept.append(sig)
            signals = kept
            self._sel_mark(signals, "fund_block")
            if fundamentally_blocked:
                logger.info(f"_filter_and_rank: 基本面硬性過濾排除 {len(fundamentally_blocked)} 檔：{fundamentally_blocked}")
            if data_missing_count:
                logger.info(f"_filter_and_rank: {data_missing_count} 檔月營收資料缺失、未實際檢查（fail-open，已標記在訊號上）")
            logger.info(f"_filter_and_rank: 基本面過濾後剩 {len(signals)}/{before} 檔")
        except Exception as e:
            logger.warning(f"_filter_and_rank: 基本面過濾失敗（不影響本次掃描，本次跳過基本面過濾）: {e}")
            # ★ 2026-11-12 策略檢查：整段過濾失敗時原本不留任何痕跡，訊號看起來像「已通過本業檢查」。
            # 與單檔缺資料同樣明示（fail-open 但不隱瞞）。
            for sig in signals:
                if "revenue_check" not in sig:
                    sig["revenue_check"] = "unavailable"
                    sig["reason_full"] = sig.get("reason_full", "") + \
                        "\n⚠️【月營收】本次檢查流程失敗，本檔未經過本業衰退檢查（非「已確認正常」）"

        # ★ 新增：2026-09-27——使用者要求把「估值面(本益比/股價淨值比/殖利率) +
        # 融券餘額/當沖比例（籌碼面風險）」接進評分邏輯（見 fundamentals.py
        # fetch_valuation_map()/fetch_margin_short_map() 的資料擷取層說明）。
        # 設計決定（跟月營收「硬性排除」不同，比照法人買賣超「加減分」模式）：
        #   1) 融券餘額單日大幅增加（放空/避險力道增加，對 buy 訊號是反向證據）
        #      →扣分；融券使用率接近限額（可能被迫回補、空方回補買盤是 buy 的
        #      潛在助力）→加分。兩者都是「已經有明確方向性解釋」的訊號，比照
        #      inst_data 的±5分寫成對稱規則（sell 訊號目前因 ENABLE_SHORT_SIGNALS
        #      關閉不會被產生，但規則本身照樣寫成對稱，避免之後重新開放做空時
        #      又要重蹈 inst_data 那次不對稱的覆轍）。
        #   2) 估值面(PE/PB/殖利率) 跟大盤層級的當沖比重 overlay，目前只當「顯示
        #      資訊」附掛在訊號上（reason_full 多一行），不影響分數——這兩塊還
        #      沒有實測資料驗證過合理的加減分門檻/幅度，貿然訂一個數字去動分數
        #      風險比「先只顯示」更高（跟這個專案一路的保守原則一致：ENABLE_
        #      SHORT_SIGNALS 就是因為回測結果不好才關掉，不是先猜測再上線）。
        try:
            from fundamentals import fetch_margin_short_map, fetch_valuation_map, fetch_market_daytrading_overlay
            margin_short_map = fetch_margin_short_map()
            valuation_map = fetch_valuation_map()
            daytrading_overlay = fetch_market_daytrading_overlay()
            # ★ 2026-11-12（Q-P0-07 放空可執行性）：融券資料有成功取得的市場，才據以判定——
            #   · 該股不在信用交易名單內＝不能融券放空 → 不發放空訊號；
            #   · 融券使用率已達 100%（無剩餘額度）→ 不發放空訊號。
            # 資料沒取到的市場不判定（不因缺資料誤擋），並在訊號上明示「券源未確認」。
            _short_blocked = []
            for sig in signals:
                if sig.get("direction") != "sell":
                    continue
                sig["short_availability"] = self._short_availability(sig, margin_short_map)
                if sig["short_availability"] == "unknown":
                    sig["reason_full"] = sig.get("reason_full", "") + "\n⚠️【券源】融券資料本次無法取得，是否有券可空未確認"
                elif sig["short_availability"] == "not_marginable":
                    _short_blocked.append(f"{sig.get('ticker')}（非信用交易標的）")
                elif sig["short_availability"] == "no_quota":
                    _short_blocked.append(f"{sig.get('ticker')}（融券額度用盡）")
            if _short_blocked:
                logger.info(f"_filter_and_rank: 放空不可執行，排除 {len(_short_blocked)} 檔：{_short_blocked}")
                signals = [s for s in signals if s.get("short_availability") not in ("not_marginable", "no_quota")]
                self._sel_mark(signals, "short_block")
            for sig in signals:
                code = sig.get("code", "")
                chip_adj = 0
                chip_notes = []
                ms = margin_short_map.get(code)
                if ms:
                    chg = ms.get("short_balance_chg")
                    prev = ms.get("short_balance") - chg if (chg is not None and ms.get("short_balance") is not None) else None
                    chg_pct = (chg / prev * 100) if (chg and prev and prev > 0) else None
                    util = ms.get("short_utilization_pct")
                    if sig["direction"] == "buy":
                        if chg_pct is not None and chg_pct > 30 and chg > 20:
                            chip_adj -= 3
                            chip_notes.append(f"融券餘額單日+{chg_pct:.0f}%（空方力道增加）⚠️")
                        elif chg_pct is not None and chg_pct < -30 and chg < -20:
                            chip_adj += 2
                            chip_notes.append(f"融券餘額單日{chg_pct:.0f}%（空方回補）")
                        if util is not None and util >= 90:
                            chip_adj += 2
                            chip_notes.append(f"融券使用率{util:.0f}%接近限額（潛在回補買盤）")
                    else:  # sell（目前 ENABLE_SHORT_SIGNALS=False 不會實際產生，規則對稱保留）
                        if chg_pct is not None and chg_pct < -30 and chg < -20:
                            chip_adj -= 3
                            chip_notes.append(f"融券餘額單日{chg_pct:.0f}%（空方回補，反向證據）⚠️")
                        elif chg_pct is not None and chg_pct > 30 and chg > 20:
                            chip_adj += 2
                            chip_notes.append(f"融券餘額單日+{chg_pct:.0f}%（空方力道增加）")
                sig["chip_adj"] = chip_adj
                if chip_adj:
                    sig["score"] = max(0, min(100, sig["score"] + chip_adj))
                    logger.info(f"[{sig.get('ticker')}] 籌碼面評分調整 {chip_adj:+d}：{'；'.join(chip_notes)}")
                val = valuation_map.get(code)
                chip_display_lines = []
                if chip_notes:
                    chip_display_lines.append("【籌碼】" + "；".join(chip_notes))
                if val and (val.get("pe") is not None or val.get("pb") is not None):
                    chip_display_lines.append(
                        f"【估值】PE={val.get('pe','—')} PB={val.get('pb','—')} 殖利率={val.get('yield_pct','—')}%"
                    )
                if daytrading_overlay:
                    chip_display_lines.append(
                        f"【當沖(大盤櫃買)】成交值占比 買{daytrading_overlay.get('buy_value_pct_of_market','—')}% "
                        f"/ 賣{daytrading_overlay.get('sell_value_pct_of_market','—')}%"
                    )
                if chip_display_lines:
                    sig["reason_full"] = sig.get("reason_full", "") + "\n" + "\n".join(chip_display_lines)
                    sig["chip_risk_note"] = "；".join(chip_notes) if chip_notes else ""
            before = len(signals)
            signals = [s for s in signals if s["score"] >= _min_score_for(s.get("direction"))]
            self._sel_mark(signals, "chip_below")
            if len(signals) != before:
                logger.info(f"_filter_and_rank: 籌碼面評分調整後，{before - len(signals)} 檔跌破門檻被排除，剩 {len(signals)} 檔")
        except Exception as e:
            logger.warning(f"_filter_and_rank: 籌碼面評分調整失敗（不影響本次掃描，本次跳過）: {e}")

        # ★ 新增：2026-09-28——使用者要求把「獲利品質（毛利率/營業利益率
        # 趨勢）」跟「重大訊息公告（紅旗關鍵字）」接進評分邏輯。設計決定
        # 跟上面融券餘額/融券使用率一樣走「加減分」模式，不做硬性排除：
        #   1) 獲利品質目前涵蓋上市「一般業/保險業/證券期貨業/金控業/銀行業」
        #      五個子分類（見 fundamentals.py fetch_profitability_quality_map()
        #      說明），異業分類（mim）跟全部上櫃公司還沒有，覆蓋率不到全市場，
        #      硬性排除會讓沒資料的標的處於「永遠不會被擋」的不公平狀態，
        #      跟月營收硬性過濾「找不到資料一律不擋」的公平性原則矛盾；用
        #      加減分則沒資料時本來就是「不加不減」，沒有這個公平性問題。
        #   2) 重大訊息公告是關鍵字比對，不是語意判斷，一定有誤判機率，
        #      比照法人買賣超/籌碼面的「小幅加減分」而非「一票否決」，
        #      把誤判的下行風險限制在可接受範圍內。
        try:
            # ★ 修正：2026-09-28——這裡刻意用 get_profitability_quality(code)
            # 逐檔查（只對「這次候選訊號」的幾十檔個股做資料庫讀寫），不是
            # fetch_profitability_quality_map() 整包全市場的 map——後者上線
            # 後實測對全市場900+檔都做DB讀寫，把 /api/state 這種既有端點都
            # 拖到逾時，已修正（見 fundamentals.py 該函式的說明）。
            from fundamentals import (
                get_profitability_quality, fetch_material_news_risk_map,
                material_news_fetch_ok, profitability_quality_fetch_ok,
            )
            news_risk_map = fetch_material_news_risk_map()
            # 2026-12-03 DATA-1203-SCANFRESH (d)：先取本輪的上市獲利品質表（有快取就用快取），健康旗標才對應同一批結果
            # （快取縮短後，旗標過期而表還沒重抓時，會把整場的「不在涵蓋範圍」誤標成「資料源失敗」）
            try:
                from fundamentals import fetch_profitability_quality_map as _pq_map_fn
                _pq_map_fn()
            except Exception as _pqe:
                logger.warning(f"_filter_and_rank: 上市獲利品質表預取失敗（逐檔查詢時會再試）: {_pqe}")
            # ★ 新增：2026-09-28——item 2（fail-open 三態化，ChatGPT/Perplexity
            # 第二輪都列為最優先項目）：「沒查到」跟「查過確認乾淨」原本在
            # sig 上長得一模一樣，使用者只能靠「加減分沒動」猜。這裡比照
            # revenue_check 的模式，明確標三態：
            #   checked      = 這次真的查過這檔（不管結果是命中/沒命中）
            #   not_covered  = 這檔本來就不在資料源涵蓋範圍（上櫃／異業／
            #                  重大訊息只做上市），不是抓取失敗
            #   unavailable  = 資料源這次整體抓取失敗，fail-open 放行，但
            #                  「沒有風險提示」不代表「已確認乾淨」
            _news_ok = material_news_fetch_ok()
            _quality_ok = profitability_quality_fetch_ok()
            try:
                from config import OTC_FUNDAMENTALS_IN_SCAN as _otc_fund
            except Exception:
                _otc_fund = False
            try:
                from fundamentals import profitability_quality_otc_fetch_ok as _otc_ok_fn
                from fundamentals import fetch_profitability_quality_map_otc as _otc_map_fn
                if _otc_fund:
                    _otc_map_fn()                  # 先取本輪的上櫃資料（有快取就用快取），健康旗標才對應同一批結果
                _otc_ok = _otc_ok_fn() if _otc_fund else False
            except Exception:
                _otc_ok = False
            for sig in signals:
                code = sig.get("code", "")
                quality_adj = 0
                quality_notes = []
                # ★ 2026-12-02 STRAT-1202-OTCFUND（使用者核准）：上櫃獲利品質也納入（config.OTC_FUNDAMENTALS_IN_SCAN）
                _q_err = False
                try:
                    q = get_profitability_quality(code, include_otc=_otc_fund, strategy=True)
                except Exception as _qe:                     # 單檔取數失敗只影響這檔，不中斷其他候選的檢查
                    logger.warning(f"獲利品質 {code}: {_qe}")
                    q, _q_err = None, True
                _is_otc = str(sig.get("ticker", "")).upper().endswith(".TWO") or str(sig.get("market", "")).upper() == "OTC"
                sig["data_scope"] = "otc_quality_1202" if _otc_fund else "twse_quality_only"   # 追溯：獲利品質的涵蓋範圍（只描述獲利品質）
                # revenue_map 的 source 欄位（twse_openapi/tpex_openapi）用來
                # 判斷這檔的市場別——重大訊息公告只有上市公司的資料源，上櫃
                # 一律 not_covered，不管這次 fetch 有沒有成功。
                _market_source = revenue_map.get(code, {}).get("source", "")
                if _market_source == "tpex_openapi":
                    sig["news_check"] = "not_covered"
                elif _news_ok:
                    sig["news_check"] = "checked"
                else:
                    sig["news_check"] = "unavailable"
                # 獲利品質目前只做上市「一般業/保險業/證券期貨業/金控業/
                # 銀行業」五個子分類，上櫃／異業(mim) 一律 not_covered；q 不是
                # None 就代表這次確實查到、算出結果了（checked）。
                _usable = bool(q) and any(q.get(k) is not None for k in (
                    "operating_margin_pct_single_q", "operating_margin_pct", "gross_margin_chg", "operating_margin_chg"))
                if q is not None and _usable:
                    sig["quality_check"] = "checked"
                elif q is not None and q.get("margins_na"):
                    sig["quality_check"] = "not_applicable"   # 保險業：這兩個比率不適用，不是抓不到（STRAT-1227-INSMARGIN）
                elif _q_err:
                    sig["quality_check"] = "unavailable"      # 這檔取數時出錯
                elif q is not None:
                    # 有財報列但沒有可評分的欄位（例如上櫃第一次看到、無上一季快照可反推單季）：應涵蓋卻取不到可用值
                    sig["quality_check"] = "unavailable"
                elif _is_otc and _otc_fund:
                    # 上櫃已納入：上櫃公司都要申報財報，這次查不到就是「應涵蓋卻取不到」（端點失敗或該檔缺列），
                    # 一律 unavailable 並附警示，不當成不適用（Codex 第 3 輪）
                    sig["quality_check"] = "unavailable"
                elif _is_otc or _market_source == "tpex_openapi":
                    sig["quality_check"] = "not_covered"
                elif not _quality_ok:
                    sig["quality_check"] = "unavailable"
                else:
                    # 上市但沒查到，且這次五個子端點至少有一個抓成功——
                    # 最可能是異業(mim)分類，目前還沒做，一律當 not_covered。
                    sig["quality_check"] = "not_covered"
                # ★ 2026-11-29 資料源備援 B3：除權息硬擋單的名單可信度標在訊號上（比照重大訊息）
                try:
                    import event_filter
                    from config import EVENT_EXDIV_BLOCK_DAYS as _EXD
                    sig["exdiv_check"] = event_filter.exdiv_status(_EXD)
                except Exception:
                    sig["exdiv_check"] = "unavailable"
                if (sig["quality_check"] == "unavailable" or sig["news_check"] == "unavailable"
                        or sig["exdiv_check"] != "ok"):
                    sig["reason_full"] = sig.get("reason_full", "") + (
                        "\n⚠️【資料品質】" +
                        ("獲利品質本次無法取得、未實際檢查；" if sig["quality_check"] == "unavailable" else "") +
                        ("重大訊息本次無法取得、未實際檢查；" if sig["news_check"] == "unavailable" else "") +
                        ("除權息預告表本次無法取得、部分市場未檢查；" if sig["exdiv_check"] == "unavailable" else "") +
                        ("除權息預告表沿用前次成功版本；" if sig["exdiv_check"] == "stale" else "") +
                        "非「已確認正常」"
                    )
                if q:
                    gm_chg = q.get("gross_margin_chg")
                    om_chg = q.get("operating_margin_chg")
                    # ★ 修正：2026-09-28——優先用反推出來的「單季」營業利益率
                    # (operating_margin_pct_single_q)，不是累計數的
                    # operating_margin_pct（見 fundamentals.py get_profitability_
                    # quality() 說明：累計數的比率在Q2以後會被之前幾季稀釋，不是
                    # 真正的「本季」水準）。只有第一次看到這檔股票、還沒有上一季
                    # 資料可反推時，single_q 會是 None，才退回累計數當近似值。
                    om = q.get("operating_margin_pct_single_q")
                    if om is None:
                        om = q.get("operating_margin_pct")
                    if sig["direction"] == "buy":
                        if om is not None and om < 0:
                            quality_adj -= 3
                            quality_notes.append(f"本季營業利益率{om:.1f}%（虧損）⚠️")
                        if gm_chg is not None and gm_chg <= -3:
                            quality_adj -= 2
                            quality_notes.append(f"毛利率季減{abs(gm_chg):.1f}個百分點")
                        elif gm_chg is not None and gm_chg >= 3:
                            quality_adj += 1
                            quality_notes.append(f"毛利率季增{gm_chg:.1f}個百分點")
                        if om_chg is not None and om_chg <= -3:
                            quality_adj -= 2
                            quality_notes.append(f"營業利益率季減{abs(om_chg):.1f}個百分點")
                    else:  # sell（目前 ENABLE_SHORT_SIGNALS=False 不會實際產生，規則對稱保留）
                        if om is not None and om < 0:
                            quality_adj += 2
                            quality_notes.append(f"本季營業利益率{om:.1f}%（虧損，放空方向支持）")
                        if gm_chg is not None and gm_chg <= -3:
                            quality_adj += 1
                            quality_notes.append(f"毛利率季減{abs(gm_chg):.1f}個百分點（放空方向支持）")
                news_hits = news_risk_map.get(code)
                if news_hits and sig["direction"] == "buy":
                    quality_adj -= 4
                    quality_notes.append(f"近期重大訊息：{news_hits[0].get('subject','')}⚠️")
                sig["quality_adj"] = quality_adj
                if quality_adj:
                    sig["score"] = max(0, min(100, sig["score"] + quality_adj))
                    logger.info(f"[{sig.get('ticker')}] 獲利品質/重大訊息評分調整 {quality_adj:+d}：{'；'.join(quality_notes)}")
                display_lines = []
                if q and (q.get("gross_margin_pct") is not None or q.get("operating_margin_pct") is not None):
                    gm_disp = q.get("gross_margin_pct_single_q")
                    om_disp = q.get("operating_margin_pct_single_q")
                    if gm_disp is not None or om_disp is not None:
                        display_lines.append(
                            f"【獲利品質】單季毛利率={gm_disp if gm_disp is not None else '—'}% "
                            f"單季營業利益率={om_disp if om_disp is not None else '—'}%（{q.get('period','')}）"
                        )
                    else:
                        display_lines.append(
                            f"【獲利品質】累計毛利率={q.get('gross_margin_pct','—')}% "
                            f"累計營業利益率={q.get('operating_margin_pct','—')}%（{q.get('period','')}，"
                            f"尚無上一季資料可反推單季數字）"
                        )
                if news_hits:
                    display_lines.append("【重大訊息】" + "；".join(h.get("subject", "") for h in news_hits[:2]))
                if display_lines:
                    sig["reason_full"] = sig.get("reason_full", "") + "\n" + "\n".join(display_lines)
            before = len(signals)
            signals = [s for s in signals if s["score"] >= _min_score_for(s.get("direction"))]
            self._sel_mark(signals, "quality_below")
            if len(signals) != before:
                logger.info(f"_filter_and_rank: 獲利品質/重大訊息評分調整後，{before - len(signals)} 檔跌破門檻被排除，剩 {len(signals)} 檔")
        except Exception as e:
            logger.warning(f"_filter_and_rank: 獲利品質/重大訊息評分調整失敗（不影響本次掃描，本次跳過）: {e}")

        # ★ 新增：2026-10-05——基本面評分（月營收單月/累計/加速度＋獲利品質趨勢＋估值）。
        # 使用者要求策略不能只靠 K 線：技術面決定「何時」，基本面決定「值不值得」。
        # 做多訊號依基本面分數加減分（強 +5～弱 -12），太差的自然跌破門檻被排除；
        # 資料涵蓋不足（<40%）時不調分，並在訊號上標示 fund_grade=None。
        try:
            from fund_score import build_fundamental_profile, fund_adjustment
            from fund_score import _persist_current_period
            from fundamentals import fetch_monthly_revenue_map as _frm
            _persist_current_period(_frm())
            before = len(signals)
            for sig in signals:
                prof = build_fundamental_profile(sig.get("code", ""), sector=sig.get("sector"))
                adj = fund_adjustment(prof, sig["direction"])
                sig["fund_score"] = prof.get("score")
                sig["fund_grade"] = prof.get("grade")
                sig["fund_coverage"] = prof.get("coverage")
                sig["fund_tags"] = prof.get("tags", [])[:5]
                sig["fund_adj"] = adj
                if adj:
                    sig["score"] = max(0, min(100, sig["score"] + adj))
                if prof.get("score") is not None:
                    sig["reason_full"] = sig.get("reason_full", "") + (
                        f"\n【基本面】{prof['grade']}（{prof['score']}分，涵蓋{prof['coverage']}%）"
                        + ("：" + "；".join(prof["tags"][:4]) if prof.get("tags") else "")
                        + (f"｜評分{adj:+d}" if adj else ""))
                else:
                    sig["reason_full"] = sig.get("reason_full", "") + "\n【基本面】資料不足，本檔未納入基本面評分"
            signals = [s for s in signals if s["score"] >= _min_score_for(s.get("direction"))]
            self._sel_mark(signals, "fund_below")
            if len(signals) != before:
                logger.info(f"_filter_and_rank: 基本面評分調整後，{before - len(signals)} 檔跌破門檻被排除，剩 {len(signals)} 檔")
        except Exception as e:
            logger.warning(f"_filter_and_rank: 基本面評分失敗（不影響本次掃描，本次跳過）: {e}")

        # 同產業去重（只留最高分）
        # ★ 修正：2026-08-30——今天稽核程式碼時抓到一個還沒真的發生過、但影響非常大的
        #   潛在 bug：sig["sector"] 來自 stock_universe.py 的 _fetch_sector_info()，那個
        #   函式打 TWSE 的產業分類 API，今天在這個 sandbox 裡就實際看過同一類 TWSE 端點
        #   回 404 好幾次(處置/注意股票清單)，沒有理由未來這個端點不會遇到一樣的狀況。
        #   如果那次請求失敗，原本的寫法會讓「今天全部股票的 sector 都是空字串→其他」，
        #   下面這段同產業去重邏輯就會把每一檔股票都歸類進同一個 "其他" bucket，等於
        #   「只留全市場分數最高的一檔訊號，其他全部被去重掉」——不會報錯、不會有任何
        #   log，看起來就像「今天訊號很少」，但其實是資料層失敗、去重邏輯被誤用造成的資料
        #   遺失。這裡加一層防呆：如果去重前的所有訊號幾乎都落在同一個 sector（代表 sector
        #   資訊根本沒有真的區分開來，不是「剛好同產業訊號真的很多」），直接跳過同產業
        #   去重、記一行警告，不要讓一個「產業分類去重」的 UX 優化功能，在資料失敗時
        #   變成「只剩一檔訊號」的資料遺失 bug。
        distinct_sectors = {sig.get("sector", "其他") for sig in signals}
        if len(signals) > 1 and len(distinct_sectors) <= 1:
            logger.warning(
                f"_filter_and_rank: {len(signals)} 檔訊號的 sector 全部相同（{distinct_sectors}），"
                f"可能是產業分類資料抓取失敗，跳過同產業去重，改為全部保留"
            )
            combined = list(signals)
        else:
            # ★ 修正：2026-09-24——稽核 2026-09-23 實際掃描log發現這一段還是有
            # 同一類bug：上面 08-30 的防呆只擋得住「幾乎每一檔都同一個sector」
            # 的極端情況（len(distinct_sectors)<=1）。但常見的實際情況是「有
            # 幾檔真的有明確產業分類，但其餘大多數（尤其ETF/部分未分類個股）
            # 全部落在stock_universe.build_universe()預設的「其他」」——這時
            # distinct_sectors 至少有2個值，防呆不會觸發，但「其他」這個桶
            # 底下可能塞了上百檔完全不相關的標的，下面這段「同sector只留最高
            # 分1檔」的邏輯會把它們當成同一產業、只留1檔，實測 2026-09-23
            # 135檔候選被這段壓到只剩2檔，是當天「篩選後只剩1個訊號」的主因
            # （不是相關性群組上限——那一關同一天只多濾掉1檔）。改成「其他」/
            # 空字串比照 _correlation_group_key() 的處理方式，用ticker讓每一
            # 檔自成一組，不再被錯誤地當成「同產業」去重。真正的產業集中度
            # 上限交給下面的相關性群組曝險上限（MAX_PER_CORRELATION_GROUP）
            # 處理，那一關本來就是為了這個目的存在、而且已經修過同樣的bug。
            sector_best: Dict[str, Dict] = {}
            for sig in signals:
                raw_sec = sig.get("sector", "其他")
                key = raw_sec if raw_sec and raw_sec != "其他" else f"__unknown_sector__:{sig.get('ticker','')}"
                if key not in sector_best or self._rank_key(sig) < self._rank_key(sector_best[key]):
                    sector_best[key] = sig
            combined = list(sector_best.values())
        combined.sort(key=self._rank_key)
        # ★ 2026-11-12 策略檢查：分數在本函式被籌碼／獲利品質／基本面調整過，評級須依最終分數重算，
        # 否則推播的評級與分數不一致（見 signal_engine.grade_fields）。
        try:
            from signal_engine import grade_fields
            for _sig in combined:
                _sig.update(grade_fields(_sig.get("score") or 0))
        except Exception as e:
            logger.warning(f"_filter_and_rank: 評級重算失敗（沿用原評級）: {e}")
        self._sel_mark(combined, "sector_dedupe")
        logger.info(f"_filter_and_rank: 同產業去重後剩 {len(combined)} 檔")

        # ★ 新增：2026-09-16——啟用 CORRELATION_GROUPS 相關性群組曝險上限（見
        # config.py 註解、_correlation_group_key()）。同產業去重只能擋掉
        # sector 字串完全相同的重複，擋不住「半導體」「AI概念」「電子零組件」
        # 這種高度連動、但字串不同的產業同時塞滿持倉上限。這裡先用既有持倉的
        # sector 把每個群組的計數初始化，再依分數高低依序納入新訊號，超過
        # MAX_PER_CORRELATION_GROUP 的群組直接跳過該訊號（分數較低的同群組
        # 訊號會被排除，不會影響其他群組）。
        # ★ 修正：2026-09-18——見 _correlation_group_key() 說明的重大 bug：
        # sector 空字串的既有持倉原本會被歸進共用的「其他」桶，可能還沒看
        # 任何新候選就把桶塞滿，導致之後所有 sector 同樣不明的新候選被誤判
        # 「曝險已滿」。這裡改用 _correlation_group_key(sector, ticker) 讓
        # 不明產業的持倉/候選各自獨立，不再共用假的曝險上限。
        group_counts: Dict[str, int] = {}
        for pos in (active_positions or []):
            key = _correlation_group_key(pos.get("sector", ""), pos.get("ticker", ""))
            group_counts[key] = group_counts.get(key, 0) + 1
        if group_counts:
            logger.info(f"_filter_and_rank: 既有持倉曝險群組初始計數 {group_counts}")

        final: List[Dict] = []
        excluded_by_group: List[str] = []
        for sig in combined:
            key = _correlation_group_key(sig.get("sector", ""), sig.get("ticker", ""))
            if group_counts.get(key, 0) >= MAX_PER_CORRELATION_GROUP:
                excluded_by_group.append(f"{sig.get('ticker')}({sig.get('sector')})")
                continue
            group_counts[key] = group_counts.get(key, 0) + 1
            final.append(sig)
        if excluded_by_group:
            logger.info(
                f"_filter_and_rank: 相關性群組曝險上限（同群組最多 {MAX_PER_CORRELATION_GROUP} 檔，"
                f"含既有持倉）排除 {len(excluded_by_group)} 檔訊號：{excluded_by_group}"
            )
        self._sel_mark(final, "corr_cap")
        logger.info(f"_filter_and_rank: 最終輸出 {len(final)} 檔")
        return final

    def _apply_notify_prefs(self, signals: List[Dict]) -> List[Dict]:
        """★ 2026-11-04（通知偏好細化）：依機主設定（meta notify_prefs）過濾「要逐檔推播」的訊號——
        最低等級（只甲級/乙級以上）、方向（只多/只空）、只推自選股。未設定＝全推（行為不變）。
        只影響個別訊號卡的推播，不影響每日總結報告（報告仍反映完整掃描結果）。"""
        try:
            from state_store import store
            prefs = store.get_meta("notify_prefs") or {}
        except Exception:
            return signals
        out = signals
        order = {"A": 3, "B": 2, "C": 1}
        mg = prefs.get("min_grade")
        if mg in order:
            out = [s for s in out if order.get(s.get("grade", "C"), 1) >= order[mg]]
        d = prefs.get("direction")
        if d in ("buy", "sell"):
            out = [s for s in out if s.get("direction") == d]
        if prefs.get("watchlist_only"):
            # ★ 2026-12-03 自選股隱私：「只推自選股」只限站主本人（與管理員）的私人推播；頻道與訂閱者照常收到
            # 符合等級／方向的全部訊號。否則公開頻道收到哪些、少了哪些，就等於透露站主加了哪些自選股。
            try:
                import members
                codes = members.owner_watch_codes()
                if codes:
                    out = [s if str(s.get("code")) in codes else {**s, "_public_only": True} for s in out]
            except Exception as e:
                logger.warning(f"_apply_notify_prefs watchlist: {e}")
        if len(out) != len(signals):
            logger.info(f"通知偏好過濾：{len(signals)} → {len(out)} 檔推播（min_grade={mg}, dir={d}, watchlist_only={prefs.get('watchlist_only')}）")
        return out

    _SLOT_ZH = {"0600": "清晨 06:00（美股收盤後）", "0820": "盤前 08:20", "1830": "晚間 18:30（三大法人公布後）",
                "2200": "夜間 22:00（融資公布後）"}

    def _occurrence(self, slot: str) -> str:
        """★ 2026-12-02 D2：投遞帳本的場次鍵＝「訊號給哪一個交易日進場」＋邏輯時段。08:20 定案與 08:55 備援共用 final；
        16:30 排程、補跑、手動重跑共用 close；其他補發時段各自一個。"""
        try:
            from config import SESSION_CONSENSUS as _SC
            final_slot = _SC.get("final_slot", "0820")
        except Exception:
            final_slot = "0820"
        logical = "final" if slot in (final_slot, "0820") else ("close" if slot == "1630" else slot)
        return f"{self._cur_target()}:{logical}"

    def _push_premarket(self, signals: List[Dict], stats: Dict, reminders: Optional[List[Dict]] = None,
                        slot: str = "0820", resume: bool = False) -> str:
        """補發掃描（盤前 08:20 及 18:30／22:00／06:00）的推播：逐檔新訊號＋簡短摘要；同一天同一時段只推一次
        （跨重啟也記得）。08:20 照舊每天都推摘要；其他時段只有新訊號或分數下修提醒時才推。
        回傳推播結果，呼叫端據此決定要不要清除待推播對帳標記：
        "sent"＝推播流程走完；"dup"＝0820 以外的時段今天已推過（已完成＝重跑無遺漏；未完成＝已私訊站主）；
        "skipped"＝08:20 今天已推過摘要（例如 08:20 定案失敗後 08:55 備援），這批訊號沒有推，留給對帳通知站主；
        "partial"＝流程走完但有訊號仍可續送（帳本待送、推播拋例外、帳本寫入失敗），保留標記讓對帳私訊站主；
        "terminal"＝有訊號沒送達任何目標，但帳本已是終局（unknown／rejected／沒有收件人），不會再重送：
                    視為推播走完（定案可完成），呼叫端私訊站主一次（_push_terminal_notice）；
        "error"＝推播途中出錯，可能只送出一部分。"""
        if self._lease_lost():
            logger.error("_push_premarket: 已失去執行權，不推播（含摘要）")
            return "error"
        try:
            from state_store import store
            from telegram_bot import push_signal, send_alert
            today = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d")
            _flag = "premarket_sent_date" if slot == "0820" else f"addon_sent_date:{slot}"
            # ★ 2026-12-06 NEW-04：resume＝08:20 定案續做，只逐檔走投遞帳本（已送達／狀態不明的不重送），
            # 不看「今天已推過」旗標、不重送摘要
            if not resume and store.get_meta(_flag, "") == today:
                # 推播開始了、但這個時段沒有完成標記＝上一次在推播途中被部署或重啟打斷。不自動補送（訊號篩選、
                # 08:20 定案與投遞帳本的狀態無法可靠還原，補送可能重複或漏判），只通知站主一次去網站核對
                # （Codex 最終交叉檢查 2026-12-03）。時段已完成則照舊安靜跳過。
                # 08:20 定案另有 08:55 備援路徑（不寫 0820 完成標記），不適用這個判斷
                _slot_done = slot != "0820" and bool(store.get_meta(f"scan_slot_done:{today}:{slot}"))
                if slot != "0820" and not _slot_done:
                    # 跨實例原子去重（同一場每天最多一則；資料庫出錯時放行，寧可偶爾重複也不漏提醒）
                    _nk = f"push_interrupted:{today}:{slot}"
                    if not store.claim_notice(_nk, 20 * 3600):
                        # 稍早的重跑已通知過中斷；這次重跑新寫入的訊號也沒推，交給呼叫端逐檔列名私訊
                        logger.warning(f"_push_premarket: 今天已推播過 {slot} 掃描（中斷已通知過），本次跳過")
                        return "skipped"
                    _ok = send_alert(f"⚠️ {self._SLOT_ZH.get(slot, slot)}：服務在推播開始後、這個場次完成前重新啟動，"
                                     f"推播可能沒有完整送出。系統不自動重送（避免重複通知），"
                                     f"請到網站查看今天的訊號。", "warning", private=True)
                    if _ok is False:     # 專屬私訊送不出去：撤銷登記、回 skipped（呼叫端再試列名私訊，仍失敗留給對帳）
                        store.release_notice(_nk)
                        logger.warning(f"_push_premarket: 今天已推播過 {slot} 掃描、中斷通知送不出去，保留待推播標記")
                        return "skipped"
                logger.warning(f"_push_premarket: 今天已推播過 {slot} 掃描，本次跳過")
                # 0820：今天已推過摘要，這批沒推（例如 08:55 備援）→ skipped；
                # 已完成的時段卻又寫入了新訊號（例如前置檢查讀不到完成標記而重跑）：這批沒推 → skipped，
                # 由呼叫端列名私訊站主（Codex 12/05 第3輪）；未完成＝上面剛私訊站主 → dup
                if slot == "0820" or (_slot_done and signals):
                    return "skipped"
                return "dup"
            if not resume:
                store.set_meta(_flag, today)
            reminders = reminders or []
            names = "、".join(f"{x.get('name') or x.get('code')}" for x in signals[:8])
            _zh = self._SLOT_ZH.get(slot, slot)
            from config import SESSION_CONSENSUS as _SC
            if self._lease_lost():       # 摘要也是這個實例送出的訊息：失去執行權後一則都不送（Codex 第 5 輪 HIGH）
                logger.error("_push_premarket: 已失去執行權，不推摘要與訊號")
                return "error"
            # 每則摘要傳輸前都查執行權（guard），中途失去就後面一則都不送（P0 租約 Codex 第 6 輪 HIGH）
            _g = self._lease_guard
            if not resume and _SC.get("enabled") and slot == _SC.get("preview_push_slot") and stats.get("preview_text"):
                send_alert(stats["preview_text"], "info", guard=_g)
            if stats.get("consensus_text"):
                send_alert(stats["consensus_text"], "info", guard=_g)
            if reminders:
                send_alert("📉 稍早已推訊號的更新（不撤回，供你進場前參考）\n" + "\n".join(
                    f"・{r.get('name') or r.get('ticker')}：{r['why']}" for r in reminders[:10]), "info", guard=_g)
            if not resume and (slot == "0820" or signals):
                send_alert(f"🌅 {_zh}補發掃描完成（掃 {stats.get('scanned')} 檔，耗時 {stats.get('duration_min')} 分）\n"
                           + (f"新訊號 {len(signals)} 檔：{names}" if signals else
                              ("今天沒有符合全部條件的正式訊號（寧可不發，也不硬湊）。" if slot == "0820"
                               else "這次沒有新的符合條件訊號；08:20 會綜合各次掃描定案。")), "info", guard=_g)
            if self._lease_lost():
                logger.error("_push_premarket: 摘要途中失去執行權，不推訊號")
                return "error"
            deliveries = self._last_deliveries = {}     # 呼叫端據此只列沒送達的那幾檔（Codex 12/05 第4輪）
            owner_misses = []       # ★ 2026-11-09 Phase C：站主本人沒收到（即使頻道收到）
            unknowns = self._last_unknowns = []    # ★ 2026-12-02 D2：送出後沒拿到確認（不自動重送，請站主確認）
            self._notice_lost = False
            rejected = self._last_rejected = []    # 站主以外的收件人被拒收（Codex 第 5 輪 MEDIUM）
            self._last_owner_miss = owner_misses   # 站主那一份已終局沒收到：定案記 partial（第 6 輪 MEDIUM）
            self._last_terminal = []
            occ = self._occurrence(slot)
            pending_left = self._last_pending = []      # 帳本仍待送（retryable／pending）的收件人：不算推完（Codex R1#4）
            _to_push = [(x, None) for x in self._apply_notify_prefs(signals)]
            if resume:
                # 續做：08:20 已排入投遞帳本的訊號，照帳本裡原本排定的收件人續送（含「只推自選股」等偏好之後才改的情況）：
                # 不因偏好變動而略過、也不因此少算待送的收件人卻被當成已推完（Codex R2#4／R3#2）。
                # 帳本裡沒有的（08:20 時就被偏好過濾、或還沒排入）依目前偏好。讀帳本失敗 → 例外 → 回 error（不算完成）。
                import delivery
                _planned = delivery.planned_subjects(occ, "signal")
                _pref = {x.get("ticker"): x for x, _ in _to_push}
                _to_push = []
                for x in signals:
                    _sub = f"{x.get('ticker') or x.get('code')}:{x.get('direction') or ''}"
                    if _sub in _planned:
                        _to_push.append((x, delivery.planned_recipients(occ, "signal", _sub)))
                    elif x.get("ticker") in _pref:
                        _to_push.append((_pref[x.get("ticker")], None))
            # 獨立複審 R4：沒送達的分兩類——可續送（帳本仍有待送收件人、推播拋例外、帳本寫入失敗）與
            # 終局（帳本已是 unknown／rejected、或依通知偏好沒有任何收件人：續做也補不回來）
            retry_left = set()
            labels = {}
            for sig, _rcpt in _to_push:
                label = sig.get("name") or sig.get("code") or sig.get("ticker") or "?"
                labels[sig.get("ticker")] = f"{label}（{sig.get('code') or sig.get('ticker') or ''}）"
                label = labels[sig.get("ticker")]     # 告警與逐檔去重都用「名稱（代號）」（Codex 第 5 輪）
                if self._lease_lost():
                    logger.error("_push_premarket: 推播途中失去執行權，其餘不送（接手者依投遞帳本續送）")
                    return "error"
                try:
                    res = push_signal(sig, occurrence=occ, public_only=bool(sig.get("_public_only")),
                                      guard=self._lease_guard,
                                      **({"recipients": _rcpt} if _rcpt is not None else {})) or {}
                    deliveries[sig.get("ticker")] = bool(res.get("any_ok"))
                    if res.get("rejected_non_owner"):
                        rejected.append(label)
                    if res.get("ledger_error"):
                        retry_left.add(sig.get("ticker"))
                    if res.get("pending"):
                        pending_left.append(sig.get("ticker"))
                    if res.get("unknown"):
                        unknowns.append(label)
                    # 站主那一份還能續送（帳本 pending／retryable、或帳本寫入失敗待重試）時不算漏收，等終局再告警
                    if res.get("owner_configured") and not res.get("owner_ok") and not res.get("owner_pending") \
                            and not res.get("owner_unknown") and not res.get("ledger_error"):
                        owner_misses.append(label)
                        logger.error("_push_premarket: 站主本人有一檔未收到（明細見站主私訊與投遞紀錄）")
                except Exception as e:
                    deliveries[sig.get("ticker")] = False
                    retry_left.add(sig.get("ticker"))
                    logger.error(f"_push_premarket: 訊號推播失敗 {sig.get('ticker')}: {e}")
                time.sleep(0.5)
            try:    # sent→delivered 對帳：只有 Telegram 真收下才標 delivered
                import shadow
                # ★ 2026-12-22 OWNER-1222-SCANNER-FLAGS：只標本次資料日的列（與 mark_sent 同一個值），不標到更早的舊列。
                # 續做不重新掃描，self._exp_bar_date 可能是重啟後的 None 或更早掃描留下的值：依同一規則重算
                # （續做只在定案時窗內執行，與原本 08:20 掃描算出的資料日相同）。
                _bd = self._expected_bar_date() if resume else self._exp_bar_date
                shadow.mark_delivered(deliveries, bar_date=_bd)
                self._session_note_delivered(deliveries)
            except Exception as e:
                logger.warning(f"_push_premarket: mark_delivered 失敗: {e}")
            from config import SESSION_CONSENSUS as _C2
            _final_slot = slot == _C2.get("final_slot", "0820")
            if self._lease_lost():
                logger.error("_push_premarket: 推播後失去執行權，不發對帳告警（接手者依投遞帳本續做）")
                return "error"
            # 08:20 定案（含 08:55 備援、續做）逐檔去重：每一檔每種告警只發一次，後來才出狀況的另一檔照樣通知；
            # 送不出去記成待通知，08:55 備援／複查時重送（Codex 第 5 輪 MEDIUM）。其他場次照舊每次都發。
            for _kind, _labels in (("unknown", unknowns), ("owner_miss", owner_misses), ("rejected", rejected)):
                if not _labels:
                    continue
                if _final_slot:
                    self._notify_items(_kind, slot, _labels)
                else:
                    try:
                        send_alert(self._notice_text(_kind, slot, _labels), "warning", private=True,   # 只給站主本人
                                   guard=self._lease_guard)     # 失去執行權就不送（第 8 輪 HIGH-1）
                    except Exception as e:
                        logger.error(f"_push_premarket: {_kind} 告警送不出去: {e}")
            retry_left |= set(pending_left)
            miss = [t for t, v in deliveries.items() if v is False]
            # 已終局（沒送達任何人、帳本也不會再送）的檔逐檔判定，不因別檔仍可續送而漏掉通知（P0 租約 Codex 第 6 輪 MEDIUM）
            self._last_terminal = [labels.get(t, t) for t in miss if t not in retry_left]
            if retry_left:
                logger.error(f"_push_premarket: {len(retry_left)} 檔訊號仍可續送（帳本待送／推播出錯），保留待推播標記")
                if self._last_terminal and _final_slot:
                    self._notify_items("terminal", slot, self._last_terminal)
                return "partial"
            if miss:
                logger.error(f"_push_premarket: {len(miss)} 檔訊號沒送達任何目標，帳本不會重送（終局），定案照常完成並私訊站主")
                return "terminal"
            return "sent"
        except Exception as e:
            logger.error(f"_push_premarket: {e}", exc_info=True)
            return "error"

    def _push_signals(self, signals: List[Dict], market_overview: Dict, stats: Dict):
        if self._lease_lost():
            logger.error("_push_signals: 已失去執行權，不推播（含報告）")
            return "error"
        return self._push_signals_impl(signals, market_overview, stats)

    def _push_signals_impl(self, signals: List[Dict], market_overview: Dict, stats: Dict):
        # ★ 修正：2026-09-16——這是這次「訊號沒有及時傳到 TG」問題稽核出的最關鍵 bug：
        # 原本整個函式只包在同一個 try/except 裡，代表「每日總結報告」格式化失敗，
        # 或者「任何一檔」訊號推播失敗（Telegram API 逾時、429 限流、網路錯誤……），
        # 都會讓 for 迴圈直接被例外中斷，當天排在後面、原本完全正常的訊號全部
        # 不會送出，而且沒有任何警示——使用者只會發現「今天 Telegram 什麼都沒收到」，
        # 卻無法分辨是「今天真的沒訊號」還是「系統生成了訊號但推播中途死掉」。
        # 這裡把「總結報告」和「每一檔訊號」都各自包一層 try/except，任何一個失敗
        # 只跳過那一個、不影響其他訊號，並且失敗時額外呼叫 send_alert 通知機主，
        # 讓失敗變成看得到的警示，而不是沉默漏推。
        try:
            from telegram_bot import push_signal, send_daily_report, send_alert
        except Exception as e:
            logger.error(f"_push_signals: 無法載入 telegram_bot，本次全部訊號未推播: {e}", exc_info=True)
            return "error"          # 呼叫端據此保留待推播對帳標記（Codex 12/05）

        # ★ 修正：2026-09-29——使用者回報 Telegram「一直亂跳訊息」，實際是同一份
        # 「盤後集結報告」跟風控熔斷警示在同一天被完整重複推播了兩次（15:39跟
        # 16:30 各一次，兩次的VIX/外資數字有些微差異，代表是兩次真正各自獨立
        # 的完整掃描，不是同一次送兩份）。run_daily_scan() 本身只用鎖擋「同時」
        # 執行兩次，完全沒有擋「同一天」執行第二次——不管第二次是使用者自己
        # 手動按了「立即掃描」、還是 16:15 job_pre_scan_restart 重啟 worker 後
        # 舊/新兩個 worker 短暫並存導致 16:30 的排程意外跑了兩次，只要當天
        # 已經有一次完整報告送出去，同一天再送一次一定是重複雜訊，不會是使用者
        # 想看到的。這裡在真正推播「總結報告」前用 state_store 記一個「今天
        # 是否已經送過」的旗標（跨 process/跨重啟都看得到，不是只存在記憶體），
        # 已經送過就跳過本次總結報告（＋後面的個別訊號推播，因為那些訊號本來
        # 就是同一次完整掃描找出來的，這次掃描如果整個是「重複」，個別訊號也
        # 沒有必要重推一次），只在 log 留一筆記錄方便日後排查，而不是靜靜吞掉
        # 讓機主一頭霧水查不到原因。
        # ★ 2026-11-14（稽核 BUG-2，使用者同意修正）：原本「今天已送過報告」就整個 return，連個別訊號也不推；
        # 但同日第二次掃描（手動立即掃描／重疊）已排除既有持倉，留下的是「新」標的，且已被 save_signal 存成
        # 正式持倉——不推等於出現使用者不知道的持倉。改為只略過總結報告，新訊號照推（push_signal 本身有去重）。
        # 日期改用台北時間（原本 UTC，台北 00:00–08:00 的手動掃描會被當成「昨天」）。
        skip_report = False
        try:
            from state_store import store
            today_str = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d")
            already_sent_date = store.get_meta("daily_report_sent_date", "")
            if already_sent_date == today_str:
                logger.warning(f"_push_signals: 今天（{today_str}）已經送過一次盤後集結報告，"
                                f"本次只略過總結報告；新產生的 {len(signals)} 檔個別訊號照常推播")
                skip_report = True
        except Exception as e:
            logger.warning(f"_push_signals: 讀取今日是否已推播的旗標失敗（{e}），保守起見繼續照常推播")
            today_str = None

        if not skip_report:
            try:
                send_daily_report(signals, market_overview, stats)
                if today_str:
                    try:
                        store.set_meta("daily_report_sent_date", today_str)
                    except Exception as e:
                        logger.warning(f"_push_signals: 寫入今日已推播旗標失敗（不影響本次已送出的報告）: {e}")
            except Exception as e:
                logger.error(f"_push_signals: 每日總結報告推播失敗: {e}", exc_info=True)
                try:
                    send_alert(f"⚠️ 每日總結報告推播失敗：{e}", "warning", guard=self._lease_guard)   # 第 9 輪 HIGH-1
                except Exception as e2:
                    logger.error(f"_push_signals: 總結報告失敗警示也送不出去: {e2}")

        time.sleep(1)
        push_failures = []
        owner_misses = []       # ★ 2026-11-09 Phase C：站主本人沒收到（即使頻道收到）
        unknowns = self._last_unknowns = []     # ★ 2026-12-02 D2
        self._notice_lost = False
        rejected = self._last_rejected = []     # 站主以外的收件人被拒收（Codex 第 5 輪 MEDIUM）
        self._last_owner_miss = owner_misses
        deliveries = self._last_deliveries = {}         # 呼叫端據此只列沒送達的那幾檔（Codex 12/05 第4輪）
        occ = self._occurrence(getattr(self, "_slot", "1630") or "1630")
        pending_left = self._last_pending = []          # 帳本仍待送的收件人（Codex R1#4）
        _aborted = False
        for sig in self._apply_notify_prefs(signals):
            label = sig.get("name") or sig.get("code") or sig.get("ticker") or "?"
            if self._lease_lost():
                logger.error("_push_signals: 推播途中失去執行權，其餘不送")
                _aborted = True
                break
            try:
                res = push_signal(sig, occurrence=occ, public_only=bool(sig.get("_public_only")),
                                  guard=self._lease_guard) or {}
                ok = bool(res.get("any_ok"))
                deliveries[sig.get("ticker")] = ok
                if res.get("rejected_non_owner"):
                    rejected.append(label)
                if res.get("pending") or res.get("ledger_error"):
                    pending_left.append(sig.get("ticker"))     # 可續送（獨立複審 R4）；unknown／rejected 為終局
                if res.get("unknown"):
                    unknowns.append(label)
                if not ok:      # ★ 2026-11-06：所有目標都沒送出（非例外，但 Telegram 沒收下）也算失敗
                    push_failures.append(label)
                    logger.error(f"_push_signals: {label} 推播未送達任何目標（any_ok=False）")
                elif res.get("owner_configured") and not res.get("owner_ok") and not res.get("owner_unknown"):
                    # 有設站主 chat 但本人沒收到——即使頻道/其他 admin 收到也要讓機主知道
                    # 站主那一份結果不明時列在「結果不明」，不算漏收（與盤前同一判定，第 8 輪 M7）
                    owner_misses.append(label)
                    logger.error("_push_signals: 站主本人有一檔未收到（其他目標已送達；明細見站主私訊與投遞紀錄）")
            except Exception as e:
                deliveries[sig.get("ticker")] = False
                push_failures.append(label)
                pending_left.append(sig.get("ticker"))          # 推播拋例外：可續送（獨立複審 R4）
                logger.error(f"_push_signals: 訊號推播失敗 {sig.get('ticker')}: {e}", exc_info=True)
            time.sleep(0.5)
        try:    # sent→delivered 對帳：只有 Telegram 真收下才標 delivered
            import shadow
            # ★ 2026-12-22 OWNER-1222-SCANNER-FLAGS：只標本次資料日的列（與 mark_sent 同一個值）。16:30 當天還沒有
            # 候選列（22:00 才寫入）→ 這裡不標任何列，由 22:00 shadow.backfill_session_marks 依同一資料日補標。
            shadow.mark_delivered(deliveries, bar_date=self._exp_bar_date)
            self._session_note_delivered(deliveries)
        except Exception as e:
            logger.warning(f"_push_signals: mark_delivered 失敗: {e}")

        if self._lease_lost():
            logger.error("_push_signals: 推播後失去執行權，不發對帳告警")
            return "error"
        if unknowns:
            self._alert_unknown(unknowns, send_alert, guard=self._lease_guard)
        if rejected:
            try:
                send_alert(self._notice_text("rejected", getattr(self, "_slot", "") or "", rejected), "warning", private=True,
                           guard=self._lease_guard)
            except Exception as e:
                logger.error(f"_push_signals: 拒收告警送不出去: {e}")
        if owner_misses:
            # 專屬告警，與 any_ok 失敗分開：這些訊號「有人收到、但你本人沒收到」。
            try:
                send_alert(
                    f"⚠️ 你本人（站主）未收到 {len(owner_misses)} 檔訊號：{'、'.join(owner_misses)}\n"
                    f"頻道或其他管理員可能已收到。請檢查是否封鎖了 bot、或 TELEGRAM_CHAT_ID 設定是否正確。",
                    "warning", private=True, guard=self._lease_guard)   # 2026-12-03 隱私：只給站主本人
            except Exception as e:
                logger.error(f"_push_signals: 站主漏收告警也送不出去: {e}")

        if push_failures:
            _fail_ok = False
            try:
                _fail_ok = send_alert(
                    f"⚠️ 今日有 {len(push_failures)} 檔訊號推播失敗：{'、'.join(push_failures)}\n"
                    f"請至網站確認這幾檔的進出場資訊",
                    "warning", private=True,   # 2026-12-03 隱私：是否「全部目標都失敗」會隨站主自選股變動
                    guard=self._lease_guard,
                ) is not False             # None＝舊介面／測試替身，視為已送
            except Exception as e:
                logger.error(f"_push_signals: 推播失敗警示本身也送不出去: {e}")
            if not _fail_ok:
                # 有訊號沒送達、失敗告警也沒人收到：回 partial，呼叫端保留對帳標記並再試列名私訊（Codex 12/05 第3輪）
                return "partial"
        if _aborted:
            return "error"
        if pending_left:
            logger.error(f"_push_signals: {len(pending_left)} 檔訊號仍有收件人待送（可重試），保留待推播標記")
            return "partial"

    def _unpushed_targets(self, signals: List[Dict], status: str) -> List[Dict]:
        """要列名通知站主的訊號：partial 只列沒送達任何對象的那幾檔（已送達的不列，也不被前 20 筆截掉）；
        其他狀態（略過、出錯）整批都沒確認推完，整批列出。"""
        if status == "partial":
            d = getattr(self, "_last_deliveries", None) or {}
            pend = set(getattr(self, "_last_pending", None) or [])
            miss = [s for s in signals if d.get(s.get("ticker")) is False or s.get("ticker") in pend]
            if miss:
                return miss
        return signals

    @staticmethod
    def _alert_unknown(labels, send_alert, guard=None):
        try:
            _gk = {"guard": guard} if guard is not None else {}
            send_alert(f"❔ {len(labels)} 檔訊號送出後沒有收到 Telegram 確認（可能已送達，也可能沒有）：{'、'.join(labels[:10])}\n"
                       "系統不會自動重送（避免重複推播）。請到網站「站主 → 投遞紀錄」確認；確定沒收到再按補發。",
                       "warning", private=True, **_gk)   # 2026-12-03 隱私：結果不明的名單含站主本人那一份
        except Exception as e:
            logger.error(f"結果不確定告警送不出去: {e}")

    def get_today_signals(self) -> List[Dict]:
        return self.signals_today

    def get_status(self) -> Dict:
        return {
            "scan_count":   self.scan_count,
            "last_scan_at": self.last_scan_at,
            "signal_count": len(self.signals_today),
            "signals":      self.signals_today,
            "is_scanning":  self.is_scanning,
        }


scanner = TWScanEngine()
