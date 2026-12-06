"""美國財經日曆（首頁用）。

使用者要求首頁有財經日曆，涵蓋美國所有重要經濟數據：升／降息（FOMC）、大小非農（NFP/ADP）、
初領失業救濟金、CPI、PCE、PPI、零售、GDP、ISM 等，並像富途顯示「前值／預測值／公佈值」。

資料來源採「兩者結合」（使用者選擇）：
  1. 主來源 FMP economic_calendar（需 FMP_API_KEY）：提供事件、前值/預測值/公佈值/重要度。
     FMP 官方 FAQ 明載事件時間為 UTC，這裡統一換算成台北時間（+8）顯示並標註。
  2. 備援/校驗 FRED releases/dates（需 FRED_API_KEY）：美國聖路易聯準會官方「發布排程」。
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
_HEADERS = {"User-Agent": "Mozilla/5.0"}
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
_SWR_GRACE = 600
_fetch_lock = threading.Lock()

# FMP 已於 2024–2025 將 API 遷移到 /stable；新申請的金鑰打舊 /api/v3 會回 403「Legacy Endpoint」，
# 故採官方現行端點。參數（from/to/apikey）與回傳欄位（date/country/event/previous/estimate/actual/impact）
# 與舊版相同，解析不受影響。
FMP_URL = "https://financialmodelingprep.com/stable/economic-calendar"
FRED_DATES_URL = "https://api.stlouisfed.org/fred/releases/dates"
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
#   PAYEMS chg＝非農當月增減（千人，＝市場頭條口徑）、ICSA 為初領失業金人數、
#   CPIAUCSL/PCEPI 的 pc1＝年增率(%)、RSAFS 的 pch＝零售月增率(%)。
# 「預測值」（市場共識）無免費來源，一律留 None（顯示 —）。其餘指標（ADP、ISM、FOMC…）
# 免費亦無可靠公佈值，維持無數值。FRED 回傳為最新修正值（非初值），來源標 FRED。
_FRED_SERIES = {
    "非農就業人數（NFP）": ("PAYEMS", "chg", "千人"),
    "初領失業救濟金人數": ("ICSA", "lin", "人"),
    "消費者物價指數（CPI）": ("CPIAUCSL", "pc1", "%（年增）"),
    "PCE 物價指數（Fed 最看重）": ("PCEPI", "pc1", "%（年增）"),
    "零售銷售": ("RSAFS", "pch", "%（月增）"),
}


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
# 健檢一直顯示「來源額度／頻率達上限」並觸發 Telegram 留意通知。收到 402 後 24 小時內不再打 FMP，直接走 FRED。
_FMP_PLAN_SKIP_SEC = 24 * 3600
_fmp_plan_skip_until = 0.0


def _fmp_events(frm: str, to: str):
    """回傳 FMP 美國事件原始列表；金鑰未設或失敗回 None（區分「沒來源」與「來源回空」）。"""
    global _fmp_plan_skip_until
    key = _fmp_key()
    if not key or time.time() < _fmp_plan_skip_until:
        return None
    try:
        r = requests.get(FMP_URL, params={"from": frm, "to": to, "apikey": key}, headers=_HEADERS, timeout=12)
        if r.status_code == 402:
            _fmp_plan_skip_until = time.time() + _FMP_PLAN_SKIP_SEC
            logger.info("econ_calendar FMP HTTP 402（付費端點，目前方案不含），24 小時內改用 FRED，不再重試")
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


def _fred_future_releases(frm: str, to: str):
    """FRED 官方發布排程，回傳 [(date_str, release_id, release_name)]；未設金鑰回 []，抓取失敗回 None
    （12/06：分開「來源回空」與「來源失敗」，部分成功時才知道要沿用哪個來源的上一份成功快照）。"""
    key = _fred_key()
    if not key:
        return []
    try:
        r = requests.get(FRED_DATES_URL, params={
            "api_key": key, "file_type": "json", "sort_order": "asc",
            "include_release_dates_with_no_data": "true",
            "realtime_start": frm, "realtime_end": to, "limit": 1000,
        }, headers=_HEADERS, timeout=12)
        if r.status_code != 200:
            logger.warning(f"econ_calendar FRED HTTP {r.status_code}")
            return None
        j = r.json()
        if not isinstance(j, dict) or not isinstance(j.get("release_dates", []), list):
            logger.warning(f"econ_calendar FRED 非預期回應：{str(j)[:120]}")
            return None
        out = []
        for d in (j.get("release_dates") or []):
            ds, rid, nm = d.get("date"), d.get("release_id"), d.get("release_name") or ""
            if ds and frm <= ds <= to:
                out.append((ds, rid, nm))
        return out
    except Exception as e:
        logger.warning(f"econ_calendar FRED: {e}")
        return None


def _fred_series_release(series_id: str):
    """問 FRED「某數列屬於哪個 release」，回傳 release_id(int) 或 None（權威、零猜測）。"""
    key = _fred_key()
    if not key:
        return None
    try:
        r = requests.get(FRED_SERIES_RELEASE_URL, params={
            "series_id": series_id, "api_key": key, "file_type": "json",
        }, headers=_HEADERS, timeout=12)
        if r.status_code != 200:
            logger.warning(f"econ_calendar FRED series/release {series_id} HTTP {r.status_code}")
            return None
        rels = r.json().get("releases") or []
        return rels[0].get("id") if rels else None
    except Exception as e:
        logger.warning(f"econ_calendar FRED series/release {series_id}: {e}")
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
        r = requests.get(FRED_OBS_URL, params={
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
        logger.warning(f"econ_calendar FRED obs {series_id}: {e}")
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


def _fred_is_current(release_date: str, obs0_date: str, obs1_date: str) -> bool:
    """FRED 官方庫是否已納入「本期」資料（用來判斷能否以 FRED 覆蓋 FMP 的公佈值）。
    作法與頻率無關：以最近兩筆觀測的日期間隔估計資料頻率（週報≈7天、月報≈30天），若最新觀測
    距公布日在「約 1.5 個週期」內，視為已納入本期；過舊則代表 FRED 尚未更新（最新值其實是前值），
    此時不可拿來當本期公佈值。缺日期一律回 False（保守）。"""
    try:
        rd = datetime.strptime(release_date[:10], "%Y-%m-%d").date()
        o0 = datetime.strptime(obs0_date[:10], "%Y-%m-%d").date()
    except Exception:
        return False
    gap = (rd - o0).days
    if gap < 0:
        return False                                  # 觀測日竟晚於公布日 → 不合理，保守不採
    period = 7
    try:
        if obs1_date:
            o1 = datetime.strptime(obs1_date[:10], "%Y-%m-%d").date()
            period = max(1, (o0 - o1).days)
    except Exception:
        period = 7
    return gap <= period * 1.6                         # 約 1.6 個週期內＝本期；更舊代表 FRED 尚未更新


_SRC_SNAP_MAX_AGE = 12 * 3600      # 與整份 econ_last_good 相同：超過 12 小時的快照不再沿用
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
        if not at or time.time() - at > _SRC_SNAP_MAX_AGE:
            continue
        tag = {"source": _SRC_LABEL.get(src, src), "at": at}
        used = False
        for ev in sn.get("events") or []:
            if not isinstance(ev, dict):
                continue
            ds = str(ev.get("date") or "")
            if not (frm <= ds <= to):
                continue                              # 已不在本次時間窗內的舊事件不補回
            key = (ds, str(ev.get("zh") or "").lower())
            cur = by_key.get(key)
            if cur is not None:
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
    if ok and c[1].get("stale_sources"):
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


def fetch_economic_calendar(days_back: int = 1, days_ahead: int = 14, force: bool = False) -> dict:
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
        if (c and c[1].get("status") == "ok" and (days_back, days_ahead) == (1, 14) and not _hot_window()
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
    fred_rows = _fred_future_releases(frm, to)
    if fred_rows:
        sources["fred"] = True
        wl = dict(_FRED_RELEASE_WL)                      # release_id -> (zh, importance)
        for zh, (sid, _u, _ul) in _FRED_SERIES.items():
            rid = _fred_series_release(sid)
            if rid and rid not in wl:
                wl[rid] = (zh, "高")
        for ds, rid, nm in fred_rows:
            spec = wl.get(rid)
            if not spec:                                 # 不在白名單（含每日資料）→ 不列
                continue
            zh, imp = spec
            key = (ds, zh.lower())
            if key in seen:
                continue
            seen.add(key)
            try:
                wd = "一二三四五六日"[datetime.strptime(ds, "%Y-%m-%d").weekday()]
            except Exception:
                wd = ""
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

    events.sort(key=lambda e: (e["date"], e["time"] or "99:99"))

    # 3) 免費補「前值／公佈值」：對照明確的指標用 FRED 官方資料庫（series/observations），
    #    單位換算由 FRED 負責＝市場公佈口徑。只補 FMP 沒給數值者；「預測值」免費拿不到留 None。
    #    已排序遞增 → 每個數列只補「最近一筆未來事件」（前值＝最後公佈、公佈值待出），
    #    更遠期不亂套舊值；已到期事件則最新＝公佈值、次新＝前值。
    _obs_failed = set()                                  # 觀測值查詢失敗的數列（與成功但沒有資料分開）
    _OBS_FAIL.s = _obs_failed
    if _fred_key():
        today = datetime.now(_TPE).strftime("%Y-%m-%d")
        obs_cache, future_taken = {}, set()
        for e in events:
            spec = _FRED_SERIES.get(e["zh"])
            if not spec:
                continue
            is_released = _is_released(e, today)
            # 未來事件：只在缺值時補前值（維持原行為）；已公佈事件一律進入下方 FRED 官方對帳
            if not is_released and (e["prev"] is not None or e["actual"] is not None):
                continue
            series_id, units, unit = spec
            if series_id not in obs_cache:
                obs_cache[series_id] = _fred_obs_latest(series_id, units)
            obs = obs_cache[series_id]
            if not obs:
                continue
            if is_released:                              # 已公佈：FRED 官方為準
                o0d = obs[0][0]
                o1v = obs[1][1] if len(obs) > 1 else None
                o1d = obs[1][0] if len(obs) > 1 else None
                if e["actual"] is None:
                    # ★ 2026-11-29 資料源備援總檢查 A6：FMP 沒給公佈值時，FRED 最新觀測必須確定是「本期」才能當公佈值；
                    # 否則它其實是上一期（FRED 通常晚於官方發布才更新），只能當前值、公佈值留空（不以舊值冒充）。
                    if _fred_is_current(e["date"], o0d, o1d):
                        e["actual"] = obs[0][1]; e["prev"] = o1v; e["unit"] = unit; e["source"] = "FRED"
                        _fred_mark(e, ("actual", "prev"))
                    else:
                        e["prev"] = obs[0][1]; e["unit"] = unit; e["source"] = "FRED（本期待更新）"
                        _fred_mark(e, ("prev",))
                elif _fred_is_current(e["date"], o0d, o1d):
                    # ★ 2026-11-06：FMP 有值、且 FRED 官方已納入本期 → 以官方覆蓋（校正 FMP 可能的初值/錯值）。
                    # 若 FRED 尚未納入本期（_fred_is_current=False）→ 保留 FMP 當下值，待短 TTL 重抓再校正，
                    # 避免把 FRED 的「前值」誤當本期公佈值。
                    e["actual"] = obs[0][1]; e["prev"] = o1v; e["unit"] = unit; e["source"] = "FRED（官方校正）"
                    _fred_mark(e, ("actual", "prev"))
            elif series_id not in future_taken:           # 最近一筆未來事件：前值＝最後公佈
                e["prev"] = obs[0][1]
                e["unit"] = unit
                e["source"] = "FRED"
                _fred_mark(e, ("prev",))
                future_taken.add(series_id)

    # 4) 12/06（Codex 抓資料稽核 #13）：依來源保留最近一次成功的快照。本輪某個來源失敗、另一個成功時，
    #    不讓較少的結果蓋掉較完整的上一份：同一事件只補回仍在本次時間窗內、且這次缺的欄位，
    #    這次完全沒有的事件整筆補回；補回的都標上快照來源與時間（stale_from），不當成這次抓到的。
    #    快照在所有步驟（含 FRED 補值、補公佈時刻）之後才取：FMP 存它自己給的值，FRED 存它發布的事件與它填的值。
    _OBS_FAIL.s = None
    _failed = {k for k, bad in (("fmp", bool(_fmp_key()) and fmp_rows is None),
                                ("fred", bool(_fred_key()) and fred_rows is None)) if bad}
    _snap_now = _build_source_snapshots(events, sources)
    if _obs_failed and _fred_key():
        # FRED 觀測值查詢失敗（不論發布日曆成功、回空或失敗）：這輪 FRED 不完整 → 不更新 FRED 快照
        # （不讓缺值蓋掉上一份），並用上一份補回同一事件這輪缺的欄位
        _snap_now.pop("fred", None)
        _failed.add("fred")
    for e in events:
        for _k in ("_src", "_fred_set", "_fmp_vals"):
            e.pop(_k, None)
    stale_sources = {}
    if _failed and (sources["fmp"] or sources["fred"]):
        stale_sources = _merge_source_snapshots(events, _failed, frm, to)
        if stale_sources:
            events.sort(key=lambda e: (e["date"], e["time"] or "99:99"))
    if _snap_now:
        _save_source_snapshots(_snap_now)

    status = "ok" if (sources["fmp"] or sources["fred"]) else "no_source"
    out = {"events": events, "status": status, "sources": sources,
           "window": {"from": frm, "to": to}, "tz": "Asia/Taipei", "at": time.time()}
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
        if good and time.time() - good[0] < 12 * 3600:
            # 2026-10-29：已設金鑰但這次抓取失敗（逾時／限流）→ 沿用最近一次成功的資料，不讓頁面變空
            stale = dict(good[1], stale=True)
            _cache["econ"] = (time.time(), stale)
            return stale
    _cache["econ"] = (time.time(), out)
    if status == "ok":
        _cache["econ_good"] = (time.time(), out)
        try:
            from state_store import store
            store.set_meta("econ_last_good", out)
        except Exception:
            pass
    return out
