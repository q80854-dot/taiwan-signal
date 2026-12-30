"""官方自算漲跌 vs 資料庫還原日 K（2026-12-29，OPS-1229-ADJ-COMPARE）。只記錄：不改 K 線、不換來源、不連外。

目前掃描與 K 線圖用 Yahoo 的還原價，這裡用官方資料自己算同一件事，先知道兩邊差多少，再由站主決定要不要換。
比「每天的漲跌幅」，不比價位：還原價的價位會隨最新一次除權息整段改變，每天的漲跌幅才有唯一的正確答案。
  官方漲跌＝官方收盤 ÷ 官方參考價 − 1。官方只標「不比價」的日子（除權息、減資等），用已存下的除權息預告算參考價：
  （前一日收盤 − 現金股利 ＋ 認購價 × 現增率）÷（1 ＋ 配股率 ＋ 現增率）；預告沒有、或上櫃的除權，算不出來就記「無法判斷」，不猜。
每一天的結果：
  same     相同（誤差在兩邊各四捨五入到分的範圍內）
  ex       不同，而且是除權息等官方不比價的日子（還原沒做、做錯或晚做）
  price    不同，一般交易日
  missing  官方有收盤、資料庫沒有那一根
  unknown  官方資料不夠，無法判斷
"""
import json
import logging
import time
from datetime import date, datetime, timedelta, timezone
from typing import Dict, List, Optional, Set, Tuple

from . import parse
from .rules import num

logger = logging.getLogger(__name__)
_TPE = timezone(timedelta(hours=8))
KEY = "adj_compare"
LOOK_CAL_DAYS = 100               # 約 60 多個交易日，官方日行情目前最多補到這麼長
BATCH = 200
TOP = 30
KEEP_RUNS = 30


def ex_refs(rows, market: str) -> Dict[Tuple[str, str], Optional[Dict]]:
    """除權息預告 → {(代號, 日期): 每股數值}；讀不懂或上櫃的除權回 None（知道有除權息，但算不出參考價）。"""
    out = {}
    for r in rows if isinstance(rows, list) else []:
        tse = market == "TSE"
        code = str(r.get("Code" if tse else "SecuritiesCompanyCode") or "").strip()
        d = parse.to_date(r.get("Date" if tse else "ExRrightsExDividendDate"))
        if not code or not d:
            continue
        v = {}
        for k, f in (("cash", "CashDividend"),) + ((("stock", "StockDividendRatio"), ("sub", "SubscriptionRatio"),
                                                     ("sub_px", "SubscriptionPricePerShare")) if tse else ()):
            raw = str(r.get(f) if r.get(f) is not None else "").strip()
            v[k] = 0.0 if raw == "" else num(raw)
        kind = str(r.get("Exdividend" if tse else "ExRrightsExDividend") or "")
        bad = any(x is None or x < 0 for x in v.values()) or ("息" in kind and not v["cash"]) or ("權" in kind and not (v.get("stock") or v.get("sub")))
        out[(code, d)] = None if bad else v
    return out


def _ref(prev_close: Optional[float], ev: Optional[Dict]) -> Optional[float]:
    if not prev_close or not ev:
        return None
    sub = ev.get("sub") or 0.0
    r = (prev_close - ev["cash"] + (ev.get("sub_px") or 0.0) * sub) / (1 + (ev.get("stock") or 0.0) + sub)
    return r if r > 0 else None


def compare(axis: List[str], off: Dict[str, object], days: Set[str], stored: Dict[str, float], ev: Dict[str, Optional[Dict]]) -> List[Tuple]:
    """一檔逐日比：[(日期, 結果, 官方漲跌%, 資料庫漲跌%)]。axis＝該市場的交易日（舊到新）；off＝官方日行情；stored＝資料庫收盤。"""
    out, prev, whole = [], None, False       # prev＝官方上一次有收盤的日子；whole＝從那天到現在官方存檔沒有斷
    for d in axis:
        if d not in days:
            whole = False
            continue
        b = off.get(d)
        if b is None or b.close is None:
            continue                         # 當天沒有這檔或沒有成交：價格沒有變，等下一次成交再比
        p, ok, prev, whole = prev, whole, d, True
        if d not in stored:
            out.append((d, "missing", None, None))
            continue
        if p is None or not ok or p not in stored or any(p < x < d for x in stored):
            out.append((d, "unknown", None, None))
            continue
        ex = b.ref == "x"
        ref = _ref(off[p].close, ev.get(d)) if ex else b.ref
        if not ref or not stored[p]:
            out.append((d, "unknown", None, None))
            continue
        o, s = (b.close / ref - 1) * 100, (stored[d] / stored[p] - 1) * 100
        tol = 0.05 + 2.0 / min(b.close, stored[p], stored[d])      # 兩邊各四捨五入到 0.01 元，換算成百分點
        out.append((d, "same" if abs(o - s) <= tol else "ex" if ex else "price", round(o, 3), round(s, 3)))
    return out


