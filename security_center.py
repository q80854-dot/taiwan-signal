"""2026-12-26 資安風控面板（站主專用）：集中看「現在安不安全」並且可以直接處置。

只讀：
- 必要控制是否啟用（沿用 ops_center.security_controls，再加交易安全中心、會員登入）
- 近期異常：後台密碼失敗與鎖定、會員登入失敗、目前封鎖中的來源數、限流次數
- 交易安全中心稽核鏈是否完整
- 站主最近的處置紀錄（只記動作、時間、結果，不記 IP、不記密碼）

可處置（每一個都要站主＋後台密碼＋X-TS 標頭，記稽核並用 Telegram 通知站主本人；不是你按的就代表帳號外洩）：
- strict_on／strict_off：嚴格防護 N 小時（每 IP 每分鐘 120 次、重查詢 15 次、被拒 15 次就封鎖 1 小時）；到期自動恢復
- clear_bans：解除所有暫時封鎖（誤擋自己時用）
- clear_admin_locks：解除後台密碼鎖定
- revoke_admin：登出所有後台登入（含自己）
- trust_login：最近一次站主「可疑」登入是自己 → 加入常用裝置（login_watch）
- forget_devices：清除站主常用裝置紀錄，重新建立基準
- auto_block_on／auto_block_off：沒登入又達到「高」的來源要不要暫時擋 15 分鐘（security_block，預設只觀察）
- defs_back：防護定義回到上一版（security_defs）
- confirm_test：寄一封測試確認信（op_confirm），按「不是我」只走演練、不凍結
- mail_mode：登入通知寄信時機（站主／會員各自：新環境與可疑才寄、每次登入都寄、不寄）

這裡只顯示數字與狀態，不列出弱點、攻擊路徑或任何 IP。
"""
import logging
import time
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)

_META_STRICT = "security_strict"
_META_LOG = "security_actions"
LOG_MAX = 30
STRICT_MAX_H = 24
ACTIONS = {
    "strict_on": "開啟嚴格防護",
    "strict_off": "關閉嚴格防護",
    "clear_bans": "解除所有暫時封鎖",
    "clear_admin_locks": "解除後台密碼鎖定",
    "revoke_admin": "登出所有後台登入",
    "trust_login": "確認可疑登入是自己",
    "forget_devices": "重設站主常用裝置",
    "mail_mode": "變更登入通知寄信時機",
    "usage_release": "解除帳號的當日查詢上限",
    "confirm_test": "寄測試確認信",
    "auto_block_on": "開啟自動阻擋",
    "auto_block_off": "關閉自動阻擋",
    "defs_back": "防護定義回到上一版",
}
# 放寬防護或改掉警示的處置要兩步驟驗證；收緊防護（strict_on、revoke_admin）只要後台密碼（12/27 站主決定 C1）
TWO_STEP = frozenset(ACTIONS) - {"strict_on", "revoke_admin", "confirm_test"}
_restored = {"done": False}


def _store():
    import state_store
    return state_store.SecureStore(state_store.store)      # 12/27：安全寫入一定真的試一次（must_try）


def restore() -> None:
    """重啟後把還沒到期的嚴格防護放回記憶體（protect 判斷時不碰資料庫）。只做一次。"""
    if _restored["done"]:
        return
    _restored["done"] = True
    try:
        import protect
        v = _store().get_meta(_META_STRICT, None) or {}
        until = float(v.get("until") or 0) if isinstance(v, dict) else 0.0
        if until > time.time():
            protect.STRICT["until"] = until
    except Exception as e:
        logger.debug(f"security_center restore: {e}")
    try:                                          # 12/31：防護定義與阻擋模式；無法讀取就用內建版、只觀察，之後每 10 分鐘再讀
        import security_block
        import security_defs
        security_defs.load()
        security_block.load()
    except Exception as e:
        logger.warning(f"security_center restore defs: {type(e).__name__}")


def _log(action: str, ok: bool, note: str = "") -> None:
    try:
        st = _store()
        rows = st.get_meta(_META_LOG, None) or []
        if not isinstance(rows, list):
            rows = []
        rows.append({"at": time.time(), "action": action, "ok": bool(ok), "note": str(note)[:120]})
        st.set_meta(_META_LOG, rows[-LOG_MAX:])
    except Exception as e:
        logger.warning(f"security_center log: {e}")


