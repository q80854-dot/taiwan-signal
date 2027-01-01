"""資料校驗與跨來源比對（2026-12-25 站主：「要確保抓回來的資訊是對的…做完整的比對跟校正」）。

只讀已抓回、存在記憶體或資料庫的資料，不對外連線。檢查四類：
  範圍   數字在合理範圍內（例：P/C 比 20%～400%、單一法人期貨淨部位 30 萬口內）
  恆等式 官方資料自己應該對得上（例：淨未平倉＝多方－空方、三大法人合計＝三者相加）
  連續性 和前一個交易日比沒有離譜跳動（例：融資餘額單日變動 8% 以上）
  跨來源 同一天兩個來源都有時逐項比對（例：期交所官方對 FinMind 的期貨三大法人）
「校正」的意思是：找出對不上的地方、標出來、記進失敗學習簿，正式資料一律以官方為準；
程式不會自己改數字、不會拿另一個來源的值去填、也不會把可疑資料默默丟掉（影子模式，不影響正式訊號）。
"""
import logging
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)
TZ = timezone(timedelta(hours=8))
PASS, WARN, FAIL, SKIP = "pass", "warn", "fail", "skip"

_lock = threading.Lock()
_seen: Dict[tuple, List[Dict]] = {}      # (item, source) → 最近 5 份 {date, values}，跨來源比對用
_cross: Dict[str, Dict] = {}             # item → 最近一次跨來源比對結果
SEEN_MAX = 5


def _today() -> str:
    return datetime.now(TZ).strftime("%Y-%m-%d")


def _num(x) -> bool:
    """有效數字：排除 None、布林、NaN、無限大（Codex 12/25：缺值不能被當成通過）。"""
    import math
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def _chk(name: str, status: str, detail: str) -> Dict:
    return {"check": name, "status": status, "detail": detail}


def _iso(d) -> Optional[str]:
    """YYYY-MM-DD 或 YYYYMMDD（證交所報表、融資歷史用這種寫法）→ YYYY-MM-DD；其他回 None。"""
    t = str(d or "").strip()
    if len(t) == 8 and t.isdigit():
        t = f"{t[:4]}-{t[4:6]}-{t[6:]}"
    try:
        datetime.strptime(t[:10], "%Y-%m-%d")
        return t[:10] if len(t) == 10 or t[10:11] in ("T", " ") else None
    except ValueError:
        return None


def _date_ok(d: Optional[str], name: str = "資料日期") -> Dict:
    if not d:
        return _chk(name, SKIP, "沒有資料日期")
    iso = _iso(d)
    if not iso:
        return _chk(name, FAIL, f"日期格式不對：{d}")
    dt = datetime.strptime(iso, "%Y-%m-%d")
    d = iso
    if d > _today():
        return _chk(name, FAIL, f"{d} 超過台北今天（未來日期）")
    if dt.weekday() > 4:
        return _chk(name, WARN, f"{d} 是週末，台股不應有這天的資料（補行交易日除外）")
    return _chk(name, PASS, f"{d}，是平日且未超過今天")


# ── 期交所 ──
_WHO = ("外資及陸資", "投信", "自營商")


