"""畫面歷史缺漏自動補抓（2026-12-28 站主：當下沒抓到可以先空著，往後要回頭補抓，補到就把斷點接上）。

· 只補「官方可以指定日期查」的資料：上市融資餘額、三大法人買賣金額、期貨三大法人未平倉、上市估值；
  漲跌家數用站內已存的官方收盤日線重算，不連外。每一筆都核對官方回應的日期，對不上就不存；不推估、不用前後兩天算平均。
· 補到的值存在獨立資料表 display_fill（估值、漲跌家數存回各自的顯示用資料表）。掃描、訊號、評分都不讀，
  也不改 margin_balance_history、taifex_hist 等原本的紀錄。
· 每次最多一個請求；被對方擋下或主機冷卻中就停手，不換主機、不換身分。同一天查無資料或格式不符 3 次就不再試。
· 櫃買中心的過去資料不在這裡補（docs/research/F22_TPEX_CLOUDFLARE_20261117.md，需站主另外確認範圍）。
"""
import json
import logging
import os
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Set, Tuple

logger = logging.getLogger(__name__)

META = "gap_repair"
GOAL = {"breadth": 60, "margin": 60, "inst_amt": 60, "tx": 60, "sector": 61, "valuation": 250}     # 各補最近幾個交易日
NAMES = {"breadth": "上市漲跌家數", "margin": "上市融資餘額", "inst_amt": "三大法人買賣金額", "tx": "期貨三大法人未平倉", "sector": "上市類股指數", "valuation": "上市估值"}
NIGHT_MAX = 48          # 一天最多幾個請求（12/29 由 24 調高：約 420 筆缺漏，原速要 18 天）；仍是每 3 分鐘最多一個
FAIL_STOP = 3
SKIP_AFTER = 3
KEEP_DAYS = 400
MARGIN = "https://www.twse.com.tw/exchangeReport/MI_MARGN?response=json&date={d}&selectType=ALL"
SECTOR = "https://www.twse.com.tw/rwd/zh/afterTrading/MI_INDEX?date={d}&type=IND&response=json"
INST_AMT = "https://www.twse.com.tw/fund/BFI82U?response=json&type=day&dayDate={d}"
_PROBE = ("2330", "2317", "2412")            # 估值整個市場一次存：這幾檔有那一天＝那一天存過
_ready_for = None


def _ensure() -> None:
    global _ready_for
    import market_history as mh
    k = mh._db_key()
    if _ready_for == k:
        return
    mh.ensure_tables()
    from state_store import store
    with store._conn() as c:
        c.execute("CREATE TABLE IF NOT EXISTS display_fill (kind TEXT NOT NULL, trade_date TEXT NOT NULL, val TEXT NOT NULL, "
                  "source TEXT NOT NULL, fetched_at TEXT NOT NULL, PRIMARY KEY (kind, trade_date))")
    _ready_for = k


def filled(kind: str, since: str) -> Dict[str, Dict]:
    """{日期: 值}：補抓到的官方數字。讀取失敗往上拋，由呼叫端決定怎麼顯示。"""
    _ensure()
    from state_store import store
    with store._conn() as c:
        rows = c.execute("SELECT trade_date, val FROM display_fill WHERE kind=? AND trade_date>=?", (kind, since)).fetchall()
    return {str(r["trade_date"])[:10]: json.loads(r["val"]) for r in rows}


def one_day(kind: str, day: str) -> Dict:
    """只讀某一天（沒有回空）；讀取失敗往上拋。"""
    _ensure()
    from state_store import store
    with store._conn() as c:
        r = c.execute("SELECT val FROM display_fill WHERE kind=? AND trade_date=?", (kind, day)).fetchone()
    return json.loads(r["val"]) if r else {}