def _notify(text: str) -> None:
    try:
        import scheduled_jobs
        scheduled_jobs._notify_owner(text, "warning", private=True)
    except Exception as e:
        logger.debug(f"security_center notify: {e}")


def act(action: str, hours: Optional[float] = None, who: Optional[str] = None, mode: Optional[str] = None,
        target: Optional[str] = None) -> Dict:
    """執行處置；回傳 {ok, msg}。參數不對丟 ValueError。"""
    if action not in ACTIONS:
        raise ValueError("未知的動作")
    import admin_auth
    import protect
    restore()
    ok, msg = True, ""
    if action == "strict_on":
        try:
            h = float(hours)
        except (TypeError, ValueError):
            raise ValueError("時數要是 1～24")
        if not (1 <= h <= STRICT_MAX_H):
            raise ValueError("時數要是 1～24")
        until = time.time() + h * 3600
        protect.STRICT["until"] = until
        saved = bool(_store().set_meta(_META_STRICT, {"until": until, "hours": h}))
        msg = f"已開啟嚴格防護 {h:g} 小時" + ("" if saved else "（資料庫沒寫成功：重新部署後會回到一般防護）")
    elif action == "strict_off":
        protect.STRICT["until"] = 0.0
        _store().set_meta(_META_STRICT, {"until": 0})
        msg = "已關閉嚴格防護，回到一般上限"
    elif action == "clear_bans":
        import security_block
        n = protect.clear_bans() + security_block.clear()
        msg = f"已解除 {n} 個暫時封鎖的來源"
    elif action == "clear_admin_locks":
        n = admin_auth.clear_locks()
        msg = f"已解除後台密碼鎖定（清掉 {n} 個來源的失敗紀錄）"
    elif action == "revoke_admin":
        ok = bool(admin_auth.revoke_all())
        msg = "已登出所有後台登入（含這個瀏覽器），下次要重新輸入後台密碼" if ok else "撤銷失敗（資料庫無法寫入），請稍後再試"
    elif action in ("trust_login", "forget_devices", "mail_mode"):
        import login_watch
        if action == "trust_login":
            r = login_watch.trust_recent()
        elif action == "forget_devices":
            r = login_watch.forget_owner()
        else:
            if who not in ("owner", "member") or mode not in login_watch.MAIL_MODES:
                raise ValueError("設定值不正確")
            saved = login_watch.set_mode(who, mode)
            r = {"ok": saved, "msg": (f"{'站主' if who == 'owner' else '會員'}登入通知改為「{login_watch.MAIL_MODES[mode]}」"
                                      if saved else "設定沒有存成功（資料庫無法寫入）")}
        ok, msg = bool(r.get("ok")), r.get("msg", "")
    elif action == "usage_release":
        import usage_watch
        if not target or not isinstance(target, str) or len(target) > 64:
            raise ValueError("沒有指定帳號")
        ok = usage_watch.release(target)
        msg = "已解除這個帳號今天的查詢上限（今天不再自動限制，明天重新計算）" if ok else "找不到這個帳號今天的用量紀錄（可能已換日或重新部署）"
    elif action in ("auto_block_on", "auto_block_off"):
        import security_block
        ok = security_block.set_mode("block" if action == "auto_block_on" else "observe")
        msg = ("設定沒有存成功（資料庫無法寫入），維持原本的方式" if not ok else
               f"已開啟自動阻擋：沒登入又達到「高」的來源暫時擋 {security_block.SECS // 60} 分鐘" if security_block.on() else "已改回只觀察，不擋任何來源")
    elif action == "defs_back":
        import security_defs
        r = security_defs.rollback()
        ok, msg = r["ok"], r["msg"]
    elif action == "confirm_test":
        import op_confirm
        ok = bool(op_confirm.confirmed_test())
        msg = "測試確認信寄送中，1 分鐘內看信箱與 Telegram" if ok else "測試信沒有寄出（紀錄寫不進去），請稍後再試"
    _log(action, ok, msg)
    if action in TWO_STEP or action == "confirm_test":      # 這幾個由 op_confirm 通知（附「不是我」連結），不重複發
        return {"ok": ok, "msg": msg}
    _notify(f"🛡 資安風控：{ACTIONS[action]}（{msg}）。不是你本人操作的話，請立刻登出所有後台登入並更換後台密碼。")
    return {"ok": ok, "msg": msg}


