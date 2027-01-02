"""站主驗收表（2026-12-31，總帳 193）：站主訂的 13 項標準，逐項由程式從既有紀錄計算，不是手動打勾。

- 計算只讀：查資料庫與記憶體，不對外連線。每一項各自 try，一項讀不到不影響其他項。
- 每天早上存一筆當天結果（save_day），用來看趨勢；由達成轉為未達成時由排程通知站主一次。
- 狀態：met 達成、missed 未達成、short 紀錄還不夠久、none 還沒量過、unk 無法讀取。只有 met 才算過。
- 量法與已知的盲點寫在每一列的 how，畫面照樣顯示；標準是站主訂的，程式不可自行放寬（tests/test_acceptance_1231.py 釘住）。
"""
import logging
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Callable, Dict, List, Optional

logger = logging.getLogger(__name__)
_TPE = timezone(timedelta(hours=8))
DAYS = 30
MIN_DAYS = 20                        # 紀錄滿 20 天（或 20 個交易日）才判達成
UP_PCT, ONTIME_PCT, RECON_PCT = 99.9, 99.5, 99.9
API_MS, SCAN_MIN = 1000, 5.0
RTO_MIN, RPO_MIN = 30, 15
# 真的做過的演練才寫進來。rto＝從壞掉到恢復服務幾分鐘；rpo＝最多會少掉幾分鐘的資料；沒量到就是 None
DRILLS = ({"date": "2026-12-26", "rto": None, "rpo": None, "note": "資料庫還原 3 分 18 秒；整個網站改接還原後的資料庫還沒演練"},)
DRILL_KEY = "drill_log"              # 實際做過的演練紀錄（含伺服器時間戳與證據）；DRILLS 是沒有 DB 紀錄時的基準後備


def _drill_records() -> List[Dict]:
    """演練紀錄：程式內建的基準那筆，接上資料庫裡有時間戳與證據的實際演練，舊到新。資料庫讀不到就只用基準。"""
    from state_store import store
    st, v = store.read_meta(DRILL_KEY)
    extra = [x for x in v if isinstance(x, dict)] if st == "ok" and isinstance(v, list) else []
    return list(DRILLS) + extra


def record_drill(rec: Dict) -> bool:
    """做完一次故障還原／切換演練後存一筆（自動補伺服器時間戳），給排程或站主呼叫。只新增、不覆寫、不對外連線。
    rec 例：{"date": "2027-01-04", "rto": 12, "rpo": 5, "note": "...", "evidence": "還原日誌連結或摘要"}。"""
    from state_store import store
    st, v = store.read_meta(DRILL_KEY)
    log = [x for x in v if isinstance(x, dict)] if st == "ok" and isinstance(v, list) else []
    return store.set_meta(DRILL_KEY, (log + [{**rec, "at": int(time.time())}])[-200:])


def _r(status: str, value: str, how: str, period: str = "") -> Dict:
    return {"status": status, "value": value, "how": how, "period": period}


def _pct(ok: int, n: int) -> str:
    from engine.score import pct_floor
    v = pct_floor(ok, n)
    return "—" if v is None else f"{v:g}%"


def _day(s: str) -> str:
    return str(s or "").replace("-", "/")


def _judge(ok: int, n: int, target: float, enough: bool) -> str:
    """整數比較，不先捨入。低於目標就是未達成（紀錄再少也一樣）；達標但紀錄不夠久，先寫紀錄不足。"""
    if ok * 1000 < round(target * 10) * n:
        return "missed"
    return "met" if enough else "short"


def up(now: datetime) -> Dict:
    import uptime
    h = uptime.history(DAYS, now)
    how = "每分鐘記一次程式和資料庫是否正常，沒有記到就算中斷。不到一分鐘的中斷，以及平台或網路的問題，要靠站外監控"
    if not h["total"]:
        return _r("none", "—", how)
    allowed = DAYS * 1440 * (100 - UP_PCT) / 100
    st = "missed" if h["down"] > allowed else "met" if len(h["days"]) >= DAYS else "short"      # 30 天可中斷 43 分鐘，用完就是未達成
    return _r(st, f"{_pct(h['up'], h['total'])}，中斷 {h['down']} 分鐘", how, f"{_day(h['since'])} 起 {len(h['days'])} 天")


