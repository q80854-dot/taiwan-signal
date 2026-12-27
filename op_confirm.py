"""重大操作本人確認（2026-12-27 站主要求）：做完重大操作立刻通知站主「是不是你本人」，回「不是我」就凍結帳號、保全證據、寄證據包。

流程
1. 重大操作（掛了 stepup.required 的端點、綁定／重設驗證器）做完，或站主帳號登入要寄信時，記一筆待確認並產生專用連結。
2. 連結送到站主信箱（OWNER_EMAILS 的第一個，另可用 OWNER_SAFE_EMAIL 加一個備用信箱）與站主 Telegram。連結不放進網頁通知，
   網站被別人登入時看不到。
3. 打開連結只會看到說明；按下按鈕（POST）才算數，信箱的連結掃描不會誤觸。
4. 按「不是我」：先凍結（停用該站主帳號、所有登入與後台登入作廢、通行證作廢），再保全證據、查來源網路的公開登記資料、寄出證據包。

- 「不是我」7 天內都有效，先前有人按過「是我」也一樣（帳號被冒用時，信箱可能也被看到）。
- 凍結只能由能改 Render 設定的人解除：OWNER_UNFREEZE=<新字> 後重新登入。凍結當下已經存在的字不算數。
- 凍結不影響掃描、報告、通知與會員使用。
- 來源位址與完整瀏覽器字串加密保存，只留站主帳號自己的操作；沒有被回報的 30 天後清掉。會員的資料不經過這裡。
- 證據表只能新增（資料庫觸發器擋掉修改與刪除），每份附 SHA-256 與簽章。
- 追查只查公開登記資料（RDAP），不連線、不掃描對方的設備；只在站主按「不是我」之後才查。
任何一步失敗都照實寫進結果，不影響原本的操作。
"""
import base64
import csv
import hashlib
import hmac
import io
import ipaddress
import json
import logging
import os
import secrets
import threading
import time
import zipfile
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)
TPE = timezone(timedelta(hours=8))
LINK_TTL = 7 * 86400
SRC_KEEP = 30 * 86400
ROW_KEEP = 365 * 86400
MAIL_DAY_MAX = 80
MAX_TRIES = 17                # 間隔 5 分鐘 × 次數平方：第 17 次大約在一天後
RETRY_WAIT = 3
FREEZE_META = "owner_freeze:"
STATE_NAMES = {"open": "還沒回覆", "mine": "是本人", "notmine": "不是本人", "expired": "已過期"}
MAIL_NAMES = {"queued": "寄送中", "sent": "已寄出", "fail": "寄信失敗，會再試", "unset": "沒有設定寄件信箱", "cap": "今天寄信已達上限", "login": "隨登入通知信"}
_ready = {"ok": False, "ro": False}
_DDL = """
    CREATE TABLE IF NOT EXISTS op_confirm (
        id TEXT PRIMARY KEY, at BIGINT, kind TEXT, label TEXT, route TEXT, result TEXT, sub TEXT, dev_kind TEXT, dev TEXT, net TEXT,
        src_enc TEXT, state TEXT, answered_at BIGINT DEFAULT 0, answered_by TEXT, mail TEXT, tg TEXT, tries INTEGER DEFAULT 0,
        pack TEXT, pack_tries INTEGER DEFAULT 0, steps TEXT
    );
    CREATE TABLE IF NOT EXISTS op_evidence (id TEXT PRIMARY KEY, op_id TEXT, part TEXT, at TEXT, sha256 TEXT, mac TEXT, body TEXT);
"""
_RO_SQLITE = """
CREATE TRIGGER IF NOT EXISTS op_evidence_no_update BEFORE UPDATE ON op_evidence
    BEGIN SELECT RAISE(ABORT, 'op_evidence is append-only'); END;
CREATE TRIGGER IF NOT EXISTS op_evidence_no_delete BEFORE DELETE ON op_evidence
    BEGIN SELECT RAISE(ABORT, 'op_evidence is append-only'); END;
"""
_RO_PG = """
CREATE OR REPLACE FUNCTION op_evidence_append_only() RETURNS trigger AS $$
BEGIN RAISE EXCEPTION 'op_evidence is append-only'; END $$ LANGUAGE plpgsql;
DROP TRIGGER IF EXISTS op_evidence_no_change ON op_evidence;
CREATE TRIGGER op_evidence_no_change BEFORE UPDATE OR DELETE ON op_evidence
    FOR EACH ROW EXECUTE FUNCTION op_evidence_append_only();
DROP TRIGGER IF EXISTS op_evidence_no_truncate ON op_evidence;
CREATE TRIGGER op_evidence_no_truncate BEFORE TRUNCATE ON op_evidence
    FOR EACH STATEMENT EXECUTE FUNCTION op_evidence_append_only();
"""


