"""
fundamentals.py — 個股基本面資料（月營收）v1.0
★ 新增：2026-09-24——使用者要求「不要只看K線，波段交易不能只有純技術面」，
指定先從「個股基本面/公告」下手，且要當成硬性過濾條件（不是加減分）。

這裡先做風險最低、資料結構最穩定的一塊：TWSE OpenAPI 的上市公司月營收
（已用 WebFetch 實際查證過欄位名稱，見開發過程紀錄），上櫃(TPEx)月營收因為
這個專案已經證實 tpex.org.tw 網域整體架在 Cloudflare 之後（見 data_fetcher.py
_fetch_tpex() 的詳細除錯記錄）；12/26 起一律用一般 requests、誠實標示身分、正常驗證憑證（不偽裝瀏覽器），
抓不到就優雅降級（那些個股不套用基本面過濾，不會因為抓不到資料就誤傷）。

「重大訊息公告」（地雷公告）的部分，使用者已表示之後再評估要不要加新聞來源，
這裡先不做——避免用不可靠的關鍵字分類把好訊號誤殺，同時在下面留下清楚的
TODO 說明，避免以後有人以為這塊已經做了。
"""
import json, time, re, logging, requests, math
from engine import client as source_client
from datetime import datetime, timezone
from html.parser import HTMLParser
from typing import Dict, List, Optional

import block_cooldown

logger = logging.getLogger(__name__)
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; TaiwanSignal/1.0)", "Accept": "application/json"}   # 12/26：誠實標示身分，不偽裝瀏覽器

_cache: Dict = {}
_CACHE_TTL_SEC = 3600 * 12  # 月營收一個月才更新一次，12小時已經很保守

_TTL_OVERRIDE = {"material_news_risk_map": 900, "material_news_fetch_ok": 900, "all_news_rows": 600, "all_news_rows_ok": 600}  # 重大訊息 10~15 分鐘更新
# ★ 2026-12-03 使用者「资料发布之后都要去抓取并更新旧资料」：個股頁「顯示用」融資融券（每晚約 21:00–21:30 公布）
# 改 30 分鐘就重抓，不再整晚顯示前一天的餘額。（掃描用的表同日稍後經使用者核准也改 30 分鐘，見下方 DATA-1203-SCANFRESH。）
_TTL_OVERRIDE["margin_short_map_disp"] = 1800
# ★ 2026-12-03 DATA-1203-SCANFRESH（使用者核准 (a)(b)(d)）：掃描用的融資融券、估值、季報表縮短快取，
# 讓每一場掃描（間隔至少 1.5 小時）都重抓官方最新一期。原本 12 小時：22:00 抓的前一天資料會一路用到
# 隔天 10:00，08:20 正式定案場用的是兩個交易日前的融資融券與本益比。
_TTL_OVERRIDE.update({"margin_short_map": 1800, "margin_short_map_otc3": 1800, "valuation_map": 3600,
                      "profitability_quality_map": 3 * 3600, "profitability_quality_fetch_ok": 3 * 3600,
                      "profitability_quality_map_otc": 3 * 3600, "profitability_quality_otc_fetch_ok": 3 * 3600})
_PARTIAL_RETRY_SEC = 120          # 部分來源失敗時，幾秒後重試

def cache_age(key):
    """快取已存在幾秒（沒有快取回 None）、這個鍵的快取期限幾秒；給預熱工作判斷是否要提前重抓。"""
    e = _cache.get(key)
    return (time.time() - e["ts"] if e else None), _TTL_OVERRIDE.get(key, _CACHE_TTL_SEC)


def _cache_get(key):
    e = _cache.get(key)
    ttl = _TTL_OVERRIDE.get(key, _CACHE_TTL_SEC)
    return e["data"] if e and time.time() - e["ts"] < ttl else None

def _cache_set(key, data):
    _cache[key] = {"data": data, "ts": time.time()}
    return data


def _num(v):
    try:
        if v is None or str(v).strip() == "":
            return None
        return float(str(v).replace(",", ""))
    except (TypeError, ValueError):
        return None


def _history_save(fn: str, *a) -> None:
    """2026-12-27：把這次抓到的官方資料另存一份歷史給畫面用（market_history）。任何失敗都不影響抓取結果。"""
    try:
        import market_history
        getattr(market_history, fn)(*a)
    except Exception as e:
        logger.warning(f"_history_save {fn}: {type(e).__name__}")


def _rev_row(row: Dict, source: str) -> Dict:
    """月營收單列：除了單月年增／月增，另外保留當月營收金額（千元）與累計年增，
    供基本面評分判斷「這個月只是一次性衝高，還是整年都在成長」。"""
    return {
        "yoy_pct": _num(row.get("營業收入-去年同月增減(%)")),
        "mom_pct": _num(row.get("營業收入-上月比較增減(%)")),
        "cum_yoy_pct": _num(row.get("累計營業收入-前期比較增減(%)")),
        "revenue": _num(row.get("營業收入-當月營收")),
        "revenue_ly": _num(row.get("營業收入-去年當月營收")),
        "cum_revenue": _num(row.get("累計營業收入-當月累計營收")),
        # 12/27：只供存檔與顯示（market_history.revenue_monthly），評分不讀
        "revenue_pm": _num(row.get("營業收入-上月營收")),
        "cum_revenue_ly": _num(row.get("累計營業收入-去年累計營收")),
        "name": (row.get("公司名稱") or "").strip(),
        "sector_name": (row.get("產業別") or "").strip(),
        "period": row.get("資料年月", ""), "source": source,
    }


def _fetch_twse_monthly_revenue() -> Dict[str, Dict]:
    """上市公司月營收，TWSE OpenAPI（已實際查證欄位名稱）。"""
    url = "https://openapi.twse.com.tw/v1/opendata/t187ap05_L"
    try:
        r = source_client.get(url, headers=HEADERS, timeout=15, share=60)
        if r.status_code != 200:
            logger.warning(f"_fetch_twse_monthly_revenue: HTTP {r.status_code}")
            return {}
        rows = r.json()
        result = {}
        for row in rows:
            code = (row.get("公司代號") or "").strip()
            if not code:
                continue
            result[code] = _rev_row(row, "twse_openapi")
        logger.info(f"月營收（上市）：{len(result)} 檔")
        return result
    except Exception as e:
        logger.warning(f"_fetch_twse_monthly_revenue: {e}")
        return {}


def _fetch_tpex_monthly_revenue() -> Dict[str, Dict]:
    """上櫃公司月營收，TPEx OpenAPI。
    ★ 修正：2026-09-27——推翻原本「TPEx 整個網域架在 Cloudflare 之後，需要
    curl_cffi 偽裝瀏覽器 TLS 指紋才能繞過」的結論（同樣的錯誤判斷也出現在
    data_fetcher._fetch_tpex()，已在該處修正並記錄完整除錯過程）。實測從
    Render 伺服器直接用 requests.get() 打 www.tpex.org.tw/openapi/v1/...
    是通的，403 只出現在 WebFetch 工具自己的請求特徵上。
    ★ 12/26 站主核准：移除原本的 curl_cffi 偽裝瀏覽器備援，改為同樣誠實的請求逾時後再試一次。"""
    url = "https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap05_O"

    def _parse(rows) -> Dict[str, Dict]:
        result = {}
        for row in rows:
            code = (row.get("公司代號") or "").strip()
            if not code:
                continue
            result[code] = _rev_row(row, "tpex_openapi")
        return result

    try:
        r = source_client.get(url, headers=HEADERS, timeout=15, share=60)
        if r.status_code == 200:
            result = _parse(r.json())
            logger.info(f"月營收（上櫃）：{len(result)} 檔")
            return result
        logger.warning(f"_fetch_tpex_monthly_revenue: HTTP {r.status_code}，5 秒後再試一次")
        if r.status_code in (403, 429):
            return {}                  # 被站方拒絕或限流：不重打（12/26 移除偽裝瀏覽器的備援）
    except Exception as e:
        logger.warning(f"_fetch_tpex_monthly_revenue: {type(e).__name__}，5 秒後再試一次")

    # ★ 12/26：原本第二次改用 curl_cffi 偽裝瀏覽器＋關閉憑證檢查。正式環境日誌顯示它救回資料的原因是「逾時後重試」
    # （檔案約 500 KB、櫃買偶發很慢），不是偽裝；改為同樣誠實的請求、等久一點再試一次。
    time.sleep(5)
    try:
        r = source_client.get(url, headers=HEADERS, timeout=(10, 40), share=60)
        if r.status_code != 200:
            logger.warning(f"_fetch_tpex_monthly_revenue: 重試也失敗 HTTP {r.status_code}（上櫃個股本次不套用基本面過濾）")
            return {}
        result = _parse(r.json())
        logger.info(f"月營收（上櫃，重試成功）：{len(result)} 檔")
        return result
    except Exception as e:
        logger.warning(f"_fetch_tpex_monthly_revenue 重試: {type(e).__name__}（上櫃個股本次不套用基本面過濾）")
        return {}


# ── 月營收即時性 ────────────────────────────────────────────
# 2026-10-05 使用者反映：鴻海 9 月營收已公布，系統卻還顯示 8 月。原因：①快取 12 小時、
# ②官方 OpenAPI 的更新常晚於公司公告。改為：每月 1～15 日（公告期，法定截止日 10 日）
# 快取只留 10 分鐘，且最新一期還沒到齊時一律視為過期；其餘日期 6 小時。
# 另外在 OpenAPI 還沒給出新一期時，改用公開資訊觀測站（MOPS）彙總表補上（見 _fetch_mops_period）。
from datetime import datetime as _dt, timedelta as _td, timezone as _tz
_rev_state: Dict = {"fetched_at": None, "expected": None, "n_expected": 0, "n_total": 0, "mops_added": 0, "last_error": None}


import threading as _threading
_rev_bg_lock = _threading.Lock()


def _taipei_now():
    return _dt.now(_tz.utc) + _td(hours=8)


def expected_revenue_period(now=None) -> str:
    """目前『應該已經可以看到』的最新一期（上個月），民國格式如 '11509'。"""
    n = now or _taipei_now()
    y, m = n.year, n.month - 1
    if m == 0:
        y, m = y - 1, 12
    return f"{y - 1911}{m:02d}"


def _rev_ttl() -> int:
    n = _taipei_now()
    if n.day <= 15:
        return 600
    return 3600 * 6


_REV_FAIL_UNTIL = [0.0]


def _prev_period(period: str) -> str:
    """'11411'（民國年＋月）或 '2026-11' 這類期別往前一個月；格式不認得就原樣回傳。"""
    p = str(period)
    try:
        if "-" in p:
            y, m = int(p[:4]), int(p[5:7])
            y, m = (y, m - 1) if m > 1 else (y - 1, 12)
            return f"{y:04d}-{m:02d}"
        y, m = int(p[:-2]), int(p[-2:])
        y, m = (y, m - 1) if m > 1 else (y - 1, 12)
        return f"{y}{m:02d}"
    except Exception:
        return p


def _period_int(p) -> int:
    """'11510'（民國年＋月）→ 11510；空值或格式不認得 → -1（比任何期別都舊）。"""
    try:
        return int(str(p).strip())
    except (TypeError, ValueError):
        return -1


def _rev_cache_fresh() -> bool:
    e = _cache.get("monthly_revenue")
    if not e:
        return False
    if time.time() - e["ts"] >= _rev_ttl():
        return False
    return True


