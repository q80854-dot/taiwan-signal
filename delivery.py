"""推播投遞帳本（2026-12-02，依 Codex 實作規劃 D1：docs/research/codex/codex_20261202_impl_plan_v1_answer.md 第 1 章）。

目的：每一則正式訊息對每一位收件人「最多被 Telegram 接受一次」，並且每次嘗試的結果都留下紀錄。
  · 唯一鍵 (occurrence_key, message_kind, subject_key, recipient_key)：
      occurrence_key＝台北場次（例：2026-12-03:final），message_kind＝訊息種類（signal、premarket_summary…），
      subject_key＝業務身分（訊號：完整代號:方向），recipient_key＝正規化後的 chat（數字 ID 或 @頻道）。
  · 狀態：pending → sending → accepted／rejected／retryable／unknown。
      accepted   Telegram 回 200（只代表 Telegram 收下請求）
      rejected   明確永久拒絕（4xx，例如 chat not found、bot 被封鎖）
      retryable  明確沒送出、可安全再試（429 限流、連線根本沒建立）
      unknown    可能已送出但沒拿到確認（讀取逾時、連線中斷、5xx、程序死在送出與寫回之間）
  · 回應遺失時的取捨（站主 2026-12-02 知悉）：**寧可可能漏發，不自動重送**——unknown 不自動重試，
    在站主頁顯示，由站主確認後手動補發（留下關聯）。
  · 搶占：送出前以條件更新把 pending／retryable 改成 sending 並帶本次 attempt token，只有搶到的那一台會送；
    結果只寫回同一個 token，舊實例遲到的寫回不會覆蓋。

D1 只提供帳本、單次傳輸、收件人解析與查詢；正式推播仍走 telegram_bot 舊路徑，D2 才切換。
"""
import hashlib
import logging
import time
import uuid
from datetime import datetime, timezone
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)

STATUSES = ("pending", "sending", "accepted", "rejected", "retryable", "unknown")
SENDING_STALE_SEC = 600          # sending 超過 10 分鐘沒寫回＝程序可能死在送出與寫回之間 → unknown
MAX_429_RETRIES = 3
_ready = False


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def ensure_table():
    global _ready
    if _ready:
        return
    from state_store import store, USE_PG
    idt = "SERIAL PRIMARY KEY" if USE_PG else "INTEGER PRIMARY KEY AUTOINCREMENT"
    with store._conn() as conn:
        conn.execute(f"""CREATE TABLE IF NOT EXISTS notification_deliveries (
            id {idt},
            occurrence_key TEXT NOT NULL, message_kind TEXT NOT NULL, subject_key TEXT NOT NULL,
            recipient_key TEXT NOT NULL, roles TEXT, status TEXT NOT NULL, attempt_token TEXT,
            attempts INTEGER DEFAULT 0, message_id TEXT, error TEXT, text_hash TEXT, ref TEXT, body TEXT,
            resend_of INTEGER, created_at TEXT, updated_at TEXT,
            UNIQUE (occurrence_key, message_kind, subject_key, recipient_key))""")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_nd_occ ON notification_deliveries(occurrence_key)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_nd_status ON notification_deliveries(status)")
    ok = True
    for col in ("body TEXT", "resend_of INTEGER"):          # 舊表補欄位（各自一個交易，失敗不影響其他）
        try:
            with store._conn() as conn:
                if USE_PG:
                    conn.execute(f"ALTER TABLE notification_deliveries ADD COLUMN IF NOT EXISTS {col}")
                else:
                    cols = {dict(r)["name"] for r in conn.execute("PRAGMA table_info(notification_deliveries)").fetchall()}
                    if col.split()[0] not in cols:
                        conn.execute(f"ALTER TABLE notification_deliveries ADD COLUMN {col}")
        except Exception as e:
            ok = False
            logger.warning(f"notification_deliveries 補欄位 {col}: {e}")
    # 12/06 二審 #5：補欄位有任何一個失敗就不標記完成，下次呼叫再試（不讓程序以為欄位已在）
    _ready = ok


def has_column(col: str) -> bool:
    """notification_deliveries 目前是否有這個欄位（12/06 二審 #5：管理頁查詢用到 resend_of 前先確認，舊表缺欄位時降級）。"""
    from state_store import store, USE_PG
    try:
        with store._conn() as conn:
            if USE_PG:
                r = conn.execute("SELECT 1 FROM information_schema.columns WHERE table_name='notification_deliveries' "
                                 "AND column_name=?", (col,)).fetchone()
                return bool(r)
            cols = {dict(r)["name"] for r in conn.execute("PRAGMA table_info(notification_deliveries)").fetchall()}
            return col in cols
    except Exception:
        return False


# ───────── 收件人 ─────────
def normalize_chat(chat) -> Optional[str]:
    s = str(chat or "").strip()
    if not s:
        return None
    if s.startswith("@"):
        return "@" + s[1:].lower()
    return s


def resolve_signal_recipients() -> List[Dict]:
    """與 telegram_bot.push_signal 相同的規則：頻道優先，無頻道則依訂閱名單；另加管理員與站主。
    依正規化後的 chat 去重並保留角色集合（站主同時是管理員也只送一次）。"""
    import telegram_bot as tb
    subs = tb._load_subscribers()
    out: Dict[str, set] = {}

    def add(chat, role):
        k = normalize_chat(chat)
        if k:
            out.setdefault(k, set()).add(role)
    if not tb.owner_only():          # 2026-12-03 使用者：Telegram 只給站主，不送頻道與訂閱者
        if tb.TELEGRAM_FREE_CHANNEL:
            add(tb.TELEGRAM_FREE_CHANNEL, "free_channel")
        else:
            for c in subs.get("free", []):
                add(c, "free")
        if tb.TELEGRAM_PAID_CHANNEL:
            add(tb.TELEGRAM_PAID_CHANNEL, "paid_channel")
        else:
            for c in subs.get("paid", []):
                add(c, "paid")
    for c in subs.get("admin", []):
        add(c, "admin")
    if tb.TELEGRAM_CHAT_ID:
        add(tb.TELEGRAM_CHAT_ID, "owner")
    return [{"recipient_key": k, "roles": sorted(v)} for k, v in out.items()]


