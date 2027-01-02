"""重大訊息公告：上市（證交所）＋上櫃（櫃買中心）官方每日重大訊息，存檔、分類、依自選股查詢。

★ 2026-11-30 使用者需求：自選股多一個「重大訊息公告」功能，只限自選股（例如財務長換人、可能下市）。

來源（皆為官方 OpenAPI，免金鑰）：
- 上市：https://openapi.twse.com.tw/v1/opendata/t187ap04_L
- 上櫃：https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap04_O
兩個端點都只回「最新一批」（約最近一個發言日），不是完整歷史，所以每 15 分鐘巡一次並存進資料庫
（material_news），自選股頁才看得到過去的公告。公開資訊觀測站的歷史查詢對雲端主機回「安全性考量無法
呈現」，不使用、也不繞過。

欄位注意：2026-11 實測證交所回傳的欄位名稱是「主旨 」（後面多一個空格），櫃買中心是「主旨」。
原本程式用「主旨」讀證交所，導致每一筆都讀不到（重大訊息推播與掃描的負面公告扣分都靜默失效）。
這裡一律先把欄位名稱去空白再讀。
"""
import hashlib
import logging
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Tuple

import requests
from engine import client as source_client

logger = logging.getLogger(__name__)

TWSE_URL = "https://openapi.twse.com.tw/v1/opendata/t187ap04_L"
TPEX_URL = "https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap04_O"
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; TaiwanSignal/1.0)", "Accept": "application/json"}
_TPE = timezone(timedelta(hours=8))
KEEP_DAYS = 400
_DETAIL_MAX = 3000

# ───────── 分類（依主旨＋說明的關鍵字；level：high 需立即注意、medium 留意、low 一般）─────────
# 順序即優先序：先命中者為主分類。
_CATS = [
    ("下市／停止買賣", "high", ["終止上市", "終止上櫃", "下市", "下櫃", "停止買賣", "停止交易", "全額交割",
                           "變更交易方法", "分盤交易", "暫停交易", "打入全額"]),
    ("財務危機", "high", ["存款不足", "跳票", "退票", "聲請重整", "重整", "破產", "清算", "債務違約",
                       "無法如期償還", "財報重編", "重編財務報告", "繼續經營", "淨值低於"]),
    ("司法／調查", "high", ["檢調", "搜索", "收押", "羈押", "起訴", "背信", "掏空", "淘空", "內線交易", "證交法"]),
    ("經營層異動", "medium", ["董事長", "總經理", "執行長", "財務長", "財務主管", "會計主管", "發言人",
                         "稽核主管", "公司治理主管", "研發主管", "更換簽證會計師", "會計師事務所",
                         "辭任", "解任", "異動", "變動"]),
    ("訴訟／裁罰", "medium", ["訴訟", "仲裁", "裁罰", "罰鍰", "處分", "糾正", "違反"]),
    ("營運／資產", "medium", ["停工", "停產", "火災", "災害", "資產減損", "存貨跌價", "重大虧損", "減資",
                         "處分資產", "取得或處分", "背書保證", "資金貸與", "重大合約", "合併案", "併購", "收購",
                         "私募", "現金增資", "可轉換公司債", "資訊安全事件", "資安事件"]),
    ("股利／股東會", "low", ["股利", "除權", "除息", "股東會", "股東常會", "股東臨時會", "配息", "配股"]),
    ("財報／營收", "low", ["財務報告", "財報", "營收", "自結", "法說會", "業績"]),
    ("澄清媒體報導", "low", ["澄清", "媒體報導"]),
    ("公司資料變更", "low", ["更名", "名稱變更", "地址變更", "代號變更"]),
]
# 「經營層異動」要同時出現「職稱」與「異動類字眼」才算，避免「董事長致詞」之類誤判
_ROLE = ["董事長", "總經理", "執行長", "財務長", "財務主管", "會計主管", "發言人", "稽核主管", "公司治理主管", "研發主管"]
_CHANGE = ["辭任", "解任", "異動", "變動", "新任", "改選", "退休", "離職", "代理"]


