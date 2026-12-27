"""唯讀盤點：正式資料表裡可能受影響的筆數與研究範圍。只下 SELECT，不修改、不刪除任何資料。

分兩段：
  local()     只看自己的資料庫（K 棒是否合理、每天法人檔數、K 線覆蓋、月營收缺值），不連外網
  official()  拿官方現在公布的同一天資料逐檔比對法人與月營收。官方回應會存進 engine_*（先保全證據），
              正式資料表仍然只讀。每次限量、同主機間隔，分多次跑完

只有加總數字與股票代號，不含會員資料。
"""
import logging
import time
from datetime import date, timedelta
from typing import Dict, List, Optional

from . import catalog, observe, parse, store, transport

logger = logging.getLogger(__name__)
TIMEOUT_MS = 60_000


class _RO:
    """唯讀查詢：Postgres 用唯讀交易（資料庫本身會拒絕任何寫入），並設查詢時間上限。"""

    def __enter__(self):
        import state_store as ss
        self._t = ss.statement_timeout(TIMEOUT_MS)
        self._t.__enter__()
        try:
            self._c = ss.store._conn()
            self.c = self._c.__enter__()
            if ss.USE_PG:
                self.c.execute("SET TRANSACTION READ ONLY")
        except BaseException:
            self._t.__exit__(None, None, None)
            raise
        return self

    def __exit__(self, *a):
        try:
            return self._c.__exit__(*a)
        finally:
            self._t.__exit__(*a)

    def all(self, sql: str, args=()) -> List[Dict]:
        s = sql.lstrip().upper()
        if not s.startswith(("SELECT", "WITH")):
            raise ValueError("audit 只允許查詢")
        return [dict(r) for r in self.c.execute(sql, tuple(args)).fetchall()]


BAR_RULES = {
    "最高價低於最低價": "high < low",
    "收盤價在高低價之外": "close > high OR close < low",
    "開盤價在高低價之外": "open > high OR open < low",
    "價格為 0 或負數": "open <= 0 OR high <= 0 OR low <= 0 OR close <= 0",
    "價格缺值": "open IS NULL OR high IS NULL OR low IS NULL OR close IS NULL",
    "成交量為負或缺值": "volume < 0 OR volume IS NULL",
}


def bars() -> Dict:
    """日 K 是否合理。規則各自計數（同一根可能同時違反多條）；distinct_bad 是不重複的根數。"""
    with _RO() as q:
        cols = ", ".join(f"SUM(CASE WHEN {w} THEN 1 ELSE 0 END) AS r{i}" for i, w in enumerate(BAR_RULES.values()))
        anyw = " OR ".join(f"({w})" for w in BAR_RULES.values())
        t = q.all(f"SELECT COUNT(*) AS n, COUNT(DISTINCT ticker) AS tk, MIN(bar_date) AS d0, MAX(bar_date) AS d1, "
                  f"SUM(CASE WHEN {anyw} THEN 1 ELSE 0 END) AS bad, {cols} FROM ohlcv_bars WHERE tf_key='daily'")[0]
        sample = q.all(f"SELECT ticker, bar_date, open, high, low, close, volume, source, is_final FROM ohlcv_bars "
                       f"WHERE tf_key='daily' AND ({anyw}) ORDER BY bar_date DESC, ticker LIMIT 30")
        by_src = q.all("SELECT COALESCE(source,'(無紀錄)') AS source, is_final, COUNT(*) AS n FROM ohlcv_bars "
                       "WHERE tf_key='daily' GROUP BY COALESCE(source,'(無紀錄)'), is_final ORDER BY n DESC")
        dates = q.all("SELECT bar_date, COUNT(*) AS n FROM ohlcv_bars WHERE tf_key='daily' GROUP BY bar_date")
        jump = q.all("SELECT COUNT(*) AS n, COUNT(DISTINCT ticker) AS tk FROM (SELECT ticker, close, "
                     "LAG(close) OVER (PARTITION BY ticker ORDER BY bar_date) AS p FROM ohlcv_bars WHERE tf_key='daily') x "
                     "WHERE p > 0 AND (close / p > 1.105 OR close / p < 0.895)")[0]
    off, unknown = [], 0
    for r in dates:
        try:
            if not observe.is_trading(date.fromisoformat(str(r["bar_date"])[:10])):
                off.append({"date": r["bar_date"], "n": int(r["n"])})
        except Exception:
            unknown += 1
    return {"total": int(t["n"] or 0), "tickers": int(t["tk"] or 0), "first": t["d0"], "last": t["d1"],
            "distinct_bad": int(t["bad"] or 0),
            "rules": {k: int(t[f"r{i}"] or 0) for i, k in enumerate(BAR_RULES)}, "sample": sample, "by_source": by_src,
            "non_trading_days": sorted(off, key=lambda x: x["date"], reverse=True)[:50],
            "non_trading_rows": sum(x["n"] for x in off), "calendar_unknown_days": unknown,
            "jump_over_10pct": {"bars": int(jump["n"] or 0), "tickers": int(jump["tk"] or 0),
                                "note": "漲跌停 10%；新上市前五日、恢復交易、除權息未還原都會超過，只能當線索，不等於錯誤"}}


