"""證交所補充資料：交易限制旗標、借券／融券餘額、當沖標的、可借券股數。

來源（全為證交所官方，欄位 2026-10-07 以瀏覽器實測）：
  OpenAPI exchangeReport/TWTAWU   暫停交易證券（Code, TradingHaltDate/Time, TradingResumptionDate/Time；民國年 YYYMMDD）
  OpenAPI exchangeReport/TWT85U   證券變更交易（分盤交易／全額交割類，Code）
  OpenAPI exchangeReport/BFI84U   停資停券預告（Code, StartDate, EndDate, Reason）
  OpenAPI exchangeReport/TWT88U   新上市首五日無漲跌幅（SecurCode, 5thTradingDate）
  OpenAPI exchangeReport/TWTB4U   當日沖銷標的（Code, Suspension=Y 表暫停先賣後買）
  OpenAPI SBL/TWT96U              當日可借券賣出股數（TWSECode/GRETAICode，含上櫃）
  RWD marginTrading/TWT93U        融券＋借券賣出餘額（逐日，可帶 date）
上櫃（TPEx OpenAPI，欄位 2026-10-07 以瀏覽器實測）：
  tpex_disposal_information       處置有價證券（SecuritiesCompanyCode, DispositionPeriod, DispositionReasons；民國年 YYYMMDD）
  tpex_trading_warning_information 注意股票（SecuritiesCompanyCode, TradingInformation）
  tpex_cmode                      變更交易／分盤／管理股票／停止交易（AlteredTrading, PeriodicTrading, ManagedStock, SuspensionOfTrading；值為全形「Ｙ」）
  tpex_spendi_today               當日公布暫停／恢復交易
"""
import logging
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

import market_history

logger = logging.getLogger(__name__)

HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; TaiwanSignal/1.0)", "Accept": "application/json"}
OPENAPI = "https://openapi.twse.com.tw/v1/"
TPEX = "https://www.tpex.org.tw/openapi/v1/"
TWT93U = "https://www.twse.com.tw/rwd/zh/marginTrading/TWT93U?response=json&date={d}"

_TTL = 900
_cache = {"ts": 0.0, "v": None}
_lock = threading.Lock()
_status = {"last_ok": None, "last_error": None, "counts": {}, "last_try": None, "sources": {}}
_ALL_FAIL_RETRY = 120       # 2026-12-26 S06：10 個來源全失敗且沒有上一份名單時，隔幾秒可再試（不等滿 15 分鐘）


def _roc(s) -> Optional[str]:
    """'1150813' → '2026-08-13'；格式不對回傳 None。"""
    s = re.sub(r"\D", "", str(s or ""))
    if len(s) != 7:
        return None
    return f"{int(s[:3]) + 1911:04d}-{s[3:5]}-{s[5:7]}"


def _tm(s) -> str:
    s = re.sub(r"\D", "", str(s or "")).ljust(6, "0")[:6]
    return f"{s[:2]}:{s[2:4]}:{s[4:6]}"


def _num(x) -> Optional[int]:
    try:
        return int(float(str(x).replace(",", "").strip()))
    except Exception:
        return None


TPEX_RETRY_WAIT = 5.0
# 1/2（12/31 19:03～19:06 日誌）：證交所開放資料整台沒有回應時，後面每一項照樣各等 20 秒、全部失敗，要到下一輪才再問。
# 同一個來源連續 2 項沒有回應，後面的先不送；整輪跑完隔一會兒再把沒拿到的補問一次，還是沒回應就停（沿用上一份）。
NO_ANSWER_MAX, AGAIN_PAUSE = 2, 20.0


def _get(url: str, timeout: int = 20):
    import twse_http      # 證交所主站網址：主機失敗改用備用主機 wwwc.twse.com.tw
    from engine import client      # 12/27：OpenAPI 走共用抓取入口（總時間、大小上限，被拒絕就停手）
    _g = twse_http.get if twse_http.alt_url(url) else client.get
    try:
        r = _g(url, headers=HEADERS, timeout=timeout)
    except client.BLIPS as e:                         # 1/1：只收到一半也算
        # ★ 2026-12-24 穩定度：櫃買中心主機晚間常讀取逾時（Render 日誌 21:37、21:45「上櫃處置注意 Read timed out」）。
        # 櫃買沒有備用主機，同一個官方網址等幾秒再試一次；再失敗照舊記為這一項失敗（不補資料）。
        if not url.startswith(TPEX) or getattr(e, "asked_twice", False):      # 共用入口已經補問過的不再問
            raise
        time.sleep(TPEX_RETRY_WAIT)
        r = client.once_more(lambda: _g(url, headers=HEADERS, timeout=timeout))
    if r.status_code != 200:
        raise RuntimeError(f"HTTP {r.status_code}")
    return r.json()


