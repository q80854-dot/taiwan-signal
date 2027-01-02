"""ETF 官方資料（2026-12-27）：每日淨值、每月實際費用率、每月配息；折溢價由本站計算。

來源是投信投顧公會的三個開放資料檔（政府資料開放授權條款第 1 版，提供機關：金管會證券期貨局），免金鑰、免費：
  nav  證券投資信託基金每日淨值   https://data.gov.tw/dataset/11109   每日；一個檔案裡每檔的淨值日期不同
  fee  境內基金各項費用資料       https://data.gov.tw/dataset/46443   每月一份，只給最新一個月
  div  境內基金配息資料           https://data.gov.tw/dataset/160547  每月一份，只給最新一個月，約落後一個月
另一個來源是集保結算所（同一份授權條款）：
  fnav 期貨信託基金淨值           https://data.gov.tw/dataset/11652   每日；黃金、原油、美元等期貨 ETF，一次給近一個月。公會的檔案沒有這些基金，費用與配息也沒有

原則：
- 官方只給最新一份，歷史靠每天自己存；沒存到的不補。
- 每個來源各自成功或失敗；失敗沿用上次的內容並標 stale，沒有就是 None（畫面顯示「—」）。
- 只有排程會連外；網頁請求只讀記憶體與資料庫。只供顯示，不接訊號、選股、評分、風控。
- 折溢價＝（官方收盤－淨值）÷淨值：只有淨值日與收盤日同一天、而且淨值是新臺幣計價才算，否則 None 並附原因。
- 費用率是「當月實際費用率（含交易成本）」：不乘 12，也不是年度的內扣費用率；連續滿 12 個月才加總。

儲存（都在 meta）：
  etf_official:nav｜fee｜div｜fnav  各來源的狀態與每檔最近值（網頁只讀這四個鍵）
  etf_official:closes           最近 15 個交易日的 ETF 官方收盤，約 90 KB（海外成分的淨值晚 1 天以上才公布，要等它來配對）
  etf_official_h:<代號>         單檔歷史：nav 最多 400 筆、fee 與 div 最多 36 個月
容量：每檔上限 400×36＋36×58＋36×44 ≒ 18 KB，360 檔 ≒ 6.5 MB（JSON 原文，資料庫壓縮前）；每檔有新淨值時才改寫一次。
"""
import csv
import io
import logging
import re
import threading
import time
from datetime import date, datetime, timedelta, timezone
from typing import Dict, List, Optional

import requests

logger = logging.getLogger(__name__)
_TPE = timezone(timedelta(hours=8))
_HEADERS = {"User-Agent": "opendata-client/1.0"}
_META, _HIST, _CLOSES = "etf_official:", "etf_official_h:", "etf_official:closes"
_BASE = "https://www.sitca.org.tw/MemberK0000/F/03/"
SOURCES: Dict[str, Dict] = {
    # lag：最新一期（日資料看日期、月資料看月底）最多落後幾天，超過就當成來源停止更新（日資料涵蓋春節長假）
    "nav": {"title": "證券投資信託基金每日淨值", "url": _BASE + "nav.csv", "page": "https://data.gov.tw/dataset/11109",
            "item": "etf_nav", "sid": "sitca_nav", "lag": 16},
    "fee": {"title": "境內基金各項費用資料", "url": _BASE + "46443投信投顧公會境內基金各項費用資料.csv",
            "page": "https://data.gov.tw/dataset/46443", "item": "etf_fee", "sid": "sitca_fee", "lag": 80},
    "div": {"title": "境內基金配息資料", "url": _BASE + "160547投信投顧公會境內基金配息資料.csv",
            "page": "https://data.gov.tw/dataset/160547", "item": "etf_div", "sid": "sitca_div", "lag": 80},
    "fnav": {"title": "期貨信託基金淨值", "url": "https://opendata.tdcc.com.tw/getOD.ashx?id=5-4", "org": "集保結算所",
             "page": "https://data.gov.tw/dataset/11652", "item": "etf_fnav", "sid": "tdcc_fnav", "lag": 16},
}
SOURCE = "投信投顧公會（政府資料開放授權條款第 1 版）"
WHY = {
    "no_nav": "官方開放資料沒有這一檔的淨值（例如代號字尾 K 的外幣受益憑證）",
    "fx": "不是新臺幣計價，不計算",
    "no_close": "還沒有和淨值同一天的官方收盤價",
    "split": "這段期間淨值有大幅跳動，可能是分割或合併，配息金額不能直接相加",
    "no_data": "還沒有取得這項資料",
    "fut": "公會的費用與配息檔不含期貨信託基金",
}
NAV_KEEP, MONTH_KEEP, CLOSE_KEEP = 400, 36, 15
MIN_NAV, MIN_FNAV, MIN_ROWS = 200, 8, 100             # 正常約 360 檔 ETF、1,100～1,600 筆基金；太少就當成檔案不完整，不採用
_RELOAD = 300                            # 秒；另一個程序寫入的資料最慢這麼久後讀到

