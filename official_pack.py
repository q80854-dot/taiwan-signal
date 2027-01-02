"""個股研究「官方自動補位」（★ 2026-12-02 使用者：「要能自動偵測，有缺漏就趕快用另一個資料補上，不要一直空著；
資料要來自官方或權威網站，100% 正確，不要亂補」）。

finmind_data.stock_pack() 某個區塊抓不到（FinMind 額度用完、暫停、逾時）時，這裡用「證交所／櫃買中心官方 OpenAPI」
或「資料庫裡每天從官方累積的歷史」補上同一個區塊。原則：
- 只用官方來源；欄位對照都以 2026-12-02 實際回應確認過（見各函式說明）。
- 官方只有最新一期的就只給最新一期，並標 fallback="official"、cumulative 等口徑，前端照實標示，不冒充歷史走勢。
- 官方也沒有（例如個股逐日借券成交、當沖成交比：官方 OpenAPI 沒有同口徑的逐股資料）就不補，維持空白並說明。
- 單位一律換成與 FinMind 區塊相同：金額「元」（官方財報是千元 ×1000）、張數「張」（官方是股 ÷1000）。
- 只供個股研究頁顯示；不寫入任何掃描、評分、影子追蹤用的資料表。
"""
import logging
import math
import threading
import time
from typing import Dict, List, Optional, Tuple

import requests
from engine import client as source_client

import inst_dealer

logger = logging.getLogger(__name__)
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; TaiwanSignal/1.0)", "Accept": "application/json"}
_cache: Dict[str, Dict] = {}
_lock = threading.Lock()
_FIN_TTL = 6 * 3600
_CHIP_TTL = 30 * 60


def _num(v) -> Optional[float]:
    try:
        s = str(v).replace(",", "").strip()
        if s in ("", "--", "-", "----", "None"):
            return None
        f = float(s)
        return f if math.isfinite(f) else None   # NaN／Infinity 一律當缺值（Codex 第 7 輪 #8）
    except Exception:
        return None


def _get_list(url: str, tries: int = 2, timeout=(5, 25), allow_empty: bool = False):
    """allow_empty=True：官方回 200 且是空清單（該分區本來就沒有公司／尚未公布）時回 []，不當成錯誤。"""
    last = None
    for i in range(tries):
        try:
            r = source_client.get(url, headers=HEADERS, timeout=timeout, share=60)
            if r.status_code == 200:
                j = r.json()
                if isinstance(j, list) and j and isinstance(j[0], dict):
                    return j
                if allow_empty and isinstance(j, list) and not j:
                    return []
                last = "格式不符"
            else:
                last = f"HTTP {r.status_code}"
        except Exception as e:
            last = type(e).__name__
        if i + 1 < tries:
            time.sleep(1.0)
    raise RuntimeError(f"{url.rsplit('/', 1)[-1]}: {last}")


class _FinMap(dict):
    """官方財報對照表。partial=True：這次有分區抓取失敗（含冷啟動沒有舊資料可沿用的情況），快取只給短效期。"""
    partial = False


class _Failed(Exception):
    """builder 明確表示「這次整批抓取失敗」（與「成功但官方沒有資料」的空結果區分）。"""


_key_locks: Dict[str, threading.Lock] = {}


def _key_lock(key: str) -> threading.Lock:
    with _lock:
        return _key_locks.setdefault(key, threading.Lock())


def _cached_meta(key: str, ttl: int, builder, empty_ok: bool = False) -> Tuple[Dict, Dict]:
    """回傳（資料, 標示）。標示與資料在同一次讀取中決定（不另外查全域狀態，避免並行請求拿到別人的過期標示）：
    正常 stale=False；這次重抓失敗、沿用舊資料時 stale=True＋舊資料原本的取得時間（不改成今天）。
    - 每個快取鍵各自一把鎖：某個鍵重抓變慢，不會卡住其他鍵（Codex 第 7 輪 #2）。
    - 重抓失敗後記下 retry_at：等待中的請求與之後 _PARTIAL_TTL 內的請求直接沿用，不再逐一重跑整批（Codex 第 7 輪 #2）。
    - empty_ok=True：builder 成功回空結果也寫入快取（官方確實沒有資料，要清掉舊資料；Codex 第 7 輪 #1）。"""
    def hit(c, now):
        if not c:
            return None
        if c.get("data") is not None and now - c["at"] < c.get("ttl", ttl):
            return c["data"], {"stale": False}
        if now < c.get("retry_at", 0):
            if c.get("data") is None:
                return {}, {"stale": False}
            return c["data"], {"stale": True, "fetched_at": int(c["at"])}
        return None

    r = hit(_cache.get(key), time.time())
    if r:
        return r
    with _key_lock(key):
        c = _cache.get(key)
        r = hit(c, time.time())              # 等鎖期間別的請求可能已更新或已記下失敗
        if r:
            return r
        try:
            data = builder()
        except Exception as e:
            logger.warning(f"official_pack {key}: {e}")
            data = None
        if data or (empty_ok and data is not None):
            ent = {"at": time.time(), "data": data}   # 取得完成的時間
            if getattr(data, "partial", False) or (isinstance(data, dict) and any(isinstance(v, dict) and v.get("_stale_at") for v in data.values())):
                ent["ttl"] = min(ttl, _PARTIAL_TTL)   # 有分區失敗或沿用舊資料：縮短有效期，較快重試（Codex 第 6 輪 M4、第 7 輪 #3）
            _cache[key] = ent
            return data, {"stale": False}
        retry = time.time() + _PARTIAL_TTL
        if c and c.get("data") is not None:
            _cache[key] = dict(c, retry_at=retry)     # 舊資料與原取得時間不變，只記下次可重試的時間
            return c["data"], {"stale": True, "fetched_at": int(c["at"])}
        _cache[key] = {"at": 0, "data": None, "retry_at": retry}
        return {}, {"stale": False}


_PARTIAL_TTL = 600