# ───────── 小工具 ─────────

def _env(k: str) -> str:
    return (os.environ.get(k) or "").strip()


def _store():
    from state_store import store
    return store


def _conn():
    st = _store()
    if not _ready["ok"]:
        with st._conn() as c:
            c.executescript(_DDL)
        _ready["ok"] = True
    if not _ready["ro"]:
        from state_store import USE_PG
        try:
            with st._conn() as c:
                c.executescript(_RO_PG if USE_PG else _RO_SQLITE)
            _ready["ro"] = True
        except Exception as e:                    # 觸發器建不起來仍有簽章可驗；下次再試
            logger.error(f"op_evidence 只能新增的保護建立失敗：{type(e).__name__}")
    return st._conn()


def _key(label: str) -> bytes:
    import members
    return hmac.new(members._key(), ("op-confirm|" + label).encode(), hashlib.sha256).digest()


def _mac(label: str, *parts) -> str:
    return hmac.new(_key(label), json.dumps([str(p) for p in parts]).encode(), hashlib.sha256).hexdigest()


def _rows(cur) -> int:
    return int(getattr(cur, "rowcount", 0) or 0)


def _tpe(ts) -> str:
    return datetime.fromtimestamp(float(ts), TPE).strftime("%Y-%m-%d %H:%M:%S") if ts else "—"


def token(oid: str) -> str:
    """專用連結的代碼：編號＋簽章。資料庫只存編號，拿到資料庫內容的人也做不出連結。"""
    return f"{oid}.{_mac('link', oid)[:40]}"


def _oid(tok: str) -> str:
    oid, _, sig = str(tok or "").partition(".")
    return oid if oid and hmac.compare_digest(sig.encode(), _mac("link", oid)[:40].encode()) else ""


def _enc(d: Dict, oid: str) -> str:
    from trading_auth import _aesgcm
    if _aesgcm() is None:
        return ""
    n = secrets.token_bytes(12)
    return base64.b64encode(n + _aesgcm()(_key("src")).encrypt(n, json.dumps(d, ensure_ascii=False).encode(), oid.encode())).decode()


def _dec(blob: str, oid: str) -> Dict:
    from trading_auth import _aesgcm
    try:
        raw = base64.b64decode(blob or "")
        return json.loads(_aesgcm()(_key("src")).decrypt(raw[:12], raw[12:], oid.encode()))
    except Exception:
        return {}


def _base() -> str:
    """信裡的網址只用伺服器設定，不用請求帶來的主機名稱（本機開發才退回請求網址）。"""
    b = _env("PUBLIC_BASE_URL") or _env("RENDER_EXTERNAL_URL")
    if b:
        return b.rstrip("/")
    try:
        from flask import request
        return request.url_root.rstrip("/")
    except Exception:
        return ""


def _get(oid: str) -> Optional[Dict]:
    with _conn() as c:
        r = c.execute("SELECT * FROM op_confirm WHERE id=?", (oid,)).fetchone()
    return dict(r) if r else None


def _set(oid: str, **kv) -> None:
    cols = ", ".join(f"{k}=?" for k in kv)               # 欄位名稱只來自本模組的呼叫
    with _conn() as c:
        c.execute(f"UPDATE op_confirm SET {cols} WHERE id=?", (*kv.values(), oid))  # nosec B608


def _audit(action: str, result: str = "ok") -> None:
    import owner_audit
    owner_audit.write(action, "/op", result)


def _bg(fn, *a) -> None:
    def run():
        try:
            fn(*a)
        except Exception as e:
            logger.error(f"op_confirm {fn.__name__}: {type(e).__name__}")
    threading.Thread(target=run, daemon=True, name="op-confirm").start()


# ───────── 記一筆 ─────────

def _source() -> Dict:
    """這次請求的來源。裝置與網段代碼和登入偵測同一套，兩邊才對得起來。"""
    from flask import request
    import login_watch as lw
    ip, ua = lw._ip(), request.headers.get("User-Agent", "")
    tok, net = (request.cookies.get(lw.DEV_COOKIE) or "").strip(), lw.net_of(ip)
    return {"ip": ip, "ua": ua[:200], "dev_kind": lw.ua_kind(ua), "net": lw._h("net:" + net) if net else "",
            "dev": lw._h("dev:" + tok) if lw._DEV_RE.match(tok) else ""}