_lock = threading.Lock()
_run_lock = threading.Lock()
# 來源 → {"at": 上次成功, "t": 上次嘗試, "err": 失敗原因或 None, "items": {代號: {...}}, 其他見各來源}
_mem: Dict[str, Dict] = {}
_state = {"loaded": False, "tried": 0.0}


class SourceError(Exception):
    """來源回的內容不能用（格式不符、筆數不足、被拒絕）。"""


def _today() -> date:
    return datetime.now(_TPE).date()


# ── 解析（純函式）────────────────────────────────────────────────
def _num(v) -> Optional[float]:
    try:
        f = float(str(v).replace(",", "").strip())
    except (TypeError, ValueError):
        return None
    return f if f == f and abs(f) != float("inf") else None


def _d8(v) -> Optional[str]:
    try:
        return datetime.strptime(str(v or "").strip(), "%Y%m%d").date().isoformat()
    except ValueError:
        return None


def _rows(raw: bytes, need, least: Optional[int] = None) -> List[dict]:
    try:
        rd = csv.DictReader(io.StringIO(raw.decode("utf-8-sig")))
    except UnicodeDecodeError:
        raise SourceError("編碼不是 UTF-8")
    miss = [c for c in need if c not in (rd.fieldnames or [])]
    if miss:
        raise SourceError("缺少欄位：" + "、".join(miss))
    out = [{k: (v or "").strip() for k, v in r.items() if isinstance(k, str) and not isinstance(v, list)} for r in rd]
    if len(out) < (MIN_ROWS if least is None else least):
        raise SourceError(f"只有 {len(out)} 筆，檔案可能不完整")
    return out


def _few_ok(now: Optional[datetime] = None) -> bool:
    """這次的檔案本來就可能只有少數幾檔（1/2 07:14：元旦休市，檔案只有 23 筆）：早上看前一天、下午以後看當天，那天沒有開市就是。
    行事曆無法確定時當成有開市（照舊要求完整）。"""
    import freshness
    now = now or datetime.now(_TPE).replace(tzinfo=None)
    try:
        return not freshness.is_trading_day(now - timedelta(days=1 if now.hour < 12 else 0), freshness._holiday_strict)
    except Exception:
        return False


def parse_nav(raw: bytes, few: bool = False) -> Dict[str, Dict]:
    """{代號: {"id": 基金統編, "ccy", "d", "nav"}}；只取 ETF（受益憑證代號 00 開頭）。未來日期、非正數的淨值不採用。
    官方沒有給淨值的（例如清算中，欄位是「-」）只留統編與幣別，nav 為 None；費用與配息仍靠它對代號。"""
    out, today = {}, _today().isoformat()
    for r in _rows(raw, ("日期", "基金統編", "基金淨值", "幣別", "受益憑證代號"), 1 if few else None):
        code, d, v = r["受益憑證代號"], _d8(r["日期"]), _num(r["基金淨值"])
        if not re.fullmatch(r"00[0-9A-Z]{2,5}", code) or not r["基金統編"]:
            continue
        ok = bool(d and d <= today and v and v > 0)
        if code not in out or (ok and (out[code]["d"] or "") < d):
            out[code] = {"id": r["基金統編"], "ccy": r["幣別"], "d": d if ok else None, "nav": v if ok else None}
    n = sum(1 for v in out.values() if v["nav"])
    if n < MIN_NAV and not (few and (n or not out)):       # 休市日：可以一檔 ETF 都沒有，但有列出來的不能全部讀不到淨值
        raise SourceError(f"只解析出 {n} 檔 ETF 的淨值")
    return out


