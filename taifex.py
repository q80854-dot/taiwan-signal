"""期交所（TAIFEX）籌碼：三大法人期貨／選擇權未平倉、Put/Call 比、大額交易人。

來源：https://openapi.taifex.com.tw/v1 （2026-10-07 以瀏覽器實測欄位）
  /MarketDataOfMajorInstitutionalTradersDetailsOfFuturesContractsBytheDate  三大法人各期貨契約（ContractCode 中文名、Item=自營商/投信/外資及陸資）
  /MarketDataOfMajorInstitutionalTradersDetailsOfCallsAndPutsBytheDate      三大法人臺指選擇權 CALL／PUT
  /PutCallRatio                                                             臺指選擇權 Put/Call 比（近 20 日）
  /OpenInterestOfLargeTradersFutures                                        大額交易人未沖銷部位（Contract=TX）
只做「顯示與紀錄」，不直接影響訊號分數（沒有驗證前不加規則）。
"""
import logging
import threading
import time
from datetime import datetime, timedelta
import math
from typing import Dict, List, Optional

import requests

import block_cooldown

logger = logging.getLogger(__name__)
BASE = "https://openapi.taifex.com.tw/v1"
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; TaiwanSignal/1.0)", "Accept": "application/json"}
_cache = {"ts": 0.0, "v": None}
_lock = threading.Lock()
_hist_lock = threading.Lock()
_refresh_lock = threading.Lock()   # get_taifex 的抓取＋合併＋寫回一次只跑一條（不與 _lock 巢狀相反順序取得）   # update_hist 讀－比－寫資料庫 taifex_last 的互斥（並行時日期不倒退）
_TTL = 1800

# 小型臺指 = 臺股期貨 1/4、微型臺指 = 1/20；折算成「大台等效口數」才能把外資部位加總
_EQ = {"臺股期貨": 1.0, "小型臺指期貨": 0.25, "微型臺指期貨": 0.05}


class NoData(RuntimeError):
    """來源回的是「尚無資料」（假日／尚未公布：只有標題列的 CSV、或網站的 HTML 提示頁），不是真的故障。"""


class Blocked(RuntimeError):
    """期交所前面的 Cloudflare 對程式請求回「安全驗證」頁（HTTP 403＋cf-mitigated: challenge）。
    ★ 2026-12-25：期交所網站（www.taifex.com.tw）開始用 Cloudflare 驗證擋自動程式，網站 CSV 備援從 12/25 15:50 起
    每次 403。這是站方明確的存取管制：不嘗試繞過（不模擬瀏覽器、不解驗證），改走官方開放資料 OpenAPI
    （openapi.taifex.com.tw，目前未被驗證擋）與 FinMind；網站這條進入冷卻，不每輪重打。"""


class Cooling(Blocked):
    """還在安全驗證冷卻期：這一輪沒有連線（和「實際被擋一次」分開，監控才不會把沒打的次數算成失敗）。"""


WEB_BLOCK_COOLDOWN = block_cooldown.MAX     # 連續被擋時最長停多久（30 分鐘起跳、逐次加倍，見 block_cooldown）
_web_block = {"until": 0.0, "since": None, "n": 0}
_WEB_BLOCK_META = "taifex_web_block"
# ★ 2027-01-01：OpenAPI 這台主機也開始直接拒絕（HTTP 403，Cloudflare 的「Sorry, you have been blocked」頁，不是驗證頁）。
# 原本只認得驗證頁，把拒絕頁當成一般錯誤重試，四項各三次、一輪敲 12 次。改為：被拒一次就停，規則和網站那條相同。
_api_block = {"until": 0.0, "since": None, "n": 0}
_API_BLOCK_META = "taifex_api_block"


def _web_block_load() -> None:
    block_cooldown.load(_web_block, _WEB_BLOCK_META)


def _is_challenge(r) -> bool:
    """Cloudflare 安全驗證頁：403／503 且帶 cf-mitigated: challenge，或內文是「Just a moment...」驗證頁。"""
    try:
        if r.status_code not in (403, 429, 503):
            return False
        if str(r.headers.get("cf-mitigated", "")).lower() == "challenge":
            return True
        head = r.content[:2000].decode("utf-8", "ignore")
        return "Just a moment" in head or "challenge-platform" in head or "cf-chl" in head
    except Exception:
        return False


def _is_refused(r) -> bool:
    """對方明確拒絕：403／429，或安全驗證頁。這種回應重試沒有用，只會讓對方更確定要擋。"""
    return r.status_code in (403, 429) or _is_challenge(r)


def refused(st: Dict, key: str) -> int:
    """被拒絕了：登記並回傳要停幾秒。交易日 15:05 前被拒的，最晚停到 15:05——當天的數字三點後才公布，
    停問時間不可以剛好把公布時間蓋掉；那時只再問一次，還是被拒就照原本的時間繼續停。"""
    wait, now = block_cooldown.hit(st, key), _tpe_now()
    left = (now.replace(hour=15, minute=5, second=0, microsecond=0) - now).total_seconds()
    if 0 < left < wait and _trading(now):
        wait = max(60, int(left))
        st["until"] = time.time() + wait
        block_cooldown._save(st, key)
    return wait


def _num(x) -> Optional[float]:
    try:
        v = float(str(x).replace(",", "").replace("%", "").strip())
    except Exception:
        return None
    return v if math.isfinite(v) else None   # NaN／無限大不是數字（序列化後前端整張卡會壞）


def _iso(d) -> Optional[str]:
    d = str(d or "")
    if not (len(d) == 8 and d.isdigit()):
        return None
    try:   # 不存在的日期（例如 2/30）不採用
        dt = datetime.strptime(d, "%Y%m%d")
    except ValueError:
        return None
    if dt.date() > _tpe_now().date():
        return None   # 未來日期不採用（與 FinMind _valid_day 同一規則；Codex 12/08 第 11 輪）
    return dt.strftime("%Y-%m-%d")


class CsvText(str):
    """OpenAPI 回的是 CSV 文字（不是 JSON）時的標記型別。"""


def _decode(b: bytes) -> str:
    for enc in ("utf-8-sig", "cp950", "big5"):
        try:
            return b.decode(enc)
        except UnicodeDecodeError:
            continue
    return b.decode("utf-8", "replace")


def _get(path: str, tries: int = 3):
    """期交所偶爾回 200 但內容是空的（資料重發佈時段），重試幾次再放棄；失敗訊息帶狀態碼與長度方便查。"""
    last = None
    block_cooldown.load(_api_block, _API_BLOCK_META)
    if time.time() < _api_block["until"]:
        raise Cooling("期交所 OpenAPI 先前拒絕連線，冷卻中，本輪不問")
    for i in range(tries):
        try:
            r = requests.get(BASE + path, headers=HEADERS, timeout=20)
            if _is_refused(r):
                wait = refused(_api_block, _API_BLOCK_META)
                raise Blocked(f"期交所 OpenAPI 拒絕連線（HTTP {r.status_code}{'，安全驗證頁' if _is_challenge(r) else ''}），"
                              f"{block_cooldown.label(wait)}後再試，不嘗試繞過")
            if r.status_code != 200:
                raise RuntimeError(f"HTTP {r.status_code}")
            if not r.content.strip():
                raise RuntimeError(f"空回應（HTTP 200, {len(r.content)} bytes）")
            try:
                j = r.json()
                if isinstance(j, list) and j:                          # 真的拿到資料才算恢復（網頁、空白、空清單、HTTP 500 不算）
                    block_cooldown.clear(_api_block, _API_BLOCK_META)
                return j
            except ValueError:
                text = _decode(r.content)
                # 依非空白列數判斷（12/06 Codex 審查：標題＋一筆資料且結尾沒有換行時，原本只數到一個換行而誤判為無資料）
                nlines = sum(1 for ln in text.splitlines() if ln.strip())
                if nlines <= 1 and "," in text[:200]:
                    raise NoData(f"尚無資料（只有 CSV 標題列：{text[:30]!r}…，多為假日或尚未公布）")
                if "," in text[:200] and nlines >= 2 and not text.lstrip().startswith("<"):
                    # ★ 2026-12-02：期交所 OpenAPI 同一網址有時回 JSON、有時回中文標題 CSV（正式站 12/02 整天收到 CSV，
                    # 期貨三大法人因此每次解析失敗）。改為兩種格式都接受，交給各自的解析器。
                    block_cooldown.clear(_api_block, _API_BLOCK_META)
                    return CsvText(text)
                raise RuntimeError(f"非 JSON 回應（{r.headers.get('Content-Type', '?')}，開頭：{text[:60]!r}）")
        except Exception as e:
            last = e
            if isinstance(e, (NoData, Blocked)):
                break                            # 確定是「沒資料」或被驗證擋下就不必重試
            if i < tries - 1:
                time.sleep(2 * (i + 1))
    raise last