# ───────── 單次傳輸（不重試、不去重；分類結果）─────────
def _exc_chain(e):
    """例外本身＋其 __cause__／__context__／args 裡的例外＋urllib3 MaxRetryError.reason（去重）。"""
    seen, stack = set(), [e]
    while stack:
        x = stack.pop()
        if x is None or id(x) in seen or not isinstance(x, BaseException):
            continue
        seen.add(id(x))
        yield x
        stack.extend([getattr(x, "reason", None), x.__cause__, x.__context__])
        stack.extend(a for a in getattr(x, "args", ()) if isinstance(a, BaseException))


def _ssl_cert_failure(e) -> bool:
    """憑證驗證失敗（ssl.SSLCertVerificationError）＝握手就失敗，請求內容不可能已送到 Telegram。"""
    import ssl
    return any(isinstance(x, ssl.SSLCertVerificationError) for x in _exc_chain(e))


def _ssl_root_name(e) -> str:
    """回傳例外鏈中最底層 ssl 例外的型別名稱（沒有就用最外層型別）。"""
    import ssl
    names = [type(x).__name__ for x in _exc_chain(e) if isinstance(x, ssl.SSLError)]
    return names[-1] if names else type(e).__name__


def _never_connected(e) -> bool:
    """依底層例外型別判斷「連線根本沒建立」（DNS 解析失敗、連線被拒），不靠錯誤字串（12/06 Codex 審查）。
    requests 的 ConnectionError 包著 urllib3 的 MaxRetryError，其 reason 才是真正的原因。"""
    try:
        from urllib3.exceptions import MaxRetryError, NewConnectionError    # NameResolutionError 是其子類別
    except Exception:
        return False
    seen, stack = set(), [e]
    while stack:
        x = stack.pop()
        if x is None or id(x) in seen:
            continue
        seen.add(id(x))
        if isinstance(x, (NewConnectionError, ConnectionRefusedError)):
            return True
        if isinstance(x, MaxRetryError):
            stack.append(x.reason)
        stack.extend(a for a in getattr(x, "args", ()) if isinstance(a, BaseException))
        stack.append(getattr(x, "__cause__", None))
    return False


def send_once(chat_id: str, text: str, parse_mode: str = "HTML") -> Dict:
    import requests
    import telegram_bot as tb
    if not tb.TELEGRAM_BOT_TOKEN:
        return {"result": "rejected", "error": "no_token"}
    try:
        r = requests.post(f"{tb.BASE_URL}/sendMessage",
                          json={"chat_id": str(chat_id), "text": text, "disable_web_page_preview": True,
                                **({"parse_mode": parse_mode} if parse_mode else {})},
                          timeout=(5, 15))
    except requests.exceptions.ConnectTimeout:
        return {"result": "retryable", "error": "connect_timeout"}          # 連線沒建立＝確定沒送出
    except requests.exceptions.SSLError as e:
        # 12/06 二審 #6：保留底層例外型別；憑證驗證失敗發生在 TLS 握手階段（請求尚未送出），另外標記
        if _ssl_cert_failure(e):
            return {"result": "retryable", "error": f"ssl_cert:{_ssl_root_name(e)}"}
        # 其他 TLS 錯誤可能發生在請求已送出、讀回應時（例如 SSLEOFError）：可能已送達，記 unknown、不自動重送
        # （P0 租約 Codex 第 5 輪 HIGH：原本記 retryable，08:55 續做會依帳本再送一次）
        return {"result": "unknown", "error": f"ssl:{_ssl_root_name(e)}"}
    except requests.exceptions.ConnectionError as e:
        # 12/06 系統檢查：DNS 解析失敗、連線被拒＝連線根本沒建立，確定沒送出，可安全重試；
        # 其餘連線錯誤（中途斷線等）可能已送出，維持 unknown 不自動重送。
        if not isinstance(e, requests.exceptions.ReadTimeout) and _never_connected(e):
            return {"result": "retryable", "error": "connect_failed"}
        return {"result": "unknown", "error": type(e).__name__}             # 可能已送出
    except requests.exceptions.ReadTimeout as e:
        return {"result": "unknown", "error": type(e).__name__}             # 可能已送出
    except Exception as e:
        return {"result": "unknown", "error": type(e).__name__}
    if r.status_code == 200:
        mid = None
        try:
            mid = str(((r.json() or {}).get("result") or {}).get("message_id") or "") or None
        except Exception:
            pass
        return {"result": "accepted", "message_id": mid}
    if r.status_code == 429:
        try:
            ra = int((r.json() or {}).get("parameters", {}).get("retry_after", 3))
        except Exception:
            ra = 3
        return {"result": "retryable", "retry_after": min(max(ra, 1), 30), "error": "429"}
    if r.status_code >= 500:
        return {"result": "unknown", "error": f"http_{r.status_code}"}
    try:
        desc = str((r.json() or {}).get("description") or "")[:200]
    except Exception:
        desc = ""
    return {"result": "rejected", "error": f"http_{r.status_code}:{desc}"}