def parse_fnav(raw: bytes) -> Dict[str, Dict]:
    """{代號: {"ccy", "rows": [[日期, 淨值], …舊到新]}}；只取 ETF（基金代碼 00 開頭）。未來日期、非正數不採用。"""
    out, today = {}, _today().isoformat()
    for r in _rows(raw, ("基金代碼", "計價幣別", "淨值", "淨值日")):
        code, d, v = r["基金代碼"], _d8(r["淨值日"]), _num(r["淨值"])
        if re.fullmatch(r"00[0-9A-Z]{2,5}", code) and d and d <= today and v and v > 0:
            out.setdefault(code, {"ccy": r["計價幣別"], "by": {}})["by"][d] = v
    if len(out) < MIN_FNAV:
        raise SourceError(f"只解析出 {len(out)} 檔期貨 ETF 的淨值")
    return {c: {"ccy": x["ccy"], "rows": [[d, x["by"][d]] for d in sorted(x["by"])]} for c, x in out.items()}


def parse_fee(raw: bytes, ids: Dict[str, str]) -> Dict[str, List[list]]:
    """{代號: [[月份, 合計, 交易成本, 經理費, 保管費, 其他], …]}，單位都是 %（當月）。
    費用檔以整檔基金計（統編 8 碼）；同一檔基金分幣別上市的 ETF（統編多一個字母）共用同一筆。"""
    by: Dict[str, List[str]] = {}
    for code, i in ids.items():
        by.setdefault(i[:8], []).append(code)
    names = ("月手續費", "月交易稅", "月經理費", "月保管費", "月保證費", "月其他費用", "合計")
    out: Dict[str, List[list]] = {}
    for r in _rows(raw, ("年月", "基金統編", *(n + "_比率" for n in names))):
        ym, v = r["年月"], [_num(r[n + "_比率"]) for n in names]
        if r["基金統編"] not in by or not re.fullmatch(r"20\d\d(0[1-9]|1[0-2])", ym) or None in v or not -5 <= v[6] <= 20:
            continue
        row = [f"{ym[:4]}-{ym[4:]}", v[6], round(v[0] + v[1], 5), v[2], v[3], round(v[4] + v[5], 5)]
        for code in by[r["基金統編"]]:
            out.setdefault(code, []).append(row)
    if not out:
        raise SourceError("沒有對到任何一檔 ETF")
    return out


def parse_div(raw: bytes, ids: Dict[str, str]) -> Dict:
    """{"rows": {代號: [[除息日, 每單位金額, 幣別, 發放日], …]}, "months": [檔案涵蓋的月份], "unmapped": [對不到代號的 ETF 名稱]}。
    涵蓋的月份看整份檔案（所有基金）的除息日，而且那個月要已經過完；沒配息的 ETF 不會出現在檔案裡。"""
    by, cnt, now = {i: c for c, i in ids.items()}, {}, _today().isoformat()[:7]
    out: Dict[str, List[list]] = {}
    lost = []
    for r in _rows(raw, ("基金類型", "基金統編", "基金名稱", "配息幣別", "除息日", "收益分配發放日", "每單位分派金額")):
        ex, v, code = _d8(r["除息日"]), _num(r["每單位分派金額"]), by.get(r["基金統編"])
        if not ex:
            continue
        cnt[ex[:7]] = cnt.get(ex[:7], 0) + 1
        if code and v is not None and v > 0:
            out.setdefault(code, []).append([ex, v, r["配息幣別"], _d8(r["收益分配發放日"])])
        elif not code and r["基金類型"][:2] in ("AH", "AL"):      # 公會的類型代號：AH 指數股票型、AL 主動式 ETF
            lost.append(r["基金名稱"])
    if not out:
        raise SourceError("沒有對到任何一檔 ETF")
    return {"rows": out, "months": sorted(m for m, n in cnt.items() if n >= MIN_ROWS and m < now), "unmapped": lost[:20]}


