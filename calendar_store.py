"""財經日曆的統一資料層（2026-12-27）：排程抓取、逐來源保存，網頁只讀已存的內容。

/api/calendar/feed、/api/calendar/history 用。原則：
- 每個來源各自抓、各自逾時、各自保存上一次成功的整批（meta `cal_src:<來源>`）；一個失敗不影響其他，失敗沿用上次內容並標 stale。
- 只有排程（refresh）會連外；feed()／history() 只讀記憶體，記憶體沒有才讀資料庫一次。
- 筆數或期數突然變少時不覆蓋上一批，記成失敗並通知站主。
- 沒有的值就是 None，不補值、不推估。日期依規則推算的（結算、申報期限）在 detail.rule 寫明規則。
- 只供顯示。event_filter、risk_manager、掃描仍用 calendar_events 原本的函式，本模組不改它們。

來源的抓取與解析在 calendar_sources.py；依規則推算與程式登錄的日期在 calendar_rules.py。
"""
import logging
import threading
import time
from datetime import date, datetime, timedelta, timezone
from typing import Callable, Dict, List, Optional

logger = logging.getLogger(__name__)
_TPE = timezone(timedelta(hours=8))
META = "cal_src:"
MAX_DAYS = 70                       # 一次最多查幾天
BACK_DAYS, AHEAD_DAYS = 70, 180     # 整理好放在記憶體的範圍
HIST_MAX = 24
_RELOAD = 300                       # 秒：另一個程序寫入的資料最慢這麼久後讀到
_REBUILD = 120                      # 秒：整理好的清單最多用多久
CATS = ("macro", "cb", "ex", "conf", "agm", "ipo", "rev", "report", "fut", "hol", "index", "cap", "disp")
COUNTRIES = ("TW", "US", "EU", "JP", "CN", "GB")

_lock = threading.Lock()
_run_lock = threading.Lock()
_mem: Dict[str, Dict] = {}          # 來源 → {"at" 上次成功, "t" 上次嘗試, "ms", "n", "err", "fails", "rows", "series"}
_state = {"loaded": False, "tried": 0.0, "rev": 0}
_built: Dict = {}                   # {"at", "rev", "events", "series"}


def _now() -> datetime:
    return datetime.now(_TPE)


def iso(ts: Optional[float]) -> Optional[str]:
    return datetime.fromtimestamp(ts, _TPE).isoformat(timespec="seconds") if ts else None


# ── 事件 ────────────────────────────────────────────────────────────────
_BLANK = {"time": None, "tz_note": None, "country": "TW", "period": None, "imp": None, "prev": None, "est": None, "est_src": None,
          "actual": None, "unit": "", "digits": 2, "prev_revised": None, "status": "scheduled", "code": None, "name": None,
          "hist_key": None, "mine": False, "stale": False}


def event(id: str, date: str, cat: str, title: str, source: Dict, detail: Optional[Dict] = None, **k) -> Dict:
    """一筆事件；沒給的欄位用空值，鍵一律齊全。"""
    e = {"id": id, "date": date, **_BLANK, "cat": cat, "title": title, "detail": detail or {},
         "source": {"name": source.get("name") or "", "url": source.get("url") or "", "as_of": source.get("as_of")}}
    e.update(k)
    return e


def _passed(e: Dict, now: datetime) -> bool:
    """事件的時刻過了沒。沒有時刻的：當天結束才算過（央行「會後公布」這類當天還沒公布）。"""
    today = now.strftime("%Y-%m-%d")
    if e["date"] != today:
        return e["date"] < today
    return bool(e["time"]) and e["time"] <= now.strftime("%H:%M") and not (e["detail"] or {}).get("after_meeting")


def _status(e: Dict, now: datetime) -> str:
    if e["cat"] not in ("macro", "cb"):
        return "released" if e["date"] < now.strftime("%Y-%m-%d") or _passed(e, now) else "scheduled"
    if not _passed(e, now):
        # 會後公布、沒有時刻的：當天已經拿到結果就算公布
        return "released" if e["actual"] is not None and e["date"] == now.strftime("%Y-%m-%d") and not e["time"] else "scheduled"
    return "released" if e["actual"] is not None or (e["detail"] or {}).get("no_value") else "awaiting"


