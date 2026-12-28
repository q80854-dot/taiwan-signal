"""幾點開始抓：固定起點與學到的起點，每天用同一份到齊紀錄同時算（2026-12-27，只記錄，不改正式抓取）。

每項資料當天到齊後算一次，學到的起點只用「前面的日子」，不會拿當天的答案回頭猜。
白試＝開始試抓以後、拿到以前，試了但官方還沒公布的次數（輪詢 14:00～24:00 每 5 分鐘，其餘每 20 分鐘）。
學到的起點比固定起點早、而固定起點第一次試就拿到時，沒有人在更早的時間試過：記成「不知道」（unk），不算贏也不算輸。
"""
import logging
from typing import Dict, List, Optional

from .baseline import _median

logger = logging.getLogger(__name__)
LEARNER = "start"
MIN_DAYS = 5                  # 前面至少要有這麼多天，才有學到的起點
WINDOW = 20
MARGIN = 20                   # 比近 20 天最早的一次再提前至少這麼多分鐘
CLOSE = 13 * 60 + 35          # 收盤後才可能有當天資料


def _is_poll(t: int) -> bool:
    return t % (5 if t % 1440 >= 14 * 60 else 20) == 0


def polls(a: int, b: int) -> int:
    """[a, b) 之間會輪到幾次試抓。"""
    return sum(1 for t in range(a, b) if _is_poll(t))


def _prev_poll(t: int) -> int:
    while not _is_poll(t):
        t -= 1
    return t


def learned(hits: List[int]) -> Optional[Dict]:
    """由前面幾天的到齊時間算：猜的到齊時間（中位數）與建議起點。不到 MIN_DAYS 天回 None。"""
    xs = [int(x) for x in hits][-WINDOW:]
    if len(xs) < MIN_DAYS:
        return None
    med = _median(xs)
    mad = _median([abs(x - med) for x in xs])
    s = int(min(xs) - max(MARGIN, 2 * 1.4826 * mad))
    return {"median": int(round(med)), "start": max(CLOSE, s - s % 5)}


def compare(hit: int, miss: Optional[int], tries: int, prior: List[int], fixed: int, pub: Optional[int]) -> Dict:
    """一項資料、一天的成績（純函式）。hit／miss 是台北分鐘（隔天到的會超過 1440）。"""
    got = _prev_poll(hit)
    out = {"hit": hit, "miss": miss, "tries": tries, "n": len(prior), "pub": pub, "fixed": fixed,
           "fb": polls(fixed, got), "median": None, "start": None, "lb": None, "late": None, "unk": 0}
    ln = learned(prior)
    if ln:
        s = ln["start"]
        first = s
        while not _is_poll(first):
            first += 1
        out.update(ln, late=max(0, first - got), lb=polls(s, got))
        if miss is None and s < fixed:          # 沒有落空過：更早的時間沒人試過，不知道有沒有
            out["unk"] = polls(s, min(fixed, got))
            out["lb"] = polls(max(s, fixed), got)
    return out


def save(item: str, day: str, rec: Dict) -> None:
    try:
        from . import learn_store
        learn_store.put_daily(LEARNER, item, day, rec)
        logger.info(f"學習影子 起點 {item} {day}：到齊 {rec['hit']} 分、白試 固定 {rec['fb']}／學到 {rec['lb']}、"
                    f"晚 {rec['late']} 分、更早沒試過 {rec['unk']}")
    except Exception as e:
        logger.warning(f"學習影子 起點 {item} 沒存成功：{type(e).__name__}")


def rows() -> List[Dict]:
    from . import learn_store
    return learn_store.daily(LEARNER)