def parse_futures(rows: List[Dict]) -> Dict:
    """→ {date, items:{外資及陸資/投信/自營商:{tx_net_oi, equiv_net_oi, long, short}}}（口數）。"""
    date, items = None, {}
    for r in rows or []:
        c, who = r.get("ContractCode"), r.get("Item")
        if c not in _EQ or not who:
            continue
        rd = _iso(r.get("Date"))
        if not rd or (date and rd != date):   # 無效日期、或與本批日期不同的列不採用（不讓錯列數字掛到別天）
            continue
        net, lo, sh = _num(r.get("OpenInterest(Net)")), _num(r.get("OpenInterest(Long)")), _num(r.get("OpenInterest(Short)"))
        if net is None:
            continue
        date = rd   # 有有效數字的列才定日期（整批無效時不留下「有日期、沒數字」的結果）
        it = items.setdefault(who, {"tx_net_oi": None, "equiv_net_oi": 0.0, "tx_long": None, "tx_short": None, "_c": set()})
        if c in it["_c"]:
            continue                       # 同一契約重複列：只採第一列，不重複加總
        it["_c"].add(c)
        it["equiv_net_oi"] += net * _EQ[c]
        if c == "臺股期貨":
            it["tx_net_oi"] = net
            it["tx_long"], it["tx_short"] = lo, sh      # 缺值留 None（不補 0）
    # 三種臺指期貨（臺股、小型、微型）都到齊的身份別才採用：缺大台時主數字會變成假的 0 口、缺小台／微台時大台等效會失真
    # （Codex 12/08 第 8 輪；官方 OpenAPI 12/07 實測三種契約×三大法人共 9 列都有）
    for who in [w for w, it in items.items() if it["_c"] != set(_EQ)]:
        items.pop(who)
    for it in items.values():
        it.pop("_c", None)
        it["equiv_net_oi"] = round(it["equiv_net_oi"])
    # v：本版逐身份別驗證三種契約到齊後的結果（舊版存下的期貨沒有此標記，不採用；Codex 12/08 第 17 輪）
    return {"date": date if items else None, "items": items, **({"v": FUT_V} if items else {})}


def parse_options(rows: List[Dict]) -> Dict:
    """→ {who: {call_net_oi, put_net_oi}}（臺指選擇權，未平倉淨口數）。"""
    out = {}
    od = options_date(rows)
    if not od:   # 整批沒有有效日期：不採用（不知道是哪一天的數字）
        return out
    for r in rows or []:
        if r.get("ContractCode") != "臺指選擇權" or _iso(r.get("Date")) != od:   # 只採資料日期那天的有效列
            continue
        who, cp = r.get("Item"), str(r.get("CallPut", "")).upper()
        v = _num(r.get("OpenInterest(Net)"))
        if who and cp in ("CALL", "PUT") and v is not None:
            out.setdefault(who, {})[cp.lower() + "_net_oi"] = v
    return out


def options_date(rows: List[Dict]) -> Optional[str]:
    """臺指選擇權三大法人那批資料自己的日期（2026-12-04 審查：期貨可能已由網站 CSV 更新到今天，
    選擇權 OpenAPI 仍是前一交易日；卡片不能把前一天的選擇權數字放在今天的期貨日期下）。"""
    # 只看真正可用的列（身份別、買賣權別、有限的淨口數都有）：較新一天整批無效時不蓋掉較早的有效資料（Codex 12/08 第 4 輪）
    ds = {_iso(r.get("Date")) for r in rows or [] if r.get("ContractCode") == "臺指選擇權" and r.get("Item")
          and str(r.get("CallPut", "")).upper() in ("CALL", "PUT") and _num(r.get("OpenInterest(Net)")) is not None}
    ds.discard(None)
    return max(ds) if ds else None


def parse_pcr(rows: List[Dict]) -> List[Dict]:
    out = []
    for r in rows or []:
        d, oi, vol = _iso(r.get("Date")), _num(r.get("PutCallOIRatio%")), _num(r.get("PutCallVolumeRatio%"))
        if d and oi is not None:
            out.append({"date": d, "oi_ratio": oi, "vol_ratio": vol})
    # 同一交易日重複出列只留一筆（後出現的為準），5 日變化才不會把重複列算成一個交易日（Codex 12/08 第 14 輪）
    return sorted({x["date"]: x for x in out}.values(), key=lambda x: x["date"])


def parse_large(rows: List[Dict]) -> Optional[Dict]:
    """臺股期貨（TX）全部月份（999912）、全部交易人（TypeOfTraders=0）的前五／前十大買賣與市場未平倉。"""
    for r in rows or []:
        if r.get("Contract") == "TX" and str(r.get("SettlementMonth")) == "999912" and str(r.get("TypeOfTraders")) == "0":
            ks = ("Top5Buy", "Top5Sell", "Top10Buy", "Top10Sell", "OIOfMarket")
            if any("%" in str(r.get(k) or "") for k in ks):   # 口數欄位不該是百分比
                return None
            b5, s5, b10, s10, oi = (_num(r.get(k)) for k in ks)
            if None in (b5, s5, b10, s10, oi) or min(b5, s5, b10, s10) < 0 or oi <= 0 \
                    or not _iso(r.get("Date")):
                return None
            return {"top5_net": b5 - s5, "top10_net": b10 - s10, "market_oi": oi,
                    "top10_net_pct": round((b10 - s10) / oi * 100, 1), "date": _iso(r.get("Date"))}
    return None


# ★ 2026-12-06 系統檢查：OpenAPI 回 CSV 時，標題列是官方 swagger 的中文欄位說明（期貨那份已實測如此）。
# 選擇權、Put/Call 比、大額交易人原本一遇到 CSV 就整筆略過（正式站日誌：大額交易人因此缺資料），
# 改為依 swagger 說明把中文標題對回 JSON 欄位名，再交給同一個 JSON 解析器。對不上就明確報錯、不以空值冒充。
_CSV_FIELDS = {
    "options": {"日期": "Date", "商品名稱": "ContractCode", "買賣權別": "CallPut", "身份別": "Item",
                "買方未平倉口數": "OpenInterest(Long)", "賣方未平倉口數": "OpenInterest(Short)",
                "未平倉口數買賣淨額": "OpenInterest(Net)"},
    "pcr": {"日期": "Date", "賣權成交量": "PutVolume", "買權成交量": "CallVolume",
            "買賣權成交量比率%": "PutCallVolumeRatio%", "賣權未平倉量": "PutOI", "買權未平倉量": "CallOI",
            "買賣權未平倉量比率%": "PutCallOIRatio%"},
    "large": {"日期": "Date", "契約": "Contract", "商品名稱(契約名稱)": "ContractName",
              "到期月份(週別)": "SettlementMonth", "交易人類別": "TypeOfTraders",
              "前五大交易人買方": "Top5Buy", "前五大交易人賣方": "Top5Sell", "前十大交易人買方": "Top10Buy",
              "前十大交易人賣方": "Top10Sell", "全市場未沖銷部位數": "OIOfMarket",
              # 2026-12-08 正式站日誌實測：期交所 CSV 標題改為帶「數量」字尾（舊名保留以相容）
              "前五大交易人買方數量": "Top5Buy", "前五大交易人賣方數量": "Top5Sell",
              "前十大交易人買方數量": "Top10Buy", "前十大交易人賣方數量": "Top10Sell",
              "商品(契約)": "Contract"},                       # 12/31：網站下載檔的欄名
}
_CSV_NEED = {"options": ("Date", "ContractCode", "CallPut", "Item", "OpenInterest(Net)"),
             "pcr": ("Date", "PutCallOIRatio%"),
             "large": ("Date", "Contract", "SettlementMonth", "TypeOfTraders", "Top5Buy", "Top5Sell",
                       "Top10Buy", "Top10Sell", "OIOfMarket")}


def _hnorm(h: str) -> str:
    return h.strip().replace("（", "(").replace("）", ")").replace(" ", "")