def _num_or_none(s):
    s = (s or "").strip().replace(",", "").replace("%", "")
    if s in ("", "-", "--"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def _parse_mops_full(html_text: str) -> List[Dict]:
    """解析 MOPS 月營收彙總表（t21sc03），除了年增月增，也取得營收金額（千元）與累計。欄位用標題文字動態對應。"""
    parser = _RevenueTableParser()
    try:
        parser.feed(html_text)
    except Exception:
        return []
    out = []
    for table in parser.tables:
        hdr = None
        for i, row in enumerate(table):
            j = "".join(row)
            if "公司代號" in j and "去年同月" in j:
                hdr = i
                break
        if hdr is None:
            continue
        H = table[hdr]
        def find(*keys, excl=()):
            for k, c in enumerate(H):
                if all(x in c for x in keys) and not any(x in c for x in excl):
                    return k
            return None
        ic = find("公司代號"); iname = find("公司名稱")
        i_cur = find("當月營收", excl=("去年", "累計")); i_ly = find("去年當月營收")
        i_mom = find("上月比較"); i_yoy = find("去年同月")
        i_cum = find("當月累計營收"); i_cumyoy = find("前期比較")
        i_pm = find("上月營收"); i_cumly = find("去年累計營收")
        if ic is None or i_yoy is None or i_cur is None:
            continue
        need = max(x for x in (ic, i_yoy, i_cur, i_ly or 0, i_mom or 0, i_cum or 0, i_cumyoy or 0))
        for row in table[hdr + 1:]:
            if len(row) <= need:
                continue
            code = row[ic].strip()
            if not re.match(r"^\d{4,6}$", code):
                continue
            g = lambda k: _num_or_none(row[k]) if k is not None and k < len(row) else None
            out.append({"code": code, "name": row[iname].strip() if iname is not None else "",
                        "yoy_pct": g(i_yoy), "mom_pct": g(i_mom), "cum_yoy_pct": g(i_cumyoy),
                        "revenue": g(i_cur), "revenue_ly": g(i_ly), "cum_revenue": g(i_cum),
                        "revenue_pm": g(i_pm), "cum_revenue_ly": g(i_cumly)})
    return out


_MOPS_BLOCK = {"until": 0.0, "since": None, "n": 0}
_MOPS_BLOCK_META = "mops_block"


def _mops_get(url: str):
    """公開資訊觀測站彙總表：誠實標示身分、正常驗證憑證、不跟隨轉址。
    ★ 12/26 站主核准移除偽裝瀏覽器（curl_cffi impersonate）與關閉憑證檢查。若觀測站回「因為安全性考量，
    您所執行的頁面無法呈現」的安全頁，照實當成「被站方擋下」：停 30 分鐘起、連續被擋逐次加長（不換身分、不重試繞過），
    月營收照舊以官方 OpenAPI 為主。回 None＝被擋或冷卻中。"""
    block_cooldown.load(_MOPS_BLOCK, _MOPS_BLOCK_META)
    if time.time() < _MOPS_BLOCK["until"]:
        return None
    hdr = {"User-Agent": HEADERS["User-Agent"], "Accept": "text/html,*/*;q=0.5"}
    r = requests.get(url, headers=hdr, timeout=20, allow_redirects=False)
    head = r.content[:3000].decode("utf-8", "ignore")
    if r.status_code in (302, 303, 307, 403, 429) or "FOR SECURITY REASONS" in head or "因為安全性考量" in head:
        wait = block_cooldown.label(block_cooldown.hit(_MOPS_BLOCK, _MOPS_BLOCK_META))
        logger.warning(f"公開資訊觀測站回安全頁或拒絕（HTTP {r.status_code}），{wait}後再試；月營收以官方 OpenAPI 為準")
        try:
            from crawler import ledger
            ledger.diagnose("monthly_revenue", "mops", "blocked", sample=r.content[:2048], code=r.status_code,
                            ctype=r.headers.get("Content-Type"), detail=f"觀測站安全頁（不偽裝、不繞過，{wait}後再試）")
        except Exception:
            pass
        return None
    if r.status_code == 200:
        block_cooldown.clear(_MOPS_BLOCK, _MOPS_BLOCK_META)
    return r


def _fetch_mops_period(period_roc: str) -> Dict[str, Dict]:
    """從 MOPS 抓某一期（如 '11509'）全市場月營收；任何失敗回傳空 dict（OpenAPI 仍是主要來源）。"""
    roc, mm = int(period_roc[:-2]), int(period_roc[-2:])
    res = {}
    for market in ("sii", "otc"):
        try:
            url = _REV_HIST_URL_TMPL.format(market=market, roc_year=roc, month=mm)
            r = _mops_get(url)
            if r is None:
                break                      # 被站方擋下或冷卻中：這一輪不再打另一個市場
            if r.status_code != 200:
                logger.info(f"MOPS 月營收 {period_roc}/{market}: HTTP {r.status_code}（可能尚未產生）")
                continue
            for row in _parse_mops_full(r.content.decode("big5", errors="ignore")):
                row.update({"period": period_roc, "source": "mops_" + market, "sector_name": ""})
                res[row["code"]] = row
        except Exception as e:
            logger.warning(f"_fetch_mops_period {period_roc}/{market}: {e}")
    return res


_REV_LAST_KEY = "monthly_revenue_last"
_REV_SIDE_SRC = {"上市": ("twse_openapi", "mops_sii"), "上櫃": ("tpex_openapi", "mops_otc")}


def _revenue_keep(merged: Dict[str, Dict]) -> None:
    """兩個市場都抓成功的那份存進資料庫（內容沒變就不重寫），重啟後來源剛好全掛時讀回。"""
    sig = hash(json.dumps(merged, sort_keys=True, ensure_ascii=False, default=str))      # 1/2：存下的每一欄都算，官方只更正月增或累計也會更新
    if (_cache.get("monthly_revenue_kept") or {}).get("data") == sig:
        return
    try:
        from state_store import store
        if store.set_meta(_REV_LAST_KEY, merged) is not False:
            _cache_set("monthly_revenue_kept", sig)
    except Exception as e:
        logger.warning(f"月營收存檔失敗：{type(e).__name__}")


def _side_counts(rows) -> Dict[str, int]:
    """上市、上櫃各有幾檔。"""
    vs = [v.get("source") for v in rows.values() if isinstance(v, dict)] if isinstance(rows, dict) else []
    return {n: sum(s in srcs for s in vs) for n, srcs in _REV_SIDE_SRC.items()}


_REV_SHRINK = 0.9            # 這次拿到的檔數不到上一份完整資料的九成＝官方檔只回了一部分
_rev_short_tries = [0]       # 連續幾次只拿到一部分（前 3 次 2 分鐘後重試，之後照平常的間隔）


def _revenue_short(got: Dict[str, Dict], old: Dict[str, Dict]) -> Optional[List[str]]:
    """1/2：這次有回應、但檔數明顯比上一份完整資料少的市場。原本只要有回應就當成完整，還會蓋掉資料庫裡完整的那份。
    這裡只偵測；缺的股票由 _revenue_fill_short() 沿用上一份。"""
    base = dict(_rev_state.get("side_full") or {})
    if not base:
        base = _side_counts(old)
        if not any(base.values()):
            try:
                from state_store import store
                st, last = store.read_meta(_REV_LAST_KEY)
            except Exception as e:
                st, last = "error", type(e).__name__
            if st == "error":                     # 不知道完整時有幾檔：這次不判斷，也不覆蓋存檔
                logger.warning("月營收完整檔數讀取失敗，這次不更新存檔")
                return None
            base = _side_counts(last if isinstance(last, dict) else {})
        _rev_state["side_full"] = base
    now = _side_counts(got)
    return [n for n, k in now.items() if 0 < k < _REV_SHRINK * (base.get(n) or 0)]


def _revenue_last_good(sides, exp: str) -> Dict[str, Dict]:
    """存檔裡 sides 這幾個市場的官方月營收；只用最新應公布的一期與前一期，更早的不用。所屬月份保留原值。"""
    try:
        from state_store import store
        rows = store.get_meta(_REV_LAST_KEY) or {}
    except Exception as e:
        logger.warning(f"月營收讀回失敗：{type(e).__name__}")
        return {}
    srcs = {s for n in sides for s in _REV_SIDE_SRC[n]}
    lo = _period_int(_prev_period(exp))
    return {c: dict(v, stale=True) for c, v in (rows.items() if isinstance(rows, dict) else ())
            if isinstance(v, dict) and v.get("source") in srcs and _period_int(v.get("period")) >= lo}


def _revenue_fill_short(merged: Dict[str, Dict], old: Dict[str, Dict], short, exp: str) -> int:
    """2027-01-02（站主核准 OWNER-0102-REVFILL，掃描也會用到）：官方檔只回一部分時，缺的股票沿用上一份官方數字，
    標 stale、所屬月份照原值；只用最新應公布的一期與前一期。這次有拿到的一律以這次為準。回傳補了幾檔。"""
    if not short:
        return 0
    srcs, lo = {s for n in short for s in _REV_SIDE_SRC[n]}, _period_int(_prev_period(exp))
    have = {c: v for c, v in old.items() if c not in merged and isinstance(v, dict) and v.get("source") in srcs
            and _period_int(v.get("period")) >= lo}
    n = 0
    for c, v in _revenue_last_good(short, exp).items():        # 資料庫裡完整的那份；記憶體那份期別較新就用記憶體的
        if c not in merged and _period_int(v.get("period")) > _period_int((have.get(c) or {}).get("period")):
            have[c] = v
    for c, v in have.items():
        merged[c] = dict(v, stale=True)
        n += 1
    return n


def fetch_monthly_revenue_map(force: bool = False) -> Dict[str, Dict]:
    """回傳 {公司代號: {yoy_pct, mom_pct, period, source...}}，涵蓋上市+上櫃。
    任一來源失敗只影響該來源涵蓋的個股，不會讓另一邊也連帶失效。
    公告期（每月 1～15 日）快取 10 分鐘；官方 OpenAPI 尚未更新到最新一期時，用 MOPS 補上。"""
    if not force and _rev_cache_fresh():
        return _cache["monthly_revenue"]["data"]
    if not force and not _cache.get("monthly_revenue") and time.time() < _REV_FAIL_UNTIL[0]:
        return {}                  # ★ B4：剛剛全部抓失敗，2 分鐘內不重打（避免掃描中每次呼叫都等逾時）
    if not force and _cache.get("monthly_revenue"):
        # 過期但有舊資料：先回舊的（使用者不用等 10 幾秒），同時在背景更新（同時只會有一個）
        if _rev_bg_lock.acquire(blocking=False):
            def _bg():
                try:
                    fetch_monthly_revenue_map(force=True)
                except Exception as e:
                    logger.warning(f"月營收背景更新失敗: {e}")
                finally:
                    _rev_bg_lock.release()
            import threading as _th
            _th.Thread(target=_bg, daemon=True).start()
        return _cache["monthly_revenue"]["data"]
    # ★ 2026-11-29 資料源備援 B4：
    #   (1) 單邊失敗：失敗那一邊沿用舊快取裡同市場的資料（原本整份覆蓋，舊的上市或上櫃資料被丟掉），並短時間後重試；
    #   (2) 冷啟動且兩邊都失敗：改抓 MOPS（上市＋上櫃）當期與上一期；
    #   (3) 仍然抓不到：不把空資料存成「新鮮」快取（原本存最多 6 小時，期間硬過濾對所有訊號失效），2 分鐘後重試。
    old = (_cache.get("monthly_revenue") or {}).get("data") or {}
    twse = _fetch_twse_monthly_revenue()
    tpex = _fetch_tpex_monthly_revenue()
    merged, failed_sides = {}, []
    for rows, srcs, name in ((twse, ("twse_openapi", "mops_sii"), "上市"), (tpex, ("tpex_openapi", "mops_otc"), "上櫃")):
        if rows:
            merged.update(rows)
        else:
            failed_sides.append(name)
            merged.update({k: v for k, v in old.items() if v.get("source") in srcs})
    got = {**(twse or {}), **(tpex or {})}
    short = _revenue_short(got, old)
    exp = expected_revenue_period()
    filled = _revenue_fill_short(merged, old, short, exp)
    # 每月 1～15 日公司陸續公布，官方檔只列已公布的公司是正常的：完整的存檔照樣不覆蓋，但不算異常、不通知
    rolling = bool(short) and _taipei_now().day <= 15 and any(str(v.get("period")) == exp for v in got.values())
    # ★ 2026-12-03 資料來源稽核：冷啟動時只有一邊失敗（例如櫃買連不上），舊快取裡也沒有那一邊的資料 →
    # 原本 MOPS 備援只在「兩邊都失敗」才啟動，上櫃股整批變成「無資料」而被放行。改為失敗那一邊單獨向 MOPS 補。
    if merged and failed_sides:
        _side_src = {"上市": ("twse_openapi", "mops_sii"), "上櫃": ("tpex_openapi", "mops_otc")}
        _need = [n for n in failed_sides if not any(v.get("source") in _side_src[n] for v in merged.values())]
        if _need:
            _want = {"mops_sii" if n == "上市" else "mops_otc" for n in _need}
            _add = 0
            for per in (exp, _prev_period(exp)):
                for code, row in _fetch_mops_period(per).items():
                    if row.get("source") in _want and code not in merged and \
                            (row.get("yoy_pct") is not None or row.get("revenue") is not None):
                        merged[code] = row
                        _add += 1
            if _add:
                logger.warning(f"月營收：{'、'.join(_need)} OpenAPI 失敗且無舊資料，改由 MOPS 補上 {_add} 檔")
    if not merged:
        for per in (exp, _prev_period(exp)):
            for code, row in _fetch_mops_period(per).items():
                if code not in merged and (row.get("yoy_pct") is not None or row.get("revenue") is not None):
                    merged[code] = row
        if merged:
            logger.warning(f"月營收：證交所／櫃買 OpenAPI 皆失敗，改由 MOPS 取得 {len(merged)} 檔")
    # 12/30 斷線演練：剛重啟、官方與 MOPS 都抓不到時，讀回資料庫裡最近一次成功的官方月營收（同一期或前一期），
    # 本業衰退檢查才不會整批失效。只補還是空的那個市場，不蓋掉這次抓到的。
    lost = [n for n in failed_sides if not any(v.get("source") in _REV_SIDE_SRC[n] for v in merged.values())]
    if lost:
        back = _revenue_last_good(lost, exp)
        merged.update({c: v for c, v in back.items() if c not in merged})
        if back:
            logger.warning(f"月營收：{'、'.join(lost)} 來源都抓不到，沿用資料庫上一份（{len(back)} 檔，標原所屬月份）")
    # ★ 2026-12-03 DATA-1203-SCANFRESH (c)（使用者核准）：期別不倒退。MOPS 先補到的新一期，下次重抓時
    # 若 OpenAPI 還是舊一期（或 MOPS 這次沒抓到／已過 15 日不再補），原本會被舊一期蓋回。同一期以新抓的為準（更正）。
    _kept = 0
    for code, o in old.items():
        n = merged.get(code)
        if n is not None and _period_int(o.get("period")) > _period_int(n.get("period")):
            merged[code] = o
            _kept += 1
    if _kept:
        logger.info(f"月營收：{_kept} 檔保留較新一期（本次來源仍是舊一期）")
    n_exp = sum(1 for v in merged.values() if str(v.get("period")) == exp)
    added = 0
    # 公告期內，且最新一期家數明顯不足（OpenAPI 還沒更新完）才去補 MOPS
    if _taipei_now().day <= 15 and merged and n_exp < 0.9 * len(merged):
        for code, row in _fetch_mops_period(exp).items():
            cur = merged.get(code)
            if cur and str(cur.get("period")) == exp:
                continue
            if row.get("yoy_pct") is None and row.get("revenue") is None:
                continue
            if cur:
                row["sector_name"] = cur.get("sector_name", "")
                row["name"] = row.get("name") or cur.get("name", "")
            merged[code] = row
            added += 1
        if added:
            logger.info(f"月營收：OpenAPI 尚缺 {exp} 期，由 MOPS 補上 {added} 檔")
    # ★ 2026-11-29 資料源備援總檢查 A9：只在真的取得資料時更新狀態；失敗時保留上次成功的狀態並記錄錯誤，
    # 否則健檢與狀態頁會顯示「剛剛取得、0 檔」，與實際沿用的舊資料不符。
    if merged and not all(v.get("stale") for v in merged.values()):      # 全部是資料庫沿用的，不算「剛剛取得」
        _rev_state.update({"fetched_at": time.time(), "expected": exp,
                           "n_expected": sum(1 for v in merged.values() if str(v.get("period")) == exp),
                           "n_total": len(merged), "mops_added": added, "last_error": None, "short": [] if rolling else short or []})
    else:
        _rev_state.update({"last_error": time.time()})
    if not merged and _cache.get("monthly_revenue"):
        return _cache["monthly_revenue"]["data"]   # 兩邊都抓失敗：沿用舊資料，下次再試
    if not merged:
        _REV_FAIL_UNTIL[0] = time.time() + 120
        logger.error("月營收：所有來源皆失敗且無舊資料，本次基本面硬過濾無資料可用（2 分鐘後重試，不快取空結果）")
        return {}
    out = _cache_set("monthly_revenue", merged)
    _history_save("save_revenue", {c: v for c, v in merged.items() if not v.get("stale")})     # 1/2：沿用的舊資料不再寫回歷史，免得蓋掉官方更正
    if rolling:
        logger.info(f"月營收：{'、'.join(short)} 新一期陸續公布中，完整的上一份留著不覆蓋；還沒公布的 {filled} 檔沿用上一份（標原所屬月份）")
    elif short:
        _rev_short_tries[0] += 1
        if _rev_short_tries[0] <= 3:
            _cache["monthly_revenue"]["ts"] = time.time() - _rev_ttl() + 120
        logger.warning(f"月營收：{'、'.join(short)} 官方檔只回一部分（{_side_counts({**(twse or {}), **(tpex or {})})}，"
                       f"完整時 {_rev_state.get('side_full')}），完整的那一份留著不覆蓋；缺的 {filled} 檔沿用上一份（標原所屬月份）")
    elif not failed_sides and short is not None:
        _rev_short_tries[0] = 0
        _rev_state["side_full"] = _side_counts(merged)
        _revenue_keep(merged)
    if failed_sides:
        _cache["monthly_revenue"]["ts"] = time.time() - _rev_ttl() + 120     # 部分失敗：2 分鐘後就重試
        logger.warning(f"月營收：{'、'.join(failed_sides)} 來源本次失敗，沿用舊資料（2 分鐘後重試）")
    return out


def refresh_monthly_revenue() -> List[Dict]:
    """強制重抓並回傳『最新一期有變動』的公司清單（新公布，或期別往前進）。"""
    old = (_cache.get("monthly_revenue") or {}).get("data") or {}
    new = fetch_monthly_revenue_map(force=True)
    changed = []
    for code, v in new.items():
        o = old.get(code)
        if not o or str(v.get("period")) > str(o.get("period")):
            changed.append({"code": code, "name": v.get("name", ""), "period": v.get("period"),
                            "yoy_pct": v.get("yoy_pct"), "revenue": v.get("revenue"), "first": not o})
    if not old:
        return []   # 冷啟動第一次載入，不當作『新公布』
    return changed


def revenue_status(code: str = "") -> Dict:
    """給個股研究頁用：顯示這檔的營收是否已是最新一期、資料取得時間、法定公告期限。"""
    exp = expected_revenue_period()
    cur = (fetch_monthly_revenue_map().get(code) or {}) if code else {}
    have = str(cur.get("period") or "")
    n = _taipei_now()
    return {"expected_period": exp, "have_period": have or None, "is_latest": have >= exp if have else False,
            "fetched_at": _rev_state.get("fetched_at"), "n_expected": _rev_state.get("n_expected"),
            "n_total": _rev_state.get("n_total"), "mops_added": _rev_state.get("mops_added"),
            # ★ 2026-11-11 LIVE12：欄位語意易混（n_expected＝已公布本期家數=分子、n_total＝全市場總數=分母）。
            # 另給明確命名的別名，前端一律用此，避免再出現「1988/1849 已公布」這種分子分母顛倒、>100% 的顯示。
            "received_for_period": _rev_state.get("n_expected"),   # 已公布本期營收家數（分子）
            "universe_total": _rev_state.get("n_total"),           # 全市場有營收資料總家數（分母）
            "source": cur.get("source"), "in_window": n.day <= 15,
            "deadline": f"{n.year}/{n.month:02d}/10 前（公開發行公司法定申報截止日）" if n.day <= 15 else ""}


# ════════════════════════════════════════════════
# 月營收「歷史」資料（回測用，真實資料，不是模擬）
# ════════════════════════════════════════════════
# ★ 新增：2026-09-24——使用者明確要求「用真實資料回測，不要假數據」、
# 「能補的都補上」。fetch_monthly_revenue_map() 只能拿到「當下這個月」的
# 全市場快照（TWSE OpenAPI t187ap05_L 本身就沒有歷史查詢參數，已用WebFetch
# 實測 date= 參數完全沒作用），系統裡完全沒有歷史月營收時間序列可以回測。
#
# 查證後，MOPS 有另一組「歷史月營收彙總表」網頁（t21sc03，依年月分頁），
# 這是台股量化圈長期公開使用、多篇教學文件（finlab.tw等）都採用的官方歷史
# 資料來源，不是未授權爬蟲。本專案的 WebFetch 工具本身的 robots.txt 政策
# 擋掉了直接讀取，但這是 WebFetch 工具自己的限制，不代表 TWSE 伺服器拒絕
# 存取。★ 12/26 起改用 _mops_get()：誠實標示身分、正常驗證憑證；觀測站若回安全頁就照實當成被擋、
# 停 30 分鐘起、連續被擋逐次加長（最長 6 小時；12/27 站主決定 A4），不偽裝瀏覽器、不繞過（原本用 curl_cffi 偽裝瀏覽器 TLS 指紋，站主核准移除）。
# ★ 修正：2026-09-25——部署後實測回填15個月×2個市場全部回傳HTTP 404
# （production log 全部命中，不是「部分月份尚未公告」那種零星404，是
# 100%命中，代表網址本身就錯）。用WebFetch直接測試 mops.twse.com.tw
# 這個domain（新版MOPS）的t21路徑，2024/2025年份的月份一樣404，判斷
# domain本身錯誤；改用WebSearch交叉比對，找到多筆搜尋引擎確實索引到
# mopsov.twse.com.tw（「舊版」公開資訊觀測站）這個domain下同樣路徑的
# 真實存在頁面（包含精確比對過的113_1、114_11、115_4等年月，含sii跟
# otc兩個市場），確認這組歷史月營收彙總表其實是掛在舊版MOPS
# （mopsov.twse.com.tw）底下，不是新版（mops.twse.com.tw）——這是
# 先前查證時的判斷錯誤。mopsov.twse.com.tw本身會被WebFetch工具自己的
# robots.txt政策擋掉（見上方說明，這是WebFetch工具限制，不代表伺服器端
# 真的拒絕），所以沒辦法用WebFetch直接驗證回應內容，改成部署後直接用正式站
# 的實測（走完全不同的網路路徑）驗證是否真的能拿到資料。
_REV_HIST_URL_TMPL = "https://mopsov.twse.com.tw/nas/t21/{market}/t21sc03_{roc_year}_{month}_0.html"


class _RevenueTableParser(HTMLParser):
    """輕量 HTML 表格解析器（沒有另外引入 pandas/lxml/bs4，跟這個專案其他地方
    一樣只用標準庫＋requests），把頁面裡每個 <table> 拆成
    list[list[儲存格文字]]，交給下面 _parse_revenue_tables() 找欄位、抓資料。"""
    def __init__(self):
        super().__init__()
        self.tables: List[List[List[str]]] = []
        self._cur_table = None; self._cur_row = None
        self._cur_cell = None; self._in_cell = False

    def handle_starttag(self, tag, attrs):
        if tag == "table": self._cur_table = []
        elif tag == "tr": self._cur_row = []
        elif tag in ("td", "th"): self._in_cell = True; self._cur_cell = []

    def handle_endtag(self, tag):
        # ★ 修正：2026-09-25——見上方2026-09-25診斷紀錄：真實MOPS頁面偶爾有
        # 不成對的收尾標籤（例如多一個孤立的</td>，html.parser本身不會驗證
        # 標籤是否成對），導致這裡收到</td>時self._cur_cell其實已經是None
        # （不在任何<td>裡面），原本"".join(self._cur_cell)對None呼叫join
        # 直接丟TypeError("can only join an iterable")，被外層_parse_revenue_
        #_tables()的except吞掉變成「解析失敗」，白白浪費掉一個原本抓到34個
        # table、內容完全正常的頁面。這裡加防呆：cur_cell是None時就跳過，不
        # 讓一個不成對標籤拖垮整頁解析。
        if tag in ("td", "th"):
            if self._cur_row is not None and self._cur_cell is not None:
                self._cur_row.append("".join(self._cur_cell).strip())
            self._in_cell = False; self._cur_cell = None
        elif tag == "tr":
            if self._cur_table is not None and self._cur_row is not None:
                self._cur_table.append(self._cur_row)
            self._cur_row = None
        elif tag == "table":
            if self._cur_table is not None:
                self.tables.append(self._cur_table)
            self._cur_table = None

    def handle_data(self, data):
        if self._in_cell and self._cur_cell is not None:
            self._cur_cell.append(data)


def _parse_revenue_tables(html_text: str) -> List[Dict]:
    """在頁面所有 <table> 裡找出含「公司代號」跟「去年同月增減」欄位的表格
    （頁面通常按產業別分好幾個 table，每個都要抓），動態找欄位索引而不是寫死
    位置，避免欄位順序跟教學文章記錄的不完全一樣時整批解析失敗。"""
    parser = _RevenueTableParser()
    try:
        parser.feed(html_text)
    except Exception as e:
        logger.warning(f"_parse_revenue_tables: HTML解析失敗: {e}")
        return []
    results = []
    for table in parser.tables:
        idx_code = idx_yoy = idx_mom = None; header_idx = None
        for i, row in enumerate(table):
            joined = "".join(row)
            if "公司代號" in joined and "去年同月" in joined:
                header_idx = i
                for j, cell in enumerate(row):
                    if "公司代號" in cell and idx_code is None: idx_code = j
                    if "去年同月" in cell and "增減" in cell: idx_yoy = j
                    if "上月" in cell and "比較" in cell and "增減" in cell: idx_mom = j
                break
        if header_idx is None or idx_code is None or idx_yoy is None:
            continue
        for row in table[header_idx+1:]:
            if len(row) <= max(idx_code, idx_yoy): continue
            code = row[idx_code].strip()
            if not re.match(r"^\d{4,6}$", code): continue
            def _pf(s):
                s = (s or "").strip().replace(",", "").replace("%", "")
                if s in ("", "-", "--"): return None
                try: return float(s)
                except ValueError: return None
            yoy = _pf(row[idx_yoy])
            mom = _pf(row[idx_mom]) if idx_mom is not None and idx_mom < len(row) else None
            results.append({"code": code, "yoy_pct": yoy, "mom_pct": mom})
    return results


_rev_diag_logged = 0  # ★ 新增：2026-09-25——domain改對(mopsov)後不再404，但解析不到
# 任何資料列，需要一次性看清楚真實HTML長什麼樣才能修解析邏輯。只記錄前2次，
# 避免洗版log（15個月×2市場=30次呼叫，不需要每次都印）。

def fetch_historical_monthly_revenue_month(west_year: int, month: int, market: str) -> List[Dict]:
    """market: 'sii'(上市) 或 'otc'(上櫃)。回傳 [{ticker,period,yoy_pct,mom_pct,market}]，
    period 格式 'YYYY-MM'（西元年）。抓不到（尚未公告、格式解析不到、被擋）
    一律回傳空清單，優雅降級，不中斷整個回填流程。"""
    global _rev_diag_logged
    roc_year = west_year - 1911
    period = f"{west_year}-{month:02d}"
    url = _REV_HIST_URL_TMPL.format(market=market, roc_year=roc_year, month=month)
    try:
        r = _mops_get(url)
        if r is None:
            return []
        if r.status_code != 200:
            logger.warning(f"fetch_historical_monthly_revenue_month {period}/{market}: HTTP {r.status_code}")
            return []
        html_text = r.content.decode("big5", errors="ignore")
        rows = _parse_revenue_tables(html_text)
        if not rows:
            if _rev_diag_logged < 2:
                _rev_diag_logged += 1
                parser = _RevenueTableParser()
                try:
                    parser.feed(html_text)
                except Exception as e:
                    logger.warning(f"fetch_historical_monthly_revenue_month {period}/{market} 診斷: HTMLParser本身丟例外: {e}")
                has_code_kw = "公司代號" in html_text
                has_yoy_kw = "去年同月" in html_text
                idx = html_text.find("公司代號")
                snippet = html_text[max(0, idx-50):idx+300] if idx >= 0 else "(找不到「公司代號」這個關鍵字)"
                first_rows_preview = []
                for ti, table in enumerate(parser.tables[:5]):
                    first_rows_preview.append(f"table{ti}(共{len(table)}列): 第0列={table[0] if table else '(空)'}")
                logger.warning(
                    f"fetch_historical_monthly_revenue_month {period}/{market} 診斷: "
                    f"html長度={len(html_text)}，含「公司代號」={has_code_kw}，含「去年同月」={has_yoy_kw}，"
                    f"parser找到{len(parser.tables)}個table\n"
                    f"「公司代號」附近原文片段: {snippet!r}\n"
                    f"各table第0列預覽: {first_rows_preview}"
                )
            logger.warning(f"fetch_historical_monthly_revenue_month {period}/{market}: 頁面存在但解析不到任何資料列（可能是該月尚未公告或版面變動）")
            return []
        return [{"ticker": row["code"], "period": period, "yoy_pct": row["yoy_pct"],
                  "mom_pct": row["mom_pct"], "market": market} for row in rows]
    except Exception as e:
        logger.warning(f"fetch_historical_monthly_revenue_month {period}/{market}: {e}")
        return []


def backfill_monthly_revenue_history(months_back: int = 15, progress_cb=None) -> Dict:
    """把過去 months_back 個月（不含本月——本月營收這個時間點多半還沒公告齊全）
    的上市＋上櫃月營收歷史，回填進 state_store 的 monthly_revenue_history 表。
    有進度回呼可選（跟 app.py 其他長跑背景工作同一套模式），每個月份都先檢查
    是否已經回填過，重跑時會自動跳過，不用整批重抓。"""
    from state_store import store
    covered = set(store.get_monthly_revenue_periods_covered())
    from datetime import timezone as _tz, timedelta as _td
    today = datetime.now(_tz(_td(hours=8)))    # 12/16 系統審查：主機是 UTC，台北月初 00:00–08:00 會算成上個月
    y, m = today.year, today.month
    m -= 1
    if m == 0: y -= 1; m = 12
    months = []
    for _ in range(months_back):
        months.append((y, m))
        m -= 1
        if m == 0: y -= 1; m = 12
    total_units = len(months) * 2
    done = 0; total_rows = 0; fetched_periods = []; skipped_periods = []
    for (yy, mm) in months:
        period = f"{yy}-{mm:02d}"
        if period in covered:
            done += 2; skipped_periods.append(period)
            if progress_cb:
                try: progress_cb(done, total_units, f"[已回填,跳過] {period}")
                except Exception: pass
            continue
        rows = []
        for market in ("sii", "otc"):
            rows.extend(fetch_historical_monthly_revenue_month(yy, mm, market))
            done += 1
            if progress_cb:
                try: progress_cb(done, total_units, f"{period}/{market}")
                except Exception: pass
            time.sleep(1.5)
        if rows and store.upsert_monthly_revenue_history(rows) is False:
            logger.warning(f"backfill_monthly_revenue_history: {period} 寫入資料庫失敗，不計入已回填")
        elif rows:
            total_rows += len(rows); fetched_periods.append(period)
        else:
            logger.warning(f"backfill_monthly_revenue_history: {period} 上市+上櫃都抓不到資料")
    return {"months_attempted": len(months), "months_fetched": len(fetched_periods),
            "months_skipped_already_covered": len(skipped_periods),
            "total_rows_upserted": total_rows, "fetched_periods": fetched_periods,
            "skipped_periods": skipped_periods,
            "completed_at": datetime.now(timezone.utc).isoformat()}


# ★ 2026-12-03 STRAT-1203-FINGROWTH（使用者核准）：金融保險業的「營收」是含投資損益的淨收益，
# 月營收年增率不代表本業好壞（金控單月可因評價損益大幅正負擺盪），不拿來當硬性門檻、也不拿來評分。
# 判斷依據：官方產業別（證交所／櫃買「金融保險」類，代碼 17）；個別呼叫端拿不到產業別時，
# 改看官方季報分類（fh 金控、basi 銀行、ins 保險、bd 證券期貨）。
FIN_INDUSTRY_TYPES = ("fh", "basi", "ins", "bd")


def is_financial_sector(sector) -> bool:
    s = str(sector or "")
    return ("金融" in s) or ("保險" in s)


def _fin_not_applicable() -> Dict:
    return {"blocked": False, "reason": None, "yoy_pct": None, "data_missing": False,
            "not_applicable": True,
            "note": "金融保險業月營收含投資損益、波動大，不適用月營收門檻"}


# ★ 2026-12-20（外部審查 S12）月營收資訊時點規則：證交所規定每月 10 日前公告上月營收，以法定期限為準——
# 次月 10 日（含）起才可用。資料表 monthly_revenue_history 沒有實際公布日欄位（updated_at 是回填時間，
# 不是公告時間），所以一律用法定期限；回測以「決策日＝訊號日收盤後」查詢（見 backtester）。
REVENUE_ASOF_RULE_VERSION = "rev-statutory-10th-2026-12-20"


def revenue_max_period_asof(decision_date) -> Optional[str]:
    """決策日（YYYY-MM-DD）當天收盤後依法定期限已可用的最新月營收期別（YYYY-MM）；日期無法解析回 None。
    10 日（含）之後 → 上個月；10 日之前 → 上上個月。"""
    try:
        d = datetime.strptime(str(decision_date), "%Y-%m-%d")
    except Exception:
        return None
    y, m = d.year, d.month - (1 if d.day >= 10 else 2)
    while m <= 0:
        m += 12; y -= 1
    return f"{y}-{m:02d}"


def check_fundamental_hard_filter_asof(code: str, asof_date: str, sector: Optional[str] = None) -> Dict:
    """回測專用的「事後」point-in-time 查詢版本，跟 check_fundamental_hard_filter()
    的差別：不是查「現在最新一期」，而是查「asof_date 這一天，系統實際上應該
    已經看得到的最新一期月營收」，避免用未來才會公告的資料回頭作弊（look-ahead
    bias）。月營收官方公告截止日通常落在次月10日前後，所以這裡用一個保守的
    申報時間差規則：asof_date 若是當月10號（含）之後，視為「上個月」已公告；
    10號之前，保守退一步視為「上上個月」才確定已公告齊全。"""
    if is_financial_sector(sector):
        return _fin_not_applicable()
    from state_store import store
    max_period = revenue_max_period_asof(asof_date)
    if max_period is None:
        return {"blocked": False, "reason": None, "yoy_pct": None}
    info = store.get_revenue_asof(code, max_period)
    _pt = {"asof_max_period": max_period, "asof_rule": REVENUE_ASOF_RULE_VERSION}
    if not info or info.get("yoy_pct") is None:
        return {"blocked": False, "reason": None, "yoy_pct": None, "data_missing": True, **_pt}
    yoy = info["yoy_pct"]
    _pt["period"] = info.get("period")
    if yoy <= REVENUE_YOY_HARD_FLOOR:
        return {"blocked": True, "yoy_pct": yoy, "data_missing": False, **_pt,
                "reason": f"月營收年增率 {yoy:+.1f}%（{info.get('period','')}，回測asof查詢），本業明顯衰退，不列入波段候選"}
    return {"blocked": False, "reason": None, "yoy_pct": yoy, "data_missing": False, **_pt}


# ★ 新增：2026-09-24——硬性過濾門檻。營收年增率 <= -30% 代表本業明顯衰退，
# 不管技術面分數多高，都不該被當成「波段做多」的候選——技術面的量價訊號
# 可能只是短線反彈/軋空，不是基本面轉強。門檻刻意保守（-30%是相當嚴重的
# 衰退，不是「小幅衰退」就排除），避免誤殺太多原本合理的訊號；之後有更多
# 實際結算資料，可以再依實際勝率差異調整這個數字。
REVENUE_YOY_HARD_FLOOR = -30.0


# ★ 修正：2026-09-28——把這個「找不到資料一律不擋」的 fail-open 設計貼給
# ChatGPT／Perplexity 審查，兩邊都把它列為目前系統優先級最高的風險項目之一：
# fail-open 本身的方向（資料源故障時不要錯殺）沒有錯，但原本的回傳值讓
# 「查過、確認乾淨」跟「根本沒查到」在下游（scanner.py／Telegram推播）完全
# 無法分辨——兩者都是 blocked=False，一檔真正該被排除的地雷股，如果剛好那天
# 資料源抓不到它的月營收，會跟一檔「月營收年增率經過確認是+20%」的健康股票
# 顯示得一模一樣，使用者拿到訊號時完全看不出這檔其實沒有被基本面把關過。
# 這裡新增 data_missing 欄位，不改變「不擋」這個行為本身（仍然是 fail-open，
# 不是改成 fail-closed 誤殺資料源故障的正常股票），但讓下游可以把「沒查到」
# 明確標示出來，而不是讓它悄悄跟「查過沒事」變成同一種外觀。
def check_fundamental_hard_filter(code: str, revenue_map: Optional[Dict] = None,
                                  sector: Optional[str] = None) -> Dict:
    """回傳 {"blocked": bool, "reason": str|None, "yoy_pct": float|None, "data_missing": bool}。
    找不到資料（新股、資料源當天失敗等）一律不擋，「不知道」不等於「有問題」，
    跟這個專案其他過濾邏輯（sector/相關性群組）的既有原則一致——但會用
    data_missing=True 明確標示「這筆沒有真的被檢查過」，避免跟「檢查過確認
    正常」的情況混在一起、讓使用者誤以為所有訊號都經過月營收把關。
    金融保險業（sector 含「金融／保險」）回傳 not_applicable=True、不擋（STRAT-1203-FINGROWTH）。"""
    if is_financial_sector(sector):
        return _fin_not_applicable()
    revenue_map = revenue_map if revenue_map is not None else fetch_monthly_revenue_map()
    info = revenue_map.get(code)
    if not info or info.get("yoy_pct") is None:
        return {"blocked": False, "reason": None, "yoy_pct": None, "data_missing": True}
    yoy = info["yoy_pct"]
    if yoy <= REVENUE_YOY_HARD_FLOOR:
        return {"blocked": True, "yoy_pct": yoy, "data_missing": False,
                "reason": f"月營收年增率 {yoy:+.1f}%（{info.get('period','')}），本業明顯衰退，不列入波段候選"}
    return {"blocked": False, "reason": None, "yoy_pct": yoy, "data_missing": False}


# ── TODO（使用者已表示之後再評估，先不做）──
# 重大訊息公告（地雷公告：跳票、重整、下市、財報重編等）目前沒有可靠、
# 低成本的結構化資料源可以直接判斷「這則公告是不是地雷」，需要文字分類/NLP，
# 準確度沒有把握前，貿然接上去可能誤殺正常公告、或漏掉真正的地雷，比不做
# 更危險。若之後要做，建議先串接公開資訊觀測站(MOPS)重大訊息查詢 API，
# 並且先用歷史地雷股名單驗證分類準確度，而不是直接上線影響訊號產生。


# ════════════════════════════════════════════════
# 估值面（本益比/股價淨值比/殖利率）
# ════════════════════════════════════════════════
# ★ 新增：2026-09-27——使用者要求補上「估值面(本益比/股價淨值比/殖利率) +
# 獲利品質」。估值面這塊直接有官方 OpenAPI 逐股資料，兩個市場都已實測確認
# 欄位名稱（見 app.py /api/diagnostics/probe_openapi 的探測記錄）：
#   TWSE: openapi.twse.com.tw/v1/exchangeReport/BWIBBU_ALL
#         欄位（英文）：Code, Name, PEratio, DividendYield, PBratio
#   TPEx: www.tpex.org.tw/openapi/v1/tpex_mainboard_peratio_analysis
#         欄位（英文）：SecuritiesCompanyCode, CompanyName, PriceEarningRatio,
#         DividendPerShare, YieldRatio, PriceBookRatio
# 「獲利品質」（毛利率/營益率趨勢）需要季報財務資料，欄位/計算方式跟月營收
# 硬性過濾不是同一個等級的資料源穩定度，先不在這次一起做，留在下面
# fetch_valuation_map() 之後單獨評估（見檔案最後的 TODO）。
def _f(v) -> Optional[float]:
    """安全轉 float：空字串/None/千分位逗號一律轉成 None，不是 0——
    「沒有資料」跟「真的是0」是兩回事，跟這個檔案其他地方的既有原則一致。"""
    if v is None or v == "":
        return None
    try:
        return float(str(v).replace(",", ""))
    except (TypeError, ValueError):
        return None


def _fz(v) -> Optional[float]:
    """證交所網站報表的數字：0 一律當成空值。OpenAPI 同一份資料把 0 留空（2026-12-03 實測 MI_MARGN
    7,444 個空格、0 個 "0"；BWIBBU 殖利率 0 也是空），兩個來源換用時評分輸入才會一模一樣。"""
    x = _f(v)
    return None if x == 0 else x


def yield_shown(v: Optional[Dict]) -> Optional[float]:
    """畫面用的殖利率：官方明寫 0.00（未配息）回 0；官方留空才是 None。評分、掃描照舊讀 yield_pct，不受影響。"""
    v = v or {}
    y = v.get("yield_pct")
    return 0.0 if y is None and v.get("no_dividend") else y


def _val_date(v) -> Optional[str]:
    """官方 OpenAPI 的資料日（民國 1151204 或西元 20261204）→ 2026-12-04；欄位沒有或格式不對回 None（不猜）。
    12/06 UI5：只給畫面標示估值資料日用，不參與任何計算。"""
    t = str(v or "").strip().replace("/", "").replace("-", "")
    if not t.isdigit():
        return None
    if len(t) == 7:
        t = str(int(t[:3]) + 1911) + t[3:]
    if len(t) != 8:
        return None
    try:
        _dt.strptime(t, "%Y%m%d")
    except ValueError:
        return None
    return f"{t[:4]}-{t[4:6]}-{t[6:]}"


def _twse_web_days(n: int = 2) -> List[str]:
    """要向證交所網站查的日期：最近 n 個交易日（YYYYMMDD，台北時間，新到舊）。
    ★ 2026-12-27：原本只跳週末，12/25 休市後會去問 12/25 的報表；改用同一份官方休市判斷。"""
    try:
        import data_fetcher
        return data_fetcher.recent_open_days(n, _taipei_now())
    except Exception as e:
        logger.warning(f"_twse_web_days: {type(e).__name__}，改用平日")
    d = _taipei_now()
    out = []
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.strftime("%Y%m%d"))
        d -= _td(days=1)
    return out


