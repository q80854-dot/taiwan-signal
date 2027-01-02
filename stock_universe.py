"""
stock_universe.py — 台股全市場品種管理 v1.1（無 pandas 版）
移除 pandas 依賴，改用純 Python list/dict
"""
import os, time, logging, requests, json, threading
from engine import client as source_client
from typing import List, Dict, Optional
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_FLOOR, ROUND_CEILING
from config import SIGNAL_THRESHOLDS as THRESH, SYSTEM

logger = logging.getLogger(__name__)

# 2026-09-03 曾因 www.tpex.org.tw 憑證缺少「Subject Key Identifier」而加了「不驗證憑證重試」的退路。
# ★ 12/26 站主核准移除：同一網域的其他官方端點（月營收、櫃買指數 OpenAPI）一直正常驗證憑證，
# 正式環境日誌 12/10 起沒有任何憑證錯誤；憑證錯誤改照一般失敗處理（重試、仍失敗就沿用前次清單並標出）。

CACHE_TTL  = 86400
# ★ 新增：2026-09-29——使用者要求個股研究頁要能查全部上市櫃股票，不能只限
# build_universe() 套了 200張成交量門檻之後的掃描池候選。這支「未過濾原始
# 清單」快取是 build_universe()（掃描用，套門檻）跟 build_full_universe()
# （研究查詢用，不套門檻）共用的底層資料來源，同一次刷新只打一次 TWSE/TPEX
# API，不會因為多了研究頁功能就讓每日 API 呼叫量翻倍。
RAW_CACHE_PATH = "instance/stock_universe_raw.json"

TWSE_LIST_URL   = "https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL"
TPEX_LIST_URL   = "https://www.tpex.org.tw/openapi/v1/tpex_mainboard_quotes"
TWSE_INFO_URL   = "https://openapi.twse.com.tw/v1/opendata/t187ap03_L"
TPEX_INFO_URL   = "https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap03_O"  # 上櫃公司基本資料（含產業別代碼）
TWSE_PUNISH_URL = "https://www.twse.com.tw/announcement/punish?response=json"   # 集中市場公布處置股票
TWSE_NOTICE_URL = "https://www.twse.com.tw/announcement/notice?response=json"   # 集中市場當日公布注意股票
# ★ 2026-12-01 備援：www.twse.com.tw 從 Render 持續逾時／回非 JSON（2026-11-30 19:00 起）。
# 同一份名單證交所 OpenAPI 也有提供（欄位 Code），主來源失敗時改抓這裡。
TWSE_PUNISH_OPENAPI = "https://openapi.twse.com.tw/v1/announcement/punish"
TWSE_NOTICE_OPENAPI = "https://openapi.twse.com.tw/v1/announcement/notice"

HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; TaiwanSignal/1.0)", "Accept": "application/json"}   # 12/26：誠實標示身分

# ★ 修正：原本用股票「名稱」比對這些關鍵字來排除注意股/處置股/全額交割股，
#   但 TWSE STOCK_DAY_ALL 的 Name 欄位只是單純的公司名稱，不會帶這類註記，
#   這個關鍵字過濾實際上幾乎不會比對到任何東西。保留關鍵字表當作最後一層防呆，
#   但真正的過濾改成用 TWSE 官方「處置」「注意」名單的證券代號（見 BLACKLIST_CODES）。
BLACKLIST_KEYWORDS = ["全額交割", "處置股票", "注意股票", "下市", "停止買賣"]
# ★ 修正：這個集合原本宣告了但從沒有任何地方寫入過，等於形同虛設。
#   現在由 _fetch_disposal_and_attention_codes() 在 build_universe() 時真正填入。
BLACKLIST_CODES = set()
# 12/27：名單裡「只有暫停交易／變更交易」、不在任何處置／注意名單的代號。掃描一樣排除，但畫面不能說它是處置或注意股
_BLK_OTHER_ONLY = set()
_WATCH_COMPLETE = False      # 處置、注意、上櫃名單這次是不是都有讀到（含沿用上一份）


def watch_codes() -> set:
    """目前列入處置或注意的代號（上市＋上櫃）；不含只列變更交易、暫停交易的。"""
    return BLACKLIST_CODES - _BLK_OTHER_ONLY


def _watch_flag(code):
    """True／False；名單沒讀齊時，不在已知名單裡的回 None（畫面顯示「—」，不能說成「未列入」）。"""
    return True if code in watch_codes() else (False if _WATCH_COMPLETE else None)



# ★ 新增：2026-09-16——處置/注意股黑名單原本只有在「整份全市場清單」被完整重新
# 下載時才會刷新（24小時 CACHE_TTL，或 refresh_universe_daily() 的每日 16:00
# force_refresh），代表使用者若在非排程更新時間點手動觸發掃描（例如盤中、隔天
# 一早才想到要補掃），用的可能是前一天下午更新的舊黑名單——期間如果有新股票被
# 公告處置/注意，掃描完全不會排除它，這是安全相關的問題（處置股波動極端、
# 不該被當成一般標的推薦進出場）。這裡讓黑名單有自己獨立的、短很多的新鮮度
# （15分鐘），不再綁死在 24小時的全市場清單快取上；但也不能每次 build_universe()
# 被呼叫就打一次 API——get_stock_info() 在一次全市場掃描裡會被呼叫上千次，
# 這裡额外加一個時間戳門檻，實際的 HTTP 請求最多每 15 分鐘才真正發生一次。
_BLACKLIST_TTL = 900
_blacklist_refreshed_at = 0.0

# ★ 2026-12-03 速度稽核：名單過期時，原本每個同時進來的請求都各自同步去抓證交所／櫃買（實測一波 7 個請求
# 一起卡 30～37 秒，還把 TPEx 打到斷線）。改為「同一時間只有一個在抓」：
# ・網頁請求：手上有 1 小時內的舊名單 → 直接用舊名單，背景開一條執行緒更新（只會有一條）；
# ・掃描（sync=True）或沒有可用舊名單 → 同步等這一次更新完成，排除名單仍維持 15 分鐘新鮮度。
_BLACKLIST_STALE_OK = 3600
_blk_lock = threading.Lock()
_BLK_WEB_WAIT = 1.5     # 2026-12-20：網頁請求等處置／注意股名單最多幾秒（見 _refresh_blacklist_if_stale）


def _blacklist_do_refresh():
    global BLACKLIST_CODES, _blacklist_refreshed_at
    fresh = _fetch_disposal_and_attention_codes()
    if fresh:
        BLACKLIST_CODES = fresh
        _blacklist_refreshed_at = time.time()
    else:
        # 刷新失敗時沿用舊名單（總比完全沒有黑名單好），但仍然更新時間戳，
        # 避免短時間內因為上游 API 持續失敗而每次呼叫都重打一次
        _blacklist_refreshed_at = time.time()
        if BLACKLIST_CODES:
            logger.warning("_refresh_blacklist_if_stale: 處置/注意股清單刷新失敗，沿用舊名單")
        else:
            logger.warning("_refresh_blacklist_if_stale: 處置/注意股清單刷新失敗且無舊名單可沿用")


def _blacklist_refresh_bg():
    try:
        _blacklist_do_refresh()
    except Exception as e:
        logger.warning(f"背景更新處置/注意股清單失敗：{e}")
    finally:
        _blk_lock.release()


def _refresh_blacklist_if_stale(sync: bool = False):
    age = time.time() - _blacklist_refreshed_at
    if age < _BLACKLIST_TTL:
        return
    if not sync and BLACKLIST_CODES and age < _BLACKLIST_STALE_OK:
        if _blk_lock.acquire(blocking=False):
            try:
                threading.Thread(target=_blacklist_refresh_bg, daemon=True, name="blacklist-refresh").start()
            except Exception:
                _blk_lock.release()
                raise
        return
    if not sync:
        import req_budget as _rb
        if _rb.in_request():
            # ★ 2026-12-20 載入效能：網頁請求不陪等處置／注意股名單下載（多個官方端點，逾時時要等數十秒）。
            # 背景更新（同一時間只一份），最多等 _BLK_WEB_WAIT 秒（已有人在更新就不再等）；等不到這次照現有名單（與刷新失敗時「沿用舊名單」同一處理），
            # 背景完成後下一個請求就用新名單。
            try:
                _rb.run("blacklist_refresh", lambda: _refresh_blacklist_if_stale(sync=True), _BLK_WEB_WAIT, join_budget=0.0)
            except _rb.Pending:
                pass
            return
    with _blk_lock:
        if time.time() - _blacklist_refreshed_at < _BLACKLIST_TTL:
            return          # 等鎖期間別人已經更新好了
        _blacklist_do_refresh()

def _filter_blacklist(universe: List[Dict]) -> List[Dict]:
    if not BLACKLIST_CODES:
        return universe
    filtered = [s for s in universe if s.get("code") not in BLACKLIST_CODES]
    removed = len(universe) - len(filtered)
    if removed:
        logger.info(f"_filter_blacklist: 依最新處置/注意名單即時排除 {removed} 檔（不受全市場清單24小時快取影響）")
    return filtered

def _blk_save(label: str, codes: set):
    try:
        from state_store import store
        store.set_meta(f"blacklist_last_good:{label}", {"at": time.time(), "codes": sorted(codes)})
    except Exception as e:
        logger.warning(f"_blk_save {label}: {e}")


def _blk_load(label: str, max_age_sec: float = 5 * 86400) -> set:
    try:
        from state_store import store
        d = store.get_meta(f"blacklist_last_good:{label}", None) or {}
        if d.get("codes") is not None and time.time() - float(d.get("at") or 0) <= max_age_sec:
            return set(d["codes"])
    except Exception as e:
        logger.warning(f"_blk_load {label}: {e}")
    return set()


_NOTICE_KEY = "blacklist_notice_day"


def _keep_notice(got: set, market: str = "上市", day: Optional[str] = None) -> set:
    """注意股名單只在公布後的一段時間看得到：證交所約 17:50 公布、過了午夜就變成空的；櫃買約 14:10 清空、晚上才有新的
    （12/29、12/30 日誌）。那段空窗裡的掃描（06:00、16:30）會讀到 0 檔。
    讀到空名單時沿用最近一次公布的那份，直到公布新的一份；最多沿用到公布日的下一個交易日（含）。
    只存有內容的名單，不讓空名單蓋掉。day＝名單自己的公布日（沒有就用今天）。"""
    try:
        import realtime
        from state_store import store
        key, today = f"{_NOTICE_KEY}:{market}", realtime.now_tpe().date()
        if got:
            store.set_meta(key, {"day": day or today.isoformat(), "codes": sorted(got)})
            return got
        d = store.get_meta(key, None) or {}
        if not d.get("codes") or not d.get("day"):
            return got
        from data_fetcher import market_closed_cached
        pub = datetime.strptime(d["day"], "%Y-%m-%d").date()
        between = (pub + timedelta(days=i) for i in range(1, min((today - pub).days, 14)))
        if pub > today or (today - pub).days > 14 or any(market_closed_cached(n) is False for n in between):
            return got                              # 公布日和今天之間已經過完一個交易日＝太舊（休市表讀不到時不當成交易日，最多 14 天）
        logger.info(f"{market}注意股：新的名單還沒公布，沿用 {d['day']} 公布的 {len(d['codes'])} 檔")
        return set(d["codes"])
    except Exception as e:
        logger.warning(f"注意股名單沿用失敗：{type(e).__name__}: {e}")
        return got


def _fetch_watch_codes_openapi(url: str, label: str):
    """證交所 OpenAPI 版處置／注意名單 → 代號集合；失敗回 None（不是空集合）。
    OpenAPI 沒有資料時回一列全空白的占位列（Code=""），這種情況回空集合（代表官方目前沒有名單）。"""
    try:
        r = source_client.get(url, headers=HEADERS, timeout=15, share=60)
        if r.status_code != 200:
            logger.warning(f"{label}股票清單 OpenAPI HTTP {r.status_code}")
            return None
        rows = r.json()
        if not isinstance(rows, list):
            logger.warning(f"{label}股票清單 OpenAPI 格式異常：{type(rows).__name__}")
            return None
        if rows and not any(isinstance(x, dict) and "Code" in x for x in rows):
            logger.warning(f"{label}股票清單 OpenAPI 欄位異常：{list(rows[0])[:6] if isinstance(rows[0], dict) else rows[0]}")
            return None
        return {str(x.get("Code", "")).strip() for x in rows if isinstance(x, dict) and str(x.get("Code", "")).strip()}
    except Exception as e:
        logger.warning(f"{label}股票清單 OpenAPI：{e}")
        return None


def _fetch_disposal_and_attention_codes() -> set:
    """
    抓 TWSE 官方「公布處置股票」(punish) + 「當日公布注意股票」(notice) 的即時名單，
    回傳證券代號集合。這是台股全市場都掃時，排除波動最極端族群的關鍵一步。
    上櫃(TPEX)的處置／注意股由 market_extras 從 TPEx OpenAPI（tpex_disposal_information、
    tpex_trading_warning_information）取得，併入同一份排除名單（2026-10-07 起）。
    """
    global _BLK_OTHER_ONLY, _WATCH_COMPLETE
    codes, other, complete = set(), set(), True
    for url, label, alt in [(TWSE_PUNISH_URL, "處置", TWSE_PUNISH_OPENAPI), (TWSE_NOTICE_URL, "注意", TWSE_NOTICE_OPENAPI)]:
        got = None
        try:
            import twse_http      # 主機失敗改用證交所備用主機 wwwc.twse.com.tw（同一份名單）
            r = twse_http.get(url, headers=HEADERS, timeout=15)
            if r.status_code != 200:
                logger.warning(f"{label}股票清單 HTTP {r.status_code}")
            else:
                data = r.json()
                fields = data.get("fields", [])
                if data.get("stat") != "OK":
                    logger.warning(f"{label}股票清單 stat={data.get('stat')}")
                elif "證券代號" not in fields:
                    logger.warning(f"{label}股票清單欄位格式異常: {fields}")
                else:
                    code_idx = fields.index("證券代號")
                    got = set()
                    for row in data.get("data", []):
                        try:
                            code = str(row[code_idx]).strip()
                            if code:
                                got.add(code)
                        except (IndexError, ValueError):
                            continue
                    logger.info(f"TWSE {label}股票：{len(got)} 檔")
        except Exception as e:
            logger.warning(f"_fetch_disposal_and_attention_codes ({label}): {e}")
        # ★ 2026-11-29 資料源備援 B12：每份名單各自保存最後一次成功結果（存資料庫，系統每天 16:15 會重啟）；
        # 這份抓取失敗時沿用 5 天內的上一份，而不是讓這一類處置／注意股整個消失、被放回掃描池。
        fresh = got or set()
        if got is not None:
            _blk_save(label, got)
        else:
            # ★ 2026-12-01：主來源失敗 → 證交所 OpenAPI 同一份名單，再「聯集」5 天內上一份成功結果。
            # 用聯集而不是取代：兩邊公布時點可能不同，寧可多排除幾檔，也不讓該排除的股票被放回掃描池。
            # 備援結果不寫回「上一份成功結果」，避免名單靠自己不斷續命、永遠不過期。
            alt_got = _fetch_watch_codes_openapi(alt, label)
            prev = _blk_load(label)
            fresh = alt_got or set()
            got = fresh | prev
            if alt_got is not None:
                logger.warning(f"{label}股票清單主來源失敗，改用證交所 OpenAPI {len(alt_got)} 檔"
                               f"＋上一份 {len(prev)} 檔（聯集 {len(got)} 檔）")
            elif got:
                logger.warning(f"{label}股票清單本次失敗，沿用上一份 {len(got)} 檔")
            complete = complete and (alt_got is not None or bool(prev))
        if label == "注意":                         # 只有這次真的讀到的名單才算「今天公布」；沿用的舊名單不重新計時
            got = (got or set()) | _keep_notice(fresh)
        codes |= got or set()
    # 暫停交易中、分盤／變更交易的標的買不到或流動性極差，一併排除（market_extras；失敗不影響原清單）
    try:
        import market_extras
        _hx = market_extras.hard_exclude_codes()
        if _hx:
            logger.info(f"暫停交易／變更交易排除：{len(_hx)} 檔")
            other = set(_hx)
        _ow = market_extras.otc_watch_codes()
        _att = market_extras.get_flags().get("otc_attention") or {}
        _ow |= _keep_notice(set(_att), "上櫃", max((str(v.get("period") or "") for v in _att.values()), default="") or None)
        if _ow:
            logger.info(f"上櫃處置／注意股排除：{len(_ow)} 檔")
            codes |= _ow
        elif any(str(x).startswith("上櫃") for x in (market_extras.get_flags().get("errors") or [])):
            complete = False                     # 上櫃名單讀不到、也沒有上一份：不能說成「沒有」
    except Exception as e:
        complete = False
        logger.warning(f"market_extras 排除清單失敗：{e}")
    if codes or other:                           # 全部讀不到時呼叫端會沿用舊名單，這裡也一起沿用
        _BLK_OTHER_ONLY, _WATCH_COMPLETE = other - codes, complete
    return codes | other

# ★ 修正：2026-09-29——這裡原本的 key（"半導體"、"電子零組件"…不帶「業」/
# 「工業」字尾）是對著「產業分類完全沒作用」那個 bug 修好之前、sector 欄位
# 永遠是空字串／預設值「其他」的世界寫的，從來沒有機會被真正比對到。現在
# _fetch_sector_info() 已經改成回傳 TWSE 官方標準分類名稱（見上面
# INDUSTRY_CODE_MAP 的說明，名稱帶不帶「業」/「工業」字尾是照官方原文），
# 這裡的 key 要跟著改成完全一致的官方名稱，不然 SECTOR_SCAN_PRIORITY.get(
# s["sector"], 9) 永遠比對不到、全部靜默落回預設優先權 9——這正是使用者
# 回報「掃描優先順序實際上一直都沒有生效」的同一個根因。
# "AI概念"／"電力設備" 這兩個字串移除：它們不是 TWSE 官方產業分類，只存在
# 於 config.py 的 WATCHLIST_CORE（人工挑選的核心觀察清單，跟這裡的全市場
# 掃描池是兩條獨立資料路徑），sig["sector"] 不會出現這兩個值，留著也是死碼。
SECTOR_SCAN_PRIORITY = {
    "半導體業": 1, "電腦及週邊設備業": 2,
    "電子零組件業": 2, "電機機械": 2,
    "光電業": 3, "通信網路業": 3, "資訊服務業": 3,
    "其他電子業": 3, "數位雲端業": 3,
    "金融保險": 4, "生技醫療業": 4, "航運業": 4,
    "ETF": 1, "鋼鐵工業": 5, "化學工業": 5, "塑膠工業": 5,
    "建材營造": 6, "食品工業": 6, "紡織纖維": 6, "其他": 9,
}

