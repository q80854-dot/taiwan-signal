"""資料來源連線檢測：每一個外部來源（依主機分類）現在「連不連得上、多快、最近成功率」。

和 freshness.py 的分工：
- freshness.py 看的是「資料日期夠不夠新」（抓到的是哪一天）。
- source_health.py 看的是「連線本身健不健康」（最近幾次請求成功/失敗、延遲、最後成功時間）。

做法：在程式啟動時用 install() 把 requests.get/post 包一層計時與記錄，
所有 `requests.get(...)` 的呼叫都會自動被記錄，不需要改任何既有呼叫點。
只存在記憶體（每個主機保留最近 N 次），是即時營運面板，不寫資料庫。
"""
import logging
import re
import threading
import time
from collections import deque
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

_LOCK = threading.Lock()
_RING = 40                       # 每個主機保留最近幾次請求
_hosts = {}                      # host -> state dict
_installed = False

# 主機 → 好讀名稱（面板顯示用；未列出的直接用主機名）
_FRIENDLY = {
    "openapi.twse.com.tw": "證交所 OpenAPI",
    "www.twse.com.tw": "證交所 TWSE",
    "wwwc.twse.com.tw": "證交所 TWSE 備用主機",
    "mis.twse.com.tw": "證交所 MIS 即時報價",
    "mops.twse.com.tw": "公開資訊觀測站 MOPS",
    "mopsov.twse.com.tw": "公開資訊觀測站 MOPS",
    "www.tpex.org.tw": "櫃買中心 TPEX",
    "openapi.tpex.org.tw": "櫃買中心 OpenAPI",
    "www.taifex.com.tw": "期交所 TAIFEX",
    "openapi.taifex.com.tw": "期交所 OpenAPI",
    "openapi.tdcc.com.tw": "集保結算所 OpenAPI（備援）",
    "query1.finance.yahoo.com": "Yahoo Finance",
    "query2.finance.yahoo.com": "Yahoo Finance",
    "api.coingecko.com": "CoinGecko（BTC／黃金）",
    "api.fugle.tw": "富果 Fugle",
    "api.finmindtrade.com": "FinMind 財報",
    "www.fubon.com": "富邦 公開報價",
    "home.treasury.gov": "美國財政部（殖利率）",
    "markets.newyorkfed.org": "紐約聯邦準備銀行",
    "api.bls.gov": "美國勞工統計局 BLS",
    "api.stlouisfed.org": "聯準銀行 FRED 資料庫",
    "www.census.gov": "美國普查局",
    "www.federalreserve.gov": "美國聯準會",
    "cpx.cbc.gov.tw": "中央銀行 開放資料",
    "www.cbc.gov.tw": "中央銀行",
    "ws.dgbas.gov.tw": "行政院主計總處",
    "nstatdb.dgbas.gov.tw": "主計總處總體統計資料庫",
    "ws.ndc.gov.tw": "國家發展委員會",
    "generativelanguage.googleapis.com": "Google Gemini（AI 報告，可選）",
    "api.groq.com": "Groq（AI 報告，可選）",
    "api.anthropic.com": "Anthropic（AI 報告，可選）",
}

# ★ 2026-11-05：非關鍵（可選）外部來源。這些只用於「AI 文字版報告」的加值敘述，
# reports.py 連不上時會自動退回規則式報告（見 llm.complete() 回 None 的降級路徑），
# 訊號、風控、資料新鮮度完全不依賴它們。因此它們連線異常時，健檢只標「留意(warn)」、
# 不升級為「異常(fail)」去發紅色 Telegram 告警——避免可選功能的連線問題變成噪音。
# 關鍵資料來源（證交所／MOPS／TPEX／法人籌碼等）連線異常仍照舊標 fail。
_OPTIONAL_HOSTS = {
    "generativelanguage.googleapis.com",
    "api.groq.com",
    "api.anthropic.com",
}


# ★ 2026-12-03：只在盤中才會用到的來源（證交所 MIS 即時報價）。收盤後證交所常直接拒絕連線（限流），
# 但收盤後的訊號、風控、掃描都不依賴它（當日定案日 K 於 13:40／14:10 另存），因此非交易時段連不上
# 只標「留意」，不發紅色「異常」；交易時段（週一至週五 08:45～14:15）連不上照舊標 fail。
_SESSION_ONLY_HOSTS = {"mis.twse.com.tw"}


