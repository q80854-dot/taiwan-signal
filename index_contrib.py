"""權值股監控：上市個股對「發行量加權股價指數」（加權指數）的貢獻點數。

★ 2026-12-06 站主要求：「新增權值股監控，看每檔貢獻多少點數在大盤指數上；每筆資料要做完整性驗證；資料來源要官方或權威。」
只做顯示，不影響選股、評分、風控。

資料來源（全部是臺灣證券交易所官方公開資料，同一個交易日）：
  ① 個股收盤價與漲跌價差：證交所 OpenAPI exchangeReport/STOCK_DAY_ALL；落後或取不到時改用證交所報表
     /rwd/zh/afterTrading/STOCK_DAY_ALL（主機 www 失敗會自動改用 wwwc）。
  ② 加權指數收盤與漲跌點數：證交所 OpenAPI exchangeReport/MI_INDEX；備援為報表 /rwd/zh/afterTrading/MI_INDEX?type=IND。
  ③ 已發行普通股數：證交所 OpenAPI opendata/t187ap03_L（上市公司基本資料，經 company_info 快取）。

計算方式（估算，不是證交所公布的數字；證交所沒有公布逐檔貢獻點數）：
  前一日參考價 P0 = 收盤價 − 漲跌價差（漲跌價差是相對當日參考價，除權息日已扣除權息，與指數的除權息處理一致）
  市值權重 w_i = P0_i × 已發行股數_i ÷ Σ(P0 × 已發行股數)          （只算上市普通股：4 碼數字代號，不含 ETF、特別股、TDR）
  貢獻點數 = 前一日加權指數 × w_i × （收盤價 ÷ P0 − 1）
加權指數本身以「發行量」加權，和這裡的權重口徑相同；誤差來自已發行股數的更新時點、當日無成交股、
指數成分的例外處理（例如全額交割股）。所以每次都把「全部貢獻加總」和「證交所公布的指數漲跌點數」對帳，
差距寫在結果裡，前端一定顯示，不把估算偽裝成官方數字。
"""
import csv
import io
import logging
import re
import threading
import time
from typing import Dict, List, Optional, Tuple

import requests

logger = logging.getLogger(__name__)