# ★ 修正：原本用 `len(code) not in (4,5) or not code.isdigit()` 判斷「有效代碼」，
#   這個規則把台股所有槓桿/反向/主動式 ETF（代碼結尾帶一碼英文字母，如 00631L 元大台灣50正2、
#   00632R 元大台灣50反1、00400A 主動國泰動能高息）跟所有 6 碼數字 ETF（如 006208 元大台灣50、
#   006203 元大MSCI台灣）整批排除在外——這些不是冷門標的，00631L/00632R 是台股散戶交易量數一數二
#   大的商品。用 WebFetch 直接打 TWSE 官方 STOCK_DAY_ALL API 現場確認：006208、00631L 兩個代碼
#   都真的存在於官方回傳資料裡，代表這不是資料源沒有、是這裡的過濾規則把它們濾掉了。
#   同時原本的 `is_etf = len(code)==5` 也是錯的：0050、0056、0061 這些最老牌、交易量最大的 ETF
#   都是 4 碼，會被誤判成「不是 ETF」，導致 scan_priority 的 ETF 優先權完全抓不到它們。
def _is_valid_code(code: str) -> bool:
    """
    有效代碼格式：
    - 一般股票 / 舊制 ETF：4~6 碼純數字（如 2330、0050、006208）
    - 槓桿／反向／主動式 ETF：4~6 碼數字 + 1 碼英文字母（如 00631L、00632R、00400A）
    """
    if not code: return False
    if code.isdigit():
        return 4 <= len(code) <= 6
    if len(code) >= 2 and code[:-1].isdigit() and code[-1].isalpha():
        return 4 <= len(code) <= 7
    return False

def _is_etf_code(code: str) -> bool:
    """台股慣例：ETF／ETN／受益憑證代碼一律以「00」開頭，一般股票代碼不會用這個區間。"""
    return code.startswith("00")

# ★ 新增：2026-09-29——使用者要求「市場總覽頁」要有漲跌家數/產業排行，這些
# 都需要每檔股票的當日漲跌，STOCK_DAY_ALL / tpex_mainboard_quotes 這兩個
# OpenAPI 理論上都會附一個「Change」欄位（漲跌價差），但這支程式碼目前跑在
# 沙盒容器裡對外連線被 proxy 擋掉，沒辦法在寫程式的當下直接打 API 驗證欄位
# 名稱/格式是否跟文件一致。這裡刻意寫成「解析失敗就整檔記 None，不是猜一個
# 假數字」，上線後會再用正式站實測結果回頭確認——如果欄位名稱猜錯，None
# 會讓對應股票被市場總覽頁的漲跌家數統計跳過（不計入漲/跌/平），不會顯示
# 錯誤的漲跌方向。
def _parse_change(raw) -> Optional[float]:
    try:
        s = str(raw).strip().replace(",", "")
        # 「X」開頭＝不比價（除權息、減資、新上市首日等），價差不是對前一日收盤的漲跌，不可當成平盤（2026-12-20 稽核）
        if not s or s in ("--", "-") or s.upper().startswith("X"): return None
        return float(s)
    except Exception:
        return None

# ★ 新增：2026-09-29——使用者回報「成交量的張數全部都有問題」。實測驗證
# （用 WebFetch 直接打 TWSE 官方 STOCK_DAY 單股歷史 API 現場核對 2330、00400A
# 兩檔）：vol/1000 這條換算公式本身沒有錯，算出來的張數跟 TWSE 官方公佈的
# 數字逐位元相符。真正的落差在於：TWSE STOCK_DAY_ALL 這支「全市場快照」API
# 本身只會在「每個交易日收盤後」才更新當天的資料，如果使用者是在收盤前，
# 或是 TWSE 官方資料本身還沒更新完成的時間點查詢，API 回傳的會是「上一個
# 已收盤交易日」的舊資料，而這支程式原本完全沒有把「這份快照實際上是哪一
# 個交易日的資料」記錄下來或顯示給使用者看——使用者看到的只有我們自己的
# 抓取時間戳（fetched_at），會被誤會成「今天的即時資料」，但實際上可能是
# 前幾個交易日的舊數字，讓人誤以為是張數「算錯了」。這裡把 TWSE 官方回傳
# 的 Date 欄位（民國年格式，如 "1150924" = 民國115年09月24日）解析出來，
# 存到每一筆股票資料的 quote_date 欄位，讓 _get_raw_universe() 可以往上
# attach 一個全市場統一的「這份資料實際上是哪一天收盤後的資料」欄位，
# 前端會用這個欄位明確標示，而不是只顯示我們自己的抓取時間。
def _parse_roc_date(raw) -> Optional[str]:
    """民國年日期字串轉西元 ISO 格式。支援 TWSE 常見的兩種格式：
    純數字 7 碼「1150924」(YYYMMDD) 或帶斜線「115/09/24」。
    解析失敗回傳 None（不猜測，避免顯示錯誤的日期誤導使用者）。"""
    try:
        s = str(raw).strip()
        if not s: return None
        if "/" in s:
            parts = s.split("/")
            if len(parts) != 3: return None
            roc_y, m, d = int(parts[0]), int(parts[1]), int(parts[2])
        else:
            if not s.isdigit() or len(s) not in (6, 7): return None
            roc_y = int(s[:-4]); m = int(s[-4:-2]); d = int(s[-2:])
        if not (1 <= m <= 12 and 1 <= d <= 31): return None
        year = roc_y + 1911
        return f"{year:04d}-{m:02d}-{d:02d}"
    except Exception:
        return None

def _pf(x) -> Optional[float]:
    """官方欄位轉浮點數；空字串、"--"、0 以下一律視為沒有。"""
    try:
        v = float(str(x).replace(",", "").strip())
        return v if v > 0 else None
    except Exception:
        return None


# ★ 2026-10-15：openapi.twse.com.tw 從 Render 常連線逾時（STOCK_DAY_ALL 15s timeout），
# 導致「上市日行情」整個抓不到、排行榜與總覽的上市漲跌幅／成交金額／成交量全空。
# 備援改用 www.twse.com.tw 的報表端點（與 T86／BFI82U／MI_QFIIS 同一家族，已證實從 Render 可連）。
TWSE_LIST_URL_WWW = "https://www.twse.com.tw/rwd/zh/afterTrading/STOCK_DAY_ALL?response=json"


def _keep_official(market: str, kind: str, payload) -> None:
    """2026-12-28：同一份官方全市場回應順手存成會員看的官方日線（official_bars.py）。只寫不讀，不影響清單與掃描池。"""
    try:
        import official_bars
        official_bars.record(market, kind, payload)
    except Exception as e:
        logger.warning(f"官方日線存檔：{type(e).__name__}")


def _fetch_twse_list() -> List[Dict]:
    """上市全市場日行情：openapi STOCK_DAY_ALL → www 報表 → 『估值代號＋MIS 官方報價』三段備援。
    （2026-10-16：線上實測 STOCK_DAY_ALL 從 Render 常逾時，但同端點的 BWIBBU_ALL 與證交所 MIS
    都可達，所以最後一段用 BWIBBU_ALL 取上市代號、MIS 補價，確保上市市場不會整個消失。）"""
    if _early_tse["rows"] and _early_tse["day"] == _today_tpe():
        return [dict(x) for x in _early_tse["rows"]]            # 12/28 提早更新：剛確認過日期是今天的證交所報表
    stocks = _twse_list_openapi()
    if stocks:
        # ★ 2026-12-01：OpenAPI 常比證交所報表晚好幾個小時更新（12/01 18:47 OpenAPI 仍是 11/30，
        # 報表已是 12/01）。OpenAPI 日期比「應有最新交易日」舊時，再問報表，報表日期較新就改用報表。
        od = next((x["quote_date"] for x in stocks if x.get("quote_date")), None)
        exp = _expected_latest_date()
        if od and od < exp:
            alt = _twse_list_from_report()
            ad = next((x["quote_date"] for x in alt if x.get("quote_date")), None)
            if alt and ad and ad > od:
                logger.warning(f"_fetch_twse_list: OpenAPI 上市日行情停在 {od}（應有 {exp}），改用證交所報表 {ad}（{len(alt)} 檔）")
                return alt
        return stocks
    logger.warning("_fetch_twse_list: openapi 取不到上市日行情，改用 www.twse.com.tw 報表端點備援")
    stocks = _twse_list_from_report()
    if stocks:
        return stocks
    logger.warning("_fetch_twse_list: www 報表也取不到，改用『估值代號(BWIBBU_ALL)＋證交所 MIS 官方報價』建上市清單")
    return _twse_list_from_mis()


def _twse_codes_from_valuation() -> Dict[str, str]:
    """上市代號→名稱，來源 BWIBBU_ALL（與估值面同端點，線上實測從 Render 可達）。
    用於 STOCK_DAY_ALL／www 報表都失效時，仍能取得完整上市代號清單。"""
    try:
        r = source_client.get("https://openapi.twse.com.tw/v1/exchangeReport/BWIBBU_ALL",
                         headers=HEADERS, timeout=(5, 12), share=60)
        if r.status_code != 200:
            logger.warning(f"_twse_codes_from_valuation: HTTP {r.status_code}")
            return {}
        out = {}
        for row in r.json():
            code = str(row.get("Code") or "").strip()
            name = str(row.get("Name") or "").strip()
            if not code or not _is_valid_code(code):
                continue
            if name and any(kw in name for kw in BLACKLIST_KEYWORDS):
                continue
            out[code] = name or code
        return out
    except Exception as e:
        logger.warning(f"_twse_codes_from_valuation: {e}")
        return {}


def _today_tpe() -> str:
    try:
        import realtime
        return realtime.now_tpe().strftime("%Y-%m-%d")
    except Exception:
        return ""


def _twse_list_from_mis() -> List[Dict]:
    """最後備援：以 BWIBBU_ALL 取得上市代號，再用證交所 MIS 官方報價補價（盤中即時、盤後定案，
    MIS 線上實測從 Render 可達）。讓上市在清單裡不消失，排行榜／個股查詢／法人板塊圖都能恢復。
    價格取不到者略過（不臆測、不寫壞資料）。"""
    codes = _twse_codes_from_valuation()
    if not codes:
        return []
    # 行情階段依「開始抓取」的時間判斷：13:33 前開始的批次一律視為盤中（跨過門檻的批次不會被誤標收盤）
    _t_start = time.time()
    try:
        import realtime as _rt
        _n = _rt.now_tpe()
        _intra_cut = _n.strftime("%Y-%m-%d"), (_n.hour * 60 + _n.minute) < 13 * 60 + 33
    except Exception:
        _intra_cut = (None, False)
    try:
        import realtime
        quotes = realtime.fetch_mis([(c, "TSE") for c in codes])
    except Exception as e:
        logger.warning(f"_twse_list_from_mis: MIS 取價失敗 {e}")
        return []
    out = []
    for code, name in codes.items():
        q = quotes.get(code)
        if not q:
            continue
        price = q.get("price") or q.get("prev_close")
        try:
            price = float(price) if price is not None else None
        except Exception:
            price = None
        if not price or price <= 0:
            continue
        prev = q.get("prev_close")
        traded = bool(q.get("price"))               # 今日有成交才算漲跌幅；只有昨收則留空
        no_trade = not q.get("price") and q.get("volume_lots") == 0   # 明確 0 張才算無成交；有量或缺量都不下結論
        chg = round(price - prev, 4) if (prev and traded) else None
        chg_pct = round((price / prev - 1) * 100, 2) if (prev and traded and prev > 0) else None
        out.append({
            "code": code, "ticker": f"{code}.TW", "name": name or code, "market": "TSE",
            "close": price, "open": q.get("open"), "high": q.get("high"), "low": q.get("low"),
            "volume_lots": round(float(q.get("volume_lots") or 0)),
            # 掃描池沿用 0（不改選股行為）；顯示端以 volume_unknown 判斷成交量其實未知（Codex 排行榜審查第 5 輪）
            **({"volume_unknown": True} if q.get("volume_lots") is None else {}),
            "change": chg, "change_pct": chg_pct, "sector": "", "is_etf": _is_etf_code(code),
            "size_cat": "", "scan_priority": 9, "quote_date": q.get("date"),
            # 只有昨收、今天尚未成交：close 只是參考價，標示出來給顯示用（選股不讀這個欄位；Codex #291 第 8 輪）
            # 只有「今天」的報價才標尚無成交；沿用到隔天的舊列不可被說成今天（Codex #291 第 12 輪）
            **({} if not no_trade else ({"no_trade_today": True} if q.get("date") == _today_tpe() else {"no_trade_date": q.get("date")})),
            # 沒有成交價、close 用的是昨收：只給畫面判斷（掃描池照舊用這個 close，不影響選股；第 18 輪）
            **({} if traded else {"price_is_ref": True}),
            # 盤中抓的底表：標盤中並記下取樣開始時間（較舊的快照不可覆蓋它；只給顯示判斷）
            "mis_base": True,          # 這一列是 MIS 報價，不是官方日行情：不可當官方日 K 寫入（改走盤後定案 day_bars_mis）
            **({"intraday_base": True, "base_at": _t_start} if (_intra_cut[1] and q.get("date") == _intra_cut[0]) else {}),
        })
    logger.info(f"上市清單（估值代號＋MIS 官方報價備援）：{len(out)} 檔")
    return out


def _twse_list_from_report() -> List[Dict]:
    """備援來源：www.twse.com.tw STOCK_DAY_ALL 報表（{stat,date,fields,data}）。
    以 fields 動態定位欄位（容忍欄序調整）；結構不如預期就回空，讓呼叫端沿用既有快取、
    不顯示錯誤資料（寧可沒有也不要錯）。"""
    import re as _re
    try:
        import twse_http      # 主站失敗改用證交所備用主機 wwwc
        r = twse_http.get(TWSE_LIST_URL_WWW, headers=HEADERS, timeout=(5, 12))
        if r.status_code != 200:
            logger.warning(f"_twse_list_from_report: HTTP {r.status_code}")
            return []
        try:
            d = r.json()
        except ValueError:
            # ★ 2026-12-01 實測：此端點即使帶 response=json 也改回 CSV（欄位：日期,證券代號,證券名稱,成交股數,
            # 成交金額,開盤價,最高價,最低價,收盤價,漲跌價差,成交筆數；漲跌價差已帶正負號、日期為民國 YYYMMDD）
            text = r.content.decode("utf-8-sig", errors="replace")
            _keep_official("TSE", "csv", text)
            return _parse_stock_day_all_csv(text)
        if d.get("stat") != "OK":
            return []
        _keep_official("TSE", "report", d)
        fields = d.get("fields") or []
        rows = d.get("data") or []
        if not fields or not rows:
            return []
        def col(*subs):
            for i, f in enumerate(fields):
                if any(s in str(f) for s in subs):
                    return i
            return None
        ci_code = col("證券代號", "代號"); ci_name = col("證券名稱", "名稱")
        ci_vol = col("成交股數"); ci_open = col("開盤價"); ci_high = col("最高價")
        ci_low = col("最低價"); ci_close = col("收盤價")
        ci_sign = col("漲跌(+/-)", "漲跌("); ci_diff = col("漲跌價差", "價差")
        ci_val = col("成交金額")
        if ci_code is None or ci_name is None or ci_close is None:
            logger.warning("_twse_list_from_report: 欄位結構不符，放棄（保留既有快取）")
            return []
        iso = None
        dd = str(d.get("date", "")).strip()
        if len(dd) == 8 and dd.isdigit():               # 報表頂層 date 為西元 YYYYMMDD
            iso = f"{dd[:4]}-{dd[4:6]}-{dd[6:]}"
        def cell(row, i):
            return row[i] if (i is not None and i < len(row)) else None
        stocks = []
        for row in rows:
            code = str(cell(row, ci_code) or "").strip(); name = str(cell(row, ci_name) or "").strip()
            if not code or not name or not _is_valid_code(code): continue
            if any(kw in name for kw in BLACKLIST_KEYWORDS): continue
            close = _pf(cell(row, ci_close))
            if close is None: continue
            try:
                vol = float(str(cell(row, ci_vol) or 0).replace(",", "") or 0)
            except Exception:
                vol = 0
            # 漲跌(+/-) 欄常是 HTML（<p ...>+</p> / <p ...>-</p>）；漲跌價差為絕對值。
            # 「X」＝不比價（除權息、減資等），官方價差寫 0，不是持平：漲跌記 None、畫面顯示「—」（2026-12-20 稽核，
            # 例：2026-12-04 智邦 1720→1565 原本被算成平盤 0.00%）
            chg = None
            sign_raw, diff_raw = cell(row, ci_sign), cell(row, ci_diff)
            sign_txt = _re.sub(r"<[^>]+>", "", str(sign_raw or "")).strip()
            if diff_raw is not None and not sign_txt.upper().startswith("X"):
                try:
                    diff = float(str(diff_raw).replace(",", "").strip() or 0)
                except Exception:
                    diff = None
                if diff is not None:
                    chg = 0.0 if diff == 0 else (-diff if sign_txt.startswith("-") else diff)
            chg_pct = round(chg / (close - chg) * 100, 2) if (chg is not None and close - chg > 0) else None
            stocks.append({
                "code": code, "ticker": f"{code}.TW", "name": name, "market": "TSE",
                "close": close, "open": _pf(cell(row, ci_open)), "high": _pf(cell(row, ci_high)),
                "low": _pf(cell(row, ci_low)), "volume_lots": round(vol / 1000, 0),
                "trade_value": _pf(cell(row, ci_val)),
                "change": chg, "change_pct": chg_pct, "sector": "", "is_etf": _is_etf_code(code),
                "size_cat": "", "scan_priority": 9, "quote_date": iso,
            })
        logger.info(f"TWSE（www 報表備援）：{len(stocks)} 檔（{iso}）")
        return stocks
    except Exception as e:
        logger.error(f"_twse_list_from_report: {e}"); return []


def _parse_stock_day_all_csv(text: str) -> List[Dict]:
    """證交所 STOCK_DAY_ALL CSV → 與 _twse_list_openapi 相同結構；表頭不符回空（寧可沒有也不要錯）。"""
    import csv as _csv
    import io as _io
    rows = list(_csv.reader(_io.StringIO(text)))
    if not rows:
        return []
    hdr = [h.strip() for h in rows[0]]
    need = ("日期", "證券代號", "證券名稱", "成交股數", "開盤價", "最高價", "最低價", "收盤價", "漲跌價差")
    if any(n not in hdr for n in need):
        logger.warning(f"_twse_list_from_report: CSV 表頭不符，放棄（{hdr[:11]}）")
        return []
    ix = {n: hdr.index(n) for n in need}
    if "成交金額" in hdr:
        ix["成交金額"] = hdr.index("成交金額")
    stocks = []
    for row in rows[1:]:
        if len(row) < len(hdr):
            continue
        code = row[ix["證券代號"]].strip(); name = row[ix["證券名稱"]].strip()
        if not code or not name or not _is_valid_code(code): continue
        if any(kw in name for kw in BLACKLIST_KEYWORDS): continue
        close = _pf(row[ix["收盤價"]])
        if close is None: continue
        try:
            vol = float(row[ix["成交股數"]].replace(",", "") or 0)
        except Exception:
            vol = 0
        chg = _parse_change(row[ix["漲跌價差"]])
        chg_pct = round(chg / (close - chg) * 100, 2) if (chg is not None and close - chg > 0) else None
        stocks.append({
            "code": code, "ticker": f"{code}.TW", "name": name, "market": "TSE",
            "close": close, "open": _pf(row[ix["開盤價"]]), "high": _pf(row[ix["最高價"]]),
            "low": _pf(row[ix["最低價"]]), "volume_lots": round(vol / 1000, 0),
            "trade_value": _pf(row[ix["成交金額"]]) if "成交金額" in ix else None,
            "change": chg, "change_pct": chg_pct, "sector": "", "is_etf": _is_etf_code(code),
            "size_cat": "", "scan_priority": 9, "quote_date": _parse_roc_date(row[ix["日期"]]),
        })
    logger.info(f"TWSE（證交所報表 CSV 備援）：{len(stocks)} 檔（{stocks[0]['quote_date'] if stocks else None}）")
    return stocks


