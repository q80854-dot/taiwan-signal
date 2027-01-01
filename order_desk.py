"""下單台（2026-12-31 站主要求：可以選「只提醒／半自動／全自動」；做好先不啟用，隨時能打開）。

預設只接模擬券商（broker_sim），不會產生真的委託。公開的網站程式不持有任何券商憑證；真的券商由站主自己電腦上的
執行端連線（trading_bridge），要站主在 Render 設好金鑰與 TRADING_LIVE=1 才會交給它，而且換過去一律從「只提醒」開始。

金額（desk_funds.py 計算，站主自己填、沒有預設值）：持股成本＋買進中＋新的一筆（都含估計手續費）＋設定後累計虧損，
不會超過「可支配金額」。半自動、全自動各有單筆、每日金額、每日筆數。正式訊號的股數由這些金額和停損距離算出來，
訊號本身（選股、進場價、停損）一個字都不改。

確認分兩段：prepare 核對內容並發憑證（綁住這一筆的內容和當時的設定版本，2 分鐘有效）→ confirm 用新的動態密碼送出。
送出後拿券商記錄的股票、買賣別、股數、價格、成交和指令逐項比對；不同就全部停止。

三種模式（預設只提醒；調高要動態密碼，調低隨時可以）：
- notify 只提醒：不建立任何委託。
- semi 半自動：系統列出建議，每一筆都要站主輸入一組新的動態密碼才送出。
- auto 全自動：在上限與名單內自動送出。授權最長 7 天，到期自動回到只提醒。

送出前一定逐項確認（_gate）；身分、上限、稽核、全部停止任何一項讀不到或不成立，就不新增委託：
設定完整、稽核紀錄沒有斷、沒有按下全部停止、模式允許、上限都設好、在名單內、單筆／當日筆數／當日金額／當日虧損沒超過、
賣出不超過持有、沒有「結果不明」的委託。
結果不明的委託不會自動重送：先用同一個請求編號向券商查，查到什麼就記什麼。
設定與委託內容都有簽章（金鑰只在環境變數）；只改資料庫的人無法調高模式、放寬上限或改訂單內容。
"""
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import threading
import time
from contextlib import contextmanager
from datetime import datetime
from decimal import Decimal

import broker_sim
import control_room
import desk_funds as df
import desk_safe as ds
import trading_alert as al
import trading_auth as ta
from request_safety import same_text

logger = logging.getLogger(__name__)
MODES = {"notify": "只提醒", "semi": "半自動", "auto": "全自動"}
RANK = {"notify": 0, "semi": 1, "auto": 2}
AUTO_DAYS = 7               # 全自動授權最長幾天；實際幾天由安全設定決定
MANUAL_TTL = 10 * 60
STATES = {"proposed": "待確認", "confirmed": "已確認", "reserved": "額度已保留", "sending": "送出中", "unknown": "結果不明，等待對帳",
          "accepted": "券商已收單", "partial": "部分成交", "filled": "全部成交", "cancelled": "已撤單", "rejected": "券商退回",
          "expired": "逾期作廢", "declined": "已取消", "blocked": "未送出"}
OPEN = ("reserved", "sending", "unknown", "accepted", "partial")      # 占用額度中
TICKET_TTL = 120            # 第一段核對後，多久內要完成第二段
DIFF = "券商記錄和指令不同"
STUCK = 120                 # 停在「送出中」超過這麼久，才可以判定當時的程式已經不在了
_LOCK = threading.RLock()
_wrong = {"n": 0}           # 半自動連續輸錯幾次
_half: dict = {}            # 大額委託已通過第一組 6 位數的：委託 → 憑證；mode → 全自動第一組的期限
_PASSED: dict = {}          # 請求編號 → 最後一次檢查通過時的設定版本
_INFLIGHT: set = set()      # 這個程式正在等券商回覆的委託
_ready = {"ok": False}
NAMES: dict = {}             # 代號 → 名稱（讀過的留著，通知裡用；送單途中不為了名稱等外部資料）

_DDL = """
    CREATE TABLE IF NOT EXISTS trading_ctl (k TEXT PRIMARY KEY, ver BIGINT, body TEXT, mac TEXT);
    CREATE TABLE IF NOT EXISTS trading_orders (
        id TEXT PRIMARY KEY, req_key TEXT UNIQUE, tday TEXT, code TEXT, side TEXT, qty BIGINT, price_c BIGINT, src TEXT,
        scene TEXT, state TEXT, created_at BIGINT, valid_until BIGINT, mac TEXT, broker TEXT, broker_no TEXT,
        filled BIGINT DEFAULT 0, note TEXT, updated_at BIGINT, seq BIGINT, done_at BIGINT,
        sid TEXT, memo TEXT, stop_c BIGINT, via TEXT, fill_amt BIGINT DEFAULT 0, echo TEXT, fee_c BIGINT, tax_c BIGINT, fee_by TEXT
    );
    CREATE INDEX IF NOT EXISTS trading_orders_day ON trading_orders (tday, state);
"""


def ensure() -> bool:
    if _ready["ok"]:
        return True
    try:
        if not ta.ensure_tables() or not al.ensure():
            return False
        with _conn() as c:
            c.executescript(_DDL)
            from state_store import USE_PG
            if USE_PG:                   # 券商的單號隔天可能重複，不能當成唯一
                c.execute("ALTER TABLE trading_orders DROP CONSTRAINT IF EXISTS trading_orders_broker_no_key")
            c.execute("INSERT INTO trading_ctl (k, ver, body, mac) VALUES ('gate', 0, '', '') ON CONFLICT (k) DO NOTHING")
        _bk().ensure()
        _ready["ok"] = True
    except Exception as e:
        logger.error(f"order_desk 建表失敗：{type(e).__name__}")
    return _ready["ok"]


def _conn():
    return ta._store()._conn()


def _bk():
    """目前接的券商。預設是模擬券商；站主自己在 Render 設了執行端金鑰和 TRADING_LIVE（test 測試環境、1 正式）兩樣，才會把委託交給執行端。"""
    if os.environ.get("TRADING_LIVE", "").strip() in ("1", "test"):
        import trading_bridge
        if trading_bridge.env() and trading_bridge.enabled():
            trading_bridge.on_report(_on_report)
            trading_bridge.on_hand(_still_ok)
            return trading_bridge
    return broker_sim


def _real() -> bool:
    """委託會交給執行端（測試環境也算：兩組 6 位數、核對、上限都和正式一樣）。"""
    return _bk().NAME != broker_sim.NAME


def _env() -> str:
    """sim 模擬券商、test 執行端的測試環境、prod 正式。"""
    return {broker_sim.NAME: "sim", "bridge-test": "test"}.get(_bk().NAME, "prod")


def _scenes() -> dict:
    return getattr(_bk(), "SCENES", None) or {"live": "送到券商"}


def _bk_of(o: dict):
    """這一筆當初送去的地方。查詢、撤單、作廢都只能問它；拿別家的「沒有這一筆」當答案，會把真的送出去的誤判成沒送。"""
    if o["broker"] == broker_sim.NAME:
        return broker_sim
    if o["broker"] != _bk().NAME:
        raise Stop("broker", f"這筆是送到{_label(o)}的，要接回去才能查詢或處理。", 409)
    return _bk()


def _label(o: dict) -> str:
    return {broker_sim.NAME: broker_sim.LABEL, "bridge-test": "執行端（測試環境）"}.get(o["broker"], "券商執行端")


def _bk_why() -> str:
    """券商現在不能收單的原因；空字串＝可以。"""
    f = getattr(_bk(), "why_not", None)
    return f() if f else ""


def _on_report(r: dict):
    """執行端主動回報的委託變化。還在送出中的先不處理（回 False，下次連線會再給一次），免得和送出的那條路搶著寫。"""
    o = None if r.get("ext") else ta._one("SELECT id, state, echo FROM trading_orders WHERE req_key=? AND broker=?", (r["req_key"], _bk().NAME))
    if not o:
        return None
    if o["id"] in _INFLIGHT or o["state"] in ("sending", "reserved", "confirmed"):
        return False
    if _js(o["echo"]).get("man"):        # 站主人工結案過，後來券商的記錄回來了：改以券商為準
        _by_broker(o["id"], r, ta._t())
    elif o["state"] in ("accepted", "partial", "unknown", "blocked", "cancelled"):
        _apply(o["id"], r, ta._t())
    return None


def _still_ok(req_key: str) -> bool:
    """執行端來拿送單指令的那一刻再看一次：檢查通過之後按了全部停止、改了下單方式或金額，就不交出去。"""
    v = _PASSED.get(req_key)
    return v is not None and not halted() and mode() != "notify" and v == _vers()


@contextmanager
def _exclusive():
    """會影響額度、持股或能不能送出的改變，一次只能有一個在做（跨執行緒、跨執行個體都一樣）：鎖住同一列，做完一起生效。
    裡面要寫資料庫只能用交出來的這條連線。"""
    with _LOCK, _conn() as c:
        c.execute("UPDATE trading_ctl SET ver=ver+1 WHERE k='gate'")
        yield c


def _mac(*parts) -> str:
    return hmac.new(ta._subkey("desk"), json.dumps(parts, ensure_ascii=False, separators=(",", ":")).encode(), hashlib.sha256).hexdigest()


def _today(now=None) -> str:
    return datetime.fromtimestamp(ta._t(now), ta._TPE).strftime("%Y-%m-%d")


class Stop(ta.Denied):
    """不能繼續：code 給程式判斷，msg 給站主看。"""


# ───────── 設定（模式、上限、全部停止）：簽章＋版本號，版本要和稽核紀錄對得上 ─────────

def _ctl_read(k: str):
    """回 (版本, 內容)；從沒設定過回 (0, None)；簽章不對、或和稽核紀錄最後一次的版本不同（被換回舊設定）丟 Stop。"""
    r = ta._one("SELECT * FROM trading_ctl WHERE k=?", (k,))
    last = ta._one("SELECT detail FROM trading_audit WHERE action=? ORDER BY n DESC LIMIT 1", ("desk_" + k,))
    seen = json.loads(last["detail"]).get("reason", "") if last else ""
    if not r:
        if seen:
            raise Stop("ctl_broken", "設定被刪除，已停止新增委託。", 503)
        return 0, None
    if not same_text(str(r["mac"] or ""), _mac("ctl", k, int(r["ver"]), r["body"])) or seen != _tag(int(r["ver"]), r["body"]):
        raise Stop("ctl_broken", "設定和稽核紀錄對不上，已停止新增委託。", 503)
    return int(r["ver"]), json.loads(r["body"])


def _tag(ver: int, body: str) -> str:
    return f"v{ver}:{hashlib.sha256(body.encode()).hexdigest()[:16]}"


def _ctl_write(k: str, value: dict, sub: str, stop: bool = False) -> bool:
    """改設定：先留稽核再寫入，稽核寫不進去就不改。
    stop＝全部停止專用：稽核寫不進去也照樣寫入。這時設定和稽核對不上，_ctl_read 會擋下所有新委託，等於停止。回稽核有沒有寫進去。"""
    with _LOCK:
        r = ta._one("SELECT ver FROM trading_ctl WHERE k=?", (k,))
        last = ta._one("SELECT detail FROM trading_audit WHERE action=? ORDER BY n DESC LIMIT 1", ("desk_" + k,))
        seen = json.loads(last["detail"]).get("reason", "v0:") if last else "v0:"
        ver = max(int(r["ver"]) if r else 0, int(seen[1:].split(":")[0] or 0)) + 1
        body = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        logged = ta.audit("desk_" + k, sub, result="ok", reason=_tag(ver, body))      # 先留紀錄；寫不進去就不改
        if not logged and not stop:
            raise Stop("audit_failed", "稽核紀錄寫不進去，設定沒有變更。", 503)
        with _exclusive() as c:          # 和送單搶同一把鎖：設定先生效，那一筆就用新的設定檢查
            c.execute("INSERT INTO trading_ctl (k, ver, body, mac) VALUES (?,?,?,?) "
                      "ON CONFLICT (k) DO UPDATE SET ver=excluded.ver, body=excluded.body, mac=excluded.mac",
                      (k, ver, body, _mac("ctl", k, ver, body)))
    return bool(logged)


def mode(now=None) -> str:
    """目前實際生效的模式。沒設定過、授權過期都是只提醒；設定壞掉丟 Stop。"""
    v = _ctl_read("mode")[1] or {}
    m = v.get("m") if v.get("m") in MODES and v.get("bk", broker_sim.NAME) == _bk().NAME else "notify"      # 換了券商（模擬變真的）：一律退回只提醒，要重新開
    if m == "auto" and ta._t(now) >= int(v.get("until") or 0):
        return "notify"
    return m


def _lapse(now) -> None:
    """全自動授權到期就寫回只提醒：之後就算系統時鐘被往回調，也不會又變成有效。"""
    v = _ctl_read("mode")[1] or {}
    if v.get("m") == "auto" and now >= int(v.get("until") or 0):
        _ctl_write("mode", {"m": "notify"}, "system")
        ta._notify("全自動的授權到期，已回到「只提醒」。要繼續使用請到交易頁重新開啟。")


def safe() -> dict:
    """三種方式各自的安全設定。沒改過用預設；被改壞就丟 Stop（不送單）。"""
    return ds.merged(_ctl_read("safe")[1])


