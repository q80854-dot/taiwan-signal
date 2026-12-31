"""資料新鮮度：每一種市場資料「現在拿到的是哪一天」與「現在應該要拿到哪一天」。

兩個用途：
1. /api/freshness 給網頁顯示「資料更新狀態」，並讓網頁偵測到新資料時自動重新載入；
2. job_poll()：收盤後的公布時段（平日 14:00～22:00）每 3 分鐘檢查一次；另外網頁查詢時若有資料落後，
   立刻在背景補抓（kick_background，每分鐘最多一次），哪一種資料還沒更新到
   應有的日期就只重抓那一種，抓到就停（不會一直重打官方 API）。

「應有日期」＝今天（若今天是交易日且已過該資料的官方公布時間），否則為上一個交易日。
這裡只讀記憶體快取與資料庫，不打外部 API；真正的重抓只在 job_poll() 裡做。
"""
import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import datetime, timedelta, timezone
from typing import Callable, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

# (key, 名稱, 來源, 官方大約公布時間 HH:MM)
DATASETS = [
    ("intraday", "盤中／收盤即時報價", "證交所 MIS（每 5 分鐘全市場快照）", "09:05"),
    ("otc_quote", "上櫃日行情", "櫃買中心 OpenAPI tpex_mainboard_quotes", "15:30"),
    ("tse_quote", "上市日行情", "證交所 OpenAPI STOCK_DAY_ALL", "18:00"),
    ("foreign", "外資買賣超金額", "證交所 BFI82U", "15:30"),
    ("inst", "三大法人個股買賣超", "證交所 T86", "16:30"),
    ("taifex", "期交所三大法人期貨／選擇權", "期交所 OpenAPI（網站 CSV 備援）", "15:30"),
    ("margin", "融資餘額", "證交所 MI_MARGN", "21:30"),
    ("foreign_holding", "外資持股比率", "證交所 MI_QFIIS", "21:15"),   # 12/05：11/23～12/04 實測 20:45～21:10 才抓到（原 18:00 每天 19:30 誤報落後）
    ("scan", "每日訊號掃描", "本系統（16:30 盤後掃描）", "17:30"),
]
# 註（2026-10-15）：估值(BWIBBU)與月營收不納入此「每日」新鮮度面板——
# 月營收是「每月」公布（非每日交易日），估值 map 不帶可靠的單日日期，硬塞進以
# 交易日為基準的面板會產生錯誤的「落後」判斷。估值快取 1 小時（上市先用證交所網站當天資料，2026-12-03
# DATA-1203-SCANFRESH），月營收公告期 10 分鐘＋stale-while-revalidate（另有 MOPS 補登），不在此面板顯示。


TZ_TPE = timezone(timedelta(hours=8))


def now_tpe() -> datetime:
    """現在的台北時間（aware，tzinfo＝UTC+8）。
    ★ 2026-12-20 工程審查 D03：原本是 `datetime.now(timezone.utc) + timedelta(hours=8)`——牆上時間是台北，
    tzinfo 卻標 UTC，與真正的 aware 時間比較、相減或取 timestamp() 會差 8 小時（例：傳進風控 risk_target_session
    會被再換算一次）。改為正確標籤；年月日時分秒數值不變。呼叫端盤點（全部只取 .date()／.hour／strftime／
    replace 後同標籤比較，或本模組 _wall() 去標籤）與釘住輸出的測試見 tests/test_now_tpe_1220.py。
    用固定 +8 而非 Asia/Taipei 時區資料庫：台灣 1979 年後無日光節約時間，與本模組 TZ_TPE、其他模組一致，
    也不依賴系統 tzdata。"""
    return datetime.now(TZ_TPE)


def _is_holiday(d: datetime) -> bool:
    # 寬鬆版：休市表讀不到時當成開市（掃描目標日等既有呼叫端的原本行為，這次不改）
    try:
        from data_fetcher import _is_tw_market_holiday
        return bool(_is_tw_market_holiday(d))
    except Exception:
        return False