def _sort_key(e: Dict):
    return (e["date"], e["time"] or "99:99", -(e["imp"] or 0), e["id"])


# ── 保存與讀回 ──────────────────────────────────────────────────────────
def load(force: bool = False) -> bool:
    """從資料庫讀回各來源上次成功的內容（一句 SELECT），之後每 _RELOAD 秒再讀一次。讀不到時 60 秒內不重試。"""
    if not force and time.time() - _state["tried"] < (_RELOAD if _state["loaded"] else 60):
        return _state["loaded"]
    _state["tried"] = time.time()
    from calendar_sources import SOURCES
    from state_store import store
    st, got = store.read_metas([META + s for s in SOURCES])
    if st != "ok":
        return _state["loaded"]
    with _lock:
        for s in SOURCES:
            v = got.get(META + s)
            if isinstance(v, dict) and (v.get("t") or 0) > (_mem.get(s) or {}).get("t", 0):
                _mem[s] = v
                _state["rev"] += 1
        _state["loaded"] = True
    return True


def _put(src: str, rec: Dict) -> None:
    with _lock:
        _mem[src] = rec
        _state["rev"] += 1


def rec(src: str) -> Dict:
    return _mem.get(src) or {}


# ── 抓取（只有排程會呼叫）─────────────────────────────────────────────
class SourceError(Exception):
    """來源回的內容不能用（格式不符、筆數不足、額度用完）。"""


def _shrunk(src: str, meta: Dict, new: Dict, old: Dict) -> Optional[str]:
    """筆數異常：低於下限，或比上一批少一半以上（上一批夠大才比）。回原因或 None。"""
    n, prev = new["n"], old.get("n") or 0
    if n < (meta.get("min_rows") or 0):
        return f"只有 {n} 筆，低於下限 {meta['min_rows']}"
    if meta.get("shrink") and prev >= 20 and n < prev * 0.5:
        return f"只有 {n} 筆，上一批 {prev} 筆"
    return None


def _to_db(meta: Dict, r: Dict) -> Dict:
    """寫進資料庫的內容；來源可以自己決定哪些不存（persist 給函式）。"""
    p = meta.get("persist", True)
    return p(r) if callable(p) else r


def _near_n(n: int, low: Optional[Dict]) -> bool:
    return bool(low) and abs(n - low["n"]) <= max(3, low["n"] * 0.2)


def _settled(n: int, old: Dict) -> bool:
    """變少的筆數連續 3 天都差不多（例如股東會旺季過了、新年度換表）：當成真的變少，收下新的一批，不會永遠卡在舊資料。"""
    low = old.get("low")
    return n > 0 and _near_n(n, low) and time.time() - low["t"] >= 3 * 86400