def create(label: str, kind: str = "op", result: str = "ok", sub: str = "", dev: str = "") -> str:
    """記一筆待確認，回傳編號；不是站主帳號或寫不進去回空字串。要在請求裡呼叫。"""
    from flask import request
    import members
    if not sub:
        m = members.current_member()
        if not m or not members.is_owner(m):
            return ""
        sub = str(m["sub"])
    s, oid = _source(), secrets.token_urlsafe(12)
    with _conn() as c:
        c.execute("INSERT INTO op_confirm (id, at, kind, label, route, result, sub, dev_kind, dev, net, src_enc, state, mail, tg) "
                  "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'open', 'queued', '')",
                  (oid, int(time.time()), kind, str(label)[:60], (request.url_rule.rule if request.url_rule else "")[:80], result,
                   sub, s["dev_kind"], dev or s["dev"], s["net"], _enc({"ip": s["ip"], "ua": s["ua"]}, oid)))
    return oid


def after(label, resp=None, kind: str = "op") -> str:
    """重大操作做完後呼叫：成功或伺服器出錯（可能做到一半）都通知；被拒絕、參數不對＝沒有做，不通知。不拋例外。"""
    try:
        code = resp[1] if isinstance(resp, tuple) and len(resp) > 1 and isinstance(resp[1], int) else getattr(resp, "status_code", 200)
        if 300 <= int(code) < 500:
            return ""
        oid = create(label() if callable(label) else label, kind, "ok" if int(code) < 300 else "unclear")
        if oid:
            _bg(deliver, oid, _base())
        return oid
    except Exception as e:
        logger.error(f"op_confirm after: {type(e).__name__}")
        return ""


def confirmed_test() -> str:
    return after("測試（不是真的操作）", None, "test")


def confirmed(label: str, resp):
    """端點直接用：通知後把原本的回應交回去。"""
    after(label, resp)
    return resp


def login_link(channel: str, sub: str, dev: str) -> str:
    """站主帳號的登入通知信附上同一種連結；做不出來回空字串（信照寄）。"""
    try:
        oid = create("登入後台" if channel == "admin" else "用 Google 登入網站", "login", "ok", sub, dev)
        if oid:
            _set(oid, mail="login")                      # 連結放進登入通知信，寄送結果記在 login_watch
        return f"{_base()}/op/{token(oid)}" if oid else ""
    except Exception as e:
        logger.warning(f"op_confirm login_link: {type(e).__name__}")
        return ""


# ───────── 通知 ─────────

def recipients() -> List[str]:
    import login_watch
    out = []
    for a in (login_watch._owner_email(), _env("OWNER_SAFE_EMAIL")):
        if "@" in a and a.lower() not in [x.lower() for x in out]:
            out.append(a)
    return out


def _mail(subject: str, body: str, files=None) -> str:
    """寄給站主所有收件信箱，沒寄成的那幾個馬上再試兩次；任何一個寄成功就算 sent。"""
    import login_watch
    todo = to = recipients()
    if not (login_watch.mail_ready() and to):
        return "unset"
    for i in range(3):
        todo = [a for a in todo if not login_watch.send_mail(a, subject, body, files)]
        if not todo:
            break
        if i < 2:
            time.sleep(RETRY_WAIT)
    return "sent" if len(todo) < len(to) else "fail"


def _tg_ready() -> bool:
    import telegram_bot as tb
    return bool(tb.TELEGRAM_CHAT_ID and tb.TELEGRAM_BOT_TOKEN)


def _telegram(text: str, doc=None) -> bool:
    """只送站主本人的 Telegram，不寫網頁通知中心（連結不能出現在網站上）。"""
    import html
    import telegram_bot as tb
    if not _tg_ready():
        return False
    if doc:
        return bool(tb.send_document(str(tb.TELEGRAM_CHAT_ID), doc[1], doc[0], text))
    return bool(tb.send_message(str(tb.TELEGRAM_CHAT_ID), html.escape(text, quote=False)))


def _mails_today(now: float) -> int:
    with _conn() as c:
        r = c.execute("SELECT COUNT(*) AS n FROM op_confirm WHERE mail='sent' AND kind <> 'login' AND at >= ?", (int(now) - 86400,)).fetchone()
    return int(dict(r)["n"])


