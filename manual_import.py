"""站主手動匯入官方檔案（2026-12-27 站主決定 A5）：自動抓取的最後一道防線。

官方網站暫時擋下程式時，站主用自己的瀏覽器從官方網站下載原始檔，在「系統工具 → 資料抓取監控」匯入。
檔案走和自動抓取相同的解析與檢查；先預覽和目前資料的差異，確認後才寫入。法人資料寫入前先存原值。
目前支援兩種：證交所「三大法人買賣超日報」CSV、期交所「三大法人－區分各期貨契約」CSV。
月營收不需要：官方開放資料介面沒有被擋。

檔名不當作依據；日期、種類都從檔案內容判斷。檔案本身不留存，只記雜湊、筆數與時間；原值存在 meta inst_manual。
"""
import csv
import hashlib
import io
import logging
import re
import threading
from datetime import date, datetime, timedelta, timezone
from typing import Dict, List

logger = logging.getLogger(__name__)
MAX_BYTES = 4 * 1024 * 1024          # 證交所選「全部」（含權證）約 3 MB
INST_KEY = "inst_manual"
LOG_KEY = "manual_import_log"
OLDEST_DAYS = 400                    # 太舊的日子不收：避免選錯年份
_TPE = timezone(timedelta(hours=8))
KIND_ZH = {"inst": "三大法人買賣超日報（個股）", "futures": "期貨三大法人（各期貨契約）"}
_T86_HEAD = {4: ("外", "買賣超"), 10: ("投信", "買賣超"), 18: ("三大法人", "買賣超")}
WHO = ("外資及陸資", "投信", "自營商")
_lock = threading.Lock()             # 一次只寫一個檔案：檢查到寫入之間不讓另一個匯入插進來


class Bad(ValueError):
    """檔案不能用；訊息直接給站主看。"""


def _now() -> datetime:
    return datetime.now(_TPE)