def refresh(only=None, max_age_h: float = 0, force: bool = False) -> Dict[str, str]:
    """抓一輪。only：來源鍵清單（None＝全部）。max_age_h>0：上次成功未滿這個時數的略過（開機補抓用）。
    回 {來源: ok／skip／失敗原因}。同時只跑一輪。"""
    from calendar_sources import SOURCES
    from state_store import store
    if not _run_lock.acquire(blocking=False):
        return {}
    out: Dict[str, str] = {}
    try:
        if not load(force=not _state["loaded"]):
            raise SourceError("資料庫無法讀取上次的資料，這一輪先不抓（避免用部分資料蓋掉上一批）")
        for s, meta in SOURCES.items():
            if (only and s not in only) or not meta.get("fetch"):
                continue
            old = rec(s)
            if max_age_h and time.time() - (old.get("at") or 0) < max_age_h * 3600:
                out[s] = "skip"
                continue
            t0 = time.time()
            try:
                got = meta["fetch"](old)
                if got is None:                              # 來源自己判斷這次不用抓（例如今天的額度用過了、還沒到公布日）
                    out[s] = "skip"
                    continue
                rows, series = got.get("rows"), got.get("series")
                new = {"at": round(time.time()), "t": round(time.time()), "ms": round((time.time() - t0) * 1000), "err": None, "fails": 0,
                       "n": len(rows) if rows is not None else sum(len(v) for v in (series or {}).values())}
                bad = None if force else _shrunk(s, meta, new, old)
                if bad and not _settled(new["n"], old):
                    old = {**old, "low": old["low"] if _near_n(new["n"], old.get("low")) else {"n": new["n"], "t": new["t"]}}
                    raise SourceError(bad + "，沿用上一批")
                for k in ("rows", "series", "extra"):
                    if got.get(k) is not None:
                        new[k] = got[k]
                new["part"] = got.get("part")                # 部分失敗的說明（有的照用）
                if got.get("down"):                          # 主要來源沒抓到、這次用備援：記下從什麼時候開始
                    new["down"] = {"t": (old.get("down") or {}).get("t") or new["t"], "err": got["down"]}
                new["retry"] = (old.get("retry") or 0) + 1 if new["part"] and meta.get("part_retry", True) else 0
                if meta.get("persist", True) and not store.set_meta(META + s, _to_db(meta, new)):
                    logger.warning(f"calendar_store {s} 寫入資料庫失敗，先留在記憶體")
                _put(s, new)
                out[s] = "ok" if not new["part"] else f"部分：{new['part']}"
                down = got.get("down") or ""
                _crawl(s, "ok" if not down else "blocked" if "HTTP 403" in down or "HTTP 429" in down else "error", ms=new["ms"], n=new["n"], err=down or None)
            except Exception as e:
                msg = f"{type(e).__name__}: {str(e)[:160]}"
                bad = {**old, "t": round(time.time()), "err": msg, "fails": (old.get("fails") or 0) + 1}
                if meta.get("persist", True):
                    store.set_meta(META + s, _to_db(meta, bad))
                _put(s, bad)
                out[s] = msg
                logger.warning(f"calendar_store {s} 失敗：{msg}")
                _crawl(s, "blocked" if "HTTP 403" in msg or "HTTP 429" in msg else "error", err=msg, ms=(time.time() - t0) * 1000)
        return out
    finally:
        _run_lock.release()


_BACKOFF = (600, 1800, 3600, 7200, 21600)      # 連續失敗第 1、2、3… 次之後，隔多久再試（秒）
PART_MAX = 3
FIRST_MAX = 10
TICK_MAX = 4                                   # 一次 tick 最多跑幾個來源：錯開時間與記憶體


def due(src: str, now: Optional[datetime] = None) -> bool:
    """這個來源現在該不該抓：到了排定時刻、還沒拿到新的一份，而且離上次失敗夠久。重啟後靠這個自動補抓。"""
    from calendar_sources import SOURCES, last_slot
    m, r = SOURCES[src], rec(src)
    if not m.get("fetch") or (m.get("configured") and not m["configured"]()):
        return False
    now = now or _now()
    ts, t, at, fails = now.timestamp(), r.get("t") or 0, r.get("at") or 0, r.get("fails") or 0
    if fails:
        wait = _BACKOFF[min(fails, len(_BACKOFF)) - 1]
        if "HTTP 403" in (r.get("err") or "") or "HTTP 429" in (r.get("err") or ""):
            wait = max(wait, _BACKOFF[-1])                   # 被擋就停久一點，不硬試
        return ts - t >= wait
    if not at:
        return True
    if 0 < (r.get("retry") or 0) <= PART_MAX and ts - at >= _BACKOFF[r["retry"] - 1]:
        return True                                          # 只抓到一部分：補抓幾次，還是缺就等下一個排定時刻
    if (r.get("down") or (r.get("extra") or {}).get("bk")) and ts - t >= _BACKOFF[-1]:
        return True                                          # 正在用備援：每 6 小時再問一次主要來源
    if m.get("extra_due") and m["extra_due"](r, now):
        return True
    if m.get("every"):
        return ts - at >= m["every"]
    slot = last_slot(src, now)
    return bool(slot) and at < slot.timestamp()


def tick() -> Dict[str, str]:
    """每 5 分鐘跑一次：只抓「該抓而還沒抓」的來源，最久沒抓的先抓。平常多半沒有事做，只讀記憶體。"""
    from calendar_sources import SOURCES
    if not load():
        return {}
    todo = sorted((s for s in SOURCES if due(s)), key=lambda s: rec(s).get("t") or 0)
    todo = todo[:FIRST_MAX if todo and not rec(todo[0]).get("t") else TICK_MAX]      # 有從沒抓過的（剛上線）：一次多補幾個，仍是一個接一個抓
    return refresh(todo) if todo else {}


