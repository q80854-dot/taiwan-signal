"""美國財經日曆（首頁用）。

使用者要求首頁有財經日曆，涵蓋美國所有重要經濟數據：升／降息（FOMC）、大小非農（NFP/ADP）、
初領失業救濟金、CPI、PCE、PPI、零售、GDP、ISM 等，並像富途顯示「前值／預測值／公佈值」。

資料來源採「兩者結合」（使用者選擇）：
  1. 主來源 FMP economic_calendar（需 FMP_API_KEY）：提供事件、前值/預測值/公佈值/重要度。
     FMP 官方 FAQ 明載事件時間為 UTC，這裡統一換算成台北時間（+8）顯示並標註。
  2. 備援/校驗 FRED release/dates（需 FRED_API_KEY；白名單內每個發布分別查）：美國聖路易聯準會官方「發布排程」。
     只在「真正排程公布」那天列出事件——用 FRED 穩定的 release_id 白名單精準比對（不用寬鬆關鍵字，
     以免每個營業日都更新的資料如「Federal Funds Data」被誤判成 FOMC 天天出現）；白名單由已查證的
     靜態項 ＋ 向 FRED 問出各關注數列所屬 release 組成。FOMC 利率決議非 FRED 資料發布，改用 Fed
     官方行事曆寫死、只在決議日出現。
  另：FMP 經濟日曆為付費端點（免費方案回 402），故免費情境下再用 FRED series/observations
  免費補「前值／公佈值」（僅對照明確、FRED 自帶換算＝市場口徑的指標；「預測值」無免費來源留 —）。

守住「不要資訊錯誤」：沒設金鑰就回 status="no_source"、events 空（前端顯示「尚未設定資料來源」），
絕不編造；抓取/解析失敗一律略過該筆、不塞假值；數值缺就留 None（顯示 —）。
整體記憶體快取 1 小時，另由排程預熱，首頁讀到的是快取。
"""
import os
import threading
import time
import logging
from datetime import datetime, timedelta, timezone

import pytz
import requests

logger = logging.getLogger(__name__)
_HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; TaiwanSignal/1.0)"}
_TPE = timezone(timedelta(hours=8))
_UTC = timezone.utc
# ★ 2026-11-04：財經日曆改以「實際公佈時刻」為準，而非整日。美國官方數據的固定發布時間以
# 「美東時間（ET）」排定，而美東會在夏令（EDT=UTC-4，約 3 月第二個週日～11 月第一個週日）與
# 冬令（EST=UTC-5）之間切換。用 pytz 的 America/New_York 對「該發布日的 ET 時刻」做 localize，
# 夏令/冬令會自動判斷，轉成 UTC 與台北時間都正確（倒數也倒數到這個時刻）。
_ET = pytz.timezone("America/New_York")

# 指標中文名 → 美東固定發布時刻 (時, 分)。多數 BLS/BEA/Census 數據為 08:30 ET；
# 部分調查/報告為 10:00 ET；ADP 08:15、工業生產 09:15、FOMC 會議紀要 14:00。
# 來源：各發布機構官方行事曆（BLS、BEA、Census、ISM、Conference Board、Fed）。
# 沒列到的（如 Fed 官員談話，時間不固定）維持無時刻＝顯示「全日」，不編造。
_RELEASE_TIME_ET = {
    "非農就業人數（NFP）": (8, 30),
    "初領失業救濟金人數": (8, 30),
    "消費者物價指數（CPI）": (8, 30),
    "生產者物價指數（PPI）": (8, 30),
    "PCE 物價指數（Fed 最看重）": (8, 30),
    "零售銷售": (8, 30),
    "GDP 國內生產毛額": (8, 30),
    "失業率": (8, 30),
    "平均時薪": (8, 30),
    "耐用品訂單": (8, 30),
    "貿易收支": (8, 30),
    "新屋開工": (8, 30),
    "營建許可": (8, 30),
    "ADP 民間就業人數（小非農）": (8, 15),
    "工業生產": (9, 15),
    "ISM 製造業 PMI": (10, 0),
    "ISM 服務業 PMI": (10, 0),
    "JOLTS 職位空缺": (10, 0),
    "密西根大學消費者信心": (10, 0),
    "消費者信心指數": (10, 0),
    "新屋銷售": (10, 0),
    "成屋銷售": (10, 0),
    "工廠訂單": (10, 0),
    "FOMC 會議紀要": (14, 0),
}


def _et_release(date_str: str, hh: int, mm: int):
    """把「美國發布日 date_str（YYYY-MM-DD）的 ET hh:mm」換成 (UTC datetime, 台北 datetime)。
    pytz 會依該日期自動套用夏令(EDT)或冬令(EST)，不需手動判斷。失敗回 None。"""
    try:
        y, m, d = (int(x) for x in date_str[:10].split("-"))
        et = _ET.localize(datetime(y, m, d, hh, mm))
        return et.astimezone(_UTC), et.astimezone(_TPE)
    except Exception as e:
        logger.warning(f"econ_calendar _et_release({date_str},{hh}:{mm}): {e}")
        return None
_cache = {}
_TTL = 3600
_FAIL_TTL = 120
# 2026-12-05：快取剛過期時先回上一份成功資料、背景更新（最多再沿用這麼久；超過就當場重抓）。
# 原本過期後由下一位使用者的請求當場重抓 FMP＋FRED（3～5 秒）；美國數據公布時段快取只有 90 秒，
# 晚上 21:25～23:45 幾乎每次開首頁都要等。
_SWR_GRACE = 3 * 3600      # 1/2：收盤後預熱每 2 小時一次，原本 10 分鐘就過期，久沒人看時第一位要等；公布時段照舊當場抓
_fetch_lock = threading.Lock()

# FMP 已於 2024–2025 將 API 遷移到 /stable；新申請的金鑰打舊 /api/v3 會回 403「Legacy Endpoint」，
# 故採官方現行端點。參數（from/to/apikey）與回傳欄位（date/country/event/previous/estimate/actual/impact）
# 與舊版相同，解析不受影響。
FMP_URL = "https://financialmodelingprep.com/stable/economic-calendar"
FRED_RELEASE_DATES_URL = "https://api.stlouisfed.org/fred/release/dates"   # 單一發布的發布日（2026-12-17 起）
FRED_OBS_URL = "https://api.stlouisfed.org/fred/series/observations"
FRED_SERIES_RELEASE_URL = "https://api.stlouisfed.org/fred/series/release"

# 只列「真正排程公布」的官方發布，避免把 FRED 每個營業日都更新的資料（如「Federal Funds Data」）
# 用關鍵字誤判成排程事件（例如天天冒出 FOMC）。改用 FRED 官方穩定的 release_id 白名單精準比對。
# 這三個 release_id 已查證（FRED/ALFRED）；其餘（初領失業金、PCE、零售…）在執行期向 FRED
# 的 series/release 問出所屬 release_id（權威、零猜測），見 fetch 內 _build_release_whitelist。
# release_id → (中文名, 重要度)。中文名刻意對齊 _FRED_SERIES 的鍵，讓前值/公佈值能接著補上。
_FRED_RELEASE_WL = {
    50: ("非農就業人數（NFP）", "高"),        # Employment Situation（就業報告，頭條＝非農）
    10: ("消費者物價指數（CPI）", "高"),       # Consumer Price Index
    46: ("生產者物價指數（PPI）", "高"),       # Producer Price Index
}

# FOMC 利率決議不是 FRED 的「資料發布」，無法從 releases/dates 可靠取得；改用 Fed 官方 FOMC
# 行事曆寫死（只在會議第 2 天＝週三 美東 14:00 公布決議）。存成 UTC（2026 年 3/8–11/1 為 EDT=UTC-4，
# 其餘為 EST=UTC-5），再與其他事件一樣換算台北時間顯示，只在決議當天出現、不會天天寫。
# 來源：federalreserve.gov FOMC calendar。日後每年更新一次即可。
_FOMC_DECISIONS_UTC = [
    "2026-01-28T19:00:00+00:00",  # EST
    "2026-03-18T18:00:00+00:00",  # EDT
    "2026-04-29T18:00:00+00:00",
    "2026-06-17T18:00:00+00:00",
    "2026-07-29T18:00:00+00:00",
    "2026-09-16T18:00:00+00:00",
    "2026-10-28T18:00:00+00:00",
    "2026-12-09T19:00:00+00:00",  # EST（11/1 後）
    # 2027（federalreserve.gov FOMC calendar，頁面 Last Update 2026-11-18；會議第 2 天 14:00 ET 公布決議）
    # 2027 美國夏令時間 3/14–11/7：1 月、11 月為 EST（UTC−5），其餘 EDT（UTC−4）。2027 年沒有 12 月會議（最後一場 11/16–17）。
    "2027-01-27T19:00:00+00:00",  # EST
    "2027-03-17T18:00:00+00:00",  # EDT
    "2027-04-28T18:00:00+00:00",
    "2027-06-09T18:00:00+00:00",
    "2027-07-28T18:00:00+00:00",
    "2027-09-15T18:00:00+00:00",
    "2027-10-27T18:00:00+00:00",
    "2027-11-17T19:00:00+00:00",  # EST（11/7 後）
]

