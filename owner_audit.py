"""2026-12-27 站主操作紀錄（總帳 19）：掃描、補發、重建報告、資安處置、後台登入等動作，誰在什麼時候做、結果如何。

只能新增：資料庫觸發器擋掉修改與刪除；每一列用伺服器金鑰（只在環境變數）簽章並串接上一列，
被改、被刪、被插入都驗得出來。只記動作名稱、路由樣板與結果，不記參數、代號、IP、密碼或信箱。
寫入失敗不擋站主的操作（只記錯誤日誌）；交易相關的稽核另在 trading_auth，兩者互不影響。
"""
import hashlib
import hmac
import json
import logging
import threading
import time
from datetime import datetime, timedelta, timezone
from functools import wraps
from typing import Dict, List

logger = logging.getLogger(__name__)
_HEAD = "owner_audit_head"
_ready = {"ok": False, "ro": False}
_lock = threading.Lock()
_DDL = """CREATE TABLE IF NOT EXISTS owner_audit (
    n BIGINT PRIMARY KEY, at TEXT, action TEXT, route TEXT, result TEXT, kid TEXT, prev TEXT, h TEXT
);"""
_RO_SQLITE = """
CREATE TRIGGER IF NOT EXISTS owner_audit_no_update BEFORE UPDATE ON owner_audit
    BEGIN SELECT RAISE(ABORT, 'owner_audit is append-only'); END;
CREATE TRIGGER IF NOT EXISTS owner_audit_no_delete BEFORE DELETE ON owner_audit
    BEGIN SELECT RAISE(ABORT, 'owner_audit is append-only'); END;
"""
_RO_PG = """
CREATE OR REPLACE FUNCTION owner_audit_append_only() RETURNS trigger AS $$
BEGIN RAISE EXCEPTION 'owner_audit is append-only'; END $$ LANGUAGE plpgsql;
DROP TRIGGER IF EXISTS owner_audit_no_change ON owner_audit;
CREATE TRIGGER owner_audit_no_change BEFORE UPDATE OR DELETE ON owner_audit
    FOR EACH ROW EXECUTE FUNCTION owner_audit_append_only();
DROP TRIGGER IF EXISTS owner_audit_no_truncate ON owner_audit;
CREATE TRIGGER owner_audit_no_truncate BEFORE TRUNCATE ON owner_audit
    FOR EACH STATEMENT EXECUTE FUNCTION owner_audit_append_only();
"""


def _store():
    from state_store import SecureStore, store
    return SecureStore(store)      # 12/27：安全寫入一定真的試一次（state_store.must_try）


def _key() -> bytes:
    import members
    return hmac.new(members._key(), b"owner-audit-v1", hashlib.sha256).digest()


def _kid() -> str:
    """金鑰代號：換過登入金鑰後，舊列的簽章驗不了，要能分辨「換過金鑰」和「被改動」。"""
    return hashlib.sha256(b"kid|" + _key()).hexdigest()[:8]


def _mac(*row) -> str:
    return hmac.new(_key(), json.dumps(row, ensure_ascii=False, separators=(",", ":")).encode(), hashlib.sha256).hexdigest()


def _ensure() -> None:
    if not _ready["ok"]:
        with _store()._conn() as conn:
            conn.executescript(_DDL)
        _ready["ok"] = True
    if not _ready["ro"]:
        from state_store import USE_PG
        try:
            with _store()._conn() as conn:
                conn.executescript(_RO_PG if USE_PG else _RO_SQLITE)
            _ready["ro"] = True
        except Exception as e:                    # 觸發器建不起來仍有簽章與鏈結可驗；下次再試
            logger.error(f"owner_audit 只能新增的保護建立失敗：{type(e).__name__}")