def _holiday_strict(d: datetime) -> bool:
    """嚴格版（12/20 D03）：與 _is_holiday 同一份休市判斷，但「無法確定」（官方休市表與靜態清單都沒有該年度、
    颱風休市紀錄讀不到）時拋出例外，不默默當成交易日。資料新鮮度的應有日期用這一版：日曆不確定時照實顯示「未知」，
    而不是拿錯的應有日期判斷落後或最新。（與 risk_manager 每日虧損熔斷用的是同一個 market_closed_strict。）"""
    from data_fetcher import market_closed_strict
    return bool(market_closed_strict(d))


def is_trading_day(d: datetime, holiday: Callable[[datetime], bool] = _is_holiday) -> bool:
    return d.weekday() < 5 and not holiday(d)


def expected_date(publish_hm: str, now: Optional[datetime] = None,
                  holiday: Callable[[datetime], bool] = _is_holiday) -> str:
    """這份資料「現在應該已經有」的最新交易日（YYYY-MM-DD）。"""
    now = now or now_tpe()
    h, m = (int(x) for x in publish_hm.split(":"))
    d = now
    if not (is_trading_day(d, holiday) and (now.hour, now.minute) >= (h, m)):
        d = d - timedelta(days=1)
        for _ in range(15):
            if is_trading_day(d, holiday):
                break
            d -= timedelta(days=1)
    return d.strftime("%Y-%m-%d")


def _iso(s) -> Optional[str]:
    s = str(s or "").strip()
    if len(s) == 8 and s.isdigit():
        return f"{s[:4]}-{s[4:6]}-{s[6:]}"
    return s[:10] if len(s) >= 10 and s[4] == "-" else None


# 盤中快照裡「必要」的指數（12/20 D02）：兩個都要有，燈號由較舊的那一個決定
INTRADAY_REQUIRED = (("TAIEX", "加權指數"), ("OTC", "櫃買指數"))
# 交易時段內盤中快照超過這麼久沒有成功更新＝停滯（快照每 5 分鐘一輪；MIS 斷路冷卻最多 5 分鐘，留一輪餘裕）
INTRADAY_STALL_MIN = 15
INTRADAY_SESSION = ("09:05", "13:30")


def intraday_detail(snap) -> Dict:
    """盤中快照 → {date, parts, at}（純函式，可測）。
    ★ 12/20 工程審查 D02：原本取各指數日期的「最大值」，加權是今天、櫃買停在昨天時整項顯示最新，把缺口遮住。
    改為逐一列出必要指數（日期、成交時間、來源），整項日期取「最舊」的必要指數；任一必要指數缺值＝整項未知（黃燈），
    不拿另一個指數充數。at＝最近一次成功存下快照的時間（epoch 秒）。"""
    snap = snap if isinstance(snap, dict) else {}
    ix = snap.get("indices") if isinstance(snap.get("indices"), dict) else {}
    parts, dates = [], []
    for key, name in INTRADAY_REQUIRED:
        v = ix.get(key) if isinstance(ix.get(key), dict) else {}
        d = v.get("date") or None
        parts.append({"key": key, "name": name, "date": d, "time": v.get("time") or None,
                      "source": v.get("source") or None})
        dates.append(d)
    date = None if any(d is None for d in dates) else min(str(d) for d in dates)
    at = snap.get("at")
    return {"date": date, "parts": parts, "at": at if isinstance(at, (int, float)) and not isinstance(at, bool) else None}