def deliver(oid: str, base: str = "") -> None:
    r = _get(oid)
    if not r or r["state"] != "open":
        return
    test, link = r["kind"] == "test", f"{base or _base()}/op/{token(oid)}"
    unclear = "（伺服器回報出錯，可能只做到一半）" if r["result"] == "unclear" else ""
    head = "這是測試信，用來確認你收得到。按「不是我」會走一次演練，不會凍結帳號。\n\n" if test else ""
    body = (f"{head}你的站主帳號剛剛做了一個重大操作：\n\n操作：{r['label']}{unclear}\n時間：{_tpe(r['at'])}（台北時間）\n裝置：{r['dev_kind']}\n\n"
            f"是你本人嗎？請打開這個連結回覆：\n{link}\n\n"
            "按「不是我」，系統會立刻凍結站主帳號、登出所有裝置、保存證據，並把證據寄給你。\n"
            "連結 7 天內有效，請不要轉寄。這封信不會要求你提供密碼或驗證碼。")
    mail = r["mail"] if r["mail"] == "sent" else "cap" if _mails_today(time.time()) >= MAIL_DAY_MAX else _mail(f"【Taiwan Signal】是你本人嗎？{r['label']}", body)
    kv = {"mail": mail, "tries": int(r["tries"] or 0) + 1}
    if r["tg"] != "sent":                    # 兩個管道各自補送：信箱被別人看到時，Telegram 是唯一可靠的通知
        try:
            kv["tg"] = "none" if not _tg_ready() else "sent" if _telegram(f"🔐 是你本人嗎？{r['label']}{unclear}\n{_tpe(r['at'])}，{r['dev_kind']}\n回覆：{link}") else "fail"
        except Exception as e:
            logger.warning(f"op_confirm telegram: {type(e).__name__}")
            kv["tg"] = "fail"
    _set(oid, **kv)


# ───────── 回覆 ─────────

def view(tok: str) -> Optional[Dict]:
    """給確認頁用：連結不對回 None。"""
    oid = _oid(tok)
    r = _get(oid) if oid else None
    if not r:
        return None
    st = r["state"]
    if st != "notmine" and time.time() - int(r["at"]) > LINK_TTL:
        st = "expired"
    return {"state": st, "label": r["label"], "at": _tpe(r["at"]), "dev_kind": r["dev_kind"], "kind": r["kind"], "unclear": r["result"] == "unclear",
            "answered_at": _tpe(r["answered_at"]), "freeze": json.loads(r["steps"] or "[]")}


def answer(tok: str, mine: bool) -> Optional[Dict]:
    """回覆。「不是我」：先凍結，再在背景保全證據與寄出。"""
    v = view(tok)
    if not v or v["state"] in ("expired", "notmine") or (mine and v["state"] == "mine"):
        return v
    oid, by = _oid(tok), _source()
    who = _enc({"ip": by["ip"], "ua": by["ua"], "dev": by["dev"], "net": by["net"]}, oid)
    steps = []
    if not mine:                             # 先凍結再記回覆：中途斷掉時連結還有效，再按一次就好（重複凍結沒有副作用）
        r = _get(oid)
        steps = [["演練：沒有凍結帳號", True]] if r["kind"] == "test" else freeze(r["sub"], oid)
    with _conn() as c:                       # 同時按兩次只有一次生效；已經是「不是我」就不能改回「是我」
        n = _rows(c.execute("UPDATE op_confirm SET state=?, answered_at=?, answered_by=?, steps=?, pack=? WHERE id=? AND state"
                            + ("='open'" if mine else " IN ('open', 'mine')"),
                            ("mine" if mine else "notmine", int(time.time()), who, json.dumps(steps, ensure_ascii=False), "" if mine else "queued", oid)))
    if n and mine:
        _audit("op_mine")
    elif n:
        _audit("op_not_mine", "drill" if v["kind"] == "test" else "ok")
        _bg(make_pack, oid)
    return view(tok)


# ───────── 凍結與解除 ─────────

def freeze(sub: str, oid: str) -> List:
    """凍結站主帳號。每一步各自執行、各自回報，前一步失敗不影響下一步。"""
    import admin_auth
    import members

    def account():                           # 停用與「可以怎麼解除」的標記同一筆交易：不會停用了卻沒有解除的路
        members.ensure_tables()
        old = frozen(sub) or {}              # 已經凍結著：沿用當時的字，站主剛設好的新字才不會被當成舊的
        v = {"at": int(time.time()), "op": oid, "sub": sub, "word": old.get("word") or _mac("word", _env("OWNER_UNFREEZE"))}
        with members._store()._conn() as c:
            c.execute("INSERT INTO meta(key,value,updated_at) VALUES(?,?,?) "
                      "ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value, updated_at=EXCLUDED.updated_at",
                      (FREEZE_META + sub, json.dumps(v), datetime.now(timezone.utc).isoformat()))
            c.execute("INSERT INTO member_status (sub, disabled, sess_ver, login_count) VALUES (?, 1, 1, 0) "
                      "ON CONFLICT (sub) DO UPDATE SET disabled=1, sess_ver=member_status.sess_ver+1", (sub,))
        members.invalidate_member(sub)
        return True

    def passes():
        import stepup
        with stepup._conn() as c:
            c.execute("DELETE FROM stepup_pass WHERE sub=?", (sub,))
        return True
    out = []
    for name, fn in (("停用站主帳號，登出所有裝置", account), ("登出所有後台登入", admin_auth.revoke_all),
                     ("作廢重大操作的通行證", passes)):
        try:
            ok = bool(fn())
        except Exception as e:
            logger.error(f"op_confirm freeze {fn.__name__}: {type(e).__name__}")
            ok = False
        out.append([name, ok])
    _audit("account_freeze", "ok" if all(x[1] for x in out) else "partial")
    return out