def _closed_day(now=None) -> bool:
    """今天是不是休市日（週末、官方休市日、已判定的颱風休市）。判斷不了時當成開市（照舊提醒）。"""
    try:
        import freshness
        return not freshness.is_trading_day(now or freshness.now_tpe())
    except Exception:
        return False


def _in_trading_window(now=None) -> bool:
    from datetime import datetime, timezone, timedelta
    t = now or datetime.now(timezone(timedelta(hours=8)))
    if t.weekday() >= 5:
        return False
    hm = t.hour * 60 + t.minute
    return 8 * 60 + 45 <= hm <= 14 * 60 + 15


# ★ 2026-12-01：付費方案才有、免費方案固定回 402 的來源（已有免費備援，屬預期狀態）。
# 面板照常顯示「額度達上限」，但不列入健檢留意、不發 Telegram。
_PLAN_LIMITED_HOSTS = {"financialmodelingprep.com"}   # 財經日曆，改用 FRED（見 econ_calendar）

# ★ 2026-12-01：備用主機（主站失敗才使用，見 twse_http）。它自己連不上時只標留意；
# 主站同時故障時，主站本身已會列為異常。
_BACKUP_HOSTS = {"wwwc.twse.com.tw"}

# ★ 2026-12-25：只當備援、且主來源另有一台主機的來源（備援主機 → 主來源主機）。期交所網站（www.taifex.com.tw）
# 12/25 起用 Cloudflare 驗證擋自動程式（HTTP 403），系統不繞過、改走官方 OpenAPI。主來源連線正常時，
# 備援網站連不上只在面板照實顯示「中斷」，健檢不發紅色異常、也不列留意（站主 12/25 收到 fail 1 告警）。
# 主來源本身也中斷時照舊列為異常；資料真的沒更新另有「資料新鮮度」逾時告警把關。
# 12/29：FRED 也比照——美國數據在 FRED 沒回應時改向普查局、聯準會原始檔取得；普查局剛成功過，代表已經換過去了。
# 發布日期另由 source_watch 的 econ_us 看守，這裡不重複通知同一件事。
_SECONDARY_OF = {"www.taifex.com.tw": "openapi.taifex.com.tw", "openapi.tdcc.com.tw": "opendata.tdcc.com.tw",
                 "api.stlouisfed.org": "www.census.gov"}


def _secondary_covered(rows) -> set:
    """主來源近期連線正常（ok／warn）的備援主機集合。主來源沒有紀錄（unknown）或中斷時不算有人頂著。"""
    st = {r.get("host"): r.get("state") for r in rows}
    return {h for h, p in _SECONDARY_OF.items() if st.get(p) in ("ok", "warn")}


