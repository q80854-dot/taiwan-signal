"""規劃器（影子模式：只產生建議，不改正式抓取順序與時程）。

1. 來源排名：每個「資料×來源」近 30 次的 有效成功率 50%＋新鮮率 35%＋速度 15%。
   只在同一等級內比較（第三方永遠排不到官方前面）；至少 5 個樣本、分數差 >0.2 才提出「建議調換」。
2. 學公布時間：資料新鮮度輪詢（freshness.job_poll）看到某項資料「第一次拿到今天應有日期」的時間，
   記到資料庫 meta「crawler_learn」（每項最多 20 個交易日）。算出 P10／P90，和程式裡寫的公布時間比較，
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
_learn_mem: Dict = {"loaded": False, "v": {}}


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
def _load() -> Dict:
    with _learn_lock:
        if not _learn_mem["loaded"]:
            try:
                from state_store import store
                _learn_mem["v"] = dict(store.get_meta("crawler_learn") or {})
            except Exception:
                _learn_mem["v"] = {}
            _learn_mem["loaded"] = True
        return _learn_mem["v"]


def learn_from_freshness(st: Dict, now: Optional[datetime] = None) -> List[str]:
    """freshness.status() 的結果：今天的資料第一次到齊就記下時間。回傳這次新學到的項目。"""
    now = now or _tpe()
    today = now.strftime("%Y-%m-%d")
    minute = now.hour * 60 + now.minute
    learned: List[str] = []
    try:
        data = _load()
        by_fresh = {it.get("freshness"): it["key"] for it in registry.ITEMS if it.get("freshness")}
        changed = False
        with _learn_lock:
            for i in st.get("items") or []:
                k = by_fresh.get(i.get("key"))
                # 12/28：不再要求「應有日期已是今天」。應有日期過了表列公布時間才會變成今天，早到的都被記成表列時間，學到的一直偏晚
                if not k or i.get("status") != "ok" or i.get("date") != today:
                    continue
                hist = [h for h in (data.get(k) or []) if isinstance(h, list) and len(h) == 2]
                if any(h[0] == today for h in hist):
                    continue
                hist.append([today, minute])
                data[k] = hist[-LEARN_DAYS:]
                changed = True
                learned.append(k)
        if changed:
            from state_store import store
            store.set_meta("crawler_learn", data)
            for k in learned:
                ledger.event("learn", f"學到 {registry.get(k).get('name', k)} 今天 {minute // 60:02d}:{minute % 60:02d} 到齊")
    except Exception as e:
        logger.debug(f"crawler learn: {e}")
    return learned


def _hm(m: int) -> str:
    return f"{m // 60:02d}:{m % 60:02d}"


def window(item_key: str) -> Optional[Dict]:
    hist = [h[1] for h in (_load().get(item_key) or []) if isinstance(h, list) and len(h) == 2]
    if not hist:
        return None
    xs = sorted(int(x) for x in hist)
    p = lambda q: xs[min(len(xs) - 1, max(0, int(round(q * (len(xs) - 1)))))]   # noqa: E731
    out = {"days": len(xs), "p10": _hm(p(0.1)), "p50": _hm(p(0.5)), "p90": _hm(p(0.9)), "suggest": None}
    pub = registry.get(item_key).get("publish") or ""
    if len(xs) >= MIN_SAMPLES and len(pub) == 5:
        pm = int(pub[:2]) * 60 + int(pub[3:])
        if abs(p(0.5) - pm) > 30:
            out["suggest"] = (f"實際多在 {out['p50']} 到齊（近 {len(xs)} 個交易日），程式寫 {pub}；"
                              f"建議試抓從 {out['p10']} 開始、到 {out['p90']} 之後再退避")
    return out


NEAR_BEFORE, NEAR_AFTER, NEAR_MIN_DAYS = 10, 20, 3


def near(fresh_key: str, now: datetime) -> bool:
    """現在是不是「這份資料平常到齊的時間」附近（近 20 個交易日最早前 10 分鐘～第 90 百分位後 20 分鐘）。少於 3 天的紀錄不判斷。"""
    k = next((it["key"] for it in registry.ITEMS if it.get("freshness") == fresh_key), None)
    xs = sorted(int(h[1]) for h in (_load().get(k) or []) if isinstance(h, list) and len(h) == 2)
    if len(xs) < NEAR_MIN_DAYS:
        return False
    m = now.hour * 60 + now.minute
    return xs[0] - NEAR_BEFORE <= m <= xs[min(len(xs) - 1, int(round(0.9 * (len(xs) - 1))))] + NEAR_AFTER


def reset() -> None:
    with _learn_lock:
        _learn_mem.update({"loaded": True, "v": {}})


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