def check_taifex(v: Dict) -> Dict[str, List[Dict]]:
    out: Dict[str, List[Dict]] = {}
    fut = (v or {}).get("futures") or {}
    items = fut.get("items") or {}
    c = [_date_ok(fut.get("date"))]
    if items:
        miss = [w for w in _WHO if w not in items]
        c.append(_chk("三大法人齊全", WARN if miss else PASS, f"缺 {'、'.join(miss)}" if miss else "外資、投信、自營商都有"))
        nums = {w: it.get("equiv_net_oi") for w, it in items.items()}
        nmiss = [w for w, x in nums.items() if not _num(x)]
        big = [f"{w} {x:,} 口" for w, x in nums.items() if _num(x) and abs(x) > 300000]
        if len(nmiss) == len(nums):
            c.append(_chk("淨部位範圍", SKIP, "淨未平倉欄位都是空的，無法檢查"))
        else:
            c.append(_chk("淨部位範圍", WARN if big or nmiss else PASS,
                          ("超過 30 萬口（歷史上少見）：" + "、".join(big) if big else f"{len(nums) - len(nmiss)} 個法人在 30 萬口內")
                          + (f"；{'、'.join(nmiss)} 缺值" if nmiss else "")))
        bad, done, miss2 = [], 0, []
        for w, it in items.items():
            lo, sh, net = it.get("tx_long"), it.get("tx_short"), it.get("tx_net_oi")
            if not (_num(lo) and _num(sh) and _num(net)):
                miss2.append(w)
                continue
            done += 1
            if abs((lo - sh) - net) > 0.5:          # 官方是整數口數，應完全相等（容許浮點誤差）
                bad.append(f"{w}：多 {lo:,}－空 {sh:,}≠淨 {net:,}")
        if not done:
            c.append(_chk("多空相減＝淨部位", SKIP, "多方、空方或淨未平倉欄位缺值，無法檢查"))
        else:
            c.append(_chk("多空相減＝淨部位", FAIL if bad else (WARN if miss2 else PASS),
                          "；".join(bad) if bad else (f"檢查 {done} 個法人都對得上" + (f"；{'、'.join(miss2)} 缺欄位沒檢查" if miss2 else "（臺股期貨多方－空方＝淨未平倉）"))))
    else:
        c.append(_chk("有資料", SKIP, "記憶體內還沒有期貨三大法人資料"))
    out["taifex_futures"] = c

    opt = (v or {}).get("options") or {}
    c = [_date_ok((v or {}).get("options_date"))]
    if opt:
        miss = [w for w in _WHO if not all(_num((opt.get(w) or {}).get(k)) for k in ("call_net_oi", "put_net_oi"))]
        c.append(_chk("買權賣權齊全", WARN if miss else PASS, f"{'、'.join(miss)} 缺買權或賣權" if miss else "三大法人買權、賣權淨未平倉都有"))
    else:
        c.append(_chk("有資料", SKIP, "記憶體內還沒有選擇權資料"))
    out["taifex_options"] = c

    pcr = (v or {}).get("pcr") or []
    c = []
    if pcr:
        last = pcr[-1]
        c.append(_date_ok(last.get("date")))
        oi = last.get("oi_ratio")
        c.append(_chk("P/C 比範圍", PASS if isinstance(oi, (int, float)) and 20 <= oi <= 400 else WARN,
                      f"未平倉 P/C 比 {oi}%（合理範圍 20%～400%）"))
        ds = [str(x.get("date") or "") for x in pcr]           # 缺日期的那筆算不通過，不可以讓四項一起沒有結果
        good = all(ds) and ds == sorted(set(ds))
        c.append(_chk("日期排序不重複", PASS if good else FAIL,
                      f"{len(ds)} 個交易日，由舊到新、沒有重複（不檢查中間是否缺交易日）" if good else "缺日期、日期重複或順序錯亂"))
    else:
        c.append(_chk("有資料", SKIP, "記憶體內還沒有 P/C 比"))
    out["taifex_pcr"] = c

    lg = (v or {}).get("large") or {}
    c = [_date_ok(lg.get("date"))] if lg else [_chk("有資料", SKIP, "記憶體內還沒有大額交易人資料")]
    if lg:
        oi, pct = lg.get("market_oi"), lg.get("top10_net_pct")
        c.append(_chk("市場未平倉", PASS if isinstance(oi, (int, float)) and oi > 0 else FAIL, f"全市場未平倉 {oi:,} 口" if isinstance(oi, (int, float)) else "缺值"))
        c.append(_chk("前十大占比", PASS if isinstance(pct, (int, float)) and abs(pct) <= 100 else FAIL, f"前十大淨部位占市場 {pct}%（必須在 ±100% 內）"))
    out["taifex_large"] = c
    return out


