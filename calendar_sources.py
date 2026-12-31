"""財經日曆的來源登錄表、抓取與解析。保存、過期、整理在 calendar_store.py。

SOURCES 每個來源一筆：
  name、url    給會員看的出處
  cats         影響哪些類別
  fetch(old)   只有排程會呼叫；回 {"rows"｜"series"｜"extra"｜"part"}，回 None＝這次不用抓；抓不到就丟例外
  events(lo,hi) 把已存的內容整理成事件（不連外）
  at           每天幾點該有新的一份（台北時間 "HH:MM"）；trading＝只算交易日、weekday＝週末不抓
  extra_due(rec, now)  排定時刻以外也該抓的情形（公布時刻過了還沒拿到數字）
  max_age_h    超過幾小時沒成功就標「沿用」
  min_rows、shrink  筆數下限、是否檢查「比上一批少一半以上」
  item、sid    資料抓取監控（crawler/registry.py）的項目與來源代號
"""
import logging
import re
import time
from datetime import date, datetime, timedelta, timezone
from typing import Dict, List, Optional

import calendar_rules as cr
from calendar_store import SourceError, event, iso, rec, stale

logger = logging.getLogger(__name__)
_TPE = timezone(timedelta(hours=8))
UA = {"User-Agent": "Mozilla/5.0 (compatible; TaiwanSignal/1.0)"}


def _src(key: str, name: str = "", url: str = "") -> Dict:
    m = SOURCES[key]
    return {"name": name or m["name"], "url": url or m["url"], "as_of": iso(rec(key).get("at"))}


def _num(v) -> Optional[float]:
    try:
        f = float(str(v).replace(",", "").replace("%", "").strip())
    except (TypeError, ValueError):
        return None
    return f if f == f and abs(f) != float("inf") else None


