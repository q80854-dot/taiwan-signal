"""官方末棒 vs 之後覆蓋它的來源（2026-12-27，OPS-1227-DATA-QUALITY）。只記錄：不改 K 線、不改覆蓋順序、不連外。

收盤後掃描會把官方那一根寫進日 K，之後重抓 Yahoo 近幾天時會整列換成 Yahoo 的數字。這裡每天早上拿資料引擎已保存的
官方行情，逐檔和資料庫現在那一根比：收盤差多少、成交量差多少、是哪個來源寫的。要不要改覆蓋順序由站主看數字再決定。

分類：
  ex      資料日之後已除權息，歷史價本來就會被還原，不算差異
  scaled  四個價格同比例偏移，可能是還原價（沒有上櫃除權息清單可確認，所以分開列，不當成一般價差）
  price   收盤不同（差超過 0.005 元）
  volume  收盤相同、成交量差超過 1 張且超過 0.5%
明細放 engine_bar_diff（留 60 天、每天純成交量差異最多 200 檔），每日計數放 meta。
"""
import logging
from datetime import date, datetime, timedelta, timezone
from statistics import median
from typing import Dict, List, Optional, Set

from . import parse, store as es

logger = logging.getLogger(__name__)
_TPE = timezone(timedelta(hours=8))
KEY = "bar_diff_days"
KEEP_DAYS = 60
LOOK_DAYS = 5              # 每次看最近幾個有官方行情的資料日（掃描會重抓近 7 天）
VOLUME_ROWS_MAX = 200


def _ex_codes(day: str, today: str) -> Set[str]:
    """(day, today] 之間除權息的上市代號；來自 research_archive 每天存下的預告表（只含未來，所以要看這段期間的每一份）。"""
    import json
    import research_archive as ra
    from state_store import store
    out: Set[str] = set()
    try:
        ra.ensure_table()
        lo = (date.fromisoformat(day) - timedelta(days=10)).isoformat()
        with store._conn() as c:
            ids = [r["id"] for r in c.execute("SELECT id FROM research_snapshots WHERE source='twse_exright_preview' AND status='ok' "
                                              "AND snap_date>=? AND snap_date<=? ORDER BY id", (lo, today)).fetchall()]
        for i in ids:
            body, _ = ra.content(i)
            for r in json.loads(body.decode("utf-8-sig")) if body else []:
                d = parse.to_date(r.get("Date"))
                if d and day < d <= today:
                    out.add(str(r.get("Code") or "").strip())
    except Exception as e:
        logger.warning(f"bardiff 除權息清單：{type(e).__name__}")
    return out


def classify(bar: Dict, off: Dict) -> Optional[str]:
    """bar：資料庫那一根；off：官方同一天（價格元、量張）。相同回 "same"，不能比回 None。"""
    ks = ("open", "high", "low", "close")
    if any(bar.get(k) is None or off.get(k) is None or off[k] <= 0 for k in ks):
        return None
    if all(abs(bar[k] - off[k]) <= 0.005 for k in ks):
        v, o = bar.get("volume"), off.get("volume")
        if v is None or o is None:
            return None
        return "volume" if abs(v - o) > max(1.0, o * 0.005) else "same"
    q = bar["close"] / off["close"]
    # 每個價格都落在「官方 × 同一比例」附近（兩邊各四捨五入到分，容許 0.015 元）
    if abs(q - 1) > 0.001 and all(abs(bar[k] - off[k] * q) <= 0.015 + 0.005 * off[k] / off["close"] for k in ks):
        return "scaled"
    return "price"


