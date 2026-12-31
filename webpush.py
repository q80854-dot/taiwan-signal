"""瀏覽器推播（2026-12-27）：RFC 8030／8291／8292，只用 cryptography，不加新套件。

- 金鑰只讀環境變數：WEBPUSH_VAPID_PRIVATE（必要；沒設就整個功能不出現）、WEBPUSH_VAPID_PUBLIC（選填，有填就必須和私鑰相符）、
  WEBPUSH_SUBJECT（選填，推播服務聯絡用的 mailto: 或 https: 網址；沒填就用本站網址）。日誌不印金鑰。
- 訂閱綁在「帳號＋裝置＋這一次登入」：登出、登出所有裝置、停權、刪帳號、同一台裝置換帳號登入後都不再送。每次送出前重新檢查。
- 預設內容只有「你有 N 則新通知」，不含股票；會員自己打開「顯示內容」才帶標題。內容一律端對端加密，推播服務看不到。
- 只送到已知瀏覽器推播服務的網址，逾時 5 秒、不跟隨轉址、背景送；404／410 代表訂閱已失效，自動刪除。
"""
import base64
import hashlib
import hmac
import json
import logging
import os
import secrets
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional
from urllib.parse import urlsplit

import requests
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, utils
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

logger = logging.getLogger(__name__)
MAX_DEVICES = 5
TIMEOUT = 5
TTL = 12 * 3600                          # 手機關機時推播服務最多保留多久
_HOSTS = ("fcm.googleapis.com", "updates.push.services.mozilla.com", "web.push.apple.com")
_SUFFIX = (".push.services.mozilla.com", ".push.apple.com", ".notify.windows.com")
_N = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551       # P-256 的階

DDL = """
    CREATE TABLE IF NOT EXISTS member_push (
        id TEXT PRIMARY KEY, sub TEXT, ep_hash TEXT UNIQUE, endpoint TEXT, p256dh TEXT, auth TEXT, label TEXT,
        dev TEXT, sess TEXT, ver INTEGER, gen TEXT, exp BIGINT, created_at TEXT, last_ok TEXT
    );
    CREATE INDEX IF NOT EXISTS idx_member_push_sub ON member_push(sub);
"""


def _members():
    import members
    return members


def _conn():
    from state_store import store
    return store._conn()


def b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def unb64(s: str) -> bytes:
    s = str(s or "").strip().replace("+", "-").replace("/", "_").rstrip("=")
    return base64.b64decode(s + "=" * (-len(s) % 4), altchars=b"-_", validate=True)


# ───────── 金鑰 ─────────
_KEY: Dict = {}


def _load_key(raw: str) -> ec.EllipticCurvePrivateKey:
    """32 位元組的 base64（一般 VAPID 私鑰、Render 的 Generate 都是這種）直接當私鑰；其他 32 字以上的亂數字串以 HKDF 換算。"""
    d = 0
    try:
        b = unb64(raw)
        d = int.from_bytes(b, "big") if len(b) == 32 else 0
    except ValueError:
        pass
    if not 0 < d < _N:
        if len(raw) < 32:
            raise ValueError("金鑰太短")
        d = int.from_bytes(HKDF(hashes.SHA256(), 48, b"taiwan-signal", b"webpush vapid key").derive(raw.encode()), "big") % (_N - 1) + 1
    return ec.derive_private_key(d, ec.SECP256R1())


def _raw_pub(k) -> bytes:
    return k.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)


def key() -> Optional[Dict]:
    """{priv, pub(base64url)}；沒設定、設定錯誤或公鑰與私鑰不符時回 None（功能不出現），原因記一次日誌，不含金鑰內容。"""
    env = (os.environ.get("WEBPUSH_VAPID_PRIVATE", "").strip(), os.environ.get("WEBPUSH_VAPID_PUBLIC", "").strip())
    if not env[0]:
        return None
    if _KEY.get("env") != env:
        val = None
        try:
            k = _load_key(env[0])
            pub = b64(_raw_pub(k.public_key()))
            if env[1] and not hmac.compare_digest(unb64(env[1]), unb64(pub)):
                logger.error("WEBPUSH_VAPID_PUBLIC 與 WEBPUSH_VAPID_PRIVATE 不是同一組，手機通知停用")
            else:
                val = {"priv": k, "pub": pub}
        except Exception as e:
            logger.error(f"WEBPUSH_VAPID_PRIVATE 或 WEBPUSH_VAPID_PUBLIC 格式不正確，手機通知停用：{type(e).__name__}")
        _KEY.update(env=env, val=val)
    return _KEY["val"]


