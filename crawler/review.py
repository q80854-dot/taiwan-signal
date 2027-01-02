"""非官方來源審查（2026-12-31 站主：抓回來的資料要有審查機制，特別是不一定是官方的）。

抓取程式不替自己打分數：這裡只讀「和官方對過帳」的結果（掃描的收盤核對、備援事後對帳、期貨跨來源比對），
每天早上存一筆，累積後給每個非官方來源一個結論。沒有官方數字可以對的來源照實寫「無法審查」，不算合格。
只判斷、只提議、只通知站主；不改資料，也不會自己停用來源（停用要站主同意）。
"""
import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)
KEY = "source_review"
KEEP_DAYS = 60
NEED_DAYS = 5              # 對過帳的天數不到這個數，不下結論
OK_RATE, BAD_RATE = 0.005, 0.02
_TPE = timezone(timedelta(hours=8))

SCAN_KEY = "yahoo_scan_check"

# 來源 → (名稱, 用在哪裡, 拿什麼對)
SOURCES: Dict[str, tuple] = {
    "yahoo_ohlcv": ("Yahoo Finance", "個股日 K 與掃描", "證交所、櫃買中心官方收盤（差超過 0.3% 算不同）"),
    "finmind_bars": ("FinMind", "個股日 K 備援", "證交所、櫃買中心官方開高低收與成交量"),
    "finmind_foreign": ("FinMind", "三大法人買賣金額備援", "證交所官方金額"),
    "finmind_margin": ("FinMind", "融資餘額備援（上市）", "證交所官方餘額"),
    "finmind_fut": ("FinMind", "期貨三大法人備援", "期交所官方數字"),
}
UNCHECKED: List[tuple] = [
    ("鉅亨、Yahoo 奇摩、富果", "盤中備援報價", "盤中沒有同一秒的官方檔可以對；只給站主看，並標明來源"),
    ("Yahoo Finance、FinMind", "VIX", "沒有開放的官方資料可以對；只給站主看"),
    ("FinMind", "個股法人買賣超、外資持股比率備援", "還沒有存下對照用的紀錄；使用時會標明來源"),
]
STATE_ZH = {"ok": "合格", "watch": "有疑問", "bad": "不合格", "few": "紀錄不足"}


def _today() -> str:
    return datetime.now(_TPE).strftime("%Y-%m-%d")


def note_scan(day: str, before: Dict, after: Dict) -> Optional[Dict]:
    """收盤掃描後記一筆：這一場抓日 K 時，Yahoo 收盤和官方收盤比了幾檔、幾檔不同。
    用抓取當下、換成官方值之前的統計；掃描自己的收盤核對比的已經是換過的值，看不出 Yahoo 的錯。
    同一天才比得到：補接新的一天（appended）與暫不接（held）的沒有比過，扣掉。"""
    d = {k: int(after.get(k) or 0) - int(before.get(k) or 0) for k in ("checked", "appended", "held", "mismatch")}
    n = d["checked"] - d["appended"] - d["held"]
    if not day or n <= 0:
        return None
    day = str(day)[:10]
    v = {"day": day, "n": n, "bad": d["mismatch"], "at": time.time(),
         "samples": [{"ticker": x[0], "date": x[1], "research": x[2], "official": x[3]} for x in after.get("samples") or [] if x[1] == day][:5]}
    from state_store import store
    if store.set_meta(SCAN_KEY, v) is False:
        raise RuntimeError("掃描核對寫入失敗")
    return v