def _compare_day(day: str, today: str, at: str) -> Dict:
    import fallback_recon as fr
    from state_store import store
    ex = _ex_codes(day, today)
    with store._conn() as c:
        bars = [dict(r) for r in c.execute("SELECT ticker,open,high,low,close,volume,source,source_time FROM ohlcv_bars "
                                           "WHERE tf_key='daily' AND bar_date=? ORDER BY ticker", (day,)).fetchall()]
    q = {k: fr._rows(k, day) for k in fr._Q}
    by: Dict[str, Dict] = {}
    rows: List[tuple] = []
    for b in bars:
        t = str(b["ticker"])
        if not t.endswith((".TW", ".TWO")):
            continue
        src = str(b.get("source") or "沒有標示來源")
        s = by.setdefault(src, {"n": 0, "same": 0, "price": 0, "volume": 0, "scaled": 0, "ex": 0, "no_official": 0, "_p": [], "_v": []})
        s["n"] += 1
        ds = "otc_quote" if t.endswith(".TWO") else "tse_quote"
        code = t.split(".")[0]
        r = q[ds].get(code)
        off = dict(zip(("open", "high", "low", "close", "volume"), (fr._num(r.get(c)) for c in fr._Q[ds]))) if r else {}
        if off.get("volume") is not None:
            off["volume"] = off["volume"] / 1000
        kind = classify(b, off)
        if kind is None:
            s["no_official"] += 1
            continue
        if kind != "same" and code in ex:
            kind = "ex"
        s[kind] += 1
        if kind in ("same", "ex"):
            continue
        if kind != "scaled":
            s["_p"].append(abs(b["close"] / off["close"] - 1) * 100)
        if off.get("volume") and b.get("volume") is not None:
            s["_v"].append(abs(b["volume"] / off["volume"] - 1) * 100)
        rows.append((kind, abs(b["volume"] / off["volume"] - 1) if off.get("volume") and b.get("volume") is not None else 0,
                     (day, t, src, kind, off["close"], b["close"], round(off["volume"]) if off.get("volume") is not None else None,
                      b.get("volume"), b.get("source_time"), at, at)))
    vol = sorted((x for x in rows if x[0] == "volume"), key=lambda x: -x[1])[:VOLUME_ROWS_MAX]
    keep = [x[2] for x in rows if x[0] != "volume"] + [x[2] for x in vol]
    if keep:
        with es._db() as c:
            for v in keep:
                c.execute("INSERT INTO engine_bar_diff(data_date,ticker,source,kind,official_close,stored_close,official_volume,"
                          "stored_volume,source_time,first_seen,last_seen) VALUES(?,?,?,?,?,?,?,?,?,?,?) "
                          "ON CONFLICT (data_date,ticker,source) DO UPDATE SET kind=EXCLUDED.kind,official_close=EXCLUDED.official_close,"
                          "stored_close=EXCLUDED.stored_close,official_volume=EXCLUDED.official_volume,"
                          "stored_volume=EXCLUDED.stored_volume,source_time=EXCLUDED.source_time,last_seen=EXCLUDED.last_seen", v)
    for s in by.values():
        p, v = s.pop("_p"), s.pop("_v")
        s["close_max_pct"] = round(max(p), 3) if p else None          # 收盤相差最多的那一檔（不含還原價）
        s["volume_median_pct"] = round(median(v), 3) if v else None   # 有差異的那些檔，成交量差的中位數
    return {"date": day, "at": at, "by_source": by}


def _line(by: Dict[str, Dict]) -> str:
    pc = lambda x: "—" if x is None else f"{x}%"
    return "、".join(f"{k} {v['n']} 檔（相同 {v['same']}、價格不同 {v['price']}、只有成交量不同 {v['volume']}、還原價 {v['scaled']}、除權息 {v['ex']}、"
                    f"官方沒有 {v['no_official']}；收盤最多差 {pc(v['close_max_pct'])}、成交量中位差 {pc(v['volume_median_pct'])}）" for k, v in sorted(by.items()))


def run(now: Optional[datetime] = None) -> List[Dict]:
    """每天早上跟著備援對帳跑一次。沒有官方行情的日子不做；同一天可以重跑，保留第一次看到差異的時間。"""
    from state_store import store
    now = now or datetime.now(_TPE)
    today, at = now.strftime("%Y-%m-%d"), now.isoformat(timespec="seconds")
    days = sorted({r["data_date"] for k in ("tse_quote", "otc_quote") for r in es.days(LOOK_DAYS * 3, k)
                   if r["content_hash"] and r["data_date"] < today})[-LOOK_DAYS:]
    out = [_compare_day(d, today, at) for d in days]
    st, old = store.read_meta(KEY)
    if st == "error":
        raise RuntimeError("無法讀取先前的比對紀錄")
    lo = (now - timedelta(days=KEEP_DAYS)).strftime("%Y-%m-%d")
    m = {x["date"]: x for x in (old or []) if isinstance(x, dict) and x.get("date", "") >= lo}
    m.update({x["date"]: x for x in out if x["by_source"]})
    if out and not store.set_meta(KEY, [m[d] for d in sorted(m)]):
        raise RuntimeError("比對結果寫入失敗")
    if out and out[-1]["by_source"]:                    # 每天一行，看得出各來源和官方差多少（只有檔數，沒有代號）
        logger.info(f"官方末棒對照 {out[-1]['date']}：" + _line(out[-1]["by_source"]))
    with es._db() as c:
        c.execute("DELETE FROM engine_bar_diff WHERE data_date<?", (lo,))
    return out


def snapshot(limit: int = 20) -> Dict:
    """站主 API 用：每日計數與最近一天收盤差最多的幾檔。讀不到標 error。"""
    from state_store import store
    st, days = store.read_meta(KEY)
    if st == "error":
        return {"error": True}
    with es._db() as c:
        top = [dict(r) for r in c.execute(
            "SELECT data_date,ticker,source,kind,official_close,stored_close,official_volume,stored_volume,first_seen,last_seen "
            "FROM engine_bar_diff WHERE kind='price' ORDER BY data_date DESC, ABS(stored_close/official_close-1) DESC LIMIT ?",
            (int(limit),)).fetchall()]
    return {"days": list(reversed(days or []))[:10], "top": top, "keep_days": KEEP_DAYS}