def _cached(key: str, ttl: int, builder):
    return _cached_meta(key, ttl, builder)[0]


def _code(row: Dict) -> str:
    return str(row.get("公司代號") or row.get("SecuritiesCompanyCode") or "").strip()


def _qend(year_roc, season) -> Optional[str]:
    try:
        ys, q = str(year_roc).strip(), int(str(season).strip())
        if not (ys.isdigit() and 1 <= len(ys) <= 3 and 1 <= q <= 4):   # 民國年 1～3 位數、季別 1～4（Codex 第 9 輪：無效年度不可產生怪日期）
            return None
        return f"{int(ys) + 1911}-{['03-31', '06-30', '09-30', '12-31'][q - 1]}"
    except Exception:
        return None


# ───────── 財報：綜合損益表（今年累計）＋資產負債表（季末）─────────
_KINDS = ("ci", "basi", "fh", "ins", "bd", "mim")


def _fin_row_ok(r) -> bool:
    """財報列的最低要求：是物件、有公司代號、年度與季別（1～4）可換成季末日（個別科目空白是官方本來就沒填，不算格式異常）。"""
    if not isinstance(r, dict) or not _code(r):
        return False
    q = str(r.get("季別") or r.get("Season") or "").strip()
    return q in ("1", "2", "3", "4") and bool(_qend(r.get("年度") or r.get("Year"), q))


def _blank_table(rows) -> bool:
    """櫃買中心某分區沒有公司時，回的是「只有出表日期、其他全空」的一列（12/27 實測：上櫃銀行、金控、保險、其他）。
    等同官方空清單；之前當成格式異常，整份財報表只保留 10 分鐘就全部重抓。"""
    if len(rows) != 1 or not isinstance(rows[0], dict):
        return False
    r = rows[0]
    dated = any(str(r.get(k) or "").strip() for k in ("Date", "出表日期"))
    return dated and len(r) > 3 and not any(str(v if v is not None else "").strip() for k, v in r.items() if k not in ("Date", "出表日期"))


def _fin_rows(kind: str, table: str, market: str) -> Optional[List[Dict]]:
    """回傳該分區的列；抓取失敗回 None（與「官方本來就沒有資料」的空清單區分）。"""
    if market == "L":
        url = f"https://openapi.twse.com.tw/v1/opendata/{table}_L_{kind}"
    else:
        url = f"https://www.tpex.org.tw/openapi/v1/mopsfin_{table}_O_{kind}"
    try:
        rows = _get_list(url, allow_empty=True)    # 空清單＝官方這個分區沒有資料（清掉該分區舊列），不是失敗
    except Exception as e:
        logger.warning(f"official_pack {table} {market} {kind}: {e}")
        return None
    if _blank_table(rows):
        return []
    if not all(_fin_row_ok(r) for r in rows):   # 有任何畸形列就整個分區當失敗（沿用舊列、短效期；Codex 第 7 輪 #4、第 8 輪 #1）
        logger.warning(f"official_pack {table} {market} {kind}: 回應格式異常")
        return None
    return rows


def _fin_map(key: str, table: str) -> Dict[str, Dict]:
    """逐市場、逐產業別分區抓取。某分區這次抓不到時，沿用上一份快取裡同分區的個股資料，
    並在該列記下原本的取得時間（_stale_at），回傳時標示過期——不讓部分成功把其他分區的舊資料整包抹掉（Codex 第 5 輪）。"""
    out: Dict[str, Dict] = _FinMap()
    failed = set()
    for mk in ("L", "O"):
        for kind in _KINDS:
            rows = _fin_rows(kind, table, mk)
            if rows is None or (kind == "ci" and not rows):   # 一般業一定有公司：空清單是來源異常，不可拿來清掉上一份（12/30）
                failed.add((mk, kind))
                continue
            for r in rows:
                c = _code(r)
                if c:
                    out[c] = dict(r, _kind=kind, _market=mk)
    if key == "income":                      # 只記有哪些代號，給站主看哪張表、哪幾家沒到；不影響這裡的結果
        from engine import checks
        checks.note_statement(out, failed)
    if len(failed) == 2 * len(_KINDS) or not out:
        raise _Failed("全部分區失敗")        # 快取層沿用整份舊資料並標過期（不刷新取得時間）
    try:                                      # 12/28：每季存一份（官方只給最新一季），只供畫面顯示；存檔失敗不影響這次的結果
        import fin_history
        fin_history.save(key, {c: _statement(key, r) for c, r in out.items()})
    except Exception as e:
        logger.warning(f"official_pack 財報存檔 {key}: {type(e).__name__}: {str(e)[:120]}")
    if failed:
        out.partial = True
        old = _cache.get(key)
        if old:
            for c, r in (old.get("data") or {}).items():
                if c not in out and (r.get("_market"), r.get("_kind")) in failed:
                    out[c] = dict(r, _stale_at=r.get("_stale_at") or old["at"])
    return out


def _income_top(r: Dict):
    """(收入, 收入的名稱, 毛利, 營業利益)，千元；依業別取對應科目。"""
    k = lambda *names: next((_num(r.get(n)) for n in names if _num(r.get(n)) is not None), None)
    kind = r.get("_kind")
    label = None
    # 依業別取「總收益」欄位（Codex 2026-12-02 最終審查：金控若照銀行公式相加會重複計入）：
    # - 銀行 basi：利息淨收益＋利息以外淨損益（fundamentals 已用彰銀 2801 驗證）
    # - 金控 fh：「利息以外淨收益」本身就是總收益（欄位名稱易誤導，fundamentals 已實測說明）
    # - 一般 ci／保險 ins／異業 mim：營業收入；證券 bd：收益
    if kind == "basi":
        a, b = k("利息淨收益"), k("利息以外淨損益")
        rev, label = ((a + b), "淨收益") if a is not None and b is not None else (None, None)
    elif kind == "fh":
        # ★ 2026-12-03：官方金控表欄名錯位一格，用 fundamentals.fh_income_fields 以帳務恆等式校正
        from fundamentals import fh_income_fields
        _fh = fh_income_fields(r)
        rev, label = (_fh["revenue"], "淨收益") if _fh else (None, None)
    elif kind == "bd":
        rev, label = k("收益"), "收益"
    elif kind == "mim":
        rev, label = k("收入", "營業收入"), "收入"
    else:
        rev = k("營業收入")
    gross = k("營業毛利（毛損）淨額", "營業毛利（毛損）")
    op = k("營業利益（損失）", "營業利益")
    if kind == "ins":                 # ★ 2026-12-03：IFRS 17 後保險業營收／營業利益欄位不具傳統意義，比率不算
        rev, gross, op = None, None, None
    return rev, label, gross, op


