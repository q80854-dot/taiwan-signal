"""備援事後對帳（2026-12-27）：官方抓不到、改用 FinMind 轉載的資料，事後拿官方同一天的原始檔比對。

- 用到備援的當下只記一筆（項目、資料日、數字），不多打任何請求。
- 比對用的官方數字全部來自資料引擎已經存下的官方原始檔（engine_raw），沒有就等，14 天後標「沒有官方檔可對」，不說成一致。
- 只比對、只通知站主；不改寫任何資料（不一致時兩邊的數字都留著，由站主決定）。
"""
import json
import logging
import threading
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)
_TPE = timezone(timedelta(hours=8))
KEY = "fallback_used"
KEY_BARS = "fallback_bars"
KEEP = 60                  # 最多留幾筆
BAD_MAX = 200              # 每天最多列幾檔不一致的個股
WAIT_DAYS = 14             # 等官方檔幾個日曆天
NAMES = {"foreign": "三大法人買賣金額", "margin": "融資餘額（上市）", "bars": "個股日 K"}
UNITS = {"foreign": "元", "margin": "仟元"}
FIELDS = {"foreign": "外資", "trust": "投信", "dealer": "自營商", "total": "合計", "today": "當日餘額", "prev": "前日餘額",
          "open": "開盤", "high": "最高", "low": "最低", "close": "收盤", "volume": "成交量（張）"}
_lock = threading.Lock()


def _today() -> datetime:
    return datetime.now(_TPE)


def _iso(d) -> Optional[str]:
    s = str(d or "").replace("-", "")[:8]
    try:
        return datetime.strptime(s, "%Y%m%d").strftime("%Y-%m-%d")
    except ValueError:
        return None


def _num(v) -> Optional[float]:
    try:
        f = float(str(v).replace(",", "").strip())
    except (TypeError, ValueError):
        return None
    return f if f == f and abs(f) != float("inf") else None


def note(item: str, date, values: Dict) -> bool:
    """改用備援時記一筆；同一天數字沒變就不重寫。任何錯誤都不影響原本的抓取。"""
    try:
        d = _iso(date)
        vals = {k: _num(v) for k, v in (values or {}).items() if _num(v) is not None}
        if not d or not vals:
            return False
        from state_store import store
        with _lock:
            st, rows = store.read_meta(KEY)
            if st == "error":
                return False
            rows = [r for r in (rows or []) if isinstance(r, dict)]
            old = next((r for r in rows if r.get("item") == item and r.get("date") == d), None)
            if old and old.get("values") == vals:
                return False
            rows = [r for r in rows if r is not old]
            rows.append({"item": item, "date": d, "values": vals, "source": "finmind",
                         "at": _today().isoformat(timespec="seconds"), "status": "wait"})
            rows.sort(key=lambda r: (r["date"], r["item"]))
            return bool(store.set_meta(KEY, rows[-KEEP:]))
    except Exception as e:
        logger.warning(f"備援事後對帳：記錄失敗 {type(e).__name__}")
        return False


# ── 官方數字（只讀已存下的原始檔）──
def _raw(ds_key: str, date: str) -> Optional[bytes]:
    from engine import store as es
    for c in reversed(es.captures(ds_key, date)):
        b = es.body(c["body_sha"])
        if b:
            return b
    return None


def _rows(ds_key: str, date: str) -> Dict[str, Dict[str, str]]:
    from engine import catalog, parse
    b = _raw(ds_key, date)
    if not b:
        return {}
    p = parse.parse(catalog.get(ds_key), b)
    return p.rows if p.data_date in (None, date) else {}


def official(item: str, date: str) -> Optional[Dict[str, float]]:
    """官方同一天的數字；沒有原始檔回 None。"""
    if item == "foreign":
        net = {k: _num(list(r.values())[3]) for k, r in _rows("inst_amount", date).items() if len(r) >= 4}
        if not net:
            return None
        dl = [net.get("自營商(自行買賣)"), net.get("自營商(避險)")]
        out = {"foreign": net.get("外資及陸資(不含外資自營商)"), "trust": net.get("投信"),
               "dealer": sum(dl) if None not in dl else None}
        out["total"] = sum(out.values()) if None not in out.values() else None      # 與備援相同口徑：不含外資自營商
        return {k: v for k, v in out.items() if v is not None} or None
    if item == "margin":
        b = _raw("margin_tse", date)
        if not b:
            return None
        from data_fetcher import _parse_margin_balance_response
        p = _parse_margin_balance_response(json.loads(b.decode("utf-8-sig")))
        if not p or _iso(p[2]) != date:
            return None
        return {k: float(v) for k, v in (("prev", p[0]), ("today", p[1])) if v is not None}
    return None


