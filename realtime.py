"""盤中即時報價（官方來源優先）。

來源順序：
  1. 證交所「基本市況報導網站」MIS（mis.twse.com.tw getStockInfo）——上市與上櫃都走這支，官方盤中即時成交價
  2. 富果 Fugle 即時行情 API（需 FUGLE_API_KEY；富邦證券旗下授權行情商）——MIS 抓不到時備援
都抓不到就回 None，由呼叫端明確告知「抓不到」，不用舊資料假裝即時。

盤中（09:00–13:35 台北時間）每 5 分鐘由 app.job_intraday_snapshot() 把掃描池全市場快照存進資料庫
meta["intraday_snapshot"]，個股頁另外即時查單一檔（10 秒快取）。
"""
import collections
import logging
import os
import threading
import math
import re
import time
from datetime import datetime, timedelta
from typing import Dict, Iterable, List, Optional, Tuple

import pytz
import requests

logger = logging.getLogger(__name__)

TZ = pytz.timezone("Asia/Taipei")
MIS_URL = "https://mis.twse.com.tw/stock/api/getStockInfo.jsp"
MIS_HOME = "https://mis.twse.com.tw/stock/index.jsp"
FUGLE_BASE = "https://api.fugle.tw/marketdata/v1.0"
_HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; TaiwanSignal/1.0)",
            "Referer": MIS_HOME, "Accept": "application/json, text/plain, */*"}
BATCH = 50

_lock = threading.Lock()
_session: Optional[requests.Session] = None
_session_at = 0.0
_cache: Dict[str, tuple] = {}          # code -> (ts, quote)
_CACHE_TTL = 10
_stats = {"mis_ok": 0, "mis_fail": 0, "fugle_ok": 0, "last_error": None, "last_ok_at": None,
          "mis_consec_fail": 0, "mis_breaker_until": None, "mis_skipped": 0}

# ★ 2026-11-12 MIS 斷路器（系統檢查以線上日誌確認）：今日盤中 MIS 每分鐘都「第 1、2 次」皆
# RemoteDisconnected（第 2 次已是重建的新連線，非連線池問題），價格全靠富果備援撐著；而每次失敗
# 都會重建 session、多打一次 MIS 首頁取 cookie——失敗越多打越兇，恐使證交所持續封鎖本機 IP。
# 連續失敗達門檻即暫停 MIS 一段時間、直接走既有富果備援（fresh_prices 逐檔改用 Fugle，兩者皆無
# 則 fail closed 不判斷——行為與現況相同，只是不再白打注定失敗的請求）；冷卻後放一次試探。
_MIS_TRIP_AFTER = 2          # 連續失敗幾批就跳閘
_MIS_COOLDOWN_SEC = 300      # 跳閘後暫停 MIS 的秒數（第一次）
# ★ 2026-12-02：12/02 11:30 起 MIS 先逾時、後「Remote end closed connection」，同一秒常有多批並行請求。
# 開發者社群普遍回報 MIS 限制約為「同一 IP 每 5 秒 3 個請求」，超過即暫時封鎖。全市場快照每 5 分鐘約 47 批、
# 原本 3 條並行同時發，瞬間流量遠超過此限制；部署時新舊兩台重疊又會加倍。
# 修正：① 全域節流，所有 MIS 請求（跨執行緒）間隔至少 _MIS_MIN_INTERVAL 秒（≈每 5 秒 3 個）；
# ② 斷路冷卻漸進加長（5→10→20→30 分鐘），封鎖期間不再一直敲門；成功一次即全部重置。
_MIS_MIN_INTERVAL = 1.7
_MIS_COOLDOWN_MAX = 1800
# ★ 2026-12-04：12/04 開盤 MIS 限流，漸進冷卻一路拉到 30 分鐘，09:00～10:16 盤中快照全部 0 檔。
# 對照 12/03（當時每次都是第 1 次跳閘、只停 5 分鐘）：限流時約每 10 分鐘仍有一輪完整快照（成功／失敗交替，
# 像是固定時間窗的請求配額）。盤中（平日 09:00～13:35）冷卻改為封頂 5 分鐘＝只跳過一輪；盤外照舊漸進。
_MIS_COOLDOWN_MAX_SESSION = 300
_SESSION_REBUILD_MIN_AGE = 300  # 失敗後重建 session 的最短間隔（秒）
_mis_gate = threading.Lock()
_mis_last_req = 0.0


def _mis_throttle():
    """在發出 MIS 請求前呼叫：與上一個 MIS 請求（任何執行緒）至少相隔 _MIS_MIN_INTERVAL 秒。"""
    global _mis_last_req
    with _mis_gate:
        wait = _mis_last_req + _MIS_MIN_INTERVAL - time.time()
        if wait > 0:
            _stats["mis_throttled"] = _stats.get("mis_throttled", 0) + 1
            time.sleep(wait)
        _mis_last_req = time.time()


# ★ 2026-12-30 盤中一次只送一個（正式環境 12/30 日誌：跳閘 37 次；5 分鐘快照在整分第 0 秒連送 3 個，前一個還沒回就送下一個；
# 其中 7 次在快照開始後 17～24 秒跳閘，10:00 逐筆核對為 3 個都逾時）。推測、尚待驗證：連續交易時段先等前一個請求回來再送，最多等 _MIS_WAIT_PREV 秒，
# 有請求卡住時不拖住到價檢查。只會讓請求更少重疊，不增加請求。
# 2026-12-31 第一天的統計：重疊送出 109 成功 89 失敗，單獨送出 403 成功 70 失敗；39 次跳閘多半是一批卡滿 10 秒、
# 3 秒後又送下一批，一次卡頓記成連續兩批失敗。改成大批次（10 檔以上）一直等到輪到自己或期限到，等不到就不送（由備援補）；
# 只查幾檔的到價檢查與指數照舊最多等 3 秒。有沒有減少跳閘，看下一個交易日的統計。
_MIS_WAIT_PREV = 3.0
_MIS_WAIT_BATCH = 15.0                               # 沒有給期限的大批次最多等幾秒
_mis_slot = threading.Semaphore(1)
_mis_fly_lock = threading.Lock()
_mis_fly = 0                                         # 現在有幾個 MIS 請求還沒回來
_mis_tally = {"day": None, "n": {}}                  # 當日連續交易時段：(送出秒數區間, 送出時有沒有別的請求, 是不是大批次) → [成功, 失敗]


