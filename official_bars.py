"""官方每日收盤行情存檔（2026-12-28，決策 UI-1228-OFFICIAL-BARS）：給會員看的個股歷史價。

存的是交易所公布的原始成交價（未還原），不是研究級來源。只供畫面顯示：掃描、選股、評分、風控、回測、結算都不可讀這張表
（tests/test_official_bars_1228.py 會擋）。

來源
- 每天：stock_universe 收盤後下載的證交所 STOCK_DAY_ALL、櫃買 tpex_mainboard_quotes，同一份回應順手存，不另外連線。
  用 MIS 報價補出來的上市清單不是官方收盤行情，不存。
- 回補：排程 official_bars_backfill 每晚少量補過去的日子，只補沒有的，不覆蓋每天存下的。
  上市用證交所每日收盤行情 MI_INDEX（指定日期）。上櫃預設不送請求：docs/research/F22_TPEX_CLOUDFLARE_20261117.md 記錄
  櫃買網站的歷史抓取已暫停、要站主本人確認才能恢復；確認後設 OFFICIAL_BARS_OTC_BACKFILL=on。
  OFFICIAL_BARS_BACKFILL=off 可關掉整個回補。

儲存：official_daily_bars 每市場每日一列。代號依雜湊分成 8 欄各自壓縮，查一檔只讀其中一欄。
每行「代號 收盤 開-收 高-收 低-收 參考價-收 成交股數」，價格單位 0.01 元，沒有成交價的欄位是「-」；
參考價＝官方漲跌算回去的比較基準，「x」＝官方標示不比價（除權息、減資等），「?」＝來源沒有給。
"""
import csv
import hashlib
import io
import json
import logging
import os
import re
import threading
import time
import zlib
from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Dict, Iterable, List, NamedTuple, Optional, Set, Tuple

logger = logging.getLogger(__name__)
_TPE = timezone(timedelta(hours=8))
MARKETS = ("TSE", "OTC")
BUCKETS = 8
MIN_ROWS = {"TSE": 900, "OTC": 600}       # 2026-11-13 官方檔：上市約 1,390 檔、上櫃 1,000 檔以上；低於這個數＝回應不完整
NEAR_RATIO = 0.85                         # 比最近一天少一成五以上，也當成不完整
BAD_RATIO = 0.01                          # 價格自相矛盾的列超過這個比例，整份不存
_WARRANT = re.compile(r"^(0[3-8]|7)\d{4}[0-9A-Z]?$")      # 權證、牛熊證
_CODE = re.compile(r"^\d{4,6}[A-Z]?$")

REF_X, REF_UNKNOWN = "x", "?"


class Bar(NamedTuple):
    open: Optional[float]
    high: Optional[float]
    low: Optional[float]
    close: Optional[float]
    volume: Optional[int]                 # 股
    ref: object                           # 參考價（元）｜"x"｜None


class FormatChanged(ValueError):
    """官方回應的欄位、標題或日期和預期不同：不猜，整份不存。"""


class NoData(Exception):
    """官方明確表示那一天沒有資料。"""


def _now() -> datetime:
    return datetime.now(_TPE)


# ───────── 解析 ─────────
_BLANK = {"", "-", "--", "---", "----"}


def _cents(v) -> Optional[int]:
    """官方價格 → 0.01 元的整數。沒有成交（空白、--、0）回 None；認不得的丟 ValueError。"""
    s = str("" if v is None else v).replace(",", "").strip()
    if s in _BLANK:
        return None
    x = float(s) * 100
    if x == 0:
        return None
    if x < 0 or x > 1e9 or abs(x - round(x)) > 1e-6:
        raise ValueError(s)
    return int(round(x))


def _shares(v) -> int:
    x = float(str(v).replace(",", "").strip())
    if x < 0 or x != int(x):
        raise ValueError(v)
    return int(x)


def _ref(close: Optional[int], change) -> object:
    """漲跌 → 參考價。官方標「X」或文字（除息、除權…）＝不比價；空白＝來源沒有給。"""
    s = re.sub(r"<[^>]+>", "", str("" if change is None else change)).replace(",", "").replace(" ", "")
    if close is None or s in _BLANK:
        return None
    try:
        return close - int(round(float(s) * 100))
    except ValueError:
        return REF_X


