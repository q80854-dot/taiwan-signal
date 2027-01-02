"""短時間內很多則「留意」合併成一則（2027-01-02 站主：通知要優化）。

外部來源或主機一出狀況，常常十分鐘內連發好幾則。做法：15 分鐘內前 3 則照常立刻送，之後的先記下重點，最多 10 分鐘後合成一則送出。
只合併「留意」等級，而且只限資料來源、主機、排程、備份、系統這幾類；「需要處理」、持倉、自選股、資安、掃描、推播、會員一律立刻送。
每一則原文照樣寫進網頁通知，合併的只是 Telegram。記不下來（資料庫讀寫失敗）就照常立刻送，寧可多送也不漏。
"""
import logging
import threading
import time
from collections import deque

logger = logging.getLogger(__name__)
CATS = frozenset({"資料來源", "主機", "排程", "備份", "系統"})
WINDOW, FREE, WAIT, KEEP = 900.0, 3, 600.0, 40
KEY = "notice_hold"
_LOCK = threading.Lock()
_sent: deque = deque()
_waiting = None                      # None＝還不知道（剛開機），要問一次資料庫；之後記住有沒有在等的


def _load(store):
    st, raw = store.read_meta(KEY)
    if st == "error":
        raise RuntimeError("讀不到")
    return [r for r in raw if isinstance(r, list) and len(r) == 3] if st == "ok" and isinstance(raw, list) else []


def _take(message: str, level: str) -> bool:
    """這一則要不要先留著合併。True＝已記下，不用現在送。"""
    global _waiting
    import tg_layout
    if level != "warning" or tg_layout.category(message) not in CATS:
        return False
    now = time.time()
    with _LOCK:
        while _sent and now - _sent[0] > WINDOW:
            _sent.popleft()
        if len(_sent) < FREE:
            _sent.append(now)
            return False
        try:
            from state_store import store
            rows = _load(store)
            head = (tg_layout.split_head(message)[0] or message.split("\n", 1)[0])[:90]
            if not store.set_meta(KEY, (rows + [[int(now), tg_layout.category(message), head]])[-KEEP:]):
                return False
            _waiting = True
            return True
        except Exception as e:
            logger.warning(f"notice_hold.take: {type(e).__name__}")
            return False


take = _take


def flush(send, now: float = None) -> bool:
    """排程每分鐘呼叫：最早一則等滿 10 分鐘就合成一則送出。送不出去就留著下次再試。回傳這次有沒有送。"""
    global _waiting
    if _waiting is False:
        return False
    now = time.time() if now is None else now
    try:
        from state_store import store
        with _LOCK:
            rows = _load(store)
            _waiting = bool(rows)
        if not rows or now - rows[0][0] < WAIT or not store.claim_notice("notice_hold_send", 50):
            return False
        if not send(message(rows)):
            return False
        with _LOCK:                                   # 送的期間又有新的進來：只拿掉已送的
            left = [r for r in _load(store) if r not in rows]
            store.set_meta(KEY, left)
            _waiting = bool(left)
        return True
    except Exception as e:
        logger.warning(f"notice_hold.flush: {type(e).__name__}")
        return False


def message(rows) -> str:
    import datetime as dt
    hm = lambda t: dt.datetime.fromtimestamp(t, dt.timezone(dt.timedelta(hours=8))).strftime("%H:%M")
    by = {}
    for t, cat, head in rows:
        by.setdefault((cat, head), []).append(t)
    return (f"{hm(rows[0][0])}～{hm(rows[-1][0])} 另有 {len(rows)} 則留意事項，合併通知\n"
            + "\n".join(f"• {hm(ts[0])}　{cat}　{head}" + (f"（{len(ts)} 次）" if len(ts) > 1 else "") for (cat, head), ts in by.items())
            + "\n每一則的全文在網站的通知頁。")