DAY_ALL_OPENAPI = "https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL"
DAY_ALL_REPORT = "https://www.twse.com.tw/rwd/zh/afterTrading/STOCK_DAY_ALL?response=json"
INDEX_OPENAPI = "https://openapi.twse.com.tw/v1/exchangeReport/MI_INDEX"
INDEX_REPORT = "https://www.twse.com.tw/rwd/zh/afterTrading/MI_INDEX?response=json&type=IND"
INDEX_NAME = "發行量加權股價指數"
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; taiwan-signal/1.0)", "Accept": "application/json,text/csv,*/*"}

SRC_LABEL = {
    "openapi_day": "證交所 OpenAPI 每日收盤行情（STOCK_DAY_ALL）",
    "report_day": "證交所 每日收盤行情報表（STOCK_DAY_ALL）",
    "openapi_idx": "證交所 OpenAPI 大盤統計資訊（MI_INDEX）",
    "report_idx": "證交所 每日收盤行情－價格指數報表（MI_INDEX）",
    "profile": "證交所 OpenAPI 上市公司基本資料（t187ap03_L）已發行普通股數",
}

# 對帳門檻：全部貢獻加總和官方指數漲跌點數的差距
PASS_PTS, PASS_PCT = 3.0, 5.0      # |差距| ≤ max(3 點, 漲跌點數 5%) → 對帳通過
WARN_PCT = 12.0                    # ≤ 12% → 差距偏大（仍顯示，標示）；更大 → 對帳失敗（前端只顯示權重，不顯示點數）
LIMIT_PCT = 10.5                   # 台股一般漲跌幅限制 10%；超過視為資料異常（新上市前 5 日無漲跌幅限制，另外標示）
TOP_N = 30
_TTL_OK = 900                      # 資料已是應有的最新交易日：15 分鐘
_TTL_BEHIND = 300                  # 官方還沒更新到應有的交易日：5 分鐘再試
_TTL_FAIL = 120

_cache = {"at": 0.0, "data": None, "ttl": 0}
_lock = threading.Lock()


# ───────────────────────── 解析 ─────────────────────────
def _num(v) -> Optional[float]:
    try:
        s = str(v).replace(",", "").strip()
        if s in ("", "--", "-", "---", "X", "除權息"):
            return None
        x = float(s)
        return x if x == x else None
    except Exception:
        return None


def _roc_to_iso(s) -> Optional[str]:
    s = re.sub(r"\D", "", str(s or ""))
    if len(s) == 7:
        return f"{int(s[:3]) + 1911}-{s[3:5]}-{s[5:]}"
    if len(s) == 8:
        return f"{s[:4]}-{s[4:6]}-{s[6:]}"
    return None


def _is_common(code: str) -> bool:
    """上市普通股：4 碼數字、不以 0 開頭（00xx 是 ETF；特別股帶英文字母；TDR 是 91 開頭 6 碼）。"""
    return bool(re.fullmatch(r"[1-9]\d{3}", code or ""))


def _day_rows_openapi(rows) -> List[Dict]:
    out = []
    for it in rows or []:
        out.append({"code": str(it.get("Code") or "").strip(), "name": str(it.get("Name") or "").strip(),
                    "close": _num(it.get("ClosingPrice")), "change": _num(it.get("Change")),
                    "vol": _num(it.get("TradeVolume")), "date": _roc_to_iso(it.get("Date"))})
    return out


def _day_rows_csv(text: str) -> List[Dict]:
    rows = list(csv.reader(io.StringIO(text)))
    if not rows:
        return []
    hdr = [h.strip() for h in rows[0]]
    need = ("日期", "證券代號", "證券名稱", "成交股數", "收盤價", "漲跌價差")
    if any(n not in hdr for n in need):
        logger.warning(f"index_contrib: 報表 CSV 表頭不符（{hdr[:11]}）")
        return []
    ix = {n: hdr.index(n) for n in need}
    out = []
    for r in rows[1:]:
        if len(r) < len(hdr):
            continue
        out.append({"code": r[ix["證券代號"]].strip(), "name": r[ix["證券名稱"]].strip(),
                    "close": _num(r[ix["收盤價"]]), "change": _num(r[ix["漲跌價差"]]),
                    "vol": _num(r[ix["成交股數"]]), "date": _roc_to_iso(r[ix["日期"]])})
    return out


def _day_rows_report_json(d: dict) -> List[Dict]:
    if not isinstance(d, dict) or d.get("stat") != "OK":
        return []
    fields = [str(f) for f in (d.get("fields") or [])]

    def col(*subs):
        for i, f in enumerate(fields):
            if any(s in f for s in subs):
                return i
        return None
    ci = {"code": col("證券代號"), "name": col("證券名稱"), "close": col("收盤價"), "diff": col("漲跌價差"),
          "sign": col("漲跌(+/-)"), "vol": col("成交股數")}
    if ci["code"] is None or ci["close"] is None or ci["diff"] is None:
        return []
    iso = _roc_to_iso(d.get("date"))
    out = []
    for r in d.get("data") or []:
        def cell(k):
            i = ci[k]
            return r[i] if i is not None and i < len(r) else None
        diff = _num(cell("diff"))
        sign = str(cell("sign") or "")
        if diff is not None and ci["sign"] is not None:       # 舊格式：漲跌價差是絕對值，正負號在另一欄（HTML）
            diff = -abs(diff) if "-" in re.sub(r"<[^>]*>", "", sign).replace("color", "") else abs(diff)
        out.append({"code": str(cell("code") or "").strip(), "name": str(cell("name") or "").strip(),
                    "close": _num(cell("close")), "change": diff, "vol": _num(cell("vol")), "date": iso})
    return out


def _index_openapi(rows) -> Optional[Dict]:
    for it in rows or []:
        if str(it.get("指數") or "").strip() == INDEX_NAME:
            close, pts = _num(it.get("收盤指數")), _num(it.get("漲跌點數"))
            sign = str(it.get("漲跌") or "").strip()
            if close is None or pts is None:
                return None
            return {"close": close, "change": -abs(pts) if sign == "-" else abs(pts), "date": _roc_to_iso(it.get("日期")),
                    "change_pct": _num(it.get("漲跌百分比"))}
    return None


def _index_report(d: dict) -> Optional[Dict]:
    if not isinstance(d, dict) or d.get("stat") not in (None, "OK"):
        return None
    tables = d.get("tables") or ([{"fields": d.get("fields"), "data": d.get("data"), "title": d.get("title")}] if d.get("data") else [])
    for t in tables:
        fields = [str(f) for f in (t.get("fields") or [])]
        if "指數" not in fields or "收盤指數" not in fields:
            continue
        i_name, i_close = fields.index("指數"), fields.index("收盤指數")
        i_sign = next((i for i, f in enumerate(fields) if f.startswith("漲跌(")), None)
        i_pts = next((i for i, f in enumerate(fields) if f.startswith("漲跌點數")), None)
        i_pct = next((i for i, f in enumerate(fields) if f.startswith("漲跌百分比")), None)
        for r in t.get("data") or []:
            if str(r[i_name]).strip() != INDEX_NAME or i_pts is None:
                continue
            close, pts = _num(r[i_close]), _num(r[i_pts])
            sign = re.sub(r"<[^>]*>", "", str(r[i_sign] if i_sign is not None else "")).strip()
            if close is None or pts is None:
                return None
            return {"close": close, "change": -abs(pts) if sign == "-" else abs(pts),
                    "date": _roc_to_iso(d.get("date") or ""), "change_pct": _num(r[i_pct]) if i_pct is not None else None}
    return None


# ───────────────────────── 抓取 ─────────────────────────
def _get(url, timeout=(5, 20)):
    if "www.twse.com.tw" in url:
        try:
            import twse_http          # 主機 www 失敗改用 wwwc
            return twse_http.get(url, headers=HEADERS, timeout=timeout)
        except ImportError:
            pass
    return requests.get(url, headers=HEADERS, timeout=timeout)


def _fetch_day(kind: str) -> List[Dict]:
    try:
        r = _get(DAY_ALL_OPENAPI if kind == "openapi" else DAY_ALL_REPORT)
        if r.status_code != 200:
            return []
        if kind == "openapi":
            return _day_rows_openapi(r.json())
        try:
            return _day_rows_report_json(r.json())
        except ValueError:
            return _day_rows_csv(r.content.decode("utf-8-sig", errors="replace"))
    except Exception as ex:
        logger.warning(f"index_contrib: 日行情（{kind}）取不到：{type(ex).__name__}")
        return []


def _fetch_index(kind: str) -> Optional[Dict]:
    try:
        r = _get(INDEX_OPENAPI if kind == "openapi" else INDEX_REPORT)
        if r.status_code != 200:
            return None
        return _index_openapi(r.json()) if kind == "openapi" else _index_report(r.json())
    except Exception as ex:
        logger.warning(f"index_contrib: 加權指數（{kind}）取不到：{type(ex).__name__}")
        return None


def _day_date(rows) -> Optional[str]:
    ds = {}
    for x in rows:
        if x.get("date"):
            ds[x["date"]] = ds.get(x["date"], 0) + 1
    return max(ds, key=ds.get) if ds else None


def _sources(expected: Optional[str]) -> Tuple[List[Dict], Optional[Dict], Dict]:
    """取同一個交易日的日行情與指數；OpenAPI 落後（比應有交易日舊）或兩邊日期不一致時改用報表。"""
    used = {}
    day, idx = _fetch_day("openapi"), _fetch_index("openapi")
    used.update(day="openapi_day", idx="openapi_idx")
    dd, idd = _day_date(day), (idx or {}).get("date")
    if not day or not idx or dd != idd or (expected and dd and dd < expected):
        rday, ridx = _fetch_day("report"), _fetch_index("report")
        rdd, ridd = _day_date(rday), (ridx or {}).get("date")
        if rday and ridx and rdd == ridd and (not dd or not idx or dd != idd or rdd >= dd):
            day, idx, used = rday, ridx, {"day": "report_day", "idx": "report_idx"}
        elif rday and idx and rdd == idd and (not day or dd != idd):
            day, used["day"] = rday, "report_day"
        elif day and ridx and dd == ridd and (not idx or dd != idd):
            idx, used["idx"] = ridx, "report_idx"
    return day, idx, used


def _profiles() -> Tuple[Dict[str, dict], Optional[float]]:
    import company_info
    prof = company_info._cached("profile", company_info._build_profile_map) or {}
    ent = company_info._cache.get("profile") or {}
    return prof, ent.get("fetched_at")


def _sector_name(ind) -> str:
    try:
        from stock_universe import INDUSTRY_CODE_MAP
        return INDUSTRY_CODE_MAP.get(str(ind or "").strip()) or "其他"
    except Exception:
        return "其他"


# ───────────────────────── 計算 ─────────────────────────
def compute(day: List[Dict], idx: Dict, prof: Dict[str, dict], used: Dict, prof_at=None) -> Dict:
    """純計算（方便測試）：逐筆檢核 → 權重 → 貢獻點數 → 與官方指數對帳。"""
    date = idx.get("date")
    I1, chg = float(idx["close"]), float(idx["change"])
    I0 = I1 - chg
    rows, excluded, warns = [], [], 0
    seen = set()
    for x in day:
        code = x.get("code") or ""
        if not _is_common(code) or code in seen:
            continue
        seen.add(code)
        name = x.get("name") or code
        p = prof.get(code) or {}
        if p and p.get("market") not in (None, "TSE"):
            continue
        if str(p.get("industry") or "").strip() == "91" or name.endswith("-DR"):
            continue                                   # 存託憑證（TDR）不是普通股，不屬於加權指數的採樣範圍
        reason, notes = None, []
        close, change = x.get("close"), x.get("change")
        sh = p.get("issued_shares")
        if x.get("date") != date:
            reason = f"行情日期 {x.get('date') or '—'} 與指數日期 {date} 不同"
        elif close is None or close <= 0:
            reason = "當日無成交（沒有收盤價）"
        elif change is None:
            reason = "漲跌價差缺漏"
        elif close - change <= 0:
            reason = "推算的參考價 ≤ 0（資料異常）"
        elif not sh or sh <= 0:
            reason = "查無已發行普通股數"
        if reason:
            excluded.append({"code": code, "name": name, "reason": reason})
            continue
        p0 = close - change
        pct = change / p0 * 100
        if abs(pct) > LIMIT_PCT:
            notes.append(f"漲跌幅 {pct:+.2f}% 超過一般 10% 限制（新上市前 5 日無限制，或資料異常）")
        if p.get("stale"):
            notes.append("已發行股數沿用上一次取得的資料（來源暫時取不到）")
        warns += 1 if notes else 0
        rows.append({"code": code, "name": name, "close": close, "change": change, "pct": round(pct, 2),
                     "mcap0": p0 * sh, "shares": sh, "sector": _sector_name(p.get("industry")), "notes": notes})
    total = sum(r["mcap0"] for r in rows)
    if total <= 0 or not rows:
        return {"ok": False, "error": "沒有可計算的個股", "date": date}
    s = 0.0
    for r in rows:
        r["weight"] = r["mcap0"] / total * 100
        r["points"] = I0 * r["mcap0"] / total * (r["pct"] / 100)
        s += r["points"]
    resid = chg - s
    tol = max(PASS_PTS, abs(chg) * PASS_PCT / 100)
    rel = abs(resid) / abs(chg) * 100 if abs(chg) >= 1 else None
    if abs(resid) <= tol:
        status = "pass"
    elif rel is not None and rel <= WARN_PCT:
        status = "warn"
    else:
        status = "fail"
    wsum = sum(r["weight"] for r in rows)
    sec = {}
    for r in rows:
        a = sec.setdefault(r["sector"], {"sector": r["sector"], "points": 0.0, "weight": 0.0, "n": 0})
        a["points"] += r["points"]; a["weight"] += r["weight"]; a["n"] += 1

    def pub(r, rank=None):
        o = {"code": r["code"], "name": r["name"], "close": r["close"], "change": r["change"], "pct": r["pct"],
             "weight": round(r["weight"], 4), "points": round(r["points"], 2), "sector": r["sector"],
             "check": "warn" if r["notes"] else "ok"}
        if r["notes"]:
            o["notes"] = r["notes"]
        if rank is not None:
            o["rank"] = rank
        return o
    by_w = sorted(rows, key=lambda r: -r["weight"])
    rank = {r["code"]: i + 1 for i, r in enumerate(by_w)}
    by_p = sorted(rows, key=lambda r: r["points"])
    up = sum(r["points"] for r in rows if r["points"] > 0)
    dn = sum(r["points"] for r in rows if r["points"] < 0)
    top = by_w[:TOP_N]
    return {
        "ok": True, "date": date,
        "index": {"name": "加權指數", "close": I1, "change": chg, "prev": round(I0, 2),
                  "change_pct": idx.get("change_pct") if idx.get("change_pct") is not None else round(chg / I0 * 100, 2)},
        "check": {
            "status": status, "sum_points": round(s, 2), "official_points": chg, "resid": round(resid, 2),
            "resid_pct": round(rel, 2) if rel is not None else None, "tolerance": round(tol, 2),
            "weight_sum": round(wsum, 6), "included": len(rows), "excluded": len(excluded), "warned": warns,
            "date_mismatch": sum(1 for e in excluded if e["reason"].startswith("行情日期")),
            "rules": [
                f"逐筆：行情日期須與指數日期（{date}）相同、有收盤價、有漲跌價差、參考價 > 0、有已發行股數；不符者排除並列出原因",
                f"逐筆：漲跌幅超過 ±{LIMIT_PCT:g}% 或股數沿用舊資料者標示「注意」",
                f"整體：全部貢獻加總與證交所公布的指數漲跌點數對帳，差距 ≤ max({PASS_PTS:g} 點, {PASS_PCT:g}%) 為通過、≤ {WARN_PCT:g}% 為偏大、更大為失敗",
                "整體：權重加總須為 100%",
            ],
        },
        "summary": {"up_points": round(up, 2), "down_points": round(dn, 2),
                    "up_n": sum(1 for r in rows if r["points"] > 0), "down_n": sum(1 for r in rows if r["points"] < 0),
                    "flat_n": sum(1 for r in rows if r["points"] == 0),
                    "top_weight_sum": round(sum(r["weight"] for r in top), 2),
                    "top_points_sum": round(sum(r["points"] for r in top), 2)},
        "top_weight": [pub(r, i + 1) for i, r in enumerate(top)],
        "gainers": [pub(r, rank[r["code"]]) for r in reversed(by_p[-10:]) if r["points"] > 0],
        "losers": [pub(r, rank[r["code"]]) for r in by_p[:10] if r["points"] < 0],
        "sectors": sorted(({"sector": a["sector"], "points": round(a["points"], 2), "weight": round(a["weight"], 2),
                            "n": a["n"]} for a in sec.values()), key=lambda a: a["points"]),
        "all": [[r["code"], r["name"], round(r["weight"], 4), r["pct"], round(r["points"], 2), 1 if r["notes"] else 0]
                for r in by_w],
        "excluded_list": excluded[:200],
        "warn_list": [{"code": r["code"], "name": r["name"], "notes": r["notes"]} for r in rows if r["notes"]][:100],
        "method": "貢獻點數 = 前一日加權指數 × 市值權重 × 個股漲跌幅；市值權重 = 參考價 × 已發行普通股數 ÷ 全部上市普通股合計。"
                  "這是依官方資料計算的估算值，證交所未公布逐檔貢獻點數。",
        "sources": [{"name": SRC_LABEL[used["day"]], "date": date}, {"name": SRC_LABEL[used["idx"]], "date": date},
                    {"name": SRC_LABEL["profile"], "fetched_at": prof_at}],
    }


def get(force: bool = False) -> Dict:
    now = time.time()
    c = _cache
    if not force and c["data"] is not None and now - c["at"] < c["ttl"]:
        return c["data"]
    if not _lock.acquire(blocking=c["data"] is None):
        return dict(c["data"], refreshing=True) if c["data"] else {"ok": False, "error": "計算中"}
    try:
        if not force and c["data"] is not None and time.time() - c["at"] < c["ttl"]:
            return c["data"]
        try:
            from stock_universe import _expected_latest_date
            expected = _expected_latest_date()
        except Exception:
            expected = None
        data = None
        try:
            day, idx, used = _sources(expected)
            if day and idx:
                prof, prof_at = _profiles()
                if prof:
                    data = compute(day, idx, prof, used, prof_at)
                else:
                    data = {"ok": False, "error": "上市公司基本資料（已發行股數）暫時取不到"}
            else:
                data = {"ok": False, "error": "證交所日行情或加權指數暫時取不到"}
        except Exception as ex:
            logger.warning(f"index_contrib: 計算失敗：{ex}")
            data = {"ok": False, "error": "計算失敗"}
        if data.get("ok"):
            data["computed_at"] = int(time.time())
            data["behind"] = bool(expected and data["date"] < expected)
            c.update(at=time.time(), data=data, ttl=_TTL_BEHIND if data["behind"] else _TTL_OK)
            try:
                from state_store import store
                store.set_meta("index_contrib_last", data)
            except Exception:
                pass
            return data
        old = c["data"]
        if old is None:
            try:
                from state_store import store
                saved = store.get_meta("index_contrib_last")
                if isinstance(saved, dict) and saved.get("ok"):
                    old = saved
            except Exception:
                pass
        if old and old.get("ok"):
            out = dict(old, stale=True, stale_reason=data.get("error"))
            c.update(at=time.time(), data=out, ttl=_TTL_FAIL)
            return out
        c.update(at=time.time(), data=data, ttl=_TTL_FAIL)
        return data
    finally:
        _lock.release()
