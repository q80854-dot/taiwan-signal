# A1 第 4 版語義實證（2026-11-17）

以本地實際檔案（D:\TaiwanSignalData\抓資料）計算。以下為腳本與原始輸出，未經改寫。

## semantics.py

```python
"""Empirical semantics checks on real files (writes UTF-8 report)."""
import os, json, gzip, collections, random, sys
R = r"D:\TaiwanSignalData\抓資料"
out = open(sys.argv[1], "w", encoding="utf-8")
def P(*a): print(*a, file=out, flush=True)
def load(p):
    b = open(p, "rb").read()
    return json.loads(gzip.decompress(b) if p.endswith(".gz") else b)
FM = os.path.join(R, "fm", "raw"); fmfiles = os.listdir(FM)
def fm_rows(ds, code):
    rows = []
    for f in fmfiles:
        if f.startswith(f"{ds}__{code}__") or f in (f"{ds}__{code}.json", f"{ds}__{code}.json.gz"):
            rows += load(os.path.join(FM, f)).get("data") or []
    return rows
# 1) TaiwanStockPrice units: money ≈ volume * close ; spread = close - prev close
for code in ["2330", "3008", "6488", "8069"]:
    rows = sorted(fm_rows("TaiwanStockPrice", code), key=lambda r: r["date"])
    ok_sp = bad_sp = 0; ratios = []
    for a, b in zip(rows, rows[1:]):
        if a["close"] > 0 and b["close"] > 0 and b["Trading_Volume"] > 0:
            if abs(round(b["close"] - a["close"], 4) - b["spread"]) < 1e-6: ok_sp += 1
            else: bad_sp += 1
            vwap = b["Trading_money"] / b["Trading_Volume"]
            ratios.append(vwap / b["close"])
    ratios.sort()
    P(f"Price {code}: rows={len(rows)} spread=close-prevclose ok={ok_sp} bad={bad_sp}; (money/volume)/close median={ratios[len(ratios)//2]:.4f} p1={ratios[len(ratios)//100]:.4f} p99={ratios[-len(ratios)//100]:.4f}")
# 2) FinMind volume vs TPEx official 成交股數 (不含定價) for OTC stocks across years
TD = os.path.join(R, "tpex_daily", "raw")
days = sorted(f for f in os.listdir(TD) if f.endswith(".json.gz"))
random.seed(7)
sample_days = [days[i] for i in range(0, len(days), max(1, len(days) // 12))]
cmp = collections.Counter(); examples = collections.defaultdict(list)
cache = {}
for f in sample_days:
    d = f[4:14]
    j = load(os.path.join(TD, f)); t = (j.get("tables") or [{}])[0]
    fields = [x.strip() for x in t.get("fields") or []]
    if "成交股數" not in fields:
        continue
    iv = fields.index("成交股數"); ic = fields.index("代號")
    rowsx = t.get("data") or []
    for r in random.sample(rowsx, min(15, len(rowsx))):
        code = r[ic].strip()
        try:
            offv = int(str(r[iv]).replace(",", ""))
        except Exception:
            continue
        if code not in cache:
            cache[code] = {x["date"]: x for x in fm_rows("TaiwanStockPrice", code)}
        fm = cache[code].get(d)
        if not fm:
            cmp["fm_missing"] += 1; continue
        diff = fm["Trading_Volume"] - offv
        k = "equal" if diff == 0 else ("fm_greater" if diff > 0 else "fm_less")
        cmp[(d[:4], k)] += 1
        if k != "equal" and len(examples[k]) < 6:
            examples[k].append((d, code, fm["Trading_Volume"], offv))
P("FinMind TaiwanStockPrice.Trading_Volume vs 櫃買官方 成交股數（不含定價）抽樣：")
for k, v in sorted(cmp.items(), key=str): P("  ", k, v)
for k, v in examples.items(): P("  例", k, v)
# 3) Margin units: compare FinMind MarginPurchaseTodayBalance vs TPEx 資餘額(張)
TC = os.path.join(R, "tpex_chips", "raw")
mdays = sorted(f for f in os.listdir(TC) if f.startswith("margin_") and f.endswith(".json.gz"))
mc = collections.Counter(); mex = []
for f in [mdays[i] for i in range(0, len(mdays), max(1, len(mdays) // 8))]:
    d = f[7:17]; j = load(os.path.join(TC, f)); t = (j.get("tables") or [{}])[0]
    fields = [x.strip() for x in t.get("fields") or []]
    if "資餘額" not in fields: continue
    ib = fields.index("資餘額"); ic = fields.index("代號")
    for r in (t.get("data") or [])[:40]:
        code = r[ic].strip()
        rows = {x["date"]: x for x in fm_rows("TaiwanStockMarginPurchaseShortSale", code)}
        fm = rows.get(d)
        if not fm: mc["fm_missing"] += 1; continue
        off = int(str(r[ib]).replace(",", ""))
        mc["equal" if fm["MarginPurchaseTodayBalance"] == off else "diff"] += 1
        if fm["MarginPurchaseTodayBalance"] != off and len(mex) < 5: mex.append((d, code, fm["MarginPurchaseTodayBalance"], off))
P("FinMind MarginPurchaseTodayBalance vs 櫃買 資餘額(張)：", dict(mc), mex)
# margin identity Today = Yesterday + Buy - Sell - CashRepayment on FinMind
idc = collections.Counter()
for code in ["2330", "2409", "6488", "3008"]:
    for r in fm_rows("TaiwanStockMarginPurchaseShortSale", code):
        idc["mp_ok" if r["MarginPurchaseTodayBalance"] == r["MarginPurchaseYesterdayBalance"] + r["MarginPurchaseBuy"] - r["MarginPurchaseSell"] - r["MarginPurchaseCashRepayment"] else "mp_bad"] += 1
        idc["ss_ok" if r["ShortSaleTodayBalance"] == r["ShortSaleYesterdayBalance"] + r["ShortSaleSell"] - r["ShortSaleBuy"] - r["ShortSaleCashRepayment"] else "ss_bad"] += 1
P("融資券恆等式（2330、2409、6488、3008）：", dict(idc))
# 4) Institutional 'name' categories by year
yr = collections.defaultdict(collections.Counter)
for code in ["2330", "2317", "6488", "8069", "1101", "3008"]:
    for r in fm_rows("TaiwanStockInstitutionalInvestorsBuySell", code):
        yr[r["date"][:4]][r["name"]] += 1
for y in sorted(yr): P("法人類別", y, dict(yr[y]))
# 5) DayTrading units: BuyAmount vs Volume*price approx
for code in ["2330", "6488"]:
    pr = {x["date"]: x for x in fm_rows("TaiwanStockPrice", code)}
    rs = []
    for r in fm_rows("TaiwanStockDayTrading", code):
        p = pr.get(r["date"])
        if p and r["Volume"] > 0 and p["close"] > 0:
            rs.append(r["BuyAmount"] / r["Volume"] / p["close"])
    rs.sort()
    if rs: P(f"當沖 {code}: BuyAmount/Volume/close median={rs[len(rs)//2]:.4f} n={len(rs)}")
out.close()

```

