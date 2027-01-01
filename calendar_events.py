"""行事曆與列管資料：近期除權息、處置／注意股。
來源皆為官方公開 API；欄位名稱用關鍵字比對，格式變動時回傳 error 與實際欄位，不安靜失敗。"""
import re, time, logging, datetime as dt
import requests
from engine import client as source_client

logger = logging.getLogger(__name__)
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; TaiwanSignal/1.0)"}
TWSE_EX = "https://openapi.twse.com.tw/v1/exchangeReport/TWT48U_ALL"
TPEX_EX = "https://www.tpex.org.tw/openapi/v1/tpex_exright_prepost"
_cache = {}


def _cached(key, ttl, fn, force=False):
    """force=True（★ 2026-12-09 研究頁預熱）：快取還沒過期也重抓；重抓失敗（error）時保留原本的快取不覆蓋。"""
    c = _cache.get(key)
    if c and not force and time.time() - c[0] < c[2]:
        return c[1]
    v = fn()
    if force and c and time.time() - c[0] < c[2] and not (c[1] or {}).get("errors") and v and v.get("errors"):
        return c[1]   # 提前重抓只拿到部分市場：保留原本完整、仍在期限內的快取
    if v and not v.get("error"):
        # ★ 2026-11-29 資料源備援 B3：有任一來源失敗（部分失敗）時只快取 2 分鐘，原本當成功快取 1 小時
        _cache[key] = (time.time(), v, 120 if v.get("errors") else ttl)
    return v


_EXDIV_LAST_GOOD_MAX_DAYS = 7     # 預告表沿用上限：太舊可能漏掉新公告的除權息


def _save_last_good(market, rows, today):
    """每個市場抓取成功時把整份預告表存進資料庫（系統每天 16:15 會重啟，記憶體快取撐不到 16:30 掃描）。"""
    try:
        from state_store import store
        store.set_meta(f"exdiv_last_good:{market}", {"as_of": today.isoformat(), "items": rows})
    except Exception as e:
        logger.warning(f"exdiv _save_last_good {market}: {e}")


def _load_last_good(market, today):
    try:
        from state_store import store
        v = store.get_meta(f"exdiv_last_good:{market}", None) or {}
        if not v.get("as_of"):
            return None, None
        as_of = dt.date.fromisoformat(str(v.get("as_of")))
        if (today - as_of).days <= _EXDIV_LAST_GOOD_MAX_DAYS and isinstance(v.get("items"), list):
            return v["items"], as_of.isoformat()
    except Exception as e:
        logger.warning(f"exdiv _load_last_good {market}: {e}")
    return None, None


def _tw_taipei_today():
    return (dt.datetime.now(dt.timezone.utc).replace(tzinfo=None) + dt.timedelta(hours=8)).date()


def _parse_date(raw):
    s = re.sub(r"\D", "", str(raw or ""))
    try:
        if len(s) == 7:
            return dt.date(int(s[:3]) + 1911, int(s[3:5]), int(s[5:7]))
        if len(s) == 8:
            return dt.date(int(s[:4]), int(s[4:6]), int(s[6:8]))
    except ValueError:
        return None
    return None


def _pick(keys, *needles, avoid=()):
    for k in keys:
        if any(n in k for n in needles) and not any(a in k for a in avoid):
            return k
    return None