def _twse_web_table(url_tmpl: str, fields: List[str], label: str):
    """依序查今天、上一個平日的證交所網站報表，回傳 (日期, 資料列)；都沒有（尚未公布、假日、欄位不符、
    連線失敗）回 (None, None)，呼叫端改用 OpenAPI。主站失敗自動改備用主機（twse_http）。"""
    import twse_http
    for ymd in _twse_web_days():
        try:
            r = twse_http.get(url_tmpl.format(d=ymd), headers=HEADERS, timeout=15)
            if r.status_code != 200:
                logger.info(f"{label} 網站版 {ymd}: HTTP {r.status_code}")
                return None, None
            j = r.json()
            if j.get("stat") != "OK" or str(j.get("date") or "") != ymd:
                continue                       # 這天還沒公布或不是交易日 → 再查前一個平日
            tables = j.get("tables") or [j]
            t = next((t for t in tables if t.get("fields") == fields), None)
            if not t or not t.get("data"):
                logger.warning(f"{label} 網站版 {ymd}: 欄位與預期不符，改用 OpenAPI")
                return None, None
            return ymd, t["data"]
        except Exception as e:
            logger.warning(f"{label} 網站版 {ymd}: {type(e).__name__} {str(e)[:80]}")
            return None, None
    return None, None


_TWSE_WEB_VAL_URL = "https://www.twse.com.tw/rwd/zh/afterTrading/BWIBBU_d?date={d}&selectType=ALL&response=json"
_TWSE_WEB_VAL_FIELDS = ["證券代號", "證券名稱", "收盤價", "殖利率(%)", "股利年度", "本益比", "股價淨值比", "財報年/季"]


def _val_quarter(v) -> Optional[str]:
    """估值表的「財報年/季」（115/3）→ 2026Q3；看不懂回 None。"""
    m = re.fullmatch(r"\s*(\d{2,3})\s*/\s*([1-4])\s*", str(v or ""))
    return f"{int(m[1]) + 1911}Q{m[2]}" if m else None


