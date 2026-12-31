"""個股研究的延伸資料：公司概況、外資（機構）持股比率、集保股權分散（大戶／散戶）。

全部使用免費官方／公開來源，依代號建全市場對照表、每日快取，單檔查詢只讀快取：
- 公司概況：TWSE OpenAPI t187ap03_L（上市）＋ TPEx mopsfin_t187ap03_O（上櫃）
- 外資及陸資持股比率：TWSE OpenAPI fund/MI_QFIIS（僅上市；上櫃官方無對應免費逐檔端點）
- 集保股權分散（大戶持股）：TDCC 集保戶股權分散表 OpenData（id=1-5，全市場、每週）

設計原則：
- 欄位用「關鍵字比對」而非寫死（官方中英文欄位名偶有差異），來源改版較不易整個壞掉。
- 任一來源失敗只影響該區塊，回傳 None／空，不丟例外；呼叫端已有優雅降級。
- 逐檔「前五大法人名單」「內部人逐筆交易」「分析師評級」台股沒有穩定的免費逐檔
  API，故本模組不提供（個股研究頁會明白標示未提供與原因），不以推估或假資料充數。
"""
import csv
import io
import logging
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Dict, Optional

import requests
from engine import client as source_client
import twse_http

logger = logging.getLogger(__name__)
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; TaiwanSignal/1.0)", "Accept": "application/json"}

TWSE_INFO_URL = "https://openapi.twse.com.tw/v1/opendata/t187ap03_L"
TPEX_INFO_URL = "https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap03_O"
TWSE_QFIIS_URL = "https://openapi.twse.com.tw/v1/fund/MI_QFIIS"
TDCC_DISPERSION_URL = "https://opendata.tdcc.com.tw/getOD.ashx?id=1-5"

_TTL = 12 * 3600
_cache = {}            # name -> {"at": ts, "data": any}
_locks = {}
_locks_guard = threading.Lock()


def _lock(name):
    with _locks_guard:
        lk = _locks.get(name)
        if lk is None:
            lk = _locks[name] = threading.Lock()
        return lk


_RETRY_SLEEP = 1.5     # 官方端點重試間隔（秒）；測試時設 0
_PARTIAL = {}          # name -> {失敗的市場 TSE/OTC}：本次建表有市場取不到，資料不完整


def _mark_partial(name: str, why: str, market: Optional[str] = None):
    """記下本次建表有哪個市場（TSE 上市／OTC 上櫃）取不到。"""
    _PARTIAL.setdefault(name, set()).add(market or "?")
    logger.warning(f"company_info {name} 部分來源取不到（{why}），先用其餘資料、10 分鐘後重試")


def _get_json(url: str, timeout=30, tries: int = 3):
    """官方 OpenAPI 取 JSON 清單；TPEx 偶爾回防爬蟲頁（非 JSON）或連線中斷，重試最多 tries 次。
    ★ 2026-12-02：原本一次失敗就整個上櫃市場缺資料，而且整張表（只剩上市）被快取 12 小時
    ——這是「冷門股（多在上櫃）資料比熱門股少」的主因之一。"""
    last = None
    for i in range(tries):
        try:
            r = source_client.get(url, headers=HEADERS, timeout=timeout, share=60)
            if r.ok:
                j = r.json()
                if isinstance(j, list):
                    if j:
                        return j
                    raise RuntimeError(f"{url.rsplit('/', 1)[-1]}: 空清單")     # 端點正常但沒資料：不重試
                last = "格式不符"
            else:
                last = f"HTTP {r.status_code}"
        except RuntimeError:
            raise
        except Exception as e:
            last = type(e).__name__
        if i + 1 < tries:
            time.sleep(_RETRY_SLEEP * (i + 1))
    raise RuntimeError(f"{url.rsplit('/', 1)[-1]}: {last}")


def tdcc_expected(now, hour: int) -> str:
    """現在應該已經公布的集保資料日（YYYY-MM-DD）。每週一期，資料日是那一週最後一個交易日：週五休市就是前一個交易日。
    週五 hour 點前本週這一期還不一定出來，先看上一週。"""
    back = (now.weekday() - 4) % 7
    if back == 0 and now.hour < hour:
        back = 7
    fri = now - timedelta(days=back)
    from data_fetcher import prev_trading_day
    return prev_trading_day(fri + timedelta(days=1)) or fri.strftime("%Y-%m-%d")


def _ttl_of(name, ent) -> int:
    """★ 2026-12-03：集保股權分散每週公布一次（通常週五傍晚，資料日期＝週五）。手上的資料若比「最近一次應已公布的
    週五」舊，快取縮成 1 小時，公布後很快就換成新的；已是最新的一期就照原本 12 小時。"""
    if name != "tdcc" or not ent:
        return _TTL
    d = (ent.get("data") or {}).get("date") if isinstance(ent.get("data"), dict) else None
    try:
        have = datetime.strptime(str(d)[:8], "%Y%m%d").date()
    except (TypeError, ValueError):
        return 3600
    return 3600 if have.isoformat() < tdcc_expected(datetime.now(timezone(timedelta(hours=8))), 20) else _TTL


def _fresh(name, ent) -> bool:
    if not ent:
        return False
    # ★ 12/05 Codex 稽核 #15：失敗或只取到部分時記下「下次重試時間」，在那之前一律用手上的資料。
    # 原本靠回推 at 來達成退避，但集保的期限可能縮成 1 小時，回推後立刻又算過期，每個個股頁都重打 30 秒的請求。
    if ent.get("retry_at") is not None:
        return time.time() < ent["retry_at"]
    return time.time() - ent["at"] < _ttl_of(name, ent)


_WEB_WAIT = 3.0             # 網頁請求最多等幾秒（手上完全沒有資料時）


def _cached(name, builder):
    """★ 2026-12-27：網頁請求不陪等官方端點（單一端點逾時 30 秒×重試 3 次）：背景抓（同一份同時只抓一次），
    手上有上一份就先用（每筆標 stale），沒有就最多等 _WEB_WAIT 秒，仍等不到丟 req_budget.Pending——
    呼叫端要說「讀取中」，不可當成查無資料。排程與背景工作照舊同步。"""
    ent = _cache.get(name)
    if _fresh(name, ent):
        return ent["data"]
    import req_budget as _rb
    if _rb.in_request():
        old = (ent or {}).get("data")
        try:
            return _rb.run(f"company_info:{name}", lambda: _cached_sync(name, builder), 0.5 if old else _WEB_WAIT,
                           join_budget=0.0 if old else None)
        except _rb.Pending:
            if not old:
                raise
            return {k: (dict(v, stale=True) if isinstance(v, dict) else v) for k, v in old.items()} \
                if isinstance(old, dict) else old
    return _cached_sync(name, builder)


