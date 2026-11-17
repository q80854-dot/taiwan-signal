# F19c 實證（2026-11-17）

## 官方頁面讀取（web-fetch，2026-11-17）

- 證交所 https://www.twse.com.tw/zh/products/system/trading.html：HTTP 200
- 證交所 https://www.twse.com.tw/zh/page/products/trading/introduce.html：HTTP 200（同內容）
- 櫃買 https://www.tpex.org.tw/zh-tw/mainboard/trading/rules/opening-closing.html：HTTP 403（未繞過）

## 指數 5 秒資料腳本

```python
import os,json,gzip,collections
R=r'D:\TaiwanSignalData\抓資料\fm_gap\raw'
def load(p):
    b=open(p,'rb').read(); return json.loads(gzip.decompress(b) if p.endswith('.gz') else b)
yr=collections.defaultdict(lambda:[None,None,0,collections.Counter(),collections.Counter()])
for f in sorted(os.listdir(R)):
    if not f.startswith('TaiwanVariousIndicators5Seconds'): continue
    rows=load(os.path.join(R,f)).get('data') or []
    if not rows: continue
    ts=sorted(r['date'][11:19] for r in rows if len(r['date'])>=19)
    if not ts: continue
    d=rows[0]['date'][:10]; y=d[:4]; a=yr[y]
    a[0]=min(a[0] or ts[0],ts[0]); a[1]=max(a[1] or ts[-1],ts[-1]); a[2]+=1; a[3][ts[0]]+=1; a[4][ts[-1]]+=1
for y in sorted(yr):
    a=yr[y]; print(y, a[2], a[0], a[1], a[3].most_common(2), a[4].most_common(2))
```

### 輸出

```
TAIEX 5 秒指標（FinMind TaiwanVariousIndicators5Seconds）每年：日數、最早時刻、最晚時刻、最常見的每日首筆、最常見的每日末筆
2008 249 09:00:00 13:30:00 [('09:00:00', 249)] [('13:30:00', 249)]
2009 251 09:00:00 13:30:00 [('09:00:00', 251)] [('13:30:00', 251)]
2010 251 09:00:00 13:30:00 [('09:00:00', 251)] [('13:30:00', 251)]
2011 247 09:00:00 13:30:00 [('09:00:00', 247)] [('13:30:00', 247)]
2012 250 09:00:00 13:30:00 [('09:00:00', 250)] [('13:30:00', 250)]
2013 246 09:00:00 13:30:00 [('09:00:00', 246)] [('13:30:00', 246)]
2014 248 09:00:00 13:30:00 [('09:00:00', 248)] [('13:30:00', 248)]
2015 244 09:00:00 13:30:00 [('09:00:00', 244)] [('13:30:00', 244)]
2016 244 09:00:00 13:30:00 [('09:00:00', 244)] [('13:30:00', 244)]
2017 246 09:00:00 13:30:00 [('09:00:00', 246)] [('13:30:00', 246)]
2018 247 09:00:00 13:30:00 [('09:00:00', 247)] [('13:30:00', 247)]
2019 242 09:00:00 13:30:00 [('09:00:00', 242)] [('13:30:00', 242)]
2020 245 09:00:00 13:30:00 [('09:00:00', 245)] [('13:30:00', 245)]
2021 244 09:00:00 13:30:00 [('09:00:00', 244)] [('13:30:00', 244)]
2022 246 09:00:00 13:30:00 [('09:00:00', 246)] [('13:30:00', 246)]
2023 239 09:00:00 13:30:00 [('09:00:00', 239)] [('13:30:00', 239)]
2024 242 09:00:00 13:30:00 [('09:00:00', 242)] [('13:30:00', 242)]
2025 243 09:00:00 13:30:00 [('09:00:00', 243)] [('13:30:00', 243)]
2026 208 09:00:00 13:30:00 [('09:00:00', 208)] [('13:30:00', 208)]

```