# 「處分」有兩個意思：出售資產（處分有價證券／不動產／股權…）與行政處分（被主管機關處分）。
# 12/21 外部審查 E08：「處分有價證券」公告被歸成訴訟／裁罰。出售資產的寫法先挑出來，不當成裁罰。
_DISPOSE_ASSET = re.compile(r"取得或處分|處分(?:[^，,。；;\s]{0,6}?)(?:有價證券|資產|股權|股份|股票|持股|不動產|土地|廠房|"
                            r"機器|設備|使用權|子公司|投資|債券|基金|房地|廠房)")

_PASSIVE_PENALTY = re.compile(r"(?:遭|受|被|予以|核處)[^，,。；;\s]{0,8}?處分")


def classify(subject: str, detail: str = "") -> Tuple[str, str]:
    """只看主旨：說明欄常引用法條、股東會決議等字眼，拿來分類容易誤判（例如更名公告被當成股東會）。"""
    s = subject or ""
    passive = bool(_PASSIVE_PENALTY.search(s))   # 「遭／受／被…處分」一律當裁罰
    asset_dispose = bool(_DISPOSE_ASSET.search(s)) and not passive
    s_penalty = s if passive else _DISPOSE_ASSET.sub("", s)        # 去掉出售資產的「處分」後再看有沒有裁罰字眼
    for cat, level, kws in _CATS:
        if cat == "經營層異動":
            if ("更換簽證會計師" in s or "會計師事務所" in s
                    or (any(r in s for r in _ROLE) and any(c in s for c in _CHANGE))):
                return cat, level
            continue
        if cat == "訴訟／裁罰":
            if any(k in s_penalty for k in kws):
                return cat, level
            continue
        if cat == "營運／資產" and asset_dispose:
            return cat, level
        if any(k in s for k in kws):
            return cat, level
    return "其他", "low"


# ───────── 解析 ─────────
def _norm(row: Dict) -> Dict:
    """欄位名稱去除前後空白（證交所「主旨 」有尾端空格）。"""
    return {str(k).strip(): v for k, v in (row or {}).items()}


def _roc_date(s) -> Optional[str]:
    s = str(s or "").strip()
    if s.count("/") == 2:                       # 115/01/02、115/1/2
        a, b, c = s.split("/")
        s = a + b.zfill(2) + c.zfill(2)
    if not s.isdigit() or len(s) < 6:
        return None
    y, m, d = int(s[:-4]) + 1911, int(s[-4:-2]), int(s[-2:])
    try:
        return datetime(y, m, d).strftime("%Y-%m-%d")
    except ValueError:
        return None


def _roc_time(s) -> str:
    s = str(s or "").strip()
    s = s.replace(":", "")
    if not s.isdigit():
        return ""
    s = s.zfill(6)
    return f"{s[:2]}:{s[2:4]}:{s[4:]}"


def parse_row(row: Dict, market: str) -> Optional[Dict]:
    r = _norm(row)
    code = str(r.get("公司代號") or r.get("SecuritiesCompanyCode") or "").strip()
    subject = re.sub(r"\s+", " ", str(r.get("主旨") or "")).strip()
    date = _roc_date(r.get("發言日期"))
    if not code or not subject or not date:
        return None
    detail = str(r.get("說明") or "").replace("\r\n", "\n").strip()[:_DETAIL_MAX]
    cat, level = classify(subject, detail)
    return {"code": code, "name": str(r.get("公司名稱") or r.get("CompanyName") or "").strip(), "market": market,
            "date": date, "time": _roc_time(r.get("發言時間")), "subject": subject,
            "clause": str(r.get("符合條款") or "").strip(), "fact_date": _roc_date(r.get("事實發生日")),
            "detail": detail, "category": cat, "level": level}


# ★ 2026-12-24 穩定度：櫃買中心主機（www.tpex.org.tw）12/24 晚間多次讀取逾時、被對方重置連線（Render 日誌
# 20:30、21:45、22:00），同一輪只試一次就算失敗，連兩輪就發「重大訊息來源連續失敗」告警。改成：連線錯誤或逾時時
# 等 RETRY_WAIT 秒再試一次（同一個官方網址，不換來源、不補資料）；兩次都失敗才算這一輪失敗。
RETRY_WAIT = 8.0
_TIMEOUT = (6, 20)          # (連線, 讀取) 秒


