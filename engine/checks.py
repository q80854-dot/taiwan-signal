"""把第二層規則套到「已經存下的資料」上（2026-12-27，OPS-1227-DATA-QUALITY）。不連外、不改任何正式資料。

來源：research_archive 每天 18:40 存的官方原檔（處置、注意、停牌、除權息預告、集保）、資料引擎的官方行情、
macro_official 已存的序列，以及正式抓取順手記下的財報代號、類股指數、盤中每輪涵蓋。
結果存 meta engine_checks（最近一次的明細＋30 天的狀態），站主 API /api/admin/engine 的 checks 看得到。
"""
import csv
import io
import json
import logging
import threading
import time
from datetime import date, datetime, timedelta, timezone
from typing import Dict, List, Optional

from . import bardiff, observe, parse, rules, store as es
from .expect import Verdict

logger = logging.getLogger(__name__)
_TPE = timezone(timedelta(hours=8))
KEY, KEY_FIN, KEY_IDX, KEY_ROUNDS = "engine_checks", "engine_statement_codes", "engine_index_last", "engine_rounds"
KEEP_DAYS = 30
ROUND_TARGET_S = 420                       # 快照每 5 分鐘一輪，留 2 分鐘餘裕
_FIN_KINDS = ("ci", "basi", "bd", "fh", "ins", "mim")
# 官方規格書（OpenAPI swagger）的欄位名，沒有對過真檔；對不上時結果是「找不到欄位」，不會當成齊全
INDEX_FIELDS = ("指數", "收盤指數", "漲跌", "漲跌百分比", "日期")
_lock = threading.Lock()
_seen: Dict = {"day": None, "at": {}}      # 盤中：代號 → 今天最近一次拿到報價的 epoch


# ── research_archive 的官方原檔 ──
_EVENTS = (("twse_disposal", "處置（上市）", "Code", "Date"), ("tpex_disposal", "處置（上櫃）", "SecuritiesCompanyCode", "Date"),
           ("twse_notice", "注意（上市）", "Code", "Date"), ("tpex_notice", "注意（上櫃）", "SecuritiesCompanyCode", "Date"),
           ("twse_halt", "暫停交易（上市）", "Code", "TradingHaltDate"), ("tpex_halt_today", "暫停交易（上櫃）", "SecuritiesCompanyCode", "Date"),
           ("twse_exright_preview", "除權息預告（上市）", "Code", "Date"),
           ("tpex_exright_preview", "除權息預告（上櫃）", "SecuritiesCompanyCode", "ExRrightsExDividendDate"))   # 櫃買欄名原文就多一個 r


def _snaps(source: str, n: int = 2) -> Dict:
    """最近 n 份成功的原檔（新到舊）與最近一次是不是失敗。"""
    import research_archive as ra
    from state_store import store
    ra.ensure_table()
    with store._conn() as c:
        rs = c.execute("SELECT id, status, snap_date FROM research_snapshots WHERE source=? ORDER BY id DESC LIMIT 40", (source,)).fetchall()
    ok = [r["id"] for r in rs if r["status"] == "ok"][:n]
    return {"ids": ok, "failed": bool(rs) and rs[0]["status"] != "ok"}


def _json(snap_id: int) -> Optional[List[Dict]]:
    import research_archive as ra
    body, _ = ra.content(snap_id)
    j = json.loads(body.decode("utf-8-sig")) if body else None
    return j if isinstance(j, list) else None


def _cash_tbd(r: Dict) -> bool:
    return "息" in str(r.get("Exdividend") or r.get("ExRrightsExDividend") or "") and rules.num(r.get("CashDividend")) is None


def events(today: str) -> Dict[str, Dict]:
    out = {}
    for src, name, code, dt in _EVENTS:
        s = _snaps(src)
        rows = None if s["failed"] or not s["ids"] else _json(s["ids"][0])
        prev = _json(s["ids"][1]) if rows is not None and len(s["ids"]) > 1 else None
        v = rules.judge_events(rows, code, dt, parse.to_date, today, prev, _cash_tbd if src.endswith("exright_preview") else None)
        out[src] = dict(rules.pack(v), name=name)
    return out