def valuation_rows(ymd: str, rows: List[list]) -> Dict[str, Dict]:
    """BWIBBU_d 的資料列 → {代號: 估值}。每日抓取與缺漏補抓（gap_repair）共用。"""
    result = {}
    for row in rows:
        if len(row) < 7:
            continue
        code = str(row[0]).strip()
        if code:
            result[code] = {"pe": _fz(row[5]), "yield_pct": _fz(row[3]), "pb": _fz(row[6]), "source": "twse_web",
                            "no_dividend": _f(row[3]) == 0,        # 官方明寫 0.00＝未配息；只給畫面用，評分照舊讀 yield_pct
                            "close": _fz(row[2]), "fin_q": _val_quarter(row[7]) if len(row) > 7 else None,   # 12/28：核對淨值比用（畫面、評分都不讀）
                            "date": f"{ymd[:4]}-{ymd[4:6]}-{ymd[6:8]}"}   # 12/06 UI5：資料日（畫面標示用，不影響評分）
    return result


def _fetch_twse_valuation_web() -> Dict[str, Dict]:
    """上市本益比／殖利率／股價淨值比（證交所網站 BWIBBU_d，當天收盤後即公布；OpenAPI 要到隔天清晨約 05:20 才更新）。"""
    ymd, rows = _twse_web_table(_TWSE_WEB_VAL_URL, _TWSE_WEB_VAL_FIELDS, "估值（上市）")
    if not rows:
        return {}
    result = valuation_rows(ymd, rows)
    logger.info(f"估值面（上市，網站版 {ymd}）：{len(result)} 檔")
    return result


def _fetch_twse_valuation() -> Dict[str, Dict]:
    """上市個股本益比/殖利率/股價淨值比，TWSE OpenAPI（依代碼查詢，全市場一次回傳）。"""
    url = "https://openapi.twse.com.tw/v1/exchangeReport/BWIBBU_ALL"
    try:
        r = source_client.get(url, headers=HEADERS, timeout=15, share=60)
        if r.status_code != 200:
            logger.warning(f"_fetch_twse_valuation: HTTP {r.status_code}")
            return {}
        result = {}
        for row in r.json():
            code = (row.get("Code") or "").strip()
            if not code:
                continue
            result[code] = {
                "pe": _f(row.get("PEratio")),
                "yield_pct": _f(row.get("DividendYield")),
                "pb": _f(row.get("PBratio")),
                "source": "twse_openapi",
                "date": _val_date(row.get("Date")),
            }
        logger.info(f"估值面（上市）：{len(result)} 檔")
        return result
    except Exception as e:
        logger.warning(f"_fetch_twse_valuation: {e}")
        return {}


def _fetch_tpex_valuation(share: float = 60) -> Dict[str, Dict]:
    """上櫃個股本益比/殖利率/股價淨值比，TPEx OpenAPI。share=0：不用 60 秒內共用的那一份，重新問一次。"""
    url = "https://www.tpex.org.tw/openapi/v1/tpex_mainboard_peratio_analysis"
    try:
        r = source_client.twice(lambda: source_client.get(url, headers=HEADERS, timeout=15, share=share), url)
        if r.status_code != 200:
            logger.warning(f"_fetch_tpex_valuation: HTTP {r.status_code}")
            return {}
        result = {}
        for row in r.json():
            code = (row.get("SecuritiesCompanyCode") or "").strip()
            if not code:
                continue
            result[code] = {
                "pe": _f(row.get("PriceEarningRatio")),
                "yield_pct": _f(row.get("YieldRatio")),
                "pb": _f(row.get("PriceBookRatio")),
                "source": "tpex_openapi",
                "date": _val_date(row.get("Date")),
            }
        logger.info(f"估值面（上櫃）：{len(result)} 檔")
        return result
    except Exception as e:
        logger.warning(f"_fetch_tpex_valuation: {e}")
        return {}


def fetch_valuation_map() -> Dict[str, Dict]:
    """回傳 {代號: {pe, yield_pct, pb, source}}，涵蓋上市+上櫃。任一來源失敗
    只影響該來源涵蓋的個股（優雅降級，跟 fetch_monthly_revenue_map() 同一個
    設計原則），快取沿用本檔案模組層級的 _cache（12小時，估值資料一天更新
    一次已經足夠即時）。"""
    return _valuation_entry()["data"]


def fetch_valuation_map_status():
    """12/06：(估值表, 這份表抓取時失敗的市場清單)。兩者出自同一個快取項目，並行刷新時不會錯配。"""
    e = _valuation_entry()
    return e["data"], list(e.get("failed") or [])


def valuation_value_ok(field, x, yield_cap=None) -> bool:
    """估值欄位是否為有效值（取數層與雷達共用同一套判斷，UI5 第 4 輪審查）：
    非數字、NaN、無限大都不算；本益比、淨值比要 > 0（0 或負＝無資料）；殖利率要 >= 0（0＝未配息）。
    yield_cap：給了就把超過上限的殖利率（待核對的異常值）也當成不能用。"""
    if isinstance(x, bool):
        return False
    try:
        x = float(x) if x not in (None, "", "-") else None
    except Exception:
        return False
    if x is None or not math.isfinite(x):
        return False
    if field == "yield_pct":
        return x >= 0 and (yield_cap is None or x <= yield_cap)
    return x > 0


def _valuation_has_values(rows) -> bool:
    """這批估值可以用：至少一檔有有效的本益比（判斷見 valuation_value_ok）。
    只有淨值比、或本益比整欄空，都算這批抓壞了——掃描計分會把本益比空當成近四季虧損，
    不能讓整個市場因為一次抓壞而被當成虧損（UI5 第 4 輪 Claude 複審）。
    殖利率整欄空不在這裡判失敗（避免單一欄位格式變動就讓整個市場停用估值），由雷達逐欄位標示缺漏。"""
    return any(valuation_value_ok("pe", (v or {}).get("pe")) for v in (rows or {}).values())


_VAL_LAST_KEY, _VAL_LAST_DAYS = "valuation_last:", 5         # 每個市場一份；最多沿用 5 個交易日前的估值
_PQ_LAST_DAYS = 14                                            # 財報比率一季才變一次；超過 14 天沒有成功抓過就不沿用


def _trading_days_ago(n: int) -> str:
    """今天往前第 n 個交易日（YYYY-MM-DD）。"""
    import freshness
    d = _taipei_now().replace(hour=12, minute=0, second=0, microsecond=0, tzinfo=None)
    for _ in range(60):
        if n <= 0:
            break
        d -= _td(days=1)
        n -= bool(freshness.is_trading_day(d))
    return d.strftime("%Y-%m-%d")


def _valuation_keep(name: str, rows: Dict[str, Dict]) -> None:
    """這個市場抓成功的估值存一份進資料庫（內容沒變不重寫），重啟後來源剛好全掛時讀回。明顯只有一部分的不蓋掉較完整的一份。"""
    sig = hash(frozenset((c, v.get("pe"), v.get("pb"), v.get("yield_pct"), v.get("date")) for c, v in rows.items()))
    if (_cache.get("valuation_kept:" + name) or {}).get("data") == sig:
        return
    try:
        from state_store import store
        st, had = store.read_meta(_VAL_LAST_KEY + name)
        if st == "error" or (isinstance(had, dict) and len(rows) < len(had) / 2 and _valuation_recent(had)):
            return
        if store.set_meta(_VAL_LAST_KEY + name, rows) is not False:
            _cache_set("valuation_kept:" + name, sig)
    except Exception as e:
        logger.warning(f"估值存檔失敗：{type(e).__name__}")


def _valuation_recent(rows) -> Dict[str, Dict]:
    lo = _trading_days_ago(_VAL_LAST_DAYS)
    return {c: v for c, v in (rows.items() if isinstance(rows, dict) else ()) if isinstance(v, dict) and str(v.get("date") or "") >= lo}


def _valuation_last_good(name: str) -> Dict[str, Dict]:
    """資料庫裡這個市場上一份官方估值，保留原本的資料日期；超過 5 個交易日或沒有日期的不用。"""
    try:
        from state_store import store
        return {c: dict(v, stale=True) for c, v in _valuation_recent(store.get_meta(_VAL_LAST_KEY + name)).items()}
    except Exception as e:
        logger.warning(f"估值讀回失敗：{type(e).__name__}")
        return {}


_VAL_SHRINK = 0.9            # 這次拿到的檔數不到上一份完整資料的九成＝官方檔只回了一部分（和月營收同一個標準）


def _valuation_stored(name: str, mem: Dict[str, Dict] = None) -> Dict[str, Dict]:
    """這個市場 5 個交易日內的完整估值：存檔那份；資料庫讀不到就用手上那份（mem）。都沒有回空（＝無從判斷是否缺檔，照原本的做法）。"""
    try:
        from state_store import store
        st, had = store.read_meta(_VAL_LAST_KEY + name)
        return _valuation_recent(had) if st == "ok" else (mem or {}) if st == "error" else {}
    except Exception as e:
        logger.warning(f"估值完整檔數讀取失敗：{type(e).__name__}")
        return mem or {}


def _valuation_is_short(rows: Dict[str, Dict], full: Dict[str, Dict]) -> bool:
    """最新一天的檔數不到完整那份的九成。完整那份超過 5 個交易日沒更新就不再比，官方真的變少時會自動接受。"""
    def newest(m):
        days = [str(v.get("date") or "") for v in m.values()]
        return days.count(max(days)) if days else 0
    return bool(rows) and newest(rows) < _VAL_SHRINK * newest(full)


def _valuation_complete(name: str, rows: Dict[str, Dict], old: Dict[str, Dict]):
    """2027-01-02（站主核准 OWNER-0102-VALFILL，掃描也會用到）：官方檔只回一部分時，先再問一次官方、
    上市另用證交所 OpenAPI 補；還缺的股票才沿用上一份官方數字（標 stale、資料日照原值、最多 5 個交易日前）。
    這次拿到的一律以這次為準；來源正常時原封不動。回傳 (這個市場的估值, 是否仍不完整)。"""
    srcs = _VAL_MARKET["TSE" if name == "上市" else "OTC"]
    mem = {c: v for c, v in _valuation_recent(old).items() if v.get("source") in srcs}
    full = _valuation_stored(name, mem)
    if not _valuation_is_short(rows, full):
        return rows, False
    first, rows = len(rows), dict(rows)
    asks = (_fetch_twse_valuation_web, _fetch_twse_valuation) if name == "上市" else (lambda: _fetch_tpex_valuation(share=0),)
    for ask in asks:
        more = ask()
        if _valuation_has_values(more):
            for c, v in more.items():
                if c not in rows or str(v.get("date") or "") > str(rows[c].get("date") or ""):
                    rows[c] = v
        if not _valuation_is_short(rows, full):
            logger.warning(f"估值（{name}）：官方檔第一次只回 {first} 檔，補問後 {len(rows)} 檔（完整時 {len(full)} 檔）")
            break
    asked, short = len(rows), _valuation_is_short(rows, full)
    day = lambda v: str(v.get("date") or "")
    last = max(map(day, rows.values()))
    for c in set(rows) | (set(full) | set(mem) if short else set()):      # 另一個官方來源可能還沒換日：不是最新一天的，取手上最新的那份並標舊
        v = rows.get(c)
        if v is None or day(v) < last:
            v = max((x for x in (v, full.get(c), mem.get(c)) if x), key=day)
            rows[c] = dict(v, stale=True) if day(v) < last else v
    if not short:
        return rows, False
    logger.warning(f"估值（{name}）：官方檔只回一部分（第一次 {first} 檔、補問後 {asked} 檔，完整時 {len(full)} 檔），"
                   f"其餘 {len(rows) - asked} 檔沿用上一份並標原資料日（2 分鐘後再問）")
    return rows, True


_VAL_MARKET = {"TSE": ("twse_web", "twse_openapi"), "OTC": ("tpex_openapi",)}


def valuation_date(market: str) -> Optional[str]:
    """手上那份估值的資料日（單一市場）；沒有回 None。只讀記憶體。"""
    rows = ((_cache.get("valuation_map") or {}).get("data") or {}).values()
    return next((v.get("date") for v in rows if v.get("source") in _VAL_MARKET[market] and v.get("date")), None)


def refresh_valuation(market: str) -> Optional[str]:
    """公布巡查用（12/31）：官方已換日而手上還是前一天時，只換這個市場；拿到的不比手上新、或內容不完整就不動。
    取得方式、檢查與欄位都和 _valuation_entry 相同，另一個市場與快取期限不變。"""
    if not (_cache.get("valuation_map") or {}).get("data"):
        _valuation_entry()
        return valuation_date(market)
    rows = _fetch_twse_valuation_web() if market == "TSE" else _fetch_tpex_valuation()
    new, have = next((v.get("date") for v in rows.values() if v.get("date")), None), valuation_date(market)
    if not _valuation_has_values(rows) or not new or have and new <= have:
        return have
    name = "上市" if market == "TSE" else "上櫃"
    mem = {c: v for c, v in _valuation_recent(_cache["valuation_map"]["data"]).items() if v.get("source") in _VAL_MARKET[market]}
    if _valuation_is_short(rows, _valuation_stored(name, mem)):      # 1/2：只回一部分：手上完整的那份先不換，下一輪巡查再問
        logger.warning(f"估值（{name}）{new}：官方檔只回 {len(rows)} 檔，先不換，下一輪再問")
        return have
    _history_save("save_valuation", market, rows)
    _valuation_keep(name, rows)
    ent = _cache["valuation_map"]
    keep = {k: v for k, v in (ent.get("data") or {}).items() if v.get("source") not in _VAL_MARKET[market]}
    _cache["valuation_map"] = {**ent, "data": {**keep, **rows}, "failed": [x for x in ent.get("failed") or [] if x != name]}
    return new


def _valuation_entry() -> Dict:
    ttl = _TTL_OVERRIDE.get("valuation_map", _CACHE_TTL_SEC)
    e = _cache.get("valuation_map")
    if e and time.time() - e["ts"] < ttl and e.get("data"):
        return e
    # 12/30 斷線演練：兩個市場都抓不到時原本沒有記下失敗，掃描會對每檔候選各重抓一次（40 檔 122 次請求）。
    # 沒有任何資料可用時，2 分鐘內直接回同一個失敗結果；時間到了照常重抓。
    bad = _cache.get("valuation_map_fail")
    if bad and 0 <= time.time() - bad["ts"] < _PARTIAL_RETRY_SEC and not (e or {}).get("data"):
        return {"data": {}, "failed": list(bad["failed"])}
    # ★ 2026-12-03 DATA-1203-SCANFRESH (b)（使用者核准）：上市先用網站版當天資料，沒有才用 OpenAPI；
    # 快取 1 小時。單一市場失敗時，那個市場沿用上次的值（本益比一天內變動小），2 分鐘後重試，不再把缺一邊的表快取 12 小時。
    old = (e or {}).get("data") or {}
    tw = _fetch_twse_valuation_web()
    if not _valuation_has_values(tw):      # 網站版本益比整欄沒有有效值（例如只有代號與日期）也改用 OpenAPI（UI5 第 3、4 輪審查）
        tw = _fetch_twse_valuation()
    tp = _fetch_tpex_valuation()
    merged, failed = {}, []
    for rows, srcs, name in ((tw, ("twse_web", "twse_openapi"), "上市"), (tp, ("tpex_openapi",), "上櫃")):
        if _valuation_has_values(rows):     # 本益比整欄空＝這個市場失敗：沿用上次的值、2 分鐘後重試，不快取 1 小時
            rows, short = _valuation_complete(name, rows, old)
            _history_save("save_valuation", "TSE" if name == "上市" else "OTC", {c: v for c, v in rows.items() if not v.get("stale")})
            merged.update(rows)
            if short:
                failed.append(name)         # 仍不完整：照「這個市場沿用舊值」標示，2 分鐘後重試；不存檔，完整的那份留著
            else:
                _valuation_keep(name, rows)
        else:
            failed.append(name)
            merged.update({k: v for k, v in old.items() if v.get("source") in srcs} or _valuation_last_good(name))
    if not merged:
        _cache["valuation_map_fail"] = {"ts": time.time(), "failed": failed}
        logger.warning("估值：上市、上櫃都抓取失敗，也沒有可用的上一份（2 分鐘後重試）")
        return {"data": {}, "failed": failed}
    _cache.pop("valuation_map_fail", None)
    ts = time.time()
    if failed:
        ts = ts - _TTL_OVERRIDE["valuation_map"] + _PARTIAL_RETRY_SEC
        logger.warning(f"估值：{'、'.join(failed)} 本次抓取失敗或不完整，缺的沿用上次的值（2 分鐘後重試）")
    ent = {"data": merged, "ts": ts, "failed": failed}     # 資料與失敗市場一次寫入同一個項目
    _cache["valuation_map"] = ent
    return ent


# ════════════════════════════════════════════════
# 融資融券餘額（籌碼面風險：個股層級）
# ════════════════════════════════════════════════
# ★ 新增：2026-09-27——使用者要求補上「融券餘額 + 當沖比例（籌碼面風險）」。
# 個股融資融券餘額兩個市場都已實測確認欄位名稱：
#   TWSE: openapi.twse.com.tw/v1/exchangeReport/MI_MARGN（中文欄位）
#         股票代號/股票名稱/融資今日餘額/融資限額/融券今日餘額/融券前日餘額/
#         融券限額/資券互抵/註記 等
#   TPEx: www.tpex.org.tw/openapi/v1/tpex_mainboard_margin_balance（英文欄位）
#         SecuritiesCompanyCode/CompanyName/MarginPurchaseBalance/
#         MarginPurchaseQuota/ShortSaleBalance/ShortSaleBalancePreviousDay/
#         ShortSaleQuota 等
# 「當沖比例」目前只確認到市場層級的彙總資料可用（TPEx
# tpex_intraday_trading_statistics：全市場當沖成交值占大盤比重），TWSE
# 對應的 exchangeReport/TWTB4U 官方 OpenAPI 實測只有「當日可當沖標的清單」
# 四個欄位（Date/Code/Name/Suspension），沒有個股當沖比重數字；TWSE 個股
# 層級的當沖比重目前沒找到官方 OpenAPI 資料源（見檔案最後 TODO），所以這裡
# 先做「個股融券餘額」這個確定可拿到的籌碼面風險訊號，當沖比例先只做
# TPEx 市場層級的 overlay，個股層級當沖比重留待之後找到資料源再補。
def _fetch_twse_margin_short() -> Dict[str, Dict]:
    """上市個股融資融券餘額，TWSE OpenAPI。"""
    url = "https://openapi.twse.com.tw/v1/exchangeReport/MI_MARGN"
    try:
        r = source_client.get(url, headers=HEADERS, timeout=15, share=60)
        if r.status_code != 200:
            logger.warning(f"_fetch_twse_margin_short: HTTP {r.status_code}")
            return {}
        result = {}
        for row in r.json():
            code = (row.get("股票代號") or "").strip()
            if not code:
                continue
            short_today = _f(row.get("融券今日餘額"))
            short_prev  = _f(row.get("融券前日餘額"))
            short_quota = _f(row.get("融券限額"))
            result[code] = {
                "short_balance": short_today,
                "short_balance_chg": (short_today - short_prev)
                                      if (short_today is not None and short_prev is not None) else None,
                "short_utilization_pct": round(short_today / short_quota * 100, 2)
                                          if (short_today and short_quota) else None,
                "margin_balance": _f(row.get("融資今日餘額")),
                "margin_quota": _f(row.get("融資限額")),
                "offsetting": _f(row.get("資券互抵")),
                "source": "twse_openapi",
            }
        logger.info(f"融資融券餘額（上市）：{len(result)} 檔")
        return result
    except Exception as e:
        logger.warning(f"_fetch_twse_margin_short: {e}")
        return {}


