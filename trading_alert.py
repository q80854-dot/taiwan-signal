"""下單台的站主通知（2026-12-31 站主要求：成交、退回等狀況立刻通知；Telegram 沒送到就馬上改寄 Gmail；登入和重大事件一律寄 Gmail）。

- 通知先寫進資料庫才送；委託狀態改變時，通知和狀態寫在同一筆交易，程式中途重啟也不會漏。
- 一般事件：Telegram 優先，6 秒內沒確認收到就同時寄 Gmail，再不行用手機推播。
- 重大事件（解鎖、改設定、全部停止、內容不符、結果不明、全自動的每一筆）：Telegram 和 Gmail 同時送。
- 沒送到就重送，間隔逐次拉長，最多 24 小時；交易頁列出每一則走哪個管道、花幾秒、有沒有送到。
- 只送站主本人。不寫入網站的通知中心，內容也不寫進日誌。
"""
import logging
import secrets
import threading
import time
from datetime import datetime

import trading_auth as ta

logger = logging.getLogger(__name__)
CHANNELS = {"tg": "Telegram", "mail": "Gmail", "push": "手機推播"}
HEDGE = 6                                   # Telegram 超過這麼多秒沒確認，就不等了，直接寄 Gmail
BACKOFF = (10, 30, 60, 300, 900, 1800)
GIVE_UP = 86400
LEASE = 180
_DDL = """
    CREATE TABLE IF NOT EXISTS trading_alerts (
        id TEXT PRIMARY KEY, made BIGINT, title TEXT, body TEXT, major BIGINT, tg TEXT DEFAULT '', mail TEXT DEFAULT '', push TEXT DEFAULT '',
        tries BIGINT DEFAULT 0, next_at BIGINT DEFAULT 0, lease BIGINT DEFAULT 0, done BIGINT DEFAULT 0, sent_ms BIGINT
    );
    CREATE INDEX IF NOT EXISTS trading_alerts_due ON trading_alerts (done, next_at);
"""
_ready = {"ok": False}
_run = threading.Lock()
_again = threading.Event()


def _ms() -> int:
    return int(time.time() * 1000)


def ensure() -> bool:
    if not _ready["ok"]:
        try:
            with ta._store()._conn() as c:
                c.executescript(_DDL)
            _ready["ok"] = True
        except Exception as e:
            logger.error(f"trading_alert 建表失敗：{type(e).__name__}")
    return _ready["ok"]


def put(c, key: str, title: str, body: str, major: bool = False) -> None:
    """用呼叫端的連線寫一則（和委託狀態同一筆交易）。同一個 key 只會有一則。寫完、交易提交後要呼叫 kick()。"""
    c.execute("INSERT INTO trading_alerts (id, made, title, body, major) VALUES (?,?,?,?,?) ON CONFLICT (id) DO NOTHING",
              (key[:120], _ms(), title[:120], body[:1500], int(major)))


def send(title: str, body: str, major: bool = True, key: str = "") -> None:
    """馬上通知。資料庫寫不進去時直接送，不會因為這樣就不通知。"""
    key = key or "n:" + secrets.token_hex(8)
    try:
        if not ensure():
            raise RuntimeError("no table")
        with ta._store()._conn() as c:
            put(c, key, title, body, major)
        kick()
    except Exception as e:
        logger.warning(f"trading_alert 寫入失敗，改成直接送：{type(e).__name__}")
        threading.Thread(target=_direct, args=(title, body, major), daemon=True, name="desk-alert").start()


def _direct(title, body, major):
    ok = _tg(title, body) == "ok"
    if major or not ok:
        ok = _mail(title, body) == "ok" or ok
    if not ok:
        logger.error("[DESK] 通知沒有送到，資料庫也寫不進去")


# ───────── 管道：回 ok／fail／off（沒設定） ─────────

def _tg(title: str, body: str) -> str:
    import telegram_bot as tb
    if not (tb.TELEGRAM_BOT_TOKEN and tb.TELEGRAM_CHAT_ID):
        return "off"
    import delivery
    r = delivery.send_once(str(tb.TELEGRAM_CHAT_ID), f"{title}\n\n{body}", parse_mode="")
    if r.get("result") != "accepted":
        logger.warning(f"[DESK] Telegram 沒有收下通知：{r.get('result')}")
    return "ok" if r.get("result") == "accepted" else "fail"


def _mail(title: str, body: str) -> str:
    import login_watch
    to = login_watch._owner_email()
    if not (to and login_watch.mail_ready()):
        return "off"
    return "ok" if login_watch.send_mail(to, title, body) else "fail"


def _push(title: str, body: str) -> str:
    """推播只說有新通知，不放股票和金額。"""
    import webpush
    if not webpush.enabled():
        return "off"
    with webpush._conn() as c:
        rows = [dict(r) for r in c.execute("SELECT * FROM member_push WHERE sub=?", (ta._env("TRADING_OWNER_SUB"),)).fetchall()]
    rows = [r for r in rows if webpush._alive(r)]
    if not rows:
        return "off"
    note = {"title": "下單台有新通知", "body": "Telegram 和 Gmail 都沒有送到，請打開交易頁查看。", "url": "/trading"}
    return "ok" if any([webpush._post(r, note) == "ok" for r in rows]) else "fail"


