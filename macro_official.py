"""官方總經資料（2026-12-27）：利率、殖利率、通膨、失業率、匯率、景氣燈號。

只用原始發布機關的公開資料，不經 FRED（FRED 條款不准留存），也不需要金鑰：
  ust      美國財政部 每日公債殖利率（XML，一年一份）
  nyfed    紐約聯邦準備銀行 有效聯邦資金利率與目標區間（JSON）
  bls      美國勞工統計局 失業率、CPI（公開 API v1，每天最多抓一次、一次請求帶兩個序列）
  cbc_fx   中央銀行 新臺幣／美元銀行間收盤匯率（JSON）
  cbc_rate 中央銀行 重貼現率（CSV 停在 2024/3，之後的調整照新聞稿登錄在 CBC_DECISIONS）
  tw_cpi   行政院主計總處 總體統計資料庫的消費者物價總指數（CSV，約 9 KB），年增率由本站計算
  tw_unemp 行政院主計總處 失業率（XML）
  tw_signal 國家發展委員會 景氣對策信號（ZIP 內的 CSV）

主要來源這次抓不到、回空白或資料日比手上舊時，才問第二個官方來源（macro_backup，12/30），畫面標實際出處。

原則：
- 每個來源各自成功或失敗；失敗就沿用上次成功的值，期別照實標示並加 stale，沒有就是 None（畫面顯示「—」），不補值。
- 只有排程會連外；網頁請求只讀記憶體與資料庫（meta `macro_official:<來源>`），重啟後讀回。
- 只供顯示。不接訊號、選股、評分、風控，也不被 fetch_market_regime 使用。
"""
import csv
import io
import json
import logging
import os
import re
import threading
import time
import zipfile
from datetime import date, datetime, timedelta, timezone
from typing import Callable, Dict, List, Optional
from xml.etree.ElementTree import XMLPullParser

import requests

logger = logging.getLogger(__name__)
_TPE = timezone(timedelta(hours=8))
_HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; TaiwanSignal/1.0)"}
_META = "macro_official:"
_BLS_DAY = "macro_official_bls_day"

URL_UST = ("https://home.treasury.gov/resource-center/data-chart-center/interest-rates/pages/xml"
           "?data=daily_treasury_yield_curve&field_tdr_date_value={y}")
URL_NYFED = ("https://markets.newyorkfed.org/api/rates/unsecured/effr/search.json"
             "?startDate={a}&endDate={b}&type=rate")
URL_BLS = "https://api.bls.gov/publicAPI/v1/timeseries/data/"
URL_CBC_FX = "https://cpx.cbc.gov.tw/api/OpenData/FTDOpenData_Day"
URL_CBC_RATE = "https://www.cbc.gov.tw/Public/Data/opendata/webF1.csv"
URL_TW_CPI = "https://ws.dgbas.gov.tw/001/Upload/461/relfile/11525/230555/pr0101a1m.xml"
URL_TW_UNEMP = "https://ws.dgbas.gov.tw/001/Upload/461/relfile/11525/230038/mp0101a07.xml"
URL_TW_SIGNAL = ("https://ws.ndc.gov.tw/Download.ashx?u=LzAwMS9hZG1pbmlzdHJhdG9yLzEwL3JlbGZpbGUvNTc4MS82MzkyL2Vh"
                 "MjM1YmQ5LWQwNTItNGE2OS1hYmZjLWQ1Yzc4NWQzZDBlMi56aXA%3d&n=5pmv5rCj5oyH5qiZ5Y%2bK54eI6JmfLnppcA%3d%3d"
                 "&icon=.zip")

# 央行理監事會：開放資料檔停在 2024/3/22，之後的利率依新聞稿登錄（生效日, 重貼現率, 新聞稿）
CBC_DECISIONS = [("2026-12-18", 2.125, "https://www.cbc.gov.tw/tw/cp-302-197347-b0c83-1.html")]
# 會議日程（和財經日曆的 C16_CBC 相同，測試會比對）。CBC_CONFIRMED：已對過新聞稿的最後一次會議；
# 之後的會議日一過、還沒有人把結果登錄進來，利率就顯示「—，待確認」，不沿用舊值當現值
CBC_MEETINGS = ["2026-03-19", "2026-06-18", "2026-09-17", "2026-12-17",
                "2027-03-18", "2027-06-17", "2027-09-23", "2027-12-16"]
CBC_CONFIRMED = "2026-12-17"