def _bad_why(r) -> List[str]:
    """這一根違反哪幾條（和 BAR_RULES 同一套判斷，名稱相同）。"""
    o, h, lo, c, v = (r[k] for k in ("open", "high", "low", "close", "volume"))
    gt = lambda a, b: a is not None and b is not None and a > b                 # noqa: E731 缺值不比（與 SQL 相同）
    hit = {"最高價低於最低價": gt(lo, h), "收盤價在高低價之外": gt(c, h) or gt(lo, c), "開盤價在高低價之外": gt(o, h) or gt(lo, o),
           "價格為 0 或負數": any(x is not None and x <= 0 for x in (o, h, lo, c)),
           "價格缺值": any(x is None for x in (o, h, lo, c)), "成交量為負或缺值": v is None or v < 0}
    return [k for k in BAR_RULES if hit[k]]


OFF_KINDS = ("same_prev", "same_next", "flat", "other")


def _off_kind(r, prev, nxt) -> str:
    """非交易日的一根是哪一種：和前一個交易日相同、和後一個交易日相同、沒有成交量的空白棒、都不是。"""
    px = tuple(r[k] for k in ("open", "high", "low", "close"))
    for name, b in (("same_prev", prev), ("same_next", nxt)):
        if b and px == tuple(b[k] for k in ("open", "high", "low", "close")) and (r["volume"] or 0) in (0, b["volume"] or 0):
            return name
    return "flat" if not r["volume"] else "other"