def _get(url: str, market: str):
    try:
        return source_client.get(url, headers=HEADERS, timeout=_TIMEOUT, share=60)
    except source_client.BLIPS as e:             # 1/1：只收到一半也算，和逾時同樣再試一次
        if getattr(e, "asked_twice", False):     # 共用入口已經補問過
            raise
        logger.info(f"重大訊息（{market}）第 1 次連線失敗（{str(e)[:80]}），{RETRY_WAIT:.0f} 秒後再試一次")
        time.sleep(RETRY_WAIT)
        return source_client.once_more(lambda: source_client.get(url, headers=HEADERS, timeout=_TIMEOUT, share=60))


def _note(market: str, status: str, t0: float, err=None, r=None, detail: str = "", src: str = "") -> None:
    """抓取模組紀錄（12/25）：結果寫進 crawler.ledger，內容不對時另存診斷包。紀錄失敗不影響抓取。"""
    try:
        import crawler
        item, main = ("news_tse", "twse_openapi_news") if market == "上市" else ("news_otc", "tpex_news")
        src = src or main
        crawler.note(item, src, status, ms=(time.time() - t0) * 1000.0, err=err)
        if status in ("bad", "blocked") and r is not None:
            crawler.diagnose(item, src, status, sample=getattr(r, "content", b"")[:2048],
                             code=getattr(r, "status_code", None),
                             ctype=(getattr(r, "headers", {}) or {}).get("Content-Type"), detail=detail or str(err or ""))
    except Exception:
        pass


def _challenge(r) -> bool:
    try:
        import taifex
        return taifex._is_challenge(r)
    except Exception:
        return False


PART = "part"                # _fetch_official 的第二個值：這次只解析得出一部分


def fetch_feed(market: str) -> Tuple[List[Dict], bool]:
    """回傳 (rows, ok)。ok=False＝這次抓取失敗（與「今天沒有公告」區分）。
    12/30（站主核准）：抓不到或回空清單時，改讀公開資訊觀測站的同一張開放資料表。
    官方清單涵蓋最近一個以上的發言日，正常不會是空的；空清單又沒有備援時當成沒讀到。"""
    rows, ok = _fetch_official(market)
    if rows and ok == PART:                  # 1/2：官方這次有兩成以上解析不出來：解析得出的照用，缺的用公開資訊觀測站同一張表補
        import backup_sources
        raw = (backup_sources.listed_news if market == "上市" else backup_sources.otc_news)() or []
        def key(x):                          # 和存檔同一個規則：同一秒、同一主旨（不看空白）才是同一則
            return x["code"], x["date"], x["time"], "".join(x["subject"].split())
        have, back = {key(x) for x in rows}, [x for x in (parse_row(d, market) for d in raw) if x]
        more = [dict(x, backup=True) for x in back if key(x) not in have]
        if more:
            logger.warning(f"重大訊息（{market}）：官方部分內容解析不出來，由公開資訊觀測站補 {len(more)} 筆")
        return rows + more, bool(back)        # 備援也沒有：有的照樣存檔，但不算這次更新成功
    if rows:
        return rows, ok
    t0 = time.time()
    import backup_sources
    raw = (backup_sources.listed_news if market == "上市" else backup_sources.otc_news)() or []
    back = [dict(x, backup=True) for x in (parse_row(d, market) for d in raw) if x]
    if back:
        logger.warning(f"重大訊息（{market}）：主要來源沒有資料，改用公開資訊觀測站開放資料 {len(back)} 筆")
        _note(market, "ok", t0, src="mops_news_csv" if market == "上市" else "mops_news_otc_csv")
        return back, True
    if ok:
        logger.warning(f"重大訊息（{market}）：官方回空清單，備援也沒有資料，當成這次沒讀到")
    return [], False


def latest_archived(market: str, max_days: int = 7) -> List[Dict]:
    """存檔裡這個市場最近一個發言日的公告；最近一筆超過 max_days 天就回空。"""
    ensure_table()
    from state_store import store
    since = (datetime.now(_TPE) - timedelta(days=max_days)).strftime("%Y-%m-%d")
    with store._conn() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT code,name,date,time,subject FROM material_news WHERE market=? AND date=("
            "SELECT MAX(date) FROM material_news WHERE market=? AND date>=?) ORDER BY time DESC", (market, market, since)).fetchall()]