def _get_list(url: str):
    """平常一定有內容的限制名單（處置、變更交易）：回空清單當成這次沒讀到，照失敗處理（沿用上一份），
    不當成「沒有任何股票受限制」。證交所真的沒有資料時會回一列空白，不是空清單。"""
    rows = _get(url)
    if not isinstance(rows, list) or not rows:
        raise RuntimeError("官方回空清單")
    return rows


def _now_tpe() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(hours=8)


def build_flags(now: Optional[datetime] = None) -> Dict:
    """抓所有旗標類資料；單一來源失敗不影響其他，失敗項目記錄在 errors。"""
    now = now or _now_tpe()
    today = now.strftime("%Y-%m-%d")
    now_s = now.strftime("%Y-%m-%d %H:%M:%S")
    out = {"date": today, "at": time.time(), "halt": {}, "altered": [], "margin_stop": {}, "margin_stop_next": {},
           "no_limit": [], "daytrade_ok": [], "daytrade_suspended": [], "sbl_avail": {},
           "otc_disposal": {}, "otc_attention": {}, "twse_disposal": {}, "twse_attention": {}, "names": {}, "altered_info": {}, "errors": []}

    def named(r, code, mk):
        n = str(r.get("Name") or r.get("CompanyName") or "").strip()
        if code and (n or code not in out["names"]):
            out["names"][code] = [n, mk]

    def put_disposal(key, code, d):
        """同一檔可能有兩段處置期間（前一段還沒結束又被處置）：留結束日較晚的那一段，不因列出順序被舊的蓋掉。"""
        from stock_events import parse_period
        old = out[key].get(code)
        if not old or (parse_period(d["period"])[1] or "") >= (parse_period(old["period"])[1] or ""):
            out[key][code] = d

    from engine.client import BLIPS
    silent: Dict[str, int] = {}                # 來源 → 連續幾項沒有回應
    again: List[str] = []                      # 沒有回應或先沒問的，最後補問

    def run(name, fn):
        org = "櫃買中心" if name.startswith("上櫃") else "證交所"
        src = _status["sources"].setdefault(name, {"last_ok": None, "last_error": None})
        if silent.get(org, 0) >= NO_ANSWER_MAX:
            src["last_error"] = "NoAnswer"
            out["errors"].append(f"{name}: {org}連續沒有回應，先不問")
            again.append(name)
            return
        src["last_try"] = time.time()
        try:
            fn()
            src["last_ok"], src["last_error"], silent[org] = time.time(), None, 0
        except Exception as e:
            src["last_error"] = type(e).__name__
            out["errors"].append(f"{name}: {e}")
            logger.warning(f"market_extras {name}: {e}")
            silent[org] = silent.get(org, 0) + 1 if isinstance(e, BLIPS) else 0
            if isinstance(e, BLIPS):
                again.append(name)

    def halts():
        for r in _get(OPENAPI + "exchangeReport/TWTAWU"):
            code = str(r.get("Code", "")).strip()
            hd, rd = _roc(r.get("TradingHaltDate")), _roc(r.get("TradingResumptionDate"))
            if not code or not hd:
                continue
            start = f"{hd} {_tm(r.get('TradingHaltTime'))}"
            end = f"{rd} {_tm(r.get('TradingResumptionTime'))}" if rd else None
            if start <= now_s and (end is None or end > now_s):
                out["halt"][code] = {"from": start, "to": end}
                named(r, code, "TSE")

    def altered():
        rows = [r for r in _get_list(OPENAPI + "exchangeReport/TWT85U") if r.get("Code")]
        out["altered"] = sorted(set(out["altered"]) | {str(r.get("Code", "")).strip() for r in rows})      # 補問時上櫃的已經在裡面
        for r in rows:
            named(r, str(r["Code"]).strip(), "TSE")

    def mstop():
        for r in _get(OPENAPI + "exchangeReport/BFI84U"):
            code, s, e = str(r.get("Code", "")).strip(), _roc(r.get("StartDate")), _roc(r.get("EndDate"))
            if code and s and e and today <= e:            # 官方是預告表：還沒開始的另外放，不算目前的限制
                out["margin_stop" if s <= today else "margin_stop_next"].setdefault(code, {"from": s, "to": e, "reason": r.get("Reason", "")})
                named(r, code, "TSE")

    def nolimit():
        out["no_limit"] = sorted({str(r.get("SecurCode", "")).strip() for r in _get(OPENAPI + "exchangeReport/TWT88U")
                                  if r.get("SecurCode") and (_roc(r.get("5thTradingDate")) or "0") >= today})

    def daytrade():
        ok, sus = [], []
        for r in _get(OPENAPI + "exchangeReport/TWTB4U"):
            c = str(r.get("Code", "")).strip()
            if c:
                ok.append(c)
                if str(r.get("Suspension", "")).strip().upper() == "Y":
                    sus.append(c)
        out["daytrade_ok"], out["daytrade_suspended"] = sorted(ok), sorted(sus)

    def sbl():
        for r in _get(OPENAPI + "SBL/TWT96U"):
            for ck, vk in (("TWSECode", "TWSEAvailableVolume"), ("GRETAICode", "GRETAIAvailableVolume")):
                c, v = str(r.get(ck, "")).strip(), _num(r.get(vk))
                if c and v is not None:
                    out["sbl_avail"][c] = v

    def _yes(v) -> bool:
        return str(v or "").strip() in ("Y", "y", "Ｙ")

    def _rows_then_raise(url, bad):
        """處置和注意是兩份名單：處置讀不到時注意照樣要讀，最後再把這個來源記為失敗。"""
        try:
            return _get_list(url)
        except Exception as e:
            bad.append(e)
            return []

    def otc_watch():
        bad = []
        for r in _rows_then_raise(TPEX + "tpex_disposal_information", bad):
            c = str(r.get("SecuritiesCompanyCode", "")).strip()
            if c:
                put_disposal("otc_disposal", c, {"name": str(r.get("CompanyName", "")).strip(),
                                                 "period": str(r.get("DispositionPeriod", "")).strip(),
                                                 "reason": str(r.get("DispositionReasons", "")).strip()[:80],
                                                 "detail": str(r.get("DisposalCondition", "")).strip()[:800],
                                                 "announced": _roc(r.get("Date")) or ""})
        for r in _get(TPEX + "tpex_trading_warning_information"):
            c = str(r.get("SecuritiesCompanyCode", "")).strip()
            if c:
                out["otc_attention"][c] = {"name": str(r.get("CompanyName", "")).strip(),
                                           "period": _roc(r.get("Date")) or "",
                                           "reason": str(r.get("TradingInformation", "")).strip()[:300]}
        if bad:
            raise bad[0]

    def twse_watch():
        # ★ 2026-11-30：上市處置／注意股的原因、期間、措施（證交所 OpenAPI announcement/punish、notice）。
        # 原本上市只存代號（stock_universe.BLACKLIST_CODES，用於掃描排除），畫面只能顯示「處置／注意」四個字。
        # 這裡只供顯示與自選股警示，不改變掃描排除名單。
        bad = []
        for r in _rows_then_raise(OPENAPI + "announcement/punish", bad):
            c = str(r.get("Code", "")).strip()
            if c:
                put_disposal("twse_disposal", c, {"name": str(r.get("Name", "")).strip(),
                                                  "period": str(r.get("DispositionPeriod", "")).strip(),
                                                  "reason": str(r.get("ReasonsOfDisposition", "")).strip(),
                                                  "measures": str(r.get("DispositionMeasures", "")).strip(),
                                                  "detail": str(r.get("Detail", "")).strip()[:800],
                                                  "announced": _roc(r.get("Date")) or ""})
        got: Dict[str, Dict] = {}                            # 整份讀完才放進去：補問時才不會把原因重複接一次
        for r in _get(OPENAPI + "announcement/notice"):
            c = str(r.get("Code", "")).strip()
            if not c:
                continue
            info = str(r.get("TradingInfoForAttention", "")).strip()
            prev = got.get(c)
            got[c] = {"name": str(r.get("Name", "")).strip(),
                                        "period": _roc(r.get("Date")) or "",
                                        "reason": ((prev["reason"] + "；") if prev and prev.get("reason") else "") + info[:200],
                                        "count": str(r.get("NumberOfAnnouncement", "")).strip()}
        out["twse_attention"] = got
        if bad:
            raise bad[0]

    def otc_cmode():
        alt = set(out["altered"])
        for r in _get_list(TPEX + "tpex_cmode"):
            c = str(r.get("SecuritiesCompanyCode", "")).strip()
            if not c:
                continue
            if _yes(r.get("SuspensionOfTrading")):
                out["halt"].setdefault(c, {"from": _roc(r.get("Date")) or today, "to": None, "since": False})   # 官方只給名單日期，不是暫停起日
                named(r, c, "OTC")
            if any(_yes(r.get(k)) for k in ("AlteredTrading", "PeriodicTrading", "ManagedStock")):
                alt.add(c)
                named(r, c, "OTC")
                out["altered_info"][c] = {"every": _num(r.get("MatchingFrequency")), "managed": _yes(r.get("ManagedStock"))}
        out["altered"] = sorted(alt)

    def otc_halt_today():
        for r in _get(TPEX + "tpex_spendi_today"):
            c = str(r.get("SecuritiesCompanyCode", "")).strip()
            if c and str(r.get("暫停交易", "")).strip() and not str(r.get("恢復交易", "")).strip():
                out["halt"].setdefault(c, {"from": today, "to": None})
                named(r, c, "OTC")

    jobs = (("暫停交易", halts), ("變更交易", altered), ("停資停券", mstop), ("首五日無漲跌幅", nolimit),
            ("當沖標的", daytrade), ("可借券", sbl),
            ("上櫃處置注意", otc_watch), ("上櫃變更交易", otc_cmode), ("上櫃暫停交易", otc_halt_today),
            ("上市處置注意", twse_watch))
    for n, f in jobs:
        run(n, f)
    import req_budget
    if again and not req_budget.in_request():
        time.sleep(AGAIN_PAUSE)
        todo = set(again)
        again.clear()
        silent.update({k: NO_ANSWER_MAX - 1 for k in silent})           # 補問時第一項就沒有回應，同一個來源其餘的不再送
        for n, f in jobs:
            if n in todo:
                out["errors"] = [e for e in out["errors"] if e.split(":", 1)[0] != n]
                run(n, f)
        logger.info(f"market_extras 補問 {len(todo)} 項，拿到 {len(todo - {e.split(':', 1)[0] for e in out['errors']})} 項")
    return out


