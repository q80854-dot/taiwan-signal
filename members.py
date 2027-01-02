"""會員（Google 登入）與每人自己的自選股。

設計：
- 登入只用 Google（OpenID Connect 授權碼流程）。我們不保管任何密碼。
- 需要 Render 環境變數：GOOGLE_CLIENT_ID、GOOGLE_CLIENT_SECRET（Google Cloud 建立的 OAuth 用戶端）。
  選填：PUBLIC_BASE_URL（例如 https://taiwan-signal.onrender.com，之後換自訂網域改這裡）、SESSION_SECRET（簽名金鑰，沒設就由 client secret 衍生）。
  沒設定 = 登入功能關閉（/api/me 回 login_enabled=false），網站其他功能照舊。
- 登入狀態：簽名 cookie ts_member（HttpOnly、Secure、SameSite=Lax，30 天），內容只有會員識別碼與到期時間。
- 授權流程防護：state（防 CSRF）＋ nonce（防重放），存在簽名 cookie ts_oauth（10 分鐘）；id_token 直接從 Google 的 token 端點（TLS）取得，並檢查 iss／aud／exp／nonce／email_verified。
- 變更類 API（POST／DELETE）一律要求 header X-TS: 1，並只接受已登入者。
- 資料表：members、member_groups、member_watch（Postgres／SQLite 共用語法）。
"""
import base64
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import threading
import time
import urllib.parse
import zlib
from datetime import datetime, timedelta, timezone
from functools import wraps
from typing import Dict, List, Optional

import requests
from flask import Blueprint, g, jsonify, redirect, request, Response

import owner_audit
import stepup
import owner_login
import site_settings
import vault
from request_safety import client_ip, json_body, rate_key, same_text

logger = logging.getLogger(__name__)
bp = Blueprint("members", __name__)

COOKIE = "ts_member"
OAUTH_COOKIE = "ts_oauth"
SESSION_TTL = 30 * 24 * 3600
OWNER_SESSION_TTL = 7 * 24 * 3600      # 2026-12-27 OWNER-1227-OWNER-SESSION（C3）：站主登入有效 7 天，會員照舊 30 天
OAUTH_TTL = 600
MAX_GROUPS = 10
MAX_PER_GROUP = 100
MAX_ALERTS = 100            # 每位會員最多設定的到價提醒檔數
MAX_LEVELS = 3              # 每檔每個方向最多幾個價位（第一個在 member_alerts，其餘在 member_alert_levels）
MAX_NOTES = 100             # 每位會員保留的站內通知則數（超過自動清掉最舊的）
DEFAULT_GROUP = "自選股"
GOOGLE_AUTH = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN = "https://oauth2.googleapis.com/token"
_CODE_RE = re.compile(r"^[0-9A-Z]{4,7}$")
_ready = {"ok": False}


# ───────── 設定與簽名 ─────────
def client_id() -> str:
    return os.environ.get("GOOGLE_CLIENT_ID", "").strip()


def _client_secret() -> str:
    return os.environ.get("GOOGLE_CLIENT_SECRET", "").strip()


def enabled() -> bool:
    return bool(client_id() and _client_secret())


def _in_production() -> bool:
    """是否跑在正式環境：Render 會注入 RENDER／RENDER_SERVICE_ID；搬到別的平台時設 APP_ENV=production（12/26，
    原本只看 RENDER，換平台就會被當成本機單人模式）。本機／單人研究環境沒有這些變數。"""
    return bool(os.environ.get("RENDER") or os.environ.get("RENDER_SERVICE_ID")
                or os.environ.get("APP_ENV", "").strip().lower() == "production")


def login_wall_off() -> bool:
    """REQUIRE_LOGIN=0（關掉登入牆）現在是否生效。
    ★ 12/26 站主要求「一定要用 Google 帳號登入，不能從別的管道繞過」：正式環境不再接受這個開關，
    設了也照樣要登入（健檢會提醒把它刪掉）。本機與測試環境照舊。"""
    return os.environ.get("REQUIRE_LOGIN", "1").strip() == "0" and not _in_production()


def login_misconfigured_in_prod() -> bool:
    """★ 資安（2026-11-28 全站稽核）：正式環境本應啟用 Google 登入，卻偵測不到設定 → 判定為「登入設定遺失」。
    此情況一律 fail-closed（擋下、非全開），避免環境變數誤刪／金鑰失效時後台對外全開。
    ★ 12/26：正式環境不再有「刻意關登入」這個例外（REQUIRE_LOGIN=0 不生效）；本機（無 RENDER）不受影響。"""
    return _in_production() and not enabled()


def _key() -> bytes:
    base = os.environ.get("SESSION_SECRET", "").strip() or _client_secret()
    return hashlib.sha256(("taiwan-signal-members-v1|" + base).encode()).digest()


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _gen(m) -> str:
    """帳號「世代」：建立帳號時產生的隨機值 gen（刪帳後同一個 Google 帳號重新註冊會拿到新值，與時鐘無關）。
    舊帳號尚未補上 gen（下次登入時由 upsert 補）之前，退回用建立時間字串的雜湊。"""
    m = m or {}
    if m.get("gen"):
        return hashlib.sha256(("g:" + str(m["gen"])).encode()).hexdigest()[:16]
    return hashlib.sha256(str(m.get("created_at") or "").encode()).hexdigest()[:16]


def sign(payload: dict) -> str:
    # ★ 2026-12-06：登入 cookie（有 sub）一律綁定簽發當下的帳號世代 g，刪帳重建後舊 cookie 對不上就作廢。
    if payload.get("sub") and "g" not in payload:
        try:
            m = get_member(payload["sub"])
        except Exception:
            m = None
        if m:
            payload = dict(payload, g=_gen(m))
    body = _b64(json.dumps(payload, separators=(",", ":")).encode())
    return body + "." + hmac.new(_key(), body.encode(), hashlib.sha256).hexdigest()


def unsign(tok: str):
    """簽名正確且未過期才回傳內容，否則 None。"""
    try:
        body, sig = (tok or "").rsplit(".", 1)
        if not hmac.compare_digest(sig, hmac.new(_key(), body.encode(), hashlib.sha256).hexdigest()):
            return None
        p = json.loads(_unb64(body))
        return p if p.get("exp", 0) > time.time() else None
    except Exception:
        return None


def _base_url() -> str:
    b = os.environ.get("PUBLIC_BASE_URL", "").strip().rstrip("/")
    if b:
        return b
    return request.url_root.rstrip("/").replace("http://", "https://", 1)


def _redirect_uri() -> str:
    return _base_url() + "/auth/google/callback"


# ───────── 資料庫 ─────────
def _must():
    """安全寫入一定真的試一次（state_store.must_try）。"""
    import state_store
    return state_store.must_try()


def _store():
    from state_store import store
    return store


def _my_ddl() -> str:
    """個人事件與通知的資料表（12/28）：定義放在各自的模組，跟著會員資料表一起建立。"""
    import member_devices
    import my_events
    import my_feed
    import webpush
    return my_events.DDL + my_feed.DDL + webpush.DDL + member_devices.DDL


def ensure_tables():
    if _ready["ok"]:
        return
    ddl = """
        CREATE TABLE IF NOT EXISTS members (
            sub TEXT PRIMARY KEY, email TEXT, name TEXT, created_at TEXT, last_login TEXT, gen TEXT
        );
        CREATE TABLE IF NOT EXISTS member_groups (
            sub TEXT, grp TEXT, sort_no INTEGER, PRIMARY KEY (sub, grp)
        );
        CREATE TABLE IF NOT EXISTS member_watch (
            sub TEXT, grp TEXT, code TEXT, name TEXT, market TEXT, added_at TEXT, PRIMARY KEY (sub, grp, code)
        );
        CREATE TABLE IF NOT EXISTS member_status (
            sub TEXT PRIMARY KEY, disabled INTEGER DEFAULT 0, sess_ver INTEGER DEFAULT 0, login_count INTEGER DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS login_events (
            id TEXT PRIMARY KEY, at TEXT, sub TEXT, email TEXT, ok INTEGER, reason TEXT, ip_hash TEXT, ua TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_login_events_ip ON login_events(ip_hash, ok);
        CREATE TABLE IF NOT EXISTS member_prefs (
            sub TEXT PRIMARY KEY, prefs TEXT, updated_at TEXT
        );
        CREATE TABLE IF NOT EXISTS member_alerts (
            sub TEXT, code TEXT, name TEXT, market TEXT, target REAL, stop REAL,
            enabled INTEGER DEFAULT 1, created_at TEXT, fired TEXT, PRIMARY KEY (sub, code)
        );
        CREATE TABLE IF NOT EXISTS member_alert_levels (
            sub TEXT, code TEXT, side TEXT, price TEXT, created_at TEXT, fired TEXT, PRIMARY KEY (sub, code, side, price)
        );
        CREATE TABLE IF NOT EXISTS member_notes (
            id TEXT PRIMARY KEY, sub TEXT, at TEXT, kind TEXT, title TEXT, body TEXT, code TEXT, read INTEGER DEFAULT 0
        );
        CREATE INDEX IF NOT EXISTS idx_member_notes_sub ON member_notes(sub, at);
        CREATE TABLE IF NOT EXISTS member_drawings (
            sub TEXT, code TEXT, data TEXT, rev INTEGER, updated_at TEXT, PRIMARY KEY (sub, code)
        );
        CREATE TABLE IF NOT EXISTS member_records (
            sub TEXT, code TEXT, data TEXT, rev INTEGER, updated_at TEXT, PRIMARY KEY (sub, code)
        );
        CREATE TABLE IF NOT EXISTS member_consent (
            sub TEXT, ver TEXT, at TEXT, PRIMARY KEY (sub, ver)
        );
        CREATE TABLE IF NOT EXISTS member_revoked (
            h TEXT PRIMARY KEY, exp BIGINT
        );
    """ + __import__("price_alerts").DDL + _my_ddl()
    with _store()._conn() as conn:
        conn.executescript(ddl)
    # 2026-10-20：暫時停權（自動到期）新增欄位；既有資料表用 ALTER 補上，重複執行時忽略「已存在」。
    # ★ 2026-10-24 根因修正：這段 ALTER 原本和上面的 CREATE 共用同一個交易。Postgres 一旦有
    # 一條陳述句出錯，整個交易就會進入 aborted 狀態，commit 時等同全部回滾——所以每次部署後
    # ALTER 因「欄位已存在」而失敗，就把上面新加的 member_prefs／member_alerts／member_notes
    # 的 CREATE 一起回滾掉，導致 production（Postgres）一直說這些表不存在、API 噴 UndefinedTable。
    # （SQLite 不會這樣中止整個交易，所以本機測試過得了、沒抓到。）改成放在獨立交易：即使這條
    # ALTER 失敗也只回滾它自己，不影響上面的建表。
    from state_store import USE_PG                # Postgres 用 IF NOT EXISTS：每次重啟不再在資料庫日誌留四筆假錯誤（12/30）
    try:
        with _store()._conn() as conn:
            conn.execute("ALTER TABLE member_status ADD COLUMN IF NOT EXISTS disabled_until TEXT" if USE_PG
                         else "ALTER TABLE member_status ADD COLUMN disabled_until TEXT")
    except Exception:
        pass
    # Codex 第 10 輪：status_of() 一定會查 disabled_until；補欄位沒成功就不標記就緒，下次再整組重試（否則登入會一直失敗）
    try:
        with _store()._conn() as conn:
            conn.execute("SELECT disabled_until FROM member_status WHERE 1=0").fetchall()
    except Exception as e:
        logger.error(f"member_status.disabled_until 欄位遷移未完成，下次會員請求再試: {type(e).__name__}")
        return
    # 2026-12-06：帳號世代（建立帳號時產生的隨機值，登入 cookie 綁定它；刪帳重建就換新值）。
    # 和上面 disabled_until 一樣只在建表時補一次欄位（獨立交易）；請求路徑不跑 DDL（Codex 第 8 輪）。
    alter_err = None
    try:
        with _store()._conn() as conn:
            conn.execute("ALTER TABLE members ADD COLUMN IF NOT EXISTS gen TEXT" if USE_PG
                         else "ALTER TABLE members ADD COLUMN gen TEXT")
    except Exception as e:
        alter_err = type(e).__name__          # 欄位已存在也會到這裡，下面以探測結果為準
    r = _gen_probe()
    if r == "ok":
        _GENCOL.update(ok=True, store=id(_store()))
    else:   # Codex 第 9 輪 LOW：遷移沒完成一定留下錯誤紀錄（含 ALTER 的例外類型）
        logger.error(f"members.gen 欄位遷移未完成（探測：{r}，ALTER：{alter_err}）；"
                     + ("暫時改用舊版查詢（之後每次查詢都會重新探測，欄位補好就自動切回；本程序重新啟動時再嘗試補欄位）"
                        if r == "missing" else "下次會員請求再試"))
        if r == "error":
            return                             # 資料庫暫時連不上：不標記就緒，下次再整組重試
    _ready["ok"] = True


# 2026-12-06（Codex 第 5～8 輪）：gen 欄位是否可用。
# - 只探測（SELECT），請求路徑不跑 DDL；補欄位只在 ensure_tables 建表時做一次。
# - 只有「這一次」探測確認缺欄（資料庫明確回報沒有 gen 欄位）才走舊版查詢／寫入；
#   連線短暫中斷等其他錯誤照常走 gen 版（資料庫真的壞了，那次查詢本來就會失敗），不會把有效登入判成無效。
# - 欄位確認存在後就記住（綁定目前的資料庫物件；換資料庫時重新判斷）。
_GENCOL = {"ok": False, "store": None}


def _gen_probe() -> str:
    """"ok"＝欄位存在；"missing"＝資料庫明確回報沒有 gen 欄位；"error"＝其他（暫時性）錯誤。"""
    try:
        with _store()._conn() as conn:
            conn.execute("SELECT gen FROM members WHERE 1=0").fetchall()
        return "ok"
    except Exception as e:
        msg = str(e).lower()
        if "gen" in msg and ("no such column" in msg or "does not exist" in msg):
            return "missing"
        logger.warning(f"members.gen 欄位探測暫時失敗: {type(e).__name__}")
        return "error"


def _gen_col() -> bool:
    """True＝使用 gen 欄位；只有這一次探測確認缺欄才回 False（不沿用舊的判定）。"""
    sid = id(_store())
    if _GENCOL["ok"] and _GENCOL["store"] == sid:
        return True
    r = _gen_probe()
    if r == "ok":
        _GENCOL.update(ok=True, store=sid)
    return r != "missing"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def upsert_member(sub: str, email: str, name: str, check_seat: bool = False):
    ensure_tables()

    def _rest(conn):   # 會員列、預設群組、狀態列在同一筆交易（Codex 第 4 輪：不留下不完整帳號）
        conn.execute("INSERT INTO member_groups (sub, grp, sort_no) VALUES (?, ?, 0) ON CONFLICT (sub, grp) DO NOTHING",
                     (sub, DEFAULT_GROUP))
        conn.execute("INSERT INTO member_status (sub, disabled, sess_ver, login_count) VALUES (?, 0, 0, 1) "
                     "ON CONFLICT (sub) DO UPDATE SET login_count=member_status.login_count+1", (sub,))
    if _gen_col():
        with _store()._conn() as conn:
            if check_seat:
                _seat_check(conn, sub, email)
            conn.execute(
                "INSERT INTO members (sub, email, name, created_at, last_login, gen) VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT (sub) DO UPDATE SET email=EXCLUDED.email, name=EXCLUDED.name, last_login=EXCLUDED.last_login, "
                "gen=COALESCE(members.gen, EXCLUDED.gen)",
                (sub, vault.enc("members.email", sub, email), vault.enc("members.name", sub, name), _now(), _now(), secrets.token_hex(16)))
            _rest(conn)
    else:
        # gen 欄位確認不在（遷移失敗）：照舊寫入，世代退回用建立時間（Codex 第 3 輪：遷移失敗不能讓登入整個壞掉）
        with _store()._conn() as conn:
            if check_seat:
                _seat_check(conn, sub, email)
            conn.execute(
                "INSERT INTO members (sub, email, name, created_at, last_login) VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT (sub) DO UPDATE SET email=EXCLUDED.email, name=EXCLUDED.name, last_login=EXCLUDED.last_login",
                (sub, vault.enc("members.email", sub, email), vault.enc("members.name", sub, name), _now(), _now()))
            _rest(conn)
    invalidate_member(sub)


def member_cap() -> int:
    """最多幾位會員（站主不算）。站主 12/31 訂 30 位，可以在系統工具調整。"""
    return site_settings.get("cap")


_seat_lock = threading.Lock()
_SEAT_DB_LOCK = 7272026123101          # Postgres 鎖編號（只給加入會員用）


class SeatsFull(Exception):
    """名額已滿。"""


def _seat_check(conn, sub: str, email: str) -> None:
    """和寫入同一筆交易：先取得資料庫鎖再數，部署交接時新舊兩個實例也不會各收一位（12/31）。"""
    from state_store import USE_PG
    if is_owner({"sub": sub, "email": email}):
        return
    cap = member_cap()
    if USE_PG:
        conn.execute("SELECT pg_advisory_xact_lock(?)", (_SEAT_DB_LOCK,))
    rows = [vault.person(r) for r in conn.execute("SELECT sub, email FROM members").fetchall()]
    if not any(r["sub"] == sub for r in rows) and sum(not is_owner(r) for r in rows) >= cap:
        raise SeatsFull()


def _joined_notice() -> None:
    """有新會員加入時通知站主：只寫人數，不寫是誰。背景送，不拖慢登入。"""
    def go():
        try:
            import scheduled_jobs
            scheduled_jobs._notify_owner(f"有新會員加入，目前 {seats_used()}／{member_cap()} 位。不認得的話，到「會員」頁停權。", private=True)
        except Exception as e:
            logger.warning(f"新會員通知：{type(e).__name__}")
    threading.Thread(target=go, daemon=True, name="joined-notice").start()


def seats_used() -> int:
    """會員數（停權的也算、站主不算）；資料庫讀不到就往上丟，不可當成還有名額。"""
    ensure_tables()
    with _store()._conn() as conn:
        return sum(not is_owner(vault.person(r)) for r in conn.execute("SELECT sub, email FROM members").fetchall())


def seats_full(sub: str, email: str) -> bool:
    """新帳號還能不能加入。站主和既有會員不受名額限制。"""
    return not (is_owner({"sub": sub, "email": email}) or get_member(sub)) and seats_used() >= member_cap()


def get_member(sub: str):
    ensure_tables()
    # gen 欄位確認不在（遷移失敗）時才退回舊查詢，世代改用建立時間（Codex 第 3／5 輪）
    q = "SELECT sub, email, name, created_at, gen FROM members WHERE sub=?" if _gen_col() else \
        "SELECT sub, email, name, created_at FROM members WHERE sub=?"
    with _store()._conn() as conn:
        r = conn.execute(q, (sub,)).fetchone()
    return vault.person(r) if r else None


def groups_of(sub: str):
    ensure_tables()
    with _store()._conn() as conn:
        gs = [r["grp"] for r in conn.execute("SELECT grp FROM member_groups WHERE sub=? ORDER BY sort_no, grp", (sub,)).fetchall()]
        cnt = {r["grp"]: r["n"] for r in conn.execute(
            "SELECT grp, COUNT(*) AS n FROM member_watch WHERE sub=? GROUP BY grp", (sub,)).fetchall()}
    return [{"name": g, "count": cnt.get(g, 0)} for g in gs]


def _mine(sub: str) -> dict:
    """{代號: [在哪幾個清單]}：畫面上的星號要看全部清單，不是只看第一個。"""
    out = {}
    with _store()._conn() as conn:
        for r in conn.execute("SELECT code, grp FROM member_watch WHERE sub=? ORDER BY grp", (sub,)).fetchall():
            out.setdefault(r["code"], []).append(r["grp"])
    return out


def items_of(sub: str, grp: str):
    ensure_tables()
    with _store()._conn() as conn:
        rows = conn.execute("SELECT code, name, market, added_at FROM member_watch WHERE sub=? AND grp=? ORDER BY added_at",
                            (sub, grp)).fetchall()
    return [dict(r) for r in rows]


def _lock_group(conn, sub: str, grp: str) -> bool:
    """鎖住這個清單到交易結束（兩個分頁同時加股票時，100 檔上限才算得準）；清單不存在回 False。"""
    return (conn.execute("UPDATE member_groups SET sub=sub WHERE sub=? AND grp=?", (sub, grp)).rowcount or 0) > 0


def add_item(sub: str, grp: str, code: str, name: str, market: str) -> str:
    """回傳 ok／group_missing／full。"""
    ensure_tables()
    with _store()._conn() as conn:
        if not _lock_group(conn, sub, grp):
            return "group_missing"
        n = conn.execute("SELECT COUNT(*) AS n FROM member_watch WHERE sub=? AND grp=?", (sub, grp)).fetchone()["n"]
        have = conn.execute("SELECT 1 FROM member_watch WHERE sub=? AND grp=? AND code=?", (sub, grp, code)).fetchone()
        if not have and n >= MAX_PER_GROUP:
            return "full"
        conn.execute("INSERT INTO member_watch (sub, grp, code, name, market, added_at) VALUES (?, ?, ?, ?, ?, ?) "
                     "ON CONFLICT (sub, grp, code) DO NOTHING", (sub, grp, code, name, market, _now()))
    return "ok"


def add_items(sub: str, grp: str, stocks: List[Dict]) -> Optional[Dict]:
    """一次加入多檔（同一筆交易）。回傳 {added, already, full}（代號清單）；清單不存在回 None。順序照傳入的，滿了就停。"""
    ensure_tables()
    out = {"added": [], "already": [], "full": []}
    with _store()._conn() as conn:
        if not _lock_group(conn, sub, grp):
            return None
        have = {r["code"] for r in conn.execute("SELECT code FROM member_watch WHERE sub=? AND grp=?", (sub, grp)).fetchall()}
        for s in stocks:
            c = s["code"]
            if c in have:
                out["already"].append(c)
            elif len(have) >= MAX_PER_GROUP:
                out["full"].append(c)
            else:
                conn.execute("INSERT INTO member_watch (sub, grp, code, name, market, added_at) VALUES (?, ?, ?, ?, ?, ?) "
                             "ON CONFLICT (sub, grp, code) DO NOTHING", (sub, grp, c, s.get("name", ""), s.get("market", ""), _now()))
                have.add(c)
                out["added"].append(c)
    return out


def remove_item(sub: str, grp: str, code: str):
    ensure_tables()
    with _store()._conn() as conn:
        conn.execute("DELETE FROM member_watch WHERE sub=? AND grp=? AND code=?", (sub, grp, code))


def add_group(sub: str, name: str) -> str:
    ensure_tables()
    with _store()._conn() as conn:
        gs = conn.execute("SELECT COUNT(*) AS n FROM member_groups WHERE sub=?", (sub,)).fetchone()["n"]
        if gs >= MAX_GROUPS:
            return "full"
        if conn.execute("SELECT 1 FROM member_groups WHERE sub=? AND grp=?", (sub, name)).fetchone():
            return "exists"
        conn.execute("INSERT INTO member_groups (sub, grp, sort_no) VALUES (?, ?, ?)", (sub, name, gs))
    return "ok"


def remove_group(sub: str, name: str) -> str:
    ensure_tables()
    with _store()._conn() as conn:
        gs = conn.execute("SELECT COUNT(*) AS n FROM member_groups WHERE sub=?", (sub,)).fetchone()["n"]
        if gs <= 1:
            return "last"
        conn.execute("DELETE FROM member_watch WHERE sub=? AND grp=?", (sub, name))
        conn.execute("DELETE FROM member_groups WHERE sub=? AND grp=?", (sub, name))
    return "ok"