def _fetch_official(market: str) -> Tuple[List[Dict], bool]:
    url = TWSE_URL if market == "上市" else TPEX_URL
    t0 = time.time()
    r = None
    try:
        r = _get(url, market)
        if r.status_code != 200:
            logger.warning(f"重大訊息（{market}）HTTP {r.status_code}")
            _note(market, "blocked" if _challenge(r) else "error", t0, f"HTTP {r.status_code}", r)
            return [], False
        try:
            data = r.json()
        except ValueError:
            # HTTP 200 但不是 JSON（驗證頁、維護頁）：不能當成「沒有公告」，也不能記成功
            logger.warning(f"重大訊息（{market}）回應不是 JSON（{r.headers.get('Content-Type', '?')}）")
            _note(market, "bad", t0, "HTTP 200 但不是 JSON", r, "預期 JSON 陣列")
            return [], False
        if not isinstance(data, list):
            _note(market, "bad", t0, "回應不是陣列", r, f"型別 {type(data).__name__}")
            return [], False
        rows = [x for x in (parse_row(d, market) for d in data) if x]
        if data and not rows:
            # 有資料卻一筆都解析不出來＝格式變了，不能當成「沒有公告」
            cols = list(_norm(data[0]).keys())[:12]
            logger.error(f"重大訊息（{market}）回傳 {len(data)} 筆但全部無法解析，欄位：{cols}")
            _note(market, "bad", t0, "欄位對不上（格式可能改了）", r, f"欄位：{cols}")
            return [], False
        rej = len(data) - len(rows)
        logger.info(f"重大訊息（{market}）：{len(rows)} 筆" + (f"（{rej} 筆解析不出來）" if rej else "") + f"，{time.time() - t0:.1f}s")
        if rej and rej * 5 > len(data):
            # 一部分解析得出、但超過兩成解析不出來：照常使用解析得出的公告，抓取模組記「內容不對」並存樣本（Codex 12/25：
            # 不能因為有幾筆成功就顯示正常，站主可能漏收重大訊息）
            cols = list(_norm(data[0]).keys())[:12] if data else []
            _note(market, "bad", t0, f"{len(data)} 筆中 {rej} 筆解析不出來（格式可能部分改了）", r, f"欄位：{cols}")
            return rows, PART
        _note(market, "ok", t0)
        return rows, True
    except Exception as e:
        logger.warning(f"重大訊息（{market}）抓取失敗：{str(e)[:150]}")
        _note(market, "error", t0, str(e)[:150])
        return [], False


# ───────── 存檔 ─────────
_ready = False


def ensure_table():
    global _ready
    if _ready:
        return
    from state_store import store, USE_PG
    pk = "SERIAL PRIMARY KEY" if USE_PG else "INTEGER PRIMARY KEY AUTOINCREMENT"
    with store._conn() as conn:
        conn.executescript(f"""
        CREATE TABLE IF NOT EXISTS material_news (
            id {pk}, uid TEXT UNIQUE, code TEXT, name TEXT, market TEXT, date TEXT, time TEXT, subject TEXT,
            clause TEXT, fact_date TEXT, detail TEXT, category TEXT, level TEXT, first_seen TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_mnews_code_date ON material_news(code, date);
        CREATE INDEX IF NOT EXISTS idx_mnews_date ON material_news(date);
        """)
    _ready = True


def _uid(r: Dict) -> str:
    return hashlib.sha1(f"{r['code']}|{r['date']}|{r['time']}|{r['subject']}".encode("utf-8"), usedforsecurity=False).hexdigest()[:24]


def archive(rows: List[Dict]) -> List[Dict]:
    """存進資料庫，回傳「這次才第一次看到」的公告。"""
    if not rows:
        return []
    ensure_table()
    from state_store import store
    now = datetime.now(timezone.utc).isoformat()
    new = []
    with store._conn() as conn:
        for r in rows:
            uid = _uid(r)
            if conn.execute("SELECT 1 FROM material_news WHERE uid=?", (uid,)).fetchone():
                continue
            same = conn.execute("SELECT subject FROM material_news WHERE code=? AND date=? AND time=?", (r["code"], r["date"], r["time"])).fetchall()
            if any("".join(str(dict(x)["subject"]).split()) == "".join(r["subject"].split()) for x in same):
                continue                     # 兩個來源的主旨排版（空白、換行）可能不同：同一秒、同一主旨就是同一則，不重複存、不重複推播
            conn.execute("INSERT INTO material_news (uid,code,name,market,date,time,subject,clause,fact_date,detail,"
                         "category,level,first_seen) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                         (uid, r["code"], r["name"], r["market"], r["date"], r["time"], r["subject"], r["clause"],
                          r["fact_date"], r["detail"], r["category"], r["level"], now))
            new.append(dict(r, uid=uid))
    return new


