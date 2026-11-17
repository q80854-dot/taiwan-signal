# F18 實證腳本與輸出（2026-11-17）

讀 build 20261117T110501Z_7937；未改寫。

## f18.py

```python
import gzip, csv, json, sys, collections
B = r"D:\TaiwanSignalData\抓資料\derived\security_master\20261117T110501Z_7937"
out = open(sys.argv[1], "w", encoding="utf-8")
codes = {"4801", "5204", "5318", "5207", "5414"}
names = collections.defaultdict(list)
with gzip.open(B + r"\quote_observation.csv.gz", "rt", encoding="utf-8") as f:
    for r in csv.DictReader(f):
        if r["market"] == "tpex" and r["code"] in codes:
            n = names[r["code"]]
            if not n or n[-1][1] != r["name_on_date"]:
                n.append([r["date"], r["name_on_date"], r["date"]])
            n[-1][2] = r["date"]
ev = [json.loads(l) for l in gzip.open(B + r"\events.jsonl.gz", "rt", encoding="utf-8")]
for c in sorted(codes):
    print("==", c, file=out)
    for e in ev:
        if e.get("code") == c and e["type"] == "termination":
            print("  終止", e["evidence_level"], e.get("raw_date") or e.get("effective_date"), e.get("name"), e.get("basis"), e["link"], file=out)
    for a, nm, b in names[c]:
        print(f"  行情名稱 {nm}：{a} ～ {b}", file=out)
out.close()

```

### 輸出

```
== 4801
  終止 OFFICIAL 96-10-24 碼斯特科技股份有限公司 依本中心業務規則第12條之2第1項第6款規定 before_first_seen
  終止 OFFICIAL 102-04-30 高盛電子科技股份有限公司 依本中心業務規則第13條之1第1項第10款 after_last_seen
  終止 VENDOR 2007-10-24 碼斯特科技股份有限公司 None before_first_seen|market_inferred
  行情名稱 碼斯特：2008-01-02 ～ 2011-06-30
  行情名稱 高盛：2011-07-20 ～ 2013-04-29
== 5204
  終止 OFFICIAL 97-04-29 得捷股份有限公司 依本中心業務規則第12條之2第1項第4款規定 in_segment
  終止 OFFICIAL 100-08-05 得捷股份有限公司 依本中心業務規則第13條之1第1項第10款規定 after_last_seen
  終止 VENDOR 2008-04-29 得捷股份有限公司 None in_segment|market_inferred
  行情名稱 得捷：2008-04-29 ～ 2011-08-04
== 5207
  終止 OFFICIAL 96-05-29 飛雅高科技股份有限公司 依本中心業務規則第12條之2第1項第12款規定 before_first_seen
  終止 OFFICIAL 98-06-29 飛雅高科技股份有限公司 依本中心業務規則第13條之1第1項第10款規定 after_last_seen
  終止 VENDOR 2007-05-29 飛雅高科技股份有限公司 None before_first_seen|market_inferred
  行情名稱 飛雅：2008-01-02 ～ 2009-02-02
== 5318
  終止 OFFICIAL 98-09-08 佳鼎科技股份有限公司 依本中心業務規則第12條之2第1項第4款規定 in_segment
  終止 OFFICIAL 101-11-06 佳鼎科技股份有限公司 依本中心業務規則第13條之1第1項第10款之規定 after_last_seen
  終止 VENDOR 2009-09-08 佳鼎科技股份有限公司 None in_segment|market_inferred
  行情名稱 佳鼎：2008-01-02 ～ 2012-11-05
== 5414
  終止 OFFICIAL 97-04-28 磐英科技股份有限公司 依本中心業務規則第13條之1第1項第7款規定 after_last_seen
  終止 OFFICIAL 97-01-01 磐英科技股份有限公司 依本中心業務規則第12條之2第1項第12款規定 before_first_seen
  終止 VENDOR 2008-01-01 磐英科技股份有限公司 None before_first_seen|market_inferred
  行情名稱 磐英：2008-01-02 ～ 2008-04-25

```

## f18b.py