# ── 指標目錄 ────────────────────────────────────────────────────────────
# 鍵 → (名稱, 單位, 小數位, 頻率, 地區, 重要性, 口徑, 看什麼)
IND: Dict[str, tuple] = {
    "us_nfp": ("非農就業人數（月增）", "萬人", 1, "M", "US", 3, "月增", "美國就業最重要的數據；增加多代表就業強，利率較難下降"),
    "us_unemp": ("失業率", "%", 1, "M", "US", 3, None, "就業市場強弱，影響聯準會的政策方向"),
    "us_ahe": ("平均時薪年增率", "%", 1, "M", "US", 2, "年增率", "薪資漲幅；漲得快，服務類物價較難降溫"),
    "us_cpi": ("CPI 年增率", "%", 1, "M", "US", 3, "年增率", "美國物價的主要指標；高於前值通常壓抑降息預期"),
    "us_core_cpi": ("核心 CPI 年增率", "%", 1, "M", "US", 3, "年增率", "不含食物與能源的物價漲幅，看長期通膨走向"),
    "us_ppi": ("PPI 月增率", "%", 1, "M", "US", 2, "月增率", "企業端的物價，常比 CPI 先反映"),
    "us_pce": ("PCE 物價年增率", "%", 1, "M", "US", 2, "年增率", "以實際消費計算的物價漲幅，聯準會 2% 目標看的就是它"),
    "us_core_pce": ("核心 PCE 年增率", "%", 1, "M", "US", 3, "年增率", "不含食物與能源；聯準會判斷通膨最重視的數字"),
    "us_gdp": ("實質 GDP 季增年率", "%", 1, "Q", "US", 3, "季增年率", "美國經濟成長速度；同一季會公布初值、二次、終值"),
    "us_retail": ("零售銷售月增率", "%", 1, "M", "US", 3, "月增率", "美國消費動能，消費約占經濟七成"),
    "us_claims": ("初領失業救濟金", "萬人", 1, "W", "US", 2, None, "每週公布的就業溫度計；增加代表就業轉弱"),
    "us_cclaims": ("續領失業救濟金", "萬人", 1, "W", "US", 1, None, "還在領失業救濟的人數；上升代表失業者較難找到工作"),
    "us_jolts": ("JOLTS 職位空缺", "萬個", 1, "M", "US", 2, None, "企業開出的職缺數，看勞動需求"),
    "us_adp": ("ADP 民間就業（月增）", "萬人", 1, "M", "US", 2, "月增", "民間機構統計的就業增減，常在非農前公布"),
    "us_durable": ("耐用品訂單月增率", "%", 1, "M", "US", 2, "月增率", "企業與家庭對耐久財的需求，看製造業景氣"),
    "us_ip": ("工業生產月增率", "%", 1, "M", "US", 1, "月增率", "工廠、礦業、公用事業的產出變化"),
    "us_starts": ("新屋開工", "萬戶", 1, "M", "US", 1, "年率", "住宅市場熱度，對利率敏感"),
    "us_permits": ("營建許可", "萬戶", 1, "M", "US", 1, "年率", "新屋開工的先行數字"),
    "us_newhome": ("新屋銷售", "萬戶", 1, "M", "US", 1, "年率", "新成屋的買氣，對利率敏感"),
    "us_trade": ("貿易收支", "億美元", 1, "M", "US", 1, None, "商品與服務的出口減進口；負數是逆差"),
    "us_umich": ("密西根大學消費者信心", "", 1, "M", "US", 2, None, "美國家庭對景氣與通膨的看法，市場常拿來看消費動能"),
    "us_cci": ("經濟諮商會消費者信心", "", 1, "M", "US", 2, None, "美國家庭對就業與收入的信心"),
    "tw_cpi": ("CPI 年增率", "%", 2, "M", "TW", 3, "年增率", "台灣物價漲幅；央行以 2% 為警戒線"),
    "tw_core_cpi": ("核心 CPI 年增率", "%", 2, "M", "TW", 2, "年增率", "不含蔬果與能源的物價漲幅，看長期通膨走向"),
    "tw_ppi": ("PPI 年增率", "%", 2, "M", "TW", 1, "年增率", "生產者端的物價，反映原料與出廠價格"),
    "tw_gdp": ("經濟成長率", "%", 2, "Q", "TW", 3, "年增率", "台灣經濟和去年同季相比的成長；先公布概估，約一個月後公布修正"),
    "tw_unemp": ("失業率", "%", 2, "M", "TW", 1, None, "台灣就業市場強弱"),
    "tw_wage": ("經常性薪資年增率", "%", 2, "M", "TW", 1, "年增率", "受僱員工每月固定薪資的漲幅，和物價相比看實質購買力"),
    "tw_export": ("出口年增率", "%", 1, "M", "TW", 3, "年增率（美元計）", "台灣出口動能，和電子業營收、台股獲利連動高"),
    "tw_import": ("進口年增率", "%", 1, "M", "TW", 1, "年增率（美元計）", "原料與設備採購，反映後續生產與投資"),
    "tw_orders": ("外銷訂單年增率", "%", 1, "M", "TW", 3, "年增率（美元計）", "接單領先出口約 1～3 個月，看電子業景氣"),
    "tw_ip": ("工業生產年增率", "%", 2, "M", "TW", 2, "年增率", "工廠產出變化，製造業占九成以上"),
    "tw_signal": ("景氣對策信號", "分", 0, "M", "TW", 3, None, "國發會綜合九項指標的分數：38 分以上紅燈、32～37 黃紅燈、23～31 綠燈、17～22 黃藍燈、16 以下藍燈"),
    "tw_m1b": ("M1B 年增率", "%", 2, "M", "TW", 2, "年增率", "隨時可動用的資金；M1B 高於 M2 常代表資金往股市移動"),
    "tw_m2": ("M2 年增率", "%", 2, "M", "TW", 1, "年增率", "整體貨幣數量的成長速度"),
    "tw_fxr": ("外匯存底", "億美元", 1, "M", "TW", 1, None, "央行持有的外匯，變化反映匯率調節與外資進出"),
    "tw_pmi": ("製造業採購經理人指數（PMI）", "", 1, "M", "TW", 2, None, "50 以上代表製造業擴張、以下代表緊縮"),
}
# econ_calendar 的事件名 → (指標鍵, 換算倍率)：FRED 的原始單位換成畫面單位
_ECON: Dict[str, tuple] = {
    "非農就業人數（NFP）": ("us_nfp", 0.1), "失業率": ("us_unemp", 1), "初領失業救濟金人數": ("us_claims", 1e-4),
    "消費者物價指數（CPI）": ("us_cpi", 1), "生產者物價指數（PPI）": ("us_ppi", 1), "PCE 物價指數（Fed 最看重）": ("us_pce", 1),
    "零售銷售": ("us_retail", 1), "GDP 國內生產毛額": ("us_gdp", 1), "JOLTS 職位空缺": ("us_jolts", 0.1),
    "ADP 民間就業人數（小非農）": ("us_adp", 1e-4), "工業生產": ("us_ip", 1), "新屋開工": ("us_starts", 0.1), "營建許可": ("us_permits", 0.1),
    "新屋銷售": ("us_newhome", 0.1), "貿易收支": ("us_trade", 0.01),
}