def subject() -> str:
    s = os.environ.get("WEBPUSH_SUBJECT", "").strip()
    return s if s.startswith(("mailto:", "https://")) else (
        os.environ.get("PUBLIC_BASE_URL", "").strip() or os.environ.get("RENDER_EXTERNAL_URL", "").strip()).rstrip("/")


def enabled() -> bool:
    return bool(key()) and subject().startswith(("mailto:", "https://"))


# ───────── 加密與簽章 ─────────
def encrypt(data: bytes, p256dh: str, auth: str, _priv=None, _salt: bytes = b"") -> bytes:
    """RFC 8291（aes128gcm，單一紀錄）。_priv、_salt 只給測試對照 RFC 附錄的範例。"""
    ua = unb64(p256dh)
    ua_key = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), ua)
    priv, salt = _priv or ec.generate_private_key(ec.SECP256R1()), _salt or secrets.token_bytes(16)
    pub = _raw_pub(priv.public_key())
    ikm = HKDF(hashes.SHA256(), 32, unb64(auth), b"WebPush: info\0" + ua + pub).derive(priv.exchange(ec.ECDH(), ua_key))
    cek = HKDF(hashes.SHA256(), 16, salt, b"Content-Encoding: aes128gcm\0").derive(ikm)
    nonce = HKDF(hashes.SHA256(), 12, salt, b"Content-Encoding: nonce\0").derive(ikm)
    return salt + (4096).to_bytes(4, "big") + bytes([len(pub)]) + pub + AESGCM(cek).encrypt(nonce, data + b"\x02", None)


def vapid(endpoint: str, k: Dict, now: Optional[int] = None) -> str:
    u = urlsplit(endpoint)
    seg = lambda o: b64(json.dumps(o, separators=(",", ":")).encode())
    msg = seg({"typ": "JWT", "alg": "ES256"}) + "." + seg({"aud": f"https://{u.netloc}", "exp": (now or int(time.time())) + TTL, "sub": subject()})
    r, s = utils.decode_dss_signature(k["priv"].sign(msg.encode(), ec.ECDSA(hashes.SHA256())))
    return f"vapid t={msg}.{b64(r.to_bytes(32, 'big') + s.to_bytes(32, 'big'))}, k={k['pub']}"


def endpoint_ok(url: str) -> bool:
    """只收已知瀏覽器推播服務的 https 網址（這是伺服器會主動連出去的地方，不能讓人填內部位址）。"""
    try:
        u = urlsplit(str(url))
        h = (u.hostname or "").lower()
        return (u.scheme == "https" and u.port in (None, 443) and "@" not in u.netloc and 0 < len(url) <= 1024 and url.isascii()
                and not any(c in url for c in "\\ \t\r\n") and (h in _HOSTS or h.endswith(_SUFFIX)))
    except ValueError:
        return False


# ───────── 訂閱 ─────────
def _tag(s: str) -> str:
    return hmac.new(_members()._key(), ("push|" + (s or "")).encode(), hashlib.sha256).hexdigest()[:32] if s else ""


def _dev(req) -> str:
    from login_watch import DEV_COOKIE
    return _tag(req.cookies.get(DEV_COOKIE, ""))


def _sess(tok: str) -> str:
    return _members()._cookie_h(tok) if tok else ""


