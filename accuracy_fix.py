"""存檔和官方不同時自動改正（2027-01-01 站主核准，DECISION_LOG OWNER-0101-AUTOFIX）。

每天早上 engine/accuracy.py 找出不同或缺少的股票後，這裡向官方重抓一次同一天的資料：
- 重抓的數字和官方原始檔一致，才改那一檔；兩份官方資料自己就不一致的，不改，留給通知。
- 改之前先把原值存進 meta `accuracy_fix`，存不進去就不改；官方沒有的股票不刪除。
- 官方抓不到、日期不對、檔數不足、有一整欄沒有數字，或不同的超過一半（比較像格式或日期出錯），一律不改。
範圍：上櫃三大法人、融資餘額（上市、上櫃）、本益比／殖利率／淨值比（上市、上櫃）。掃描、選股、評分、風控不讀這幾份存檔。
上市三大法人沿用 12/27 核准的 inst_fix.recheck。其他資料（日 K、月營收）不在範圍內。
"""
import logging
import time
from typing import Callable, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)
KEY = "accuracy_fix"
KEEP_DAYS = 40
MAX_SHARE = 0.5
OTC_COLS = ("foreign_net", "trust_net", "dealer_net", "total_net")
VAL_COLS = ("pe", "yield_pct", "pb")


def _inst_otc(day: str) -> Dict[str, Tuple]:
    import official_pack as op
    return {c: (v["foreign"], v["trust"], v["dealer"], v["total"]) for c, v in op._tpex_inst_rows().items() if v["date"] == day}


def _margin_tse(day: str) -> Dict[str, Tuple]:
    import chip_ranks
    import gap_repair
    import twse_http
    if twse_http.www_down():
        raise RuntimeError("證交所主站冷卻中")
    d, rows = chip_ranks.parse_margin_report(gap_repair._twse(gap_repair.MARGIN.format(d=day.replace("-", "")), day))
    return {c: tuple(v) for c, v in rows.items()} if d == day else {}


def _margin_otc(day: str) -> Dict[str, Tuple]:
    import official_pack as op
    out = {}
    for r in op._get_list(op._TPEX_MARGN, tries=1):
        c, a, b = str(r.get("SecuritiesCompanyCode") or "").strip(), op._num(r.get("MarginPurchaseBalance")), op._num(r.get("MarginPurchaseBalancePreviousDay"))
        if c and a is not None and b is not None and op._roc_iso(r.get("Date")) == day:
            out[c] = (int(a), int(b))
    return out


def _val(rows: Dict[str, Dict], day: str) -> Dict[str, Tuple]:
    import market_history as mh
    t = {c: mh.valuation_tuple(v) for c, v in rows.items() if v.get("date") == day}
    return {c: v for c, v in t.items() if v is not None}


def _valuation_tse(day: str) -> Dict[str, Tuple]:
    import fundamentals as fu
    import gap_repair
    ymd = day.replace("-", "")
    j = gap_repair._twse(fu._TWSE_WEB_VAL_URL.format(d=ymd), day)
    t = next((t for t in j.get("tables") or [j] if t.get("fields") == fu._TWSE_WEB_VAL_FIELDS), None)
    return _val(fu.valuation_rows(ymd, (t or {}).get("data") or []), day)


def _valuation_otc(day: str) -> Dict[str, Tuple]:
    import fundamentals as fu
    return _val(fu._fetch_tpex_valuation(), day)


def _put_table(table: str, cols) -> Callable[[str, Dict], None]:
    def put(day: str, rows: Dict[str, Tuple]) -> None:
        import market_history as mh
        mh._upsert_codes(table, cols, day, rows)
    return put


def _put_margin(market: str) -> Callable[[str, Dict], None]:
    def put(day: str, rows: Dict[str, Tuple]) -> None:
        import chip_ranks
        import gap_repair
        k = chip_ranks.MARGIN_KIND[market]
        gap_repair._put(k, day, {**(gap_repair.filled(k, day).get(day) or {}), **{c: list(v) for c, v in rows.items()}}, "accuracy_fix")
    return put


