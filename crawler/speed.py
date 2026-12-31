"""每份資料、每個來源的抓取耗時（站主 12/26：「資料的抓取速度要去做紀錄」）。

- 在 source_health 的共用計時點記錄，不改任何抓取流程；對照表把「網址／資料集」換成「資料×來源」。
- 這裡的成功只代表「連得上、回應可讀」，資料對不對由校驗（validate.py）與新鮮度負責。
- 今天留原始毫秒數（成功最近 60 筆、失敗最近 20 筆），過去的日子收成中位數／P90／最慢，保留 30 天，
  存資料庫 meta「crawler_speed」。每個函式都吞掉自己的錯誤，紀錄失敗不影響抓取。
"""
import logging
import re
import threading
import time
from typing import Dict, List, Optional
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)

KEEP_DAYS = 30
OK_KEEP, BAD_KEEP = 60, 20
FLUSH_GAP = 120.0
META = "crawler_speed"

_TW, _OA, _TP = r"wwwc?\.twse\.com\.tw", r"openapi\.twse\.com\.tw", r"(www|openapi)\.tpex\.org\.tw"
# (主機, 路徑, 資料, 來源)；資料與來源代號要在 registry 裡（tests/test_crawler_speed_1226.py 逐條核對）
_RULES = [(re.compile(h), re.compile(p), i, s) for h, p, i, s in (
    (_OA, r"/STOCK_DAY_ALL$", "tse_quote", "twse_openapi"),
    (_TW, r"/STOCK_DAY_ALL$", "tse_quote", "twse_report"),
    (_TP, r"/tpex_mainboard_quotes$", "otc_quote", "tpex_openapi"),
    (_TW, r"/afterTrading/MI_INDEX\?(.*&)?type=ALLBUT0999(&|$)", "official_hist", "twse_mi_index"),
    (_TP, r"/afterTrading/otc$", "official_hist", "tpex_otc_day"),
    (_TW, r"/fund/T86$", "inst", "twse_t86"),
    (_TW, r"/fund/BFI82U$", "foreign", "twse_bfi82u"),
    (_TW, r"/MI_MARGN$", "margin", "twse_margn"),
    (_TW, r"/fund/MI_QFIIS$", "foreign_holding", "twse_qfiis"),
    (_TP, r"/tpex_3insti_qfii$", "foreign_holding_otc", "tpex_openapi"),
    (_TW, r"/afterTrading/BWIBBU_d$", "valuation", "twse_report"),
    (_OA, r"/BWIBBU_ALL$", "valuation", "twse_openapi"),
    (_TP, r"/tpex_mainboard_peratio_analysis$", "valuation_otc", "tpex_openapi"),
    (r"openapi\.taifex\.com\.tw", r"DetailsOfFuturesContracts", "taifex_futures", "taifex_openapi"),
    (r"openapi\.taifex\.com\.tw", r"DetailsOfCallsAndPuts", "taifex_options", "taifex_openapi"),
    (r"openapi\.taifex\.com\.tw", r"/PutCallRatio$", "taifex_pcr", "taifex_openapi"),
    (r"openapi\.taifex\.com\.tw", r"/OpenInterestOfLargeTraders", "taifex_large", "taifex_openapi"),
    (r"www\.taifex\.com\.tw", r"/futContractsDateDown$", "taifex_futures", "taifex_web"),
    (r"www\.taifex\.com\.tw", r"/callsAndPutsDateDown$", "taifex_options", "taifex_web"),
    (r"www\.taifex\.com\.tw", r"/pcRatioDown$", "taifex_pcr", "taifex_web"),
    (r"www\.taifex\.com\.tw", r"/largeTraderFutDown$", "taifex_large", "taifex_web"),
    (r"www\.taifex\.com\.tw", r"data_name=\w*DetailsOfFuturesContracts", "taifex_futures", "taifex_opendata"),
    (r"www\.taifex\.com\.tw", r"data_name=\w*DetailsOfCallsAndPuts", "taifex_options", "taifex_opendata"),
    (r"www\.taifex\.com\.tw", r"data_name=PutCallRatio$", "taifex_pcr", "taifex_opendata"),
    (r"www\.taifex\.com\.tw", r"data_name=OpenInterestOfLargeTraders", "taifex_large", "taifex_opendata"),
    (_OA, r"/t187ap04_L$", "news_tse", "twse_openapi_news"),
    (_TP, r"/mopsfin_t187ap04_O$", "news_otc", "tpex_news"),
    (r"mopsfin\.twse\.com\.tw", r"/t187ap04_L\.csv$", "news_tse", "mops_news_csv"),
    (r"mopsfin\.twse\.com\.tw", r"/t187ap04_O\.csv$", "news_otc", "mops_news_otc_csv"),
    (r"openapi\.taifex\.com\.tw", r"/ContractAdj$", "dividend", "taifex_adj"),
    (r"data\.gov\.tw", r"/dataset/14718$", "holidays", "dgpa_calendar"),
    (_OA, r"/t187ap05_L$", "monthly_revenue", "official_openapi"),
    (_TP, r"/mopsfin_t187ap05_O$", "monthly_revenue", "official_openapi"),
    (r"mopsov\.twse\.com\.tw", r"/t21/", "monthly_revenue", "mops"),
    (_OA, r"/t187ap06_L_", "financials", "official_openapi_fin"),
    (_TP, r"/mopsfin_t187ap06_O_", "financials", "official_openapi_fin"),
    (r"api\.fugle\.tw", r"/quote/IX0001$", "taiex", "fugle"),
    (_TW, r"/(MI_5MINS_HIST|FMTQIK)$", "taiex", "twse_index"),
    (r"mis\.twse\.com\.tw", r"/getStockInfo\.jsp$", "intraday", "mis"),
    (r"ws\.api\.cnyes\.com", r"/quote/quotes", "intraday", "cnyes"),
    (r"tw\.stock\.yahoo\.com", r"/StockServices\.", "intraday", "yahoo_tw"),
    (r"api\.fugle\.tw", r"/quote/[0-9A-Z]{4,6}$", "intraday", "fugle_rt"),
    (r"cdn\.cboe\.com", r"/VIX_History\.csv$", "vix", "cboe"),
    (_OA, r"/holidaySchedule$", "holidays", "twse_holiday"),
    (r"www\.dgpa\.gov\.tw", r"/typh/", "typhoon", "dgpa"),
    (_OA, r"/TWT48U_ALL$", "dividend", "official_div"),
    (_TP, r"/tpex_exright_prepost$", "dividend", "official_div"),
    (r"opendata\.tdcc\.com\.tw", r"/getOD\.ashx\?id=5-4$", "etf_fnav", "tdcc_fnav"),
    (r"opendata\.tdcc\.com\.tw", r"/getOD\.ashx$", "tdcc", "tdcc"),
    (r"openapi\.tdcc\.com\.tw", r"/opendata/1-5$", "tdcc", "tdcc_api"),
    (_OA, r"/MI_INDEX$", "sector_index", "twse_openapi"),
    (_TW, r"/afterTrading/MI_INDEX\?date=\d{8}&type=IND(&|$)", "sector_index", "twse_report"),
    (r"www\.sitca\.org\.tw", r"/nav\.csv$", "etf_nav", "sitca_nav"),
    (r"www\.sitca\.org\.tw", r"/46443[^/]*\.csv$", "etf_fee", "sitca_fee"),
    (r"www\.sitca\.org\.tw", r"/160547[^/]*\.csv$", "etf_div", "sitca_div"),
    (r"home\.treasury\.gov", r"/interest-rates/pages/xml$", "macro_ust", "us_treasury"),
    (r"markets\.newyorkfed\.org", r"/effr/", "macro_fed", "nyfed"),
    (r"api\.bls\.gov", r"/timeseries/data", "macro_us_labor", "bls"),
    (r"cpx\.cbc\.gov\.tw", r"/FTDOpenData_Day$", "macro_usdtwd", "cbc_fx"),
    (r"www\.cbc\.gov\.tw", r"/webF1\.csv$", "macro_cbc_rate", "cbc_rate"),
    (r"ws\.dgbas\.gov\.tw", r"/pr0101a1m\.xml$", "macro_tw_cpi", "dgbas_cpi"),
    (r"ws\.dgbas\.gov\.tw", r"/mp0101a07\.xml$", "macro_tw_unemp", "dgbas_unemp"),
    (r"ws\.ndc\.gov\.tw", r"/Download\.ashx$", "macro_tw_signal", "ndc"),      # 財經日曆的 PMI 也走這個網址，算在一起
    (r"www\.stat\.gov\.tw", r"/News_NoticeCalendar\.aspx$", "cal_tw_sched", "stat_sched"),
    (r"nstatdb\.dgbas\.gov\.tw", r"/webMain\.aspx\?.*funid=A030101015&", "macro_tw_cpi", "nst_cpi"),
    (r"nstatdb\.dgbas\.gov\.tw", r"/webMain\.aspx\?.*funid=A040107010&", "macro_tw_unemp", "nst_unemp"),
    (r"nstatdb\.dgbas\.gov\.tw", r"/webMain\.aspx$", "cal_tw_stat", "nstatdb"),
    (r"www\.federalreserve\.gov", r"/releases/h15/?$", "macro_ust", "fed_h15"),
    (r"www\.federalreserve\.gov", r"/openmarket\.htm$", "macro_fed", "fed_omo"),
    (r"data\.financialresearch\.gov", r"/series/timeseries$", "macro_fed", "ofr"),
    (r"openapi\.taifex\.com\.tw", r"/DailyForeignExchangeRates$", "macro_usdtwd", "taifex_fx"),
    (r"www\.stat\.gov\.tw", r"/Point\.aspx\?sid=t\.11&", "macro_tw_signal", "stat_signal"),
    (r"www\.stat\.gov\.tw", r"/Point\.aspx\?sid=t\.10&", "cal_tw_fxr", "stat_fxr"),      # M1B、M2 的當月值也在這一頁
    (r"web02\.mof\.gov\.tw", r"/webMain\.aspx$", "cal_tw_stat", "mof_trade"),
    (r"service\.moea\.gov\.tw", r"/opendata/b\.csv$", "cal_tw_stat", "moea_orders"),
    (r"www\.bea\.gov", r"/data/", "cal_us_bea", "bea_web"),
    (r"www\.ecb\.europa\.eu", r"/key_ecb_interest_rates/", "cal_ecb", "ecb_web"),
    (r"www\.cbc\.gov\.tw", r"/WebF3\.csv$", "cal_tw_fxr", "cbc_fxr"),
    (r"apps\.bea\.gov", r"/release_dates\.json$", "cal_us_sched", "us_sched"),
    (r"www\.census\.gov", r"/calendar-listview\.html$", "cal_us_sched", "us_sched"),
    (r"api\.stlouisfed\.org", r"/series/observations$", "cal_us_fred", "fred"),
    (r"www\.census\.gov", r"/econ_getzippedfile/$", "cal_us_fred", "us_direct"),
    (r"apiprod\.dol\.gov", r"/ui_national_weekly_claims/json$", "cal_us_fred", "us_direct"),
    (r"www\.federalreserve\.gov", r"/ipdisk/ip_sa\.txt$", "cal_us_fred", "us_direct"),
    (r"apps\.bea\.gov", r"/NipaData[MQ]\.txt$", "cal_us_bea", "bea"),
    (r"www\.federalreserve\.gov", r"/json/calendar\.json$", "cal_fed", "fed_json"),
    (r"data-api\.ecb\.europa\.eu", r"/service/data/FM/", "cal_ecb", "ecb"),
    (r"www\.bankofengland\.co\.uk", r"/_iadb-fromshowcolumns\.asp$", "cal_boe", "boe"),
    (r"www\.boj\.or\.jp", r"/en$", "cal_boj", "boj"),
    (r"www\.pbc\.gov\.cn", r"/3876551/", "cal_lpr", "pboc"),
    (_OA, r"/t187ap41_L$", "cal_agm", "agm_openapi"),
    (_TP, r"/t187ap41_O$", "cal_agm", "agm_openapi"),
    (r"mopsfin\.twse\.com\.tw", r"/t187ap41_[LO]\.csv$", "cal_agm", "mops_agm_csv"),
    (_OA, r"/company/newlisting$", "cal_ipo", "ipo_openapi"),
    (_TP, r"/tpex_esb_applicant_companies$", "cal_ipo", "ipo_openapi"),
)]
_FINMIND = {
    "TaiwanStockInstitutionalInvestorsBuySell": ("inst", "finmind_inst"),
    "TaiwanStockTotalInstitutionalInvestors": ("foreign", "finmind_foreign"),
    "TaiwanStockTotalMarginPurchaseShortSale": ("margin", "finmind_margin"),
    "TaiwanStockShareholding": ("foreign_holding", "finmind_qfiis"),
    "TaiwanFuturesInstitutionalInvestors": ("taifex_futures", "finmind_fut"),
    "USStockPrice": ("vix", "finmind_vix"),
}
_YAHOO = {"^VIX": ("vix", "yahoo_vix"), "^TWII": ("taiex", "yahoo_index")}

