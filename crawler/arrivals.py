"""公布巡查（2026-12-31 站主：「不要人家已經公布了，我們一直沒去抓」）。

freshness 只追 8 項每日行情與籌碼；其餘項目原本一天問一兩次，或等快取過期才問，那一次剛好還沒公布就要等很久
（上櫃外資持股最久 12 小時、台幣匯率與殖利率一天）。這裡每輪看「手上的日期」和「現在應該有的日期」，落後就去問，
拿到就停。只問本來就在用的官方來源，不新增來源、不繞過任何限制：
- 每項有起訖時間、間隔與「同一期最多問幾次」（官方休市或延後時不會一直敲）；連續沒拿到，間隔加倍，最多 2 小時。
- 一輪最多問 2 項，依序進行；掃描進行中整輪不問（避免和掃描搶來源，也不在掃描途中換資料）。
- 被對方拒絕（403／429）的項目，這一期改成隔 2 小時才再問。
"""
import logging
import threading
import time
from datetime import date, datetime, timedelta
from functools import lru_cache
from typing import Callable, Dict, List, Optional

logger = logging.getLogger(__name__)

PER_ROUND = 2
MAX_GAP = 7200
_state: Dict[str, Dict] = {}               # 項目 → {"want": 這一期, "n": 問了幾次, "at": 上次問的時間}
_run = threading.Lock()


def _hm(now: datetime) -> int:
    return now.hour * 60 + now.minute


def _today_after(start: str) -> Callable[[datetime], Optional[str]]:
    """交易日過了 start 應該有今天的；之前回上一個交易日。"""
    def want(now: datetime) -> Optional[str]:
        import freshness
        return freshness.expected_date(start, now)
    return want


def _us_day(ready_h: float, back: int = 0, fed: bool = False) -> Callable[[datetime], Optional[str]]:
    """美國平日資料：美東 ready_h 點後應該有當天（back=1：前一個上班日）的。1/1 起扣掉美國例行假日；臨時休市靠「最多問幾次」收住。
    fed＝聯準會的利率：耶穌受難日股市、債市休，聯準會照常，仍有當天的值。"""
    def want(now: datetime) -> Optional[str]:
        from zoneinfo import ZoneInfo
        et = now.astimezone(ZoneInfo("America/New_York"))
        d = et.date() if et.hour + et.minute / 60 >= ready_h and not _us_off(et.date(), fed) else _us_before(et.date(), fed)
        for _ in range(back):
            d = _us_before(d, fed)
        return d.isoformat()
    return want


@lru_cache(maxsize=8)
def _us_holidays(y: int) -> frozenset:
    """美債、聯準會利率不公布的日子：紐約證交所例行休市日，加上只有債市與政府休的哥倫布日、退伍軍人節。"""
    from data_fetcher import us_market_holidays
    oct1, vet = date(y, 10, 1), date(y, 11, 11)
    return frozenset(us_market_holidays(y)) | {oct1 + timedelta(days=(0 - oct1.weekday()) % 7 + 7),
                                              vet + timedelta(days=1) if vet.weekday() == 6 else vet}


def _us_off(d: date, fed: bool = False) -> bool:
    # 例行休市日裡落在三、四月的只有耶穌受難日
    return d.weekday() > 4 or (d in _us_holidays(d.year) and not (fed and d.month in (3, 4)))


def _us_before(d: date, fed: bool = False) -> date:
    d -= timedelta(days=1)
    while _us_off(d, fed):
        d -= timedelta(days=1)
    return d


def _month_from(day: int) -> Callable[[datetime], Optional[str]]:
    """月資料：每月 day 日起應該有上個月的，之前是上上個月。"""
    def want(now: datetime) -> Optional[str]:
        m = now.year * 12 + now.month - 2 - (now.day < day)
        return f"{m // 12}-{m % 12 + 1:02d}"
    return want


def _friday(now: datetime) -> Optional[str]:
    import company_info
    return company_info.tdcc_expected(now, 17)


def _valuation(market: str):
    def have() -> Optional[str]:
        import fundamentals
        return fundamentals.valuation_date(market)

    def fetch():
        import fundamentals
        fundamentals.refresh_valuation(market)
    return have, fetch


def _otc_holding():
    def have() -> Optional[str]:
        import company_info
        return company_info.holding_date("OTC")

    def fetch():
        import company_info
        company_info.refresh_otc_holding()
    return have, fetch


def _otc_inst():
    """上櫃三大法人：官方只給最新一日，當天沒存到就補不回來。1/1 開盤日預演發現沒有任何排程會存它（只有重啟或有人打開上櫃個股頁時才存）。"""
    def have() -> Optional[str]:
        import market_history
        return market_history.otc_inst_date()

    def fetch():
        import official_pack
        official_pack.refresh_otc_inst()
    return have, fetch


def _tdcc():
    def have() -> Optional[str]:
        import company_info
        d = ((company_info._cache.get("tdcc") or {}).get("data") or {}).get("date")
        d = str(d or "")
        return f"{d[:4]}-{d[4:6]}-{d[6:8]}" if len(d) >= 8 and d[:8].isdigit() else None

    def fetch():
        import company_info
        company_info.refresh_dispersion()
    return have, fetch


def _macro(src: str, key: str):
    def have() -> Optional[str]:
        import macro_official as m
        m._load()
        h = m._have(src, key)
        return h[-1][0] if h else None

    def fetch():
        import macro_official as m
        return m.refresh(only=src)
    return have, fetch


