"""官方檔案的欄位有沒有變（2026-12-31）。

從共用計時點（crawler.tally.seen）順手看已經下載完的 JSON／CSV 開頭，只記欄位名稱，不記內容；不多打請求、不改解析結果，
任何錯誤都不影響抓取。第一次看到先記下來，之後多了、少了、改名或換順序就提出；新格式連續出現 5 天才當成新的常態。
"""
import csv
import json
import logging
import re
import threading
import time
from typing import Dict, List, Optional
from urllib.parse import parse_qs, urlsplit

logger = logging.getLogger(__name__)
META = "crawler_shapes"
HEAD = 16384                  # 只看前 16 KB
MAX_KEYS = 150
ACCEPT_DAYS = 5
_SKIP = re.compile(r"(?i)(webMain\.aspx|Point\.aspx|Download\.ashx)$")      # 同一網址靠參數決定內容，欄位本來就不同
_FIELDS = re.compile(r'"fields"\s*:\s*(?=\[)')
_DIGITS = re.compile(r"\d{4,}")

_lock = threading.Lock()
_pend: Dict[str, List[str]] = {}
_st = {"at": 0.0}


def _name(x) -> str:
    """欄位名稱；標題裡的日期換成 #，每天換日期不算改格式。"""
    return re.sub(r"\d{4,}|\d+(?=[年月日])", "#", re.sub(r"<[^>]*>|\s+", "", str(x)))[:40]


def fields(body: bytes) -> Optional[List[str]]:
    """內容的欄位名稱；看不出來回 None。"""
    head = body[:HEAD]
    if not head or b"\0" in head:
        return None
    s = head.decode("utf-8-sig", "ignore").lstrip()
    if s[:1] in ("[", "{"):
        dec = json.JSONDecoder()
        try:
            if s[0] == "[":
                row = dec.raw_decode(s, s.index("{"))[0]
                return sorted(_name(k) for k in row) or None        # 物件的鍵沒有順序
            m = _FIELDS.search(s)
            return [_name(x) for x in dec.raw_decode(s, m.end())[0]] or None if m else None
        except (ValueError, TypeError):
            return None
    if s.startswith("<"):
        return None
    try:
        s = head.decode("utf-8-sig")
    except UnicodeDecodeError as e:
        s = head.decode("utf-8-sig", "ignore") if e.start >= len(head) - 4 else head.decode("cp950", "ignore")
    row = [_name(x) for x in next(csv.reader([s.lstrip().split("\n", 1)[0].rstrip("\r")]), [])]
    names = [x for x in row if x]
    return row if len(names) >= 3 and not any(re.fullmatch(r"[\d.,#/%+-]+", x) for x in names) else None


def note(item: str, source: str, url: str, resp) -> None:
    try:
        from . import registry
        if not any(s["id"] == source and s["tier"] == "official" for s in registry.get(item).get("sources") or []):
            return
        p = urlsplit(str(url))
        body = getattr(resp, "content", None)
        if not isinstance(body, bytes) or _SKIP.search(p.path):
            return
        f = fields(body)
        if not f:
            return
        q = parse_qs(p.query)
        tag = "".join("?" + q[k][0] for k in ("data_name", "id", "type") if k in q)
        with _lock:
            _pend["|".join((item, source, _DIGITS.sub("#", p.path) + tag))] = f
    except Exception:
        pass


def merge(old: Optional[Dict], f: List[str], day: str) -> Dict:
    """把今天看到的欄位併進紀錄。{f 常態, since, last, new:{f, days}, was:{day, add, del}}"""
    if not old:
        return {"f": f, "since": day, "last": day}
    o = {k: v for k, v in old.items() if k != "new"}
    if f == old["f"]:
        return dict(o, last=day)
    new = old.get("new") or {}
    days = sorted(set((new.get("days") if new.get("f") == f else None) or []) | {day})
    if len(days) >= ACCEPT_DAYS:
        return {"f": f, "since": days[0], "last": day, "was": {"day": days[0], **diff(old["f"], f)}}
    return dict(o, last=day, new={"f": f, "days": days})


def diff(a: List[str], b: List[str]) -> Dict:
    return {"add": [x for x in b if x not in a], "del": [x for x in a if x not in b]}


def flush(force: bool = False) -> None:
    """ledger.flush 每次呼叫；先讀資料庫再併入。無法讀取時不學也不寫，留到下一輪。"""
    global _pend
    with _lock:
        if not _pend or (not force and time.time() - _st["at"] < 120):
            return
        take, _pend = _pend, {}
        _st["at"] = time.time()
    try:
        from state_store import store
        st, cur = store.read_meta(META)
        if st == "error":
            raise RuntimeError("紀錄無法讀取")
        cur = cur if isinstance(cur, dict) else {}
        day = time.strftime("%Y-%m-%d", time.gmtime(time.time() + 8 * 3600))
        out = dict(cur)
        for k, f in take.items():
            if k in cur or len(out) < MAX_KEYS:
                out[k] = merge(cur.get(k), f, day)
                if (out[k].get("new") or {}).get("days") == [day] and (cur.get(k) or {}).get("new") != out[k]["new"]:
                    from . import ledger, registry
                    ledger.event("valid", f"{registry.get(k.split('|')[0]).get('name', k)} 的官方檔案欄位和平常不同：{text(out[k])}")
        if out != cur and not store.set_meta(META, out):
            raise RuntimeError("寫入失敗")
    except Exception as e:
        with _lock:
            _pend = {**take, **_pend}
        logger.debug(f"crawler shapes flush: {e}")


def text(rec: Dict) -> str:
    d = diff(rec["f"], (rec.get("new") or {}).get("f") or rec["f"])
    cut = lambda xs: "、".join(xs[:5]) + ("…" if len(xs) > 5 else "")      # noqa: E731
    out = [w + cut(d[k]) for k, w in (("add", "多了 "), ("del", "少了 ")) if d[k]]
    return "；".join(out) or "欄位順序不同"


def table() -> Optional[Dict[str, Dict]]:
    """全部紀錄；無法讀取回 None。"""
    try:
        from state_store import store
        st, v = store.read_meta(META)
        return None if st == "error" else v if isinstance(v, dict) else {}
    except Exception:
        return None


def judge(item: str, tab: Optional[Dict], since: str) -> Dict:
    """一份資料的欄位有沒有變：{st, why}。since 以前沒再看到的檔案不算。"""
    if tab is None:
        return {"st": "skip", "why": "欄位紀錄無法讀取"}
    rs = [r for k, r in tab.items() if k.split("|", 1)[0] == item and (r.get("last") or "") >= since]
    bad = [r for r in rs if r.get("new")]
    if bad:
        return {"st": "warn", "why": text(bad[0])}
    if not rs:
        return {"st": "skip", "why": "還沒有欄位紀錄"}
    if all(r["since"] == r["last"] and not r.get("was") for r in rs):
        return {"st": "skip", "why": "第一次記下欄位，下次開始比"}
    return {"st": "pass", "why": f"{len(rs)} 個檔案的欄位和平常相同"}


def reset() -> None:
    global _pend
    with _lock:
        _pend = {}
        _st["at"] = 0.0
