"""規劃器（影子模式：只產生建議，不改正式抓取順序與時程）。

1. 來源排名：每個「資料×來源」近 30 次的 有效成功率 50%＋新鮮率 35%＋速度 15%。
   只在同一等級內比較（第三方永遠排不到官方前面）；至少 5 個樣本、分數差 >0.2 才提出「建議調換」。
2. 學公布時間：資料新鮮度輪詢（freshness.job_poll）記下每項資料「試了還沒有」與「第一次看到今天資料」的時間，
   存到資料庫 meta「crawler_learn」（每項最多 20 個交易日）。算出 P10／P90，和程式裡寫的公布時間比較，
   差超過 30 分鐘就提出「建議調整試抓時間」。
正式套用要等第 5 階段（站主核准後以 PR 開啟）。
"""
import logging
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

from . import ledger, registry

logger = logging.getLogger(__name__)
TZ = timezone(timedelta(hours=8))
LEARN_DAYS = 20
MIN_SAMPLES = 5
SWAP_GAP = 0.2
_learn_lock = threading.Lock()
_learn_mem: Dict = {"loaded": False, "v": {}, "open": {}}


def _tpe() -> datetime:
    return datetime.now(TZ)


# ── 來源排名 ──
def score(ring: List[Dict]) -> Optional[Dict]:
    """ring 是 ledger 的紀錄串。empty（尚未公布／假日）不算成績。"""
    rs = [r for r in ring if r.get("status") != "empty"]
    if not rs:
        return None
    ok = [r for r in rs if r["status"] == "ok"]
    stale = sum(1 for r in rs if r["status"] == "stale")
    succ = (len(ok) + stale) / len(rs)                 # 連得上、內容正確（含只拿到舊日期）
    fresh = len(ok) / (len(ok) + stale) if (ok or stale) else 0.0   # 拿到的資料有多少是應有日期
    ms = sorted(r["ms"] for r in ok if r.get("ms") is not None)
    p50 = ms[len(ms) // 2] if ms else None
    speed = 0.5 if p50 is None else max(0.0, min(1.0, 1.0 - (p50 - 500.0) / 9500.0))   # 沒有耗時資料給中間值，不當成最快（Codex 12/25）
    return {"n": len(rs), "success": round(succ, 3), "fresh": round(fresh, 3), "p50_ms": p50,
            "score": round(0.5 * succ + 0.35 * fresh + 0.15 * speed, 3)}


def ranking(item_key: str, snap: Optional[Dict] = None) -> Dict:
    it = registry.get(item_key)
    snap = snap or ledger.snapshot()
    rows = []
    for i, s in enumerate(it.get("sources") or []):
        sc = score(snap["rings"].get(f"{item_key}|{s['id']}") or [])
        rows.append({"id": s["id"], "name": s["name"], "tier": s["tier"], "order": i, "stats": sc})
    suggest = None
    for a in rows:
        for b in rows:
            if b["order"] <= a["order"] or a["tier"] != b["tier"]:
                continue
            sa, sb = a["stats"], b["stats"]
            if sa and sb and sa["n"] >= MIN_SAMPLES and sb["n"] >= MIN_SAMPLES and sb["score"] - sa["score"] > SWAP_GAP:
                suggest = f"建議把「{b['name']}」排到「{a['name']}」前面（分數 {sb['score']} 對 {sa['score']}）"
    return {"rows": rows, "suggest": suggest}


# ── 學公布時間 ──
# 2026-12-27 修正：原本要「應有日期已經是今天」才記，而應有日期到了程式設定的公布時間才換成今天，所以永遠學不到比設定更早。
# 改看資料日期本身，每天記一段區間：最後一次「試了還沒有」（miss）～第一次看到（hit）。一列＝[資料日, hit, miss, seen, tries]：
#   hit／miss／seen 是資料日 00:00 起算的台北分鐘，隔天才到的會超過 1440；miss 是 None＝第一次試就拿到，可能更早就有了；
#   seen＝最後一次看到還是舊日期（不一定有去試）；tries＝試了還沒有的次數。
# 重開機後快取還沒載入（沒有日期）不算落空；整天第一次看就已經有了，不知道幾點到的，不記。
MAX_GAP = 30                  # 前一次看到現在超過這麼久（例如停機），時間不準，留紀錄但不拿來學
_OPEN = "crawler_learn_open"


def _read(key: str):
    """(讀得到嗎, 值)。讀不到和沒有資料要分開，才不會用空的蓋掉舊紀錄。"""
    from state_store import store
    f = getattr(store, "read_meta", None)
    if f is None:
        return True, store.get_meta(key)
    st, v = f(key)
    return st != "error", v


def _load() -> Dict:
    with _learn_lock:
        if not _learn_mem["loaded"]:
            try:
                ok1, v = _read("crawler_learn")
                ok2, op = _read(_OPEN)
            except Exception:
                ok1 = ok2 = False
            if not (ok1 and ok2):
                return {}                                   # 下次再讀，這次不學也不寫
            # 舊格式（只有日期、時間兩欄）記得偏晚，不拿來學；只留給 near() 判斷要不要試勤一點，滿 20 天自然換掉
            _learn_mem["v"] = {k: [h for h in rows if isinstance(h, list) and len(h) in (2, 5)]
                               for k, rows in (v if isinstance(v, dict) else {}).items() if isinstance(rows, list)}
            _learn_mem["open"] = op if isinstance(op, dict) else {}
            _learn_mem["loaded"] = True
        return _learn_mem["v"]


def usable(h) -> bool:
    """這一天的到齊時間準不準、能不能拿來學。"""
    if not isinstance(h, list) or len(h) != 5:
        return False
    last = max((x for x in h[2:4] if x is not None), default=None)
    return last is not None and h[1] - last <= MAX_GAP


def _trading(now: datetime) -> bool:
    """今天是不是交易日；日曆查不到當成不知道，不記落空。"""
    try:
        import freshness
        return freshness.is_trading_day(now, freshness._holiday_strict)
    except Exception:
        return False


def _attempt_failed(item_key: str, since: Optional[float]) -> bool:
    """這一輪是連線失敗或被擋（不是「官方還沒公布」）：不能當成落空的證據。沒有抓取紀錄可查時當成有試到。"""
    if not since:
        return False
    st = [r["status"] for k, ring in ledger.snapshot()["rings"].items() if k.split("|", 1)[0] == item_key
          for r in ring if r["at"] >= since]
    return bool(st) and not any(x in ("ok", "stale", "empty") for x in st)


def learn_from_freshness(st: Dict, now: Optional[datetime] = None, tried=(), since: Optional[float] = None,
                         quick: bool = False) -> List[str]:
    """freshness.status() 的結果：記下每項資料「還沒有」與「第一次看到」的時間。tried＝這一輪真的去試抓的（freshness 的 key）。
    回傳這次新學到的項目。只寫學習紀錄，不改抓取。"""
    import copy
    import freshness
    now = now or _tpe()
    today = now.strftime("%Y-%m-%d")
    minute = now.hour * 60 + now.minute
    learned: List[str] = []
    done: List = []
    try:
        data = _load()
        if not _learn_mem["loaded"]:
            return []
        by_fresh = {it.get("freshness"): it["key"] for it in registry.ITEMS if it.get("freshness")}
        trading = _trading(now)
        with _learn_lock:
            opens = _learn_mem.setdefault("open", {})
            before = copy.deepcopy(opens)
            for i in st.get("items") or []:
                k, d = by_fresh.get(i.get("key")), freshness.parse_day(i.get("date"))
                if not k or not d or d > today:
                    continue
                hist = [h for h in (data.get(k) or []) if isinstance(h, list)]
                have = {h[0] for h in hist}
                op = opens.setdefault(k, {})
                if trading and today not in have:
                    op.setdefault(today, {"tries": 0})
                for day in sorted(op):
                    o = op[day]
                    if day in have or d > day:              # 記過了，或已經跳到更新的一天（這天幾點到的無從得知）
                        op.pop(day)
                        continue
                    if o.get("skip"):
                        continue
                    m = minute + 1440 * (datetime.strptime(today, "%Y-%m-%d") - datetime.strptime(day, "%Y-%m-%d")).days
                    if d < day:
                        o["seen"] = m
                        ft = _to_min(freshness.first_try(i["key"]))
                        if i["key"] in tried and ft is not None and (quick or m >= ft) and not _attempt_failed(k, since):
                            o["miss"] = m                   # 加密試抓可能比開始時間早：也是「試了還沒有」，但不算白試次數
                            o["tries"] = int(o.get("tries") or 0) + (m >= ft)
                        continue
                    if o.get("seen") is None:               # 整天第一次看就已經有了：之後快取倒退再回來也不可當成剛到
                        o["skip"] = 1
                        continue
                    op.pop(day)
                    row = [day, m, o.get("miss"), o.get("seen"), int(o.get("tries") or 0)]
                    done.append((k, i["key"], row, [h[1] for h in hist if usable(h)]))
                    data[k] = hist = (hist + [row])[-LEARN_DAYS:]
                    learned.append(k)
                for old in sorted(op)[:-2]:
                    op.pop(old)
                if not op:
                    opens.pop(k)
            open_changed = opens != before
            open_now = copy.deepcopy(opens)
        from state_store import store
        owed = learned or _learn_mem.get("owed")                # 上次沒存成功的也要補存，不然重啟後那一天就沒了
        saved = True
        if owed:
            _learn_mem["owed"] = True                       # 先記著，確定存好才清；中途出錯下一輪會補
            ok, db = _read("crawler_learn")                 # 部署交接時新舊兩個程序都會寫：先併入對方記的
            with _learn_lock:
                if ok and isinstance(db, dict):
                    for k, rows in db.items():
                        cur = {h[0]: h for h in rows if isinstance(h, list) and len(h) in (2, 5)} if isinstance(rows, list) else {}
                        cur.update({h[0]: h for h in data.get(k) or []})
                        data[k] = [cur[d] for d in sorted(cur)][-LEARN_DAYS:]
                out = {k: list(v) for k, v in data.items()}
            saved = bool(ok) and store.set_meta("crawler_learn", out) is not False
            _learn_mem["owed"] = not saved
        if saved and (open_changed or owed):                     # 學到的存好了，才把待觀察清掉
            store.set_meta(_OPEN, open_now)
        for k, fk, row, prior in done:
            ledger.event("learn", f"學到 {registry.get(k).get('name', k)} {row[0]} 的資料 {_hm(row[1])} 到"
                                  + (f"（{_hm(row[2])} 試還沒有）" if row[2] is not None else "（第一次試就有，可能更早）"))
            if registry.get(k).get("cadence") == "daily" and usable(row):
                from . import starts
                fixed = _to_min(freshness.fixed_try(fk))
                starts.save(k, row[0], starts.compare(row[1], row[2], row[4], prior, fixed, _to_min(registry.get(k).get("publish"))))
    except Exception as e:
        logger.warning(f"crawler learn: {type(e).__name__}: {e}")
    return learned


def _to_min(hm) -> Optional[int]:
    try:
        h, m = str(hm).split(":")
        return int(h) * 60 + int(m)
    except Exception:
        return None


def _hm(m: int) -> str:
    return ("隔天 " if m >= 1440 else "") + f"{m // 60 % 24:02d}:{m % 60:02d}"


def window(item_key: str) -> Optional[Dict]:
    rows = [h for h in (_load().get(item_key) or []) if usable(h)]
    if not rows:
        return None
    xs = sorted(int(h[1]) for h in rows)
    p = lambda q: xs[min(len(xs) - 1, max(0, int(round(q * (len(xs) - 1)))))]   # noqa: E731
    first = sum(1 for h in rows if h[2] is None)
    out = {"days": len(xs), "p10": _hm(p(0.1)), "p50": _hm(p(0.5)), "p90": _hm(p(0.9)), "suggest": None, "first_try_ok": first}
    pub = registry.get(item_key).get("publish") or ""
    pm = _to_min(pub)
    if len(xs) >= MIN_SAMPLES and pm is not None and abs(p(0.5) - pm) > 30:
        out["suggest"] = (f"實際多在 {out['p50']} 到齊（近 {len(xs)} 個交易日），程式寫 {pub}；"
                          f"建議試抓從 {out['p10']} 開始、到 {out['p90']} 之後再退避"
                          + (f"。其中 {first} 天第一次試就拿到，可能更早就有" if first else ""))
    return out


NEAR_BEFORE, NEAR_AFTER, NEAR_MIN_DAYS = 10, 20, 3


def near(fresh_key: str, now: datetime) -> bool:
    """現在是不是「這份資料平常到齊的時間」附近（近 20 個交易日最早前 10 分鐘～第 90 百分位後 20 分鐘）。少於 3 天的紀錄不判斷。"""
    k = next((it["key"] for it in registry.ITEMS if it.get("freshness") == fresh_key), None)
    xs = sorted(int(h[1]) for h in (_load().get(k) or []) if isinstance(h, list) and (len(h) == 2 or usable(h)))
    if len(xs) < NEAR_MIN_DAYS:
        return False
    m = now.hour * 60 + now.minute
    lo, hi = xs[0] - NEAR_BEFORE, xs[min(len(xs) - 1, int(round(0.9 * (len(xs) - 1))))] + NEAR_AFTER
    return lo <= m <= hi or lo <= m + 1440 <= hi   # 隔天才到、或到齊時間跨過午夜的：午夜後以前一個資料日起算


def reset() -> None:
    with _learn_lock:
        _learn_mem.update({"loaded": True, "v": {}, "open": {}, "owed": False})


# ── 從失敗學改善（12/25）──
# 規則式推理：看失敗學習簿「同一原因出現幾天」，對照原因提出具體下一步。只提建議，正式套用要站主核准後以 PR 部署。
_ADVICE = {
    "blocked": "被站方驗證擋下：不繞過。{alt}；若長期如此，評估申請官方授權資料（付費需站主核准）",
    "bad": "內容格式對不上（可能改版）：診斷包已存失敗樣本，下一步是依樣本更新解析程式並加測試",
    "error": "連線逾時或錯誤：先看是否集中在固定時段（主機忙），再考慮拉長退避；{alt}",
    "empty": "抓的時候官方還沒公布：試抓時間可能太早，參考「學到的公布時間」往後調",
    "stale": "只拿到舊日期：官方發布比預期晚，或這個來源本來就慢一天；{alt}",
    "invalid": "校驗不通過（數字超出合理範圍、加總對不上，或兩個來源同一天不一致）：先到官方網頁人工核對；"
               "確認是來源錯就向發布單位回報並改用備援，確認是我們解析錯就依診斷包修程式。正式資料仍以官方為準，系統不自動改數字",
}


def improvements(book: Optional[Dict] = None, now: Optional[float] = None) -> List[Dict]:
    now = now or time.time()
    book = book if book is not None else ledger.failbook()
    out: List[Dict] = []
    for k, e in book.items():
        try:
            item, src, kind = k.split("|", 2)
        except ValueError:
            continue
        days = len(e.get("days") or [])
        recent = (now - float(e.get("last") or 0)) < 3 * 86400
        if not recent or kind not in _ADVICE:
            continue
        if kind == "empty" and days < 3:
            continue                       # 偶爾太早抓是正常的（假日、提早試抓），連 3 天以上才算該調
        alts = [s["name"] for s in registry.get(item).get("sources") or [] if s["id"] != src]
        cands = registry.CANDIDATES.get(item) or []
        alt = (f"備援來源：{'、'.join(alts)}（實際有沒有接手，看細節裡的最近抓取紀錄）" if alts else
               (f"可接上的合法第二來源：{cands[0]}" if cands else "目前沒有已查證的第二來源，抓不到時照實顯示「—」"))
        lvl = "high" if (kind in ("blocked", "bad", "invalid") and days >= 2) or days >= 5 else "mid" if (days >= 2 or kind == "invalid") else "low"
        out.append({"item": item, "item_name": registry.get(item).get("name", item),
                    "source": src, "source_name": registry.source_name(item, src), "kind": kind,
                    "count": int(e.get("n") or 0), "days": days, "first": e.get("first"), "last": e.get("last"),
                    "err": e.get("err"), "level": lvl, "advice": _ADVICE[kind].format(alt=alt)})
    rank = {"high": 0, "mid": 1, "low": 2}
    out.sort(key=lambda x: (rank[x["level"]], -x["days"], -x["count"]))
    return out[:30]