### 輸出

```
Price 2330: rows=4632 spread=close-prevclose ok=4592 bad=39; (money/volume)/close median=0.9995 p1=0.9855 p99=1.0133
Price 3008: rows=4632 spread=close-prevclose ok=4606 bad=25; (money/volume)/close median=1.0019 p1=0.9721 p99=1.0297
Price 6488: rows=2938 spread=close-prevclose ok=2693 bad=240; (money/volume)/close median=1.0014 p1=0.9672 p99=1.0353
Price 8069: rows=4632 spread=close-prevclose ok=4617 bad=14; (money/volume)/close median=1.0027 p1=0.9699 p99=1.0328
FinMind TaiwanStockPrice.Trading_Volume vs 櫃買官方 成交股數（不含定價）抽樣：
   fm_missing 99
   ('2008', 'equal') 34
   ('2008', 'fm_greater') 77
  例 fm_greater [('2008-01-02', '5701', 13105050, 13078000), ('2008-01-02', '3317', 1032100, 1027000), ('2008-01-02', '4126', 604058, 601000), ('2008-01-02', '3455', 117200, 117000), ('2008-01-02', '6279', 61080, 61000), ('2008-01-02', '4527', 18493, 18000)]
FinMind MarginPurchaseTodayBalance vs 櫃買 資餘額(張)： {'equal': 309, 'fm_missing': 51} []
融資券恆等式（2330、2409、6488、3008）： {'mp_ok': 16489, 'ss_ok': 16489}
法人類別 2008 {'Dealer': 244, 'Foreign_Investor': 244, 'Investment_Trust': 244}
法人類別 2009 {'Foreign_Investor': 251, 'Investment_Trust': 251, 'Dealer': 251}
法人類別 2010 {'Foreign_Investor': 251, 'Investment_Trust': 251, 'Dealer': 251}
法人類別 2011 {'Foreign_Investor': 247, 'Investment_Trust': 247, 'Dealer': 247}
法人類別 2012 {'Foreign_Investor': 937, 'Investment_Trust': 937, 'Dealer': 937}
法人類別 2013 {'Foreign_Investor': 1230, 'Investment_Trust': 1230, 'Dealer': 1230}
法人類別 2014 {'Foreign_Investor': 1262, 'Investment_Trust': 1262, 'Dealer': 1142, 'Dealer_self': 120, 'Dealer_Hedging': 120}
法人類別 2015 {'Foreign_Investor': 1440, 'Investment_Trust': 1440, 'Dealer_self': 1287, 'Dealer_Hedging': 1287, 'Dealer': 153}
法人類別 2016 {'Foreign_Investor': 1462, 'Investment_Trust': 1462, 'Dealer_self': 1462, 'Dealer_Hedging': 1462}
法人類別 2017 {'Dealer_Hedging': 1474, 'Dealer_self': 1474, 'Foreign_Investor': 1474, 'Investment_Trust': 1474, 'Foreign_Dealer_Self': 50}
法人類別 2018 {'Foreign_Investor': 1476, 'Foreign_Dealer_Self': 1467, 'Investment_Trust': 1476, 'Dealer_self': 1476, 'Dealer_Hedging': 1476}
法人類別 2019 {'Foreign_Investor': 1452, 'Foreign_Dealer_Self': 1452, 'Investment_Trust': 1452, 'Dealer_self': 1452, 'Dealer_Hedging': 1452}
法人類別 2020 {'Foreign_Investor': 1470, 'Foreign_Dealer_Self': 1470, 'Investment_Trust': 1470, 'Dealer_self': 1470, 'Dealer_Hedging': 1470}
法人類別 2021 {'Foreign_Investor': 1464, 'Foreign_Dealer_Self': 1464, 'Investment_Trust': 1464, 'Dealer_self': 1464, 'Dealer_Hedging': 1464}
法人類別 2022 {'Foreign_Investor': 1476, 'Foreign_Dealer_Self': 1476, 'Investment_Trust': 1476, 'Dealer_self': 1476, 'Dealer_Hedging': 1476}
法人類別 2023 {'Foreign_Investor': 1434, 'Foreign_Dealer_Self': 1434, 'Investment_Trust': 1434, 'Dealer_self': 1434, 'Dealer_Hedging': 1434}
法人類別 2024 {'Foreign_Dealer_Self': 1452, 'Dealer_self': 1452, 'Dealer_Hedging': 1452, 'Foreign_Investor': 1452, 'Investment_Trust': 1452}
法人類別 2025 {'Foreign_Dealer_Self': 1456, 'Investment_Trust': 1456, 'Dealer_self': 1456, 'Dealer_Hedging': 1456, 'Foreign_Investor': 1456}
法人類別 2026 {'Foreign_Dealer_Self': 1248, 'Investment_Trust': 1248, 'Dealer_self': 1248, 'Dealer_Hedging': 1248, 'Foreign_Investor': 1248}
當沖 2330: BuyAmount/Volume/close median=0.9989 n=3135
當沖 6488: BuyAmount/Volume/close median=1.0012 n=2639

```