def send_once_report(chat_id: str, text: str, parse_mode: str = "HTML") -> Dict:
    """站主報告專用的傳輸分類（12/06 複審 #7）：SSL 錯誤可能發生在請求已送出之後（讀回應時 TLS 中斷），
    無法判斷是否送達，對報告歸為 unknown（不自動重送、只告警）；唯憑證驗證失敗（握手階段）確定沒送出，仍 retryable。確定沒送出的（連線逾時、連線根本沒建立、429）
    仍是 retryable。正式訊號沿用 send_once，分類不變。"""
    res = send_once(chat_id, text, parse_mode)
    # 12/06 二審 #6：憑證驗證失敗（error 以 ssl_cert: 開頭）是握手階段失敗、確定沒送出，維持 retryable；其他 SSL 中斷 → unknown
    if res.get("result") == "retryable" and str(res.get("error") or "").startswith("ssl:"):
        return {"result": "unknown", "error": res.get("error")}
    return res


# ───────── 帳本操作 ─────────
def _row(conn, key):
    return conn.execute("SELECT * FROM notification_deliveries WHERE occurrence_key=? AND message_kind=? "
                        "AND subject_key=? AND recipient_key=?", key).fetchone()


def body_for(text: str, rc: Dict, text_for=None) -> str:
    """2026-12-03（全站檢視）：同一則訊息可依收件人角色給不同內容（公開頻道不含站主倉位）。沒給 text_for 就全部同一份。"""
    if text_for is None:
        return text
    try:
        return text_for(list(rc.get("roles") or []))
    except Exception:
        return text


_INSERT_PENDING = (
    "INSERT INTO notification_deliveries (occurrence_key, message_kind, subject_key, recipient_key, roles, "
    "status, attempts, text_hash, ref, body, resend_of, created_at, updated_at) "
    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?) "
    "ON CONFLICT (occurrence_key, message_kind, subject_key, recipient_key) DO NOTHING")


def _insert_pending(conn, occurrence_key, message_kind, subject_key, rc, body, ref, resend_of) -> int:
    th = hashlib.sha256(body.encode("utf-8")).hexdigest()[:16]
    cur = conn.execute(_INSERT_PENDING,
                       (occurrence_key, message_kind, subject_key, rc["recipient_key"], ",".join(rc.get("roles") or []),
                        "pending", 0, th, ref, body, resend_of, _now(), _now()))
    return 1 if (cur.rowcount or 0) > 0 else 0


def plan(occurrence_key: str, message_kind: str, subject_key: str, text: str, recipients: List[Dict],
         ref: Optional[str] = None, resend_of: Optional[int] = None, text_for=None) -> int:
    """建立 pending 列（已存在的不動）。回傳新建筆數。每位收件人存自己那一份內容（補發時照原樣送）。"""
    ensure_table()
    from state_store import store
    n = 0
    with store._conn() as conn:
        for rc in recipients:
            n += _insert_pending(conn, occurrence_key, message_kind, subject_key, rc, body_for(text, rc, text_for),
                                 ref, resend_of)
    return n


def plan_batch(items: List[Dict], extra=None) -> int:
    """批次版 plan（W10b 設計 3.2）：items 每筆 {occurrence_key, message_kind, subject_key, recipient, body, ref}。
    全部列與 extra(conn)（例如把報告閘門標成 started）在同一個交易內寫入；任何一步失敗整批回滾並丟出例外，
    不會留下半份清單。已存在的列不動。回傳新建筆數。"""
    ensure_table()
    from state_store import store
    with store._conn() as conn:
        n = insert_items(conn, items)
        if extra is not None:
            extra(conn)
    return n


def insert_items(conn, items: List[Dict]) -> int:
    """在呼叫端的交易內寫入 pending 列（plan_batch、報告閘門的同一交易用）。呼叫前須已 ensure_table。"""
    return sum(_insert_pending(conn, it["occurrence_key"], it["message_kind"], it["subject_key"], it["recipient"],
                               it["body"], it.get("ref"), None) for it in items)


def rows_for(occurrence_key: str, message_kind: str) -> List[Dict]:
    """投遞工作內部用（W10b 重試）：含完整收件人與內文，依 id 排序。不可給站主頁或寫進日誌（站主頁用 recent）。"""
    ensure_table()
    from state_store import store
    with store._conn() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT * FROM notification_deliveries WHERE occurrence_key=? AND message_kind=? ORDER BY id",
            (occurrence_key, message_kind)).fetchall()]


_snap_ready = False


def ensure_report_snapshots():
    """W10b 站主報告的不可變投遞快照表。12/06 複審 #4：不放進共用的 ensure_table（正式訊號也走那裡），
    只在 REPORT_DELIVERY_LEDGER=1 時由啟動流程（app.setup_scheduler）與報告帳本路徑呼叫。"""
    global _snap_ready
    if _snap_ready:
        return
    from state_store import store
    with store._conn() as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS report_snapshots (k TEXT PRIMARY KEY, body TEXT, created_at TEXT)")
    _snap_ready = True


def save_snapshot(k: str, body: str) -> bool:
    """不可變的投遞快照（W10b 設計 3.2）：同一個鍵只寫第一次，之後不覆寫。回傳是否新寫入；資料庫錯誤丟出例外。"""
    ensure_report_snapshots()
    from state_store import store
    with store._conn() as conn:
        cur = conn.execute("INSERT INTO report_snapshots (k, body, created_at) VALUES (?,?,?) ON CONFLICT (k) DO NOTHING",
                           (k, body, _now()))
        return (cur.rowcount or 0) > 0


def get_snapshot(k: str) -> Optional[str]:
    ensure_report_snapshots()
    from state_store import store
    with store._conn() as conn:
        r = conn.execute("SELECT body FROM report_snapshots WHERE k=?", (k,)).fetchone()
    return dict(r)["body"] if r else None