_build_lock = threading.Lock()


def get_flags(force: bool = False) -> Dict:
    """15 分鐘記憶體快取；整批失敗時沿用舊資料（不回空，避免誤放行）。
    ★ 2026-12-03 速度稽核：過期時同一時間只讓一個請求去抓 10 個官方來源（原本多個請求同時各抓一輪，
    一波卡 30 秒以上、還把 TPEx 打到斷線）；別的請求在有舊資料時先用舊資料，沒有才排隊等同一次結果。"""
    with _lock:
        if not force and _cache["v"] and time.time() - _cache["ts"] < _TTL:
            return _cache["v"]
        # 舊資料只在 1 小時內可直接沿用（掃描剔除處置／注意股靠它；太舊就排隊等這一輪結果，不拿前一晚的名單）
        stale = _cache["v"] if time.time() - _cache["ts"] < 3600 else None
    if stale and not force:
        if not _build_lock.acquire(blocking=False):
            return stale
    else:
        _build_lock.acquire()
    try:
        with _lock:     # 等鎖期間別人可能已經更新好了
            if not force and _cache["v"] and time.time() - _cache["ts"] < _TTL:
                return _cache["v"]
        return _get_flags_build()
    finally:
        _build_lock.release()


_WEB_WAIT = 3.0


def flags_state(v: Optional[Dict]) -> str:
    """這份名單能不能拿來說「沒有限制」：ok＝可以；partial＝部分來源這次失敗（該欄位沿用上一份）；
    unavailable＝沒有任何可用的名單（空的是不知道，不是沒有）。"""
    if not v or v.get("unavailable") or not v.get("date"):
        return "unavailable"
    need = {n for names in _EXCLUDE_SOURCES.values() for n in names}      # 只看限制類來源；當沖、可借券名單失敗不影響「有沒有限制」
    return "partial" if _failed_names(v) & need else "ok"