def period_text(p: Optional[str]) -> Optional[str]:
    """機器期別 → 畫面文字：2026-11→「11 月」、2026Q3→「第 3 季」、2026-12-19→「12/19 當週」。"""
    if not p:
        return None
    if re.fullmatch(r"\d{4}-\d\d", p):
        return f"{int(p[5:])} 月"
    if re.fullmatch(r"\d{4}Q\d", p):
        return f"第 {p[5]} 季"
    return f"{cr.md(p)} 當週" if re.fullmatch(r"\d{4}-\d\d-\d\d", p) else p


def ind_event(key: str, d: str, source: Dict, period: Optional[str] = None, detail: Optional[Dict] = None, **k) -> Dict:
    t, unit, dg, _f, cty, imp, basis, what = IND[key]
    k.setdefault("imp", imp)
    return event(f"{key}:{d}", d, "macro", t, source, country=cty, unit=unit, digits=dg, period=period_text(period),
                 hist_key=key if has_history(key) else None, detail={"what": what, "basis": basis, **(detail or {})}, **k)


# ── 美國總經（沿用 econ_calendar 已抓好的 FRED 結果，不重抓）──────────────
_STOCK = re.compile(r"\d{4}|00\d{2,4}[A-Z]?")          # 股票與 ETF；不收可轉債、權證
FRED_URL = "https://fred.stlouisfed.org/"


def _fetch_us_fred(_old) -> Dict:
    import econ_calendar as ec
    d = ec.fetch_economic_calendar()
    if d.get("status") != "ok":
        raise SourceError(f"econ_calendar 狀態 {d.get('status')}")
    if d.get("stale"):                                     # 12/30：那邊沿用舊資料時，這裡不可當成剛抓到；保留上一批和它的取得時間
        raise SourceError("FRED 沒有回應，排程沿用上次取得的")
    rows = []
    for e in d.get("events") or []:
        m = _ECON.get(e.get("zh"))
        if not m:
            continue
        key, mul = m
        own = e.get("official_value")                       # 那邊已改用原始機關的數字：這頁自己有同一份，不標成 FRED 的值
        v = {f: (round(e[f] * mul, 6) if isinstance(e.get(f), (int, float)) and not own else None) for f in ("prev", "actual")}
        rows.append({"k": key, "d": e["date"], "t": e.get("time") or None, "et": e.get("time_et"), "p": v["prev"], "a": v["actual"],
                     "s": bool(e.get("stale_from"))})
    return {"rows": rows}


def _us_fred_pending(r, now) -> bool:
    """美國數據公布後 6 小時內還沒有實際值：每 10 分鐘再看一次。"""
    if now.timestamp() - (r.get("t") or 0) < 600:
        return False
    a, b = (now - timedelta(hours=6)).strftime("%Y-%m-%dT%H:%M"), (now - timedelta(minutes=2)).strftime("%Y-%m-%dT%H:%M")
    return any(x["a"] is None and x["t"] and a <= f"{x['d']}T{x['t']}" <= b for x in r.get("rows") or [])