def _controls() -> List[Dict]:
    out = []
    try:
        import ops_center
        out = [dict(x) for x in ops_center.security_controls()]
    except Exception as e:
        logger.warning(f"security_center controls: {e}")
    try:
        import members
        out.append({"key": "member_login", "name": "會員 Google 登入",
                    "status": "on" if members.enabled() else "off",
                    "how": "在 Render 設定 Google 登入的用戶端編號與密鑰"})
    except Exception:
        out.append({"key": "member_login", "name": "會員 Google 登入", "status": "unverified", "how": "無法讀取設定"})
    try:
        import trading_auth
        probs = trading_auth.config_problems()
        out.append({"key": "trading", "name": "交易安全中心（四重驗證）", "href": "" if probs else "/trading",
                    "status": "on" if not probs else "off",
                    "how": "沒有開啟；要用下單台時，依交易安全中心說明在 Render 設定" if probs else "已設定齊全"})
    except Exception:
        out.append({"key": "trading", "name": "交易安全中心（四重驗證）", "status": "unverified", "how": "無法讀取設定"})
    try:
        import owner_login
        out.append(owner_login.control())
    except Exception as e:
        logger.warning(f"security_center owner_login: {type(e).__name__}")
        out.append({"key": "owner_login", "name": "站主登入動態密碼", "status": "unverified", "how": "無法讀取設定"})
    try:
        import stepup
        out.append(stepup.control())
    except Exception as e:
        logger.warning(f"security_center stepup: {type(e).__name__}")
        out.append({"key": "stepup", "name": "重大操作兩步驟驗證", "status": "unverified", "how": "無法讀取設定"})
    try:
        import vault
        out.append(vault.control())
    except Exception as e:
        logger.warning(f"security_center vault: {type(e).__name__}")
        out.append({"key": "vault", "name": "會員資料欄位加密", "status": "unverified", "how": "無法讀取設定"})
    return out


def _learn(now: float, issues: List[Dict]) -> Dict:
    """12/27 自我檢查與學習：檢查結果、套件弱點、可疑來源、平常值、週報。任一塊讀不到就是 None，面板顯示「讀不到」。"""
    out: Dict = {"check": None, "vuln": None, "watch": None, "weekly": None}
    try:
        import security_selftest
        r = security_selftest.last(now)
        out["check"] = {"at": None, "items": [], "stale": False} if r is None else \
            {"at": r["at"], "items": r["items"], "stale": now - float(r["at"]) > 2 * 86400}
        for i in out["check"]["items"]:
            if i["s"] == "fail":
                issues.append({"lv": "alert", "text": f"自我檢查沒通過：{i['name']}（{i['d']}）"})
        if out["check"]["stale"]:
            issues.append({"lv": "warn", "text": "自我檢查超過 2 天沒有跑"})
    except Exception as e:
        logger.warning(f"security_center selftest: {type(e).__name__}")
    try:
        import vuln_watch
        v = vuln_watch.summary(now)
        keep = ("id", "pkg", "ver", "sev_zh", "scope_zh", "kev", "imported", "fixed_in", "due", "late")
        out["vuln"] = {k: v[k] for k in ("ok", "ok_at", "n", "skip", "part")}
        out["vuln"].update(total=len(v["items"]), fix=sum(bool(x["fixed_in"]) for x in v["items"]), late=sum(bool(x["late"]) for x in v["items"]), items=[{k: x[k] for k in keep} for x in v["items"][:40]])
        urgent = [x for x in v["items"] if not x["late"] and vuln_watch.due_days(x) <= 7]       # 逾期的由「必要控制」那一列提醒
        if urgent:
            issues.append({"lv": "warn", "text": f"{len(urgent)} 個套件弱點要在期限內更新"})
        if v["miss"] >= 3:
            issues.append({"lv": "warn", "text": f"套件弱點比對連續 {v['miss']} 次沒查到"})
        elif v["ok"] and v["part"]:
            issues.append({"lv": "warn", "text": "套件弱點只比對了一部分，這些無法讀取：" + "、".join(v["part"])})
    except Exception as e:
        logger.warning(f"security_center vuln: {type(e).__name__}")
    try:
        import security_events
        w = out["watch"] = security_events.panel(now)
        for r in (w.get("usual") or {}).get("rows", []):
            if r["over"]:
                issues.append({"lv": "warn", "text": f"上一個小時{r['name']}有 {r['now']} 次，比平常多很多（平常約 {round(r['usual'])} 次）"})
    except Exception as e:
        logger.warning(f"security_center watch: {type(e).__name__}")
    try:
        import security_weekly
        out["weekly"] = security_weekly.recent()
    except Exception as e:
        logger.warning(f"security_center weekly: {type(e).__name__}")
    return out