def _statement(key: str, r: Dict) -> Dict:
    """官方一列 → 逐季存檔用的欄位（千元；每股盈餘、每股淨值為元）。取不到的科目為 None。"""
    k = lambda *names: next((_num(r.get(n)) for n in names if _num(r.get(n)) is not None), None)
    q = str(r.get("季別") or r.get("Season") or "").strip()
    end = _qend(r.get("年度") or r.get("Year"), q)
    out = {"period": f"{end[:4]}Q{int(q)}" if end else None, "kind": r.get("_kind")}
    if key == "balance":
        return {**out, "assets": k("資產總計", "資產總額"), "liabilities": k("負債總計", "負債總額"), "equity": k("權益總計", "權益總額"),
                "equity_parent": k("歸屬於母公司業主之權益合計", "歸屬於母公司業主之權益"), "current_assets": k("流動資產"),
                "current_liabilities": k("流動負債"), "bvps": k("每股參考淨值")}
    rev, _label, gross, op = _income_top(r)
    pretax = k("稅前淨利（淨損）", "繼續營業單位稅前淨利（淨損）", "繼續營業單位稅前純益（純損）")
    if r.get("_kind") == "fh":                # 官方金控表欄名錯位一格，稅前以帳務恆等式校正過的為準
        from fundamentals import fh_income_fields
        pretax = (fh_income_fields(r) or {}).get("pretax")
    import industry_view
    fin = industry_view.parts(r.get("_kind"), r) or {}
    net, parent = k("本期淨利（淨損）", "本期稅後淨利（淨損）"), k("淨利（淨損）歸屬於母公司業主", "淨利（損）歸屬於母公司業主")
    if parent is None and k("淨利（淨損）歸屬於非控制權益", "淨利（損）歸屬於非控制權益") is None:
        parent = net                          # 沒有非控制權益的公司（多數保險公司），官方兩欄都留空：淨利全部屬於母公司
    return {**out, "interest": fin.get("interest"), "other_income": fin.get("other"), "provision": fin.get("provision"),
            "ins_reserve": fin.get("ins_reserve"), "oci": industry_view.oci(r), "revenue": rev, "gross": gross, "op": op, "cost": k("營業成本") if r.get("_kind") == "ci" else None,
            "opex": k("營業費用") if r.get("_kind") == "ci" else fin.get("opex"), "nonop": k("營業外收入及支出"),
            "pretax": pretax, "tax": k("所得稅費用（利益）"), "net": net,
            "net_parent": parent, "eps": k("基本每股盈餘（元）")}


def _income_map() -> Dict[str, Dict]:
    return _fin_map("income", "t187ap06")


def _balance_map() -> Dict[str, Dict]:
    return _fin_map("balance", "t187ap07")


def _row_st(r: Dict, st: Dict) -> Dict:
    """個股列若是沿用上一份的分區資料，標示過期與原取得時間；否則用整份快取的標示。"""
    at = r.get("_stale_at")
    return {"stale": True, "fetched_at": int(at)} if at else st


def income(code: str) -> Optional[Dict]:
    """官方綜合損益表：今年度截至最新一季的「累計」數字（官方 OpenAPI 只提供最新一期，不是單季）。
    一般業：營業收入、營業毛利（毛損）淨額、營業利益（損失）；金融業：利息淨收益＋利息以外淨損益＝淨收益。
    稅後淨利＝本期淨利（淨損）；EPS＝基本每股盈餘（元）。金額千元 → 元。"""
    _m, st = _cached_meta("income", _FIN_TTL, _income_map, empty_ok=True)
    r = _m.get(code)
    if not r:
        return None
    k = lambda *names: next((_num(r.get(n)) for n in names if _num(r.get(n)) is not None), None)
    kind = r.get("_kind")
    rev, label, gross, op = _income_top(r)
    net = k("本期淨利（淨損）", "本期稅後淨利（淨損）")
    # 12/28：每股盈餘只屬於母公司業主，和「本期淨利」（含非控制權益）不是同一個口徑；兩個都帶出去，畫面分開寫
    parent = k("淨利（淨損）歸屬於母公司業主", "淨利（損）歸屬於母公司業主")
    eps = k("基本每股盈餘（元）")
    q = str(r.get("季別") or r.get("Season") or "").strip()
    y = str(r.get("年度") or r.get("Year") or "").strip()
    end = _qend(y, q) if q in ("1", "2", "3", "4") else None      # 季別必須是 1～4（避免 0 變成第四季）
    if not end or (rev is None and net is None and eps is None):
        return None
    to_yuan = lambda v: v * 1000 if v is not None else None
    pos = rev is not None and rev > 0
    ytd = {"date": end, "revenue": to_yuan(rev), "gross": to_yuan(gross), "op": to_yuan(op), "net": to_yuan(net), "net_parent": to_yuan(parent), "eps": eps,
           "gm": round(gross / rev * 100, 1) if pos and gross is not None else None,
           "om": round(op / rev * 100, 1) if pos and op is not None else None,
           "nm": round(net / rev * 100, 1) if pos and net is not None else None}
    return {"ok": True, "fallback": "official", "cumulative": True, "quarters_in_ytd": int(q) if q.isdigit() else None,
            "date": end, "kind": kind, "ytd": ytd, "quarters": [], "latest": None, "eps_ttm": None,
            "revenue_label": label, "source": ("證交所" if r["_market"] == "L" else "櫃買中心") + " OpenAPI 綜合損益表（今年累計）",
            **_row_st(r, st), "error": None}


