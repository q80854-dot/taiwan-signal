"""權值股監控：上市個股對「發行量加權股價指數」（加權指數，價格指數）的貢獻點數。

★ 2026-12-06 站主要求：「新增權值股監控，看每檔貢獻多少點數在大盤指數上；每筆資料要做完整性驗證；資料來源要官方或權威。」
只做顯示，不影響選股、評分、風控。

依據：臺灣證券交易所《發行量加權股價指數編製要點》（112-04-17 修正）
  三、成分股＝所有上市普通股，但：(一) 新上市股於上市滿一個日曆月之次月第一個交易日才納入；
      (三) 列為變更交易方法（全額交割）者刪除；(二) 停止買賣者刪除（部分減資換發等情形保留市值）。
  四、(三) 當日無成交價格時以「當日開盤競價基準」計算市值。
  五、(六) 除息時價格指數基值不調整（現金股利造成的下跌會反映在指數上）；除權（無償配股等）則市值不變、基值不必調整。

資料來源（全部是臺灣證券交易所官方公開資料，同一個交易日）：
  ① 個股收盤價與漲跌價差：OpenAPI exchangeReport/STOCK_DAY_ALL；落後或取不到時改用報表 /rwd/zh/afterTrading/STOCK_DAY_ALL。
  ② 加權指數收盤與漲跌點數：OpenAPI exchangeReport/MI_INDEX；備援為報表 MI_INDEX?type=IND。
  ③ 開盤競價基準（當日參考價）：OpenAPI exchangeReport/TWT84U（上市個股股價升降幅度）。
     「漲跌價差」對「不比價（X）」的股票會寫 0（例：2026-12-04 智邦 1720→1565，日行情漲跌價差 0），一定要用這張表。
  ④ 除權息事件：報表 /rwd/zh/exRight/TWT49U（除權除息計算結果表：除權息前收盤價、參考價、權／息）。
  ⑤ 變更交易方法（全額交割）名單：OpenAPI exchangeReport/TWT85U。
  ⑥ 已發行普通股數、上市日期、產業別：OpenAPI opendata/t187ap03_L（經 company_info 快取）。

計算方式（估算，不是證交所公布的數字；證交所沒有公布逐檔貢獻點數）：
  前一日基準價 P0：除息日＝除權息前收盤價；除權日＝除權息參考價；其他＝開盤競價基準（＝前一日收盤價）
  市值權重 w_i = P0_i × 已發行股數_i ÷ Σ(P0 × 已發行股數)
  貢獻點數 = 前一日加權指數 × w_i × （收盤價 ÷ P0 − 1）；無成交以開盤競價基準當收盤價
每次都把「全部貢獻加總」和「證交所公布的指數漲跌點數」對帳，差距寫在結果裡，前端一定顯示；
差距過大或缺漏過多時不公布點數（只顯示權重），也不會存成「上次成功」的資料。
"""
import calendar
import csv
import html
import io
import logging
import math
import re
import threading
import time
from datetime import date as _date
from typing import Dict, List, Optional, Tuple

import requests
from engine import client as source_client

logger = logging.getLogger(__name__)