def subscribe(sub: str, req, endpoint: str, p256dh: str, auth: str) -> str:
    """回傳裝置編號。同一個瀏覽器只留一筆；之前屬於別的帳號就換成現在這個帳號。超過 5 台時去掉最久沒用的。"""
    m = _members()
    m.ensure_tables()
    if not endpoint_ok(endpoint):
        raise ValueError("這個瀏覽器的推播服務不在支援名單內")
    try:
        pk, au = unb64(p256dh), unb64(auth)
        ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), pk)
        ok = len(pk) == 65 and len(au) == 16
    except Exception:
        ok = False
    if not ok:
        raise ValueError("瀏覽器給的訂閱資料不完整")
    from login_watch import ua_kind
    tok = req.cookies.get(m.COOKIE, "")
    p = m.unsign(tok) or {}
    dev, eh, now = _dev(req), _tag(endpoint), m._now()
    nid = "pd" + secrets.token_hex(8)
    with _conn() as conn:
        conn.execute("DELETE FROM member_push WHERE ep_hash=?" + (" OR dev=?" if dev else ""), (eh, dev) if dev else (eh,))
        conn.execute("INSERT INTO member_push (id, sub, ep_hash, endpoint, p256dh, auth, label, dev, sess, ver, gen, exp, created_at, last_ok) "
                     "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,NULL)",
                     (nid, sub, eh, endpoint, b64(pk), b64(au), ua_kind(req.headers.get("User-Agent", ""))[:40], dev, _sess(tok),
                      int(p.get("v") or 0), str(p.get("g") or ""), int(p.get("exp") or 0), now))
        conn.execute("DELETE FROM member_push WHERE sub=? AND id NOT IN (SELECT id FROM member_push WHERE sub=? "
                     "ORDER BY COALESCE(last_ok, created_at) DESC, created_at DESC LIMIT ?)", (sub, sub, MAX_DEVICES))
    return nid


def devices(sub: str, req) -> List[Dict]:
    """自己的裝置；不回傳推播網址與金鑰。"""
    here = {x for x in (_dev(req), _sess(req.cookies.get(_members().COOKIE, ""))) if x}
    with _conn() as conn:
        rows = conn.execute("SELECT id, label, dev, sess, created_at, last_ok FROM member_push WHERE sub=? ORDER BY created_at DESC", (sub,)).fetchall()
    return [{"id": r["id"], "label": r["label"] or "未知裝置", "created_at": r["created_at"], "last_ok": r["last_ok"],
             "current": bool(here & {r["dev"], r["sess"]})} for r in rows]


def remove(sub: str, dev_id: str) -> int:
    with _conn() as conn:
        return int(conn.execute("DELETE FROM member_push WHERE sub=? AND id=?", (sub, str(dev_id))).rowcount or 0)


def _quiet(fn):
    """登入登出流程的掛接：失敗只記錯誤類型，不擋登入登出（送出前還會再檢查一次登入是否有效）。"""
    def w(*a, **k):
        try:
            return fn(*a, **k)
        except Exception as e:
            logger.warning(f"webpush {fn.__name__}: {type(e).__name__}")
    return w


@_quiet
def on_login(sub: str, req) -> None:
    """同一台裝置（裝置 cookie，或還留著的前一次登入）換成別的帳號登入：舊帳號在這台的訂閱立刻刪除。"""
    with _conn() as conn:
        for col, v in (("dev", _dev(req)), ("sess", _sess(req.cookies.get(_members().COOKIE, "")))):
            if v:
                conn.execute(f"DELETE FROM member_push WHERE {col}=? AND sub<>?", (v, sub))


@_quiet
def on_logout(req, everywhere: str = "") -> None:
    """登出：刪掉這次登入與這台裝置的訂閱；登出所有裝置：刪掉這個帳號全部的訂閱。"""
    m = _members()
    m.ensure_tables()
    with _conn() as conn:
        if everywhere:
            conn.execute("DELETE FROM member_push WHERE sub=?", (everywhere,))
        for col, v in (("dev", _dev(req)), ("sess", _sess(req.cookies.get(m.COOKIE, "")))):
            if v:
                conn.execute(f"DELETE FROM member_push WHERE {col}=?", (v,))


# ───────── 送出 ─────────
_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="webpush")
_WAIT = threading.BoundedSemaphore(200)      # 最多排隊 200 則，推播服務很慢時不無限累積


def _alive(r: Dict) -> bool:
    """這筆訂閱綁定的登入現在還有效嗎：沒過期、沒登出、版本與帳號世代相同、沒停權。"""
    m = _members()
    m._is_revoked("")                        # 確保作廢名單已由資料庫載入
    if int(r["exp"] or 0) <= time.time() or r["sess"] in m._REVOKED["h"]:
        return False
    mem = m.get_member(r["sub"])
    st = m.status_of(r["sub"]) if mem else {}
    return bool(mem) and not m.effective_disabled(st) and int(r["ver"] or 0) == int(st.get("sess_ver") or 0) and hmac.compare_digest(str(r["gen"] or ""), m._gen(mem))