def _rows(recs: Iterable[Tuple]) -> Dict[str, Tuple]:
    """[(代號, 開, 高, 低, 收, 股數, 漲跌)] → {代號: (收, 開, 高, 低, 參考價, 股數)}；自相矛盾的列不收，太多就整份不收。"""
    out: Dict[str, Tuple] = {}
    bad = n = 0
    for code, o, h, l, c, v, chg in recs:
        code = str(code or "").strip()
        if not _CODE.match(code) or _WARRANT.match(code):
            continue
        n += 1
        if code in out:
            raise FormatChanged(f"代號重複：{code}")
        try:
            o, h, l, c = _cents(o), _cents(h), _cents(l), _cents(c)
            px = [x for x in (o, h, l, c) if x is not None]
            # 證交所每日報表對「當天沒有成交」的股票，價格和成交量都留空（回補用的那一支則寫 0）。12/28 上市 1405 檔有 16 檔是這樣，
            # 原本當成錯誤，超過 1% 整份不存。有價格卻沒有成交量的才是錯誤
            v = 0 if not px and str("" if v is None else v).strip() in _BLANK else _shares(v)
            if px and (len(px) != 4 or h != max(px) or l != min(px)):
                raise ValueError("ohlc")
        except (ValueError, TypeError):
            bad += 1
            continue
        out[code] = (c, o, h, l, _ref(c, chg), v)
    if bad > max(3, n * BAD_RATIO):
        raise FormatChanged(f"{n} 檔裡有 {bad} 檔價格或成交量不合理")
    return out


_OPENAPI = {"TSE": ("Code", "OpeningPrice", "HighestPrice", "LowestPrice", "ClosingPrice", "TradeVolume", "Change"),
            "OTC": ("SecuritiesCompanyCode", "Open", "High", "Low", "Close", "TradingShares", "Change")}


def _one_day(dates: List[Optional[str]]) -> str:
    """整份資料的日期：99% 以上的列要是同一天；其餘的列由呼叫端丟掉。"""
    n = Counter(dates)
    day = max(set(dates), key=n.__getitem__) if dates else None
    if not day or n[day] < len(dates) * 0.99:
        raise FormatChanged("資料日期不明或不只一天")
    return day


def parse_openapi(market: str, rows) -> Tuple[str, Dict[str, Tuple]]:
    from stock_universe import _parse_roc_date
    keys = _OPENAPI[market]
    if not isinstance(rows, list) or not rows or not all(isinstance(r, dict) for r in rows):
        raise FormatChanged("不是清單")
    lack = [k for k in (*keys, "Date") if k not in rows[0]]
    if lack:
        raise FormatChanged(f"缺少欄位 {lack}")
    dates = [_parse_roc_date(r.get("Date")) for r in rows]
    day = _one_day(dates)
    return day, _rows(tuple(r.get(k) for k in keys) for r, d in zip(rows, dates) if d == day)


_TWSE_COLS = ("證券代號", "開盤價", "最高價", "最低價", "收盤價", "成交股數")


def _table(fields, data, cols, change) -> Dict[str, Tuple]:
    """官方表格：欄名要完全相同，每列寬度要等於欄位數。change(row, 欄名→位置) 取漲跌。"""
    f = [re.sub(r"<br\s*/?>", "", str(x)).strip() for x in fields or []]
    lack = [c for c in cols if f.count(c) != 1]
    if lack:
        raise FormatChanged(f"缺少欄位 {lack}")
    if any(len(r) != len(f) for r in data or []):
        raise FormatChanged("資料列寬度和欄位數不同")
    ix = {n: i for i, n in enumerate(f)}
    return _rows((*(r[ix[c]] for c in cols), change(r, ix)) for r in data or [])


def _twse_change(r, ix):
    if "漲跌價差" not in ix:
        return None
    if "漲跌(+/-)" not in ix:
        return r[ix["漲跌價差"]]
    sign = re.sub(r"<[^>]+>|&nbsp;", "", str(r[ix["漲跌(+/-)"]])).strip().upper()
    diff = str(r[ix["漲跌價差"]]).strip()
    return "X" if sign.startswith("X") else f"-{diff}" if sign == "-" else diff if sign in ("+", "") else None


