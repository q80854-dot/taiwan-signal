"""站主登入第二關（2026-12-31 站主要求）：Google 登入之後，再輸入手機驗證器每 30 秒換一次的 6 位數，才算登入。

- 開關 OWNER_LOGIN_TOTP=1（Render 環境變數）；沒設定＝維持只用 Google 登入。只影響站主，會員登入不變。
- 驗證器、備援碼、鎖定次數和「重大操作兩步驟驗證」共用同一組（stepup）：一支手機、一組碼、同一套鎖定。
- 開了之後一律從嚴：設定不全、還沒綁定、狀態讀不到，站主都登不進去；開關打開前發出的登入也一起失效。
  還沒綁定時，只有同時在 Render 開著 STEPUP_ENROLL=1（＝能改 Render 設定的人）才放行，讓站主進去綁手機。
- 通過 Google、還沒輸入 6 位數的期間只有一張 5 分鐘的等待憑證，它不是登入，任何資料都讀不到。
"""
import logging
import os
import secrets
import time

logger = logging.getLogger(__name__)
COOKIE = "ts_owner2"
WAIT_TTL = 5 * 60
MARK = "o2"            # 登入 cookie 裡「有通過 6 位數」的記號


def on() -> bool:
    return (os.environ.get("OWNER_LOGIN_TOTP") or "").strip() == "1"


def _bound(sub: str) -> bool:
    import stepup
    row = stepup._row(sub)
    return bool(row and row.get("state") == "active")


def need(sub: str) -> str:
    """Google 登入成功後的下一步："" 直接登入、"code" 要輸入 6 位數、"blocked" 設定不全不能登入。"""
    if not on():
        return ""
    import stepup
    if not stepup.on() or stepup.problems():
        return "blocked"
    stepup.env_reset(sub)            # 手機和備援碼都沒了：能改 Render 設定的人用 STEPUP_RESET 重來
    if _bound(sub):
        return "code"
    return "" if stepup.enroll_open() else "blocked"


def allows(claims: dict, sub: str) -> bool:
    """每個請求都檢查：站主的登入 cookie 有沒有通過第二關。讀不到狀態就丟例外，由登入牆擋下。"""
    if not on() or claims.get(MARK) == 1:
        return True
    import stepup
    return stepup.on() and not stepup.problems() and stepup.enroll_open() and not _bound(sub)


def wait_token(sub: str, ver: int, gen: str) -> str:
    import members
    return members.sign({"w2": sub, "v": ver, "wg": gen, "exp": int(time.time()) + WAIT_TTL, "j": secrets.token_hex(8)})


def waiting(tok: str):
    """等待憑證的內容；簽名不對、過期、或拿別種 cookie 來冒充都回 None。"""
    import members
    p = members.unsign(tok or "")
    return p if p and p.get("w2") and not p.get("sub") else None


def waited(req, step: str) -> None:
    """Google 過了、第二關還沒過：寫操作紀錄；沒見過的裝置馬上通知站主（帳號被盜時，這是唯一會留下的痕跡）。"""
    try:
        import login_watch
        import stepup
        stepup._audit("owner_login_wait", step)
        if login_watch.device_token(req)[1]:
            stepup._notify("有一台沒見過的裝置通過了你的 Google 登入，正停在 6 位數動態密碼那一關，還沒登入。"
                           "不是你本人的話，請立刻到 Google 帳戶登出所有裝置並更換密碼。", "login_wait")
    except Exception as e:
        logger.warning(f"owner_login waited: {type(e).__name__}")


def control() -> dict:
    """資安面板「必要控制」的一列。"""
    c = {"key": "owner_login", "name": "站主登入動態密碼", "status": "off", "how": ""}
    if not on():
        c["how"] = "目前登入只用 Google 帳號。先綁好手機驗證器，再到 Render 設定 OWNER_LOGIN_TOTP=1"
        return c
    import stepup
    p = [] if stepup.on() else ["STEPUP_ENABLED 沒開"]
    p += stepup.problems()
    return dict(c, how="開關已開但設定不全，登出後會登不進來：" + "、".join(p)) if p else dict(c, status="on")