def _twse_list_openapi() -> List[Dict]:
    try:
        # 連線 5s／讀取 8s：openapi 這台從 Render 常逾時，縮短等待讓 www 備援更快接手
        r = source_client.get(TWSE_LIST_URL, headers=HEADERS, timeout=(5, 8), share=60)
        if r.status_code != 200:
            logger.warning(f"_twse_list_openapi: HTTP {r.status_code} - {r.text[:200]}")
            return []
        stocks = []
        items = r.json()
        _keep_official("TSE", "openapi", items)
        for item in items:
            code = item.get("Code","").strip()
            name = item.get("Name","").strip()
            if not code or not name: continue
            if not _is_valid_code(code): continue
            if any(kw in name for kw in BLACKLIST_KEYWORDS): continue
            try:
                vol   = float(item.get("TradeVolume","0").replace(",","") or 0)
                close = float(item.get("ClosingPrice","0").replace(",","") or 0)
            except: continue
            chg = _parse_change(item.get("Change"))
            chg_pct = round(chg/(close-chg)*100, 2) if (chg is not None and close-chg > 0) else None
            stocks.append({
                "code": code, "ticker": f"{code}.TW", "name": name,
                "market": "TSE", "close": close,
                "open": _pf(item.get("OpeningPrice")), "high": _pf(item.get("HighestPrice")), "low": _pf(item.get("LowestPrice")),
                "volume_lots": round(vol/1000, 0),
                "trade_value": _pf(item.get("TradeValue")),
                "change": chg, "change_pct": chg_pct,
                "sector": "", "is_etf": _is_etf_code(code),
                "size_cat": "", "scan_priority": 9,
                "quote_date": _parse_roc_date(item.get("Date")),
            })
        logger.info(f"TWSE: {len(stocks)} 檔")
        return stocks
    except Exception as e:
        logger.error(f"_twse_list_openapi: {e}"); return []

TPEX_LIST_WEB = "https://www.tpex.org.tw/www/zh-tw/afterTrading/otc?type=EW&response=json"
_TPEX_WEB_COLS = {"代號": "SecuritiesCompanyCode", "名稱": "CompanyName", "收盤": "Close", "漲跌": "Change", "開盤": "Open", "最高": "High",
                  "最低": "Low", "成交股數": "TradingShares", "成交金額(元)": "TransactionAmount"}


def _tpex_web_on() -> bool:
    from fundamentals import tpex_web_on
    return tpex_web_on()


def _tpex_web_items(j) -> List[Dict]:
    """櫃買中心網站「上櫃股票每日收盤行情」（最新一天）→ 開放資料版的欄位名稱，後面的解析共用。
    欄名對不上、日期看不懂、筆數不符都丟例外：寧可沒有，不用位置猜。"""
    t = next(t for t in j["tables"] if t.get("data"))
    f = [str(x).split("<")[0].strip() for x in t["fields"]]
    ix = {en: f.index(zh) for zh, en in _TPEX_WEB_COLS.items()}
    day = str(t["date"]).replace("/", "")
    if not _parse_roc_date(day) or len(t["data"]) != int(t["totalCount"]) or len(t["data"]) < 300:
        raise ValueError("日期或筆數不符")
    return [{"Date": day, **{en: r[i] for en, i in ix.items()}} for r in t["data"]]


def _fetch_tpex_list() -> List[Dict]:
    # ★ 2026-10-21：上櫃只有單一來源（www.tpex.org.tw），偶發逾時/5xx 就會讓「整個上櫃市場」
    # 退回前次清單並發故障通知（使用者回報「上櫃日行情抓取失敗」）。TWSE 那端有三段備援，
    # 這裡至少補上「重試＋退避」：連線逾時/中斷/非 200 時退避後重試最多 3 次，多半重試即通，
    # 大幅減少這類暫時性失敗。連 3 次仍失敗才回空（上游會沿用前次上櫃清單，不顯示過期價）。
    # ★ 2026-12-29（站主：失敗要馬上切備援）：開關打開時，第 2 次改問櫃買中心網站版的同一張表（預設關閉，見 fundamentals.tpex_web_on）。
    # 兩個網址同一台主機，整台沒回應時仍然沿用前次清單；證交所 MIS 不在開放授權範圍，會員看得到的清單不用它補。
    r = items = None
    for attempt in range(3):
        web = attempt == 1 and _tpex_web_on()
        try:
            # ★ 12/26 站主核准：移除「憑證驗證失敗就改用不驗證憑證」的退路（12/10 起正式環境日誌沒有再發生過憑證錯誤）；
            # 憑證錯誤照一般失敗處理：重試、仍失敗就沿用前次上櫃清單並標出
            r = source_client.get(TPEX_LIST_WEB if web else TPEX_LIST_URL, headers=HEADERS, timeout=15, share=60)
            if r.status_code == 200:
                if web:
                    items = _tpex_web_items(r.json())
                break
            logger.warning(f"_fetch_tpex_list: HTTP {r.status_code}（第 {attempt + 1}/3 次）- {r.text[:160]}")
        except Exception as e:
            logger.warning(f"_fetch_tpex_list 連線失敗（第 {attempt + 1}/3 次）：{type(e).__name__} {str(e)[:120]}")
            r = items = None
        if attempt < 2:
            time.sleep(1.5 * (attempt + 1))        # 1.5s、3s 退避
    if r is None or r.status_code != 200:
        logger.warning("_fetch_tpex_list: 連 3 次仍失敗，回空（上游會沿用前次上櫃清單，盤中以 MIS 官方即時價覆蓋）")
        return []
    try:
        stocks = []
        items = items or r.json()
        _keep_official("OTC", "openapi", items)
        for item in items:
            code = str(item.get("SecuritiesCompanyCode","")).strip()
            name = str(item.get("CompanyName","")).strip()
            # ★ 修正：跟 TWSE 那邊同一個問題——原本 `not code.isdigit()` 會把上櫃市場少數
            #   帶字母後綴的 ETF/受益證券代碼也濾掉；`is_etf` 原本更是直接寫死 False，
            #   代表就算上櫃真的掛牌 ETF，這裡也永遠不會被標成 ETF。改成跟 TWSE 共用同一套判斷。
            if not code or not name or not _is_valid_code(code): continue
            try:
                close = float(str(item.get("Close","0")).replace(",","") or 0)
                vol   = float(str(item.get("TradingShares","0")).replace(",","") or 0)
            except: continue
            chg = _parse_change(item.get("Change"))
            chg_pct = round(chg/(close-chg)*100, 2) if (chg is not None and close-chg > 0) else None
            # ★ 新增：2026-09-29——TPEX 這支 API 目前無法從沙盒環境現場驗證欄位
            # 名稱（WebFetch 打這個網域一直被擋 403），所以這裡沒有偷懶假設
            # 一定是哪個 key，而是依序嘗試官方 OpenAPI 文件/其他上櫃端點常見的
            # 幾種可能命名，找到第一個能解析出合法日期的就用，全部失敗就是
            # None（前端會照實顯示「上櫃資料日期未知，以下市資料日期為準」，
            # 不會顯示一個猜錯的日期）。
            tpex_date = None
            for key in ("Date", "date", "TradingDate", "SecuritiesTradingDate", "d"):
                if key in item:
                    tpex_date = _parse_roc_date(item.get(key))
                    if tpex_date: break
            stocks.append({
                "code": code, "ticker": f"{code}.TWO", "name": name,
                "market": "OTC", "close": close,
                "open": _pf(item.get("Open")), "high": _pf(item.get("High")), "low": _pf(item.get("Low")),
                "volume_lots": round(vol/1000, 0),
                "trade_value": _pf(item.get("TransactionAmount")),
                "change": chg, "change_pct": chg_pct,
                "sector": "", "is_etf": _is_etf_code(code),
                "size_cat": "", "scan_priority": 9,
                "quote_date": tpex_date,
            })
        logger.info(f"TPEX: {len(stocks)} 檔")
        return stocks
    except Exception as e:
        logger.error(f"_fetch_tpex_list: {e}"); return []

# ★ 修正：2026-09-29——使用者回報「產業分類完全沒作用」，實測用 WebFetch 直接
# 打 TWSE OpenAPI t187ap03_L 現場核對：這支 API 回傳的欄位其實叫「產業別」
# （不是原本程式在讀的「產業類別」——這兩個字串長得很像，但完全是不同 key，
# 用 .get() 讀不存在的 key 不會噴錯，只會安靜拿到空字串，這是原本這個 bug
# 完全沒被任何錯誤訊息暴露出來的原因），而且「產業別」裡放的是兩碼數字代碼
# （例如 "24"），不是中文名稱（例如「半導體業」）——這代表就算欄位名稱修對了，
# 不加代碼對照表，sector 欄位存的還是一個沒人看得懂的數字字串，前端顯示、
# SECTOR_SCAN_PRIORITY 掃描優先權、scanner.py 的同產業相關性上限，這些比對
# 中文名稱的地方全部都會比對失敗。
#
# 下面這份代碼表是 TWSE 官方「上市公司產業類別劃分暨調整要點」的標準 32 類
# 分類（另外 80/91/97/99 是管理股票/存託憑證/ETF/未分類這幾個特殊類別）。
# 已用 WebFetch 現場交叉比對驗證過至少 20 組代碼／公司（例如 1101 台泥→01、
# 1301 台塑→03、1402 遠東新→04、2002 中鋼→10、2603 長榮→15、2891 中信金→17、
# 2330 台積電／2454 聯發科／2379 瑞昱→24、4938 和碩／3231 緯創→25、
# 3008 大立光→26、2412 中華電→27、2308 台達電／2382 廣達→28、2317 鴻海→31，
# 皆與官方英文版 ISIN 清單顯示的分類名稱一致），但這份表本身是依公開文件／
# 多個資料點交叉核對重建，不是從單一權威來源整份下載，仍有極小機率個別
# 代碼（尤其是使用頻率極低的舊代碼，如 06/12/13/16/18/32/33/34）跟官方最新
# 定義有出入——如果上線後發現特定股票的產業分類明顯不合理，請直接回報代號，
# 那會是這份表要修正的地方，不是欄位讀取邏輯本身的問題。
INDUSTRY_CODE_MAP = {
    "01": "水泥工業", "02": "食品工業", "03": "塑膠工業", "04": "紡織纖維",
    "05": "電機機械", "06": "電器電纜", "08": "玻璃陶瓷", "09": "造紙工業",
    "10": "鋼鐵工業", "11": "橡膠工業", "12": "汽車工業", "13": "電子工業",
    "14": "建材營造", "15": "航運業", "16": "觀光事業", "17": "金融保險",
    "18": "貿易百貨", "20": "其他", "21": "化學工業", "22": "生技醫療業",
    "23": "油電燃氣業", "24": "半導體業", "25": "電腦及週邊設備業",
    "26": "光電業", "27": "通信網路業", "28": "電子零組件業",
    "29": "電子通路業", "30": "資訊服務業", "31": "其他電子業",
    "32": "文化創意業", "33": "農業科技業", "34": "電子商務業",
    "35": "綠能環保業", "36": "數位雲端業", "37": "運動休閒業",
    "38": "居家生活業", "80": "管理股票", "91": "存託憑證", "97": "ETF",
    "99": "未分類",
}

_SECTOR_FAILED: set = set()   # 12/05：最近一次 _fetch_sector_info 抓失敗的市場（"TSE"／"OTC"），供下載流程沿用上一份分類


def _fetch_sector_info() -> Dict[str, str]:
    # ★ 修正：2026-08-30——這個函式原本非 200、或任何例外，一律安靜回傳 {}，
    #   完全沒有 log。這個函式的結果會被 build_universe() 拿去給每一檔股票標
    #   sector，如果失敗、每一檔股票的 sector 都會是空字串——這件事本身在
    #   scanner.py 的同產業去重邏輯下有嚴重的下游影響（見 scanner.py 的修正
    #   說明：所有股票落在同一個 sector，會讓當天訊號被去重到只剩 1 檔），
    #   所以這裡的失敗一定要留下 log，不能是黑盒子。
    # ★ 12/05（Codex 抓資料稽核 #1，站主 12/05 核准依建議進行）：上市失敗原本直接 return，連獨立的上櫃分類都沒抓。
    #   改為上市、上櫃各自抓、各自記失敗（_SECTOR_FAILED），由下載流程把失敗市場補回上一份官方分類。
    _SECTOR_FAILED.clear()
    result = {}
    try:
        r = source_client.get(TWSE_INFO_URL, headers=HEADERS, timeout=15, share=60)
        if r.status_code != 200:
            logger.warning(f"_fetch_sector_info: HTTP {r.status_code} - {r.text[:200]}")
            raise RuntimeError(f"TWSE HTTP {r.status_code}")
        unmapped_codes = set()
        for i in r.json():
            code = str(i.get("公司代號","")).strip()
            # ★ 修正：2026-09-29——原本讀的是「產業類別」（不存在的欄位名，
            # 永遠拿到空字串），改讀 TWSE 官方實際欄位「產業別」，值是兩碼
            # 數字代碼，要再查表轉成中文名稱。查不到的代碼記下來一次性 log，
            # 不要讓某個代碼查表失敗又是一次「安靜變空字串」。
            raw_industry_code = str(i.get("產業別","")).strip()
            if not code or not raw_industry_code: continue
            name = INDUSTRY_CODE_MAP.get(raw_industry_code)
            if name is None:
                unmapped_codes.add(raw_industry_code)
                continue
            result[code] = name
        if unmapped_codes:
            logger.warning(f"_fetch_sector_info: 有 {len(unmapped_codes)} 個產業代碼不在對照表裡（INDUSTRY_CODE_MAP 需要補上）: {sorted(unmapped_codes)}")
        if not result:
            logger.warning("_fetch_sector_info: HTTP 200 但沒有解析出任何一筆產業分類資料")
            _SECTOR_FAILED.add("TSE")
    except Exception as e:
        logger.warning(f"_fetch_sector_info: {e}")
        _SECTOR_FAILED.add("TSE")
    if True:
        # 2026-10-06：補上櫃產業。原本上櫃一律「其他」（1300 多檔），讓產業排行失真。
        # 櫃買中心「上櫃公司基本資料」同樣有兩碼產業代碼；欄位名稱用關鍵字比對，
        # 抓不到就留下實際欄位名的 log，不讓它安靜失敗。
        n0 = len(result)
        try:
            r2 = source_client.get(TPEX_INFO_URL, headers=HEADERS, timeout=20, share=60)
            if r2.status_code == 200:
                rows = r2.json()
                if rows:
                    keys = list(rows[0].keys())
                    kc = next((k for k in keys if "CompanyCode" in k or "公司代號" in k or k.lower().endswith("code") and "Industry" not in k), None)
                    ki = next((k for k in keys if "Industry" in k or "產業" in k), None)
                    if not kc or not ki:
                        logger.warning(f"_fetch_sector_info(TPEx): 找不到代號/產業欄位，實際欄位={keys}")
                    else:
                        miss = set()
                        for i in rows:
                            code = str(i.get(kc, "")).strip()
                            ic = str(i.get(ki, "")).strip()
                            if not code or not ic or code in result: continue
                            ic = ic.zfill(2) if ic.isdigit() else ic
                            nm = INDUSTRY_CODE_MAP.get(ic)
                            if nm is None:
                                miss.add(ic); continue
                            result[code] = nm
                        logger.info(f"_fetch_sector_info: 上櫃補產業 {len(result)-n0} 檔（欄位 {kc}/{ki}）")
                        if miss:
                            logger.warning(f"_fetch_sector_info(TPEx): 未對照的產業代碼 {sorted(miss)}")
            else:
                logger.warning(f"_fetch_sector_info(TPEx): HTTP {r2.status_code}")
        except Exception as e:
            logger.warning(f"_fetch_sector_info(TPEx): {e}")
            _SECTOR_FAILED.add("OTC")                # 解析到一半出錯：已取得的照用，缺的由上一份補（Codex 12/05）
        if len(result) == n0:
            _SECTOR_FAILED.add("OTC")
        return result


def _fill_failed_sectors(sector_map: Dict[str, str], all_stocks, failed) -> list:
    """12/05：產業分類抓失敗的市場，用上一份官方分類補回（記憶體→硬碟→資料庫），不把整個市場標成「其他」。
    只補失敗市場、且這次沒拿到分類的代號；成功市場一律用新資料。回傳實際有補的市場。"""
    if not failed:
        return []
    need = [st for st in all_stocks if st.get("market") in failed and st.get("code") not in sector_map]
    used = set()
    # 依序找記憶體→硬碟→資料庫，每一層只補前面還沒補到的代號（某一層可能只有另一個市場的分類）
    for src in (lambda: _raw_mem_cache, _read_raw_from_disk, _load_raw_from_db):
        if not need:
            break
        try:
            p = src()
            prev = p.get("sector_map") if isinstance(p, dict) else None
        except Exception:
            prev = None
        if not isinstance(prev, dict) or not prev:
            continue
        rest = []
        for st in need:
            v = prev.get(st["code"])
            if isinstance(v, str) and v:
                sector_map[st["code"]] = v
                used.add(st["market"])
            else:
                rest.append(st)
        need = rest
    if failed:
        logger.warning(f"_fetch_sector_info: {sorted(failed)} 產業分類抓取失敗，沿用上一份官方分類的市場：{sorted(used) or '無（沒有舊資料）'}")
    return sorted(used)

# ★ 修正：2026-09-19——稽核發現這裡漏乘 1000：volume_lots 是「張」（1張=1000股，
# 見上面 build_universe 組資料時 "volume_lots": round(vol/1000, 0)，vol 本身已經是
# 「股數」），但這裡直接拿 volume_lots（張數）乘 close 去估「年化成交金額」，等於
# 少算了 1000 倍的股數換算。實際影響：像台積電這種大型股，估出來的 est 會被低估
# 1000倍，導致幾乎所有股票都被誤判成「小型股」，而 size_cat 又會餵進
# risk_manager.py 的 SWING_PARAMS 去決定停損/停利/移動停損的參數，等於全市場的
# 風控參數長期套錯一組（本該用大型股的寬鬆停損，卻套用小型股的參數）。這裡補回
# 缺的 ×1000（張→股）。
def _classify_size(close, volume_lots) -> str:
    est = close * volume_lots * 1000 * 250 / 1e8
    if est > 500: return "大型股"
    elif est > 100: return "中型股"
    return "小型股"