# ───────── 會員個人偏好（雲端化：跨裝置一致）─────────
# 使用者要求「提升會員的功能和設定可調整的東西」。原本看盤樣式／排序／主題只存在瀏覽器
# localStorage，換手機或換電腦就不見。這裡把少量個人偏好存進帳號，前端登入後讀回、變更
# 時寫回（未登入仍用 localStorage）。只收白名單鍵、值做型別與長度清洗，避免被塞任意資料。
# 2026-12-03：marketPalette（漲跌配色，前端早就會送但白名單漏列，所以一直沒真的存到帳號）、
# kline（K 線個人設定短字串「均線|副圖|疊圖|對數」，例如 "5,20,60|macd|ma|0"）
# 2026-12-24 K1：多了第 5 段「參數」（只存跟預設不同的，例如 "5,20,60|vol+macd|ma+boll|0|boll20,2.5+kd9,3,3"），
# 字元多收 "+"（副圖／疊圖分隔；之前會被濾掉，多選的副圖同步到帳號後會整串失效）與 "."（倍數、加速因子的小數）；
# 長度上限 40 → 400（前端 KL_STR_MAX＝400，全部指標都改參數、疊圖全開、4 個副圖、6 條均線約 300 字）。
# 2026-12-26 K 線第 1 階段：多了第 6 段（同一指標第 2、3 組的參數）與第 7 段（線的顏色、粗細），上限 400 → 1600；12/27 加 6 個指標，放寬到 1900（仍受 _PREF_MAX_BYTES 限制）。
_PREF_HOME = ("overview", "watchlist", "marketoverview", "rank", "etf", "radar", "calendar", "news", "market")      # 打開網站先看哪一頁（12/31），和前端 HOME_PG 相同
_PREF_OVH = ("sec", "inst", "mac", "wl", "ic", "cal")      # 總覽可以收起來的區塊（12/31），和前端 OV_PARTS 相同
_PREF_KEYS = {"ovh", "amt", "home", "view", "sort", "sort_dir", "theme", "default_grp", "mobile", "density", "marketPalette", "kline", "radar", "events"}
_PREF_MAX_BYTES = 6000         # 12/29：雷達條件由 3 個數值加到 10 個，最多 8 組
_KLINE_MAX = 1900
_RADAR_MAX = 8            # 基本面雷達存下的篩選條件（12/27）：最多 8 組，加上最長的 kline 仍小於 _PREF_MAX_BYTES
# 數值條件的儲存代號（12/29）：單月年增、累計年增、本益比、本益比／產業、淨值比、殖利率、毛利率、營業利益率、累計 EPS、市值
# 1/1 加：站上 20 日線、站上 60 日線、60 日新高、量比、外資連買、投信連買
_RADAR_NUM = ("y", "c", "e", "r", "b", "d", "g", "w", "q", "v", "t", "u", "h", "x", "i", "j")


def _clean_radar(v) -> list:
    """基本面雷達的已存條件：逐欄白名單，看不懂的欄位丟掉，沒有名稱的整組丟掉。"""
    out = []
    for x in (v if isinstance(v, list) else [])[:_RADAR_MAX]:
        if not isinstance(x, dict):
            continue
        txt = {k: re.sub(r"[\x00-\x1f<>\"'&\\\\]", "", str(x.get(k) or "")).strip()[:12] for k in ("n", "s")}
        if not txt["n"]:
            continue
        row = {"n": txt["n"], "p": re.sub(r"[^a-z]", "", str(x.get("p") or ""))[:10] or "all"}
        if txt["s"]:
            row["s"] = txt["s"]
        if x.get("m") in ("TSE", "OTC"):
            row["m"] = x["m"]
        for k in _RADAR_NUM:
            n = x.get(k)
            if isinstance(n, (int, float)) and not isinstance(n, bool) and abs(n) <= 1e5:   # NaN／無限大比較必為 False
                row[k] = min(round(n, 2), 10) if k in "ij" else round(n, 2)      # 連買天數最多數到 10 天
        col = re.sub(r"[^a-z]", "", str(x.get("k") or ""))[:8]
        if col:
            row["k"], row["o"] = col, 1 if x.get("o") == 1 else -1
        if x.get("a") == 1:                      # 有新公司符合時列進收盤後彙整（my_radar）
            row["a"] = 1
        out.append(row)
    return out


def _sanitize_prefs(raw: dict) -> dict:
    out = {}
    for k in _PREF_KEYS:
        if k not in raw:
            continue
        v = raw[k]
        if k == "sort" and isinstance(v, dict):          # {k: 欄位, d: 1/-1}
            col = re.sub(r"[^a-zA-Z0-9_]", "", str(v.get("k", "")))[:24]
            if col:
                out["sort"] = {"k": col, "d": -1 if v.get("d") in (-1, "-1", "desc") else 1}
        elif k == "kline":
            kv = re.sub(r"[^0-9a-z,|+.]", "", str(v))[:_KLINE_MAX]   # 只留數字、小寫字母、逗號、直線、加號、小數點
            if kv:
                out["kline"] = kv
        elif k == "radar":
            out["radar"] = _clean_radar(v)               # 空清單要保留：代表使用者全部刪掉了
        elif k == "home":
            if v in _PREF_HOME:
                out["home"] = v
        elif k == "ovh":                                   # 空清單要保留：代表全部顯示
            out["ovh"] = [x for x in _PREF_OVH if x in v] if isinstance(v, list) else []
        elif k == "amt":
            if v in ("show", "hide"):
                out["amt"] = v
        elif k == "events":
            out["events"] = v is not False and v != "off"  # 自選股事件提醒；沒設定過＝開啟
        elif k == "marketPalette":
            if v in ("tw", "intl", "acc"):
                out["marketPalette"] = v
        elif isinstance(v, bool):
            out[k] = v
        elif isinstance(v, (int, float)):
            out[k] = v
        else:
            out[k] = str(v)[:40]                          # 字串一律截斷，避免過長
    return out


def get_prefs(sub: str) -> dict:
    ensure_tables()
    with _store()._conn() as conn:
        r = conn.execute("SELECT prefs FROM member_prefs WHERE sub=?", (sub,)).fetchone()
    if not r or not r["prefs"]:
        return {}
    try:
        return _sanitize_prefs(json.loads(r["prefs"]) or {})
    except Exception:
        return {}


def set_prefs(sub: str, patch: dict) -> dict:
    """把 patch 合併進既有偏好（只收白名單鍵），回傳清洗後的完整偏好。"""
    ensure_tables()
    merged = {**get_prefs(sub), **_sanitize_prefs(patch or {})}
    raw = json.dumps(merged, ensure_ascii=False)[:_PREF_MAX_BYTES]
    with _store()._conn() as conn:
        conn.execute("INSERT INTO member_prefs (sub, prefs, updated_at) VALUES (?, ?, ?) "
                     "ON CONFLICT (sub) DO UPDATE SET prefs=EXCLUDED.prefs, updated_at=EXCLUDED.updated_at",
                     (sub, raw, _now()))
    return merged


# ───────── 會員到價提醒 ＋ 站內通知 ─────────
# 使用者要求「提升會員的功能」。會員替自選股設定目標價／停損價，盤中到價時自動寫一則
# 站內通知（會員收不到 Telegram，那是站主專用）。每個價位每天最多提醒一次（fired 記當天日期）。
def _f(v):
    """把價格字串/數字轉成正數 float；空值或非正數回 None（不猜、不接受 0 或負數）。"""
    if v is None or v == "":
        return None
    try:
        x = float(v)
        return x if x > 0 else None
    except Exception:
        return None


def alerts_of(sub: str) -> list:
    ensure_tables()
    with _store()._conn() as conn:
        rows = conn.execute("SELECT code, name, market, target, stop, enabled, fired FROM member_alerts "
                            "WHERE sub=? ORDER BY code", (sub,)).fetchall()
        lv = conn.execute("SELECT code, side, price, fired FROM member_alert_levels WHERE sub=?", (sub,)).fetchall()
    more = {}
    for x in lv:
        more.setdefault(x["code"], []).append({"side": x["side"], "price": float(x["price"]), "fired": _alert_fired(x["fired"]).get(x["side"])})
    out = []
    for r in rows:
        d = dict(r)
        d["more"] = sorted(more.get(d["code"], ()), key=lambda x: (x["side"] != "target", x["price"] if x["side"] == "target" else -x["price"]))
        d["enabled"] = bool(d.get("enabled", 1))
        try:
            d["fired"] = json.loads(d["fired"]) if d.get("fired") else {}
        except Exception:
            d["fired"] = {}
        d["fired"] = {k: v for k, v in d["fired"].items() if not k.startswith("_")}   # 設定時間、是否已回到門檻內只供判斷用
        out.append(d)
    return out


def _levels(more, t, s) -> dict:
    """{方向: [價格文字]}：同方向重複的、和第一個價位相同的不留。"""
    out = {}
    for k, first in (("target", t), ("stop", s)):
        v = more.get(k)
        px = dict.fromkeys(f"{x:.2f}" for x in map(_f, v if isinstance(v, list) else []) if x is not None and x < 1e6)
        px.pop("0.00", None)
        if first is not None:
            px.pop(f"{first:.2f}", None)
        out[k] = list(px)
    return out


def _save_levels(conn, sub: str, code: str, want: dict, now: str) -> None:
    """留著的價位不動（保住「今天已通知」），拿掉的刪除，新的加入。"""
    have = {(r["side"], r["price"]) for r in conn.execute("SELECT side, price FROM member_alert_levels WHERE sub=? AND code=?", (sub, code)).fetchall()}
    new = {(k, p) for k, v in want.items() for p in v}
    for k, p in have - new:
        conn.execute("DELETE FROM member_alert_levels WHERE sub=? AND code=? AND side=? AND price=?", (sub, code, k, p))
    for k, p in sorted(new - have):
        conn.execute("INSERT INTO member_alert_levels (sub, code, side, price, created_at, fired) VALUES (?, ?, ?, ?, ?, ?) "
                     "ON CONFLICT (sub, code, side, price) DO NOTHING", (sub, code, k, p, now, json.dumps({"_set": {k: now}})))


def set_alert(sub: str, code: str, name: str, market: str, target, stop, more=None) -> str:
    """設定/更新一檔到價提醒。回傳 ok／need_price／full。至少要有一個價位。
    more：{"target": [價], "stop": [價]}＝第一個以外的價位，整份取代；None＝沒有提到，維持原樣。"""
    ensure_tables()
    t, s = _f(target), _f(stop)
    lv = _levels(more, t, s) if isinstance(more, dict) else None
    if t is None and s is None and not any((lv or {}).values()):
        return "need_price"
    import price_alerts
    import realtime
    now = realtime.now_tpe().isoformat(timespec="microseconds")     # 到微秒：同一秒內改兩次價位，背景檢查才分得出新舊（12/28 審查 13）
    for _ in range(5):
        with _store()._conn() as conn:
            old = conn.execute("SELECT target, stop, fired, created_at FROM member_alerts WHERE sub=? AND code=?",
                               (sub, code)).fetchone()
            if not old:
                n = conn.execute("SELECT COUNT(*) AS n FROM member_alerts WHERE sub=?", (sub,)).fetchone()["n"]
                if n >= MAX_ALERTS:
                    return "full"
            # 價位有改的方向才清掉「今天已通知」並重新計算設定時間；同一個價位再存一次不會重複通知（2026-12-27）
            was = _alert_fired(old["fired"]) if old else {}
            fired, stamps, back = {}, {}, {}
            for k, v in (("target", t), ("stop", s)):
                if v is None:
                    continue
                same = bool(old) and old[k] == v
                stamps[k] = ((was.get("_set") or {}).get(k) or old["created_at"]) if same else now
                if same and was.get(k):
                    fired[k] = was[k]
                    if (was.get("_re") or {}).get(k):
                        back[k] = was["_re"][k]
            fired["_set"] = stamps
            if back:
                fired["_re"] = back
            if not old:
                cur = conn.execute("INSERT INTO member_alerts (sub, code, name, market, target, stop, enabled, created_at, fired) "
                                   "VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?) ON CONFLICT (sub, code) DO NOTHING",
                                   (sub, code, name, market, t, s, _now(), json.dumps(fired)))
            else:                                    # 剛好同時在寫到價通知：重讀一次，不蓋掉剛記下的「今天已通知」
                cur = conn.execute("UPDATE member_alerts SET name=?, market=?, target=?, stop=?, enabled=1, fired=? "
                                   "WHERE sub=? AND code=? AND COALESCE(fired,'')=?",
                                   (name, market, t, s, json.dumps(fired), sub, code, old["fired"] or ""))
            done = (cur.rowcount or 0) == 1
            if done and lv is not None:
                _save_levels(conn, sub, code, lv, now)
        if done:
            price_alerts.note_set(code, market, t, s)
            for k, v in (lv or {}).items():
                for p in v:
                    price_alerts.note_set(code, market, *((float(p), None) if k == "target" else (None, float(p))))
            return "ok"
    raise RuntimeError("到價提醒同時被修改，請再試一次")


def _alert_fired(raw) -> dict:
    """fired 欄位：{"target": 最近通知日, "stop": 最近通知日, "_set": {方向: 設定時間},
    "_re": {方向: 通知之後價格回到門檻內的日期}}。"""
    try:
        d = json.loads(raw) if raw else {}
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def remove_alert(sub: str, code: str):
    ensure_tables()
    with _store()._conn() as conn:
        conn.execute("DELETE FROM member_alerts WHERE sub=? AND code=?", (sub, code))
        conn.execute("DELETE FROM member_alert_levels WHERE sub=? AND code=?", (sub, code))


def add_note(sub: str, kind: str, title: str, body: str, code: str = "") -> str:
    """寫一則會員站內通知，並把該會員超過 MAX_NOTES 的最舊通知清掉。回傳 note id。"""
    ensure_tables()
    with _store()._conn() as conn:
        return _insert_note(conn, sub, kind, title, body, code)


def _insert_note(conn, sub: str, kind: str, title: str, body: str, code: str = "", nid: str = "") -> str:
    """在呼叫端的交易內寫通知（和觸發紀錄同進退，2026-12-26 S12）。"""
    nid = nid or secrets.token_hex(8)
    conn.execute("INSERT INTO member_notes (id, sub, at, kind, title, body, code, read) VALUES (?, ?, ?, ?, ?, ?, ?, 0)",
                 (nid, sub, _now(), str(kind)[:20], str(title)[:120], str(body)[:400], str(code)[:12]))
    conn.execute("DELETE FROM member_notes WHERE sub=? AND id NOT IN "
                 "(SELECT id FROM member_notes WHERE sub=? ORDER BY at DESC LIMIT ?)",
                 (sub, sub, MAX_NOTES))
    return nid


def notes_of(sub: str, limit: int = 50, unread_only: bool = False) -> list:
    ensure_tables()
    q = "SELECT id, at, kind, title, body, code, read FROM member_notes WHERE sub=?"
    if unread_only:
        q += " AND read=0"
    q += " ORDER BY at DESC LIMIT ?"
    with _store()._conn() as conn:
        rows = conn.execute(q, (sub, int(limit))).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["read"] = bool(d.get("read", 0))
        out.append(d)
    return out


def unread_count(sub: str) -> int:
    ensure_tables()
    with _store()._conn() as conn:
        r = conn.execute("SELECT COUNT(*) AS n FROM member_notes WHERE sub=? AND read=0", (sub,)).fetchone()
    return int(r["n"]) if r else 0


def mark_notes_read(sub: str, ids=None) -> int:
    ensure_tables()
    with _store()._conn() as conn:
        if ids is not None:                    # 有指定就只標那幾則；空清單＝一則都不標
            ids = [str(x) for x in ids][:200]
            if not ids:
                return 0
            ph = ",".join("?" for _ in ids)
            cur = conn.execute(f"UPDATE member_notes SET read=1 WHERE sub=? AND id IN ({ph})", (sub, *ids))
        else:
            cur = conn.execute("UPDATE member_notes SET read=1 WHERE sub=? AND read=0", (sub,))
        return cur.rowcount if cur.rowcount is not None else 0




def _alert_prices(pairs, snap=None, network=True, today=None):
    """到價提醒用的盤中價：code → (價格, 來源代號, 成交時間或 None, 收到時間)。只收「今天」、真正會成交時段的價
    （開盤前 MIS 可能回上一交易日的價，Codex 12/04；13:25～13:30 是試撮）。
    2026-12-24 站主指示：到價提醒要用盤中價判斷，MIS 從新加坡抓不到時改用備援。依序：
    ① 30 秒熱報價（公開清單、提醒清單；MIS 或已通過核對的備援）；② 這一輪 5 分鐘全市場快照（MIS → 鉅亨 → Yahoo，備援已逐檔核對）；
    ③ 前兩者都沒有的代號才直接問 MIS（network=False 時不對外抓）。
    每一份報價也交給 price_alerts 記下當日高低（各來源分開記）。
    ★ 2026-12-28（OWNER-1228-OK 第 8 項）：富果的價格不再用來判斷會員提醒（條款沒有同意提供給第三人）；站主自己的盤中畫面照舊。"""
    import price_alerts
    import realtime
    codes = {c for c, _ in pairs}
    out, vols, n0 = {}, {}, realtime.now_tpe()

    def take(c, src, q, at, got):
        t = q.get("time")
        if src == "fugle":
            return
        if not q.get("price") or q.get("date") != today or (t and not realtime._trade_time_ok(t)):
            return
        # 12/28（找錯，審查 3、4、7）：活躍股停在舊成交時間的不收（與熱報價同一條，鎖漲跌停除外）；比已採用過的成交舊的不再拿來判斷；
        # 好幾份都有時取成交時間最新的，同一秒取累計張數較多的
        if not (realtime._row_fresh_live(dict(q, code=c), n0) or realtime.at_limit(q)):
            return
        price_alerts.observe(c, src, q, at, today)
        s, v = realtime.hms_sec(t), q.get("volume_lots") or 0
        if price_alerts.behind(c, s, v, today, src):
            return
        k = (-1 if s is None else s, v)
        if c not in out or k > vols[c]:
            out[c], vols[c] = (float(q["price"]), src, t, got), k
    try:
        for c, rows in (realtime.alert_get(codes) or {}).items():
            for q in sorted(rows, key=lambda x: realtime.hms_sec(x.get("time")) or 0, reverse=True):   # 好幾份時取成交時間最新的
                at = q.get("seen_at") or q.get("hot_at") or realtime.time.time()      # 留用的舊列以原本抓到的時間為準
                take(c, q.get("hot_src") or "mis", q, price_alerts.day_sec(at), price_alerts.day_sec(q.get("hot_got") or at))
    except Exception as e:
        logger.warning(f"check_member_alerts: 熱報價讀取失敗 {type(e).__name__}")
    if snap:
        end = snap.get("at") or realtime.time.time()
        got, at = price_alerts.day_sec(end), price_alerts.day_sec(snap.get("started_at") or end)
        for key, src in (("quotes", "mis"), ("quotes_cnyes", "cnyes"), ("quotes_yahoo", "yahoo")):
            for c, row in (snap.get(key) or {}).items():
                if c in codes and row and row[0] and len(row) > 4:
                    x = list(row) + [None] * 11
                    take(c, src, {"price": x[0], "volume_lots": x[2], "time": x[3], "date": x[4],
                                  "open": x[7], "high": x[8], "low": x[9], "limit_up": x[5], "limit_down": x[6], "trades": x[10]}, at, got)
    # 只補今天還沒通知的，而且和熱報價同一個上限（每輪最多 50 檔、離門檻近的優先）
    need = [x for x in price_alerts.choose(out) if x[0] in codes] if network else []
    if need and network:
        try:
            at = price_alerts.now_sec()
            for c, q in (realtime.fetch_mis(need) or {}).items():
                if q:
                    take(c, "mis", q, at, price_alerts.now_sec())
        except Exception as e:
            logger.warning(f"check_member_alerts: 取即時價失敗 {type(e).__name__}")
    return out


def _set_sec(fired: dict, key: str, created_at, today: str):
    """這個方向今天第幾秒設定的；今天開盤前就設好的回 None。"""
    try:
        d = datetime.fromisoformat(str((fired.get("_set") or {}).get(key) or created_at))
        d = (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).astimezone(timezone(timedelta(hours=8)))
    except Exception:
        return None
    sec = d.hour * 3600 + d.minute * 60 + d.second
    return sec if d.strftime("%Y-%m-%d") == today and sec > 9 * 3600 else None


def _alert_armed(fired: dict, key: str, today: str) -> bool:
    """這個方向現在可不可以通知。2026-12-28 站主核准（引擎決定 5）：只有穿越那天通知一次；之後一直待在門檻外不再每天重複，
    要先看到價格回到門檻內（_re 記下日期）才算重新等待。設定了新價位時 fired 會清掉，等於重新開始。"""
    d = fired.get(key)
    return not d or (d != today and bool((fired.get("_re") or {}).get(key)))


def _alert_back(r: dict, fired: dict, price: float) -> list:
    """已通知過、而現在的成交價回到門檻內的方向（要記下來，下次穿越才會再通知）。"""
    re_ = fired.get("_re") or {}
    return [k for k in ("target", "stop") if r.get(k) and fired.get(k) and not re_.get(k)
            and (price < r[k] if k == "target" else price > r[k])]


def _alert_hit(r: dict, fired: dict, got, today: str):
    """這一筆提醒現在該不該通知：回 (方向, 種類, 標題, 內文, 成交秒數) 或 None。一次只回一個方向，另一個方向下一輪再判斷。
    種類：price＝目前已到；set＝設定時就已經到；range＝兩次檢查之間曾到（用當日最高／最低判斷）。
    ★ OWNER-1227-MEMBER-VIEW（B3）：盤中行情只給站主，會員通知只說已觸及你設的價位，不寫現價、也不寫報價來源；成交時間照實寫，來源沒給就說沒有（S13）。"""
    import price_alerts
    import realtime

    def hms(x):
        return f"{x // 3600:02d}:{x % 3600 // 60:02d}:{x % 60:02d}"
    name = f"{r.get('name') or r['code']}（{r['code']}）"
    ways = [w for w in (("target", "up", "上漲提醒價", "漲到"), ("stop", "down", "下跌提醒價", "跌到"))
            if r.get(w[0]) and _alert_armed(fired, w[0], today)]
    exdiv = "今天是這檔的除權息日，參考價已調低。" if r["code"] in realtime.exdiv_codes(today) else ""
    title = f"{name}已觸及你設的價位"
    for key, way, label, verb in ways:
        if not got or not (got[0] >= r[key] if way == "up" else got[0] <= r[key]):
            continue
        ts, line = realtime.hms_sec(got[2]), f"你設的{label} {r[key]:,g} 元"
        tail = (f"觸及的那一筆成交在 {got[2]}。" if got[2] else "來源沒有提供成交時間。") + (exdiv if way == "down" else "")
        at = _set_sec(fired, key, r.get("created_at"), today)
        if ts is not None and at is not None and ts < at:
            return key, "set", f"{name}設定時已觸及你設的價位", f"{line}，設定提醒之前最近一筆成交就已經觸及。{tail}", ts
        return key, "price", title, f"{line}。{tail}", ts
    for key, way, label, verb in ways:
        m = price_alerts.touched(r["code"], way, r[key], _set_sec(fired, key, r.get("created_at"), today))
        if m:
            return (key, "range", f"{name}盤中曾觸及你設的價位",
                    f"你設的{label} {r[key]:,g} 元，盤中曾{verb}，時間在 {hms(m['t0'])} 到 {hms(m['t1'])} 之間。這是曾經到過，不是目前的價位。"
                    + (exdiv if way == "down" else ""), m["t0"])
    return None


