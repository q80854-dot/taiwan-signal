"""快照讀取與驗證（PROPOSAL §3.1；ACCEPTANCE A06、A07、A32、A36、A40）。

快照是「可信匯出器」產生的固定欄位 JSON。這裡做兩層防護：
1. 整份快照：大小、UTF-8、巢狀深度、禁止 NaN／Infinity／重複 key、時區、產生時間不可在未來或過舊、
   路徑只接受白名單目錄。任一不符 → 整份拒收（SnapshotError）。
2. 每一段：**依白名單重建**，只留下已知欄位；字串一律必須是列舉值、日期或已登錄的代碼，
   所以快照裡夾帶的指令文字、金鑰、主機名、金額欄位都進不來。某一段不合格 → 該段標 invalid，
   其他段照常可用。

G1 只讀合成快照；G2 的匯出器要產出同一個格式（schema_version "1"）。
"""
from __future__ import annotations

import json
import math
import os
import re
import stat
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Dict, Iterable, List, Optional

from freshness import DATASETS as _FRESHNESS_DATASETS   # 只取常數；freshness 匯入時沒有副作用

SCHEMA_VERSION = "1"
MAX_DEPTH = 8
MAX_AGE_SEC = 3600            # 快照本身最多 1 小時（資料集各自的時效另依公布時間判斷）
MAX_FUTURE_SEC = 60
MAX_ITEMS = 40

DATASET_LABELS: Dict[str, str] = {k: zh for (k, zh, _src, _pub) in _FRESHNESS_DATASETS}
DATASET_PUBLISH: Dict[str, str] = {k: pub for (k, _zh, _src, pub) in _FRESHNESS_DATASETS}   # 台北時間 HH:MM
TPE = timezone(timedelta(hours=8))

# 與 jobrun.EXPECTED 同步（tests/agents/test_snapshot.py 比對；這裡不 import jobrun，避免連帶匯入 socket 等模組）
JOB_LABELS: Dict[str, str] = {
    "final": "08:20 正式定案",
    "premarket_report": "盤前市場報告",
    "close_scan": "16:30 盤後掃描",
    "shadow_settle": "17:25 影子資料結算",
    "postmarket_report": "盤後市場報告",
}
JOB_STATES = frozenset({"done", "zero", "pending", "running", "late", "missing", "not_applicable", "failed"})

# 來源代碼：G2 匯出器負責把主機名對應成這些代碼；不在表上的來源一律不輸出（不外送主機名）。
SOURCE_LABELS: Dict[str, str] = {
    "twse_openapi": "證交所 OpenAPI",
    "twse_web": "證交所網站",
    "twse_mis": "證交所 MIS 即時報價",
    "tpex": "櫃買中心",
    "taifex": "期交所",
    "mops": "公開資訊觀測站",
    "tdcc": "集保結算所",
    "finmind": "FinMind",
    "yahoo": "Yahoo 歷史 K 線",
}
SOURCE_STATES = frozenset({"ok", "warn", "limited", "down", "unknown"})
SECTION_STATUS = frozenset({"ok", "unavailable"})
CALENDAR_SOURCES = frozenset({"official", "static"})
DATA_CLASSES = frozenset({"ops_health"})
SECTIONS = ("freshness", "job_health", "source_health")
TOP_KEYS = frozenset({"schema_version", "generated_at", "synthetic", "data_class", *SECTIONS})

_DATE_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


class SnapshotError(ValueError):
    """整份快照不可用（原因字串固定、不含快照內容）。"""


@dataclass(frozen=True)
class Snapshot:
    """解析後的快照。各段以 canonical JSON 字串保存，`sections` 每次回傳新的副本——
    呼叫端事後修改拿到的字典，不會影響工具送出的內容或證據（Codex G1 R1）。"""
    generated_at: datetime
    synthetic: bool
    data_class: str
    sections_json: str

    @property
    def sections(self) -> Dict[str, Dict[str, Any]]:
        return json.loads(self.sections_json)

    def section(self, name: str) -> Dict[str, Any]:
        return self.sections.get(name) or {"status": "unavailable"}


# ── 嚴格 JSON ─────────────────────────────────────────────
def _reject_constant(name: str):
    raise SnapshotError("non_finite_number")