def csv_rows(text: str, key: str) -> List[Dict]:
    """OpenAPI 的中文標題 CSV → 與 JSON 同欄位名的 dict 列（日期去掉分隔符成 YYYYMMDD；買權/賣權對成 CALL/PUT）。"""
    import csv, io
    rows = list(csv.reader(io.StringIO(text.lstrip("\ufeff"))))
    if not rows:
        raise NoData("CSV 沒有內容")
    fmap = {_hnorm(k): v for k, v in _CSV_FIELDS[key].items()}
    keys = [fmap.get(_hnorm(h)) for h in rows[0]]
    miss = [k for k in _CSV_NEED[key] if k not in keys]
    if miss:
        raise RuntimeError(f"CSV 欄位無法辨識（{key} 缺 {miss}；標題：{[h.strip() for h in rows[0]][:10]}）")
    out, bad = [], 0
    for r in rows[1:]:
        if not any(c.strip() for c in r):
            continue
        if len(r) == len(rows[0]) + 1 and not r[-1].strip():     # 網站的 Put/Call 比每列結尾多一個逗號（12/31 實測）
            r = r[:-1]
        if len(r) != len(rows[0]):   # 欄數與標題不符（例如千分位逗號沒加引號）→ 欄位會錯位，整列不採用
            bad += 1
            continue
        d = {k: c.strip() for k, c in zip(keys, r) if k}
        d["Date"] = d.get("Date", "").replace("/", "").replace("-", "")
        # 日期不是 8 位數字、或必要欄位空白的列不採用（不讓錯列被當成有效資料）
        if not (len(d["Date"]) == 8 and d["Date"].isdigit()) or any(not d.get(k) for k in _CSV_NEED[key]):
            bad += 1
            continue
        if key == "options":
            cp = d.get("CallPut", "")
            d["CallPut"] = "CALL" if "買" in cp else "PUT" if "賣" in cp else cp
            if "外資" in d.get("Item", ""):
                d["Item"] = "外資及陸資"
        out.append(d)
    if bad and not out:
        raise RuntimeError(f"CSV {key} 共 {bad} 列，日期或必要欄位都不完整，本次略過")
    if bad:
        logger.info(f"taifex csv {key}: 略過 {bad} 列日期或必要欄位不完整的資料")
    return out


WEB = "https://www.taifex.com.tw/cht/3/futContractsDateDown"
# ★ 2026-12-31：OpenAPI 與開放資料檔每天約 06:36 才換成前一天的數字，當天下午只有網站下載檔有。原本只有期貨會改抓網站，
# 其餘三項要等到隔天。12/30 同一天兩個入口逐格核對：大額交易人 1,414 列、選擇權 6 組全部一致。
WEB_REST = {"options": ("https://www.taifex.com.tw/cht/3/callsAndPutsDateDown", {"commodityId": "TXO"}, 0),
            "pcr": ("https://www.taifex.com.tw/cht/3/pcRatioDown", {}, 29),      # 要最近幾天才算得出 5 日變化
            "large": ("https://www.taifex.com.tw/cht/3/largeTraderFutDown", {}, 0)}


def _tpe_now() -> datetime:
    from datetime import timedelta, timezone
    return datetime.now(timezone.utc) + timedelta(hours=8)


def parse_futures_csv(text: str) -> Dict:
    """期交所網站「三大法人－區分各期貨契約」CSV 下載（OpenAPI 失效或還沒更新時的備援）。
    欄位依標題文字對應：日期、商品名稱、身份別、多方未平倉口數、空方未平倉口數、多空未平倉口數淨額。"""
    import csv, io
    rows = list(csv.reader(io.StringIO(text.lstrip("\ufeff"))))
    if not rows:
        return {"date": None, "items": {}}
    head = [h.strip() for h in rows[0]]

    def col(*keys):
        for i, h in enumerate(head):
            if all(k in h for k in keys):
                return i
        return None
    i_d, i_c, i_w = col("日期"), col("商品"), col("身份")
    i_lo, i_sh, i_net = col("多方未平倉口數"), col("空方未平倉口數"), col("未平倉口數淨額")
    if None in (i_d, i_c, i_w, i_net):
        if head and head[0].lstrip().lower().startswith("<!doctype") or (head and head[0].lstrip().startswith("<html")):
            raise NoData("期交所網站回 HTML 提示頁（該日無資料，多為假日）")
        raise RuntimeError(f"CSV 欄位無法辨識：{head[:8]}")
    conv = []
    for r in rows[1:]:
        if len(r) <= max(i_d, i_c, i_w, i_net):
            continue
        who = r[i_w].strip()
        who = "外資及陸資" if "外資" in who else who
        d = r[i_d].strip().replace("/", "").replace("-", "")
        conv.append({"Date": d, "ContractCode": r[i_c].strip(), "Item": who,
                     "OpenInterest(Net)": r[i_net], "OpenInterest(Long)": r[i_lo] if i_lo is not None else None,
                     "OpenInterest(Short)": r[i_sh] if i_sh is not None else None})
    return parse_futures(conv)


def _web_text(url: str, data: Dict) -> str:
    """期交所網站下載檔的文字。冷卻中不連線；被安全驗證擋下就進入冷卻，不繞過。"""
    now = time.time()
    _web_block_load()
    if now < _web_block["until"]:
        raise Cooling("期交所網站仍在安全驗證冷卻中（Cloudflare），本輪不打網站")
    r = requests.post(url, data=data, headers={"User-Agent": HEADERS["User-Agent"]}, timeout=20)
    if _is_refused(r):
        wait = refused(_web_block, _WEB_BLOCK_META)
        raise Blocked(f"期交所網站{'回安全驗證頁' if _is_challenge(r) else '拒絕連線'}（HTTP {r.status_code}，Cloudflare），{block_cooldown.label(wait)}後再試；"
                      f"期貨籌碼改用 OpenAPI／FinMind")
    if r.status_code != 200 or not r.content.strip():
        raise RuntimeError(f"期交所網站 HTTP {r.status_code}")
    for enc in ("utf-8-sig", "cp950", "big5"):
        try:
            return r.content.decode(enc)
        except UnicodeDecodeError:
            continue
    raise RuntimeError("期交所網站 CSV 無法解碼")


def _web_parsed(url: str, data: Dict, parse):
    text = _web_text(url, data)
    try:
        out = parse(text)
    except NoData:                                         # 「該日無資料」頁也是網站正常回應
        block_cooldown.clear(_web_block, _WEB_BLOCK_META)
        raise
    block_cooldown.clear(_web_block, _WEB_BLOCK_META)      # 真的拿到內容才算恢復（HTTP 500、空白回應不算）
    return out


def fetch_futures_web(day: Optional[datetime] = None) -> Dict:
    d = (day or _expected_dt()).strftime("%Y/%m/%d")
    return _web_parsed(WEB, {"queryStartDate": d, "queryEndDate": d, "commodityId": ""}, parse_futures_csv)


def _parse_rest(text: str, key: str, fn) -> Dict:
    if text.lstrip().startswith("<") or sum(1 for ln in text.splitlines() if ln.strip()) <= 1:
        raise NoData("期交所網站這一天沒有資料（尚未公布或休市）")
    if key == "large":                                     # 「全部月份」網站寫 999999、OpenAPI 寫 999912；換成同一種再解析
        rows = [dict(r, SettlementMonth="999912" if r["SettlementMonth"] == "999999" else r["SettlementMonth"]) for r in csv_rows(text, key)]
        got = fn(rows)
        if not got:
            raise RuntimeError("期交所網站，large 內容對不上預期")
        return {key: got}
    return _csv_parts(key, fn, text, "期交所網站")


def fetch_rest_web(key: str, fn, day: datetime) -> Dict:
    """選擇權、Put/Call 比、大額交易人：期交所網站下載檔 → 和 OpenAPI 同樣格式的欄位。"""
    url, extra, back = WEB_REST[key]
    q = {"queryStartDate": (day - timedelta(days=back)).strftime("%Y/%m/%d"), "queryEndDate": day.strftime("%Y/%m/%d"), **extra}
    return _web_parsed(url, q, lambda text: _parse_rest(text, key, fn))


def _expected_dt(now: Optional[datetime] = None) -> datetime:
    """三大法人「現在應該至少有哪一天」的交易日：交易日 15:00 後＝今天，否則上一個交易日。
    ★ 2026-12-26：原本只排除週末、不判斷國定假日，12/25（行憲紀念日）休市後一直在等不存在的 12/25 資料，
    抓取監控把正確的 12/24 記成「只拿到舊日期」，還每輪多打網站 CSV 與 FinMind。改用 freshness 的同一份官方休市判斷
    （含颱風臨時休市）；休市表讀不到時比照原本當成開市。"""
    d = now or _tpe_now()
    return d if _trading(d) and d.hour >= 15 else _prev_trading(d)


def _trading(d: datetime) -> bool:
    try:
        import freshness
        return freshness.is_trading_day(d)
    except Exception:
        return d.weekday() <= 4


def _prev_trading(d: datetime) -> datetime:
    from datetime import timedelta
    for _ in range(20):
        d = d - timedelta(days=1)
        if _trading(d):
            break
    return d


def _expected_date(now: Optional[datetime] = None) -> str:
    return _expected_dt(now).strftime("%Y-%m-%d")