_lock = threading.Lock()
_cur: Dict[str, Dict[str, Dict]] = {}          # 日期 → "資料|來源" → 還沒寫進資料庫的部分
_st = {"flushed": 0.0}


def _day(t: Optional[float] = None) -> str:
    return time.strftime("%Y-%m-%d", time.gmtime((time.time() if t is None else t) + 8 * 3600))


def classify(url: str, hint: Optional[str] = None) -> Optional[tuple]:
    """網址（FinMind 用資料集名稱、Yahoo 用代號當 hint）→（資料, 來源）；不在對照表回 None。"""
    p = urlsplit(str(url))
    host, path = (p.hostname or "").lower(), p.path.rstrip("/")
    full = f"{path}?{p.query}"                      # 同一路徑、用參數分辨內容的報表（MI_INDEX）
    if host == "api.finmindtrade.com":
        return _FINMIND.get(hint or "")
    if host.endswith("finance.yahoo.com"):
        if not hint:
            return None
        return _YAHOO.get(hint) or (("ohlcv", "yahoo_ohlcv") if re.fullmatch(r"[0-9A-Z]{4,6}\.TWO?", hint) else None)
    for h, r, item, src in _RULES:
        if h.fullmatch(host) and (r.search(path) or r.search(full)):
            return item, src
    return None