## otc_cmp.py

```python
"""FinMind TaiwanStockPrice vs TPEx official otc (不含定價): close / open / high / low / volume equality by year."""
import os, json, gzip, collections, random, sys
R = r"D:\TaiwanSignalData\抓資料"
out = open(sys.argv[1], "w", encoding="utf-8")
def P(*a): print(*a, file=out, flush=True)
def load(p):
    b = open(p, "rb").read()
    return json.loads(gzip.decompress(b) if p.endswith(".gz") else b)
FM = os.path.join(R, "fm", "raw"); fmfiles = os.listdir(FM)
def fm_price(code):
    rows = {}
    for f in fmfiles:
        if f.startswith(f"TaiwanStockPrice__{code}__") or f.split(".")[0] == f"TaiwanStockPrice__{code}":
            for r in load(os.path.join(FM, f)).get("data") or []:
                rows[r["date"]] = r
    return rows
TD = os.path.join(R, "tpex_daily", "raw")
byday = {}
for f in os.listdir(TD):
    if f.startswith("otc_"):
        d = f[4:14]
        if d not in byday or f.endswith(".gz"):
            byday[d] = f
days = sorted(byday)
random.seed(11)
pick = [days[i] for i in range(0, len(days), max(1, len(days) // 40))]
cnt = collections.defaultdict(collections.Counter); ex = collections.defaultdict(list); cache = {}
def num(x):
    s = str(x).replace(",", "").strip()
    try: return float(s)
    except Exception: return None
for d in pick:
    j = load(os.path.join(TD, byday[d])); t = (j.get("tables") or [{}])[0]
    fields = [x.strip().replace("<br>", "") for x in t.get("fields") or []]
    idx = {k: fields.index(k) for k in ("代號", "收盤", "開盤", "最高", "最低", "成交股數") if k in fields}
    if len(idx) < 6:
        cnt[d[:4]]["header_mismatch"] += 1; continue
    rows = [r for r in (t.get("data") or []) if len(r[idx["代號"]].strip()) == 4]
    for r in random.sample(rows, min(20, len(rows))):
        code = r[idx["代號"]].strip()
        if code not in cache: cache[code] = fm_price(code)
        fm = cache[code].get(d)
        if not fm: cnt[d[:4]]["fm_missing"] += 1; continue
        c = num(r[idx["收盤"]]); v = num(r[idx["成交股數"]])
        if c is None: cnt[d[:4]]["official_no_close"] += 1; continue
        y = d[:4]
        cnt[y]["close_eq" if abs(fm["close"] - c) < 1e-6 else "close_ne"] += 1
        for k, fk in (("開盤", "open"), ("最高", "max"), ("最低", "min")):
            o = num(r[idx[k]])
            if o is not None: cnt[y][f"{fk}_eq" if abs(fm[fk] - o) < 1e-6 else f"{fk}_ne"] += 1
        if v is not None:
            dv = fm["Trading_Volume"] - v
            cnt[y]["vol_eq" if dv == 0 else ("vol_fm_gt" if dv > 0 else "vol_fm_lt")] += 1
            if dv < 0 and len(ex["vol_lt"]) < 5: ex["vol_lt"].append((d, code, fm["Trading_Volume"], v))
        if abs(fm["close"] - c) >= 1e-6 and len(ex["close"]) < 8: ex["close"].append((d, code, fm["close"], c))
tot = collections.Counter()
for y in sorted(cnt):
    P(y, dict(cnt[y])); tot.update(cnt[y])
P("TOTAL", dict(tot))
for k, v in ex.items(): P("例", k, v)
out.close()

```

