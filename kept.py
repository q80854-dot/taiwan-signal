"""站主的研究統計：把上一次算好的結果存進資料庫（2027-01-02 站主要求：系統效能與穩定度）。

問題：策略學習頁的統計每次重啟後都要現場重算，算好之前只能回「資料準備中」（503）。統計一天只變一次
（收盤結算後），所以把算好的那一份存下來：重啟後先給上一份、標明是什麼時候算的，背景重算完再換掉。

規則：只存站主專用、與個別會員無關的彙總統計；內容一字不改，另帶 computed_at；算法程式改過（ver 不同）或
超過 MAX_AGE 就不用。讀寫失敗都不影響原本的流程。掃描、訊號、評分、風控都不讀這裡。
"""
import base64
import gzip
import hashlib
import json
import logging
import os
import time
from datetime import datetime, timedelta, timezone

logger = logging.getLogger(__name__)
MAX_AGE = 7 * 86400
WRITE_EVERY = 600                       # 同一份 10 分鐘內不重寫
MAX_BYTES = 2_000_000
_FILES = ("learning.py", "winrate_diag.py", "quant_stats.py", "shadow.py", "costs.py")
_wrote: dict = {}
_settled: dict = {}                     # 收盤結算後算好的那一份：{key: (開始計算的時間, 內容)}
_ver: list = []


def version() -> str:
    """算法檔案的指紋：改過程式就不沿用舊程式算的結果（欄位與口徑可能不同）。"""
    if not _ver:
        h, here = hashlib.sha256(), os.path.dirname(os.path.abspath(__file__))
        for f in _FILES:
            with open(os.path.join(here, f), "rb") as fh:
                h.update(fh.read())
        _ver.append(h.hexdigest()[:16])
    return _ver[0]


def put(key: str, v: dict, began: float, force: bool = False) -> bool:
    """began＝開始計算的時間：比資料庫裡那一份更早開始算的不寫（結算前就開始算的網頁工作，不會蓋掉結算後的）。"""
    if not force and time.time() - _wrote.get(key, 0.0) < WRITE_EVERY:
        return False
    try:
        raw = json.dumps(v, ensure_ascii=False).encode("utf-8")
        if len(raw) > MAX_BYTES:
            return False
        from state_store import store
        ok = bool(store.set_meta_if_newer("kept:" + key, {"at": time.time(), "ver": version(), "z": base64.b64encode(gzip.compress(raw, 6)).decode()}, began))
    except Exception as e:
        logger.warning(f"kept put {key}: {type(e).__name__}")
        return False
    if ok:
        _wrote[key] = time.time()
    return ok


def stamp(v: dict) -> dict:
    return dict(v, computed_at=datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M:%S"))


def settled(key: str):
    """本次程序內，收盤結算後算好的那一份（開始計算的時間, 內容）；沒有回 None。"""
    return _settled.get(key)


def refresh(hold=lambda: False) -> int:
    """收盤結算後把四份統計各算一次存好（排程呼叫）：站主打開就是當天結算後的數字。記憶體吃緊（hold）就停。回傳存了幾份。"""
    import learning
    import winrate_diag
    n = 0
    for key, fn in (("learning_winrate", winrate_diag.build), ("learning_report", learning.build_report),
                    ("learning_calibration", learning.score_calibration), ("learning_factor_ic", learning.factor_ic_report)):
        if hold():
            break
        try:
            began = time.time()
            v = fn()
            if isinstance(v, dict) and v.get("ok", True) and not v.get("error"):
                v = stamp(v)
                _settled[key] = (began, v)        # 網頁記憶體裡的舊份由 app._kept_report 換成這一份
                n += put(key, v, began, force=True)      # 結算後的這一份一定要存，不受 10 分鐘限制
        except Exception as e:
            logger.warning(f"kept refresh {key}: {type(e).__name__}: {str(e)[:120]}")
    return n


def get(key: str):
    """(存下的時間, 內容)；沒有、太舊、算法已改或讀不到都回 None。"""
    try:
        from state_store import store
        st, d = store.read_meta("kept:" + key)
        if st != "ok" or not isinstance(d, dict) or d.get("ver") != version() or not 0 <= time.time() - float(d["at"]) <= MAX_AGE:
            return None
        return float(d["at"]), json.loads(gzip.decompress(base64.b64decode(d["z"])))
    except Exception as e:
        logger.warning(f"kept get {key}: {type(e).__name__}")
        return None