def _prev_month(m: str, n: int = 1) -> str:
    k = int(m[:4]) * 12 + int(m[5:]) - 1 - n
    return f"{k // 12}-{k % 12 + 1:02d}"


def run_start(months: List[str]) -> Optional[str]:
    """最近一段連續月份的起點，最多往前 12 個月；中間漏掉一個月就從漏掉之後重算。"""
    if not months:
        return None
    have, m, n = set(months), max(months), 1
    while n < 12 and _prev_month(m) in have:
        m, n = _prev_month(m), n + 1
    return m


def _split_day(pts: List[list]) -> Optional[str]:
    """淨值一天之內變成 1.5 倍以上或三分之二以下：當成分割或合併，回傳最近一次的日期。"""
    for a, b in zip(reversed(pts[:-1]), reversed(pts[1:])):
        if not 2 / 3 < b[1] / a[1] < 1.5:
            return b[0]
    return None


# ── 抓取與儲存（只有排程會呼叫）──────────────────────────────────────
def _get(url: str, cap: int = 5_000_000) -> bytes:
    from engine import client
    return client.twice(lambda: _get_once(url, cap), url)      # 1/1：一天只排幾次，一次短暫斷線就少一天的淨值


def _get_once(url: str, cap: int) -> bytes:
    with requests.get(url, headers=_HEADERS, timeout=(8, 40), stream=True) as r:
        if r.status_code != 200:
            raise SourceError(f"HTTP {r.status_code}")
        out, n = [], 0
        for ch in r.iter_content(65536):
            n += len(ch)
            if n > cap:
                raise SourceError(f"檔案超過上限（{cap} bytes）")
            out.append(ch)
        return b"".join(out)


def official_closes(universe: List[dict]) -> Dict[str, Dict[str, float]]:
    """{日期: {代號: 收盤}}：只收證交所、櫃買日行情當天有成交的 ETF（有官方成交金額）；盤中值、參考價、即時報價都不收。"""
    from stock_universe import quote_phase
    out: Dict[str, Dict[str, float]] = {}
    for s in universe or []:
        code, px, d = str(s.get("code") or ""), s.get("close"), s.get("quote_date")
        if not code.startswith("00") or not s.get("is_etf") or not px or px <= 0 or not d or not (s.get("trade_value") or 0) > 0:
            continue
        if s.get("live") or s.get("phase_unknown") or s.get("price_is_ref") or s.get("no_trade_today") or quote_phase(s) != "close":
            continue
        out.setdefault(d, {})[code] = px
    return out


def _universe() -> List[dict]:
    from stock_universe import build_full_universe
    return build_full_universe()


def _closes() -> Dict[str, Dict[str, float]]:
    """已存的加上這次讀到的官方收盤，留最近 15 個交易日。行情讀不到不影響淨值本身。"""
    from state_store import store
    st, old = store.read_meta(_CLOSES)
    if st == "error":
        raise SourceError("資料庫無法讀取已存的收盤價")
    days = dict(old or {})
    try:
        for d, m in official_closes(_universe()).items():
            days[d] = {**(days.get(d) or {}), **m}
    except Exception as e:
        logger.warning(f"etf_official 收盤價本次無法讀取：{type(e).__name__}")
    days = {d: days[d] for d in sorted(days)[-CLOSE_KEEP:]}
    if days != (old or {}):
        store.set_meta(_CLOSES, days)
    return days


