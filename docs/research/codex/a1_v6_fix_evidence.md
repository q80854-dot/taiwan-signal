# A1 第 6 版遺留修正實證（2026-11-17）

以本地實際檔案計算，腳本與原始輸出未經改寫。

## f14.py

```python
"""F14: FinMind institutional & margin fields vs TPEx official tables, per field, sampled across years (OTC only)."""
import os, json, gzip, sys, collections, random
R = r"D:\TaiwanSignalData\抓資料"
out = open(sys.argv[1], "w", encoding="utf-8")
def P(*a): print(*a, file=out, flush=True)
def load(p):
    b = open(p, "rb").read()
    return json.loads(gzip.decompress(b) if p.endswith(".gz") else b)
FM = os.path.join(R, "fm", "raw"); fmf = os.listdir(FM)
cache = {}
def fm(ds, code):
    k = (ds, code)
    if k not in cache:
        d = collections.defaultdict(list)
        for f in fmf:
            if f.startswith(f"{ds}__{code}__") or f.split(".")[0] == f"{ds}__{code}":
                for r in load(os.path.join(FM, f)).get("data") or []:
                    d[r["date"]].append(r)
        cache[k] = d
    return cache[k]
def num(x):
    try: return int(str(x).replace(",", "").strip())
    except Exception: return None
def table(kind, g, d):
    raw = os.path.join(R, g, "raw")
    for ext in (".json.gz", ".json"):
        p = os.path.join(raw, f"{kind}_{d}{ext}")
        if os.path.exists(p):
            for t in load(p).get("tables") or []:
                if t.get("data"):
                    return t
    return None
random.seed(5)
# ---- institutional
days = sorted({f[6:16] for f in os.listdir(os.path.join(R, "tpex_chips", "raw")) if f.startswith("insti_")})
pick = [days[i] for i in range(0, len(days), max(1, len(days) // 30))]
res = collections.defaultdict(collections.Counter); ex = []
for d in pick:
    t = table("insti", "tpex_chips", d)
    if not t: continue
    n = len(t["fields"])
    rows = [r for r in t["data"] if len(str(r[0]).strip()) == 4]
    for r in random.sample(rows, min(15, len(rows))):
        code = str(r[0]).strip()
        fmd = {x["name"]: x for x in fm("TaiwanStockInstitutionalInvestorsBuySell", code).get(d, [])}
        if not fmd: res[d[:4]]["fm_missing"] += 1; continue
        vals = [num(x) for x in r[2:]]
        # official groups of 3 (buy, sell, net)
        groups = [(vals[i], vals[i + 1]) for i in range(0, len(vals) - 1, 3)]
        for name in ("Foreign_Investor", "Investment_Trust", "Foreign_Dealer_Self", "Dealer_self", "Dealer_Hedging"):
            x = fmd.get(name)
            if not x: continue
            hit = [i for i, g in enumerate(groups) if g == (x["buy"], x["sell"])]
            res[(n, name)]["match_group_" + (",".join(map(str, hit)) if hit else "none")] += 1
            if not hit and len(ex) < 8: ex.append((d, code, name, x["buy"], x["sell"], groups))
P("法人：FinMind 各類別 (buy, sell) 對到櫃買官方第幾組（組號從 0 起；欄數 n＝官方表頭欄數）")
for k in sorted(res, key=str): P("  ", k, dict(res[k]))
for e in ex: P("  不符例", e)
# ---- margin
mmap = {"MarginPurchaseYesterdayBalance": "前資餘額(張)", "MarginPurchaseBuy": "資買", "MarginPurchaseSell": "資賣",
        "MarginPurchaseCashRepayment": "現償", "MarginPurchaseTodayBalance": "資餘額", "MarginPurchaseLimit": "資限額",
        "ShortSaleYesterdayBalance": "前券餘額(張)", "ShortSaleSell": "券賣", "ShortSaleBuy": "券買",
        "ShortSaleCashRepayment": "券償", "ShortSaleTodayBalance": "券餘額", "ShortSaleLimit": "券限額", "OffsetLoanAndShort": "資券相抵(張)"}
mdays = sorted({f[7:17] for f in os.listdir(os.path.join(R, "tpex_chips", "raw")) if f.startswith("margin_")})
mpick = [mdays[i] for i in range(0, len(mdays), max(1, len(mdays) // 40))]
mres = collections.Counter(); mex = collections.defaultdict(list); yrs = set()
for d in mpick:
    t = table("margin", "tpex_chips", d)
    if not t: continue
    fl = [x.strip() for x in t["fields"]]
    rows = [r for r in t["data"] if len(str(r[0]).strip()) == 4]
    for r in random.sample(rows, min(15, len(rows))):
        code = str(r[0]).strip()
        x = fm("TaiwanStockMarginPurchaseShortSale", code).get(d)
        if not x: mres["fm_missing"] += 1; continue
        x = x[0]; yrs.add(d[:4])
        for fk, ok in mmap.items():
            if ok not in fl: mres[(fk, "official_col_missing")] += 1; continue
            ov = num(r[fl.index(ok)])
            if ov is None: mres[(fk, "official_nonnum")] += 1; continue
            k = "eq" if x[fk] == ov else "ne"
            mres[(fk, k)] += 1
            if k == "ne" and len(mex[fk]) < 3: mex[fk].append((d, code, x[fk], ov))
P("融資券：FinMind 欄位 vs 櫃買官方欄位，抽樣年份", sorted(yrs))
for k in sorted(mres, key=str): P("  ", k, mres[k])
for k, v in mex.items(): P("  不符例", k, v)
out.close()

```