def set_safe(sub: str, raw: dict, code: str, now=None) -> dict:
    """改安全設定：不管調嚴或調鬆都要一組新的動態密碼，並同時通知 Telegram 和 Gmail。"""
    new = ds.parse(raw)
    try:
        was = safe()
    except Stop:                 # 壞掉了：不管填什麼都讓站主存得進去，不會卡在「和目前相同」
        was = None
    ch = [f"{MODES[m]}：{ds.NAMES[k]}" for m, x in new.items() for k in x if was and x[k] != was[m][k] and k != "to"]
    if new == was:
        raise Stop("same", "和目前的設定相同。", 409)
    _hold(ta._t(now))
    with _LOCK:
        ta.verify_code(sub, code, "desk_code", now)
        _ctl_write("safe", new, sub)
    ta._notify(f"下單台的安全設定已變更（{'；'.join(ch) or '送單時段或重新儲存'}）。不是你本人操作的話，請立刻到交易頁按「全部停止」。")
    return new


def _hours(now, via: str) -> None:
    v = safe()[via]
    if not ds.in_hours(v, datetime.fromtimestamp(ta._t(now), ta._TPE).strftime("%H:%M")):
        raise Stop("hours", f"現在不在{MODES[via]}可以送單的時段（{v['from']}～{v['to']}）。", 409)


def _auto_ok() -> None:
    """全自動多兩道：最近連續幾筆異常就不再送；通知送不到（站主不會知道發生什麼事）也不送。"""
    v = safe()["auto"]
    why = control_room.release_block(str((_ctl_read("mode")[1] or {}).get("ver") or ""))
    if not why and _env() == "prod":
        why = control_room.go_live_block()
    if why:
        raise Stop("release", why, 409)
    last = _conn_rows("SELECT state FROM trading_orders WHERE via='auto' AND state IN ('filled','partial','accepted','cancelled','rejected','unknown') AND created_at>=? "
                      "ORDER BY seq DESC LIMIT ?", (int((_ctl_read("mode")[1] or {}).get("at") or 0), v["bad"]))
    if len(last) == v["bad"] and all(r["state"] in ("rejected", "unknown") for r in last):
        raise Stop("bad_run", f"全自動連續 {v['bad']} 筆被退回或結果不明，已停止自動送單。查清楚後請重新開啟全自動。", 409)
    if v["alert"]:
        on = al.ready()
        if not (on["tg"] or on["mail"]):
            raise Stop("no_alert", "Telegram 和 Gmail 都還沒設定，全自動不送單。", 409)
        if al.waiting(60):
            raise Stop("no_alert", "有通知超過 1 分鐘還沒送到，全自動先暫停送單。", 409)


def _conn_rows(sql: str, args=()) -> list:
    with _conn() as c:
        return [dict(r) for r in c.execute(sql, args).fetchall()]


def _clock() -> None:
    """系統時間比最後一筆稽核紀錄還早＝時鐘被往回調，期限都不能信，停止送單。"""
    r = ta._one("SELECT at FROM trading_audit ORDER BY n DESC LIMIT 1")
    if r and time.time() < datetime.fromisoformat(r["at"]).timestamp() - 5:
        raise Stop("clock", "系統時間不正常，停止新增委託。", 503)


def _later(now, t0) -> int:
    """從 t0 開始又過了多久：等鎖、等密碼驗證的時間也要算進去。"""
    return int(now + (time.monotonic() - t0))


def set_mode(sub: str, m: str, code: str = "", now=None) -> str:
    """調高要一組新的動態密碼；調低（含設定壞掉時改回只提醒）不用。"""
    if m not in MODES:
        raise Stop("bad_mode", "沒有這個模式。", 400)
    with _LOCK:      # 判斷高低、驗證、寫入要一氣呵成，中間不能被另一個要求改掉
        try:
            cur = mode(now)
        except Stop:
            cur = "notify"
        if RANK[m] > RANK[cur] or m == "auto":       # 全自動每次延長都要重新驗證，不能一直自己續下去
            _hold(now)
            if halted():
                raise Stop("halted", "目前是全部停止，請先解除。", 409)
            lim = limits()
            if not lim:
                raise Stop("no_limits", "請先設定可支配金額。", 409)
            if not lim[m]["per_order"]:
                raise Stop("no_limits", f"「{MODES[m]}」的金額還是 0，請先到資金設定填寫。", 409)
            sf = safe()
            why = control_room.release_block(check=True) if m == "auto" else ""
            if why:
                raise Stop("release", why, 409)
            ta.verify_code(sub, code, "desk_code", now)
            if m == "auto" and sf["auto"]["twice"] and "mode" not in _half:
                _half["mode"] = ta._t(now) + 180
                return "again"                                # 第一組過了；等手機換下一組再輸入一次
            if m == "auto" and sf["auto"]["twice"] and ta._t(now) >= _half.pop("mode"):
                raise Stop("late", "兩組 6 位數相隔超過 3 分鐘，請重新開始。", 409)
            _wrong["n"] = 0
        _ctl_write("mode", {"m": m, "at": ta._t(now), "bk": _bk().NAME, **({"until": ta._t(now) + min(AUTO_DAYS, safe()["auto"]["days"]) * 86400, "ver": control_room.commit()} if m == "auto" else {})}, sub)
        ta._notify(f"下單方式已改成「{MODES[m]}」（目前接的是{_bk().LABEL}）。不是你本人操作的話，請立刻到交易頁按「全部停止」。")
        return m


def _hold(now) -> None:
    left = ta.hold_left(now)
    if left > 0:
        raise Stop("hold", f"驗證器剛重設過，{-(-left // 3600)} 小時內只能查看和停止，不能調高權限或送單。", 409)


def limits() -> dict:
    """資金設定；沒設定回 {}。沒有預設值：要動用多少由站主自己決定。"""
    v = _ctl_read("limits")[1] or {}
    return v if "budget" in v else {}


def _ticket(kind: str, *parts, now, exp: int = 0) -> str:
    """第一段核對時發的憑證：綁住當時看到的內容和設定版本，兩分鐘內有效。內容或設定變了就對不起來。"""
    exp = exp or now + TICKET_TTL
    return f"{exp}.{_mac('ticket', kind, exp, *parts)}"


def _ticket_ok(t: str, kind: str, *parts, now) -> None:
    exp = str(t or "").split(".")[0]
    if not re.fullmatch(r"[0-9]{10,12}", exp):
        raise Stop("prepare", "請先核對內容，再輸入 6 位數。", 409)
    if not same_text(str(t), _ticket(kind, *parts, now=now, exp=int(exp))):
        raise Stop("changed", "核對之後內容或設定有變動，請重新核對。", 409)
    if now >= int(exp):
        raise Stop("late", "核對已經逾時，請重新核對。", 409)


def _vers() -> list:
    return [_ctl_read(k)[0] for k in ("mode", "limits", "halt", "safe")]


def preview_limits(raw: dict, now=None) -> dict:
    """第一段：把畫面填的內容整理成將要儲存的設定，並試算今天的訊號會怎麼下；還沒有儲存。"""
    now = ta._t(now)
    new = df.parse(raw)
    try:
        was = limits()
    except Stop:
        was = {}
    day, sigs, err = _signals_safe(now)
    b = book(now)
    held = sum(v[1] for v in b["pos"].values()) / 100
    _room(new, now)
    trial = {**new, "since": was.get("since", 0) if was.get("budget") == new["budget"] else time.time_ns()}
    return {"new": new, "was": was, "day": day, "err": err, "over": held if held > new["budget"] else 0, "ticket": _ticket("limits", new, _ctl_ver("limits"), now=now), "ttl": TICKET_TTL,
            "plan": {m: plan(now, trial, m, sigs) for m in df.MODES if new[m]["per_order"]}}


def _room(new: dict, now) -> None:
    """還有送出去沒結束的買進時，不能把可支配金額調到裝不下它們（它們成交後就會超過）。只剩持股的話可以調低：之後停止買進。"""
    n = ta._one("SELECT COUNT(*) AS n FROM trading_orders WHERE side='buy' AND state IN ('sending','unknown','accepted','partial')")["n"]
    if n:
        mo = money(now, {**new, "since": time.time_ns()})
        if mo["left"] < 0:
            raise Stop("room", f"還有 {n} 筆買進沒有結束，成交後會超過新的可支配金額。請先撤單或查詢結果，或把金額設在 {-(-(mo['held'] + mo['going']) // 100):,} 元以上。", 409)


def _ctl_ver(k: str) -> int:
    r = ta._one("SELECT ver FROM trading_ctl WHERE k=?", (k,))
    return int(r["ver"]) if r else 0


def set_limits(sub: str, raw: dict, code: str, ticket: str, now=None) -> dict:
    """第二段：憑證對得上剛才核對的內容，再驗一組新的動態密碼才儲存；存完讀回來確認一致。"""
    now = ta._t(now)
    out = df.parse(raw)
    _hold(now)
    _ticket_ok(ticket, "limits", out, _ctl_ver("limits"), now=now)
    try:
        was = limits()
    except Stop:
        was = {}
    t0 = time.monotonic()
    ta.verify_code(sub, code, "desk_code", now)
    with _LOCK:
        _ticket_ok(ticket, "limits", {k: v for k, v in out.items() if k != "since"}, _ctl_ver("limits"), now=_later(now, t0))      # 驗密碼的時候別處改過，這次就不算
        _room(out, now)
        # 可支配金額改變＝從現在重新累計虧損；只改其他欄位不會把已經虧掉的加回來
        out["since"] = was["since"] if was.get("budget") == out["budget"] else time.time_ns()
        _ctl_write("limits", out, sub)
        if limits() != out:
            raise Stop("ctl_broken", "儲存後讀回來的內容不一致，已停止新增委託，請重新設定。", 503)
    ta._notify(f"下單的資金設定已變更，可支配金額 {out['budget']:,} 元。不是你本人操作的話，請立刻到交易頁按「全部停止」。")
    return out


_stop_now = {"on": False}      # 按了全部停止、但資料庫還沒記下來：這個程序先停，直到資料庫記下或站主解除


def halted() -> bool:
    """全部停止中嗎。讀不到就當成停止。"""
    if _stop_now["on"]:
        return True
    try:
        return not ensure() or bool((_ctl_read("halt")[1] or {}).get("on"))
    except Exception:
        return True


def _void(note: str, now) -> tuple:
    """還沒送出的全部作廢。回（作廢幾筆, 按下前已經送出去的幾筆）。"""
    with _exclusive() as c:
        n = int(c.execute("UPDATE trading_orders SET state='declined', note=?, updated_at=? "
                          "WHERE state IN ('proposed','confirmed','reserved')", (note, ta._t(now))).rowcount or 0)
        return n, c.execute("SELECT COUNT(*) AS n FROM trading_orders WHERE state='sending'").fetchone()["n"]


def halt(sub: str, on: bool, code: str = "", now=None) -> int:
    """全部停止：立刻不再送出、模式回到只提醒、還沒送出的作廢。按下不用密碼，解除要。回傳作廢幾筆。
    停止與解除一次只做一個（_LOCK）：不然解除做到一半時按下停止，會被解除的最後一步清掉。"""
    if not on:
        ta.verify_code(sub, code, "desk_resume", now)
        with _LOCK:
            if (_quiet(lambda: _ctl_read("mode")[1]) or {}).get("m") != "notify":      # 按下時沒寫成的，解除前先補上
                _ctl_write("mode", {"m": "notify"}, sub)
            _void("全部停止", now)                 # 按下時資料庫寫不進去的，舊委託可能還在：先作廢才解除，作廢失敗就不解除
            _ctl_write("halt", {"on": 0}, sub)
            _stop_now["on"] = False
        ta._notify("已解除全部停止，下單方式仍是「只提醒」。")
        return 0
    _stop_now["on"] = True                        # 不等鎖，馬上停
    with _LOCK:
        _stop_now["on"] = True                    # 等鎖的時候剛好解除完成：再設一次
        saved = logged = False
        try:                                      # 先生效，再作廢排隊中的。任何一步寫不進去都不能變成「沒有停」
            logged = _ctl_write("halt", {"on": 1}, sub, stop=True)
            saved = True
            _stop_now["on"] = False               # 資料庫已記下，所有程序都看得到
            _ctl_write("mode", {"m": "notify"}, sub)
        except Exception as e:
            logger.error(f"[DESK] 全部停止沒有完整寫入：{type(e).__name__}")
            if not saved and sub != "system":
                raise Stop("halt_partial", "已先停止送出，但資料庫暫時寫不進去。請稍後再按一次全部停止，並直接到券商確認。", 503)
        n, fly = _void("全部停止", now)
    ta._notify(f"已按下全部停止：不再送出委託，還沒送出的 {n} 筆已作廢。" + (f"有 {fly} 筆在按下前已經送出，請到交易頁確認結果。" if fly else "")
               + "已經送到券商的不會自動撤單，請自行確認。" + ("" if logged else "稽核紀錄暫時寫不進去，停止仍然有效。"))
    return n


def _quiet(fn):
    try:
        return fn()
    except Exception:
        return None


# ───────── 委託 ─────────

_DOC = ("id", "req_key", "tday", "code", "side", "qty", "price_c", "src", "scene", "valid_until", "sid", "memo", "stop_c")
_INT = ("qty", "price_c", "valid_until", "stop_c")


def _doc_mac(o) -> str:
    return _mac("order", *[int(o[k]) if k in _INT else o[k] for k in _DOC])