def bar_detail(limit: int = 200) -> Dict:
    """站主要看的明細（按下才查，只讀）：不合理的日 K 逐根列出；非交易日的日 K 依日期彙總，並和前後交易日比對。
    2026-12-27 站主決定：先看明細再決定要不要處理，這裡不修改任何資料。"""
    anyw = " OR ".join(f"({w})" for w in BAR_RULES.values())
    cols = "ticker, bar_date, open, high, low, close, volume, COALESCE(source,'(無紀錄)') AS source"
    with _RO() as q:
        bad = q.all(f"SELECT {cols} FROM ohlcv_bars WHERE tf_key='daily' AND ({anyw}) ORDER BY bar_date DESC, ticker LIMIT ?", (int(limit) + 1,))
        days = sorted(str(r["bar_date"]) for r in q.all("SELECT DISTINCT bar_date FROM ohlcv_bars WHERE tf_key='daily'"))
        off, trade, unknown = [], [], 0
        for d in days:
            try:
                (trade if observe.is_trading(date.fromisoformat(d[:10])) else off).append(d)
            except Exception:
                unknown += 1
        off = off[::-1]
        shown = off[:120]
        near = {d: (max((t for t in trade if t < d), default=None), min((t for t in trade if t > d), default=None)) for d in shown}
        want = sorted(set(shown) | {x for p in near.values() for x in p if x})
        by: Dict[str, Dict] = {}
        if want:
            marks = ",".join("?" * len(want))
            off_marks = ",".join("?" * len(shown))
            for r in q.all(f"SELECT {cols} FROM ohlcv_bars WHERE tf_key='daily' AND bar_date IN ({marks}) AND ticker IN "
                           f"(SELECT ticker FROM ohlcv_bars WHERE tf_key='daily' AND bar_date IN ({off_marks}))", want + shown):
                by.setdefault(str(r["bar_date"]), {})[r["ticker"]] = r
    rows = []
    for d in shown:
        p, n = (by.get(x) or {} for x in near[d])
        kinds, src, ex = dict.fromkeys(OFF_KINDS, 0), {}, {}
        for t, r in sorted((by.get(d) or {}).items()):
            k = _off_kind(r, p.get(t), n.get(t))
            kinds[k] += 1
            src[r["source"]] = src.get(r["source"], 0) + 1
            ex.setdefault(k, [])
            if len(ex[k]) < 6:
                ex[k].append(t.split(".")[0])
        rows.append({"date": d, "weekday": date.fromisoformat(d[:10]).weekday(), "n": sum(kinds.values()), "kinds": kinds,
                     "sources": sorted(src.items(), key=lambda x: -x[1])[:4], "examples": ex.get("other") or next(iter(ex.values()), [])})
    return {"at": observe._now().isoformat(timespec="seconds"),
            "bad": [{"code": r["ticker"].split(".")[0], "date": r["bar_date"], "why": _bad_why(r), "source": r["source"],
                     "v": [r[k] for k in ("open", "high", "low", "close", "volume")]} for r in bad[:limit]],
            "bad_more": len(bad) > limit, "off": rows, "off_days": len(off), "calendar_unknown_days": unknown,
            "off_total": sum(x["n"] for x in rows), "kinds": {k: sum(x["kinds"][k] for x in rows) for k in OFF_KINDS}}


def inst_days() -> Dict:
    """每個已存交易日的法人檔數。檔數少不等於漏抓（只列有交易的），是否缺漏要用 official() 逐檔比對。"""
    with _RO() as q:
        rows = q.all("SELECT trade_date, COUNT(*) AS n FROM inst_daily GROUP BY trade_date ORDER BY trade_date DESC")
    return {"days": len(rows), "rows": sum(int(r["n"]) for r in rows), "by_day": [{"date": r["trade_date"], "n": int(r["n"])} for r in rows]}


def close_coverage(n_days: int = 30) -> Dict:
    """官方當日有成交、系統前後都有這檔日 K，唯獨那一天沒有＝缺 K。"""
    with _RO() as q:
        days = [r["bar_date"] for r in q.all("SELECT DISTINCT bar_date FROM official_volume ORDER BY bar_date DESC LIMIT ?", (int(n_days),))]
        out = []
        for d in days:
            lo = (date.fromisoformat(d) - timedelta(days=14)).isoformat()
            hi = (date.fromisoformat(d) + timedelta(days=14)).isoformat()
            r = q.all(
                "SELECT COUNT(*) AS n, SUM(CASE WHEN b.has=1 THEN 1 ELSE 0 END) AS ok FROM official_volume v JOIN ("
                " SELECT replace(replace(ticker,'.TWO',''),'.TW','') AS code, MAX(CASE WHEN bar_date=? THEN 1 ELSE 0 END) AS has, MIN(bar_date) AS a, MAX(bar_date) AS z"
                " FROM ohlcv_bars WHERE tf_key='daily' AND bar_date BETWEEN ? AND ? GROUP BY ticker"
                ") b ON b.code = v.code "
                "WHERE v.bar_date=? AND v.lots>0 AND b.a<=? AND b.z>=?", (d, lo, hi, d, d, d))[0]
            n, ok = int(r["n"] or 0), int(r["ok"] or 0)
            out.append({"date": d, "tracked": n, "have": ok, "missing": n - ok})
    return {"days": out, "missing_total": sum(x["missing"] for x in out)}