LV_NAMES = {"ok": "正常", "note": "要留意", "unk": "尚未確認", "todo": "需要處理"}
FRESH_H = 48                    # 超過這麼久沒更新就列為需要處理


def _shield(now: float, learn: Dict) -> Dict:
    """12/31 防護版本：像防毒軟體的狀態頁。整體以最差的一項為準；沒有資料或過期不可顯示成正常。"""
    rows: List[Dict] = []

    def row(k, name, lv, val, sub):
        rows.append({"k": k, "name": name, "lv": lv, "lv_name": LV_NAMES[lv], "val": val, "sub": sub})

    def old(t) -> bool:
        return now - float(t or 0) > FRESH_H * 3600
    import security_events
    on, defs, block = security_events.enabled(), None, None
    try:
        import security_defs
        d = defs = security_defs.status()
        txt = f"內建 {d['base']} 條，學到 {d['n']} 條" + (f"，停用 {d['off']} 條" if d["off"] else "")
        if not on:
            row("defs", "防護定義", "todo", d["ver"], "觀察已關閉（SEC_AUTO=off），定義不會更新")
        elif d["refused"]:
            row("defs", "防護定義", "todo", d["ver"], "最近一次更新沒通過誤判檢查，沿用舊版；" + txt)
        elif not d["checked"]:
            row("defs", "防護定義", "unk", d["ver"], "還沒有自動更新過，目前用內建版")
        else:
            row("defs", "防護定義", "todo" if old(d["checked"]) else "ok", d["ver"], txt + ("；超過 48 小時沒有更新" if old(d["checked"]) else ""))
    except Exception as e:
        logger.warning(f"security_center defs: {type(e).__name__}")
        row("defs", "防護定義", "unk", "—", "無法讀取")
    v = learn.get("vuln")
    if v is None:
        row("vuln", "弱點資料比對", "unk", "—", "無法讀取")
        row("pkg", "套件待更新", "unk", "—", "無法讀取")
    elif not v["ok_at"]:
        row("vuln", "弱點資料比對", "unk", "—", "還沒有比對過，每天清晨會自動跑")
        row("pkg", "套件待更新", "unk", "—", "還沒有比對過")
    else:
        row("vuln", "弱點資料比對", "todo" if old(v["ok_at"]) else "ok" if v["ok"] and not v["part"] else "note", "",
            "超過 48 小時沒有比對成功" if old(v["ok_at"]) else "最近一次沒有比對成功" if not v["ok"] else
            "部分清單無法讀取：" + "、".join(v["part"]) if v["part"] else f"比對 {v['n']} 個項目")
        row("pkg", "套件待更新", "todo" if v["fix"] or v["late"] else "note" if v["total"] else "unk" if old(v["ok_at"]) else "ok", f"{v['total']} 個已知弱點",
            f"{v['fix']} 個已有修正版，同意更新的 PR 後才會上線" if v["fix"] else "目前都還沒有修正版" if v["total"] else
            "上次比對時沒有已知弱點" if old(v["ok_at"]) else "目前沒有已知弱點")
    c = learn.get("check")
    if not c or not c["items"]:
        row("check", "自我檢查", "unk", "—", "無法讀取" if c is None else "還沒有檢查過，每天清晨會自動跑")
    else:
        n = {s: sum(i["s"] == s for i in c["items"]) for s in ("ok", "fail", "warn", "unk")}
        odd = [f"{n[s]} 項{t}" for s, t in (("fail", "沒通過"), ("warn", "要留意"), ("unk", "無法確認")) if n[s]]
        row("check", "自我檢查", "todo" if n["fail"] or old(c["at"]) else "note" if n["warn"] else "unk" if n["unk"] else "ok",
            f"{n['ok']}／{len(c['items'])} 項正常", ("超過 48 小時沒有檢查；" if old(c["at"]) else "") + ("、".join(odd) or "全部通過"))
    try:
        import security_block
        block = dict(security_block.status(now), on=on)
        row("block", "阻擋模式", "ok", block["name"] if on else "已停用",
            f"目前擋下 {block['active']} 個來源" if block["mode"] == "block" else "只記錄，不擋任何人；要不要開由你決定")
    except Exception as e:
        logger.warning(f"security_center block: {type(e).__name__}")
        row("block", "阻擋模式", "unk", "—", "無法讀取")
    for r in rows:
        r["at"] = {"defs": (defs or {}).get("checked"), "vuln": (v or {}).get("ok_at"), "check": (c or {}).get("at")}.get(r["k"])
    lv = max((r["lv"] for r in rows), key=list(LV_NAMES).index)
    return {"lv": lv, "lv_name": LV_NAMES[lv], "rows": rows, "defs": defs, "block": block}