# 免費補「前值／公佈值」用：指標中文名 → (FRED 數列代號, 單位換算, 單位標示)。
# 只收「FRED 自帶換算後＝市場公佈口徑」且對照明確者，避免資訊錯誤：
#   PAYEMS chg＝非農當月增減（千人，＝市場頭條口徑）、UNRATE＝失業率（%）、ICSA 為初領失業金人數、
#   CPIAUCNS（未季調，勞工統計局公布年增率的口徑；12/30 由季調的 CPIAUCSL 改正）、PCEPI 的 pc1＝年增率(%)、PPIFIS（最終需求 PPI，季調）的 pch＝月增率(%)、
#   RSAFS 的 pch＝零售月增率(%)、A191RL1Q225SBEA＝實質 GDP 季增年率（%，BEA 公布口徑）、
#   JTSJOL＝JOLTS 職位空缺（千人）。
# 「預測值」（市場共識）無免費來源，一律留 None（顯示 —）。其餘指標（ADP、ISM、FOMC…）
# 免費亦無可靠公佈值，維持無數值。
# ★ 2026-12-16：已公布事件改用 FRED 的「歷史版本」（realtime 參數）取值——公布日當天的版本＝首次公布值，
# 前一天的版本＝公布前的資料；兩者比對就知道 FRED 是否已納入本期（取代原本用觀測日間隔推估的做法，
# 那個做法對 PCE 這類觀測日距公布日約兩個月的指標永遠判成「尚未納入」）。
_FRED_SERIES = {
    "非農就業人數（NFP）": ("PAYEMS", "chg", "千人"),
    "失業率": ("UNRATE", "lin", "%"),
    "初領失業救濟金人數": ("ICSA", "lin", "人"),
    "消費者物價指數（CPI）": ("CPIAUCNS", "pc1", "%（年增）"),
    "生產者物價指數（PPI）": ("PPIFIS", "pch", "%（月增）"),
    "PCE 物價指數（Fed 最看重）": ("PCEPI", "pc1", "%（年增）"),
    "零售銷售": ("RSAFS", "pch", "%（月增）"),
    "GDP 國內生產毛額": ("A191RL1Q225SBEA", "lin", "%（季增年率）"),
    "JOLTS 職位空缺": ("JTSJOL", "lin", "千人"),
    # ★ 2026-12-17 站主「還有哪些漏掉」：補上 FRED 有官方發布排程的其他美國數據（所屬 release 一樣執行期向 FRED 問，
    # 數列不存在或問不到就不列，不猜）。口徑：ADP 月增（人）、工業生產月增率、新屋開工／營建許可與新屋銷售（千戶，年率）、
    # 貿易收支（百萬美元）——都是 FRED 自帶換算＝市場公佈口徑。
    "ADP 民間就業人數（小非農）": ("ADPMNUSNERSA", "chg", "人"),
    "工業生產": ("INDPRO", "pch", "%（月增）"),
    "新屋開工": ("HOUST", "lin", "千戶（年率）"),
    "營建許可": ("PERMIT", "lin", "千戶（年率）"),
    "新屋銷售": ("HSN1F", "lin", "千戶（年率）"),
    "貿易收支": ("BOPGSTB", "lin", "百萬美元"),
}
# 這幾項只補 FRED 自己列出的事件：FMP 的同名事件口徑可能不同（如新屋開工 MoM、工業生產 YoY、ADP 千人、貿易收支十億美元），
# 不把 FRED 的值與單位套到 FMP 的事件上（Codex 12/17）
_FRED_FILL_FRED_ONLY = {"ADP 民間就業人數（小非農）", "工業生產", "新屋開工", "營建許可", "新屋銷售", "貿易收支"}
# 向 FRED 問出所屬 release 後加入白名單時的重要度（沒列＝高）
_FRED_SERIES_IMP = {"JOLTS 職位空缺": "中", "工業生產": "低", "新屋開工": "低", "營建許可": "低",
                    "新屋銷售": "低", "貿易收支": "低"}
# 同一份發布同時公布的其他頭條數據：就業報告（release 50）同時公布失業率。
# 新屋開工與營建許可是同一份 New Residential Construction 報告：兩個數列各自向 FRED 問到同一個 release，
# 見 _fetch_fresh 的「同一 release 多個數列」處理，不必寫死 release_id。
_FRED_RELEASE_EXTRA = {50: [("失業率", "高")]}
# 時間窗：前端可前後翻週，總經事件要涵蓋前 3 週與後 6 週（原本只有前 1 天、後 14 天，翻到上週就沒有美國數據）
_DAYS_BACK = 21
_DAYS_AHEAD = 42


def _fmp_key() -> str:
    return (os.environ.get("FMP_API_KEY") or "").strip()


def _fred_key() -> str:
    return (os.environ.get("FRED_API_KEY") or "").strip()


# 指標中文對照＋重要度（高/中/低）。關鍵字（小寫）比對 FMP 事件名或 FRED 發布名皆適用。
# 「其他沒講到的」一併納入（PCE、PPI、GDP、ISM、零售、JOLTS、消費者信心、Fed 官員談話…）。
_INDICATORS = [
    (["nonfarm payroll", "non-farm payroll", "nonfarm", "employment situation", "change in nonfarm"], "非農就業人數（NFP）", "高"),
    (["adp employment", "adp nonfarm", "adp "], "ADP 民間就業人數（小非農）", "高"),
    (["initial jobless", "initial claims", "continuing jobless", "continuing claims", "unemployment insurance weekly", "jobless claims"], "初領失業救濟金人數", "高"),
    (["cpi", "consumer price index"], "消費者物價指數（CPI）", "高"),
    (["core pce", "pce price", "personal consumption expenditures price", "personal income and outlays"], "PCE 物價指數（Fed 最看重）", "高"),
    (["ppi", "producer price index"], "生產者物價指數（PPI）", "高"),
    (["fomc economic projections", "fomc press conference", "fomc statement"], "FOMC 聲明／記者會", "高"),
    (["fomc minutes", "fomc meeting minutes"], "FOMC 會議紀要", "中"),
    (["fomc", "federal funds", "interest rate decision", "fed interest rate", "fed funds target"], "FOMC 利率決議（升／降息）", "高"),
    (["gross domestic product", "gdp"], "GDP 國內生產毛額", "高"),
    (["retail sales"], "零售銷售", "高"),
    (["ism manufacturing", "manufacturing pmi"], "ISM 製造業 PMI", "高"),
    (["ism non-manufacturing", "ism services", "services pmi", "non-manufacturing"], "ISM 服務業 PMI", "高"),
    (["unemployment rate"], "失業率", "高"),
    (["average hourly earnings"], "平均時薪", "中"),
    (["durable goods"], "耐用品訂單", "中"),
    (["michigan"], "密西根大學消費者信心", "中"),
    (["jolts", "job openings"], "JOLTS 職位空缺", "中"),
    (["consumer confidence", "cb consumer"], "消費者信心指數", "中"),
    (["housing starts"], "新屋開工", "低"),
    (["building permits"], "營建許可", "低"),
    (["existing home sales"], "成屋銷售", "低"),
    (["new home sales"], "新屋銷售", "低"),
    (["trade balance"], "貿易收支", "低"),
    (["industrial production"], "工業生產", "低"),
    (["factory orders"], "工廠訂單", "低"),
    (["powell", "fed chair", "fed speech", "speaks", "testimony", "fed's "], "Fed 官員談話", "中"),
]
_IMPACT_ZH = {"high": "高", "medium": "中", "low": "低", "holiday": "假日"}


def _match(name: str):
    low = (name or "").lower()
    for kws, zh, imp in _INDICATORS:
        if any(k in low for k in kws):
            return zh, imp
    return None, None


def _num(v):
    if v is None or v == "":
        return None
    try:
        return float(str(v).replace(",", "").replace("%", ""))
    except Exception:
        return None


# ★ 2026-12-01：FMP 經濟日曆是付費端點，免費方案固定回 402（不是暫時性的額度用完）。原本每次刷新都再打一次，
# 健檢一直顯示「來源額度／頻率達上限」並觸發 Telegram 留意通知。收到 402 後不再打 FMP，直接走 FRED。
# 2026-12-27：改成 7 天最多試一次，並記在資料庫（原本只在記憶體，每次重啟都會再試一次）。換了金鑰（可能換方案）就重新試。
_FMP_PLAN_SKIP_SEC = 7 * 86400
_FMP_PLAN_META = "econ_fmp_plan"
_fmp_plan_skip_until = 0.0
_fmp_plan_read = False                       # 這個程序讀過資料庫的紀錄了沒


def _fmp_key_tag(key: str) -> str:
    import hashlib
    return hashlib.sha256(key.encode()).hexdigest()[:12]        # 只存摘要，不存金鑰


