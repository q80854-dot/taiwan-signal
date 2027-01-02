"""同一個數字在兩個地方是否一致（2026-12-30）。只讀已經存下來的資料，不連外、不改任何數值，結果只給站主看。

每一項比對前先確認兩邊是同一個資料日（或同一期）；日期不同、資料太少，記成「不能比」，不算通過。
掃描、選股、評分、風控、回測不讀這裡的結果。
"""
import logging
import time
from typing import Callable, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

META = "cross_check"
MIN_ROWS = 300                 # 一邊少於這個檔數視為還沒收齊
SAMPLES = 20
NAMES = {"revenue": "月營收年增率：掃描用的存檔與公告金額重算", "inst": "上市三大法人：三者相加與合計", "close": "收盤價與成交量：行情清單與官方逐日存檔"}


def _rows(sql: str, args: tuple = ()) -> List[Dict]:
    from state_store import store
    with store._conn() as c:
        return [dict(r) for r in c.execute(sql, args).fetchall()]


def _res(key: str, basis: str, n: int, bad: List[Tuple[str, str]], skip: str = "", day_of: Optional[Dict[str, str]] = None) -> Dict:
    """skip 有字＝這次比得不完整，畫面不會寫「一致」。ids 用「項目＋該筆的資料日＋代號」，只供判斷通知過沒有；
    一次超過 200 檔多半是整批資料的問題，只記一個識別碼。"""
    ids = sorted(f"{key}|{(day_of or {}).get(c, basis)}|{c}" for c, _ in bad) if len(bad) <= 200 else [f"{key}|{basis}|整批"]
    return {"key": key, "name": NAMES[key], "basis": basis, "checked": n, "n_bad": len(bad), "skip": skip,
            "bad": [{"code": c, "why": w} for c, w in sorted(bad)[:SAMPLES]], "ids": ids}


def revenue() -> Dict:
    """monthly_revenue_history（掃描讀的年增率）對 revenue_monthly（公告金額）。只比公司自己公告的那一期。"""
    p = _rows("SELECT MAX(period) AS p FROM revenue_monthly WHERE own=1")[0]["p"]
    if not p:
        return _res("revenue", "", 0, [], "還沒有月營收金額")
    a = {r["ticker"]: r["yoy_pct"] for r in _rows("SELECT ticker,yoy_pct FROM monthly_revenue_history WHERE period=?", (p,)) if r["yoy_pct"] is not None}
    n, bad = 0, []
    for r in _rows("SELECT code,revenue,revenue_ly FROM revenue_monthly WHERE period=? AND own=1", (p,)):
        y, now, ly = a.get(r["code"]), r["revenue"], r["revenue_ly"]
        if y is None or now is None or not ly or ly <= 0:
            continue
        n += 1
        calc = (now / ly - 1) * 100
        tol = max(0.1, abs(calc) * 1e-3) + 50 / ly * (1 + abs(now / ly))          # 金額以千元為單位，營收很小時進位誤差較大
        if abs(calc - y) > tol:
            bad.append((r["code"], f"存檔 {y:.2f}%，金額重算 {calc:.2f}%"))
    return _res("revenue", p, n, bad, "" if n >= MIN_ROWS else "這一期多數公司還沒公告")


def inst() -> Dict:
    d = _rows("SELECT MAX(trade_date) AS d FROM inst_daily")[0]["d"]
    if not d:
        return _res("inst", "", 0, [], "還沒有法人資料")
    import inst_dealer
    n, bad = 0, []
    for r in _rows("SELECT * FROM inst_daily WHERE trade_date=?", (d,)):
        f, t, tot, de = r["foreign_net"], r["trust_net"], r["total_net"], inst_dealer.of(r)
        if None in (f, t, tot, de):
            continue
        n += 1
        if abs(f + t + de - tot) > 2:                                          # 四個數字各自換算成張，最多差 2 張
            bad.append((r["code"], f"外資 {f}、投信 {t}、自營商 {de} 相加 {f + t + de} 張，合計 {tot} 張"))
    return _res("inst", str(d)[:10], n, bad, "" if n >= MIN_ROWS else "資料還沒收齊")