def _need_newer(date: Optional[str], now: Optional[datetime] = None) -> bool:
    """資料日期比「應有的最新交易日」舊 → 需要找更新的來源（期交所日盤約 14:30～15:00 後公布三大法人）。
    （2026-10-09：原本限定『平日 15:00 後』才成立，過了午夜就恆為 False，使收盤後只拿到 OpenAPI 的舊日期、
    不再改抓已更新的網站 CSV——落後的資料要等到隔天 15:00 才會自我修復。改成直接和應有交易日比較。）"""
    return (date or "") < _expected_date(now)


_CRAWL_ITEM = {"futures": "taifex_futures", "options": "taifex_options", "pcr": "taifex_pcr", "large": "taifex_large"}


def _item_date(key: str, out: Dict) -> Optional[str]:
    try:
        if key == "futures":
            return (out.get("futures") or {}).get("date")
        if key == "options":
            return out.get("options_date")
        if key == "pcr":
            return _pcr_date(out.get("pcr"))
        if key == "large":
            return (out.get("large") or {}).get("date")
    except Exception:
        return None
    return None


def _remember_fut(src: str, fut: Dict) -> None:
    """跨來源比對用（12/25）：記下這個來源某天各法人的大台等效淨未平倉。只記數字、不影響採用哪份資料。"""
    try:
        from crawler import validate
        for day in [fut] + list((fut or {}).get("history") or [])[-5:]:
            its = (day or {}).get("items") or {}
            vals = {w: it.get("equiv_net_oi") for w, it in its.items() if isinstance(it.get("equiv_net_oi"), (int, float))}
            validate.remember("taifex_futures", src, (day or {}).get("date"), vals)
    except Exception:
        pass


def _crawl(key: str, src: str, t0: float, out: Optional[Dict] = None, err: Optional[Exception] = None) -> None:
    """抓取模組紀錄（12/25）：成功時依資料日期分「正常／只拿到舊日期」；失敗依原因分「尚未公布／被驗證擋下／內容不對／失敗」。"""
    try:
        import crawler
        item = _CRAWL_ITEM.get(key, key)
        ms = (time.time() - t0) * 1000.0
        if err is None:
            d = _item_date(key, out or {})
            crawler.note(item, src, "stale" if (d and _need_newer(d)) else ("ok" if d else "bad"), as_of=d, ms=ms,
                         err=None if d else "解析後沒有資料日期")
            return
        st = ("empty" if isinstance(err, NoData) else "blocked" if isinstance(err, Blocked)
              else "bad" if "對不上" in str(err) or "非 JSON" in str(err) or "無法辨識" in str(err) else "error")
        crawler.note(item, src, st, ms=ms, err=str(err))
    except Exception:
        pass


def _track(key: str, src: str):
    try:
        import crawler
        return crawler.track(_CRAWL_ITEM.get(key, key), src)
    except Exception:
        import contextlib
        return contextlib.nullcontext()


def _csv_parts(key: str, fn, text: str, src: str = "OpenAPI 回 CSV 格式") -> Dict:
    """中文標題 CSV → 要放進結果的欄位；內容對不上就丟例外。"""
    if key == "futures":
        return {key: parse_futures_csv(text)}
    rows = csv_rows(text, key)
    got = fn(rows)
    if not got:
        sample = rows[0] if rows else {}
        raise RuntimeError(f"{src}，{key} 內容對不上預期（{len(rows)} 列，首列：{str(sample)[:160]}），本次略過、不以舊值冒充")
    return {key: got, **({"options_date": options_date(rows)} if key == "options" else {})}


def _open_data(key: str, fn, out: Dict) -> None:
    """OpenAPI 這次沒拿到這一項時，改讀期交所登記在政府資料開放平臺的下載檔（同一批數字、另一台主機）。
    拿到的日期比手上舊時，由 merge_keep_last 保留手上那份。"""
    def parse(text):
        got = _csv_parts(key, fn, text, "開放資料檔")
        if key == "futures" and not got[key].get("items"):
            raise RuntimeError("開放資料檔，futures 內容對不上預期")
        return got
    try:
        import backup_tw
        got = backup_tw.taifex_file(key, parse)
    except Exception as e:
        logger.warning(f"taifex {key} 開放資料檔：{type(e).__name__}")
        return
    if got:
        out.update(got)
        out[f"{key}_source"] = "期交所開放資料檔"
        logger.info(f"taifex {key}：OpenAPI 沒有資料，改用期交所開放資料檔（{_item_date(key, got)}）")
        if key == "futures":
            _remember_fut("taifex_opendata", got[key])


_KEYS = (("futures", "/MarketDataOfMajorInstitutionalTradersDetailsOfFuturesContractsBytheDate", parse_futures),
         ("options", "/MarketDataOfMajorInstitutionalTradersDetailsOfCallsAndPutsBytheDate", parse_options),
         ("pcr", "/PutCallRatio", parse_pcr), ("large", "/OpenInterestOfLargeTradersFutures", parse_large))


def _same_day(now: Optional[datetime] = None) -> bool:
    """今天是交易日而且已過 15:00：應有日期就是今天。"""
    now = now or _tpe_now()
    return _expected_date(now) == now.strftime("%Y-%m-%d")


def pending(v: Optional[Dict] = None, now: Optional[datetime] = None) -> List[str]:
    """手上還不是應有最新一天的項目。期貨用 FinMind 補的也算還沒拿到官方那份。"""
    v = v if v is not None else (_cache["v"] or {})
    return [k for k, _p, _f in _KEYS if _need_newer(_item_date(k, v), now)
            or k == "futures" and (v.get("futures") or {}).get("source") == "finmind"]


def _held(key: str, v: Dict) -> Dict:
    return {k: v[k] for k in (key, f"{key}_source") + (("options_date",) if key == "options" else ()) if v.get(k)}


def _from_web(key: str, fn, out: Dict, back: bool) -> bool:
    """期交所網站下載檔。查「應有的交易日」而非今天；back：那一天沒有資料（例如臨時休市）時再往前一個交易日查一次，
    拿到比手上新的就採用；不往前查時只採用應有的那一天。回傳這一項是否已是應有的最新一天。"""
    day = _expected_dt()
    for _ in range(2 if back else 1):
        t0 = time.time()
        try:
            with _track(key, "taifex_web"):
                got = {"futures": fetch_futures_web(day)} if key == "futures" else fetch_rest_web(key, fn, day)
            _crawl(key, "taifex_web", t0, got)
            if key == "futures":
                _remember_fut("taifex_web", got["futures"])
            has = bool(got["futures"].get("items")) if key == "futures" else True
            old, new = _item_date(key, out) or "", _item_date(key, got) or ""
            if has and new > old and (back or not _need_newer(new)):
                out.update(got)
                out[f"{key}_source"] = "期交所網站 CSV"
                logger.info(f"taifex {key}：OpenAPI 無新資料，改用網站 CSV（{new}）")
            if has:
                break                       # 有資料但不比現有新：不用再往前找
        except Blocked as e:
            out["errors"].append(f"{key}_web: {e}")
            if not isinstance(e, Cooling):       # 冷卻中沒有連線：不算一次抓取，也不累計失敗次數（12/26）
                _crawl(key, "taifex_web", t0, err=e)
            # 第一次被擋記一則警告，冷卻期間只記 info（不每小時洗版）；不往前一天再打
            (logger.warning if _web_block["n"] <= 1 and "冷卻中" not in str(e) else logger.info)(
                f"taifex {key}_web({day:%Y-%m-%d}): {e}")
            break
        except Exception as e:
            out["errors"].append(f"{key}_web: {e}")
            _crawl(key, "taifex_web", t0, err=e)
            (logger.info if isinstance(e, NoData) else logger.warning)(f"taifex {key}_web({day:%Y-%m-%d}): {e}")
        day = _prev_trading(day)
    return bool(out.get(key)) and not _need_newer(_item_date(key, out))


def _from_openapi(key: str, path: str, fn, out: Dict) -> None:
    t0 = time.time()
    try:
        with _track(key, "taifex_openapi"):
            raw = _get(path)
            if isinstance(raw, CsvText):
                out.update(_csv_parts(key, fn, raw))
                out[f"{key}_source"] = "期交所 OpenAPI（CSV 格式）"
            else:
                out[key] = fn(raw)
                if key == "options":
                    out["options_date"] = options_date(raw)
        _crawl(key, "taifex_openapi", t0, out)
        if key == "futures":
            _remember_fut("taifex_openapi", out.get("futures") or {})
    except Exception as e:
        out["errors"].append(f"{key}: {e}")
        (logger.info if isinstance(e, (NoData, Cooling)) else logger.warning)(f"taifex {key}: {e}")
        if not isinstance(e, Cooling):           # 冷卻中沒有連線：不算一次抓取
            _crawl(key, "taifex_openapi", t0, err=e)