def _new() -> Dict:
    return {"n": 0, "ok": 0, "bad": 0, "to": 0, "ms": [], "bms": []}


def note(url: str, ok: bool, ms: Optional[float], err=None, hint: Optional[str] = None) -> None:
    try:
        k = classify(url, hint)
        if not k or ms is None or ms <= 0:
            return
        slow = not ok and any(w in str(err or "").lower() for w in ("timed out", "timeout", "逾時", "期限"))
        with _lock:
            c = _cur.setdefault(_day(), {}).setdefault("|".join(k), _new())
            c["n"] += 1
            c["ok" if ok else "bad"] += 1
            c["to"] += 1 if slow else 0
            a, keep = (c["ms"], OK_KEEP) if ok else (c["bms"], BAD_KEEP)
            a.append(round(float(ms)))
            del a[:-keep]
    except Exception:
        pass


def mark_bad(url: str) -> None:
    """HTTP 200 但內容不能用：把這個來源最後一筆成功改記成失敗。"""
    try:
        k = classify(url)
        with _lock:
            c = (_cur.get(_day()) or {}).get("|".join(k)) if k else None
            if c and c["ok"] and c["ms"]:
                c["ok"] -= 1
                c["bad"] += 1
                c["bms"] = (c["bms"] + [c["ms"].pop()])[-BAD_KEEP:]
    except Exception:
        pass


