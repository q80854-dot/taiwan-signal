"""上市官方類股指數（2026-12-27）：最新值與每天累積的歷史。

來源：證交所 OpenAPI「每日收盤行情－大盤統計資訊」MI_INDEX（政府資料開放授權條款第 1 版，https://data.gov.tw/dataset/11555 ）。
存檔時機：收盤後更新全市場清單的既有排程（16:00 與 15～21 時每小時 35 分）呼叫 ensure()，當天還沒存到才抓一次；
另外 index_contrib 抓這一份取加權指數時也會順手存。不依賴有人打開頁面。
12/30：OpenAPI 收盤後常停在前一個交易日（當天 16:00 仍是前一天，總覽的類股漲跌整片空白），改成取不到當天時接著問
證交所網站同一張「每日收盤行情」報表；上市收盤行情已經是今天、類股指數還沒有時，catch_up() 每 5 分鐘補一次。
過去的日子（12/28）：晚上回補官方日線時，同一份「每日收盤行情」報表就附有當天的類股指數，順手存下，不多送請求；
還缺的由 gap_repair 用同一張報表（type=IND、指定日期）補，回應日期對不上就不存。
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
REPORT = "https://www.twse.com.tw/rwd/zh/afterTrading/MI_INDEX?date={d}&type=IND&response=json"
UA = {"User-Agent": "Mozilla/5.0 (compatible; TaiwanSignal/1.0)", "Accept": "application/json"}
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


def rows_from_report(j, want: str) -> List[Dict]:
    """證交所網站「每日收盤行情」（指定日期）裡的價格指數表 → 和 OpenAPI 同樣的列。回應日期或表名日期不是 want 就回空。"""
    y, m, d = want.split("-")
    if not isinstance(j, dict) or j.get("stat") != "OK" or str(j.get("date") or "") != y + m + d:
        return []
    out, roc = [], f"{int(y) - 1911:03d}{m}{d}"
    for t in j.get("tables") or []:
        title, f = str((t or {}).get("title") or "").replace(" ", ""), [str(x).strip() for x in (t or {}).get("fields") or []]
        if "價格指數" not in title or not title.startswith(f"{int(y) - 1911:03d}年{m}月{d}日") or not {"指數", "收盤指數"} <= set(f):
            continue
        ix = {k: next((i for i, x in enumerate(f) if x.startswith(p)), None) for k, p in
              (("指數", "指數"), ("收盤指數", "收盤指數"), ("漲跌", "漲跌("), ("漲跌點數", "漲跌點數"), ("漲跌百分比", "漲跌百分比"))}
        if None in ix.values():
            continue
        out += [{"日期": roc, **{k: r[i] for k, i in ix.items()}} for r in t.get("data") or [] if len(r) > max(ix.values())]
    return out


def record_report(j, want: str) -> bool:
    """把指定日期報表裡的類股指數存進歷史。回傳那一天是否已存。"""
    try:
        p = parse(rows_from_report(j, want))
        if not p or p["date"] != want:
            logger.warning(f"sector_index: {want} 的報表裡沒有可用的類股指數，不存")
            return False
        _store(p)
        return want in stored_days()
    except Exception as e:
        logger.warning(f"sector_index 回補 {want}: {type(e).__name__}: {str(e)[:80]}")
        return False


def stored_days() -> set:
    from state_store import store
    st, v = store.read_meta(META)
    if st == "error":
        raise RuntimeError("meta")
    return set((v or {}).get("d") or [])


def record(rows) -> bool:
    """把這一份回應裡的類股指數存起來；內容和已存的相同就不寫。任何失敗都不影響呼叫端。"""
    try:
        p = parse(rows)
        if not p:
            logger.warning("sector_index: 回應裡沒有可用的類股指數，這次不存")
            return False
        if not _store(p):
            return False
        try:
            import crawler
            crawler.note("sector_index", "twse_openapi", "ok", as_of=p["date"])
        except Exception:
            pass
        return True
    except Exception as e:
        logger.warning(f"sector_index: {type(e).__name__}: {str(e)[:120]}")
        return False


def _store(p: Dict) -> bool:
    """併進歷史；真的有寫入才回 True。"""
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
    return True


def ensure(day: str) -> bool:
    """收盤後流程呼叫：day（應有的最新交易日）還沒存到，就向證交所 OpenAPI 取一次；OpenAPI 還停在前一天，再取網站的同一張報表。
    回傳那一天是否已存。"""
    try:
        from state_store import store

        def have() -> bool:
            st, v = store.read_meta(META)
            return st == "error" or (((v or {}).get("last") or {}).get("date") or "") >= day       # 讀不到就先不抓
        if have():
            return True
        import index_contrib
        index_contrib._fetch_index("openapi")            # 回應裡的類股指數由 record() 存下
        return have() or _from_report(day)
    except Exception as e:
        logger.warning(f"sector_index.ensure: {type(e).__name__}: {str(e)[:120]}")
        return False


def _from_report(day: str) -> bool:
    """證交所網站「每日收盤行情－價格指數」（指定日期）。主機失敗時由 twse_http 換證交所另一台主機；日期對不上不存。"""
    import twse_http
    r = twse_http.get(REPORT.format(d=day.replace("-", "")), headers=UA, timeout=(5, 20))
    j = r.json() if r.status_code == 200 else None
    if not isinstance(j, dict) or j.get("stat") != "OK":
        logger.info(f"類股指數：{day} 的證交所報表還沒有資料（HTTP {r.status_code}）")
        return False
    if not record_report(j, day):
        return False
    logger.info(f"類股指數已改用證交所網站報表存檔：{day}（開放資料還沒更新）")
    try:
        import crawler
        crawler.note("sector_index", "twse_report", "ok", as_of=day)
    except Exception:
        pass
    return True


CATCH_FROM, CATCH_EVERY = (14, 40), 270
_catch = {"at": 0.0}


def catch_up(now) -> bool:
    """freshness 輪詢（每 5 分鐘）順便呼叫：上市收盤行情已經是今天，類股指數還不是，就補抓。now：台北時間。回傳是否送過請求。"""
    if (now.hour, now.minute) < CATCH_FROM or time.time() - _catch["at"] < CATCH_EVERY:
        return False
    import stock_universe as su
    from state_store import store
    day = now.strftime("%Y-%m-%d")
    raw = su._raw_mem_cache or {}
    if (raw.get("tse_quote_date") or "") != day:
        return False
    st, v = store.read_meta(META)
    if st == "error" or (((v or {}).get("last") or {}).get("date") or "") >= day:
        return False
    _catch["at"] = time.time()
    if not ensure(day):
        import index_contrib
        index_contrib.get()                              # 官方類股指數還沒有：先備好市值加權估算，畫面會標明是估算
    return True


SPANS = (5, 20, 60)


def spans(d: Dict) -> Dict:
    """多日漲跌：{天數: {from, taiex, items: {類股: 漲跌%}}}。基準是往前第 N 個交易日的官方收盤指數；那一天沒存到就不給，不拿別天代替。"""
    import market_history as mh
    last, out = d["last"]["date"], {}
    if d["d"][-1] != last:
        return out
    pos, prev = {x: i for i, x in enumerate(d["d"])}, mh.prev_days(last, max(SPANS))
    for n in SPANS:
        i = pos.get(prev[n - 1]) if len(prev) >= n else None
        if i is None or not d["t"][i] or not d["t"][-1]:
            continue
        L = {k: round((v[-1] / v[i] - 1) * 100, 2) for k, v in d["s"].items() if k in d["last"]["items"] and v[-1] and v[i]}
        if L:
            out[str(n)] = {"from": prev[n - 1], "taiex": round((d["t"][-1] / d["t"][i] - 1) * 100, 2), "items": L}
    return out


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
    return {"date": last["date"], "taiex": {"close": tx[0], "change_pct": tx[1]}, "items": items, "days": n, "since": d["d"][0], "spans": _spans(d),
            "history": {"dates": d["d"][-HIST_MAX:], "taiex": d["t"][-HIST_MAX:],
                        "closes": {k: v[-HIST_MAX:] for k, v in d["s"].items() if k in last["items"]}} if n >= HIST_MIN else None,
            "source": SOURCE, "source_url": "https://data.gov.tw/dataset/11555"}


def _spans(d: Dict) -> Dict:
    try:
        return spans(d)
    except Exception as e:                     # 多日漲跌是附加資訊：算不出來就不列，不影響當天
        logger.warning(f"sector_index 多日：{type(e).__name__}: {str(e)[:80]}")
        return {}


def _reset_for_test() -> None:
    _mem.update(at=0.0, data=None)
    _catch["at"] = 0.0