DAY_ALL_OPENAPI = "https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL"
DAY_ALL_REPORT = "https://www.twse.com.tw/rwd/zh/afterTrading/STOCK_DAY_ALL?response=csv"   # 實測回 CSV（不是 JSON）
INDEX_OPENAPI = "https://openapi.twse.com.tw/v1/exchangeReport/MI_INDEX"
INDEX_REPORT = "https://www.twse.com.tw/rwd/zh/afterTrading/MI_INDEX?response=json&type=IND"
REF_OPENAPI = "https://openapi.twse.com.tw/v1/exchangeReport/TWT84U"
EXRIGHT_REPORT = "https://www.twse.com.tw/rwd/zh/exRight/TWT49U?startDate={d}&endDate={d}&response=json"   # 參數順序不同會回 307（實測）
CHANGED_OPENAPI = "https://openapi.twse.com.tw/v1/exchangeReport/TWT85U"
EXDIV_OPENAPI = "https://openapi.twse.com.tw/v1/exchangeReport/TWT48U_ALL"   # 除權除息預告表：現金股利、無償配股率、現增
INDEX_NAME = "發行量加權股價指數"
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; TaiwanSignal/1.0)", "Accept": "application/json,text/csv,*/*"}
TIMEOUT = (5, 15)

SRC_LABEL = {
    "openapi_day": "證交所 OpenAPI 每日收盤行情（STOCK_DAY_ALL）",
    "report_day": "證交所 每日收盤行情報表（STOCK_DAY_ALL）",
    "openapi_idx": "證交所 OpenAPI 大盤統計資訊（MI_INDEX）",
    "report_idx": "證交所 每日收盤行情－價格指數報表（MI_INDEX）",
    "ref": "證交所 OpenAPI 上市個股股價升降幅度（TWT84U）開盤競價基準",
    "exright": "證交所 除權除息計算結果表（TWT49U）",
    "changed": "證交所 OpenAPI 變更交易方法名單（TWT85U）",
    "exdiv": "證交所 OpenAPI 除權除息預告表（TWT48U）現金股利、配股率、現金增資",
    "profile": "證交所 OpenAPI 上市公司基本資料（t187ap03_L）已發行普通股數、上市日期",
    "rule": "證交所《發行量加權股價指數編製要點》",
}

# 對帳門檻：全部貢獻加總和官方指數漲跌點數的差距
PASS_PTS, PASS_PCT = 3.0, 1.0      # |差距| ≤ max(3 點, 漲跌點數 1%) → 對帳通過
WARN_PCT = 3.0                     # ≤ max(3 點, 3%) → 差距偏大（點數照常顯示並標示）；更大 → 不公布點數
MISSING_MAX_PCT = 0.5              # 成分股中資料缺漏而排除的市值比重上限（%）；超過就不公布點數
MISSING_UNKNOWN_MAX = 3            # 無法估計市值的缺漏成分股（缺股數）超過幾檔就不公布點數
LIMIT_PCT = 10.5                   # 台股一般漲跌幅限制 10%；超過標示注意（新上市前 5 日無漲跌幅限制）
TOP_N = 30
_TTL_OK = 900                      # 資料已是應有的最新交易日：15 分鐘
_TTL_BEHIND = 300                  # 官方還沒更新到應有的交易日：5 分鐘再試
_TTL_FAIL = 120
_WAIT_FIRST = 0                    # 冷啟動不讓請求等：立刻回「計算中」，背景計算，前端 10 秒後重試

_cache = {"at": 0.0, "data": None, "ttl": 0}
_lock = threading.Lock()
_worker = {"t": None}
_kick_lock = threading.Lock()
_aux_cache: Dict[str, dict] = {}   # 依交易日快取 ③④⑤（一天只變一次；TWT84U 很大，不重複下載）


# ───────────────────────── 解析 ─────────────────────────
def _num(v) -> Optional[float]:
    try:
        s = str(v).replace(",", "").strip()
        if s in ("", "--", "-", "---", "X", "除權息"):
            return None
        x = float(s)
        return x if math.isfinite(x) else None
    except Exception:
        return None


def _sign(v):
    """漲跌符號欄（可能含 HTML）：回 1、-1、0、'X'（不比價），看不懂回 None。"""
    s = html.unescape(re.sub(r"<[^>]*>", "", str(v if v is not None else ""))).replace("　", " ").strip()
    if s == "+":
        return 1
    if s in ("-", "−", "－"):
        return -1
    if s == "":
        return 0
    if s.upper() == "X":
        return "X"
    return None


def _roc_to_iso(s) -> Optional[str]:
    s = re.sub(r"\D", "", str(s or ""))
    if len(s) == 7:
        y, m, d = int(s[:3]) + 1911, int(s[3:5]), int(s[5:])
    elif len(s) == 8:
        y, m, d = int(s[:4]), int(s[4:6]), int(s[6:])
    else:
        return None
    try:
        return _date(y, m, d).isoformat()
    except ValueError:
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
    i_sign = next((i for i, h in enumerate(hdr) if h.startswith("漲跌(")), None)
    out = []
    for r in rows[1:]:
        if len(r) < len(hdr):
            continue
        chg, flag = _num(r[ix["漲跌價差"]]), None
        if i_sign is not None:                          # 另有符號欄：價差是絕對值，方向看符號欄
            chg, flag = _apply_sign(chg, _sign(r[i_sign]))
        out.append({"code": r[ix["證券代號"]].strip(), "name": r[ix["證券名稱"]].strip(),
                    "close": _num(r[ix["收盤價"]]), "change": chg, "flag": flag,
                    "vol": _num(r[ix["成交股數"]]), "date": _roc_to_iso(r[ix["日期"]])})
    return out


def _apply_sign(diff, sg):
    """價差絕對值＋符號欄 → (帶正負號的漲跌價差, 旗標)。方向不明回 (None, None)；不比價回 (None, 'X')。"""
    if sg == "X":
        return None, "X"
    if diff is None or sg is None:
        return None, None
    if sg == 0:
        return (0.0, None) if diff == 0 else (None, None)
    if diff < 0 and sg == 1:                            # 價差本身帶負號又標上漲 → 衝突
        return None, None
    return sg * abs(diff), None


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
          "sign": col("漲跌(+/-)"), "vol": col("成交股數"), "date": col("日期")}
    if ci["code"] is None or ci["close"] is None or ci["diff"] is None:
        return []
    iso_all = _roc_to_iso(d.get("date"))
    out = []
    for r in d.get("data") or []:
        def cell(k):
            i = ci[k]
            return r[i] if i is not None and i < len(r) else None
        diff, flag = _num(cell("diff")), None
        if ci["sign"] is not None:
            diff, flag = _apply_sign(diff, _sign(cell("sign")))
        iso = _roc_to_iso(cell("date")) if ci["date"] is not None else iso_all
        out.append({"code": str(cell("code") or "").strip(), "name": str(cell("name") or "").strip(),
                    "close": _num(cell("close")), "change": diff, "flag": flag, "vol": _num(cell("vol")),
                    "date": iso})
    return out


def _signed_index(pts, sg, pct):
    """指數漲跌點數＋符號：符號一定要看得懂；有百分比時方向必須一致，否則回 None（換來源）。"""
    if pts is None:
        return None
    if sg not in (1, -1):
        if pts == 0:
            return 0.0
        return None
    if pts < 0 and sg == 1:                            # 原值帶負號卻標上漲 → 矛盾
        return None
    v = sg * abs(pts)
    if pct is not None and pct != 0 and (pct > 0) != (v > 0):
        return None
    return v


def _index_openapi(rows) -> Optional[Dict]:
    for it in rows or []:
        if str(it.get("指數") or "").strip() == INDEX_NAME:
            close, pct = _num(it.get("收盤指數")), _num(it.get("漲跌百分比"))
            chg = _signed_index(_num(it.get("漲跌點數")), _sign(it.get("漲跌")), pct)
            if close is None or close <= 0 or chg is None or close - chg <= 0:
                return None
            return {"close": close, "change": chg, "date": _roc_to_iso(it.get("日期")), "change_pct": pct}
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
            close = _num(r[i_close])
            pct = _num(r[i_pct]) if i_pct is not None else None
            chg = _signed_index(_num(r[i_pts]), _sign(r[i_sign]) if i_sign is not None else None, pct)
            if close is None or close <= 0 or chg is None or close - chg <= 0:
                return None
            return {"close": close, "change": chg, "date": _roc_to_iso(d.get("date") or ""), "change_pct": pct}
    return None


def _refs_from_twt84u(rows, date: str) -> Optional[Dict[str, float]]:
    """TWT84U → {代號: date 當天的開盤競價基準}。
    收盤後這張表換成「下一個交易日」：LastTradingDay＝date 時讀 PreviousDayOpeningRefPrice；
    還沒換（LastTradingDay 早於 date）時讀 TodayOpeningRefPrice。其他情況（表比 date 新兩天以上）回 None。"""
    out, closes, seen_days = {}, {}, {}
    for it in rows or []:
        code = str(it.get("Code") or "").strip()
        if not _is_common(code):
            continue
        ltd = _roc_to_iso(it.get("LastTradingDay"))
        seen_days[ltd] = seen_days.get(ltd, 0) + 1
        if ltd == date:
            v = _num(it.get("PreviousDayOpeningRefPrice"))
            pc = _num(it.get("PreviousDayPrice"))
            if pc is not None:
                closes[code] = pc
        elif ltd and ltd < date:
            v = _num(it.get("TodayOpeningRefPrice"))
        else:
            v = None
        if v is not None and v > 0:
            out[code] = v
    if not out:
        logger.info(f"index_contrib: TWT84U 交易日 {sorted(k for k in seen_days if k)[-3:]} 對不上 {date}")
        return None
    _REF_CLOSE[date] = closes
    return out


_REF_CLOSE: Dict[str, Dict[str, float]] = {}   # TWT84U 的 PreviousDayPrice（＝date 收盤價），用來核對這張表是不是同一天


def _exright_rows(d: dict, date: str) -> Optional[Dict[str, dict]]:
    """TWT49U 報表 → {代號: {"kind": "息"/"權"/"權息", "prev_close", "ref"}}；只取 date 當天。"""
    if not isinstance(d, dict) or d.get("stat") not in ("OK", None):
        return None
    fields = [str(f) for f in (d.get("fields") or [])]
    need = ("資料日期", "股票代號", "除權息前收盤價", "除權息參考價", "權/息")
    if any(n not in fields for n in need):
        return {} if not d.get("data") else None
    ix = {n: fields.index(n) for n in need}
    i_open = fields.index("開盤競價基準") if "開盤競價基準" in fields else None
    i_rv = fields.index("權值+息值") if "權值+息值" in fields else None          # 未捨入的權值＋息值（6 位小數）
    out = {}
    for r in d.get("data") or []:
        if _roc_to_iso(r[ix["資料日期"]]) != date:
            continue
        code = str(r[ix["股票代號"]]).strip()
        kind = str(r[ix["權/息"]]).strip()
        if kind not in ("息", "權", "權息"):
            kind = "?"
        out[code] = {"kind": kind, "prev_close": _num(r[ix["除權息前收盤價"]]), "ref": _num(r[ix["除權息參考價"]]),
                     "open_ref": _num(r[i_open]) if i_open is not None and i_open < len(r) else None,
                     "rv": _num(r[i_rv]) if i_rv is not None and i_rv < len(r) else None}
    return out


def _exdiv_rows(rows, date: str) -> Optional[Dict[str, dict]]:
    """TWT48U 除權除息預告表：只取除權息日＝date 的列。數值缺空白視為 0（官方空白＝沒有該項）。"""
    if not isinstance(rows, list):
        return None
    out = {}
    for x in rows:
        if not isinstance(x, dict) or _roc_to_iso(x.get("Date")) != date:
            continue
        code = str(x.get("Code") or "").strip()
        if not code:
            continue
        vals = {}
        for name, k in (("cash", "CashDividend"), ("stock", "StockDividendRatio"), ("sub", "SubscriptionRatio"),
                        ("sub_px", "SubscriptionPricePerShare")):
            raw = str(x.get(k) if x.get(k) is not None else "").strip()
            v = 0.0 if raw == "" else _num(raw)          # 官方空白＝沒有該項；有字但讀不懂 → 整列不用
            vals[name] = v
        if any(v is None or v < 0 for v in vals.values()):
            continue
        out[code] = vals
    return out


def _event_base(ev: dict, ed: Optional[dict] = None) -> Tuple[Optional[float], Optional[str], bool]:
    """除權息日的前一日基準價（每股，以除權後股數計），回 (基準價, 說明, 是否近似)。
    編製要點五：現金股利不調整基值（除息造成的下跌要算進指數）；無償配股市值不變；現金增資以認購價×增資股數調整基值。
    證交所參考價：除權息參考價 = (前收 − 現金股利 + 認購價×現增率) ÷ (1 + 無償配股率 + 現增率)
    → 指數用的基準價 = (前收 + 認購價×現增率) ÷ (1 + 無償配股率 + 現增率) = 除權息參考價 + 現金股利 ÷ (1 + 配股率 + 現增率)
    配股率等取自 TWT48U，並用上式反算除權息參考價與 TWT49U 核對，對不上就不用。"""
    pc, ref, kind = ev.get("prev_close"), ev.get("ref"), ev.get("kind")
    if kind == "息" and pc and not (ed and (ed["stock"] > 0 or ed["sub"] > 0)):
        return pc, "除息：以除息前收盤價為基準（價格指數除息不調整基值）", False
    rv = ev.get("rv")
    if kind in ("權", "權息", "息") and pc and ref and ed:
        den = 1 + ed["stock"] + ed["sub"]
        chk = (pc - ed["cash"] + ed["sub_px"] * ed["sub"]) / den
        # 用未捨入的「權值＋息值」（前收 − 理論參考價，6 位小數）精確核對；參考價本身會依升降單位捨入，不夠精確
        ok = (abs((pc - chk) - rv) <= max(0.0005, pc * 2e-6)) if rv is not None else False
        if ok:
            base = (pc + ed["sub_px"] * ed["sub"]) / den
            return base, ("除權息：現金股利照算入指數漲跌，配股／現金增資依官方配股率調整基準（已與除權息參考價核對）"
                          if ed["cash"] > 0 else "除權：以除權息參考價為基準（已與配股率、現金增資核對）"), False
    if kind == "權" and ref:
        return ref, ("除權：以除權息參考價為基準（配股明細與參考價核對不一致，假設無現金股利）" if ed else
                     "除權：以除權息參考價為基準（未取得配股明細核對，假設無現金股利）"), True
    if kind == "權息" and ref:
        return ref, "除權息：現金股利部分無法與配股分開（除權除息預告表取不到或對不上），點數為近似值", True
    return None, None, False


# ───────────────────────── 抓取 ─────────────────────────
def _get(url, timeout=TIMEOUT):
    """證交所 www 報表走 _get_quiet（不改全站主機狀態）；OpenAPI 直接抓。"""
    if "www.twse.com.tw" in url:
        return _get_quiet(url, timeout)
    return requests.get(url, headers=HEADERS, timeout=timeout)


def _get_quiet(url, timeout=TIMEOUT):
    """本功能的證交所報表不經 twse_http.get：它把「非 200」或「200 但不是 JSON（例如 CSV 報表）」當成主站故障，
    全站 20 分鐘改走備用主機（審查 HIGH-2）。這裡自己先試 www、再試備用主機，不改動全站的主機狀態。"""
    urls = [url]
    try:
        import twse_http
        alt = twse_http.alt_url(url)
        if alt:
            urls.append(alt)
    except Exception:
        pass
    last = None
    for u in urls:
        try:
            r = requests.get(u, headers=HEADERS, timeout=timeout)
            if r.status_code == 200 and r.content:
                return r
            last = r
        except Exception as ex:
            last = ex
    if isinstance(last, Exception):
        raise last
    return last


def _fetch_day(kind: str) -> List[Dict]:
    try:
        r = source_client.get(DAY_ALL_OPENAPI, headers=HEADERS, timeout=TIMEOUT, share=60) if kind == "openapi" else _get_quiet(DAY_ALL_REPORT)
        if r is None or r.status_code != 200:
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
        if kind != "openapi":
            return _index_report(r.json())
        rows = r.json()
        try:
            from engine import checks
            checks.note_index(rows)                     # 順手檢查類股指數齊不齊（只記錄；檢查失敗不可影響指數）
        except Exception as ex:
            logger.warning(f"index_contrib: 類股指數檢查失敗：{type(ex).__name__}")
        import sector_index
        sector_index.record(rows)                       # 同一份回應裡的類股指數順手存下（不另外連線；失敗不影響這裡）
        return _index_openapi(rows)
    except Exception as ex:
        logger.warning(f"index_contrib: 加權指數（{kind}）取不到：{type(ex).__name__}")
        return None


def _fetch_aux(date: str) -> dict:
    """③④⑤：依交易日快取；取不到的項目是 None（計算時會標示，不假裝有）。"""
    old = _aux_cache.get(date) or {}
    if (old.get("refs") is not None and old.get("events") is not None and old.get("changed") is not None
            and (old.get("exdiv") is not None or not old.get("events"))):
        return old
    aux = dict(old)
    if aux.get("refs") is None:
        try:
            r = _get(REF_OPENAPI, timeout=(5, 30))
            aux["refs"] = _refs_from_twt84u(r.json(), date) if r.status_code == 200 else None
            aux["ref_close"] = _REF_CLOSE.pop(date, None) if aux["refs"] is not None else None
        except Exception as ex:
            logger.warning(f"index_contrib: 開盤競價基準（TWT84U）取不到：{type(ex).__name__}")
            aux["refs"] = None
    if aux.get("events") is None:
        try:
            r = _get(EXRIGHT_REPORT.format(d=date.replace("-", "")))
            aux["events"] = _exright_rows(r.json(), date) if r.status_code == 200 else None
        except Exception as ex:
            logger.warning(f"index_contrib: 除權除息計算結果表（TWT49U）取不到：{type(ex).__name__}")
            aux["events"] = None
    if aux.get("exdiv") is None and aux.get("events"):            # 當天有除權息股才需要配股明細
        try:
            r = _get(EXDIV_OPENAPI)
            aux["exdiv"] = _exdiv_rows(r.json(), date) if r.status_code == 200 else None
        except Exception as ex:
            logger.warning(f"index_contrib: 除權除息預告表（TWT48U）取不到：{type(ex).__name__}")
            aux["exdiv"] = None
    if aux.get("changed") is None:
        try:
            r = _get(CHANGED_OPENAPI)
            rows = r.json() if r.status_code == 200 else None
            aux["changed"] = ({str(x.get("Code") or "").strip() for x in rows if isinstance(x, dict)}
                              if isinstance(rows, list) else None)
        except Exception as ex:
            logger.warning(f"index_contrib: 變更交易方法名單（TWT85U）取不到：{type(ex).__name__}")
            aux["changed"] = None
    for k in list(_aux_cache):
        if k != date:
            _aux_cache.pop(k, None)
    _aux_cache[date] = aux
    return aux


def _day_date(rows) -> Optional[str]:
    ds = {}
    for x in rows:
        if x.get("date"):
            ds[x["date"]] = ds.get(x["date"], 0) + 1
    return max(ds, key=ds.get) if ds else None


def _sources(expected: Optional[str]) -> Tuple[List[Dict], Optional[Dict], Dict]:
    """取同一個交易日的日行情與指數；OpenAPI 落後（比應有交易日舊）或兩邊日期不一致時改用報表。
    候選配對（OpenAPI／報表交叉）全部列出，只留日期一致且有日期的，取最新交易日；同日優先 OpenAPI。"""
    oday, oidx = _fetch_day("openapi"), _fetch_index("openapi")
    od, oi = _day_date(oday), (oidx or {}).get("date")
    rday, ridx = [], None
    if not oday or not oidx or not od or od != oi or (expected and od < expected):
        rday, ridx = _fetch_day("report"), _fetch_index("report")
    rd, ri = _day_date(rday), (ridx or {}).get("date")
    cands = []
    for dname, day, dd in (("openapi_day", oday, od), ("report_day", rday, rd)):
        for iname, idx, idd in (("openapi_idx", oidx, oi), ("report_idx", ridx, ri)):
            if day and idx and dd and dd == idd:
                pri = (dname == "openapi_day") + (iname == "openapi_idx")
                cands.append((dd, pri, day, idx, {"day": dname, "idx": iname}))
    if not cands:
        return [], None, {}
    cands.sort(key=lambda c: (c[0], c[1]), reverse=True)
    _, _, day, idx, used = cands[0]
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


def _eligible_from(listed) -> Optional[str]:
    """編製要點三(一)：上市滿一個日曆月之次月第一個交易日納入。回傳「可納入的最早日期」（月初；非交易日不影響比較）。"""
    iso = _roc_to_iso(listed)
    if not iso:
        return None
    y, m, d = (int(x) for x in iso.split("-"))
    m1y, m1 = (y + (m // 12), m % 12 + 1)                    # 上市日加一個月
    d1 = min(d, calendar.monthrange(m1y, m1)[1])
    _ = d1
    ny, nm = (m1y + (m1 // 12), m1 % 12 + 1)                 # 其次月
    return f"{ny:04d}-{nm:02d}-01"


# ───────────────────────── 計算 ─────────────────────────
def compute(day: List[Dict], idx: Dict, prof: Dict[str, dict], used: Dict, prof_at=None, aux: Optional[dict] = None) -> Dict:
    """純計算（方便測試）：成分判定 → 逐筆檢核 → 基準價 → 權重 → 貢獻點數 → 與官方指數對帳。"""
    aux = aux or {}
    refs, events, changed = aux.get("refs"), aux.get("events"), aux.get("changed")
    exdiv = aux.get("exdiv")
    date = idx.get("date")
    ref_bad = 0
    if refs and aux.get("ref_close"):                  # 開盤競價基準表的「該日收盤價」要和日行情一致，否則整張不用
        rc = aux["ref_close"]
        for x in day:
            c, cl = x.get("code"), x.get("close")
            if c in rc and cl is not None and x.get("date") == date and abs(rc[c] - cl) > 0.0051:
                ref_bad += 1
        if ref_bad > max(5, len(rc) // 100):
            logger.warning(f"index_contrib: TWT84U 收盤價與日行情不一致 {ref_bad} 檔，不採用這張表")
            refs = None
    if refs:                                           # 兩種讀法都要過：有漲跌價差的股票，參考價應＝收盤−漲跌價差
        agree = dis = 0
        for x in day:
            c, cl, ch = x.get("code"), x.get("close"), x.get("change")
            if c in refs and cl is not None and ch is not None and x.get("date") == date and x.get("flag") != "X":
                if abs((cl - ch) - refs[c]) <= 0.0051:
                    agree += 1
                else:
                    dis += 1
        if agree + dis >= 20 and dis > (agree + dis) * 0.03:
            logger.warning(f"index_contrib: TWT84U 參考價與日行情推得的參考價不一致 {dis}/{agree + dis} 檔，不採用這張表")
            refs = None
    if aux.get("refs") and refs is None:
        aux["refs_rejected"] = True
    I1, chg = float(idx["close"]), float(idx["change"])
    I0 = I1 - chg
    if not date or not (I1 > 0 and I0 > 0):
        return {"ok": False, "error": "加權指數資料不完整", "date": date}

    # 同一代號多列：優先取日期一致的那列
    pick: Dict[str, Dict] = {}
    for x in day:
        code = x.get("code") or ""
        if not _is_common(code):
            continue
        if code not in pick or (pick[code].get("date") != date and x.get("date") == date):
            pick[code] = x

    rows, excluded, nonmember = [], [], []
    for code, x in pick.items():
        name = x.get("name") or code
        p = prof.get(code) or {}
        if p and p.get("market") not in (None, "TSE"):
            continue
        if str(p.get("industry") or "").strip() == "91" or name.endswith("-DR"):
            continue                                   # 存託憑證（TDR）不是普通股
        if changed is not None and code in changed:
            nonmember.append({"code": code, "name": name, "reason": "變更交易方法（全額交割），依編製要點三(三)不列入成分股"})
            continue
        ef = _eligible_from(p.get("listed"))
        if ef and date < ef:
            nonmember.append({"code": code, "name": name,
                              "reason": f"新上市（{_roc_to_iso(p.get('listed'))}），依編製要點三(一)於 {ef[:7]} 起納入"})
            continue
        notes = []
        close, change, flag = x.get("close"), x.get("change"), x.get("flag")
        sh = p.get("issued_shares")
        ref = refs.get(code) if refs else None
        ev = (events or {}).get(code)
        reason = None
        if x.get("date") != date:
            reason = f"行情日期 {x.get('date') or '—'} 與指數日期 {date} 不同"
        elif not (isinstance(sh, (int, float)) and math.isfinite(sh) and sh > 0):
            reason = "查無已發行普通股數"
        # 前一日基準價 P0
        p0, basis = None, None
        if not reason:
            if ev:
                p0, basis, approx = _event_base(ev, (exdiv or {}).get(code) if exdiv is not None else None)
                if p0 is None:
                    notes.append("除權息資料不足（類別或欄位缺漏），以開盤競價基準計算")
                else:
                    if approx:
                        basis = "近似：" + basis       # 不以「除權：」開頭 → 列為「注意」
                    if ev["kind"] in ("權", "權息"):
                        notes.append("除權日的已發行股數可能尚未反映配股或增資，權重為近似值")
            if p0 is None and ref is not None:
                p0 = ref
            if p0 is None and flag != "X" and close is not None and change is not None:
                p0 = close - change                    # 沒有開盤競價基準表時的備援（不比價股票無法辨識）
            if p0 is None or not (p0 > 0):
                reason = ("不比價（X）且查無開盤競價基準" if flag == "X" else
                          "當日無成交，且查無開盤競價基準" if close is None or close <= 0 else
                          "查無前一日基準價（開盤競價基準／漲跌價差都缺）")
        if not reason:
            if close is None or close <= 0:
                trade_ref = ref if ref is not None else (ev.get("open_ref") if ev else None)
                if trade_ref is None:
                    reason = "當日無成交，且查無開盤競價基準"
                else:
                    close = trade_ref
                    notes.append("當日無成交：依編製要點四(三)以開盤競價基準計算市值")
            elif flag == "X" or (ref is not None and change == 0 and abs(close - ref) > 0.0051 and not ev):
                notes.append("不比價（X）：日行情漲跌價差寫 0 不適用，以開盤競價基準計算")
            elif ref is not None and change is not None and not ev and abs((close - change) - ref) > 0.0051:
                notes.append(f"漲跌價差推得的參考價 {close - change:g} 與開盤競價基準 {ref:g} 不同，以開盤競價基準計算")
        if reason:
            px = ref or (close if close and close > 0 else None) or p0
            excluded.append({"code": code, "name": name, "reason": reason,
                             "_mcap": (sh * px) if isinstance(sh, (int, float)) and sh > 0 and px else None})
            continue
        if basis:
            notes.append(basis)
        pct = (close / p0 - 1) * 100
        if abs(pct) > LIMIT_PCT:
            notes.append(f"漲跌幅 {pct:+.2f}% 超過一般 10% 限制（新上市前 5 日無限制，或資料異常）")
        if p.get("stale"):
            notes.append("已發行股數沿用上一次取得的資料（來源暫時取不到）")
        rows.append({"code": code, "name": name, "close": close, "p0": p0, "pct": pct, "mcap0": p0 * sh, "shares": sh,
                     "sector": _sector_name(p.get("industry")), "notes": notes,
                     "warn": any(not n.startswith(("除息：", "除權：", "除權息：", "當日無成交")) for n in notes)})
    if refs:                                           # 以開盤競價基準表當名冊：成分股整列沒出現在日行情 → 列入缺漏
        for code, rv in refs.items():
            if code in pick:
                continue
            p = prof.get(code) or {}
            if p and (p.get("market") not in (None, "TSE") or str(p.get("industry") or "").strip() == "91"):
                continue
            if changed is not None and code in changed:
                continue
            if not p:                                  # 基本資料也沒有：無法判斷是否為成分股、也無股數 → 列為未知缺漏
                excluded.append({"code": code, "name": code, "reason": "日行情與上市公司基本資料都沒有這檔，無法判斷",
                                 "_mcap": None})
                continue
            if changed is not None and code in changed:
                continue
            ef = _eligible_from(p.get("listed"))
            if ef and date < ef:
                continue
            sh = p.get("issued_shares")
            excluded.append({"code": code, "name": p.get("name") or code, "reason": "日行情沒有這檔（可能停止買賣或資料缺漏）",
                             "_mcap": sh * rv if isinstance(sh, (int, float)) and sh > 0 else None})
    total = sum(r["mcap0"] for r in rows)
    if total <= 0 or not rows:
        return {"ok": False, "error": "沒有可計算的個股", "date": date}
    s = 0.0
    for r in rows:
        r["weight"] = r["mcap0"] / total * 100
        r["points"] = I0 * r["mcap0"] / total * (r["pct"] / 100)     # 全精度，輸出時才取位
        s += r["points"]
    resid = chg - s
    tol = max(PASS_PTS, abs(chg) * PASS_PCT / 100)
    tol_warn = max(PASS_PTS, abs(chg) * WARN_PCT / 100)
    rel = abs(resid) / abs(chg) * 100 if abs(chg) >= 1 else None
    miss_mcap = sum(e.get("_mcap") or 0 for e in excluded)
    miss_pct = miss_mcap / (total + miss_mcap) * 100 if total + miss_mcap > 0 else 0.0
    miss_unknown = sum(1 for e in excluded if e.get("_mcap") is None)      # 缺股數或價格、無法估市值的缺漏
    problems = []
    if abs(resid) <= tol:
        status = "pass"
    elif abs(resid) <= tol_warn:
        status = "warn"
    else:
        status = "fail"
        problems.append(f"個股加總與官方漲跌點數的差距超過門檻 {tol_warn:.2f} 點")
    if miss_pct > MISSING_MAX_PCT:
        status = "fail"
        problems.append(f"成分股中資料缺漏而排除的市值約 {miss_pct:.2f}%，超過 {MISSING_MAX_PCT:g}%")
    if miss_unknown > MISSING_UNKNOWN_MAX:
        status = "fail"
        problems.append(f"有 {miss_unknown} 檔成分股缺股數或價格、無法估計缺漏市值，超過 {MISSING_UNKNOWN_MAX} 檔")
    gaps = []
    if miss_unknown and miss_unknown <= MISSING_UNKNOWN_MAX:
        gaps.append(f"有 {miss_unknown} 檔成分股缺股數或基本資料、無法估計市值（見排除清單），點數可能略有偏差")
    if refs is None:
        gaps.append("開盤競價基準表（TWT84U）暫時取不到或與日行情對不上：不比價（X）股票無法辨識，點數可能偏差")
    if events is None:
        gaps.append("除權除息計算結果表（TWT49U）暫時取不到：除息股以參考價計算，點數可能偏差")
    if changed is None:
        gaps.append("變更交易方法名單（TWT85U）暫時取不到：全額交割股可能被算入")
    n_apx = sum(1 for r in rows if any(n.startswith("近似：除") for n in r["notes"]))
    if n_apx:
        gaps.append(f"{n_apx} 檔除權股的基準價無法用配股明細精確核對，以除權息參考價近似（見注意清單）")
    if events and exdiv is None and any(e.get("kind") in ("權", "權息") for e in events.values()):
        gaps.append("除權除息預告表（TWT48U）暫時取不到：除權股的配股與現金股利無法核對，以除權息參考價近似")
    if gaps and status == "pass":
        status = "warn"
    show_pts = status != "fail"
    wsum = sum(r["weight"] for r in rows)
    sec = {}
    for r in rows:
        a = sec.setdefault(r["sector"], {"sector": r["sector"], "points": 0.0, "weight": 0.0, "n": 0})
        a["points"] += r["points"]; a["weight"] += r["weight"]; a["n"] += 1

    def P(v, nd=2):
        return round(v, nd) if show_pts else None

    def pub(r, rank=None):
        o = {"code": r["code"], "name": r["name"], "close": r["close"], "prev": round(r["p0"], 4),
             "change": round(r["close"] - r["p0"], 4), "pct": round(r["pct"], 2),
             "weight": round(r["weight"], 4), "points": P(r["points"]), "sector": r["sector"],
             "check": "warn" if r["warn"] else "ok"}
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
    used_src = [{"name": SRC_LABEL[used["day"]], "date": date}, {"name": SRC_LABEL[used["idx"]], "date": date},
                {"name": SRC_LABEL["ref"], "date": date if refs is not None else None, "missing": refs is None},
                {"name": SRC_LABEL["exright"], "date": date if events is not None else None, "missing": events is None},
                {"name": SRC_LABEL["changed"], "missing": changed is None},
                {"name": SRC_LABEL["exdiv"], "missing": bool(events) and exdiv is None,
                 "note": None if events else "今天沒有除權息股，不需要"},
                {"name": SRC_LABEL["profile"], "fetched_at": prof_at},
                {"name": SRC_LABEL["rule"], "note": "成分股選股原則、無成交與除權息處理"}]
    return {
        "ok": True, "date": date, "points_ok": show_pts,
        "warn_reason": ("gaps" if status == "warn" and abs(resid) <= tol else "resid" if status == "warn" else None),
        "index": {"name": "加權指數", "close": I1, "change": chg, "prev": round(I0, 2),
                  "change_pct": idx.get("change_pct") if idx.get("change_pct") is not None else round(chg / I0 * 100, 2)},
        "check": {
            "status": status, "sum_points": P(s), "official_points": chg, "resid": P(resid),
            "resid_pct": round(rel, 2) if rel is not None and show_pts else None, "tolerance": round(tol, 2),
            "tolerance_warn": round(tol_warn, 2), "weight_sum": round(wsum, 6),
            "included": len(rows), "excluded": len(excluded), "nonmember": len(nonmember), "missing_unknown": miss_unknown,
            "warned": sum(1 for r in rows if r["warn"]), "missing_mcap_pct": round(miss_pct, 3),
            "notrade": sum(1 for r in rows if any(n.startswith("當日無成交") for n in r["notes"])),
            "events": sum(1 for r in rows if any(n.startswith(("除息：", "除權：", "除權息：", "近似：除")) for n in r["notes"])),
            "date_mismatch": sum(1 for e in excluded if e["reason"].startswith("行情日期")),
            "problems": problems, "gaps": gaps,
            "rules": [
                "成分股：所有上市普通股，排除變更交易方法（全額交割）與上市未滿一個日曆月的新股（依證交所編製要點）；"
                "上櫃轉上市等當日即納入的例外、停止買賣保留市值等情形本站無法逐一辨識，由整體對帳把關",
                f"逐筆：行情日期須與指數日期（{date}）相同、有已發行股數、有前一日基準價；不符者排除並列出原因",
                "基準價：除息日用除息前收盤價（價格指數除息不調整），除權日用除權息參考價，其他用開盤競價基準；無成交以開盤競價基準計",
                f"逐筆：漲跌幅超過 ±{LIMIT_PCT:g}% 或股數沿用舊資料者標示「注意」",
                f"整體：全部貢獻加總與證交所公布的指數漲跌點數對帳，差距 ≤ max({PASS_PTS:g} 點, {PASS_PCT:g}%) 為通過、"
                f"≤ max({PASS_PTS:g} 點, {WARN_PCT:g}%) 為偏大；更大、或資料缺漏市值超過 {MISSING_MAX_PCT:g}% 時不公布點數",
            ],
        },
        "summary": {"up_points": P(up), "down_points": P(dn),
                    "up_n": sum(1 for r in rows if r["points"] > 0) if show_pts else None,
                    "down_n": sum(1 for r in rows if r["points"] < 0) if show_pts else None,
                    "flat_n": sum(1 for r in rows if r["points"] == 0) if show_pts else None,
                    "top_weight_sum": round(sum(r["weight"] for r in top), 2),
                    "top_points_sum": P(sum(r["points"] for r in top))},
        "top_weight": [pub(r, i + 1) for i, r in enumerate(top)],
        "gainers": [pub(r, rank[r["code"]]) for r in reversed(by_p[-10:]) if r["points"] > 0] if show_pts else [],
        "losers": [pub(r, rank[r["code"]]) for r in by_p[:10] if r["points"] < 0] if show_pts else [],
        "sectors": sorted(({"sector": a["sector"], "points": P(a["points"]), "weight": round(a["weight"], 2), "n": a["n"]}
                           for a in sec.values()), key=lambda a: (a["points"] if a["points"] is not None else -a["weight"])),
        "all": [[r["code"], r["name"], round(r["weight"], 4), round(r["pct"], 2), P(r["points"]), 1 if r["warn"] else 0]
                for r in by_w],
        "excluded_list": [{k: v for k, v in e.items() if not k.startswith("_")} for e in excluded][:200],
        "nonmember_list": nonmember[:200],
        "warn_list": [{"code": r["code"], "name": r["name"], "notes": r["notes"]} for r in rows if r["notes"]][:150],
        "method": "貢獻點數 = 前一日加權指數 × 市值權重 × 個股漲跌幅；市值權重 = 前一日基準價 × 已發行普通股數 ÷ 全部成分股合計。"
                  "這是依證交所官方資料與編製要點計算的估算值，證交所未公布逐檔貢獻點數。",
        "sources": used_src,
    }


# ───────────────────────── 快取與更新 ─────────────────────────
def _refresh() -> Dict:
    """抓資料＋計算＋更新快取。呼叫端必須持有 _lock。"""
    c = _cache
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
                aux = _fetch_aux(idx["date"])
                data = compute(day, idx, prof, used, prof_at, aux)
                if aux.get("refs_rejected"):           # 這張表對不上：下次重新下載，不沿用快取
                    _aux_cache.pop(idx["date"], None)
            else:
                data = {"ok": False, "error": "上市公司基本資料（已發行股數）暫時取不到"}
        else:
            data = {"ok": False, "error": "證交所日行情或加權指數暫時取不到"}
    except Exception as ex:
        logger.warning(f"index_contrib: 計算失敗：{type(ex).__name__} {ex}")
        data = {"ok": False, "error": "計算失敗"}
    def publishable(x):
        return isinstance(x, dict) and x.get("ok") and x.get("points_ok") is True and isinstance(x.get("date"), str)
    old = c["data"] if publishable(c["data"]) else None
    saved = None
    try:
        from state_store import store
        saved = store.get_meta("index_contrib_last")
    except Exception:
        pass
    if publishable(saved) and (old is None or saved["date"] > old.get("date", "")):
        old = {k: v for k, v in saved.items() if k not in ("stale", "stale_reason", "latest_failed", "refreshing")}
    good = data.get("ok") and data.get("points_ok")
    if data.get("ok") and old and old.get("date", "") > data["date"]:
        good = False                                   # 不讓較舊的交易日蓋掉較新的
    if good:
        data["computed_at"] = int(time.time())
        data["behind"] = bool(expected and data["date"] < expected)
        c.update(at=time.time(), data=data, ttl=_TTL_BEHIND if data["behind"] else _TTL_OK)
        try:
            from state_store import store
            if not publishable(saved) or saved["date"] <= data["date"]:     # 交易日優先；同日才比計算時間
                store.set_meta_if_newer("index_contrib_last", data, _stamp(data))
        except Exception:
            pass
        return data
    if old:
        reason = data.get("error") or ("對帳未通過，暫不公布新點數" if data.get("ok") else None)
        out = dict(old, stale=True, stale_reason=reason, attempted_at=int(time.time()))
        if data.get("ok") and not data.get("points_ok") and data.get("date", "") >= old.get("date", ""):
            out["latest_failed"] = {"date": data["date"], "check": data["check"]}
        c.update(at=time.time(), data=out, ttl=_TTL_FAIL)
        return out
    if data.get("ok"):                                 # 從來沒有通過過：照實回傳（點數已是 None，前端只顯示權重；不會被當成「上次通過」）
        data["computed_at"] = int(time.time())
        c.update(at=time.time(), data=data, ttl=_TTL_FAIL)
        return data
    c.update(at=time.time(), data=data, ttl=_TTL_FAIL)
    return data


def _stamp(data: dict) -> float:
    """寫入儲存區的時間戳：先比交易日、同日再比計算時間（交易日 00:00 UTC ＋ 計算時間差 × 1e-6 秒：一年內不超過 32 秒、仍在同一天內）。
    比較在 SQL 內完成，多程序並行也不會讓較舊的交易日蓋掉較新的。"""
    import datetime as _dt
    d0 = _dt.datetime.strptime(data["date"], "%Y-%m-%d").replace(tzinfo=_dt.timezone.utc).timestamp()
    return d0 + min(max(0.0, float(data["computed_at"]) - d0), 8.6e10) * 1e-6


def _bg():
    if not _lock.acquire(blocking=False):
        return
    try:
        _refresh()
    finally:
        _lock.release()


def _kick() -> threading.Thread:
    with _kick_lock:                                   # 檢查與啟動在同一把短鎖內，不會同時開兩條
        t = _worker["t"]
        if t is None or not t.is_alive():
            t = threading.Thread(target=_bg, name="index_contrib_refresh", daemon=True)
            _worker["t"] = t
            t.start()
        return t


def get(force: bool = False) -> Dict:
    """請求端不會被抓資料卡住：有快取就立刻回（過期則背景更新）；冷啟動最多等 _WAIT_FIRST 秒。"""
    c = _cache
    now = time.time()
    if c["data"] is not None and not force and now - c["at"] < c["ttl"]:
        return c["data"]
    t = _kick()
    if c["data"] is not None and c["data"].get("ok"):
        return dict(c["data"], refreshing=True)
    t.join(_WAIT_FIRST)
    if c["data"] is not None and (c["data"].get("ok") or not t.is_alive()):
        return c["data"]
    return {"ok": False, "error": "計算中，請稍候", "computing": True}