def balance(code: str) -> Optional[Dict]:
    """官方資產負債表（最新季末）：資產總計、負債總計、權益總計、流動資產／負債。千元 → 元。
    速動比需要存貨，官方簡表沒有 → 留空，不猜。"""
    _m, st = _cached_meta("balance", _FIN_TTL, _balance_map, empty_ok=True)
    r = _m.get(code)
    if not r:
        return None
    ta, tl, eq = _num(r.get("資產總計") or r.get("資產總額")), _num(r.get("負債總計") or r.get("負債總額")), _num(r.get("權益總計") or r.get("權益總額"))
    ca, cl = _num(r.get("流動資產")), _num(r.get("流動負債"))
    _q = str(r.get("季別") or r.get("Season") or "").strip()
    end = _qend(r.get("年度") or r.get("Year"), _q) if _q in ("1", "2", "3", "4") else None
    if not ta or not end:
        return None
    to_yuan = lambda v: v * 1000 if v is not None else None
    row = {"date": end, "assets": to_yuan(ta), "liabilities": to_yuan(tl), "equity": to_yuan(eq), "cash": None,
           "debt_ratio": round(tl / ta * 100, 1) if tl is not None else None,
           "current_ratio": round(ca / cl * 100, 1) if ca is not None and cl else None, "quick_ratio": None,
           "bvps": _num(r.get("每股參考淨值"))}
    return {"ok": True, "fallback": "official", "date": end, "kind": r.get("_kind"), "latest": row, "quarters": [row],
            "source": ("證交所" if r["_market"] == "L" else "櫃買中心") + " OpenAPI 資產負債表", **_row_st(r, st), "error": None}


# ───────── 月營收（最新一月）─────────
_REV_SRC = {"twse_openapi": "證交所 OpenAPI 月營收", "tpex_openapi": "櫃買中心 OpenAPI 月營收",
            "mops_sii": "公開資訊觀測站月營收", "mops_otc": "公開資訊觀測站月營收"}


def revenue(code: str) -> Optional[Dict]:
    """官方月營收（證交所 t187ap05_L／櫃買 mopsfin_t187ap05_O，經 fundamentals.fetch_monthly_revenue_map）。
    官方只給最新一個月：當月營收、去年同月、年增、月增、累計年增。千元 → 元。"""
    try:
        import fundamentals
        r = (fundamentals.fetch_monthly_revenue_map() or {}).get(code)
    except Exception as e:
        logger.warning(f"official_pack revenue: {e}")
        return None
    if not r or r.get("revenue") is None:
        return None
    import market_history
    ym = market_history._rev_period(r.get("period"))        # 月份不在 1～12 的不採用
    if not ym:
        return None
    rd = lambda v: round(v, 1) if v is not None else None
    m = {"ym": ym, "revenue": r["revenue"] * 1000, "yoy": rd(r.get("yoy_pct")), "mom": rd(r.get("mom_pct"))}
    return {"ok": True, "fallback": "official", "latest": m, "months": [m], "ytd_yoy": rd(r.get("cum_yoy_pct")),
            "yoy_3m_avg": None, "source": _REV_SRC.get(r.get("source"), "官方月營收") + "（最新一月）", "stale": bool(r.get("stale")), "error": None}


# ───────── 三大法人 ─────────
_TPEX_3I = "https://www.tpex.org.tw/openapi/v1/tpex_3insti_daily_trading"


def _lots_half_up(shares: float) -> int:
    """股→張：半張往遠離 0 進位（與上市 T86 存檔、FinMind 法人同一規則；Python round 是銀行家捨入，+500 股會變 0 張）。"""
    import math
    x = shares / 1000
    return int(math.copysign(math.floor(abs(x) + 0.5), x))


def _tpex_inst_map() -> Dict[str, Dict]:
    out = _tpex_inst_rows()
    try:                                             # 12/27：另存逐日歷史（官方只給最新一日），失敗不影響這次結果
        import market_history
        market_history.save_otc_inst(out)
    except Exception as e:
        logger.warning(f"official_pack 上櫃法人存檔: {type(e).__name__}")
    return out


def refresh_otc_inst() -> None:
    """排程用：不看快取，直接向櫃買中心要一次並存檔。拿到的比手上舊就不換快取；沒拿到照樣丟例外，由呼叫端決定何時再問。"""
    m = _tpex_inst_map()
    new = max((v["date"] for v in m.values()), default="")
    with _key_lock("tpex_inst"):
        old = (_cache.get("tpex_inst") or {}).get("data") or {}
        if m and new >= max((v["date"] for v in old.values()), default=""):
            _cache["tpex_inst"] = {"at": time.time(), "data": m}


def _tpex_inst_rows() -> Dict[str, Dict]:
    import inst_dealer
    out = {}
    for r in _get_list(_TPEX_3I):
        c = _code(r)
        if not c:
            continue
        g = lambda *ks: next((_num(r.get(k)) for k in ks if _num(r.get(k)) is not None), None)
        f1 = g("Foreign Investors include Mainland Area Investors (Foreign Dealers excluded)-Difference")
        f2 = g("ForeignDealers-Difference")
        tr = g("SecuritiesInvestmentTrustCompanies-Difference")
        dl = g("Dealers-Difference")
        tot = g("TotalDifference")
        d = str(r.get("Date") or "").strip()
        if None in (f1, tr, dl, tot) or not (d.isdigit() and len(d) == 7):
            continue
        # 外資口徑與上市 T86 存檔一致：外陸資（不含外資自營商）；外資自營商另列，不併入（Codex 最終審查）
        out[c] = {"date": f"{int(d[:3]) + 1911}-{d[3:5]}-{d[5:]}",
                  "foreign": _lots_half_up(f1), "trust": _lots_half_up(tr),
                  # 與上市、FinMind 同一個算法（inst_dealer：合計−外資−投信，含外資自營商；12/28 找錯，審查 8）
                  "dealer": inst_dealer.from_shares(tot, f1, tr), "total": _lots_half_up(tot),
                  "foreign_dealer": _lots_half_up(f2) if f2 is not None else None,
                  # 核對用：官方四個分項的原始股數相加，和官方合計差多少（正常是 0）。上面的自營商是相減出來的，拿它核對永遠會過
                  "gap": None if f2 is None else tot - f1 - f2 - tr - dl}
    return out