# ★ 2026-12-02 使用者要求「監測的詳細程度可以即時通報讓我們可以做即時修正」：每個關鍵來源異常時，
# 通知裡一併說明「影響什麼、系統已自動做了什麼、需不需要人處理」。只寫已實作的備援，不誇大。
_PLAYBOOK = {
    "mis.twse.com.tw": ("盤中即時報價、持倉到價檢查、盤中快照與市場廣度",
                        "已暫停 MIS（5→10→20→30 分鐘漸進），現價改用富果備援；兩者都無則不判斷、不以舊價替代",
                        "通常不用：多為證交所限流，數分鐘至半小時恢復；超過 1 小時未恢復，請到抓取監控查看原因"),
    "www.twse.com.tw": ("三大法人、外資金額、融資、處置／注意名單、外資持股、加權指數、日行情報表",
                        "已自動改用證交所備用主機 wwwc（同一份報表），兩台都失敗才走 OpenAPI／FinMind／上一份",
                        "通常不用；若「備用主機」也同時異常，請到抓取監控查看原因"),
    "openapi.twse.com.tw": ("上市日行情、重大訊息（上市）、處置／注意名單備援",
                            "日行情改用證交所報表（含 CSV）與 MIS 補價；重大訊息下一輪重試",
                            "通常不用；超過 1 小時未恢復，請到抓取監控查看原因"),
    "api.stlouisfed.org": ("財經日曆的美國發布日期與數值",
                           "數值先向原始發布機關取得，不受影響（失業金要設定勞工部金鑰，否則沿用上次）；發布日期用官方年度日程與上次取得的排程",
                           "通常不用"),
    "www.tpex.org.tw": ("上櫃日行情、上櫃重大訊息、上櫃處置／注意名單、上櫃融資融券",
                        "沿用前一份上櫃清單（標示過期）、下一輪重試；融資融券用已取得的同一期資料；不把舊資料當今天",
                        "通常不用；收盤後仍未恢復會影響當晚上櫃訊號，需要處理"),
    "api.fugle.tw": ("盤中報價備援（MIS 失效時才用到）、加權指數第一來源",
                     "加權指數改用證交所指數報表與 yfinance；MIS 正常時不受影響",
                     "MIS 也同時異常時，盤中持倉檢查會暫停，需要處理"),
    "query1.finance.yahoo.com": ("日 K 歷史資料、VIX 第一來源",
                                 "VIX 改用 CBOE 官方；日 K 沿用資料庫快取並以官方收盤核對",
                                 "通常不用；掃描前仍未恢復會影響訊號產生，需要處理"),
    "query2.finance.yahoo.com": ("日 K 歷史資料", "沿用資料庫快取並以官方收盤核對", "通常不用"),
    "api.finmindtrade.com": ("外資金額與融資的備援、期貨籌碼、個股財報頁", "改用快取；外資與融資以證交所為主",
                             "通常不用"),
    "www.taifex.com.tw": ("期交所期貨與選擇權籌碼（開放資料檔、網站 CSV 備援）",
                          "主來源是期交所 OpenAPI；網站自 2026-12-25 起以 Cloudflare 驗證擋程式，被擋時停 30 分鐘起、逐次加長，改用 OpenAPI／FinMind",
                          "通常不用；收盤後當天的期貨籌碼可能要等 OpenAPI 隔天早上更新（畫面標資料日期）"),
}


def playbook(host):
    """回傳（影響、系統已做的處置、需不需要人處理）或 None。"""
    return _PLAYBOOK.get(host)


def _ago(sec):
    if sec is None:
        return "本次啟動後從未成功"
    sec = int(sec)
    return f"{sec // 60} 分鐘前" if sec >= 60 else f"{sec} 秒前"


_SECRET_Q = re.compile(r"((?:api_?key|access_?token|token|key)=)[^&\s'\"]+", re.IGNORECASE)
_BOT_TOK = re.compile(r"/bot\d+:[A-Za-z0-9_-]+")
_URL_IN_ERR = re.compile(r"(url: )\S+|(https?://[^/\s'\"]+)[^\s'\"]*")


def scrub_error(err) -> str:
    """2026-12-06 系統檢查：requests 的連線錯誤字串帶完整網址——FRED／FMP 金鑰在查詢字串、
    Telegram 金鑰在路徑、MIS／富果網址含股票代號。記錄前把網址路徑與查詢字串去掉，只留主機。"""
    s = str(err or "")
    s = _BOT_TOK.sub("/bot<略>", _SECRET_Q.sub(r"\1<略>", s))
    s = _URL_IN_ERR.sub(lambda m: (m.group(1) + "<略>") if m.group(1) else m.group(2), s)
    return re.sub(r"\?[^\s'\"]+", "?<略>", s)                  # 其餘殘留的查詢字串（例如不帶 https:// 的網址）