def fetch_taifex() -> Dict:
    """四項各自抓。當天下午手上已有今天官方數字的不重抓（隔天清晨 OpenAPI 換日後會再核對一次）；
    手上是前一天的，先問網站下載檔（OpenAPI 當天不會更新），網站沒有才問 OpenAPI。其他時間照舊先問 OpenAPI。"""
    out = {"at": time.time(), "errors": []}
    held, today = _cache["v"] or {}, _same_day()
    todo = pending(held) if today else []
    for key, path, fn in _KEYS:
        if today and key not in todo and _held(key, held):
            out.update(_held(key, held))
            continue
        asked = today and bool(held.get(key))
        if asked and _from_web(key, fn, out, back=False):
            continue
        _from_openapi(key, path, fn, out)
        if not (out.get(key) if key != "futures" else (out.get(key) or {}).get("items")):
            _open_data(key, fn, out)
        has = bool((out.get(key) or {}).get("items")) if key == "futures" else bool(out.get(key))
        if not asked and (not has or _need_newer(_item_date(key, out))) and (key == "futures" or key in pending(held)):
            _from_web(key, fn, out, back=True)      # OpenAPI 失敗或還停在前一天；手上已是最新的不必再問
    return out


REST_RECHECK_S = 12 * 3600


def _complete(v: Dict) -> bool:
    """四項內容都齊：期貨與選擇權三大法人都在（選擇權買權、賣權都有）、Put/Call 比與大額交易人有數字。只看日期會把缺一角的當成最新。"""
    whos = [w for _k, w in _HIST_WHO]
    fut, opt = (v.get("futures") or {}).get("items") or {}, v.get("options") or {}
    return all(w in fut for w in whos) and bool(v.get("pcr")) and bool(v.get("large")) and \
        all(None not in ((opt.get(w) or {}).get("call_net_oi"), (opt.get(w) or {}).get("put_net_oi")) for w in whos)


def _rest_enough(now: Optional[datetime] = None, v: Optional[Dict] = None) -> bool:
    """四項都已是應有最新一天的官方數字，而且今天休市（不會有新資料）或對方正在拒絕連線：12 小時內不再問（1/1）。
    後者是為了不在早上白問、把停問時間越推越長，讓下午三點真的要抓的時候還能去問。"""
    v = v if v is not None else _cache["v"]
    block_cooldown.load(_api_block, _API_BLOCK_META)
    return bool(v) and (not _trading(now or _tpe_now()) or bool(_api_block.get("n"))) and _complete(v) and not pending(v, now) and \
        0 <= time.time() - float(v.get("fetched_at") or 0) < REST_RECHECK_S


def outcome_text(v: Optional[Dict], day: Optional[str]) -> str:
    """給排程紀錄用的一句話：這次真的拿到、還是沿用手上的（1/1：全部被拒時原本仍寫「已更新」）。"""
    v, st = v or {}, (v or {}).get("stale") or []
    if not day:
        return "這次沒有取得資料，或紀錄沒有寫入"
    if time.time() - float(v.get("fetched_at") or 0) > 300:
        return f"手上已是應有的最新資料（{day}），這次沒有重抓"
    return f"沿用手上的資料（{day}），這次沒取得：{'、'.join(st)}" if st else f"目前為 {day}"


_refreshing = {"on": False}


def _bg_refresh():
    try:
        get_taifex(force=True)
    except Exception as e:
        logger.warning(f"taifex 背景更新失敗: {e}")
    finally:
        _refreshing["on"] = False


def get_taifex(force: bool = False) -> Dict:
    with _lock:
        ttl = 180 if _cache["v"] and any(_need_newer(_item_date(k, _cache["v"])) for k, _p, _f in _KEYS) else _TTL
        if not force and _cache["v"] and time.time() - _cache["ts"] < ttl:
            return _cache["v"]
        if not force and _cache["v"]:
            # ★ 2026-12-04：快取過期時網頁請求不再同步等期交所（12/04 07:27 期交所逾時，網頁卡 15.8 秒被使用者放棄）。
            # 先回上一次的資料（帶原本的資料日期，前端照實顯示日期），背景只開一條更新；排程與輪詢用 force=True 照舊同步抓
            if not _refreshing["on"]:
                _refreshing["on"] = True
                try:
                    threading.Thread(target=_bg_refresh, name="taifex-refresh", daemon=True).start()
                except Exception as e:                 # 開不了執行緒：不讓旗標卡住，下次請求再試；本次照樣回舊資料
                    _refreshing["on"] = False
                    logger.warning(f"taifex 背景更新無法啟動: {e}")
            return _cache["v"]
    # 刷新整段（抓取→與快取合併→寫回）一次只跑一條：排程 force 與背景更新重疊時，後者等前者寫完、
    # 再以最新快取為基準合併，不會用較舊的結果蓋掉別條剛寫入的較新資料（Codex 12/08 第 4、5 輪）
    with _refresh_lock:
        held = _cache["v"]
        if _rest_enough(v=held or {}):
            with _lock:
                if _cache["v"] is held:            # 檢查期間被換成別份的話，不可以替它延長有效時間
                    _cache["ts"] = time.time()
            return held
        if not force:
            with _lock:
                if _cache["v"] is not None:        # 等鎖期間別條已刷新完：直接用（不重抓）
                    return _cache["v"]
        f = fetch_taifex()
        f["fetched_at"] = time.time()
        for _ in range(3):
            base = _cache["v"]
            v = apply_finmind(merge_keep_last(dict(f), base))
            with _lock:
                if _cache["v"] is base:            # 合併期間快取沒被換過（例如網頁冷啟動載入資料庫值）才寫回
                    _cache["v"], _cache["ts"] = v, time.time()
                    break
        else:
            with _lock:                            # 連續被換：以當下快取為基準直接合併（純計算，不再連網）
                v = merge_keep_last(dict(f), _cache["v"])
                _cache["v"], _cache["ts"] = v, time.time()
        _watch_outcome(f, v)
        return v


def _watch_outcome(f: Dict, v: Dict) -> None:
    """2026-12-17：期貨籌碼 OpenAPI 與網站 CSV 都失敗時計入連續失敗。
    ★ 2026-12-25：改在 FinMind 補位之後才判定——FinMind 已補上比官方新的日期時不算失敗（原本先記失敗再補位，會誤報）。"""
    try:
        import source_watch
        ok = bool((f.get("futures") or {}).get("items")) or (v.get("futures") or {}).get("source") == "finmind"
        source_watch.outcome("taifex", ok, "" if ok else "期貨三大法人：OpenAPI、網站 CSV、FinMind 都沒有新資料")
    except Exception:
        pass


def apply_finmind(v: Dict) -> Dict:
    """期交所開放資料常比實際晚一個交易日更新。FinMind 的期貨三大法人若日期比較新，就用它的數字
    （同樣換算成大台等效口數），並標記 source=finmind，前端會顯示來源；比較舊或抓失敗就維持原樣。"""
    try:
        cur = ((v.get("futures") or {}).get("date")) or ""
        if cur and not _need_newer(cur):
            return v          # ★ 2026-12-04（Codex #4）：官方已是應有的最新日，不必再用 FinMind 額度
        import finmind_data as finmind
        t0 = time.time()
        with _track("futures", "finmind_fut"):
            fm = finmind.futures_inst()
        try:
            import crawler
            _d = fm.get("date") if fm.get("ok") and fm.get("items") else None
            crawler.note("taifex_futures", "finmind_fut",
                         ("stale" if (fm.get("stale") or _need_newer(_d)) else "ok") if _d else "error",
                         as_of=_d, ms=(time.time() - t0) * 1000.0, err=None if _d else str(fm.get("error") or "沒有資料")[:120])
        except Exception:
            pass
        if fm.get("ok"):
            _remember_fut("finmind_fut", fm)
        if fm.get("ok") and fm.get("items") and fm["date"] > cur:
            v["futures"] = {"date": fm["date"], "items": fm["items"], "source": "finmind", "v": FUT_V}
            v["stale"] = [k for k in v.get("stale", []) if k != "futures"]
            if fm.get("stale"):     # FinMind 這次也是沿用快取：照實標「沿用前次」（Codex 12/08 第 11 輪）
                v["stale"].append("futures")
            v["futures_source"] = f"FinMind（期交所開放資料目前只到 {cur or '無資料'}）"
    except Exception as e:
        logger.warning(f"taifex apply_finmind: {e}")
    return v


def _opt_keep(old: Dict, new: Dict) -> bool:
    """手上那份選擇權要留著：這次的日期比較舊，或同一天卻少了某個法人、某一邊（1/2，和期貨同一個規則）。"""
    o, n = old.get("options") or {}, new.get("options") or {}
    od, nd = old.get("options_date") or "", new.get("options_date") or ""
    if not o or not n or not nd:
        return False
    def cells(x):
        return {(w, k) for w, v in x.items() if isinstance(v, dict) for k, y in v.items() if y is not None}
    return nd < od or nd == od and cells(n) < cells(o)


