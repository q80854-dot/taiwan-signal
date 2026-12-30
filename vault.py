"""會員資料欄位加密（2026-12-31 站主要求）：資料庫就算整份外流，也看不出是誰、寫了什麼。

- 加密：信箱、姓名、持有與筆記、意見回饋內容。帳號對不回人，其餘欄位（自選股代號）就只剩編號。
- 標準做法：AES-256-GCM，每筆不同亂數；每個欄位用各自的子金鑰，並綁住帳號，搬到別的欄位或帳號就解不開。
- 開關：Render 的 DATA_KEY（32 字元以上）＋ DATA_ENC=1。只留 DATA_KEY、拿掉 DATA_ENC＝逐步解回原樣（退路）。
- 換金鑰：舊的搬到 DATA_KEY_OLD，新的放 DATA_KEY，背景會把舊資料換成新金鑰。
- 金鑰不見：信箱和姓名下次登入會重新寫入，不影響登入；持有與筆記要把金鑰放回來才讀得到，不會被蓋掉或當成空白。
"""
import base64
import hashlib
import hmac
import logging
import os
import secrets
from typing import Dict, List, Tuple

logger = logging.getLogger(__name__)
TAG = "enc1:"
# (表, 主鍵, 綁定用的帳號欄, 要加密的欄位)
COLS = (("members", "sub", "sub", ("email", "name")), ("login_events", "id", "sub", ("email",)),
        ("feedback", "id", "sub", ("email", "name", "message")), ("member_records", None, "sub", ("data",)))
BATCH = 200


class Unreadable(Exception):
    """有加密內容但現在的金鑰解不開。不可當成空白。"""


def _env(k: str) -> str:
    return (os.environ.get(k) or "").strip()


def _keys() -> Dict[str, bytes]:
    """{金鑰代號: 金鑰}，有設定的都能拿來解開。加密只用 DATA_KEY（見 _main）。"""
    out = {}
    for n in ("DATA_KEY", "DATA_KEY_OLD"):
        v = _env(n)
        if len(v) >= 32:
            out[hmac.new(v.encode(), b"taiwan-signal-data|id", hashlib.sha256).hexdigest()[:8]] = v.encode()
    return out


def _main() -> str:
    """目前用來加密的金鑰代號；DATA_KEY 沒設好就是空字串。"""
    return next(iter(_keys())) if len(_env("DATA_KEY")) >= 32 else ""


def problems() -> List[str]:
    out = []
    if not _main():
        out.append("DATA_KEY 沒有設定，或不到 32 個字元")
    if not _env("OWNER_SUBS"):
        out.append("OWNER_SUBS（站主帳號編號）要先設定")
    try:
        import cryptography.hazmat.primitives.ciphers.aead  # noqa: F401
    except Exception:
        out.append("伺服器缺少加密元件")
    return out


def wanted() -> bool:
    return _env("DATA_ENC") == "1"


def on() -> bool:
    """設定不全就照原樣寫入（登入不能因為加密設定壞掉而中斷），自我檢查會通知站主。"""
    return wanted() and not problems()


def _aes(master: bytes, col: str):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    return AESGCM(hmac.new(master, ("taiwan-signal-data|" + col).encode(), hashlib.sha256).digest())


def _aad(col: str, who: str) -> bytes:
    return f"{col}|{who or ''}".encode()


def enc(col: str, who: str, text):
    """傳進來的一律是原文。空字串、空物件原樣回傳；開關沒開也原樣。
    有人自己輸入密文開頭的字樣時，前面加一個空格再存，之後才不會被當成密文。"""
    if text in (None, "", "{}"):
        return text
    if not on():
        return " " + text if str(text).startswith(TAG) else text
    kid = _main()
    k = _keys()[kid]
    n = secrets.token_bytes(12)
    return f"{TAG}{kid}:" + base64.b64encode(n + _aes(k, col).encrypt(n, str(text).encode(), _aad(col, who))).decode()


def dec(col: str, who: str, text):
    """沒加密的舊資料原樣回傳；解不開丟 Unreadable。"""
    if not isinstance(text, str) or not text.startswith(TAG):
        return text
    try:
        kid, b = text[len(TAG):].split(":", 1)
        raw = base64.b64decode(b)
        return _aes(_keys()[kid], col).decrypt(raw[:12], raw[12:], _aad(col, who)).decode()
    except Exception:
        raise Unreadable(col) from None