def tdcc(today: str, old: Optional[Dict]) -> Dict[str, Dict]:
    """集保每週一份、約 6 萬列；同一份原檔不重算。"""
    import research_archive as ra
    ids = _snaps("tdcc_holding_dist", 1)["ids"]
    name = "集保股權分散（週）"
    if not ids:
        return {"tdcc": dict(rules.pack(Verdict("unverified", notes=["沒有存檔"])), name=name)}
    if old and old.get("snap") == ids[0] and old.get("ver") == rules.RULES_VERSION and old.get("status") != "unverified":
        return {"tdcc": old}
    body, _ = ra.content(ids[0])
    g: Dict[str, Dict[str, int]] = {}
    days = set()
    rd = csv.reader(io.StringIO((body or b"").decode("utf-8-sig")))
    if [x.strip() for x in next(rd, [])[:5]] != ["資料日期", "證券代號", "持股分級", "人數", "股數"]:
        return {"tdcc": dict(rules.pack(Verdict("partial", notes=["表頭和已知格式不同"])), name=name, snap=ids[0])}
    for r in rd:
        if len(r) >= 5 and rules.num(r[4]) is not None:
            g.setdefault(r[1].strip(), {})[r[2].strip()] = int(rules.num(r[4]))
            days.add(r[0].strip())
    day = parse.to_date(max(days)) if days else None
    a, b = observe.companies("TSE", today), observe.companies("OTC", today)
    uni = {c.code for c in a + b if not (c.listed and c.listed > (day or today))} if a and b else None
    return {"tdcc": dict(rules.pack(rules.judge_ladder(g, uni)), name=name, snap=ids[0], data_date=day)}


# ── 資料引擎的官方行情：參考價和前一個收盤價不同的 ──
def _prev_trading(day: str) -> Optional[str]:
    d = date.fromisoformat(day)
    for _ in range(20):
        d -= timedelta(days=1)
        if observe.is_trading(d):
            return d.isoformat()
    return None


def corp_actions(day: str) -> Dict[str, Dict]:
    out = {}
    for ds, name, px in (("tse_quote", "參考價異動（上市）", "ClosingPrice"), ("otc_quote", "參考價異動（上櫃）", "Close")):
        key = f"corp_action_{ds[:3]}"
        now, p = observe.rows_as_of(ds, day), _prev_trading(day)
        last = observe.rows_as_of(ds, p) if p else None
        if not now or not last:
            out[key] = dict(rules.pack(Verdict("unverified", notes=["少了當天或前一個交易日的官方行情"])), name=name)
            continue
        ref = {}
        for c, r in now.items():
            a, b = rules.num(r.get(px)), rules.num(r.get("Change"))         # 除權息當天官方可能寫文字，不能算就略過
            if a and b is not None:
                ref[c] = round(a - b, 4)
        close = {c: rules.num(last[c].get(px)) for c in ref if c in last}
        halted = {c for c in ref if not close.get(c)}
        older = [r["data_date"] for r in es.days(15, ds) if r["data_date"] < p and r["content_hash"]] if halted else []
        left = set(halted)
        for d in older[:10]:                                               # 停牌的往前找最後一個收盤價
            if not left:
                break
            rows = observe.rows_as_of(ds, d) or {}
            for c in list(left):
                x = rules.num((rows.get(c) or {}).get(px))
                if x:
                    close[c] = x
                    left.discard(c)
        ex = bardiff._ex_codes(p, day) if ds == "tse_quote" else set()
        v = Verdict("complete", None)
        for c in sorted(ref):
            why = rules.corporate_action(close.get(c), ref[c], c in ex, c in halted)
            if why:
                v.explained.setdefault(why, []).append(c)
        if ds == "otc_quote":
            v.notes.append("沒有保存上櫃除權息清單，除權息會列在「原因不明」")
        out[key] = dict(rules.pack(v), name=name, data_date=day)
    return out


# ── 總經序列 ──
# 2025/10 美國政府停擺，勞工統計局公告當月 CPI 與家戶調查（失業率）不補做、不公布；
# 少了 2025/10 的指數，2026/10 的年增率也就算不出來。https://www.bls.gov/cpi/additional-resources/2025-federal-government-shutdown-impact-cpi-faq.htm
NOT_RELEASED = {"us_cpi_yoy": ("2025-10", "2026-10"), "us_unemp": ("2025-10",)}