def poll() -> Dict:
    """抓上市＋上櫃、存檔。回傳 {new: [...], ok: {上市: bool, 上櫃: bool}, n: {...}}。"""
    out = {"new": [], "ok": {}, "n": {}}
    for mk in ("上市", "上櫃"):
        rows, ok = fetch_feed(mk)
        out["ok"][mk], out["n"][mk] = ok, len(rows)
        if rows:
            try:
                out["new"].extend(archive(rows))
            except Exception as e:
                logger.error(f"重大訊息存檔失敗（{mk}）：{e}")
                out["ok"][mk] = False
    try:
        from state_store import store
        now = datetime.now(timezone.utc).isoformat()
        good = _ok_at(store.get_meta("material_news_last_poll") or {})
        store.set_meta("material_news_last_poll", {"at": now, "ok": out["ok"], "n": out["n"], "new": len(out["new"]),
                                                   "ok_at": {**good, **{k: now for k, v in out["ok"].items() if v}}})
    except Exception:
        pass
    return out


def _ok_at(last: Dict) -> Dict:
    """各市場最近一次讀到的時間；舊格式沒有這個欄位，用當次巡檢的結果推。"""
    return last.get("ok_at") or {k: last.get("at") for k, v in (last.get("ok") or {}).items() if v and last.get("at")}


WATCH_DAYS, WATCH_STALE = 7, 3600           # 自選股公告看近 7 天；超過 1 小時沒讀到就說明


def watch_rows(codes, days: int = WATCH_DAYS, limit: int = 300) -> Tuple[List[Dict], List[str]]:
    """自選股的公告（上市＋上櫃，讀每 15 分鐘巡檢存下的官方公告），以及超過 1 小時沒讀到的市場。"""
    from fundamentals import MATERIAL_NEWS_NEGATIVE_KEYWORDS as neg
    from state_store import store
    rows = [{**{k: r[k] for k in ("code", "name", "market", "date", "time", "subject")}, "negative": any(k in r["subject"] for k in neg)}
            for r in query(codes, days - 1, limit=limit)]          # query 從「今天往前 N 天」算起，含今天共 days 天
    good, down = _ok_at(store.get_meta("material_news_last_poll") or {}), []
    for mk in ("上市", "上櫃"):
        try:
            late = (datetime.now(timezone.utc) - datetime.fromisoformat(good[mk])).total_seconds() > WATCH_STALE
        except (KeyError, TypeError, ValueError):
            late = True
        if late:
            down.append(mk)
    return rows, down


def prune(days: int = KEEP_DAYS) -> int:
    ensure_table()
    from state_store import store
    cut = (datetime.now(_TPE) - timedelta(days=days)).strftime("%Y-%m-%d")
    with store._conn() as conn:
        n = conn.execute("SELECT COUNT(*) AS n FROM material_news WHERE date<?", (cut,)).fetchone()
        conn.execute("DELETE FROM material_news WHERE date<?", (cut,))
    return int((dict(n) if n else {}).get("n") or 0)


def query(codes, days: int = 30, level: Optional[str] = None, limit: int = 300) -> List[Dict]:
    codes = sorted({str(c).strip().upper() for c in (codes or []) if c})
    if not codes:
        return []
    ensure_table()
    from state_store import store
    since = (datetime.now(_TPE) - timedelta(days=max(1, min(int(days), KEEP_DAYS)))).strftime("%Y-%m-%d")
    ph = ",".join(["?"] * len(codes))
    sql = (f"SELECT code,name,market,date,time,subject,clause,fact_date,detail,category,level FROM material_news "
           f"WHERE code IN ({ph}) AND date>=?")
    args = list(codes) + [since]
    if level in ("high", "medium"):
        sql += " AND level IN (" + ("'high'" if level == "high" else "'high','medium'") + ")"
    sql += " ORDER BY date DESC, time DESC LIMIT ?"
    args.append(int(limit))
    with store._conn() as conn:
        return [dict(r) for r in conn.execute(sql, tuple(args)).fetchall()]