def chips(code: str, market: Optional[str] = None) -> Optional[Dict]:
    """上市：資料庫裡每天從證交所 T86 累積的逐日三大法人（股 → 張；自營商算法見 inst_dealer）。
    上櫃：櫃買中心 tpex_3insti_daily_trading（官方只給最新一日）。"""
    days: List[Dict] = []
    src = None
    st: Dict = {"stale": False}          # 只有實際採用櫃買資料時，才帶櫃買快取的過期標示（上市 T86 不受影響）
    if market != "OTC":
        try:
            from state_store import store
            from datetime import datetime, timedelta, timezone
            since = (datetime.now(timezone.utc) + timedelta(hours=8) - timedelta(days=45)).strftime("%Y-%m-%d")
            got = store.get_inst_since(since, code) or []
            import research_access
            import ui_data
            owner = research_access.allowed()
            try:                                                                                              # 1/2：轉載來源補上的日子，會員當成缺那一天
                bk = ui_data.backup_days(sorted({str(r["trade_date"])[:10] for r in got})) if got else set()
            except RuntimeError:                                                                              # 來源讀不到：會員維持顯示「—」（不得把來源不明當官方）；
                if not owner:                                                                                 # 站主本可看全部，照樣顯示資料，只省略「由 FinMind 補上」標註
                    raise
                bk = set()
            hide = bk if not owner else set()
            for r in got:
                if str(r["trade_date"])[:10] in hide:
                    continue
                f, t, tot = (_num(r.get(k)) for k in ("foreign_net", "trust_net", "total_net"))
                if None in (f, t, tot):
                    continue
                # inst_daily 存檔時已換算成「張」（data_fetcher T86 解析用 _lots）——不可再除以 1000（Codex 最終審查）
                days.append({"date": str(r["trade_date"])[:10], "foreign": int(f), "trust": int(t),
                             "dealer": inst_dealer.of(r), "total": int(tot)})
            src = ("本站逐日存檔（證交所 T86" + (f"；{'、'.join(sorted(bk))} 由 FinMind 補上）" if bk - hide else "）")) if days else None
        except Exception as e:
            logger.warning(f"official_pack chips TSE {code}: {e}")
    if not days and market != "TSE":
        _m, _st_tp = _cached_meta("tpex_inst", _CHIP_TTL, _tpex_inst_map)
        x = _m.get(code)
        if x:
            days, src, st = [x], "櫃買中心 OpenAPI 三大法人（最新一日）", _st_tp
    if not days:
        return None
    days.sort(key=lambda x: x["date"])
    # 12/16 系統審查：原本只看天數（≥5 天）就算「近 5 日合計／連續天數」，資料庫中間缺一天時，實際涵蓋 6 個交易日、
    # 連續天數跨過缺口，研究頁文字（「外資連續買超 8 天」）不實。改與 finmind_data.sec_chips 同規則：交易日曆上連續才算。
    try:
        from finmind_data import _chips_window_complete as _wc
    except Exception:
        _wc = lambda ds: False                       # 查不到日曆：保守視為不連續（不產生合計與連續天數）

    def streak(k):
        n, s, nxt = 0, 0, None
        for x in reversed(days):
            if nxt is not None and not _wc([x["date"], nxt]):
                break                                # 與後一筆之間缺交易日：連續天數到此為止
            nxt = x["date"]
            if x[k] > 0 and s >= 0:
                s, n = 1, n + 1
            elif x[k] < 0 and s <= 0:
                s, n = -1, n - 1
            else:
                break
        return n

    def window_sum(n):
        w = days[-n:]
        if len(w) < n or not _wc([x["date"] for x in w]):
            return None                              # 天數不足或中間缺交易日：不產生合計
        return {k: sum(x[k] for x in w) for k in ks}
    # 天數不足就不產生「近 5 日／近 20 日合計」與連續天數（Codex 最終審查：只有 1 天卻被當成近 5 日、還拿去評分）
    ks = ("foreign", "trust", "dealer", "total")
    return {"ok": True, "fallback": "official", "source": src, "date": days[-1]["date"], "days": days[-10:],
            "sum5": window_sum(5), "sum20": window_sum(20),
            "streak": {k: streak(k) for k in ("foreign", "trust", "dealer")} if len(days) >= 5 else None,
            "n_days": len(days), **st, "error": None}


# ───────── 股利（董事會決議）─────────
def _dividend_map() -> Dict[str, List[Dict]]:
    out: Dict[str, List[Dict]] = {}
    # 只用證交所 t187ap45_L（今年董事會決議）。櫃買 mopsfin_t187ap39_O 實測「出表日期 1100804」停在 2021 年未更新，
    # 拿來當股利紀錄會把多年前的配息當成最新 → 不採用（寧可留空）。
    for url in ("https://openapi.twse.com.tw/v1/opendata/t187ap45_L",):
        try:
            rows = _get_list(url)
        except Exception as e:
            logger.warning(f"official_pack dividend: {e}")
            continue
        for r in rows:
            c = _code(r)
            if not c:
                continue
            def g(*subs):
                # 12/16 系統審查：原本欄位對不到或全是空值時 sum() 回 0 → 顯示成「未配發」。改為沒有任何可解析值就回 None（「—」）
                vals = [_num(v) for k, v in r.items() if any(s in k for s in subs) and "(元/股)" in k]
                vals = [v for v in vals if v is not None]
                return sum(vals) if vals else None
            cash = g("現金股利", "發放之現金")
            stock = g("轉增資配股")
            if cash is None and stock is None:
                continue
            yr = str(r.get("股利年度") or "").strip()
            per = str(r.get("股利所屬年(季)度") or "").strip()
            out.setdefault(c, []).append({"period": (f"{yr}年" if per in ("", "年度") else f"{yr}年{per}") if yr else "", "date": None,
                                          "cash": round(cash, 4) if cash is not None else None,
                                          "stock": round(stock, 4) if stock is not None else None,
                                          "ex_cash": None, "ex_stock": None, "pay": None})
    return out