def _merge(kind: str, new: Dict[str, List[list]], keep, each=None) -> None:
    """把這次的列併進單檔歷史（同一期以新的為準）；keep(列) 決定留哪些，each(代號, 列, 整份歷史) 供呼叫端做摘要。
    分批讀寫：一次 60 檔，不把全部歷史同時放進記憶體；讀不到就中止，不用部分資料蓋掉歷史。"""
    from state_store import store
    codes = sorted(new)
    for i in range(0, len(codes), 60):
        part = codes[i:i + 60]
        st, got = store.read_metas([_HIST + c for c in part])
        if st != "ok":
            raise SourceError("資料庫無法讀取已存的歷史，這次先不寫")
        put = {}
        for c in part:
            rec = got.get(_HIST + c) or {}
            old = rec.get(kind) or []
            m = {r[0]: r for r in old}
            for r in new[c]:                             # 這次沒有的欄位（例如還沒配到的收盤價）保留已存的
                m[r[0]] = [a if a is not None else b for a, b in zip(r, m[r[0]])] if r[0] in m else r
            rows = keep(c, [m[k] for k in sorted(m)])
            if rows != old:
                rec[kind] = rows
                put[_HIST + c] = rec
            if each:
                each(c, rows, rec)
        if put and not store.set_meta_many(put):
            raise SourceError("歷史寫入資料庫失敗")


def _nav_keep(closes: Dict):
    def keep(c, rows):
        rows = rows[-NAV_KEEP:]
        return rows[:-CLOSE_KEEP] + [[r[0], r[1], (closes.get(r[0]) or {}).get(c, r[2])] for r in rows[-CLOSE_KEEP:]]
    return keep


def _refresh_fnav(old: Dict) -> Dict:
    got, closes = parse_fnav(_get(SOURCES["fnav"]["url"])), _closes()
    cut, items = (_today() - timedelta(days=400)).isoformat(), dict(old.get("items") or {})

    def each(c, rows, _rec):
        items[c] = {"ccy": got[c]["ccy"], "d": rows[-1][0], "nav": rows[-1][1], "close": rows[-1][2], "split": _split_day(rows)}
    _merge("nav", {c: [[d, v, None] for d, v in x["rows"]] for c, x in got.items()}, _nav_keep(closes), each)
    return {"items": {c: v for c, v in items.items() if v["d"] >= cut}, "period": max(x["rows"][-1][0] for x in got.values())}


def _refresh_nav(old: Dict) -> Dict:
    got, closes = parse_nav(_get(SOURCES["nav"]["url"]), few=bool(old.get("items")) and _few_ok()), _closes()
    items = dict(old.get("items") or {})
    cut, keep = (_today() - timedelta(days=400)).isoformat(), _nav_keep(closes)

    def each(c, rows, _rec):
        items[c] = {"id": got[c]["id"], "ccy": got[c]["ccy"], "d": rows[-1][0], "nav": rows[-1][1], "close": rows[-1][2], "split": _split_day(rows)}
    ok = {c: v for c, v in got.items() if v["nav"]}
    _merge("nav", {c: [[v["d"], v["nav"], None]] for c, v in ok.items()}, keep, each)
    items = {c: v for c, v in items.items() if v["d"] >= cut}      # 下市很久的不再列
    few = len(ok) < MIN_NAV                                        # 休市日只有少數幾檔：其餘沿用，整份的日期不往前推
    return {"items": items, "ids": {**((old.get("ids") or {}) if few else {}), **{c: v["id"] for c, v in items.items()}, **{c: v["id"] for c, v in got.items()}},
            "period": old["period"] if few else max(v["d"] for v in ok.values())}


def _ids() -> Dict[str, str]:
    ids = (_mem.get("nav") or {}).get("ids") or {}
    if not ids:
        raise SourceError("還沒有淨值檔，無法把基金統編對到 ETF 代號")
    return ids


def _keep_months(_c, rows: List[list]) -> List[list]:
    cut = _prev_month(rows[-1][0][:7], MONTH_KEEP - 1)
    return [r for r in rows if r[0][:7] >= cut]


def _refresh_fee(old: Dict) -> Dict:
    ids = _ids()
    got = parse_fee(_get(SOURCES["fee"]["url"]), ids)
    items = {c: v for c, v in (old.get("items") or {}).items() if c in ids}

    def each(c, rows, _rec):
        a = run_start([r[0] for r in rows])
        run = [r for r in rows if r[0] >= a]
        items[c] = {"row": rows[-1], "y": round(sum(r[1] for r in run), 5) if len(run) == 12 else None}
    _merge("fee", got, _keep_months, each)
    return {"items": items, "period": max(v["row"][0] for v in items.values())}


