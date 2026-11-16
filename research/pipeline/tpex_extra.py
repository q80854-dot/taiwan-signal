"""櫃買中心官方：盤後定價、盤後零股、鉅額交易 每日資料（2026-11-15，R10 成交量口徑對帳 + 盤後交易特徵）。
證據：00411A 2026-08-26 FinMind 量 67,118,639 ＝ 官方一般 67,010,000 ＋ 盤後定價 14 張（14,000）＋ 盤後零股 1,858 ＋ 盤中零股 92,781。
端點（由櫃買網站 menu.json 與各頁 tables.init 找到，已實測）：
  fix   afterTrading/fixPricing?date=YYYY/MM/DD&response=json            盤後定價行情（成交張數＝張）
  odd   afterTrading/odd?date=YYYY/MM/DD&type=Daily&response=json         盤後零股每日收盤行情（約 2011-01-03 起）
  block blockTrade/quote?date=YYYY/MM/DD&response=json                     鉅額交易（逐筆，需依代號加總）
盤中零股（2020-10-26 起）已由 fetch_tpex.py 抓在 tpex/raw/oddquote_*.json。
原樣保存（gzip）＋manifest（網址、時間、SHA-256、筆數、表格日期）；空表（stat ok、0 筆）照存並標 rows=0；可續跑。"""
import os, sys, json, time, gzip, hashlib, datetime, urllib.request
BASE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, BASE)
import fmio, paths, tpex_ssl   # tpex_ssl：櫃買憑證與 Python 3.13+ 嚴格模式相容（仍完整驗證憑證）
DATA = paths.DATA                           # 資料根目錄（環境變數 TS_DATA），不寫進程式庫（2026-11-16 移入 research/pipeline）
OUT = os.path.join(DATA, "tpex_extra"); RAW = os.path.join(OUT, "raw"); os.makedirs(RAW, exist_ok=True)
MAN = os.path.join(OUT, "manifest.jsonl")
PACE = 2.0
UA = "taiwan-signal-research/1.0 (personal research; low rate)"
API = "https://www.tpex.org.tw/www/zh-tw/"
EP = {"fix": "afterTrading/fixPricing?date={d}&response=json",
      "odd": "afterTrading/odd?date={d}&type=Daily&response=json",
      "block": "blockTrade/quote?date={d}&response=json"}
START = {"fix": "2008-01-02", "odd": "2010-11-01", "block": "2008-01-02"}   # odd 從 2010-11 起抓，用來確認實際起點
import cal_util   # 2026-11-16：日曆與截止日改為共用，讓每日增量自動延伸到最新已收盤交易日
DAYS = [d for d in cal_util.trading_days() if "2008-01-02" <= d <= cal_util.last_closed_day()]


def fetch(kind, d):
    url = API + EP[kind].format(d=d.replace("-", "/"))
    rec = {"name": f"{kind}_{d}", "kind": kind, "date": d, "url": url, "source": "TPEx official", "ok": False}
    for i in range(4):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"}), timeout=60) as r:
                body = r.read()
            js = json.loads(body)
            tabs = js.get("tables") or []
            t = tabs[0] if tabs else {}
            n = len(t.get("data") or [])
            want = f"{int(d[:4]) - 1911}/{d[5:7]}/{d[8:]}"
            rec.update(fetched_utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),
                       sha256=hashlib.sha256(body).hexdigest(), stat=js.get("stat"), resp_date=js.get("date"),
                       table_date=t.get("date"), rows=n, total=t.get("totalCount"), title=t.get("title"))
            if js.get("stat") != "ok":
                rec["error"] = f"stat {js.get('stat')}"
            elif js.get("date") and js.get("date") != d.replace("-", ""):
                rec["error"] = f"resp date {js.get('date')}"
            elif n and t.get("date") and t.get("date") != want:
                rec["error"] = f"table date {t.get('date')} != {want}"
            elif t.get("totalCount") is not None and t.get("totalCount") != n:
                rec["error"] = f"totalCount {t.get('totalCount')} != {n}"
            else:
                rec["ok"] = True
                tmp = os.path.join(RAW, f"{kind}_{d}.json.gz.part")
                open(tmp, "wb").write(gzip.compress(body, 6)); os.replace(tmp, os.path.join(RAW, f"{kind}_{d}.json.gz"))
            break
        except Exception as e:
            rec["error"] = str(e)[:200]
            time.sleep(PACE * (3 + i * 3))
    with open(MAN, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return rec


if __name__ == "__main__":
    kinds = sys.argv[1:] or ["fix", "odd", "block"]
    todo = [(k, d) for d in reversed(DAYS) for k in kinds
            # 從雲端備份還原的原檔是未壓縮 .json（已逐檔核對 manifest SHA-256），與新抓的 .json.gz 都算已有
            if d >= START[k] and not any(os.path.exists(os.path.join(RAW, f"{k}_{d}.json{x}")) for x in (".gz", ""))]
    print("todo", len(todo), flush=True)
    n = 0
    for k, d in todo:
        r = fetch(k, d); n += 1
        if not r["ok"] or n % 300 == 0:
            print(n, k, d, r.get("ok"), r.get("rows"), r.get("error", ""), flush=True)
        time.sleep(PACE)
    print("ALL DONE", flush=True)
