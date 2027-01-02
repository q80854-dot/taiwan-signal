"""券商執行端連線（2026-12-31）：網站只放指令、收回報；券商帳密、憑證、金鑰都不在這裡。

執行端在站主自己的電腦，每 1～2 秒用簽章過的請求來拿指令並交回結果（routes/trading_bridge.py）。執行端另有自己的上限、
停止開關與 6 位數驗證，這裡的任何內容都不能放寬它。沒有設定 TRADING_BRIDGE_KEY（至少 32 字元）＝整個功能不存在。

給下單流程用的方法和 broker_sim 相同：submit／query／orders／cancel／void，另有 watch／quote／health／account／pending／on_report。
- 送單指令只交給執行端一次。交出去後沒有回報＝結果不明（NoReply），只能 query 查，不會重送。
- 券商來的資料只給站主本人：只存在 trading_* 表，報價只放記憶體；不可給會員頁、掃描、告警或任何共用快取使用
  （tests/test_trading_bridge_1231.py 會擋住其他模組匯入本檔）。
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
from collections import deque
from datetime import datetime

import trading_auth as ta

logger = logging.getLogger(__name__)
# NAME、LABEL 依環境決定，見 __getattr__（12/31）：正式是 bridge、測試是 bridge-test。委託、持股、成本、可用金額和下單方式都按 NAME 分開，
# 練習的成交不會混進正式的帳；換環境等於換一家券商：退回「只提醒」，要重新核對、重新開啟。
_IDS = {"prod": ("bridge", "券商執行端"), "test": ("bridge-test", "執行端（測試環境）")}
PATH = "/bridge/sync"
SKEW = 60                    # 請求時間和網站時間最多差幾秒
BODY_MAX = 128 * 1024
ALIVE = 10                   # 超過幾秒沒有心跳＝沒有連線
MIN_VER = (1, 2, 0)          # 正式環境至少要這一版：這版起才有虧損與持有上限、改寬設定要確認
WAIT = 8.0                   # 一個指令最多等幾秒
ACCOUNT_STALE = 180
QUOTE_STALE = 10
WATCH_MAX = 40
WATCH_TTL = 600              # 超過這麼久沒有人看，就不再訂閱
ROWS_MAX = 500
STATUS = ("accepted", "partial", "filled", "cancelled", "rejected", "unknown")
FINAL = ("filled", "cancelled", "rejected")
_CODE = re.compile(r"[0-9]{4,6}[A-Z]?")
_KEY = re.compile(r"[\x21-\x7e]{1,80}")
_ready = {"ok": False}
_lock = threading.Lock()
_beat: dict = {}             # 最後一次心跳
_quotes: dict = {}           # 報價只放記憶體
_watch: dict = {}            # 代號 -> 到期時間
_fails: dict = {}
_pins: dict = {}             # req_key -> (6 位數, 到期)：半自動執行 PIN 只放記憶體，交出指令時才附上，不寫進資料庫
_clean = {"at": 0.0}
_cbs: list = []
_hand = None                  # 交出送單指令前的最後一次檢查


class NoReply(Exception):
    """沒有得到執行端或券商的回覆：不知道結果。"""


class NotSent(NoReply):
    """確定沒有送出（執行端沒連線、停止中等），why 是原因。"""
    def __init__(self, why: str):
        super().__init__(why)
        self.why = why


_DDL = """
    CREATE TABLE IF NOT EXISTS trading_bridge_cmd (
        id TEXT PRIMARY KEY, uniq TEXT UNIQUE, kind TEXT, req_key TEXT, body TEXT, state TEXT,
        made BIGINT, until_at BIGINT, taken_at BIGINT, done_at BIGINT, answer TEXT, mac TEXT
    );
    CREATE INDEX IF NOT EXISTS trading_bridge_cmd_state ON trading_bridge_cmd (state, made);
    CREATE TABLE IF NOT EXISTS trading_bridge_orders (
        req_key TEXT PRIMARY KEY, day TEXT, ver BIGINT, broker_no TEXT, status TEXT, code TEXT, side TEXT, qty BIGINT, price_c BIGINT,
        filled BIGINT, amt BIGINT, why TEXT, told_ver BIGINT, said TEXT, at BIGINT, env TEXT
    );
    CREATE TABLE IF NOT EXISTS trading_bridge_nonce (nonce TEXT PRIMARY KEY, at BIGINT);
    CREATE TABLE IF NOT EXISTS trading_bridge_kv (k TEXT PRIMARY KEY, body TEXT, at BIGINT);