def merge(kind: str, day: str, rows: Dict, source: str) -> None:
    """只換指定的幾檔：讀出、合併、寫回在同一筆交易內並鎖住那一列，不會蓋掉別的排程剛寫入的其他檔。"""
    _ensure()
    from state_store import store
    import market_history as mh
    at = mh._now().isoformat(timespec="seconds")
    with store._conn() as c:
        # 先確定有這一列，再原地更新一次取得寫入鎖（沒有列就鎖不住，兩個排程同時寫第一次時，後寫的會蓋掉先寫的）
        c.execute("INSERT INTO display_fill (kind, trade_date, val, source, fetched_at) VALUES (?,?,?,?,?) ON CONFLICT (kind, trade_date) DO NOTHING",
                  (kind, day, "{}", source, at))
        c.execute("UPDATE display_fill SET source=source WHERE kind=? AND trade_date=?", (kind, day))
        r = c.execute("SELECT val FROM display_fill WHERE kind=? AND trade_date=?", (kind, day)).fetchone()
        c.execute("UPDATE display_fill SET val=?, source=?, fetched_at=? WHERE kind=? AND trade_date=?",
                  (json.dumps({**json.loads(r["val"]), **rows}), source, at, kind, day))


def _put(kind: str, day: str, val: Dict, source: str) -> None:
    from state_store import store
    import market_history as mh
    with store._conn() as c:
        c.execute("INSERT INTO display_fill (kind, trade_date, val, source, fetched_at) VALUES (?,?,?,?,?) "
                  "ON CONFLICT (kind, trade_date) DO UPDATE SET val=excluded.val, source=excluded.source, fetched_at=excluded.fetched_at",
                  (kind, day, json.dumps(val), source, mh._now().isoformat(timespec="seconds")))


def _have(since: str) -> Dict[str, Set[str]]:
    """每一種資料已經有真實數字的日子。"""
    from state_store import store
    import market_history as mh
    import taifex
    _ensure()
    st, m = store.read_metas(["margin_balance_history", "taifex_hist"])
    if st == "error":
        raise RuntimeError("meta")
    import sector_index
    sec = sector_index.stored_days()
    with store._conn() as c:
        val = c.execute(f"SELECT DISTINCT trade_date FROM valuation_daily WHERE code IN ({','.join('?' * len(_PROBE))}) AND trade_date>=?",
                        (*_PROBE, since)).fetchall()
        mg = c.execute("SELECT DISTINCT bar_date FROM margin_chg_daily_history WHERE bar_date>=? AND balance>0", (since,)).fetchall()
    return {"sector": sec, "breadth": set(mh.breadth_history("TSE", since)),
            "margin": {str(r["bar_date"])[:10] for r in mg} | {h.get("date") for h in m.get("margin_balance_history") or [] if h.get("src") == "twse_official"} | set(filled("margin", since)),
            "inst_amt": set(filled("inst_amt", since)),
            "tx": {d for d, h in (m.get("taifex_hist") or {}).items()
                   if isinstance(h, dict) and (h.get("v") or 0) >= taifex.FUT_V and h.get("src") == "taifex"} | set(filled("tx", since)),
            "valuation": {str(r["trade_date"])[:10] for r in val}}


def missing(days: List[str], have: Dict[str, Set[str]], skip: Dict[str, int]) -> List[Tuple[str, str]]:
    """要補的 (種類, 日期)：日子由近到遠；近 60 天的各種資料先補完，才往更早補估值。"""
    todo = [(i >= 60, i, k, d) for i, d in enumerate(days) for k in GOAL
            if i < GOAL[k] and d not in have[k] and skip.get(f"{k}|{d}", 0) < SKIP_AFTER]
    return [(k, d) for _far, _i, k, d in sorted(todo, key=lambda t: t[:2])]


# ───────── 各種資料 ─────────
def _twse(url: str, day: str) -> Dict:
    import official_bars as ob
    j = ob._fetch(url)
    if not isinstance(j, dict):
        raise ob.FormatChanged("不是物件")
    if j.get("stat") != "OK":
        raise ob.NoData(str(j.get("stat"))[:60])
    if str(j.get("date") or "") != day.replace("-", ""):
        raise ob.FormatChanged(f"回應日期 {j.get('date')} 不是 {day}")
    return j