def order(oid: str) -> dict:
    o = ta._one("SELECT * FROM trading_orders WHERE id=?", (str(oid)[:40],))
    if not o:
        raise Stop("no_order", "找不到這筆委託。", 404)
    if not same_text(str(o["mac"] or ""), _doc_mac(o)):
        raise Stop("tampered", "這筆委託的內容和建立時不同，不能使用。", 409)
    return o


def price_c(v) -> int:
    try:
        d = Decimal(str(v).replace(",", "").strip()) * 100
    except ArithmeticError:
        raise Stop("bad_price", "價格格式不對。", 400)
    if not d.is_finite() or d != d.to_integral_value() or not 1 <= d <= 10_000_000:
        raise Stop("bad_price", "價格要大於 0，最多兩位小數。", 400)
    return int(d)


def _js(raw) -> dict:
    """券商回報的內容；存壞了讀不出來當成沒有，畫面和其他委託照常，那一筆由逐筆核對擋下。"""
    try:
        v = json.loads(raw or "{}")
        return v if isinstance(v, dict) else {}
    except ValueError:
        return {}


def propose(code, side, qty, price, src="manual", scene="fill", req_key="", valid_until=0, now=None, sid="", memo="", stop_c=0, conn=None) -> dict:
    """建立一筆建議（還沒送出）。同一個 req_key 只會有一筆，重複呼叫回同一筆。"""
    now = ta._t(now)
    code = str(code or "").strip().upper()
    if not re.fullmatch(r"[0-9]{4,6}[A-Z]?", code):
        raise Stop("bad_code", "股票代號不對。", 400)
    if _real():
        scene = "live"
    if side not in ("buy", "sell") or scene not in _scenes():
        raise Stop("bad_side", "買賣別或練習情境不對。", 400)
    if not re.fullmatch(r"[0-9]{1,8}", str(qty)) or int(qty) < 1:
        raise Stop("bad_qty", "股數要是大於 0 的整數。", 400)
    if int(qty) > df.MAX_QTY:
        raise Stop("bad_qty", "一筆最多 499 張，請分開下。", 400)
    if int(qty) > df.LOT and int(qty) % df.LOT:
        raise Stop("bad_lot", f"整張和零股要分開下：先下 {int(qty) // df.LOT * df.LOT:,} 股，零股 {int(qty) % df.LOT} 股另外一筆。", 400)
    pc = price_c(price)
    if pc % df.tick(pc, code):
        raise Stop("bad_tick", f"這個價位的升降單位是 {df.tick(pc, code) / 100:g} 元，最接近的是 {df.align(pc, code) / 100:g} 或 {df.align(pc, code, True) / 100:g}。", 400)
    o = {"id": secrets.token_hex(8), "req_key": (req_key or "m:" + secrets.token_hex(12))[:80], "tday": _today(now), "code": code,
         "side": side, "qty": int(qty), "price_c": pc, "src": src[:20], "scene": scene,
         "valid_until": int(valid_until or now + MANUAL_TTL), "sid": str(sid)[:80], "memo": str(memo)[:80], "stop_c": int(stop_c)}
    sql = ("INSERT INTO trading_orders (id, req_key, tday, code, side, qty, price_c, src, scene, valid_until, sid, memo, stop_c, "
             "state, created_at, mac, broker, updated_at, seq) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,'proposed',?,?,?,?,?) ON CONFLICT (req_key) DO NOTHING")
    args = tuple(o[k] for k in _DOC) + (now, _doc_mac(o), _bk().NAME, now, time.time_ns())
    if conn is not None:
        conn.execute(sql, args)
        return o
    ta._exec(sql, args)
    return order(ta._one("SELECT id FROM trading_orders WHERE req_key=?", (o["req_key"],))["id"])


def _move(oid: str, frm, to: str, now, conn=None, **kv) -> bool:
    """狀態只能從 frm 改到 to；別人搶先改過就回 False。conn：在 _exclusive 裡面要用同一條連線。"""
    frm = (frm,) if isinstance(frm, str) else tuple(frm)
    if not set(kv) <= {"broker_no", "filled", "note", "done_at", "via", "fill_amt", "echo", "fee_c", "tax_c", "fee_by"}:
        raise ValueError("不能改的欄位")
    cols = "".join(f", {k}=?" for k in kv)
    q = f"UPDATE trading_orders SET state=?, updated_at=?{cols} WHERE id=? AND state IN ({','.join('?' * len(frm))})"
    a = (to, now, *kv.values(), oid, *frm)
    return (int(conn.execute(q, a).rowcount or 0) if conn is not None else ta._exec(q, a)) == 1


def book(now=None, since: int = 0) -> dict:
    """由實際成交金額算出持有股數、成本與已實現損益（分）：今天的，以及 since（奈秒）之後累計的。都含估計手續費與稅。"""
    pos, day_pnl, sum_pnl, day, short, lots, ends = {}, 0, 0, _today(now), [], {}, []
    with _conn() as c:
        rows = [dict(r) for r in c.execute("SELECT id, code, side, qty, filled, price_c, fill_amt, echo, tday, done_at, sid, stop_c, fee_c, tax_c FROM trading_orders WHERE filled > 0 "
                                           "AND broker=? ORDER BY done_at, id", (_bk().NAME,)).fetchall()]
    for r in rows:
        e = _js(r["echo"])
        code, side = (e["code"], e["side"]) if e.get("ok") else (r["code"], r["side"])      # 站主確認過「以券商為準」的，用券商的內容記帳
        q, cost = pos.get(code, (0, 0))
        n = int(r["filled"])
        amt, lot = int(r["fill_amt"] or 0) or n * int(r["price_c"]), max(n, int(r["qty"]))      # 手續費低消看整筆委託的股數，分幾次成交都只算一次
        paid = int(r["fee_c"]) if r["fee_c"] is not None else df.fee(amt, lot)      # 成交當時記下的（券商有回報就是實際的），之後改手續費設定不會動到舊帳
        if side == "buy":
            pos[code] = (q + n, cost + amt + paid)
            lots.setdefault(code, []).append([r["sid"] or "", n, r["tday"], int(r["stop_c"] or 0)])
        else:
            if n > q:            # 賣出比持有的多：帳有問題，不能讓負的成本變成可以用的錢
                short.append(code)
            out = round(cost * min(n, q) / q) if q else 0          # 賣掉的部分攤到多少成本：只取整一次，損益和剩餘成本用同一個數
            due = int(r["tax_c"]) if r["tax_c"] is not None else df.tax(amt, code, r["tday"])
            p = min(amt - paid - due - out, 0 if n > q else amt)
            ends.append({"id": r["id"], "code": code, "qty": n, "day": r["tday"], "cost": out, "got": amt - paid - due, "pnl": p})
            day_pnl += p if r["tday"] == day else 0
            sum_pnl += p if int(r["done_at"] or 0) >= since else 0
            pos[code] = (max(0, q - n), cost - out)
            left = n                 # 沖掉哪一批：指名訊號的先沖那一批，其餘從最早買的開始（站主自己賣的也會沖到訊號買的）
            for x in sorted(lots.get(code, []), key=lambda x: 0 if r["sid"] and x[0] == r["sid"] else 1):
                cut = min(left, x[1])
                x[1], left = x[1] - cut, left - cut
    return {"pos": {k: v for k, v in pos.items() if v[0]}, "day_pnl": day_pnl, "sum_pnl": sum_pnl, "short": short, "lots": lots, "ends": ends}


def used(now=None, via: str = "", skip: str = "", fp: tuple = df.STD) -> dict:
    """skip：不算這一筆（送出前最後檢查時，它自己已經占了額度）。今天買進已用掉的筆數與金額（分，含估計手續費）。撤單、退回只算真的成交的部分；結果不明的照全額算。賣出不占額度。"""
    with _conn() as c:
        rows = [dict(r) for r in c.execute("SELECT qty, filled, fill_amt, price_c, state FROM trading_orders WHERE tday=? AND side='buy' AND (via=? OR ?='') AND id<>? AND state IN "
                                           "('reserved','sending','unknown','accepted','partial','filled','cancelled','rejected')",
                                           (_today(now), via, via, skip)).fetchall()]
    amt = 0
    for r in rows:
        n, p = int(r["filled"] or 0), int(r["price_c"])
        full = r["state"] not in ("cancelled", "rejected")
        a = max(int(r["qty"]) * p, int(r["fill_amt"] or 0)) if full else int(r["fill_amt"] or 0) or n * p
        amt += a + df.fee(a, max(n, int(r["qty"])), fp) if a else 0
    return {"count": len(rows), "amount": amt}


def money(now, lim: dict, skip: str = "") -> dict:
    """可支配金額用到哪裡（分）：持股成本＋買進中＋設定後累計虧損＋剩下的。獲利不會自動加進可支配金額。"""
    b, fp = book(now, int(lim.get("since") or 0)), df.plan_of(lim)
    with _conn() as c:
        rows = [dict(r) for r in c.execute("SELECT code, qty, filled, fill_amt, price_c, state, fee_c FROM trading_orders WHERE side='buy' AND id<>? AND state IN "
                                           "('proposed','reserved','sending','unknown','accepted','partial')", (skip,)).fetchall()]      # 保留額度那一刻起才占用（在 _exclusive 裡面做）
    going = wait = nwait = 0
    top = max(lim[k]["per_order"] for k in df.MODES) * 100
    codes = set(b["pos"])
    for r in rows:
        got = int(r["fill_amt"] or 0)
        a = max(0, df.cost(int(r["qty"]), int(r["price_c"]), fp) - (got + (int(r["fee_c"]) if r["fee_c"] is not None else df.fee(got, int(r["qty"]), fp)) if got else 0))      # 整筆要準備的，扣掉已經算進持股的
        if r["state"] == "proposed":
            if a <= top:                 # 超過單筆金額的建議送不出去，不替它保留額度
                wait, nwait = wait + a, nwait + 1
        else:
            going += a
            codes.add(r["code"])
    held, lost = sum(v[1] for v in b["pos"].values()), max(0, -b["sum_pnl"])
    return {"budget": lim["budget"] * 100, "held": held, "going": going, "lost": lost, "left": lim["budget"] * 100 - held - going - lost,
            "wait": wait, "nwait": nwait, "codes": codes, "pos": b["pos"], "day_pnl": b["day_pnl"]}


def _gate(o: dict, now, auto: bool, look: bool = False) -> None:
    """送出前的逐項確認；不通過丟 Stop。任何一項讀不到也會丟例外＝不送。look：只是給畫面看（稽核用 60 秒內的結果）。
    金額上限只管買進；賣出是減少風險，只檢查有沒有這麼多股，不會被虧損上限或每日額度擋住。"""
    if not ta.enabled():
        raise Stop("config", "交易設定不完整。", 503)
    _hold(now)
    if not ta.audit_verify(cached=look).get("ok"):
        raise Stop("audit_broken", "稽核紀錄驗證不通過，停止新增委託。", 503)
    _clock()
    if halted():
        raise Stop("halted", "目前是全部停止。", 409)
    m = mode(now)
    if m == "notify" or (auto and m != "auto"):
        raise Stop("mode", "目前的下單方式不允許送出。", 409)
    if o["broker"] != _bk().NAME:
        raise Stop("broker", "這筆是接另一家券商時建立的，請重新建立。", 409)
    why = _bk_why()
    if why:
        raise Stop("broker", f"券商現在不能收單：{why}。", 503)
    _hours(now, "auto" if auto else "semi")
    if auto:
        _auto_ok()
    if now >= int(o["valid_until"]) or o["tday"] != _today(now):
        raise Stop("expired", "這筆建議已經逾期。", 409)
    lim = limits()
    if not lim:
        raise Stop("no_limits", "還沒設定可支配金額。", 409)
    if ta._one("SELECT 1 AS x FROM trading_orders WHERE state IN ('sending','unknown') AND id<>? LIMIT 1", (o["id"],)):
        raise Stop("unknown_open", "有一筆委託還在等結果或結果不明，確認前不新增委託。", 409)
    v = verified()
    if not v["ok"] or (_checking["on"] and not look):
        raise Stop("verify", "和券商核對不一致或讀不到券商資料，查清楚前不新增委託。", 409)
    if _today(v["at"]) != _today(now) and ta._one("SELECT 1 AS x FROM trading_orders WHERE via IS NOT NULL AND tday<? LIMIT 1", (_today(now),)):
        raise Stop("verify_old", "今天還沒和券商核對過，請先按「現在核對」。", 409)
    if book(now)["short"]:
        raise Stop("short", "帳上賣出比持有的多，請先和券商查清楚。", 409)
    q, pc = int(o["qty"]), int(o["price_c"])
    if o["side"] == "sell":
        with _conn() as c:
            sel = sum(int(r["qty"]) - int(r["filled"] or 0) for r in c.execute(
                f"SELECT qty, filled FROM trading_orders WHERE side='sell' AND code=? AND id<>? AND state IN ({','.join('?' * len(OPEN))})",
                (o["code"], o["id"], *OPEN)).fetchall())
        if q > book(now)["pos"].get(o["code"], (0, 0))[0] - sel:
            raise Stop("no_stock", "賣出股數超過持有股數。", 409)
        return
    if o["code"] not in lim["codes"] and not (lim["scope"] == "signals" and o["src"] == "signal"):
        raise Stop("not_listed", "不在可交易名單內。", 409)
    if o["sid"] and ta._one("SELECT 1 AS x FROM trading_orders WHERE sid=? AND side='buy' AND id<>? AND via IS NOT NULL AND (filled>0 OR state IN "
                            "('reserved','sending','unknown','accepted','partial')) LIMIT 1", (o["sid"], o["id"])):
        raise Stop("dup_signal", "這個訊號已經買過或正在買。", 409)
    if auto and o["src"] == "signal" and ta._one("SELECT 1 AS x FROM trading_orders WHERE code=? AND side='buy' AND id<>? AND tday=? AND broker=? AND src='signal' AND via IS NOT NULL AND (filled>0 OR state IN "
                        "('reserved','sending','unknown','accepted','partial')) LIMIT 1", (o["code"], o["id"], o["tday"], o["broker"])):
        raise Stop("dup_code", "今天已經依訊號買過這一檔，編號不同也不再自動買。", 409)
    if lim["lot"] == "whole" and q % df.LOT:
        raise Stop("whole", "你設定只買整張，這一筆是零股。", 409)
    via = "auto" if auto else "semi"
    fp = df.plan_of(lim)
    each, u, need, mo = lim[via], used(now, via, o["id"], fp), df.cost(q, pc, fp), money(now, lim, o["id"])
    if not each["per_order"]:
        raise Stop("no_limits", f"「{MODES[via]}」的金額是 0，沒有開放。", 409)
    if need > each["per_order"] * 100:
        raise Stop("per_order", "超過單筆金額上限。", 409)
    if u["count"] + 1 > each["day_count"]:
        raise Stop("day_count", "超過今天的筆數上限。", 409)
    if u["amount"] + need > each["day_amount"] * 100:
        raise Stop("day_amount", "超過今天的金額上限。", 409)
    if need > mo["left"]:
        raise Stop("budget", f"超過可支配金額，目前只剩 {max(0, mo['left']) // 100:,} 元。", 409)
    if o["code"] not in mo["codes"] and len(mo["codes"]) >= lim["max_pos"]:
        raise Stop("max_pos", f"已經持有或買進中 {len(mo['codes'])} 檔，達到上限。", 409)
    st = int(o["stop_c"] or 0)
    if st >= pc:
        raise Stop("bad_stop", "停損價要低於買進價。", 409)
    if (df.loss_at(q, pc, st, o["code"], fp) if st else need) > lim["risk"] * 100:      # 沒有停損價，最壞就是整筆賠光
        raise Stop("risk", "碰到停損時的虧損會超過每筆最多虧損。" if st else "沒有填停損價，最壞會賠掉整筆金額，超過每筆最多虧損。請填停損價或減少股數。", 409)
    if mo["day_pnl"] <= -lim["day_loss"] * 100:
        raise Stop("day_loss", "今天已實現虧損達到上限，不再買進。", 409)


