"""F20：A1 候選欄位與 A2 母檔一致性，全量（全部上櫃 4 碼數字代號；代號樣式只是篩選描述，不是普通股資格）。
用法：python a1_consistency_full.py <build 資料夾> <輸出 .md>。只讀；不修改任何資料。"""
import os, sys, json, gzip, csv, collections, re, hashlib, datetime
B, OUT = sys.argv[1], sys.argv[2]
DATA = os.path.dirname(os.path.dirname(os.path.dirname(B.rstrip("\\/"))))
BASE = os.path.dirname(os.path.abspath(__file__))
def load(p):
    b = open(p, "rb").read()
    return json.loads(gzip.decompress(b) if p.endswith(".gz") else b)
man = json.load(open(os.path.join(B, "MANIFEST.json"), encoding="utf-8"))
segs = {json.loads(l)["code"]: json.loads(l) for l in gzip.open(os.path.join(B, "observation_segments.jsonl.gz"), "rt", encoding="utf-8")
        if json.loads(l)["market"] == "tpex"}
tpex_in = collections.defaultdict(set)
with gzip.open(os.path.join(B, "quote_observation.csv.gz"), "rt", encoding="utf-8") as f:
    for r in csv.DictReader(f):
        if r["market"] == "tpex" and re.fullmatch(r"\d{4}", r["code"]):
            tpex_in[r["code"]].add(r["date"])
FM = os.path.join(DATA, "fm", "raw")
idx = collections.defaultdict(list)
for fn in os.listdir(FM):
    ds, _, rest = fn.partition("__")
    code = rest.split("__")[0].split(".")[0]
    idx[(ds, code)].append(fn)
end = man["params"]["market_end"]["tpex"]
DS = [("TaiwanStockPrice", None), ("TaiwanStockMarginPurchaseShortSale", None), ("TaiwanStockInstitutionalInvestorsBuySell", "2014-12-01")]
tot = collections.Counter(); per_year = collections.Counter(); worst = collections.defaultdict(list); fm_missing_code = collections.Counter()
codes = sorted(tpex_in)
for code in codes:
    s = segs[code]; inn = tpex_in[code]
    for ds, start in DS:
        files = idx.get((ds, code), [])
        if not files:
            fm_missing_code[ds] += 1
        fd = set()
        for fn in files:
            fd |= {r["date"] for r in load(os.path.join(FM, fn)).get("data") or []}
        lo = max(s["first_seen"], start or "0000")
        hi = s["last_seen"]                     # 只比對上櫃觀測區段內（轉上市後 FinMind 同代號的上市資料不屬上櫃）
        fd = {d for d in fd if lo <= d <= hi}; i2 = {d for d in inn if lo <= d <= hi}
        a, b, c = fd - i2, i2 - fd, fd & i2
        tot[(ds, "FinMind 有列、櫃買表未收錄")] += len(a); tot[(ds, "櫃買表收錄、FinMind 無列")] += len(b); tot[(ds, "兩者皆有")] += len(c)
        for d in a: per_year[(ds, d[:4], "FinMind 有列、櫃買表未收錄")] += 1
        for d in b: per_year[(ds, d[:4], "櫃買表收錄、FinMind 無列")] += 1
        if b: worst[ds].append((len(b), code))
L = []
P = L.append
h = lambda p: hashlib.sha256(open(p, "rb").read()).hexdigest()
P(f"# F20：A1 候選欄位與 A2 母檔一致性（全量）")
P("")
P(f"> build `{man['build_id']}`（建置 commit `{man['code_commit']}`）；本程式 SHA-256 `{h(os.path.abspath(__file__))}`；產生時間 {datetime.datetime.now(datetime.timezone.utc).isoformat()}。")
P("> 範圍：全部在櫃買官方行情表出現過的 4 碼數字代號（代號樣式只是篩選描述，不是普通股資格）；區間為各代號上櫃觀測區段 first_seen～last_seen（法人自 2014-12-01）。只讀，不構成訊號、訓練或回測許可。")
P("")
P(f"代號數：{len(codes)}；FinMind 無任何檔案的代號數：{dict(fm_missing_code)}")
P("")
P("| 資料集 | 情況 | 代號×日 |")
P("|---|---|---|")
for (a, b), n in sorted(tot.items()): P(f"| {a} | {b} | {n} |")
P("")
P("逐年（只列非零）：")
P("")
P("| 資料集 | 年 | 情況 | 代號×日 |")
P("|---|---|---|---|")
for (a, y, b), n in sorted(per_year.items()): P(f"| {a} | {y} | {b} | {n} |")
P("")
for ds, v in worst.items():
    P(f"{ds}「櫃買表收錄、FinMind 無列」最多的 10 個代號：{sorted(v, reverse=True)[:10]}")
P("")
P("判讀：「FinMind 有列、櫃買表未收錄」是上櫃觀測區段內、櫃買表當日未收錄的日子（可能是停牌或其他未收錄原因，未推定），不屬於上櫃觀測，A1 候選欄位在這些日子不可用；「櫃買表收錄、FinMind 無列」為 NULL，不補值。兩者皆為描述，不據此修改任何資料。")
open(OUT, "w", encoding="utf-8").write("\n".join(L) + "\n")
print("報告：", OUT)