# ── 聯準會、台灣央行（官網日程；程式登錄）─────────────────────────────────
FED_CAL = {"name": "聯準會官網會議日程", "url": "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"}
CBC_CAL = {"name": "中央銀行新聞稿", "url": "https://www.cbc.gov.tw/tw/cp-302-197354-6795d-1.html"}
# 會議第二天同時公布經濟預測摘要（點陣圖）的場次：官網標 * 的
FOMC_SEP = {"2026-03-18", "2026-06-17", "2026-09-16", "2026-12-09", "2027-03-17", "2027-06-09", "2027-09-15", "2027-11-17"}


def _macro_points(key: str) -> List[list]:
    """macro_official 已存的序列；只讀記憶體（沒有才讀資料庫一次）。"""
    import macro_official as mo
    mo._load()
    return mo._have(mo.SERIES[key][3], key)


def _macro_src(key: str) -> Dict:
    import macro_official as mo
    s = mo.source_of(key)
    return {"name": s["name"], "url": s["url"], "as_of": iso(mo._got(mo.SERIES[key][3], key) or None)}


def _before(pts: List[list], d: str) -> Optional[float]:
    v = [p[1] for p in pts if p[0] < d]
    return v[-1] if v else None


def _on_after(pts: List[list], d: str, days: int = 7) -> Optional[float]:
    """會議日之後幾天內的第一筆：新利率隔天才生效。"""
    end = (date.fromisoformat(d) + timedelta(days=days)).isoformat()
    v = [p[1] for p in pts if d < p[0] <= end]
    return v[0] if v else None


def _ev_central(lo: str, hi: str) -> List[Dict]:
    import econ_calendar as ec
    import macro_official as mo
    out = []
    up, low = _macro_points("fed_target"), _macro_points("fed_lower")
    fsrc = _macro_src("fed_target")
    import calendar_macro as cm
    listed = cm.fed_minutes()
    for x in ec._FOMC_DECISIONS_UTC:
        t = datetime.fromisoformat(x)
        us, tp = t.astimezone(cr._ET).strftime("%Y-%m-%d"), t.astimezone(_TPE)
        d = tp.strftime("%Y-%m-%d")
        if not lo <= d <= hi:
            continue
        fut = us >= datetime.now(cr._ET).strftime("%Y-%m-%d")
        out.append(event(f"us_fomc:{d}", d, "cb", "聯準會利率決議", {**FED_CAL, "as_of": fsrc["as_of"]}, country="US", time=tp.strftime("%H:%M"),
                         tz_note="14:00 ET", imp=3, unit="%", prev=_before(up, us) if not fut else (up[-1][1] if up else None),
                         actual=_on_after(up, us), hist_key="fed_target", stale=fut and mo.stale(mo.SERIES["fed_target"][3], "fed_target"),
                         detail={"kind": "decision", "sep": us in FOMC_SEP, "what": "決定聯邦資金利率區間，牽動美元、美債與全球資金",
                                 "low": _on_after(low, us), "prev_low": _before(low, us) if not fut else (low[-1][1] if low else None)}))
        md_, mt = cr.et((date.fromisoformat(us) + timedelta(days=21)).isoformat(), "14:00")
        off = next((r for r in listed.values() if abs((date.fromisoformat(r["d"]) - date.fromisoformat(md_)).days) <= 7), None)
        if off:                                              # 官網行事曆已列出這一次：以它為準
            md_, mt = off["d"], off["t"]
        if lo <= md_ <= hi:
            out.append(event(f"us_fomc_min:{md_}", md_, "cb", "聯準會會議紀要", FED_CAL, country="US", time=mt, tz_note="14:00 ET", imp=2,
                             period=f"{int(us[5:7])} 月會議", detail={"kind": "minutes", "what": "上次會議的討論內容，常牽動利率預期", "no_value": "文字報告，沒有數值",
                                                                 "note": "聯準會行事曆已列出" if off else "聯準會官網寫明：例行會議的紀要在決議日三週後公布",
                                                                 **({} if off else {"rule": "決議日三週後公布，以聯準會行事曆為準"})}))
    cb, pend = _macro_points("cbc_rate"), mo.cbc_pending()
    csrc = _macro_src("cbc_rate")
    for d in mo.CBC_MEETINGS:
        if not lo <= d <= hi:
            continue
        done = d <= max([mo.CBC_CONFIRMED] + ([cb[-1][0]] if cb else [])) and not (pend and d >= pend)
        eff = (date.fromisoformat(d) + timedelta(days=1)).isoformat()     # 新利率從會議隔天起適用；沒調整就沒有新的一筆
        prev = _before(cb, eff) if done else (cb[-1][1] if cb and not pend else None)
        act = next((p[1] for p in cb if p[0] == eff), prev) if done else None
        out.append(event(f"tw_cbc:{d}", d, "cb", "台灣央行理監事會議", {**CBC_CAL, "as_of": csrc["as_of"]}, time="14:00" if d < "2027" else None,
                         tz_note="14:00 開會，會後公布" if d < "2027" else "會後公布", imp=3, unit="%", digits=3, prev=prev, actual=act, hist_key="cbc_rate",
                         stale=not done and mo.stale(mo.SERIES["cbc_rate"][3], "cbc_rate"),
                         detail={"kind": "decision", "after_meeting": True, "what": "決定重貼現率與信用管制，影響新台幣與金融、營建"}))
    return out


