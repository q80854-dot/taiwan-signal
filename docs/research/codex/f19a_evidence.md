# F19a 實證腳本與輸出（2026-11-17）

讀 build 20261117T110501Z_7937 與 ISIN 現行名冊；未改寫。

## f19a.py

```python
"""F19a：轉板候選以 ISIN 現行名冊的「上市日／上櫃日」與名稱核對。只讀。"""
import gzip, json, csv, sys, re, os, collections, datetime
D = r"D:\TaiwanSignalData\抓資料"; B = D + r"\derived\security_master\20261117T110501Z_7937"
out = open(sys.argv[1], "w", encoding="utf-8")
def P(*a): print(*a, file=out)
def isin(name):
    raw = open(os.path.join(D, "twse_pc", "isin_raw", name + ".html"), "rb").read()
    try: html = raw.decode("utf-8")
    except UnicodeDecodeError: html = raw.decode("cp950", errors="replace")
    o = {}; hdr = None
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", html, flags=re.S | re.I):
        tds = [re.sub(r"<[^>]+>", "", x).replace("&nbsp;", " ").strip() for x in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", tr, flags=re.S | re.I)]
        if hdr is None and any("上市日" in x or "上櫃日" in x for x in tds):
            hdr = tds; continue
        if len(tds) >= 6:
            m = re.match(r"(\S+)[\s\u3000]+(.+)", tds[0])
            if m and tds[1].startswith("TW"):
                o[m.group(1)] = {"name": m.group(2).strip(), "listing_date": tds[2], "market": tds[3], "cfi": tds[5]}
    return o, hdr
tw, h1 = isin("listed_twse"); tp, h2 = isin("listed_tpex")
P("ISIN 表頭：", h1, h2)
ev = [json.loads(l) for l in gzip.open(B + r"\events.jsonl.gz", "rt", encoding="utf-8")]
segs = {json.loads(l)["segment_id"]: json.loads(l) for l in gzip.open(B + r"\observation_segments.jsonl.gz", "rt", encoding="utf-8")}
names = collections.defaultdict(dict)
codes = {e["code"] for e in ev if e["type"] == "transfer_candidate"}
with gzip.open(B + r"\quote_observation.csv.gz", "rt", encoding="utf-8") as f:
    for r in csv.DictReader(f):
        if r["code"] in codes:
            names[(r["market"], r["code"])][r["date"]] = r["name_on_date"]
def norm(d):
    m = re.fullmatch(r"(\d{4})/(\d{1,2})/(\d{1,2})", d or "")
    return f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}" if m else None
res = collections.Counter(); rows = []
for e in ev:
    if e["type"] != "transfer_candidate":
        continue
    a, b = segs[e["from_segment"]], segs[e["to_segment"]]
    direction = f"{a['market']}→{b['market']}"
    ref = (tw if b["market"] == "twse" else tp).get(e["code"])
    ld = norm(ref["listing_date"]) if ref else None
    last_name = names[(a["market"], e["code"])].get(a["last_seen"]); first_name = names[(b["market"], e["code"])].get(b["first_seen"])
    if not ref:
        k = "目的市場現行名冊無此代號"
    elif ld == b["first_seen"]:
        k = "名冊上市（櫃）日＝目的市場 first_seen"
    elif ld and ld < b["first_seen"]:
        k = "名冊日期早於 first_seen"
    else:
        k = "名冊日期晚於 first_seen 或無法解析"
    same_name = (last_name == first_name)
    res[(direction, k, "名稱相同" if same_name else "名稱不同")] += 1
    rows.append((e["code"], direction, a["last_seen"], b["first_seen"], ref["listing_date"] if ref else None, last_name, first_name, e["gap"], k))
P("\n轉板候選核對結果：")
for k, n in sorted(res.items()): P(" ", k, n)
P("\n非「名冊日＝first_seen 且名稱相同」者明細（代號、方向、來源 last_seen、目的 first_seen、名冊日原文、來源末名、目的首名、gap、分類）：")
for r in rows:
    if not (r[8].startswith("名冊上市（櫃）日＝") and r[5] == r[6]):
        P(" ", r)
out.close()

```