def _claim(key, tok: Optional[str] = None) -> Optional[str]:
    """pending／retryable → sending（帶 token，error='claimed'＝已認領、尚未傳輸）；搶不到回 None。
    tok 由呼叫端先產生：認領的提交結果不明（例外）時，呼叫端可用同一個 token 還原（P0 租約 Codex 第 6 輪 HIGH）。"""
    from state_store import store
    tok = tok or uuid.uuid4().hex
    with store._conn() as conn:
        # 舊版程式（滾動部署期間）可能把 TLS 中斷記成 retryable＋ssl:…——請求可能已送出，不得再認領重送，
        # 先轉成 unknown（P0 租約 Codex 第 6 輪 HIGH）；認領條件也排除這種列，兩道一起擋。
        conn.execute("UPDATE notification_deliveries SET status='unknown', updated_at=? WHERE occurrence_key=? AND "
                     "message_kind=? AND subject_key=? AND recipient_key=? AND status='retryable' AND "
                     "substr(COALESCE(error,''),1,4)='ssl:'", (_now(),) + tuple(key))
        cur = conn.execute("UPDATE notification_deliveries SET status='sending', attempt_token=?, error='claimed', "
                           "attempts=attempts+1, updated_at=? WHERE occurrence_key=? AND message_kind=? AND "
                           "subject_key=? AND recipient_key=? AND status IN ('pending','retryable') AND "
                           "NOT (status='retryable' AND substr(COALESCE(error,''),1,4)='ssl:')",
                           (tok, _now()) + tuple(key))
        return tok if (cur.rowcount or 0) > 0 else None


def _mark_tx(key, tok) -> bool:
    """真正傳輸前把這列標成「傳輸中」（error='transmitting'）。寫不進去（被回收、資料庫錯誤）就不得傳輸。
    之後逾時的 sending 列才會被當成結果不明；停在 'claimed' 的列確定沒送出，逾時可回收重送。"""
    from state_store import store
    with store._conn() as conn:
        cur = conn.execute("UPDATE notification_deliveries SET error='transmitting', updated_at=? WHERE occurrence_key=? "
                           "AND message_kind=? AND subject_key=? AND recipient_key=? AND attempt_token=? AND status='sending'",
                           (_now(),) + tuple(key) + (tok,))
        return (cur.rowcount or 0) > 0


def _unclaim(key, tok, why: str = "deadline_before_send"):
    """搶到發送權但還沒傳輸就放棄（例如已過期限、失去執行權）：sending → retryable（確定沒送出），attempts 不計這次。"""
    from state_store import store
    with store._conn() as conn:
        conn.execute("UPDATE notification_deliveries SET status='retryable', attempts=attempts-1, error=?, updated_at=? "
                     "WHERE occurrence_key=? AND message_kind=? AND subject_key=? AND recipient_key=? "
                     "AND attempt_token=? AND status='sending'", (why, _now()) + tuple(key) + (tok,))


def _finish(key, tok, res: Dict):
    from state_store import store
    with store._conn() as conn:
        conn.execute("UPDATE notification_deliveries SET status=?, message_id=COALESCE(?, message_id), error=?, "
                     "updated_at=? WHERE occurrence_key=? AND message_kind=? AND subject_key=? AND recipient_key=? "
                     "AND attempt_token=? AND status='sending'",
                     (res["result"], res.get("message_id"), res.get("error"), _now()) + tuple(key) + (tok,))


def allowed_recipient_keys() -> Optional[set]:
    """目前政策下可以收 Telegram 的收件人（正規化後）。Telegram 只給站主（owner_only）時＝站主＋管理員名單；
    開放時回 None（不限制）。名單讀取失敗：只留站主本人（fail-closed）。
    2026-12-07 隱私方案 B（Codex 審查 HIGH）：續送、手動補發會沿用帳本上的舊收件人，傳送前一律依現行政策重新核對。"""
    import telegram_bot as tb
    if not tb.owner_only():
        return None
    try:
        return {r["recipient_key"] for r in resolve_signal_recipients()}
    except Exception as e:
        logger.warning(f"allowed_recipient_keys: 收件人名單讀取失敗，只送站主：{type(e).__name__}")
        k = normalize_chat(tb.TELEGRAM_CHAT_ID) if tb.TELEGRAM_CHAT_ID else None
        return {k} if k else set()


def _recipient_ok(recipient_key, allowed: Optional[set]) -> bool:
    return allowed is None or normalize_chat(recipient_key) in allowed