def current_dates() -> Dict[str, Optional[str]]:
    """各資料目前拿到的日期（只讀快取／資料庫）。另附 "_detail"（盤中指數逐項明細），status() 用來列出各指數。"""
    out: Dict[str, Optional[str]] = {}
    try:
        from state_store import store
    except Exception:
        store = None
    try:
        snap = store.get_meta("intraday_snapshot") or {} if store else {}
        det = intraday_detail(snap)
        out["intraday"] = det["date"]
        out["_detail"] = {"intraday": det}
    except Exception:
        out["intraday"] = None
    try:
        import stock_universe as su
        raw = su._raw_mem_cache or su._load_raw_from_db() or {}
        out["tse_quote"], out["otc_quote"] = raw.get("tse_quote_date"), raw.get("otc_quote_date")
    except Exception:
        out["tse_quote"] = out["otc_quote"] = None
    try:
        import data_fetcher as df
        ent = df._cache.get("foreign_total")
        out["foreign"] = _iso((ent or {}).get("data", {}).get("date")) if ent else None
    except Exception:
        out["foreign"] = None
    try:
        out["inst"] = (store.get_inst_dates(limit=1) or [None])[0] if store else None
    except Exception:
        out["inst"] = None
    try:
        import taifex
        v = taifex._cache.get("v") or {}
        d = (v.get("futures") or {}).get("date")
        if not d and store:
            # 與網頁同一套規則：舊版紀錄、未來日期不採用（Claude 審查 12/08）
            _tl = taifex._drop_future(store.get_meta("taifex_last") or {}, taifex._tpe_now().strftime("%Y-%m-%d"))
            d = (_tl.get("futures") or {}).get("date")
        out["taifex"] = d
    except Exception:
        out["taifex"] = None
    try:
        hist = store.get_meta("margin_balance_history", []) if store else []
        out["margin"] = _iso(hist[-1].get("date")) if hist else None
    except Exception:
        out["margin"] = None
    try:
        import company_info
        ent = company_info._cache.get("qfiis")
        mp = (ent or {}).get("data") or {}
        # ★ 12/05 Codex 稽核 #10：這一項的來源是證交所 MI_QFIIS（上市），只看上市資料的日期；
        # 原本取合併表第一筆，上市抓失敗、上櫃有新資料時會被誤判為「已更新」。
        out["foreign_holding"] = _iso(next((v.get("date") for v in mp.values()
                                            if v.get("date") and v.get("market") == "TSE"), None))
    except Exception:
        out["foreign_holding"] = None
    try:
        from scanner import scanner
        at = scanner.get_status().get("last_scan_at")
        if at:
            t = datetime.fromisoformat(str(at).replace("Z", "+00:00"))
            if t.tzinfo:
                t = t.astimezone(TZ_TPE)
            out["scan"] = t.strftime("%Y-%m-%d")
        else:
            out["scan"] = None
    except Exception:
        out["scan"] = None
    return out


# 資料日期可以「合法地」超前台北今天的資料：key → 最多超前幾個交易日（12/20 D01）。
# 目前面板上的資料都標台股交易日、不會超過今天，所以是空的；之後若納入日期本來就標下一個交易日的來源
# （例：期交所夜盤歸屬下一個交易日），在這裡登記，就不會被一律判成「未來日期」。沒登記的超過今天＝異常。
MAY_LEAD_TRADING_DAYS: Dict[str, int] = {}

_DAY_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")       # 只收 ASCII 數字；fullmatch，不放行結尾換行或時間

# status 之外的細分（12/20 D01～D03）。status 維持 ok／late／unknown，另加 abnormal（日期本身有問題）。
DETAIL_ZH = {
    "normal": "日期符合應有日期",
    "early": "官方提前公布（比應有日期新，未超過今天）",
    "behind": "落後：還沒拿到應有日期的資料",
    "stalled": "交易時段內盤中快照停止更新",
    "missing": "沒有資料日期",
    "invalid": "日期格式不合法",
    "future": "日期超過台北今天（未來日期）",
    "calendar_uncertain": "交易日曆暫時無法確認，應有日期無法判斷",
}


def parse_day(s) -> Optional[str]:
    """嚴格解析 YYYY-MM-DD（ASCII 數字、真實存在的日期、不帶時間或空白）。不合法回 None。"""
    if not isinstance(s, str) or not _DAY_RE.fullmatch(s):
        return None
    try:
        datetime.strptime(s, "%Y-%m-%d")
    except ValueError:
        return None
    return s


def _wall(now: datetime) -> datetime:
    """本模組的 now 一律當成台北牆上時間（與既有呼叫端慣例一致：不依 tzinfo 換算，避免二次換算）。"""
    return now.replace(tzinfo=None)


def _hm_min(hm: str) -> int:
    h, m = (int(x) for x in hm.split(":"))
    return h * 60 + m


def _lead_limit(today: datetime, n: int, holiday) -> str:
    """今天之後第 n 個交易日（YYYY-MM-DD）；日曆查不到時由呼叫端處理例外。"""
    d, left = today, n
    for _ in range(30):
        if left <= 0:
            break
        d = d + timedelta(days=1)
        if is_trading_day(d, holiday):
            left -= 1
    return d.strftime("%Y-%m-%d")


