"""模擬富果行情 WebSocket（測試用；正式環境不會連到這裡）。協定照 developer.fugle.tw 的文件：認證、訂閱、取消、心跳、錯誤碼、
snapshot 與 data。價格全部是用固定公式算出的虛構數字，代號用 9001 等測試股，不使用真實公司名稱。"""
import json
import math
import threading
import time
from datetime import datetime, timedelta, timezone

from websockets.sync.server import serve

TPE = timezone(timedelta(hours=8))
BASE = datetime(2026, 12, 30, 10, 31, 12, tzinfo=TPE)          # 測試固定在這個台北時間
US = lambda d: int(d.timestamp() * 1_000_000)
IX = {"IX0001": 23000.0, "IX0043": 260.0}


def ref(sym):
    return IX.get(sym) or 100.0 + int(sym[-1]) * 10


def px(sym, i):
    r = ref(sym)
    return round(r * (1 + 0.012 * math.sin(i / 17 + len(sym)) + i * 0.00008), 2)


def candles(sym, until=BASE):
    out, d, i = [], until.replace(hour=9, minute=0, second=0), 0
    while d <= until:
        if i % 13 != 5:                                          # 有幾分鐘沒有成交：官方就是沒有那一根
            c, o = px(sym, i), px(sym, i - 1)
            out.append({"date": d.isoformat(timespec="milliseconds"), "open": o, "high": round(max(o, c) * 1.0004, 2),
                        "low": round(min(o, c) * 0.9996, 2), "close": c, "volume": 20 + i * 37 % 180, "average": c})
        d, i = d + timedelta(minutes=1), i + 1
    return out


def aggregate(sym, n=0, **kw):
    L = candles(sym)
    now = BASE + timedelta(seconds=n)
    p, r = L[-1]["close"] + round(n * 0.05, 2), ref(sym)
    d = {"date": "2026-12-30", "type": "INDEX" if sym in IX else "EQUITY", "exchange": "TWSE", "market": "TSE", "symbol": sym, "name": f"測試{sym}",
         "referencePrice": r, "previousClose": r, "openPrice": L[0]["open"], "highPrice": max(p, *(x["high"] for x in L)),
         "lowPrice": min(x["low"] for x in L), "closePrice": round(p, 2), "closeTime": US(now), "change": 9.9, "changePercent": 9.9, "lastUpdated": US(now)}
    if sym not in IX:                                            # 文件：指數沒有均價、lastPrice、五檔；lastPrice 與 change 含試撮
        d.update(avgPrice=round(sum(x["close"] for x in L) / len(L), 2), lastPrice=999.0, total={"tradeVolume": sum(x["volume"] for x in L)},
                 bids=[{"price": round(p - 0.5 * i, 2), "size": 40 + i * 11} for i in range(5)],
                 asks=[{"price": round(p + 0.5 * (i + 1), 2), "size": 30 + i * 17} for i in range(5)])
    d.update(kw)
    return d


class Sim:
    def __init__(self, plans=None, conns=99):
        self.plans, self.conns = plans or {"KEY5": 5}, conns
        self.live, self.log, self.peak, self.lock = {}, [], 0, threading.Lock()
        self.srv = serve(self._one, "127.0.0.1", 0)
        self.url = f"ws://127.0.0.1:{self.srv.socket.getsockname()[1]}/stock/streaming"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def _err(self, ws, code, msg, **kw):
        ws.send(json.dumps({"event": "error", "code": code, "data": {"message": msg, **kw}}))

    def _one(self, ws):
        key, subs, n = None, {}, 0
        try:
            for raw in ws:
                m = json.loads(raw)
                ev, d = m.get("event"), m.get("data") or {}
                with self.lock:
                    self.log.append((ev, d.get("channel"), d.get("symbol") or d.get("id")))
                if ev == "auth":
                    if d.get("apikey") not in self.plans:
                        self._err(ws, 1000, "Invalid authentication credentials")
                        return ws.close(1001)
                    with self.lock:
                        if sum(1 for k, _ in self.live.values() if k == d["apikey"]) >= self.conns:
                            self._err(ws, 1003, "Maximum number of connections reached")
                            return ws.close(1013)
                        key = d["apikey"]
                        self.live[id(ws)] = (key, ws)
                        self.peak = max(self.peak, len(self.live))
                    ws.send(json.dumps({"event": "authenticated", "data": {"message": "Authenticated successfully"}}))
                elif key is None:
                    self._err(ws, 1002, "Forbidden resource")
                elif ev == "subscribe":
                    ch, sym = d["channel"], d["symbol"]
                    if len(subs) >= self.plans[key]:
                        self._err(ws, 1001, "Subscription limit exceeded")
                        continue
                    if not (sym in IX or sym.startswith("90")):
                        self._err(ws, 1003, "Invalid symbol")
                        continue
                    n += 1
                    subs[f"s{n}"] = (ch, sym)
                    ws.send(json.dumps({"event": "subscribed", "data": {"id": f"s{n}", "channel": ch, "symbol": sym}}))
                    snap = aggregate(sym) if ch == "aggregates" else {"date": "2026-12-30", "symbol": sym, "timeframe": "1", "data": candles(sym)}
                    ws.send(json.dumps({"event": "snapshot", "channel": ch, "id": f"s{n}", "data": snap}))
                elif ev == "unsubscribe":
                    s = subs.pop(d["id"], None)
                    if not s:
                        self._err(ws, None, "Subscription Not Found", id=d["id"])
                        continue
                    ws.send(json.dumps({"event": "unsubscribed", "data": {"id": d["id"], "channel": s[0], "symbol": s[1]}}))
        except Exception:
            pass
        finally:
            with self.lock:
                self.live.pop(id(ws), None)

    def push(self, channel, data):
        """送給所有連線（訂閱過濾交給網頁端驗證）；回傳送出的條數。"""
        with self.lock:
            L = [w for _, w in self.live.values()]
        for w in L:
            w.send(json.dumps({"event": "data", "channel": channel, "id": "x", "data": data}))
        return len(L)

    def drop(self):
        with self.lock:
            L = [w for _, w in self.live.values()]
        for w in L:
            w.close(1011)

    def close(self):
        self.srv.shutdown()


if __name__ == "__main__":                                       # 截圖用：每秒推一次，印出網址
    s = Sim()
    print(s.url, flush=True)
    i = 0
    while True:
        time.sleep(1)
        i += 1
        s.push("aggregates", aggregate("9001", i))
