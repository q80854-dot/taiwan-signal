"""櫃買中心（上櫃）官方每日收盤行情 2008-01-02 ~ 2026-11-13（使用者 2026-11-15 同意補官方 PIT 資料）。
用途：判斷「每一天哪些股票正式在上櫃市場交易」（切掉興櫃期間）＋與 FinMind 股價逐筆核對。
來源：https://www.tpex.org.tw/www/zh-tw/afterTrading/otc?date=YYYY/MM/DD&type=EW&response=json（雲端可連）
禮貌抓取：每次間隔 3 秒、單執行緒；原樣保存（gzip）並記錄網址、時間、SHA-256（原始回應）；可中斷後重跑接續。"""
import os, sys, json, time, gzip, hashlib, datetime, urllib.request

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
import fmio, paths, tpex_ssl   # tpex_ssl：櫃買憑證與 Python 3.13+ 嚴格模式相容（仍完整驗證憑證）
DATA = paths.DATA                           # 資料根目錄（環境變數 TS_DATA）（2026-11-16 移入 research/pipeline）

OUT = os.path.join(DATA, "tpex_daily"); RAW = os.path.join(OUT, "raw"); os.makedirs(RAW, exist_ok=True)
MAN = os.path.join(OUT, "manifest.jsonl")
PACE = 3.0
UA = "taiwan-signal-research/1.0 (personal research; low rate)"
import cal_util   # 2026-11-16：日曆與截止日改為共用，讓每日增量自動延伸到最新已收盤交易日
DAYS = [d for d in cal_util.trading_days() if "2008-01-02" <= d <= cal_util.last_closed_day()]


def fetch(d):
    url = f"https://www.tpex.org.tw/www/zh-tw/afterTrading/otc?date={d.replace('-', '/')}&type=EW&response=json"
    rec = {"name": f"otc_{d}", "date": d, "url": url, "source": "TPEx official", "ok": False}
    for i in range(4):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=60) as r:
                body = r.read()
            js = json.loads(body)
            t = (js.get("tables") or [{}])[0]
            rec.update(fetched_utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),
                       sha256=hashlib.sha256(body).hexdigest(), stat=js.get("stat"),
                       table_date=t.get("date"), rows=len(t.get("data") or []))
            # 回應日期必須等於查詢日（民國年），否則視為失敗（避免網站回傳「今天」充數）
            y, m, dd = d.split("-")
            want = f"{int(y) - 1911}/{m}/{dd}"
            if t.get("date") != want:
                rec["error"] = f"table date {t.get('date')} != {want}"
            else:
                rec["ok"] = True
                tmp = os.path.join(RAW, f"otc_{d}.json.gz.part")
                open(tmp, "wb").write(gzip.compress(body, 6))
                os.replace(tmp, os.path.join(RAW, f"otc_{d}.json.gz"))
            break
        except Exception as e:
            rec["error"] = str(e)[:200]
            time.sleep(PACE * (3 + i * 3))
    with open(MAN, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return rec


if __name__ == "__main__":
    # 從雲端備份還原的原檔是未壓縮 .json（已逐檔核對 manifest SHA-256），與新抓的 .json.gz 都算已有
    todo = [d for d in DAYS if not any(os.path.exists(os.path.join(RAW, f"otc_{d}.json{x}")) for x in (".gz", ""))]
    print("days", len(DAYS), "todo", len(todo), flush=True)
    n = 0
    for d in todo:
        r = fetch(d)
        n += 1
        if not r["ok"] or n % 200 == 0:
            print(n, d, r.get("ok"), r.get("rows"), r.get("error", ""), flush=True)
        time.sleep(PACE)
    print("ALL DONE", flush=True)