### 輸出

```
2008 {'close_eq': 57, 'open_eq': 57, 'max_eq': 57, 'min_eq': 57, 'vol_fm_gt': 40, 'fm_missing': 3, 'vol_eq': 17}
2009 {'close_eq': 38, 'open_eq': 38, 'max_eq': 38, 'min_eq': 38, 'vol_fm_gt': 29, 'vol_eq': 9, 'fm_missing': 2}
2010 {'close_eq': 39, 'open_eq': 39, 'max_eq': 39, 'min_eq': 39, 'vol_fm_gt': 38, 'vol_eq': 1, 'fm_missing': 1}
2011 {'close_eq': 39, 'open_eq': 39, 'max_eq': 39, 'min_eq': 39, 'vol_fm_gt': 26, 'vol_eq': 13, 'fm_missing': 1}
2012 {'close_eq': 39, 'open_eq': 39, 'max_eq': 39, 'min_eq': 39, 'vol_fm_gt': 31, 'vol_eq': 8, 'official_no_close': 1}
2013 {'close_eq': 39, 'open_eq': 39, 'max_eq': 39, 'min_eq': 39, 'vol_fm_gt': 30, 'vol_eq': 9, 'official_no_close': 1}
2014 {'close_eq': 58, 'open_eq': 58, 'max_eq': 58, 'min_eq': 58, 'vol_fm_gt': 52, 'official_no_close': 2, 'vol_eq': 6}
2015 {'close_eq': 39, 'open_eq': 39, 'max_eq': 39, 'min_eq': 39, 'vol_fm_gt': 22, 'vol_eq': 17, 'official_no_close': 1}
2016 {'close_eq': 40, 'open_eq': 40, 'max_eq': 40, 'min_eq': 40, 'vol_eq': 12, 'vol_fm_gt': 28}
2017 {'close_eq': 37, 'open_eq': 37, 'max_eq': 37, 'min_eq': 37, 'vol_eq': 6, 'official_no_close': 3, 'vol_fm_gt': 31}
2018 {'close_eq': 40, 'open_eq': 40, 'max_eq': 40, 'min_eq': 40, 'vol_eq': 8, 'vol_fm_gt': 32}
2019 {'close_eq': 40, 'open_eq': 40, 'max_eq': 40, 'min_eq': 40, 'vol_fm_gt': 31, 'vol_eq': 9}
2020 {'close_eq': 40, 'open_eq': 40, 'max_eq': 40, 'min_eq': 40, 'vol_fm_gt': 38, 'vol_eq': 2}
2021 {'close_eq': 60, 'open_eq': 60, 'max_eq': 60, 'min_eq': 60, 'vol_fm_gt': 57, 'vol_eq': 3}
2022 {'close_eq': 40, 'open_eq': 40, 'max_eq': 40, 'min_eq': 40, 'vol_fm_gt': 37, 'vol_eq': 3}
2023 {'close_eq': 39, 'open_eq': 39, 'max_eq': 39, 'min_eq': 39, 'vol_fm_gt': 37, 'vol_eq': 2, 'official_no_close': 1}
2024 {'close_eq': 40, 'open_eq': 40, 'max_eq': 40, 'min_eq': 40, 'vol_fm_gt': 40}
2025 {'close_eq': 40, 'open_eq': 40, 'max_eq': 40, 'min_eq': 40, 'vol_fm_gt': 39, 'vol_eq': 1}
2026 {'close_eq': 40, 'open_eq': 40, 'max_eq': 40, 'min_eq': 40, 'vol_fm_gt': 39, 'vol_eq': 1}
TOTAL {'close_eq': 804, 'open_eq': 804, 'max_eq': 804, 'min_eq': 804, 'vol_fm_gt': 677, 'fm_missing': 7, 'vol_eq': 127, 'official_no_close': 9}

```

