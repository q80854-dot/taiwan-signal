"""四張新表（只新增，不碰既有資料表）：

  engine_raw      原始檔本體，以內容 SHA-256 當主鍵：同一份內容只存一次，不覆寫
  engine_capture  每一次擷取：何時、從哪裡、拿到哪一份原始檔、內容雜湊、幾列。只新增 → 「某個時間點看得到什麼」可重建
                  raw_sha＝當次實際收到的位元組；body_sha＝保存的那一份。只有出表日期不同、內容相同時不重存，
                  body_sha 指向先前內容相同的那份；因容量上限沒存時是 NULL
  engine_day      資料日帳本：每個資料集每一天目前的判定（唯一會更新的一張）
  engine_change   同一資料日先後兩次擷取之間，哪一檔的哪個欄位從什麼變成什麼
"""
import gzip
import hashlib
import json
import logging
import os
import threading
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)
_ready = False
_lock = threading.Lock()

RAW_MAX_MB_DEFAULT = 400          # 原始檔總量上限；到了就停止保存新的原始檔並告警，不自動刪舊的
DB_STOP_PCT = 70                  # 資料庫用量到這裡也停止保存原始檔（health.py 的警告線）


def _ddl() -> str:
    from state_store import USE_PG
    pk = "BIGSERIAL PRIMARY KEY" if USE_PG else "INTEGER PRIMARY KEY AUTOINCREMENT"
    blob = "BYTEA" if USE_PG else "BLOB"
    return f"""
    CREATE TABLE IF NOT EXISTS engine_raw (
        sha256 TEXT PRIMARY KEY, codec TEXT NOT NULL, bytes INTEGER NOT NULL, stored INTEGER NOT NULL,
        body {blob} NOT NULL, created_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS engine_capture (
        id {pk}, dataset TEXT NOT NULL, data_date TEXT NOT NULL, captured_at TEXT NOT NULL, slot TEXT,
        raw_sha TEXT NOT NULL, body_sha TEXT, content_hash TEXT NOT NULL, n_rows INTEGER NOT NULL,
        url TEXT NOT NULL, transport TEXT NOT NULL, parser_ver TEXT NOT NULL, ms INTEGER, headers TEXT
    );
    CREATE INDEX IF NOT EXISTS idx_engine_capture_day ON engine_capture(dataset, data_date, id);
    CREATE TABLE IF NOT EXISTS engine_day (
        dataset TEXT NOT NULL, data_date TEXT NOT NULL, status TEXT NOT NULL, n_rows INTEGER, n_expected INTEGER,
        n_missing INTEGER, detail TEXT, content_hash TEXT, versions INTEGER NOT NULL DEFAULT 0,
        attempts INTEGER NOT NULL DEFAULT 0, last_error TEXT, first_seen_at TEXT, checked_at TEXT NOT NULL,
        settled_at TEXT, rule_ver TEXT,
        PRIMARY KEY (dataset, data_date)
    );
    CREATE TABLE IF NOT EXISTS engine_change (
        id {pk}, dataset TEXT NOT NULL, data_date TEXT NOT NULL, item TEXT NOT NULL, kind TEXT NOT NULL,
        fields TEXT NOT NULL, from_hash TEXT NOT NULL, to_hash TEXT NOT NULL, seen_at TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_engine_change_day ON engine_change(dataset, data_date);
    CREATE TABLE IF NOT EXISTS engine_bar_diff (
        data_date TEXT NOT NULL, ticker TEXT NOT NULL, source TEXT NOT NULL, kind TEXT NOT NULL,
        official_close DOUBLE PRECISION, stored_close DOUBLE PRECISION, official_volume BIGINT, stored_volume BIGINT,
        source_time TEXT, first_seen TEXT NOT NULL, last_seen TEXT NOT NULL,
        PRIMARY KEY (data_date, ticker, source)
    );
    """