# ── 除權息、法說會、處置、休市、營收進度 ────────────────────────────────
def _closes() -> Dict[str, tuple]:
    """代號 → (收盤, 日期)；只取官方盤後那一份（盤中即時值不算收盤）。"""
    from stock_universe import build_full_universe
    return {s["code"]: (s["close"], s.get("quote_date")) for s in build_full_universe()
            if s.get("close") and s.get("quote_date") and not s.get("live") and not s.get("intraday_base")}


def _fetch_ex(_old) -> Dict:
    """上市、上櫃除權除息預告表。欄位與 calendar_events 同一份，另外取配股率。"""
    import requests
    import calendar_events as ce
    rows, bad = [], []
    for url, mk in ((ce.TWSE_EX, "TSE"), (ce.TPEX_EX, "OTC")):
        try:
            r = requests.get(url, headers=UA, timeout=(8, 20))
            if r.status_code != 200:
                raise SourceError(f"HTTP {r.status_code}")
            got = parse_ex(r.json(), mk)
            rows += got
        except Exception as e:
            bad.append(f"{'上市' if mk == 'TSE' else '上櫃'}（{type(e).__name__}: {str(e)[:60]}）")
            # 這個市場沿用上一批：每列記下原本的取得時間，畫面才不會標成今天取得（12/28 找錯，審查 13）
            rows += [dict(x, st=x.get("st") or (_old or {}).get("at")) for x in (_old or {}).get("rows") or [] if x["m"] == mk]
    if len(bad) == 2:
        raise SourceError("、".join(bad))
    try:
        px = _closes()
    except Exception as e:
        logger.warning(f"calendar ex 收盤價無法讀取：{type(e).__name__}")
        px = {}
    old = {(x["c"], x["d"]): x for x in (_old or {}).get("rows") or []}
    today = datetime.now(_TPE).strftime("%Y-%m-%d")
    for x in rows:
        c = px.get(x["c"])
        if c and c[1] < x["d"]:                      # 只用除權息日之前的收盤；過了就保留除權息前最後一次算的
            x["pc"], x["pd"] = c
        elif (x["c"], x["d"]) in old:
            x["pc"], x["pd"] = old[(x["c"], x["d"])].get("pc"), old[(x["c"], x["d"])].get("pd")
    have = {(x["c"], x["d"]) for x in rows}
    lo = (datetime.now(_TPE) - timedelta(days=70)).strftime("%Y-%m-%d")
    rows += [x for k, x in old.items() if k not in have and lo <= k[1] < today]      # 預告表只列未來：已過的留著給往回看
    return {"rows": rows, "part": "、".join(bad) or None}