def frozen(sub: str) -> Optional[Dict]:
    st, v = _store().read_meta(FREEZE_META + str(sub))
    return v if st == "ok" and isinstance(v, dict) else None


def try_unfreeze(sub: str) -> str:
    """站主用 Google 重新登入時呼叫。回傳 ""（沒有凍結）、"frozen"（還凍結著）、"done"（這次解除了）。"""
    v = frozen(sub)
    if not v:
        return ""
    word = _env("OWNER_UNFREEZE")
    if len(word) < 6 or hmac.compare_digest(str(v.get("word") or ""), _mac("word", word)):
        return "frozen"
    import members
    with members._store()._conn() as c:
        c.execute("UPDATE member_status SET disabled=0 WHERE sub=?", (sub,))
        c.execute("DELETE FROM meta WHERE key=?", (FREEZE_META + sub,))
    members.invalidate_member(sub)
    _audit("account_unfreeze")
    _bg(_telegram, "🔓 站主帳號已依 Render 的 OWNER_UNFREEZE 解除凍結。請刪掉 OWNER_UNFREEZE。不是你本人的話，請立刻更換 Render 密碼。")
    return "done"


# ───────── 證據 ─────────

def _save_part(oid: str, part: str, body: Dict) -> None:
    txt = json.dumps(body, ensure_ascii=False, indent=1, default=str)
    sha, at = hashlib.sha256(txt.encode()).hexdigest(), _tpe(time.time())
    with _conn() as c:
        c.execute("INSERT INTO op_evidence (id, op_id, part, at, sha256, mac, body) VALUES (?, ?, ?, ?, ?, ?, ?)",
                  (secrets.token_urlsafe(12), oid, part, at, sha, _mac("evidence", oid, part, at, sha), txt))


def _parts(oid: str) -> Dict[str, Dict]:
    with _conn() as c:
        return {r["part"]: dict(r) for r in c.execute("SELECT * FROM op_evidence WHERE op_id=? ORDER BY at DESC", (oid,)).fetchall()}


def snapshot(oid: str) -> Dict:
    """站主帳號自己的紀錄；不含任何會員資料。讀不到的項目照實寫「讀取失敗」。"""
    r = _get(oid)
    sub, since = r["sub"], int(time.time()) - 30 * 86400

    def ops():
        with _conn() as c:
            rows = [dict(x) for x in c.execute("SELECT * FROM op_confirm WHERE sub=? AND at >= ? ORDER BY at", (sub, since)).fetchall()]
        return [{"編號": x["id"], "時間": _tpe(x["at"]), "類型": x["kind"], "操作": x["label"], "路由": x["route"], "結果": x["result"], "裝置": x["dev_kind"],
                 "裝置代碼": x["dev"], "網段代碼": x["net"], **{k: v for k, v in _dec(x["src_enc"], x["id"]).items() if k in ("ip", "ua")},
                 "回覆": STATE_NAMES.get(x["state"], x["state"]), "回覆時間": _tpe(x["answered_at"]), "回覆來源": _dec(x["answered_by"], x["id"])} for x in rows]

    def logins():
        import login_watch as lw
        return [dict(e, at=_tpe(e.get("at"))) for e in _store().get_meta(lw._META_EVENTS, None) or [] if isinstance(e, dict)]

    def google():
        with _store()._conn() as c:
            return [dict(x) for x in c.execute("SELECT at, ok, reason, ip_hash, ua FROM login_events WHERE sub=? ORDER BY at DESC LIMIT 200", (sub,)).fetchall()]

    def audit():
        import owner_audit
        with _store()._conn() as c:
            rows = [dict(x) for x in c.execute("SELECT * FROM owner_audit ORDER BY n DESC LIMIT 500").fetchall()]
        return {"整條驗證": owner_audit.verify(), "最近 500 筆": rows}

    def actions():
        import security_center
        return _store().get_meta(security_center._META_LOG, None) or []

    def fails():
        import admin_auth
        return admin_auth.fail_summary()
    out = {"說明": "只含站主帳號自己的紀錄；時間都是台北時間", "產生時間": _tpe(time.time()), "被回報的操作": oid, "凍結結果": json.loads(r["steps"] or "[]"),
           "程式版本": _env("RENDER_GIT_COMMIT") or "—"}
    for name, fn in (("重大操作與登入（30 天）", ops), ("登入偵測", logins), ("Google 登入紀錄", google), ("站主操作紀錄", audit),
                     ("資安處置紀錄", actions), ("後台密碼失敗", fails)):
        for i in range(3):                   # 證據只存一次，讀不到先多試兩次
            try:
                out[name] = fn()
                break
            except Exception as e:
                out[name] = f"讀取失敗（{type(e).__name__}）"
                time.sleep(RETRY_WAIT)
    return out