def _fetch_ex(url, market, meta=None):
    """meta（可省略）：填入這個市場官方回幾列、幾列無法解析日期或代號（2026-12-09：盤中備援確認無漲跌幅 ETF 參考價用；
    只多記錄，回傳的名單與原本相同）。"""
    r = source_client.twice(lambda: source_client.get(url, headers=HEADERS, timeout=20, share=60), url)
    if r.status_code != 200:
        return [], f"{market} HTTP {r.status_code}"
    rows = r.json()
    if meta is not None:
        meta[market] = {"rows": len(rows) if isinstance(rows, list) else 0, "skipped": 0}
    if not rows:
        return [], None
    keys = list(rows[0].keys())
    # 優先用明確的「除權息日」欄位；只有找不到時才退回一般 Date（上櫃預告表可能同時有資料日期與除權息日期，
    # 若誤取資料日期，整張表會全部顯示成同一天）
    kd = (_pick(keys, "ExRightsExDividendDate", "ExDividendDate", "ExRightDate", "ExRightsDate", "除權息日", "除權除息日", "除息日", "除權日")
          or _pick(keys, "Date", "日期", avoid=("Announce", "公告", "Data", "資料")))
    kc = _pick(keys, "Code", "代號", "代碼")
    kn = _pick(keys, "Name", "名稱")
    kt = _pick(keys, "Exdividend", "ExRrightsExDividend", "ExRightsExDividend", "權息", "Type", "除權息", avoid=("Date", "日"))   # 櫃買欄名原文就多一個 r
    kcash = _pick(keys, "CashDividend", "現金", "Cash")
    if not (kd and kc):
        return [], f"{market} 欄位無法辨識：{keys}"
    out = []
    for i in rows:
        d = _parse_date(i.get(kd))
        _cv = i.get(kc)
        if not d or _cv is None or not str(_cv).strip():          # 代號是 null 也算解析失敗（Codex 12/09 第 2 輪）
            if meta is not None:
                meta[market]["skipped"] += 1
            if not d:
                continue
        out.append({"date": d.isoformat(), "code": str(i.get(kc, "")).strip(),
                    "name": str(i.get(kn, "")).strip() if kn else "",
                    "type": str(i.get(kt, "")).strip() if kt else "",
                    "cash": str(i.get(kcash, "")).strip() if kcash else "",
                    "market": market})
    return out, None


def cache_age(key):
    """快取已存在幾秒（沒有快取回 None）、快取期限幾秒；給預熱工作判斷是否要提前重抓。"""
    c = _cache.get(key)
    return (time.time() - c[0], c[2]) if c else (None, None)


def get_ex_dividend(days=21, force=False):
    def _do():
        today = _tw_taipei_today()
        items, errs = [], []
        stale, unavailable = [], []
        parse: dict = {}
        for url, m in ((TWSE_EX, "上市"), (TPEX_EX, "上櫃")):
            try:
                rows, e = _fetch_ex(url, m, parse)
            except Exception as ex:
                rows, e = [], f"{m}: {_short_err(ex)}"
            if not e and not rows:
                # 12/30 斷線演練：官方回空清單，但上一份裡還有今天以後的除權息 → 視為來源異常，沿用上一份。
                # 真的沒有除權息時，上一份的日期會自然過完，不會一直沿用。
                old, _ = _load_last_good(m, today)
                if any(str(x.get("date") or "") >= today.isoformat() for x in old or []):
                    e = f"{m}: 官方回空清單，但先前公告的除權息還沒過期"
            if e:
                errs.append(e)
                # ★ 2026-11-29 資料源備援 B3：這個市場抓取失敗 → 沿用資料庫最後一份成功的預告表（標 stale）；
                # 沒有可沿用的才標 unavailable。原本直接當成「這個市場沒有除權息」，除權息硬擋單默默失效。
                old, as_of = _load_last_good(m, today)
                if old is not None:
                    items += old
                    stale.append(f"{m}（沿用 {as_of}）")
                else:
                    unavailable.append(m)
                continue
            # ★ 2026-12-03 DATA-1203-SCANFRESH (e)（使用者核准）：官方回空清單時不覆蓋「最後一份成功的預告表」。
            # 原本會存成空表，之後該市場抓取失敗就沿用空表，除權息硬擋單默默失效。沿用時仍只取今天起的日期。
            if rows:
                _save_last_good(m, rows, today)
            items += rows
        extra = []
        if errs:       # 12/30（站主核准）：有市場抓不到 → 加上期交所公告的契約調整。只多擋，不改 stale／unavailable 的標示
            import backup_sources
            have = {(x["date"], x["code"]) for x in items}
            extra = [x for x in backup_sources.taifex_ex_dividend() or [] if (x["date"], x["code"]) not in have]
            items += extra
        lo, hi = today.isoformat(), (today + dt.timedelta(days=days)).isoformat()
        items = sorted([x for x in items if lo <= x["date"] <= hi], key=lambda x: (x["date"], x["code"]))
        out = {"items": items, "errors": errs, "as_of": lo,
               "stale_markets": stale, "unavailable_markets": unavailable, "parse": parse,
               "fetched_at": time.time(),   # 這份名單實際向官方抓取的時間（快取沿用時不變）
               "source": "TWSE OpenAPI TWT48U_ALL（上市）／TPEx OpenAPI tpex_exright_prepost（上櫃）"}
        if extra:
            out["source"] += "／期交所 OpenAPI ContractAdj（契約調整）"
        if errs and not items:
            out["error"] = "；".join(errs)
        return out
    return _cached(f"ex{days}", 3600, _do, force=force)