def prepare(oid: str, mac: str, now=None) -> dict:
    """第一段：逐項檢查，算出這一筆送出後的影響，發一張綁住內容與設定版本的憑證。還沒有送出。"""
    now = ta._t(now)
    o = order(oid)
    if not same_text(str(mac or ""), o["mac"]):
        raise Stop("changed", "畫面上的內容不是最新的，請重新整理。", 409)
    if o["state"] != "proposed":
        raise Stop("state", f"這筆已經是「{STATES.get(o['state'], o['state'])}」。", 409)
    with _LOCK:                    # 檢查、試算、設定版本要是同一時刻的
        _gate(o, now, auto=False)
        mo, vers = money(now, limits(), oid), _vers()
    v, bill = safe()["semi"], _bill(o, mo, df.plan_of(limits()))
    twice = bool(v["big"] and o["side"] == "buy" and bill["total"] > v["big"])
    ttl = max(v["ticket"], 90) if twice else v["ticket"]          # 要兩組時，得等手機換下一組
    return {**bill, "ttl": ttl, "twice": twice, "ticket": _ticket("order", oid, o["mac"], *vers, now=now, exp=now + ttl)}


def _bill(o: dict, mo, fp: tuple) -> dict:
    """這一筆的完整帳單（元）：成交金額、手續費、稅、要付或實拿、損益兩平價、停損虧損。和送單檢查用同一套算法。"""
    q, pc, code, stop = int(o["qty"]), int(o["price_c"]), o["code"], int(o["stop_c"] or 0)
    amt, buy = q * pc, o["side"] == "buy"
    f, t, c = df.fee(amt, q, fp), 0 if buy else df.tax(amt, code), df.cost(q, pc, fp)
    out = {"code": code, "side": o["side"], "qty": q, "price": pc / 100, "amount": amt / 100, "fee": f / 100, "tax": t / 100, "stop": 0, "loss": 0,
           "total": (c if buy else amt - f - t) / 100, "tick": df.tick(pc, code) / 100, "left": None if mo is None else (mo["left"] - (c if buy else 0)) / 100}
    if buy:
        out["even"] = df.reach(q, c, 0, code, fp) / 100
        if 0 < stop < pc:
            risk = df.loss_at(q, pc, stop, code, fp)
            out.update(stop=stop / 100, loss=risk / 100, r1=df.reach(q, c, risk, code, fp) / 100, r2=df.reach(q, c, 2 * risk, code, fp) / 100)
    elif mo and code in mo["pos"]:
        have, cost = mo["pos"][code]
        out["pnl"] = (amt - f - t - round(cost * min(q, have) / have)) / 100
    return out


def revise(sub: str, oid: str, qty, price, now=None) -> dict:
    """改股數或價格：舊的作廢、建立一筆新的（來源、停損照舊）。每一筆的內容建立後都不能改，改了就是另一筆。"""
    now = ta._t(now)
    o = order(oid)
    if o["state"] != "proposed":
        raise Stop("state", "這筆已經不是待確認，不能修改。", 409)
    with _exclusive() as c:        # 作廢舊的和建立新的一起生效：不會有兩筆同時待確認，新的不合格舊的也照留
        if not _move(oid, "proposed", "declined", now, c, note="改成另一筆"):
            raise Stop("state", "這筆剛被處理過，請重新整理。", 409)
        new = propose(o["code"], o["side"], qty, price, o["src"], o["scene"], valid_until=int(o["valid_until"]), now=now, sid=o["sid"], memo=o["memo"], stop_c=int(o["stop_c"] or 0), conn=c)
    ta.audit("desk_revise", sub, result="ok", reason=new["id"])
    return order(new["id"])


def confirm(sub: str, oid: str, mac: str, code: str, ticket: str, now=None, pin: str = "") -> dict:
    """第二段：憑證要對得上剛才核對的那一份內容與當時的設定；動態密碼每一筆都要新的一組。"""
    now, t0 = ta._t(now), time.monotonic()
    o = order(oid)
    if not same_text(str(mac or ""), o["mac"]):
        raise Stop("changed", "畫面上的內容不是最新的，請重新整理。", 409)
    if o["state"] != "proposed":
        raise Stop("state", f"這筆已經是「{STATES.get(o['state'], o['state'])}」。", 409)
    if _real() and not re.fullmatch(r"[0-9]{6}", str(pin or "")):
        raise Stop("need_pin", "還要輸入執行端的 6 位數。", 400)
    with _LOCK:
        _gate(o, now, auto=False)      # 先檢查，不合格就不浪費一組動態密碼
        _ticket_ok(ticket, "order", oid, o["mac"], *_vers(), now=now)
        sf = safe()["semi"]
        need = sf["big"] and o["side"] == "buy" and df.cost(int(o["qty"]), int(o["price_c"]), _fp()) > sf["big"] * 100
    try:
        ta.verify_code(sub, code, "desk_order", now)
    except ta.Denied:
        _wrong["n"] += 1
        if _wrong["n"] >= sf["wrong"]:
            _wrong["n"] = 0
            _ctl_write("mode", {"m": "notify"}, "system")
            ta._notify(f"確認委託時連續輸錯 {sf['wrong']} 次 6 位數，已退回「只提醒」。不是你本人操作的話，請立刻按「全部停止」。")
        raise
    _wrong["n"] = 0
    if need and _half.pop(oid, "") != ticket:             # 大額：第一組過了先不送，等下一組
        _half.clear()
        _half[oid] = ticket
        return {"again": True}
    if not ta.audit("desk_confirm", sub, result="ok", reason=oid):
        raise Stop("audit_failed", "稽核紀錄寫不進去，沒有送出。", 503)
    if not _move(oid, "proposed", "confirmed", now):
        raise Stop("state", "這筆剛被處理過，請重新整理。", 409)
    return _send(oid, _later(now, t0), auto=False, ticket=ticket, pin=str(pin or ""))


def decline(sub: str, oid: str, now=None) -> dict:
    now = ta._t(now)
    if not _move(order(oid)["id"], ("proposed", "confirmed"), "declined", now):
        raise Stop("state", "這筆已經送出，不能取消；請用撤單。", 409)
    ta.audit("desk_decline", sub, result="ok", reason=oid)
    return order(oid)


def _send(oid: str, now, auto: bool, ticket: str = "", pin: str = "") -> dict:
    """已確認 → 保留額度 → 送出中 → 券商。每一步都先把狀態寫進資料庫再往下走；中途當掉，重啟後只會對帳、不會重送。
    真的送出前的最後一刻，在同一把鎖裡把全部條件重新檢查一遍（設定、額度、其他委託、期限、憑證都可能在這中間改變）。
    按下「全部停止」和這裡搶同一把鎖：停止先完成，這筆就不會送；這筆先變成「送出中」，停止的通知會說有一筆已經送出。"""
    t0 = time.monotonic()
    try:
        with _exclusive() as c:
            o = order(oid)
            _gate(o, _later(now, t0), auto)
            if not _move(oid, "confirmed", "reserved", now, c, via="auto" if auto else "semi"):
                raise Stop("state", "這筆已經被處理過。", 409)
        if not ta.audit("desk_send", "", result="try", reason=oid):
            raise Stop("audit_failed", "稽核紀錄寫不進去，沒有送出。", 503)
        with _exclusive() as c:
            at = _later(now, t0)
            _gate(order(oid), at, auto)
            if not auto:
                _ticket_ok(ticket, "order", oid, o["mac"], *_vers(), now=at)
            if not _move(oid, "reserved", "sending", now, c):
                raise Stop("state", "這筆剛被停止或作廢，沒有送出。", 409)
            _INFLIGHT.add(oid)
            _PASSED[o["req_key"]] = _vers()
    except Exception as e:
        _INFLIGHT.discard(oid)           # 寫入已生效、但收到的是錯誤：不能一直當成「送出中」，否則之後查不了也下不了單
        _move(oid, ("confirmed", "reserved"), "blocked", now, note=e.msg if isinstance(e, Stop) else "送出前檢查失敗")
        raise
    try:
        r = _bk().submit({**o, "pin": pin} if pin and _real() else o)
    except Exception as e:               # 逾時、斷線、任何錯誤都一樣：不知道有沒有送到
        if getattr(e, "why", ""):        # 券商端明確說「還沒交出去就作廢了」：確定沒送，不算結果不明
            _move(oid, "sending", "blocked", now, note=f"沒有送出：{e.why}"[:200])
            ta.audit("desk_result", "", result="not_sent", reason=oid)
            return order(oid)
        logger.warning(f"[DESK] 送出後沒有回覆：{type(e).__name__}")
        with _exclusive() as c:
            _move(oid, "sending", "unknown", now, c, note="送出後沒有收到券商回覆")
            _tell(c, {**o, "via": "auto" if auto else "semi"}, "unknown", 0, 0, 0, 0)
        al.kick()
        return order(oid)
    finally:
        _INFLIGHT.discard(oid)
        _PASSED.pop(o["req_key"], None)
    return _apply(oid, r, now)


def _diff(o: dict, r: dict) -> list:
    """券商記錄的內容和指令逐項比對；回不同的地方。"""
    out = []
    for k, n in (("code", "股票"), ("side", "買賣別"), ("qty", "股數"), ("price_c", "委託價")):
        if r.get(k) is not None and str(r[k]) != str(o[k]):
            show = (lambda v: f"{int(v) / 100:g}") if k == "price_c" else (lambda v: {"buy": "買進", "sell": "賣出"}.get(str(v), str(v)))
            out.append(f"{n}指令 {show(o[k])}、券商 {show(r[k])}")
    n, amt = int(r.get("filled") or 0), int(r.get("amt") or 0)
    if n and not amt:
        out.append("券商沒有給成交金額")
    if n > int(o["qty"]):
        out.append(f"成交 {n} 股，超過指令 {o['qty']} 股")
    elif amt and (amt > n * int(o["price_c"]) if o["side"] == "buy" else amt < n * int(o["price_c"])):
        out.append("成交價比委託價差")
    return out


def _apply(oid: str, r: dict, now, force: bool = False, note: str = "") -> dict:
    """套用券商的說法。成交股數只會往上加到券商說的數字，同一筆回報重複來不會重複算。
    券商記錄的內容和指令不同：不當成正常成交，標成結果不明並全部停止，等站主查清楚（force＝站主確認以券商為準）。
    先前判定「券商沒收到」、後來卻有回報（回得很晚）：一樣以券商說的為準，不能漏帳。"""
    with _exclusive() as c:            # 兩個回報同時進來也要一個一個比對、一個一個寫
        out, o, bad, first = _apply_in(c, oid, r, now, force, note)
    if out == "old":
        return o
    if out == "bad":
        if first:
            ta.audit("desk_result", "", result="mismatch", reason=oid)
            halt("system", True)
            ta._notify(f"{o['code']} 的券商記錄和指令不同，已自動全部停止。{'；'.join(bad)[:200]}。請到交易頁核對那一筆。（{_label(o)}）")
        return order(oid)
    al.kick()
    if o["state"] == "blocked" and first:
        ta._notify(f"{o['code']} 有一筆原本判定券商沒收到的委託，後來收到券商回報，已照回報更新。請到交易頁確認。（{_label(o)}）")
    ta.audit("desk_result", "", result=out, reason=oid)
    return order(oid)