def parse_ex(data, mk: str) -> List[Dict]:
    import calendar_events as ce
    if not isinstance(data, list):
        raise SourceError("回應不是陣列")
    out = []
    for r in data:
        ks = list(r)
        kd = ce._pick(ks, "ExDividendDate", "除權息日") or ce._pick(ks, "Date", avoid=("Announce",))
        d, c = ce._parse_date(r.get(kd)), str(r.get(ce._pick(ks, "Code", "代號") or "") or "").strip()
        if not d or not c:
            continue
        ty = str(r.get(ce._pick(ks, "Exdividend", "ExRrightsExDividend", "權息", avoid=("Date",)) or "") or "").strip()
        ty = ty.replace("除", "")
        cash, stock = _num(r.get(ce._pick(ks, "CashDividend") or "")), _num(r.get("StockDividendRatio"))
        out.append({"c": c, "n": str(r.get(ce._pick(ks, "Name", "名稱") or "") or "").strip(), "d": d.isoformat(), "m": mk,
                    "ty": ty if ty in ("息", "權", "權息") else None,
                    "cash": cash if cash else None, "stock": round(stock * 10, 6) if stock else None,
                    "sub": _num(r.get("SubscriptionRatio")) or None, "sub_px": _num(r.get("SubscriptionPricePerShare")) or None})   # 現金增資（上市才有這兩欄）
    if data and not out:
        raise SourceError(f"欄位對不上：{list(data[0])[:8]}")
    return out


def _ev_ex(lo: str, hi: str) -> List[Dict]:
    out, old = [], stale("ex")
    pay = (rec("news").get("extra") or {}).get("pay") or {}
    for r in rec("ex").get("rows") or []:
        ty = r.get("ty")
        cash, pc = r.get("cash"), r.get("pc")
        src = _src("ex", "證交所除權除息預告表" if r["m"] == "TSE" else "櫃買中心除權除息預告表")
        if r.get("st"):
            src["as_of"] = iso(r["st"])
        out.append(event(f"ex:{r['c']}:{r['d']}", r["d"], "ex", f"{r['n']} 除{ty or '權息'}",
                         src, code=r["c"], name=r["n"], unit="元", stale=old or bool(r.get("st")),
                         detail={"type": ty, "cash": cash, "stock": r.get("stock"), "sub": r.get("sub"), "sub_px": r.get("sub_px"), "prev_close": pc, "prev_close_date": r.get("pd"), "market": r["m"],
                                 "yield_pct": round(cash / pc * 100, 2) if cash and pc else None, "pay_date": pay.get(f"{r['c']}:{r['d']}")}))
        pd_ = pay.get(f"{r['c']}:{r['d']}")
        if pd_:                                              # 發放日取自公司公告；另外列一筆，領息那天看得到
            out.append(event(f"pay:{r['c']}:{pd_}", pd_, "ex", f"{r['n']} 現金股利發放", _src("news"), code=r["c"], name=r["n"], unit="元", stale=stale("news"),
                             detail={"kind": "pay", "type": "發放", "cash": cash, "ex_date": r["d"], "pay_date": pd_, "market": r["m"]}))
    return out


def _fetch_conf(_old) -> Dict:
    import material_news as mn
    d = mn.conferences()
    return {"rows": [{k: x.get(k) for k in ("code", "name", "market", "date", "end", "time", "announced", "changed", "place", "url")} for x in d["items"]]}


def _mk(v) -> Optional[str]:
    return {"上市": "TSE", "上櫃": "OTC", "TSE": "TSE", "OTC": "OTC"}.get(str(v or ""))


def _ev_conf(lo: str, hi: str) -> List[Dict]:
    out, old = [], stale("conf")
    for x in rec("conf").get("rows") or []:
        pl = x.get("place")
        out.append(event(f"conf:{x['code']}:{x['date']}", x["date"], "conf", f"{x['name']} 法說會", _src("conf"), code=x["code"], name=x["name"],
                         time=x.get("time") or None, stale=old,
                         detail={"place": pl, "online": (bool(re.search(r"線上|網路|視訊|直播|webcast|online|teams|zoom|webex", pl, re.I)) if pl else None),
                                 "url": x.get("url"), "end": x.get("end"), "announced": x.get("announced"), "changed": bool(x.get("changed")),
                                 "market": _mk(x.get("market"))}))
    return out


def _roc_range(s) -> Optional[tuple]:
    m = re.findall(r"(\d{3})[/.]?(\d{2})[/.]?(\d{2})", str(s or ""))
    try:
        d = [date(int(y) + 1911, int(mo), int(dd)).isoformat() for y, mo, dd in m]
    except ValueError:
        return None
    return (d[0], d[1]) if len(d) == 2 and d[0] <= d[1] else None