def deliver(occurrence_key: str, message_kind: str, subject_key: str, text: str,
            recipients: Optional[List[Dict]] = None, ref: Optional[str] = None, parse_mode: str = "HTML",
            sender=None, resend_of: Optional[int] = None, text_for=None,
            deadline_ts: Optional[float] = None, guard=None) -> Dict:
    """對每位收件人最多送一次。已 accepted／rejected／unknown／sending 的不再送。
    回傳 {recipient_key: 最終狀態, ...} 與彙總（含站主本人是否 accepted）。資料庫失敗時不送（fail-closed），
    由呼叫端決定是否改走舊路徑。
    guard：呼叫端的「仍可傳送」檢查（正式訊號＝本實例仍持有執行權）。每次搶發送權前、搶到後傳輸前、退避醒來後都查；
    不成立就停止這一則（已搶到的還原成 retryable，留給持有執行權的實例），不再碰下一位收件人（P0 租約 Codex 第 5 輪 HIGH）。"""
    report = is_report_kind(message_kind)
    _halt = {"v": False}

    def _blocked():
        if deadline_ts is not None and time.time() >= deadline_ts:
            return "deadline_before_send"
        if guard is not None:
            try:
                ok = bool(guard())
            except Exception:
                ok = False          # 檢查本身出錯：當成不可傳送（寧可不送，交給持有執行權的實例）
            if not ok:
                _halt["v"] = True
                return "guard_before_send"
        return None
    sender = sender or (send_once_report if report else send_once)
    recipients = resolve_signal_recipients() if recipients is None else recipients
    _allowed = allowed_recipient_keys()
    _dropped = [rc for rc in recipients if not _recipient_ok(rc.get("recipient_key"), _allowed)]
    if _dropped:
        logger.warning(f"deliver: {len(_dropped)} 位收件人不符合目前的 Telegram 政策（只給站主），不送")
        recipients = [rc for rc in recipients if _recipient_ok(rc.get("recipient_key"), _allowed)]
    plan(occurrence_key, message_kind, subject_key, text, recipients, ref, resend_of, text_for)
    # 12/06 複審 #5：報告路徑只掃報告列，不動正式訊號的列（訊號路徑維持原本的全表掃描）
    sweep_stale(category="report") if report else sweep_stale()
    results = {}
    for rc in recipients:
        key = (occurrence_key, message_kind, subject_key, rc["recipient_key"])
        for _ in range(MAX_429_RETRIES + 1):
            # 12/06 三審 #1：給了期限時，每次搶發送權前（含 429／連線退避醒來後）與搶到後、真正傳輸前都查一次；
            # 搶到後才發現過期就把這段還原成 retryable（確定沒送出），留給下一輪／過期事件處理。guard 同樣處理。
            if _halt["v"] or _blocked():
                break
            tok = uuid.uuid4().hex
            try:
                got = _claim(key, tok)
            except Exception as e:
                # 認領的提交結果不明（例如提交成功但回應遺失）：用同一個 token 還原，這次不送（P0 租約 Codex 第 6 輪 HIGH）
                logger.warning(f"deliver: 認領結果不明，還原後不送：{type(e).__name__}")
                try:
                    _unclaim(key, tok, "claim_result_unknown")
                except Exception:
                    pass        # 還原也失敗：這列停在 claimed，逾時後由 sweep_stale 回收成 retryable（確定沒傳輸）
                break
            if not got:
                break
            _why = _blocked()
            if _why:
                _unclaim(key, tok, _why)
                break
            try:
                _tx = _mark_tx(key, tok)
            except Exception:
                _tx = False
            if not _tx:          # 標不了「傳輸中」就不傳（無法保證之後判得出有沒有送出）
                try:
                    _unclaim(key, tok, "mark_tx_failed")
                except Exception:
                    pass
                break
            _why = _blocked()   # 標記傳輸中的資料庫呼叫可能卡住，期間執行權或期限失效：傳輸前再查一次（P0 租約 Codex 第 7 輪 HIGH）
            if _why:
                try:
                    _unclaim(key, tok, _why)     # 還沒呼叫傳輸：確定沒送出，還原成可重送
                except Exception:
                    pass
                break
            res = sender(rc["recipient_key"], body_for(text, rc, text_for), parse_mode)
            _finish(key, tok, res)
            # 只對「確定沒送出」的情況立即重試；SSL 錯誤可能發生在請求已送出之後（讀回應時 TLS 中斷），不立即重送
            if res["result"] == "retryable" and _ < MAX_429_RETRIES and (
                    res.get("retry_after") or res.get("error") in ("connect_timeout", "connect_failed")):
                # 429 依對方指定秒數；連線沒建立（確定沒送出）則退避 1、2、4 秒後再試（12/06 系統檢查：原本只重試 429）
                wait = res.get("retry_after") or (2 ** _)
                # 12/06 二審 #3：呼叫端給了期限（報告帳本：整輪預算與報告期限取小者），等待會超過就不等，留給下一輪
                if deadline_ts is not None and time.time() + wait > deadline_ts:
                    break
                time.sleep(wait)
                continue
            break
        results[rc["recipient_key"]] = status_of(key)
    return summarize(results, recipients)


def status_of(key) -> Optional[str]:
    ensure_table()
    from state_store import store
    with store._conn() as conn:
        r = _row(conn, key)
    return dict(r)["status"] if r else None


def summarize(results: Dict[str, str], recipients: List[Dict]) -> Dict:
    roles = {rc["recipient_key"]: set(rc.get("roles") or []) for rc in recipients}
    owner = [k for k, v in roles.items() if "owner" in v]
    acc = [k for k, s in results.items() if s == "accepted"]
    return {"by_recipient": results, "accepted": len(acc),
            "rejected": sum(s == "rejected" for s in results.values()),
            # 站主以外（付費頻道等）被拒收的收件人數：站主收到不能掩蓋其他應送對象的終局失敗（Codex 第 5 輪 MEDIUM）
            "rejected_non_owner": sum(s == "rejected" for k, s in results.items() if k not in owner),
            "unknown": sum(s == "unknown" for s in results.values()),
            "pending": sum(s in ("pending", "retryable", "sending") for s in results.values()),
            "any_ok": bool(acc), "owner_configured": bool(owner),
            "owner_ok": bool(owner) and all(results.get(k) == "accepted" for k in owner),
            # 站主那一份仍可續送（還沒到終局）：先不發「站主未收到」告警（P0 租約 Codex 第 6 輪 MEDIUM）
            "owner_pending": any(results.get(k) in ("pending", "retryable", "sending") for k in owner),
            # 站主那一份送出後狀態不明（可能已收到）：不可說成「站主未收到」，由 unknown 通知處理（第 7 輪 Codex M9）
            "owner_unknown": any(results.get(k) == "unknown" for k in owner)}


_CATEGORY_WHERE = {"report": "substr(message_kind,1,7)='report_'", "signal": "substr(message_kind,1,7)<>'report_'"}


