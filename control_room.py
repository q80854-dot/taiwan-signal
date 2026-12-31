"""管控中心（2026-12-31 站主要求）：站主不會被鎖在外面、系統升級有人把關。

- exits()：每一種「可能進不來」的情況，出口是什麼、現在有沒有備妥。只回有沒有設定，不含任何值。
- keys()：加密金鑰能不能解開現有資料。金鑰被刪或換掉時，上線後的自我檢查就會通知，不用等到登入那一刻才發現。
- upgrades()：最近每一版什麼時候上線、上線後自我檢查的結果、可以退回哪一版。
- readiness()：開放自動交易前的驗收表，逐項由程式查目前狀態，不是手動打勾。
- release_block()：這一版自我檢查沒過，或全自動是在上一版開的，就不自動送單。
"""
import logging
import os
from typing import Dict, List, Tuple

logger = logging.getLogger(__name__)
VER = "ver_check:"
KEEP_DAYS = 180
SHOW = 8


def commit() -> str:
    return (os.environ.get("RENDER_GIT_COMMIT") or "")[:12]


def _env(k: str) -> str:
    return (os.environ.get(k) or "").strip()


def _binds() -> List[Dict]:
    """已綁定的手機驗證器：[{app, left, readable}]。功能沒開就不列；讀不到丟例外。"""
    out = []
    import stepup
    import trading_auth as ta
    if stepup.on() and not stepup.problems():
        with stepup._conn() as c:
            rows = [dict(r) for r in c.execute("SELECT sub, seed_enc, locked_until, hard_locked FROM stepup_mfa WHERE state='active'").fetchall()]
        for r in rows:
            out.append({"app": "登入與重大操作", "left": stepup.recovery_left(r["sub"]), "readable": _opens(stepup._dec, r["seed_enc"], r["sub"])})
    if ta.enabled():
        r = ta.mfa_row(_env("TRADING_OWNER_SUB"))
        if r and r.get("state") == "active":
            out.append({"app": "下單台", "left": ta.recovery_remaining(r["sub"]), "readable": _opens(ta._dec, r["seed_enc"], r["sub"])})
    return out


def _opens(dec, blob, sub) -> bool:
    try:
        return bool(dec(blob, sub))
    except Exception:
        return False


def keys() -> Tuple[str, str]:
    """給每日與上線後的自我檢查用。"""
    b = _binds()
    bad = [x["app"] for x in b if not x["readable"]]
    if bad:
        return "fail", "加密金鑰解不開「" + "、".join(bad) + "」的驗證器資料。請到 Render 把原本的金鑰放回去，不要重新綁定"
    low = [f"{x['app']}剩 {x['left']} 組" for x in b if x["left"] < 3]
    if low:
        return "warn", "備援碼快用完：" + "、".join(low)
    return "ok", "金鑰可以解開現有資料，備援碼足夠" if b else "還沒綁定驗證器，沒有要檢查的金鑰"


def exits() -> List[Dict]:
    """s：ok 已備妥、todo 要處理、off 沒有這個風險、unk 無法確認。"""
    try:
        b, err = _binds(), False
    except Exception as e:
        logger.warning(f"control_room binds: {type(e).__name__}")
        b, err = [], True
    low = [x for x in b if x["left"] < 3]
    left = "、".join(f"{x['app']} {x['left']} 組" for x in b)
    st = "unk" if err else "off" if not b else "todo" if low else "ok"
    note = {"unk": "這次無法讀取備援碼", "off": "還沒綁定手機驗證器，不會因此被鎖"}.get(st, "備援碼還有：" + left)
    key = "unk" if err else "off" if not b else "ok" if all(x["readable"] for x in b) else "todo"
    import members
    import trading_alert
    al = trading_alert.ready()
    subs = members.owner_subs()
    v = upgrades(2)
    return [
        {"name": "手機遺失或驗證器刪掉", "s": st, "how": "登入頁按「手機不在身邊，改用備援碼」，每組只能用一次", "note": note},
        {"name": "別人亂猜，把 6 位數鎖住", "s": st, "how": "鎖的是 6 位數。你用一組備援碼就能進來，並且馬上解鎖", "note": note},
        {"name": "手機和備援碼都沒了", "s": "ok", "how": "登入 Render，用重設開關重新綁定。所以 Render 帳號本身也要有兩步驟驗證", "note": "Render 帳號的保護站內看不到，請自己確認"},
        {"name": "加密金鑰被刪或換掉", "s": key, "how": "把原本的金鑰放回 Render 就會恢復。金鑰要另外抄一份放在家裡", "note": "金鑰可以解開現有資料" if key == "ok" else "解不開現有資料" if key == "todo" else note},
        {"name": "忘記後台密碼", "s": "ok" if _env("ADMIN_PASSWORD") else "off", "how": "到 Render 改成新的後台密碼，重新啟動後生效", "note": ""},
        {"name": "誤按「不是我」凍結帳號", "s": "ok", "how": "到 Render 設定解除凍結的字，再重新登入", "note": ""},
        {"name": "異常時收不到通知", "s": "ok" if al["tg"] and al["mail"] else "todo", "how": "Telegram 和 Gmail 兩個都設定，其中一個壞了還有另一個",
         "note": "目前有：" + ("、".join(n for k, n in (("tg", "Telegram"), ("mail", "Gmail")) if al[k]) or "都沒有")},
        {"name": "站主身分認錯人", "s": "todo" if subs is not None and not subs else "ok" if subs else "todo", "how": "固定用 Google 帳號編號認站主，改信箱也不會變", "note": "" if subs else "還沒設定站主帳號編號"},
        {"name": "新版本有問題", "s": "ok" if v["back"] else "unk", "how": "到 Render 的 Deploys，對上一版按 Rollback，約 2 分鐘恢復",
         "note": "可以退回 " + v["back"] if v["back"] else "還沒有上一版的紀錄"},
    ]