def _margin(day: str) -> None:
    import data_fetcher as df
    import official_bars as ob
    j = _twse(MARGIN.format(d=day.replace("-", "")), day)
    import chip_ranks
    chip_ranks.record_margin_report(j)             # 同一份報表裡的個股融資順手存
    p = df._parse_margin_balance_response(j)
    if not p or not p[1] or p[1] <= 0:
        raise ob.FormatChanged("找不到融資金額")
    _put("margin", day, {"balance": p[1]}, "twse_mi_margn")


def _sector(day: str) -> None:
    import official_bars as ob
    import sector_index
    if not sector_index.record_report(_twse(SECTOR.format(d=day.replace("-", "")), day), day):
        raise ob.FormatChanged("沒有可用的類股指數")


def _inst_amt(day: str) -> None:
    import data_fetcher as df
    import official_bars as ob
    a = df.parse_bfi82u_amounts(_twse(INST_AMT.format(d=day.replace("-", "")), day).get("data") or [])
    if a.get("total") is None:
        raise ob.FormatChanged("三大法人金額不完整")
    _put("inst_amt", day, a, "twse_bfi82u")


def _tx(day: str) -> None:
    import official_bars as ob
    import taifex
    try:
        f = taifex.fetch_futures_web(datetime.strptime(day, "%Y-%m-%d"))
    except taifex.NoData as e:
        raise ob.NoData(str(e))
    except (taifex.Cooling, taifex.Blocked) as e:
        raise ob.Blocked(str(e))
    items = f.get("items") or {}
    if f.get("date") != day or set(items) < {w for _k, w in taifex._HIST_WHO}:
        raise ob.FormatChanged(f"日期 {f.get('date')}、法人 {len(items)} 類")
    _put("tx", day, {k: v.get("equiv_net_oi") for k, v in items.items()}, "taifex_web")


def _valuation(day: str) -> None:
    import fundamentals as fu
    import market_history as mh
    import official_bars as ob
    ymd = day.replace("-", "")
    j = _twse(fu._TWSE_WEB_VAL_URL.format(d=ymd), day)
    t = next((t for t in j.get("tables") or [j] if t.get("fields") == fu._TWSE_WEB_VAL_FIELDS), None)
    rows = fu.valuation_rows(ymd, (t or {}).get("data") or [])
    if len(rows) < mh.MIN_VALUATION["TSE"]:
        raise ob.FormatChanged(f"只有 {len(rows)} 檔")
    mh.save_valuation("TSE", rows)
    if not mh.valuation_on(_PROBE, day):        # 存檔失敗只會記 log：回頭看一次，真的進資料庫才算補上
        raise RuntimeError("估值沒有存進資料庫")


def breadth_from_bars(day: str) -> Optional[Dict]:
    """用站內存的官方收盤（收盤價、官方參考價）重算那一天的漲跌家數；算法和每日即時存檔同一支。沒有日線檔回 None。"""
    import official_bars as ob
    import stock_universe as su
    rows = ob.day_rows("TSE", day)
    if not rows:
        return None
    g = []
    for code, b in rows.items():
        if code.startswith("00"):              # ETF 不算進家數
            continue
        ok = b.close is not None and isinstance(b.ref, float) and b.ref > 0
        g.append({"code": code, "close": b.close, "change": round(b.close - b.ref, 2) if ok else None,
                  "change_pct": round((b.close - b.ref) / b.ref * 100, 2) if ok else None,
                  "is_etf": False, "quote_date": day, "price_source": "close"})
    out = su.breadth_of(g)
    return {**out, "phase": "close"}


FETCH = {"margin": _margin, "inst_amt": _inst_amt, "tx": _tx, "sector": _sector, "valuation": _valuation}