# ★ 修正：2026-09-03——重大效能/記憶體 bug：get_stock_info() 每一檔股票都會呼叫
# 一次 build_universe()，全市場單次掃描 1000+ 檔，代表這個函式一次掃描會被呼叫
# 1000+ 次；先前每次呼叫都重新開檔、讀取、json.load() 整份全市場清單（上千筆
# dict），再線性掃過去找一檔——不只是浪費 CPU/硬碟 IO，更是每次都在 Python heap
# 上重新配置一份完整清單，用完馬上變垃圾等下次 GC，30 分鐘、1000+ 次的反覆配置/
# 回收，很可能是 Render 512MB 方案上 instance 記憶體壓力、掃描中途被平台重啟的
# 另一個（甚至更主要的）原因，跟 data_fetcher.py 那個無上限快取是同一類問題。
# 這裡加一層簡單的行程內記憶體快取：只要硬碟快取沒過期，同一個 process 內直接
# 回傳記憶體裡那份，不用每次都重新讀檔案、重新反序列化。
_raw_mem_cache: Optional[Dict] = None
_raw_mem_cache_at: float = 0.0

def _save_raw_to_db(payload):
    """★ 2026-10-06：Render 的硬碟每次部署都會清空，原本重啟後第一位訪客得等 8～20 秒重抓全市場。
    把清單同步存進資料庫，重啟時直接載入。"""
    try:
        from state_store import store
        if store.set_meta("universe_raw", payload) is False:
            # 12/06 p2sec：連線池滿或等鎖逾時會回 False；本機快取照常更新，資料庫那份等下一次下載再寫
            logger.warning("_save_raw_to_db: 全市場清單沒有寫進資料庫（資料庫忙碌或逾時），下次下載時再寫")
    except Exception as e:
        logger.warning(f"_save_raw_to_db: {e}")


_market_alert_at = {"上市": 0.0, "上櫃": 0.0}


def _alert_market_fetch_fail(market: str, kept: int):
    """某市場日行情抓失敗、改用前次清單時發 Telegram 告警（每市場至多每 2 小時一次，避免洗版）。"""
    try:
        if time.time() - _market_alert_at.get(market, 0) < 7200:
            return
        _market_alert_at[market] = time.time()
        from telegram_bot import send_alert
        send_alert(f"⚠️ {market}日行情抓取失敗，已沿用前次清單 {kept} 檔（盤中以 MIS 官方即時價覆蓋）。請留意上游 TWSE/TPEX 是否持續異常。")
    except Exception as e:
        logger.warning(f"_alert_market_fetch_fail: {e}")


def _write_raw_to_disk(p):
    """★ 12/05 Codex 稽核 #3：先寫暫存檔再整檔替換（原本直接開目標檔截斷，寫到一半中止會留下半份 JSON，
    之後每次讀取都拋錯、也不會退回資料庫）。"""
    import tempfile
    fd, tmp = tempfile.mkstemp(prefix=".raw_universe.", suffix=".tmp", dir=os.path.dirname(RAW_CACHE_PATH) or ".")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(p, f, ensure_ascii=False)
        os.replace(tmp, RAW_CACHE_PATH)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _read_raw_from_disk():
    """安全讀取硬碟上的原始清單快取（讀不到回 None）；供單一市場抓失敗時沿用前次清單。"""
    try:
        if os.path.exists(RAW_CACHE_PATH):
            with open(RAW_CACHE_PATH, "r", encoding="utf-8") as f:
                p = json.load(f)
            # 12/05：結構也要對（stocks 是 list、每筆是 dict），格式不對當成沒有舊檔
            if (isinstance(p, dict) and isinstance(p.get("stocks"), list) and p["stocks"] and isinstance(p.get("sector_map"), dict)
                    and all(isinstance(x, dict) and {"code", "close", "volume_lots", "is_etf"} <= x.keys() for x in p["stocks"])):
                return p
    except Exception as e:
        logger.warning(f"_read_raw_from_disk: {e}")
    return None


def _load_raw_from_db():
    try:
        from state_store import store
        p = store.get_meta("universe_raw")
        if isinstance(p, dict) and p.get("stocks"):
            return p
    except Exception as e:
        logger.warning(f"_load_raw_from_db: {e}")
    return None


def _expected_latest_date(now=None) -> str:
    """官方日行情「現在應該至少是哪一天」：交易日 15:30 之後＝今天；其餘時間＝前一個交易日。
    ★ 2026-12-27：原本不判斷國定假日（以為「只會多抓幾次」）。實際上 12/25 休市後到下週一收盤前，每 10 分鐘就把全市場
    日行情整份重抓一次，證交所回應連線中斷。改用 freshness 的同一份官方休市判斷（含颱風臨時休市）；讀不到時當成開市（同原本）。"""
    import pytz
    from datetime import datetime, timedelta
    now = now or datetime.now(pytz.timezone("Asia/Taipei"))

    def _open(x) -> bool:
        if x.weekday() > 4:
            return False
        try:
            import freshness
            return freshness.is_trading_day(datetime(x.year, x.month, x.day, 12))
        except Exception:
            return True
    d = now.date()
    if now.hour * 60 + now.minute >= 15 * 60 + 30 and _open(d):
        return d.isoformat()
    d -= timedelta(days=1)
    for _ in range(40):
        if _open(d):
            break
        d -= timedelta(days=1)
    return d.isoformat()


# ★ 12/28 站主「更新速度要跟上」：12/28 實測 15:30 時 OpenAPI 還停在前一個交易日，證交所自己的收盤報表已經有今天。
# 原本 15:30 才第一次去看，會員在那之前看到的都是前一天收盤。14:40 起（盤後定價交易 14:30 結束）每 5 分鐘先看報表，
# 日期是今天才更新。這份標 early，15:30 後照原本的流程再抓一次定案，16:30 掃描讀到的內容和以前一樣。
EARLY_QUOTE_FROM, _FINAL_FROM = (14, 40), (15, 30)
_early_tse: Dict = {"day": None, "rows": None, "tried": 0.0}


def early_refresh(now) -> bool:
    """收盤後提早更新上市日行情。now：台北時間。回傳是否有更新。只由 freshness.job_poll 呼叫。"""
    if not EARLY_QUOTE_FROM <= (now.hour, now.minute) < _FINAL_FROM:
        return False
    import freshness
    day = now.strftime("%Y-%m-%d")
    raw = _raw_mem_cache or _load_raw_from_db() or {}
    if not freshness.is_trading_day(now) or (raw.get("tse_quote_date") or "") >= day or time.time() - _early_tse["tried"] < 270:
        return False
    _early_tse["tried"] = time.time()
    rows = _twse_list_from_report()
    if not rows or dominant_quote_date(rows) != day:
        return False
    try:
        _early_tse.update(day=day, rows=rows)
        build_universe(force_refresh=True)
    finally:
        _early_tse.update(day=None, rows=None)
    logger.info(f"上市收盤行情提早更新：{day}，{len(rows)} 檔（{now:%H:%M}）")
    return True


def _date_stale(raw, now=None) -> bool:
    """快取裡的官方行情日期比「應有的最新交易日」舊，且距上次抓取超過 30 分鐘 → 視為過期，要重抓。
    （2026-10-07：原本只看抓取時間 24 小時，16:00 抓到證交所還沒更新的前一天資料後，會一路沿用到隔天。）"""
    try:
        ds = [x for x in (raw.get("tse_quote_date"), raw.get("otc_quote_date")) if x]
        if not ds:
            return False
        exp = _expected_latest_date(now)
        if raw.get("early") and exp == raw["early"]:
            return time.time() - raw.get("fetched_at", 0) > 300          # 提早更新的那份，15:30 後一定再抓一次定案
        if min(ds) >= exp:
            return False
        return time.time() - raw.get("fetched_at", 0) > 600   # 落後時每 10 分鐘追一次（原為 30 分鐘），上游一補上就立刻拿到
    except Exception:
        return False


def _market_coverage_bad(raw) -> bool:
    """快取裡缺一整個市場（上市或上櫃）就視為壞掉、要重抓。
    （2026-10-16 根因：STOCK_DAY_ALL 失效時曾把『只有上櫃』的半套清單寫進 DB，之後因日期判斷
    不過期而一直沿用，上市整個消失。這裡偵測缺市場就強制重抓，但距上次抓取 <10 分鐘不重試，
    避免上游全掛時每個請求都重抓。）"""
    try:
        stocks = raw.get("stocks") or []
        if not stocks:
            return True
        mk = {s.get("market") for s in stocks}
        if "TSE" in mk and "OTC" in mk:
            return False
        return time.time() - raw.get("fetched_at", 0) > 600
    except Exception:
        return False


def refresh_if_date_stale() -> bool:
    """排程用：官方日行情日期過期就強制重抓。回傳是否有重抓。"""
    raw = _raw_mem_cache or _load_raw_from_db()
    if raw is None or _date_stale(raw):
        build_universe(force_refresh=True)
        return True
    return False


def _raw_cache_valid():
    if not os.path.exists(RAW_CACHE_PATH): return False
    return time.time() - os.path.getmtime(RAW_CACHE_PATH) < CACHE_TTL

def _mark_intraday_base(payload):
    """在台北時間 13:33 前抓到、而行情日期就是抓取當天的列，只可能是盤中行情（官方日行情收盤後才有當天日期）。
    舊版 MIS 備援底表沒有 intraday_base 標記，部署後仍可能從快取讀到；這裡依抓取時間補上，
    避免 13:33 後被當成收盤而與上櫃收盤合併計算，或擋住較新的收盤快照（Codex 排行榜審查第 4 輪）。"""
    try:
        if not isinstance(payload, dict) or payload.get("_ib_marked") or payload.get("phase_marked"):
            return payload            # 新版下載時已依「開始抓取」時間精確標記，不再推估
        fa = payload.get("fetched_at")
        if fa:
            from datetime import datetime as _dt, timezone as _tz, timedelta as _tdl
            n = _dt.fromtimestamp(float(fa), _tz(_tdl(hours=8)))
            # 舊快取只有「完成」時間：MIS 批次可能 13:32 開始、13:34 才寫入。官方日行情 14:00 前不會有當天日期，
            # 所以 14:00 前寫入、標當天的非快照列一律視為盤中（寧可保守；較新的收盤快照仍會覆蓋；Codex 第 5 輪）
            # 13:33 前寫入：一定是盤中取樣。13:33～14:00 寫入：無法分辨是收盤前開始取樣（盤中）還是收盤後（收盤），
            # 標為「階段不明」，不與盤中或收盤任一邊合併計算，較新的快照照樣覆蓋（Codex 第 11 輪）
            _mm = n.hour * 60 + n.minute
            if _mm < 14 * 60:
                day = n.strftime("%Y-%m-%d")
                for r in payload.get("stocks") or []:
                    if r.get("quote_date") == day and not r.get("intraday_base") and not r.get("live"):
                        r["intraday_base" if _mm < 13 * 60 + 33 else "phase_unknown"] = True
                        r["base_at"] = float(fa)      # 寫入時間（晚於取樣）；收盤快照不受此限，見 build_live_universe
        # 舊版 MIS 備援把未知成交量存成 0：有成交價（有漲跌幅）卻 0 張，標為成交量未知（Codex 第 6 輪）。
        # 只認 MIS 列：MIS 解析寫整數 0；官方日行情解析寫浮點（round(股數/1000, 0)），不足 1 張的零股成交會是 0.0，
        # 那是官方已知的量，不可改成未知（Codex 第 7 輪）
        for r in payload.get("stocks") or []:
            if (type(r.get("volume_lots")) is int and r.get("volume_lots") == 0
                    and r.get("change_pct") is not None and not r.get("volume_unknown")
                    and not (r.get("no_trade_today") or r.get("price_is_ref") or r.get("no_trade_date"))):
                r["volume_unknown"] = True
        payload["_ib_marked"] = True
    except Exception as e:
        logger.warning(f"_mark_intraday_base: {e}")
    return payload


def _get_raw_universe(force_refresh=False) -> Dict:
    return _mark_intraday_base(_get_raw_universe_inner(force_refresh))


def _get_raw_universe_inner(force_refresh=False) -> Dict:
    """抓（或讀快取）全市場「未經任何流動性/價格門檻過濾」的原始清單＋產業分類。
    回傳 {"stocks":[...每檔股票原始資料...], "sector_map":{代號:產業}, "fetched_at":
    抓取時間戳, "fetch_ok": 本次是否真的成功抓到資料（False代表用的是舊快取或備援）}。
    build_universe()（掃描池，套 200張/5元門檻）跟 build_full_universe()（個股
    研究頁查詢用，不套門檻，讓使用者查得到全部上市櫃股票）共用這份底層資料，
    同一次刷新只打一次 TWSE/TPEX 官方 API。
    """
    global _raw_mem_cache, _raw_mem_cache_at
    os.makedirs("instance", exist_ok=True)

    if not force_refresh and not os.path.exists(RAW_CACHE_PATH):
        _p = _load_raw_from_db()
        if _p and time.time() - _p.get("fetched_at", 0) < CACHE_TTL and not _date_stale(_p) and not _market_coverage_bad(_p):
            try:
                _write_raw_to_disk(_p)
            except Exception:
                pass
            _raw_mem_cache, _raw_mem_cache_at = _p, time.time()
            logger.info(f"品種清單：從資料庫載入（{len(_p['stocks'])} 檔），免重新下載")
            return _p

    if not force_refresh and _raw_cache_valid():
        if _raw_mem_cache is not None and time.time() - _raw_mem_cache_at < CACHE_TTL:
            _c = _raw_mem_cache
        else:
            _c = _read_raw_from_disk()             # 12/05：檔案壞掉讀不到 → 直接重新下載（不拋錯）
        if _c is None:
            pass
        elif not _date_stale(_c) and not _market_coverage_bad(_c):
            if _c is not _raw_mem_cache:
                logger.info("使用快取原始品種清單")
                _raw_mem_cache, _raw_mem_cache_at = _c, time.time()
            return _c
        elif _market_coverage_bad(_c):
            logger.warning("快取缺一整個市場（上市或上櫃），強制重新下載")
        else:
            logger.info("官方日行情的資料日期已過期，重新下載")

    if not force_refresh:
        import req_budget as _rb
        if _rb.in_request():
            return _raw_for_web(_rb)
    return _download_raw_universe_once()


_RAW_WEB_WAIT = 1.0          # 手上有上一份清單時，網頁最多等新下載幾秒（正常下載約 1～3 秒；先回上一份、背景更新）
_RAW_WEB_WAIT_COLD = 5.0     # 完全沒有清單（全新部署、資料庫也沒有）時最多等幾秒（12/28：原 8 秒，搜尋在前端 8 秒就放棄）
_RAW_WEB_FAIL_S = 15.0       # 完全沒有清單、剛下載失敗：這幾秒內的網頁請求直接沿用「沒抓到」的結果，不每次都重抓（背景排程不受影響）
_raw_web_fail = {"at": 0.0, "v": None}


def _raw_for_web(_rb) -> Dict:
    """★ 2026-12-20 載入效能：網頁請求需要重新下載全市場清單時（快取過期、資料日期落後），不再由網頁執行緒同步下載。
    故障注入（證交所／櫃買逾時）：漲跌家數、排行、類股、篩選器、個股頁全部卡在這裡等下載（各 9 秒～數分鐘）。
    改成背景下載（同一時間只一份，見 _download_raw_universe_once），網頁最多等 _RAW_WEB_WAIT 秒；
    等不到就先用上一份清單（記憶體→硬碟→資料庫）。上一份清單每一列都帶自己的行情日期，上市／上櫃日期分開標示
    （get_universe_data_meta），不會被當成今天；背景下載完成後下一個請求就是新的。
    完全沒有清單時最多等 _RAW_WEB_WAIT_COLD 秒，仍等不到就丟 req_budget.Pending（端點照實回讀取失敗，不回空清單）。
    排程、掃描（非網頁請求）不經過這裡，照舊同步下載。"""
    prev = _raw_mem_cache
    if not (isinstance(prev, dict) and prev.get("stocks")):
        prev = _read_raw_from_disk()
    if not (isinstance(prev, dict) and prev.get("stocks")):
        prev = _load_raw_from_db()
    has_prev = isinstance(prev, dict) and bool(prev.get("stocks"))
    if not has_prev and _raw_web_fail["v"] is not None and time.time() - _raw_web_fail["at"] < _RAW_WEB_FAIL_S:
        return _raw_web_fail["v"]
    try:
        got = _rb.run("universe_raw", _download_raw_universe_once,
                      _RAW_WEB_WAIT if has_prev else _RAW_WEB_WAIT_COLD,
                      join_budget=0.0 if has_prev else None)
        if not has_prev and not got.get("stocks"):
            _raw_web_fail.update(at=time.time(), v=got)
        return got
    except _rb.Pending:
        if has_prev:
            logger.info("品種清單：背景下載中，本次網頁請求先用上一份清單（各列照實帶行情日期）")
            return prev
        raise


_RAW_DL_LOCK = threading.Lock()

_KEEP_COMPLETE_RATIO = 0.9    # 已存那份至少九成是已定案的官方行情列，才拿來比較
_FILL_FIELDS = ("close", "open", "high", "low")
_FILL_PAIR = ("change", "change_pct")      # 漲跌與漲跌幅成對補：只在這次兩欄都缺時才一起補（獨立複審 12/06：避免「漲跌 0、漲跌幅 2%」）


def _is_final_row(s: Dict) -> bool:
    return not (s.get("intraday_base") or s.get("phase_unknown") or s.get("live"))


def _fill_same_day(fresh_row: Dict, prior_row: Dict):
    """同一行情日、同為已定案的兩列：以這次的為主（明確給的值，含 0，一律保留），這次缺的欄位用已存的補。
    成交量：這次標成未知（volume_unknown）而已存的是已知量時，用已存的量。回傳 (列, 是否有補)。"""
    out, n = dict(fresh_row), 0
    for f in _FILL_FIELDS:
        if out.get(f) is None and prior_row.get(f) is not None:
            out[f] = prior_row[f]; n += 1
    if all(out.get(f) is None for f in _FILL_PAIR) and all(prior_row.get(f) is not None for f in _FILL_PAIR):
        for f in _FILL_PAIR:
            out[f] = prior_row[f]
        n += 1
    if out.get("volume_unknown") and not prior_row.get("volume_unknown") and prior_row.get("volume_lots") is not None:
        out["volume_lots"] = prior_row["volume_lots"]; out.pop("volume_unknown", None); n += 1
    return out, bool(n)


