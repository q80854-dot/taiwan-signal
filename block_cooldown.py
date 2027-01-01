"""被站方擋下（安全驗證頁、拒絕連線）後要停多久再試（2026-12-27 站主決定 A4）。

原本一律停 6 小時：站方只擋一下子時，也要等 6 小時才發現已經恢復。改為 30 分鐘起跳、連續被擋逐次加倍，最長 6 小時；
抓成功一次就歸零。只決定「多久後再用同樣誠實的方式試一次」，不換身分、不繞過驗證。
狀態存在呼叫端的 dict：until（這個時間前不再試）、since（這一輪從何時開始被擋）、n（連續被擋幾次）。
"""
import logging
import threading
import time
from typing import Dict

logger = logging.getLogger(__name__)
BASE = 30 * 60
MAX = 6 * 3600
_loading = threading.Lock()
RETRY = 30                   # 讀不到資料庫時，隔這麼久再讀一次
FORGET = 24 * 3600           # 冷卻過後這麼久都沒有再試，下次被擋重新從 30 分鐘算起


def secs(n: int) -> int:
    """連續第 n 次被擋要停幾秒（1→30 分、2→1 小時、3→2 小時、4→4 小時、5 次以上→6 小時）。"""
    return min(MAX, BASE * 2 ** min(max(int(n), 1) - 1, 10))


def label(sec: int) -> str:
    return f"{sec // 3600} 小時" if sec >= 3600 else f"{sec // 60} 分鐘"


def load(st: Dict, key: str) -> None:
    """重啟後讀回上次的冷卻（每個程序一次），免得每次部署都重打一次對方網站。
    同時進來的等第一個讀完；讀不到就先當作沒有，30 秒後再讀（1/1 審查：原本讀失敗一次就整天不再讀）。"""
    if st.get("loaded"):
        return
    with _loading:
        if not st.get("loaded") and time.monotonic() >= st.get("retry", 0):
            _load(st, key)


def _load(st: Dict, key: str) -> None:
    try:
        from state_store import store
        s, v = store.read_meta(key)
        if s == "error":
            st["retry"] = time.monotonic() + RETRY
            return
        st["loaded"] = True
        if (st.get("until") or 0) > time.time():       # 這段期間又被擋過：用剛登記的
            return
        now = time.time()
        if not isinstance(v, dict) or not isinstance(v.get("until"), (int, float)) or not v["until"]:
            return
        if now < v["until"] <= now + MAX:
            st.update(until=float(v["until"]), since=v.get("since"), n=int(v.get("n") or 1))
        elif now - FORGET < v["until"] <= now:       # 冷卻剛過：可以試了，但再被擋要接著加長
            st.update(until=float(v["until"]), since=v.get("since"), n=int(v.get("n") or 1))   # until 留著，才算得出隔了多久
    except Exception as e:
        st["retry"] = time.monotonic() + RETRY
        logger.info(f"block_cooldown 讀取 {key}：{type(e).__name__}")


def _save(st: Dict, key: str) -> None:
    try:
        from state_store import store
        store.set_meta(key, {k: st.get(k) for k in ("until", "since", "n")})
    except Exception as e:
        logger.info(f"block_cooldown 寫入 {key}：{type(e).__name__}")


def hit(st: Dict, key: str) -> int:
    """這次被擋了：登記並回傳要停幾秒。"""
    now = time.time()
    if st.get("until") and now - st["until"] > FORGET:
        st.update(n=0, since=None)
    st["n"] = int(st.get("n") or 0) + 1
    st["since"] = st.get("since") or now
    wait = secs(st["n"])
    st["until"] = now + wait
    _save(st, key)
    return wait


def clear(st: Dict, key: str) -> None:
    """正常回應：清掉紀錄（含資料庫裡的）。本來就沒有紀錄時不寫資料庫。"""
    if st.get("until") or st.get("since") or st.get("n"):
        st.update(until=0.0, since=None, n=0)
        _save(st, key)