def write(action: str, route: str = "", result: str = "ok") -> bool:
    """記一筆。寫不進去回 False，不拋例外。"""
    try:
        _ensure()
        with _lock:                               # 同程序排隊；部署重疊時另一個實例搶到同一個序號 → 主鍵衝突，重讀再試
            for i in range(5):
                try:
                    with _store()._conn() as conn:
                        r = conn.execute("SELECT n, h FROM owner_audit ORDER BY n DESC LIMIT 1").fetchone()
                        n, prev = (int(r["n"]) + 1, r["h"]) if r else (1, "")
                        at = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M:%S")
                        row = (n, at, str(action)[:40], str(route)[:80], str(result)[:20], _kid(), prev)
                        h = _mac(*row)
                        conn.execute("INSERT INTO owner_audit (n, at, action, route, result, kid, prev, h) "
                                     "VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (*row, h))
                    break
                except Exception as e:
                    import db_guard
                    if i == 4 or db_guard.is_down_error(e):     # 連不上資料庫：試過一次就好，不占著鎖重試
                        raise
                    time.sleep(0.03)
            st, cur = _store().read_meta(_HEAD)   # 最後一列的錨點：刪掉尾巴時剩下的列仍連得起來，要靠它才看得出來
            if st == "ok" and isinstance(cur, dict) and int(cur.get("n") or 0) >= n:
                pass
            else:
                _store().set_meta(_HEAD, {"n": n, "h": h})
        logger.info(f"[AUDIT] #{n}-{h[:8]} action={action} result={result}")      # 日誌另存一份編號，資料庫外也有對照
        return True
    except Exception as e:
        logger.error(f"owner_audit 寫入失敗：{type(e).__name__}")
        return False


def keep(action: str, resp=None) -> None:
    """站主操作做完後存一筆；只記動作、路由樣板與結果（不記對象是誰）。"""
    try:
        from flask import request
        code = resp[1] if isinstance(resp, tuple) and len(resp) > 1 and isinstance(resp[1], int) else getattr(resp, "status_code", 200)
        rule = request.url_rule.rule if request.url_rule else ""
        write(action, rule, "error" if resp is None else "ok" if int(code) < 400 else f"http {code}")
    except Exception as e:
        logger.warning(f"owner_audit.keep: {type(e).__name__}")


def kept(name: str):
    """做完（或中途出錯）後把結果存進站主操作紀錄；端點可用 g.audit_name 換成更具體的動作名稱。只記寫入（非 GET）。
    401／403＝不是站主或請求來源不對，沒有做任何事，不記（否則任何人都能塞滿紀錄）。"""
    def deco(f):
        @wraps(f)
        def inner(*a, **k):
            from flask import g, request
            resp = None
            try:
                resp = f(*a, **k)
                return resp
            finally:
                denied = isinstance(resp, tuple) and len(resp) > 1 and resp[1] in (401, 403) or getattr(resp, "status_code", 0) in (401, 403)
                if request.method != "GET" and not denied:
                    keep(getattr(g, "audit_name", None) or name, resp)
        return inner
    return deco


def verify() -> Dict:
    """整條驗證：{ok, rows, old_key, broken_at}。old_key＝換過登入金鑰以前、無法驗簽章的筆數（鏈結仍會檢查）。"""
    _ensure()
    with _store()._conn() as conn:
        rows = [dict(r) for r in conn.execute(
            "SELECT n, at, action, route, result, kid, prev, h FROM owner_audit ORDER BY n").fetchall()]
    kid, prev, old, newest = _kid(), "", 0, False
    for i, r in enumerate(rows, 1):
        same = r["kid"] == kid
        newest = newest or same
        bad = int(r["n"]) != i or (r["prev"] or "") != prev or (newest and not same)   # 舊金鑰的列不可能出現在新金鑰之後
        if not bad and same:
            bad = not hmac.compare_digest(str(r["h"]), _mac(i, r["at"], r["action"], r["route"], r["result"], r["kid"], r["prev"] or ""))
        if bad:
            return {"ok": False, "rows": len(rows), "old_key": old, "broken_at": i}
        old += 0 if same else 1
        prev = r["h"]
    st, hv = _store().read_meta(_HEAD)
    if st == "error":
        return {"ok": None, "rows": len(rows), "old_key": old, "broken_at": None}      # 這次無法確認，不當成被改
    if isinstance(hv, dict):
        an = int(hv.get("n") or 0)
        if an > len(rows) or (an and str(hv.get("h")) != str(rows[an - 1]["h"])):
            return {"ok": False, "rows": len(rows), "old_key": old, "broken_at": min(an, len(rows) + 1)}
    elif rows:
        return {"ok": None, "rows": len(rows), "old_key": old, "broken_at": None}      # 錨點不見：鏈結完整，但無法確認尾端
    return {"ok": True, "rows": len(rows), "old_key": old, "broken_at": None}


def points(days: int = 14) -> List[Dict]:
    """每一天結束時最後一筆的編號與核對碼，新到舊。每天早上的系統日報會寫昨天那一組：
    通知存在 Telegram，資料庫被改過時兩邊會對不起來。"""
    _ensure()
    since = (datetime.now(timezone(timedelta(hours=8))) - timedelta(days=days)).strftime("%Y-%m-%d")
    with _store()._conn() as conn:
        rows = conn.execute("SELECT n, at, h FROM owner_audit WHERE at>=? ORDER BY n", (since,)).fetchall()
    return [{"day": d, "n": n, "code": h} for d, (n, h) in sorted({str(r["at"])[:10]: (int(r["n"]), str(r["h"])[:8]) for r in rows}.items(), reverse=True)]


def report_line(now=None) -> str:
    """日報用的一行：昨天為止的編號與核對碼，加上整條驗證結果。"""
    today = (now or datetime.now(timezone(timedelta(hours=8)))).strftime("%Y-%m-%d")
    p = next((x for x in points(60) if x["day"] < today), None)
    v = verify()
    said = "" if v["ok"] else "，驗證不通過，請到資安中心查看" if v["ok"] is False else "，這次無法確認完整性"
    return f"站主操作紀錄：{p['day'][5:].replace('-', '/')} 為止第 {p['n']} 筆，核對碼 {p['code']}{said}" if p else "站主操作紀錄：最近 60 天沒有操作" + said


NAMES = {"site_setting": "變更系統設定", "site_notice": "張貼站內公告", "site_notice_end": "收回站內公告", "live_quote_mode": "變更盤中即時報價開放對象", "admin_login": "登入後台", "admin_login_fail": "後台密碼輸錯", "admin_logout": "登出後台", "force_scan": "手動掃描",
         "backfill_run": "回填歷史資料", "learning_train": "訓練勝率模型", "learning_backup": "備份學習資料", "learning_compete": "模型競賽", "health_watch_run": "立即健檢", "test_telegram": "測試通知", "revenue_refresh": "更新月營收", "report_rebuild": "重建報告",
         "delivery_resend": "補發通知", "manual_import": "匯入官方檔案", "manual_import_preview": "檢查官方檔案（未寫入）", "crawler_feedback": "抓取事件回饋", "content_audit_release": "數字核對放行", "crawler_decide": "抓取學習提議決定", "engine_tune": "變更抓取自動調整", "weekly_decide": "策略提案決定",
         "notify_prefs_update": "變更通知設定", "revoke_admin_sessions": "登出所有後台登入", "backfill_champion_r": "回填 R 值",
         "tools": "維運動作（未知）", "tools_clear_cache": "清除快取", "tools_refresh_universe": "更新股票清單",
         "tools_warm_finmind": "預熱 FinMind 資料", "tools_recheck_holiday": "重新判斷休市", "tools_resolve_shadow": "結算影子訊號",
         "tools_scan": "手動掃描", "backup_verify": "驗證備份", "learning_promote": "採用學習模型",
         "security_strict_on": "開啟嚴格防護", "security_strict_off": "關閉嚴格防護", "security_clear_bans": "解除所有暫時封鎖",
         "security_clear_admin_locks": "解除後台密碼鎖定", "security_revoke_admin": "登出所有後台登入",
         "security_trust_login": "確認可疑登入是自己", "security_forget_devices": "重設站主常用裝置",
         "security_mail_mode": "變更登入通知寄信時機", "security_usage_release": "解除帳號的當日查詢上限",
         "member_disable": "停用會員", "member_enable": "恢復會員", "member_suspend": "暫停會員", "member_logout": "強制會員登出",
         "member_delete": "永久刪除會員", "feedback_status": "更新問題回報狀態", "webhook_set": "變更通知接收網址",
         "stepup_verify": "兩步驟驗證通過", "stepup_verify_fail": "兩步驟驗證輸錯", "stepup_lock": "兩步驟驗證鎖定",
         "stepup_recovery": "使用備援碼", "owner_login": "站主登入通過動態密碼", "owner_login_fail": "站主登入動態密碼輸錯",
         "owner_login_wait": "通過 Google、等待動態密碼", "stepup_enroll": "綁定驗證器", "stepup_reset": "重設驗證器", "op_mine": "回覆「是我」", "op_not_mine": "回報「不是我」",
         "account_freeze": "凍結站主帳號", "account_unfreeze": "解除凍結", "security_confirm_test": "寄測試確認信",
         "security_auto_block_on": "開啟自動阻擋", "security_auto_block_off": "關閉自動阻擋", "security_defs_back": "防護定義回到上一版",
         "security_learn": "資安學習動作（未知）", "security_learn_fp": "標記誤報", "security_learn_check": "手動資安自我檢查"}
_vc = {"at": 0.0, "r": None}


def panel() -> Dict:
    """資安風控面板用：最近 20 筆＋整條驗證結果（驗證 5 分鐘內共用一次）。"""
    if _vc["r"] is None or time.monotonic() - _vc["at"] > 300:
        _vc.update(r=verify(), at=time.monotonic())
    return {"audit": dict(_vc["r"]), "points": points(),
            "recent": [dict(r, name=NAMES.get(r["action"]) or ("執行回測" if r["action"].startswith("backtest_") else r["action"]))
                       for r in recent(20)]}


def recent(limit: int = 20) -> List[Dict]:
    _ensure()
    with _store()._conn() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT n, at, action, result FROM owner_audit ORDER BY n DESC LIMIT ?", (int(limit),)).fetchall()]
