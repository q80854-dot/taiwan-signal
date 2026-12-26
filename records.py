"""records.py — 會員自己的個股紀錄：筆記、股數與平均成本（2026-12-27）。

每人每檔一列；身分只由呼叫端帶入登入者自己的 sub，沒有任何站主讀取路徑，日誌不印內容。
版本號 rev 的用法和 drawings.py 相同：兩台裝置同時改同一檔時，後存的那台收到衝突，不默默蓋掉另一台。
"""
import json
import math
import re
from typing import Dict, List, Optional, Tuple

MAX_NOTE, MAX_CODES, MAX_ROWS = 1000, 300, 600    # MAX_ROWS 含已清空的列
MAX_Q, MAX_P = 10 ** 9, 10 ** 6
_CTRL = re.compile(r"[\x00-\x09\x0b-\x1f\x7f\u200b-\u200f\u2028-\u202e\u2066-\u2069\ufeff]")    # 保留換行


class Bad(ValueError):
    """內容不合格（訊息可以直接給使用者看）。"""


def clean(j: dict) -> dict:
    """回傳只含有值欄位的 dict；全部留白＝空的（代表清除這檔的紀錄）。"""
    note, q, p = j.get("note"), j.get("q"), j.get("p")
    if note is not None and not isinstance(note, str):
        raise Bad("筆記格式不正確")
    note = _CTRL.sub("", (note or "").replace("\r\n", "\n").replace("\r", "\n")).strip()
    if len(note) > MAX_NOTE:
        raise Bad(f"筆記最多 {MAX_NOTE} 個字")
    if (q is None) != (p is None):
        raise Bad("股數和平均成本要一起填")
    out = {"note": note} if note else {}
    if q is not None:
        if isinstance(q, bool) or not isinstance(q, int) or not 0 < q <= MAX_Q:
            raise Bad("股數要是大於 0 的整數")
        if isinstance(p, bool) or not isinstance(p, (int, float)) or not math.isfinite(p) or not 0 < p < MAX_P or round(p, 4) <= 0:
            raise Bad("平均成本不正確")
        out.update({"q": q, "p": round(float(p), 4)})
    return out


def _row(r) -> dict:
    r = dict(r)
    return dict(json.loads(r["data"]), code=r["code"], rev=int(r["rev"]))


def load_all(conn, sub: str) -> List[dict]:
    """包含已清空的列（只有代號與版本號）：前端存檔要帶對的版本號。"""
    return [_row(r) for r in conn.execute(
        "SELECT code, data, rev FROM member_records WHERE sub=? ORDER BY code", (sub,)).fetchall()]


def load(conn, sub: str, code: str) -> dict:
    r = conn.execute("SELECT code, data, rev FROM member_records WHERE sub=? AND code=?", (sub, code)).fetchone()
    return _row(r) if r else {"code": code, "rev": 0}


def save(conn, sub: str, code: str, rev: int, rec: dict, now: str) -> Tuple[str, Optional[Dict]]:
    """回傳 (ok／conflict／full, 內容)。rev 必須等於資料庫目前的版本。"""
    data = json.dumps(rec, ensure_ascii=False, separators=(",", ":"))
    old = conn.execute("SELECT data FROM member_records WHERE sub=? AND code=?", (sub, code)).fetchone()
    if not old or (rec and dict(old)["data"] == "{}"):
        r = dict(conn.execute("SELECT COUNT(*) AS n, COALESCE(SUM(CASE WHEN data<>'{}' THEN 1 ELSE 0 END), 0) AS used "
                              "FROM member_records WHERE sub=?", (sub,)).fetchone())
        if (rec and int(r["used"]) >= MAX_CODES) or (not old and int(r["n"]) >= MAX_ROWS):
            return "full", None
    if rev > 0:
        cur = conn.execute("UPDATE member_records SET data=?, rev=rev+1, updated_at=? WHERE sub=? AND code=? AND rev=?",
                           (data, now, sub, code, rev))
    else:
        cur = conn.execute("INSERT INTO member_records (sub, code, data, rev, updated_at) VALUES (?, ?, ?, 1, ?) "
                           "ON CONFLICT (sub, code) DO NOTHING", (sub, code, data, now))
    if (cur.rowcount or 0) == 1:
        return "ok", dict(rec, code=code, rev=rev + 1)
    return "conflict", load(conn, sub, code)