# ───────── 全市場公告清單（2026-12-29，公告頁）─────────
CATEGORIES = [c[0] for c in _CATS] + ["其他"]
LIST_DAYS = (1, 7, 30, 90)
_CUR = re.compile(r"^\d{4}-\d{2}-\d{2}\|[\d:]{0,8}\|\d{1,12}$")


def _where(days: int, q: str) -> Tuple[str, List]:
    since = (datetime.now(_TPE) - timedelta(days=days - 1)).strftime("%Y-%m-%d")
    sql, args = "date>=?", [since]
    q = (q or "").strip()[:30]
    if q:       # 使用者輸入的 % 與 _ 當一般字；代號只比對開頭
        like = re.sub(r"([!%_])", r"!\1", q)
        sql += " AND (code LIKE ? ESCAPE '!' OR name LIKE ? ESCAPE '!' OR subject LIKE ? ESCAPE '!')"
        args += [like.upper() + "%", f"%{like}%", f"%{like}%"]
    return sql, args


def listing(days: int = 7, cat: str = "", q: str = "", cur: str = "", limit: int = 50) -> Dict:
    """存檔裡的公告，由新到舊，一次一頁；內文另外用 detail_of() 取。
    counts 是同一個日期範圍與搜尋條件下各分類的則數，只在第一頁計算。"""
    ensure_table()
    from state_store import store
    days = days if days in LIST_DAYS else 7
    where, args = _where(days, q)
    out: Dict = {"days": days, "items": [], "next": None}
    with store._conn() as conn:
        if not cur:
            n = {str(r["category"]): int(r["n"]) for r in (dict(x) for x in conn.execute(
                f"SELECT category, COUNT(*) AS n FROM material_news WHERE {where} GROUP BY category", tuple(args)).fetchall())}
            out["counts"], out["total"] = [[c, n[c]] for c in CATEGORIES if n.get(c)], sum(n.values())
        if cat in CATEGORIES:
            where, args = where + " AND category=?", args + [cat]
        if cur and _CUR.match(cur):
            d, t, i = cur.split("|")
            where += " AND (date<? OR (date=? AND (time<? OR (time=? AND id<?))))"
            args += [d, d, t, t, int(i)]
        rows = [dict(r) for r in conn.execute(
            f"SELECT id,uid,code,name,market,date,time,subject,category,level FROM material_news WHERE {where} "
            "ORDER BY date DESC, time DESC, id DESC LIMIT ?", tuple(args + [limit + 1])).fetchall()]
    if len(rows) > limit:
        z = rows[limit - 1]
        out["next"] = f"{z['date']}|{z['time'] or ''}|{z['id']}"
    out["items"] = [{k: r[k] for k in ("uid", "code", "name", "market", "date", "time", "subject", "category", "level")} for r in rows[:limit]]
    return out


def detail_of(uid: str) -> Optional[Dict]:
    """一則公告的官方原文。存檔時最長留 3,000 字，剛好到上限就標出可能被截斷。"""
    if not re.fullmatch(r"[0-9a-f]{24}", str(uid or "")):
        return None
    ensure_table()
    from state_store import store
    with store._conn() as conn:
        r = conn.execute("SELECT detail,clause,fact_date,market FROM material_news WHERE uid=?", (uid,)).fetchone()
    if not r:
        return None
    r = dict(r)
    r["cut"] = len(r.get("detail") or "") >= _DETAIL_MAX
    return r


# ───────── 法說會行事曆（2026-12-27）─────────
# 日期只取自公告內文「召開法人說明會之日期：115/01/15」這一行；整行對不上格式就不猜，改列在 unparsed，由前端請使用者看公告。
_ROC = r"(\d{2,3})/(\d{1,2})/(\d{1,2})"
_CONF_DAY = re.compile(r"召開法人說明會之日期\s*[:：]\s*" + _ROC + r"(?:\s*[~～\-–至]\s*" + _ROC + r")?\s*$", re.M)
_CONF_TIME = re.compile(r"召開法人說明會之時間\s*[:：]\s*(\d{1,2})\s*時\s*(\d{1,2})\s*分\s*$", re.M)
_CONF_FIX = re.compile(r"取消|更正|延期|變更|改期|補充")