### 輸出

```
法人：FinMind 各類別 (buy, sell) 對到櫃買官方第幾組（組號從 0 起；欄數 n＝官方表頭欄數）
   (16, 'Dealer_Hedging') {'match_group_0,1': 7, 'match_group_1,2,3': 49, 'match_group_none': 36, 'match_group_1': 14, 'match_group_1,3': 5, 'match_group_0,2,3': 1, 'match_group_0,1,3,4': 2, 'match_group_2,3': 1, 'match_group_2': 4, 'match_group_1,2,3,4': 1}
   (16, 'Dealer_self') {'match_group_none': 39, 'match_group_1,2,3': 49, 'match_group_0,3': 2, 'match_group_3': 9, 'match_group_1,3': 3, 'match_group_1,2': 1, 'match_group_4': 1, 'match_group_1': 7, 'match_group_0,2,3': 1, 'match_group_0,1': 3, 'match_group_0': 2, 'match_group_2,3': 1, 'match_group_0,1,3': 1, 'match_group_1,2,3,4': 1}
   (16, 'Foreign_Dealer_Self') {'match_group_1,2,3': 4, 'match_group_none': 2, 'match_group_1': 5, 'match_group_1,3': 1}
   (16, 'Foreign_Investor') {'match_group_0,1': 11, 'match_group_0': 102, 'match_group_0,3': 2, 'match_group_0,2': 1, 'match_group_0,2,3': 1, 'match_group_0,1,3,4': 2, 'match_group_0,1,3': 1}
   (16, 'Investment_Trust') {'match_group_0,1': 11, 'match_group_1,2,3': 49, 'match_group_1': 47, 'match_group_1,3': 8, 'match_group_1,2': 1, 'match_group_0,1,3,4': 2, 'match_group_0,1,3': 1, 'match_group_1,2,3,4': 1}
   (24, 'Dealer_Hedging') {'match_group_1,3,4,5,6': 167, 'match_group_1,3,5': 32, 'match_group_1,5': 3, 'match_group_5,6': 73, 'match_group_0,1,2,3,5': 7, 'match_group_5': 46, 'match_group_1,4,5,6': 2}
   (24, 'Dealer_self') {'match_group_1,3,4,5,6': 167, 'match_group_4,6': 42, 'match_group_1,3,4': 65, 'match_group_4': 46, 'match_group_1,4': 7, 'match_group_1,4,5,6': 2, 'match_group_0,1,2,3,4': 1}
   (24, 'Foreign_Dealer_Self') {'match_group_1,3,4,5,6': 167, 'match_group_1,3,5': 32, 'match_group_1,5': 3, 'match_group_1,3,4': 65, 'match_group_0,1,2,3,5': 7, 'match_group_1,3': 31, 'match_group_1,4': 7, 'match_group_1': 15, 'match_group_1,4,5,6': 2, 'match_group_0,1,2,3,4': 1}
   (24, 'Foreign_Investor') {'match_group_0,2': 322, 'match_group_0,1,2,3,5': 7, 'match_group_0,1,2,3,4': 1}
   (24, 'Investment_Trust') {'match_group_1,3,4,5,6': 167, 'match_group_1,3,5': 32, 'match_group_3': 27, 'match_group_1,3,4': 65, 'match_group_0,1,2,3,5': 7, 'match_group_1,3': 31, 'match_group_0,1,2,3,4': 1}
  不符例 ('2015-03-30', '6156', 'Dealer_self', 2000, 4000, [(0, 0), (0, 0), (-2000, 2000), (-2000, 0), (0, -2000)])
  不符例 ('2015-03-30', '8071', 'Dealer_self', 0, 48000, [(0, 0), (0, 0), (-48000, 0), (-48000, 0), (0, -48000)])
  不符例 ('2015-03-30', '4513', 'Dealer_self', 0, 4000, [(0, 0), (0, 0), (-4000, 0), (-4000, 0), (0, -4000)])
  不符例 ('2015-03-30', '8349', 'Dealer_Hedging', 0, 2321, [(0, 0), (0, 27000), (-2321, 0), (0, 0), (-2321, -29321)])
  不符例 ('2015-03-30', '8069', 'Dealer_Hedging', 0, 115000, [(24000, 1357000), (0, 0), (-115000, 0), (0, 0), (-115000, -1448000)])
  不符例 ('2015-03-30', '5483', 'Dealer_self', 20000, 0, [(304000, 1477000), (0, 0), (-382000, 20000), (20000, 30000), (-402000, -1555000)])
  不符例 ('2015-03-30', '5483', 'Dealer_Hedging', 30000, 432000, [(304000, 1477000), (0, 0), (-382000, 20000), (20000, 30000), (-402000, -1555000)])
  不符例 ('2015-03-30', '5287', 'Dealer_Hedging', 3000, 3000, [(30000, 11441), (0, 0), (0, 0), (0, 3000), (0, 18559)])
融資券：FinMind 欄位 vs 櫃買官方欄位，抽樣年份 ['2008', '2009', '2010', '2011', '2012', '2013', '2014', '2015', '2016', '2017', '2018', '2019', '2020', '2021', '2022', '2023', '2024', '2025', '2026']
   ('MarginPurchaseBuy', 'eq') 610
   ('MarginPurchaseCashRepayment', 'eq') 610
   ('MarginPurchaseLimit', 'eq') 610
   ('MarginPurchaseSell', 'eq') 610
   ('MarginPurchaseTodayBalance', 'eq') 610
   ('MarginPurchaseYesterdayBalance', 'eq') 610
   ('OffsetLoanAndShort', 'eq') 610
   ('ShortSaleBuy', 'eq') 610
   ('ShortSaleCashRepayment', 'eq') 610
   ('ShortSaleLimit', 'eq') 610
   ('ShortSaleSell', 'eq') 610
   ('ShortSaleTodayBalance', 'eq') 610
   ('ShortSaleYesterdayBalance', 'eq') 610
   fm_missing 5

```