def ready() -> dict:
    """各管道有沒有設定好（只看設定，不送）。"""
    import login_watch
    import telegram_bot as tb
    import webpush
    return {"tg": bool(tb.TELEGRAM_BOT_TOKEN and tb.TELEGRAM_CHAT_ID), "mail": bool(login_watch.mail_ready() and login_watch._owner_email()), "push": bool(webpush.enabled())}


def _safe(fn, *a) -> str:
    try:
        return fn(*a)
    except Exception as e:
        logger.warning(f"[DESK] 通知管道錯誤：{type(e).__name__}")
        return "fail"


def _deliver(r: dict) -> dict:
    """送一則；回傳要存的欄位。已經送到的管道不再送。"""
    st = {k: r[k] or "" for k in CHANNELS}
    title, body = r["title"], f"{r['body']}\n\n{datetime.fromtimestamp(r['made'] / 1000, ta._TPE):%m/%d %H:%M:%S}"
    box = {}
    t = None
    if st["tg"] != "ok":
        t = threading.Thread(target=lambda: box.update(tg=_safe(_tg, title, body)), daemon=True, name="desk-tg")
        t.start()
        if not r["major"]:
            t.join(HEDGE)
    if st["mail"] != "ok" and (r["major"] or box.get("tg", st["tg"]) != "ok"):
        st["mail"] = _safe(_mail, title, body)
    if t:
        t.join(25)
        st["tg"] = box.get("tg", "fail")
    if "ok" not in (st["tg"], st["mail"], st["push"]):
        st["push"] = _safe(_push, title, body)
    got = [k for k in CHANNELS if st[k] == "ok"]
    old = _ms() - r["made"] > GIVE_UP * 1000
    # 一般事件有一個管道收到就完成；重大事件要兩邊都收到（沒設定的不算），另一邊試滿 6 次還不行才放棄
    done = 1 if got and (not r["major"] or "fail" not in (st["tg"], st["mail"]) or r["tries"] + 1 >= len(BACKOFF)) else 2 if old else 0
    return {**st, "tries": r["tries"] + 1, "done": done, "lease": 0, "next_at": int(time.time()) + BACKOFF[min(r["tries"], len(BACKOFF) - 1)],
            "sent_ms": r["sent_ms"] if r["sent_ms"] is not None else (_ms() - r["made"] if got else None)}


def flush() -> int:
    """把到期還沒送完的都送一次。每則先認領再送，兩個程式同時跑也不會各送一份。"""
    if not ensure():
        return 0
    n, now = 0, int(time.time())
    with ta._store()._conn() as c:
        ids = [r["id"] for r in c.execute("SELECT id FROM trading_alerts WHERE done=0 AND next_at<=? AND lease<=? ORDER BY made LIMIT 30", (now, now)).fetchall()]
    for i in ids:
        now = int(time.time())
        if ta._exec("UPDATE trading_alerts SET lease=? WHERE id=? AND done=0 AND lease<=? AND next_at<=?", (now + LEASE, i, now, now)) != 1:
            continue
        v = _deliver(ta._one("SELECT * FROM trading_alerts WHERE id=?", (i,)))
        ta._exec("UPDATE trading_alerts SET tg=?, mail=?, push=?, tries=?, done=?, lease=?, next_at=?, sent_ms=? WHERE id=?",
                 (v["tg"], v["mail"], v["push"], v["tries"], v["done"], v["lease"], v["next_at"], v["sent_ms"], i))
        n += 1
    return n


def kick() -> None:
    """背景馬上送，不拖慢下單。"""
    _again.set()
    threading.Thread(target=_loop, daemon=True, name="desk-alert").start()


def _loop():
    while _again.is_set():
        if not _run.acquire(blocking=False):        # 已經有一個在送；它送完會再看一次旗標
            return
        try:
            _again.clear()
            flush()
        except Exception as e:
            logger.warning(f"[DESK] 通知這次沒有送完，稍後再送：{type(e).__name__}")
        finally:
            _run.release()


def recent(limit: int = 30) -> list:
    if not ensure():
        return []
    with ta._store()._conn() as c:
        rows = c.execute("SELECT made, title, body, major, tg, mail, push, tries, done, sent_ms FROM trading_alerts ORDER BY made DESC, id LIMIT ?", (limit,)).fetchall()
    return [{"t": r["made"] // 1000, "title": r["title"], "body": r["body"], "major": bool(r["major"]), "ch": {k: r[k] or "" for k in CHANNELS},
             "tries": r["tries"], "done": r["done"], "ms": r["sent_ms"]} for r in rows]


def waiting(older: int = 0) -> int:
    """還沒送到任何一個管道的有幾則（older：只算建立超過這麼多秒的）。"""
    return int(ta._one("SELECT COUNT(*) AS n FROM trading_alerts WHERE sent_ms IS NULL AND done=0 AND made<=?", (_ms() - older * 1000,))["n"]) if ensure() else 0