def _fmp_plan_blocked(key: str) -> bool:
    global _fmp_plan_skip_until, _fmp_plan_read
    if not _fmp_plan_read:
        try:
            from state_store import store
            r = store.get_meta(_FMP_PLAN_META) or {}
            if r.get("k") == _fmp_key_tag(key):
                _fmp_plan_skip_until = max(_fmp_plan_skip_until, float(r.get("until") or 0))
            _fmp_plan_read = True
        except Exception as e:
            logger.warning(f"econ_calendar 讀取 FMP 方案紀錄失敗：{type(e).__name__}")
    return time.time() < _fmp_plan_skip_until


def _fmp_plan_block(key: str) -> None:
    global _fmp_plan_skip_until
    _fmp_plan_skip_until = time.time() + _FMP_PLAN_SKIP_SEC
    try:
        from state_store import store
        store.set_meta(_FMP_PLAN_META, {"k": _fmp_key_tag(key), "until": round(_fmp_plan_skip_until)})
    except Exception as e:
        logger.warning(f"econ_calendar 寫入 FMP 方案紀錄失敗：{type(e).__name__}")


def _fmp_events(frm: str, to: str):
    """回傳 FMP 美國事件原始列表；金鑰未設或失敗回 None（區分「沒來源」與「來源回空」）。"""
    key = _fmp_key()
    if not key or _fmp_plan_blocked(key):
        return None
    try:
        r = requests.get(FMP_URL, params={"from": frm, "to": to, "apikey": key}, headers=_HEADERS, timeout=12)
        if r.status_code == 402:
            _fmp_plan_block(key)
            logger.info("econ_calendar FMP HTTP 402（付費端點，目前方案不含），7 天內改用 FRED，不再重試")
            return None
        if r.status_code != 200:
            logger.warning(f"econ_calendar FMP HTTP {r.status_code}")
            return None
        rows = r.json()
        if not isinstance(rows, list):
            logger.warning(f"econ_calendar FMP 非預期回應：{str(rows)[:120]}")
            return None
        return rows
    except Exception as e:
        logger.warning(f"econ_calendar FMP: {e}")
        return None


def _fred_get(url, **k):
    """FRED 一律走這裡：連續 3 次沒有回應就先停 3 分鐘，不再一個數列一個數列各等 12 秒（12/29 日誌）；停的時候和抓取失敗走同一條路。"""
    from engine import client
    try:
        res = client.twice(lambda: client.guarded(requests.get, url, **k), url)
    except Exception:
        _tally(False)
        raise
    _tally(getattr(res, "status_code", 200) == 200)
    return res


_TALLY = [0, 0]                         # [有正常回應, 沒有]：一輪的差額用來判斷 FRED 這輪通不通（告警用）
_TALLY_LOCK = threading.Lock()


def _tally(ok: bool) -> None:
    with _TALLY_LOCK:
        _TALLY[0 if ok else 1] += 1


def _fail_log(what: str, e: Exception) -> None:
    """停手中不逐項寫警告（12/30：一次停手寫了十幾行一樣的）；真的送出去才失敗的照寫。"""
    from engine import client
    (logger.debug if isinstance(e, client.Stopped) else logger.warning)(f"econ_calendar {what}: {type(e).__name__}: {e}")


_RELDATES_GOOD_SEC = 21 * 86400     # 單一發布的排程抓不到時，沿用最近一次成功結果的期限（官方預排的日期；畫面標出是哪天取得的）。12/30 由 3 天放寬
_RELDATES_FRESH_SEC = 20 * 3600     # 12/30：排程一天問一次就夠（原本每 30 分鐘把十幾個發布全部重問）
_RELDATES_MARGIN = 2                # 多問兩天，隔天時間窗往後移時不缺最後一天
_FRED_WORKERS = 2                   # 同時最多送幾個請求給 FRED


_SCHED_META = "econ_fred_sched"     # 發布排程與「數列屬於哪個發布」留一份在資料庫：重啟時剛好 FRED 沒回應，日期不會整批消失


def _sched_load() -> None:
    """重啟後第一次用到時讀回（只讀一次）；仍受沿用期限限制，數值不在這裡。"""
    if _cache.get("sched_read"):
        return
    _cache["sched_read"] = True
    try:
        from state_store import store
        g = store.get_meta(_SCHED_META) or {}
        good, rid = _cache.setdefault("reldates", {}), _cache.setdefault("rid", {})
        for k, v in (g.get("rel") or {}).items():
            good.setdefault(int(k), (float(v[0]), v[1], v[2], [tuple(x) for x in v[3]]))
        for k, v in (g.get("rid") or {}).items():
            rid.setdefault(k, (float(v[0]), int(v[1])))
    except Exception as e:
        logger.warning(f"econ_calendar 讀取發布排程備份失敗：{type(e).__name__}")


def _sched_save() -> None:
    try:
        from state_store import store
        store.set_meta(_SCHED_META, {"rel": {str(k): list(v) for k, v in (_cache.get("reldates") or {}).items()},
                                     "rid": {k: list(v) for k, v in (_cache.get("rid") or {}).items()}})
    except Exception as e:
        logger.warning(f"econ_calendar 發布排程備份失敗：{type(e).__name__}")


def _fred_release_dates_one(key: str, rid, frm: str, to: str):
    """單一發布（release_id）在 frm～to 的官方發布日，回傳 [(date, rid, name)]；失敗回 None。"""
    r = _fred_get(FRED_RELEASE_DATES_URL, params={
        "api_key": key, "file_type": "json", "release_id": rid, "sort_order": "asc",
        "include_release_dates_with_no_data": "true",
        "realtime_start": frm, "realtime_end": to, "limit": 1000,
    }, headers=_HEADERS, timeout=(5, 10))
    if r.status_code != 200:
        logger.warning(f"econ_calendar FRED release/dates {rid} HTTP {r.status_code}")
        return None
    j = r.json()
    if not isinstance(j, dict) or not isinstance(j.get("release_dates"), list):   # 缺欄位也算失敗，不拿空結果蓋掉上次成功的排程
        logger.warning(f"econ_calendar FRED release/dates {rid} 非預期回應：{str(j)[:120]}")
        return None
    out = []
    for d in (j.get("release_dates") or []):
        if not isinstance(d, dict):
            continue
        ds = d.get("date")
        if d.get("release_id") not in (None, rid):
            continue                               # 只收要求的這個發布
        if ds and frm <= ds <= to:
            out.append((ds, rid, d.get("release_name") or ""))
    return out


def _fred_future_releases(frm: str, to: str, rids=None):
    """FRED 官方發布排程，回傳 [(date_str, release_id, release_name)]；未設金鑰回 []，全部抓取失敗回 None
    （12/06：分開「來源回空」與「來源失敗」，部分成功時才知道要沿用哪個來源的上一份成功快照）。
    ★ 2026-12-17：改成「只問白名單內的每個發布」（fred/release/dates，每個幾十筆、並行），不再一次抓全部發布。
    12/16 時間窗加寬到 63 天後，全部發布的 releases/dates 每次都超過 12 秒逾時（12/16 20:32 起整個美國日曆空白，
    站主 12/17 發現初領失業金沒列出）。單一發布抓不到時，沿用它最近一次成功的排程（官方預排、不是數值）。
    ★ 2026-12-30：每個發布 20 小時內問過就不再問。"""
    key = _fred_key()
    if not key:
        return []
    rids = sorted({r for r in (rids if rids is not None else _FRED_RELEASE_WL) if r})
    if not rids:
        return []
    _sched_load()
    good = _cache.setdefault("reldates", {})       # rid -> (抓取時間, frm, to, rows)
    from concurrent.futures import ThreadPoolExecutor

    ask_to = (datetime.strptime(to, "%Y-%m-%d") + timedelta(days=_RELDATES_MARGIN)).strftime("%Y-%m-%d")

    def one(rid):
        try:
            return rid, _fred_release_dates_one(key, rid, frm, ask_to)
        except Exception as e:
            _fail_log(f"FRED release/dates {rid}", e)
            return rid, None

    out, ok, stale, ask = [], 0, [], []
    for rid in rids:
        hit = good.get(rid)
        if hit and time.time() - hit[0] < _RELDATES_FRESH_SEC and hit[1] <= frm and to <= hit[2]:
            ok += 1
            out.extend(x for x in hit[3] if frm <= x[0] <= to)
        else:
            ask.append(rid)
    results = []
    if ask:
        with ThreadPoolExecutor(max_workers=min(_FRED_WORKERS, len(ask))) as ex:
            results = list(ex.map(one, ask))
    new = 0
    for rid, rows in results:
        if rows is not None:
            ok += 1
            new += 1
            good[rid] = (time.time(), frm, ask_to, rows)
            out.extend(x for x in rows if x[0] <= to)
            continue
        hit = good.get(rid)
        if hit and time.time() - hit[0] <= _RELDATES_GOOD_SEC:
            stale.append(rid)
            out.extend(x for x in hit[3] if frm <= x[0] <= to)
    _cache["reldates_stale_at"] = min(good[r][0] for r in stale) if stale else None   # 畫面註明沿用幾點取得的排程
    if stale:
        logger.warning(f"econ_calendar FRED 發布排程 {stale} 本輪抓取失敗，沿用最近一次成功的官方排程")
    if new:
        _sched_save()
    if not ok and not stale:
        return None
    return sorted(out)