def record(res: Dict) -> None:
    """自我檢查跑完後，把結果記在這一版名下。不通過的項目會累計，不會被後面的結果蓋掉。"""
    if not commit():
        return
    import strategy_version
    from state_store import store
    st, old = store.read_meta(VER + commit())
    if st == "error":
        return
    old = old if isinstance(old, dict) else {}
    now = [i["name"] for i in res["items"] if i["s"] == "fail"]
    store.set_meta(VER + commit(), {"at": res["at"], "bad": now, "ever": sorted(set(old.get("ever") or []) | set(now)),
                                    "ok": sum(i["s"] == "ok" for i in res["items"]), "n": len(res["items"]), "cfg": strategy_version.config_hash()[:12]})


def upgrades(n: int = SHOW) -> Dict:
    from state_store import store
    a, seen = store.list_meta_prefix("deploy_seen:")
    b, chk = store.list_meta_prefix(VER)
    d, src = store.list_meta_prefix("ver_src:")
    if a != "ok" or b != "ok" or d != "ok":
        return {"ok": False, "list": [], "back": "", "now": commit()}
    rows = sorted(({"ver": k.split(":", 1)[1], "at": float(v["at"])} for k, v in seen.items() if isinstance(v, dict) and v.get("at")), key=lambda x: -x["at"])
    out = []
    for i, r in enumerate(rows[:n]):
        c = chk.get(VER + r["ver"]) or {}
        o = src.get("ver_src:" + r["ver"]) or {}
        prev = chk.get(VER + rows[i + 1]["ver"]) if i + 1 < len(rows) else None
        out.append({**r, "now": r["ver"] == commit(), "state": "none" if not c else "bad" if c["bad"] else "ok", "src": {"s": o.get("s") or "", "d": o.get("d") or "", "pr": o.get("pr") or 0}, "bad": c.get("bad") or [], "pass": c.get("ok"), "n": c.get("n"),
                    "cfg": "" if not c or not prev else "same" if c["cfg"] == prev["cfg"] else "diff"})
    back = next((x["ver"][:7] for x in out if not x["now"] and x["state"] != "bad" and x["src"]["s"] != "fail"), "")
    return {"ok": True, "list": out, "back": back, "now": commit()}


def release_block(made_on: str = "", check: bool = False) -> str:
    """不能自動送單的原因；可以就回空字串。made_on＝全自動是在哪一版開的。"""
    if not commit():
        return ""
    if not check and made_on != commit():
        return "系統剛升級到新版本，全自動先暫停。確認畫面正常後，請重新開啟全自動。"
    from state_store import store
    st, v = store.read_meta(VER + commit())
    if st == "error":
        return "這一版的檢查結果無法讀取，全自動不送單。"
    if isinstance(v, dict) and v.get("bad"):
        return "這一版上線後的自我檢查有項目沒通過（" + "、".join(v["bad"]) + "），全自動不送單。"
    st, v = store.read_meta("ver_src:" + commit())
    if st == "error":
        return "這一版的來源核對結果無法讀取，全自動不送單。"
    if isinstance(v, dict) and v.get("s") == "fail":
        return "這一版沒有通過來源核對，全自動不送單。"
    return ""


MUST, ADVISE = "must", "advise"


def _try(fn):
    """True 成立、False 不成立、None 查不到。查不到不當成成立。"""
    try:
        v = fn()
        return None if v is None else bool(v)
    except Exception as e:
        logger.warning(f"control_room readiness: {type(e).__name__}")
        return None