def _refresh_div(old: Dict) -> Dict:
    ids = _ids()
    got = parse_div(_get(SOURCES["div"]["url"]), ids)
    months = sorted(set(old.get("months") or []) | set(got["months"]))[-MONTH_KEEP:]
    if not months:
        raise SourceError("檔案裡沒有已過完的完整月份")
    a, b, items = run_start(months), months[-1], {}
    known = set(got["rows"]) | {c for c in (old.get("items") or {}) if c in ids}

    def each(c, rows, _rec):
        w = [r for r in rows if a <= r[0][:7] <= b]
        ccy = {r[2] for r in w}
        items[c] = {"ex": rows[-1], "n": len(w), "sum": round(sum(r[1] for r in w), 6), "ccy": ccy.pop() if len(ccy) == 1 else None,
                    "first": w[0][0] if w else None}
    # 以前配過、這個月沒配的也要重算（視窗往後移了）
    _merge("div", {c: got["rows"].get(c, []) for c in known}, lambda c, rows: _keep_months(c, rows) if rows else rows,
           lambda c, rows, rec: each(c, rows, rec) if rows else None)
    if got["unmapped"]:
        logger.warning("etf_official 配息檔有對不到代號的 ETF：" + "、".join(got["unmapped"]))
    return {"items": items, "months": months, "from": a, "to": b, "unmapped": got["unmapped"], "period": b}


_REFRESH = {"nav": _refresh_nav, "fee": _refresh_fee, "div": _refresh_div, "fnav": _refresh_fnav}


def _load(force: bool = False) -> bool:
    """從資料庫讀回上次的結果，之後每 _RELOAD 秒再讀一次；讀不到時 60 秒內不重試（已有內容就照用）。"""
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
            if isinstance(v, dict) and (v.get("t") or 0) > (_mem.get(s) or {}).get("t", 0):
                _mem[s] = v
        _state["loaded"] = True
    return True


def _crawl(src: str, status: str, as_of=None, ms=None, err=None) -> None:
    try:
        import crawler
        crawler.note(SOURCES[src]["item"], SOURCES[src]["sid"], status, as_of=as_of, ms=ms, err=err)
    except Exception:
        pass


def refresh(only=None, max_age_h: float = 0) -> Dict[str, str]:
    """抓一輪（only：來源清單，None 為全部；淨值一定最先，費用與配息要靠它對代號）。max_age_h>0 時，上次成功未滿這個
    時數的略過（開機補抓用）。被拒絕（403／429）就停，同一台主機的其他檔案這一輪也不抓（其他主機照抓）。回 {來源: ok／skip／失敗原因}。"""
    if not _run_lock.acquire(blocking=False):
        return {}
    try:
        if not _load(force=not _state["loaded"]):
            raise SourceError("資料庫無法讀取上次的資料，這一輪先不抓（避免用部分資料蓋掉歷史）")
        from state_store import store
        out: Dict[str, str] = {}
        n, blocked = 0, set()
        for s in SOURCES:
            if only and s not in only or SOURCES[s].get("org") in blocked:
                continue
            old = _mem.get(s) or {}
            if max_age_h and time.time() - (old.get("at") or 0) < max_age_h * 3600:
                out[s] = "skip"
                continue
            if n:
                time.sleep(2.0)
            n, t0 = n + 1, time.time()
            try:
                now = round(time.time())
                rec = {"at": now, "t": now, "err": None, **_REFRESH[s](old)}
                if not store.set_meta(_META + s, rec):
                    logger.warning(f"etf_official {s} 寫入資料庫失敗，先留在記憶體")
                with _lock:
                    _mem[s] = rec
                out[s] = "ok"
                _crawl(s, "ok", as_of=rec["period"], ms=(time.time() - t0) * 1000)
            except Exception as e:
                msg = f"{type(e).__name__}: {str(e)[:160]}"
                rec = {**old, "t": round(time.time()), "err": msg}      # 值與取得時間不動，只記下這次沒抓到
                with _lock:
                    _mem[s] = rec
                store.set_meta(_META + s, rec)
                out[s] = msg
                logger.warning(f"etf_official {s} 失敗：{msg}")
                stop = "HTTP 403" in msg or "HTTP 429" in msg
                _crawl(s, "blocked" if stop else "error", err=msg)
                if stop:
                    blocked.add(SOURCES[s].get("org"))
        return out
    finally:
        _run_lock.release()