def _iso8(v) -> str:
    s = str(v or "").strip()
    if not re.fullmatch(r"20\d{6}", s):
        raise FormatChanged("資料日期不明")
    return f"{s[:4]}-{s[4:6]}-{s[6:]}"


def parse_twse_report(d: dict) -> Tuple[str, Dict[str, Tuple]]:
    """證交所 STOCK_DAY_ALL 報表 JSON（stat、date、fields、data）。"""
    if not isinstance(d, dict) or d.get("stat") != "OK":
        raise NoData(str((d or {}).get("stat") if isinstance(d, dict) else "")[:40])
    return _iso8(d.get("date")), _table(d.get("fields"), d.get("data"), _TWSE_COLS, _twse_change)


def parse_twse_csv(text: str) -> Tuple[str, Dict[str, Tuple]]:
    from stock_universe import _parse_roc_date
    rows = [r for r in csv.reader(io.StringIO(text)) if r]
    if len(rows) < 2 or "日期" not in [x.strip() for x in rows[0]]:
        raise FormatChanged("CSV 表頭不符")
    hdr = [x.strip() for x in rows[0]]
    body = [r for r in rows[1:] if len(r) >= len(hdr)]
    body = [r[:len(hdr)] for r in body]
    dates = [_parse_roc_date(r[hdr.index("日期")]) for r in body]
    day = _one_day(dates)
    return day, _table(hdr, [r for r, d in zip(body, dates) if d == day], _TWSE_COLS, _twse_change)


def parse_mi_index(d: dict, want: str) -> Dict[str, Tuple]:
    """證交所每日收盤行情（指定日期，type=ALLBUT0999）：表名、表名裡的日期、回應日期、欄名都要對。"""
    if not isinstance(d, dict):
        raise FormatChanged("不是 JSON 物件")
    stat = str(d.get("stat") or "")
    if stat != "OK":
        if "沒有符合條件" in stat:
            raise NoData(stat[:40])
        raise FormatChanged(f"stat={stat[:40]}")
    if _iso8(d.get("date")) != want:
        raise FormatChanged("回應日期和指定日期不同")
    y, m, dd = want.split("-")
    title = f"{int(y) - 1911:03d}年{m}月{dd}日每日收盤行情"
    hit = [t for t in d.get("tables") or [] if isinstance(t, dict) and str(t.get("title") or "").replace(" ", "").startswith(title)]
    if len(hit) != 1:
        raise FormatChanged("找不到那一天的每日收盤行情表")
    return _table(hit[0].get("fields"), hit[0].get("data"), _TWSE_COLS, _twse_change)


_TPEX_COLS = ("代號", "開盤", "最高", "最低", "收盤", "成交股數")
_TPEX_TITLE = "上櫃股票每日收盤行情(不含定價)"


def parse_tpex_day(d: dict, want: str) -> Dict[str, Tuple]:
    """櫃買上櫃股票每日收盤行情（指定日期）：標題完全相同、表格日期＝指定日期、總筆數相符。"""
    if not isinstance(d, dict) or str(d.get("stat") or "").lower() != "ok":
        raise FormatChanged(f"stat={str((d or {}).get('stat') if isinstance(d, dict) else '')[:40]}")
    if d.get("date") and _iso8(d["date"]) != want:
        raise FormatChanged("回應日期和指定日期不同")
    hit = [t for t in d.get("tables") or [] if isinstance(t, dict) and str(t.get("title") or "").strip() == _TPEX_TITLE]
    if len(hit) != 1:
        raise FormatChanged("找不到上櫃股票每日收盤行情表")
    t = hit[0]
    data = t.get("data") or []
    if not data:
        raise NoData("0 列")
    y, m, dd = want.split("-")
    if str(t.get("date") or "").strip() != f"{int(y) - 1911}/{m}/{dd}":
        raise FormatChanged("表格日期和指定日期不同")
    if t.get("totalCount") is not None and t["totalCount"] != len(data):
        raise FormatChanged("總筆數和實際列數不同")
    return _table(t.get("fields"), data, _TPEX_COLS, lambda r, ix: r[ix["漲跌"]] if "漲跌" in ix else None)


# ───────── 儲存 ─────────
_ready = False
_lock = threading.Lock()
_COLS = [f"b{i}" for i in range(BUCKETS)]