def _cached_sync(name, builder):
    ent = _cache.get(name)
    if _fresh(name, ent):
        return ent["data"]
    with _lock(name):
        ent = _cache.get(name)
        if _fresh(name, ent):
            return ent["data"]
        retry_in = None
        _PARTIAL.pop(name, None)
        try:
            data = builder()
            if not data:
                retry_in = 1800
            elif name == "tdcc" and isinstance(data, dict) and data.get("stale") is True:
                retry_in = 120                       # 12/05：用的是資料庫備份（來源失敗）→ 2 分鐘後再試，不當成功快取 12 小時                      # 空結果：可能本來就沒資料，也可能來源暫時無回應 → 30 分鐘後再試
            elif name in _PARTIAL:
                # 只取到部分市場：只把「失敗那個市場」的舊資料留下來並標 stale（成功市場一律用新資料，
                # 已消失的代號不會被舊表帶回來），10 分鐘後再重抓。舊資料保留它原本的日期欄位。
                failed = _PARTIAL.pop(name)
                old = (ent or {}).get("data")
                if isinstance(old, dict) and isinstance(data, dict):
                    for k, v in old.items():
                        if k not in data and isinstance(v, dict) and (v.get("market") in failed or "?" in failed):
                            data[k] = dict(v, stale=True)
                _cache[name] = {"at": time.time() - _TTL + 600, "data": data, "retry_at": time.time() + 600,
                                "fetched_at": (ent or {}).get("fetched_at")}
                return data
        except Exception as e:
            logger.warning(f"company_info {name}: {e}")
            data = None
            retry_in = 120                           # 抓取失敗：2 分鐘後再試
        if retry_in is not None and (ent or {}).get("data"):
            data = ent["data"]                       # 失敗時沿用舊快取（若有），每筆標 stale（Codex 2026-12-02）
            if isinstance(data, dict):
                data = {k: (dict(v, stale=True) if isinstance(v, dict) else v) for k, v in data.items()}
        _PARTIAL.pop(name, None)
        # ★ 2026-11-29 資料源備援總檢查 A9：原本失敗時把時間戳重設成「現在」，舊資料被當成新的用 12 小時、不再重試。
        # 改為保留原本取得時間（fetched_at）並提早重試。
        at = time.time() if retry_in is None else time.time() - _TTL + retry_in
        _cache[name] = {"at": at, "data": data,
                        "retry_at": None if retry_in is None else time.time() + retry_in,
                        "fetched_at": time.time() if retry_in is None else (ent or {}).get("fetched_at")}
        return data


def _find_key(d: dict, *subs):
    """在 dict 的 key 裡找第一個包含任一子字串的 key（不分大小寫），容忍官方欄位改名。"""
    for k in d.keys():
        ks = str(k)
        for s in subs:
            if s in ks:
                return k
    return None


def _num(v):
    try:
        return float(str(v).replace(",", "").replace("%", "").strip())
    except Exception:
        return None


# ───────────────────────── 公司概況 ─────────────────────────
def _mops_rows(table: str, market: str, enough) -> list:
    """公開資訊觀測站開放資料檔裡的同一張表（12/30）：主來源這次失敗才問。抓不到或不合用丟例外。
    enough(列) 由呼叫端檢查內容，例如不可以比手上的少太多或期別比較舊。"""
    import backup_tw
    rows = backup_tw.mops_table(table, market)
    if not rows:
        raise RuntimeError("備援也沒有資料")
    enough(rows)
    return rows


def _held(name: str, market: str) -> list:
    """手上這個市場的上一份。"""
    m = (_cache.get(name) or {}).get("data")
    return [v for v in m.values() if isinstance(v, dict) and v.get("market") == market] if isinstance(m, dict) else []


def _build_profile_map() -> Dict[str, dict]:
    out: Dict[str, dict] = {}

    def enough(mk):
        def check(rows):
            n, old = len({r["公司代號"] for r in rows if r["公司代號"].isdigit()}), len(_held("profile", mk))
            if n < 0.9 * old:
                raise RuntimeError(f"備援只有 {n} 家，手上有 {old} 家")
            if not all(r["產業別"].isdigit() for r in rows if r["產業別"]):      # 全站用產業代碼對照名稱
                raise RuntimeError("備援的產業別不是代碼")
        return check

    def ingest(rows, market):
        if not isinstance(rows, list) or not rows:
            raise RuntimeError("公司基本資料空清單")
        if not all(isinstance(r, dict) for r in rows):       # 先整份確認再寫入，失敗時才不會留下半份和備援混在一起
            raise RuntimeError("公司基本資料有格式不符的列")
        sample = rows[0]
        k_code = _find_key(sample, "公司代號", "SecuritiesCompanyCode", "Code", "代號")
        if not k_code:
            raise RuntimeError("公司基本資料欄位不符（找不到公司代號）")
        k_name = _find_key(sample, "公司簡稱", "公司名稱", "CompanyName", "簡稱", "名稱")
        k_ind = _find_key(sample, "產業別", "Industry")
        k_est = _find_key(sample, "成立日期", "Establishment")
        k_list = _find_key(sample, "上市日期", "上櫃日期", "興櫃", "ListingDate", "掛牌")
        k_cap = _find_key(sample, "實收資本額", "Capital", "資本額")
        k_chair = _find_key(sample, "董事長", "Chairman")
        k_ceo = _find_key(sample, "總經理", "GeneralManager", "President")
        k_spk = _find_key(sample, "發言人", "Spokesman")
        k_web = _find_key(sample, "網址", "WebSite", "Website", "URL")
        k_biz = _find_key(sample, "主要經營業務", "營業項目", "經營業務", "Business")
        k_iss = _find_key(sample, "已發行普通股數", "IssueShares")
        for r in rows:
            code = str(r.get(k_code, "")).strip()
            if not code or not code.isdigit():
                continue
            out[code] = {
                "code": code, "market": market,
                "name": str(r.get(k_name, "")).strip() if k_name else None,
                "industry": str(r.get(k_ind, "")).strip() if k_ind else None,
                "established": str(r.get(k_est, "")).strip() if k_est else None,
                "listed": str(r.get(k_list, "")).strip() if k_list else None,
                "capital": _num(r.get(k_cap)) if k_cap else None,
                "chairman": str(r.get(k_chair, "")).strip() if k_chair else None,
                "ceo": str(r.get(k_ceo, "")).strip() if k_ceo else None,
                "spokesman": str(r.get(k_spk, "")).strip() if k_spk else None,
                "website": str(r.get(k_web, "")).strip() if k_web else None,
                "business": (str(r.get(k_biz, "")).strip() or None) if k_biz else None,
                "issued_shares": _num(r.get(k_iss)) if k_iss else None,
            }

    for url, mk in ((TWSE_INFO_URL, "TSE"), (TPEX_INFO_URL, "OTC")):
        try:
            ingest(_get_json(url), mk)
        except Exception as e:
            try:
                ingest(_mops_rows("t187ap03", mk, enough(mk)), mk)
                logger.warning(f"公司基本資料（{mk}）：{e}，改用公開資訊觀測站開放資料檔")
                for v in out.values():
                    if v["market"] == mk:
                        v["source"] = "公開資訊觀測站開放資料檔"
            except Exception as e2:
                _mark_partial("profile", f"{mk}: {e}；{e2}", mk)
    return out