def dividend(code: str) -> Optional[Dict]:
    """官方股利分派（董事會決議）：證交所 t187ap45_L（只有今年度的決議）。每股現金／股票股利（元／股）。
    官方這兩張表沒有除權息日 → 留空（除權息日以個股頁「除權息」區塊的官方行事曆為準）。"""
    _m, st = _cached_meta("dividend", _FIN_TTL, _dividend_map)
    recs = _m.get(code)
    if not recs:
        return None
    return {"ok": True, "fallback": "official", "records": recs[-8:], "summary": None,
            "source": "證交所 OpenAPI 股利分派（今年董事會決議；不含過去年度）", "recent_only": True, **st, "error": None}


# ───────── 估值、融資融券、外資持股（★ 2026-12-02 #67：FinMind 額度不足時的官方補位）─────────
# 官方 OpenAPI 只有「最新一期」：只給當期數值、標 recent_only，不產生近一年區間／百分位，也不湊 5 日變化。
# 欄位以 2026-12-02 實際回應確認：
#   證交所 BWIBBU_ALL：Date(民國)／Code／PEratio／DividendYield／PBratio
#   櫃買 tpex_mainboard_peratio_analysis：Date／SecuritiesCompanyCode／PriceEarningRatio／YieldRatio／PriceBookRatio
#   證交所 MI_MARGN：股票代號／融資今日餘額／融資前日餘額／融資限額／融券今日餘額／融券前日餘額（單位：張；未附日期）
#   櫃買 tpex_mainboard_margin_balance：Date／MarginPurchaseBalance(PreviousDay)／MarginPurchaseQuota／ShortSaleBalance(PreviousDay)（張）
#   外資持股：company_info（證交所 MI_QFIIS／櫃買 tpex_3insti_qfii），只採官方來源
_TWSE_BWIBBU = "https://openapi.twse.com.tw/v1/exchangeReport/BWIBBU_ALL"
_TPEX_PER = "https://www.tpex.org.tw/openapi/v1/tpex_mainboard_peratio_analysis"
_TWSE_MARGN = "https://openapi.twse.com.tw/v1/exchangeReport/MI_MARGN"
_TPEX_MARGN = "https://www.tpex.org.tw/openapi/v1/tpex_mainboard_margin_balance"
_LATEST_TTL = 30 * 60
# ★ 2026-12-02（Codex 第 7 輪）：補位只在個股研究頁的請求裡執行，官方端點逾時不能久占查詢名額：
# 短逾時、不重試；失敗結果共用 2 分鐘（並行請求不重複等待）
_FAST_TIMEOUT = (4, 8)
_FAIL_TTL = 120


def _roc_iso(v) -> Optional[str]:
    """民國日期 1151201 → 2026-12-01；格式不對回 None（不猜日期）。"""
    v = str(v or "").strip()
    if v.isdigit() and len(v) == 7:
        return f"{int(v[:3]) + 1911}-{v[3:5]}-{v[5:]}"
    return None


def _pos(v) -> Optional[float]:
    return v if v is not None and v > 0 else None


_VAL_SRC = {"TSE": (_TWSE_BWIBBU, "Code", "PEratio", "DividendYield", "PBratio", "證交所 OpenAPI BWIBBU_ALL"),
            "OTC": (_TPEX_PER, "SecuritiesCompanyCode", "PriceEarningRatio", "YieldRatio", "PriceBookRatio", "櫃買中心 OpenAPI 本益比分析")}


def _valuation_map(market: str) -> Dict[str, Dict]:
    out: Dict[str, Dict] = {}
    url, ck, pe, yl, pb, src = _VAL_SRC[market]
    try:
        for r in _get_list(url, tries=1, timeout=_FAST_TIMEOUT):
            c = str(r.get(ck) or "").strip()
            d = _roc_iso(r.get("Date"))
            if not c or not d:
                continue                      # 沒有日期的列不採用（無法標示資料日）
            out.setdefault(c, {"date": d, "pe": _pos(_num(r.get(pe))), "pb": _pos(_num(r.get(pb))),
                               "yield": _num(r.get(yl)), "source": src})
    except Exception as e:
        logger.warning(f"official_pack valuation {src}: {e}")
    return out


_VAL_CACHE: Dict[str, Dict] = {}
_VAL_LOCK = threading.Lock()


def _valuation_latest() -> Dict[str, Dict[str, Dict]]:
    """估值最新一期 {市場: {代號: …}}：只用 30 分鐘內成功抓到的；抓取失敗不沿用舊資料（舊值不能標成「最新一期」，Codex PR #289 審查）。
    12/30 兩個市場分開記：原本只要一邊有資料就整份快取 30 分鐘，另一邊失敗也要等 30 分鐘才再試。"""
    def fresh(mk):
        c = _VAL_CACHE.get(mk)
        return bool(c) and time.time() - c["at"] < _LATEST_TTL

    def want():
        return [mk for mk in _VAL_SRC if not fresh(mk) and time.time() - _VAL_CACHE.get("fail_" + mk, {}).get("at", 0) >= _FAIL_TTL]
    # 剛失敗過的不再等待；已有請求在重抓：這次直接略過，不排隊等待（Codex 第 8 輪）
    if want() and _VAL_LOCK.acquire(blocking=False):
        try:
            for mk in want():
                data = _valuation_map(mk)
                _VAL_CACHE[mk if data else "fail_" + mk] = {"at": time.time(), "data": data}
        finally:
            _VAL_LOCK.release()
    return {mk: _VAL_CACHE[mk]["data"] for mk in _VAL_SRC if fresh(mk)}