def sweep_stale(now_ts: Optional[float] = None, category: Optional[str] = None) -> int:
    """sending 超過 SENDING_STALE_SEC 沒寫回 → unknown（禁止自動接手重送）。category 同 recent（"report"＝只掃站主報告列）。"""
    ensure_table()
    from state_store import store
    cutoff = datetime.fromtimestamp((now_ts or time.time()) - SENDING_STALE_SEC, timezone.utc).isoformat(timespec="seconds")
    extra = f" AND {_CATEGORY_WHERE[category]}" if category in _CATEGORY_WHERE else ""
    with store._conn() as conn:
        # 停在「已認領、尚未傳輸」的列確定沒送出：回收成 retryable，交給續做（P0 租約 Codex 第 6 輪 HIGH）
        cur = conn.execute("UPDATE notification_deliveries SET status='retryable', error='stale_claim', updated_at=? "
                           "WHERE status='sending' AND error='claimed' AND updated_at < ?" + extra, (_now(), cutoff))
        n = cur.rowcount or 0
        cur = conn.execute("UPDATE notification_deliveries SET status='unknown', error='stale_sending', updated_at=? "
                           "WHERE status='sending' AND updated_at < ?" + extra, (_now(), cutoff))
        n += cur.rowcount or 0
        # 上線前記成 retryable 的非憑證類 TLS 錯誤（可能已送達）一律轉 unknown，續做不會依帳本再送（Codex 第 5 輪 HIGH）
        cur = conn.execute("UPDATE notification_deliveries SET status='unknown', updated_at=? "
                           "WHERE status='retryable' AND substr(error,1,4)='ssl:'" + extra, (_now(),))
        return n + (cur.rowcount or 0)


def recent(limit: int = 100, status: Optional[str] = None, category: Optional[str] = None) -> List[Dict]:
    """站主查詢用。recipient_key 只露出末 4 碼（日誌與介面不放完整 chat ID）。
    category：None＝全部；"signal"＝報告以外；"report"＝站主盤前／盤後報告（W10b 設計 3.7）。"""
    ensure_table()
    from state_store import store
    where, args = [], []
    if status:
        where.append("status=?")
        args.append(status)
    if category in _CATEGORY_WHERE:
        where.append(_CATEGORY_WHERE[category])
    q = "SELECT * FROM notification_deliveries" + (" WHERE " + " AND ".join(where) if where else "") + \
        " ORDER BY id DESC LIMIT ?"
    with store._conn() as conn:
        rows = [dict(r) for r in conn.execute(q, tuple(args) + (limit,)).fetchall()]
    return _masked(rows)


def _masked(rows: List[Dict]) -> List[Dict]:
    """查詢結果給站主頁前：chat 只露出末 4 碼，不帶 token 與內文。"""
    for r in rows:
        rk = str(r.get("recipient_key") or "")
        r["recipient_key"] = rk if rk.startswith("@") else ("…" + rk[-4:] if len(rk) > 4 else rk)
        r.pop("attempt_token", None)
        r.pop("body", None)
    return rows


def is_report_kind(message_kind) -> bool:
    """站主盤前／盤後報告的投遞列（message_kind＝report_premarket／report_postmarket，W10b）。"""
    return str(message_kind or "").startswith("report_")


def resend(row_id: int, sender=None) -> Dict:
    """站主確認後手動補發一筆（只限 unknown／rejected／retryable）。新建一列（subject 加 #resendN、resend_of 指向原列），
    原列保持原狀以便對帳。回傳新列的狀態。
    站主報告的段落另走 _resend_report_segment（W10b 設計 3.4／3.6：可補送 pending，且傳輸前先在原列原子取得發送權）；
    正式訊號的補發維持原規則。"""
    ensure_table()
    from state_store import store
    with store._conn() as conn:
        r = conn.execute("SELECT * FROM notification_deliveries WHERE id=?", (row_id,)).fetchone()
        if not r:
            return {"ok": False, "error": "not_found"}
        r = dict(r)
        allowed = ("unknown", "rejected", "retryable") + (("pending",) if is_report_kind(r["message_kind"]) else ())
        if is_report_kind(r["message_kind"]) and r.get("resend_of"):
            return {"ok": False, "error": "use_original_row"}       # 報告段落一律對原列補送（共用同一個發送權）
        if r["status"] not in allowed:
            return {"ok": False, "error": f"status_{r['status']}"}
        if is_report_kind(r["message_kind"]) and conn.execute(
                "SELECT 1 FROM notification_deliveries WHERE resend_of=? AND status='accepted'", (row_id,)).fetchone():
            # 12/06 二審 #4：這一段已有補送成功的子列（含修正前留下、原列仍是 unknown／rejected 的舊資料），不再補送
            return {"ok": False, "error": "already_resent_accepted"}
        n = conn.execute("SELECT COUNT(*) AS n FROM notification_deliveries WHERE resend_of=?", (row_id,)).fetchone()
        n = int(dict(n)["n"]) + 1
    if not r.get("body"):
        return {"ok": False, "error": "no_body"}
    if not _recipient_ok(r.get("recipient_key"), allowed_recipient_keys()):
        return {"ok": False, "error": "recipient_not_allowed"}     # 2026-12-07：收件人已不符合「只給站主」政策
    if is_report_kind(r["message_kind"]):
        return _resend_report_segment(r, n, sender)
    roles = [x for x in (r.get("roles") or "").split(",") if x]
    out = deliver(r["occurrence_key"], r["message_kind"], f"{r['subject_key']}#resend{n}", r["body"],
                  [{"recipient_key": r["recipient_key"], "roles": roles}], ref=r.get("ref"), sender=sender,
                  resend_of=row_id)
    return {"ok": True, "status": next(iter(out["by_recipient"].values()), None)}


def planned_subjects(occurrence_key: str, message_kind: str = "signal") -> set:
    """這個場次已排入帳本的主題（例如訊號 "2330.TW:buy"）。08:20 定案續做用：已排入的照帳本續送。
    讀取失敗時拋出（呼叫端當成推播出錯，不可當成「沒有排入」）。"""
    ensure_table()
    from state_store import store
    with store._conn() as conn:
        rows = conn.execute("SELECT DISTINCT subject_key FROM notification_deliveries WHERE occurrence_key=? "
                            "AND message_kind=?", (occurrence_key, message_kind)).fetchall()
    return {dict(r)["subject_key"] for r in rows}