def get_profile(code: str) -> Optional[dict]:
    return (_cached("profile", _build_profile_map) or {}).get(str(code).strip())


# ──────────────────── 外資及陸資持股比率（機構持比） ────────────────────
# 修正（2026-10-11）：原本打 openapi.twse.com.tw/v1/fund/MI_QFIIS（dict 陣列）在
# 正式站取不到資料。逐檔外資持股比率的正式來源是 TWSE「報表」端點
# www.twse.com.tw/fund/MI_QFIIS?response=json&selectType=ALL，回應為
# {stat, date, fields:[欄名...], data:[[值...], ...]} 的「表頭＋列陣列」格式
# （與 T86／MI_MARGN 同一家族，程式他處已證實可從 Render 取得）。改用 fields
# 動態定位欄位（不寫死索引），比較不怕官方調整欄序。
def _col_idx(fields, *subs, exclude=()):
    for i, f in enumerate(fields):
        fs = str(f)
        if any(s in fs for s in subs) and not any(x in fs for x in exclude):
            return i
    return None


# ★ 2026-11-12：證交所多數 API 已遷至 /rwd/zh/ 路徑；先試現行端點，舊路徑保留為備援。
_QFIIS_URLS = (
    "https://www.twse.com.tw/rwd/zh/fund/MI_QFIIS?response=json&selectType={st}&date={ds}",
    "https://www.twse.com.tw/fund/MI_QFIIS?response=json&selectType={st}&date={ds}",
)
# ★ 2026-11-12（#205 後線上日誌）：回應其實是舊版頂層 fields/data 結構（頂層欄位
# ['data','date','fields','notes','selectType','stat','title','total']），但 selectType=ALL
# 時 data 為空、stat 仍是 OK——兩端點、連續三個交易日皆同，屬查詢參數問題而非當日無資料。
# 依序試「全部（不含權證、牛熊證）」與「全部」兩種分類代碼；仍空則記下 total／title。
_QFIIS_SELECT_TYPES = ("ALLBUT0999", "ALL")


def _qfiis_tables(j: dict) -> list:
    """同時支援頂層 fields/data 與 tables[*].fields/data 兩種證交所回應格式。
    更正（#205 上線後線上日誌）：MI_QFIIS 實際回的是頂層 fields/data，只是 selectType=ALL 時
    data 為空——tables 格式為推定、並非根因；保留支援僅為相容，根因修正見 _QFIIS_SELECT_TYPES。"""
    out = []
    if j.get("data"):
        out.append((j.get("fields") or [], j.get("data")))
    for t in (j.get("tables") or []):
        if isinstance(t, dict) and t.get("data"):
            out.append((t.get("fields") or [], t.get("data")))
    return out


def _parse_qfiis(j: dict, ds: str, fields=None, rows=None) -> dict:
    if fields is None:
        fields = j.get("fields") or []
    if rows is None:
        rows = j.get("data") or []
    ci = _col_idx(fields, "證券代號", "代號", "Code")
    ri = _col_idx(fields, "持股比率", "Percentage of shares", exclude=("可投資", "尚可", "available"))
    cei = _col_idx(fields, "上限", "available investment")
    hi = _col_idx(fields, "持有股數", "number of shares", exclude=("可投資", "尚可", "available"))
    if ri is None:
        return {}
    if ci is None:
        ci = 0                          # 退而求其次：代號多半在第 0 欄
    m = {}
    for row in rows:
        try:
            code = str(row[ci]).strip()
            if not code or not code.isdigit():
                continue
            m[code] = {"ratio": _num(row[ri]),
                       "ceiling": _num(row[cei]) if cei is not None and cei < len(row) else None,
                       "held_shares": _num(row[hi]) if hi is not None and hi < len(row) else None,
                       "date": j.get("date") or ds}
        except Exception:
            continue
    return m