def _pct(xs: List[float], q: float) -> Optional[int]:
    s = sorted(xs)
    return round(s[min(len(s) - 1, int(round(q * (len(s) - 1))))]) if s else None


def _merge(a: Dict, b: Dict) -> Dict:
    out = {k: (a.get(k) or 0) + (b.get(k) or 0) for k in ("n", "ok", "bad", "to")}
    out["ms"] = ((a.get("ms") or []) + (b.get("ms") or []))[-OK_KEEP:]
    out["bms"] = ((a.get("bms") or []) + (b.get("bms") or []))[-BAD_KEEP:]
    return out


def _close(c: Dict) -> Dict:
    """過去的日子：原始毫秒數收成統計值。"""
    if "ms" not in c:
        return c
    ms = c["ms"]
    return {**{k: c.get(k) or 0 for k in ("n", "ok", "bad", "to")},
            "p50": _pct(ms, .5), "p90": _pct(ms, .9), "max": round(max(ms)) if ms else None}


def _combine(old, cur: Dict, today: str) -> Dict:
    days = {d: dict(v) for d, v in (old if isinstance(old, dict) else {}).items() if isinstance(v, dict)}
    for d, pairs in cur.items():
        for k, c in pairs.items():
            prev = days.setdefault(d, {}).get(k)
            if prev and "ms" not in prev:       # 那天已經收成統計值：只補次數，不拿少數幾筆重算分位數
                days[d][k] = {**prev, **{x: (prev.get(x) or 0) + c[x] for x in ("n", "ok", "bad", "to")}}
            else:
                days[d][k] = _merge(prev or {}, c)
    return {d: {k: (c if d >= today else _close(c)) for k, c in days[d].items()} for d in sorted(days)[-KEEP_DAYS:]}