def _gap_ok(freq: str):
    if freq == "M":
        return lambda a, b: (int(b[:4]) * 12 + int(b[5:7])) - (int(a[:4]) * 12 + int(a[5:7])) == 1
    return lambda a, b: (date.fromisoformat(b) - date.fromisoformat(a)).days <= 12      # 日資料：含春節連假


def series(today: date) -> Dict[str, Dict]:
    import macro_official as mo
    mo._load()
    out = {}
    for key, (name, _u, freq, src, *_r) in mo.SERIES.items():
        if freq == "S":                                                    # 不定期調整的利率：沒有固定期別可查
            continue
        ks = [p[0] for p in mo._have(src, key)]
        lag = mo.SOURCES[src]["lag"]
        due = mo._period_end(ks[-1]) + timedelta(days=lag) if ks and lag else None
        out[f"macro_{key}"] = dict(rules.pack(rules.judge_series(ks, due, today, _gap_ok(freq), NOT_RELEASED.get(key, ()))), name=name)
    return out


# ── 正式抓取順手記下的（抓取端呼叫；引擎沒開就不做，任何錯誤都不影響抓取）──
def _guard(fn):
    def w(*a, **k):
        try:
            if observe.enabled():
                fn(*a, **k)
        except Exception as e:
            logger.debug(f"engine.checks {fn.__name__}: {type(e).__name__}")
    w.__name__, w.__doc__ = fn.__name__, fn.__doc__
    return w


@_guard
def note_statement(rows: Dict[str, Dict], failed) -> None:
    """official_pack 抓完六張綜合損益表後呼叫：只記代號，不存數字。failed：這次沒抓到的 (市場, 表別)。"""
    from state_store import store
    out: Dict[str, Dict] = {}
    for mk in ("L", "O"):
        t = {k: [] for k in _FIN_KINDS if (mk, k) not in failed}
        per: Dict[str, int] = {}
        for c, r in rows.items():
            if r.get("_market") == mk and r.get("_kind") in t:
                t[r["_kind"]].append(c)
                q = f"{r.get('年度') or r.get('Year')}Q{r.get('季別') or r.get('Season')}"
                per[q] = per.get(q, 0) + 1
        out[mk] = {"tables": t, "period": max(per, key=per.get) if per else None}
    store.set_meta(KEY_FIN, dict(out, at=datetime.now(_TPE).isoformat(timespec="seconds")))


@_guard
def note_index(rows) -> None:
    """index_contrib 抓到大盤統計（MI_INDEX）時呼叫。"""
    from state_store import store
    name, close, sign, pct, dt = INDEX_FIELDS
    st, old = store.read_meta(KEY_IDX)
    if st == "error":
        return
    old = old if isinstance(old, dict) else {}
    if not isinstance(rows, list) or not rows or not all(isinstance(r, dict) and name in r and close in r for r in rows):
        store.set_meta(KEY_IDX, dict(old, error=f"找不到欄位 {name}／{close}", at=datetime.now(_TPE).isoformat(timespec="seconds")))
        return
    day = parse.to_date(rows[0].get(dt))
    if day and day == old.get("date") and not old.get("error"):
        return
    pts = {str(r[name]).strip(): rules.num(r[close]) for r in rows if str(r[name]).strip()}
    chg = {str(r[name]).strip(): rules.num(r.get(pct)) for r in rows}
    v = rules.judge_index(pts, set(old.get("members") or []) or None, chg)
    store.set_meta(KEY_IDX, {"date": day, "members": sorted(set(old.get("members") or []) | set(pts)), "result": rules.pack(v),
                             "at": datetime.now(_TPE).isoformat(timespec="seconds")})


@_guard
def note_round(codes, snap: Dict, now: datetime) -> None:
    """盤中快照每輪呼叫：全部股票裡，7 分鐘內拿到過今日報價的比例。"""
    from state_store import store
    day, t = now.strftime("%Y-%m-%d"), now.timestamp()
    with _lock:
        if _seen["day"] != day:
            _seen.update(day=day, at={})
        for k in ("quotes", "quotes_cnyes", "quotes_yahoo", "quotes_fugle"):
            for c, q in (snap.get(k) or {}).items():
                if len(q) > 4 and q[4] == day:
                    _seen["at"][c] = t
        r = rules.judge_rounds({c: (t - _seen["at"][c] if c in _seen["at"] else None) for c in codes}, ROUND_TARGET_S)
    if not r["n"]:
        return
    st, old = store.read_meta(KEY_ROUNDS)
    if st == "error":
        return
    m = dict(old or {})
    d = dict(m.get(day) or {"rounds": 0, "sum": 0.0, "min": None, "min_at": None})
    d["rounds"] += 1
    d["sum"] = round(d["sum"] + r["rate"], 4)
    if d["min"] is None or r["rate"] < d["min"]:
        d["min"], d["min_at"] = r["rate"], now.strftime("%H:%M")
    d.update(n=r["n"], last=r["rate"], never=len(r["none"]), never_codes=r["none"][:20])
    m[day] = d
    store.set_meta(KEY_ROUNDS, {k: m[k] for k in sorted(m)[-KEEP_DAYS:]})