def _build_twse_foreign_map() -> dict:
    """★ 2026-11-12 修正：原本所有失敗（HTTP 非 200、stat 非 OK、無資料）都直接 continue、不留紀錄，
    線上「外資持股比率 無」原因完全無從查起；且一次最多打 8 個請求。改為：
    - 記下每次失敗的實際原因（HTTP 狀態／stat／例外類型），彙整成一行警告；
    - 某端點回連線錯誤／HTTP 錯誤／非 JSON → 本輪視為失效不再用它往前試；
    - 兩個端點都失效即停止往前試（2 個請求而非 8+）；stat 非 OK＝端點正常但該日無資料，才往前一天。
    取不到就回空 map（上游顯示「無」），不以任何推估值替代。"""
    _dt = __import__("datetime")
    now = _dt.datetime.now(_dt.timezone.utc) + _dt.timedelta(hours=8)
    broken, fails = set(), []
    # 12/27：只問最近 6 個交易日（尚未公布時往回找）；原本連週末、國定假日也逐日去問，白打證交所
    for ds in _open_days(now, 6):
        ok_empty = False                           # 本日端點回 stat=OK 但每種分類皆無資料列
        for tmpl in _QFIIS_URLS:
            if tmpl in broken:
                continue
            tag = "rwd" if "/rwd/" in tmpl else "legacy"
            date_unavailable = False
            for st in _QFIIS_SELECT_TYPES:
                try:
                    r = twse_http.get(tmpl.format(ds=ds, st=st), headers=HEADERS, timeout=(5, 30))   # 主機失敗改用備用主機
                except Exception as e:
                    broken.add(tmpl); fails.append(f"{ds}/{tag} 連線錯誤 {type(e).__name__}")
                    break
                if not r.ok:
                    broken.add(tmpl); fails.append(f"{ds}/{tag} HTTP {r.status_code}")
                    break
                try:
                    j = r.json()
                except Exception:
                    broken.add(tmpl); fails.append(f"{ds}/{tag} 回應非 JSON")
                    break
                if j.get("stat") != "OK":
                    fails.append(f"{ds}/{tag} stat={str(j.get('stat'))[:20]}")
                    date_unavailable = True       # 該日尚未公布／非交易日：與分類無關，換前一天
                    break
                tables = _qfiis_tables(j)
                if not tables:
                    # stat=OK 卻沒有資料列：記下 total／title 與頂層欄位，讓真實回應一次可見
                    fails.append(f"{ds}/{tag}/{st} stat=OK 但無資料列（total={j.get('total')!r}，"
                                 f"title={str(j.get('title'))[:30]!r}，頂層欄位：{sorted(j.keys())[:10]}）")
                    continue                      # 換下一種分類代碼
                for _flds, _rows in tables:
                    m = _parse_qfiis(j, ds, _flds, _rows)
                    if m:
                        if st != _QFIIS_SELECT_TYPES[0] or tag != "rwd":
                            logger.info(f"外資持股比率：以 {tag}/selectType={st} 取得 {ds}（{len(m)} 檔）")
                        return m
                fails.append(f"{ds}/{tag}/{st} 欄位無法解析（欄位：{[str(f)[:12] for f in tables[0][0]][:8]}）")
            else:
                ok_empty = True
            if date_unavailable:
                break                                 # 同一天換端點也一樣未公布，直接往前一天
            if ok_empty:
                break                                 # 現行端點已確認此結構；舊端點回應相同，不重打
        if len(broken) == len(_QFIIS_URLS):
            break                                     # 兩個端點都失效，不再往前打
        if ok_empty:
            break                                     # 端點正常但每種分類皆空＝參數／結構問題，往前試也一樣
    logger.warning("外資持股比率（證交所 MI_QFIIS）取得失敗：" + "；".join(fails[:8]))
    if broken:                       # ★ 2026-12-01：證交所端點連不上（逾時／防爬蟲頁）才改用 FinMind，端點正常但無資料不改
        m = _foreign_holding_from_finmind(now)
        if m:
            logger.warning(f"外資持股比率：改用 FinMind TaiwanStockShareholding {next(iter(m.values()))['date']}（{len(m)} 檔）")
            return m
    return {}


def _open_days(now, n: int) -> list:
    """now（台北）起往前最近 n 個交易日（YYYYMMDD，新到舊），依官方休市表。"""
    import data_fetcher
    return data_fetcher.recent_open_days(n, now)


def _foreign_holding_from_finmind(now) -> dict:
    """MI_QFIIS 的備援：FinMind TaiwanStockShareholding（資料源同為證交所／櫃買外資持股統計）。
    由今天往前找最近一個有資料的平日（日期必須相符），欄位對應：
    ratio＝ForeignInvestmentSharesRatio、ceiling＝ForeignInvestmentUpperLimitRatio、held_shares＝ForeignInvestmentShares。
    取不到回空 map（上游顯示「無」），不以任何推估值替代。"""
    _dt = __import__("datetime")
    try:
        import finmind_data as fd
        for ds in _open_days(now, 6):
            iso = f"{ds[:4]}-{ds[4:6]}-{ds[6:]}"
            res = fd.fm_get("TaiwanStockShareholding", None, iso, iso)
            if not res.get("ok"):
                logger.warning(f"外資持股比率 FinMind 備援 {iso} 失敗：{str(res.get('error'))[:120]}；"
                               f"{str(getattr(fd, '_stats', {}).get('last_http'))[:120]}")
                return {}
            m = {}
            for r in res.get("rows") or []:
                code = str(r.get("stock_id", "")).strip()
                if str(r.get("date", ""))[:10] != iso or not code.isdigit():
                    continue
                m[code] = {"ratio": _num(r.get("ForeignInvestmentSharesRatio")),
                           "ceiling": _num(r.get("ForeignInvestmentUpperLimitRatio")),
                           "held_shares": _num(r.get("ForeignInvestmentShares")),
                           "date": ds, "source": "finmind"}
            if m:
                return m
    except Exception as e:
        logger.warning(f"外資持股比率 FinMind 備援失敗：{str(e)[:120]}")
    return {}


TPEX_QFII_URL = "https://www.tpex.org.tw/openapi/v1/tpex_3insti_qfii"


def _roc_date8(v) -> Optional[str]:
    """民國日期 1151201 → 20261201。"""
    v = str(v or "").strip()
    if v.isdigit() and len(v) in (6, 7):
        return f"{int(v[:-4]) + 1911}{v[-4:]}"
    return None


def _build_tpex_foreign_map() -> dict:
    """上櫃外資及陸資持股比率（櫃買中心 OpenAPI tpex_3insti_qfii，全部上櫃股約 900 檔）。
    ★ 2026-12-02 新增：原本只有證交所 MI_QFIIS（上市），上櫃股外資持股一律空白。"""
    out = {}
    for r in _get_json(TPEX_QFII_URL):
        code = str(r.get("SecuritiesCompanyCode", "")).strip()
        if not code:
            continue
        ratio = _num(r.get("PercentageOfSharesOC/FMIHeld"))
        if ratio is None:
            continue
        out[code] = {"ratio": ratio, "ceiling": _num(r.get("UpperLimitOfRegulatedInvestment")),
                     "held_shares": _num(r.get("CurrentlySharesOC/FIHeld")),
                     "date": _roc_date8(r.get("Date")), "source": "tpex_openapi"}
    if not out:
        raise RuntimeError("tpex_3insti_qfii 解析不到任何持股比率（欄位可能改名）")
    return out


def _build_foreign_holding_map() -> dict:
    out = {}
    try:
        for k, v in (_build_twse_foreign_map() or {}).items():
            out[k] = dict(v, market="TSE")
    except Exception as e:
        logger.warning(f"外資持股比率（上市）失敗：{e}")
    if not out:
        _mark_partial("qfiis", "上市 MI_QFIIS", "TSE")
    try:
        for k, v in _build_tpex_foreign_map().items():
            # 上市（MI_QFIIS）資料優先；FinMind 備援表若含上櫃代號，以櫃買官方資料為準
            if k not in out or out[k].get("source") == "finmind":
                out[k] = dict(v, market="OTC")
    except Exception as e:
        _mark_partial("qfiis", f"上櫃 tpex_3insti_qfii: {e}", "OTC")
    return out


_QFIIS_LAST = "qfiis_last_"
_QFIIS_COLS = ("ratio", "ceiling", "held_shares", "date", "source")


