"""總經數字的第二官方來源（2026-12-30）：主要來源這次抓不到時才問，平常不連線。只供顯示。

  h15        聯準會 H.15 → 美債殖利率（最近 5 個營業日，比財政部晚一個營業日）
  ofr、omo   財政部金融研究辦公室 → 有效聯邦資金利率；聯準會公開市場操作頁 → 目標區間
  taifex_fx  期交所每日外幣參考匯率 → 美元兌新台幣
  dgbas_cpi、nst_unemp、stat_signal、stat_fxr   主計總處的另一個檔案或網頁 → CPI、失業率、景氣燈號、外匯存底
  mof_trade、moea_orders   財政部、經濟部 → 進出口、外銷訂單
  bea_web、ecb_web   經濟分析局、歐洲央行網站 → PCE 與 GDP、存款利率

規則：
- 12/30 逐期核對過，口徑、單位與小數位都和主要來源相同；原樣使用，不估計、不內插。
- 只接在手上資料的後面，不改已經有的期別；比手上舊，或最新一期對不上，就不用（take）。
- 被拒絕、被限流、回驗證頁：那台主機停 6 小時。其他失敗停 30 分鐘。成功的內容 30 分鐘內不重問。
- 主要來源恢復後，逐期核對這段期間用過的數字，不一致記在站主看得到的「跨來源對帳」（settle）。
"""
import csv
import html
import io
import json
import logging
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Callable, Dict, List, Optional, Tuple
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)
_TPE = timezone(timedelta(hours=8))
HEADERS = {"User-Agent": "TaiwanSignal/1.0"}
KEEP_OK, RETRY_FAIL, RETRY_REFUSED = 1800, 1800, 6 * 3600
_STAT = "https://www.stat.gov.tw/Point.aspx?sid=t.{t}&n={n}&sms=11480"
URL = {
    "h15": "https://www.federalreserve.gov/releases/h15/",
    "omo": "https://www.federalreserve.gov/monetarypolicy/openmarket.htm",
    "ofr": "https://data.financialresearch.gov/v1/series/timeseries?mnemonic=FNYR-EFFR-A&start_date={a}",
    "taifex_fx": "https://openapi.taifex.com.tw/v1/DailyForeignExchangeRates",
    "stat_signal": _STAT.format(t=11, n=3590), "stat_fxr": _STAT.format(t=10, n=3589),
    "mof_trade": ("https://web02.mof.gov.tw/njswww/webMain.aspx?sys=220&ym={a}01&ymt={b}12&kind=21&type=4&funid=i8101&cycle=41"
                  "&outmode=12&compmode=00&outkind=1&fld0=1&codlst0=11001001&utf=1"),
    "moea_orders": "https://service.moea.gov.tw/EE520/opendata/b.csv",
    "us_pce": "https://www.bea.gov/data/personal-consumption-expenditures-price-index",
    "us_core_pce": "https://www.bea.gov/data/personal-consumption-expenditures-price-index-excluding-food-and-energy",
    "us_gdp": "https://www.bea.gov/data/gdp/gross-domestic-product",
    "ecb_web": "https://www.ecb.europa.eu/stats/policy_and_exchange_rates/key_ecb_interest_rates/html/index.en.html",
}
# 登錄表 id → 畫面寫的出處（名稱, 資料名稱, 連結, 登錄表項目）
SRC: Dict[str, Tuple[str, str, str, str]] = {
    "fed_h15": ("美國聯準會 H.15", "Selected Interest Rates (Daily) - H.15", URL["h15"], "macro_ust"),
    "ofr": ("美國財政部金融研究辦公室（OFR）", "Short-term Funding Monitor：Effective Federal Funds Rate", "https://www.financialresearch.gov/short-term-funding-monitor/", "macro_fed"),
    "fed_omo": ("美國聯準會", "Open Market Operations", URL["omo"], "macro_fed"),
    "taifex_fx": ("臺灣期貨交易所", "每日外幣參考匯率", "https://www.taifex.com.tw/cht/3/dailyFXRate", "macro_usdtwd"),
    "dgbas_cpi": ("行政院主計總處", "消費者物價基本分類指數", "https://data.gov.tw/dataset/6019", "macro_tw_cpi"),
    "nst_unemp": ("主計總處總體統計資料庫", "失業率", "https://nstatdb.dgbas.gov.tw/", "macro_tw_unemp"),
    "stat_signal": ("行政院主計總處", "重要經社指標：景氣對策信號", URL["stat_signal"], "macro_tw_signal"),
    "stat_fxr": ("行政院主計總處", "重要經社指標：外匯存底", URL["stat_fxr"], "cal_tw_fxr"),
    "mof_trade": ("財政部", "進出口貿易值", "https://data.gov.tw/dataset/8378", "cal_tw_stat"),
    "moea_orders": ("經濟部", "外銷訂單統計", "https://data.gov.tw/dataset/6845", "cal_tw_stat"),
    "bea_web": ("美國經濟分析局網站", "bea.gov", "https://www.bea.gov/data", "cal_us_bea"),
    "ecb_web": ("歐洲央行網站", "Key ECB interest rates", URL["ecb_web"], "cal_ecb"),
}
_MARKS = ("captcha", "Attention Required", "Access Denied", "Just a moment", "Request Rejected", "因為安全性考量")
_MON = {m: i + 1 for i, m in enumerate("Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split())}

_guard = threading.Lock()
_locks: Dict[str, threading.Lock] = {}
_mem: Dict[str, Tuple[float, object, str]] = {}      # 網址 → (到期, 內容或 None, 失敗原因)
_stop: Dict[str, float] = {}                         # 主機 → 停到什麼時候


class Refused(Exception):
    """被拒絕、被限流或回驗證頁：停手。"""


class Unusable(Exception):
    """備援這次不能用：抓不到、格式不符，或沒有比手上更新。"""


# ── 抓取 ────────────────────────────────────────────────────────────────
def _get(url: str, total: float = 20.0) -> bytes:
    import source_health
    from engine import client
    try:
        r = client.get(url, headers=HEADERS, timeout=(6, 12), total=total, max_bytes=3_000_000)
    except client.Stopped as e:
        raise (Refused if e.kind in ("refused", "limited") else Unusable)(str(e)[:80]) from None
    if r.status_code in (307, 401, 403, 429):
        raise Refused(f"HTTP {r.status_code}")
    if r.status_code != 200:
        raise Unusable(f"HTTP {r.status_code}")
    if source_health.block_page(r):
        raise Refused("回的是驗證頁")
    return r.content


def _note(sid: str, status: str, **k) -> None:
    try:
        import crawler
        crawler.note(SRC[sid][3], sid, status, **k)
    except Exception:
        pass


def _verify_page(b: bytes) -> bool:
    """解析不出來時才看：是不是驗證頁（正常網頁也可能提到這些字，所以不先檢查）。"""
    t = b[:20000].decode("utf-8", "replace")
    return "<html" in t.lower() and any(m in t for m in _MARKS)


def ask(sid: str, url: str, parse: Optional[Callable] = None, fetch: Optional[Callable] = None):
    """問一個備援網址，回解析後的內容；不能用就丟 Unusable。同一網址同時只問一次，後到的用前一個的結果。"""
    host = urlsplit(url).hostname or ""
    with _guard:
        lk = _locks.setdefault(host, threading.Lock())
    with lk:
        hit = _mem.get(url)
        if hit and time.time() < hit[0]:
            if hit[1] is None:
                raise Unusable(hit[2])
            return hit[1]
        if time.time() < _stop.get(host, 0):
            raise Unusable("先前被拒絕，停 6 小時內不再問")
        t0, raw = time.monotonic(), b""
        try:
            if fetch:
                v = fetch()
            else:
                raw = _get(url)
                v = parse(raw)
            if not v:
                raise Unusable("沒有數值")
        except Exception as e:
            why, no = f"{type(e).__name__}: {str(e)[:80]}", isinstance(e, Refused) or bool(re.search(r"HTTP (401|403|429)", str(e))) or _verify_page(raw)
            if no:
                _stop[host] = time.time() + RETRY_REFUSED
            _mem[url] = (time.time() + (RETRY_REFUSED if no else RETRY_FAIL), None, why)
            logger.warning(f"總經備援 {sid} {'拒絕，停 6 小時' if no else '失敗'}：{why}")
            _note(sid, "blocked" if no else "error", err=why)
            raise Unusable(why) from None
        for u in [u for u, x in list(_mem.items()) if x[0] < time.time()]:      # 網址帶日期，每天都不同：過期的要清掉
            _mem.pop(u, None)
        _mem[url] = (time.time() + KEEP_OK, v, "")
        _note(sid, "ok", ms=(time.monotonic() - t0) * 1000, as_of=_last(v))
        return v


def _last(v) -> Optional[str]:
    try:
        if isinstance(v, list):
            return v[-1][0]
        while isinstance(v, dict) and isinstance(next(iter(v.values())), dict):
            v = next(iter(v.values()))
        return max(v)
    except Exception:
        return None


# ── 解析：一律回 {期別: 值} 或 {鍵: {期別: 值}}，不合格式就丟例外 ─────────
def _text(s: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", re.sub(r"<sup.*?</sup>", "", s, flags=re.S)))).strip()


def _num(v) -> Optional[float]:
    from calendar_macro import _num as f
    return f(v)


def parse_h15(raw: bytes) -> Dict[str, Dict[str, float]]:
    """只收「Treasury constant maturities／Nominal」；標 * 的是假日，n.a. 與空白是沒有值。"""
    t = raw.decode("utf-8", "replace")
    m = re.search(r'<table id="h15table".*?</table>', t, re.S)
    if not m:
        raise Unusable("找不到 H.15 的表")
    days = []
    for y, mon, d, hol in re.findall(r'<th id="col\d+"[^>]*>\s*(\d{4})<br\s*/?>([A-Z][a-z]{2})<br\s*/?>(\d{1,2})(\*?)\s*</th>', m[0]):
        days.append(None if hol else f"{y}-{_MON[mon]:02d}-{int(d):02d}")
    want = {"3-month": "ust_3m", "2-year": "ust_2y", "5-year": "ust_5y", "10-year": "ust_10y", "30-year": "ust_30y"}
    out: Dict[str, Dict[str, float]] = {}
    treasury = nominal = False
    for tr in re.findall(r"<tr>.*?</tr>", m[0], re.S):
        name = _text((re.search(r"<th[^>]*class=\"stub[^>]*>(.*?)</th>", tr, re.S) or ["", ""])[1])
        if name.startswith("Treasury constant maturities"):
            treasury = True
        elif treasury and name.startswith("Nominal"):
            nominal = True
        elif name.startswith("Inflation indexed"):
            break
        elif nominal and name in want:
            c = [_num(_text(x)) for x in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)]
            if len(c) != len(days):
                raise Unusable("H.15 欄數對不上")
            out[want[name]] = {d: v for d, v in zip(days, c) if d and v is not None}
    if set(out) != set(want.values()) or not all(out.values()):
        raise Unusable("H.15 缺天期")
    return out


def parse_ofr(raw: bytes) -> Dict[str, float]:
    return {d: float(v) for d, v in json.loads(raw) if re.fullmatch(r"\d{4}-\d\d-\d\d", d) and v is not None}


def parse_omo(raw: bytes) -> Dict[str, Tuple[float, float]]:
    """{生效日: (下緣, 上緣)}。只收區間格式的年度（2008/12 起）。2009 年以後的列有一列讀不懂就整頁不用，免得漏掉最近一次調整。"""
    t, out = raw.decode("utf-8", "replace"), {}
    for y, tb in re.findall(r"<h4>\s*(20\d\d)\s*</h4>(?:(?!<h4>).)*?(<table.*?</table>)", t, re.S):
        if "Level (%)" not in tb:
            if int(y) >= 2009:
                raise Unusable(f"公開市場操作頁 {y} 年的表格式不符")
            continue
        for tr in re.findall(r"<tr>.*?</tr>", tb, re.S):
            c = [_text(x) for x in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)]
            d = re.match(r"([A-Z][a-z]{2})[a-z]* (\d{1,2})\b", c[0]) if len(c) >= 4 else None
            lv = re.fullmatch(r"(\d+(?:\.\d+)?)\s*[-–]\s*(\d+(?:\.\d+)?)", c[3]) if d else None
            if d and lv and d[1] in _MON and float(lv[1]) < float(lv[2]):
                out[f"{y}-{_MON[d[1]]:02d}-{int(d[2]):02d}"] = (float(lv[1]), float(lv[2]))
            elif int(y) >= 2009 and c and any(c):
                raise Unusable(f"公開市場操作頁 {y} 年有一列讀不懂")
    if len(out) < 10:
        raise Unusable("公開市場操作頁格式不符")
    return out


def parse_taifex(raw: bytes) -> Dict[str, float]:
    out = {}
    for r in json.loads(raw.decode("utf-8-sig")):
        d, v = str(r.get("Date") or ""), _num(r.get("USD/NTD"))
        if re.fullmatch(r"\d{8}", d) and v is not None:
            out[f"{d[:4]}-{d[4:6]}-{d[6:]}"] = v
    return out


def parse_point(raw: bytes, title: str) -> Dict[str, float]:
    """主計總處「重要經社指標」頁：只有最新一期。"""
    m = re.search(r'id="ContentPlaceHolder1_hidData"[^>]*value="([^"]*)"', raw.decode("utf-8", "replace"))
    for x in json.loads(html.unescape(m[1])) if m else []:
        p, v = re.fullmatch(r"(\d{3})年(\d{1,2})月", str(x.get("Remark") or "").strip()), _num(x.get("Value"))
        if str(x.get("Title") or "").strip() == title and p and v is not None:
            return {f"{int(p[1]) + 1911}-{int(p[2]):02d}": v}
    raise Unusable(f"頁面上沒有「{title}」")


def parse_orders(raw: bytes) -> Dict[str, float]:
    out = {}
    for r in csv.reader(io.StringIO(raw.decode("utf-8-sig"))):
        p = re.fullmatch(r"(\d{3})(0[1-9]|1[0-2])", r[1].strip()) if len(r) >= 4 and r[0] == "外銷訂單金額" and r[3] == "百萬美元" else None
        v = _num(r[2]) if p else None
        if v is not None:
            out[f"{int(p[1]) + 1911}-{p[2]}"] = v
    return out


def parse_pce(raw: bytes, core: bool) -> Dict[str, float]:
    t = raw.decode("utf-8", "replace")
    h = next((x for x in map(_text, re.findall(r"<h2[^>]*>(.*?)</h2>", t, re.S)) if "Consumption Expenditures Price Index" in x), "")
    m = re.search(r"Change From Month One Year Ago(.*?)</table>", t, re.S)
    if not h or ("Excluding Food and Energy" in h) != core or not m:
        raise Unusable("PCE 頁格式不符")
    out = {}
    for mon, y, v in re.findall(r"<td>\s*([A-Z][a-z]{2})[a-z]* (\d{4})\s*</td>\s*<td>\s*([+-]?\d+(?:\.\d+)?)%\s*</td>", m[1]):
        out[f"{y}-{_MON[mon]:02d}"] = float(v)
    if len(out) < 2:
        raise Unusable("PCE 頁沒有逐月數字")
    return out


def parse_gdp(raw: bytes) -> Dict[str, float]:
    """頁首兩季的年化季增率，和內文第一句的數字要一致才用。"""
    t = _text(raw.decode("utf-8", "replace"))
    r = re.findall(r"\bQ([1-4]) (\d{4})(?: \((?:Adv|1st|2nd|3rd|[A-Za-z .]+)\))? ([+-]?\d+(?:\.\d+)?)%", t)
    s = re.search(r"Real gross domestic product \(GDP\) (increased|decreased) at an annual rate of (\d+(?:\.\d+)?) percent", t)
    if len(r) < 2 or not s or float(r[0][2]) != float(s[2]) * (1 if s[1] == "increased" else -1):
        raise Unusable("GDP 頁格式不符")
    return {f"{y}Q{q}": float(v) for q, y, v in r[:2]}


def parse_ecb(raw: bytes) -> Dict[str, float]:
    """{生效日: 存款機制利率}。"""
    t = raw.decode("utf-8", "replace")
    m = re.search(r"Date \(with effect from\)</th>\s*<th>Deposit facility</th>.*?</table>", t, re.S)
    out = {}
    for tr in re.findall(r"<tr>.*?</tr>", m[0], re.S) if m else []:
        c = [_text(x) for x in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)]
        d = re.match(r"(\d{1,2}) ([A-Z][a-z]{2})", c[1]) if len(c) >= 6 and re.fullmatch(r"\d{4}", c[0]) else None
        v = _num(c[2].replace("−", "-")) if d else None
        if d and d[2] in _MON and v is not None:
            out[f"{c[0]}-{_MON[d[2]]:02d}-{int(d[1]):02d}"] = v
        elif not out and c and any(c):                       # 最新的一列在最上面：它讀不懂就整頁不用
            raise Unusable("歐洲央行利率表最新一列讀不懂")
    if len(out) < 10:
        raise Unusable("歐洲央行利率表格式不符")
    return out