def _fred_series_release(series_id: str):
    """問 FRED「某數列屬於哪個 release」，回傳 release_id(int) 或 None（權威、零猜測）。"""
    key = _fred_key()
    if not key:
        return None
    try:
        r = _fred_get(FRED_SERIES_RELEASE_URL, params={
            "series_id": series_id, "api_key": key, "file_type": "json",
        }, headers=_HEADERS, timeout=12)
        if r.status_code != 200:
            logger.warning(f"econ_calendar FRED series/release {series_id} HTTP {r.status_code}")
            return None
        rels = r.json().get("releases") or []
        return rels[0].get("id") if rels else None
    except Exception as e:
        _fail_log(f"FRED series/release {series_id}", e)
        return None


_OBS_FAIL = threading.local()          # 本執行緒這一輪觀測值查詢失敗的數列（_fetch_fresh 設定與讀取）


def _obs_fail_note(series_id: str) -> None:
    s = getattr(_OBS_FAIL, "s", None)
    if s is not None:
        s.add(series_id)                     # 12/06：查詢失敗與「成功但沒有資料」分開記


def _fred_obs_latest(series_id: str, units: str = "lin", n: int = 4):
    """FRED series/observations 最新 n 筆（新→舊），回傳 [(date, value)]；缺值(".")略過。
    units 交給 FRED 換算（chg/pc1/pch…），確保數字＝市場公佈口徑，不由本程式自算。"""
    key = _fred_key()
    if not key:
        return []
    try:
        r = _fred_get(FRED_OBS_URL, params={
            "series_id": series_id, "api_key": key, "file_type": "json",
            "units": units, "sort_order": "desc", "limit": n,
        }, headers=_HEADERS, timeout=12)
        if r.status_code != 200:
            logger.warning(f"econ_calendar FRED obs {series_id} HTTP {r.status_code}")
            _obs_fail_note(series_id)
            return []
        out = []
        for o in (r.json().get("observations") or []):
            v = _num(o.get("value"))
            if v is not None:
                out.append((o.get("date"), v))
        return out
    except Exception as e:
        _fail_log(f"FRED obs {series_id}", e)
        _obs_fail_note(series_id)
        return []


def _hot_window(now_utc=None) -> bool:
    """★ 2026-11-06：是否處於美國數據密集公布時段（平日美東 08:25–10:45，涵蓋 08:30 的
    初領失業金/CPI/NFP 與 10:00 的 ISM 等）。此時段快取大幅縮短，讓公布當下的錯值/初值能在
    1–2 分鐘內被校正，而不是被 1 小時快取鎖住。"""
    try:
        et = (now_utc or datetime.now(_UTC)).astimezone(pytz.timezone("America/New_York"))
        if et.weekday() >= 5:
            return False
        mins = et.hour * 60 + et.minute
        return 8 * 60 + 25 <= mins <= 10 * 60 + 45
    except Exception:
        return False


def _is_released(e: dict, today: str) -> bool:
    """★ 2026-11-29 資料源備援總檢查 A6：事件是否已公佈。原本只比日期（台北當天 00:00 起就算已公佈），
    美國數據多在台北晚上 20:30／21:30 才發布，白天整天會把上一期數值當成本期公佈值。
    有實際發布時刻（dt 為含時間的 ISO）就以該時刻判斷；只有日期者保守等到隔天才算已公佈。"""
    dt = str(e.get("dt") or "")
    if "T" in dt:
        try:
            d = datetime.fromisoformat(dt)
            if d.tzinfo is None:
                d = d.replace(tzinfo=timezone.utc)
            return datetime.now(timezone.utc) >= d
        except Exception:
            pass
    return str(e.get("date") or "") < today


def _release_id_cached(series_id: str):
    """數列所屬 release_id：問到一次就一直沿用（數列屬於哪個發布不會變，12/30 起不再每天重問）；問不到不快取。"""
    _sched_load()
    hit = (_cache.get("rid") or {}).get(series_id)
    if hit:
        return hit[1]
    rid = _fred_series_release(series_id)
    if rid:
        _cache.setdefault("rid", {})[series_id] = (time.time(), rid)
    return rid


def _recent_ttl(asof: str) -> int:
    """近兩天的版本還可能變，記住多久：今天（美東）的在公布時段 1 分鐘、其他時間 15 分鐘；昨天的 1 小時。"""
    if asof >= datetime.now(_ET).strftime("%Y-%m-%d"):
        return 60 if _hot_window() else 900
    return 3600


def _recent_get(ck):
    h = _cache.setdefault("recent", {}).get(ck)
    return h[1:] if h and time.time() - h[0] < _recent_ttl(ck[2]) else None


def _recent_put(ck, v) -> None:
    c = _cache.setdefault("recent", {})
    for k in [k for k, h in list(c.items()) if time.time() - h[0] > 3 * 86400]:
        c.pop(k, None)
    c[ck] = (time.time(), v)


# 已過去日期的歷史版本不會再變：記在 _cache["vintage"]，不重抓（上限 2000 筆，超過就清空重來）
_VINTAGE_MAX = 2000


def _fred_obs_asof(series_id: str, units: str, asof: str, n: int = 3):
    """FRED 數列在 asof（美東日期）那天的版本：最新 n 筆（新→舊）[(觀測日, 值)]。
    抓取失敗回 None（與「成功但沒有資料」的 [] 分開）。asof 早於美東今天的結果會記住。"""
    ck = (series_id, units, asof, n)
    vc = _cache.setdefault("vintage", {})
    if ck in vc:
        return vc[ck]
    hit = _recent_get(ck)
    if hit:
        return hit[0]
    key = _fred_key()
    if not key:
        return []
    try:
        r = _fred_get(FRED_OBS_URL, params={
            "series_id": series_id, "api_key": key, "file_type": "json",
            "units": units, "sort_order": "desc", "limit": n,
            "realtime_start": asof, "realtime_end": asof,
        }, headers=_HEADERS, timeout=12)
        if r.status_code != 200:
            logger.warning(f"econ_calendar FRED obs {series_id}@{asof} HTTP {r.status_code}")
            return None
        out = []
        for o in (r.json().get("observations") or []):
            v = _num(o.get("value"))
            if v is not None and o.get("date"):
                out.append((str(o.get("date"))[:10], v))
    except Exception as e:
        _fail_log(f"FRED obs {series_id}@{asof}", e)
        return None
    if _vintage_settled(asof):
        if len(vc) >= _VINTAGE_MAX:
            vc.clear()
        vc[ck] = out
    else:
        _recent_put(ck, out)
    return out


def _vintage_settled(asof: str) -> bool:
    """這個日期的版本可以記住了嗎：只記兩天以前的（FRED 入庫偶有延遲、日期回填，近兩天的結果每次重抓）。"""
    return asof < (datetime.now(_ET) - timedelta(days=2)).strftime("%Y-%m-%d")


FRED_VINTAGES_URL = "https://api.stlouisfed.org/fred/series/vintagedates"


def _fred_has_vintage(series_id: str, day: str):
    """FRED 這個數列在 day 那天有沒有新版本（官方發布日）。True／False；查詢失敗回 None。"""
    ck = ("vdate", series_id, day)
    vc = _cache.setdefault("vintage", {})
    if ck in vc:
        return vc[ck]
    hit = _recent_get(ck)
    if hit:
        return hit[0]
    key = _fred_key()
    if not key:
        return None
    try:
        r = _fred_get(FRED_VINTAGES_URL, params={
            "series_id": series_id, "api_key": key, "file_type": "json",
            "realtime_start": day, "realtime_end": day,
        }, headers=_HEADERS, timeout=12)
        if r.status_code != 200:
            return None
        got = day in [str(x)[:10] for x in (r.json().get("vintage_dates") or [])]
    except Exception as e:
        _fail_log(f"FRED vintagedates {series_id}@{day}", e)
        return None
    if _vintage_settled(day):
        vc[ck] = got
    else:
        _recent_put(ck, got)
    return got


_LATEST_TTL = 12 * 3600


def _obs_latest_cached(series_id: str, units: str, last_release: float):
    """最近一筆（給未來事件的前值）。12 小時問一次；這個數列剛公布過的一天內改 30 分鐘，免得記住公布前的舊值。"""
    c = _cache.setdefault("latest", {})
    h = c.get((series_id, units))
    ttl = 1800 if last_release and time.time() - last_release < 86400 else _LATEST_TTL
    if h and time.time() - h[0] < ttl and h[0] >= last_release:
        return h[1]
    obs = _fred_obs_latest(series_id, units)
    if obs:
        c[(series_id, units)] = (time.time(), obs)
    return obs