def revenue_periods() -> Dict:
    with _RO() as q:
        rows = q.all("SELECT period, market, COUNT(*) AS n, SUM(CASE WHEN yoy_pct IS NULL THEN 1 ELSE 0 END) AS no_yoy, "
                     "SUM(CASE WHEN mom_pct IS NULL THEN 1 ELSE 0 END) AS no_mom, MIN(updated_at) AS t0, MAX(updated_at) AS t1 "
                     "FROM monthly_revenue_history GROUP BY period, market ORDER BY period DESC, market")
    return {"periods": [dict(r, n=int(r["n"]), no_yoy=int(r["no_yoy"] or 0), no_mom=int(r["no_mom"] or 0)) for r in rows]}


def local() -> Dict:
    out = {}
    for k, fn in (("bars", bars), ("inst", inst_days), ("close", close_coverage), ("revenue", revenue_periods)):
        t0 = time.monotonic()
        try:
            out[k] = fn()
        except Exception as e:
            logger.warning(f"資料盤點 {k}: {e}")
            out[k] = {"error": type(e).__name__}
        out[k]["ms"] = int((time.monotonic() - t0) * 1000)
    return out


# ── 與官方逐檔比對 ──
def _lots(v: str) -> Optional[int]:
    from data_fetcher import _lots as f
    s = str(v or "").strip().replace(",", "").replace("+", "")
    if s in ("", "-"):
        return 0
    try:
        return f(int(s))
    except ValueError:
        return None


def compare_inst(day: str, official: Dict[str, Dict[str, str]], mine: Dict[str, Dict]) -> Dict:
    """官方 T86（股）與資料庫（張）逐檔比。T86 欄位：4 外資、10 投信、18 三大法人合計。"""
    off = {}
    for code, r in official.items():
        v = list(r.values())
        if len(v) > 18:
            off[code] = tuple(_lots(v[i]) for i in (4, 10, 18))
    changed = []
    for code in sorted(set(off) & set(mine)):
        m = tuple(int(mine[code][k] or 0) for k in ("foreign_net", "trust_net", "total_net"))
        if m != off[code]:
            changed.append({"code": code, "db": list(m), "official": list(off[code])})
    return {"date": day, "official": len(off), "db": len(mine), "missing": sorted(set(off) - set(mine)),
            "extra": sorted(set(mine) - set(off)), "changed": changed}


def inst_brief(detail: List[Dict]) -> Dict:
    """把「只差 1 張」（10/08 以前換算成張是直接捨去小數，現在是四捨五入）和真的不同分開；另列缺漏與不同最多的日子。"""
    far = lambda c: max(abs((a or 0) - (b or 0)) for a, b in zip(c["db"], c["official"])) > 1
    days = []
    for r in detail or []:
        if "error" in r:
            continue
        real = [c for c in r["changed"] if far(c)]
        days.append({"date": r["date"], "missing": len(r["missing"]), "real": len(real), "near": len(r["changed"]) - len(real),
                     "sample": real[:3]})
    top = sorted((d for d in days if d["missing"] or d["real"]), key=lambda d: -(d["missing"] + d["real"]))[:6]
    return {"real": sum(d["real"] for d in days), "near": sum(d["near"] for d in days),
            "near_days": sorted(d["date"] for d in days if d["near"] > 100)[-1:], "top": top}


def scope(affected: Dict[str, List[str]]) -> Dict:
    """受影響的（日期 → 代號）在研究資料裡對到多少筆：影子紀錄與正式訊號。"""
    out = {"shadow_rows": 0, "shadow_closed": 0, "shadow_rows_same_days": 0, "signals": 0}
    with _RO() as q:
        for d, codes in affected.items():
            out["shadow_rows_same_days"] += int(q.all("SELECT COUNT(*) AS n FROM shadow_signals WHERE bar_date=?", (d,))[0]["n"])
            for i in range(0, len(codes), 200):
                part = codes[i:i + 200]
                ph = ",".join("?" * len(part))
                r = q.all(f"SELECT COUNT(*) AS n, SUM(CASE WHEN status='closed' THEN 1 ELSE 0 END) AS c FROM shadow_signals "
                          f"WHERE bar_date=? AND code IN ({ph})", (d, *part))[0]
                out["shadow_rows"] += int(r["n"] or 0)
                out["shadow_closed"] += int(r["c"] or 0)
                out["signals"] += int(q.all(f"SELECT COUNT(*) AS n FROM signals WHERE substr(generated_at,1,10)=? AND code IN ({ph})",
                                            (d, *part))[0]["n"])
    return out