class _MisFlight:
    """一個 MIS 請求從排隊到讀完內容。用法：fl = _MisFlight(期限, 檔數)；fl.skip 為真就不要送；送出前 fl.sent()；最後一定要 fl.close()。"""

    def __init__(self, deadline: Optional[float] = None, size: int = 1):
        self.held = self.flying = self.skip = False
        self.big = size >= _MIS_EMPTY_MIN
        self.others, self.key = 0, None
        if hot_window():
            left = deadline - time.time() if deadline else None
            w = (_MIS_WAIT_BATCH if left is None else left) if self.big else min(_MIS_WAIT_PREV, _MIS_WAIT_PREV if left is None else left)
            self.held = _mis_slot.acquire(timeout=max(0.0, w))
            self.skip = self.big and not self.held

    def sent(self):
        global _mis_fly
        n = now_tpe()
        with _mis_fly_lock:
            self.others, _mis_fly = _mis_fly, _mis_fly + 1
        self.flying = True
        if hot_window(n):
            self.key = (n.strftime("%Y-%m-%d"), n.second // 10 * 10, self.others > 0, self.big)

    def result(self, ok: bool):
        """記一次成功或失敗（只供日誌統計，不影響任何判斷）。"""
        if not self.key:
            return
        day, sec, busy, big = self.key
        self.key = None
        with _mis_fly_lock:
            if _mis_tally["day"] != day:
                _mis_tally.update(day=day, n={})
            _mis_tally["n"].setdefault((sec, busy, big), [0, 0])[0 if ok else 1] += 1

    def close(self):
        global _mis_fly
        with _mis_fly_lock:
            if self.flying:
                self.flying = False
                _mis_fly -= 1
        if self.held:
            self.held = False
            _mis_slot.release()


def mis_tally_text() -> Optional[str]:
    """當日盤中 MIS 請求依「送出時是每分鐘的第幾秒、有沒有別的請求還沒回來、是不是大批次」的成功／失敗數；沒有就回 None。"""
    with _mis_fly_lock:
        if _mis_tally["day"] != now_tpe().strftime("%Y-%m-%d") or not _mis_tally["n"]:
            return None
        rows = sorted((k, tuple(v)) for k, v in _mis_tally["n"].items())
    return "；".join(f"{s:02d}～{s + 9:02d} 秒{' 大批' if g else ''}{'（重疊）' if b else ''} 成功 {o} 失敗 {f}" for (s, b, g), (o, f) in rows)


def now_tpe() -> datetime:
    return datetime.now(TZ)


def market_open(dt: Optional[datetime] = None) -> bool:
    """平日 09:00–13:35（含收盤後五分鐘，等最後一盤），且當天不是國定假日。
    （2026-10-09：原本不判斷國定假日，導致連假日仍顯示「盤中」；改為一併排除休市日。
     官方假日清單查不到時退回『只看是否週末』，與 _is_tw_market_holiday 的保守行為一致。）"""
    dt = dt or now_tpe()
    if dt.weekday() > 4:
        return False
    m = dt.hour * 60 + dt.minute
    if not (9 * 60 <= m <= 13 * 60 + 35):
        return False
    try:
        from data_fetcher import _is_tw_market_holiday
        if _is_tw_market_holiday(dt):
            return False
    except Exception:
        pass
    return True


def _num(x) -> Optional[float]:
    try:
        v = float(str(x).replace(",", ""))
        return v if (v > 0 and math.isfinite(v)) else None     # 2026-12-09 Codex：Infinity／NaN 不收
    except Exception:
        return None


_session_lock = threading.Lock()


def _get_session() -> requests.Session:
    """同一時間只讓一條執行緒暖機（並行批次同時發現 session 過期時不重複打 MIS 首頁；Claude 審查第 9 輪）。"""
    global _session, _session_at
    s0 = _session                        # 讀一次存成區域變數：別條執行緒同時把它設成 None 時不回傳 None（Claude 審查第 10 輪）
    if s0 is not None and time.time() - _session_at <= 1800:
        return s0
    with _session_lock:
        if _session is None or time.time() - _session_at > 1800:
            s = requests.Session()
            s.headers.update(_HEADERS)
            try:
                # 取 session cookie（MIS 有時需要）。串流讀取並限總時間 12 秒：對方一點一點送資料時不讓暖機無限期卡住
                # 持鎖的執行緒（Codex 12/08 第 9 輪）
                _w = s.get(MIS_HOME, timeout=(4, 8), stream=True)
                _read_capped(_w, time.time() + 12)
                _w.close()
            except Exception:
                pass
            _session, _session_at = s, time.time()
        return _session


def _mk_norm(market: Optional[str]) -> Optional[str]:
    """市場代稱統一成 TSE／OTC；不知道回 None。"""
    m = (market or "").upper()
    if m in ("TSE", "TWSE", "TW", "上市"):
        return "TSE"
    if m in ("OTC", "TPEX", "TWO", "上櫃"):
        return "OTC"
    return None


def _ex_ch(code: str, market: Optional[str]) -> List[str]:
    m = (market or "").upper()
    if m in ("TSE", "TWSE", "TW", "上市"):
        return [f"tse_{code}.tw"]
    if m in ("OTC", "TPEX", "TWO", "上櫃"):
        return [f"otc_{code}.tw"]
    return [f"tse_{code}.tw", f"otc_{code}.tw"]     # 不知道市場就兩邊都問，MIS 只回存在的那邊


def parse_mis_row(r: Dict) -> Optional[Dict]:
    """把 MIS 一筆 msgArray 轉成統一格式。沒有成交價（尚未開盤／暫無成交）→ price=None，不猜。"""
    code = r.get("c")
    if not code:
        return None
    # z 是「這一盤（約 5 秒）的成交價」，這一盤沒有成交時是 "-"；最近一筆成交在 trade.z（含成交時間 trade.t）。
    tr = r.get("trade") if isinstance(r.get("trade"), dict) else {}
    price = _num(r.get("z"))
    trade_time = r.get("t")
    if price is None:
        price = _num(tr.get("z"))
        if price is not None:
            # 價格取自最近一筆成交時，時間也必須取自同一筆；沒有就當時間不明（不拿這一盤的 t 冒充成交時間，
            # 否則盤中成交會被當成 13:30 收盤撮合寫進日 K；Codex 12/08 第 9 輪）
            trade_time = tr.get("t") or None
    prev = _num(r.get("y"))
    d = str(r.get("d") or "")
    date = f"{d[:4]}-{d[4:6]}-{d[6:8]}" if len(d) == 8 else None
    q = {"code": code, "name": r.get("n"), "market": (r.get("ex") or "").upper(),
         "price": price, "prev_close": prev,
         "open": _num(r.get("o")), "high": _num(r.get("h")), "low": _num(r.get("l")),
         # 明確的 0 張回 0；"-"／缺欄位回 None（兩者意義不同：0＝確認沒成交，None＝不知道；Codex #291 第 16 輪）
         "volume_lots": int(float(r["v"])) if _num(r.get("v")) else (0 if str(r.get("v", "")).strip() in ("0", "0.0") else None),
         # 2026-12-02（第三方審查）：無漲跌幅限制的標的（部分 ETF／新上市前五日），MIS 以 9999.95／0.01 當佔位值。
         # Codex 最終審查：原始值照存（快照與廣度計算不變），另標示「MIS 佔位值＝無漲跌幅限制」，只給畫面判斷
         "limit_up": _num(r.get("u")), "limit_down": _num(r.get("w")),
         "no_price_limit": (lambda u, w: (u is not None and u >= 9999) or (w is not None and 0 < w <= 0.011))(_num(r.get("u")), _num(r.get("w"))),
         "time": trade_time, "date": date, "source": "證交所 MIS"}
    # 2026-12-03：來源是否「明確回報成交量為 0」（只給涵蓋率判斷用；volume_lots 的既有轉換不變——
    # 例如 "0.5" 仍落盤為 0，但它不是明確的 0，不能當成確認未成交）
    # 只認字面上就是 0 的寫法（0、0.0、0.00…）；1e-400、0,,0 這類會被轉成 0 的怪格式不算
    q["vol_zero"] = bool(re.fullmatch(r"0+(?:\.0+)?", str(r.get("v", "")).strip()))
    if price and prev:
        q["change"] = round(price - prev, 2)
        q["change_pct"] = round((price / prev - 1) * 100, 2)
    else:
        q["change"] = q["change_pct"] = None
    return q


_MIS_EMPTY_MIN = 10        # 一批至少這麼多檔、回空陣列才當失敗

# 2026-12-09 診斷（站主要求查「鉅亨與 MIS 同一秒價格不符 2～21%」）：快照那一次 MIS 抓取的原始時間欄位另存一份
# （fetch_mis 的 raw 參數，只綁在該次呼叫，不會被別的請求覆蓋），只在不符時寫日誌。
# 不放進 parse_mis_row 的回傳（那份會原樣回給畫面），也不寫資料庫、不影響任何判斷。
def _diag_fields(row: Dict) -> Optional[Dict]:
    try:
        tr = row.get("trade") if isinstance(row.get("trade"), dict) else None
        b, a = str(row.get("b") or ""), str(row.get("a") or "")
        return {"t": row.get("t"), "tlong": row.get("tlong"), "z": row.get("z"), "tv": row.get("tv"), "v": row.get("v"),
                "tr": {k: tr.get(k) for k in ("z", "t", "v", "ft") if k in tr} if tr else None,
                "b1": b.split("_")[0] or None, "a1": a.split("_")[0] or None}
    except Exception:
        return None


def mis_diag_summary(raw: Dict[str, Dict]) -> Dict:
    """這一次 MIS 原始列的時間欄位統計：有 z 的列裡，t 落在 5 秒格線、trade.t 與 t 不同、trade.z 與 z 不同各幾列
    （判斷 t 是不是成交時間）。"""
    rows = [(c, d) for c, d in (raw or {}).items() if d]
    n_z = n_tr = t_diff = z_diff = grid5 = 0
    for _c, d in rows:
        if _num(d.get("z")) is None:
            continue
        n_z += 1
        t = str(d.get("t") or "")
        if len(t) == 8 and t[6:8].isdigit() and int(t[6:8]) % 5 == 0:
            grid5 += 1
        tr = d.get("tr") or {}
        if tr.get("t") or tr.get("z"):
            n_tr += 1
            if tr.get("t") and str(tr.get("t"))[:8] != t[:8]:
                t_diff += 1
            if _num(tr.get("z")) is not None and abs((_num(tr.get("z")) or 0) - (_num(d.get("z")) or 0)) > 1e-6:
                z_diff += 1
    return {"with_z": n_z, "t_on_5s_grid": grid5, "with_trade": n_tr, "trade_t_differs": t_diff, "trade_z_differs": z_diff}


def _in_mis_session(n=None) -> bool:
    """平日 09:00～13:35（台北）。"""
    n = n or now_tpe()
    hm = n.hour * 60 + n.minute
    return n.weekday() < 5 and 9 * 60 <= hm <= 13 * 60 + 35


# ★ 2026-12-23 半開試探（正式環境 12/18～12/23 日誌：盤中 MIS 只有約 4～5% 的時間取得到資料；每次 5 分鐘冷卻一結束，
# 快照 3 條並行批次、熱報價、指數取點同時各送一個請求，全部等滿 10 秒讀取逾時才再跳閘，一天 46～60 次跳閘、300 多筆逾時）。
# 冷卻結束後先只放「一個」請求試探：試探成功才恢復全部；試探失敗直接重新冷卻，不再等第二批、也不做第二次重試。
# 試探期間其他呼叫照斷路處理（回空、走既有備援），所以這段期間的行為與冷卻中相同。
_probe_lock = threading.Lock()
_probe = {"tid": None, "at": 0.0}
_PROBE_STALE = 45.0           # 試探的執行緒超過這麼久沒回報（理論上不會：請求本身有逾時），就讓別人再試


def _mis_cooling() -> bool:
    """跳閘後的冷卻期間（還沒到試探時間）。"""
    u = _stats.get("mis_breaker_until")
    if not u:
        return False
    t = time.time()
    if t >= u:
        return False
    # 2026-12-04 審查：開盤前（例如 08:58）跳閘時用的是盤外的漸進冷卻（最長 30 分鐘），進入盤中後仍會一路停到 09:2x。
    # 盤中一律最多只停「最後一次跳閘後 5 分鐘」，與盤中跳閘的封頂一致。
    lt = _stats.get("mis_last_trip_at")
    if lt and t >= lt + _MIS_COOLDOWN_MAX_SESSION and _in_mis_session():
        return False
    return True


def _mis_breaker_open() -> bool:
    """True＝不要送 MIS。冷卻中一律 True；冷卻結束但還沒有成功過（半開）時，只讓第一個來的執行緒送一個試探請求。"""
    if not _stats.get("mis_breaker_until"):
        return False
    if _mis_cooling():
        return True
    me, t = threading.get_ident(), time.time()
    with _probe_lock:
        tid = _probe["tid"]
        if tid == me:
            return False                             # 自己就是試探者（同一個請求流程裡會檢查好幾次）
        if tid is None or t - _probe["at"] > _PROBE_STALE:
            _probe.update(tid=me, at=t)
            _stats["mis_probes"] = _stats.get("mis_probes", 0) + 1
            return False
    _stats["mis_probe_wait"] = _stats.get("mis_probe_wait", 0) + 1
    return True


def _mis_paused() -> bool:
    """只供判斷與統計：MIS 現在是不是暫停中。不登記試探權——真正要送請求的執行緒才可以呼叫 _mis_breaker_open。
    2026-12-27：原本排程主執行緒用 _mis_breaker_open 問狀態，試探權就登記在主執行緒名下，實際送請求的並行執行緒
    反而被當成「別人正在試探」擋掉；MIS 恢復後，熱報價與全市場快照仍一直是 0 檔。"""
    if not _stats.get("mis_breaker_until"):
        return False
    if _mis_cooling():
        return True
    tid = _probe["tid"]
    return tid is not None and tid != threading.get_ident() and time.time() - _probe["at"] <= _PROBE_STALE


def _mis_is_prober() -> bool:
    return _probe["tid"] == threading.get_ident()


def _mis_probe_release():
    """試探者結束（成功、失敗或沒送出）：放掉試探權。成功時斷路已在成功分支解除；失敗時已重新冷卻。"""
    if _probe["tid"] != threading.get_ident():
        return
    with _probe_lock:
        if _probe["tid"] == threading.get_ident():
            _probe.update(tid=None, at=0.0)


def _mis_health(ok, t0, code=None, err=None):
    """★ 2026-11-29 資料源備援總檢查 A1：MIS 用 Session.get（不經 requests.get 包裝），原本來源健康監測看不到；
    這裡手動記錄，讓 MIS 掛掉時健檢會轉紅並告警。"""
    try:
        import source_health
        source_health.record(MIS_URL, ok, (time.time() - t0) * 1000.0, code, err)
    except Exception:
        pass


# ★ 2026-12-29 MIS 省量（正式環境 12/24、12/28、12/29 日誌：每天跳閘 39～48 次；12/29 第一輪全市場快照 47 批成功取得
# 2,317 檔後，MIS 一路逾時到 13:40，盤中其餘時間官方報價是 0 檔）。推測原因是連續交易時段每 5 分鐘一口氣要全市場，
# 一恢復又立刻全開。改為連續交易時段只要幾批、輪流換一段代號，其餘由同一輪的備援提供（昨收逐檔核對官方，成交價抽樣核對）；
# 官方報價因此能整天持續和備援交叉核對。收盤後（定案日 K）照舊全市場都要。備援不可用時自動改回全市場都要。
MIS_SAMPLE_DEFAULT = 4
_mis_rot = {"day": None, "i": 0, "must": set()}   # must：上一輪備援有今天的成交、但核對不過而沒採用的代號（多半是除權息、新上市）
_MIS_MUST_MAX = 150                                # 每輪固定問 MIS 的代號上限（3 批），其餘名額才輪流


def mis_sample_batches() -> int:
    """連續交易時段每輪快照向 MIS 要幾批（MIS_SNAPSHOT_BATCHES；0＝照舊全市場都要）。"""
    try:
        return max(0, int(os.getenv("MIS_SNAPSHOT_BATCHES", str(MIS_SAMPLE_DEFAULT))))
    except ValueError:
        return MIS_SAMPLE_DEFAULT


def mis_sample(pairs: List[tuple], n: datetime, known: Iterable[str] = ()) -> List[tuple]:
    """這一輪快照要向 MIS 要的代號：連續交易時段輪流取一段，走完一圈再從頭；其他時段全部。
    MIS 暫停中不前進，恢復後從還沒輪到的地方接著要。
    known：有官方昨收可以核對備援的代號。昨收底表不可用（多數代號沒有）時備援整批不能採用，照舊全市場都要；
    少數沒有官方昨收的，加上上一輪備援核對不過的，只有 MIS 能給價，每輪都問。"""
    k = mis_sample_batches() * BATCH
    known = set(known)
    # 12/31：收盤集合競價（13:24:30～13:30:00）開始的那一輪也只抽樣。這時沒有新成交，畫面沿用前一輪；
    # 12/24～12/30 四個交易日這一輪都向 MIS 要全市場約 2,380 檔、幾乎全數沒有回應，只會增加被中斷的機會。13:30 後照舊全市場都要
    live = hot_window(n) or 13 * 3600 + 24 * 60 + 30 <= _dsec(n) < 13 * 3600 + 30 * 60
    if not k or len(pairs) <= k or not live or sum(1 for c, _m in pairs if c in known) * 5 < len(pairs) * 4:
        return pairs
    day = n.strftime("%Y-%m-%d")
    if _mis_rot["day"] != day:
        _mis_rot.update(day=day, i=0, must=set())
    must = [p for p in pairs if p[0] not in known or p[0] in _mis_rot["must"]]
    must = sorted(must, key=lambda x: (x[0] not in _mis_rot["must"], str(x[0])))[:_MIS_MUST_MAX]
    _ms = {c for c, _m in must}
    ps = sorted((p for p in pairs if p[0] not in _ms), key=lambda x: str(x[0]))
    i = _mis_rot["i"] % len(ps)
    if not _mis_cooling():
        _mis_rot["i"] = (i + k) % len(ps)
    return must + (ps[i:] + ps[:i])[:k]


def _cn_ready() -> bool:
    """鉅亨現在能不能當盤中主要來源：開著、沒被對方擋、沒被核對降級、上一輪不是中途停掉、
    開盤 15 分鐘後上一輪至少拿到一半今天的報價。"""
    try:
        import cnyes_quotes
        st = cnyes_quotes.status()
        if not cnyes_quotes.enabled() or st.get("blocked_until") or _demoted("cnyes") or st.get("last_mode") not in (None, "ok"):
            return False
        n = now_tpe()                             # 開盤一陣子後，上一輪還拿不到一半今天的報價：當作不能用
        return n.hour * 60 + n.minute < 9 * 60 + 15 or (st.get("last_n") or 0) * 2 >= (st.get("last_req") or 0)
    except Exception:
        return False


def _past(deadline: Optional[float], margin: float = 1.0) -> bool:
    return bool(deadline) and time.time() > deadline - margin


def _capped(fn, end: float, default, name: str = ""):
    """在背景執行緒跑 fn()，呼叫端最多等到 end（絕對時間）就回 default（Codex 12/08 第 8 輪：硬期限由呼叫端保證）。
    同步的 requests 擋不住「慢慢送資料」與子函式自己的逾時；逾時的執行緒照常跑完（各請求另有自己的逾時），結果直接丟掉。"""
    box: Dict = {}

    def _run():
        try:
            box["v"] = fn()
        except Exception as e:                     # 交給呼叫端照「沒拿到」處理
            box["e"] = e
    th = threading.Thread(target=_run, name=f"capped-{name}", daemon=True)
    th.start()
    th.join(max(0.0, end - time.time()))
    if th.is_alive():
        _stats["capped_timeout"] = _stats.get("capped_timeout", 0) + 1
        logger.warning(f"snapshot：{name or '子工作'} 沒有在期限內完成，這一輪不採用")
        return default
    if "e" in box:
        logger.warning(f"snapshot：{name or '子工作'} 失敗 {type(box['e']).__name__} {box['e']}")
        return default
    return box.get("v", default)


def _is_timeout(e: BaseException) -> bool:
    """例外（含 requests 包裝過的底層例外）是否為讀取／連線逾時。串流讀本文時 urllib3 的 ReadTimeoutError
    會被包成 requests.ConnectionError，只看 requests.Timeout 會漏判（Codex 12/08 第 9 輪）。"""
    import socket
    seen = 0
    stack = [e]
    while stack and seen < 12:
        x = stack.pop()
        seen += 1
        if x is None:
            continue
        if isinstance(x, (requests.Timeout, socket.timeout, TimeoutError)):
            return True
        if type(x).__name__ in ("ReadTimeoutError", "ConnectTimeoutError"):
            return True
        stack += [getattr(x, "__cause__", None), getattr(x, "__context__", None)]
        stack += [a for a in getattr(x, "args", ()) if isinstance(a, BaseException)]
        stack.append(getattr(x, "reason", None) if isinstance(getattr(x, "reason", None), BaseException) else None)
    return False


def _read_capped(r, end: Optional[float]):
    """有期限時，讀本文也受期限限制（慢速一點一點送資料時 read timeout 擋不住總耗時；Codex 12/08 第 7 輪）。"""
    if not end or not hasattr(r, "iter_content"):
        return r                                 # 沒期限、或測試用的假回應
    buf = bytearray()
    try:
        for ch in r.iter_content(8192):
            buf += ch
            if time.time() > end:
                raise RuntimeError("讀取超過期限")
            if len(buf) > 4_000_000:
                raise RuntimeError("回應過大")
    except Exception:
        r.close()
        raise
    r._content = bytes(buf)
    r._content_consumed = True
    return r


_MIS_IDLE_SEC = 60                # 超過這麼久沒送過，舊連線多半已經被對方收掉
_mis_sent_at = {"t": 0.0}
_mis_conn_lock = threading.Lock()      # 判斷與關閉要一起做完，別的執行緒才不會拿到正在關的連線池


def _mis_fresh_conn(sess) -> Optional[int]:
    """1/1：停了一陣子才再問時，先把閒置的舊連線關掉，讓這一次用新連線；cookie 保留，不會多打首頁。
    12/31 斷路冷卻後的第一個請求常等滿 10 秒，舊連線失效是推測的原因之一，還沒證實：看 1/4 之後的日誌。回傳距上次送出幾秒（第一次送回 None），寫進失敗日誌供判斷。"""
    with _mis_conn_lock:
        t, last = time.time(), _mis_sent_at["t"]
        _mis_sent_at["t"] = t
        if last and t - last > _MIS_IDLE_SEC and hasattr(sess, "close"):
            sess.close()
    return round(t - last) if last else None


def _mis_short(text, part=()) -> str:
    """很短的回覆（40 字內）寫進日誌，看得出對方說了什麼；長串英數（可能是驗證碼或識別碼）與這次查的代號遮掉。"""
    s = re.sub(r"\s+", " ", str(text or "")).strip()
    for ch in part:
        s = s.replace(re.sub(r"^[a-z]+_|\.tw$", "", ch), "…")
    return f"「{re.sub(r'[0-9A-Za-z_-]{12,}', '…', s)}」" if 0 < len(s) <= 40 else ""


def _redact(e) -> str:
    """例外訊息去掉網址查詢參數（MIS 網址的 ex_ch 含查詢的代號；會員查過的代號不可進站主看得到的日誌與狀態；Codex 12/09）。"""
    return re.sub(r"\?[^\s'\")]*", "?…", str(e))[:300]


def _fetch_batch(part: List[str], deadline: Optional[float] = None, raw: Optional[Dict] = None) -> Dict[str, Dict]:
    """raw：傳入 dict 時存這一批的原始時間欄位（診斷用，見 _diag_fields）。
    deadline（絕對時間）：到期就不再送（含第二次重試）；每個請求的連線、讀取都不超過剩餘時間（Codex 12/08 第 7 輪）。"""
    try:
        return _fetch_batch_inner(part, deadline, raw)
    finally:
        _mis_probe_release()


def _fetch_batch_inner(part: List[str], deadline: Optional[float] = None, raw: Optional[Dict] = None) -> Dict[str, Dict]:
    global _session
    out: Dict[str, Dict] = {}
    if _mis_breaker_open():
        _stats["mis_skipped"] += 1               # 斷路中：直接回空，由呼叫端走富果備援
        return out
    tried = 0
    cut = False                                      # 這次請求的逾時被期限壓短過
    real_fail = False                                # 有沒有「不是因為期限壓短」的失敗（Claude 審查 12/08 第 8 輪）
    for attempt in (1, 2):
        if _past(deadline):
            _stats["mis_deadline_skip"] = _stats.get("mis_deadline_skip", 0) + 1
            break                                # 期限到：不再送；是否計入失敗由迴圈後依 tried／real_fail 判斷（Claude 審查第 9 輪）
        _t0 = time.time(); _rec = False
        fl, idle, slow = None, None, False
        try:
            if _mis_breaker_open():
                return out                           # 等節流時別的執行緒已跳閘：不再敲門
            fl = _MisFlight(deadline, len(part))     # 盤中先等前一個請求回來
            if fl.skip:
                _stats["mis_busy_skip"] = _stats.get("mis_busy_skip", 0) + 1
                break                                # 前一個一直沒回來：不再疊上去，這一批由備援補
            _mis_throttle()
            if _mis_breaker_open():                  # ★ 2026-12-04（Codex）：排隊等節流的期間別的執行緒剛跳閘 → 不送出
                _stats["mis_skipped"] += 1
                return out
            if _past(deadline):                      # 等節流的期間到期
                _stats["mis_deadline_skip"] = _stats.get("mis_deadline_skip", 0) + 1
                break
            _sess = _get_session()                   # 可能要先暖機取 cookie：暖機後再看一次期限（Codex 12/08 第 8 輪）
            if _past(deadline):
                _stats["mis_deadline_skip"] = _stats.get("mis_deadline_skip", 0) + 1
                break
            tried += 1
            _left = (deadline - time.time()) if deadline else None
            _to = (min(4.0, _left), min(10.0, _left)) if _left else (4, 10)
            cut = bool(_left is not None and _left < 10.0)
            fl.sent()
            idle = _mis_fresh_conn(_sess)
            r = _sess.get(MIS_URL, params={"ex_ch": "|".join(part), "json": "1", "delay": "0",
                                                    "_": int(time.time() * 1000)}, timeout=_to,
                                   **({"stream": True} if deadline else {}))
            if deadline and r.status_code == 200:
                r = _read_capped(r, deadline)
            if r.status_code != 200:
                if deadline and hasattr(r, "close"):
                    r.close()                        # stream 模式：不讀本文也要釋放連線（Codex 12/08 第 8 輪）
                _mis_health(False, _t0, r.status_code); _rec = True
                raise RuntimeError(f"HTTP {r.status_code}")
            # ★ 2026-12-03 資料來源稽核：MIS 被限流時常回 HTTP 200 但內容是 HTML（不是 JSON）。原本一拿到 200
            # 就記「成功」，解析失敗也不再記失敗，健檢一直只顯示黃燈；改成解析成功才算成功
            try:
                _js = r.json()
            except ValueError as _je:
                # 2026-12-08：記下內容類型與網頁標題（不記內文，避免把挑戰碼、網址參數寫進日誌），分辨限流／防火牆頁面
                _ct = str(r.headers.get("Content-Type", ""))[:40] if getattr(r, "headers", None) else ""
                _tm = re.search(r"<title[^>]*>([^<]{0,60})", r.text or "", re.I) if isinstance(getattr(r, "text", None), str) else None
                _tt = re.sub(r"\s+", " ", _tm.group(1)).strip() if _tm else "—"
                raise RuntimeError(f"HTTP 200 但內容不是 JSON（可能被限流）：{type(_je).__name__}；類型 {_ct or '—'}；標題 {_tt}；內容 {len(getattr(r, 'text', None) or '')} 字{_mis_short(getattr(r, 'text', None), part)}") from None
            if not isinstance(_js, dict):
                raise RuntimeError(f"HTTP 200 但格式異常：{type(_js).__name__}")
            _rows = _js.get("msgArray") or []
            # ★ 2026-12-04（Codex 抓資料建議第 9 項）：一批 10 檔以上卻回空陣列，原本照樣記「成功」，健檢看不出來。
            # 先「觀察」：健檢記失敗、寫警告、累計次數；不重試、不計入斷路（線上還沒看過這種情況，避免誤跳閘停掉 MIS）。
            # ★ 2026-12-06：少於 10 檔的查詢（個股頁、指數，可能是代號本身無效）回空陣列原本仍落到下面的「成功」分支，
            # 會把連續失敗次數歸零、解除斷路、更新最後成功時間——MIS 故障時個股頁一查就把故障蓋掉。
            # 改成一律算「無資料」：不記成功、不歸零失敗計數、不動斷路器；健檢只在大批次時記失敗（小查詢可能只是代號錯）
            if not _rows:
                _stats["mis_nodata"] = _stats.get("mis_nodata", 0) + 1
                if len(part) >= _MIS_EMPTY_MIN:
                    _stats["mis_empty"] = _stats.get("mis_empty", 0) + 1
                    _mis_health(False, _t0, r.status_code, f"HTTP 200 但 msgArray 是空的（要求 {len(part)} 檔）"); _rec = True
                    fl.result(False)
                    logger.warning(f"realtime.fetch_mis：要求 {len(part)} 檔回空陣列（累計 {_stats['mis_empty']} 次，可能 session 失效或限流）")
                return out
            for row in _rows:
                q = parse_mis_row(row)
                if q:
                    out[q["code"]] = q
                    if raw is not None:
                        raw[q["code"]] = _diag_fields(row)
            if not out:
                # 有回列但一列都解析不出來：不算成功（不更新成功時間、不解除斷路；Codex 12/08 第 7 輪）
                _stats["mis_nodata"] = _stats.get("mis_nodata", 0) + 1
                if len(part) >= _MIS_EMPTY_MIN:
                    _mis_health(False, _t0, r.status_code, f"HTTP 200 但 {len(_rows)} 列都無法解析（要求 {len(part)} 檔）"); _rec = True
                    fl.result(False)
                return out
            _mis_health(True, _t0, r.status_code); _rec = True
            fl.result(True)
            _stats["mis_ok"] += 1
            _stats["last_ok_at"] = time.time()
            _stats["mis_consec_fail"] = 0             # 成功即復原
            _stats["mis_breaker_until"] = None
            # 跳閘次數不再一成功就歸零（原本每次冷卻後第一批成功就歸零，整天都是「第 1 次跳閘」，
            # 5→10→20→30 分鐘的漸進式斷路從沒生效）；距離上次跳閘超過 1 小時才重新計算
            if _stats.get("mis_trips") and time.time() - (_stats.get("mis_last_trip_at") or 0) > 3600:
                _stats["mis_trips"] = 0
            return out
        except Exception as e:
            if not (cut and (_is_timeout(e) or "讀取超過期限" in str(e))):
                real_fail = True                          # 逾時被期限壓短而逾時的，不能證明 MIS 有問題
            if not _rec:
                _mis_health(False, _t0, None, e)          # 連線類例外（逾時、DNS）；HTTP 回應已在上面記過
            _stats["mis_fail"] += 1
            _stats["last_error"] = f"MIS: {_redact(e)}"
            _oth = fl.others if fl else 0
            if fl:
                if not (cut and (_is_timeout(e) or "讀取超過期限" in str(e))):
                    fl.result(False)                      # 被期限壓短的逾時不算（不能證明 MIS 有問題）
                fl.close()                                # 重試前的停頓不佔位置
            slow = _is_timeout(e)
            logger.warning(f"realtime.fetch_mis 批次失敗（第 {attempt} 次、{len(part)} 檔{f'，送出時另有 {_oth} 個未回' if _oth else ''}"
                           f"{f'，距上次送出 {idle} 秒' if idle and idle > _MIS_IDLE_SEC else ''}）: {_redact(e)}")
            # 下次重建 session（可能是 cookie 失效）。★ 2026-12-04（Codex）：限流時每次失敗都重建會多打一次 MIS 首頁、
            # 不經節流；改為同一個 session 用了 5 分鐘以上才重建
            if time.time() - _session_at > _SESSION_REBUILD_MIN_AGE:
                _session = None
            if _mis_is_prober():
                break                                # 試探只送一次：失敗就直接重新冷卻（2026-12-23）
            if attempt == 1 and not _past(deadline, 2.0):
                # 等滿逾時後 0.5 秒就重問，對方多半還在處理上一個、只回一小段不是資料的內容（12/31 日誌）：多隔一會兒再問
                time.sleep(2.0 if slow and not _past(deadline, 4.0) else 0.5)
        finally:
            if fl:
                fl.close()
    if tried == 0 or not real_fail:
        # 沒送出、或每次失敗都是「逾時被期限壓短」：不計入連續失敗（不知道 MIS 是否正常；Claude 審查 12/08 第 8 輪）。
        # 只送一次但那次是完整逾時或其他錯誤（期限不夠重試）仍算實際失敗，讓斷路器看得到（Codex 12/08 第 8 輪）
        return out
    _mis_note_batch_failure()                        # 本批兩次都失敗
    return out


def _mis_note_batch_failure():
    """一批（或一個指數）兩次都失敗：累計連續失敗，達門檻就跳斷路。個股批次與指數取點共用（2026-12-08 Codex：
    每分鐘指數取點遇到限流或逾時也要算進斷路，不能在 WAF 擋人時每分鐘繼續敲門）。"""
    _stats["mis_consec_fail"] += 1
    if _mis_is_prober():
        _stats["mis_probe_fail"] = _stats.get("mis_probe_fail", 0) + 1
    if (_stats["mis_consec_fail"] >= _MIS_TRIP_AFTER or _mis_is_prober()) and not _mis_breaker_open():
        trips = _stats.get("mis_trips", 0)
        _cap = _MIS_COOLDOWN_MAX_SESSION if _in_mis_session() else _MIS_COOLDOWN_MAX
        cool = min(_MIS_COOLDOWN_SEC * (2 ** trips), _cap)   # 盤外 5→10→20→30 分鐘；盤中封頂 5 分鐘
        _stats["mis_trips"] = trips + 1
        _stats["mis_last_trip_at"] = time.time()
        _stats["mis_breaker_until"] = time.time() + cool
        logger.warning(f"realtime: MIS 連續 {_stats['mis_consec_fail']} 批失敗（第 {trips + 1} 次跳閘），暫停 MIS {cool // 60} 分鐘，"
                       f"期間現價改用富果備援（皆無則不判斷，不以舊價替代）")


def fetch_mis(pairs: Iterable[tuple], workers: int = 3, deadline: Optional[float] = None,
              raw: Optional[Dict] = None) -> Dict[str, Dict]:
    """pairs: [(code, market)]。回傳 {code: quote}。每批 50 檔、最多 3 條並行，失敗的批次重試一次。
    deadline（絕對時間）：到期後還沒開始的批次不送（快照整輪有硬期限，見 snapshot；Codex 12/08 第 6 輪）。
    raw：傳入 dict 時存這一次抓到的原始時間欄位（診斷用）。"""
    chans: List[str] = []
    for code, mk in pairs:
        chans += _ex_ch(code, mk)
    parts = [chans[i:i + BATCH] for i in range(0, len(chans), BATCH)]
    out: Dict[str, Dict] = {}

    def _one(p_, rr=None):
        if _past(deadline):
            _stats["mis_deadline_skip"] = _stats.get("mis_deadline_skip", 0) + 1
            return {}
        rr = raw if rr is None else rr
        if rr is not None:                           # 只有要診斷欄位時才多傳一個參數（呼叫形式與原本相同）
            return _fetch_batch(p_, deadline, rr)
        return _fetch_batch(p_, deadline) if deadline else _fetch_batch(p_)
    if deadline:
        # 有期限：呼叫端最多等到期限就回已完成的批次；卡住的批次不等（Codex 12/08 第 8 輪：慢速本文、暖機請求都不能拖過期限）
        from concurrent.futures import ThreadPoolExecutor, wait
        ex = ThreadPoolExecutor(max_workers=max(1, min(workers, len(parts) or 1)), thread_name_prefix="mis")
        try:
            rrs = [({} if raw is not None else None) for _p in parts]   # 每批各自的診斷欄位：只合併期限內完成的批次
            n0 = 1 if _stats.get("mis_breaker_until") else len(parts)   # 半開：先送一批試探
            futs = [ex.submit(_one, p_, rr) for p_, rr in list(zip(parts, rrs))[:n0]]
            if n0 < len(parts):
                wait(futs, timeout=max(0.0, deadline - time.time()))
                if not _stats.get("mis_breaker_until"):             # 試探成功（斷路解除）才送其餘；失敗、空回應、逾時都不送
                    futs += [ex.submit(_one, p_, rr) for p_, rr in list(zip(parts, rrs))[n0:]]
            done, pend = wait(futs, timeout=max(0.0, deadline - time.time()))
            for f, rr in zip(futs, rrs):
                if f not in done:
                    continue
                try:
                    out.update(f.result())
                    if rr:
                        raw.update(rr)
                except Exception as e:
                    _stats["last_error"] = f"MIS: {_redact(e)}"
            if pend:
                _stats["mis_deadline_cut"] = _stats.get("mis_deadline_cut", 0) + len(pend)
                logger.warning(f"realtime.fetch_mis：{len(pend)} 批沒有在期限內完成，這一輪不等")
        finally:
            ex.shutdown(wait=False, cancel_futures=True)
        return out
    if len(parts) <= 1:
        for p_ in parts:
            out.update(_one(p_))
        return out
    if _stats.get("mis_breaker_until"):              # 半開：先送一批，斷路解除才展開其餘（與有期限的路徑一致）
        out.update(_one(parts[0]))
        if _stats.get("mis_breaker_until"):
            return out
        parts = parts[1:]
    from concurrent.futures import ThreadPoolExecutor
    _get_session()                                   # 先建好 session，避免並行時重複建立
    with ThreadPoolExecutor(max_workers=workers) as ex:
        for res in ex.map(_one, parts):
            out.update(res)
    return out


_fugle_calls: "collections.deque" = collections.deque()   # 最近 60 秒所有富果請求的時刻（快照、單檔報價、風控共用一個額度）
_fugle_lock = threading.Lock()
FUGLE_PER_MIN = 60          # 免費方案每分鐘 60 次


def fugle_room(reserve: int = 0) -> bool:
    """最近 60 秒的富果請求數加上要保留的次數，還在每分鐘上限內（Codex 12/08 第 6 輪：快照補價不可吃光風控與單檔報價的額度）。"""
    now = time.time()
    with _fugle_lock:
        while _fugle_calls and now - _fugle_calls[0] > 60:
            _fugle_calls.popleft()
        return len(_fugle_calls) + reserve < FUGLE_PER_MIN


def fugle_take(reserve: int = 0) -> bool:
    """查額度與記帳一次完成（同一把鎖內）：還有空間（保留 reserve 次之後）就記一次並回 True，否則不記、回 False。
    並行的快照與單檔查詢不會同時通過「還有空間」再各自記帳而超額（Codex 12/08 第 7 輪）。"""
    now = time.time()
    with _fugle_lock:
        while _fugle_calls and now - _fugle_calls[0] > 60:
            _fugle_calls.popleft()
        if len(_fugle_calls) + reserve >= FUGLE_PER_MIN:
            return False
        _fugle_calls.append(now)
        return True


def _fugle_bad(why: str) -> None:
    """富果 HTTP 200 但內容不能用：健康監測記失敗（requests 包裝只看到 200，會記成成功；Codex 12/08 第 8 輪）。"""
    _stats["last_error"] = f"Fugle: {why}"
    try:
        import source_health
        source_health.record(f"{FUGLE_BASE}/stock/intraday/quote", False, 0.0, 200, why)
    except Exception:
        pass


def _fugle_us(v):
    """富果時間（微秒 epoch）→ 台北 datetime；不合理回 None。"""
    try:
        if isinstance(v, bool) or v is None:
            return None
        return datetime.fromtimestamp(int(v) / 1e6, TZ)
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def fetch_fugle(code: str, st: Optional[Dict] = None, reserve: Optional[int] = None) -> Optional[Dict]:
    """富果單檔即時報價。st（可省略）：這一次呼叫的 HTTP 狀態寫在 st["status"]（不靠全域變數判斷 429，避免並行呼叫互相蓋掉）。
    價格與時間一律取「真正成交」的欄位（Codex 12/08 第 6 輪）：
    - 已收盤（isClose）：closePrice／closeTime。
    - 其他：lastTrade.price／lastTrade.time（最後一筆成交）。lastPrice 在試撮時是試撮價、lastUpdated 是任何更新的時間，都不能當成交。
    - 成交時間推出的日期必須等於回應的 date，否則不收。
    - 回應的代號必須是要求的代號；市場（TWSE／TPEx）照實填在 market_src，呼叫端核對（Codex 12/08 第 7 輪）。
    reserve（可省略）：給了就先查額度（保留 reserve 次）並記帳，沒空間就不送，st["status"]="local_limit"。"""
    key = os.getenv("FUGLE_API_KEY", "")
    if not key:
        return None
    try:
        # 一律查額度＋記帳（同一把鎖內）：沒空間就不送（Codex 12/08 第 8 輪：單檔、風控也不可送出第 61 次）
        if not fugle_take(reserve or 0):
            if st is not None:
                st["status"] = "local_limit"
            return None
        r = requests.get(f"{FUGLE_BASE}/stock/intraday/quote/{code}", headers={"X-API-KEY": key}, timeout=(3, 6), stream=True)
        if r.status_code == 200:
            r = _read_capped(r, time.time() + 9)    # 讀本文總時間上限（Codex 12/08 第 9 輪：不讓慢速回應卡住背景執行緒）
        elif hasattr(r, "close"):
            r.close()
        _stats["fugle_last_status"] = r.status_code
        if st is not None:
            st["status"] = r.status_code
        if r.status_code != 200:
            return None
        try:
            j = r.json()
        except ValueError:
            _fugle_bad(f"HTTP 200 但內容不是 JSON（{code}）")
            return None
        if not isinstance(j, dict) or str(j.get("symbol") or "").upper() != code.upper():
            _fugle_bad(f"回應代號不符或缺代號（要求 {code}）")
            return None                                # 回的不是要求的代號，或沒標代號（無從確認身分；Codex 12/08 第 8 輪）
        lt = j.get("lastTrade") if isinstance(j.get("lastTrade"), dict) else {}
        is_close = j.get("isClose") is True            # 只認布林 True（字串 "false" 不算已收盤；Codex 12/08 第 7 輪）
        if is_close and _num(j.get("closePrice")):
            price, tdt = _num(j.get("closePrice")), _fugle_us(j.get("closeTime"))
        else:
            price, tdt = _num(lt.get("price")), _fugle_us(lt.get("time"))
        if not price or tdt is None:
            return None                                # 沒有可確認時間的成交：不收（不拿試撮價或更新時間代替）
        d = j.get("date") or tdt.strftime("%Y-%m-%d")
        if tdt.strftime("%Y-%m-%d") != d:
            return None
        # 漲跌以「今日參考價」計算（與官方一致）；除權息日參考價≠昨收，審查關卡以參考價核對官方昨收而不採用。
        # 沒有參考價就不算漲跌、也不讓快照採用（不拿未調整昨收冒充；Claude 審查第 9 輪）
        prev = _num(j.get("referencePrice"))
        _ex = str(j.get("exchange") or "").upper()
        _stats["fugle_ok"] += 1
        return {"code": code, "name": j.get("name"), "market": None, "price": price, "prev_close": prev,
                "prev_raw": prev,
                "market_src": "TSE" if _ex == "TWSE" else "OTC" if _ex == "TPEX" else None,
                "open": _num(j.get("openPrice")), "high": _num(j.get("highPrice")), "low": _num(j.get("lowPrice")),
                "volume_lots": (j.get("total") or {}).get("tradeVolume"),
                "trades": _int_or_none((j.get("total") or {}).get("transaction")),   # 今日成交筆數（12/17：判斷是不是「活躍股」）
                "time": tdt.strftime("%H:%M:%S"), "date": d, "is_close": is_close, "source": "富果 Fugle（備援）",
                "change": round(price - prev, 2) if prev else None,
                "change_pct": round((price / prev - 1) * 100, 2) if prev else None}
    except Exception as e:
        _stats["last_error"] = f"Fugle: {e}"
        return None


def get_quote(code: str, market: Optional[str] = None) -> Optional[Dict]:
    """單一檔即時報價（10 秒快取）。回傳含 live 欄位：資料日期是今天、且目前在盤中。"""
    code = code.split(".")[0].upper()
    with _lock:
        hit = _cache.get(code)
        if hit and time.time() - hit[0] < _CACHE_TTL:
            return hit[1]
    q = fetch_mis([(code, market)]).get(code)
    if not q or not q.get("price"):
        fq = fetch_fugle(code)
        # 富果今天的列要過與風控現價相同的檢查（Codex 12/08 第 9 輪：單檔入口原本只比日期）：
        # 逐列合理性（含收盤集合競價、未來時間）、市場相符、未被快照降級、昨收（參考價）等於官方上一交易日收盤
        _now = now_tpe()
        _td = _now.strftime("%Y-%m-%d")
        if fq and fq.get("date") == _td:
            _off = _off_cache.get("map") if _off_cache.get("day") == _td else {}
            if not (not _demoted("fugle") and _row_ok(fq, _td, _now.hour * 60 + _now.minute, close_rule=False, now_sec=_dsec(_now))
                    and _row_fresh(fq, _now)          # 活躍股停在舊成交時間的不收（與盤中快照同一規則；Codex 12/08 第 11 輪）
                    and _fugle_mk_ok(fq, market) and _prev_ok(code, fq, _off or {}, {"checked": 0, "bad": 0})):
                fq = None
        elif fq and (not _fugle_mk_ok(fq, market) or (fq.get("date") or "") > _td):
            fq = None                            # 日期在今天之後：不是真的成交（Codex 12/08 第 10 輪）
        # 富果備援只在不比 MIS 舊時採用：MIS 已確認「今天尚無成交」時，不拿前一交易日的價格蓋掉（Codex #291 第 6 輪）
        if fq and (not q or (fq.get("date") or "") >= (q.get("date") or "")):
            q = fq
    if not q:
        return None
    today = now_tpe().strftime("%Y-%m-%d")
    q["live"] = bool(q.get("date") == today and market_open())
    q["fetched_at"] = time.time()
    with _lock:
        _cache[code] = (time.time(), q)
        if len(_cache) > 800:
            for k in sorted(_cache, key=lambda k: _cache[k][0])[:200]:
                _cache.pop(k, None)
    return q


def compute_breadth(quotes: Dict[str, Dict], today: Optional[str] = None, skip: Optional[set] = None) -> Dict:
    """由即時報價算盤中市場廣度。只算資料日期是今天的；沒成交價的歸 no_trade，資料日期不是今天的歸 stale。
    skip：不列入家數的代號（ETF／ETN），讓家數與證交所、櫃買公布的「股票」漲跌家數同一口徑。"""
    today = today or now_tpe().strftime("%Y-%m-%d")
    # limit_known：能判定漲跌的列中，漲停與跌停價都有值的檔數（MIS 回 "-" 時漲跌停家數其實是未知，不是 0）
    b = {"up": 0, "down": 0, "flat": 0, "limit_up": 0, "limit_down": 0, "no_trade": 0, "stale": 0, "limit_known": 0,
         "unknown": 0}       # unknown：有成交價但缺昨收，漲跌無法判定（不是沒成交；Codex 12/08）
    for code, q in quotes.items():
        if skip and code in skip:
            continue
        if q.get("date") != today:
            b["stale"] += 1
            continue
        p, pv = q.get("price"), q.get("prev_close")
        if not p:
            # 確認今天 0 量才算沒成交；有量缺價、價量都缺的是「未知」（與涵蓋率同口徑；Codex 第 3 輪）
            b["no_trade" if q.get("vol_zero") is True else "unknown"] += 1
            continue
        if not pv:
            b["unknown"] += 1
            continue
        b["up" if p > pv else "down" if p < pv else "flat"] += 1
        if q.get("limit_up") and q.get("limit_down"):
            b["limit_known"] += 1
        if q.get("limit_up") and p >= q["limit_up"]:
            b["limit_up"] += 1
        elif q.get("limit_down") and p <= q["limit_down"]:
            b["limit_down"] += 1
    return b


# 指數備援值的來源中文名（畫面照實標示；富果是盤中最後值、不是日線，不可標成「日線備援」；Codex 12/08 第 8 輪）
_IX_SRC = {"fugle": "富果", "twse_official": "證交所日線", "twse_fmnav": "證交所日線", "tpex": "櫃買中心日線", "tpex_openapi": "櫃買中心日線",
           "yfinance": "Yahoo 日線", "yahoo": "Yahoo 日線"}


_IX_LAG_SEC = 600         # 盤中指數成交時間落後現在超過 10 分鐘＝不是即時（指數每 5 秒更新一次）
# 2026-12-16 站主「30 秒跟不上就馬上跳下一個備援」：官方（MIS）指數成交時間落後超過 60 秒（約兩輪每 30 秒取點）就算跟不上，
# 改用較新的備援（鉅亨→Yahoo）；60 秒以內仍以 MIS 為準，備援時間晚幾秒也不取代
_IX_LIVE_SEC = 60


def index_live(x: Dict, now: Optional[datetime] = None) -> bool:
    """指數值是否「跟得上」：同 index_fresh，但落後不超過 60 秒（_IX_LIVE_SEC；剛好 60 秒仍算跟得上），開盤後前 5 分鐘也照比。"""
    return index_fresh(x, now, lag=_IX_LIVE_SEC)


def index_fresh(x: Dict, now: Optional[datetime] = None, lag: Optional[int] = None) -> bool:
    """指數值是否可當「今天的即時值」（Codex 12/08 第 12 輪）：資料日期是今天、不是日線備援；
    09:05～13:24:30 之間成交時間不可落後現在 10 分鐘以上（lag 可改門檻）、也不可晚於現在（時間格式不對也不算）。"""
    if not x or x.get("stale"):
        return False
    n = now or now_tpe()
    if x.get("date") != n.strftime("%Y-%m-%d"):
        return False
    sec = n.hour * 3600 + n.minute * 60 + n.second
    if sec < 9 * 3600 + 5 * 60 and lag is None:
        return True                              # 10 分鐘門檻：開盤前 5 分鐘一律算即時（既有行為）；60 秒門檻（index_live）照樣比落後秒數
    # 比較基準：盤中＝現在；收盤集合競價（13:24:30～13:30:30）＝競價開始；收盤後＝13:30:00。
    # 同一筆舊值不會因為進入競價或收盤就恢復成即時（Codex 12/08 第 13 輪）
    _a0 = 13 * 3600 + 24 * 60 + 30
    base = sec if sec <= _a0 else (_a0 if sec < 13 * 3600 + 30 * 60 + 30 else 13 * 3600 + 30 * 60)
    ts = hms_sec(x.get("time"))
    if ts is None or ts > sec:
        return False
    if sec >= 13 * 3600 + 30 * 60 + 30:
        # 收盤競價結束後：只有已反映收盤撮合（13:30:00 以後）的值才算當天最新；停在收盤前的值標延遲，
        # 並允許去找收盤值（Codex 12/08 第 14 輪：13:22 的值不可因與 13:30 只差 8 分鐘就整天算即時）
        return ts >= 13 * 3600 + 30 * 60
    return base - ts <= (_IX_LAG_SEC if lag is None else lag)


def index_final_official(x: Dict) -> bool:
    """官方（MIS）收盤定案值：不是備援來源、成交時間 13:30:00 以後。"""
    return bool(x) and not x.get("source") and not x.get("stale") and str(x.get("time") or "")[:8] >= "13:30:00"


def index_rank(x: Dict):
    """指數值的新舊順序：（資料日期、是否即時、是否官方收盤定案值、是否新鮮的官方值、成交時間）。今天勝過昨天、即時勝過日線備援、
    同日官方收盤定案值勝過任何備援值（備援收盤後的更新時間可能晚於 13:30；Codex 12/08 第 11 輪）、同日較晚的勝過較早的。"""
    # 第四項：仍跟得上的官方（MIS）值勝過備援值，即使備援時間晚幾秒（Codex 12/08 第 14 輪：不用備援取代乾淨的官方資料）。
    # 2026-12-16 站主「30 秒跟不上就馬上跳下一個備援」：門檻由 10 分鐘改 60 秒（index_live），MIS 落後超過 60 秒時較新的備援勝出
    return (x.get("date") or x.get("data_date") or "", 0 if x.get("stale") else 1,
            1 if index_final_official(x) else 0, 1 if (not x.get("source") and index_live(x)) else 0,
            str(x.get("time") or ""))


def _ix_src(src, default: str) -> str:
    s = str(src or "")
    if s.startswith("yfinance"):
        return "Yahoo 日線"
    return _IX_SRC.get(s, default)


def fetch_indices(fallback: bool = True, deadline: Optional[float] = None) -> Dict[str, Dict]:
    """加權指數與櫃買指數（MIS：t00 / o00）。
    MIS（mis.twse.com.tw）從雲端主機偶發連線逾時，造成首頁指數與走勢圖「一下有一下沒有」。
    這裡放寬逾時並重試一次；MIS 仍取不到的指數，改用官方日線值備援（加權＝富果/證交所、
    櫃買＝TPEx OpenAPI），確保首頁不整塊空白（備援值為官方收盤、非盤中即時，標 stale）。
    挑選順序（Codex 12/08 第 7 輪）：MIS 今天的值 → 鉅亨今天的值 → MIS 前一交易日的值（照實帶日期）→ 官方日線（stale）。
    deadline（絕對時間，可省略）：到期就不再送請求，回傳已取得的部分（快照整輪硬期限）。
    fallback=False：只要 MIS 值（每分鐘的分時取點用；不問鉅亨、不用日線值充數，取不到就不記）。"""
    try:
        return _fetch_indices_inner(fallback, deadline)
    finally:
        _mis_probe_release()


def _fetch_indices_inner(fallback: bool = True, deadline: Optional[float] = None) -> Dict[str, Dict]:
    out, older = {}, {}
    today = now_tpe().strftime("%Y-%m-%d")
    # 2026-12-08 今日分時：加權與櫃買合併成一次 MIS 請求（ex_ch 以 | 分隔），每輪只打 1 次；
    # 只有連線失敗、非 200、非 JSON（限流／WAF）才重試一次；200 但尚無成交（開盤前）不重試、不算失敗。
    want = {"t00": ("TAIEX", "加權指數"), "o00": ("OTC", "櫃買指數")}
    n_try = 0 if _mis_breaker_open() else (1 if _mis_is_prober() else 2)   # 斷路中直接走下方備援；試探只送一次
    n_bad = 0
    aborted = False
    saw_ok = False                               # 有一次 200 且是 JSON（即使尚無成交）就代表連線正常
    got = {}
    for attempt in range(n_try):
        if _past(deadline, 2.0):
            aborted = True                           # 快照整輪期限快到：沒做完，不記成失敗
            break
        _cut = False
        fl = None
        try:
            fl = _MisFlight(deadline)
            _mis_throttle()                          # ★ 2026-12-04（Codex）：指數也走全域節流，不在快照批次之間插隊
            if _mis_breaker_open() or _past(deadline, 2.0):
                aborted = True                       # 別的執行緒剛跳閘或期限快到：這一輪沒做完，不記成失敗
                break
            _ses = _get_session()                    # 可能要先暖機：暖機後再算剩餘時間
            if _past(deadline, 1.0):
                aborted = True
                break
            _left = (deadline - time.time()) if deadline else None
            _cut = _left is not None and _left < 10.0
            fl.sent()
            _mis_fresh_conn(_ses)
            r = _ses.get(MIS_URL, params={"ex_ch": "tse_t00.tw|otc_o00.tw", "json": "1", "delay": "0",
                                                    "_": int(time.time() * 1000)},
                                   timeout=(min(8.0, _left), min(10.0, _left)) if _left else (8, 10),
                                   **({"stream": True} if deadline else {}))
            if deadline and r.status_code == 200:
                r = _read_capped(r, deadline)
            elif deadline and hasattr(r, "close"):
                r.close()                            # stream 模式非 200：釋放連線（Claude 審查第 9 輪）
            if r.status_code != 200:
                n_bad += 1
                fl.result(False)
            else:
                rows = r.json().get("msgArray") or []
                saw_ok = True
                fl.result(True)
                for row in rows:
                    q = parse_mis_row(row)
                    if q and q.get("price") and q.get("code") in want:
                        got[q["code"]] = q
                break                                # 200：有回應就不再重試（沒成交的指數本輪不記）
        except Exception as e:
            _stats["last_error"] = f"指數: {e}"
            if _cut and (_is_timeout(e) or "讀取超過期限" in str(e)):
                aborted = True                       # 逾時是被快照期限壓短的：不能證明 MIS 有問題，不計失敗
            else:
                n_bad += 1
                if fl:
                    fl.result(False)
        finally:
            if fl:
                fl.close()
        if attempt == 0 and not _past(deadline, 3.0):
            time.sleep(0.5)
    for code, q in got.items():
        key, nm = want[code]
        row = {"name": nm, "price": q["price"], "prev_close": q["prev_close"], "change": q["change"],
               "change_pct": q["change_pct"], "open": q.get("open"), "high": q["high"], "low": q["low"],
               "time": q["time"], "date": q["date"]}
        (out if q.get("date") == today else older)[key] = row
    # 斷路計數（2026-12-08 Codex 第 3、4 輪）：指數成功不歸零共用的連續失敗次數（不讓指數掩蓋個股批次的故障）；
    # 指數另有自己的連續失敗計數：一輪兩次都是連線失敗或非 200 算失敗一輪，連續 2 輪以上才開始計入共用斷路
    # （零星一輪失敗不累積到共用斷路、停掉正常的個股報價）；別的執行緒中途跳閘或期限壓短就不記。
    # Codex 第 5 輪：200 但 msgArray 為空也是正常回應，要中斷連續失敗計數（不讓「失敗輪、空輪」交錯累積到跳閘）
    if got or saw_ok:
        _stats["idx_consec_fail"] = 0
    elif not aborted and n_try and n_bad >= n_try:
        _stats["idx_consec_fail"] = _stats.get("idx_consec_fail", 0) + 1
        if _stats["idx_consec_fail"] >= 2 or _mis_is_prober():
            _mis_note_batch_failure()                # 試探失敗：直接重新冷卻（2026-12-23）
    _mis_probe_release()                             # MIS 這一段已結束：先放掉試探權，不讓下面較慢的備援擋住個股批次
    # 第一備援（2026-12-08 站主核准）：鉅亨網今天的盤中指數（只收資料日期是今天、成交時段內的值，標來源；不是舊值）。
    # MIS 回的是前一交易日的值時也先試鉅亨（不讓昨天的值卡住今天的備援；Codex 12/08 第 7 輪）
    # MIS 今天的值若已落後 2 分鐘以上（例如還停在 09:01），也問鉅亨，兩者取成交時間較新的（Codex 12/08 第 8 輪）
    _n = now_tpe()
    _hm = _n.hour * 60 + _n.minute
    _now_s = _n.strftime("%H:%M:%S")
    # 13:30 以後 MIS 今天的值成交時間已在 13:30:00 以後＝官方收盤定案，不再問鉅亨、也不被取代（Claude 審查第 10 輪：
    # 原本收盤後 MIS 時間停在 13:30:00，「落後 2 分鐘」恆成立，鉅亨時間較晚就會取代官方收盤指數）
    _final = lambda k: _hm >= 13 * 60 + 30 and str(out[k].get("time") or "")[:8] >= "13:30:00"
    # MIS 今天的值仍新鮮（成交時間落後不到 10 分鐘）就以 MIS 為準，不問鉅亨（Codex 12/08 第 13 輪）
    _want = [k for k in ("TAIEX", "OTC") if k not in out or (not index_fresh(out[k], _n) and not _final(k))]
    if (fallback and _want and not _past(deadline, 5.0) and _n.weekday() < 5 and 9 * 60 <= _hm < 14 * 60):   # 只在核准的盤中時段用鉅亨
        try:
            import cnyes_quotes
            for k, v in cnyes_quotes.fetch_indices(today, deadline).items():
                if k not in _want or not v or v.get("date") != today:
                    continue
                vt = str(v.get("time") or "")[:8]
                if not vt or vt > _now_s:
                    continue                     # 時間在「現在」之後：不是真的成交（Codex 12/08 第 8 輪）
                if not index_fresh(v, _n):
                    continue                     # 鉅亨回的是同日較早的舊值（落後 10 分鐘以上）：不當即時值（Codex 12/08 第 12 輪）
                _mp, _cp = (out.get(k) or {}).get("prev_close"), v.get("prev_close")
                if k in out and not (_mp and _cp and abs(float(_mp) - float(_cp)) <= 0.005):
                    continue                     # 昨收與 MIS 今天的值不同或無從核對：不取代 MIS（Codex 12/08 第 12、13 輪）
                if k not in out or vt > str(out[k].get("time") or "")[:8]:
                    out[k] = v
        except Exception as e:
            _stats["last_error"] = f"指數鉅亨備援: {e}"
    for k, v in older.items():
        out.setdefault(k, v)                     # MIS 前一交易日的值：照實帶日期（畫面標日期，不當今天）
    # 備援：MIS 取不到的指數改用官方日線值（避免首頁指數／走勢圖整塊空白）。
    # date 留空（不是盤中值，任何「今天的盤中指數」判斷都不採用）；來源的實際資料日期放 data_date 供畫面照實標示
    missing = [k for k in ("TAIEX", "OTC") if k not in out]
    if missing and fallback and not _past(deadline, 12.0):
        try:
            import data_fetcher as _df
            if "OTC" in missing:
                t = _df._fetch_tpex()                 # TPEx OpenAPI 官方日線（穩定，不受 MIS 影響）
                if t and t.get("price"):
                    out["OTC"] = {"name": "櫃買指數", "price": t["price"], "prev_close": t.get("prev"),
                                  "change": t.get("chg_pt"), "change_pct": t.get("chg"),
                                  "high": None, "low": None, "time": None, "date": None, "data_date": t.get("date"),
                                  "source": _ix_src(t.get("source"), "櫃買中心日線"), "stale": True}
            if "TAIEX" in missing and not _past(deadline, 10.0):
                tw = _df._fetch_twii()                # 加權：富果／證交所官方（輕量，不觸發整包行情）
                if isinstance(tw, dict) and tw.get("price") and tw.get("source") != "error":
                    out["TAIEX"] = {"name": "加權指數", "price": tw["price"], "prev_close": tw.get("prev"),
                                    "change": tw.get("chg_pt"), "change_pct": tw.get("chg"),
                                    "high": None, "low": None, "time": None, "date": None, "data_date": tw.get("date"),
                                    "source": _ix_src(tw.get("source"), "日線"), "stale": True}
        except Exception as e:
            _stats["last_error"] = f"指數備援: {e}"
    return out


YAHOO_IX_URL = "https://query1.finance.yahoo.com/v8/finance/chart/%5ETWII?interval=1d&range=1d"
YAHOO_IX_SOURCE = "Yahoo 財經（備援）"
_yix_block = {"until": 0.0, "why": None}
_IX_CONT_END = 13 * 3600 + 24 * 60 + 30   # 連續交易到 13:24:30；之後是收盤集合競價


def _sec_of(n: datetime) -> int:
    return n.hour * 3600 + n.minute * 60 + n.second


def parse_yahoo_index(j, today: str, now: Optional[datetime] = None) -> Optional[Dict]:
    """Yahoo chart 的 meta（^TWII）→ 指數列。只收今天、連續交易時段（09:00:00～13:24:30）、不晚於現在、
    價格在當日高低之間且距前一日收盤 ±10.5% 以內的值。Yahoo 沒有櫃買指數，只用於加權。"""
    try:
        m = j["chart"]["result"][0]["meta"]
        if m.get("symbol") not in (None, "^TWII"):
            return None                          # 不是加權指數的回應
        price = float(m["regularMarketPrice"])
        prev = float(m.get("chartPreviousClose") or m.get("previousClose"))
        dt = datetime.fromtimestamp(int(m["regularMarketTime"]), TZ)
    except (KeyError, IndexError, TypeError, ValueError, OSError, OverflowError):
        return None
    if not (math.isfinite(price) and math.isfinite(prev)) or price <= 0 or prev <= 0:
        return None
    n = now or now_tpe()
    sec = _sec_of(dt)
    if dt.strftime("%Y-%m-%d") != today or not (9 * 3600 <= sec <= _IX_CONT_END) or dt > n:
        return None
    if abs(price / prev - 1) > 0.105:
        return None
    hl = []
    for f in ("regularMarketDayHigh", "regularMarketDayLow"):
        x = m.get(f)
        if x is None:
            hl.append(None)
            continue
        try:
            x = float(x)
        except (TypeError, ValueError):
            return None                          # 欄位有值但不是數字：整筆不收（不略過區間檢查）
        if not math.isfinite(x) or x <= 0:
            return None
        hl.append(x)
    hi, lo = hl
    if (hi is not None and price > hi + 1e-6) or (lo is not None and price < lo - 1e-6) or (hi is not None and lo is not None and lo > hi):
        return None
    return {"name": "加權指數", "price": round(price, 2), "prev_close": round(prev, 2),
            "change": round(price - prev, 2), "change_pct": round((price / prev - 1) * 100, 2),
            "open": None, "high": hi, "low": lo, "time": dt.strftime("%H:%M:%S"), "date": today, "source": YAHOO_IX_SOURCE}


def _fetch_yahoo_index(today: str, deadline: Optional[float] = None) -> Optional[Dict]:
    if time.time() < _yix_block["until"] or (deadline and time.time() > deadline - 2):
        return None
    end = deadline or (time.time() + 8.0)
    left = end - time.time()
    if _sec_of(now_tpe()) >= _IX_CONT_END:
        return None
    try:
        r = requests.get(YAHOO_IX_URL, headers=_HEADERS, timeout=(min(3.0, left / 2), min(4.0, left / 2)), stream=True)
        if r.status_code in (429, 403):
            r.close()
            _yix_block.update(until=time.time() + 600, why=f"HTTP {r.status_code}")   # 限流：10 分鐘內不再試
            return None
        if r.status_code != 200:
            r.close()
            return None
        r = _read_capped(r, end)                 # 讀本文也受期限限制（慢速傳送不拖過本輪）
        j = r.json()
    except Exception as e:
        _stats["last_error"] = f"指數 Yahoo 備援: {type(e).__name__}"
        return None
    n = now_tpe()
    if _sec_of(n) >= _IX_CONT_END:
        return None                              # 回應完成時已進入收盤集合競價：可能是試撮值配上舊時間，不收（同鉅亨規則）
    return parse_yahoo_index(j, today, n)


def index_backup(need: Iterable[str], ref: Dict[str, Dict], deadline: Optional[float] = None) -> Dict[str, Dict]:
    """2026-12-16 站主「30 秒跟不上就馬上跳下一個備援」：MIS 這一輪沒有跟得上的值（index_live）的指數，依序問鉅亨、Yahoo（只有加權）。
    只在連續交易時段（09:00～13:24:30）；兩家都要：今天、不晚於現在、成交時間落後不超過 10 分鐘（index_fresh）；
    ref（同一天 MIS 的前一日收盤）有值時，備援的前一日收盤要一致（差 0.005 以內），不一致不收；沒有 MIS 參考時鉅亨照收（同 5 分鐘快照的既有規則），
    Yahoo 則至少要能和 MIS 或本輪鉅亨的前一日收盤核對一致（無從核對就不收）。兩家都有時取成交時間較新的。回傳的列都帶 source；
    是否勝過本輪 MIS 由呼叫端用 index_rank 決定。"""
    need = [k for k in need if k in ("TAIEX", "OTC")]
    n = now_tpe()
    today = n.strftime("%Y-%m-%d")
    if not need or n.weekday() > 4 or not (9 * 3600 <= _sec_of(n) < _IX_CONT_END):
        return {}

    def _prev_ok(k, v, rf):
        rp = (rf.get(k) or {}).get("prev_close") if (rf.get(k) or {}).get("date") == today else None
        if rp is None:
            return None                              # 無從核對
        try:
            return abs(float(rp) - float(v.get("prev_close"))) <= 0.005
        except (TypeError, ValueError):
            return False

    def _ok(k, v, rf, need_ref=False):
        nv = now_tpe()                           # 用驗證當下的時間（請求期間時間已前進）
        if not v or v.get("date") != today or not v.get("price") or not index_fresh(v, nv):
            return False
        t = hms_sec(v.get("time"))
        if t is None or t > _sec_of(nv) or t > _IX_CONT_END:
            return False
        pk = _prev_ok(k, v, rf)
        return pk is True or (pk is None and not need_ref)

    out: Dict[str, Dict] = {}
    try:
        import cnyes_quotes
        for k, v in (cnyes_quotes.fetch_indices(today, deadline) or {}).items():
            if k in need and _ok(k, v, ref):
                out[k] = dict(v)
    except Exception as e:
        _stats["last_error"] = f"指數鉅亨備援: {type(e).__name__}"
    if "TAIEX" in need and not index_live(out.get("TAIEX") or {}):
        y = _fetch_yahoo_index(today, deadline)
        if y:
            rf = dict(ref)
            if not ((rf.get("TAIEX") or {}).get("date") == today and (rf.get("TAIEX") or {}).get("prev_close")) and out.get("TAIEX"):
                rf["TAIEX"] = out["TAIEX"]            # 沒有官方參考時，用本輪鉅亨的前一日收盤核對
            if _ok("TAIEX", y, rf, need_ref=True):
                cur = out.get("TAIEX")
                if not cur or (hms_sec(y["time"]) or 0) > (hms_sec(cur.get("time")) or 0):
                    out["TAIEX"] = y
    return out


FUGLE_SNAP_MAX = 15        # 每輪快照最多用富果補幾檔
FUGLE_RESERVE = 30         # 快照補價時，每分鐘額度至少保留這麼多次給單檔報價與風控（Codex 12/08 第 6 輪）
_FUGLE_GAP = 1.5
_SNAP_BUDGET = 230         # 整輪硬期限（秒）：快照每 5 分鐘一次，要留時間給會員到價檢查（Codex 12/08 第 6 輪）
_MIS_BUDGET = 150          # MIS 個股批次最多送到第幾秒；之後的批次不送（鉅亨已同時抓好，缺的由備援補）
_DEMOTE_SEC = 600          # 備援來源整批核對不過：之後 10 分鐘（約 2 輪）不採用，期滿且核對通過自動恢復
_bk_health: Dict[str, Dict] = {k: {"demoted_until": 0.0, "why": None, "at": None} for k in ("cnyes", "yahoo", "fugle")}
_bk_pool = None
_cn_fut = None             # 最近一次送出的鉅亨背景工作（還在跑就不再排新的）
_cn_lock = threading.Lock()
_off_cache: Dict = {"day": None, "map": {}, "at": 0.0}   # 最近一輪快照用的官方上一交易日收盤（風控現價的富果核對共用）
# 2026-12-10 站主核准（盤中補位改善）：每檔當天最近一次採用的「備援」成交時間；之後的備援列不得早於它。
# 只記備援（鉅亨、Yahoo、富果的成交時間都是實際成交秒）；MIS 的 t 是揭示時間，可能比實際成交晚幾秒，不拿來比（Codex 12/10）
_last_tick: Dict = {"day": None, "sec": {}}
_last_tick_lock = threading.Lock()
_PICK_LAG_SEC = 60         # 鉅亨補到的列成交時間落後抓取開始超過這麼多秒，才再問 Yahoo 有沒有較新的
_PICK_MAX = 300            # 每輪最多為比新舊多問 Yahoo 幾檔（成交量大的優先；不擠掉補缺價的時間）
_PICK_CUTOFF = 13 * 3600 + 24 * 60 + 30   # 鉅亨抓取開始在收盤集合競價（13:24:30）之後：不比新舊（收盤價以撮合那一筆為準）


def _fresh_pick_on() -> bool:
    """鉅亨補到但成交時間偏舊的代號，再問 Yahoo 取較新的一家（2026-12-10）；設 BACKUP_FRESH_PICK=0 關閉（鉅亨優先）。"""
    return os.getenv("BACKUP_FRESH_PICK", "1") != "0"


def _pick_fresher(a: Dict, b: Dict) -> str:
    """兩家都過關、同一檔：成交時間較新的勝；同一秒取累計張數較多的（同一秒內較後面那筆）；仍相同取 a。回傳 "a" 或 "b"。"""
    ta, tb = hms_sec(a.get("time")), hms_sec(b.get("time"))
    if ta is None or tb is None or ta == tb:
        if ta is None and tb is not None:
            return "b"
        va, vb = a.get("volume_lots"), b.get("volume_lots")
        if ta == tb and isinstance(va, (int, float)) and isinstance(vb, (int, float)) and vb > va:
            return "b"
        return "a"
    return "b" if tb > ta else "a"


def _same_sec_diff(a: Dict, b: Dict) -> bool:
    """同一成交秒、兩邊價格不同。張數是由股數截成整張，同張數也不能確定是同一筆成交（Codex 12/10 第 2 輪），
    所以不判誰錯、不剔除，只計數；這一檔維持鉅亨（與改版前相同）。"""
    ta, tb = hms_sec(a.get("time")), hms_sec(b.get("time"))
    return (ta is not None and ta == tb and a.get("price") is not None and b.get("price") is not None
            and abs(a["price"] - b["price"]) > 1e-6)


def _pick_decide(n: Dict, y: Dict) -> str:
    """鉅亨列 n 與 Yahoo 列 y（都已過全部關卡）選哪一家："yahoo"／"cnyes"／"same_sec_diff"／"vol_back"。
    後兩者保留鉅亨並計數。vol_back：Yahoo 成交時間較新、累計張數卻比鉅亨少 2 張以上（今天的累計量只會增加，
    較新的時間配上較少的量表示其中一邊不可信；容許 1 張是兩家截整張的誤差；Codex 12/10 第 2 輪）。"""
    if _same_sec_diff(n, y):
        return "same_sec_diff"
    if _pick_fresher(n, y) != "b":
        return "cnyes"
    vn, vy = n.get("volume_lots"), y.get("volume_lots")
    if isinstance(vn, (int, float)) and isinstance(vy, (int, float)) and vy + 1 < vn:
        return "vol_back"
    return "yahoo"


def _drop_rewind(rows: Dict[str, Dict], today: str) -> Tuple[Dict[str, Dict], int]:
    """備援的成交時間早於這一檔當天已採用過的備援成交時間 → 不收（舊快取，價格會倒退；12/10 實測鉅亨開盤後
    有效列約三成時間倒退）。沒有紀錄或時間無法解析的照原規則處理。只讀不寫；回傳（留下的列, 剔除檔數）。"""
    with _last_tick_lock:
        seen = dict(_last_tick["sec"]) if _last_tick["day"] == today else {}
    keep, n = {}, 0
    for c, q in rows.items():
        t, prev = hms_sec((q or {}).get("time")), seen.get(c)
        if t is not None and prev is not None and t < prev:
            n += 1
            continue
        keep[c] = q
    return keep, n


def _commit_ticks(today: str, *dicts: Dict[str, Dict]) -> int:
    """最後一步（同一把鎖內再比一次並記下，Codex 12/10：避免兩輪交錯時較舊的一輪蓋過去）：
    就地剔除早於紀錄的列，其餘今日成交時間記下（只往後推）。較舊交易日的遲到呼叫不改紀錄。回傳剔除檔數。"""
    n = 0
    with _last_tick_lock:
        if _last_tick["day"] is not None and today < _last_tick["day"]:
            return 0
        if _last_tick["day"] != today:
            _last_tick.update(day=today, sec={})
        sec = _last_tick["sec"]
        for d in dicts:
            for c in list(d):
                q = d[c]
                t = hms_sec((q or {}).get("time"))
                if t is not None and c in sec and t < sec[c]:
                    d.pop(c)
                    n += 1
        for d in dicts:
            for c, q in d.items():
                if not q or q.get("date") != today:
                    continue
                t = hms_sec(q.get("time"))
                if t is not None and t > sec.get(c, -1):
                    sec[c] = t
    return n


def _timed(fn, *a):
    """在背景執行緒裡記下實際開始與結束的台北時間（判斷抓取期間有沒有碰到收盤集合競價；Codex 12/08 第 8 輪）。"""
    s = now_tpe()
    r = fn(*a)
    return r, s, now_tpe()


def _auction_hit(start: datetime, end: datetime) -> bool:
    """實際抓取區間 [start, end] 與收盤集合競價（13:24:30～13:30:30）有重疊。"""
    if _in_close_auction(start) or _in_close_auction(end):
        return True
    if start.date() != end.date():
        return False
    s = start.hour * 3600 + start.minute * 60 + start.second
    e = end.hour * 3600 + end.minute * 60 + end.second
    return s < 13 * 3600 + 30 * 60 + 30 and e >= 13 * 3600 + 24 * 60 + 30


# ★ 2026-12-17 站主核准（盤中安全網 11:06 誤報）：00764B 這類債券 ETF 一天只成交十幾筆、每筆上百張，成交量過 500 張
# 卻可能 10 分鐘以上沒有新成交，被當成「停在舊快取的活躍股」整檔不收，安全網因此 10 分鐘拿不到價。
# 活躍與否改為同時看成交「頻率」：來源有提供今日累計筆數（富果）時，以「筆數 ÷ 09:00 到這筆報價本身的成交時間」
# 算每分鐘成交筆數，低於 _SPARSE_TRADES_PER_MIN 才算稀疏（分母至少 30 分鐘）。用報價自己的時間當分母，
# 停在舊快取的資料筆數與時間一起停住，頻率不會變低、照樣套落後關卡（12/17 審查：只看累計筆數會讓卡住的資料自己變成「稀疏」）。
# 債券 ETF（代號 00 開頭、B 結尾）一律不算活躍（MIS 沒有筆數；大額、稀疏成交是常態，價格變動也小）。
_SPARSE_TRADES_PER_MIN = 0.3
_SPARSE_MIN_WINDOW_MIN = 30
_BOND_ETF_RE = re.compile(r"00\d{2,4}B")


def _int_or_none(v) -> Optional[int]:
    try:
        n = int(v)
    except (TypeError, ValueError):
        return None
    return n if n >= 0 else None


def _sparse_trader(q: Dict) -> bool:
    """成交稀疏但單筆量大的標的：不套「活躍股成交時間落後」關卡（2026-12-17）。"""
    if _BOND_ETF_RE.fullmatch(str(q.get("code") or "").upper()):
        return True
    n = q.get("trades")
    if not isinstance(n, int) or isinstance(n, bool):
        return False
    t = hms_sec(q.get("time"))
    if t is None:
        return False
    mins = max((t - 9 * 3600) / 60.0, _SPARSE_MIN_WINDOW_MIN)
    return n < _SPARSE_TRADES_PER_MIN * mins


_STALE_LAG_SEC = 300      # 活躍股成交時間中位數落後抓取開始超過 5 分鐘 → 整批停滯
_STALE_MIN_LOTS = 500     # 今日成交 500 張以上才算活躍股（這種股票盤中幾乎每分鐘都有成交）
_STALE_MIN_N = 5          # 活躍股少於 5 檔：無從判斷，不據此剔除


def _stale_batch(rows: Dict[str, Dict], start: datetime, today: str) -> Optional[str]:
    """來源新鮮度關卡（Claude 審查第 9 輪）：備援來源整批停在舊時間時，逐列檢查都會通過（日期是今天、時間不晚於現在），
    同時間比對也配不到（時間對不上算不可比）。09:05～13:24 之間，活躍股的成交時間中位數若落後抓取開始超過 5 分鐘，
    判定整批停滯、這一輪不採用；回傳原因（不停滯回 None）。"""
    sec = start.hour * 3600 + start.minute * 60 + start.second
    if not (9 * 3600 + 5 * 60 <= sec <= 13 * 3600 + 24 * 60 + 30):   # 接到收盤集合競價關卡（13:24:30），中間不留空檔（Codex 12/08 第 11 輪）
        return None
    ts = []
    for c, q in (rows or {}).items():
        if not q or q.get("date") != today or (q.get("volume_lots") or 0) < _STALE_MIN_LOTS:
            continue
        if _sparse_trader(q if q.get("code") else dict(q, code=c)):   # 稀疏成交的不算活躍股（2026-12-17）
            continue
        t = str(q.get("time") or "")
        try:
            h, m, x = int(t[0:2]), int(t[3:5]), int(t[6:8])
        except ValueError:
            continue
        ts.append(h * 3600 + m * 60 + x)
    if len(ts) < _STALE_MIN_N:
        return None
    ts.sort()
    med = ts[len(ts) // 2]
    lag = sec - med
    if lag > _STALE_LAG_SEC:
        return f"活躍股 {len(ts)} 檔成交時間中位數 {med // 3600:02d}:{med % 3600 // 60:02d}，落後抓取時間 {lag // 60} 分鐘（疑似整批停滯）"
    return None


_ROW_LAG_SEC = 600        # 活躍股單檔成交時間落後抓取開始超過 10 分鐘 → 這一檔不收
def _row_fresh(q: Dict, start: Optional[datetime]) -> bool:
    """單檔新鮮度（Codex 12/08 第 10 輪）：整批停滯關卡在活躍股不足 5 檔時無從判斷，個別一檔停在舊快取仍會通過。
    09:05～13:24 之間，今日 500 張以上的活躍股，成交時間落後抓取開始超過 10 分鐘就不收（寧可缺價）。"""
    if not q or start is None:
        return True
    sec = start.hour * 3600 + start.minute * 60 + start.second
    if not (9 * 3600 + 5 * 60 <= sec <= 13 * 3600 + 24 * 60 + 30) or (q.get("volume_lots") or 0) < _STALE_MIN_LOTS:
        return True
    if _sparse_trader(q):
        return True
    ts = hms_sec(q.get("time"))
    if ts is None:
        return False
    return sec - ts <= _ROW_LAG_SEC


def _row_fresh_live(q: Dict, n: datetime) -> bool:
    """風控與到價提醒用的新鮮度：13:24:30 之後（集合競價、收盤）改以 13:24:30 為基準繼續檢查。
    _row_fresh 過了 13:24:30 就不檢查，停在 09:01 的價在 13:25 又會被收進來（12/28 獨立複查 5）。"""
    end = n.replace(hour=13, minute=24, second=30, microsecond=0)
    return _row_fresh(q, min(n, end))


def hms_sec(t) -> Optional[int]:
    """嚴格解析成交時間 HH:MM:SS（時 0～23、分秒 0～59）成秒數；格式或數值不對回 None（Codex 12/08 第 11 輪）。"""
    t = str(t or "")[:8]
    _d = t[:2] + t[3:5] + t[6:]
    if len(t) != 8 or t[2] != ":" or t[5] != ":" or not (_d.isascii() and _d.isdigit()):   # 只收 ASCII 數字（Codex 12/08 第 12 輪）
        return None
    h, m, x = int(t[:2]), int(t[3:5]), int(t[6:])
    if h > 23 or m > 59 or x > 59:
        return None
    return h * 3600 + m * 60 + x


_CLOSE_SEC = 13 * 3600 + 30 * 60


def final_bar_time_ok(q_time, settled: bool, vol, price=None, limit_up=None, limit_down=None,
                      now: Optional[datetime] = None) -> bool:
    """定案日 K 一筆的成交時間是否可收（Codex 12/08 第 11 輪）：
    - 要是有效的 HH:MM:SS，落在 09:00:00～13:35:00，且不晚於現在；
    - 13:30:00 以後：MIS 已處理這檔的收盤撮合，照收；
    - 早於 13:30：只有 13:40 以後（settled）而且是冷門股（今日不到 500 張，收盤可能沒有成交）、
      才收；活躍股早於 13:30 表示 MIS 回的是收盤前的快取，不收（寧缺勿錯，缺的由證交所／櫃買官方日行情補）。"""
    ts = hms_sec(q_time)
    if ts is None or not (9 * 3600 <= ts <= _CLOSE_SEC + 5 * 60):
        return False
    n = now or now_tpe()
    if ts > n.hour * 3600 + n.minute * 60 + n.second:
        return False
    if ts >= _CLOSE_SEC:
        return True
    if not settled:
        return False
    # 鎖漲跌停的活躍股也不例外（Codex 12/08 第 12 輪：舊成交價等於限價無法證明收盤沒有撮合）：留缺，由官方日行情補
    return (vol or 0) < _STALE_MIN_LOTS


def bar_ok(o, h, l, c, v) -> bool:
    """定案日 K 的一筆是否自洽（Codex 12/08 第 10 輪）：開高低收都 > 0、低 ≤ 開／收 ≤ 高、量不為負。"""
    try:
        o, h, l, c = float(o), float(h), float(l), float(c)
    except (TypeError, ValueError):
        return False
    if min(o, h, l, c) <= 0 or v is None or v < 0:
        return False
    e = 1e-6
    return l - e <= o <= h + e and l - e <= c <= h + e


def _trade_time_ok(t) -> bool:
    """備援報價的成交時間要落在真正會有成交的時段：09:00 前是開盤試撮、13:25～13:30 是收盤集合競價（試撮），
    這兩段時間的價格不是成交價，不收。13:30 整是收盤撮合，照收。"""
    t = str(t or "")[:8]
    if len(t) == 5:
        t += ":00"
    if len(t) != 8 or t[2] != ":" or t[5] != ":":
        return False
    return "09:00:00" <= t <= "14:30:00" and not ("13:25:00" <= t < "13:30:00")   # 收盤後來源的更新時間可能晚於 13:30


def _official_prev_closes(universe: List[Dict], today: str) -> Dict[str, float]:
    """官方日行情（證交所／櫃買）上一個交易日的收盤價，用來逐檔核對備援來源的昨收。
    只收資料日期剛好是「上一個交易日」的列（底表過舊或今天的盤中底表都不拿來比，避免誤殺）。"""
    try:
        from freshness import expected_date
        prev_day = expected_date("23:59", now_tpe())
        if prev_day >= today:
            return {}
    except Exception:
        return {}
    out = {}
    for s in universe:
        c = _num(s.get("close"))
        # 底表是盤中 MIS 備援價（intraday_base／phase_unknown／live）不是官方收盤，不拿來核對（Claude 審查 12/08 第 8 輪）
        if (s.get("code") and c and s.get("quote_date") == prev_day and not s.get("no_trade_date")
                and not s.get("price_is_ref") and not s.get("no_trade_today")
                and not (s.get("intraday_base") or s.get("phase_unknown") or s.get("live"))):
            out[s["code"]] = c
    return out


# 2026-12-09 站主指示（盤中 MIS 常缺漏，備援要能隨時補且正確）：當天官方除權除息名單（TWT48U／櫃買預告表）。
# None＝今天的名單無法確認（不放行無漲跌幅限制的 ETF）；set＝今天除權息的代號。由 snapshot() 每輪更新。
_exdiv_today: Dict = {"day": None, "codes": None, "at": 0.0}
_exdiv_lock = threading.Lock()
_exdiv_job: Dict = {"th": None}
_EXDIV_REFRESH = 3600      # 當天名單成功後每小時再確認一次（新結果與舊集合取聯集，只會更嚴）
_EXDIV_WAIT = 3.0          # 快照最多等名單幾秒；沒等到就這輪不放行無漲跌幅 ETF，背景載完下一輪再用（不擠壓其他備援的時間）
_exdiv_src: Dict = {"at": None}   # 最近一次載入的名單實際向官方抓取的時間（只有一個載入執行緒在寫）


def _load_exdiv_today(today: str) -> Optional[set]:
    """今天（台北）除權除息的代號集合；任何一點無法確認就回 None（不放行）。
    必須同時成立：兩個市場都是今天直接從官方取得（不接受沿用舊表）、沒有錯誤、官方都有回列、沒有任何一列解析不出日期或代號
    （Codex 12/09：沿用舊表、官方空表、漏解析的列都可能漏掉今天的除權息）。
    用 60 天的查詢：與排程預熱（scheduled_jobs 除權息預熱）同一份快取，通常不必等網路。"""
    try:
        import calendar_events
        v = calendar_events.get_ex_dividend(days=60) or {}
    except Exception as e:
        logger.warning(f"snapshot：除權除息預告表取不到 {type(e).__name__}")
        return None
    if (v.get("error") or v.get("errors") or v.get("stale_markets") or v.get("unavailable_markets")
            or v.get("as_of") != today):
        return None
    parse = v.get("parse") or {}
    for m in ("上市", "上櫃"):
        p = parse.get(m) or {}
        if not p.get("rows") or p.get("skipped"):
            return None
    _exdiv_src["at"] = v.get("fetched_at")
    return {str(x.get("code") or "").strip() for x in (v.get("items") or []) if x.get("date") == today}


def _exdiv_store(today: str, codes: Optional[set]) -> None:
    with _exdiv_lock:
        if _exdiv_today.get("day") != today:
            _exdiv_today.update(day=today, codes=None, at=0.0)
        if codes is None:
            return                               # 取不到：不覆蓋當天已確認的名單（Codex 12/09：並行時逾時不可蓋掉成功結果）
        old = _exdiv_today.get("codes")
        # 確認時間用名單實際抓取的時間，不是載入時間：沿用一小時前的快取不會被當成剛確認（Codex 12/09 第 2 輪）
        src = _exdiv_src.get("at")
        at = src if isinstance(src, (int, float)) and src <= time.time() else time.time()
        _exdiv_today.update(codes=set(codes) | (old or set()), at=max(at, _exdiv_today.get("at") or 0.0))


def _ensure_exdiv(today: str, wait: float) -> None:
    """當天名單未確認或超過一小時就在背景載入；最多等 wait 秒。同一時間只跑一個載入。"""
    with _exdiv_lock:
        ok = _exdiv_today.get("day") == today and _exdiv_today.get("codes") is not None
        if ok and time.time() - (_exdiv_today.get("at") or 0.0) < _EXDIV_REFRESH:
            return
        th = _exdiv_job.get("th")
        if th is None or not th.is_alive():
            th = threading.Thread(target=lambda: _exdiv_store(today, _load_exdiv_today(today)),
                                  name="exdiv-load", daemon=True)
            _exdiv_job["th"] = th
            th.start()
    th.join(max(0.0, wait))


def _nolimit_etf_ref_ok(code: str, q: Dict) -> bool:
    """無漲跌幅限制的 ETF（多為追蹤海外指數）：來源不給漲跌停價，原本無從由漲跌停反推「今天參考價＝昨收」而整檔不收
    （12/09 實測約 260 檔 ETF 因此盤中缺價）。改以官方除權除息名單確認：今天不在名單上，參考價就是昨收。
    只限 ETF（代號 00 開頭）、兩邊漲跌停價都沒給；今天的名單無法確認時照舊不收。"""
    if not (str(code).startswith("00") and q.get("no_price_limit")):
        return False
    if q.get("limit_up") or q.get("limit_down"):
        return False
    codes = _exdiv_today.get("codes") if _exdiv_today.get("day") == q.get("date") else None
    return codes is not None and code not in codes


def _prev_ok(code, q, off_prev: Dict, check: Dict) -> bool:
    """備援列的昨收必須逐檔核對成功才收（Codex 12/08 第 7 輪：核對不可被跳過）：
    來源原始昨收（prev_raw；來源自己判斷不可靠而把 prev_close 留空時也照樣核對）必須等於官方上一交易日收盤價。
    - 對不上：不收，計入 bad（大量不符會讓整個來源降級）。
    - 官方沒有這檔（底表過舊、新上市）或來源沒給昨收：無從核對，不收；計入 unverified，不算進不符比例的分母。
    - 昨收比官方低：可能是除權息日的平盤參考價（來源照規定換算），不收，但不算來源錯誤（計入 exdiv，不進分母；
      除權息旺季同一天上百檔時不會把整個來源誤降級；Claude 審查 12/08 第 8 輪）。
    - 昨收相符時，成交價、開高低也必須落在官方昨收 ±10.5% 內（台股漲跌幅上限 10%；不知道漲跌停價的來源也擋得住離譜值。
      無漲跌幅限制的新上市前幾天、少數 ETF 超過時寧可缺價；Codex 12/08 第 8 輪）。"""
    oc = off_prev.get(code)
    pv = q.get("prev_raw", q.get("prev_close"))
    if not oc or not pv:
        check["unverified"] = check.get("unverified", 0) + 1
        return False
    if abs(pv - oc) >= 0.005:
        if pv < oc:
            check["exdiv"] = check.get("exdiv", 0) + 1
            return False
        check["checked"] += 1
        check["bad"] += 1
        return False
    _nolimit = False
    if q.get("ref_mismatch"):
        if _nolimit_etf_ref_ok(code, q):
            _nolimit = True                      # 無漲跌幅 ETF、今天不在官方除權息名單：參考價＝昨收（下面仍做價格範圍檢查）
        else:
            # 昨收與官方相符，但來源的今日漲跌停推不出這個昨收（或沒給漲跌停、無從確認）：今天的參考價可能不是昨收（除權息、減資）。
            # 來源可能仍把舊價配上今天時間，價格也落在漲跌幅帶內，逐列檢查擋不住；這種日子寧可缺價
            # （計入 exdiv，不算來源錯誤，也不進不符比例的分母，免得稀釋降級門檻；Codex 12/08 第 9、10 輪）
            check["exdiv"] = check.get("exdiv", 0) + 1
            return False
    check["checked"] += 1
    lo_b, hi_b = oc * 0.895, oc * 1.105
    for k in ("price", "open", "high", "low"):
        v = _num(q.get(k))
        if v and not (lo_b <= v <= hi_b):
            check["band"] = check.get("band", 0) + 1
            return False
    if _nolimit:
        # 來源解析時因無法確認參考價而把昨收留空：確認後補回官方昨收（＝來源原始昨收），漲跌才算得出來
        p = _num(q.get("price"))
        q["prev_close"] = oc
        q["nolimit_ref_ok"] = True
        if p:
            q["change"] = round(p - oc, 2)
            q["change_pct"] = round((p / oc - 1) * 100, 2)
        check["nolimit_etf"] = check.get("nolimit_etf", 0) + 1
    return True


def _dsec(d: datetime) -> int:
    """台北時間當天的秒數。"""
    return d.hour * 3600 + d.minute * 60 + d.second


def _row_ok(q: Optional[Dict], today: str, hm: int, close_rule: bool = True, now_sec: Optional[int] = None) -> bool:
    """第一關（逐列；Codex 12/08 第 7 輪：三個備援來源一律套用）：
    日期是今天、有成交價、今天有成交量；成交時間在真正會成交的時段；開高低與成交價不超出已知的漲跌停（單邊已知也檢查）、
    最低 ≤ 成交價 ≤ 最高、最高 ≥ 最低。hm（檢查當下的台北分鐘數）13:30 以後：只收成交時間 13:30:00 以後的列
    （收盤撮合；沒有收盤成交的冷門股寧可顯示「—」，不拿盤中舊成交當收盤價）。
    成交時間不可晚於檢查當下（容許 1 分鐘時鐘差；Codex 12/08 第 8 輪：未來時間不是真的成交）。
    close_rule=False：不套收盤規則（風控現價：盤中最後成交價就是當下現價）。"""
    if not q or q.get("date") != today:
        return False
    p = _num(q.get("price"))
    if not p:
        return False
    vl, vs = _num(q.get("volume_lots")), _num(q.get("volume_shares"))
    if not ((vl or 0) > 0 or (vs or 0) > 0):
        return False
    t = str(q.get("time") or "")[:8]
    if not _trade_time_ok(t):
        return False
    if now_sec is not None:
        # 逐秒比較（Codex 12/08 第 14 輪：只比分鐘時 11:00:01 會放行 11:01:59 的未來成交），容許 10 秒時鐘差
        _ts = hms_sec(t)
        if _ts is None or _ts > now_sec + 10:
            return False
    elif hm > 0:
        _lim = hm + 1
        if t[:5] > f"{_lim // 60:02d}:{_lim % 60:02d}":
            return False                       # 成交時間在檢查當下之後
    if close_rule and hm >= 13 * 60 + 30 and t < "13:30:00":
        return False
    eps = 1e-6
    hi, lo, op = _num(q.get("high")), _num(q.get("low")), _num(q.get("open"))
    lu, ld = _num(q.get("limit_up")), _num(q.get("limit_down"))
    if hi and lo and hi + eps < lo:
        return False
    for v in (p, op, hi, lo):
        if v and ((lu and v > lu + eps) or (ld and v < ld - eps)):
            return False
    for v in (p, op):                          # 成交價、開盤價都要落在最低～最高之間（Codex 12/08 第 8 輪補開盤價）
        if v and ((hi and v > hi + eps) or (lo and v < lo - eps)):
            return False
    return True


def _hm_now() -> int:
    n = now_tpe()
    return n.hour * 60 + n.minute


def _in_close_auction(n: Optional[datetime] = None) -> bool:
    """現在是否在收盤集合競價（13:25～13:30，前後各留 30 秒）。這段時間來源的「成交價」欄位可能已換成試撮價、
    成交時間卻還停在 13:24（未經實測，寧缺勿錯）：鉅亨與 Yahoo 在這段時間抓到的列都不收（Claude 審查 12/08 第 7 輪）。
    富果用 lastTrade（真正的最後一筆成交），不受影響。"""
    n = n or now_tpe()
    sec = n.hour * 3600 + n.minute * 60 + n.second
    return 13 * 3600 + 24 * 60 + 30 <= sec < 13 * 3600 + 30 * 60 + 30


def _same_time_check(ref: Dict[str, Dict], other: Dict[str, Dict], today: str, raw: Optional[Dict[str, Dict]] = None) -> Dict:
    """第二關（交叉核對）：同一代號、同一成交時間（到秒）的成交價必須相同。回傳可比檔數、不符檔數與前幾個例子。
    量的比對（Codex＋Claude 12/08 第 8 輪）：兩邊都有累計張數時——
    - 差 1.5 倍以上：單位錯誤（例如差 10 倍），算不符；
    - 差不到 1.5 倍但不相等：同一秒內有好幾筆成交、兩邊停在不同筆，不算可比（不算對也不算錯）；
    - 相等：同一筆成交狀態，價格必須相同。
    回傳的 conf 是確定不符的代號（呼叫端逐檔剔除，不論整個來源是否降級）。
    ★ 2026-12-28 開盤誤判（正式環境 09:02 日誌：35 檔裡 6 檔「不符」，鉅亨被停用 10 分鐘，剛好 MIS 也暫停，
    重點清單 20 輪一檔都沒有）：那 6 檔都不是同一筆成交——
    - MIS 這一盤沒有成交（raw 的 z 是 "-"）時，價格取自 trade（同一秒裡的某一筆），累計張數 v 卻算到揭示時間 t，
      已含後面的成交；例 2484：trade 20 張、v 21 張，鉅亨的價是第 21 張那一筆。
    - 開盤第一分鐘同一秒內成交很多筆，張數差幾成到幾倍是正常的（例 7714：34 對 56 張）；
      累計還不到 500 張的股票整天都一樣，一筆就能差五成以上（單位錯誤至少差 10 倍，照樣擋）。
    這兩種只記在 soft，不當成確定不符；soft 比相符的還多時仍判定來源不可靠（見 _too_many_bad）。"""
    n = bad = soft = 0
    eg: List[str] = []
    conf: List[str] = []
    for c, a in ref.items():
        b = other.get(c)
        if not b or a.get("date") != today or b.get("date") != today:
            continue
        ta, tb = str(a.get("time") or "")[:8], str(b.get("time") or "")[:8]
        if not a.get("price") or not b.get("price") or len(ta) != 8 or ta != tb:
            continue
        va, vb = a.get("volume_lots"), b.get("volume_lots")
        _rw = (raw or {}).get(c)
        loose = bool(_rw) and _num(_rw.get("z")) is None         # 價格取自 trade，和累計張數不是同一個時間點
        if isinstance(va, (int, float)) and isinstance(vb, (int, float)) and va > 0 and vb > 0:
            if min(va, vb) < 20:
                if abs(va - vb) > 0.5:
                    continue                  # 小量股（1 對 2 張）差一筆就超過 1.5 倍，不能據此判單位錯誤：不可比（Claude 審查第 9 輪）
            elif max(va, vb) >= 1.5 * min(va, vb):
                if (loose and va > vb) or (max(va, vb) < 5 * min(va, vb) and (ta < "09:01" or min(va, vb) < _STALE_MIN_LOTS)):
                    soft += 1
                    continue
                n += 1
                bad += 1
                conf.append(c)
                if len(eg) < 5:
                    eg.append(f"{c} 量 {va}≠{vb}")
                continue
            if abs(va - vb) > 0.5:
                continue                      # 同一秒內不同筆：無從比較
        if loose and abs(a["price"] - b["price"]) > 1e-6:
            soft += 1
            continue
        n += 1
        if abs(a["price"] - b["price"]) > 1e-6:
            bad += 1
            conf.append(c)
            if len(eg) < 5:
                eg.append(f"{c} {a['price']}≠{b['price']}")
    return {"n": n, "bad": bad, "eg": eg, "conf": conf, "soft": soft}


def _too_many_bad(chk: Dict, min_n: int = 10) -> bool:
    """這一輪這個來源不可靠：不符超過 5%，且不符至少 2 檔（Claude 審查 12/08 第 8 輪：單一檔不符不停用整個來源，
    那一檔由呼叫端逐檔剔除）。例：19 檔 2 不符、9 檔 2 不符 → 不可靠；15 檔 1 不符、50 檔 2 不符 → 照用。
    min_n 保留參數相容（第 8 輪起不再用單檔不符判定整個來源）。"""
    n = chk.get("n", chk.get("checked", 0))
    bad = chk.get("bad", 0)
    soft = chk.get("soft", 0)                # 不能確定是同一筆的不符：少數是正常現象，比相符的還多才是來源有問題
    return (bad * 20 > n and bad >= 2) or (soft >= 5 and bad + soft > n - bad)


def _demoted(src: str) -> bool:
    return time.time() < _bk_health[src]["demoted_until"]


def _demote(src: str, why: str):
    _bk_health[src].update(demoted_until=time.time() + _DEMOTE_SEC, why=why, at=time.time())
    logger.warning(f"snapshot：備援來源 {src} 核對不過（{why}），之後 {_DEMOTE_SEC // 60} 分鐘不採用")


def _fugle_mk_ok(q: Dict, mk: Optional[str]) -> bool:
    """富果回應必須標明市場（TWSE／TPEx），且底表知道市場時兩者相同（Codex 12/08 第 8 輪：缺市場不放行）。"""
    ms = q.get("market_src")
    if not ms:
        return False
    want = _mk_norm(mk)
    return not want or ms == want


def _fugle_fill(universe, left: List[str], mk: Dict, today, deadline, off_prev) -> Tuple[Dict[str, Dict], Dict]:
    """第三層：富果（免費方案每分鐘 60 次，與指數、單檔報價、風控共用）：依成交量由大到小補少數幾檔。
    每檔都過第一關（逐列）與昨收核對；回應的市場必須等於底表的市場。回傳（採用的列, 核對統計）。"""
    chk = {"checked": 0, "bad": 0}
    hm = _hm_now()
    if (not os.getenv("FUGLE_API_KEY") or not (9 * 60 <= hm < 14 * 60) or FUGLE_SNAP_MAX <= 0
            or not left or _demoted("fugle")):
        return {}, chk
    vol = {s.get("code"): (s.get("volume_lots") or 0) for s in universe}
    left = sorted(left, key=lambda c: -(vol.get(c) or 0))
    out = {}
    for c in left[:FUGLE_SNAP_MAX]:
        if _past(deadline, 12.0):                   # 一個請求最多 3＋6 秒，再加間隔：剩不到 12 秒就不送
            break
        st: Dict = {}
        q = fetch_fugle(c, st, reserve=FUGLE_RESERVE)
        if st.get("status") == "local_limit":
            break                                    # 額度要留給單檔報價與風控
        if st.get("status") == 429:
            logger.warning("snapshot：富果回 429（超過每分鐘次數），這一輪停止用富果補")
            break
        _nq = now_tpe()
        hm = _hm_now()
        if (q and _row_ok(q, today, hm, now_sec=_dsec(_nq)) and _row_fresh(q, _nq)
                and (hm < 13 * 60 + 30 or q.get("is_close"))            # 13:30 後只收富果標示已收盤的價格
                and _fugle_mk_ok(q, mk.get(c))
                and _prev_ok(c, q, off_prev, chk)):
            q["market"] = mk.get(c)
            q["volume_lots"] = int(q["volume_lots"]) if isinstance(q.get("volume_lots"), (int, float)) else None
            q["backup_src"] = "fugle"
            out[c] = q
        if not _past(deadline, 12.0):
            time.sleep(_FUGLE_GAP)
    if chk["bad"]:
        logger.warning(f"snapshot：富果昨收與官方不符 {chk['bad']}/{chk['checked']} 檔，那幾檔不採用")
    if _too_many_bad(chk, min_n=5):
        _demote("fugle", f"昨收與官方不符 {chk['bad']}/{chk['checked']}")
        out = {}
    return out, chk


def _pick_round(cn_use: Dict[str, Dict], yq: Dict[str, Dict], cn_alt: Dict[str, Dict], chk: Dict, mk: Dict,
                today: str, deadline: float, off_prev: Dict, ypv: Dict, c_start, vol_of: Dict,
                y_have: Optional[Dict[str, Dict]] = None, y_asked=()) -> None:
    """Yahoo 比新舊（2026-12-10）：補缺價（鉅亨、第一段 Yahoo、富果）都做完後才跑，不佔補缺價的時間。
    1. 第一段 Yahoo 為抽樣核對已拿到、且過全部關卡的列（y_have）先直接比；第一段問過的代號（y_asked）不再重問（Codex 12/10 第 2 輪）。
    2. 還有時間、Yahoo 沒有冷卻或錯誤時，挑鉅亨成交時間落後鉅亨抓取開始超過 _PICK_LAG_SEC 秒的代號，
       依成交量由大到小、每 50 檔一批問 Yahoo（不掃類股、最多 _PICK_MAX 檔、時間不夠就停在已送的批次）。
    比的規則見 _pick_decide；選 Yahoo 的，鉅亨原列留在 cn_alt（Yahoo 最後被剔除時放回）。
    不剔除任何列、不參與來源降級（降級仍只看 MIS／抽樣核對）。"""
    import yahoo_quotes
    pk = {"reused": 0, "selected": 0, "asked": 0, "got": 0, "yahoo_newer": 0, "same_sec_diff": 0, "vol_back": 0}
    chk["pick"] = pk
    if c_start is None or _dsec(c_start) >= _PICK_CUTOFF:
        return

    def _apply(c, y):
        n = cn_use.get(c)
        if n is None or c in yq:
            return
        r = _pick_decide(n, y)
        if r == "yahoo":
            y["backup_src"] = "yahoo"
            yq[c] = y
            cn_alt[c] = cn_use.pop(c)
            pk["yahoo_newer"] += 1
        elif r in pk:
            pk[r] += 1

    for c, y in (y_have or {}).items():
        if c in cn_use:
            pk["reused"] += 1
            _apply(c, y)
    if _past(deadline, 60.0):
        return                                    # 至少留 60 秒收尾
    lag0 = _dsec(c_start) - _PICK_LAG_SEC
    cand = [c for c, q in cn_use.items()
            if c not in yq and c not in (y_have or {}) and c not in y_asked and (hms_sec(q.get("time")) or 0) < lag0]
    if not cand:
        return
    if time.time() < yahoo_quotes._block["until"] or (chk.get("yahoo") or {}).get("err"):
        pk["skipped"] = "Yahoo 冷卻中或這一輪第一段有錯誤"   # 非必要的請求不送，避免觸發共用冷卻、影響下一輪補缺價
        return
    cand = sorted(cand, key=lambda c: -(vol_of.get(c) or 0))[:_PICK_MAX]
    pk["selected"] = len(cand)
    # 期限：離總期限留 45 秒，且最晚到收盤集合競價開始（之後拿到的一定被丟棄，不送無用請求；Codex 12/10 第 3 輪）
    _nn = now_tpe()
    _to_auc = _PICK_CUTOFF - (_dsec(_nn) + _nn.microsecond / 1e6) - 1.0   # 含毫秒、再留 1 秒（Codex 12/10 第 4 輪）
    _end = min(deadline - 45, time.time() + _to_auc)
    if time.time() >= _end - yahoo_quotes._REQ_MAX:
        pk["skipped"] = "時間不夠送一批（離期限或收盤集合競價太近）"
        return
    _ps = now_tpe()
    # 一次呼叫、依成交量順序送：沿用 fetch_market 內的節流、連續失敗上限與期限（Codex 12/10 第 3 輪）
    got = _capped(lambda: yahoo_quotes.fetch_market({c: mk.get(c) for c in cand}, today, deadline=_end, sweep=False,
                                                    ordered=True), _end, {}, "Yahoo 比新舊")
    try:
        pk["asked"] = int(yahoo_quotes.status().get("last_sent") or 0)
    except Exception:
        pass
    pk["got"] = len(got)
    if not got or _auction_hit(_ps, now_tpe()) or _demoted("yahoo") or _demoted("cnyes"):
        return
    _ask = set(cand)
    got = {c: q for c, q in got.items()
           if c in _ask and yahoo_quotes.usable(q, today) and mk.get(c) in (None, "", q.get("market"))}
    if _stale_batch(got, _ps, today):
        return
    _n = now_tpe()
    hm = _n.hour * 60 + _n.minute
    good = {c: q for c, q in got.items()
            if _row_ok(q, today, hm, now_sec=_dsec(_n)) and _row_fresh(q, _ps) and _prev_ok(c, q, off_prev, ypv)}
    good, _ = _drop_rewind(good, today)
    for c, y in good.items():
        _apply(c, y)


def _backup_pool():
    global _bk_pool
    if _bk_pool is None:
        from concurrent.futures import ThreadPoolExecutor
        _bk_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="snap-cnyes")
    return _bk_pool


def snapshot(universe: List[Dict]) -> Dict:
    """對掃描池全部代號抓一次即時報價，回傳可存資料庫的快照（含廣度、指數、完整度）。

    2026-12-08 站主核准（要求無縫銜接、資訊正確、給會員看）：盤中（09:00–14:00）
    - 鉅亨網與 MIS 同時抓（第一備援），MIS 這一輪沒回、不是今天、或今天有量缺價的代號，同一輪就由備援補：
      鉅亨 → Yahoo 股市（鉅亨也沒有的）→ 富果（少數成交量大的）。下一輪 MIS 恢復就自動回到 MIS。
    - 審查關卡（寧缺勿錯，不用髒資料替代乾淨資料；Codex＋Claude 12/08 第 7 輪收緊）：
      1. 逐列（_row_ok，三個來源都套用）：日期是今天、有今天成交量、成交時間不在試撮時段、開高低與成交價不超出已知的漲跌停
         （單邊也檢查）、最低 ≤ 成交價 ≤ 最高。昨收必須逐檔等於官方上一交易日收盤（來源原始昨收；官方沒有就不收）。
      2. 交叉核對：鉅亨與 MIS 同一成交秒的價格與累計量都必須相同；MIS 可比不足時，抽成交稀疏的股票請 Yahoo 核對鉅亨。
      3. 來源健康：不符超過 5%（且至少 2 檔或可比 10 檔以上）→ 該來源 10 分鐘不採用，期滿核對通過自動恢復。
      4. 收盤：13:30 後（以審查當下時間判斷）只收成交時間 13:30:00 以後的列；收盤集合競價（13:25～13:30）期間抓到的
         鉅亨、Yahoo 整輪不收；富果 13:30 後只收標示已收盤的價格。
      5. 乾淨優先：quotes 只放 MIS；備援另放 quotes_cnyes／quotes_yahoo／quotes_fugle。收盤定案日 K、策略只用 MIS／官方；
         風控現價另有自己的富果備援（fresh_prices，同一套逐列檢查）。
    - 整輪硬期限 _SNAP_BUDGET 秒：MIS 批次與重試到 _MIS_BUDGET 秒就不再送、請求逾時不超過剩餘時間；指數、Yahoo、富果都受期限限制；
      上一輪的鉅亨還在跑就不再排新的。"""
    pairs = [(s["code"], s.get("market")) for s in universe if s.get("code")]
    t0 = time.time()
    deadline = t0 + _SNAP_BUDGET
    _skipped0 = _mis_paused()                        # 這一輪一開始 MIS 就在暫停中（沒送請求，不是又被拒一次）
    _now = now_tpe()
    _today0 = _now.strftime("%Y-%m-%d")
    _hm = _now.hour * 60 + _now.minute
    _win = bool(pairs) and _now.weekday() < 5 and 9 * 60 <= _hm < 14 * 60
    global _cn_fut
    cn_fut, cn_busy = None, False
    if _win:
        try:
            import cnyes_quotes
            if cnyes_quotes.enabled():
                with _cn_lock:                   # 查「還在跑」與送出在同一把鎖內：並行的兩輪不會各送一個（Codex 12/08 第 8 輪）
                    if _cn_fut is not None and not _cn_fut.done():
                        cn_busy = True           # 上一輪的鉅亨還沒結束：這一輪不再排隊（不讓工作越積越多）
                    else:
                        cn_fut = _cn_fut = _backup_pool().submit(_timed, cnyes_quotes.fetch, dict(pairs), _today0,
                                                                 t0 + _MIS_BUDGET)
        except Exception as e:
            logger.warning(f"snapshot：鉅亨備援啟動失敗 {e}")
    # 硬期限由呼叫端保證（Codex 12/08 第 8 輪）：MIS 個股、指數都在背景執行緒跑，到期就不等
    with _snap_mis_lock:                             # 個股 MIS 這段期間熱報價不送 MIS（不疊加請求、不干擾連續失敗計數）
        _snap_mis_n[0] += 1
    _mis_raw: Dict[str, Dict] = {}
    off_prev = _official_prev_closes(universe, _today0)
    mis_pairs = mis_sample(pairs, _now, off_prev) if cn_fut is not None and _cn_ready() else pairs
    try:
        quotes = fetch_mis(mis_pairs, deadline=t0 + _MIS_BUDGET, raw=_mis_raw)
    finally:
        with _snap_mis_lock:
            _snap_mis_n[0] -= 1
    n_mis = len(quotes)
    n_mis_today = sum(1 for q in quotes.values() if q.get("date") == _today0)
    _ix_end = t0 + _MIS_BUDGET + 25
    indices = _capped(lambda: fetch_indices(deadline=_ix_end), _ix_end, {}, "指數")
    cq: Dict[str, Dict] = {}
    chk_auc = False
    _cn_stale = None
    _c_s = None
    if cn_fut is not None:
        try:
            cq, _c_s, _c_e = cn_fut.result(timeout=max(1.0, deadline - 60 - time.time()))
            if cq and _auction_hit(_c_s, _c_e):
                chk_auc = True
                cq = {}                          # 實際抓取期間碰到收盤集合競價：這一輪鉅亨不收
            _cn_stale = _stale_batch(cq, _c_s, _today0) if cq else None
            if _cn_stale:
                cq = {}                          # 整批停滯：這一輪不收（不降級，下一輪再看）
        except Exception as e:
            cn_fut.cancel()                      # 還沒開始就取消；已在跑的會在自己的期限後結束，下一輪看到還在跑就不再排
            logger.warning(f"snapshot：鉅亨備援沒有在期限內完成 {type(e).__name__} {e}")
            cq = {}
    mk = dict(pairs)

    def _gap(c):
        q = quotes.get(c)
        if not q or q.get("date") != _today0:
            return True
        return not q.get("price") and q.get("vol_zero") is not True   # 今天有列但沒成交價、也沒確認零成交（Codex 第 6 輪）
    need = [c for c, _m in pairs if _gap(c)] if _win else []
    _off_cache.update(day=_today0, map=off_prev, at=time.time())     # 風控現價的富果備援也用同一份官方昨收核對
    if any(str(c).startswith("00") for c in need):
        # 只有缺 ETF 時才需要當天除權除息名單；最多等 3 秒，沒等到這輪無漲跌幅 ETF 照舊不收
        _ensure_exdiv(_today0, min(_EXDIV_WAIT, max(0.0, deadline - 60 - time.time())))
    chk: Dict[str, Dict] = {}
    if need and not off_prev:
        chk["off_prev"] = "官方上一交易日收盤底表不可用：備援無法逐檔核對昨收，這一輪不採用"
    # ---- 鉅亨（第一備援）----
    cn_use: Dict[str, Dict] = {}
    if _cn_stale:
        chk["cnyes"] = {"skipped": _cn_stale}
    elif cn_busy:
        chk["cnyes"] = {"skipped": "上一輪的鉅亨請求還沒結束"}
    elif chk_auc:
        chk["cnyes"] = {"skipped": "抓取期間在收盤集合競價（13:25～13:30），不採用"}
    elif cn_fut is not None and not cq:
        chk["cnyes"] = {"fetched": 0, "used": 0}
    if cq:
        same = _same_time_check(quotes, cq, _today0, _mis_raw)
        if same.get("conf"):
            # 2026-12-09 診斷：把不符的代號兩邊原始欄位寫進日誌（最多 8 檔），加上這一輪 MIS 時間欄位統計，供事後判斷誰的時間對不上
            try:
                _dx = []
                for _c in same["conf"][:8]:
                    _a, _b = quotes.get(_c) or {}, cq.get(_c) or {}
                    _raw = _mis_raw.get(_c)
                    _dx.append({"code": _c, "mis": {"price": _a.get("price"), "time": _a.get("time"), "vol": _a.get("volume_lots"),
                                                    "raw": _raw},
                                "cnyes": {"price": _b.get("price"), "time": _b.get("time"), "vol": _b.get("volume_lots")}})
                logger.warning(f"MIS／鉅亨不符診斷：{same['bad']}/{same['n']}；MIS 時間欄位統計 {mis_diag_summary(_mis_raw)}；明細 {_dx}")
            except Exception as _e:
                logger.warning(f"MIS／鉅亨不符診斷失敗：{type(_e).__name__}")
        pv = {"checked": 0, "bad": 0}
        for c, q in cq.items():
            _prev_ok(c, q, off_prev, pv)
        why = None
        if _too_many_bad(same):
            why = f"與 MIS 同時間成交價不符 {same['bad']}/{same['n']}、同一秒對不上 {same['soft']}（例 {'、'.join(same['eg'])}）"
        elif _too_many_bad(pv, min_n=20):
            why = f"昨收與官方不符 {pv['bad']}/{pv['checked']}"
        if why:
            _demote("cnyes", why)
        if not _demoted("cnyes"):
            _nc = now_tpe()
            hm = _hm_now()                       # 用「審查當下」的時間：跨過 13:30 的一輪照收盤規則（Codex 12/08 第 7 輪）
            # 與 MIS 確定不符的那幾檔：逐檔剔除（Codex 12/08 第 8 輪）。目前缺口只含 MIS 沒有今日價的代號，
            # 而可比對的代號 MIS 一定有價，交集實際為空；保留作為防線（缺口定義日後若放寬仍有效；Claude 審查第 9 輪）
            _conf = set(same.get("conf") or ())
            for c in need:
                q = cq.get(c)
                if (c not in _conf and _row_ok(q, _today0, hm, now_sec=_dsec(_nc)) and _row_fresh(q, _c_s)
                        and _prev_ok(c, q, off_prev, {"checked": 0, "bad": 0})):
                    cn_use[c] = q
            cn_use, _n_rw = _drop_rewind(cn_use, _today0)     # 比先前採用的成交時間還舊：不收，讓 Yahoo／富果補（2026-12-10）
            if _n_rw:
                chk.setdefault("rewind", {})["cnyes"] = _n_rw
        chk["cnyes"] = {"fetched": len(cq), "used": len(cn_use), "same_time": same, "prev": pv,
                        "verified": same.get("n", 0) >= 10,
                        "demoted": _demoted("cnyes"), "why": _bk_health["cnyes"]["why"] if _demoted("cnyes") else None}
    # ---- Yahoo（第二備援：鉅亨也沒補到的；MIS 可比檔數不足時，抽樣與鉅亨交叉核對）----
    yq: Dict[str, Dict] = {}
    _cn_alt: Dict[str, Dict] = {}                 # 被 Yahoo 較新的列取代的鉅亨列（Yahoo 最後被剔除時放回；Codex 12/10）
    _y_seen: Dict[str, Dict] = {}                 # 第一段為抽樣核對拿到、過全部關卡的 Yahoo 列（比新舊直接用，不重問）
    _y_asked: set = set()                         # 第一段已問過的抽樣代號（沒回或沒過關的，比新舊也不重問）
    vol_of = {s.get("code"): (s.get("volume_lots") or 0) for s in universe}
    need2 = [c for c in need if c not in cn_use]
    sample: List[str] = []
    if cn_use and chk.get("cnyes", {}).get("same_time", {}).get("n", 0) < 10 and not _demoted("yahoo"):
        # 抽成交稀疏的股票：最後成交時間幾分鐘不變，兩家同一成交秒才對得上（熱門股每秒都在成交，幾乎配不到；Claude 審查 12/08）
        sample = sorted(cn_use, key=lambda c: (cn_use[c].get("volume_lots") or 0))[:40]
    if (need2 or sample) and _win and not _past(deadline, 20.0) and not (_demoted("yahoo") and not sample):
        try:
            import yahoo_quotes
            ask = {c: mk.get(c) for c in list(dict.fromkeys(need2 + sample))}
            _y_end = deadline - 15
            _ys = now_tpe()
            got = _capped(lambda: yahoo_quotes.fetch_market(ask, _today0, deadline=_y_end), _y_end, {}, "Yahoo")
            _y_asked = set(sample)
            if got and _auction_hit(_ys, now_tpe()):
                got = {}                          # 抓取期間碰到收盤集合競價：這一輪 Yahoo 不收
                chk["yahoo_skipped"] = "抓取期間在收盤集合競價（13:25～13:30），不採用"
            got = {c: q for c, q in got.items() if yahoo_quotes.usable(q, _today0) and mk.get(c) in (None, "", q.get("market"))}
            _y_stale = _stale_batch(got, _ys, _today0) if got else None
            if _y_stale:
                got = {}
                chk["yahoo_skipped"] = _y_stale
            _ny = now_tpe()
            hm = _hm_now()
            ypv = {"checked": 0, "bad": 0}
            # 先過第一關與昨收核對，再拿去交叉核對或補價（應剔除的列不參與判斷；Codex 12/08 第 7 輪）
            good = {c: q for c, q in got.items()
                    if _row_ok(q, _today0, hm, now_sec=_dsec(_ny)) and _row_fresh(q, _ys) and _prev_ok(c, q, off_prev, ypv)}
            good, _n_rw = _drop_rewind(good, _today0)         # 倒退的列不參與交叉核對與補價（Codex 12/10）
            if _n_rw:
                chk.setdefault("rewind", {})["yahoo"] = _n_rw
            if _too_many_bad(ypv, min_n=20):
                _demote("yahoo", f"昨收與官方不符 {ypv['bad']}/{ypv['checked']}")
                good = {}
            if sample and good:
                cons = _same_time_check({c: cn_use[c] for c in sample}, good, _today0)
                chk["consensus"] = cons
                if _too_many_bad(cons):
                    # 兩個來源互相對不上、又沒有 MIS 可判斷誰對：這一輪兩邊都不用（寧缺勿錯）
                    logger.warning(f"snapshot：鉅亨與 Yahoo 同時間成交價不符 {cons['bad']}/{cons['n']}，這一輪備援都不採用")
                    _demote("cnyes", f"與 Yahoo 同時間成交價不符 {cons['bad']}/{cons['n']}")
                    _demote("yahoo", f"與鉅亨同時間成交價不符 {cons['bad']}/{cons['n']}")
                    cn_use, good = {}, {}
                    need2 = list(need)
                    if "cnyes" in chk:
                        chk["cnyes"].update(used=0, demoted=True, why=_bk_health["cnyes"]["why"])
                else:
                    for c in cons.get("conf") or ():
                        cn_use.pop(c, None)       # 兩家確定不符、不知道誰對：那一檔兩邊都不用（Codex 12/08 第 8 輪）
                        good.pop(c, None)
                    if cons.get("conf") and "cnyes" in chk:
                        chk["cnyes"]["used"] = len(cn_use)
                    if cons.get("n", 0) >= 10 and "cnyes" in chk:
                        chk["cnyes"]["verified"] = True
            if not _demoted("yahoo"):
                for c in need2:
                    if c in good and c not in cn_use:
                        yq[c] = good[c]
                _y_seen = {c: good[c] for c in sample if c in good and c in cn_use}
            for q in yq.values():
                q["backup_src"] = "yahoo"
            chk["yahoo"] = {"asked": len(ask), "used": len(yq), "prev": ypv, "demoted": _demoted("yahoo"),
                            "why": _bk_health["yahoo"]["why"] if _demoted("yahoo") else None}
            try:                                  # Yahoo 自己的狀態（冷卻中、類股掃描）一併寫進日誌，事後才看得出為何沒補到（12/09）
                _yst = yahoo_quotes.status()
                chk["yahoo"].update(mode=_yst.get("last_mode"), err=_yst.get("last_error"), got=len(got))
            except Exception:
                pass
        except Exception as e:
            logger.warning(f"snapshot：Yahoo 備援失敗 {e}")
    # ---- 富果（第三備援：少數成交量大的）----
    left = [c for c in need if c not in cn_use and c not in yq]
    _f_end = deadline - 2
    fq, fchk = _capped(lambda: _fugle_fill(universe, left, mk, _today0, _f_end, off_prev), _f_end,
                       ({}, {"checked": 0, "bad": 0, "timeout": True}), "富果")
    if left and os.getenv("FUGLE_API_KEY"):
        chk["fugle"] = {"left": len(left), "used": len(fq), "prev": fchk, "demoted": _demoted("fugle")}
    # ---- Yahoo 比新舊：鉅亨補到但成交時間偏舊的，有沒有較新的（2026-12-10；補缺價都做完才跑）----
    if _win and _fresh_pick_on() and cn_use and not _demoted("yahoo") and not _demoted("cnyes"):
        try:
            _pick_round(cn_use, yq, _cn_alt, chk, mk, _today0, deadline, off_prev, {"checked": 0, "bad": 0}, _c_s, vol_of,
                        y_have=_y_seen, y_asked=_y_asked)
        except Exception as e:
            logger.warning(f"snapshot：Yahoo 比新舊失敗 {type(e).__name__} {e}")
    # 合併前最後再審一次（Codex 12/08 第 8 輪）：這一輪若跨過 13:30，先前放行的盤中成交也要照收盤規則重審；
    # 期間被降級的來源整批不用
    _n_end = now_tpe()
    _hm_end = _hm_now()
    _re = lambda d, src: {} if _demoted(src) else {c: q for c, q in d.items()
                                                   if _row_ok(q, _today0, _hm_end, now_sec=_dsec(_n_end))}
    _n0 = (len(cn_use), len(yq), len(fq))
    cn_use, yq, fq = _re(cn_use, "cnyes"), _re(yq, "yahoo"), _re(fq, "fugle")
    if not _demoted("cnyes"):
        for c, q in _cn_alt.items():              # 取代它的 Yahoo 列最後被剔除：放回原本的鉅亨列（同樣重審）
            if c not in yq and c not in cn_use and c not in fq and _row_ok(q, _today0, _hm_end, now_sec=_dsec(_n_end)):
                cn_use[c] = q
    _n_rw = _commit_ticks(_today0, cn_use, yq, fq)   # 同一把鎖內最後再比一次倒退並記下
    if _n_rw:
        chk.setdefault("rewind", {})["final"] = _n_rw
    if "pick" in chk:
        chk["pick"]["yahoo_newer_final"] = sum(1 for c in _cn_alt if c in yq)
    if (len(cn_use), len(yq), len(fq)) != _n0:
        chk["final_recheck"] = {"before": list(_n0), "after": [len(cn_use), len(yq), len(fq)]}
    for k, d in (("cnyes", cn_use), ("yahoo", yq), ("fugle", fq)):
        if isinstance(chk.get(k), dict) and "used" in chk[k]:
            chk[k]["used"] = len(d)
    if cq and not _demoted("cnyes") and _mis_rot["day"] == _today0:
        # 備援有今天的成交卻沒採用、MIS 這一輪也沒有價：下一輪一定問 MIS。這次靠 MIS 拿到價的繼續留著，隔天清空
        _miss = {c for c, q in cq.items() if q.get("date") == _today0 and c not in cn_use and c not in yq and c not in fq}
        _mis_rot["must"] = {c for c in _miss if _gap(c) or c in _mis_rot["must"]}
    try:                                          # 觀察用：鉅亨說今天還沒成交的，和這一輪 MIS 對得上嗎（只進日誌）
        import cnyes_quotes
        if cn_fut is not None and cnyes_quotes.last_idle["at"] >= t0:
            _id = cnyes_quotes.last_idle["codes"]
            chk["idle"] = {"n": len(_id), "mis_zero": sum(1 for c in _id if (quotes.get(c) or {}).get("vol_zero") is True),
                           "mis_traded": sum(1 for c in _id if (quotes.get(c) or {}).get("date") == _today0
                                             and (quotes[c].get("volume_lots") or 0) > 0)}
    except Exception as e:
        logger.warning(f"snapshot：未成交觀察失敗 {type(e).__name__}")
    _slim = lambda q: [q["price"], q["prev_close"], q["volume_lots"], q["time"], q["date"],
                       q.get("limit_up"), q.get("limit_down"), q.get("open"), q.get("high"), q.get("low"),
                       q.get("trades")]          # 成交筆數：到價檢查判斷「成交稀疏」要用（12/28 獨立複查 6）
    # quotes 只放 MIS（官方）；備援另放。讀快照的程式預設只看到官方報價，
    # 只有明確選擇的盤中畫面（stock_universe.build_live_universe(include_backup=True)）才合併備援（Claude 審查 12/08）
    mis_q = quotes
    slim = {c: _slim(q) for c, q in mis_q.items()}
    slim_c = {c: _slim(q) for c, q in cn_use.items()}
    slim_y = {c: _slim(q) for c, q in yq.items()}
    slim_f = {c: _slim(q) for c, q in fq.items()}
    quotes = {**mis_q, **cn_use, **yq, **fq}      # 以下廣度、涵蓋率是畫面顯示用，含備援補的（另有各來源檔數標示）
    _etf = {s["code"] for s in universe if s.get("is_etf")}
    _req = {c for c, _m in pairs}
    breadth = compute_breadth({c: q for c, q in quotes.items() if c in _req}, skip=_etf)
    breadth["scope"] = "股票（不含 ETF）"
    breadth_mis = compute_breadth({c: q for c, q in mis_q.items() if c in _req}, skip=_etf)    # 只有官方，盤後報告用
    breadth_mis["scope"] = "股票（不含 ETF）"
    # 實際算進漲跌家數的備援股票數（今天、有價、有昨收、非 ETF、在要求清單內），畫面據此說明（Codex 12/08 第 2 輪）
    _cnt = lambda d: sum(1 for c, q in d.items() if c in _req and c not in _etf and q.get("date") == _today0
                         and q.get("price") and q.get("prev_close"))
    breadth["n_cnyes"], breadth["n_yahoo"], breadth["n_fugle"] = _cnt(cn_use), _cnt(yq), _cnt(fq)
    missing = len(pairs) - len(quotes)          # 來源根本沒回（不同於「有回但沒成交」）
    # 2026-12-03（MIS 限流事件）：股票涵蓋率＝要求的股票（不含 ETF、代號去重）中，取得「今天」且狀態明確的比例：
    # 能判定漲跌（有成交價與昨收），或確認今日未成交（無成交價且來源明確回報成交量 0，見 parse_mis_row 的 vol_zero）。
    # 無條件捨去到萬分位，不會四捨五入跨過門檻。
    _req_stk = {c for c, _m in pairs if c not in _etf}

    def _known(q):
        if not q or q.get("date") != _today0:
            return False
        if q.get("price") and q.get("prev_close"):
            return True
        return not q.get("price") and q.get("vol_zero") is True
    n_stk = len(_req_stk)
    n_req_ok = sum(1 for c in _req if c in quotes)
    n_cov = sum(1 for c in _req_stk if _known(quotes.get(c)))
    n_cov_mis = sum(1 for c in _req_stk if _known(mis_q.get(c)))
    _fl = lambda n: math.floor(n * 10000 / n_stk) / 10000 if n_stk else None
    chk["health"] = {k: {"demoted": _demoted(k), "why": v["why"] if _demoted(k) else None} for k, v in _bk_health.items()}
    _hp: List = []
    try:                                        # 熱報價的公開清單：今日成交值前 100 檔（公開市場資料）
        if hot_pool_set(quotes, {c: m for c, m in pairs if m}, _today0):
            with _hot_lock:
                _hp = [list(x) for x in _hot_pool["pairs"]]
    except Exception as _e:
        logger.warning(f"熱報價公開清單更新失敗：{type(_e).__name__}")
    return {"at": time.time(), "started_at": t0, "n_req": len(pairs), "n_ok": len(quotes), "n_missing": missing,
            "secs": round(time.time() - t0, 1), "hot_pool": {"day": _today0, "pairs": _hp}, "quotes": slim, "quotes_cnyes": slim_c, "quotes_yahoo": slim_y,
            "quotes_fugle": slim_f, "breadth": breadth, "breadth_mis": breadth_mis, "indices": indices,
            "completeness": round(len(quotes) / len(pairs), 4) if pairs else None,
            "n_stock_req": n_stk, "n_stock_today": n_cov, "n_req_ok": n_req_ok,
            # 只算 MIS（官方）的涵蓋率：收盤定案、盤後報告用這兩個欄位，不受備援影響（Codex 12/08 第 6 輪）
            "n_stock_today_mis": n_cov_mis, "coverage_mis": _fl(n_cov_mis),
            "n_mis": n_mis, "n_mis_today": n_mis_today, "n_mis_req": len(mis_pairs), "n_cnyes": len(cn_use), "n_yahoo": len(yq), "n_fugle": len(fq),
            "mis_skipped": _skipped0, "backup_check": chk,
            "coverage": _fl(n_cov)}


SNAP_FULL = 0.9          # 涵蓋率至少九成才算「完整」快照


def mis_close_done(rows, today: str, min_n: int = 10) -> bool:
    """MIS 已處理收盤撮合（Codex 12/08 第 7 輪：定案日 K 存檔前確認）：今天有成交價的列中，至少一半成交時間在 13:30:00 以後。
    MIS 一次處理全市場的收盤撮合，所以用整批判斷；列數少於 min_n 無從判斷，回 False（下一輪再試）。
    rows：{code: 完整 quote dict} 或快照的精簡列 {code: [price, prev, vol, time, date, ...]}。"""
    n = late = 0
    for q in (rows or {}).values():
        if isinstance(q, dict):
            p, t, d = q.get("price"), q.get("time"), q.get("date")
        elif isinstance(q, (list, tuple)) and len(q) > 4:
            p, t, d = q[0], q[3], q[4]
        else:
            continue
        if d != today or not p:
            continue
        n += 1
        _ts = hms_sec(t)
        if _ts is not None and _CLOSE_SEC <= _ts <= _CLOSE_SEC + 5 * 60:   # 時間格式不對的不算已定案（Codex 12/08 第 11 輪）
            late += 1
    return n >= min_n and late * 2 >= n


def snap_quality(snap: Optional[Dict], mis_only: bool = False):
    """快照的涵蓋率：新版快照（有 n_stock_req）用 coverage（今天的股票報價比例；分母為 0 時是 None＝未知）；
    舊快照沒有這些欄位就退回 completeness（回應率，僅供相容顯示）；都沒有回 None。
    mis_only：只算 MIS（官方）的涵蓋率（收盤定案、盤後報告用；含備援的 coverage 只給畫面）。"""
    if not snap:
        return None
    if mis_only and "coverage_mis" in snap:
        return snap.get("coverage_mis")
    if "n_stock_req" in snap:
        return snap.get("coverage")
    return snap.get("completeness")


def quality_check(quotes: Dict[str, List], official: List[Dict], today: Optional[str] = None) -> Dict:
    """資料品質自動核對（快照 vs 官方日行情）：
    1. 昨收核對：官方日行情日期早於今天的股票，其官方收盤價應等於 MIS 的昨收（除權息日參考價不同屬正常，單獨計數）；
    2. 價格合理性：成交價不得超出漲跌停價；
    3. 完整度：官方清單有、但快照沒有的檔數。
    回傳比率，供儀表板與告警使用。"""
    today = today or now_tpe().strftime("%Y-%m-%d")
    checked = mism = out_of_limit = missing = 0
    samples: List = []
    for s in official:
        q = quotes.get(s.get("code"))
        if not q:
            missing += 1
            continue
        price, prev, up, dn = q[0], q[1], (q[5] if len(q) > 5 else None), (q[6] if len(q) > 6 else None)
        od = s.get("quote_date") or ""
        if od and od < today and prev and s.get("close"):
            checked += 1
            if abs(prev / s["close"] - 1) > 0.002:
                mism += 1
                if len(samples) < 8:
                    samples.append([s["code"], s["close"], prev])
        if price and up and dn and (price > up + 1e-6 or price < dn - 1e-6):
            out_of_limit += 1
    return {"checked": checked, "prev_close_mismatch": mism,
            "mismatch_rate": round(mism / checked, 4) if checked else None,
            "out_of_limit": out_of_limit, "missing": missing, "mismatch_samples": samples}


def _trading_day_open(n: Optional[datetime] = None) -> bool:
    """今天是交易日（非週末、非休市日）且已過 09:00（台北）。休市判斷查不到時保守視為「不是」（不多打富果）。"""
    n = n or now_tpe()
    if n.weekday() > 4 or n.hour * 60 + n.minute < 9 * 60:
        return False
    try:
        from data_fetcher import _is_tw_market_holiday
        return not _is_tw_market_holiday(n)
    except Exception:
        return False


def _known_closed_day(n: Optional[datetime] = None) -> bool:
    """確定今天不開盤（週末或休市日表上的日子）。休市判斷查不到時回 False（不擋原本的富果備援）。"""
    n = n or now_tpe()
    if n.weekday() > 4:
        return True
    try:
        from data_fetcher import _is_tw_market_holiday
        return bool(_is_tw_market_holiday(n))
    except Exception:
        return False


def fresh_prices(pairs: Iterable[tuple]) -> Dict:
    """風控用現價：只收「資料日期是今天」的即時成交價（MIS，抓不到再用 Fugle；兩者都沒有時用最近一輪盤中快照
    已通過關卡的鉅亨／Yahoo 股市備援價，2026-12-17 站主核准）。不退回 yfinance 日線（延遲、還原價）——
    現價不新鮮就不判斷，寧可漏報也不用舊價誤報。回傳另含 sources：{code: {"src", "time"}}（用了快照備援的代號）。
    回傳 {"prices": {code: price}, "reasons": {code: 原因}}，原因為 no_trade / stale / source_missing。"""
    pairs = [(c.split(".")[0].upper(), m) for c, m in pairs]
    _now = now_tpe()
    today = _now.strftime("%Y-%m-%d")
    # 12/06（Codex 抓資料稽核 #4）：MIS 回的是昨天的成交價（日期不是今天）時，原本不問富果、直接判 stale，
    # 到價檢查拿不到價。交易日開盤後（09:00 起）也改問富果；休市日、開盤前 MIS 本來就只有前一日資料，不打富果
    _stale_fb = _trading_day_open(_now)
    # 確定休市的日子（週末、休市日）任何情況都不打富果：當天不會有成交，富果只會回前一日的價（12/06 Codex 審查）
    _closed = _known_closed_day(_now)
    got = fetch_mis(pairs)
    prices, reasons, _lag_asked = {}, {}, 0
    for code, mk in pairs:
        q = got.get(code)
        # ★ 2026-12-28（找錯，Codex 引擎審查 1）：MIS 回今天、但成交時間停住的活躍股，原本照收（11:00 收到 09:01 的價）。
        # 落後超過 10 分鐘先問富果，有較新的成交就換；都沒有、而且落後超過 30 分鐘就不比對（寧可漏報，不用舊價）
        _lag_q = dict(q, code=code) if q and q.get("price") and q.get("date") == today else None
        _old = bool(_lag_q and _stale_fb and not at_limit(_lag_q) and not _row_fresh_live(_lag_q, now_tpe()))
        _only_old = _old                 # MIS 有今天的價、只是停住：整批停住時不可每檔都問富果（每分鐘額度），其餘交給快照備援
        if _only_old:
            _lag_asked += 1
        if not _closed and ((_only_old and _lag_asked <= _RISK_LAG_ASK) or not q or not q.get("price")
                            or (_stale_fb and q.get("date") != today)):
            fq = fetch_fugle(code)
            # 2026-12-03 資料來源稽核：風控現價只收「確定是今天」的備援價；日期不明不採用（原本日期空白會被當成今天）
            # 12/08（Codex 第 7 輪）：富果價也要過與盤中快照相同的逐列檢查（今天有量、真正成交的時段、
            # 不超出高低價與漲跌停）。盤中最後成交價就是當下現價，不套收盤規則
            # 12/08（Codex 第 8 輪）：也要標明市場、昨收等於官方上一交易日收盤（盤中快照留下的同一份底表），
            # 富果被快照判定不可靠（降級中）時不用
            _off = _off_cache.get("map") if _off_cache.get("day") == today else {}
            _n2 = now_tpe()                  # 問完富果再取時間：MIS 排隊期間的新成交不被當成未來時間（Claude 審查第 10 輪）
            if (fq and not _demoted("fugle") and _row_ok(fq, today, _n2.hour * 60 + _n2.minute, close_rule=False, now_sec=_dsec(_n2))
                    and _row_fresh_live(fq, _n2)     # 活躍股停在舊成交時間的不收（Codex 12/08 第 11 輪）
                    and _fugle_mk_ok(fq, mk) and _prev_ok(code, fq, _off or {}, {"checked": 0, "bad": 0})
                    # 富果回同一筆成交＝證實它就是最後成交價（成交稀疏的股票），照用；只有比 MIS 還舊才不換（12/28 獨立複查 4）
                    and (not _old or _newer_tick(q, fq) or hms_sec(q.get("time")) == hms_sec(fq.get("time")))):
                q, _old = fq, False
        if not q:
            reasons[code] = "source_missing"
        elif not q.get("price"):
            # 只有 MIS 明確回今天 0 張才是「尚無成交」；有量缺價、量未知都是來源缺值，下面還要用快照備援補（審查 10）
            reasons[code] = "no_trade" if q.get("vol_zero") is True or q.get("volume_lots") == 0 else "source_missing"
        elif q.get("date") != today:
            reasons[code] = "stale"
        elif _old and _tick_lag(q, now_tpe()) > _RISK_LAG_SEC:
            reasons[code] = "stale"
        else:
            prices[code] = q["price"]
    # ★ 2026-12-17 站主核准：MIS、富果都拿不到今天的價時（12/17 MIS 幾乎整天沒回，安全網 10:50～12:01 等時段沒有價），
    # 改用最近一輪全市場快照裡「已通過快照全部關卡」的備援價（鉅亨 → Yahoo 股市 → 富果）。不另外發請求。
    # MIS 明確回「今天尚無成交」（no_trade）的不補；快照太舊、來源被降級、成交時間太舊的都不收。
    sources = {}
    if not _closed and _trading_day_open(_now):
        need = [c for c, _m in pairs if c not in prices and reasons.get(c) != "no_trade"]
        if need:
            try:
                bk = _snapshot_backup_prices(need, today)
            except Exception as e:
                logger.warning(f"fresh_prices 快照備援讀取失敗：{type(e).__name__}")
                bk = {}
            for c, (px, src, t) in bk.items():
                prices[c] = px
                reasons.pop(c, None)
                sources[c] = {"src": src, "time": t}
    return {"prices": prices, "reasons": reasons, "sources": sources}


_RISK_LAG_ASK = 8            # 每輪最多為幾檔「MIS 停住」的代號改問富果（部位通常只有幾檔）
_RISK_LAG_SEC = 1800         # 風控現價：活躍股的成交時間落後超過 30 分鐘、又沒有較新的來源，就不比對
_SNAP_FB_MAX_AGE = 420       # 快照開始抓取距今不超過 7 分鐘（快照每 5 分鐘一輪）
_SNAP_FB_LAG_SEC = 900       # 活躍股成交時間距今超過 15 分鐘不收（稀疏成交的不套，見 _sparse_trader）


def _snapshot_backup_prices(codes: List[str], today: str, now: Optional[datetime] = None) -> Dict[str, tuple]:
    """最近一輪盤中快照的備援列（鉅亨、Yahoo 股市、富果；快照時已通過逐列、新鮮度、昨收核對）。
    回 {code: (price, 來源, 成交時間)}。只給風控安全網在 MIS、富果都沒有今天價時使用（2026-12-17）。"""
    from stock_universe import _get_live_snapshot
    snap = _get_live_snapshot()
    if not snap or not snap.get("at"):
        return {}
    started = snap.get("started_at") or (snap["at"] - (snap.get("secs") or 0))
    if time.time() - started > _SNAP_FB_MAX_AGE:
        return {}
    n = now or now_tpe()
    nsec = n.hour * 3600 + n.minute * 60 + n.second
    out: Dict[str, tuple] = {}
    for src, key in (("cnyes", "quotes_cnyes"), ("yahoo", "quotes_yahoo"), ("fugle", "quotes_fugle")):
        if _demoted(src):
            continue
        rows = snap.get(key) or {}
        for c in codes:
            if c in out or c not in rows:
                continue
            r = rows[c]
            if not isinstance(r, (list, tuple)) or len(r) < 5:
                continue
            px, vol, t, d = r[0], r[2], r[3], r[4]
            ts = hms_sec(t)
            if d != today or not isinstance(px, (int, float)) or isinstance(px, bool) or not px > 0 or ts is None or ts > nsec:
                continue
            if (vol or 0) >= _STALE_MIN_LOTS and not _sparse_trader({"code": c}) and nsec - ts > _SNAP_FB_LAG_SEC:
                continue
            out[c] = (float(px), src, str(t)[:8])
    return out


# ── 2026-12-09 站主核准「盤中即時報價 30 秒內」：重點清單熱報價層 ──────────────────────────────
# 全市場 2300 檔每 30 秒抓 MIS 一分鐘要 90 個請求，一定被證交所擋；改成分層：全市場維持每 5 分鐘一輪快照，
# 「重點清單」每 30 秒更新，分兩份、各自抓：
#   1. 公開清單：最近一輪全市場快照「今日成交值」前 HOT_POOL_MAX 檔（公開市場資料決定，與任何人的自選股無關）。
#      會員畫面只能「讀」這一份：自選股在清單內的就有 30 秒報價，不在的維持 5 分鐘快照。
#   2. 基本清單：進行中訊號、站內與站主自選股（最多 HOT_BASE_MAX 檔，公開清單已有的不重抓）。只回給站主。
#      2026-12-27：MIS 沒回時也用鉅亨補（與公開清單同一套逐列、新鮮度、昨收核對）；12/24 實測 MIS 多數時間是 0 檔，只靠 MIS 等於沒有。
#   3. 提醒清單（2026-12-27）：已設到價提醒的代號（跨會員去重，只有代號，見 price_alerts.choose），另外存 _hot_arows，
#      只給到價判斷讀（alert_get）；任何端點、畫面（會員、站主）都讀不到。公開清單先抓完、先發布，不受它影響；公開清單這一輪
#      已抓到的不重問，所以每輪最多多 1 個 MIS 或 1 個鉅亨請求（50 檔），仍走同一個 1.7 秒節流與斷路器。
# - 隱私（Codex 12/09 交叉審查後改的設計）：會員的要求完全不影響抓什麼、怎麼抓（不登記、不記任何東西），
#   回應只取決於公開清單與這一輪的抓取結果，所以無法從回應、時間或成敗推出別人的自選股；基本清單另外抓、不回給會員。
# - 來源順序：MIS（官方）→ MIS 暫停或沒回的代號改用鉅亨（須未被快照降級，且過與快照相同的逐列、新鮮度、昨收核對）。
# - 只在連續交易時段（09:00～13:24:30）更新；收盤集合競價與收盤後交給既有快照（收盤定案規則不變）。
# - 全市場快照的 MIS 階段進行中時這一輪不送（不疊加請求）；快照的鉅亨還在抓時也不另外送鉅亨。
# - 只供盤中畫面顯示：不寫資料庫、不進收盤日 K、不進全市場清單、不進策略與風控（fresh_prices 不讀這一層）。
HOT_POOL_MAX = 100          # 公開清單：今日成交值前幾檔
HOT_BASE_MAX = 50           # 基本清單每輪最多幾檔
HOT_MAX = HOT_BASE_MAX + HOT_POOL_MAX   # 每輪最多 150 檔（MIS 每批 50 檔＝最多 3 個請求）
HOT_ALERT_MAX = 50          # 提醒清單每輪最多幾檔（MIS 一批、鉅亨一批）
_ALERT_CLOSE = (13 * 3600 + 30 * 60 + 40, 13 * 3600 + 36 * 60)   # 收盤撮合後仍抓提醒清單，讓收盤價到價約 1 分鐘內發現
HOT_MAX_AGE = 45            # 熱報價超過 45 秒（約 1.5 輪）不再使用
_HOT_MIS_SEC = 15           # 一輪 MIS 最多等幾秒
_HOT_CN_SEC = 22            # 公開清單（含鉅亨）最多等幾秒
_HOT_ROUND = 27             # 一整輪（公開＋基本清單）最多幾秒（排程每 30 秒一次，不拖到下一輪）
_hot_lock = threading.Lock()
_hot_rows: Dict[str, Dict] = {}     # 公開清單的列：code -> 報價（加 hot_at＝這一份清單開始抓的時間、hot_src＝mis／cnyes）
_hot_brows: Dict[str, Dict] = {}    # 基本清單（站主）的列，另外存：會員讀取只碰 _hot_rows，兩份互不覆寫（Codex 12/09 第 3 輪）
_hot_arows: Dict[str, Dict] = {}    # 提醒清單的列：只給到價判斷用，畫面一律不讀
_hot_bset: set = set()              # 最近一輪的基本清單代號（站主讀取只回目前仍在清單內的）
_hot_pool: Dict = {"pairs": [], "at": None, "day": None}   # 公開清單（快照算好放這裡）
_hot_stats: Dict = {"rounds": 0, "last_at": None, "last_pool": 0, "last_base": 0, "last_pub_ok": 0, "last_base_ok": 0,
                    "last_cnyes": 0, "last_secs": None, "last_skip": None, "skips_snapshot": 0}
_CODE_RE = re.compile(r"[0-9A-Z]{4,6}")
_snap_mis_lock = threading.Lock()
_snap_mis_n = [0]                   # 全市場快照 MIS 階段進行中的輪數


def _snap_mis_busy() -> bool:
    with _snap_mis_lock:
        return _snap_mis_n[0] > 0


def hot_window(n: Optional[datetime] = None) -> bool:
    """連續交易時段（交易日 09:00:00～13:24:30，台北）。收盤集合競價前就停，收盤價交給快照的收盤規則。"""
    n = n or now_tpe()
    sec = n.hour * 3600 + n.minute * 60 + n.second
    if not (9 * 3600 <= sec < 13 * 3600 + 24 * 60 + 30):
        return False
    return _trading_day_open(n)


def _hot_code(code) -> Optional[str]:
    c = str(code or "").split(".")[0].upper()
    return c if _CODE_RE.fullmatch(c) else None


def hot_pool_set(quotes: Dict[str, Dict], markets: Dict[str, str], day: Optional[str] = None) -> int:
    """依今日成交值（現價×成交張數）排出公開清單（前 HOT_POOL_MAX 檔）。只用公開的市場資料；
    day 指定時只收該日的列（快照用今天；開盤前用上一交易日最後一輪快照）。回傳檔數。"""
    rows = []
    for code, q in (quotes or {}).items():
        c = _hot_code(code)
        mk = markets.get(c) if c else None
        if not c or not mk or not q or (day and q.get("date") != day):
            continue
        px, vol = _num(q.get("price")), _num(q.get("volume_lots"))
        if px and vol:
            rows.append((px * vol, c, _mk_norm(mk)))
    rows.sort(key=lambda x: (-x[0], x[1]))
    pairs = [(c, mk) for _v, c, mk in rows[:HOT_POOL_MAX] if mk]
    if pairs:
        with _hot_lock:
            _hot_pool.update(pairs=pairs, at=time.time(), day=day)
    return len(pairs)


def hot_pool_load(pairs: Iterable, day: Optional[str]) -> int:
    """重啟後用資料庫裡最近一輪快照存下的公開清單初始化（只在清單還是空的時候，不蓋掉剛算好的）。"""
    ps = []
    for x in pairs or []:
        try:
            c, mk = _hot_code(x[0]), _mk_norm(x[1]) if x[1] else None
        except Exception:
            continue
        if c and mk and (c, mk) not in ps:
            ps.append((c, mk))
    ps = ps[:HOT_POOL_MAX]
    with _hot_lock:
        if _hot_pool["pairs"] or not ps:
            return 0
        _hot_pool.update(pairs=ps, at=time.time(), day=day)
    return len(ps)


def hot_pool_codes() -> set:
    with _hot_lock:
        return {c for c, _m in _hot_pool["pairs"]}


def _cn_hot(miss: Dict, today: str, dl: float) -> Dict:
    """熱報價用的鉅亨抓取：不寫 cnyes_quotes 的統計（站主看到的鉅亨狀態仍是全市場快照那一輪）。"""
    import cnyes_quotes
    return cnyes_quotes.fetch(miss, today, dl, record_stats=False)


def _tick_lag(q: Dict, n: datetime) -> float:
    """成交時間落後 n 幾秒；時間不明回 0（不據此換來源）。"""
    t = hms_sec(q.get("time"))
    return 0.0 if t is None else float(_dsec(n) - t)


def _newer_tick(a: Dict, b: Dict) -> bool:
    """b 的成交時間確實比 a 新，而且累計張數沒有比較少（容許截整張差 1 張）：較新的時間配較少的量，不可信。"""
    ta, tb = hms_sec(a.get("time")), hms_sec(b.get("time"))
    if ta is None or tb is None or tb <= ta:
        return False
    va, vb = a.get("volume_lots"), b.get("volume_lots")
    return not (isinstance(va, (int, float)) and isinstance(vb, (int, float)) and vb + 1 < va)


def _hot_put(rows: Dict[str, Dict], code: str, x: Dict, src: str, **at) -> None:
    """（持有 _hot_lock）寫入這一輪的熱報價。12/28（找錯，審查 3）：來源在 MIS 與鉅亨之間切換時，這一輪拿到的可能比上一輪舊；
    已有同一天較新的成交就留著它（只更新時間戳記），不讓價格倒退。被判定不可靠的鉅亨列不留。"""
    old = rows.get(code)
    if old and old.get("date") == x.get("date") and not (old.get("hot_src") == "cnyes" and _demoted("cnyes")):
        if old.get("hot_src") == src:
            keep = _newer_tick(x, old)
        else:                                    # 不同來源：MIS 的價可能取自較早一筆、張數卻算到揭示時間，張數不能拿來比，只看成交時間
            ta, tb = hms_sec(x.get("time")), hms_sec(old.get("time"))
            keep = ta is not None and tb is not None and tb > ta
        if keep:
            # hot_at 照樣更新（這一輪確認過、可以繼續用），另記原本抓到的時間：判斷「設定之後才碰到」要用原本的（12/28 獨立複查 3）
            rows[code] = dict(old, **{**at, "seen_at": old.get("seen_at") or old.get("hot_at"), "hot_got": old.get("hot_got")})
            return
    rows[code] = dict(x, **{**at, "hot_src": src})


def _hot_part(pairs: List[tuple], st0: datetime, t0: float, today: str, cn_dl: float,
              mis_dl: Optional[float] = None, use_mis: bool = True, locked_ok: bool = False) -> Tuple[Dict[str, tuple], Dict]:
    """抓一份清單（MIS → 鉅亨補位）：回 ({code: (列, 來源)}, 統計)。各份清單分開呼叫，彼此的代號不互相影響批次與判斷。
    locked_ok：鎖在漲跌停的股票常常很久沒有新成交，最後一筆仍是現在的價（只有到價判斷放寬新鮮度）。"""
    got: Dict[str, tuple] = {}
    info: Dict = {"cnyes": 0, "cnyes_skip": None}
    q: Dict[str, Dict] = {}

    def fresh(x, st):
        return _row_fresh(x, st) or (locked_ok and at_limit(x))
    if use_mis and not _mis_paused():
        q = fetch_mis(pairs, deadline=mis_dl or (t0 + _HOT_MIS_SEC))
    n1 = now_tpe()
    for c, x in q.items():
        # 與快照相同的逐列檢查（今天、有量、真正成交的時段、不超出漲跌停與高低價、成交時間不晚於現在）與單檔新鮮度
        if (x.get("date") == today and x.get("price") and _row_ok(x, today, n1.hour * 60 + n1.minute, now_sec=_dsec(n1))
                and fresh(x, st0)):
            got[c] = (x, "mis")
    # MIS 明確回報今天成交量 0 的代號不再問鉅亨（與快照補位同一規則）；MIS 沒回、回的不是今天、或沒通過檢查的才問
    miss = {c: mk for c, mk in pairs
            if c not in got and not ((q.get(c) or {}).get("date") == today and (q.get(c) or {}).get("vol_zero") is True)}
    # ★ 2026-12-28（正式環境 09:43 日誌：MIS 短暫恢復那一輪，成交值前 100 檔的成交時間落後中位數 103 秒，
    # 前後幾輪用鉅亨是 13～32 秒）：MIS 列的成交時間落後太久時，同一個請求順便問鉅亨，較新才換。
    old = {c: mk for c, mk in pairs if c in got and _tick_lag(got[c][0], n1) > _PICK_LAG_SEC}
    if old and not _demoted("cnyes"):
        miss.update(old)
    if not miss:
        return got, info
    _off = _off_cache.get("map") if _off_cache.get("day") == today else {}
    with _cn_lock:
        cn_run = _cn_fut is not None and not _cn_fut.done()
    if _demoted("cnyes"):
        info["cnyes_skip"] = "鉅亨被快照判定不可靠（降級中）"
    elif not _off:
        info["cnyes_skip"] = "官方上一交易日收盤底表不可用，無法逐檔核對昨收"
    elif cn_run:
        info["cnyes_skip"] = "全市場快照的鉅亨正在抓，這一輪不另外送"
    else:
        try:
            import cnyes_quotes
            if cnyes_quotes.enabled():
                s1 = now_tpe()
                cq = _capped(lambda: _cn_hot(miss, today, cn_dl - 1), cn_dl, {}, "鉅亨熱報價")
                e1 = now_tpe()
                if cq and _auction_hit(s1, e1):
                    info["cnyes_skip"] = "抓取期間碰到收盤集合競價"
                elif cq and _stale_batch(cq, s1, today):
                    info["cnyes_skip"] = _stale_batch(cq, s1, today)
                elif cq and _demoted("cnyes"):
                    info["cnyes_skip"] = "等待鉅亨期間被快照判定不可靠"
                elif cq:
                    for c, mk in miss.items():
                        x = cq.get(c)
                        if (x and _row_ok(x, today, e1.hour * 60 + e1.minute, now_sec=_dsec(e1)) and fresh(x, s1)
                                and mk in (None, "", x.get("market")) and _prev_ok(c, x, _off, {"checked": 0, "bad": 0})):
                            if c in got:
                                if not _newer_tick(got[c][0], x):
                                    continue
                                info["newer"] = info.get("newer", 0) + 1
                            got[c] = (x, "cnyes")
                            info["cnyes"] += 1
        except Exception as e:
            info["cnyes_skip"] = f"鉅亨失敗 {type(e).__name__}"
    return got, info


def at_limit(q: Dict) -> bool:
    """成交價就是今天的漲停或跌停價。"""
    p = _num(q.get("price"))
    return bool(p and any(v and abs(p - v) < 1e-6 for v in (_num(q.get("limit_up")), _num(q.get("limit_down")))))


def exdiv_codes(today: str) -> set:
    """官方名單確認今天除權息的代號（名單還沒載入就是空集合）。"""
    return set((_exdiv_today.get("codes") if _exdiv_today.get("day") == today else None) or ())


def _alert_round(alerts, have: Iterable[str], today: str, end: float, use_mis: bool) -> Dict:
    """提醒清單這一輪。have＝已經有這一輪報價的代號（不重問）；alerts(have) 回 [(代號, 市場)]。回傳統計只有檔數，不含代號。"""
    out = {"alert": 0, "alert_ok": 0}
    try:
        pairs = [(_hot_code(c), _mk_norm(m) if m else None) for c, m in alerts(set(have)) or []]
    except Exception as e:
        logger.warning(f"熱報價：讀提醒清單失敗 {type(e).__name__}")
        return out
    pairs = [x for x in pairs if x[0] and x[1]][:HOT_ALERT_MAX]
    out["alert"] = len(pairs)
    st, t = now_tpe(), time.time()
    got: Dict[str, tuple] = {}
    if pairs and end - t >= 3:
        got, _i = _hot_part(pairs, st, t, today, min(t + _HOT_CN_SEC, end), mis_dl=min(t + _HOT_MIS_SEC, end),
                            use_mis=use_mis, locked_ok=True)
    now = time.time()
    with _hot_lock:
        for c, (x, s) in got.items():
            _hot_put(_hot_arows, c, x, s, hot_at=t, hot_got=now)
        _hot_prune(_hot_arows, t, today)
    out["alert_ok"] = len(got)
    return out


def alert_get(codes: Iterable[str], max_age: float = HOT_MAX_AGE) -> Dict[str, List[Dict]]:
    """到價判斷專用（端點與畫面不可用）：三份熱報價裡這幾檔最近抓到的列；同一檔可能有好幾份，由呼叫端比新舊。"""
    now, today = time.time(), now_tpe().strftime("%Y-%m-%d")
    cn_bad = _demoted("cnyes")
    out: Dict[str, List[Dict]] = {}
    with _hot_lock:
        for c in codes:
            rows = [dict(r) for r in (d.get(c) for d in (_hot_rows, _hot_arows, _hot_brows)) if r
                    and r.get("date") == today
                    # 13:30 以後的收盤成交不會再變：這幾分鐘不重抓，也不因超過 45 秒就不給判斷（審查 9）
                    and (now - (r.get("hot_at") or 0) <= max_age or (hms_sec(r.get("time")) or 0) >= _CLOSE_SEC)
                    and not (cn_bad and r.get("hot_src") == "cnyes")]
            if rows:
                out[c] = rows
    return out


def in_auction_rounds(n: Optional[datetime] = None) -> bool:
    """收盤集合競價前後、快照幾乎沒有新成交的那幾分鐘（13:24:30～13:36，含 13:35 那一輪完成前）。"""
    return 13 * 3600 + 24 * 60 + 30 <= _dsec(n or now_tpe()) < 13 * 3600 + 36 * 60


def snap_max_age() -> int:
    """盤中快照多舊還算「盤中資料」：平常 10 分鐘；集合競價期間沿用 13:20 那一輪，放寬到 16 分鐘（12/28 引擎決定 4）。"""
    return 960 if in_auction_rounds() else 600


def alert_close_window(n: Optional[datetime] = None) -> bool:
    """收盤撮合剛結束的幾分鐘：只抓提醒清單。"""
    n = n or now_tpe()
    return _ALERT_CLOSE[0] <= _dsec(n) < _ALERT_CLOSE[1] and _trading_day_open(n)


def _lag_stats(rows: Dict[str, tuple]) -> Dict:
    """這一輪取到的列，成交時間落後現在幾秒：中位數與九成（供站主日誌累積實測）。"""
    n = _dsec(now_tpe())
    v = sorted(max(0, n - t) for t in (hms_sec(x.get("time")) for x, _s in rows.values()) if t is not None)
    return {"lag50": v[len(v) // 2], "lag90": v[min(len(v) - 1, int(len(v) * 0.9))]} if v else {}


def hot_refresh(base, alerts=None, on_alerts=None) -> Dict:
    """更新重點清單的熱報價（排程每 30 秒呼叫）。先抓公開清單、再抓提醒清單、最後抓基本清單（公開清單已有的不重抓）。
    alerts：回傳提醒清單的函式；on_alerts：提醒清單更新後立刻呼叫（到價檢查不等基本清單）。回傳統計（供站主日誌）。
    全市場快照正在用 MIS 時公開與基本清單這一輪不抓；提醒清單改只用備援，到價檢查不中斷（快照的 MIS 階段最長約 150 秒）。"""
    st0 = now_tpe()
    today = st0.strftime("%Y-%m-%d")

    def alert_part(have, use_mis, end):
        if alerts is None:
            return {}
        r = _alert_round(alerts, have, today, end, use_mis)
        if on_alerts:
            on_alerts()
        return r
    if not hot_window(st0):
        _hot_stats["last_skip"] = "window"
        r = {}
        if alert_close_window(st0):
            with _hot_lock:                                  # 已取到收盤成交的不再問
                done = [c for c, x in _hot_arows.items()
                        if x.get("date") == today and (hms_sec(x.get("time")) or 0) >= 13 * 3600 + 30 * 60]
            r = alert_part(done, not _snap_mis_busy(), time.time() + _HOT_ROUND)
        return {"skipped": "不在連續交易時段", **r}
    if _snap_mis_busy():
        _hot_stats["last_skip"] = "snapshot"
        _hot_stats["skips_snapshot"] = _hot_stats.get("skips_snapshot", 0) + 1
        return {"skipped": "全市場快照的 MIS 階段進行中", **alert_part((), False, time.time() + _HOT_ROUND)}
    t0 = time.time()
    with _hot_lock:
        pool = list(_hot_pool["pairs"])
    pset = {c for c, _m in pool}
    none = ({}, {"cnyes": 0, "cnyes_skip": None})
    # 2026-12-29 MIS 省量：公開與基本清單每分鐘問一次 MIS（每分鐘的前半輪），另一輪直接用鉅亨；鉅亨不可用時照舊每輪都問。
    # 提醒清單（到價判斷）不省，仍每 30 秒問一次。
    # 快照的鉅亨還在抓時，熱報價不會另外送鉅亨：那一輪也照舊問 MIS，不讓整輪沒有來源。
    with _cn_lock:
        cn_busy = _cn_fut is not None and not _cn_fut.done()
    ask_mis = st0.second < 30 or cn_busy or not mis_sample_batches() or not _cn_ready()
    # 公開清單先抓、抓完立刻發布（不等基本清單）：會員看到的列與發布時間只取決於公開清單這一段（Codex 12/09 第 3 輪）
    g_pub, i_pub = _hot_part(pool, st0, t0, today, t0 + _HOT_CN_SEC, use_mis=ask_mis) if pool else none
    got_at = time.time()
    with _hot_lock:
        for c, (x, src) in g_pub.items():
            _hot_put(_hot_rows, c, x, src, hot_at=t0, hot_got=got_at)
        _hot_prune(_hot_rows, t0, today)
    # 公開清單這一輪 MIS 有回（或沒有公開清單可參考）時，後面兩份才用 MIS；否則直接用鉅亨，不再各等一次逾時
    mis_ok = not pool or (any(s == "mis" for _x, s in g_pub.values()) if ask_mis else not _mis_paused())
    al = dict(alert_part(g_pub, mis_ok, t0 + _HOT_ROUND), **_lag_stats(g_pub))
    # 基本清單（站主）在公開清單發布之後才讀、才抓（Codex 第 4 輪），
    # 而且整輪不超過 _HOT_ROUND 秒，時間不夠就這一輪不抓，不拖到下一輪的公開清單
    # Codex 第 5 輪：讀基本清單（資料庫、全市場清單）本身也算進整輪時間；剩不到 4 秒就這一輪不讀不抓，沿用上一輪
    if callable(base) and (t0 + _HOT_ROUND) - time.time() < 4:
        base = None
    else:
        try:
            base = base() if callable(base) else base
        except Exception as e:
            logger.warning(f"熱報價：讀基本清單失敗 {type(e).__name__}")
            base = []
    if base is None:
        with _hot_lock:
            _hot_prune(_hot_brows, t0, today)
        secs = round(time.time() - t0, 1)
        _hot_stats.update(rounds=_hot_stats["rounds"] + 1, last_at=t0, last_pool=len(pool), last_base=0,
                          last_pub_ok=len(g_pub), last_base_ok=0, last_cnyes=i_pub["cnyes"], last_secs=secs, last_skip=None)
        return {"pool": len(pool), "pub_ok": len(g_pub), "base": 0, "base_ok": 0, "cnyes": i_pub["cnyes"],
                "cnyes_skip": i_pub["cnyes_skip"], "mis_paused": _mis_paused(), "base_skipped": True, "secs": secs, **al}
    bset: set = set()
    bpairs: List[tuple] = []
    for code, mk in base or []:
        c = _hot_code(code)
        m = _mk_norm(mk) if mk else None
        if c and c not in bset and len(bset) < HOT_BASE_MAX:
            bset.add(c)
            if m and c not in pset:                     # 市場別不明的不問（MIS 要兩邊都問、請求加倍）
                bpairs.append((c, m))
    if not pool and not bpairs:
        _hot_stats["last_skip"] = "empty"
        return {"skipped": "沒有要更新的代號", **al}
    t1 = time.time()
    st1 = now_tpe()
    end = t0 + _HOT_ROUND
    g_base, i_base = none
    if bpairs and hot_window(st1) and end - t1 >= 4:
        g_base, i_base = _hot_part(bpairs, st1, t1, today, end, mis_dl=min(t1 + _HOT_MIS_SEC, end), use_mis=mis_ok and ask_mis)
    elif bpairs:
        i_base = {"cnyes": 0, "cnyes_skip": None, "base_skipped": True}
    with _hot_lock:
        for c, (x, src) in g_base.items():
            _hot_put(_hot_brows, c, x, src, hot_at=t1)
        _hot_bset.clear()
        _hot_bset.update(bset)
        _hot_prune(_hot_brows, t0, today)
    secs = round(time.time() - t0, 1)
    out = {"pool": len(pool), "pub_ok": len(g_pub), "base": len(bpairs), "base_ok": len(g_base),
           "cnyes": i_pub["cnyes"] + i_base["cnyes"], "newer": i_pub.get("newer", 0) + i_base.get("newer", 0), "cnyes_skip": i_pub["cnyes_skip"] or i_base["cnyes_skip"],
           "mis_paused": _mis_paused(), "base_skipped": bool(i_base.get("base_skipped")), "secs": secs, **al}
    _hot_stats.update(rounds=_hot_stats["rounds"] + 1, last_at=t0, last_pool=len(pool), last_base=len(bpairs),
                      last_pub_ok=len(g_pub), last_base_ok=len(g_base), last_cnyes=out["cnyes"], last_secs=secs, last_skip=None)
    return out


def _hot_prune(rows: Dict[str, Dict], t0: float, today: str) -> None:
    for c in [k for k, v in rows.items() if t0 - (v.get("hot_at") or 0) > 600 or (v.get("date") or "") != today]:
        rows.pop(c, None)


def hot_get(codes: Optional[Iterable[str]] = None, max_age: float = HOT_MAX_AGE,
            include_backup: bool = True) -> Dict[str, Dict]:
    """取熱報價（內部用，兩份清單都讀；畫面的回應一律走 hot_request）：只回今天、這一輪開始不到 max_age 秒的；
    include_backup=False 只回 MIS。收盤集合競價（13:24:30～13:30）期間沒有連續成交，最後一筆成交就是競價前那筆：
    仍回競價前最後幾輪的值（一輪開始不早於 13:24:30 前 max_age 秒）；13:30 起一律不回，收盤價交給快照的收盤規則。"""
    codes = None if codes is None else tuple(codes)       # 一次性迭代器只能讀一次（兩份清單各讀一遍）
    with _hot_lock:
        pub = _hot_pick(codes, pub=True, base=False)
        bas = _hot_pick(codes, pub=False, base=True)
    out = _hot_filter(pub, max_age, include_backup)
    for c, r in _hot_filter(bas, max_age, include_backup).items():
        if c not in out or (r.get("hot_at") or 0) > (out[c].get("hot_at") or 0):
            out[c] = r
    return out


def _hot_filter(rows: Dict[str, Dict], max_age: float = HOT_MAX_AGE, include_backup: bool = True) -> Dict[str, Dict]:
    now = time.time()
    n = now_tpe()
    sec = n.hour * 3600 + n.minute * 60 + n.second
    _auc0 = 13 * 3600 + 24 * 60 + 30
    if hot_window(n):
        floor = now - max_age
    elif _auc0 <= sec < 13 * 3600 + 30 * 60 and _trading_day_open(n):
        floor = now - (sec - _auc0) - max_age            # 競價開始前 max_age 秒以內開始的那幾輪
    else:
        return {}
    today = n.strftime("%Y-%m-%d")
    cn_bad = _demoted("cnyes")          # 快照之後判定鉅亨不可靠：已存的鉅亨列立即不再回（Codex 12/09）
    return {c: dict(r) for c, r in rows.items()
            if r.get("date") == today and (r.get("hot_at") or 0) >= floor
            and (include_backup or r.get("hot_src") == "mis") and not (cn_bad and r.get("hot_src") == "cnyes")}


def _hot_pick(codes: Optional[Iterable[str]], pub: bool, base: bool) -> Dict[str, Dict]:
    """（呼叫端持有 _hot_lock）從公開／基本兩份列取出，同一檔兩份都有時取較新的一輪。"""
    out: Dict[str, Dict] = {}
    for on, store in ((pub, _hot_rows), (base, _hot_brows)):
        if not on:
            continue
        for c in (list(store) if codes is None else codes):
            r = store.get(c)
            if r and (c not in out or (r.get("hot_at") or 0) > (out[c].get("hot_at") or 0)):
                out[c] = r
    return out


def hot_request(codes: Iterable[str], owner: bool = False, max_age: float = HOT_MAX_AGE) -> Dict[str, Dict]:
    """畫面（/api/quotes/live）讀熱報價：會員只拿「目前公開清單內」代號的公開列；站主另外拿目前基本清單內代號的基本列。
    只讀不寫：要求的代號不登記、不影響下一輪抓什麼，所以回應與別人的要求無關；會員的回應完全不碰基本清單的列。"""
    cs = []
    for code in codes:
        c = _hot_code(code)
        if c and c not in cs:
            cs.append(c)
    with _hot_lock:
        pset = {c for c, _m in _hot_pool["pairs"]}
        pub = _hot_pick([c for c in cs if c in pset], pub=True, base=False)
        bas = _hot_pick([c for c in cs if c in _hot_bset], pub=False, base=True) if owner else {}
    out = _hot_filter(pub, max_age)
    for c, r in _hot_filter(bas, max_age).items():           # 各自先過濾有效列，再取較新的（Codex 第 4 輪）
        if c not in out or (r.get("hot_at") or 0) > (out[c].get("hot_at") or 0):
            out[c] = r
    return out


def hot_status() -> Dict:
    with _hot_lock:
        pool_n, pool_at, pool_day, nr = len(_hot_pool["pairs"]), _hot_pool["at"], _hot_pool["day"], len(_hot_rows)
    return dict(_hot_stats, pool_n=pool_n, pool_at=pool_at, pool_day=pool_day, n_rows=nr, snapshot_busy=_snap_mis_busy())


def status() -> Dict:
    return dict(_stats)


def probe(code: str, market: Optional[str] = None) -> Dict:
    """診斷用：原樣回傳 MIS 對單一代號的回應（含 HTTP 狀態、rtcode、原始欄位），看是哪一步出問題。"""
    try:
        _ses = _get_session()
        _mis_fresh_conn(_ses)
        r = _ses.get(MIS_URL, params={"ex_ch": "|".join(_ex_ch(code, market)), "json": "1", "delay": "0",
                                                "_": int(time.time() * 1000)}, timeout=(4, 10))
        out = {"http": r.status_code, "len": len(r.text)}
        try:
            j = r.json()
            out["rtcode"] = j.get("rtcode")
            out["rtmessage"] = j.get("rtmessage")
            out["rows"] = (j.get("msgArray") or [])[:2]
        except Exception as e:
            out["body_head"] = r.text[:300]
            out["json_error"] = str(e)
        return out
    except Exception as e:
        return {"error": str(e)}


# 2026-11-14：自 fubon_broker.py 搬入（該檔其餘行情函式無人呼叫，已刪除）。給 /api/diagnostics 用。
def fugle_key_diagnostic() -> Dict:
    """
    ★ 新增：2026-08-30——專門給 /api/diagnostics 用的富果金鑰檢測。
    跟 fetch_fugle_market_overview() 分開寫的原因：那個函式測的是 TAIEX/TPEx 這兩個
    指數代碼，如果富果的 API 剛好不接受這兩個代碼當作 symbol(而不是金鑰本身有問題)，
    會誤導使用者以為金鑰壞掉。這裡改用「2330」(台積電，最沒有爭議的真實個股代碼)
    單獨測一次，把金鑰本身有沒有效跟「指數代碼對不對」這兩件事分開檢查，並且把
    實際的 HTTP 狀態碼、回應內容都回傳出來，不再是黑盒子。
    """
    key = os.getenv("FUGLE_API_KEY", "")
    if not key:
        return {"ok": False, "detail": "未設定 FUGLE_API_KEY"}
    try:
        r = requests.get(
            f"{FUGLE_BASE}/stock/intraday/quote/2330",
            headers={"Accept": "application/json", "X-API-KEY": key},
            timeout=8,
        )
        if r.status_code == 200:
            d = r.json()
            price = d.get("closePrice") or d.get("lastPrice")
            if price:
                return {"ok": True, "detail": f"金鑰有效，測試查詢 2330 拿到價格 {price}"}
            return {"ok": False, "detail": f"HTTP 200 但回應內容不含價格欄位，可能是 API 回應格式跟預期不同：{r.text[:200]}"}
        if r.status_code == 401:
            return {"ok": False, "detail": "HTTP 401 未授權——金鑰本身無效（打錯、過期，或還沒審核通過）"}
        if r.status_code == 403:
            return {"ok": False, "detail": "HTTP 403 禁止存取——金鑰有效但沒有這個資源的權限，或額度已用完"}
        if r.status_code == 429:
            return {"ok": False, "detail": "HTTP 429 請求過於頻繁——額度限制，稍後再試"}
        return {"ok": False, "detail": f"HTTP {r.status_code}：{r.text[:200]}"}
    except Exception as e:
        return {"ok": False, "detail": f"連線本身失敗：{e}"}