_TWSE_WEB_MARGIN_URL = "https://www.twse.com.tw/exchangeReport/MI_MARGN?response=json&date={d}&selectType=ALL"
_TWSE_WEB_MARGIN_FIELDS = ["代號", "名稱", "買進", "賣出", "現金償還", "前日餘額", "今日餘額", "次一營業日限額",
                           "買進", "賣出", "現券償還", "前日餘額", "今日餘額", "次一營業日限額", "資券互抵", "註記"]


def _fetch_twse_margin_short_web() -> Dict[str, Dict]:
    """上市融資融券餘額（證交所網站 MI_MARGN，當天約 21:30 公布；OpenAPI 要到隔天清晨約 05:20 才更新）。
    欄位順序：融資 2–7、融券 8–13、資券互抵 14。輸出格式與 _fetch_twse_margin_short() 相同。"""
    ymd, rows = _twse_web_table(_TWSE_WEB_MARGIN_URL, _TWSE_WEB_MARGIN_FIELDS, "融資融券（上市）")
    if not rows:
        return {}
    result = {}
    for row in rows:
        if len(row) < 15:
            continue
        code = str(row[0]).strip()
        if not code:
            continue
        short_today, short_prev, short_quota = _fz(row[12]), _fz(row[11]), _fz(row[13])
        result[code] = {
            "short_balance": short_today,
            "short_balance_chg": (short_today - short_prev)
                                  if (short_today is not None and short_prev is not None) else None,
            "short_utilization_pct": round(short_today / short_quota * 100, 2)
                                      if (short_today and short_quota) else None,
            "margin_balance": _fz(row[6]),
            "margin_quota": _fz(row[7]),
            "offsetting": _fz(row[14]),
            "source": "twse_web",
        }
    logger.info(f"融資融券餘額（上市，網站版 {ymd}）：{len(result)} 檔")
    return result


_FULL_KEY, _FULL_MIN = "fetch_full:", 300       # 每個官方檔最近一次完整時有幾檔
_full_mem: Dict[str, Dict] = {}                 # 同上，記憶體裡的一份（資料庫讀不到時用）
_margin_part = _threading.local()                # 這次（同一個執行緒）只拿到一部分的融資券，只給畫面用，掃描不讀


def _file_short(key: str, n: int) -> bool:
    """1/2：這次的檔數不到最近一次完整時的九成＝官方檔只回了一部分。完整的那次超過 5 個交易日就不再比
    （官方真的變少時會自動接受）；讀不到紀錄就不判斷，照原本的做法。完整的順便記下檔數。"""
    try:
        from state_store import store
        st, m = store.read_meta(_FULL_KEY + key)
        if st == "error":
            m = _full_mem.get(_FULL_KEY + key)
        recent = isinstance(m, dict) and str(m.get("day") or "") >= _trading_days_ago(_VAL_LAST_DAYS)
        if recent and n < _VAL_SHRINK * int(m.get("n") or 0):
            return True
        now = {"n": n, "day": _taipei_now().strftime("%Y-%m-%d")}
        if n >= _FULL_MIN and (m != now or _full_mem.get(_FULL_KEY + key) != now):
            _full_mem[_FULL_KEY + key] = now
            if st != "error" and m != now:
                store.set_meta(_FULL_KEY + key, now)
    except Exception as e:
        logger.warning(f"完整檔數核對 {key}：{type(e).__name__}")
    return False


def _margin_tse() -> Dict[str, Dict]:
    """上市融資融券：網站版優先，沒有才用 OpenAPI。1/2（站主 1/2「完整優化抓取引擎的準確率」）：只回一部分的不當成完整——
    掃描看不到某一檔會判成「不可融券」。先再問一次網站版，仍不完整改用 OpenAPI；都不完整就照「這個市場沒取到」處理。"""
    _margin_part.TSE = {}
    web = _fetch_twse_margin_short_web()
    if web and _file_short("margin_tse_web", len(web)):
        logger.warning(f"融資融券餘額（上市）：網站版只回 {len(web)} 檔，再問一次")
        again = _fetch_twse_margin_short_web()
        part = again if len(again) > len(web) else web
        web = {} if _file_short("margin_tse_web", len(part)) else part
    else:
        part = {}
    if web:
        return web
    api = _fetch_twse_margin_short()
    if api and _file_short("margin_tse_api", len(api)):
        logger.warning(f"融資融券餘額（上市）：OpenAPI 只回 {len(api)} 檔，這次不採用")
        part, api = api if len(api) > len(part) else part, {}
    if not api and part:
        _margin_part.TSE = part
    return api


_TPEX_MARGIN_WEB = "https://www.tpex.org.tw/www/zh-tw/margin/balance?response=json"
_TPEX_MARGIN_FIELDS = {"代號": "SecuritiesCompanyCode", "前券餘額(張)": "ShortSaleBalancePreviousDay", "券餘額": "ShortSaleBalance",
                       "券限額": "ShortSaleQuota", "券使用率(%)": "ShortSaleUtilizationRate", "資餘額": "MarginPurchaseBalance",
                       "資限額": "MarginPurchaseQuota", "資券相抵(張)": "Offsetting"}
_OTC_MARGIN_READY = "20:30"            # 這個時間之前，最新一份就是前一個交易日的；之後要向櫃買問有沒有新的
_OTC_MARGIN_META = "otc_margin_last"
_OTC_MARGIN_MAX_AGE = 6 * 3600         # 手上這份超過這麼久還是會再問一次（對方可能更正）
_otc_margin_good: Dict = {}            # {date, at, data}


def tpex_web_on() -> bool:
    """櫃買中心「網站報表」當備援的開關。預設關閉：網站報表不是開放資料，自動抓取要站主看過範圍說明、明確同意才開
    （和 OFFICIAL_BARS_OTC_BACKFILL 同一條規則）。關閉時照原本方式重試開放資料版。"""
    import os
    return (os.getenv("TPEX_WEB_FALLBACK") or "off").strip().lower() in ("1", "on", "true", "yes")


def _tpex_margin_web_rows(j) -> list:
    """網站版（同一張表，約 110 KB，開放資料版 560 KB）→ 開放資料版的欄位名稱，後面的解析共用。"""
    t = next((x for x in (j.get("tables") if isinstance(j, dict) else None) or [] if x.get("data")), None)
    if not t:
        return []
    ix = {en: t["fields"].index(zh) for zh, en in _TPEX_MARGIN_FIELDS.items()}      # 欄位改名就丟例外，不用位置猜
    if t.get("totalCount") and len(t["data"]) != int(t["totalCount"]):
        raise ValueError("筆數不符")
    return [{"Date": t.get("date") or j.get("date"), **{en: r[i] for en, i in ix.items()}} for r in t["data"]]


def _roc_iso(raw) -> str:
    """1151228、115/12/28、20261228 → 2026-12-28；看不懂回空字串。"""
    s = re.sub(r"\D", "", str(raw or ""))
    if len(s) == 7:
        s = f"{int(s[:3]) + 1911}{s[3:]}"
    return f"{s[:4]}-{s[4:6]}-{s[6:]}" if len(s) == 8 and s.startswith("20") else ""


def _otc_margin_current(max_age: float = None):
    """手上那份如果就是目前已公布的最新一期（資料日期＝應有的交易日），回傳內容；不是就回 None，不拿舊一期充數。"""
    global _otc_margin_good
    try:
        import freshness
        from state_store import store
        if not _otc_margin_good:
            g = store.get_meta(_OTC_MARGIN_META)
            _otc_margin_good = g if isinstance(g, dict) and isinstance(g.get("data"), dict) else {"date": "", "at": 0, "data": {}}
        g = _otc_margin_good
        if not g["data"] or g["date"] != freshness.expected_date(_OTC_MARGIN_READY, holiday=freshness._holiday_strict):
            return None
        return g["data"] if max_age is None or time.time() - float(g["at"]) < max_age else None
    except Exception as e:
        logger.warning(f"上櫃融資券當期資料讀取：{type(e).__name__}")
        return None


def _otc_margin_whole(data: Dict) -> bool:
    """內容完整：一半以上有融資餘額，檔數不比最近（5 個交易日內）那份少超過兩成。"""
    g = _otc_margin_good or {}
    had = len(g.get("data") or {}) if str(g.get("date") or "") >= _trading_days_ago(_VAL_LAST_DAYS) else 0
    vals = sum(1 for v in data.values() if v.get("margin_balance") is not None)
    ok = vals >= len(data) * 0.5 and len(data) >= had * 0.8
    if not ok:
        logger.warning(f"融資融券餘額（上櫃）：{len(data)} 檔、{vals} 檔有融資餘額（上一份 {had} 檔），看起來不完整，這次不採用")
    return ok


def _otc_margin_keep(day: str, data: Dict) -> None:
    """留下最近一次成功的那份（附資料日期）；換一期才寫資料庫，重啟後還在。"""
    global _otc_margin_good
    if not day or len(data) < 300 or day < (_otc_margin_good.get("date") or ""):
        return
    # 1/1：欄位改名（整欄空）或只回一部分的不留成「當期那份」——原本會連用 6 小時，來源恢復正常也不重抓
    if not _otc_margin_whole(data):
        return
    new = day != _otc_margin_good.get("date")
    _otc_margin_good = {"date": day, "at": time.time(), "data": data}
    if new:
        try:
            from state_store import store
            store.set_meta(_OTC_MARGIN_META, _otc_margin_good)
        except Exception as e:
            logger.warning(f"上櫃融資券當期資料存檔：{type(e).__name__}")


def _otc_margin_rows(rows) -> Dict[str, Dict]:
    result = {}
    for row in rows:
        code = (row.get("SecuritiesCompanyCode") or "").strip()
        if not code:
            continue
        short_today = _f(row.get("ShortSaleBalance"))
        short_prev  = _f(row.get("ShortSaleBalancePreviousDay"))
        result[code] = {
            "short_balance": short_today,
            "short_balance_chg": (short_today - short_prev)
                                  if (short_today is not None and short_prev is not None) else None,
            "short_utilization_pct": _f(row.get("ShortSaleUtilizationRate")),
            "margin_balance": _f(row.get("MarginPurchaseBalance")),
            "margin_quota": _f(row.get("MarginPurchaseQuota")),
            "offsetting": _f(row.get("Offsetting")),
            "source": "tpex_openapi",
        }
    return result


def _fetch_tpex_margin_short(tries: int = 1) -> Dict[str, Dict]:
    """上櫃個股融資融券餘額（櫃買中心）。tries=1 只問一次開放資料版；帶 tries=3 時最多問 3 次（開關打開時第 2 次改問網站版）。
    ★ 2026-12-29（站主：失敗要馬上切備援）：正式環境 15:43～17:17 連續四輪各 3 次全部逾時，櫃買主機自己塞車。
    這份資料一天只公布一次，手上那份就是最新一期時直接用，不再重抓 560 KB；一次都沒成功時也用同一期的那份，
    日期不是最新一期就照舊回空（券源判定要知道這次沒取到）。"""
    _margin_part.OTC = {}
    if (cur := _otc_margin_current(_OTC_MARGIN_MAX_AGE)) is not None:
        return dict(cur)
    url = "https://www.tpex.org.tw/openapi/v1/tpex_mainboard_margin_balance"
    try:
        rows = None
        for i in range(max(1, tries)):     # ★ 2026-12-02：顯示用時 TPEx 偶爾回非 JSON（防爬蟲頁）／中斷 → 重試
            web = i % 2 == 1 and tpex_web_on()
            try:
                r = source_client.get(_TPEX_MARGIN_WEB if web else url, headers=HEADERS, timeout=15, share=0 if i else 60)
                if r.status_code == 200:
                    j = _tpex_margin_web_rows(r.json()) if web else r.json()
                    if isinstance(j, list) and j and isinstance(j[0], dict):
                        result = _otc_margin_rows(j)
                        if _otc_margin_whole(result):       # 1/2：只回一部分的不當成完整（掃描會把缺的那幾檔判成不可融券），再問一次
                            rows = j
                            break
                        _margin_part.OTC = result
                        raise ValueError("只回一部分")
                    logger.warning("_fetch_tpex_margin_short: 回應格式不符")
                else:
                    logger.warning(f"_fetch_tpex_margin_short: HTTP {r.status_code}")
            except Exception as e:
                logger.warning(f"_fetch_tpex_margin_short 第 {i + 1} 次{'（網站版）' if web else ''}：{'只回一部分' if str(e) == '只回一部分' else type(e).__name__}")
            if i + 1 < tries:
                time.sleep(_RETRY_SLEEP * 1.5 * (i + 1))
        if not rows:
            if (cur := _otc_margin_current()) is not None:
                logger.info(f"融資融券餘額（上櫃）：對方沒有回應，用已取得的同一期（{_otc_margin_good['date']}，{len(cur)} 檔）")
                return dict(cur)
            return {}
        logger.info(f"融資融券餘額（上櫃）：{len(result)} 檔")
        _otc_margin_keep(_roc_iso(rows[0].get("Date")), result)
        return result
    except Exception as e:
        logger.warning(f"_fetch_tpex_margin_short: {e}")
        return {}


def fetch_margin_short_map() -> Dict[str, Dict]:
    """回傳 {代號: {short_balance, short_balance_chg, short_utilization_pct,
    margin_balance, margin_quota, offsetting, source}}，涵蓋上市+上櫃。
    short_balance_chg > 0 代表融券餘額比前一交易日增加（放空/避險部位增加，
    籌碼面風險上升訊號之一），short_utilization_pct 是融券使用率（今日餘額
    佔限額比例），數字愈高代表愈接近該股融券額度上限。"""
    try:
        from config import OTC_FUNDAMENTALS_IN_SCAN as _otc_fund
    except Exception:
        _otc_fund = False
    ck = "margin_short_map" if not _otc_fund else "margin_short_map_otc3"   # 開關切換時不沿用另一種取法的快取（可完整回滾）
    if c := _cache_get(ck):
        return c
    merged = {}
    # ★ 2026-12-03 DATA-1203-SCANFRESH (a)（使用者核准）：上市先用網站版（當天約 21:30 公布），沒有才用 OpenAPI；
    # 快取 30 分鐘。任一市場失敗時只快取 2 分鐘（不拿舊值補：券源判定要知道「這次沒取到」）。
    tw = _margin_tse()
    merged.update(tw)
    # ★ 2026-12-02 STRAT-1202-OTCFUND（使用者核准）：上櫃端點偶爾回非 JSON／中斷，原本一次失敗整批上櫃股融資融券空白 → 重試 3 次
    tp = _fetch_tpex_margin_short(tries=3 if _otc_fund else 1)
    merged.update(tp)
    out = _cache_set(ck, merged)
    if not tw or not tp:
        _cache[ck]["ts"] = time.time() - _TTL_OVERRIDE[ck] + _PARTIAL_RETRY_SEC
    return out


def fetch_margin_short_map_display(force: bool = False) -> Dict[str, Dict]:
    """個股頁「顯示用」的融資融券表（★ 2026-12-02）：上櫃端點重試 3 次；任一市場取不到時只快取 2 分鐘
    （原本上櫃一失敗，所有上櫃股的融資融券整段時效都空白）。與掃描用的 fetch_margin_short_map() 分開快取
    （掃描用的上櫃重試次數受 config.OTC_FUNDAMENTALS_IN_SCAN 控制，可單獨回滾）。也不拿舊值補洞。"""
    # ★ 2026-12-09 研究頁預熱：force=True 時快取還沒過期也重抓（預熱工作在到期前提前換新，讓使用者不用等）；
    # 提前重抓若有市場抓不到，保留原本仍在期限內的完整快取，不拿較差的結果蓋掉。
    c = _cache_get("margin_short_map_disp")
    if c and not force:
        return c
    tw = _margin_tse()      # 2026-12-03：同掃描，先用當天網站版
    tp = _fetch_tpex_margin_short(tries=3)
    merged = {}
    merged.update(tw or getattr(_margin_part, "TSE", {}))         # 只拿到一部分：有的照樣顯示，2 分鐘後再問
    merged.update(tp or getattr(_margin_part, "OTC", {}))
    if (not tw or not tp) and force and c:
        return c
    if not tw or not tp:
        ttl = _TTL_OVERRIDE.get("margin_short_map", _CACHE_TTL_SEC)
        _cache["margin_short_map_disp"] = {"data": merged, "ts": time.time() - ttl + 120}
        return merged
    return _cache_set("margin_short_map_disp", merged)


def fetch_market_daytrading_overlay() -> Dict:
    """回傳全市場（目前僅 TPEx 有官方 OpenAPI 資料源，見上方 TODO）當日沖銷
    成交值占大盤比重的最新一筆，作為籌碼面風險的大盤層級 overlay 使用；
    個股層級當沖比重目前沒有資料源，回傳的是市場整體數字，不是個股專屬。
    抓不到就回傳空字典（優雅降級，不影響任何既有訊號邏輯）。"""
    if c := _cache_get("market_daytrading_overlay"):
        return c
    url = "https://www.tpex.org.tw/openapi/v1/tpex_intraday_trading_statistics"
    try:
        r = source_client.twice(lambda: source_client.get(url, headers=HEADERS, timeout=15, share=60), url)
        if r.status_code == 200:
            rows = r.json()
            if rows:
                # 12/30：原本固定取最後一筆；官方若改成新的在前，就會把最舊的一天當成最新。改取日期最大的一筆
                last = max((x for x in rows if isinstance(x, dict) and re.fullmatch(r"\d{7,8}", str(x.get("Date") or "").replace("/", ""))),
                           key=lambda x: int(str(x["Date"]).replace("/", "")), default=None)
                if last is None:
                    logger.warning("fetch_market_daytrading_overlay: 回應裡沒有可用的日期，這次不採用")
                    return {}
                result = {
                    "date": last.get("Date", ""),
                    "volume_pct_of_market": _f(str(last.get("DayTradingVolumeOfTheMarket", "")).replace("%", "")),
                    "buy_value_pct_of_market": _f(str(last.get("DayTradingValueOfBuyOfTheMarket", "")).replace("%", "")),
                    "sell_value_pct_of_market": _f(str(last.get("DayTradingValueOfSellsOfTheMarket", "")).replace("%", "")),
                    "scope": "tpex_market_wide",
                    "source": "tpex_openapi",
                }
                return _cache_set("market_daytrading_overlay", result)
    except Exception as e:
        logger.warning(f"fetch_market_daytrading_overlay: {e}")
    return {}