def kick_web() -> None:
    """網頁請求一開始先排背景更新（名單過期時），和這個請求的其他工作同時進行；不等。"""
    try:
        import req_budget as _rb
        if _rb.in_request() and not (_cache["v"] and time.time() - _cache["ts"] < _TTL):
            _rb.kick("market_extras_flags", get_flags)
    except Exception as e:
        logger.debug(f"market_extras kick: {type(e).__name__}")


def get_flags_web(budget: float = _WEB_WAIT):
    """★ 2026-12-27：給網頁請求（自選股、個股頁）用的 get_flags()，最多等 budget 秒。回傳 (名單, 狀態)。
    實測 10 個官方來源逾時時，每個開自選股的人各等 55 秒以上，十幾人就占滿全站執行緒。
    背景抓（與 /api/market_extras 同一份、同時只抓一次），等不到 → 上一份名單（記憶體，或資料庫最後一份全部成功的；
    帶它自己的 date）；都沒有 → ({}, state=pending)，呼叫端必須標「名單讀取中」，不可當成沒有限制。
    狀態：{"state": ok／partial／stale／pending／unavailable, "date": 名單日期}。
    不是網頁請求（排程、掃描）→ 照舊同步呼叫 get_flags()。"""
    import req_budget as _rb

    def _st(v, state=None):
        return v or {}, {"state": state or flags_state(v), "date": (v or {}).get("date")}
    if not _rb.in_request():
        return _st(get_flags())
    with _lock:
        v, ts = _cache["v"], _cache["ts"]
    if v and time.time() - ts < _TTL:
        return _st(v)
    if v and not v.get("unavailable") and time.time() - ts < 3600:
        _rb.kick("market_extras_flags", get_flags)          # 1 小時內的先用（與 get_flags 在別人更新時的做法相同），背景換新
        return _st(v)
    try:
        return _st(_rb.run("market_extras_flags", get_flags, budget))
    except _rb.Pending:
        pass
    prev = v if (v and not v.get("unavailable")) else _load_last_good()
    return _st(prev, "stale") if prev else ({}, {"state": "pending", "date": None})


