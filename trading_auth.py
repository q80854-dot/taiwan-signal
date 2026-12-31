"""交易安全地基（S 階段：S1～S4、S6、S7；站主 12/24 核准「先把資安做好，再做 LINE、半自動、全自動」）。

本模組目前**不下單、不連券商**，只建立之後交易功能一定要經過的身分關卡：

  交易身分 = Google 登入（sub 必須等於 TRADING_OWNER_SUB）＋ 站主 email ＋ 後台密碼登入 ＋ 6 位數 30 秒滾動碼（TOTP）

設計時逐項假設攻擊者已經拿到其中一部分（白帽角度），每一層各自擋一種情境：

| 攻擊者手上有什麼 | 擋在哪裡 |
|---|---|
| 站主 email 相同的另一個 Google 帳號 | 只認 Google 的 sub（帳號唯一編號），email 對但 sub 不對一律 404 |
| 偷到會員登入 cookie | 還需要後台密碼登入與手機上的滾動碼 |
| 偷到後台密碼 | 還需要站主本人的 Google 登入與滾動碼 |
| 偷看到一組滾動碼（肩窺、錄影） | 同一個時間步用過就作廢（資料庫原子更新，跨實例也一樣），只接受前後 1 步（約 ±30 秒） |
| 暴力猜滾動碼（100 萬種） | 連錯 5 次鎖 15 分鐘、之後每次加倍（最長 24 小時）；24 小時內錯 20 次直接硬鎖，只能用備援碼解，並通知站主 |
| 偷到資料庫內容（備份外流、SQL 注入） | 種子以 AES-GCM 加密（金鑰只在 Render 環境變數，並綁定帳號）；備援碼只存帶金鑰的雜湊；工作階段只存雜湊 |
| 偷到交易 cookie 拿去別的瀏覽器 | 交易 cookie 綁定「這一次的會員登入 cookie」與「這一次的後台登入」，任一個不同就無效；閒置 5 分鐘、最長 15 分鐘 |
| 誘導站主點惡意網站（CSRF）／把交易頁嵌進別人網頁（點擊劫持） | 寫入一律要 X-TS 標頭＋Origin 完全相同＋SameSite=Strict；交易頁 frame-ancestors 'none' |
| 拿到備援碼 | 備援碼只能「重設」滾動碼（讓舊的失效），重新綁定還要站主自己在 Render 開 TRADING_ENROLL=1，攻擊者做不到 |
| 改資料庫的稽核紀錄掩蓋痕跡 | 稽核表每列含上一列的雜湊，以環境變數金鑰簽章（HMAC）：只改資料庫無法偽造，驗證程式找得到斷點 |
| 設定漏設、資料庫故障 | 任一條件不成立就整個關閉（fail-closed）；稽核寫不進去就不發交易登入 |

| 主網站其他頁被塞進程式碼，想借用已解鎖的登入 | 解鎖時另發一把頁面鑰匙，只在那一頁的記憶體；每個下單台請求都要帶（X-TK），離開或重新整理就失效 |
| 其他頁用 window.open 打開交易頁再操作 | 交易頁用 noopener-allow-popups 和其他頁斷開；/trading 只回應瀏覽器直接開啟，程式讀取一律 404 |

**刻意不防、要在之後階段處理的**：主網站（dashboard）若被 XSS，攻擊者的程式碼與交易頁同源，仍可以假冒頁面騙站主輸入滾動碼。
所以 T 階段交易頁要搬到獨立網域／獨立服務，每一筆下單都要重新輸入綁定訂單內容的滾動碼，之後再加 passkey（綁網域、不怕釣魚）。
另外，能直接寫資料庫的人可以改鎖定欄位；這要靠 T 階段的資料庫角色分離處理（交易表只給交易服務寫）。

環境變數（全部由站主在 Render 設定，程式只讀）：
- TRADING_ENABLED=1：總開關（不是 1 就全部 404）。
- TRADING_OWNER_SUB：站主 Google 帳號的 sub（數字字串）。
- TRADING_SECRET_KEY：至少 32 字元的隨機字串（種子加密、備援碼雜湊、稽核簽章都由它衍生）。換掉＝所有綁定作廢。
- TRADING_ENROLL=1：只在綁定手機時暫時打開，綁好就刪掉。
- TRADING_RESET=<sub>:<任意一個新字>：緊急重設（手機和備援碼都沒了、被硬鎖、或換過 TRADING_SECRET_KEY）。
  能改 Render 環境變數＝站主本人，所以這是最後的自救管道。同一個字只生效一次，重設後要重新綁定，用完就刪掉。
- 另外必須 ADMIN_AUTH_REQUIRED=1 且 ADMIN_PASSWORD 已設定（後台密碼是交易身分的一部分）。
"""
import base64
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import struct
import threading
import time
import urllib.parse
from datetime import datetime, timedelta, timezone

logger = logging.getLogger(__name__)