_OGDL = "政府資料開放授權條款第 1 版"
SOURCES: Dict[str, Dict] = {
    "ust": {"name": "美國財政部", "title": "Daily Treasury Par Yield Curve Rates", "region": "us", "lag": 14,
            "url": "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/TextView?type=daily_treasury_yield_curve",
            "item": "macro_ust", "sid": "us_treasury"},
    "nyfed": {"name": "紐約聯邦準備銀行", "title": "Effective Federal Funds Rate", "region": "us", "lag": 14,
              "url": "https://www.newyorkfed.org/markets/reference-rates/effr", "item": "macro_fed", "sid": "nyfed"},
    "bls": {"name": "美國勞工統計局（BLS）", "title": "LNS14000000、CUUR0000SA0", "region": "us", "lag": 75,
            "url": "https://www.bls.gov/data/", "item": "macro_us_labor", "sid": "bls"},
    "cbc_fx": {"name": "中央銀行", "title": "我國與主要貿易對手通貨之匯率日資料（新臺幣／美元）", "region": "tw", "lag": 14,
               "url": "https://data.gov.tw/dataset/7232", "item": "macro_usdtwd", "sid": "cbc_fx"},
    "cbc_rate": {"name": "中央銀行", "title": "中央銀行貼放利率", "region": "tw", "lag": None,
                 "url": "https://data.gov.tw/dataset/6022", "item": "macro_cbc_rate", "sid": "cbc_rate"},
    "tw_cpi": {"name": "行政院主計總處", "title": "總體統計資料庫：消費者物價基本分類指數", "region": "tw", "lag": 75,
               "url": "https://nstatdb.dgbas.gov.tw/", "item": "macro_tw_cpi", "sid": "nst_cpi"},
    "tw_unemp": {"name": "行政院主計總處", "title": "失業率", "region": "tw", "lag": 75,
                 "url": "https://data.gov.tw/dataset/6637", "item": "macro_tw_unemp", "sid": "dgbas_unemp"},
    "tw_signal": {"name": "國家發展委員會", "title": "景氣指標及燈號", "region": "tw", "lag": 85,
                  "url": "https://data.gov.tw/dataset/6099", "item": "macro_tw_signal", "sid": "ndc"},
}
# 鍵 → (名稱, 單位, 頻率 D 日／M 月／S 不定期調整, 來源, 小數位, 合理範圍)
SERIES: Dict[str, tuple] = {
    "fed_target": ("聯準會利率", "%", "S", "nyfed", 2, (-1, 25)),
    "fed_lower": ("聯準會利率下緣", "%", "S", "nyfed", 2, (-1, 25)),
    "effr": ("有效聯邦資金利率", "%", "D", "nyfed", 2, (-1, 25)),
    "ust_3m": ("美債 3 個月", "%", "D", "ust", 2, (-3, 25)),
    "ust_2y": ("美債 2 年", "%", "D", "ust", 2, (-3, 25)),
    "ust_5y": ("美債 5 年", "%", "D", "ust", 2, (-3, 25)),
    "ust_10y": ("美國 10 年期殖利率", "%", "D", "ust", 2, (-3, 25)),
    "ust_30y": ("美債 30 年", "%", "D", "ust", 2, (-3, 25)),
    "us_cpi_yoy": ("美國 CPI 年增率", "%", "M", "bls", 1, (-20, 40)),
    "us_unemp": ("美國失業率", "%", "M", "bls", 1, (0, 40)),
    "usdtwd": ("美元兌新台幣", "元", "D", "cbc_fx", 3, (15, 60)),
    "cbc_rate": ("台灣央行重貼現率", "%", "S", "cbc_rate", 3, (0, 20)),
    "tw_cpi_yoy": ("台灣 CPI 年增率", "%", "M", "tw_cpi", 2, (-20, 40)),
    "tw_unemp": ("台灣失業率", "%", "M", "tw_unemp", 2, (0, 40)),
    "tw_signal": ("景氣對策信號", "分", "M", "tw_signal", 0, (9, 45)),
}
LIGHTS = ("藍", "黃藍", "綠", "黃紅", "紅")
CURVE = [("ust_3m", "3 個月"), ("ust_2y", "2 年"), ("ust_5y", "5 年"), ("ust_10y", "10 年"), ("ust_30y", "30 年")]

_lock = threading.Lock()                       # 保護記憶體內容
_run_lock = threading.Lock()                   # 同時只跑一輪抓取
# 來源 → {"at": 上次成功 epoch, "t": 上次嘗試 epoch, "got": {鍵: 該序列上次取得 epoch}, "err": 失敗原因或 None,
#         "miss": [這次沒解析到的鍵], "series": {鍵: [[期別, 值(, 燈號)], …]}}；失敗狀態一起存，重啟後仍標「沿用」
_mem: Dict[str, Dict] = {}
_err: Dict[str, str] = {}                      # 來源 → 最近一次失敗原因（成功就清掉）；只給站主的紀錄用
_RELOAD = 300                                  # 秒；另一個程序（例如部署時的新舊實例）寫入的資料，最慢這麼久後讀到
_state = {"loaded": False, "tried": 0.0}


class SourceError(Exception):
    """來源回的內容不能用（格式不符、額度用完、筆數不足）。"""


def _today() -> date:
    return datetime.now(_TPE).date()


# ── 解析（純函式，測試用小樣本檔）────────────────────────────────────────
def _num(v) -> Optional[float]:
    try:
        f = float(str(v).strip())
    except (TypeError, ValueError):
        return None
    return f if f == f and abs(f) != float("inf") else None


def _clean(key: str, points: Dict[str, tuple]) -> List[list]:
    """依期別排序，超出合理範圍的點丟掉並記錄（不修正、不補值）。"""
    lo, hi = SERIES[key][5]
    out = []
    for p in sorted(points):
        v = points[p]
        if lo <= v[0] <= hi:
            out.append([p, *v])
        else:
            logger.warning(f"macro_official {key} {p} 超出合理範圍，不採用：{v[0]}")
    return out


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def parse_ust(raw: bytes) -> Dict[str, List[list]]:
    want = {"BC_3MONTH": "ust_3m", "BC_2YEAR": "ust_2y", "BC_5YEAR": "ust_5y", "BC_10YEAR": "ust_10y", "BC_30YEAR": "ust_30y"}
    got: Dict[str, dict] = {k: {} for k in want.values()}
    p = XMLPullParser(("end",))
    p.feed(raw)
    for _, el in p.read_events():
        if _local(el.tag) != "properties":
            continue
        row = {_local(c.tag): c.text for c in el}
        d = str(row.get("NEW_DATE") or "")[:10]
        if re.fullmatch(r"\d{4}-\d\d-\d\d", d):
            for tag, key in want.items():
                v = _num(row.get(tag))
                if v is not None:
                    got[key][d] = (v,)
        el.clear()
    return {k: _clean(k, v) for k, v in got.items()}


def parse_nyfed(raw: bytes) -> Dict[str, List[list]]:
    got: Dict[str, dict] = {"fed_target": {}, "fed_lower": {}, "effr": {}}
    for r in json.loads(raw).get("refRates") or []:
        d = str(r.get("effectiveDate") or "")
        if r.get("type") != "EFFR" or not re.fullmatch(r"\d{4}-\d\d-\d\d", d):
            continue
        for f, key in (("targetRateTo", "fed_target"), ("targetRateFrom", "fed_lower"), ("percentRate", "effr")):
            v = _num(r.get(f))
            if v is not None:
                got[key][d] = (v,)
    return {k: _clean(k, v) for k, v in got.items()}