def _get_flags_build() -> Dict:
    try:
        _status["last_try"] = time.time()
        v = build_flags()
        n_ok = 10 - len(v["errors"])
        prev = _cache["v"] or _load_last_good()
        if n_ok <= 0 and prev:
            _status["last_error"] = "; ".join(v["errors"])[:200]
            return prev
        if n_ok <= 0:
            # ★ 2026-12-26 S06：全失敗又沒有上一份——空清單是「不知道」，不是「沒有暫停／處置股」。
            # 不更新成功時間、標 unavailable，並讓快取很快過期（原本記成剛更新成功，15 分鐘內不再試）。
            v["unavailable"] = True
            with _lock:
                _cache["v"], _cache["ts"] = v, time.time() - _TTL + _ALL_FAIL_RETRY
            _status["last_error"] = "; ".join(v["errors"])[:200]
            logger.error("market_extras：10 個官方名單來源全部失敗且沒有上一份名單，資格狀態未知")
            return v
        if v["errors"] and prev:
            # ★ 2026-11-29 資料源備援 B12：原本只要 9 個來源有 1 個成功就整份覆蓋，失敗來源的名單（例如上櫃處置股）
            # 被清空、處置股被放回掃描池。改為：排除類名單與上一份成功結果取聯集（寧可多擋一天也不漏擋），
            # 資訊類欄位沿用上一份；並標出本次失敗的來源。
            v = _merge_prev(v, prev)
        elif not v["errors"]:
            _save_last_good(v)
        with _lock:
            _cache["v"], _cache["ts"] = v, time.time()
        _status["last_ok"] = time.time()
        _status["last_error"] = "; ".join(v["errors"])[:200] or None
        _status["counts"] = {"halt": len(v["halt"]), "altered": len(v["altered"]), "margin_stop": len(v["margin_stop"]),
                             "no_limit": len(v["no_limit"]), "daytrade_ok": len(v["daytrade_ok"]),
                             "sbl_avail": len(v["sbl_avail"]),
                             "otc_disposal": len(v["otc_disposal"]), "otc_attention": len(v["otc_attention"]),
                             "twse_disposal": len(v.get("twse_disposal") or {}), "twse_attention": len(v.get("twse_attention") or {})}
        return v
    except Exception as e:
        _status["last_error"] = str(e)
        return _cache["v"] or {"date": None, "halt": {}, "altered": [], "margin_stop": {}, "no_limit": [],
                               "daytrade_ok": [], "daytrade_suspended": [], "sbl_avail": {},
                               "otc_disposal": {}, "otc_attention": {}, "errors": [str(e)]}