_RDAP_HOSTS = frozenset({"rdap.arin.net", "rdap.db.ripe.net", "rdap.apnic.net", "rdap.lacnic.net", "rdap.afrinic.net"})


def rdap(ip: str) -> Dict:
    """查 IP 的公開登記資料。只連五大網路登記機構，轉址也只在名單內；只送出 IP。"""
    import requests
    from urllib.parse import urljoin, urlparse
    try:
        a = ipaddress.ip_address(str(ip).strip())
    except ValueError:
        return {"結果": "沒有可查的 IP"}
    if not a.is_global:
        return {"結果": "內部或保留位址，沒有公開登記資料"}
    url = f"https://rdap.arin.net/registry/ip/{a}"
    try:
        for _ in range(4):
            u = urlparse(url)
            if u.scheme != "https" or u.hostname not in _RDAP_HOSTS:
                return {"結果": "登記機構轉到名單外的網站，沒有跟過去"}
            r = requests.get(url, timeout=8, allow_redirects=False, headers={"Accept": "application/rdap+json"})
            if r.status_code not in (301, 302, 303, 307, 308):
                break
            url = urljoin(url, r.headers.get("Location", ""))
        if r.status_code != 200:
            return {"結果": f"登記機構回應 {r.status_code}，沒有查到"}
        d = r.json()
    except Exception as e:
        return {"結果": f"查詢失敗（{type(e).__name__}）"}
    orgs, abuse = [], []

    def walk(es, depth=0):
        for e in es if isinstance(es, list) and depth < 4 else []:
            if not isinstance(e, dict):
                continue
            card = e.get("vcardArray")
            for it in card[1] if isinstance(card, list) and len(card) > 1 and isinstance(card[1], list) else []:
                if isinstance(it, list) and len(it) > 3 and isinstance(it[3], str):
                    if it[0] == "fn" and "registrant" in (e.get("roles") or []):
                        orgs.append(it[3][:120])
                    if it[0] == "email" and "abuse" in (e.get("roles") or []):
                        abuse.append(it[3][:120])
            walk(e.get("entities"), depth + 1)
    walk(d.get("entities"))
    return {"結果": "查到", "網段": f"{d.get('startAddress', '—')} - {d.get('endAddress', '—')}", "網路名稱": str(d.get("name") or "—")[:120],
            "國家或地區": str(d.get("country") or "—")[:20], "登記單位": sorted(set(orgs)) or ["—"], "濫用回報信箱": sorted(set(abuse)) or ["—"], "資料來源": url}


def trace(oid: str) -> Dict:
    r = _get(oid)
    src = _dec(r["src_enc"], oid)
    with _conn() as c:
        rows = [dict(x) for x in c.execute("SELECT id, at, label, dev, net FROM op_confirm WHERE sub=? AND id <> ? ORDER BY at", (r["sub"], oid)).fetchall()]
    try:
        import login_watch as lw
        ev = [e for e in _store().get_meta(lw._META_EVENTS, None) or [] if isinstance(e, dict)]
    except Exception:
        ev = []

    def seen(k):                             # 登入在兩份紀錄都有：差 5 秒內算同一次，也不算這一次
        t = sorted([int(x["at"]) for x in rows if r[k] and x[k] == r[k]] + [int(e.get("at") or 0) for e in ev if r[k] and e.get(k) == r[k]])
        t = [x for i, x in enumerate(t) if abs(x - int(r["at"])) > 5 and (not i or x - t[i - 1] > 5)]
        return {"紀錄中出現次數（不含這一次）": len(t), "最早": _tpe(t[0]) if t else "—", "最近": _tpe(t[-1]) if t else "—"}
    reg = {"結果": "演練，沒有查詢"} if r["kind"] == "test" else rdap(src.get("ip") or "")
    if reg["結果"].startswith("查詢失敗"):
        time.sleep(RETRY_WAIT)
        reg = rdap(src.get("ip") or "")
    return {"查詢時間": _tpe(time.time()), "來源 IP": src.get("ip") or "沒有留下或解不開", "瀏覽器字串": src.get("ua") or "—", "裝置": r["dev_kind"],
            "同一個裝置": seen("dev"), "同一個網段": seen("net"),
            "公開登記資料": reg,
            "限制": "登記資料只能看出是哪家網路業者、哪個國家，看不出是誰。對方若用 VPN、代理或公共網路，查到的是那個服務。"
                  "IP 背後的使用者姓名，只有警方或檢調依法向業者調閱才拿得到；本系統不會連線或入侵對方的設備。"}


