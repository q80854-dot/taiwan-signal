"""下單台（2026-12-31 站主要求：可以選「只提醒／半自動／全自動」；做好先不啟用，隨時能打開）。

目前只接模擬券商（broker_sim），不會產生真的委託。公開的網站程式不持有任何券商憑證；真的券商要由
獨立環境的程式連線，那一步需要站主另外同意，這個檔案沒有任何可以連到真券商的路徑。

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
import re
import secrets
import threading
import time
from contextlib import contextmanager
from datetime import datetime
from decimal import Decimal, InvalidOperation

import broker_sim
import trading_auth as ta

logger = logging.getLogger(__name__)
MODES = {"notify": "只提醒", "semi": "半自動", "auto": "全自動"}
RANK = {"notify": 0, "semi": 1, "auto": 2}
AUTO_DAYS = 7
MANUAL_TTL = 10 * 60
STATES = {"proposed": "待確認", "confirmed": "已確認", "reserved": "額度已保留", "sending": "送出中", "unknown": "結果不明，等待對帳",
          "accepted": "券商已收單", "partial": "部分成交", "filled": "全部成交", "cancelled": "已撤單", "rejected": "券商退回",
          "expired": "逾期作廢", "declined": "已取消", "blocked": "未送出"}
OPEN = ("reserved", "sending", "unknown", "accepted", "partial")      # 占用額度中
LIMIT_KEYS = ("per_order", "day_count", "day_amount", "day_loss")
LIMIT_MAX = {"per_order": 50_000_000, "day_count": 100, "day_amount": 200_000_000, "day_loss": 50_000_000}
STUCK = 120                 # 停在「送出中」超過這麼久，才可以判定當時的程式已經不在了
_LOCK = threading.RLock()
_INFLIGHT: set = set()      # 這個程式正在等券商回覆的委託
_ready = {"ok": False}

_DDL = """
    CREATE TABLE IF NOT EXISTS trading_ctl (k TEXT PRIMARY KEY, ver BIGINT, body TEXT, mac TEXT);
    CREATE TABLE IF NOT EXISTS trading_orders (
        id TEXT PRIMARY KEY, req_key TEXT UNIQUE, tday TEXT, code TEXT, side TEXT, qty BIGINT, price_c BIGINT, src TEXT,
        scene TEXT, state TEXT, created_at BIGINT, valid_until BIGINT, mac TEXT, broker TEXT, broker_no TEXT UNIQUE,
        filled BIGINT DEFAULT 0, note TEXT, updated_at BIGINT, seq BIGINT, done_at BIGINT
    );
    CREATE INDEX IF NOT EXISTS trading_orders_day ON trading_orders (tday, state);