def _us_release_date(e: dict) -> str:
    """事件的美國發布日（美東日期；FRED 歷史版本以美東日期為準）。"""
    dt = str(e.get("dt") or "")
    if "T" in dt:
        try:
            d = datetime.fromisoformat(dt)
            if d.tzinfo is None:
                d = d.replace(tzinfo=_UTC)
            return d.astimezone(_ET).strftime("%Y-%m-%d")
        except Exception:
            pass
    return str(e.get("date") or "")[:10]


def _vintage_pair_dates(rel_date: str):
    d = datetime.strptime(rel_date[:10], "%Y-%m-%d")
    return rel_date[:10], (d - timedelta(days=1)).strftime("%Y-%m-%d")


def _fred_release_values(series_id: str, units: str, rel_date: str, vin: dict = None):
    """已公布事件的公佈值／前值（FRED 歷史版本）。回傳 (狀態, 公佈值, 前值)：
      "in"      FRED 已納入本期：公佈值＝公布日版本的最新一筆（首次公布值，不是日後修正值），
                前值＝同一版本的上一期（市場公布時引用的「修正後前值」）；同一期的再次估計（如 GDP
                第二次估計）前值＝公布前一天版本的同一期數值。
      "pending" FRED 尚未納入（公布日版本與前一天相同）：公佈值留空，前值＝公布前最後一筆。
      "fail"    查詢失敗（不補任何值）。
    vin：本輪預先平行抓好的 {(series_id, units, 日期): 結果}。"""
    try:
        d_rel, d_pre = _vintage_pair_dates(rel_date)
    except Exception:
        return "fail", None, None
    get = (lambda d: vin[(series_id, units, d)]) if vin is not None else (lambda d: _fred_obs_asof(series_id, units, d))
    a, b = get(d_rel), get(d_pre)
    if a is None or b is None:
        return "fail", None, None
    if not a:
        return "pending", None, (b[0][1] if b else None)
    if not b or a[0][0] > b[0][0]:
        return "in", a[0][1], (a[1][1] if len(a) > 1 else None)
    if a[0][0] == b[0][0] and a[0][1] != b[0][1]:
        return "in", a[0][1], b[0][1]
    if a[0][0] == b[0][0]:
        # 同一期、數值也沒變：可能是尚未入庫，也可能是再次估計剛好與前次相同（如 GDP 第二次估計）→ 問 FRED 那天有沒有新版本
        if _fred_has_vintage(series_id, d_rel):
            return "in", a[0][1], b[0][1]
    return "pending", None, b[0][1]


_SRC_SNAP_MAX_AGE = 12 * 3600      # 超過 12 小時的快照只補「當時就已公布」的數字（日期另可沿用，見 _last_good）
_SRC_LABEL = {"fmp": "FMP", "fred": "FRED"}


_SNAP_LOCK = threading.Lock()          # 記憶體裡的各來源快照：讀－改－寫在鎖內完成，並行刷新不互相蓋掉
_SNAP_META = "econ_src_good:"           # 每個來源一個資料庫鍵（econ_src_good:fmp／econ_src_good:fred），互不覆蓋
_SNAP_DROP = ("_src", "_fred_set", "_fmp_vals", "stale", "stale_from", "stale_fields")


def _load_source_snapshots() -> dict:
    snaps = _cache.get("src_good")
    if snaps is None:
        snaps = {}
        try:                                    # 重啟後記憶體清空 → 讀資料庫存的各來源快照
            from state_store import store
            for k in _SRC_LABEL:
                g = store.get_meta(_SNAP_META + k)
                if isinstance(g, dict) and isinstance(g.get("events"), list):
                    snaps[k] = g
        except Exception:
            pass
        with _SNAP_LOCK:
            if _cache.get("src_good") is None:
                _cache["src_good"] = snaps
            snaps = _cache["src_good"]
    return snaps


def _snapshot_for(src: str):
    """某來源可用的最新快照：記憶體與資料庫取較新的（別的實例可能剛存了更新的一份）。只在有來源失敗時才讀。"""
    best = (_load_source_snapshots() or {}).get(src)
    try:
        from state_store import store
        g = store.get_meta(_SNAP_META + src)
        if isinstance(g, dict) and isinstance(g.get("events"), list) and _snap_at(g) > _snap_at(best):
            best = g
    except Exception:
        pass
    return best or {}


def _snap_at(sn) -> float:
    try:
        return float((sn or {}).get("at") or 0)
    except (TypeError, ValueError, AttributeError):
        return 0.0


def _save_source_snapshots(now_snaps: dict):
    """各來源分開存；以資料庫條件式寫入（比較與寫入同一個 SQL）只在本機這份較新時寫，
    多實例並行時不讓較舊的覆蓋較新的。寫不進去（別的實例已有更新的一份）就改用資料庫那份。"""
    _load_source_snapshots()
    t = time.time()
    done = {}
    for k, evs in now_snaps.items():
        rec = {"at": t, "events": evs}
        try:
            from state_store import store
            if store.set_meta_if_newer(_SNAP_META + k, rec, t):
                done[k] = rec
            else:
                cur = store.get_meta(_SNAP_META + k)
                done[k] = cur if (isinstance(cur, dict) and isinstance(cur.get("events"), list)
                                  and _snap_at(cur) > t) else rec
        except Exception:
            done[k] = rec
    with _SNAP_LOCK:                            # 依來源、依時間併進目前的記憶體快照（不整份覆寫別人剛寫的）
        snaps = dict(_cache.get("src_good") or {})
        for k, rec in done.items():
            if _snap_at(rec) >= _snap_at(snaps.get(k)):
                snaps[k] = rec
        _cache["src_good"] = snaps


def _clean_ev(e: dict) -> dict:
    return {k: v for k, v in e.items() if k not in _SNAP_DROP}


def _build_source_snapshots(events: list, sources: dict) -> dict:
    """本輪各成功來源自己的那一份：FMP＝它列的事件與它給的原始數值；
    FRED＝它列的事件，以及 FMP 事件裡由 FRED 官方資料庫填入的欄位（其餘數值留空）。"""
    out = {}
    for k in ("fmp", "fred"):
        if not sources.get(k):
            continue
        lst = []
        for e in events:
            if e.get("_src") == k:
                c = _clean_ev(e)
                if k == "fmp" and isinstance(e.get("_fmp_vals"), dict):
                    c.update(e["_fmp_vals"])                 # FMP 自己給的值（本輪可能已被 FRED 官方值覆蓋）
                    c["source"], c["unit"] = "FMP", ""
                lst.append(c)
            elif k == "fred" and e.get("_fred_set"):
                c = _clean_ev(e)
                for f in ("prev", "estimate", "actual"):
                    if f not in e["_fred_set"]:
                        c[f] = None
                lst.append(c)
        out[k] = lst
    return out


def _merge_source_snapshots(events: list, failed: set, frm: str, to: str) -> dict:
    """把失敗來源的上一份成功快照併回本輪結果（就地修改 events）：只對「本輪也有的同一事件」補這次缺的欄位，
    不把本輪沒有的事件整筆加回（Codex 第 3 輪）。回傳 {來源: 快照時間}（有實際補回才列）。"""
    out = {}
    by_key = {(e.get("date"), str(e.get("zh") or "").lower()): e for e in events}
    for src in sorted(failed):
        sn = _snapshot_for(src)
        at = _snap_at(sn)
        if not at or time.time() - at > _RELDATES_GOOD_SEC:
            continue
        old = time.time() - at > _SRC_SNAP_MAX_AGE
        tag = {"source": _SRC_LABEL.get(src, src), "at": at}
        used = False
        for ev in sn.get("events") or []:
            if not isinstance(ev, dict):
                continue
            ds = str(ev.get("date") or "")
            if not (frm <= ds <= to):
                continue                              # 已不在本次時間窗內的舊事件不補回
            if old and ev.get("actual") is None:
                continue                              # 12/30：超過 12 小時只補已經公布的數字（公布過就不會變），前值可能已有新的
            key = (ds, str(ev.get("zh") or "").lower())
            cur = by_key.get(key)
            if cur is not None:
                if cur.get("unit") and cur.get("unit") != (ev.get("unit") or ""):
                    continue                          # 12/16：單位不同（如 FMP 百萬 vs FRED 千人）不互補，免得數字差千倍
                filled = [f for f in ("prev", "estimate", "actual") if cur.get(f) is None and ev.get(f) is not None]
                for f in filled:
                    cur[f] = ev[f]
                if filled:
                    if not cur.get("unit") and ev.get("unit"):
                        cur["unit"] = ev["unit"]
                    cur["stale_fields"] = sorted(set(cur.get("stale_fields") or []) | set(filled))
                    cur["stale_from"] = tag
                    used = True
        if used:
            out[src] = at
            logger.warning(f"econ_calendar：{_SRC_LABEL.get(src, src)} 本輪抓取失敗，沿用 {datetime.fromtimestamp(at, _TPE):%m/%d %H:%M} 的快照補回")
    return out