def _drop(rid: str) -> None:
    with _conn() as conn:
        conn.execute("DELETE FROM member_push WHERE id=?", (rid,))


def _post(r: Dict, payload: Dict) -> str:
    """送一則；回傳 ok／gone／error。"""
    k = key()
    if not k or not endpoint_ok(r["endpoint"]):
        return "error"
    try:
        body = encrypt(json.dumps(payload, ensure_ascii=False).encode()[:3000], r["p256dh"], r["auth"])
        x = requests.post(r["endpoint"], data=body, timeout=TIMEOUT, allow_redirects=False, headers={
            "Authorization": vapid(r["endpoint"], k), "Content-Encoding": "aes128gcm", "Content-Type": "application/octet-stream",
            "TTL": str(TTL), "Urgency": "normal"})
        if x.status_code in (404, 410):
            _drop(r["id"])
            return "gone"
        if 200 <= x.status_code < 300:
            with _conn() as conn:
                conn.execute("UPDATE member_push SET last_ok=? WHERE id=?", (_members()._now(), r["id"]))
            return "ok"
        logger.warning(f"webpush: 推播服務回 HTTP {x.status_code}")
    except Exception as e:
        logger.warning(f"webpush: 送出失敗 {type(e).__name__}")       # 不印網址（含裝置識別）
    return "error"


def _send(r: Dict, payload: Dict) -> None:
    if not _WAIT.acquire(blocking=False):
        logger.warning("webpush: 排隊太多，這一則略過（站內通知仍在）")
        return

    def run():
        try:
            if _alive(r):                    # 排隊期間可能已經登出
                _post(r, payload)
        except Exception as e:
            logger.warning(f"webpush: {type(e).__name__}")
        finally:
            _WAIT.release()
    _pool.submit(run)


def in_quiet(p: Dict, hm: str) -> bool:
    a, b = p["quiet_from"], p["quiet_to"]
    if not p["quiet"] or a == b:
        return False
    return a <= hm < b if a < b else hm >= a or hm < b


def message(notes: List[Dict], detail: bool) -> Dict:
    n = len(notes)
    d = {"title": f"你有 {n} 則新通知", "body": ""}
    if detail and n:
        d["title"] = notes[0]["title"]
        d["body"] = notes[0]["body"][:160] if n == 1 else "、".join(x["title"] for x in notes[1:3]) + (f"，另有 {n - 3} 則" if n > 3 else "")
    return d