# ════════════════════════════════════════════════
# 獲利品質（毛利率/營業利益率，季報，目前僅上市「一般業」）
# ════════════════════════════════════════════════
# ★ 新增：2026-09-28——使用者要求把「獲利品質」接進評分。TWSE OpenAPI 的
# opendata/t187ap06_L_ci（上市「一般業」公司綜合損益表）欄位已實測確認：
# 公司代號/公司名稱/年度/季別/營業收入/營業成本/營業毛利（毛損）淨額/
# 營業利益（損失）/本期淨利（淨損）等。
#
# ★ 修正：2026-09-28（使用者要求「金融業抓不到資料要去別的地方找」）——原本
# 只做一般業，銀行/證券期貨/保險/金控這幾個子分類（basi/bd/fh/ins）的欄位
# 名稱已經逐一實測確認（見下方各自的 fetch 函式），全部補上；只有「異業」
# （mim）還沒做，因為它是個雜項分類，成分股跟台灣50沒有重疊，優先度較低。
# 銀行/證券期貨/金控這幾類商業模式本來就沒有「營業成本/毛利」的概念（銀行
# 的獲利來源是利差不是賣東西的毛利），所以這幾類的 gross_margin_pct 會是
# None——這是「這個概念不適用」，不是「沒抓到資料」，呼叫端要分清楚兩者。
# operating_margin_pct 則用各行業結構裡最接近「營業利益」的科目：
#   ci/ins：營業利益（損失）
#   bd（證券期貨業）：營業利益
#   fh（金控業）：繼續營業單位稅前損益（金控業損益表沒有單獨的「營業利益」
#     科目，稅前損益是最接近的替代指標，嚴格說是「稅前利潤率」不是「營益
#     率」，這裡沿用同一個欄位名稱是為了讓 scanner.py 的評分邏輯不用為
#     金融股另外寫一套規則，但數字的實際意義跟一般業的營益率不完全一樣，
#     這點寫在 industry_type 欄位讓呼叫端可以識別）
#   basi（銀行業）：繼續營業單位稅前淨利（淨損）
_QUALITY_CACHE_TTL_SEC = 3600 * 24  # 季報一季才更新一次，24小時快取足夠保守

def _income_url(kind: str, market: str) -> str:
    if market == "O":
        return f"https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap06_O_{kind}"
    return f"https://openapi.twse.com.tw/v1/opendata/t187ap06_L_{kind}"


_RETRY_SLEEP = 1.0     # 官方端點重試間隔（秒）；測試時設 0
_income_none: Dict[str, float] = {}   # 官方明確回「這一類沒有公司」（只有空白佔位列）的端點 → 時間


def _pq_none(fn, market: str) -> bool:
    """這個子端點最近 10 分鐘內被官方明確回「沒有公司」。"""
    url = _income_url(fn.__name__.rsplit("_", 1)[-1], market)
    return time.time() - _income_none.get(url, 0) < 600
_TPEX_KEYMAP = {"SecuritiesCompanyCode": "公司代號", "CompanyName": "公司名稱", "Year": "年度", "Season": "季別", "Date": "出表日期"}


def _income_rows(url: str, tries: int = 1):
    """抓綜合損益表 JSON（tries=1＝上市原本行為：失敗不重試；上櫃顯示用 tries=3）；上櫃（TPEx）欄位的代號／年度／季別是英文鍵，轉成與上市相同的中文鍵，
    其餘科目欄位兩邊同名（2026-12-02 實測 mopsfin_t187ap06_O_ci 與 t187ap06_L_ci 對照）。"""
    for i in range(max(1, tries)):
        try:
            ask = lambda: source_client.get(url, headers=HEADERS, timeout=15, share=60)      # noqa: E731
            r = source_client.twice(ask, url) if tries == 1 else ask()      # 1/2：只問一次的（上市），遇到短暫斷線隔幾秒再問一次
            if r.status_code == 200:
                rows = r.json()
                if isinstance(rows, list) and rows and isinstance(rows[0], dict):
                    rows = [{_TPEX_KEYMAP.get(k, k): v for k, v in row.items()} for row in rows]
                    if not any(str(row.get("公司代號") or "").strip() for row in rows):
                        # ★ 2026-12-04：櫃買中心只回空白佔位列（代號欄位存在但是空的；例：上櫃沒有金控／銀行／保險公司）
                        # ＝這一類本來就沒有公司，不是抓取失敗；記下來讓呼叫端不當失敗重試（原本每 2 分鐘重打 5 個端點、每小時告警）。
                        # 只認上櫃端點、且每列都有代號欄位；上市端點或欄位名稱變了（可能是錯誤訊息或改版）一律當失敗
                        if "_O_" in url and all("公司代號" in row for row in rows):
                            _income_none[url] = time.time()
                            return []
                        _income_none.pop(url, None)
                        logger.warning(f"income {url.rsplit('/', 1)[-1]}: 回應沒有任何公司代號，當抓取失敗")
                        return None
                    _income_none.pop(url, None)
                    return rows
            else:
                _income_none.pop(url, None)
                logger.warning(f"income {url.rsplit('/', 1)[-1]}: HTTP {r.status_code}")
        except Exception as e:
            _income_none.pop(url, None)
            logger.warning(f"income {url.rsplit('/', 1)[-1]} 第 {i + 1} 次：{type(e).__name__}")
        if i + 1 < tries:
            time.sleep(_RETRY_SLEEP * (i + 1))
    return None


def _parse_common(row: Dict) -> tuple:
    code = (row.get("公司代號") or "").strip()
    year = (row.get("年度") or "").strip()
    quarter = (row.get("季別") or "").strip()
    period = f"{year}Q{quarter}" if (year and quarter) else ""
    return code, period


def _fetch_twse_income_statement_ci(market: str = "L") -> Dict[str, Dict]:
    """上市「一般業」公司最新一期綜合損益表，TWSE OpenAPI。"""
    url = _income_url("ci", market)
    try:
        rows = _income_rows(url, 3 if market == "O" else 1)
        if not rows:
            return {}
        result = {}
        for row in rows:
            code, period = _parse_common(row)
            if not code:
                continue
            revenue = _f(row.get("營業收入"))
            gross = _f(row.get("營業毛利（毛損）淨額"))
            if gross is None:
                gross = _f(row.get("營業毛利（毛損）"))
            op_income = _f(row.get("營業利益（損失）"))
            net_income = _f(row.get("本期淨利（淨損）"))
            result[code] = {
                "period": period, "industry_type": "ci",
                "revenue": revenue, "gross_profit": gross, "operating_income": op_income,
                "net_income": net_income,
                "gross_margin_pct": round(gross / revenue * 100, 2) if (gross is not None and revenue) else None,
                "operating_margin_pct": round(op_income / revenue * 100, 2) if (op_income is not None and revenue) else None,
                "source": "twse_openapi_ci",
            }
        logger.info(f"獲利品質（上市一般業）：{len(result)} 檔")
        return result
    except Exception as e:
        logger.warning(f"_fetch_twse_income_statement_ci: {e}")
        return {}


def _fetch_twse_income_statement_ins(market: str = "L") -> Dict[str, Dict]:
    """上市「保險業」，欄位結構跟一般業相同（有營業收入/營業成本/營業利益），
    差別只是沒有單獨的「營業毛利」科目，用 revenue-cost 自己算。"""
    url = _income_url("ins", market)
    try:
        rows = _income_rows(url, 3 if market == "O" else 1)
        if not rows:
            return {}
        result = {}
        for row in rows:
            code, period = _parse_common(row)
            if not code:
                continue
            revenue = _f(row.get("營業收入"))
            cost = _f(row.get("營業成本"))
            gross = (revenue - cost) if (revenue is not None and cost is not None) else None
            op_income = _f(row.get("營業利益（損失）"))
            net_income = _f(row.get("本期淨利（淨損）"))
            result[code] = {
                "period": period, "industry_type": "ins",
                "revenue": revenue, "gross_profit": gross, "operating_income": op_income,
                "net_income": net_income,
                # ★ 2026-12-03（會計稽核 P0-2）：IFRS 17 後保險業「營業收入／營業成本」欄位已不是傳統營收與成本
                # （2851 中再保算出毛利率 −267%、營益率 440%），比率不適用 → 不計算、不進評分
                "gross_margin_pct": None,
                "operating_margin_pct": None,
                "margins_na": "IFRS 17 保險合約格式，毛利率／營益率不適用",
                "source": "twse_openapi_ins",
            }
        logger.info(f"獲利品質（上市保險業）：{len(result)} 檔")
        return result
    except Exception as e:
        logger.warning(f"_fetch_twse_income_statement_ins: {e}")
        return {}


def _fetch_twse_income_statement_bd(market: str = "L") -> Dict[str, Dict]:
    """上市「證券期貨業」，沒有毛利概念（收益-支出及費用=營業利益）。"""
    url = _income_url("bd", market)
    try:
        rows = _income_rows(url, 3 if market == "O" else 1)
        if not rows:
            return {}
        result = {}
        for row in rows:
            code, period = _parse_common(row)
            if not code:
                continue
            revenue = _f(row.get("收益"))
            op_income = _f(row.get("營業利益"))
            net_income = _f(row.get("本期淨利（淨損）"))
            result[code] = {
                "period": period, "industry_type": "bd",
                "revenue": revenue, "gross_profit": None, "operating_income": op_income,
                "net_income": net_income,
                "gross_margin_pct": None,  # 證券期貨業沒有「成本/毛利」概念
                "operating_margin_pct": round(op_income / revenue * 100, 2) if (op_income is not None and revenue) else None,
                "source": "twse_openapi_bd",
            }
        logger.info(f"獲利品質（上市證券期貨業）：{len(result)} 檔")
        return result
    except Exception as e:
        logger.warning(f"_fetch_twse_income_statement_bd: {e}")
        return {}


def fh_income_fields(row):
    """★ 2026-12-03（會計稽核 P0-1）：金控 t187ap06_*_fh 欄位名稱錯位一格的校正。
    官方資料從「其他收益及費損淨額」起到「繼續營業單位稅前損益」，每個欄位裝的是「下一個」科目的值
    （欄名少了「所得稅費用」一欄）。以 2881 富邦金 115Q3 驗證：243,118,326 − 9,581,887 − 24,481,711
    − 58,444,290 ＝ 150,610,438（放在「營業費用」欄，實為稅前損益）；150,610,438 − 22,765,519
    ＝ 127,844,919＝本期淨利（「繼續營業單位稅前損益」欄實為所得稅）。
    以帳務恆等式判斷是哪一種排法，兩種都對不上就回 None（不猜）。
    回傳 dict(revenue, pretax, net, layout) 或 None；單位同原始資料（千元）。"""
    g = lambda k: _f(row.get(k))
    ni, oth, nonint, netrev = g("利息淨收益"), g("其他收益及費損淨額"), g("利息以外淨收益"), g("淨收益")
    c_bad, c_ins, c_opex = g("呆帳費用、承諾及保證責任準備提存"), g("保險負債準備淨變動"), g("營業費用")
    c_pretax, c_cont = g("繼續營業單位稅前損益"), g("繼續營業單位本期淨利（淨損）")
    net = g("本期稅後淨利（淨損）")
    if net is None:
        net = c_cont
    close = lambda a, b: a is not None and b is not None and abs(a - b) <= max(1.0, abs(b) * 0.002)
    # 錯位排法：利息以外淨收益欄＝淨收益（利息淨收益＋其他）；營業費用欄＝稅前；稅前欄＝所得稅
    z = lambda v: 0.0 if v is None else v     # 空白＝該公司沒有此科目（如國票金無保險準備）
    if None not in (ni, oth, nonint, netrev, c_opex, c_pretax, c_cont) \
            and close(ni + oth, nonint) and close(nonint - netrev - z(c_bad) - z(c_ins), c_opex) \
            and close(c_opex - c_pretax, c_cont):
        return {"revenue": nonint, "pretax": c_opex, "net": net, "layout": "shifted"}
    # 正常排法：淨收益＝利息淨收益＋利息以外淨收益；稅前 − 費用科目一致
    if None not in (ni, nonint, netrev, c_pretax) and close(ni + nonint, netrev) \
            and (c_cont is None or c_pretax >= c_cont or c_pretax < 0):
        if c_opex is None or close(netrev - z(c_bad) - z(c_ins) - c_opex, c_pretax):
            return {"revenue": netrev, "pretax": c_pretax, "net": net, "layout": "normal"}
    return None


def _fetch_twse_income_statement_fh(market: str = "L") -> Dict[str, Dict]:
    """上市「金控業」，沒有毛利概念，operating_margin_pct 這裡用「稅前損益率」
    （繼續營業單位稅前損益/利息以外淨收益）替代——金控業損益表沒有單獨的
    營業利益科目，這是最接近的替代指標，嚴格說不是傳統定義的營益率（見
    上方檔案開頭的說明），這個欄位在金控股身上的意義跟一般業不完全一樣。

    ★ 修正：2026-09-28（上線後用台灣50驗證立刻發現的bug）——revenue 分母
    原本用「淨收益」欄位，但實測拿富邦金(2881)的真實原始數字回推發現，
    「淨收益」其實是已經扣掉呆帳費用/保險負債準備變動/營業費用之後的
    「淨額」（數值遠小於稅前損益），拿它當分母會算出稅前損益率302%這種
    荒謬數字。真正該當「總收益」分母的是「利息以外淨收益」這個欄位——
    雖然欄位名稱看起來像「利息以外的收益」，但實測數字等於「利息淨收益+
    其他收益及費損淨額」的加總，也就是金控業扣除各項費用「之前」的總
    收益，這是 TWSE 資料源本身欄位命名容易誤導的地方（銀行業 basi 分類
    沒有這個問題，欄位命名邏輯正常，已用彰銀2801的真實數字驗證過）。"""
    url = _income_url("fh", market)
    try:
        rows = _income_rows(url, 3 if market == "O" else 1)
        if not rows:
            return {}
        result = {}
        for row in rows:
            code, period = _parse_common(row)
            if not code:
                continue
            _fh = fh_income_fields(row)           # ★ 2026-12-03：校正官方欄位錯位；對不上就不算比率
            revenue = _fh["revenue"] if _fh else None
            pretax = _fh["pretax"] if _fh else None
            net_income = _fh["net"] if _fh else _f(row.get("本期稅後淨利（淨損）"))
            if pretax is not None and revenue and abs(pretax / revenue) > 1.0:
                pretax = None                     # 稅前率超過 ±100% 視為資料異常，不顯示
            result[code] = {
                "period": period, "industry_type": "fh",
                "revenue": revenue, "gross_profit": None, "operating_income": pretax,
                "net_income": net_income,
                "gross_margin_pct": None,  # 金控業沒有「成本/毛利」概念
                "operating_margin_pct": round(pretax / revenue * 100, 2) if (pretax is not None and revenue) else None,
                "source": "twse_openapi_fh",
            }
        logger.info(f"獲利品質（上市金控業）：{len(result)} 檔")
        return result
    except Exception as e:
        logger.warning(f"_fetch_twse_income_statement_fh: {e}")
        return {}


def _fetch_twse_income_statement_basi(market: str = "L") -> Dict[str, Dict]:
    """上市「銀行業」，跟金控業同樣沒有毛利概念，revenue 用「利息淨收益+
    利息以外淨損益」相加（這個資料源沒有給一個現成的「總收益」欄位，要
    自己加總），operating_margin_pct 用稅前淨利率替代（理由同金控業）。"""
    url = _income_url("basi", market)
    try:
        rows = _income_rows(url, 3 if market == "O" else 1)
        if not rows:
            return {}
        result = {}
        for row in rows:
            code, period = _parse_common(row)
            if not code:
                continue
            interest_net = _f(row.get("利息淨收益"))
            non_interest_net = _f(row.get("利息以外淨損益"))
            revenue = (interest_net + non_interest_net) if (interest_net is not None and non_interest_net is not None) else None
            pretax = _f(row.get("繼續營業單位稅前淨利（淨損）"))
            net_income = _f(row.get("本期淨利（淨損）"))
            result[code] = {
                "period": period, "industry_type": "basi",
                "revenue": revenue, "gross_profit": None, "operating_income": pretax,
                "net_income": net_income,
                "gross_margin_pct": None,  # 銀行業沒有「成本/毛利」概念
                "operating_margin_pct": round(pretax / revenue * 100, 2) if (pretax is not None and revenue) else None,
                "source": "twse_openapi_basi",
            }
        logger.info(f"獲利品質（上市銀行業）：{len(result)} 檔")
        return result
    except Exception as e:
        logger.warning(f"_fetch_twse_income_statement_basi: {e}")
        return {}


def fetch_profitability_quality_map() -> Dict[str, Dict]:
    """回傳 {代號: {period, industry_type, revenue, gross_profit,
    operating_income, net_income, gross_margin_pct, operating_margin_pct,
    source}}，只有「當期累計絕對水準」，不含 gross_margin_chg/
    operating_margin_chg（季度變化量）——這兩個 trend 欄位要另外呼叫
    get_profitability_quality(code) 才會有，見該函式說明。這個函式本身
    不碰資料庫，單純是 TWSE 五個子分類端點的合併+快取包裝（一般業/保險業/
    證券期貨業/金控業/銀行業，異業 mim 還沒做，見檔案最後 TODO）。

    ★ 修正：2026-09-28（上線後立刻發現的效能問題）——原本這裡在拿到全市場
    900+ 檔資料後，會對「每一檔」都做一次資料庫讀+寫（比對/記錄季度快照），
    實測部署後連 /api/state 這種既有的輕量端點都被拖到逾時，這個函式本身
    也是同一批（每次呼叫都對全市場做900+次序列化DB往返，Render上的
    Postgres加上網路延遲，這規模的序列化I/O足以拖到數十秒甚至逾時）。這個
    函式在 scanner.py 的 _filter_and_rank() 裡，每次掃描只需要看「當次候選
    訊號」（通常幾十檔以內）的獲利品質，卻要為了這幾十檔而先對全市場900+
    檔做資料庫寫入，規模完全不成比例——所以改成這裡只做「抓資料+快取」，
    資料庫讀寫（也就是「趨勢比對」）搬到 get_profitability_quality(code)，
    只在呼叫端真的要看某一檔股票時才做，把資料庫I/O從900+次降到呼叫端
    實際需要的幾十次。"""
    c = _cache_get("profitability_quality_map")
    if c is not None:                 # 空表（全部失敗）也命中短暫快取，掃描逐檔查詢時不會每檔都重打 5 個端點
        return c
    merged = {}
    # 合併順序沒有特別意義（每個分類彼此的代號不會重疊，同一檔股票只會
    # 屬於一個產業分類），這裡依序合併五個已驗證欄位名稱的子分類。
    # ★ 新增：2026-09-28（三態資料品質，item 2）——每個子分類各有幾百檔，
    # 正常情況下子端點抓到的絕對不會是空字典，所以用「這次有沒有抓到任何
    # 一筆」當作該子端點「這次有沒有抓成功」的近似判斷（不修改五個子函式
    # 各自回傳 tuple，避免這次改動範圍過大）。只要五個子端點「至少一個」
    # 這次抓成功，就不算整體 unavailable——个股層級的細緻歸屬（例如金控股
    # 剛好碰到 fh 端點失敗）目前不做，呼叫端只能知道「這次整體資料源健康
    # 與否」，這是刻意的簡化範圍，非完整方案。
    # ★ 2026-12-03 DATA-1203-SCANFRESH (d)（使用者核准）：快取 12 小時 → 3 小時（官方每天清晨約 05:30 更新，
    # 06:00 場就能用到）；某個子端點失敗時，那一類沿用上次成功的資料、2 分鐘後重試（原本缺一類的表會被快取 12 小時，
    # 那一類公司整段時間被當成「資料源失敗」）。健康旗標＝至少一類有資料（新抓或沿用）。
    parts, failed = _pq_parts_fetch("pq_parts_L", (
        _fetch_twse_income_statement_ci, _fetch_twse_income_statement_ins,
        _fetch_twse_income_statement_bd, _fetch_twse_income_statement_fh,
        _fetch_twse_income_statement_basi,
    ), lambda fn: fn())
    for d in parts.values():
        merged.update(d)
    _cache_set("profitability_quality_fetch_ok", bool(parts))
    out = _cache_set("profitability_quality_map", merged)
    if failed:
        for k in ("profitability_quality_map", "profitability_quality_fetch_ok"):
            _cache[k]["ts"] = time.time() - _TTL_OVERRIDE[k] + _PARTIAL_RETRY_SEC
        logger.warning(f"獲利品質（上市）：{len(failed)} 個子端點本次失敗{'，沿用上次資料' if parts else ''}（2 分鐘後重試）")
    return out