def statement(today: date) -> Dict[str, Dict]:
    from state_store import store
    rec = store.get_meta(KEY_FIN, None) or {}
    out = {}
    for mk, mkt, name in (("L", "TSE", "綜合損益（上市）"), ("O", "OTC", "綜合損益（上櫃）")):
        x = rec.get(mk) or {}
        per = str(x.get("period") or "")
        if not per or "Q" not in per or not per.replace("Q", "").isdigit():
            v = Verdict("unverified", notes=["還沒有抓取紀錄"])
        else:
            y, q = int(per.split("Q")[0]) + 1911, int(per.split("Q")[1])
            end = (date(y + (q == 4), q * 3 % 12 + 1, 1) - timedelta(days=1)).isoformat()
            v = rules.judge_statement({k: set(c) for k, c in x["tables"].items()}, _FIN_KINDS, observe.companies(mkt, today.isoformat()),
                                      today, rules.statement_deadline(y, q, observe.is_trading), end)
        out[f"income_{mkt.lower()}"] = dict(rules.pack(v), name=name, period=per or None, at=rec.get("at"))
    return out


# ── 入口 ──
def run(day: str, now: Optional[datetime] = None) -> Dict:
    """早上定案複查之後跑一次。day＝這次複查的資料日。每一組各自獨立，一組出錯不影響其他組。"""
    from state_store import store
    now = now or datetime.now(_TPE)
    today, t0 = now.date(), time.monotonic()
    st, old = store.read_meta(KEY)
    if st == "error":
        raise RuntimeError("無法讀取先前的檢查結果")
    old = old if isinstance(old, dict) else {}
    items: Dict[str, Dict] = {}
    for name, fn in (("events", lambda: events(today.isoformat())), ("tdcc", lambda: tdcc(today.isoformat(), (old.get("items") or {}).get("tdcc"))),
                     ("corp", lambda: corp_actions(day)), ("series", lambda: series(today)), ("statement", lambda: statement(today))):
        try:
            items.update(fn())
        except Exception as e:
            logger.warning(f"資料引擎內容檢查 {name}：{type(e).__name__} {str(e)[:120]}")
            items[f"error_{name}"] = {"status": "error", "name": name, "notes": [type(e).__name__], "missing": [], "explained": {}}
    ix = store.get_meta(KEY_IDX, None) or {}
    items["sector_index"] = dict(ix["result"] if ix.get("result") and not ix.get("error") else
                                 rules.pack(Verdict("partial" if ix.get("error") else "unverified", notes=[ix.get("error") or "還沒有抓取紀錄"])),
                                 name="大盤與類股指數", data_date=ix.get("date"))
    hist = {d: v for d, v in (old.get("history") or {}).items() if d > (today - timedelta(days=KEEP_DAYS)).isoformat()}
    hist[today.isoformat()] = {k: v["status"] for k, v in items.items()}
    out = {"at": now.isoformat(timespec="seconds"), "day": day, "secs": round(time.monotonic() - t0, 1), "items": items, "history": hist}
    if not store.set_meta(KEY, out):
        raise RuntimeError("檢查結果寫入失敗")
    return out


def snapshot() -> Dict:
    from state_store import store
    st, m = store.read_metas([KEY, KEY_ROUNDS])
    if st != "ok":
        return {"error": True}
    r = m.get(KEY_ROUNDS) or {}
    return {"last": m.get(KEY), "rounds": [dict(v, date=d, avg=round(v["sum"] / v["rounds"], 4)) for d, v in sorted(r.items(), reverse=True)][:10],
            "round_target_sec": ROUND_TARGET_S}
