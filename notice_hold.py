"""短時間內很多則「留意」合併成一則（2027-01-02 站主：通知要優化）。

外部來源或主機一出狀況，常常十分鐘內連發好幾則。做法：15 分鐘內前 3 則照常立刻送，之後的先記下重點，最多 10 分鐘後合成一則送出。
只合併「留意」等級，而且只限資料來源、主機、排程、備份、系統這幾類；「需要處理」、持倉、自選股、資安、掃描、推播、會員一律立刻送。
先確認原文已寫進網頁通知，才會合併 Telegram 那一則。網頁沒寫成、記不下來、或等待中的已滿 40 則，就照常立刻送：寧可多送也不漏。
"""
import html
import logging
import threading
import time
import uuid
from collections import deque

logger = logging.getLogger(__name__)
CATS = frozenset({"資料來源", "主機", "排程", "備份", "系統"})
WINDOW, FREE, WAIT, KEEP = 900.0, 3, 600.0, 40
ROOM = 2800                          # 一則合併通知的內文上限（跳脫後）；tg_layout 超過約 3,200 字會截斷，所以在這裡先分批
KEY = "notice_hold"
_LOCK = threading.Lock()
_sent: deque = deque()
_done: set = set()                   # 已送出、但資料庫那份還沒清掉的編號：不再送一次，下次寫入時一起清
_waiting = None                      # None＝還不知道（剛開機），要問一次資料庫；之後記住有沒有在等的
_looked = 0.0                        # 上次問資料庫的時間：更新版本時新舊兩邊並存，舊的那邊可能在這邊問過之後才留下通知，所以每 10 分鐘再問一次


def _load(store):
    st, raw = store.read_meta(KEY)
    if st == "error":
        raise RuntimeError("讀不到")
    return [r for r in raw if isinstance(r, list) and len(r) == 4 and r[3] not in _done] if st == "ok" and isinstance(raw, list) else []


def _take(message: str, level: str, save) -> bool:
    """這一則要不要先留著合併。True＝已記下，不用現在送。save()：把原文寫進網頁通知，成功才回 True。"""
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
            if len(rows) >= KEEP or not save():
                return False
            head = (tg_layout.split_head(message)[0] or message.split("\n", 1)[0])[:90]
            if not store.set_meta(KEY, rows + [[int(now), tg_layout.category(message), head, uuid.uuid4().hex[:12]]]):
                return False
            _done.clear()                             # 剛才整份重寫過，已送的都清掉了
            _waiting = True
            return True
        except Exception as e:
            logger.warning(f"notice_hold.take: {type(e).__name__}")
            return False


take = _take


def _batch(rows):
    """從最早的開始，取放得進一則訊息的筆數（至少一筆）。"""
    n = 1
    while n < len(rows) and len(html.escape(message(rows[:n + 1]))) <= ROOM:
        n += 1
    return rows[:n]


def flush(send, now: float = None) -> bool:
    """排程每分鐘呼叫：最早一則等滿 10 分鐘就合成一則送出。送不出去就留著下次再試。回傳這次有沒有送。"""
    global _waiting, _looked
    now = time.time() if now is None else now
    if _waiting is False and not _done and 0 <= now - _looked < WAIT:
        return False
    _looked = now
    try:
        from state_store import store
        with _LOCK:
            rows = _load(store)
            _waiting = bool(rows)
            if _done and not rows and store.set_meta(KEY, []):     # 上次送完沒清成功：補清
                _done.clear()
        if not rows or now - rows[0][0] < WAIT or not store.claim_notice("notice_hold_send", 50):
            return False
        sent = False
        while rows:                                   # 放不進一則就分幾則接著送；有一則送不出去就停，剩下的下一分鐘再試
            part = _batch(rows)
            if not send(message(part)):
                break
            sent, rows = True, rows[len(part):]
            with _LOCK:                               # 送的期間又有新的進來：依編號只拿掉已送的
                _done.update(r[3] for r in part)
                left = _load(store)
                if store.set_meta(KEY, left):
                    _done.clear()
                _waiting = bool(left)
        return sent
    except Exception as e:
        logger.warning(f"notice_hold.flush: {type(e).__name__}")
        return False


def message(rows) -> str:
    import datetime as dt
    hm = lambda t: dt.datetime.fromtimestamp(t, dt.timezone(dt.timedelta(hours=8))).strftime("%H:%M")
    by = {}
    for t, cat, head, _ in rows:
        by.setdefault((cat, head), []).append(t)
    return (f"{hm(rows[0][0])}～{hm(rows[-1][0])} 另有 {len(rows)} 則留意事項，合併通知\n"
            + "\n".join(f"• {hm(ts[0])}　{cat}　{head}" + (f"（{len(ts)} 次）" if len(ts) > 1 else "") for (cat, head), ts in by.items())
            + "\n每一則的全文在網站的通知頁。")