def _keep_newer_market(fresh: List[Dict], prior_stocks: List[Dict], market: str):
    """12/06（Codex 抓資料稽核 #2）：某市場這次抓到的行情，和上一份已存的同市場官方行情逐檔比較。
    只拿已存那份裡「已定案」的列（不含盤中底表、階段不明、即時覆蓋的列）比較與沿用：
    - 每一檔取行情日期較新的那一列（已存的較新就沿用，保留原行情日期）；
    - 同一個行情日、兩邊都是已定案列：以這次的為主，這次缺的欄位（或缺的代號）用已存的同日列補回。
    已存那份大半是盤中／階段不明的列時不比較；這次的列判斷不出行情日期時那一檔照用這次的（不猜）。
    回傳 (要用的列, 原因或 None)：newer_date＝整個市場已存的代表日較新；newer_rows＝個別代號已存的較新；
    filled_same_day＝同日補缺欄位／缺代號。"""
    if not fresh:
        return fresh, None
    prior_m = [s for s in (prior_stocks or []) if isinstance(s, dict) and s.get("market") == market]
    if not prior_m:
        return fresh, None
    final = [s for s in prior_m if _is_final_row(s)]
    if len(final) < _KEEP_COMPLETE_RATIO * len(prior_m):
        return fresh, None                      # 已存那份大半是盤中／階段不明的列：不拿來擋新資料
    pd, fd = dominant_quote_date(final), dominant_quote_date(fresh)
    if not pd or not fd:
        return fresh, None
    pm = {s.get("code"): s for s in final if s.get("quote_date")}
    out, n_old, n_fill = [], 0, 0
    seen = set()
    for s in fresh:
        c = s.get("code"); seen.add(c)
        p0 = pm.get(c)
        q = s.get("quote_date")
        if p0 is None or not q:
            out.append(s)
        elif p0["quote_date"] > q:
            out.append(dict(p0)); n_old += 1                 # 這一檔已存的較新
        elif p0["quote_date"] == q and _is_final_row(s):
            r, filled = _fill_same_day(s, p0)
            out.append(r); n_fill += int(filled)
        else:
            out.append(s)
    # 這次沒有的代號：已存那列的日期不早於這次的代表日才補回（較舊的不補，避免把已下市或停牌很久的舊列帶回）
    add = [dict(p) for c, p in pm.items() if c not in seen and p.get("quote_date") >= fd]
    if not (n_old or n_fill or add):
        return fresh, None
    _lbl = "上市" if market == "TSE" else "上櫃"
    reason = "newer_date" if pd > fd else ("newer_rows" if n_old else "filled_same_day")
    logger.warning(f"{_lbl}日行情：本次抓到 {fd}（{len(fresh)} 檔），已存官方行情 {pd}；"
                   f"{n_old} 檔沿用較新的已存列、{n_fill} 檔補缺欄位、補回 {len(add)} 檔（保留原行情日期）")
    return out + add, reason


def _best_prior_by_market(cands: List[Dict]) -> Optional[Dict]:
    """記憶體／硬碟／資料庫三份已存清單，逐市場挑已定案行情代表日最新的那一份（多實例時別台可能已存了較新的）。"""
    best = {}
    for c in cands:
        rows = c.get("stocks") or []
        for mk in ("TSE", "OTC"):
            m_rows = [r for r in rows if isinstance(r, dict) and r.get("market") == mk]
            if not m_rows:
                continue
            d = dominant_quote_date([r for r in m_rows if _is_final_row(r)]) or ""
            if mk not in best or d > best[mk][0]:
                best[mk] = (d, m_rows)
    if not best:
        return None
    return {"stocks": [r for mk in ("TSE", "OTC") if mk in best for r in best[mk][1]], "_ib_marked": True}


_RAW_LAST_TRY: Dict = {}        # 最近一次下載嘗試：完成時間與結果（給排隊等鎖的執行緒共用）


def _download_raw_universe_once() -> Dict:
    """★ 2026-12-01：同時只允許一個執行緒下載全市場清單（單一航班）。
    日誌 12/01 16:40:51 同一秒有 8 個執行緒各自判定「日期過期」而同時重新下載，等於對證交所／櫃買連打 8 次。
    拿到鎖之後，若在「等鎖這段期間」別的執行緒剛下載完成，直接沿用它的結果；否則照常下載。"""
    t_wait = time.time()
    with _RAW_DL_LOCK:
        c = _raw_mem_cache
        if c is not None and float(c.get("fetched_at") or 0) >= t_wait:
            return c
        # 12/20 系統稽核：上一個執行緒在我等鎖期間才「嘗試過」（失敗、回舊快取，fetched_at 仍是舊的）時，
        # 原本每個等待者都會再各自下載一次，官方來源故障時 12 條執行緒輪流卡住。改成共用那一次的結果。
        last = _RAW_LAST_TRY
        if last.get("done_at", 0) >= t_wait and last.get("result") is not None:
            return last["result"]
        res = _download_raw_universe()
        _RAW_LAST_TRY.update(done_at=time.time(), result=res)
        return res


def _download_raw_universe() -> Dict:
    global _raw_mem_cache, _raw_mem_cache_at
    logger.info("下載全市場原始品種清單（含上市+上櫃，未過濾）...")
    tse  = _fetch_twse_list()
    tpex = _fetch_tpex_list()
    # 12/27：原本解析時就把名單內的代號整列丟掉，全站清單、漲跌家數、個股頁都查不到處置股。改為照收，
    # 但先分開放、最後才併入並標記，由 build_universe（掃描池）排除 → 中間的合併與沿用邏輯、掃描範圍都與原本相同。
    _blk_rows = [s for s in tse + tpex if s["code"] in BLACKLIST_CODES]
    tse, tpex = ([s for s in x if s["code"] not in BLACKLIST_CODES] for x in (tse, tpex))

    # ★ 2026-10-16 根因修復：上市（STOCK_DAY_ALL）或上櫃任一支抓失敗回空時，原本
    # `all_stocks = [] + 另一市場` 仍非空，程式就「默默只用另一個市場」繼續跑，還把這份
    # 缺一整個市場的清單覆蓋掉好快取——結果整個市場的股票全部「查無」、排行榜空白，
    # 要等 24 小時或重啟才復原（這正是使用者回報「查無 2317、排行榜上市全空」的根因）。
    # 修法：某市場抓不到時，用前一次清單（記憶體→硬碟→DB）把那個市場補回來（保留舊的
    # quote_date，盤中 build_live_universe() 會用 MIS 官方即時價覆蓋，不會顯示過期價），
    # 標記該市場為 stale 並告警；絕不讓一整個市場從清單裡消失。
    tse_stale = otc_stale = False
    tse_kept = otc_kept = None
    # 12/06（Codex 抓資料稽核 #2）：上市 API 落後、網站也失敗時，仍會回非空的舊表；上櫃也可能回舊表。
    # 存檔前逐市場和上一份已存的官方行情比：已存的日期較新，或同一天但這次少了一成以上的檔數，
    # 就沿用已存那份（保留原本的行情日期），不讓較舊或殘缺的行情把較新的版本覆蓋掉。
    # 只要有一邊抓到就比（另一邊抓失敗時照下面原本的方式沿用前次清單；Codex 審查 12/06）
    _prior_raw = None
    if tse or tpex:
        # 記憶體、硬碟、資料庫都看：多實例時這台記憶體裡的可能比別台剛存進資料庫的舊（Codex 第 3 輪）
        _cands = [_mark_intraday_base(c) for c in (_raw_mem_cache, _read_raw_from_disk(), _load_raw_from_db()) if c]
        _blk_rows += [s for c in _cands for s in c.get("stocks") or [] if s.get("blk_at_fetch")]
        _cands = [dict(c, stocks=[s for s in c.get("stocks") or [] if not s.get("blk_at_fetch")]) for c in _cands]
        _prior_raw = _best_prior_by_market(_cands)
        if _prior_raw:
            _pst = _prior_raw.get("stocks") or []
            tse, tse_kept = _keep_newer_market(tse, _pst, "TSE")
            tpex, otc_kept = _keep_newer_market(tpex, _pst, "OTC")
            # 只有沿用「較新日期」的那份才標 stale（本次來源落後）；同日補缺列不算
            tse_stale, otc_stale = tse_kept == "newer_date", otc_kept == "newer_date"
    if not tse or not tpex:
        # 沿用的舊列先補標行情階段與未知量，再併入新清單（新清單會帶 phase_marked，之後不再補標；Codex 第 6 輪）
        prior = _mark_intraday_base(_prior_raw or _raw_mem_cache or _read_raw_from_disk() or _load_raw_from_db())
        _blk_rows += [s for s in (prior or {}).get("stocks") or [] if s.get("blk_at_fetch")]
        prior_stocks = [s for s in (prior or {}).get("stocks") or [] if not s.get("blk_at_fetch")]
        if not tse:
            kept = [s for s in prior_stocks if s.get("market") == "TSE"]
            if kept:
                tse, tse_stale = kept, True
                logger.warning(f"上市日行情抓取失敗，沿用前次上市清單 {len(kept)} 檔（盤中以 MIS 官方即時價覆蓋）")
                _alert_market_fetch_fail("上市", len(kept))
        if not tpex:
            kept = [s for s in prior_stocks if s.get("market") == "OTC"]
            if kept:
                tpex, otc_stale = kept, True
                logger.warning(f"上櫃日行情抓取失敗，沿用前次上櫃清單 {len(kept)} 檔（盤中以 MIS 官方即時價覆蓋）")
                _alert_market_fetch_fail("上櫃", len(kept))

    all_stocks = tse + tpex
    # 排除名單內的列：每檔取行情日最新的那一列；比該市場代表日還舊的不帶（避免帶回早已下市的舊列）
    _have, _blk_best = {s.get("code") for s in all_stocks}, {}
    for s in _blk_rows:
        c, q = s["code"], str(s.get("quote_date") or "")
        if c not in _have and (c not in _blk_best or q > str(_blk_best[c].get("quote_date") or "")):
            _blk_best[c] = s
    _dd = {"TSE": dominant_quote_date(tse) or "", "OTC": dominant_quote_date(tpex) or ""}
    all_stocks += [dict(s, blk_at_fetch=True) for s in _blk_best.values()
                   if str(s.get("quote_date") or "") >= _dd.get(s.get("market"), "")] if all_stocks else []

    if not all_stocks:
        logger.error("_get_raw_universe: 無法下載品種清單")
        if _raw_mem_cache is not None:
            logger.warning("_get_raw_universe: 本次刷新失敗，沿用記憶體裡的舊快取")
            return _raw_mem_cache
        _old = _read_raw_from_disk()            # 12/05：硬碟檔壞掉時不拋錯（行為同「沒有舊檔」）
        if _old:
            logger.warning("_get_raw_universe: 本次刷新失敗，改讀硬碟舊快取（可能已過期）")
            _raw_mem_cache = _old
            _raw_mem_cache_at = time.time()
            return _raw_mem_cache
        return {"stocks": [], "sector_map": {}, "fetched_at": time.time(), "fetch_ok": False,
                "quote_trading_date": None, "tse_quote_date": None, "otc_quote_date": None,
                "dates_mismatch": False}

    sector_map = _fetch_sector_info()
    _sector_fallback = _fill_failed_sectors(sector_map, all_stocks, set(_SECTOR_FAILED))
    if not sector_map:
        logger.warning(
            f"_get_raw_universe: 產業分類資料抓取失敗，本次 {len(all_stocks)} 檔股票全部會被標成"
            f"「其他」——這會讓 scanner.py 的同產業去重邏輯把每天的訊號都收斂到只剩 1 檔"
            f"（已在 scanner.py 加防呆略過去重，但這裡還是先留下明確的根因記錄）"
        )

    # ★ 修正：2026-09-29——使用者回報「市場總覽的上漲/下跌家數全部加起來的
    # 數字其實都有錯」，實測驗證找到真正的根因：TWSE STOCK_DAY_ALL（上市）
    # 跟 TPEX tpex_mainboard_quotes（上櫃）這兩支官方 API「不是同時更新的」
    # ——現場核對發現 TWSE 這支目前還停在 2026-09-24（受 09-25~09-28 連續
    # 假期影響，官方尚未補上最新收盤資料），但 TPEX 那支已經是 2026-09-29
    # （今天）的資料。原本這裡只取一個「quote_trading_date」代表全市場
    # （優先用 TWSE 的日期），把上市/上櫃兩邊「實際上不是同一個交易日」的
    # 資料當成同一天，直接加總算「上漲家數/下跌家數」，等於把 09-24 那天
    # 上市股票的漲跌，跟 09-29 今天上櫃股票的漲跌混在一起相加——這個總數在
    # 兩邊日期不一致時本來就沒有意義，是使用者說「數字都有錯」的真正原因，
    # 不是加總的程式邏輯本身寫錯。修正：分別記錄 tse_quote_date／
    # otc_quote_date 兩個日期，讓 get_market_breadth()／前端可以各自算、
    # 各自標示，並在兩邊日期不同時明確示警，而不是假裝這是同一天的市場
    # 總覽。quote_trading_date 保留（優先 TWSE、退而求其次 TPEX）供舊欄位
    # 相容使用，但新增的兩個欄位才是正確判斷「這筆資料到底是哪一天」的依據。
    # 12/06 獨立複審 L1：合併後同一市場可能混有沿用的已存列，改取「最多檔所在的行情日」，不取第一列的日期
    tse_quote_date = dominant_quote_date(tse)
    otc_quote_date = dominant_quote_date(tpex)
    quote_trading_date = tse_quote_date or otc_quote_date

    payload = {"stocks": all_stocks, "sector_map": sector_map, "sector_fallback": _sector_fallback,
               "fetched_at": time.time(), "fetch_ok": True, "phase_marked": True,
               "quote_trading_date": quote_trading_date,
               "tse_quote_date": tse_quote_date,
               "otc_quote_date": otc_quote_date,
               "tse_stale": tse_stale, "otc_stale": otc_stale,
               "early": _early_tse["day"] if _early_tse["rows"] else None,      # 15:30 前提早更新的日期；定案後是 None
               # 沿用已存官方行情的原因（newer_date＝已存代表日較新／newer_rows＝個別代號已存較新／filled_same_day＝同日補缺）；None＝用本次抓到的
               "tse_kept_prior": tse_kept, "otc_kept_prior": otc_kept,
               "dates_mismatch": bool(tse_quote_date and otc_quote_date and tse_quote_date != otc_quote_date)}
    _write_raw_to_disk(payload)
    _save_raw_to_db(payload)
    _raw_mem_cache, _raw_mem_cache_at = payload, time.time()
    logger.info(f"原始品種清單: {len(all_stocks)} 檔（上市+上櫃，未過濾）")
    return payload

def build_universe(force_refresh=False) -> List[Dict]:
    """回傳「掃描池」清單（list of dict）：套用 config.py THRESH['min_avg_volume']
    （目前 200 張）流動性門檻＋收盤價>5 元門檻，這是 scanner.py 每日掃描候選、
    市場總覽頁漲跌家數/產業排行/篩選器的資料來源——這個門檻是為了「值不值得
    產生交易訊號」設計的，避免對幾千檔冷門雞蛋水餃股跑技術指標（成本太高）。
    ★ 個股研究頁查詢單一股票不透過這個函式，改用不設門檻的 build_full_universe()
    （使用者明確要求：查詢範圍要涵蓋全部上市櫃股票，不能只限這裡的掃描池候選）。
    """
    _refresh_blacklist_if_stale()
    raw = _get_raw_universe(force_refresh)
    all_stocks, sector_map = raw["stocks"], raw["sector_map"]

    if not all_stocks:
        logger.error("build_universe: 無法取得原始品種清單，使用備份")
        return _get_fallback_universe()

    result = []
    for orig in all_stocks:
        s = dict(orig)  # 複製一份，不要動到 _get_raw_universe 快取裡的原始 dict
        if s.pop("blk_at_fetch", None): continue      # 下載當時在排除名單內：這份清單用到底都不進掃描池（同原本行為）
        if s["close"] <= 5: continue
        if s["volume_lots"] < THRESH["min_avg_volume"]: continue
        s["sector"] = sector_map.get(s["code"], "其他")
        s["size_cat"] = "ETF" if s["is_etf"] else _classify_size(s["close"], s["volume_lots"])
        s["scan_priority"] = 1 if s["is_etf"] else SECTOR_SCAN_PRIORITY.get(s["sector"], 9)
        result.append(s)

    # 排序：優先權 → 成交量
    result.sort(key=lambda x: (x["scan_priority"], -x["volume_lots"]))
    return _filter_blacklist(result)

# ★ 新增：2026-09-29——個股研究頁專用：回傳全部上市＋上櫃股票（只排除收盤價
# <=0 的無效資料列），不套用 build_universe() 的成交量/價格門檻，也不排除
# 處置/注意股（研究頁本來就該查得到，但用 is_disposal_or_attention 明確標出
# 來，讓使用者知道這檔目前被列管、波動可能極端）。額外附上 in_scan_universe
# 欄位，讓前端可以誠實告知使用者「這檔目前是否會被每日訊號掃描納入候選」。
def build_full_universe(force_refresh=False) -> List[Dict]:
    _refresh_blacklist_if_stale()
    raw = _get_raw_universe(force_refresh)
    all_stocks, sector_map = raw["stocks"], raw["sector_map"]
    if not all_stocks:
        logger.error("build_full_universe: 無法取得原始品種清單，使用備份")
        return _get_fallback_universe()
    result = []
    for orig in all_stocks:
        if orig["close"] <= 0: continue
        s = dict(orig)
        _blk = s.pop("blk_at_fetch", None) or s["code"] in BLACKLIST_CODES
        s["sector"] = sector_map.get(s["code"], "其他")
        s["size_cat"] = "ETF" if s["is_etf"] else _classify_size(s["close"], s["volume_lots"])
        s["in_scan_universe"] = not _blk and s["close"] > 5 and s["volume_lots"] >= THRESH["min_avg_volume"]
        s["is_disposal_or_attention"] = _watch_flag(s["code"])
        result.append(s)
    result.sort(key=lambda x: x["code"])
    _persist_official_volumes(result)
    _persist_breadth(result, raw.get("fetched_at"))
    return result


# ───────── 全市場掛牌總表（★ 2026-12-02 使用者：「只要是上市櫃就要找得到，跟有沒有成交無關」） ─────────
# 研究用清單（build_full_universe）的來源常是「當天有成交才列出」的報表，又排除收盤價 ≤0，冷門 ETF／ETN／股票
# 整天沒成交就從搜尋與個股頁消失。這裡另外維護一份「官方掛牌總表」，只給搜尋與個股頁查詢用（不併入
# build_full_universe：那份被漲跌家數、盤中快照、掃描等共用，不能動）：
#   ① 證交所 OpenAPI STOCK_DAY_ALL（上市全部證券，含當日無成交者，2026-12-02 實測 1397 檔）
#   ② 櫃買 OpenAPI tpex_mainboard_quotes（上櫃全部，含無成交者，實測 1023 檔）
#   ③ 證交所／櫃買公司基本資料（補上暫停交易等不在行情表的公司）
# 價格只採「該官方日行情當日確實有成交」的收盤價並附上那一天的日期；當日無成交就留空（不拿更舊的價格冒充）。
TWSE_DAYALL_OPENAPI = "https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL"
TPEX_QUOTES_OPENAPI = "https://www.tpex.org.tw/openapi/v1/tpex_mainboard_quotes"
_MASTER_TTL = 6 * 3600
_master = {"at": 0.0, "map": None, "loaded": False, "building": False}
_master_lock = threading.Lock()


def _inst_type(code: str) -> str:
    if code.startswith("00"):
        return "ETF"
    if len(code) == 6 and code.startswith("02"):
        return "ETN"
    return "股票"


def _master_entry(code, name, market, close, chg, vol_lots, qdate, src):
    traded = close is not None and (vol_lots or 0) > 0
    close = close if traded else None
    chg = chg if traded else None
    chg_pct = round(chg / (close - chg) * 100, 2) if (traded and chg is not None and close - chg > 0) else None
    return {"code": code, "ticker": f"{code}.{'TW' if market == 'TSE' else 'TWO'}", "name": name, "market": market,
            "close": close, "change": chg, "change_pct": chg_pct, "volume_lots": vol_lots if traded else 0,
            "quote_date": qdate, "traded_on_quote_date": traded, "inst_type": _inst_type(code),
            "is_etf": _is_etf_code(code), "sector": "", "size_cat": "ETF" if _is_etf_code(code) else "",
            "in_scan_universe": False, "from_master": True, "master_source": src}