# ── 證交所外資金額 ──
def check_foreign(d: Dict) -> List[Dict]:
    if not d:
        return [_chk("有資料", SKIP, "記憶體內還沒有外資金額")]
    c = [_date_ok(d.get("date"))]
    a = d.get("amounts") or {}
    f, t, dl, tot = a.get("foreign"), a.get("trust"), a.get("dealer"), a.get("total")
    if None not in (f, t, dl, tot):
        c.append(_chk("三者相加＝合計", PASS if abs(f + t + dl - tot) <= 1 else FAIL,
                      f"外資 {f / 1e8:,.1f} 億＋投信 {t / 1e8:,.1f} 億＋自營 {dl / 1e8:,.1f} 億＝合計 {tot / 1e8:,.1f} 億"))
    net = d.get("net_buy_twd")
    if isinstance(net, (int, float)):
        c.append(_chk("金額範圍", PASS if abs(net) < 1.5e11 else WARN, f"外資買賣超 {net / 1e8:,.1f} 億"
                      + ("（在 ±1,500 億內）" if abs(net) < 1.5e11 else "（單日超過 1,500 億極少見，請人工核對）")))
        if f is not None:
            c.append(_chk("主數字一致", PASS if net == f else FAIL, "主數字與外資及陸資金額相同" if net == f else f"主數字 {net} 與明細 {f} 不同"))
    return c


# ── 融資餘額 ──
def check_margin(hist: List[Dict]) -> List[Dict]:
    hist = [h for h in (hist or []) if isinstance(h, dict) and h.get("date")]
    if not hist:
        return [_chk("有資料", SKIP, "資料庫內還沒有融資餘額歷史")]
    last = hist[-1]
    c = [_date_ok(last.get("date"))]
    b = last.get("balance")
    c.append(_chk("餘額為正", PASS if isinstance(b, (int, float)) and b > 0 else FAIL,
                  f"融資餘額 {b:,.0f}" if isinstance(b, (int, float)) else "缺值"))
    if len(hist) >= 2 and isinstance(hist[-2].get("balance"), (int, float)) and hist[-2]["balance"] > 0 and isinstance(b, (int, float)):
        ch = (b - hist[-2]["balance"]) / hist[-2]["balance"] * 100
        ok = abs(ch) < 8
        c.append(_chk("單日變動", PASS if ok else WARN, f"比 {_iso(hist[-2]['date']) or hist[-2]['date']} 變動 {ch:+.2f}%"
                      + ("（在 ±8% 內）" if ok else "（超過 ±8%，請到證交所網頁人工核對）")))
    ds = [_iso(h["date"]) or str(h["date"]) for h in hist]
    c.append(_chk("日期排序不重複", PASS if ds == sorted(set(ds)) else FAIL, f"{len(ds)} 筆歷史，由舊到新、沒有重複" if ds == sorted(set(ds)) else "日期重複或順序錯亂"))
    return c


# ── 日行情（上市／上櫃）──
_COUNT = {"TSE": (700, 1400), "OTC": (600, 1200)}