def _ensure() -> None:
    global _ready
    if _ready:
        return
    from state_store import USE_PG, store
    blob = "BYTEA" if USE_PG else "BLOB"
    with _lock:
        if not _ready:
            with store._conn() as c:
                c.execute("CREATE TABLE IF NOT EXISTS official_daily_bars (market TEXT NOT NULL, bar_date TEXT NOT NULL, "
                          "n INTEGER NOT NULL, source TEXT NOT NULL, first_at TEXT NOT NULL, updated_at TEXT NOT NULL, sha TEXT NOT NULL, "
                          + ", ".join(f"{b} {blob} NOT NULL" for b in _COLS) + ", PRIMARY KEY (market, bar_date))")
            _ready = True


def _bucket(code: str) -> int:
    return zlib.crc32(code.encode()) % BUCKETS


def _pack(rows: Dict[str, Tuple]) -> Tuple[List[bytes], str]:
    parts: List[List[str]] = [[] for _ in range(BUCKETS)]
    for code in sorted(rows):
        c, o, h, l, ref, v = rows[code]
        px = f"{c} {o - c} {h - c} {l - c}" if c is not None else "- - - -"
        r = REF_X if ref == REF_X else REF_UNKNOWN if ref is None else ref - c
        parts[_bucket(code)].append(f"{code} {px} {r} {v}")
    texts = ["\n".join(p).encode() for p in parts]
    return [zlib.compress(t, 9) for t in texts], hashlib.sha256(b"\0".join(texts)).hexdigest()[:32]


def _unpack(line: str) -> Bar:
    c, o, h, l, r, v = line.split(" ")[1:]
    if c == "-":
        return Bar(None, None, None, None, int(v), None)
    c = int(c)
    return Bar((c + int(o)) / 100, (c + int(h)) / 100, (c + int(l)) / 100, c / 100, int(v),
               REF_X if r == REF_X else None if r == REF_UNKNOWN else (c + int(r)) / 100)


def save(market: str, day: str, rows: Dict[str, Tuple], source: str, only_missing: bool = False) -> str:
    """檢查後存一個市場的一天。回傳 saved／updated／same／exists／rejected:原因。"""
    from freshness import is_trading_day
    now = _now()
    d = datetime.strptime(day, "%Y-%m-%d").replace(hour=12, tzinfo=_TPE)
    if day > now.strftime("%Y-%m-%d") or (day == now.strftime("%Y-%m-%d") and (now.hour, now.minute) < (13, 30)):
        return "rejected:資料日期還沒收盤"
    if not is_trading_day(d):
        return "rejected:資料日期不是交易日"
    n = len(rows)
    priced = sum(1 for r in rows.values() if r[0] is not None)
    if priced < MIN_ROWS[market]:
        return f"rejected:只有 {priced} 檔有價格"
    _ensure()
    from state_store import store
    blobs, sha = _pack(rows)
    at = now.isoformat(timespec="seconds")
    with store._conn() as c:
        old = c.execute("SELECT n, sha FROM official_daily_bars WHERE market=? AND bar_date=?", (market, day)).fetchone()
        if old:
            if only_missing:
                return "exists"
            if old["sha"] == sha:
                return "same"
            if n < old["n"]:
                return f"rejected:筆數 {n} 少於已存的 {old['n']}"
        else:
            near = c.execute("SELECT n FROM official_daily_bars WHERE market=? AND bar_date<? ORDER BY bar_date DESC LIMIT 1", (market, day)).fetchone() \
                or c.execute("SELECT n FROM official_daily_bars WHERE market=? AND bar_date>? ORDER BY bar_date LIMIT 1", (market, day)).fetchone()
            if near and n < near["n"] * NEAR_RATIO:
                return f"rejected:筆數 {n} 明顯少於相鄰日的 {near['n']}"
        dup = c.execute("SELECT bar_date FROM official_daily_bars WHERE market=? AND sha=? AND bar_date<>?", (market, sha, day)).fetchone()
        if dup:
            return f"rejected:內容和 {str(dup['bar_date'])[:10]} 完全相同"
        c.execute(f"INSERT INTO official_daily_bars (market, bar_date, n, source, first_at, updated_at, sha, {', '.join(_COLS)}) "
                  f"VALUES ({', '.join('?' * (7 + BUCKETS))}) ON CONFLICT (market, bar_date) DO UPDATE SET n=EXCLUDED.n, source=EXCLUDED.source, "
                  "updated_at=EXCLUDED.updated_at, sha=EXCLUDED.sha, " + ", ".join(f"{b}=EXCLUDED.{b}" for b in _COLS),
                  (market, day, n, source, at, at, sha, *blobs))
    return "updated" if old else "saved"