def _build_foreign_holding_map_lg() -> dict:
    """12/30 斷線演練：外資持股比率原本只存在記憶體，重啟後來源剛好掛掉就整塊空白。
    兩個市場抓成功時各存一份進資料庫；某個市場抓不到、記憶體也沒有上一份時才讀回，保留原本的資料日期並標 stale。
    FinMind 補的不存，讀回的一定是證交所、櫃買中心的官方資料。"""
    out = _build_foreign_holding_map()
    try:
        from state_store import store
        in_mem = bool((_cache.get("qfiis") or {}).get("data"))
        for mk in ("TSE", "OTC"):
            rows = {k: v for k, v in out.items() if v.get("market") == mk}
            if rows and not any(v.get("source") == "finmind" for v in rows.values()):
                store.set_meta(_QFIIS_LAST + mk, {k: [v.get(c) for c in _QFIIS_COLS] for k, v in rows.items()})
            elif not rows and not in_mem:
                lg = store.get_meta(_QFIIS_LAST + mk) or {}
                for k, v in (lg.items() if isinstance(lg, dict) else ()):
                    out.setdefault(k, dict(zip(_QFIIS_COLS, v), market=mk, stale=True))
                if lg:
                    logger.warning(f"外資持股比率（{mk}）：來源失敗，改用資料庫上一份（{len(lg)} 檔）")
    except Exception as e:
        logger.warning(f"外資持股比率備份：{type(e).__name__}: {str(e)[:120]}")
    return out


def holding_date(market: str) -> Optional[str]:
    """手上外資持股比率的資料日（單一市場，YYYY-MM-DD）；沒有回 None。只讀記憶體。"""
    rows = ((_cache.get("qfiis") or {}).get("data") or {}).values()
    d = str(next((v.get("date") for v in rows if v.get("market") == market and v.get("date")), None) or "")
    return f"{d[:4]}-{d[4:6]}-{d[6:8]}" if len(d) == 8 and d.isdigit() else d or None


def refresh_otc_holding() -> Optional[str]:
    """公布巡查用（12/31）：上市、上櫃合成一份快取 12 小時，上市一到就不再重抓；上櫃較晚公布時只換上櫃那一半。
    拿到的不比手上新就不動。"""
    if not (_cache.get("qfiis") or {}).get("data"):
        get_foreign_holding("2330")
        return holding_date("OTC")
    new = {k: dict(v, market="OTC") for k, v in _build_tpex_foreign_map().items()}
    d = str(next((v.get("date") for v in new.values() if v.get("date")), None) or "")
    with _lock("qfiis"):
        ent = _cache.get("qfiis") or {}
        old, have = ent.get("data") or {}, (holding_date("OTC") or "").replace("-", "")
        if not d or have and d <= have:
            return holding_date("OTC")
        # 上市（MI_QFIIS）資料優先，和 _build_foreign_holding_map 同一個規則
        tse = {k: v for k, v in old.items() if v.get("market") != "OTC" and not (v.get("source") == "finmind" and k in new)}
        _cache["qfiis"] = {**ent, "data": {**new, **tse}}
    from state_store import store
    store.set_meta(_QFIIS_LAST + "OTC", {k: [v.get(c) for c in _QFIIS_COLS] for k, v in new.items()})
    return holding_date("OTC")


def refresh_dispersion() -> None:
    """公布巡查用（12/31）：集保股權分散落後時去問；多久問一次由 _ttl_of 決定（落後時 1 小時）。"""
    _cached("tdcc", _build_dispersion_map_lg)


def get_foreign_holding(code: str) -> Optional[dict]:
    return (_cached("qfiis", _build_foreign_holding_map_lg) or {}).get(str(code).strip())


# ──────────────────── 集保股權分散（大戶／散戶持股） ────────────────────
# TDCC 持股分級（以「股」為界，1 張＝1,000 股）：
#   1:1–999、2:1,000–5,000 … 11:200,001–400,000、12:400,001–600,000、
#   13:600,001–800,000、14:800,001–1,000,000、15:1,000,001 以上、
#   16:差異數調整、17:合計
# 大戶＝≥400 張（level 12–15）；散戶＝≤10 張（level 1–3：<999、1–5 張、5–10 張）
_BIG_LEVELS = {"12", "13", "14", "15"}
_SMALL_LEVELS = {"1", "2", "3"}


def _build_dispersion_map() -> dict:
    r = source_client.get(TDCC_DISPERSION_URL, headers=HEADERS, timeout=30)
    if not r.ok:          # 2026-12-03：回 {}（空）才會被 _cached 當成失敗、沿用舊資料；原本回非空 dict 會把好資料洗掉 12 小時
        raise RuntimeError(f"TDCC HTTP {r.status_code}")
    return _parse_dispersion(r.content.decode("utf-8-sig", errors="replace"))


def _parse_dispersion(text: str) -> dict:
    """集保週表（CSV 文字）→ {date, map}。現抓的與研究快照留存的原始檔都走這裡，算法才會一致。"""
    return sum_dispersion(csv.DictReader(io.StringIO(text)))


def sum_dispersion(reader) -> dict:
    """逐列字典（CSV 或備援的 JSON）→ {date, map}。"""
    agg: Dict[str, dict] = {}
    data_date = None
    kd = kc = kl = kp = kh = None
    for n, row in enumerate(reader):
        if n == 0:                       # 欄位名稱整份檔案都一樣，只認一次（約七萬列）
            kd = _find_key(row, "資料日期", "date")
            kc = _find_key(row, "證券代號", "代號", "code")
            kl = _find_key(row, "持股分級", "分級", "level")
            kp = _find_key(row, "占集保庫存數比例", "比例", "percent", "占")
            kh = _find_key(row, "人數", "holder", "people")
        if not (kc and kl and kp):
            break
        code = str(row.get(kc, "")).strip()
        lvl = str(row.get(kl, "")).strip()
        pct = _num(row.get(kp))
        if not code or pct is None:
            continue
        data_date = data_date or (str(row.get(kd, "")).strip() if kd else None)
        a = agg.setdefault(code, {"big": 0.0, "small": 0.0, "k1000": 0.0, "holders": None, "_lv": set()})
        a["_lv"].add(lvl)
        if lvl in _BIG_LEVELS:
            a["big"] += pct
            if lvl == "15":             # 1,000,001 股以上＝千張大戶（2026-12-03：前端原本把 ≥400 張誤標成千張）
                a["k1000"] += pct
        elif lvl in _SMALL_LEVELS:
            a["small"] += pct
        if lvl == "17" and kh:          # 合計列帶總股東人數
            a["holders"] = _num(row.get(kh))
    for code, a in agg.items():
        lv = a.pop("_lv")
        # 12/05（Codex 複審）：官方檔每檔都列滿 1–17 級（12/05 實測 4137 檔全部 17 級，人數 0 也列）。
        # 大戶級（12–15）或散戶級（1–3）沒到齊＝回應不完整，該比例給 None，不用部分加總或初始值 0 冒充
        a["big"] = round(a["big"], 2) if _BIG_LEVELS <= lv else None
        a["k1000"] = round(a["k1000"], 2) if _BIG_LEVELS <= lv else None
        a["small"] = round(a["small"], 2) if _SMALL_LEVELS <= lv else None
    if not agg:           # 欄位名稱認不得／空檔：當失敗處理（沿用舊資料、2 分鐘後再試），不覆蓋
        raise RuntimeError("TDCC 回應沒有可辨識的資料列")
    return {"date": data_date, "map": agg}