def close() -> Dict:
    import official_bars
    import stock_universe as su
    raw = su._raw_mem_cache                                                    # 只看手上的清單，不為了核對去下載
    by: Dict[Tuple[str, str], List[Dict]] = {}
    for x in (raw or {}).get("stocks") or []:
        if x.get("quote_date") and not x.get("mis_base") and su._is_final_row(x) and su.quote_phase(x) == "close":
            by.setdefault((x.get("market"), x["quote_date"]), []).append(x)
    n, bad, days, no, day_of = 0, [], [], [], {}
    for (m, d), xs in sorted(by.items()):
        if len(xs) < MIN_ROWS:
            continue
        off = official_bars.day_rows(m, d)
        if len(off) < MIN_ROWS:
            no.append(f"{'上市' if m == 'TSE' else '上櫃'} {d}")
            continue
        days.append(d)
        n0 = n
        for x in xs:
            b = off.get(x["code"])
            if b is None or b.close is None or x.get("close") is None:
                continue
            n += 1
            if abs(b.close - x["close"]) > 0.005:
                bad.append((x["code"], f"清單收盤 {x['close']}，官方存檔 {b.close}"))
            elif b.volume is not None and x.get("volume_lots") is not None and not x.get("volume_unknown"):
                lots = b.volume / 1000
                if abs(lots - x["volume_lots"]) > max(1, lots * 0.005):
                    bad.append((x["code"], f"清單成交量 {x['volume_lots']:,.0f} 張，官方存檔 {lots:,.0f} 張"))
            day_of[x["code"]] = d
        if n - n0 < MIN_ROWS:
            no.append(f"{'上市' if m == 'TSE' else '上櫃'} {d}（只對到 {n - n0} 檔）")
    return _res("close", "、".join(sorted(set(days))), n, bad, ("沒有同一天的完整官方存檔：" + "、".join(no)) if no else "" if n else "行情清單還沒載入", day_of)


CHECKS: Tuple[Callable[[], Dict], ...] = (revenue, inst, close)


def daily() -> Optional[str]:
    """每天早上跑一次並存結果。有新的不一致才回傳給站主的文字；某一項出錯不影響其他項，也不寫成通過。"""
    from state_store import store
    out = []
    for fn in CHECKS:
        try:
            out.append(fn())
        except Exception as e:
            logger.warning(f"cross_check {fn.__name__}：{type(e).__name__}")
            out.append(_res(fn.__name__, "", 0, [], "這一項沒有跑完"))
    st, old = store.read_meta(META)
    if st == "error":                          # 1/2：讀不到上次通知過哪些：不當成全部都是新的，也不覆蓋
        raise RuntimeError("無法讀取先前的核對紀錄")
    seen = set((old or {}).get("ids") or []) if isinstance(old, dict) else set()
    ids = sorted(i for r in out for i in r["ids"])
    new = [i for i in ids if i not in seen]
    part = {r["key"] for r in out if r["skip"]}                                 # 這次沒比完整的項目：保留上次通知過的，恢復後不重複通知
    keep = sorted(set(ids) | {i for i in seen if i.split("|", 1)[0] in part})
    store.set_meta(META, {"at": time.time(), "ids": keep, "rows": [{k: v for k, v in r.items() if k != "ids"} for r in out]})
    logger.info("cross_check：" + "；".join(f"{r['key']} {r['basis'] or '—'} 比 {r['checked']}、不一致 {r['n_bad']}{'、' + r['skip'] if r['skip'] else ''}" for r in out))
    if not new:
        return None
    hit = {i.split("|", 1)[0] for i in new}
    return "\n".join(["同一個數字兩邊不一致："] + [f"{r['name']}（{r['basis']}），{r['n_bad']} 檔：" + "、".join(b["code"] for b in r["bad"][:8]) + ("…" if r["n_bad"] > 8 else "")
                                        for r in out if r["key"] in hit] + ["資料沒有自動改寫。詳細在系統工具頁的「數字核對」。"])


def view() -> Optional[Dict]:
    from state_store import store
    m = store.get_meta(META)
    if not isinstance(m, dict):
        return None
    x = _inst_backup(store.get_meta("inst_crosscheck"))
    return {"at": m.get("at"), "rows": (m.get("rows") or []) + ([x] if x else [])}


def _inst_backup(c) -> Optional[Dict]:
    """三大法人備援來源和官方的核對（data_fetcher.inst_crosscheck 每次重啟後做一次）：原本只寫日誌，1/1 起列在這裡。"""
    if not isinstance(c, dict):
        return None
    r = {"key": "inst_backup", "name": "三大法人：備援來源和證交所", "basis": c.get("date") or "", "bad": []}
    if not c.get("ok"):
        return {**r, "checked": 0, "n_bad": 0, "skip": "這次沒有取得可比對的資料"}
    n = int(c.get("n_common") or 0)
    if not n:
        return {**r, "checked": 0, "n_bad": 0, "skip": "兩邊沒有相同的股票可以比"}
    bad = c.get("n_bad")                       # 1/2：任一欄不同的檔數；舊紀錄沒有這一項，用各欄不同數裡最大的
    return {**r, "checked": n, "n_bad": int(bad) if bad is not None else n - min(int(c.get(k) or 0) for k in ("foreign_match", "trust_match", "total_match")), "skip": None}