def collect() -> Dict[str, Dict[str, List[int]]]:
    """從已有的對帳結果整理：{來源: {資料日: [比對數, 不同數]}}。只讀資料庫與記憶體，不連外。"""
    from state_store import store
    out: Dict[str, Dict[str, List[int]]] = {}
    add = lambda s, d, n, bad: out.setdefault(s, {}).__setitem__(str(d)[:10], [int(n), int(bad)]) if d and n else None
    a = store.get_meta(SCAN_KEY)
    if isinstance(a, dict):
        add("yahoo_ohlcv", a.get("day"), a.get("n") or 0, a.get("bad") or 0)
    import fallback_recon as fr
    for r in store.get_meta(fr.KEY) or []:
        if isinstance(r, dict) and r.get("status") in ("pass", "fail") and f"finmind_{r.get('item')}" in SOURCES:
            add(f"finmind_{r['item']}", r.get("date"), r.get("n") or len(r.get("values") or {}), len(r.get("diffs") or []))
    for x in (store.get_meta(fr.KEY_BARS) or {}).get("days") or []:
        add("finmind_bars", x.get("date"), x.get("same", 0) + x.get("diff", 0), x.get("diff", 0))
    from . import validate
    c = validate.cross_results().get("taifex_futures")
    if c and c.get("b") == "finmind_fut" and c.get("status") != "skip":
        add("finmind_fut", c.get("date"), c.get("keys") or 0, len(c.get("diffs") or []))
    return out


def judge(days: Dict[str, List[int]]) -> Dict:
    """一個來源的結論。不同的比率 0.5% 以下合格；超過 2% 而且不只一天發生才算不合格，其餘列有疑問。"""
    n, bad = sum(v[0] for v in days.values()), sum(v[1] for v in days.values())
    off = sorted(d for d, v in days.items() if v[1])
    rate = bad / n if n else 0.0
    if rate > BAD_RATE and len(off) >= 2:
        st = "bad"
    elif rate > OK_RATE:
        st = "watch"
    else:
        st = "ok" if len(days) >= NEED_DAYS else "few"
    return {"state": st, "days": len(days), "n": n, "bad": bad, "rate": round(100 * rate, 3), "last": max(days) if days else None,
            "off_days": off[-3:]}


def _load() -> Dict[str, Dict[str, List[int]]]:
    from state_store import store
    st, m = store.read_meta(KEY)
    if st == "error":
        raise RuntimeError("審查紀錄無法讀取")
    return (m or {}).get("days") or {} if isinstance(m, dict) else {}


def run() -> Optional[str]:
    """每天早上（備援對帳之後）跑一次。有來源變成不合格才回傳給站主的文字；同一個來源沒恢復前不重複通知。"""
    from state_store import store
    days = _load()
    old = {s: judge(v)["state"] for s, v in days.items()}
    cut = (datetime.now(_TPE) - timedelta(days=KEEP_DAYS)).strftime("%Y-%m-%d")
    for s, ds in collect().items():
        days.setdefault(s, {}).update(ds)
    days = {s: {d: v for d, v in ds.items() if d >= cut} for s, ds in days.items() if s in SOURCES}
    now = {s: judge(v) for s, v in days.items()}
    if not store.set_meta(KEY, {"at": time.time(), "days": days}):
        raise RuntimeError("審查紀錄寫入失敗")
    logger.info("非官方來源審查：" + ("；".join(f"{s} {STATE_ZH[j['state']]}（{j['days']} 天，比 {j['n']}、不同 {j['bad']}）" for s, j in now.items()) or "還沒有可以對帳的紀錄"))
    new = [s for s, j in now.items() if j["state"] == "bad" and old.get(s) != "bad"]
    if not new:
        return None
    return "\n".join(["非官方來源審查不合格："] + [f"• {SOURCES[s][0]}（{SOURCES[s][1]}）：近 {now[s]['days']} 天和官方比 {now[s]['n']} 筆，"
                                       f"{now[s]['bad']} 筆不同（{now[s]['rate']}%）" for s in new]
                     + ["資料沒有自動改寫，來源也沒有自動停用。要不要停用，請到系統工具頁的「抓取監控」決定。"])


def view() -> Dict:
    """站主「抓取監控」用。"""
    from state_store import store
    try:
        st, m = store.read_meta(KEY)
        if st == "error":
            return {"error": True}
        days = (m or {}).get("days") or {}
    except Exception:
        return {"error": True}
    rows = []
    for s, (name, use, basis) in SOURCES.items():
        j = judge(days.get(s) or {})
        rows.append({"key": s, "name": name, "use": use, "basis": basis, **j, "state_zh": STATE_ZH[j["state"]]})
    return {"at": (m or {}).get("at"), "rows": rows, "need": NEED_DAYS,
            "unchecked": [{"name": a, "use": b, "why": c} for a, b, c in UNCHECKED]}