def _finite_float(text: str) -> float:
    v = float(text)
    if not math.isfinite(v):               # 1e309 之類溢位成無限大
        raise SnapshotError("non_finite_number")
    return v


def _no_dup_pairs(pairs):
    out = {}
    for k, v in pairs:
        if k in out:
            raise SnapshotError("duplicate_key")
        out[k] = v
    return out


def strict_json_loads(raw: bytes, max_bytes: int) -> Any:
    """嚴格解析：大小上限、UTF-8、禁 NaN／Infinity、禁重複 key、巢狀深度上限。"""
    if len(raw) > max_bytes:
        raise SnapshotError("too_large")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise SnapshotError("not_utf8")
    if text.startswith("﻿"):
        raise SnapshotError("bom_not_allowed")
    try:
        data = json.loads(text, parse_constant=_reject_constant, parse_float=_finite_float,
                          object_pairs_hook=_no_dup_pairs)
    except SnapshotError:
        raise
    except (ValueError, RecursionError):
        raise SnapshotError("invalid_json")
    if _depth(data) > MAX_DEPTH:
        raise SnapshotError("too_deep")
    return data


def _depth(v: Any, d: int = 1) -> int:
    if d > MAX_DEPTH + 1:
        return d
    if isinstance(v, dict):
        return max([d] + [_depth(x, d + 1) for x in v.values()])
    if isinstance(v, list):
        return max([d] + [_depth(x, d + 1) for x in v])
    return d


# ── 欄位驗證小工具 ────────────────────────────────────────
def _in(v: Any, allowed) -> bool:
    """白名單查詢前先確認是字串（list／dict 不可雜湊，直接查會拋 TypeError）。"""
    return isinstance(v, str) and v in allowed


def _is_date(v: Any) -> bool:
    if not isinstance(v, str) or not _DATE_RE.fullmatch(v):
        return False
    try:
        date.fromisoformat(v)
        return True
    except ValueError:
        return False


def _opt_date(v: Any) -> bool:
    return v is None or _is_date(v)


def _is_int(v: Any, lo: int = 0, hi: int = 10**9) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and lo <= v <= hi


def _parse_ts(v: Any) -> Optional[datetime]:
    if not isinstance(v, str) or len(v) > 40 or not v.isascii():
        return None
    try:
        ts = datetime.fromisoformat(v.replace("Z", "+00:00"))
    except ValueError:
        return None
    return ts if ts.tzinfo is not None else None


def _items(v: Any) -> Optional[List[Any]]:
    if not isinstance(v, list) or len(v) > MAX_ITEMS:
        return None
    return v


# ── 各段重建 ──────────────────────────────────────────────
def _invalid(*problems: str) -> Dict[str, Any]:
    return {"status": "invalid", "problems": list(problems)}


def _clean_freshness(sec: Any) -> Dict[str, Any]:
    if not isinstance(sec, dict) or not _in(sec.get("status"), SECTION_STATUS):
        return _invalid("bad_section")
    if sec["status"] == "unavailable":
        return {"status": "unavailable"}
    today, cal, items = sec.get("today"), sec.get("calendar"), _items(sec.get("items"))
    if not isinstance(today, dict) or not _is_date(today.get("date")) or not isinstance(today.get("is_trading_day"), bool):
        return _invalid("bad_today")
    if (not isinstance(cal, dict) or not _in(cal.get("source"), CALENDAR_SOURCES)
            or not isinstance(cal.get("years_covered"), list) or len(cal["years_covered"]) > 5
            or not all(_is_int(y, 2000, 2100) for y in cal["years_covered"])):
        return _invalid("bad_calendar")
    if items is None:
        return _invalid("bad_items")
    out_items, seen = [], set()
    for it in items:
        if (not isinstance(it, dict) or not _in(it.get("dataset"), DATASET_LABELS) or it["dataset"] in seen
                or "expected_date" not in it or "observed_date" not in it     # 缺鍵≠明確的 null（沒有觀測）
                or not _opt_date(it.get("expected_date")) or not _opt_date(it.get("observed_date"))):
            return _invalid("bad_item")
        seen.add(it["dataset"])
        out_items.append({"dataset": it["dataset"], "expected_date": it.get("expected_date"),
                          "observed_date": it.get("observed_date")})
    return {"status": "ok",
            "today": {"date": today["date"], "is_trading_day": today["is_trading_day"]},
            "calendar": {"source": cal["source"], "years_covered": list(cal["years_covered"])},
            "items": out_items}