_warned: Dict[str, str] = {}


def _warn(key: str, why: str) -> None:
    """同一種問題一天只記一次警告。"""
    day = _now().strftime("%Y-%m-%d")
    if _warned.get(key) != day:
        _warned[key] = day
        logger.warning(f"official_bars: {key} 這次不存：{why}")


def record(market: str, source: str, payload) -> Optional[str]:
    """收盤後流程拿到官方全市場回應時呼叫（stock_universe）。只寫不讀，任何失敗都不影響呼叫端。"""
    try:
        parse = {"openapi": lambda p: parse_openapi(market, p), "report": parse_twse_report, "csv": parse_twse_csv}[source]
        day, rows = parse(payload)
        name = {"openapi": "twse_openapi" if market == "TSE" else "tpex_openapi"}.get(source, "twse_report")
        got = save(market, day, rows, name)
        if got.startswith("rejected"):
            _warn(f"{market} {source}", got[9:])
        elif got in ("saved", "updated"):
            logger.info(f"official_bars: {market} {day} {got}（{len(rows)} 檔，{name}）")
        return got
    except Exception as e:
        _warn(f"{market} {source}", f"{type(e).__name__}: {str(e)[:120]}")
        return None


# ───────── 讀取（只給畫面用） ─────────
def load(codes_by_market: Dict[str, List[str]], since: str) -> Tuple[Dict[str, Dict[str, Dict[str, Bar]]], Dict[str, Set[str]]]:
    """({市場: {代號: {日期: Bar}}}, {市場: 有存檔的日期})。一句 SQL，只取用得到的欄。"""
    want: Dict[str, Dict[int, List[str]]] = {}
    for market, codes in codes_by_market.items():
        for code in dict.fromkeys(codes) if market in MARKETS else ():
            want.setdefault(market, {}).setdefault(_bucket(code), []).append(code)
    out: Dict[str, Dict[str, Dict[str, Bar]]] = {m: {} for m in want}
    days: Dict[str, Set[str]] = {m: set() for m in want}
    if not want:
        return out, days
    _ensure()
    from state_store import store
    cols = sorted({b for w in want.values() for b in w})
    with store._conn() as c:
        rows = c.execute(f"SELECT market, bar_date, {', '.join(_COLS[b] for b in cols)} FROM official_daily_bars "
                         f"WHERE market IN ({','.join('?' * len(want))}) AND bar_date>=?", (*want, since)).fetchall()
    for r in rows:
        m, d = r["market"], str(r["bar_date"])[:10]
        days[m].add(d)
        for b, cs in want[m].items():
            text = "\n" + zlib.decompress(bytes(r[_COLS[b]])).decode() + "\n"
            for code in cs:
                i = text.find(f"\n{code} ")
                if i >= 0:
                    out[m].setdefault(code, {})[d] = _unpack(text[i + 1:text.index("\n", i + 1)])
    return out, days


def latest_days() -> Dict[str, str]:
    """各市場存檔裡最新的一天。"""
    _ensure()
    from state_store import store
    with store._conn() as c:
        return {r["market"]: str(r["d"])[:10] for r in c.execute("SELECT market, MAX(bar_date) AS d FROM official_daily_bars GROUP BY market").fetchall()}


def day_rows(market: str, day: str) -> Dict[str, Bar]:
    """某市場某一天存下來的全部個股；沒有存檔回空。"""
    _ensure()
    from state_store import store
    with store._conn() as c:
        r = c.execute(f"SELECT {', '.join(_COLS)} FROM official_daily_bars WHERE market=? AND bar_date=?", (market, day)).fetchone()
    return {ln.split(" ", 1)[0]: _unpack(ln) for b in _COLS for ln in zlib.decompress(bytes(r[b])).decode().split("\n") if ln} if r else {}