def _apply_in(c, oid: str, r: dict, now, force: bool, note: str) -> tuple:
    """在同一筆交易裡讀、比、寫。回 (結果, 寫入前的委託, 不同的地方, 要不要通知)。"""
    st = r.get("status") if r.get("status") in ("accepted", "partial", "filled", "cancelled", "rejected") else "unknown"
    o = order(oid)
    if not force and r.get("v") and int(r["v"]) < int(_js(o["echo"]).get("v") or 0):
        return "old", o, [], False                       # 比已經記下的還舊的回報：不理會
    bad = [] if force else _diff(o, r)
    if not force and int(o["filled"] or 0) and (int(r.get("filled") or 0), int(r.get("amt") or 0)) < (int(o["filled"]), int(o["fill_amt"] or 0)) or (
            not force and int(o["filled"] or 0) == int(r.get("filled") or 0) and int(r.get("amt") or 0) > int(o["fill_amt"] or 0)):
        bad.append(f"成交從 {int(o['filled'])} 股、{int(o['fill_amt'] or 0) / 100:,.0f} 元，變成 {int(r.get('filled') or 0)} 股、{int(r.get('amt') or 0) / 100:,.0f} 元")
    echo = json.dumps({**{k: r.get(k) for k in ("code", "side", "qty", "price_c", "filled", "amt")}, **({"v": r["v"]} if r.get("v") else {}), **({"ok": 1} if force else {}), **({"man": 1} if r.get("man") else {})}, ensure_ascii=False)
    if bad:
        seen = str(o["note"] or "").startswith(DIFF)
        _move(oid, ("sending", "unknown", "accepted", "partial", "blocked"), "unknown", now, c, note=(DIFF + "：" + "；".join(bad))[:200], echo=echo,
              broker_no=str(r.get("no") or "")[:40] or None)
        return "bad", o, bad, not seen
    had, redo = int(o["filled"] or 0), force and bool(_js(o["echo"]).get("man"))      # redo：人工結案過的，整筆換成券商的記錄
    n = int(r.get("filled") or 0) if redo else max(had, int(r.get("filled") or 0)) if force else min(int(o["qty"]), max(had, int(r.get("filled") or 0)))
    amt = int(r.get("amt") or 0) or n * int(o["price_c"])
    side, code = (r["side"], r["code"]) if force and r.get("side") else (o["side"], o["code"])
    real = r.get("fee") is not None                  # 券商有給實際手續費就用實際的
    fee = int(r["fee"]) if real else df.fee(amt, max(n, int(o["qty"])), _fp()) if n else 0
    due = 0 if side == "buy" else int(r["tax"]) if r.get("tax") is not None else df.tax(amt, code, o["tday"]) if n else 0
    if n and not (real or n > had or force):         # 沒有新成交，也沒有實際費用：照原本記的
        fee, due, real = int(o["fee_c"] or 0), int(o["tax_c"] or 0), o["fee_by"] == "real"
    ok = _move(oid, ("sending", "unknown", "accepted", "partial", "blocked", *(("cancelled", "filled") if redo else ("cancelled",) if n > had else ())), st, now, c, broker_no=str(r.get("no") or "")[:40] or None,
               **({"fee_c": fee, "tax_c": due, "fee_by": "real" if real else "est"} if n or redo else {}), filled=n, note="站主向券商查證後結案" if r.get("man") else "以券商記錄為準" if force else note, echo=echo,
               **({"fill_amt": amt, **({} if had else {"done_at": time.time_ns()})} if n > had or redo else {}))      # 成交時間記第一次的：之後補成交，不會排到已經賣出的後面
    if ok and (st != o["state"] or n != had) and not r.get("told"):      # 執行端已經直接通知過站主的不再重複
        _tell(c, {**o, "side": side, "code": code, "broker_no": r.get("no") or o["broker_no"]}, st, n, amt, fee, due)
    return st, o, [], ok


def _fp() -> tuple:
    try:
        return df.plan_of(limits())
    except Stop:
        return df.STD


TELL = {"accepted": "券商已收單", "partial": "部分成交", "filled": "全部成交", "cancelled": "已撤單", "rejected": "券商退回", "unknown": "沒有收到券商回覆"}


def _route(via: str) -> str:
    try:
        return safe()["auto" if via == "auto" else "semi"]["route"]
    except Stop:
        return "both"


def _tell(c, o: dict, st: str, n: int, amt: int, fee: int, due: int) -> None:
    """委託有新結果：通知和狀態寫在同一筆交易裡，不會改了狀態卻漏掉通知。"""
    buy, name = o["side"] == "buy", NAMES.get(o["code"], "")
    what = f"{'買進' if buy else '賣出'} {o['code']} {name}".strip()
    q, px = int(o["qty"]), int(o["price_c"]) / 100
    rows = [f"委託 {q:,} 股，限價 {px:,.2f} 元"]
    if n:
        rows += [f"成交 {n:,} 股，均價 {amt / n / 100:,.2f} 元", f"成交金額 {amt / 100:,.0f} 元，手續費 {fee / 100:,.0f} 元" + ("" if buy else f"，證交稅 {due / 100:,.0f} 元"),
                 f"{'實付' if buy else '實收'} {(amt + fee if buy else amt - fee - due) / 100:,.0f} 元"]
    if st == "partial":
        rows.append(f"還有 {q - n:,} 股沒有成交")
    if st == "unknown":
        rows.append("不確定券商有沒有收到，已停止新增委託，不會自動重送。請到交易頁按「向券商查詢」。")
    if buy and n and int(o["stop_c"] or 0):
        rows.append(f"停損價 {int(o['stop_c']) / 100:,.2f} 元")
    rows.append(f"{'全自動' if o['via'] == 'auto' else '半自動'}送出，{_label(o)}" + (f"，單號 {o['broker_no']}" if o.get("broker_no") else ""))
    al.put(c, f"{o['id']}:{st}:{n}:{amt}", f"{TELL.get(st, st)}：{what}", "\n".join(rows), major=st == "unknown" or _route(o["via"]) == "both")


def accept(sub: str, oid: str, code: str, now=None) -> dict:
    """內容不一致的那一筆，站主向券商查證後確認「以券商記錄為準」：重新查一次、驗一組新的動態密碼，再照券商的內容記帳。"""
    now = ta._t(now)
    o = order(oid)
    if o["state"] != "unknown" or not str(o["note"] or "").startswith(DIFF):
        raise Stop("state", "這筆不是內容不一致的委託。", 409)
    try:
        r = _bk_of(o).query(o["req_key"])
    except Stop:
        raise
    except Exception:
        r = None
    if not r:
        raise Stop("no_reply", "現在查不到券商的記錄，稍後再試。", 503)
    ta.verify_code(sub, code, "desk_order", now)
    if not ta.audit("desk_accept", sub, result="ok", reason=oid):
        raise Stop("audit_failed", "稽核紀錄寫不進去，沒有變更。", 503)
    out = _apply(oid, r, now, force=True)
    verify(now)
    return out


def _by_broker(oid: str, r: dict, now) -> dict:
    """人工結案過的那一筆，券商的記錄後來出現：整筆換成券商的，內容和當初填的不同就告訴站主。"""
    was = order(oid)
    o = _apply(oid, r, now, force=True)
    if (int(was["filled"] or 0), int(was["fill_amt"] or 0)) != (int(o["filled"] or 0), int(o["fill_amt"] or 0)):
        ta._notify(f"{o['code']} 有一筆人工結案的委託，券商的記錄回來了，已改成券商的：成交 {int(o['filled'] or 0):,} 股、{int(o['fill_amt'] or 0) / 100:,.0f} 元"
                   f"（當初填 {int(was['filled'] or 0):,} 股、{int(was['fill_amt'] or 0) / 100:,.0f} 元）。")
    return o


def settle(sub: str, oid: str, filled: str, price: str, code: str, now=None) -> dict:
    """結果不明、券商端又一直查不到的最後出口：站主自己向券商查證，填實際成交股數與均價，驗一組新的 6 位數後結案。
    只記帳，不會重送。之後券商的記錄如果回來，會改成券商的（_by_broker）。"""
    now = ta._t(now)
    o = order(oid)
    if o["state"] not in ("unknown", "sending") or str(o["note"] or "").startswith(DIFF):
        raise Stop("state", "只有結果不明的委託才能人工結案。", 409)
    try:
        x = reconcile(oid, now)          # 能從券商查到就用查到的
        if x["state"] != "unknown":
            return x
    except Stop as e:
        if e.code == "busy":
            raise
    q, t = int(o["qty"]), str(filled or "").replace(",", "").strip()
    if not re.fullmatch(r"[0-9]{1,9}", t) or not int(o["filled"] or 0) <= int(t) <= q:
        raise Stop("bad_qty", f"實際成交股數要在 {int(o['filled'] or 0):,} 到 {q:,} 之間，沒有成交填 0。", 400)
    n, amt = int(t), 0
    if n:
        try:
            p = Decimal(str(price or "").replace(",", "").strip())
            amt = int((p * 100 * n).to_integral_value()) if p.is_finite() and 0 < p < 100_000 else 0
        except ArithmeticError:
            amt = 0
        if not amt:
            raise Stop("bad_price", "請填券商顯示的成交均價。", 400)
    r = {"code": o["code"], "side": o["side"], "qty": q, "price_c": int(o["price_c"]), "filled": n, "amt": amt, "status": "filled" if n == q else "cancelled", "no": o["broker_no"], "man": 1}
    bad = _diff(o, r)
    if bad:
        raise Stop("bad_price", "填的內容和這筆委託對不起來：" + "；".join(bad) + "。", 400)
    ta.verify_code(sub, code, "desk_order", now)
    if not ta.audit("desk_settle", sub, result="ok", reason=f"{oid}:{n}:{amt}"):
        raise Stop("audit_failed", "稽核紀錄寫不進去，沒有變更。", 503)
    out = _apply(oid, r, now, force=True)
    ta._notify(f"{o['code']} 結果不明的那一筆已由你人工結案：成交 {n:,} 股" + (f"、{amt / 100:,.0f} 元" if n else "") + "。不是你本人操作的話，請立刻按「全部停止」。")
    return out


# ───────── 逐筆核對：我方的每一筆 ↔ 券商的每一筆 ─────────

_VLOCK = threading.Lock()       # 同時只做一次核對
_checking = {"on": False}       # 核對進行中，或上一次沒有完整做完


def verified() -> dict:
    """最近一次核對結果；從沒核對過視為一致（還沒有任何委託）。"""
    v = _ctl_read("verify")[1] or {"ok": 1, "at": 0, "n": 0, "bad": []}
    if v.get("bk", broker_sim.NAME) != _bk().NAME:       # 換了券商：先和新的券商核對過一次才能送單
        return {"ok": 0, "at": 0, "n": 0, "bad": ["換了券商，還沒核對過"], "read": 1}
    return v


def verify(now=None) -> dict:
    """券商有、我們沒有；我們有、券商沒有；內容、狀態、成交股數或金額不同，都算不一致。不一致就全部停止並通知站主。
    從開始到完整比完之前都不准送單；雙方任何一邊讀不到，就維持不准。
    等券商回清單的那幾秒不拿 _LOCK：執行端的回報要靠它處理，拿著等會互相卡到逾時。"""
    with _VLOCK:
        return _verify(ta._t(now))


def _sent(broker: str) -> dict:
    with _conn() as c:
        return {r["req_key"]: dict(r) for r in c.execute("SELECT * FROM trading_orders WHERE via IS NOT NULL AND broker=?", (broker,)).fetchall()}