def _clean_job_health(sec: Any) -> Dict[str, Any]:
    if not isinstance(sec, dict) or not _in(sec.get("status"), SECTION_STATUS):
        return _invalid("bad_section")
    if sec["status"] == "unavailable":
        return {"status": "unavailable"}
    jobs = _items(sec.get("jobs"))
    td = sec.get("trading_day")
    if (not isinstance(sec.get("db_ok"), bool) or not _is_date(sec.get("date"))
            or not (td is None or isinstance(td, bool)) or jobs is None):
        return _invalid("bad_header")
    out_jobs, seen = [], set()
    for j in jobs:
        att = j.get("attempts") if isinstance(j, dict) else None
        if (not isinstance(j, dict) or not _in(j.get("job"), JOB_LABELS) or j["job"] in seen
                or not _in(j.get("state"), JOB_STATES) or not (att is None or _is_int(att, 0, 1000))):
            return _invalid("bad_job")
        seen.add(j["job"])
        out_jobs.append({"job": j["job"], "state": j["state"], "attempts": att})
    return {"status": "ok", "db_ok": sec["db_ok"], "date": sec["date"], "trading_day": td, "jobs": out_jobs}


def _clean_source_health(sec: Any) -> Dict[str, Any]:
    if not isinstance(sec, dict) or not _in(sec.get("status"), SECTION_STATUS):
        return _invalid("bad_section")
    if sec["status"] == "unavailable":
        return {"status": "unavailable"}
    since = _parse_ts(sec.get("observed_since"))
    srcs = _items(sec.get("sources"))
    if since is None or srcs is None:
        return _invalid("bad_header")
    out, seen = [], set()
    for s in srcs:
        if (not isinstance(s, dict) or not _in(s.get("code"), SOURCE_LABELS) or s["code"] in seen
                or not _in(s.get("state"), SOURCE_STATES) or not _is_int(s.get("samples"))
                or not _is_int(s.get("failures")) or s["failures"] > s["samples"]):
            return _invalid("bad_source")
        seen.add(s["code"])
        out.append({"code": s["code"], "state": s["state"], "samples": s["samples"], "failures": s["failures"]})
    return {"status": "ok", "observed_since": since.isoformat(), "sources": out}


_CLEANERS: Dict[str, Callable[[Any], Dict[str, Any]]] = {
    "freshness": _clean_freshness,
    "job_health": _clean_job_health,
    "source_health": _clean_source_health,
}


# ── 跨段時間一致性（A07、A40）────────────────────────────
def _bind_to_clock(sections: Dict[str, Dict[str, Any]], ts: datetime) -> None:
    """各段的日期必須與快照產生時間（台北）一致，且不得出現「未來」或「尚未公布卻說應有」的資料。

    G1 只能做到這一層：完整的「應有日期」重算需要官方交易日曆，留給 G2 匯出器（B-4）。
    """
    tpe = ts.astimezone(TPE)
    today, hm = tpe.date().isoformat(), tpe.strftime("%H:%M")
    f = sections["freshness"]
    if f.get("status") == "ok":
        if f["today"]["date"] != today:
            sections["freshness"] = _invalid("today_mismatch")
        else:
            for it in f["items"]:
                exp, obs = it["expected_date"], it["observed_date"]
                if (exp and exp > today) or (obs and obs > today):
                    sections["freshness"] = _invalid("future_date")
                    break
                if exp == today and not f["today"]["is_trading_day"]:
                    sections["freshness"] = _invalid("expected_on_non_trading_day")
                    break
                if exp == today and hm < DATASET_PUBLISH[it["dataset"]]:
                    sections["freshness"] = _invalid("expected_before_publication")
                    break
    j = sections["job_health"]
    if j.get("status") == "ok" and j["date"] != today:
        sections["job_health"] = _invalid("date_mismatch")
    s = sections["source_health"]
    if s.get("status") == "ok" and datetime.fromisoformat(s["observed_since"]) > ts:
        sections["source_health"] = _invalid("observed_since_future")