_pq_short: Dict[str, int] = {}


def _pq_fill(name: str, new: Dict[str, Dict], was: Dict[str, Dict]) -> Dict[str, Dict]:
    """1/2：同一季的檔數比上一份少一成以上＝官方檔只回一部分：這次沒有的公司沿用上一份同一季的官方數字。
    換季時新一季的公司本來就少，期別不同，不補。"""
    def quarter(rows):
        n: Dict[str, int] = {}
        for v in rows.values():
            n[str(v.get("period") or "")] = n.get(str(v.get("period") or ""), 0) + 1
        return max(n, key=n.get) if n else ""
    q = quarter(new)
    if not q or q != quarter(was) or len(new) >= _VAL_SHRINK * len(was):
        return new
    add = {c: v for c, v in was.items() if c not in new and str(v.get("period") or "") == q}
    logger.warning(f"獲利品質 {name}：官方檔只回 {len(new)} 家（上一份 {len(was)} 家），缺的 {len(add)} 家沿用同一季的上一份")
    return {**new, **add}


def _pq_parts_fetch(key: str, fns, call, market: str = "L"):
    """逐一抓獲利品質子端點；失敗（空）的那一類沿用上次成功的結果。回傳 ({子端點名: 資料}, [失敗的子端點名])。
    上次成功的結果存在 _cache[key]，不設期限（只在新抓失敗時拿來補）；剛重啟、記憶體沒有時讀資料庫那份（12/30，見 _pq_last_good）。"""
    old = (_cache.get(key) or {}).get("data") or {}
    saved = None
    parts, failed, filled = {}, [], set()
    for fn in fns:
        try:
            d = call(fn)
        except Exception as e:
            logger.warning(f"獲利品質 {fn.__name__}: {e}")
            d = {}
        if d:
            was = old.get(fn.__name__)
            if not was:
                saved = _pq_last_good(key) if saved is None else saved
                was = saved.get(fn.__name__)
            parts[fn.__name__] = _pq_fill(fn.__name__, d, was or {})
            if len(parts[fn.__name__]) > len(d):
                filled.add(fn.__name__)             # 補過的不蓋掉存檔
                if _pq_short.get(key + fn.__name__, 0) < 3:
                    _pq_short[key + fn.__name__] = _pq_short.get(key + fn.__name__, 0) + 1
                    failed.append(fn.__name__)      # 2 分鐘後再問，最多連續 3 次；之後照平常的間隔
            else:
                _pq_short.pop(key + fn.__name__, None)
        elif _pq_none(fn, market) and not old.get(fn.__name__) and not (saved := _pq_last_good(key) if saved is None else saved).get(fn.__name__):
            # 官方回「這一類沒有公司」、且這一類從來沒有過資料：算成功（空）、不重試、不告警。
            # 之前有過公司的那一類突然變空（可能是官方更新中暫時清空；剛重啟時看資料庫那份）→ 照舊當失敗：沿用上次資料並 2 分鐘後重試
            parts[fn.__name__] = {}
        else:
            failed.append(fn.__name__)
            if not old.get(fn.__name__):
                saved = _pq_last_good(key) if saved is None else saved
                old = {**old, **({fn.__name__: saved[fn.__name__]} if saved.get(fn.__name__) else {})}
            if old.get(fn.__name__):
                parts[fn.__name__] = old[fn.__name__]
    _cache[key] = {"data": {**old, **parts}, "ts": time.time()}
    _pq_keep(key, {k: v for k, v in parts.items() if v and k not in failed and k not in filled})
    return parts, failed


_PQ_LAST_KEY = "pq_last:"


def _pq_keep(key: str, fresh: Dict[str, Dict]) -> None:
    """這次抓成功的各類財報比率存進資料庫（每一類各自記日期）；同一天內容沒變就不重寫，沒抓到的那一類保留原本那份。"""
    today = _taipei_now().strftime("%Y-%m-%d")
    sig = (today, hash(json.dumps(fresh, sort_keys=True, default=str)))
    if not fresh or (_cache.get(key + "_kept") or {}).get("data") == sig:
        return
    try:
        from state_store import store
        st, had = store.read_meta(_PQ_LAST_KEY + key)
        if st != "error" and store.set_meta(_PQ_LAST_KEY + key, {**(had if isinstance(had, dict) else {}),
                                                                **{k: {"at": today, "data": v} for k, v in fresh.items()}}) is not False:
            _cache_set(key + "_kept", sig)
    except Exception as e:
        logger.warning(f"獲利品質存檔失敗：{type(e).__name__}")


def _pq_last_good(key: str) -> Dict[str, Dict]:
    """資料庫裡上一份各類財報比率（季別保留原值）；那一類超過 14 天沒有成功抓過的不用。"""
    try:
        from state_store import store
        v = store.get_meta(_PQ_LAST_KEY + key)
        lo = (_taipei_now() - _td(days=_PQ_LAST_DAYS)).strftime("%Y-%m-%d")
        return {k: x["data"] for k, x in (v.items() if isinstance(v, dict) else ())
                if isinstance(x, dict) and isinstance(x.get("data"), dict) and str(x.get("at") or "") >= lo}
    except Exception as e:
        logger.warning(f"獲利品質讀回失敗：{type(e).__name__}")
        return {}


def fetch_profitability_quality_map_otc() -> Dict[str, Dict]:
    """★ 2026-12-02 新增：上櫃（TPEx 同格式綜合損益表）獲利品質，「只給個股頁／AI 整理顯示」。
    刻意與 fetch_profitability_quality_map()（上市、掃描評分用）分開快取與抓取：上市那張的抓取方式、
    快取、健康旗標完全不變，掃描輸入不受影響；是否把上櫃納入策略需使用者核准。5 個端點同時抓、各重試 3 次。"""
    c = _cache_get("profitability_quality_map_otc")
    if c is not None:                 # 空表（全部失敗）也命中 2 分鐘短暫快取，逐檔查詢時不會每檔都重打 5 個端點
        return c
    from concurrent.futures import ThreadPoolExecutor
    fns = (_fetch_twse_income_statement_ci, _fetch_twse_income_statement_ins,
           _fetch_twse_income_statement_bd, _fetch_twse_income_statement_fh,
           _fetch_twse_income_statement_basi)

    def _safe(fn):
        try:
            return fn("O")
        except Exception as e:
            logger.warning(f"獲利品質（上櫃）{fn.__name__}: {e}")
            return {}
    with ThreadPoolExecutor(max_workers=5) as ex:
        res = dict(zip(fns, ex.map(_safe, fns)))
    # ★ 2026-12-03 DATA-1203-SCANFRESH (d)：失敗的那一類沿用上次成功的資料、2 分鐘後重試（同上市）
    parts, failed = _pq_parts_fetch("pq_parts_O", fns, lambda fn: res[fn], market="O")
    # 上櫃健康旗標（STRAT-1202-OTCFUND）：五類都有資料（新抓或沿用）才算「這次有查到」，供掃描判斷 unavailable／not_covered
    _cache_set("profitability_quality_otc_fetch_ok", len(parts) == len(fns))
    merged = {}
    for fn in fns:
        for code, v in (parts.get(fn.__name__) or {}).items():
            v = dict(v)
            v["source"] = str(v.get("source", "")).replace("twse_openapi", "tpex_openapi")
            merged.setdefault(code, v)
    out = _cache_set("profitability_quality_map_otc", merged)   # 全部失敗時是空表，下面設成 2 分鐘後重抓
    if failed:
        for k in ("profitability_quality_map_otc", "profitability_quality_otc_fetch_ok"):
            _cache[k]["ts"] = time.time() - _TTL_OVERRIDE[k] + _PARTIAL_RETRY_SEC
        logger.warning(f"獲利品質（上櫃）：{len(failed)} 個子端點本次失敗{'，沿用上次資料' if parts else ''}（2 分鐘後重試）")
    return out


def profitability_quality_otc_fetch_ok() -> bool:
    """上櫃獲利品質最近一次抓取是否成功（一般業端點）。還沒抓過時回 False。"""
    return bool(_cache_get("profitability_quality_otc_fetch_ok"))


def profitability_quality_fetch_ok() -> bool:
    """★ 新增：2026-09-28（三態資料品質，item 2）——回傳「最近一次
    fetch_profitability_quality_map() 是否至少有一個子分類端點抓成功」。
    False 時，某檔股票在 map 裡查不到，是因為「這次資料源整體抓失敗」
    （unavailable），不是「這檔本來就不在涵蓋範圍」（not_covered，例如
    上櫃或異業分類）；呼叫端（scanner.py）拿這個搭配 q is None 組出
    checked/not_covered/unavailable 三態。還沒呼叫過
    fetch_profitability_quality_map() 之前保守回傳 False。"""
    c = _cache_get("profitability_quality_fetch_ok")
    return bool(c) if c is not None else False


def _derive_single_quarter(cum_now: Dict, cum_prev: Optional[Dict], quarter: int) -> Dict:
    """把「累計數」反推成「單季數」。TWSE 這幾個季報端點的 revenue/gross_
    profit/operating_income 都是「今年至該季為止的累計數」，不是單季數字
    （2026-09-28 使用者拿台灣50比對台積電法說會公布的單季毛利率67.7%，
    系統原本算出來是67.03%，兩者的量級差異就是「累計 vs 單季」造成的——
    revenue攔位是法說會公布單季營收的將近兩倍，符合「上半年累計」）。
    第一季（quarter==1）本身就是單季，不用減；其餘季別要用「這一季累計」
    減去「上一季累計」（cum_prev，必須是同一年度的上一季，呼叫端要保證
    這點），減不出來（cum_prev缺某個欄位）的部分就是 None，不是0。"""
    if quarter == 1 or cum_prev is None:
        return cum_now
    out = {}
    for k in ("revenue", "gross_profit", "operating_income"):
        v_now, v_prev = cum_now.get(k), cum_prev.get(k)
        out[k] = (v_now - v_prev) if (v_now is not None and v_prev is not None) else None
    return out


def _margin_from_single(single: Dict) -> tuple:
    revenue = single.get("revenue")
    gross_margin = (round(single["gross_profit"] / revenue * 100, 2)
                     if (single.get("gross_profit") is not None and revenue) else None)
    op_margin = (round(single["operating_income"] / revenue * 100, 2)
                  if (single.get("operating_income") is not None and revenue) else None)
    return gross_margin, op_margin


def _finite(v):
    try:
        f = float(v)
        return f if math.isfinite(f) else None
    except (TypeError, ValueError):
        return None


def _otc_margin(single: Dict) -> tuple:
    """上櫃策略用：單季分母（營收或淨收益）必須是有限正數，否則比率留空——累計營收被下修時反推的單季營收
    可能 ≤0，算出的比率沒有意義，不能拿來判定「營業虧損」（Codex 第 2 輪審查重現：營業利益為正卻被判 −10%）。"""
    rev = _finite((single or {}).get("revenue"))
    if rev is None or rev <= 0:
        return None, None
    gp, oi = _finite(single.get("gross_profit")), _finite(single.get("operating_income"))
    return (round(gp / rev * 100, 2) if gp is not None else None,
            round(oi / rev * 100, 2) if oi is not None else None)


def _otc_strategy_quality(code: str, info: Dict) -> Dict:
    """★ 2026-12-02 STRAT-1202-OTCFUND（Codex 審查）：選股用的上櫃獲利品質必須和上市同一口徑——用「單季」營益率，
    不拿年初累計數冒充本季（Q2 起累計與單季可能正負相反）。上櫃另存一組季度累計快照（鍵 `代號@OTC`，
    不與上市快照混用，避免轉板股混期），由前一季累計反推本季；反推不出時單季與趨勢都留空、累計營益率不提供給評分。"""
    info = dict(info)
    cum_pct = info.get("operating_margin_pct")
    info["operating_margin_pct_cum"] = cum_pct                 # 透明保留「截至本季累計」，評分不用
    info["operating_margin_pct"] = None
    info["gross_margin_chg"] = info["operating_margin_chg"] = None
    info["gross_margin_pct_single_q"] = info["operating_margin_pct_single_q"] = None
    for k in ("revenue", "gross_profit", "operating_income"):
        info[k] = _finite(info.get(k))
    period = info.get("period", "")
    try:
        year, quarter = (int(x) for x in str(period).split("Q", 1))
    except (ValueError, TypeError):
        return info
    cum_now = {k: info.get(k) for k in ("revenue", "gross_profit", "operating_income")}
    key = f"{code}@OTC"
    try:
        from state_store import store
        # 營收（淨收益）與營業利益兩欄有值才寫：金融業（證券、金控、銀行）本來就沒有毛利科目，不能因此不存
        if cum_now["revenue"] is not None and cum_now["operating_income"] is not None:
            if cum_now["gross_profit"] is not None:
                store.save_quarterly_margin(key, period, info.get("gross_margin_pct"), cum_pct,
                                            cum_now["revenue"], cum_now["gross_profit"], cum_now["operating_income"])
            else:
                # 同一季已有的有效欄位不被這次的缺值覆寫（例如先存了毛利、後來的列缺毛利；Codex 第 4 輪）
                old = store.get_quarterly_margin_snapshot(key, period) or {}
                if old.get("cum_gross_profit") is None:
                    store.save_quarterly_margin(key, period, None, cum_pct, cum_now["revenue"], None, cum_now["operating_income"])
                elif (_finite(old.get("cum_revenue")) == cum_now["revenue"]
                      and _finite(old.get("cum_operating_income")) == cum_now["operating_income"]):
                    cum_now["gross_profit"] = old.get("cum_gross_profit")   # 同一版本（營收、營業利益都相同）才沿用已存的毛利
                # 否則：財報已修正但這次缺毛利 → 不動原快照，本季毛利率與其趨勢留空，避免新舊版本混用（Codex 第 5 輪）
        if quarter == 1:
            single_now = cum_now                                   # 第 1 季累計＝單季
        else:
            prev1 = store.get_quarterly_margin_snapshot(key, f"{year}Q{quarter - 1}")
            if prev1 is None:
                return info                                        # 沒有上一季可反推：留空，不用累計數
            prev1_cum = {"revenue": prev1.get("cum_revenue"), "gross_profit": prev1.get("cum_gross_profit"),
                         "operating_income": prev1.get("cum_operating_income")}
            single_now = _derive_single_quarter(cum_now, prev1_cum, quarter)
        gm_now, om_now = _otc_margin(single_now)
        info["gross_margin_pct_single_q"], info["operating_margin_pct_single_q"] = gm_now, om_now
        # 趨勢：需要上一季的單季值（上一季快照沿用上面讀到的 prev1／prev1_cum）
        if quarter >= 2:
            prev2 = None if quarter - 1 < 2 else store.get_quarterly_margin_snapshot(key, f"{year}Q{quarter - 2}")
            if quarter - 1 == 1 or prev2 is not None:
                p2 = ({"revenue": prev2.get("cum_revenue"), "gross_profit": prev2.get("cum_gross_profit"),
                       "operating_income": prev2.get("cum_operating_income")} if prev2 else None)
                gm_p, om_p = _otc_margin(prev1_cum if quarter - 1 == 1 else _derive_single_quarter(prev1_cum, p2, quarter - 1))
                if gm_now is not None and gm_p is not None:
                    info["gross_margin_chg"] = round(gm_now - gm_p, 2)
                if om_now is not None and om_p is not None:
                    info["operating_margin_chg"] = round(om_now - om_p, 2)
    except Exception as e:
        logger.warning(f"_otc_strategy_quality({code}): {e}")
    return info


NET_INCOME_YOY_MIN_BASE = 1.0   # 去年同期累計淨利（千元）須 > 此值才算年增率；≤ 0 屬「轉盈／虧損」，年增率無意義


def net_income_yoy(cum_now, ly_snap: Optional[Dict]) -> Dict:
    """回傳 {net_income_yoy_pct, net_income_ly, net_income_yoy_note}。只用官方季報累計淨利。"""
    ly = (ly_snap or {}).get("cum_net_income")
    out = {"net_income_yoy_pct": None, "net_income_ly": ly, "net_income_yoy_note": None}
    if cum_now is None:
        out["net_income_yoy_note"] = "本期淨利無資料"
    elif ly_snap is None or ly is None:
        out["net_income_yoy_note"] = "尚無去年同期官方季報快照（資料累積中）"
    elif ly <= NET_INCOME_YOY_MIN_BASE:
        out["net_income_yoy_note"] = "去年同期虧損或趨近於零，年增率不具意義"
    else:
        out["net_income_yoy_pct"] = round((cum_now - ly) / ly * 100, 1)
    return out