def compare(mine: Dict[str, float], off: Dict[str, float]) -> Dict:
    """共同欄位逐一比；差距不超過 1 個單位或 0.1%（取大者）算一致。沒有共同欄位＝不能比，不算一致。"""
    ks = [k for k in mine if k in off]
    if not ks:
        return {"status": "none", "diffs": []}
    bad = [{"k": k, "mine": mine[k], "off": off[k]} for k in ks if abs(mine[k] - off[k]) > max(1.0, abs(off[k]) * 0.001)]
    return {"status": "fail" if bad else "pass", "diffs": bad, "n": len(ks)}


# ── 個股日 K：資料庫裡仍標示來源是 FinMind 的那幾根 ──
_Q = {"tse_quote": ("OpeningPrice", "HighestPrice", "LowestPrice", "ClosingPrice", "TradeVolume"),
      "otc_quote": ("Open", "High", "Low", "Close", "TradingShares")}


def _bar_diffs(b: Dict, r: Dict[str, str], cols) -> Optional[List[Dict]]:
    out, n = [], 0
    for k, c in zip(("open", "high", "low", "close"), cols):
        m, o = _num(b.get(k)), _num(r.get(c))
        if m is None or o is None or o <= 0:
            continue
        n += 1
        if abs(m - o) > 0.005:
            out.append({"k": k, "mine": m, "off": o})
    m, o = _num(b.get("volume")), _num(r.get(cols[4]))
    if m is not None and o is not None:
        if abs(m - o / 1000) > max(1.0, o / 1000 * 0.005):
            out.append({"k": "volume", "mine": m, "off": round(o / 1000)})
    return out if n == 4 else None          # 官方四個價格不齊（當天沒成交等）＝不能比


def bars(now: Optional[datetime] = None) -> List[Dict]:
    from state_store import store
    lo = ((now or _today()) - timedelta(days=WAIT_DAYS)).strftime("%Y-%m-%d")
    with store._conn() as c:
        rows = [dict(r) for r in c.execute(
            "SELECT ticker, bar_date, open, high, low, close, volume FROM ohlcv_bars "
            "WHERE tf_key='daily' AND source='finmind' AND bar_date>=? ORDER BY bar_date, ticker", (lo,)).fetchall()]
    by: Dict[str, List[Dict]] = {}
    for r in rows:
        by.setdefault(str(r["bar_date"])[:10], []).append(r)
    out = []
    for d, bs in sorted(by.items()):
        q = {k: _rows(k, d) for k in _Q}
        x = {"date": d, "n": len(bs), "same": 0, "diff": 0, "wait": 0, "bad": []}
        for b in bs:
            t = str(b["ticker"])
            ds = "otc_quote" if t.endswith(".TWO") else "tse_quote"
            r = q[ds].get(t.split(".")[0])
            df = _bar_diffs(b, r, _Q[ds]) if r else None
            if df is None:
                x["wait"] += 1
            elif df:
                x["diff"] += 1
                x["bad"].append({"code": t.split(".")[0], "diffs": df})
            else:
                x["same"] += 1
        x["bad"] = x["bad"][:BAD_MAX]
        out.append(x)
    return out


def _txt(diffs: List[Dict], unit: str = "") -> str:
    f = lambda v: f"{v:,.2f}".rstrip("0").rstrip(".")
    return "、".join(f"{FIELDS.get(x['k'], x['k'])} 備援 {f(x['mine'])}／官方 {f(x['off'])}{unit}" for x in diffs[:4])