def official_inst(limit: int = 10, before: Optional[str] = None, fetch=transport.fetch, gap: float = observe.GAP_SEC) -> Dict:
    """從新到舊逐日比對，一次最多 limit 天；回傳 next（下次從哪一天之前接著跑）。官方回應先存證據再比。"""
    from state_store import store as st
    days = [r["date"] for r in inst_days()["by_day"] if not before or r["date"] < before][:max(1, int(limit))]
    ds, res, stop = catalog.get("inst_tse"), [], None
    for i, d in enumerate(days):
        if i:
            time.sleep(gap)
        r = observe.capture(ds, date.fromisoformat(d), "audit", fetch=fetch)
        if r.get("status") in ("error", "not_published"):
            res.append({"date": d, "error": r.get("error") or r["status"]})
            if r.get("kind") == "blocked":
                stop = "blocked"
                break
            continue
        mine = st.get_inst_day(d)
        if mine is None:
            res.append({"date": d, "error": "資料庫讀取失敗"})
            continue
        off = observe.rows_as_of("inst_tse", d)
        if not off:                                  # 原始檔沒保存（容量上限）就不能比，不可當成「官方沒有」
            res.append({"date": d, "error": "官方原始檔未保存"})
            continue
        res.append(compare_inst(d, off, mine))
    ok = [r for r in res if "error" not in r]
    aff = {r["date"]: r["missing"] + r["extra"] + [c["code"] for c in r["changed"]] for r in ok}
    aff = {k: v for k, v in aff.items() if v}
    return {"compared": len(ok), "failed": [r for r in res if "error" in r], "stopped": stop,
            "days_affected": len(aff), "rows_missing": sum(len(r["missing"]) for r in ok),
            "rows_changed": sum(len(r["changed"]) for r in ok), "rows_extra": sum(len(r["extra"]) for r in ok),
            "scope": scope(aff) if aff else None, "detail": res, "next": days[-1] if days and not stop else None}


def rev_differs(a, b) -> bool:
    """a＝資料庫、b＝公開資訊觀測站網頁。網頁把百分比捨去到小數兩位（10.5399 → 10.53），OpenAPI 給完整小數；
    資料庫的值照樣捨去後和網頁相同就是同一個數字（負數兩種捨去方向都算），10.54 對 10.53 仍算不同。"""
    from decimal import ROUND_DOWN, ROUND_FLOOR, Decimal
    if a is None or b is None:
        return (a is None) != (b is None)
    if abs(float(a) - float(b)) < 0.005:
        return False
    x, y = Decimal(str(a)), Decimal(str(b))
    return y not in (x.quantize(Decimal("0.01"), ROUND_DOWN), x.quantize(Decimal("0.01"), ROUND_FLOOR))


def rev_changed(rows: Optional[List[Dict]]) -> List[Dict]:
    """只留真的不同的。12/27 以前存下的進度用 0.005 比，把捨去差也算進去，讀取時一併濾掉。"""
    return [c for c in rows or [] if any(rev_differs(a, b) for a, b in zip(c["db"], c["official"]))]


def official_revenue(period: str, fetch_month=None) -> Dict:
    """公開資訊觀測站目前公布的某月營收，與資料庫逐檔比年增、月增。"""
    if fetch_month is None:
        from fundamentals import fetch_historical_monthly_revenue_month as fetch_month
    y, m = int(period[:4]), int(period[5:7])
    with _RO() as q:
        mine = {r["ticker"]: r for r in q.all("SELECT ticker, yoy_pct, mom_pct, market FROM monthly_revenue_history WHERE period=?", (period,))}
    off, failed = {}, []
    for mk in ("sii", "otc"):
        rows = fetch_month(y, m, mk)
        if not rows:
            failed.append(mk)
        off.update({r["ticker"]: r for r in rows})
    if failed:
        return {"period": period, "error": f"官方頁面抓不到：{failed}"}
    ch = [{"code": t, "db": [mine[t]["yoy_pct"], mine[t]["mom_pct"]], "official": [off[t]["yoy_pct"], off[t]["mom_pct"]]}
          for t in sorted(set(off) & set(mine))]
    ch = rev_changed(ch)
    return {"period": period, "official": len(off), "db": len(mine), "missing": sorted(set(off) - set(mine)),
            "extra": sorted(set(mine) - set(off)), "changed": ch}