def _account() -> List[tuple]:
    import admin_auth
    import members
    import owner_login
    import stepup
    import trading_alert
    import trading_auth as ta

    def desk():
        r = ta.mfa_row(_env("TRADING_OWNER_SUB")) if ta.enabled() else {}
        return bool(r) and r.get("state") == "active"

    def lifeline():
        b = _binds()
        return bool(b) and all(x["left"] >= 3 and x["readable"] for x in b)
    al = trading_alert.ready()
    return [
        ("登入", "登入網站要手機 6 位數", MUST, _try(owner_login.on), "先在「兩步驟驗證」綁好手機，再到 Render 打開登入 6 位數"),
        ("登入", "後台另有一組密碼", MUST, _try(lambda: admin_auth.REQUIRED and admin_auth.configured()), "到 Render 設定後台密碼並打開"),
        ("登入", "重大操作要手機 6 位數", MUST, _try(lambda: stepup.on() and not stepup.problems()), "照「兩步驟驗證」的步驟綁定"),
        ("登入", "用固定編號認站主", MUST, _try(members.owner_subs), "到 Render 填站主的 Google 帳號編號"),
        ("登入", "備援碼還夠用", MUST, _try(lifeline), "每個驗證器至少留 3 組沒用過的備援碼"),
        ("下單", "下單台有自己的 6 位數", MUST, _try(desk), "打開下單台，照畫面綁定"),
        ("下單", "網站裡沒有券商帳密", MUST, not any(_env(k) for k in BROKER_ENV), "到 Render 刪掉券商的帳號、密碼、金鑰。這些只能放在你自己的電腦"),
        ("下單", "通知有兩條路", MUST, al["tg"] and al["mail"], "Telegram 和 Gmail 都設定好，其中一個壞了還有另一個"),
    ]


BROKER_ENV = ("FUBON_ACCOUNT", "FUBON_API_KEY", "FUBON_API_SECRET", "FUBON_PASSWORD", "FUBON_CERT_PASSWORD")


def _system() -> List[tuple]:
    import release_origin
    import vault
    from state_store import store
    st, g = store.read_meta(release_origin.GUARD)
    g = g if st != "error" and isinstance(g, dict) else {}
    st, src = store.read_meta("ver_src:" + commit())
    st2, chk = store.read_meta(VER + commit())

    def tested():
        import trading_auth as ta
        if not ta.enabled():
            return 0
        r = ta._one("SELECT COUNT(DISTINCT tday) AS n FROM trading_orders WHERE broker='bridge-test' AND filled>0")
        return int(r["n"] or 0) if r else 0
    try:
        days = tested()
    except Exception:
        days = None
    return [
        ("系統", "這一版的來源核對過", MUST, None if st == "error" or not isinstance(src, dict) or src.get("s") not in ("ok", "fail") else src["s"] == "ok", "上線後約 20 分鐘會自動核對"),
        ("系統", "這一版的自我檢查全過", MUST, None if st2 == "error" or not isinstance(chk, dict) else not chk.get("bad"), "看「自我檢查與學習」哪一項沒過"),
        ("系統", "會員資料加密", ADVISE, _try(vault.on), "先把金鑰另外抄一份，再照說明文件打開"),
        ("系統", "改程式一定要經過檢查", ADVISE, g.get("main"), "GitHub 專案的 Settings，Branches，保護 main"),
        ("系統", "程式庫不公開", ADVISE, g.get("private"), "正式下單前把 GitHub 專案改成私有"),
        ("下單", f"測試環境實際成交滿 {TEST_DAYS} 個交易日" + ("" if days is None else f"（目前 {days} 天）"), ADVISE, None if days is None else days >= TEST_DAYS, "先接券商的測試環境，每天核對一次"),
    ]


TEST_DAYS = 20


def readiness() -> Dict:
    """開放自動交易前的驗收。s：ok 成立、todo 不成立、unk 查不到。must＝少一項，正式環境的全自動就不送單。"""
    rows = [{"g": g, "name": n, "need": need, "s": "unk" if v is None else "ok" if v else "todo", "how": how} for g, n, need, v, how in _account() + _system()]
    rows.sort(key=lambda r: ("登入", "下單", "系統").index(r["g"]))
    left = [r["name"] for r in rows if r["need"] == MUST and r["s"] != "ok"]
    return {"rows": rows, "must": sum(r["need"] == MUST for r in rows), "left": left}


def go_live_block() -> str:
    """正式環境（真的委託）的全自動要先通過全部必要項目。查不到也算沒過。"""
    try:
        left = readiness()["left"]
    except Exception as e:
        logger.warning(f"control_room go_live: {type(e).__name__}")
        return "開放前驗收無法讀取，全自動不送單。"
    return "開放前驗收還沒過：" + "、".join(left) + "。全自動不送單。" if left else ""


def view() -> Dict:
    return {"exits": exits(), "up": upgrades(), "ready": readiness()}