## insti.py

```python
import os, json, gzip, collections, sys
R = r"D:\TaiwanSignalData\抓資料\fm\raw"; fs = os.listdir(R)
out = open(sys.argv[1], "w", encoding="utf-8")
def load(p):
    b = open(p, "rb").read()
    return json.loads(gzip.decompress(b) if p.endswith(".gz") else b)
first = collections.defaultdict(lambda: "9999"); last = collections.defaultdict(lambda: "0000")
n = 0
for f in fs:
    if not f.startswith("TaiwanStockInstitutionalInvestorsBuySell__"):
        continue
    n += 1
    for r in load(os.path.join(R, f)).get("data") or []:
        k = r["name"]; first[k] = min(first[k], r["date"]); last[k] = max(last[k], r["date"])
print("files", n, file=out)
for k in sorted(first): print(k, first[k], last[k], file=out)
# unit check: (buy+sell of all categories)/2 vs Trading_Volume for 2330, 6488
def rows(ds, code):
    o = []
    for f in fs:
        if f.startswith(f"{ds}__{code}__") or f.split(".")[0] == f"{ds}__{code}":
            o += load(os.path.join(R, f)).get("data") or []
    return o
for code in ["2330", "6488", "2317"]:
    pv = {r["date"]: r["Trading_Volume"] for r in rows("TaiwanStockPrice", code)}
    agg = collections.defaultdict(int)
    for r in rows("TaiwanStockInstitutionalInvestorsBuySell", code):
        agg[r["date"]] = max(agg[r["date"]], r["buy"], r["sell"])
    rat = sorted(agg[d] / pv[d] for d in agg if pv.get(d))
    print(code, "max(單一類別 buy/sell)/Trading_Volume：median", round(rat[len(rat)//2], 4), "max", round(rat[-1], 4), "n", len(rat), file=out)
out.close()

```

### 輸出

```
files 5592
Dealer 2008-01-02 2026-10-28
Dealer_Hedging 2014-12-01 2026-11-13
Dealer_self 2014-12-01 2026-11-13
Foreign_Dealer_Self 2017-12-18 2026-11-13
Foreign_Investor 2008-01-02 2026-11-13
Investment_Trust 2008-01-02 2026-11-13
2330 max(單一類別 buy/sell)/Trading_Volume：median 0.7391 max 0.972 n 3556
6488 max(單一類別 buy/sell)/Trading_Volume：median 0.3548 max 7.9651 n 2887
2317 max(單一類別 buy/sell)/Trading_Volume：median 0.5301 max 0.9513 n 3548

```