def _fred_mark(e: dict, fields) -> None:
    """記下這次由 FRED 官方資料庫填入的欄位（存 FRED 快照用）。"""
    e.setdefault("_fred_set", set()).update(fields)


def _last_good(good: dict, at: float, frm: str) -> dict:
    """來源全部抓不到時沿用的那一份，每筆都註明是幾點取得的。12 小時內整份照用；
    12 小時～21 天只沿用官方排定的公布日期與已經公布的數字，還沒公布的項目不帶前值（中間可能已有新數字）。
    12/30：FRED 從 12/29 16:45 起連不上，滿 12 小時後整份日程變成空白。"""
    old = time.time() - at >= _SRC_SNAP_MAX_AGE
    evs = []
    for e in good.get("events") or []:
        if str(e.get("date") or "") < frm:
            continue
        c = dict(e)
        if old and c.get("actual") is None:
            c["prev"] = c["estimate"] = None
        c.setdefault("stale_from", {"source": str(c.get("source") or ""), "at": at})
        evs.append(c)
    return dict(good, events=evs, stale=True)


def _kept_values():
    """上次成功時已經公布的數字：{(日期, 事件名): 事件}, 取得時間。"""
    sn = (_load_source_snapshots() or {}).get("fred") or {}
    return {(str(e.get("date")), e.get("zh")): e for e in sn.get("events") or [] if isinstance(e, dict) and e.get("actual") is not None}, _snap_at(sn)


def _kept_until(at: float) -> str:
    """公布日早於這一天的，在 at 那次抓取時版本已經確定（和 _vintage_settled 同一個標準）。"""
    return (datetime.fromtimestamp(at, _ET) - timedelta(days=2)).strftime("%Y-%m-%d")


def _sched_cover() -> dict:
    """手上 FRED 排程（含沿用的）逐項涵蓋到哪一天：{事件名: 日期}。沒有問到排程的項目不在裡面。"""
    zh_of = {rid: {v[0]} | {z for z, _i in _FRED_RELEASE_EXTRA.get(rid, [])} for rid, v in _FRED_RELEASE_WL.items()}
    for zh, (sid, _u, _ul) in _FRED_SERIES.items():
        hit = (_cache.get("rid") or {}).get(sid)
        if hit:
            zh_of.setdefault(hit[1], set()).add(zh)
    return {zh: h[2] for rid, h in (_cache.get("reldates") or {}).items() if time.time() - h[0] <= _RELDATES_GOOD_SEC for zh in zh_of.get(rid, ())}


def _covered(events: list, good_to: str) -> dict:
    """FRED 有列出日期的事件，涵蓋到 good_to；完全沒列到的不算涵蓋。"""
    return {e["zh"]: good_to for e in events if e.get("zh") and str(e.get("source") or "").startswith("FRED")}


def _missing_values(events: list) -> list:
    """已經公布 3 小時以上、3 天以內，卻到現在還沒有公布值的事件名稱（各個官方來源都試過了）。"""
    now, out = datetime.now(timezone.utc), []
    for e in events:
        if e.get("zh") not in _FRED_SERIES or e.get("actual") is not None:
            continue
        try:
            t = datetime.fromisoformat(str(e.get("dt")))
            age = now - (t if t.tzinfo else t.replace(tzinfo=timezone.utc))
        except ValueError:
            continue
        if timedelta(hours=3) <= age <= timedelta(days=3):
            out.append(e["zh"])
    return sorted(set(out))


def _watch(out: dict, up: int, down: int) -> None:
    """12/31 站主：FRED 沒回應、但其他官方來源已補上時不用通知；真的有已公布而拿不到的數字，或整份日曆拿不到，才算一次失敗。
    這輪沒有送請求就不算。FRED 通不通另外看抓取監控。"""
    if not _fred_key() or not (up or down):
        return
    try:
        import source_watch
        miss = [] if up else _missing_values(out.get("events") or [])
        bad = "日期與數字都沒有取得" if not up and not out.get("events") else "還沒有取得：" + "、".join(miss[:5]) if miss else ""
        source_watch.outcome("econ_us", not bad, bad)
    except Exception:
        pass


def _add_official(events: list, frm: str, to: str, covered: dict) -> int:
    """FRED 沒給的日期，用官方年度日程補（us_schedule：勞工部、商務部、聯準會；沒有初領失業金、JOLTS、ADP）。
    covered：{事件名: FRED 的日期涵蓋到哪一天}，涵蓋期間內以 FRED 為準，不重複加。"""
    import us_schedule as us
    have, n = {(str(e.get("date")), e.get("zh")) for e in events}, 0
    imp = {**{zh: i for zh, i in _FRED_RELEASE_WL.values()}, **{zh: i for v in _FRED_RELEASE_EXTRA.values() for zh, i in v}}
    for zh, rel in us.ECON.items():
        for ds in us.dates(rel):
            u, t = _et_release(ds, *_RELEASE_TIME_ET[zh])
            day = t.strftime("%Y-%m-%d")
            if not (frm <= day <= to) or day <= covered.get(zh, "") or (day, zh) in have:
                continue
            hh, mm = _RELEASE_TIME_ET[zh]
            events.append({"dt": u.isoformat(), "date": day, "time": t.strftime("%H:%M"), "weekday": "一二三四五六日"[t.weekday()],
                           "event": zh, "zh": zh, "importance": imp.get(zh) or _FRED_SERIES_IMP.get(zh, "高"), "prev": None, "estimate": None,
                           "actual": None, "unit": "", "source": us.NAME, "time_et": f"{hh:02d}:{mm:02d} ET", "official_date": True})
            n += 1
    return n


def _official_values(events: list) -> int:
    """FRED 沒有回應時，前值與公佈值改用原始發布機關的數字（勞工統計局、經濟分析局、普查局、聯準會；財經日曆的排程已經抓好，
    這裡不另外送請求）。單位換回本頁的口徑；來源寫實際的機關。ADP 沒有機關備援，照實留空。"""
    try:
        import calendar_macro as cm
        import calendar_store
        from calendar_sources import _ECON
        calendar_store.load()
        rows = {(r["k"], r["d"]): r for r in cm._us_rows()}
    except Exception as e:
        logger.warning(f"econ_calendar 讀取原始機關數值失敗：{type(e).__name__}")
        return 0
    n, today, ahead = 0, datetime.now(_TPE).strftime("%Y-%m-%d"), set()
    for e in sorted(events, key=lambda x: str(x.get("date"))):
        spec, m = _FRED_SERIES.get(e.get("zh")), _ECON.get(e.get("zh"))
        if not spec or not m or e.get("actual") is not None or str(e.get("source") or "").startswith("FMP"):
            continue                                     # FMP 的同名事件口徑可能不同，不混填
        released = _is_released(e, today)
        if not released:
            if m[0] in ahead:
                continue                                 # 前值只補最近一次還沒公布的
            ahead.add(m[0])
            if e.get("prev") is not None:
                continue
        r = rows.get((m[0], e["date"]))
        if not r or not r.get("p") or not cm.points(m[0]):
            continue
        nd = min((d for (k, d), x in rows.items() if k == m[0] and x.get("p") == r["p"] and d > e["date"]), default=None)
        v = cm.values(m[0], r["p"], e["date"], nd)
        got = {"prev": v["prev"], "actual": v["actual"] if released else None}
        if got["actual"] is None and (got["prev"] is None or e.get("prev") is not None):
            continue
        for f, x in got.items():
            if x is not None:
                e[f] = round(x / m[1], 4)
        e["unit"], e["source"], e["official_value"] = spec[2], cm._vsrc(m[0], "us_sched")["name"], True
        e.pop("stale_fields", None)
        n += 1
    return n


def _cache_age_ok():
    """回傳 (快取內容, 是否仍在有效期內)；沒有快取回 (None, False)。"""
    c = _cache.get("econ")
    if not c:
        return None, False
    # 成功結果快取 1 小時；但在美國數據公布密集時段（_hot_window）縮短為 90 秒，讓公布當下
    # 的錯值/初值能在 1–2 分鐘內被校正，而非被 1 小時快取鎖住（過去「過一段時間才恢復正確」之因）。
    # 來源全部失敗（no_source）只快取 2 分鐘，避免一次逾時就整小時沒資料。
    ok = c[1].get("status") == "ok"
    ttl = (90 if _hot_window() else _TTL) if ok else _FAIL_TTL
    if ok and (c[1].get("stale_sources") or c[1].get("stale")):
        ttl = min(ttl, 600)                      # 有來源沿用舊快照：10 分鐘後再試，不鎖一整小時
    return c, time.time() - c[0] < ttl


def _refresh_in_background(days_back: int, days_ahead: int):
    """背景重抓一次；已有一次在抓（含排程預熱）就不再開。"""
    if not _fetch_lock.acquire(blocking=False):
        return

    def run():
        try:
            if not _cache_age_ok()[1]:               # 等到鎖之前別人已抓好就不再抓
                _fetch_fresh(days_back, days_ahead)
        except Exception as e:
            logger.warning(f"econ_calendar 背景更新失敗：{e}")
        finally:
            _fetch_lock.release()

    try:
        threading.Thread(target=run, name="econ-refresh", daemon=True).start()
    except Exception:
        _fetch_lock.release()


