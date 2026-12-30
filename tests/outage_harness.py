"""固定斷線測試的外部程序（test_outage_core_1230.py 呼叫，不是測試檔）。
用法：python outage_harness.py <資料夾> <good|timeout|503|empty|html> <seed|warm|cold>
seed：正常抓一輪並存檔；warm：同一個程序抓好後把快取推過期再斷線；cold：剛重啟就斷線。
輸出一行 JSON：{登錄表的項目: 這次拿到的內容摘要；沒有資料是 null}。數字都是編的，只用來比對前後是否一致。"""
import datetime as dt
import json
import logging
import os
import sys
import time

import pandas  # noqa: E402,F401  C 程式會直接用 datetime，要在換掉之前載入
import requests  # noqa: E402
import requests.adapters  # noqa: E402

# 時鐘固定在 2026-12-30（三）早上 7 點：哪天、幾點跑結果都一樣。要在載入專案程式之前、pandas 之後換掉
_shift = dt.datetime(2026, 12, 29, 23, 0, tzinfo=dt.timezone.utc).timestamp() - time.time()
_real_time, _RealDT, _RealDate = time.time, dt.datetime, dt.date


class _DT(_RealDT):
    @classmethod
    def now(cls, tz=None):
        return cls.fromtimestamp(_real_time() + _shift, tz)

    @classmethod
    def utcnow(cls):
        return cls.now(dt.timezone.utc).replace(tzinfo=None)


class _Date(_RealDate):
    @classmethod
    def today(cls):
        d = _DT.now()
        return cls(d.year, d.month, d.day)


time.time = lambda: _real_time() + _shift
dt.datetime, dt.date = _DT, _Date
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
D, MODE, PHASE = sys.argv[1:4]
sys.path.insert(0, ROOT)
sys.dont_write_bytecode = True
os.chdir(D)
for _k in ("DATABASE_URL", "FINMIND_TOKEN", "FUGLE_API_KEY", "TELEGRAM_BOT_TOKEN", "FRED_API_KEY"):
    os.environ.pop(_k, None)
os.environ.update(CNYES_FALLBACK="0", OWNER_EMAILS="o@example.test", DB_PATH=os.path.join(D, "t.db"))
import config  # noqa: E402

config.SYSTEM["db_path"] = os.environ["DB_PATH"]
logging.basicConfig(level=logging.CRITICAL)
logging.disable(logging.CRITICAL)

import data_fetcher as df  # noqa: E402

NOW = {"m": "good" if PHASE != "cold" else MODE}
TW = dt.timezone(dt.timedelta(hours=8))
TODAY = dt.datetime.now(TW).strftime("%Y%m%d")
df.network_allowed = lambda: False
PREV = [d for d in df.recent_open_days(3) if d < TODAY][0]              # 最近一個已收盤的交易日
df.network_allowed = lambda: True
roc = lambda d: f"{int(d[:4]) - 1911}{d[4:]}"
iso = lambda d: f"{d[:4]}-{d[4:6]}-{d[6:]}"
NEXT = roc((dt.datetime.now(TW) + dt.timedelta(days=2)).strftime("%Y%m%d"))
L = [str(1101 + i) for i in range(1100)]
O = [str(4500 + i) for i in range(700)]
NODATA = {"stat": "很抱歉，沒有符合條件的資料!"}


class R(requests.Response):
    def __init__(self, body, code=200, ct="application/json"):
        super().__init__()
        self.status_code, self.encoding, self._content_consumed = code, "utf-8", True
        self.headers["Content-Type"] = ct
        self._content = (body if isinstance(body, str) else json.dumps(body, ensure_ascii=False)).encode()


def rev(codes):
    import fundamentals as fu
    return [{"公司代號": c, "公司名稱": "測" + c, "產業別": "其他業", "資料年月": fu.expected_revenue_period(), "營業收入-當月營收": "1000", "營業收入-上月營收": "900",
             "營業收入-去年當月營收": "2000", "營業收入-上月比較增減(%)": "11", "營業收入-去年同月增減(%)": "-50", "累計營業收入-當月累計營收": "9000",
             "累計營業收入-去年累計營收": "10000", "累計營業收入-前期比較增減(%)": "-10"} for c in codes]


def q(u, k):
    from urllib.parse import parse_qs, urlsplit
    return (parse_qs(urlsplit(u).query).get(k) or [""])[0]