def _dispersion_backup(have) -> Optional[dict]:
    """集保 OpenAPI 的同一份資料（12/30）。資料日比手上舊、同一天但檔數比較少、或新一週檔數不到手上九成的，不採用。"""
    try:
        import backup_tw
        d = backup_tw.tdcc_dispersion()
    except Exception as e:
        logger.warning(f"集保股權分散備援：{type(e).__name__}")
        return None
    rank = lambda x: (str((x or {}).get("date") or ""), sum(isinstance(v, dict) for v in ((x or {}).get("map") or {}).values()))
    return d if d and d.get("date") and rank(d) >= rank(have) and rank(d)[1] >= 0.9 * rank(have)[1] else None


def _build_dispersion_map_lg() -> dict:
    """★ 12/05 Codex 稽核 #15：成功就把整週的表存進資料庫；失敗時記憶體若沒有上一份（例如剛重啟），
    改用資料庫裡最近一次成功的週表（保留它原本的資料日期、標 stale），不讓大戶／散戶區塊整塊消失。"""
    try:
        d = _build_dispersion_map()
    except Exception as e:
        mem = (_cache.get("tdcc") or {}).get("data")
        lg = mem
        if not mem:
            try:
                from state_store import store
                lg = store.get_meta("tdcc_last_good") or {}
            except Exception:
                lg = {}
        d = _dispersion_backup(lg)
        if not d:
            if mem:
                raise                                # 記憶體有上一份：交給 _cached 沿用並退避
            if isinstance(lg.get("map"), dict) and lg["map"]:
                logger.warning(f"集保股權分散：來源失敗，改用資料庫上一份（資料日 {lg.get('date')}）")
                return dict(lg, stale=True)
            raise
        logger.warning(f"集保股權分散：開放資料檔失敗（{type(e).__name__}），改用集保 OpenAPI（資料日 {d['date']}）")
    try:
        from state_store import store
        store.set_meta("tdcc_last_good", d)        # 每次成功都覆寫（同一週後來抓到較完整的表也能更新備份；約 12 小時一次）
    except Exception as e:
        logger.warning(f"tdcc_last_good 寫入失敗：{e}")
    return d


# ★ 2026-12-27 每週變化：官方只給最新一週，歷史取自 research_archive 每天留存的原始檔（11/13 起，內容沒變不重存）。
# 整理成一份精簡表存 meta：{"ids": [已處理的快照], "dates": [資料日…舊到新], "m": {代號: {資料日: [大戶, 千張, 散戶, 人數]}}}。
_HIST_KEY, _HIST_WEEKS = "tdcc_hist", 26
_HIST: Dict = {"at": 0.0, "v": None}
_HIST_LOCK, _HIST_WRITE = threading.Lock(), threading.Lock()


def _coalesce(new, old):
    """同一資料日有兩份時，新的缺值不蓋掉原本有的數字。"""
    return [n if n is not None else o for n, o in zip(new, old or [None] * len(new))]


def refresh_dispersion_history() -> int:
    """把還沒處理的集保快照併入每週表，回傳新增幾份（一次最多 12 份）；寫不進資料庫就丟例外。只讀寫資料庫，不對外連線。"""
    with _HIST_WRITE:                    # 開機預熱與排程可能重疊：整段讀、併、寫一次只跑一個
        return _refresh_dispersion_history()


def _refresh_dispersion_history() -> int:
    import research_archive
    from state_store import store
    research_archive.ensure_table()
    st, h = store.read_meta(_HIST_KEY)
    if st == "error":                    # 讀不到不可當成空表重建後覆蓋
        return 0
    h = h if isinstance(h, dict) and isinstance(h.get("m"), dict) else {"ids": [], "dates": [], "m": {}}
    with store._conn() as conn:
        rows = conn.execute("SELECT id FROM research_snapshots WHERE source='tdcc_holding_dist' AND status='ok' "
                            "ORDER BY id DESC LIMIT ?", (_HIST_WEEKS * 2,)).fetchall()
    todo, n = [r["id"] for r in reversed(rows) if r["id"] not in set(h["ids"])][-12:], 0
    for sid in todo:
        body, _src = research_archive.content(sid)
        try:
            d = _parse_dispersion((body or b"").decode("utf-8-sig", errors="replace"))
        except RuntimeError as e:
            logger.warning(f"集保每週表：快照 {sid} 無法解析（{e}）")
            h["ids"].append(sid)
            continue
        day = str(d.get("date") or "")
        h["ids"].append(sid)
        if not (len(day) == 8 and day.isdigit()):
            continue
        for code, a in d["map"].items():
            w = h["m"].setdefault(code, {})
            w[day] = _coalesce([a["big"], a["k1000"], a["small"], a["holders"]], w.get(day))
        h["dates"] = sorted(set(h["dates"]) | {day})
        n += 1
    if todo:
        keep = set(h["dates"][-_HIST_WEEKS:])
        h["dates"] = sorted(keep)
        h["ids"] = h["ids"][-_HIST_WEEKS * 4:]
        h["m"] = {c: v for c, v in ((c, {d: x for d, x in w.items() if d in keep}) for c, w in h["m"].items()) if v}
        if not store.set_meta(_HIST_KEY, h):
            raise RuntimeError("集保每週表寫入失敗")
        with _HIST_LOCK:
            _HIST["v"] = None
        logger.info(f"集保每週表：新增 {n} 份，現有 {len(h['dates'])} 週（{h['dates'][0]}～{h['dates'][-1]}）" if h["dates"]
                    else "集保每週表：沒有可用的快照")
    return n