## f14b.py

```python
"""F14b: institutional nonzero rows only. Official layout:
16 欄（2014-12～2017-12）：外資及陸資 買/賣/淨, 投信 買/賣/淨, 自營淨, 自營自行 買/賣/淨, 自營避險 買/賣/淨, 合計
24 欄：7 組（買/賣/淨）無組名 + 合計"""
import os, json, gzip, sys, collections, random
R = r"D:\TaiwanSignalData\抓資料"
out = open(sys.argv[1], "w", encoding="utf-8")
def P(*a): print(*a, file=out, flush=True)
def load(p):
    b = open(p, "rb").read()
    return json.loads(gzip.decompress(b) if p.endswith(".gz") else b)
FM = os.path.join(R, "fm", "raw"); fmf = os.listdir(FM); cache = {}
def fm(code):
    if code not in cache:
        d = collections.defaultdict(dict)
        for f in fmf:
            if f.startswith(f"TaiwanStockInstitutionalInvestorsBuySell__{code}__") or f.split(".")[0] == f"TaiwanStockInstitutionalInvestorsBuySell__{code}":
                for r in load(os.path.join(FM, f)).get("data") or []:
                    d[r["date"]][r["name"]] = r
        cache[code] = d
    return cache[code]
def num(x):
    try: return int(str(x).replace(",", "").strip())
    except Exception: return None
raw = os.path.join(R, "tpex_chips", "raw")
days = sorted({f[6:16] for f in os.listdir(raw) if f.startswith("insti_")})
pick = [days[i] for i in range(0, len(days), max(1, len(days) // 40))]
random.seed(9); res = collections.defaultdict(collections.Counter); ex = []
for d in pick:
    t = next((t for t in load(os.path.join(raw, f"insti_{d}.json.gz")).get("tables") or [] if t.get("data")), None)
    if not t: continue
    n = len(t["fields"]); v = lambda r: [num(x) for x in r[2:]]
    for r in random.sample(t["data"], min(60, len(t["data"]))):
        code = str(r[0]).strip()
        if len(code) != 4: continue
        fmd = fm(code).get(d)
        if not fmd: continue
        vals = v(r)
        if n == 16:
            groups = {"外資及陸資": (vals[0], vals[1]), "投信": (vals[3], vals[4]), "自營自行": (vals[7], vals[8]), "自營避險": (vals[10], vals[11])}
        else:
            groups = {f"第{i}組": (vals[3 * i], vals[3 * i + 1]) for i in range(7)}
        for name in ("Foreign_Investor", "Investment_Trust", "Foreign_Dealer_Self", "Dealer_self", "Dealer_Hedging"):
            x = fmd.get(name)
            if not x or (x["buy"] == 0 and x["sell"] == 0): continue
            hit = [k for k, g in groups.items() if g == (x["buy"], x["sell"])]
            res[(n, name)]["+".join(hit) if hit else "none"] += 1
            if not hit and len(ex) < 6: ex.append((d, code, name, x["buy"], x["sell"], groups))
P("法人（只計 FinMind buy 或 sell 非零的列）：FinMind 類別 → 對到的官方組")
for k in sorted(res, key=str): P("  ", k, dict(res[k]))
for e in ex: P("  不符例", e)
out.close()

```

