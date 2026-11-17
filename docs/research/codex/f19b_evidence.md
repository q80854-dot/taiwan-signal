# F19b 實證腳本與輸出（2026-11-17）

讀 build 20261117T110501Z_7937；未改寫。

## f19b.py

```python
"""F19b：停牌涵蓋可驗證性。逐年逐市場比對官方停牌事件與 FinMind（依事件起日當天代號在哪個市場行情表判定市場）。只讀。"""
import gzip, json, csv, sys, collections
B = r"D:\TaiwanSignalData\抓資料\derived\security_master\20261117T110501Z_7937"
out = open(sys.argv[1], "w", encoding="utf-8")
def P(*a): print(*a, file=out)
ev = [json.loads(l) for l in gzip.open(B + r"\events.jsonl.gz", "rt", encoding="utf-8")]
inq = set()
with gzip.open(B + r"\quote_observation.csv.gz", "rt", encoding="utf-8") as f:
    for r in csv.DictReader(f):
        inq.add((r["market"], r["date"], r["code"]))
def mkt_on(code, d):
    ms = [m for m in ("twse", "tpex") if (m, d, code) in inq]
    return ms[0] if len(ms) == 1 else ("both" if ms else None)
off = collections.defaultdict(set); ven = collections.defaultdict(set); off_nomkt = collections.Counter()
for e in ev:
    if e["type"] != "halt" or not e.get("start_date"):
        continue
    d = e["start_date"]; y = d[:4]
    m = mkt_on(e["code"], d)
    if e["evidence_level"] == "OFFICIAL" and e["market"] != "emerging":
        if m in ("twse", "tpex"):
            off[(m, y)].add((e["code"], d))
        else:
            off_nomkt[(e["market"], y)] += 1
    elif e["evidence_level"] == "VENDOR" and m in ("twse", "tpex"):
        ven[(m, y)].add((e["code"], d))
P("逐年逐市場：起日當天代號在該市場行情表的停牌事件（代號, 起日 去重）")
P("市場\t年\t官方\tFinMind\t兩者皆有\t只有官方\t只有FinMind\t只有FinMind 例")
rows = []
for k in sorted(set(off) | set(ven)):
    o, v = off.get(k, set()), ven.get(k, set())
    P(f"{k[0]}\t{k[1]}\t{len(o)}\t{len(v)}\t{len(o & v)}\t{len(o - v)}\t{len(v - o)}\t{sorted(v - o)[:5]}")
P("\n官方事件起日當天代號不在任何上市櫃行情表（多為權證、債券等非行情表證券）：", dict(sorted(off_nomkt.items())))
out.close()

```

### 輸出

```
逐年逐市場：起日當天代號在該市場行情表的停牌事件（代號, 起日 去重）
市場	年	官方	FinMind	兩者皆有	只有官方	只有FinMind	只有FinMind 例
tpex	2011	1	1	1	0	0	[]
tpex	2012	5	5	5	0	0	[]
tpex	2013	2	2	2	0	0	[]
tpex	2014	6	6	6	0	0	[]
tpex	2015	1	1	1	0	0	[]
tpex	2016	45	45	45	0	0	[]
tpex	2017	14	14	14	0	0	[]
tpex	2018	23	23	23	0	0	[]
tpex	2019	18	18	18	0	0	[]
tpex	2020	19	19	19	0	0	[]
tpex	2021	19	19	19	0	0	[]
tpex	2022	5	5	5	0	0	[]
tpex	2023	11	11	11	0	0	[]
tpex	2024	19	19	19	0	0	[]
tpex	2025	23	23	23	0	0	[]
tpex	2026	17	17	17	0	0	[]
twse	2011	3	2	2	1	0	[]
twse	2012	5	5	5	0	0	[]
twse	2013	6	6	6	0	0	[]
twse	2014	13	13	13	0	0	[]
twse	2015	7	7	7	0	0	[]
twse	2016	21	21	21	0	0	[]
twse	2017	30	30	30	0	0	[]
twse	2018	25	25	25	0	0	[]
twse	2019	30	30	30	0	0	[]
twse	2020	25	25	25	0	0	[]
twse	2021	19	19	19	0	0	[]
twse	2022	9	9	9	0	0	[]
twse	2023	7	7	7	0	0	[]
twse	2024	21	21	21	0	0	[]
twse	2025	27	27	27	0	0	[]
twse	2026	14	14	14	0	0	[]

官方事件起日當天代號不在任何上市櫃行情表（多為權證、債券等非行情表證券）： {('tpex', '2020'): 397, ('tpex', '2021'): 170, ('tpex', '2022'): 12, ('tpex', '2023'): 233, ('tpex', '2024'): 626, ('tpex', '2025'): 399, ('tpex', '2026'): 166, ('tpex_board_unknown', '2011'): 3, ('tpex_board_unknown', '2012'): 3, ('tpex_board_unknown', '2013'): 4, ('tpex_board_unknown', '2014'): 1, ('tpex_board_unknown', '2016'): 102, ('tpex_board_unknown', '2017'): 42, ('tpex_board_unknown', '2018'): 271, ('tpex_board_unknown', '2019'): 90, ('twse', '2011'): 13, ('twse', '2012'): 4, ('twse', '2015'): 2, ('twse', '2016'): 823, ('twse', '2017'): 307, ('twse', '2018'): 1074, ('twse', '2019'): 908, ('twse', '2020'): 460, ('twse', '2021'): 629, ('twse', '2022'): 481, ('twse', '2024'): 656, ('twse', '2025'): 1261, ('twse', '2026'): 380}

```