```python
"""F18：S4 官方終止紀錄依「依據條文」分類，比較終止日與上櫃觀測邊界。"""
import gzip, json, sys, re, collections, datetime
B = r"D:\TaiwanSignalData\抓資料\derived\security_master\20261117T110501Z_7937"
out = open(sys.argv[1], "w", encoding="utf-8")
def P(*a): print(*a, file=out)
ev = [json.loads(l) for l in gzip.open(B + r"\events.jsonl.gz", "rt", encoding="utf-8")]
segs = {json.loads(l)["segment_id"]: json.loads(l) for l in gzip.open(B + r"\observation_segments.jsonl.gz", "rt", encoding="utf-8")}
off = [e for e in ev if e["type"] == "termination" and e["evidence_level"] == "OFFICIAL"]
def art(b):
    b = str(b or "")
    m = re.search(r"第\s*(\d+)\s*條(之\s*(\d+))?", b)
    return (f"第{m.group(1)}條" + (f"之{m.group(3)}" if m.group(3) else "")) if m else ("（空白）" if not b.strip() else "其他")
by_code = collections.defaultdict(list)
for e in off:
    by_code[e["code"]].append(e)
P("依據條文分布（全部 S4）：", dict(collections.Counter(art(e["basis"]) for e in off)))
P("有兩筆以上官方終止紀錄的代號數：", sum(1 for v in by_code.values() if len(v) > 1))
pairs = collections.Counter()
for c, v in by_code.items():
    if len(v) > 1:
        pairs[tuple(art(x["basis"]) for x in sorted(v, key=lambda x: x["effective_date"] or ""))] += 1
P("兩筆以上者的條文順序組合：", dict(pairs))
rel = collections.defaultdict(collections.Counter)
for e in off:
    s = segs.get(e["segment_id"]) if e["segment_id"] else None
    a = art(e["basis"])
    if not s or not e["effective_date"]:
        rel[a]["無上櫃觀測區段"] += 1; continue
    if e["effective_date"] <= s["last_seen"]:
        rel[a]["終止日 ≤ last_seen（之後仍收錄）"] += 1
    else:
        dd = (datetime.date.fromisoformat(e["effective_date"]) - datetime.date.fromisoformat(s["last_seen"])).days
        rel[a]["last_seen 後 1–7 曆日" if dd <= 7 else "last_seen 後 8 曆日以上"] += 1
for a, c in sorted(rel.items()):
    P("條文", a, dict(c))
P("\n兩筆以上紀錄的代號明細（代號：[(日期原文, 條文, 連結)]，上櫃觀測區段）：")
for c, v in sorted(by_code.items()):
    if len(v) > 1:
        s = segs.get(f"tpex:{c}:obs1")
        P(c, [(x["raw_date"], art(x["basis"]), x["link"]) for x in sorted(v, key=lambda x: x["effective_date"] or "")],
          (s["first_seen"], s["last_seen"]) if s else None)
out.close()

```

### 輸出

```
依據條文分布（全部 S4）： {'（空白）': 194, '第13條之1': 45, '第12條之1': 2, '其他': 23, '第12條之3': 1, '第12條': 1, '第12條之2': 160, '第16條': 1, '第15條之18': 28, '第15條之34': 1, '第15條之7': 8, '第15條之12': 12, '第10條': 2, '第12條之6': 1}
有兩筆以上官方終止紀錄的代號數： 9
兩筆以上者的條文順序組合： {('（空白）', '第12條之2'): 1, ('其他', '第13條之1'): 1, ('第12條之2', '第13條之1'): 7}
條文 其他 {'無上櫃觀測區段': 16, 'last_seen 後 1–7 曆日': 6, 'last_seen 後 8 曆日以上': 1}
條文 第10條 {'last_seen 後 1–7 曆日': 2}
條文 第12條 {'無上櫃觀測區段': 1}
條文 第12條之1 {'無上櫃觀測區段': 1, 'last_seen 後 8 曆日以上': 1}
條文 第12條之2 {'無上櫃觀測區段': 31, '終止日 ≤ last_seen（之後仍收錄）': 5, 'last_seen 後 1–7 曆日': 91, 'last_seen 後 8 曆日以上': 33}
條文 第12條之3 {'無上櫃觀測區段': 1}
條文 第12條之6 {'last_seen 後 8 曆日以上': 1}
條文 第13條之1 {'無上櫃觀測區段': 28, 'last_seen 後 8 曆日以上': 4, 'last_seen 後 1–7 曆日': 13}
條文 第15條之12 {'last_seen 後 8 曆日以上': 8, 'last_seen 後 1–7 曆日': 4}
條文 第15條之18 {'last_seen 後 8 曆日以上': 17, 'last_seen 後 1–7 曆日': 11}
條文 第15條之34 {'last_seen 後 8 曆日以上': 1}
條文 第15條之7 {'last_seen 後 1–7 曆日': 4, 'last_seen 後 8 曆日以上': 4}
條文 第16條 {'last_seen 後 8 曆日以上': 1}
條文 （空白） {'無上櫃觀測區段': 194}

兩筆以上紀錄的代號明細（代號：[(日期原文, 條文, 連結)]，上櫃觀測區段）：
4404 [('93-06-24', '第12條之2', 'no_segment'), ('95-08-15', '第13條之1', 'no_segment')] None
4801 [('96-10-24', '第12條之2', 'before_first_seen'), ('102-04-30', '第13條之1', 'after_last_seen')] ('2008-01-02', '2013-04-29')
5204 [('97-04-29', '第12條之2', 'in_segment'), ('100-08-05', '第13條之1', 'after_last_seen')] ('2008-04-29', '2011-08-04')
5207 [('96-05-29', '第12條之2', 'before_first_seen'), ('98-06-29', '第13條之1', 'after_last_seen')] ('2008-01-02', '2009-02-02')
5307 [('92-05-22', '其他', 'no_segment'), ('95-09-11', '第13條之1', 'no_segment')] None
5318 [('98-09-08', '第12條之2', 'in_segment'), ('101-11-06', '第13條之1', 'after_last_seen')] ('2008-01-02', '2012-11-05')
5376 [('94-06-28', '第12條之2', 'no_segment'), ('96-08-01', '第13條之1', 'no_segment')] None
5414 [('97-01-01', '第12條之2', 'before_first_seen'), ('97-04-28', '第13條之1', 'after_last_seen')] ('2008-01-02', '2008-04-25')
5901 [('89-05-08', '（空白）', 'no_segment'), ('95-12-26', '第12條之2', 'no_segment')] None

```