def good(u):
    d = q(u, "date") or q(u, "dayDate")
    if any(x in u for x in ("BWIBBU_d", "/T86", "BFI82U", "MI_QFIIS", "MI_MARGN")) and "www" in u and d != PREV:
        return NODATA
    if "exchangeReport/STOCK_DAY_ALL" in u:
        return [{"Date": roc(PREV), "Code": c, "Name": "測" + c, "TradeVolume": "1000000", "TradeValue": "50000000", "OpeningPrice": "50", "HighestPrice": "51",
                 "LowestPrice": "49", "ClosingPrice": "50.00", "Change": "1.0000", "Transaction": "10"} for c in L]
    if "tpex_mainboard_quotes" in u:
        return [{"Date": roc(PREV), "SecuritiesCompanyCode": c, "CompanyName": "測" + c, "Close": "60", "Change": "+1.00", "Open": "59", "High": "61", "Low": "58",
                 "TradingShares": "1000000", "TransactionAmount": "60000000"} for c in O]
    if "opendata/t187ap03_L" in u:
        return [{"公司代號": c, "公司簡稱": "測" + c, "產業別": "24"} for c in L]
    if "mopsfin_t187ap03_O" in u:
        return [{"SecuritiesCompanyCode": c, "CompanyName": "測" + c, "SecuritiesIndustryCode": "24"} for c in O]
    if "t187ap05_L" in u:
        return rev(L)
    if "t187ap05_O" in u:
        return rev(O)
    if "BWIBBU_d" in u:
        return {"stat": "OK", "date": d, "fields": ["證券代號", "證券名稱", "收盤價", "殖利率(%)", "股利年度", "本益比", "股價淨值比", "財報年/季"],
                "data": [[c, "測", "50", "4.0", 114, "10.5", "1.2", "115/3"] for c in L]}
    if "tpex_mainboard_peratio" in u:
        return [{"Date": roc(PREV), "SecuritiesCompanyCode": c, "PriceEarningRatio": "11", "YieldRatio": "3", "PriceBookRatio": "1.5"} for c in O]
    if "/T86" in u:
        return {"stat": "OK", "date": d, "data": [[c, "測" + c, "0", "0", "3,000,000"] + ["0"] * 5 + ["500,000"] + ["0"] * 7 + ["3,600,000"] for c in L]}
    if "BFI82U" in u:
        return {"stat": "OK", "date": d, "data": [["自營商(自行買賣)", "1", "1", "100"], ["自營商(避險)", "1", "1", "100"], ["投信", "1", "1", "500"],
                ["外資及陸資(不含外資自營商)", "9", "1", "8,000,000,000"], ["外資自營商", "0", "0", "0"], ["合計", "1", "1", "1"]]}
    if "MI_MARGN" in u and "www" in u:
        import fundamentals as f
        return {"stat": "OK", "date": d, "tables": [{"title": "信用交易統計", "fields": ["項目", "買進", "賣出", "現金(券)償還", "前日餘額", "今日餘額"],
                 "data": [["融資金額(仟元)", "1", "1", "1", "300,000,000", "301,000,000"]]},
                {"title": "x", "fields": f._TWSE_WEB_MARGIN_FIELDS, "data": [[c, "測", "1", "1", "1", "100", "100", "1000", "1", "1", "1", "10", "10", "1000", "0", ""] for c in L]}]}
    if "FuturesContractsBytheDate" in u:
        return [{"Date": PREV, "ContractCode": k, "Item": w, "OpenInterest(Net)": "-1000", "OpenInterest(Long)": "10", "OpenInterest(Short)": "1010"}
                for k in ("臺股期貨", "小型臺指期貨", "微型臺指期貨") for w in ("外資及陸資", "投信", "自營商")]
    if "CallsAndPutsBytheDate" in u:
        return [{"Date": PREV, "ContractCode": "臺指選擇權", "Item": w, "CallPut": k, "OpenInterest(Net)": "100"} for k in ("CALL", "PUT") for w in ("外資及陸資", "投信", "自營商")]
    if "PutCallRatio" in u:
        return [{"Date": PREV, "PutCallOIRatio%": "110", "PutCallVolumeRatio%": "90"}]
    if "OpenInterestOfLargeTraders" in u:
        return [{"Date": PREV, "Contract": "TX", "SettlementMonth": "999912", "TypeOfTraders": "0", "Top5Buy": "10", "Top5Sell": "20", "Top10Buy": "30", "Top10Sell": "40", "OIOfMarket": "1000"}]
    if "MI_QFIIS" in u:
        return {"stat": "OK", "date": d, "fields": ["證券代號", "證券名稱", "國際證券編碼", "發行股數", "外資及陸資尚可投資股數", "全體外資及陸資持有股數",
                "外資及陸資尚可投資比率", "全體外資及陸資持股比率", "外資及陸資共用法令投資上限比率"], "data": [[c, "測", "", "1", "1", "1", "50", "50.5", "100"] for c in L]}
    if "tpex_3insti_qfii" in u:
        return [{"Date": roc(PREV), "SecuritiesCompanyCode": c, "PercentageOfSharesOC/FMIHeld": "12.3%", "UpperLimitOfRegulatedInvestment": "100", "CurrentlySharesOC/FIHeld": "5"} for c in O]
    if "MI_5MINS_HIST" in u:
        t, out = dt.date(int(d[:4]), int(d[4:6]), 1), []
        while t.month == int(d[4:6]):
            k = t.strftime("%Y%m%d")
            if t.weekday() < 5 and k <= PREV and not df._is_national_holiday(dt.datetime(t.year, t.month, t.day)):
                out.append([f"{t.year - 1911}/{t.month:02d}/{t.day:02d}"] + [f"{40000 + (t.toordinal() % 97) * 10:,}.00"] * 4)
            t += dt.timedelta(days=1)
        return {"stat": "OK", "date": d, "data": out}
    if "TWT48U_ALL" in u:
        return [{"Date": NEXT, "Code": "1101", "Name": "測", "Exdividend": "息", "CashDividend": "5"}]
    if "tpex_exright_prepost" in u:
        return [{"ExRrightsExDividendDate": NEXT, "SecuritiesCompanyCode": "4500", "CompanyName": "測", "ExRrightsExDividend": "除息", "CashDividend": "1"}]
    if "getOD.ashx" in u:
        return "\n".join(["資料日期,證券代號,持股分級,人數,股數,占集保庫存數比例%"] + [f"{PREV},{c},{i},10,100,{5 if i < 17 else 100}" for c in ("1101", "4500") for i in range(1, 18)])
    if "t187ap06_" in u and "_ci" in u:
        return [{"公司代號": c, "SecuritiesCompanyCode": c, "年度": "115", "季別": "3", "營業收入": "1000", "營業毛利（毛損）淨額": "400", "營業利益（損失）": "200", "本期淨利（淨損）": "150"} for c in (L if "_L_" in u else O)]
    if "t187ap04_L" in u:
        return [{"出表日期": roc(PREV), "發言日期": roc(PREV), "發言時間": "80000", "公司代號": "1101", "公司名稱": "測", "主旨 ": "公告本公司聲請重整", "說明": "x"}]
    if "t187ap04_O" in u:
        return [{"Date": roc(PREV), "發言日期": roc(PREV), "發言時間": "80000", "SecuritiesCompanyCode": "4500", "CompanyName": "測", "主旨": "公告本公司聲請重整", "說明": "x"}]
    if "holidaySchedule" in u:
        return [{"Name": "開國紀念日", "Date": f"{int(TODAY[:4]) - 1911}0101", "Weekday": "", "Description": ""}]
    if "VIX_History" in u:
        e = df.expected_us_close_date()
        return "DATE,OPEN,HIGH,LOW,CLOSE\n" + "\n".join(f"{x:%m/%d/%Y},15,16,14,{v}" for x, v in ((e - dt.timedelta(days=1), 15.0), (e, 15.5)))
    raise requests.exceptions.ConnectionError("harness: no fixture")