def brief_error(err) -> str:
    """通知用的簡短錯誤原因（2026-12-03）：原始例外字串含主機與連線細節，會被站上的內部細節外洩攔截擋下，
    也不好讀；通知只寫原因類別，原始字串留在站主診斷頁。"""
    e = str(err or "")
    if not e:
        return "—"
    low = e.lower()
    if "額度" in e or "頻率達上限" in e:       # record() 記下的限流訊息：保留「已改用快取降級、非連線中斷」
        return "額度／頻率達上限（已改用快取降級，非連線中斷）"
    if "read timed out" in low:
        return "讀取逾時（對方回應太慢，常見於限流）"
    if "connecttimeout" in low or "connect timeout" in low or ("connection to" in low and "timed out" in low) or "operation timed out" in low:
        return "連線逾時"
    if "reset by peer" in low or "connection aborted" in low or "remotedisconnected" in low:
        return "連線被對方中斷（常見於限流）"
    if "expecting value" in low or "jsondecode" in low:
        return "回應不是正常資料格式（可能被限流擋下）"
    import re as _re
    # 只認明確的 HTTP 狀態格式（「HTTP 503」「status 503」「503 Server Error」「狀態碼 503」）；
    # 不可把連線埠（port=443）或主機字串裡的數字當成狀態碼（Codex 審查）
    # 狀態碼必須是獨立的三位整數（後面不可再接數字或小數，例如 503.5 不算）；分隔為 1～8 個空白（含換行）、冒號或等號
    m = (_re.search(r"(?:\bHTTP(?:/\d(?:\.\d)?)?|\bstatus(?:[ _]code)?|狀態碼)[\s:=：]{1,8}([45]\d\d)(?!\d|\.\d)", e, _re.I)
         or _re.search(r"(?<![\d.])\b([45]\d\d) (?:Client|Server) Error\b", e))
    if m:
        return f"對方回應錯誤（HTTP {m.group(1)}）"
    if any(k in low for k in ("name or service not known", "nodename", "getaddrinfo", "could not resolve", "nameresolution", "failed to resolve")):
        return "網域解析失敗"
    if "ssl" in low or "certificate" in low:
        return "加密連線錯誤"
    return "連線錯誤"


def _detail_lines(rows):
    out = []
    for r in rows:
        _sa = r.get("last_success_ago")
        # 已判定中斷（down）或額度受限時不寫「間歇失敗」：最近仍有成功，但最近幾次都失敗
        _inter = "間歇失敗；" if (_sa is not None and _sa < 300 and r.get("state") not in ("down", "limited")) else ""
        line = f"【{r['name']}】{_inter}最後成功 {_ago(_sa)}；最近錯誤：{brief_error(r.get('last_err'))}"
        pb = playbook(r["host"])
        if pb:
            line += f"\n　影響：{pb[0]}\n　系統已處置：{pb[1]}\n　需要你處理嗎：{pb[2]}"
        out.append(line)
    return out


def friendly(host):
    return _FRIENDLY.get(host, host)


def _host_of(url):
    try:
        return (urlparse(str(url)).hostname or "?").lower()
    except Exception:
        return "?"


def _speed(fn, *a, **k):
    """每份資料的耗時紀錄（crawler/speed.py，12/26）；紀錄失敗不影響抓取。"""
    try:
        from crawler import speed
        getattr(speed, fn)(*a, **k)
    except Exception:
        pass


_tls = threading.local()          # install() 的包裝把（回應, 是不是逐檔查詢）交給 record；直接呼叫 record 的來源沒有


def _tally(fn, *a, **k):
    """沒有自己寫抓取紀錄的來源在這裡補一筆（crawler.tally）；任何錯誤都不影響抓取。"""
    try:
        from crawler import tally
        getattr(tally, fn)(*a, **k)
    except Exception:
        pass


def refused_since(t0: float) -> bool:
    """這條執行緒從 t0 之後有沒有被來源拒絕過（HTTP 403／429）。有些抓取函式把錯誤吞在裡面，公布巡查靠這裡判斷要不要放慢。"""
    return getattr(_tls, "refused", 0.0) >= t0