"""


def _key() -> bytes:
    s = (os.environ.get("TRADING_BRIDGE_KEY") or "").strip()
    return s.encode() if len(s) >= 32 else b""


def enabled() -> bool:
    return bool(_key()) and ta.enabled()


def env() -> str:
    """站主在 Render 選的環境：TRADING_LIVE=1 正式、TRADING_LIVE=test 測試；其他一律不送單（用模擬券商）。"""
    return {"1": "prod", "test": "test"}.get((os.environ.get("TRADING_LIVE") or "").strip(), "")


def __getattr__(k: str):
    if k in ("NAME", "LABEL"):
        return _IDS[env() or "prod"][k == "LABEL"]
    raise AttributeError(k)


def _exec_env() -> str:
    """執行端回報它接的環境；沒說或不認得是空字串。國泰手動登錄（manual）只有持股紀錄，算正式。"""
    with _lock:
        e = (_beat.get("broker") or {}).get("env")
    return {"prod": "prod", "manual": "prod", "test": "test"}.get(e, "")


def _wrong_env() -> str:
    """網站選的環境和執行端接的不一樣：原因；空字串＝一樣，或網站還沒開放送單。"""
    want, got = env(), _exec_env()
    zh = {"prod": "正式環境", "test": "測試環境", "": "沒有說明環境的券商"}
    return f"網站設定是{zh[want]}，執行端接的是{zh[got]}" if want and got != want else ""


def _side() -> str:
    """現在要看哪一邊的紀錄。"""
    return env() or _exec_env() or "prod"


def _conn():
    return ta._store()._conn()


def ensure() -> bool:
    if not _ready["ok"]:
        try:
            with _conn() as c:
                c.executescript(_DDL)
            _add_env()
            _ready["ok"] = True
        except Exception as e:
            logger.error(f"trading_bridge 建表失敗：{type(e).__name__}")
    return _ready["ok"]


def _add_env() -> None:
    """12/31 早上建過的表沒有 env 欄位：補上，舊的算測試環境（還沒有接過正式券商）。"""
    import sys
    pg = getattr(sys.modules.get("state_store"), "USE_PG", False)
    try:
        with _conn() as c:
            c.execute("SELECT env FROM trading_bridge_orders WHERE 1=0").fetchall()
    except Exception:
        with _conn() as c:
            c.execute("ALTER TABLE trading_bridge_orders ADD COLUMN IF NOT EXISTS env TEXT" if pg else "ALTER TABLE trading_bridge_orders ADD COLUMN env TEXT")
            c.execute("UPDATE trading_bridge_orders SET env='test' WHERE env IS NULL")


def _today() -> str:
    return datetime.now(ta._TPE).strftime("%Y-%m-%d")


# ───────── 簽章 ─────────

def sign(way: str, ts, nonce: str, head: str, body: bytes) -> str:
    """way：req（執行端送來）或 resp（網站回覆）；head：請求是「方法 路徑」，回覆是狀態碼。"""
    msg = "\n".join(("ts-bridge-1", way, str(ts), nonce, head, hashlib.sha256(body).hexdigest()))
    return hmac.new(_key(), msg.encode(), hashlib.sha256).hexdigest()


def _cmd_mac(*parts, at_env=None) -> str:
    """佇列裡每個指令的簽章：只能改資料庫的人塞進來或改過內容的指令，不會交給執行端。排進來時的環境也算在內。"""
    return hmac.new(ta._subkey("bridge-cmd"), json.dumps([env() if at_env is None else at_env, *(str(x) for x in parts)], ensure_ascii=False).encode(), hashlib.sha256).hexdigest()


def throttled(src: str, now=None) -> bool:
    """這個來源 5 分鐘內失敗超過 20 次：先不處理。"""
    now = time.time() if now is None else now
    with _lock:
        q = _fails.get(src)
        while q and now - q[0] > 300:
            q.popleft()
        if q is not None and not q:
            _fails.pop(src)
        return bool(q) and len(q) >= 20


def failed(src: str) -> None:
    with _lock:
        if len(_fails) >= 2000:
            _fails.pop(next(iter(_fails)))
        _fails.setdefault(src, deque(maxlen=20)).append(time.time())


def fresh(ts: str, nonce: str, sig: str, now=None) -> bool:
    """讀內容之前先看格式與時間。"""
    now = time.time() if now is None else now
    return bool(re.fullmatch(r"[0-9]{10}", ts) and re.fullmatch(r"[0-9a-f]{32}", nonce) and re.fullmatch(r"[0-9a-f]{64}", sig) and abs(now - int(ts)) <= SKEW)


def accept(ts: str, nonce: str, sig: str, head: str, body: bytes, now=None) -> bool:
    """時間、簽章都對，而且這個編號沒有用過。"""
    now = time.time() if now is None else now
    if not fresh(ts, nonce, sig, now) or not hmac.compare_digest(sign("req", ts, nonce, head, body), sig):
        return False
    with _conn() as c:
        if now - _clean["at"] > 60:
            _clean["at"] = now
            c.execute("DELETE FROM trading_bridge_nonce WHERE at<?", (int(now) - SKEW * 5,))
        return int(c.execute("INSERT INTO trading_bridge_nonce (nonce, at) VALUES (?,?) ON CONFLICT (nonce) DO NOTHING", (nonce, int(now))).rowcount or 0) == 1


# ───────── 執行端來的內容：只收認得的欄位 ─────────

def _int(v, lo=0, hi=10 ** 13):
    return v if isinstance(v, int) and not isinstance(v, bool) and lo <= v <= hi else None


def _num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) and abs(v) < 1e13 else None


def _txt(v, n: int) -> str:
    """執行端已經遮蔽過；這裡再把像身分證號、長串數字的內容拿掉。"""
    return re.sub(r"[A-Za-z][12][0-9]{8}|[0-9]{7,}", "＊", str(v or ""))[:n]


def _row(r):
    """一筆委託的最新狀態；格式不對回 None。"""
    if not isinstance(r, dict) or not _KEY.fullmatch(str(r.get("req_key") or "")) or r.get("status") not in STATUS or r.get("side") not in ("buy", "sell") \
            or not _CODE.fullmatch(str(r.get("code") or "")) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", str(r.get("day") or "")):
        return None
    out = {k: _int(r.get(k)) for k in ("qty", "price_c", "filled", "amt", "v")}
    if None in out.values():
        return None
    no = str(r.get("no") or "")
    return {**out, "req_key": str(r["req_key"]), "status": r["status"], "side": r["side"], "code": str(r["code"]), "day": str(r["day"]),
            "no": no if re.fullmatch(r"[0-9A-Za-z:.-]{1,40}", no) else "", "why": _txt(r.get("why"), 120), "told_v": _int(r.get("told_v")) or 0, "ext": bool(r.get("ext"))}


def merge(old, new: dict) -> dict:
    """同一筆委託的兩份狀態合成一份：順序顛倒、重複、晚到都得到同一個結果；成交只增不減，結束後不會變回進行中。"""
    if not old:
        return dict(new)
    hi, lo = (new, old) if new["v"] >= old["v"] else (old, new)
    out = {**hi, "no": hi["no"] or lo["no"], "told_v": max(hi["told_v"], lo["told_v"])}
    if lo["filled"] > hi["filled"]:
        out.update(filled=lo["filled"], amt=lo["amt"])
    if lo["status"] in FINAL and hi["status"] not in FINAL:
        out["status"] = lo["status"]
    if out["filled"] and out["filled"] >= out["qty"]:
        out["status"] = "filled"
    elif out["filled"] and out["status"] in ("accepted", "rejected"):
        out["status"] = "partial"
    return out


def _db_row(r) -> dict:
    d = dict(r)
    return {"req_key": d["req_key"], "day": d["day"], "v": int(d["ver"]), "no": d["broker_no"] or "", "status": d["status"], "code": d["code"], "side": d["side"],
            "qty": int(d["qty"]), "price_c": int(d["price_c"]), "filled": int(d["filled"]), "amt": int(d["amt"]), "why": d["why"] or "", "told_v": int(d["told_ver"] or 0), "ext": False}


def _save(c, r: dict) -> dict:
    """存進資料庫；同時有兩個請求在存同一筆，也要合成同一個結果。"""
    for _ in range(5):
        cur = c.execute("SELECT * FROM trading_bridge_orders WHERE req_key=?", (r["req_key"],)).fetchone()
        m = merge(_db_row(cur) if cur else None, r)
        v = (m["day"], m["v"], m["no"], m["status"], m["code"], m["side"], m["qty"], m["price_c"], m["filled"], m["amt"], m["why"], m["told_v"], int(time.time()))
        if not cur:
            n = c.execute("INSERT INTO trading_bridge_orders (req_key, day, ver, broker_no, status, code, side, qty, price_c, filled, amt, why, told_ver, at, said, env) "
                          "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,'',?) ON CONFLICT (req_key) DO NOTHING", (m["req_key"], *v, _exec_env() or "test")).rowcount
        else:
            n = c.execute("UPDATE trading_bridge_orders SET day=?, ver=?, broker_no=?, status=?, code=?, side=?, qty=?, price_c=?, filled=?, amt=?, why=?, told_ver=?, at=? "
                          "WHERE req_key=? AND ver=? AND filled=? AND status=?", (*v, m["req_key"], cur["ver"], cur["filled"], cur["status"])).rowcount
        if n:
            return m
    raise RuntimeError("同一筆委託同時被更新")


def on_report(callback) -> None:
    """委託或成交有變化時立刻呼叫 callback(row)。row["told"]＝執行端已經自己通知過站主，不用再通知一次。
    callback 失敗、或回 False（例如那一筆還在送出中，先不處理）會在下一次連線（1～2 秒後）再呼叫一次，所以重複呼叫要沒有副作用。"""
    if callback not in _cbs:
        _cbs.append(callback)


def on_hand(check) -> None:
    """執行端來拿送單指令時先問 check(req_key)：回 False 或出錯就作廢，不交出去。"""
    global _hand
    _hand = check


def _hand_ok(req_key: str) -> bool:
    try:
        return _hand is None or bool(_hand(req_key))
    except Exception as e:
        logger.warning(f"[BRIDGE] 交出前檢查失敗，不交出：{type(e).__name__}")
        return False


def _tell() -> None:
    if not _cbs:
        return
    with _conn() as c:
        rows = [(_db_row(r), r["said"] or "") for r in c.execute("SELECT * FROM trading_bridge_orders WHERE env=? AND said<>status || ':' || filled || ':' || amt ORDER BY at LIMIT 20",
                                                                   (_side(),)).fetchall()]
    for r, was in rows:
        sig = f"{r['status']}:{r['filled']}:{r['amt']}"
        if ta._exec("UPDATE trading_bridge_orders SET said=? WHERE req_key=? AND said=?", (sig, r["req_key"], was)) != 1:
            continue
        try:
            if False in [cb({**r, "told": r["told_v"] >= r["v"]}) for cb in list(_cbs)]:
                ta._exec("UPDATE trading_bridge_orders SET said=? WHERE req_key=? AND said=?", (was, r["req_key"], sig))
        except Exception as e:
            logger.warning(f"[BRIDGE] 回報處理失敗，稍後再試：{type(e).__name__}")
            ta._exec("UPDATE trading_bridge_orders SET said=? WHERE req_key=? AND said=?", (was, r["req_key"], sig))


_POS = ("qty", "odd", "tradable", "odd_tradable", "cost", "gain", "loss")


def _account(a):
    """帳務快照：只留數字與代號；券商沒給的維持 None，不補值。"""
    if not isinstance(a, dict) or not _int(a.get("at"), 1):
        return None

    def lst(k, n, codes, nums, texts=()):
        if not isinstance(a.get(k), list):
            return None
        return [{**{x: str(p.get(x)) for x in codes if _CODE.fullmatch(str(p.get(x) or ""))}, **{x: _num(p.get(x)) for x in nums}, **{x: str(p.get(x) or "")[:10] for x in texts}}
                for p in a[k][:n] if isinstance(p, dict)]
    man = a.get("manual") if isinstance(a.get("manual"), dict) else None
    return {"at": a["at"], "cash": _num(a.get("cash")), "positions": lst("positions", 300, ("code",), _POS), "unrealized": lst("unrealized", 300, ("code",), _POS),
            "realized": lst("realized", 300, ("code",), ("qty", "pnl"), ("start", "end")), "settle": lst("settle", 10, (), ("amount",), ("day", "pay_day")),
            "missing": [str(x)[:20] for x in a.get("missing") or [] if isinstance(x, str)][:10],
            "manual": {"label": _txt(man.get("label"), 20), "at": _int(man.get("at")),
                       "positions": [{"code": str(p.get("code")), "qty": _num(p.get("qty")), "cost": _num(p.get("cost"))} for p in (man.get("positions") or [])[:300]
                                     if isinstance(p, dict) and _CODE.fullmatch(str(p.get("code") or ""))]} if man else None}


def _quote(q):
    if not isinstance(q, dict) or _num(q.get("at")) is None:
        return None
    book = lambda k: [[_num(x[0]), _num(x[1])] for x in q.get(k) or [] if isinstance(x, list) and len(x) == 2][:5] if isinstance(q.get(k), list) else None      # noqa: E731
    return {**{k: _num(q.get(k)) for k in ("at", "last", "open", "high", "low", "prev", "up", "down", "vol")}, "bids": book("bids"), "asks": book("asks"), "trial": bool(q.get("trial"))}


def sync(d: dict, ts: int, now=None) -> dict:
    """執行端的一次連線：收心跳、結果、回報、帳務、報價；交出新的指令。"""
    now = time.time() if now is None else now
    hb = d.get("beat") if isinstance(d.get("beat"), dict) else {}
    br = hb.get("broker") if isinstance(hb.get("broker"), dict) else {}
    rc = hb.get("recon") if isinstance(hb.get("recon"), dict) else {}
    acks, acct = [], _account(d.get("account"))
    with _conn() as c:
        keys = [r["req_key"] for r in c.execute("SELECT req_key FROM trading_bridge_cmd WHERE state='new' AND kind='submit' ORDER BY made, id LIMIT 20").fetchall()]
    ok = {k: _hand_ok(k) for k in keys}
    try:                                         # 要在交出指令之前讀：讀不到就不附，不能讓已經領走的指令跟著遺失
        point = ta.audit_point(d.get("audit"))
    except Exception as e:
        logger.warning(f"[BRIDGE] 稽核位置讀取失敗：{type(e).__name__}")
        point = None
    with _lock:
        _beat.clear()
        _beat.update(at=now, skew=round(now - ts, 1), ver=_txt(hb.get("ver"), 20), rtt=_num(hb.get("rtt")), halted=bool(hb.get("halted", True)), why=_txt(hb.get("why"), 120),
                     read_only=bool(hb.get("read_only", True)), auto_until=_int(hb.get("auto_until")) or 0, unknown=_int(hb.get("unknown")) or 0,
                     broker={"name": _txt(br.get("name"), 20), "label": _txt(br.get("label"), 40), "env": _txt(br.get("env"), 10), "ok": br.get("ok") is True},
                     recon={"ok": rc.get("ok") is True, "at": _int(rc.get("at")) or 0, "bad": [_txt(x, 120) for x in rc.get("bad") or []][:5]})
    if _wrong_env():                             # 接錯環境：不交指令，也不收它的結果、回報、帳務、報價（不回收到，執行端會留著）
        return {"now": now, "cmds": [], "acks": [], "watch": [], "audit": point}
    with _lock:
        codes = [k for k, t in _watch.items() if t > now]
        for k in [k for k in _quotes if k not in codes]:
            _quotes.pop(k)
        for k, q in (d.get("quotes") if isinstance(d.get("quotes"), dict) else {}).items():
            q = _quote(q)
            if q and k in codes and (k not in _quotes or q["at"] >= _quotes[k]["at"]):
                _quotes[k] = {**q, "got": now}
    with _conn() as c:
        for x in (d.get("results") if isinstance(d.get("results"), list) else [])[:50]:
            if isinstance(x, dict) and isinstance(x.get("id"), str):
                _answer(c, x, now)
                acks.append(x["id"])
        for x in (d.get("events") if isinstance(d.get("events"), list) else [])[:100]:
            if isinstance(x, dict) and isinstance(x.get("eid"), str):
                r = _row(x.get("row"))
                if r and not r["ext"]:
                    _save(c, r)
                elif not r:
                    logger.warning("[BRIDGE] 收到格式不對的回報，沒有採用")
                acks.append(x["eid"])
        if acct:
            c.execute("INSERT INTO trading_bridge_kv (k, body, at) VALUES (?,?,?) ON CONFLICT (k) DO UPDATE SET body=excluded.body, at=excluded.at WHERE trading_bridge_kv.at<=excluded.at",
                      ("account:" + _side(), json.dumps(acct, ensure_ascii=False), acct["at"]))
        c.execute("UPDATE trading_bridge_cmd SET state='expired', body='' WHERE state='new' AND until_at<=?", (int(now),))
        c.execute("DELETE FROM trading_bridge_cmd WHERE kind<>'submit' AND made<?", (int(now) - 86400,))
        with _lock:                              # 沒被領走就過期的 6 位數：從記憶體清掉
            for k in [k for k, (_, exp) in _pins.items() if exp < now]:
                _pins.pop(k, None)
        cmds, forged = [], 0
        for r in c.execute("SELECT id, uniq, kind, req_key, body, made, until_at, mac FROM trading_bridge_cmd WHERE state='new' ORDER BY made, id LIMIT 20").fetchall():
            sig, row = str(r["mac"] or "").encode(), [r[k] for k in ("id", "uniq", "kind", "req_key", "body", "made", "until_at")]
            if not hmac.compare_digest(sig, _cmd_mac(*row).encode()):
                c.execute("UPDATE trading_bridge_cmd SET state='void', body='' WHERE id=?", (r["id"],))
                # 換環境前排進來的只作廢，不算被改過
                forged += not any(hmac.compare_digest(sig, _cmd_mac(*row, at_env=e).encode()) for e in ("", "test", "prod"))
                continue
            if r["kind"] == "submit" and r["req_key"] not in ok:
                continue                         # 剛剛才排進來、還沒檢查過：下一次（1～2 秒後）再交
            if r["kind"] == "submit" and not ok[r["req_key"]]:
                c.execute("UPDATE trading_bridge_cmd SET state='void', body='' WHERE id=? AND state='new'", (r["id"],))
                with _lock:
                    _pins.pop(r["req_key"], None)
                continue
            # 領取和交出在同一筆交易：領過的不會再交出第二次；6 位數只在這裡從記憶體附上，不曾寫進資料庫
            if int(c.execute("UPDATE trading_bridge_cmd SET state='taken', taken_at=?, body='' WHERE id=? AND state='new'", (int(now), r["id"])).rowcount or 0) == 1:
                cmd = {"id": r["id"], "kind": r["kind"], "req_key": r["req_key"], "made": int(r["made"]), "until": int(r["until_at"]), **json.loads(r["body"] or "{}")}
                if r["kind"] == "submit":        # 半自動帶 6 位數、全自動空字串：交出的格式和以前一樣
                    with _lock:
                        p = _pins.pop(r["req_key"], None)
                    cmd["pin"] = p[0] if p and p[1] >= now else ""
                cmds.append(cmd)
    if forged:
        logger.error(f"[BRIDGE] {forged} 個指令的簽章不對，已作廢，沒有交給執行端")
        ta._notify(f"佇列裡有 {forged} 個不是下單台產生的指令，已作廢，沒有交給執行端。資料庫可能被人改過，請先按「全部停止」並檢查。")
    _tell()
    return {"now": now, "cmds": cmds, "acks": acks, "watch": sorted(codes), "audit": point}


def _answer(c, x: dict, now) -> None:
    """執行端回報一個指令的結果。送單、撤單、查詢帶回的委託狀態一併記下。"""
    a = x.get("data") if isinstance(x.get("data"), dict) else {}
    out = {"ok": x.get("ok") is True, "why": _txt(x.get("why"), 120)}
    if "row" in a:
        r = _row(a["row"]) if a["row"] is not None else None
        ask = c.execute("SELECT req_key FROM trading_bridge_cmd WHERE id=?", (x["id"],)).fetchone()
        if r and (not ask or r["req_key"] != ask["req_key"]):       # 回的不是問的那一筆
            r = None
        out["row"] = _save(c, r) if r and not r["ext"] else r
        out["ok"] = out["ok"] and (r is not None or a["row"] is None)
    if isinstance(a.get("rows"), list):
        rows = [_row(r) for r in a["rows"][:ROWS_MAX]]
        out["ok"] = out["ok"] and None not in rows and len(a["rows"]) <= ROWS_MAX
        out["rows"] = [r if r["ext"] else _save(c, r) for r in rows if r]
    if "gone" in a:
        out["gone"] = a["gone"] is True
    c.execute("UPDATE trading_bridge_cmd SET state='done', done_at=?, answer=? WHERE id=? AND state='taken'", (int(now), json.dumps(out, ensure_ascii=False), x["id"]))


# ───────── 給下單流程用 ─────────

def health(now=None) -> dict:
    """執行端的狀態；從沒連過或重啟後還沒連上，alive 是 False。"""
    now = time.time() if now is None else now
    with _lock:
        b = dict(_beat)
    age = round(now - b["at"], 1) if b else None
    return {"on": enabled(), "alive": bool(b) and age <= ALIVE, "age": age, **b}


def _old(h: dict) -> str:
    """正式環境接的執行端太舊：原因。讀不出版本也算太舊。"""
    v = str(h.get("ver") or "")
    got = tuple(int(x) for x in v.split(".")) if re.fullmatch(r"[0-9]{1,4}(\.[0-9]{1,4}){2}", v) else (0,)
    return f"執行端版本太舊（{v or '沒有說明'}），要 {'.'.join(map(str, MIN_VER))} 以上" if _exec_env() == "prod" and got < MIN_VER else ""


def steps(now=None) -> list:
    """接券商要走的每一步，照順序列出目前做到哪裡：[{name, ok, note}]。前一步沒好，後面的就還不能判斷（ok=None）。"""
    h, e = health(now), env()
    zh = {"prod": "正式環境，真的委託", "test": "測試環境，不是真的錢"}
    out, live = [], h["alive"]
    out.append(("連線金鑰", bool(_key()), "已設定" if _key() else "執行 install.cmd 會產生，貼到 Render 的 TRADING_BRIDGE_KEY"))
    out.append(("環境", bool(e), zh.get(e) or "Render 的 TRADING_LIVE 還沒設定，目前用模擬券商"))
    out.append(("執行端連線", live, f"{h.get('ver') or '沒有說明'} 版，時間差 {abs(h.get('skew') or 0):g} 秒" if live else "電腦上的 start.cmd 沒有在執行，或連不上網站"))
    out.append(("執行端版本", not _old(h), _old(h) or "符合"))
    out.append(("環境一致", not _wrong_env(), _wrong_env() or "網站和執行端相同"))
    out.append(("登入券商", live and h["broker"]["ok"], h["broker"]["label"] if live and h["broker"]["ok"] else "執行端還沒登入券商"))
    out.append(("和券商核對", live and h["recon"]["ok"], "一致" if live and h["recon"]["ok"] else "不一致或還沒核對"))
    out.append(("可以下單", live and not h["read_only"] and not h["halted"], "是" if live and not h["read_only"] and not h["halted"] else (h.get("why") or "執行端停止中") if h.get("halted") else "唯讀，只看不下單"))
    stop = next((i for i, x in enumerate(out) if not x[1]), len(out))
    return [{"name": n, "ok": bool(ok) if i <= stop else None, "note": note if i <= stop else ""} for i, (n, ok, note) in enumerate(out)]


def why_not(now=None) -> str:
    """現在不能送單的原因；空字串＝可以。"""
    h = health(now)
    return ("沒有啟用券商執行端" if not h["on"] or not ensure() else "執行端沒有連線" if not h["alive"] else _wrong_env() if _wrong_env() else _old(h) if _old(h) else "執行端停止中" + (f"：{h['why']}" if h["why"] else "") if h["halted"]
            else "執行端是唯讀" if h["read_only"] else "執行端沒有連上券商" if not h["broker"]["ok"] else "執行端和券商核對不一致" if not h["recon"]["ok"]
            else "執行端時鐘差太多" if abs(h["skew"]) > 30 else "")


def _put(kind: str, req_key: str = "", body=None, ttl: float = WAIT) -> str:
    """排進佇列，回指令編號；同一個請求編號已經有送單指令就回 ''。"""
    cid, now = secrets.token_hex(12), int(time.time())
    row = (cid, "submit:" + req_key if kind == "submit" else cid, kind, req_key, json.dumps(body or {}, ensure_ascii=False), now, now + max(1, int(ttl)))
    n = ta._exec("INSERT INTO trading_bridge_cmd (id, uniq, kind, req_key, body, state, made, until_at, mac) VALUES (?,?,?,?,?,'new',?,?,?) ON CONFLICT (uniq) DO NOTHING",
                 (*row, _cmd_mac(*row)))
    return cid if n == 1 else ""


def _wait(cid: str, wait: float):
    """等結果；等不到回 None。"""
    end = time.monotonic() + wait
    while True:
        r = ta._one("SELECT state, answer FROM trading_bridge_cmd WHERE id=?", (cid,))
        if r and r["state"] == "done":
            return json.loads(r["answer"])
        if not r or r["state"] in ("expired", "void") or time.monotonic() >= end:
            return None
        time.sleep(0.2)


def _ask(kind: str, req_key: str = "", wait: float = None) -> dict:
    if not enabled() or not ensure() or not health()["alive"]:
        raise NoReply("執行端沒有連線")
    wait = WAIT if wait is None else wait
    a = _wait(_put(kind, req_key, ttl=wait), wait)
    if not a or not a["ok"]:
        raise NoReply((a or {}).get("why") or "執行端沒有回覆")
    return a


def _latest(r: dict) -> dict:
    """等結果的期間可能又有新的成交回報：交給呼叫端的一律是目前最新的合併狀態，不會比 on_report 給過的舊。"""
    if r["ext"]:
        return r
    x = ta._one("SELECT * FROM trading_bridge_orders WHERE req_key=?", (r["req_key"],))
    return _db_row(x) if x else r


def _known(req_key: str) -> bool:
    if not _KEY.fullmatch(str(req_key or "")):
        raise NoReply("請求編號格式不對")
    return True


def submit(o: dict, wait: float = None) -> dict:
    """送出一筆委託。o 除了委託內容，半自動要帶 pin（站主輸入的執行端 6 位數），全自動不帶。
    同一個 req_key 只會交給執行端一次。確定沒送出丟 NotSent，不知道結果丟 NoReply；執行端或券商拒絕回 status=rejected（why 是原因）。"""
    k, wait = o["req_key"], WAIT if wait is None else wait
    _known(k)
    why = why_not()
    if why:
        raise NotSent(why)
    pin = str(o.get("pin") or "")
    if pin and not re.fullmatch(r"[0-9]{6}", pin):
        raise NotSent("執行端 6 位數格式不對")
    cid = _put("submit", k, {"code": o["code"], "side": o["side"], "qty": int(o["qty"]), "price_c": int(o["price_c"])}, ttl=min(wait, WAIT))
    if cid and pin:                              # 半自動 6 位數只放記憶體，交出指令時才附上，不曾寫進資料庫
        with _lock:
            if len(_pins) >= 2000:
                _pins.pop(next(iter(_pins)), None)
            _pins[k] = (pin, time.time() + min(wait, WAIT) + 5)
    if not cid:                                  # 這個編號已經送過：只看結果，不再送
        r = ta._one("SELECT id, state FROM trading_bridge_cmd WHERE uniq=?", ("submit:" + k,))
        if not r or r["state"] in ("void", "expired"):
            raise NoReply("這個編號已經作廢")
        cid = r["id"]
    a = _wait(cid, wait)
    if not a and ta._exec("UPDATE trading_bridge_cmd SET state='void', body='' WHERE id=? AND state IN ('new','expired')", (cid,)) == 1:
        raise NotSent("執行端沒有來拿這筆指令")        # 還沒交出去就作廢，之後也不會再交出
    if not a and (ta._one("SELECT state FROM trading_bridge_cmd WHERE id=?", (cid,)) or {"state": ""})["state"] == "void":
        raise NotSent("全部停止或設定有變動，執行端還沒拿走就作廢了")
    if not a or not a["ok"] or not a.get("row") or a["row"]["status"] == "unknown":
        raise NoReply((a or {}).get("why") or "送出後沒有收到結果")
    return _latest(a["row"])


def query(req_key: str):
    """請執行端向券商查；券商沒有這筆回 None，查不到結果丟 NoReply。"""
    _known(req_key)
    r = _ask("query", req_key).get("row")
    if r and r["status"] == "unknown":
        raise NoReply("券商還在處理")
    return _latest(r) if r else None


def orders() -> list:
    """逐筆核對用：今天的由券商即時清單來，之前的用當時券商回報的紀錄（券商的清單只有當天）。ext＝不是從這裡送出的。"""
    rows = _ask("orders").get("rows")
    if rows is None:
        raise NoReply("執行端沒有回委託清單")
    have = {r["req_key"] for r in rows}
    with _conn() as c:
        old = [_db_row(r) for r in c.execute("SELECT * FROM trading_bridge_orders WHERE day<? AND env=? ORDER BY at, req_key", (_today(), _side())).fetchall()]
    return [r for r in old if r["req_key"] not in have and r["status"] != "unknown"] + [_latest(r) for r in rows]


def cancel(req_key: str):
    _known(req_key)
    r = _ask("cancel", req_key).get("row")
    if not r or r["status"] == "unknown":
        raise NoReply("撤單結果不明")
    return _latest(r)


def void(req_key: str) -> bool:
    """把編號作廢，之後不會再成立。還沒交給執行端的直接作廢；交出去的要執行端確定從沒送到券商才算，否則回 False。"""
    _known(req_key)
    u = "submit:" + req_key
    if not enabled() or not ensure():
        return False
    with _conn() as c:
        c.execute("INSERT INTO trading_bridge_cmd (id, uniq, kind, req_key, body, state, made, until_at) VALUES (?,?,'submit',?,'','void',?,0) ON CONFLICT (uniq) DO NOTHING",
                  (secrets.token_hex(12), u, req_key, int(time.time())))
        c.execute("UPDATE trading_bridge_cmd SET state='void', body='' WHERE uniq=? AND state IN ('new','expired')", (u,))
        if c.execute("SELECT state FROM trading_bridge_cmd WHERE uniq=?", (u,)).fetchone()["state"] == "void":
            return True
    if not _ask("void", req_key).get("gone"):
        return False
    ta._exec("UPDATE trading_bridge_cmd SET state='void' WHERE uniq=?", (u,))
    return True


def pending() -> list:
    """還沒有結果的指令；state=taken 的 submit 就是結果不明。"""
    if not enabled() or not ensure():
        return []
    with _conn() as c:
        return [dict(r) for r in c.execute("SELECT id, kind, req_key, state, made, until_at FROM trading_bridge_cmd WHERE state IN ('new','taken') ORDER BY made, id").fetchall()]


def account(refresh: bool = False, now=None):
    """最後一份帳務快照：{at, age, stale, positions, cash, unrealized, realized, settle, missing, manual}；從沒收過回 None。過期照標，不補值。"""
    if not enabled() or not ensure():
        return None
    if refresh:
        _ask("account")
    r = ta._one("SELECT body FROM trading_bridge_kv WHERE k=?", ("account:" + _side(),))
    if not r:
        return None
    a = json.loads(r["body"])
    age = max(0, int((time.time() if now is None else now) - a["at"]))
    return {**a, "age": age, "stale": age > ACCOUNT_STALE}


def watch(codes) -> list:
    """設定要訂閱報價的代號（整份取代，最多 WATCH_MAX 檔，10 分鐘沒再設定就停）。回實際採用的。"""
    ok = list(dict.fromkeys(c for c in (str(x or "").strip().upper() for x in codes) if _CODE.fullmatch(c)))[:WATCH_MAX]
    end = time.time() + WATCH_TTL
    with _lock:
        _watch.clear()
        _watch.update({k: end for k in ok})
        for k in [k for k in _quotes if k not in _watch]:
            _quotes.pop(k)
    return ok


def keep() -> None:
    """交易頁還開著（每 3 秒來拿一次即時資料）：訂閱不中斷，新的持股與委託也會加進來。每 30 秒整理一次。"""
    now = time.time()
    with _lock:
        if not _watch or max(_watch.values()) - now > WATCH_TTL - 30:
            return
        codes = list(_watch)
    watch(codes + held())


def held() -> list:
    """持股與還沒結束的委託的代號，開著交易頁時一併訂閱。"""
    a = account() or {}
    with _conn() as c:
        live = [r["code"] for r in c.execute("SELECT DISTINCT code FROM trading_bridge_orders WHERE status IN ('accepted','partial','unknown') AND day=? AND env=?", (_today(), _side())).fetchall()]
    return live + [p["code"] for p in a.get("positions") or [] if p.get("code")]


def quote(code: str, max_age: float = QUOTE_STALE, now=None):
    """最後一筆券商報價；at 是資料時間，超過 max_age 秒 stale=True。沒有就回 None，不用其他來源代替。"""
    now = time.time() if now is None else now
    with _lock:
        q = _quotes.get(str(code or "").strip().upper()) if enabled() else None
        q = dict(q) if q else None
    if q:
        q.update(age=round(max(0.0, now - q["at"]), 1), stale=now - min(q["at"], q["got"]) > max_age)
    return q