def flush(force: bool = False) -> None:
    """每次先讀資料庫最新內容再合併（部署時新舊兩個程序會重疊，不互相蓋掉）；讀寫失敗就把這批放回去等下一輪。"""
    global _cur
    with _lock:
        if not _cur or (not force and time.time() - _st["flushed"] < FLUSH_GAP):
            return
        take, _cur = _cur, {}
        _st["flushed"] = time.time()
    try:
        from state_store import store
        from .history import read
        if store.set_meta(META, _combine(read(store, META), take, _day())) is False:
            raise RuntimeError("寫入失敗")
    except Exception as e:
        with _lock:
            for d, pairs in take.items():
                for k, c in pairs.items():
                    _cur.setdefault(d, {})[k] = _merge(c, _cur.get(d, {}).get(k) or {})
        logger.debug(f"crawler speed flush: {e}")


def table() -> Dict[str, Dict[str, Dict]]:
    """日期 → "資料|來源" → 統計值（資料庫＋還沒寫入的）。資料庫讀不到時只回本次啟動後的。"""
    try:
        from state_store import store
        old = store.get_meta(META)
    except Exception:
        old = None
    with _lock:
        cur = {d: {k: {**c, "ms": list(c["ms"]), "bms": list(c["bms"])} for k, c in v.items()} for d, v in _cur.items()}
    t = _combine(old, cur, _day())
    return {d: {k: _close(c) for k, c in v.items()} for d, v in t.items()}


def rows(item: str, tab: Dict, days: int = 14) -> List[Dict]:
    """一份資料每個來源：最近一天、前 7 個有紀錄的日子的中位數、是否變慢、每日走勢。沒有紀錄的來源照樣列出（數字為 None）。"""
    from . import registry
    out = []
    for s in registry.get(item).get("sources") or []:
        if s.get("domain") == "local":
            continue
        k = f"{item}|{s['id']}"
        hist = [(d, tab[d][k]) for d in sorted(tab) if k in tab[d]][-days:]
        row = {"id": s["id"], "name": s["name"], "day": None, "n": 0, "ok": 0, "bad": 0, "to": 0,
               "p50": None, "p90": None, "max": None, "base": None, "slow": False,
               "series": [[d, c["p50"]] for d, c in hist if c.get("p50") is not None]}
        if hist:
            d, c = hist[-1]
            row.update({x: c.get(x) for x in ("n", "ok", "bad", "to", "p50", "p90", "max")}, day=d)
            prev = [x["p50"] for _, x in hist[:-1] if x.get("p50") is not None][-7:]
            if len(prev) >= 3:
                row["base"] = _pct(prev, .5)
                # 變慢：至少 3 次成功、是平常的 2 倍以上，而且多出 1 秒以上（差幾十毫秒不算）
                row["slow"] = bool(row["ok"] and row["ok"] >= 3 and row["p50"] is not None
                                   and row["p50"] >= 2 * row["base"] and row["p50"] - row["base"] >= 1000)
        out.append(row)
    return out


def reset() -> None:
    global _cur
    with _lock:
        _cur = {}
        _st["flushed"] = 0.0
