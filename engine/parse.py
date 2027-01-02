"""位元組 → 逐列原始欄位。只做「拆開與定位」，不換算單位、不補 0、不改字；數值換算留給使用端。"""
import hashlib
import json
import re
from dataclasses import dataclass
from datetime import date as date_cls
from typing import Dict, Optional

from .catalog import Dataset


class ParseError(Exception):
    pass


@dataclass
class Parsed:
    data_date: Optional[str]              # YYYY-MM-DD 或 YYYY-MM；內容沒有日期時 None
    rows: Dict[str, Dict[str, str]]       # 鍵 → {欄位: 原始字串}
    n_raw: int                            # 官方回傳的列數（含重複與無鍵的列）
    dup: int
    declared: Optional[int]               # 官方自己宣告的筆數
    empty: bool = False                   # 官方明確回「該日無資料」

    def content_hash(self, noise=()) -> str:
        """內容雜湊：不受列順序與出表日期影響。"""
        h = hashlib.sha256()
        for k in sorted(self.rows):
            r = self.rows[k]
            h.update(json.dumps([k, [[f, r[f]] for f in sorted(r) if f not in noise]], ensure_ascii=False).encode())
        return h.hexdigest()


def to_date(v, period: str = "day") -> Optional[str]:
    """民國 1151224／11511、西元 20261224、115/12/24 → 2026-12-24／2026-11；看不懂回 None。"""
    s = re.sub(r"\D", "", str(v or ""))
    if period == "month":
        if len(s) == 5:
            s = str(int(s[:3]) + 1911) + s[3:]
        return f"{s[:4]}-{s[4:]}" if len(s) == 6 and "01" <= s[4:] <= "12" else None
    if len(s) == 7:
        s = str(int(s[:3]) + 1911) + s[3:]
    try:
        return date_cls(int(s[:4]), int(s[4:6]), int(s[6:])).isoformat() if len(s) == 8 else None      # 2/30 這類不存在的日期回 None
    except ValueError:
        return None


def parse(ds: Dataset, body: bytes) -> Parsed:
    try:
        j = json.loads(body.decode("utf-8-sig"))
    except Exception:
        raise ParseError("不是 JSON" + ("（回傳網頁）" if body.lstrip()[:1] == b"<" else ""))
    declared = date = None
    if isinstance(j, dict):
        stat = str(j.get("stat") or "")
        data = j.get("data")
        fields = j.get("fields")
        if data is None and j.get("tables") and stat == "OK":
            t = j["tables"][-1] or {}                     # 融資融券：最後一張表才是逐檔資料
            if ds.key == "tse_quote_web":                 # 每日收盤行情：十幾張表裡認標題，不靠位置
                hit = [x for x in j["tables"] if isinstance(x, dict) and "每日收盤行情" in str(x.get("title") or "")]
                if len(hit) != 1:
                    raise ParseError("找不到每日收盤行情表")
                t = hit[0]
            data, fields = t.get("data"), t.get("fields")
        if stat != "OK":
            if "沒有符合" in stat or "無資料" in stat or "查無" in stat:
                return Parsed(to_date(j.get("date")), {}, 0, 0, None, empty=True)
            raise ParseError(f"stat {stat[:40] or '空白'}")
        date = to_date(j.get("date"))
        declared = j.get("total") if isinstance(j.get("total"), int) else None
        if not isinstance(data, list) or not data:
            raise ParseError("stat OK 但沒有資料列")
        names = [str(x) for x in fields] if isinstance(fields, list) else []
        # 欄名可能重複（融資與融券各有一個「買進」），前面加序號，才不會互相蓋掉
        recs = [{f"{i:02d}" + (f" {names[i]}" if i < len(names) else ""): ("" if v is None else str(v))
                 for i, v in enumerate(r)} for r in data if isinstance(r, list)]
        idx = [int(x) for x in ds.code_field.split("+")]
        key_of = lambda r, _v=None: "|".join(list(r.values())[i].strip() for i in idx if i < len(r))
    elif isinstance(j, list):
        if not j:
            raise ParseError("空清單")
        recs = [{str(k).strip(): ("" if v is None else str(v)) for k, v in r.items()} for r in j if isinstance(r, dict)]
        cf = ds.code_field.split("+")
        if not recs or any(c not in recs[0] for c in cf):
            raise ParseError(f"找不到鍵欄位 {ds.code_field}")
        key_of = lambda r: "|".join(r.get(c, "").strip() for c in cf)
        if ds.date_field:
            ds_set = {to_date(r.get(ds.date_field), ds.period) for r in recs}
            if len(ds_set) != 1 or None in ds_set:
                raise ParseError(f"資料日不一致或看不懂：{sorted(str(x) for x in ds_set)[:4]}")
            date = ds_set.pop()
    else:
        raise ParseError("JSON 結構不符")
    rows, dup = {}, 0
    for r in recs:
        k = key_of(r)
        if not k.strip("|"):
            continue
        if k in rows:
            dup += 1
            continue
        rows[k] = r
    if not rows:
        raise ParseError("沒有可用的列")
    return Parsed(date, rows, len(recs), dup, declared)


def diff(old: Dict[str, Dict[str, str]], new: Dict[str, Dict[str, str]], noise=()) -> list:
    """逐鍵差異：[(鍵, added|removed|changed, {欄位: [舊, 新]})]。"""
    out = []
    for k in sorted(set(old) | set(new)):
        a, b = old.get(k), new.get(k)
        if a is None:
            out.append((k, "added", {f: [None, v] for f, v in b.items() if f not in noise}))
        elif b is None:
            out.append((k, "removed", {f: [v, None] for f, v in a.items() if f not in noise}))
        else:
            d = {f: [a.get(f), b.get(f)] for f in sorted(set(a) | set(b)) if f not in noise and a.get(f) != b.get(f)}
            if d:
                out.append((k, "changed", d))
    return out