def soft(col: str, who: str, text) -> str:
    """只給信箱與姓名用：解不開先當空白（下次登入會重新寫入），不擋登入。"""
    try:
        return dec(col, who, text)
    except Unreadable:
        logger.error(f"欄位加密：{col} 解不開（金鑰可能換過）")
        return ""


def person(r: Dict, table: str = "members") -> Dict:
    """一列裡的信箱和姓名解回原文。"""
    r = dict(r)
    return {k: soft(f"{table}.{k}", r.get("sub"), v) if k in ("email", "name") else v for k, v in r.items()}


def _stale(v) -> bool:
    """這一格要不要換寫：開著＝沒加密或用舊金鑰；關著＝還是密文。"""
    if v in (None, "", "{}"):
        return False
    if not on():
        return str(v).startswith(TAG)
    return not str(v).startswith(TAG + _main() + ":")


def sweep(limit: int = BATCH) -> Dict[str, int]:
    """把舊資料換成目前設定的樣子，每次最多 limit 格。只在內容沒被別人改過時才寫（比對原值），不改版本號。
    解不開的原封不動，只計數。設定不全時什麼都不做，免得把密文誤當成要解回。"""
    out = {"done": 0, "bad": 0, "left": 0}
    if not _keys() or (wanted() and problems()):
        return out
    import members
    members.ensure_tables()
    members._ensure_feedback_table()
    for t, pk, who, cols in COLS:
        for col in cols:
            name = f"{t}.{col}"
            sel = f"{pk}, " if pk and pk != who else ""
            sel += "code, " if t == "member_records" else ""
            with members._store()._conn() as c:
                rows = [dict(r) for r in c.execute(f"SELECT {sel}{who} AS w, {col} AS v FROM {t}").fetchall()]
            for r in rows:
                if not _stale(r["v"]):
                    continue
                if out["done"] >= limit:
                    out["left"] += 1
                    continue
                try:
                    new = enc(name, r["w"], dec(name, r["w"], r["v"]))
                    if on() and dec(name, r["w"], new) != dec(name, r["w"], r["v"]):       # 寫入前先確認解得回來
                        raise Unreadable(name)
                except Unreadable:
                    out["bad"] += 1
                    continue
                with members._store()._conn() as c:
                    if t == "member_records":
                        c.execute("UPDATE member_records SET data=? WHERE sub=? AND code=? AND data=?", (new, r["w"], r["code"], r["v"]))
                    else:
                        c.execute(f"UPDATE {t} SET {col}=? WHERE {pk}=? AND {col}=?", (new, r["w"] if pk == who else r[pk], r["v"]))
                out["done"] += 1
    return out


def check() -> Tuple[str, str]:
    """給每日與上線後的自我檢查：密文是不是都解得開、還有多少沒加密。只回筆數。"""
    import members
    members.ensure_tables()
    members._ensure_feedback_table()
    n = bad = plain = 0
    for t, pk, who, cols in COLS:
        for col in cols:
            with members._store()._conn() as c:
                rows = [dict(r) for r in c.execute(f"SELECT {who} AS w, {col} AS v FROM {t} WHERE {col} IS NOT NULL AND {col}<>''").fetchall()]
            for r in rows:
                if not str(r["v"]).startswith(TAG):
                    plain += r["v"] != "{}"
                    continue
                n += 1
                try:
                    dec(f"{t}.{col}", r["w"], r["v"])
                except Unreadable:
                    bad += 1
    if bad:
        return "fail", f"{bad} 筆會員資料用現在的金鑰解不開。請到 Render 把原本的 DATA_KEY 放回去"
    if wanted() and problems():
        return "fail", "欄位加密的設定不全，新資料沒有加密：" + "、".join(problems())
    if not wanted():
        return "ok", f"欄位加密沒有開啟，還有 {n} 筆等待解回" if n else "欄位加密沒有開啟"
    return "ok", f"{n} 筆已加密，都解得開" + (f"；{plain} 筆等待背景處理" if plain else "")


def control() -> Dict:
    """資安面板「必要控制」的一列。"""
    c = {"key": "vault", "name": "會員資料欄位加密", "status": "off", "how": ""}
    if not wanted():
        c["how"] = "要開啟：在 Render 設定 DATA_KEY（32 個字元以上的隨機字串，另外抄兩份放在不同地方）與 DATA_ENC=1"
        return c
    p = problems()
    return dict(c, how="開關已開但設定不全，新資料沒有加密：" + "、".join(p)) if p else dict(c, status="on")