# ── 進入點 ────────────────────────────────────────────────
def parse_snapshot(raw: bytes, *, now: datetime, max_bytes: int = 48_000) -> Snapshot:
    data = strict_json_loads(raw, max_bytes)
    if not isinstance(data, dict):
        raise SnapshotError("not_object")
    if set(data) - TOP_KEYS:
        raise SnapshotError("unknown_top_level_key")
    if data.get("schema_version") != SCHEMA_VERSION:
        raise SnapshotError("schema_version")
    if not _in(data.get("data_class"), DATA_CLASSES):
        raise SnapshotError("data_class")
    if not isinstance(data.get("synthetic"), bool):
        raise SnapshotError("synthetic_flag")
    ts = _parse_ts(data.get("generated_at"))
    if ts is None:
        raise SnapshotError("generated_at")
    age = (now - ts).total_seconds()
    if age < -MAX_FUTURE_SEC:
        raise SnapshotError("future_dated")
    if age > MAX_AGE_SEC:
        raise SnapshotError("stale_snapshot")
    sections = {name: (_CLEANERS[name](data[name]) if name in data else {"status": "unavailable"})
                for name in SECTIONS}
    _bind_to_clock(sections, ts)
    return Snapshot(generated_at=ts, synthetic=data["synthetic"], data_class=data["data_class"],
                    sections_json=json.dumps(sections, ensure_ascii=False, sort_keys=True, allow_nan=False))


def _read_under(root: str, rel: str, max_bytes: int) -> bytes:
    """從白名單目錄的檔案描述元逐層開啟，每一層都不跟隨符號連結；末端用非阻塞開啟，
    先確認是一般檔案再讀（檢查與開檔之間被換成連結或 FIFO 都會被拒）。"""
    parts = rel.split(os.sep)
    if any(p in ("", ".", "..") for p in parts):
        raise SnapshotError("path_not_allowed")
    nofollow = getattr(os, "O_NOFOLLOW", 0)
    fds = []
    try:
        try:
            # 白名單根目錄本身也從 "/" 逐層不跟隨連結開啟，根目錄或其上層被換成連結時會失敗
            fds.append(os.open(os.sep, os.O_RDONLY | os.O_DIRECTORY))
            for p in [x for x in root.split(os.sep) if x]:
                fds.append(os.open(p, os.O_RDONLY | os.O_DIRECTORY | nofollow, dir_fd=fds[-1]))
            for p in parts[:-1]:
                fds.append(os.open(p, os.O_RDONLY | os.O_DIRECTORY | nofollow, dir_fd=fds[-1]))
            fd = os.open(parts[-1], os.O_RDONLY | nofollow | getattr(os, "O_NONBLOCK", 0), dir_fd=fds[-1])
        except OSError:
            raise SnapshotError("open_failed")
        fds.append(fd)
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise SnapshotError("not_regular_file")
        return os.read(fd, max_bytes + 1)
    finally:
        for d in reversed(fds):
            os.close(d)


def load_snapshot(path: str, *, allowed_dirs: Iterable[str], now: Optional[datetime] = None,
                  max_bytes: int = 48_000) -> Snapshot:
    """從檔案讀快照。路徑必須在白名單目錄內（解析符號連結後判斷）。"""
    if isinstance(allowed_dirs, (str, bytes)):      # 傳字串會被逐字元走訪，"/" 會放行所有路徑（審查 F3）
        raise SnapshotError("bad_allowed_dirs")
    dirs = list(allowed_dirs)
    if not dirs or not all(isinstance(d, str) and os.path.isabs(d) and os.path.realpath(d) != os.sep for d in dirs):
        raise SnapshotError("bad_allowed_dirs")
    real = os.path.realpath(path)
    roots = [os.path.realpath(d) for d in dirs]
    root = next((r for r in roots if os.path.commonpath([real, r]) == r), None)
    if root is None or real == root or root == os.sep:     # 對實際選用的根目錄再查一次
        raise SnapshotError("path_not_allowed")
    raw = _read_under(root, os.path.relpath(real, root), max_bytes)
    return parse_snapshot(raw, now=now or datetime.now(timezone.utc), max_bytes=max_bytes)