def _crawl(src: str, status: str, ms=None, err=None, n=None) -> None:
    from calendar_sources import SOURCES
    m = SOURCES[src]
    if not m.get("item"):
        return
    try:
        import crawler
        crawler.note(m["item"], m["sid"], status, as_of=None, ms=ms, err=err)
    except Exception:
        pass


# ── 整理 ────────────────────────────────────────────────────────────────
def _source_of(src: str) -> Dict:
    from calendar_sources import SOURCES
    m = SOURCES[src]
    return {"name": m["name"], "url": m["url"], "as_of": iso(rec(src).get("at"))}


def stale(src: str) -> bool:
    """有上一批、但最近一次沒抓成功，或太久沒更新。"""
    from calendar_sources import SOURCES
    r = rec(src)
    return bool(r.get("at")) and (bool(r.get("err")) or time.time() - r["at"] > SOURCES[src].get("max_age_h", 48) * 3600)


def _build(now: datetime) -> Dict:
    import calendar_rules
    import calendar_sources
    lo, hi = (now.date() - timedelta(days=BACK_DAYS)).isoformat(), (now.date() + timedelta(days=AHEAD_DAYS)).isoformat()
    out: Dict[str, Dict] = {}
    for label, fn in [(s, m["events"]) for s, m in calendar_sources.SOURCES.items() if m.get("events")] + [("rules", calendar_rules.events)]:
        try:
            for e in fn(lo, hi):
                if lo <= e["date"] <= hi:
                    out.setdefault(e["id"], e)               # 同一個 id 先到先用：登記順序就是優先順序
        except Exception as x:                               # 一個來源的內容壞掉，其他照常
            logger.warning(f"calendar_store 整理 {label} 失敗：{type(x).__name__}: {str(x)[:120]}")
    evs = sorted(out.values(), key=_sort_key)
    _link_next(evs)
    return {"at": time.time(), "rev": _state["rev"], "events": evs, "window": {"from": lo, "to": hi}, "day": now.date()}


def _link_next(evs: List[Dict]) -> None:
    """總經與央行：同一個指標的下一次公布日。"""
    nxt: Dict[str, Dict] = {}
    for e in reversed(evs):
        if e["cat"] in ("macro", "cb"):
            k = e["id"].rsplit(":", 1)[0]
            e["detail"] = {**e["detail"], "next": nxt.get(k)}
            nxt[k] = {"date": e["date"], "time": e["time"]}


_build_lock = threading.Lock()


def _events(now: datetime) -> Optional[Dict]:
    """整理好的清單（共用、不含 mine）；內容有更新或超過 _REBUILD 秒才重算。資料庫讀不到且記憶體沒有時回 None。"""
    if not load() and not _mem:
        return None
    b = _built.get("v")
    if b and b["rev"] == _state["rev"] and time.time() - b["at"] < _REBUILD and b["day"] == now.date():
        return b
    with _build_lock:
        b = _built.get("v")
        if not (b and b["rev"] == _state["rev"] and time.time() - b["at"] < _REBUILD and b["day"] == now.date()):
            b = _built["v"] = _build(now)
    return b


def warm() -> None:
    """開機預熱：讀回資料庫的內容並先整理好，第一個開頁的人不用等。不連外。"""
    _events(_now())


# ── 給網頁的內容 ────────────────────────────────────────────────────────
def _view(e: Dict, now: datetime, mine: set) -> Dict:
    """共用清單的淺複本，補上隨時間與看的人而變的欄位；共用的那份不改。"""
    v = dict(e)
    v["status"] = _status(e, now)
    if v["status"] == "scheduled" and e["cat"] in ("macro", "cb"):
        v["actual"] = v["prev_revised"] = None               # 還沒到公布時刻：不顯示實際值
    v["check"] = check(e, v["status"])
    v["mine"] = bool(e["code"]) and str(e["code"]).upper() in mine
    return v


_LISTED = ("us_fomc", "tw_cbc", "ecb_rate", "boj_rate", "boe_rate")      # 會議日期取自官網、登錄在程式裡的