def record(url, ok, ms, code=None, err=None, hint=None):
    """記一次請求結果。ms 為毫秒。ok=True 代表連得上且 HTTP < 400。

    特例：HTTP 402／429＝免費額度／頻率達上限（例如 FinMind）。這代表「連線是通的、
    只是這個時段額度用完」，程式本身會熔斷＋改用快取優雅降級，不該被當成「連線中斷」。
    這裡把它記成獨立的『額度達上限』（連線視為可達，不列入連線失敗），健檢顯示成留意、
    而不是把整個健檢變成異常(紅)；真正的連線失敗（逾時、5xx、DNS）仍照舊標為中斷。"""
    host = _host_of(url)
    if host in ("?", "127.0.0.1", "localhost"):
        return
    _speed("note", url, ok, ms, err, hint)            # hint：FinMind 資料集名稱、Yahoo 代號
    _tally("seen", url, ok, ms, code, err, hint, *getattr(_tls, "extra", (None, False)))
    limited = code in (402, 429)
    now = time.time()
    if code in (403, 429):
        _tls.refused = now
    with _LOCK:
        h = _hosts.get(host)
        if h is None:
            h = _hosts[host] = {"ring": deque(maxlen=_RING), "lat": deque(maxlen=_RING),
                                "lim": deque(maxlen=_RING), "inc_ts": deque(maxlen=_RING), "last_fail_at": None, "last_ok": None, "last_at": None,
                                "last_ms": None, "last_code": None, "last_err": None}
        # 連線健康度：成功或『額度達上限』都算「連得上」（ring=1）；只有真正連不上才記 0。
        h["ring"].append(1 if (ok or limited) else 0)
        h["lim"].append(1 if limited else 0)
        if ms is not None:
            h["lat"].append(float(ms))
        h["last_at"] = now
        h["last_ms"] = round(float(ms), 1) if ms is not None else None
        h["last_code"] = code
        if ok:
            h["last_ok"] = now
            h["last_err"] = None
        elif limited:
            h["last_err"] = f"額度/頻率達上限（HTTP {code}），已改用快取降級，非連線中斷"
        else:
            h["last_err"] = (scrub_error(err)[:160] if err else (f"HTTP {code}" if code else "連線失敗"))
            _new_incident(h, now)


# ★ 12/25 抓取模組第 1 階段：HTTP 200 卻是站方的驗證頁／攔截頁（Cloudflare「Just a moment」、
# 公開資訊觀測站「因為安全性考量」），原本被記成成功。只看 HTML 回應的前 4 KB，不讀串流回應、不多下載。
_BLOCK_MARKS = ("Just a moment", "challenge-platform", "cf-chl", "因為安全性考量", "Request Rejected")


def block_page(r):
    """回傳攔截原因（中文）或 None。只認 text/html；JSON、CSV 不檢查（避免資料內容剛好含這些字被誤判）。"""
    try:
        ct = str((getattr(r, "headers", None) or {}).get("Content-Type") or "").lower()
        if "html" not in ct:
            return None
        head = (getattr(r, "content", b"") or b"")[:4096].decode("utf-8", "replace")
        for m in _BLOCK_MARKS:
            if m in head:
                return f"HTTP 200 但回的是站方驗證／攔截頁（{m}），不算成功"
    except Exception:
        return None
    return None


def mark_bad_content(url, err):
    """★ 2026-12-03 資料來源稽核：HTTP 200 但內容不能用（例如被限流時回 HTML 而不是 JSON）。
    requests.get 包裝只看狀態碼，已把這次記成「成功」；這裡把同一主機最後一筆成功改記為失敗，
    讓健檢能如實轉黃／轉紅，而不是一直顯示正常。"""
    host = _host_of(url)
    _speed("mark_bad", url)
    _tally("mark_bad", url, err)
    with _LOCK:
        h = _hosts.get(host)
        if not h or not h["ring"]:
            return
        if h["ring"][-1] == 1 and not (h["lim"] and h["lim"][-1]):
            h["ring"][-1] = 0
            _new_incident(h, time.time())   # 12/05：也算失敗（可能是新的一次事件）
        h["last_err"] = str(err)[:160]
        h["last_code"] = 200


_INCIDENT_GAP_SEC = 120
_INCIDENT_WINDOW_SEC = 6 * 3600


def _new_incident(h, now):
    """★ 12/05 Codex 稽核 #11＋二次審查：失敗「事件」在記錄當下判定——同一輪連續失敗（例如期交所網站 CSV 一輪查兩個日期、
    各逾時一次）算一次；與上次失敗相隔超過 2 分鐘，或中間有成功過，才算新的一次（高頻交錯成功／失敗也會被數到）。"""
    lf = h.get("last_fail_at")
    if lf is None or now - lf > _INCIDENT_GAP_SEC or (h.get("last_ok") and h["last_ok"] > lf):
        h.setdefault("inc_ts", deque(maxlen=_RING)).append(now)
    h["last_fail_at"] = now


def _incidents(inc_ts, now=None) -> int:
    """最近 6 小時內的失敗事件數（一天只連一次的備援，不會因為昨天、今天各失敗一次就通知）。"""
    now = time.time() if now is None else now
    return sum(1 for t in (inc_ts or ()) if now - t <= _INCIDENT_WINDOW_SEC)