def _master_fetch() -> Dict[str, Dict]:
    out: Dict[str, Dict] = {}
    ok_markets = set()
    try:
        r = source_client.twice(lambda: source_client.get(TWSE_DAYALL_OPENAPI, headers=HEADERS, timeout=(5, 25), share=60), TWSE_DAYALL_OPENAPI)
        rows = r.json() if r.status_code == 200 else None
        if isinstance(rows, list) and rows:
            for it in rows:
                code = str(it.get("Code") or "").strip()
                name = str(it.get("Name") or "").strip()
                if not code or not name or not _is_valid_code(code):
                    continue
                try:
                    vol = float(str(it.get("TradeVolume") or "0").replace(",", "") or 0) / 1000
                except Exception:
                    vol = 0
                e = _master_entry(code, name, "TSE", _pf(it.get("ClosingPrice")), _parse_change(it.get("Change")),
                                  round(vol, 3), _parse_roc_date(it.get("Date")), "twse_openapi_stock_day_all")
                out[e["ticker"]] = e
            ok_markets.add("TSE")
    except Exception as ex:
        logger.warning(f"掛牌總表（上市）失敗：{type(ex).__name__}")
    try:
        r = source_client.twice(lambda: source_client.get(TPEX_QUOTES_OPENAPI, headers=HEADERS, timeout=(5, 25), share=60), TPEX_QUOTES_OPENAPI)
        rows = r.json() if r.status_code == 200 else None
        if isinstance(rows, list) and rows:
            for it in rows:
                code = str(it.get("SecuritiesCompanyCode") or "").strip()
                name = str(it.get("CompanyName") or "").strip()
                if not code or not name or not _is_valid_code(code):
                    continue
                try:
                    vol = float(str(it.get("TradingShares") or "0").replace(",", "") or 0) / 1000
                except Exception:
                    vol = 0
                e = _master_entry(code, name, "OTC", _pf(it.get("Close")), _parse_change(it.get("Change")),
                                  round(vol, 3), _parse_roc_date(it.get("Date")), "tpex_openapi_mainboard_quotes")
                out[e["ticker"]] = e
            ok_markets.add("OTC")
    except Exception as ex:
        logger.warning(f"掛牌總表（上櫃）失敗：{type(ex).__name__}")
    try:   # 公司基本資料：補上不在行情表裡的公司（暫停交易等），只有名稱、沒有價格
        import company_info
        prof = company_info._cached("profile", company_info._build_profile_map) or {}
        for code, p in prof.items():
            mk = "TSE" if p.get("market") == "TSE" else "OTC"
            t = f"{code}.{'TW' if mk == 'TSE' else 'TWO'}"
            if t not in out and code.isdigit() and (p.get("name") or "").strip():
                out[t] = _master_entry(code, str(p.get("name")).strip(), mk, None, None, 0, None, "company_profile")
    except Exception as ex:
        logger.warning(f"掛牌總表（公司基本資料）失敗：{type(ex).__name__}")
    _master["ok_markets"] = set(ok_markets)
    return out if ok_markets else {}


def _master_max_date(m) -> str:
    try:
        return max((str(v.get("quote_date") or "") for v in (m or {}).values()), default="")
    except Exception:
        return ""


def _master_ttl(m) -> float:
    """★ 2026-12-03 使用者「资料发布之后都要去抓取」：平日 15:30（台北）後，手上的掛牌總表若還不是今天的收盤，
    30 分鐘就重抓（原本固定 6 小時，13 點抓的表會把前一天收盤用到晚上 7 點）。"""
    try:
        now = datetime.now(timezone(timedelta(hours=8)))
        # 12/27：應有日期改用官方休市判斷（休市日不再每 30 分鐘重抓）
        if ((now.hour, now.minute) >= (15, 30) and _expected_latest_date(now) == now.date().isoformat()
                and _master.get("qd", "") < now.date().isoformat()):
            return 1800
    except Exception:
        pass
    return _MASTER_TTL


_MASTER_WEB_WAIT = 2.5        # 網頁請求在完全沒有掛牌總表時最多等幾秒


def listing_ready() -> bool:
    """手上有沒有掛牌總表。沒有時搜尋不到只能說「讀取中」，不能說查無此股。"""
    return bool(_master.get("map"))


def listing_master() -> Dict[str, Dict]:
    """掛牌總表。★ 2026-12-27：網頁請求不陪等下載（兩個行情端點各 25 秒、公司基本資料 30 秒×3 次）——
    有上一份就先用、背景更新；完全沒有就最多等 _MASTER_WEB_WAIT 秒，等不到丟 req_budget.Pending。排程照舊同步。"""
    import req_budget as _rb
    if not _rb.in_request():
        return _listing_master_sync()
    if not _master["loaded"]:
        _master_load_saved()
    m = _master["map"]
    if m is not None and not _master_due(m):
        return m
    return _rb.run("listing_master", _listing_master_sync, _MASTER_WEB_WAIT) if not m else _master_kick(_rb, m)


def kick_listing() -> None:
    """網頁搜尋一開始先在背景準備掛牌總表（還沒有或過期時），和全市場清單同時進行；不等。"""
    import req_budget as _rb
    if _rb.in_request() and (_master["map"] is None or _master_due(_master["map"])):
        _rb.kick("listing_master", _listing_master_sync)


def _master_kick(_rb, m):
    _rb.kick("listing_master", _listing_master_sync)
    return m


def _master_due(m) -> bool:
    now = time.time()
    if "qd" not in _master:
        _master["qd"] = _master_max_date(m)
    return not (now - _master["at"] < _master_ttl(m) or now < float(_master.get("retry_at") or 0))


def _master_load_saved():
    _master["loaded"] = True
    try:
        from state_store import store
        saved = store.get_meta("listing_master") or {}
        if isinstance(saved, dict) and isinstance(saved.get("map"), dict) and time.time() - float(saved.get("at") or 0) < 36 * 3600:
            _master.update(map=saved["map"], at=float(saved["at"]))
    except Exception as ex:
        logger.warning(f"掛牌總表載入失敗：{ex}")


def _master_whole(fresh: Dict[str, Dict], ok: set) -> set:
    """1/2：這次的行情檔數不到上一份的九成＝官方檔只回一部分，那個市場照「沒抓到」處理（缺的沿用舊表、10 分鐘後再試）。
    連續 6 次都這樣就接受（官方真的變少）。"""
    def count(m, mk):
        return sum(1 for v in (m or {}).values() if v.get("market") == mk and v.get("master_source") not in (None, "company_profile"))
    good, short = set(ok), _master.setdefault("short", {})
    for mk in ok:
        n, had = count(fresh, mk), count(_master["map"], mk)
        if n < 0.9 * had and short.get(mk, 0) < 6:
            short[mk] = short.get(mk, 0) + 1
            good.discard(mk)
            logger.warning(f"掛牌總表（{'上市' if mk == 'TSE' else '上櫃'}）：官方檔只回 {n} 檔（上一份 {had} 檔），缺的沿用舊表，10 分鐘後再試")
        else:
            short.pop(mk, None)
    return good


def _listing_master_sync() -> Dict[str, Dict]:
    now = time.time()
    if not _master["loaded"]:
        _master_load_saved()
    m = _master["map"]
    if m is not None and "qd" not in _master:
        _master["qd"] = _master_max_date(m)
    # 12/20 系統稽核：失敗後「下次可重試時間」另外記（retry_at）。原本用固定 6 小時倒推 at，但收盤後 TTL 只有 30 分鐘，
    # 倒推後一律判為過期，來源故障時每次查詢都重抓上市、上櫃
    if m is not None and (now - _master["at"] < _master_ttl(m) or now < float(_master.get("retry_at") or 0)):
        return m
    if not _master_lock.acquire(blocking=m is None):
        return m or {}                       # 已有人在更新：先用舊表
    try:
        if _master["map"] is not None and (time.time() - _master["at"] < _master_ttl(_master["map"])
                                           or time.time() < float(_master.get("retry_at") or 0)):
            return _master["map"]
        fresh = _master_fetch()
        ok = _master_whole(fresh, _master.get("ok_markets") or set())
        partial = bool(fresh) and ok != {"TSE", "OTC"}
        if partial and _master["map"]:
            # 只抓到一個市場：另一個市場沿用舊表（不讓那個市場整批變成沒有價格），10 分鐘後再試（2026-12-03）
            for t, v in _master["map"].items():
                if v.get("market") not in ok and (t not in fresh or fresh[t].get("close") is None):
                    fresh[t] = v
        if fresh:
            _master.update(map=fresh, at=time.time() if not partial else time.time() - _MASTER_TTL + 600,
                           qd=_master_max_date(fresh), retry_at=time.time() + 600 if partial else 0)
            try:
                from state_store import store
                store.set_meta("listing_master", {"at": _master["at"], "map": fresh})
            except Exception as ex:
                logger.warning(f"掛牌總表儲存失敗：{ex}")
        elif _master["map"] is None:
            _master.update(map={}, at=time.time() - _MASTER_TTL + 300, retry_at=time.time() + 300)   # 都失敗：5 分鐘後再試
        else:
            _master.update(at=time.time() - _MASTER_TTL + 600, retry_at=time.time() + 600)   # 沿用舊表，10 分鐘後再試
        return _master["map"] or {}
    finally:
        _master_lock.release()


def listed_not_in_today(ticker: str) -> Optional[Dict]:
    """官方掛牌總表裡有、但今天研究清單裡沒有的標的（多半是今天沒成交的冷門 ETF／ETN／股票）。"""
    v = listing_master().get(ticker)
    return dict(v, sector=v.get("sector") or "其他", is_disposal_or_attention=_watch_flag(v.get("code"))) if v else None


def _listing_search(q: str, exclude: set, limit: int = 10) -> List[Dict]:
    hits = []
    for t, v in listing_master().items():
        if t in exclude:
            continue
        r = _match_rank(q, {"code": v["code"], "name": v.get("name") or ""})
        if r is not None:
            hits.append((r, v["code"], t))
    hits.sort()
    return [x for x in (listed_not_in_today(t) for _, _, t in hits[:limit]) if x]


_live_cache = {"ts": 0.0, "snap": None}
_LIVE_MAX_AGE = 600          # 快照超過 10 分鐘就不採用（寧可顯示官方收盤資料，也不顯示過期的「即時」）


def snap_is_final(snap, now_ts) -> bool:
    """收盤後（台北時間 13:33 起）「開始」拍、且與現在同一天的快照＝當日最終資料，收盤後仍可採用，不受 10 分鐘限制。
    2026-12-03（Codex 排行榜審查）：用取樣開始時間（at − secs），跨過 13:33 的批次仍算盤中；排行、即時總覽、過期判斷共用。"""
    try:
        from datetime import datetime, timedelta, timezone
        t = datetime.fromtimestamp((snap["at"] or 0) - (snap.get("secs") or 0), timezone.utc).replace(tzinfo=None) + timedelta(hours=8)
        n = datetime.fromtimestamp(now_ts, timezone.utc).replace(tzinfo=None) + timedelta(hours=8)
        return t.date() == n.date() and t.hour * 60 + t.minute >= 13 * 60 + 33
    except Exception:
        return False


def _get_live_snapshot():
    """最近一次盤中快照（記憶體快取 20 秒）；過期或不是今天的回 None。
    ★ 2026-12-22 OWNER-1222-MIS-OWNER-ONLY：會員與訪客的網頁請求一律回 None（排行、類股、篩選、廣度、同業改用官方日行情，
    照實標資料日期）；排程與掃描照舊。"""
    import time as _t
    try:
        import intraday_access
        if not intraday_access.allowed():
            return None
    except Exception:
        return None
    now = _t.time()
    if now - _live_cache["ts"] > 20:
        try:
            from state_store import store
            _live_cache["snap"] = store.get_meta("intraday_snapshot") or None
        except Exception:
            _live_cache["snap"] = None
        _live_cache["ts"] = now
    snap = _live_cache["snap"]
    if not snap or not snap.get("at"):
        return None
    if now - snap["at"] > _LIVE_MAX_AGE and not snap_is_final(snap, now):
        import realtime
        if now - snap["at"] > realtime.snap_max_age():
            return None
    return snap


def live_status() -> Dict:
    """盤中即時覆蓋是否啟用，供前端標示。"""
    import time as _t
    snap = _get_live_snapshot()
    if not snap:
        return {"active": False}
    return {"active": True, "snapshot_at": snap["at"], "age_secs": round(_t.time() - snap["at"]),
            "final": snap_is_final(snap, _t.time()), "n_ok": snap.get("n_ok"), "completeness": snap.get("completeness"),
            # 2026-12-03：股票今日報價涵蓋率（日期不是今天的回應列不算）；舊快照沒有就是 None
            "coverage": snap.get("coverage"), "n_stock_req": snap.get("n_stock_req"), "n_stock_today": snap.get("n_stock_today"),
            # 備援補的檔數（MIS 限流時，只在盤中畫面顯示；2026-12-08）
            "n_cnyes": len(snap.get("quotes_cnyes") or {}),
            "n_yahoo": len(yahoo_codes(snap)), "n_fugle": len(snap.get("quotes_fugle") or {}),
            "source": "證交所 MIS（官方盤中即時）" + ("＋鉅亨網備援" if snap.get("quotes_cnyes") else "")
                      + ("＋Yahoo 股市備援" if yahoo_codes(snap) else "")
                      + ("＋富果備援" if snap.get("quotes_fugle") else "")}


def yahoo_codes(snap) -> set:
    """快照中由 Yahoo 備援補的代號（新格式 quotes_yahoo＋舊格式 quotes 第 11 欄標 yahoo，去重）。各處計數共用（Codex 12/08 第 5 輪）。"""
    snap = snap or {}
    out = set((snap.get("quotes_yahoo") or {}).keys())
    out.update(c for c, q in (snap.get("quotes") or {}).items() if isinstance(q, (list, tuple)) and len(q) > 10 and q[10] == "yahoo")
    return out


def build_live_universe(force_refresh=False, include_backup=False) -> List[Dict]:
    """全市場清單；盤中若有新鮮的官方即時快照，就把價格／漲跌幅／成交量換成即時值（官方日行情日期早於今天才覆蓋）。
    今天沒成交的股票不沿用昨日漲跌幅（change_pct=None、量=0）。其餘欄位不變。
    include_backup：盤中畫面（排行、類股、篩選、廣度、同業）才傳 True，合併 MIS 限流時備援補的報價，
    該列標 live_source="cnyes"／"yahoo"／"fugle"；其他呼叫端預設只用 MIS 官方報價（2026-12-08）。"""
    uni = build_full_universe(force_refresh)
    try:
        import intraday_access
        _live_ok = intraday_access.allowed()
    except Exception:
        _live_ok = False
    if not _live_ok:
        # ★ 2026-12-22 OWNER-1222-MIS-OWNER-ONLY：會員與訪客不給盤中即時值。底表若是 MIS 備援抓的盤中列
        # （intraday_base／phase_unknown／live），價格與漲跌改留空（不上排行、畫面顯示「—」），不拿來充數
        _ks = ("close", "change", "change_pct", "open", "high", "low", "volume_lots", "trade_value")
        return [dict(r, **{k: None for k in _ks if k in r}, live_hidden=True)
                if (r.get("intraday_base") or r.get("phase_unknown") or r.get("live")) else r for r in uni]
    snap = _get_live_snapshot()
    if not snap:
        return uni
    quotes = snap.get("quotes") or {}
    if any(len(q) > 10 and q[10] == "yahoo" for q in quotes.values()):
        # 防線：舊格式（Yahoo 列混在 quotes、第 11 欄標 yahoo）一律拆出，預設路徑不吃到 Yahoo（Codex 12/08 第 2 輪）
        _old = {c: q[:10] for c, q in quotes.items() if len(q) > 10 and q[10] == "yahoo"}
        quotes = {c: q for c, q in quotes.items() if c not in _old}
        snap = dict(snap, quotes_yahoo={**_old, **(snap.get("quotes_yahoo") or {})})
    _cq = (snap.get("quotes_cnyes") or {}) if include_backup else {}
    _yq = (snap.get("quotes_yahoo") or {}) if include_backup else {}
    _fq = (snap.get("quotes_fugle") or {}) if include_backup else {}
    _bsrc = {**{c: "cnyes" for c in _cq}, **{c: "yahoo" for c in _yq}, **{c: "fugle" for c in _fq}}
    if _bsrc:
        quotes = {**quotes, **_cq, **_yq, **_fq}   # 備援只補 MIS 沒回或不是今天的代號（realtime.snapshot），不蓋 MIS 今日報價
    try:
        import realtime
        today = realtime.now_tpe().strftime("%Y-%m-%d")
    except Exception:
        return uni
    # 收盤後（13:33 起）「開始」拍的快照＝當日收盤資料；跨過門檻的批次仍算盤中（Codex 排行榜審查）
    _snap_start = (snap.get("at") or 0) - (snap.get("secs") or 0)
    _final = snap_is_final(snap, time.time())
    out = []
    for s in uni:
        q = quotes.get(s.get("code"))
        # 底表同日但只是參考價（MIS 備援盤前只有昨收）時，盤中有成交的快照仍要覆蓋（Codex #291 第 9 輪）
        _ref = s.get("no_trade_today") or s.get("price_is_ref")      # 底表價格只是參考價
        # 底表是今天盤中抓的 MIS 備援（intraday_base）時，較新的快照（含收盤後快照）照樣覆蓋
        # 快照比盤中底表還舊：不倒退。收盤快照一定比任何盤中底表新，照樣覆蓋（舊快取的 base_at 是寫入時間，會晚於取樣；Codex 第 6 輪）
        _older = bool((s.get("intraday_base") or s.get("phase_unknown")) and snap.get("at") and not _final and _snap_start < (s.get("base_at") or 0))
        if not q or q[4] != today or _older or ((s.get("quote_date") or "") >= today and quote_phase(s) not in ("intraday", "unknown")
                                                and not (_ref and (q[0] or (q[2] or 0) > 0))):
            out.append(s)
            continue
        price, prev, vol = q[0], q[1], q[2]
        if (not price and vol is None and (s.get("quote_date") or "") >= today and not _ref
                and not s.get("no_trade_date") and s.get("close")):
            # 快照這一筆缺價又缺量（MIS 的 None＝未知），底表已有今天的有效成交價：不能據此判為「今日無成交」，保留底表
            # （Codex 第 7 輪；第 8 輪：底表缺昨收時漲跌幅是 None，改以有效成交價判斷）
            out.append(s)
            continue
        if not price and vol is None:
            # 缺價又缺量＝這一筆沒拿到，不是「今天沒有成交」：整列保留原本的官方資料與日期（12/28 找錯，審查 12）
            out.append(s)
            continue
        # 收盤後的快照裡，活躍股的成交時間還停在 13:30 以前＝MIS 還沒反映收盤撮合：這一列不標收盤（審查 2）
        # 例外：鎖在漲跌停、收盤沒有撮合的，最後成交價就是收盤價（不算進來漲停家數會少）；備援列的時間是更新時間，收盤後都算
        _rt = realtime.hms_sec(q[3])
        _rf = _final and (not price or (_rt is not None and _rt >= realtime._CLOSE_SEC) or realtime.final_bar_time_ok(q[3], True, vol)
                          or (len(q) > 6 and realtime.at_limit({"price": price, "limit_up": q[5], "limit_down": q[6]})))
        # 開高低一起換成今天的；快照沒給就留空，不留昨天的（審查 11）
        _ohl = dict(zip(("open", "high", "low"), (list(q[7:10]) + [None] * 3)[:3]))
        if not price and (vol or 0) > 0:
            # MIS 這一盤缺成交價但當日已有成交量：不能說「尚無成交」，也沒有可用價格（Codex #291 第 14、15 輪）
            # 日期換成今天、量照實，價格與漲跌留空（不沿用舊日漲跌，也不把它算進今天的廣度；第 17 輪）
            s2 = dict(s)
            s2.pop("intraday_base", None)
            s2.pop("phase_unknown", None)
            s2.pop("base_at", None)
            s2.pop("no_trade_today", None)
            s2.pop("no_trade_date", None)
            s2.pop("price_is_ref", None)
            s2.pop("volume_unknown", None)
            s2.pop("trade_value", None)         # 官方成交金額是底表那天的，換成即時快照後不再適用
            s2.update({"close": None, "change": None, "change_pct": None, "volume_lots": vol, **_ohl,
                       "quote_date": today, "live": True, "live_time": q[3], "live_final": _rf})
            if s.get("code") in _bsrc:
                s2["live_source"] = _bsrc[s["code"]]
            out.append(s2)
            continue
        s2 = dict(s)
        s2.pop("intraday_base", None)           # 已換成快照，階段改看 live_final
        s2.pop("phase_unknown", None)
        s2.pop("base_at", None)
        s2.pop("no_trade_date", None)           # 換成今天的快照後，舊日的「無成交」標記不再適用
        s2.pop("price_is_ref", None)
        s2.pop("volume_unknown", None)
        s2.pop("trade_value", None)             # 同上：即時快照沒有成交金額，改回估算並標示
        s2["quote_date"] = today
        s2["live"] = True
        s2["live_time"] = q[3]
        s2["live_final"] = _rf
        s2.update(_ohl)
        if s.get("code") in _bsrc:
            s2["live_source"] = _bsrc[s["code"]]   # 這一列是備援來源（cnyes／yahoo／fugle，畫面標示來源）
        if price:
            s2.pop("no_trade_today", None)      # 有成交價就不是「尚無成交」
        if price and prev:
            s2["close"] = price
            s2["change"] = round(price - prev, 4)
            s2["change_pct"] = round((price / prev - 1) * 100, 2)
            s2["volume_lots"] = vol if vol is not None else None     # 缺量就留空，不寫成 0 張（Codex #291 第 10 輪）
            if len(q) > 6:                      # MIS 給的當日漲跌停價，判斷漲跌停最準
                s2["limit_up_px"], s2["limit_down_px"] = q[5], q[6]
        elif price:                             # 有成交價但缺昨收：成交價與量照實保留，只有漲跌留空（Codex 第 2 輪）
            s2["close"] = price
            s2["change"] = None
            s2["change_pct"] = None
            s2["volume_lots"] = vol if vol is not None else None
        else:                                   # 今日尚無成交：close 只是參考價（昨收），另標示
            # 參考價只用快照的昨收；快照沒給時，只有底表「同一天」已標尚無成交的參考價可沿用，
            # 不拿更早那天的收盤掛上今天的日期（Codex #291 第 10 輪）
            s2["close"] = prev or (s.get("close") if (s.get("no_trade_today") and (s.get("quote_date") or "") >= today) else None)
            s2["change"] = None                 # 沒成交就沒有今天的漲跌，不沿用舊值
            s2["change_pct"] = None
            s2["volume_lots"] = 0
            s2["no_trade_today"] = True
        out.append(s2)
    return out