_EXCLUDE_DICT_KEYS = ("halt", "otc_disposal", "otc_attention", "twse_disposal", "twse_attention")
_EXCLUDE_LIST_KEYS = ("altered",)
_INFO_KEYS = {"停資停券": ("margin_stop", "margin_stop_next"), "首五日無漲跌幅": ("no_limit",), "當沖標的": ("daytrade_ok", "daytrade_suspended"),
              "可借券": ("sbl_avail",)}


# ★ 12/26 健檢：排除類名單原本只要 10 個來源有任一個失敗，就整份和上一份取聯集；上一份本身又是聯集過的，
# 已解除處置／注意／暫停的股票會一直留在名單上（要等某一輪 10 個來源全部成功才清掉）。
# 改為只有「負責該欄位的來源」這次失敗時才沿用上一份該欄位；成功的來源以這次結果為準。
_EXCLUDE_SOURCES = {"halt": ("暫停交易", "上櫃變更交易", "上櫃暫停交易"),
                    "altered": ("變更交易", "上櫃變更交易"),
                    "otc_disposal": ("上櫃處置注意",), "otc_attention": ("上櫃處置注意",),
                    "twse_disposal": ("上市處置注意",), "twse_attention": ("上市處置注意",)}


def _failed_names(v: Dict) -> set:
    return {str(e).split(":", 1)[0].strip() for e in (v.get("errors") or [])}


def _merge_prev(v: Dict, prev: Dict) -> Dict:
    out = dict(v)
    bad = _failed_names(v)
    for k in _EXCLUDE_DICT_KEYS:
        if not bad & set(_EXCLUDE_SOURCES.get(k, ())):
            continue                              # 負責這個欄位的來源都成功：以這次為準
        merged = dict(prev.get(k) or {})
        merged.update(v.get(k) or {})
        out[k] = merged
    for k in _EXCLUDE_LIST_KEYS:
        if not bad & set(_EXCLUDE_SOURCES.get(k, ())):
            continue
        out[k] = sorted(set(prev.get(k) or []) | set(v.get(k) or []))
    failed = bad
    for k in ("names", "altered_info"):               # 顯示用的名稱與撮合間隔：這次沒有的沿用上一份
        out[k] = {**(prev.get(k) or {}), **(v.get(k) or {})}
    # 12/16 系統審查：沿用上一份的資訊類欄位原本只換內容、整份仍標今天日期 → 昨天的當沖資格、可借券被當成今天。
    # 改為逐欄記下沿用資料的原始日期（key_dates），個股彙整時一併帶出。
    kd = dict(v.get("key_dates") or {})
    pkd = prev.get("key_dates") or {}
    for name, keys in _INFO_KEYS.items():
        if name in failed:                      # 名稱完全相符（不用子字串，避免「變更交易」誤配「上櫃變更交易」）
            for k in keys:
                if k in prev:
                    out[k] = prev[k]
                    kd[k] = pkd.get(k) or prev.get("date")
    if kd:
        out["key_dates"] = kd
    out["stale_sources"] = list(v.get("errors") or [])
    return out


def _save_last_good(v: Dict):
    try:
        from state_store import store
        store.set_meta("market_flags_last_good", {"at": time.time(), "v": v})
    except Exception as e:
        logger.warning(f"market_extras _save_last_good: {e}")


def _load_last_good(max_age_sec: float = 3 * 86400):
    """系統每天 16:15 重啟、記憶體快取是空的；從資料庫取最後一份全部成功的名單（3 天內）。"""
    try:
        from state_store import store
        d = store.get_meta("market_flags_last_good", None) or {}
        if d.get("v") and time.time() - float(d.get("at") or 0) <= max_age_sec:
            return d["v"]
    except Exception as e:
        logger.warning(f"market_extras _load_last_good: {e}")
    return None


def hard_exclude_codes() -> set:
    """買不到或流動性極差、不該出訊號的標的：目前暫停交易中、分盤／變更交易（含上櫃）。"""
    f = get_flags()
    return set(f.get("halt", {}).keys()) | set(f.get("altered", []))