def classify(key: str, d, expected: Optional[str], now: datetime, holiday, cal_ok: bool) -> Tuple[str, str]:
    """一份資料的 (status, detail)。純函式（holiday 由呼叫端給）。
    status：ok（含提前公布）／late／unknown（含日曆不確定）／abnormal（格式不合法、未來日期）。"""
    if d is None or d == "":
        return "unknown", "missing"
    day = parse_day(d)
    if day is None:
        return "abnormal", "invalid"
    today = _wall(now).strftime("%Y-%m-%d")
    if day > today:
        lead = MAY_LEAD_TRADING_DAYS.get(key, 0)
        if not lead:
            return "abnormal", "future"
        if not cal_ok:
            return "unknown", "calendar_uncertain"
        try:
            limit = _lead_limit(_wall(now), lead, holiday)
        except Exception:
            return "unknown", "calendar_uncertain"
        if day > limit:
            return "abnormal", "future"
    if expected is None:
        return "unknown", "calendar_uncertain"
    if day > expected:
        return "ok", "early"
    if day == expected:
        return "ok", "normal"
    return "late", "behind"


def _tpe_str(ts) -> Optional[str]:
    try:
        return datetime.fromtimestamp(float(ts), TZ_TPE).strftime("%Y-%m-%d %H:%M")
    except Exception:
        return None


def status(now: Optional[datetime] = None, dates: Optional[Dict[str, Optional[str]]] = None,
           holiday: Optional[Callable[[datetime], bool]] = None) -> Dict:
    """各資料的日期、應有日期與狀態。holiday 省略時用嚴格日曆（_holiday_strict）：讀不到休市表＝日曆不確定，
    該輪所有資料的應有日期標「未知」，不默默當成交易日（12/20 D03）。"""
    now = now or now_tpe()
    dates = dates if dates is not None else current_dates()
    detail_src = dates.get("_detail") if isinstance(dates.get("_detail"), dict) else {}
    hol = holiday if holiday is not None else _holiday_strict
    memo: Dict[str, bool] = {}
    cal_err: List[str] = []

    def _h(d: datetime) -> bool:            # 同一輪只問一次；有任何一天問不到就記下來
        k = d.strftime("%Y-%m-%d")
        if k not in memo:
            try:
                memo[k] = bool(hol(d))
            except Exception as e:
                cal_err.append(f"{type(e).__name__}")
                raise
        return memo[k]

    items: List[Dict] = []
    for key, name, src, hm in DATASETS:
        try:
            exp = expected_date(hm, now, _h)
            cal_ok = True
        except Exception:
            exp, cal_ok = None, False
        d = dates.get(key)
        st, det = classify(key, d, exp, now, _h, cal_ok)
        it = {"key": key, "name": name, "source": src, "publish": hm, "date": d, "expected": exp,
              "status": st, "detail": det}
        if key == "intraday":
            st, det = _intraday_adjust(it, detail_src.get("intraday"), now, _h, cal_ok)
            it["status"], it["detail"] = st, det
        it["detail_text"] = DETAIL_ZH.get(it["detail"])
        items.append(it)
    return {"at": time.time(), "now": _wall(now).strftime("%Y-%m-%d %H:%M"), "items": items,
            "version": "|".join(f"{i['key']}={i['date']}" for i in items),
            "late": [i["key"] for i in items if i["status"] == "late"],
            "abnormal": [i["key"] for i in items if i["status"] == "abnormal"],
            "calendar": "uncertain" if cal_err else "ok"}


def _intraday_adjust(it: Dict, det, now: datetime, holiday, cal_ok: bool) -> Tuple[str, str]:
    """盤中報價：附上各指數明細與最近成功時間；交易日、交易時段內快照超過 INTRADAY_STALL_MIN 分鐘沒更新＝停滯（落後）。
    休市日、盤前、盤後都不看牆上時間（不會因時間經過一直告警）；日曆不確定時不判停滯。"""
    st, d = it["status"], it["detail"]
    if not isinstance(det, dict):
        return st, d
    it["parts"] = det.get("parts") or []
    it["last_success"] = _tpe_str(det.get("at")) if det.get("at") else None
    if st != "ok" or not cal_ok or not det.get("at"):
        return st, d
    w = _wall(now)
    if not (_hm_min(INTRADAY_SESSION[0]) <= w.hour * 60 + w.minute <= _hm_min(INTRADAY_SESSION[1])):
        return st, d
    try:
        if not is_trading_day(w, holiday):
            return st, d
    except Exception:
        return st, d
    last = datetime.fromtimestamp(float(det["at"]), TZ_TPE).replace(tzinfo=None)
    if (w - last).total_seconds() > INTRADAY_STALL_MIN * 60:
        return "late", "stalled"
    return st, d