def ensure() -> None:
    global _ready
    if _ready:
        return
    from state_store import store
    with _lock:
        if not _ready:
            with store._conn() as c:
                c.executescript(_ddl())
            _ready = True


def _db():
    ensure()
    from state_store import store
    return store._conn()


def raw_usage_mb() -> float:
    with _db() as c:
        r = c.execute("SELECT COALESCE(SUM(stored),0) AS s FROM engine_raw").fetchone()
    return float(r["s"] or 0) / 1e6


def raw_full_in(cap: float, days: int = 14) -> Optional[int]:
    """照最近幾天的用量，再幾天會到上限；紀錄不滿 5 天、沒有新增或已滿回 None。只供顯示。"""
    from datetime import datetime, timedelta
    from realtime import now_tpe
    now = now_tpe()
    with _db() as c:
        r = c.execute("SELECT COALESCE(SUM(stored),0) AS s, MIN(created_at) AS a FROM engine_raw WHERE created_at>=?",
                      ((now - timedelta(days=days)).isoformat(),)).fetchone()
    if not r["a"]:
        return None
    a = datetime.fromisoformat(str(r["a"]))
    span = (now - (a if a.tzinfo else a.replace(tzinfo=now.tzinfo))).total_seconds() / 86400
    left = cap - raw_usage_mb()
    return round(left / (float(r["s"]) / 1e6 / span)) if span >= 5 and r["s"] and left > 0 else None


def room_for_raw() -> Optional[str]:
    """還能不能保存原始檔；可以回 None，不行回原因。"""
    cap = float(os.environ.get("ENGINE_RAW_MAX_MB", RAW_MAX_MB_DEFAULT))
    used = raw_usage_mb()
    if used >= cap:
        return f"原始檔已達上限 {used:.0f}／{cap:.0f} MB"
    from state_store import USE_PG, store
    if USE_PG:
        b = store.db_size_bytes()
        disk = float(os.environ.get("DB_DISK_GB", "5")) * 1024 ** 3
        if b is not None and b / disk * 100 >= DB_STOP_PCT:
            return f"資料庫用量 {b / disk * 100:.0f}%"
    return None


def put(ds_key: str, data_date: str, resp, parsed_hash: str, n_rows: int, parser_ver: str, at: str, slot: str,
        keep_raw: bool, last: Optional[Dict] = None, changes: Optional[list] = None) -> Optional[str]:
    """原始檔、擷取紀錄、與上一版的差異在同一筆交易寫入（要嘛都有、要嘛都沒有）。回傳保存的那份 SHA-256。"""
    sha = hashlib.sha256(resp.body).hexdigest()
    same = last["body_sha"] if last and last["content_hash"] == parsed_hash else None
    with _db() as c:
        kept = same
        if not kept and keep_raw:
            z = gzip.compress(resp.body, 6, mtime=0)
            c.execute("INSERT INTO engine_raw(sha256,codec,bytes,stored,body,created_at) VALUES(?,?,?,?,?,?) "
                      "ON CONFLICT (sha256) DO NOTHING", (sha, "gzip", len(resp.body), len(z), z, at))
            kept = sha
        c.execute("INSERT INTO engine_capture(dataset,data_date,captured_at,slot,raw_sha,body_sha,content_hash,n_rows,url,"
                  "transport,parser_ver,ms,headers) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (ds_key, data_date, at, slot, sha, kept, parsed_hash, n_rows, resp.url, resp.transport,
                   parser_ver, resp.ms, json.dumps(resp.headers, ensure_ascii=False)))
        for item, kind, f in changes or []:
            c.execute("INSERT INTO engine_change(dataset,data_date,item,kind,fields,from_hash,to_hash,seen_at) "
                      "VALUES(?,?,?,?,?,?,?,?)", (ds_key, data_date, item, kind, json.dumps(f, ensure_ascii=False),
                                                  last["content_hash"], parsed_hash, at))
    return kept