def _alert_rows(conn) -> list:
    """所有會員的提醒。第一個以外的價位各自當成一筆只有單一方向的提醒（side 不是 None），判斷規則完全相同。"""
    rows = [dict(r, side=None) for r in conn.execute("SELECT sub, code, name, market, target, stop, created_at, fired "
                                                     "FROM member_alerts WHERE enabled=1").fetchall()]
    for r in conn.execute("SELECT l.sub, l.code, a.name, a.market, l.side, l.price, l.created_at, l.fired FROM member_alert_levels l "
                          "JOIN member_alerts a ON a.sub=l.sub AND a.code=l.code WHERE a.enabled=1").fetchall():
        d = dict(r, target=None, stop=None)
        d[d["side"]] = float(d["price"])
        rows.append(d)
    return rows


def _alert_mark(conn, r: dict, raw: str) -> bool:
    """改寫這一筆的觸發紀錄；讀出來之後被別人改過就不成立。"""
    if r["side"] is None:
        cur = conn.execute("UPDATE member_alerts SET fired=? WHERE sub=? AND code=? AND COALESCE(fired,'')=?",
                           (raw, r["sub"], r["code"], r.get("fired") or ""))
    else:
        cur = conn.execute("UPDATE member_alert_levels SET fired=? WHERE sub=? AND code=? AND side=? AND price=? AND COALESCE(fired,'')=?",
                           (raw, r["sub"], r["code"], r["side"], r["price"], r.get("fired") or ""))
    return (cur.rowcount or 0) == 1


def check_member_alerts(snap=None, network=True) -> int:
    """盤中檢查所有會員到價提醒，到價就寫站內通知（每個價位每天最多一次，而且只在穿越那天）。回傳發出的通知數。
    排程：每 30 秒熱報價之後（network=False，只用已取得的報價，不多打外部來源）、以及每 5 分鐘全市場快照之後（帶 snap）。
    來源全部沒有回應時沒有價格可比，不會發；恢復後以同一來源的當日高低補判斷中間有沒有碰到。"""
    import price_alerts
    import realtime
    ensure_tables()
    today = realtime.now_tpe().strftime("%Y-%m-%d")
    with _store()._conn() as conn:
        rows = _alert_rows(conn)
    marks = [_alert_fired(r.get("fired")) for r in rows]
    price_alerts.roll(today)                         # 先換日：今天還沒有報價時，不可拿昨天的高低來判斷
    price_alerts.publish((r["code"], r["market"] or "TSE", way, r[key]) for r, f in zip(rows, marks)
                         for key, way in (("target", "up"), ("stop", "down")) if r.get(key) and f.get(key) != today)
    if not rows:
        price_alerts.checked()
        return 0
    prices = _alert_prices({(r["code"], (r["market"] or "TSE")) for r in rows}, snap=snap, network=network, today=today)
    subs, late, wants = set(), [], {}
    sent = 0
    for r, fired in zip(rows, marks):
        got = prices.get(r["code"])
        back = _alert_back(r, fired, got[0]) if got else []
        if back:
            fired = {**fired, "_re": {**(fired.get("_re") or {}), **{k: today for k in back}}}
            raw = json.dumps(fired)
            try:
                with _store()._conn() as conn:       # 剛好被會員改掉就不寫，下一輪用新的設定重算
                    if not _alert_mark(conn, r, raw):
                        continue
            except Exception as e:
                logger.warning(f"check_member_alerts: 重新等待的紀錄寫入失敗，下一輪再試 {type(e).__name__}")
                continue
            r = {**r, "fired": raw}
        hit = _alert_hit(r, fired, got, today)
        if not hit:
            continue
        key, how, title, body, ts = hit
        judged = price_alerts.now_sec()
        # ★ 2026-12-26 S12：先搶到「今天這個方向」的觸發權才寫通知，兩者同一個交易。熱報價與快照兩條路徑可能同時檢查，
        # 原本兩邊都讀到「還沒觸發」就各發一則。條件更新只有一邊會成功；通知寫失敗時觸發紀錄一起回復，下一輪補發。
        # 會員剛改過設定時 fired 裡的設定時間不同，也不成立，下一輪用新門檻判斷（12/27：原本只比「今天已通知」，改價後舊門檻仍可能發）。
        try:
            if r["sub"] not in wants:
                wants[r["sub"]] = price_alerts.hook("want", r["sub"], default=True)
            if not wants[r["sub"]]:
                continue
            with _store()._conn() as conn:
                if not _alert_mark(conn, r, json.dumps({**fired, key: today, "_re": {k: v for k, v in (fired.get("_re") or {}).items() if k != key}})):
                    continue
                nid = _insert_note(conn, r["sub"], "price_up" if key == "target" else "price_down", title, body, r["code"])
                price_alerts.hook("in_tx", conn, r["sub"], nid, today)
            sent += 1
            subs.add(r["sub"])
            if how != "set" and ts is not None:
                late.append((how, ts, got[3] if got and len(got) > 3 else judged, judged, price_alerts.now_sec()))
        except Exception as e:
            logger.warning(f"check_member_alerts: 通知寫入失敗，下一輪再試 {type(e).__name__}")
    price_alerts.checked()
    if sent:
        logger.info(f"check_member_alerts: 發出 {sent} 則會員到價通知")
        price_alerts.record(_store(), today, late)
        try:
            price_alerts.hook("after", sorted(subs))
        except Exception as e:
            logger.warning(f"check_member_alerts: 通知後續處理失敗 {type(e).__name__}")
    return sent


# ───────── 登入狀態 ─────────
def status_of(sub: str) -> dict:
    ensure_tables()
    with _store()._conn() as conn:
        r = conn.execute("SELECT disabled, sess_ver, login_count, disabled_until FROM member_status WHERE sub=?", (sub,)).fetchone()
    return dict(r) if r else {"disabled": 0, "sess_ver": 0, "login_count": 0, "disabled_until": None}


def _suspended(st: dict) -> bool:
    """暫時停權是否仍在效期內（到期即自動失效，不需手動解除）。"""
    u = st.get("disabled_until")
    if not u:
        return False
    try:
        return datetime.now(timezone.utc) < datetime.fromisoformat(str(u).replace("Z", "+00:00"))
    except Exception:
        return False


def effective_disabled(st: dict) -> bool:
    """實際是否被擋：永久停權(disabled=1) 或 暫時停權仍在效期內。"""
    return bool(st.get("disabled")) or _suspended(st)


class AuthUnavailable(RuntimeError):
    """現在無法確認登入身分（資料庫讀不到）。不是「沒登入」：回 503 請網頁稍後再試，不可放行。"""


def auth_unavailable():
    """無法確認身分時的固定回應：503＋Retry-After＋代碼 auth_unavailable。前端據此保留原本的登入畫面並自動再試；
    不帶 login_required（那是「請重新登入」的意思）。"""
    r = jsonify({"error": "暫時無法確認登入狀態，請稍後再試", "code": "auth_unavailable"})
    r.status_code = 503
    r.headers["Cache-Control"] = "no-store"
    r.headers["Retry-After"] = "5"
    return r


_REVOKED = {"loaded": False, "h": {}, "try": 0.0}     # 單次登出作廢的 cookie（雜湊 → 到期時間）；單一 worker


def _cookie_h(tok: str) -> str:
    return hmac.new(_key(), ("revoked|" + (tok or "")).encode(), hashlib.sha256).hexdigest()


def _is_revoked(tok: str) -> bool:
    """2026-12-24 資安 PR-B：單次登出後，這張 cookie 在伺服器端也作廢（原本只刪瀏覽器裡的，複製出去的副本還能用 30 天）。
    名單啟動後第一次用到時從資料庫載入一次（之後登出直接加進記憶體）。
    ★ 2026-12-27：載入失敗改為「無法確認身分」（丟出例外，端點回 503、網頁自動再試）。原本是先放行、30 秒後再載，
    等於資料庫不通的那段時間，已登出作廢的 cookie 又能用；權限檢查做不了就不放行。"""
    now = time.time()
    if not _REVOKED["loaded"]:
        try:
            ensure_tables()
            with _store()._conn() as conn:
                rows = conn.execute("SELECT h, exp FROM member_revoked WHERE exp > ?", (int(now),)).fetchall()
            _REVOKED["h"].update({dict(r)["h"]: int(dict(r)["exp"]) for r in rows})
            _REVOKED["loaded"] = True
        except Exception as e:
            if now - _REVOKED["try"] >= 30:            # 每 30 秒最多記一行
                _REVOKED["try"] = now
                logger.warning(f"member_revoked 載入失敗，暫時無法確認身分: {type(e).__name__}")
            raise AuthUnavailable("登出作廢名單無法讀取") from e
    return _cookie_h(tok) in _REVOKED["h"]


# ───────── 安全紀錄的補寫（12/27）─────────
# 登出作廢、登入紀錄當下寫不進資料庫時：先如實回報失敗，同時留在記憶體，由背景補寫（重新部署前沒補完會遺失，寫 ERROR 日誌）。
_SEC_PEND: list = []
_SEC_LOCK = __import__("threading").Lock()
_SEC_RETRY_S = (5, 10, 20, 30, 60)          # 每次間隔；用完後固定用最後一個
_SEC_KEEP = 500
_sec_thread = None


def _sec_write(sql: str, params: tuple) -> None:
    with _must():
        ensure_tables()
        with _store()._conn() as conn:
            conn.execute(sql, params)


def _sec_later(what: str, sql: str, params: tuple) -> None:
    global _sec_thread
    with _SEC_LOCK:
        if len(_SEC_PEND) >= _SEC_KEEP:
            logger.error(f"安全紀錄待補寫已滿 {_SEC_KEEP} 筆，這筆沒有留下：{what}")
            return
        _SEC_PEND.append((what, sql, params))
        logger.error(f"{what} 寫不進資料庫，已排入背景補寫（待補 {len(_SEC_PEND)} 筆）")
        if _sec_thread is None or not _sec_thread.is_alive():
            _sec_thread = __import__("threading").Thread(target=_sec_flush, daemon=True, name="sec-rewrite")
            _sec_thread.start()


def _sec_flush() -> None:
    n = 0
    while True:
        time.sleep(_SEC_RETRY_S[min(n, len(_SEC_RETRY_S) - 1)])
        n += 1
        while True:
            with _SEC_LOCK:
                if not _SEC_PEND:
                    return
                item = _SEC_PEND[0]
            try:
                _sec_write(item[1], item[2])
            except Exception:
                break
            with _SEC_LOCK:
                if _SEC_PEND and _SEC_PEND[0] is item:
                    _SEC_PEND.pop(0)
            logger.warning(f"{item[0]} 已補寫")


def revoke_cookie(tok: str) -> bool:
    """把這張登入 cookie 加進作廢名單（記憶體立即生效、資料庫保存到 cookie 本身到期）。回傳資料庫是否寫入成功。"""
    p = unsign(tok)
    if not p:
        return True                      # 本來就無效，不用記
    return revoke_hash(_cookie_h(tok), int(p.get("exp") or 0))


def revoke_hash(h: str, exp: int) -> bool:
    _REVOKED["h"][h] = exp
    now = int(time.time())
    for k in [k for k, e in list(_REVOKED["h"].items()) if e <= now]:
        _REVOKED["h"].pop(k, None)
    sql = "INSERT INTO member_revoked (h, exp) VALUES (?, ?) ON CONFLICT (h) DO NOTHING"
    try:
        _sec_write(sql, (h, exp))
    except Exception as e:
        logger.error(f"member_revoked 寫入失敗（本程序內仍已作廢，補寫完成前重新部署會恢復有效）: {type(e).__name__}")
        _sec_later("登出作廢", sql, (h, exp))
        return False
    try:                                 # 清過期列另外做：失敗不影響這次登出
        with _store()._conn() as conn:
            conn.execute("DELETE FROM member_revoked WHERE exp <= ?", (now,))
    except Exception as e:
        logger.debug(f"member_revoked prune: {type(e).__name__}")
    return True


def current_member():
    """登入中的會員；cookie 簽名不對、已過期、被停權、或已被「登出全部裝置」作廢，都視為未登入。"""
    tok = request.cookies.get(COOKIE, "")
    p = unsign(tok)
    if not p or not p.get("sub"):
        return None
    if _is_revoked(tok):
        return None
    m, st = _member_cached(p["sub"])
    if not m:
        return None
    if effective_disabled(st) or int(p.get("v", 0)) != int(st.get("sess_ver") or 0):
        return None
    # ★ 2026-12-06（站主／會員隱私審查，Codex HIGH×2）：帳號刪除後（會員資料整批刪掉，符合隱私說明），同一個 Google 帳號
    # 再登入會重建會員列、版本從 0 開始，刪除前留下的舊 cookie 會重新有效。cookie 必須帶簽發當下的帳號世代 g，
    # 且要和現在這個帳號的世代完全相同（字串比對，不受時區、秒數精度影響）；沒有 g 的舊格式 cookie 一律作廢、請重新登入。
    if not hmac.compare_digest(str(p.get("g") or ""), _gen(m)):
        return None
    # 12/31 防冒用：登入時記下裝置種類（只分大類），被複製到另一種裝置使用的 cookie 不算登入；沒有 k 的是改版前發的，照舊
    if p.get("k") and p["k"] != _session_kind():
        _cookie_moved(tok)
        return None
    # C3：站主的 7 天用簽發時間判斷，不只看 cookie 自己寫的到期日——改規則前簽出的 30 天 cookie 也一起適用
    # （沒有 iat 的 cookie 是 12/06 以前簽的，當時也沒有 g，上面已經擋掉）
    if p.get("iat") and time.time() - int(p["iat"]) > session_ttl(is_owner(m)):
        return None
    # 12/31 站主登入動態密碼：開關打開後，沒通過 6 位數的站主登入一律不算（含打開前就發出去的 cookie）
    if owner_login.on() and is_owner(m) and not owner_login.allows(p, str(p["sub"])):
        return None
    return {k: v for k, v in m.items() if k not in ("created_at", "gen")}


def session_ttl(owner: bool) -> int:
    """登入有效秒數：站主可以縮短，不能比程式的上限長。"""
    return min(OWNER_SESSION_TTL if owner else SESSION_TTL, site_settings.get("owner_days" if owner else "member_days") * 86400)


def _session_kind() -> str:
    import login_watch
    return login_watch.session_kind(request.headers.get("User-Agent", ""))


_MOVED: dict = {}


def _cookie_moved(tok: str) -> None:
    """登入 cookie 出現在另一種裝置：同一張一小時只處理一次；記日誌並通知站主（不寫是哪個帳號）。"""
    k, now = hashlib.sha256(tok.encode()).hexdigest()[:16], time.time()
    if now - _MOVED.get(k, 0) < 3600:
        return
    if len(_MOVED) > 500:
        _MOVED.clear()
    _MOVED[k] = now
    logger.warning("[AUTH] 登入憑證出現在另一種裝置，已拒絕")

    def run():
        try:
            import scheduled_jobs
            scheduled_jobs._alert_once("cookie_moved", "🔐 有一張登入憑證被拿到另一種裝置使用，已經擋下，對方需要重新用 Google 登入。"
                                       "可能是有人複製了登入資料，也可能是本人改了瀏覽器的識別方式。", "warning", ttl_sec=86400, private=True)
        except Exception as e:
            logger.warning(f"cookie_moved: {type(e).__name__}")
    __import__("threading").Thread(target=run, daemon=True, name="cookie-moved").start()


_MCACHE: dict = {}      # sub -> (到期時間, 會員, 狀態)；單一 worker，所以停權／登出全部裝置時直接清掉即可立刻生效


_MEPOCH = [0]          # 每次撤銷（刪帳、停權、登出全部裝置）就加一
_MLOCK = __import__("threading").Lock()


def _member_cached(sub: str):
    """每個請求都要驗身分，原本每次連兩次資料庫；湧入時會被拖慢，改成記憶體短暫快取（15 秒）。
    ★ 2026-12-06（Codex HIGH）：讀資料庫期間若有人撤銷（invalidate_member），這次讀到的可能是撤銷前的舊資料，
    不寫回快取（避免舊帳號在快取裡多活 15 秒）。"""
    now = time.time()
    ent = _MCACHE.get(sub)
    if ent and ent[0] > now:
        return ent[1], ent[2]
    for _ in range(3):
        e0 = _MEPOCH[0]
        m = get_member(sub)
        st = status_of(sub) if m else {}
        with _MLOCK:
            if _MEPOCH[0] == e0:
                if len(_MCACHE) > 3000:
                    _MCACHE.clear()
                _MCACHE[sub] = (now + 15, m, st)
                return m, st
        # 讀取途中有人撤銷 → 這次讀到的可能是撤銷前的資料，重讀（Codex 第 3 輪：不能拿舊資料放行這個請求）
    return None, {}          # 一直被撤銷打斷：寧可當成未登入


def invalidate_member(sub: str = ""):
    with _MLOCK:
        _MEPOCH[0] += 1
        if sub:
            _MCACHE.pop(sub, None)
        else:
            _MCACHE.clear()


# ───────── 登入稽核與頻率限制 ─────────
_AUTH_RATE: dict = {}


def _ip() -> str:
    """來源位址（登入偵測、登入紀錄用；次數限制用 rate_key）。判斷規則見 request_safety.client_ip。"""
    return client_ip()


def _ip_hash() -> str:
    """只存雜湊後的前 16 碼，不保存原始 IP（隱私）；同一個 IP 仍能辨識是否反覆嘗試。"""
    return hmac.new(_key(), _ip().encode(), hashlib.sha256).hexdigest()[:16]


def auth_rate_ok(limit: int = 30, window: int = 600) -> bool:
    """登入入口與回呼的每 IP 頻率限制（預設 10 分鐘 30 次），避免被拿來灌請求或暴力嘗試。"""
    now = time.time()
    k = rate_key(_ip())
    q = [t for t in _AUTH_RATE.get(k, []) if now - t < window]
    # ★ 2026-11-12（承接 security/hardening-auth-rate-limits 分支）：表滿時原本整張清空——
    # 等於只要湊滿 5000 個來源，所有人（含正在被限流的攻擊者）的計數都被歸零。改為只清掉已過期
    # 的鍵；清完仍滿就拒絕「新的」來源，既有來源的限流不受影響。
    if k not in _AUTH_RATE and len(_AUTH_RATE) >= 5000:
        for key, times in list(_AUTH_RATE.items()):
            live = [t for t in times if now - t < window]
            if live:
                _AUTH_RATE[key] = live
            else:
                _AUTH_RATE.pop(key, None)
        if len(_AUTH_RATE) >= 5000:
            return False
    if len(q) >= limit:
        _AUTH_RATE[k] = q
        return False
    q.append(now)
    _AUTH_RATE[k] = q
    return True


def login_fail_count(hours: int = 24) -> int:
    """2026-12-04 維運中心（只讀，不建表）：最近 N 小時會員登入失敗次數（只回數字，不回帳號或 IP）。錯誤直接拋出。"""
    cut = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()
    with _store()._conn() as conn:
        r = conn.execute("SELECT COUNT(*) AS n FROM login_events WHERE ok = 0 AND at >= ?", (cut,)).fetchone()
    return int(dict(r).get("n") or 0) if r else 0


def record_login(sub: str,email: str, ok: bool, reason: str = "") -> bool:
    """登入紀錄。回傳有沒有寫成。12/27：失敗的登入寫不進去會排入背景補寫；成功的登入寫不進去回 False，
    由 auth_callback 決定不發 cookie（那次就不是成功登入，改補一筆 record_failed）。"""
    sql = "INSERT INTO login_events (id, at, sub, email, ok, reason, ip_hash, ua) VALUES (?, ?, ?, ?, ?, ?, ?, ?) "\
          "ON CONFLICT (id) DO NOTHING"          # 補寫時上一次其實已寫成（只是沒收到回覆）→ 不重複、不卡住後面的
    wrote = False
    try:
        row = (secrets.token_hex(8), _now(), sub or "", vault.enc("login_events.email", sub or "", email or ""), 1 if ok else 0, reason[:40],
               _ip_hash(), (request.headers.get("User-Agent") or "")[:120])
        try:
            if ok or _fail_row_ok():
                _sec_write(sql, row)
                wrote = True
        except Exception as e:
            logger.error(f"record_login 寫入失敗: {type(e).__name__}")
            if not ok:
                _sec_later("登入紀錄", sql, row)
    except Exception as e:
        logger.error(f"record_login: {type(e).__name__}")
    if not ok and not sub and reason != "no_consent":       # 12/27：還不知道是誰的失敗登入才列入資安觀察；會員的不記
        try:
            import security_events
            security_events.note_login_fail()
        except Exception as e:
            logger.debug(f"security_events: {type(e).__name__}")
    if ok and wrote:
        import security_block
        security_block.logged_in()
    purge_expired()
    return wrote


# ★ 2026-12-03（全站檢視：登入紀錄原本是隨機 1/50 機率才清，可能久久不清；意見回饋沒有保存期限）：
# 改成每個程序每 24 小時固定清一次。保存期限寫在隱私說明頁，兩邊一起改。
# 獨立審查（12/03）建議：回饋 1 年（最長 2 年）；登入紀錄 90 天。另外掛在每日排程（app.py），沒人登入時也會清。
LOGIN_EVENTS_KEEP_DAYS = 90
FAIL_ROWS_PER_HOUR = 300             # 失敗的登入每小時最多逐筆存這麼多；超過的只記筆數（1/1：有人大量灌登入時，資料庫不會被塞滿）
_FAIL_ROWS = {"h": 0, "n": 0, "skip": 0}
_fail_lock = threading.Lock()