def _dispersion_history() -> dict:
    """{代號: '日期:大戶,千張,散戶,人數;…'}（舊到新）。用字串存，全市場 26 週也只佔幾 MB。"""
    with _HIST_LOCK:
        if _HIST["v"] is None or time.time() - _HIST["at"] > 6 * 3600:
            from state_store import store
            st, h = store.read_meta(_HIST_KEY)
            if st == "error":            # 暫時讀不到：沿用手上的，1 分鐘後再試
                _HIST.update(v=_HIST["v"] or {}, at=time.time() - 6 * 3600 + 60)
                return _HIST["v"]
            h = h or {}
            _HIST["v"] = {c: ";".join(d + ":" + ",".join("" if x is None else format(x, "g") if i < 3 else str(int(x)) for i, x in enumerate(w[d]))
                                      for d in sorted(w)) for c, w in (h.get("m") or {}).items()}
            _HIST["at"] = time.time()
        return _HIST["v"]


def dispersion_weeks(code: str, latest: Optional[dict] = None, n: int = 9) -> list:
    """個股最近 n 週 [{date, big, k1000, small, holders}]（舊到新）。只列真的有原始檔的週，中間缺週就是缺，不內插。"""
    out = {}
    for part in filter(None, (_dispersion_history().get(str(code).strip()) or "").split(";")):
        d, v = part.split(":")
        b, k, s, p = [None if x == "" else float(x) for x in v.split(",")]
        out[d] = {"date": d, "big": b, "k1000": k, "small": s, "holders": p}
    if latest and latest.get("date"):
        k, day = ("big", "k1000", "small", "holders"), str(latest["date"])
        v = _coalesce([latest.get("big_pct"), latest.get("k1000_pct"), latest.get("small_pct"), latest.get("holders")],
                      [out[day][x] for x in k] if day in out else None)
        out[day] = {"date": day, **dict(zip(k, v))}
    return [out[d] for d in sorted(out)][-n:]


def get_dispersion(code: str) -> Optional[dict]:
    d = _cached("tdcc", _build_dispersion_map_lg) or {}
    row = (d.get("map") or {}).get(str(code).strip())
    if not row:
        return None
    # 沿用舊快取時 _cached 把標記寫在 map 裡（map["stale"]）；資料庫備援寫在最上層
    res = {"date": d.get("date"), "stale": d.get("stale") is True or (d.get("map") or {}).get("stale") is True, "big_pct": row.get("big"), "k1000_pct": row.get("k1000"),
            "small_pct": row.get("small"), "holders": row.get("holders"),
            **({"source": d["source"]} if d.get("source") else {}),
            "levels": "大戶＝400 張以上（集保分級 12–15）；千張大戶＝1,000 張以上（分級 15）；散戶＝10 張以下（分級 1–3）"}
    try:
        res["weeks"] = dispersion_weeks(code, res, n=_HIST_WEEKS)
    except Exception as e:               # 每週變化是附加資訊：算不出來就不列，不影響最新一週
        logger.warning(f"dispersion_weeks {code}: {type(e).__name__}")
        res["weeks"] = []
    return res


# ──────────────────── 董監事持股（內部人持股） ────────────────────
# 來源：TWSE/TPEx opendata 董監事持股相關彙總表（t187ap11）。
# 誠實註記：官方免費逐檔「全體董監持股比率」僅此類彙總表較接近，且主要涵蓋
# 「持股不足法定成數」或當期揭露之公司，未必每檔都有；取不到就整塊不顯示（不以假資料充數）。
# 沙箱無法連 TWSE 實測，正式站與「資料來源連線檢測」面板可確認是否取得。
TWSE_BOARD_URL = "https://openapi.twse.com.tw/v1/opendata/t187ap11_L"
TPEX_BOARD_URL = "https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap11_O"


_DIRECTOR_TITLES = ("董事長本人", "副董事長本人", "常務董事本人", "董事本人", "獨立董事本人", "監察人本人")


def _roc_ym(v) -> Optional[str]:
    """民國年月 11510 → 2026-10；格式不符回 None。"""
    v = str(v or "").strip()
    if len(v) in (5, 4) and v.isdigit():
        y, m = int(v[:-2]) + 1911, int(v[-2:])
        if 1 <= m <= 12:
            return f"{y}-{m:02d}"
    return None