_WATCH_LAST_GOOD_MAX_DAYS = 3     # 處置／注意名單每天變動，沿用上限 3 天


def _watch_save(key, rows):
    """上市處置／注意名單抓取成功時存一份到資料庫（重啟後、來源暫時失敗時沿用，並標日期）。"""
    try:
        from state_store import store
        store.set_meta(f"listed_watch_last_good:{key}", {"as_of": _tw_taipei_today().isoformat(), "items": rows})
    except Exception as e:
        logger.warning(f"listed_watch save {key}: {e}")


def _watch_fallback(res, key):
    """抓取失敗：沿用資料庫裡最近一次成功的上市名單（3 天內），名稱後標取得日期；沒有就維持空白並保留錯誤訊息。"""
    try:
        from state_store import store
        v = store.get_meta(f"listed_watch_last_good:{key}", None) or {}
        as_of = dt.date.fromisoformat(str(v.get("as_of")))
        if (_tw_taipei_today() - as_of).days <= _WATCH_LAST_GOOD_MAX_DAYS and isinstance(v.get("items"), list):
            res[key].extend(dict(x, stale_as_of=as_of.isoformat()) for x in v["items"])
            res.setdefault("stale", []).append(f"{key}:{as_of.isoformat()}")
    except Exception:
        pass



def _short_err(e) -> str:
    """錯誤原因的簡短說明（12/20）：原始例外字串會帶 HTTPSConnectionPool(host=…) 等內部細節，
    會被 protect 的外洩攔截整句換成「系統暫時無法取得資料」，連是哪個來源失敗都看不出來。這裡只留類別。"""
    t = str(e)
    low = t.lower()
    if "timed out" in low or "timeout" in low:
        return "讀取逾時"
    if "connection" in low or "max retries" in low:
        return "連線失敗"
    try:
        import protect
        if protect._SENSITIVE.search(t):
            return "來源讀取失敗"
    except Exception:
        pass
    return t[:80] if t else type(e).__name__ if isinstance(e, BaseException) else "來源讀取失敗"