def planned_recipients(occurrence_key: str, message_kind: str, subject_key: str) -> List[Dict]:
    """這個場次這個主題原本排定的收件人（含角色）。續做時照原收件人續送；讀取失敗時拋出。"""
    ensure_table()
    from state_store import store
    with store._conn() as conn:
        rows = conn.execute("SELECT recipient_key, roles FROM notification_deliveries WHERE occurrence_key=? "
                            "AND message_kind=? AND subject_key=?", (occurrence_key, message_kind, subject_key)).fetchall()
    return [{"recipient_key": dict(r)["recipient_key"], "roles": [x for x in (dict(r)["roles"] or "").split(",") if x]}
            for r in rows]


class _ResendBusy(Exception):
    pass


def _resend_report_segment(r: Dict, n: int, sender=None) -> Dict:
    """站主報告某一段的手動補送（W10b 設計 v0.4 §3.4）。
    ① 同一個交易：以「原段落列」條件更新取得發送權（pending／retryable／unknown／rejected → sending，帶本次 token；
       且此段沒有 accepted／sending 的補送子列），同時建立補送子列並直接標成 sending（同一個 token）。
       與自動重試競逐同一個發送權，取得了才傳輸；任何一步失敗整個交易回滾，原列不會卡在 sending。
    ② 傳輸一次（手動補送不在請求內等 429，retryable 就回報，站主可再按一次）。
    ③ 同一個交易寫回：子列記錄傳輸結果，原列 accepted／unknown／rejected 時改成同一個結果（error 註明 superseded_by_resend），
       retryable（確定沒送出）時還原成補送前狀態。程序死在傳輸後、寫回前：兩列都停在 sending，由 sweep_stale 轉成 unknown，
       之後都不自動重送。（代價：報告統計裡這一段會算到兩列。）"""
    from state_store import store
    sender = sender or send_once_report
    tok = uuid.uuid4().hex
    roles = [x for x in (r.get("roles") or "").split(",") if x]
    child = (r["occurrence_key"], r["message_kind"], f"{r['subject_key']}#resend{n}", r["recipient_key"])
    try:
        with store._conn() as conn:
            cur = conn.execute(
                "UPDATE notification_deliveries SET status='sending', attempt_token=?, updated_at=? WHERE id=? AND status=? "
                "AND NOT EXISTS (SELECT 1 FROM notification_deliveries x WHERE x.resend_of=? "
                "AND x.status IN ('accepted','sending'))", (tok, _now(), r["id"], r["status"], r["id"]))
            if (cur.rowcount or 0) <= 0:
                raise _ResendBusy()
            _insert_pending(conn, child[0], child[1], child[2], {"recipient_key": child[3], "roles": roles},
                            r["body"], r.get("ref"), r["id"])
            cur = conn.execute("UPDATE notification_deliveries SET status='sending', attempt_token=?, attempts=attempts+1, "
                               "updated_at=? WHERE occurrence_key=? AND message_kind=? AND subject_key=? AND recipient_key=? "
                               "AND status='pending'", (tok, _now()) + child)
            if (cur.rowcount or 0) <= 0:
                raise _ResendBusy()                          # 子列編號撞到既有列（並行補送）：整個交易回滾
    except _ResendBusy:
        return {"ok": False, "error": "busy_or_done"}            # 此段正在送出、已完成或已有成功的補送
    try:
        res = sender(child[3], r["body"], "HTML")
    except Exception as e:
        res = {"result": "unknown", "error": type(e).__name__}
    got = res.get("result")
    with store._conn() as conn:
        conn.execute("UPDATE notification_deliveries SET status=?, message_id=COALESCE(?, message_id), error=?, updated_at=? "
                     "WHERE occurrence_key=? AND message_kind=? AND subject_key=? AND recipient_key=? AND attempt_token=? "
                     "AND status='sending'", (got, res.get("message_id"), res.get("error"), _now()) + child + (tok,))
        if got in ("accepted", "unknown", "rejected"):
            conn.execute("UPDATE notification_deliveries SET status=?, error=?, updated_at=? WHERE id=? AND attempt_token=? "
                         "AND status='sending'", (got, f"superseded_by_resend:{r['status']}", _now(), r["id"], tok))
        else:                                    # 補送確定沒送出：原列還原，之後仍可補
            conn.execute("UPDATE notification_deliveries SET status=?, updated_at=? WHERE id=? AND attempt_token=? "
                         "AND status='sending'", (r["status"], _now(), r["id"], tok))
    return {"ok": True, "status": got}


def report_incomplete(limit: int = 100) -> List[Dict]:
    """站主頁「報告未完成段落」（唯讀）：站主報告的原段落列中，尚未 accepted、也沒有 accepted 補送列的。
    recipient_key 只露出末 4 碼、不回傳內文（與 recent 相同）；resend_status 是最近一次補送列的狀態。"""
    ensure_table()
    from state_store import store
    if not has_column("resend_of"):
        # 12/06 二審 #5：舊表還沒補上 resend_of（補欄位失敗）時降級：不分原列／補送列，也不查補送狀態
        q = ("SELECT * FROM notification_deliveries d WHERE substr(d.message_kind,1,7)='report_' "
             "AND d.status<>'accepted' ORDER BY d.id DESC LIMIT ?")
        with store._conn() as conn:
            rows = [dict(r) for r in conn.execute(q, (limit,)).fetchall()]
        for r in rows:
            r["resend_status"] = None
        return _masked(rows)
    q = ("SELECT * FROM notification_deliveries d WHERE substr(d.message_kind,1,7)='report_' AND d.resend_of IS NULL "
         "AND d.status<>'accepted' AND NOT EXISTS (SELECT 1 FROM notification_deliveries x WHERE x.resend_of=d.id "
         "AND x.status='accepted') ORDER BY d.id DESC LIMIT ?")
    with store._conn() as conn:
        rows = [dict(r) for r in conn.execute(q, (limit,)).fetchall()]
        for r in rows:
            last = conn.execute("SELECT status FROM notification_deliveries WHERE resend_of=? ORDER BY id DESC LIMIT 1",
                                (r["id"],)).fetchone()
            r["resend_status"] = dict(last)["status"] if last else None
    return _masked(rows)