# ── 分次執行，結果存在 meta（站主 /api/admin/engine 與日誌都看得到），不必人工操作 ──
META = "engine_audit"
REV_MONTHS = 6


def step(fetch=transport.fetch, gap: float = observe.GAP_SEC, inst_per_run: int = 12, fetch_month=None) -> Dict:
    """跑一段就存檔，下次接著跑：先做 local（只做一次）→ 法人逐日 → 最近 REV_MONTHS 個月營收。全部做完後不再執行。"""
    from state_store import store as st
    s = st.get_meta(META, {}) or {}
    if s.get("inst_done") and not s.get("inst_brief"):       # 整理一次就好；逐檔明細不變
        b = s["inst_brief"] = inst_brief(s.get("inst"))
        logger.info(f"資料盤點（法人彙整）：只差 1 張 {b['near']} 筆（最晚 {b['near_days']}）、差超過 1 張 {b['real']} 筆；最多的日子 {b['top']}")
        if s.get("done"):
            st.set_meta(META, s)
    if s.get("done"):
        return s
    if not s.get("local"):
        s["local"] = local()
        s["local_at"] = observe._now().isoformat(timespec="seconds")
        b = s["local"].get("bars") or {}
        logger.info(f"資料盤點：日 K {b.get('total')} 根、{b.get('tickers')} 檔，不合理 {b.get('distinct_bad')}（{b.get('rules')}）、"
                    f"非交易日 {b.get('non_trading_rows')}；法人 {s['local'].get('inst', {}).get('days')} 天；"
                    f"近 30 日缺 K {s['local'].get('close', {}).get('missing_total')}")
    elif not s.get("inst_done"):
        r = official_inst(inst_per_run, s.get("inst_next"), fetch, gap)
        s.setdefault("inst", []).extend(r["detail"])
        s.setdefault("inst_scope", []).append(r["scope"])
        if r["stopped"]:
            s["inst_stopped"] = r["stopped"]        # 被拒絕就先停，下一次排程再從同一天接著跑
            done_days = [x["date"] for x in r["detail"] if "error" not in x]
            s["inst_next"] = done_days[-1] if done_days else s.get("inst_next")
        else:
            s["inst_next"], s["inst_done"] = r["next"] or s.get("inst_next"), r["next"] is None
        logger.info(f"資料盤點（法人）：比對 {r['compared']} 天、有差異 {r['days_affected']} 天、缺 {r['rows_missing']} 筆、"
                    f"不同 {r['rows_changed']} 筆、多 {r['rows_extra']} 筆；影響 {r['scope']}；失敗 {len(r['failed'])}")
    else:
        done = {x["period"] for x in s.get("revenue", [])}
        todo = [p for p in sorted({x["period"] for x in revenue_periods()["periods"]}, reverse=True)[:REV_MONTHS] if p not in done]
        if todo:
            r = official_revenue(todo[0], fetch_month)
            s.setdefault("revenue", []).append(r)
            logger.info(f"資料盤點（月營收 {todo[0]}）：" + (r.get("error") or
                        f"官方 {r['official']}、資料庫 {r['db']}、缺 {len(r['missing'])}、多 {len(r['extra'])}、不同 {len(r['changed'])}"))
        else:
            s["done"] = observe._now().isoformat(timespec="seconds")
            logger.info("資料盤點：全部完成；月營收真的不同："
                        + "、".join(f"{r['period']} {len(rev_changed(r.get('changed')))} 檔" for r in s.get("revenue") or [] if "error" not in r))
    if not st.set_meta(META, s):
        logger.error("資料盤點：進度存檔失敗，下次會重做這一段")
    return s
