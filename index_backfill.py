"""今日分時收盤後官方回補（2026-12-08 站主：「沒有抓到資料的部分，下次抓取時用前一次的資料補齊」）。

盤中分時是每分鐘向證交所 MIS 取點；MIS 被限流或逾時的那幾分鐘就沒有點（線圖照實斷開，不用前後值硬接）。
證交所官方「每 5 秒指數統計」（MI_5MINS_INDEX）在收盤後公布當天 09:00:00～13:30:00 每 5 秒的加權指數，
收盤後抓到完整的一份，就把當天分時整條換成官方資料（每分鐘取整分那一筆），缺口一併補齊。
官方還沒公布（回「沒有符合條件的資料」）或資料不完整：不動原本的分時，下一輪再試。
"""
import logging
import re
from typing import List, Optional, Tuple

logger = logging.getLogger(__name__)

URL = "https://www.twse.com.tw/exchangeReport/MI_5MINS_INDEX?response=json&date={ymd}"
_FULL = [f"{h:02d}:{m:02d}" for h in range(9, 14) for m in range(60) if (h, m) <= (13, 30)]   # 09:00～13:30 共 271 個整分


def _num(s) -> Optional[float]:
    try:
        v = float(str(s).replace(",", "").strip())
        return v if v > 0 else None
    except (TypeError, ValueError):
        return None


def _same_day(j, ymd: str) -> bool:
    """報表日期必須是要的那天（2026-12-08 Codex 第 3 輪：不可把前一日整條當今天）。
    有 date 欄就比 date；沒有就比標題的民國日期（例：115年12月07日）；兩者都沒有視為無法確認。"""
    d = str(j.get("date") or "").strip()
    if d:
        return d == ymd
    try:
        roc = f"{int(ymd[:4]) - 1911}年{ymd[4:6]}月{ymd[6:8]}日"
    except (TypeError, ValueError):
        return False
    return roc in str(j.get("title") or "")


def parse(j, ymd: str) -> Optional[List[Tuple[str, float]]]:
    """官方 JSON → [(HH:MM, 加權指數)]，每分鐘取「HH:MM:00」那一筆（09:00 取 09:00:05 起第一筆，09:00:00 是昨收）。
    回 [] 表示官方還沒有這天的資料；回 None 表示格式不對或不是這一天（不使用）。"""
    if not isinstance(j, dict):
        return None
    if j.get("stat") != "OK":
        return []
    if not _same_day(j, ymd):
        return None
    fields = j.get("fields") or []
    try:
        ti, vi = fields.index("時間"), fields.index("發行量加權股價指數")
    except ValueError:
        return None
    out = []
    first_0900 = None
    for row in j.get("data") or []:
        try:
            t, v = str(row[ti]).strip(), _num(row[vi])
        except (IndexError, TypeError):
            continue
        if v is None:
            continue
        # 12/21 外部審查 E03：09:00:00 那一筆是開盤前（＝昨收，intraday_kline 同樣不算進 K 棒），
        # 原本被當成 09:00 的點，分時圖的「最低」就變成昨收。09:00 改用 09:00:05 起的第一筆。
        if t.startswith("09:00:") and t != "09:00:00" and first_0900 is None:
            first_0900 = v
        m = re.match(r"^(\d{2}):(\d{2}):00$", t)
        if not m:
            continue
        hm = int(m.group(1)) * 60 + int(m.group(2))
        if 9 * 60 < hm <= 13 * 60 + 30:
            out.append((t[:5], v))
    if first_0900 is not None:
        out.append(("09:00", first_0900))
    out.sort()
    return out


def fetch(ymd: str) -> Optional[List[Tuple[str, float]]]:
    import twse_http
    try:
        r = twse_http.get(URL.format(ymd=ymd), timeout=(8, 20))
        if r.status_code != 200:
            return None
        return parse(r.json(), ymd)
    except Exception as e:
        logger.warning(f"index_backfill: 證交所每 5 秒指數讀取失敗 {e}")
        return None


def apply(store, today: str, pts: List[Tuple[str, float]], lock) -> bool:
    """把官方分鐘點寫進 index_intraday（加鎖，與盤中取點共用同一把鎖）。
    必須 09:00～13:30 每一個整分都剛好一筆（271 筆）才整條替換；缺任何一分鐘就不寫，原本的分時不動。
    寫入失敗回 False（下一輪再試）。"""
    if [t for t, _ in pts] != _FULL:
        return False
    import time as _t
    from scheduled_jobs import read_index_intraday
    with lock:
        cur = read_index_intraday(store)
        if cur is None:
            return False                               # 資料庫讀取失敗：不寫，下一輪再試
        if cur.get("date") != today:
            cur = {"date": today, "series": {}, "prev": {}, "last": {}}
        cur["series"]["TAIEX"] = [[t, v, t + ":00"] for t, v in pts]
        cur.setdefault("official", {})["TAIEX"] = {"source": "證交所每 5 秒指數統計（MI_5MINS_INDEX）",
                                                    "n": len(pts), "at": int(_t.time())}
        ok = store.set_meta("index_intraday", cur)
    return ok is not False
