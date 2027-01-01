"""財經日曆的總經與央行來源（2026-12-27）：抓取、解析、把「公布日程」和「數值」接起來。只供顯示。

日程與數值分開抓、分開存：日程一天看一兩次；數值平常一天一次，公布時刻過後到拿到數字前每 10 分鐘看一次（awaiting）。
- 台灣日程：主計總處「預告統計資料發布時間表」（各機關共用的法定預告，含日期、時刻、資料期）
- 台灣數值：主計總處總體統計資料庫（一個指標約 1～2 KB）、央行外匯存底、國發會 PMI；CPI、失業率、燈號用 macro_official 已存的
- 美國日程：商務部經濟分析局（BEA）、普查局（Census）、聯準會行事曆；勞工部的發布日沿用 econ_calendar（FRED 發布排程）
- 美國數值：勞工統計局 API、BEA NIPA 檔；FRED 序列只留在記憶體，不寫資料庫
- 主要來源這次抓不到時，出口、外銷訂單、外匯存底、PCE、GDP、歐洲央行利率改問第二個官方來源（macro_backup，12/30）；數值的出處寫實際來源
- 其他央行：歐洲央行、日本央行、英國央行、中國 LPR；會議日期取自官網，程式登錄（CB_DATES）
"""
import csv
import html
import io
import json
import logging
import re
import time
from datetime import date, datetime, timedelta, timezone
from typing import Dict, List, Optional, Tuple

import pytz
import requests

import calendar_rules as cr
from calendar_store import SourceError, event, iso, rec, stale

logger = logging.getLogger(__name__)

_TPE = timezone(timedelta(hours=8))
_ET = cr._ET
UA = {"User-Agent": "Mozilla/5.0 (compatible; TaiwanSignal/1.0)"}
KEEP = 40                                    # 每個序列最多留幾期
_PENDING_DAYS = 5                            # 公布後幾天內還沒有數字，就持續每 10 分鐘看一次
_PENDING_GAP = 600


def _today() -> str:
    return datetime.now(_TPE).strftime("%Y-%m-%d")


def _num(v) -> Optional[float]:
    try:
        f = float(str(v).replace(",", "").strip())
    except (TypeError, ValueError):
        return None
    return f if f == f and abs(f) != float("inf") else None


def _get(url: str, cap: int = 2_000_000, timeout=(8, 30), **k) -> bytes:
    """串流讀取，超過上限就停。例外訊息不帶網址（FRED 的網址含金鑰）。"""
    from engine import client
    from macro_official import _read
    try:
        # 停手中（連續沒回應、被限流）就不送；FRED 和財經日曆共用同一個判斷
        return client.twice(lambda: _read(client.guarded(requests.get, url, headers=UA, timeout=timeout, stream=True, **k), cap), url)
    except client.Stopped as e:
        raise SourceError("暫停中，稍後再試" if e.kind == "down" else "對方要求稍後再試") from None
    except requests.RequestException as e:
        raise SourceError(f"連線失敗 {type(e).__name__}") from None


# ── 期別 ────────────────────────────────────────────────────────────────
def shift(p: str, n: int) -> str:
    """期別往前後移 n 期：月 2026-11、季 2026Q3、週 2026-12-19。"""
    if "Q" in p:
        i = int(p[:4]) * 4 + int(p[5]) - 1 + n
        return f"{i // 4}Q{i % 4 + 1}"
    if len(p) == 7:
        i = int(p[:4]) * 12 + int(p[5:]) - 1 + n
        return f"{i // 12}-{i % 12 + 1:02d}"
    return (date.fromisoformat(p) + timedelta(days=7 * n)).isoformat()


def growth(lv: Dict[str, float], lag: int, dg: int) -> Dict[str, float]:
    """和 lag 期前相比的變動率（%）。缺任一期就沒有那一期。"""
    out = {}
    for p, v in lv.items():
        b = lv.get(shift(p, -lag))
        if b:
            out[p] = round((v / b - 1) * 100, dg)
    return out


def _pts(d: Dict[str, float]) -> List[list]:
    return [[p, d[p]] for p in sorted(d)][-KEEP:]


def merge_log(old: Optional[Dict], series: Dict[str, List[list]]) -> Dict:
    """記下每期「第一次看到的值」與之後的修正：{序列: {期別: [[看到的日期, 值], …]}}。
    第一次建檔時已經公布的期別，看到日期記空字串（不知道當時公布值是多少）。只留最近 6 期。"""
    log = {k: dict(v) for k, v in (old or {}).items()}
    today = _today()
    for k, pts in series.items():
        cur, first = log.get(k) or {}, k not in log
        for p, v, *_ in pts[-6:]:
            h = cur.get(p)
            if not h:
                cur[p] = [["" if first else today, v]]
            elif h[-1][1] != v:
                cur[p] = (h + [[today, v]])[-4:]
        log[k] = {p: cur[p] for p in sorted(cur)[-6:]}
    return log


# ── 備援（12/30）────────────────────────────────────────────────────────
class _Bk:
    """一輪抓取裡的備援狀態。extra["bk"]＝{鍵: {"src", "since", "gap"}}，只記最新數字是備援給的那幾個。"""

    def __init__(self, item: str, main: str, old: Optional[Dict]):
        self.item, self.main, self.down = item, main, []
        self.was = ((old or {}).get("extra") or {}).get("bk") or {}
        self.bk = dict(self.was)

    def main_ok(self, key: str, held: List[list], pts: List[list]) -> List[list]:
        """主要來源抓到了：核對備援期間的值；備援比它新的那幾期先留著。"""
        import macro_backup as mb
        rest, v = mb.settle(self.item, self.main, self.was.get(key), held, pts)
        self.bk.pop(key, None)
        if v:
            self.bk[key] = v
        return pts + rest

    def older(self, key: str, held: List[list]) -> Optional[str]:
        """主要來源自己給過的最新一期（不算備援補的）。"""
        since = (self.was.get(key) or {}).get("since")
        ps = [p[0] for p in held if not since or p[0] < since]
        return ps[-1] if ps else None

    def use(self, sid: str, why: str, held: Dict[str, List[list]], got: Dict[str, List[list]]) -> Dict[str, List[list]]:
        """主要來源沒抓到：把備援接到手上的資料後面。任何一個接不上就整組不用。"""
        import macro_backup as mb
        new = {k: mb.take(sid, held.get(k), v, self.was.get(k)) for k, v in got.items()}
        self.bk.update({k: v for k, (_p, v) in new.items() if v and ":" not in k})
        self.down.append(why)
        logger.warning(f"財經日曆 {self.item}：{why}；改用{mb.SRC[sid][0]}")
        return {k: p for k, (p, _v) in new.items()}

    def done(self, res: Dict) -> Dict:
        if self.bk:
            res.setdefault("extra", {})["bk"] = self.bk
        if self.down:
            res["down"] = "；".join(self.down)[:150]
        return res


def backup_of(key: str) -> Optional[Dict]:
    """這個指標最新的數字若是備援給的，回實際出處 {"name", "title", "url", "since"}。"""
    v = ((rec(_FROM.get(key) or "").get("extra") or {}).get("bk") or {}).get(key)
    if not v:
        return None
    import macro_backup as mb
    return {**mb.label(v), "since": v["since"]}


def _why(e: Exception) -> str:
    return f"{type(e).__name__}: {str(e)[:60]}"


# ── 台灣：預告統計資料發布時間表 ────────────────────────────────────────
URL_TW_SCHED = "https://www.stat.gov.tw/News_NoticeCalendar.aspx?n=3717&Dept=all&IsControl=1&page=1&PageSize=200&_Showtype=0"
# 機關、資料項目裡的字 → 指標、階段
_TW_ITEMS = [
    ("主計總處", "消費者物價指數", ("tw_cpi", "tw_core_cpi"), None), ("主計總處", "生產者物價指數", ("tw_ppi",), None),
    ("主計總處", "失業率", ("tw_unemp",), None), ("主計總處", "受僱員工人數", ("tw_wage",), None),
    ("主計總處", "國民所得概估統計", ("tw_gdp",), "概估"), ("主計總處", "國內生產毛額、國民所得", ("tw_gdp",), "初步統計"),
    ("財政部", "海關進出口貿易初步統計", ("tw_export", "tw_import"), None), ("經濟部", "工業生產統計", ("tw_ip",), None),
    ("經濟部", "外銷訂單統計", ("tw_orders",), None), ("國家發展委員會", "景氣對策信號", ("tw_signal",), None),
    ("國家發展委員會", "採購經理人指數", ("tw_pmi",), None), ("中央銀行", "外匯存底", ("tw_fxr",), None),
    ("中央銀行", "全體貨幣機構存款餘額", ("tw_m1b", "tw_m2"), None),      # 央行「金融情況」新聞稿同一時刻公布 M1B、M2
]


def _tw_period(s: str) -> Optional[str]:
    """(11511)→2026-11、(115Q4)→2026Q4、(113~115Q3)→2026Q3；年修正這類不是新一期的回 None。"""
    s = str(s or "").strip().strip("()（）")
    m = re.fullmatch(r"(?:.*[~～])?(\d{3})Q([1-4])", s)
    if m:
        return f"{int(m[1]) + 1911}Q{m[2]}"
    m = re.match(r"(\d{3})(0[1-9]|1[0-2])(?!\d)", s)
    return f"{int(m[1]) + 1911}-{m[2]}" if m else None