def get_profitability_quality(code: str, include_otc: bool = False, strategy: bool = False) -> Optional[Dict]:
    """對外接口：只針對「單一檔股票」做資料庫讀寫來算季度趨勢，供 scanner.py
    對候選訊號逐檔呼叫用——絕對不要在全市場迴圈裡呼叫這個函式（見上方
    fetch_profitability_quality_map() 的效能教訓），只給已經篩到候選名單的
    個股用。回傳格式同 fetch_profitability_quality_map() 的單檔內容，外加
    gross_margin_chg/operating_margin_chg——這兩個是「反推出單季數字後」
    跟上一個單季比較的變化量（百分點），不是直接拿累計數的比率相減（見
    _derive_single_quarter() 說明，這是2026-09-28驗證台灣50數據時發現的
    修正，原本是直接拿累計比率相減，Q2 vs Q1還好，Q3 vs Q2這種會被多一季
    累計進去稀釋，不夠嚴謹）。缺歷史資料可比較時兩個 chg 欄位是 None，
    不是0——「沒有資料」和「持平」是兩回事。這檔股票在
    fetch_profitability_quality_map() 裡沒有資料（例如上櫃、異業分類）
    時回傳 None。"""
    info = fetch_profitability_quality_map().get(code)
    # ★ 2026-12-02：上櫃另一張表（fetch_profitability_quality_map_otc）。選股掃描／基本面評分（scanner、
    # fund_score、shadow）不帶 include_otc → 行為與原本完全相同；只有個股頁顯示、AI 整理帶 include_otc=True。
    if not info and include_otc:
        info = fetch_profitability_quality_map_otc().get(code)
        if info and strategy:
            return _otc_strategy_quality(code, info)   # 選股用：單季口徑（STRAT-1202-OTCFUND）
        if info:
            # 上櫃顯示用：只回當期水準，不讀寫共用的季度快照（那份快照也給上市評分反推單季用；
            # 轉板股若混入上櫃期間的快照會間接改變策略輸入——Codex 2026-12-02 第 2 輪）
            return dict(info, gross_margin_chg=None, operating_margin_chg=None)
    if not info:
        return None
    if not include_otc and str(info.get("source", "")).startswith("tpex_openapi"):
        return None
    info = dict(info)  # 複製一份，避免修改到共用快取裡的物件
    # 12/27：保險業（IFRS 17）的營收、成本欄位不是傳統定義，累計比率早已設為不適用；下面用累計金額反推的單季比率
    # 同樣沒有意義（會出現 −267%、440%），畫面不顯示，評分與掃描也不計分（站主 12/27 核准 STRAT-1227-INSMARGIN）。
    _ratio_na = info.get("industry_type") == "ins"
    period = info.get("period", "")
    if not period or "Q" not in period:
        return info
    try:
        year_str, quarter_str = period.split("Q", 1)
        year, quarter = int(year_str), int(quarter_str)
    except (ValueError, IndexError):
        return info
    cum_now = {"revenue": info.get("revenue"), "gross_profit": info.get("gross_profit"),
               "operating_income": info.get("operating_income")}
    try:
        from state_store import store
        # 存這一期的「累計原始數字」，讓下一季呼叫時可以反推單季——
        # gross_margin_pct/operating_margin_pct 這裡存的是累計比率，只是
        # 給人工查資料庫時參考用，真正拿來算 trend 的是 cum_* 三個原始欄位。
        store.save_quarterly_margin(code, period, info.get("gross_margin_pct"), info.get("operating_margin_pct"),
                                     cum_now.get("revenue"), cum_now.get("gross_profit"), cum_now.get("operating_income"),
                                     cum_net_income=info.get("net_income"))
        # ★ 2026-12-03 STRAT-1203-FINGROWTH：累計淨利年增（本期累計 vs 去年同期累計，兩者都是官方季報、
        # 存在本系統的快照）。去年同期沒有快照、或去年同期淨利 ≤ 0（基期為負或零，年增率沒有意義）時為 None。
        _ni_yoy = net_income_yoy(info.get("net_income"),
                                 store.get_quarterly_margin_snapshot(code, f"{year - 1}Q{quarter}"))
        info.update(_ni_yoy)
        if _ratio_na:
            return info

        prev1 = None if quarter == 1 else store.get_quarterly_margin_snapshot(code, f"{year}Q{quarter - 1}")
        if prev1 is None:
            return info  # 沒有上一季資料可反推單季，當期水準照樣回傳，trend留空

        prev1_cum = {"revenue": prev1.get("cum_revenue"), "gross_profit": prev1.get("cum_gross_profit"),
                     "operating_income": prev1.get("cum_operating_income")}
        single_now = _derive_single_quarter(cum_now, prev1_cum, quarter)

        prev2 = None if quarter <= 2 else store.get_quarterly_margin_snapshot(code, f"{year}Q{quarter - 2}")
        prev2_cum = ({"revenue": prev2.get("cum_revenue"), "gross_profit": prev2.get("cum_gross_profit"),
                      "operating_income": prev2.get("cum_operating_income")} if prev2 else None)
        # ★ 2026-11-29 資料源備援 B13（使用者核准）：上一季是 Q2 以後、卻缺「上上季」快照時，反推不出
        # 上一季的單季值。原本 _derive_single_quarter 會直接回傳「上一季累計」，等於拿本季單季對上一季累計
        # 比較（Q3 對上半年），趨勢失真。改為趨勢留空（None，不是 0），單季水準照常提供。
        if quarter - 1 >= 2 and prev2_cum is None:
            single_prev = {"revenue": None, "gross_profit": None, "operating_income": None}
        else:
            single_prev = _derive_single_quarter(prev1_cum, prev2_cum, quarter - 1)

        gm_now, om_now = _margin_from_single(single_now)
        gm_prev, om_prev = _margin_from_single(single_prev)
        if gm_now is not None and gm_prev is not None:
            info["gross_margin_chg"] = round(gm_now - gm_prev, 2)
        if om_now is not None and om_prev is not None:
            info["operating_margin_chg"] = round(om_now - om_prev, 2)
        # 附上反推出來的單季水準，跟原本 info 裡的「累計水準」分開放，
        # 呼叫端要展示「這一季真正的單季毛利率」時用這兩個新欄位，不要
        # 誤用 gross_margin_pct/operating_margin_pct（那兩個是累計）。
        info["gross_margin_pct_single_q"] = gm_now
        info["operating_margin_pct_single_q"] = om_now
    except Exception as e:
        logger.warning(f"get_profitability_quality({code}): 季度趨勢比對失敗（不影響當期資料，trend 留空): {e}")
    return info


# ════════════════════════════════════════════════
# 重大訊息公告（紅旗關鍵字，軟性扣分＋顯示，不做硬性排除）
# ════════════════════════════════════════════════
# ★ 新增：2026-09-28——使用者要求接「重大訊息公告」。TWSE OpenAPI 的
# opendata/t187ap04_L（上市公司每日重大訊息）欄位已實測確認：公司代號/
# 公司名稱/發言日期/主旨/說明 等。這個端點只回傳「最近幾天」的公告（實測
# 抓到的是最新一批，官方文件沒明講確切保留天數），不是完整歷史，所以只能
# 當「近期有沒有負面重大訊息」的即時訊號，不能拿來做統計；只做上市公司，
# 上櫃公司對應資料源還沒找到。
_MATERIAL_NEWS_CACHE_TTL_SEC = 3600 * 6  # 重大訊息即時性較高，6小時重抓一次

# 只挑「已發生、方向明確偏負面」的字詞，刻意不做「正面關鍵字加分」——
# 像「股利分派」「董事會決議」「名稱變更」這類中性/正面公告本來就佔多數，
# 重大訊息公告的本質是風險揭露用途，拿來當加分理由容易本末倒置。這份
# 清單一定會有一定比例的誤判（關鍵字出現在無關語境，例如「內部控制」也
# 可能出現在「強化內部控制」這種正面語境），所以底下評分邏輯是小幅扣分
# 而不是直接排除（設計理由見 scanner.py 對應段落）。
MATERIAL_NEWS_NEGATIVE_KEYWORDS = [
    "存款不足", "跳票", "聲請重整", "破產", "下市", "停止買賣", "全額交割",
    "掏空", "淘空", "檢調", "搜索", "起訴", "收押", "重大訴訟", "重大裁罰",
    "財報重編", "更換簽證會計師", "董事長辭職", "總經理辭職", "財務長辭職",
    "內部控制", "重大缺失", "存貨跌價", "重大虧損", "停工", "資產減損",
    "信用評等調降",
]

def _material_news_backup() -> tuple:
    """12/30（站主核准）：證交所抓不到或回空清單時，依序用公開資訊觀測站的同一張表、本站存檔的最近一個發言日。
    存檔的 ok 是 False：命中的照樣擋，但之後的新公告沒有查到，訊號仍標「本次無法取得」。"""
    try:
        import backup_sources
        import material_news as mn
        from data_fetcher import recent_open_days
        raw = backup_sources.listed_news() or []
        rows = [x for x in (mn.parse_row(d, "上市") for d in raw) if x]
        # 檔案的出表日比前一個交易日還舊：命中的照擋，但不算查過最新公告
        day = max((mn._roc_date(d.get("出表日期")) or "" for d in raw), default="").replace("-", "")
        ok = day >= recent_open_days(2)[-1]
        if not rows:
            rows, ok = mn.latest_archived("上市"), False
    except Exception as e:
        logger.warning(f"重大訊息備援：{type(e).__name__} {str(e)[:100]}")
        return {}, False
    out: Dict[str, List[Dict]] = {}
    for x in rows:
        if any(kw in x["subject"] for kw in MATERIAL_NEWS_NEGATIVE_KEYWORDS):
            y, m, d = x["date"].split("-")                          # 日期維持證交所的民國寫法，畫面與排序不變
            out.setdefault(x["code"], []).append({"date": f"{int(y) - 1911}{m}{d}", "subject": x["subject"]})
    if rows:
        logger.warning(f"重大訊息：改用{'公開資訊觀測站' if ok else '本站存檔'} {rows[0]['date']} 的 {len(rows)} 筆，負面關鍵字命中 {len(out)} 檔")
    return out, bool(rows) and ok


def _fetch_material_news_map() -> tuple:
    """證交所優先；抓不到或整份空白（平常每天都有上百筆）時用備援。"""
    res, ok, n = _fetch_material_news_official()    # n＝官方回了幾筆
    if ok and n:
        return res, ok
    return _material_news_backup()          # 整份空白不算查過：沒有備援時 ok 是 False


def _fetch_material_news_official() -> tuple:
    """上市公司每日重大訊息，命中負面關鍵字的才保留。回傳 (result, ok)——
    ★ 新增：2026-09-28（三態資料品質，item 2）：ok=False 代表這次抓取本身
    失敗（HTTP錯誤／例外），這時 result 一定是空字典。呼叫端要能分辨
    「抓取失敗、根本沒查」跟「抓到了、確認沒有負面重大訊息」這兩種情況，
    不能讓兩者在下游看起來一樣（都是「這檔不在 result 裡」）。"""
    url = "https://openapi.twse.com.tw/v1/opendata/t187ap04_L"
    try:
        r = source_client.get(url, headers=HEADERS, timeout=15, share=60)
        if r.status_code != 200:
            logger.warning(f"_fetch_material_news_map: HTTP {r.status_code}")
            return {}, False, 0
        result: Dict[str, List[Dict]] = {}
        data = r.json() or []
        for row in data:
            # ★ 2026-11-30：證交所欄位名稱是「主旨 」（尾端多一個空格），原本用「主旨」讀到的全是空值，
            # 負面重大訊息一筆都沒抓到、卻回報抓取成功（掃描的重大訊息扣分因此靜默失效）。欄位名稱一律去空白。
            row = {str(k).strip(): v for k, v in (row or {}).items()}
            code = (row.get("公司代號") or "").strip()
            subject = (row.get("主旨") or "").strip()
            if not code or not subject:
                continue
            if any(kw in subject for kw in MATERIAL_NEWS_NEGATIVE_KEYWORDS):
                result.setdefault(code, []).append({
                    "date": row.get("發言日期", ""),
                    "subject": subject,
                })
        rows = [{str(k).strip(): v for k, v in (x or {}).items()} for x in data]
        if data and not any(str(x.get("主旨") or "").strip() and str(x.get("公司代號") or "").strip() for x in rows):
            logger.error("_fetch_material_news_map: 有資料但沒有任何一筆同時讀得到公司代號與主旨（欄位可能改名），視為抓取失敗")
            return {}, False, 0
        logger.info(f"重大訊息（負面關鍵字命中）：{len(result)} 檔")
        return result, True, len(data)
    except Exception as e:
        logger.warning(f"_fetch_material_news_map: {e}")
        return {}, False, 0


def fetch_all_news_rows_with_status() -> tuple:
    """上市公司「全部」重大訊息（不只負面關鍵字），10 分鐘快取。回傳 (rows, source_ok)。
    ★ 2026-11-12（承接 feature/daily-report-news-ai 分支）：原本來源讀取失敗與「今天沒有公告」
    都回空清單，報告因此可能把抓不到說成沒有公告。source_ok 讓呼叫端能如實區分兩者。"""
    cached = _cache_get("all_news_rows")
    if cached is not None:
        return cached, bool(_cache_get("all_news_rows_ok"))
    rows = []; ok = False
    try:
        r = source_client.get("https://openapi.twse.com.tw/v1/opendata/t187ap04_L", headers=HEADERS, timeout=15, share=60)
        if r.status_code == 200:
            ok = True
            for row in r.json():
                row = {str(k).strip(): v for k, v in (row or {}).items()}   # ★ 2026-11-30：「主旨 」尾端空格
                code = (row.get("公司代號") or "").strip()
                subject = (row.get("主旨") or "").strip()
                if not code or not subject:
                    continue
                rows.append({"code": code, "name": (row.get("公司名稱") or "").strip(),
                             "date": row.get("發言日期", ""), "time": row.get("發言時間", ""),
                             "subject": subject,
                             "negative": any(kw in subject for kw in MATERIAL_NEWS_NEGATIVE_KEYWORDS)})
        else:
            logger.warning(f"fetch_all_news_rows: HTTP {r.status_code}")
    except Exception as e:
        logger.warning(f"fetch_all_news_rows: {e}")
        ok = False
    if not rows:                    # 官方清單正常不會是空的：改讀公開資訊觀測站同一張表，也沒有就算沒讀到
        try:
            import backup_sources
            from material_news import parse_row
            rows = [{"code": x["code"], "name": x["name"], "subject": x["subject"], "time": x["time"].replace(":", ""),
                     "date": f"{int(x['date'][:4]) - 1911}{x['date'][5:7]}{x['date'][8:]}",       # 維持證交所的民國寫法
                     "negative": any(kw in x["subject"] for kw in MATERIAL_NEWS_NEGATIVE_KEYWORDS)}
                    for x in (parse_row(d, "上市") for d in backup_sources.listed_news() or []) if x]
        except Exception as e:
            logger.warning(f"fetch_all_news_rows 備援：{type(e).__name__}")
        ok = bool(rows)
    rows = _cache_set("all_news_rows", rows)
    _cache_set("all_news_rows_ok", ok)
    return rows, ok


def fetch_all_news_rows() -> List[Dict]:
    """相容既有呼叫端：只回重大訊息列（供持股／觀察清單／有效訊號的即時公告提醒）。"""
    return fetch_all_news_rows_with_status()[0]


def fetch_material_news_risk_map() -> Dict[str, List[Dict]]:
    """對外接口，加上快取。回傳 {代號: [{date, subject}, ...]}，只涵蓋
    命中負面關鍵字的上市公司；沒命中或找不到資料的股票不會是這個 map
    的 key（呼叫端用 .get(code) 判斷「近期沒有負面重大訊息」）。這個函式
    本身涵蓋範圍只有上市（t187ap04_L 沒有上櫃對應端點），呼叫端要判斷
    「上櫃、本來就不在涵蓋範圍」請用 code 的市場別（例如月營收 map 的
    source 欄位），不要用這個函式的回傳值判斷涵蓋範圍。"""
    # 2026-10-06：原本用 `if c := ...` 判斷，「抓成功但沒有任何負面公告」的空 dict 會被當成沒快取，
    # 每次呼叫（/api/state 每 30 秒一次、重大訊息頁、個股頁）都重新打一次 TWSE（約 3–6 秒）。
    # 改成 is not None；抓取失敗時不快取，但 2 分鐘內不重打，避免來源掛掉時每次請求都卡住。
    c = _cache_get("material_news_risk_map")
    if c is not None:
        return c
    if (f := _cache_get("material_news_recent_fail")) is not None:
        return f["map"]                     # 12/30：這 2 分鐘內沿用存檔命中的名單，不回空
    result, ok = _fetch_material_news_map()
    _cache_set("material_news_fetch_ok", ok)
    if not ok:
        _cache_set("material_news_recent_fail", {"map": result})
        _TTL_OVERRIDE["material_news_recent_fail"] = 120
        return result
    return _cache_set("material_news_risk_map", result)


def material_news_fetch_ok() -> bool:
    """★ 新增：2026-09-28（三態資料品質，item 2）——回傳「最近一次
    fetch_material_news_risk_map() 抓取是否成功」。False 時，代表當次
    「沒命中」是因為根本沒抓到資料（fail-open，不是「查過確認乾淨」）；
    呼叫端（scanner.py）拿這個搭配月營收 source 欄位判斷的市場別，組出
    checked/not_covered/unavailable 三態。還沒呼叫過
    fetch_material_news_risk_map() 之前保守回傳 False（視為「不確定」，
    跟 fetch_market_regime() 保守失敗的設計原則一致）。"""
    c = _cache_get("material_news_fetch_ok")
    if c is None and _cache_get("material_news_risk_map") is not None:
        return True          # 結果快取還在（代表上次抓取成功），只是旗標的快取先到期
    return bool(c) if c is not None else False


# ── TODO（下一步，尚未實作，誠實列出目前的覆蓋率限制）──
# 1) 個股層級當沖比重（TWSE+TPEx）：官方 OpenAPI 目前確認只有 TWTB4U
#    （當日可當沖標的清單，沒有比重數字）跟 TPEx 市場層級彙總
#    （tpex_intraday_trading_statistics），2026-09-28 重新搜尋過一輪
#    （含 TWTBAU1/TWTBAU2 等關鍵字比對）依然沒找到官方 OpenAPI 的個股
#    當沖比重端點，暫時判定為「免費官方資料源不存在」，不是還沒找而已；
#    如果之後要做，大概率要走付費資料商或自行爬證交所非API網頁報表。
# 2) 獲利品質目前涵蓋上市「一般業/保險業/證券期貨業/金控業/銀行業」（見上方
#    fetch_profitability_quality_map 說明，2026-09-28 使用者反映金融業
#    抓不到資料後補上）。異業分類（mim）跟全部上櫃公司還沒有實作，這些
#    公司在 quality_map 裡沒有 key，不代表獲利沒問題。金控業/銀行業沒有
#    「毛利」概念，gross_margin_pct 固定是 None（不是資料缺漏，是這個概念
#    不適用），operating_margin_pct 用「稅前損益率」替代，跟一般業的
#    「營業利益率」定義不完全一樣，這點務必不要混為一談。
# 3) 重大訊息公告只做上市公司、只做關鍵字比對（不是語意判斷），一定有
#    一定比例的誤判，評分邏輯刻意設計成小幅扣分不是硬性排除（見
#    scanner.py 對應段落的設計理由）。