def _fail_row_ok() -> bool:
    """這筆失敗登入要不要逐筆存。換小時的時候，把上一小時略過的筆數存成一筆，紀錄才看得出當時有多少。"""
    skipped = 0
    with _fail_lock:
        h = int(time.time() // 3600)
        if _FAIL_ROWS["h"] != h:
            skipped = _FAIL_ROWS["skip"]
            _FAIL_ROWS.update(h=h, n=0, skip=0)
        _FAIL_ROWS["n"] += 1
        ok = _FAIL_ROWS["n"] <= FAIL_ROWS_PER_HOUR
        if not ok:
            _FAIL_ROWS["skip"] += 1
        first = _FAIL_ROWS["n"] == FAIL_ROWS_PER_HOUR + 1
    if first:
        logger.error(f"登入失敗一小時超過 {FAIL_ROWS_PER_HOUR} 次，這一小時其餘的只記筆數")
    if skipped:
        try:
            _sec_write("INSERT INTO login_events (id, at, sub, email, ok, reason, ip_hash, ua) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                       (secrets.token_hex(8), _now(), "", vault.enc("login_events.email", "", ""), 0, f"skipped_{skipped}", "", ""))
        except Exception as e:
            logger.error(f"登入失敗略過筆數 {skipped} 沒有存成，併入這一小時: {type(e).__name__}")
            with _fail_lock:
                _FAIL_ROWS["skip"] += skipped
    return ok


# 向 Google 確認身分要等對方回應（最多 13 秒），會占住一條處理請求的執行緒（全站只有 12 條）。
# 同時最多 4 個；滿了請對方稍後再試，網站其他功能照常。近 90 天在同一個來源登入成功過的人（含站主）另外留 2 個，不會被新帳號擠掉。
_ask_new, _ask_known = threading.BoundedSemaphore(4), threading.BoundedSemaphore(2)


def _login_slot():
    """取得一個名額（用完要 release）；沒有就回 None。不排隊，排隊一樣會占住執行緒。"""
    if _ask_new.acquire(blocking=False):
        return _ask_new
    if not _ask_known.acquire(blocking=False):      # 先占到名額才查資料庫：不然資料庫慢的時候，查資格的請求一樣會占滿執行緒
        return None
    known = False
    try:
        import security_block
        known = security_block.owner_net(_ip())
        if not known:
            with _store()._conn() as conn:
                known = bool(conn.execute("SELECT 1 FROM login_events WHERE ip_hash=? AND ok=1 LIMIT 1", (_ip_hash(),)).fetchone())
    except Exception as e:
        logger.debug(f"_login_slot: {type(e).__name__}")
    finally:
        if not known:
            _ask_known.release()
    return _ask_known if known else None


FEEDBACK_KEEP_DAYS = 365
_PURGE = {"at": 0.0}


def purge_expired(force: bool = False) -> bool:
    now = time.time()
    if not force and now - _PURGE["at"] < 86400:
        return False
    _PURGE["at"] = now
    try:
        ensure_tables()
        _ensure_feedback_table()
        cut = (datetime.now(timezone.utc) - timedelta(days=LOGIN_EVENTS_KEEP_DAYS)).isoformat()
        cut_fb = (datetime.now(timezone.utc) - timedelta(days=FEEDBACK_KEEP_DAYS)).isoformat()
        with _store()._conn() as conn:
            conn.execute("DELETE FROM login_events WHERE at < ?", (cut,))
            conn.execute("DELETE FROM feedback WHERE at < ?", (cut_fb,))
        return True
    except Exception as e:
        logger.warning(f"purge_expired: {e}")
        return False


_write_locks = [threading.Lock() for _ in range(64)]


def _write_lock(sub: str) -> threading.Lock:
    return _write_locks[zlib.crc32(str(sub).encode()) % len(_write_locks)]


def login_required(f):
    @wraps(f)
    def w(*a, **k):
        if not enabled():
            return jsonify({"error": "尚未啟用會員登入"}), 503
        try:
            m = current_member()
        except Exception as e:
            logger.warning(f"login_required: {type(e).__name__}")
            return auth_unavailable()
        if not m:
            return jsonify({"error": "請先登入", "login": True}), 401
        if request.method in ("POST", "PUT", "DELETE") and request.headers.get("X-TS") != "1":
            return jsonify({"error": "請求來源不正確"}), 403
        request.member = m
        if request.method in ("GET", "HEAD", "OPTIONS"):
            return f(*a, **k)
        lk = _write_lock(m["sub"])           # 同一個帳號的寫入一次一個，數量上限才算得準；不同帳號各走各的
        if not lk.acquire(timeout=8):
            return jsonify({"error": "上一個動作還沒完成，請稍後再試"}), 429
        try:
            return f(*a, **k)
        finally:
            lk.release()
    return w


def owner_required(f):
    """★ 2026-10-15 資安稽核 L2/L4：站主專屬端點的縱深防禦，不只依賴 before_request 的
    集中登入牆。登入啟用時非站主一律 403；登入未啟用＝單人模式，視為站主放行
    （與 viewer_is_owner 一致）。"""
    @wraps(f)
    def w(*a, **k):
        if not viewer_is_owner():
            return _forbid()
        return f(*a, **k)
    return w


def _set_cookie(resp, name, value, ttl):
    resp.set_cookie(name, value, max_age=ttl, httponly=True, secure=True, samesite="Lax", path="/")


# ───────── 登入牆（類似 TradingView：登入後才能使用站內功能） ─────────
_OPEN_PATHS = ("/api/me", "/healthz", "/health", "/auth/", "/api/public/")
_OWNER_ONLY_GET = ("/api/health", "/api/settings", "/api/audit", "/api/diagnostics", "/api/admin/",
                   "/api/backtest", "/api/backfill", "/api/learning",
                   "/api/analysis",   # 2026-11-14：外資門檻研究會在背景跑 5～8 分鐘，只限站主
                   "/api/watchlist",  # 2026-11-28 資安稽核：單人模式站主自選股（含 note），非站主不應讀；會員用 /api/my/watchlist
                   # 2026-12-03 上線前隱私／資安稽核：資料來源額度與錯誤狀態屬系統內部資訊，只給站主
                   # （/api/finmind/status 原本只掛 admin_required，ADMIN_AUTH_REQUIRED=0 時等於沒保護）
                   "/api/finmind/status", "/api/source_health",
                   "/api/trading")    # 2026-12-24 交易安全中心：縱深防禦（本身另有 sub＋後台＋TOTP 檢查，不符回 404）
# 2026-12-06 NEW-10（站主核准）：原始碼不再寫死站主 email，站主名單只讀環境變數 OWNER_EMAILS（逗號分隔）。
# 沒設定時沒有任何人是站主（fail-closed），並由正式環境自檢（health._check_prod_config）標為失敗、記錯誤日誌。
DEFAULT_OWNER = ""
_OWNER_ENV_LOGGED = False


def owner_emails() -> set:
    global _OWNER_ENV_LOGGED
    raw = os.environ.get("OWNER_EMAILS", "").strip()
    out = {e.strip().lower() for e in raw.split(",") if e.strip()}
    if not _OWNER_ENV_LOGGED:
        _OWNER_ENV_LOGGED = True
        import logging as _lg
        if out:
            _lg.getLogger(__name__).info("OWNER_EMAILS 已設定：%d 個站主帳號", len(out))   # 只記數量，不記 email
        else:
            _lg.getLogger(__name__).error("OWNER_EMAILS 未設定：目前沒有任何帳號具站主權限")
    return out


def owner_subs():
    """★ 12/26 站主綁定 Google 帳號編號（選用）：OWNER_SUBS 是逗號分隔的純數字編號。
    回傳 None＝沒設定（只比對 email，維持原本行為）；set＝要同時符合 email 與編號。
    有設定但格式全錯時回空集合（沒有人是站主），不退回只比對 email——設定寫錯要看得出來，不能悄悄放寬。"""
    raw = os.environ.get("OWNER_SUBS", "").strip()
    if not raw:
        return None
    return {x for x in re.split(r"[,\s]+", raw) if re.fullmatch(r"[0-9]{6,64}", x)}


def is_owner(m) -> bool:
    if not (bool(m) and (m.get("email") or "").strip().lower() in owner_emails()):
        return False
    subs = owner_subs()
    if subs is None:
        return True
    # email 每次登入都會照 Google 回傳的值覆寫；編號（sub）是 Google 帳號永久不變的識別，綁定後換了 email 也不會認錯人
    return str(m.get("sub") or "") in subs


def owner_watch_codes() -> set:
    """★ 2026-11-04（通知偏好「只自選」用）：機主所有自選股清單裡的代號集合（server 端、
    無請求情境也能用）。抓不到或無自選回空集合。"""
    try:
        ensure_tables()
        from state_store import store
        emails = [e for e in owner_emails() if e]
        if not emails:
            return set()
        with store._conn() as conn:
            subs = [r["sub"] for r in map(vault.person, conn.execute("SELECT sub, email FROM members").fetchall()) if (r["email"] or "").lower() in emails]
            rows = [r for s in subs for r in conn.execute("SELECT DISTINCT code FROM member_watch WHERE sub=?", (s,)).fetchall()]
        return {str(dict(r)["code"]) for r in rows if dict(r).get("code")}
    except Exception as e:
        logger.warning(f"owner_watch_codes: {e}")
        return set()


def viewer_watch_codes():
    """目前登入者自己的自選股代號（所有清單，大寫）；沒登入回空集合，讀取失敗回 None（呼叫端不可當成「沒有自選」）。
    只查這個人的帳號編號；登入功能關閉的單人模式用站內自選股。"""
    try:
        from state_store import store
        m = current_member()
        if m:
            ensure_tables()
            with store._conn() as conn:
                rows = conn.execute("SELECT DISTINCT code FROM member_watch WHERE sub=?", (m["sub"],)).fetchall()
            return {str(dict(r)["code"]).upper() for r in rows if dict(r).get("code")}
        if viewer_is_owner():
            return {str(w.get("code") or str(w.get("ticker") or "").split(".")[0]).upper() for w in store.watchlist_get() or []} - {""}
        return set()
    except Exception as e:
        logger.warning(f"viewer_watch_codes: {type(e).__name__}")
        return None


def _forbid():
    r = jsonify({"error": "此功能僅限站主使用", "forbidden": True})
    r.status_code = 403
    r.headers["Cache-Control"] = "no-store"
    return r


def _login_off_guard(p):
    """★ 12/05 稽核 SEC-03：登入牆關閉（未設定登入、或 REQUIRE_LOGIN=0）時，站主專屬讀取與所有寫入原本對任何人開放
    （只有掛 owner_required 的路由會擋）。改為一律以 viewer_is_owner() 判斷：正式環境預設 fail-closed
    （OWNER_FAIL_OPEN 未設＝非站主 → 403），本機單人模式預設視為站主、不受影響。"""
    if p.startswith("/api/") and not p.startswith(_OPEN_PATHS):
        _write = (request.method not in ("GET", "HEAD", "OPTIONS")
                  and not (p.startswith("/api/my/") or p == "/api/me"))   # 會員自己的資料照原本規則
        if (_write or p.startswith(_OWNER_ONLY_GET)) and not viewer_is_owner():
            return _forbid()
    return None


def _usage_gate(m, p):
    """★ 12/26 每個帳號的用量偵測（見 usage_watch）：會員查個股的讀取才算「查了一檔」；自己的自選股操作（/api/my/）不算、也不看。
    回 None＝放行；今天已達上限又要查新的個股才回 429。偵測本身出錯一律放行。"""
    try:
        import usage_watch
        code = None
        if request.method == "GET" and not p.startswith("/api/my/"):
            va = request.view_args or {}
            code = va.get("code") or va.get("ticker")
            if code is not None:
                code = str(code).split(".")[0][:8]       # 2330.TW 與 2330 算同一檔
        if usage_watch.note(m.get("sub") or "", code):
            return None
        r = jsonify({"error": "這個帳號今天查詢的個股數量已達上限，明天恢復；已查過的個股照常可看。如果是正常使用，請用「問題回報」告訴站主。",
                     "usage_limited": True})
        r.status_code = 429
        r.headers["Cache-Control"] = "no-store"
        return r
    except Exception as e:
        logger.warning(f"usage_gate: {type(e).__name__}")
        return None


def gate():
    """before_request：登入功能已啟用時，/api/* 需 Google 登入（或後台管理員已登入）才能存取。
    登入功能未設定時完全不鎖（本機）；REQUIRE_LOGIN=0 只在本機與測試環境有效（12/26 起正式環境不接受）。
    通過登入牆的唯一方式是有效的 Google 會員登入；後台密碼、其他金鑰都不算。"""
    try:
        if not enabled():
            # ★ 資安（2026-11-28）：正式環境登入設定意外遺失 → 受保護的 /api/ 一律擋下（503），
            # 不讓「沒設定登入」把整個後台對外全開。開放路徑（/api/me、/api/public、/healthz）與
            # 靜態頁照常，方便操作者診斷與還原設定。本機／刻意關登入不受影響。
            if login_misconfigured_in_prod():
                pp = request.path
                if pp.startswith("/api/") and not pp.startswith(_OPEN_PATHS):
                    r = jsonify({"error": "登入設定遺失，服務暫時停用", "login_required": True})
                    r.status_code = 503
                    r.headers["Cache-Control"] = "no-store"
                    return r
            return _login_off_guard(request.path)
        p = request.path
        # CSRF 第二道防線：會改變資料的請求若帶有 Origin，必須與本站相同（SameSite=Lax 之外再擋一層）
        if request.method not in ("GET", "HEAD", "OPTIONS") and (p.startswith("/api/") or p.startswith("/auth/")):
            og = request.headers.get("Origin")
            if og and urllib.parse.urlparse(og).netloc != request.host:
                return _forbid()
        if login_wall_off():
            return _login_off_guard(p)
        if not p.startswith("/api/") or p.startswith(_OPEN_PATHS):
            return None
        m = current_member()
        if m:
            if is_owner(m):
                return None
            # 一般會員（任何 Google 帳號都能註冊）：只能讀資料與管理自己的自選股，
            # 不能觸發掃描／回測／回填、不能改共用設定或看後台資料。
            if request.method not in ("GET", "HEAD", "OPTIONS"):
                if not (p.startswith("/api/my/") or p == "/api/me"):
                    return _forbid()
            elif p.startswith(_OWNER_ONLY_GET):
                return _forbid()
            return _usage_gate(m, p)
        # ★ 12/26 站主要求「只能用 Google 登入」：原本沒有會員登入、但後台 cookie 還有效時也放行
        #   （Google 登出後最長還能用到後台登入過期）。後台密碼是站主登入之後的第二層，本身不是登入方式——拿掉這個例外。
        r = jsonify({"error": "請先使用 Google 登入", "login_required": True})
        r.status_code = 401
        r.headers["Cache-Control"] = "no-store"
        return r
    except Exception as e:
        logger.warning(f"gate: {e}")
        # ★ 資安（2026-11-09）：認證過程發生例外時改為 fail-closed——對受保護的 /api/ 路徑
        # （非開放清單）一律擋下（503），不再無聲 return None＝放行。原本的 fail-open 會在
        # 資料庫/驗證服務出錯時讓受保護 API 被放行。靜態頁與開放路徑不受影響。
        # 12/27：回應改用 auth_unavailable（與「沒登入」分開，網頁不會像被登出）。
        try:
            p = request.path
            if p.startswith("/api/") and not p.startswith(_OPEN_PATHS):
                return auth_unavailable()
        except Exception:
            pass
        return None


def viewer_is_owner() -> bool:
    """目前這個請求是不是站主（登入功能沒開＝單人使用，預設視為站主）。
    ★ 資安（2026-11-09）：單人模式（未設定登入/REQUIRE_LOGIN=0）預設仍視為站主以便本機/研究使用；
    正式環境可設環境變數 OWNER_FAIL_OPEN=0 改為 fail-closed（未登入即非站主，owner 端點一律 403），
    避免「沒設定登入」被當成「所有人都是站主」。預設值保持現狀、不會把既有單人使用者鎖在門外。"""
    try:
        if not enabled() or login_wall_off():
            # ★ 資安（2026-11-28）：正式環境登入設定意外遺失時 fail-closed（不把「沒設定」當成「所有人都是站主」）。
            if login_misconfigured_in_prod():
                return False
            # ★ 12/05 稽核 SEC-03（Codex 複審）：登入功能有設定、只是 REQUIRE_LOGIN=0 關掉登入牆時，
            #   以 Google 登入的站主 cookie 仍算站主——登入牆與 owner_required 用同一個判定，不把真正的站主鎖在外面
            if enabled() and is_owner(current_member()):
                return True
            # ★ 2026-12-02 Codex 審查 [27]：正式環境（Render）預設改為 fail-closed——刻意關登入（REQUIRE_LOGIN=0）時
            # 不再把所有訪客當站主；要單人模式必須明確設 OWNER_FAIL_OPEN=1。本機研究環境維持原本預設（視為站主）。
            # ★ 12/26：正式環境不再接受 OWNER_FAIL_OPEN（原本設成 1 就人人都是站主）；本機研究環境維持預設（視為站主）。
            if _in_production():
                return False
            return os.environ.get("OWNER_FAIL_OPEN", "1").strip() != "0"
        return is_owner(current_member())
    except Exception:
        return False


# 一般會員（外部測試者）看不到會透露站主本金的欄位：建議張數／股數、風險金額、損益金額。
# 設計哲學：隱藏「金額（TWD 絕對值）」，保留「比率（%）」。
# 2026-11-28 全站資安稽核：補齊遺漏的金額絕對值欄位——帳戶聚合（long_market_value/long_cost/
# cash_available/unrealized_pnl/cur_risk/short_notional/short_entry_notional）與訊號部位金額
# （position_value/roundtrip_cost）。原本遺漏使非站主會員可由 cash_available+long_cost 直接得本金，
# 或由 position_value÷(margin_pct/100) 反推本金。藏掉這些金額即切斷反推；margin_pct/risk_pct 為
# 純比率、本身不洩漏本金故保留（與既有「會員看得到 risk_pct」設計一致）。純輸出過濾、不改任何數字。
_PRIVATE_KEYS = {"suggested_lots", "suggested_shares", "risk_twd", "pnl_twd", "total_risk_twd", "loss_twd",
                 "lots", "shares", "account_balance",
                 "position_value", "roundtrip_cost",
                 "breakeven_pct",   # 12/05 Codex：由部位金額與取整的手續費算出，理論上可縮小股數範圍；會員頁未使用
                 "long_market_value", "long_cost", "cash_available", "unrealized_pnl",
                 "cur_risk", "short_notional", "short_entry_notional",
                 # 2026-12-03 上線前隱私稽核（會員實測拿得到、可直接或反推本金）：
                 #  account_balance_twd：風控說明裡的本金；raw_json：訊號原文字串（內含張數、風險金額、部位市值，
                 #  _strip 解析不到字串內容，整個拿掉，前端沒用到）；total_pnl／total_pnl_twd／avg_win／avg_loss：
                 #  新台幣損益（改給比率 pl_ratio）；daily_loss：當日虧損金額與上限（上限＝本金×比例）。
                 "account_balance_twd", "raw_json", "total_pnl", "total_pnl_twd", "avg_win", "avg_loss",
                 "daily_loss",
                 # 系統內部狀態只給站主（使用者 12/03：系統有什麼問題只有站主看得到）
                 "errors_detail", "data_issues", "db_ok", "last_err", "last_error",
                 # 2026-12-03 隱私稽核：站主用 Telegram /fill 回報的實際成交價（站主個人交易紀錄）
                 "actual_entry_price",
                 # 2026-12-06 站主／會員隱私審查（Codex）：滑價統計是用站主回報的實際成交價算的
                 # （筆數＋平均／最大／最小），樣本少時可回推站主成交價 → 整塊只給站主
                 "slippage_stats",
                 # 2026-12-06 黑箱隱私探測（Claude）：訊號原文（/api/state 今日訊號、個股頁目前訊號）夾帶站主專用的
                 # 策略治理資訊（/api/strategy/version 對會員是 403）與「因資金／流動性不足下修張數」旗標（透露站主剩餘資金）
                 "strategy_version", "config_hash", "behavior_flags", "code_commit", "cash_capped", "liquidity_capped"}
_PRIVATE_PATHS = ("/api/state", "/api/signals", "/api/positions", "/api/autopsy", "/api/performance",
                  "/api/instruments/", "/api/events", "/api/signal_check/",
                  "/api/quote_status", "/api/market_extras", "/api/freshness")
# 2026-12-03 隱私稽核（使用者：系統有什麼問題只有站主看得到）：以下路徑對非站主再拿掉系統內部狀態——
# 資料源額度、即時報價斷路器計數、掃描比對樣本；「errors」若是原始錯誤字串清單，改成一句通用說明
# （前端只用來判斷要不要顯示「部分資料暫時抓不到」）。欄位名稱都是內部專用，不會誤刪行情資料。
_INTERNAL_KEYS = {"budget_left", "mis_breaker_until", "mis_consec_fail", "mis_fail", "mis_trips",
                  "mis_throttled", "fugle_ok", "fugle_fail", "recon_samples", "stale_samples",
                  "mismatch_samples", "official_bars", "errors_detail"}
_INTERNAL_PATHS = ("/api/quote/", "/api/quote_status", "/api/finmind/stock/", "/api/finmind/market",
                   "/api/calendar", "/api/market_extras", "/api/intraday/", "/api/instruments/", "/api/state",
                   "/api/signals")
_GENERIC_ERR = "部分資料來源暫時抓取失敗，稍後會自動重試"
# 2026-12-03 隱私觀察員 P1-6：掃描批次代號（run_id）是內部除錯資訊。會員端只拿到同值同碼的代稱
# （前端仍可比對「漏斗與訊號卡是不是同一批」），看不到真正的批次代號。
_RUN_ID_KEYS = {"run_id", "scan_run_id"}
# /api/state 的 scan_audit：會員端只留漏斗用的公開統計（掃描時間、檢查／通過檔數、耗時），抽查與校正細節只給站主
_AUDIT_PUBLIC = {"run_id", "slot", "date", "universe", "examined", "skipped", "passed", "skip_rate", "duration_sec"}


def _rid_tag(v):
    if not isinstance(v, str) or not v:
        return v
    import hashlib
    return "b" + hashlib.sha256(("ts-run:" + v).encode("utf-8")).hexdigest()[:10]


# 12/05 隱私審查：大盤環境文字對會員改成中性說法——「風控狀態讀取失敗」是資料庫問題（系統內部），
# 只給站主；資料暫缺仍照實告知（不讓分數看起來是完整資料算的），但不用「異常／熔斷判斷不完整」等內部用語。
_MEMBER_STATUS_TEXT = {
    "大盤資料異常": "大盤資料暫缺",
    "VIX 資料缺漏（熔斷判斷不完整）": "部分市場資料暫缺",
    "🔴 風控狀態讀取失敗，暫停判斷": "⚠️ 暫不判斷",
    "⚠️ 大盤資料異常，暫不判斷": "⚠️ 大盤資料暫缺，暫不判斷",
    "⚠️ 謹慎（VIX 資料缺漏，熔斷判斷不完整）": "⚠️ 謹慎（部分市場資料暫缺）",
}

# 分類建議裡只跟站主自己有關的兩句（單日虧損熔斷、風控資料庫讀不到），見 _member_system_status
_OWNER_ONLY_ADVICE = {"🔴 單日虧損熔斷中，暫停新訊號", "🔴 風控狀態讀取失敗，暫停判斷"}


def _member_system_status(ss: dict) -> dict:
    out = dict(ss)
    out.pop("vix", None)                   # 1/2：VIX 只給站主；market_overview 早就不送，這裡漏了同一個數字
    if isinstance(out.get("env_status"), str):
        out["env_status"] = _MEMBER_STATUS_TEXT.get(out["env_status"], out["env_status"])
    # 2026-12-27（B7 時發現）：can_trade 會因「站主自己的單日虧損熔斷」或「風控資料庫讀不到」變成 False，分類建議也會直接寫出來，
    # 等於把站主的虧損狀態與系統問題給會員看。會員端只用公開的大盤資料重算：同一套門檻，拿掉這兩個原因。
    sc, stop = out.get("env_score"), bool(out.get("stop_buy"))
    if "can_trade" in out:
        out["can_trade"] = (not stop) and isinstance(sc, (int, float)) and sc >= 50
    ca = out.get("category_advice")
    if isinstance(ca, dict):
        pub = ("⚠️ 大盤資料暫缺，暫不判斷" if sc is None else "🔴 觀望" if stop or sc < 40 else "⚠️ 謹慎" if sc < 70 else "✅ 適合交易")
        ca = {c: (pub if a in _OWNER_ONLY_ADVICE else a) for c, a in ca.items()}
        out["category_advice"] = {c: (_MEMBER_STATUS_TEXT.get(a, a) if isinstance(a, str) else a) for c, a in ca.items()}
    return out


def _strip_internal(o, errs: bool = True):
    if isinstance(o, dict):
        out = {}
        for k, v in o.items():
            if k in _INTERNAL_KEYS:
                continue
            if k in _RUN_ID_KEYS:
                out[k] = _rid_tag(v)
                continue
            # 2026-12-04 會員視角審查：個股頁等回應的「xxx_error」欄位是 Python 例外原文（含上游主機、逾時細節），
            # 前端沒有用到；會員端換成一句通用說明（保留欄位，只換文字）。布林／數字型的同名欄位不動。
            if isinstance(k, str) and k.endswith("_error") and isinstance(v, str):
                out[k] = _GENERIC_ERR
                continue
            # 12/05 隱私審查：個股頁巢狀的 error 欄位（flags／revenue_status／fundamental_profile）也是例外原文
            if k == "error" and isinstance(v, str) and errs:     # 400 的使用者訊息（如代號格式不正確）照原文
                out[k] = _GENERIC_ERR
                continue
            if k == "errors" and isinstance(v, list) and v and all(isinstance(x, str) for x in v):
                out[k] = [_GENERIC_ERR]
                continue
            # 12/05 隱私審查（使用者：系統有什麼問題只有站主看得到）：今日定案狀態對會員只講結果——
            # 未完成＝今日沒有正式訊號（none）；讀不到＝不給；備援定案的方式不給。
            if k == "today_final" and isinstance(v, dict):
                st = v.get("state")
                if st == "unknown":
                    continue
                tf = {kk: vv for kk, vv in v.items() if kk != "mode"}
                if st == "missing":
                    tf["state"] = "none"
                out[k] = tf
                continue
            if k in ("sentiment_score", "sentiment_zh", "sentiment_missing", "sentiment_floor"):
                continue                       # 1/2：情緒分數用到 VIX，只給站主；/api/state 最上層漏了（見 research_access.strip_market）
            if k == "system_status" and isinstance(v, dict):
                out[k] = _member_system_status(_strip_internal(v))
                continue
            # 12/05 Codex 二次審查：訊號的發布時段 fallback_*（08:20 沒完成、改由 08:55 備援）是系統內部狀態，
            # 會員端統一成「盤前正式定案」（final），不透露走了備援。
            if k == "scan_slot" and isinstance(v, str) and v.startswith("fallback"):
                out[k] = "final"
                continue
            if k == "scan_audit" and isinstance(v, dict):
                out[k] = {kk: (_rid_tag(vv) if kk in _RUN_ID_KEYS else vv) for kk, vv in v.items() if kk in _AUDIT_PUBLIC}
                continue
            if k == "scan_history" and isinstance(v, list):
                out[k] = [_strip_internal({kk: vv for kk, vv in r.items() if kk != "errors"}) if isinstance(r, dict) else r
                          for r in v]
                continue
            out[k] = _strip_internal(v, errs)
        return out
    if isinstance(o, list):
        return [_strip_internal(v, errs) for v in o]
    return o
# 2026-12-03：個股頁的「董監持股」是證交所／櫃買公開申報的股數（含內部人名單），跟站主本金無關；
# 原本因欄位名也叫 shares 被一併移除，會員看到「董監持股（張）—」。這些區塊整塊不過濾。
_PUBLIC_SUBTREES = {"board_holding"}
_LOTS_TEXT = re.compile(r"建議約\s*[\d.,]+\s*張[，,]?\s*")


def _equity_index(curve):
    """資金曲線改成以第一點＝100 的指數（形狀、報酬率完全相同，但看不出本金金額）。"""
    base = None
    for p in curve:
        b = p.get("balance") if isinstance(p, dict) else p
        if isinstance(b, (int, float)) and not isinstance(b, bool) and b:
            base = float(b)
            break
    out = []
    for p in curve:
        if isinstance(p, dict):
            q = {k: _strip(v) for k, v in p.items() if k not in _PRIVATE_KEYS}
            b = p.get("balance")
            q["balance"] = round(b / base * 100, 4) if base and isinstance(b, (int, float)) else None
            out.append(q)
        elif isinstance(p, (int, float)) and not isinstance(p, bool):
            out.append(round(p / base * 100, 4) if base else None)
        else:
            out.append(None)
    return out


def _strip(o):
    if isinstance(o, dict):
        out = {}
        for k, v in o.items():
            if k in _PRIVATE_KEYS:
                continue
            if k in _PUBLIC_SUBTREES:     # 公開申報資料（與站主本金無關），整塊原樣保留
                out[k] = v
                continue
            out[k] = _equity_index(v) if (k == "equity_curve" and isinstance(v, list)) else _strip(v)
        aw, al = o.get("avg_win"), o.get("avg_loss")
        if (isinstance(aw, (int, float)) and isinstance(al, (int, float)) and al
                and not isinstance(aw, bool) and "pl_ratio" not in out):
            out["pl_ratio"] = round(abs(aw / al), 4)      # 盈虧比（只給比率，不含金額）
        return out
    if isinstance(o, list):
        return [_strip(v) for v in o]
    if isinstance(o, str) and "建議約" in o:
        # health.check_signal 的流動性說明「建議約 N 張，占當日成交…」：張數配合公開的風險%可反推本金
        return _LOTS_TEXT.sub("", o)
    return o


# ★ 2026-12-06 隱私方案 B（站主核准）：會員只看「已結案績效彙總」（勝率、報酬率、權益曲線指數等）。
# 今日／進行中訊號（哪一檔、方向、進出場價、停損停利）、逐筆交易明細、持倉，只給站主。
# 訊號相關路由（/api/signals、/api/positions…）已從會員白名單移除；這裡處理「同一個回應裡混有訊號」的共用端點。
_PLANB_PATHS = ("/api/state", "/api/performance", "/api/instruments/", "/api/screener", "/api/fundamentals_radar")
_PLANB_DROP = {"active_signal", "active_signal_error", "signal_history", "signal_history_error",
               "tracked_signal", "has_signal", "recent_trades", "today_final",
               # 2026-12-07 Codex 方案 B 審查：最新訊號檔數、各批候選／送出檔數、掃描稽核樣本（稽核頁只給站主）
               "signal_count", "signals_found", "signals_sent", "scan_history", "scan_audit"}
_PLANB_BLOCKS = {"active_signal", "signal_history"}


_PLANB_CURVE_MIN_TRADES = 3     # 會員版權益曲線：相鄰兩點之間至少累積幾筆平倉


def _planb_daily_curve(curve, today=None):
    """權益曲線每筆平倉一點 → 相鄰點差就是單筆報酬。
    會員版：以平倉日為單位、且相鄰兩點之間至少累積 _PLANB_CURVE_MIN_TRADES 筆平倉才出一點
    （2026-12-07 Codex 第 2 輪：只合併同日仍會在「當天只有一筆平倉」時露出單筆報酬）。
    尚未湊滿門檻的最後幾筆先不畫，等累積夠了再出現。
    2026-12-07 Codex 第 3 輪：① 只畫「已過完的日子」（台北日期早於今天）——當天的點若先出現、
    之後同日又多一筆平倉，前後兩次回應相減就是那一筆的報酬；② 日期缺的點不當成一天，併入下一個有日期的點；
    ③ 已彙總的點帶 trades 欄位，外層快取命中時再過濾一次不會被當成逐筆資料重抽（原本會只剩起點）。"""
    if not isinstance(curve, list):
        return curve
    if any(isinstance(p, dict) and "trades" in p for p in curve):
        return curve
    if today is None:
        import datetime as _dt
        today = (_dt.datetime.now(_dt.timezone.utc) + _dt.timedelta(hours=8)).strftime("%Y-%m-%d")
    out, n = [], 0
    for i, p in enumerate(curve):
        if not isinstance(p, dict):
            continue
        d = p.get("date")
        if d == "起始":
            out.append(p)
            continue
        n += 1
        if not isinstance(d, str) or not d or d >= today:
            continue
        nxt = curve[i + 1] if i + 1 < len(curve) else None
        if isinstance(nxt, dict) and nxt.get("date") == d:
            continue
        if n >= _PLANB_CURVE_MIN_TRADES:
            out.append({"date": d, "balance": p.get("balance"), "trades": n})
            n = 0
    return out


def _planb_member_view(o):
    """遞迴拿掉訊號身分欄位；/api/state 的今日訊號清單改成空清單（前端照「今天沒有訊號給你看」處理）。"""
    if isinstance(o, dict):
        perf = "equity_curve" in o and "win_rate" in o     # 績效彙總（/api/performance、/api/state.win_rate）
        out = {}
        for k, v in o.items():
            if k in _PLANB_DROP:
                continue
            if perf and k == "pending":        # 進行中持倉筆數只給站主
                continue
            if perf and k == "equity_curve":
                out[k] = _planb_daily_curve(v)
                continue
            if k == "active_signals":
                out[k] = []
                continue
            if k == "failed_blocks" and isinstance(v, list):
                out[k] = [b for b in v if not ((isinstance(b, dict) and b.get("block") in _PLANB_BLOCKS)
                                               or (isinstance(b, str) and b in _PLANB_BLOCKS))]
                continue
            out[k] = _planb_member_view(v)
        return out
    if isinstance(o, list):
        return [_planb_member_view(v) for v in o]
    return o


# 12/26：不在 _INTERNAL_PATHS 的路徑，成功回應裡也可能夾帶 Python 例外原文（分項查詢失敗時寫進 error 欄位）。
# 系統問題只有站主看得到：非站主的所有 /api 回應都過這一關。判斷只看「像不像程式錯誤」，中文提示與狀態代碼不動。
_ERR_KEY = re.compile(r"(?:^|_)errors?$")
_CODE = re.compile(r"[a-z0-9_:.\-]{1,60}\Z")          # 狀態代碼（如 login_required）
_RAW_HINTS = ("ConnectionPool", "Max retries exceeded", "timed out", "[Errno ", "Error:", "Exception:",
              "exception:", "NoneType", "has no attribute", "index out of range", "invalid literal for", "unsupported operand")
_CJK = re.compile(r"[\u4e00-\u9fff]")


def _raw_err(s: str, err_key: bool) -> bool:
    if any(h in s for h in _RAW_HINTS):
        return True
    return err_key and bool(s) and not _CJK.search(s) and not _CODE.match(s)


def _strip_raw_errors(o, err_key: bool = False):
    """把例外原文換成通用說明；沒有命中的內容原樣保留。回傳 (新物件, 是否有改)。"""
    if isinstance(o, dict):
        out, hit = {}, False
        for k, v in o.items():
            out[k], h = _strip_raw_errors(v, isinstance(k, str) and bool(_ERR_KEY.search(k)))
            hit = hit or h
        return out, hit
    if isinstance(o, list):
        pairs = [_strip_raw_errors(v, err_key) for v in o]
        return [p[0] for p in pairs], any(p[1] for p in pairs)
    if isinstance(o, str) and _raw_err(o, err_key):
        return _GENERIC_ERR, True
    return o, False


def _scrub_raw_errors(resp):
    if (resp.status_code >= 500 or not request.path.startswith("/api/") or resp.direct_passthrough
            or not (resp.content_type or "").startswith("application/json")):
        return
    import protect
    if protect.own_content(resp):
        return
    body = resp.get_data()
    if protect.known_clean("raw_err", body):
        return
    raw = resp.get_data(as_text=True)
    if not ("error" in raw or any(h in raw for h in _RAW_HINTS)):
        protect.note_clean("raw_err", body)
        return
    if viewer_is_owner():
        return
    data, hit = _strip_raw_errors(json.loads(raw))
    if not hit:
        protect.note_clean("raw_err", body)
    else:
        logger.warning(f"會員回應夾帶錯誤原文，已換成通用說明：{request.method} {request.path}")
        resp.set_data(json.dumps(data, ensure_ascii=False))
        resp.headers["Content-Length"] = str(len(resp.get_data()))


# 12/31 效能：這幾個端點的內容全站共用，會員每次開頁拿到的是同一份，過濾結果記在 protect.scrub_memo（最多 6 MB）。
# 依個人清單產生的端點（/api/events、/api/calendar/feed）不列入。
_SCRUB_MEMO_PATHS = ("/api/state", "/api/fundamentals_radar", "/api/screener", "/api/instruments/", "/api/freshness",
                     "/api/market_extras", "/api/finmind/")


def scrub_private(resp):
    """after_request：非站主的回應移除本金相關欄位。須在 protect.install 之後註冊（先於快取寫入執行）。"""
    try:
        p = request.path
        priv, internal = p.startswith(_PRIVATE_PATHS), p.startswith(_INTERNAL_PATHS)
        planb = p.startswith(_PLANB_PATHS)
        if ((priv or internal or planb) and resp.status_code in (200, 400)
                and (resp.content_type or "").startswith("application/json") and not viewer_is_owner()):
            import protect
            body, key = resp.get_data(), None
            if resp.status_code == 200 and p.startswith(_SCRUB_MEMO_PATHS):      # 過濾結果只由內容、路徑種類與台北日期（權益曲線只畫到昨天）決定
                key = (priv, internal, planb, p == "/api/state", int((time.time() + 8 * 3600) // 86400), protect.body_digest(body))
            out = protect.scrub_memo.get(key) if key else None
            if out is None:
                data = json.loads(body)
                if priv and resp.status_code == 200:
                    data = _strip(data)
                if planb:
                    data = _planb_member_view(data)
                    if p == "/api/state" and isinstance(data, dict):
                        data.pop("win_rate", None)       # 績效只給站主（OWNER-1228-OK 第 16 項）
                if internal:
                    data = _strip_internal(data, errs=resp.status_code == 200)
                out = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
                if key:
                    protect.scrub_memo.put(key, out)
            resp.set_data(out)
            resp.headers["Content-Length"] = str(len(resp.get_data()))
        _scrub_raw_errors(resp)
    except Exception as e:
        logger.warning(f"scrub_private: {e}")
        # ★ 12/05 稽核 NEW-02：過濾失敗時原本直接回傳未過濾的站主資料（之後還會以會員身分寫進快取）。
        #   改為 fail-closed：私有／內部路徑、且無法確認是站主 → 回 500、不快取（快取只寫 200）。
        try:
            p = request.path
            sensitive = p.startswith(_PRIVATE_PATHS) or p.startswith(_INTERNAL_PATHS) or p.startswith(_PLANB_PATHS)
        except Exception:
            sensitive = True
        if sensitive and resp.status_code in (200, 400):
            try:
                owner = viewer_is_owner()
            except Exception:
                owner = False
            if not owner:
                # 原地改寫（不另建回應），保留其他 after_request 已加上的安全標頭（Codex 12/05）
                resp.set_data(json.dumps({"error": "暫時無法提供這項資料，請稍後再試"}, ensure_ascii=False))
                resp.status_code = 500
                resp.mimetype = "application/json"
                resp.headers["Content-Length"] = str(len(resp.get_data()))
                resp.headers["Cache-Control"] = "no-store"
    return resp


# ───────── 路由：登入 ─────────
@bp.route("/api/me")
def api_me():
    import live_quote
    if not enabled():
        return jsonify({"login_enabled": False, "user": None, "live": live_quote.url_for(viewer_is_owner(), False)})
    m = None
    try:
        m = current_member()
    except Exception as e:
        # 12/27：原本回 200＋user:null，網頁會當成「沒登入」而變成登出畫面。讀不到就照實說讀不到。
        logger.warning(f"/api/me: {type(e).__name__}")
        return auth_unavailable()
    u = None
    if m:
        u = {"name": m.get("name") or m.get("email"), "email": m.get("email"), "owner": is_owner(m)}
        import member_devices
        member_devices.note(request.cookies.get(COOKIE, ""), request)
        if u["owner"]:
            u["sub"] = m.get("sub")      # 12/24：站主設定 TRADING_OWNER_SUB 用（自己的 Google 帳號編號，只回給站主本人）
    return jsonify({"login_enabled": True, "user": u, "terms_version": TERMS_VERSION, "notices": site_settings.notices() if u else [],
                    "live": live_quote.url_for(bool(u and u["owner"]), bool(u))})


@bp.route("/auth/google")
def auth_google():
    if not enabled():
        return redirect("/?login=disabled")
    if not auth_rate_ok():
        return redirect("/?login=busy")
    # ★ 12/26 站主要求「登入前要先知道隱私與 cookie 的使用方式」：未登入頁勾選同意後，連結會帶上目前的條款版本；
    #   沒帶或版本不對（直接開這個網址、條款改版前留下的舊連結）一律送回未登入頁，不前往 Google。
    if (request.args.get("consent") or "") != TERMS_VERSION:
        return redirect("/?login=consent")
    state, nonce = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
    q = urllib.parse.urlencode({
        "client_id": client_id(), "redirect_uri": _redirect_uri(), "response_type": "code",
        "scope": "openid email profile", "state": state, "nonce": nonce, "prompt": "select_account"})
    resp = redirect(GOOGLE_AUTH + "?" + q)
    _set_cookie(resp, OAUTH_COOKIE, sign({"s": state, "n": nonce, "c": TERMS_VERSION, "exp": int(time.time()) + OAUTH_TTL}), OAUTH_TTL)
    return resp


def verify_id_token(idt: str, nonce: str, now=None):
    """直接從 Google token 端點拿到的 id_token：檢查 iss／aud／exp／nonce／email_verified，回傳 claims 或 None。"""
    try:
        claims = json.loads(_unb64(idt.split(".")[1]))
    except Exception:
        return None
    now = now or time.time()
    if claims.get("iss") not in ("accounts.google.com", "https://accounts.google.com"):
        return None
    if claims.get("aud") != client_id() or claims.get("exp", 0) <= now:
        return None
    if claims.get("nonce") != nonce or not claims.get("sub"):
        return None
    # 2026-12-03 資安稽核：原本只擋「明確為 False」，欄位缺少時會放行；站主身分以 email 判斷，改為必須明確驗證過
    if claims.get("email_verified") not in (True, "true"):
        return None
    return claims


@bp.route("/auth/google/callback")
def auth_callback():
    if not enabled():
        return redirect("/?login=disabled")
    if not auth_rate_ok():
        return redirect("/?login=busy")
    ck = unsign(request.cookies.get(OAUTH_COOKIE, ""))
    state, code = request.args.get("state", ""), request.args.get("code", "")
    if request.args.get("error") or not ck or not code or not same_text(ck.get("s"), state):
        record_login("", "", False, "state_or_error")
        return redirect("/?login=failed")
    if ck.get("c") != TERMS_VERSION:      # 12/26：這次登入不是從「已勾選同意目前版本」開始的（含登入途中條款改版）
        record_login("", "", False, "no_consent")
        return redirect("/?login=consent")
    slot = _login_slot()
    if slot is None:
        return redirect("/?login=crowd")
    try:
        return _callback(ck, code)
    finally:
        slot.release()


def _callback(ck: dict, code: str):
    try:
        # 逾時上限：連線 5 秒、讀取 8 秒（12/27，原本各 15 秒）；逾時照舊回「登入失敗，請再試一次」
        r = requests.post(GOOGLE_TOKEN, data={
            "code": code, "client_id": client_id(), "client_secret": _client_secret(),
            "redirect_uri": _redirect_uri(), "grant_type": "authorization_code"}, timeout=(5, 8))
        if r.status_code != 200:
            # 只記錄 Google 回傳的錯誤代碼／描述，不記整包原始回應（資安：避免萬一記到敏感內容）
            try:
                _ej = r.json(); _emsg = f"{_ej.get('error')}: {str(_ej.get('error_description'))[:120]}"
            except Exception:
                _emsg = "(非 JSON 回應)"
            logger.warning(f"Google token HTTP {r.status_code}: {_emsg}")
            record_login("", "", False, f"token_http_{r.status_code}")
            return redirect("/?login=failed")
        claims = verify_id_token(r.json().get("id_token", ""), ck.get("n"))
        if not claims:
            record_login("", "", False, "bad_id_token")
            return redirect("/?login=failed")
        sub = str(claims["sub"])
        import op_confirm
        if op_confirm.try_unfreeze(sub) == "frozen":        # 12/27：站主回報「不是我」後凍結；只有能改 Render 設定的人能解除
            record_login(sub, claims.get("email", ""), False, "frozen")
            return redirect("/?login=frozen")
        _st0 = status_of(sub)
        # Codex 第 4 輪 HIGH：暫時停權期間也不能登入（否則停權中簽發的 cookie 在解除後就直接有效）
        if _st0.get("disabled") or _suspended(_st0):
            record_login(sub, claims.get("email", ""), False, "disabled")
            return redirect("/?login=banned")
        with _seat_lock:                                    # 查名額和寫入之間不讓別人插隊
            if seats_full(sub, claims.get("email", "")):
                record_login(sub, claims.get("email", ""), False, "full")
                return redirect("/?login=full")
            is_new = not is_owner({"sub": sub, "email": claims.get("email", "")}) and get_member(sub) is None
            try:
                with _must():
                    upsert_member(sub, claims.get("email", ""), (claims.get("name") or "")[:40], check_seat=True)
            except SeatsFull:
                record_login(sub, claims.get("email", ""), False, "full")
                return redirect("/?login=full")
        if is_new:
            _joined_notice()
    except Exception as e:
        logger.warning(f"auth_callback: {type(e).__name__}")
        return redirect("/?login=failed")
    # ★ 2026-12-06（Codex MEDIUM）：登入 cookie 一定要綁定帳號世代；讀不到會員列（資料庫暫時錯誤等）就走登入失敗，
    # 不發一張下一個請求必定被拒絕的 cookie 卻顯示「登入成功」。
    try:
        m = get_member(sub)
        # Codex 第 5 輪 HIGH：停權檢查與 cookie 版本取自「同一次」狀態讀取。若停權發生在這次讀取之後，
        # 停權會遞增 sess_ver，這張 cookie 的版本就作廢，解除停權後也不會復活。
        st = status_of(sub)
        if st.get("disabled") or _suspended(st):
            record_login(sub, claims.get("email", ""), False, "disabled")
            return redirect("/?login=banned")
        if m and is_owner({"email": claims.get("email", ""), "sub": sub}):
            step = owner_login.need(sub)            # 12/31：站主還要輸入手機驗證器的 6 位數；這時只發等待憑證，還不算登入
            if step:
                owner_login.waited(request, step)
                resp = redirect("/auth/owner-code" if step == "code" else "/?login=code_setup")
                resp.delete_cookie(OAUTH_COOKIE, path="/")
                if step == "code":
                    _set_cookie(resp, owner_login.COOKIE, owner_login.wait_token(sub, int(st.get("sess_ver") or 0), _gen(m)), owner_login.WAIT_TTL)
                return resp
        tok, ttl = _login_token(sub, claims.get("email", ""), m, st)
    except Exception as e:
        logger.warning(f"auth_callback sign: {type(e).__name__}")
        tok, ttl = None, 0
    return _finish_login(sub, claims.get("email", ""), tok, ttl)


def _login_token(sub: str, email: str, m, st, mark: bool = False):
    """(登入 cookie 內容, 有效秒數)；讀不到會員列就回 (None, …)，由 _finish_login 走登入失敗。"""
    ttl = session_ttl(is_owner({"email": email, "sub": sub}))
    if not m:
        return None, ttl
    now = int(time.time())
    return sign({"sub": sub, "exp": now + ttl, "iat": now, "v": int(st.get("sess_ver") or 0), "g": _gen(m), "k": _session_kind(),
                 "j": secrets.token_hex(8), **({owner_login.MARK: 1} if mark else {})}), ttl     # 12/24 PR-B：每次登入的 cookie 都不同


def _finish_login(sub: str, email: str, tok, ttl: int):
    """身分都確認完：寫紀錄、發登入 cookie、比對裝置。"""
    try:
        if not tok:   # 稽核紀錄要和使用者看到的結果一致（Codex 第 3 輪）
            record_login(sub, email, False, "sign_failed")
            return redirect("/?login=failed")
        # 12/27：同意紀錄與登入紀錄都寫成了才發 cookie；任一沒寫成就請本人重試（12/27 審查）
        if not (record_consent(sub) and record_login(sub, email, True, "ok")):
            record_login(sub, email, False, "record_failed")
            return redirect("/?login=retry")
    except Exception as e:
        logger.warning(f"auth_callback record: {type(e).__name__}")
        return redirect("/?login=failed")
    resp = redirect("/?login=ok")
    _set_cookie(resp, COOKIE, tok, ttl)
    import member_devices
    member_devices.note(tok, request)
    import webpush
    webpush.on_login(sub, request)              # 12/28：這台裝置之前若開過別的帳號的手機通知，立刻失效
    resp.delete_cookie(OAUTH_COOKIE, path="/")
    try:   # 12/26 登入偵測：比對這個帳號的常用裝置／網段，新環境或可疑就寄信提醒本人（失敗不影響登入）
        import login_watch
        login_watch.on_login("google", resp, request, owner=is_owner({"email": email, "sub": sub}), sub=sub, email=email)
    except Exception as e:
        logger.debug(f"login_watch: {type(e).__name__}")
    return resp


def mark_login(resp) -> None:
    """站主剛完成驗證器綁定：把目前這次登入換成「已通過第二關」的 cookie（到期時間不變）。開關沒開就不動。"""
    p = unsign(request.cookies.get(COOKIE, ""))
    if owner_login.on() and p and p.get("sub"):
        _set_cookie(resp, COOKIE, sign(dict(p, **{owner_login.MARK: 1})), max(1, int(p["exp"] - time.time())))


@bp.route("/auth/owner-code", methods=["GET", "POST"])
def auth_owner_code():
    """站主登入第二關：輸入手機驗證器的 6 位數（或一組備援碼）。只有剛通過 Google 登入的站主有等待憑證，其他人一律送回首頁。"""
    from flask import make_response, render_template
    p = owner_login.waiting(request.cookies.get(owner_login.COOKIE, "")) if enabled() else None
    if not p:
        return redirect("/?login=code_expired" if request.cookies.get(owner_login.COOKIE) else "/")
    msg, status = "", 200
    if request.method == "POST":
        if urllib.parse.urlparse(request.headers.get("Origin") or "").netloc != request.host:
            return _forbid()
        if not auth_rate_ok():
            return redirect("/?login=busy")
        import stepup
        sub = str(p["w2"])
        try:
            # 等待的這幾分鐘內被停權、登出全部裝置、刪帳重建或凍結，都不能靠舊的等待憑證登入
            m, st = get_member(sub), status_of(sub)
            import op_confirm
            if (not m or not is_owner(m) or st.get("disabled") or _suspended(st) or int(p.get("v") or 0) != int(st.get("sess_ver") or 0)
                    or not hmac.compare_digest(str(p.get("wg") or ""), _gen(m)) or op_confirm.try_unfreeze(sub) == "frozen"):
                record_login(sub, "", False, "code_stale")
                resp = redirect("/?login=code_expired")
                resp.delete_cookie(owner_login.COOKIE, path="/")
                return resp
            stepup.login(sub, (request.form.get("code") or "")[:12], (request.form.get("recovery") or "")[:40])
            tok, ttl = _login_token(sub, m.get("email", ""), m, st, mark=True)
            resp = _finish_login(sub, m.get("email", ""), tok, ttl)
            resp.delete_cookie(owner_login.COOKIE, path="/")
            return resp
        except stepup.Denied as e:
            record_login(sub, "", False, "code_" + e.code[:20])
            msg, status = e.msg, e.status
        except Exception as e:
            logger.error(f"auth_owner_code: {type(e).__name__}")
            msg, status = "暫時無法驗證，請稍後再試。", 503
    r = make_response(render_template("owner_code.html", msg=msg, rec=request.args.get("by") == "recovery"), status)
    r.headers.update({"Cache-Control": "no-store", "Referrer-Policy": "same-origin", "X-Robots-Tag": "noindex, nofollow, noarchive",
                      "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'"})
    return r


def _end_admin_login(resp, everywhere: bool = False):
    """★ 12/26：後台登入是掛在 Google 登入上的第二層，Google 登出時一起在伺服器端作廢（原本會留到自己過期）。
    everywhere=True（站主按「登出所有裝置」）＝所有後台登入都作廢。回傳有沒有確定作廢（12/27：沒作廢成不可回報登出成功）。"""
    try:
        import admin_auth
        if not admin_auth.REQUIRED:
            return True
        if resp is not None:
            resp.delete_cookie(admin_auth.COOKIE, path="/")
        if everywhere:
            return bool(admin_auth.revoke_all())
        return admin_auth.revoke(request.cookies.get(admin_auth.COOKIE, "")) != "unknown"
    except Exception as e:
        logger.error(f"end_admin_login: {type(e).__name__}")
        return False


def _logout_failed(code: str, msg: str):
    r = jsonify({"ok": False, "code": code, "error": msg})
    r.status_code = 503
    r.headers["Cache-Control"] = "no-store"
    r.headers["Retry-After"] = "10"
    return r


@bp.route("/auth/logout", methods=["POST"])
def auth_logout():
    if request.headers.get("X-TS") != "1":
        return jsonify({"error": "請求來源不正確"}), 403
    done = revoke_cookie(request.cookies.get(COOKIE, ""))      # 12/27：最重要的先做，不排在別的查詢後面
    # 2026-12-24 交易安全中心：綁在這一次會員登入上的交易登入一起在伺服器端作廢（不只刪瀏覽器 cookie）
    try:
        import trading_auth
        done = trading_auth.revoke_member_bind(request.cookies.get(COOKIE, "")) is not False and done
    except Exception as e:
        logger.error(f"auth_logout trading revoke: {type(e).__name__}")
        done = False
    import webpush
    webpush.on_logout(request)                  # 12/28：這台裝置的手機通知一起解除
    resp = jsonify({"ok": True})
    done = _end_admin_login(resp) and done
    if not done:                         # 伺服器端沒有全部作廢：這台照樣登出，但不可回報成功
        resp = _logout_failed("logout_incomplete",
                              "這台裝置已登出，但伺服器端的登出紀錄還沒寫成，其他裝置可能還沒登出。"
                              "請幾分鐘後重新登入，再按一次「登出所有裝置」。")
        try:
            import admin_auth
            resp.delete_cookie(admin_auth.COOKIE, path="/")
        except Exception:
            pass
    resp.delete_cookie(COOKIE, path="/")
    return resp


@bp.route("/auth/logout_all", methods=["POST"])
def auth_logout_all():
    """登出所有裝置：把會員的工作階段版本 +1，之前發出的所有登入 cookie 立刻失效。"""
    if request.headers.get("X-TS") != "1":
        return jsonify({"error": "請求來源不正確"}), 403
    try:
        m = current_member()
        if m:
            _sec_write("INSERT INTO member_status (sub, disabled, sess_ver, login_count) VALUES (?, 0, 1, 0) "
                       "ON CONFLICT (sub) DO UPDATE SET sess_ver=member_status.sess_ver+1", (m["sub"],))
    except Exception as e:               # 12/27：一台都沒登出 → 留著這台的登入，才能再按一次
        logger.error(f"auth_logout_all: {type(e).__name__}")
        return _logout_failed("logout_all_failed", "登出沒有完成，所有裝置（包含這台）都還在登入中，請稍後再按一次。")
    if m:
        invalidate_member(m["sub"])
        import webpush
        webpush.on_logout(request, everywhere=m["sub"])      # 12/28：所有裝置的手機通知一起解除
        try:   # 12/26 登入偵測：登出所有裝置＝懷疑被冒用 → 常用裝置紀錄清空、重新學習
            import login_watch
            login_watch.forget_member(m["sub"])
        except Exception:
            pass
    resp = jsonify({"ok": True})
    resp.delete_cookie(COOKIE, path="/")
    if m and not _end_admin_login(resp, everywhere=is_owner(m)):
        resp = _logout_failed("logout_incomplete", "所有裝置的網站登入已登出，但後台登入還沒確定作廢。"
                              "請重新登入，到「系統工具 → 資安」再按一次登出所有後台登入。")
        resp.delete_cookie(COOKIE, path="/")
    return resp


@bp.route("/api/my/devices", methods=["GET"])
@login_required
def my_devices_get():
    """登入中的裝置（12/31）：只回登入者自己的。"""
    import member_devices
    tok = request.cookies.get(COOKIE, "")
    try:
        member_devices.note(tok, request)
        return jsonify({"items": member_devices.listing(request.member["sub"], tok)})
    except Exception as e:
        logger.warning(f"my_devices_get: {type(e).__name__}")
        return jsonify({"error": "裝置清單暫時無法讀取"}), 503


@bp.route("/api/my/devices/logout", methods=["POST"])
@login_required
def my_devices_logout():
    """登出其中一台：那台的登入憑證立即作廢。"""
    import member_devices
    did = json_body().get("id")
    try:
        r = member_devices.end(request.member["sub"], did if isinstance(did, str) else "", request.cookies.get(COOKIE, ""))
    except Exception as e:
        logger.error(f"my_devices_logout: {type(e).__name__}")
        return jsonify({"error": "登出沒有完成，請稍後再按一次。"}), 503
    if r == "me":
        return jsonify({"error": "這是你現在用的裝置，請用帳號選單的「登出」。"}), 400
    if r == "gone":
        return jsonify({"error": "這台已經登出，或登入已到期。"}), 404
    if r == "late":
        return jsonify({"error": "那台已經擋下，但紀錄還沒寫成，系統會自動補寫。幾分鐘後請再看一次清單。"}), 503
    return jsonify({"ok": True})


# ───────── 路由：站主後台（會員統計） ─────────
def _tw_date(iso: str) -> str:
    try:
        return (datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(timezone(timedelta(hours=8)))).strftime("%Y-%m-%d")
    except Exception:
        return ""


def _tw_hour(iso: str):
    try:
        return datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(timezone(timedelta(hours=8))).hour
    except Exception:
        return None


def member_stats() -> dict:
    ensure_tables()
    now = datetime.now(timezone(timedelta(hours=8)))
    today = now.strftime("%Y-%m-%d")
    N_SERIES = 60                                             # 時間序列拉長到 60 天（登入紀錄保留 90 天，資料足夠）
    days = [(now - timedelta(days=i)).strftime("%Y-%m-%d") for i in range(N_SERIES - 1, -1, -1)]
    d7 = (now - timedelta(days=6)).strftime("%Y-%m-%d")       # 近 7 天（含今天）
    d30 = (now - timedelta(days=29)).strftime("%Y-%m-%d")     # 近 30 天（含今天）
    with _store()._conn() as conn:
        ms = [vault.person(r) for r in conn.execute("SELECT sub, email, name, created_at, last_login FROM members").fetchall()]
        st = {r["sub"]: dict(r) for r in conn.execute("SELECT sub, disabled, login_count, disabled_until FROM member_status").fetchall()}
        cut = (datetime.now(timezone.utc) - timedelta(days=N_SERIES)).isoformat()
        ev = [vault.person(r, "login_events") for r in conn.execute("SELECT at, sub, email, ok, reason, ip_hash, ua FROM login_events WHERE at >= ? ORDER BY at DESC", (cut,)).fetchall()]
    for m in ms:
        m["created_day"], m["last_day"] = _tw_date(m.get("created_at") or ""), _tw_date(m.get("last_login") or "")
    ok_by_day, fail_by_day = {d: 0 for d in days}, {d: 0 for d in days}
    new_by_day = {d: 0 for d in days}
    for m in ms:
        if m["created_day"] in new_by_day:
            new_by_day[m["created_day"]] += 1
    hours = [0] * 24
    fail_reasons: dict = {}
    dev = {"mobile": 0, "desktop": 0}
    for e in ev:
        d = _tw_date(e["at"])
        if d in ok_by_day:
            (ok_by_day if e["ok"] else fail_by_day)[d] += 1
        if e["ok"]:
            h = _tw_hour(e["at"])
            if h is not None:
                hours[h] += 1
            dev["mobile" if re.search(r"Mobi|Android|iPhone|iPad", e.get("ua") or "") else "desktop"] += 1
        else:
            r = e.get("reason") or "未註明"
            fail_reasons[r] = fail_reasons.get(r, 0) + 1
    fails24 = sum(1 for e in ev if not e["ok"] and e["at"] >= (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat())
    rows = [{"name": m.get("name") or "", "email": m.get("email") or "", "created": m["created_day"], "last_login": m["last_day"],
             "logins": (st.get(m["sub"]) or {}).get("login_count", 0),      # 12/31：會員的自選股連檔數都不查（站主也不看）
             "disabled": bool((st.get(m["sub"]) or {}).get("disabled")),
             "suspended": _suspended(st.get(m["sub"]) or {}),
             "suspended_until": _tw_date((st.get(m["sub"]) or {}).get("disabled_until") or "") if _suspended(st.get(m["sub"]) or {}) else None,
             "sub": m["sub"], "owner": is_owner(m)}
            for m in sorted(ms, key=lambda x: x.get("last_login") or "", reverse=True)]
    return {
        "total": len(ms), "disabled": sum(1 for r in rows if r["disabled"]),
        "new_today": sum(1 for m in ms if m["created_day"] == today), "new_7d": sum(1 for m in ms if m["created_day"] >= d7),
        "new_30d": sum(1 for m in ms if m["created_day"] >= d30),
        "active_today": sum(1 for m in ms if m["last_day"] == today), "active_7d": sum(1 for m in ms if m["last_day"] >= d7),
        "active_30d": sum(1 for m in ms if m["last_day"] >= d30),
        "fails_24h": fails24,
        "login_hours": hours,                                  # 24 格：各時段（台北）成功登入次數
        "fail_reasons": sorted(({"reason": k, "n": v} for k, v in fail_reasons.items()), key=lambda x: -x["n"]),
        "devices": dev,                                        # 近 60 天成功登入的裝置分佈（粗分手機／桌機）
        "series": [{"d": d, "ok": ok_by_day[d], "fail": fail_by_day[d], "new": new_by_day[d]} for d in days],
        "members": rows,
        "events": [{"at": e["at"], "email": e["email"], "ok": bool(e["ok"]), "reason": e["reason"], "ip": e["ip_hash"][:8], "ua": e["ua"][:60]} for e in ev[:120]],
    }


@bp.route("/api/admin/members", methods=["GET"])
def admin_members():
    m = current_member()
    if not is_owner(m):
        return _forbid()
    import live_quote
    return jsonify({**member_stats(), "seats": {"used": seats_used(), "cap": member_cap()}, "live_mode": live_quote.mode()})


@bp.route("/api/admin/members/status", methods=["POST"])
@owner_audit.kept("member_disable")
@stepup.required(lambda: "停用會員" if json_body().get("disabled") else "恢復會員")
def admin_member_status():
    m = current_member()
    if not is_owner(m):
        return _forbid()
    if request.headers.get("X-TS") != "1":
        return jsonify({"error": "請求來源不正確"}), 403
    d = json_body()
    if d.get("disabled") not in (True, False):         # 沒寫清楚要停權還是恢復，就不動作
        return jsonify({"error": "缺少必要欄位：disabled"}), 400
    sub, dis = str(d.get("sub") or ""), 1 if d["disabled"] else 0
    if not dis:
        g.audit_name = "member_enable"
    target = get_member(sub)
    if not target:
        return jsonify({"error": "找不到會員"}), 404
    if is_owner(target):
        return jsonify({"error": "不能停權站主帳號"}), 400
    # 恢復（disabled=0）時一併清掉暫時停權的到期時間，避免「解除了永久停權卻還卡在暫時停權」。
    with _must(), _store()._conn() as conn:
        conn.execute("INSERT INTO member_status (sub, disabled, sess_ver, login_count, disabled_until) VALUES (?, ?, ?, 0, NULL) "
                     "ON CONFLICT (sub) DO UPDATE SET disabled=EXCLUDED.disabled"
                     # 2026-12-06（Codex）：停權時一併作廢既有登入，解除停權後須重新登入，舊 cookie 不會自動恢復
                     + (", sess_ver=member_status.sess_ver+1" if dis else ", disabled_until=NULL"), (sub, dis, dis))
    invalidate_member(sub)
    return jsonify({"ok": True, "disabled": bool(dis)})


@bp.route("/api/admin/members/suspend", methods=["POST"])
@owner_audit.kept("member_suspend")
@stepup.required("暫停會員使用")
def admin_member_suspend():
    """暫時停權：設定天數，到期自動恢復（不需手動解除）。期間內無法登入、現有登入立即失效。"""
    m = current_member()
    if not is_owner(m):
        return _forbid()
    if request.headers.get("X-TS") != "1":
        return jsonify({"error": "請求來源不正確"}), 403
    d = json_body()
    sub = str(d.get("sub") or "")
    try:
        days = int(d.get("days") or 0)
    except (TypeError, ValueError):
        days = 0
    if not (1 <= days <= 365):
        return jsonify({"error": "天數需在 1～365 之間"}), 400
    target = get_member(sub)
    if not target:
        return jsonify({"error": "找不到會員"}), 404
    if is_owner(target):
        return jsonify({"error": "不能停權站主帳號"}), 400
    until = (datetime.now(timezone.utc) + timedelta(days=days)).isoformat()
    with _must(), _store()._conn() as conn:
        conn.execute("INSERT INTO member_status (sub, disabled, sess_ver, login_count, disabled_until) VALUES (?, 0, 1, 0, ?) "
                     "ON CONFLICT (sub) DO UPDATE SET disabled_until=EXCLUDED.disabled_until, "
                     "sess_ver=member_status.sess_ver+1", (sub, until))   # 暫時停權也作廢既有登入（同上）
    invalidate_member(sub)
    return jsonify({"ok": True, "suspended_until": until, "days": days})


@bp.route("/api/admin/members/logout", methods=["POST"])
@owner_audit.kept("member_logout")
@stepup.required("強制會員登出")
def admin_member_logout():
    """強制登出（不封鎖）：把該會員所有裝置踢出、需重新登入，但帳號仍可用。"""
    m = current_member()
    if not is_owner(m):
        return _forbid()
    if request.headers.get("X-TS") != "1":
        return jsonify({"error": "請求來源不正確"}), 403
    sub = str(json_body().get("sub") or "")
    if not get_member(sub):
        return jsonify({"error": "找不到會員"}), 404
    with _must(), _store()._conn() as conn:
        conn.execute("INSERT INTO member_status (sub, disabled, sess_ver, login_count) VALUES (?, 0, 1, 0) "
                     "ON CONFLICT (sub) DO UPDATE SET sess_ver=member_status.sess_ver+1", (sub,))
    invalidate_member(sub)
    return jsonify({"ok": True})


@bp.route("/api/admin/members/delete", methods=["POST"])
@owner_audit.kept("member_delete")
@stepup.required("永久刪除會員資料")
def admin_member_delete():
    """永久刪除會員：清除會員身分、自選股、分組與其登入紀錄（不可復原）。站主帳號不可刪。"""
    m = current_member()
    if not is_owner(m):
        return _forbid()
    if request.headers.get("X-TS") != "1":
        return jsonify({"error": "請求來源不正確"}), 403
    sub = str(json_body().get("sub") or "")
    target = get_member(sub)
    if not target:
        return jsonify({"error": "找不到會員"}), 404
    if is_owner(target):
        return jsonify({"error": "不能刪除站主帳號"}), 400
    try:
        delete_member_data(sub)
    except Exception:
        return jsonify({"error": "刪除失敗，資料沒有變動"}), 500
    return jsonify({"ok": True})


# ★ 2026-12-03（全站檢視：使用者不能自己刪帳號；站主刪除時漏掉意見回饋）：一個函式刪完這個人的所有資料，
# 站主刪除與本人刪除共用，之後新增個人資料表只要加進這份清單。
MEMBER_TABLES = ("member_watch", "member_groups", "member_status", "member_prefs", "member_alerts", "member_alert_levels",
                 "member_drawings", "member_records", "member_notes", "member_note_meta", "member_sent", "member_notify", "member_feed_read", "member_radar_seen", "member_push", "member_sessions",
                 "member_consent", "login_events", "members")


def _ensure_feedback_table():
    try:
        import feedback as _fb     # 函式內匯入：feedback 模組本身匯入 members
        _fb.ensure_table()
    except Exception as e:
        logger.warning(f"feedback ensure_table: {type(e).__name__}")


def delete_member_data(sub: str):
    """同一個交易內刪完（任何一步失敗就整批回復，不會只刪一半），失敗會記錄並往上拋。
    也刪掉同一個 email、但沒有 sub 的登入紀錄（登入失敗時只記得到 email）。"""
    ensure_tables()
    _ensure_feedback_table()
    email = ((get_member(sub) or {}).get("email") or "").strip()
    # ★ 2026-12-03（資安稽核）：被停權的會員若被刪除，原本連停權紀錄一起刪掉 → 再用 Google 登入就是全新帳號。
    # 停權中的帳號保留 member_status 這一列（只有 sub 與停權旗標，沒有 email／姓名等個資），並讓舊登入失效。
    keep_ban = effective_disabled(status_of(sub))
    try:
        with _must(), _store()._conn() as conn:
            for tbl in MEMBER_TABLES:
                if keep_ban and tbl == "member_status":
                    conn.execute("UPDATE member_status SET sess_ver=sess_ver+1, login_count=0 WHERE sub=?", (sub,))
                    continue
                conn.execute(f"DELETE FROM {tbl} WHERE sub=?", (sub,))
            conn.execute("DELETE FROM feedback WHERE sub=?", (sub,))
            if email:
                for r in conn.execute("SELECT id, sub, email FROM login_events WHERE sub='' OR sub IS NULL").fetchall():
                    if vault.person(r, "login_events")["email"] == email:
                        conn.execute("DELETE FROM login_events WHERE id=?", (r["id"],))
    except Exception as e:
        logger.error(f"delete_member_data failed: {type(e).__name__}: {e}")
        raise
    invalidate_member(sub)
    try:   # 12/26 登入偵測：刪除帳號時一併刪掉這個帳號的常用裝置／網段雜湊紀錄
        import login_watch
        login_watch.forget_member(sub)
    except Exception:
        pass


@bp.route("/api/my/account/delete", methods=["POST"])
def my_account_delete():
    """本人永久刪除帳號：自選股、分組、提醒、設定、通知、回饋、登入紀錄、同意紀錄全部刪除（不可復原）。
    需在頁面輸入「刪除」確認；站主帳號不能用這個方式刪除。"""
    if request.headers.get("X-TS") != "1":
        return jsonify({"error": "請求來源不正確"}), 403
    m = current_member()
    if not m:
        return jsonify({"error": "請先登入"}), 401
    if is_owner(m):
        return jsonify({"error": "站主帳號不能在這裡刪除"}), 400
    if str(json_body().get("confirm") or "").strip() != "刪除":
        return jsonify({"error": "請輸入「刪除」確認"}), 400
    try:
        delete_member_data(m["sub"])
    except Exception:
        return jsonify({"error": "刪除失敗，資料沒有變動，請稍後再試"}), 500
    logger.info("member self-deleted")
    resp = jsonify({"ok": True})
    resp.delete_cookie(COOKIE, path="/")
    return resp


# ★ 2026-12-03：服務條款與隱私說明的同意紀錄。登入頁寫明「登入即表示同意」並附連結；每次登入記下目前版本（同版本只記一次）。
TERMS_VERSION = "2027-01-01"      # 1/1：重要變更改在站內公告、補上美國官方來源與新的個人設定。12/31：補上登入中的裝置清單。12/29：補上各頁使用次數（只有總數）。12/27：補上個股筆記、持股成本、圖表範本，並更正「畫面偏好存在哪裡」；legal.html 內容有改就要換版本（有測試）。12/26：隱私說明補上登入安全資料與 cookie 清單、條款補上禁止 AI 訓練與轉售；登入前要先勾選同意


def record_consent(sub: str) -> bool:
    """同意條款的紀錄。回傳有沒有寫成；沒寫成就不可讓這次登入完成（見 auth_callback）。"""
    try:
        _sec_write("INSERT INTO member_consent (sub, ver, at) VALUES (?, ?, ?) ON CONFLICT (sub, ver) DO NOTHING",
                   (sub, TERMS_VERSION, _now()))
        return True
    except Exception as e:
        logger.error(f"record_consent 寫入失敗: {type(e).__name__}")
        return False


# ───────── 路由：自選股 ─────────
def _clean_group(v) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[<>&\"'\\]", "", str(v or ""))).strip()[:12]


def flag_details(code, fx, black=None):
    """★ 2026-11-30：自選股警示明細（使用者要求「被列入注意股或相關名單要警示並說明原因」）。
    來源都是官方名單（market_extras.build_flags）：上市處置／注意＝證交所 announcement/punish、notice；
    上櫃處置／注意＝櫃買 tpex_disposal_information、tpex_trading_warning_information；暫停交易、變更交易、停資停券同 market_extras。
    level：fail＝無法正常交易或高風險（暫停交易、變更交易、處置）；warn＝注意股、停資停券。
    在處置／注意名單（stock_universe.watch_codes）裡、但官方明細表查不到原因時，標「原因待官方明細」，不自行編造原因。"""
    out = []
    h = (fx.get("halt") or {}).get(code)
    if h:
        out.append({"key": "halt", "level": "fail", "label": "暫停交易",
                    "period": f"{h.get('from') or ''}～{h.get('to') or '未定'}", "reason": "主管機關或交易所公告暫停交易"})
    if code in (fx.get("altered") or []):
        out.append({"key": "altered", "level": "fail", "label": "變更交易",
                    "reason": "列為變更交易方法（分盤或全額交割類），流動性與成交風險高"})
    d = (fx.get("twse_disposal") or {}).get(code) or (fx.get("otc_disposal") or {}).get(code)
    if d:
        out.append({"key": "disposal", "level": "fail", "label": "處置股", "period": d.get("period", ""),
                    "reason": d.get("reason", ""), "measures": d.get("measures", ""), "detail": d.get("detail", "")})
    a = (fx.get("twse_attention") or {}).get(code) or (fx.get("otc_attention") or {}).get(code)
    if a:
        out.append({"key": "attention", "level": "warn", "label": "注意股", "period": a.get("period", ""),
                    "reason": a.get("reason", "")})
    if not d and not a and black and code in black:
        out.append({"key": "disposal_or_attention", "level": "warn", "label": "處置／注意",
                    "reason": "在證交所或櫃買中心公布的處置或注意名單中（原因待官方明細）"})
    m = (fx.get("margin_stop") or {}).get(code)
    if m:
        out.append({"key": "margin_stop", "level": "warn", "label": "停資停券",
                    "period": f"{m.get('from', '')}～{m.get('to', '')}", "reason": m.get("reason", "")})
    return out


def _flags_for(code, market, fx, black):
    out = []
    if code in (fx.get("halt") or {}):
        out.append("暫停交易")
    if code in (fx.get("altered") or []):
        out.append("變更交易")
    if (code in black or code in (fx.get("otc_disposal") or {}) or code in (fx.get("otc_attention") or {})
            or code in (fx.get("twse_disposal") or {}) or code in (fx.get("twse_attention") or {})):
        out.append("處置／注意")
    if code in (fx.get("margin_stop") or {}):
        out.append("停資停券")
    return out


_ROWS_WEB_S = 5.0        # 自選股一次請求等外部來源的總上限（秒）；各來源同時在背景抓，不是一段接一段


def _left(t0) -> float:
    return max(0.3, _ROWS_WEB_S - (time.time() - t0))


def _web_kick(key, fn):
    """網頁請求一開始先排進背景（同一份同時只抓一次），不等。"""
    import req_budget as _rb
    if _rb.in_request():
        _rb.kick(key, _rb.web_job(fn))


def _valuation_hot():
    """記憶體裡還沒過期的估值表；沒有回 None。現成的就直接用，不去排背景池（池子被別的冷抓占滿時會白等）。"""
    import fundamentals as _fu
    e = _fu._cache.get("valuation_map") or {}
    ok = e.get("data") and time.time() - e.get("ts", 0) < _fu._TTL_OVERRIDE.get("valuation_map", _fu._CACHE_TTL_SEC)
    return e["data"] if ok else None


def _web_or(key, fn, budget, fallback, info, what):
    """網頁請求在背景抓（同一份同時只抓一次），最多等 budget 秒；等不到用 fallback()，並在 info["pending"] 記下哪一項還在讀。
    不是網頁請求就照舊直接呼叫。"""
    import req_budget as _rb
    if not _rb.in_request():
        return fn()
    try:
        return _rb.run(key, _rb.web_job(fn), budget)
    except _rb.Pending:
        info.setdefault("pending", []).append(what)
        return fallback()


_INST_QUICK_S = 0.8        # 手上有已存的法人資料時，最多陪新的抓這麼久


def _watch_inst(t0, info):
    """自選股的法人買賣超：(資料, 資訊)。快取過期時先等 0.8 秒，等不到就用已存的官方資料（日期跟著那一份）、背景換新；
    手上什麼都沒有才等到上限。已存的若就是這時候該有的那一個交易日，不必提示還在讀取。
    2027-01-01 正式環境：半夜快取過期，第一個開自選股的人陪著重抓 2.8 秒，抓回來的是同一天。"""
    import data_fetcher as _df
    hit = _df._inst_cache_pair("inst_today")
    if hit and hit[0]:
        return hit                    # 還新鮮的快取，日期跟著它
    got = {}

    def prev():
        d, got["info"] = _df._inst_web_nowait("inst_today")
        return d
    tmp = {}
    d = _web_or("wl_inst", _df.fetch_institutional_flow, min(_INST_QUICK_S, _left(t0)), prev, tmp, "法人買賣超") or {}
    late = tmp.get("pending") or []
    if late and not d:
        got.clear()
        tmp = {}
        d = _web_or("wl_inst", _df.fetch_institutional_flow, _left(t0), prev, tmp, "法人買賣超") or {}
        late = tmp.get("pending") or []
    if late and not (d and str(got["info"].get("date") or "").replace("-", "") == _df._inst_ask_days()[0]):
        info.setdefault("pending", []).extend(late)
    if not late and (e := _df._inst_cache_pair("inst_today")) and e[0] is d:
        got["info"] = e[1]            # 剛抓到的：日期取自同一份，不讀可能已被別的請求改掉的共用狀態
    return d, got.get("info")


def build_rows(items, view="quote", info=None):
    """把清單代號補上即時報價、訊號、旗標。報價用 build_live_universe（盤中為官方即時快照）。

    view 控制「看盤樣式」要帶哪些額外欄位（像三竹可切換報價／基本／籌碼）：
      - quote（預設）：只有報價＋訊號＋旗標，不額外抓任何資料（零延遲）。
      - basic：加本益比／殖利率／淨值比，取自 fetch_valuation_map()（全市場一次、已快取）；
        12/28 再加月營收年增率（帶月份）與今年累計每股盈餘（帶季別），只讀快取與資料庫，不為此對外抓。
      - chips：加「今日三大法人買賣超（張）」，取自 fetch_institutional_flow()（全市場一次、已快取）。
    兩個額外來源都是整個市場一張快取表、每檔只做字典查詢，不逐檔對外抓取，所以切換樣式不會變慢；
    抓不到就留 None（前端顯示「—」），不以推估或舊值充數。
    ★ 2026-12-27：網頁請求等外部來源都有上限。info（選填的 dict）會帶回：
      flags＝交易限制名單的狀態與日期（pending／unavailable 時不可當成沒有限制）、pending＝這次還沒讀到的項目。"""
    info = info if info is not None else {}
    t0 = time.time()
    import data_fetcher as _df
    import fundamentals as _fu
    import market_extras
    market_extras.kick_web()              # 名單過期就先在背景更新，和下面的行情同時進行
    if view == "basic" and _valuation_hot() is None:
        _web_kick("valuation_map", _fu.fetch_valuation_map)
    elif view in ("chips", "cards") and not _df._inst_cache_pair("inst_today"):
        _web_kick("wl_inst", _df.fetch_institutional_flow)
    from stock_universe import build_live_universe, watch_codes
    uni = {s["code"]: s for s in build_live_universe()}
    _watch = watch_codes()
    try:
        fx, info["flags"] = market_extras.get_flags_web(_left(t0))
    except Exception as e:
        logger.warning(f"build_rows flags: {type(e).__name__}")
        fx, info["flags"] = {}, {"state": "unavailable", "date": None}
    _unknown = info["flags"]["state"] in ("pending", "unavailable")
    sigs = {}
    try:
        # ★ 2026-12-06 隱私方案 B：哪幾檔有進行中的訊號只給站主看；會員的自選股不標訊號
        for p in (_store().get_recent_signals(limit=80, days_back=30) if viewer_is_owner() else []):
            if p.get("result") == "pending" and p.get("status") == "active":
                sigs[str(p.get("ticker", "")).split(".")[0]] = p
    except Exception:
        pass
    vm = {}
    if view == "basic":
        try:
            vm = _valuation_hot() or _web_or("valuation_map", _fu.fetch_valuation_map, _left(t0),
                         lambda: (_fu._cache.get("valuation_map") or {}).get("data"), info, "本益比等估值") or {}
        except Exception:
            vm = {}
    fund = _watch_fund([it["code"] for it in items]) if view == "basic" else {}
    inst = {}
    _inst_nowait = {}
    if view in ("chips", "cards"):
        try:
            inst, _i = _watch_inst(t0, info)
            if _i:
                _inst_nowait["info"] = _i
        except Exception:
            inst = {}
    # 2026-12-04 資料新鮮度稽核 B3：T86 當天還沒公布時，fetch_institutional_flow 會往前拿最近一個交易日的資料，
    # 原本不帶日期、前端標「外資今日」，等於把昨天的數字當今天。附上實際資料日期，前端依日期標示。
    inst_date = None
    if inst:
        try:
            from data_fetcher import inst_used_date
            if _inst_nowait:
                _d = str((_inst_nowait.get("info") or {}).get("date") or "").replace("-", "")
                inst_date = f"{_d[:4]}-{_d[4:6]}-{_d[6:8]}" if len(_d) == 8 and _d.isdigit() else None
            else:
                inst_date = inst_used_date()
        except Exception:
            inst_date = None
    rows = []
    for it in items:
        c = it["code"]
        u = uni.get(c) or {}
        sg = sigs.get(c)
        price, chg = u.get("close"), u.get("change_pct")
        # ★ 2026-11-30：盤中尚未成交時官方快照的收盤價是 0，原本被當成價格顯示「0.00」。≤0 一律視為沒有資料（—）。
        if price is not None and not (price > 0):
            price, chg = None, None
        prev = (price / (1 + chg / 100)) if price and chg is not None else None
        # 2026-12-03 外行人首測 #17：漲跌「金額」原本用四捨五入後的漲跌幅倒推（台積電顯示 ▲5.08，實際是 5.00），
        # 會出現台股不存在的跳動單位。官方行情有漲跌金額就直接用；沒有才倒推。
        _oc = u.get("change")
        row = {
            "code": c, "name": u.get("name") or it.get("name"), "market": u.get("market") or it.get("market"),
            "sector": u.get("sector"), "price": price,
            "change": (None if price is None else round(float(_oc), 2) if isinstance(_oc, (int, float)) and not isinstance(_oc, bool)
                       else round(price - prev, 2) if prev else None), "change_pct": chg,
            "volume_lots": u.get("volume_lots"), "live": bool(u.get("live")), "quote_date": u.get("quote_date"),
            "signal": ({"direction": sg.get("direction"), "score": sg.get("score")} if sg else None),
            "flags": _flags_for(c, u.get("market"), fx, _watch),
            "flag_details": flag_details(c, fx, _watch),
            "listed": bool(u),
        }
        if _unknown:
            row["flags_pending"] = True       # 名單還沒拿到：flags 空的是「不知道」，不是沒有限制
        if view == "basic":
            import content_audit
            from fundamentals import yield_shown
            v = vm.get(c) or {}
            row.update({"val_date": v.get("date"), "pe": v.get("pe"), "yield_pct": yield_shown(v),
                        "pb": None if "pb" in content_audit.held_fields(c) else v.get("pb"), **(fund.get(c) or {})})
        elif view in ("chips", "cards"):
            q = inst.get(c) or {}
            row.update({"inst_foreign": q.get("foreign_net"), "inst_trust": q.get("trust_net"),
                        "inst_total": q.get("total_net"), "inst_date": inst_date if q else None})
        rows.append(row)
    _attach_events(rows)
    _overlay_fresh_quotes(rows)
    if view == "cards":
        _attach_card_metrics(rows)
        if any(r.get("metrics_pending") for r in rows):
            info.setdefault("pending", []).append("走勢與均線等指標")
    return rows


def _attach_chips(rows, streak):
    """自選股「籌碼」加：上櫃的三大法人（櫃買中心存檔）、外資與投信連續買賣天數（正買負賣）、融資餘額與較前一日增減。
    只讀資料庫；連續天數的最近一天要和畫面上那天的買賣超同一天才給，否則留空，不把舊的天數配新的日期。"""
    import ui_data
    codes = [r["code"] for r in rows]
    try:
        since = (datetime.now(timezone.utc) + timedelta(hours=8) - timedelta(days=60)).strftime("%Y-%m-%d")
        days = ui_data._inst_codes(codes, since)
    except Exception as e:
        logger.warning(f"_attach_chips inst: {type(e).__name__}")
        days = {}
    for r in rows:
        r.update(f_streak=None, t_streak=None, mg_bal=None, mg_chg=None, mg_date=None)
        seq = [{"date": d, **v} for d, v in sorted((days.get(r["code"]) or {}).items(), reverse=True)]
        if seq and r.get("market") == "OTC" and r.get("inst_foreign") is None:
            x = seq[0]
            r.update(inst_foreign=x["foreign"], inst_trust=x["trust"], inst_total=x["total"], inst_date=x["date"])
        if seq and r.get("inst_date") == seq[0]["date"]:
            r.update(f_streak=streak(seq, "foreign"), t_streak=streak(seq, "trust"))
    try:
        import chip_ranks
        for r in rows:
            m = chip_ranks.margin_latest(r["code"])
            if m:
                r.update(mg_bal=m["bal"], mg_chg=m["chg"], mg_date=m["date"])
    except Exception as e:
        logger.warning(f"_attach_chips margin: {type(e).__name__}")


def _watch_fund(codes):
    """自選股「基本」：{代號: {rev_yoy, rev_period, eps_ytd, eps_period}}。全市場月營收用記憶體裡現成的那份，季報一次查完。
    核對中的數字不給；去年同月營收是 0 或負數時年增率沒有意義，留空。
    已過公布期限卻還停在更早一期的（來源失敗留下的舊值、還沒回填的季報）也留空，不當成最新一期。"""
    import content_audit
    import ui_data
    out = {c: {"rev_yoy": None, "rev_period": None, "eps_ytd": None, "eps_period": None} for c in codes}
    try:
        import fundamentals as _fu
        rm = (_fu._cache.get("monthly_revenue") or {}).get("data")
        if rm is None or not _fu._rev_cache_fresh():
            _web_kick("wl_revenue", _fu.fetch_monthly_revenue_map)          # 沒有或過期就背景先抓，不等它
        due = ui_data.due_month()
        for c in codes:
            r = (rm or {}).get(c) or {}
            p = str(r.get("period") or "")
            if len(p) == 5 and p.isdigit() and r.get("yoy_pct") is not None and f"{int(p[:3]) + 1911}-{p[3:]}" >= due:
                ly = r.get("revenue_ly")
                bad = "yoy" in content_audit.held_fields(c) or (ly is not None and ly <= 0)
                out[c].update(rev_period=f"{int(p[:3]) + 1911}-{p[3:]}", rev_yoy=None if bad else r["yoy_pct"])
    except Exception as e:
        logger.warning(f"watch 月營收：{type(e).__name__}")
    try:
        import fin_history
        due = ui_data.due_quarter()
        for c, r in fin_history.latest_cumulative(codes, limit=120).items():
            if c in out and r.get("eps") is not None and r["period"] >= due:
                out[c].update(eps_period=r["period"], eps_ytd=None if "eps" in content_audit.held_fields(c) else r["eps"])
    except Exception as e:
        logger.warning(f"watch 每股盈餘：{type(e).__name__}")
    return out


def _attach_events(rows):
    """2026-12-27：每檔最近一件事件（除權息、處置／注意、重大訊息、月營收期限）。整份清單一次查完，只讀快取與資料庫。
    event 為 None 且 event_unavailable 是空的＝目前沒有事件；event_unavailable 有內容＝那幾類這次讀不到，不能說沒有。"""
    try:
        import stock_events
        m = stock_events.nearest({r["code"]: r.get("market") for r in rows})
    except Exception as e:
        logger.warning(f"_attach_events: {type(e).__name__}")
        m = None
    for r in rows:
        x = (m or {}).get(r["code"]) or {}
        r["event"] = x.get("event")
        # 12/28：下一件還沒發生（或進行中）的事；重大訊息是已經發生的，不算
        r["next_event"] = min((e for e in x.get("events") or [] if e.get("kind") != "news" and (e.get("days") or 0) >= 0 and e.get("date")),
                              key=lambda e: e["days"], default=None)
        r["event_unavailable"] = x.get("unavailable") if m is not None else ["全部"]


def _card_metrics(code, market):
    """總覽自選股卡（2026-10-28 v4 設計稿）：近 20 日走勢、20MA 與乖離、52 週高低與位置、量比（對前 5 日均量）、RSI14。
    全部由 fetch_ohlcv 日線（已快取）計算；資料不足的欄位留 None，不估算。"""
    from data_fetcher import fetch_ohlcv
    t = code + (".TWO" if str(market or "").upper() in ("OTC", "TPEX", "TWO") else ".TW")
    d = fetch_ohlcv(t, "daily") or {}
    cl = [float(x) for x in (d.get("closes") or []) if x is not None]
    if len(cl) < 2:
        return {}
    hi_s = [float(x) for x in (d.get("highs") or []) if x is not None][-250:] or cl[-250:]
    lo_s = [float(x) for x in (d.get("lows") or []) if x is not None][-250:] or cl[-250:]
    vol = [float(x or 0) for x in (d.get("volumes") or [])]
    out = {"spark": [round(x, 2) for x in cl[-20:]], "spark_dates": (d.get("dates") or [])[-20:], "spark_adj": d.get("adjusted", True)}
    ma = [round(sum(cl[i - 19:i + 1]) / 20, 2) if i >= 19 else None for i in range(len(cl))]
    out["spark_ma20"] = ma[-20:]
    if ma[-1]:
        out["ma20"] = ma[-1]
        out["ma20_gap"] = round((cl[-1] - ma[-1]) / ma[-1] * 100, 2)
    lo52, hi52 = min(lo_s), max(hi_s)
    out.update({"lo52": round(lo52, 2), "hi52": round(hi52, 2),
                "pos52": round((cl[-1] - lo52) / (hi52 - lo52) * 100, 1) if hi52 > lo52 else None,
                "n52": len(hi_s)})                          # 實際用了幾根日 K：不滿一年不可標成 52 週
    if d.get("last_bar_final") == 0:                        # 盤中還沒收完的量不和整天的均量比，改用前一個完整交易日
        vol = vol[:-1]
    if len(vol) >= 6 and sum(vol[-6:-1]) > 0:
        out["vol_ratio"] = round(vol[-1] / (sum(vol[-6:-1]) / 5), 2)
        out["vol_prev"] = d.get("last_bar_final") == 0
    if len(cl) >= 15:
        g = [max(cl[i] - cl[i - 1], 0) for i in range(1, len(cl))]
        l = [max(cl[i - 1] - cl[i], 0) for i in range(1, len(cl))]
        ag, al = sum(g[:14]) / 14, sum(l[:14]) / 14
        for i in range(14, len(g)):
            ag, al = (ag * 13 + g[i]) / 14, (al * 13 + l[i]) / 14
        out["rsi14"] = round(100.0 if al == 0 else 100 - 100 / (1 + ag / al), 1)
    return out


def warm_watch_ohlcv(limit: int = 80, refresh_older_than: float = 0) -> int:
    """2026-12-04 速度：盤中先替會員自選股（全站去重、最多 limit 檔，依加入人數排序）讀一次日 K，讓自選股卡片
    打開時命中快取（12/04 實測卡片 6.6 秒）。只在伺服器內部使用，不回傳、不記錄任何人的清單。回傳預熱檔數。
    refresh_older_than>0（2026-12-05 收盤後預熱用）：記憶體快取已存放超過這麼多秒的先丟掉重抓，
    讓快取在過期前就換新，會員不會碰到剛過期的那一段。"""
    ensure_tables()
    with _store()._conn() as conn:
        rows = conn.execute("SELECT code, MAX(market) AS market, COUNT(DISTINCT sub) AS n FROM member_watch "
                            "GROUP BY code ORDER BY n DESC, code LIMIT ?", (int(limit),)).fetchall()
    items = [{"code": r["code"], "market": r["market"]} for r in rows if r["code"]]
    if refresh_older_than > 0:
        # 先抓好新的再替換（不先刪）：抓的期間會員仍讀得到還在有效期內的舊快取；抓失敗就保留原本的
        import data_fetcher as _df
        from concurrent.futures import ThreadPoolExecutor
        now = time.time()
        old = []
        for it in items:
            t = it["code"] + (".TWO" if str(it.get("market") or "").upper() in ("OTC", "TPEX", "TWO") else ".TW")
            e = _df._cache.get(f"ohlcv_{t}_daily")
            if isinstance(e, dict) and now - (e.get("ts") or 0) > refresh_older_than:
                old.append(t)

        def renew(t):
            try:
                res = _df._fetch_ohlcv_incremental(t, "daily")
                if res:
                    _df._cache_set(f"ohlcv_{t}_daily", res)
            except Exception as e:
                logger.warning(f"warm_watch_ohlcv renew {t}: {e}")

        if old:
            with ThreadPoolExecutor(max_workers=4) as ex:
                list(ex.map(renew, old))
    _attach_card_metrics(items)
    return len(items)


# 自選股卡片的日 K：網頁另外最多等 _CARD_WEB_WAIT 秒，抓取用固定 4 條執行緒、同一檔同時只抓一次（12/27）
_CARD_WEB_WAIT = 2.5
_CARD_POOL = None
_CARD_JOBS: dict = {}
_CARD_LOCK = __import__("threading").Lock()


def _attach_card_metrics_web(rows):
    """網頁請求版：日 K 已在快取的直接算；沒有的排進背景抓，全部合計最多等 _CARD_WEB_WAIT 秒。
    等不到的那幾檔指標留空並標 metrics_pending（背景抓完、下一次更新就有），不推估。"""
    global _CARD_POOL
    import concurrent.futures as cf
    import data_fetcher as _df
    import req_budget as _rb
    jobs = []
    for r in rows:
        t = r["code"] + (".TWO" if str(r.get("market") or "").upper() in ("OTC", "TPEX", "TWO") else ".TW")
        try:
            if _df._cache_get(f"ohlcv_{t}_daily", _df._effective_ohlcv_ttl()):
                r.update(_card_metrics(r["code"], r.get("market")))
                continue
        except Exception as e:
            logger.warning(f"watchlist cards {r.get('code')}: {e}")
            continue
        with _CARD_LOCK:
            f = _CARD_JOBS.get(t)
            if f is None or f.done():
                if _CARD_POOL is None:
                    _CARD_POOL = cf.ThreadPoolExecutor(max_workers=4, thread_name_prefix="wl-card")
                f = _CARD_JOBS[t] = _CARD_POOL.submit(_card_metrics, r["code"], r.get("market"))
        jobs.append((t, r, f))
    if not jobs:
        return
    cf.wait([f for _, _, f in jobs], timeout=_CARD_WEB_WAIT * _rb.SCALE)
    for t, r, f in jobs:
        if not f.done():
            r["metrics_pending"] = True
            continue
        with _CARD_LOCK:
            if _CARD_JOBS.get(t) is f:
                _CARD_JOBS.pop(t, None)
        try:
            r.update(f.result())
        except Exception as e:
            logger.warning(f"watchlist cards {r.get('code')}: {e}")


def _attach_card_metrics(rows):
    import req_budget as _rb
    if _rb.in_request():
        return _attach_card_metrics_web(rows)
    from concurrent.futures import ThreadPoolExecutor
    def one(r):
        try:
            r.update(_card_metrics(r["code"], r.get("market")))
        except Exception as e:
            logger.warning(f"watchlist cards {r.get('code')}: {e}")
    with ThreadPoolExecutor(max_workers=4) as ex:
        list(ex.map(one, rows))


# 2026-12-03 上線前資安稽核：會員連續重新整理自選股時，每次都排進證交所 MIS 的全域節流閘門（每次間隔 1.7 秒），
# 可以把全站共用的執行緒卡住、拖慢站主盤中快照。同一檔 15 秒內共用同一份報價（與 /api/quote_status 快取同級）。
_MIS_TTL = 15.0
_MIS_CACHE: dict = {}
_MIS_LOCK = __import__("threading").Lock()


def _mis_cached(pairs):
    import realtime
    now = time.time()
    out, need = {}, []
    with _MIS_LOCK:
        for code, mk in pairs:
            c = str(code or "").upper()
            hit = _MIS_CACHE.get(c)
            if hit and now - hit[0] < _MIS_TTL:
                if hit[1]:
                    out[c] = hit[1]
            else:
                need.append((code, mk))
    if need:
        got = realtime.fetch_mis(need) or {}
        with _MIS_LOCK:
            if len(_MIS_CACHE) > 3000:
                _MIS_CACHE.clear()
            for code, _mk in need:
                c = str(code or "").upper()
                q = got.get(c)
                _MIS_CACHE[c] = (now, q)
                if q:
                    out[c] = q
    return out


def _overlay_fresh_quotes(rows):
    """★ 修正：2026-10-23——使用者回報「自選股漲跌跟個股研究不一樣（大盤跌、自選股卻顯示上漲）」。
    根因：build_live_universe() 的官方日行情（尤其上市）常晚一天更新，自選股仍顯示前一交易日的
    收盤與漲跌幅；個股研究頁則會改用證交所 MIS 的最新成交（app.py api_instrument 同一套邏輯）。
    這裡一次批次抓清單內所有代號的 MIS 報價，資料日期比官方日行情新才覆蓋（收盤後即當日定案價），
    抓不到就維持官方數字，不估算。"""
    if not rows:
        return
    # 2026-12-24（站主 12/22 決定 OWNER-1222-MIS-OWNER-ONLY 的漏網路徑）：MIS 報價只給站主；
    # 會員與訪客維持官方日行情（照實標資料日期），判斷失敗當成看不到。
    try:
        import intraday_access
        if not intraday_access.allowed():
            return
    except Exception:
        return
    try:
        import realtime
        _pairs = [(r["code"], r.get("market")) for r in rows if r.get("code")]
        got = _web_or(f"wl_mis:{hash(tuple(_pairs))}", lambda: _mis_cached(_pairs), 3.0, dict, {}, "即時報價")
    except Exception as e:
        logger.warning(f"watchlist MIS overlay 失敗：{e}")
        return
    today = realtime.now_tpe().strftime("%Y-%m-%d")
    for r in rows:
        q = got.get(str(r.get("code") or "").upper())
        if not q or not q.get("price") or not q.get("date"):
            continue
        if q["date"] > (r.get("quote_date") or ""):
            r.update({"price": q["price"], "change": q.get("change"), "change_pct": q.get("change_pct"),
                      "quote_date": q["date"], "quote_source": q.get("source"),
                      "live": bool(q["date"] == today and realtime.market_open())})
            if q.get("volume_lots") is not None:
                r["volume_lots"] = q["volume_lots"]


@bp.route("/api/my/watchlist", methods=["GET"])
@login_required
def my_watch_get():
    sub = request.member["sub"]
    gs = groups_of(sub)
    grp = _clean_group(request.args.get("grp")) or (gs[0]["name"] if gs else DEFAULT_GROUP)
    if grp not in [g["name"] for g in gs]:
        grp = gs[0]["name"] if gs else DEFAULT_GROUP
    view = (request.args.get("view") or "quote").strip().lower()
    if view not in ("quote", "basic", "chips", "cards"):
        view = "quote"
    info = {}
    mine = items_of(sub, grp)
    rows = build_rows(mine, view, info)
    extra = {}
    if view == "chips" and rows:
        import sys
        _attach_chips(rows, (sys.modules.get("app") or sys.modules["__main__"])._inst_streak)
    if request.args.get("series") == "1":          # 12/28 新版自選股：近 60 個交易日的盤後序列（只算本人這份清單，不進共用快取）
        import sys
        import ui_data
        core = sys.modules.get("app") or sys.modules["__main__"]       # app 已載入；不重新匯入（會再跑一次開機流程）
        extra["series"] = ui_data.watch_series(mine, core._inst_flow_mark_partial)
    return jsonify({"groups": gs, "grp": grp, "view": view, "items": rows, "mine": _mine(sub),
                    "flags_status": info.get("flags"), "pending": info.get("pending") or [], **extra})


@bp.route("/api/my/watchlist/news", methods=["GET"])
@login_required
def my_watch_news():
    """★ 2026-11-30：我的自選股（所有清單）的官方重大訊息（上市＋上櫃）。只回本人清單內的代號。"""
    try:
        import material_news
        sub = request.member["sub"]
        ensure_tables()
        with _store()._conn() as conn:
            codes = {r["code"] for r in conn.execute("SELECT DISTINCT code FROM member_watch WHERE sub=?", (sub,)).fetchall()}
        try:
            days = max(1, min(int(request.args.get("days", 30) or 30), 365))
        except ValueError:
            days = 30
        level = request.args.get("level") or None
        return jsonify({"codes": sorted(codes), "news": material_news.query(codes, days, level),
                        **material_news.status()})
    except Exception as e:
        logger.error(f"my_watch_news: {e}", exc_info=True)
        return jsonify({"error": "暫時無法讀取重大訊息"}), 500


@bp.route("/api/my/watchlist", methods=["POST"])
@login_required
def my_watch_add():
    from stock_universe import build_full_universe
    j = json_body()
    code = str(j.get("code", "")).strip().upper()
    grp = _clean_group(j.get("grp")) or DEFAULT_GROUP
    if isinstance(j.get("codes"), list):          # 12/27：一次貼上多個代號；check=true 只查名稱、不寫入
        want = list(dict.fromkeys(str(c).strip().upper() for c in j["codes"][:300] if isinstance(c, (str, int))))
        want = [c for c in want if _CODE_RE.match(c)]
        uni = {x.get("code"): x for x in build_full_universe()}
        ok = [{"code": c, "name": uni[c].get("name", ""), "market": uni[c].get("market", "")} for c in want if c in uni]
        if j.get("check"):
            return jsonify({"items": [{"code": s["code"], "name": s["name"]} for s in ok],
                            "unknown": sum(1 for c in want if c not in uni)})
        if not ok:
            return jsonify({"error": "沒有找到可以加入的股票代號"}), 400
        r = add_items(request.member["sub"], grp, ok)
        if r is None:
            return jsonify({"error": "找不到這個清單"}), 404
        return jsonify({"ok": True, **r})
    if not _CODE_RE.match(code):
        return jsonify({"error": "代號格式不正確"}), 400
    s = next((x for x in build_full_universe() if x.get("code") == code), None)
    if not s:
        return jsonify({"error": "查無此股票代號"}), 404
    r = add_item(request.member["sub"], grp, code, s.get("name", ""), s.get("market", ""))
    if r == "group_missing":
        return jsonify({"error": "找不到這個清單"}), 404
    if r == "full":
        return jsonify({"error": f"每個清單最多 {MAX_PER_GROUP} 檔"}), 400
    return jsonify({"ok": True})


@bp.route("/api/my/watchlist", methods=["DELETE"])
@login_required
def my_watch_remove():
    # 2026-12-03 隱私稽核：代號與清單名稱改放 body（放網址會進存取紀錄，站主看得到）；仍相容舊的網址參數
    j = request.get_json(silent=True)
    j = j if isinstance(j, dict) else {}
    code = str(j.get("code") or request.args.get("code", "")).strip().upper()
    grp = _clean_group(j.get("grp") or request.args.get("grp")) or DEFAULT_GROUP
    if not _CODE_RE.match(code):
        return jsonify({"error": "代號格式不正確"}), 400
    remove_item(request.member["sub"], grp, code)
    return jsonify({"ok": True})


@bp.route("/api/my/groups", methods=["POST"])
@login_required
def my_group_add():
    name = _clean_group(json_body().get("name"))
    if not name:
        return jsonify({"error": "請輸入清單名稱"}), 400
    r = add_group(request.member["sub"], name)
    if r == "full":
        return jsonify({"error": f"最多 {MAX_GROUPS} 個清單"}), 400
    if r == "exists":
        return jsonify({"error": "已有同名清單"}), 400
    return jsonify({"ok": True})


@bp.route("/api/my/groups", methods=["DELETE"])
@login_required
def my_group_remove():
    j = request.get_json(silent=True)                           # 清單名稱放 body，不進存取紀錄
    j = j if isinstance(j, dict) else {}
    r = remove_group(request.member["sub"], _clean_group(j.get("name") or request.args.get("name")))
    if r == "last":
        return jsonify({"error": "至少要保留一個清單"}), 400
    return jsonify({"ok": True})


@bp.route("/api/my/prefs", methods=["GET"])
@login_required
def my_prefs_get():
    return jsonify({"prefs": get_prefs(request.member["sub"])})


@bp.route("/api/my/prefs", methods=["PUT", "POST"])
@login_required
def my_prefs_set():
    j = json_body()
    if "prefs" in j:                       # {"prefs": {...}} 形式：prefs 必須是物件
        patch = j["prefs"]
    else:                                   # 也接受直接把偏好當 body（{...}）
        patch = j
    if not isinstance(patch, dict):
        return jsonify({"error": "格式不正確"}), 400
    return jsonify({"prefs": set_prefs(request.member["sub"], patch)})


@bp.route("/api/my/alerts", methods=["GET"])
@login_required
def my_alerts_get():
    al = alerts_of(request.member["sub"])
    if request.args.get("px") == "1" and al:                     # 提醒清單：帶最近價格與日期，從清單編輯時才有得比對；讀不到就不帶
        try:
            px = {r["code"]: r for r in build_rows([{k: a[k] for k in ("code", "name", "market")} for a in al])}
            for a in al:
                r = px.get(a["code"]) or {}
                a.update(price=r.get("price"), quote_date=r.get("quote_date"), live=bool(r.get("live")))
        except Exception as e:
            logger.warning(f"my_alerts_get 價格：{type(e).__name__}")
    return jsonify({"alerts": al, "max": MAX_ALERTS, "max_levels": MAX_LEVELS})


@bp.route("/api/my/alerts", methods=["PUT", "POST"])
@login_required
def my_alerts_set():
    from stock_universe import build_full_universe
    j = json_body()
    code = str(j.get("code", "")).strip().upper()
    if not _CODE_RE.match(code):
        return jsonify({"error": "代號格式不正確"}), 400
    s = next((x for x in build_full_universe() if x.get("code") == code), None)
    if not s:
        return jsonify({"error": "查無此股票代號"}), 404
    # 2026-12-03 外行人首測 #25：原本接受「漲到 999999／跌到 1」。以現價為基準擋掉明顯打錯的價位
    # （離現價 3 倍以上），以及上漲提醒價低於下跌提醒價。
    def _f(v):
        try:
            x = float(v)
            return x if 0 < x < 1e6 else None
        except (TypeError, ValueError):
            return None
    _t, _s, _px = _f(j.get("target")), _f(j.get("stop")), _f(s.get("close"))
    more = j.get("more")
    if more is not None and not (isinstance(more, dict) and all(isinstance(v, list) and len(v) < MAX_LEVELS and all(_f(x) for x in v)
                                                                for v in (more.get("target", []), more.get("stop", [])))):
        return jsonify({"error": f"每個方向最多 {MAX_LEVELS} 個價位，而且都要大於 0"}), 400
    ups = [x for x in [_t, *map(_f, (more or {}).get("target", []))] if x is not None]
    downs = [x for x in [_s, *map(_f, (more or {}).get("stop", []))] if x is not None]
    if ups and downs and min(ups) <= max(downs):
        return jsonify({"error": "上漲提醒價要高於下跌提醒價"}), 400
    if _px and (any(x > _px * 3 for x in ups) or any(x < _px / 3 for x in downs)):
        return jsonify({"error": f"價格離最近價格（{_px:g}）太遠，請確認是否輸入錯誤"}), 400
    r = set_alert(request.member["sub"], code, s.get("name", ""), s.get("market", ""), j.get("target"), j.get("stop"), more)
    if r == "need_price":
        return jsonify({"error": "請至少填一個提醒價"}), 400
    if r == "full":
        return jsonify({"error": f"最多設定 {MAX_ALERTS} 檔提醒"}), 400
    import price_alerts
    return jsonify({"ok": True, "alerts": alerts_of(request.member["sub"]),
                    "notify": bool(price_alerts.hook("want", request.member["sub"], default=True))})      # 設定頁關掉到價通知時，前端要說清楚不會收到


@bp.route("/api/my/alerts", methods=["DELETE"])
@login_required
def my_alerts_remove():
    j = request.get_json(silent=True)                           # 代號放 body，不進存取紀錄
    j = j if isinstance(j, dict) else {}
    code = str(j.get("code") or request.args.get("code", "")).strip().upper()
    if not _CODE_RE.match(code):
        return jsonify({"error": "代號格式不正確"}), 400
    remove_alert(request.member["sub"], code)
    return jsonify({"ok": True})


@bp.route("/api/my/drawings", methods=["GET"])
@login_required
def my_drawings_get():
    """K 線畫線（12/26）：只回登入者自己的，沒有任何讀別人畫線的路徑。"""
    import drawings
    code = str(request.args.get("code", "")).strip().upper()
    if not _CODE_RE.match(code):
        return jsonify({"error": "代號格式不正確"}), 400
    try:
        ensure_tables()
        with _store()._conn() as conn:
            return jsonify(drawings.load(conn, request.member["sub"], code))
    except Exception as e:
        logger.warning(f"my_drawings_get: {type(e).__name__}")       # 不印內容
        return jsonify({"error": "畫線暫時無法讀取"}), 503


@bp.route("/api/my/drawings", methods=["PUT"])
@login_required
def my_drawings_put():
    import drawings
    j = request.get_json(silent=True)
    j = j if isinstance(j, dict) else {}
    code, rev = str(j.get("code") or "").strip().upper(), j.get("rev")
    if not _CODE_RE.match(code) or isinstance(rev, bool) or not isinstance(rev, int) or not 0 <= rev < 2 ** 31:
        return jsonify({"error": "格式不正確"}), 400
    try:
        items = drawings.clean(j.get("items"))
    except drawings.Bad as e:
        return jsonify({"error": str(e)}), 400
    try:
        ensure_tables()
        with _store()._conn() as conn:
            st, r = drawings.save(conn, request.member["sub"], code, rev, items, _now())
    except Exception as e:
        logger.warning(f"my_drawings_put: {type(e).__name__}")
        return jsonify({"error": "畫線沒有存成功，請稍後再試"}), 503
    if st == "full":
        return jsonify({"error": f"最多儲存 {drawings.MAX_CODES} 檔股票的畫線"}), 400
    if st == "conflict":
        return jsonify(dict(r, error="另一台裝置改過這檔的畫線", conflict=True)), 409
    return jsonify(dict(r, ok=True))


@bp.route("/api/my/layouts", methods=["GET"])
@login_required
def my_layouts_get():
    """圖表範本（12/26）：只回登入者自己的。"""
    import drawings
    try:
        ensure_tables()
        with _store()._conn() as conn:
            return jsonify(drawings.load(conn, request.member["sub"], drawings.LAYOUTS))
    except Exception as e:
        logger.warning(f"my_layouts_get: {type(e).__name__}")
        return jsonify({"error": "範本暫時無法讀取"}), 503


@bp.route("/api/my/layouts", methods=["PUT"])
@login_required
def my_layouts_put():
    import drawings
    j = request.get_json(silent=True)
    j = j if isinstance(j, dict) else {}
    rev = j.get("rev")
    if isinstance(rev, bool) or not isinstance(rev, int) or not 0 <= rev < 2 ** 31:
        return jsonify({"error": "格式不正確"}), 400
    try:
        items = drawings.clean_layouts(j.get("items"), lambda s: _sanitize_prefs({"kline": s}).get("kline"))
    except drawings.Bad as e:
        return jsonify({"error": str(e)}), 400
    try:
        ensure_tables()
        with _store()._conn() as conn:
            st, r = drawings.save(conn, request.member["sub"], drawings.LAYOUTS, rev, items, _now())
    except Exception as e:
        logger.warning(f"my_layouts_put: {type(e).__name__}")
        return jsonify({"error": "範本沒有存成功，請稍後再試"}), 503
    if st != "ok":
        return jsonify(dict(r or {}, error="另一台裝置改過範本", conflict=True)), 409
    return jsonify(dict(r, ok=True))


@bp.route("/api/my/records", methods=["GET"])
@login_required
def my_records_get():
    """個股筆記與持股成本（12/27）：只回登入者自己的。有填股數的附上報價（和自選股同一份、同樣的盤中權限）。"""
    import records
    try:
        ensure_tables()
        with _store()._conn() as conn:
            items = records.load_all(conn, request.member["sub"])
    except Exception as e:
        logger.warning(f"my_records_get: {type(e).__name__}")       # 不印內容
        return jsonify({"error": "紀錄暫時無法讀取"}), 503
    quotes, held, bad = {}, [r for r in items if r.get("q") or r.get("why")], False
    if held:
        try:
            quotes = {r["code"]: {k: r.get(k) for k in ("name", "price", "change", "quote_date", "live", "sector")} for r in build_rows(held)}
        except Exception as e:
            logger.warning(f"my_records_get quotes: {type(e).__name__}")
            bad = True
    out = {"items": items, "quotes": quotes, "quotes_failed": bad}
    if any(r.get("why") for r in items):
        import reasons
        try:
            out["since"] = reasons.since(items)
        except Exception as e:
            logger.warning(f"my_records_get since: {type(e).__name__}")
            out["since"], out["since_failed"] = {}, True
    return jsonify(out)


@bp.route("/api/my/export", methods=["GET"])
@login_required
def my_export():
    """下載自己輸入的資料（2026-12-28 站主核准，OWNER-1228-OK 第 15 項）：自選股、持股、筆記、到價提醒，一份 CSV。
    只有登入者自己填的欄位；不含行情、財報、法人等市場資料（會員仍不能匯出那些）。"""
    import records
    try:
        ensure_tables()
        with _store()._conn() as conn:
            rows = records.export_rows(conn, request.member["sub"])
    except Exception as e:
        logger.warning(f"my_export: {type(e).__name__}")            # 不印內容
        return jsonify({"error": "資料暫時無法讀取，請稍後再試"}), 503
    r = Response(records.to_csv(rows), content_type="text/csv; charset=utf-8")
    r.headers["Content-Disposition"] = f'attachment; filename="taiwan-signal-my-data-{_now()[:10]}.csv"'
    r.headers["Cache-Control"] = "private, no-store"
    return r


@bp.route("/api/my/records", methods=["PUT"])
@login_required
def my_records_put():
    import realtime
    import reasons
    import records
    j = request.get_json(silent=True)
    j = j if isinstance(j, dict) else {}
    code, rev = str(j.get("code") or "").strip().upper(), j.get("rev")
    if not _CODE_RE.match(code) or isinstance(rev, bool) or not isinstance(rev, int) or not 0 <= rev < 2 ** 31:
        return jsonify({"error": "格式不正確"}), 400
    today = realtime.now_tpe().strftime("%Y-%m-%d")

    def price():
        try:
            return reasons.last_close(code, today)
        except Exception as e:
            logger.warning(f"my_records_put price: {type(e).__name__}")
            return None, None                                          # 當時收盤讀不到就留空，之後顯示「—」
    try:
        rec = records.clean(j)
    except records.Bad as e:
        return jsonify({"error": str(e)}), 400
    try:
        ensure_tables()
        with _store()._conn() as conn:
            cur = records.load(conn, request.member["sub"], code)
        why = cur.get("why") or []
        if cur["rev"] == rev:                                          # 版本不同時不編輯，交給 save 回衝突
            why = [] if j.get("clear") is True else reasons.edit(why, j.get("why_add"), j.get("why_del"), today, price)
        with _store()._conn() as conn:
            st, r = records.save(conn, request.member["sub"], code, rev, dict(rec, **({"why": why} if why else {})), _now())
    except records.Bad as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        logger.warning(f"my_records_put: {type(e).__name__}")
        return jsonify({"error": "沒有存成功，請稍後再試"}), 503
    if st == "full":
        return jsonify({"error": f"最多儲存 {records.MAX_CODES} 檔股票的紀錄"}), 400
    if st == "conflict":
        return jsonify({"item": r, "error": "另一台裝置改過這檔的紀錄", "conflict": True}), 409
    return jsonify({"ok": True, "item": r})


@bp.route("/api/my/notifications", methods=["GET"])
@login_required
def my_notes_get():
    sub = request.member["sub"]
    return jsonify({"notes": notes_of(sub, limit=int(request.args.get("limit", 50)),
                                      unread_only=request.args.get("unread") == "1"),
                    "unread": unread_count(sub)})


@bp.route("/api/my/notifications/read", methods=["POST"])
@login_required
def my_notes_read():
    j = json_body()
    ids = j.get("ids")                      # 沒有 ids 欄位＝全部已讀（通知中心開啟時）；有的話必須是清單
    if "ids" in j and not isinstance(ids, list):
        return jsonify({"error": "格式不正確"}), 400
    n = mark_notes_read(request.member["sub"], ids)
    return jsonify({"ok": True, "marked": n, "unread": unread_count(request.member["sub"])})


import my_routes  # noqa: E402,F401  個人事件與通知的路由（掛在同一個 bp，必須在本模組定義完成後載入）
import my_notify  # noqa: E402
import price_alerts as _price_alerts  # noqa: E402
_price_alerts.HOOKS.update(my_notify.alert_hooks())       # 到價提醒：會員的開關、每日計數、手機推播
