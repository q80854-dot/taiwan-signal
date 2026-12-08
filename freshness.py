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
import threading
import time
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import datetime, timedelta, timezone
from typing import Callable, Dict, List, Optional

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


def now_tpe() -> datetime:
    return datetime.now(timezone.utc) + timedelta(hours=8)


def _is_holiday(d: datetime) -> bool:
    try:
        from data_fetcher import _is_tw_market_holiday
        return bool(_is_tw_market_holiday(d))
    except Exception:
        return False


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


def current_dates() -> Dict[str, Optional[str]]:
    """各資料目前拿到的日期（只讀快取／資料庫）。"""
    out: Dict[str, Optional[str]] = {}
    try:
        from state_store import store
    except Exception:
        store = None
    try:
        snap = store.get_meta("intraday_snapshot") or {} if store else {}
        out["intraday"] = max(((v or {}).get("date") or "" for v in (snap.get("indices") or {}).values()), default="") or None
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
                t = t.astimezone(timezone.utc) + timedelta(hours=8)
            out["scan"] = t.strftime("%Y-%m-%d")
        else:
            out["scan"] = None
    except Exception:
        out["scan"] = None
    return out


def status(now: Optional[datetime] = None, dates: Optional[Dict[str, Optional[str]]] = None) -> Dict:
    now = now or now_tpe()
    dates = dates if dates is not None else current_dates()
    items: List[Dict] = []
    for key, name, src, hm in DATASETS:
        exp = expected_date(hm, now)
        d = dates.get(key)
        st = "unknown" if not d else ("ok" if d >= exp else "late")
        items.append({"key": key, "name": name, "source": src, "publish": hm, "date": d, "expected": exp, "status": st})
    return {"at": time.time(), "now": now.strftime("%Y-%m-%d %H:%M"), "items": items,
            "version": "|".join(f"{i['key']}={i['date']}" for i in items),
            "late": [i["key"] for i in items if i["status"] == "late"]}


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


def early_due(item: Dict, now: datetime, holiday: Callable[[datetime], bool] = _is_holiday) -> bool:
    hm = EARLY_TRY.get(item.get("key"))
    if not hm or item.get("status") != "ok" or not is_trading_day(now, holiday):
        return False
    h, m = (int(x) for x in hm.split(":"))
    today = now.strftime("%Y-%m-%d")
    return (now.hour, now.minute) >= (h, m) and (item.get("date") or "") < today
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


def job_poll() -> Dict:
    """公布時段每 10 分鐘：只重抓還沒到應有日期的那幾種資料（同一來源至少隔 _RETRY_COOLDOWN_SEC）。"""
    now = now_tpe()
    st = {i["key"]: i for i in status(now)["items"]}
    did = []

    early = {k for k, it in st.items() if early_due(it, now)}

    def late(k):
        if st.get(k, {}).get("status") not in ("late", "unknown") and k not in early:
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
                _d_inst = now.strftime("%Y%m%d") if "inst" in early else st["inst"]["expected"].replace("-", "")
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
        except Exception as e:
            logger.warning(f"freshness universe: {e}")

    groups = [(n, g) for n, g, on in (("taifex", g_taifex, want["taifex"]),
                                      ("twse", g_twse, any(want[k] for k in gkeys["twse"])),
                                      ("quote", g_quote, want["quote"])) if on]
    if groups:
        ex = ThreadPoolExecutor(max_workers=len(groups), thread_name_prefix="fresh")
        futs = []
        with _inflight_lock:
            for n, g in groups:
                _inflight[n] = f = ex.submit(g)
                futs.append(f)
        wait(futs, timeout=_POLL_WAIT_SEC)     # 逾時就先回報，慢的那組在背景跑完（下一輪看 _inflight 整組跳過）
        ex.shutdown(wait=False)
    if did:
        try:
            import protect
            protect.clear_cache()
        except Exception:
            pass
        logger.info(f"資料新鮮度補抓：{did}")
    try:
        log_summary()
    except Exception as e:
        logger.warning(f"freshness summary: {e}")
    try:
        od = overdue()
    except Exception as e:
        logger.warning(f"freshness overdue: {e}")
        od = []
    return {"did": list(did), "overdue": od}


_last_summary = {"v": None}


def log_summary(force: bool = False) -> str:
    """把各資料目前日期寫進伺服器紀錄（狀態有變才寫），方便從 Render log 直接核對資料是否最新。"""
    st = status()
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