def get(url, *a, **k):
    m = NOW["m"]
    if m == "good":
        return R(good(url))
    if m == "timeout":
        raise requests.exceptions.ReadTimeout("read timed out")
    return {"503": lambda: R("Service Unavailable", 503, "text/html"), "empty": lambda: R([]),
            "html": lambda: R("<!DOCTYPE html><html><title>安全性考量</title><body>因為安全性考量</body></html>", 200, "text/html")}[m]()


def send(self, request, **k):                      # 在最底層攔下：不管用哪種寫法都不會連到外網
    x = get(request.url)
    x.url, x.request = request.url, request
    return x


requests.adapters.HTTPAdapter.send = send
_sleep = time.sleep
time.sleep = lambda s: _sleep(min(s, 0.001))
df._yf_history = lambda *a, **k: None
import finmind_data as fd  # noqa: E402

fd.fm_get = lambda *a, **k: {"ok": False, "rows": [], "error": "離線"}
fd.futures_inst = lambda *a, **k: {"ok": False, "error": "離線"}
import calendar_events as ce  # noqa: E402
import company_info as ci  # noqa: E402
import fundamentals as fu  # noqa: E402
import material_news as mn  # noqa: E402
import stock_universe as su  # noqa: E402
import taifex  # noqa: E402
from state_store import store  # noqa: E402

def _raw(kind):
    r = su._get_raw_universe(True)
    s = [x for x in r["stocks"] if x.get("market") == ("TSE" if kind == "tse" else "OTC")]
    return [len(s), r[f"{kind}_quote_date"], bool(r.get(f"{kind}_stale"))] if s else None


def _val(c):
    v = fu.fetch_valuation_map().get(c)
    return v and [v.get("pe"), v.get("pb"), v.get("date")]