### 輸出

```
法人（只計 FinMind buy 或 sell 非零的列）：FinMind 類別 → 對到的官方組
   (16, 'Dealer_Hedging') {'自營避險': 35}
   (16, 'Dealer_self') {'自營自行': 51}
   (16, 'Foreign_Investor') {'外資及陸資': 120}
   (16, 'Investment_Trust') {'投信': 24}
   (24, 'Dealer_Hedging') {'第5組': 38, '第5組+第6組': 58}
   (24, 'Dealer_self') {'第4組+第6組': 55, '第4組': 38}
   (24, 'Foreign_Investor') {'第0組+第2組': 281}
   (24, 'Investment_Trust') {'第3組': 18}

```

## f11.py

```python
import os, json, gzip, sys
R = r"D:\TaiwanSignalData\抓資料"
out = open(sys.argv[1], "w", encoding="utf-8")
def P(*a): print(*a, file=out, flush=True)
def load(p):
    b = open(p, "rb").read()
    return json.loads(gzip.decompress(b) if p.endswith(".gz") else b)
for d in ["2015-04-10", "2015-04-22"]:
    for kind, g in [("insti", "tpex_chips"), ("block", "tpex_extra"), ("otc", "tpex_daily"), ("fix", "tpex_extra")]:
        raw = os.path.join(R, g, "raw")
        f = next((x for x in os.listdir(raw) if x.startswith(f"{kind}_{d}")), None)
        if not f:
            P(d, kind, "no file"); continue
        j = load(os.path.join(raw, f))
        for t in j.get("tables") or []:
            fl = t.get("fields") or []
            for r in t.get("data") or []:
                if any(str(c).strip() == "6488" for c in r[:4]):
                    P(d, kind, "| title:", t.get("title"), "| groups:", t.get("groups") if "groups" in t else "", "\n   fields:", fl, "\n   row:", r)
    # FinMind block trade
    for f in os.listdir(os.path.join(R, "fm", "raw")):
        if f.startswith("TaiwanStockBlockTrade__6488"):
            for r in load(os.path.join(R, "fm", "raw", f)).get("data") or []:
                if r["date"] == d: P(d, "FM BlockTrade", r)
out.close()

```