def _guide(r: Dict, t: Dict) -> str:
    reg, test = t.get("公開登記資料") or {}, r["kind"] == "test"
    steps = "\n".join(f"- {n}：{'完成' if ok else '失敗，請照下面第 1 步手動處理'}" for n, ok in json.loads(r["steps"] or "[]"))
    return (("【演練】這是你自己按的測試，帳號沒有凍結。\n\n" if test else "") +
            f"被回報的操作：{r['label']}\n時間：{_tpe(r['at'])}（台北時間）\n裝置：{r['dev_kind']}\n\n已經做的處理：\n{steps}\n\n"
            f"來源追查：\n- IP：{t.get('來源 IP')}\n- 網路業者：{'、'.join(reg.get('登記單位') or ['—'])}（{reg.get('網路名稱', '—')}）\n- 國家或地區：{reg.get('國家或地區', '—')}\n"
            f"- 濫用回報信箱：{'、'.join(reg.get('濫用回報信箱') or ['—'])}\n- 查詢結果：{reg.get('結果', '—')}\n"
            f"- 同一個裝置之前出現過 {(t.get('同一個裝置') or {}).get('紀錄中出現次數（不含這一次）', '—')} 次，"
            f"同一個網段 {(t.get('同一個網段') or {}).get('紀錄中出現次數（不含這一次）', '—')} 次\n- {t.get('限制', '')}\n\n"
            "接下來請你做（照順序）：\n1. 到 https://myaccount.google.com/security 登出所有裝置、更換 Google 密碼、檢查兩步驟驗證。\n"
            "2. 登入 Render，更換 Render 密碼，並把 ADMIN_PASSWORD 換成新的。\n3. 確認安全後，在 Render 新增 OWNER_UNFREEZE，填一個新的字（6 個字以上，"
            "不能和凍結前一樣），存檔後重新用 Google 登入，帳號就解除凍結；成功後刪掉 OWNER_UNFREEZE。\n"
            "4. 要報案的話，把整個壓縮檔原封不動交給警察局（可指定刑事警察局科技犯罪偵查單位），不要改檔案內容。\n\n"
            "掃描、報告、通知和會員使用都不受凍結影響。")


def pack(oid: str):
    """用已保存的證據組出壓縮檔：(檔名, 內容, 說明文字)。"""
    r, parts = _get(oid), _parts(oid)
    snap = json.loads(parts["snapshot"]["body"]) if "snapshot" in parts else {}
    t = json.loads(parts["trace"]["body"]) if "trace" in parts else {}
    guide, buf = _guide(r, t), io.StringIO()
    w = csv.writer(buf)
    w.writerow(["時間（台北）", "來源", "內容", "裝置", "裝置代碼", "網段代碼", "IP", "回覆"])

    def cell(v):                             # 試算表會把 = + - @ 開頭當公式
        s = str(v if v is not None else "")
        return "'" + s if s[:1] in "=+-@\t\r" else s
    ops, ev = snap.get("重大操作與登入（30 天）"), snap.get("登入偵測")
    lines = [(x["時間"], "重大操作與登入", x["操作"], x["裝置"], x["裝置代碼"], x["網段代碼"], x.get("ip", ""), x["回覆"]) for x in (ops if isinstance(ops, list) else [])]
    lines += [(x.get("at"), "登入偵測", f"{x.get('via')} {x.get('level')}", x.get("kind"), x.get("dev"), x.get("net"), "", "") for x in (ev if isinstance(ev, list) else [])]
    au = snap.get("站主操作紀錄")
    lines += [(x["at"], "站主操作紀錄", f"{x['action']} {x['result']}", "", "", "", "", "") for x in (au.get("最近 500 筆") or [] if isinstance(au, dict) else [])]
    w.writerows([[cell(v) for v in x] for x in sorted(lines, key=lambda x: str(x[0]))])
    files = {"1-說明與下一步.txt": guide.encode("utf-8-sig"), "2-時間軸.csv": buf.getvalue().encode("utf-8-sig")}
    for i, (k, name) in enumerate((("snapshot", "原始證據"), ("trace", "來源追查")), 3):
        if k in parts:
            files[f"{i}-{name}.json"] = parts[k]["body"].encode()
    files["5-檔案雜湊值.txt"] = ("SHA-256（檔案有沒有被改過，用這個比對）\n" + "\n".join(f"{hashlib.sha256(b).hexdigest()}  {n}" for n, b in files.items())
                            + "\n\n伺服器簽章（資料庫另存一份，只能新增不能改）\n"
                            + "\n".join(f"{p['part']}  {p['at']}  {p['sha256']}  {p['mac']}" for p in parts.values())).encode("utf-8-sig")
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for n, b in files.items():
            z.writestr(n, b)
    return f"taiwan-signal-evidence-{datetime.fromtimestamp(int(r['at']), TPE):%Y%m%d-%H%M}.zip", out.getvalue(), guide