def _q(m, c):
    v = m.get(c)
    return v and [v.get("operating_margin_pct"), v.get("gross_margin_pct")]


def _tx(*path):
    v = taifex.summary(store)
    for p in path:
        v = (v or {}).get(p) if isinstance(v, dict) else None
    return v


def _news_otc():
    mn.poll()
    return [[x["code"], x["date"], x["subject"]] for x in mn.latest_archived("上櫃", 20)] or None


def _web(fn):
    from flask import Flask
    with Flask("harness").test_request_context("/"):      # 網頁請求才會走「顯示上一份」那條路
        return fn()


ITEMS = {
    "tse_quote": lambda: _raw("tse"), "otc_quote": lambda: _raw("otc"),
    "monthly_revenue": lambda: (lambda m: [len(m), m["1101"]["yoy_pct"], m["1101"]["period"], m["4500"]["yoy_pct"]] if m else None)(fu.fetch_monthly_revenue_map()),
    "valuation": lambda: _val("1101"), "valuation_otc": lambda: _val("4500"),
    "financials": lambda: _q(fu.fetch_profitability_quality_map(), "1101"),
    "inst": lambda: (lambda m: [len(m), m["1101"]["foreign_net"], df._inst_used.get("inst_today")] if m else None)(df.fetch_institutional_flow(wait=-1)),
    "foreign": lambda: (lambda v: [v.get("net_buy_twd"), v.get("date")] if v.get("net_buy_twd") is not None else None)(df.fetch_foreign_total_flow()),
    "foreign_web": lambda: (lambda v: [v.get("net_buy_twd"), v.get("date")] if v and v.get("net_buy_twd") is not None else None)(_web(df.fetch_foreign_total_flow_web)),
    "margin": lambda: (lambda v: v.get("chg_pct"))(df.fetch_margin_change()),
    "taifex_futures": lambda: [_tx("date"), _tx("foreign_equiv_net_oi")] if _tx("date") else None,
    "taifex_options": lambda: _tx("options_date"),
    "taifex_pcr": lambda: _tx("pcr") if not isinstance(_tx("pcr"), dict) else sorted(map(str, _tx("pcr").items())),
    "taifex_large": lambda: _tx("large", "date"),
    "foreign_holding": lambda: (lambda v: v and [v.get("ratio"), v.get("date")])(ci.get_foreign_holding("1101")),
    "foreign_holding_otc": lambda: (lambda v: v and [v.get("ratio"), v.get("date")])(ci.get_foreign_holding("4500")),
    "tdcc": lambda: (lambda v: v and [v.get("date"), v.get("big_pct")])(ci.get_dispersion("1101")),
    "dividend": lambda: [[x["code"], x["date"]] for x in ce.get_ex_dividend(20, force=True)["items"]] or None,
    "news_tse": lambda: (lambda m: sorted(m) or None)(fu.fetch_material_news_risk_map()),
    "news_otc": _news_otc,
    "holidays": lambda: sorted(d for d in df._fetch_official_holiday_set() or [])[:1] or None,
    "vix": lambda: (lambda v: v and [v["price"], v["asof"]])(df._fetch_vix()),
    "taiex": lambda: (lambda v: [v["price"], v.get("date")] if v and v.get("price") else None)(df._fetch_twii()),
}


def run():
    out = {}
    for k, fn in ITEMS.items():
        try:
            out[k] = fn()
        except Exception as e:
            out[k] = f"例外 {type(e).__name__}: {str(e)[:120]}"
    return out


def expire():
    old = time.time() - 25 * 3600
    for c in (fu._cache, df._cache):
        for v in list(c.values()):
            if isinstance(v, dict) and "ts" in v:
                v["ts"] = old
    for v in ci._cache.values():
        v["at"], v["retry_at"] = old, None
    taifex._cache["ts"] = old
    su._raw_mem_cache["fetched_at"] = old
    df._inst_fail_until.clear()
    from engine import client
    client.reset()


if PHASE != "cold":
    taifex.update_hist(store, taifex.get_taifex(force=True))
first = run()
if PHASE != "cold":
    df.collect_inst_daily(PREV, store)
    n = -1                                         # 背景存檔：連續 0.7 秒沒有新增才算存完，最多等 20 秒
    for _ in range(28):
        n0, n = n, len(list(store.list_meta_prefix("")))
        if n and n == n0:
            break
        _sleep(0.7)
if PHASE == "warm":
    expire()
    NOW["m"] = MODE
    taifex.update_hist(store, taifex.get_taifex(force=True))
    first = run()
sys.stdout.write("RESULT " + json.dumps({"prev": PREV, "items": first}, ensure_ascii=False) + "\n")
sys.stdout.flush()
os._exit(0)
