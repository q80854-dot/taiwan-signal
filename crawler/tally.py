"""沒有自己寫抓取紀錄的來源，從共用計時點補上（2026-12-27，OPS-1227-DATA-QUALITY）。

登記的 34 項裡有 16 項從沒呼叫過 crawler.note，監控頁看不到它們哪一次成功、哪一次失敗。這裡接在 source_health.record 之後，
把已經發生的請求記成一筆紀錄；不多打請求、不改抓取流程，任何錯誤都不影響抓取。

- 高頻來源（即時報價、日 K）每 10 分鐘彙總成一筆（「12 次中 3 次失敗」），其他來源 1 分鐘內重複的併成一筆。
- 彙總的狀態：全部失敗才記失敗；有成功就記正常，失敗次數寫在說明裡。
- 資料日期只在回應本身看得到時才填，看不到留空，不猜。「正常」只代表拿到可讀的回應，資料對不對由校驗與新鮮度負責。
- FinMind 逐檔查詢（帶 data_id）不是這些「全市場」資料的抓取，不算在內。
"""
import json
import re
import threading
import time
from statistics import median
from typing import Dict, Optional

ITEMS = frozenset(("tse_quote", "otc_quote", "inst", "foreign", "margin", "foreign_holding", "monthly_revenue", "financials", "taiex",
                   "intraday", "vix", "ohlcv", "holidays", "typhoon", "dividend", "tdcc",
                   "foreign_holding_otc", "valuation", "valuation_otc"))
HOT = frozenset(("intraday", "ohlcv"))
HOT_GAP, GAP = 600.0, 60.0
# 上市日行情、法人等：回應裡的資料日期。預告表、休市表、停班公告的日期不是「資料日」，不讀
_DATED = frozenset(("tse_quote", "otc_quote", "inst", "foreign", "margin", "foreign_holding", "tdcc",
                    "foreign_holding_otc", "valuation", "valuation_otc"))
_DATE = re.compile(rb'"[Dd]ate"\s*:\s*"(\d{7,8})"|^(?:\xef\xbb\xbf)?[^\n]*\n(\d{8}),')
_CODE = re.compile(r"\$?\b[0-9]{4,6}[A-Z]?\.TWO?\b")
_NODATA = ("沒有符合", "查無", "無資料")

_lock = threading.Lock()
_b: Dict[tuple, Dict] = {}                 # (資料, 來源) → 還沒寫成紀錄的次數
_last: Dict[tuple, tuple] = {}             # (資料, 來源) → (上次寫的時間, 狀態是否成功)


def _now() -> float:
    return time.time()


def _clean(err) -> str:
    """錯誤文字不留網址路徑與股票代號：逐檔請求可能來自會員正在看的個股，不寫進站主看得到的紀錄。"""
    import source_health
    return _CODE.sub("（個股）", source_health.scrub_error(err))


def _peek(item: str, resp) -> Dict:
    """從已經下載完的回應看資料日期，以及官方是不是回「該日無資料」。最多看 2 KB。"""
    out: Dict = {}
    if resp is None or item not in _DATED:
        return out
    body = getattr(resp, "content", b"") or b""
    if not isinstance(body, bytes):
        return out
    if len(body) < 2048 and b'"stat"' in body:             # 「該日無資料」的回應很短，整份就這幾個欄位
        try:
            out["empty"] = any(w in str(json.loads(body.decode("utf-8-sig")).get("stat")) for w in _NODATA)
        except (ValueError, AttributeError):
            pass
    m = _DATE.search(body[:2048])
    if m:
        s = (m.group(1) or m.group(2)).decode()
        s = str(int(s[:3]) + 1911) + s[3:] if len(s) == 7 else s
        if "01" <= s[4:6] <= "12" and "01" <= s[6:] <= "31":
            out["as_of"] = f"{s[:4]}-{s[4:6]}-{s[6:]}"
    return out


def seen(url: str, ok: bool, ms: Optional[float], code=None, err=None, hint: Optional[str] = None, resp=None, single: bool = False) -> None:
    try:
        from . import speed
        k = speed.classify(url, hint)
        if k and ok and resp is not None and k[0] not in HOT:
            from . import shapes
            shapes.note(*k, url, resp)                     # 12/31：順手記官方檔案的欄位名稱
        if not k or k[0] not in ITEMS or (single and "finmind" in k[1]):
            return
        kind, why, p = "ok", None, {}
        if ok:
            p = _peek(k[0], resp)
            kind = "empty" if p.get("empty") else "ok"
        else:
            why = _clean(err) if err else (f"HTTP {code}" if code else "連線失敗")
            blocked = code in (307, 401, 403) or "攔截頁" in why or "驗證" in why
            kind = "blocked" if blocked else "error"
        _add(k, kind, ms, why, p.get("as_of"))
    except Exception:
        pass


def mark_bad(url: str, err) -> None:
    """HTTP 200 但內容不能用：把剛才那一次改記成失敗。"""
    try:
        from . import speed
        k = speed.classify(url)
        if not k or k[0] not in ITEMS:
            return
        with _lock:
            c = _b.get(k)
            if c and c["n"] > c["bad"]:
                c["n"] -= 1
        _add(k, "bad", None, _clean(err), None)
    except Exception:
        pass


def _add(k: tuple, kind: str, ms, why, as_of) -> None:
    now = _now()
    with _lock:
        c = _b.setdefault(k, {"n": 0, "bad": 0, "ms": [], "why": None, "kind": None, "as_of": None, "empty": 0})
        c["n"] += 1
        if kind in ("ok", "empty"):
            c["empty"] += kind == "empty"
            c["as_of"] = as_of or c["as_of"]
        else:
            c["bad"] += 1
            c["kind"], c["why"] = kind, why
        if ms:
            c["ms"] = c["ms"][-99:] + [float(ms)]
        t, good = _last.get(k, (0.0, None))
        changed = good is not None and good != (kind in ("ok", "empty"))
        gap = HOT_GAP if k[0] in HOT else GAP
        due = now - t >= gap or (changed and (k[0] not in HOT or now - t >= GAP))
    if due:
        _emit(k, now)


def _emit(k: tuple, now: float) -> None:
    from . import ledger
    with _lock:
        c = _b.pop(k, None)
        if not c or not c["n"]:
            return
        good = c["n"] - c["bad"]
        st = c["kind"] if not good else "empty" if c["empty"] == good and not c["bad"] else "ok"
        _last[k] = (now, bool(good))
    why = c["why"]
    if c["bad"] and c["n"] > 1:
        why = f"{c['n']} 次中 {c['bad']} 次失敗：{why}"
    ledger.note(k[0], k[1], st or "error", as_of=c["as_of"], ms=median(c["ms"]) if c["ms"] else None, err=why)


def flush(force: bool = False) -> None:
    """把停在記憶體、已經過了彙總時間的寫出去（ledger.flush 每次呼叫；之後沒有新請求時才不會漏掉最後一批）。"""
    try:
        now = _now()
        with _lock:
            ks = [k for k in _b if force or now - _last.get(k, (0.0, None))[0] >= (HOT_GAP if k[0] in HOT else GAP)]
        for k in ks:
            _emit(k, now)
    except Exception:
        pass


def reset() -> None:
    """測試用。"""
    with _lock:
        _b.clear()
        _last.clear()