def get_listed_watch():
    """處置股、注意股（上市＋上櫃）。保留官方欄位，前端自行顯示。"""
    def _do():
        from stock_universe import TWSE_PUNISH_URL, TWSE_NOTICE_URL
        res = {"disposal": [], "attention": [], "errors": []}
        for url, key in ((TWSE_PUNISH_URL, "disposal"), (TWSE_NOTICE_URL, "attention")):
            try:
                r = requests.get(url, headers=HEADERS, timeout=15)
                j = r.json()
                if j.get("stat") != "OK":
                    # ★ 修正：2026-10-09——原本非 OK 直接 continue、不留紀錄，前端會把「抓取失敗」
                    # 誤顯示成「目前無處置/注意股」。改成記進 errors 讓狀態可見（fail-surface）。
                    res["errors"].append(f"{key}: 來源回應非 OK（stat={str(j.get('stat'))[:60]}）")
                    _watch_fallback(res, key)
                    continue
                f = j.get("fields", [])
                rows = []
                for row in j.get("data", []):
                    d = dict(zip(f, row))
                    rows.append({"code": str(d.get("證券代號", "")).strip(), "name": str(d.get("證券名稱", "")).strip(),
                                 "period": str(d.get("處置起迄時間") or d.get("公布日期") or d.get("日期") or "").strip(),
                                 "reason": str(d.get("處置條件") or d.get("注意交易資訊") or "").strip()[:80]})
                # 12/05（Codex 複審）：先驗證再顯示——data 要是 list、欄位要有證券代號、每列代號是數字；不合格當成抓取失敗走備援
                if not (isinstance(j.get("data"), list) and "證券代號" in f
                        and all(re.fullmatch(r"\d{4,6}[A-Z]?", x["code"]) for x in rows)):
                    res["errors"].append(f"{key}: 來源格式不符")
                    _watch_fallback(res, key)
                    continue
                res[key].extend(rows)
                _watch_save(key, rows)
            except Exception as e:
                res["errors"].append(f"{key}: {_short_err(e)}")
                _watch_fallback(res, key)
        try:   # 上櫃：TPEx OpenAPI（由 market_extras 取得，15 分鐘快取）
            import market_extras
            f = market_extras.get_flags()
            for key, src in (("disposal", "otc_disposal"), ("attention", "otc_attention")):
                for code, d in (f.get(src) or {}).items():
                    res[key].append({"code": code, "name": d.get("name", "") + "（櫃）", "period": d.get("period", ""), "reason": d.get("reason", "")})
            for e in f.get("errors", []):
                if "上櫃處置注意" in e:
                    head, _, tail = e.partition(":")
                    res["errors"].append(f"{head}: {_short_err(tail.strip())}" if tail else e)
        except Exception as e:
            res["errors"].append(f"上櫃: {_short_err(e)}")
        res["source"] = "TWSE 處置股票／注意股票公告（上市）＋ TPEx OpenAPI 處置有價證券／注意股票（上櫃，名稱後標「櫃」）"
        return res
    return _cached("watch", 1800, _do)


def stored_fallback(days=21):
    """★ 2026-12-20 載入效能：官方來源回應慢、背景仍在抓時，網頁先看的內容——只讀記憶體快取（含已過期）與資料庫
    最後一份成功的名單，不對外連線。回傳 (ex, watch)：
    · 除權息：記憶體快取（過期也照用，fetched_at 是實際向官方抓取的時間）；沒有就用資料庫各市場最後一份預告表
      （stale_markets 標「沿用 日期」），都沒有的市場列入 unavailable_markets，另帶 error（畫面顯示讀取中，不當成沒有除權息）。
    · 處置／注意：記憶體快取；沒有就用資料庫最後一份上市名單（每列 stale_as_of），上櫃列入 errors（讀取中）。
    每份另帶 pending=True。"""
    today = _tw_taipei_today()
    c = _cache.get(f"ex{days}")
    if c and isinstance(c[1], dict):
        ex = dict(c[1], pending=True)
    else:
        items, stale, unavailable = [], [], []
        for m in ("上市", "上櫃"):
            old, as_of = _load_last_good(m, today)
            if old is not None:
                items += old
                stale.append(f"{m}（沿用 {as_of}）")
            else:
                unavailable.append(m)
        lo, hi = today.isoformat(), (today + dt.timedelta(days=days)).isoformat()
        items = sorted([x for x in items if lo <= x.get("date", "") <= hi], key=lambda x: (x["date"], x["code"]))
        ex = {"items": items, "errors": ["官方來源讀取中（背景繼續抓取）"], "as_of": lo, "stale_markets": stale,
              "unavailable_markets": unavailable, "fetched_at": None, "pending": True,
              "source": "TWSE OpenAPI TWT48U_ALL（上市）／TPEx OpenAPI tpex_exright_prepost（上櫃）"}
        if not items:
            ex["error"] = "除權息預告表讀取中，請稍後重試"
    w = _cache.get("watch")
    if w and isinstance(w[1], dict):
        wt = dict(w[1], pending=True)
    else:
        wt = {"disposal": [], "attention": [], "errors": ["官方來源讀取中（背景繼續抓取）", "上櫃: 讀取中"], "pending": True,
              "source": "TWSE 處置股票／注意股票公告（上市）＋ TPEx OpenAPI 處置有價證券／注意股票（上櫃，名稱後標「櫃」）"}
        for key in ("disposal", "attention"):
            _watch_fallback(wt, key)
    return ex, wt
