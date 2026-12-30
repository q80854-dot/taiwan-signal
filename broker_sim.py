"""模擬券商（2026-12-31，T0.5）：練習下單流程與故障用，不連任何真的券商，不會產生真的委託。

成交方式是假設：除了「用更好的價格成交」這個情境，一律以委託價成交。這只能練流程，不能拿來判斷真的買不買得到或賺不賺錢。
真的券商接上時實作同樣的方法（submit／query／orders／cancel／void；沒有作廢編號功能的券商，void 要回 False，那一筆就維持結果不明），下單流程本身（order_desk）不用改。
"""
import secrets
import time

NAME = "sim"
LABEL = "模擬券商"
# 練習情境：（代號, 顯示文字）
SCENES = {"fill": "全部成交", "partial": "只成交一部分", "reject": "券商退回", "lost_after": "券商收到了，但沒有回覆",
          "lost_before": "送出途中斷線，券商沒收到", "better": "用更好的價格成交", "wrong": "券商記錄的內容和指令不同"}


class NoReply(Exception):
    """送出後沒有得到回覆：不知道券商有沒有收到。"""


_DDL = """
    CREATE TABLE IF NOT EXISTS trading_sim (
        req_key TEXT PRIMARY KEY, broker_no TEXT, status TEXT, qty BIGINT, filled BIGINT, price_c BIGINT, at BIGINT,
        code TEXT, side TEXT, amt BIGINT
    );
"""


def _conn():
    import trading_auth as ta
    return ta._store()._conn()


def ensure() -> None:
    with _conn() as c:
        c.executescript(_DDL)


def submit(o: dict) -> dict:
    """送出一筆委託。同一個 req_key 只會建立一次。沒有回覆丟 NoReply。"""
    s = o.get("scene") or "fill"
    if s == "lost_before":
        raise NoReply()
    qty, px = int(o["qty"]), int(o["price_c"])
    if s == "wrong":             # 買進記成兩倍；賣出記成一半、價格低 1%（不會變成賣出比持有的多）
        qty, px = (qty * 2, px) if o["side"] == "buy" else (max(1, qty // 2), px * 99 // 100)
    st, filled = {"reject": ("rejected", 0), "partial": ("partial", max(1, qty // 2))}.get(s, ("filled", qty))
    got = px * (99 if o["side"] == "buy" else 101) // 100 if s == "better" else px
    with _conn() as c:
        c.execute("INSERT INTO trading_sim (req_key, broker_no, status, qty, filled, price_c, at, code, side, amt) VALUES (?,?,?,?,?,?,?,?,?,?) "
                  "ON CONFLICT (req_key) DO NOTHING",
                  (o["req_key"], "SIM" + secrets.token_hex(4).upper(), st, qty, filled, px, int(time.time()),
                   o["code"], o["side"], filled * got))
    if query(o["req_key"]) is None:          # 這個編號已經作廢
        raise NoReply()
    if s == "lost_after":
        raise NoReply()
    return query(o["req_key"])


def query(req_key: str):
    """用我方的請求編號查：{no, status, filled, amt（成交金額）, code, side, qty, price_c}；券商沒有這筆回 None。"""
    with _conn() as c:
        r = c.execute("SELECT * FROM trading_sim WHERE req_key=?", (req_key,)).fetchone()
    return _row(r) if r and r["status"] != "void" else None


def void(req_key: str) -> bool:
    """券商沒有這筆時，把編號作廢：之後同一個編號再送來也不會成立。已經有這筆就回 False。"""
    with _conn() as c:
        c.execute("INSERT INTO trading_sim (req_key, status, qty, filled, price_c, at, amt) VALUES (?,'void',0,0,0,?,0) ON CONFLICT (req_key) DO NOTHING", (req_key, int(time.time())))
        return c.execute("SELECT status FROM trading_sim WHERE req_key=?", (req_key,)).fetchone()["status"] == "void"


def _row(r) -> dict:
    return {"req_key": r["req_key"], "no": r["broker_no"], "status": r["status"], "filled": int(r["filled"] or 0), "amt": int(r["amt"] or 0),
            "code": r["code"], "side": r["side"], "qty": int(r["qty"]), "price_c": int(r["price_c"])}


def orders() -> list:
    """券商那邊記錄的全部委託（逐筆核對用）。"""
    with _conn() as c:
        return [_row(r) for r in c.execute("SELECT * FROM trading_sim WHERE status<>'void' ORDER BY at, req_key").fetchall()]


def cancel(req_key: str):
    with _conn() as c:
        c.execute("UPDATE trading_sim SET status='cancelled' WHERE req_key=? AND status IN ('accepted','partial')", (req_key,))
    return query(req_key)