# 每項：(重抓, 寫入)。重抓的每一列和 engine/accuracy.SETS 的欄位順序相同，寫進去的欄位全部都核對過
WAYS: Dict[str, Tuple[Callable, Callable]] = {
    "inst_otc": (_inst_otc, _put_table("inst_daily_otc", OTC_COLS)),
    "margin_tse": (_margin_tse, _put_margin("TSE")),
    "margin_otc": (_margin_otc, _put_margin("OTC")),
    "valuation_tse": (_valuation_tse, _put_table("valuation_daily", VAL_COLS)),
    "valuation_otc": (_valuation_otc, _put_table("valuation_daily", VAL_COLS)),
}


class NotFixed(RuntimeError):
    """這次不改，訊息是給站主看的原因。"""


def apply(key: str, day: str, wrong: Dict[str, Optional[Tuple]], off: Dict[str, Tuple],
          diff: Callable[[Tuple, Tuple], List[int]], read: Callable[[], Dict[str, Tuple]]) -> None:
    """wrong：{代號: 核對時的存檔；沒存過是 None}；diff：兩列有哪幾欄不同；read：現在的存檔。
    不改就丟 NotFixed 說明原因。改了哪幾檔由呼叫端重讀存檔判斷，不在這裡自己宣告成功。"""
    from state_store import store
    if not wrong:
        return
    gone = [i for i in range(len(next(iter(off.values()), ()))) if all(v[i] is None for v in off.values())]
    if gone:                                   # 官方改了欄位名稱時整欄會變成沒有數字，不可以拿來把存檔清掉
        raise NotFixed("官方原始檔有一整欄沒有數字，可能是欄位改了")
    n = sum(1 for w in wrong.values() if w is not None)      # 只算有存但不同的；整天沒存到是缺，不是格式出錯，可以補（1/1）
    if n > MAX_SHARE * len(off):
        raise NotFixed(f"{n}／{len(off)} 檔不同，超過一半，可能是日期或格式有誤")
    if key == "inst_tse":                      # 12/27 已核准的隔日核對：整份重抓、改成最新官方值，原值另存在 inst_recheck
        import inst_fix
        if not (inst_fix.recheck(store, day) or {}).get("ok"):
            raise NotFixed("今天已核對過，或官方這次沒有完整資料")
        return
    if key not in WAYS:
        raise NotFixed("這一項不自動改正")
    fetch, put = WAYS[key]
    got = fetch(day)
    if len(got) < MAX_SHARE * len(off):
        raise NotFixed(f"官方重抓只有 {len(got)} 檔")
    now, rows, was = read(), {}, {}
    for c, w in wrong.items():
        if c not in got or c not in off or diff(got[c], off[c]) or now.get(c) != w:      # 兩份官方不一致、或核對後別的排程已經更新：不動
            continue
        bad = diff(w, off[c]) if w is not None else range(len(got[c]))
        rows[c] = tuple(got[c][i] if i in bad else w[i] for i in range(len(got[c])))     # 只換不同的那幾欄
        was[c] = None if w is None else list(w)
    if not rows:
        raise NotFixed("重抓的數字和官方原始檔不一致")
    st, log = store.read_meta(KEY)
    if st == "error":
        raise NotFixed("無法讀取原值紀錄")
    log = dict(log or {})
    kept = {**was, **((log.get(day) or {}).get(key) or {})}                              # 同一天再做一次：保留第一次記下的原值
    mine = {**(log.get(day) or {}), "at": time.time(), key: kept}
    log = {k: log[k] for k in sorted(k for k in log if k != day)[-(KEEP_DAYS - 1):]}     # 這一天一定留著，補跑較早的日子也不會被裁掉
    if store.set_meta(KEY, {**log, day: mine}) is False:
        raise NotFixed("原值存檔失敗")
    late = read()                              # 存原值要時間：寫入前再看一次，別的排程剛更新過的不蓋回去
    rows = {c: r for c, r in rows.items() if late.get(c) == wrong[c]}
    if not rows:
        raise NotFixed("這段時間別的排程已經更新")
    put(day, rows)
    logger.info(f"自動改正 {key} {day}：{len(rows)} 檔（不同或缺 {len(wrong)} 檔），原值已保存")