_PACK_LOCK = threading.Lock()


def make_pack(oid: str) -> None:
    """先存證據，再查來源，最後寄出。中途重啟的話，排程會從還沒做完的地方接著做。"""
    with _PACK_LOCK:
        r = _get(oid)
        if not r or r["state"] != "notmine" or r["pack"] == "sent":
            return
        _set(oid, pack_tries=int(r["pack_tries"] or 0) + 1)
        have = _parts(oid)
        if "snapshot" not in have:
            _save_part(oid, "snapshot", snapshot(oid))
        if "trace" not in have:
            _save_part(oid, "trace", trace(oid))
        name, data, guide = pack(oid)
        title = ("【演練】" if r["kind"] == "test" else "【緊急】") + "Taiwan Signal 證據包：" + r["label"]
        done = set(str(r["pack"] or "").split("+"))        # 送到過的管道不重送
        mail = "sent" if "mail" in done else _mail(title, guide, [(name, data)])
        try:
            tg = "tg" in done or _telegram(f"🚨 {title}\n說明、時間軸與下一步都在壓縮檔裡。", (name, data))
        except Exception as e:
            logger.warning(f"op_confirm pack telegram: {type(e).__name__}")
            tg = False
        got = [k for k, ok in (("mail", mail == "sent"), ("tg", tg)) if ok]
        whole = got and (mail in ("sent", "unset")) and (tg or not _tg_ready())
        _set(oid, pack="sent" if whole else "+".join(got) or "fail")


def sweep(now: Optional[float] = None) -> None:
    """每 5 分鐘：補寄失敗的確認信、接著做沒做完的證據包、清掉到期的來源資料。"""
    now = time.time() if now is None else now
    with _conn() as c:
        a = [dict(x)["id"] for x in c.execute("SELECT id FROM op_confirm WHERE state='open' AND kind <> 'login' AND (mail IN ('queued', 'fail') OR tg='fail') AND tries < ? "
                                             "AND at > ? AND at + 300 + 300 * tries * tries < ?", (MAX_TRIES, int(now) - 86400, int(now))).fetchall()]
        b = [dict(x)["id"] for x in c.execute("SELECT id FROM op_confirm WHERE state='notmine' AND COALESCE(pack, '') <> 'sent' AND pack_tries < ? "
                                             "AND answered_at + 300 + 300 * pack_tries * pack_tries < ?", (MAX_TRIES, int(now))).fetchall()]
        c.execute("UPDATE op_confirm SET src_enc='', answered_by='' WHERE state <> 'notmine' AND src_enc <> '' AND at < ?", (int(now) - SRC_KEEP,))
        c.execute("DELETE FROM op_confirm WHERE state <> 'notmine' AND at < ?", (int(now) - ROW_KEEP,))
    for fn, ids in ((deliver, a), (make_pack, b)):
        for oid in ids:
            try:
                fn(oid)
            except Exception as e:
                logger.error(f"op_confirm sweep {fn.__name__}: {type(e).__name__}")


def panel() -> Dict:
    """資安面板用：最近 10 筆與寄送狀況，不含 IP、不含連結。"""
    import login_watch
    with _conn() as c:
        rows = [dict(x) for x in c.execute("SELECT * FROM op_confirm WHERE kind <> 'login' OR state='notmine' ORDER BY at DESC LIMIT 10").fetchall()]
    return {"mail_ready": bool(login_watch.mail_ready() and recipients()), "safe_mail": "@" in _env("OWNER_SAFE_EMAIL"),
            "rows": [{"at": x["at"], "label": x["label"], "dev_kind": x["dev_kind"], "state": x["state"], "state_name": STATE_NAMES.get(x["state"], x["state"]),
                      "mail": MAIL_NAMES.get(x["mail"], "—"), "tg": x["tg"] == "sent", "test": x["kind"] == "test"} for x in rows]}