# ── 各項備援：回 {鍵: (登錄表 id, 點)} ──────────────────────────────────
def _pts(d: Dict) -> List[list]:
    return [[p, d[p]] for p in sorted(d)]


def _today() -> str:
    return datetime.now(_TPE).strftime("%Y-%m-%d")


def _err_or(out: Dict, bad: List[str]) -> Dict:
    if not out:
        raise Unusable("；".join(bad)[:160])
    return out


def ust(keys, held) -> Dict:
    d = ask("fed_h15", URL["h15"], parse_h15)
    return {k: ("fed_h15", _pts(d[k])) for k in keys}


def fed(keys, held) -> Dict:
    """目標區間只有調整日；配上有效利率的日期，才和紐約聯準銀行「每天一筆」的格式相同。"""
    last = min((held[k][-1][0] for k in keys if held.get(k)), default=None)
    a = datetime.fromisoformat(last or _today()) - timedelta(days=10 if last else 365 * 5 + 40)
    out, bad, eff = {}, [], {}
    try:
        eff = ask("ofr", URL["ofr"].format(a=a.strftime("%Y-%m-%d")), parse_ofr)
        if "effr" in keys:
            out["effr"] = ("ofr", _pts(eff))
    except Unusable as e:
        bad.append(f"OFR {e}")
    if {"fed_target", "fed_lower"} & set(keys):
        try:
            lv = ask("fed_omo", URL["omo"], parse_omo)
            t = _today()
            days = sorted(eff) or [d for d in sorted(lv) if a.strftime("%Y-%m-%d") <= d <= t]
            for i, k in enumerate(("fed_lower", "fed_target")):
                p = {d: lv[max(x for x in lv if x <= d)][i] for d in days if any(x <= d for x in lv)}
                if k in keys and p:
                    out[k] = ("fed_omo", _pts(p))
        except Unusable as e:
            bad.append(f"聯準會 {e}")
    return _err_or(out, bad)


