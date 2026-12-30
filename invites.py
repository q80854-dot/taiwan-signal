"""邀請名單（站主 12/30：封閉邀請制，最多 15 人，不開放自由註冊）。

- 新的 Google 帳號要先在邀請名單裡才能登入；已經是會員的照常登入，站主不受限也不佔名額。
- 名額＝會員數（停權的也算）＋還沒登入的邀請，最多 CAP 個。
- 邀請只存 email 和時間；受邀者第一次登入成功、或帳號被刪除時，那筆邀請就刪掉。
"""
import logging
import re
import threading

from flask import Blueprint, jsonify, request

import members
import owner_audit
import stepup
from request_safety import json_body

logger = logging.getLogger(__name__)
bp = Blueprint("invites", __name__)
CAP = 15
_EMAIL = re.compile(r"[^\s@<>\"',;:()\\\[\]]{1,64}@[a-z0-9-]+(\.[a-z0-9-]+)+")
_lock = threading.Lock()


def norm(email) -> str:
    return str(email or "").strip().lower()


def seats() -> dict:
    """{cap, used, members, invites:[{email, at}]}；資料庫讀不到就往上丟，不可當成還有名額。"""
    members.ensure_tables()
    with members._store()._conn() as conn:
        ms = [dict(r) for r in conn.execute("SELECT sub, email FROM members").fetchall()]
        inv = [dict(r) for r in conn.execute("SELECT email, at FROM member_invites ORDER BY at").fetchall()]
    ms = [m for m in ms if not members.is_owner(m)]
    have = {norm(m["email"]) for m in ms}
    inv = [i for i in inv if i["email"] not in have]
    return {"cap": CAP, "used": len(ms) + len(inv), "members": len(ms), "invites": inv}


def blocked(sub: str, email: str) -> bool:
    """這個 Google 帳號可不可以登入：站主、既有會員、名單裡的 email 可以，其他擋下。"""
    if members.is_owner({"sub": sub, "email": email}) or members.get_member(sub):
        return False
    s = seats()
    return s["members"] >= CAP or norm(email) not in {i["email"] for i in s["invites"]}


def used(email: str):
    """第一次登入成功：邀請用掉了。刪不掉只是名單多留一筆（seats 會略過），不影響登入。"""
    try:
        with members._store()._conn() as conn:
            conn.execute("DELETE FROM member_invites WHERE email=?", (norm(email),))
    except Exception as e:
        logger.warning(f"invites.used: {type(e).__name__}")


@bp.route("/api/admin/members/invite", methods=["POST"])
@owner_audit.kept("member_invite")
@stepup.required(lambda: "取消邀請" if json_body().get("remove") else "邀請會員")
def admin_invite():
    if not members.is_owner(members.current_member()):
        return members._forbid()
    if request.headers.get("X-TS") != "1":
        return jsonify({"error": "請求來源不正確"}), 403
    d = json_body()
    em, rm = norm(d.get("email")), d.get("remove") is True
    if len(em) > 254 or not _EMAIL.fullmatch(em):
        return jsonify({"error": "email 格式不正確"}), 400
    if em in members.owner_emails():
        return jsonify({"error": "這是站主帳號，不需要邀請"}), 400
    with _lock:
        s = seats()
        invited = em in {i["email"] for i in s["invites"]}
        if rm:
            if not invited:
                return jsonify({"error": "名單裡沒有這個 email，可能已經登入成為會員"}), 404
        elif not invited:
            with members._store()._conn() as conn:
                if conn.execute("SELECT 1 FROM members WHERE LOWER(email)=?", (em,)).fetchone():
                    return jsonify({"error": "這個 email 已經是會員"}), 409
            if s["used"] >= CAP:
                return jsonify({"error": f"名額已滿（{s['used']}／{CAP}）。要先取消一筆邀請或刪除一位會員"}), 409
        with members._must(), members._store()._conn() as conn:
            if rm:
                conn.execute("DELETE FROM member_invites WHERE email=?", (em,))
            else:
                conn.execute("INSERT INTO member_invites (email, at) VALUES (?, ?) ON CONFLICT (email) DO NOTHING", (em, members._now()))
    return jsonify({"ok": True, **seats()})