def merge_keep_last(new: Dict, old: Optional[Dict]) -> Dict:
    """某個來源這次抓失敗（例如期交所收盤後資料重發佈、回傳空內容）就沿用上一次成功的值，並標記 stale。"""
    new["stale"] = []
    if not old:
        return new
    for k in ("futures", "options", "pcr", "large"):
        bad = k not in new or not new.get(k) or (k == "futures" and not (new.get(k) or {}).get("items"))
        if bad and old.get(k):
            new[k] = old[k]
            new["stale"].append(k)
            if k == "options":
                new["options_date"] = old.get("options_date")   # 沿用舊選擇權時，日期也跟著沿用
    # ★ 2026-12-04（Codex #4）：期貨三大法人日期不倒退——這次拿到的比手上的舊（例如 OpenAPI 還沒更新、
    # 先前已由官網 CSV／FinMind 拿到較新一天），保留較新的那份，不標舊資料
    of, nf = old.get("futures") or {}, new.get("futures") or {}
    _ost = set(old.get("stale") or [])
    _partial = (of.get("items") and nf.get("items") and nf.get("date") == of.get("date")
                and set(nf["items"]) < set(of["items"]))   # 同一天這次少了某個法人：保留完整的那份（Codex 12/08 第 9 輪）
    if _partial or (of.get("items") and nf.get("items") and (nf.get("date") or "") < (of.get("date") or "")):
        new["futures"] = of
        for _k in ("futures_source",):
            if old.get(_k):
                new[_k] = old[_k]
        if "futures" in _ost:
            new["stale"].append("futures")          # 保留的舊值原本就標「沿用前次」：標記跟著保留（Codex 12/08 第 5 輪）
    # 大額交易人同樣不倒退：這次拿到的日期比手上的舊，保留較新的那份
    ol, nl = old.get("large") or {}, new.get("large") or {}
    if ol.get("date") and nl.get("date") and nl["date"] < ol["date"]:
        new["large"] = ol
        if "large" in _ost:
            new["stale"].append("large")
    # 選擇權、P/C 比也不倒退（Codex 12/08 第 8 輪：原本較舊的選擇權／P/C 會蓋掉手上較新的）
    if _opt_keep(old, new):     # 兩邊日期都已知才比
        new["options"], new["options_date"] = old["options"], old.get("options_date")
        if "options" in _ost:
            new["stale"].append("options")
    if _pcr_date(new.get("pcr")) < _pcr_date(old.get("pcr")) and old.get("pcr"):
        new["pcr"] = old["pcr"]
        if "pcr" in _ost:
            new["stale"].append("pcr")
    new["stale"] = list(dict.fromkeys(new["stale"]))
    return new


FUT_V = 2     # 期貨資料驗證版本（三種契約到齊、日期有效）；歷史紀錄的 "v" 同一個版本號


def _drop_future(rec: Dict, today: str) -> Dict:
    """資料庫存的紀錄逐項剔除未來日期（舊版曾接受格式正確的未來日期；Codex 12/08 第 12、13 輪）：
    期貨、選擇權、大額交易人日期晚於今天就整項拿掉，P/C 比逐列剔除。"""
    if not isinstance(rec, dict):
        return {}
    r = dict(rec)
    # 沒有驗證版本標記的期貨（部署前舊版存的：可能缺契約算錯口數，或抓取時間被整包刷新而無從驗證日期）一律不採用，
    # 等本版重新抓到再用（Codex 12/08 第 17 輪）
    if r.get("futures") and ((r["futures"] or {}).get("v") or 0) < FUT_V:
        r.pop("futures", None)
        r.pop("futures_fa", None)
    # 整筆紀錄沒有版本標記（部署前舊版存的）：選擇權、P/C 比、大額交易人也可能是舊版誤收的未來日期，
    # 到了標示的日期會被當成當天資料，一律不採用，等本版重新抓到（Codex 12/08 第 18 輪）
    if (r.get("rv") or 0) < FUT_V:
        for k in ("options", "options_date", "pcr", "large"):
            r.pop(k, None)
    # 也不可晚於「抓取當天」（台北）：舊版在 12/07 抓到、標成 12/08 的紀錄，到了 12/08 仍不採用（Codex 12/08 第 16 輪）
    try:
        _ts = float(r.get("futures_fa") or r.get("fetched_at"))
        _fd = (datetime.utcfromtimestamp(_ts) + timedelta(hours=8)).strftime("%Y-%m-%d") if _ts > 1e9 else ""
        if _fd and ((r.get("futures") or {}).get("date") or "") > _fd:
            r.pop("futures", None)
            r.pop("futures_fa", None)
    except (TypeError, ValueError, OverflowError, OSError):
        pass
    if ((r.get("futures") or {}).get("date") or "") > today:
        r.pop("futures", None)
        r.pop("futures_fa", None)
    if r.get("options") and (r.get("options_date") or "") > today:
        r.pop("options", None)
        r.pop("options_date", None)
    if ((r.get("large") or {}).get("date") or "") > today:
        r.pop("large", None)
    if r.get("pcr"):
        r["pcr"] = [p for p in r["pcr"] if str((p or {}).get("date") or "") <= today]
    return r


def _pcr_date(p) -> str:
    """P/C 比清單最後一筆的日期（沒有就空字串）。"""
    try:
        return str((p or [])[-1].get("date") or "")
    except Exception:
        return ""


def _read(store, key):
    """讀 meta，分清楚「沒有資料」與「讀取失敗」：失敗回 ("error", None)，呼叫端不可當成空的覆寫回去
    （Codex 12/08 第 8 輪：暫時讀取失敗時，原本會把整份歷史換成只有今天一天）。測試用的簡易 store 沒有 read_meta 時退回 get_meta。"""
    rm = getattr(store, "read_meta", None)
    if callable(rm):
        try:
            st, v = rm(key)
            return (st, v) if st in ("ok", "missing", "error") else ("error", None)
        except Exception:
            return ("error", None)
    v = store.get_meta(key)
    return ("ok", v) if v is not None else ("missing", None)


def _fut_src(fut: Dict) -> str:
    """期貨三大法人這份數字的來源。期交所（OpenAPI、網站 CSV、站主手動匯入）沒有 source 欄；FinMind 補的一律有。"""
    return fut.get("source") or "taifex"