### 輸出

```
ISIN 表頭： ['有價證券代號及名稱', '國際證券辨識號碼(ISIN Code)', '上市日', '市場別', '產業別', 'CFICode', '備註'] ['有價證券代號及名稱', '國際證券辨識號碼(ISIN Code)', '上市日', '市場別', '產業別', 'CFICode', '備註']

轉板候選核對結果：
  ('tpex→twse', '名冊上市（櫃）日＝目的市場 first_seen', '名稱不同') 4
  ('tpex→twse', '名冊上市（櫃）日＝目的市場 first_seen', '名稱相同') 69
  ('tpex→twse', '目的市場現行名冊無此代號', '名稱不同') 3
  ('tpex→twse', '目的市場現行名冊無此代號', '名稱相同') 4
  ('twse→tpex', '名冊上市（櫃）日＝目的市場 first_seen', '名稱不同') 1
  ('twse→tpex', '目的市場現行名冊無此代號', '名稱相同') 3

非「名冊日＝first_seen 且名稱相同」者明細（代號、方向、來源 last_seen、目的 first_seen、名冊日原文、來源末名、目的首名、gap、分類）：
  ('1256', 'tpex→twse', '2016-03-16', '2016-03-17', None, 'F-鮮活', '鮮活果汁-KY', None, '目的市場現行名冊無此代號')
  ('2341', 'twse→tpex', '2010-10-15', '2010-10-18', None, '英群', '英群', None, '目的市場現行名冊無此代號')
  ('2381', 'twse→tpex', '2009-07-10', '2009-07-13', None, '華宇', '華宇', None, '目的市場現行名冊無此代號')
  ('2396', 'twse→tpex', '2008-08-07', '2009-04-08', None, '精碟', '精碟', ['2008-08-08', '2009-04-07'], '目的市場現行名冊無此代號')
  ('2636', 'tpex→twse', '2016-12-21', '2016-12-22', '2016/12/22', '台驊', '台驊控股', None, '名冊上市（櫃）日＝目的市場 first_seen')
  ('3080', 'tpex→twse', '2008-05-30', '2008-06-02', None, '威力盟', '威力盟', None, '目的市場現行名冊無此代號')
  ('3454', 'tpex→twse', '2011-07-21', '2011-07-22', None, '晶睿', '晶睿', None, '目的市場現行名冊無此代號')
  ('4733', 'tpex→twse', '2010-12-29', '2010-12-30', None, '上緯', '上緯', None, '目的市場現行名冊無此代號')
  ('4912', 'tpex→twse', '2015-05-20', '2015-05-21', None, 'F-聯德', '聯德控股-KY', None, '目的市場現行名冊無此代號')
  ('4927', 'tpex→twse', '2015-09-07', '2015-09-08', None, 'F-泰鼎', '泰鼎-KY', None, '目的市場現行名冊無此代號')
  ('5284', 'tpex→twse', '2017-03-08', '2017-03-09', None, 'jpp-KY', 'jpp-KY', None, '目的市場現行名冊無此代號')
  ('6230', 'tpex→twse', '2010-09-15', '2010-09-16', '2010/09/16', '超眾', '尼得科超眾', None, '名冊上市（櫃）日＝目的市場 first_seen')
  ('6423', 'twse→tpex', '2026-01-21', '2026-01-22', '2026/01/22', '億而得-創', '億而得', None, '名冊上市（櫃）日＝目的市場 first_seen')
  ('8476', 'tpex→twse', '2023-10-30', '2023-10-31', '2023/10/31', '台境', '台境*', None, '名冊上市（櫃）日＝目的市場 first_seen')
  ('9946', 'tpex→twse', '2013-09-16', '2013-09-17', '2013/09/17', '三發', '三發地產', None, '名冊上市（櫃）日＝目的市場 first_seen')

```