def usdtwd(keys, held) -> Dict:
    return {"usdtwd": ("taifex_fx", _pts(ask("taifex_fx", URL["taifex_fx"], parse_taifex)))}


def tw_unemp(keys, held) -> Dict:
    import calendar_macro as cm
    y = int(_today()[:4]) - 1911
    u = cm._NST.format(f="A040107010", c=41, fld="0000000000010", cod="", a="9001", b=f"{y}12")
    return {"tw_unemp": ("nst_unemp", _pts(ask("nst_unemp", u, lambda b: cm.parse_nst(b, [("x", "失業率", "", 2)])["x"])))}


def light(score: float) -> str:
    """國發會的分數與燈號對照；12/30 用官方檔 515 個月核對，全部相符。"""
    return next(n for hi, n in ((16, "藍"), (22, "黃藍"), (31, "綠"), (37, "黃紅"), (45, "紅")) if score <= hi)


def tw_signal(keys, held) -> Dict:
    d = ask("stat_signal", URL["stat_signal"], lambda b: parse_point(b, "景氣對策信號(分)"))
    return {"tw_signal": ("stat_signal", [[p, int(v), light(v)] for p, v in d.items() if 9 <= v <= 45])}


def tw_fxr() -> List[list]:
    d = ask("stat_fxr", URL["stat_fxr"], lambda b: parse_point(b, "外匯存底(期底)(十億美元)"))
    return [[p, round(v * 10, 1)] for p, v in d.items()]