# ── 給網頁的內容（只讀記憶體與資料庫，不連外）──────────────────────────────
def _overdue(src: str) -> bool:
    p = (_mem.get(src) or {}).get("period")
    if not p:
        return False
    end = date.fromisoformat(p) if len(p) == 10 else date.fromisoformat(_prev_month(p, -1) + "-01") - timedelta(days=1)
    return (_today() - end).days > SOURCES[src]["lag"]


def _stale(src: str) -> bool:
    m = _mem.get(src) or {}
    return bool(m.get("at")) and (bool(m.get("err")) or time.time() - m["at"] > 36 * 3600 or _overdue(src))


def _premium(nav, close, ccy) -> tuple:
    """(折溢價 %, 沒有值的原因)。正數＝溢價（市價高於淨值）。"""
    if not nav:
        return None, "no_nav"
    if ccy != "TWD":
        return None, "fx"
    if not close:
        return None, "no_close"
    return round((close - nav) / nav * 100, 2), None


def _fields(code: str) -> Dict:
    nav, fee, div, fnav = (((_mem.get(s) or {}).get("items") or {}).get(code) for s in ("nav", "fee", "div", "fnav"))
    fut = not nav and bool(fnav)
    nav, fee, cov = nav or fnav or {}, fee or {}, _mem.get("div") or {}
    prem, why = _premium(nav.get("nav"), nav.get("close"), nav.get("ccy"))
    if not nav and not (_mem.get("nav") or {}).get("items"):
        why = "no_data"
    row = fee.get("row") or [None] * 6
    o = {"nav": nav.get("nav"), "nav_date": nav.get("d"), "nav_ccy": nav.get("ccy"),
         "premium_pct": prem, "premium_close": nav.get("close") if prem is not None else None, "premium_why": why,
         "fee_pct": row[1], "fee_month": row[0], "fee_12m_pct": fee.get("y"), "fee_why": None,
         "div_sum": None, "div_n": None, "div_from": None, "div_to": None, "div_why": None,
         "last_ex_date": None, "last_ex_cash": None, "last_ex_ccy": None}
    if fut:                                                           # 公會的檔案本來就沒有期貨信託：不是還沒取得，也不是沒有配息
        o["div_why"] = o["fee_why"] = "fut"
    elif not cov.get("to") or why == "no_data":
        o["div_why"] = "no_data"
    elif code not in ((_mem.get("nav") or {}).get("ids") or {}):      # 不在公會的檔案裡：沒有紀錄不等於沒有配息
        o["div_why"] = "no_nav"
    else:
        o.update(div_from=cov["from"], div_to=cov["to"])
        d = div or {"n": 0, "sum": 0.0, "ccy": "TWD", "first": None}
        if d["n"] and d["ccy"] != "TWD":
            o["div_why"] = "fx"
        elif d["first"] and nav.get("split") and d["first"] < nav["split"]:
            o["div_why"] = "split"
        else:
            o.update(div_sum=d["sum"], div_n=d["n"])
        if div:
            o.update(last_ex_date=div["ex"][0], last_ex_cash=div["ex"][1], last_ex_ccy=div["ex"][2])
    return o


def _ready() -> bool:
    return bool(_load() or _mem)