def breaks(axis: List[str], bars: Dict[str, Bar], days: Set[str]) -> Dict[str, Optional[bool]]:
    """{日期: 這一天的官方參考價是否和前一天收盤不同}。True＝價格在這天不能直接和前一天比（除權息、減資、分割等）；
    None＝無法判斷（前一天沒有存檔、沒有成交，或來源沒給漲跌）。"""
    out: Dict[str, Optional[bool]] = {}
    for prev, d in zip(axis, axis[1:]):
        a, b = bars.get(prev), bars.get(d)
        if d in days and prev in days and b is not None and b.close is None:
            out[d] = False if b.volume == 0 else None             # 沒有成交，價格沒有變；成交後再比
        elif b is not None and b.ref == REF_X:
            out[d] = True
        elif a is None or b is None or a.close is None or b.ref is None:
            out[d] = None
        else:
            out[d] = abs(b.ref - a.close) > 0.0049
    return out


# ───────── 回補 ─────────
META = "official_bars_backfill"
GOAL = 250                                # 交易日；由近到遠，前 60 天會先補完
NIGHT_MAX = 40
GAP_S = 20
FAIL_STOP = 2
SKIP_AFTER = 2                            # 同一天在不同晚上失敗這麼多次就不再試
UA = {"User-Agent": "Mozilla/5.0 (compatible; TaiwanSignal/1.0)", "Accept": "application/json"}
MI_INDEX = "https://www.twse.com.tw/rwd/zh/afterTrading/MI_INDEX?date={d}&type=ALLBUT0999&response=json"
TPEX_DAY = "https://www.tpex.org.tw/www/zh-tw/afterTrading/otc?date={d}&type=EW&response=json"
_CHALLENGE = re.compile(rb"cf-chl|challenge-platform|Just a moment|SECURITY REASONS|captcha", re.I)


class Blocked(Exception):
    """對方拒絕或要求驗證：當晚停手，不換主機、不換身分。"""


def _env_on(name: str, default: str) -> bool:
    return (os.getenv(name) or default).strip().lower() in ("1", "on", "true", "yes")


def backfill_markets() -> List[str]:
    if not _env_on("OFFICIAL_BARS_BACKFILL", "on"):
        return []
    return ["TSE"] + (["OTC"] if _env_on("OFFICIAL_BARS_OTC_BACKFILL", "off") else [])


def _fetch(url: str) -> dict:
    """一次只送一個請求；連線失敗會登記冷卻，不換主機再試。"""
    import requests
    import twse_http
    www = bool(twse_http.alt_url(url))
    try:
        r = requests.get(url, headers=UA, timeout=(8, 40), allow_redirects=False)
    except requests.RequestException as e:
        if www:
            twse_http.mark_down(type(e).__name__)
        raise
    body = r.content or b""
    if r.status_code in (301, 302, 303, 307, 308, 401, 403, 429) or r.headers.get("cf-mitigated") or _CHALLENGE.search(body[:6000]):
        raise Blocked(f"HTTP {r.status_code}")
    if r.status_code != 200:
        if www:
            twse_http.mark_down(f"HTTP {r.status_code}")
        raise requests.HTTPError(f"HTTP {r.status_code}")
    return json.loads(body.decode("utf-8-sig"))


def _stored_days() -> Dict[str, Set[str]]:
    _ensure()
    from state_store import store
    out: Dict[str, Set[str]] = {m: set() for m in MARKETS}
    with store._conn() as c:
        for r in c.execute("SELECT market, bar_date FROM official_daily_bars").fetchall():
            out.setdefault(r["market"], set()).add(str(r["bar_date"])[:10])
    return out


def _next_target(markets: List[str], stored: Dict[str, Set[str]], skip: Dict[str, int], tried: List[str]) -> Optional[Tuple[str, str]]:
    from freshness import is_trading_day
    d, seen = _now().replace(hour=12, minute=0, second=0, microsecond=0), 0
    while seen < GOAL:
        d -= timedelta(days=1)
        if not is_trading_day(d):
            continue
        seen += 1
        day = d.strftime("%Y-%m-%d")
        for m in markets:
            k = f"{m}|{day}"
            if day not in stored.get(m, ()) and skip.get(k, 0) < SKIP_AFTER and k not in tried:
                return m, day
    return None