"""


def ensure() -> bool:
    if _ready["ok"]:
        return True
    try:
        if not ta.ensure_tables():
            return False
        with _conn() as c:
            c.executescript(_DDL)
            c.execute("INSERT INTO trading_ctl (k, ver, body, mac) VALUES ('gate', 0, '', '') ON CONFLICT (k) DO NOTHING")
        broker_sim.ensure()
        _ready["ok"] = True
    except Exception as e:
        logger.error(f"order_desk 建表失敗：{type(e).__name__}")
    return _ready["ok"]


def _conn():
    return ta._store()._conn()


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
    if not hmac.compare_digest(str(r["mac"] or ""), _mac("ctl", k, int(r["ver"]), r["body"])) or seen != _tag(int(r["ver"]), r["body"]):
        raise Stop("ctl_broken", "設定和稽核紀錄對不上，已停止新增委託。", 503)
    return int(r["ver"]), json.loads(r["body"])


def _tag(ver: int, body: str) -> str:
    return f"v{ver}:{hashlib.sha256(body.encode()).hexdigest()[:16]}"


def _ctl_write(k: str, value: dict, sub: str) -> None:
    with _LOCK:
        r = ta._one("SELECT ver FROM trading_ctl WHERE k=?", (k,))
        last = ta._one("SELECT detail FROM trading_audit WHERE action=? ORDER BY n DESC LIMIT 1", ("desk_" + k,))
        seen = json.loads(last["detail"]).get("reason", "v0:") if last else "v0:"
        ver = max(int(r["ver"]) if r else 0, int(seen[1:].split(":")[0] or 0)) + 1
        body = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        if not ta.audit("desk_" + k, sub, result="ok", reason=_tag(ver, body)):      # 先留紀錄；寫不進去就不改
            raise Stop("audit_failed", "稽核紀錄寫不進去，設定沒有變更。", 503)
        ta._exec("INSERT INTO trading_ctl (k, ver, body, mac) VALUES (?,?,?,?) "
                 "ON CONFLICT (k) DO UPDATE SET ver=excluded.ver, body=excluded.body, mac=excluded.mac",
                 (k, ver, body, _mac("ctl", k, ver, body)))


def mode(now=None) -> str:
    """目前實際生效的模式。沒設定過、授權過期都是只提醒；設定壞掉丟 Stop。"""
    v = _ctl_read("mode")[1] or {}
    m = v.get("m") if v.get("m") in MODES else "notify"
    if m == "auto" and ta._t(now) >= int(v.get("until") or 0):
        return "notify"
    return m


def set_mode(sub: str, m: str, code: str = "", now=None) -> str:
    """調高要一組新的動態密碼；調低（含設定壞掉時改回只提醒）不用。"""
    if m not in MODES:
        raise Stop("bad_mode", "沒有這個模式。", 400)
    try:
        cur = mode(now)
    except Stop:
        cur = "notify"
    if RANK[m] > RANK[cur] or m == "auto":       # 全自動每次延長都要重新驗證，不能一直自己續下去
        _hold(now)
        if halted():
            raise Stop("halted", "目前是全部停止，請先解除。", 409)
        if not limits():
            raise Stop("no_limits", "請先設定上限與可交易名單。", 409)
        ta.verify_code(sub, code, "desk_mode", now)
    _ctl_write("mode", {"m": m, **({"until": ta._t(now) + AUTO_DAYS * 86400} if m == "auto" else {})}, sub)
    ta._notify(f"下單方式已改成「{MODES[m]}」（目前接的是模擬券商）。不是你本人操作的話，請立刻到交易頁按「全部停止」。")
    return m


def _hold(now) -> None:
    left = ta.hold_left(now)
    if left > 0:
        raise Stop("hold", f"驗證器剛重設過，{-(-left // 3600)} 小時內只能查看和停止，不能調高權限或送單。", 409)


def limits() -> dict:
    """上限與名單；沒設定回 {}。沒有預設值：要多少由站主自己決定。"""
    return _ctl_read("limits")[1] or {}


def set_limits(sub: str, raw: dict, code: str, now=None) -> dict:
    out = {}
    for k in LIMIT_KEYS:
        try:
            v = int(str(raw.get(k, "")).replace(",", "").strip())
        except ValueError:
            raise Stop("bad_limit", "四個上限都要填整數。", 400)
        if not 1 <= v <= LIMIT_MAX[k]:
            raise Stop("bad_limit", f"上限要在 1 到 {LIMIT_MAX[k]:,} 之間。", 400)
        out[k] = v
    if out["per_order"] > out["day_amount"]:
        raise Stop("bad_limit", "單筆金額不能大於每日金額。", 400)
    codes = sorted({c.upper() for c in re.split(r"[\s,，、]+", str(raw.get("codes") or "")) if c})
    if not codes or len(codes) > 200 or any(not re.fullmatch(r"[0-9]{4,6}[A-Z]?", c) for c in codes):
        raise Stop("bad_codes", "可交易名單要填 1 到 200 檔股票代號，用空白或逗號分開。", 400)
    out["codes"] = codes
    _hold(now)
    ta.verify_code(sub, code, "desk_limits", now)
    _ctl_write("limits", out, sub)
    ta._notify("下單上限或可交易名單已變更。不是你本人操作的話，請立刻到交易頁按「全部停止」。")
    return out


def halted() -> bool:
    """全部停止中嗎。讀不到就當成停止。"""
    try:
        return not ensure() or bool((_ctl_read("halt")[1] or {}).get("on"))
    except Exception:
        return True


def halt(sub: str, on: bool, code: str = "", now=None) -> int:
    """全部停止：立刻不再送出、模式回到只提醒、還沒送出的作廢。按下不用密碼，解除要。回傳作廢幾筆。"""
    if not on:
        ta.verify_code(sub, code, "desk_resume", now)
        _ctl_write("halt", {"on": 0}, sub)
        ta._notify("已解除全部停止，下單方式仍是「只提醒」。")
        return 0
    _ctl_write("halt", {"on": 1}, sub)            # 先生效，再作廢排隊中的
    _ctl_write("mode", {"m": "notify"}, sub)
    with _exclusive() as c:
        n = int(c.execute("UPDATE trading_orders SET state='declined', note='全部停止', updated_at=? "
                          "WHERE state IN ('proposed','confirmed','reserved')", (ta._t(now),)).rowcount or 0)
        fly = c.execute("SELECT COUNT(*) AS n FROM trading_orders WHERE state='sending'").fetchone()["n"]
    ta._notify(f"已按下全部停止：不再送出委託，還沒送出的 {n} 筆已作廢。" + (f"有 {fly} 筆在按下前已經送出，請到交易頁確認結果。" if fly else "")
               + "已經送到券商的不會自動撤單，請自行確認。")
    return n


# ───────── 委託 ─────────

_DOC = ("id", "req_key", "tday", "code", "side", "qty", "price_c", "src", "scene", "valid_until")


def _doc_mac(o) -> str:
    return _mac("order", *[o[k] if k not in ("qty", "price_c", "valid_until") else int(o[k]) for k in _DOC])


def order(oid: str) -> dict:
    o = ta._one("SELECT * FROM trading_orders WHERE id=?", (str(oid)[:40],))
    if not o:
        raise Stop("no_order", "找不到這筆委託。", 404)
    if not hmac.compare_digest(str(o["mac"] or ""), _doc_mac(o)):
        raise Stop("tampered", "這筆委託的內容和建立時不同，不能使用。", 409)
    return o


def price_c(v) -> int:
    try:
        d = Decimal(str(v).replace(",", "").strip()) * 100
    except InvalidOperation:
        raise Stop("bad_price", "價格格式不對。", 400)
    if not d.is_finite() or d != d.to_integral_value() or not 1 <= d <= 10_000_000:
        raise Stop("bad_price", "價格要大於 0，最多兩位小數。", 400)
    return int(d)


def propose(code, side, qty, price, src="manual", scene="fill", req_key="", valid_until=0, now=None) -> dict:
    """建立一筆建議（還沒送出）。同一個 req_key 只會有一筆，重複呼叫回同一筆。"""
    now = ta._t(now)
    code = str(code or "").strip().upper()
    if not re.fullmatch(r"[0-9]{4,6}[A-Z]?", code):
        raise Stop("bad_code", "股票代號不對。", 400)
    if side not in ("buy", "sell") or scene not in broker_sim.SCENES:
        raise Stop("bad_side", "買賣別或練習情境不對。", 400)
    if not re.fullmatch(r"[0-9]{1,8}", str(qty)) or int(qty) < 1:
        raise Stop("bad_qty", "股數要是大於 0 的整數。", 400)
    o = {"id": secrets.token_hex(8), "req_key": (req_key or "m:" + secrets.token_hex(12))[:80], "tday": _today(now), "code": code,
         "side": side, "qty": int(qty), "price_c": price_c(price), "src": src[:20], "scene": scene,
         "valid_until": int(valid_until or now + MANUAL_TTL)}
    ta._exec("INSERT INTO trading_orders (id, req_key, tday, code, side, qty, price_c, src, scene, valid_until, state, created_at, mac, "
             "broker, updated_at, seq) VALUES (?,?,?,?,?,?,?,?,?,?,'proposed',?,?,?,?,?) ON CONFLICT (req_key) DO NOTHING",
             tuple(o[k] for k in _DOC) + (now, _doc_mac(o), broker_sim.NAME, now, time.time_ns()))
    return order(ta._one("SELECT id FROM trading_orders WHERE req_key=?", (o["req_key"],))["id"])


def _move(oid: str, frm, to: str, now, conn=None, **kv) -> bool:
    """狀態只能從 frm 改到 to；別人搶先改過就回 False。conn：在 _exclusive 裡面要用同一條連線。"""
    frm = (frm,) if isinstance(frm, str) else tuple(frm)
    if not set(kv) <= {"broker_no", "filled", "note", "done_at"}:
        raise ValueError("不能改的欄位")
    cols = "".join(f", {k}=?" for k in kv)
    q = f"UPDATE trading_orders SET state=?, updated_at=?{cols} WHERE id=? AND state IN ({','.join('?' * len(frm))})"
    a = (to, now, *kv.values(), oid, *frm)
    return (int(conn.execute(q, a).rowcount or 0) if conn is not None else ta._exec(q, a)) == 1


def book(now=None) -> dict:
    """由成交紀錄算出持有股數、平均成本與今天已實現損益（分）。同一券商、不含手續費與稅。"""
    pos, pnl, day = {}, 0, _today(now)
    with _conn() as c:
        rows = [dict(r) for r in c.execute("SELECT code, side, filled, price_c, tday FROM trading_orders WHERE filled > 0 "
                                           "AND broker=? ORDER BY done_at, id", (broker_sim.NAME,)).fetchall()]
    for r in rows:
        q, cost = pos.get(r["code"], (0, 0))
        n, p = int(r["filled"]), int(r["price_c"])
        if r["side"] == "buy":
            pos[r["code"]] = (q + n, cost + n * p)
        else:
            out = round(cost * n / q) if q else n * p        # 賣掉的部分攤到多少成本：只取整一次，損益和剩餘成本用同一個數
            pnl += n * p - out if r["tday"] == day else 0
            pos[r["code"]] = (q - n, cost - out)
    return {"pos": {k: v for k, v in pos.items() if v[0]}, "day_pnl": pnl}


def used(now=None) -> dict:
    """今天已用掉的筆數與金額（分）。撤單、退回只算真的成交的部分；結果不明的照全額算。"""
    with _conn() as c:
        rows = [dict(r) for r in c.execute("SELECT qty, filled, price_c, state FROM trading_orders WHERE tday=? AND state IN "
                                           "('reserved','sending','unknown','accepted','partial','filled','cancelled','rejected')",
                                           (_today(now),)).fetchall()]
    amt = sum((int(r["filled"] or 0) if r["state"] in ("cancelled", "rejected") else int(r["qty"])) * int(r["price_c"]) for r in rows)
    return {"count": len(rows), "amount": amt}


def _gate(o: dict, now, auto: bool, look: bool = False) -> None:
    """送出前的逐項確認；不通過丟 Stop。任何一項讀不到也會丟例外＝不送。look：只是給畫面看（稽核用 60 秒內的結果）。"""
    if not ta.enabled():
        raise Stop("config", "交易設定不完整。", 503)
    _hold(now)
    if not ta.audit_verify(cached=look).get("ok"):
        raise Stop("audit_broken", "稽核紀錄驗證不通過，停止新增委託。", 503)
    if halted():
        raise Stop("halted", "目前是全部停止。", 409)
    m = mode(now)
    if m == "notify" or (auto and m != "auto"):
        raise Stop("mode", "目前的下單方式不允許送出。", 409)
    if o["broker"] != broker_sim.NAME:
        raise Stop("broker", "沒有可用的券商連線。", 503)
    if now >= int(o["valid_until"]) or o["tday"] != _today(now):
        raise Stop("expired", "這筆建議已經逾期。", 409)
    lim = limits()
    if not lim:
        raise Stop("no_limits", "還沒設定上限。", 409)
    if o["code"] not in lim["codes"]:
        raise Stop("not_listed", "不在可交易名單內。", 409)
    if ta._one("SELECT 1 AS x FROM trading_orders WHERE state IN ('sending','unknown') AND id<>? LIMIT 1", (o["id"],)):
        raise Stop("unknown_open", "有一筆委託結果不明，對帳完成前不新增委託。", 409)
    amt, u = int(o["qty"]) * int(o["price_c"]), used(now)
    if amt > lim["per_order"] * 100:
        raise Stop("per_order", "超過單筆金額上限。", 409)
    if u["count"] + 1 > lim["day_count"]:
        raise Stop("day_count", "超過今天的筆數上限。", 409)
    if u["amount"] + amt > lim["day_amount"] * 100:
        raise Stop("day_amount", "超過今天的金額上限。", 409)
    b = book(now)
    if b["day_pnl"] <= -lim["day_loss"] * 100:
        raise Stop("day_loss", "今天已實現虧損達到上限。", 409)
    if o["side"] == "sell":
        with _conn() as c:
            sel = sum(int(r["qty"]) - int(r["filled"] or 0) for r in c.execute(
                f"SELECT qty, filled FROM trading_orders WHERE side='sell' AND code=? AND id<>? AND state IN ({','.join('?' * len(OPEN))})",
                (o["code"], o["id"], *OPEN)).fetchall())
        if int(o["qty"]) > b["pos"].get(o["code"], (0, 0))[0] - sel:
            raise Stop("no_stock", "賣出股數超過持有股數。", 409)


def confirm(sub: str, oid: str, mac: str, code: str, now=None) -> dict:
    """站主逐筆確認：mac 是畫面上那一份內容的指紋，內容被改過就不成立；動態密碼每一筆都要新的一組。"""
    now = ta._t(now)
    o = order(oid)
    if not hmac.compare_digest(str(mac or ""), o["mac"]):
        raise Stop("changed", "畫面上的內容不是最新的，請重新整理。", 409)
    if o["state"] != "proposed":
        raise Stop("state", f"這筆已經是「{STATES.get(o['state'], o['state'])}」。", 409)
    with _LOCK:
        _gate(o, now, auto=False)      # 先檢查，不合格就不浪費一組動態密碼
    ta.verify_code(sub, code, "desk_order", now)
    if not ta.audit("desk_confirm", sub, result="ok", reason=oid):
        raise Stop("audit_failed", "稽核紀錄寫不進去，沒有送出。", 503)
    if not _move(oid, "proposed", "confirmed", now):
        raise Stop("state", "這筆剛被處理過，請重新整理。", 409)
    return _send(oid, now, auto=False)


def decline(sub: str, oid: str, now=None) -> dict:
    now = ta._t(now)
    if not _move(order(oid)["id"], ("proposed", "confirmed"), "declined", now):
        raise Stop("state", "這筆已經送出，不能取消；請用撤單。", 409)
    ta.audit("desk_decline", sub, result="ok", reason=oid)
    return order(oid)


def _send(oid: str, now, auto: bool) -> dict:
    """已確認 → 保留額度 → 送出中 → 券商。每一步都先把狀態寫進資料庫再往下走；中途當掉，重啟後只會對帳、不會重送。
    按下「全部停止」和這裡搶同一把鎖：停止先完成，這筆就不會送；這筆先變成「送出中」，停止的通知會說有一筆已經送出。"""
    try:
        with _exclusive() as c:
            o = order(oid)
            _gate(o, now, auto)
            if not _move(oid, "confirmed", "reserved", now, c):
                raise Stop("state", "這筆已經被處理過。", 409)
        if not ta.audit("desk_send", "", result="try", reason=oid):
            raise Stop("audit_failed", "稽核紀錄寫不進去，沒有送出。", 503)
        with _exclusive() as c:
            if halted() or mode(now) == "notify":
                raise Stop("halted", "剛剛被停止，沒有送出。", 409)
            if not _move(oid, "reserved", "sending", now, c):
                raise Stop("state", "這筆剛被停止或作廢，沒有送出。", 409)
            _INFLIGHT.add(oid)
    except Exception as e:
        _move(oid, ("confirmed", "reserved"), "blocked", now, note=e.msg if isinstance(e, Stop) else "送出前檢查失敗")
        raise
    try:
        r = broker_sim.submit(o)
    except Exception as e:               # 逾時、斷線、任何錯誤都一樣：不知道有沒有送到
        logger.warning(f"[DESK] 送出後沒有回覆：{type(e).__name__}")
        _move(oid, "sending", "unknown", now, note="送出後沒有收到券商回覆")
        ta._notify("有一筆委託送出後沒有收到券商回覆，已停止新增委託。請到交易頁按「向券商查詢」。（模擬券商）")
        return order(oid)
    finally:
        _INFLIGHT.discard(oid)
    return _apply(oid, r, now)


def _apply(oid: str, r: dict, now) -> dict:
    """套用券商的說法。成交股數只會往上加到券商說的數字，同一筆回報重複來不會重複算。
    先前判定「券商沒收到」、後來卻有回報（回得很晚）：一樣以券商說的為準，不能漏帳。"""
    st = r.get("status") if r.get("status") in ("accepted", "partial", "filled", "cancelled", "rejected") else "unknown"
    with _exclusive() as c:
        o = order(oid)
        n = min(int(o["qty"]), max(int(o["filled"] or 0), int(r.get("filled") or 0)))
        ok = _move(oid, ("sending", "unknown", "accepted", "partial", "blocked"), st, now, c, broker_no=str(r.get("no") or "")[:40] or None,
                   filled=n, note="", **({"done_at": time.time_ns()} if n > int(o["filled"] or 0) else {}))
    if o["state"] == "blocked" and ok:
        ta._notify("有一筆原本判定券商沒收到的委託，後來收到券商回報，已照回報更新。請到交易頁確認。（模擬券商）")
    ta.audit("desk_result", "", result=st, reason=oid)
    return order(oid)


def reconcile(oid: str, now=None) -> dict:
    """結果不明：拿同一個請求編號去問券商。查得到就照券商說的；券商明確說沒有這筆，才標成未送出。查不到回覆就維持不明。"""
    now = ta._t(now)
    o = order(oid)
    if o["state"] not in ("sending", "unknown", "accepted", "partial"):
        return o
    if oid in _INFLIGHT or (o["state"] == "sending" and now - int(o["updated_at"] or 0) < STUCK):
        raise Stop("busy", "這筆還在等券商回覆，請稍等 2 分鐘再查。", 409)
    try:
        r = broker_sim.query(o["req_key"])
    except Exception as e:
        logger.warning(f"[DESK] 對帳查詢失敗：{type(e).__name__}")
        raise Stop("no_reply", "券商沒有回覆，仍是結果不明，稍後再查。", 503)
    if r is None:
        _move(oid, ("sending", "unknown"), "blocked", now, note="券商沒有收到這筆")
        ta.audit("desk_result", "", result="not_found", reason=oid)
        return order(oid)
    return _apply(oid, r, now)


def cancel(sub: str, oid: str, now=None) -> dict:
    now = ta._t(now)
    o = order(oid)
    if o["state"] not in ("accepted", "partial"):
        raise Stop("state", "這筆目前不能撤單。", 409)
    ta.audit("desk_cancel", sub, result="try", reason=oid)
    try:
        r = broker_sim.cancel(o["req_key"])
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


def _signal_orders(now) -> list:
    """今天正式訊號裡的買進（只讀已經定案的結果，不改任何判斷）。"""
    from state_store import store
    out = []
    for s in store.get_recent_signals(limit=50, days_back=3, strict=True):
        q, p = s.get("suggested_shares"), s.get("entry_price")
        if str(s.get("target_session") or "")[:10] == _today(now) and s.get("status") == "active" and s.get("direction") == "BUY" and s.get("id") and isinstance(q, (int, float)) and q >= 1 and p:
            out.append({"id": str(s["id"]), "code": str(s.get("ticker") or "").split(".")[0], "qty": int(q), "price": round(float(p), 2)})
    return out


def run_signals(now=None) -> dict:
    """排程（交易日 08:40，正式名單定案後）：依目前模式處理今天的正式訊號。只提醒＝什麼都不建。"""
    now, t0 = ta._t(now), time.monotonic()
    out = {"mode": "off", "made": 0, "sent": 0, "stopped": 0}
    if not ta.enabled() or not ensure():
        return out
    expire(now)
    out["mode"] = m = "notify" if halted() else mode(now)
    if m == "notify":
        return out
    end = int(datetime.fromtimestamp(now, ta._TPE).replace(hour=13, minute=20, second=0).timestamp())
    for s in _signal_orders(now):
        try:
            o = propose(s["code"], "buy", s["qty"], s["price"], "signal", req_key="s:" + s["id"][:70], valid_until=end, now=now)
        except Stop as e:
            out["stopped"] += 1
            logger.info(f"[DESK] 訊號沒有轉成建議：{e.code}")
            continue
        if o["state"] != "proposed":
            continue
        out["made"] += 1
        if m == "auto" and _move(o["id"], "proposed", "confirmed", now):
            try:
                _send(o["id"], now + int(time.monotonic() - t0), auto=True)      # 用送出當下的時間檢查，不沿用開始時的
                out["sent"] += 1
            except Stop as e:
                out["stopped"] += 1
                logger.info(f"[DESK] 自動送出停止：{e.code}")
    if out["made"]:
        ta._notify(f"今天的正式訊號：{out['made']} 筆建議" + (f"，自動送出 {out['sent']} 筆" if m == "auto" else "，等你到交易頁逐筆確認")
                   + (f"，{out['stopped']} 筆沒有送出" if out["stopped"] else "") + "（模擬券商）。")
    return out


# ───────── 畫面 ─────────

ACTS = {"unlock": "解鎖", "lock": "上鎖", "session_blocked": "換網路或裝置，自動上鎖", "recover": "用備援碼重設驗證器", "break_glass": "緊急重設驗證器",
        "enroll_start": "產生綁定金鑰", "enroll_confirm": "綁定驗證器", "lockout": "輸錯太多次，暫時鎖定", "hard_lock": "輸錯太多次，硬鎖",
        "desk_mode": "變更下單方式", "desk_limits": "變更上限與名單", "desk_halt": "全部停止開關", "desk_resume": "解除全部停止", "desk_order": "委託確認",
        "desk_confirm": "確認送出", "desk_decline": "取消建議", "desk_send": "送往券商", "desk_result": "券商回覆", "desk_cancel": "要求撤單"}
WHY = {"bad_code": "驗證碼不正確", "replay": "驗證碼重複使用"}


def _said(d: dict) -> str:
    r = str(d.get("result") or "")
    if r == "fail":
        return "失敗" + (f"，{WHY[d['reason']]}" if d.get("reason") in WHY else "")
    return {"ok": "", "try": "", "attempt": "送出備援碼", "not_found": "查無這筆，判定沒有收到"}.get(r, STATES.get(r, r))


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


def checks(now, lim, m, stopped, u, pnl) -> list:
    """送單前要全部成立的條件（和 _gate 同一套），逐項列出目前成不成立與原因。"""
    a = ta.audit_verify(cached=True)
    hold = ta.hold_left(now)
    wait = ta._one("SELECT COUNT(*) AS n FROM trading_orders WHERE state IN ('sending','unknown')")["n"]
    quota = ("還沒設定" if not lim else "今天的筆數用完" if u["count"] >= lim["day_count"] else "今天的金額用完" if u["amount"] >= lim["day_amount"] * 100
             else "虧損達到上限" if pnl <= -lim["day_loss"] * 100 else "")
    return [{"k": k, "name": n, "ok": bool(ok), "note": note} for k, n, ok, note in (
        ("who", "本人", hold <= 0, f"驗證器剛重設，還要等 {-(-hold // 3600)} 小時" if hold > 0 else "已用 6 位數解鎖"),
        ("audit", "稽核", a.get("ok"), f"{a.get('rows', 0):,} 筆紀錄沒有中斷" if a.get("ok") else "紀錄對不上"),
        ("halt", "全部停止", not stopped, "停止中" if stopped else "沒有按下"),
        ("mode", "下單方式", m != "notify", MODES[m]),
        ("limits", "上限與名單", lim, f"{len(lim['codes'])} 檔可交易" if lim else "還沒設定"),
        ("quota", "今天額度", not quota, quota or "還有額度"),
        ("recon", "對帳", not wait, f"{wait} 筆結果不明" if wait else "沒有不明委託"),
        ("broker", "券商", True, broker_sim.LABEL))]


def view(now=None) -> dict:
    """交易頁要的全部內容（只有解鎖後的站主拿得到）。"""
    now = ta._t(now)
    expire(now)
    out = {"broker": broker_sim.LABEL, "real": False, "halted": halted(), "mode": "notify", "modes": MODES, "scenes": broker_sim.SCENES,
           "limits": {}, "problem": "", "until": 0, "now": now, "tday": _today(now), "ttl": MANUAL_TTL}
    try:
        out["mode"], out["limits"] = mode(now), limits()
        out["until"] = int((_ctl_read("mode")[1] or {}).get("until") or 0) if out["mode"] == "auto" else 0
    except Stop as e:
        out["problem"] = e.msg
    u, b = used(now), book(now)
    out["used"] = {"count": u["count"], "amount": u["amount"] / 100, "pnl": b["day_pnl"] / 100}
    out["checks"] = checks(now, out["limits"], out["mode"], out["halted"], u, b["day_pnl"])
    out["pos"] = [{"code": k, "qty": q, "avg": round(c / q / 100, 2), "cost": c / 100} for k, (q, c) in sorted(b["pos"].items())]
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
        ok, why = hmac.compare_digest(str(r["mac"] or ""), _doc_mac(r)), ""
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
            "left": max(0, int(r["valid_until"]) - now), "trail": trail.get(r["id"], [])})
    return out
