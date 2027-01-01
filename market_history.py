"""市場歷史存檔（2026-12-27 全站改版）：每日漲跌家數與漲跌幅分布、會員版估值、上櫃個股三大法人，以及每月營收金額。

· 資料全部來自「本來就在抓」的官方回應（證交所、櫃買中心），本模組不連外、不增加任何請求；當天沒有人觸發那份抓取，
  那一天就沒有紀錄，不補值、不推估。
· 只給畫面顯示用。獨立資料表，掃描、訊號、評分都不讀；存檔失敗只記 log，不影響原本的抓取結果。
· 日期一律用官方資料自己的日期；不是交易日、晚於今天、或筆數不足（來源只回一部分）就不寫。
· 保留期限：漲跌家數 1,100 天（每天 2 列）；估值、上櫃法人 400 天；月營收金額 120 期。每週日的清理工作一併刪除過期列。
· SQL 兩種資料庫共用（SQLite 3.24+、Postgres）：INSERT … ON CONFLICT … DO UPDATE。
"""
import json
import logging
import re
import threading
import time
from datetime import datetime, timedelta
from typing import Callable, Dict, List, Optional

logger = logging.getLogger(__name__)

KEEP_BREADTH_DAYS = 1100
KEEP_CODE_DAYS = 400
KEEP_REVENUE_MONTHS = 120
MIN_BREADTH = {"TSE": 800, "OTC": 600}        # 有漲跌幅的股票檔數下限（實際約 1,050／880）
MIN_VALUATION = {"TSE": 800, "OTC": 600}
MIN_OTC_INST = 400                            # 只列當天有法人進出的股票，檔數比全部上櫃少
BREADTH_FIELDS = ("total", "covered", "advancers", "decliners", "unchanged", "limit_up", "limit_down")
_CODE = re.compile(r"\d{4}|00\d{2,4}[A-Z]?")   # 股票與 ETF；不收權證等其他商品
_RETRY_SEC = 600

_lock = threading.Lock()
_ready_for = None                              # 已建表的資料庫（測試會換檔）
_done: Dict[str, tuple] = {}                   # 已存過的（鍵 → 內容摘要）
_retry_at: Dict[str, float] = {}


def _db_key():
    import state_store
    return "pg" if state_store.USE_PG else str(getattr(state_store, "DB_PATH", "") or id(state_store.store))