def ontime(now: datetime) -> Dict:
    """每日官方資料在資料日當天 24:00 前第一次抓到。期交所的三份官方隔天清晨才換檔，不算在內。"""
    import freshness
    from engine import catalog, store as es
    same = catalog.SAME_DATA                              # 同一份官方資料有兩個出口時合成一項，任一個當天先拿到就算準時
    keys = {k for k, d in catalog.DATASETS.items() if k not in same and d.period == "day" and catalog.SLOT_NIGHT in d.slots and d.market != "TAIFEX"}
    lo = (now.date() - timedelta(days=45)).isoformat()
    with es._db() as c:
        rows = [{"dataset": same.get(r["dataset"], r["dataset"]), "data_date": r["data_date"], "first_seen_at": r["first_seen_at"]} for r in
                c.execute("SELECT dataset, data_date, first_seen_at FROM engine_day WHERE data_date>=? AND data_date<?", (lo, now.date().isoformat())).fetchall()]
    dates = {r["data_date"] for r in rows if r["dataset"] in keys and len(r["data_date"]) == 10}
    d = datetime.fromisoformat(min(dates)) if dates else now.replace(tzinfo=None)
    while d.date() < now.date():                          # 整天一份都沒有的交易日也要列進來
        dates |= {d.strftime("%Y-%m-%d")} if freshness.is_trading_day(d) else set()
        d += timedelta(days=1)
    dates = sorted(dates)[-DAYS:]
    # 分母是「交易日 × 應該有的資料」：那天整份沒抓到、連紀錄都沒有的也算沒準時。每份資料從它第一次出現那天起算
    seen, began = {}, {}
    for r in rows:
        if r["dataset"] in keys and r["data_date"] in dates:
            at = (r["dataset"], r["data_date"])
            seen[at] = seen.get(at, False) or str(r["first_seen_at"] or "9")[:10] <= r["data_date"]
            began[r["dataset"]] = min(began.get(r["dataset"], "9"), r["data_date"])
    want = [(k, d) for k, a in began.items() for d in dates if d >= a]
    n, ok, days = len(want), sum(seen.get(x, False) for x in want), dates
    how = f"{len(keys)} 份每日官方資料，在當天 24:00 前抓到的比例"
    if not n:
        return _r("none", "—", how)
    # 各份資料至少有 MIN_DAYS 日的應到紀錄才算驗收通過；尚未登記的資料不能悄悄被排除後報達成。
    per_key_days = {k: sum(d >= began[k] for d in days) if k in began else 0 for k in keys}
    ready = sum(v >= MIN_DAYS for v in per_key_days.values())
    missing = len(keys - began.keys())
    how += f"；完整應到 {len(keys)}×{len(days)}＝{len(keys) * len(days)} 格（{len(keys)} 份每日官方資料 × {len(days)} 個交易日）"
    how += f"；已納入 {len(began)}/{len(keys)} 份、滿 {MIN_DAYS} 個交易日 {ready}/{len(keys)} 份"
    if missing:
        how += f"（{missing} 份尚無紀錄；目前比例只代表已納入資料）"
    return _r(_judge(ok, n, ONTIME_PCT, ready == len(keys)), f"{_pct(ok, n)}（{ok}／{n}）", how, f"{len(days)} 個交易日")


def recon(now: datetime) -> Dict:
    from engine import score
    s = score.build(now)
    n, d = s["compared"], s["diff"]
    how = "掃描存下的收盤價和官方原始檔逐檔比對。除權息、還原價不算不符；吻合率只計已比對到的個股，覆蓋率另看有原檔可比對的交易日"
    if "收盤核對" in s["failed"]:
        raise RuntimeError("收盤核對紀錄無法讀取")
    if not n:
        return _r("none", "—", how)
    k, span = sum(1 for x in s["days"] if x.get("compared")), len(s["days"])
    how += f"；覆蓋 {k}／{span} 個資料日（{_pct(k, span)}）、累計核對 {n:,} 檔"
    return _r(_judge(n - d, n, RECON_PCT, k >= MIN_DAYS), f"{_pct(n - d, n)}（{d} 檔不符／{n:,}）", how, f"{k} 個交易日")