def _etf(src: str):
    def have() -> Optional[str]:
        import etf_official as e
        e._load()
        return (e._mem.get(src) or {}).get("period")

    def fetch():
        import etf_official as e
        return e.refresh([src])
    return have, fetch


# (項目, 名稱, 應有日期, (手上日期, 去抓), 每天幾點到幾點可以問, 間隔分鐘, 同一期最多問幾次)
ITEMS: List[tuple] = [
    ("valuation", "本益比、殖利率、淨值比（上市）", _today_after("15:00"), _valuation("TSE"), ("15:00", "23:59"), 10, 24),
    ("valuation_otc", "本益比、殖利率、淨值比（上櫃）", _today_after("15:30"), _valuation("OTC"), ("15:30", "23:59"), 10, 24),
    ("inst", "三大法人買賣超（上櫃）", _today_after("16:30"), _otc_inst(), ("16:30", "23:59"), 10, 24),
    ("foreign_holding_otc", "外資持股比率（上櫃）", _today_after("17:30"), _otc_holding(), ("17:30", "23:59"), 10, 24),
    ("tdcc", "集保股權分散", _friday, _tdcc(), ("07:00", "23:59"), 60, 12),
    ("etf_nav", "ETF 每日淨值", _today_after("19:00"), _etf("nav"), ("19:00", "23:59"), 60, 4),
    ("macro_usdtwd", "美元兌新台幣", _today_after("16:30"), _macro("cbc_fx", "usdtwd"), ("17:45", "23:59"), 60, 4),
    ("macro_ust", "美債殖利率", _us_day(18.0), _macro("ust", "ust_10y"), ("06:00", "13:00"), 60, 4),
    ("macro_fed", "聯準會有效利率", _us_day(9.5, 1, fed=True), _macro("nyfed", "effr"), ("06:00", "23:59"), 60, 4),
    ("macro_tw_cpi", "台灣 CPI 年增率", _month_from(5), _macro("tw_cpi", "tw_cpi_yoy"), ("16:00", "20:00"), 60, 12),
    ("macro_tw_unemp", "台灣失業率", _month_from(21), _macro("tw_unemp", "tw_unemp"), ("16:00", "20:00"), 60, 16),
    ("macro_tw_signal", "景氣對策信號", _month_from(26), _macro("tw_signal", "tw_signal"), ("16:00", "20:00"), 60, 16),
]


def _behind(have: Optional[str], want: str) -> bool:
    """手上沒有，或比應有的舊（長度不同時只比共同的部分：2026-11 和 2026-11-30 視為同一期）。"""
    if not have:
        return True
    n = min(len(have), len(want))
    return have[:n] < want[:n]


def due(now: datetime, t: Optional[float] = None) -> List[tuple]:
    """這一刻該去問的項目（還沒套用一輪幾項的上限），等最久的排前面。"""
    from crawler.planner import _to_min
    t = time.time() if t is None else t
    out = []
    for it in ITEMS:
        key, _name, want_fn, (have, _fetch), (a, b), gap, cap = it
        try:
            if not (_to_min(a) <= _hm(now) <= _to_min(b)):
                continue
            want = want_fn(now)
            if not want:
                continue
            st = _state.get(key)
            if not st or st["want"] != want:
                st = _state[key] = {"want": want, "n": 0, "at": 0.0}
            wait = MAX_GAP if st.get("refused") else min(MAX_GAP, gap * 60 * (2 ** (st["n"] // 6)))
            if st["n"] >= cap or t - st["at"] < wait - 15 or not _behind(have(), want):
                continue
            out.append((st["at"], it))
        except Exception as e:
            logger.debug(f"公布巡查 {key}: {type(e).__name__}")
    return [x[1] for x in sorted(out, key=lambda x: x[0])]


def tick(now: Optional[datetime] = None, busy: Callable[[], bool] = lambda: False) -> Dict[str, str]:
    """問一輪（busy：掃描是否進行中，由排程傳入，這裡不碰策略程式）。回 {項目: 拿到的日期或「還沒公布」}。同時只跑一輪；掃描中不問。"""
    if not _run.acquire(blocking=False):
        return {}
    out: Dict[str, str] = {}
    try:
        import freshness
        now = now or freshness.now_tpe()
        for key, name, _want, (have, fetch), _w, _g, _c in due(now)[:PER_ROUND]:
            if busy():
                break
            st = _state[key]
            try:
                before, t0 = have(), time.time()
            except Exception as e:                       # 讀不到手上的日期：這一項下一輪再說，不算問過，也不影響其他項
                logger.debug(f"公布巡查 {key}: {type(e).__name__}")
                continue
            st["n"], st["at"] = st["n"] + 1, time.time()
            try:
                import source_health
                r = str(fetch() or "")
                st["refused"] = "HTTP 403" in r or "HTTP 429" in r or source_health.refused_since(t0)
            except Exception as e:
                st["refused"] = "403" in str(e) or "429" in str(e)
                logger.warning(f"公布巡查 {name}: {type(e).__name__}: {str(e)[:120]}")
            try:
                got = have()
            except Exception as e:
                logger.debug(f"公布巡查 {key}: {type(e).__name__}")
                got = None
            out[key] = got if got and got != before else "還沒公布或沒拿到"
            if got and got != before:
                from crawler import ledger
                ledger.event("arrival", f"{name}：官方已公布 {got}，第 {st['n']} 次詢問拿到")
        if out:
            logger.info(f"公布巡查：{out}")
        return out
    finally:
        _run.release()


def reset() -> None:
    _state.clear()
