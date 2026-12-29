"""官方事後更正影響到哪些已經做過的決策（2026-12-30）。只列出，不改歷史、不重算、不連外。

資料引擎發現官方把某一檔的數字改掉（engine_change）時，往後找同一檔、在回看期間內、而且在看到更正之前就產生的正式訊號與
影子紀錄。那些紀錄當時「可能」看過更正前的數字；是否真的因此不同，這裡不下結論。
正式訊號沒有存 K 棒日，用產生時間推算：交易日 14:30 以後產生的算當天，其他時間算前一個交易日。
"""
import logging
from datetime import date, datetime, timedelta, timezone
from typing import Callable, Dict, Iterable, List, Optional

from . import store as es

logger = logging.getLogger(__name__)
_TPE = timezone(timedelta(hours=8))
KEY = "revision_impact"
KEEP = 100                      # 留最近幾筆更正
BATCH = 2000                    # 一次最多看幾筆更正，其餘隔天接著看
# 資料日和決策 K 棒日最多相隔幾個交易日（暫定：均線 250 根含當天＝隔 249 天、法人 20 日＝隔 19 天、融資券看前一日、月營收約兩個月）
LOOKBACK = {"tse_quote": 249, "otc_quote": 249, "inst_tse": 19, "inst_otc": 19, "margin_tse": 1, "margin_otc": 1,
            "foreign_holding": 19, "revenue_tse": 45, "revenue_otc": 45}


def _dt(v) -> Optional[datetime]:
    try:
        d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def bar_day(made: datetime, is_trading: Callable[[date], bool]) -> Optional[str]:
    t = made.astimezone(_TPE)
    d = t.date()
    if is_trading(d) and (t.hour, t.minute) >= (14, 30):
        return d.isoformat()
    for _ in range(20):
        d -= timedelta(days=1)
        if is_trading(d):
            return d.isoformat()
    return None


def _data_day(ch: Dict) -> Optional[str]:
    """月營收的資料日是年月（2026-11）：從次月 1 日起才可能被看到。"""
    s = str(ch["data_date"])
    try:
        if len(s) == 7:
            y, m = int(s[:4]), int(s[5:])
            return date(y + m // 12, m % 12 + 1, 1).isoformat()
        return date.fromisoformat(s[:10]).isoformat()
    except ValueError:
        return None


def affected(ch: Dict, decisions: Iterable[Dict], days_between: Callable[[str, str], int]) -> List[Dict]:
    """decisions：{id, code, bar, made(datetime), kind}。同一檔、資料日不晚於決策的 K 棒日、在回看期內、比看到更正早。"""
    seen, d0, n = _dt(ch["seen_at"]), _data_day(ch), LOOKBACK.get(ch["dataset"])
    if seen is None or d0 is None or n is None:
        return []
    return [x for x in decisions if x["code"] == ch["item"] and x["bar"] and d0 <= x["bar"] and x["made"] < seen and days_between(d0, x["bar"]) <= n]


def _decisions(codes: List[str], since: str, is_trading) -> List[Dict]:
    out = []
    with es._db() as c:
        for i in range(0, len(codes), 200):
            part = codes[i:i + 200]
            ph = ",".join("?" * len(part))
            for r in c.execute(f"SELECT id,code,generated_at FROM signals WHERE code IN ({ph}) AND generated_at>=?", (*part, since)).fetchall():
                t = _dt(r["generated_at"])
                if t:
                    out.append({"id": str(r["id"]), "code": str(r["code"]), "made": t, "bar": bar_day(t, is_trading), "kind": "signal"})
            for r in c.execute(f"SELECT id,code,bar_date,created_at FROM shadow_signals WHERE code IN ({ph}) AND bar_date>=?", (*part, since)).fetchall():
                t = _dt(r["created_at"])
                if t:
                    out.append({"id": str(r["id"]), "code": str(r["code"]), "made": t, "bar": str(r["bar_date"])[:10], "kind": "shadow"})
    return out


def run(now: Optional[datetime] = None) -> Dict:
    """接著上次看到的更正往下看；每天早上一次。"""
    from state_store import store
    from .observe import is_trading
    now = now or datetime.now(_TPE)
    st, old = store.read_meta(KEY)
    if st == "error":
        raise RuntimeError("無法讀取先前的紀錄")
    old = old if isinstance(old, dict) else {}
    es.ensure()
    with es._db() as c:
        rows = [dict(r) for r in c.execute("SELECT id,dataset,data_date,item,kind,seen_at FROM engine_change WHERE id>? ORDER BY id LIMIT ?",
                                           (int(old.get("last_id") or 0), BATCH)).fetchall()]
    chs = [r for r in rows if r["kind"] in ("changed", "removed") and r["dataset"] in LOOKBACK and _data_day(r)]
    memo: Dict[date, bool] = {}

    def trading(d: date) -> bool:
        if d not in memo:
            memo[d] = is_trading(d)
        return memo[d]

    def between(a: str, b: str) -> int:
        x, y, n = date.fromisoformat(a), date.fromisoformat(b), 0
        while x < y:
            x += timedelta(days=1)
            n += trading(x)
        return n
    hits = []
    if chs:
        first = min(_data_day(r) for r in chs)
        dec = _decisions(sorted({r["item"] for r in chs}), first, trading)
        by: Dict[str, List[Dict]] = {}
        for x in dec:
            by.setdefault(x["code"], []).append(x)
        for r in chs:
            a = affected(r, by.get(r["item"], ()), between)
            if a:
                hits.append({"dataset": r["dataset"], "date": r["data_date"], "code": r["item"], "seen_at": r["seen_at"], "signals": sum(x["kind"] == "signal" for x in a),
                             "shadow": sum(x["kind"] == "shadow" for x in a), "bars": sorted({x["bar"] for x in a})[-5:]})
    out = {"at": now.isoformat(timespec="seconds"), "last_id": rows[-1]["id"] if rows else int(old.get("last_id") or 0), "looked": int(old.get("looked") or 0) + len(chs),
           "more": len(rows) == BATCH, "hits": (hits[::-1] + (old.get("hits") or []))[:KEEP]}
    if not store.set_meta(KEY, out):
        raise RuntimeError("結果寫入失敗")
    logger.info(f"官方更正影響：看了 {len(chs)} 筆更正，{len(hits)} 筆對到決策紀錄（正式訊號 {sum(h['signals'] for h in hits)}、影子 {sum(h['shadow'] for h in hits)}）")
    return out


def snapshot() -> Dict:
    from state_store import store
    st, v = store.read_meta(KEY)
    return {"error": True} if st == "error" else {k: (v or {}).get(k) for k in ("at", "looked", "hits", "more")}