def trade() -> Dict[str, Dict[str, float]]:
    """進出口總值（百萬美元）；取 5 年才算得出年增率。"""
    import calendar_macro as cm
    y = int(_today()[:4]) - 1911
    cols = [("tw_export", "按美元計算/ 出口總值", "", 1), ("tw_import", "按美元計算/ 進口總值", "", 1)]
    return ask("mof_trade", URL["mof_trade"].format(a=y - 4, b=y), lambda b: cm.parse_nst(b, cols))


def orders() -> Dict[str, Dict[str, float]]:
    d = ask("moea_orders", URL["moea_orders"], parse_orders)
    lo = f"{int(_today()[:4]) - 4}-01"
    return {"tw_orders": {p: v for p, v in d.items() if p >= lo}}


def bea(key: str) -> List[list]:
    return _pts(ask("bea_web", URL[key], parse_gdp if key == "us_gdp" else lambda b: parse_pce(b, key == "us_core_pce")))


def ecb() -> List[list]:
    return _pts(ask("ecb_web", URL["ecb_web"], parse_ecb))


# ── 接到手上的資料後面 ──────────────────────────────────────────────────
def _values(held, pts) -> Tuple[Dict, List[tuple]]:
    h = {p[0]: p[1] for p in held or []}
    return h, [(p[0], h[p[0]], p[1]) for p in pts if p[0] in h and h[p[0]] != p[1]]