def _events(since: str) -> Dict[str, Dict[Tuple[str, str], Optional[Dict]]]:
    """這段期間每一份預告表疊起來（預告只含未來，後存的蓋掉先存的）。"""
    import research_archive as ra
    from state_store import store
    out: Dict[str, Dict] = {"TSE": {}, "OTC": {}}
    ra.ensure_table()
    for m, src in (("TSE", "twse_exright_preview"), ("OTC", "tpex_exright_preview")):
        with store._conn() as c:
            ids = [r["id"] for r in c.execute("SELECT id FROM research_snapshots WHERE source=? AND status='ok' AND snap_date>=? ORDER BY id",
                                              (src, since)).fetchall()]
        for i in ids:
            body, _ = ra.content(i)
            out[m].update(ex_refs(json.loads(body.decode("utf-8-sig")) if body else [], m))
    return out


def run(now: Optional[datetime] = None) -> Dict:
    import official_bars as ob
    from state_store import store
    t0, now = time.monotonic(), now or datetime.now(_TPE)
    today = now.date().isoformat()
    since = (now.date() - timedelta(days=LOOK_CAL_DAYS)).isoformat()
    from .observe import is_trading
    axis = [d.isoformat() for d in (date.fromisoformat(since) + timedelta(days=i) for i in range(LOOK_CAL_DAYS)) if is_trading(d)]
    evs = _events(since)
    with store._conn() as c:
        tickers = [str(r["ticker"]) for r in c.execute("SELECT DISTINCT ticker FROM ohlcv_bars WHERE tf_key='daily' AND bar_date>=? ORDER BY ticker",
                                                       (since,)).fetchall()]
    tickers = [t for t in tickers if t.endswith((".TW", ".TWO"))]
    n = {k: 0 for k in ("same", "ex", "price", "missing", "unknown")}
    top, bad_codes, have = [], set(), {}
    for i in range(0, len(tickers), BATCH):                    # 分批讀，不一次把全市場放進記憶體
        part = tickers[i:i + BATCH]
        want = {m: [t.split(".")[0] for t in part if t.endswith(".TWO") == (m == "OTC")] for m in ob.MARKETS}
        off, days = ob.load({m: cs for m, cs in want.items() if cs}, since)
        with store._conn() as c:
            rows = c.execute(f"SELECT ticker, bar_date, close FROM ohlcv_bars WHERE tf_key='daily' AND bar_date>=? AND bar_date<? "
                             f"AND ticker IN ({','.join('?' * len(part))})", (since, today, *part)).fetchall()
        mine: Dict[str, Dict[str, float]] = {}
        for r in rows:
            if r["close"]:
                mine.setdefault(r["ticker"], {})[str(r["bar_date"])[:10]] = float(r["close"])
        for t in part:
            m, code = ("OTC" if t.endswith(".TWO") else "TSE"), t.split(".")[0]
            dd = {d for d in days.get(m, ()) if d < today}
            have[m] = max(have.get(m, 0), len(dd))
            for d, kind, o, s in compare(axis, off.get(m, {}).get(code, {}), dd, mine.get(t, {}), {k[1]: v for k, v in evs[m].items() if k[0] == code}):
                n[kind] += 1
                if kind in ("ex", "price"):
                    bad_codes.add(t)
                    top.append({"date": d, "ticker": t, "kind": kind, "official": o, "stored": s})
        top = sorted(top, key=lambda x: -abs(x["official"] - x["stored"]))[:TOP]
    out = {"at": now.isoformat(timespec="seconds"), "tickers": len(tickers), "days": have, **n, "bad_tickers": len(bad_codes),
           "secs": round(time.monotonic() - t0, 1)}
    st, old = store.read_meta(KEY)
    if st == "error":
        raise RuntimeError("無法讀取先前的比對紀錄")
    runs = [x for x in (old or {}).get("runs", []) if x["at"][:10] != today]
    if not store.set_meta(KEY, {"runs": (runs + [out])[-KEEP_RUNS:], "top": top}):
        raise RuntimeError("比對結果寫入失敗")
    logger.info(f"還原日 K 對照：{len(tickers)} 檔，相同 {n['same']}、除權息日不同 {n['ex']}、一般日不同 {n['price']}（共 {len(bad_codes)} 檔）、"
                f"資料庫缺 {n['missing']}、無法判斷 {n['unknown']}；{out['secs']} 秒")
    return out


def snapshot() -> Dict:
    from state_store import store
    st, v = store.read_meta(KEY)
    if st == "error":
        return {"error": True}
    return {"runs": list(reversed((v or {}).get("runs", [])))[:10], "top": (v or {}).get("top", [])}