def run(now: Optional[datetime] = None) -> Dict:
    """每天早上跑一次：把還沒對過的補對。回傳 {checked, fails:[文字], bars}。"""
    from state_store import store
    now = now or _today()
    out = {"checked": 0, "fails": [], "keys": [], "bars": []}
    with _lock:
        st, rows = store.read_meta(KEY)
        if st == "error":
            raise RuntimeError("無法讀取備援紀錄")
        rows = [r for r in (rows or []) if isinstance(r, dict)]
        dirty = False
        for r in rows:
            if r.get("status") != "wait":
                continue
            try:
                off = official(r["item"], r["date"])
            except Exception as e:
                logger.warning(f"備援事後對帳 {r.get('item')} {r.get('date')}：{type(e).__name__} {str(e)[:120]}")
                off = None
            res = compare(r.get("values") or {}, off) if off else {"status": "none", "diffs": []}
            if res["status"] == "none":
                if (now.date() - datetime.strptime(r["date"], "%Y-%m-%d").date()).days <= WAIT_DAYS:
                    continue
                res = {"status": "no_official", "diffs": []}
            r.update(status=res["status"], diffs=res["diffs"], n=res.get("n"), checked_at=now.isoformat(timespec="seconds"), told=False)
            dirty = True
            out["checked"] += 1
        for r in rows:                       # 通知送出後才由 mark_told 標記；上次沒送成功的這次再送
            if r.get("status") == "fail" and r.get("told") is False:
                out["keys"].append(f"{r['item']}:{r['date']}")
                out["fails"].append(f"{NAMES.get(r['item'], r['item'])} {r['date']}：{_txt(r.get('diffs') or [], UNITS.get(r['item'], ''))}")
        if dirty and not store.set_meta(KEY, rows[-KEEP:]):
            raise RuntimeError("備援對帳結果寫入失敗")
    bs = bars(now)
    st, prev = store.read_meta(KEY_BARS)
    told = set((prev or {}).get("told") or []) if st != "error" else None
    for x in bs:
        for b in x["bad"]:
            k = f"{x['date']}:{b['code']}"
            if told is not None and k not in told:
                out["keys"].append(f"bar:{k}")
                out["fails"].append(f"日 K {b['code']} {x['date']}：{_txt(b['diffs'])}")
    if told is not None:
        keep = {f"{x['date']}:{b['code']}" for x in bs for b in x["bad"]}
        store.set_meta(KEY_BARS, {"at": now.isoformat(timespec="seconds"), "days": bs, "told": sorted(told & keep)})
    out["bars"] = bs
    return out


def brief(key: str) -> str:
    """通知裡放不下明細時的一行簡稱。"""
    p = key.split(":")
    return f"{p[2]}（{p[1][5:]}）" if p[0] == "bar" else f"{NAMES.get(p[0], p[0])}（{p[1][5:]}）"


def mark_told(keys: List[str]) -> None:
    """通知真的送出去之後才標記，下次不再重複通知。"""
    from state_store import store
    ks = set(keys)
    with _lock:
        st, rows = store.read_meta(KEY)
        if st != "error" and isinstance(rows, list):
            hit = [r for r in rows if isinstance(r, dict) and f"{r.get('item')}:{r.get('date')}" in ks]
            for r in hit:
                r["told"] = True
            if hit:
                store.set_meta(KEY, rows)
        st, b = store.read_meta(KEY_BARS)
        if st != "error" and isinstance(b, dict):
            store.set_meta(KEY_BARS, dict(b, told=sorted(set(b.get("told") or []) | {k[4:] for k in ks if k.startswith("bar:")})))


def snapshot() -> Dict:
    """站主「抓取監控」用；讀不到就說讀不到，不當成沒有用過備援。"""
    from state_store import store
    s1, rows = store.read_meta(KEY)
    s2, b = store.read_meta(KEY_BARS)
    if "error" in (s1, s2):
        return {"error": True}
    items = [{"name": NAMES.get(r.get("item"), r.get("item")), "date": r.get("date"), "status": r.get("status"),
              "text": _txt(r.get("diffs") or [], UNITS.get(r.get("item"), ""))} for r in (rows or []) if isinstance(r, dict)]
    return {"items": sorted(items, key=lambda x: str(x["date"]), reverse=True)[:12],
            "bars": list(reversed((b or {}).get("days") or []))[:10], "bars_at": (b or {}).get("at")}