def _build_board_holding_map() -> Dict[str, dict]:
    """董監持股。★ 2026-12-02 根因修正：官方 t187ap11（上市 TWSE／上櫃 TPEx）是「內部人逐人明細」
    （每列一位董事／經理人／大股東，欄位：職稱、姓名、目前持股、設質股數、資料年月…），原本程式找「全體董監持股」
    這種彙總欄位，永遠找不到 → 全市場董監持股都空白。改為：
    - 每家公司只取「最新資料年月」那一期（不混期）；
    - 職稱為董事長／副董事長／常務董事／董事／獨立董事／監察人「本人」者，目前持股加總（法人代表人本身持股為 0、不計）；
    - 同一期同名多列（同一人兼多職）只算一次；同名但股數不同＝無法判定 → 該公司持股留空（不猜）；
    - 任一合格列持股缺值／無法解析 → 持股與比率留空；設質任一列缺值 → 設質比率留空（官方寫 0 就是 0）；
    - 比率分母＝公司基本資料的已發行普通股數（最新值）；取不到就只給股數、不給比率。
    實測 2330（2026-10 申報）≈6.5%。Codex 2026-12-02 交叉審查意見已納入。"""
    rows_by: Dict[tuple, list] = {}           # (code, ym) -> [(title, name, shares, pledged)]
    all_by: Dict[tuple, list] = {}            # (code, ym) -> 全部內部人列（董監、經理人、大股東；2026-12-03 名單顯示用）
    periods: Dict[str, set] = {}              # code -> 該公司所有申報年月（不分職稱），用來先決定「最新一期」
    market_of: Dict[str, str] = {}

    def ingest(rows, mk):
        if not isinstance(rows, list) or not rows:
            raise RuntimeError("董監明細空清單")
        if not all(isinstance(r, dict) for r in rows):       # 同上：不讓兩個來源的列混在一起加總
            raise RuntimeError("董監明細有格式不符的列")
        s0 = rows[0]
        k_code = _find_key(s0, "公司代號", "證券代號", "代號", "Code")
        k_title = _find_key(s0, "職稱")
        k_name = _find_key(s0, "姓名")
        k_now = _find_key(s0, "目前持股")
        k_pl = _find_key(s0, "設質股數")
        k_ym = _find_key(s0, "資料年月")
        if not (k_code and k_title and k_now):
            raise RuntimeError("董監明細欄位不符（找不到公司代號／職稱／目前持股）")
        for r in rows:
            code = str(r.get(k_code, "")).strip()
            if not code or not code.isdigit():
                continue
            ym = str(r.get(k_ym, "")).strip() if k_ym else ""
            periods.setdefault(code, set()).add(ym)
            market_of[code] = mk
            title = str(r.get(k_title, "")).strip()
            nm = str(r.get(k_name, "")).strip() if k_name else ""
            all_by.setdefault((code, ym), []).append(
                (title, nm, _num(r.get(k_now)), _num(r.get(k_pl)) if k_pl else None))
            if title not in _DIRECTOR_TITLES:
                continue
            rows_by.setdefault((code, ym), []).append(
                (title, nm, _num(r.get(k_now)), _num(r.get(k_pl)) if k_pl else None))
    def enough(mk):
        def check(rows):
            old = _held("board", mk)
            ym = max((_roc_ym(r["資料年月"]) or "" for r in rows), default="")
            if ym < max((v.get("period") or "" for v in old), default="") or not ym:
                raise RuntimeError(f"備援只到 {ym or '不明年月'}，比手上舊")
            if len({r["公司代號"] for r in rows}) < 0.9 * len(old):
                raise RuntimeError("備援的公司數比手上少")
        return check
    second = set()
    for url, label, mk in ((TWSE_BOARD_URL, "TWSE", "TSE"), (TPEX_BOARD_URL, "TPEx", "OTC")):
        try:
            rows = _get_json(url)
            ingest(rows, mk)
        except Exception as e:
            try:
                ingest(_mops_rows("t187ap11", mk, enough(mk)), mk)
                second.add(mk)
                logger.warning(f"董監持股（{label}）：{e}，改用公開資訊觀測站開放資料檔")
            except Exception as e2:
                _mark_partial("board", f"{label}: {e}；{e2}", mk)
    if not periods:
        return {}
    prof = _cached("profile", _build_profile_map) or {}
    out: Dict[str, dict] = {}
    for code, yms in periods.items():
        valid = [y for y in yms if _roc_ym(y)]
        if len(valid) != len(yms) or not valid:
            # 申報年月無法辨識（格式異常）：不猜哪一期是最新，整筆標資料異常
            out[code] = {"ratio": None, "shares": None, "issued": None, "pledge_pct": None, "directors": 0,
                         "period": None, "market": market_of.get(code), "error": "申報年月格式無法辨識"}
            continue
        ym = max(valid, key=lambda y: _roc_ym(y))
        rows = rows_by.get((code, ym), [])
        if not rows:
            continue                          # 最新一期沒有董監「本人」列：不拿更早一期充數
        sh_by: Dict[str, set] = {}
        pl_by: Dict[str, set] = {}
        for i_, (title, nm, sh, pl) in enumerate(rows):
            key = nm or f"#{i_}"
            sh_by.setdefault(key, set()).add(sh)
            pl_by.setdefault(key, set()).add(pl)
        # 持股與設質分開判斷：同一人多列數字不一致或缺值 → 該項留空（不猜）
        sh_ok = all(len(v) == 1 and None not in v for v in sh_by.values())
        pl_ok = all(len(v) == 1 and None not in v for v in pl_by.values())
        shares = sum(next(iter(v)) for v in sh_by.values()) if sh_ok else None
        pledged = sum(next(iter(v)) for v in pl_by.values()) if pl_ok else None
        pr = prof.get(code) or {}
        issued = pr.get("issued_shares") if not pr.get("stale") else None   # 分母是沿用的舊資料就不算比率
        out[code] = {"ratio": round(shares / issued * 100, 2) if shares is not None and issued and issued > 0 else None,
                     "shares": shares, "issued": issued,
                     "pledge_pct": round(pledged / shares * 100, 2) if pledged is not None and shares else None,
                     "directors": len(sh_by), "period": _roc_ym(ym), "market": market_of.get(code),
                     "method": "董事＋獨立董事＋監察人本人目前持股加總 ÷ 已發行普通股數（公司基本資料最新值）",
                     "people": _insider_people(all_by.get((code, ym), []), issued)}
    for v in out.values():
        if v.get("market") in second:
            v["source"] = "公開資訊觀測站開放資料檔"
    return out


def _insider_people(rows, issued, limit: int = 40) -> list:
    """內部人名單（官方申報原樣：職稱、姓名、目前持股、設質股數）。
    同一人兼多個職稱（例：董事長兼總經理，官方各列一筆、持股相同）合併成一列，職稱以「、」串接；
    同名但持股不同視為不同人，不合併。持股比＝目前持股 ÷ 已發行普通股數（取不到分母就留空）；依持股多到少排序。"""
    by, order = {}, []
    for title, nm, sh, pl in rows:
        if not nm:
            continue
        t = (title or "").replace("本人", "").strip() or "—"
        key = (nm, sh)
        if key not in by:
            by[key] = {"titles": [], "name": nm, "shares": sh, "pledged": pl}
            order.append(key)
        if t not in by[key]["titles"]:
            by[key]["titles"].append(t)
    out = []
    for key in order:
        r = by[key]
        sh, pl = r["shares"], r["pledged"]
        out.append({"title": "、".join(r["titles"]), "name": r["name"], "shares": sh, "pledged": pl,
                    "pct": round(sh / issued * 100, 3) if sh is not None and issued and issued > 0 else None,
                    "pledge_pct": round(pl / sh * 100, 1) if pl is not None and sh else None})
    out.sort(key=lambda x: -(x["shares"] or 0))
    return out[:limit]


def get_board_holding(code: str) -> Optional[dict]:
    return (_cached("board", _build_board_holding_map) or {}).get(str(code).strip())


# ──────────────────── 興櫃名單（只給搜尋提示用） ────────────────────
TPEX_EMERGING_URL = "https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap03_R"


def _build_emerging_map() -> Dict[str, dict]:
    out: Dict[str, dict] = {}
    for r in _get_json(TPEX_EMERGING_URL):
        code = str(r.get("SecuritiesCompanyCode", "")).strip()
        if code:
            out[code] = {"code": code, "name": str(r.get("CompanyAbbreviation") or r.get("CompanyName") or "").strip()}
    return out


def find_emerging(q: str, limit: int = 5) -> list:
    """搜尋找不到上市櫃標的時，查是不是興櫃股票（櫃買中心興櫃公司基本資料，約 380 家）。
    本站目前不分析興櫃，只用來告訴使用者「這是興櫃股票」而不是只說找不到。★ 2026-12-02 新增。"""
    try:
        from stock_universe import _norm_q
        nq = _norm_q(q)
    except Exception:
        nq = str(q or "").strip().lower()
    if not nq:
        return []
    m = _cached("emerging", _build_emerging_map) or {}
    hits = [v for k, v in m.items() if k == nq or k.startswith(nq) or (len(nq) >= 2 and nq in v["name"].lower())]
    hits.sort(key=lambda v: (v["code"] != nq, v["code"]))
    return hits[:limit]
