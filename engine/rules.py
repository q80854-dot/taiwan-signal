"""第二層規則（2026-12-27，OPS-1227-DATA-QUALITY）：內容合不合理，純函式，不連線、不讀資料庫。

expect.py 判定「該有的列在不在」；這裡看列在之後的內容：價格空白、官方等式、分級合計、期別有沒有跳、固定成員、公司行動。
一律只記錄：結果另外存在 detail.rules 與 meta engine_checks，不改 engine_day.status，掃描、訊號、會員頁都不讀。
欄位名以 2026-12-24 官方回應的真檔核對過；例外：類股指數只對過官方規格書（見 checks.INDEX_FIELDS）。
"""
from datetime import date, timedelta
from typing import Callable, Dict, Iterable, List, Optional, Set, Tuple

from .expect import _DR, Company, Verdict

RULES_VERSION = "1"
_BLANK = {"", "-", "--", "---", "----", "－"}
RANK = {"complete": 0, "provisional": 1, "collecting": 1, "unverified": 2, "gaps": 3, "partial": 4}
INDEX_MOVE_MAX = 10.5         # 個股漲跌幅上限 10%，指數單日超過 10.5% 不合理；槓桿、反向指數放寬為兩倍


def num(v) -> Optional[float]:
    s = str(v if v is not None else "").replace(",", "").replace("+", "").replace("%", "").strip()
    if s in _BLANK:
        return None
    try:
        return float(s)
    except ValueError:
        return None


def _worse(v: Verdict, status: str) -> None:
    """只會把狀態變差，不會變好。"""
    if RANK[status] > RANK[v.status]:
        v.status = status


# ── 逐檔資料 ──
def values_ok(v: Verdict, p, price: str, volume: str, max_blank: float = 0.10) -> Verdict:
    """收盤價空白只在沒有成交時合理；空白比例超過 max_blank＝整份異常。
    12/24 真檔：上市 26／1,406 檔（1.8%）、上櫃 37／1,024 檔（3.6%）空白，先抓 10%。"""
    blank = sorted(c for c, r in p.rows.items() if num(r.get(price)) is None)
    odd = [c for c in blank if (num(p.rows[c].get(volume)) or 0) >= 1000]
    if p.rows and len(blank) / len(p.rows) > max_blank:
        _worse(v, "partial")
        v.notes.append(f"收盤價空白 {len(blank)}／{len(p.rows)} 檔，超過 {max_blank:.0%}")
    if blank:
        v.explained["當日沒有收盤價"] = blank
    if odd:
        v.explained["有整張成交量卻沒有收盤價"] = odd
        v.notes.append(f"有整張成交量卻沒有收盤價：{len(odd)} 檔")
    return v


def required_value(v: Verdict, p, field: str) -> Verdict:
    """申報型：列在、值空白＝沒有申報到。「0」是有效值（12/17 真檔有 3 家當月營收為 0）。"""
    lack = sorted(c for c, r in p.rows.items() if num(r.get(field)) is None)
    if lack:
        v.missing = sorted(set(v.missing) | set(lack))
        _worse(v, "partial" if len(lack) > len(p.rows) * 0.05 else "gaps")
        v.notes.append(f"{field} 空白 {len(lack)} 家")
    return v


def filled(v: Verdict, p, *fields: str, max_blank: float = 0.05) -> Verdict:
    """每檔都該有值的欄位：空白或不是數字的比例超過 max_blank＝整份異常（欄位改名、整欄抓壞）。空白的代號照列。"""
    for f in fields:
        lack = sorted(c for c, r in p.rows.items() if num(r.get(f)) is None)
        if lack and len(lack) / len(p.rows) > max_blank:
            _worse(v, "partial")
            v.notes.append(f"{f} 沒有數值 {len(lack)}／{len(p.rows)} 檔，超過 {max_blank:.0%}")
        elif lack:
            v.explained[f"{f} 沒有數值"] = lack
    return v


def within(v: Verdict, p, field: str, lo: float, hi: float) -> Verdict:
    """比率類欄位：超出合理範圍的逐檔列出，不改數字。"""
    odd = sorted(c for c, r in p.rows.items() if (x := num(r.get(field))) is not None and not lo <= x <= hi)
    if odd:
        _worse(v, "partial")
        v.explained[f"{field} 超出 {lo:g}～{hi:g}"] = odd
        v.notes.append(f"{field} 超出合理範圍 {len(odd)} 檔")
    return v