def fetch_economic_calendar(days_back: int = _DAYS_BACK, days_ahead: int = _DAYS_AHEAD, force: bool = False) -> dict:
    """彙整未來美國財經事件。回傳 {events, status, sources, window, at}。
    events 每筆：{dt(UTC iso), date, time, weekday, event, zh, importance(高/中/低),
    prev, estimate, actual, unit, source}。prev/actual 可由 FRED 官方資料庫免費補上（帶 unit 單位），
    estimate（市場共識）無免費來源恆為 None。
    2026-12-05：同時進來的請求只抓一次；非公布時段成功資料剛過期（_SWR_GRACE 內）先回上一份、背景更新。"""
    if not force:
        c, fresh = _cache_age_ok()
        if fresh:
            return c[1]
        # 美國數據公布時段（_hot_window）不先回舊資料：公布值與初值校正正在變動，寧可當場抓（同時只抓一次）
        if (c and c[1].get("status") == "ok" and (days_back, days_ahead) == (_DAYS_BACK, _DAYS_AHEAD) and not _hot_window()
                and time.time() - c[0] < _TTL + _SWR_GRACE):
            _refresh_in_background(days_back, days_ahead)
            return c[1]
    got = _fetch_lock.acquire(timeout=45)            # 最多等 45 秒（與 data_fetcher._sf_hold 同）；逾時就自己抓，不回舊資料
    try:
        if not force:
            c, fresh = _cache_age_ok()               # 等鎖期間別人已抓好 → 直接用
            if fresh:
                return c[1]
        return _fetch_fresh(days_back, days_ahead)
    finally:
        if got:
            _fetch_lock.release()