def parse_bls(raw: bytes) -> Dict[str, List[list]]:
    """CPI 是未季調指數，年增率＝和 12 個月前同月相比，四捨五入到 1 位（BLS 公布的口徑）。缺月（值為 -）就沒有那一期。"""
    j = json.loads(raw)
    if j.get("status") != "REQUEST_SUCCEEDED":
        raise SourceError("BLS：" + "；".join(str(x) for x in (j.get("message") or []))[:160])
    idx: Dict[str, dict] = {}
    for s in (j.get("Results") or {}).get("series") or []:
        m = idx.setdefault(str(s.get("seriesID")), {})
        for r in s.get("data") or []:
            pm = re.fullmatch(r"M(0[1-9]|1[0-2])", str(r.get("period")))
            v = _num(r.get("value"))
            if pm and v is not None:
                m[f"{r.get('year')}-{pm.group(1)}"] = v
    cpi = idx.get("CUUR0000SA0") or {}
    yoy = {}
    for p, v in cpi.items():
        b = cpi.get(f"{int(p[:4]) - 1}{p[4:]}")
        if b:
            yoy[p] = (round((v / b - 1) * 100, 1),)
    return {"us_unemp": _clean("us_unemp", {p: (v,) for p, v in (idx.get("LNS14000000") or {}).items()}),
            "us_cpi_yoy": _clean("us_cpi_yoy", yoy)}


def parse_cbc_fx(raw: bytes) -> Dict[str, List[list]]:
    got = {}
    for r in json.loads(raw.decode("utf-8-sig")):
        d, v = str(r.get("日期") or ""), _num(r.get("NTD_USD"))
        if re.fullmatch(r"\d{8}", d) and v is not None:
            got[f"{d[:4]}-{d[4:6]}-{d[6:]}"] = (v,)
    return {"usdtwd": _clean("usdtwd", got)}