def check(e: Dict, status: str) -> Dict:
    """這一筆核對到什麼程度：{"state", "label", "note"}，畫面可以直接顯示。由上到下取第一個符合的。"""
    d, num = e["detail"] or {}, e["cat"] in ("macro", "cb")
    if e["stale"]:
        at = (e["source"].get("as_of") or "")[:10]
        return {"state": "carried", "label": "沿用上次", "note": (d.get("carried") or (f"沿用 {at} 取得的內容" if at else "沿用上次取得的內容")) + "，最近一次還沒更新成功"}
    if status == "awaiting":
        return {"state": "waiting", "label": "等待數字", "note": "公布時刻已過，還沒從官方取得數字"}
    if num and status == "released" and e["actual"] is not None:
        x = d.get("cross")
        if not x:
            return {"state": "official", "label": "官方數值", "note": None}
        if round(x["value"], e["digits"]) == round(e["actual"], e["digits"]):
            return {"state": "matched", "label": "兩個來源一致", "note": f"和{x['name']}的數值相同"}
        return {"state": "differs", "label": "兩個來源不同", "note": f"{x['name']}是 {x['value']:.{e['digits']}f}，這裡顯示 {e['source']['name']}"}
    if d.get("date_note"):
        return {"state": "tentative", "label": "日期未定案", "note": d["date_note"]}
    if d.get("rule"):
        return {"state": "rule", "label": "依規則推算", "note": d["rule"]}
    if num and e["id"].split(":")[0] in _LISTED:
        return {"state": "listed", "label": "官方日程", "note": "會議日期取自官網，由程式登錄"}
    return {"state": "official", "label": "官方日程" if num else "官方公告", "note": None}


# 2026-12-28（OWNER-1228-OK 第 9 項）：日本央行、中國 LPR 的網站沒有寫明可以再提供，先只給站主看。
# 判斷用事件 id 的開頭（日期前那一段）與來源代號；呼叫端沒說是站主就一律當成會員（不給）。
_OWNER_EV = ("boj_rate", "cn_lpr")
_OWNER_SRC = ("cb_boj", "cb_lpr")


def _visible(evs: List[Dict], owner: bool) -> List[Dict]:
    return evs if owner else [e for e in evs if e["id"].split(":", 1)[0] not in _OWNER_EV]


def feed(frm: str, to: str, mine: Optional[set] = None, now: Optional[datetime] = None, owner: bool = False) -> Optional[Dict]:
    """/api/calendar/feed 的內容。mine：目前登入者自己的自選股代號（大寫）。讀不到任何資料回 None。"""
    now = now or _now()
    mine = {str(c).upper() for c in (mine or ())}
    b = _events(now)
    if b is None:
        return None
    today, every = now.strftime("%Y-%m-%d"), _visible(b["events"], owner)
    evs = [_view(e, now, mine) for e in every if frm <= e["date"] <= to]
    counts: Dict = {"total": len(evs), "mine": 0, "by_cat": {}, "by_country": {}, "by_day": {}}
    for e in evs:
        counts["mine"] += e["mine"]
        counts["by_cat"][e["cat"]] = counts["by_cat"].get(e["cat"], 0) + 1
        counts["by_country"][e["country"]] = counts["by_country"].get(e["country"], 0) + 1
        d = counts["by_day"].setdefault(e["date"], {"n": 0, "hi": 0})
        d["n"] += 1
        d["hi"] += e["imp"] == 3
    nxt = next((_view(e, now, mine) for e in every if e["date"] >= today and e["imp"] == 3 and e["cat"] != "hol"
                and _status(e, now) == "scheduled"), None)
    lim = (now.date() + timedelta(days=45)).isoformat()
    my = [_view(e, now, mine) for e in every if mine and e["code"] and today <= e["date"] <= lim and str(e["code"]).upper() in mine][:8]
    return {"from": frm, "to": to, "today": today, "now": now.isoformat(timespec="seconds"), "events": evs, "next_event": nxt,
            "mine_next": my, "window": b["window"], "counts": counts, "sources": source_status(owner)}


def span_end(e: Dict) -> str:
    """這件事到哪一天為止：處置與停止買賣到最後一天，法說會到迄日，其餘就是當天。"""
    d = e["detail"] or {}
    to = d.get("to") if (e["cat"] == "disp" or d.get("kind") == "halt") else d.get("end")
    return max(e["date"], to or "")