def take(sid: str, held: Optional[List[list]], pts: List[list], was: Optional[Dict] = None) -> Tuple[List[list], Optional[Dict]]:
    """→ (接好的序列, {"src", "since", "gap"})。備援沒有更新的一期時只算「確認過手上就是最新」，出處不改（回原本的紀錄）。since＝從哪一期起是備援的值；gap＝中間可能缺期。
    備援比手上舊、或最新一期和手上的值不同，都不用；其他期別不同只記錄，手上的值不動。"""
    if not pts:
        raise Unusable("備援沒有數值")
    if held and pts[-1][0] < held[-1][0]:
        raise Unusable(f"備援只到 {pts[-1][0]}，手上已有 {held[-1][0]}")
    _h, diff = _values(held, pts)
    if diff:
        report(SRC[sid][3], SRC[sid][0], "手上的值", [(p, b, a) for p, a, b in diff])
        if held and diff[-1][0] == held[-1][0]:
            raise Unusable(f"{diff[-1][0]} 和手上的值不同，先不採用")
    new = [p for p in pts if not held or p[0] > held[-1][0]]
    if not new:
        return held or [], was or None
    same = (was or {}).get("src") == sid
    return (held or []) + new, {"src": sid, "since": was["since"] if same else new[0][0],
                                "gap": bool(held and pts[0][0] > held[-1][0]) or bool((was or {}).get("gap"))}