def valuation(code: str) -> Optional[Dict]:
    x = next((m[code] for m in _valuation_latest().values() if code in m), None)
    if not x or (x["pe"] is None and x["pb"] is None):
        return None
    return {"ok": True, "fallback": "official", "recent_only": True, "date": x["date"],
            "per": {"cur": round(x["pe"], 2)} if x["pe"] is not None else None,
            "pbr": {"cur": round(x["pb"], 2)} if x["pb"] is not None else None,
            "yield": x["yield"], "n_days": None, "source": x["source"] + "（最新一期，無近一年區間）",
            "stale": False, "error": None}


_MARGIN_CACHE: Dict[str, Dict] = {}
_MARGIN_LOCK = threading.Lock()


def _margin_rows(market: str) -> Dict[str, Dict]:
    """單一市場最新一期融資融券。證交所 MI_MARGN 不附日期 → date=None；為避免把舊資料當成最新，
    這份不沿用失敗前的舊快取（只用 30 分鐘內成功抓到的）。"""
    c = _MARGIN_CACHE.get(market)
    if c and time.time() - c["at"] < _LATEST_TTL:
        return c["data"]
    if time.time() - _MARGIN_CACHE.get("fail_" + market, {}).get("at", 0) < _FAIL_TTL:
        return {}
    if not _MARGIN_LOCK.acquire(blocking=False):     # 已有請求在重抓：略過，不排隊等待
        return {}
    try:
        c = _MARGIN_CACHE.get(market)
        if c and time.time() - c["at"] < _LATEST_TTL:
            return c["data"]
        if time.time() - _MARGIN_CACHE.get("fail_" + market, {}).get("at", 0) < _FAIL_TTL:
            return {}
        out = _margin_fetch(market)
        if not out:
            _MARGIN_CACHE["fail_" + market] = {"at": time.time()}
        return out
    finally:
        _MARGIN_LOCK.release()


def _margin_fetch(market: str) -> Dict[str, Dict]:
    now = time.time()
    out: Dict[str, Dict] = {}
    try:
        if market == "TSE":
            for r in _get_list(_TWSE_MARGN, tries=1, timeout=_FAST_TIMEOUT):
                code = str(r.get("股票代號") or "").strip()
                mb, mp = _num(r.get("融資今日餘額")), _num(r.get("融資前日餘額"))
                sb, sp = _num(r.get("融券今日餘額")), _num(r.get("融券前日餘額"))
                if code and (mb is not None or sb is not None):      # 12/27：只有融資、沒有融券（多為 ETF）也收，缺的留空
                    out[code] = {"date": None, "mb": mb, "mp": mp, "sb": sb, "sp": sp, "lim": _num(r.get("融資限額")),
                                 "source": "證交所 OpenAPI MI_MARGN（最新一期，官方未附日期）"}
        else:
            for r in _get_list(_TPEX_MARGN, tries=1, timeout=_FAST_TIMEOUT):
                code = str(r.get("SecuritiesCompanyCode") or "").strip()
                mb, mp = _num(r.get("MarginPurchaseBalance")), _num(r.get("MarginPurchaseBalancePreviousDay"))
                sb, sp = _num(r.get("ShortSaleBalance")), _num(r.get("ShortSaleBalancePreviousDay"))
                d = _roc_iso(r.get("Date"))
                if code and d and (mb is not None or sb is not None):
                    out[code] = {"date": d, "mb": mb, "mp": mp, "sb": sb, "sp": sp, "lim": _num(r.get("MarginPurchaseQuota")),
                                 "source": "櫃買中心 OpenAPI 融資融券餘額（最新一期）"}
    except Exception as e:
        logger.warning(f"official_pack margin {market}: {e}")
    if out:
        _MARGIN_CACHE[market] = {"at": now, "data": out}
    return out


def margin(code: str, market: Optional[str] = None) -> Optional[Dict]:
    x = None
    for mk in (("TSE", "OTC") if market != "OTC" else ("OTC",)):
        if market == "TSE" and mk == "OTC":
            break
        x = _margin_rows(mk).get(code)
        if x:
            break
    if not x:
        return None
    mb, sb = (None if x[k] is None else int(x[k]) for k in ("mb", "sb"))
    last = {"date": x["date"], "margin": mb, "short": sb,
            "margin_chg": int(mb - x["mp"]) if mb is not None and x["mp"] is not None else None,
            "short_chg": int(sb - x["sp"]) if sb is not None and x["sp"] is not None else None,
            "ratio": round(sb / mb * 100, 1) if mb and sb is not None else None,
            "margin_limit": int(x["lim"]) if x["lim"] else None}
    out = {"ok": True, "fallback": "official", "recent_only": True, "date": x["date"], "days": [last], "latest": last,
           "source": x["source"], "stale": False, "error": None}
    if last["margin_limit"] and mb is not None:
        out["margin_use_pct"] = round(mb / last["margin_limit"] * 100, 1)
    return out


def foreign_hold(code: str) -> Optional[Dict]:
    try:
        import company_info
        # ★ 2026-12-02（Codex 第 8 輪）：補位只讀已在有效期內的外資持股快取，不在研究請求裡觸發（可能很慢的）官方抓取
        ent = company_info._cache.get("qfiis") or {}
        fresh = ent.get("data") if (time.time() - ent.get("at", 0) < company_info._TTL) else None
        x = (fresh or {}).get(str(code).strip()) if isinstance(fresh, dict) else None
    except Exception as e:
        logger.warning(f"official_pack foreign_hold {code}: {e}")
        return None
    if not x or x.get("source") == "finmind" or x.get("ratio") is None or x.get("stale"):
        return None                                 # 只採官方來源；抓取失敗沿用的舊快取（stale）不當成最新一期
    d8 = str(x.get("date") or "")
    d = f"{d8[:4]}-{d8[4:6]}-{d8[6:8]}" if d8.isdigit() and len(d8) == 8 else None
    if not d:
        return None                                 # 沒有日期就不補（無法標示資料日）
    last = {"date": d, "ratio": round(float(x["ratio"]), 2), "limit": x.get("ceiling")}
    return {"ok": True, "fallback": "official", "recent_only": True, "date": d, "latest": last, "days": [last],
            "source": "證交所 MI_QFIIS／櫃買 tpex_3insti_qfii（最新一期）", "stale": False, "error": None}