# ★ 2026-11-12：同一資料源兩次重抓至少相隔這麼久。原本設計「抓到就停」，但若來源**永遠抓不到**
# （例：外資持股比率 MI_QFIIS 端點失效），只要有人開著網頁，/api/freshness 每分鐘就觸發一次補抓，
# 外資持股一次最多打 8 個證交所請求——一小時數百次，恐使伺服器 IP 遭證交所限流、拖垮其他 TWSE 資料。
# ★ 2026-12-04（資料新鮮度稽核 B5）：原本 600 秒，但輪詢剛好每 5 分鐘一次、間隔常差幾毫秒不到 600 秒，
# 實際變成每 10～15 分鐘才重試一次。改 270 秒：每次 5 分鐘輪詢都會重試落後的資料；網頁觸發的補抓仍至少隔 4.5 分鐘。
_RETRY_COOLDOWN_SEC = 270

# ★ 2026-12-04：「提早試抓」時間。上表的公布時間是保守值（過了才算落後、才告警）；官方常更早公布
# （例：12/03 的 T86 在 16:17 已可取得，表列 16:30）。交易日到了這個時間、今天的資料還沒有，就照冷卻間隔先試抓，
# 抓到就提早更新。只放「指定日期抓、沒公布就回空」的來源，未公布時不會誤存舊資料；也不影響落後告警。
EARLY_TRY = {"inst": "15:00", "taifex": "14:50",
             # 12/05：外資持股公布時間改 21:15 後，18:00 起仍照冷卻間隔試抓（與原本相同的抓取頻率），早公布就早更新。
             # 這個來源在當天未公布時回上一個交易日的資料（日期照實標示），不會把舊資料當成今天。
             "foreign_holding": "18:00"}


def fixed_try(key: str) -> Optional[str]:
    """程式寫死的開始試抓時間（HH:MM）。上市收盤行情有提早更新，另計。給學習模組當「固定起點」對照用。"""
    pub = {k: hm for k, _n, _s, hm in DATASETS}
    if key == "tse_quote":
        from stock_universe import EARLY_QUOTE_FROM
        return "%02d:%02d" % EARLY_QUOTE_FROM
    return EARLY_TRY.get(key) or pub.get(key)


def first_try(key: str) -> Optional[str]:
    """目前實際從幾點開始試：固定時間，加上 crawler.tune 在核准範圍內的調整（12/31；沒有調整或無法讀取時就是固定時間）。"""
    hm = fixed_try(key)
    try:
        from crawler import tune
        h, m = (int(x) for x in hm.split(":"))
        return "%02d:%02d" % divmod(tune.value("start:" + key, h * 60 + m), 60)
    except Exception:
        return hm


def early_due(item: Dict, now: datetime, holiday: Callable[[datetime], bool] = _is_holiday) -> bool:
    key = item.get("key")
    if item.get("status") != "ok" or not is_trading_day(now, holiday):
        return False
    hm = first_try(key)
    if not hm or (key not in EARLY_TRY and hm == fixed_try(key)):
        return False
    h, m = (int(x) for x in hm.split(":"))
    today = now.strftime("%Y-%m-%d")
    return (now.hour, now.minute) >= (h, m) and (item.get("date") or "") < today


def _paid_back(key: str, now: datetime) -> bool:
    """開始時間提早了幾分鐘，當天最後就少試幾分鐘：一天最多試幾次不會比原本多。00:00 起照常再試。"""
    a, b = first_try(key), fixed_try(key)
    if not a or not b or a >= b:
        return False
    early = sum((int(y) - int(x)) * w for x, y, w in zip(a.split(":"), b.split(":"), (60, 1)))
    return now.hour * 60 + now.minute >= 1440 - early


_last_try: Dict[str, float] = {}
_POLL_WAIT_SEC = 240
_inflight: Dict = {}                 # 各組最近一次送出的工作（Future）；未完成就不重送
_inflight_lock = threading.Lock()