def parse_conference(detail: str, announced: str) -> Optional[Dict]:
    """回傳 {date, end, time}；讀不出來或日期不合理（公告日前 31 天以前、或一年以後）回 None。"""
    m = _CONF_DAY.search(detail or "")
    if not m:
        return None
    try:
        a = datetime(int(m[1]) + 1911, int(m[2]), int(m[3]))
        b = datetime(int(m[4]) + 1911, int(m[5]), int(m[6])) if m[4] else a
        ann = datetime.strptime(announced, "%Y-%m-%d")
    except ValueError:
        return None
    if not (ann - timedelta(days=31) <= a <= b <= ann + timedelta(days=370)) or (b - a).days > 31:
        return None
    t = _CONF_TIME.search(detail)
    ok = t and int(t[1]) < 24 and int(t[2]) < 60 and (int(t[1]) or int(t[2]))      # 0 時 0 分＝沒填
    return {"date": a.strftime("%Y-%m-%d"), "end": b.strftime("%Y-%m-%d") if b != a else None,
            "time": f"{int(t[1]):02d}:{int(t[2]):02d}" if ok else ""}


def conferences(days: int = 130) -> Dict:
    """從已存檔的官方重大訊息整理法說會。同一家公司之後又發了更正／取消類公告時，較早那筆標 changed，不自行判斷哪筆作廢。"""
    ensure_table()
    from state_store import store
    since = (datetime.now(_TPE) - timedelta(days=days)).strftime("%Y-%m-%d")
    with store._conn() as conn:
        rows = [dict(r) for r in conn.execute(
            "SELECT code,name,market,date,time,subject,detail FROM material_news WHERE date>=? AND "
            "(subject LIKE ? OR subject LIKE ? OR detail LIKE ?) ORDER BY date DESC, time DESC",
            (since, "%法人說明會%", "%法說會%", "%召開法人說明會之日期%")).fetchall()]
    items, unparsed, seen, fixed = [], [], set(), set()
    for r in rows:                                   # 新到舊
        code, fix = r["code"], bool(_CONF_FIX.search(r["subject"] or ""))
        c = None if "取消" in (r["subject"] or "") else parse_conference(r["detail"], r["date"])
        base = {"code": code, "name": r["name"], "market": r["market"], "announced": r["date"]}
        if c:
            if (code, c["date"]) not in seen:
                seen.add((code, c["date"]))
                items.append(dict(base, **c, changed=code in fixed))
        else:
            unparsed.append(dict(base, subject=(r["subject"] or "")[:60]))
        if fix:
            fixed.add(code)
    return {"items": sorted(items, key=lambda x: (x["date"], x["time"], x["code"])), "unparsed": unparsed[:30], "since": since}


_conf_lock, _conf_memo = threading.Lock(), {}


def conferences_cached(ttl: float = 600) -> Dict:
    """給網頁用：10 分鐘內共用同一份（公告每 15 分鐘才巡一次），同時只有一個請求在掃存檔。失敗會往上拋，不留空結果。"""
    with _conf_lock:
        if not _conf_memo or time.monotonic() - _conf_memo["at"] >= ttl:
            _conf_memo.update(data=conferences(), at=time.monotonic())
        return _conf_memo["data"]


def status() -> Dict:
    """最近一次巡檢狀態（給前端區分「來源讀不到」與「沒有公告」）、存檔涵蓋的最早日期。"""
    try:
        from state_store import store
        ensure_table()
        last = store.get_meta("material_news_last_poll") or {}
        with store._conn() as conn:
            row = conn.execute("SELECT MIN(date) AS d FROM material_news").fetchone()
        return {"last_poll": last, "archive_since": (dict(row) if row else {}).get("d")}
    except Exception as e:
        # 2026-12-06 隱私審查（Codex）：例外原文可能含主機名或資料庫訊息，會員路徑會原樣收到 → 固定文字，詳情只記日誌
        logging.getLogger(__name__).warning(f"material_news.status: {e}")
        return {"error": "公告巡檢狀態暫時無法讀取"}
