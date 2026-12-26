"""drawings.py — K 線畫線的儲存（2026-12-26，K 線第 2 階段）。

每人每檔一列，整份覆寫；身分只由呼叫端帶入登入者自己的 sub，沒有任何站主讀取路徑，日誌不印內容。
版本號 rev：兩台裝置同時改同一檔時，後存的那台會收到衝突（不會默默蓋掉另一台），由使用者選要留哪一份。
格式不對就整份拒收並說明，不默默丟掉其中幾個圖形。
"""
import json
import math
import re
from datetime import date
from typing import List, Optional, Tuple

POINTS = {"tl": 2, "ray": 2, "h": 1, "v": 1, "ch": 3, "rect": 2, "fib": 2, "txt": 1}   # 圖形 → 錨點數
MAX_ITEMS, MAX_BYTES, MAX_CODES, MAX_TEXT = 50, 16 * 1024, 300, 80
COLORS, WIDTHS = 9, 3                      # 顏色編號 0～8（前端 KL_PAL）、粗細 1～3
_CTRL = re.compile(r"[\x00-\x1f\x7f\u200b-\u200f\u2028-\u202e\u2066-\u2069\ufeff]")


class Bad(ValueError):
    """內容不合格（訊息可以直接給使用者看）。"""


def _price(v) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not 0 < v < 1e7:
        raise Bad("畫線的價格不正確")
    return round(float(v), 4)


def _int(v, lo: int, hi: int) -> int:
    if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
        raise Bad("畫線的顏色或粗細不正確")
    return v


def clean(items) -> List[dict]:
    """只留白名單欄位；任何一個圖形不合格就整份拒收。"""
    if not isinstance(items, list):
        raise Bad("畫線格式不正確")
    if len(items) > MAX_ITEMS:
        raise Bad(f"每檔最多 {MAX_ITEMS} 個圖形")
    out = []
    for it in items:
        if not isinstance(it, dict) or it.get("t") not in POINTS:
            raise Bad("畫線格式不正確")
        pts = it.get("p")
        if not isinstance(pts, list) or len(pts) != POINTS[it["t"]]:
            raise Bad("畫線格式不正確")
        ps = []
        for q in pts:
            if not isinstance(q, list) or len(q) != 2 or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(q[0])):
                raise Bad("畫線的日期不正確")
            try:
                date.fromisoformat(q[0])
            except ValueError:
                raise Bad("畫線的日期不正確")
            ps.append([q[0], _price(q[1])])
        o = {"t": it["t"], "p": ps, "c": _int(it.get("c", 1), 0, COLORS - 1), "w": _int(it.get("w", 2), 1, WIDTHS)}
        if it["t"] == "txt":
            x = _CTRL.sub("", str(it.get("x") or "")).strip()
            if not x:
                raise Bad("文字不能是空的")
            if len(x) > MAX_TEXT:
                raise Bad(f"文字最多 {MAX_TEXT} 個字")
            o["x"] = x
        if it.get("r") is not None:        # 畫的當下，第一個錨點那天的收盤：之後除權息整段重算時，用來提醒「價位可能已經移動」
            o["r"] = _price(it["r"])
        out.append(o)
    if len(json.dumps(out, ensure_ascii=False).encode()) > MAX_BYTES:
        raise Bad("這檔的畫線太多了，請刪掉一些再存")
    return out


def load(conn, sub: str, code: str) -> dict:
    r = conn.execute("SELECT data, rev FROM member_drawings WHERE sub=? AND code=?", (sub, code)).fetchone()
    if not r:
        return {"rev": 0, "items": []}
    r = dict(r)
    return {"rev": int(r["rev"]), "items": json.loads(r["data"])}


def save(conn, sub: str, code: str, rev: int, items: List[dict], now: str) -> Tuple[str, Optional[dict]]:
    """回傳 (ok／conflict／full, 內容)。rev 必須等於資料庫目前的版本；條件更新只有一邊會成功。"""
    data = json.dumps(items, ensure_ascii=False, separators=(",", ":"))
    if rev > 0:
        cur = conn.execute("UPDATE member_drawings SET data=?, rev=rev+1, updated_at=? WHERE sub=? AND code=? AND rev=?",
                           (data, now, sub, code, rev))
        if (cur.rowcount or 0) == 1:
            return "ok", {"rev": rev + 1}
        return "conflict", load(conn, sub, code)
    if not conn.execute("SELECT 1 FROM member_drawings WHERE sub=? AND code=?", (sub, code)).fetchone():
        n = dict(conn.execute("SELECT COUNT(*) AS n FROM member_drawings WHERE sub=? AND data<>'[]'", (sub,)).fetchone())["n"]
        if n >= MAX_CODES:
            return "full", None
    cur = conn.execute("INSERT INTO member_drawings (sub, code, data, rev, updated_at) VALUES (?, ?, ?, 1, ?) "
                       "ON CONFLICT (sub, code) DO NOTHING", (sub, code, data, now))
    if (cur.rowcount or 0) == 1:
        return "ok", {"rev": 1}
    return "conflict", load(conn, sub, code)