def _verify(now) -> dict:
    with _LOCK:
        _checking["on"] = True          # 從這裡到比完，_gate 都不放行新的送單
    bk, theirs = _bk(), None
    try:
        before = _sent(bk.NAME)          # 問券商之前就送出的：券商的清單裡一定要有
        theirs = {r["req_key"]: r for r in bk.orders() if not r.get("ext")}      # 站主自己在券商 App 下的單不歸這裡管
    except Exception as e:
        logger.warning(f"[DESK] 逐筆核對讀不到資料：{type(e).__name__}")
    with _LOCK:
        try:
            was = verified()
        except Stop:                     # 上次寫到一半：重新核對一次就能恢復
            was = {"ok": 0, "at": 0, "n": 0, "bad": [], "read": 1}
        try:
            ours = _sent(bk.NAME) if theirs is not None else None
        except Exception as e:
            ours = None
            logger.warning(f"[DESK] 逐筆核對讀不到資料：{type(e).__name__}")
        if ours is None:
            _ctl_write("verify", {"ok": 0, "at": was["at"], "n": was["n"], "bad": ["讀不到委託紀錄，這次沒有核對"], "read": 1, "bk": bk.NAME}, "system")      # 不沿用上一次的「一致」
            raise Stop("no_reply", "讀不到委託紀錄，這次沒有核對。", 503)
        bad = []
        for k, r in theirs.items():
            o = ours.get(k)
            if not o:
                bad.append(f"券商單號 {r['no']} 不是這裡送出的")
                continue
            e = _js(o["echo"])
            if r.get("v") and int(r["v"]) < int(e.get("v") or 0):
                continue                         # 清單拿到之後又有更新的回報：以較新的為準，不當成不一致
            if e.get("man"):
                o = _by_broker(o["id"], r, now)
                e = _js(o["echo"])
            if (o["state"] in ("blocked", "accepted", "partial") or o["state"] == "cancelled" and r["filled"] > int(o["filled"] or 0)) and not e.get("ok") and (o["state"], int(o["filled"] or 0), int(o["fill_amt"] or 0)) != (r["status"], r["filled"], r["amt"]):
                o = _apply(o["id"], r, now)            # 券商那邊有新進展：先更新再比
            # 站主確認過以券商為準的，拿當時確認的內容當基準；之後再變動一樣會抓到
            d = [f"{n}和確認時不同" for x, n in (("code", "股票"), ("side", "買賣別"), ("qty", "股數"), ("price_c", "委託價")) if r[x] != e.get(x)] if e.get("ok") else _diff(o, r)
            st, n = o["state"], int(o["filled"] or 0)
            if not d and st == "unknown" and str(o["note"] or "").startswith(DIFF):
                d = [str(o["note"])]
            if not d and st not in ("sending", "unknown") and (n, int(o["fill_amt"] or 0), st) != (r["filled"], r["amt"], r["status"]):
                d = [f"這裡是{STATES.get(st, st)} {n} 股，券商是{STATES.get(r['status'], r['status'])} {r['filled']} 股，或成交金額不同"]
            bad += [f"{o['code']}：{x}" for x in d]
        bad += [f"{o['code']}：這裡有紀錄，券商沒有這一筆" for k, o in before.items() if k not in theirs and (o["broker_no"] or int(o["filled"] or 0)) and not _js(o["echo"]).get("man")]
        v = {"ok": int(not bad), "at": now, "n": len(theirs), "bad": bad[:5], "bk": bk.NAME}
        _ctl_write("verify", v, "system")
        _checking["on"] = False
    if bad and (was["ok"] or was.get("read")):
        halt("system", True)
        ta._notify(f"和券商逐筆核對不一致（{len(bad)} 處），已自動全部停止。{'；'.join(bad[:3])}。請到交易頁查看。（{bk.LABEL}）")
    return v


def recon_brief() -> dict:
    """給站主驗收表的最少結果：有沒有一致、幾筆、幾處不同、什麼時候。不含股票、股數、金額與單號。"""
    v = verified()
    return {"s": "unk" if v.get("read") or not v.get("at") else "ok" if v["ok"] else "bad", "n": int(v.get("n") or 0), "bad": len(v.get("bad") or []), "at": int(v.get("at") or 0)}


def any_sent() -> bool:
    return bool(ta._one("SELECT 1 AS x FROM trading_orders WHERE via IS NOT NULL LIMIT 1"))


def tend(now=None) -> None:
    """每次排程先整理：逾期作廢、還沒結案的向券商查、前一天沒成交的收掉（委託只有當天有效）、再逐筆核對。"""
    now = ta._t(now)
    _lapse(now)
    expire(now)
    with _conn() as c:
        rows = [dict(r) for r in c.execute("SELECT id FROM trading_orders WHERE state IN ('sending','unknown','accepted','partial') ORDER BY seq").fetchall()]
    for r in rows:
        try:
            o = reconcile(r["id"], now)
        except Stop:
            continue
        if o["state"] in ("accepted", "partial") and o["tday"] < _today(now):
            try:
                _apply(o["id"], _bk_of(o).cancel(o["req_key"]) or {}, now, note="委託當天有效，收盤後失效")      # 券商確認撤掉才放掉額度和股數
            except Exception as e:
                logger.warning(f"[DESK] 前一天的委託還沒撤掉：{type(e).__name__}")
    verify(now)


def reconcile(oid: str, now=None) -> dict:
    """結果不明：拿同一個請求編號去問券商。查得到就照券商說的；券商明確說沒有這筆，才標成未送出。查不到回覆就維持不明。"""
    now = ta._t(now)
    o = order(oid)
    if o["state"] not in ("sending", "unknown", "accepted", "partial"):
        return o
    if oid in _INFLIGHT or (o["state"] == "sending" and now - int(o["updated_at"] or 0) < STUCK):
        raise Stop("busy", "這筆還在等券商回覆，請稍等 2 分鐘再查。", 409)
    bk = _bk_of(o)
    try:
        r = bk.query(o["req_key"])
    except Exception as e:
        logger.warning(f"[DESK] 對帳查詢失敗：{type(e).__name__}")
        raise Stop("no_reply", "券商沒有回覆，仍是結果不明，稍後再查。", 503)
    if r is None:
        try:
            gone = bk.void(o["req_key"])      # 請券商把這個編號作廢：就算有一個很慢的請求晚到，也不會再成立
        except Exception:
            gone = False
        if not gone:
            raise Stop("no_reply", "還不能確定券商不會再收到這筆，仍是結果不明，稍後再查。", 503)
        _move(oid, ("sending", "unknown"), "blocked", now, note="券商沒有收到這筆")
        ta.audit("desk_result", "", result="not_found", reason=oid)
        return order(oid)
    return _apply(oid, r, now)


def cancel(sub: str, oid: str, now=None) -> dict:
    now = ta._t(now)
    o = order(oid)
    if o["state"] not in ("accepted", "partial"):
        raise Stop("state", "這筆目前不能撤單。", 409)
    bk = _bk_of(o)
    ta.audit("desk_cancel", sub, result="try", reason=oid)
    try:
        r = bk.cancel(o["req_key"])
    except Exception:
        raise Stop("no_reply", "撤單後沒有收到回覆，請按「向券商查詢」確認。", 503)
    return _apply(oid, r or {}, now)


def expire(now=None) -> int:
    """逾期的建議作廢；保留額度後就中斷的（還沒送出）放掉額度。"""
    now = ta._t(now)
    ta._exec("UPDATE trading_orders SET state='blocked', note='送出前程式中斷', updated_at=? WHERE state IN ('confirmed','reserved') AND updated_at<=?",
             (now, now - STUCK))
    return ta._exec("UPDATE trading_orders SET state='expired', updated_at=? WHERE state='proposed' AND (valid_until<=? OR tday<>?)",
                    (now, now, _today(now)))


def _signals(now, today_only: bool = True):
    """正式訊號裡的買進（只讀已經定案的結果，不改任何判斷）：(進場日, 清單)，分數高的在前。today_only=False 時沒有今天的就拿最近一天的，只供試算。"""
    from state_store import store
    out = []
    for s in store.get_recent_signals(limit=60, days_back=14, strict=True):
        day, p, sl = str(s.get("target_session") or "")[:10], s.get("entry_price"), s.get("stop_loss")
        code = str(s.get("ticker") or "").split(".")[0]
        if s.get("direction") != "BUY" or not s.get("id") or not p or not re.fullmatch(r"[0-9]{4,6}[A-Z]?", code) or day > _today(now) or (day == _today(now) and s.get("status") != "active"):
            continue
        q = s.get("suggested_shares")
        NAMES[code] = s.get("name") or NAMES.get(code, "")
        out.append({"id": str(s["id"]), "code": code, "name": s.get("name") or "", "day": day, "price_c": df.align(round(float(p) * 100), code), "stop_c": round(float(sl or 0) * 100),
                    "score": float(s.get("score") or 0), "ref": int(q) if isinstance(q, (int, float)) and q >= 1 else 0})
    day = _today(now)
    if not today_only and out and not any(x["day"] == day for x in out):
        day = max(x["day"] for x in out)
    return day, sorted((x for x in out if x["day"] == day), key=lambda x: (-x["score"], x["id"]))


def _signals_safe(now):
    try:
        return (*_signals(now, False), "")
    except Exception as e:
        logger.warning(f"[DESK] 讀不到正式訊號：{type(e).__name__}")
        return _today(now), [], "正式訊號暫時無法讀取"