def _fetch_disp(_old) -> Dict:
    """處置名單：沿用 calendar_events 已抓好的官方名單（30 分鐘快取），結束的留 70 天。"""
    import calendar_events as ce
    d = ce.get_listed_watch() or {}
    rows, seen = [], set()
    for x in d.get("disposal") or []:
        r = _roc_range(x.get("period"))
        if r and (x["code"], r[0]) not in seen and _STOCK.fullmatch(x["code"]):
            seen.add((x["code"], r[0]))
            otc = x["name"].endswith("（櫃）")
            rows.append({"c": x["code"], "n": x["name"].removesuffix("（櫃）"), "a": r[0], "b": r[1], "w": x.get("reason") or None, "m": "OTC" if otc else "TSE"})
    errs = [e for e in d.get("errors") or [] if "disposal" in e or "上櫃" in e]
    if not rows and errs:
        raise SourceError("；".join(errs)[:120])
    lo = (datetime.now(_TPE) - timedelta(days=70)).strftime("%Y-%m-%d")
    rows += [x for x in (_old or {}).get("rows") or [] if (x["c"], x["a"]) not in seen and x["b"] >= lo]
    return {"rows": rows, "part": "；".join(errs)[:120] or None}


def _ev_disp(lo: str, hi: str) -> List[Dict]:
    out, old = [], stale("disp")
    for r in rec("disp").get("rows") or []:
        for k, d, t in (("start", r["a"], "開始處置"), ("end", r["b"], "處置最後一天")):
            out.append(event(f"disp:{r['c']}:{r['a']}:{k}", d, "disp", f"{r['n']} {t}", _src("disp"), code=r["c"], name=r["n"], stale=old,
                             detail={"from": r["a"], "to": r["b"], "kind": k, "reason": r.get("w"), "market": r["m"]}))
    return out


def _fetch_holidays(_old) -> Dict:
    import data_fetcher as df
    x = df.tw_holiday_calendar()
    if not x.get("dates"):
        raise SourceError("休市表是空的")
    was = ((_old or {}).get("extra") or {}).get("source") or {}
    if "official" in was.values() and "official" not in (x.get("source") or {}).values():
        raise SourceError("證交所休市表這次沒有回應，沿用上一份官方休市表")     # 12/30 斷線演練：不讓內建清單蓋掉官方那份
    return {"extra": x, "rows": []}


def _fetch_revenue(_old) -> Dict:
    from fundamentals import revenue_status
    r = revenue_status()
    p = str(r.get("expected_period") or "")
    if not re.fullmatch(r"\d{5}", p) or r.get("received_for_period") is None:
        raise SourceError("還沒有營收公布進度")
    return {"extra": {"period": f"{int(p[:3]) + 1911}-{p[3:]}", "done": r["received_for_period"], "total": r.get("universe_total")}, "rows": []}


def _fred_on() -> bool:
    import econ_calendar as ec
    return bool(ec._fred_key() or ec._fmp_key())


SOURCES: Dict[str, Dict] = {
    "us_fred": {"name": "美國總經數據（FRED）", "url": FRED_URL, "cats": ("macro",), "fetch": _fetch_us_fred, "every": 1800, "extra_due": _us_fred_pending,
                "max_age_h": 24 * 14, "configured": _fred_on, "off_note": "尚未設定 FRED 金鑰"},
    "central": {"name": "聯準會、台灣央行日程", "url": FED_CAL["url"], "cats": ("cb",), "events": _ev_central, "local": True},
    "ex": {"name": "除權除息預告表", "url": "https://www.twse.com.tw/zh/announcement/ex-right/twt48u.html", "cats": ("ex",), "fetch": _fetch_ex, "events": _ev_ex,
           "at": ("06:50", "17:50"), "trading": True, "max_age_h": 24 * 6},
    "conf": {"name": "公開資訊觀測站重大訊息", "url": "https://mops.twse.com.tw/mops/#/web/t100sb02_1", "cats": ("conf",), "fetch": _fetch_conf, "events": _ev_conf,
             "every": 1800, "max_age_h": 26},
    "disp": {"name": "處置有價證券名單", "url": "https://www.twse.com.tw/zh/announcement/punish.html", "cats": ("disp",), "fetch": _fetch_disp, "events": _ev_disp,
             "at": ("07:05", "18:35", "21:10"), "trading": True, "max_age_h": 24 * 6},
    "holidays": {"name": "證交所開休市日期", "url": cr.TWSE_HOL["url"], "cats": ("hol", "fut"), "fetch": _fetch_holidays, "at": ("07:10",), "max_age_h": 24 * 10},
    "revenue": {"name": "月營收公布進度", "url": "https://mops.twse.com.tw/mops/#/web/t21sc04_ifrs", "cats": ("rev",), "fetch": _fetch_revenue, "every": 7200, "max_age_h": 48},
}


