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
    "mis_snapshot": ("證交所 MIS 盤中即時報價", 3,
                     "盤中快照、排行、廣度改由鉅亨／Yahoo 股市備援；持倉到價檢查改用快照備援價",
                     "通常是證交所限流，系統會自動退避重試；超過 1 小時未恢復請告訴我"),
    "vix": ("美國 VIX 波動率", 2, "情緒分數與市場環境的 VIX 欄位顯示「—」",
            "Yahoo 與 CBOE 官方兩個來源都抓不到，下一輪自動重試"),
    "taifex": ("期交所三大法人／選擇權資料", 3, "期貨籌碼、P/C 比沿用上一份（畫面標日期）",
               "OpenAPI 與網站 CSV 都失敗，下一輪自動重試"),
    "econ_us": ("美國財經日曆（FRED）", 3, "財經日曆的美國總經數據沒有列出或沿用較早的排程",
                "下一輪自動重試；畫面已標示來源抓不到"),
    "dgpa": ("人事行政總處停班查詢", 2, "颱風等臨時休市無法自動判定",
             "11:00 起仍會用官方行情核對；遇颱風天請自行確認證交所是否停止交易"),
}

_lock = threading.Lock()
_state: dict = {}     # key -> {"fails": int, "alerted": bool, "since": float|None, "last": str}


def outcome(key: str, ok: bool, detail: str = "") -> None:
    """回報一次結果。ok=False 連續達門檻 → 通知站主一次；之後第一次 ok=True → 通知已恢復。失敗不拋出。"""
    try:
        meta = CATALOG.get(key)
        if not meta:
            return
        name, th, impact, action = meta
        send = None
        with _lock:
            st = _state.setdefault(key, {"fails": 0, "alerted": False, "since": None, "last": ""})
            if ok:
                if st["alerted"]:
                    send = ("ok", f"✅ {name}已恢復正常（先前連續 {st['fails']} 次失敗）")
                st.update(fails=0, alerted=False, since=None, last="")
            else:
                st["fails"] += 1
                st["since"] = st["since"] or time.time()
                st["last"] = str(detail or "")[:120]
                if st["fails"] >= th and not st["alerted"]:
                    st["alerted"] = True
                    since = datetime.fromtimestamp(st["since"], _TPE).strftime("%H:%M")
                    send = ("bad", f"⚠️ {name}連續 {st['fails']} 次失敗（{since} 起）"
                                   + (f"\n最近一次：{st['last']}" if st["last"] else "")
                                   + f"\n影響：{impact}\n處置：{action}")
        if send:
            _notify(key, *send)
    except Exception as e:
        logger.warning(f"source_watch.outcome({key}): {type(e).__name__}")


def _notify(key: str, kind: str, text: str) -> None:
    try:
        import scheduled_jobs
        if kind == "bad":
            scheduled_jobs._alert_once(f"srcwatch:{key}", text, "warning", ttl_sec=6 * 3600, private=True)
        else:
            scheduled_jobs._notify_owner(text, "info", private=True)
    except Exception as e:
        logger.warning(f"source_watch 通知失敗（{key}）：{type(e).__name__}")


def status() -> dict:
    """目前各來源的連續失敗次數（站主維運用）。"""
    with _lock:
        return {k: {"name": CATALOG[k][0], "fails": v["fails"], "alerted": v["alerted"]}
                for k, v in _state.items() if k in CATALOG}


def _reset_for_tests() -> None:
    with _lock:
        _state.clear()