def counts_by_status(occurrence_key: Optional[str] = None, category: Optional[str] = None) -> Dict[str, int]:
    """category 同 recent（W10b：站主頁的訊號統計不含報告列）。"""
    ensure_table()
    from state_store import store
    where, args = [], ()
    if occurrence_key:
        where.append("occurrence_key=?")
        args = (occurrence_key,)
    if category in _CATEGORY_WHERE:
        where.append(_CATEGORY_WHERE[category])
    q = "SELECT status, COUNT(*) AS n FROM notification_deliveries" + (" WHERE " + " AND ".join(where) if where else "") \
        + " GROUP BY status"
    with store._conn() as conn:
        rows = conn.execute(q, args).fetchall()
    return {dict(r)["status"]: int(dict(r)["n"]) for r in rows}


_PENDING_STATES = ("pending", "retryable", "sending")


def _valid_day(v) -> Optional[str]:
    """YYYY-MM-DD 才當成時間窗邊界；其他（空值、格式不對）一律當成沒給。"""
    s = str(v or "").strip()[:10]
    try:
        datetime.strptime(s, "%Y-%m-%d")
        return s
    except Exception:
        return None


PENDING_OVERDUE_MIN = 30


def _is_overdue(created_at) -> bool:
    """未到終局超過 30 分鐘＝逾時（推播正常在幾分鐘內有結果）。時間讀不懂也算逾時，不當成正常等待。"""
    try:
        t = datetime.fromisoformat(str(created_at))
        if t.tzinfo is None:
            t = t.replace(tzinfo=timezone.utc)
        return (datetime.now(timezone.utc) - t).total_seconds() > PENDING_OVERDUE_MIN * 60
    except Exception:
        return True


def ledger_summary(category: Optional[str] = "signal", since: Optional[str] = None,
                   until: Optional[str] = None, ensure: bool = True) -> Dict:
    """投遞帳本口徑的推播結果摘要（2026-12-21 外部審查 E11／R01）。
    逐收件人計算（帳本一列＝一則訊息對一位收件人），只算原列；補發子列不另算，但原列沒有被接受、
    其補發子列被 Telegram 接受時，這一列算 accepted（resolved_by_resend 另列筆數）。
      accepted  Telegram 回 200（平台收下請求，不等於收件人已讀）
      unknown   可能已送出但沒拿到確認
      rejected  明確被拒（確定沒送達）
      pending   pending／retryable／sending：還沒到終局，不納入分母、另列
    接受率＝accepted ÷ (accepted＋unknown＋rejected)，分母為 0 回 None（畫面顯示「—」，不補 0% 或 100%）。
    since／until：YYYY-MM-DD（含當天），比對帳本場次鍵的日期（台北交易日，訊號＝進場日）。
    category：同 recent（"signal"＝報告以外，"report"＝站主報告，None＝全部）。讀取失敗丟出例外，由呼叫端降級。
    ensure=False（2026-12-22 維運中心 SLO 用）：只讀、不建表不補欄位；表不存在時丟出例外。"""
    if ensure:
        ensure_table()
    from state_store import store
    since_d, until_d = _valid_day(since), _valid_day(until)
    where, args = [], []
    if category in _CATEGORY_WHERE:
        where.append(_CATEGORY_WHERE[category])
    if since_d:
        where.append("substr(occurrence_key,1,10)>=?")
        args.append(since_d)
    if until_d:
        where.append("substr(occurrence_key,1,10)<=?")
        args.append(until_d)
    has_resend = has_column("resend_of")
    cols = "id, occurrence_key, status, created_at" + (", resend_of" if has_resend else "")
    q = f"SELECT {cols} FROM notification_deliveries" + (" WHERE " + " AND ".join(where) if where else "")
    with store._conn() as conn:
        rows = [dict(r) for r in conn.execute(q, tuple(args)).fetchall()]
    if since_d or until_d:
        # 場次鍵開頭不是日期的列（測試、手動資料）沒有日期可比，有時間窗時不算
        rows = [r for r in rows if _valid_day(str(r.get("occurrence_key") or "")[:10])]
    originals = [r for r in rows if not r.get("resend_of")]
    child_ok = {r.get("resend_of") for r in rows if r.get("resend_of") and r.get("status") == "accepted"}
    counts = {"accepted": 0, "unknown": 0, "rejected": 0, "pending": 0, "other": 0}
    detail: Dict[str, int] = {}
    resolved = overdue = 0
    for r in originals:
        st = r.get("status")
        if st != "accepted" and r.get("id") in child_ok:
            st, resolved = "accepted", resolved + 1
        detail[st] = detail.get(st, 0) + 1
        if st in ("accepted", "unknown", "rejected"):
            counts[st] += 1
        elif st in _PENDING_STATES:
            counts["pending"] += 1
            overdue += _is_overdue(r.get("created_at"))     # 12/26 S16
        else:
            counts["other"] += 1
    den = counts["accepted"] + counts["unknown"] + counts["rejected"]
    return dict(counts, overdue_pending=overdue, category=category, since=since_d, until=until_d, total=len(originals),
                status_detail=detail, resolved_by_resend=resolved, resend_rows=len(rows) - len(originals),
                denominator=den, accept_rate=round(counts["accepted"] / den * 100, 1) if den else None,
                basis="投遞帳本（逐收件人）",
                note="接受率＝Telegram 平台接受（accepted）÷（accepted＋結果不明＋被拒收）；平台接受不等於收件人已讀。"
                     "pending（含 retryable、sending）還沒到終局，不納入分母、另列；分母為 0 時顯示「—」。"
                     "依通知偏好或只送站主模式沒有排入推播的訊號不會出現在帳本裡。")