def _fetch_fresh(days_back: int, days_ahead: int) -> dict:
    now_utc = datetime.now(_UTC)
    frm = (now_utc - timedelta(days=days_back)).strftime("%Y-%m-%d")
    to = (now_utc + timedelta(days=days_ahead)).strftime("%Y-%m-%d")
    sources = {"fmp": False, "fred": False}
    tally0 = tuple(_TALLY)
    events = []
    seen = set()

    # 1) 主來源 FMP（含前值/預測值/公佈值/重要度）
    fmp_rows = _fmp_events(frm, to)
    if fmp_rows is not None:
        sources["fmp"] = True
        for row in fmp_rows:
            try:
                country = str(row.get("country") or "").upper()
                if country not in ("US", "USA", "UNITED STATES"):
                    continue
                raw = str(row.get("date") or "")          # FMP：UTC 時間 "YYYY-MM-DD HH:MM:SS"
                try:
                    d_utc = datetime.strptime(raw, "%Y-%m-%d %H:%M:%S").replace(tzinfo=_UTC)
                except Exception:
                    try:
                        d_utc = datetime.strptime(raw[:10], "%Y-%m-%d").replace(tzinfo=_UTC)
                    except Exception:
                        continue
                d_tpe = d_utc.astimezone(_TPE)
                ev = str(row.get("event") or "").strip()
                zh, imp_m = _match(ev)
                imp = _IMPACT_ZH.get(str(row.get("impact") or "").lower()) or imp_m or "低"
                key = (d_tpe.strftime("%Y-%m-%d"), (zh or ev).lower())
                if key in seen:
                    continue
                seen.add(key)
                events.append({
                    "_src": "fmp",
                    "dt": d_utc.isoformat(),
                    "date": d_tpe.strftime("%Y-%m-%d"),
                    "time": d_tpe.strftime("%H:%M"),
                    "weekday": "一二三四五六日"[d_tpe.weekday()],
                    "event": ev, "zh": zh or ev, "importance": imp,
                    "prev": _num(row.get("previous")),
                    "estimate": _num(row.get("estimate")),
                    "actual": _num(row.get("actual")),
                    "unit": "",
                    "source": "FMP",
                })
                events[-1]["_fmp_vals"] = {f: events[-1][f] for f in ("prev", "estimate", "actual")}
            except Exception as e:
                logger.warning(f"econ_calendar 解析 FMP 筆失敗：{e}")
                continue

    # 2) FRED 官方發布排程：只在「真正排程公布」的那天列出。用 release_id 白名單精準比對，
    #    不再用寬鬆關鍵字（避免每日資料如 Federal Funds Data 被誤判成 FOMC 天天出現）。
    #    白名單＝已查證的靜態三項 ＋ 向 FRED 問出 _FRED_SERIES 各數列所屬 release（權威）。
    wl = dict(_FRED_RELEASE_WL)                          # release_id -> (zh, importance)
    extra = {k: list(v) for k, v in _FRED_RELEASE_EXTRA.items()}
    if _fred_key():
        known = {v[0] for v in wl.values()} | {zh for lst in _FRED_RELEASE_EXTRA.values() for zh, _i in lst}
        for zh, (sid, _u, _ul) in _FRED_SERIES.items():
            if zh in known:
                continue                                 # 已在靜態白名單或同發布附帶的數據，不必再問
            rid = _release_id_cached(sid)
            if not rid:
                continue
            if rid not in wl:
                wl[rid] = (zh, _FRED_SERIES_IMP.get(zh, "高"))
            elif wl[rid][0] != zh and zh not in {z for z, _i in extra.get(rid, [])}:
                extra.setdefault(rid, []).append((zh, _FRED_SERIES_IMP.get(zh, "高")))   # 同一份報告的另一個頭條數據
    _cache["reldates_stale_at"] = None
    fred_rows = _fred_future_releases(frm, to, list(wl))
    _sched_stale_at = _cache.get("reldates_stale_at") if fred_rows is not None else None
    if fred_rows is not None and _fred_key():           # 查詢成功但期間內沒有發布＝有來源、只是沒事件（不算抓取失敗）
        sources["fred"] = True
        for ds, rid, nm in fred_rows:
            spec = wl.get(rid)
            if not spec:                                 # 不在白名單（含每日資料）→ 不列
                continue
            try:
                wd = "一二三四五六日"[datetime.strptime(ds, "%Y-%m-%d").weekday()]
            except Exception:
                wd = ""
            for zh, imp in [spec] + list(extra.get(rid, [])):
                key = (ds, zh.lower())
                if key in seen:
                    continue
                seen.add(key)
                events.append({
                    "_src": "fred",
                    "dt": ds, "date": ds, "time": "", "weekday": wd,
                    "event": nm, "zh": zh, "importance": imp,
                    "prev": None, "estimate": None, "actual": None, "unit": "",
                    "source": "FRED",
                })

    # 2b) FOMC 利率決議：Fed 官方行事曆寫死，只在決議日（會議第 2 天）出現，不天天寫。
    #     僅在已有實際資料來源時加入（避免 no_source / 來源失效時冒出孤單的 FOMC）。
    for iso in (_FOMC_DECISIONS_UTC if (sources["fmp"] or sources["fred"]) else []):
        try:
            d_utc = datetime.fromisoformat(iso)
            d_tpe = d_utc.astimezone(_TPE)
            ds = d_tpe.strftime("%Y-%m-%d")
            if not (frm <= ds <= to):
                continue
            zh = "FOMC 利率決議（升／降息）"
            key = (ds, zh.lower())
            if key in seen:
                continue
            seen.add(key)
            events.append({
                "dt": d_utc.isoformat(), "date": ds, "time": d_tpe.strftime("%H:%M"),
                "weekday": "一二三四五六日"[d_tpe.weekday()],
                "event": "FOMC Interest Rate Decision", "zh": zh, "importance": "高",
                "prev": None, "estimate": None, "actual": None, "unit": "",
                "source": "Fed",
            })
        except Exception as e:
            logger.warning(f"econ_calendar FOMC 排程解析失敗：{e}")
            continue

    # 2c) 補「實際公佈時刻」：凡尚無時間（主要是 FRED 來源只給日期）且有已知美東發布時刻者，
    #     以該發布日的 ET 時刻換算 UTC／台北時間（夏令冬令由 pytz 自動判斷），讓畫面顯示實際
    #     公佈時間、倒數也倒數到該時刻；沒有已知時刻者維持「全日」，不編造。
    for e in events:
        if not e.get("time") and e.get("zh") in _RELEASE_TIME_ET:
            hh, mm = _RELEASE_TIME_ET[e["zh"]]
            got = _et_release(e["date"], hh, mm)
            if got:
                d_utc, d_tpe = got
                e["dt"] = d_utc.isoformat()
                e["date"] = d_tpe.strftime("%Y-%m-%d")
                e["time"] = d_tpe.strftime("%H:%M")
                e["weekday"] = "一二三四五六日"[d_tpe.weekday()]
                e["time_et"] = f"{hh:02d}:{mm:02d} ET"
        elif e.get("source") == "Fed" and e.get("time"):
            e["time_et"] = "14:00 ET"      # FOMC 決議：美東 14:00（已換算台北，另標美東時間）

    events.sort(key=lambda e: (e["date"], e.get("time") or "99:99"))

    # 3) 免費補「前值／公佈值」：對照明確的指標用 FRED 官方資料庫（series/observations），
    #    單位換算由 FRED 負責＝市場公佈口徑；「預測值」免費拿不到留 None。
    #    已公布事件：用 FRED 歷史版本（公布日當天 vs 前一天）取首次公布值與前值，見 _fred_release_values；
    #    未來事件：只補每個數列「最近一筆」的前值（＝目前最後公佈），更遠期不亂套舊值。
    _obs_failed = set()                                  # 觀測值查詢失敗的數列（與成功但沒有資料分開）
    _OBS_FAIL.s = _obs_failed
    if _fred_key():
        today = datetime.now(_TPE).strftime("%Y-%m-%d")
        todo, need, rel_at = [], set(), {}
        kept, kept_at = _kept_values()
        for e in events:
            spec = _FRED_SERIES.get(e["zh"])
            if not spec or (e["zh"] in _FRED_FILL_FRED_ONLY and e.get("_src") != "fred"):
                continue                                 # FMP 的同名事件可能是月增率／十億美元等不同口徑，不拿 FRED 值混填
            released = _is_released(e, today)
            if released:
                try:
                    rel_at[spec[0]] = max(rel_at.get(spec[0], 0), datetime.fromisoformat(str(e["dt"])).timestamp())
                except (ValueError, TypeError):
                    pass
                k0 = kept.get((e["date"], e["zh"])) if e.get("_src") == "fred" else None
                if k0 and k0.get("unit") == spec[2] and _us_release_date(e) < _kept_until(kept_at):
                    e.update(actual=k0["actual"], prev=k0.get("prev"), unit=spec[2], source="FRED")
                    _fred_mark(e, ("actual", "prev"))
                    continue                             # 12/30：上次成功時就已確定的公布值不會再變，不重問（重啟後原本要重問四十幾次）
            todo.append((e, spec, released))
            if released:
                try:
                    for d in _vintage_pair_dates(_us_release_date(e)):
                        need.add((spec[0], spec[1], d))
                except Exception:
                    pass                                 # 日期格式異常：該事件之後在 _fred_release_values 判成 fail
        vin = {}
        if need:                                         # 歷史版本平行抓（已過去的日期會記住，不重抓）
            from concurrent.futures import ThreadPoolExecutor
            keys = sorted(need)
            with ThreadPoolExecutor(max_workers=_FRED_WORKERS) as ex:
                for k, res in zip(keys, ex.map(lambda k: _fred_obs_asof(*k), keys)):
                    vin[k] = res
        obs_cache, future_taken = {}, set()
        for e, (series_id, units, unit), released in todo:
            if not released:
                # 未來事件：只在缺值時補前值，且每個數列只補最近一筆
                if e["prev"] is not None or e["actual"] is not None or series_id in future_taken:
                    continue
                if series_id not in obs_cache:
                    obs_cache[series_id] = _obs_latest_cached(series_id, units, rel_at.get(series_id, 0))
                obs = obs_cache[series_id]
                if not obs:
                    continue
                e["prev"] = obs[0][1]
                e["unit"] = unit
                e["source"] = "FRED"
                _fred_mark(e, ("prev",))
                future_taken.add(series_id)
                continue
            st, act, prv = _fred_release_values(series_id, units, _us_release_date(e), vin)
            if st == "fail":
                _obs_failed.add(series_id)
                continue
            if st == "in":
                # FRED 已納入本期 → 以官方首次公布值為準（FMP 有值時視為官方校正）
                had = e["actual"] is not None
                e["actual"] = act; e["prev"] = prv; e["unit"] = unit
                e["source"] = "FRED（官方校正）" if had else "FRED"
                _fred_mark(e, ("actual", "prev"))
            elif e["actual"] is None:
                # 已過公布時刻但 FRED 尚未納入：公佈值留空（不以舊值冒充），前值＝公布前最後一筆
                if prv is not None:
                    e["prev"] = prv
                    _fred_mark(e, ("prev",))
                e["unit"] = unit
                e["source"] = "FRED（本期待更新）"
            # FMP 已有公佈值、FRED 尚未納入 → 保留 FMP 當下值，待下次重抓再校正

    # 4) 12/06（Codex 抓資料稽核 #13）：依來源保留最近一次成功的快照。本輪某個來源失敗、另一個成功時，
    #    不讓較少的結果蓋掉較完整的上一份：同一事件只補回仍在本次時間窗內、且這次缺的欄位，
    #    這次完全沒有的事件整筆補回；補回的都標上快照來源與時間（stale_from），不當成這次抓到的。
    #    快照在所有步驟（含 FRED 補值、補公佈時刻）之後才取：FMP 存它自己給的值，FRED 存它發布的事件與它填的值。
    _OBS_FAIL.s = None
    _failed = {k for k, bad in (("fmp", bool(_fmp_key()) and fmp_rows is None),
                                ("fred", bool(_fred_key()) and fred_rows is None)) if bad}
    _snap_now = _build_source_snapshots(events, sources)
    up, down = _TALLY[0] - tally0[0], _TALLY[1] - tally0[1]
    if (_obs_failed or _sched_stale_at or down) and _fred_key():         # 任何一項沒問到（含某個發布的排程）都算不完整
        # FRED 觀測值查詢失敗（不論發布日曆成功、回空或失敗）：這輪 FRED 不完整 → 不更新 FRED 快照
        # （不讓缺值蓋掉上一份），並用上一份補回同一事件這輪缺的欄位
        _snap_now.pop("fred", None)
        _failed.add("fred")
    stale_sources = {}
    if _failed and (sources["fmp"] or sources["fred"]):
        stale_sources = _merge_source_snapshots(events, _failed, frm, to)
        if stale_sources:
            events.sort(key=lambda e: (e["date"], e.get("time") or "99:99"))
    if _sched_stale_at:
        stale_sources.setdefault("fred", _sched_stale_at)   # 部分發布排程沿用較早取得的官方排程：畫面註明時間
    if "fred" in _failed and (sources["fmp"] or sources["fred"]):      # 12/30：FRED 沒回應 → 缺的日期用官方年度日程、缺的數字用原始機關
        _add_official(events, frm, to, _sched_cover())
        _official_values(events)
        events.sort(key=lambda e: (e["date"], e.get("time") or "99:99"))
    for e in events:
        for _k in ("_src", "_fred_set", "_fmp_vals"):
            e.pop(_k, None)
    if _snap_now:
        _save_source_snapshots(_snap_now)

    # 2026-12-17：設了金鑰但這輪全部抓不到 → fetch_failed（畫面講「來源暫時抓不到」），不再跟「沒設來源」一樣顯示「暫不提供」
    status = "ok" if (sources["fmp"] or sources["fred"]) else ("fetch_failed" if (_fmp_key() or _fred_key()) else "no_source")
    out = {"events": events, "status": status, "sources": sources,
           "window": {"from": frm, "to": to}, "tz": "Asia/Taipei", "at": time.time()}
    if _sched_stale_at and not up:
        out.update(stale=True, at=_sched_stale_at)        # 這輪 FRED 完全沒回應：取得時間寫排程真正取得的那一次
    if stale_sources:
        out["stale_sources"] = stale_sources          # {來源: 沿用的快照時間}；畫面註明「沿用 X 時的資料」
    if status != "ok" and (_fmp_key() or _fred_key()):
        good = _cache.get("econ_good")
        if not good:
            try:                                        # 重啟後記憶體清空 → 讀資料庫存的上一份成功資料
                from state_store import store
                g = store.get_meta("econ_last_good")
                if g and g.get("at"):
                    good = (float(g["at"]), g)
            except Exception:
                pass
        if good and time.time() - good[0] < _RELDATES_GOOD_SEC:
            # 2026-10-29：已設金鑰但這次抓取失敗（逾時／限流）→ 沿用最近一次成功的資料，不讓頁面變空
            out = _last_good(good[1], good[0], frm)
        if _fred_key():
            # 12/30：上次那一份涵蓋不到的日期，用官方年度日程接著補；缺的數字用原始發布機關
            evs = out["events"]
            end = str((out.get("window") or {}).get("to") or "") if out.get("stale") else ""
            if _add_official(evs, frm, to, _covered(evs, good_to=end)) and not out.get("stale"):
                out.update(status="ok", stale=True)         # 沒有上一份，只有官方日程
            _official_values(evs)
            evs.sort(key=lambda e: (e["date"], e.get("time") or "99:99"))
        if out.get("stale"):
            _cache["econ"] = (time.time(), out)
            _watch(out, up, down)
            return out
    _cache["econ"] = (time.time(), out)
    _watch(out, up, down)
    if status == "ok" and not out.get("stale") and not (_fred_key() and down and _cache.get("econ_good")):
        _cache["econ_good"] = (time.time(), out)
        try:
            from state_store import store
            store.set_meta("econ_last_good", out)
        except Exception:
            pass
    return out