def update_hist(store, data: Optional[Dict] = None) -> Optional[str]:
    """把當日外資／投信／自營商大台等效淨未平倉與 P/C 比記進 meta taifex_hist（保留 40 日），回傳日期。
    資料庫讀取或寫入失敗回 None（不把失敗回報成已更新）。"""
    data = data or get_taifex()
    fut = data.get("futures") or {}
    d = fut.get("date")
    if not d or not fut.get("items"):
        return None
    _fa = data.get("fetched_at") or 0
    # 整段（taifex_last 與 taifex_hist）只取一次鎖：較早的結果不會在兩次取鎖之間插隊（Codex 12/08 第 7 輪）
    with _hist_lock:
        st, _prev_all = _read(store, "taifex_last")
        if st == "error":
            logger.warning("taifex update_hist：讀取 taifex_last 失敗，本次不寫入")
            return None
        _prev_all = _prev_all if isinstance(_prev_all, dict) else {}
        _today = _tpe_now().strftime("%Y-%m-%d")
        # 舊版曾接受格式正確的未來日期：資料庫裡未來日期的各項不採用，否則之後正確的日期都會被當成較舊（Codex 12/08 第 12、13 輪）
        _prev_all = _drop_future(_prev_all, _today)
        # ★ 2026-12-04（Codex 審查）：資料庫裡已有較新一天就不蓋回較舊的（例如重啟後記憶體空、排程先拿到 OpenAPI 舊資料）
        _prev = (_prev_all.get("futures") or {}).get("date") or ""
        # 期貨數字實際採用的那份的抓取時間（沿用資料庫期貨時也沿用它的時間；Codex 12/08 第 12 輪）
        _pfa = _prev_all.get("futures_fa") or _prev_all.get("fetched_at") or 0
        # 同一交易日：較早抓到的結果晚到時不覆蓋較新的（Codex 12/08 第 6 輪）
        # 同一交易日：較早抓到的結果晚到時不覆蓋 taifex_last（Codex 12/08 第 6 輪）；歷史仍照逐日抓取時間判斷
        # （上次歷史寫入失敗時，這裡才補得回該日；Codex 12/08 第 9 輪）
        _late = d == _prev and _fa < _pfa
        if d >= _prev and not _late:
            rec = {k: data.get(k) for k in ("futures", "options", "options_date", "pcr", "large", "fetched_at")}
            rec["futures_fa"] = _fa
            rec["rv"] = FUT_V                  # 整筆紀錄由本版寫入（沿用的各項都已先過 _drop_future）
            # ★ 12/05 Codex 稽核 #6：重啟後記憶體沒有舊值，這次若只拿到期貨、選擇權／P/C／大額交易人沒拿到，
            # 原本會用空值蓋掉資料庫裡上一份成功的值（當天都補不回來）。缺的項目沿用資料庫舊值（讀回時本來就標「沿用前次」）。
            for k in ("options", "pcr", "large"):
                if not rec.get(k) and _prev_all.get(k):
                    rec[k] = _prev_all[k]
                    if k == "options":
                        rec["options_date"] = _prev_all.get("options_date")
            # 大額交易人、選擇權、P/C 比的日期都不倒退（重啟後記憶體沒有舊值時，以資料庫為準；Codex 12/08 第 8 輪）
            _pl, _nl = _prev_all.get("large") or {}, rec.get("large") or {}
            if _pl.get("date") and _nl.get("date") and _nl["date"] < _pl["date"]:
                rec["large"] = _pl
            if _opt_keep(_prev_all, rec):
                rec["options"], rec["options_date"] = _prev_all["options"], _prev_all.get("options_date")
            if _prev_all.get("pcr") and _pcr_date(rec.get("pcr")) < _pcr_date(_prev_all.get("pcr")):
                rec["pcr"] = _prev_all["pcr"]
            _pf = _prev_all.get("futures") or {}
            if _pf.get("date") == d and set(fut["items"]) < set(_pf.get("items") or {}):
                rec["futures"], rec["futures_fa"] = _pf, _pfa   # 同一天這次少了某個法人：保留資料庫裡完整的那份（連同它的抓取時間）
            if store.set_meta("taifex_last", rec) is False:
                logger.warning("taifex update_hist：寫入 taifex_last 失敗")
                return None
        # 讀－改－寫整份歷史：並行時不互相抹掉對方新增的日期（Codex 12/08 第 4 輪）
        st, hist = _read(store, "taifex_hist")
        if st == "error":
            logger.warning("taifex update_hist：讀取 taifex_hist 失敗，本次不寫入（不以空的歷史覆蓋）")
            return None
        hist = hist if isinstance(hist, dict) else {}
        # 換到較新一天前，上一份 taifex_last 那天若因當時歷史寫入失敗而缺漏，先用它補上（Codex 12/08 第 13 輪）
        _pf0 = _prev_all.get("futures") or {}
        # 已有該日但比 taifex_last 的版本舊（當時歷史寫入失敗）也一併更新（Codex 12/08 第 15 輪）
        if (_prev and _prev < d and _pf0.get("items") and not _late
                and (_prev not in hist or ((hist.get(_prev) or {}).get("v") or 0) < FUT_V
                     or ((hist.get(_prev) or {}).get("fetched_at") or 0) < _pfa)):
            _pp = next((p for p in reversed(_prev_all.get("pcr") or []) if (p or {}).get("date") == _prev), None)
            hist[_prev] = {"v": FUT_V, "equiv": {k: v.get("equiv_net_oi") for k, v in _pf0["items"].items()},
                           "pcr_oi": _pp["oi_ratio"] if _pp else None, "fetched_at": _pfa, "src": _fut_src(_pf0)}
        # 歷史該日一律取自「資料庫裡該日最權威的那份」：這次寫入的 taifex_last（rec），或較早的結果晚到時沿用的
        # taifex_last（_prev_all）；只有這次是比 taifex_last 舊的另一天，才用這次抓到的資料。
        # 上次寫歷史失敗後，之後不論晚到或只拿到部分法人，都能把該日補成 taifex_last 的版本（Codex 12/08 第 11 輪）
        if _late:
            _auth = _prev_all
        elif d >= _prev:
            _auth = rec
        else:
            _auth = {"futures": fut, "pcr": data.get("pcr"), "fetched_at": _fa}
        _af = _auth.get("futures") or {}
        if _af.get("date") != d or not _af.get("items"):
            return None
        _src_items = _af["items"]
        _src_pcr = next((p for p in reversed(_auth.get("pcr") or []) if (p or {}).get("date") == d), None)
        _src_fa = (_pfa if _late else _auth.get("futures_fa") or _auth.get("fetched_at")) or 0
        # 每一天記下該筆資料的抓取時間：同一天已有較新的版本就不覆蓋（Codex 12/08 第 8 輪）
        _old = hist.get(d) or {}
        _old_ok = (_old.get("v") or 0) >= FUT_V          # 舊版（未驗證）的同日歷史不擋、也不沿用（Codex 12/08 第 17 輪）
        if _old_ok and _src_fa < (_old.get("fetched_at") or 0):
            return d
        _oe = _old.get("equiv") or {}
        _ne = {k: v["equiv_net_oi"] for k, v in _src_items.items()}
        # 同一天這次少了某個法人：整份保留既有的完整版本，不混用兩個版本（與 taifex_last 一致；Codex 12/08 第 9、10 輪）
        _eq = _oe if (_old_ok and set(_ne) < set(_oe)) else _ne
        hist[d] = {"v": FUT_V, "equiv": _eq, "pcr_oi": _src_pcr["oi_ratio"] if _src_pcr else (_old.get("pcr_oi") if _old_ok else None), "fetched_at": _src_fa}
        _fsrc = _old.get("src") if _eq is _oe else _fut_src(_af)
        if _fsrc:                              # 沿用沒有來源記號的舊紀錄時不補記號（來源不明，會員端不顯示）
            hist[d]["src"] = _fsrc
        for k in [k for k in hist if k > _today]:
            hist.pop(k, None)                  # 先清掉未來日期的歷史（舊版留下的），再套 40 日上限
        for k in sorted(hist)[:-40]:
            hist.pop(k, None)
        if store.set_meta("taifex_hist", hist) is False:
            logger.warning("taifex update_hist：寫入 taifex_hist 失敗")
            return None
    return d


HIST_DAYS = 40
_HIST_WHO = (("foreign", "外資及陸資"), ("trust", "投信"), ("dealer", "自營商"))


def _drop_future_hist(h) -> Dict:
    t = _tpe_now().strftime("%Y-%m-%d")
    return {d: v for d, v in h.items() if d <= t} if isinstance(h, dict) else {}


def history_fields(out: Dict, pcr, hist) -> Dict:
    """12/27 全站改版：近 40 個交易日的期貨未平倉（大台等效，口）與 P/C 比（未平倉，%）序列，以及 5 個交易日前的值。
    只用站內逐日存檔與期交所逐日清單真的有的數字；中間缺的交易日列在 missing，不補值。
    · history：[{d, foreign, trust, dealer, pcr}] 舊到新；某一項沒有就是 None。
    · history 的 src（只給站主）：沒有＝期交所；finmind＝FinMind 補的；unknown＝加記號之前存的，來源不明。
    · 休市日曆無法確認時 history_missing 是 None、d5 是 None，不猜哪天是交易日。
    · d5：{futures: {date, foreign, trust, dealer}, pcr: {date, oi_ratio}}；那一天沒有資料就是 None，不拿更早的一天代替。"""
    days: Dict[str, Dict] = {}
    for d, h in (hist or {}).items():
        if not isinstance(h, dict) or (h.get("v") or 0) < FUT_V:
            continue
        eq = h.get("equiv") or {}
        days[d] = {"d": d, **{k: eq.get(w) for k, w in _HIST_WHO}, "pcr": h.get("pcr_oi"),
                   **({} if h.get("src") == "taifex" else {"src": h.get("src") or "unknown"})}
    f = out.get("items") or {}
    if out.get("date") and f:                      # 最新一天以畫面上同一份為準
        row = days.setdefault(out["date"], {"d": out["date"], "pcr": None})
        row.update({k: (f.get(w) or {}).get("equiv_net_oi") for k, w in _HIST_WHO})
        row.pop("src", None)
        if out.get("source") == "finmind":
            row["src"] = "finmind"
    for p in pcr or []:                            # P/C 比以期交所逐日清單為準
        if p.get("oi_ratio") is not None:
            row = days.setdefault(str(p["date"]), {"d": str(p["date"]), **{k: None for k, _ in _HIST_WHO}})
            row["pcr"] = p["oi_ratio"]
    seq = [days[d] for d in sorted(days)][-HIST_DAYS:]
    missing, d5 = [], {"futures": None, "pcr": None}
    try:
        import market_history as mh
        if len(seq) > 1:
            pv = mh.prev_days(seq[-1]["d"], HIST_DAYS)
            known = len(pv) == HIST_DAYS or (pv and pv[-1] <= seq[0]["d"])      # 日曆確認得到序列最早那天
            missing = sorted({d for d in pv if d >= seq[0]["d"]} - {x["d"] for x in seq}) if known else None
        by = {x["d"]: x for x in seq}
        fd, pd_ = out.get("date"), (out.get("pcr") or {}).get("date")
        if fd and (b := by.get((mh.prev_days(fd, 5) + [None] * 5)[4])) and b.get("foreign") is not None:
            d5["futures"] = {"date": b["d"], **{k: b.get(k) for k, _ in _HIST_WHO}, **({"src": b["src"]} if b.get("src") else {})}
        if pd_ and (b := by.get((mh.prev_days(str(pd_), 5) + [None] * 5)[4])) and b.get("pcr") is not None:
            d5["pcr"] = {"date": b["d"], "oi_ratio": b["pcr"]}
    except Exception as e:
        logger.warning(f"taifex history_fields: {type(e).__name__}")
    return {"history": seq, "history_missing": missing, "d5": d5}