def parse_tw_sched(text: str) -> List[Dict]:
    i = text.find("var VueData = ")
    if i < 0:
        raise SourceError("找不到發布時間表的內容，網頁格式可能改了")
    try:
        j, _ = json.JSONDecoder().raw_decode(text[i + 14:])
        items, y0, m0 = j["list"], int(j["year"]) + 1911, int(j["month"])
    except (ValueError, KeyError, TypeError) as e:
        raise SourceError(f"發布時間表格式不符：{type(e).__name__}") from None
    out = []
    for x in items:
        for dept, word, keys, stage in _TW_ITEMS:
            nm = str(x.get("name") or "")
            if dept not in str(x.get("DeptName") or "") or word not in nm or (word == "外匯存底" and "統計" not in nm):
                continue
            for n, cell in enumerate(x.get("timedatas") or []):
                k = y0 * 12 + m0 - 1 + n
                for c in cell or []:
                    dd, p = re.match(r"\s*(\d{1,2})\s*(日以前)?", str(c.get("date") or "")), _tw_period(c.get("notice"))
                    if not dd or not p:
                        continue
                    try:
                        d = date(k // 12, k % 12 + 1, int(dd[1])).isoformat()
                    except ValueError:
                        continue
                    t = str(c.get("time") or "")
                    out += [{"k": key, "d": d, "t": t if re.fullmatch(r"\d\d:\d\d", t) else None, "p": p, "s": stage, "by": bool(dd[2])} for key in keys]
            break
    return out


def _keep_past(old: Optional[Dict], rows: List[Dict], days: int = 75) -> List[Dict]:
    """日程只列未來（或只列今年）：已經過去的舊列留著給往回看；未來的一律以新表為準。"""
    t, have = _today(), {(r["k"], r["d"]) for r in rows}
    lo = (date.fromisoformat(t) - timedelta(days=days)).isoformat()
    return rows + [r for r in (old or {}).get("rows") or [] if lo <= r["d"] < t and (r["k"], r["d"]) not in have]


def _fetch_tw_sched(old) -> Dict:
    rows = parse_tw_sched(_get(URL_TW_SCHED, timeout=(8, 40)).decode("utf-8", "replace"))
    miss = [w for _d, w, ks, _s in _TW_ITEMS if not any(r["k"] == ks[0] for r in rows)]
    lo = (date.fromisoformat(_today()) - timedelta(days=75)).isoformat()
    return {"rows": _keep_past(old, [r for r in rows if r["d"] >= lo]), "part": ("表上找不到：" + "、".join(miss)) if miss else None}


# ── 台灣：數值 ──────────────────────────────────────────────────────────
_NST = ("https://nstatdb.dgbas.gov.tw/dgbasall/webMain.aspx?sys=220&kind=21&type=4&outmode=12&outkind=1&utf=1&compmode=00"
        "&funid={f}&cycle={c}&fldlst={fld}{cod}&ym={a}&ymt={b}")
# 表 → (表號, 週期, 欄, 複分類, [(指標, 欄名裡的字, 算法, 欄序)])；算法 yoy＝和去年同期比、raw＝原值；lv＝同時記水準值
_TW_TAB: Dict[str, tuple] = {
    "core": ("A030103015", 41, "001", "", [("tw_core_cpi", "核心物價", "yoy", 2)]),
    "ppi": ("A030701015", 41, "1", "", [("tw_ppi", "總指數", "yoy", 2)]),
    "wage": ("A046301010", 41, "1", "", [("tw_wage", "工業及服務業", "yoy", 2)]),
    "trade": ("A081201010", 41, "01", "&codlst0=11", [("tw_export", "出口", "yoy", 1), ("tw_import", "進口", "yoy", 1)]),
    "orders": ("A050105010", 41, "01", "", [("tw_orders", "美金計價", "yoy", 1)]),
    "ip": ("A050104010", 41, "1", "", [("tw_ip", "總指數", "yoy", 2)]),
    "gdp": ("A018101010", 2, "001", "", [("tw_gdp", "經濟成長率", "raw", 2)]),
    "money": ("A090501010", 41, "1", "&codlst0=000000000000011", [("tw_m1b", "M1B", "yoy", 2), ("tw_m2", "M2", "yoy", 2)]),
}
URL_POINT = "https://www.stat.gov.tw/Point.aspx?sid=t.10&n=3589&sms=11480"      # M1B、M2 當月年增率（資料庫的明細表晚一個月）
URL_FXR = "https://www.cbc.gov.tw/public/data/OpenData/WebF3.csv"
URL_PMI = ("https://ws.ndc.gov.tw/Download.ashx?u=LzAwMS9hZG1pbmlzdHJhdG9yLzEwL3JlbGZpbGUvNTc4MS82MzkxL2JmOGE0ZWI3LTEwZmUtNGZhMC1iNjQ2LTMw"
           "ZTg5MGQwMjE4YS5jc3Y%3d&n=6Ie654Gj5o6h6LO857aT55CG5Lq65oyH5pW4KHBtaeWPim5taSkuY3N2&icon=.csv")


def parse_nst(raw: bytes, cols: List[tuple]) -> Dict[str, Dict[str, float]]:
    """總體統計資料庫的 CSV：第一列欄名，之後「115年11月」或「115年第3季」一列。年、半年合計列不收。"""
    rows = list(csv.reader(io.StringIO(raw.decode("utf-8-sig", "replace"))))
    if not rows or len(rows[0]) < 2:
        raise SourceError("資料庫回應不是表格")
    ix = {}
    for key, word, *_ in cols:
        ix[key] = next((i for i, h in enumerate(rows[0]) if i and word in h), None)
        if ix[key] is None:
            raise SourceError(f"欄位對不上：{rows[0][1:4]}")
    out: Dict[str, Dict[str, float]] = {k: {} for k in ix}
    for r in rows[1:]:
        m = re.fullmatch(r"\s*(\d{2,3})年\s*(?:第([1-4])季|(\d{1,2})月)\s*", r[0] if r else "")
        if not m:
            continue
        p = f"{int(m[1]) + 1911}Q{m[2]}" if m[2] else f"{int(m[1]) + 1911}-{int(m[3]):02d}"
        for k, i in ix.items():
            v = _num(r[i]) if i < len(r) else None
            if v is not None:
                out[k][p] = v
    if not all(out.values()):
        raise SourceError("表格裡沒有數值")
    return out


def _nst(tab: str) -> Dict[str, List[list]]:
    f, c, fld, cod, cols = _TW_TAB[tab]
    y = datetime.now(_TPE).year - 1911
    return _from_levels(tab, parse_nst(_get(_NST.format(f=f, c=c, fld=fld, cod=cod, a=f"{y - 4}01", b=f"{y}12"), 300_000), cols))


def _from_levels(tab: str, lv: Dict[str, Dict[str, float]]) -> Dict[str, List[list]]:
    """公布值 → 畫面用的序列；備援的水準值也走這裡，算法相同。"""
    _f, c, _fld, _cod, cols = _TW_TAB[tab]
    out = {}
    for key, _w, how, dg in cols:
        out[key] = _pts(lv[key] if how == "raw" else growth(lv[key], 4 if c == 2 else 12, dg))
        if how == "yoy" and tab in ("trade", "orders", "wage"):
            out[key + ":lv"] = _pts(lv[key])
    return out


def parse_point_money(text: str) -> Dict[str, Tuple[str, float]]:
    """重要經社指標頁的 M1B、M2 年增率 → {指標: (期別, 值)}。"""
    m = re.search(r'id="ContentPlaceHolder1_hidData"[^>]*value="([^"]*)"', text)
    if not m:
        raise SourceError("找不到指標內容，網頁格式可能改了")
    out = {}
    for x in json.loads(html.unescape(m[1])):
        k = {"貨幣總計數(M1B)年增率(%)": "tw_m1b", "貨幣總計數(M2)年增率(%)": "tw_m2"}.get(str(x.get("Title") or "").strip())
        p, v = re.fullmatch(r"(\d{3})年(\d{1,2})月", str(x.get("Remark") or "").strip()), _num(x.get("Value"))
        if k and p and v is not None:
            out[k] = (f"{int(p[1]) + 1911}-{int(p[2]):02d}", v)
    if len(out) != 2:
        raise SourceError("沒有 M1B、M2 年增率")
    return out


_TAB_BK = {"trade": "mof_trade", "orders": "moea_orders"}         # 表 → 備援的登錄表 id


def _bk_levels(tab: str) -> Dict[str, Dict[str, float]]:
    import macro_backup as mb
    return mb.trade() if tab == "trade" else mb.orders()


def _later(pts: List[list], held: Optional[List[list]]) -> List[list]:
    return pts + [p for p in held or [] if p[0] > pts[-1][0]]


def _fetch_tw_stat(old) -> Dict:
    """只抓在等數字的表；沒有在等的就是例行全抓。單一表失敗沿用那張表上次的內容。"""
    want = _want("tw_stat", old)
    tabs = [t for t, x in _TW_TAB.items() if not want or any(c[0] in want for c in x[4])]
    series, bad, lost = dict((old or {}).get("series") or {}), [], 0
    b = _Bk("cal_tw_stat", "主計總處總體統計資料庫", old)
    for t in tabs:
        try:
            got = _nst(t)
            if t == "money":
                try:
                    for k, (p, v) in parse_point_money(_get(URL_POINT, timeout=(8, 20)).decode("utf-8", "replace")).items():
                        if p > got[k][-1][0]:
                            got[k] = (got[k] + [[p, v]])[-KEEP:]
                except (SourceError, ValueError) as e:
                    bad.append(f"M1B 當月值（{str(e)[:40]}）")
                    got = {k: (series[k] if (series.get(k) or [[""]])[-1][0] > v[-1][0] else v) for k, v in got.items()}
            for k, v in got.items():
                was = series.get(k) or []
                if len(v) < len(was) * 0.5 or not v or (was and v[-1][0] < (b.older(k.split(":")[0], was) or "")):
                    raise SourceError(f"{k} 期數變少")
            series.update({k: b.main_ok(k, series.get(k) or [], v) if ":" not in k else _later(v, series.get(k)) for k, v in got.items()})
        except Exception as e:
            why = f"{t}（{_why(e)}）"
            if t in _TAB_BK:
                try:
                    series.update(b.use(_TAB_BK[t], why, series, _from_levels(t, _bk_levels(t))))
                    continue
                except Exception as e2:
                    why = f"{why[:-1]}；備援 {_why(e2)}）"
            lost += 1
            bad.append(why)
    if lost == len(tabs):
        raise SourceError("；".join(bad)[:150])
    return b.done({"series": series, "extra": {"log": merge_log(((old or {}).get("extra") or {}).get("log"), {k: v for k, v in series.items() if ":" not in k})},
                   "part": "；".join(bad)[:150] or None})


def _one(old, key: str, pts: List[list]) -> Dict:
    was = ((old or {}).get("series") or {}).get(key) or []
    if not pts or (was and (pts[-1][0] < was[-1][0] or len(pts) < len(was) * 0.5)):
        raise SourceError("期數變少，沿用上一批")
    return {"series": {key: pts}, "extra": {"log": merge_log(((old or {}).get("extra") or {}).get("log"), {key: pts})}}


def _fetch_fxr(old) -> Dict:
    held, b = ((old or {}).get("series") or {}).get("tw_fxr") or [], _Bk("cal_tw_fxr", "中央銀行", old)
    main = [p for p in held if p[0] <= (b.older("tw_fxr", held) or "")]
    try:
        pts = _one({"series": {"tw_fxr": main}}, "tw_fxr", parse_fxr(_get(URL_FXR, 200_000)))["series"]["tw_fxr"]
        pts = b.main_ok("tw_fxr", held, pts)
    except Exception as e:
        import macro_backup as mb
        try:
            pts = b.use("stat_fxr", _why(e), {"tw_fxr": held}, {"tw_fxr": mb.tw_fxr()})["tw_fxr"]
        except mb.Unusable as e2:
            raise SourceError(f"{_why(e)}；備援 {_why(e2)}") from None
    return b.done(_one(old, "tw_fxr", pts[-KEEP:]))


def parse_fxr(raw: bytes) -> List[list]:
    """「2026.11,589.64」（十億美元）→ 億美元。十月會寫成 2003.1，要分得出來：一位數的 1 是十月。"""
    got = {}
    for r in csv.reader(io.StringIO(raw.decode("utf-8-sig", "replace"))):
        m = re.fullmatch(r"\s*(\d{4})\.(\d{1,2})\s*", r[0]) if len(r) >= 2 else None
        v = _num(r[1]) if m else None
        if v is not None:
            mm = 10 if m[2] == "1" else int(m[2])
            if 1 <= mm <= 12:
                got[f"{m[1]}-{mm:02d}"] = round(v * 10, 1)
    if len(got) < 24:
        raise SourceError("外匯存底檔案格式不符")
    return _pts(got)


def parse_pmi(raw: bytes) -> List[list]:
    got = {}
    for r in csv.reader(io.StringIO(raw.decode("utf-8-sig", "replace"))):
        m = re.fullmatch(r"\s*(20\d\d)(0[1-9]|1[0-2])\s*", r[0]) if len(r) >= 2 else None
        v = _num(r[1]) if m else None
        if v is not None and 0 < v < 100:
            got[f"{m[1]}-{m[2]}"] = v
    if len(got) < 24:
        raise SourceError("PMI 檔案格式不符")
    return _pts(got)


# ── 美國：日程 ──────────────────────────────────────────────────────────
URL_BEA = "https://apps.bea.gov/API/signup/release_dates.json"
URL_CENSUS = "https://www.census.gov/economic-indicators/calendar-listview.html"
URL_FED_JSON = "https://www.federalreserve.gov/json/calendar.json"
URL_UMICH = "https://www.sca.isr.umich.edu/"
_CENSUS = [("Advance Monthly Sales for Retail", ("us_retail",)), ("New Residential Construction", ("us_starts", "us_permits")),
           ("Advance Report on Durable Goods", ("us_durable",)), ("New Residential Sales", ("us_newhome",)),
           ("U.S. International Trade in Goods and Services", ("us_trade",))]
_MON = {m: i + 1 for i, m in enumerate("January February March April May June July August September October November December".split())}
_ORD = {"First": 1, "Second": 2, "Third": 3, "Fourth": 4}


def _us_date(s: str) -> Optional[str]:
    m = re.search(r"([A-Z][a-z]+)\s+(\d{1,2}),\s*(\d{4})", s)
    return f"{m[3]}-{_MON[m[1]]:02d}-{int(m[2]):02d}" if m and m[1] in _MON else None


def _us_period(s: str) -> Optional[str]:
    m = re.fullmatch(r"\s*([A-Z][a-z]+)(?: Quarter)?\s+(\d{4})\s*", s)
    if m and m[1] in _MON:
        return f"{m[2]}-{_MON[m[1]]:02d}"
    return f"{m[2]}Q{_ORD[m[1]]}" if m and m[1] in _ORD else None


def _hhmm(s: str) -> Optional[str]:
    m = re.search(r"(\d{1,2}):(\d\d)\s*([AaPp])", s)
    return f"{int(m[1]) % 12 + (12 if m[3] in 'Pp' else 0):02d}:{m[2]}" if m else None


def _et_row(k: str, d: str, t: str, p: Optional[str], stage=None) -> Dict:
    td, tt = cr.et(d, t)
    return {"k": k, "d": td, "t": tt, "et": f"{t} ET", "p": p, "s": stage}


def parse_bea(raw: bytes) -> List[Dict]:
    """官方 JSON，時間是 UTC。GDP 的初值／二次／終值依發布月份判斷；2026 年初曾因政府停擺改期，只標 2026/4/30 起的場次。"""
    j = json.loads(raw)
    g, pi = (((j.get(n) or {}).get("release_dates")) for n in ("Gross Domestic Product", "Personal Income and Outlays"))
    if not g or not pi:
        raise SourceError("BEA 日程缺 GDP 或個人所得支出")
    out = []
    for xs, keys in ((g, ("us_gdp",)), (pi, ("us_pce", "us_core_pce"))):
        for x in xs:
            t = datetime.fromisoformat(x).astimezone(_ET)
            d, p, st = t.strftime("%Y-%m-%d"), None, None
            if d >= "2026-04-30":
                p = shift(d[:7], -1)
                if keys[0] == "us_gdp":
                    st = {1: "初值", 2: "二次估計", 0: "終值"}[t.month % 3]
                    q = shift(d[:7], -{1: 1, 2: 2, 0: 3}[t.month % 3])
                    p = f"{q[:4]}Q{(int(q[5:]) + 2) // 3}"
            out += [_et_row(k, d, t.strftime("%H:%M"), p, st) for k in keys]
    return out


def parse_census(text: str) -> List[Dict]:
    out = []
    for tr in re.findall(r"<tr.*?</tr>", text, re.S | re.I):
        c = [re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", x))).strip() for x in re.findall(r"<td.*?</td>", tr, re.S | re.I)]
        keys = next((ks for w, ks in _CENSUS if c and c[0].startswith(w)), None)
        if not keys or len(c) < 4:
            continue
        d, t, p = _us_date(c[1]), _hhmm(c[2]), _us_period(re.sub(r"\s*A?\d{6,}.*$", "", c[3]))
        if d and t:
            out += [_et_row(k, d, t, p) for k in keys]
    if len({r["k"] for r in out}) < 6:
        raise SourceError("普查局日程格式不符")
    return out


def _fetch_us_sched(old) -> Dict:
    rows, bad = [], []
    for n, fn in (("BEA", lambda: parse_bea(_get(URL_BEA))), ("普查局", lambda: parse_census(_get(URL_CENSUS).decode("utf-8", "replace")))):
        try:
            rows += fn()
        except Exception as e:
            bad.append(f"{n}（{type(e).__name__}: {str(e)[:60]}）")
            ks = {"us_gdp", "us_pce", "us_core_pce"} if n == "BEA" else {k for _w, x in _CENSUS for k in x}
            rows += [r for r in (old or {}).get("rows") or [] if r["k"] in ks]
    if len(bad) == 2:
        raise SourceError("；".join(bad))
    lo = (date.fromisoformat(_today()) - timedelta(days=75)).isoformat()
    return {"rows": _keep_past(old, [r for r in rows if r["d"] >= lo]), "part": "；".join(bad) or None}


def parse_fed_json(raw: bytes) -> List[Dict]:
    """聯準會行事曆：褐皮書與會議紀要。官網通常只列到最近幾個月，還沒列的不推算。"""
    ev = json.loads(raw.decode("utf-8-sig")).get("events")
    if not isinstance(ev, list) or len(ev) < 100:
        raise SourceError("聯準會行事曆格式不符")
    out = []
    for e in ev:
        k = {"Beige Book": "us_beige", "FOMC Minutes": "us_fomc_min"}.get(str(e.get("title") or "").strip())
        m = re.fullmatch(r"(\d{4}-\d\d)", str(e.get("month") or ""))
        dd, t = re.fullmatch(r"\s*(\d{1,2})\s*", str(e.get("days") or "")), str(e.get("time") or "")
        if k and m and dd and m[1] >= "2026-01":
            tt = re.match(r"(\d{1,2}):(\d\d)\s*([ap])", t)
            hh = f"{int(tt[1]) % 12 + (12 if tt[3] == 'p' else 0):02d}:{tt[2]}" if tt else "14:00"
            mt = re.search(r"Meeting of ([A-Z][a-z]+)", html.unescape(str(e.get("description") or "")))
            out.append({**_et_row(k, f"{m[1]}-{int(dd[1]):02d}", hh, None), "mt": _MON.get(mt[1]) if mt else None})
    if not out:
        raise SourceError("聯準會行事曆裡沒有褐皮書與會議紀要")
    return out


def _fetch_fed_cal(old) -> Dict:
    lo = (date.fromisoformat(_today()) - timedelta(days=75)).isoformat()
    return {"rows": _keep_past(old, [r for r in parse_fed_json(_get(URL_FED_JSON)) if r["d"] >= lo])}


def parse_umich(text: str) -> Dict:
    t = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", text)))
    m = re.search(r"Next data release: \w+, ([A-Z][a-z]+ \d{1,2}, \d{4}) for (Preliminary|Final) ([A-Z][a-z]+) data at (\d{1,2})\s*am ET", t)
    d = _us_date(m[1]) if m else None
    if not d or m[3] not in _MON:
        raise SourceError("找不到下一次公布日")
    y = int(d[:4]) - (1 if _MON[m[3]] > int(d[5:7]) else 0)
    return _et_row("us_umich", d, f"{int(m[4]):02d}:00", f"{y}-{_MON[m[3]]:02d}", {"Preliminary": "初值", "Final": "終值"}[m[2]])


def _fetch_umich(old) -> Dict:
    r = parse_umich(_get(URL_UMICH, 300_000).decode("utf-8", "replace"))
    return {"rows": _keep_past(old, [r])}


# ── 美國：數值 ──────────────────────────────────────────────────────────
URL_BLS = "https://api.bls.gov/publicAPI/v1/timeseries/data/"
# 序列 → (指標, 算法, 倍率)：yoy 年增率、mom 月增率、diff 月增、raw
_BLS = {"CUUR0000SA0L1E": ("us_core_cpi", "yoy", 1), "CES0500000003": ("us_ahe", "yoy", 1), "CES0000000001": ("us_nfp", "diff", 0.1),
        "WPSFD4": ("us_ppi", "mom", 1), "JTS000000000000000JOL": ("us_jolts", "raw", 0.1)}
_BLS_MAX = 4                                 # 免金鑰端點以 IP 計每日額度（官方 25 次）：一天最多送幾次


def parse_bls(raw: bytes) -> Dict[str, List[list]]:
    j = json.loads(raw)
    if j.get("status") != "REQUEST_SUCCEEDED":
        raise SourceError("BLS：" + "；".join(str(x) for x in (j.get("message") or []))[:120])
    out = {}
    for s in (j.get("Results") or {}).get("series") or []:
        m = _BLS.get(str(s.get("seriesID")))
        lv = {}
        for r in s.get("data") or []:
            pm, v = re.fullmatch(r"M(0[1-9]|1[0-2])", str(r.get("period"))), _num(r.get("value"))
            if pm and v is not None:
                lv[f"{r.get('year')}-{pm[1]}"] = v
        if not m or not lv:
            continue
        key, how, mul = m
        if how in ("yoy", "mom"):
            out[key] = _pts(growth(lv, 12 if how == "yoy" else 1, 1))
        elif how == "diff":
            out[key] = _pts({p: round((v - lv[shift(p, -1)]) * mul, 4) for p, v in lv.items() if shift(p, -1) in lv})
        else:
            out[key] = _pts({p: round(v * mul, 4) for p, v in lv.items()})
    if len(out) < 3:
        raise SourceError("BLS 回應缺序列")
    return out


def _quota(name: str, limit: int) -> bool:
    """今天還能不能送；先登記再送，重啟也不會重算。"""
    from state_store import store
    k, t = f"cal_quota:{name}", _today()
    q = store.get_meta(k) or {}
    n = q.get("n", 0) if q.get("d") == t else 0
    return n < limit and bool(store.set_meta(k, {"d": t, "n": n + 1}))


def _fetch_us_bls(old) -> Optional[Dict]:
    from macro_official import _read, bls_ask
    if not _quota("bls", _BLS_MAX):
        return None
    y = datetime.now(_ET).year
    try:
        url, body = bls_ask({"seriesid": list(_BLS), "startyear": str(y - 4), "endyear": str(y)})
        r = requests.post(url, json=body, headers=UA, timeout=(8, 40), stream=True)
    except requests.RequestException as e:
        raise SourceError(f"連線失敗 {type(e).__name__}") from None
    got = parse_bls(_read(r, 2_000_000))
    return _merge(old, got)


def _merge(old, got: Dict[str, List[list]]) -> Dict:
    """併進上一批；某序列比上次舊或少一半以上，就保留上次那份。"""
    series, bad = dict((old or {}).get("series") or {}), []
    for k, v in got.items():
        was = series.get(k) or []
        if not v or (was and (v[-1][0] < was[-1][0] or len(v) < len(was) * 0.5)):
            bad.append(k)
            continue
        series[k] = v
    return {"series": series, "extra": {"log": merge_log(((old or {}).get("extra") or {}).get("log"), series)},
            "part": ("沿用上次：" + "、".join(bad)) if bad else None}


URL_NIPA = "https://apps.bea.gov/national/Release/TXT/NipaData{c}.txt"


def parse_nipa(lines, codes) -> Dict[str, Dict[str, float]]:
    """NIPA 全表文字檔約 37 MB：一行一行讀，只留要的代號，不整份載入。"""
    out, want = {c: {} for c in codes}, tuple((c + ",").encode() for c in codes)
    for ln in lines:
        if ln.startswith(want):
            c, p, v = next(csv.reader([ln.decode("ascii", "replace")]))
            m = re.fullmatch(r"(\d{4})(?:M(\d\d)|(Q[1-4]))", p)
            v = _num(v)
            if m and v is not None:
                out[c][f"{m[1]}-{m[2]}" if m[2] else m[1] + m[3]] = v
    if not all(out.values()):
        raise SourceError("NIPA 檔案找不到需要的序列")
    return out


def _nipa(c: str, codes) -> Dict[str, Dict[str, float]]:
    try:
        with requests.get(URL_NIPA.format(c=c), headers=UA, timeout=(8, 40), stream=True) as r:
            if r.status_code != 200:
                raise SourceError(f"HTTP {r.status_code}")
            t0 = time.monotonic()

            def lines():
                for i, ln in enumerate(r.iter_lines(65536)):
                    if i % 50000 == 0 and time.monotonic() - t0 > 90:
                        raise SourceError("下載超過 90 秒")
                    yield ln
            return parse_nipa(lines(), codes)
    except requests.RequestException as e:
        raise SourceError(f"連線失敗 {type(e).__name__}") from None


def _fetch_us_bea(old) -> Dict:
    """月檔、季檔各 37 MB（串流過濾）：只在有數字要等時、或每 14 天抓一次；只抓在等的那一個檔。"""
    want = _want("us_bea", old)
    got: Dict[str, List[list]] = {}
    held, b, bad = (old or {}).get("series") or {}, _Bk("cal_us_bea", "NIPA 檔", old), []

    def pce():
        m = _nipa("M", ("DPCERG", "DPCCRG"))
        return {"us_pce": _pts(growth(m["DPCERG"], 12, 1)), "us_core_pce": _pts(growth(m["DPCCRG"], 12, 1))}
    for ks, fn in ((("us_pce", "us_core_pce"), pce), (("us_gdp",), lambda: {"us_gdp": _pts(_nipa("Q", ("A191RL",))["A191RL"])})):
        if want and not want & set(ks):
            continue
        try:
            new = fn()
            for k in ks:
                if not new[k] or new[k][-1][0] < (b.older(k, held.get(k) or []) or "") or len(new[k]) < 0.5 * len(held.get(k) or []):
                    raise SourceError(f"{k} 資料日比上次舊或期數變少")
            got.update({k: b.main_ok(k, held.get(k) or [], new[k]) for k in ks})
        except Exception as e:
            import macro_backup as mb
            for k in ks:                                     # 每個指標各一頁，一頁不能用不影響其他
                try:
                    got.update(b.use("bea_web", f"{k}（{_why(e)}）", held, {k: mb.bea(k)}))
                except mb.Unusable as e2:
                    bad.append(f"{k}（{_why(e)}；備援 {_why(e2)}）")
    if not got:
        raise SourceError("；".join(bad)[:150])
    res = _merge(old, got)
    res["part"] = "；".join(x for x in (res["part"], *bad) if x)[:150] or None
    return b.done(res)


# FRED 序列 → (指標, units, 倍率)。向 FRED 取得的只留在記憶體（條款限制儲存），重啟後再抓
_FRED = {"ICSA": ("us_claims", "lin", 1e-4), "CCSA": ("us_cclaims", "lin", 1e-4), "DGORDER": ("us_durable", "pch", 1), "RSAFS": ("us_retail", "pch", 1),
         "INDPRO": ("us_ip", "pch", 1), "HOUST": ("us_starts", "lin", 0.1), "PERMIT": ("us_permits", "lin", 0.1), "HSN1F": ("us_newhome", "lin", 0.1),
         "BOPGSTB": ("us_trade", "lin", 0.01)}


def _fred_key() -> str:
    import econ_calendar as ec
    return ec._fred_key()


def _fred_points(sid: str, key: str, units: str, mul: float) -> List[list]:
    import econ_calendar as ec
    j = json.loads(_get(ec.FRED_OBS_URL, 300_000, (5, 12), params={"series_id": sid, "api_key": _fred_key(), "file_type": "json", "units": units,
                                                                  "sort_order": "desc", "limit": 30}))
    lv = {}
    for o in j.get("observations") or []:
        v, d = _num(o.get("value")), str(o.get("date") or "")
        if v is not None and re.fullmatch(r"\d{4}-\d\d-\d\d", d):
            lv[d if key in ("us_claims", "us_cclaims") else d[:7]] = round(v * mul, 4)
    if not lv:
        raise SourceError("沒有數值")
    return _pts(lv)


def _direct_points(sid: str, units: str, mul: float, files: Dict) -> List[list]:
    """同一個數字改向原始發布機關要（普查局、聯準會）。月增率用公布的水準值換算，和 FRED 的算法相同。"""
    import us_direct as ud
    lv = ud.levels(sid, files)
    if units == "pch":
        lv = growth(lv, 1, 6)
    pts = _pts({p: round(v * mul, 4) for p, v in sorted(lv.items())[-30:]})
    if not pts or not ud.fresh_enough(pts[-1][0], date.fromisoformat(_today())):
        raise SourceError(f"原始檔只到 {pts[-1][0]}" if pts else "原始檔沒有數值")
    return pts


def _note_us(via: List[str], why: Dict[str, str], ms: int) -> None:
    """抓取監控：原始機關與 FRED 各記各的，有一邊補上也看得到另一邊失敗。"""
    try:
        import crawler
        for sid, ok in (("us_direct", any(via)), ("fred", "" in via)):
            w = why.get(sid)
            if w:
                crawler.note("cal_us_fred", sid, "blocked" if "HTTP 403" in w or "HTTP 429" in w else "error", err=w)
            elif ok:
                crawler.note("cal_us_fred", sid, "ok", ms=ms)
    except Exception:
        pass


def _fetch_us_fred_more(old) -> Dict:
    """12/31：先向原始發布機關要（數字本來就是它們發布的），沒有或還沒更新才問 FRED。
    FRED 只要有一次連不上，這一輪剩下的就不再等它（12/29 站主：失敗要馬上切備援）。"""
    import us_direct as ud
    want, got, bad, via, files, why, down = _want("us_fred_more", old), {}, [], {}, {}, {}, None
    held, t0 = (old or {}).get("series") or {}, time.time()
    for sid, (key, units, mul) in _FRED.items():
        if want and key not in want:
            continue
        a = b = None
        try:
            if ud.ready(sid):
                a = _direct_points(sid, units, mul, files)
        except Exception as e:
            why["us_direct"] = f"{type(e).__name__}: {str(e)[:40]}"
        # 在等新的一期，而機關檔案還是上一期：也問 FRED，誰先有就用誰
        late = a and key in want and held.get(key) and a[-1][0] <= held[key][-1][0]
        if (not a or late) and not down:
            try:
                b = _fred_points(sid, key, units, mul)
            except Exception as e:
                why["fred"] = f"{type(e).__name__}: {str(e)[:40]}"
                if str(e).startswith(("連線失敗", "暫停中", "對方要求", "HTTP 5", "HTTP 429")):
                    down = "FRED 沒有回應"
        if b and (not a or b[-1][0] > a[-1][0]):
            got[key], via[key] = b, ""
        elif a:
            got[key], via[key] = a, ud.DIRECT[sid][0][0]
        else:
            bad.append(f"{sid}（{down or why.get('fred') or '沒有數值'}{'；原始機關 ' + why['us_direct'] if ud.ready(sid) and why.get('us_direct') else ''}）")
    _note_us(list(via.values()), why, round((time.time() - t0) * 1000))
    if not got:
        raise SourceError("；".join(bad)[:150])
    m = _merge(old, got)
    was = ((old or {}).get("extra") or {}).get("via") or {}
    m["extra"]["via"] = {**was, **{k: v for k, v in via.items() if m["series"].get(k) == got[k]}}
    m["part"] = "；".join([x for x in (m["part"], *bad) if x])[:150] or None
    return m


def _keep_direct(r: Dict) -> Dict:
    """存進資料庫的那一份：只留直接向原始機關取得的數列；FRED 的條款限制儲存，只留在記憶體。"""
    ex = r.get("extra") or {}
    ks = {k for k, v in (ex.get("via") or {}).items() if v}
    pick = lambda d: {k: v for k, v in (d or {}).items() if k in ks}      # noqa: E731
    out = {**r, "series": pick(r.get("series")), "extra": {**ex, "via": pick(ex.get("via")), "log": pick(ex.get("log"))}}
    if len(out["series"]) < len(r.get("series") or {}):
        out["retry"] = 1                                  # 有沒存的：重啟後 10 分鐘內補問，不等下一個排定時刻
    return out


# ── 日程與數值接起來 ────────────────────────────────────────────────────
# 指標 → 數值來自哪個來源（macro＝macro_official 已存的序列）
_FROM: Dict[str, str] = {
    "tw_cpi": "macro:tw_cpi_yoy", "tw_unemp": "macro:tw_unemp", "tw_signal": "macro:tw_signal", "us_cpi": "macro:us_cpi_yoy", "us_unemp": "macro:us_unemp",
    "tw_fxr": "tw_fxr", "tw_pmi": "tw_pmi", "us_pce": "us_bea", "us_core_pce": "us_bea", "us_gdp": "us_bea",
    **{c[0]: "tw_stat" for x in _TW_TAB.values() for c in x[4]}, **{v[0]: "us_bls" for v in _BLS.values()}, **{v[0]: "us_fred_more" for v in _FRED.values()}}


def points(key: str) -> List[list]:
    s = _FROM.get(key)
    if not s:
        return []
    if s.startswith("macro:"):
        from calendar_sources import _macro_points
        return _macro_points(s[6:])
    return (rec(s).get("series") or {}).get(key) or []


def _log(key: str) -> Dict:
    s = _FROM.get(key) or ""
    return {} if s.startswith("macro:") else ((rec(s).get("extra") or {}).get("log") or {}).get(key) or {}


def values(key: str, p: Optional[str], d: str, nd: Optional[str] = None, now: Optional[str] = None) -> Dict:
    """某一期在 d 這次公布的值與前值。nd：同一期下一次公布（修正）的日期。
    actual＝那次公布後第一次看到的值；prev＝公布前看到的前一期的值；prev_revised＝這次公布時前一期被改成的值。"""
    out = {"actual": None, "prev": None, "prev_revised": None, "light": None}
    if not p:
        return out
    pts, log, now = {x[0]: x for x in points(key)}, _log(key), now or _today()
    x, h = pts.get(p), log.get(p) or []
    if x and d <= now:
        out["light"] = x[2] if len(x) > 2 else None
        if not h:
            out["actual"] = x[1] if not nd or nd > now else None
        else:
            seen = [v for o, v in h if (o >= d or not o) and (not nd or not o or o < nd)]
            if nd and nd <= now and not h[0][0] and not any(o >= nd for o, _v in h):
                out["actual"] = None                         # 建檔時已經是修正後的值，當時公布多少不知道
            else:
                out["actual"] = seen[0] if seen else (h[-1][1] if now > d else None)       # 沒有變動紀錄＝和前一次公布相同（隔天才下這個判斷）
    q = shift(p, -1)
    hq = log.get(q) or []
    before = [v for o, v in hq if o < d]
    out["prev"] = before[-1] if before else (pts[q][1] if q in pts else None)
    after = [v for o, v in hq if o >= d and (date.fromisoformat(o) - date.fromisoformat(d)).days <= 3]
    if before and after and out["actual"] is not None and after[-1] != before[-1]:
        out["prev_revised"] = after[-1]
    return out


def _prior_estimate(key: str, p: str, d: str, now: Optional[str] = None) -> Optional[float]:
    """同一期在 d 之前最後一次公布的值（GDP 二次估計、終值的「前次」）。分不出是公布前還是公布後的值就回 None。"""
    pts, h = {x[0]: x[1] for x in points(key)}, _log(key).get(p) or []
    if d > (now or _today()):
        return h[-1][1] if h else pts.get(p)
    before = [v for o, v in h if o < d]
    return before[-1] if before and (h[0][0] or any(o >= d for o, _v in h)) else None      # 只有建檔時的一筆：可能已經是修正後的值


def _rule_period(key: str, d_tpe: str, t: Optional[str]) -> Optional[str]:
    """勞工部等沒有附資料期的發布：依官方慣例推資料期，並和手上的序列核對；對不上（例如政府停擺改期）就不寫。"""
    lag = {"us_nfp": 1, "us_unemp": 1, "us_ahe": 1, "us_cpi": 1, "us_core_cpi": 1, "us_ppi": 1, "us_ip": 1, "us_adp": 1, "us_jolts": 2}.get(key)
    d = _et_day(d_tpe, t)
    if key in ("us_claims", "us_cclaims"):                   # 初領：公布前最近一個週六為止的那一週；續領再早一週
        x = date.fromisoformat(d)
        x -= timedelta(days=(x.weekday() - 5) % 7 or 7)
        return (x - timedelta(days=0 if key == "us_claims" else 7)).isoformat()
    if not lag:
        return None
    pts, today = points(key), _today()
    if key != "us_adp" and pts:
        r = rec(_FROM[key]) if not _FROM[key].startswith("macro:") else {}
        ref = datetime.fromtimestamp(r["at"], _TPE).strftime("%Y-%m-%d") if r.get("at") else today
        if not -1 <= _gap(pts[-1][0], shift(ref[:7], -lag)) <= 1:
            return None
    return shift(d[:7], -lag)


def _gap(a: str, b: str) -> int:
    return (int(a[:4]) * 12 + int(a[5:7])) - (int(b[:4]) * 12 + int(b[5:7]))


def _et_day(d: str, t: Optional[str]) -> str:
    """台北日期時刻 → 美東日期。"""
    return datetime.fromisoformat(f"{d}T{t or '21:30'}:00+08:00").astimezone(_ET).strftime("%Y-%m-%d")


def _us_rows() -> List[Dict]:
    """美國的日程：BEA、普查局官方日程優先；其餘用 econ_calendar 的 FRED 發布排程（含數值）；
    FRED 沒有列到的日期（12/30：FRED 連不上）用官方年度日程 us_schedule 接著補。"""
    rows = {(r["k"], r["d"]): dict(r) for r in rec("us_sched").get("rows") or []}
    span: Dict[str, List[str]] = {}
    for k, d in rows:
        s = span.setdefault(k, [d, d])
        s[0], s[1] = min(s[0], d), max(s[1], d)
    twin = {"us_cpi": "us_core_cpi", "us_nfp": "us_ahe", "us_claims": "us_cclaims", "us_pce": "us_core_pce"}
    for r in rec("us_fred").get("rows") or []:
        for k in (r["k"], twin.get(r["k"])):
            if not k:
                continue
            hit = rows.get((k, r["d"]))
            if hit is None and k in span and span[k][0] <= r["d"] <= span[k][1]:
                continue                                     # 官方日程涵蓋的期間，以官方日程為準
            hit = rows.setdefault((k, r["d"]), {"k": k, "d": r["d"], "t": r["t"], "et": r.get("et"), "p": None, "s": None})
            if k == r["k"]:
                hit.update(fp=r["p"], fa=r["a"], fs=r.get("s"))
    import us_schedule as us
    last: Dict[str, str] = {}
    for k, d in rows:
        last[k] = max(last.get(k, ""), d)
    for k, (rel, t) in us.CALENDAR.items():
        for d in us.dates(rel):
            r = _et_row(k, d, t, None)
            if r["d"] > last.get(k, ""):
                rows[(k, r["d"])] = {**r, "off": True}
    for r in rows.values():
        if not r.get("p"):
            r["p"] = _rule_period(r["k"], r["d"], r.get("t"))
    return list(rows.values())


def _sched(keys=None) -> List[Dict]:
    return [r for r in (rec("tw_sched").get("rows") or []) + _us_rows() if not keys or r["k"] in keys]


def awaiting(src: str, now: Optional[datetime] = None) -> List[Tuple[str, str]]:
    """這個來源負責的指標裡，公布時刻已過、數字還沒到的（最多追 _PENDING_DAYS 天）。"""
    keys = {k for k, s in _FROM.items() if s == src}
    now = now or datetime.now(_TPE)
    t, lo, out = now.strftime("%Y-%m-%dT%H:%M"), (now - timedelta(days=_PENDING_DAYS)).strftime("%Y-%m-%d"), []
    for r in _sched(keys):
        if r["d"] < lo or f"{r['d']}T{r.get('t') or '23:59'}" > t or r.get("by") or not r.get("p"):
            continue
        pts = points(r["k"])
        if not pts or pts[-1][0] < r["p"]:
            out.append((r["k"], r["p"]))
    return out


def _want(src: str, old) -> set:
    """這次只要抓哪些指標；空集合＝全部。在等數字的，加上從來沒抓到過的。"""
    w = {k for k, _p in awaiting(src)}
    have = (old or {}).get("series") or {}
    bk = set(((old or {}).get("extra") or {}).get("bk") or {})          # 還在用備援的也一起再問主要來源
    return w | bk | {k for k, s in _FROM.items() if s == src and not have.get(k)} if w else set()


def _pending(src: str, gap: int = _PENDING_GAP):
    def f(r, now):
        return now.timestamp() - (r.get("t") or 0) >= gap and bool(awaiting(src, now))
    return f


def _vsrc(key: str, sched: str, period: Optional[str] = None) -> Dict:
    """事件的出處：有數值時寫數值的來源，還沒有時寫日程的來源。備援只算它給的那幾期。"""
    from calendar_sources import _macro_src, _src
    s = _FROM.get(key) or sched
    b = backup_of(key)
    if b and (not period or period >= b["since"]):
        return _src(s, b["name"], b["url"])
    if s == "us_fred_more" and rec(s).get("at"):
        import us_direct as ud
        who = ((rec(s).get("extra") or {}).get("via") or {}).get(key)          # 這個數字實際上向誰取得，就寫誰
        return _src(s, *next((x[0] for x in ud.DIRECT.values() if x[0][0] == who), ("", "")))
    return _macro_src(s[6:]) if s.startswith("macro:") else _src(s if rec(s).get("at") else sched)


def _md_hm(ts: Optional[float]) -> str:
    return f"{datetime.fromtimestamp(ts, _TPE):%-m/%-d %H:%M}" if ts else "先前"


def _value_stale(key: str) -> Optional[float]:
    """數值來源最近一次沒更新成功時，回上次成功的時間；正常或從沒抓到過回 None。"""
    s = _FROM.get(key)
    if not s:
        return None
    if s.startswith("macro:"):
        import macro_official as mo
        return (mo._got(mo.SERIES[s[6:]][3], s[6:]) or None) if mo.stale(mo.SERIES[s[6:]][3], s[6:]) else None
    return rec(s).get("at") if stale(s) else None


def _events_of(rows: List[Dict], sched: str) -> List[Dict]:
    from calendar_sources import _src, ind_event, period_text
    same: Dict[tuple, List[str]] = {}
    for r in rows:
        same.setdefault((r["k"], r.get("p")), []).append(r["d"])
    out, old = [], stale(sched)
    for r in rows:
        k, p, d = r["k"], r.get("p"), r["d"]
        nd = min((x for x in same[(k, p)] if x > d), default=None) if p else None
        v = values(k, p, d, nd)
        again = k == "us_gdp" and p and r.get("s") in ("二次估計", "終值")       # 同一季再次估計：前次＝同一季上次估計，不是前一季（FRED 路徑相同）
        if again:
            v["prev"], v["prev_revised"] = _prior_estimate(k, p, d), None
        a, pv, other = v["actual"], v["prev"], None
        if r.get("fa") is not None or r.get("fp") is not None:           # FRED 當天的初值優先（econ_calendar 會取發布當天的版本）
            if a is not None and r.get("fa") is not None:                  # 兩邊都有這次的值：留下另一邊的，讓畫面寫得出核對結果
                other = {"name": _vsrc(k, sched, p)["name"], "value": a}
            a, pv = (r["fa"] if r.get("fa") is not None else a), (r["fp"] if r.get("fp") is not None else pv)
            v["prev_revised"] = None if pv == v["prev_revised"] else v["prev_revised"]
        lv = {x[0]: x[1] for x in (rec("tw_stat").get("series") or {}).get(k + ":lv") or []}
        vat = _value_stale(k) if d >= _today() else None     # 已公布的數字不會再變，只有還沒公布的要看數值來源新不新
        if again and max((x for x in same[(k, p)] if x < d), default=d) > _today():
            pv = v["prev"] = None                                             # 上一次估計還沒公布：現在看到的是前一季的值，不能當前次
        det = {"stage": r.get("s"), "prev_note": "同一季上次估計" if again and pv is not None else None, "light": v["light"], "cross": other,
               "carried": f"日程沿用 {_md_hm(rec(sched).get('at'))} 取得的內容" if old else f"前值沿用 {_md_hm(vat)} 取得的內容" if vat else None}
        if r.get("by"):
            det["date_note"] = f"官方預告寫「{cr.md(d)} 以前」，確切日期公布前才會定"
        if r.get("off"):
            import us_schedule
            det["sched"] = us_schedule.NAME
        if lv.get(p) is not None and a is not None:
            det["level"], det["level_unit"] = _LV[k][1](lv[p]), _LV[k][0]
        if a is None and k in _FROM and d >= _today() and v["prev"] is None:
            last = (points(k) or [None])[-1]
            if last:                                         # 前一期還沒公布：附上目前最新的一期，前值照實留空
                det["latest"] = {"period": period_text(last[0]), "value": last[1]}
        if a is None and nd and nd <= _today():
            det["no_value"] = "這次公布時的數字沒有留存，請看同一期後來公布的修正值"
        if k in _NO_VALUE:
            det["no_value"] = _NO_VALUE[k]
        src = _src("us_fred") if r.get("fa") is not None or r.get("fp") is not None else _vsrc(k, sched, p)      # 用到 FRED 的值就寫 FRED（頁面要附聲明）
        out.append(ind_event(k, d, src, period=p, time=r.get("t"), tz_note=r.get("et"), actual=a, prev=pv, prev_revised=v["prev_revised"],
                             stale=old or bool(vat) or bool(r.get("fs")), detail={x: y for x, y in det.items() if y is not None}))
    return out


_LV = {"tw_export": ("億美元", lambda v: round(v / 100, 1)), "tw_import": ("億美元", lambda v: round(v / 100, 1)),
       "tw_orders": ("億美元", lambda v: round(v / 100, 1)), "tw_wage": ("元", lambda v: v)}
_NO_VALUE = {"us_umich": "密西根大學調查的數值有授權限制，只列公布時間", "us_cci": "經濟諮商會的數值有授權限制，只列公布時間"}


def ev_tw(lo: str, hi: str) -> List[Dict]:
    return _events_of(rec("tw_sched").get("rows") or [], "tw_sched")


def ev_us(lo: str, hi: str) -> List[Dict]:
    return _events_of(_us_rows(), "us_sched")


def ev_fed(lo: str, hi: str) -> List[Dict]:
    from calendar_sources import _src
    out = []
    for r in rec("fed_cal").get("rows") or []:
        if r["k"] == "us_beige":
            out.append(event(f"us_beige:{r['d']}", r["d"], "cb", "聯準會褐皮書", _src("fed_cal"), country="US", time=r["t"], tz_note=r["et"], imp=1, stale=stale("fed_cal"),
                             detail={"kind": "beige", "what": "12 個地區聯準銀行回報的景氣描述，在利率會議前公布", "no_value": "文字報告，沒有數值"}))
    return out


def fed_minutes() -> Dict[str, Dict]:
    """官網行事曆上的會議紀要公布日：台北日期 → 列。"""
    return {r["d"]: r for r in rec("fed_cal").get("rows") or [] if r["k"] == "us_fomc_min"}


def ev_umich(lo: str, hi: str) -> List[Dict]:
    return _events_of(rec("us_umich").get("rows") or [], "us_umich")


# ── 其他央行 ────────────────────────────────────────────────────────────
_FRA, _TYO, _LON = pytz.timezone("Europe/Berlin"), pytz.timezone("Asia/Tokyo"), pytz.timezone("Europe/London")
# 官網公布的會議（決議）日，2026-12-27 逐一核對；用完前 90 天 problems() 會提醒站主補登
CB_DATES: Dict[str, Dict] = {
    "ecb": {"title": "歐洲央行利率決議", "cty": "EU", "hist": "ecb_rate", "tz": _FRA, "t": "14:15", "tzn": "14:15 法蘭克福", "imp": 3, "src": "cb_ecb",
            "what": "決定存款機制利率，影響歐元與全球資金", "url": "https://www.ecb.europa.eu/press/calendars/mgcgc/html/index.en.html", "name": "歐洲央行會議日程",
            "days": ["2026-12-17", "2027-02-04", "2027-03-18", "2027-04-29", "2027-06-10", "2027-07-22", "2027-09-09", "2027-10-28", "2027-12-16"]},
    "boj": {"title": "日本央行利率決議", "cty": "JP", "hist": "boj_rate", "tz": _TYO, "t": None, "tzn": "會後公布（通常台北中午前後）", "imp": 3, "src": "cb_boj",
            "what": "決定無擔保隔夜拆款利率目標；升息常牽動日圓與套利資金", "url": "https://www.boj.or.jp/en/mopo/mpmsche_minu/index.htm", "name": "日本銀行會議日程",
            "days": ["2026-10-30", "2026-12-18", "2027-01-22", "2027-03-18", "2027-04-28", "2027-06-11", "2027-07-22", "2027-09-22", "2027-10-29", "2027-12-17"]},
    "boe": {"title": "英國央行利率決議", "cty": "GB", "hist": "boe_rate", "tz": _LON, "t": "12:00", "tzn": "12:00 倫敦", "imp": 2, "src": "cb_boe",
            "what": "決定銀行利率（Bank Rate），影響英鎊與歐洲股債", "url": "https://www.bankofengland.co.uk/monetary-policy/upcoming-mpc-dates", "name": "英國央行會議日程",
            "days": ["2027-02-04", "2027-03-18", "2027-04-29", "2027-06-17", "2027-07-29", "2027-09-16", "2027-11-04", "2027-12-16"]},
}
URL_ECB = "https://data-api.ecb.europa.eu/service/data/FM/D.U2.EUR.4F.KR.DFR.LEV"
URL_BOE = "https://www.bankofengland.co.uk/boeapps/database/_iadb-fromshowcolumns.asp"
URL_BOJ = "https://www.boj.or.jp/en/"
URL_LPR = "https://www.pbc.gov.cn/zhengcehuobisi/125207/125213/125440/3876551/index.html"


def _steps(pts: List[tuple]) -> List[list]:
    """每日序列只留變動的那幾天（第一筆保留）。"""
    out: List[list] = []
    for d, v in sorted(pts):
        if not out or out[-1][1] != v:
            out.append([d, v])
    return out[-60:]


def parse_ecb(raw: bytes) -> List[tuple]:
    rows = list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig", "replace"))))
    got = [(r["TIME_PERIOD"], _num(r.get("OBS_VALUE"))) for r in rows if re.fullmatch(r"\d{4}-\d\d-\d\d", r.get("TIME_PERIOD") or "")]
    got = [x for x in got if x[1] is not None]
    if not got:
        raise SourceError("歐洲央行回應沒有數值")
    return got


def parse_boe(raw: bytes) -> List[tuple]:
    got = []
    for r in csv.reader(io.StringIO(raw.decode("utf-8-sig", "replace"))):
        try:
            d, v = datetime.strptime(r[0].strip(), "%d %b %Y").strftime("%Y-%m-%d"), _num(r[1])
        except (ValueError, IndexError):
            continue
        if v is not None:
            got.append((d, v))
    if not got:
        raise SourceError("英國央行回應沒有數值")
    return got


def parse_boj(text: str) -> float:
    t = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", text)))
    m = re.search(r"overnight call rate to remain at (?:around|about) (-?\d+(?:\.\d+)?) percent", t)
    if not m or not -1 <= float(m[1]) <= 10:
        raise SourceError("日本央行首頁找不到目標利率")
    return float(m[1])


def _rate(old, pts: List[tuple], last: str) -> Dict:
    return {"series": {"r": _steps(pts)}, "extra": {"last": last}}


def _start() -> str:
    return f"{datetime.now(_TPE).year - 3}-01-01"


def _fetch_ecb(old) -> Dict:
    held, b = ((old or {}).get("series") or {}).get("r") or [], _Bk("cal_ecb", "歐洲央行資料庫", old)
    last = ((old or {}).get("extra") or {}).get("last") or ""
    try:
        got = parse_ecb(_get(URL_ECB, 1_000_000, (8, 40), params={"format": "csvdata", "startPeriod": _start(), "detail": "dataonly"}))
        new = max(d for d, _v in got)
        if new < (b.was["r"]["since"] if b.was.get("r") else last):
            raise SourceError("資料日比上次舊")
        res = _rate(old, got, new)
        if b.was:                                            # 主要來源恢復：逐個調整日核對後，改回以它為準
            rest = b.main_ok("r", held, sorted(got))[len(got):]
            if rest:                                         # 主要來源只追到一半：備援較新的調整先留著，繼續標備援
                res["series"]["r"], res["extra"]["last"] = (res["series"]["r"] + rest)[-60:], max(new, last)
        return b.done(res)
    except Exception as e:
        return _ecb_backup(held, last, b, _why(e))


def _ecb_backup(held: List[list], last: str, b: "_Bk", why: str) -> Dict:
    """官網利率表只列調整日。新利率至少用到下一次會議（會議相隔五週以上），所以只推進到生效後 7 天；
    維持不變的會議在表上看不出來，照舊等資料庫。"""
    import macro_backup as mb
    try:
        rows = [p for p in mb.ecb() if _start() <= p[0] <= _today()]
        pts = b.use("ecb_web", why, {"r": held}, {"r": _steps(rows)})["r"]
    except mb.Unusable as e2:
        raise SourceError(f"{why}；備援 {_why(e2)}") from None
    end = (date.fromisoformat(rows[-1][0]) + timedelta(days=7)).isoformat()
    return b.done({"series": {"r": pts[-60:]}, "extra": {"last": max(last, min(_today(), end))}})


def _fetch_boe(old) -> Dict:
    got = parse_boe(_get(URL_BOE, 500_000, params={"csv.x": "yes", "Datefrom": f"01/Jan/{_start()[:4]}", "Dateto": "now", "SeriesCodes": "IUDBEDR", "CSVF": "TN",
                                                   "UsingCodes": "Y", "VPD": "Y", "VFD": "N"}))
    return _rate(old, got, max(d for d, _v in got))


def _fetch_boj(old) -> Dict:
    """首頁只有現行目標：每天記一次，值變了就多一筆；建檔以前的利率不知道，不回填。"""
    v, was = parse_boj(_get(URL_BOJ, 500_000).decode("utf-8", "replace")), ((old or {}).get("series") or {}).get("r") or []
    return {"series": {"r": was if was and was[-1][1] == v else (was + [[_today(), v]])[-60:]}, "extra": {"last": _today()}}


def parse_lpr_list(text: str) -> List[Tuple[str, str]]:
    out = [(f"{y}-{int(m):02d}-{int(d):02d}", u) for u, y, m, d in
           re.findall(r'href="([^"]+)"[^>]*>\s*(\d{4})年(\d{1,2})月(\d{1,2})日全国银行间同业拆借中心受权公布贷款市场报价利率', text)]
    if not out:
        raise SourceError("LPR 公告清單格式不符")
    return sorted(set(out))


def parse_lpr(text: str) -> Tuple[float, float]:
    t = html.unescape(re.sub(r"<[^>]+>|\s+", "", text))
    m = re.search(r"1年期LPR为(\d+(?:\.\d+)?)%[，,]5年期以上LPR为(\d+(?:\.\d+)?)%", t)
    if not m:
        raise SourceError("LPR 公告內文格式不符")
    return float(m[1]), float(m[2])


def _fetch_lpr(old) -> Dict:
    """清單 → 只抓還沒有的公告；第一次補最近 6 次，一次最多 6 頁。"""
    from urllib.parse import urljoin
    was = {r[0]: r for r in ((old or {}).get("series") or {}).get("r") or []}
    todo = [x for x in parse_lpr_list(_get(URL_LPR, 500_000).decode("utf-8", "replace"))[-6:] if x[0] not in was]
    for d, u in todo:
        a, b = parse_lpr(_get(urljoin(URL_LPR, u), 500_000).decode("utf-8", "replace"))
        was[d] = [d, a, b]
    return {"series": {"r": [was[d] for d in sorted(was)][-KEEP:]}, "extra": {"last": max(was)}}


def _asof(pts: List[list], d: str) -> Optional[float]:
    v = [x[1] for x in pts if x[0] <= d]
    return v[-1] if v else None


def cb_actual(key: str, d: str, now: Optional[str] = None) -> Tuple[Optional[float], Optional[float]]:
    """(前值, 這次決議後的利率)。歐洲央行的新利率約一週後生效，官方資料庫到那時才看得到。"""
    r = rec(CB_DATES[key]["src"])
    pts, last = (r.get("series") or {}).get("r") or [], (r.get("extra") or {}).get("last") or ""
    if not pts:
        return None, None
    lag = 7 if key == "ecb" else 1
    eff = (date.fromisoformat(d) + timedelta(days=lag)).isoformat()
    prev = _asof(pts, (date.fromisoformat(d) - timedelta(days=1)).isoformat()) if d <= last else pts[-1][1]
    later = [x for x in CB_DATES[key]["days"] if x > d]
    if last < eff:
        return prev, None
    act = _asof(pts, eff)
    if act is None and key == "boj" and (not later or pts[0][0] <= later[0]):
        act = pts[0][1]                                      # 建檔時的現行目標就是最近一次會議決定的
    return prev, act


def ev_cb(lo: str, hi: str) -> List[Dict]:
    out = []
    for key, c in CB_DATES.items():
        meet, bk = {"name": c["name"], "url": c["url"], "as_of": iso(rec(c["src"]).get("at"))}, ((rec(c["src"]).get("extra") or {}).get("bk") or {}).get("r")
        for d in c["days"]:
            if not lo <= d <= hi:
                continue
            td, tt = cr.local_to_tpe(d, c["t"], c["tz"]) if c["t"] else (d, None)
            prev, act = cb_actual(key, d)
            src = meet
            if bk and act is not None and (date.fromisoformat(d) + timedelta(days=14)).isoformat() >= bk["since"]:      # 這次的實際值是備援給的（約一週後生效）
                import macro_backup as mb
                src = {**meet, "name": mb.label(bk)["name"], "url": mb.label(bk)["url"]}
            out.append(event(f"{c['hist']}:{td}", td, "cb", c["title"], src, country=c["cty"], time=tt, tz_note=c["tzn"], imp=c["imp"], unit="%", digits=2, prev=prev,
                             actual=act, hist_key=c["hist"], stale=stale(c["src"]),
                             detail={"kind": "decision", "what": c["what"], **({"after_meeting": True} if not c["t"] else {}),
                                     **({"note": "新利率約一週後生效，官方資料庫更新後才顯示實際值"} if key == "ecb" and act is None else {})}))
    r = rec("cb_lpr")
    pts = (r.get("series") or {}).get("r") or []
    done = {x[0]: (x, pts[i - 1] if i else None) for i, x in enumerate(pts)}
    src = {"name": "中國人民銀行 LPR 公告", "url": URL_LPR, "as_of": iso(r.get("at"))}
    days = set(done)
    for y, m in cr._months(lo, hi):
        x = cr.roll(date(y, m, 20), set()).isoformat()
        if not any(q[:7] == x[:7] for q in done):
            days.add(x)
    for d in sorted(days):
        if not lo <= d <= hi:
            continue
        x, pv = done.get(d) or (None, pts[-1] if pts else None)
        out.append(event(f"cn_lpr:{d}", d, "cb", "中國貸款市場報價利率（LPR）", src, country="CN", time="09:00", tz_note="09:00 北京", imp=2, unit="%", digits=2,
                         prev=pv[1] if pv else None, actual=x[1] if x else None, hist_key="cn_lpr", stale=stale("cb_lpr"),
                         detail={"kind": "decision", "what": "1 年期影響企業貸款、5 年期以上影響房貸；反映中國貨幣政策鬆緊", "basis": "1 年期",
                                 "y5": x[2] if x else None, "prev_y5": pv[2] if pv else None,
                                 **({} if x else {"rule": "每月 20 日公布，遇假日順延；中國的連假要以官方公告為準"})}))
    return out


def _cb_pending(key: str):
    """決議當天到拿到結果為止，每 30 分鐘看一次。"""
    def f(r, now):
        if now.timestamp() - (r.get("t") or 0) < 1800:
            return False
        t = now.strftime("%Y-%m-%d")
        lo = (now - timedelta(days=10)).strftime("%Y-%m-%d")
        return any(lo <= d <= t and cb_actual(key, d)[1] is None for d in CB_DATES[key]["days"])
    return f


def _lpr_pending(r, now):
    d = cr.roll(date(now.year, now.month, 20), set()).isoformat()
    last = (r.get("extra") or {}).get("last") or ""
    return last[:7] < d[:7] and now.strftime("%Y-%m-%dT%H:%M") >= f"{d}T09:05" and now.timestamp() - (r.get("t") or 0) >= 1800


def dates_running_out(now: Optional[datetime] = None) -> List[str]:
    """登錄的會議日程快用完：回提醒文字（給站主）。"""
    lim = ((now or datetime.now(_TPE)) + timedelta(days=90)).strftime("%Y-%m-%d")
    return [f"{c['title']}的日程只登錄到 {c['days'][-1]}，請補登下一年度" for c in CB_DATES.values() if c["days"][-1] < lim]


# ── 歷史 ────────────────────────────────────────────────────────────────
_CB_HIST = {"ecb_rate": ("cb_ecb", "歐洲央行存款機制利率"), "boj_rate": ("cb_boj", "日本央行政策利率目標"), "boe_rate": ("cb_boe", "英國央行銀行利率"),
            "cn_lpr": ("cb_lpr", "中國 LPR（1 年期）")}


def has_history(key: str) -> bool:
    return key in _FROM or key in _CB_HIST


def history(key: str) -> Optional[Dict]:
    from calendar_sources import IND, _src
    if key in _CB_HIST:
        s, title = _CB_HIST[key]
        src, bk = _src(s), ((rec(s).get("extra") or {}).get("bk") or {}).get("r")
        if bk:
            import macro_backup as mb
            src = _src(s, mb.label(bk)["name"], mb.label(bk)["url"])
        return {"key": key, "title": title, "unit": "%", "digits": 2, "freq": "S", "source": src, **({"source_from": {"since": bk["since"], "before": _src(s)["name"]}} if bk else {}), "as_of": src["as_of"], "stale": stale(s), "what": None,
                "points": [{"period": x[0], "value": x[1], "released_at": None} for x in (rec(s).get("series") or {}).get("r") or []]}
    s = _FROM.get(key)
    if not s or s.startswith("macro:"):
        return None
    t, unit, dg, freq, *_r, what = IND[key]
    rel = {(r["k"], r["p"]): r["d"] for r in sorted(_sched({key}), key=lambda r: r["d"], reverse=True) if r.get("p")}      # 同一期取第一次公布日
    bk = backup_of(key)
    src = _src(s, bk["name"], bk["url"]) if bk else _src(s)
    return {"key": key, "title": t, "unit": unit, "digits": dg, "freq": freq, "source": src, **({"source_from": {"since": bk["since"], "before": _src(s)["name"]}} if bk else {}), "as_of": src["as_of"], "stale": stale(s), "what": what,
            "points": [{"period": p[0], "value": p[1], "released_at": rel.get((key, p[0]))} for p in points(key)]}


# ── 登錄 ────────────────────────────────────────────────────────────────
_STAT, _BEA = "https://www.stat.gov.tw/News_NoticeCalendar.aspx?n=3717", "https://www.bea.gov/news/schedule"
SOURCES: Dict[str, Dict] = {
    "tw_sched": {"name": "預告統計資料發布時間表", "url": _STAT, "cats": ("macro",), "fetch": _fetch_tw_sched, "events": ev_tw, "at": ("07:20", "15:25"), "weekday": True,
                 "part_retry": False, "max_age_h": 80, "min_rows": 60, "shrink": True, "item": "cal_tw_sched", "sid": "stat_sched"},
    "tw_stat": {"name": "主計總處總體統計資料庫", "url": "https://nstatdb.dgbas.gov.tw/", "cats": ("macro",), "fetch": _fetch_tw_stat, "at": ("08:10",), "weekday": True,
                "extra_due": _pending("tw_stat"), "max_age_h": 80, "item": "cal_tw_stat", "sid": "nstatdb"},
    "tw_fxr": {"name": "中央銀行外匯存底", "url": "https://data.gov.tw/dataset/6025", "cats": ("macro",), "at": ("08:20",), "weekday": True, "extra_due": _pending("tw_fxr"),
               "fetch": _fetch_fxr, "max_age_h": 80, "item": "cal_tw_fxr", "sid": "cbc_fxr"},
    "tw_pmi": {"name": "國發會臺灣採購經理人指數", "url": "https://data.gov.tw/dataset/6100", "cats": ("macro",), "at": ("08:25",), "weekday": True, "extra_due": _pending("tw_pmi"),
               "fetch": lambda old: _one(old, "tw_pmi", parse_pmi(_get(URL_PMI, 200_000))), "max_age_h": 80},
    "us_sched": {"name": "美國商務部公布日程", "url": _BEA, "cats": ("macro",), "fetch": _fetch_us_sched, "events": ev_us, "at": ("07:30",), "weekday": True, "max_age_h": 80,
                 "min_rows": 40, "shrink": True, "item": "cal_us_sched", "sid": "us_sched"},
    "us_bls": {"name": "美國勞工統計局", "url": "https://www.bls.gov/data/", "cats": ("macro",), "fetch": _fetch_us_bls, "every": 7 * 86400,
               "extra_due": _pending("us_bls", 1800), "part_retry": False, "max_age_h": 24 * 9},
    "us_bea": {"name": "美國經濟分析局 NIPA", "url": "https://www.bea.gov/data", "cats": ("macro",), "fetch": _fetch_us_bea, "every": 14 * 86400,
               "extra_due": _pending("us_bea", 1800), "part_retry": False, "max_age_h": 24 * 16, "item": "cal_us_bea", "sid": "bea"},
    "us_fred_more": {"name": "聯準銀行 FRED 資料庫", "url": "https://fred.stlouisfed.org/", "cats": ("macro",), "fetch": _fetch_us_fred_more, "every": 12 * 3600,
                     "extra_due": _pending("us_fred_more"), "max_age_h": 40, "persist": _keep_direct, "configured": lambda: bool(_fred_key()),
                     "off_note": "尚未設定 FRED 金鑰"},
    "us_umich": {"name": "密西根大學消費者調查", "url": URL_UMICH, "cats": ("macro",), "fetch": _fetch_umich, "events": ev_umich, "at": ("08:35",), "weekday": True, "max_age_h": 24 * 5,
                 "note": "只列公布時間，不列數值"},
    "fed_cal": {"name": "聯準會行事曆", "url": "https://www.federalreserve.gov/newsevents/calendar.htm", "cats": ("cb",), "fetch": _fetch_fed_cal, "events": ev_fed,
                "at": ("07:40",), "weekday": True, "max_age_h": 24 * 5, "item": "cal_fed", "sid": "fed_json"},
    "cb_ecb": {"name": "歐洲央行", "url": "https://data.ecb.europa.eu/", "cats": ("cb",), "fetch": _fetch_ecb, "events": ev_cb, "at": ("08:45",), "weekday": True,
               "extra_due": _cb_pending("ecb"), "max_age_h": 24 * 5, "item": "cal_ecb", "sid": "ecb"},
    "cb_boj": {"name": "日本央行", "url": URL_BOJ, "cats": ("cb",), "fetch": _fetch_boj, "at": ("08:50", "16:40"), "weekday": True, "extra_due": _cb_pending("boj"),
               "max_age_h": 24 * 5, "item": "cal_boj", "sid": "boj"},
    "cb_boe": {"name": "英國央行", "url": "https://www.bankofengland.co.uk/boeapps/database/", "cats": ("cb",), "fetch": _fetch_boe, "at": ("08:55",), "weekday": True,
               "extra_due": _cb_pending("boe"), "max_age_h": 24 * 5, "item": "cal_boe", "sid": "boe"},
    "cb_lpr": {"name": "中國人民銀行", "url": URL_LPR, "cats": ("cb",), "fetch": _fetch_lpr, "at": ("09:35",), "weekday": True, "extra_due": _lpr_pending, "max_age_h": 24 * 5, "item": "cal_lpr", "sid": "pboc"},
}