# ───────── 每次補一筆 ─────────
def step() -> Dict:
    """先把不用連外的漲跌家數補完，再送最多一個請求補一天的一種資料。進度存在 meta，重啟後接著補。"""
    if (os.environ.get("GAP_REPAIR") or "1").strip() == "0":
        return {"state": "off"}
    import market_history as mh
    import official_bars as ob
    import twse_http
    from state_store import store
    st, m = store.read_meta(META)
    if st == "error":
        return {"state": "db"}
    m = m if isinstance(m, dict) else {}
    now = mh._now()
    night = now.strftime("%Y-%m-%d")
    if m.get("night") != night:
        m = {"night": night, "used": 0, "fails": 0, "stop": None, "filled": 0, "skip": m.get("skip") or {}}
    today = now.strftime("%Y-%m-%d")
    days = mh.prev_days((now + timedelta(days=1)).strftime("%Y-%m-%d") if now.hour >= 23 else today, max(GOAL.values()))
    if not days:
        return {"state": "calendar"}            # 交易日曆還確認不了：不猜哪天缺
    have = _have(days[-1])
    todo, local = missing(days, have, m["skip"]), 0
    for k, d in [x for x in todo if x[0] == "breadth"]:
        b = breadth_from_bars(d)
        if b and mh.save_breadth("TSE", b):
            local += 1
    todo = [x for x in todo if x[0] != "breadth" and not (x[0] == "tx" and m.get("tx_off"))]
    m["left"] = {k: sum(1 for x in todo if x[0] == k) for k in FETCH}
    m["filled"] += local
    if m["stop"] or m["used"] >= NIGHT_MAX or not todo:
        store.set_meta(META, m)
        return {"state": "stopped" if m["stop"] else "quota" if todo else "done", "local": local, "left": m["left"]}
    if twse_http.www_down():                    # 證交所主站冷卻中：先補期交所的
        todo = [x for x in todo if x[0] == "tx"]
        if not todo:
            return {"state": "cooldown", "local": local}
    kind, day = todo[0]
    key = f"{kind}|{day}"
    m["used"] += 1
    if not store.set_meta(META, m):             # 次數記不下來就不送，避免超過每天上限
        return {"state": "db"}
    status, why = "ok", None
    try:
        FETCH[kind](day)
    except ob.Blocked as e:
        status, why = "blocked", str(e)
    except ob.NoData as e:
        status, why = "empty", str(e)
    except (ob.FormatChanged, ValueError, KeyError, TypeError) as e:
        status, why = "bad", f"{type(e).__name__}: {str(e)[:100]}"
    except Exception as e:
        status, why = "error", type(e).__name__
    if status == "ok":
        m.update(fails=0, filled=m["filled"] + 1, at=now.isoformat(timespec="seconds"))
        m["left"][kind] -= 1
        m["skip"].pop(key, None)
        logger.info(f"gap_repair：補上 {NAMES[kind]} {day}（還缺 {m['left']}）")
    else:
        if status in ("empty", "bad"):          # 連不上、被擋下不算那一天的問題
            m["skip"][key] = m["skip"].get(key, 0) + 1
        m["fails"] += 0 if status == "empty" or m.get("tx_off") and kind == "tx" else 1
        if kind == "tx" and status == "blocked":
            m["tx_off"] = True                  # 期交所網站冷卻中：今天不再問期貨，其他資料照補
        if status == "blocked" and kind != "tx" or m["fails"] >= FAIL_STOP:
            m["stop"] = f"{status}：{why}"
        logger.warning(f"gap_repair：{NAMES[kind]} {day} {status} {why}")
    m["skip"] = {k: v for k, v in m["skip"].items() if k.split("|")[1] >= days[-1]}
    store.set_meta(META, m)
    return {"state": status, "kind": kind, "day": day, "local": local, "left": m["left"], "why": why}


def prune() -> int:
    _ensure()
    import market_history as mh
    from state_store import store
    cut = (mh._now() - timedelta(days=KEEP_DAYS)).strftime("%Y-%m-%d")
    import chip_ranks
    near = (mh._now() - timedelta(days=90)).strftime("%Y-%m-%d")      # 個股融資一天一列全市場，體積大，只留 90 天
    with store._conn() as c:
        n = int(c.execute("DELETE FROM display_fill WHERE trade_date<?", (cut,)).rowcount or 0)
        return n + int(c.execute("DELETE FROM display_fill WHERE kind IN (?,?) AND trade_date<?", (*chip_ranks.MARGIN_KIND.values(), near)).rowcount or 0)
