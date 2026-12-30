"""重大操作的兩步驟驗證（2026-12-27 站主決定 C1）：後台密碼＋手機驗證器每 30 秒換一次的 6 位數。

放寬防護、動到會員、把資料帶出站外的操作，通過後 10 分鐘內不用再輸入（不順延）。收緊防護的操作只要後台密碼：
緊急時手機可能不在身邊，不能讓站主被自己的驗證擋住。和「交易安全中心」是分開的兩組驗證器。

- 開關預設關閉（STEPUP_ENABLED 不是 1）：所有操作維持原樣。開了但設定不全、沒綁好、資料庫讀不到：重大操作一律擋下。
- 驗證器種子加密後存資料庫，鑰匙只在 Render；備援碼只存帶金鑰的雜湊；同一組 6 位數用過就作廢。
- 通行證不另外發 cookie：綁定「這一次的 Google 登入＋這一次的後台登入」，任一個登出就失效；資料庫那一列帶簽章，只能寫資料庫的人偽造不了。
- 連錯 5 次鎖 15 分鐘、之後加倍（最長 24 小時）；24 小時內錯 20 次完全鎖住，要到 Render 用 STEPUP_RESET 才能解。
- 每次成功與失敗都寫站主操作紀錄（owner_audit）；失敗、綁定、用備援碼、重設時通知站主，成功不通知。

環境變數（站主在 Render 設定，程式只讀）：STEPUP_ENABLED=1、STEPUP_SECRET_KEY（32 字元以上隨機字串）、
STEPUP_ENROLL=1（只在綁定手機時開）、STEPUP_RESET=<任意新字>（緊急重設；同一個字只生效一次）。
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
from functools import wraps
from typing import Dict, List, Optional, Tuple

from request_safety import same_text
from trading_auth import (HARD_LOCK_AFTER, LOCK_AFTER, LOCK_BASE, LOCK_MAX, RECOVERY_CODES, Denied, _aesgcm, _mins,
                          _new_recovery, lock_state, match_step, new_seed)

logger = logging.getLogger(__name__)
PASS_TTL = 10 * 60
ENROLL_TTL = 10 * 60
BAD = "密碼或驗證碼不正確（同一組驗證碼只能用一次，請等下一組再試）"
USED = "這組 6 位數剛用過，請等手機換下一組再試"
BAD_REC = "密碼或備援碼不正確（每一組備援碼只能用一次）"
_LOCK = threading.Lock()
_ready = {"ok": False}


# ───────── 設定與金鑰 ─────────

def _env(k: str) -> str:
    return (os.environ.get(k) or "").strip()


def on() -> bool:
    return _env("STEPUP_ENABLED") == "1"


def enroll_open() -> bool:
    return _env("STEPUP_ENROLL") == "1"


def problems() -> List[str]:
    """開關打開後還缺什麼（給站主看的說明，不含任何值）。"""
    out = []
    if len(_env("STEPUP_SECRET_KEY")) < 32:
        out.append("STEPUP_SECRET_KEY 沒有設定，或不到 32 個字元")
    try:
        import admin_auth
        if not (admin_auth.REQUIRED and admin_auth.configured()):
            out.append("後台第二層密碼沒有開啟（ADMIN_AUTH_REQUIRED）")
        import members
        if not members.enabled():
            out.append("Google 登入沒有開啟")
    except Exception:
        out.append("登入設定無法讀取")
    if _aesgcm() is None:
        out.append("伺服器缺少加密元件")
    return out


def _sub(label: str) -> bytes:
    return hmac.new(_env("STEPUP_SECRET_KEY").encode(), ("taiwan-signal-stepup|" + label).encode(), hashlib.sha256).digest()


def _mac(label: str, *parts) -> str:
    return hmac.new(_sub(label), json.dumps([str(p) for p in parts]).encode(), hashlib.sha256).hexdigest()


def _enc(seed: str, sub: str) -> str:
    n = secrets.token_bytes(12)
    return base64.b64encode(n + _aesgcm()(_sub("seed")).encrypt(n, seed.encode(), sub.encode())).decode()


def _dec(blob: str, sub: str) -> str:
    try:
        raw = base64.b64decode(blob or "")
        return _aesgcm()(_sub("seed")).decrypt(raw[:12], raw[12:], sub.encode()).decode()
    except Exception:
        raise Denied("seed_unreadable", "驗證器資料解不開（STEPUP_SECRET_KEY 可能換過）。請用 STEPUP_RESET 重設後重新綁定。", 503)


def _rec_hash(code: str) -> str:
    return _mac("recovery", re.sub(r"[^A-Z2-7]", "", str(code or "").upper()))


# ───────── 資料庫 ─────────

_DDL = """
    CREATE TABLE IF NOT EXISTS stepup_mfa (
        sub TEXT PRIMARY KEY, seed_enc TEXT, state TEXT, created_at BIGINT,
        last_step BIGINT DEFAULT 0, fails INTEGER DEFAULT 0, fails_day INTEGER DEFAULT 0, day_start BIGINT DEFAULT 0,
        locked_until BIGINT DEFAULT 0, lock_level INTEGER DEFAULT 0, hard_locked INTEGER DEFAULT 0
    );
    CREATE TABLE IF NOT EXISTS stepup_recovery (sub TEXT, code_hash TEXT, used_at BIGINT, PRIMARY KEY (sub, code_hash));
    CREATE TABLE IF NOT EXISTS stepup_pass (sub TEXT PRIMARY KEY, bind TEXT, exp BIGINT, mac TEXT);