def otc_watch_codes() -> set:
    """上櫃處置＋注意股代號（與上市處置／注意股同樣排除，不出訊號）。"""
    f = get_flags()
    return set(f.get("otc_disposal", {}).keys()) | set(f.get("otc_attention", {}).keys())


def status() -> Dict:
    return dict(_status)


# ───────── 融券＋借券賣出餘額（逐日歷史，供 5 日變化） ─────────
def parse_twt93u(j: Dict) -> Dict[str, List[int]]:
    """→ {code: [融券今日餘額, 借券賣出今日餘額, 融券前日餘額, 借券前日餘額]}（單位：股）。"""
    out = {}
    if not j or j.get("stat") != "OK":
        return out
    for r in j.get("data") or []:
        if len(r) < 14:
            continue
        code = str(r[0]).strip()
        ms, ss, msp, ssp = _num(r[6]), _num(r[12]), _num(r[2]), _num(r[8])
        if code and ms is not None and ss is not None:
            out[code] = [ms, ss, msp, ssp]          # 1/2：前日欄缺值照實留空，不當成 0
    return out


def _open_day(d) -> bool:
    try:
        import freshness
        return freshness.is_trading_day(d)
    except Exception:
        return d.weekday() < 5


_SHORT_RECHECK = 2           # 已存的最近幾個交易日，每天再核對一次（官方會更正）
_short_checked: Dict[str, str] = {}      # 交易日 → 哪一天核對過


def _short_rows(j, iso: str, hist: Dict) -> Dict:
    """一天的表：日期要對得上、檔數不能明顯比其他天少（1/2：原本超過 500 檔就收，也沒有看回應的日期）。不合格回空。"""
    got = re.sub(r"\D", "", str((j or {}).get("date") or ""))
    if got != iso.replace("-", "") and (j or {}).get("data"):        # 1/2：沒有日期也不採用（不知道是哪一天的）
        logger.warning(f"融券／借券賣出餘額 {iso}：回應日期是 {got or '空白'}，不採用")
        return {}
    rows = parse_twt93u(j)
    full = max((len(v) for v in hist.values()), default=0)         # 重新核對時，同一天原本存的也算在內
    if len(rows) <= 500 or len(rows) < 0.8 * full:
        if rows:
            logger.warning(f"融券／借券賣出餘額 {iso}：只有 {len(rows)} 檔（平常 {full}），不採用，下次再取")
        return {}
    return rows


def update_short_hist(store, max_days: int = 8) -> Dict:
    """補齊最近交易日的融券／借券賣出餘額，存在 meta short_hist（保留 12 個交易日）；最近兩個已存的交易日每天再核對一次。"""
    hist = store.get_meta("short_hist") or {}
    added, fixed = [], []
    d = _now_tpe()
    today, again = d.strftime("%Y-%m-%d"), 0
    for _ in range(max_days + 6):
        if _open_day(d):                          # 12/27：官方休市日沒有報表，不再每次重問
            iso = d.strftime("%Y-%m-%d")
            new = iso not in hist
            recheck = not new and again < _SHORT_RECHECK
            again += recheck
            if new or recheck and _short_checked.get(iso) != today:
                try:
                    rows = _short_rows(_get(TWT93U.format(d=d.strftime("%Y%m%d")), timeout=25), iso, hist)
                    if rows:
                        _short_checked[iso] = today
                        if new or rows != hist[iso]:
                            (added if new else fixed).append(iso)
                            hist[iso] = rows
                except Exception as e:
                    logger.warning(f"update_short_hist {iso}: {e}")
        d -= timedelta(days=1)
    for k in sorted(hist.keys())[:-12]:
        hist.pop(k, None)
    for k in [k for k in _short_checked if k not in hist]:
        _short_checked.pop(k, None)
    if added or fixed:
        store.set_meta("short_hist", hist)
        logger.info(f"融券／借券賣出餘額歷史已更新：新增 {added}、更正 {fixed}，共 {len(hist)} 日")
    return {"added": added, "fixed": fixed, "days": sorted(hist.keys())}