def flush(subs: Optional[List[str]] = None) -> int:
    """把還沒推播過的未讀通知合成一則送到自己的裝置；安靜時段先不送，時段過後再送。每則通知最多推一次。回傳處理的會員數。"""
    if not enabled() or subs == []:
        return 0
    import my_events
    import my_feed
    _members().ensure_tables()
    q = "SELECT * FROM member_push" + (f" WHERE sub IN ({','.join('?' * len(subs))})" if subs else "")
    by: Dict[str, List[Dict]] = {}
    with _conn() as conn:
        for r in conn.execute(q, tuple(subs or ())).fetchall():
            by.setdefault(r["sub"], []).append(dict(r))
    hm, done = my_events.now().strftime("%H:%M"), 0
    for sub, rows in by.items():
        try:
            p = my_feed.prefs_of(sub)
            if in_quiet(p, hm):
                continue
            live = []
            for r in rows:
                live.append(r) if _alive(r) else _drop(r["id"])
            if not live:
                continue
            since = max(min(r["created_at"] for r in live), (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat())
            with _conn() as conn:
                notes = [dict(x) for x in conn.execute(
                    "SELECT n.id, n.title, n.body FROM member_notes n LEFT JOIN member_note_meta x ON x.id=n.id AND x.sub=n.sub "
                    "WHERE n.sub=? AND n.read=0 AND n.at>=? AND COALESCE(x.pushed, 0)=0 ORDER BY n.at DESC", (sub, since)).fetchall()]
                mine = [x for x in notes if conn.execute(          # 先標記再送：兩條路徑同時跑也只會送一次
                    "INSERT INTO member_note_meta (id, sub, data, pushed) VALUES (?, ?, '{}', 1) "
                    "ON CONFLICT (id) DO UPDATE SET pushed=1 WHERE member_note_meta.pushed IS NULL OR member_note_meta.pushed=0", (x["id"], sub)).rowcount == 1]
            if not mine:
                continue
            for r in live:
                _send(r, message(mine, p["push_detail"]))
            done += 1
        except Exception as e:
            logger.warning(f"webpush flush: {type(e).__name__}")
    return done


def send_test(sub: str, req) -> str:
    """送一則測試到目前這台；同步等結果（最多 5 秒）讓會員知道有沒有成功。"""
    here = [d["id"] for d in devices(sub, req) if d["current"]]
    if not here:
        return "none"
    with _conn() as conn:
        r = conn.execute("SELECT * FROM member_push WHERE id=? AND sub=?", (here[0], sub)).fetchone()
    return _post(dict(r), {"title": "測試通知", "body": "這台裝置可以收到本站的通知"}) if r else "none"


SW_JS = """// 推播、點擊通知，以及連不上網站時的說明頁；不儲存任何行情或個人資料
self.addEventListener('install',()=>self.skipWaiting());
self.addEventListener('activate',e=>e.waitUntil(self.clients.claim()));
self.addEventListener('push',e=>{
  let d={};try{d=e.data.json();}catch(x){}
  e.waitUntil(self.registration.showNotification(String(d.title||'你有新通知'),{body:String(d.body||''),tag:'my-feed',renotify:true,
    icon:'/apple-touch-icon.png',badge:'/apple-touch-icon.png'}));
});
self.addEventListener('notificationclick',e=>{
  e.notification.close();
  e.waitUntil(self.clients.matchAll({type:'window',includeUncontrolled:true}).then(cs=>{
    for(const c of cs)if('focus' in c){c.postMessage({t:'open-events'});return c.focus();}
    return self.clients.openWindow('/#events');
  }));
});
"""

# 連不上網站（沒有網路、網站重新啟動）時的說明頁：只接手開啟首頁的那一次連線，頁面寫死在背景程式裡，不快取任何回應。
OFFLINE_HTML = """<!doctype html><html lang="zh-Hant"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>暫時連不上 Taiwan Signal</title>
<style>:root{color-scheme:light dark}body{margin:0;min-height:100vh;display:grid;place-items:center;background:#fff;color:#111;font:16px/1.7 system-ui,"PingFang TC","Microsoft JhengHei",sans-serif}
main{max-width:26em;padding:24px}h1{font-size:24px;margin:0 0 8px}p{margin:0 0 16px}button{font:inherit;min-height:44px;padding:0 20px;border:1px solid currentColor;border-radius:8px;background:none;color:inherit}
@media(prefers-color-scheme:dark){body{background:#0e1116;color:#eceff3}}</style>
<main><h1>暫時連不上網站</h1><p id="m" role="status">可能是網路中斷，或網站正在更新（通常 2 分鐘內完成）。恢復後會自動回到網站。</p><button id="b" type="button">現在再試一次</button></main>
<script>let n=0;const go=()=>location.reload(),t=()=>{const w=Math.min(5000*Math.pow(1.3,n++),30000);setTimeout(async()=>{try{const r=await fetch('/healthz',{cache:'no-store'});if(r.ok)return go();}catch(e){}t();},w+Math.random()*2000);};
document.getElementById('b').onclick=go;addEventListener('online',go);t();</script></html>"""

SW_OFFLINE = """
const OFF=%s;
const off=()=>new Response(OFF,{status:503,headers:{'Content-Type':'text/html; charset=utf-8','Cache-Control':'no-store',
  'Content-Security-Policy':"default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'"}});
self.addEventListener('activate',e=>{if(self.registration.navigationPreload)e.waitUntil(self.registration.navigationPreload.enable());});
self.addEventListener('fetch',e=>{
  const r=e.request;if(r.mode!=='navigate'||r.method!=='GET'||new URL(r.url).pathname!=='/')return;
  e.respondWith((async()=>{try{const x=await e.preloadResponse||await fetch(r);return x.status===502||x.status===504?off():x;}catch(x){return off();}})());
});
"""


def sw_js() -> str:
    """背景程式的內容。OFFLINE_PAGE=0 可以關掉說明頁：下一次更新後就不再接手任何連線。"""
    on = os.environ.get("OFFLINE_PAGE", "1").strip() != "0"
    return SW_JS + (SW_OFFLINE % json.dumps(OFFLINE_HTML, ensure_ascii=False) if on else "")