def _text(raw: bytes) -> str:
    if not raw:
        raise Bad("檔案是空的")
    if len(raw) > MAX_BYTES:
        raise Bad("檔案超過 4 MB。證交所的檔案請在分類選「全部（不含權證、牛熊證、可展延牛熊證）」再下載")
    if raw[:4] == b"PK\x03\x04" or raw[:4] == b"%PDF":
        raise Bad("這不是 CSV 檔。請在官方網站選「CSV 下載」，不要用 Excel 另存")
    for enc in ("utf-8-sig", "cp950"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    raise Bad("檔案內容讀不出來，請重新從官方網站下載原始 CSV")


def _check_day(iso: str) -> str:
    """只收已經過完或當天的交易日。"""
    import data_fetcher as df
    try:
        d = date.fromisoformat(iso)
    except (TypeError, ValueError):
        raise Bad("檔案裡的日期無法辨識")
    now = _now()
    if d > now.date():
        raise Bad(f"檔案日期 {iso} 是未來的日子")
    if (now.date() - d).days > OLDEST_DAYS:
        raise Bad(f"檔案日期 {iso} 太久以前，請確認年份")
    noon = datetime(d.year, d.month, d.day, 12, tzinfo=_TPE)
    if d.weekday() >= 5 or df._is_tw_market_holiday(noon):
        raise Bad(f"{iso} 是休市日，不應該有這份資料")
    return iso


def _parse_inst(rows: List[List[str]]) -> Dict:
    import data_fetcher as df
    title = "".join(rows[0])
    m = re.search(r"(\d{2,3})年(\d{1,2})月(\d{1,2})日", title)
    if not m or "三大法人買賣超日報" not in title:
        raise Bad("看不到「三大法人買賣超日報」的標題與日期")
    day = _check_day(f"{int(m[1]) + 1911:04d}-{int(m[2]):02d}-{int(m[3]):02d}")
    hi = next((i for i, r in enumerate(rows[:6]) if r and r[0].strip() == "證券代號"), None)
    if hi is None or len(rows[hi]) < 19 or any(not all(w in rows[hi][i] for w in ws) for i, ws in _T86_HEAD.items()):
        raise Bad("欄位和證交所目前的格式不同，先不匯入（避免對錯欄位）")
    body = [[re.sub(r'^="?|"$', "", c).strip() for c in r] for r in rows[hi + 1:]]
    off = df._t86_parse(body)
    # 選「全部」下載時會多出權證（6 碼、03～08 開頭）：自動抓取本來就不收，這裡一樣排除
    off = {c: v for c, v in off.items() if not re.fullmatch(r"0[3-8]\d{3}[0-9A-Z]", c)}
    if len(off) < df._INST_MEMO_MIN:
        raise Bad(f"只讀到 {len(off)} 檔，正常應有 {df._INST_MEMO_MIN} 檔以上；請確認下載的是全部上市股票")
    return {"kind": "inst", "date": day, "rows": len(off), "data": off}


def _parse_futures(text: str) -> Dict:
    import taifex
    try:
        fut = taifex.parse_futures_csv(text)
    except Exception:
        raise Bad("期交所檔案的欄位無法辨識")
    its = fut.get("items") or {}
    if not fut.get("date") or not its:
        raise Bad("檔案裡沒有臺股、小型、微型期貨的三大法人資料，或日期無效")
    lack = [w for w in WHO if w not in its]
    if lack:
        raise Bad(f"缺少{'、'.join(lack)}的完整資料（要有臺股、小型、微型三種期貨），請下載全部契約")
    return {"kind": "futures", "date": _check_day(fut["date"]), "rows": len(its), "data": fut}


def parse(raw: bytes) -> Dict:
    text = _text(raw)
    if re.match(r"\s*<(!doctype|html)", text, re.I):
        raise Bad("這是網頁，不是 CSV 檔。請在官方網站按「CSV 下載」")
    rows = [r for r in csv.reader(io.StringIO(text)) if any(c.strip() for c in r)]
    if not rows:
        raise Bad("檔案是空的")
    out = _parse_futures(text) if any("未平倉" in c for c in rows[0]) else _parse_inst(rows)
    out["sha"] = hashlib.sha256(raw).hexdigest()
    return out


def _futures_now(store) -> Dict:
    import taifex
    st, db = taifex._read(store, "taifex_last")
    if st == "error":
        raise RuntimeError("資料庫讀取失敗")
    db = taifex._drop_future(db or {}, _now().strftime("%Y-%m-%d")) or {}
    mem = taifex._cache["v"] or {}
    day = lambda v: (v.get("futures") or {}).get("date") or ""
    return mem if day(mem) and day(mem) >= day(db) else db      # 剛重啟時記憶體可能比資料庫舊：取日期較新的


def _net(fut: Dict) -> Dict[str, float]:
    return {w: (i or {}).get("equiv_net_oi") for w, i in (fut.get("items") or {}).items()}


_LEG = {"tx_net_oi": "臺股期貨淨額", "tx_long": "臺股期貨多方", "tx_short": "臺股期貨空方"}


def _leg_diff(a: Dict, b: Dict) -> List[str]:
    """大台等效相同、但大台口數不同的欄位（例如大台多 1 口、小台少 4 口）。"""
    return [k for k in _LEG if (a or {}).get(k) != (b or {}).get(k)]


def preview(store, raw: bytes) -> Dict:
    """只比對、不寫入。回傳給站主確認的內容（sha＝這個檔案的雜湊，確認時要一致）。"""
    p = parse(raw)
    out = {"sha": p["sha"], "kind": p["kind"], "kind_zh": KIND_ZH[p["kind"]], "date": p["date"], "rows": p["rows"]}
    if p["kind"] == "inst":
        import inst_fix
        mine = store.get_inst_day(p["date"])
        if mine is None:
            raise RuntimeError("資料庫讀取失敗")
        diff = inst_fix.compare(mine, p["data"])
        chg = sorted((c for c in diff if c in mine), key=lambda c: -abs(diff[c]["total_net"] - int(mine[c]["total_net"] or 0)))
        out.update(have=len(mine), added=len(diff) - len(chg), changed=len(chg), unit="張",
                   sample=[{"code": c, "name": diff[c].get("name") or "", "old": int(mine[c]["total_net"] or 0),
                            "new": diff[c]["total_net"]} for c in chg[:5]])
        out["todo"] = bool(diff)
    else:
        cur = _futures_now(store).get("futures") or {}
        a, b = _net(cur), _net(p["data"])
        if (cur.get("date") or "") > p["date"]:
            raise Bad(f"系統已有較新的 {cur['date']}，不用匯入 {p['date']}")
        same_day = cur.get("date") == p["date"]
        ia, ib = cur.get("items") or {}, p["data"]["items"]
        legs = {w: _leg_diff(ia.get(w), ib[w]) for w in WHO} if same_day else {}
        ch = [w for w in WHO if not same_day or a.get(w) != b[w] or legs[w]]
        out.update(have=cur.get("date"), added=0 if same_day else len(ch), changed=len(ch) if same_day else 0, unit="口（大台等效）",
                   sample=[{"code": "", "name": w, "old": a.get(w) if same_day else None, "new": b[w]} for w in WHO]
                   + [{"code": "", "name": f"{w}（{_LEG[k]}，口）", "old": (ia.get(w) or {}).get(k), "new": ib[w].get(k)}
                      for w in legs for k in legs[w]])
        out["todo"] = bool(ch)
    return out


def apply(store, raw: bytes, sha: str) -> Dict:
    """寫入。sha 要和預覽時同一個檔案；寫入前再完整檢查一次。"""
    with _lock:
        return _apply(store, raw, sha)


def _apply(store, raw: bytes, sha: str) -> Dict:
    pv = preview(store, raw)
    if not sha or sha != pv["sha"]:
        raise Bad("檔案和剛才預覽的不同，請重新選檔")
    if not pv["todo"]:
        raise Bad("內容和目前的資料相同，不用匯入")
    p = parse(raw)
    if p["kind"] == "inst":
        note = _apply_inst(store, p)
    else:
        note = _apply_futures(store, p)
    rec = {"at": _now().isoformat(timespec="seconds"), "sha": pv["sha"][:16], **{k: pv[k] for k in ("kind", "kind_zh", "date", "rows", "added", "changed")}}
    if note:
        rec["note"] = note
    st, log = store.read_meta(LOG_KEY)
    if st != "error":
        store.set_meta(LOG_KEY, ([rec] + list(log or []))[:30])
    logger.info(f"站主手動匯入 {pv['kind_zh']} {pv['date']}：補上 {pv['added']}、更正 {pv['changed']}")
    return rec


def _apply_inst(store, p: Dict) -> str:
    import data_fetcher as df
    import inst_fix
    r = inst_fix.reconcile(store, p["date"], p["data"], INST_KEY, sha=p["sha"][:16])
    if not r["ok"]:
        raise RuntimeError("資料庫讀取失敗")
    prev = df.prev_trading_day(_now())
    if prev and p["date"] >= prev:           # 最近一個交易日：之後的掃描直接用這份，不再等自動抓取
        df._inst_memo_put(p["date"].replace("-", ""), p["data"])
    return ""


def _apply_futures(store, p: Dict) -> str:
    import time
    import taifex
    with taifex._refresh_lock:               # 和自動更新排隊，不互相蓋掉
        base = _futures_now(store)
        if ((base.get("futures") or {}).get("date") or "") > p["date"]:
            raise Bad("系統剛剛已自動取得較新的資料，不用匯入")
        v = dict(base, futures=p["data"], futures_source="期交所網站 CSV（站主手動匯入）", fetched_at=time.time(),
                 stale=[k for k in (base.get("stale") or []) if k != "futures"])
        note = ""
        if not taifex.update_hist(store, v):
            # 分兩步寫（最新一日、歷史）：第一步已成功就照實說，畫面同步用新數字；歷史缺的那天下次自動更新會補
            st, now = taifex._read(store, "taifex_last")
            fut = (now or {}).get("futures") or {}
            if st == "error" or fut.get("date") != p["date"] or fut.get("items") != p["data"]["items"]:
                raise RuntimeError("資料庫寫入失敗")
            note = "最新一日已更新；歷史走勢的這一天還沒存成功，下次自動更新會補上"
        with taifex._lock:
            taifex._cache["v"], taifex._cache["ts"] = v, time.time()
    return note


def recent(store) -> List[Dict]:
    st, log = store.read_meta(LOG_KEY)
    return list(log or [])[:5] if st == "ok" else []