def short_summary(hist: Dict, code: str, volume_lots: Optional[float] = None) -> Optional[Dict]:
    """個股融券／借券賣出餘額（張）、5 日變化、占成交量比。資料不足回傳 None。"""
    days = sorted(d for d in hist if code in hist[d])
    if not days:
        return None
    last = hist[days[-1]][code]
    # 變化要對到交易日曆上正好 5 個交易日前那天；那天沒有資料就不給（12/30：原本往前數 5 筆，中間缺一天會變成 6 日變化）。
    # 剛開始累積、還不到 5 天時用最早那天，天數照實寫。
    pv = market_history.prev_days(days[-1], 5)
    n = 5 if len(days) >= 6 or (len(pv) == 5 and pv[4] in days) else pv.index(days[0]) + 1 if days[0] in pv else 0
    base = hist[pv[n - 1]].get(code) if 0 < n <= len(pv) and pv[n - 1] in days else None
    s = {"date": days[-1],
         "margin_short_lots": round(last[0] / 1000, 1), "sbl_short_lots": round(last[1] / 1000, 1),
         "total_short_lots": round((last[0] + last[1]) / 1000, 1)}
    if base is not None:
        s["margin_short_chg_lots"] = round((last[0] - base[0]) / 1000, 1)
        s["sbl_short_chg_lots"] = round((last[1] - base[1]) / 1000, 1)
        s["chg_days"] = n
    if volume_lots and volume_lots > 0:
        s["short_vs_volume_days"] = round(s["total_short_lots"] / volume_lots, 2)   # 空單餘額相當於幾天的成交量
    return s


def stock_flags(code: str, volume_lots: Optional[float] = None, store=None) -> Dict:
    """單檔彙整：給研究頁、健康檢查、訊號備註共用。"""
    f, _fst = get_flags_web()
    out = {"code": code, "flags": [], "data_date": f.get("date"), "errors": f.get("errors", []), "status": _fst["state"]}
    if _fst["state"] in ("pending", "unavailable"):
        # 名單還沒拿到：明說不知道，不讓畫面看起來像「沒有任何限制」
        out["flags"].append({"key": "flags_pending", "level": "warn",
                             "text": "交易限制名單讀取中（暫停交易、變更交易、處置、注意），本次尚無法確認是否受限"})
    if code in f.get("halt", {}):
        h = f["halt"][code]
        out["flags"].append({"key": "halt", "level": "fail", "text": (f"暫停交易中（{h['from']} 起，預計恢復 {h['to'] or '未定'}）" if h.get("since", True) else
                                                                           f"暫停交易中（列在 {h['from']} 的官方名單，官方沒有提供起始日）")})
    if code in f.get("altered", []):
        out["flags"].append({"key": "altered", "level": "fail", "text": "變更交易（分盤交易／全額交割類），流動性與成交風險高"})
    if code in f.get("margin_stop", {}):
        m = f["margin_stop"][code]
        out["flags"].append({"key": "margin_stop", "level": "warn", "text": f"停資停券 {m['from']}～{m['to']}（{m['reason']}）"})
    out["margin_stop_next"] = (f.get("margin_stop_next") or {}).get(code)      # 預告，還沒開始
    if code in f.get("no_limit", []):
        out["flags"].append({"key": "no_limit", "level": "warn", "text": "新上市首五日無漲跌幅限制"})
    if code in f.get("daytrade_suspended", []):
        out["flags"].append({"key": "daytrade_suspended", "level": "info", "text": "暫停先賣後買當日沖銷"})
    # 12/06 稽核：TWTB4U 只涵蓋上市股票。上櫃股票、或名單沒抓到時，不能說「不可現股當沖」→ None（前端顯示「—」）
    dt_list = f.get("daytrade_ok") or []
    if code in dt_list:
        out["daytrade_ok"] = True
    else:
        mkt = None
        try:
            import company_info
            mkt = (company_info.get_profile(code) or {}).get("market")
        except Exception:
            pass
        out["daytrade_ok"] = False if (dt_list and mkt == "TSE") else None
    if code in f.get("sbl_avail", {}):
        out["sbl_avail_lots"] = round(f["sbl_avail"][code] / 1000, 1)
    # 沿用前一份的欄位：帶出它原本的資料日期（與整份 data_date 不同時才給）
    _kd = f.get("key_dates") or {}
    for k, ok in (("daytrade_ok", "daytrade_date"), ("sbl_avail", "sbl_date")):
        if _kd.get(k) and _kd.get(k) != f.get("date"):
            out[ok] = _kd[k]
    try:
        if store is not None:
            out["short"] = short_summary(store.get_meta("short_hist") or {}, code, volume_lots)
    except Exception as e:
        out["short_error"] = str(e)
    return out