FALLBACKS = {"income": income, "balance": balance, "revenue": revenue, "dividend": dividend,
             "valuation": valuation, "foreign_hold": foreign_hold}


def fill(code: str, out: Dict, market: Optional[str] = None) -> List[str]:
    """把 stock_pack 結果裡失敗的區塊，用官方資料補上；回傳補上的區塊名稱。"""
    filled = []
    for name, fn in FALLBACKS.items():
        sec = out.get(name) or {}
        if sec.get("ok") or sec.get("na"):
            continue
        try:
            v = fn(code)
        except Exception as e:
            logger.warning(f"official_pack fill {name} {code}: {e}")
            v = None
        if v:
            v["primary_error"] = sec.get("error")
            out[name] = v
            filled.append(name)
    sec = out.get("margin") or {}
    if not sec.get("ok") and not sec.get("na"):
        try:
            v = margin(code, market)
        except Exception as e:
            logger.warning(f"official_pack fill margin {code}: {e}")
            v = None
        if v:
            v["primary_error"] = sec.get("error")
            out["margin"] = v
            filled.append("margin")
    sec = out.get("chips") or {}
    if not sec.get("ok") and not sec.get("na"):
        try:
            v = chips(code, market)
        except Exception as e:
            logger.warning(f"official_pack fill chips {code}: {e}")
            v = None
        if v:
            v["primary_error"] = sec.get("error")
            out["chips"] = v
            filled.append("chips")
    return filled


# ───────── 缺漏自動偵測統計（給系統健康頁與告警）─────────
_STATS: Dict[str, Dict] = {}        # section -> {"primary_fail": n, "filled": n, "still_missing": n}
_EVENTS: List[Dict] = []
_STATS_LOCK = threading.Lock()


def absent(code: str, fund_like: bool = False) -> Dict[str, str]:
    """官方整張表都讀到了、但裡面沒有這一檔 → {區塊: 原因}。表還沒讀到的不列（那才是真的讀取失敗，要再試）。"""
    out: Dict[str, str] = {}
    now = time.time()
    fin, dv = _cache.get("income") or {}, _cache.get("dividend") or {}
    row = (fin.get("data") or {}).get(code)
    if fund_like:
        out["dividend"] = "證交所、櫃買中心沒有提供基金類商品的配息彙總表"
    elif dv.get("data") and not dv.get("retry_at"):       # retry_at＝這次重抓失敗、沿用舊表：舊表沒有不代表現在沒有
        otc = (row or {}).get("_market") == "O" or code in ((_MARGIN_CACHE.get("OTC") or {}).get("data") or {})
        out["dividend"] = "櫃買中心沒有提供可用的股利彙總表" if otc else "官方的今年股利分派表沒有這一檔"
    if not fund_like and len(code) != 4:            # 特別股、存託憑證：官方公司財報與月營收表只列普通股
        for k, n in (("income", "財報"), ("balance", "資產負債表"), ("revenue", "月營收"), ("valuation", "本益比")):
            out[k] = f"官方{n}表只列普通股，沒有這一檔"
    ok = [c.get("data") if now - (c.get("at") or 0) < _LATEST_TTL else None
          for c in (_MARGIN_CACHE.get("TSE") or {}, _MARGIN_CACHE.get("OTC") or {})]
    if all(ok) and not any(code in m for m in ok):
        out["margin"] = "官方融資融券餘額表沒有這一檔"
    return out


def record(code: str, primary_failed: List[str], filled: List[str], still_missing: List[str]):
    """每次組個股資料都記一筆：主來源（FinMind）哪些區塊失敗、官方補上了哪些、最後仍缺哪些。"""
    with _STATS_LOCK:
        _EVENTS.append({"at": time.time(), "code": code, "failed": list(primary_failed), "filled": list(filled),
                        "missing": list(still_missing)})
        del _EVENTS[:-300]


def stats(window_sec: int = 3600) -> Dict:
    now = time.time()
    with _STATS_LOCK:
        ev = [e for e in _EVENTS if now - e["at"] <= window_sec]
    sec: Dict[str, Dict[str, int]] = {}
    for e in ev:
        for k, name in (("failed", "primary_fail"), ("filled", "filled"), ("missing", "still_missing")):
            for s_ in e[k]:
                sec.setdefault(s_, {"primary_fail": 0, "filled": 0, "still_missing": 0})[name] += 1
    n = len(ev)
    worst = max(((k, v["still_missing"]) for k, v in sec.items()), key=lambda x: x[1], default=(None, 0))
    return {"window_min": window_sec // 60, "packs": n, "sections": sec,
            "packs_with_missing": sum(1 for e in ev if e["missing"]),
            "missing_rate": round(sum(1 for e in ev if e["missing"]) / n * 100, 1) if n else None,
            "worst_section": worst[0], "worst_missing": worst[1],
            "recent_missing": [{"code": e["code"], "missing": e["missing"]} for e in ev if e["missing"]][-10:]}


def warm() -> None:
    """開機預熱：把會員個股頁用到的全市場官方表先抓好（每份只抓一次，之後照各自時效）。第一位打開的人不用等約一分鐘。"""
    for f in (income, balance, dividend, valuation):
        f("2330")
    margin("2330", "TSE"); margin("6488", "OTC")
    chips("6488", "OTC")
