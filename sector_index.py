"""上市官方類股指數（2026-12-27）：最新值與每天累積的歷史。

來源：證交所 OpenAPI「每日收盤行情－大盤統計資訊」MI_INDEX（政府資料開放授權條款第 1 版，https://data.gov.tw/dataset/11555 ）。
index_contrib 本來就會抓這一份來取加權指數，這裡只多存同一份回應裡的「…類指數」列。那一天沒有人打開用到權值股貢獻的頁面時，
由 20:14 的 ETF 工作最後請 index_contrib 更新一次（ensure_today）。官方只給最新一天，缺的日子不補。
名稱以回應為準、不寫死清單；「…類報酬指數」與其他指數不收。官方只有收盤，沒有開高低。只供顯示，不接策略。
儲存：meta `tse_sector_index`，最多 400 天；約 35 類 × 400 天 × 9 位元組 ≒ 130 KB。
"""
import logging
import re
import threading
import time
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)
META = "tse_sector_index"
KEEP, HIST_MIN, HIST_MAX = 400, 20, 60
MIN_NAMES = 10                                   # 少於這個數就當成格式變了，不存
SOURCE = "臺灣證券交易所（政府資料開放授權條款第 1 版）"
_NAME = re.compile(r"^([^\s\d]{1,12})類指數$")
_lock = threading.Lock()
_mem = {"at": 0.0, "data": None}


def parse(rows) -> Optional[Dict]:
    """{"date", "taiex": [收盤, 漲跌%], "items": {名稱: [收盤, 漲跌%]}}；認不得的列略過，整份對不上回 None。
    方向以「漲跌」符號欄為準，並用收盤與漲跌點數核對官方百分比；對不上的那一類不收。"""
    from index_contrib import INDEX_NAME, _num, _roc_to_iso, _sign
    got: Dict[str, Dict[str, list]] = {}
    for it in rows if isinstance(rows, list) else []:
        if not isinstance(it, dict):
            continue
        name, d = str(it.get("指數") or "").strip(), _roc_to_iso(it.get("日期"))
        close, pts, pct, sg = _num(it.get("收盤指數")), _num(it.get("漲跌點數")), _num(it.get("漲跌百分比")), _sign(it.get("漲跌"))
        if not (name == INDEX_NAME or _NAME.match(name)) or not d or not close or close <= 0 or pts is None or pct is None:
            continue
        if sg not in (1, -1) and pts != 0:
            continue
        chg = (sg if sg in (1, -1) else 0) * abs(pts)
        if close - chg <= 0:
            continue
        calc = chg / (close - chg) * 100
        if abs(abs(pct) - abs(calc)) > 0.02 or (pct < 0 < calc):
            continue
        got.setdefault(d, {})[name] = [close, round(abs(pct) if chg >= 0 else -abs(pct), 2)]
    for d in sorted(got, reverse=True):
        items = dict(got[d])
        tx = items.pop(INDEX_NAME, None)
        if tx and len(items) >= MIN_NAMES:
            return {"date": d, "taiex": tx, "items": items}
    return None


def record(rows) -> bool:
    """把這一份回應裡的類股指數存起來；內容和已存的相同就不寫。任何失敗都不影響呼叫端。"""
    try:
        p = parse(rows)
        if not p:
            logger.warning("sector_index: 回應裡沒有可用的類股指數，這次不存")
            return False
        with _lock:
            last = ((_mem["data"] or {}).get("last") or {})
            if last.get("date") == p["date"] and last == p:
                return False
            from state_store import store
            st, old = store.read_meta(META)
            if st == "error":
                return False                          # 讀不到就不寫，避免蓋掉歷史
            old = old or {"d": [], "t": [], "s": {}, "last": None}
            days = {d: [old["t"][i], {n: v[i] for n, v in old["s"].items() if v[i] is not None}] for i, d in enumerate(old["d"])}
            days[p["date"]] = [p["taiex"][0], {n: v[0] for n, v in p["items"].items()}]
            ds = sorted(days)[-KEEP:]
            names = list(dict.fromkeys([*p["items"], *(n for d in ds for n in days[d][1])]))
            new = {"d": ds, "t": [days[d][0] for d in ds], "s": {n: [days[d][1].get(n) for d in ds] for n in names},
                   "last": p if not old["last"] or p["date"] >= old["last"]["date"] else old["last"]}
            if new == old:
                _mem.update(at=time.time(), data=new)
                return False
            if not store.set_meta(META, new):
                return False
            _mem.update(at=time.time(), data=new)
        try:
            import crawler
            crawler.note("sector_index", "twse_openapi", "ok", as_of=p["date"])
        except Exception:
            pass
        return True
    except Exception as e:
        logger.warning(f"sector_index: {type(e).__name__}: {str(e)[:120]}")
        return False


def saved(day: str) -> Optional[bool]:
    """這一天存過了沒有；資料庫讀不到回 None。"""
    from state_store import store
    st, v = store.read_meta(META)
    return None if st == "error" else day in ((v or {}).get("d") or [])


def ensure_today(now) -> str:
    """晚上的排程最後檢查一次：交易日而且當天還沒存到，才請 index_contrib 照它原本的流程更新一次（同一套快取時間與單一執行緒，
    剛抓過就不會再抓）。在背景跑、不等結果；當天官方還沒更新就不會有紀錄，不補。"""
    import freshness
    day = now.strftime("%Y-%m-%d")
    if not freshness.is_trading_day(now):
        return "closed"
    got = saved(day)
    if got is not False:
        return "saved" if got else "db_error"
    import index_contrib
    index_contrib.get()
    logger.info(f"sector_index：{day} 的類股指數還沒存到，已請 index_contrib 更新一次")
    return "asked"


def payload() -> Optional[Dict]:
    """市場總覽用：最新一天各類股指數與加權指數的差距；只讀記憶體與資料庫。沒有資料回 None。"""
    with _lock:
        if time.time() - _mem["at"] > 300:
            from state_store import store
            st, v = store.read_meta(META)
            if st != "error":
                _mem["data"] = v
            _mem["at"] = time.time()
        d = _mem["data"]
    if not d or not d.get("last"):
        return None
    last, n = d["last"], len(d["d"])
    tx = last["taiex"]
    items: List[Dict] = [{"name": k, "label": _NAME.match(k).group(1), "close": v[0], "change_pct": v[1],
                          "vs_taiex": round(v[1] - tx[1], 2)} for k, v in last["items"].items()]
    return {"date": last["date"], "taiex": {"close": tx[0], "change_pct": tx[1]}, "items": items, "days": n, "since": d["d"][0],
            "history": {"dates": d["d"][-HIST_MAX:], "taiex": d["t"][-HIST_MAX:],
                        "closes": {k: v[-HIST_MAX:] for k, v in d["s"].items() if k in last["items"]}} if n >= HIST_MIN else None,
            "source": SOURCE, "source_url": "https://data.gov.tw/dataset/11555"}


def _reset_for_test() -> None:
    _mem.update(at=0.0, data=None)