def info() -> Optional[Dict]:
    """整份的狀態、文字說明與出處；還讀不到資料庫、記憶體也沒有時回 None。"""
    if not _ready():
        return None
    with _lock:
        d = _mem.get("div") or {}
        st = {s: {"at": (_mem.get(s) or {}).get("at"), "stale": _stale(s), "period": (_mem.get(s) or {}).get("period")} for s in SOURCES}
    st["div"].update({"from": d.get("from"), "to": d.get("to"),
                      "full": bool(d.get("to")) and d["from"] == _prev_month(d["to"], 11)})
    return {"source": SOURCE, "status": st, "why": WHY, "attribution": attribution(), "labels": {
        "nav": "淨值", "premium": "折溢價（自行計算）", "fee": "當月實際費用率（含交易成本）",
        "fee_12m": "近 12 個月實際費用率（逐月加總）",
        "div": "近 12 個月配息" if st["div"]["full"] else "配息累計" + (f"（自 {d['from']} 起）" if d.get("from") else "")}, "notes": {
        "premium": "（官方收盤－淨值）÷淨值，由本站計算；只用同一天的淨值與收盤。成分在海外的 ETF，淨值用當地收盤價計算，和台股收盤的時間不同。",
        "fee": "公會公布的單月數字，含手續費與交易稅；不是年費率，不能乘 12，也不是公開說明書上的經理費。部分 ETF 的官方合計和細項相加不同，以官方合計為準。",
        "div": "依除息日累計公會每月公布的配息；最近一個月要等公會公布。金額沒有還原分割。"}}


def attach(items: List[dict]) -> List[dict]:
    """ETF 專區：每列加上官方淨值、費用、配息欄位。"""
    if _ready():
        with _lock:
            for r in items:
                r.update(_fields(r["code"]))
    return items


def detail(code: str) -> Optional[Dict]:
    """個股頁（ETF）：同一組欄位，加費用細項、逐月費用、逐次配息、淨值與折溢價歷史。"""
    i = info()
    if i is None:
        return None
    from state_store import store
    with _lock:
        o = _fields(code)
    st, h = store.read_meta(_HIST + code)
    h = h or {}
    if o["fee_why"] == "fut":
        i["status"]["nav"] = i["status"]["fnav"]
    fees = [{"month": r[0], "total": r[1], "trade": r[2], "manage": r[3], "custody": r[4], "other": r[5],
             "parts_match": abs(sum(r[2:6]) - r[1]) <= 0.0002} for r in h.get("fee") or []]
    return {**o, **i, "history_failed": st == "error", "fee_detail": fees[-1] if fees else None, "fee_history": fees,
            "div_history": [{"ex_date": r[0], "cash": r[1], "ccy": r[2], "pay_date": r[3]} for r in h.get("div") or []],
            "nav_history": [[r[0], r[1], _premium(r[1], r[2], o["nav_ccy"])[0]] for r in h.get("nav") or []]}


def attribution() -> List[Dict]:
    """授權條款要求的出處；沒有標示視為沒有取得授權，畫面一定要顯示。"""
    y = _today().year
    t = "、".join(f"「{m['title']}」" for m in SOURCES.values() if not m.get("org"))
    return [{"t": f"金融監督管理委員會證券期貨局 {y} 年 {t}（投信投顧公會）、「{SOURCES['fnav']['title']}」（集保結算所）。此開放資料依政府資料開放授權條款第 1 版進行公眾釋出，"
                  "使用者於遵守本條款各項規定之前提下，得利用之。折溢價與累計由本站計算。",
             "u": "https://data.gov.tw/license", "l": "政府資料開放授權條款第 1 版"}]


def problems() -> List[str]:
    """給站主告警用：超過 36 小時沒成功、從來沒成功、內容停止更新、有對不到代號的 ETF。"""
    out = []
    for s, m in SOURCES.items():
        r = _mem.get(s) or {}
        why, org = f"（{r['err']}）" if r.get("err") else "", m.get("org") or "投信投顧公會"
        if not r.get("at"):
            if why:
                out.append(f"{org}「{m['title']}」還沒有成功抓過{why}")
        elif time.time() - r["at"] > 36 * 3600:
            out.append(f"{org}「{m['title']}」超過 36 小時沒有抓成功{why}")
        elif _overdue(s):
            out.append(f"{org}「{m['title']}」最新一期停在 {r['period']}，檔案網址可能換了")
    lost = (_mem.get("div") or {}).get("unmapped")
    if lost:
        out.append("配息檔有對不到代號的 ETF：" + "、".join(lost[:5]))
    return out


def _reset_for_test() -> None:
    with _lock:
        _mem.clear()
        _state.update(loaded=False, tried=0.0)