def _join() -> None:
    import calendar_company
    import calendar_macro
    SOURCES.update({**calendar_macro.SOURCES, **calendar_company.SOURCES})


_join()


# ── 排程時刻 ────────────────────────────────────────────────────────────
def _slots(key: str, now: datetime, lo: int = -14, hi: int = 14) -> List[datetime]:
    """now 的第 lo～hi 天內排定的抓取時刻。"""
    m, out = SOURCES[key], []
    if not m.get("at"):
        return out
    closed = set(cr.holidays().get("dates") or []) if m.get("trading") else ()      # 12/31：整段只讀一次休市表（原本每一天各讀一次）
    for k in range(lo, hi + 1):
        d = now + timedelta(days=k)
        if (m.get("trading") or m.get("weekday")) and d.weekday() > 4 or d.date().isoformat() in closed:
            continue
        out += [d.replace(hour=int(h[:2]), minute=int(h[3:]), second=0, microsecond=0) for h in m.get("at") or ()]
    return out


def last_slot(key: str, now: datetime) -> Optional[datetime]:
    return max((x for x in _slots(key, now, hi=0) if x <= now), default=None)


def next_at(key: str) -> Optional[str]:
    m, r = SOURCES[key], rec(key)
    now = datetime.now(_TPE)
    if not m.get("fetch") or (m.get("configured") and not m["configured"]()):
        return None
    if r.get("fails"):
        from calendar_store import _BACKOFF
        return iso(max(now.timestamp(), (r.get("t") or 0) + _BACKOFF[min(r["fails"], len(_BACKOFF)) - 1]))
    if m.get("every"):
        return iso(max((r.get("t") or 0) + m["every"], now.timestamp()))
    c = min((x for x in _slots(key, now, lo=0) if x > now), default=None)
    return c.isoformat(timespec="seconds") if c else None


# ── 歷史 ────────────────────────────────────────────────────────────────
# hist_key → macro_official 的序列鍵
_MACRO_HIST = {"fed_target": "fed_target", "cbc_rate": "cbc_rate", "us_cpi": "us_cpi_yoy", "us_unemp": "us_unemp",
               "tw_cpi": "tw_cpi_yoy", "tw_unemp": "tw_unemp", "tw_signal": "tw_signal"}
_HIST_TITLE = {"fed_target": "聯準會利率（區間上緣）", "cbc_rate": "台灣央行重貼現率"}


def has_history(key: str) -> bool:
    import calendar_macro as cm
    return key in _MACRO_HIST or cm.has_history(key)


def history(key: str) -> Optional[Dict]:
    import macro_official as mo
    import calendar_macro as cm
    k = _MACRO_HIST.get(key)
    if not k:
        return cm.history(key) or {}
    pts = _macro_points(k)
    name, unit, freq, src, dg, _r = mo.SERIES[k]
    if freq == "S":
        pts = mo._steps(pts)
    s = _macro_src(k)
    return {"key": key, "title": IND[key][0] if key in IND else _HIST_TITLE.get(key, name), "unit": unit, "digits": dg, "freq": freq,
            "points": [{"period": p[0], "value": p[1], "released_at": None, **({"light": p[2]} if len(p) > 2 else {})} for p in pts],
            "source": s, "as_of": s["as_of"], "stale": mo.stale(src, k), "what": IND[key][7] if key in IND else None}