def snapshot() -> Dict:
    import admin_auth
    import protect
    restore()
    now = time.time()
    fs = admin_auth.fail_summary()
    mfail = None
    try:
        import members
        mfail = members.login_fail_count(24)
    except Exception as e:
        logger.warning(f"security_center login_fail_count: {e}")
    warn_n = 20
    try:
        import ops_center
        warn_n = int(getattr(ops_center, "LOGIN_FAIL_WARN_24H", 20))
    except Exception:
        pass
    lim = protect.limits()
    gs = protect.guard_stats()
    st = dict(protect.STATS)
    trading = {"enabled": False, "audit": None}
    try:
        import trading_auth
        trading["enabled"] = trading_auth.enabled()
        if trading["enabled"]:
            v = trading_auth.audit_verify(cached=True)
            trading["audit"] = {"ok": bool(v.get("ok")), "rows": v.get("rows")}
    except Exception as e:
        logger.debug(f"security_center trading: {e}")
    ctrls = _controls()
    try:
        log = list(reversed(_store().get_meta(_META_LOG, None) or []))[:LOG_MAX]
    except Exception:
        log = []
    issues = []
    if fs.get("global_locked"):
        issues.append({"lv": "alert", "text": "後台密碼失敗太多次，所有密碼登入暫停中"})
    if trading["audit"] and not trading["audit"]["ok"]:
        issues.append({"lv": "alert", "text": "交易安全中心的稽核紀錄驗證不通過（可能被改動），請看交易安全中心"})
    if fs.get("locked"):
        issues.append({"lv": "warn", "text": f"{fs['locked']} 個來源因後台密碼輸錯被鎖定"})
    if mfail is not None and mfail >= warn_n:
        issues.append({"lv": "warn", "text": f"會員登入失敗 24 小時內 {mfail} 次（{warn_n} 次以上要留意）"})
    if gs["banned_now"]:
        issues.append({"lv": "warn", "text": f"{gs['banned_now']} 個來源因大量被拒（疑似掃描）暫時封鎖中"})
    for c in ctrls:
        if c["status"] == "off" and c["key"] not in ("trading",):
            issues.append({"lv": "warn", "text": f"{c.get('zh') or '未啟用'}：{c['name']}"})
    logins = None
    try:
        import login_watch
        logins = login_watch.summary()
    except Exception as e:
        logger.warning(f"security_center logins: {e}")
    if logins:
        if logins.get("owner_susp_24h"):
            issues.append({"lv": "alert", "text": f"24 小時內有 {logins['owner_susp_24h']} 次站主帳號可疑登入：是你就按「是本人操作」，不是你就立刻登出所有後台登入"})
        mw = ((logins.get("today") or {}).get("member") or {})
        if (mw.get("suspicious") or 0) >= 3:
            issues.append({"lv": "warn", "text": f"今天有 {mw['suspicious']} 次會員可疑登入（已寄信提醒本人）"})
        if not logins.get("mail_ready"):
            issues.append({"lv": "warn", "text": "登入通知信沒有寄件設定（Render 的 BACKUP_SMTP_USER／BACKUP_SMTP_PASS），目前只能用 Telegram 通知你"})
    usage = None
    try:
        import usage_watch
        usage = usage_watch.summary()
        _lim = [r for r in usage["flagged"] if r["limited"]]
        if _lim:
            issues.append({"lv": "warn", "text": f"{len(_lim)} 個帳號今天查詢的個股數量達到上限（疑似整批擷取），已暫停它查新的個股"})
        elif usage["flagged"]:
            issues.append({"lv": "warn", "text": f"{len(usage['flagged'])} 個帳號今天查詢的個股數量超過提醒門檻（{usage['warn']} 檔）"})
    except Exception as e:
        logger.warning(f"security_center usage: {e}")
    ops = None
    try:
        import owner_audit
        ops = owner_audit.panel()
        if ops["audit"].get("ok") is False:
            issues.append({"lv": "alert", "text": f"站主操作紀錄驗證不通過（第 {ops['audit'].get('broken_at')} 筆起對不上，可能被改動或刪除）"})
    except Exception as e:
        logger.warning(f"security_center owner_audit: {type(e).__name__}")
    owner_bind = None
    try:
        import members
        _subs = members.owner_subs()
        owner_bind = {"bound": _subs is not None, "valid": bool(_subs) if _subs is not None else None}
        if _subs is not None and not _subs:
            issues.append({"lv": "alert", "text": "OWNER_SUBS 格式不正確：目前沒有任何帳號會被認成站主（要填純數字的 Google 帳號編號）"})
    except Exception as e:
        logger.warning(f"security_center owner_bind: {e}")
    learn = _learn(now, issues)
    shield = None
    try:
        shield = _shield(now, learn)
        issues += [{"lv": "warn", "text": f"{r['name']}：{r['sub']}"} for r in shield["rows"] if r["k"] == "defs" and r["lv"] == "todo"]
    except Exception as e:
        logger.warning(f"security_center shield: {type(e).__name__}")
    lv = "alert" if any(i["lv"] == "alert" for i in issues) else "warn" if issues else "ok"
    confirm = None
    try:
        import op_confirm
        confirm = op_confirm.panel()
    except Exception as e:
        logger.warning(f"security_center op_confirm: {type(e).__name__}")
    control = None
    try:
        import control_room
        control = control_room.view()
    except Exception as e:
        logger.warning(f"security_center control_room: {type(e).__name__}")
    return {
        "at": now, "level": lv, "issues": issues, "confirm": confirm, "learn": learn, "shield": shield, "control": control,
        "controls": ctrls,
        "admin": fs, "member_fail_24h": mfail, "member_fail_warn": warn_n,
        "guard": {"limits": lim, "strict_until": protect.STRICT.get("until") if lim["strict"] else None,
                  "banned_now": gs["banned_now"], "watching": gs["watching"],
                  "limited": st.get("limited", 0), "banned_hits": st.get("banned", 0),
                  "bad_param": st.get("bad_param", 0), "busy": st.get("busy", 0),
                  "normal": {"rate": protect.RATE_LIMIT, "heavy": protect.HEAVY_LIMIT, "ban_denies": protect.BAN_DENIES,
                             "ban_secs": protect.BAN_SECS},
                  "strict": {"rate": protect.STRICT_RATE, "heavy": protect.STRICT_HEAVY,
                             "ban_denies": protect.STRICT_BAN_DENIES, "ban_secs": protect.STRICT_BAN_SECS}},
        "trading": trading,
        "logins": logins,
        "usage": usage,
        "owner_bind": owner_bind,
        "ops": ops,
        "ai_bots": {"blocked": st.get("ai_bot", 0), "names": len(protect.AI_BOTS)},
        "log": [{"at": r.get("at"), "action": r.get("action"), "name": ACTIONS.get(r.get("action"), r.get("action")),
                 "ok": r.get("ok"), "note": r.get("note")} for r in log if isinstance(r, dict)],
        "actions": ACTIONS,
        "since_boot": True,
    }