def _slo(fn) -> Callable[[datetime], Dict]:
    def f(now: datetime) -> Dict:
        import ops_center
        x = getattr(ops_center, fn)()
        st = {"met": "met", "missed": "missed", "insufficient": "short"}.get(x.get("status"), "unk")
        return _r(st, x.get("value_text") or "—", x.get("reason") or f"目標 {x.get('target_text')}", x.get("period") or "")
    return f


def api(now: datetime) -> Dict:
    import mem_watch
    h = mem_watch.http_history(DAYS, now)
    day = [(x["p95_ms"], d) for d, x in h.items() if x["n"] >= 100 and x["p95_ms"] is not None]
    how = "全站所有請求，每天各自計算，取最慢的一天"
    if not day:
        return _r("none", "—", how)
    ms, d = max(day)
    st = "missed" if ms > API_MS else "met" if len(day) >= MIN_DAYS else "short"
    return _r(st, f"最慢 {_day(d)[5:]}，95% 在 {ms} 毫秒內", how, f"{len(day)} 天")


def scan(now: datetime) -> Dict:
    import freshness
    from recon import slot_of_run
    from state_store import store
    lo = (now.date() - timedelta(days=45)).isoformat()
    with store._conn() as c:
        rows = c.execute("SELECT scan_date, duration_min, run_id FROM scan_history WHERE scan_date>=? ORDER BY id DESC", (lo,)).fetchall()
    runs = [r for r in rows if slot_of_run(r["run_id"]) == "1630" and r["duration_min"]]
    v = [float(r["duration_min"]) for r in runs][:DAYS]
    how = "16:30 盤後掃描每一場的時間，最久的一場也要在 5 分鐘內；完全沒跑的交易日也算沒達成"
    if not v:
        return _r("none", "—", how)
    # 以「每日應執行場次」驗收：整天沒跑的交易日也要列入分母，不只看有紀錄的幾場
    done = {str(r["scan_date"])[:10] for r in runs}
    d, want = now.replace(tzinfo=None) - timedelta(days=1), set()
    while len(want) < DAYS and d.date().isoformat() >= lo:
        if freshness.is_trading_day(d):
            want.add(d.strftime("%Y-%m-%d"))
        d -= timedelta(days=1)
    miss = sorted(want - done)
    m = sorted(v)[len(v) // 2]
    enough = len(v) >= MIN_DAYS and not miss                                      # 逾時＝未達成（優先）；覆蓋不足只能降為紀錄不足，不放寬
    st = "missed" if max(v) > SCAN_MIN else "met" if enough else "short"
    how += f"；近窗應執行 {len(want)} 個交易日、已執行 {len(done)} 場" + (f"（{len(miss)} 天完全沒跑）" if miss else "")
    return _r(st, f"中位數 {m:.1f} 分，最久 {max(v):.1f} 分", how, f"{len(v)} 場")


def _drill(key: str, limit: int) -> Callable[[datetime], Dict]:
    def f(now: datetime) -> Dict:
        recs = _drill_records()
        done = [x for x in recs if x.get(key) is not None]
        if not done:
            last = recs[-1] if recs else {}
            return _r("none", "—", last.get("note") or "還沒演練", _day(last.get("date")) if last else "")
        x = done[-1]
        ev = "；有存證" if x.get("evidence") else ""         # 有時間戳與證據的那份優先；都沒有時沿用基準那筆
        return _r("met" if x[key] <= limit else "missed", f"{x[key]:g} 分鐘", (x.get("note") or "") + ev, _day(x.get("date")))
    return f


def vuln(now: datetime) -> Dict:
    import vuln_watch
    s = vuln_watch.summary()
    how = "每天拿正式環境真正裝著的套件，比對公開弱點資料。程式本身的弱點靠每次修改的自動檢查與定期審查"
    due = now.hour * 60 + now.minute >= 6 * 60                 # 每天 05:29 比對；之前先看昨天的
    if not s["ok"] or s["part"] or (due and not s.get("today")):
        return _r("unk", "—", "今天沒有完整比對，不能當成沒有弱點", f"上次成功 {datetime.fromtimestamp(s['ok_at'], _TPE):%m/%d %H:%M}" if s.get("ok_at") else "")
    bad = [x for x in s["items"] if x["scope"] == "prod" and (x["sev"] in ("CRITICAL", "HIGH") or x["kev"])]
    raw = [x for x in s["items"] if x["scope"] == "prod" and not x["sev"] and x not in bad]
    if raw and not bad:
        return _r("unk", f"{len(raw)} 個未評級", "有弱點還沒有公開的嚴重程度，不能當成沒有重大弱點", f"比對 {s['n']} 個套件")
    return _r("missed" if bad else "met", f"{len(bad)} 個" + (f"，另有 {len(raw)} 個未評級" if raw else ""), how, f"比對 {s['n']} 個套件")


def tests(now: datetime) -> Dict:
    import control_room
    from state_store import store
    st, src = store.read_meta("ver_src:" + control_room.commit())
    if st == "error" or not isinstance(src, dict) or src.get("s") not in ("ok", "fail"):
        return _r("unk", "—", "上線後約 20 分鐘會向 GitHub 核對，還查不到結果")
    ok = src["s"] == "ok"
    return _r("met" if ok else "missed", "全部通過" if ok else "有沒通過的", "線上這一版在合併前的全部自動測試，以及內容是否和測過的相同", control_room.commit()[:7])


def _desk_log() -> List[Dict]:
    """下單台逐日核對的滾動紀錄（交易日歷史與累積樣本）；沒有或讀不到就回空，只影響顯示、不影響最近一次的判定。"""
    from state_store import store
    st, v = store.read_meta("desk_recon_log")
    return [x for x in v if isinstance(x, dict)] if st == "ok" and isinstance(v, list) else []


def desk(now: datetime) -> Dict:
    """只讀下單排程收盤後寫下的結果；下單台只准交易模組引用，這裡不碰。"""
    from state_store import store
    st, v = store.read_meta("desk_recon")
    how = "每個交易日收盤後，下單台和券商端逐筆核對，股數、金額、狀態都要相同"
    if st == "error":
        raise RuntimeError("核對結果無法讀取")
    if not isinstance(v, dict):
        return _r("none", "—", "還沒有送出過委託")
    if v.get("s") not in ("ok", "bad"):
        return _r("unk", "—", "最近一次沒有完成核對")
    at = datetime.fromtimestamp(v["at"], _TPE).strftime("%Y/%m/%d %H:%M")
    log = _desk_log()
    if log:                                                  # 交易日歷史與累積樣本
        how += f"；累計核對 {sum(int(x.get('n') or 0) for x in log):,} 筆、{len({str(x.get('day') or '')[:10] for x in log if x.get('day')})} 個交易日"
    od = f"；最近一次核對已是 {(now - datetime.fromtimestamp(v['at'], _TPE)).days} 天前" if (now - datetime.fromtimestamp(v["at"], _TPE)).days >= 5 else ""      # 逾期提示，不改判定
    if v["s"] == "ok" and not v.get("n"):
        return _r("none", "—（0 筆）", how + "；最近一輪沒有委託可供核對" + od, at)
    return _r("met", f"差 0 股 0 元（{v['n']} 筆）", how + od, at) if v["s"] == "ok" else _r("missed", f"{v['bad']} 處不同", how + od, at)


ROWS = (
    ("up", "網站可用率", f"≥ {UP_PCT}%", up),
    ("ontime", "官方資料準時", f"≥ {ONTIME_PCT}%", ontime),
    ("recon", "官方對帳吻合", f"≥ {RECON_PCT}%", recon),
    ("home", "首頁速度", "95% 在 3 秒內", _slo("slo_home_api")),
    ("api", "一般查詢速度", "95% 在 1 秒內", api),
    ("scan", "盤後掃描時間", "5 分鐘內", scan),
    ("final", "08:20 訊號定案", "≥ 99%", _slo("slo_final")),
    ("push", "推播送達", "≥ 98%", _slo("slo_push")),
    ("rto", "故障後恢復", f"{RTO_MIN} 分鐘內", _drill("rto", RTO_MIN)),
    ("rpo", "最多損失資料", f"{RPO_MIN} 分鐘內", _drill("rpo", RPO_MIN)),
    ("vuln", "高風險弱點", "0 個", vuln),
    ("tests", "關鍵測試", "全部通過", tests),
    ("desk", "模擬交易對帳", "差 0 股 0 元", desk),
)
_cache = {"at": 0.0, "v": None}
_lock = threading.Lock()


def build(now: Optional[datetime] = None) -> Dict:
    now = now or datetime.now(_TPE)
    out: List[Dict] = []
    for key, name, target, fn in ROWS:
        try:
            x = fn(now)
        except Exception as e:
            logger.warning(f"acceptance {key}: {type(e).__name__}")
            x = _r("unk", "—", "這一項暫時無法讀取")
        out.append({"key": key, "name": name, "target": target, **x})
    return {"at": now.strftime("%Y-%m-%d %H:%M"), "rows": out, "met": sum(x["status"] == "met" for x in out), "n": len(out)}


def view() -> Dict:
    """60 秒內共用同一份；整段不對外連線。"""
    from data_fetcher import no_network
    with _lock:
        if not _cache["v"] or time.monotonic() - _cache["at"] > 60:
            with no_network():
                v, h = build(), history()
            for x in v["rows"]:                                    # 每一天的狀態，舊到新；那天沒有存就不列，不補
                x["trend"] = [[k, r[x["key"]]["s"], r[x["key"]]["v"]] for k, r in (h or {}).items() if x["key"] in r]
            _cache["v"] = {**v, "days": None if h is None else len(h)}
            _cache["at"] = time.monotonic()
        return _cache["v"]


DAY_KEY, KEEP_DAYS, TREND = "accept_day:", 400, 30


def history(n: int = TREND) -> Optional[Dict[str, Dict]]:
    """最近 n 天存下的結果 {日期: {項目: {s, v}}}，舊到新；讀取失敗回 None（不當成沒有紀錄）。"""
    from state_store import store
    st, d = store.list_meta_prefix(DAY_KEY)
    if st != "ok":
        return None
    return {k[len(DAY_KEY):]: d[k] for k in sorted(d)[-n:] if isinstance(d[k], dict)}


def save_day(d: Dict) -> Optional[List[Dict]]:
    """存今天的結果，回傳「最近一次有結論是達成、這次未達成」的項目。存不進去回 None。同一天重跑：用同一筆前一天比，已經報過的不再報。"""
    from state_store import store
    day, old = d["at"][:10], history()
    if old is None:
        return None
    before = [v for k, v in old.items() if k < day]
    told = (old.get(day) or {}).get("told") or []

    def was(key: str) -> Optional[str]:                            # 中間夾著「無法讀取」「紀錄不足」時，往前找最近一次真的有結論的那天
        return next((s for s in ((v.get(key) or {}).get("s") for v in reversed(before)) if s in ("met", "missed")), None)
    fell = [x for x in d["rows"] if x["status"] == "missed" and was(x["key"]) == "met" and x["key"] not in told]
    row = {**{x["key"]: {"s": x["status"], "v": x["value"]} for x in d["rows"]}, "told": told + [x["key"] for x in fell]}
    if not store.set_meta(DAY_KEY + day, row):
        return None
    store.prune_meta_prefix(DAY_KEY, KEEP_DAYS)
    return fell


def daily() -> Optional[str]:
    """每天早上：寫一行日誌、存一筆；有項目由達成轉未達成才回通知文字。"""
    d = build()
    log_line(d)
    fell = save_day(d)
    if fell is None:
        raise RuntimeError("驗收結果沒有存進去")
    fell = [x for x in fell if x["key"] != "desk"]                 # 交易那一項由下單台自己通知
    return "驗收標準有項目從達成變成未達成：" + "；".join(f"{x['name']} {x['value']}（標準 {x['target']}）" for x in fell) + "。" if fell else None


def log_line(d: Optional[Dict] = None) -> str:
    d = d or build()
    zh = {"met": "達成", "missed": "未達成", "short": "紀錄不足", "none": "還沒量過", "unk": "無法讀取"}
    line = f"[ACCEPT] 驗收 {d['met']}／{d['n']} 項達成：" + "、".join(f"{x['name']} {zh[x['status']]}（{x['value']}）" for x in d["rows"])
    logger.info(line)
    return line