def _note(market: str, status: str, day: Optional[str] = None, err: Optional[str] = None) -> None:
    try:
        import crawler
        crawler.note("official_hist", "twse_mi_index" if market == "TSE" else "tpex_otc_day", status, as_of=day, err=err)
    except Exception:
        pass


def backfill_step() -> Dict:
    """補一個市場的一天（最多送一個請求）。進度存在 meta，重啟後接著補；當晚次數、失敗與停手都跨重啟累計。"""
    markets = backfill_markets()
    if not markets:
        return {"state": "off"}
    from state_store import store
    st, m = store.read_meta(META)
    if st == "error":
        return {"state": "db"}
    m = m if isinstance(m, dict) else {}
    now = _now()
    night = now.strftime("%Y-%m-%d")
    if m.get("night") != night:
        m = {"night": night, "used": 0, "fails": 0, "stop": None, "tried": [], "at": m.get("at") or 0, "skip": m.get("skip") or {}, "saved": 0}
    if m["stop"] or m["used"] >= NIGHT_MAX:
        return {"state": "stopped" if m["stop"] else "quota", "why": m["stop"]}
    import twse_http
    if twse_http.www_down():
        return {"state": "cooldown"}           # 證交所主站冷卻中：回補不急，不走備用主機，等冷卻過了再說
    if 0 <= time.time() - float(m["at"] or 0) < GAP_S:
        return {"state": "gap"}
    t = _next_target(markets, _stored_days(), m["skip"], m["tried"])
    if not t:
        return {"state": "done"}
    market, day = t
    key = f"{market}|{day}"
    m.update(used=m["used"] + 1, at=time.time(), tried=m["tried"] + [key])
    if not store.set_meta(META, m):            # 次數記不下來就不送，避免超過每晚上限
        return {"state": "db"}
    status, why = "ok", None
    try:
        if market == "TSE":
            raw = _fetch(MI_INDEX.format(d=day.replace("-", "")))
            rows = parse_mi_index(raw, day)
            import sector_index
            sector_index.record_report(raw, day)       # 同一份回應裡的類股指數順手存（只供顯示；失敗不影響日線）
            del raw
        else:
            rows = parse_tpex_day(_fetch(TPEX_DAY.format(d=day.replace("-", "/"))), day)
        got = save(market, day, rows, "twse_mi_index" if market == "TSE" else "tpex_otc_day", only_missing=True)
        if got.startswith("rejected"):
            status, why = "bad", got[9:]
    except Blocked as e:
        status, why = "blocked", str(e)
    except NoData as e:
        status, why = "empty", str(e)
    except (FormatChanged, ValueError, KeyError, TypeError) as e:
        status, why = "bad", f"{type(e).__name__}: {str(e)[:100]}"
    except Exception as e:
        status, why = "error", f"{type(e).__name__}"
    if status == "ok":
        m.update(fails=0, saved=m["saved"] + 1)
        m["skip"].pop(key, None)
        logger.info(f"official_bars 回補：{market} {day} {got}（{len(rows)} 檔；今晚第 {m['used']} 次）")
    else:
        m["skip"][key] = m["skip"].get(key, 0) + (0 if status in ("blocked", "error") else 1)      # 連不上不算那一天的問題
        m["fails"] = m["fails"] + (0 if status == "empty" else 1)
        if status == "blocked" or m["fails"] >= FAIL_STOP:
            m["stop"] = f"{status}：{why}"
        _warn(f"{market} 回補", f"{day} {status} {why}")
    if status != "empty":
        _note(market, status, day if status == "ok" else None, why)
    m["skip"] = {k: v for k, v in m["skip"].items() if v}
    store.set_meta(META, m)
    if m["stop"] or m["used"] >= NIGHT_MAX:
        logger.info(f"official_bars 回補：{night} 送出 {m['used']} 次、存下 {m['saved']} 天" + (f"，提早停止（{m['stop']}）" if m["stop"] else ""))
    return {"state": status, "market": market, "day": day, "stop": m["stop"], "why": why}


def _reset_for_test() -> None:
    global _ready
    _ready = False
    _warned.clear()