def _state(ring, last_ok, lim=None, incidents=None):
    n = len(ring)
    if n == 0:
        return "unknown"
    lim = list(lim or [])
    rate = sum(ring) / n
    last = ring[-1]
    recent = list(ring)[-3:]
    recent_lim = lim[-3:]
    # 近幾次都是「額度達上限」（連得上、只是沒額度）→ 獨立標記為 limited，而非 down/warn
    if recent_lim and all(x == 1 for x in recent_lim):
        return "limited"
    if last_ok is None and all(x == 0 for x in ring) and not any(lim) and (n >= 2 if incidents is None else incidents >= 2):
        return "down"                                   # 從頭到尾沒成功過（且非額度問題）；只試過 1 次就失敗先標留意（12/05）
    if all(x == 0 for x in recent) and n >= 3:
        return "down"                                   # 連續（真正）失敗
    if last == 0 or rate < 0.9:
        return "warn"
    return "ok"


def _pct(ring):
    n = len(ring)
    return round(sum(ring) / n * 100) if n else None


def _p50(lat):
    xs = sorted(lat)
    return round(xs[len(xs) // 2], 1) if xs else None


def snapshot():
    """面板資料：每個主機的狀態、成功率、延遲、最後成功時間。"""
    now = time.time()
    out = []
    with _LOCK:
        for host, h in _hosts.items():
            ring = h["ring"]
            inc = _incidents(h.get("inc_ts"), now)
            st = _state(ring, h["last_ok"], h.get("lim"), inc)
            out.append({
                "host": host,
                "name": friendly(host),
                "state": st,
                "attempts": len(ring),
                "success_rate": _pct(ring),
                "fails": len(ring) - sum(ring),
                "fail_incidents": inc,
                "p50_ms": _p50(h["lat"]),
                "last_ms": h["last_ms"],
                "last_code": h["last_code"],
                "last_success_ago": (int(now - h["last_ok"]) if h["last_ok"] else None),
                "last_attempt_ago": (int(now - h["last_at"]) if h["last_at"] else None),
                "last_err": h["last_err"] if st != "ok" else None,
            })
    order = {"down": 0, "limited": 1, "warn": 2, "unknown": 3, "ok": 4}
    out.sort(key=lambda r: (order.get(r["state"], 9), r["host"]))
    return {"at": now, "sources": out,
            "counts": {k: sum(1 for r in out if r["state"] == k) for k in ("ok", "warn", "down", "limited", "unknown")}}


def classify_down(snap=None) -> dict:
    """中斷（down）的來源分成四類，健檢（summary）與維運中心共用同一套規則（2026-12-04：維運中心原本把
    可選的 AI 報告來源中斷也標成紅色異常，和健檢只標留意不一致）。
    crit：關鍵來源（會影響資料）；off：只在盤中用、現在非交易時段（例如證交所 MIS）；
    opt：可選 AI 報告來源（報告自動退回規則式）；bak：證交所備用主機（主站正常時不影響資料）。"""
    snap = snap or snapshot()
    covered = _secondary_covered(snap["sources"])
    sec = [r for r in snap["sources"] if r.get("state") == "down" and r.get("host") in covered]
    down_src = [r for r in snap["sources"] if r.get("state") == "down" and r not in sec]
    crit = [r for r in down_src if r.get("host") not in _OPTIONAL_HOSTS and r.get("host") not in _BACKUP_HOSTS]
    off = [] if _in_trading_window() else [r for r in crit if r.get("host") in _SESSION_ONLY_HOSTS]
    crit = [r for r in crit if r not in off]
    return {"crit": crit, "off": off,
            "opt": [r for r in down_src if r.get("host") in _OPTIONAL_HOSTS],
            "bak": [r for r in down_src if r.get("host") in _BACKUP_HOSTS],
            "sec": sec}


def summary():
    """給 health.py 用的一句話總結。"""
    snap = snapshot()
    # ★ 12/05 Codex 二次審查：通知統一套用「6 小時內 ≥2 次失敗事件」門檻——重啟後同一輪重試全失敗（只有 1 次事件）
    # 先不發紅色異常，降為留意再由下面的門檻判斷；下一輪仍失敗就照常告警。面板（snapshot）照實顯示中斷。
    for r in snap["sources"]:
        if r["state"] == "down" and (r.get("fail_incidents") or 0) < 2:
            r["state"] = "warn"
    snap["counts"] = {k: sum(1 for r in snap["sources"] if r["state"] == k) for k in ("ok", "warn", "down", "limited", "unknown")}
    c = snap["counts"]
    total = sum(c.values())
    if total == 0:
        return "info", "本次啟動後尚未對外抓取任何來源"
    k = classify_down(snap)
    sec_note = ("；" + "、".join(f"{r['name']}（備援）連不上，主來源正常、資料不受影響" for r in k["sec"])
                if k["sec"] else "")
    if c["down"] and (k["crit"] or k["off"] or k["opt"] or k["bak"]):    # 只剩「主來源正常的備援」中斷時往下走
        crit, off, opt, bak = k["crit"], k["off"], k["opt"], k["bak"]
        off_note = (f"；{'、'.join(r['name'] for r in off)}連線異常，但目前非交易時段（盤中報價與到價檢查此時不運作，"
                    f"不影響訊號與風控；開盤時段仍異常會改發異常告警）" if off else "")
        if off and not crit and not bak and not opt:
            return "warn", (f"{off_note.lstrip('；')}（共監測 {total} 個來源）")
        if bak and not crit:
            # 只有備用主機連不上：主站正常時不影響資料，標留意（不發紅燈），提醒「主站故障時將沒有這層備援」
            # 12/27：休市日不需要抓新資料，這種情況只在畫面照實寫，不推播（站主收到也沒有事情要做）；交易日照舊標留意
            return ("info" if _closed_day() else "warn"), (f"證交所備用主機連線異常（主站正常，目前資料不受影響；主站故障時將少一層備援）"
                            f"（共監測 {total} 個來源）{off_note}")
        if crit:
            names = [r["name"] for r in crit][:4]
            extra = (f"；另有 {len(opt)} 個非關鍵 AI 報告來源連線異常（報告自動退回規則式，不影響訊號）"
                     if opt else "")
            return "fail", (f"{len(crit)} 個來源連線異常：{'、'.join(names)}（共監測 {total} 個來源）{extra}{off_note}\n"
                            + "\n".join(_detail_lines(crit[:4])))
        # 只有「可選的 AI 報告來源」連不上 → 不發紅燈，標留意即可（報告自動退回規則式）
        names = [r["name"] for r in opt][:4]
        return "warn", (f"{len(opt)} 個非關鍵 AI 報告來源連線異常：{'、'.join(names)}"
                        f"（報告已自動退回規則式，不影響訊號與風控；共監測 {total} 個來源）{off_note}")
    lim_src = [r for r in snap["sources"] if r["state"] == "limited" and r["host"] not in _PLAN_LIMITED_HOSTS]
    if lim_src:
        lims = [r["name"] for r in lim_src][:4]
        return "warn", f"{len(lim_src)} 個來源額度／頻率達上限：{'、'.join(lims)}（連線正常，已改用快取降級；共監測 {total} 個來源）"
    if c["warn"]:
        # ★ 2026-12-05 使用者回報（01:17 期交所「成功率偏低」）：部署重啟後統計從零開始，開機預抓時期交所網站 CSV（備援）
        # 逾時 1 次，之後到隔天下午都不會再連它 → 1 次失敗就一直是「留意」並發通知，但資料本身已由 OpenAPI 取得、完全正常。
        # 只發生過 1 次失敗（同一輪連續失敗算 1 次）的來源不列入留意（面板仍照實顯示）；連續或多次失敗照舊告警。
        # 資料真的沒拿到時，另有「資料新鮮度」逾時告警把關（freshness.overdue），不靠這裡。
        warn_rows = [r for r in snap["sources"] if r["state"] == "warn"]
        covered = _secondary_covered(snap["sources"])
        real = [r for r in warn_rows if (r.get("fail_incidents") or 0) >= 2 and r.get("host") not in covered]
        if real:
            warns = [r["name"] for r in real][:4]
            # ★ 2026-12-08 使用者回報「證交所 TWSE 成功率偏低」：主站 www 逾時時，證交所報表會自動改由備用主機 wwwc 取得。
            # 備用主機近期正常時一併說明（資料仍由證交所取得），讓站主分得出「主站慢、資料正常」與「真的抓不到」；
            # 燈號仍照實維持留意，不因有備援就改成正常。
            alt_ok = any(r["host"] in _BACKUP_HOSTS and r["state"] == "ok" for r in snap["sources"])
            note = ("；主站逾時時會自動改用證交所備用主機，備用主機近期連線正常"
                    if alt_ok and any(r["host"] == "www.twse.com.tw" for r in real) else "")
            return "warn", f"{len(real)} 個來源成功率偏低：{'、'.join(warns)}（共監測 {total} 個來源）{note}"
        blips = "、".join(r["name"] for r in warn_rows[:4] if r.get("host") not in covered)
        if not blips:
            return "ok", f"{c['ok']}／{total} 個來源連線正常{sec_note}"
        return "ok", f"{c['ok']}／{total} 個來源連線正常（{blips} 偶發 1 次連線失敗，持續觀察）{sec_note}"
    return "ok", f"{c['ok']}／{total} 個來源連線正常{sec_note}"


TOTAL_S = 120.0                   # 整次請求最多幾秒（官方最慢的大檔約 40 秒）；呼叫端願意等更久時用它的秒數再加 60 秒
MAX_BODY = 200_000_000


def _total_for(timeout) -> float:
    t = timeout[-1] if isinstance(timeout, tuple) and timeout else timeout
    return max(TOTAL_S, float(t) + 60) if isinstance(t, (int, float)) else TOTAL_S


def install():
    """包住 requests.get / requests.post 做計時與記錄。只做一次，process 全域生效。"""
    global _installed
    if _installed:
        return
    try:
        import requests
    except Exception as e:
        logger.warning(f"source_health install: {e}")
        return
    if getattr(requests, "_sh_installed", False):
        _installed = True
        return
    from engine import client as _client
    orig_get, orig_post = requests.get, requests.post

    def _bounded(orig, url, a, k):
        """沒有自己設總時間上限的呼叫，這裡補一個（1/1）：timeout 只管「多久沒收到下一段」，對方每隔幾秒吐一點就永遠不會逾時，
        排程那條執行緒會一直卡著、同一個工作之後每次都被略過，直到重啟。正常回應遠低於這個上限，結果不變。"""
        if k.get("stream") or _client._limits.get() is not None:
            return _client.bounded(orig, url, a, k)
        if k.get("timeout") is None:
            k = {**k, "timeout": (10, 60)}                 # 沒給等待秒數的，對方接了連線卻不回應時會一直等
        tok = _client._limits.set((_total_for(k.get("timeout")), MAX_BODY, True))
        try:
            return _client.bounded(orig, url, a, k)
        finally:
            _client._limits.reset(tok)

    def _wrap(orig):
        def inner(url, *a, **k):
            t0 = time.time()
            code = err = resp = None
            ok = False
            try:
                r = _bounded(orig, url, a, k)       # 12/27：共用抓取入口設了上限時邊收邊檢查，沒設就是原本的呼叫
                code = getattr(r, "status_code", None)
                ok = bool(getattr(r, "ok", code and code < 400))
                if code == 304:
                    ok = True              # 12/31：帶版本標記問「有沒有更新」，對方回沒有更新＝有正常回應
                elif code and 300 <= code < 400:
                    # 12/08（Codex 審查 #5）：requests 預設會跟著轉址，最後還停在 3xx＝沒有轉址目標的回應
                    # （例如證交所 wwwc 的 307 安全阻擋頁），不算連線成功
                    ok = False
                if ok and code != 304 and not k.get("stream"):
                    blk = block_page(r)
                    if blk:
                        ok, err = False, blk
                    else:
                        resp = r
                return r
            except Exception as e:
                err = e
                raise
            finally:
                try:
                    prm = k.get("params")
                    _tls.extra = (resp, bool(isinstance(prm, dict) and prm.get("data_id")))
                    record(url, ok, (time.time() - t0) * 1000.0, code, err,
                           prm.get("dataset") if isinstance(prm, dict) else None)
                except Exception:
                    pass
                finally:
                    _tls.extra = (None, False)
        return inner

    requests.get = _wrap(orig_get)
    requests.post = _wrap(orig_post)
    requests._sh_installed = True
    _installed = True
    logger.info("source_health：已啟用資料來源連線檢測（requests.get/post 計時）")