def plan(now, lim: dict, via: str, sigs: list) -> list:
    """依資金設定，把訊號逐檔換算成股數。前面的先用額度，後面的用剩下的；待確認的建議也先占住，所以全部加起來不會超過可支配金額。"""
    each = lim[via]
    if not each["per_order"]:
        return []
    fp = df.plan_of(lim)
    mo, u = money(now, lim), used(now, via, fp=fp)
    left, day, cnt = mo["left"] - mo["wait"], each["day_amount"] * 100 - u["amount"] - mo["wait"], each["day_count"] - u["count"] - mo["nwait"]
    codes, spent = set(mo["codes"]), {k: v[1] for k, v in mo["pos"].items()}
    with _conn() as c:
        done = {r["sid"]: r["state"] for r in c.execute("SELECT sid, state FROM trading_orders WHERE src='signal' AND tday=? ORDER BY seq", (_today(now),)).fetchall()}
    out = []
    for s in sigs:
        r = {"sid": s["id"], "code": s["code"], "name": s["name"], "price": s["price_c"] / 100, "stop": s["stop_c"] / 100, "ref": s["ref"], "qty": 0, "cost": 0, "loss": 0, "by": "", "why": "", "done": ""}
        out.append(r)
        if s["id"] in done:
            r["done"] = STATES.get(done[s["id"]], "")
            continue
        if lim["scope"] == "list" and s["code"] not in lim["codes"]:
            r["why"] = "不在可交易名單內"
        elif cnt <= 0:
            r["why"] = "今天的筆數用完"
        elif s["code"] not in codes and len(codes) >= lim["max_pos"]:
            r["why"] = f"已達最多 {lim['max_pos']} 檔"
        elif mo["day_pnl"] <= -lim["day_loss"] * 100:
            r["why"] = "今天虧損已達上限"
        else:
            z = df.size(s["code"], s["price_c"], s["stop_c"], [("單筆金額", each["per_order"] * 100), ("每檔平均額度", lim["budget"] * 100 // lim["max_pos"] - spent.get(s["code"], 0)),
                                                                ("可支配金額剩餘" + ("（已保留待確認的）" if mo["wait"] else ""), left), ("今天剩下的金額" + ("（已保留待確認的）" if mo["wait"] else ""), day)], lim["risk"] * 100, lim["lot"], fp)
            r.update(qty=z["qty"], cost=z["cost"] / 100, loss=z["loss"] / 100, by=z["by"], why=z["why"])
            if z["qty"]:
                left, day, cnt = left - z["cost"], day - z["cost"], cnt - 1
                codes.add(s["code"])
                spent[s["code"]] = spent.get(s["code"], 0) + z["cost"]
    return out


ENDS = {"stop": "碰到停損", "sl": "碰到停損", "timeout": "持有期滿", "expired": "持有期滿", "tp1": "到達目標 1", "tp2": "到達目標 2", "tp3": "到達目標 3", "unfilled": "策略判定當天沒有成交"}


def _prev_tday(now) -> str:
    from datetime import timedelta
    import freshness
    d = datetime.fromtimestamp(now, ta._TPE)
    for _ in range(20):
        d -= timedelta(days=1)
        if freshness.is_trading_day(d):
            return d.strftime("%Y-%m-%d")
    return ""


def _exits(now, lim) -> tuple:
    """依訊號買進、而那個訊號已經結案的持股：[(訊號, 代號, 股數, 限價（分）, 原因)]，以及沒辦法處理、要請站主看的。
    限價＝前一個交易日收盤往下讓幾 %（站主設定）；找不到前一個交易日的收盤就不猜價格。"""
    b, out, ask, prev = book(now), [], [], _prev_tday(now)
    have, held = {k: v[0] for k, v in b["pos"].items()}, {}
    for code, xs in b["lots"].items():
        for sid, n, *_ in xs:
            if sid and n > 0:
                held[(sid, code)] = held.get((sid, code), 0) + n
    held = [{"sid": k[0], "code": k[1], "n": n} for k, n in held.items()]
    for h in held:
        n = min(int(h["n"] or 0), have.get(h["code"], 0))
        if n <= 0:
            continue
        s = ta._one("SELECT ticker, status, result FROM signals WHERE id=?", (h["sid"],))
        if s and s["status"] == "active":
            continue
        bar = ta._one("SELECT close, bar_date FROM ohlcv_bars WHERE ticker=? AND tf_key='daily' ORDER BY bar_date DESC LIMIT 1", (s["ticker"],)) if s else None
        if not bar or str(bar["bar_date"])[:10] != prev or not bar["close"]:
            ask.append(f"{h['code']} 的訊號已結案，但找不到前一個交易日的收盤價" if s else f"{h['code']} 找不到原本的訊號")
            continue
        have[h["code"]] -= n
        px = df.align(round(float(bar["close"]) * 100) * (100 - lim["slip"]) // 100, h["code"])
        out.append((h["sid"], h["code"], n, px, ENDS.get(str(s["result"] or ""), "訊號已結案")))
    return out, ask


def _remind(now) -> None:
    """只提醒：每個交易日定案後傳一次今天的買進訊號，不建立任何委託。同一天只傳一次。"""
    v, sigs = safe()["notify"], _signals(now)[1]
    if not sigs:
        return
    rows = [f"{x['code']} {x['name']}：進場 {x['price_c'] / 100:,.2f}，停損 {x['stop_c'] / 100:,.2f}" for x in sigs[:20]] if v["detail"] == "full" else ["內容請到交易頁查看。"]
    al.send(f"今天有 {len(sigs)} 檔買進訊號", "\n".join(rows) + "\n\n下單方式是「只提醒」，沒有建立任何委託。", major=v["route"] == "both", key="day:" + _today(now))


def run_signals(now=None) -> dict:
    """排程（交易日 08:42、08:58，正式名單定案後）：先整理與核對，再依目前模式處理「訊號結案要賣的」和「今天要買的」。只提醒＝什麼都不建。"""
    now, t0 = ta._t(now), time.monotonic()
    out = {"mode": "off", "made": 0, "sent": 0, "stopped": 0, "sell": 0}
    if not ta.enabled() or not ensure():
        return out
    tend(now)
    out["mode"] = m = "notify" if halted() else mode(now)
    lim = limits()
    if m == "notify":
        _remind(now)
        return out
    if not lim:
        return out
    end = int(datetime.fromtimestamp(now, ta._TPE).replace(hour=13, minute=20, second=0).timestamp())
    skip = []
    today = _signals(now)[1]              # 先讀完要用的資料才開始送：讀不到就整次不送

    def make(*a, **k):
        try:
            send(propose(*a, valid_until=end, now=now, **k))
        except Stop as e:
            out["stopped"] += 1
            logger.info(f"[DESK] 沒有轉成建議：{e.code}")

    def send(o):
        if o["state"] != "proposed":
            return
        out["made"] += 1
        out["sell"] += o["side"] == "sell"
        if m == "auto" and _move(o["id"], "proposed", "confirmed", now):
            try:
                _send(o["id"], now + int(time.monotonic() - t0), auto=True)      # 用送出當下的時間檢查，不沿用開始時的
                out["sent"] += 1
            except Stop as e:
                out["stopped"] += 1
                logger.info(f"[DESK] 自動送出停止：{e.code}")

    sells, ask = _exits(now, lim)
    for sid, code, n, px, memo in sells:
        for q, tag in ((n // df.LOT * df.LOT, "b"), (n % df.LOT, "o")):          # 整張和零股分開兩筆
            if q:
                make(code, "sell", q, px / 100, "exit", req_key=f"x:{_today(now)}:{tag}:{sid[:60]}", sid=sid, memo=memo)
    if m == "auto":      # 半自動時留下的建議，切到全自動後照原本的內容送
        with _conn() as c:
            left = [r["id"] for r in c.execute("SELECT id FROM trading_orders WHERE src='signal' AND state='proposed' AND tday=? ORDER BY seq", (_today(now),)).fetchall()]
        for oid in left:
            send(order(oid))
    for s in today:           # 逐檔重新計算：前一檔送出後，下一檔才用剩下的金額算
        r = plan(now, lim, "auto" if m == "auto" else "semi", [s])
        if not r or r[0]["done"]:
            continue
        if not r[0]["qty"]:
            skip.append(f"{s['code']}：{r[0]['why']}")
            continue
        make(s["code"], "buy", r[0]["qty"], s["price_c"] / 100, "signal", req_key="s:" + s["id"][:70], sid=s["id"], memo=f"股數由「{r[0]['by']}」決定", stop_c=s["stop_c"])
    if out["made"] or ((skip or ask) and _first_today("skip", now)):
        ta._notify(f"今天的下單台：{out['made']} 筆建議" + (f"（其中賣出 {out['sell']} 筆）" if out["sell"] else "")
                   + (f"，自動送出 {out['sent']} 筆" if m == "auto" else "，等你到交易頁逐筆確認" if out["made"] else "")
                   + (f"，{out['stopped']} 筆沒有送出" if out["stopped"] else "") + f"（{_bk().LABEL}）。"
                   + ("沒有買進的：" + "；".join(skip[:5]) + "。" if skip else "") + ("要請你看一下：" + "；".join(ask[:5]) + "。" if ask else ""))
    return out


_told: dict = {}


def _first_today(k: str, now) -> bool:
    d = _today(now)
    return _told.get(k) != d and not _told.update({k: d})


# ───────── 畫面 ─────────

ACTS = {"unlock": "解鎖", "lock": "上鎖", "session_blocked": "換網路或裝置，自動上鎖", "recover": "用備援碼重設驗證器", "break_glass": "緊急重設驗證器",
        "enroll_start": "產生綁定金鑰", "enroll_confirm": "綁定驗證器", "lockout": "輸錯太多次，暫時鎖定", "hard_lock": "輸錯太多次，硬鎖",
        "desk_mode": "變更下單方式", "desk_limits": "變更資金設定", "desk_safe": "變更安全設定", "desk_halt": "全部停止開關", "desk_resume": "解除全部停止", "desk_order": "委託確認", "desk_code": "輸入 6 位數",
        "desk_confirm": "確認送出", "desk_decline": "取消建議", "desk_send": "送往券商", "desk_result": "券商回覆", "desk_cancel": "要求撤單",
        "desk_revise": "改股數或價格", "desk_accept": "確認以券商記錄為準", "desk_settle": "結果不明，人工結案", "desk_verify": "和券商逐筆核對"}
WHY = {"bad_code": "驗證碼不正確", "replay": "驗證碼重複使用"}


def _said(d: dict) -> str:
    r = str(d.get("result") or "")
    if r == "fail":
        return "失敗" + (f"，{WHY[d['reason']]}" if d.get("reason") in WHY else "")
    return {"ok": "", "try": "", "attempt": "送出備援碼", "not_found": "查無這筆，判定沒有收到", "mismatch": "內容和指令不同，自動全部停止"}.get(r, STATES.get(r, r))


def _log(limit=600) -> list:
    """最近的稽核紀錄（新到舊）：時間、動作、結果、委託編號。只有站主解鎖後看得到。"""
    with _conn() as c:
        rows = c.execute("SELECT n, at, action, detail FROM trading_audit ORDER BY n DESC LIMIT ?", (limit,)).fetchall()
    out = []
    for r in rows:
        d = json.loads(r["detail"] or "{}")
        ref = str(d.get("reason") or "")
        out.append({"n": int(r["n"]), "t": int(datetime.fromisoformat(r["at"]).timestamp()), "act": ACTS.get(r["action"], r["action"]),
                    "said": _said(d), "bad": d.get("result") == "fail" or r["action"] in ("lockout", "hard_lock", "session_blocked"),
                    "oid": ref if re.fullmatch(r"[0-9a-f]{16}", ref) and r["action"].startswith("desk_") else ""})
    return out


def checks(now, lim, m, stopped, us, mo) -> list:
    """送單前要全部成立的條件（和 _gate 同一套），逐項列出目前成不成立與原因。"""
    a = ta.audit_verify(cached=True)
    hold = ta.hold_left(now)
    wait = ta._one("SELECT COUNT(*) AS n FROM trading_orders WHERE state IN ('sending','unknown')")["n"]
    via = "auto" if m == "auto" else "semi"
    each, u = (lim or {}).get(via) or {}, us[via]
    quota = ("還沒設定" if not lim else f"{MODES[via]}的金額是 0" if not each["per_order"] else "可支配金額用完" if mo["left"] <= 0 else "今天的筆數用完" if u["count"] >= each["day_count"]
             else "今天的金額用完" if u["amount"] >= each["day_amount"] * 100 else "今天虧損達到上限" if mo["day_pnl"] <= -lim["day_loss"] * 100 else "")
    try:
        v = verified()
    except Stop:
        v = {"ok": 0, "bad": ["核對結果讀不到"]}
    recon = f"{wait} 筆結果不明" if wait else "" if v["ok"] else v["bad"][0] if v.get("read") and v["bad"] else "和券商核對不一致"
    return [{"k": k, "name": n, "ok": bool(ok), "note": note} for k, n, ok, note in (
        ("who", "本人", hold <= 0, f"驗證器剛重設，還要等 {-(-hold // 3600)} 小時" if hold > 0 else "已用 6 位數解鎖"),
        ("audit", "稽核", a.get("ok"), f"{a.get('rows', 0):,} 筆紀錄沒有中斷" if a.get("ok") else "紀錄對不上"),
        ("halt", "全部停止", not stopped, "停止中" if stopped else "沒有按下"),
        ("mode", "下單方式", m != "notify", MODES[m]),
        ("limits", "資金設定", lim, f"可支配 {lim['budget']:,} 元" if lim else "還沒設定"),
        ("quota", "可用額度", not quota, quota or f"還能用 {mo['left'] // 100:,} 元"),
        ("recon", "對帳", not recon, recon or "和券商一致"),
        ("broker", "券商", not _bk_why(), _bk_why() or _bk().LABEL))]


def _closes(codes) -> dict:
    """每檔最近一個已收盤交易日的收盤（分）與日期。盤中暫定的那一根不算。只當參考價，畫面一定標日期；不是盤中報價。"""
    codes, out = sorted({c for c in codes if c})[:80], {}
    if not codes:
        return out
    tk = [c + x for c in codes for x in (".TW", ".TWO")]
    with _conn() as c:
        rows = c.execute("SELECT b.ticker, b.close, b.bar_date FROM ohlcv_bars b JOIN (SELECT ticker, MAX(bar_date) AS d FROM ohlcv_bars WHERE tf_key='daily' AND COALESCE(is_final, 1)=1 "
                         f"AND ticker IN ({','.join('?' * len(tk))}) GROUP BY ticker) m ON b.ticker=m.ticker AND b.bar_date=m.d WHERE b.tf_key='daily'", tuple(tk)).fetchall()
    for r in rows:
        code, day = str(r["ticker"]).split(".")[0], str(r["bar_date"])[:10]
        if r["close"] and day > out.get(code, (0, ""))[1]:
            out[code] = (round(float(r["close"]) * 100), day)
    return out


def _settle_day(day: str) -> str:
    """交割日：成交日後第二個交易日。"""
    from datetime import timedelta
    import freshness
    d, n = datetime.strptime(day, "%Y-%m-%d").replace(hour=12, tzinfo=ta._TPE), 0
    for _ in range(30):
        d += timedelta(days=1)
        n += freshness.is_trading_day(d)
        if n == 2:
            return d.strftime("%Y-%m-%d")
    return ""


def _account(now, b: dict, fp: tuple) -> dict:
    """持股明細（損益兩平、以最近收盤估的損益、停損距離）、還沒交割的款項、已結束的交易。"""
    px, pos = _closes(b["pos"]), []
    for code, (q, c) in sorted(b["pos"].items()):
        lots = [x for x in b["lots"].get(code, []) if x[1] > 0]
        stop, (last, day) = max((x[3] for x in lots), default=0), px.get(code, (0, ""))
        r = {"code": code, "qty": q, "avg": round(c / q / 100, 2), "cost": c / 100, "even": df.reach(q, c, 0, code, fp) / 100, "stop": stop / 100,
             "since": min((x[2] for x in lots), default=""), "last": last / 100, "day": day, "pnl": None, "pct": None, "at_stop": (df.net(q, stop, code, fp) - c) / 100 if stop else None}
        if last:
            r["pnl"] = (df.net(q, last, code, fp) - c) / 100
            r["pct"] = round(r["pnl"] * 10000 / c, 2)
        pos.append(r)
    from datetime import timedelta
    day = _today(now)
    old = (datetime.strptime(day, "%Y-%m-%d") - timedelta(days=20)).strftime("%Y-%m-%d")      # 連假最長也在這個範圍內
    due: dict = {}
    with _conn() as c:
        rows = c.execute("SELECT side, tday, fill_amt, fee_c, tax_c FROM trading_orders WHERE filled>0 AND tday>=? AND broker=?", (old, _bk().NAME)).fetchall()
        tot = c.execute("SELECT COUNT(*) AS n, SUM(fill_amt) AS amt, SUM(fee_c) AS fee, SUM(tax_c) AS tax FROM trading_orders WHERE filled>0 AND broker=?", (_bk().NAME,)).fetchone()
    for r in rows:
        d = _settle_day(r["tday"])
        if d >= day:
            a, f, t = int(r["fill_amt"] or 0), int(r["fee_c"] or 0), int(r["tax_c"] or 0)
            due[d] = due.get(d, 0) + (-(a + f) if r["side"] == "buy" else a - f - t)
    ends = b["ends"]
    with _conn() as c:
        mon = [r["m"] for r in c.execute("SELECT DISTINCT SUBSTR(tday,1,7) AS m FROM trading_orders ORDER BY m DESC").fetchall()]
    return {"pos": pos, "months": _months(ends), "order_months": [m for m in mon if m], "due": [{"day": k, "amt": v / 100} for k, v in sorted(due.items())],
            "ends": [{**e, "cost": e["cost"] / 100, "got": e["got"] / 100, "pnl": e["pnl"] / 100} for e in reversed(ends[-40:])],
            "sum": {"n": int(tot["n"] or 0), "amt": int(tot["amt"] or 0) / 100, "fee": int(tot["fee"] or 0) / 100, "tax": int(tot["tax"] or 0) / 100,
                    "ends": len(ends), "win": sum(e["pnl"] > 0 for e in ends), "pnl": sum(e["pnl"] for e in ends) / 100}}


def _months(ends: list) -> list:
    """每個月已結束交易的筆數、獲利筆數、損益與累計（元）；沒有結束交易的月份不列。"""
    by, cum = {}, 0
    for e in ends:
        m = by.setdefault(str(e["day"])[:7], [0, 0, 0])
        m[0], m[1], m[2] = m[0] + 1, m[1] + (e["pnl"] > 0), m[2] + e["pnl"]
    out = []
    for k in sorted(by):
        cum += by[k][2]
        out.append({"m": k, "n": by[k][0], "win": by[k][1], "pnl": by[k][2] / 100, "cum": cum / 100})
    return out[::-1]


def past(month: str) -> dict:
    """某個月的全部委託（只讀）。最多 500 筆，超過會講明。"""
    if not re.fullmatch(r"20[0-9]{2}-(0[1-9]|1[0-2])", str(month or "")):
        raise Stop("bad_month", "月份不對。", 400)
    with _conn() as c:
        rows = [dict(r) for r in c.execute("SELECT code, side, qty, filled, price_c, fill_amt, fee_c, tax_c, state, tday, src, broker FROM trading_orders WHERE SUBSTR(tday,1,7)=? ORDER BY seq DESC LIMIT 501",
                                           (month,)).fetchall()]
    f = lambda r, k: int(r[k] or 0) / 100      # noqa: E731
    return {"month": month, "more": len(rows) > 500, "rows": [
        {"day": r["tday"], "code": r["code"], "side": r["side"], "qty": int(r["qty"]), "price": f(r, "price_c"), "filled": int(r["filled"] or 0), "amt": f(r, "fill_amt"),
         "cost": f(r, "fee_c") + f(r, "tax_c"), "label": STATES.get(r["state"], r["state"]), "src": r["src"], "other": r["broker"] != _bk().NAME} for r in rows[:500]]}


def bars(code: str, n: int = 90) -> dict:
    """下單票旁邊的日 K：最近 n 個交易日，開高低收量照存檔原樣，缺的日子不補。不是盤中報價。"""
    code = str(code or "").strip().upper()
    if not re.fullmatch(r"[0-9]{4,6}[A-Z]?", code):
        raise Stop("bad_code", "股票代號不對。", 400)
    got: dict = {}
    with _conn() as c:
        for x in (".TW", ".TWO"):
            r = c.execute("SELECT bar_date, open, high, low, close, volume, is_final FROM ohlcv_bars WHERE tf_key='daily' AND ticker=? ORDER BY bar_date DESC LIMIT ?", (code + x, n)).fetchall()
            got[x] = [dict(v) for v in r]
    rows = max(got.values(), key=lambda v: (str(v[0]["bar_date"]) if v else "", len(v)))
    ok = [r for r in rows if all(r[k] for k in ("open", "high", "low", "close"))]
    return {"code": code, "open": bool(ok) and ok[0]["is_final"] == 0, "bars": [[str(r["bar_date"])[:10], *(round(float(r[k]), 2) for k in ("open", "high", "low", "close")), int(r["volume"] or 0)] for r in reversed(ok)]}


def _last_close_day(now) -> str:
    """推算今天漲跌停要用的收盤日：前一個交易日；今天已經收盤定案（14:00 後）就是今天。查不到日曆回空字串，不推算。"""
    import freshness
    from data_fetcher import prev_trading_day
    t = datetime.fromtimestamp(now, ta._TPE)
    if (t.hour, t.minute) >= (14, 0) and freshness.is_trading_day(t):
        return t.strftime("%Y-%m-%d")
    return prev_trading_day(t) or ""


def _tax_hint(code: str) -> str:
    """ETN（02 開頭）、存託憑證（91 開頭）、不動產投資信託（01 開頭 T 結尾）的稅率和股票不同，還沒核對條文：照股票的稅率估，寫明以券商為準。"""
    return "這類商品的證交稅和股票不同，這裡先用股票稅率估算，實際以券商為準。" if re.fullmatch(r"02[0-9]{4}[A-Z]?|91[0-9]{2,4}|01[0-9]{3}T", code) else ""


def trial(code, side, qty, price, now=None, stop="") -> dict:
    """下單票邊填邊算：帳單、漲跌停範圍、在目前設定下最多能買幾股、現在送得出去嗎。不建立任何東西。"""
    now = ta._t(now)
    code = str(code or "").strip().upper()
    if not re.fullmatch(r"[0-9]{4,6}[A-Z]?", code):
        raise Stop("bad_code", "股票代號不對。", 400)
    lim = limits()
    fp, mo = df.plan_of(lim), money(now, lim) if lim else None
    ref, day = _closes([code]).get(code, (0, ""))
    lim_px = df.band(ref, code) if day and day == _last_close_day(now) else None      # 收盤不是最近一個交易日的，推不出今天的範圍
    out = {"code": code, "ref": ref / 100, "day": day, "band": [x / 100 for x in lim_px] if lim_px else None, "have": (mo["pos"] if mo else book(now)["pos"]).get(code, (0, 0))[0], "sig": None, "bill": None, "why": "", "hint": _tax_hint(code), "max": 0, "by": ""}
    sg = next((x for x in _signals_safe(now)[1] if x["code"] == code), None)
    if sg:
        out["sig"] = {"price": sg["price_c"] / 100, "stop": sg["stop_c"] / 100, "day": sg["day"]}
    if not str(price or "").strip():
        return out
    pc = price_c(price)
    out["tick"] = df.tick(pc, code) / 100
    if pc % df.tick(pc, code):
        out["why"] = f"這個價位的升降單位是 {out['tick']:g} 元"
        return out
    via = "semi"          # 下單票是站主自己下，一律照半自動的金額
    if mo and side == "buy" and lim[via]["per_order"]:
        u = used(now, via, fp=fp)
        by, cash = min((("單筆金額", lim[via]["per_order"] * 100), ("今天剩下的金額", lim[via]["day_amount"] * 100 - u["amount"]), ("可支配金額剩餘", mo["left"])), key=lambda x: x[1])
        out.update(max=df._top(lambda n: df.cost(n, pc, fp) <= cash, lim["lot"]), by=by)
    if re.fullmatch(r"[0-9]{1,8}", str(qty)) and 0 < int(qty) <= df.MAX_QTY:
        q = int(qty)
        o = {"id": "", "code": code, "side": side, "qty": q, "price_c": pc, "stop_c": price_c(stop) if side == "buy" and str(stop or "").strip() else 0, "sid": "", "src": "manual", "broker": _bk().NAME, "tday": _today(now), "valid_until": now + 60}
        out["bill"] = _bill(o, mo, fp)
        if lim_px and not lim_px[1] <= pc <= lim_px[0]:       # 只提醒不擋：除權息當天的參考價和前一天收盤不同
            out["hint"] = f"委託價超出 {day[5:].replace('-', '/')} 收盤推算的漲跌停範圍，請先核對今天的參考價。"
        if q > df.LOT and q % df.LOT:
            out["why"] = "整張和零股要分開下"
        else:
            try:
                _gate(o, now, auto=False, look=True)
            except Stop as e:
                out["why"] = e.msg
    return out


def _echo(r):
    """券商記錄的內容（給畫面並排比對）；還沒有回覆就是 None。"""
    e = _js(r["echo"])
    if not e or e.get("code") is None:
        return None
    return {"code": e["code"], "side": e["side"], "qty": e["qty"], "price": e["price_c"] / 100, "filled": e["filled"], "same": not _diff({**r}, e)}


def _safe_view() -> dict:
    try:
        return safe()
    except Stop:
        return ds.DEFAULT


def _exec_on() -> bool:
    """有沒有接執行端（只看行情與庫存也算）；畫面據此決定要不要去拿券商資料。"""
    import trading_bridge
    return trading_bridge.enabled()


def _link() -> list:
    import trading_bridge
    return trading_bridge.steps()


_LK = {"since": 0, "told": False}       # 執行端從什麼時候開始不能用、這一段有沒有通知過
LINK_WAIT = 180                         # 連續幾秒不能用才通知：網站重啟、家裡網路閃斷不算


def link_watch(now=None) -> str:
    """交易日 08:30～13:35 而且開著半自動或全自動：執行端連續 3 分鐘不能用就通知一次，恢復再通知一次。回通知的內容，沒有就是空字串。"""
    import freshness
    now = ta._t(now)
    d = datetime.fromtimestamp(now, ta._TPE)
    if not _exec_on() or not (8, 30) <= (d.hour, d.minute) < (13, 35) or not freshness.is_trading_day(d) or halted() or mode(now) == "notify":
        _LK.update(since=0, told=False)
        return ""
    why, msg = _bk_why(), ""
    if why:
        _LK["since"] = _LK["since"] or now
        if not _LK["told"] and now - _LK["since"] >= LINK_WAIT:
            _LK["told"] = True
            msg = (f"執行端已經 {int(now - _LK['since']) // 60} 分鐘不能用（{why}）。現在不會送出新的委託，也收不到成交回報。"
                   "已經送到券商的委託仍然有效，要取消或賣出請直接用券商的 App。")
    else:
        if _LK["told"]:
            msg = f"執行端已經恢復，中斷約 {max(1, int(now - _LK['since']) // 60)} 分鐘。請到交易頁看一次委託和持股。"
        _LK.update(since=0, told=False)
    if msg:
        ta._notify(msg)
    return msg


def view(now=None) -> dict:
    """交易頁要的全部內容（只有解鎖後的站主拿得到）。"""
    now = ta._t(now)
    expire(now)
    out = {"broker": _bk().LABEL, "real": _real(), "env": _env(), "exec": _exec_on(), "link": _link(), "halted": halted(), "mode": "notify", "modes": MODES, "scenes": _scenes(),
           "limits": {}, "problem": "", "until": 0, "now": now, "tday": _today(now), "ttl": MANUAL_TTL}
    try:
        out["mode"], out["limits"] = mode(now), limits()
        out["until"] = int((_ctl_read("mode")[1] or {}).get("until") or 0) if out["mode"] == "auto" else 0
        safe()
    except Stop as e:
        out["problem"] = e.msg
    out["paused"] = ""
    if out["mode"] == "auto" and not out["problem"]:
        try:
            _auto_ok()
        except Stop as e:
            out["paused"] = e.msg            # 全自動現在為什麼不送單，直接寫在最上面
    lim = out["limits"]
    us, b = {k: used(now, k, fp=df.plan_of(lim)) for k in df.MODES}, book(now)
    mo = money(now, lim) if lim else None
    out["used"] = {**{k: {"count": u["count"], "amount": u["amount"] / 100} for k, u in us.items()}, "pnl": b["day_pnl"] / 100}
    out["funds"] = {k: mo[k] / 100 for k in ("budget", "held", "going", "lost", "left", "wait")} if mo else None
    out["checks"] = checks(now, lim, out["mode"], out["halted"], us, mo)
    out["plan_day"], sigs, out["plan_err"] = _signals_safe(now)
    out["plan"] = plan(now, lim, "auto" if out["mode"] == "auto" else "semi", sigs) if lim else []
    try:
        out["verify"] = verified()
    except Stop as e:
        out["verify"] = {"ok": 0, "at": 0, "n": 0, "bad": [e.msg]}
    out.update(_account(now, b, df.plan_of(lim)))
    out["safe"], out["safe_names"] = _safe_view(), ds.NAMES
    out["alerts"], out["alert_on"], out["alert_wait"] = al.recent(), al.ready(), al.waiting()
    log = _log()
    trail: dict = {}
    for e in reversed(log):
        if e["oid"]:
            trail.setdefault(e["oid"], []).append({"t": e["t"], "act": e["act"], "said": e["said"]})
    out["log"] = log[:60]
    with _conn() as c:
        rows = [dict(r) for r in c.execute("SELECT * FROM trading_orders WHERE state IN ('proposed','confirmed','reserved','sending','unknown','accepted','partial') "
                                           "OR id IN (SELECT id FROM trading_orders ORDER BY seq DESC LIMIT 60) ORDER BY seq DESC").fetchall()]
    out["orders"] = []
    for r in rows:
        ok, why = same_text(str(r["mac"] or ""), _doc_mac(r)), ""
        if r["state"] == "proposed" and ok:
            try:
                _gate(r, now, auto=False, look=True)
            except Stop as e:
                why = e.msg
        out["orders"].append({
            "id": r["id"], "code": r["code"], "side": r["side"], "qty": int(r["qty"]), "price": int(r["price_c"]) / 100,
            "amount": int(r["qty"]) * int(r["price_c"]) / 100, "state": r["state"], "label": STATES.get(r["state"], r["state"]),
            "filled": int(r["filled"] or 0), "note": r["note"] or "", "src": r["src"], "mac": r["mac"], "tday": r["tday"], "why": why, "ok": ok,
            "made": int(r["created_at"] or 0), "upd": int(r["updated_at"] or 0), "until": int(r["valid_until"]), "no": r["broker_no"] or "",
            "avg": round(int(r["fill_amt"] or 0) / int(r["filled"]) / 100, 3) if r["filled"] else 0, "memo": r["memo"] or "", "stop": int(r["stop_c"] or 0) / 100,
            "via": MODES.get(r["via"] or "", ""), "echo": _echo(r), "fee": int(r["fee_c"] or 0) / 100, "tax": int(r["tax_c"] or 0) / 100, "fee_by": r["fee_by"] or "", "bad": r["state"] == "unknown" and str(r["note"] or "").startswith(DIFF),
            "left": max(0, int(r["valid_until"]) - now), "trail": trail.get(r["id"], [])})
    return out