def body(sha: Optional[str]) -> Optional[bytes]:
    """取回原始檔並重新核對雜湊；對不上就拋例外，不回傳壞的內容。"""
    if not sha:
        return None
    with _db() as c:
        r = c.execute("SELECT body FROM engine_raw WHERE sha256=?", (sha,)).fetchone()
    if not r:
        return None
    b = gzip.decompress(bytes(r["body"]))
    if hashlib.sha256(b).hexdigest() != sha:
        raise ValueError(f"原始檔 {sha[:12]} 雜湊不符，內容已損壞")
    return b


def captures(ds_key: str, data_date: str, as_of: Optional[str] = None) -> List[Dict]:
    """某資料日的擷取紀錄（舊→新）。as_of 給 ISO 時間就只回那時已經取得的＝時點查詢。"""
    q = "SELECT * FROM engine_capture WHERE dataset=? AND data_date=?"
    a = [ds_key, data_date]
    if as_of:
        q += " AND captured_at<=?"
        a.append(as_of)
    with _db() as c:
        return [dict(r) for r in c.execute(q + " ORDER BY id", tuple(a)).fetchall()]


def day(ds_key: str, data_date: str) -> Optional[Dict]:
    with _db() as c:
        r = c.execute("SELECT * FROM engine_day WHERE dataset=? AND data_date=?", (ds_key, data_date)).fetchone()
    return _day(r) if r else None


def days(limit: int = 200, ds_key: Optional[str] = None) -> List[Dict]:
    q, a = "SELECT * FROM engine_day", []
    if ds_key:
        q += " WHERE dataset=?"
        a.append(ds_key)
    with _db() as c:
        return [_day(r) for r in c.execute(q + " ORDER BY data_date DESC, dataset LIMIT ?", tuple(a) + (int(limit),)).fetchall()]


def _day(r) -> Dict:
    d = dict(r)
    d["detail"] = json.loads(d.get("detail") or "{}")
    return d


_DAY_COLS = ("status", "n_rows", "n_expected", "n_missing", "detail", "content_hash", "versions", "attempts", "last_error",
             "first_seen_at", "checked_at", "settled_at", "rule_ver")


def set_day(ds_key: str, data_date: str, **kw) -> None:
    cur = day(ds_key, data_date) or {"versions": 0, "attempts": 0}
    cur.update(kw)
    cur["detail"] = json.dumps(cur.get("detail") or {}, ensure_ascii=False)
    with _db() as c:
        c.execute(f"INSERT INTO engine_day(dataset,data_date,{','.join(_DAY_COLS)}) VALUES(?,?,{','.join('?' * len(_DAY_COLS))}) "
                  f"ON CONFLICT (dataset,data_date) DO UPDATE SET {','.join(f'{x}=EXCLUDED.{x}' for x in _DAY_COLS)}",
                  (ds_key, data_date) + tuple(cur.get(x) for x in _DAY_COLS))


def changes(limit: int = 100, ds_key: Optional[str] = None, data_date: Optional[str] = None) -> List[Dict]:
    q, a = "SELECT * FROM engine_change WHERE 1=1", []
    for col, v in (("dataset", ds_key), ("data_date", data_date)):
        if v:
            q += f" AND {col}=?"
            a.append(v)
    with _db() as c:
        return [dict(r, fields=json.loads(r["fields"])) for r in
                c.execute(q + " ORDER BY id DESC LIMIT ?", tuple(a) + (int(limit),)).fetchall()]


def verify_raw(limit: int = 50) -> Dict:
    """抽最近幾份原始檔重算雜湊（備份與還原演練時用同一支）。"""
    with _db() as c:
        shas = [r["sha256"] for r in c.execute("SELECT sha256 FROM engine_raw ORDER BY created_at DESC LIMIT ?", (int(limit),)).fetchall()]
    bad = []
    for s in shas:
        try:
            body(s)
        except Exception:
            bad.append(s)
    return {"checked": len(shas), "bad": bad}