def find(id: str, now: Optional[datetime] = None, owner: bool = False) -> Optional[Dict]:
    """單一事件（加入手機行事曆用）。沒有這一件、或不是這個人看得到的回 {}；讀不到任何資料回 None。"""
    b = _events(now or _now())
    return None if b is None else next((e for e in _visible(b["events"], owner) if e["id"] == id), {})


def pick(codes, frm: str, to: str, macro: bool = False, now: Optional[datetime] = None) -> Optional[Dict]:
    """只取這些代號（與重要總經）在期間內還沒結束的事件，給「與我相關」用；和日曆頁同一份內容，不另外抓。讀不到任何資料回 None。"""
    now = now or _now()
    mine = {str(c).upper() for c in codes}
    b = _events(now)
    if b is None:
        return None
    evs = [_view(e, now, mine) for e in _visible(b["events"], False) if e["date"] <= to and span_end(e) >= frm
           and (str(e["code"]).upper() in mine if e["code"] else macro and e["imp"] == 3 and e["cat"] in ("macro", "cb"))]
    return {"events": evs, "sources": source_status()}


def source_status(owner: bool = False) -> List[Dict]:
    """給會員看的來源狀態：不含錯誤原文（那是維運資訊，只給站主），也不含只給站主看的來源。"""
    from calendar_sources import SOURCES, next_at
    out = []
    for s, m in SOURCES.items():
        if s in _OWNER_SRC and not owner:
            continue
        r = rec(s)
        cfg = m.get("configured")
        if m.get("local"):                                   # 官網日程登錄在程式裡，不必抓
            st, note = "ok", m.get("note")
        elif cfg and not cfg():
            st, note = "not_configured", m.get("off_note") or "尚未設定"
        elif not r.get("at"):
            st, note = "missing", "還沒有取得資料"
        elif stale(s):
            st, note = "stale", f"這次沒有更新，沿用 {datetime.fromtimestamp(r['at'], _TPE):%-m/%-d %H:%M} 的資料"
        else:
            st, note = "ok", m.get("note")
        out.append({"key": s, "name": m["name"], "status": st, "as_of": iso(r.get("at")), "next_at": next_at(s), "note": note, "cats": list(m["cats"])})
    out.append({"key": "est", "name": "市場預測值", "status": "not_configured", "as_of": None, "next_at": None,
                "note": "沒有授權清楚的免費來源，不列預測值", "cats": ["macro"]})
    return out


def history(key: str, owner: bool = False) -> Optional[Dict]:
    """/api/calendar/history 的內容。沒有這個鍵（或只給站主看而不是站主）回 {}；資料讀不到回 None。"""
    import calendar_sources
    if key in _OWNER_EV and not owner:
        return {}
    if not load() and not _mem:
        return None
    h = calendar_sources.history(key)
    if h:
        h["points"] = h["points"][-HIST_MAX:]
    return h


def problems() -> List[str]:
    """給站主告警：連續失敗、超過期限沒成功、從來沒成功。"""
    from calendar_sources import SOURCES
    out = []
    for s, m in SOURCES.items():
        r = rec(s)
        if not m.get("fetch") or (m.get("configured") and not m["configured"]()):
            continue
        why = f"（{r['err']}）" if r.get("err") else ""
        if not r.get("at"):
            if (r.get("fails") or 0) >= 2:
                out.append(f"{m['name']}還沒有成功抓過{why}")
        elif "沿用上一批" in (r.get("err") or ""):
            out.append(f"{m['name']}筆數異常{why}")
        elif time.time() - r["at"] > m.get("max_age_h", 48) * 3600:
            out.append(f"{m['name']}超過 {m.get('max_age_h', 48)} 小時沒有抓成功{why}")
        elif (r.get("down") or {}).get("t", time.time()) < time.time() - 36 * 3600:
            out.append(f"{m['name']}超過 36 小時抓不到，目前用備援（{r['down']['err']}）")
    import calendar_macro
    return out + calendar_macro.dates_running_out()


def _reset_for_test() -> None:
    with _lock:
        _mem.clear()
        _built.clear()
        _state.update(loaded=False, tried=0.0, rev=0)