def ensure_tables():
    global _ready_for
    k = _db_key()
    if _ready_for == k:
        return
    from state_store import store
    with store._conn() as conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS breadth_daily (
            trade_date TEXT NOT NULL, market TEXT NOT NULL, total INTEGER, covered INTEGER, advancers INTEGER,
            decliners INTEGER, unchanged INTEGER, limit_up INTEGER, limit_down INTEGER, dist TEXT, updated_at TEXT,
            PRIMARY KEY (trade_date, market)
        );
        CREATE TABLE IF NOT EXISTS valuation_daily (
            code TEXT NOT NULL, trade_date TEXT NOT NULL, pe REAL, yield_pct REAL, pb REAL,
            PRIMARY KEY (code, trade_date)
        );
        CREATE TABLE IF NOT EXISTS inst_daily_otc (
            code TEXT NOT NULL, trade_date TEXT NOT NULL, foreign_net INTEGER, trust_net INTEGER,
            dealer_net INTEGER, total_net INTEGER,
            PRIMARY KEY (code, trade_date)
        );
        CREATE INDEX IF NOT EXISTS idx_inst_daily_otc_date ON inst_daily_otc(trade_date);
        CREATE TABLE IF NOT EXISTS revenue_monthly (
            code TEXT NOT NULL, period TEXT NOT NULL, revenue BIGINT, revenue_pm BIGINT, revenue_ly BIGINT,
            cum_revenue BIGINT, cum_revenue_ly BIGINT, own INTEGER NOT NULL,
            PRIMARY KEY (code, period)
        );
        """)
    _ready_for = k


# ───────── 交易日 ─────────
def _now() -> datetime:
    from freshness import now_tpe
    return now_tpe()


def _is_open(d: datetime) -> Optional[bool]:
    """是不是交易日；只讀快取、不連外（網頁請求會走到這裡）。無法確認回 None，不當成交易日。"""
    from data_fetcher import market_closed_cached
    c = market_closed_cached(d)
    return None if c is None else not c


def writable_day(day) -> bool:
    """官方資料日可不可以存：格式正確、是交易日、不晚於今天；當天的資料要 14:00 之後（收盤定案前不存）。"""
    try:
        d = datetime.strptime(str(day), "%Y-%m-%d")
    except ValueError:
        return False
    now = _now()
    today = now.strftime("%Y-%m-%d")
    if day > today or (day == today and now.hour < 14):
        return False
    return _is_open(d) is True                    # 無法確認是不是交易日：先不寫，下次再試


def prev_days(day: str, n: int) -> List[str]:
    """day 之前的 n 個交易日（新到舊，不含 day）。遇到無法確認是不是交易日的日子就停，只回傳已確認的那幾天，
    所以清單可能比 n 短；呼叫端要的那一天不在清單裡就回 None，不猜。"""
    out, d = [], datetime.strptime(day, "%Y-%m-%d")
    for _ in range(n * 3 + 30):
        d -= timedelta(days=1)
        o = _is_open(d)
        if o is None:
            break
        if o:
            out.append(d.strftime("%Y-%m-%d"))
            if len(out) == n:
                break
    return out


def compare(day: Optional[str], hist: Dict[str, Dict], fields, n: int = 20) -> Dict:
    """和前一個交易日、和前 n 個交易日（不含當天）平均比較要用的數字。
    hist：{日期: {欄位: 值}}。前一個交易日沒有資料 → prev 為 None；n 天裡缺任何一天或任何一個值 → avg 為 None，
    have 是從前一個交易日往前連續有資料的天數（不拿更早的一天冒充，也不用較少天數湊平均）。"""
    out = {"prev": None, "avg": None, "avg_days": n, "have": 0}
    if not day or not hist:
        return out
    days = prev_days(day, n)
    full = lambda d: d in hist and all(isinstance(hist[d].get(f), (int, float)) for f in fields)
    chain = []
    for d in days:
        if not full(d):
            break
        chain.append(d)
    out["have"] = len(chain)
    if chain:
        out["prev"] = {"date": chain[0], **{f: hist[chain[0]][f] for f in fields}}
    if len(chain) == n:
        out["avg"] = {"from": chain[-1], "to": chain[0],
                      **{f: round(sum(hist[d][f] for d in chain) / n, 1) for f in fields}}
    return out


# ───────── 寫入 ─────────
def _once(key: str, sig, fn: Callable[[], int]) -> int:
    """同一份內容只寫一次；失敗 10 分鐘內不重試。任何例外都吞掉（只記 log），不影響原本的抓取。"""
    with _lock:
        if _done.get(key) == sig or time.time() < _retry_at.get(key, 0):
            return 0
        _retry_at[key] = time.time() + _RETRY_SEC     # 進行中先占住，避免同時多個請求重複寫
    try:
        ensure_tables()
        n = fn()
        with _lock:
            if len(_done) > 60:
                _done.clear()
            _done[key] = sig
            _retry_at.pop(key, None)
        return n
    except Exception as e:
        logger.warning(f"market_history {key}: {type(e).__name__}: {str(e)[:120]}")
        return 0


def _bg(key: str, fn):
    """網頁請求裡不等資料庫寫入（一次約 1,000 列）：交給背景；排程與掃描直接寫。"""
    import req_budget
    if req_budget.in_request():
        req_budget.kick(key, fn)
    else:
        fn()


def save_breadth(market: str, b: Dict) -> int:
    """b：stock_universe.breadth_of() 的結果（只收收盤階段）。同一天重存時，涵蓋檔數明顯變少（少於原本 95%）就不覆蓋。"""
    day = (b or {}).get("quote_date")
    if (market not in MIN_BREADTH or b.get("phase") != "close" or (b.get("covered") or 0) < MIN_BREADTH[market]
            or len(b.get("dist") or []) != 9 or not writable_day(day)):
        return 0
    vals = [int(b[f]) for f in BREADTH_FIELDS]
    dist = json.dumps(b["dist"])

    def _w():
        from state_store import store
        cols = ",".join(BREADTH_FIELDS)
        sets = ",".join(f"{c}=excluded.{c}" for c in (*BREADTH_FIELDS, "dist", "updated_at"))
        with store._conn() as conn:
            conn.execute(f"INSERT INTO breadth_daily (trade_date,market,{cols},dist,updated_at) "
                         f"VALUES (?,?,{','.join('?' * len(BREADTH_FIELDS))},?,?) "
                         f"ON CONFLICT (trade_date,market) DO UPDATE SET {sets} "
                         f"WHERE excluded.covered * 100 >= breadth_daily.covered * 95",
                         (day, market, *vals, dist, _now().strftime("%Y-%m-%d %H:%M:%S")))
        return 1
    return _once(f"breadth:{market}", (day, tuple(vals), dist), _w)


def _upsert_codes(table: str, cols, day: str, rows: Dict[str, tuple]) -> int:
    """整批寫入某一天的逐檔資料；資料庫裡已經相同的列不重寫（系統每天重啟，避免重複寫入讓資料表膨脹）。"""
    from state_store import store
    with store._conn() as conn:
        have = {r["code"]: tuple(r[c] for c in cols)
                for r in conn.execute(f"SELECT code,{','.join(cols)} FROM {table} WHERE trade_date=?", (day,)).fetchall()}
        same = lambda a, b: all(x is None and y is None or (x is not None and y is not None and abs(x - y) < 5e-4)
                                for x, y in zip(a, b))
        todo = [(c, day, *v) for c, v in sorted(rows.items()) if c not in have or not same(have[c], v)]
        one = "(" + ",".join("?" * (2 + len(cols))) + ")"
        sets = ",".join(f"{c}=excluded.{c}" for c in cols)
        for i in range(0, len(todo), 100):          # 每句 100 列（SQLite 參數上限 999）
            part = todo[i:i + 100]
            conn.execute(f"INSERT INTO {table} (code,trade_date,{','.join(cols)}) VALUES {','.join([one] * len(part))} "
                         f"ON CONFLICT (code,trade_date) DO UPDATE SET {sets}", tuple(x for r in part for x in r))
    return len(todo)


def _by_day(rows: Dict[str, Dict], pick) -> Dict[str, Dict[str, tuple]]:
    out: Dict[str, Dict[str, tuple]] = {}
    for code, v in (rows or {}).items():
        t = pick(v or {})
        d = (v or {}).get("date")
        if d and t is not None and _CODE.fullmatch(str(code)):
            out.setdefault(d, {})[str(code)] = t
    return out


def valuation_tuple(v: Dict) -> Optional[tuple]:
    t = tuple(float(v[k]) if isinstance(v.get(k), (int, float)) else None for k in ("pe", "yield_pct", "pb"))
    if t[1] is None and v.get("no_dividend"):      # 官方明寫 0.00（未配息）是真的 0，歷史區間要算進去
        t = (t[0], 0.0, t[2])
    return t if any(x is not None for x in t) else None


def save_valuation(market: str, rows: Dict[str, Dict]) -> None:
    """rows：這一次向官方抓到的估值表（沿用舊值的不要傳進來）。官方沒給的本益比（虧損等）存 NULL。"""
    try:
        for day, m in _by_day(rows, valuation_tuple).items():
            if len(m) >= MIN_VALUATION.get(market, 10 ** 9) and writable_day(day):
                _bg(f"mh_val:{market}", lambda day=day, m=m: _once(
                    f"val:{market}", (day, hash(frozenset(m.items()))),
                    lambda: _upsert_codes("valuation_daily", ("pe", "yield_pct", "pb"), day, m)))
    except Exception as e:
        logger.warning(f"market_history save_valuation: {type(e).__name__}")


def save_otc_inst(rows: Dict[str, Dict]) -> None:
    """rows：official_pack._tpex_inst_map() 的結果（張；外資不含外資自營商）。"""
    try:
        def pick(v):
            t = tuple(v.get(k) for k in ("foreign", "trust", "dealer", "total"))
            return None if None in t else tuple(int(x) for x in t)
        for day, m in _by_day(rows, pick).items():
            if len(m) >= MIN_OTC_INST and writable_day(day):
                _bg("mh_otc_inst", lambda day=day, m=m: _once(
                    "otc_inst", (day, hash(frozenset(m.items()))),
                    lambda: _upsert_codes("inst_daily_otc", ("foreign_net", "trust_net", "dealer_net", "total_net"), day, m)))
    except Exception as e:
        logger.warning(f"market_history save_otc_inst: {type(e).__name__}")


REV_FIELDS = ("revenue", "revenue_pm", "revenue_ly", "cum_revenue", "cum_revenue_ly")


def _shift(period: str, months: int) -> str:
    k = int(period[:4]) * 12 + int(period[5:]) - 1 + months
    return f"{k // 12}-{k % 12 + 1:02d}"


def _rev_period(p) -> Optional[str]:
    t = str(p or "").strip()
    if not re.fullmatch(r"\d{4,5}", t) or not 1 <= int(t[-2:]) <= 12:
        return None
    return f"{int(t[:-2]) + 1911}-{t[-2:]}"


def revenue_rows(rows: Dict[str, Dict]) -> Dict[tuple, tuple]:
    """官方月營收彙總的一列（千元）→ {(代號, 期別 YYYY-MM): (五個金額…, own)}。
    own=1：該期自己的公告。own=0：由後面某一期的檔案帶出來的「上月營收」「去年當月營收」（官方檔案裡真的有的數字），
    只有當月金額（去年同月另有去年累計），其餘留空；不用年增率反推任何金額。"""
    out: Dict[tuple, tuple] = {}
    for code, v in (rows or {}).items():
        p = _rev_period((v or {}).get("period"))
        num = {k: int(v[k]) if isinstance(v.get(k), (int, float)) else None for k in REV_FIELDS} if v else {}
        if not p or not re.fullmatch(r"\d{4,6}", str(code)) or num["revenue"] is None:
            continue
        out[(code, p)] = (*(num[k] for k in REV_FIELDS), 1)
        for q, rev, cum in ((_shift(p, -1), num["revenue_pm"], None), (_shift(p, -12), num["revenue_ly"], num["cum_revenue_ly"])):
            if rev is not None:
                out.setdefault((code, q), (rev, None, None, cum, None, 0))
    return out


def save_revenue(rows: Dict[str, Dict]) -> None:
    """月營收金額存檔。own=0 的列不會蓋掉該期自己的公告（own=1）；相同的列不重寫。"""
    data = revenue_rows(rows)
    if not data:
        return

    def _w():
        from state_store import store
        cols = (*REV_FIELDS, "own")
        periods = sorted({p for _, p in data})
        with store._conn() as conn:
            have = {(r["code"], r["period"]): tuple(r[c] for c in cols) for r in conn.execute(
                f"SELECT code,period,{','.join(cols)} FROM revenue_monthly WHERE period IN ({','.join('?' * len(periods))})",
                tuple(periods)).fetchall()}
            todo = [(*k, *v) for k, v in sorted(data.items()) if have.get(k) != v and not (v[-1] == 0 and (have.get(k) or (0,))[-1] == 1)]
            one = "(" + ",".join("?" * (2 + len(cols))) + ")"
            for i in range(0, len(todo), 100):
                part = todo[i:i + 100]
                conn.execute(f"INSERT INTO revenue_monthly (code,period,{','.join(cols)}) VALUES {','.join([one] * len(part))} "
                             f"ON CONFLICT (code,period) DO UPDATE SET {','.join(f'{c}=excluded.{c}' for c in cols)} "
                             "WHERE excluded.own >= revenue_monthly.own", tuple(x for r in part for x in r))
        return len(todo)
    _bg("mh_revenue", lambda: _once("revenue", hash(frozenset(data.items())), _w))


# ───────── 讀取（只讀資料庫）─────────
def breadth_history(market: str, since: str) -> Dict[str, Dict]:
    """{日期: {total…limit_down, dist:[9 個檔數]}}。讀取失敗會往上拋，由呼叫端決定顯示「—」。"""
    ensure_tables()
    from state_store import store
    with store._conn() as conn:
        rows = conn.execute(f"SELECT trade_date,{','.join(BREADTH_FIELDS)},dist FROM breadth_daily "
                            "WHERE market=? AND trade_date>=? ORDER BY trade_date", (market, since)).fetchall()
    return {r["trade_date"]: {**{f: r[f] for f in BREADTH_FIELDS}, "dist": json.loads(r["dist"] or "null")} for r in rows}


def _series(table: str, cols, code: str, days: int) -> List[Dict]:
    ensure_tables()
    from state_store import store
    since = (_now() - timedelta(days=days)).strftime("%Y-%m-%d")
    with store._conn() as conn:
        rows = conn.execute(f"SELECT trade_date,{','.join(cols)} FROM {table} WHERE code=? AND trade_date>=? "
                            "ORDER BY trade_date", (str(code), since)).fetchall()
    return [{"d": r["trade_date"], **{c: r[c] for c in cols}} for r in rows]


def valuation_series(code: str, days: int = KEEP_CODE_DAYS) -> List[Dict]:
    """單檔估值歷史（舊到新）：[{d, pe, yield_pct, pb}]；沒有存到的日子不會出現。"""
    return _series("valuation_daily", ("pe", "yield_pct", "pb"), code, days)


def valuation_on(codes, day: str) -> bool:
    ensure_tables()
    from state_store import store
    with store._conn() as conn:
        return conn.execute(f"SELECT 1 AS x FROM valuation_daily WHERE trade_date=? AND code IN ({','.join('?' * len(codes))}) LIMIT 1",
                            (day, *codes)).fetchone() is not None


def otc_inst_series(code: str, days: int = 90) -> List[Dict]:
    """單檔上櫃三大法人歷史（張，舊到新）：[{d, foreign_net, trust_net, dealer_net, total_net}]。"""
    rows = _series("inst_daily_otc", ("foreign_net", "trust_net", "dealer_net", "total_net"), code, days)
    for r in rows:
        r["dealer_net"] = _otc_dealer(r)
    return rows


def _otc_dealer(r) -> Optional[int]:
    """上櫃自營商一律用「合計 − 外資 − 投信」（與上市同口徑，含外資自營商）。12/28 以前存的是官方自營商欄（不含外資自營商），
    讀取時統一換算，同一條線才不會混兩種定義；資料庫的原值不動（四捨五入最多差 1 張）。"""
    v = [r[k] for k in ("total_net", "foreign_net", "trust_net")]
    return r["dealer_net"] if None in v else v[0] - v[1] - v[2]


def revenue_series(code: str, months: int = 24) -> List[Dict]:
    """單檔月營收金額（千元，舊到新）：[{period, revenue, revenue_pm, revenue_ly, cum_revenue, cum_revenue_ly, own}]。
    own 為 False 的期別是由後一期或隔年同期的官方檔案帶出，只有當月（與去年累計）金額，其餘為 None。"""
    ensure_tables()
    from state_store import store
    with store._conn() as conn:
        rows = conn.execute(f"SELECT period,{','.join(REV_FIELDS)},own FROM revenue_monthly WHERE code=? "
                            "ORDER BY period DESC LIMIT ?", (str(code), int(months))).fetchall()
    return [{"period": r["period"], **{k: r[k] for k in REV_FIELDS}, "own": bool(r["own"])} for r in rows][::-1]


def otc_inst_since(codes, since: str) -> Dict[str, Dict[str, Dict]]:
    """多檔上櫃三大法人（張）：{代號: {日期: {foreign, trust, dealer, total}}}。"""
    codes = [str(c) for c in codes]
    if not codes:
        return {}
    ensure_tables()
    from state_store import store
    out: Dict[str, Dict[str, Dict]] = {}
    with store._conn() as conn:
        for i in range(0, len(codes), 400):
            part = codes[i:i + 400]
            for x in conn.execute("SELECT code,trade_date,foreign_net,trust_net,dealer_net,total_net FROM inst_daily_otc "
                                  f"WHERE code IN ({','.join('?' * len(part))}) AND trade_date>=?", (*part, since)).fetchall():
                out.setdefault(x["code"], {})[x["trade_date"]] = {"foreign": x["foreign_net"], "trust": x["trust_net"],
                                                                  "dealer": _otc_dealer(x), "total": x["total_net"]}
    return out


def otc_inst_latest():
    """最近一個有存檔的交易日：(日期, {代號: {foreign, trust, dealer, total}})；沒有回 (None, {})。"""
    ensure_tables()
    from state_store import store
    with store._conn() as conn:
        r = conn.execute("SELECT MAX(trade_date) AS d FROM inst_daily_otc").fetchone()
        d = r["d"] if r else None
        if not d:
            return None, {}
        rows = conn.execute("SELECT code,foreign_net,trust_net,dealer_net,total_net FROM inst_daily_otc WHERE trade_date=?",
                            (d,)).fetchall()
    return d, {x["code"]: {"foreign": x["foreign_net"], "trust": x["trust_net"], "dealer": _otc_dealer(x),
                           "total": x["total_net"]} for x in rows}


def otc_inst_date() -> Optional[str]:
    """上櫃法人最近一個有存檔的交易日。"""
    return next(iter(otc_inst_dates(1)), None)


def otc_inst_dates(limit: int) -> List[str]:
    """上櫃法人有存檔的交易日（新到舊）。"""
    ensure_tables()
    from state_store import store
    with store._conn() as conn:
        return [str(r["d"])[:10] for r in conn.execute(
            "SELECT DISTINCT trade_date AS d FROM inst_daily_otc ORDER BY trade_date DESC LIMIT ?", (int(limit),)).fetchall()]


def otc_inst_sums(days: List[str]) -> List[Dict]:
    """指定交易日的上櫃逐股法人累計（張）：f 外資、t 投信、a 合計、d 自營商（同 _otc_dealer 的口徑：合計−外資−投信）、n 有資料的天數。"""
    if not days:
        return []
    from state_store import store
    with store._conn() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT code, SUM(foreign_net) AS f, SUM(trust_net) AS t, SUM(total_net) AS a, "
            "SUM(total_net-foreign_net-trust_net) AS d, COUNT(*) AS n "
            f"FROM inst_daily_otc WHERE trade_date IN ({','.join('?' * len(days))}) GROUP BY code", tuple(days)).fetchall()]


def otc_inst_rows(since: str) -> List[Dict]:
    """since（含）之後的上櫃逐股法人每日買賣超（張），欄位與 store.get_inst_since 相同。"""
    from state_store import store
    with store._conn() as conn:
        return [{**dict(r), "trade_date": str(r["trade_date"])[:10]} for r in conn.execute(
            "SELECT trade_date, code, foreign_net, trust_net, total_net FROM inst_daily_otc WHERE trade_date >= ?", (since,)).fetchall()]


def otc_inst_flow(limit: int = 20) -> List[Dict]:
    """上櫃法人每日合計（張，全部有存檔的證券加總，新到舊），欄位與 store.get_market_inst_flow 相同。"""
    ensure_tables()
    from state_store import store
    with store._conn() as conn:
        rows = conn.execute(
            "SELECT trade_date AS d, SUM(foreign_net) AS f, SUM(trust_net) AS t, SUM(total_net) AS a, COUNT(*) AS n "
            "FROM inst_daily_otc GROUP BY trade_date ORDER BY trade_date DESC LIMIT ?", (int(limit),)).fetchall()
    return [{"date": str(r["d"])[:10], "foreign": int(r["f"]), "trust": int(r["t"]), "dealer": int(r["a"]) - int(r["f"]) - int(r["t"]),
             "total": int(r["a"]), "n": int(r["n"])} for r in rows if None not in (r["f"], r["t"], r["a"])]


def prune() -> Dict[str, int]:
    """刪除超過保留期限的列（每週日的清理工作呼叫）。"""
    ensure_tables()
    from state_store import store
    out = {}
    for table, keep in (("breadth_daily", KEEP_BREADTH_DAYS), ("valuation_daily", KEEP_CODE_DAYS),
                        ("inst_daily_otc", KEEP_CODE_DAYS)):
        cut = (_now() - timedelta(days=keep)).strftime("%Y-%m-%d")
        with store._conn() as conn:
            out[table] = int(conn.execute(f"DELETE FROM {table} WHERE trade_date<?", (cut,)).rowcount or 0)
    with store._conn() as conn:
        out["revenue_monthly"] = int(conn.execute("DELETE FROM revenue_monthly WHERE period<?", (
            _shift(_now().strftime("%Y-%m"), -KEEP_REVENUE_MONTHS),)).rowcount or 0)
    return out