### 輸出

```

```

## 6488 首次出現在櫃買官方 otc 表

```n otc_2015-09-25.json
```

## 2015-04-10 櫃買官方表搜尋 6488（f11b）

```
tpex_chips insti ['insti_2015-04-10.json.gz']
 keys ['columnNum', 'tables', 'template', 'date', 'stat']
  title None rows 0 first []
  hit []
  title 三大法人買賣明細資訊 rows 2670 first [['006201', '寶富櫃', '0', '0', '0', '0', '0', '0', '8,000', '0', '0', '0', '8,000', '0', '8,000', '8,000']]
  hit [['716488', 'QX永豐', '0', '0', '0', '0', '0', '0', '0', '0', '0', '0', '20,000', '20,000', '0', '0']]
tpex_daily otc ['otc_2015-04-10.json']
 keys ['tables', 'date', 'flagField', 'stat']
  title 上櫃股票每日收盤行情(不含定價) rows 692 first [['1256', 'F-鮮活', '215.50', '- 0.50', '216.00', '217.00', '214.50', '21,000', '4,525,500', '20', '214.50', '216.00', '24,696,000', '230.50', '200.50']]
  hit []
tpex_extra block ['block_2015-04-10.json.gz']
 keys ['date', 'tables', 'stat']
  title 鉅額交易個股最新行情 rows 5 first [['配對交易-單一型', 'T+2日交割', '4174', '浩鼎', '331.50', '98,000', '32,487,000', '09:20']]
  hit []

```

## E11 首次出現掃描（可重現）

方法：依檔名排序掃描 `D:\TaiwanSignalData\抓資料\tpex_daily\raw` 全部 `otc_*` 檔（2008-01-02～2026-11-16，共 4,633 個交易日；同日有 .json 與 .json.gz 兩份時兩份皆掃），逐表逐列檢查第一欄代號是否等於 `6488`，回報第一個命中的檔。

```python
import os, json, gzip
R = r'D:\TaiwanSignalData\抓資料\tpex_daily\raw'
for f in sorted(os.listdir(R)):
    if not f.startswith('otc_'): continue
    b = open(os.path.join(R, f), 'rb').read(); b = gzip.decompress(b) if f.endswith('.gz') else b
    j = json.loads(b)
    if any(r and str(r[0]).strip() == '6488' for t in j.get('tables') or [] for r in (t.get('data') or [])):
        print('6488 首次出現在櫃買官方 otc 表：', f); break
```

輸出：`otc_2015-09-25.json`。

涵蓋範圍限制：只掃櫃買官方上櫃行情表；未掃證交所上市表、興櫃資料（本地無歷史興櫃資料）。因此只證明「2015-09-25 前不在上櫃官方表」，不證明當時市場身分。