def settle(item: str, main: str, was: Optional[Dict], held: Optional[List[list]], pts: List[list]) -> Tuple[List[list], Optional[Dict]]:
    """主要來源恢復：核對備援期間的值，回 (備援比主要來源新的那幾期, 還要不要標備援)。值一律以主要來源為準。"""
    if not was or not pts:
        return [], None
    diff = [x for x in _values(held, pts)[1] if x[0] >= was["since"]]
    if diff:
        report(item, SRC[was["src"]][0], main, diff)
    rest = [p for p in held or [] if p[0] > pts[-1][0] and p[0] >= was["since"]]
    return rest, {**was, "since": rest[0][0]} if rest else None


def report(item: str, a: str, b: str, diff: List[tuple]) -> None:
    """只記錄、不改值；較早期別可能是官方事後修正。"""
    msg = f"{a} 對 {b}：" + "；".join(f"{p} {x} 對 {y}" for p, x, y in diff[-3:]) + (f"（共 {len(diff)} 期）" if len(diff) > 3 else "")
    logger.warning(f"總經跨來源對帳不一致 {item} {msg}")
    try:
        from crawler import ledger
        ledger.note_failure_only(item, "_reconcile", "invalid", msg)
    except Exception:
        pass


def label(v: Dict) -> Dict:
    """畫面寫的出處。"""
    n, title, url, _i = SRC[v["src"]]
    return {"name": n, "title": title, "url": url}


def credits(vias) -> List[Dict]:
    """使用中的備援要附的出處。"""
    out, y = [], _today()[:4]
    for sid in dict.fromkeys(v["src"] for v in vias if v):
        n, title, url, _i = SRC[sid]
        tw = sid.startswith(("taifex", "dgbas", "nst_", "stat_", "mof_", "moea_"))
        out.append({"t": f"最近期的數字取自{n} {y} 年「{title}」" + ("，依政府資料開放授權條款第 1 版利用。" if tw else "。"), "u": url, "l": n})
    return out


def _reset_for_tests() -> None:
    _mem.clear()
    _stop.clear()