"""


def _conn():
    from state_store import SecureStore, store as _raw
    store = SecureStore(_raw)      # 12/27：安全寫入一定真的試一次（state_store.must_try）
    if not _ready["ok"]:
        with store._conn() as c:
            c.executescript(_DDL)
        _ready["ok"] = True
    return store._conn()


def _rows(cur) -> int:
    return int(getattr(cur, "rowcount", 0) or 0)


def _row(sub: str) -> Optional[Dict]:
    with _conn() as c:
        r = c.execute("SELECT * FROM stepup_mfa WHERE sub=?", (sub,)).fetchone()
    return dict(r) if r else None


def _t(now=None) -> int:
    return int(time.time() if now is None else now)


def _audit(action: str, result: str = "ok") -> bool:
    import owner_audit
    return bool(owner_audit.write(action, "/api/admin/stepup", result))


def _notify(msg: str, key: str = "") -> None:
    """只送站主本人；key＝同一種通知 10 分鐘內只發一次。背景送出，不拖慢請求。"""
    def run():
        try:
            import scheduled_jobs
            if key:
                scheduled_jobs._alert_once("stepup_" + key, "🔐 兩步驟驗證：" + msg, "warning", ttl_sec=600, private=True)
            else:
                scheduled_jobs._notify_owner("🔐 兩步驟驗證：" + msg, "warning", private=True)
        except Exception as e:
            logger.warning(f"stepup notify: {type(e).__name__}")
    threading.Thread(target=run, daemon=True, name="stepup-notify").start()


# ───────── 身分、鎖定、通行證 ─────────

def identity() -> Optional[Tuple[str, str]]:
    """(站主帳號編號, 這次登入的綁定值)。不是站主、沒有後台登入都回 None。"""
    from flask import request
    import admin_auth
    import members
    m = members.current_member()
    if not m or not m.get("sub") or not members.is_owner(m):
        return None
    r = admin_auth._check_cached(request.cookies.get(admin_auth.COOKIE, ""))
    if not r:
        return None
    sub = str(m["sub"])
    return sub, _mac("bind", sub, request.cookies.get(members.COOKIE, ""), r[0])


def _check_lock(row: Dict, now: int) -> None:
    ls = lock_state(row, now)
    if ls["hard"]:
        raise Denied("hard_locked", "錯誤次數過多，6 位數已完全鎖住。請改用一組備援碼，通過後會一起解鎖；備援碼也沒有了，才需要到 Render 用 STEPUP_RESET 重設。", 423)
    if ls["locked"]:
        raise Denied("locked", f"錯誤次數過多，請 {_mins(ls['wait'])} 分鐘後再試，或現在改用一組備援碼。", 429, wait=ls["wait"])


def _fail(sub: str, now: int) -> None:
    """記一次失敗。計數、鎖定、作廢通行證在同一筆交易：兩個請求同時答錯也不會少算。
    當天次數與鎖定等級滿 24 小時才歸零，中間成功不歸零（否則可以每猜幾次就等站主成功一次）。"""
    lock, hard = 0, False
    with _conn() as c:
        c.execute("UPDATE stepup_mfa SET fails = fails + 1, "
                  "fails_day = (CASE WHEN ? - day_start >= 86400 THEN 0 ELSE fails_day END) + (CASE WHEN state='active' THEN 1 ELSE 0 END), "
                  "lock_level = CASE WHEN ? - day_start >= 86400 THEN 0 ELSE lock_level END, "
                  "day_start = CASE WHEN ? - day_start >= 86400 THEN ? ELSE day_start END WHERE sub=?", (now, now, now, now, sub))
        r = c.execute("SELECT * FROM stepup_mfa WHERE sub=?", (sub,)).fetchone()
        r = dict(r) if r else {}
        if int(r.get("fails") or 0) >= LOCK_AFTER:
            sec = min(LOCK_BASE * 2 ** int(r.get("lock_level") or 0), LOCK_MAX)
            if _rows(c.execute("UPDATE stepup_mfa SET fails=0, lock_level=lock_level+1, locked_until=? WHERE sub=? AND fails>=?",
                               (now + sec, sub, LOCK_AFTER))):
                lock = sec
        if int(r.get("fails_day") or 0) >= HARD_LOCK_AFTER:
            hard = bool(_rows(c.execute("UPDATE stepup_mfa SET hard_locked=1 WHERE sub=? AND hard_locked=0", (sub,))))
        if lock or hard:
            c.execute("DELETE FROM stepup_pass WHERE sub=?", (sub,))
    if hard:
        _audit("stepup_lock", "hard")
        _notify(f"24 小時內輸錯 {HARD_LOCK_AFTER} 次，6 位數已完全鎖住。你本人可以用一組備援碼進來，通過後會自動解鎖。")
    elif lock:
        _audit("stepup_lock", f"{lock // 60} min")
        _notify(f"連續輸錯 {LOCK_AFTER} 次，已鎖定 {_mins(lock)} 分鐘。不是你本人的話，請立刻更換後台密碼並登出所有裝置。")


def _password(given: str) -> bool:
    """後台密碼。和登入頁共用同一組次數限制（同一來源 15 分鐘 5 次），不會變成繞過限制的第二個入口。"""
    import admin_auth
    ip = admin_auth._ip()
    wait = admin_auth._retry_after(ip)
    if wait:
        raise Denied("locked", f"密碼輸錯太多次，請 {_mins(wait)} 分鐘後再試。", 429, wait=wait)
    if admin_auth.password_ok(given):
        return True
    admin_auth._record_fail(ip)
    admin_auth._save_fails()
    return False


class _Undo(Exception):
    """交易中途條件不成立：整筆回復，不留下只做一半的結果（例如備援碼用掉了卻沒有通過）。"""


# 備援碼通過＝站主本人：之前別人亂猜造成的鎖定一起解除
_UNLOCK = "UPDATE stepup_mfa SET fails=0, fails_day=0, lock_level=0, locked_until=0, hard_locked=0 WHERE sub=? AND state='active'"


def _use_recovery(c, sub: str, code: str, now: int) -> bool:
    return bool(_rows(c.execute("UPDATE stepup_recovery SET used_at=? WHERE sub=? AND code_hash=? AND used_at IS NULL",
                                (now, sub, _rec_hash(code)))))


def verify(sub: str, bind: str, password: str, code: str = "", recovery: str = "", now=None) -> int:
    """密碼＋6 位數（或一組備援碼）都對才發 10 分鐘通行證，回傳剩餘秒數。
    兩樣都會檢查完才回答，錯誤訊息不分是哪一樣；密碼錯時不會用掉驗證碼或備援碼。"""
    now, rec, used = _t(now), bool(str(recovery or "").strip()), False
    with _LOCK:
        row = _row(sub)
        if not row or row.get("state") != "active":
            raise Denied("stepup_setup", "兩步驟驗證還沒綁定手機，請先到「系統工具 → 資安」完成設定。", 409)
        if not rec:                    # 亂猜只鎖 6 位數；備援碼 50 位元隨機、猜不中，永遠是站主本人的出口
            _check_lock(row, now)
        step = 0 if rec else match_step(_dec(row["seed_enc"], sub), code, now)
        ok = _password(password)
        exp = now + PASS_TTL
        nonce = secrets.token_hex(8)                    # 每張通行證都不同，收回時只收這一張
        mac = nonce + ":" + _mac("pass", bind, sub, exp, nonce)
        if ok and (rec or step):
            try:
                with _conn() as c:     # 用掉驗證碼與發通行證同一筆交易；兩個請求同時送同一組碼，只有一個成功
                    if rec:
                        ok = _use_recovery(c, sub, recovery, now) and bool(_rows(c.execute(
                            _UNLOCK, (sub,))))
                    else:
                        ok = bool(_rows(c.execute(
                            "UPDATE stepup_mfa SET last_step=?, fails=0 WHERE sub=? AND state='active' AND last_step<? "
                            "AND hard_locked=0 AND locked_until<=?", (step, sub, step, now))))
                    if not ok:
                        raise _Undo
                    # 每個帳號只有一列：同時只有一張通行證，新的蓋掉舊的
                    c.execute("INSERT INTO stepup_pass (sub, bind, exp, mac) VALUES (?, ?, ?, ?) "
                              "ON CONFLICT (sub) DO UPDATE SET bind=excluded.bind, exp=excluded.exp, mac=excluded.mac",
                              (sub, bind, exp, mac))
            except _Undo:
                r = _row(sub)
                used = not rec and bool(r) and r.get("state") == "active" and int(r.get("last_step") or 0) >= step
        else:
            ok = False
        if not ok and not used and not rec:
            _fail(sub, now)
    if used:            # 密碼對、數字也對，只是用過了（剛綁定完、或上次的回應沒收到）：不算輸錯，也不放行
        _audit("stepup_verify_fail", "used")
        raise Denied("code_used", USED, 400)
    if not ok:
        _audit("stepup_verify_fail", "recovery" if rec else "code")
        _notify("有人在重大操作輸錯密碼或驗證碼。能走到這一步代表已經有你的 Google 登入與後台登入；"
                "不是你本人的話，請立刻更換後台密碼並登出所有裝置。", "fail")
        raise Denied("bad_code", BAD_REC if rec else BAD, 400)
    if not _audit("stepup_recovery" if rec else "stepup_verify"):      # 紀錄寫不進去就收回通行證，備援碼還給站主
        with _conn() as c:
            c.execute("DELETE FROM stepup_pass WHERE sub=? AND mac=?", (sub, mac))
            if rec:
                c.execute("UPDATE stepup_recovery SET used_at=NULL WHERE sub=? AND code_hash=? AND used_at=?", (sub, _rec_hash(recovery), now))
        raise Denied("audit_failed", "操作紀錄寫不進去，暫時不能執行重大操作。", 503)
    if rec:
        _notify(f"剛用掉一組備援碼（還剩 {recovery_left(sub)} 組）。不是你本人的話，請立刻更換後台密碼並登出所有裝置。")
    return PASS_TTL


def login(sub: str, code: str = "", recovery: str = "", now=None) -> None:
    """站主登入第二關（owner_login）：6 位數或一組備援碼。和重大操作共用鎖定次數；通過不發重大操作的通行證。"""
    now, rec, used = _t(now), bool(str(recovery or "").strip()), False
    with _LOCK:
        row = _row(sub)
        if not row or row.get("state") != "active":
            raise Denied("stepup_setup", "還沒綁定手機驗證器。", 409)
        if not rec:                    # 亂猜只鎖 6 位數；備援碼 50 位元隨機、猜不中，永遠是站主本人的出口
            _check_lock(row, now)
        step = 0 if rec else match_step(_dec(row["seed_enc"], sub), code, now)
        ok = False
        if rec or step:
            try:
                with _conn() as c:
                    if rec:
                        ok = _use_recovery(c, sub, recovery, now) and bool(_rows(c.execute(
                            _UNLOCK, (sub,))))
                    else:
                        ok = bool(_rows(c.execute(
                            "UPDATE stepup_mfa SET last_step=?, fails=0 WHERE sub=? AND state='active' AND last_step<? "
                            "AND hard_locked=0 AND locked_until<=?", (step, sub, step, now))))
                    if not ok:
                        raise _Undo
            except _Undo:
                r = _row(sub)
                used = not rec and bool(r) and r.get("state") == "active" and int(r.get("last_step") or 0) >= step
        if not ok and not used and not rec:
            _fail(sub, now)
    if used:
        _audit("owner_login_fail", "used")
        raise Denied("code_used", USED, 400)
    if not ok:
        _audit("owner_login_fail", "recovery" if rec else "code")
        _notify("有人已經通過你的 Google 登入，但在第二關輸錯。不是你本人的話，請立刻到 Google 帳戶登出所有裝置並更換密碼。", "login_fail")
        raise Denied("bad_code", "備援碼不正確（每一組只能用一次）" if rec else "驗證碼不正確，請等手機換下一組再試", 400)
    if not _audit("owner_login", "recovery" if rec else "code"):
        if rec:
            with _conn() as c:
                c.execute("UPDATE stepup_recovery SET used_at=NULL WHERE sub=? AND code_hash=? AND used_at=?", (sub, _rec_hash(recovery), now))
        raise Denied("audit_failed", "登入紀錄寫不進去，請稍後再試。", 503)
    if rec:
        _notify(f"剛用一組備援碼登入（還剩 {recovery_left(sub)} 組）。不是你本人的話，請立刻到 Google 帳戶登出所有裝置並更換密碼。")


def pass_left(sub: str, bind: str, now=None) -> int:
    """這次登入的通行證還剩幾秒；沒有、過期、簽章不對、驗證器被鎖或重設都是 0。"""
    now = _t(now)
    with _conn() as c:
        r = c.execute("SELECT p.exp, p.mac FROM stepup_pass p JOIN stepup_mfa m ON m.sub=p.sub WHERE p.bind=? AND p.sub=? "
                      "AND m.state='active' AND m.hard_locked=0 AND m.locked_until<=?", (bind, sub, now)).fetchone()
    if not r:
        return 0
    exp = int(r["exp"] or 0)
    nonce, _, mac = str(r["mac"] or "").partition(":")
    ok = hmac.compare_digest(mac, _mac("pass", bind, sub, exp, nonce))
    return max(0, min(exp - now, PASS_TTL)) if ok else 0


def recovery_left(sub: str) -> int:
    with _conn() as c:
        return int(dict(c.execute("SELECT COUNT(*) AS n FROM stepup_recovery WHERE sub=? AND used_at IS NULL", (sub,)).fetchone())["n"])


# ───────── 綁定與重設 ─────────

def enroll_start(sub: str, password: str, now=None) -> Dict:
    now = _t(now)
    if not enroll_open():
        raise Denied("enroll_closed", "目前沒有開放綁定。請到 Render 暫時設定 STEPUP_ENROLL=1，綁好後再刪掉。", 403)
    already = Denied("already", "已經綁定過驗證器。要換手機，請先用備援碼重設。", 409)
    with _LOCK:
        row = _row(sub)
        if row and row.get("state") == "active":
            raise already
        if row:
            _check_lock(row, now)
        if not _password(password):
            _audit("stepup_verify_fail", "enroll")
            _notify("有人在綁定驗證器時輸錯後台密碼。不是你本人的話，請立刻刪掉 Render 的 STEPUP_ENROLL 並更換後台密碼。", "fail")
            raise Denied("bad_code", "密碼不正確", 400)
        if not _audit("stepup_enroll", "start"):
            raise Denied("audit_failed", "操作紀錄寫不進去，暫停綁定。", 503)
        seed = new_seed()
        blob = _enc(seed, sub)
        with _conn() as c:
            n = _rows(c.execute(
                "INSERT INTO stepup_mfa (sub, seed_enc, state, created_at, day_start) VALUES (?, ?, 'pending', ?, ?) "
                "ON CONFLICT (sub) DO UPDATE SET seed_enc=excluded.seed_enc, state='pending', created_at=excluded.created_at, last_step=0 "
                "WHERE stepup_mfa.state <> 'active'", (sub, blob, now, now)))
        if not n:
            raise already
    _notify("開始綁定新的驗證器。不是你本人的話，請立刻刪掉 Render 的 STEPUP_ENROLL 並更換後台密碼。")
    q = urllib.parse.quote
    return {"secret": " ".join(seed[i:i + 4] for i in range(0, len(seed), 4)), "expires_in": ENROLL_TTL, "eid": _mac("enroll", blob)[:24],
            "uri": f"otpauth://totp/{q('Taiwan Signal')}:admin?secret={seed}&issuer={q('Taiwan Signal')}"}


def enroll_confirm(sub: str, code: str, eid: str = "", now=None) -> List[str]:
    """第一次輸入 6 位數：對了才啟用，並回 10 組備援碼（只有這一次看得到）。"""
    now = _t(now)
    if not enroll_open():
        raise Denied("enroll_closed", "綁定已關閉（Render 的 STEPUP_ENROLL 已刪除），請重新開始。", 403)
    with _LOCK:
        row = _row(sub)
        if not row or row.get("state") != "pending":
            raise Denied("no_pending", "沒有進行中的綁定，請重新開始。", 409)
        if now - int(row.get("created_at") or 0) >= ENROLL_TTL:
            raise Denied("enroll_expired", "超過 10 分鐘了，請重新開始綁定。", 409)
        if not same_text(eid, _mac("enroll", row["seed_enc"])[:24]):
            raise Denied("enroll_replaced", "這次綁定已被另一個分頁重新開始取代，請用最新的 QR 碼，或重新開始。", 409)
        _check_lock(row, now)
        step = match_step(_dec(row["seed_enc"], sub), code, now)
        if not step:
            _fail(sub, now)
            raise Denied("bad_code", "驗證碼不正確。請確認掃的是這一次的 QR 碼，並等下一組再試。", 400)
        if not _audit("stepup_enroll", "confirm"):
            raise Denied("audit_failed", "操作紀錄寫不進去，暫停綁定。", 503)
        codes = [_new_recovery() for _ in range(RECOVERY_CODES)]
        with _conn() as c:              # 啟用與備援碼同一筆交易：不會出現已啟用但沒有備援碼
            if not _rows(c.execute("UPDATE stepup_mfa SET state='active', last_step=?, fails=0 WHERE sub=? AND state='pending' AND seed_enc=?",
                                   (step, sub, row["seed_enc"]))):
                raise Denied("no_pending", "綁定狀態已改變，請重新開始。", 409)
            c.execute("DELETE FROM stepup_recovery WHERE sub=?", (sub,))
            for x in codes:
                c.execute("INSERT INTO stepup_recovery (sub, code_hash, used_at) VALUES (?, ?, NULL)", (sub, _rec_hash(x)))
    _audit("stepup_enroll")
    _notify("驗證器綁定完成。請收好備援碼，並刪掉 Render 的 STEPUP_ENROLL。")
    return codes


def _wipe(c, sub: str) -> None:
    for t in ("stepup_mfa", "stepup_recovery", "stepup_pass"):
        c.execute(f"DELETE FROM {t} WHERE sub=?", (sub,))  # nosec B608：t 是上面寫死的三個表名


def reset(sub: str, password: str, recovery: str, now=None) -> None:
    """換手機：後台密碼＋一組備援碼 → 舊驗證器、其餘備援碼、通行證全部作廢。重新綁定前，重大操作都會被擋下。"""
    now = _t(now)
    with _LOCK:
        row = _row(sub)
        if not row or row.get("state") != "active":
            raise Denied("stepup_setup", "還沒綁定驗證器，不需要重設。", 409)
        _check_lock(row, now)
        ok = _password(password)
        if ok:
            if not _audit("stepup_reset", "start"):
                raise Denied("audit_failed", "操作紀錄寫不進去，暫停重設。", 503)
            with _conn() as c:
                ok = _use_recovery(c, sub, recovery, now)
                if ok:
                    _wipe(c, sub)
        if not ok:
            _fail(sub, now)
    if not ok:
        _audit("stepup_verify_fail", "reset")
        _notify("有人嘗試重設驗證器但輸錯。不是你本人的話，請立刻更換後台密碼並登出所有裝置。", "fail")
        raise Denied("bad_code", BAD_REC, 400)
    _audit("stepup_reset")
    _notify("已用備援碼重設，舊的驗證器失效。要重新綁定，請到 Render 暫時設定 STEPUP_ENROLL=1。不是你本人的話，請立刻更換後台密碼。")


def env_reset(sub: str) -> bool:
    """STEPUP_RESET=<新字>：手機和備援碼都沒了時，由能改 Render 設定的人（站主本人）重設。同一個字只執行一次。"""
    word = _env("STEPUP_RESET")
    if not word or problems():
        return False
    from state_store import USE_PG
    key = "stepup_reset_done:" + _mac("reset", word)[:24]
    ins = ("INSERT INTO meta(key,value,updated_at) VALUES(?,?,?) ON CONFLICT (key) DO NOTHING" if USE_PG
           else "INSERT OR IGNORE INTO meta(key,value,updated_at) VALUES(?,?,?)")
    with _conn() as c:                  # 「用過了」的標記和刪除同一筆交易：刪除失敗就一起回復，下次再試
        if not _rows(c.execute(ins, (key, json.dumps({"at": _t()}), time.strftime("%Y-%m-%dT%H:%M:%S")))):
            return False
        _wipe(c, sub)
    _audit("stepup_reset", "env")
    _notify("已依 Render 的 STEPUP_RESET 重設，舊的驗證器與備援碼全部失效。請重新綁定後刪掉 STEPUP_RESET。")
    return True


# ───────── 給端點與面板用 ─────────

def status(sub: str, bind: str, now=None) -> Dict:
    p = problems() if on() else []
    out = {"on": on(), "problems": p, "enroll_open": enroll_open(), "enrolled": False, "locked": False, "hard_locked": False,
           "wait": 0, "pass_left": 0, "recovery_left": 0}
    if not on() or p:
        return out
    env_reset(sub)
    row = _row(sub)
    ls = lock_state(row, _t(now))
    en = bool(row and row.get("state") == "active")
    out.update(enrolled=en, locked=ls["locked"], hard_locked=ls["hard"], wait=ls["wait"],
               pass_left=pass_left(sub, bind, now) if en else 0, recovery_left=recovery_left(sub) if en else 0)
    return out


def control() -> Dict:
    """資安面板「必要控制」的一列（不需要請求情境）。"""
    c = {"key": "stepup", "name": "重大操作兩步驟驗證", "status": "off", "how": ""}
    if not on():
        c["how"] = "目前重大操作只要後台密碼。設定步驟見下方「兩步驟驗證」"
        return c
    p = problems()
    if p:
        c["how"] = "開關已開但設定不全，重大操作會被擋下：" + "、".join(p)
        return c
    try:
        with _conn() as x:
            n = int(dict(x.execute("SELECT COUNT(*) AS n FROM stepup_mfa WHERE state='active'").fetchone())["n"])
    except Exception:
        return dict(c, status="unverified", how="綁定狀態無法讀取")
    return dict(c, status="on") if n else dict(c, how="開關已開但還沒綁定手機，重大操作會被擋下。請在下方「兩步驟驗證」完成綁定")


def _deny(code: str, msg: str, status_code: int = 403, **extra):
    from flask import g, jsonify
    g.stepup_denied = code != "forbidden"          # 站主本人被請去驗證，不算「大量被拒」（否則會把自己封鎖）
    r = jsonify({"error": msg, "code": code, **extra})
    r.headers["Cache-Control"] = "no-store"
    return r, status_code


def _then_confirm(f, label, a, k):
    import op_confirm
    resp = None
    try:
        resp = f(*a, **k)
        return resp
    finally:                            # 中途丟例外也通知：可能已經做了一半
        op_confirm.after(label, resp if resp is not None else (None, 500))


def required(label, when=None):
    """重大操作的關卡。放在站主身分檢查之後、真正執行之前。label＝顯示給站主看的操作名稱（字串或函式）；
    when＝這次請求要不要驗證（同一個端點有些動作不用）。任何一步查不出來都擋下，不放行。
    做完後一律通知站主確認是不是本人（op_confirm，兩步驟驗證沒開也一樣）。"""
    def deco(f):
        @wraps(f)
        def inner(*a, **k):
            if when is not None and not when():
                return f(*a, **k)
            if not on():
                return _then_confirm(f, label, a, k)
            try:
                p = problems()
                if p:
                    return _deny("stepup_setup", "兩步驟驗證設定不全，重大操作暫停：" + "、".join(p))
                idn = identity()
                if not idn:
                    return _deny("forbidden", "沒有權限")
                env_reset(idn[0])
                if pass_left(*idn) <= 0:
                    row = _row(idn[0])
                    if not row or row.get("state") != "active":
                        return _deny("stepup_setup", "兩步驟驗證還沒綁定手機，請先到「系統工具 → 資安」完成設定。")
                    return _deny("stepup_required", "這個操作需要兩步驟驗證", action=label() if callable(label) else label)
            except Exception as e:
                logger.error(f"stepup gate: {type(e).__name__}")
                return _deny("stepup_unavailable", "兩步驟驗證暫時無法確認，操作沒有執行，請稍後再試。", 503)
            return _then_confirm(f, label, a, k)
        inner.stepup = True
        return inner
    return deco