_bar_idx = {"key": None, "map": {}}
_mis_bars_cache = {"ts": 0.0, "v": None}


def _official_index() -> Dict[str, Dict]:
    raw = _get_raw_universe()
    key = (raw.get("fetched_at"), len(raw.get("stocks") or []))
    if _bar_idx["key"] != key:
        _bar_idx["map"] = {x.get("code"): x for x in (raw.get("stocks") or []) if x.get("code")}
        _bar_idx["key"] = key
    return _bar_idx["map"]


def _mis_final_bars():
    """盤後（13:33 之後）由證交所 MIS 定案的當日 OHLCV（meta day_bars_mis）；60 秒記憶體快取。"""
    import time as _t
    if _t.time() - _mis_bars_cache["ts"] > 60:
        try:
            from state_store import store
            _mis_bars_cache["v"] = store.get_meta("day_bars_mis") or None
        except Exception:
            _mis_bars_cache["v"] = None
        _mis_bars_cache["ts"] = _t.time()
    return _mis_bars_cache["v"]


def _valid_bar(o, h, l, c) -> bool:
    try:
        return bool(o and h and l and c and l <= min(o, c) + 1e-9 and h >= max(o, c) - 1e-9 and h >= l)
    except Exception:
        return False


def get_official_bar(code: str) -> Optional[Dict]:
    """某檔最新一個交易日的官方日 K（開高低收、成交張數）。
    來源優先序：證交所／櫃買 OpenAPI 日行情（收盤後彙整）→ 證交所 MIS 盤後定案（OpenAPI 還沒更新到今天時用）。
    欄位不全或高低價不合理就不回傳（寧可沿用原資料，也不寫入壞資料）。"""
    bar = None
    try:
        st = _official_index().get(code)
        # 12/28（找錯，日 K 審查 1）：底表可能是盤中用 MIS 補的（intraday_base），那不是收盤，不可當官方日 K 寫入
        if st and st.get("quote_date") and not st.get("mis_base") and _is_final_row(st) and quote_phase(st) == "close" and _valid_bar(st.get("open"), st.get("high"), st.get("low"), st.get("close")) \
                and st.get("volume_lots") is not None and not st.get("volume_unknown"):
            bar = {"date": st["quote_date"], "open": st["open"], "high": st["high"], "low": st["low"],
                   "close": st["close"], "volume": int(st["volume_lots"]), "source": "OpenAPI",
                   "change": st.get("change")}         # 官方漲跌（None＝不比價或沒給）；補接到還原日 K 前用來核對參考價
    except Exception as e:
        logger.warning(f"get_official_bar({code}) OpenAPI: {e}")
    try:
        mb = _mis_final_bars()
        b = (mb or {}).get("bars", {}).get(code)
        if b and (not bar or mb["date"] > bar["date"]) and _valid_bar(b[0], b[1], b[2], b[3]):
            bar = {"date": mb["date"], "open": b[0], "high": b[1], "low": b[2], "close": b[3],
                   "volume": int(b[4] or 0), "source": "MIS"}
    except Exception as e:
        logger.warning(f"get_official_bar({code}) MIS: {e}")
    return bar


_ov_persisted = {}     # (市場, 日期) → (檔數, 總張數)


def _persist_official_volumes(universe):
    """把官方日行情的成交量（張）依日期存起來，讓 K 線的成交量用官方數字。內容沒變就不重存。
    2026-12-27：盤中快照的量還沒走完，不可存成當天官方量；同一天後來拿到不同的數字（盤後定價、官方更正）要更新。"""
    try:
        by = {}
        for s in universe:
            d, m = s.get("quote_date"), s.get("market")
            # 備援底表把「量未知」放成 0 並標 volume_unknown：不是官方的 0 張，不可存
            if d and m and s.get("volume_lots") is not None and not s.get("volume_unknown") and _is_final_row(s) and quote_phase(s) == "close":
                by.setdefault((m, d), []).append((s["code"], d, s["volume_lots"]))
        from state_store import store
        for k, rows in by.items():
            sig = (len(rows), sum(r[2] for r in rows))
            if _ov_persisted.get(k) == sig or len(rows) < 300:
                continue
            if store.upsert_official_volumes(rows) is False:
                continue                       # 沒寫成功：不記成已存，下次再寫
            _ov_persisted[k] = sig
            logger.info(f"官方成交量已存檔：{k[0]} {k[1]} {len(rows)} 檔")
    except Exception as e:
        logger.warning(f"_persist_official_volumes: {e}")


_breadth_seen = {"k": None}


def _persist_breadth(universe, fetched_at=None):
    """2026-12-27：把官方收盤的漲跌家數與分布每天存一筆（每市場一列，給畫面和前一交易日、20 日平均比較）。
    同一份底表只算一次；失敗只記 log，不影響清單本身。"""
    try:
        k = (fetched_at, len(universe))
        if _breadth_seen["k"] == k:
            return
        _breadth_seen["k"] = k
        import market_history
        no_limit = _no_limit_codes()
        for mk in ("TSE", "OTC"):
            market_history.save_breadth(mk, breadth_of([s for s in universe if s.get("market") == mk and not s.get("is_etf")],
                                                       no_limit))
    except Exception as e:
        logger.warning(f"_persist_breadth: {type(e).__name__}")


def raw_known_failed() -> bool:
    """整份行情是否已知抓不到（12/28）：只看手上的結果，不下載。還沒試過＝False。"""
    raw = _raw_mem_cache or _RAW_LAST_TRY.get("result")
    return raw is not None and raw.get("fetch_ok") is False


def get_universe_data_meta() -> Dict:
    """給前端標示資料來源／更新時間／產業分類資料本次是否真的抓到，避免使用者
    誤把抓取失敗時的退回值「其他」當成真正的產業分類結果。"""
    import req_budget
    # 12/28：完全沒有清單又斷線時，同一個請求剛剛才試過下載就沿用那次的結果，不再等第二輪（前端 8 秒就放棄）
    recent = _raw_mem_cache is None and req_budget.in_request() and time.time() - _RAW_LAST_TRY.get("done_at", 0) < 10
    last = _RAW_LAST_TRY.get("result") if recent else None
    raw = last if last is not None and last.get("fetch_ok") is False else _get_raw_universe()
    return {
        "fetched_at": raw.get("fetched_at"),
        "fetch_ok": raw.get("fetch_ok", False),
        "sector_data_ok": bool(raw.get("sector_map")),
        "quote_source": "TWSE OpenAPI STOCK_DAY_ALL（上市）／TPEx OpenAPI tpex_mainboard_quotes（上櫃）",
        "sector_source": "TWSE OpenAPI t187ap03_L（上市）＋TPEx OpenAPI mopsfin_t187ap03_O（上櫃）；查無分類者顯示為「其他」）",
        "scan_universe_threshold": {"min_close": 5, "min_volume_lots": THRESH["min_avg_volume"]},
        # ★ 修正：2026-09-29——原本只回傳一個 quote_trading_date（優先取
        # TWSE 日期）代表「全市場」，但 TWSE／TPEX 兩邊官方資料常常不是同一
        # 天更新（見 _get_raw_universe() 修正說明），這裡額外附上
        # tse_quote_date／otc_quote_date／dates_mismatch，讓前端能分別標示
        # 上市/上櫃各自的資料日期，兩邊不同天時明確示警，而不是只顯示一個
        # 容易誤導的單一日期。這份快照實際上是「哪一個交易日」收盤後的成交量
        # /價格資料（不是我們的抓取時間，是 TWSE/TPEX 官方資料本身標示的交易
        # 日）。TWSE 官方 API 本身只在收盤後才會更新當天資料，如果現在還沒收盤
        # 、或官方資料還沒更新完，這裡看到的會是上一個已收盤交易日，這是正常
        # 現象，不是成交量算錯了——把這個日期清楚顯示出來，讓使用者自己判斷
        # 看到的數字是不是「今天」的。
        "quote_trading_date": raw.get("quote_trading_date"),
        "tse_quote_date": raw.get("tse_quote_date"),
        "otc_quote_date": raw.get("otc_quote_date"),
        "dates_mismatch": raw.get("dates_mismatch", False),
        # 某市場日行情抓取失敗、改用前次清單時標記（盤中仍以 MIS 官方即時價覆蓋，不會顯示過期價）
        "tse_stale": raw.get("tse_stale", False),
        "otc_stale": raw.get("otc_stale", False),
        "intraday": live_status(),
    }

def get_scan_batches(batch_size=None) -> List[List[str]]:
    batch_size = batch_size or SYSTEM["scan_batch_size"]
    _refresh_blacklist_if_stale(sync=True)     # 掃描一定用 15 分鐘內的排除名單（不接受背景更新中的舊名單）
    tickers = [s["ticker"] for s in build_universe()]
    return [tickers[i:i+batch_size] for i in range(0, len(tickers), batch_size)]

def get_stock_info(ticker: str) -> Optional[Dict]:
    """查掃描池（受 200張/5元門檻限制）。scanner.py／backtester.py 用這個——
    只需要知道候選股票的 size_cat 等資訊，本來就該侷限在掃描池範圍內。"""
    universe = build_universe()
    for s in universe:
        if s["ticker"] == ticker:
            return s
    return None

def get_stock_info_any(ticker: str, include_inactive: bool = False) -> Optional[Dict]:
    """★ 新增：2026-09-29——查全部上市櫃股票（不受掃描池門檻限制），供個股
    研究頁查詢用。跟 get_stock_info() 的差別只在資料來源：這個查
    build_full_universe()。
    ★ 2026-11-14 記憶體稽核：原本每次查一檔都重建並排序全市場約 2000 筆 dict；改為 60 秒內共用一份
    「代號→資料」索引（全市場資料本身的更新週期遠長於此，不影響正確性）。"""
    global _ANY_IDX
    now = time.time()
    src = build_full_universe
    if _ANY_IDX is None or now - _ANY_IDX[0] > 60 or _ANY_IDX[2] is not src:
        _ANY_IDX = (now, {s["ticker"]: s for s in src()}, src)
    hit = _ANY_IDX[1].get(ticker)
    if hit is None and include_inactive:
        # 只給個股頁／報告顯示用：官方掛牌總表（含今天沒成交的標的；價格附官方日行情日期，無成交則留空）。
        # 其他呼叫端（例如 challenger 參考價）預設拿不到，避免把非今天的價格當今天的用。
        return listed_not_in_today(ticker)
    return hit


_ANY_IDX = None

def get_tw50_components() -> List[str]:
    """臺灣 50 『目前』的成分股。★ 2026-11-12：改由 tw50_history（歷史異動紀錄）推得今日名單；
    原本寫死的清單與真實成分差了 18 檔。歷史回測請用 tw50_history.members_on(日期)，不要用本函式
    回推過去。歷史資料載入失敗時退回下方舊清單。"""
    try:
        import tw50_history as _h
        from datetime import datetime as _dt, timezone as _tz, timedelta as _td
        cur = _h.members_on((_dt.now(_tz.utc) + _td(hours=8)).strftime("%Y-%m-%d"))
        if cur and len(cur) in (49, 50):
            return _h.tickers(cur)
    except Exception:
        pass
    return [
        "2330.TW","2317.TW","2454.TW","2308.TW","2382.TW",
        "2412.TW","2303.TW","3711.TW","2881.TW","2882.TW",
        "2891.TW","2886.TW","2884.TW","2357.TW","2376.TW",
        "2379.TW","3008.TW","2002.TW","1301.TW","1303.TW",
        "2603.TW","2615.TW","2609.TW","6669.TW","3231.TW",
        "2377.TW","2353.TW","4904.TW","2408.TW","3034.TW",
        "2356.TW","2337.TW","1216.TW","1402.TW","2105.TW",
        "2207.TW","2327.TW","2474.TW","3045.TW","3037.TW",
        "4938.TW","5871.TW","6505.TW","8046.TW","9910.TW",
        "2885.TW","2883.TW","5880.TW","2887.TW","2890.TW",
    ]

def _get_fallback_universe() -> List[Dict]:
    """★ 2026-11-29 資料源備援 B11：所有官方來源與前次清單（記憶體、硬碟、資料庫）都拿不到時，
    原本改用寫死的 16 檔核心清單，收盤價一律 100 元、成交量 5000 張、大型股——這是捏造的數值，
    會進入部位計算與停損倍數。改為回空清單（本次不掃描、不產生訊號）並告警，絕不以假數字頂替。"""
    logger.error("股票母體：官方來源與所有前次清單皆無法取得，本次不建立掃描池（不使用捏造的備用清單）")
    try:
        from datetime import datetime as _dt, timezone as _tz, timedelta as _td
        from state_store import store
        day = _dt.now(_tz(_td(hours=8))).strftime("%Y-%m-%d")
        if store.claim_notice(f"alert:universe_empty:{day}", 86400):
            from telegram_bot import send_alert
            send_alert("🛑 股票母體無法取得（證交所／櫃買官方來源與前次清單皆失敗），本次不掃描、不產生訊號；"
                       "來源恢復後自動恢復。", "error")
    except Exception as e:
        logger.warning(f"_get_fallback_universe 告警失敗: {e}")
    return []

def refresh_universe_daily():
    universe = build_universe(force_refresh=True)
    logger.info(f"品種更新完成: {len(universe)} 檔")


# ★ 新增：2026-09-26——使用者要調整 THRESH["min_avg_volume"]（目前 500 張）這個
# 全市場掃描的流動性門檻，但在改之前想先知道「調到多少張，會多納入幾檔」。
# 這裡提供一個唯讀診斷函式：抓一次全市場原始清單（跳過 sector 分類，因為這裡
# 只是要算門檔分布，不需要產業資訊，可以省掉一次 API 呼叫加快回應），只套用
# close>5 這條（跟正式流程一致，避免雞蛋水餃股混進統計），然後回傳在幾個候選
# 門檻值下各自會納入幾檔，讓使用者能在真正修改 config.py 前先看到影響範圍。
def get_volume_threshold_distribution(candidate_thresholds=None) -> Dict:
    candidate_thresholds = candidate_thresholds or [500, 300, 200, 150, 100, 50, 0]
    tse = _fetch_twse_list()
    tpex = _fetch_tpex_list()
    all_stocks = tse + tpex
    priced = [s for s in all_stocks if s["close"] > 5]
    result = {
        "raw_total_tse": len(tse),
        "raw_total_tpex": len(tpex),
        "raw_total_after_price_filter": len(priced),
        "current_threshold": THRESH["min_avg_volume"],
        "by_threshold": {},
    }
    for t in candidate_thresholds:
        n = sum(1 for s in priced if s["volume_lots"] >= t)
        result["by_threshold"][str(t)] = n
    return result

# ── app.py 的 api_universe 路由需對應修改 ──
# 原本：df.groupby("sector").size().to_dict()
# 改成：
def get_sector_count() -> Dict[str, int]:
    counts = {}
    for s in build_universe():
        sec = s.get("sector","其他")
        counts[sec] = counts.get(sec, 0) + 1
    return counts

