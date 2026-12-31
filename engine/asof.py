"""當時看得到什麼（2027-01-01，站主專用、只讀）：給資料集、資料日、時刻與代號，回那時已經取得的官方版本，並和目前的版本對照。

- 只從擷取紀錄與保存的原始檔重建；沒有紀錄、那時還沒取得、或原始檔沒保存，都照實說，不拿別的版本代替。
- 掃描、訊號、風控、回測不可讀這裡（tests/test_asof_0101.py 固定）。
"""
from datetime import datetime, timedelta, timezone
from typing import Dict, Optional

from . import catalog, observe, store

TPE = timezone(timedelta(hours=8))


def _iso(at: str) -> str:
    """台北時間「2026-12-30 18:00」→ 和擷取紀錄同樣寫法（+08:00）的時間字串，含那一分鐘；字串比大小才會對。"""
    return datetime.strptime(at.strip().replace("T", " ")[:16], "%Y-%m-%d %H:%M").replace(second=59, tzinfo=TPE).isoformat(timespec="seconds")


def _tpe(iso: Optional[str]) -> Optional[str]:
    return datetime.fromisoformat(iso).astimezone(TPE).strftime("%Y-%m-%d %H:%M") if iso else None


def _version(ds, day: str, caps: list, code: str, as_of: Optional[str]) -> Dict:
    last = caps[-1]
    first = next(c for c in caps if c["content_hash"] == last["content_hash"])      # 這個版本第一次出現的時間
    rows = observe.rows_as_of(ds.key, day, as_of)
    return {"at": _tpe(last["captured_at"]), "since": _tpe(first["captured_at"]), "n_rows": last["n_rows"], "hash": last["content_hash"][:12],
            "source": last["url"].split("/")[2] if "//" in last["url"] else last["url"], "kept": rows is not None,
            "row": (rows or {}).get(code) if code else None}


def look(ds_key: str, day: str, at: str, code: str = "") -> Dict:
    """回 {"state": ok／not_yet／none, "then": 當時的版本, "now": 目前的版本, "changed": 兩版不同的欄位, ...}。參數不對拋 ValueError。"""
    ds = catalog.get(ds_key)
    if not ds:
        raise ValueError("沒有這份資料")
    datetime.strptime(day, "%Y-%m-%d" if len(day) == 10 else "%Y-%m")
    as_of, code = _iso(at), code.strip().upper()
    out = {"dataset": ds.key, "name": ds.name, "day": day, "at": _tpe(as_of), "code": code or None, "state": "none", "then": None, "now": None, "changed": []}
    caps = store.captures(ds.key, day)
    if not caps:
        return out
    out["first"], out["versions"] = _tpe(caps[0]["captured_at"]), len({c["content_hash"] for c in caps})
    out["now"] = _version(ds, day, caps, code, None)
    old = [c for c in caps if c["captured_at"] <= as_of]
    if not old:
        return {**out, "state": "not_yet"}
    out.update(state="ok", then=_version(ds, day, old, code, as_of), same=old[-1]["content_hash"] == caps[-1]["content_hash"])
    a, b = out["then"]["row"], out["now"]["row"]
    if a and b:
        out["changed"] = [{"field": f, "then": a.get(f), "now": b.get(f)} for f in sorted(set(a) | set(b)) if a.get(f) != b.get(f) and f not in ds.noise]
    return out


__all__ = ["look"]
