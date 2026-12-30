"""資料來源「連續失敗」告警（2026-12-17 站主核准）。

source_health.py 只看「連線本身」（主機連不連得上）。以下這類「連得上、但結果是失敗」的情況它看不到，
12/17 日誌稽核時都靜默發生，沒有任何告警：
- 證交所 MIS 回 200，但整批 0 檔今日報價（12/17 幾乎整天如此）；
- 盤前／盤後 AI 報告連續好幾份都退回規則版（12/15～12/17 連 5 份）；
- VIX 兩個來源都失敗、期交所籌碼抓不到、美國財經日曆抓不到、人事行政總處停班查詢失敗。

做法：各工作在結束時回報一次結果（outcome(key, ok, detail)）。同一個 key 連續失敗達門檻就通知站主一次
（Telegram／網頁通知中心，只給站主），之後恢復成功時再通知一次「已恢復」。
- 只存記憶體（服務重啟後重新計數；部署本身不會因此誤報）。
- 通知內容只寫影響與系統已做的處置，不含金鑰、網址、內部錯誤字串。
"""
import logging
import threading
import time
from datetime import datetime, timedelta, timezone

logger = logging.getLogger(__name__)
_TPE = timezone(timedelta(hours=8))

# key → (名稱, 連續幾次失敗才通知, 影響, 系統已做的處置／你可以做的事)
CATALOG = {
    "ai_report": ("盤前／盤後 AI 報告", 2,
                  "報告只有規則版摘要（數字照常，沒有 AI 解讀）",
                  "每份報告在推播期限前會自動重試 AI；Gemini 忙線或逾時時，若在 Render 設定 GROQ_API_KEY，會多一家可以接手"),
    # 2026-12-24：改看使用者實際拿到的資料（MIS＋已核對的備援合計涵蓋率低於五成），MIS 單獨不足但備援補上時不通知
    "mis_snapshot": ("盤中即時報價（證交所 MIS＋備援合計）", 3,
                     "超過一半股票沒有今天的盤中報價：盤中快照、排行、廣度標示「部分資料」，到價提醒與持倉檢查可能延遲",
                     "MIS 與富果／鉅亨／Yahoo 備援都不足，系統會自動退避重試；超過 30 分鐘未恢復，請到抓取監控查看原因"),
    "vix": ("美國 VIX 波動率", 2, "情緒分數與市場環境的 VIX 欄位顯示「—」",
            "Yahoo 與 CBOE 官方兩個來源都抓不到，下一輪自動重試"),
    "taifex": ("期交所三大法人／選擇權資料", 3, "期貨籌碼、P/C 比沿用上一份（畫面標日期）",
               "OpenAPI 與網站 CSV 都失敗，下一輪自動重試"),
    "econ_us": ("美國財經日曆（FRED）", 3, "美國數據的公布日期改用官方年度日程與上次取得的排程，數字改用原始發布機關；初領、續領失業金與 ADP 沒有備援，沿用上次的數字",
                "其他美國數據已改向普查局、聯準會原始檔取得；下一輪自動重試 FRED"),
    "dgpa": ("人事行政總處停班查詢", 2, "颱風等臨時休市無法自動判定",
             "11:00 起仍會用官方行情核對；遇颱風天請自行確認證交所是否停止交易"),
    "db_bars": ("K 棒寫入資料庫", 5, "新的日 K 沒有存進資料庫，圖表與掃描可能用到較舊的 K 棒",
                "之後每次抓取都會再寫入；超過 30 分鐘未恢復請查看 Render 的資料庫狀態"),
}

# 恢復要連續成功幾次才算（預設 1）。MIS 時有時無的日子，避免「已恢復」與失敗告警交替洗版（12/17 審查）。
_RECOVER_N = {"mis_snapshot": 3}

_lock = threading.Lock()
_state: dict = {}     # key -> {"fails", "oks", "alerted", "tried", "since", "last"}


def _new_state() -> dict:
    return {"fails": 0, "oks": 0, "alerted": False, "tried": False, "since": None, "last": ""}


def _since_text(ts: float) -> str:
    d = datetime.fromtimestamp(ts, _TPE)
    today = datetime.now(_TPE).date()
    return d.strftime("%H:%M") if d.date() == today else f"{d.month}/{d.day} {d:%H:%M}"


def outcome(key: str, ok: bool, detail: str = "") -> None:
    """回報一次結果。ok=False 連續達門檻 → 通知站主一次；已通知過的，連續成功 _RECOVER_N 次 → 通知已恢復。失敗不拋出。
    「已通知」以實際送出為準：6 小時去重擋下的不算，之後也不會發「已恢復」（12/17 審查：避免只收到恢復、收不到故障）。"""
    try:
        meta = CATALOG.get(key)
        if not meta:
            return
        name, th, impact, action = meta
        act = None
        with _lock:
            st = _state.setdefault(key, _new_state())
            if ok:
                if st["alerted"]:
                    st["oks"] += 1
                    if st["oks"] >= _RECOVER_N.get(key, 1):
                        act = ("ok", f"✅ {name}已恢復正常（先前連續 {st['fails']} 次失敗）")
                        _state[key] = _new_state()
                else:
                    _state[key] = _new_state()
            else:
                st["oks"] = 0
                st["fails"] += 1
                st["since"] = st["since"] or time.time()
                st["last"] = str(detail or "")[:120]
                if st["fails"] >= th and not st["alerted"] and not st["tried"]:
                    st["tried"] = True
                    act = ("bad", f"⚠️ {name}連續 {st['fails']} 次失敗（{_since_text(st['since'])} 起）"
                                  + (f"\n最近一次：{st['last']}" if st["last"] else "")
                                  + f"\n影響：{impact}\n處置：{action}")
        if act:
            sent = _notify(key, *act)
            if act[0] == "bad" and sent:
                with _lock:
                    st = _state.get(key)
                    if st and st["tried"]:
                        st["alerted"] = True
    except Exception as e:
        logger.warning(f"source_watch.outcome({key}): {type(e).__name__}")


def _notify(key: str, kind: str, text: str) -> bool:
    try:
        import scheduled_jobs
        if kind == "bad":
            return bool(scheduled_jobs._alert_once(f"srcwatch:{key}", text, "warning", ttl_sec=6 * 3600, private=True))
        scheduled_jobs._notify_owner(text, "info", private=True)
        try:                     # 已恢復：釋放 6 小時去重，下一次真的再壞掉時才通知得到
            from state_store import store
            store.release_notice(f"alert:srcwatch:{key}")
        except Exception as e:
            logger.warning(f"source_watch 釋放去重失敗（{key}）：{type(e).__name__}")
        return True
    except Exception as e:
        logger.warning(f"source_watch 通知失敗（{key}）：{type(e).__name__}")
        return False


def status() -> dict:
    """目前各來源的連續失敗次數（站主維運用）。"""
    with _lock:
        return {k: {"name": CATALOG[k][0], "fails": v["fails"], "alerted": v["alerted"]}
                for k, v in _state.items() if k in CATALOG}


def _reset_for_tests() -> None:
    with _lock:
        _state.clear()