# ★ 新增：2026-09-29——市場總覽頁要的「漲跌家數」「產業排行」，都從
# build_universe() 既有快取（每日更新一次）算出來，不額外打 API、不用即時
# 對全市場重抓。change_pct 是 None 的股票（見 _parse_change() 說明：欄位
# 解析失敗，或這次 TWSE/TPEX 清單抓取本身失敗）一律不計入漲/跌/平家數，
# 避免用猜的數字冒充真的漲跌方向。
# ★ 修正：2026-09-29——使用者反映查詢/統計不該被限制在掃描池的200張成交量
# 門檻以內。原本這三個函式（漲跌家數、產業排行、股票篩選器）都是用
# build_universe()（掃描池，套門檻）算的，代表「上漲家數/下跌家數」這類市場
# 總覽統計，還有篩選器能查到的股票，其實都只涵蓋成交量>=200張的股票，跟頁面
# 標題「市場總覽」（應該代表全市場）不符，也不夠準確。全部改用不設門檻的
# build_full_universe()，涵蓋全部上市＋上櫃股票。
def _tick(price: float, etf: bool = False) -> Decimal:
    """證交所／櫃買升降單位。股票：<10 0.01、<50 0.05、<100 0.1、<500 0.5、<1000 1、其餘 5；ETF：<50 0.01、其餘 0.05。"""
    if etf:
        return Decimal("0.01") if price < 50 else Decimal("0.05")
    for lim, t in ((10, "0.01"), (50, "0.05"), (100, "0.1"), (500, "0.5"), (1000, "1")):
        if price < lim:
            return Decimal(t)
    return Decimal("5")


def limit_prices(prev: float, etf: bool = False):
    """依前一日收盤（參考價）算漲停／跌停價：±10% 後依該價位的升降單位，漲停無條件捨去、跌停無條件進位。"""
    p = Decimal(str(prev))
    up, dn = p * Decimal("1.1"), p * Decimal("0.9")
    tu, td = _tick(float(up), etf), _tick(float(dn), etf)
    return float((up / tu).to_integral_value(ROUND_FLOOR) * tu), float((dn / td).to_integral_value(ROUND_CEILING) * td)


def limit_state(s: Dict) -> int:
    """+1 收在漲停、-1 收在跌停、0 其他。優先用 MIS 給的漲跌停價；官方日行情則由收盤價－漲跌價差還原參考價自行計算。
    原本用「漲跌幅 ≥ 9.5%」判斷，會把漲 9.6% 但沒鎖漲停的股票也算成漲停。"""
    c = s.get("close")
    if not c:
        return 0
    lu, ld = s.get("limit_up_px"), s.get("limit_down_px")
    if not (lu and ld):
        chg = s.get("change")
        if chg is None:
            return 0
        prev = c - chg
        if prev <= 0:
            return 0
        lu, ld = limit_prices(prev, bool(s.get("is_etf")))
        if c > lu + 1e-6 or c < ld - 1e-6:
            return 0          # 2026-12-27：收盤超過 ±10% 的漲跌停價，只可能是當天沒有漲跌幅限制（新上市等），不算漲跌停
    if c >= lu - 1e-6:
        return 1
    if c <= ld + 1e-6:
        return -1
    return 0


_pre_close_cache = {"t": 0.0, "v": None}


def _today_if_pre_close() -> Optional[str]:
    """台北時間今天 13:33 前回今天日期（此時任何標今天的非快照列都不可能是收盤行情），否則 None。5 秒快取。"""
    now = time.time()
    if now - _pre_close_cache["t"] > 5:
        try:
            import realtime
            n = realtime.now_tpe()
            _pre_close_cache["v"] = n.strftime("%Y-%m-%d") if (n.hour * 60 + n.minute) < 13 * 60 + 33 else None
        except Exception:
            _pre_close_cache["v"] = None
        _pre_close_cache["t"] = now
    return _pre_close_cache["v"]


def quote_phase(s) -> str:
    """行情階段：盤中即時快照（尚未收盤）為 "intraday"；收盤後的快照或官方日行情為 "close"。
    同一天的盤中快照與收盤行情不可混排或合併計算（Codex #285 第 3 輪）。
    13:33 前標今天日期的非快照列（例如部署前留下、沒有 intraday_base 標記的 MIS 備援底表）也一律算盤中。"""
    if s.get("intraday_base") or (s.get("live") and not s.get("live_final")):
        return "intraday"
    if s.get("phase_unknown") and not s.get("live"):
        return "unknown"          # 舊快取 13:33～14:00 寫入，分不出盤中或收盤：自成一組，不與任一邊合併
    if not s.get("live") and s.get("quote_date") and s.get("quote_date") == _today_if_pre_close():
        return "intraday"
    return "close"


def dominant_quote_key(rows):
    """一群股票裡最多檔所在的（行情日期, 行情階段）；同數時取較新的日期、收盤優先。"""
    cnt: Dict = {}
    for s in rows:
        d = s.get("quote_date")
        if d:
            k = (d, quote_phase(s))
            cnt[k] = cnt.get(k, 0) + 1
    if not cnt:
        return None
    return max(cnt, key=lambda k: (cnt[k], k[0], k[1] == "close"))


def dominant_quote_date(rows) -> Optional[str]:
    """一群股票裡「最多檔」所在的行情日期（同數時取較新的）。用來避免把兩個交易日的資料混在一起算。"""
    cnt: Dict[str, int] = {}
    for s in rows:
        d = s.get("quote_date")
        if d:
            cnt[d] = cnt.get(d, 0) + 1
    if not cnt:
        return None
    return max(cnt, key=lambda d: (cnt[d], d))


# 2026-12-27 全站改版：漲跌幅分布 9 段。母體與漲跌家數完全相同（同一批列、同一個 change_pct），九段相加＝有漲跌幅的檔數；
# 前四段相加＝下跌家數、後四段相加＝上漲家數。漲停、跌停先挑出來，不再算進百分比那幾段。
DIST_BINS = [
    {"k": "limit_down", "label": "跌停"},
    {"k": "dn5", "label": "跌 5% 以上", "note": "≤ −5%，不含跌停"},
    {"k": "dn2_5", "label": "跌 2～5%", "note": "> −5% 且 ≤ −2%"},
    {"k": "dn0_2", "label": "跌 0～2%", "note": "> −2% 且 < 0%"},
    {"k": "flat", "label": "平盤", "note": "0%"},
    {"k": "up0_2", "label": "漲 0～2%", "note": "> 0% 且 < 2%"},
    {"k": "up2_5", "label": "漲 2～5%", "note": "≥ 2% 且 < 5%"},
    {"k": "up5", "label": "漲 5% 以上", "note": "≥ 5%，不含漲停"},
    {"k": "limit_up", "label": "漲停"},
]


BREADTH_SCOPE_NOTE = "不含 ETF、權證；含特別股、存託憑證、ETN 與不動產信託受益證券，家數會比證交所公布的「股票」略多"


def _change_dist(up, down, flat, n_lu, n_ld, ls) -> List[int]:
    u = [s["change_pct"] for s in up if ls(s) != 1]
    d = [-s["change_pct"] for s in down if ls(s) != -1]
    seg = lambda v: [sum(1 for x in v if x < 2), sum(1 for x in v if 2 <= x < 5), sum(1 for x in v if x >= 5)]
    return [n_ld, *reversed(seg(d)), len(flat), *seg(u), n_lu]


def _no_limit_codes() -> set:
    """當天沒有漲跌幅限制的代號（新上市前五日等）。只讀記憶體快取，沒有就讀資料庫最後一份名單，不觸發抓取。"""
    try:
        import market_extras
        v = market_extras._cache.get("v") or market_extras._load_last_good() or {}
        return set(v.get("no_limit") or [])
    except Exception:
        return set()


def breadth_of(group, no_limit=()) -> Dict:
    """單一市場的漲跌家數與漲跌幅分布（純計算）。no_limit：當天沒有漲跌幅限制的代號，不算漲跌停。"""
    def _ls(s):
        return 0 if s.get("code") in no_limit else limit_state(s)

    # 2026-12-02（第三方審查／Codex 根因 2）：同一市場也可能混到不同交易日（部分即時快照覆蓋），
    # 只算「多數股票所在的那個交易日」，其他日期的列不混進來（另外回報筆數）
    # 2026-12-03：同一天也只算多數股票所在的行情階段（盤中快照／收盤），不混算（Codex 排行榜審查）
    key = dominant_quote_key(group)
    dd, ph = (key or (None, None))
    other = [s for s in group if dd and s.get("quote_date") and (s.get("quote_date"), quote_phase(s)) != key]
    unknown = [s for s in group if dd and not s.get("quote_date")]          # 日期不明的列不算進已知日期（Codex 最終審查）
    group = [s for s in group if not dd or (s.get("quote_date"), quote_phase(s)) == key]
    cov = [s for s in group if s.get("change_pct") is not None]
    u = [s for s in cov if s["change_pct"] > 0]
    d = [s for s in cov if s["change_pct"] < 0]
    f = [s for s in cov if s["change_pct"] == 0]
    lu = [s for s in u if _ls(s) == 1]
    ld = [s for s in d if _ls(s) == -1]
    dates = sorted({s["quote_date"] for s in group if s.get("quote_date")})
    return {
        "total": len(group), "covered": len(cov),
        "advancers": len(u), "decliners": len(d), "unchanged": len(f),
        "limit_up": len(lu), "limit_down": len(ld), "dist": _change_dist(u, d, f, len(lu), len(ld), _ls),
        "quote_date": dd or (dates[-1] if dates else None), "phase": ph, "excluded_other_date": len(other),
        "excluded_unknown_date": len(unknown),
        # 算進家數的列中，價格來自備援（MIS 報價不足時由鉅亨／Yahoo／富果補）的檔數，畫面照實標示（Claude 審查 12/08）
        "n_backup": sum(1 for s in cov if s.get("live_source")),
    }


def get_market_breadth() -> Dict:
    """漲跌家數與漲跌幅分布。母體＝上市櫃清單扣掉代號 00 開頭的 ETF；清單不含權證，但含特別股、存託憑證、ETN、不動產信託受益證券，
    所以比證交所公布的「股票」家數略多（12/24 實測上市：本站漲 667／跌 327／漲停 20，證交所股票欄 651／321／18；
    只取四碼且非 91 開頭的代號時，漲、跌、漲停、跌停四項與證交所完全一致）。"""
    universe = [s for s in build_live_universe(include_backup=True) if not s.get("is_etf")]
    no_limit = _no_limit_codes()   # 新上市前五日無漲跌幅限制：不能用 ±10% 判斷漲跌停

    # ★ 修正：2026-09-29——使用者回報「市場總覽的上漲加速及下跌加速全部加
    # 起來的數字其實都有錯」。根因（詳見 _get_raw_universe() 修正說明）：
    # 上面 advancers/decliners 是把上市(TSE)＋上櫃(OTC)兩個交易所的股票直接
    # 混在一起算，但這兩邊的官方資料目前常常不是同一個交易日（TWSE 尚未補
    # 上假期後最新收盤、TPEX 已經是今天的資料），等於把「兩個不同交易日」
    # 的漲跌家數加在一起，總數本身失去意義。這裡分開統計 TSE／OTC 各自的
    # 漲跌家數與各自的資料日期，讓前端可以分別顯示正確、同一天的統計數字，
    # 並在兩邊日期不一致時明確示警——不拿掉原本的合計欄位（避免破壞既有
    # 前端相容性），但合計不再是唯一可信的數字。
    tse_group = [s for s in universe if s.get("market") == "TSE"]
    otc_group = [s for s in universe if s.get("market") == "OTC"]
    tse_breadth = breadth_of(tse_group, no_limit)
    otc_breadth = breadth_of(otc_group, no_limit)
    dates_mismatch = bool(tse_breadth["quote_date"] and otc_breadth["quote_date"]
                           and (tse_breadth["quote_date"] != otc_breadth["quote_date"]
                                or tse_breadth["phase"] != otc_breadth["phase"]))      # 同日但一邊盤中一邊收盤也不合計
    # 一邊日期已知、另一邊有資料但日期不明：無法確認同日 → 也不合計（兩邊都沒有日期欄位的舊資料維持原行為）
    _kn = [bool(x["quote_date"]) for x in (tse_breadth, otc_breadth) if x["total"]]
    if not dates_mismatch and any(_kn) and not all(_kn):
        dates_mismatch = True

    if dates_mismatch:
        # 上市、上櫃不是同一個交易日：不提供合計（原本直接相加，出現 878／931 這種跨日數字再拿去算廣度分數）
        return {"total": None, "covered": None, "advancers": None, "decliners": None, "unchanged": None,
                "limit_up": None, "limit_down": None, "dist": None, "dist_bins": DIST_BINS,
                "coverage_ok": False, "scope": "股票（不含 ETF）", "scope_note": BREADTH_SCOPE_NOTE,
                "tse": tse_breadth, "otc": otc_breadth, "dates_mismatch": True,
                "note": f"上市（{tse_breadth['quote_date'] or '日期不明'}{'盤中' if tse_breadth['phase'] == 'intraday' else ''}）與上櫃（{otc_breadth['quote_date'] or '日期不明'}{'盤中' if otc_breadth['phase'] == 'intraday' else ''}）無法確認是同一個交易日、同一個行情階段，不合計"}
    t, o = tse_breadth, otc_breadth
    return {
        "total": t["total"] + o["total"], "covered": t["covered"] + o["covered"],
        "advancers": t["advancers"] + o["advancers"], "decliners": t["decliners"] + o["decliners"],
        "unchanged": t["unchanged"] + o["unchanged"],
        "limit_up": t["limit_up"] + o["limit_up"], "limit_down": t["limit_down"] + o["limit_down"],
        "dist": [x + y for x, y in zip(t["dist"], o["dist"])], "dist_bins": DIST_BINS,
        "coverage_ok": (t["covered"] + o["covered"]) > 0, "scope": "股票（不含 ETF）", "scope_note": BREADTH_SCOPE_NOTE,
        "tse": tse_breadth, "otc": otc_breadth, "date": t["quote_date"] or o["quote_date"],
        "phase": t["phase"] or o["phase"], "dates_mismatch": False, "n_backup": t["n_backup"] + o["n_backup"],
    }

def get_sector_performance() -> List[Dict]:
    """產業平均漲跌（舊版頁面用）。每個市場只取多數股票所在的（日期, 行情階段）；
    兩市場不同時不跨市場合算，回空（Codex 排行榜審查）。"""
    uni0 = build_live_universe(include_backup=True)
    uni0 = [s for s in uni0 if s.get("change_pct") is not None]      # 有效漲跌列決定市場是否有資料與主要分組
    keys = {mk: dominant_quote_key([s for s in uni0 if s.get("market") == mk]) for mk in ("TSE", "OTC")}
    present = [mk for mk in keys if any(s.get("market") == mk for s in uni0)]
    if len(present) > 1 and (any(keys[mk] is None for mk in present) or len({keys[mk] for mk in present}) > 1):
        return []
    # 只有一個市場有資料時照常計算；日期不明的列不和已知日期混算
    universe = [s for s in uni0 if s.get("market") in present and (not keys.get(s.get("market"))
                or (s.get("quote_date"), quote_phase(s)) == keys[s.get("market")])]
    by_sector: Dict[str, List[float]] = {}
    for s in universe:
        cp = s.get("change_pct")
        if cp is None: continue
        sec = s.get("sector") or "未分類"
        by_sector.setdefault(sec, []).append(cp)
    out = []
    for sec, chgs in by_sector.items():
        out.append({
            "sector": sec, "n": len(chgs),
            "avg_change_pct": round(sum(chgs)/len(chgs), 2),
            "up": sum(1 for c in chgs if c > 0), "down": sum(1 for c in chgs if c < 0),
        })
    out.sort(key=lambda x: x["avg_change_pct"], reverse=True)
    return out

def screen_universe(filters: Dict) -> List[Dict]:
    """市場總覽頁的股票篩選器。只用既有欄位篩（代號/名稱/產業/市值分類/價格/
    漲跌幅/成交量），不做 RSI/MACD/均線這類需要對全市場即時算技術指標的篩選
    ——現有掃描架構只對「候選訊號」的幾十檔股票算技術指標（見 scanner.py），
    對全市場 1000+ 檔即時算的成本太高，這裡先不做，避免每次篩選都變成一次
    重量級全市場計算。
    ★ 修正：2026-09-29——改用不設門檻的 build_full_universe()，查詢範圍涵蓋
    全部上市＋上櫃股票，不再受 build_universe() 的200張成交量門檻限制。"""
    universe = build_live_universe(include_backup=True)
    q = _norm_q(filters.get("q") or "")
    sector = filters.get("sector") or ""
    size_cat = filters.get("size_cat") or ""
    min_price = filters.get("min_price"); max_price = filters.get("max_price")
    min_chg = filters.get("min_chg_pct"); max_chg = filters.get("max_chg_pct")
    min_vol = filters.get("min_volume_lots")
    out = []
    for s in universe:
        if q and _match_rank(q, s) is None: continue
        if sector and s.get("sector") != sector: continue
        if size_cat and s.get("size_cat") != size_cat: continue
        px, vl = s.get("close"), s.get("volume_lots")       # 缺值的列不符合數值條件，略過（不當 0、也不讓比較出錯）
        if min_price is not None and (px is None or px < min_price): continue
        if max_price is not None and (px is None or px > max_price): continue
        cp = s.get("change_pct")
        if min_chg is not None and (cp is None or cp < min_chg): continue
        if max_chg is not None and (cp is None or cp > max_chg): continue
        if min_vol is not None and (vl is None or vl < min_vol): continue
        out.append(s)
    if q:
        out.sort(key=lambda s: (_match_rank(q, s), -(s.get("volume_lots") or 0)))
        # 只有單純搜尋（沒有價格／漲跌／成交量等條件）時，補上今天沒成交、但仍掛牌的標的（排在後面）
        if not any(v is not None for v in (min_price, max_price, min_chg, max_chg, min_vol)) and not sector and not size_cat:
            try:
                out += _listing_search(q, {s.get("ticker") for s in universe})
            except Exception as e:
                logger.warning(f"_listing_search: {e}")
    return out


_FW = str.maketrans("０１２３４５６７８９ＡＢＣＤＥＦＧＨＩＪＫＬＭＮＯＰＱＲＳＴＵＶＷＸＹＺａｂｃｄｅｆｇｈｉｊｋｌｍｎｏｐｑｒｓｔｕｖｗｘｙｚ－",
                    "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz-")


def _norm_q(x: str) -> str:
    """★ 2026-12-02（使用者回報「搜尋安泰銀第一次報錯、要打中文名才找得到」）：搜尋字串正規化——
    全形→半形、去空白與「.TW／.TWO」、臺→台、轉小寫。"""
    x = str(x or "").translate(_FW).replace("臺", "台").replace(" ", "").replace("\u3000", "").strip().lower()
    for suf in (".two", ".tw"):
        if x.endswith(suf):
            x = x[: -len(suf)]
    return x


def _match_rank(q: str, s: Dict):
    """比對名次（越小越前面），不符合回 None：
    0 代號完全相同／1 名稱完全相同／2 代號開頭／3 名稱開頭／4 名稱包含／
    5 輸入比名稱長但以名稱開頭（例：「安泰銀行」→ 安泰銀、「台積電公司」→ 台積電；至少 2 字）。"""
    code = str(s.get("code") or "").lower()
    name = str(s.get("name") or "").replace("臺", "台").replace(" ", "").lower()
    if not q:
        return 0
    if q == code:
        return 0
    if q == name:
        return 1
    if code.startswith(q):
        return 2
    if name.startswith(q):
        return 3
    if q in name:
        return 4
    if len(name) >= 2 and q.startswith(name):
        return 5
    return None
