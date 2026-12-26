"""把每小時健檢的結果回報給站主的 TARC 控制台（2026-12-10）。

- 只在站主於 Render 設定了 TARC_URL（https）與 TARC_INGEST_TOKEN 時才送；沒設定就什麼都不做。
- 只送「健檢結論」與異常項目的名稱，不送明細、會員資料、自選股、訊號或任何金鑰。
- 每次健檢最多 1 個請求、5 秒逾時；任何錯誤都吞掉，不影響健檢與站主 Telegram 告警。

送出內容：
- 新的異常（should_alert）→ fin_data P1，指紋 health-fail（TARC 會合併成同一件事）
- 異常持續中 → 每小時照送同一個指紋（12/26 S17：原本只送心跳，第一則沒送到的話 TARC 會一直以為正常）
- 異常解除 → health-fail 已恢復；沒送成功就記著，下一次健檢補送
- 其他 → 心跳（TARC 用來判斷「Signal 排程還在跑」；超過 3 小時沒心跳會提醒站主）
"""
from __future__ import annotations

import json
import logging
import os
import re
import urllib.error
import urllib.request
from typing import Dict, Iterable

logger = logging.getLogger(__name__)

_OPEN_KEY = "tarc_health_open"     # 已對 TARC 開過 health-fail、還沒確認「已恢復」送達

SOURCE = "taiwan-signal"
TIMEOUT = 5


def _config():
    url = os.environ.get("TARC_URL", "").strip().rstrip("/")
    token = os.environ.get("TARC_INGEST_TOKEN", "").strip()
    if not url or not token or not url.startswith("https://"):
        return None
    return url, token


def build_event(verdict, should_alert: bool, recovered: bool, fail_names: Iterable[str]) -> Dict:
    """純函式：依健檢結果決定送什麼。"""
    if verdict == "fail":
        names = [re.sub(r"[\x00-\x1f]", " ", str(n))[:30] for n in fail_names][:6]
        return {"category": "fin_data", "severity": "P1", "fingerprint": "health-fail",
                "title": f"系統健檢異常（{len(names)} 項）：" + "、".join(names),
                "cause": "Signal 每小時健檢判定 fail；明細請看站主「系統健檢」頁",
                "impact": "相關資料或功能可能不正確或沒更新；會員頁面依既有規則顯示「—」",
                "recommendation": "到 Signal 站主「系統健檢」頁看明細；Telegram 也已收到同一則告警"}
    if recovered:
        return {"category": "fin_data", "fingerprint": "health-fail", "resolved": True}
    return {"heartbeat": True}


def send(event: Dict) -> Dict:
    """送出一個事件；永不拋例外。回傳 {sent, status|reason}（不含權杖）。"""
    cfg = _config()
    if cfg is None:
        return {"sent": False, "reason": "未設定"}
    url, token = cfg
    req = urllib.request.Request(url + "/api/ingest/" + SOURCE, method="POST",
                                 data=json.dumps(event, ensure_ascii=False).encode("utf-8"),
                                 headers={"Content-Type": "application/json", "Authorization": "Bearer " + token})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            return {"sent": True, "status": r.status}
    except urllib.error.HTTPError as e:
        return {"sent": False, "status": e.code}
    except Exception as e:  # 逾時、DNS、TARC 沒開
        return {"sent": False, "reason": type(e).__name__}


def _open_flag(value=None) -> bool:
    """讀／寫「TARC 上還有未解除的異常」。資料庫讀不到時當成沒有（照原規則送），不影響健檢。"""
    try:
        from state_store import store
        if value is None:
            return bool((store.get_meta(_OPEN_KEY) or {}).get("open"))
        store.set_meta(_OPEN_KEY, {"open": bool(value)})
        return bool(value)
    except Exception as e:
        logger.warning(f"tarc_report: 狀態讀寫失敗 {type(e).__name__}")
        return bool(value)


def report_health(verdict, should_alert: bool, recovered: bool, fail_names: Iterable[str]) -> Dict:
    try:
        if _config() is None:
            return {"sent": False, "reason": "未設定"}
        opened = _open_flag()
        ev = build_event(verdict, should_alert, recovered or (opened and verdict != "fail"), fail_names)
        if verdict == "fail" and not opened:
            _open_flag(True)                    # 先記再送：送出後程序中斷，恢復時仍會補送「已恢復」
        res = send(ev)
        if ev.get("resolved"):
            _open_flag(not res.get("sent"))
        if res.get("sent") is False and res.get("reason") != "未設定":
            logger.warning(f"tarc_report: 回報 TARC 失敗 {res}")
        return res
    except Exception as e:  # 保險：回報程式自己出錯也不影響健檢
        logger.warning(f"tarc_report: {type(e).__name__}")
        return {"sent": False, "reason": type(e).__name__}