def _official_hist(hist) -> Dict:
    """會員版歷史：只留確定來自期交所的期貨數字；FinMind 補的、來源不明的舊紀錄都留空（P/C 比來自期交所，照留）。"""
    return {d: h if h.get("src") == "taifex" else {**h, "src": "taifex", "equiv": {}}
            for d, h in (hist or {}).items() if isinstance(h, dict)}


def _official_fut(hist) -> Dict:
    """最新一日是 FinMind 補的時，會員改看期交所最近一天的數字（站內存檔只有大台等效淨額，其餘留空）；沒有就是空的。"""
    for d in sorted(hist or {}, reverse=True):
        eq = hist[d].get("equiv") or {}
        if (hist[d].get("v") or 0) >= FUT_V and eq:
            return {"date": d, "items": {w: {"tx_net_oi": None, "equiv_net_oi": n, "tx_long": None, "tx_short": None}
                                         for w, n in eq.items()}}
    return {}


def summary(store=None, official_only: bool = False) -> Dict:
    """給網頁用：最新一日數字＋ 5 日變化＋白話判讀（只描述，不下買賣建議）。
    official_only（會員）：先排除 FinMind 補的期貨數字，再算五日變化、判讀與歷史，避免由差值反推出來。"""
    if store is not None and _cache["v"] is None:
        # ★ 2026-12-04（Codex #4）：剛重啟、記憶體沒有資料時，網頁不再同步等期交所（逾時可達 20 秒以上）。
        # 先放入資料庫裡最後一次成功的值（ts=0＝已過期），get_taifex() 會立刻回它並在背景只開一條更新
        try:
            last = _drop_future(store.get_meta("taifex_last") or {}, _tpe_now().strftime("%Y-%m-%d"))
            if (last.get("futures") or {}).get("items"):
                with _lock:
                    if _cache["v"] is None:
                        # 資料庫沒存各欄位的日期：選擇權、P/C 比、大額交易人可能比期貨舊，一律先標「沿用前次」，背景更新完就清掉
                        _stl = [k for k in ("options", "pcr", "large") if last.get(k)]
                        if _need_newer(last["futures"].get("date")):
                            _stl.insert(0, "futures")
                        _cache["v"], _cache["ts"] = dict(last, errors=[], stale=_stl), 0.0
            else:
                # 資料庫沒有可用的期貨（例如部署後舊版紀錄被剔除）：先放空的占位（ts=0），get_taifex() 立刻回它、
                # 背景更新；不讓網頁請求同步等期交所占住執行緒（Claude 審查 12/08）。畫面照實顯示「—」
                with _lock:
                    if _cache["v"] is None:
                        _cache["v"], _cache["ts"] = {"errors": [], "stale": [], "fetched_at": 0}, 0.0
        except Exception:
            pass
    data = get_taifex()
    if store is not None:
        # 資料庫（上一次成功寫入的值）任一項比記憶體新、或記憶體根本沒有期貨時，以資料庫為「上一次成功的值」合併一次：
        # 日期不倒退，沿用的項目標「沿用前次」（Codex 12/08 第 8、9、10 輪：重啟後排程先跑、來源只拿到較舊一天；
        # 或記憶體期貨為空時，原本只補空欄位、選擇權／P/C 日期仍會倒退）
        try:
            last = _drop_future(store.get_meta("taifex_last") or {}, _tpe_now().strftime("%Y-%m-%d"))   # 未來日期各項不採用
            _lf, _cf = last.get("futures") or {}, data.get("futures") or {}
            # 各項各自判斷：資料庫期貨不可用（例如未來日期被剔除）時，其餘較新的項目仍照常採用（Codex 12/08 第 14 輪）
            _newer = (_lf.get("items") and (
                not _cf.get("items")
                or (_lf.get("date") or "") > (_cf.get("date") or "")
                or (_lf.get("date") == _cf.get("date") and set(_lf["items"]) > set(_cf.get("items") or {})))) or (
                (last.get("options") and (last.get("options_date") or "") > (data.get("options_date") or ""))
                or (last.get("pcr") and _pcr_date(last.get("pcr")) > _pcr_date(data.get("pcr")))
                or ((last.get("large") or {}).get("date") or "") > ((data.get("large") or {}).get("date") or ""))
            if _newer:
                with _lock:
                    cur = _cache["v"]
                    _db = dict(last, stale=["futures", "options", "pcr", "large"])   # 資料庫的值一律算「沿用前次」
                    merged = merge_keep_last(dict(data), _db)
                    merged["stale"] = list(dict.fromkeys(list(data.get("stale") or []) + merged["stale"]))
                    merged.setdefault("errors", data.get("errors", []))
                    if cur is data:
                        _cache["v"] = merged
                data = merged
        except Exception:
            pass
    fut = data.get("futures") or {}
    stale = data.get("stale", [])
    try:
        _h = _drop_future_hist((store.get_meta("taifex_hist") or {}) if store else {})
    except Exception as e:
        logger.warning(f"taifex summary 讀取歷史: {type(e).__name__}")
        _h = None
    if official_only:
        _h = None if _h is None else _official_hist(_h)
        if _fut_src(fut) != "taifex":
            fut = _official_fut(_h)
            stale = list(dict.fromkeys(["futures", *stale]))      # 期交所還沒更新：照實標「沿用上一次」
    # P/C 清單一律按交易日去重排序（資料庫載入的舊清單可能有重複列；Codex 12/08 第 15 輪）
    pcr = sorted({str(p.get("date")): p for p in (data.get("pcr") or []) if isinstance(p, dict) and p.get("date")}.values(),
                 key=lambda p: str(p.get("date")))
    out = {"date": fut.get("date"), "source": fut.get("source") or "taifex", "errors": data.get("errors", []), "stale": stale, "items": fut.get("items", {}),
           "options": data.get("options"), "options_date": data.get("options_date"),
           "large": data.get("large"), "pcr": pcr[-1] if pcr else None}
    if len(pcr) >= 6:
        out["pcr_chg_5d"] = round(pcr[-1]["oi_ratio"] - pcr[-6]["oi_ratio"], 2)
    f = (fut.get("items") or {}).get("外資及陸資")
    if f:
        out["foreign_equiv_net_oi"] = f["equiv_net_oi"]
        try:
            hist = _h or {}
            # 5 日前＝官方 P/C 比清單（期交所逐交易日）裡往前數 5 個交易日；那天歷史缺漏（例如寫入失敗）或期貨日期
            # 不在清單裡（無從確定交易日）就不算，不拿更早的一天冒充「5 日」（Codex 12/08 第 12 輪）
            _td = sorted({str((p or {}).get("date")) for p in pcr if (p or {}).get("date")})
            _fd = fut.get("date")
            if _fd in _td and _td.index(_fd) >= 5:
                _b = hist.get(_td[_td.index(_fd) - 5]) or {}
                # 只用三種契約都到齊才記錄的歷史（v≥2）當基準；舊版可能缺契約算錯，寧可不顯示（Codex 12/08 第 16 輪）
                if (_b.get("v") or 0) >= FUT_V and "外資及陸資" in (_b.get("equiv") or {}):
                    out["foreign_chg_5d"] = f["equiv_net_oi"] - _b["equiv"]["外資及陸資"]
        except Exception:
            pass
        n = f["equiv_net_oi"]
        out["foreign_note"] = ("外資大台等效淨空單，期貨端偏保守" if n <= -30000 else
                               "外資大台等效淨多單，期貨端偏積極" if n >= 30000 else "外資期貨部位接近中性")
    try:
        if _h is None:
            raise RuntimeError("歷史無法讀取")
        out.update(history_fields(out, pcr, _h))
    except Exception as e:
        logger.warning(f"taifex summary 歷史序列: {type(e).__name__}")
        out.update({"history": None, "history_missing": None, "d5": {"futures": None, "pcr": None}})
    return out