# 這些資料有自己的監測（盤中快照、掃描看門狗），不在這裡重複通知
_OVERDUE_SKIP = {"intraday", "scan"}


def overdue(now: Optional[datetime] = None, items: Optional[List[Dict]] = None, grace_min: int = 90) -> List[Dict]:
    """應有日期的官方公布時間已過 grace_min 分鐘，仍沒拿到的資料（給站主告警用）。
    回傳 [{key, name, expected, date, late_min}]；純函式，可測。"""
    now = now or now_tpe()
    items = items if items is not None else status(now)["items"]
    out = []
    for i in items:
        if i.get("key") in _OVERDUE_SKIP or i.get("status") not in ("late", "unknown"):
            continue
        try:
            h, m = (int(x) for x in str(i.get("publish") or "00:00").split(":"))
            pub = datetime.strptime(str(i["expected"]), "%Y-%m-%d").replace(hour=h, minute=m, tzinfo=now.tzinfo)
            late_min = int((now - pub).total_seconds() // 60)
        except Exception:
            continue
        if late_min >= grace_min:
            out.append({"key": i["key"], "name": i.get("name"), "expected": i.get("expected"),
                        "date": i.get("date"), "late_min": late_min, "source": i.get("source")})
    return out


# ★ 12/28 站主「更新速度要跟上」：每 5 分鐘輪一次，官方剛公布完最慢要等 5 分鐘。這三項的端點都是「指定日期、沒公布就回空」，
# 接近平常到齊的時間（crawler.planner.near，從每天的紀錄學）改成每 2 分鐘試一次；其他時間照舊，不增加請求。
QUICK_KEYS, _QUICK_COOLDOWN_SEC = ("inst", "foreign", "taifex"), 100


def job_quick() -> List[str]:
    """公布時間附近的加密試抓：今天的還沒到、而且現在接近平常到齊的時間，才放行一次。回傳這次放行的項目。"""
    now = now_tpe()
    if not is_trading_day(now):
        return []
    from crawler import planner
    st = {i["key"]: i for i in status(now)["items"]}
    today, t = now.strftime("%Y-%m-%d"), time.time()
    due = [k for k in QUICK_KEYS if (st.get(k, {}).get("date") or "") < today and planner.near(k, now)
           and t - _last_try.get(k, 0.0) >= _QUICK_COOLDOWN_SEC
           and (k != "foreign" or st[k].get("expected") == today)]      # 外資金額照「應有日期」抓，表列時間前只會抓到前一天
    if due:
        job_poll(quick=set(due))
    return due


def _taifex_rest_due(now: datetime) -> bool:
    """12/31：期貨到了、選擇權／Put/Call 比／大額交易人還沒到，也繼續試（原本期貨一到就停）。"""
    try:
        import taifex
        return bool(15 <= now.hour < 21 and taifex._same_day(now) and taifex.pending(now=now))
    except Exception:
        return False


def job_poll(quick: Optional[set] = None) -> Dict:
    """公布時段每 5 分鐘（quick：只抓指定的幾項，見 job_quick）：只重抓還沒到應有日期的那幾種資料（同一來源至少隔 _RETRY_COOLDOWN_SEC）。"""
    now = now_tpe()
    _st_all = status(now)
    try:
        # 抓取模組（12/25）：記下每項資料「試了還沒有」與「第一次看到」的時間，學實際公布時間（影子模式不改試抓時程）。
        # 開頭記一次（別的工作已經抓到的），這一輪補抓完再記一次（這一輪試了有沒有拿到）
        from crawler import planner as _planner
        _planner.learn_from_freshness(_st_all, now)
        from crawler import ledger as _ledger, validate as _validate
        # 跨來源對帳可能要問 FinMind（一天最多 3 次）：放背景執行緒，不拖慢這一輪的補抓（Codex 12/25）
        threading.Thread(target=_validate.daily_cross, args=(now,), daemon=True, name="crawler-cross").start()
        _validate.record()
        _ledger.flush()
    except Exception:
        pass
    st = {i["key"]: i for i in _st_all["items"]}
    # 12/20 整合審查：日曆不確定時所有項目都是 unknown，不因此每輪全部重打外部來源（休市日也會）；只重抓確定落後或日期異常的
    _cal_unc = _st_all.get("calendar") == "uncertain"
    did = []

    early = {k for k, it in st.items() if early_due(it, now)}
    if _taifex_rest_due(now):
        early.add("taifex")

    def late(k):
        if quick is not None:
            if k not in quick:
                return False
            _last_try[k] = time.time()
            return True
        # 12/20 D01：日期異常（未來日期、格式不合法）也重抓一次，讓正確的資料有機會蓋掉（同樣受冷卻間隔限制）
        _ok_st = ("late", "abnormal") if _cal_unc else ("late", "unknown", "abnormal")
        if st.get(k, {}).get("status") not in _ok_st and k not in early:
            return False
        if _paid_back(k, now):
            return False
        t = time.time()
        if t - _last_try.get(k, 0.0) < _RETRY_COOLDOWN_SEC:
            return False                  # 冷卻中：剛試過、仍未到應有日期，先不重打外部來源
        _last_try[k] = t
        return True

    # ★ 2026-12-04（資料新鮮度稽核 B6）：原本六種資料依序抓，期交所最壞要等數分鐘，後面證交所的資料全被卡住。
    # 先在主執行緒決定哪些要補抓（_last_try 只在這裡改），再分三組同時跑：期交所／證交所（依序，避免同時打太多請求）／日行情。
    # 上一輪逾時仍在背景跑的那組，這輪整組跳過（不重複打同一來源、不累積執行緒），也不更新它的重試時間
    with _inflight_lock:
        busy = {g for g, f in _inflight.items() if not f.done()}
    gkeys = {"taifex": ("taifex",), "twse": ("inst", "foreign", "margin", "foreign_holding"), "quote": ("quote",)}
    skip = {k for g in busy for k in gkeys[g]}
    want = {k: (k not in skip) and late(k) for k in ("taifex", "inst", "foreign", "margin", "foreign_holding")}
    want["quote"] = ("quote" not in skip) and (late("tse_quote") or late("otc_quote"))
    early_q = quick is None and "quote" not in skip and (14, 40) <= (now.hour, now.minute) < (16, 30)      # 12/28 收盤行情提早看一次（stock_universe.early_refresh 自己判斷交易日與日期）
    did_lock = threading.Lock()

    def _did(x):
        with did_lock:
            did.append(x)

    def g_taifex():
        try:
            if want["taifex"]:
                import taifex
                from state_store import store
                taifex.update_hist(store, taifex.get_taifex(force=True))
                _did("taifex")
        except Exception as e:
            logger.warning(f"freshness taifex: {e}")

    def g_twse():
        try:
            if want["inst"]:
                from data_fetcher import collect_inst_daily
                from state_store import store
                _d_inst = (now.strftime("%Y%m%d") if ("inst" in early or quick or not st["inst"].get("expected"))   # 應有日期未知（日曆不確定）時不對 None 取字串
                           else st["inst"]["expected"].replace("-", ""))
                n, _st_inst = collect_inst_daily(_d_inst, store)
                _did(f"inst({n})")
                if n:
                    import data_fetcher as df
                    df._cache_clear("inst_today")
        except Exception as e:
            logger.warning(f"freshness inst: {e}")
        try:
            if want["foreign"]:
                import data_fetcher as df
                df._cache_clear("foreign_total"); df._cache_clear("market_overview")
                df.fetch_foreign_total_flow()
                _did("foreign")
        except Exception as e:
            logger.warning(f"freshness foreign: {e}")
        try:
            if want["margin"]:
                import data_fetcher as df
                df._cache_clear("margin_change"); df._cache_clear("margin_change_fail"); df._cache_clear("market_overview")
                df.fetch_margin_change()
                _did("margin")
        except Exception as e:
            logger.warning(f"freshness margin: {e}")
        try:
            if want["foreign_holding"]:
                import company_info
                # ★ 12/05 Codex 稽核：原本直接刪掉快取，這次重抓若失敗就連上一份資料都沒有（頁面變空白）。
                # 改為只讓快取過期：重抓失敗時 company_info._cached 會沿用上一份並標 stale。
                _e = company_info._cache.get("qfiis")
                if _e:
                    _e["at"] = 0
                    _e["retry_at"] = None
                company_info.get_foreign_holding("2330")
                _did("foreign_holding")
        except Exception as e:
            logger.warning(f"freshness foreign_holding: {e}")

    def g_quote():
        try:
            if want["quote"]:
                from stock_universe import refresh_if_date_stale
                if refresh_if_date_stale():
                    _did("universe")
            elif early_q:
                from stock_universe import early_refresh, refresh_if_date_stale
                if (now.hour, now.minute) < (15, 30):
                    if early_refresh(now):
                        _did("universe_early")
                elif refresh_if_date_stale():                # 提早更新的那份在 15:30 後一定再抓一次定案
                    _did("universe")
        except Exception as e:
            logger.warning(f"freshness universe: {e}")

    groups = [(n, g) for n, g, on in (("taifex", g_taifex, want["taifex"]),
                                      ("twse", g_twse, any(want[k] for k in gkeys["twse"])),
                                      ("quote", g_quote, want["quote"] or early_q)) if on]
    if groups:
        ex = ThreadPoolExecutor(max_workers=len(groups), thread_name_prefix="fresh")
        futs = []
        with _inflight_lock:
            for n, g in groups:
                _inflight[n] = f = ex.submit(g)
                futs.append(f)
        wait(futs, timeout=_POLL_WAIT_SEC)     # 逾時就先回報，慢的那組在背景跑完（下一輪看 _inflight 整組跳過）
        ex.shutdown(wait=False)
    st2 = None
    try:
        now2 = now_tpe()
        st2 = status(now2)
        tried = {k for k in gkeys["taifex"] + gkeys["twse"] if want[k]} | ({"tse_quote", "otc_quote"} if want["quote"] else {"tse_quote"} if early_q else set())
        with _inflight_lock:                       # 還在背景跑的那組結果未定，不當成「試了沒有」
            tried -= {k for g, f in _inflight.items() if not f.done()
                      for k in (("tse_quote", "otc_quote") if g == "quote" else gkeys[g])}
        from crawler import planner as _planner
        _planner.learn_from_freshness(st2, now2, tried=tried, since=now.timestamp(), quick=quick is not None)
        from crawler import proposals as _proposals
        _proposals.track_effect(now2.strftime("%Y-%m-%d"))
        from crawler import tune as _tune
        _tune.daily(now2)
    except Exception as e:
        logger.debug(f"freshness learn: {e}")
    if did:
        try:
            import protect
            protect.clear_cache()
        except Exception:
            pass
        logger.info(f"資料新鮮度補抓：{did}")
    try:
        log_summary(st=st2)
    except Exception as e:
        logger.warning(f"freshness summary: {e}")
    try:
        od = overdue()
    except Exception as e:
        logger.warning(f"freshness overdue: {e}")
        od = []
    return {"did": list(did), "overdue": od}


_last_summary = {"v": None}


def log_summary(force: bool = False, st: Optional[Dict] = None) -> str:
    """把各資料目前日期寫進伺服器紀錄（狀態有變才寫），方便從 Render log 直接核對資料是否最新。"""
    st = st or status()
    line = "；".join(f"{i.get('name', i.get('key'))} {i.get('date') or '無'}"
                    f"{'' if i.get('status') == 'ok' else '（應為 ' + str(i.get('expected')) + '）'}" for i in st["items"])
    if force or line != _last_summary["v"]:
        _last_summary["v"] = line
        ok = sum(1 for i in st["items"] if i.get("status") == "ok")
        logger.info(f"資料新鮮度 {ok}/{len(st['items'])} 最新：{line}")
    return line


_bg = {"running": False, "last": 0.0}
_bg_lock = __import__("threading").Lock()


def kick_background(min_gap: float = 60.0) -> bool:
    """非阻塞：背景執行一次 job_poll()。同時間只跑一個，且距上次至少 min_gap 秒。"""
    import threading
    with _bg_lock:
        if _bg["running"] or time.time() - _bg["last"] < min_gap:
            return False
        _bg["running"], _bg["last"] = True, time.time()

    def _run():
        try:
            job_poll()
        except Exception as e:
            logger.warning(f"freshness background: {e}")
        finally:
            _bg["running"] = False
    threading.Thread(target=_run, daemon=True).start()
    return True
