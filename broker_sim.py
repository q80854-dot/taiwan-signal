"""模擬券商（2026-12-31，T0.5）：練習下單流程與故障用，不連任何真的券商，不會產生真的委託。

成交方式是假設：一律以委託價成交。這只能練流程，不能拿來判斷真的買不買得到或賺不賺錢。
真的券商接上時實作同樣三個方法（submit／query／cancel），下單流程本身（order_desk）不用改。
"""
import secrets
import time

NAME = "sim"
LABEL = "模擬券商"
# 練習情境：（代號, 顯示文字）
SCENES = {"fill": "全部成交", "partial": "只成交一部分", "reject": "券商退回", "lost_after": "券商收到了，但沒有回覆",
          "lost_before": "送出途中斷線，券商沒收到"}


class NoReply(Exception):
    """送出後沒有得到回覆：不知道券商有沒有收到。"""


_DDL = """
    CREATE TABLE IF NOT EXISTS trading_sim (
        req_key TEXT PRIMARY KEY, broker_no TEXT, status TEXT, qty BIGINT, filled BIGINT, price_c BIGINT, at BIGINT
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
    st, filled = {"reject": ("rejected", 0), "partial": ("partial", max(1, int(o["qty"]) // 2))}.get(s, ("filled", int(o["qty"])))
    with _conn() as c:
        c.execute("INSERT INTO trading_sim (req_key, broker_no, status, qty, filled, price_c, at) VALUES (?,?,?,?,?,?,?) "
                  "ON CONFLICT (req_key) DO NOTHING",
                  (o["req_key"], "SIM" + secrets.token_hex(4).upper(), st, int(o["qty"]), filled, int(o["price_c"]), int(time.time())))
    if s == "lost_after":
        raise NoReply()
    return query(o["req_key"])


def query(req_key: str):
    """用我方的請求編號查：{no, status, filled}；券商沒有這筆回 None。"""
    with _conn() as c:
        r = c.execute("SELECT * FROM trading_sim WHERE req_key=?", (req_key,)).fetchone()
    return {"no": r["broker_no"], "status": r["status"], "filled": int(r["filled"] or 0)} if r else None


def cancel(req_key: str):
    with _conn() as c:
        c.execute("UPDATE trading_sim SET status='cancelled' WHERE req_key=? AND status IN ('accepted','partial')", (req_key,))
    return query(req_key)