COOKIE = "__Host-ts_trade"          # __Host- 前綴：瀏覽器強制 Secure、Path=/、不可帶 Domain（子網域無法覆寫）
STEP = 30
DIGITS = 6
IDLE_TTL = 5 * 60
ABS_TTL = 15 * 60
ENROLL_TTL = 10 * 60
LOCK_AFTER = 5
LOCK_BASE = 15 * 60
LOCK_MAX = 24 * 3600
HARD_LOCK_AFTER = 20
RECOVERY_CODES = 10
_TPE = timezone(timedelta(hours=8))
# /trading 頁面的 CSP：只跑帶本次 nonce 的程式碼，不能被嵌進任何網頁，不能送表單到別處
PAGE_CSP = ("default-src 'none'; script-src 'nonce-{n}'; style-src 'nonce-{n}'; connect-src 'self'; img-src 'self' data:; "
            "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
_LOCK = threading.Lock()
_ready = {"ok": False, "ro": False, "ro_try": 0.0}


# ───────── 設定與金鑰 ─────────

def _env(k: str) -> str:
    return (os.environ.get(k) or "").strip()


def _secret() -> str:
    s = _env("TRADING_SECRET_KEY")
    return s if len(s) >= 32 else ""


def _subkey(label: str) -> bytes:
    return hmac.new(_secret().encode(), ("taiwan-signal-trading|" + label).encode(), hashlib.sha256).digest()


def _aesgcm():
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    except Exception:
        return None
    return AESGCM


def config_problems() -> list:
    """缺什麼設定（只回代碼，不回值）。空清單＝設定齊全。"""
    out = []
    if _env("TRADING_ENABLED") != "1":
        out.append("disabled")
    if not re.fullmatch(r"[0-9]{6,64}", _env("TRADING_OWNER_SUB")):
        out.append("owner_sub")
    if not _secret():
        out.append("secret_key")
    try:
        import admin_auth
        if not (admin_auth.REQUIRED and admin_auth.configured()):
            out.append("admin_auth")
    except Exception:
        out.append("admin_auth")
    if _aesgcm() is None:
        out.append("crypto")
    return out


def enabled() -> bool:
    return not config_problems()


def ready(sub) -> dict:
    """給站主看的開通檢查：每一步有沒有完成、沒完成時去哪裡設定。只回有沒有，不回任何設定值。"""
    bad = set(config_problems())
    mine = "owner_sub" not in bad and hmac.compare_digest(str(sub or "").encode(), _env("TRADING_OWNER_SUB").encode())
    steps = [("總開關", "disabled" not in bad, "Render 的 TRADING_ENABLED 設成 1"),
             ("你的 Google 帳號編號", "owner_sub" not in bad and mine,
              "Render 的 TRADING_OWNER_SUB 還沒填或格式不對" if "owner_sub" in bad else "現在登入的 Google 帳號和 TRADING_OWNER_SUB 填的不是同一個"),
             ("加密金鑰", "secret_key" not in bad, "Render 的 TRADING_SECRET_KEY 要至少 32 個字"),
             ("後台登入", "admin_auth" not in bad, "Render 的 ADMIN_AUTH_REQUIRED 設成 1，並設好後台登入用的那一組"),
             ("加密元件", "crypto" not in bad, "主機缺少加密元件，請回報")]
    if all(x[1] for x in steps):
        steps.append(("資料表", ensure_tables(), "資料庫暫時無法使用，稍後再試"))
    return {"ok": all(x[1] for x in steps), "steps": [{"name": n, "ok": bool(o), "how": "" if o else h} for n, o, h in steps]}


def enroll_open() -> bool:
    return _env("TRADING_ENROLL") == "1"


def _h(v: str) -> str:
    """交易登入相關的雜湊帶金鑰（HMAC）：只能寫資料庫、沒有金鑰的人無法自己插一列有效的交易登入。"""
    return hmac.new(_subkey("session"), ("ts-trade|" + (v or "")).encode(), hashlib.sha256).hexdigest()


def _actor(sub: str) -> str:
    return hashlib.sha256(("actor|" + (sub or "")).encode()).hexdigest()[:12]


def _t(now=None) -> int:
    """測試可傳入時間；None 才用現在（0 也是合法的時間，不能用 `now or time.time()`）。"""
    return int(time.time() if now is None else now)


def _mins(sec) -> int:
    """剩餘秒數換成「幾分鐘後」：無條件進位，至少 1（剛好 15 分鐘顯示 15，不是 16）。"""
    return max(1, -(-int(sec) // 60))


def _now_iso() -> str:
    return datetime.now(_TPE).isoformat(timespec="seconds")


# ───────── 資料表 ─────────

def _store():
    from state_store import SecureStore, store
    return SecureStore(store)      # 12/27：安全寫入一定真的試一次（state_store.must_try）


_DDL = """
    CREATE TABLE IF NOT EXISTS trading_mfa (
        sub TEXT PRIMARY KEY, seed_enc TEXT, state TEXT, created_at BIGINT, confirmed_at BIGINT,
        last_step BIGINT DEFAULT 0, fails INTEGER DEFAULT 0, fails_day INTEGER DEFAULT 0, day_start BIGINT DEFAULT 0,
        locked_until BIGINT DEFAULT 0, lock_level INTEGER DEFAULT 0, hard_locked INTEGER DEFAULT 0
    );
    CREATE TABLE IF NOT EXISTS trading_recovery (
        sub TEXT, code_hash TEXT, used_at BIGINT, PRIMARY KEY (sub, code_hash)
    );
    CREATE TABLE IF NOT EXISTS trading_sessions (
        sid_hash TEXT PRIMARY KEY, sub TEXT, member_bind TEXT, admin_bind TEXT,
        created_at BIGINT, last_at BIGINT, abs_exp BIGINT
    );
    CREATE UNIQUE INDEX IF NOT EXISTS trading_sessions_one_per_sub ON trading_sessions (sub);
    CREATE TABLE IF NOT EXISTS trading_audit (
        n BIGINT PRIMARY KEY, at TEXT, action TEXT, actor TEXT, detail TEXT, prev TEXT, h TEXT
    );
"""


_RO_SQLITE = """
    CREATE TRIGGER IF NOT EXISTS trading_audit_no_update BEFORE UPDATE ON trading_audit
        BEGIN SELECT RAISE(ABORT, 'trading_audit is append-only'); END;
    CREATE TRIGGER IF NOT EXISTS trading_audit_no_delete BEFORE DELETE ON trading_audit
        BEGIN SELECT RAISE(ABORT, 'trading_audit is append-only'); END;
"""
_RO_PG = """
    CREATE OR REPLACE FUNCTION trading_audit_append_only() RETURNS trigger AS $$
    BEGIN RAISE EXCEPTION 'trading_audit is append-only'; END $$ LANGUAGE plpgsql;
    DROP TRIGGER IF EXISTS trading_audit_no_change ON trading_audit;
    CREATE TRIGGER trading_audit_no_change BEFORE UPDATE OR DELETE ON trading_audit
        FOR EACH ROW EXECUTE FUNCTION trading_audit_append_only();
    DROP TRIGGER IF EXISTS trading_audit_no_truncate ON trading_audit;
    CREATE TRIGGER trading_audit_no_truncate BEFORE TRUNCATE ON trading_audit
        FOR EACH STATEMENT EXECUTE FUNCTION trading_audit_append_only();
"""


def ensure_tables() -> bool:
    if not _ready["ok"]:
        try:
            with _store()._conn() as conn:
                conn.executescript(_DDL)
            _ready["ok"] = True
        except Exception as e:
            logger.error(f"trading_auth 建表失敗：{type(e).__name__}")
            return False
    # 稽核表只能新增：資料庫層再擋一次 UPDATE／DELETE（Postgres 另擋 TRUNCATE）。失敗只記錯誤，不影響建表結果
    # （雜湊鏈＋外部錨點仍能發現竄改），但不放棄：最多每 5 分鐘再試一次，直到建好。
    if not _ready["ro"] and time.time() - _ready["ro_try"] >= 300:
        _ready["ro_try"] = time.time()
        try:
            from state_store import USE_PG
            with _store()._conn() as conn:
                conn.executescript(_RO_PG if USE_PG else _RO_SQLITE)
            _ready["ro"] = True
        except Exception as e:
            logger.error(f"trading_audit 只能新增的保護建立失敗：{type(e).__name__}")
    return True


def _one(sql: str, params=()):
    with _store()._conn() as conn:
        r = conn.execute(sql, params).fetchone()
    return dict(r) if r else None


def _exec(sql: str, params=()) -> int:
    with _store()._conn() as conn:
        cur = conn.execute(sql, params)
        return int(getattr(cur, "rowcount", 0) or 0)


# ───────── 稽核（只新增、雜湊鏈、HMAC 簽章） ─────────

_AUDIT_KEYS = ("result", "reason", "lock_sec", "level", "remaining", "ip")


def _audit_mac(n, at, action, actor, detail, prev) -> str:
    msg = json.dumps([n, at, action, actor, detail, prev], ensure_ascii=False, separators=(",", ":"))
    return hmac.new(_subkey("audit"), msg.encode(), hashlib.sha256).hexdigest()


def audit(action: str, sub: str = "", **detail) -> bool:
    """寫一列稽核。只收白名單欄位（驗證碼、備援碼、種子、cookie 一律寫不進來）。寫不進去回 False。"""
    if not _secret() or not ensure_tables():
        return False
    d = json.dumps({k: detail[k] for k in _AUDIT_KEYS if k in detail}, ensure_ascii=False, sort_keys=True,
                   separators=(",", ":"))
    actor = _actor(sub) if sub else ""
    for _ in range(6):
        try:
            last = _one("SELECT n, h FROM trading_audit ORDER BY n DESC LIMIT 1")
            n = int(last["n"]) + 1 if last else 1
            prev = last["h"] if last else ""
            at = _now_iso()
            h = _audit_mac(n, at, action, actor, d, prev)
            _exec("INSERT INTO trading_audit (n, at, action, actor, detail, prev, h) VALUES (?, ?, ?, ?, ?, ?, ?)",
                  (n, at, action, actor, d, prev, h))
            _anchor(n, h)
            _VERIFY_CACHE.clear()
            return True
        except Exception as e:      # 另一個執行緒／實例搶先寫了同一個序號：重讀再試
            logger.info(f"trading audit retry: {type(e).__name__}")
            time.sleep(0.02)
    logger.error("trading audit 寫入失敗")
    return False


_HEAD_KEY = "trading_audit_head"
_VERIFY_CACHE: dict = {}
VERIFY_TTL = 60


def _anchor(n: int, h: str):
    """記下目前最後一列（序號＋雜湊）。刪掉尾巴或整表清空時，剩下的列彼此仍連得起來，要靠這個錨點才看得出來。
    錨點和稽核表在同一個資料庫，所以安全通知（Telegram）另外附上 head()，站主手上也有一份。"""
    try:
        # 只往前：兩個寫入同時進行時，慢的那個不能把錨點蓋回較舊的序號（否則刪掉最後一列會看不出來）
        st, cur = _store().read_meta(_HEAD_KEY)
        if st == "ok" and isinstance(cur, dict) and int(cur.get("n") or 0) >= int(n):
            return
        _store().set_meta(_HEAD_KEY, {"n": int(n), "h": h})
    except Exception as e:
        logger.warning(f"trading audit anchor: {type(e).__name__}")


def head() -> str:
    try:
        st, v = _store().read_meta(_HEAD_KEY)
        if st == "ok" and isinstance(v, dict):
            return f"#{int(v.get('n') or 0)}-{str(v.get('h') or '')[:8]}"
    except Exception:
        pass
    return "#?"


def audit_point(seen=None) -> dict:
    """給執行端保存的稽核位置：最後一列的序號與雜湊；seen 是執行端上次存的，回報那一列還在不在。
    資料庫裡的紀錄和錨點可能被一起刪掉，另一台電腦存著一份才比得出來。"""
    last = _one("SELECT n, h FROM trading_audit ORDER BY n DESC LIMIT 1")
    out = {"n": int(last["n"]) if last else 0, "h": last["h"] if last else "", "kept": True}
    if isinstance(seen, dict) and type(seen.get("n")) is int and 0 < seen["n"] < 2 ** 53:
        r = _one("SELECT h FROM trading_audit WHERE n=?", (seen["n"],))
        out["kept"] = bool(r) and hmac.compare_digest(str(r["h"]).encode(), str(seen.get("h") or "").encode())
    return out


def audit_verify(cached: bool = False) -> dict:
    """逐列重算簽章與鏈結，並和錨點比對最後一列。回傳 {ok, rows, broken_at}；broken_at 是第一個出問題的序號
    （尾巴被刪時是錨點記的序號）。cached=True（狀態頁輪詢用）時 60 秒內重用上次結果，本程序寫入稽核就重算。"""
    if cached and _VERIFY_CACHE.get("at", 0) > time.time() - VERIFY_TTL:
        return dict(_VERIFY_CACHE["r"])
    r = _audit_verify()
    _VERIFY_CACHE.update(at=time.time(), r=dict(r))
    return r


def _audit_verify() -> dict:
    if not _secret() or not ensure_tables():
        return {"ok": False, "rows": 0, "broken_at": None, "error": "not_configured"}
    with _store()._conn() as conn:
        rows = [dict(r) for r in conn.execute(
            "SELECT n, at, action, actor, detail, prev, h FROM trading_audit ORDER BY n").fetchall()]
    prev, want = "", 1
    for r in rows:
        n = int(r["n"])
        if n != want or (r["prev"] or "") != prev or not hmac.compare_digest(
                str(r["h"] or ""), _audit_mac(n, r["at"], r["action"], r["actor"], r["detail"], r["prev"] or "")):
            return {"ok": False, "rows": len(rows), "broken_at": n}
        prev, want = r["h"], n + 1
    try:
        st, hv = _store().read_meta(_HEAD_KEY)
    except Exception:
        st, hv = "error", None
    if st == "error":
        return {"ok": False, "rows": len(rows), "broken_at": None, "error": "anchor_unreadable"}
    if isinstance(hv, dict):
        an, ah = int(hv.get("n") or 0), str(hv.get("h") or "")
        last_n = int(rows[-1]["n"]) if rows else 0
        if an > last_n or (an == last_n and an and not hmac.compare_digest(ah, str(rows[-1]["h"]))):
            return {"ok": False, "rows": len(rows), "broken_at": last_n + 1 if an > last_n else an}
    elif rows:
        return {"ok": False, "rows": len(rows), "broken_at": None, "error": "anchor_missing"}
    return {"ok": True, "rows": len(rows), "broken_at": None}


def _notify(msg: str):
    """安全與重大事件：Telegram 和 Gmail 同時通知站主，沒送到會重送（trading_alert）。只送站主本人，不寫入網站的通知中心。"""
    import trading_alert
    trading_alert.send("下單台安全通知", f"{msg}\n\n稽核紀錄 {head()}", major=True)


# ───────── TOTP（RFC 6238：HMAC-SHA1、6 位、30 秒） ─────────

def new_seed() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def _seed_bytes(seed_b32: str) -> bytes:
    s = seed_b32.strip().replace(" ", "").upper()
    return base64.b32decode(s + "=" * (-len(s) % 8))


def hotp(key: bytes, counter: int, digits: int = DIGITS) -> str:
    mac = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    o = mac[-1] & 0x0F
    v = (struct.unpack(">I", mac[o:o + 4])[0] & 0x7FFFFFFF) % (10 ** digits)
    return str(v).zfill(digits)


def totp_now(seed_b32: str, now=None) -> str:
    return hotp(_seed_bytes(seed_b32), int((time.time() if now is None else now) // STEP))


def match_step(seed_b32: str, code: str, now=None):
    """驗證碼對應的時間步（只接受目前與前後 1 步），不對回 None。三步都比對，比對時間不因位置不同。"""
    code = re.sub(r"\s", "", str(code or ""))
    if not re.fullmatch(r"[0-9]{6}", code):
        return None
    key = _seed_bytes(seed_b32)
    cur = int((time.time() if now is None else now) // STEP)
    hit = None
    for st in (cur - 1, cur, cur + 1):
        if hmac.compare_digest(hotp(key, st), code):
            hit = st
    return hit


def _enc(seed: str, sub: str) -> str:
    nonce = secrets.token_bytes(12)
    ct = _aesgcm()(_subkey("totp-enc")).encrypt(nonce, seed.encode(), ("totp|" + sub).encode())
    return "v1:" + base64.b64encode(nonce + ct).decode()


def _dec(blob: str, sub: str) -> str:
    """解不開（換過 TRADING_SECRET_KEY、資料被改）一律丟 Denied（503），不回 500 也不放行。"""
    try:
        raw = base64.b64decode(str(blob or "")[3:])
        return _aesgcm()(_subkey("totp-enc")).decrypt(raw[:12], raw[12:], ("totp|" + sub).encode()).decode()
    except Exception:
        logger.error("trading seed 無法解密（金鑰可能更換過）")
        raise Denied("seed_unreadable", "驗證器資料無法解密（金鑰可能更換過）。請用 TRADING_RESET 緊急重設後重新綁定。", 503)


def _rec_hash(code: str) -> str:
    c = re.sub(r"[^A-Z2-7]", "", str(code or "").upper())
    return hmac.new(_subkey("recovery"), c.encode(), hashlib.sha256).hexdigest()


def _new_recovery() -> str:
    s = base64.b32encode(secrets.token_bytes(7)).decode()[:10]       # 50 bits
    return s[:5] + "-" + s[5:]


# ───────── 失敗計數與鎖定（資料庫原子更新，重啟不歸零、跨實例共用） ─────────

def mfa_row(sub: str):
    return _one("SELECT * FROM trading_mfa WHERE sub=?", (sub,))


def lock_state(row, now=None) -> dict:
    now = _t(now)
    if not row:
        return {"locked": False, "hard": False, "wait": 0}
    if int(row.get("hard_locked") or 0):
        return {"locked": True, "hard": True, "wait": 0}
    wait = int(row.get("locked_until") or 0) - now
    return {"locked": wait > 0, "hard": False, "wait": max(0, wait)}


def _register_fail(sub: str, kind: str, now=None) -> dict:
    now = _t(now)
    day = 1 if kind == "totp" else 0
    out = {"locked_sec": 0, "hard": False}
    lock = None
    # 計數、讀回、鎖定、作廢交易登入放在同一筆資料庫交易（Postgres 的 UPDATE 會鎖住這一列到交易結束，
    # 兩個程序同時答錯也不會少算或晚鎖）。
    # 錯誤次數與鎖定等級只隨時間（滿 24 小時）歸零，成功解鎖不歸零：否則攻擊者可以每猜幾次就等站主正常登入一次，永遠碰不到鎖。
    # 綁定中（pending）的錯誤不算進當天次數：種子還沒啟用、保護不到任何東西，帶進啟用後只會讓站主自己被硬鎖（計時鎖照樣有效）。
    with _store()._conn() as conn:
        conn.execute("UPDATE trading_mfa SET fails = fails + 1, "
                     "fails_day = (CASE WHEN ? - day_start >= 86400 THEN 0 ELSE fails_day END) "
                     "+ (CASE WHEN state = 'active' THEN ? ELSE 0 END), "
                     "lock_level = CASE WHEN ? - day_start >= 86400 THEN 0 ELSE lock_level END, "
                     "day_start = CASE WHEN ? - day_start >= 86400 THEN ? ELSE day_start END WHERE sub=?",
                     (now, day, now, now, now, sub))
        r = conn.execute("SELECT * FROM trading_mfa WHERE sub=?", (sub,)).fetchone()
        row = dict(r) if r else {}
        if int(row.get("fails") or 0) >= LOCK_AFTER:
            lvl = int(row.get("lock_level") or 0)
            sec = min(LOCK_BASE * (2 ** lvl), LOCK_MAX)
            cur = conn.execute("UPDATE trading_mfa SET fails=0, lock_level=lock_level+1, locked_until=? "
                               "WHERE sub=? AND fails>=?", (now + sec, sub, LOCK_AFTER))
            if int(getattr(cur, "rowcount", 0) or 0):
                lock = (sec, lvl + 1)
                conn.execute("DELETE FROM trading_sessions WHERE sub=?", (sub,))   # 鎖定時已發出的交易登入一起作廢
        if kind == "totp" and row.get("state") == "active" and int(row.get("fails_day") or 0) >= HARD_LOCK_AFTER \
                and not int(row.get("hard_locked") or 0):
            cur = conn.execute("UPDATE trading_mfa SET hard_locked=1 WHERE sub=? AND hard_locked=0", (sub,))
            if int(getattr(cur, "rowcount", 0) or 0):
                out["hard"] = True
                conn.execute("DELETE FROM trading_sessions WHERE sub=?", (sub,))
    # 能送出驗證碼的人一定已經有站主的 Google 登入＋後台密碼登入，所以每一次錯誤都通知（不等累積到鎖定）。
    nth = f"今天第 {int(row.get('fails_day') or 0)} 次" if row.get("state") == "active" else "綁定中"
    _notify(("驗證碼" if kind == "totp" else "備援碼") + f"輸入錯誤（{nth}）。"
            "不是你本人的話，代表 Google 登入與後台密碼都可能外洩：請立刻更換後台密碼並登出所有裝置。")
    if lock:
        out["locked_sec"] = lock[0]
        audit("lockout", sub, lock_sec=lock[0], level=lock[1])
        _notify(f"驗證碼連續錯誤 {LOCK_AFTER} 次，已鎖定 {_mins(lock[0])} 分鐘。不是你本人操作的話，請立刻更換後台密碼並登出所有裝置。")
    if out["hard"]:
        audit("hard_lock", sub)
        _notify(f"24 小時內驗證碼錯誤達 {HARD_LOCK_AFTER} 次，交易驗證已硬鎖，只能用備援碼重設。")
    return out


# ───────── 綁定、解鎖、備援碼 ─────────

class Denied(Exception):
    def __init__(self, code: str, msg: str, status: int = 400, **extra):
        super().__init__(code)
        self.code, self.msg, self.status, self.extra = code, msg, status, extra


def enroll_start(sub: str, now=None) -> dict:
    now = _t(now)
    if not enroll_open():
        raise Denied("enroll_closed", "目前沒有開放綁定。請到 Render 暫時設定 TRADING_ENROLL=1，綁好後再刪掉。", 403)
    already = Denied("already_enrolled", "已經綁定過驗證器。要更換手機，請先用備援碼重設。", 409)
    with _LOCK:
        row = mfa_row(sub)
        if row and row.get("state") == "active":
            raise already
        if not audit("enroll_start", sub):
            raise Denied("audit_failed", "稽核紀錄寫不進去，暫停綁定。", 503)
        seed = new_seed()
        # 「不是已啟用才寫」放在同一句 SQL：另一個程序剛好在讀取與寫入之間完成啟用，也不會被換成新種子
        if not _exec("INSERT INTO trading_mfa (sub, seed_enc, state, created_at, last_step, fails, fails_day, day_start, "
                     "locked_until, lock_level, hard_locked) VALUES (?, ?, 'pending', ?, 0, 0, 0, ?, 0, 0, 0) "
                     "ON CONFLICT (sub) DO UPDATE SET seed_enc=excluded.seed_enc, state='pending', "
                     "created_at=excluded.created_at, last_step=0 WHERE trading_mfa.state <> 'active'",
                     (sub, _enc(seed, sub), now, now)):
            raise already
    _notify("有人開始綁定交易驗證器（需要你的 Google 登入＋後台密碼）。不是你本人的話，請立刻刪掉 Render 的 TRADING_ENROLL。")
    label = urllib.parse.quote("Taiwan Signal:交易")
    uri = (f"otpauth://totp/{label}?secret={seed}&issuer={urllib.parse.quote('Taiwan Signal')}"
           f"&algorithm=SHA1&digits={DIGITS}&period={STEP}")
    return {"secret": " ".join(seed[i:i + 4] for i in range(0, len(seed), 4)), "uri": uri,
            "expires_in": ENROLL_TTL}


def _check_lock(sub: str, row, now):
    ls = lock_state(row, now)
    if ls["hard"]:
        raise Denied("hard_locked", "錯誤次數過多，交易驗證已硬鎖。請用備援碼重設。", 423)
    if ls["locked"]:
        raise Denied("locked", f"錯誤次數過多，請 {_mins(ls['wait'])} 分鐘後再試。", 429, wait=ls["wait"])


def enroll_confirm(sub: str, code: str, now=None) -> list:
    now = _t(now)
    with _LOCK:
        row = mfa_row(sub)
        if not row or row.get("state") != "pending":
            raise Denied("no_pending", "沒有進行中的綁定，請重新開始。", 409)
        if now - int(row.get("created_at") or 0) >= ENROLL_TTL:
            raise Denied("enroll_expired", "綁定逾時（10 分鐘），請重新開始。", 409)
        _check_lock(sub, row, now)
        st = match_step(_dec(row["seed_enc"], sub), code, now)
        if st is None:
            _register_fail(sub, "totp", now)
            audit("enroll_confirm", sub, result="fail")
            raise Denied("bad_code", "驗證碼不正確。", 401)
        if not audit("enroll_confirm", sub, result="ok"):
            raise Denied("audit_failed", "稽核紀錄寫不進去，暫停綁定。", 503)
        codes = [_new_recovery() for _ in range(RECOVERY_CODES)]
        # 啟用與 10 組備援碼放在同一筆資料庫交易：中途失敗就整筆不生效，不會出現「已啟用但備援碼不齊」
        with _store()._conn() as conn:
            cur = conn.execute("UPDATE trading_mfa SET state='active', confirmed_at=?, last_step=?, fails=0 "
                               "WHERE sub=? AND state='pending' AND created_at=? AND seed_enc=?",
                               (now, st, sub, int(row["created_at"]), row["seed_enc"]))
            if not int(getattr(cur, "rowcount", 0) or 0):
                raise Denied("no_pending", "綁定狀態已改變，請重新開始。", 409)
            conn.execute("DELETE FROM trading_recovery WHERE sub=?", (sub,))
            for c in codes:
                conn.execute("INSERT INTO trading_recovery (sub, code_hash, used_at) VALUES (?, ?, NULL)",
                             (sub, _rec_hash(c)))
    _notify("交易驗證器綁定完成。請把備援碼抄在紙上收好，並刪掉 Render 的 TRADING_ENROLL。")
    return codes


def verify_code(sub: str, code: str, purpose: str = "unlock", now=None) -> int:
    """驗證一組滾動碼並「用掉」它（同一個時間步只能用一次）。成功回時間步；失敗丟 Denied。"""
    now = _t(now)
    with _LOCK:
        row = mfa_row(sub)
        if not row or row.get("state") != "active":
            raise Denied("not_enrolled", "尚未綁定驗證器。", 409)
        _check_lock(sub, row, now)
        st = match_step(_dec(row["seed_enc"], sub), code, now)
        if st is None:
            _register_fail(sub, "totp", now)
            audit(purpose, sub, result="fail", reason="bad_code")
            raise Denied("bad_code", "驗證碼不正確。", 401)
        # 原子用掉：只有「比上次接受的時間步更新」才更新得到（兩個請求同時送同一組碼，只有一個成功）
        if not _exec("UPDATE trading_mfa SET last_step=?, fails=0 "
                     "WHERE sub=? AND state='active' AND last_step < ? AND hard_locked=0 AND locked_until <= ?",
                     (st, sub, st, now)):
            _register_fail(sub, "totp", now)
            audit(purpose, sub, result="fail", reason="replay")
            raise Denied("replay", "這組驗證碼已經用過，請等手機上出現下一組。", 401)
    return st


def recovery_remaining(sub: str) -> int:
    r = _one("SELECT COUNT(*) AS c FROM trading_recovery WHERE sub=? AND used_at IS NULL", (sub,))
    return int((r or {}).get("c") or 0)


def recover(sub: str, code: str, now=None):
    """用一組備援碼重設驗證器：舊種子、所有交易登入、其餘備援碼全部作廢。之後要重新綁定（需要 TRADING_ENROLL=1）。"""
    now = _t(now)
    with _LOCK:
        row = mfa_row(sub)
        if not row or row.get("state") != "active":
            raise Denied("not_enrolled", "尚未綁定驗證器，不需要重設。", 409)
        wait = int(row.get("locked_until") or 0) - now      # 硬鎖時也要套計時鎖（備援碼不能無限次猜）
        if wait > 0:
            raise Denied("locked", f"錯誤次數過多，請 {_mins(wait)} 分鐘後再試。", 429, wait=wait)
        if not audit("recover", sub, result="attempt"):
            raise Denied("audit_failed", "稽核紀錄寫不進去，暫停重設。", 503)
        # 用掉備援碼與作廢舊驗證器、其餘備援碼、所有交易登入放在同一筆資料庫交易
        with _store()._conn() as conn:
            cur = conn.execute("UPDATE trading_recovery SET used_at=? WHERE sub=? AND code_hash=? AND used_at IS NULL",
                               (now, sub, _rec_hash(code)))
            ok = bool(int(getattr(cur, "rowcount", 0) or 0))
            if ok:
                conn.execute("DELETE FROM trading_mfa WHERE sub=?", (sub,))
                conn.execute("DELETE FROM trading_recovery WHERE sub=?", (sub,))
                conn.execute("DELETE FROM trading_sessions WHERE sub=?", (sub,))
        if not ok:
            _register_fail(sub, "recovery", now)
            audit("recover", sub, result="fail")
            raise Denied("bad_code", "備援碼不正確或已經用過。", 401)
        audit("recover", sub, result="ok")
    _notify("已用備援碼重設交易驗證器，舊的驗證器與所有交易登入都已失效。不是你本人操作的話，請立刻更換後台密碼並登出所有裝置。")


# ───────── 交易登入（伺服器端、可撤銷、綁定本次會員與後台登入） ─────────

def place(ip: str, ua: str) -> str:
    """這次連線的「網路＋裝置種類」短碼（不可逆）：IPv4 取前三段、IPv6 取 /48，瀏覽器只取大類。交易登入綁這個。"""
    import login_watch
    net = login_watch.net_of(ip)
    return hmac.new(_subkey("place"), f"{net}|{login_watch.session_kind(ua)}".encode(), hashlib.sha256).hexdigest()[:16]


def last_place() -> str:
    """上一次解鎖的網路＋裝置短碼；沒有回空字串。"""
    r = _one("SELECT detail FROM trading_audit WHERE action='unlock' AND detail LIKE ? ORDER BY n DESC LIMIT 1", ('%"result":"ok"%',))
    try:
        return str(json.loads(r["detail"]).get("reason") or "") if r else ""
    except Exception:
        return ""


HOLD_SEC = 24 * 3600


def hold_left(now=None) -> int:
    """用備援碼或緊急重設換過驗證器之後的冷卻秒數（24 小時）：這段期間可以看、可以停，不能調高權限或送單。
    備援碼被偷走時，站主有一天的時間發現。讀不到就丟例外（呼叫端當成不能送）。"""
    now, left = _t(now), 0
    with _store()._conn() as conn:
        rows = conn.execute("SELECT at, detail FROM trading_audit WHERE action IN ('recover','break_glass') AND at >= ? ORDER BY n DESC",
                            (datetime.fromtimestamp(now - HOLD_SEC, _TPE).isoformat(timespec="seconds"),)).fetchall()
    failed = False
    for r in rows:                                  # 新到舊：「嘗試」後面沒有「失敗」也算（重設成功、但成功那一列沒寫進去）
        res = json.loads(r["detail"]).get("result")
        if res == "ok" or (res == "attempt" and not failed):
            left = max(left, int(datetime.fromisoformat(r["at"]).timestamp()) + HOLD_SEC - now)
        failed = res == "fail"
    return max(0, left)


def moved(tok: str) -> bool:
    """這個交易登入還沒過期，卻和開啟時的網路、裝置或登入不同：立刻關掉、留紀錄、通知站主。回傳有沒有這種情形。
    （check_session 已經判定無效時才呼叫；關掉之後同一個 cookie 不會再觸發第二次。）"""
    now = _t(None)
    r = _one("SELECT sub, last_at, abs_exp FROM trading_sessions WHERE sid_hash=?", (_h(tok),)) if tok and len(tok) <= 100 else None
    if not r or now - int(r["last_at"] or 0) >= IDLE_TTL or now >= int(r["abs_exp"] or 0):
        return False
    if not close_session(tok):
        return False
    audit("session_blocked", str(r["sub"]), result="ok", reason="place_changed")
    _notify("交易登入換了網路、裝置或登入身分，已自動上鎖。是你自己換網路的話，重新輸入 6 位數即可；不是的話，請按「全部停止」並登出所有後台登入。")
    return True


def _bind(member_tok: str) -> str:
    """會員登入憑證的雜湊；帶了「|網路裝置短碼」時接在後面（登出時只比對前面的憑證雜湊，換到哪裡登出都關得掉）。"""
    tok, sep, pl = str(member_tok or "").rpartition("|")
    return _h(tok) + ":" + pl if sep else _h(pl)


def open_session(sub: str, member_tok: str, admin_sid: str, now=None, place: str = "") -> str:
    now = _t(now)
    if not audit("unlock", sub, result="ok", **({"reason": place} if place else {})):
        raise Denied("audit_failed", "稽核紀錄寫不進去，暫停交易登入。", 503)
    sid = secrets.token_urlsafe(32)
    # 同時只允許一個交易登入（資料庫唯一索引＋同一筆交易）；寫入當下再確認驗證器仍是啟用、沒被鎖
    # （驗證碼通過到這裡之間，別的請求可能剛把它鎖住或重設）。
    with _store()._conn() as conn:
        conn.execute("DELETE FROM trading_sessions WHERE sub=? OR abs_exp < ?", (sub, now))
        cur = conn.execute(
            "INSERT INTO trading_sessions (sid_hash, sub, member_bind, admin_bind, created_at, last_at, abs_exp) "
            "SELECT ?, ?, ?, ?, ?, ?, ? WHERE EXISTS (SELECT 1 FROM trading_mfa WHERE sub=? AND state='active' "
            "AND hard_locked=0 AND locked_until <= ?) "
            "ON CONFLICT (sub) DO UPDATE SET sid_hash=excluded.sid_hash, member_bind=excluded.member_bind, "
            "admin_bind=excluded.admin_bind, created_at=excluded.created_at, last_at=excluded.last_at, "
            "abs_exp=excluded.abs_exp",
            (_h(sid), sub, _bind(member_tok), _h(admin_sid), now, now, now + ABS_TTL, sub, now))
        if not int(getattr(cur, "rowcount", 0) or 0):
            raise Denied("state_changed", "驗證器狀態剛改變（鎖定或重設），請重新整理。", 409)
    return sid


def page_key(tok: str) -> str:
    """這次解鎖的頁面鑰匙：由交易 cookie 和伺服器金鑰算出，只在解鎖成功時回一次，頁面放在記憶體、不存起來。
    cookie 是 HttpOnly，其他頁面的程式碼讀不到也算不出來，所以光有登入狀態不能操作下單台。"""
    return hmac.new(_subkey("page"), tok.encode(), hashlib.sha256).hexdigest() if tok else ""


def page_ok(tok: str, key: str) -> bool:
    return bool(tok and key) and hmac.compare_digest(page_key(tok).encode(), str(key)[:80].encode("utf-8", "replace"))


def check_session(tok: str, sub: str, member_tok: str, admin_sid: str, touch: bool = True, now=None):
    """有效回 {expires_in}；無效回 None。"""
    now = _t(now)
    if not tok or len(tok) > 100:
        return None
    try:
        row = _one("SELECT s.*, m.state AS mfa_state, m.hard_locked AS mfa_hard, m.locked_until AS mfa_locked "
                   "FROM trading_sessions s JOIN trading_mfa m ON m.sub = s.sub WHERE s.sid_hash=?", (_h(tok),))
    except Exception:
        return None
    if not row or row.get("mfa_state") != "active" or int(row.get("mfa_hard") or 0) \
            or int(row.get("mfa_locked") or 0) > now:
        return None
    if not (hmac.compare_digest(str(row.get("sub") or ""), sub)
            and hmac.compare_digest(str(row.get("member_bind") or ""), _bind(member_tok))
            and hmac.compare_digest(str(row.get("admin_bind") or ""), _h(admin_sid))):
        return None
    idle = now - int(row.get("last_at") or 0)
    if idle >= IDLE_TTL or now >= int(row.get("abs_exp") or 0):
        return None
    if touch:
        _exec("UPDATE trading_sessions SET last_at=? WHERE sid_hash=?", (now, _h(tok)))
        idle = 0
    return {"expires_in": min(IDLE_TTL - idle, int(row["abs_exp"]) - now), "abs_left": int(row["abs_exp"]) - now}


def close_session(tok: str) -> bool:
    """回傳有沒有關掉一個交易登入。資料庫出錯丟 Denied（503）：不能在沒刪掉的情況下回報「已上鎖」。"""
    if not tok or len(tok) > 100:
        return False
    try:
        return _exec("DELETE FROM trading_sessions WHERE sid_hash=?", (_h(tok),)) > 0
    except Exception as e:
        logger.error(f"trading close_session: {type(e).__name__}")
        raise Denied("revoke_failed", "上鎖失敗（資料庫暫時無法寫入），交易登入可能仍有效，請稍後再按一次。", 503)


def revoke_member_bind(member_tok: str):
    """會員登出時呼叫：綁在這次會員登入上的交易登入一起作廢（不靠瀏覽器刪 cookie）。回傳有沒有確定作廢。"""
    if not member_tok or not enabled():      # 功能沒開就不碰資料庫（也不在登出時建表）
        return True
    try:
        if not ensure_tables():
            return False
        _exec("DELETE FROM trading_sessions WHERE substr(member_bind, 1, 64)=?", (_h(member_tok),))
        return True
    except Exception as e:
        logger.error(f"trading revoke_member_bind: {type(e).__name__}")
        return False


def break_glass(sub: str) -> bool:
    """TRADING_RESET=<sub>:<字>：站主在 Render 設定的緊急重設。同一個值只執行一次（記在 meta），之後重新綁定。
    回傳這次有沒有執行重設。"""
    raw = _env("TRADING_RESET")
    if not raw or ":" not in raw:
        return False
    want, word = raw.split(":", 1)
    if not word or not hmac.compare_digest(want.strip().encode(), sub.encode()):
        return False
    key = "trading_reset_done:" + hmac.new(_subkey("reset"), raw.encode(), hashlib.sha256).hexdigest()[:24]
    from state_store import USE_PG
    ins = ("INSERT INTO meta(key,value,updated_at) VALUES(?,?,?) ON CONFLICT (key) DO NOTHING" if USE_PG
           else "INSERT OR IGNORE INTO meta(key,value,updated_at) VALUES(?,?,?)")
    # 「這個值已用過」的標記和刪除放在同一筆資料庫交易：刪除失敗就一起回滾，下次請求再試，不會白白用掉這個值。
    # 標記已存在（rowcount 0）＝用過了，不重設（不能每個請求都重設）。
    with _store()._conn() as conn:
        cur = conn.execute(ins, (key, json.dumps({"at": _now_iso()}), datetime.now(_TPE).isoformat()))
        if not int(getattr(cur, "rowcount", 0) or 0):
            return False
        conn.execute("DELETE FROM trading_mfa WHERE sub=?", (sub,))
        conn.execute("DELETE FROM trading_recovery WHERE sub=?", (sub,))
        conn.execute("DELETE FROM trading_sessions WHERE sub=?", (sub,))
    audit("break_glass", sub, result="ok")
    _notify("已依 Render 的 TRADING_RESET 緊急重設交易驗證器，舊驗證器、備援碼與交易登入全部失效。請重新綁定後刪掉 TRADING_RESET。")
    return True