def check_quotes(raw: Dict, market: str) -> List[Dict]:
    if not raw:
        return [_chk("有資料", SKIP, "記憶體內還沒有日行情")]
    key = "tse_quote_date" if market == "TSE" else "otc_quote_date"
    rows = [s for s in raw.get("stocks") or [] if s.get("market") == market]
    c = [_date_ok(raw.get(key))]
    lo, hi = _COUNT[market]
    c.append(_chk("檔數", PASS if lo <= len(rows) <= hi else WARN, f"{len(rows)} 檔（正常約 {lo}～{hi}）"))
    bad, jump, n = 0, [], 0
    for s in rows:
        o, h, l, cl = s.get("open"), s.get("high"), s.get("low"), s.get("close")
        if not all(_num(x) for x in (o, h, l, cl)) or not cl:
            continue
        n += 1
        if not (l <= min(o, cl) and max(o, cl) <= h):
            bad += 1
        p = s.get("change_pct")
        if isinstance(p, (int, float)) and abs(p) > 10.5 and not s.get("is_etf"):
            jump.append(s.get("code"))
    if rows:
        cov = 100.0 * n / len(rows)
        c.append(_chk("開高低收齊全", PASS if cov >= 90 else WARN,
                      f"{len(rows)} 檔中 {n} 檔有完整開高低收（{cov:.1f}%；暫停交易、整天沒成交的股票會缺，正常約 95% 以上）"))
    if n:
        c.append(_chk("高低價包住開收", PASS if bad <= max(1, n // 500) else FAIL,
                      f"{n} 檔中 {bad} 檔最低價／最高價沒包住開盤或收盤價"))
        c.append(_chk("漲跌幅", PASS if len(jump) <= 5 else WARN,
                      f"超過 ±10.5% 的有 {len(jump)} 檔" + (f"（{'、'.join(map(str, jump[:8]))}；新上市前 5 日不設漲跌幅屬正常）" if jump else "")))
    return c


# ── 跨來源 ──
def remember(item: str, source: str, date: Optional[str], values: Dict[str, float]) -> None:
    """抓到資料時記一份「日期＋關鍵數字」，同一天有兩個來源時就能比對。只記數字，幾百 bytes。"""
    try:
        if not date or not values:
            return
        with _lock:
            lst = [x for x in _seen.get((item, source), []) if x["date"] != date]
            lst.append({"date": date, "values": dict(values), "at": time.time()})
            _seen[(item, source)] = lst[-SEEN_MAX:]
        _compare(item)
    except Exception:
        pass


def _compare(item: str) -> None:
    with _lock:
        srcs = {s: lst for (i, s), lst in _seen.items() if i == item}
    if len(srcs) < 2:
        return
    from . import registry
    tier = {s["id"]: (0 if s.get("tier") == "official" else 1) for s in registry.get(item).get("sources") or []}
    names = sorted(srcs, key=lambda s: (tier.get(s, 1), s))      # 官方排前面（a＝官方）
    best = None
    for ia, a in enumerate(names):
        for b in names[ia + 1:]:
            da = {x["date"]: x for x in srcs[a]}
            for x in srcs[b]:
                y = da.get(x["date"])
                if y and (best is None or x["date"] > best[0]):
                    best = (x["date"], a, y["values"], b, x["values"])
    if not best:
        return
    date, a, va, b, vb = best
    diffs, fields = [], []
    for k in sorted(set(va) & set(vb)):
        x, y = va[k], vb[k]
        if not (isinstance(x, (int, float)) and isinstance(y, (int, float))):
            continue
        tol = max(1, abs(x) * 0.001)
        ok = abs(x - y) <= tol
        fields.append({"k": k, "a": x, "b": y, "diff": y - x, "pct": (round(100.0 * (y - x) / abs(x), 3) if x else None),
                       "tol": tol, "ok": ok})
        if not ok:
            diffs.append(f"{k}：{x:,} 對 {y:,}")
    only_a = sorted(set(va) - set(vb))
    only_b = sorted(set(vb) - set(va))
    # 沒有共同欄位＝無法比對（不是一致）；有欄位只在一邊＝比對不完整，最多算「需留意」（Codex 12/25）
    st = FAIL if diffs else SKIP if not fields else WARN if (only_a or only_b) else PASS
    newest = max((x["date"] for lst in srcs.values() for x in lst), default=date)
    res = {"date": date, "stale": date < newest, "a": a, "b": b, "keys": len(fields), "diffs": diffs, "fields": fields, "at": time.time(),
           "only_a": only_a, "only_b": only_b, "tolerance": "差距不超過 1 口或 0.1%（取大者）", "status": st}
    try:
        from . import history
        history.on_cross(item, res["status"], date)
    except Exception:
        pass
    with _lock:
        prev = _cross.get(item)
        _cross[item] = res
    if not prev or prev.get("date") != date or prev.get("status") != res["status"]:
        from . import ledger, registry
        nm = registry.get(item).get("name", item)
        ledger.event("cross", f"{nm} {date} 跨來源比對：" + ("一致" if not diffs else "不一致（" + "；".join(diffs[:3]) + "）"))
        if diffs:
            # 不一致時不歸責任何一方（無法判定誰錯）：另立「跨來源對帳」事件，等人工核對官方網頁
            ledger.note_failure_only(item, "_reconcile", "invalid",
                                     f"{date} {registry.source_name(item, a)} 對 {registry.source_name(item, b)}：" + "；".join(diffs[:3]))


def cross_results() -> Dict[str, Dict]:
    from . import registry
    out = {}
    with _lock:
        items = {k: dict(v) for k, v in _cross.items()}
    for item, r in items.items():
        r["a_name"], r["b_name"] = registry.source_name(item, r["a"]), registry.source_name(item, r["b"])
        out[item] = r
    return out


# ── 彙整 ──
def run_all() -> Dict[str, List[Dict]]:
    """各項資料的校驗結果（只讀記憶體／資料庫）。"""
    out: Dict[str, List[Dict]] = {}
    try:
        import taifex
        out.update(check_taifex(taifex._cache.get("v") or {}))
    except Exception as e:
        logger.debug(f"validate taifex: {e}")
    try:
        import data_fetcher as df
        ent = df._cache.get("foreign_total")
        out["foreign"] = check_foreign((ent or {}).get("data") or {})
    except Exception as e:
        logger.debug(f"validate foreign: {e}")
    try:
        from state_store import store
        out["margin"] = check_margin(store.get_meta("margin_balance_history", []) or [])
    except Exception as e:
        logger.debug(f"validate margin: {e}")
    try:
        import stock_universe as su
        raw = su._raw_mem_cache or {}          # 只看記憶體，不在網頁請求裡讀整份資料庫
        out["tse_quote"] = check_quotes(raw, "TSE")
        out["otc_quote"] = check_quotes(raw, "OTC")
    except Exception as e:
        logger.debug(f"validate quotes: {e}")
    try:
        _learned(out)
    except Exception as e:
        logger.debug(f"validate learned: {e}")
    for item, r in cross_results().items():
        out.setdefault(item, []).append(_chk(
            "跨來源比對", SKIP if r.get("stale") else r["status"],      # 已有較新的資料日、還沒有第二個來源可比：舊結果只列出來，不算到今天
            f"{r['date']} {r['a_name']} 對 {r['b_name']}："
            + ("（較新的一天還沒有第二個來源可比）" if r.get("stale") else "")
            + ("沒有共同欄位，無法比對" if not r["keys"] else
               f"{r['keys']} 個數字" + ("全部一致" if not r["diffs"] else "，不一致：" + "；".join(r["diffs"][:4]))
               + ("；有欄位只在一邊，比對不完整" if (r.get("only_a") or r.get("only_b")) else ""))))
    return out


# ── 依歷史學出來的範圍（baseline.py）──
_metrics: Dict[str, Dict[str, float]] = {}      # 本輪各項資料的觀測值，record() 時存進每日紀錄


def _past(item: str, key: str) -> List[float]:
    from . import history
    today = _today()
    return [float((c.get("m") or {})[key]) for d, c in sorted(history.daily(item).items())
            if d != today and isinstance((c.get("m") or {}).get(key), (int, float))]


def _k(item: str) -> float:
    from . import baseline, incidents
    fa = incidents.false_alarm_rules().get(incidents.inc_id(f"{item}|_validate|invalid"), 0)
    return baseline.k_for(fa)


def _learned(out: Dict[str, List[Dict]]) -> None:
    from . import baseline, history, registry
    m: Dict[str, Dict[str, float]] = {}
    try:
        import stock_universe as su
        raw = su._raw_mem_cache or {}
        for item, mk in (("tse_quote", "TSE"), ("otc_quote", "OTC")):
            n = sum(1 for x in raw.get("stocks") or [] if x.get("market") == mk)
            if n:
                m.setdefault(item, {})["rows"] = n
                out.setdefault(item, []).append(baseline.judge("檔數（和過去比）", n, _past(item, "rows"), " 檔",
                                                               k=_k(item), min_abs=15))
    except Exception:
        pass
    try:
        import taifex
        rows = (taifex._cache.get("v") or {}).get("pcr") or []
        last = rows[-1] if isinstance(rows, list) and rows else {}
        r = last.get("oi_ratio") if isinstance(last, dict) else None
        if isinstance(r, (int, float)):
            m.setdefault("taifex_pcr", {})["pcr"] = float(r)
            out.setdefault("taifex_pcr", []).append(baseline.judge("P/C 比（和過去比）", float(r), _past("taifex_pcr", "pcr"),
                                                                   "%", k=_k("taifex_pcr"), min_abs=8, fmt="{:,.1f}"))
    except Exception:
        pass
    today = _today()
    for it in registry.ITEMS:
        days = history.daily(it["key"])
        cur = sorted((days.get(today) or {}).get("ms") or [])
        if len(cur) < 1:
            continue
        p50 = cur[len(cur) // 2]
        past = []
        for d, c in sorted(days.items()):
            ms = sorted(c.get("ms") or [])
            if d != today and ms:
                past.append(ms[len(ms) // 2])
        j = baseline.judge("抓取耗時（和過去比）", p50, past, " 毫秒", k=_k(it["key"]), min_abs=500)
        if j["status"] == "warn" and p50 < (j.get("learned") or {}).get("median", 0):
            j["status"] = "pass"                     # 比平常快不是問題
        out.setdefault(it["key"], []).append(j)
    with _lock:
        _metrics.clear()
        _metrics.update(m)


def worst(checks: List[Dict]) -> str:
    st = [c["status"] for c in checks or []]
    return FAIL if FAIL in st else WARN if WARN in st else PASS if PASS in st else SKIP


def record(results: Optional[Dict[str, List[Dict]]] = None) -> None:
    """排程（freshness.job_poll，每 10 分鐘）呼叫：不通過的記進失敗學習簿（原因 invalid），站主監控頁看得到。"""
    from . import ledger
    results = results if results is not None else run_all()
    try:
        from . import history
        with _lock:
            mets = {k: dict(v) for k, v in _metrics.items()}
        for item, checks in results.items():
            history.on_check(item, worst(checks), mets.get(item))
    except Exception:
        pass
    for item, checks in results.items():
        bad = [c for c in checks if c["status"] == FAIL]
        if bad:
            ledger.event("valid", f"{item} 校驗不通過：" + "；".join(f"{c['check']}（{c['detail']}）" for c in bad[:2]))
            ledger.note_failure_only(item, "_validate", "invalid", "；".join(c["detail"] for c in bad[:2]))


_daily = {"date": None, "tries": 0, "next": 0.0}
CROSS_TRIES = 3
CROSS_GAP = 1800.0


_cross_lock = threading.Lock()


def daily_cross(now: Optional[datetime] = None) -> Optional[str]:
    """背景執行緒呼叫；FinMind 慢時前一輪還沒結束，這一輪直接略過（12/26 健檢：避免兩條重疊）。"""
    if not _cross_lock.acquire(blocking=False):
        return None
    try:
        return _daily_cross(now)
    finally:
        _cross_lock.release()


def _daily_cross(now: Optional[datetime] = None) -> Optional[str]:
    """每天一次（freshness.job_poll 呼叫）：官方期貨三大法人到齊後，用 FinMind 同一天的數字對一次帳。
    FinMind 本來就是補位來源、有自己的快取與額度保護；一天只多 1 輪查詢。回傳對帳的日期（沒做回 None）。"""
    try:
        import taifex
        fut = ((taifex._cache.get("v") or {}).get("futures") or {})
        d = fut.get("date")
        if not d or fut.get("source") == "finmind" or _daily["date"] == d:
            return None
        if taifex._need_newer(d):
            return None                          # 官方還沒到應有日期，先不對帳
        src_lbl = str((taifex._cache.get("v") or {}).get("futures_source") or "")
        if "OpenAPI" in src_lbl:
            off = "taifex_openapi"
        elif "開放資料檔" in src_lbl:
            off = "taifex_opendata"
        elif src_lbl:
            off = "taifex_web"
        else:
            return None                          # 不知道官方資料是哪個來源抓的，不推定（Codex 12/25）
        taifex._remember_fut(off, fut)
        with _lock:
            have = any(x["date"] == d for x in _seen.get(("taifex_futures", "finmind_fut"), []))
        if not have:
            # 只在真的比到同一天才算今天做完；FinMind 還沒更新、額度不足或失敗時，30 分鐘後再試，一天最多 3 次
            if _daily.get("tried_for") != d:
                _daily.update({"tried_for": d, "tries": 0, "next": 0.0})
            if _daily["tries"] >= CROSS_TRIES or time.time() < _daily["next"]:
                return None
            _daily["tries"] += 1
            _daily["next"] = time.time() + CROSS_GAP
            import finmind_data as finmind
            fm = finmind.futures_inst()
            if fm.get("ok"):
                taifex._remember_fut("finmind_fut", fm)
            with _lock:
                have = any(x["date"] == d for x in _seen.get(("taifex_futures", "finmind_fut"), []))
            if not have:
                return None
        _daily["date"] = d
        return d
    except Exception as e:
        logger.debug(f"validate daily_cross: {e}")
        return None


def reset() -> None:
    with _lock:
        _seen.clear()
        _cross.clear()
        _metrics.clear()
    _daily.update({"date": None, "tries": 0, "next": 0.0, "tried_for": None})