def parse_cbc_rate(raw: bytes) -> Dict[str, List[list]]:
    got = {}
    for r in csv.reader(io.StringIO(raw.decode("big5"))):
        m = re.fullmatch(r"(\d{4})/(\d{1,2})/(\d{1,2})", (r[0] if r else "").strip())
        v = _num(r[1]) if m and len(r) > 1 else None
        if v is not None:
            got[f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"] = (v,)
    if not got:                      # 12/30 斷線測試：回空白或驗證頁時，原本靠內建的決議表變成「抓取成功」、更新取得時間
        return {"cbc_rate": []}
    for d, v, _u in CBC_DECISIONS:
        got[d] = (v,)
    return {"cbc_rate": _clean("cbc_rate", got)}


def _ym(s) -> Optional[str]:
    m = re.fullmatch(r"(\d{4})M(0[1-9]|1[0-2])", str(s or "").strip())
    return f"{m.group(1)}-{m.group(2)}" if m else None


def parse_tw_cpi(chunks) -> Dict[str, List[list]]:
    """官方檔約 16 MB、162 個項目；總指數排在最前面。逐塊解析、用完就清掉，讀完總指數就停，不整份載入。"""
    got: Dict[str, tuple] = {}
    p, seen = XMLPullParser(("start", "end")), False
    root = None
    for ch in chunks:
        p.feed(ch)
        for ev, el in p.read_events():
            if ev == "start":
                if root is None:
                    root = el
                continue
            if _local(el.tag) != "Obs":
                continue
            row = {_local(c.tag): (c.text or "").strip() for c in el}
            root.clear()
            if row.get("Item", "").startswith("總指數"):
                seen = True
                ym, v = _ym(row.get("TIME_PERIOD")), _num(row.get("Item_VALUE"))
                if row.get("TYPE", "").startswith("年增率") and ym and v is not None:
                    got[ym] = (v,)
            elif seen:
                return {"tw_cpi_yoy": _clean("tw_cpi_yoy", got)}
    return {"tw_cpi_yoy": _clean("tw_cpi_yoy", got)}


def parse_tw_unemp(raw: bytes) -> Dict[str, List[list]]:
    got = {}
    p = XMLPullParser(("end",))
    p.feed(raw)
    for _, el in p.read_events():
        if el.tag != "失業率":
            continue
        row = {c.tag: c.text for c in el}
        ym, v = _ym(row.get("年月別_Year_and_month")), _num(row.get("總計_Total_百分比"))
        if ym and v is not None:                      # 只有年份的列是全年平均，不是月資料
            got[ym] = (v,)
        el.clear()
    return {"tw_unemp": _clean("tw_unemp", got)}


def parse_tw_signal(raw: bytes) -> Dict[str, List[list]]:
    got = {}
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        for i in z.infolist():
            if not i.filename.endswith(".csv") or i.filename.startswith("schema") or i.file_size > 5_000_000:
                continue
            rows = csv.DictReader(io.StringIO(z.read(i).decode("utf-8-sig", errors="replace")))
            if "景氣對策信號綜合分數" not in (rows.fieldnames or []):
                continue
            for r in rows:
                d, v, lt = str(r.get("Date") or ""), _num(r.get("景氣對策信號綜合分數")), str(r.get("景氣對策信號") or "").strip()
                if re.fullmatch(r"\d{4}(0[1-9]|1[0-2])", d) and v is not None and lt in LIGHTS:
                    got[f"{d[:4]}-{d[4:]}"] = (int(v), lt)
    return {"tw_signal": _clean("tw_signal", got)}


# ── 抓取（只有排程會呼叫）─────────────────────────────────────────────
def _chunks(r, cap: int):
    """逐塊讀（解壓縮後的大小），累計超過上限就停，不把整份載入記憶體。"""
    n = 0
    for ch in r.iter_content(65536):
        n += len(ch)
        if n > cap:
            raise SourceError(f"檔案超過上限（{cap} bytes）")
        yield ch


def _read(r, cap: int = 8_000_000) -> bytes:
    """GET、POST 共用；r 要以 stream=True 取得。離開時關閉連線。"""
    with r:
        if r.status_code != 200:
            raise SourceError(f"HTTP {r.status_code}")
        return b"".join(_chunks(r, cap))


def _get(url: str, cap: int = 8_000_000, timeout=(8, 40)) -> bytes:
    return _read(requests.get(url, headers=_HEADERS, timeout=timeout, stream=True), cap)


def _have(src: str, key: str) -> List[list]:
    return ((_mem.get(src) or {}).get("series") or {}).get(key) or []


def _ust_year_open(today: date) -> bool:
    """今年的檔案該不該有了：美國今年第一個上班日（元旦、週末以外）收盤後才會建立，台北隔天早上才看得到。"""
    d = date(today.year, 1, 2)
    while d.weekday() > 4 or (d.day == 2 and date(today.year, 1, 1).weekday() == 6):      # 元旦逢週日，週一補假
        d += timedelta(days=1)
    return today > d


def _fetch_ust() -> Dict:
    """1/1：官方一年一份檔，今年的還沒建立時回 404，原本連已經抓到的去年那份也一起丟掉，12/31 的數字因此補不進來。
    改成第一個交易日過後才問今年的；一月裡只有今年那份沒有，就先用去年的。"""
    t = _today()
    y = t.year
    years = ({y} if _ust_year_open(t) else set()) | ({y - 1} if t.month == 1 else set())
    stored = {p[0][:4] for p in _have("ust", "ust_10y")}
    years |= {k for k in range(y - 5, y) if str(k) not in stored}      # 第一次補 5 年，之後每天只抓今年一份
    out: Dict[str, dict] = {}
    for k in sorted(years):
        try:
            got = parse_ust(_get(URL_UST.format(y=k)))
        except SourceError as e:
            if k == y and t.month == 1 and t.day <= 10 and out and "404" in str(e):      # 過了 10 號還沒有，就照實當成抓取失敗
                logger.info(f"美債殖利率：{y} 年的檔案官方還沒建立，先用 {y - 1} 年的")
                continue
            raise
        for key, pts in got.items():
            out.setdefault(key, []).extend(pts)
        if len(years) > 2:
            time.sleep(1.0)
    return out


def _fetch_nyfed() -> Dict:
    t, have = _today(), _have("nyfed", "effr")
    since = [v["since"] for v in ((_mem.get("nyfed") or {}).get("via") or {}).values()]      # 用過備援：從那之前重抓，才能逐日核對
    a = date.fromisoformat(min([have[-1][0], *since])) - timedelta(days=30) if have else t - timedelta(days=365 * 5 + 40)
    return parse_nyfed(_get(URL_NYFED.format(a=a.isoformat(), b=t.isoformat())))


def bls_ask(body: Dict) -> tuple:
    """勞工統計局的網址與內容。站主有設 BLS_API_KEY（免費註冊）就用第 2 版：額度算在自己的金鑰上，不和同一個對外 IP 的其他人共用。"""
    k = (os.environ.get("BLS_API_KEY") or "").strip()
    return (URL_BLS.replace("/v1/", "/v2/"), {**body, "registrationkey": k}) if k else (URL_BLS, body)


def _fetch_bls() -> Optional[Dict]:
    """免金鑰端點以 IP 計每日額度：一天只送一次請求（先登記再送，重啟也不會重送）；今天送過了回 None。"""
    from state_store import store
    day = _today().isoformat()
    if store.get_meta(_BLS_DAY) == day:
        return None
    if not store.set_meta(_BLS_DAY, day):
        raise SourceError("資料庫無法登記今天已抓取，為避免重複請求先不抓")
    y = _today().year
    url, body = bls_ask({"seriesid": ["LNS14000000", "CUUR0000SA0"], "startyear": str(y - 9), "endyear": str(y)})
    return parse_bls(_read(requests.post(url, json=body, headers=_HEADERS, timeout=(8, 40), stream=True)))


def _fetch_tw_cpi() -> Dict:
    """12/30：改抓資料庫的總指數（約 9 KB），不再每天下載 16 MB 的整份檔案；那一份改當備援。
    年增率由指數換算，和官方檔附的年增率逐月核對 2002 年以來 299 個月，全部相同。"""
    import calendar_macro as cm
    u = cm._NST.format(f="A030101015", c=41, fld="1", cod="&codlst0=1", a="9001", b=f"{_today().year - 1911}12")
    idx = cm.parse_nst(cm._get(u, 300_000), [("cpi", "總指數", "", 2)])["cpi"]
    return {"tw_cpi_yoy": _clean("tw_cpi_yoy", {p: (v,) for p, v in cm.growth(idx, 12, 2).items()})}


def _fetch_tw_cpi_file() -> Dict:
    with requests.get(URL_TW_CPI, headers=_HEADERS, timeout=(8, 40), stream=True) as r:
        if r.status_code != 200:
            raise SourceError(f"HTTP {r.status_code}")
        return parse_tw_cpi(_chunks(r, 60_000_000))


FETCH: Dict[str, Callable] = {
    "ust": _fetch_ust, "nyfed": _fetch_nyfed, "bls": _fetch_bls,
    "cbc_fx": lambda: parse_cbc_fx(_get(URL_CBC_FX)), "cbc_rate": lambda: parse_cbc_rate(_get(URL_CBC_RATE)),
    "tw_cpi": _fetch_tw_cpi, "tw_unemp": lambda: parse_tw_unemp(_get(URL_TW_UNEMP)),
    "tw_signal": lambda: parse_tw_signal(_get(URL_TW_SIGNAL)),
}


def _backup_cpi(keys, held) -> Dict:
    import macro_backup as mb
    return {"tw_cpi_yoy": ("dgbas_cpi", mb.ask("dgbas_cpi", URL_TW_CPI, fetch=lambda: _fetch_tw_cpi_file()["tw_cpi_yoy"]))}


def _backup(src: str) -> Optional[Callable]:
    import macro_backup as mb
    return {"ust": mb.ust, "nyfed": mb.fed, "cbc_fx": mb.usdtwd, "tw_cpi": _backup_cpi, "tw_unemp": mb.tw_unemp, "tw_signal": mb.tw_signal}.get(src)


def _fill(src: str, keys: List[str], old: Dict) -> tuple:
    """主要來源沒給的序列改問備援 → ({鍵: 接好的序列}, {鍵: 出處紀錄}, 沒補到的原因)。合理範圍檢查和主要來源相同。"""
    import macro_backup as mb
    held, was, out, via, why = old.get("series") or {}, old.get("via") or {}, {}, {}, []
    try:
        got = _backup(src)(keys, held)
    except mb.Unusable as e:
        return out, via, f"備援：{e}"
    for k in keys:
        if k not in got:
            why.append(f"{k} 沒有取得")
            continue
        sid, pts = got[k]
        try:
            out[k], v = mb.take(sid, held.get(k), _clean(k, {p[0]: tuple(p[1:]) for p in pts}), was.get(k))
            via.update({k: v} if v else {})
        except mb.Unusable as e:
            why.append(str(e))
    return out, via, "備援：" + "；".join(dict.fromkeys(why)) if why else ""


def _merge(old: List[list], new: List[list]) -> List[list]:
    """同一期以新抓到的為準（官方會修訂），舊有而這次沒給的保留。"""
    m = {p[0]: p for p in old or []}
    m.update({p[0]: p for p in new})
    return [m[k] for k in sorted(m)]


def _put(src: str, rec: Dict) -> None:
    """更新記憶體內容與失敗狀態（呼叫端持有 _lock）。"""
    _mem[src] = rec
    if rec.get("err"):
        _err[src] = rec["err"]
    else:
        _err.pop(src, None)


def _load(force: bool = False) -> bool:
    """從資料庫讀回上次成功的結果，之後每 _RELOAD 秒再讀一次。讀不到資料庫時 60 秒內不再重試（已有內容就照用）。"""
    if not force and time.time() - _state["tried"] < (_RELOAD if _state["loaded"] else 60):
        return _state["loaded"]
    _state["tried"] = time.time()
    from state_store import store
    st, got = store.read_metas([_META + s for s in SOURCES])
    if st != "ok":
        return _state["loaded"]
    with _lock:
        for s in SOURCES:
            v = got.get(_META + s)
            if isinstance(v, dict) and isinstance(v.get("series"), dict) and (v.get("t") or 0) > (_mem.get(s) or {}).get("t", 0):
                _put(s, v)
        _state["loaded"] = True
    return True


def _crawl(src: str, status: str, as_of=None, ms=None, err=None) -> None:
    try:
        import crawler
        crawler.note(SOURCES[src]["item"], SOURCES[src]["sid"], status, as_of=as_of, ms=ms, err=err)
    except Exception:
        pass


def refresh(region: Optional[str] = None, max_age_h: float = 0, only: Optional[str] = None) -> Dict[str, str]:
    """抓一輪（region：us／tw／None 全部；only：只抓這一個來源）。max_age_h>0 時，上次成功未滿這個時數的來源略過（開機補抓用）。
    回 {來源: ok／skip／失敗原因}。同時只跑一輪。"""
    if not _run_lock.acquire(blocking=False):
        return {}
    try:
        if not _load(force=not _state["loaded"]):
            raise SourceError("資料庫無法讀取上次的資料，這一輪先不抓（避免用部分資料蓋掉歷史）")
        from state_store import store
        out: Dict[str, str] = {}
        for s, meta in SOURCES.items():
            if region and meta["region"] != region or only and s != only:
                continue
            old = _mem.get(s) or {}
            if max_age_h and not old.get("down") and time.time() - (old.get("at") or 0) < max_age_h * 3600:      # 正在用備援的，開機也再問一次主要來源
                out[s] = "skip"
                continue
            t0 = time.time()
            try:
                import macro_backup as mb
                keys, held, was = _keys(s), old.get("series") or {}, old.get("via") or {}
                can, down, code = bool(_backup(s)), None, "empty"
                try:
                    got = FETCH[s]()
                    if got is None:
                        out[s] = "skip"
                        continue
                    empty = [k for k in keys if not got.get(k)]
                    # 主要來源退回比它自己給過的還舊的內容也算這次沒抓到；手上最新一期若是備援給的，主要來源晚一點是正常的
                    own = {k: [p[0] for p in held.get(k) or [] if k not in was or p[0] < was[k]["since"]] for k in keys}
                    back = [k for k in keys if can and k not in empty and own[k] and got[k][-1][0] < own[k][-1]]
                    if empty or back:
                        down = "；".join(x for x in ("沒有解析到資料：" + "、".join(empty) if empty else "", "資料日比手上舊：" + "、".join(back) if back else "") if x)
                except Exception as e:
                    if not can:
                        raise
                    got, empty, back, down = {}, keys, [], f"{type(e).__name__}: {str(e)[:160]}"
                    code = "blocked" if "HTTP 403" in down or "HTTP 429" in down else "error"
                bad = empty + back
                fill, via, why = _fill(s, bad, old) if bad and can else ({}, {}, "")
                miss = [k for k in bad if k not in fill]
                err = down + (f"（{why}）" if why else "") if miss else None       # 部分序列沒拿到：有的照用，沒拿到的標沿用
                if len(miss) == len(keys):
                    raise SourceError(err)
                ser = {**held, **fill}
                for k in keys:
                    if k not in bad:
                        _rest, v = mb.settle(meta["item"], meta["name"], was.get(k), held.get(k), got[k])
                        ser[k] = _merge(held.get(k), got[k])
                        via.update({k: v} if v else {})
                    elif k in miss and k in was:
                        via[k] = was[k]
                ser = {k: v for k, v in ser.items() if v and k in keys}
                now = round(time.time())
                rec = {"at": now, "t": now, "err": err, "miss": miss, "series": ser, "via": via,
                       "down": {"t": (old.get("down") or {}).get("t") or now, "err": down} if down else None,
                       "got": {**(old.get("got") or {}), **{k: now for k in keys if k not in miss}}}
                if not store.set_meta(_META + s, rec):
                    logger.warning(f"macro_official {s} 寫入資料庫失敗，先留在記憶體")
                with _lock:
                    _put(s, rec)
                used = "、".join(dict.fromkeys(mb.label(via[k])["name"] for k in fill if k in via))
                out[s] = err or (f"備援（{used}）" if used else "備援確認沒有更新的一期" if fill else "ok")
                if down:
                    logger.warning(f"macro_official {s}：{down}" + (f"；改用{used}" if used else "；備援確認沒有更新的一期" if fill and not miss else ""))
                _crawl(s, code if down else "ok", err=down, as_of=max(v[-1][0] for v in ser.values()) if not fill else None, ms=(time.time() - t0) * 1000)
            except Exception as e:
                msg = f"{type(e).__name__}: {str(e)[:160]}"
                with _lock:
                    _err[s] = msg
                    if old:                            # 值與取得時間不動，只記下「最近一次沒抓到」
                        _put(s, {**old, "t": round(time.time()), "err": msg, "miss": []})
                if old:
                    store.set_meta(_META + s, _mem[s])
                out[s] = msg
                logger.warning(f"macro_official {s} 失敗：{msg}")
                _crawl(s, "blocked" if any(x in msg.split("（備援")[0] for x in ("HTTP 403", "HTTP 429")) else "error", err=msg)
        return out
    finally:
        _run_lock.release()


# ── 給網頁的內容 ───────────────────────────────────────────────────────
def _period_end(p: str) -> date:
    if len(p) == 7:
        y, m = int(p[:4]), int(p[5:])
        return date(y + m // 12, m % 12 + 1, 1) - timedelta(days=1)
    return date.fromisoformat(p)


def _keys(src: str) -> List[str]:
    return [k for k, v in SERIES.items() if v[3] == src]


def _got(src: str, key: str) -> float:
    """這個序列上次取得的時間（epoch 秒）；沒拿到過是 0。"""
    return ((_mem.get(src) or {}).get("got") or {}).get(key) or 0


def overdue(src: str, key: Optional[str] = None) -> bool:
    """來源照常回 200、但內容已經不再更新（例如檔案換了網址）：最新一期比該來源正常的落後還久。"""
    lag = SOURCES[src]["lag"]
    last = [_period_end(h[-1][0]) for h in (_have(src, k) for k in ([key] if key else _keys(src))) if h]
    return bool(lag and last and (_today() - min(last)).days > lag)


def stale(src: str, key: str) -> bool:
    at, miss = _got(src, key), (_mem.get(src) or {}).get("miss") or []
    failed = src in _err and (not miss or key in miss)      # 只缺部分序列時，拿到的那幾個不算沿用
    return bool(at) and (failed or time.time() - at > 36 * 3600 or overdue(src, key))


def cbc_pending() -> Optional[str]:
    """已開過、但結果還沒對過新聞稿的最近一次理監事會（會議隔天起）；沒有回 None。"""
    t = _today().isoformat()
    last = _have("cbc_rate", "cbc_rate")
    done = max([CBC_CONFIRMED] + ([last[-1][0]] if last else []))
    past = [d for d in CBC_MEETINGS if done < d < t]
    return past[-1] if past else None


def _steps(pts: List[list]) -> List[list]:
    out: List[list] = []
    for p in pts:
        if not out or p[1] != out[-1][1]:
            out.append(p)
    return out


def _weekly(pts: List[list], since: str) -> List[list]:
    wk: Dict[tuple, list] = {}
    for p in pts:
        if p[0] >= since:
            wk[date.fromisoformat(p[0]).isocalendar()[:2]] = p
    return list(wk.values())


def _at(pts: List[list], d: date, tol: int = 10) -> Optional[list]:
    """d 當天或之前最近一筆；差超過 tol 天就當沒有。"""
    lo, s = (d - timedelta(days=tol)).isoformat(), d.isoformat()
    c = [p for p in pts if lo <= p[0] <= s]
    return c[-1] if c else None


def _window(pts: List[list], since: str) -> List[list]:
    """不定期調整的利率：視窗內的調整點，加上視窗開始時正在適用的那一筆（日期改成視窗起點）。"""
    before = [p for p in pts if p[0] < since]
    return ([[since, before[-1][1]]] if before else []) + [p for p in pts if p[0] >= since]


def _via(key: str) -> Optional[Dict]:
    """這個序列最新的數字若是備援給的：{"src", "since", "gap"}。"""
    return ((_mem.get(SERIES[key][3]) or {}).get("via") or {}).get(key)


def source_of(key: str) -> Dict:
    """最新數字的實際出處：{"name", "title", "url"}。"""
    v = _via(key)
    if v:
        import macro_backup as mb
        return mb.label(v)
    m = SOURCES[SERIES[key][3]]
    return {"name": m["name"], "title": m["title"], "url": m["url"]}


def backup_credits(keys) -> List[Dict]:
    import macro_backup as mb
    return mb.credits(_via(k) for k in keys)


def _entry(key: str) -> Dict:
    name, unit, freq, src, dg, _r = SERIES[key]
    pts, m, via = _have(src, key), source_of(key), _via(key)
    e = {"name": name, "unit": unit, "freq": freq, "digits": dg, "period": None, "value": None, "prev": None, "prev_period": None,
         "spark": [], "hist_url": f"/api/macro/{key}", "source": m["name"], "source_title": m["title"], "source_url": m["url"],
         "fetched_at": _got(src, key) or None, "stale": stale(src, key)}
    if via:
        e["source_from"] = {"since": via["since"], "before": SOURCES[src]["name"]}
    if not pts:
        return e
    t = _today()
    if freq == "S":
        st = _steps(pts)
        e.update(period=pts[-1][0], since=st[-1][0], value=st[-1][1], prev=st[-2][1] if len(st) > 1 else None,
                 prev_period=st[-2][0] if len(st) > 1 else None, spark=_window(st, (t - timedelta(days=365 * 5)).isoformat()))
    else:
        pv = pts[-2] if len(pts) > 1 else None
        if freq == "M" and pv and pv[0] != (date.fromisoformat(pts[-1][0] + "-01") - timedelta(days=1)).isoformat()[:7]:
            pv = None                                 # 官方缺了前一個月：不拿更早的月份當「前月」
        e.update(period=pts[-1][0], value=pts[-1][1], prev=pv[1] if pv else None, prev_period=pv[0] if pv else None,
                 spark=pts[-60:] if freq == "M" else _weekly(pts, (t - timedelta(days=365)).isoformat()))
    if freq == "D":
        yr = [p for p in pts if p[0] > (date.fromisoformat(pts[-1][0]) - timedelta(days=365)).isoformat()]
        lo, hi = min(yr, key=lambda p: p[1]), max(yr, key=lambda p: p[1])
        e.update(d20=pts[-21] if len(pts) > 20 else None, y1={"lo": lo, "hi": hi} if len(yr) > 200 else None)
        if via and via.get("gap"):                    # 備援只有最近幾天、中間可能缺日：數筆數的比較先不寫
            e.update(d20=None, y1=None)
    if key == "tw_signal":
        e["light"] = pts[-1][2]
    if key == "fed_target":
        low = _have(src, "fed_lower")
        e["low"] = low[-1][1] if low and low[-1][0] == pts[-1][0] else None
    if key == "cbc_rate":
        e["pending"] = cbc_pending()
        if e["pending"]:                              # 不把上一次的利率當成現在的
            e.update(last_known=e["value"], value=None)
    return e


def _curve() -> Optional[Dict]:
    ten = _have("ust", "ust_10y")
    if not ten:
        return None
    last = date.fromisoformat(ten[-1][0])
    maps = {k: dict((p[0], p[1]) for p in _have("ust", k)) for k, _n in CURVE}

    def line(p):
        return {"date": p[0], "v": [maps[k].get(p[0]) for k, _n in CURVE]} if p else None
    y1 = last.replace(year=last.year - 1, day=min(last.day, 28) if last.month == 2 else last.day)
    m1 = _at(ten, last - timedelta(days=30))
    sp = [[p[0], round(p[1] - maps["ust_3m"][p[0]], 2)] for p in ten if p[0] in maps["ust_3m"]]
    return {"stale": any(stale("ust", k) for k, _n in CURVE), "tenors": [n for _k, n in CURVE], "now": line(ten[-1]), "m1": line(m1), "y1": line(_at(ten, y1)),
            "spread": sp[-1] if sp and sp[-1][0] == ten[-1][0] else None,
            # 圖用每週一點；最低值從每日資料挑，不從每週那一點挑（12/28）
            "spread_y1": _weekly(sp, y1.isoformat()), "spread_min": min((p for p in sp if p[0] >= y1.isoformat()), key=lambda p: p[1], default=None)}


def attribution() -> List[Dict]:
    """授權條款要求的出處（政府資料開放授權條款要求顯名；紐約聯準銀行、BLS 要求附聲明）。"""
    y = _today().year
    tw = [f"{SOURCES[s]['name']} {y} 年「{SOURCES[s]['title']}」" for s in ("cbc_fx", "cbc_rate", "tw_cpi", "tw_unemp", "tw_signal")]
    day = min(_got("bls", k) for k in _keys("bls"))
    day = datetime.fromtimestamp(day, _TPE).strftime("%Y-%m-%d") if day else "—"
    return [
        {"t": "、".join(tw) + f"。此開放資料依{_OGDL}進行公眾釋出，使用者於遵守本條款各項規定之前提下，得利用之。台灣 CPI 年增率由本站依官方指數計算。",
         "u": "https://data.gov.tw/license", "l": _OGDL},
        {"t": "央行利率 2024 年 3 月以後的調整，依中央銀行理監事聯席會議新聞稿。", "u": CBC_DECISIONS[-1][2], "l": "央行新聞稿"},
        {"t": "美債殖利率：U.S. Department of the Treasury, Daily Treasury Par Yield Curve Rates。", "u": SOURCES["ust"]["url"], "l": "美國財政部"},
        # 最後一句是 BLS 對外要求附上的聲明原文；12/27 對照聖路易聯準銀行 FRED 的 BLS 序列頁註記，逐字相同
        {"t": f"美國失業率、CPI：Source: U.S. Bureau of Labor Statistics（取得日期 {day}）。年增率由本站依官方指數計算。"
              "BLS.gov cannot vouch for the data or analyses derived from these data after the data have been retrieved from BLS.gov.",
         "u": SOURCES["bls"]["url"], "l": "BLS"},
        {"t": f"聯準會利率：© {y} Federal Reserve Bank of New York. Content from the New York Fed subject to the Terms of Use at "
              "newyorkfed.org. The New York Fed is not responsible for publication of the data by this site, does not sanction or "
              "endorse any particular republication, and has no liability for your use. This site is not affiliated with the New York Fed.",
         "u": "https://www.newyorkfed.org/privacy/termsofuse", "l": "紐約聯邦準備銀行使用條款"},
        *backup_credits(SERIES),
    ]


def _more_attribution(more: Dict) -> List[Dict]:
    y, seen = _today().year, []
    for k, e in more.items():
        if e["value"] is not None and not k.startswith("us_") and e["source"] not in seen:
            seen.append(e["source"])
    out = [{"t": f"台灣進出口、外銷訂單、工業生產、經濟成長率、M1B、外匯存底、核心 CPI：{'、'.join(seen)}（{y} 年取得）。進出口、外銷訂單、工業生產與 M1B 的年增率由本站依官方數值計算。",
            "u": "https://data.gov.tw/license", "l": _OGDL}] if seen else []
    if (more.get("us_pce") or {}).get("value") is not None:
        out.append({"t": "美國 PCE：U.S. Bureau of Economic Analysis。年增率由本站依官方指數計算。", "u": more["us_pce"]["source_url"], "l": "BEA"})
    return out


CARD_KEYS = ("fed_target", "ust_10y", "us_cpi_yoy", "us_unemp", "cbc_rate", "tw_cpi_yoy", "tw_unemp", "tw_signal", "usdtwd")


# 12/28 財經日曆已經在存的官方統計（calendar_macro），總經頁直接拿來用，不另外抓。鍵 → 小卡名稱
MORE = {"us_pce": "美國 PCE 年增", "tw_gdp": "台灣經濟成長率", "tw_export": "出口年增", "tw_import": "進口年增", "tw_orders": "外銷訂單年增",
        "tw_ip": "工業生產年增", "tw_m1b": "M1B 年增", "tw_fxr": "外匯存底",
        "us_core_cpi": "美國核心 CPI 年增", "tw_core_cpi": "台灣核心 CPI 年增"}              # 1/1 台美對照用
_PREV_P = {"M": lambda p: _prev_m(p), "Q": lambda p: f"{int(p[:4]) - 1}Q4" if p[5] == "1" else f"{p[:5]}{int(p[5]) - 1}"}


def _prev_m(p: str) -> str:
    k = int(p[:4]) * 12 + int(p[5:7]) - 2
    return f"{k // 12}-{k % 12 + 1:02d}"


def _more_entry(key: str, full: bool = False) -> Dict:
    """和 _entry 同樣的欄位。官方缺了前一期就不寫前期；不補值。"""
    import calendar_macro as cm
    import calendar_store as cs
    from calendar_sources import IND
    _t, unit, dg, freq = IND[key][:4]
    src, pts = cm._FROM[key], cm.points(key)
    m, r = cs._source_of(src), cs.rec(src)
    e = {"name": MORE[key], "unit": unit, "freq": freq, "digits": dg, "period": None, "value": None, "prev": None, "prev_period": None, "spark": [],
         "source": m.get("name"), "source_title": m.get("name"), "source_url": m.get("url"), "fetched_at": r.get("at"), "stale": cs.stale(src)}
    bk = cm.backup_of(key)
    if bk:                                            # 最新數字是備援給的：寫實際出處
        e.update(source=bk["name"], source_title=bk["title"], source_url=bk["url"], source_from={"since": bk["since"], "before": m.get("name")})
    if pts:
        pv = pts[-2] if len(pts) > 1 and pts[-2][0] == _PREV_P[freq](pts[-1][0]) else None
        e.update(period=pts[-1][0], value=pts[-1][1], prev=pv[1] if pv else None, prev_period=pv[0] if pv else None, spark=[p[:2] for p in pts[-60 if key.endswith("core_cpi") else -36:]])
    if full:
        e.pop("spark")
        e.update(points=[p[:2] for p in pts], key=key)
    return e


def _next() -> Dict[str, Dict]:
    """官方公布時間表上的下一次：{鍵: {"d", "t", "by"}}；by＝官方只寫「某日以前」。沒有列在表上的不推算。"""
    import calendar_macro as cm
    now, out = datetime.now(_TPE).strftime("%Y-%m-%dT%H:%M"), {}
    names = {**{k: k for k in MORE}, "tw_cpi": "tw_cpi_yoy", "tw_unemp": "tw_unemp", "tw_signal": "tw_signal"}
    for r in sorted(cm._sched(set(names)), key=lambda r: (r["d"], r.get("t") or "23:59")):
        if f"{r['d']}T{r.get('t') or '23:59'}" > now:
            out.setdefault(names[r["k"]], {"d": r["d"], "t": r.get("t"), "by": bool(r.get("by"))})
    return out


def _more() -> tuple:
    """(序列, 下次公布)。財經日曆的資料讀不到時只少這一段，不影響原本的八項。"""
    try:
        import calendar_store as cs
        if not cs.load() and not cs._mem:
            return {}, {}
        return {k: e for k in MORE for e in [_more_entry(k)] if e["value"] is not None}, _next()          # 還沒抓到的不放，前端會寫「尚未取得」
    except Exception as e:
        logger.warning(f"macro_official 財經日曆的統計無法讀取：{type(e).__name__}")
        return {}, {}


def payload() -> Optional[Dict]:
    """總覽：只讀記憶體（重啟後第一次由資料庫讀回），不連外。資料庫讀不到、記憶體也沒有時回 None。"""
    if not _load() and not _mem:
        return None
    more, nxt = _more()
    with _lock:
        ats = [v.get("at") or 0 for v in _mem.values()]
        o = {"at": max(ats) if ats else None, "series": {**{k: _entry(k) for k in CARD_KEYS}, **more}, "curve": _curve(),
             "attribution": attribution() + (_more_attribution(more) if more else [])}
    for k, n in nxt.items():
        if k in o["series"]:
            o["series"][k]["next"] = n
    return o


def history(key: str) -> Optional[Dict]:
    """單一指標的完整歷史。不定期調整的利率只回調整點與最新一天。未知的鍵回 {}；資料庫讀不到回 None。"""
    if key in MORE:
        import calendar_store as cs
        return _more_entry(key, True) if cs.load() or cs._mem else None
    if key not in SERIES:
        return {}
    if not _load() and not _mem:
        return None
    with _lock:
        e = _entry(key)
        pts = _have(SERIES[key][3], key)
    e.pop("spark")
    e["points"] = _steps(pts) if SERIES[key][2] == "S" else pts
    e["key"] = key
    return e


def problems() -> List[str]:
    """給站主告警用：超過 36 小時沒成功、從來沒成功、內容停止更新、央行會議結果待確認。"""
    out = []
    for s, m in SOURCES.items():
        at = min(_got(s, k) for k in _keys(s))        # 以最久沒拿到的序列為準：只有一部分成功時也會告警
        why = f"（{_err[s]}）" if s in _err else ""
        if not at:
            if s in _err:
                out.append(f"{m['name']}「{m['title']}」還沒有成功抓過{why}")
        elif time.time() - at > 36 * 3600:
            out.append(f"{m['name']}「{m['title']}」超過 36 小時沒有抓成功{why}")
        elif overdue(s):
            out.append(f"{m['name']}「{m['title']}」最新一期太舊，檔案網址可能換了")
        elif ((_mem.get(s) or {}).get("down") or {}).get("t", time.time()) < time.time() - 36 * 3600:
            out.append(f"{m['name']}「{m['title']}」超過 36 小時抓不到，目前用備援（{_mem[s]['down']['err']}）")
    p = cbc_pending()
    if p:
        out.append(f"中央銀行 {p} 理監事會的結果還沒登錄，利率暫時顯示「—」；請對過新聞稿後更新 macro_official.CBC_DECISIONS／CBC_CONFIRMED")
    return out


def _reset_for_test() -> None:
    with _lock:
        _mem.clear()
        _err.clear()
        _state.update(loaded=False, tried=0.0)