def count_floor(v: Verdict, p, history: List[int], drop: float = 0.15) -> Verdict:
    """官方沒有宣告筆數的清單（上櫃三大法人）：比前幾個資料日的中位數少 drop 以上＝可能截短。"""
    if len(history) < 3:
        _worse(v, "unverified")
        v.notes.append("前幾天筆數不足，不能判斷是否截短")
        return v
    m = sorted(history)[len(history) // 2]
    if len(p.rows) < m * (1 - drop):
        _worse(v, "partial")
        v.notes.append(f"{len(p.rows)} 筆，前幾天中位數 {m}")
    return v


def balance(v: Verdict, p, name: str, prev: str, plus: Iterable[str], minus: Iterable[str], today: str) -> Verdict:
    """前日餘額＋增－減＝今日餘額。空白當 0（官方 OpenAPI 把 0 留空）；餘額欄整個不存在就不能判斷。"""
    if any(f not in r for r in p.rows.values() for f in (prev, *plus, *minus, today)):
        _worse(v, "unverified")
        v.notes.append(f"{name}：找不到欄位，無法驗算")
        return v
    n = lambda r, f: num(r.get(f)) or 0
    bad = sorted(c for c, r in p.rows.items()
                 if abs(n(r, prev) + sum(n(r, f) for f in plus) - sum(n(r, f) for f in minus) - n(r, today)) > 0.5)
    if bad:
        _worse(v, "partial")
        v.explained[f"{name}餘額等式不成立"] = bad
        v.notes.append(f"{name}餘額等式不成立 {len(bad)} 檔")
    return v


# ── 集保分級 ──
def judge_ladder(groups: Dict[str, Dict[str, int]], universe: Optional[Set[str]]) -> Verdict:
    """每檔 17 列：第 1～15 級股數 ± 第 16 列（差異數調整）＝第 17 列合計。universe＝上市櫃公司。"""
    if not groups:
        return Verdict("partial", notes=["沒有資料"])
    want = {str(i) for i in range(1, 18)}
    short = sorted(c for c, g in groups.items() if set(g) != want)
    bad = sorted(c for c, g in groups.items() if set(g) == want
                 and g["17"] - sum(g[str(i)] for i in range(1, 16)) not in (g["16"], -g["16"]))
    if short or bad:
        return Verdict("partial", explained={k: x for k, x in (("級數不齊", short), ("合計不符", bad)) if x},
                       notes=[f"級數不齊 {len(short)} 檔、合計不符 {len(bad)} 檔"])
    if not universe:
        return Verdict("unverified", notes=["沒有公司清單可對照"])
    lack = sorted(universe - set(groups))
    return Verdict("gaps" if lack else "complete", len(universe), lack)


# ── 財報：一季分六張表（一般、銀行、證券、金控、保險、其他）──
def statement_deadline(year: int, q: int, is_trading: Callable[[date], bool]) -> date:
    """一般公司：Q1 5/15、Q2 8/14、Q3 11/14、年報次年 3/31，遇假日順延。金融業另有期限，未查證，所以逾期未到只列「要看」。"""
    d = {1: date(year, 5, 15), 2: date(year, 8, 14), 3: date(year, 11, 14), 4: date(year + 1, 3, 31)}[q]
    for _ in range(20):
        if is_trading(d):
            return d
        d += timedelta(days=1)
    return d


def judge_statement(tables: Dict[str, Set[str]], expected: Iterable[str], companies: Optional[Iterable[Company]],
                    today: date, deadline: date, quarter_end: str) -> Verdict:
    """tables：表別 → 代號。沒出現的表別＝沒抓到；空集合＝官方說這一類沒有公司。"""
    comp = list(companies or [])
    if not comp:
        return Verdict("unverified", notes=["沒有公司清單可對照"])
    got: Set[str] = set().union(*tables.values()) if tables else set()
    dup = sorted(c for c in got if sum(c in t for t in tables.values()) > 1)
    dr = {c.code for c in comp if _DR.match(c.code)}
    late = {c.code for c in comp if c.listed and c.listed > quarter_end}
    exp = {c.code for c in comp} - dr - late
    lack = sorted(exp - got)
    v = Verdict("complete", len(exp), lack, [],
                {k: x for k, x in (("存託憑證", sorted(dr - got)), ("季底後才上市（櫃）", sorted(late - got))) if x},
                sorted(got - {c.code for c in comp}))
    lost = sorted(set(expected) - set(tables))
    if lost:
        v.status = "partial"
        v.notes.append(f"沒抓到的表：{'、'.join(lost)}")
    elif today <= deadline:
        v.status = "collecting"
    elif lack:
        v.status = "gaps"
    if dup:
        v.explained["同一家出現在兩張表"] = dup
    return v


# ── 事件清單（除權息、處置、注意、停牌）：可以是 0 筆，但要能證明真的沒有 ──
def judge_events(rows: Optional[List[Dict]], code_field: str, date_field: str, to_iso: Callable, today: str,
                 prev: Optional[List[Dict]] = None, tbd: Optional[Callable[[Dict], bool]] = None) -> Verdict:
    """rows＝None 表示沒抓到。代號空白的佔位列＝官方確認沒有事件。上一份有、日期還沒到、這一份不見＝要看（取消或漏抓）。"""
    if rows is None:
        return Verdict("unverified", notes=["沒抓到，不能說沒有事件"])
    if not rows:
        return Verdict("unverified", notes=["回空清單且沒有佔位列，分不出是沒有事件還是來源異常"])
    if not all(code_field in r and date_field in r for r in rows):
        return Verdict("partial", notes=[f"找不到欄位 {code_field}／{date_field}"])
    key = lambda r: (str(r.get(code_field) or "").strip(), to_iso(r.get(date_field)) or "")
    real = [r for r in rows if key(r)[0]]
    now = {key(r) for r in real}
    gone = sorted(k for k in {key(r) for r in prev or []} - now if k[0] and k[1] > today)
    v = Verdict("gaps" if gone else "complete", None, [f"{a}|{b}" for a, b in gone])
    if gone:
        v.notes.append("還沒到日期的預告不見了：取消或漏抓，要看")
    undated = sorted(c for c, d in now if not d)
    if undated:
        v.explained["日期看不懂"] = undated
    wait = sorted({key(r)[0] for r in real if tbd and tbd(r)})
    if wait:
        v.explained["金額待公告"] = wait
    if not real:
        v.notes.append("官方確認沒有事件")
    return v


# ── 序列（總經、匯率）與固定成員（類股指數）──
def judge_series(periods: Iterable[str], next_release: Optional[date], today: date, gap_ok: Callable[[str, str], bool],
                 known: Iterable[str] = ()) -> Verdict:
    """期別中間不可跳；超過應公布日還沒有新一期＝要看。known：官方公告不會公布的期別（只有兩端剛好夾著它才算已說明）。"""
    ks = sorted(set(periods))
    if not ks:
        return Verdict("unverified", notes=["沒有資料"])
    kn = sorted(set(known))
    pairs = [(a, b) for a, b in zip(ks, ks[1:]) if not gap_ok(a, b)]
    told = []
    for a, b in list(pairs):
        mid = [k for k in kn if a < k < b]
        chain = [a] + mid + [b]
        if mid and all(gap_ok(x, y) for x, y in zip(chain, chain[1:])):
            told += mid
            pairs.remove((a, b))
    holes = [f"{a}→{b}" for a, b in pairs]
    v = Verdict("gaps" if holes else "complete", len(ks) + len(holes), holes, explained={"官方沒有公布": told} if told else {})
    if next_release and today > next_release:
        v.status = "gaps"
        v.notes.append(f"最新一期是 {ks[-1]}，{next_release.isoformat()} 前應有新的一期")
    return v


def judge_index(points: Dict[str, Optional[float]], members: Optional[Set[str]], change_pct: Dict[str, Optional[float]]) -> Verdict:
    """類股指數：先前有的成員都要在、數值大於 0、單日漲跌不超過 10.5%。"""
    top = lambda k: INDEX_MOVE_MAX * (2 if any(w in k for w in ("槓桿", "反向", "倍")) else 1)
    bad = sorted(k for k, x in points.items() if not x or x <= 0 or abs(change_pct.get(k) or 0) > top(k))
    if bad:
        return Verdict("partial", len(members or points), sorted((members or set()) - set(points)), explained={"數值異常": bad},
                       notes=[f"數值異常 {len(bad)} 個"])
    if not members:
        return Verdict("unverified", notes=["第一次保存，沒有先前的成員可比"])
    lack = sorted(members - set(points))
    return Verdict("gaps" if lack else "complete", len(members), lack)


# ── 盤中：不是一天一份，用「輪」算 ──
def judge_rounds(ages: Dict[str, Optional[float]], target_s: float) -> Dict:
    """ages：代號 → 距離上次拿到今日報價的秒數（None＝今天還沒拿到過）。"""
    n = len(ages)
    ok = sum(1 for a in ages.values() if a is not None and a <= target_s)
    return {"n": n, "in_time": ok, "rate": round(ok / n, 4) if n else None, "none": sorted(k for k, a in ages.items() if a is None)}


# ── 公司行動 ──
def corporate_action(prev_close: Optional[float], ref: Optional[float], exdiv: bool, halted_before: bool) -> Optional[str]:
    """官方參考價和前一個收盤價不同的原因。官方沒有減資、面額變更、分割的開放資料，只能先列出來等公告確認。"""
    if not prev_close or not ref:
        return None
    k = ref / prev_close
    if abs(k - 1) <= 0.001:
        return None
    if exdiv:
        return "除權息"
    if halted_before and (k >= 1.05 or k <= 0.95):
        return "可能是減資、面額變更或分割（停牌後恢復，待公告確認）"
    return "參考價與前一個收盤價不同，原因不明"


# ── 給站主看的品質碼（只顯示；掃描、回測要不要讀由站主決定）──
def quality(status: str, settled: bool, waiting: bool, warn: bool) -> str:
    """available 可用／pending 待到／degraded 有疑慮／missing 缺。waiting＝還在當天、後面還有擷取時段。"""
    if status in ("collecting", "provisional") or (status == "not_published" and waiting):
        return "pending"
    if status in ("complete", "gaps", "partial", "unverified"):
        if status == "complete" and not warn:
            return "available" if settled else "pending"
        return "degraded"
    return "missing"


# ── 每個資料集要跑哪些 ──
_REV = "營業收入-當月營收"
DATASET_RULES: Dict[str, List[Tuple]] = {
    "tse_quote": [(values_ok, "ClosingPrice", "TradeVolume")],
    "otc_quote": [(values_ok, "Close", "TradingShares")],
    "inst_otc": [(count_floor,)],
    "valuation_tse": [(count_floor,), (filled, "06 股價淨值比")],
    "valuation_otc": [(count_floor,), (filled, "PriceBookRatio", "YieldRatio")],
    "foreign_holding_otc": [(count_floor,), (filled, "PercentageOfSharesOC/FMIHeld"), (within, "PercentageOfSharesOC/FMIHeld", 0, 100)],
    "revenue_tse": [(required_value, _REV)],
    "revenue_otc": [(required_value, _REV)],
    "margin_tse": [(balance, "融資", "05 前日餘額", ("02 買進",), ("03 賣出", "04 現金償還"), "06 今日餘額"),
                   (balance, "融券", "11 前日餘額", ("09 賣出",), ("08 買進", "10 現券償還"), "12 今日餘額")],
    "margin_otc": [(balance, "融資", "MarginPurchaseBalancePreviousDay", ("MarginPurchase",), ("MarginSales", "CashRedemption"),
                    "MarginPurchaseBalance"),
                   (balance, "融券", "ShortSaleBalancePreviousDay", ("ShortSale",), ("ShortConvering", "StockRedemption"),
                    "ShortSaleBalance")],
}


def pack(v: Verdict) -> Dict:
    return {"status": v.status, "n_expected": v.n_expected, "missing": v.missing[:50], "n_missing": len(v.missing), "notes": v.notes,
            "explained": {k: {"n": len(x), "codes": x[:20]} for k, x in v.explained.items()}, "ver": RULES_VERSION}


def content_checks(key: str, p, history: Callable[[], List[int]]) -> Optional[Dict]:
    """某資料集的內容檢查；沒有規則回 None。"""
    rs = DATASET_RULES.get(key)
    if not rs:
        return None
    v = Verdict("complete")
    for fn, *a in rs:
        fn(v, p, *(a or [history()]))
    return pack(v)
